"""Tests for HTTP download behavior."""

import httpx
import pytest

from bcra_pagos_minoristas.download import download_file
from bcra_pagos_minoristas.models import DownloadRequest


def test_download_cache_hit(tmp_path) -> None:
    """Return the cached checksum when the file already exists."""
    content = b"fixture-content"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=content)
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        first = download_file(request, client=client)

    with httpx.Client(transport=transport) as client:
        cached_request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
            expected_sha256=first.sha256,
        )
        second = download_file(cached_request, client=client)

    assert second.sha256 == first.sha256
    assert second.path.exists()


class _FailingStream(httpx.SyncByteStream):
    """Stream that yields partial data before raising a transport error."""

    def __iter__(self):
        """Yield a partial chunk and then fail like an interrupted connection."""
        yield b"partial-data"
        raise httpx.ReadError("connection dropped")


def test_download_removes_temp_file_on_stream_failure(tmp_path) -> None:
    """Remove the temporary file when the response stream fails mid-download."""
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, stream=_FailingStream())
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(httpx.HTTPError):
            download_file(request, client=client, retries=0)

    assert list(tmp_path.iterdir()) == []
