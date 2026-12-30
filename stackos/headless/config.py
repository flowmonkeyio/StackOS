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
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml
from sqlmodel import Session, select

import stackos
from stackos.config import Settings, get_settings
from stackos.db.connection import make_engine
from stackos.db.models import Project, TaskTracker, WorkflowTemplateExtension, WorkspaceBinding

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

_OPTIONAL_REPO_KEYS = frozenset(
    {
        "path",
        "baseBranch",
        "base_branch",
        "gateCommand",
        "gate_command",
        "allowedWriteGlobs",
        "allowed_write_globs",
        "maxFiles",
        "max_files",
        "projectId",
        "project_id",
    }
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
    preset_pins: dict[str, RepoPresetPin] = field(default_factory=dict)
    base_ref_preset_pins: dict[str, RepoPresetPin] = field(default_factory=dict)
    delivery_config: dict[str, Any] = field(default_factory=dict)


def resolve_repos_config_path(*, cwd: Path | None = None, home: Path | None = None) -> Path:
    """Resolve the single trusted repos.yaml path using bounded_slice precedence."""
    bs = _load_bounded_slice_module()
    override = os.getenv("STACKOS_REPOS_FILE")
    resolved_home = home if home is not None else Path.home()
    resolved_cwd = cwd if cwd is not None else Path.cwd()
    config = resolved_home / ".config/stackos/repos.yaml"
    if override is not None:
        config = Path(override).expanduser()
        if config.is_symlink() or not config.is_file():
            raise ValueError("Missing local configuration")
        return config
    if config.exists():
        if config.is_symlink() or not config.is_file():
            raise ValueError("Missing local configuration")
        return config
    config = resolved_cwd / "repos.yaml"
    if config.is_symlink() or not config.is_file():
        raise ValueError("Missing local configuration")
    if any((parent / ".git").exists() for parent in config.parents):
        tracked = subprocess.run(
            ["git", "ls-files", "--", "repos.yaml"],
            cwd=resolved_cwd,
            env=bs.command_env(),
            capture_output=True,
            check=True,
            timeout=10,
        )
        if tracked.stdout:
            raise ValueError("Tracked repository configuration")
    return config


def _normalize_command(raw: Any) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if isinstance(raw, str) and raw.strip():
        import shlex

        parts = tuple(shlex.split(raw.strip()))
        return parts or None
    if isinstance(raw, list) and raw and all(isinstance(x, str) and x.strip() for x in raw):
        return tuple(x.strip() for x in raw)
    raise ValueError("gateCommand must be a non-empty string or string list")


def _normalize_globs(raw: Any) -> tuple[str, ...] | None:
    if raw is None:
        return None
    if isinstance(raw, list) and all(isinstance(x, str) and x.strip() for x in raw):
        return tuple(x.strip() for x in raw)
    raise ValueError("allowedWriteGlobs must be a list of glob strings")


def load_repo_entries(
    *, cwd: Path | None = None, home: Path | None = None
) -> tuple[Path, dict[str, RepoYamlEntry]]:
    """Load canonical repos.yaml via bounded_slice._RepoLoader + load_repos validation."""
    bs = _load_bounded_slice_module()
    config_path = resolve_repos_config_path(cwd=cwd, home=home)
    settings = yaml.load(config_path.read_text(encoding="utf-8"), Loader=bs._RepoLoader)
    if not isinstance(settings, dict):
        raise ValueError("Expected a repository mapping")
    repos = settings.get("repos", settings)
    if not isinstance(repos, dict) or not repos:
        raise ValueError("Expected a nonempty repository mapping")

    entries: dict[str, RepoYamlEntry] = {}
    for name, value in repos.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Expected repository names and paths")
        base_branch: str | None = None
        gate_command: tuple[str, ...] | None = None
        allowed_globs: tuple[str, ...] | None = None
        max_files: int | None = None
        project_id: int | None = None
        if isinstance(value, str) and value.strip():
            raw_path = value
        elif isinstance(value, dict):
            unknown = set(value) - _OPTIONAL_REPO_KEYS
            if unknown:
                raise ValueError(f"Unsupported repository configuration keys: {sorted(unknown)}")
            candidate_path = value.get("path")
            if not isinstance(candidate_path, str) or not candidate_path.strip():
                raise ValueError("Expected repository names and paths")
            raw_path = candidate_path
            raw_branch = value.get("baseBranch", value.get("base_branch"))
            if raw_branch is not None:
                if not isinstance(raw_branch, str) or not raw_branch.strip():
                    raise ValueError("baseBranch must be a non-empty string")
                base_branch = raw_branch.strip()
            gate_command = _normalize_command(value.get("gateCommand", value.get("gate_command")))
            allowed_globs = _normalize_globs(
                value.get("allowedWriteGlobs", value.get("allowed_write_globs"))
            )
            raw_max = value.get("maxFiles", value.get("max_files"))
            if raw_max is not None:
                if type(raw_max) is not int or raw_max < 1:
                    raise ValueError("maxFiles must be a positive integer")
                max_files = raw_max
            raw_pid = value.get("projectId", value.get("project_id"))
            if raw_pid is not None:
                if type(raw_pid) is not int or raw_pid < 1:
                    raise ValueError("projectId must be a positive integer")
                project_id = raw_pid
        else:
            raise ValueError("Expected repository names and paths")

        candidate_repo_path = config_path.parent / Path(raw_path).expanduser()
        if candidate_repo_path.is_symlink():
            raise ValueError(f"Repository path for {name!r} must not be a symlink")
        resolved_path = candidate_repo_path.resolve()
        entries[name] = RepoYamlEntry(
            name=name,
            repo_path=resolved_path,
            config_path=config_path,
            base_branch=base_branch,
            gate_command=gate_command,
            allowed_write_globs=allowed_globs,
            max_files=max_files,
            configured_project_id=project_id,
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


def inspect_repo_preset_pins(
    repo_path: Path, *, git_ref: str | None = None
) -> dict[str, RepoPresetPin]:
    """Read pinned preset versions from `.codex/agents/*.toml` and `docs/system/STACKOS.md`."""
    pins: dict[str, RepoPresetPin] = {}
    if git_ref is None:
        agents_dir = repo_path / ".codex" / "agents"
        if agents_dir.is_dir():
            for toml_file in sorted(agents_dir.glob("*.toml")):
                if toml_file.is_file() and not toml_file.is_symlink():
                    rel = toml_file.relative_to(repo_path).as_posix()
                    text = toml_file.read_text(encoding="utf-8", errors="replace")
                    for pin in extract_preset_pins_from_text(text, source_path=rel).values():
                        _merge_pin(pins, pin)
        stackos_doc = repo_path / "docs" / "system" / "STACKOS.md"
        if stackos_doc.is_file() and not stackos_doc.is_symlink():
            text = stackos_doc.read_text(encoding="utf-8", errors="replace")
            for k, pin in extract_preset_pins_from_text(
                text, source_path="docs/system/STACKOS.md"
            ).items():
                pins.setdefault(k, pin)
        return pins

    # Inspect files directly from git_ref (e.g. origin/main) without mutating working tree.
    bs = _load_bounded_slice_module()
    try:
        listed = subprocess.run(
            [
                "git",
                "ls-tree",
                "-r",
                "--name-only",
                git_ref,
                "--",
                ".codex/agents",
                "docs/system/STACKOS.md",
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
    candidates = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
    for rel in sorted(candidates):
        if not (rel.endswith(".toml") or rel == "docs/system/STACKOS.md"):
            continue
        shown = subprocess.run(
            ["git", "show", f"{git_ref}:{rel}"],
            cwd=repo_path,
            env=bs.command_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if shown.returncode == 0:
            found = extract_preset_pins_from_text(shown.stdout, source_path=rel, git_ref=git_ref)
            if rel.endswith(".toml"):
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


def _derive_default_gate_command(repo_path: Path) -> tuple[str, ...] | None:
    """Derive deterministic proof command from repo metadata when not overridden in repos.yaml."""
    pkg_json = repo_path / "package.json"
    if pkg_json.is_file():
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
            scripts = pkg.get("scripts") if isinstance(pkg, dict) else None
            if isinstance(scripts, dict):
                for candidate in ("verify", "check", "test:ci", "test"):
                    if isinstance(scripts.get(candidate), str):
                        if (repo_path / "pnpm-lock.yaml").is_file():
                            return ("pnpm", "run", candidate)
                        return ("npm", "run", candidate)
        except (OSError, ValueError):
            pass
    pyproject = repo_path / "pyproject.toml"
    if pyproject.is_file():
        if (repo_path / ".venv" / "bin" / "pytest").is_file():
            return (str(repo_path / ".venv" / "bin" / "pytest"), "-q")
        return ("pytest", "-q")
    return None


def _resolve_project_binding(
    session: Session, entry: RepoYamlEntry
) -> tuple[Project | None, WorkspaceBinding | None, dict[str, Any], str | None, int | None]:
    """Match a repos.yaml entry to StackOS SQLite Project + WorkspaceBinding + workflow defaults."""
    normalized_target = str(entry.repo_path.resolve())
    project: Project | None = None
    binding: WorkspaceBinding | None = None

    if entry.configured_project_id is not None:
        project = session.get(Project, entry.configured_project_id)
        if project is not None and project.primary_workspace_binding_id is not None:
            binding = session.get(WorkspaceBinding, project.primary_workspace_binding_id)

    if project is None:
        bindings = session.exec(select(WorkspaceBinding)).all()
        matching_bindings: list[WorkspaceBinding] = []
        for row in bindings:
            if not row.last_known_root:
                continue
            try:
                candidate_root = str(Path(row.last_known_root).expanduser().resolve())
            except OSError:
                candidate_root = row.last_known_root
            if candidate_root == normalized_target:
                matching_bindings.append(row)

        # Prefer primary_workspace_binding_id match first.
        for candidate_binding in matching_bindings:
            owner = session.get(Project, candidate_binding.project_id)
            if (
                owner is not None
                and owner.is_active
                and owner.primary_workspace_binding_id == candidate_binding.id
            ):
                project = owner
                binding = candidate_binding
                break
        if project is None and matching_bindings:
            for candidate_binding in matching_bindings:
                owner = session.get(Project, candidate_binding.project_id)
                if owner is not None and owner.is_active:
                    project = owner
                    binding = candidate_binding
                    break

    if project is None:
        key = entry.name.strip().casefold()
        for candidate_project in session.exec(select(Project)).all():
            if not candidate_project.is_active:
                continue
            if (
                candidate_project.name.strip().casefold() == key
                or candidate_project.slug.strip().casefold() == key
            ):
                project = candidate_project
                if candidate_project.primary_workspace_binding_id is not None:
                    binding = session.get(
                        WorkspaceBinding, candidate_project.primary_workspace_binding_id
                    )
                break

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


def load_repo_contracts(
    *,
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
        for name, entry in entries.items():
            project: Project | None = None
            binding: WorkspaceBinding | None = None
            delivery_cfg: dict[str, Any] = {}
            ext_branch: str | None = None
            ext_max: int | None = None
            if active_session is not None:
                project, binding, delivery_cfg, ext_branch, ext_max = _resolve_project_binding(
                    active_session, entry
                )
            base_branch = entry.base_branch or ext_branch or _detect_default_branch(entry.repo_path)
            max_files = entry.max_files or ext_max or 5
            gate_cmd = entry.gate_command or _derive_default_gate_command(entry.repo_path)
            pins = inspect_repo_preset_pins(entry.repo_path)
            base_ref_pins = inspect_repo_preset_pins(
                entry.repo_path, git_ref=f"origin/{base_branch}"
            )
            contracts[name] = RepoContract(
                name=name,
                repo_path=entry.repo_path,
                config_path=config_path,
                project_id=project.id if project is not None else entry.configured_project_id,
                project_slug=project.slug if project is not None else None,
                project_name=project.name if project is not None else None,
                workspace_binding_id=binding.id if binding is not None else None,
                git_remote_url=binding.git_remote_url if binding is not None else None,
                base_branch=base_branch,
                max_files=max_files,
                gate_command=gate_cmd,
                allowed_write_globs=entry.allowed_write_globs,
                preset_pins=pins,
                base_ref_preset_pins=base_ref_pins,
                delivery_config=delivery_cfg,
            )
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


def select_repo_contract_for_issue(
    contracts: dict[str, RepoContract], issue: dict[str, Any]
) -> RepoContract:
    """Route a Linear issue payload to its RepoContract via bounded_slice.resolve_repo."""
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
