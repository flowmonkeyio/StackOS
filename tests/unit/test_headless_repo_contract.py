"""repos.yaml, derived proof gates and the shipped tracker mapping."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

from stackos.workflows.template_schema import ActionContractSpec

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "bounded_slice_contract", ROOT / "plugins/engineering/scripts/bounded_slice.py"
)
assert SPEC is not None and SPEC.loader is not None
contract = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = contract
SPEC.loader.exec_module(contract)


def _write(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def test_repository_contract_parses_every_field_and_defaults_the_rest(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "repos.yaml",
        """
repos:
  full:
    path: /srv/full
    bootstrapCommand: [make, setup]
    gateCommand: [make, verify]
    baseBranch: trunk
    allowedWriteGlobs: ["src/**"]
    maxFiles: 4
    maxDiffLines: 80
    projectId: 7
  short: /srv/short
""",
    )
    repos = contract.load_repo_specs(path)
    assert repos["full"].model_dump(exclude_unset=True) == {
        "path": Path("/srv/full"),
        "bootstrap_command": ("make", "setup"),
        "gate_command": ("make", "verify"),
        "base_branch": "trunk",
        "allowed_write_globs": ("src/**",),
        "max_files": 4,
        "max_diff_lines": 80,
        "project_id": 7,
    }
    assert repos["short"].path == Path("/srv/short")
    assert repos["short"].gate_command is None
    assert repos["short"].bootstrap_command is None
    assert contract.load_repo_specs(tmp_path / "missing.yaml") == {}


@pytest.mark.parametrize(
    "text",
    [
        "repos: {a: {path: relative/path}}",
        "repos: {a: {path: /srv/a, bootstrapCommand: []}}",
        "repos: {a: {path: /srv/a, bootstrapCommand: make setup}}",
        "repos: {a: {path: /srv/a, bootstrapCommand: [make, ' ']}}",
        "repos: {a: {path: /srv/a, bootstrapCommand: [make, 1]}}",
        "repos: {a: {path: /srv/a, bootstrap_command: [make]}}",
        "repos: {a: {path: /srv/a, gateCommand: []}}",
        "repos: {a: {path: /srv/a, gateCommand: make verify}}",
        "repos: {a: {path: /srv/a, gate_command: [make]}}",
        "repos: {a: {path: /srv/a, maxFiles: 0}}",
        "repos: {a: {path: /srv/a, maxDiffLines: true}}",
        "repos: {a: /srv/a, a: /srv/b}",
        "repos: {a: /srv/a, b: /srv/x/../a}",
        "repos: {a: {path: /srv/a, allowedWriteGlobs: [/src/**]}}",
        "repos: {a: {path: /srv/a, allowedWriteGlobs: [src/../../x]}}",
        "repos: {a: [",
        "repositories: {}",
        "[]",
    ],
)
def test_repository_contract_rejects_ambiguous_or_unknown_input(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError):
        contract.load_repo_specs(_write(tmp_path / "repos.yaml", text))


def test_repository_contract_must_not_be_writable_by_others(tmp_path: Path) -> None:
    path = _write(tmp_path / "repos.yaml", "repos: {}", 0o622)
    with pytest.raises(ValueError, match="writable only by you"):
        contract.load_repo_specs(path)


def test_repository_contract_location_honours_explicit_then_xdg() -> None:
    home = {"HOME": "/home/operator"}
    assert contract.repos_config_path(home) == Path("/home/operator/.config/stackos/repos.yaml")
    xdg = {**home, "XDG_CONFIG_HOME": "/xdg"}
    assert contract.repos_config_path(xdg) == Path("/xdg/stackos/repos.yaml")
    explicit = {**xdg, "STACKOS_REPOS_FILE": "/etc/repos.yaml"}
    assert contract.repos_config_path(explicit) == Path("/etc/repos.yaml")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"Makefile": "check: lint\n", "package.json": "{}"}, ("make", "check")),
        ({"Makefile": "check := no\n"}, None),
        ({"package.json": '{"scripts":{"test":"x"}}'}, ("npm", "run", "test")),
        (
            {"package.json": '{"scripts":{"verify":"x","test":"y"}}', "pnpm-lock.yaml": ""},
            ("pnpm", "run", "verify"),
        ),
        ({"package.json": "not json"}, None),
        ({"package.json": '{"scripts":{"test":"echo no test specified && exit 1"}}'}, None),
        ({"pyproject.toml": "[tool.pytest.ini_options]\n"}, ("python3", "-m", "pytest", "-q")),
        (
            {"pytest.ini": "", "uv.lock": ""},
            ("uv", "run", "--frozen", "pytest", "-q"),
        ),
        ({"pyproject.toml": "[project]\nname = 'x'\n"}, None),
        ({"Cargo.toml": ""}, ("cargo", "test")),
        ({"README.md": "make test"}, None),
    ],
)
def test_gate_is_derived_only_from_committed_markers(
    files: dict[str, str], expected: tuple[str, ...] | None
) -> None:
    gate = contract.derive_gate(files.get)
    assert (gate and gate.command) == expected
    assert gate is None or set(gate.markers) <= set(files)


def test_shipped_tracker_mapping_matches_the_provider_manifest() -> None:
    """The mapping is data, so drift from the real action contracts must fail here."""
    settings = contract.RepoSpec(path=Path("/srv/example"))
    create = settings.draft_pr_commands["github.com"].create
    # Without it the command guesses, and prefers a remote called upstream.
    assert create[create.index("--repo") + 1] == "{repo}"
    defaults = yaml.safe_load(
        (ROOT / "plugins/engineering/scripts/tracker_actions.yaml").read_text()
    )
    assert defaults["action_contracts"]
    for row in defaults["action_contracts"]:
        item = ActionContractSpec.model_validate(row)
        assert item.action is not None and item.config_json is not None
        plugin, _, action_key = item.action.partition(".")
        manifest = yaml.safe_load((ROOT / "plugins" / plugin / "plugin.yaml").read_text())
        action = next(row for row in manifest["actions"] if row["key"] == action_key)
        assert action["risk_level"] == item.risk_level
        mapping = item.config_json["tracker_map"]
        schema = action["input_schema"]
        arguments = set(mapping.get("input", {}).values())
        assert arguments <= set(schema["properties"])
        assert set(schema.get("required", [])) <= arguments
        root = f"data.{action['config'][plugin]['root']}"
        paths = [mapping[key] for key in ("record", "records", "has_next") if key in mapping]
        paths += [mapping["confirmed"]] if "confirmed" in mapping else []
        assert paths and all(path == root or path.startswith(f"{root}.") for path in paths)
