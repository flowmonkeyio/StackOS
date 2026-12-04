"""Private native-client custody of the selected StackOS session, never Supabase tokens."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from secrets import compare_digest
from typing import Any, Literal, get_args

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr

from stackos.config import Settings
from stackos.local_runtime.connection import (
    LocalBinding,
    LocalConnectionStore,
    check_connection,
    server_origin,
)

CONTENT_PATH: Literal["/api/v1/operations/tracker.updateTaskContent/call"] = (
    "/api/v1/operations/tracker.updateTaskContent/call"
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


def catalogue_schedule_spec(path: str):
    from stackos.operations import local_runtime, project_setup, workflow_templates

    name = SCHEDULE_PATHS[path]
    return next(
        spec
        for module in (project_setup, workflow_templates, local_runtime)
        for spec in module.operation_specs()
        if spec.name == name
    )


def catalogue_schedule_arguments(path: str, body: object) -> dict:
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


def catalogue_content_arguments(body: object) -> dict:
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


def catalogue_work_arguments(body: object) -> dict:
    """Admit the finite index or focused UI read before attaching credentials."""
    from stackos.operations.tracker.schemas import TrackerGetInput

    if not isinstance(body, dict) or set(body) != {"arguments"}:
        raise ValueError("invalid work envelope")
    args = body["arguments"]
    keys = {
        "project_id",
        "response_mode",
        "projection",
        "task_index_only",
        "include_graph",
        "metric_demand",
    }
    if not isinstance(args, dict) or set(args) not in (keys, keys | {"task_key"}):
        raise ValueError("invalid work arguments")
    focused = "task_key" in args
    if (
        type(args["project_id"]) is not int
        or not 1 <= args["project_id"] <= 2**53 - 1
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
    if focused and (
        not isinstance(args["task_key"], str) or not args["task_key"].strip() or task_keys != []
    ):
        raise ValueError("invalid focused task")
    if (
        demand["ticket_keys"] != []
        or not isinstance(task_keys, list)
        or len(task_keys) > 200
        or any(not isinstance(key, str) or not key.strip() for key in task_keys)
        or len(set(task_keys)) != len(task_keys)
    ):
        raise ValueError("invalid task demand")
    TrackerGetInput.model_validate(args)
    return args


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
        self, status: int, code: str, *, body: dict | None = None, request_id: str | None = None
    ):
        super().__init__(code)
        self.status = status
        self.code = code
        self.body = body
        self.request_id = request_id


class ServerSession:
    def __init__(self, settings: Settings):
        if settings.process_role not in {"runtime", "server"} or not settings.server_url:
            raise ValueError("select an online environment file first")
        self.settings = settings
        self.origin = server_origin(settings.server_url)
        self.path = settings.state_dir / "client-session.json"

    @contextmanager
    def _write_lock(self):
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
    def _headers(saved: NativeSession) -> dict[str, str]:
        return {
            "Origin": saved.server_url,
            "Cookie": saved.cookie.get_secret_value(),
            "X-CSRF-Token": saved.csrf_token.get_secret_value(),
        }

    def _response(self, response: httpx.Response) -> dict:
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

    def login(self, email: str, password: str) -> dict:
        saved = self.snapshot()
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            body = self._response(
                client.post(
                    self.origin + "/api/v1/auth/login",
                    headers={"Origin": self.origin},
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

    def _identity(self, body: dict, saved: NativeSession) -> dict:
        if body.get("status") != "authenticated":
            raise SessionFailure(403, "password_reset_required")
        if any(
            body.get(key) != getattr(saved, key) for key in ("environment_id", "user_id")
        ) or not compare_digest(
            str(body.get("csrf_token", "")).encode(), saved.csrf_token.get_secret_value().encode()
        ):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        return {key: body[key] for key in ("status", "user_id", "environment_id", "csrf_token")}

    def catalogue_request(
        self,
        action: Literal["session", "refresh", "logout"],
        *,
        csrf: str | None = None,
    ) -> dict:
        if action not in {"session", "refresh", "logout"}:
            raise ValueError("unsupported auth action")
        saved = self.load()
        if action != "session" and not compare_digest(
            (csrf or "").encode(), saved.csrf_token.get_secret_value().encode()
        ):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        headers = self._headers(saved)
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:

            def read(method: str, path: str, **kwargs) -> dict:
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
        params: dict | None = None,
    ) -> dict:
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
        elif (method, path) == ("GET", "/api/v1/projects"):
            payload = {"params": params}
        else:
            raise ValueError("unsupported data route")
        saved = self.load()
        if not compare_digest((csrf or "").encode(), saved.csrf_token.get_secret_value().encode()):
            raise SessionFailure(401, "session_invalid_sign_in_required")
        with httpx.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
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

    def _data_response(
        self,
        response: httpx.Response,
        saved: NativeSession,
        path: str,
        *,
        params: dict | None = None,
    ) -> dict:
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
            return self._response(response)
        try:
            raw = response.json()
        except ValueError:
            raise SessionFailure(503, "server_unavailable") from None
        if not isinstance(raw, dict):
            raise SessionFailure(503, "server_unavailable")
        if isinstance(raw.get("detail"), dict):
            # Auth refuses remain distinct, but only recognized finite codes survive.
            code = raw["detail"].get("code")
            if (
                response.status_code in {401, 403, 429}
                and isinstance(code, str)
                and code
                in {
                    "session_expired_or_invalid",
                    "session_invalid",
                    "session_invalid_sign_in_required",
                    "authentication_failed",
                    "password_reset_required",
                    "retry_later",
                }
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
        }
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
        if (
            path != CONTENT_PATH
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

    def _schedule_response(self, response, saved, path, args) -> dict:
        from pydantic import TypeAdapter

        from stackos.artifacts.redaction import redact_secrets
        from stackos.secret_refs import redact_secret_values

        cookie = saved.cookie.get_secret_value()
        secrets = (cookie, cookie.partition("=")[2], saved.csrf_token.get_secret_value())

        def safe(value):
            return redact_secrets(redact_secret_values(value, secrets))

        try:
            raw = response.json()
            name = SCHEDULE_PATHS[path]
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
            if name == "localRuntime.list":
                if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
                    raise ValueError
                items = []
                for item in raw["items"]:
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
                    ):
                        raise ValueError
                    items.append(
                        {
                            key: item[key]
                            for key in ("project_id", "connection_id", "status", "connection_state")
                        }
                    )
                return safe({"items": items})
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
        self, response: httpx.Response, saved: NativeSession, params: dict
    ) -> dict:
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

        def timestamp(value):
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

    def save(self, client: httpx.Client, identity: dict) -> None:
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
        fd, temporary = tempfile.mkstemp(prefix=".client-session-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                payload = saved.model_dump(mode="json")
                payload["cookie"] = saved.cookie.get_secret_value()
                payload["csrf_token"] = saved.csrf_token.get_secret_value()
                json.dump(payload, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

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
        headers = {
            "Origin": self.origin,
            "Cookie": saved.cookie.get_secret_value(),
            "X-CSRF-Token": saved.csrf_token.get_secret_value(),
        }
        with httpx.Client(headers=headers, timeout=15, follow_redirects=False) as client:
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
