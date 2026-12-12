"""Exercise the packaged CLI, persistent Chromium and daemon in a private temporary home."""

import argparse
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "127.0.0.1"


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(
            b"<h1>Initial</h1><label>Name<input></label>"
            b'<button onclick=\'document.querySelector("h1").innerText='
            b'document.querySelector("input").value\'>Save</button>'
        )

    def log_message(self, *_args):
        pass


class Package:
    def __init__(self, app: Path, root: Path):
        self.cli = str(app.resolve(strict=True) / "Contents/Resources/stackos/bin/stackos")
        self.root = root
        self.worker_possible = False
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            self.port = str(sock.getsockname()[1])
        self.env = {
            "HOME": str(root),
            "PATH": f"{root}/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "STACKOS_HOME": str(root),
            "STACKOS_HOST": HOST,
            "STACKOS_PORT": self.port,
            "STACKOS_DATA_DIR": str(root / "custom data"),
            "STACKOS_STATE_DIR": str(root / "state"),
        }

    def run(self, *argv, payload=None):
        return subprocess.run(
            argv,
            env=self.env,
            cwd=self.root,
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            input=payload,
            timeout=300 if "install-browser" in argv else 60,
        ).stdout

    def operation(self, operation_name, **fields):
        if operation_name == "browser.session.start":
            self.worker_possible = True
        raw = self.run(
            self.cli,
            "ops",
            "call",
            operation_name,
            "--input",
            "-",
            "--response-mode",
            "raw",
            payload=json.dumps(fields),
        )
        row = json.loads(raw)
        while isinstance(row.get("data"), dict):
            row = row["data"]
        if operation_name == "browser.session.stop":
            assert row["status"] == "stopped" and row["session_ref"] == fields["session_ref"]
            self.worker_possible = False
        return row

    @contextmanager
    def serve(self):
        args = [self.cli, "serve", "--host", HOST, "--port", self.port]
        with subprocess.Popen(args, env=self.env, cwd=self.root) as daemon:
            try:
                deadline = time.monotonic() + 30
                while daemon.poll() is None and time.monotonic() < deadline:
                    try:
                        with urllib.request.urlopen(
                            f"http://{HOST}:{self.port}/api/v1/health", timeout=1
                        ) as response:
                            if response.status == 200:
                                break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Isolated daemon did not become ready")
                yield
            finally:
                if daemon.poll() is None:
                    daemon.terminate()
                    try:
                        daemon.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        daemon.kill()
                        raise


def check_sessions(package: Package, url: str):
    op = package.operation
    run = package.run
    with package.serve():
        project = op(
            "project.create",
            name="Browser smoke",
            slug="browser-smoke",
            domain="fixture.localhost",
            locale="en-US",
        )
        keys = dict(project_id=project["id"], profile_key="saved", session_key="main")
        session = op("browser.session.start", **keys)
        identity = dict(project_id=project["id"], session_ref=session["session_ref"])
        try:
            argv = session["cli_argv"]
            assert argv == ["stackos.browser", "--session", identity["session_ref"]]
            assert session["healthy"] and session["provider"] == "playwright"
            instance = session["native_cli"]["instance_id"]
            tab = re.search(r"^(\d+)", run(*argv, "tabs"), re.MULTILINE)[1]
            pin = ["--tab-id", tab]
            run(*argv, "goto", url, *pin)
            run(*argv, "js", "localStorage.setItem('marker','saved')", *pin)
            tree = run(*argv, "snapshot", "-i", *pin)
            field = re.search(r"textbox[^\n]*(@e\d+)", tree)[1]
            button = re.search(r"button[^\n]*(@e\d+)", tree)[1]
            run(*argv, "fill", field, "Persisted page", *pin)
            run(*argv, "click", button, *pin)
            second = str(json.loads(run(*argv, "newtab", url, "--json"))["tabId"])
            assert second != tab
        except BaseException:
            op("browser.session.stop", **identity)
            raise

    with package.serve():
        try:
            assert op("browser.session.status", **identity)["healthy"]
            resumed = op("browser.session.start", **keys)
            assert resumed["cli_argv"] == argv and resumed["native_cli"]["instance_id"] == instance
            assert "Persisted page" in run(*argv, "text", "h1", *pin)
            assert "Initial" in run(*argv, "text", "h1", "--tab-id", second)
            run(*argv, "closetab", second)
            op("browser.session.stop", **identity)
            sessions = op("browser.session.list", project_id=project["id"])
            assert identity["session_ref"] in {row["session_ref"] for row in sessions["items"]}
            fresh = op("browser.session.start", **keys)
            assert fresh["cli_argv"] == argv and fresh["native_cli"]["instance_id"] != instance
            reopened = re.search(r"^(\d+)", run(*argv, "tabs"), re.MULTILINE)[1]
            assert reopened != tab
            run(*argv, "goto", url, "--tab-id", reopened)
            new_tree = run(*argv, "snapshot", "-i", "--tab-id", reopened)
            assert re.search(r"button[^\n]*(@e\d+)", new_tree)[1] != button
            for target, tab_id, reason in (
                ("button", tab, "closed tab"),
                (button, reopened, "Stale or unknown reference"),
            ):
                rejected = subprocess.run(
                    [*argv, "click", target, "--tab-id", tab_id],
                    cwd=package.root,
                    env=package.env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                assert rejected.returncode and reason in rejected.stderr
            assert "Initial" in run(*argv, "text", "h1", "--tab-id", reopened)
            value = run(*argv, "js", "localStorage.getItem('marker')", "--tab-id", reopened)
            assert "saved" in value
        finally:
            op("browser.session.stop", **identity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path, help="Path to the candidate StackOS.app")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions must be enabled")
    with ThreadingHTTPServer((HOST, 0), Page) as site:
        root = Path(tempfile.mkdtemp(prefix="stackos-browser-smoke-")).resolve()
        package = None
        try:
            package = Package(args.app, root)
            package.run(package.cli, "init")
            package.run(package.cli, "migrate")
            package.run(package.cli, "install", "--browser-launcher-only", "--skip-doctor")
            package.run(package.cli, "install-browser")
            threading.Thread(target=site.serve_forever, daemon=True).start()
            try:
                check_sessions(package, f"http://{HOST}:{site.server_port}/")
            finally:
                site.shutdown()
        finally:
            if package and package.worker_possible:
                print(f"Browser stop unconfirmed. Preserved fixture at {root}", file=sys.stderr)
            else:
                shutil.rmtree(root)
    print("Passed packaged browser install, daemon reconnect and profile reopen")


if __name__ == "__main__":
    main()
