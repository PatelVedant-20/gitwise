import io
import stat
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import respx

from app.core.config import Settings
from app.services.download import ExtractLimits, extract_zip, repo_snapshot
from app.services.ingest_errors import IngestError, RetryableError

SHA = "a" * 40
LIMITS = ExtractLimits(max_total_bytes=1024 * 1024, max_files=100)
ZIP_URL = f"https://api.github.com/repos/o/n/zipball/{SHA}"


def make_zip(path: Path, entries: dict[str, bytes], symlinks: dict[str, str] | None = None) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, target)
    return path


def zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def test_extracts_files_and_strips_the_top_folder(tmp_path: Path) -> None:
    archive = make_zip(
        tmp_path / "a.zip",
        {"o-n-abc/": b"", "o-n-abc/app.py": b"x = 1\n", "o-n-abc/pkg/mod.py": b"y = 2\n"},
    )
    stats = extract_zip(archive, tmp_path / "out", LIMITS)
    assert (tmp_path / "out" / "app.py").read_bytes() == b"x = 1\n"
    assert (tmp_path / "out" / "pkg" / "mod.py").read_bytes() == b"y = 2\n"
    assert stats.files == 2


@pytest.mark.parametrize(
    "name",
    [
        "top/../../evil.txt",
        "top/../../../etc/passwd",
        "/etc/passwd",
        "../evil.txt",
        "top/a/../../../evil.txt",
        "top\\..\\..\\evil.txt",
        "C:/windows/evil.txt",
    ],
)
def test_zip_slip_is_rejected(tmp_path: Path, name: str) -> None:
    archive = make_zip(tmp_path / "a.zip", {"top/ok.txt": b"fine", name: b"pwned"})
    out = tmp_path / "out"
    with pytest.raises(IngestError) as info:
        extract_zip(archive, out, LIMITS)
    assert info.value.code == "archive_unsafe"
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path.parent / "evil.txt").exists()


def test_symlinks_are_skipped_not_created(tmp_path: Path) -> None:
    archive = make_zip(
        tmp_path / "a.zip",
        {"top/real.txt": b"data"},
        symlinks={"top/link": "/etc/passwd", "top/dirlink": "../.."},
    )
    stats = extract_zip(archive, tmp_path / "out", LIMITS)
    assert stats.skipped_symlinks == 2
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["real.txt"]


def test_file_count_cap(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "a.zip", {f"top/f{i}.txt": b"x" for i in range(11)})
    with pytest.raises(IngestError) as info:
        extract_zip(archive, tmp_path / "out", ExtractLimits(1024, max_files=10))
    assert info.value.code == "repo_too_large"


def test_total_size_cap_counts_real_bytes(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "a.zip", {"top/a": b"a" * 600, "top/b": b"b" * 600})
    with pytest.raises(IngestError) as info:
        extract_zip(archive, tmp_path / "out", ExtractLimits(max_total_bytes=1000, max_files=10))
    assert info.value.code == "repo_too_large"


def test_size_exactly_at_the_cap_is_allowed(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "a.zip", {"top/a": b"a" * 500, "top/b": b"b" * 500})
    stats = extract_zip(archive, tmp_path / "out", ExtractLimits(max_total_bytes=1000, max_files=2))
    assert stats.bytes == 1000


def test_decompression_bomb_is_rejected(tmp_path: Path) -> None:
    # 5 MB of zeros deflates to a few KB: a ratio in the thousands.
    archive = make_zip(tmp_path / "a.zip", {"top/bomb.bin": b"\x00" * (5 * 1024 * 1024)})
    with pytest.raises(IngestError) as info:
        extract_zip(archive, tmp_path / "out", ExtractLimits(10**9, 100))
    assert info.value.code == "archive_unsafe"
    assert not (tmp_path / "out" / "bomb.bin").exists()


def test_not_a_zip(tmp_path: Path) -> None:
    bad = tmp_path / "a.zip"
    bad.write_bytes(b"<html>rate limited</html>")
    with pytest.raises(IngestError) as info:
        extract_zip(bad, tmp_path / "out", LIMITS)
    assert info.value.code == "archive_unsafe"


def test_empty_archive_extracts_nothing(tmp_path: Path) -> None:
    archive = make_zip(tmp_path / "a.zip", {})
    assert extract_zip(archive, tmp_path / "out", LIMITS).files == 0


def snapshot_settings() -> Settings:
    return Settings(max_extracted_mb=1, max_repo_files=50)


@respx.mock
async def test_snapshot_yields_files_and_cleans_up() -> None:
    respx.get(ZIP_URL).respond(content=zip_bytes({"o-n-abc/a.py": b"print(1)\n"}))
    async with repo_snapshot("o", "n", SHA, snapshot_settings()) as root:
        assert (root / "a.py").read_text() == "print(1)\n"
        workdir = root.parent
        assert workdir.exists()
    assert not workdir.exists()


@respx.mock
async def test_snapshot_cleans_up_when_the_body_fails() -> None:
    respx.get(ZIP_URL).respond(content=zip_bytes({"o-n-abc/a.py": b"x"}))
    workdir: Path | None = None
    with pytest.raises(RuntimeError):
        async with repo_snapshot("o", "n", SHA, snapshot_settings()) as root:
            workdir = root.parent
            raise RuntimeError("parse blew up")
    assert workdir is not None and not workdir.exists()


@respx.mock
async def test_snapshot_cleans_up_when_extraction_fails() -> None:
    respx.get(ZIP_URL).respond(content=zip_bytes({"o-n-abc/../../evil": b"x"}))
    created: list[Path] = []
    real_mkdtemp = __import__("tempfile").mkdtemp

    def spy(*args: object, **kwargs: object) -> str:
        path: str = real_mkdtemp(*args, **kwargs)
        created.append(Path(path))
        return path

    import app.services.download as download

    original = download.tempfile.mkdtemp
    download.tempfile.mkdtemp = spy  # type: ignore[assignment]
    try:
        with pytest.raises(IngestError):
            async with repo_snapshot("o", "n", SHA, snapshot_settings()):
                pass
    finally:
        download.tempfile.mkdtemp = original
    assert len(created) == 1 and not created[0].exists()


@respx.mock
async def test_snapshot_404_is_repo_not_found() -> None:
    respx.get(ZIP_URL).respond(404)
    with pytest.raises(IngestError) as info:
        async with repo_snapshot("o", "n", SHA, snapshot_settings()):
            pass
    assert info.value.code == "repo_not_found"


@respx.mock
@pytest.mark.parametrize("status", [403, 429, 500, 503])
async def test_snapshot_temporary_failures_are_retryable(status: int) -> None:
    respx.get(ZIP_URL).respond(status)
    with pytest.raises(RetryableError):
        async with repo_snapshot("o", "n", SHA, snapshot_settings()):
            pass


@respx.mock
async def test_snapshot_network_error_is_retryable() -> None:
    respx.get(ZIP_URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(RetryableError):
        async with repo_snapshot("o", "n", SHA, snapshot_settings()):
            pass


@respx.mock
async def test_snapshot_rejects_an_oversized_download() -> None:
    respx.get(ZIP_URL).respond(content=b"\x00" * (2 * 1024 * 1024))  # cap is 1 MB
    with pytest.raises(IngestError) as info:
        async with repo_snapshot("o", "n", SHA, snapshot_settings()):
            pass
    assert info.value.code == "repo_too_large"


@respx.mock
async def test_snapshot_follows_the_redirect_to_codeload() -> None:
    respx.get(ZIP_URL).respond(
        302, headers={"location": "https://codeload.github.com/o/n/legacy.zip/abc"}
    )
    respx.get("https://codeload.github.com/o/n/legacy.zip/abc").respond(
        content=zip_bytes({"o-n-abc/a.py": b"1"})
    )
    async with repo_snapshot("o", "n", SHA, snapshot_settings()) as root:
        assert (root / "a.py").exists()


async def test_snapshot_rejects_a_non_sha() -> None:
    with pytest.raises(ValueError):
        async with repo_snapshot("o", "n", "main", snapshot_settings()):
            pass


@respx.mock
@pytest.mark.parametrize("status", [400, 410, 418, 451])
async def test_snapshot_other_client_errors_are_a_plain_download_failure(status: int) -> None:
    respx.get(ZIP_URL).respond(status)
    with pytest.raises(IngestError) as info:
        async with repo_snapshot("o", "n", SHA, snapshot_settings()):
            pass
    assert info.value.code == "download_failed"


@respx.mock
async def test_snapshot_stops_a_stream_that_never_says_how_big_it_is() -> None:
    """No Content-Length header (a chunked reply), so only counting the bytes can stop it."""

    async def endless() -> AsyncIterator[bytes]:
        for _ in range(50):
            yield b"\x00" * (64 * 1024)  # 3.2 MB in all, the cap is 1 MB

    respx.get(ZIP_URL).mock(return_value=httpx.Response(200, content=endless()))
    with pytest.raises(IngestError) as info:
        async with repo_snapshot("o", "n", SHA, snapshot_settings()):
            pass
    assert info.value.code == "repo_too_large"
