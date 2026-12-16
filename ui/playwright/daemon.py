"""One real StackOS instance per Playwright test. No installed state or host actions."""

import asyncio
import hashlib
import json
import os
import shutil
import socket
import stat
import sys
from pathlib import Path
from unittest.mock import patch

# The runner keeps this directory descriptor open for the entire child lifetime.
HOME_FD = 4


def offline(event: str, _args: tuple) -> None:
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "subprocess.Popen",
        "os.posix_spawn",
        "os.system",
    }:
        raise PermissionError("Browser fixtures cannot contact providers or run host commands")


def main() -> None:
    home = Path.home()
    owner = os.fstat(HOME_FD)
    if (
        home.parent != Path("/tmp").resolve()
        or not home.name.startswith("stackos-pw-")
        or home != Path.cwd()
        or not os.path.samestat(owner, home.lstat())
        or not os.path.samestat(owner, os.stat("."))
        or owner.st_uid != os.getuid()
        or stat.S_IMODE(owner.st_mode) != 0o700
        or os.listdir(HOME_FD)
    ):
        raise RuntimeError("Expected an empty fixture home")
    try:
        serve(home)
    finally:
        # Worker death loses its finally. Remove entries relative to the pinned
        # directory without following links or trusting a reused pathname.
        if not os.path.samestat(owner, home.lstat()):
            raise RuntimeError("Refusing to remove a replacement fixture directory")
        for name in os.listdir(HOME_FD):
            if stat.S_ISDIR(os.stat(name, dir_fd=HOME_FD, follow_symlinks=False).st_mode):
                shutil.rmtree(name, dir_fd=HOME_FD)
            else:
                os.unlink(name, dir_fd=HOME_FD)
        if os.path.samestat(owner, home.lstat()):
            home.rmdir()


def serve(home: Path) -> None:
    import uvicorn

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    sys.addaudithook(offline)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        host, port = listener.getsockname()
        if port in (5173, 5180, 5181):
            raise RuntimeError("Unsafe fixture port")
        os.environ.update(
            STACKOS_HOST=host,
            STACKOS_PORT=str(port),
            STACKOS_DATA_DIR=str(home / "data"),
            STACKOS_STATE_DIR=str(home / "state"),
            STACKOS_LOG_LEVEL="WARNING",
        )
        from stackos.config import get_settings
        from stackos.server import create_app

        settings = get_settings()
        database = home / "data/stackos.db"
        if (
            settings.db_path != database
            or settings.state_dir != home / "state"
            or settings.port != port
            or settings.host != host
            or database.exists()
            or settings.token_path.exists()
        ):
            raise RuntimeError("Fixture state is not isolated")
        app = create_app(settings)

        class FixtureServer(uvicorn.Server):
            async def startup(self, sockets=None):
                await super().startup(sockets=sockets)
                if not self.started:
                    return
                with app.state.engine.connect() as connection:
                    actual = connection.exec_driver_sql("PRAGMA database_list").first()
                if not actual or Path(actual[2]).resolve() != database:
                    raise RuntimeError("Unexpected SQLite database")
                # Send metadata only on our private pipe. HTTP must serve this same
                # application's derived UI credential before the first fixture write.
                identity = {
                    "pid": os.getpid(),
                    "port": port,
                    "database": str(database),
                    "ui": hashlib.sha256(app.state.ui_token.encode()).hexdigest(),
                }
                try:
                    os.write(3, json.dumps(identity).encode() + b"\n")
                except (BrokenPipeError, ConnectionResetError):
                    # The worker vanished before readiness. Let uvicorn shut down
                    # the application and listener before retiring private state.
                    self.should_exit = True
                    return
                asyncio.get_running_loop().add_reader(0, self.stop_on_eof)

            def stop_on_eof(self):
                asyncio.get_running_loop().remove_reader(0)
                self.should_exit = True

        config = uvicorn.Config(app, host=host, port=port, access_log=False, log_level="warning")
        server = FixtureServer(config)
        # The bot create endpoint attempts native sign-in immediately. Never
        # load TDLib, even if this machine has it. Persist the normal offline
        # setup state. Browser fixtures supply authorization and session replies.
        with patch(
            "stackos.integrations.telegram_tdlib.daemon.load_managed_tdlib",
            side_effect=OSError("Native transport disabled in the browser fixture"),
        ):
            server.run(sockets=[listener])
        if not server.started:
            raise RuntimeError("Daemon startup failed")


if __name__ == "__main__":
    main()
