import json

import pytest

from app.analysis.manifests import (
    MAX_DEPENDENCIES_PER_MANIFEST,
    is_manifest,
    is_outdated,
    major_of,
    majors_behind,
    parse_manifest,
)
from tests.sample_repo import FIXTURE_DIR


def declared(path: str, text: str) -> dict[str, str | None]:
    return {d.name: d.declared for d in parse_manifest(path, text)}


# ---- which files are manifests ---------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "package.json",
        "web/package.json",
        "pyproject.toml",
        "requirements.txt",
        "backend/requirements-dev.txt",
        "requirements_test.txt",
        "requirements.prod.txt",
        "Requirements.TXT",
    ],
)
def test_manifest_names(path: str) -> None:
    assert is_manifest(path)


@pytest.mark.parametrize(
    "path",
    ["package-lock.json", "tsconfig.json", "requirements.md", "notes.txt", "my_requirements.txt"],
)
def test_other_files_are_not_manifests(path: str) -> None:
    assert not is_manifest(path)


# ---- the sample repo's manifests -------------------------------------------------------


def test_sample_package_json() -> None:
    text = (FIXTURE_DIR / "package.json").read_text()
    assert declared("package.json", text) == {
        "axios": "1.6.0",
        "express": "3.0.0",
        "lodash": "4.17.21",
        "react": "17.0.2",
        "typescript": "5.4.0",
    }


def test_sample_requirements_and_pyproject() -> None:
    reqs = (FIXTURE_DIR / "requirements.txt").read_text()
    assert declared("requirements.txt", reqs) == {
        "flask": "1.1.2",
        "requests": "2.31.0",
        "click": None,
    }
    pyproject = (FIXTURE_DIR / "pyproject.toml").read_text()
    assert declared("pyproject.toml", pyproject) == {"django": None, "pydantic": "2.5.0"}


# ---- npm specs -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("1.2.3", "1.2.3"),
        ("^1.2.3", "1.2.3"),
        ("~1.2", "1.2"),
        ("=1.2.3", "1.2.3"),
        ("v2.0.0", "2.0.0"),
        ("1.x", "1.x"),
        ("2.*", "2.*"),
        ("3.0.0-beta.1", "3.0.0"),
        (">=1.0.0", None),
        (">1", None),
        ("<2.0.0", None),
        ("*", None),
        ("latest", None),
        ("", None),
        ("^1.0.0 || ^2.0.0", None),
        (">=1.2.0 <2.0.0", None),
        ("1.2.3 - 2.3.4", None),
        ("git+https://github.com/a/b.git", None),
        ("github:a/b", None),
        ("https://example.com/x.tgz", None),
        ("file:../local", None),
        ("workspace:*", None),
        ("npm:other@1.0.0", None),
        ("link:../x", None),
    ],
)
def test_npm_specs(spec: str, expected: str | None) -> None:
    text = json.dumps({"dependencies": {"pkg": spec}})
    assert declared("package.json", text) == {"pkg": expected}


def test_package_json_sections_and_shape() -> None:
    text = json.dumps(
        {
            "dependencies": {"a": "^1.0.0", "shared": "^1.0.0"},
            "devDependencies": {"b": "^2.0.0", "shared": "^9.0.0"},
            "optionalDependencies": {"c": "^3.0.0"},
            "peerDependencies": {"ignored": "^1.0.0"},
        }
    )
    assert declared("package.json", text) == {
        "a": "1.0.0",
        "shared": "1.0.0",
        "b": "2.0.0",
        "c": "3.0.0",
    }
    assert declared("package.json", json.dumps({"dependencies": {"a": 5, "b": None}})) == {}
    assert declared("package.json", json.dumps({"dependencies": None})) == {}
    assert declared("package.json", json.dumps(["not", "an", "object"])) == {}


# ---- requirements ----------------------------------------------------------------------


def test_requirements_lines() -> None:
    text = """
# a comment
-r base.txt
--index-url https://example.com/simple
-e git+https://github.com/a/b.git#egg=b
git+https://github.com/a/c.git
https://example.com/d.whl
./local/pkg
Pinned==1.2.3   # trailing comment
tilde~=2.4
open>=1.0
bounded>=3.1,<4
upper<5
extras[security,socks]==2.31.0
marker==1.0; python_version < "3.9"
wild==4.*
three===5.0.0
neq!=1.0
bare
direct @ https://example.com/e.whl
"""
    assert declared("requirements.txt", text) == {
        "Pinned": "1.2.3",
        "tilde": "2.4",
        "open": None,
        "bounded": "3.1",
        "upper": None,
        "extras": "2.31.0",
        "marker": "1.0",
        "wild": "4.*",
        "three": "5.0.0",
        "neq": None,
        "bare": None,
    }


def test_requirements_handle_crlf_and_garbage() -> None:
    assert declared("requirements.txt", "a==1.0\r\nb==2.0\r\n") == {"a": "1.0", "b": "2.0"}
    assert declared("requirements.txt", "\x00\x01 ??? ==== !!") == {}
    assert declared("requirements.txt", "") == {}


# ---- pyproject -------------------------------------------------------------------------


def test_pyproject_pep621_groups_and_poetry() -> None:
    text = """
[project]
name = "x"
dependencies = ["a==1.0", "b>=2"]

[project.optional-dependencies]
extra = ["c==3.0"]

[dependency-groups]
dev = ["d==4.0", {include-group = "lint"}]

[tool.poetry.dependencies]
python = "^3.12"
e = "^5.1"
f = { version = "~6.2", extras = ["x"] }
g = { git = "https://github.com/a/g.git" }
h = [{ version = "1.0", python = "<3.9" }]

[tool.poetry.group.test.dependencies]
i = "7.0"
"""
    assert declared("pyproject.toml", text) == {
        "a": "1.0",
        "b": None,
        "c": "3.0",
        "d": "4.0",
        "e": "5.1",
        "f": "6.2",
        "i": "7.0",
    }


@pytest.mark.parametrize(
    "text", ["[[[", "name = ", "\x00", '[project]\ndependencies = "not a list"']
)
def test_broken_pyproject_gives_nothing(text: str) -> None:
    assert parse_manifest("pyproject.toml", text) == []


def test_broken_json_and_unknown_files_give_nothing() -> None:
    assert parse_manifest("package.json", "{not json") == []
    assert parse_manifest("package.json", "") == []
    assert parse_manifest("README.md", "flask==1.0") == []


def test_dependency_count_is_capped() -> None:
    deps = {f"pkg-{i}": "^1.0.0" for i in range(MAX_DEPENDENCIES_PER_MANIFEST + 50)}
    assert len(parse_manifest("package.json", json.dumps({"dependencies": deps}))) == 500


def test_the_manifest_path_and_spec_are_kept() -> None:
    [dep] = parse_manifest("web/package.json", json.dumps({"dependencies": {"react": "^17.0.2"}}))
    assert (dep.name, dep.ecosystem, dep.manifest, dep.spec) == (
        "react",
        "npm",
        "web/package.json",
        "^17.0.2",
    )
    [py] = parse_manifest("requirements.txt", "flask==1.1.2")
    assert (py.ecosystem, py.spec) == ("pypi", "==1.1.2")


# ---- versions --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "major"),
    [("1.2.3", 1), ("v2", 2), ("10.0.0-rc.1", 10), ("2024.1.5", 2024), ("0.0.1", 0), ("1.x", 1)],
)
def test_major_of(version: str, major: int) -> None:
    assert major_of(version) == major


@pytest.mark.parametrize("version", [None, "", "latest", "x.y", "-1"])
def test_major_of_garbage(version: str | None) -> None:
    assert major_of(version) is None


@pytest.mark.parametrize(
    ("declared_version", "latest", "behind", "outdated"),
    [
        ("17.0.2", "19.1.0", 2, True),
        ("17.0.2", "18.3.1", 1, False),  # One major behind is not "more than one"
        ("1.1.2", "3.1.0", 2, True),
        ("3.0.0", "5.1.0", 2, True),
        ("4.17.21", "4.17.21", 0, False),
        ("5.0", "4.0", 0, False),  # Ahead of the registry: never negative
        ("0.1", "2.0", 2, True),
        ("1.0", None, None, False),
        (None, "2.0", None, False),
        ("abc", "2.0", None, False),
    ],
)
def test_majors_behind_and_outdated(
    declared_version: str | None, latest: str | None, behind: int | None, outdated: bool
) -> None:
    assert majors_behind(declared_version, latest) == behind
    assert is_outdated(behind) is outdated


def test_hostile_manifests_are_parsed_quickly() -> None:
    import time

    lines = "\n".join(
        ["a" * 5000, "-" * 5000, "a==" + "1." * 2500, "[" * 5000, "a" + " " * 5000 + "b"] * 40
    )
    started = time.perf_counter()
    parse_manifest("requirements.txt", lines)
    parse_manifest("package.json", json.dumps({"dependencies": {"a" * 200: "^" + "1." * 5000}}))
    assert time.perf_counter() - started < 1.5
