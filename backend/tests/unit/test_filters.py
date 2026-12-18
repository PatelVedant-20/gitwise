from pathlib import Path, PurePosixPath

import pytest

from app.services.filters import (
    FilterStats,
    SkipReason,
    classify_path,
    count_lines,
    decode,
    iter_source_files,
    read_source,
    split_lines,
)


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("node_modules/left-pad/index.js", SkipReason.IGNORED_DIR),
        ("web/node_modules/x/y.js", SkipReason.IGNORED_DIR),
        ("vendor/lib/a.go", SkipReason.IGNORED_DIR),
        ("dist/app.js", SkipReason.IGNORED_DIR),
        ("build/out.py", SkipReason.IGNORED_DIR),
        (".git/config", SkipReason.IGNORED_DIR),
        ("pkg/__pycache__/a.cpython-312.pyc", SkipReason.IGNORED_DIR),
        ("package-lock.json", SkipReason.LOCKFILE),
        ("app/yarn.lock", SkipReason.LOCKFILE),
        ("uv.lock", SkipReason.LOCKFILE),
        ("go.sum", SkipReason.LOCKFILE),
        ("static/app.min.js", SkipReason.MINIFIED),
        ("static/app.js.map", SkipReason.MINIFIED),
        ("src/main.py", None),
        ("src/builder.py", None),  # "build" only matches a whole folder name
        ("src/distance.ts", None),
        ("go.mod", None),
        ("package.json", None),
    ],
)
def test_classify_path(path: str, reason: SkipReason | None) -> None:
    assert classify_path(PurePosixPath(path)) == reason


def test_a_file_named_like_an_ignored_dir_is_kept() -> None:
    assert classify_path(PurePosixPath("docs/build")) is None


def test_line_counting_matches_editors() -> None:
    assert count_lines("") == 0
    assert count_lines("a") == 1
    assert count_lines("a\n") == 1
    assert count_lines("a\nb") == 2
    assert count_lines("a\nb\n") == 2
    assert count_lines("\n") == 1
    assert count_lines("\n\n") == 2


def test_split_lines_only_splits_on_newline() -> None:
    assert split_lines("") == []
    assert split_lines("a\nb\n") == ["a", "b"]
    assert split_lines("a\nb") == ["a", "b"]
    assert split_lines("a\n\nb") == ["a", "", "b"]
    # Form feed and Unicode line separators are not line breaks for citations.
    assert split_lines("a\x0cb c\nd") == ["a\x0cb c", "d"]
    assert len(split_lines("x\n" * 7)) == count_lines("x\n" * 7)


def test_decode_normalises_line_endings() -> None:
    assert decode(b"a\r\nb\rc\n") == "a\nb\nc\n"


def test_decode_strips_a_bom() -> None:
    assert decode(b"\xef\xbb\xbfhello") == "hello"


def test_decode_handles_latin1_without_crashing() -> None:
    text = decode("caf\xe9 au lait\n".encode("latin-1"))
    assert text is not None
    assert text.startswith("caf")
    assert "au lait" in text


def test_decode_rejects_mostly_invalid_bytes() -> None:
    assert decode(bytes(range(128, 256)) * 10) is None


def test_decode_rejects_null_bytes_in_the_first_8kb() -> None:
    assert decode(b"PK\x03\x04\x00\x00binary") is None
    assert decode(b"a" * 100 + b"\x00") is None


def test_decode_empty() -> None:
    assert decode(b"") == ""


def write(root: Path, relative: str, data: bytes | str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


def test_read_source_returns_text_and_loc(tmp_path: Path) -> None:
    write(tmp_path, "a.py", "x = 1\r\ny = 2\r\n")
    result = read_source(tmp_path / "a.py", PurePosixPath("a.py"))
    assert not isinstance(result, SkipReason)
    assert (result.path, result.text, result.loc) == ("a.py", "x = 1\ny = 2\n", 2)


def test_read_source_size_limit(tmp_path: Path) -> None:
    write(tmp_path, "ok.txt", ("a" * 80 + "\n") * 6000)
    write(tmp_path, "big.txt", ("a" * 80 + "\n") * 7000)
    assert not isinstance(read_source(tmp_path / "ok.txt", PurePosixPath("ok.txt")), SkipReason)
    assert read_source(tmp_path / "big.txt", PurePosixPath("big.txt")) == SkipReason.TOO_LARGE


def test_very_long_lines_mean_minified(tmp_path: Path) -> None:
    write(tmp_path, "bundle.js", "var a=" + "1," * 2000 + "0;\n")
    assert read_source(tmp_path / "bundle.js", PurePosixPath("bundle.js")) == SkipReason.MINIFIED


def test_binary_file_is_skipped(tmp_path: Path) -> None:
    write(tmp_path, "logo.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    assert read_source(tmp_path / "logo.png", PurePosixPath("logo.png")) == SkipReason.BINARY


def test_empty_file_is_kept_with_zero_loc(tmp_path: Path) -> None:
    write(tmp_path, "pkg/__init__.py", "")
    result = read_source(tmp_path / "pkg/__init__.py", PurePosixPath("pkg/__init__.py"))
    assert not isinstance(result, SkipReason)
    assert result.loc == 0


def test_iter_source_files_filters_and_orders(tmp_path: Path) -> None:
    write(tmp_path, "src/b.py", "b = 1\n")
    write(tmp_path, "src/a.py", "a = 1\n")
    write(tmp_path, "node_modules/x/index.js", "x\n")
    write(tmp_path, ".git/HEAD", "ref\n")
    write(tmp_path, "package-lock.json", "{}\n")
    write(tmp_path, "img.bin", b"\x00\x01\x02")
    write(tmp_path, "latin.txt", "caf\xe9\n".encode("latin-1"))
    stats = FilterStats()
    paths = [f.path for f in iter_source_files(tmp_path, stats)]
    assert paths == ["latin.txt", "src/a.py", "src/b.py"]
    assert stats.kept == 3
    assert stats.skipped[SkipReason.BINARY] == 1
    assert stats.skipped[SkipReason.LOCKFILE] == 1
    # Ignored folders are pruned, so their files are never even counted.
    assert SkipReason.IGNORED_DIR not in stats.skipped


def test_iter_source_files_is_lazy(tmp_path: Path) -> None:
    for i in range(3):
        write(tmp_path, f"f{i}.txt", "x\n")
    iterator = iter_source_files(tmp_path)
    assert next(iterator).path == "f0.txt"  # Reading one file does not read the rest.
