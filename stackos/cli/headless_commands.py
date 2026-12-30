"""CLI subcommands for `stackos headless` (`preflight`, `deliver`, `watch`).

Imports from `stackos.headless.*` stay inside command bodies so `stackos --help`
and CLI app startup never eagerly load plugin manifests or heavy delivery runtimes.
"""

from __future__ import annotations

import json
import shlex
from typing import Annotated, Literal

import typer

from .app import headless_app

HeadlessReviewerMode = Literal["single", "triad"]


@headless_app.command("preflight")
def headless_preflight(
    project: Annotated[
        str | None,
        typer.Option("--project", "-p", help="Filter by StackOS project ID, slug, or repo name."),
    ] = None,
    offline: Annotated[
        bool,
        typer.Option("--offline", help="Skip live Linear/GitHub network probes."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable preflight JSON."),
    ] = False,
) -> None:
    """Validate canonical repos.yaml binding, preset pins, git base, lease health, and auth."""
    from stackos.headless.runner import run_preflight

    try:
        report = run_preflight(project_selector=project, skip_network=offline)
    except (OSError, RuntimeError, ValueError) as exc:
        if json_output:
            typer.echo(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            typer.echo(f"preflight failed: {exc}", err=True)
        raise typer.Exit(code=1) from None

    if json_output:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        typer.echo(f"Canonical repos.yaml: {report.repos_config_path}")
        lease = report.lease_health
        reap_note = (
            f" (reaped stale lease: {lease['reap_reason']})" if lease["reaped_stale_lease"] else ""
        )
        typer.echo(
            f"Slice lease store: {'ACTIVE' if lease['active_lease'] else 'FREE'}{reap_note} "
            f"(history={lease['history_count']})"
        )
        typer.echo(
            f"Linear auth: {'OK' if report.linear_auth['ok'] else report.linear_auth.get('error')}"
        )
        typer.echo(
            f"GitHub auth: {'OK' if report.github_auth['ok'] else report.github_auth.get('error')}"
        )
        for repo in report.repositories:
            pid = repo["project_id"] if repo["project_id"] is not None else "unlinked"
            typer.echo(
                f"- {repo['name']} (project_id={pid}, base={repo['base_branch']}): "
                f"{'OK' if repo['ok'] else 'BLOCKED'}"
            )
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
        typer.Argument(help="Linear issue identifier, e.g. MYB-325."),
    ],
    project: Annotated[
        str | None,
        typer.Option("--project", "-p", help="Optional StackOS project ID, slug, or repo name."),
    ] = None,
    reviewer_mode: Annotated[
        HeadlessReviewerMode,
        typer.Option("--reviewer-mode", help="Review quorum mode: single (Carbon High) or triad."),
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
    """Deliver one Linear issue in an isolated worktree with lease heartbeat and review arbiter."""
    from stackos.headless.linear_bus import LinearBusError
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
    except (LinearBusError, OSError, RuntimeError, ValueError) as exc:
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
        typer.Option("--interval", min=5, help="Linear polling interval in seconds."),
    ] = 60,
    project: Annotated[
        str | None,
        typer.Option("--project", "-p", help="Filter by StackOS project ID, slug, or repo name."),
    ] = None,
    queue_label: Annotated[
        str | None,
        typer.Option("--queue-label", help="Linear label marking StackOS queue items."),
    ] = "stackos",
    queue_state: Annotated[
        str | None,
        typer.Option("--queue-state", help="Linear workflow state for ready items."),
    ] = "Todo",
    owner_label: Annotated[
        str,
        typer.Option("--owner-label", help="Escalation label blocking auto-claim until cleared."),
    ] = "needs-owner",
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
    """Poll Linear via LINEAR_API_KEY and auto-resume cleared needs-owner worktrees."""
    from stackos.headless.linear_bus import LinearBusError
    from stackos.headless.runner import run_watch_loop

    def _emit(tick: dict[str, object]) -> None:
        if json_output:
            typer.echo(json.dumps(tick))
        else:
            typer.echo(f"[watch] action={tick.get('action')} issue={tick.get('issue_id') or '-'}")

    try:
        run_watch_loop(
            interval_seconds=interval,
            once=once,
            project_selector=project,
            queue_label=queue_label or None,
            queue_state=queue_state or None,
            owner_label=owner_label,
            reviewer_mode=reviewer_mode,
            on_tick=_emit,
        )
    except (LinearBusError, OSError, RuntimeError, ValueError) as exc:
        typer.echo(f"headless watch failed: {exc}", err=True)
        raise typer.Exit(code=1) from None
