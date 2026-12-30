"""Repo-scoped preset resolution and version-tolerance preflight (Phase 4).

Resolves `(preset_id, pinned_version)` from StackOS's live preset catalog, versioned
preset store, SQLite `ProjectSetupReceipt` retained snapshots, or StackOS git history
rather than requiring `pinned_version == global_latest`.

Hard-stops only when `pinned_version` is deprecated/revoked below minimum floor or
missing from all local preset sources. Surfaces machine-readable preflight codes:
- `PRESET_OK`
- `REPO_PIN_BEHIND_LATEST`
- `PRESET_ACTIVATION_PENDING`
- `PRESET_VERSION_DEPRECATED`
- `PRESET_VERSION_MISSING`
- `PRESET_DIGEST_MISMATCH`
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from sqlmodel import Session, select

import stackos
from stackos.agents.loader import AgentPresetLoader
from stackos.agents.schema import AgentPresetSpec, parse_agent_preset_bundle_yaml
from stackos.config import Settings, get_settings
from stackos.db.connection import make_engine
from stackos.db.models import ProjectSetupReceipt
from stackos.headless.config import RepoContract, RepoPresetPin
from stackos.skill_presets.loader import SkillPresetLoader
from stackos.skill_presets.schema import parse_skill_preset_bundle_yaml

PresetPreflightCode = Literal[
    "PRESET_OK",
    "REPO_PIN_BEHIND_LATEST",
    "PRESET_ACTIVATION_PENDING",
    "PRESET_VERSION_DEPRECATED",
    "PRESET_VERSION_MISSING",
    "PRESET_DIGEST_MISMATCH",
]


def canonical_preset_digests(payload: dict[str, Any]) -> tuple[str, str]:
    """Return canonical sorted-key compact JSON SHA-256 digests (ASCII-escaped and UTF-8)."""
    ascii_digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
            "utf-8"
        )
    ).hexdigest()
    utf8_digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    ).hexdigest()
    return ascii_digest, utf8_digest


# Minimum floor policy: versions strictly below these floors (or explicitly revoked) hard-stop.
DEFAULT_MIN_PRESET_FLOORS: dict[str, str] = {
    "stackos.sdlc.delivery": "0.3.0",
    "stackos.sdlc.delivery-reviewer": "0.3.0",
    "stackos.sdlc.delivery-orchestrator": "0.5.0",
    "stackos.sdlc.planning": "0.3.0",
}


def parse_semver(version: str) -> tuple[int, int, int]:
    cleaned = version.strip().removeprefix("v")
    parts = cleaned.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f"Invalid semantic version: {version!r}")
    return int(parts[0]), int(parts[1]), int(parts[2])


@dataclass(frozen=True)
class PresetResolutionResult:
    preset_id: str
    pinned_version: str
    global_latest_version: str | None
    resolved_version: str | None
    resolved_from: str | None
    code: PresetPreflightCode
    hard_stop: bool
    message: str
    sync_action: str | None = None
    preset_payload: dict[str, Any] | None = None


class VersionedPresetResolver:
    """Resolves `(preset_id, pinned_version)` across StackOS's versioned preset sources."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        preset_store_dir: Path | None = None,
        min_floors: dict[str, str] | None = None,
        revoked_versions: dict[str, set[str]] | None = None,
        stackos_repo_root: Path | None = None,
    ) -> None:
        self._settings = settings if settings is not None else get_settings()
        self._store_dir = (
            preset_store_dir
            if preset_store_dir is not None
            else Path(self._settings.data_dir) / "preset-store"
        )
        self._min_floors = (
            dict(min_floors) if min_floors is not None else dict(DEFAULT_MIN_PRESET_FLOORS)
        )
        self._revoked = {k: set(v) for k, v in (revoked_versions or {}).items()}
        default_clone = Path(stackos.__file__).resolve().parent.parent
        self._stackos_root = (
            stackos_repo_root
            if stackos_repo_root is not None
            else (default_clone if (default_clone / ".git").exists() else None)
        )
        self._agent_loader = AgentPresetLoader()
        self._skill_loader = SkillPresetLoader()

    def global_latest(
        self, preset_id: str, *, repo_root: Path | None = None
    ) -> tuple[str | None, dict[str, Any] | None]:
        repo_str = str(repo_root) if repo_root is not None else None
        try:
            loaded = self._agent_loader.describe_preset(key=preset_id, repo_root=repo_str)
            return loaded.summary.version, loaded.preset.model_dump(mode="json")
        except Exception:
            pass
        try:
            skill = self._skill_loader.describe_preset(key=preset_id, repo_root=repo_str)
            return skill.summary.version, skill.preset.model_dump(mode="json")
        except Exception:
            return None, None

    def _lookup_store_dir(self, preset_id: str, version: str) -> dict[str, Any] | None:
        candidates = [
            self._store_dir / preset_id / f"{version}.yaml",
            self._store_dir / preset_id / f"v{version}.yaml",
            self._store_dir / f"{preset_id}@{version}.yaml",
        ]
        for path in candidates:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
            parsed = self._parse_yaml_for_preset(text, preset_id, version)
            if parsed is not None:
                return parsed
        return None

    @staticmethod
    def _parse_yaml_for_preset(text: str, preset_id: str, version: str) -> dict[str, Any] | None:
        try:
            for spec in parse_agent_preset_bundle_yaml(text):
                if spec.key == preset_id and spec.version == version:
                    return spec.model_dump(mode="json")
        except Exception:
            pass
        try:
            for skill_spec in parse_skill_preset_bundle_yaml(text):
                if skill_spec.key == preset_id and skill_spec.version == version:
                    return skill_spec.model_dump(mode="json")
        except Exception:
            pass
        try:
            raw = yaml.safe_load(text)
            if (
                isinstance(raw, dict)
                and raw.get("key") == preset_id
                and str(raw.get("version", "")).removeprefix("v") == version
            ):
                if raw.get("schema_version") == "stackos.agent-preset.v1":
                    return AgentPresetSpec.model_validate(raw).model_dump(mode="json")
                return raw
        except Exception:
            pass
        return None

    def _lookup_setup_receipts(
        self,
        session: Session | None,
        preset_id: str,
        version: str,
        *,
        project_id: int | None = None,
    ) -> dict[str, Any] | None:
        if project_id is None:
            return None

        def _scan(db: Session) -> dict[str, Any] | None:
            rows = db.exec(
                select(ProjectSetupReceipt).where(ProjectSetupReceipt.project_id == project_id)
            ).all()
            for row in rows:
                for blob in (row.successful_json, row.latest_result_json):
                    if not isinstance(blob, dict):
                        continue
                    verif = blob.get("verification")
                    if not isinstance(verif, dict):
                        continue
                    for src in verif.get("sources") or []:
                        if (
                            isinstance(src, dict)
                            and src.get("key") == preset_id
                            and str(src.get("version", "")).removeprefix("v") == version
                            and isinstance(src.get("content"), dict)
                        ):
                            return dict(src["content"])
            return None

        if session is not None:
            return _scan(session)
        if self._settings.db_path.is_file():
            engine = make_engine(self._settings.db_path)
            try:
                with Session(engine) as db:
                    return _scan(db)
            finally:
                engine.dispose()
        return None

    def _lookup_git_history(self, preset_id: str, version: str) -> dict[str, Any] | None:
        if self._stackos_root is None:
            return None
        plugins_dir = self._stackos_root / "plugins"
        preset_files = tuple(
            p.relative_to(self._stackos_root).as_posix()
            for p in sorted(plugins_dir.glob("*/*-presets/*.yaml"))
        ) or (
            "plugins/engineering/agent-presets/sdlc.yaml",
            "plugins/engineering/skill-presets/sdlc.yaml",
        )
        version_regex = rf"version:[[:space:]]*['\"]?v?{re.escape(version)}['\"]?"
        for rel_file in preset_files:
            try:
                log_proc = subprocess.run(
                    [
                        "git",
                        "log",
                        "-E",
                        "-n",
                        "200",
                        "--format=%H",
                        "-G",
                        version_regex,
                        "--",
                        rel_file,
                    ],
                    cwd=self._stackos_root,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
            except OSError:
                continue
            if log_proc.returncode != 0:
                continue
            seen_revs: set[str] = set()
            for sha in (line.strip() for line in log_proc.stdout.splitlines() if line.strip()):
                for rev in (sha, f"{sha}~1"):
                    if rev in seen_revs:
                        continue
                    seen_revs.add(rev)
                    show_proc = subprocess.run(
                        ["git", "show", f"{rev}:{rel_file}"],
                        cwd=self._stackos_root,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    if show_proc.returncode == 0:
                        parsed = self._parse_yaml_for_preset(show_proc.stdout, preset_id, version)
                        if parsed is not None:
                            return parsed
        return None

    def _has_pending_current_sources_activation(
        self, session: Session | None, project_id: int | None
    ) -> bool:
        if project_id is None:
            return False

        def _check(db: Session) -> bool:
            from stackos.repositories.project_setup import ProjectSetupRepository

            try:
                state = ProjectSetupRepository(db).get(project_id, summary_only=True)
            except Exception:
                return False
            for wf in state.workflows:
                if "current_sources" in (wf.missing_activation_claims or []):
                    return True
                if wf.status in {"update_available", "activation_pending"}:
                    return True
            return False

        if session is not None:
            return _check(session)
        if self._settings.db_path.is_file():
            engine = make_engine(self._settings.db_path)
            try:
                with Session(engine) as db:
                    return _check(db)
            finally:
                engine.dispose()
        return False

    def resolve_pin(
        self,
        pin: RepoPresetPin,
        *,
        repo_root: Path | None = None,
        project_id: int | None = None,
        session: Session | None = None,
    ) -> PresetResolutionResult:
        pinned = pin.version.strip().removeprefix("v")
        pinned_tuple = parse_semver(pinned)
        latest_ver, latest_payload = self.global_latest(pin.preset_id, repo_root=repo_root)

        revoked = self._revoked.get(pin.preset_id, set())
        floor = self._min_floors.get(pin.preset_id)
        if pinned in revoked or (floor is not None and pinned_tuple < parse_semver(floor)):
            return PresetResolutionResult(
                preset_id=pin.preset_id,
                pinned_version=pinned,
                global_latest_version=latest_ver,
                resolved_version=None,
                resolved_from=None,
                code="PRESET_VERSION_DEPRECATED",
                hard_stop=True,
                message=(
                    f"{pin.preset_id} v{pinned} in {pin.source_path} is deprecated/revoked "
                    f"(minimum supported floor: v{floor or 'revoked'})."
                ),
                sync_action=(
                    f"Update {pin.source_path} to {pin.preset_id} v{latest_ver or floor} "
                    "and run StackOS Project Setup/Update."
                ),
            )

        resolved_payload: dict[str, Any] | None = None
        resolved_from: str | None = None
        if latest_ver == pinned and latest_payload is not None:
            resolved_payload = latest_payload
            resolved_from = "live_catalog"
        if resolved_payload is None:
            resolved_payload = self._lookup_store_dir(pin.preset_id, pinned)
            if resolved_payload is not None:
                resolved_from = "versioned_preset_store"
        if resolved_payload is None:
            resolved_payload = self._lookup_setup_receipts(
                session, pin.preset_id, pinned, project_id=project_id
            )
            if resolved_payload is not None:
                resolved_from = "project_setup_receipt"
        if resolved_payload is None:
            resolved_payload = self._lookup_git_history(pin.preset_id, pinned)
            if resolved_payload is not None:
                resolved_from = "stackos_git_history"

        if resolved_payload is None:
            return PresetResolutionResult(
                preset_id=pin.preset_id,
                pinned_version=pinned,
                global_latest_version=latest_ver,
                resolved_version=None,
                resolved_from=None,
                code="PRESET_VERSION_MISSING",
                hard_stop=True,
                message=(
                    f"{pin.preset_id} v{pinned} (pinned in {pin.source_path}) was not found "
                    f"in the local preset store (global latest: v{latest_ver or 'unknown'})."
                ),
                sync_action=(
                    f"Sync {pin.source_path} to v{latest_ver} or stage "
                    f"{pin.preset_id}@{pinned}.yaml into {self._store_dir}."
                ),
            )

        if pin.sha256 is not None:
            valid_digests = canonical_preset_digests(resolved_payload)
            expected_digest = pin.sha256.strip().lower()
            if expected_digest not in valid_digests:
                return PresetResolutionResult(
                    preset_id=pin.preset_id,
                    pinned_version=pinned,
                    global_latest_version=latest_ver,
                    resolved_version=None,
                    resolved_from=resolved_from,
                    code="PRESET_DIGEST_MISMATCH",
                    hard_stop=True,
                    message=(
                        f"{pin.preset_id} v{pinned} in {pin.source_path} pins SHA-256 "
                        f"{expected_digest}, which does not match resolved preset digest "
                        f"{valid_digests[0]}."
                    ),
                    sync_action=(
                        f"Re-sync {pin.source_path} via StackOS Project Setup/Update so "
                        "pinned version and SHA-256 match the resolved preset content."
                    ),
                )

        activation_pending = self._has_pending_current_sources_activation(session, project_id)
        if latest_ver is not None and parse_semver(pinned) < parse_semver(latest_ver):
            return PresetResolutionResult(
                preset_id=pin.preset_id,
                pinned_version=pinned,
                global_latest_version=latest_ver,
                resolved_version=pinned,
                resolved_from=resolved_from,
                code="REPO_PIN_BEHIND_LATEST",
                hard_stop=False,
                message=(
                    f"Resolved immutable {pin.preset_id} v{pinned} from {resolved_from} "
                    f"(global latest is v{latest_ver}; non-blocking)."
                ),
                sync_action=(
                    f"Optional upgrade: bump {pin.source_path} from v{pinned} to v{latest_ver} "
                    "and run Project Setup/Update when ready."
                ),
                preset_payload=resolved_payload,
            )

        if activation_pending:
            return PresetResolutionResult(
                preset_id=pin.preset_id,
                pinned_version=pinned,
                global_latest_version=latest_ver,
                resolved_version=pinned,
                resolved_from=resolved_from,
                code="PRESET_ACTIVATION_PENDING",
                hard_stop=False,
                message=(
                    f"Resolved {pin.preset_id} v{pinned} from {resolved_from}; "
                    "projectSetup current_sources activation is pending."
                ),
                sync_action="Run Project Setup/Update to record current_sources activation.",
                preset_payload=resolved_payload,
            )

        return PresetResolutionResult(
            preset_id=pin.preset_id,
            pinned_version=pinned,
            global_latest_version=latest_ver,
            resolved_version=pinned,
            resolved_from=resolved_from,
            code="PRESET_OK",
            hard_stop=False,
            message=f"Resolved {pin.preset_id} v{pinned} from {resolved_from}.",
            preset_payload=resolved_payload,
        )

    def resolve_contract_presets(
        self,
        contract: RepoContract,
        *,
        session: Session | None = None,
        sdlc_only: bool = True,
    ) -> list[PresetResolutionResult]:
        # Headless worktrees branch from `origin/<base_branch>`, so `base_ref_preset_pins`
        # is authoritative whenever present (preserving intentional base-branch rollbacks
        # and preventing dirty root feature-branch bumps from overriding base), falling back
        # to working-tree `preset_pins` only when `base_ref_preset_pins` has no entry.
        effective_pins: dict[str, RepoPresetPin] = {
            k: v
            for k, v in contract.preset_pins.items()
            if not sdlc_only or k.startswith("stackos.sdlc.")
        }
        for preset_id, base_pin in contract.base_ref_preset_pins.items():
            if sdlc_only and not preset_id.startswith("stackos.sdlc."):
                continue
            effective_pins[preset_id] = base_pin

        results: list[PresetResolutionResult] = []
        for preset_id in sorted(effective_pins):
            results.append(
                self.resolve_pin(
                    effective_pins[preset_id],
                    repo_root=contract.repo_path,
                    project_id=contract.project_id,
                    session=session,
                )
            )
        return results
