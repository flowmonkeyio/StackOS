"""Codex MCP lifecycle adapter."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, TypedDict

from stackos.host_mcp import subscription_native
from stackos.host_mcp.adapters.codex_accounts import CodexAccounts
from stackos.host_mcp.agent_execution import InvocationCancelled, ManagedProcessControl
from stackos.host_mcp.bridge import (
    MCP_SERVER_NAME,
    WORKSPACE_ROOT_ENV,
    _bridge_context,
    command_from_output_row,
    command_line_mentions,
    command_matches,
    is_stackos_bridge_command,
    output_row_matches_server,
    resolve_bridge_command,
    token_preflight,
)
from stackos.host_mcp.discovery import (
    CONTROLLER_SECRET_ENV_KEYS,
    iter_cli_bins,
    subprocess_env_for_cli,
    unattended_env,
)
from stackos.host_mcp.result import (
    AgentRunResult,
    AgentSandbox,
    HostMcpResult,
    looks_secretish,
    usage_snapshot,
    validate_agent_result,
)
from stackos.host_mcp.toml_config import read_mcp_config_ref

HOST_KEY = "codex"
SURFACE = "shared-config"
CODEX_BIN_ENV = "STACKOS_CODEX_BIN"
COMMON_CODEX_CLI_CANDIDATES = (
    "~/.local/bin/codex",
    "~/bin/codex",
    "~/.npm-global/bin/codex",
    "~/.volta/bin/codex",
    "~/.asdf/shims/codex",
    "~/.local/share/mise/shims/codex",
    "~/.nvm/versions/node/*/bin/codex",
    "~/.local/share/fnm/node-versions/*/installation/bin/codex",
    "~/Library/Application Support/fnm/node-versions/*/installation/bin/codex",
    "/opt/homebrew/bin/codex",
    "/usr/local/bin/codex",
)
MACOS_CHATGPT_BUNDLE_CANDIDATES = (
    "/Applications/ChatGPT.app/Contents/Resources/codex",
    "~/Applications/ChatGPT.app/Contents/Resources/codex",
)
MACOS_CODEX_APP_BUNDLE_CANDIDATES = (
    "/Applications/Codex.app/Contents/Resources/codex",
    "~/Applications/Codex.app/Contents/Resources/codex",
)


class _StreamOptions(TypedDict, total=False):
    pass_fds: tuple[int, ...]
    process_control: ManagedProcessControl


def read_inherited_effort(
    project_dir: Path, models: set[str]
) -> tuple[str, dict[str, set[str]]] | None:
    """Read only the effective effort and unambiguous native choices for this handoff."""
    from stackos.host_mcp.adapters.codex_definition import NATIVE_REASONING_EFFORTS

    binary = _select_codex_bin()
    if not binary:
        return None
    responses = subscription_native.read_rpc(
        binary,
        ["app-server", "--listen", "stdio://"],
        [
            ("initialize", {"clientInfo": {"name": "stackos_delivery", "version": "1"}}),
            ("config/read", {"cwd": str(project_dir), "includeLayers": False}),
            ("model/list", {"includeHidden": True, "limit": 100}),
        ],
    )
    config = subscription_native.rpc_result(responses, 1).get("config")
    rows = subscription_native.rpc_result(responses, 2).get("data")
    effort = config.get("model_reasoning_effort") if isinstance(config, dict) else None
    if effort not in NATIVE_REASONING_EFFORTS or not isinstance(rows, list):
        return None
    supported = {}
    for model in models:
        matches = [row for row in rows if isinstance(row, dict) and row.get("model") == model]
        if len(matches) != 1:
            continue
        choices = matches[0].get("supportedReasoningEfforts")
        if not isinstance(choices, list) or not choices:
            continue
        if all(
            isinstance(choice, dict) and choice.get("reasoningEffort") in NATIVE_REASONING_EFFORTS
            for choice in choices
        ):
            supported[model] = {choice["reasoningEffort"] for choice in choices}
    return effort, supported


def run_agent(
    project_dir: Path,
    instructions: str,
    prompt: str,
    output_schema: dict[str, Any],
    *,
    sandbox: AgentSandbox = "workspace-write",
    model: str | None = None,
    provider: str | None = None,
    profile: str | None = None,
    resume_thread_id: str | None = None,
    on_session: Callable[[str], None] | None = None,
    mcp_config_ref: dict[str, str] | None = None,
    native_settings: dict[str, Any] | None = None,
    process_control: ManagedProcessControl | None = None,
    unattended: bool = False,
) -> AgentRunResult:
    """Run supplied instructions in a new or explicitly selected native thread."""
    if not instructions.strip():
        return AgentRunResult(None, error="Project-agent instructions must not be empty.")

    sandbox = native_agent_sandbox(sandbox, native_settings or {})
    publication_root = process_control.publication_root if process_control else None
    fenced = publication_root is not None or unattended
    codex_bin = _select_codex_bin(unattended=sandbox) if fenced else _select_codex_bin()
    if codex_bin is None:
        if fenced:
            required = "--approve-for-me" if sandbox == "workspace-write" else "--sandbox"
            return AgentRunResult(
                None,
                error=f"No usable Codex CLI supports direct sandbox commands and exec {required}. "
                "Check the installed CLI and STACKOS_CODEX_BIN.",
            )
        return AgentRunResult(None, error="No usable Codex CLI was found by host discovery.")
    try:
        if unattended and mcp_config_ref is not None:
            raise ValueError("An unattended run cannot have an MCP route.")
        overrides = [
            *(
                task_mcp_overrides(project_dir, mcp_config_ref, codex_bin=codex_bin)[1]
                if mcp_config_ref is not None
                else []
            ),
            *native_agent_overrides(native_settings or {}),
        ]
        env = subprocess_env_for_cli(codex_bin)
        if fenced:
            if publication_root is not None and process_control is not None:
                if publication_root.resolve() != project_dir:
                    raise ValueError("Codex publication controls target another directory")
                # Probes and spawn independently fence the original environment, exactly once.
                env[WORKSPACE_ROOT_ENV] = str(project_dir)
                probe_env = process_control.launch_env(env)
            else:
                env = probe_env = unattended_env(env, project_dir)
            overrides = isolated_mcp_overrides(
                project_dir, codex_bin, overrides, env=probe_env, keep_stackos=not unattended
            )
            _require_shell_env(project_dir, codex_bin, probe_env, overrides)
    except ValueError as error:
        return AgentRunResult(None, error=str(error))
    return _exec_agent(
        codex_bin,
        project_dir,
        instructions,
        prompt,
        output_schema,
        sandbox=sandbox,
        model=model,
        provider=provider,
        overrides=overrides,
        resume_thread_id=resume_thread_id,
        on_session=on_session,
        process_control=process_control,
        env=env,
        inherited=(),
        private_diagnostics=mcp_config_ref is not None or publication_root is not None,
    )


def _exec_agent(
    codex_bin: str,
    project_dir: Path,
    instructions: str,
    prompt: str,
    output_schema: dict[str, Any],
    *,
    sandbox: AgentSandbox,
    model: str | None,
    provider: str | None,
    overrides: list[str],
    resume_thread_id: str | None,
    on_session: Callable[[str], None] | None,
    process_control: ManagedProcessControl | None,
    env: dict[str, str],
    inherited: tuple[int, ...],
    private_diagnostics: bool,
) -> AgentRunResult:
    with TemporaryDirectory(prefix="stackos-agent-") as temporary:
        schema_path = Path(temporary) / "schema.json"
        result_path = Path(temporary) / "result.json"
        schema_path.write_text(json.dumps(output_schema), encoding="utf-8")
        command = [
            codex_bin,
            "exec",
            "--json",
            "--skip-git-repo-check",
            "--cd",
            str(project_dir),
            *overrides,
            *(["--model", model] if model is not None else []),
            *(["-c", f"model_provider={json.dumps(provider)}"] if provider is not None else []),
            *(
                ["--approve-for-me"]
                if sandbox == "workspace-write"
                else [
                    "--sandbox",
                    "read-only",
                    "-c",
                    'approval_policy="on-request"',
                    "-c",
                    'approvals_reviewer="auto_review"',
                ]
            ),
            "--output-schema",
            str(schema_path),
            "-o",
            str(result_path),
            "-c",
            f"developer_instructions={json.dumps(instructions, ensure_ascii=False)}",
            *(["resume", resume_thread_id] if resume_thread_id is not None else []),
            "-",
        ]
        from stackos.host_mcp.progress import CodexStreamError, run_codex_process

        process = None
        thread_id = None
        execution_error = None
        routed_execution_error = None
        managed_cancellation = False

        def record_session(session_id: str) -> None:
            nonlocal thread_id
            thread_id = session_id
            if on_session is not None:
                on_session(session_id)

        try:
            if on_session is not None or process_control is not None:
                streaming: _StreamOptions = {"pass_fds": inherited}
                if process_control is not None:
                    streaming["process_control"] = process_control
                process = run_codex_process(
                    command,
                    input=prompt,
                    cwd=project_dir,
                    env=env,
                    on_session=record_session,
                    **streaming,
                )
            else:
                process = subprocess.run(
                    command,
                    input=prompt,
                    cwd=project_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                    pass_fds=inherited,
                )
        except CodexStreamError as exc:
            process = exc.process
            execution_error = str(exc)
            routed_execution_error = (
                "Codex task-routed stream failed; inspect native host diagnostics."
            )
        except InvocationCancelled as exc:
            managed_cancellation = True
            execution_error = f"Codex process failed (InvocationCancelled): {exc}"
            routed_execution_error = "Codex task-routed invocation cancelled before launch."
        except (OSError, UnicodeError) as exc:
            execution_error = f"Codex process failed ({type(exc).__name__}): {exc}"
            routed_execution_error = (
                "Codex task-routed process failed; inspect native host diagnostics."
            )
        exit_code = process.returncode if process is not None else None
        stdout = process.stdout if process is not None else ""
        stderr = process.stderr if process is not None else ""
        native_error = None
        terminal_error = None
        turn_completed = False
        usage = None
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "thread.started":
                thread_id = event.get("thread_id")
            if isinstance(event, dict) and event.get("type") == "turn.completed":
                turn_completed = True
                # Codex reports recoverable stream interruptions as error events.
                # A later completion clears those, but never a terminal turn failure.
                native_error = None
                counters = event.get("usage")
                # Native exec emits the thread's cumulative total (verified in
                # 0.167.0 usage_from_last_total), including on resume. Cached
                # input and reasoning output are already included subsets.
                usage = (
                    usage_snapshot(
                        "codex.turn",
                        "session",
                        counters.get("input_tokens"),
                        counters.get("output_tokens"),
                        cache_read=counters.get("cached_input_tokens"),
                        cache_write=counters.get("cache_write_input_tokens"),
                        reasoning=counters.get("reasoning_output_tokens"),
                    )
                    if isinstance(counters, dict)
                    else None
                )
            if isinstance(event, dict) and event.get("type") == "error":
                native_error = str(event.get("error") or event.get("message") or "Codex failed.")
            if isinstance(event, dict) and event.get("type") == "turn.failed":
                terminal_error = str(event.get("error") or event.get("message") or "Codex failed.")
        # A signal or missing final alone is not cancellation. Stream/process/turn
        # failures remain primary even if their cleanup stopped the process.
        managed_cancellation = managed_cancellation or (
            execution_error is None
            and terminal_error is None
            and native_error is None
            and process_control is not None
            and process_control.cancelled.is_set()
            # A completed native turn may race a request to retire its handle.
            # Preserve that result; the controller's explicit abort fence still
            # owns acceptance, while account switching must not replay the turn.
            and not (process_control.account_switch and exit_code == 0 and turn_completed)
        )
        execution_error = (
            execution_error
            or terminal_error
            or native_error
            or (
                stderr.strip() or stdout.strip() or "Codex exited unsuccessfully."
                if exit_code != 0
                else None
            )
        )
        if managed_cancellation and routed_execution_error is None:
            execution_error = "Codex invocation cancelled by managed process control."
        if private_diagnostics:
            if routed_execution_error is not None:
                # Stream failure cleanup may set cancelled; retain the initiating failure.
                execution_error = routed_execution_error
            elif managed_cancellation:
                execution_error = (
                    "Codex task-routed invocation cancelled by managed process control."
                )
            elif execution_error:
                execution_error = (
                    "Codex task-routed execution failed; inspect native host diagnostics."
                )
        routed_result_error = "Invalid Codex task-routed result; inspect native host diagnostics."
        # The primary final can still contain useful facts after native failure.
        # Retaining it never overrides the process/transport success boundary.
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
            if not isinstance(result, dict):
                raise ValueError("expected a JSON object")
        except (OSError, ValueError) as exc:
            if managed_cancellation and isinstance(exc, FileNotFoundError):
                # No final is expected after a positively identified cancellation.
                # Keep the native cause/exit/usage; this remains an unsuccessful call.
                return AgentRunResult(
                    exit_code,
                    thread_id=thread_id,
                    usage=usage,
                    error=execution_error,
                )
            if private_diagnostics:
                return AgentRunResult(
                    exit_code,
                    thread_id=thread_id,
                    usage=usage,
                    error=(
                        f"{execution_error}\n{routed_result_error}"
                        if execution_error
                        else routed_result_error
                    ),
                )
            detail = f"Invalid Codex result: {exc}"
            native_detail = execution_error or stderr.strip() or stdout.strip()
            return AgentRunResult(
                exit_code,
                thread_id=thread_id,
                usage=usage,
                error=f"{native_detail}\n{detail}" if native_detail else detail,
            )
        validated = validate_agent_result(
            AgentRunResult(
                exit_code,
                thread_id=thread_id,
                result=result,
                usage=usage,
                error=execution_error,
            ),
            output_schema,
            "Codex",
        )
        if private_diagnostics and validated.result is None:
            # Schema errors can echo private final values just like JSON-read errors.
            return replace(
                validated,
                error=(
                    f"{execution_error}\n{routed_result_error}"
                    if execution_error
                    else routed_result_error
                ),
            )
        return validated


def native_agent_sandbox(sandbox: AgentSandbox, settings: dict[str, Any]) -> AgentSandbox:
    """A validated source pin can narrow the caller's sandbox, never broaden it."""
    return "read-only" if settings.get("sandbox_mode") == "read-only" else sandbox


def native_agent_overrides(settings: dict[str, Any]) -> list[str]:
    """Map only the supported definition options; authority stays with the host."""
    import tomlkit

    from stackos.host_mcp.adapters.codex_definition import AgentFields, unsupported_settings

    try:
        fields = AgentFields.model_validate(
            {
                "name": "selection",
                "description": "selection",
                "developer_instructions": "selection",
                **settings,
            }
        )
        unsupported = unsupported_settings(fields, settings)
        allowed = {
            "model_reasoning_effort",
            "model_reasoning_summary",
            "model_verbosity",
            "sandbox_mode",
            "features",
            "skills",
        }
        if set(settings) - allowed or unsupported:
            raise ValueError("unsupported native project settings")
    except (ValueError, TypeError):
        raise ValueError(
            "Unsupported native project settings; use supported reduction-only options"
        ) from None

    overrides = []

    def literal(value):
        if isinstance(value, dict):
            table = tomlkit.inline_table()
            for key, item in value.items():
                table[key] = item
            return table.as_string()
        if isinstance(value, list):
            return "[" + ", ".join(literal(item) for item in value) + "]"
        return tomlkit.item(value).as_string()

    def append(key, value):
        if isinstance(value, dict):
            for child, item in value.items():
                append(f"{key}.{child}", item)
        else:
            overrides.extend(["-c", f"{key}={literal(value)}"])

    for key, value in settings.items():
        if value is None:
            raise ValueError("Native project settings cannot contain explicit null")
        # Sandbox is applied through the effective command mode, not an earlier
        # -c override that --approve-for-me could overwrite with workspace-write.
        if key != "sandbox_mode":
            append(key, value)
    return overrides


_MCP_NAME = re.compile(r"[A-Za-z0-9_-]+\Z")


def isolated_mcp_overrides(
    project_dir: Path,
    codex_bin: str,
    base_overrides: Sequence[str] = (),
    *,
    env: dict[str, str] | None = None,
    keep_stackos: bool = False,
) -> list[str]:
    """Disable unrelated servers and verify effective settings before native launch.

    Native configuration layers are merged, so an empty mcp_servers table changes nothing.
    Plugin and app servers cannot be named in an override, so both `--disable` and `-c` layers
    turn those features off after native_agent_overrides.
    """
    overrides = [
        *base_overrides,
        "--disable",
        "plugins",
        "--disable",
        "apps",
        "-c",
        "features.plugins=false",
        "-c",
        "features.apps=false",
    ]
    names: list[str] = []
    for verify in (False, True):
        arguments = [*overrides, "--cd", str(project_dir), "mcp", "list", "--json"]
        result = _run_codex(codex_bin, arguments, cwd=project_dir, env=env)
        try:
            rows = json.loads(result.stdout)
            if result.returncode or not isinstance(rows, list):
                raise ValueError
            names = []
            for row in rows:
                name = row["name"]
                if not isinstance(name, str) or not name or not isinstance(row["enabled"], bool):
                    raise ValueError
                if row["enabled"] and not (keep_stackos and name == MCP_SERVER_NAME):
                    names.append(name)
        except (ValueError, TypeError, KeyError):
            raise ValueError(
                "Codex did not list its MCP servers, so none can be ruled out"
            ) from None
        if keep_stackos:
            route = _workspace_route(project_dir, rows, require_pins=verify)
            if not verify:
                overrides += route
        if verify:
            break
        if not names and not keep_stackos:
            return overrides
        if bad := next((n for n in names if not _MCP_NAME.fullmatch(n)), None):
            raise ValueError(f"Codex MCP server {bad!r} cannot be switched off on the command line")
        overrides += [arg for n in names for arg in ("-c", f"mcp_servers.{n}.enabled=false")]
    if names:
        raise ValueError(f"Codex keeps these MCP servers on: {', '.join(names)}")
    return overrides


def _workspace_route(root: Path, rows: list[dict[str, Any]], *, require_pins: bool) -> list[str]:
    """Verify the effective StackOS bridge and pin it to this checkout."""
    try:
        (row,) = (r for r in rows if r["name"] == MCP_SERVER_NAME)
        server = row["transport"]
        if row["enabled"] is not True or server["type"] != "stdio":
            raise ValueError
        command = [server["command"], *server["args"]]
        actual = _bridge_context(command)
        expected = _bridge_context(resolve_bridge_command(runtime=HOST_KEY))
        if not actual or not expected:
            raise ValueError
        settings = actual[1]
        server_env = server.get("env") or {}
        pins = (server.get("cwd"), server_env.get(WORKSPACE_ROOT_ENV))
        if require_pins and pins != (str(root), str(root)):
            raise ValueError
        if any(
            value is not None and (not Path(value).is_absolute() or Path(value).resolve() != root)
            for value in (settings["--workspace-root"], *pins)
        ):
            raise ValueError
        for key in ("--runtime", "--host", "--port", "--data-dir", "--state-dir"):
            var = "STACKOS_" + key[2:].replace("-", "_").upper()
            if (
                settings[key] != expected[1][key]
                or server_env.get(var, settings[key]) != settings[key]
            ):
                raise ValueError
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError):
        raise ValueError(
            "Codex requires an enabled StackOS bridge for the selected worktree and daemon"
        ) from None
    return [
        "-c",
        f"mcp_servers.{MCP_SERVER_NAME}.cwd={json.dumps(str(root))}",
        "-c",
        f"mcp_servers.{MCP_SERVER_NAME}.env.{WORKSPACE_ROOT_ENV}={json.dumps(str(root))}",
    ]


def _require_shell_env(
    project_dir: Path, codex_bin: str, env: dict[str, str], overrides: Sequence[str] = ()
) -> None:
    """Refuse a shell_environment_policy that hides the push and sign-in limits.

    `codex sandbox --cd` requires `--permission-profile` in 0.180.0; `cwd` selects the project
    config stack while `overrides` layers the effective flags onto the sandboxed probe.
    """
    root = project_dir.resolve()
    shown = _run_codex(codex_bin, ["sandbox", *overrides, "--", "/usr/bin/env"], cwd=root, env=env)
    if shown.returncode:
        raise ValueError(f"Codex cannot run a sandboxed command: {shown.stderr.strip()[-300:]}")
    names = ("GH_CONFIG_DIR", "GLAB_CONFIG_DIR", "GIT_CONFIG_PARAMETERS")
    lines = set(shown.stdout.splitlines())
    if any(line.partition("=")[0].upper() in CONTROLLER_SECRET_ENV_KEYS for line in lines):
        raise ValueError("Codex shell_environment_policy restored controller credentials")
    if missing := [name for name in names if f"{name}={env[name]}" not in lines]:
        raise ValueError(
            f"Codex does not pass {', '.join(missing)} to its commands, so pushes could not be "
            "refused. Review shell_environment_policy in the Codex configuration."
        )


def task_mcp_overrides(
    project_dir: Path, reference: dict[str, str], *, codex_bin: str | None = None
) -> tuple[dict[str, str], list[str]]:
    """Serialize only route leaves over the selected host's effective servers."""
    import tomlkit

    identity, routes = read_mcp_config_ref(reference)
    binary = codex_bin or _select_codex_bin()
    if binary is None:
        raise ValueError("No usable Codex CLI was found by host discovery.")
    result = _run_codex(
        binary, ["--cd", str(project_dir), "mcp", "list", "--json"], cwd=project_dir
    )
    try:
        rows = json.loads(result.stdout)
        if result.returncode or not isinstance(rows, list):
            raise ValueError
        existing = {row["name"]: row["transport"] for row in rows}
        if any(
            name not in existing
            or existing[name].get("type") != "stdio"
            or not existing[name].get("command")
            for name in routes
        ):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("Task MCP routes require existing native stdio servers") from None
    overrides = []
    for name, route in sorted(routes.items()):
        for field, value in sorted(route.items()):
            leaves = value.items() if field == "env" else [(None, value)]
            for key, leaf in leaves:
                # Native -c splits the key on dots; quotes become literal key
                # characters. Names/env keys were validated as bare identifiers.
                suffix = f".{key}" if key is not None else ""
                overrides.extend(
                    ["-c", f"mcp_servers.{name}.{field}{suffix}={tomlkit.item(leaf).as_string()}"]
                )
    return identity, overrides


def inspect(home: Path, *, server_name: str = MCP_SERVER_NAME) -> HostMcpResult:
    del home
    candidates = (
        _iter_codex_bins()
        if resolve_codex_bins is _DEFAULT_RESOLVE_CODEX_BINS
        else resolve_codex_bins()
    )
    command: list[str] | None = None
    unsupported: HostMcpResult | None = None
    found_any = False
    for codex_bin in candidates:
        found_any = True
        if command is None:
            command = resolve_bridge_command(runtime=HOST_KEY)
        result = replace(_inspect_with_bin(codex_bin, command, server_name), _cli=(codex_bin, None))
        if result.status != "unsupported_host_version":
            return result
        unsupported = result
    return unsupported if found_any and unsupported is not None else _absent()


def _inspect_with_bin(
    codex_bin: str,
    command: Sequence[str],
    server_name: str,
) -> HostMcpResult:
    details = _run_codex(codex_bin, ["mcp", "get", server_name, "--json"])
    if details.returncode == 0:
        details_result = _json_details_result(details.stdout, command, server_name)
        if details_result is not None:
            return details_result
    listed = _run_codex(codex_bin, ["mcp", "list"])
    if listed.returncode != 0:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="unsupported_host_version",
            message="Codex MCP status could not be inspected.",
            ok=False,
            available=True,
            blocking=True,
            repair="Check `codex mcp --help`, then rerun `stackos install --mcp-only`.",
        )
    rows = _stackos_rows(listed.stdout, server_name)
    if not rows:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="available_unregistered",
            message="StackOS is not registered with Codex.",
            ok=False,
            available=True,
            blocking=True,
            repair="Run `stackos install --mcp-only` or desktop Repair.",
        )
    if any(looks_secretish(row) for row in rows):
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_unsafe",
            message="Codex has a StackOS MCP entry that appears to contain secret material.",
            ok=False,
            available=True,
            blocking=True,
            repair="Run `stackos install --mcp-only` or desktop Repair.",
            warnings=["unsafe Codex MCP entry redacted"],
            selected=True,
            managed=False,
        )
    bridge_rows = [row for row in rows if _line_is_bridge(row, command, server_name)]
    if bridge_rows:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_current",
            message="Codex StackOS MCP registration is healthy.",
            ok=True,
            available=True,
            command=list(command),
            selected=True,
            managed=True,
        )
    managed_rows = [row for row in rows if _line_is_managed_bridge(row)]
    if not managed_rows:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_unmanaged",
            message="Codex has an MCP entry named stackos that StackOS does not own.",
            ok=False,
            available=True,
            blocking=True,
            repair="Review the existing Codex MCP entry; StackOS left it unchanged.",
            warnings=["unmanaged Codex MCP entry redacted"],
            selected=True,
            managed=False,
        )
    return HostMcpResult(
        host_key=HOST_KEY,
        surface=SURFACE,
        status="registered_stale",
        message="Codex has a StackOS MCP entry, but it is not the local stdio bridge.",
        ok=False,
        available=True,
        blocking=True,
        repair="Run `stackos install --mcp-only` or desktop Repair.",
        warnings=["stale Codex MCP entry redacted"],
        selected=True,
        managed=True,
    )


def register(
    home: Path,
    *,
    server_name: str = MCP_SERVER_NAME,
    force: bool = False,
) -> HostMcpResult:
    current = inspect(home, server_name=server_name)
    if current.status == "absent":
        return current
    codex_bin = current._cli[0] if current._cli else _select_codex_bin()
    if codex_bin is None:
        return _absent()
    token_error = token_preflight(home)
    if token_error:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="token_missing",
            message=token_error,
            ok=False,
            available=True,
            blocking=True,
            repair="Run `stackos install` or desktop Repair before registering Codex MCP.",
        )

    if current.ok and not force:
        command = resolve_bridge_command(runtime=HOST_KEY)
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_current",
            message=f"MCP '{server_name}' already registered with Codex CLI",
            ok=True,
            available=True,
            command=command,
            selected=True,
            managed=True,
        )
    if current.selected and not current.managed:
        return current
    replaces_current_entry = current.status == "registered_stale" or (
        current.status == "registered_current" and force
    )
    if replaces_current_entry:
        removed = _run_codex(codex_bin, ["mcp", "remove", server_name])
        if removed.returncode != 0:
            return HostMcpResult(
                host_key=HOST_KEY,
                surface=SURFACE,
                status="remove_failed",
                message="Codex MCP registration failed while removing the stale entry.",
                ok=False,
                available=True,
                blocking=True,
                repair=f"Run `codex mcp remove {server_name}`, then rerun StackOS Repair.",
            )
    if not replaces_current_entry and current.status != "available_unregistered":
        return current
    command = resolve_bridge_command(runtime=HOST_KEY)
    added = _run_codex(codex_bin, ["mcp", "add", server_name, "--", *command])
    if added.returncode != 0:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="register_failed",
            message="Codex MCP registration failed.",
            ok=False,
            available=True,
            blocking=True,
            repair="Check `codex mcp add --help`, then rerun `stackos install --mcp-only`.",
        )
    return HostMcpResult(
        host_key=HOST_KEY,
        surface=SURFACE,
        status="registered",
        message=f"Registered MCP '{server_name}' with Codex.",
        ok=True,
        available=True,
        command=command,
        selected=True,
        managed=True,
    )


def remove(home: Path, *, server_name: str = MCP_SERVER_NAME) -> HostMcpResult:
    codex_bin = _select_codex_bin()
    if codex_bin is None:
        return _absent(message="Codex was not detected; skipped StackOS MCP removal.")
    current = inspect(home, server_name=server_name)
    if current.status in {"available_unregistered", "absent", "removed"}:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="removed",
            message=f"MCP '{server_name}' not registered with Codex; nothing to remove.",
            ok=True,
            available=True,
        )
    if not current.managed:
        return current
    removed = _run_codex(codex_bin, ["mcp", "remove", server_name])
    if removed.returncode != 0:
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="remove_failed",
            message="Codex MCP removal failed.",
            ok=False,
            available=True,
            blocking=True,
            repair=f"Run `codex mcp remove {server_name}` and retry uninstall.",
        )
    return HostMcpResult(
        host_key=HOST_KEY,
        surface=SURFACE,
        status="removed",
        message=f"Unregistered MCP '{server_name}' from Codex.",
        ok=True,
        available=True,
    )


def _absent(
    message: str = "Codex was not detected; skipped StackOS MCP registration.",
) -> HostMcpResult:
    return HostMcpResult(
        host_key=HOST_KEY,
        surface=SURFACE,
        status="absent",
        message=message,
        ok=True,
        available=False,
        advisory=True,
        repair="Install Codex, then run `stackos install --mcp-only` or desktop Repair.",
    )


def _iter_codex_bins(codex_bin: str | None = None) -> Iterator[str]:
    return iter_cli_bins(
        "codex",
        explicit=codex_bin,
        env_var=CODEX_BIN_ENV,
        common_candidates=COMMON_CODEX_CLI_CANDIDATES,
        app_bundle_candidates=(
            MACOS_CHATGPT_BUNDLE_CANDIDATES + MACOS_CODEX_APP_BUNDLE_CANDIDATES
            if sys.platform == "darwin"
            else ()
        ),
    )


def resolve_codex_bin(codex_bin: str | None = None) -> str | None:
    if resolve_codex_bins is _DEFAULT_RESOLVE_CODEX_BINS:
        return next(_iter_codex_bins(codex_bin), None)
    candidates = resolve_codex_bins(codex_bin)
    return candidates[0] if candidates else None


accounts = CodexAccounts(resolve_codex_bin)


def resolve_codex_bins(codex_bin: str | None = None) -> list[str]:
    return list(_iter_codex_bins(codex_bin))


_DEFAULT_RESOLVE_CODEX_BINS = resolve_codex_bins


def unattended_cli(sandbox: AgentSandbox, live: bool = False) -> str | None:
    """Only live discovery probes MCP. Launch verifies the actual project sandbox."""
    return _select_codex_bin(unattended=sandbox, check_mcp=live)


def _select_codex_bin(
    *, unattended: AgentSandbox | None = None, check_mcp: bool = True
) -> str | None:
    """Discover one compatible CLI before checking any project-specific permissions."""

    candidates = (
        _iter_codex_bins()
        if resolve_codex_bins is _DEFAULT_RESOLVE_CODEX_BINS
        else resolve_codex_bins()
    )
    for candidate in candidates:
        if check_mcp and _run_codex(candidate, ["mcp", "list"]).returncode != 0:
            continue
        if unattended:
            # Older bundles expose MCP but require a platform subcommand and lack
            # automatic approval review. Do not relax policy or switch after launch.
            probe = _run_codex(candidate, ["sandbox", "--help"])
            if probe.returncode or not any(
                line.startswith("Usage:") and "[COMMAND]..." in line
                for line in probe.stdout.splitlines()
            ):
                continue
            option = "--approve-for-me" if unattended == "workspace-write" else "--sandbox"
            execution = _run_codex(candidate, ["exec", "--help"])
            if execution.returncode or not re.search(
                rf"(?:^|[\s,]){re.escape(option)}(?:$|[\s=,])", execution.stdout
            ):
                continue
        return candidate
    return None


def _run_codex(
    codex_bin: str,
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [codex_bin, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=20,
            env=subprocess_env_for_cli(codex_bin) if env is None else env,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(
            [codex_bin, *args],
            returncode=124,
            stdout=_text(exc.stdout),
            stderr=_text(exc.stderr) or "Codex CLI timed out.",
        )
    except Exception as exc:
        return subprocess.CompletedProcess(
            [codex_bin, *args],
            returncode=1,
            stdout="",
            stderr=f"{type(exc).__name__}: {exc}",
        )


def _stackos_rows(stdout: str, server_name: str) -> list[str]:
    return [
        line.strip() for line in stdout.splitlines() if output_row_matches_server(line, server_name)
    ]


def _line_is_bridge(
    line: str,
    command: Sequence[str],
    server_name: str = MCP_SERVER_NAME,
) -> bool:
    normalized = line.strip()
    if not output_row_matches_server(normalized, server_name):
        return False
    lowered = normalized.lower()
    forbidden = ("/mcp", "--url", "--bearer-token-env-var", "authorization", "bearer")
    if any(token in lowered for token in forbidden):
        return False
    return command_line_mentions(command, normalized)


def _line_is_managed_bridge(line: str) -> bool:
    return is_stackos_bridge_command(
        command_from_output_row(line),
    )


def _json_details_result(
    stdout: str,
    command: Sequence[str],
    server_name: str,
) -> HostMcpResult | None:
    """Classify Codex's machine-readable MCP record without exposing its contents."""

    try:
        payload = json.loads(stdout)
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict) or payload.get("name") not in (None, server_name):
        return None
    transport = payload.get("transport")
    if not isinstance(transport, dict):
        return None
    if _transport_is_unsafe(transport):
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_unsafe",
            message="Codex has a StackOS MCP entry with unsafe connection settings.",
            ok=False,
            available=True,
            blocking=True,
            repair="Review and remove the entry manually before StackOS Repair.",
            warnings=["unsafe Codex MCP entry redacted"],
            selected=True,
            managed=False,
        )

    actual_command = _transport_command(transport)
    if (
        payload.get("enabled") is True
        and transport.get("type") == "stdio"
        and actual_command is not None
        and command_matches(command, actual_command)
    ):
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_current",
            message="Codex StackOS MCP registration is healthy.",
            ok=True,
            available=True,
            command=list(command),
            selected=True,
            managed=True,
        )
    if actual_command is not None and _command_is_managed_bridge(actual_command):
        return HostMcpResult(
            host_key=HOST_KEY,
            surface=SURFACE,
            status="registered_stale",
            message="Codex has a StackOS-owned MCP entry that needs reconciliation.",
            ok=False,
            available=True,
            blocking=True,
            repair="Run `stackos install --mcp-only` or desktop Repair.",
            warnings=["stale Codex MCP entry redacted"],
            selected=True,
            managed=True,
        )
    return HostMcpResult(
        host_key=HOST_KEY,
        surface=SURFACE,
        status="registered_unmanaged",
        message="Codex has an MCP entry named stackos that StackOS does not own.",
        ok=False,
        available=True,
        blocking=True,
        repair="Review the existing Codex MCP entry; StackOS left it unchanged.",
        warnings=["unmanaged Codex MCP entry redacted"],
        selected=True,
        managed=False,
    )


def _transport_is_unsafe(transport: dict[str, object]) -> bool:
    expected_fields = {"type", "command", "args", "env", "env_vars", "cwd"}
    if set(transport) - expected_fields:
        return True
    if transport.get("env") not in (None, {}):
        return True
    if transport.get("env_vars") not in (None, []):
        return True
    if transport.get("cwd") is not None:
        return True
    return looks_secretish(transport)


def _transport_command(transport: dict[str, object]) -> list[str] | None:
    executable = transport.get("command")
    args = transport.get("args")
    if not isinstance(executable, str) or not isinstance(args, list):
        return None
    if not all(isinstance(arg, str) for arg in args):
        return None
    return [executable, *args]


def _command_is_managed_bridge(command: Sequence[str]) -> bool:
    return is_stackos_bridge_command(command)


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)
