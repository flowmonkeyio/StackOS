"""Repository settings for unattended tracker intake: repos.yaml and proof gates.

repos.yaml is operator-owned and lives outside every repository, so a checkout can
never choose the command that proves it. This module only parses that contract and
derives a gate from committed markers. It runs nothing and calls no provider.

    repos:
      example:
        path: ~/code/example
        bootstrapCommand: [make, setup]
        gateCommand: [make, verify]
        baseBranch: main
        allowedWriteGlobs: ["src/**", "tests/**"]
        maxFiles: 8
        maxDiffLines: 400
        projectId: 3

Only ``path`` is required.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


class DraftCommands(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    probe: tuple[str, ...] = ()
    create: tuple[str, ...] = Field(min_length=1)


class RepoSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    path: Path
    owner_principal_refs: tuple[str, ...] = Field(default=(), alias="ownerPrincipalRefs")
    queue_state: str = Field(default="Todo", alias="queueState", min_length=1)
    working_state: str = Field(default="In Progress", alias="workingState", min_length=1)
    review_state: str = Field(default="In Review", alias="reviewState", min_length=1)
    owner_label: str = Field(default="needs-owner", alias="ownerLabel", min_length=1)
    queue_label: str = Field(default="stackos", alias="queueLabel", min_length=1)
    stage_timeout_minutes: StrictInt = Field(default=60, alias="stageTimeoutMinutes", ge=1, le=720)
    tracker_actions: tuple[dict[str, Any], ...] | None = Field(
        default=None, alias="trackerActions", min_length=1
    )
    draft_pr_commands: dict[str, DraftCommands] = Field(
        default_factory=lambda: {
            "github.com": DraftCommands(
                probe=("gh", "auth", "status", "--hostname", "github.com"),
                create=(
                    "gh",
                    "pr",
                    "create",
                    "--repo",
                    "{repo}",
                    "--draft",
                    "--base",
                    "{base}",
                    "--head",
                    "{branch}",
                    "--title",
                    "{title}",
                    "--body-file",
                    "{body_file}",
                ),
            )
        },
        alias="draftPrCommands",
    )
    bootstrap_command: tuple[str, ...] | None = Field(default=None, alias="bootstrapCommand")
    gate_command: tuple[str, ...] | None = Field(default=None, alias="gateCommand")
    base_branch: str | None = Field(default=None, alias="baseBranch", min_length=1)
    allowed_write_globs: tuple[str, ...] | None = Field(default=None, alias="allowedWriteGlobs")
    max_files: StrictInt | None = Field(default=None, alias="maxFiles", ge=1)
    max_diff_lines: StrictInt | None = Field(default=None, alias="maxDiffLines", ge=1)
    project_id: StrictInt | None = Field(default=None, alias="projectId", ge=1)

    @field_validator("path")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        expanded = value.expanduser()
        if not expanded.is_absolute():
            raise ValueError("path must be absolute")
        return expanded

    @field_validator("gate_command", "bootstrap_command", "allowed_write_globs")
    @classmethod
    def _nonempty(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if value is not None and (
            not value or any(not item.strip() or "\x00" in item for item in value)
        ):
            raise ValueError("must be a list of non-empty strings")
        return value

    @field_validator("allowed_write_globs")
    @classmethod
    def _inside(cls, value: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if any(item.startswith("/") or ".." in item.split("/") for item in value or ()):
            raise ValueError("must be relative to the repository and stay inside it")
        return value


class DerivedGate(NamedTuple):
    command: tuple[str, ...]
    markers: tuple[str, ...]


class _UniqueKeyLoader(yaml.SafeLoader):
    def construct_mapping(self, node: Any, deep: bool = False) -> dict[Any, Any]:
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise ValueError("repos.yaml repeats a key")
        return mapping


def repos_config_path(environ: Mapping[str, str] | None = None) -> Path:
    """The one trusted location; a repos.yaml inside a repository is never read."""
    env = os.environ if environ is None else environ
    if explicit := env.get("STACKOS_REPOS_FILE"):
        return Path(explicit).expanduser()
    base = env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config"
    return Path(base).expanduser() / "stackos" / "repos.yaml"


def load_repo_specs(path: Path) -> dict[str, RepoSpec]:
    """Parse repos.yaml. A missing file is an empty contract; an invalid one raises."""
    try:
        info = path.stat()
    except FileNotFoundError:
        return {}
    if info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError(f"{path} must be owned by you and writable only by you")
    try:
        loaded = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML: {exc}") from None
    if not isinstance(loaded, dict) or set(loaded) != {"repos"}:
        raise ValueError("repos.yaml must contain only a 'repos' mapping")
    entries = loaded["repos"] or {}
    if not isinstance(entries, dict):
        raise ValueError("repos.yaml 'repos' must map names to repositories")
    specs = {
        str(name): RepoSpec.model_validate({"path": value} if isinstance(value, str) else value)
        for name, value in entries.items()
    }
    if len({spec.path.resolve() for spec in specs.values()}) != len(specs):
        raise ValueError("repos.yaml lists one repository more than once")
    return specs


def derive_gate(read: Callable[[str], str | None]) -> DerivedGate | None:
    """Choose one proof command from committed files, or None when none is declared.

    ``read`` returns a file's text at an exact revision, so a dirty checkout cannot
    influence the choice.
    """
    makefile = read("Makefile")
    if makefile is not None:
        for target in ("verify", "check", "test"):
            if re.search(rf"^{target}\s*:(?!=)", makefile, re.MULTILINE):
                return DerivedGate(("make", target), ("Makefile",))
    package = read("package.json")
    if package is not None:
        try:
            scripts = json.loads(package).get("scripts") or {}
        except (ValueError, AttributeError):
            scripts = {}
        for script in ("verify", "check", "test"):
            command = scripts.get(script) if isinstance(scripts, dict) else None
            # npm writes a placeholder test script that always fails.
            if isinstance(command, str) and "no test specified" not in command:
                for lock, runner in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn")):
                    if read(lock) is not None:
                        return DerivedGate((runner, "run", script), ("package.json", lock))
                return DerivedGate(("npm", "run", script), ("package.json",))
    if read("pytest.ini") is not None:
        marker = "pytest.ini"
    elif "pytest" in _pyproject_tools(read("pyproject.toml")):
        marker = "pyproject.toml"
    else:
        for marker, command in (
            ("Cargo.toml", ("cargo", "test")),
            ("go.mod", ("go", "test", "./...")),
        ):
            if read(marker) is not None:
                return DerivedGate(command, (marker,))
        return None
    if read("uv.lock") is not None:
        return DerivedGate(("uv", "run", "--frozen", "pytest", "-q"), (marker, "uv.lock"))
    return DerivedGate(("python3", "-m", "pytest", "-q"), (marker,))


def _pyproject_tools(text: str | None) -> dict[str, Any]:
    try:
        tools = tomllib.loads(text or "").get("tool", {})
    except tomllib.TOMLDecodeError:
        return {}
    return tools if isinstance(tools, dict) else {}
