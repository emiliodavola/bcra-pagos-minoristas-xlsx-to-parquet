# Download Specification

## Objective

Download remote files reliably and reproducibly.

---

# Inputs

```python
class DownloadRequest:
    url: str
    output_dir: Path
    filename: str | None
    expected_sha256: str | None
    allow_overwrite: bool
```

---

# Outputs

```python
class DownloadResult:
    url: str
    path: Path
    size_bytes: int
    sha256: str
    etag: str | None
    last_modified: datetime | None
    downloaded_at: datetime
```

---

# Requirements

## D1
Must support HTTP and HTTPS downloads. Other URL schemes and URLs without a hostname are rejected with `ValueError`.

## D2
Must follow redirects only while the target host matches the allowed base-domain suffix of the requested URL (exact host or subdomain), with at most 5 hops. Disallowed redirects or too many redirects raise `ValueError`.

## D3
Must support configurable retries with backoff.

## D4
Must write files atomically (download to temp then rename).

## D5
Must be idempotent: if the target file exists and its checksum matches, reuse it.

## D6
Must compute and expose SHA-256 checksums.

## D7
Must capture ETag and Last-Modified when available.

## D8
Must expose download metadata required for traceability.

## D9
Must validate the target filename before writing: reject empty names, `.`, `..`, path separators, invalid characters (`<>:"|?*`), NUL/control characters, hidden names, and names that do not end with `.xlsx`; the resolved target must stay inside `output_dir`.

## D10
Must enforce a maximum download size (default 50 MiB, overridable with `max_bytes`) using `Content-Length` when present and the streamed byte count. Oversized responses raise `ValueError` and leave no temporary files.

## D11
Must validate the response `Content-Type`; missing or unexpected media types raise `ValueError`. Accepted types are XLSX, legacy Excel, ZIP and `application/octet-stream`.

---

# Failure Cases

- Network or HTTP errors.
- Insufficient permissions or disk space.
- Checksum mismatch.
- Output directory missing.
- Disallowed redirect, too many redirects or unsupported URL scheme.
- Unsafe target filename or path escape.
- Missing/unexpected content type or oversized response.

---

# Logging

Download logs must include:
- source URL
- destination path
- size and checksum
- duration
- cache hit or miss
