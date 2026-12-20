"""How many chunks a repository makes, and how many the embedding policy would embed.

Downloads a public repository at a commit from GitHub and runs the app's own file filters,
chunker and embedding policy (ADR-0017) on it. No model provider is called, and nothing is
stored. Used to pick evaluation repositories that fit the free embedding quota.

    uv run python -m evaluation.measure pallets/itsdangerous chalk/chalk
    uv run python -m evaluation.measure pallets/itsdangerous@<40-character sha>
"""

import asyncio
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

import httpx

from app.core.config import get_settings
from app.services.download import repo_snapshot
from app.services.embed_policy import plan_embedding
from app.services.filters import FilterStats, iter_source_files
from app.services.github import GitHubClient, build_http_client
from app.services.languages import grammar_for_path
from app.services.parser import chunk_file, parse_text


@dataclass(frozen=True)
class Measurement:
    repo: str
    sha: str
    license: str
    files: int
    chunks: int
    embedded: int  # What the policy would send for embedding, with the default cap
    keyword_only: int
    capped: int
    languages: dict[str, int]  # Embedded chunks by file extension


async def licence_of(http: httpx.AsyncClient, owner: str, name: str) -> str:
    response = await http.get(f"https://api.github.com/repos/{owner}/{name}")
    if response.status_code != 200:
        return "unknown"
    return str((response.json().get("license") or {}).get("spdx_id") or "none")


async def measure(spec: str) -> Measurement:
    repo, _, pinned = spec.partition("@")
    owner, _, name = repo.partition("/")
    settings = get_settings()
    http = build_http_client(settings)
    try:
        github = GitHubClient(http)
        if pinned:
            sha = pinned
        else:
            meta = await github.get_repo_metadata(owner, name)
            sha = await github.get_latest_sha(owner, name, meta.default_branch)
        licence = await licence_of(http, owner, name)
        async with repo_snapshot(owner, name, sha, settings, client=http) as root:
            rows: list[tuple[int, str]] = []
            files = 0
            for source in iter_source_files(root, FilterStats()):
                files += 1
                grammar = grammar_for_path(source.path)
                tree = parse_text(grammar, source.text) if grammar else None
                for _ in chunk_file(source.path, source.text, tree):
                    rows.append((len(rows), source.path))
        plan = plan_embedding(rows, settings.embed_max_chunks, skip_tests=settings.embed_skip_tests)
        skipped = set(plan.keyword_only)
        kinds = Counter(
            PurePosixPath(path).suffix or "(none)" for index, path in rows if index not in skipped
        )
        return Measurement(
            repo=repo,
            sha=sha,
            license=licence,
            files=files,
            chunks=plan.total,
            embedded=plan.embeddable,
            keyword_only=len(plan.keyword_only),
            capped=plan.capped,
            languages=dict(kinds.most_common(5)),
        )
    finally:
        await http.aclose()


async def main(specs: list[str]) -> None:
    print(f"{'repository':32} {'licence':10} {'files':>5} {'chunks':>6} {'embedded':>8}  sha")
    for spec in specs:
        try:
            m = await measure(spec)
        except Exception as error:  # One repository failing must not hide the others
            print(f"{spec:32} failed: {type(error).__name__}: {str(error)[:80]}")
            continue
        print(f"{m.repo:32} {m.license:10} {m.files:>5} {m.chunks:>6} {m.embedded:>8}  {m.sha}")
        print(f"{'':32} kinds embedded: {m.languages}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]) if len(sys.argv) > 1 else main([]))
