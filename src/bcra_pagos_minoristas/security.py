"""URL, host and redirect validation helpers for outbound requests."""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urljoin, urlparse

import httpx

_ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})
REDIRECT_STATUS_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})
MAX_REDIRECTS: int = 5


def _normalize_host(host: str) -> str:
    """Normalize a hostname for case-insensitive suffix comparisons.

    Args:
        host: Raw hostname.

    Returns:
        Lowercase hostname without a trailing dot.
    """
    return host.strip().lower().rstrip(".")


def _base_domain(host: str) -> str:
    """Derive the allowed base domain for a host.

    Leading ``www.`` is removed when the remaining value still contains a dot.

    Args:
        host: Hostname extracted from a URL.

    Returns:
        Base domain used as the allowed suffix.
    """
    normalized: str = _normalize_host(host)
    if normalized.startswith("www."):
        candidate: str = normalized[4:]
        if "." in candidate:
            return candidate
    return normalized


def allowed_host_suffixes(url: str) -> tuple[str, ...]:
    """Return allowed host suffixes derived from a request URL.

    Args:
        url: Initial HTTP or HTTPS URL.

    Returns:
        A tuple containing the base domain allowed for this request.

    Raises:
        ValueError: If the URL uses another scheme or has no hostname.
    """
    parsed = urlparse(url)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError(f"URL must use http or https: {url}")
    host: str | None = parsed.hostname
    if not host:
        raise ValueError(f"URL does not contain a hostname: {url}")
    return (_base_domain(host),)


def host_matches_suffix(host: str | None, suffix: str) -> bool:
    """Check whether a host matches an allowed suffix.

    Args:
        host: Hostname to validate.
        suffix: Allowed base domain.

    Returns:
        ``True`` when the host equals the suffix or is a subdomain of it.
    """
    if not host:
        return False
    normalized_host: str = _normalize_host(host)
    normalized_suffix: str = _normalize_host(suffix)
    if not normalized_suffix:
        return False
    return normalized_host == normalized_suffix or normalized_host.endswith(
        f".{normalized_suffix}"
    )


def is_allowed_url(url: str, allowed_suffixes: Iterable[str]) -> bool:
    """Validate that a URL uses an allowed scheme and host suffix.

    Args:
        url: URL to validate.
        allowed_suffixes: Host suffixes permitted for the request.

    Returns:
        ``True`` when the URL is allowed, otherwise ``False``.
    """
    parsed = urlparse(url)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return False
    host: str | None = parsed.hostname
    return any(host_matches_suffix(host, suffix) for suffix in allowed_suffixes)


def get_redirect_target(
    response: httpx.Response,
    current_url: str,
    allowed_suffixes: Iterable[str],
) -> str | None:
    """Resolve and validate a redirect target from a response.

    Args:
        response: HTTP response to inspect.
        current_url: URL that produced the response.
        allowed_suffixes: Host suffixes permitted for redirects.

    Returns:
        The validated absolute redirect URL, or ``None`` when not a redirect.

    Raises:
        ValueError: If a redirect has no location or leaves allowed hosts.
    """
    if response.status_code not in REDIRECT_STATUS_CODES:
        return None
    location: str | None = response.headers.get("Location")
    if not location:
        raise ValueError("Redirect response is missing a Location header.")
    next_url: str = urljoin(current_url, location)
    if not is_allowed_url(next_url, allowed_suffixes):
        raise ValueError(f"Redirect target is not allowed: {next_url}")
    return next_url
