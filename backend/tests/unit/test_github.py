import httpx
import pytest
import respx

from app.core.config import Settings
from app.core.errors import AppError
from app.services.github import GitHubClient, build_http_client

SHA = "a" * 40
REPO_URL = "https://api.github.com/repos/pallets/flask"


def repo_json(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "name": "flask",
        "owner": {"login": "pallets"},
        "size": 4321,
        "default_branch": "main",
        "private": False,
        "visibility": "public",
        "archived": False,
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def client() -> GitHubClient:
    return GitHubClient(build_http_client(Settings(github_token="")))  # type: ignore[arg-type]


@respx.mock
async def test_metadata(client: GitHubClient) -> None:
    respx.get(REPO_URL).respond(json=repo_json(archived=True))
    meta = await client.get_repo_metadata("pallets", "flask")
    assert (meta.owner, meta.name, meta.size_kb, meta.default_branch) == (
        "pallets",
        "flask",
        4321,
        "main",
    )
    assert meta.archived is True
    assert meta.visibility == "public"


@respx.mock
async def test_metadata_uses_canonical_casing(client: GitHubClient) -> None:
    respx.get("https://api.github.com/repos/PALLETS/Flask").respond(json=repo_json())
    meta = await client.get_repo_metadata("PALLETS", "Flask")
    assert (meta.owner, meta.name) == ("pallets", "flask")


@respx.mock
async def test_token_is_sent_when_configured() -> None:
    route = respx.get(REPO_URL).respond(json=repo_json())
    settings = Settings(github_token="ghp_test")  # type: ignore[arg-type]
    await GitHubClient(build_http_client(settings)).get_repo_metadata("pallets", "flask")
    assert route.calls.last.request.headers["authorization"] == "Bearer ghp_test"
    assert route.calls.last.request.headers["user-agent"] == "gitwise"


@respx.mock
async def test_no_authorization_header_without_token(client: GitHubClient) -> None:
    route = respx.get(REPO_URL).respond(json=repo_json())
    await client.get_repo_metadata("pallets", "flask")
    assert "authorization" not in route.calls.last.request.headers


async def error_of(coroutine: object) -> AppError:
    with pytest.raises(AppError) as info:
        await coroutine  # type: ignore[misc]
    return info.value


@respx.mock
async def test_404_is_repo_not_found(client: GitHubClient) -> None:
    respx.get(REPO_URL).respond(404, json={"message": "Not Found"})
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert (error.code, error.status) == ("repo_not_found", 404)


@respx.mock
@pytest.mark.parametrize("extra", [{"private": True}, {"visibility": "internal"}])
async def test_non_public_repo_is_repo_private(
    client: GitHubClient, extra: dict[str, object]
) -> None:
    respx.get(REPO_URL).respond(json=repo_json(**extra))
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "repo_private"


@respx.mock
async def test_403_with_exhausted_limit_is_github_rate_limited(client: GitHubClient) -> None:
    respx.get(REPO_URL).respond(
        403,
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "4102444800"},
        json={"message": "API rate limit exceeded"},
    )
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "github_rate_limited"
    assert "Resets at" in error.message
    assert error.headers["Retry-After"] == "3600"  # capped


@respx.mock
async def test_429_with_retry_after(client: GitHubClient) -> None:
    respx.get(REPO_URL).respond(429, headers={"retry-after": "42"})
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "github_rate_limited"
    assert error.headers["Retry-After"] == "42"


@respx.mock
async def test_plain_403_is_not_a_rate_limit(client: GitHubClient) -> None:
    respx.get(REPO_URL).respond(403, json={"message": "Repository access blocked"})
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "repo_private"


@respx.mock
async def test_network_error_is_github_unavailable(client: GitHubClient) -> None:
    respx.get(REPO_URL).mock(side_effect=httpx.ConnectError("boom"))
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert (error.code, error.status) == ("github_unavailable", 502)


@respx.mock
async def test_timeout_is_github_unavailable(client: GitHubClient) -> None:
    respx.get(REPO_URL).mock(side_effect=httpx.ReadTimeout("slow"))
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "github_unavailable"


@respx.mock
@pytest.mark.parametrize("status", [401, 500, 502, 503])
async def test_other_statuses_are_github_unavailable(client: GitHubClient, status: int) -> None:
    respx.get(REPO_URL).respond(status)
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "github_unavailable"


@respx.mock
async def test_malformed_payload_is_github_unavailable(client: GitHubClient) -> None:
    respx.get(REPO_URL).respond(json={"unexpected": True})
    error = await error_of(client.get_repo_metadata("pallets", "flask"))
    assert error.code == "github_unavailable"


@respx.mock
async def test_latest_sha(client: GitHubClient) -> None:
    route = respx.get(f"{REPO_URL}/commits/main").respond(text=SHA + "\n")
    assert await client.get_latest_sha("pallets", "flask", "main") == SHA
    assert route.calls.last.request.headers["accept"] == "application/vnd.github.sha"


@respx.mock
async def test_latest_sha_supports_slashes_in_branch(client: GitHubClient) -> None:
    respx.get(f"{REPO_URL}/commits/release/3.x").respond(text=SHA)
    assert await client.get_latest_sha("pallets", "flask", "release/3.x") == SHA


@respx.mock
async def test_empty_repo(client: GitHubClient) -> None:
    respx.get(f"{REPO_URL}/commits/main").respond(409, json={"message": "Git Repository is empty."})
    error = await error_of(client.get_latest_sha("pallets", "flask", "main"))
    assert (error.code, error.status) == ("repo_empty", 422)


@respx.mock
async def test_garbage_sha_is_rejected(client: GitHubClient) -> None:
    respx.get(f"{REPO_URL}/commits/main").respond(text="<html>nope</html>")
    error = await error_of(client.get_latest_sha("pallets", "flask", "main"))
    assert error.code == "github_unavailable"


@respx.mock
async def test_tree_counts_only_files(client: GitHubClient) -> None:
    respx.get(f"{REPO_URL}/git/trees/{SHA}", params={"recursive": "1"}).respond(
        json={
            "tree": [
                {"type": "blob"},
                {"type": "tree"},
                {"type": "blob"},
                {"type": "commit"},
            ],
            "truncated": False,
        }
    )
    tree = await client.get_tree("pallets", "flask", SHA)
    assert (tree.file_count, tree.truncated) == (2, False)


def test_zipball_url_is_built_without_a_request(client: GitHubClient) -> None:
    assert client.zipball_url("pallets", "flask", SHA) == f"{REPO_URL}/zipball/{SHA}"


@pytest.mark.parametrize("sha", ["main", "A" * 40, "a" * 39, "../x", ""])
def test_zipball_url_rejects_non_sha(client: GitHubClient, sha: str) -> None:
    with pytest.raises(ValueError):
        client.zipball_url("pallets", "flask", sha)


def test_zipball_url_escapes_path_segments(client: GitHubClient) -> None:
    assert client.zipball_url("a/b", "c", SHA) == (
        f"https://api.github.com/repos/a%2Fb/c/zipball/{SHA}"
    )


@pytest.mark.parametrize("segment", ["..", ".", ""])
def test_dot_segments_are_rejected(client: GitHubClient, segment: str) -> None:
    with pytest.raises(ValueError):
        client.zipball_url("pallets", segment, SHA)
