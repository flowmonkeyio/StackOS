"""Shared lightweight foreground server runner for `stackos serve`."""

from __future__ import annotations

import errno
import ipaddress
import logging
import os
import socket
import sys
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path

from stackos.config import get_settings

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


def write_pid_file(path: Path, pid: int) -> None:
    path.write_text(f"{pid}\n", encoding="utf-8")


def remove_pid_file(path: Path, pid: int) -> None:
    try:
        current = int(path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return
    if current == pid:
        path.unlink(missing_ok=True)


def _default_echo_err(message: str) -> None:
    print(message, file=sys.stderr)


def run_serve(
    host: str = "127.0.0.1",
    port: int = 5180,
    log_level: str = "INFO",
    *,
    echo_err: Callable[[str], None] = _default_echo_err,
    exit_exc_cls: type[BaseException] = SystemExit,
) -> None:
    """Validate loopback host, reserve listening sockets, and run Uvicorn."""
    if host not in _LOOPBACK_HOSTS:
        ok = False
        try:
            ok = ipaddress.ip_address(host).is_loopback
        except ValueError:
            ok = False
        if not ok:
            echo_err(
                f"error: --host {host!r} is not a loopback address; refusing to bind. "
                "Use 127.0.0.1, ::1, or localhost."
            )
            raise exit_exc_cls(1)

    env_overrides = ("STACKOS_HOST", "STACKOS_PORT", "STACKOS_LOG_LEVEL")
    previous_env = {key: os.environ.get(key) for key in env_overrides}
    os.environ["STACKOS_HOST"] = host
    os.environ["STACKOS_PORT"] = str(port)
    os.environ["STACKOS_LOG_LEVEL"] = log_level.upper()

    try:
        from uvicorn.config import Config as UvicornConfig
        from uvicorn.server import Server as UvicornServer

        config = UvicornConfig(
            "stackos.server:create_app",
            host=host,
            port=port,
            factory=True,
            log_level=log_level.lower(),
            reload=False,
            access_log=False,
        )
        with ExitStack() as reservations:
            try:
                sockets = []
                addresses = dict.fromkeys(
                    (address[0], address[4])
                    for address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                )
                for family, address in addresses:
                    try:
                        sock = socket.create_server(address, family=family, backlog=config.backlog)
                    except OSError as exc:
                        if host == "localhost" and exc.errno in {
                            errno.EADDRNOTAVAIL,
                            errno.EAFNOSUPPORT,
                            errno.EPROTONOSUPPORT,
                        }:
                            continue
                        raise
                    reservations.enter_context(sock)
                    sockets.append(sock)
                if not sockets:
                    raise OSError("no available loopback address")
            except OSError as exc:
                echo_err(f"error: cannot listen on {host}:{port}: {exc}")
                raise exit_exc_cls(3) from exc
            settings = get_settings()
            settings.ensure_dirs()
            write_pid_file(settings.pid_path, os.getpid())
            try:
                server = UvicornServer(config)
                logging.getLogger("uvicorn.error").info(
                    "Uvicorn listening on %s (Press CTRL+C to quit)",
                    [sock.getsockname() for sock in sockets],
                )
                with suppress(KeyboardInterrupt):
                    server.run(sockets=sockets)
                if not server.started:
                    raise exit_exc_cls(3)
            finally:
                remove_pid_file(settings.pid_path, os.getpid())
    finally:
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
