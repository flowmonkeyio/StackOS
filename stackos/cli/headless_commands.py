"""CLI subcommands for `stackos headless` (`preflight`, `deliver`, `watch`).

Imports from `stackos.headless.*` stay inside command bodies so `stackos --help`
and CLI app startup never eagerly load plugin manifests or heavy delivery runtimes.
"""

from __future__ import annotations

import json
import shlex
from typing import Annotated, Any, Literal

import typer

from .app import headless_app

HeadlessReviewerMode = Literal["single", "triad"]


@headless_app.command("preflight")
def headless_preflight(
    project: Annotated[
        str | None,
        typer.Option("--project", "-p", help="Filter by StackOS project ID, slug, or repo name."),
    ] = None,
    reviewer_mode: Annotated[
        HeadlessReviewerMode,
        typer.Option("--reviewer-mode", help="Review quorum mode to validate: single or triad."),
    ] = "single",
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Skip daemon, tracker, GitHub and agent probes."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable preflight JSON."),
    ] = False,
) -> None:
    """Check this machine and the delivery base of each selected repository."""
    from stackos.headless.runner import run_preflight

    try:
        report = run_preflight(
            project_selector=project,
            reviewer_mode=reviewer_mode,
            skip_network=offline,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        if json_output:
            typer.echo(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            typer.echo(f"preflight failed: {exc}", err=True)
        raise typer.Exit(code=1) from None

    if json_output:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        typer.echo(f"Canonical repos.yaml: {report.repos_config_path or 'not configured'}")
        runtime = report.local_runtime
        typer.echo(f"Local runtime: {'OK' if runtime['ok'] else 'ACTION_REQUIRED'}")
        for name in ("lease_store", "checkouts", "tracker", "vcs", "agent_hosts"):
            part = runtime[name]
            entries = [
                entry
                for key in ("projects", "repositories", "hosts")
                for entry in part.get(key, [])
                if not entry["ok"]
            ]
            state = part.get("status") or ("OK" if part["ok"] else "ACTION_REQUIRED")
            typer.echo(f"- {name}: {state}")
            for error in [part.get("error"), *(entry["error"] for entry in entries)]:
                if error:
                    typer.echo(f"    {error}")
        for repo in report.delivery_base:
            pid = repo["project_id"] if repo["project_id"] is not None else "unlinked"
            typer.echo(
                f"Delivery base {repo['name']} (project_id={pid}, base={repo['base_branch']}@"
                f"{(repo['source_revision'] or 'missing')[:12]}): {repo['status']}"
            )
            if repo["error"]:
                typer.echo(f"    {repo['error']}")
            for preset in repo["presets"]:
                typer.echo(
                    f"    [{preset['code']}] {preset['preset_id']} v{preset['pinned_version']} "
                    f"(latest={preset['global_latest_version']})"
                )
    if not report.ok:
        raise typer.Exit(code=1)


@headless_app.command("deliver")
def headless_deliver(
    issue_id: Annotated[
        str,
        typer.Argument(help="Tracker issue identifier, e.g. PROJ-101."),
    ],
    project: Annotated[
        str | None,
        typer.Option("--project", "-p", help="Optional StackOS project ID, slug, or repo name."),
    ] = None,
    reviewer_mode: Annotated[
        HeadlessReviewerMode,
        typer.Option("--reviewer-mode", help="Review quorum mode: single or triad."),
    ] = "single",
    max_files: Annotated[
        int | None,
        typer.Option("--max-files", min=1, help="Override maximum touched files budget."),
    ] = None,
    gate_cmd: Annotated[
        str | None,
        typer.Option("--gate-cmd", help="Explicit deterministic verification command."),
    ] = None,
    allow_glob: Annotated[
        list[str] | None,
        typer.Option("--allow-glob", help="Allowed write glob (repeatable)."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Prepare worktree and context pack without running agents."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable delivery outcome JSON."),
    ] = False,
) -> None:
    """Deliver one tracker issue in an isolated worktree with lease heartbeat and review arbiter."""
    from stackos.headless.runner import deliver_issue

    parsed_gate = tuple(shlex.split(gate_cmd)) if gate_cmd else None
    parsed_globs = tuple(allow_glob) if allow_glob else None
    try:
        outcome = deliver_issue(
            issue_id,
            project_selector=project,
            reviewer_mode=reviewer_mode,
            max_files_override=max_files,
            gate_command_override=parsed_gate,
            allowed_globs_override=parsed_globs,
            dry_run=dry_run,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        if json_output:
            typer.echo(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            typer.echo(f"headless deliver failed: {exc}", err=True)
        raise typer.Exit(code=1) from None

    if json_output:
        typer.echo(json.dumps(outcome.to_dict(), indent=2))
    else:
        typer.echo(f"{outcome.issue_id}: {outcome.status}")
        typer.echo(f"Worktree: {outcome.worktree_path}")
        if outcome.pr_url:
            typer.echo(f"Draft PR: {outcome.pr_url}")
        if outcome.reason:
            typer.echo(f"Detail: {outcome.reason}")

    if outcome.status in {"escalated_needs_owner", "review_transport_blocked"}:
        raise typer.Exit(code=2)


@headless_app.command("watch")
def headless_watch(
    interval: Annotated[
        int,
        typer.Option("--interval", min=5, help="Tracker polling interval in seconds."),
    ] = 60,
    project: Annotated[
        str | None,
        typer.Option("--project", "-p", help="Filter by StackOS project ID, slug, or repo name."),
    ] = None,
    queue_label: Annotated[
        str | None,
        typer.Option("--queue-label", help="Override each project's queue label ('' for any)."),
    ] = None,
    queue_state: Annotated[
        str | None,
        typer.Option("--queue-state", help="Override each project's queue state ('' for any)."),
    ] = None,
    owner_label: Annotated[
        str | None,
        typer.Option("--owner-label", help="Override each project's owner hold label."),
    ] = None,
    reviewer_mode: Annotated[
        HeadlessReviewerMode,
        typer.Option("--reviewer-mode", help="Review quorum mode: single or triad."),
    ] = "single",
    once: Annotated[
        bool,
        typer.Option("--once", help="Run a single poll tick and exit."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit JSON output per poll tick."),
    ] = False,
) -> None:
    """Poll each project's tracker queue and resume parked issues that their owner answered."""
    from stackos.headless.runner import run_watch_loop

    def _emit(tick: dict[str, Any]) -> None:
        if json_output:
            typer.echo(json.dumps(tick))
        else:
            typer.echo(f"[watch] action={tick.get('action')} issue={tick.get('issue_id') or '-'}")
            if tick.get("reason"):
                typer.echo(f"    {tick['reason']}")
            for parked in tick.get("parked_needs_attention") or []:
                typer.echo(f"    {parked['issue_id']} needs attention: {parked['reason']}")
            for skipped in tick.get("skipped_projects") or []:
                typer.echo(f"    project {skipped['project_id']} skipped: {skipped['error']}")

    try:
        run_watch_loop(
            interval_seconds=interval,
            once=once,
            project_selector=project,
            queue_label=queue_label,
            queue_state=queue_state,
            owner_label=owner_label,
            reviewer_mode=reviewer_mode,
            on_tick=_emit,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        typer.echo(f"headless watch failed: {exc}", err=True)
        raise typer.Exit(code=1) from None
