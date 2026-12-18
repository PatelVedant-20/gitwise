"""The sample repository used across the ingestion and analysis tests.

Most of it is committed under tests/fixtures/sample_repo. A few parts are generated here,
because they cannot live in git: secret-looking strings (gitleaks and GitHub push protection
would reject them), node_modules (ignored), and a file of more than 500 lines.
"""

import io
import shutil
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import respx

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "sample_repo"

# Built from parts so no secret-looking literal exists in the source.
FAKE_AWS_KEY = "AKIA" + "IOSFODNN7" + "EXAMPLE"
FAKE_GITHUB_TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6q7R8"
FAKE_PASSWORD = "correct-horse-" + "battery-staple"


def fake_secrets() -> dict[str, str]:
    """One fake value per secret type, assembled at run time from fragments."""
    return {
        "aws_access_key": FAKE_AWS_KEY,
        "github_token": FAKE_GITHUB_TOKEN,
        "slack_token": "xox" + "b-" + "123456789012-" + "abcdefghijkl",
        "stripe_key": "sk_" + "live_" + "abcdefghijklmnopqrstuvwx",
        "google_api_key": "AIza" + ("Sy" + "A1b2C3d4" * 5)[:35],
        "sendgrid_key": "SG." + "a" * 22 + "." + "b" * 43,
        "npm_token": "npm_" + "A1b2" * 9,
        "private_key": "-----BEGIN " + "RSA PRIVATE KEY" + "-----",
    }


GENERATED_FILES: dict[str, str | bytes] = {
    # Secrets: three kinds, on known lines (line 3, 4 and 6).
    "app/settings_dev.py": (
        '"""Local settings."""\n'
        "\n"
        f'AWS_ACCESS_KEY_ID = "{FAKE_AWS_KEY}"\n'
        f'GITHUB_TOKEN = "{FAKE_GITHUB_TOKEN}"\n'
        "DEBUG = True\n"
        f'DB_PASSWORD = "{FAKE_PASSWORD}"\n'
    ),
    # More than 500 lines, but every function is trivial.
    "app/tables.py": "".join(f"def row_{i}():\n    return {i}\n\n" for i in range(175)),
    # Everything below must be filtered out.
    "node_modules/dep/index.js": "module.exports = 1;\n",
    "package-lock.json": '{"lockfileVersion": 3}\n',
    "dist/app.min.js": "var a=1;\n",
    "static/logo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00",
}

# Files that survive the noise filter.
INDEXED_FILES = [
    "README.md",
    "app/__init__.py",
    "app/main.py",
    "app/models.py",
    "app/service.py",
    "app/settings_dev.py",
    "app/tables.py",
    "app/utils.py",
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "tests/test_service.py",
    "web/a.ts",
    "web/api.ts",
    "web/b.ts",
    "web/components/Button.tsx",
    "web/format.ts",
    "web/index.ts",
    "web/render.ts",
]


def build_sample_repo(dest: Path, *, generated: bool = True) -> Path:
    """Copy the committed fixture into `dest`, plus the generated files."""
    shutil.copytree(FIXTURE_DIR, dest, ignore=shutil.ignore_patterns(".gitkeep", "__pycache__"))
    if generated:
        for relative, content in GENERATED_FILES.items():
            target = dest / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content if isinstance(content, bytes) else content.encode())
    return dest


def zip_sample_repo(root: Path, prefix: str = "o-n-ccc") -> bytes:
    """A GitHub-style zipball of `root`: everything under one top-level folder."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                archive.write(path, f"{prefix}/{path.relative_to(root).as_posix()}")
    return buffer.getvalue()


# ---- a fixed commit history for the sample repository -----------------------------------

# A Wednesday. The current week starts on Monday 2026-12-14.
HISTORY_NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
SAMPLE_COMMITS_URL = "https://api.github.com/repos/o/n/commits"


@dataclass(frozen=True)
class SampleCommit:
    number: int
    author: str
    hours_ago: int
    files: tuple[str, ...]
    merge: bool = False

    @property
    def sha(self) -> str:
        return f"{self.number:040x}"

    @property
    def committed_at(self) -> datetime:
        return HISTORY_NOW - timedelta(hours=self.hours_ago)


SAMPLE_COMMITS = [
    # The week of Mon 14 Dec
    SampleCommit(1, "ana", 2, ("app/service.py", "app/models.py")),
    SampleCommit(2, "ben", 26, ("app/service.py", "web/api.ts")),
    SampleCommit(3, "ana", 50, ("app/service.py", "app/utils.py", "README.md")),
    # The week of Mon 7 Dec
    SampleCommit(4, "cy", 216, ("web/api.ts", "web/format.ts")),
    SampleCommit(5, "ben", 220, ("app/service.py",)),
    # Sunday 6 Dec, so the week of Mon 30 Nov. A merge: counted, but its files are not read.
    SampleCommit(6, "ana", 240, ("app/models.py",), merge=True),
    # The week of Mon 23 Nov
    SampleCommit(7, "cy", 480, ("web/components/Button.tsx", "web/format.ts")),
    # The week of Mon 2 Nov
    SampleCommit(8, "ben", 960, ("app/utils.py",)),
    # 100 days back: outside the 12 week chart, inside the 6 month churn window
    SampleCommit(9, "ana", 2400, ("app/service.py", "app/main.py")),
]


def mock_sample_history(commits: list[SampleCommit] | None = None) -> None:
    """GitHub's commit list and per-commit files for SAMPLE_COMMITS, inside @respx.mock."""
    commits = SAMPLE_COMMITS if commits is None else commits
    listing = [
        {
            "sha": c.sha,
            "commit": {
                "author": {"name": c.author, "date": c.committed_at.strftime("%Y-%m-%dT%H:%M:%SZ")},
                "committer": {"date": c.committed_at.strftime("%Y-%m-%dT%H:%M:%SZ")},
            },
            "author": {"login": c.author},
            "parents": [{"sha": "p" * 40}] * (2 if c.merge else 1),
        }
        for c in commits
    ]
    respx.get(SAMPLE_COMMITS_URL).respond(json=listing)
    for c in commits:
        if not c.merge:
            body = {"files": [{"filename": path} for path in c.files]}
            respx.get(f"{SAMPLE_COMMITS_URL}/{c.sha}").respond(json=body)
