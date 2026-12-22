"""Tests for HTTP download behavior."""

import httpx
import pytest

from bcra_pagos_minoristas.download import download_file
from bcra_pagos_minoristas.models import DownloadRequest

XLSX_MEDIA_TYPE: str = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


def test_download_cache_hit(tmp_path) -> None:
    """Return the cached checksum when the file already exists."""
    content: bytes = b"fixture-content"
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=content,
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )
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
        lambda request: httpx.Response(
            200,
            stream=_FailingStream(),
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(httpx.HTTPError):
            download_file(request, client=client, retries=0)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "filename",
    [
        "",
        ".",
        "..",
        "../evil.xlsx",
        "nested/evil.xlsx",
        "nested\\evil.xlsx",
        ".hidden.xlsx",
        "evil.txt",
        "foo:bar.xlsx",
        "evil\x00.xlsx",
    ],
)
def test_download_rejects_unsafe_filenames(tmp_path, filename: str) -> None:
    """Reject empty, traversal, hidden and non-XLSX target filenames."""
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=b"data",
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
            filename=filename,
        )
        with pytest.raises(ValueError):
            download_file(request, client=client)

    assert list(tmp_path.iterdir()) == []


def test_download_rejects_url_without_filename(tmp_path) -> None:
    """Reject download URLs that do not provide a target filename."""
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=b"data",
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(url="https://example.com/", output_dir=tmp_path)
        with pytest.raises(ValueError, match="filename"):
            download_file(request, client=client)


def test_download_rejects_unexpected_content_type(tmp_path) -> None:
    """Reject responses that do not declare an accepted content type."""
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=b"<html>error</html>",
            headers={"Content-Type": "text/html"},
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(ValueError, match="content type"):
            download_file(request, client=client)

    assert list(tmp_path.iterdir()) == []


def test_download_rejects_missing_content_type(tmp_path) -> None:
    """Reject responses that omit the Content-Type header."""
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"data")
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(ValueError, match="content type"):
            download_file(request, client=client)

    assert list(tmp_path.iterdir()) == []


class _UnexpectedIterationStream(httpx.SyncByteStream):
    """Stream that fails if its body is iterated."""

    def __iter__(self):
        """Fail when the response body is read."""
        raise AssertionError("response body should not be streamed")


def test_download_rejects_declared_content_length_above_max(tmp_path) -> None:
    """Reject an oversized Content-Length before reading the response body."""
    stream = _UnexpectedIterationStream()
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            stream=stream,
            headers={
                "Content-Type": XLSX_MEDIA_TYPE,
                "Content-Length": "100",
            },
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(ValueError, match="maximum size"):
            download_file(request, client=client, max_bytes=10)

    assert list(tmp_path.iterdir()) == []


class _ChunkedStream(httpx.SyncByteStream):
    """Stream that yields predetermined byte chunks."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Initialize the stream.

        Args:
            chunks: Byte chunks yielded in order.
        """
        self._chunks: list[bytes] = chunks

    def __iter__(self):
        """Yield each configured chunk."""
        yield from self._chunks


def test_download_rejects_response_exceeding_max_size(tmp_path) -> None:
    """Reject a streamed response once it exceeds the maximum allowed size."""
    stream = _ChunkedStream([b"123", b"456", b"789"])
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            stream=stream,
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(ValueError, match="maximum size"):
            download_file(request, client=client, max_bytes=5)

    assert list(tmp_path.iterdir()) == []


def test_download_rejects_redirect_to_disallowed_host(tmp_path) -> None:
    """Reject redirects that leave the allowed host."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect the request to a disallowed host."""
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/data.xlsx":
            return httpx.Response(
                302,
                headers={"Location": "https://evil.example/data.xlsx"},
            )
        return httpx.Response(
            200,
            content=b"data",
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(ValueError, match="Redirect"):
            download_file(request, client=client)

    assert requested == ["https://example.com/data.xlsx"]
    assert list(tmp_path.iterdir()) == []


def test_download_rejects_too_many_redirects(tmp_path) -> None:
    """Reject redirect chains longer than the configured limit."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect every request back to a looped path."""
        url = str(request.url)
        requested.append(url)
        return httpx.Response(302, headers={"Location": "/loop"})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(ValueError, match="Too many redirects"):
            download_file(request, client=client)

    assert len(requested) == 6
    assert list(tmp_path.iterdir()) == []


def test_download_follows_redirect_within_allowed_host(tmp_path) -> None:
    """Follow a redirect that stays within the allowed host."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect to another path on the same host and serve content."""
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/data.xlsx":
            return httpx.Response(302, headers={"Location": "/files/data.xlsx"})
        if url == "https://example.com/files/data.xlsx":
            return httpx.Response(
                200,
                content=b"payload",
                headers={"Content-Type": XLSX_MEDIA_TYPE},
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        result = download_file(request, client=client)

    assert requested == [
        "https://example.com/data.xlsx",
        "https://example.com/files/data.xlsx",
    ]
    assert result.path == tmp_path / "data.xlsx"
    assert result.path.read_bytes() == b"payload"


def test_download_retries_with_backoff_then_succeeds(tmp_path, monkeypatch) -> None:
    """Retry transient failures with exponential backoff and then succeed."""
    sleeps: list[float] = []
    requested: list[str] = []
    monkeypatch.setattr(
        "bcra_pagos_minoristas.download.time.sleep",
        sleeps.append,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail twice with HTTP 503 and then serve a workbook."""
        url = str(request.url)
        requested.append(url)
        if len(requested) < 3:
            return httpx.Response(503, text="unavailable")
        return httpx.Response(
            200,
            content=b"payload",
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        result = download_file(request, client=client, retries=2)

    assert len(requested) == 3
    assert sleeps == [1, 2]
    assert result.path.read_bytes() == b"payload"


def test_download_retries_exhausted_leaves_no_temp_files(tmp_path, monkeypatch) -> None:
    """Raise after exhausting retries without leaving temporary files."""
    sleeps: list[float] = []
    requested: list[str] = []
    monkeypatch.setattr(
        "bcra_pagos_minoristas.download.time.sleep",
        sleeps.append,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        """Fail every attempt with HTTP 503."""
        requested.append(str(request.url))
        return httpx.Response(503, text="unavailable")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
        )
        with pytest.raises(httpx.HTTPStatusError):
            download_file(request, client=client, retries=2)

    assert len(requested) == 3
    assert sleeps == [1, 2]
    assert list(tmp_path.iterdir()) == []


def test_download_removes_temp_file_on_checksum_mismatch(tmp_path) -> None:
    """Remove the temporary file when the downloaded checksum does not match."""
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            content=b"payload",
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )
    )

    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
            expected_sha256="0" * 64,
        )
        with pytest.raises(ValueError, match="checksum"):
            download_file(request, client=client)

    assert list(tmp_path.iterdir()) == []


def test_download_rejects_existing_file_with_wrong_checksum(tmp_path) -> None:
    """Reject a cached file whose checksum does not match the expectation."""
    cached = tmp_path / "data.xlsx"
    cached.write_bytes(b"cached")
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record any unexpected network request."""
        requested.append(str(request.url))
        return httpx.Response(
            200,
            content=b"payload",
            headers={"Content-Type": XLSX_MEDIA_TYPE},
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        request = DownloadRequest(
            url="https://example.com/data.xlsx",
            output_dir=tmp_path,
            expected_sha256="0" * 64,
        )
        with pytest.raises(ValueError, match="Existing file checksum"):
            download_file(request, client=client)

    assert requested == []
