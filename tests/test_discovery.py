"""Tests for BCRA file discovery."""

import httpx
import pytest

from bcra_pagos_minoristas.discovery import discover_files
from bcra_pagos_minoristas.models import DiscoveryRequest


def test_discovery_selects_highest_version() -> None:
    """Select the candidate with the highest parsed version."""
    html = """
    <html>
      <a href="https://example.com/data_v1.xlsx">v1</a>
      <a href="https://example.com/data_v2.xlsx">v2</a>
    </html>
    """

    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    request = DiscoveryRequest(
        source_url="https://example.com",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert result.selected.filename == "data_v2.xlsx"


def test_discovery_follows_publications() -> None:
    """Follow publication pages and select the latest monthly workbook."""
    index_html = """
    <html>
      <a href="/publicaciones/informe-de-pagos-minoristas-enero-de-2026/">enero</a>
      <a href="/publicaciones/informe-de-pagos-minoristas-marzo-de-2026/">marzo</a>
    </html>
    """
    enero_html = (
        "<html>\n"
        '  <a href="/archivos/Pdfs/PublicacionesEstadisticas/informes/'
        'series-informe-pagos-minoristas-2026-01.xlsx">xlsx</a>\n'
        "</html>\n"
    )
    marzo_html = (
        "<html>\n"
        '  <a href="/archivos/Pdfs/PublicacionesEstadisticas/informes/'
        'series-informe-pagos-minoristas-2026-03.xlsx">xlsx</a>\n'
        "</html>\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve mock publication HTML pages for the discovery test."""
        url = str(request.url)
        if url == "https://example.com/informe-de-pagos-minoristas":
            return httpx.Response(200, text=index_html)
        if (
            url
            == "https://example.com/publicaciones/informe-de-pagos-minoristas-enero-de-2026/"
        ):
            return httpx.Response(200, text=enero_html)
        if (
            url
            == "https://example.com/publicaciones/informe-de-pagos-minoristas-marzo-de-2026/"
        ):
            return httpx.Response(200, text=marzo_html)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert result.selected.url.endswith("series-informe-pagos-minoristas-2026-03.xlsx")


def test_discovery_continues_when_publication_page_fails() -> None:
    """Skip a failing publication page and discover files from the remaining pages."""
    index_html = """
    <html>
      <a href="/publicaciones/broken-report/">broken</a>
      <a href="/publicaciones/working-report/">working</a>
    </html>
    """
    working_html = (
        "<html>\n"
        '  <a href="/archivos/series-informe-pagos-minoristas-2026-03.xlsx">xlsx</a>\n'
        "</html>\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a 404 for one publication and a valid page for the other."""
        url = str(request.url)
        if url == "https://example.com/informe-de-pagos-minoristas":
            return httpx.Response(200, text=index_html)
        if url == "https://example.com/publicaciones/broken-report/":
            return httpx.Response(404, text="not found")
        if url == "https://example.com/publicaciones/working-report/":
            return httpx.Response(200, text=working_html)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert result.selected.url.endswith("series-informe-pagos-minoristas-2026-03.xlsx")


def test_discovery_bounds_publication_pages_fetched() -> None:
    """Limit how many publication pages are fetched from the source page."""
    publication_count = 120
    links = "".join(
        f'<a href="/publicaciones/report-{index}/">report</a>'
        for index in range(publication_count)
    )
    index_html = f"<html>{links}</html>"
    requested_publications: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve the index page and record each publication request."""
        url = str(request.url)
        if url == "https://example.com/informe-de-pagos-minoristas":
            return httpx.Response(200, text=index_html)
        requested_publications.append(url)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(ValueError, match="No matching XLSX files"),
    ):
        discover_files(request, client=client)

    assert len(requested_publications) == 100


def test_discovery_does_not_use_api_fallback_for_spoofed_bcra_host() -> None:
    """Do not call the BCRA search API for lookalike hosts."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Record requests and return an empty page."""
        requested.append(str(request.url))
        return httpx.Response(200, text="<html></html>")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://bcra.gob.ar.evil.example/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(ValueError, match="No matching XLSX files"),
    ):
        discover_files(request, client=client)

    assert requested == ["https://bcra.gob.ar.evil.example/informe-de-pagos-minoristas"]


def test_discovery_skips_publication_and_candidate_links_on_other_hosts() -> None:
    """Ignore publication pages and workbook links hosted outside the source."""
    index_html = """
    <html>
      <a href="https://evil.example/publicaciones/report/">evil publication</a>
      <a href="/publicaciones/report/">good publication</a>
      <a href="https://evil.example/archivos/2026-06.xlsx">evil xlsx</a>
    </html>
    """
    report_html = (
        "<html>"
        '<a href="/archivos/series-informe-pagos-minoristas-2026-05.xlsx">xlsx</a>'
        "</html>"
    )
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve the index and allowed publication page."""
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/informe-de-pagos-minoristas":
            return httpx.Response(200, text=index_html)
        if url == "https://example.com/publicaciones/report/":
            return httpx.Response(200, text=report_html)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert requested == [
        "https://example.com/informe-de-pagos-minoristas",
        "https://example.com/publicaciones/report/",
    ]
    assert [candidate.url for candidate in result.candidates] == [
        "https://example.com/archivos/series-informe-pagos-minoristas-2026-05.xlsx"
    ]


def test_discovery_rejects_redirect_to_disallowed_host() -> None:
    """Reject discovery redirects that leave the allowed source host."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect the source page to a disallowed host."""
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/informe-de-pagos-minoristas":
            return httpx.Response(
                302,
                headers={"Location": "https://evil.example/publicaciones/report/"},
            )
        return httpx.Response(
            200,
            text='<html><a href="/x.xlsx">x</a></html>',
        )

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with (
        httpx.Client(transport=transport, follow_redirects=True) as client,
        pytest.raises(ValueError, match="Redirect"),
    ):
        discover_files(request, client=client)

    assert requested == ["https://example.com/informe-de-pagos-minoristas"]


def test_discovery_skips_publication_redirect_to_disallowed_host() -> None:
    """Log and skip a publication redirect that leaves the allowed host."""
    index_html = """
    <html>
      <a href="/publicaciones/evil-redirect/">evil redirect</a>
      <a href="/publicaciones/working/">working</a>
    </html>
    """
    working_html = (
        "<html>"
        '<a href="/archivos/series-informe-pagos-minoristas-2026-03.xlsx">xlsx</a>'
        "</html>"
    )
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect one publication and serve the other."""
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/informe-de-pagos-minoristas":
            return httpx.Response(200, text=index_html)
        if url == "https://example.com/publicaciones/evil-redirect/":
            return httpx.Response(
                302,
                headers={"Location": "https://evil.example/publicaciones/steal/"},
            )
        if url == "https://example.com/publicaciones/working/":
            return httpx.Response(200, text=working_html)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe-de-pagos-minoristas",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert "https://evil.example/publicaciones/steal/" not in requested
    assert result.selected.url == (
        "https://example.com/archivos/series-informe-pagos-minoristas-2026-03.xlsx"
    )


def test_discovery_follows_redirect_within_allowed_host() -> None:
    """Follow a redirect that stays on the allowed source host."""
    target_html = '<html><a href="/archivos/2026-05.xlsx">x</a></html>'
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Redirect within the source host and serve the final page."""
        url = str(request.url)
        requested.append(url)
        if url == "https://example.com/informe":
            return httpx.Response(302, headers={"Location": "/informe-final"})
        if url == "https://example.com/informe-final":
            return httpx.Response(200, text=target_html)
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://example.com/informe",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert requested == [
        "https://example.com/informe",
        "https://example.com/informe-final",
    ]
    assert result.selected.url == "https://example.com/archivos/2026-05.xlsx"


def test_discovery_api_fallback_skips_permalinks_on_other_hosts() -> None:
    """Ignore API hits whose permalink leaves the BCRA host."""
    api_payload: dict = {
        "hits": {
            "hits": [
                {
                    "_source": {
                        "permalink": "https://evil.example/publicaciones/report/"
                    }
                },
                {
                    "_source": {
                        "permalink": "https://www.bcra.gob.ar/publicaciones/report/"
                    }
                },
            ]
        }
    }
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve the BCRA index, API response and publication pages."""
        url = str(request.url)
        requested.append(url)
        if url == "https://www.bcra.gob.ar/informe":
            return httpx.Response(200, text="<html></html>")
        if url.startswith("https://svc-index.bcra.gob.ar/search/"):
            return httpx.Response(200, json=api_payload)
        if url == "https://www.bcra.gob.ar/publicaciones/report/":
            return httpx.Response(
                200,
                text=(
                    "<html>"
                    '<a href="https://evil.example/archivos/evil.xlsx">evil</a>'
                    '<a href="/archivos/2026-05.xlsx">good</a>'
                    "</html>"
                ),
            )
        if url == "https://evil.example/publicaciones/report/":
            return httpx.Response(
                200,
                text='<html><a href="/archivos/evil.xlsx">x</a></html>',
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://www.bcra.gob.ar/informe",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert "https://evil.example/publicaciones/report/" not in requested
    assert [candidate.url for candidate in result.candidates] == [
        "https://www.bcra.gob.ar/archivos/2026-05.xlsx"
    ]


def test_discovery_rejects_non_http_source_url() -> None:
    """Reject discovery source URLs that do not use HTTP or HTTPS."""
    request = DiscoveryRequest(
        source_url="file:///etc/passwd",
        match_rules=[r"\.xlsx$"],
    )
    with pytest.raises(ValueError, match="http"):
        discover_files(request)


def test_discovery_api_fallback_handles_request_failure() -> None:
    """Surface no candidates when the BCRA search API request fails."""
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve an empty BCRA page and fail every API request."""
        url = str(request.url)
        requested.append(url)
        if url == "https://www.bcra.gob.ar/informe":
            return httpx.Response(200, text="<html></html>")
        return httpx.Response(503, text="unavailable")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://www.bcra.gob.ar/informe",
        match_rules=[r"\.xlsx$"],
    )
    with (
        httpx.Client(transport=transport) as client,
        pytest.raises(ValueError, match="No matching XLSX files"),
    ):
        discover_files(request, client=client)

    assert any(
        url.startswith("https://svc-index.bcra.gob.ar/search/") for url in requested
    )


def test_discovery_api_fallback_skips_failing_publication() -> None:
    """Skip a failing API publication page and continue with the next hit."""
    api_payload: dict = {
        "hits": {
            "hits": [
                {
                    "_source": {
                        "permalink": "https://www.bcra.gob.ar/publicaciones/broken/"
                    }
                },
                {
                    "_source": {
                        "permalink": "https://www.bcra.gob.ar/publicaciones/working/"
                    }
                },
            ]
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve the API payload, a failing page and a working page."""
        url = str(request.url)
        if url == "https://www.bcra.gob.ar/informe":
            return httpx.Response(200, text="<html></html>")
        if url.startswith("https://svc-index.bcra.gob.ar/search/"):
            return httpx.Response(200, json=api_payload)
        if url == "https://www.bcra.gob.ar/publicaciones/broken/":
            return httpx.Response(500, text="unavailable")
        if url == "https://www.bcra.gob.ar/publicaciones/working/":
            return httpx.Response(
                200,
                text='<html><a href="/archivos/2026-04.xlsx">x</a></html>',
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://www.bcra.gob.ar/informe",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert result.selected.url == "https://www.bcra.gob.ar/archivos/2026-04.xlsx"


def test_discovery_api_fallback_supports_current_results_payload() -> None:
    """Parse current results[].url payloads and request up to 100 results."""
    api_payload: dict = {
        "results": [
            {
                "url": (
                    "https://www.bcra.gob.ar/catalogo_de_datos/"
                    "indicadores-mensuales-de-pagos-minoristas/"
                )
            },
            {
                "url": (
                    "https://www.bcra.gob.ar/publicaciones/"
                    "informe-mensual-de-pagos-minoristas-julio-de-2026/"
                )
            },
        ]
    }
    requested_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve the current search API payload and publication page."""
        url = str(request.url)
        if url == "https://www.bcra.gob.ar/informe":
            return httpx.Response(200, text="<html></html>")
        if url.startswith("https://svc-index.bcra.gob.ar/search/"):
            requested_queries.append(url)
            return httpx.Response(200, json=api_payload)
        if url == (
            "https://www.bcra.gob.ar/publicaciones/"
            "informe-mensual-de-pagos-minoristas-julio-de-2026/"
        ):
            return httpx.Response(
                200,
                text=(
                    '<html><a href="/archivos/Pdfs/PublicacionesEstadisticas/'
                    'Informes/series-informe-mensual-pagos-minoristas-2026-07.xlsx">'
                    "xlsx</a></html>"
                ),
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://www.bcra.gob.ar/informe",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert len(requested_queries) == 1
    assert "size=100" in requested_queries[0]
    assert result.selected.filename == (
        "series-informe-mensual-pagos-minoristas-2026-07.xlsx"
    )
    assert result.selected.version == "2026.07"


def test_discovery_uses_configured_api_url_and_timeout() -> None:
    """Use configured search API URL and timeout for discovery requests."""
    api_payload: dict = {
        "results": [
            {
                "url": (
                    "https://www.bcra.gob.ar/publicaciones/"
                    "informe-mensual-de-pagos-minoristas-julio-de-2026/"
                )
            }
        ]
    }
    requested: list[str] = []
    seen_timeouts: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Serve discovery pages and record request timeout values."""
        url = str(request.url)
        requested.append(url)
        timeout_ext = request.extensions.get("timeout")
        if isinstance(timeout_ext, dict):
            read_timeout = timeout_ext.get("read")
            if isinstance(read_timeout, (int, float)):
                seen_timeouts.append(float(read_timeout))
        if url == "https://www.bcra.gob.ar/informe":
            return httpx.Response(200, text="<html></html>")
        if url.startswith("https://search.example.com/search/"):
            return httpx.Response(200, json=api_payload)
        if url == (
            "https://www.bcra.gob.ar/publicaciones/"
            "informe-mensual-de-pagos-minoristas-julio-de-2026/"
        ):
            return httpx.Response(
                200,
                text='<html><a href="/archivos/2026-07.xlsx">x</a></html>',
            )
        return httpx.Response(404, text="not found")

    transport = httpx.MockTransport(handler)
    request = DiscoveryRequest(
        source_url="https://www.bcra.gob.ar/informe",
        match_rules=[r"\.xlsx$"],
        api_url="https://search.example.com",
        timeout_seconds=7,
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert result.selected.url == "https://www.bcra.gob.ar/archivos/2026-07.xlsx"
    assert any(
        url.startswith("https://search.example.com/search/") for url in requested
    )
    assert seen_timeouts
    assert all(value == 7.0 for value in seen_timeouts)


@pytest.mark.parametrize(
    ("high_filename", "low_filename", "expected_version"),
    [
        ("informe-2024-05-17.xlsx", "informe-2024-05.xlsx", "2024.05.17"),
        ("informe-mayo-2024.xlsx", "informe-abril-2024.xlsx", "2024.05"),
        ("informe-2024-mayo.xlsx", "informe-2024-abril.xlsx", "2024.05"),
        ("informe-2.3.xlsx", "informe-2.2.xlsx", "2.3"),
        ("informe-99.xlsx", "informe-98.xlsx", "99"),
    ],
)
def test_discovery_extracts_dates_months_and_numeric_versions(
    high_filename: str,
    low_filename: str,
    expected_version: str,
) -> None:
    """Extract deterministic versions from dates, Spanish months and numbers."""
    html = (
        "<html>"
        f'<a href="https://example.com/{low_filename}">low</a>'
        f'<a href="https://example.com/{high_filename}">high</a>'
        "</html>"
    )
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    request = DiscoveryRequest(
        source_url="https://example.com",
        match_rules=[r"\.xlsx$"],
    )
    with httpx.Client(transport=transport) as client:
        result = discover_files(request, client=client)

    assert result.selected.filename == high_filename
    assert result.selected.version == expected_version
