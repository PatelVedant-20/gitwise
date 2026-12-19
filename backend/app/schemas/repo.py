import re
from datetime import datetime
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.models import JobStage, RepoStatus

GITHUB_HOST = "github.com"
# The job error_code for a repository over the size or file limits.
TOO_LARGE_CODE = "repo_too_large"
# GitHub logins: alphanumerics and single hyphens, up to 39 characters.
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_FORBIDDEN_CHARS_RE = re.compile(r"[\s\\\x00-\x1f\x7f]")


def parse_github_url(raw: str) -> tuple[str, str]:
    """Return (owner, repo) from a GitHub repository URL, or raise ValueError.

    The host check is strict on purpose: this URL decides which server we talk to, so
    anything that is not exactly https://github.com/... is refused (SSRF defence).
    """
    url = raw.strip()
    if not url or _FORBIDDEN_CHARS_RE.search(url):
        raise ValueError("Enter a GitHub repository URL.")
    try:
        parsed = urlparse(url)
        # Reading .port validates it; a non-numeric port raises ValueError.
        port = parsed.port
    except ValueError:
        raise ValueError("Enter a valid GitHub repository URL.") from None

    if parsed.scheme != "https":
        raise ValueError("The URL must start with https://.")
    if parsed.hostname != GITHUB_HOST:
        raise ValueError("Only github.com repositories are supported.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("The URL must not contain credentials.")
    if port is not None:
        raise ValueError("The URL must not contain a port.")

    segments = parsed.path.rstrip("/").split("/")[1:]
    if len(segments) < 2 or not segments[0] or not segments[1]:
        raise ValueError("The URL must look like https://github.com/{owner}/{repo}.")
    owner, repo = segments[0], segments[1].removesuffix(".git")
    if not _OWNER_RE.fullmatch(owner) or not _REPO_RE.fullmatch(repo) or repo in {".", ".."}:
        raise ValueError("The owner or repository name is not valid.")
    return owner, repo


class RepoCreate(BaseModel):
    url: str

    @field_validator("url")
    @classmethod
    def normalize_url(cls, value: str) -> str:
        owner, repo = parse_github_url(value)
        return f"https://{GITHUB_HOST}/{owner}/{repo}"

    @property
    def owner_and_name(self) -> tuple[str, str]:
        return parse_github_url(self.url)


class RepoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner: str
    name: str
    default_branch: str
    commit_sha: str
    status: RepoStatus
    size_kb: int
    file_count: int
    indexed_at: datetime | None
    created_at: datetime


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    repo_id: int
    stage: JobStage
    progress: int
    # Set when stage is "failed", or while embedding waits for quota (`waiting_for_quota`).
    # Switch on the code; the message is for display.
    error_code: str | None
    error: str | None
    chunks_total: int | None = Field(
        default=None, description="Chunks stored for the repository. Null for older imports."
    )
    chunks_keyword_only: int | None = Field(
        default=None,
        description="Chunks searched by words only (tests, generated files, over the cap).",
    )
    chunks_capped: int | None = Field(
        default=None, description="Of those, how many were left out only because of the cap."
    )
    chunks_embedded: int | None = Field(
        default=None, description="Chunks embedded so far. Null until embedding starts."
    )
    chunks_to_embed: int | None = Field(
        default=None, description="Chunks that will be embedded: the 'y' of 'x of y'."
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def too_large(self) -> bool:
        """True when the repository was refused for its size or file count."""
        return self.error_code == TOO_LARGE_CODE


class RepoListItem(RepoOut):
    """A repository in the user's list, with what the dashboard shows beside it."""

    job: JobOut | None = Field(description="The import job: stage, progress and any message.")
    chunk_count: int
    languages: list[str] = Field(
        description="Up to three programming languages by lines of code, largest first."
    )
    description: str | None = Field(
        description="First sentence of the stored summary. Null until a summary exists."
    )


class ImportResponse(BaseModel):
    """202 for a new import, 200 when the commit is already indexed."""

    job_id: int
    repo_id: int
    repo: RepoOut
