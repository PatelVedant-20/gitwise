"""Reads dependency manifests as text: package.json, requirements*.txt and pyproject.toml.

Nothing is installed or executed. A malformed manifest yields no dependencies, never an error.
"""

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal

Ecosystem = Literal["npm", "pypi"]

MAX_DEPENDENCIES_PER_MANIFEST = 500
# More than one major version behind means a gap of two or more.
OUTDATED_MAJORS = 2

_REQUIREMENTS_NAME = re.compile(r"^requirements([-_.][\w.-]+)?\.txt$", re.IGNORECASE)
_PEP508_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$")
_SPECIFIER = re.compile(r"(===|==|~=|!=|<=|>=|<|>)\s*([^\s,;]+)")
_VERSION = re.compile(r"^v?(\d+(?:\.(?:\d+|x|\*))*)", re.IGNORECASE)
_NPM_PROTOCOLS = ("git", "http", "file:", "link:", "workspace:", "npm:", "github:", "portal:")


@dataclass(frozen=True)
class Dependency:
    name: str
    ecosystem: Ecosystem
    manifest: str
    spec: str
    # The version the requirement is pinned to or held at, or None if it allows the latest.
    declared: str | None


def is_manifest(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return name in ("package.json", "pyproject.toml") or bool(_REQUIREMENTS_NAME.match(name))


def parse_manifest(path: str, text: str) -> list[Dependency]:
    name = PurePosixPath(path).name.lower()
    try:
        if name == "package.json":
            found = _parse_package_json(path, text)
        elif name == "pyproject.toml":
            found = _parse_pyproject(path, text)
        elif _REQUIREMENTS_NAME.match(name):
            found = _parse_requirements(path, text)
        else:
            return []
    except (ValueError, TypeError, KeyError, AttributeError):  # Bad JSON/TOML, odd shapes
        return []
    unique: dict[str, Dependency] = {}
    for dependency in found:
        unique.setdefault(dependency.name.lower(), dependency)  # First section wins
    return list(unique.values())[:MAX_DEPENDENCIES_PER_MANIFEST]


def major_of(version: str | None) -> int | None:
    match = _VERSION.match(version or "")
    return int(match.group(1).split(".")[0]) if match else None


def majors_behind(declared: str | None, latest: str | None) -> int | None:
    declared_major, latest_major = major_of(declared), major_of(latest)
    if declared_major is None or latest_major is None:
        return None
    return max(latest_major - declared_major, 0)


def is_outdated(behind: int | None) -> bool:
    return behind is not None and behind >= OUTDATED_MAJORS


# ---- package.json ----------------------------------------------------------------------


def _parse_package_json(path: str, text: str) -> list[Dependency]:
    data = json.loads(text)
    result: list[Dependency] = []
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        table = data.get(section) or {}
        for name, spec in table.items():
            if isinstance(name, str) and isinstance(spec, str):
                result.append(Dependency(name, "npm", path, spec, _npm_declared(spec)))
    return result


def _npm_declared(spec: str) -> str | None:
    """`^17.0.2`, `~1.2`, `1.x` and exact versions hold a major. `>=`, `*` and URLs do not."""
    text = spec.strip()
    if not text or text.lower().startswith(_NPM_PROTOCOLS) or "||" in text or " " in text:
        return None
    text = text.lstrip("=^~")
    if text[:1] in "<>":
        return None
    match = _VERSION.match(text)
    return match.group(1) if match else None


# ---- requirements.txt and PEP 508 ------------------------------------------------------


def _parse_requirements(path: str, text: str) -> list[Dependency]:
    result = []
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-")):  # Comments and options such as -r or -e
            continue
        dependency = _parse_requirement(path, line)
        if dependency is not None:
            result.append(dependency)
    return result


def _parse_requirement(path: str, requirement: str) -> Dependency | None:
    line = requirement.split(";", 1)[0].strip()  # Drop environment markers
    if "://" in line or line.startswith(("git+", ".", "/")) or " @ " in line:
        return None  # URL, VCS and local path requirements have no registry version
    match = _PEP508_NAME.match(line)
    if not match:
        return None
    name, _, rest = match.groups()
    spec = rest.strip().strip("()")
    return Dependency(name, "pypi", path, spec or "*", _python_declared(spec))


def _python_declared(spec: str) -> str | None:
    """`==1.2` and `~=1.2` pin a version. `>=1,<2` holds major 1. A bare `>=1` allows latest."""
    specifiers: list[tuple[str, str]] = _SPECIFIER.findall(spec)
    for operator, version in specifiers:
        if operator in ("==", "===", "~=") and _VERSION.match(version):
            return version
    has_upper = any(op in ("<", "<=") for op, _ in specifiers)
    if has_upper:
        for operator, version in specifiers:
            if operator == ">=" and _VERSION.match(version):
                return version
    return None


# ---- pyproject.toml --------------------------------------------------------------------


def _parse_pyproject(path: str, text: str) -> list[Dependency]:
    data = tomllib.loads(text)
    result: list[Dependency] = []

    def add_pep508(items: Any) -> None:
        for item in items if isinstance(items, list) else []:
            if isinstance(item, str):
                dependency = _parse_requirement(path, item)
                if dependency is not None:
                    result.append(dependency)

    project = data.get("project", {})
    add_pep508(project.get("dependencies"))
    for group in (project.get("optional-dependencies") or {}).values():
        add_pep508(group)
    for group in (data.get("dependency-groups") or {}).values():
        add_pep508(group)

    poetry = data.get("tool", {}).get("poetry", {})
    tables = [poetry.get("dependencies") or {}, poetry.get("dev-dependencies") or {}]
    tables += [g.get("dependencies") or {} for g in (poetry.get("group") or {}).values()]
    for table in tables:
        for name, value in table.items():
            if name.lower() == "python":
                continue
            spec = value.get("version") if isinstance(value, dict) else value
            if isinstance(spec, str):  # Lists (multiple constraints) and git tables are skipped
                result.append(Dependency(name, "pypi", path, spec, _npm_declared(spec)))
    return result
