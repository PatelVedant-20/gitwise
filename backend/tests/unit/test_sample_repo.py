"""Known answers for the sample repository: files, symbols, line ranges and imports."""

from pathlib import Path

import pytest

from app.services.filters import FilterStats, SkipReason, SourceText, iter_source_files
from app.services.graph import Edge, PathIndex, extract_imports, resolve_imports
from app.services.parser import chunk_file
from tests.sample_repo import INDEXED_FILES, build_sample_repo


@pytest.fixture(scope="module")
def sources(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, SourceText], FilterStats]:
    root = build_sample_repo(tmp_path_factory.mktemp("sample") / "repo")
    stats = FilterStats()
    return {s.path: s for s in iter_source_files(root, stats)}, stats


def test_noise_filter_keeps_exactly_the_real_files(
    sources: tuple[dict[str, SourceText], FilterStats],
) -> None:
    files, stats = sources
    assert sorted(files) == sorted(INDEXED_FILES)
    # node_modules and dist are never entered; the lockfile and the PNG are filtered.
    assert stats.skipped == {SkipReason.LOCKFILE: 1, SkipReason.BINARY: 1}


def test_every_chunk_slices_back_to_its_source_lines(
    sources: tuple[dict[str, SourceText], FilterStats],
) -> None:
    """Citations depend on this: chunk lines are 1-based, inclusive and exact."""
    files, _ = sources
    checked = 0
    for path, source in files.items():
        lines = source.text.split("\n")  # deliberately not the project's own helper
        for chunk in chunk_file(path, source.text):
            assert 1 <= chunk.start_line <= chunk.end_line <= source.loc, (path, chunk)
            assert chunk.content == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
            checked += 1
    assert checked > 50


def symbols(files: dict[str, SourceText], path: str) -> dict[str, tuple[str, int, int]]:
    return {
        c.symbol: (c.kind, c.start_line, c.end_line)
        for c in chunk_file(path, files[path].text)
        if c.symbol
    }


def test_python_symbols_and_ranges(sources: tuple[dict[str, SourceText], FilterStats]) -> None:
    files, _ = sources
    assert symbols(files, "app/service.py") == {
        "process": ("function", 7, 41),
        "describe": ("function", 44, 45),
        "refund": ("function", 48, 53),
        "Ledger": ("class", 56, 56),
        "Ledger.__init__": ("method", 57, 58),
        "Ledger.add": ("method", 60, 61),
        "Ledger.balance": ("method", 63, 64),
    }
    assert symbols(files, "app/utils.py") == {
        "slugify": ("function", 11, 13),
        "clamp": ("function", 16, 17),
        "fetch": ("function", 20, 21),
        "home": ("function", 24, 25),
    }
    assert set(symbols(files, "app/models.py")) == {
        "Customer",
        "Order",
        "Order.__init__",
        "Order.total",
        "Order.summary",
    }


def test_typescript_symbols(sources: tuple[dict[str, SourceText], FilterStats]) -> None:
    files, _ = sources
    assert symbols(files, "web/api.ts") == {
        "fetchJson": ("function", 5, 8),
        "priceLabel": ("function", 10, 10),
        "Client": ("class", 12, 12),
        "Client.constructor": ("method", 13, 13),
        "Client.get": ("method", 15, 17),
    }
    assert symbols(files, "web/render.ts") == {
        "View": ("interface", 4, 6),
        "render": ("function", 8, 10),
    }
    assert symbols(files, "web/components/Button.tsx") == {"Button": ("function", 5, 7)}
    assert symbols(files, "web/format.ts") == {
        "formatPrice": ("function", 1, 3),
        "pad": ("function", 5, 5),
    }


def test_the_big_generated_file_has_one_chunk_per_function(
    sources: tuple[dict[str, SourceText], FilterStats],
) -> None:
    files, _ = sources
    assert files["app/tables.py"].loc == 525
    assert len(symbols(files, "app/tables.py")) == 175


def test_unparsed_text_files_become_windows(
    sources: tuple[dict[str, SourceText], FilterStats],
) -> None:
    files, _ = sources
    chunks = chunk_file("README.md", files["README.md"].text)
    assert [(c.kind, c.start_line, c.end_line) for c in chunks] == [("window", 1, 4)]
    assert chunk_file("app/__init__.py", files["app/__init__.py"].text) == []


def edges_of(files: dict[str, SourceText]) -> dict[str, set[str]]:
    index = PathIndex(files)
    result: dict[str, set[str]] = {}
    for path, source in files.items():
        found: list[Edge] = resolve_imports(path, extract_imports(path, source.text), index)
        if found:
            result[path] = {e.target_path or f"pkg:{e.external_pkg}" for e in found}
    return result


def test_dependency_edges(sources: tuple[dict[str, SourceText], FilterStats]) -> None:
    files, _ = sources
    assert edges_of(files) == {
        "app/main.py": {"app/service.py", "app/utils.py", "pkg:sys"},
        "app/models.py": {"app/service.py", "pkg:dataclasses"},
        "app/service.py": {"app/models.py", "app/utils.py"},
        "app/utils.py": {"pkg:os", "pkg:re", "pkg:requests"},
        "tests/test_service.py": {"app/service.py"},
        "web/a.ts": {"web/b.ts"},
        "web/b.ts": {"web/a.ts"},
        "web/api.ts": {"pkg:axios", "web/format.ts"},
        "web/index.ts": {"web/api.ts", "web/render.ts"},  # "./not-there" is skipped
        "web/render.ts": {"web/api.ts", "web/format.ts"},
        "web/components/Button.tsx": {"pkg:react", "web/format.ts"},
    }


def test_the_sample_repo_has_circular_imports(
    sources: tuple[dict[str, SourceText], FilterStats],
) -> None:
    edges = edges_of(sources[0])
    assert "app/models.py" in edges["app/service.py"] and "app/service.py" in edges["app/models.py"]
    assert "web/b.ts" in edges["web/a.ts"] and "web/a.ts" in edges["web/b.ts"]


def test_the_committed_fixture_is_never_modified_by_building_a_copy(tmp_path: Path) -> None:
    build_sample_repo(tmp_path / "copy")
    assert not (Path(__file__).parent.parent / "fixtures/sample_repo/node_modules").exists()
