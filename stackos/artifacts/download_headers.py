"""Pure stdlib download header sanitization helpers (anti-XSS / anti-sniff).

Kept dependency-free so lightweight runtimes (such as ``stackos.local_runtime``)
can sanitize download headers without importing DB, MCP, or operation modules.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

_MIME_TYPE_RE = re.compile(
    r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,95}",
    re.ASCII,
)
_SAFE_DISPOSITION_FILENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,127}", re.ASCII)

UNSAFE_DOWNLOAD_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "image/svg+xml",
        "text/javascript",
        "application/javascript",
        "application/x-javascript",
        "text/ecmascript",
        "application/ecmascript",
        "text/xml",
        "application/xml",
        "application/mathml+xml",
        "text/xsl",
        "application/xslt+xml",
        "text/cache-manifest",
        "text/event-stream",
        "multipart/related",
    }
)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _parse_disposition_params(raw_disposition: str) -> dict[str, str]:
    """Parse semicolon-delimited HTTP Content-Disposition parameters using stdlib only."""
    _, sep, rest = raw_disposition.partition(";")
    if not sep:
        return {}
    params: dict[str, str] = {}
    i = 0
    length = len(rest)
    while i < length:
        while i < length and rest[i] in " \t;":
            i += 1
        if i >= length:
            break
        eq = rest.find("=", i)
        semi = rest.find(";", i)
        if eq == -1 or (semi != -1 and semi < eq):
            i = length if semi == -1 else semi + 1
            continue
        key = rest[i:eq].strip().lower()
        i = eq + 1
        while i < length and rest[i] in " \t":
            i += 1
        if i < length and rest[i] == '"':
            i += 1
            chars: list[str] = []
            while i < length:
                ch = rest[i]
                if ch == "\\" and i + 1 < length:
                    chars.append(rest[i + 1])
                    i += 2
                elif ch == '"':
                    i += 1
                    break
                else:
                    chars.append(ch)
                    i += 1
            value = "".join(chars)
            next_semi = rest.find(";", i)
            i = length if next_semi == -1 else next_semi + 1
        else:
            next_semi = rest.find(";", i)
            if next_semi == -1:
                value = rest[i:].strip()
                i = length
            else:
                value = rest[i:next_semi].strip()
                i = next_semi + 1
        if key:
            params[key] = value
    return params


def sanitize_download_media_type(raw_content_type: str | None) -> str:
    """Downgrade active/scriptable or malformed MIME types to ``application/octet-stream``."""
    if (
        not raw_content_type
        or not isinstance(raw_content_type, str)
        or not raw_content_type.isascii()
        or _has_control_chars(raw_content_type)
    ):
        return "application/octet-stream"
    media_type = raw_content_type.split(";", 1)[0].strip().lower()
    if (
        not media_type
        or len(media_type) > 160
        or _MIME_TYPE_RE.fullmatch(media_type) is None
        or media_type in UNSAFE_DOWNLOAD_CONTENT_TYPES
        or media_type.endswith(("+xml", "+html"))
    ):
        return "application/octet-stream"
    return media_type


def sanitize_download_disposition(
    raw_disposition: str | None = None,
    *,
    filename: str | None = None,
    secrets: tuple[str, ...] = (),
) -> str:
    """Return a safe ``attachment`` Content-Disposition header value."""
    candidate: str | None = None
    if raw_disposition is not None:
        if (
            not raw_disposition
            or len(raw_disposition) > 1024
            or _has_control_chars(raw_disposition)
        ):
            return "attachment"
        options = _parse_disposition_params(raw_disposition)
        if "filename" in options:
            raw_name = options["filename"]
            candidate = raw_name if raw_name.isascii() else None
        elif "filename*" in options:
            encoded = options["filename*"]
            if "''" in encoded:
                _, _, payload = encoded.partition("''")
                decoded = unquote(payload, encoding="utf-8", errors="ignore")
                candidate = decoded if decoded.isascii() else None
    elif filename is not None:
        candidate = filename if filename.isascii() else None
    if (
        not candidate
        or ".." in candidate
        or any(bad in candidate for bad in ("/", "\\", "%", '"', ";", "'"))
        or candidate.endswith((" ", "."))
        or _SAFE_DISPOSITION_FILENAME_RE.fullmatch(candidate) is None
        or any(secret and secret in candidate for secret in secrets)
    ):
        return "attachment"
    return f'attachment; filename="{candidate}"'


def safe_download_headers(
    *,
    filename: str | None = None,
    raw_disposition: str | None = None,
    secrets: tuple[str, ...] = (),
) -> dict[str, str]:
    """Return hardened anti-XSS/anti-sniff download response headers."""
    return {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
        "Referrer-Policy": "no-referrer",
        "Content-Disposition": sanitize_download_disposition(
            raw_disposition,
            filename=filename,
            secrets=secrets,
        ),
    }


__all__ = [
    "UNSAFE_DOWNLOAD_CONTENT_TYPES",
    "safe_download_headers",
    "sanitize_download_disposition",
    "sanitize_download_media_type",
]
