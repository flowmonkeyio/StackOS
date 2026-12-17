"""Authenticated local REST transport for StackOS command-line clients.

Keep this outside stackos.cli so the standalone browser client never registers
the full command tree or loads its daemon and provider dependencies.
"""

from __future__ import annotations

import errno
import json
from typing import Any

import typer

from stackos.config import Settings


class DaemonAPIError(typer.Exit):
    """Retain daemon repair data for lifecycle callers that render their own copy."""

    def __init__(
        self, status_code: int | None, payload: Any, *, local_permission_denied: bool = False
    ):
        super().__init__(code=1)
        self.status_code = status_code
        self.payload = payload
        self.local_permission_denied = local_permission_denied


def _read_daemon_token(settings: Settings) -> str:
    try:
        return settings.token_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        typer.echo(
            f"auth token missing at {settings.token_path}; run `stackos init`.",
            err=True,
        )
        raise typer.Exit(code=7) from None


def daemon_request(
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    settings: Settings,
    token: str,
    allow_not_found: bool = False,
    allow_unavailable: bool = False,
    quiet_errors: bool = False,
) -> Any:
    """Call the local daemon REST API and return parsed JSON."""
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    url = f"http://{settings.host}:{settings.port}{path}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-StackOS-Client-Surface": "cli",
        },
    )
    try:
        with urlopen(request, timeout=5 if allow_unavailable else 30) as response:
            raw = response.read().decode("utf-8")
    except HTTPError as exc:
        if allow_not_found and exc.code == 404:
            return None
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = raw
        if not quiet_errors:
            typer.echo(_format_daemon_api_error(exc.code, payload), err=True)
        raise DaemonAPIError(exc.code, payload) from None
    except OSError as exc:
        if allow_unavailable:
            return None
        reason = exc.reason if isinstance(exc, URLError) else exc
        code = reason.errno if isinstance(reason, OSError) else None
        if code is not None and code in (errno.EPERM, errno.EACCES):
            message = (
                "Permission denied accessing the local StackOS daemon at "
                f"{settings.host}:{settings.port} ({errno.errorcode[code]}). "
                "The host may restrict loopback connections. "
                "Verify any attempted change before repeating it."
            )
            error = DaemonAPIError(None, message, local_permission_denied=True)
        else:
            message = (
                f"daemon API request failed: {exc}; is StackOS running on "
                f"{settings.host}:{settings.port}?"
            )
            error = DaemonAPIError(None, message)
        if not quiet_errors:
            typer.echo(message, err=True)
        raise error from None
    if not raw:
        return None
    return json.loads(raw)


def _format_daemon_api_error(status_code: int, payload: Any) -> str:
    if isinstance(payload, dict):
        body = {
            key: payload[key]
            for key in ("detail", "code", "retryable", "data", "retry_after", "hint")
            if key in payload and payload[key] is not None
        }
        if body:
            return f"daemon API error {status_code}: {json.dumps(body, sort_keys=True)}"
    return f"daemon API error {status_code}: {payload}"
