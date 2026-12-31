"""Canonical repos.yaml binding and SQLite Project contract resolution (Phase 1).

Reuses StackOS's existing `plugins/engineering/scripts/bounded_slice.py` repository
loader (`_RepoLoader`, `load_repos`, `resolve_repo`) and resolves SQLite `Project`,
`WorkspaceBinding`, and `TaskTracker` state without introducing any duplicate config.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from types import ModuleType
from typing import Any

from sqlmodel import Session, SQLModel, create_engine, select

import stackos
from stackos.config import Settings, get_settings
from stackos.db.connection import make_engine
from stackos.db.models import Project, TaskTracker, WorkflowTemplateExtension, WorkspaceBinding
from stackos.operations.tracker.schemas import TaskDeliveryDefaults
from stackos.repositories.base import RepositoryError
from stackos.repositories.tracker import TrackerRepository

_PIN_PATTERNS = (
    re.compile(
        r"(?im)(?:Source\s+preset|Preset|StackOS\s+source)\s*:?\s+"
        r"(stackos\.[a-z0-9_.-]+)\s+v?([0-9]+\.[0-9]+\.[0-9]+)"
        r"(?:,\s*SHA-256\s+`?([0-9a-f]{64})`?)?"
    ),
    re.compile(
        r"`(stackos\.[a-z0-9_.-]+)`\s+v?([0-9]+\.[0-9]+\.[0-9]+)"
        r"(?:,\s*SHA-256\s+`?([0-9a-f]{64})`?)?"
    ),
)


def _load_bounded_slice_module() -> ModuleType:
    """Import the single canonical bounded_slice helper from clone or wheel assets."""
    clone_path = (
        Path(stackos.__file__).resolve().parent.parent
        / "plugins"
        / "engineering"
        / "scripts"
        / "bounded_slice.py"
    )
    target_path: Path | None = clone_path if clone_path.is_file() else None
    if target_path is None:
        asset = (
            resources.files("stackos")
            .joinpath("_assets")
            .joinpath("plugins")
            .joinpath("engineering")
            .joinpath("scripts")
            .joinpath("bounded_slice.py")
        )
        candidate = Path(str(asset))
        if candidate.is_file():
            target_path = candidate
    if target_path is None:
        raise RuntimeError("Canonical bounded_slice.py loader was not found in StackOS install")
    spec = importlib.util.spec_from_file_location("stackos._canonical_bounded_slice", target_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load canonical bounded_slice module from {target_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass(frozen=True)
class RepoPresetPin:
    preset_id: str
    version: str
    source_path: str
    sha256: str | None = None
    git_ref: str | None = None


@dataclass(frozen=True)
class RepoYamlEntry:
    name: str
    repo_path: Path
    config_path: Path
    base_branch: str | None = None
    gate_command: tuple[str, ...] | None = None
    allowed_write_globs: tuple[str, ...] | None = None
    max_files: int | None = None
    configured_project_id: int | None = None


@dataclass(frozen=True)
class RepoContract:
    name: str
    repo_path: Path
    config_path: Path
    project_id: int | None
    project_slug: str | None
    project_name: str | None
    workspace_binding_id: int | None
    git_remote_url: str | None
    base_branch: str
    max_files: int
    gate_command: tuple[str, ...] | None
    allowed_write_globs: tuple[str, ...] | None
    source_revision: str | None = None
    gate_is_derived: bool = False
    base_ref_preset_pins: dict[str, RepoPresetPin] = field(default_factory=dict)
    delivery_config: dict[str, Any] = field(default_factory=dict)

    @property
    def declared_role_paths(self) -> tuple[str, ...]:
        """Role files named by the project's delivery agents or by a repo preset pin."""
        declared = {pin.source_path for pin in self.base_ref_preset_pins.values()}
        declared.update(_configured_source_paths(self.delivery_config))
        return tuple(sorted(declared))


def _configured_source_paths(delivery_config: Mapping[str, Any]) -> tuple[str, ...]:
    """Return all `source_ref.source_path` entries across top-level and mapped delivery roles."""
    paths: set[str] = set()
    candidates: list[Any] = [
        delivery_config.get("delivery_agent"),
        delivery_config.get("review_agent"),
    ]
    agents = delivery_config.get("agents")
    if isinstance(agents, Mapping):
        candidates.extend(agents.values())
    for agent in candidates:
        source_ref = agent.get("source_ref") if isinstance(agent, Mapping) else None
        path = source_ref.get("source_path") if isinstance(source_ref, Mapping) else None
        if isinstance(path, str) and path.strip():
            paths.add(path.strip())
    return tuple(sorted(paths))


def resolve_repos_config_path(*, cwd: Path | None = None, home: Path | None = None) -> Path:
    """Resolve the single trusted repos.yaml path directly via bounded_slice."""
    bs = _load_bounded_slice_module()
    resolved: Path = bs.resolve_repos_config_path(cwd=cwd, home=home)
    return resolved


def load_repo_entries(
    *, cwd: Path | None = None, home: Path | None = None
) -> tuple[Path, dict[str, RepoYamlEntry]]:
    """Load canonical repos.yaml directly via bounded_slice.load_repo_specs."""
    bs = _load_bounded_slice_module()
    config_path, specs = bs.load_repo_specs(cwd=cwd, home=home)
    entries: dict[str, RepoYamlEntry] = {}
    for name, spec in specs.items():
        raw_candidate = Path(spec["path"])
        try:
            resolved_path = raw_candidate.resolve()
        except PermissionError:
            resolved_path = Path(os.path.abspath(raw_candidate))
        entries[name] = RepoYamlEntry(
            name=name,
            repo_path=resolved_path,
            config_path=config_path,
            base_branch=spec["base_branch"],
            gate_command=spec["gate_command"],
            allowed_write_globs=spec["allowed_write_globs"],
            max_files=spec["max_files"],
            configured_project_id=spec["project_id"],
        )
    return config_path, entries


def extract_preset_pins_from_text(
    text: str, *, source_path: str, git_ref: str | None = None
) -> dict[str, RepoPresetPin]:
    pins: dict[str, RepoPresetPin] = {}
    for pattern in _PIN_PATTERNS:
        for match in pattern.finditer(text):
            preset_id, version, digest = match.group(1), match.group(2), match.group(3)
            existing = pins.get(preset_id)
            if existing is None or (existing.sha256 is None and digest is not None):
                pins[preset_id] = RepoPresetPin(
                    preset_id=preset_id,
                    version=version,
                    source_path=source_path,
                    sha256=digest or None,
                    git_ref=git_ref,
                )
    return pins


def _merge_pin(pins: dict[str, RepoPresetPin], candidate: RepoPresetPin) -> None:
    existing = pins.get(candidate.preset_id)
    if existing is None:
        pins[candidate.preset_id] = candidate
        return
    cur_parts = tuple(int(p) for p in existing.version.split("."))
    new_parts = tuple(int(p) for p in candidate.version.split("."))
    if new_parts > cur_parts:
        pins[candidate.preset_id] = candidate


def resolve_source_revision(repo_path: Path, base_branch: str) -> str | None:
    """Resolve the commit that a new delivery worktree starts from."""
    if not (repo_path / ".git").exists():
        return None
    bs = _load_bounded_slice_module()
    for ref in (f"refs/remotes/origin/{base_branch}", f"refs/heads/{base_branch}"):
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=repo_path,
            env=bs.command_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0:
            return str(proc.stdout.strip())
    return None


def _show_at_revision(repo_path: Path, revision: str, rel: str) -> str | None:
    bs = _load_bounded_slice_module()
    shown = subprocess.run(
        ["git", "show", f"{revision}:{rel}"],
        cwd=repo_path,
        env=bs.command_env(),
        capture_output=True,
        text=True,
        errors="replace",
        timeout=10,
        check=False,
    )
    return shown.stdout if shown.returncode == 0 else None


def inspect_repo_preset_pins(
    repo_path: Path,
    *,
    git_ref: str,
    extra_paths: Iterable[str] = (),
) -> dict[str, RepoPresetPin]:
    """Read preset pins from `.codex/agents/*.toml`, declared role files, and `STACKOS.md`."""
    pins: dict[str, RepoPresetPin] = {}
    bs = _load_bounded_slice_module()
    tree_targets = [".codex/agents", "docs/system/STACKOS.md"]
    for extra in extra_paths:
        cleaned = extra.strip().lstrip("/")
        if cleaned and cleaned not in tree_targets:
            tree_targets.append(cleaned)
    try:
        listed = subprocess.run(
            [
                "git",
                "ls-tree",
                "-r",
                "--name-only",
                git_ref,
                "--",
                *tree_targets,
            ],
            cwd=repo_path,
            env=bs.command_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError:
        return pins
    if listed.returncode != 0:
        return pins
    extra_set = {p.strip().lstrip("/") for p in extra_paths if p.strip()}
    candidates = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    for rel in sorted(candidates):
        is_role_file = rel.endswith(".toml") or rel in extra_set
        if not (is_role_file or rel == "docs/system/STACKOS.md"):
            continue
        text = _show_at_revision(repo_path, git_ref, rel)
        if text is not None:
            found = extract_preset_pins_from_text(text, source_path=rel, git_ref=git_ref)
            if is_role_file and rel != "docs/system/STACKOS.md":
                for pin in found.values():
                    _merge_pin(pins, pin)
            else:
                for k, pin in found.items():
                    pins.setdefault(k, pin)
    return pins


def _detect_default_branch(repo_path: Path) -> str:
    bs = _load_bounded_slice_module()
    if not (repo_path / ".git").exists():
        return "main"
    try:
        proc = subprocess.run(
            ["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
            cwd=repo_path,
            env=bs.command_env(),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip().startswith("origin/"):
            branch = proc.stdout.strip().removeprefix("origin/").strip()
            if branch:
                return branch
    except OSError:
        pass
    return "main"


def _derive_default_gate_command(repo_path: Path, revision: str | None) -> tuple[str, ...] | None:
    """Derive a proof command from repo metadata at the delivery's source revision."""
    if revision is None:
        return None
    pkg_json = _show_at_revision(repo_path, revision, "package.json")
    if pkg_json is not None:
        try:
            pkg = json.loads(pkg_json)
            scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
            if isinstance(scripts, dict):
                for candidate in ("verify", "check", "test:ci", "test"):
                    if isinstance(scripts.get(candidate), str):
                        if _show_at_revision(repo_path, revision, "pnpm-lock.yaml") is not None:
                            return ("pnpm", "run", candidate)
                        return ("npm", "run", candidate)
        except ValueError:
            pass
    if any(
        _show_at_revision(repo_path, revision, marker) is not None
        for marker in ("pyproject.toml", "pytest.ini", "setup.cfg", "setup.py")
    ):
        if (repo_path / ".venv" / "bin" / "pytest").is_file():
            return (str(repo_path / ".venv" / "bin" / "pytest"), "-q")
        return ("pytest", "-q")
    return None


def _canonical_binding_root(raw_root: str | None) -> str | None:
    if not raw_root or not raw_root.strip():
        return None
    expanded = Path(raw_root.strip()).expanduser()
    try:
        return str(expanded.resolve())
    except PermissionError:
        return os.path.abspath(expanded)
    except OSError:
        return None


def _verified_project_binding_for_path(
    session: Session, project: Project, normalized_target: str
) -> WorkspaceBinding | None:
    """Return an active project's WorkspaceBinding only if its canonical root matches target."""
    if not project.is_active or project.id is None:
        return None
    project_bindings = session.exec(
        select(WorkspaceBinding).where(WorkspaceBinding.project_id == project.id)
    ).all()
    if project.primary_workspace_binding_id is not None:
        primary = session.get(WorkspaceBinding, project.primary_workspace_binding_id)
        if (
            primary is not None
            and primary.project_id == project.id
            and _canonical_binding_root(primary.last_known_root) == normalized_target
        ):
            return primary
    for row in project_bindings:
        if _canonical_binding_root(row.last_known_root) == normalized_target:
            return row
    return None


def _resolve_project_binding(
    session: Session, entry: RepoYamlEntry
) -> tuple[Project | None, WorkspaceBinding | None, dict[str, Any], str | None, int | None]:
    """Match a repos.yaml entry to an active Project with a verified canonical WorkspaceBinding."""
    normalized_target = _canonical_binding_root(str(entry.repo_path)) or str(entry.repo_path)
    project: Project | None = None
    binding: WorkspaceBinding | None = None
    entry_key = entry.name.strip().casefold()

    if entry.configured_project_id is not None:
        candidate = session.get(Project, entry.configured_project_id)
        if candidate is None or not candidate.is_active:
            raise ValueError(
                f"Configured projectId={entry.configured_project_id} for {entry.name!r} "
                "does not exist or is inactive"
            )
        verified = _verified_project_binding_for_path(session, candidate, normalized_target)
        if verified is None:
            raise ValueError(
                f"Configured projectId={entry.configured_project_id} ({candidate.slug}) "
                f"workspace binding does not match canonical repository path {normalized_target}"
            )
        project = candidate
        binding = verified
    else:
        bindings = session.exec(select(WorkspaceBinding)).all()
        primary_matches: list[tuple[Project, WorkspaceBinding]] = []
        secondary_matches: list[tuple[Project, WorkspaceBinding]] = []
        seen_primary_ids: set[int] = set()
        seen_secondary_ids: set[int] = set()

        for row in bindings:
            if _canonical_binding_root(row.last_known_root) != normalized_target:
                continue
            owner = session.get(Project, row.project_id)
            if owner is None or not owner.is_active or owner.id is None:
                continue
            if owner.primary_workspace_binding_id == row.id:
                if owner.id not in seen_primary_ids:
                    seen_primary_ids.add(owner.id)
                    primary_matches.append((owner, row))
            elif owner.id not in seen_secondary_ids:
                seen_secondary_ids.add(owner.id)
                secondary_matches.append((owner, row))

        def _disambiguate(
            candidates: list[tuple[Project, WorkspaceBinding]],
        ) -> tuple[Project, WorkspaceBinding]:
            if len(candidates) == 1:
                return candidates[0]
            named = [
                pair
                for pair in candidates
                if pair[0].name.strip().casefold() == entry_key
                or pair[0].slug.strip().casefold() == entry_key
            ]
            if len(named) == 1:
                return named[0]
            slugs = ", ".join(sorted(f"{p.slug}(id={p.id})" for p, _ in candidates))
            raise ValueError(
                f"Ambiguous active StackOS projects bound to {normalized_target} "
                f"for {entry.name!r}: {slugs}"
            )

        if primary_matches:
            project, binding = _disambiguate(primary_matches)
        elif secondary_matches:
            project, binding = _disambiguate(secondary_matches)
        else:
            # Check if an active project matches by name/slug; never bind across mismatched paths.
            name_matches = [
                p
                for p in session.exec(select(Project)).all()
                if p.is_active
                and (
                    p.name.strip().casefold() == entry_key or p.slug.strip().casefold() == entry_key
                )
            ]
            for named_proj in name_matches:
                if named_proj.id is None:
                    continue
                existing_bindings = session.exec(
                    select(WorkspaceBinding).where(WorkspaceBinding.project_id == named_proj.id)
                ).all()
                roots = [
                    _canonical_binding_root(b.last_known_root)
                    for b in existing_bindings
                    if _canonical_binding_root(b.last_known_root) is not None
                ]
                if roots:
                    raise ValueError(
                        f"Active StackOS project {named_proj.slug!r} (id={named_proj.id}) "
                        f"matches {entry.name!r} by name, but its workspace binding "
                        f"({roots[0]}) does not match {normalized_target}"
                    )

    delivery_cfg: dict[str, Any] = {}
    ext_base_branch: str | None = None
    ext_max_files: int | None = None
    if project is not None and project.id is not None:
        tracker = session.exec(
            select(TaskTracker).where(
                TaskTracker.project_id == project.id,
                TaskTracker.key == "default",
            )
        ).first()
        if tracker is not None and isinstance(tracker.config_json, dict):
            raw_delivery = tracker.config_json.get("delivery")
            if isinstance(raw_delivery, dict):
                delivery_cfg = dict(raw_delivery)
        ext = session.exec(
            select(WorkflowTemplateExtension).where(
                WorkflowTemplateExtension.project_id == project.id,
                WorkflowTemplateExtension.workflow_key == "engineering.bounded-slice",
                WorkflowTemplateExtension.enabled == True,  # noqa: E712
            )
        ).first()
        if ext is not None and isinstance(ext.input_defaults_json, dict):
            raw_b = ext.input_defaults_json.get("base_branch")
            if isinstance(raw_b, str) and raw_b.strip():
                ext_base_branch = raw_b.strip()
            raw_m = ext.input_defaults_json.get("max_files")
            if type(raw_m) is int and raw_m >= 1:
                ext_max_files = raw_m

    return project, binding, delivery_cfg, ext_base_branch, ext_max_files


def _matches_project_selector(
    *,
    entry_name: str,
    project_id: int | None,
    project_slug: str | None,
    project_name: str | None,
    project_selector: str | None,
) -> bool:
    if project_selector is None or not project_selector.strip():
        return True
    raw = project_selector.strip()
    needle = raw.casefold()
    pid = int(raw) if raw.isdigit() else None
    return bool(
        (pid is not None and project_id == pid)
        or entry_name.casefold() == needle
        or (project_slug and project_slug.casefold() == needle)
        or (project_name and project_name.casefold() == needle)
    )


def load_repo_contracts(
    *,
    project_selector: str | None = None,
    session: Session | None = None,
    settings: Settings | None = None,
    cwd: Path | None = None,
    home: Path | None = None,
) -> tuple[Path, dict[str, RepoContract]]:
    """Load canonical repos.yaml and bind entries to StackOS SQLite Project state."""
    config_path, entries = load_repo_entries(cwd=cwd, home=home)
    resolved_settings = settings if settings is not None else get_settings()

    def _build(active_session: Session | None) -> dict[str, RepoContract]:
        contracts: dict[str, RepoContract] = {}
        unselected_error: ValueError | None = None
        for name, entry in entries.items():
            project: Project | None = None
            binding: WorkspaceBinding | None = None
            delivery_cfg: dict[str, Any] = {}
            ext_branch: str | None = None
            ext_max: int | None = None
            if active_session is not None:
                try:
                    project, binding, delivery_cfg, ext_branch, ext_max = _resolve_project_binding(
                        active_session, entry
                    )
                except ValueError as exc:
                    # A broken binding elsewhere must not block an explicitly selected project.
                    if _matches_project_selector(
                        entry_name=name,
                        project_id=entry.configured_project_id,
                        project_slug=None,
                        project_name=None,
                        project_selector=project_selector,
                    ):
                        raise
                    unselected_error = unselected_error or exc
                    continue
            eff_pid = project.id if project is not None else entry.configured_project_id
            eff_slug = project.slug if project is not None else None
            eff_pname = project.name if project is not None else None
            # Filter before probing `.git` on unselected repos under scoped Seatbelt sandboxes.
            if not _matches_project_selector(
                entry_name=name,
                project_id=eff_pid,
                project_slug=eff_slug,
                project_name=eff_pname,
                project_selector=project_selector,
            ):
                continue
            base_branch = entry.base_branch or ext_branch or _detect_default_branch(entry.repo_path)
            max_files = entry.max_files or ext_max or 5
            revision = resolve_source_revision(entry.repo_path, base_branch)
            contracts[name] = RepoContract(
                name=name,
                repo_path=entry.repo_path,
                config_path=config_path,
                project_id=eff_pid,
                project_slug=eff_slug,
                project_name=eff_pname,
                workspace_binding_id=binding.id if binding is not None else None,
                git_remote_url=binding.git_remote_url if binding is not None else None,
                base_branch=base_branch,
                max_files=max_files,
                gate_command=(
                    entry.gate_command or _derive_default_gate_command(entry.repo_path, revision)
                ),
                allowed_write_globs=entry.allowed_write_globs,
                source_revision=revision,
                gate_is_derived=entry.gate_command is None,
                base_ref_preset_pins=(
                    inspect_repo_preset_pins(
                        entry.repo_path,
                        git_ref=revision,
                        extra_paths=_configured_source_paths(delivery_cfg),
                    )
                    if revision
                    else {}
                ),
                delivery_config=delivery_cfg,
            )
        if project_selector is not None and project_selector.strip() and not contracts:
            if unselected_error is not None:
                raise unselected_error
            raw_sel = project_selector.strip()
            raise ValueError(f"No repository in canonical repos.yaml matched project {raw_sel!r}")
        return contracts

    if session is not None:
        return config_path, _build(session)
    if resolved_settings.db_path.is_file():
        engine = make_engine(resolved_settings.db_path)
        try:
            with Session(engine) as db:
                return config_path, _build(db)
        finally:
            engine.dispose()
    return config_path, _build(None)


def reviewer_role_keys(
    delivery_config: Mapping[str, Any], reviewer_mode: str = "single"
) -> tuple[str, ...]:
    """Resolve the ordered reviewer role keys from StackOS `TaskDeliveryDefaults`."""
    if reviewer_mode == "single":
        return ("review_agent",)
    if reviewer_mode != "triad":
        raise ValueError(f"Unsupported reviewer_mode: {reviewer_mode!r}")
    agents = delivery_config.get("agents")
    extra_roles = [
        str(role)
        for role in (agents.keys() if isinstance(agents, Mapping) else ())
        if str(role) not in {"delivery_agent", "main_agent", "review_agent"}
    ]
    roster = ("review_agent", *extra_roles)
    if len(roster) != 3:
        raise ValueError(
            "Triad review requires 3 configured reviewer roles in project delivery settings "
            f"(review_agent plus 2 additional reviewer roles in agents), found {len(roster)}."
        )
    return roster


def resolve_contract_role_bindings(
    contract: RepoContract,
    *,
    settings: Settings | None = None,
    worktree: Path | None = None,
    reviewer_mode: str = "single",
    include_delivery: bool = True,
    include_review: bool = True,
    host_key_override: str | None = None,
    delivery_agent_override: dict[str, Any] | None = None,
    review_agent_override: dict[str, Any] | None = None,
    agents_override: Mapping[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Resolve headless roles strictly through `task_delivery.resolve_delivery_settings`."""
    from pydantic import ValidationError as PydanticValidationError

    from stackos.task_delivery import resolve_delivery_settings

    if not include_delivery and not include_review:
        return {}

    effective_delivery: dict[str, Any]
    project_id = contract.project_id if (contract.project_id and contract.project_id > 0) else 1
    if settings is not None:
        if contract.project_id is None or not settings.db_path.is_file():
            raise ValueError(
                f"Repository {contract.name!r} is not linked to a StackOS project, "
                "so delivery_agent and review_agent bindings are not configured."
            )
        normalized_repo = _canonical_binding_root(str(contract.repo_path)) or str(
            contract.repo_path
        )
        db_engine = make_engine(settings.db_path)
        try:
            with Session(db_engine) as db_session:
                project = db_session.get(Project, contract.project_id)
                if project is None or not project.is_active:
                    raise ValueError(
                        f"Project {contract.project_id} for {contract.name!r} "
                        "is missing or inactive."
                    )
                if _verified_project_binding_for_path(db_session, project, normalized_repo) is None:
                    raise ValueError(
                        f"Project {contract.project_id} workspace binding does not match "
                        f"{normalized_repo}."
                    )
                effective_delivery = TrackerRepository(db_session).delivery_defaults(
                    project_id=contract.project_id
                )
        finally:
            db_engine.dispose()
        project_id = contract.project_id
    else:
        effective_delivery = deepcopy(dict(contract.delivery_config))

    if not isinstance(effective_delivery, dict) or not effective_delivery:
        raise ValueError(
            f"Project {project_id} ({contract.name}) has no configured delivery_agent / "
            "review_agent bindings in TaskTracker delivery settings."
        )
    try:
        TaskDeliveryDefaults.model_validate(effective_delivery)
    except PydanticValidationError as exc:
        raise ValueError(
            f"Project {project_id} ({contract.name}) has invalid TaskDeliveryDefaults: {exc}"
        ) from None

    roster_basis = deepcopy(effective_delivery)
    if agents_override is not None:
        merged_agents = dict(roster_basis.get("agents") or {})
        merged_agents.update(agents_override)
        roster_basis["agents"] = merged_agents

    ordered_roles: list[str] = []
    if include_delivery:
        ordered_roles.append("delivery_agent")
    if include_review:
        ordered_roles.extend(reviewer_role_keys(roster_basis, reviewer_mode))

    # Reject half-configured projects where one required role is completely absent
    # instead of allowing implicit host defaults to mask an unconfigured role.
    mapped_agents = effective_delivery.get("agents")
    mapped_dict = mapped_agents if isinstance(mapped_agents, Mapping) else {}
    explicit_overrides: dict[str, Any] = dict(agents_override or {})
    if delivery_agent_override is not None:
        explicit_overrides["delivery_agent"] = delivery_agent_override
    if review_agent_override is not None:
        explicit_overrides["review_agent"] = review_agent_override
    for role in ordered_roles:
        has_mapped = isinstance(mapped_dict.get(role), Mapping) and bool(mapped_dict.get(role))
        has_legacy = (
            role in {"delivery_agent", "review_agent"}
            and isinstance(effective_delivery.get(role), Mapping)
            and bool(effective_delivery.get(role))
        )
        has_override = isinstance(explicit_overrides.get(role), Mapping) and bool(
            explicit_overrides.get(role)
        )
        if not (has_mapped or has_legacy or has_override):
            raise ValueError(
                f"Project {project_id} ({contract.name}) has no configured {role!r} role binding "
                "in TaskTracker delivery settings."
            )

    target_dir = (worktree if worktree is not None else contract.repo_path).resolve()
    mem_engine = create_engine("sqlite://")
    try:
        SQLModel.metadata.create_all(
            mem_engine,
            tables=[
                Project.__table__,  # type: ignore[attr-defined]
                WorkspaceBinding.__table__,  # type: ignore[attr-defined]
                TaskTracker.__table__,  # type: ignore[attr-defined]
            ],
        )
        with Session(mem_engine) as mem_session:
            mem_session.add(
                Project(
                    id=project_id,
                    slug=(contract.project_slug or contract.name).lower(),
                    name=contract.project_name or contract.name,
                    domain=f"{(contract.project_slug or contract.name).lower()}.local",
                    locale="en-US",
                    is_active=True,
                    primary_workspace_binding_id=1,
                )
            )
            mem_session.add(
                WorkspaceBinding(
                    id=1,
                    project_id=project_id,
                    repo_fingerprint=f"headless:{project_id}",
                    normalized_repo_name=contract.name,
                    last_known_root=str(target_dir),
                )
            )
            mem_session.add(
                TaskTracker(
                    project_id=project_id,
                    key="default",
                    name="Tracker",
                    config_json={"delivery": effective_delivery},
                )
            )
            mem_session.commit()
            try:
                resolved = resolve_delivery_settings(
                    mem_session,
                    project_id=project_id,
                    project_dir=str(target_dir),
                    host_key=host_key_override,
                    delivery_agent=delivery_agent_override,
                    review_agent=review_agent_override,
                    agents=agents_override,
                    role_keys=set(ordered_roles),
                    _verify_native_routes=False,
                )
            except RepositoryError as exc:
                raise ValueError(
                    f"Project {project_id} ({contract.name}) role configuration error: {exc}"
                ) from None
    finally:
        mem_engine.dispose()

    resolved_agents = resolved["agents"]
    return {role: dict(resolved_agents[role]) for role in ordered_roles}


def select_repo_contract_for_issue(
    contracts: dict[str, RepoContract], issue: dict[str, Any]
) -> RepoContract:
    """Route an issue to its RepoContract via bounded_slice.resolve_repo."""
    bs = _load_bounded_slice_module()
    repos_map = {name: contract.repo_path for name, contract in contracts.items()}
    resolved_path = bs.resolve_repo(repos_map, issue)
    for contract in contracts.values():
        if contract.repo_path.resolve() == resolved_path.resolve():
            return contract
    raise ValueError(f"Resolved repository {resolved_path} is not in loaded contracts")


def filter_contracts_by_project(
    contracts: dict[str, RepoContract], project_selector: str | None
) -> dict[str, RepoContract]:
    if project_selector is None or not project_selector.strip():
        return contracts
    raw = project_selector.strip()
    needle = raw.casefold()
    pid = int(raw) if raw.isdigit() else None
    filtered = {
        name: contract
        for name, contract in contracts.items()
        if (pid is not None and contract.project_id == pid)
        or name.casefold() == needle
        or (contract.project_slug and contract.project_slug.casefold() == needle)
        or (contract.project_name and contract.project_name.casefold() == needle)
    }
    if not filtered:
        raise ValueError(f"No repository in canonical repos.yaml matched project {raw!r}")
    return filtered
