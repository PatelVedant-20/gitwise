"""What a repository is made of and how to run it, read from its manifests as text.

Everything here is deterministic: the same files give the same answer, and nothing is
guessed. The language model only writes prose about these facts (services/summary.py); it
never decides which framework is used or which command runs the project.

A run command is reported only when a manifest states it: an `npm` script, a console script
in pyproject.toml, or Django's `manage.py` next to a Django dependency. Otherwise there is no
run step, which is honest and better than a command that may not work.
"""

import json
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from app.analysis.manifests import Dependency, parse_manifest

# Order matters: the first match in a table is listed first (Next.js before React).
_NPM_FRAMEWORKS = {
    "next": "Next.js",
    "nuxt": "Nuxt",
    "@sveltejs/kit": "SvelteKit",
    "@remix-run/react": "Remix",
    "gatsby": "Gatsby",
    "react-native": "React Native",
    "electron": "Electron",
    "@angular/core": "Angular",
    "@nestjs/core": "NestJS",
    "react": "React",
    "vue": "Vue",
    "svelte": "Svelte",
    "solid-js": "Solid",
    "express": "Express",
    "fastify": "Fastify",
    "koa": "Koa",
    "hono": "Hono",
}
_NPM_TOOLS = {
    "vite": "Vite",
    "webpack": "webpack",
    "rollup": "Rollup",
    "esbuild": "esbuild",
    "parcel": "Parcel",
    "tailwindcss": "Tailwind CSS",
    "jest": "Jest",
    "vitest": "Vitest",
    "mocha": "Mocha",
    "playwright": "Playwright",
    "@playwright/test": "Playwright",
    "cypress": "Cypress",
    "typescript": "TypeScript",
}
_PY_FRAMEWORKS = {
    "django": "Django",
    "flask": "Flask",
    "fastapi": "FastAPI",
    "starlette": "Starlette",
    "tornado": "Tornado",
    "pyramid": "Pyramid",
    "sanic": "Sanic",
    "aiohttp": "aiohttp",
    "streamlit": "Streamlit",
    "gradio": "Gradio",
}
_PY_TOOLS = {
    "celery": "Celery",
    "sqlalchemy": "SQLAlchemy",
    "pydantic": "Pydantic",
    "pytest": "pytest",
    "numpy": "NumPy",
    "pandas": "pandas",
    "torch": "PyTorch",
    "tensorflow": "TensorFlow",
    "scikit-learn": "scikit-learn",
}

# Scripts worth showing, in this order. Anything else in package.json is left out.
_NPM_SCRIPTS = (
    ("dev", "Run (development)"),
    ("start", "Run"),
    ("build", "Build"),
    ("test", "Test"),
)
# npm has short forms for these two.
_NPM_SHORT = {"test": "npm test", "start": "npm start"}
MAX_STEPS = 12
MAX_MANIFEST_DEPTH = 2  # Root or up to two folders down: `web/package.json`, `apps/web/...`


@dataclass(frozen=True)
class Item:
    name: str
    version: str | None
    source: str  # The manifest the fact comes from

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "version": self.version, "source": self.source}


@dataclass(frozen=True)
class Step:
    label: str
    command: str
    source: str

    def as_dict(self) -> dict[str, str]:
        return {"label": self.label, "command": self.command, "source": self.source}


@dataclass(frozen=True)
class StackFacts:
    languages: list[dict[str, Any]]
    frameworks: list[Item]
    tools: list[Item]
    manifests: list[str]
    steps: list[Step]

    def stack_dict(self) -> dict[str, Any]:
        return {
            "languages": self.languages,
            "frameworks": [item.as_dict() for item in self.frameworks],
            "tools": [item.as_dict() for item in self.tools],
            "manifests": self.manifests,
        }

    def steps_list(self) -> list[dict[str, str]]:
        return [step.as_dict() for step in self.steps]


def manifest_depth(path: str) -> int:
    return len(PurePosixPath(path).parts) - 1


def languages_by_size(
    files: Iterable[tuple[str | None, int]], limit: int = 5
) -> list[dict[str, Any]]:
    """Languages by lines of code, with each one's share of all counted lines."""
    totals: dict[str, int] = {}
    for language, loc in files:
        if language and loc > 0:
            totals[language] = totals.get(language, 0) + loc
    grand = sum(totals.values())
    ranked = sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]
    return [
        {"name": name, "loc": loc, "share": round(loc / grand, 3) if grand else 0.0}
        for name, loc in ranked
    ]


def detect_stack(
    manifests: Mapping[str, str],
    paths: Iterable[str],
    languages: list[dict[str, Any]],
) -> StackFacts:
    """Facts from the given manifests (path to text) and the repository's file paths."""
    known = set(paths)
    ordered = sorted(
        (p for p in manifests if manifest_depth(p) <= MAX_MANIFEST_DEPTH),
        key=lambda p: (manifest_depth(p), p),
    )
    frameworks: dict[str, Item] = {}
    tools: dict[str, Item] = {}
    steps: list[Step] = []
    used: list[str] = []

    for path in ordered:
        name = PurePosixPath(path).name.lower()
        dependencies = parse_manifest(path, manifests[path])
        by_name = {d.name.lower(): d for d in dependencies}
        if name == "package.json":
            used.append(path)
            _collect(by_name, _NPM_FRAMEWORKS, frameworks, path)
            _collect(by_name, _NPM_TOOLS, tools, path)
            steps += _npm_steps(path, manifests[path])
        else:
            used.append(path)
            _collect(by_name, _PY_FRAMEWORKS, frameworks, path)
            _collect(by_name, _PY_TOOLS, tools, path)
            steps += _python_steps(path, manifests[path], by_name, known)

    unique: dict[str, Step] = {}
    for step in steps:
        unique.setdefault(step.command, step)
    return StackFacts(
        languages=languages,
        frameworks=list(frameworks.values()),
        tools=list(tools.values()),
        manifests=used,
        steps=list(unique.values())[:MAX_STEPS],
    )


def _collect(
    found: Mapping[str, Dependency],
    table: Mapping[str, str],
    into: dict[str, Item],
    source: str,
) -> None:
    for key, label in table.items():
        dependency = found.get(key)
        if dependency is not None and label not in into:
            into[label] = Item(label, dependency.declared, source)


def _prefix(manifest: str) -> str:
    folder = str(PurePosixPath(manifest).parent)
    return "" if folder == "." else f"cd {folder} && "


def _npm_steps(path: str, text: str) -> list[Step]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    prefix = _prefix(path)
    steps = [Step("Install", f"{prefix}npm install", path)]
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        for script, label in _NPM_SCRIPTS:
            if isinstance(scripts.get(script), str):
                command = (
                    "npm test"
                    if script == "test"
                    else "npm start"
                    if script == "start"
                    else f"npm run {script}"
                )
                steps.append(Step(label, f"{prefix}{command}", path))
    return steps


def _python_steps(
    path: str, text: str, dependencies: Mapping[str, Dependency], known: set[str]
) -> list[Step]:
    name = PurePosixPath(path).name.lower()
    folder = str(PurePosixPath(path).parent)
    prefix = _prefix(path)
    steps: list[Step] = []
    if name == "pyproject.toml":
        try:
            data = tomllib.loads(text)
        except ValueError:
            return []
        poetry = data.get("tool", {}).get("poetry") if isinstance(data.get("tool"), dict) else None
        has_project = isinstance(data.get("project"), dict)
        if poetry is not None:
            steps.append(Step("Install", f"{prefix}poetry install", path))
        elif has_project:
            steps.append(Step("Install", f"{prefix}pip install .", path))
        scripts = data.get("project", {}).get("scripts") if has_project else None
        if isinstance(scripts, dict):
            for script in list(scripts)[:3]:
                steps.append(Step("Run", f"{prefix}{script}", path))
    else:
        steps.append(Step("Install", f"{prefix}pip install -r {PurePosixPath(path).name}", path))

    if "django" in dependencies:
        manage = f"{folder}/manage.py" if folder != "." else "manage.py"
        if manage in known:
            steps.append(Step("Run (development)", f"{prefix}python manage.py runserver", path))
    if "pytest" in dependencies:
        steps.append(Step("Test", f"{prefix}pytest", path))
    return steps
