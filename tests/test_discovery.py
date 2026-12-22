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
