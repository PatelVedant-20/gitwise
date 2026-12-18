"""GitHub REST client. One of the four modules allowed to make network calls.

Phase 4 needs: repository metadata, the latest commit SHA, a file count and the zipball
URL (built here, downloaded later by services/download.py). Listing commits for the
history features is planned but not built yet.
"""

import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.config import Settings
from app.core.errors import AppError

logger = logging.getLogger("app.github")

API_BASE_URL = "https://api.github.com"
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def build_http_client(settings: Settings) -> httpx.AsyncClient:
    """The shared HTTP client. Sends GITHUB_TOKEN when set (5000 requests an hour, not 60)."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "gitwise",
    }
    token = settings.github_token.get_secret_value()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(
        base_url=API_BASE_URL,
        headers=headers,
        timeout=httpx.Timeout(10.0, connect=5.0),
        follow_redirects=True,  # GitHub redirects renamed repositories.
    )


class _OwnerPayload(BaseModel):
    login: str


class _RepoPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    owner: _OwnerPayload
    size: int
    default_branch: str
    private: bool = False
    visibility: str = "public"
    archived: bool = False


class _TreeEntry(BaseModel):
    type: str


class _TreePayload(BaseModel):
    tree: list[_TreeEntry]
    truncated: bool = False


@dataclass(frozen=True)
class RepoMetadata:
    owner: str  # canonical casing from GitHub
    name: str
    size_kb: int
    default_branch: str
    visibility: str
    archived: bool


@dataclass(frozen=True)
class RepoTree:
    file_count: int
    # GitHub cuts very large trees off, so the count is then only a lower bound.
    truncated: bool


class GitHubClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def get_repo_metadata(self, owner: str, name: str) -> RepoMetadata:
        response = await self._get(f"/repos/{_seg(owner)}/{_seg(name)}")
        payload = self._parse(_RepoPayload, response)
        if payload.private or payload.visibility != "public":
            raise AppError("repo_private", "Only public repositories can be imported.", 403)
        return RepoMetadata(
            owner=payload.owner.login,
            name=payload.name,
            size_kb=payload.size,
            default_branch=payload.default_branch,
            visibility=payload.visibility,
            archived=payload.archived,
        )

    async def get_latest_sha(self, owner: str, name: str, branch: str) -> str:
        # The .sha media type returns just the 40-character SHA, not the whole commit.
        response = await self._get(
            f"/repos/{_seg(owner)}/{_seg(name)}/commits/{quote(branch, safe='/')}",
            headers={"Accept": "application/vnd.github.sha"},
            empty_repo_ok=False,
        )
        sha = response.text.strip()
        if not _SHA_RE.fullmatch(sha):
            logger.error("unexpected sha response", extra={"body": sha[:80]})
            raise _unavailable()
        return sha

    async def get_tree(self, owner: str, name: str, sha: str) -> RepoTree:
        """Count the files (blobs) at a commit without downloading any of them."""
        _check_sha(sha)
        response = await self._get(
            f"/repos/{_seg(owner)}/{_seg(name)}/git/trees/{sha}", params={"recursive": "1"}
        )
        payload = self._parse(_TreePayload, response)
        files = sum(1 for entry in payload.tree if entry.type == "blob")
        return RepoTree(file_count=files, truncated=payload.truncated)

    def zipball_url(self, owner: str, name: str, sha: str) -> str:
        """Build the archive URL for a pinned commit. Nothing is fetched here."""
        _check_sha(sha)
        return f"{API_BASE_URL}/repos/{_seg(owner)}/{_seg(name)}/zipball/{sha}"

    async def _get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        empty_repo_ok: bool = True,
    ) -> httpx.Response:
        try:
            response = await self._http.get(path, headers=headers, params=params)
        except httpx.HTTPError as exc:
            logger.warning("github request failed", extra={"error": type(exc).__name__})
            raise _unavailable() from None
        if response.is_success:
            return response
        raise _map_error(response, empty_repo_ok)

    @staticmethod
    def _parse[T: BaseModel](model: type[T], response: httpx.Response) -> T:
        try:
            return model.model_validate(response.json())
        except (ValueError, ValidationError):
            logger.error("unexpected github payload", extra={"model": model.__name__})
            raise _unavailable() from None


def _seg(value: str) -> str:
    """One URL path segment: nothing in it may add slashes or navigate with dots."""
    if value in {"", ".", ".."}:
        raise ValueError("invalid path segment")
    return quote(value, safe="")


def _check_sha(sha: str) -> None:
    if not _SHA_RE.fullmatch(sha):
        raise ValueError("sha must be 40 lowercase hex characters")


def _unavailable() -> AppError:
    return AppError("github_unavailable", "GitHub is not reachable right now. Try again.", 502)


def _map_error(response: httpx.Response, empty_repo_ok: bool) -> AppError:
    status = response.status_code
    headers = response.headers
    rate_limited = status == 429 or (
        status == 403 and (headers.get("x-ratelimit-remaining") == "0" or "retry-after" in headers)
    )
    if rate_limited:
        return _rate_limited(headers)
    if status == 404:
        return AppError("repo_not_found", "Repository not found. Check the URL.", 404)
    if status == 409 and not empty_repo_ok:
        return AppError("repo_empty", "The repository has no commits.", 422)
    if status in (403, 451):
        # Blocked or access-restricted: not something a public import can use.
        return AppError("repo_private", "Only public repositories can be imported.", 403)
    # 401 here means our GITHUB_TOKEN is bad. That is our problem, not the user's.
    logger.error("unexpected github status", extra={"status": status})
    return _unavailable()


def _rate_limited(headers: httpx.Headers) -> AppError:
    retry_after = 60
    reset_note = ""
    if "retry-after" in headers and headers["retry-after"].isdigit():
        retry_after = int(headers["retry-after"])
    elif headers.get("x-ratelimit-reset", "").isdigit():
        reset_at = int(headers["x-ratelimit-reset"])
        retry_after = max(reset_at - int(time.time()), 1)
        reset_note = f" Resets at {time.strftime('%H:%M:%S', time.gmtime(reset_at))} UTC."
    retry_after = min(max(retry_after, 1), 3600)
    return AppError(
        "github_rate_limited",
        f"GitHub rate limit reached.{reset_note} Try again in {retry_after} seconds.",
        503,
        {"Retry-After": str(retry_after)},
    )
