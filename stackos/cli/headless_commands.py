"""Unattended delivery of single issues. The daemon owns tracked delivery."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Annotated, Any

import typer

from .app import headless_app

Project = Annotated[
    str | None, typer.Option("--project", help="Project ID or slug, or a repos.yaml entry.")
]


def _report(action: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
    """Print one JSON result. Anything the runner refuses becomes a clean failure."""
    from stackos.headless.runner import EXPECTED, Runner, explain

    try:
        result = action(Runner())
    except KeyboardInterrupt as exc:
        typer.echo(f"headless: stopped by {str(exc) or 'the operator'}", err=True)
        raise typer.Exit(130) from None
    except EXPECTED as exc:
        typer.echo(f"headless: {explain(exc)}", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(result, indent=2, sort_keys=True, default=str))
    return result


@headless_app.command("preflight")
def headless_preflight(
    project: Project = None,
    offline: Annotated[
        bool,
        typer.Option(
            "--offline", help="Use local daemon configuration without fetching or probing sign-ins."
        ),
    ] = False,
) -> None:
    """Check this machine and each project before unattended work."""
    result = _report(lambda runner: runner.preflight(project, offline=offline))
    for target_name, items in (result.get("warnings") or {}).items():
        for warning in items:
            typer.echo(f"headless: warning ({target_name}): {warning}", err=True)
    if not result["ok"]:
        raise typer.Exit(1)


@headless_app.command("deliver")
def headless_deliver(
    issue: Annotated[str, typer.Argument(help="Issue key in the connected tracker.")],
    project: Project = None,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="Check intake and read the issue without creating a worktree."
        ),
    ] = False,
) -> None:
    """Submit one issue to tracked delivery and publish its verified draft."""
    result = _report(lambda runner: runner.deliver(issue, project, dry_run=dry_run))
    if result["outcome"] not in {"published", "dry_run"}:
        raise typer.Exit(1)


@headless_app.command("watch")
def headless_watch(
    project: Project = None,
    interval: Annotated[int, typer.Option(min=30, help="Seconds between passes.")] = 300,
    once: Annotated[bool, typer.Option("--once", help="Run one pass and stop.")] = False,
) -> None:
    """Deliver approved issues and resume answered ones, one at a time per project."""
    while True:
        ticks = _report(lambda runner: runner.watch_once(project))
        if once:
            bad = {"ACTION_REQUIRED", "blocked", "parked", "failed"}
            waits = any(tick.get("parked_needs_attention") for tick in ticks.values())
            raise typer.Exit(int(waits or any(t["status"] in bad for t in ticks.values())))
        time.sleep(interval)
