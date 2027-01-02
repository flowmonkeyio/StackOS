"""Tracker ingress and publication for daemon-owned tracked delivery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import runpy
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import lru_cache, partial
from operator import itemgetter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

from stackos.artifacts import redact_secret_text, redact_secrets
from stackos.backups.filesystem import atomic_json
from stackos.cli_transport import DaemonAPIError
from stackos.config import Settings, get_settings
from stackos.headless import jail as jails
from stackos.headless import lease as leases
from stackos.headless import tracker as trackers
from stackos.headless.jail import GitError, JailViolation, git
from stackos.headless.lease import Json
from stackos.host_mcp import service as hosts
from stackos.host_mcp.agent_execution import InvocationCancelled, ManagedProcessControl
from stackos.host_mcp.discovery import unattended_env
from stackos.repositories.base import RepositoryError
from stackos.repositories.tracker.setup import _delivery_role_defaults
from stackos.repositories.tracker.workflow import workflow_step_ticket_key
from stackos.task_delivery import (
    _replacement_reviewer,
    _retired_inspection,
    _validate_execution_requirements,
)
from stackos.workflows import template_loader as templates
from stackos.workflows.template_schema import ActionContractSpec
from stackos.workspace_identity import path_fingerprint

WORKFLOW = "engineering.tracked-delivery"
BUILDER, REVIEWER = "delivery_agent", "review_agent"
# Only a full URL can have a port. In git@host:42/name the number is part of the path.
_REMOTE = re.compile(
    r"(\w[\w+.-]*://)?(?:[^@/]+@)?(?P<host>[^/:]+(?(1)(?::\d+)?))(?(1):?/|[:/])(?P<path>.+)"
)
_PORTS = {"ssh://": ":22", "https://": ":443", "http://": ":80", "git://": ":9418"}
_BARE = re.compile(
    r"\b(?:gh[oprsu]_|github_pat_|glpat-|lin_[a-z]+_|xox[a-z]-|xapp-|AIza)[\w-]{16,}"
    # Ordinary identifiers start like these too, but have neither digits nor capitals.
    r"|\b(?:npm_|[rs]k[-_])(?=[\w-]*[A-Z\d])[\w-]{16,}|\b(?i:authorization)\W{1,4}(?i:basic)\s+\S+"
    r"|\bA[KS]IA[A-Z0-9]{16}\b|\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*|(?<=://)[^/\s:@]*:[^/\s@]+(?=@)"
)
_SECRET = re.compile(r"(?i)token|secret|pass(w|phr)|key(_|$)|credential|auth(?!or)|_(pat|dsn)$")
_WORD = re.compile(r"(?s)[a-z]{0,11}|.{0,7}")  # Values such as "postgres" also occur in plain text.
_IDENT = re.compile(r"[^<>]+?\s+<[^<>@\s]+@[^<>@\s]+>\s+\d+\s+[+-]\d{4}")
# Some apps take a prompt as one argument. Linux allows 128 KiB there, instructions included.
_MAX_BODY = 80_000


class ActionRequired(RuntimeError):
    """An operator must fix the setup before unattended work can start."""


# What a run reports instead of raising, so one project's odd data never stops the others.
_ODD = (ValueError, LookupError, TypeError, AttributeError, StopIteration)
_ERRORS = (RuntimeError, OSError, subprocess.TimeoutExpired, InvocationCancelled)
EXPECTED = (*_ERRORS, RepositoryError, *_ODD)


def clean(value: Any) -> Any:
    """Remove credentials from anything about to be stored, printed or posted."""
    if isinstance(value, dict):
        return redact_secrets({key: clean(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return [clean(item) for item in value]
    if not isinstance(value, str):
        return value
    for name, secret in os.environ.items():
        if _SECRET.search(name) and not _WORD.fullmatch(secret):
            value = value.replace(secret, "[redacted]")
    return redact_secret_text(_BARE.sub("[redacted]", value))


def explain(problem: Any) -> str:
    payload = getattr(problem, "payload", None)
    detail = payload.get("detail") if isinstance(payload, dict) else payload
    return str(clean(str(detail or problem) or type(problem).__name__))[:600]


def require(condition: Any, problem: str) -> None:
    if not condition:
        raise ActionRequired(problem)


@lru_cache(maxsize=1)
def repository_contract() -> Any:
    """Load the engineering plugin's repos.yaml contract from the clone or the wheel."""
    roots = templates._clone_plugins_root(), templates._bundled_plugins_root()
    found = [Path(f"{r}/engineering/scripts/bounded_slice.py") for r in roots if r]
    path = next((p for p in found if p.is_file()), None)
    require(path, "The engineering plugin's repository contract is not installed")
    assert path is not None
    actions = yaml.safe_load(path.with_name("tracker_actions.yaml").read_text())["action_contracts"]
    return SimpleNamespace(
        actions=actions, **runpy.run_path(str(path), run_name="_stackos_repository")
    )


@contextmanager
def stoppable() -> Iterator[None]:
    """Turn a stop request into an exception, so every guard unwinds and kills its group."""
    numbers = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)  # Unless ignored, as under nohup.

    def stop(number: int, _frame: Any) -> None:
        for each in numbers:
            signal.signal(each, signal.SIG_IGN)  # A second request must not cut cleanup short.
        raise KeyboardInterrupt(signal.Signals(number).name)

    previous = {n: signal.signal(n, stop) for n in numbers if signal.getsignal(n) != signal.SIG_IGN}
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


class Checks(dict[str, Json]):
    """Named preflight results. A failed check never hides the ones after it."""

    def step(self, name: str, action: Callable[[], Any], detail: Any = None) -> Any:
        try:
            value = action()
        except EXPECTED as exc:
            self[name] = {"status": "ACTION_REQUIRED", "detail": explain(exc)}
            return None
        if detail:
            row: Json = {"detail": detail(value)}
        elif isinstance(value, dict) and "detail" in value:
            row = value
        else:
            row = {"detail": value}
        cleaned = clean(row)
        extra = (
            {k: v for k, v in cleaned.items() if k != "status"}
            if isinstance(cleaned, dict)
            else {"detail": cleaned}
        )
        self[name] = {"status": "ok", **extra}
        return value

    @property
    def problems(self) -> str:
        failed = {k: row["detail"] for k, row in self.items() if row["status"] == "ACTION_REQUIRED"}
        return "; ".join(f"{name}: {detail}" for name, detail in failed.items())


@dataclass(frozen=True)
class Target:
    name: str
    project_id: int
    root: Path
    recorded_remote: str | None
    spec: Any = None


@dataclass(frozen=True)
class Plan:
    target: Target
    remote: str
    forge: tuple[str, str]
    base_branch: str
    revision: str
    inputs: Json
    contracts: list[Any]
    gate: tuple[str, ...]
    budget: jails.WriteBudget
    declared: frozenset[str]
    draft_commands: dict[str, list[str]]

    def tracker(self, call: trackers.OperationCall, write_scope: str = "") -> trackers.Tracker:
        return trackers.Tracker(self.target.project_id, self.contracts, call, write_scope)

    def jail(self, key: str) -> jails.Jail:
        return jails.Jail(self.target.root, key, self.revision, self.budget, self.declared)

    def queues(self, item: trackers.Issue) -> bool:
        state, label = itemgetter("queue_state", "queue_label")(self.inputs)
        return bool(item.state == state and label in item.labels)


def remote_identity(url: str) -> tuple[str, str]:
    """Reduce a Git URL to (host, path), so equal remotes compare equal."""
    found = None if url.startswith(("/", "~", ".")) else _REMOTE.match(url)
    scheme, host, path = found.group(1, "host", "path") if found else ("", "", url)
    host = host.lower().removesuffix(_PORTS.get(scheme, ":"))  # Another port is another server.
    return host, path.strip("/").removesuffix(".git")


def installed(program: str) -> str:
    require(shutil.which(program), f"{program} is not installed")
    return program


def _git_config(root: Path, key: str) -> str:
    return git(root, "config", "--default", "", "--get", key).strip()


def _check_git_identity(root: Path) -> None:
    user_name = _git_config(root, "user.name")
    user_email = _git_config(root, "user.email")
    fallback_email = os.environ.get("EMAIL", "")
    for role, var in (("author", "GIT_AUTHOR_IDENT"), ("committer", "GIT_COMMITTER_IDENT")):
        env_name = os.environ.get(f"GIT_{role.upper()}_NAME")
        env_email = os.environ.get(f"GIT_{role.upper()}_EMAIL")
        raw_name = (
            env_name if env_name is not None else (_git_config(root, f"{role}.name") or user_name)
        )
        raw_email = (
            env_email
            if env_email is not None
            else (_git_config(root, f"{role}.email") or user_email or fallback_email)
        )
        ident = git(root, "var", var).strip()
        require(
            "<" not in raw_name
            and ">" not in raw_name
            and "<" not in raw_email
            and ">" not in raw_email
            and _IDENT.fullmatch(ident) is not None,
            f"Configure Git {role} identity without angle-bracket placeholder tokens ({var})",
        )


def _repository(target: Target, inputs: Json, live: bool) -> tuple[str, tuple[str, str], str, str]:
    """Return remote, its host and path, base branch and the fetched base revision."""
    root, recorded = target.root, target.recorded_remote
    top = Path(git(root, "rev-parse", "--show-toplevel").strip()).resolve()
    require(top == root, f"{root} is not the top folder of a Git repository")
    _check_git_identity(root)
    urls = {name: git(root, "remote", "get-url", name) for name in git(root, "remote").split()}
    places = {name: remote_identity(url.strip()) for name, url in urls.items()}
    if recorded:
        places = {n: place for n, place in places.items() if place == remote_identity(recorded)}
    remote = "origin" if "origin" in places or not places else next(iter(places))
    clear = remote in places and (remote == "origin" or len(places) == 1)
    require(clear, "No single Git remote matches the project's recorded remote")
    pushes = git(root, "remote", "get-url", "--push", "--all", remote).splitlines()
    same = {remote_identity(url) for url in pushes} == {places[remote]}
    require(same, f"{remote} pushes to a different repository than it fetches from")
    base, prefix = target.spec.base_branch or inputs.get("base_branch"), f"refs/remotes/{remote}/"
    with suppress(GitError):
        base = base or git(root, "symbolic-ref", f"{prefix}HEAD").strip().removeprefix(prefix)
    require(base, f"Name baseBranch in repos.yaml; {remote} has no default branch here")
    if live:  # Every later check then reads what the remote has now.
        git(root, "fetch", "--no-tags", remote, f"+refs/heads/{base}:{prefix}{base}")
    revision = git(root, "rev-parse", "--verify", f"{prefix}{base}^{{commit}}").strip()
    host, path = places[remote]
    return remote, (host.partition(":")[0], path), str(base), revision


def _gate(target: Target, revision: str) -> tuple[str, ...]:
    command = target.spec.gate_command
    if command is None:
        derived = repository_contract().derive_gate(partial(jails.show, target.root, revision))
        require(derived, "Add gateCommand to repos.yaml; the repository declares no proof")
        command = derived.command
    if "/" in command[0] and not os.path.isabs(command[0]):
        script = jails.show(target.root, revision, os.path.normpath(command[0]))
        require(script is not None, f"{command[0]} is not committed on the base branch")
    else:
        installed(command[0])
    return tuple(command)


class Runner:
    """Use the authenticated daemon for all project, plan and task reads and writes."""

    def __init__(self, settings: Settings | None = None, call: Any = None, repos_file: Any = None):
        self.settings = settings or get_settings()
        self.call: trackers.OperationCall = call or trackers.daemon_call(self.settings)
        self._repos_file: Path | None = repos_file
        self.leases = leases.SliceLeases(self.settings.state_dir)

    def operation(self, name: str, **kwargs: Any) -> Any:
        result = self.call(name, {**kwargs, "response_mode": "raw"})
        if name == "workspace.listBindings":
            return result["items"]
        return result.get("data", result) if isinstance(result, dict) else result

    def targets(self, selector: str | None) -> list[Target]:
        contract = repository_contract()
        specs = contract.load_repo_specs(self._repos_file or contract.repos_config_path())
        bindings = self.operation("workspace.listBindings")
        capacity = self.operation("tracker.deliveryCapacity")["projects"]
        projects = {p["project_id"]: p["project_slug"] for p in capacity}
        targets = []
        for name, spec in specs.items():
            require(
                name != "configuration",
                "Rename 'configuration' in repos.yaml; that preflight check name is reserved",
            )
            root = spec.path.resolve()
            matches = [
                b
                for b in bindings
                if b.get("last_known_root")
                and Path(b["last_known_root"]).resolve() == root
                and b["project_id"] in projects
            ]
            if (
                selector
                and selector != name
                and not any(
                    selector in {str(b["project_id"]), projects[b["project_id"]]} for b in matches
                )
            ):
                continue
            ids = {b["project_id"] for b in matches}
            require(
                len(ids) == 1 and spec.project_id in {None, *ids},
                f"Check the project binding for {name}",
            )
            binding = max(matches, key=lambda b: b["updated_at"])
            targets.append(
                Target(name, binding["project_id"], root, binding["git_remote_url"], spec)
            )
        require(targets, "No matching repository in repos.yaml")
        require(
            len({t.project_id for t in targets}) == len(targets), "Duplicate project in repos.yaml"
        )
        return targets

    def _roles(self, target: Target, live: bool) -> frozenset[str]:
        data = self.operation(
            "tracker.get",
            project_id=target.project_id,
            include_graph=False,
            task_index_only=True,
        )
        defaults = (data["tracker"]["config_json"] or {}).get("delivery") or {}
        paths = set()
        keys = dict.fromkeys((BUILDER, REVIEWER, *(defaults.get("agents") or {})))
        roles = [(key, _delivery_role_defaults(defaults, key)) for key in keys]
        # Main launch preferences are distinct from the workflow's mapped roles.
        if defaults.get("main_agent") is not None:
            roles.append(("main_agent", defaults["main_agent"]))
        for key, role in roles:
            source = role.get("source_ref") or {}
            if file := source.get("source_path"):
                paths.add(file)
            host = role.get("host_key") or source.get("host_key") or defaults.get("host_key")
            require(role and host, f"Configure {key} and its host")
            definition = hosts._definition_by_key(str(host))
            require(
                definition and definition.run_agent and definition.unattended,
                f"Unsupported host for {key}",
            )
            sandbox = _validate_execution_requirements(
                key,
                {**role, "host_key": host},
                phase="review" if key == REVIEWER else "delivery",
            )
            if definition and definition.unattended_cli:
                require(definition.unattended_cli(sandbox, live), f"No compatible CLI for {key}")
            elif definition and definition.cli:
                require(definition.cli(target.root), f"Install the CLI for {key}")
        return jails.declared_role_paths(target.root, paths)

    def plan(self, target: Target, live: bool) -> Plan:
        spec = target.spec
        inputs = spec.model_dump()
        require(
            len({spec.queue_state, spec.working_state, spec.review_state}) == 3,
            "Use distinct tracker states",
        )
        remote, forge, base, revision = _repository(target, inputs, live)
        sources = self._roles(target, live)
        for source in sources:
            require(
                jails.show(target.root, revision, source) is not None,
                f"Missing committed role source {source}",
            )
        valid = self.operation(
            "runPlan.validate",
            project_id=target.project_id,
            workflow_key=WORKFLOW,
            inputs_json={"goal": "Validate unattended delivery"},
            enforce_required_inputs=True,
        )
        require(valid.get("valid"), "Check tracked-delivery workflow and project setup")
        if spec.bootstrap_command and "/" not in spec.bootstrap_command[0]:
            installed(spec.bootstrap_command[0])
        default_actions = repository_contract().actions
        contracts = [
            ActionContractSpec.model_validate(item)
            for item in spec.tracker_actions or default_actions
        ]
        commands = spec.draft_pr_commands.get(forge[0])
        require(commands or not forge[0], "Configure draftPrCommands for this forge")
        draft = commands.model_dump(mode="json") if commands else {}
        if draft:
            installed(draft["create"][0])
        budget = jails.WriteBudget(
            spec.max_files or 30, spec.max_diff_lines or 2500, spec.allowed_write_globs
        )
        plan = Plan(
            target,
            remote,
            forge,
            base,
            revision,
            inputs,
            contracts,
            _gate(target, revision),
            budget,
            sources,
            draft,
        )
        plan.tracker(self.call)
        return plan

    def preflight(self, selector: str | None = None, *, offline: bool = False) -> Json:
        checks = Checks()
        targets = checks.step(
            "configuration", lambda: self.targets(selector), lambda ts: [t.name for t in ts]
        )
        for target in targets or []:

            def inspect(t: Target = target) -> Json:
                plan = self.plan(t, not offline)
                owners = list(t.spec.owner_principal_refs)
                row: Json = {
                    "detail": plan.revision,
                    "owner_principal_refs": owners,
                    "viewer_principal_ref": None,
                }
                if not offline:
                    viewer = plan.tracker(self.call).verify_viewer(plan.inputs)
                    row["viewer_principal_ref"] = viewer
                    row["viewer_in_owner_principal_refs"] = viewer in owners
                    if owners and viewer not in owners:
                        row["warnings"] = [
                            "ownerPrincipalRefs does not include the authenticated tracker "
                            f"viewer ({viewer}); refresh ownerPrincipalRefs after rotating "
                            "installation seeds or tracker credentials if this account posts "
                            "owner replies."
                        ]
                    if command := plan.draft_commands.get("probe"):
                        configured_command(command, t.root, ManagedProcessControl())
                return row

            checks.step(target.name, inspect)
        warnings = {
            name: row["warnings"]
            for name, row in checks.items()
            if isinstance(row.get("warnings"), list) and row["warnings"]
        }
        return {
            "ok": not checks.problems,
            "status": "ACTION_REQUIRED" if checks.problems else "READY",
            "checks": checks,
            "warnings": warnings,
        }

    def deliver(self, key: str, selector: str | None = None, *, dry_run: bool = False) -> Json:
        targets = self.targets(selector)
        require(len(targets) == 1, "Choose exactly one project")
        plan = self.plan(targets[0], True)
        issue = plan.tracker(self.call).find(key)
        if dry_run:
            return {"outcome": "dry_run", "issue": issue.key, "gate": list(plan.gate)}
        result = self._advance(plan, issue)
        while result["outcome"] in {"queued", "running"}:
            time.sleep(2)
            result = self._advance(plan, issue)
        return result

    def _advance(self, plan: Plan, issue: trackers.Issue, watch: bool = False) -> Json:
        with (
            stoppable(),
            self.leases.acquire(
                jails.common_dir(plan.target.root), issue.key, plan.target.project_id
            ) as lease,
        ):
            return Delivery(self, lease, plan).advance(issue, watch)

    def watch_once(self, selector: str | None = None) -> Json:
        ticks: Json = {}
        ready: list[tuple[Plan, trackers.Tracker, list[trackers.Issue]]] = []
        claims: dict[tuple[tuple[str, ...], str], str] = {}
        for target in self.targets(selector):
            try:
                plan = self.plan(target, True)
                tracker = plan.tracker(self.call)
                queue = tracker.queue(target.spec.queue_state, target.spec.queue_label)
                for issue in queue:
                    other = claims.setdefault((tracker.providers, issue.ref), target.name)
                    if other != target.name:
                        collision = {
                            "status": "failed",
                            "detail": "Overlapping tracker queues. Set distinct queueLabel values.",
                        }
                        ticks[other] = ticks[target.name] = collision
                ready.append((plan, tracker, queue))
            except EXPECTED as exc:
                ticks[target.name] = {"status": "failed", "detail": explain(exc)}
        for plan, tracker, queue in ready:
            target = plan.target
            if target.name in ticks:
                continue
            try:
                rows = trackers.ReplyCursor(self.settings.state_dir, target.project_id).rows()
                waiting: Json = {}
                tick: Json = {"status": "idle", "parked_needs_attention": waiting}
                pending = {
                    ref: r for ref, r in rows.items() if r.get("workflow") or r.get("published")
                }
                for ref in dict.fromkeys([*pending, *(item.ref for item in queue)]):
                    item = tracker.issue(ref)
                    result = self._advance(plan, item, watch=True)
                    if result["outcome"] == "waiting":
                        waiting[item.key] = result["reason"]
                        continue
                    if result["outcome"] != "skipped":
                        tick.update(status=result["outcome"], delivery=result)
                        break
                ticks[target.name] = tick
            except EXPECTED as exc:
                ticks[target.name] = {"status": "failed", "detail": explain(exc)}
        return ticks


def configured_command(command: list[str], cwd: Path, control: Any, **values: str) -> str:
    """Run one configured publication command as the operator, without a shell."""
    argv = [re.sub(r"{(\w+)}", lambda m: values.get(m[1], m[0]), part) for part in command]
    # A program it leaves behind could hold a pipe open for hours, so it writes to files.
    with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as err:
        try:
            streams = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": err}
            code = control.spawn(argv, cwd=cwd, **streams).wait(timeout=120)
        finally:
            control.stop()
        printed, problem = (stream.seek(0) or stream.read().strip() for stream in (out, err))
    if code:
        raise GitError(f"{argv[0]} failed: {clean(problem or printed)[-300:]}")
    return str(printed)


def _review_replacement(ticket: Json, delivery: Json) -> Json | None:
    """Pin the original candidate and reviewer for the daemon's replacement protocol."""
    evidence = (ticket.get("completion_evidence_json") or {}).get("automatic_delivery") or {}
    session = (evidence.get("sessions") or {}).get("review") or {}
    sha = (evidence.get("candidate") or {}).get("commit_sha")
    reviewer = _replacement_reviewer(delivery, evidence)
    if not reviewer or not sha or not evidence.get("attempt"):
        return None
    digest = hashlib.sha256(json.dumps(reviewer, sort_keys=True).encode())
    return {
        "ticket_key": ticket["key"],
        "expected_attempt": evidence["attempt"],
        "expected_review_thread_id": session.get("thread_id"),
        "expected_candidate_commit_sha": sha,
        "expected_reviewer_snapshot_digest": digest.hexdigest(),
        "reason": "Owner requested independent review of the retained candidate",
    }


class Delivery:
    def __init__(self, runner: Runner, lease: leases.SliceLease, plan: Plan):
        self.runner, self.lease, self.plan = runner, lease, plan
        self.tracker = plan.tracker(runner.call, lease.lease_id)
        self.cursor = trackers.ReplyCursor(runner.settings.state_dir, plan.target.project_id)
        self.replies: list[trackers.Comment] = []

    def _record(self, name: str, **facts: Any) -> None:
        if self.folder.resolve() != self.folder:
            raise JailViolation("The run folder is redirected")
        path = self.folder / f"{name}.json"
        atomic_json(path, clean(facts))
        self.jail.accept(path)

    def op(self, name: str, **kwargs: Any) -> Any:
        self.lease.check()
        return self.runner.operation(name, project_id=self.plan.target.project_id, **kwargs)

    def advance(self, issue: trackers.Issue, watch: bool) -> Json:
        self.issue = issue
        self.title = f"{issue.key}: {' '.join(issue.title.split())}"[:200]
        row = self.cursor.rows().get(issue.ref, {})
        self.state = row.get("workflow") or {}
        self.jail = self.plan.jail(issue.key)
        if not self.state and watch and not self.plan.queues(issue):
            return {"outcome": "skipped"}
        if (
            self.state
            and issue.state
            not in {self.plan.target.spec.queue_state, self.plan.target.spec.working_state}
            and not row.get("published")
        ):
            return {"outcome": "waiting", "reason": "The issue left the delivery queue."}
        spec = self.plan.target.spec
        if row.get("parked"):
            self.replies = self.cursor.unread(
                row, self.tracker.comments(issue), set(spec.owner_principal_refs)
            )
            if not row.get("resumable") or not (self.replies or self.plan.queues(issue)):
                return {"outcome": "waiting", "reason": row["reason"]}
        folder = self.state.get("folder", self.lease.lease_id[:12])
        if not re.fullmatch("[0-9a-f]{12}", folder):
            raise JailViolation("Invalid run folder")
        self.folder = self.jail.root / ".stackos" / "runs" / issue.key / folder
        if self.folder.resolve() != self.folder:
            raise JailViolation("Invalid or redirected run folder")
        if self.state:
            require(self.state["issue"] == issue.key, "The issue key changed during delivery")
            self.jail.base_sha = self.state["base_sha"]
            self.jail.verify_location()
            self.jail.baseline = self.jail.snapshot_protected_control_state()
            if self._fingerprint() != self.state["protected"]:
                # Never accept a changed control plane as the new baseline, even on error.
                return self._park("protected_changed", resumable=False, save=False)
        try:
            if not self.state:
                self._prepare()
            if (done := row.get("published")) and self.jail.published(self.plan.remote) == done[
                "commit"
            ]:
                return self._finish_draft(done)
            return self._sync(row, watch)
        except EXPECTED as exc:
            if (
                self.folder.is_dir()
                and self.folder.resolve() == self.folder
                and hasattr(self.jail, "baseline")
            ):
                self._record("stopped", error=explain(exc))
                if self.state and self.lease.held:
                    return self._park(
                        "controller_check",
                        resumable=not isinstance(exc, JailViolation)
                        and not (
                            isinstance(exc, DaemonAPIError)
                            and exc.status_code in {400, 403, 404, 409, 412, 422}
                        ),
                    )
            raise

    def _save(self) -> None:
        self.state["protected"] = self._fingerprint()
        with self.cursor.row(self.lease, self.issue) as row:
            row["workflow"] = self.state

    def _fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(self.jail.baseline, sort_keys=True).encode()).hexdigest()

    def _prepare(self) -> None:
        if self.jail.published(self.plan.remote):
            raise JailViolation("The issue branch already exists on the remote")
        self.folder.mkdir(mode=0o700, parents=True)
        jails.keep_out_of_git(self.jail.root / ".stackos" / "runs")
        self.jail.create()
        location = str(self.jail.worktree)
        bindings = self.op("workspace.listBindings")
        fingerprint = path_fingerprint(location)
        require(fingerprint, "Invalid workspace root")
        known = [
            b
            for b in bindings
            if b.get("last_known_root") == location or b.get("repo_fingerprint") == fingerprint
        ]
        if not known:
            self.op("workspace.connect", repo_fingerprint=fingerprint, last_known_root=location)
        else:
            require(
                all(
                    b["project_id"] == self.plan.target.project_id
                    and b["last_known_root"] == location
                    and b["repo_fingerprint"] == fingerprint
                    for b in known
                ),
                "Worktree binding changed",
            )
        self._bootstrap()
        self.state = {
            "issue": self.issue.key,
            "base_sha": self.plan.revision,
            "folder": self.folder.name,
        }
        self._save()

    def _bootstrap(self) -> None:
        spec = self.plan.target.spec
        if spec.bootstrap_command:
            self._command("bootstrap", spec.bootstrap_command, self.plan.revision)
            self.jail.verify_location()
            require(
                not git(self.jail.worktree, "status", "--porcelain", "--untracked-files=all")
                and git(self.jail.worktree, "rev-parse", "HEAD").strip() == self.plan.revision,
                "Bootstrap changed the candidate",
            )

    def _command(self, stage: str, command: tuple[str, ...], commit: str) -> None:
        cwd = self.jail.worktree
        env = {**unattended_env(os.environ, cwd), "CI": "true"}
        with tempfile.TemporaryFile() as output:
            with self.lease.children(60 * self.plan.target.spec.stage_timeout_minutes) as guard:
                run = self.lease.control(guard).spawn
                code = run(
                    list(command),
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                ).wait()
            self.lease.check()
            self.jail.verify_protected()
            output.seek(max(0, output.seek(0, os.SEEK_END) - 200000))
            self._record(
                stage, commit=commit, exit=code, output=output.read().decode("utf8", "replace")
            )
        require(code == 0 and not guard.timed_out, f"{stage} failed")

    def _recovery(self, plan: Json, tickets: list[Json], delivery: Json) -> Json | None:
        """Offer a reply only for a supported rehandoff. Recheck on the reply."""
        if delivery["status"] == "paused":
            return {}
        stop = delivery.get("stop_context") or {}
        if delivery["status"] != "stopped" or stop.get("code") not in {
            "agent_blocked",
            "agent_failed",
            "native_failure",
            "output_validation",
        }:
            return None
        ticket = next((t for t in tickets if t["key"] == delivery.get("ticket_key")), None)
        if not ticket or plan["status"] not in {"started", "failed"}:
            return None
        phase = stop.get("phase")
        evidence = (ticket.get("completion_evidence_json") or {}).get("automatic_delivery") or {}
        if any(
            ticket["key"] == workflow_step_ticket_key(plan["id"], s["step_id"])
            for s in plan["steps"]
        ):
            if evidence.get("sessions", {}).get(phase, {}).get("thread_id") or (
                phase == "review" and _retired_inspection(evidence.get("review", {}), delivery)
            ):
                return {}
            return None
        if (
            plan["status"] != "started"
            or ticket.get("status") not in {"in-progress", "failed"}
            or ticket.get("blocked_by")
            or not any(
                s["status"] == "running" and s["id"] == ticket.get("run_plan_step_id")
                for s in plan["steps"]
            )
        ):
            return None
        if (
            phase == "delivery"
            and stop["code"] == "agent_blocked"
            and ticket.get("blocker_reason")
            and evidence.get("delivery", {}).get("validated_outcome") == "blocked"
            and evidence.get("sessions", {}).get("delivery", {}).get("thread_id")
        ):
            return {"unblock": ticket["key"]}
        if phase != "review":
            return None
        request = _review_replacement(ticket, delivery)
        if (
            request is None
            or evidence["review"].get("launch", {}).get("inspection_head")
            != request["expected_candidate_commit_sha"]
        ):
            return None
        self.jail.verify_publishable(request["expected_candidate_commit_sha"])
        return {"replace_review": request}

    def _sync(self, row: Json, watch: bool) -> Json:
        spec = self.plan.target.spec
        if not self.state.get("plan_id"):
            current = self.tracker.issue(self.issue.ref)
            if watch and not self.plan.queues(current):
                with self.cursor.row(self.lease, self.issue) as stored:
                    stored["workflow"] = None
                return {"outcome": "skipped"}
            talk = self.tracker.conversation(
                self.tracker.comments(current), set(spec.owner_principal_refs)
            )
            goal = clean(f"{self.title}\n{current.body}\n{talk}")
            require(len(goal.encode()) <= _MAX_BODY, "Issue exceeds the delivery input limit")
            context = {
                "adapter_publishes": True,
                "base_sha": self.jail.base_sha,
                "issue": current.key,
                "allowed_write_globs": spec.allowed_write_globs,
                "max_files": self.plan.budget.max_files,
                "max_diff_lines": self.plan.budget.max_diff_lines,
            }
            created = self.op(
                "runPlan.create",
                workflow_key=WORKFLOW,
                title=clean(self.title),
                inputs_json={
                    "goal": goal,
                    "repo_context": context,
                    "release_intent": "Commit locally. Only the controller publishes. Never merge.",
                },
                idempotency_key=f"intake-{self.state['folder']}",
            )
            self.state["plan_id"] = created["id"]
            self._save()
        plan_id = self.state["plan_id"]
        task_key = f"workflow-{plan_id}"
        plan = self.op("runPlan.get", run_plan_id=plan_id)
        require(
            plan["template_key"] == WORKFLOW
            and plan["inputs_json"]["repo_context"]["issue"] == self.issue.key,
            "Workflow identity mismatch",
        )
        if plan["status"] == "draft":
            plan = self.op("runPlan.start", run_plan_id=plan_id)["plan"]
        tasks = self.op("tracker.get", task_key=task_key, include_graph=False)
        task = next(t for t in tasks["tasks"] if t["key"] == task_key)
        delivery = (task.get("metadata_json") or {}).get("delivery") or {}
        status = delivery.get("status")
        result = {"issue": self.issue.key, "task_key": task_key, "run_plan_id": plan_id}
        if delivery:
            require(
                delivery["project_dir"] == str(self.jail.worktree)
                and delivery["run_plan_id"] == plan_id,
                "The task moved to another worktree or workflow",
            )
        if status in ("queued", "running", "pausing") or delivery.get("slot_reserved"):
            return {**result, "outcome": "running" if status != "queued" else "queued"}
        if status == "complete" and task["status"] == "complete":
            if self.tracker.issue(self.issue.ref).state not in {
                spec.queue_state,
                spec.working_state,
            }:
                return {"outcome": "waiting", "reason": "The issue left the delivery queue."}
            # The scheduler can finish between the plan and task reads.
            if plan["status"] != "completed":
                plan = self.op("runPlan.get", run_plan_id=plan_id)
            require(plan["status"] == "completed", "Task and plan completion disagree")
            git(
                self.jail.root,
                "merge-base",
                "--is-ancestor",
                self.jail.base_sha,
                self.plan.revision,
            )
            return self._publish(delivery["completed_head"])
        if status == "manual":
            return self._park("manual", resumable=False)
        recovery: Json = {}
        if status:
            try:
                request = self._recovery(plan, tasks["tickets"], delivery)
            except (RepositoryError, JailViolation, GitError) as exc:
                self._record("reconciliation", error=explain(exc))
                request = None
            if not row.get("parked") or request is None:
                stop = delivery.get("stop_context") or {}
                code = stop.get("code", "review_hold")
                if request is not None and stop.get("phase") == "review":
                    self.state["review_head"] = git(self.jail.worktree, "rev-parse", "HEAD").strip()
                self._record("hold", status=status, code=code, detail=delivery.get("reason"))
                return self._park(code, resumable=request is not None)
            recovery = request
        if retained := self.state.get("review_head"):
            if retained == self.jail.base_sha:
                require(
                    git(self.jail.worktree, "rev-parse", "HEAD").strip() == retained,
                    "Retained base changed",
                )
            else:
                self.jail.verify_publishable(retained)
        metadata = plan.get("metadata_json") or {}
        updates: Json = {}
        if self.jail.base_sha != self.plan.revision:
            # Never reset a candidate or invalidate proof already accepted by the daemon.
            if (
                any(s["status"] in {"success", "skipped"} for s in plan["steps"])
                or git(self.jail.worktree, "rev-parse", "HEAD").strip() != self.jail.base_sha
                or git(self.jail.worktree, "status", "--porcelain", "--untracked-files=all")
            ):
                return self._park("base_changed", resumable=False)
            git(
                self.jail.root,
                "merge-base",
                "--is-ancestor",
                self.jail.base_sha,
                self.plan.revision,
            )
            self.jail.base_sha = self.plan.revision
            self.jail.create(resume=True)
            self._bootstrap()
            self.state["base_sha"] = self.plan.revision
            self._save()
        if (
            metadata.get("delivery_base", plan["inputs_json"]["repo_context"]["base_sha"])
            != self.jail.base_sha
        ):
            updates["delivery_base"] = self.jail.base_sha
        if self.replies:
            details = {c.ref: clean(c.body) for c in self.replies}
            require(
                len(json.dumps(details).encode()) <= _MAX_BODY, "Owner reply exceeds input limit"
            )
            updates["owner_replies"] = {**metadata.get("owner_replies", {}), **details}
        if updates:
            self.op("runPlan.update", run_plan_id=plan_id, metadata_json=updates)
        if plan["status"] == "failed" and row.get("parked"):
            failed = next(s for s in plan["steps"] if s["status"] == "failed")
            plan = self.op(
                "runPlan.reopen",
                run_plan_id=plan_id,
                step_id=failed["step_id"],
                reason="Owner requested continuation of the interrupted step",
            )["plan"]
        if plan["status"] != "started":
            return self._park("workflow_closed", resumable=False)
        step = next((s for s in plan["steps"] if s["status"] in {"running", "blocked"}), None)
        step = step or next(s for s in plan["steps"] if s["status"] == "pending")
        if not self.tracker.move(self.issue, spec.working_state, self.issue.state):
            return {"outcome": "skipped"}
        self.cursor.claim(self.lease, self.issue)
        try:
            if status == "paused":
                receipt = self.op(
                    "tracker.resumeDelivery",
                    task_key=task_key,
                    expected_handoff_id=delivery["handoff_id"],
                    expected_status=status,
                    idempotency_key=f"resume-{delivery['handoff_id']}",
                    reason="Owner replied on the tracked issue",
                )
            else:
                if blocked := recovery.pop("unblock", None):
                    self.op(
                        "tracker.updateTicket",
                        ticket_key=blocked,
                        patch_json={"status": "not-started", "blocker_reason": None},
                    )
                receipt = self.op(
                    "tracker.startDelivery",
                    task_key=task_key,
                    project_dir=str(self.jail.worktree),
                    run_plan_id=plan_id,
                    step_id=delivery["step_id"] if recovery else step["step_id"],
                    claim_workflow_step=step["status"] != "running" and not recovery,
                    **recovery,
                )
            self.state.pop("review_head", None)
            self.cursor.complete(self.lease, self.issue, self.replies)
        finally:
            self.cursor.release(self.lease, self.issue)
        self.tracker.set_label(self.issue, spec.owner_label, False)
        self._record("handoff", **result, handoff_id=receipt.get("handoff_id"))
        self._save()
        return {**result, "outcome": "queued"}

    def _park(self, code: str, *, resumable: bool = True, save: bool = True) -> Json:
        message = trackers.decision_card(code, self.state.get("plan_id"), resumable)
        if save:
            self._save()
        comment = self.tracker.post(self.issue, "Decision Card", message)
        self.cursor.park(self.lease, self.issue, comment, reason=message, resumable=resumable)
        self.tracker.set_label(self.issue, self.plan.target.spec.owner_label, True)
        return {"outcome": "parked", "issue": self.issue.key, "reason": message}

    def _publish(self, commit: str) -> Json:
        plan, branch, key = self.plan, self.jail.branch, self.issue.key
        self.jail.verify_publishable(commit)
        require(
            git(self.jail.worktree, "diff", "--name-only", self.jail.base_sha, commit).strip(),
            "Empty candidate",
        )
        self._command("gate", plan.gate, commit)
        self.jail.verify_publishable(commit)
        self.jail.verify_protected()
        self._save()
        note = f"Tracked delivery and proof passed for `{branch}` at `{commit}`."
        result: Json = {"outcome": "published", "issue": key, "branch": branch, "commit": commit}
        result["note"] = clean(note)
        result["draft_pending"] = bool(plan.draft_commands)
        with self.cursor.row(self.lease, self.issue) as row:
            # Should this run die after the push, the next one can still finish its work.
            row["published"] = result
        self.jail.publish(plan.remote, commit)
        return self._finish_draft(result)

    def _finish_draft(self, done: Json) -> Json:
        if done.get("draft_pending"):
            self.jail.verify_publishable(done["commit"])
            self.jail.verify_protected()
            try:
                url = self._draft(self.plan.draft_commands["create"], done["note"])
            except EXPECTED as exc:
                self._record("draft", error=explain(exc))
                # An uncertain create is never retried automatically.
                return self._park("draft_unconfirmed")
            done.update(url=url, note=done["note"] + "\n" + url, draft_pending=False)
            with self.cursor.row(self.lease, self.issue) as row:
                row["published"] = done
        self._record("published", **done)
        self._save()
        return self._hand_off(done)

    def _hand_off(self, done: Json) -> Json:
        """Show a pushed commit on its issue. Later passes repeat this until it succeeds."""
        result, title = (
            {k: v for k, v in done.items() if k not in {"note", "draft_pending"}},
            "Delivery Note",
        )
        ours = {self.plan.inputs["queue_state"], self.plan.inputs["working_state"]}
        try:
            said = [c.body for c in self.tracker.comments(self.issue) if title in c.body]
            if done["commit"] not in " ".join(said):
                self.tracker.post(self.issue, title, done["note"])
            self.tracker.move(self.issue, self.plan.inputs["review_state"], *ours)
            self.tracker.set_label(self.issue, self.plan.inputs["owner_label"], False)
            with self.cursor.row(self.lease, self.issue) as row:
                row.update(parked=False, running=None, published=None, workflow=None)
        except EXPECTED as exc:
            why = f"{done['branch']} is published, but not on the issue: {explain(exc)}"
            with self.cursor.row(self.lease, self.issue) as row:
                row.update(parked=False, reason=why, published=done)
            result["warning"] = why
        return result

    def _draft(self, create: list[str], note: str) -> str:
        with tempfile.NamedTemporaryFile(suffix=".md") as body:
            Path(body.name).write_text(f"{clean(note)}\n", encoding="utf-8")
            values = dict(base=self.plan.base_branch, branch=self.jail.branch, body_file=body.name)
            values |= dict(title=self.title, repo="/".join(self.plan.forge))
            with self.lease.children(120) as guard:
                control = self.lease.control(guard)
                printed = configured_command(create, self.jail.worktree, control, **values)
        found = re.findall(r"https?://[^\s\"'<>\\]+", printed)
        require(found, f"{create[0]} printed no address")
        return str(clean(found[-1]))
