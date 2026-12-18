"""Download a repository snapshot and extract it safely. Allowed to make network calls.

The archive is untrusted input. Extraction never trusts names, sizes or modes in it, and
nothing from it is ever executed or imported: files are only read later as text.
"""

import asyncio
import logging
import shutil
import stat
import tempfile
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import httpx

from app.core.config import Settings
from app.services.github import GitHubClient, build_http_client
from app.services.ingest_errors import IngestError, RetryableError

logger = logging.getLogger("app.download")

CHUNK_SIZE = 64 * 1024
# A file that expands by more than this, and is not small, is treated as a zip bomb.
MAX_ENTRY_RATIO = 200
RATIO_CHECK_MIN_BYTES = 1024 * 1024


@dataclass(frozen=True)
class ExtractLimits:
    max_total_bytes: int
    max_files: int


@dataclass(frozen=True)
class ExtractStats:
    files: int
    bytes: int
    skipped_symlinks: int


def _unsafe(message: str) -> IngestError:
    return IngestError("archive_unsafe", message)


def _too_large(message: str) -> IngestError:
    return IngestError("repo_too_large", message)


def _safe_relative_path(name: str) -> PurePosixPath | None:
    """The entry's path without GitHub's top-level folder, or None for nothing to extract.

    Raises for names that try to escape the destination.
    """
    if "\x00" in name:
        raise _unsafe("The archive contains an invalid file name.")
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    parts = path.parts
    if path.is_absolute() or (parts and ":" in parts[0]) or ".." in parts:
        raise _unsafe("The archive contains a file outside its folder.")
    # GitHub puts everything under "{owner}-{repo}-{sha}/". Drop that folder.
    rest = parts[1:]
    if not rest:
        return None
    return PurePosixPath(*rest)


def extract_zip(zip_path: Path, dest: Path, limits: ExtractLimits) -> ExtractStats:
    """Extract regular files from `zip_path` into `dest`, enforcing every limit."""
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    files = total = symlinks = 0

    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise _unsafe("The repository archive is not a valid zip file.") from None

    with archive:
        for info in archive.infolist():
            relative = _safe_relative_path(info.filename)
            if relative is None or info.is_dir():
                continue
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                symlinks += 1  # A link could point anywhere; never create one.
                continue
            file_type = stat.S_IFMT(mode)
            if file_type and file_type != stat.S_IFREG:
                continue  # Devices, FIFOs and the like. Plain permission bits have no type.

            if files + 1 > limits.max_files:
                raise _too_large(f"The repository has more than {limits.max_files} files.")
            if info.file_size > limits.max_total_bytes - total:
                raise _too_large("The repository is too large once unpacked.")
            if (
                info.file_size > RATIO_CHECK_MIN_BYTES
                and info.file_size / max(info.compress_size, 1) > MAX_ENTRY_RATIO
            ):
                raise _unsafe("The archive looks like a decompression bomb.")

            target = (dest / relative).resolve()
            if not target.is_relative_to(dest):
                raise _unsafe("The archive contains a file outside its folder.")

            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                written = _copy_limited(archive, info, target, limits.max_total_bytes - total)
            except OSError:
                # A name this filesystem cannot hold (reserved or too long). Skip the file.
                logger.warning("skipping unwritable path", extra={"path": str(relative)[:200]})
                continue
            files += 1
            total += written

    return ExtractStats(files=files, bytes=total, skipped_symlinks=symlinks)


def _copy_limited(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, target: Path, budget: int
) -> int:
    """Copy one entry, counting the bytes actually produced (headers can lie)."""
    written = 0
    with archive.open(info) as source, open(target, "wb") as out:
        while chunk := source.read(CHUNK_SIZE):
            written += len(chunk)
            if written > budget:
                out.close()
                target.unlink(missing_ok=True)
                raise _too_large("The repository is too large once unpacked.")
            out.write(chunk)
    return written


async def _download(client: httpx.AsyncClient, url: str, dest: Path, max_bytes: int) -> int:
    try:
        async with client.stream("GET", url) as response:
            status = response.status_code
            if status == 404:
                raise IngestError("repo_not_found", "The repository could not be downloaded.")
            if status in (403, 429) or status >= 500:
                raise RetryableError(f"GitHub archive download returned {status}")
            if status != 200:
                raise IngestError("download_failed", "The repository could not be downloaded.")
            declared = int(response.headers.get("content-length", "0") or 0)
            if declared > max_bytes:
                raise _too_large("The repository archive is too large.")
            size = 0
            with open(dest, "wb") as out:
                async for chunk in response.aiter_bytes(CHUNK_SIZE):
                    size += len(chunk)
                    if size > max_bytes:
                        raise _too_large("The repository archive is too large.")
                    out.write(chunk)
            return size
    except httpx.HTTPError as exc:
        raise RetryableError(f"archive download failed: {type(exc).__name__}") from None


@asynccontextmanager
async def repo_snapshot(
    owner: str,
    name: str,
    sha: str,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[Path]:
    """Download the zipball for `sha` and yield the folder it was extracted into.

    The folder (and the archive) are always deleted when the block ends, on success or not.
    """
    workdir = Path(tempfile.mkdtemp(prefix="gitwise-"))
    own_client = client is None
    http = client or build_http_client(settings)
    try:
        url = GitHubClient(http).zipball_url(owner, name, sha)
        archive_path = workdir / "archive.zip"
        max_bytes = settings.max_extracted_mb * 1024 * 1024
        await _download(http, url, archive_path, max_bytes)
        limits = ExtractLimits(max_total_bytes=max_bytes, max_files=settings.max_repo_files)
        root = workdir / "repo"
        # Extraction is blocking disk work, so keep it off the event loop.
        stats = await asyncio.to_thread(extract_zip, archive_path, root, limits)
        archive_path.unlink(missing_ok=True)
        logger.info(
            "snapshot ready",
            extra={"files": stats.files, "bytes": stats.bytes, "symlinks": stats.skipped_symlinks},
        )
        yield root
    finally:
        if own_client:
            await http.aclose()
        shutil.rmtree(workdir, ignore_errors=True)
