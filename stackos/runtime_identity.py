"""Lightweight stdlib-only build and runtime identity helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4


def build_identity() -> dict[str, str | None]:
    """Package identity, not publication or source-revision attestation."""
    from stackos import __version__

    result: dict[str, str | None] = {
        "version": __version__,
        "build_id": None,
        "build_info_sha256": None,
    }
    try:
        path = Path(sys.prefix).parent / "build-info.json"
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return result
            raw = stream.read(4097)
        if len(raw) <= 4096:
            value = json.loads(raw).get("buildId")
            if isinstance(value, str) and re.fullmatch(r"\d{8}T\d{6}Z", value):
                result.update(build_id=value, build_info_sha256=hashlib.sha256(raw).hexdigest())
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    return result


def compute_runtime_identity() -> str:
    """Identify staged CLI inputs using the same contract as the running daemon."""
    import stackos

    build = build_identity()
    digest = build["build_info_sha256"]
    kind = "build-info"
    if digest is None:
        kind = "python-source"
        fingerprint = hashlib.sha256()
        root = Path(stackos.__file__).parent
        for path in sorted(root.rglob("*.py")):
            fingerprint.update(json.dumps(str(path.relative_to(root))).encode())
            fingerprint.update(hashlib.sha256(path.read_bytes()).digest())
        digest = fingerprint.hexdigest()
    return f"{build['version']}:{kind}:sha256:{digest}"


def scheduler_admission_id(scheduler: Any) -> str:
    """Return or assign the stable per-scheduler daemon generation fence."""
    from stackos.host_mcp.agent_execution import managed_launch_lock

    with managed_launch_lock:
        identity = getattr(scheduler, "task_delivery_admission_id", None)
        if identity is None:
            identity = uuid4().hex
            scheduler.task_delivery_admission_id = identity
        return str(identity)


__all__ = ["build_identity", "compute_runtime_identity", "scheduler_admission_id"]
