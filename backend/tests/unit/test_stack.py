"""analysis/stack.py: frameworks and run steps read from manifests, never guessed."""

import json
from pathlib import Path

from app.analysis.stack import detect_stack, languages_by_size

FIXTURE = Path(__file__).parents[1] / "fixtures" / "sample_repo"


def facts(manifests: dict[str, str], paths: list[str] | None = None):  # type: ignore[no-untyped-def]
    return detect_stack(manifests, paths or list(manifests), [])


def commands(result) -> list[str]:  # type: ignore[no-untyped-def]
    return [step.command for step in result.steps]


def names(items) -> list[str]:  # type: ignore[no-untyped-def]
    return [item.name for item in items]


# ---- the fixture repository, a known answer -------------------------------------------------


def test_the_sample_repository_stack_and_steps() -> None:
    manifests = {
        name: (FIXTURE / name).read_text(encoding="utf-8")
        for name in ("package.json", "pyproject.toml", "requirements.txt")
    }
    result = detect_stack(manifests, list(manifests) + ["app/main.py"], [])
    assert names(result.frameworks) == ["React", "Express", "Django", "Flask"]
    assert names(result.tools) == ["TypeScript", "Pydantic"]
    # The version a manifest pins or holds at; None when it allows anything (django>=2.2).
    assert [f.version for f in result.frameworks] == ["17.0.2", "3.0.0", None, "1.1.2"]
    assert result.manifests == ["package.json", "pyproject.toml", "requirements.txt"]
    # Nothing states how to start it, so there is no run step, only installs.
    assert commands(result) == ["npm install", "pip install .", "pip install -r requirements.txt"]


# ---- npm ------------------------------------------------------------------------------------


def test_npm_scripts_become_steps_in_a_fixed_order() -> None:
    package = {
        "scripts": {
            "test": "jest",
            "build": "vite build",
            "lint": "eslint .",
            "start": "node server.js",
            "dev": "vite",
        },
        "dependencies": {"react": "^18.2.0"},
        "devDependencies": {"vite": "^5.0.0", "jest": "^29.0.0"},
    }
    result = facts({"package.json": json.dumps(package)})
    assert commands(result) == [
        "npm install",
        "npm run dev",
        "npm start",
        "npm run build",
        "npm test",
    ]
    assert [s.label for s in result.steps][1:3] == ["Run (development)", "Run"]  # no lint step
    assert names(result.frameworks) == ["React"] and names(result.tools) == ["Vite", "Jest"]


def test_a_package_in_a_subfolder_gets_a_cd_prefix() -> None:
    package = json.dumps({"scripts": {"dev": "next dev"}, "dependencies": {"next": "14.0.0"}})
    result = facts({"web/package.json": package})
    assert commands(result) == ["cd web && npm install", "cd web && npm run dev"]
    assert names(result.frameworks) == ["Next.js"]


def test_next_is_listed_before_react() -> None:
    package = json.dumps({"dependencies": {"react": "18.0.0", "next": "14.0.0"}})
    assert names(facts({"package.json": package}).frameworks) == ["Next.js", "React"]


def test_a_script_that_is_not_a_string_is_ignored() -> None:
    package = json.dumps({"scripts": {"dev": ["x"], "build": "tsc"}})
    assert commands(facts({"package.json": package})) == ["npm install", "npm run build"]


# ---- python ---------------------------------------------------------------------------------


def test_requirements_give_an_install_step_and_pytest_a_test_step() -> None:
    result = facts({"requirements.txt": "flask==3.0.0\npytest>=8\n"})
    assert commands(result) == ["pip install -r requirements.txt", "pytest"]
    assert names(result.frameworks) == ["Flask"] and names(result.tools) == ["pytest"]


def test_django_with_manage_py_gets_a_run_step_and_without_it_does_not() -> None:
    manifests = {"requirements.txt": "django==5.0\n"}
    assert "python manage.py runserver" in commands(facts(manifests, ["manage.py"]))
    assert "python manage.py runserver" not in commands(facts(manifests, ["other.py"]))


def test_django_in_a_subfolder_looks_for_manage_py_there() -> None:
    manifests = {"backend/requirements.txt": "django==5.0\n"}
    result = facts(manifests, ["backend/manage.py"])
    assert commands(result) == [
        "cd backend && pip install -r requirements.txt",
        "cd backend && python manage.py runserver",
    ]


def test_pyproject_console_scripts_and_installers() -> None:
    plain = '[project]\nname = "x"\n[project.scripts]\nmycli = "x.cli:main"\n'
    assert commands(facts({"pyproject.toml": plain})) == ["pip install .", "mycli"]
    poetry = '[tool.poetry]\nname = "x"\n[tool.poetry.dependencies]\nflask = "^3.0"\n'
    result = facts({"pyproject.toml": poetry})
    assert commands(result) == ["poetry install"] and names(result.frameworks) == ["Flask"]


def test_flask_alone_is_not_given_a_made_up_run_command() -> None:
    result = facts({"requirements.txt": "flask\n"}, ["requirements.txt", "app.py"])
    assert not any("flask run" in c or "python" in c for c in commands(result))


# ---- edges ----------------------------------------------------------------------------------


def test_broken_manifests_are_ignored_not_errors() -> None:
    result = facts({"package.json": "{not json", "pyproject.toml": "= = =", "requirements.txt": ""})
    assert result.frameworks == [] and result.tools == []
    assert commands(result) == ["pip install -r requirements.txt"]


def test_json_that_is_not_an_object_is_ignored() -> None:
    assert commands(facts({"package.json": "[1, 2]"})) == []


def test_manifests_deeper_than_two_folders_are_ignored() -> None:
    deep = json.dumps({"dependencies": {"react": "18.0.0"}})
    assert facts({"a/b/c/package.json": deep}).manifests == []
    assert facts({"a/b/package.json": deep}).manifests == ["a/b/package.json"]


def test_the_root_manifest_comes_first_and_duplicate_commands_are_listed_once() -> None:
    package = json.dumps({"dependencies": {"react": "18.0.0"}})
    result = facts({"web/package.json": package, "package.json": package})
    assert result.manifests == ["package.json", "web/package.json"]
    assert commands(result) == ["npm install", "cd web && npm install"]
    assert names(result.frameworks) == ["React"] and result.frameworks[0].source == "package.json"


def test_no_manifests_means_empty_facts() -> None:
    result = facts({})
    assert (result.frameworks, result.tools, result.manifests, result.steps) == ([], [], [], [])


def test_every_step_names_the_manifest_it_came_from() -> None:
    result = facts({"requirements.txt": "pytest\n"})
    assert {step.source for step in result.steps} == {"requirements.txt"}
    assert result.steps_list()[0] == {
        "label": "Install",
        "command": "pip install -r requirements.txt",
        "source": "requirements.txt",
    }


def test_the_step_list_is_bounded() -> None:
    manifests = {f"p{i}/package.json": json.dumps({"scripts": {"dev": "x"}}) for i in range(20)}
    assert len(facts(manifests).steps) == 12


# ---- languages ------------------------------------------------------------------------------


def test_languages_are_ranked_by_lines_with_their_share() -> None:
    files = [("python", 300), ("typescript", 100), ("python", 100), (None, 999), ("go", 0)]
    assert languages_by_size(files) == [
        {"name": "python", "loc": 400, "share": 0.8},
        {"name": "typescript", "loc": 100, "share": 0.2},
    ]
    assert languages_by_size([]) == []
    assert len(languages_by_size([(f"l{i}", 10 + i) for i in range(9)])) == 5
