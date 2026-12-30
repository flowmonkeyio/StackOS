"""Shared pytest fixtures, environment isolation, and CI-safe macOS Seatbelt probes.

App fixtures use disposable data/state dirs; tests of default paths provide
their own sandbox HOME or explicit settings.

When running inside a macOS Seatbelt agent sandbox (strictly gated on `darwin`,
no `CI`/`GITHUB_ACTIONS`, and `TPF_LLM_TOOL` or `STACKOS_ALLOW_SANDBOX_SKIPS=1`),
four one-time kernel capability probes skip only the exact enumerated tests that
require Seatbelt-blocked OS primitives (socket bind, `/bin/ps` setuid exec,
disposable macOS Keychain creation, or `/Applications/Claude.app` stat), never
masking failures in CI or normal developer terminals.
"""

from __future__ import annotations

import errno
import os
import socket
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stackos.config import Settings
from stackos.server import create_app

_SEATBELT_TAG_PREFIX = "[macos-seatbelt:"


def _seatbelt_skips_enabled() -> bool:
    """Enable Seatbelt capability skips strictly in local macOS agent sandboxes, never in CI."""
    return (
        sys.platform == "darwin"
        and not os.environ.get("CI")
        and not os.environ.get("GITHUB_ACTIONS")
        and bool(
            os.environ.get("TPF_LLM_TOOL") or os.environ.get("STACKOS_ALLOW_SANDBOX_SKIPS") == "1"
        )
    )


@lru_cache(maxsize=1)
def _socket_bind_blocked() -> bool:
    """Return True if macOS Seatbelt blocks loopback TCP or AF_UNIX socket bind (`EPERM`)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.EPERM:
            return True
    try:
        with tempfile.TemporaryDirectory() as tmp:
            unix_path = str(Path(tmp) / "probe.sock")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as usock:
                usock.bind(unix_path)
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.EPERM:
            return True
    return False


@lru_cache(maxsize=1)
def _ps_exec_blocked() -> bool:
    """Return True if macOS Seatbelt blocks spawning setuid `/bin/ps` (`EPERM`)."""
    try:
        subprocess.run(
            ["ps", "-p", str(os.getpid()), "-o", "lstart="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.EPERM:
            return True
    return False


@lru_cache(maxsize=1)
def _macos_keychain_blocked() -> bool:
    """Return True if macOS Seatbelt blocks disposable Keychain creation via `/usr/bin/security`."""
    try:
        with tempfile.TemporaryDirectory() as tmp:
            kc_path = str(Path(tmp) / "seatbelt-probe.keychain-db")
            create = subprocess.run(
                ["/usr/bin/security", "create-keychain", "-p", "probe-pass", kc_path],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if create.returncode != 0:
                return True
            add = subprocess.run(
                [
                    "/usr/bin/security",
                    "add-generic-password",
                    "-a",
                    "probe-acct",
                    "-s",
                    "stackos-seatbelt-probe",
                    "-w",
                    "secret",
                    "-U",
                    kc_path,
                ],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            subprocess.run(
                ["/usr/bin/security", "delete-keychain", kc_path],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return add.returncode != 0
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


@lru_cache(maxsize=1)
def _applications_stat_blocked() -> bool:
    """Return True if Python 3.12+ `Path.exists()` raises `PermissionError` on Claude.app."""
    try:
        Path("/Applications/Claude.app").exists()
        Path("/Applications/Claude Desktop.app").exists()
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM
    return False


_SEATBELT_PROBES: dict[str, tuple[Callable[[], bool], str]] = {
    "socket_bind": (
        _socket_bind_blocked,
        "macOS Seatbelt blocks loopback/AF_UNIX socket bind (EPERM)",
    ),
    "ps_exec": (
        _ps_exec_blocked,
        "macOS Seatbelt blocks setuid /bin/ps process-identity inspection (EPERM)",
    ),
    "macos_keychain": (
        _macos_keychain_blocked,
        "macOS Seatbelt blocks disposable Security.framework Keychain writes",
    ),
    "applications_stat": (
        _applications_stat_blocked,
        "macOS Seatbelt blocks stat() on /Applications/Claude.app (EPERM)",
    ),
}

# Explicit `(module_filename, test_function_name)` map so unexpected PermissionErrors
# in other unit tests are NEVER silently converted into skips.
_SEATBELT_TEST_SURFACE_MAP: dict[tuple[str, str], str] = {
    ("test_cli_daemon.py", "test_serve_writes_and_removes_pid_file"): "socket_bind",
    (
        "test_cli_daemon.py",
        "test_serve_duplicate_rejects_before_factory_and_preserves_incumbent",
    ): "socket_bind",
    (
        "test_cli_daemon.py",
        "test_serve_unavailable_family_only_falls_back_for_localhost",
    ): "socket_bind",
    (
        "test_bridge_persistence_timeout.py",
        "test_real_stalled_initialize_times_out_once_and_persists_after_process_exit",
    ): "socket_bind",
    (
        "test_bridge_response_budget.py",
        "test_oversized_reply_keeps_real_bridge_usable_without_replay",
    ): "socket_bind",
    (
        "test_browser_runtime.py",
        "test_real_ipc_validates_identity_serializes_commands_and_redacts_errors",
    ): "socket_bind",
    (
        "test_browser_runtime.py",
        "test_worker_deadline_cancels_batch_and_releases_session_without_retry",
    ): "socket_bind",
    (
        "test_browser_runtime.py",
        "test_legacy_reused_pid_is_not_an_owner_unless_identity_is_uncertain",
    ): "ps_exec",
    (
        "test_browser_runtime.py",
        "test_same_profile_start_race_launches_once_and_reuses_after_restart",
    ): "ps_exec",
    (
        "test_host_agent_cancellation.py",
        "test_recovered_identity_holds_surviving_child_without_signalling_it",
    ): "ps_exec",
    (
        "test_host_agent_cancellation.py",
        "test_spawn_receipt_failure_retires_its_actual_process",
    ): "ps_exec",
    (
        "test_claude_accounts.py",
        "test_select_uses_actual_disposable_native_keychain",
    ): "macos_keychain",
    (
        "test_claude_credentials.py",
        "test_disposable_native_keychain_round_trip",
    ): "macos_keychain",
    (
        "test_cli_install.py",
        "test_cli_install_mcp_only_registers_claude_with_fake_cli",
    ): "applications_stat",
    (
        "test_cli_install.py",
        "test_cli_uninstall_removes_integrations_and_preserves_state",
    ): "applications_stat",
}


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Skip only verified Seatbelt-blocked tests when running inside a local macOS sandbox."""
    if not _seatbelt_skips_enabled():
        return
    module_name = Path(str(item.fspath)).name
    orig_name = getattr(item, "originalname", None)
    base_test_name = orig_name if isinstance(orig_name, str) and orig_name else item.name
    surface: str | None = None
    if module_name == "test_cli_install.py" and "install_postflight" in getattr(
        item, "fixturenames", ()
    ):
        surface = "socket_bind"
    else:
        surface = _SEATBELT_TEST_SURFACE_MAP.get((module_name, base_test_name))
    if surface is None:
        return
    probe_fn, reason = _SEATBELT_PROBES[surface]
    if probe_fn():
        pytest.skip(f"{_SEATBELT_TAG_PREFIX}{surface}] {reason}")


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    """Surface an explicit xdist-safe breakdown of any macOS Seatbelt skips."""
    skipped_reports = terminalreporter.stats.get("skipped", [])
    counts: Counter[str] = Counter()
    for report in skipped_reports:
        repr_text = str(getattr(report, "longrepr", ""))
        idx = repr_text.find(_SEATBELT_TAG_PREFIX)
        if idx != -1:
            end_idx = repr_text.find("]", idx)
            if end_idx != -1:
                surface = repr_text[idx + len(_SEATBELT_TAG_PREFIX) : end_idx]
                counts[surface] += 1
    if counts:
        total = sum(counts.values())
        breakdown = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        terminalreporter.write_line(
            f"macOS Seatbelt sandbox: skipped {total} OS-restricted test(s) ({breakdown})"
        )


@pytest.fixture(autouse=True)
def _isolate_service_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear installed settings and XDG overrides before test fixtures apply explicit paths."""
    for key in (
        "STACKOS_CONFIG_DIR",
        "STACKOS_DATA_DIR",
        "STACKOS_HOST",
        "STACKOS_LOG_LEVEL",
        "STACKOS_PACKAGED_CLI",
        "STACKOS_PORT",
        "STACKOS_REPOS_FILE",
        "STACKOS_STATE_DIR",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Build a Settings pointed at tmp dirs so tests don't touch real paths."""
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    return Settings(
        host="127.0.0.1",
        port=5180,
        data_dir=data_dir,
        state_dir=state_dir,
    )


@pytest.fixture
def app(settings: Settings):  # type: ignore[no-untyped-def]
    """Build a FastAPI app bound to the isolated settings fixture."""
    return create_app(settings)


@pytest.fixture
def auth_token(settings: Settings) -> str:
    """Return the bearer token written to the isolated state dir at app build."""
    return settings.token_path.read_text(encoding="utf-8").strip()


@pytest.fixture
def client(app) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    """TestClient with lifespan enabled so startup/shutdown actually run.

    `base_url` is set to a loopback address so the `Host:` header host-check
    middleware accepts the synthetic requests; the integration test
    `test_host_header_check_rejects_non_loopback` overrides per-request.
    """
    with TestClient(app, base_url="http://127.0.0.1:5180") as c:
        yield c
