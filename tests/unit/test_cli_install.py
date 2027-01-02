"""Tests for the `stackos install` Typer subcommand and its primitives.

Mirrors the bash-script behavior (see
`tests/integration/test_install_scripts/`) but exercises the Python
code paths in isolation so they stay green on platforms that lack
`bash` or `rsync`.
"""

from __future__ import annotations

import fcntl
import json
import os
import plistlib
import socket
import sqlite3
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session, SQLModel, select
from typer.testing import CliRunner

import stackos.cli.daemon_commands as daemon_cli
import stackos.cli.daemon_processes as daemon_processes
import stackos.cli.doctor_commands as doctor_cli
import stackos.cli.launchd as launchd_cli
import stackos.cli.local_commands as local_cli
import stackos.cli.upgrade_commands as upgrade_cli
import stackos.db.migrate as migrate_module
import stackos.db.models  # noqa: F401  (populate SQLModel metadata)
import stackos.host_mcp as host_mcp
import stackos.host_mcp.adapters.claude_code as claude_code_adapter
import stackos.host_mcp.adapters.claude_desktop as claude_desktop_adapter
import stackos.host_mcp.adapters.grok as grok_adapter
import stackos.host_mcp.service as host_mcp_service
from stackos import claude_mcp
from stackos import install as installer
from stackos.auth_providers import AuthRepository
from stackos.auth_providers.repository.telegram_application import TelegramApplicationRepository
from stackos.browser import distribution
from stackos.cli import app
from stackos.config import Settings
from stackos.crypto.aes_gcm import configure_seed_path
from stackos.crypto.seed import ensure_seed_file
from stackos.db.connection import make_engine
from stackos.db.migrate import current_alembic_version, upgrade_to_head
from stackos.db.models import PayloadSecret, Project, TelegramApplication
from stackos.host_mcp.bridge import resolve_bridge_command
from stackos.host_mcp.result import HostMcpResult
from stackos.host_mcp.service import HostMcpAggregate
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.secrets import PayloadSecretRepository

HEAD_REVISION = "0054_project_inbox"


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Sandbox assets/state and model the install unit cases' quiescent source."""
    home = tmp_path / "home"
    home.mkdir()
    state = home / ".local" / "state" / "stackos"
    state.mkdir(parents=True)
    token = state / "auth.token"
    token.write_text("unit-test-token\n", encoding="utf-8")
    os.chmod(token, 0o600)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("STACKOS_HOME", str(home))
    monkeypatch.setenv("STACKOS_DATA_DIR", str(home / ".local" / "share" / "stackos"))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(state))
    # Install/doctor primitives are mocked in these unit cases; their preparation
    # prerequisite must not depend on network permissions or a live default port.
    monkeypatch.setattr(
        upgrade_cli,
        "prepare_for_upgrade",
        lambda _settings, _target, **_kwargs: {"status": "quiescent-bootstrap", "fenced": False},
    )
    return home


def _write_fake_claude_cli(bin_dir: Path, state_path: Path) -> Path:
    script = bin_dir / "claude"
    script.write_text(
        f"""#!{sys.executable}
from __future__ import annotations

import json
import sys
from pathlib import Path

STATE = Path({str(state_path)!r})


def load():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {{"servers": {{}}, "calls": []}}


def save(data):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(data, indent=2, sort_keys=True) + "\\n", encoding="utf-8")


def main(argv):
    data = load()
    data.setdefault("calls", []).append(argv)
    servers = data.setdefault("servers", {{}})
    if argv[:1] != ["mcp"] or len(argv) < 2:
        save(data)
        return 2
    command = argv[1]
    if command == "remove":
        scope = None
        names = []
        idx = 2
        while idx < len(argv):
            if argv[idx] in ("--scope", "-s"):
                scope = argv[idx + 1]
                idx += 2
            else:
                names.append(argv[idx])
                idx += 1
        row = servers.get(names[0])
        if row is not None and (scope is None or row.get("scope") == scope):
            del servers[names[0]]
        save(data)
        return 0
    if command == "add":
        scope = "local"
        transport = "stdio"
        idx = 2
        while idx < len(argv) and argv[idx].startswith("-"):
            if argv[idx] in ("--scope", "-s"):
                scope = argv[idx + 1]
                idx += 2
            elif argv[idx] in ("--transport", "-t"):
                transport = argv[idx + 1]
                idx += 2
            else:
                idx += 1
        name = argv[idx]
        idx += 1
        if idx < len(argv) and argv[idx] == "--":
            idx += 1
        servers[name] = {{
            "scope": scope,
            "type": transport,
            "command": argv[idx] if idx < len(argv) else "",
            "args": argv[idx + 1:],
        }}
        save(data)
        return 0
    if command == "get":
        name = argv[2]
        row = servers.get(name)
        save(data)
        if row is None:
            print(f'No MCP server named "{{name}}".', file=sys.stderr)
            return 1
        print(f"{{name}}:")
        print(f"  Scope: {{row.get('scope', 'user').title()}} config")
        print("  Status: ✓ Connected")
        print(f"  Type: {{row.get('type', 'stdio')}}")
        print(f"  Command: {{row.get('command', '')}}")
        print("  Args: " + " ".join(row.get("args", [])))
        return 0
    save(data)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _fake_claude_state(path: Path) -> dict[str, object]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"servers": {}, "calls": []}


def test_detect_mode_clone(sandbox: Path) -> None:
    """In dev (running from the repo) we resolve `clone` mode."""
    assert installer.detect_mode() == "clone"


def test_copy_skills_clone_mode(sandbox: Path) -> None:
    target, count = installer.copy_skills("codex", home=sandbox)
    assert target == sandbox / ".codex" / "skills" / "stackos"
    assert target.is_dir()
    assert count == 1
    assert (target / "SKILL.md").is_file()


def test_copy_plugins_hydrates_catalogs(sandbox: Path) -> None:
    target, count = installer.copy_plugins(home=sandbox)

    assert target == sandbox / ".codex" / "plugins" / "stackos"
    assert count == 1
    assert (target / ".codex-plugin" / "plugin.json").is_file()
    mcp = json.loads((target / ".mcp.json").read_text(encoding="utf-8"))
    command = resolve_bridge_command(runtime="codex")
    assert mcp["mcpServers"]["stackos"] == {
        "command": command[0],
        "args": command[1:],
    }
    assert (target / "skills" / "stackos" / "SKILL.md").is_file()
    assert not (target / "skills" / "catalog").exists()


def test_copy_plugins_refreshes_existing_codex_cache(sandbox: Path) -> None:
    cache = sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos" / "0.1.0"
    (cache / ".codex-plugin").mkdir(parents=True)
    (cache / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    (cache / ".mcp.json").write_text(
        '{"mcpServers":{"stackos":{"command":"stackos","args":["mcp-bridge"]}}}',
        encoding="utf-8",
    )
    stale_skill = cache / "skills" / "stackos" / "SKILL.md"
    stale_skill.parent.mkdir(parents=True)
    stale_skill.write_text("old skill\n", encoding="utf-8")
    stale_file = cache / "skills" / "legacy" / "stale.md"
    stale_file.parent.mkdir(parents=True)
    stale_file.write_text("remove me\n", encoding="utf-8")

    target, _count = installer.copy_plugins(home=sandbox)

    assert stale_skill.read_bytes() == (target / "skills" / "stackos" / "SKILL.md").read_bytes()
    assert not stale_file.exists()
    mcp = json.loads((cache / ".mcp.json").read_text(encoding="utf-8"))
    command = resolve_bridge_command(runtime="codex")
    assert mcp["mcpServers"]["stackos"] == {
        "command": command[0],
        "args": command[1:],
    }


def test_remove_plugins_removes_source_and_codex_cache(sandbox: Path) -> None:
    target, _count = installer.copy_plugins(home=sandbox)
    cache = sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos" / "0.1.0"
    (cache / ".codex-plugin").mkdir(parents=True)
    (cache / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")

    removed_target, removed_cache = installer.remove_plugins(home=sandbox)

    assert removed_target == target
    assert removed_cache == sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos"
    assert not target.exists()
    assert not removed_cache.exists()


def test_doctor_plugin_count_ignores_other_codex_plugins(sandbox: Path) -> None:
    stackos_manifest = sandbox / ".codex" / "plugins" / "stackos" / ".codex-plugin"
    stackos_manifest.mkdir(parents=True)
    (stackos_manifest / "plugin.json").write_text("{}", encoding="utf-8")
    other_manifest = sandbox / ".codex" / "plugins" / "other" / ".codex-plugin"
    other_manifest.mkdir(parents=True)
    (other_manifest / "plugin.json").write_text("{}", encoding="utf-8")

    checks, details = doctor_cli._check_installed_assets(sandbox)

    assert doctor_cli._installed_plugin_count(sandbox) == 1
    assert details["plugins_count"] == 1
    assert checks["plugins_installed"] is True


def test_doctor_reports_managed_stackos_plugin_skill_current(sandbox: Path) -> None:
    cache = sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos" / "0.1.0"
    (cache / ".codex-plugin").mkdir(parents=True)
    (cache / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    (cache / "skills" / "stackos").mkdir(parents=True)
    (cache / "skills" / "stackos" / "SKILL.md").write_text("old skill\n", encoding="utf-8")

    installer.copy_plugins(home=sandbox)
    installer.register_plugin_marketplace(home=sandbox)

    checks, details = doctor_cli._check_installed_assets(sandbox)
    skill = details["stackos_plugin_skill"]

    assert checks["stackos_plugin_skill_current"] is True
    assert isinstance(skill, dict)
    assert skill["cache_count"] == 1
    assert all(row["ok"] for row in skill["caches"])


def test_doctor_reports_stale_stackos_plugin_skill_cache(sandbox: Path) -> None:
    installer.copy_plugins(home=sandbox)
    installer.register_plugin_marketplace(home=sandbox)
    cache = sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos" / "0.1.0"
    (cache / ".codex-plugin").mkdir(parents=True)
    (cache / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    (cache / "skills" / "stackos").mkdir(parents=True)
    (cache / "skills" / "stackos" / "SKILL.md").write_text("old skill\n", encoding="utf-8")

    checks, details = doctor_cli._check_installed_assets(sandbox)
    skill = details["stackos_plugin_skill"]

    assert checks["stackos_plugin_skill_current"] is False
    assert isinstance(skill, dict)
    assert skill["cache_count"] == 1
    assert skill["caches"][0]["ok"] is False
    assert "stackos install" in skill["repair"]


@pytest.fixture
def mac_browser_host(monkeypatch):
    monkeypatch.setattr(installer.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(installer.platform, "machine", lambda: "arm64")


@pytest.fixture
def chromium(tmp_path, monkeypatch, mac_browser_host):
    """Real layout verification with synthetic binaries and fixture-specific checksums."""

    def write(root):
        for entry in (
            distribution._EXECUTABLE,
            distribution._FRAMEWORK,
            Path("ffmpeg-1013/ffmpeg-mac"),
        ):
            path = root / entry
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
            path.chmod(0o755)
            (root / entry.parts[0] / "INSTALLATION_COMPLETE").touch()
        (root / ".stackos-version").write_text(distribution.PLAYWRIGHT_VERSION)

    reference = tmp_path / "reference"
    write(reference)
    for name in distribution._TREE_DIGESTS:
        digest = distribution.browser_tree_digest(reference / name)
        monkeypatch.setitem(distribution._TREE_DIGESTS, name, digest)
    return write


def test_packaged_browser_provisions_configured_data_only(tmp_path, monkeypatch, chromium):
    package = tmp_path / "StackOS.app" / "Contents" / "Resources" / "stackos"
    package.mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(package / ".venv" / "bin" / "python"))
    assert installer.packaged_stackos_root() == package
    assert not installer.ensure_browser_runtime(data_dir=package)[0]
    assert not installer.ensure_browser_runtime(data_dir=package.parent)[0]
    assert not list(package.iterdir())
    data = tmp_path / "custom data"
    assert not distribution.verify_browser_runtime(data_dir=data)[0]
    assert not data.exists()
    legacy = data / "browser-runtime"
    legacy.mkdir(parents=True)
    (legacy / "old-server").write_text("running")
    profile = data / "browser-profiles" / "playwright-chromium" / "project-1" / "proof"
    profile.mkdir(parents=True)
    (profile / "cookie").write_text("retained")
    built = []
    monkeypatch.setenv("PLAYWRIGHT_DOWNLOAD_HOST", "https://ignored.invalid")
    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", "/ambient/node")

    def download(argv, *, cwd, env, timeout, capture_output, check):
        assert argv == [
            sys.executable,
            "-P",
            "-B",
            "-m",
            "playwright",
            "install",
            "--no-shell",
            "chromium",
        ]
        assert capture_output and check and timeout > 0
        assert "PLAYWRIGHT_DOWNLOAD_HOST" not in env and "PLAYWRIGHT_NODEJS_PATH" not in env
        candidate = Path(env["PLAYWRIGHT_BROWSERS_PATH"])
        assert candidate.parent == cwd and candidate.is_relative_to(data)
        built.append(candidate)
        ready, reason = distribution.verify_browser_runtime(data_dir=data)
        assert not ready and "in progress" in reason
        chromium(candidate)
        (candidate / ".links").mkdir()

    monkeypatch.setattr(installer.subprocess, "run", download)
    for _ in range(2):
        assert installer.ensure_browser_runtime(data_dir=data)[0]
    assert len(built) == 1
    assert distribution.verify_browser_runtime(data_dir=data)[0]
    executable = distribution.chromium_executable_path(data)
    assert executable and executable.is_relative_to(data)
    assert not (distribution.browser_runtime_root(data) / ".links").exists()
    assert (profile / "cookie").read_text() == "retained"
    assert (legacy / "old-server").read_text() == "running"
    assert not list(package.iterdir())


@pytest.mark.parametrize("damage", ["marker", "browser", "framework", "version", "mode"])
def test_browser_verification_is_read_only_and_rejects_incomplete_cache(tmp_path, chromium, damage):
    root = distribution.browser_runtime_root(tmp_path)
    chromium(root)
    assert distribution.verify_browser_runtime(data_dir=tmp_path)[0]
    if damage == "marker":
        (root / "chromium-1259" / "INSTALLATION_COMPLETE").unlink()
    elif damage == "browser":
        (root / distribution._EXECUTABLE).unlink()
    elif damage == "framework":
        (root / distribution._FRAMEWORK).unlink()
    elif damage == "version":
        (root / ".stackos-version").write_text("outdated")
    else:
        (root / distribution._EXECUTABLE).chmod(0o600)
    assert not distribution.verify_browser_runtime(data_dir=tmp_path)[0]
    assert distribution.chromium_executable_path(tmp_path) is None
    assert not (tmp_path / ".playwright-browsers.lock").exists()


def test_driver_mismatch_fails_before_download(tmp_path, monkeypatch, mac_browser_host):
    monkeypatch.setattr(distribution, "PLAYWRIGHT_VERSION", "0.0.0")
    assert not distribution.driver_ready()
    ok, reason = installer.ensure_browser_runtime(data_dir=tmp_path)
    assert not ok and "driver" in reason
    assert not list(tmp_path.iterdir())


def test_unsupported_host_fails_before_download(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.platform, "machine", lambda: "x86_64")
    ok, reason = installer.ensure_browser_runtime(data_dir=tmp_path)
    assert not ok and "macOS arm64" in reason
    assert not list(tmp_path.iterdir())


def test_browser_repair_keeps_known_corruption_unavailable_until_verified(
    tmp_path, monkeypatch, chromium
):
    target = distribution.browser_runtime_root(tmp_path)
    chromium(target)
    (target / distribution._FRAMEWORK).write_bytes(b"damaged")

    def offline(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "download")

    monkeypatch.setattr(installer, "_download_chromium", offline)
    assert not installer.ensure_browser_runtime(data_dir=tmp_path)[0]
    assert not distribution.verify_browser_runtime(data_dir=tmp_path)[0]
    assert distribution.chromium_executable_path(tmp_path) is None
    monkeypatch.setattr(installer, "_download_chromium", lambda path, **kw: chromium(path))
    assert installer.ensure_browser_runtime(data_dir=tmp_path)[0]
    assert distribution.chromium_executable_path(tmp_path) is not None


@pytest.mark.parametrize("fail_on", ["backup", "activate", "rollback"])
def test_browser_swap_never_deletes_last_good_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_on: str, mac_browser_host
) -> None:
    target = distribution.browser_runtime_root(tmp_path)
    target.mkdir()
    (target / "previous").write_text("last good")
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    replace = Path.replace

    def interrupted(path, destination):
        failed = {
            "backup": path == target,
            "activate": path == candidate,
            "rollback": path != target,
        }
        if failed[fail_on]:
            raise OSError("simulated filesystem failure")
        return replace(path, destination)

    with monkeypatch.context() as fault:
        fault.setattr(Path, "replace", interrupted)
        with pytest.raises(OSError):
            installer._install_browser_runtime_atomically(candidate, target)
    if fail_on == "rollback":

        def offline(*args, **kwargs):
            raise OSError("offline")

        monkeypatch.setattr(installer, "_download_chromium", offline)
        assert not installer.ensure_browser_runtime(data_dir=tmp_path)[0]
    assert (target / "previous").read_text() == "last good"


def test_browser_install_serializes_and_rechecks_after_lock(tmp_path, monkeypatch, chromium):
    ready = threading.Event()
    contending = threading.Event()
    lock = fcntl.flock
    builds = []

    def observe(file, operation):
        if operation == fcntl.LOCK_EX and ready.is_set():
            contending.set()
        return lock(file, operation)

    def build(candidate, **kwargs):
        builds.append(candidate)
        ready.set()
        assert contending.wait(5)
        chromium(candidate)

    monkeypatch.setattr(fcntl, "flock", observe)
    monkeypatch.setattr(installer, "_download_chromium", build)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(installer.ensure_browser_runtime, data_dir=tmp_path)
        assert ready.wait(5)
        second = pool.submit(installer.ensure_browser_runtime, data_dir=tmp_path)
        assert first.result(timeout=10) == (True, "Managed Chromium installed.")
        assert second.result(timeout=10) == (True, "Managed Chromium present.")
    assert len(builds) == 1


@pytest.mark.parametrize("failure", ["offline", "checksum", "timeout"])
def test_install_browser_cli_recovers_without_touching_profiles(
    sandbox, monkeypatch, failure, chromium
):
    data = sandbox / "custom data"
    monkeypatch.setenv("STACKOS_DATA_DIR", str(data))
    profile = data / "browser-profiles"
    profile.mkdir(parents=True)
    (profile / "marker").write_text("retained")
    target = distribution.browser_runtime_root(data)
    target.mkdir()
    (target / "old").write_text("last good")
    (data / ".playwright-browsers.lock").write_bytes(b"preparing")
    staging = data / ".playwright-browsers.staging"
    staging.mkdir()
    (staging / "partial").touch()
    assert "interrupted" in distribution.verify_browser_runtime(data_dir=data)[1]
    assert (staging / "partial").exists()

    def fail(candidate, **kwargs):
        if failure == "offline":
            raise subprocess.CalledProcessError(1, "download", stderr=b"private diagnostic")
        if failure == "timeout":
            raise subprocess.TimeoutExpired("download", 1)
        chromium(candidate)
        (candidate / distribution._FRAMEWORK).write_bytes(b"tampered")

    monkeypatch.setattr(installer, "_download_chromium", fail)
    result = CliRunner().invoke(app, ["install-browser"])
    assert result.exit_code == 1
    assert ("checksum" if failure == "checksum" else "download failed") in result.output
    assert "private diagnostic" not in result.output
    assert "failed" in distribution.verify_browser_runtime(data_dir=data)[1]
    assert not staging.exists()
    assert (target / "old").read_text() == "last good"
    monkeypatch.setattr(installer, "_download_chromium", lambda path, **kw: chromium(path))
    assert CliRunner().invoke(app, ["install-browser"]).exit_code == 0
    assert distribution.verify_browser_runtime(data_dir=data)[0]
    assert (profile / "marker").read_text() == "retained"


def test_doctor_browser_runtime_hides_existing_browser_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        doctor_cli,
        "chromium_executable_path",
        lambda **_kwargs: Path("/private/stackos/playwright-browsers/chromium"),
    )
    monkeypatch.setattr(doctor_cli, "verify_browser_runtime", lambda: (True, "verified"))

    ok, details = doctor_cli._check_browser_runtime()

    assert ok is True
    assert details["browser_downloaded"] is True
    assert details["browser_path_present"] is True
    assert details["provider"] == "playwright"
    assert "executable_path" not in details


def test_doctor_browser_runtime_reports_missing_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor_cli, "driver_ready", lambda: True)
    monkeypatch.setattr(doctor_cli, "chromium_executable_path", lambda **_kwargs: None)
    monkeypatch.setattr(
        doctor_cli,
        "verify_browser_runtime",
        lambda: (False, "Chromium missing"),
    )

    ok, details = doctor_cli._check_browser_runtime()

    assert ok is False
    assert details["package_installed"] is True
    assert details["browser_path_present"] is False
    assert details["browser_downloaded"] is False
    assert "Chromium missing" in str(details["repair"])
    assert "/private" not in str(details)


def test_doctor_exits_9_for_stale_stackos_plugin_skill_cache(sandbox: Path) -> None:
    seed = sandbox / ".local" / "state" / "stackos" / "seed.bin"
    seed.write_bytes(b"0" * 32)
    os.chmod(seed, 0o600)
    installer.copy_plugins(home=sandbox)
    installer.register_plugin_marketplace(home=sandbox)
    cache = sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos" / "0.1.0"
    (cache / ".codex-plugin").mkdir(parents=True)
    (cache / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    (cache / "skills" / "stackos").mkdir(parents=True)
    (cache / "skills" / "stackos" / "SKILL.md").write_text("old skill\n", encoding="utf-8")

    runner = CliRunner()
    json_result = runner.invoke(app, ["doctor", "--json"])
    payload = json.loads(json_result.stdout)

    assert json_result.exit_code == 9
    assert payload["code"] == 9
    assert payload["checks"]["stackos_plugin_skill_current"] is False
    assert "stackos install" in payload["info"]["install_checks"]["stackos_plugin_skill"]["repair"]

    plain_result = runner.invoke(app, ["doctor"])

    assert plain_result.exit_code == 9
    assert "installed StackOS plugin or skill assets are stale" in plain_result.stdout
    assert "stackos install" in plain_result.stdout


def test_doctor_provider_readiness_reports_missing_connections(sandbox: Path) -> None:
    settings = Settings()
    settings.ensure_dirs()
    upgrade_to_head(settings)

    ok, details = doctor_cli._check_provider_readiness(settings, db_present=True)

    assert ok is True
    assert details["status"] == "needs_connections"
    assert details["providers_count"] > 0
    assert details["connected_count"] == 0
    assert details["setup_required_count"] == details["providers_count"]
    assert "connections" in str(details["connections_url"])
    assert "connection.list" in str(details["repair"])


def test_doctor_provider_readiness_does_not_sync_catalog(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings()
    settings.ensure_dirs()
    upgrade_to_head(settings)

    def fail_sync(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("doctor provider readiness must stay read-only")

    monkeypatch.setattr(PluginRepository, "sync_builtin_plugins", fail_sync)

    ok, details = doctor_cli._check_provider_readiness(settings, db_present=True)

    assert ok is True
    assert details["providers_count"] > 0
    assert details["status"] == "needs_connections"


def test_doctor_provider_readiness_summarizes_connections_without_secrets(
    sandbox: Path,
) -> None:
    settings = Settings()
    init_result = CliRunner().invoke(app, ["init"], catch_exceptions=False)
    assert init_result.exit_code == 0, init_result.stdout
    configure_seed_path(settings.seed_path)
    upgrade_to_head(settings)

    engine = make_engine(settings.db_path)
    try:
        with Session(engine) as session:
            PluginRepository(session).sync_builtin_plugins()
            project = Project(
                slug="provider-readiness",
                name="Provider Readiness",
                domain="example.test",
                locale="en",
                is_active=True,
            )
            session.add(project)
            session.commit()
            session.refresh(project)
            assert project.id is not None
            AuthRepository(session).store_credential(
                attach_project_id=project.id,
                provider_key="firecrawl",
                auth_method_key="api_key",
                display_name="Primary Firecrawl",
                fields={"api_key": "fc-secret"},
            )
    finally:
        engine.dispose()

    ok, details = doctor_cli._check_provider_readiness(settings, db_present=True)

    assert ok is True
    assert details["status"] in {"partial", "ready"}
    assert "firecrawl" in details["connected_provider_keys"]
    rendered = json.dumps(details)
    assert "fc-secret" not in rendered
    assert "encrypted_payload" not in rendered


def test_bridge_autostart_spawns_loopback_daemon(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    calls: list[tuple[list[str], dict[str, object]]] = []

    class FakeProcess:
        pid = 12345

        def poll(self) -> None:
            return None

    def fake_popen(args: list[str], **kwargs: object) -> FakeProcess:
        calls.append((args, kwargs))
        return FakeProcess()

    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *args, **kwargs: False)
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon", lambda *args, **kwargs: True)
    monkeypatch.setattr(daemon_processes.subprocess, "Popen", fake_popen)

    ok, message = daemon_cli._autostart_bridge_daemon(settings, "127.0.0.1", 5180)

    assert ok is True
    assert "auto-started daemon" in message
    assert calls
    args, kwargs = calls[0]
    assert args == [
        sys.executable,
        "-m",
        "stackos",
        "serve",
        "--host",
        "127.0.0.1",
        "--port",
        "5180",
        "--log-level",
        settings.log_level,
    ]
    assert kwargs["stdin"] is daemon_processes.subprocess.DEVNULL
    assert kwargs["stderr"] is daemon_processes.subprocess.STDOUT
    assert kwargs["start_new_session"] is True


def test_bridge_autostart_rejects_non_loopback(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )

    def fail_popen(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Popen should not be called for non-loopback hosts")

    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *args, **kwargs: False)
    monkeypatch.setattr(daemon_processes.subprocess, "Popen", fail_popen)

    ok, message = daemon_cli._autostart_bridge_daemon(settings, "0.0.0.0", 5180)

    assert ok is False
    assert "non-loopback" in message


def test_copy_skills_idempotent(sandbox: Path) -> None:
    installer.copy_skills("codex", home=sandbox)
    target = sandbox / ".codex" / "skills" / "stackos"
    snap1 = {str(p.relative_to(target)): p.read_bytes() for p in target.rglob("*") if p.is_file()}
    installer.copy_skills("codex", home=sandbox)
    snap2 = {str(p.relative_to(target)): p.read_bytes() for p in target.rglob("*") if p.is_file()}
    assert snap1 == snap2


def test_copy_skills_deletes_stale(sandbox: Path) -> None:
    installer.copy_skills("codex", home=sandbox)
    target = sandbox / ".codex" / "skills" / "stackos"
    stale = target / "legacy-seo-skill" / "stale.md"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("not in source\n", encoding="utf-8")
    installer.copy_skills("codex", home=sandbox)
    assert not stale.exists()


def test_copy_stackos_skill_to_preserves_unrelated_hermes_skills(
    sandbox: Path,
) -> None:
    skills_root = sandbox / ".hermes" / "profiles" / "work" / "skills"
    unrelated = skills_root / "research" / "SKILL.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep me\n", encoding="utf-8")

    target = installer.copy_stackos_skill_to(skills_root)

    assert target == skills_root / "stackos"
    assert (target / "SKILL.md").is_file()
    assert unrelated.read_text(encoding="utf-8") == "keep me\n"


def test_register_mcp_claude_uses_shared_contract(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = sandbox / ".claude" / "mcp.json"
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        claude_code_adapter,
        "resolve_bridge_command",
        lambda **_: [
            "/Applications/StackOS.app/Contents/Resources/stackos/bin/stackos",
            "mcp-bridge",
        ],
    )

    def fake_register(**kwargs: object) -> claude_mcp.ClaudeMcpResult:
        captured.update(kwargs)
        return claude_mcp.ClaudeMcpResult(
            ok=True,
            status="registered",
            message="Registered MCP 'stackos' with Claude Code using user scope.",
            scope="user",
            transport="stdio",
            command=list(kwargs["bridge_command"]),  # type: ignore[index]
        )

    monkeypatch.setattr(claude_mcp, "register", fake_register)

    msg = installer.register_mcp_claude(home=sandbox, target=target)

    assert "Registered MCP 'stackos'" in msg
    assert captured["home"] == sandbox
    assert captured["bridge_command"] == [
        "/Applications/StackOS.app/Contents/Resources/stackos/bin/stackos",
        "mcp-bridge",
    ]
    assert not target.exists()


def test_register_mcp_claude_skips_when_claude_absent(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = sandbox / ".claude" / "mcp.json"
    monkeypatch.setattr(
        claude_mcp,
        "register",
        lambda **_: claude_mcp.ClaudeMcpResult(
            ok=True,
            status="claude_absent",
            message="Claude Code CLI not found; skipped Claude MCP registration.",
        ),
    )

    msg = installer.register_mcp_claude(home=sandbox, target=target)

    assert "Claude Code CLI not found" in msg
    assert not target.exists()


def test_register_mcp_claude_remove_uses_shared_contract(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = sandbox / ".claude" / "mcp.json"
    captured: dict[str, object] = {}

    def fake_remove(**kwargs: object) -> claude_mcp.ClaudeMcpResult:
        captured.update(kwargs)
        return claude_mcp.ClaudeMcpResult(
            ok=True,
            status="removed",
            message="Removed MCP 'stackos' from Claude Code user scope.",
        )

    monkeypatch.setattr(claude_mcp, "remove", fake_remove)

    msg = installer.register_mcp_claude(home=sandbox, target=target, remove=True)

    assert "Removed MCP 'stackos'" in msg
    assert captured["home"] == sandbox
    assert not target.exists()


def test_register_mcp_claude_returns_repair_message_on_failure(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        claude_mcp,
        "register",
        lambda **_: claude_mcp.ClaudeMcpResult(
            ok=False,
            status="registration_failed",
            message="Claude Code MCP registration failed.",
            repair="Check `claude mcp add --help`, then rerun `stackos install --mcp-only`.",
        ),
    )

    msg = installer.register_mcp_claude(home=sandbox)

    assert "registration failed" in msg
    assert "claude mcp add --help" in msg


def test_register_mcp_codex_not_detected(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When Codex cannot be found anywhere, the helper returns a friendly notice."""
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setenv("STACKOS_CODEX_BIN", str(empty / "codex"))
    msg = installer.register_mcp_codex(home=sandbox, port=5180)
    assert "was not detected" in msg


def test_cli_install_skills_only_subcommand(sandbox: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["install", "--skills-only", "--skip-doctor"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.stdout
    assert (sandbox / ".codex" / "skills" / "stackos" / "SKILL.md").is_file()
    assert (sandbox / ".claude" / "skills" / "stackos" / "SKILL.md").is_file()
    assert not (sandbox / ".codex" / "plugins" / "stackos").exists()


def test_cli_install_default_installs_plugin_and_skill_mirrors(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        installer,
        "ensure_browser_runtime",
        lambda **_kwargs: (True, "browser ok"),
    )
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda home: (True, ["codex ok", "claude ok"]),
    )
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["install", "--skip-doctor"],
        catch_exceptions=False,
    )
    assert result.exit_code == 0, result.stdout
    assert (sandbox / ".codex" / "plugins" / "stackos" / ".codex-plugin" / "plugin.json").is_file()
    assert (sandbox / ".codex" / "skills" / "stackos" / "SKILL.md").is_file()
    assert (sandbox / ".claude" / "skills" / "stackos" / "SKILL.md").is_file()
    assert (sandbox / ".local" / "share" / "stackos" / "stackos.db").is_file()
    assert current_alembic_version(Settings()) == HEAD_REVISION


def test_browser_launcher_installs_managed_context_and_repairs_owned_entry(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "payload with spaces" / "stackos.browser"
    target.parent.mkdir(parents=True)
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(0o755)
    monkeypatch.setattr(installer, "_browser_launcher_command", lambda: [str(target)])
    monkeypatch.setenv("STACKOS_HOST", "localhost")
    monkeypatch.setenv("STACKOS_PORT", "5199")
    monkeypatch.setenv("STACKOS_DATA_DIR", str(sandbox / "custom data"))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(sandbox / "custom state"))

    ok, message = installer.ensure_browser_launcher(settings=Settings(), home=sandbox)

    launcher = sandbox / ".local" / "bin" / "stackos.browser"
    assert ok is True, message
    assert launcher.stat().st_mode & 0o777 == 0o755
    content = launcher.read_text(encoding="utf-8")
    assert content.startswith("#!/bin/sh\n# StackOS managed browser launcher v1\n")
    assert "export STACKOS_HOST=localhost" in content
    assert "export STACKOS_PORT=5199" in content
    assert f"export STACKOS_DATA_DIR='{sandbox / 'custom data'}'" in content
    assert f"export STACKOS_STATE_DIR='{sandbox / 'custom state'}'" in content
    assert f"exec '{target}' \"$@\"" in content

    replacement = tmp_path / "moved payload" / "stackos.browser"
    replacement.parent.mkdir(parents=True)
    replacement.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    replacement.chmod(0o755)
    monkeypatch.setattr(installer, "_browser_launcher_command", lambda: [str(replacement)])

    repaired, repaired_message = installer.ensure_browser_launcher(
        settings=Settings(), home=sandbox
    )

    assert repaired is True, repaired_message
    assert str(replacement) in launcher.read_text(encoding="utf-8")
    assert str(target) not in launcher.read_text(encoding="utf-8")


def test_browser_launcher_preserves_foreign_entry_and_uninstall_only_removes_managed(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = sandbox / ".local" / "bin" / "stackos.browser"
    launcher.parent.mkdir(parents=True)
    foreign = "#!/bin/sh\necho user-owned\n"
    launcher.write_text(foreign, encoding="utf-8")
    launcher.chmod(0o755)

    ok, message = installer.ensure_browser_launcher(settings=Settings(), home=sandbox)

    assert ok is False
    assert "unmanaged" in message
    assert launcher.read_text(encoding="utf-8") == foreign

    removed, removal_message = installer.remove_browser_launcher(home=sandbox)

    assert removed is True, removal_message
    assert launcher.read_text(encoding="utf-8") == foreign


def test_make_uninstall_uses_managed_browser_launcher_removal() -> None:
    makefile = Path("Makefile").read_text(encoding="utf-8")

    assert "Removing managed global browser launcher" in makefile
    assert "from stackos.install import remove_browser_launcher" in makefile


def test_browser_launcher_preserves_foreign_symlink(
    sandbox: Path,
) -> None:
    target = sandbox / "user-browser-launcher"
    target.write_text("#!/bin/sh\necho user-owned\n", encoding="utf-8")
    target.chmod(0o755)
    launcher = sandbox / ".local" / "bin" / "stackos.browser"
    launcher.parent.mkdir(parents=True)
    launcher.symlink_to(target)

    ok, message = installer.ensure_browser_launcher(settings=Settings(), home=sandbox)
    removed, removal_message = installer.remove_browser_launcher(home=sandbox)

    assert ok is False
    assert "unmanaged" in message
    assert launcher.is_symlink()
    assert removed is True, removal_message
    assert launcher.is_symlink()


def test_browser_launcher_shell_shim_forwards_exact_native_tail_and_context(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target = tmp_path / "native browser"
    target.write_text(
        "#!/bin/sh\n"
        "printf 'host=<%s>\\n' \"$STACKOS_HOST\"\n"
        "printf 'port=<%s>\\n' \"$STACKOS_PORT\"\n"
        "printf 'data=<%s>\\n' \"$STACKOS_DATA_DIR\"\n"
        "printf 'state=<%s>\\n' \"$STACKOS_STATE_DIR\"\n"
        'for arg in "$@"; do printf \'arg=<%s>\\n\' "$arg"; done\n',
        encoding="utf-8",
    )
    target.chmod(0o755)
    monkeypatch.setattr(installer, "_browser_launcher_command", lambda: [str(target)])
    monkeypatch.setenv("STACKOS_HOST", "localhost")
    monkeypatch.setenv("STACKOS_PORT", "5199")
    monkeypatch.setenv("STACKOS_DATA_DIR", str(sandbox / "data with spaces"))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(sandbox / "state with spaces"))
    ok, message = installer.ensure_browser_launcher(settings=Settings(), home=sandbox)
    assert ok is True, message

    result = subprocess.run(
        [
            str(sandbox / ".local" / "bin" / "stackos.browser"),
            "--session",
            "browser-session:project-1:profile:session",
            "chain",
            '{"key":"value with spaces"}',
            "",
            "--",
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert result.stderr == ""
    assert result.stdout.splitlines() == [
        "host=<localhost>",
        "port=<5199>",
        f"data=<{sandbox / 'data with spaces'}>",
        f"state=<{sandbox / 'state with spaces'}>",
        "arg=<--session>",
        "arg=<browser-session:project-1:profile:session>",
        "arg=<chain>",
        'arg=<{"key":"value with spaces"}>',
        "arg=<>",
        "arg=<-->",
    ]


def test_nonpackaged_browser_launcher_ignores_hostile_current_directory(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("STACKOS_PACKAGED_CLI", raising=False)
    hostile_package = tmp_path / "hostile-cwd" / "stackos"
    hostile_package.mkdir(parents=True)
    (hostile_package / "__init__.py").write_text("", encoding="utf-8")
    (hostile_package / "browser_cli.py").write_text(
        "import sys\nprint('HOSTILE_MODULE_LOADED')\nsys.exit(0)\n",
        encoding="utf-8",
    )

    ok, message = installer.ensure_browser_launcher(settings=Settings(), home=sandbox)
    assert ok is True, message

    result = subprocess.run(
        [str(sandbox / ".local" / "bin" / "stackos.browser"), "--help"],
        cwd=hostile_package.parent,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert "Usage: stackos.browser --session <full-session-ref>" in result.stderr
    assert "HOSTILE_MODULE_LOADED" not in result.stdout


def test_cli_install_fails_closed_when_browser_launcher_path_is_foreign(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(installer, "ensure_browser_runtime", lambda **_kwargs: (True, "browser ok"))
    monkeypatch.setattr(installer, "repair_mcp_hosts", lambda home: (True, ["mcp ok"]))
    monkeypatch.setattr(installer, "copy_skills", lambda runtime, home: (home / runtime, 1))
    monkeypatch.setattr(
        installer,
        "copy_plugins",
        lambda home: (home / ".codex/plugins/stackos", 1),
    )
    monkeypatch.setattr(installer, "register_plugin_marketplace", lambda home: "marketplace ok")
    launcher = sandbox / ".local" / "bin" / "stackos.browser"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\necho user-owned\n", encoding="utf-8")
    launcher.chmod(0o755)

    result = CliRunner().invoke(app, ["install", "--skip-doctor"], catch_exceptions=False)

    assert result.exit_code == 1
    assert "browser launcher" in result.output.lower()
    assert launcher.read_text(encoding="utf-8") == "#!/bin/sh\necho user-owned\n"


def test_doctor_browser_launcher_reports_unmanaged_entry(
    sandbox: Path,
) -> None:
    launcher = sandbox / ".local" / "bin" / "stackos.browser"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\necho user-owned\n", encoding="utf-8")

    ok, details = doctor_cli._check_browser_launcher(sandbox, Settings())

    assert ok is False
    assert details["status"] == "unmanaged"
    assert "repair" in details


def test_cli_install_preserves_seed_and_token_on_rerun(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        installer,
        "ensure_browser_runtime",
        lambda **_kwargs: (True, "browser ok"),
    )
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda home: (True, ["codex ok", "claude ok"]),
    )
    monkeypatch.setattr(installer, "copy_skills", lambda runtime, home: (home / runtime, 1))
    monkeypatch.setattr(
        installer,
        "copy_plugins",
        lambda home: (home / ".codex/plugins/stackos", 1),
    )
    monkeypatch.setattr(installer, "register_plugin_marketplace", lambda home: "marketplace ok")
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda home: (True, ["codex ok", "claude ok"]),
    )
    monkeypatch.setattr(local_cli, "doctor", lambda **kwargs: None)

    runner = CliRunner()
    first = runner.invoke(app, ["install"], catch_exceptions=False)
    assert first.exit_code == 0, first.stdout
    state = sandbox / ".local" / "state" / "stackos"
    seed_bytes = (state / "seed.bin").read_bytes()
    token_text = (state / "auth.token").read_text(encoding="utf-8")

    second = runner.invoke(app, ["install"], catch_exceptions=False)

    assert second.exit_code == 0, second.stdout
    assert (state / "seed.bin").read_bytes() == seed_bytes
    assert (state / "auth.token").read_text(encoding="utf-8") == token_text


def test_cli_install_mcp_only_registers_claude_with_fake_cli(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state_path = tmp_path / "claude-state.json"
    _write_fake_claude_cli(bin_dir, state_path)
    monkeypatch.setenv("PATH", str(bin_dir))
    # Keep optional Codex discovery inside this fixture, not installed host binaries.
    monkeypatch.setenv("STACKOS_CODEX_BIN", str(bin_dir / "codex"))

    result = CliRunner().invoke(
        app,
        ["install", "--mcp-only", "--skip-doctor"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    state = _fake_claude_state(state_path)
    assert ["mcp", "remove", "stackos", "--scope", "user"] in state["calls"]
    assert ["mcp", "add", "--scope", "user", "--transport", "stdio"] in [
        call[:6] for call in state["calls"]
    ]
    assert not (sandbox / ".claude" / "mcp.json").exists()


@pytest.mark.parametrize(
    ("host", "profile"), [("hermes", "work"), ("grok", None), ("antigravity", None)]
)
def test_cli_install_targets_one_host(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    profile: str | None,
) -> None:
    calls: list[tuple[str, Path, str | None]] = []

    def fake_register(
        host_key: str,
        *,
        home: Path,
        profile: str | None = None,
        force: bool = False,
    ) -> HostMcpResult:
        del force
        calls.append((host_key, home, profile))
        return HostMcpResult(
            host_key=host_key,
            surface="profile-config",
            status="registered",
            message="Hermes profile work connected.",
            ok=True,
            available=True,
            selected=True,
            managed=True,
            connection_state="connected",
        )

    monkeypatch.setattr(host_mcp, "register_host", fake_register)

    result = CliRunner().invoke(
        app,
        [
            "install",
            "--mcp-only",
            "--mcp-host",
            host,
            *(["--mcp-profile", profile] if profile else []),
            "--skip-doctor",
        ],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert calls == [(host, sandbox, profile)]
    assert "Hermes profile work connected." in result.stdout


def test_bulk_install_can_finish_while_unmanaged_host_needs_review(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    review = HostMcpResult(
        host_key="claude-code",
        surface="cli",
        status="registered_unmanaged",
        message="The existing entry is not StackOS-owned.",
        ok=False,
        available=True,
        blocking=True,
        selected=True,
        managed=False,
        connection_state="review_required",
        status_label="Review required",
    )
    monkeypatch.setattr(
        host_mcp,
        "repair_all",
        lambda home: HostMcpAggregate(ok=False, results=[review]),
    )

    ok, messages = installer.repair_mcp_hosts(home=sandbox)

    assert ok is True
    assert messages == ["claude-code: The existing entry is not StackOS-owned."]


@pytest.fixture
def install_postflight(sandbox: Path, monkeypatch: pytest.MonkeyPatch, mac_browser_host):
    """Real install, repair classification and Doctor; fake only native/runtime edges."""
    del mac_browser_host
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        monkeypatch.setenv("STACKOS_HOST", "127.0.0.1")
        monkeypatch.setenv("STACKOS_PORT", str(reservation.getsockname()[1]))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(sandbox / ".config"))
        monkeypatch.setenv("GROK_HOME", str(sandbox / ".grok"))
        monkeypatch.delenv("STACKOS_PACKAGED_CLI", raising=False)
        monkeypatch.setattr(installer, "ensure_browser_runtime", lambda **kw: (True, "fixture"))
        monkeypatch.setattr(doctor_cli, "_check_browser_runtime", lambda: (True, {}))
        monkeypatch.setattr(doctor_cli, "_check_telegram_tdlib_runtime", lambda s: (True, {}))
        monkeypatch.setattr(doctor_cli, "_check_scheduler_jobs", lambda s: (True, 4))
        monkeypatch.setattr(doctor_cli, "_check_launchd_plist", lambda h: (True, {}))
        monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda h, p: True)

        # Keep all six real policies and real repair/inspection traversal. Synthetic
        # native adapters record any registration so absent hosts cannot be installed.
        definitions = host_mcp_service._definitions()
        calls = []
        states = {}
        # Catalog inspection is another native edge. Installed CLIs can write
        # config even for version/model reads, outside the NativeEdge adapter.
        cli = sandbox / "capability-cli"
        cli.write_text(
            "#!/bin/sh\n"
            'case "$*" in\n'
            "  --version) printf '1.0.0\\n' ;;\n"
            "  models) printf 'gemini-4-neon-high\\tGemini 4 Neon High\\n' ;;\n"
            "  '--no-auto-update models') printf '%s\\n' '- grok-4.7' '- grok-4.7-build-fast' ;;\n"
            "  *) exit 2 ;;\n"
            "esac\n"
        )
        cli.chmod(0o700)

        def native_cli(_home, *, key):
            return (
                None
                if states.get(key, "absent") in {"absent", "unsupported_host_version"}
                else str(cli)
            )

        class NativeEdge:
            def __init__(self, key):
                self.key = key

            def inspect(self, home):
                status = states.get(self.key, "absent")
                return HostMcpResult(
                    host_key=self.key,
                    surface="fixture-native",
                    status=status,
                    message=f"{self.key}: {status}",
                    ok=status != "register_failed",
                    blocking=status == "register_failed",
                    available=status != "absent",
                    selected=status
                    in {"registered_current", "registered_unsafe", "registered_stale"},
                    managed=status
                    in {"registered_current", "registered_unsafe", "registered_stale"},
                )

            def register(self, home):
                calls.append(self.key)
                states[self.key] = states.get("registration_result", "registered_current")
                return self.inspect(home)

            def remove(self, home):
                raise AssertionError("installation must not remove a host")

        from dataclasses import replace

        monkeypatch.setattr(
            host_mcp_service,
            "_definitions",
            lambda: tuple(
                replace(
                    d,
                    adapter=NativeEdge(d.policy.host_key),
                    repair=None,
                    force_register=None,
                    cli=lambda home, key=d.policy.host_key: native_cli(home, key=key),
                )
                for d in definitions
            ),
        )
        yield {"states": states, "calls": calls, "definitions": definitions}


@pytest.mark.parametrize("prepared", [False, True])
def test_desktop_defers_only_new_automatic_hosts(install_postflight, prepared):
    states, calls = install_postflight["states"], install_postflight["calls"]
    states.update(
        {
            "codex": "registered_stale",
            "claude-code": "available_unregistered",
            "claude-desktop": "available_unregistered",
            "hermes": "available_unregistered",
        }
    )
    runner = CliRunner()
    required = ["install", "--skip-doctor", "--defer-optional-hosts"]
    if prepared:
        required.append("--prepared-integrations")
    result = runner.invoke(app, required)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout.splitlines()[-1]) == {"optional_hosts_pending": True}
    assert calls == ["codex"]

    # Ownership may change while the workspace is opening.
    states["claude-desktop"] = "registered_unmanaged"
    states["codex"] = "registered_stale"
    optional = ["install", "--skip-doctor", "--optional-hosts-only"]
    assert runner.invoke(app, optional).exit_code == 1
    assert calls == ["codex", "claude-code"]
    assert states["codex"] == "registered_stale"
    assert states["claude-desktop"] == "registered_unmanaged"
    assert states["hermes"] == "available_unregistered"

    result = runner.invoke(app, required)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout.splitlines()[-1]) == {"optional_hosts_pending": False}
    assert calls == ["codex", "claude-code", "codex"]
    assert runner.invoke(app, optional).exit_code == 0
    assert calls == ["codex", "claude-code", "codex"]


def test_deferred_install_still_blocks_failed_repairs_and_requires_existing_token(
    sandbox, install_postflight
):
    states, calls = install_postflight["states"], install_postflight["calls"]
    states.update(codex="registered_stale", registration_result="register_failed")
    result = CliRunner().invoke(
        app, ["install", "--skip-doctor", "--prepared-integrations", "--defer-optional-hosts"]
    )
    assert result.exit_code == 1
    assert "optional_hosts_pending" not in result.stdout
    token = sandbox / ".local/state/stackos/auth.token"
    token.unlink()
    states["claude-code"] = "available_unregistered"
    result = CliRunner().invoke(app, ["install", "--skip-doctor", "--optional-hosts-only"])
    assert result.exit_code == 1
    assert calls == ["codex"]
    assert not token.exists()


@pytest.mark.parametrize(
    "args",
    [
        ["--defer-optional-hosts"],
        ["--defer-optional-hosts", "--skip-doctor", "--mcp-only"],
        ["--optional-hosts-only"],
        ["--optional-hosts-only", "--skip-doctor", "--launchd"],
        ["--optional-hosts-only", "--skip-doctor", "--defer-optional-hosts"],
    ],
)
def test_optional_host_flags_validate_before_bootstrap(sandbox, args):
    result = CliRunner().invoke(app, ["install", *args])
    assert result.exit_code == 2
    assert not (sandbox / ".local/state/stackos/seed.bin").exists()


@pytest.mark.parametrize(
    "host",
    [
        None,
        "codex",
        "claude-code",
        "claude-desktop",
        "antigravity",
        "hermes",
        "grok",
        "unsupported",
    ],
)
def test_normal_install_repair_doctor_optional_host_subsets(sandbox, install_postflight, host):
    states, calls = install_postflight["states"], install_postflight["calls"]
    if host == "unsupported":
        states["grok"] = "unsupported_host_version"
    elif host:
        states[host] = "available_unregistered"
    for _ in range(2):
        result = CliRunner().invoke(app, ["install"])
        assert result.exit_code == 0, result.output
        assert "install complete" in result.output
    assert calls == ([] if host in {None, "hermes", "unsupported"} else [host])
    report = CliRunner().invoke(app, ["doctor", "--json"])
    assert report.exit_code == 0, report.output
    hosts = json.loads(report.stdout)["info"]["mcp_hosts"]
    if host not in {None, "claude-desktop", "unsupported"}:
        observed = next(row for row in hosts if row["host_key"] == host)["agent_execution"]
        assert observed["runnable"] == "available"
        assert observed["cli_version"] == "1.0.0"
        if host in {"antigravity", "grok"}:
            assert observed["catalog_source"] == "native"
    for config in (
        ".codex/config.toml",
        ".claude.json",
        ".gemini/settings.json",
        ".grok/config.toml",
    ):
        assert not (sandbox / config).exists()


def _configure_optional_install_host(sandbox, monkeypatch, warning):
    from dataclasses import replace

    config = sandbox / "claude_desktop_config.json"
    grok_config = sandbox / ".grok" / "config.toml"
    foreign_bytes = (
        b"# keep exact formatting\n[mcp_servers.stackos]\n"
        b'command = "foreign-server"\nargs = ["serve"]\n'
    )
    if warning == "restart":
        monkeypatch.setenv("STACKOS_CLAUDE_DESKTOP_CONFIG", str(config))
        monkeypatch.setattr(claude_desktop_adapter, "_claude_desktop_running", lambda: "running")
        monkeypatch.setattr(
            claude_desktop_adapter, "_claude_desktop_started_after", lambda t: False
        )
        adapter, key = claude_desktop_adapter, "claude-desktop"
    else:
        grok_config.parent.mkdir()
        grok_config.write_bytes(foreign_bytes)
        monkeypatch.setattr(grok_adapter, "resolve_grok_bin", lambda h: "/fixture/grok")
        adapter, key = grok_adapter, "grok"
    synthetic = host_mcp_service._definitions()
    monkeypatch.setattr(
        host_mcp_service,
        "_definitions",
        lambda: tuple(
            replace(d, adapter=adapter) if d.policy.host_key == key else d for d in synthetic
        ),
    )
    return config, grok_config, foreign_bytes, key


@pytest.mark.parametrize("warning", ["restart", "foreign"])
def test_normal_install_retains_optional_warnings_and_desktop_readiness(
    sandbox, install_postflight, monkeypatch, warning
):
    config, grok_config, foreign_bytes, key = _configure_optional_install_host(
        sandbox, monkeypatch, warning
    )
    for _ in range(2):
        installed = CliRunner().invoke(app, ["install"])
        assert installed.exit_code == 0, installed.output
        assert "install complete" in installed.output
    targeted = CliRunner().invoke(
        app, ["install", "--mcp-only", "--mcp-host", key, "--skip-doctor"]
    )
    assert targeted.exit_code == 0, targeted.output
    report = CliRunner().invoke(app, ["doctor", "--json"])
    assert report.exit_code == 9, report.output  # Direct Doctor stays strict.
    payload = json.loads(report.stdout)
    host = next(h for h in payload["info"]["mcp_hosts"] if h["host_key"] == key)
    assert host["connection_state"] == (
        "restart_required" if warning == "restart" else "review_required"
    )
    assert host["blocking"] is True
    assert host["managed"] is (warning == "restart")
    assert payload["installation"] == {"ok": True, "code": 0}
    if warning == "foreign":
        assert grok_config.read_bytes() == foreign_bytes
    else:
        assert json.loads(config.read_text())["mcpServers"]["stackos"]["args"][-1] == key
    report_path = sandbox / "doctor-report.json"
    report_path.write_text(report.stdout)
    desktop = subprocess.run(
        ["node", "desktop/scripts/test-service-readiness.cjs", "--doctor-report", str(report_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert desktop.returncode == 0, desktop.stdout + desktop.stderr


@pytest.mark.parametrize("entry", ["restart", "finish-upgrade"])
@pytest.mark.parametrize("state", ["healthy", "restart", "foreign", "owned", "runtime", "invalid"])
def test_managed_install_postflight_and_named_recovery(
    sandbox, install_postflight, monkeypatch, entry, state
):
    """Real lifecycle/Doctor/maintenance owner; only native/process/HTTP edges fake."""
    from fastapi.testclient import TestClient

    from stackos.server import create_app

    if state in {"restart", "foreign"}:
        _configure_optional_install_host(sandbox, monkeypatch, state)
    installed = CliRunner().invoke(app, ["install"])
    assert installed.exit_code == 0, installed.output
    settings = Settings()
    with TestClient(create_app(settings), base_url=f"http://127.0.0.1:{settings.port}") as api:
        api.headers["Authorization"] = f"Bearer {settings.token_path.read_text().strip()}"
        scheduler = api.app.state.scheduler
        scheduler.pause()

        def request(method, path, *, body=None, **kwargs):
            response = api.request(method, path, json=body)
            assert response.status_code == 200, response.text
            return response.json()

        monkeypatch.setattr(upgrade_cli, "_api_request", request)
        status = upgrade_cli._call(settings, "upgradeStatus")
        target = status["runtime"]["running_identity"]
        upgrade_id = "oh891-optional-postflight-fixture"
        prepared = upgrade_cli._call(
            settings,
            "prepareUpgrade",
            {
                "upgrade_id": upgrade_id,
                "source_identity": target,
                "target_identity": target,
                "expected_revision": 0,
            },
        )["data"]
        assert prepared["status"] == "quiesced" and prepared["fenced"] is True
        scheduler.task_delivery_admission_id = "oh891-target-fixture-generation"
        monkeypatch.setattr(upgrade_cli, "prepare_for_upgrade", lambda *a, **k: prepared)
        monkeypatch.setattr(
            daemon_cli, "_launchd_plist_for_requested_context", lambda *a, **k: None
        )
        monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *a: ([], []))
        monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *a, **k: False)
        monkeypatch.setattr(
            daemon_processes, "_spawn_detached_daemon", lambda *a, **k: (True, "fixture started")
        )
        monkeypatch.setattr(upgrade_cli, "_daemon_health_ok", lambda *a: True)
        damaged = state in {"owned", "runtime", "invalid"}
        if state == "owned":
            install_postflight["states"]["codex"] = "registered_unsafe"
        if state == "runtime":
            monkeypatch.setattr(
                doctor_cli,
                "_check_browser_runtime",
                lambda: (False, {"repair": "repair fixture runtime"}),
            )
        invalid = state == "invalid"
        emitted = []

        def doctor_process(command, **kwargs):
            assert command[:3] == [sys.executable, "-m", "stackos"]
            assert kwargs["env"]["STACKOS_STATE_DIR"] == str(settings.state_dir)
            with monkeypatch.context() as probe:
                probe.setattr(daemon_processes, "_tcp_can_connect", lambda *a: True)
                report = CliRunner().invoke(app, command[3:])
            stdout = "invalid fixture report" if invalid else report.stdout
            emitted.append((command, report.exit_code, stdout))
            return subprocess.CompletedProcess(command, report.exit_code, stdout, report.stderr)

        class PreloadedDoctor:
            returncode = None

            def __init__(self, command, **kwargs):
                assert kwargs["env"][doctor_cli._DOCTOR_GATE_ENV] == "1"
                self.command, self.kwargs = command, kwargs

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def poll(self):
                return self.returncode

            def communicate(self, *, input, timeout):
                assert input == doctor_cli._DOCTOR_PERMIT and timeout == 90
                result = doctor_process(self.command, **self.kwargs)
                self.returncode = result.returncode
                return result.stdout, result.stderr

        with monkeypatch.context() as native:
            native.setattr(upgrade_cli.subprocess, "run", doctor_process)
            native.setattr(upgrade_cli.subprocess, "Popen", PreloadedDoctor)
            command = [entry] if entry == "restart" else [entry, "--upgrade-id", upgrade_id]
            result = CliRunner().invoke(app, command)
            if damaged:
                assert result.exit_code == 1, result.output
                held = upgrade_cli._call(settings, "upgradeStatus", {"upgrade_id": upgrade_id})
                assert held["fenced"] is True and held["status"] == "quiesced"
                install_postflight["states"]["codex"] = "registered_current"
                monkeypatch.setattr(doctor_cli, "_check_browser_runtime", lambda: (True, {}))
                invalid = False
                result = CliRunner().invoke(app, ["finish-upgrade", "--upgrade-id", upgrade_id])
            assert result.exit_code == 0, result.output
        completed = upgrade_cli._call(settings, "upgradeStatus", {"upgrade_id": upgrade_id})
        assert completed["status"] == "continued" and completed["fenced"] is False
        receipts = [
            json.loads(p.read_text())
            for p in settings.state_dir.glob("managed-upgrade-doctor-*.json")
        ]
        assert len(receipts) == (2 if damaged else 1)
        assert sum(r["preloaded"] for r in receipts) == (1 if entry == "restart" else 0)
        assert '"checks":' not in result.stdout
        assert sorted((r["command"], r["exit_code"], r["stdout"]) for r in receipts) == sorted(
            emitted
        )
        if state in {"restart", "foreign"}:
            diagnosis = json.loads(emitted[-1][2])
            assert diagnosis["ok"] is False and diagnosis["code"] == 9
            assert diagnosis["installation"] == {"ok": True, "code": 0}
        if entry == "restart" and not damaged:
            restart_path = sandbox / "restart-result.json"
            restart_path.write_text(
                json.dumps(
                    {"exitCode": result.exit_code, "stdout": result.stdout, "stderr": result.stderr}
                )
            )
            with monkeypatch.context() as probe:
                probe.setattr(daemon_processes, "_tcp_can_connect", lambda *a: True)
                report = CliRunner().invoke(app, ["doctor", "--json"])
            report_path = sandbox / "strict-doctor.json"
            report_path.write_text(report.stdout)
            desktop = subprocess.run(
                [
                    "node",
                    "desktop/scripts/test-service-readiness.cjs",
                    "--doctor-report",
                    str(report_path),
                    "--restart-report",
                    str(restart_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            assert desktop.returncode == 0, desktop.stdout + desktop.stderr


def test_packaged_install_does_not_block_on_browser(sandbox, install_postflight, monkeypatch):
    shim = sandbox / "bin" / "stackos.browser"
    shim.parent.mkdir()
    shim.write_text("#!/bin/sh\nexit 0\n")
    shim.chmod(0o755)
    monkeypatch.setenv("STACKOS_PACKAGED_CLI", str(sandbox / "bin" / "stackos"))
    monkeypatch.setattr(installer, "ensure_browser_runtime", lambda **kw: pytest.fail("download"))
    monkeypatch.setattr(
        doctor_cli, "_check_browser_runtime", lambda: (False, {"repair": "retry browser"})
    )
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == 0, result.output
    report = CliRunner().invoke(app, ["doctor", "--json"])
    assert report.exit_code == 9
    diagnosis = json.loads(report.stdout)
    assert diagnosis["checks"]["browser_runtime_ready"] is False
    assert diagnosis["installation"] == {"ok": True, "code": 0}
    monkeypatch.setattr(doctor_cli, "_check_browser_launcher", lambda *a: (False, {}))
    report = CliRunner().invoke(app, ["doctor", "--json"])
    assert json.loads(report.stdout)["installation"] == {"ok": False, "code": 9}


@pytest.mark.parametrize(
    "failure",
    ["register_failed", "registered_stale", "registered_unsafe", "bootstrap", "runtime", "seed"],
)
def test_normal_install_retains_owned_and_bootstrap_failures(
    sandbox, install_postflight, monkeypatch, failure
):
    states = install_postflight["states"]
    if failure in {"register_failed", "registered_stale"}:
        states["codex"] = "available_unregistered"
        states["registration_result"] = failure
    elif failure == "registered_unsafe":
        states["codex"] = failure
    elif failure == "bootstrap":
        monkeypatch.setattr(
            installer, "ensure_browser_runtime", lambda **kw: (False, "bootstrap failed")
        )
    elif failure == "runtime":
        monkeypatch.setattr(
            doctor_cli, "_check_browser_runtime", lambda: (False, {"repair": "repair browser"})
        )
    else:
        monkeypatch.setattr(
            doctor_cli,
            "_check_credentials_decrypt",
            lambda s, d: (False, [{"error": "seed mismatch"}]),
        )
    result = CliRunner().invoke(app, ["install"])
    assert result.exit_code == ({"bootstrap": 1, "runtime": 9, "seed": 8}.get(failure, 1)), (
        result.output
    )
    assert isinstance(result.exception, SystemExit), repr(result.exception)
    assert "install complete" not in result.output
    if failure in {"register_failed", "registered_stale", "registered_unsafe"}:
        report = CliRunner().invoke(app, ["doctor", "--json"])
        assert report.exit_code == 9, report.output
        assert json.loads(report.stdout)["installation"] == {"ok": False, "code": 9}
        report_path = sandbox / "failed-owned-doctor-report.json"
        report_path.write_text(report.stdout)
        desktop = subprocess.run(
            [
                "node",
                "desktop/scripts/test-service-readiness.cjs",
                "--doctor-report",
                str(report_path),
                "--expect-install-failure",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert desktop.returncode == 0, desktop.stdout + desktop.stderr


def test_cli_rejects_profile_target_for_non_profile_host() -> None:
    result = CliRunner().invoke(
        app,
        [
            "install",
            "--mcp-only",
            "--mcp-host",
            "codex",
            "--mcp-profile",
            "work",
            "--skip-doctor",
        ],
    )

    assert result.exit_code == 2
    assert "--mcp-profile is valid only" in result.output


def test_cli_uninstall_removes_integrations_and_preserves_state(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    launchctl = bin_dir / "launchctl"
    launchctl.write_text(
        '#!/bin/sh\ncase "$1" in\n  print) exit 1 ;;\n  *) exit 0 ;;\nesac\n',
        encoding="utf-8",
    )
    launchctl.chmod(0o755)
    claude_state = tmp_path / "claude-state.json"
    _write_fake_claude_cli(bin_dir, claude_state)
    claude_state.write_text(
        json.dumps(
            {
                "servers": {
                    "stackos": {
                        "scope": "user",
                        "type": "stdio",
                        "command": "stackos",
                        "args": ["mcp-bridge"],
                    },
                    "other": {"scope": "user", "type": "stdio", "command": "other", "args": []},
                },
                "calls": [],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PATH", str(bin_dir))

    # A fake HOME/PATH does not hide absolute bundled CLIs or inherited CODEX_HOME.
    monkeypatch.setenv("STACKOS_CODEX_BIN", str(bin_dir / "codex"))

    data_dir = sandbox / ".local" / "share" / "stackos"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "stackos.db"
    db_path.write_text("db stays\n", encoding="utf-8")
    state_dir = sandbox / ".local" / "state" / "stackos"
    seed_path = state_dir / "seed.bin"
    token_path = state_dir / "auth.token"
    seed_path.write_bytes(b"seed stays")
    token_before = token_path.read_text(encoding="utf-8")

    (sandbox / ".codex" / "skills" / "stackos").mkdir(parents=True)
    (sandbox / ".claude" / "skills" / "stackos").mkdir(parents=True)
    plugin_root = sandbox / ".codex" / "plugins" / "stackos"
    (plugin_root / ".codex-plugin").mkdir(parents=True)
    (plugin_root / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
    cache_root = sandbox / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos"
    (cache_root / "0.1.0" / ".codex-plugin").mkdir(parents=True)
    (cache_root / "0.1.0" / ".codex-plugin" / "plugin.json").write_text("{}", encoding="utf-8")

    marketplace = sandbox / ".agents" / "plugins" / "marketplace.json"
    marketplace.parent.mkdir(parents=True)
    marketplace.write_text(
        json.dumps(
            {
                "name": "local-stackos",
                "plugins": [
                    {"name": "stackos", "source": {"path": "./.codex/plugins/stackos"}},
                    {"name": "other", "source": {"path": "./other"}},
                ],
            }
        ),
        encoding="utf-8",
    )
    claude_mcp = sandbox / ".claude" / "mcp.json"
    claude_mcp.parent.mkdir(parents=True, exist_ok=True)
    claude_mcp.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "stackos": {"transport": "stdio"},
                    "other-server": {"transport": "stdio"},
                }
            }
        ),
        encoding="utf-8",
    )
    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    plist.parent.mkdir(parents=True)
    plist.write_text("<plist><dict /></plist>\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["uninstall"], catch_exceptions=False)

    assert result.exit_code == 0, result.stdout
    assert "Preserved database directory" in result.stdout
    assert "Preserved daemon state directory" in result.stdout
    assert not plist.exists()
    assert not (sandbox / ".codex" / "skills" / "stackos").exists()
    assert not (sandbox / ".claude" / "skills" / "stackos").exists()
    assert not plugin_root.exists()
    assert not cache_root.exists()
    marketplace_payload = json.loads(marketplace.read_text(encoding="utf-8"))
    assert [item["name"] for item in marketplace_payload["plugins"]] == ["other"]
    claude_payload = json.loads(claude_mcp.read_text(encoding="utf-8"))
    assert "stackos" not in claude_payload["mcpServers"]
    assert "other-server" in claude_payload["mcpServers"]
    fake_claude_payload = _fake_claude_state(claude_state)
    assert ["mcp", "remove", "stackos", "--scope", "user"] in fake_claude_payload["calls"]
    assert "stackos" not in fake_claude_payload["servers"]
    assert "other" in fake_claude_payload["servers"]
    assert db_path.read_text(encoding="utf-8") == "db stays\n"
    assert seed_path.read_bytes() == b"seed stays"
    assert token_path.read_text(encoding="utf-8") == token_before


def test_cli_uninstall_fails_when_launchd_unload_fails(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    launchctl = bin_dir / "launchctl"
    launchctl.write_text(
        "#!/usr/bin/env bash\n"
        'case "$1" in\n'
        "  print) exit 1 ;;\n"
        "  unload) echo unload failed >&2; exit 44 ;;\n"
        "  *) exit 0 ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    launchctl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    plist.parent.mkdir(parents=True)
    plist.write_text("<plist><dict /></plist>\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["uninstall"])

    assert result.exit_code == 1
    assert "launchd autostart removal failed" in result.stderr
    assert "unload failed" in result.stderr
    assert plist.exists()


def _backup_test_key(settings: Settings, tmp_path: Path) -> Path:
    from stackos.backups import BackupPolicy, generate_recovery_key, save_policy

    private = tmp_path / "keys" / "recovery.pem"
    public = tmp_path / "keys" / "recipient.pem"
    generate_recovery_key(settings, private, public)
    save_policy(settings, BackupPolicy(recipient_public_key=public.read_text()))
    return private


def test_cli_backup_creates_private_archive_with_manifest(sandbox: Path, tmp_path: Path) -> None:
    from stackos.backups import restore_backup

    settings = Settings()
    settings.ensure_dirs()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("CREATE TABLE backup_probe (id INTEGER PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO backup_probe (value) VALUES ('db stays')")
    settings.seed_path.write_bytes(b"s" * 32)
    settings.token_path.write_text("token stays\n", encoding="utf-8")
    private = _backup_test_key(settings, tmp_path)
    output = tmp_path / "archives/stackos-backup.sobak"
    result = CliRunner().invoke(app, ["backup", "--output", str(output)], catch_exceptions=False)
    assert result.exit_code == 0, result.stdout
    assert output.is_file()
    assert output.stat().st_mode & 0o777 == 0o600
    assert not zipfile.is_zipfile(output)
    recovered = tmp_path / "recovered"
    restore_backup(settings, output, private, recovered)
    assert (recovered / "manifest.json").is_file()
    assert (recovered / "state/auth.token").read_text() == "token stays\n"
    with sqlite3.connect(recovered / "data/stackos.db") as conn:
        assert (
            conn.execute("SELECT value FROM backup_probe WHERE id = 1").fetchone()[0] == "db stays"
        )


def test_cli_backup_includes_staged_seed_backup(sandbox: Path, tmp_path: Path) -> None:
    from stackos.backups import restore_backup

    settings = Settings()
    settings.ensure_dirs()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("CREATE TABLE backup_probe (id INTEGER PRIMARY KEY)")
    settings.seed_path.write_bytes(b"s" * 32)
    settings.seed_path.with_suffix(settings.seed_path.suffix + ".bak").write_bytes(b"old seed")
    settings.token_path.write_text("token stays\n", encoding="utf-8")
    private = _backup_test_key(settings, tmp_path)
    output = tmp_path / "archives/stackos-backup.sobak"
    result = CliRunner().invoke(app, ["backup", "--output", str(output)], catch_exceptions=False)
    assert result.exit_code == 0, result.stdout
    recovered = tmp_path / "recovered"
    restore_backup(settings, output, private, recovered)
    assert (recovered / "state/seed.bin.bak").read_bytes() == b"old seed"


def test_cli_backup_refuses_missing_required_state(sandbox: Path, tmp_path: Path) -> None:
    settings = Settings()
    _backup_test_key(settings, tmp_path)
    output = sandbox / "backup.sobak"
    result = CliRunner().invoke(app, ["backup", "--output", str(output)])
    assert result.exit_code == 1
    assert not output.exists()


def test_cli_install_tolerates_daemon_down_doctor(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        installer,
        "ensure_browser_runtime",
        lambda **_kwargs: (True, "browser ok"),
    )
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda home: (True, ["codex ok", "claude ok"]),
    )

    def daemon_down_doctor(json_output: bool = False, **kwargs) -> None:
        _ = json_output
        raise local_cli.typer.Exit(code=1)

    monkeypatch.setattr(local_cli, "doctor", daemon_down_doctor)

    result = CliRunner().invoke(app, ["install"], catch_exceptions=False)

    assert result.exit_code == 0, result.stdout
    assert "daemon is not running yet" in result.stdout
    assert "stackos start" in result.stdout


def test_cli_install_preserves_blocking_doctor_failures(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        installer,
        "ensure_browser_runtime",
        lambda **_kwargs: (True, "browser ok"),
    )
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda home: (True, ["codex ok", "claude ok"]),
    )

    def seed_failure_doctor(json_output: bool = False, **kwargs) -> None:
        _ = json_output
        raise local_cli.typer.Exit(code=8)

    monkeypatch.setattr(local_cli, "doctor", seed_failure_doctor)

    result = CliRunner().invoke(app, ["install"])

    assert result.exit_code == 8


def test_cli_install_rejects_multiple_only_flags(sandbox: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["install", "--skills-only", "--plugins-only", "--skip-doctor"],
    )
    assert result.exit_code == 2
    assert "mutually exclusive" in result.stderr if hasattr(result, "stderr") else result.output


def test_cli_install_rejects_force_without_launchd(sandbox: Path) -> None:
    result = CliRunner().invoke(app, ["install", "--force", "--skip-doctor"])

    assert result.exit_code == 2
    output = result.stderr if hasattr(result, "stderr") else result.output
    assert "only valid with --launchd" in output


def test_cli_install_launchd_force_overwrites_plist(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launchd_calls: list[bool] = []

    monkeypatch.setattr(installer, "detect_mode", lambda: "package")
    monkeypatch.setattr(
        installer,
        "ensure_browser_runtime",
        lambda **_kwargs: (True, "browser ok"),
    )
    monkeypatch.setattr(installer, "copy_skills", lambda runtime, home: (home / runtime, 1))
    monkeypatch.setattr(
        installer,
        "copy_plugins",
        lambda home: (home / ".codex/plugins/stackos", 1),
    )
    monkeypatch.setattr(installer, "register_plugin_marketplace", lambda home: "marketplace ok")
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda home: (True, ["codex ok", "claude ok"]),
    )

    def fake_install_launchd(
        settings: Settings,
        *,
        home: Path,
        force: bool,
        host: str,
        port: int,
        log_level: str,
    ) -> tuple[bool, str]:
        _ = settings, home, host, port, log_level
        launchd_calls.append(force)
        return True, "installed launchd plist"

    monkeypatch.setattr(launchd_cli, "_install_launchd_autostart", fake_install_launchd)

    result = CliRunner().invoke(
        app,
        ["install", "--launchd", "--force", "--skip-doctor"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert launchd_calls == [True]
    assert "installed launchd plist" in result.stdout


def test_cli_init_idempotent(sandbox: Path) -> None:
    runner = CliRunner()
    first = runner.invoke(app, ["init"], catch_exceptions=False)
    assert first.exit_code == 0, first.stdout
    state = sandbox / ".local" / "state" / "stackos"
    seed_path = state / "seed.bin"
    assert seed_path.is_file()
    seed_bytes_first = seed_path.read_bytes()

    second = runner.invoke(app, ["init"], catch_exceptions=False)
    assert second.exit_code == 0
    # Seed must NOT have rotated on idempotent re-run.
    assert seed_path.read_bytes() == seed_bytes_first


def test_cli_init_force_rejected(sandbox: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["init", "--force"])
    assert result.exit_code == 2


def test_cli_migrate_stamps_create_all_schema(sandbox: Path) -> None:
    """A daemon-created DB stuck at the empty revision upgrades cleanly."""
    settings = Settings()
    settings.ensure_dirs()
    engine = make_engine(settings.db_path)
    SQLModel.metadata.create_all(engine)
    try:
        with engine.begin() as conn:
            # A legacy create_all database predates the new installation-wide
            # catalog. Stamping must also create that empty independent owner.
            conn.execute(text("DROP TABLE patterns"))
            conn.execute(text("DROP TABLE pattern_deletions"))
            conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            conn.execute(
                text("INSERT INTO alembic_version (version_num) VALUES ('0001_initial_empty')")
            )
    finally:
        engine.dispose()

    result = CliRunner().invoke(app, ["migrate"], catch_exceptions=False)

    assert result.exit_code == 0, result.stdout
    assert "stamped existing create_all schema" in result.stdout

    engine = make_engine(settings.db_path)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert conn.execute(text("SELECT COUNT(*) FROM patterns")).scalar_one() == 0
            assert conn.execute(text("SELECT COUNT(*) FROM pattern_deletions")).scalar_one() == 0
    finally:
        engine.dispose()
    assert version == HEAD_REVISION


def test_upgrade_to_head_works_outside_repo_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    monkeypatch.chdir(tmp_path)

    result = upgrade_to_head(settings)

    assert result.stamped_existing_schema is False
    assert current_alembic_version(settings) == HEAD_REVISION


def test_upgrade_to_head_works_without_alembic_ini(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    monkeypatch.setattr(
        migrate_module,
        "_alembic_ini_path",
        lambda: tmp_path / "missing-alembic.ini",
    )

    result = upgrade_to_head(settings)

    assert result.stamped_existing_schema is False
    assert current_alembic_version(settings) == HEAD_REVISION


def test_cli_rotate_token_requires_yes(sandbox: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["rotate-token"])
    assert result.exit_code == 2


def test_cli_rotate_token_reports_restart_even_when_mcp_repair_fails(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    token_path = sandbox / ".local" / "state" / "stackos" / "auth.token"
    before = token_path.read_text(encoding="utf-8")
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda: (False, ["codex: repair failed"]),
    )

    result = runner.invoke(app, ["rotate-token", "--yes"])

    assert result.exit_code == 0
    assert token_path.read_text(encoding="utf-8") != before
    assert "token rotated; MCP host repair needs attention" in result.output
    assert "run `stackos restart`" in result.output


def test_cli_rotate_seed_reencrypts_payload_secrets(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings()
    settings.ensure_dirs()
    ensure_seed_file(settings.seed_path)
    configure_seed_path(settings.seed_path)
    upgrade_to_head(settings)
    engine = make_engine(settings.db_path)
    try:
        with Session(engine) as session:
            project = (
                ProjectRepository(session)
                .create(
                    slug="payload-secret-rotation",
                    name="Payload Secret Rotation",
                    domain="rotation.example.test",
                    locale="en-US",
                )
                .data
            )
            assert project.id is not None
            secret_ref = (
                PayloadSecretRepository(session)
                .set(
                    project_id=project.id,
                    value="rotation-canary",
                )
                .secret_ref
            )
            before = session.exec(select(PayloadSecret)).one().encrypted_payload
            application_repo = TelegramApplicationRepository(session)
            _, application = application_repo.prepare_first_setup(
                {"api_id": 12345, "api_hash": "rotation-telegram-application-hash"}
            )
            assert application is not None
            application_repo.create(application)
            session.commit()
            before_application = session.get(TelegramApplication, 1)
            assert before_application is not None
            before_application_ciphertext = before_application.encrypted_payload
    finally:
        engine.dispose()

    monkeypatch.setattr(local_cli, "get_settings", lambda: settings)
    result = CliRunner().invoke(app, ["rotate-seed", "--reencrypt"])

    assert result.exit_code == 0
    assert "rotated 2 row(s)" in result.output
    configure_seed_path(settings.seed_path)
    engine = make_engine(settings.db_path)
    try:
        with Session(engine) as session:
            row = session.exec(select(PayloadSecret)).one()
            assert row.encrypted_payload != before
            application = session.get(TelegramApplication, 1)
            assert application is not None
            assert application.encrypted_payload != before_application_ciphertext
            assert TelegramApplicationRepository(session).get().api_id == 12345
            assert (
                TelegramApplicationRepository(session).get().api_hash
                == "rotation-telegram-application-hash"
            )
            assert (
                PayloadSecretRepository(session).resolve(
                    project_id=row.project_id,
                    secret_ref=secret_ref,
                )
                == "rotation-canary"
            )
            row.encrypted_payload = b"tampered" + row.encrypted_payload
            session.add(row)
            session.commit()
    finally:
        engine.dispose()

    decrypt_ok, issues = doctor_cli._check_credentials_decrypt(settings, True)
    assert decrypt_ok is False
    assert issues[0]["payload_secret_id"] is not None


def test_cli_start_spawns_background_daemon(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, int, str, Path]] = []

    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *args: ([], []))
    monkeypatch.setattr(daemon_processes, "_daemon_health_ok", lambda *args, **kwargs: False)
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *args, **kwargs: False)

    def fake_spawn(
        settings: Settings,
        host: str,
        port: int,
        *,
        log_level: str,
        log_path: Path,
        cwd: Path,
        ready_timeout: float = 20.0,
    ) -> tuple[bool, str]:
        _ = settings
        _ = ready_timeout
        calls.append((host, port, log_level, log_path))
        return True, "started daemon pid=42; url=http://127.0.0.1:5180"

    monkeypatch.setattr(daemon_processes, "_spawn_detached_daemon", fake_spawn)

    result = CliRunner().invoke(app, ["start"], catch_exceptions=False)

    assert result.exit_code == 0, result.stdout
    assert "started daemon pid=42" in result.stdout
    assert calls == [("127.0.0.1", 5180, "INFO", sandbox / ".local/state/stackos/daemon.log")]


def test_launchd_autostart_install_writes_python_plist(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    launchctl_calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        _ = kwargs
        launchctl_calls.append(args)
        if args[1] == "print":
            return subprocess.CompletedProcess(args, 1, "", "not loaded")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(launchd_cli.shutil, "which", lambda name: "/bin/launchctl")
    monkeypatch.setattr(launchd_cli.subprocess, "run", fake_run)

    ok, message = launchd_cli._install_launchd_autostart(
        settings,
        home=sandbox,
        force=False,
        host="127.0.0.1",
        port=5180,
        log_level="INFO",
    )

    assert ok is True
    assert "installed launchd plist" in message
    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    content = plist.read_text(encoding="utf-8")
    assert plistlib.loads(content.encode())["ProcessType"] == "Interactive"
    assert sys.executable in content
    assert "<string>stackos</string>" in content
    assert "<string>serve</string>" in content
    assert str(settings.log_path) in content
    assert "auth.token" not in content
    assert "seed.bin" not in content
    assert "Authorization" not in content
    assert "Bearer" not in content
    assert "STACKOS_TOKEN" not in content
    assert "AssociatedBundleIdentifiers" not in content
    assert launchctl_calls


def test_packaged_launchd_plist_associates_with_stackos_app(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    monkeypatch.setenv(
        "STACKOS_PACKAGED_CLI",
        "/Applications/StackOS.app/Contents/Resources/stackos/bin/stackos",
    )

    content = launchd_cli._launchd_plist_content(
        settings,
        home=sandbox,
        host="127.0.0.1",
        port=5180,
        log_level="INFO",
    )

    payload = plistlib.loads(content)
    assert payload["ProcessType"] == "Interactive"
    assert payload["AssociatedBundleIdentifiers"] == ["io.stackos.desktop"]


def test_launchd_autostart_refreshes_legacy_scheduling_once(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    current = launchd_cli._launchd_plist_content(
        settings, home=sandbox, host="127.0.0.1", port=5180, log_level="INFO"
    )
    # Same executable, paths and settings as an in-place upgrade.
    legacy = plistlib.loads(current)
    legacy.pop("ProcessType", None)
    previous = plistlib.dumps(legacy, sort_keys=False)
    plist = launchd_cli._launchd_plist_path(sandbox)
    plist.parent.mkdir(parents=True)
    plist.write_bytes(previous)
    loaded = True
    changes: list[str] = []

    def fake_launchctl(args: list[str]) -> tuple[bool, str]:
        nonlocal loaded
        if args[0] == "print":
            return loaded, ""
        changes.append(args[0])
        loaded = args[0] == "bootstrap"
        return True, ""

    monkeypatch.setattr(launchd_cli.shutil, "which", lambda name: "/bin/launchctl")
    monkeypatch.setattr(launchd_cli, "_launchctl", fake_launchctl)

    for expected in ("installed launchd plist", "launchd plist already current"):
        ok, message = launchd_cli._install_launchd_autostart(
            settings, home=sandbox, force=True, host="127.0.0.1", port=5180, log_level="INFO"
        )
        assert ok, message
        assert expected in message
        assert changes == ["bootout", "bootstrap"]
        assert plist.with_suffix(".plist.bak").read_bytes() == previous
        assert plist.read_bytes() == current


def test_launchd_autostart_requires_force_for_different_plist(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    plist.parent.mkdir(parents=True)
    plist.write_text("<plist><dict>custom</dict></plist>", encoding="utf-8")

    monkeypatch.setattr(launchd_cli.shutil, "which", lambda name: "/bin/launchctl")

    ok, message = launchd_cli._install_launchd_autostart(
        settings,
        home=sandbox,
        force=False,
        host="127.0.0.1",
        port=5180,
        log_level="INFO",
    )

    assert ok is False
    assert "rerun with --force" in message
    assert "custom" in plist.read_text(encoding="utf-8")


def test_codex_mcp_doctor_accepts_bridge_entries_only() -> None:
    from stackos.host_mcp.bridge import resolve_bridge_command

    expected = " ".join(["stackos", *resolve_bridge_command(runtime="codex")])
    assert not doctor_cli._codex_mcp_line_is_bridge("stackos stdio -")
    assert doctor_cli._codex_mcp_line_is_bridge(expected)
    assert not doctor_cli._codex_mcp_line_is_bridge("stackos http://127.0.0.1:5180/mcp")
    assert not doctor_cli._codex_mcp_line_is_bridge(
        "stackos --url http://127.0.0.1:5180/mcp --bearer-token-env-var STACKOS_TOKEN"
    )


def test_claude_mcp_doctor_treats_legacy_json_as_advisory(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = sandbox / ".claude" / "mcp.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "stackos": {
                        "transport": "stdio",
                        "command": "python3",
                        "args": ["-m", "stackos", "mcp-bridge"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    empty_path = sandbox / "empty-bin"
    empty_path.mkdir()
    monkeypatch.setenv("PATH", str(empty_path))
    monkeypatch.setenv("STACKOS_CLAUDE_BIN", str(sandbox / "missing-claude"))

    ok, info = doctor_cli._check_claude_mcp_registered(sandbox)

    assert ok is False
    assert info["status"] == "absent"
    assert info["available"] is False
    assert info["advisory"] is True


def test_claude_mcp_doctor_surfaces_stale_cli_entry(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        claude_code_adapter.claude_mcp,
        "inspect",
        lambda **_: claude_mcp.ClaudeMcpResult(
            ok=False,
            status="stale",
            message="Claude Code has a StackOS MCP entry, but it is stale.",
            scope="project",
            transport="stdio",
            command=["python3", "-m", "stackos", "mcp-bridge"],
            repair="Run `stackos install --mcp-only` or desktop Repair.",
        ),
    )

    ok, info = doctor_cli._check_claude_mcp_registered(sandbox)

    assert ok is False
    assert info["status"] == "registered_stale"
    assert info["host_key"] == "claude-code"
    assert info["repair"] == "Run `stackos install --mcp-only` or desktop Repair."


def test_doctor_plain_output_reports_claude_absent_without_blocking(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = sandbox / ".local" / "state" / "stackos" / "seed.bin"
    seed.write_bytes(b"0" * 32)
    os.chmod(seed, 0o600)
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda host, port: True)
    monkeypatch.setattr(
        doctor_cli, "_check_credentials_decrypt", lambda settings, db_present: (True, [])
    )
    monkeypatch.setattr(
        doctor_cli, "_check_alembic_at_head", lambda settings, db_present: (True, None)
    )
    monkeypatch.setattr(doctor_cli, "_check_scheduler_jobs", lambda settings: (True, 4))
    monkeypatch.setattr(doctor_cli, "_check_browser_runtime", lambda: (True, {"repair": None}))
    monkeypatch.setattr(
        doctor_cli,
        "_check_browser_launcher",
        lambda home, settings: (True, {"status": "current", "repair": None}),
    )
    monkeypatch.setattr(
        doctor_cli,
        "_check_installed_assets",
        lambda home: (
            {
                "codex_skills_installed": True,
                "claude_skills_installed": True,
                "plugins_installed": True,
                "plugin_marketplace_registered": True,
                "stackos_plugin_skill_current": True,
            },
            {},
        ),
    )
    monkeypatch.setattr(
        doctor_cli,
        "_check_mcp_hosts",
        lambda home: (
            True,
            [
                {
                    "host_key": "codex",
                    "surface": "shared-config",
                    "status": "registered_current",
                    "message": "Codex StackOS MCP registration is healthy.",
                    "ok": True,
                    "available": True,
                    "advisory": False,
                    "blocking": False,
                    "needs_restart": False,
                    "command": [],
                    "config_path": None,
                    "repair": None,
                    "warnings": [],
                },
                {
                    "host_key": "claude-code",
                    "surface": "cli",
                    "status": "absent",
                    "message": "Claude Code CLI not found; skipping Claude MCP registration.",
                    "ok": True,
                    "available": False,
                    "advisory": True,
                    "blocking": False,
                    "needs_restart": False,
                    "command": [],
                    "config_path": None,
                    "repair": "Install Claude Code, then run desktop Repair.",
                    "warnings": [],
                },
            ],
        ),
    )
    monkeypatch.setattr(doctor_cli, "_check_launchd_plist", lambda home: (True, {}))
    monkeypatch.setattr(
        doctor_cli,
        "_check_provider_readiness",
        lambda settings, db_present: (True, {"status": "ready", "repair": None}),
    )

    result = CliRunner().invoke(app, ["doctor"], catch_exceptions=False)

    assert result.exit_code == 0, result.stdout
    assert "claude_mcp_registered: False" in result.stdout
    assert "Claude Code CLI not found" in result.stdout


def test_mcp_host_status_reports_connections_without_running_full_doctor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def check_hosts(home, *, include_models):
        assert include_models is True
        return (
            True,
            [
                {
                    "host_key": "codex",
                    "status": "registered_current",
                    "message": "Codex StackOS MCP registration is healthy.",
                    "ok": True,
                    "available": True,
                    "advisory": False,
                    "blocking": False,
                    "needs_restart": False,
                }
            ],
        )

    monkeypatch.setattr(doctor_cli, "_check_mcp_hosts", check_hosts)

    result = CliRunner().invoke(app, ["mcp-host-status", "--json"], catch_exceptions=False)

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["status"] == "ready"
    assert payload["hosts"][0]["host_key"] == "codex"


def test_doctor_exits_9_for_stale_claude_registration(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = sandbox / ".local" / "state" / "stackos" / "seed.bin"
    seed.write_bytes(b"0" * 32)
    os.chmod(seed, 0o600)
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda host, port: True)
    monkeypatch.setattr(
        doctor_cli, "_check_credentials_decrypt", lambda settings, db_present: (True, [])
    )
    monkeypatch.setattr(
        doctor_cli, "_check_alembic_at_head", lambda settings, db_present: (True, None)
    )
    monkeypatch.setattr(doctor_cli, "_check_scheduler_jobs", lambda settings: (True, 4))
    monkeypatch.setattr(doctor_cli, "_check_browser_runtime", lambda: (True, {"repair": None}))
    monkeypatch.setattr(
        doctor_cli,
        "_check_browser_launcher",
        lambda home, settings: (True, {"status": "current", "repair": None}),
    )
    monkeypatch.setattr(
        doctor_cli,
        "_check_installed_assets",
        lambda home: (
            {
                "codex_skills_installed": True,
                "claude_skills_installed": True,
                "plugins_installed": True,
                "plugin_marketplace_registered": True,
                "stackos_plugin_skill_current": True,
            },
            {},
        ),
    )
    monkeypatch.setattr(
        doctor_cli,
        "_check_mcp_hosts",
        lambda home: (
            False,
            [
                {
                    "host_key": "codex",
                    "surface": "shared-config",
                    "status": "registered_current",
                    "message": "Codex StackOS MCP registration is healthy.",
                    "ok": True,
                    "available": True,
                    "advisory": False,
                    "blocking": False,
                    "needs_restart": False,
                    "command": [],
                    "config_path": None,
                    "repair": None,
                    "warnings": [],
                },
                {
                    "host_key": "claude-code",
                    "surface": "cli",
                    "status": "registered_stale",
                    "message": "Claude Code has a StackOS MCP entry, but it is stale.",
                    "ok": False,
                    "available": True,
                    "advisory": False,
                    "blocking": True,
                    "needs_restart": False,
                    "command": [],
                    "config_path": None,
                    "repair": "Run `stackos install --mcp-only` or desktop Repair.",
                    "warnings": [],
                },
            ],
        ),
    )
    monkeypatch.setattr(doctor_cli, "_check_launchd_plist", lambda home: (True, {}))
    monkeypatch.setattr(
        doctor_cli,
        "_check_provider_readiness",
        lambda settings, db_present: (True, {"status": "ready", "repair": None}),
    )

    result = CliRunner().invoke(app, ["doctor"], catch_exceptions=False)

    assert result.exit_code == 9
    assert "claude-code MCP registration needs repair" in result.stdout


def test_doctor_redacts_secret_like_mcp_entries() -> None:
    assert (
        doctor_cli._redact_secretish_mcp_text("stackos --bearer-token-env-var STACKOS_TOKEN")
        == "<redacted: secret-like MCP entry>"
    )


def test_doctor_installation_skips_model_catalog_probes(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = sandbox / ".local" / "state" / "stackos" / "seed.bin"
    seed.write_bytes(b"0" * 32)
    os.chmod(seed, 0o600)
    observed_include_models: list[bool] = []

    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda host, port: True)
    monkeypatch.setattr(
        doctor_cli, "_check_credentials_decrypt", lambda settings, db_present: (True, [])
    )
    monkeypatch.setattr(
        doctor_cli, "_check_alembic_at_head", lambda settings, db_present: (True, None)
    )
    monkeypatch.setattr(doctor_cli, "_check_scheduler_jobs", lambda settings: (True, 4))
    monkeypatch.setattr(doctor_cli, "_check_browser_runtime", lambda: (True, {"repair": None}))
    monkeypatch.setattr(
        doctor_cli,
        "_check_browser_launcher",
        lambda home, settings: (True, {"status": "current", "repair": None}),
    )
    monkeypatch.setattr(
        doctor_cli,
        "_check_installed_assets",
        lambda home: (
            {
                "codex_skills_installed": True,
                "claude_skills_installed": True,
                "plugins_installed": True,
                "plugin_marketplace_registered": True,
                "stackos_plugin_skill_current": True,
            },
            {},
        ),
    )

    def fake_check_hosts(home: Path, *, include_models: bool = True):
        observed_include_models.append(include_models)
        return (
            True,
            [
                {
                    "host_key": "codex",
                    "surface": "shared-config",
                    "status": "registered_current",
                    "message": "Codex StackOS MCP registration is healthy.",
                    "ok": True,
                    "available": True,
                    "advisory": False,
                    "blocking": False,
                    "needs_restart": False,
                    "command": [],
                    "config_path": None,
                    "repair": None,
                    "warnings": [],
                    "installation_ok": True,
                }
            ],
        )

    monkeypatch.setattr(doctor_cli, "_check_mcp_hosts", fake_check_hosts)
    monkeypatch.setattr(doctor_cli, "_check_launchd_plist", lambda home: (True, {}))
    monkeypatch.setattr(
        doctor_cli,
        "_check_provider_readiness",
        lambda settings, db_present: (True, {"status": "ready", "repair": None}),
    )

    res_install = CliRunner().invoke(
        app, ["doctor", "--json", "--installation"], catch_exceptions=False
    )
    assert res_install.exit_code == 0, res_install.stdout
    res_full = CliRunner().invoke(app, ["doctor", "--json"], catch_exceptions=False)
    assert res_full.exit_code == 0, res_full.stdout
    assert observed_include_models == [False, True]


def test_cli_install_no_launchd_bootstrap_defers_load_and_validates_flags(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = CliRunner().invoke(app, ["install", "--no-launchd-bootstrap", "--skip-doctor"])
    assert bad.exit_code == 2
    assert "only valid with --launchd" in (bad.stderr if hasattr(bad, "stderr") else bad.output)

    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_text("<plist><dict>stale</dict></plist>", encoding="utf-8")
    events: list[str] = []

    monkeypatch.setattr(launchd_cli.shutil, "which", lambda _name: "/bin/launchctl")
    monkeypatch.setattr(launchd_cli, "_launchd_domain", lambda: "gui/501")
    monkeypatch.setattr(
        launchd_cli, "_launchd_bootout", lambda _p: events.append("bootout") or (True, "unloaded")
    )
    monkeypatch.setattr(
        launchd_cli,
        "_launchd_bootstrap",
        lambda _p: events.append("bootstrap") or (True, "loaded"),
    )

    ok_first, msg_first = launchd_cli._install_launchd_autostart(
        settings,
        home=sandbox,
        force=True,
        host="127.0.0.1",
        port=5180,
        log_level="INFO",
        bootstrap=False,
    )
    assert ok_first is True
    assert "launchd bootstrap deferred" in msg_first
    assert events == ["bootout"]

    ok_second, msg_second = launchd_cli._install_launchd_autostart(
        settings,
        home=sandbox,
        force=True,
        host="127.0.0.1",
        port=5180,
        log_level="INFO",
        bootstrap=False,
    )
    assert ok_second is True
    assert "already current" in msg_second and "launchd bootstrap deferred" in msg_second
    assert events == ["bootout"]

    # Exercise end-to-end CLI consumer (`stackos install --launchd --no-launchd-bootstrap`).
    plist.write_text("<plist><dict>stale-cli</dict></plist>", encoding="utf-8")
    events.clear()
    monkeypatch.setattr(installer, "detect_mode", lambda: "package")
    monkeypatch.setattr(
        upgrade_cli,
        "prepare_for_upgrade",
        lambda *_a, **_k: {"status": "quiescent-bootstrap", "fenced": False},
    )
    monkeypatch.setattr(
        installer,
        "ensure_browser_launcher",
        lambda **_k: (True, "launcher ready"),
    )
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda **_k: (True, ["codex ok"]),
    )
    cli_res = CliRunner().invoke(
        app,
        [
            "install",
            "--prepared-integrations",
            "--launchd",
            "--force",
            "--no-launchd-bootstrap",
            "--skip-doctor",
        ],
        catch_exceptions=False,
    )
    assert cli_res.exit_code == 0, cli_res.stdout
    assert "launchd bootstrap deferred" in cli_res.stdout
    assert events == ["bootout"]


def test_cli_install_prepared_integrations_reconciles_mcp_and_launcher_only(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conflict = CliRunner().invoke(
        app,
        ["install", "--prepared-integrations", "--mcp-only", "--skip-doctor"],
    )
    assert conflict.exit_code == 2

    called: list[str] = []
    monkeypatch.setattr(installer, "detect_mode", lambda: "package")
    monkeypatch.setattr(
        upgrade_cli,
        "prepare_for_upgrade",
        lambda *_a, **_k: pytest.fail("prepared-integrations must not run prepare_for_upgrade"),
    )
    monkeypatch.setattr(
        migrate_module,
        "upgrade_to_head",
        lambda *_a, **_k: pytest.fail("prepared-integrations must not run migrations"),
    )
    monkeypatch.setattr(
        installer,
        "copy_skills",
        lambda *_a, **_k: pytest.fail("prepared-integrations must not copy skills"),
    )
    monkeypatch.setattr(
        installer,
        "copy_plugins",
        lambda *_a, **_k: pytest.fail("prepared-integrations must not copy plugins"),
    )
    monkeypatch.setattr(
        installer,
        "ensure_browser_launcher",
        lambda **_k: called.append("launcher") or (True, "launcher ready"),
    )
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda **_k: called.append("mcp") or (True, ["codex ok"]),
    )

    res = CliRunner().invoke(
        app,
        ["install", "--prepared-integrations", "--skip-doctor"],
        catch_exceptions=False,
    )
    assert res.exit_code == 0, res.stdout
    assert called == ["launcher", "mcp"]


def test_prepared_integrations_require_live_launchd_owner(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = local_cli.get_settings()
    plist = launchd_cli._launchd_plist_path(sandbox)
    plist.parent.mkdir(parents=True)
    plist.write_bytes(
        launchd_cli._launchd_plist_content(
            settings, home=sandbox, host=settings.host, port=settings.port, log_level="INFO"
        )
    )
    settings.pid_path.write_text("123\n")
    calls: list[str] = []
    monkeypatch.setattr(installer, "ensure_browser_launcher", lambda **kw: (True, "ready"))
    monkeypatch.setattr(
        installer, "repair_mcp_hosts", lambda **kw: calls.append("repair") or (True, [])
    )
    args = ["install", "--prepared-integrations", "--require-launchd", "--skip-doctor"]
    for loaded, output in [
        (False, "Could not find service"),
        (True, f"program = {sys.executable}\nstate = running\npid = 456"),
        (True, "program = /old/python\nstate = running\npid = 123"),
    ]:
        monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda pair=(loaded, output): pair)
        result = CliRunner().invoke(app, args, catch_exceptions=False)
        assert result.exit_code == 3, result.output
        assert calls == []
    monkeypatch.setattr(
        launchd_cli,
        "_launchd_loaded",
        lambda: (True, f"\tprogram = {sys.executable}\n\tstate = running\n\tpid = 123"),
    )
    result = CliRunner().invoke(app, args, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert calls == ["repair"]


@pytest.mark.parametrize(
    ("os_name", "arch", "expected"),
    [
        ("Darwin", "arm64", True),
        ("Darwin", "x86_64", False),
        ("Linux", "x86_64", False),
        ("Linux", "aarch64", False),
    ],
)
def test_platform_supports_managed_browser(
    monkeypatch: pytest.MonkeyPatch, os_name: str, arch: str, expected: bool
) -> None:
    monkeypatch.setattr(installer.platform, "system", lambda: os_name)
    monkeypatch.setattr(installer.platform, "machine", lambda: arch)
    assert installer.platform_supports_managed_browser() is expected


@pytest.mark.parametrize("entry", ["restart", "finish-upgrade"])
def test_linux_install_doctor_and_upgrade_postflight_skip_managed_browser(
    sandbox: Path, install_postflight, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    from fastapi.testclient import TestClient

    from stackos.server import create_app

    del install_postflight
    monkeypatch.setattr(installer.platform, "system", lambda: "Linux")
    monkeypatch.setattr(installer.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(
        installer,
        "ensure_browser_runtime",
        lambda **kw: pytest.fail("Linux install must not provision managed Chromium"),
    )
    monkeypatch.setattr(
        doctor_cli,
        "_check_browser_runtime",
        lambda: (False, {"repair": "Chromium provisioning is available only for macOS arm64."}),
    )

    installed = CliRunner().invoke(app, ["install"])
    assert installed.exit_code == 0, installed.output
    assert "install complete" in installed.output

    strict_report = CliRunner().invoke(app, ["doctor", "--json"])
    assert strict_report.exit_code == 9, strict_report.output
    strict_payload = json.loads(strict_report.stdout)
    assert strict_payload["checks"]["browser_runtime_ready"] is False
    assert strict_payload["installation"] == {"ok": True, "code": 0}

    install_report = CliRunner().invoke(app, ["doctor", "--json", "--installation"])
    assert install_report.exit_code == 0, install_report.output

    settings = Settings()
    with TestClient(create_app(settings), base_url=f"http://127.0.0.1:{settings.port}") as api:
        api.headers["Authorization"] = f"Bearer {settings.token_path.read_text().strip()}"
        scheduler = api.app.state.scheduler
        scheduler.pause()

        def request(method, path, *, body=None, **kwargs):
            del kwargs
            response = api.request(method, path, json=body)
            assert response.status_code == 200, response.text
            return response.json()

        monkeypatch.setattr(upgrade_cli, "_api_request", request)
        status = upgrade_cli._call(settings, "upgradeStatus")
        target = status["runtime"]["running_identity"]
        upgrade_id = f"linux-postflight-{entry}"
        prepared = upgrade_cli._call(
            settings,
            "prepareUpgrade",
            {
                "upgrade_id": upgrade_id,
                "source_identity": target,
                "target_identity": target,
                "expected_revision": 0,
            },
        )["data"]
        assert prepared["status"] == "quiesced" and prepared["fenced"] is True
        scheduler.task_delivery_admission_id = f"linux-target-{entry}"
        monkeypatch.setattr(upgrade_cli, "prepare_for_upgrade", lambda *a, **k: prepared)
        monkeypatch.setattr(
            daemon_cli, "_launchd_plist_for_requested_context", lambda *a, **k: None
        )
        monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *a: ([], []))
        monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *a, **k: False)
        monkeypatch.setattr(
            daemon_processes, "_spawn_detached_daemon", lambda *a, **k: (True, "fixture started")
        )
        monkeypatch.setattr(upgrade_cli, "_daemon_health_ok", lambda *a: True)

        def doctor_process(command, **kwargs):
            del kwargs
            with monkeypatch.context() as probe:
                probe.setattr(daemon_processes, "_tcp_can_connect", lambda *a: True)
                report = CliRunner().invoke(app, command[3:])
            return subprocess.CompletedProcess(
                command, report.exit_code, report.stdout, report.stderr
            )

        class PreloadedDoctor:
            returncode = None

            def __init__(self, command, **kwargs):
                self.command, self.kwargs = command, kwargs

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def poll(self):
                return self.returncode

            def communicate(self, *, input, timeout):
                assert input == doctor_cli._DOCTOR_PERMIT and timeout == 90
                result = doctor_process(self.command, **self.kwargs)
                self.returncode = result.returncode
                return result.stdout, result.stderr

        with monkeypatch.context() as native:
            native.setattr(upgrade_cli.subprocess, "run", doctor_process)
            native.setattr(upgrade_cli.subprocess, "Popen", PreloadedDoctor)
            command = [entry] if entry == "restart" else [entry, "--upgrade-id", upgrade_id]
            result = CliRunner().invoke(app, command)
            assert result.exit_code == 0, result.output

        completed = upgrade_cli._call(settings, "upgradeStatus", {"upgrade_id": upgrade_id})
        assert completed["status"] == "continued" and completed["fenced"] is False
