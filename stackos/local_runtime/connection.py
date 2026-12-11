"""Deliberate folder binding on this computer, using server-owned authorization."""

from __future__ import annotations

import fcntl
import json
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from io import TextIOWrapper
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from stackos.logging import request_id_var
from stackos.validation_errors import is_safe_request_id


class LocalBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    server_url: str
    environment_id: str
    user_id: str
    project_id: int = Field(gt=0)
    connection_id: str
    credential: SecretStr
    root: str
    root_device: int
    root_inode: int


class BindingCollection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: int
    bindings: list[LocalBinding]

    def validated(self) -> list[LocalBinding]:
        if self.schema_version != 1:
            raise ValueError("unsupported connection collection version")
        common = {(b.server_url, b.environment_id, b.user_id) for b in self.bindings}
        if len(common) > 1 or any(
            len({key(b) for b in self.bindings}) != len(self.bindings)
            for key in (
                lambda b: b.project_id,
                lambda b: b.connection_id,
                lambda b: b.root,
                lambda b: (b.root_device, b.root_inode),
            )
        ):
            raise ValueError("conflicting computer binding collection")
        for b in self.bindings:
            if (
                server_origin(b.server_url) != b.server_url
                or not all(
                    (b.environment_id, b.user_id, b.connection_id, b.credential.get_secret_value())
                )
                or not Path(b.root).is_absolute()
            ):
                raise ValueError("invalid computer binding identity")
        return self.bindings


def server_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or (parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"})
    ):
        raise ValueError("select an exact HTTPS server origin or isolated loopback HTTP origin")
    return value.rstrip("/")


def chosen_folder(folder: Path) -> tuple[Path, os.stat_result]:
    try:
        root = folder.expanduser().resolve(strict=True)
        info = root.stat()
    except OSError:
        raise ValueError("choose an existing local project folder") from None
    if not stat.S_ISDIR(info.st_mode) or root == Path(root.anchor):
        raise ValueError("choose an existing local project folder")
    return root, info


class LocalConnectionStore:
    """A private local config file, scoped by an explicitly selected state dir."""

    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir.expanduser().absolute() / "connection.json"

    def _directory(self) -> None:
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        info = self.path.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("runtime state directory must be private and owned by this user")

    def load_all(self) -> list[LocalBinding]:
        self._directory()
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return []
        with os.fdopen(fd) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("runtime connection file must be private and owned by this user")

            # A malformed/incomplete record stops; it never silently reconnects.
            def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
                result: dict[str, Any] = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate computer binding field")
                    result[key] = value
                return result

            raw = json.load(stream, object_pairs_hook=unique)
            if isinstance(raw, dict) and "schema_version" not in raw and "bindings" not in raw:
                return BindingCollection(
                    schema_version=1, bindings=[LocalBinding.model_validate(raw)]
                ).validated()
            return BindingCollection.model_validate(raw).validated()

    def resolve(
        self,
        *,
        connection_id: str | None = None,
        project_id: int | None = None,
        folder: Path | None = None,
    ) -> LocalBinding | None:
        records = self.load_all()
        root = str(chosen_folder(folder)[0]) if folder is not None else None
        matches = [
            b
            for b in records
            if (connection_id is None or b.connection_id == connection_id)
            and (project_id is None or b.project_id == project_id)
            and (root is None or b.root == root)
        ]
        explicit = any(v is not None for v in (connection_id, project_id, folder))
        if len(matches) > 1 or (not matches and explicit):
            raise ValueError("select one exact retained computer binding")
        binding = matches[0] if matches else None
        if binding is not None and folder is not None:
            self.require_folder(binding, folder)
        return binding

    def load(self) -> LocalBinding | None:
        return self.resolve()

    @contextmanager
    def mutation(self) -> Iterator[None]:
        self._directory()
        fd = os.open(self.path.with_suffix(".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("runtime connection lock must be private and owned by this user")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def replace(self, bindings: list[LocalBinding]) -> None:
        """Caller holds mutation lock. Errors after replace do not imply rollback."""
        BindingCollection(schema_version=1, bindings=bindings).validated()
        self._directory()
        if not bindings:
            self.path.unlink(missing_ok=True)
        else:
            payloads = []
            for b in bindings:
                payload = b.model_dump(mode="json")
                payload["credential"] = b.credential.get_secret_value()
                payloads.append(payload)
            fd, name = tempfile.mkstemp(prefix=".connection-", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w") as stream:
                    json.dump({"schema_version": 1, "bindings": payloads}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, self.path)
            finally:
                Path(name).unlink(missing_ok=True)
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @contextmanager
    def reserve(self) -> Iterator[TextIOWrapper]:
        self._directory()
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w") as stream:
                yield stream
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            self.path.unlink()
            raise

    def require_folder(self, binding: LocalBinding, folder: Path) -> Path:
        root, info = chosen_folder(folder)
        if (str(root), info.st_dev, info.st_ino) != (
            binding.root,
            binding.root_device,
            binding.root_inode,
        ):
            raise ValueError("local folder binding changed; explicitly disconnect and choose again")
        return root

    def require_binding(self, binding: LocalBinding) -> Path:
        """Retain the exact admitted identity, including its opaque credential.

        Compare models rather than redacted serialization: two different secrets
        have the same display value. No binding field is exposed on refusal.
        """
        try:
            current = self.resolve(connection_id=binding.connection_id)
        except (ValueError, OSError):
            raise ValueError(
                "local computer binding unavailable; reconciliation required"
            ) from None
        if current != binding:
            raise ValueError("local computer binding changed; reconciliation required")
        return self.require_folder(binding, Path(binding.root))


class UpstreamUnavailable(ValueError):
    """Finite temporary service unavailability; never authorization."""


def _extract_client_secrets(
    client: Any,
    credential: SecretStr | None,
) -> list[str]:
    secrets: list[str] = []
    if credential is not None:
        raw = credential.get_secret_value()
        if raw:
            secrets.append(raw)
    client_headers = getattr(client, "headers", None)
    if client_headers is not None and hasattr(client_headers, "items"):
        for key, raw_value in client_headers.items():
            if not isinstance(key, str) or not isinstance(raw_value, str):
                continue
            lower = key.lower()
            if lower == "authorization":
                if raw_value:
                    secrets.append(raw_value)
                scheme_token = raw_value.partition(" ")[2].strip()
                if scheme_token:
                    secrets.append(scheme_token)
            elif lower == "x-csrf-token":
                if raw_value:
                    secrets.append(raw_value)
                stripped = raw_value.strip()
                if stripped:
                    secrets.append(stripped)
            elif lower == "cookie":
                if raw_value:
                    secrets.append(raw_value)
                for segment in raw_value.split(";"):
                    part = segment.strip()
                    if not part:
                        continue
                    secrets.append(part)
                    _, sep, cookie_val = part.partition("=")
                    if sep and cookie_val.strip():
                        secrets.append(cookie_val.strip())
    return [sec for sec in dict.fromkeys(secrets) if sec]


def _call(
    client: Any,
    origin: str,
    name: str,
    arguments: dict[str, Any],
    credential: SecretStr | None = None,
) -> dict[str, Any]:
    headers = {"Origin": origin}
    if credential is not None:
        headers["Authorization"] = f"Bearer {credential.get_secret_value()}"
    active_trace_id = request_id_var.get()
    secrets = _extract_client_secrets(client, credential)
    if (
        isinstance(active_trace_id, str)
        and is_safe_request_id(active_trace_id)
        and not any(sec in active_trace_id for sec in secrets)
    ):
        headers["X-Request-Id"] = active_trace_id
        headers["X-Trace-Id"] = active_trace_id
    response = client.post(
        f"{origin}/api/v1/operations/localRuntime.{name}/call",
        json={"arguments": arguments | {"response_mode": "raw"}},
        headers=headers,
        follow_redirects=False,
    )
    if response.status_code in (502, 503, 504):
        raise UpstreamUnavailable("selected server temporarily unavailable")
    if response.status_code != 200:
        raise ValueError(f"computer authorization {name} refused (HTTP {response.status_code})")
    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("invalid computer authorization response")
    return result


def check_connection(client: Any, binding: LocalBinding) -> dict[str, Any]:
    result = _call(
        client,
        binding.server_url,
        "status",
        {
            "project_id": binding.project_id,
            "connection_id": binding.connection_id,
        },
        binding.credential,
    )
    if (
        any(
            result.get(key) != getattr(binding, key)
            for key in ("server_url", "environment_id", "user_id", "project_id", "connection_id")
        )
        or result.get("status") != "authorized"
    ):
        raise ValueError("computer authorization is stale or belongs to another identity")
    return result


def connect(
    client: Any,
    store: LocalConnectionStore,
    *,
    server_url: str,
    environment_id: str,
    project_id: int,
    folder: Path,
) -> LocalBinding:
    """Use a signed-in StackOS client; require exact identity before any reuse."""
    origin = server_origin(server_url)
    root, info = chosen_folder(folder)
    session_response = client.get(
        f"{origin}/api/v1/auth/session", headers={"Origin": origin}, follow_redirects=False
    )
    if session_response.status_code != 200:
        raise ValueError("sign in to the selected StackOS server first")
    identity = session_response.json()
    if identity.get("environment_id") != environment_id or not identity.get("user_id"):
        raise ValueError("signed-in environment differs from the selected environment")
    with store.mutation():
        records = store.load_all()
        expected_owner = (origin, environment_id, identity["user_id"])
        if any((b.server_url, b.environment_id, b.user_id) != expected_owner for b in records):
            raise ValueError("existing local binding belongs to another owner/environment")
        for b in records:
            if b.project_id == project_id:
                store.require_folder(b, root)
                check_connection(client, b)
                return b
            if b.root == str(root) or (b.root_device, b.root_inode) == (info.st_dev, info.st_ino):
                raise ValueError("existing folder belongs to another project")
        issued = _call(client, origin, "authorize", {"project_id": project_id})
        binding = LocalBinding(
            **{
                key: issued[key]
                for key in (
                    "server_url",
                    "environment_id",
                    "user_id",
                    "project_id",
                    "connection_id",
                    "credential",
                )
            },
            root=str(root),
            root_device=info.st_dev,
            root_inode=info.st_ino,
        )
        try:
            if (
                binding.server_url,
                binding.environment_id,
                binding.user_id,
                binding.project_id,
            ) != (origin, environment_id, identity["user_id"], project_id):
                raise ValueError("server authorization identity changed during connection")
            store.require_folder(binding, root)
            check_connection(client, binding)
            store.replace([*records, binding])
        except BaseException:
            # A directory fsync may fail after atomic replace. Never revoke a
            # credential still persisted locally, or guess after a failed read.
            try:
                persisted = store.load_all()
            except (ValueError, OSError):
                raise ValueError(
                    "connection persistence uncertain; reconciliation required"
                ) from None
            if persisted == records:
                try:
                    _call(
                        client,
                        origin,
                        "revoke",
                        {
                            "project_id": binding.project_id,
                            "connection_id": binding.connection_id,
                        },
                        binding.credential,
                    )
                except (ValueError, httpx.HTTPError):
                    raise ValueError(
                        "connection compensation unconfirmed; reconciliation required"
                    ) from None
            elif persisted != [*records, binding]:
                raise ValueError(
                    "connection persistence uncertain; reconciliation required"
                ) from None
            raise
    return binding


class DisconnectPersistenceError(ValueError):
    """Confirmed revocation with a separate, safely described local write failure."""


def disconnect(client: Any, store: LocalConnectionStore, *, project_id: int | None = None) -> None:
    # The owner's session may revoke an already-revoked connection. Use it when
    # available; never erase local identity on unconfirmed network failure.
    with store.mutation():
        records = store.load_all()
        binding = store.resolve(project_id=project_id)
        if binding is None:
            return
        _call(
            client,
            binding.server_url,
            "revoke",
            {
                "project_id": binding.project_id,
                "connection_id": binding.connection_id,
            },
        )
        remaining = [b for b in records if b != binding]
        try:
            store.replace(remaining)
        except (ValueError, OSError):
            # Replacement (or last-binding unlink) can publish before directory
            # fsync fails. Keep the mutation lock through the exact reread; do
            # not infer rollback from an exception or repeat a confirmed revoke.
            message = "local persistence state is uncertain"
            try:
                persisted = store.load_all()
            except (ValueError, OSError):
                pass
            else:
                if persisted == records:
                    message = "local binding retained, but local persistence failed"
                elif persisted == remaining:
                    message = "local binding removed, but filesystem durability is unconfirmed"
            raise DisconnectPersistenceError(
                f"Computer authorization revoked; {message}. Reconciliation required."
            ) from None
