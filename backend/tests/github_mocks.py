"""respx routes for the GitHub endpoints an import touches."""

import respx

API = "https://api.github.com"
SHA_A = "a" * 40
SHA_B = "b" * 40


def mock_github(
    owner: str = "pallets",
    name: str = "flask",
    *,
    size_kb: int = 1024,
    files: int = 10,
    sha: str = SHA_A,
    truncated: bool = False,
    private: bool = False,
    alias: str | None = None,
) -> respx.MockRouter:
    """`alias` is another spelling (for example "Pallets/Flask") GitHub resolves to the repo."""
    router = respx.mock(assert_all_called=False)
    payload = {
        "name": name,
        "owner": {"login": owner},
        "size": size_kb,
        "default_branch": "main",
        "private": private,
        "visibility": "private" if private else "public",
        "archived": False,
    }
    router.get(f"{API}/repos/{owner}/{name}").respond(json=payload)
    if alias:
        router.get(f"{API}/repos/{alias}").respond(json=payload)
    router.get(f"{API}/repos/{owner}/{name}/commits/main").respond(text=sha)
    router.get(f"{API}/repos/{owner}/{name}/git/trees/{sha}").respond(
        json={"tree": [{"type": "blob"}] * files, "truncated": truncated}
    )
    return router
