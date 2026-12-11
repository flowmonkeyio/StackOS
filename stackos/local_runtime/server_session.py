"""Private native-client custody of the selected StackOS session, never Supabase tokens."""

from __future__ import annotations

import atexit
import fcntl
import http.cookiejar
import json
import math
import os
import re
import stat
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from secrets import compare_digest
from typing import TYPE_CHECKING, Any, Literal, NoReturn, get_args

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr

from stackos.artifacts.download_headers import (
    safe_download_headers,
    sanitize_download_disposition,
    sanitize_download_media_type,
)
from stackos.config import Settings
from stackos.local_runtime.connection import (
    LocalBinding,
    LocalConnectionStore,
    check_connection,
    server_origin,
)
from stackos.logging import request_id_var
from stackos.security_files import write_private_text
from stackos.validation_errors import is_safe_request_id

if TYPE_CHECKING:
    from stackos.operations.spec import OperationSpec

CONTENT_PATH: Literal["/api/v1/operations/tracker.updateTaskContent/call"] = (
    "/api/v1/operations/tracker.updateTaskContent/call"
)
RUN_PLAN_ABORT_PATH: Literal["/api/v1/operations/runPlan.abort/call"] = (
    "/api/v1/operations/runPlan.abort/call"
)
TRACKER_REJECT_TASK_PATH: Literal["/api/v1/operations/tracker.rejectTask/call"] = (
    "/api/v1/operations/tracker.rejectTask/call"
)
DATA_REQUEST_TIMEOUT = 15.0
ABORT_REQUEST_TIMEOUT = 30.0
FILE_REQUEST_TIMEOUT = 30.0
MAX_ARTIFACT_FILE_BYTES = 50 * 1024 * 1024
_MAX_FILE_ERROR_BODY_BYTES = 64 * 1024
_MAX_POOLED_HTTP_CLIENTS = 32
_ORIGINAL_HTTPX_CLIENT = httpx.Client


class _NoOpCookieJar(http.cookiejar.CookieJar):
    """CookieJar that never persists response cookies across pooled requests."""

    def extract_cookies(self, response: Any, request: Any) -> None:  # type: ignore[override]
        return None


@dataclass
class _PooledHttpClient:
    client: httpx.Client
    active_borrows: int = 0
    evicted: bool = False


_HTTP_CLIENT_POOL: OrderedDict[tuple[str, float], _PooledHttpClient] = OrderedDict()
_HTTP_CLIENT_POOL_LOCK = threading.Lock()


def close_http_client_pool() -> None:
    """Close and clear all pooled ``ServerSession`` HTTP clients."""
    to_close: list[httpx.Client] = []
    with _HTTP_CLIENT_POOL_LOCK:
        entries = list(_HTTP_CLIENT_POOL.values())
        _HTTP_CLIENT_POOL.clear()
        for entry in entries:
            entry.evicted = True
            if entry.active_borrows == 0:
                to_close.append(entry.client)
    for client in to_close:
        with suppress(Exception):
            client.close()


atexit.register(close_http_client_pool)

ARTIFACT_FILE_PATH_RE = re.compile(
    r"/api/v1/projects/(?P<project_id>[1-9][0-9]*)/files/artifact/(?P<artifact_id>[1-9][0-9]*)",
    re.ASCII,
)

SCHEDULE_PATHS = {
    f"/api/v1/operations/{name}/call": name
    for name in (
        "schedule.list",
        "schedule.set",
        "schedule.toggle",
        "schedule.remove",
        "schedule.runs",
        "workflowTemplate.list",
        "localRuntime.list",
    )
}

BOARD_OPERATION_NAMES = frozenset(
    {
        "tracker.updateTaskPriority",
        "tracker.reorderTask",
        "tracker.placeTask",
    }
)

WORK_OPERATION_PATHS = {
    f"/api/v1/operations/{name}/call": name
    for name in (
        "tracker.updateTaskPriority",
        "tracker.reorderTask",
        "tracker.placeTask",
        "tracker.createTask",
        "tracker.taskActivity",
        "tracker.taskResults",
        "tracker.startDelivery",
        "tracker.rejectTask",
        "runPlan.abort",
        "localRuntime.reconcile",
    )
}

_SAFE_BOARD_COLUMNS = frozenset(
    {"backlog", "todo", "in-progress", "stopped", "done", "aborted", "failed", "skipped"}
)
_SAFE_CANCELLATION_STATUSES = frozenset({"stop_unconfirmed", "managed_stopped", "state_only"})
_SAFE_LAST_KNOWN_STATES = frozenset(
    {None, "pending", "dispatched", "completed", "stopped", "unknown"}
)


def _project_cancellation(cancellation: object) -> dict[str, Any] | None:
    if (
        isinstance(cancellation, dict)
        and set(cancellation)
        == {
            "status",
            "invocation_count",
            "stopped_count",
            "prevented_count",
            "external_sessions_terminated",
        }
        and isinstance(cancellation["status"], str)
        and cancellation["status"] in _SAFE_CANCELLATION_STATUSES
        and all(
            type(cancellation[k]) is int and cancellation[k] >= 0
            for k in ("invocation_count", "stopped_count", "prevented_count")
        )
        and type(cancellation["external_sessions_terminated"]) is bool
    ):
        return dict(cancellation)
    return None


def _is_safe_positive_int(value: object) -> bool:
    return type(value) is int and 1 <= value <= 2**53 - 1


def _is_nonempty_str(value: object, *, max_length: int | None = None) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and (max_length is None or len(value) <= max_length)
    )


def parse_catalogue_artifact_file_path(path: str) -> tuple[int, int] | None:
    """Admit only exact canonical positive-integer artifact file routes."""
    if not isinstance(path, str) or not path.isascii():
        return None
    match = ARTIFACT_FILE_PATH_RE.fullmatch(path)
    if match is None:
        return None
    raw_project_id = match.group("project_id")
    raw_artifact_id = match.group("artifact_id")
    if len(raw_project_id) > 16 or len(raw_artifact_id) > 16:
        return None
    project_id = int(raw_project_id)
    artifact_id = int(raw_artifact_id)
    if not (_is_safe_positive_int(project_id) and _is_safe_positive_int(artifact_id)):
        return None
    return project_id, artifact_id


def _sanitize_artifact_content_type(values: list[str]) -> str:
    if len(values) != 1:
        return "application/octet-stream"
    return sanitize_download_media_type(values[0])


def _sanitize_artifact_disposition(values: list[str], *, secrets: tuple[str, ...]) -> str:
    if len(values) != 1:
        return "attachment"
    return sanitize_download_disposition(values[0], secrets=secrets)


def _read_bounded_error(response: httpx.Response) -> bytes:
    buf = bytearray()
    for chunk in response.iter_bytes():
        remaining = _MAX_FILE_ERROR_BODY_BYTES - len(buf)
        if remaining <= 0:
            break
        buf.extend(chunk[:remaining])
    return bytes(buf)


def _raise_file_error(status_code: int, raw_body: bytes) -> NoReturn:
    code: str | None = None
    try:
        parsed = json.loads(raw_body)
        if isinstance(parsed, dict) and isinstance(parsed.get("detail"), dict):
            candidate = parsed["detail"].get("code")
            if isinstance(candidate, str):
                code = candidate
    except (ValueError, UnicodeError, RecursionError):
        code = None
    if status_code == 401:
        safe_auth = {
            "session_expired_or_invalid",
            "session_invalid",
            "session_invalid_sign_in_required",
            "authentication_failed",
        }
        raise SessionFailure(401, code if code in safe_auth else "session_expired_or_invalid")
    if status_code == 403:
        raise SessionFailure(
            403,
            "password_reset_required"
            if code == "password_reset_required"
            else "artifact_access_denied",
        )
    if status_code == 404:
        raise SessionFailure(404, "artifact_not_found")
    if status_code == 429 and code == "retry_later":
        raise SessionFailure(429, "retry_later")
    raise SessionFailure(503, "server_unavailable")


@dataclass(frozen=True)
class DownloadedFile:
    """Sanitized, size-bounded artifact payload returned by ServerSession.file_request."""

    content: bytes
    media_type: str
    headers: dict[str, str]


def catalogue_schedule_spec(path: str) -> OperationSpec:
    from stackos.operations import local_runtime, project_setup, workflow_templates

    name = SCHEDULE_PATHS[path]
    return next(
        spec
        for module in (project_setup, workflow_templates, local_runtime)
        for spec in module.operation_specs()
        if spec.name == name
    )


def catalogue_schedule_arguments(path: str, body: object) -> dict[str, Any]:
    """Finite presentation inputs; business validation remains at the operation owner."""
    if path not in SCHEDULE_PATHS or not isinstance(body, dict) or set(body) != {"arguments"}:
        raise ValueError("invalid automation envelope")
    args = body["arguments"]
    name = SCHEDULE_PATHS[path]
    fields = {"project_id", "response_mode"}
    if name == "schedule.set":
        from stackos.repositories.projects import ScheduleConfiguration

        fields |= set(ScheduleConfiguration.model_fields)
    elif name in {"schedule.toggle", "schedule.remove"}:
        fields |= {"job_id"} | ({"enabled"} if name == "schedule.toggle" else set())
    elif name == "schedule.runs":
        fields |= {"limit", "after_id", "schedule_id"}
    if not isinstance(args, dict) or set(args) - fields or args.get("response_mode") != "raw":
        raise ValueError("invalid automation fields")
    for key in ("project_id", "job_id", "after_id", "schedule_id", "limit"):
        if key in args and (type(args[key]) is not int or not 1 <= args[key] <= 2**53 - 1):
            raise ValueError("invalid automation identity")
    if "project_id" not in args or ("enabled" in args and type(args["enabled"]) is not bool):
        raise ValueError("invalid automation scope")
    execution = args.get("execution_json")
    if execution is not None and (
        not isinstance(execution, dict) or set(execution) - {"connection_id", "host_key"}
    ):
        raise ValueError("computer configuration stays local")
    catalogue_schedule_spec(path).input_model.model_validate(args, strict=True)
    return args


def catalogue_content_arguments(body: object) -> dict[str, Any]:
    """Validate this single content intent before opening private session state."""
    from stackos.operations.tracker.schemas import TrackerUpdateTaskContentInput

    if not isinstance(body, dict) or set(body) != {"arguments"}:
        raise ValueError("invalid content envelope")
    args = body["arguments"]
    required = {"project_id", "task_key", "expected_updated_at", "idempotency_key", "response_mode"}
    if (
        not isinstance(args, dict)
        or not required <= set(args)
        or set(args) - required - {"description", "additional_input"}
    ):
        raise ValueError("invalid content arguments")
    if (
        type(args["project_id"]) is not int
        or not 1 <= args["project_id"] <= 2**53 - 1
        or not isinstance(args["task_key"], str)
        or not args["task_key"].strip()
        or not isinstance(args["expected_updated_at"], str)
        or args["response_mode"] != "raw"
    ):
        raise ValueError("invalid content scope")
    TrackerUpdateTaskContentInput.model_validate(args)
    json.dumps(args, ensure_ascii=False).encode("utf-8")
    return args


def catalogue_work_arguments(body: object) -> dict[str, Any]:
    """Admit finite UI index/focused or focused full tracker.get before credentials."""
    from stackos.operations.tracker.schemas import TrackerGetInput

    if not isinstance(body, dict) or set(body) != {"arguments"}:
        raise ValueError("invalid work envelope")
    args = body["arguments"]
    if not isinstance(args, dict):
        raise ValueError("invalid work arguments")
    ui_index_keys = {
        "project_id",
        "response_mode",
        "projection",
        "task_index_only",
        "include_graph",
        "metric_demand",
    }
    ui_focused_keys = ui_index_keys | {"task_key"}
    full_focused_keys = {
        "project_id",
        "task_key",
        "projection",
        "task_index_only",
        "include_graph",
        "response_mode",
    }
    arg_keys = set(args)
    if arg_keys == full_focused_keys:
        if (
            not _is_safe_positive_int(args["project_id"])
            or not _is_nonempty_str(args["task_key"])
            or args["projection"] != "full"
            or args["task_index_only"] is not False
            or args["include_graph"] is not False
            or args["response_mode"] != "raw"
        ):
            raise ValueError("invalid focused full work scope")
        TrackerGetInput.model_validate(args)
        return args
    if arg_keys not in (ui_index_keys, ui_focused_keys):
        raise ValueError("invalid work arguments")
    focused = "task_key" in args
    if (
        not _is_safe_positive_int(args["project_id"])
        or args["response_mode"] != "raw"
        or args["projection"] != "ui"
        or args["task_index_only"] is not (not focused)
        or args["include_graph"] is not False
    ):
        raise ValueError("invalid work scope")
    demand = args["metric_demand"]
    if not isinstance(demand, dict) or set(demand) != {"task_keys", "ticket_keys"}:
        raise ValueError("invalid metric demand")
    task_keys = demand["task_keys"]
    if focused and (not _is_nonempty_str(args["task_key"]) or task_keys != []):
        raise ValueError("invalid focused task")
    if (
        demand["ticket_keys"] != []
        or not isinstance(task_keys, list)
        or len(task_keys) > 200
        or any(not _is_nonempty_str(key) for key in task_keys)
        or len(set(task_keys)) != len(task_keys)
    ):
        raise ValueError("invalid task demand")
    TrackerGetInput.model_validate(args)
    return args


def _validate_delivery_agent_override(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, dict) or "source_ref" in value:
        raise ValueError("source_ref is forbidden in catalogue delivery")


def catalogue_work_operation_arguments(path: str, body: object) -> dict[str, Any]:
    """Validate finite interactive Work, delivery, abort and reconcile inputs locally."""
    from stackos.operations.local_runtime import ReconcileInput
    from stackos.operations.run_plans.schemas import RunPlanAbortInput
    from stackos.operations.tracker.schemas import (
        TrackerCreateTaskInput,
        TrackerPlaceTaskInput,
        TrackerRejectTaskInput,
        TrackerReorderTaskInput,
        TrackerStartDeliveryInput,
        TrackerTaskActivityInput,
        TrackerTaskResultsInput,
        TrackerUpdateTaskPriorityInput,
    )

    if path not in WORK_OPERATION_PATHS or not isinstance(body, dict) or set(body) != {"arguments"}:
        raise ValueError("invalid work operation envelope")
    args = body["arguments"]
    if (
        not isinstance(args, dict)
        or args.get("response_mode") != "raw"
        or not _is_safe_positive_int(args.get("project_id"))
    ):
        raise ValueError("invalid work operation scope")
    name = WORK_OPERATION_PATHS[path]
    if name in BOARD_OPERATION_NAMES:
        base = {
            "project_id",
            "task_key",
            "expected_status",
            "expected_updated_at",
            "idempotency_key",
            "response_mode",
        }
        extra_keys: dict[str, set[str]] = {
            "tracker.updateTaskPriority": {"priority_key"},
            "tracker.reorderTask": {"anchor_task_key", "placement"},
            "tracker.placeTask": {"board_column"},
        }
        if set(args) != base | extra_keys[name]:
            raise ValueError("invalid board arguments")
        if (
            not _is_nonempty_str(args["task_key"])
            or not isinstance(args["expected_status"], str)
            or not isinstance(args["expected_updated_at"], str)
            or not isinstance(args["idempotency_key"], str)
        ):
            raise ValueError("invalid board scope")
        if name == "tracker.updateTaskPriority":
            TrackerUpdateTaskPriorityInput.model_validate(args)
        elif name == "tracker.reorderTask":
            if not _is_nonempty_str(args["anchor_task_key"]):
                raise ValueError("invalid reorder anchor")
            TrackerReorderTaskInput.model_validate(args)
        else:
            TrackerPlaceTaskInput.model_validate(args)
        return args
    if name == "tracker.createTask":
        required = {"project_id", "key", "title", "response_mode"}
        optional = {
            "goal",
            "description",
            "status",
            "priority_key",
            "lane_key",
            "owner",
            "task_type",
            "source_kind",
            "definition_of_done_json",
            "constraints_json",
            "expected_outcomes_json",
            "create_default_ticket",
        }
        if not required <= set(args) or set(args) - required - optional:
            raise ValueError("invalid createTask arguments")
        if not _is_nonempty_str(args["key"], max_length=180) or not _is_nonempty_str(
            args["title"], max_length=500
        ):
            raise ValueError("invalid createTask identity")
        if "source_kind" in args and args["source_kind"] != "manual":
            raise ValueError("catalogue createTask admits manual tasks only")
        if "create_default_ticket" in args and type(args["create_default_ticket"]) is not bool:
            raise ValueError("invalid create_default_ticket")
        if "owner" in args and args["owner"] is not None and not isinstance(args["owner"], str):
            raise ValueError("invalid owner")
        for key in ("goal", "description", "status", "priority_key", "lane_key", "task_type"):
            if key in args and not isinstance(args[key], str):
                raise ValueError("invalid createTask text field")
        for key in ("definition_of_done_json", "constraints_json", "expected_outcomes_json"):
            if (
                key in args
                and args[key] is not None
                and (
                    not isinstance(args[key], list)
                    or any(not isinstance(item, str) for item in args[key])
                )
            ):
                raise ValueError("invalid createTask list field")
        TrackerCreateTaskInput.model_validate(args)
        json.dumps(args, ensure_ascii=False).encode("utf-8")
        return args
    if name in {"tracker.taskActivity", "tracker.taskResults"}:
        required = {"project_id", "task_key", "response_mode"}
        optional = {"limit", "cursor"} | (
            {"source_kind"} if name == "tracker.taskResults" else set()
        )
        if not required <= set(args) or set(args) - required - optional:
            raise ValueError("invalid inspection arguments")
        if not _is_nonempty_str(args["task_key"]):
            raise ValueError("invalid inspection task_key")
        if "limit" in args and (type(args["limit"]) is not int or not 1 <= args["limit"] <= 200):
            raise ValueError("invalid inspection limit")
        if (
            "cursor" in args
            and args["cursor"] is not None
            and not _is_nonempty_str(args["cursor"], max_length=4096)
        ):
            raise ValueError("invalid inspection cursor")
        if (
            "source_kind" in args
            and args["source_kind"] is not None
            and not isinstance(args["source_kind"], str)
        ):
            raise ValueError("invalid inspection source_kind")
        if name == "tracker.taskActivity":
            TrackerTaskActivityInput.model_validate(args)
        else:
            TrackerTaskResultsInput.model_validate(args)
        return args
    if name == "tracker.startDelivery":
        required = {"project_id", "task_key", "connection_id", "response_mode"}
        optional = {
            "base_commit_sha",
            "host_key",
            "delivery_agent",
            "review_agent",
            "agents",
            "agent_assignments",
            "run_plan_id",
            "step_id",
        }
        if not required <= set(args) or set(args) - required - optional:
            raise ValueError("invalid startDelivery arguments")
        if not _is_nonempty_str(args["task_key"]) or not (
            isinstance(args["connection_id"], str) and len(args["connection_id"]) == 36
        ):
            raise ValueError("invalid startDelivery target")
        if args.get("run_plan_id") is not None and not _is_safe_positive_int(args["run_plan_id"]):
            raise ValueError("invalid startDelivery run_plan_id")
        for key in ("base_commit_sha", "host_key", "step_id"):
            if args.get(key) is not None and not _is_nonempty_str(args[key]):
                raise ValueError("invalid startDelivery field")
        _validate_delivery_agent_override(args.get("delivery_agent"))
        _validate_delivery_agent_override(args.get("review_agent"))
        if args.get("agents") is not None:
            agents = args["agents"]
            if not isinstance(agents, dict):
                raise ValueError("invalid startDelivery agents")
            for override in agents.values():
                _validate_delivery_agent_override(override)
        if args.get("agent_assignments") is not None:
            assignments = args["agent_assignments"]
            if not isinstance(assignments, dict) or any(
                not isinstance(k, str) or not isinstance(v, str) for k, v in assignments.items()
            ):
                raise ValueError("invalid startDelivery agent_assignments")
        TrackerStartDeliveryInput.model_validate(args)
        return args
    if name == "runPlan.abort":
        required = {"project_id", "run_plan_id", "response_mode"}
        optional = {"reason"}
        if not required <= set(args) or set(args) - required - optional:
            raise ValueError("invalid abort arguments")
        if not _is_safe_positive_int(args["run_plan_id"]):
            raise ValueError("invalid run_plan_id")
        if (
            "reason" in args
            and args["reason"] is not None
            and (not isinstance(args["reason"], str) or len(args["reason"]) > 4000)
        ):
            raise ValueError("invalid abort reason")
        RunPlanAbortInput.model_validate(args)
        return args
    if name == "tracker.rejectTask":
        from stackos.operations.tracker.write_handlers import _workflow_run_plan_id_from_task_key

        required = {"project_id", "task_key", "reason", "response_mode"}
        if set(args) != required:
            raise ValueError("invalid rejectTask arguments")
        if not _is_nonempty_str(args["task_key"], max_length=180) or not _is_nonempty_str(
            args["reason"], max_length=4000
        ):
            raise ValueError("invalid rejectTask target")
        if (
            _workflow_run_plan_id_from_task_key(args["task_key"]) is not None
            or _workflow_run_plan_id_from_task_key(args["task_key"].strip()) is not None
        ):
            raise ValueError("workflow tasks must be aborted through runPlan.abort")
        TrackerRejectTaskInput.model_validate(args)
        return args
    if name == "localRuntime.reconcile":
        exact = {
            "project_id",
            "connection_id",
            "task_key",
            "handoff_id",
            "invocation_id",
            "confirmed_stopped",
            "outcome_note",
            "response_mode",
        }
        if set(args) != exact:
            raise ValueError("invalid reconcile arguments")
        if (
            not isinstance(args["connection_id"], str)
            or len(args["connection_id"]) != 36
            or not _is_nonempty_str(args["task_key"])
            or not _is_nonempty_str(args["handoff_id"])
            or (
                args["invocation_id"] is not None
                and not _is_nonempty_str(args["invocation_id"], max_length=64)
            )
            or args["confirmed_stopped"] is not True
            or not _is_nonempty_str(args["outcome_note"], max_length=2000)
        ):
            raise ValueError("invalid reconcile scope")
        ReconcileInput.model_validate(args, strict=True)
        return args
    raise ValueError("unsupported work operation")


class NativeSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_url: str
    environment_id: str
    user_id: str
    cookie: SecretStr
    csrf_token: SecretStr


class SessionFailure(ValueError):
    """Safe finite native-session failure; never expose provider response text."""

    def __init__(
        self,
        status: int,
        code: str,
        *,
        body: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.body = body
        self.request_id = request_id


class ServerSession:
    def __init__(self, settings: Settings) -> None:
        if settings.process_role not in {"runtime", "server"} or not settings.server_url:
            raise ValueError("select an online environment file first")
        self.settings = settings
        self.origin = server_origin(settings.server_url)
        self.path = settings.state_dir / "client-session.json"

    @contextmanager
    def _write_lock(self) -> Iterator[None]:
        LocalConnectionStore(self.settings.state_dir)._directory()
        fd = os.open(self.path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077 or not stat.S_ISREG(info.st_mode):
                raise ValueError("client session lock must be private")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def snapshot(self) -> NativeSession | None:
        if not self.path.exists():
            return None
        return self.load()

    def require_current(self, saved: NativeSession | None) -> None:
        if self.snapshot() != saved:
            raise SessionFailure(401, "session_invalid_sign_in_required")

    @staticmethod
    def _safe_correlation_id(candidate: str | None, *, secrets: tuple[str, ...] = ()) -> str | None:
        if (
            isinstance(candidate, str)
            and is_safe_request_id(candidate)
            and not any(secret and secret in candidate for secret in secrets)
        ):
            return candidate
        return None

    @classmethod
    def _headers(cls, saved: NativeSession, *, request_id: str | None = None) -> dict[str, str]:
        cookie = saved.cookie.get_secret_value()
        csrf = saved.csrf_token.get_secret_value()
        headers = {
            "Origin": saved.server_url,
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
        }
        candidate = request_id if request_id is not None else request_id_var.get()
        safe_id = cls._safe_correlation_id(
            candidate, secrets=(cookie, cookie.partition("=")[2], csrf)
        )
        if safe_id is not None:
            headers["X-Request-Id"] = safe_id
            headers["X-Trace-Id"] = safe_id
        return headers

    def _response(self, response: httpx.Response) -> dict[str, Any]:
        if response.status_code != 200:
            try:
                code = response.json().get("detail", {}).get("code")
            except (ValueError, AttributeError):
                code = None
            safe_codes = {
                "session_expired_or_invalid",
                "session_invalid",
                "session_invalid_sign_in_required",
                "authentication_failed",
                "password_reset_required",
                "session_busy",
                "retry_later",
            }
            status = response.status_code
            if status not in {401, 403, 409, 429}:
                status = 503
            raise SessionFailure(status, code if code in safe_codes else "server_unavailable")
        try:
            body = response.json()
        except ValueError:
            raise SessionFailure(503, "server_unavailable") from None
        if not isinstance(body, dict):
            raise SessionFailure(503, "server_unavailable")
        return body

    def login(self, email: str, password: str, *, request_id: str | None = None) -> dict[str, Any]:
        saved = self.snapshot()
        secret_values: list[str] = [email, password]
        if saved is not None:
            cookie = saved.cookie.get_secret_value()
            secret_values.extend(
                (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())
            )
        headers: dict[str, str] = {"Origin": self.origin}
        candidate = request_id if request_id is not None else request_id_var.get()
        safe_id = self._safe_correlation_id(candidate, secrets=tuple(secret_values))
        if safe_id is not None:
            headers["X-Request-Id"] = safe_id
            headers["X-Trace-Id"] = safe_id
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            body = self._response(
                client.post(
                    self.origin + "/api/v1/auth/login",
                    headers=headers,
                    json={"email": email, "password": password},
                )
            )
            if body.get("status") != "authenticated":
                raise SessionFailure(403, "password_reset_required")
            with self._write_lock():
                self.require_current(saved)
                self.save(client, body)
                current = self.load()
        return self._identity(body, current)

    def _identity(self, body: dict[str, Any], saved: NativeSession) -> dict[str, Any]:
        if body.get("status") != "authenticated":
            raise SessionFailure(403, "password_reset_required")
        if any(
            body.get(key) != getattr(saved, key) for key in ("environment_id", "user_id")
        ) or not compare_digest(
            str(body.get("csrf_token", "")).encode(), saved.csrf_token.get_secret_value().encode()
        ):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        return {key: body[key] for key in ("status", "user_id", "environment_id", "csrf_token")}

    @contextmanager
    def _http_client(self, timeout: float) -> Iterator[httpx.Client]:
        """Yield a pooled stateless ``httpx.Client`` unless ``httpx.Client`` is monkeypatched."""
        if httpx.Client is not _ORIGINAL_HTTPX_CLIENT:
            with httpx.Client(
                timeout=timeout, follow_redirects=False, trust_env=False
            ) as ephemeral:
                yield ephemeral
            return
        pool_key = (self.origin, float(timeout))
        evicted_to_close: list[httpx.Client] = []
        with _HTTP_CLIENT_POOL_LOCK:
            entry = _HTTP_CLIENT_POOL.get(pool_key)
            if entry is not None and not entry.evicted and not entry.client.is_closed:
                _HTTP_CLIENT_POOL.move_to_end(pool_key)
            else:
                if entry is not None:
                    entry.evicted = True
                    if entry.active_borrows == 0:
                        evicted_to_close.append(entry.client)
                entry = _PooledHttpClient(
                    client=_ORIGINAL_HTTPX_CLIENT(
                        timeout=timeout,
                        follow_redirects=False,
                        trust_env=False,
                        cookies=_NoOpCookieJar(),
                    )
                )
                _HTTP_CLIENT_POOL[pool_key] = entry
                while len(_HTTP_CLIENT_POOL) > _MAX_POOLED_HTTP_CLIENTS:
                    _, old_entry = _HTTP_CLIENT_POOL.popitem(last=False)
                    old_entry.evicted = True
                    if old_entry.active_borrows == 0:
                        evicted_to_close.append(old_entry.client)
            entry.active_borrows += 1
        try:
            for client in evicted_to_close:
                with suppress(Exception):
                    client.close()
            yield entry.client
        finally:
            should_close = False
            with _HTTP_CLIENT_POOL_LOCK:
                entry.active_borrows -= 1
                if entry.active_borrows == 0 and entry.evicted:
                    should_close = True
            if should_close:
                with suppress(Exception):
                    entry.client.close()

    def catalogue_request(
        self,
        action: Literal["session", "refresh", "logout"],
        *,
        csrf: str | None = None,
    ) -> dict[str, Any]:
        if action not in {"session", "refresh", "logout"}:
            raise ValueError("unsupported auth action")
        saved = self.load()
        if action != "session" and not compare_digest(
            (csrf or "").encode(), saved.csrf_token.get_secret_value().encode()
        ):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        headers = self._headers(saved)
        with self._http_client(15.0) as client:

            def read(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
                try:
                    response = client.request(method, self.origin + path, headers=headers, **kwargs)
                except httpx.HTTPError:
                    self.require_current(saved)
                    raise
                self.require_current(saved)
                return self._response(response)

            if action == "session":
                identity = read("GET", "/api/v1/auth/session")
                return self._identity(identity, saved)
            else:
                response = client.post(self.origin + "/api/v1/auth/" + action, headers=headers)
                # An authoritative expired session is already revoked. Network
                # and provider failures must retain the corresponding local copy.
                if action == "logout" and response.status_code == 401:
                    body = {"status": "signed_out"}
                else:
                    body = self._response(response)
            with self._write_lock():
                self.require_current(saved)
                if action == "logout":
                    if body.get("status") != "signed_out":
                        raise SessionFailure(503, "server_unavailable")
                    self.path.unlink()
                    return {"status": "signed_out"}
                if action == "refresh":
                    if (
                        body.get("status") != "authenticated"
                        or body.get("csrf_token") != saved.csrf_token.get_secret_value()
                    ):
                        raise SessionFailure(401, "session_invalid_sign_in_required")
                    return {"status": "authenticated", "csrf_token": body["csrf_token"]}
            return body

    def data_request(
        self,
        method: Literal["GET", "POST"],
        path: str,
        *,
        csrf: str | None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Invoke one admitted data request; never replay an uncertain response."""
        if (method, path) == ("POST", "/api/v1/operations/tracker.get/call"):
            params = catalogue_work_arguments({"arguments": params})
            payload: dict[str, Any] = {"json": {"arguments": params}}
        elif (method, path) == ("POST", CONTENT_PATH):
            params = catalogue_content_arguments({"arguments": params})
            payload = {"json": {"arguments": params}}
        elif method == "POST" and path in SCHEDULE_PATHS:
            params = catalogue_schedule_arguments(path, {"arguments": params})
            payload = {"json": {"arguments": params}}
        elif method == "POST" and path in WORK_OPERATION_PATHS:
            params = catalogue_work_operation_arguments(path, {"arguments": params})
            payload = {"json": {"arguments": params}}
        elif (method, path) == ("GET", "/api/v1/projects"):
            payload = {"params": params}
        else:
            raise ValueError("unsupported data route")
        saved = self.load()
        if not compare_digest((csrf or "").encode(), saved.csrf_token.get_secret_value().encode()):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        timeout = (
            ABORT_REQUEST_TIMEOUT
            if path in {RUN_PLAN_ABORT_PATH, TRACKER_REJECT_TASK_PATH}
            else DATA_REQUEST_TIMEOUT
        )
        with self._http_client(timeout) as client:
            try:
                headers = self._headers(saved)
                identity = client.get(self.origin + "/api/v1/auth/session", headers=headers)
                self.require_current(saved)
                self._identity(self._response(identity), saved)
                response = client.request(method, self.origin + path, headers=headers, **payload)
                self.require_current(saved)
                if path == "/api/v1/operations/tracker.get/call" and response.status_code == 404:
                    raise SessionFailure(404, "project_unavailable")
                return self._data_response(response, saved, path, params=params)
            finally:
                # Fence exceptions too, including a lost response or retired canonical error.
                self.require_current(saved)

    def file_request(
        self,
        path: str,
        *,
        csrf: str | None,
        max_bytes: int | None = None,
    ) -> DownloadedFile:
        """Stream one admitted artifact file with strict size, header and session fencing."""
        parsed = parse_catalogue_artifact_file_path(path)
        if parsed is None:
            raise ValueError("unsupported file route")
        project_id, artifact_id = parsed
        canonical_path = f"/api/v1/projects/{project_id}/files/artifact/{artifact_id}"
        limit = MAX_ARTIFACT_FILE_BYTES if max_bytes is None else max_bytes
        if type(limit) is not int or limit <= 0 or limit > MAX_ARTIFACT_FILE_BYTES:
            raise ValueError("invalid max_bytes limit")
        saved = self.load()
        if not compare_digest((csrf or "").encode(), saved.csrf_token.get_secret_value().encode()):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        cookie = saved.cookie.get_secret_value()
        secrets = (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())
        with self._http_client(FILE_REQUEST_TIMEOUT) as client:
            try:
                headers = self._headers(saved)
                identity = client.get(self.origin + "/api/v1/auth/session", headers=headers)
                self.require_current(saved)
                self._identity(self._response(identity), saved)
                with client.stream(
                    "GET", self.origin + canonical_path, headers=headers
                ) as response:
                    if response.status_code != 200:
                        raw_error = _read_bounded_error(response)
                        self.require_current(saved)
                        _raise_file_error(response.status_code, raw_error)
                    for raw_cl in response.headers.get_list("content-length"):
                        cl_str = raw_cl.strip()
                        if (
                            cl_str.isascii()
                            and cl_str.isdigit()
                            and len(cl_str) <= 32
                            and int(cl_str) > limit
                        ):
                            raise SessionFailure(413, "payload_too_large")
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        if len(data) + len(chunk) > limit:
                            raise SessionFailure(413, "payload_too_large")
                        data.extend(chunk)
                    media_type = _sanitize_artifact_content_type(
                        response.headers.get_list("content-type")
                    )
                    disposition = _sanitize_artifact_disposition(
                        response.headers.get_list("content-disposition"),
                        secrets=secrets,
                    )
                    headers_out = safe_download_headers(secrets=secrets)
                    headers_out["Content-Disposition"] = disposition
                self.require_current(saved)
                return DownloadedFile(
                    content=bytes(data),
                    media_type=media_type,
                    headers=headers_out,
                )
            finally:
                # Fence exceptions too, including mid-download session replacement.
                self.require_current(saved)

    def _data_response(
        self,
        response: httpx.Response,
        saved: NativeSession,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from pydantic import ValidationError
        from pydantic_core import ErrorType

        from stackos.api.errors import ErrorResponse, is_safe_request_id
        from stackos.artifacts.redaction import redact_secrets
        from stackos.operations.tracker.schemas import TrackerGetInput
        from stackos.secret_refs import redact_secret_values
        from stackos.validation_errors import safe_validation_errors

        if response.status_code == 200:
            if path in SCHEDULE_PATHS:
                return self._schedule_response(response, saved, path, params or {})
            if path == CONTENT_PATH:
                return self._content_response(response, saved, params or {})
            if path in WORK_OPERATION_PATHS:
                return self._work_operation_response(response, saved, path, params or {})
            return self._response(response)
        try:
            raw = response.json()
        except ValueError:
            raise SessionFailure(503, "server_unavailable") from None
        if not isinstance(raw, dict):
            raise SessionFailure(503, "server_unavailable")
        if isinstance(raw.get("detail"), dict):
            # Auth and perimeter middleware refusals stay distinct, but only
            # recognized finite (status, code) pairs survive.
            code = raw["detail"].get("code")
            allowed_by_status: dict[int, frozenset[str]] = {
                401: frozenset(
                    {
                        "session_expired_or_invalid",
                        "session_invalid",
                        "session_invalid_sign_in_required",
                        "authentication_failed",
                    }
                ),
                403: frozenset(
                    {
                        "password_reset_required",
                        "project_access_denied",
                        "owner_boundary_required",
                        "csrf_failed",
                        "origin_failed",
                        "runtime_scope_denied",
                    }
                ),
                404: frozenset({"project_access_denied"}),
                422: frozenset({"ambiguous_identifier", "project_access_denied"}),
                429: frozenset({"retry_later"}),
            }
            if isinstance(code, str) and code in allowed_by_status.get(
                response.status_code, frozenset()
            ):
                raise SessionFailure(response.status_code, code)
            raise SessionFailure(503, "server_unavailable")
        # Optional diagnostics may be unsafe without invalidating a known error class.
        candidate = {key: value for key, value in raw.items() if key in ErrorResponse.model_fields}
        retry_after = candidate.get("retry_after")
        if retry_after is not None and (type(retry_after) is not int or retry_after < 0):
            candidate["retry_after"] = None
        candidate["data"] = raw.get("data") if isinstance(raw.get("data"), dict) else None
        candidate["hint"] = None
        try:
            error = ErrorResponse.model_validate(candidate, strict=True)
        except ValidationError:
            raise SessionFailure(503, "server_unavailable") from None
        classes = {
            (409, -32008): "request conflict",
            (412, -32008): "stale precondition",
            (422, -32602): "invalid request",
            (404, -32004): "unavailable target",
            (403, -32007): "permission refusal",
        }
        controlled = classes.get((response.status_code, error.code))
        if controlled is None:
            raise SessionFailure(503, "server_unavailable")
        details = {
            "project cursor no longer matches the list; refresh the first page",
            "operation input validation failed",
            "request validation failed",
            "UI discovery uses task scope; filter its complete lightweight facts",
            "task_index_only requires include_graph=false",
            "project cleanup is incomplete; retry the confirmed deletion",
        }
        operation_details: dict[str, set[str]] = {
            "tracker.updateTaskPriority": {
                "task changed; refresh before saving again",
                "idempotency key belongs to a different Board intent",
                "priority save accepts only p0, p1, p2 or p3",
            },
            "tracker.reorderTask": {
                "task changed; refresh before saving again",
                "anchor changed; refresh the column before moving again",
                "idempotency key belongs to a different Board intent",
                "reorder requires an anchor task and before/after placement",
            },
            "tracker.placeTask": {
                "task changed; refresh before saving again",
                "idempotency key belongs to a different Board intent",
                "placement accepts only Backlog or Todo",
                "placement requires nonstarted work without an open delivery handoff; "
                "resume deferred work explicitly",
            },
            "tracker.createTask": {
                "tracker task key already exists",
            },
            "tracker.taskActivity": {
                "Invalid task inspection cursor or cursor scope",
                "Task inspection limit must be between 1 and 200",
                "Task not found in this project",
            },
            "tracker.taskResults": {
                "Invalid task inspection cursor or cursor scope",
                "Task inspection limit must be between 1 and 200",
                "Task not found in this project",
            },
            "tracker.startDelivery": {
                "Computer disconnected; connect and poll before admission",
                "Computer has unresolved work; manual reconciliation required",
                "Computer has active or uncertain work; reconcile before admission",
                "Invocation outcome needs manual reconciliation before admission",
                "Task delivery must retain its connected computer",
                "Task already has automatic delivery for a different scope",
                "Task must be open before starting delivery",
                "Fresh automatic delivery requires a prepared Todo task. "
                "Place Backlog work in Todo before an explicit handoff; "
                "manually active work stays manual.",
                "The previous delivery callback is still retiring; "
                "retry after its capacity is released.",
                "Computer authorization unavailable",
                "Connection belongs to another server",
                "Server delivery requires an owned connected computer",
                "Connected delivery requires the server invocation exchange",
                "Native folder and MCP configuration stay on the computer",
                "Selected delivery_agent is missing or invalid; provide name and instructions.",
                "Selected review_agent is missing or invalid; provide name and instructions.",
                "Selected agent role is missing or invalid; provide name and instructions.",
                "Ordinary tickets require an independent review_agent binding",
                "Ordinary delivery and review identities must be independent",
                "An ordinary ticket cannot be delivered by its reviewer",
                "Task delivery must retain its admitted agent selection",
            },
            "runPlan.abort": {
                "Run aborted, but managed process termination could not be confirmed. "
                "External sessions were not terminated.",
                "terminal run plans cannot be aborted",
            },
            "tracker.rejectTask": {
                "Task rejected, but managed process termination could not be confirmed. "
                "External sessions were not terminated.",
                "completed or failed workflow run plans cannot be rejected through tracker state",
                "workflow task rejection is controlled by runPlan.*",
                "workflow run plan must be aborted before its tracker mirror is rejected",
                "reason is required to reject a task",
                "task_key or run_plan_id is required to reject a task",
            },
            "localRuntime.reconcile": {
                "Task outcome/identity changed or controller still active",
                "Invocation still owned or identity changed; wait for retirement",
                "Verified owner confirmation required",
                "connection belongs to another server",
            },
        }
        work_op_name = WORK_OPERATION_PATHS.get(path)
        if work_op_name is not None:
            details |= operation_details.get(work_op_name, set())
        cookie = saved.cookie.get_secret_value()
        secrets = (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())

        def safe_token(value: object) -> bool:
            return (
                isinstance(value, str)
                and is_safe_request_id(value)
                and not any(secret and secret in value for secret in secrets)
            )

        data = error.data or {}
        projected: dict = {}
        if path == "/api/v1/operations/tracker.get/call" and data.get("operation") == "tracker.get":
            projected["operation"] = "tracker.get"
        if path == CONTENT_PATH:
            from datetime import UTC, datetime

            from stackos.operations.tracker.schemas import TrackerUpdateTaskContentInput

            if data.get("operation") == "tracker.updateTaskContent":
                projected["operation"] = "tracker.updateTaskContent"
            for key in ("task_key", "idempotency_key"):
                if isinstance(data.get(key), str) and data[key] == (params or {}).get(key):
                    projected[key] = data[key]
            if data.get("field") == "context_json.operator_inputs":
                projected["field"] = data["field"]
            for key in ("expected_updated_at", "current_updated_at"):
                try:
                    value = data[key]
                    if not isinstance(value, str) or len(value) > 40:
                        continue
                    parsed_time = datetime.fromisoformat(value)
                    if key == "expected_updated_at":
                        expected_time = TrackerUpdateTaskContentInput.model_validate(
                            params or {}
                        ).expected_updated_at
                        if parsed_time.tzinfo:
                            parsed_time = parsed_time.astimezone(UTC).replace(tzinfo=None)
                        if expected_time.tzinfo:
                            expected_time = expected_time.astimezone(UTC).replace(tzinfo=None)
                        if parsed_time != expected_time:
                            continue
                    projected[key] = value
                except (KeyError, ValueError, TypeError):
                    pass
            if data.get("next_operations") == ["tracker.get"]:
                projected["next_operations"] = ["tracker.get"]
        elif work_op_name is not None:
            from datetime import datetime

            from stackos.db.models import TrackerItemStatus

            if data.get("operation") == work_op_name:
                projected["operation"] = work_op_name
            if work_op_name in BOARD_OPERATION_NAMES:
                for key in ("task_key", "anchor_task_key"):
                    if isinstance(data.get(key), str) and data[key] == (params or {}).get(key):
                        projected[key] = data[key]
                valid_statuses = {status.value for status in TrackerItemStatus}
                current_status = data.get("current_status")
                if isinstance(current_status, str) and current_status in valid_statuses:
                    projected["current_status"] = current_status
                current_updated = data.get("current_updated_at")
                if isinstance(current_updated, str) and len(current_updated) <= 40:
                    try:
                        datetime.fromisoformat(current_updated)
                        projected["current_updated_at"] = current_updated
                    except ValueError:
                        pass
                if data.get("next_operations") == ["tracker.get"]:
                    projected["next_operations"] = ["tracker.get"]
            elif work_op_name == "tracker.createTask":
                if safe_token(data.get("task_key")):
                    projected["task_key"] = data["task_key"]
            elif work_op_name == "tracker.startDelivery":
                if data.get("code") == "delivery-handoff-retiring":
                    projected["code"] = data["code"]
                board_column = data.get("board_column")
                if isinstance(board_column, str) and board_column in _SAFE_BOARD_COLUMNS:
                    projected["board_column"] = board_column
                if data.get("next_operations") in (
                    ["tracker.get"],
                    ["tracker.get", "tracker.placeTask"],
                ):
                    projected["next_operations"] = list(data["next_operations"])
            elif work_op_name == "runPlan.abort":
                if type(data.get("run_plan_id")) is int and data["run_plan_id"] == (
                    params or {}
                ).get("run_plan_id"):
                    projected["run_plan_id"] = data["run_plan_id"]
                abort_status = data.get("status")
                if isinstance(abort_status, str) and abort_status in {
                    "aborted",
                    "completed",
                    "failed",
                }:
                    projected["status"] = abort_status
                safe_cancel = _project_cancellation(data.get("cancellation"))
                if safe_cancel is not None:
                    projected["cancellation"] = safe_cancel
                if data.get("next_operations") == ["runPlan.get", "runPlan.abort"]:
                    projected["next_operations"] = ["runPlan.get", "runPlan.abort"]
            elif work_op_name == "tracker.rejectTask":
                if isinstance(data.get("task_key"), str) and data["task_key"] == (params or {}).get(
                    "task_key"
                ):
                    projected["task_key"] = data["task_key"]
                reject_status = data.get("status")
                if isinstance(reject_status, str) and reject_status in {
                    "aborted",
                    "complete",
                    "failed",
                }:
                    projected["status"] = reject_status
                safe_cancel = _project_cancellation(data.get("cancellation"))
                if safe_cancel is not None:
                    projected["cancellation"] = safe_cancel
                if data.get("next_operations") == ["tracker.get", "tracker.rejectTask"]:
                    projected["next_operations"] = ["tracker.get", "tracker.rejectTask"]
        if (
            path != CONTENT_PATH
            and path not in WORK_OPERATION_PATHS
            and safe_token(data.get("expected_etag"))
            and safe_token(data.get("current_etag"))
        ):
            projected.update({key: data[key] for key in ("expected_etag", "current_etag")})
        errors = data.get("errors")
        if isinstance(errors, list) and all(isinstance(item, dict) for item in errors):
            fields = {"body", "query"} | (
                set(TrackerGetInput.model_fields) | {"arguments", "task_keys", "ticket_keys"}
                if path == "/api/v1/operations/tracker.get/call"
                else set(TrackerUpdateTaskContentInput.model_fields) | {"arguments"}
                if path == CONTENT_PATH
                else (set(params or {}) | {"arguments"})
                if path in WORK_OPERATION_PATHS or path in SCHEDULE_PATHS
                else {"limit", "after", "active_only"}
            )
            types = get_args(ErrorType)
            projected["errors"] = [
                {
                    "loc": [
                        part
                        if type(part) is int or (isinstance(part, str) and part in fields)
                        else "field"
                        for part in item["loc"]
                    ],
                    "type": item["type"] if item["type"] in types else "validation_error",
                    "msg": "Invalid value",
                }
                for item in safe_validation_errors(errors)
            ]
        body = error.model_dump(mode="json")
        body.update(
            detail=error.detail if error.detail in details else controlled, data=projected or None
        )
        body = redact_secrets(redact_secret_values(body, secrets))
        ids = response.headers.get_list("x-request-id")
        request_id = ids[0] if len(ids) == 1 and safe_token(ids[0]) else None
        raise SessionFailure(response.status_code, "server_error", body=body, request_id=request_id)

    def _schedule_response(
        self,
        response: httpx.Response,
        saved: NativeSession,
        path: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        from pydantic import TypeAdapter

        from stackos.artifacts.redaction import redact_secrets
        from stackos.secret_refs import redact_secret_values

        cookie = saved.cookie.get_secret_value()
        secrets = (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())

        def safe(value: Any) -> Any:
            return redact_secrets(redact_secret_values(value, secrets))

        try:
            raw = response.json()
            name = SCHEDULE_PATHS[path]
            if name == "localRuntime.list":
                if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
                    raise ValueError
                items = []
                for item in raw["items"]:
                    if not isinstance(item, dict):
                        raise ValueError
                    if (
                        type(item.get("project_id")) is not int
                        or item.get("project_id") != args["project_id"]
                        or item.get("user_id") != saved.user_id
                        or item.get("environment_id") != saved.environment_id
                        or item.get("server_url") != self.origin
                        or not isinstance(item.get("connection_id"), str)
                        or len(item["connection_id"]) != 36
                        or item.get("status") not in {"authorized", "revoked", "expired"}
                        or item.get("connection_state")
                        not in {"connected", "disconnected", "needs_attention"}
                        or type(item.get("needs_attention")) is not bool
                        or "last_seen_at" not in item
                        or (
                            item["last_seen_at"] is not None
                            and (
                                type(item["last_seen_at"]) not in (int, float)
                                or not math.isfinite(item["last_seen_at"])
                                or item["last_seen_at"] < 0
                            )
                        )
                        or "invocation_id" not in item
                        or (
                            item["invocation_id"] is not None
                            and not _is_nonempty_str(item["invocation_id"], max_length=64)
                        )
                        or "last_known_state" not in item
                        or item["last_known_state"] not in _SAFE_LAST_KNOWN_STATES
                        or "needed_action" not in item
                        or (
                            item["needed_action"] is not None
                            and (
                                not isinstance(item["needed_action"], str)
                                or len(item["needed_action"]) > 500
                            )
                        )
                        or not isinstance(item.get("unresolved_tasks"), list)
                    ):
                        raise ValueError
                    unresolved = []
                    for entry in item["unresolved_tasks"]:
                        if (
                            not isinstance(entry, dict)
                            or set(entry) != {"task_key", "handoff_id", "invocation_id"}
                            or not _is_nonempty_str(entry["task_key"])
                            or (
                                entry["handoff_id"] is not None
                                and not _is_nonempty_str(entry["handoff_id"])
                            )
                            or (
                                entry["invocation_id"] is not None
                                and not _is_nonempty_str(entry["invocation_id"], max_length=64)
                            )
                        ):
                            raise ValueError
                        unresolved.append(
                            {
                                "task_key": entry["task_key"],
                                "handoff_id": entry["handoff_id"],
                                "invocation_id": entry["invocation_id"],
                            }
                        )
                    items.append(
                        {
                            "project_id": item["project_id"],
                            "connection_id": item["connection_id"],
                            "status": item["status"],
                            "connection_state": item["connection_state"],
                            "needs_attention": item["needs_attention"],
                            "last_seen_at": item["last_seen_at"],
                            "invocation_id": item["invocation_id"],
                            "last_known_state": item["last_known_state"],
                            "needed_action": item["needed_action"],
                            "unresolved_tasks": unresolved,
                        }
                    )
                return safe({"items": items})
            encoded: str | bytes
            if name == "schedule.list":
                # The registered dispatcher serializes list handlers as {items: [...]};
                # validate the actual wire contract as well as its canonical row model.
                if not isinstance(raw, dict) or set(raw) != {"items"}:
                    raise ValueError
                encoded = json.dumps(raw["items"])
            else:
                encoded = response.content
            result = TypeAdapter(catalogue_schedule_spec(path).output_model).validate_json(
                encoded, strict=True
            )
            value = TypeAdapter(catalogue_schedule_spec(path).output_model).dump_python(
                result, mode="json"
            )
            if name == "workflowTemplate.list":
                if any(
                    item["project_id"] not in {None, args["project_id"]}
                    for item in value["templates"]
                ):
                    raise ValueError
                return safe(
                    {
                        "templates": [
                            {"key": item["key"], "name": item["name"]}
                            for item in value["templates"]
                        ],
                        "include_shadowed": False,
                    }
                )
            rows = (
                value
                if name == "schedule.list"
                else value["items"]
                if name == "schedule.runs"
                else []
            )
            if name in {"schedule.set", "schedule.toggle", "schedule.remove"}:
                if value["project_id"] != args["project_id"]:
                    raise ValueError
                rows = [value["data"]]
            for row in rows:
                if (
                    type(row.get("project_id")) is not int
                    or row["project_id"] != args["project_id"]
                ):
                    raise ValueError
                if (
                    name in {"schedule.toggle", "schedule.remove"}
                    and row.get("id", row.get("job_id")) != args["job_id"]
                ):
                    raise ValueError
                if name == "schedule.remove" and row.get("removed") is not True:
                    raise ValueError
                if name == "schedule.set":
                    from stackos.repositories.projects import ScheduleConfiguration

                    expected = ScheduleConfiguration.model_validate(
                        {
                            key: val
                            for key, val in args.items()
                            if key in ScheduleConfiguration.model_fields
                        }
                    ).model_dump(mode="json")
                    if any(row[key] != expected[key] for key in expected):
                        raise ValueError
                if name == "schedule.toggle" and row["enabled"] is not args["enabled"]:
                    raise ValueError
                if (
                    name == "schedule.runs"
                    and args.get("schedule_id") is not None
                    and row["schedule_id"] != args["schedule_id"]
                ):
                    raise ValueError
                execution = row.get("execution_json")
                if execution:
                    # Legacy local targets are never disclosed through the catalogue.
                    row["execution_json"] = {
                        k: v for k, v in execution.items() if k in {"connection_id", "host_key"}
                    }
            return safe({"items": value} if name == "schedule.list" else value)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise SessionFailure(503, "server_unavailable") from None

    def _content_response(
        self, response: httpx.Response, saved: NativeSession, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Publish only a complete, request-bound canonical server content receipt."""
        from datetime import UTC, datetime

        from stackos.artifacts.redaction import redact_secrets
        from stackos.operations.tracker.schemas import TrackerUpdateTaskContentInput
        from stackos.repositories.tracker.schema import (
            TrackerServerTaskContentOut,
            TrackerTaskInputOut,
        )
        from stackos.repositories.tracker.utils import _clean_text, content_request_sha256
        from stackos.secret_refs import redact_secret_values

        def timestamp(value: Any) -> datetime:
            if not isinstance(value, str):
                raise ValueError
            parsed = datetime.fromisoformat(value)
            return parsed.astimezone(UTC).replace(tzinfo=None) if parsed.tzinfo else parsed

        try:
            # Admission and the repository use this model's datetime semantics,
            # including canonical numeric timestamp strings. Keep the submitted
            # arguments intact while interpreting their timestamp identically.
            submitted = TrackerUpdateTaskContentInput.model_validate(params)
            body = response.json()
            if not isinstance(body, dict) or set(body) != {"data", "run_id", "project_id"}:
                raise ValueError
            data = body["data"]
            if not isinstance(data, dict) or set(data) != {
                "task",
                "rev",
                "input",
                "idempotency_key",
                "request_sha256",
                "replayed",
            }:
                raise ValueError
            task = data["task"]
            if not isinstance(task, dict) or set(task) != set(
                TrackerServerTaskContentOut.model_fields
            ):
                raise ValueError
            TrackerServerTaskContentOut.model_validate(task)
            if (
                body["run_id"] is not None
                or type(body["project_id"]) is not int
                or body["project_id"] != params["project_id"]
                or type(task["id"]) is not int
                or task["id"] <= 0
                or type(task["project_id"]) is not int
                or task["project_id"] != params["project_id"]
                or task["key"] != params["task_key"]
                or (task["description"] is not None and not isinstance(task["description"], str))
                or (isinstance(task["description"], str) and len(task["description"]) > 20000)
                or (
                    "description" in params
                    and task["description"] != _clean_text(params["description"])
                )
                or type(data["rev"]) is not int
                or data["rev"] <= 0
                or type(data["replayed"]) is not bool
                or data["idempotency_key"] != params["idempotency_key"]
                or timestamp(task["updated_at"])
                <= timestamp(submitted.expected_updated_at.isoformat())
            ):
                raise ValueError
            expected_hash = content_request_sha256(
                project_id=params["project_id"],
                task_key=params["task_key"],
                expected_updated_at=submitted.expected_updated_at,
                description=params.get("description"),
                additional_input=params.get("additional_input"),
                environment_id=saved.environment_id,
                user_id=saved.user_id,
            )
            if data["request_sha256"] != expected_hash:
                raise ValueError
            item = data["input"]
            if "additional_input" not in params:
                if item is not None:
                    raise ValueError
            else:
                if (
                    not isinstance(item, dict)
                    or set(item) != set(TrackerTaskInputOut.model_fields)
                    or not all(isinstance(item[key], str) for key in item)
                    or item["id"] != params["idempotency_key"]
                    or item["actor"] != f"server-user:{saved.environment_id}:{saved.user_id}"
                    or item["text"] != _clean_text(params["additional_input"])
                    or timestamp(item["created_at"]) != timestamp(task["updated_at"])
                ):
                    raise ValueError
                TrackerTaskInputOut.model_validate(item)
            cookie = saved.cookie.get_secret_value()
            safe = redact_secrets(
                redact_secret_values(
                    body, (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())
                )
            )
            if safe != body:
                raise ValueError
            return body
        except (ValueError, TypeError, KeyError, OverflowError):
            raise SessionFailure(503, "server_unavailable") from None

    def _work_operation_response(
        self,
        response: httpx.Response,
        saved: NativeSession,
        path: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate canonical Work, delivery, abort and reconcile success payloads."""
        from stackos.artifacts.redaction import redact_secrets
        from stackos.mcp.contract import WriteEnvelope
        from stackos.operations.run_plans.schemas import RunPlanAbortOut
        from stackos.operations.tracker.schemas import (
            TrackerPlaceTaskInput,
            TrackerReorderTaskInput,
            TrackerUpdateTaskPriorityInput,
        )
        from stackos.repositories.tracker.inspection_schema import (
            TaskActivityOut,
            TaskResultsOut,
        )
        from stackos.repositories.tracker.mutations import board_request_sha256
        from stackos.repositories.tracker.schema import (
            TrackerMutationOut,
            TrackerTaskBoardOut,
        )
        from stackos.secret_refs import redact_secret_values

        cookie = saved.cookie.get_secret_value()
        secrets = (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())

        def finish(payload: dict[str, Any]) -> dict[str, Any]:
            if redact_secret_values(payload, secrets) != payload:
                raise ValueError("native session secret disclosed")
            return redact_secrets(payload)

        try:
            body = response.json()
            if not isinstance(body, dict):
                raise ValueError
            name = WORK_OPERATION_PATHS[path]
            if name in BOARD_OPERATION_NAMES:
                if set(body) != {"data", "run_id", "project_id"}:
                    raise ValueError
                if (
                    body["run_id"] is not None
                    or type(body["project_id"]) is not int
                    or body["project_id"] != params["project_id"]
                ):
                    raise ValueError
                WriteEnvelope[TrackerTaskBoardOut].model_validate(body)
                data = body["data"]
                if (
                    not isinstance(data, dict)
                    or type(data.get("rev")) is not int
                    or data["rev"] <= 0
                    or type(data.get("replayed")) is not bool
                    or type(data.get("changed")) is not bool
                    or data.get("idempotency_key") != params["idempotency_key"]
                ):
                    raise ValueError
                task = data.get("task")
                if (
                    not isinstance(task, dict)
                    or type(task.get("project_id")) is not int
                    or task["project_id"] != params["project_id"]
                    or task.get("key") != params["task_key"]
                ):
                    raise ValueError
                submitted_board: (
                    TrackerUpdateTaskPriorityInput | TrackerReorderTaskInput | TrackerPlaceTaskInput
                ) = (
                    TrackerUpdateTaskPriorityInput.model_validate(params)
                    if name == "tracker.updateTaskPriority"
                    else TrackerReorderTaskInput.model_validate(params)
                    if name == "tracker.reorderTask"
                    else TrackerPlaceTaskInput.model_validate(params)
                )
                expected_hash = board_request_sha256(
                    project_id=params["project_id"],
                    task_key=params["task_key"],
                    expected_status=submitted_board.expected_status,
                    expected_updated_at=submitted_board.expected_updated_at,
                    priority_key=params.get("priority_key"),
                    board_column=params.get("board_column"),
                    anchor_task_key=params.get("anchor_task_key"),
                    placement=params.get("placement"),
                    environment_id=saved.environment_id,
                    user_id=saved.user_id,
                )
                if data.get("request_sha256") != expected_hash:
                    raise ValueError
                return finish(body)
            if name == "tracker.createTask":
                if set(body) != {"data", "run_id", "project_id"}:
                    raise ValueError
                if (
                    body["run_id"] is not None
                    or type(body["project_id"]) is not int
                    or body["project_id"] != params["project_id"]
                ):
                    raise ValueError
                WriteEnvelope[TrackerMutationOut].model_validate(body)
                data = body["data"]
                task = data.get("task")
                tracker = data.get("tracker")
                if (
                    not isinstance(task, dict)
                    or not isinstance(tracker, dict)
                    or task.get("project_id") != params["project_id"]
                    or tracker.get("project_id") != params["project_id"]
                    or any(
                        ticket.get("project_id") != params["project_id"]
                        for ticket in (data.get("tickets") or [])
                    )
                ):
                    raise ValueError
                return finish(body)
            if name == "tracker.taskActivity":
                TaskActivityOut.model_validate(body)
                if (
                    type(body.get("project_id")) is not int
                    or body["project_id"] != params["project_id"]
                    or body.get("task_key") != params["task_key"]
                    or any(item.get("task_key") != params["task_key"] for item in body["items"])
                ):
                    raise ValueError
                return finish(body)
            if name == "tracker.taskResults":
                TaskResultsOut.model_validate(body)
                if (
                    type(body.get("project_id")) is not int
                    or body["project_id"] != params["project_id"]
                    or body.get("task_key") != params["task_key"]
                ):
                    raise ValueError
                requested_kind = params.get("source_kind")
                if requested_kind is not None and body.get("source_kind") != requested_kind:
                    raise ValueError
                for item in body["items"]:
                    if requested_kind is not None and item.get("source_kind") != requested_kind:
                        raise ValueError
                    if item.get("data", {}).get("project_id") != params["project_id"]:
                        raise ValueError
                return finish(body)
            if name == "tracker.startDelivery":
                if set(body) != {"data", "run_id", "project_id"}:
                    raise ValueError
                if (
                    body["run_id"] is not None
                    or type(body["project_id"]) is not int
                    or body["project_id"] != params["project_id"]
                ):
                    raise ValueError
                data = body["data"]
                allowed_receipt = {
                    "task_key",
                    "status",
                    "ticket_key",
                    "job_ref",
                    "run_plan_id",
                    "step_id",
                    "recommended_tool",
                    "message",
                }
                if (
                    not isinstance(data, dict)
                    or set(data) - allowed_receipt
                    or data.get("task_key") != params["task_key"]
                    or data.get("status") not in {"queued", "running", "stopped", "complete"}
                    or not _is_nonempty_str(data.get("job_ref"))
                    or (
                        data.get("ticket_key") is not None
                        and not isinstance(data["ticket_key"], str)
                    )
                    or (
                        data.get("run_plan_id") is not None and type(data["run_plan_id"]) is not int
                    )
                    or (
                        params.get("run_plan_id") is not None
                        and data.get("run_plan_id") != params["run_plan_id"]
                    )
                    or (data.get("step_id") is not None and not isinstance(data["step_id"], str))
                    or (
                        params.get("step_id") is not None
                        and data.get("step_id") != params["step_id"]
                    )
                ):
                    raise ValueError
                return finish(body)
            if name == "runPlan.abort":
                if set(body) != {"data", "run_id", "project_id"}:
                    raise ValueError
                if (
                    type(body["project_id"]) is not int
                    or body["project_id"] != params["project_id"]
                ):
                    raise ValueError
                WriteEnvelope[RunPlanAbortOut].model_validate(body)
                data = body["data"]
                cancellation = data.get("cancellation")
                if (
                    data.get("project_id") != params["project_id"]
                    or data.get("id") != params["run_plan_id"]
                    or data.get("status") != "aborted"
                    or not isinstance(cancellation, dict)
                    or set(cancellation)
                    != {
                        "status",
                        "invocation_count",
                        "stopped_count",
                        "prevented_count",
                        "external_sessions_terminated",
                    }
                    or cancellation["status"] not in _SAFE_CANCELLATION_STATUSES
                    or any(
                        type(cancellation[k]) is not int or cancellation[k] < 0
                        for k in ("invocation_count", "stopped_count", "prevented_count")
                    )
                    or type(cancellation["external_sessions_terminated"]) is not bool
                ):
                    raise ValueError
                return finish(body)
            if name == "tracker.rejectTask":
                if set(body) != {"data", "run_id", "project_id"}:
                    raise ValueError
                if (
                    body["run_id"] is not None
                    or type(body["project_id"]) is not int
                    or body["project_id"] != params["project_id"]
                ):
                    raise ValueError
                WriteEnvelope[TrackerMutationOut].model_validate(body)
                data = body["data"]
                task = data.get("task")
                tracker = data.get("tracker")
                if (
                    not isinstance(task, dict)
                    or not isinstance(tracker, dict)
                    or task.get("project_id") != params["project_id"]
                    or task.get("key") != params["task_key"]
                    or task.get("status") != "aborted"
                    or tracker.get("project_id") != params["project_id"]
                    or any(
                        ticket.get("project_id") != params["project_id"]
                        for ticket in (data.get("tickets") or [])
                    )
                ):
                    raise ValueError
                return finish(body)
            if name == "localRuntime.reconcile":
                if (
                    set(body) != {"task_key", "connection_id", "reconciled"}
                    or body["task_key"] != params["task_key"]
                    or body["connection_id"] != params["connection_id"]
                    or body["reconciled"] is not True
                ):
                    raise ValueError
                return finish(body)
            raise ValueError
        except (ValueError, TypeError, KeyError, OverflowError):
            raise SessionFailure(503, "server_unavailable") from None

    def load(self) -> NativeSession:
        LocalConnectionStore(self.settings.state_dir)._directory()
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd) as stream:
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                ):
                    raise ValueError("client session must be private and owned by this user")
                saved = NativeSession.model_validate_json(stream.read())
        except FileNotFoundError:
            raise ValueError("sign in with `stackos login` for the selected environment") from None
        except ValueError:
            raise ValueError("invalid private client session; sign in explicitly") from None
        if (saved.server_url, saved.environment_id) != (self.origin, self.settings.environment_id):
            raise ValueError("client session belongs to another server or environment")
        return saved

    def save(self, client: httpx.Client, identity: dict[str, Any]) -> None:
        if identity.get("environment_id") != self.settings.environment_id or not identity.get(
            "user_id"
        ):
            raise ValueError("signed-in environment differs from the selected environment")
        # Keep only the opaque StackOS session cookie issued by this response.
        from stackos.auth import session_cookie_name

        name = session_cookie_name(self.settings)
        value = client.cookies.get(name)
        if not value or not identity.get("csrf_token"):
            raise ValueError("selected server did not issue a StackOS session")
        saved = NativeSession(
            server_url=self.origin,
            environment_id=identity["environment_id"],
            user_id=identity["user_id"],
            cookie=SecretStr(f"{name}={value}"),
            csrf_token=SecretStr(identity["csrf_token"]),
        )
        # Reuse the connection store's private-directory boundary.
        LocalConnectionStore(self.settings.state_dir)._directory()
        payload = saved.model_dump(mode="json")
        payload["cookie"] = saved.cookie.get_secret_value()
        payload["csrf_token"] = saved.csrf_token.get_secret_value()
        write_private_text(self.path, json.dumps(payload))

    def headers(
        self,
        *,
        require_connection: bool = False,
        folder: Path | None = None,
        expected_binding: LocalBinding | None = None,
    ) -> dict[str, str]:
        binding = None
        if require_connection:
            store = LocalConnectionStore(self.settings.state_dir)
            binding = store.resolve(
                connection_id=expected_binding.connection_id if expected_binding else None,
                folder=folder or Path.cwd(),
            )
            if binding is None:
                raise ValueError("connect this computer and existing folder with `stackos connect`")
            if expected_binding is not None and binding != expected_binding:
                raise ValueError("computer binding changed; start a new bridge explicitly")
        saved = self.load()
        if binding is not None and any(
            getattr(binding, key) != getattr(saved, key)
            for key in ("server_url", "environment_id", "user_id")
        ):
            raise ValueError("computer binding differs from the signed-in identity")
        headers = self._headers(saved)
        with httpx.Client(
            headers=headers, timeout=15, follow_redirects=False, trust_env=False
        ) as client:
            response = client.get(f"{self.origin}/api/v1/auth/session")
            if response.status_code != 200:
                raise ValueError("server session expired or unavailable; sign in explicitly")
            identity = response.json()
            if identity.get("status") != "authenticated":
                raise ValueError("complete account recovery and sign in explicitly")
            if any(
                identity.get(key) != getattr(saved, key) for key in ("environment_id", "user_id")
            ):
                raise ValueError("selected server session identity changed")
            if require_connection:
                assert binding is not None
                store.require_binding(binding)
                check_connection(client, binding)
        return headers
