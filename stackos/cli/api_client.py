"""Daemon REST adapter helpers for CLI operation aliases."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer

from stackos.cli_transport import DaemonAPIError as DaemonAPIError
from stackos.cli_transport import (
    _format_daemon_api_error,
    _read_daemon_token,
    daemon_request,
)
from stackos.config import Settings, get_settings


def _api_request(
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    settings: Settings | None = None,
    allow_not_found: bool = False,
    allow_unavailable: bool = False,
    quiet_errors: bool = False,
) -> Any:
    """Call the local daemon REST API and return parsed JSON."""
    settings = settings or get_settings()
    return daemon_request(
        method,
        path,
        body=body,
        settings=settings,
        token=_read_daemon_token(settings),
        allow_not_found=allow_not_found,
        allow_unavailable=allow_unavailable,
        quiet_errors=quiet_errors,
    )


def _load_operation_arguments(input_path: str | None) -> dict[str, Any]:
    if input_path is None:
        return {}
    raw = sys.stdin.read() if input_path == "-" else Path(input_path).read_text(encoding="utf-8")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        typer.echo(f"invalid JSON input: {exc.msg}", err=True)
        raise typer.Exit(code=2) from None
    if not isinstance(payload, dict):
        typer.echo("operation input must be a JSON object", err=True)
        raise typer.Exit(code=2)
    if set(payload) == {"arguments"} and isinstance(payload["arguments"], dict):
        return dict(payload["arguments"])
    return dict(payload)


def _split_csv(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


def _echo_json(payload: Any) -> None:
    typer.echo(json.dumps(payload, indent=2, sort_keys=True))


def _merge_common_arguments(
    arguments: dict[str, Any],
    *,
    project_id: int | None = None,
    run_token: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    merged = {key: value for key, value in arguments.items() if value is not None}
    if project_id is not None:
        merged["project_id"] = project_id
    if run_token is not None:
        merged["run_token"] = run_token
    if idempotency_key is not None:
        merged["idempotency_key"] = idempotency_key
    return merged


__all__ = [
    "_api_request",
    "_echo_json",
    "_format_daemon_api_error",
    "_load_operation_arguments",
    "_merge_common_arguments",
    "_read_daemon_token",
    "_split_csv",
]
