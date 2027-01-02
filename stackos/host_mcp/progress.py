"""Structured native observation. Invocation lifetime belongs to the host service."""

from __future__ import annotations

import codecs
import json
import os
import sqlite3
import subprocess
from collections.abc import Callable, Mapping
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from threading import Thread
from time import monotonic
from typing import Any, BinaryIO
from uuid import UUID

from stackos.host_mcp.agent_execution import ManagedProcessControl
from stackos.host_mcp.result import (
    AgentRunResult,
    ModelObservation,
    normalize_model_observation,
    usage_snapshot,
)


class MessagesStream:
    """The native Messages envelope shared by Claude and Grok, not agent text.

    Adapters still own terminal validation and accounting. Only init establishes
    a session; hook IDs, requested IDs and terminal-only IDs cannot substitute.
    Aggregate usage is available at result, before process exit. Per-message
    partial counters cannot establish the full invocation/session scope.
    """

    def __init__(
        self,
        host_key: str,
        decode: Callable[[str], AgentRunResult],
        *,
        on_session: Callable[[str], None] | None = None,
        on_usage: Callable[[dict[str, Any] | None], None] | None = None,
        on_model: Callable[[ModelObservation], None] | None = None,
        on_session_event: Callable[[dict[str, Any]], None] | None = None,
    ):
        self.host_key = host_key
        self.decode = decode
        self.on_session = on_session
        self.on_usage = on_usage
        self.on_model = on_model
        self.on_session_event = on_session_event
        self.session: str | None = None
        self.terminal: AgentRunResult | None = None
        self.error: str | None = None
        self.model: ModelObservation | None = None

    def _fail(self, error: str) -> None:
        self.error = self.error or error
        if self.on_usage is not None:
            self.on_usage(None)

    def _model(self, model: Any) -> None:
        source = "claude.messages" if self.host_key == "claude-code" else "grok.messages"
        observed = normalize_model_observation(
            {"status": "observed", "model": model, "source": source, "session_id": self.session},
            session_id=self.session,
            host_key=self.host_key,
        )
        if observed is None or (self.model is not None and self.model != observed):
            observed = normalize_model_observation(
                {
                    "status": "ambiguous",
                    "model": None,
                    "source": source,
                    "session_id": self.session,
                },
                session_id=self.session,
                host_key=self.host_key,
            )
        self.model = observed
        if observed is not None and self.on_model is not None:
            self.on_model(observed)

    def feed(self, line: str) -> None:
        if not line.strip():
            return
        try:
            event = json.loads(line)
        except ValueError:
            self._fail(f"Invalid native Messages stream: {line.strip()[:500]}")
            return
        if not isinstance(event, dict):
            self._fail("Invalid native Messages event")
            return
        if self.terminal is not None:
            self._fail("Native Messages event after terminal result")
            return
        if self.error:
            return
        kind = event.get("type")
        if kind == "error":
            self._fail(str(event.get("error") or event.get("message") or "Native stream error"))
            return
        identity = event.get("session_id")
        if kind == "system" and event.get("subtype") == "init":
            if (
                not isinstance(identity, str)
                or not identity.strip()
                or identity != identity.strip()
                or identity.startswith("-")
            ):
                self._fail("Missing native init session identity")
                return
            if self.session is not None and identity != self.session:
                self._fail("Native session identity mismatch")
                return
            if self.session is None:
                self.session = identity
                if self.on_session is not None:
                    self.on_session(identity)
            self._model(event.get("model"))
            return
        if self.session is not None and identity is not None and identity != self.session:
            self._fail("Native session identity mismatch")
            return
        if self.on_session_event and self.session is not None and identity == self.session:
            self.on_session_event(event)
        if kind == "assistant" and self.session is not None:
            message = event.get("message")
            self._model(message.get("model") if isinstance(message, dict) else None)
        if kind == "result":
            if self.session is None or identity != self.session:
                self._fail("Missing or mismatched native init/result session identity")
                return
            models = event.get("modelUsage")
            if isinstance(models, dict) and len(models) == 1:
                # Native init/message models can be aliases (captured Grok
                # 1.0.92: grok-4.7 -> modelUsage grok-4.7-build). The terminal
                # ledger names the model for the aggregate being measured.
                self.model = None
                self._model(next(iter(models)))
            elif models:
                self._model(None)
            self.terminal = self.decode(json.dumps(event))
            if self.on_usage is not None:
                self.on_usage(self.terminal.usage)

    def result(self) -> AgentRunResult:
        from dataclasses import replace

        result = self.terminal or AgentRunResult(
            0, thread_id=self.session, error="Missing native terminal result"
        )
        return replace(
            result,
            thread_id=self.session,
            model_observation=self.model,
            error=self.error or result.error,
            usage=None if self.error else result.usage,
        )

    def decode_output(self, text: str) -> AgentRunResult:
        for line in text.splitlines():
            self.feed(line)
        return self.result()


def _envelope_type(prefix: bytes, *, require_payload: bool = True) -> str | None:
    """Read only the native envelope's top-level type, never nested payload keys."""
    try:
        # The bounded read can end inside a UTF-8 character in a large payload.
        text = codecs.utf_8_decode(prefix, "strict", False)[0].lstrip()
        if not text.startswith("{"):
            return None
        text = text[1:].lstrip()
        decoder = json.JSONDecoder()
        seen: set[str] = set()
        record_type: str | None = None
        # Native records put unique timestamp/ordinal/type headers before payload.
        # Continue through payload so duplicate top-level headers after type (such
        # as a second "type") stay ambiguous rather than returning early.
        for _ in range(4):
            key, end = decoder.raw_decode(text)
            text = text[end:].lstrip()
            if not text.startswith(":"):
                return None
            text = text[1:].lstrip()
            if not isinstance(key, str) or key in seen:
                return None
            seen.add(key)
            if key == "payload":
                return record_type if (not require_payload or text.startswith("{")) else None
            if key not in ("timestamp", "ordinal", "type"):
                return None
            value, end = decoder.raw_decode(text)
            text = text[end:].lstrip()
            if key == "type":
                if not isinstance(value, str):
                    return None
                record_type = value
                if not require_payload and not text.startswith(","):
                    return record_type
            elif (key == "timestamp" and not isinstance(value, str)) or (
                key == "ordinal" and type(value) is not int
            ):
                return None
            if not text.startswith(","):
                return None
            text = text[1:].lstrip()
    except (ValueError, RecursionError):
        pass
    return None


class CodexCounterReader:
    """Resolve one UUIDv7 rollout, then consume appended bytes, never transcript data.

    Codex's native thread index gives the exact rollout path by ID. File naming
    time can differ from UUID creation time. No historical session scan is used.
    Unproven layouts/identities simply have no live telemetry.
    """

    def __init__(
        self, session_id: str, project_dir: Path, *, home: Path | None = None, resumed: bool = False
    ):
        self.file: BinaryIO | None = None
        self.path: Path | None = None
        self.session_id = session_id
        self.project_dir = project_dir.resolve()
        self.resumed = resumed
        self.index: Path | None = None
        self.cursor = 0
        self.discard_line = False
        self.pending = b""
        self.model_observation: ModelObservation | None = None
        self.unattributed_usage = False
        try:
            identity = UUID(session_id)
            if identity.version != 7:
                return
            root = home or Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
            self.index = root / "state_5.sqlite"
            self._open()
        except (OSError, ValueError, TypeError, OverflowError):
            self.close()

    def _open(self) -> None:
        if self.file is not None:
            return
        if self.path is None and self.index is not None:
            try:
                with closing(
                    sqlite3.connect(
                        self.index.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1
                    )
                ) as database:
                    row = database.execute(
                        "SELECT rollout_path FROM threads WHERE id = ?", (self.session_id,)
                    ).fetchone()
                if row:
                    self.path = Path(row[0])
                    self.index = None
            except (OSError, sqlite3.Error, TypeError):
                return
        if self.path is None:
            return
        try:
            handle = self.path.open("rb")
            self.file = handle
            line = handle.readline(1024 * 1024)
            if not line.endswith(b"\n"):
                handle.close()
                self.file = None
                return
            metadata = json.loads(line)
            payload = metadata.get("payload", {})
            if (
                metadata.get("type") != "session_meta"
                or payload.get("id") != self.session_id
                or Path(payload.get("cwd", "")).resolve() != self.project_dir
            ):
                self.close()
                return
            self.cursor = handle.seek(0, os.SEEK_END) if self.resumed else handle.tell()
        except FileNotFoundError:
            # thread.started can precede native rollout creation. The exact
            # resolved path is retained; no rediscovery or historical scan.
            return
        except (OSError, ValueError, TypeError):
            self.close()

    def read(self) -> list[tuple[str, dict[str, Any]]]:
        self._open()
        if self.file is None:
            return []
        # Preserve source checkpoints across a delayed collector read. Trimming
        # keeps a baseline, never moves the collapsed prefix into the last point.
        samples: list[tuple[str, dict[str, Any]]] = []
        # Bounded working memory even when a native transcript line is huge.
        # Only counter/context metadata events are decoded; transcript payloads
        # never supply counters or model identity.
        while chunk := self.file.readline(64 * 1024):
            self.cursor = self.file.tell()
            if self.discard_line:
                self.discard_line = not chunk.endswith(b"\n")
                continue
            line = self.pending + chunk
            self.pending = b""
            if len(line) > 64 * 1024 or (len(line) == 64 * 1024 and not chunk.endswith(b"\n")):
                record_type = _envelope_type(line)
                # response_item carries neither turn_context nor token_count, even
                # before the first context (for example initial tool definitions).
                # event_msg and compacted are safe to discard only after this
                # invocation observed context: before context, an event_msg can hide
                # token_count usage and pre-turn compaction can run on a previous
                # model rather than the following turn_context.
                safe_oversized = record_type == "response_item" or (
                    self.model_observation is not None and record_type in ("event_msg", "compacted")
                )
                if not safe_oversized:
                    self._observe_model({})
                self.discard_line = not chunk.endswith(b"\n")
                continue
            if not chunk.endswith(b"\n"):
                self.pending = line
                break
            if (
                self.model_observation is not None
                and b'"token_count"' not in line
                and b'"turn_context"' not in line
                and b"\\u" not in line
            ):
                continue
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise TypeError("expected rollout object")
                record_type = event.get("type")
                if record_type == "turn_context":
                    self._observe_model(event.get("payload", {}))
                    continue
                if record_type == "compacted":
                    if self.model_observation is None:
                        self._observe_model({})
                    continue
                payload = event.get("payload", {})
                if record_type != "event_msg" or payload.get("type") != "token_count":
                    continue
                counters = payload.get("info", {}).get("total_token_usage", {})
                stamp = event.get("timestamp")
                if not isinstance(stamp, str):
                    continue
                measured_at = datetime.fromisoformat(stamp)
                if measured_at.utcoffset() is None:
                    continue
                usage = usage_snapshot(
                    "codex.turn",
                    "session",
                    counters.get("input_tokens"),
                    counters.get("output_tokens"),
                    counters.get("total_tokens"),
                    cache_read=counters.get("cached_input_tokens"),
                    reasoning=counters.get("reasoning_output_tokens"),
                )
                if usage:
                    if self.model_observation is None and usage["snapshot"]["total"] > 0:
                        self.unattributed_usage = True
                    if any(
                        datetime.fromisoformat(at) == measured_at and previous == usage
                        for at, previous in samples
                    ):
                        continue
                    samples.append((stamp, usage))
                    samples.sort(key=lambda point: datetime.fromisoformat(point[0]))
                    del samples[:-120]
            except (ValueError, TypeError, AttributeError):
                header_type = _envelope_type(line, require_payload=False)
                if (
                    b'"turn_context"' in line
                    or header_type == "turn_context"
                    or (
                        self.model_observation is None
                        and (b'"compacted"' in line or header_type == "compacted")
                    )
                ):
                    # A complete but unreadable context or pre-context compaction
                    # record can hide a model change. Later valid contexts cannot
                    # fill that gap.
                    self._observe_model({})
                continue
        return samples

    def _observe_model(self, payload: Any) -> None:
        payload = payload if isinstance(payload, dict) else {}
        observation: ModelObservation = {
            "status": "observed",
            "model": payload.get("model"),
            "source": "codex.turn_context",
            "session_id": self.session_id,
        }
        valid = normalize_model_observation(
            observation, session_id=self.session_id, host_key="codex"
        )
        cwd = payload.get("cwd")
        try:
            same_directory = (
                isinstance(cwd, str) and bool(cwd) and Path(cwd).resolve() == self.project_dir
            )
        except (OSError, ValueError, RuntimeError):
            same_directory = False
        if (
            valid is None
            or not same_directory
            or self.unattributed_usage
            or (self.model_observation is not None and self.model_observation != observation)
        ):
            observation["status"] = "ambiguous"
            observation["model"] = None
        self.model_observation = observation

    def close(self) -> None:
        if self.pending:
            # Partial live records are allowed to finish. Once observation ends,
            # an unfinished record is a permanent gap in the context evidence.
            self._observe_model({})
        if self.file is not None:
            self.file.close()
        self.file = None
        self.path = None
        self.index = None
        self.pending = b""


class NativeStreamError(Exception):
    """Post-launch stream failure with the reaped process's available output."""

    def __init__(
        self, process: subprocess.CompletedProcess[str], cause: Exception, host: str
    ) -> None:
        self.process = process
        self.cause = cause
        super().__init__(f"{host} stream failed ({type(cause).__name__}): {cause}")


class CodexStreamError(NativeStreamError):
    def __init__(self, process: subprocess.CompletedProcess[str], cause: Exception) -> None:
        super().__init__(process, cause, "Codex")


def run_codex_process(
    command: list[str],
    *,
    input: str,
    cwd: Path,
    env: dict[str, str],
    on_session: Callable[[str], None],
    process_control: ManagedProcessControl | None = None,
    pass_fds: tuple[int, ...] = (),
) -> subprocess.CompletedProcess[str]:
    """Preserve native stdout/stderr/result behavior while exposing thread.started early."""

    def observe(line: str) -> None:
        try:
            event = json.loads(line)
        except ValueError:
            return
        if (
            isinstance(event, dict)
            and event.get("type") == "thread.started"
            and isinstance(event.get("thread_id"), str)
        ):
            on_session(event["thread_id"])

    try:
        return run_stream_process(
            command,
            input=input,
            cwd=cwd,
            env=env,
            on_output_line=observe,
            process_control=process_control,
            pass_fds=pass_fds,
        )
    except NativeStreamError as exc:
        raise CodexStreamError(exc.process, exc.cause) from exc.cause


def run_stream_process(
    command: list[str],
    *,
    input: str,
    cwd: Path,
    env: Mapping[str, str],
    on_output_line: Callable[[str], None],
    process_control: ManagedProcessControl | None = None,
    pass_fds: tuple[int, ...] = (),
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Observe native lines within the existing owned process lifetime."""
    deadline = monotonic() + timeout if timeout is not None else None
    process = (process_control.spawn if process_control else subprocess.Popen)(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        text=True,
        pass_fds=pass_fds,
    )
    output: list[str] = []
    errors: list[str] = []
    read_failures: list[Exception] = []

    def read_output() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            output.append(line)
            on_output_line(line)

    def read_errors() -> None:
        assert process.stderr is not None
        errors.append(process.stderr.read())

    def read_safely(read: Callable[[], None]) -> None:
        try:
            read()
        except Exception as exc:
            read_failures.append(exc)
            # Preserve native decoding/I/O failures rather than accepting a
            # partial transcript, and do not leave a writer blocked on the pipe.
            if process.poll() is None:
                if process_control is not None:
                    process_control.stop()
                else:
                    with suppress(OSError):
                        process.terminate()

    stdout = Thread(target=lambda: read_safely(read_output), daemon=True)
    stderr = Thread(target=lambda: read_safely(read_errors), daemon=True)
    stdout.start()
    stderr.start()
    try:
        assert process.stdin is not None
        try:
            process.stdin.write(input)
        except BrokenPipeError:
            pass
        finally:
            with suppress(BrokenPipeError):
                process.stdin.close()
        process.wait(timeout=max(0, deadline - monotonic()) if deadline is not None else None)
        for reader in (stdout, stderr):
            reader.join(max(0, deadline - monotonic()) if deadline is not None else None)
        if stdout.is_alive() or stderr.is_alive():
            assert timeout is not None
            raise subprocess.TimeoutExpired(command, timeout)
    except subprocess.TimeoutExpired:
        retirement = process_control.stop() if process_control else "unconfirmed"
        read_failures.append(RuntimeError(f"external deadline; retirement {retirement}"))
    except (OSError, UnicodeError) as exc:
        read_failures.append(exc)
    finally:
        if process.poll() is None:
            if process_control is not None:
                process_control.stop()
            else:
                process.terminate()
                process.wait()
        stdout.join(2)
        stderr.join(2)
        if process.stdout and not stdout.is_alive():
            process.stdout.close()
        if process.stderr and not stderr.is_alive():
            process.stderr.close()
    completed = subprocess.CompletedProcess(
        command, process.returncode, "".join(output), "".join(errors)
    )
    if read_failures:
        raise NativeStreamError(completed, read_failures[0], "Native") from read_failures[0]
    return completed
