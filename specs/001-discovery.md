# Discovery Specification

## Objective

Automatically discover XLSX files published by BCRA, even if filenames or URLs change.

---

# Inputs

```python
class DiscoveryRequest:
    source_url: str
    match_rules: list[str]
```

---

# Outputs

```python
class DiscoveredFile:
    url: str
    filename: str
    modified_at: datetime | None
    version: str | None
```

```python
class DiscoveryResult:
    source_url: str
    selected: DiscoveredFile
    candidates: list[DiscoveredFile]
    discovered_at: datetime
    selection_reason: str
```

---

# Requirements

## R1
Must support regex matching.

## R2
Must resolve relative URLs.

## R3
Must support multiple candidate files.

## R4
Must support HTML parsing.

## R5
Must select a file deterministically.

- Prefer highest version when version can be extracted from the filename.
- Otherwise prefer latest modified_at.
- Tie-break with stable sort on URL.

Version extraction should handle numeric dates (YYYY-MM or YYYY-MM-DD) and month names in Spanish.

## R6
Must expose discovery metadata (candidates, selection_reason, timestamps).

## R7
Must allow discovery without downloading any content.

## R8
If the source page lists publication pages, follow those pages (one level) to find matching XLSX links.

## R9
Source URLs must use HTTP or HTTPS and include a hostname; otherwise discovery raises `ValueError`.

## R10
Publication pages and workbook links must resolve to the same base domain as the source URL (exact host or subdomain). Links to other hosts are ignored.

## R11
Redirects must remain within the allowed host suffixes and are limited to 5 hops. A disallowed redirect from the main source raises `ValueError`; a disallowed or failing publication-page redirect is logged and skipped.

## R12
The BCRA search API fallback runs only when the source host is `bcra.gob.ar` or one of its subdomains. It queries the configured `source.api_url` using `source.timeout_seconds`, must accept the current `results[].url` payload (requesting up to 100 results) and the legacy `hits.hits[]._source.permalink` shape. API permalinks and workbook links found through the API must also stay within the BCRA host suffix.

---

# Failure Cases

- No matching files found.
- Invalid source URL or unsupported scheme.
- HTTP errors.
- Redirects to disallowed hosts or too many redirects.
- Ambiguous candidates with no deterministic tie-breaker.

---

# Logging

Discovery logs must include:
- source URL
- number of candidates
- selected file
- selection reason
- duration
