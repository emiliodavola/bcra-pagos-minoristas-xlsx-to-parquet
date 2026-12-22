"""HTTP download utilities with retries, checksum verification and cache reuse."""

from __future__ import annotations

import hashlib
import logging
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .logging_utils import get_logger, log_event
from .models import DownloadRequest, DownloadResult
from .security import (
    MAX_REDIRECTS,
    allowed_host_suffixes,
    get_redirect_target,
)

_LOGGER: logging.Logger = get_logger(__name__)
_MAX_DOWNLOAD_BYTES: int = 50 * 1024 * 1024
_INVALID_FILENAME_CHARACTERS: frozenset[str] = frozenset('<>:"|?*')
_ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
        "application/octet-stream",
        "application/zip",
        "application/x-zip-compressed",
    }
)


def download_file(
    request: DownloadRequest,
    *,
    client: httpx.Client | None = None,
    retries: int = 0,
    timeout_seconds: int | None = None,
    max_bytes: int = _MAX_DOWNLOAD_BYTES,
) -> DownloadResult:
    """Download a file into the configured output directory.

    Args:
        request: Description of the file to download.
        client: Optional HTTP client to reuse.
        retries: Number of retry attempts after a transport failure.
        timeout_seconds: Per-request timeout in seconds.
        max_bytes: Maximum response size allowed in bytes.

    Returns:
        The download result with size, checksum and timestamps.

    Raises:
        ValueError: If the URL or filename is unsafe, the response content
            type or size is rejected, a redirect leaves the allowed host, or
            the checksum mismatches.
    """
    allowed_suffixes: tuple[str, ...] = allowed_host_suffixes(request.url)
    raw_filename: str = (
        request.filename
        if request.filename is not None
        else Path(urlparse(request.url).path).name
    )
    filename: str = _validate_filename(raw_filename)
    if max_bytes <= 0:
        raise ValueError("max_bytes must be greater than zero.")
    request.output_dir.mkdir(parents=True, exist_ok=True)
    target_path: Path = request.output_dir / filename
    resolved_target: Path = target_path.resolve()
    if not resolved_target.is_relative_to(request.output_dir.resolve()):
        raise ValueError(f"Download target escapes output directory: {filename}")

    if target_path.exists() and not request.allow_overwrite:
        existing_hash = _sha256_file(target_path)
        if request.expected_sha256 is None or existing_hash == request.expected_sha256:
            result = DownloadResult(
                url=request.url,
                path=target_path,
                size_bytes=target_path.stat().st_size,
                sha256=existing_hash,
                etag=None,
                last_modified=None,
                downloaded_at=datetime.now(UTC),
            )
            log_event(
                _LOGGER,
                "download.cache_hit",
                url=request.url,
                path=str(target_path),
                sha256=existing_hash,
            )
            return result
        raise ValueError("Existing file checksum does not match expected SHA-256.")

    close_client = False
    if client is None:
        client = httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
        )
        close_client = True
    try:
        attempts: int = max(1, retries + 1)
        for attempt in range(1, attempts + 1):
            temp_path: Path | None = None
            try:
                with _open_response_stream(
                    client, request.url, allowed_suffixes
                ) as response:
                    _validate_content_type(response)
                    _validate_content_length(response, max_bytes)
                    etag: str | None = response.headers.get("ETag")
                    last_modified: datetime | None = _parse_last_modified(
                        response.headers.get("Last-Modified")
                    )
                    sha256: hashlib._Hash = hashlib.sha256()
                    with tempfile.NamedTemporaryFile(
                        mode="wb",
                        delete=False,
                        dir=request.output_dir,
                        prefix=f".{filename}.",
                    ) as tmp:
                        temp_path = Path(tmp.name)
                        total_bytes: int = 0
                        for chunk in response.iter_bytes():
                            total_bytes += len(chunk)
                            if total_bytes > max_bytes:
                                raise ValueError(
                                    "Download exceeds maximum size of "
                                    f"{max_bytes} bytes."
                                )
                            tmp.write(chunk)
                            sha256.update(chunk)
                    digest: str = sha256.hexdigest()
                    if request.expected_sha256 and digest != request.expected_sha256:
                        raise ValueError(
                            "Downloaded file checksum does not match expected SHA-256."
                        )
                    temp_path.replace(target_path)
                    temp_path = None
                    result = DownloadResult(
                        url=request.url,
                        path=target_path,
                        size_bytes=target_path.stat().st_size,
                        sha256=digest,
                        etag=etag,
                        last_modified=last_modified,
                        downloaded_at=datetime.now(UTC),
                    )
                    log_event(
                        _LOGGER,
                        "download.completed",
                        url=request.url,
                        path=str(target_path),
                        sha256=digest,
                        size_bytes=result.size_bytes,
                    )
                    return result
            except httpx.HTTPError:
                if attempt == attempts:
                    raise
                time.sleep(min(2 ** (attempt - 1), 8))
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
        raise RuntimeError("Download attempts exhausted.")
    finally:
        if close_client:
            client.close()


@contextmanager
def _open_response_stream(
    client: httpx.Client,
    request_url: str,
    allowed_suffixes: tuple[str, ...],
) -> Iterator[httpx.Response]:
    """Open a streaming GET request while following allowed redirects.

    Args:
        client: HTTP client used for the request.
        request_url: Initial URL to fetch.
        allowed_suffixes: Host suffixes permitted for redirects.

    Yields:
        The final non-redirect streaming response.

    Raises:
        ValueError: If too many redirects occur or a redirect is disallowed.
    """
    current_url: str = request_url
    for redirect_index in range(MAX_REDIRECTS + 1):
        with client.stream("GET", current_url, follow_redirects=False) as response:
            redirect_url: str | None = get_redirect_target(
                response, current_url, allowed_suffixes
            )
            if redirect_url is None:
                response.raise_for_status()
                yield response
                return
            if redirect_index == MAX_REDIRECTS:
                raise ValueError("Too many redirects during download.")
            current_url = redirect_url
    raise ValueError("Too many redirects during download.")


def _validate_filename(filename: str) -> str:
    """Validate a download target filename.

    Args:
        filename: Candidate target filename.

    Returns:
        The validated filename.

    Raises:
        ValueError: If the filename is empty, unsafe, hidden or not XLSX.
    """
    if not filename or filename.strip() != filename:
        raise ValueError("Download filename is empty or has surrounding whitespace.")
    if filename in {".", ".."}:
        raise ValueError(f"Unsafe download filename: {filename}")
    if "/" in filename or "\\" in filename or "\x00" in filename:
        raise ValueError(f"Unsafe download filename: {filename}")
    if any(character in _INVALID_FILENAME_CHARACTERS for character in filename):
        raise ValueError(f"Unsafe download filename: {filename}")
    if any(ord(character) < 32 for character in filename):
        raise ValueError(f"Unsafe download filename: {filename}")
    if filename.startswith("."):
        raise ValueError(f"Hidden download filename is not allowed: {filename}")
    if not filename.lower().endswith(".xlsx"):
        raise ValueError(f"Download filename must end with .xlsx: {filename}")
    return filename


def _validate_content_type(response: httpx.Response) -> None:
    """Reject responses whose media type is not an accepted workbook type.

    Args:
        response: Streaming HTTP response to inspect.

    Raises:
        ValueError: If the response has a missing or unsupported content type.
    """
    content_type: str | None = response.headers.get("Content-Type")
    if not content_type:
        raise ValueError("Response is missing a content type.")
    media_type: str = content_type.split(";", 1)[0].strip().lower()
    if media_type not in _ALLOWED_CONTENT_TYPES:
        raise ValueError(
            f"Unexpected content type '{media_type}' for workbook download."
        )


def _validate_content_length(response: httpx.Response, max_bytes: int) -> None:
    """Reject responses whose declared Content-Length exceeds the limit.

    Args:
        response: Streaming HTTP response to inspect.
        max_bytes: Maximum allowed response size in bytes.

    Raises:
        ValueError: If the declared length exceeds the allowed limit.
    """
    length_header: str | None = response.headers.get("Content-Length")
    if length_header is None:
        return
    try:
        declared_length: int = int(length_header)
    except ValueError:
        return
    if declared_length > max_bytes:
        raise ValueError(f"Download exceeds maximum size of {max_bytes} bytes.")


def _sha256_file(path: Path) -> str:
    """Compute the SHA-256 digest of a file.

    Args:
        path: File to hash.

    Returns:
        Hexadecimal SHA-256 digest.
    """
    sha256 = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def _parse_last_modified(value: str | None) -> datetime | None:
    """Parse an HTTP Last-Modified header value.

    Args:
        value: Raw header value, or ``None`` when absent.

    Returns:
        Parsed datetime, or ``None`` when missing or invalid.
    """
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
