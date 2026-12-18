"""The sample repository used across the ingestion and analysis tests.

Most of it is committed under tests/fixtures/sample_repo. A few parts are generated here,
because they cannot live in git: secret-looking strings (gitleaks and GitHub push protection
would reject them), node_modules (ignored), and a file of more than 500 lines.
"""

import io
import shutil
import zipfile
from pathlib import Path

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
