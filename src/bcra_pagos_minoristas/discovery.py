"""Discovery of XLSX files published by the BCRA."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from .logging_utils import get_logger, log_event
from .models import DiscoveredFile, DiscoveryRequest, DiscoveryResult
from .security import (
    MAX_REDIRECTS,
    allowed_host_suffixes,
    get_redirect_target,
    is_allowed_url,
)

_LOGGER = get_logger(__name__)
_MAX_PUBLICATION_PAGES: int = 100
_BCRA_HOST_SUFFIX: str = "bcra.gob.ar"


class _LinkCollector(HTMLParser):
    """Collect anchor ``href`` values from an HTML document."""

    def __init__(self) -> None:
        """Initialize an empty list of collected links."""
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record the target of anchor start tags.

        Args:
            tag: HTML tag name.
            attrs: Tag attributes as key/value pairs.
        """
        if tag.lower() != "a":
            return
        for key, value in attrs:
            if key.lower() == "href" and value:
                self.links.append(value)


def _get_allowed(
    client: httpx.Client,
    url: str,
    allowed_suffixes: tuple[str, ...],
    *,
    timeout: float | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Perform a GET request while following only allowed-host redirects.

    Args:
        client: HTTP client used to send the request.
        url: Initial URL to request.
        allowed_suffixes: Host suffixes permitted for redirects.
        timeout: Optional per-request timeout in seconds.
        headers: Optional headers sent with every request.

    Returns:
        The final non-redirect HTTP response.

    Raises:
        ValueError: If too many redirects occur or a redirect is disallowed.
    """
    current_url: str = url
    request_headers: dict[str, str] = headers or {}
    for _ in range(MAX_REDIRECTS + 1):
        if timeout is None:
            response = client.get(
                current_url,
                follow_redirects=False,
                headers=request_headers,
            )
        else:
            response = client.get(
                current_url,
                follow_redirects=False,
                headers=request_headers,
                timeout=timeout,
            )
        redirect_url: str | None = get_redirect_target(
            response, current_url, allowed_suffixes
        )
        if redirect_url is None:
            response.raise_for_status()
            return response
        response.close()
        current_url = redirect_url
    raise ValueError("Too many redirects during discovery.")


def discover_files(
    request: DiscoveryRequest,
    *,
    client: httpx.Client | None = None,
) -> DiscoveryResult:
    """Discover candidate XLSX files from the configured BCRA source.

    Args:
        request: Discovery request with source URL and matching rules.
        client: Optional HTTP client to reuse.

    Returns:
        Discovery result with all candidates and the selected file.

    Raises:
        ValueError: If no candidate files match the configured rules or the
            source URL is not an allowed HTTP(S) URL.
    """
    allowed_suffixes: tuple[str, ...] = allowed_host_suffixes(request.source_url)
    link_collector = _LinkCollector()
    close_client = False
    if client is None:
        client = httpx.Client(follow_redirects=False)
        close_client = True
    try:
        response = _get_allowed(
            client,
            request.source_url,
            allowed_suffixes,
            timeout=request.timeout_seconds,
        )
        link_collector.feed(response.text)

        candidates = _build_candidates(
            request.source_url,
            link_collector.links,
            request.match_rules,
            allowed_suffixes,
        )
        publication_links = _publication_links(
            request.source_url, link_collector.links, allowed_suffixes
        )
        for publication in publication_links[:_MAX_PUBLICATION_PAGES]:
            try:
                publication_response = _get_allowed(
                    client,
                    publication,
                    allowed_suffixes,
                    timeout=request.timeout_seconds,
                )
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                log_event(
                    _LOGGER,
                    "discovery.publication_failed",
                    url=publication,
                    error=str(exc),
                )
                continue
            publication_collector = _LinkCollector()
            publication_collector.feed(publication_response.text)
            candidates.extend(
                _build_candidates(
                    publication,
                    publication_collector.links,
                    request.match_rules,
                    allowed_suffixes,
                )
            )

        # Fallback: if no XLSX found on main page, try BCRA search API
        if not candidates and is_allowed_url(request.source_url, (_BCRA_HOST_SUFFIX,)):
            candidates.extend(_discover_via_api(request, client))
    finally:
        if close_client:
            client.close()

    candidates = _dedupe_candidates(candidates)
    if not candidates:
        raise ValueError(
            "No matching XLSX files found for discovery request. "
            f"Source URL: {request.source_url} | "
            f"Match rules: {list(request.match_rules)}. "
            "Note: the BCRA website structure may have changed. "
            "Please check "
            "https://www.bcra.gob.ar/informe-de-pagos-minoristas/ "
            "for updates."
        )

    selected = _select_candidate(candidates)
    selection_reason = _selection_reason(selected)
    result = DiscoveryResult(
        source_url=request.source_url,
        selected=selected,
        candidates=candidates,
        discovered_at=datetime.now(UTC),
        selection_reason=selection_reason,
    )
    log_event(
        _LOGGER,
        "discovery.completed",
        source_url=request.source_url,
        candidate_count=len(candidates),
        selected_url=selected.url,
        selection_reason=selection_reason,
    )
    return result


def _build_candidates(
    source_url: str,
    links: Iterable[str],
    match_rules: Iterable[str],
    allowed_suffixes: tuple[str, ...],
) -> list[DiscoveredFile]:
    """Build discovered file candidates from HTML links.

    Args:
        source_url: Base URL used to resolve relative links.
        links: Raw ``href`` values collected from the page.
        match_rules: Regex rules used to match candidate URLs or filenames.
        allowed_suffixes: Host suffixes permitted for candidate links.

    Returns:
        Matching candidate files in link order.
    """
    patterns = [re.compile(rule, re.IGNORECASE) for rule in match_rules]
    candidates: list[DiscoveredFile] = []
    for link in links:
        resolved = urljoin(source_url, link)
        if not is_allowed_url(resolved, allowed_suffixes):
            continue
        filename = Path(urlparse(resolved).path).name
        if not filename:
            continue
        if not any(
            pattern.search(filename) or pattern.search(resolved) for pattern in patterns
        ):
            continue
        candidates.append(
            DiscoveredFile(
                url=resolved,
                filename=filename,
                version=_extract_version(filename),
            )
        )
    return candidates


def _publication_links(
    source_url: str,
    links: Iterable[str],
    allowed_suffixes: tuple[str, ...],
) -> list[str]:
    """Return unique publication page links found in the HTML.

    Args:
        source_url: Base URL used to resolve relative links.
        links: Raw ``href`` values collected from the page.
        allowed_suffixes: Host suffixes permitted for publication links.

    Returns:
        Sorted publication page URLs.
    """
    publications: list[str] = []
    for link in links:
        resolved = urljoin(source_url, link)
        if not is_allowed_url(resolved, allowed_suffixes):
            continue
        if "/publicaciones/" in urlparse(resolved).path:
            publications.append(resolved)
    return sorted(set(publications))


def _extract_api_result_urls(data: object) -> list[str]:
    """Extract result URLs from current and legacy search API payloads.

    Args:
        data: Parsed JSON payload returned by the BCRA search API.

    Returns:
        Result URLs in API order; empty when no recognized payload is present.
    """
    urls: list[str] = []
    if not isinstance(data, dict):
        return urls
    results: object = data.get("results")
    if isinstance(results, list):
        for item in results:
            if not isinstance(item, dict):
                continue
            url: object = item.get("url")
            if isinstance(url, str) and url:
                urls.append(url)
        return urls
    hits: object = data.get("hits")
    if isinstance(hits, dict):
        hit_items: object = hits.get("hits")
        if isinstance(hit_items, list):
            for hit in hit_items:
                if not isinstance(hit, dict):
                    continue
                source: object = hit.get("_source")
                if not isinstance(source, dict):
                    continue
                permalink: object = source.get("permalink")
                if isinstance(permalink, str) and permalink:
                    urls.append(permalink)
            return urls
    return urls


def _discover_via_api(
    request: DiscoveryRequest, client: httpx.Client
) -> list[DiscoveredFile]:
    """Discover candidates through the BCRA search API fallback.

    Args:
        request: Discovery request providing matching context.
        client: HTTP client used to query the BCRA search service.

    Returns:
        Candidate files discovered through the API.
    """
    candidates: list[DiscoveredFile] = []
    bcra_suffixes: tuple[str, ...] = (_BCRA_HOST_SUFFIX,)

    # Try to find publication pages via the BCRA search API
    api_url = request.api_url.rstrip("/")
    try:
        api_suffixes: tuple[str, ...] = allowed_host_suffixes(request.api_url)
        response = _get_allowed(
            client,
            f"{api_url}/search/?q=mensual+pagos+minoristas&size=100",
            api_suffixes,
            timeout=request.timeout_seconds,
            headers={"Accept": "application/json"},
        )

        if response.status_code == 200:
            data: object = response.json()

            for permalink in _extract_api_result_urls(data)[:_MAX_PUBLICATION_PAGES]:
                # Only consider publication pages (not events or other types)
                if "publicaciones" not in permalink:
                    continue
                if not is_allowed_url(permalink, bcra_suffixes):
                    continue

                # Fetch this publication page to extract XLSX links
                try:
                    pub_response = _get_allowed(
                        client,
                        permalink,
                        bcra_suffixes,
                        timeout=request.timeout_seconds,
                    )
                    if pub_response.status_code == 200:
                        pub_collector = _LinkCollector()
                        pub_collector.feed(pub_response.text)

                        for link in pub_collector.links:
                            if ".xlsx" not in link.lower():
                                continue
                            resolved_url = urljoin(permalink, link)
                            if not is_allowed_url(resolved_url, bcra_suffixes):
                                continue
                            filename = Path(urlparse(resolved_url).path).name
                            if not filename:
                                continue
                            candidates.append(
                                DiscoveredFile(
                                    url=resolved_url,
                                    filename=filename,
                                    version=_extract_version(filename),
                                )
                            )
                except (httpx.HTTPError, ValueError) as exc:
                    log_event(
                        _LOGGER,
                        "discovery.publication_api_failed",
                        url=permalink,
                        error=str(exc),
                    )
                    continue
    except (httpx.HTTPError, ValueError) as exc:
        log_event(
            _LOGGER,
            "discovery.api_fallback_failed",
            source_url=request.source_url,
            error=str(exc),
        )

    return candidates


def _dedupe_candidates(candidates: list[DiscoveredFile]) -> list[DiscoveredFile]:
    """Remove duplicate candidates while keeping the first occurrence per URL.

    Args:
        candidates: Candidate files in discovery order.

    Returns:
        Candidates with unique URLs.
    """
    unique: dict[str, DiscoveredFile] = {}
    for candidate in candidates:
        unique.setdefault(candidate.url, candidate)
    return list(unique.values())


def _extract_version(filename: str) -> str | None:
    """Extract a sortable version string from a filename.

    Args:
        filename: Candidate filename to inspect.

    Returns:
        A dotted version string, or ``None`` when no version is found.
    """
    date_match = re.search(r"(\d{4})[._-]?(\d{2})(?:[._-]?(\d{2}))?", filename)
    if date_match:
        year, month, day = date_match.group(1), date_match.group(2), date_match.group(3)
        if day:
            return f"{year}.{month}.{day}"
        return f"{year}.{month}"
    month_match = _spanish_month_version(filename)
    if month_match:
        return month_match
    version_match = re.search(r"(\d+(?:\.\d+)+)", filename)
    if version_match:
        return version_match.group(1)
    numeric_match = re.search(r"(\d{2,})", filename)
    if numeric_match:
        return numeric_match.group(1)
    return None


def _spanish_month_version(filename: str) -> str | None:
    """Extract a ``year.month`` version from Spanish month names in a filename.

    Args:
        filename: Candidate filename to inspect.

    Returns:
        A ``YYYY.MM`` version string, or ``None`` when no month is found.
    """
    months = {
        "enero": 1,
        "febrero": 2,
        "marzo": 3,
        "abril": 4,
        "mayo": 5,
        "junio": 6,
        "julio": 7,
        "agosto": 8,
        "septiembre": 9,
        "setiembre": 9,
        "octubre": 10,
        "noviembre": 11,
        "diciembre": 12,
    }
    lowered = filename.lower()
    match = re.search(
        r"(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)[^0-9]{0,6}(\d{4})",
        lowered,
    )
    if match:
        month = months[match.group(1)]
        year = int(match.group(2))
        return f"{year}.{month:02d}"
    match = re.search(
        r"(\d{4})[^a-z0-9]{0,6}(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre)",
        lowered,
    )
    if match:
        year = int(match.group(1))
        month = months[match.group(2)]
        return f"{year}.{month:02d}"
    return None


def _version_key(version: str | None) -> tuple[int, ...]:
    """Convert a version string into a tuple of integers for sorting.

    Args:
        version: Dotted version string, or ``None``.

    Returns:
        Tuple of numeric version components.
    """
    if not version:
        return ()
    parts = re.split(r"[.-]", version)
    numbers: list[int] = []
    for part in parts:
        if part.isdigit():
            numbers.append(int(part))
    return tuple(numbers)


def _select_candidate(candidates: list[DiscoveredFile]) -> DiscoveredFile:
    """Select the highest-ranked discovered candidate.

    Args:
        candidates: Non-empty list of candidate files.

    Returns:
        The candidate with the highest version, date and URL.
    """
    return sort_candidates(candidates, descending=True)[0]


def sort_candidates(
    candidates: list[DiscoveredFile],
    *,
    descending: bool = False,
) -> list[DiscoveredFile]:
    """Sort discovered candidates by version, modification date and URL.

    Args:
        candidates: Candidate files to sort.
        descending: Whether to return the highest-ranked candidates first.

    Returns:
        A new sorted list of candidates.
    """
    return sorted(
        candidates,
        key=lambda candidate: (
            _version_key(candidate.version),
            candidate.modified_at or datetime.min,
            candidate.url,
        ),
        reverse=descending,
    )


def _selection_reason(candidate: DiscoveredFile) -> str:
    """Describe why a candidate was selected.

    Args:
        candidate: Selected candidate file.

    Returns:
        ``version``, ``modified_at`` or ``url`` depending on available fields.
    """
    if candidate.version:
        return "version"
    if candidate.modified_at:
        return "modified_at"
    return "url"
