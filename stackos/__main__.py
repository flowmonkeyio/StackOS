"""Entry point for `python -m stackos`.

Delegates to the Typer app in `cli` so the same surface is used whether the
binary `stackos` (installed via `[project.scripts]`) or the module form
is invoked.
"""

from __future__ import annotations

import sys


def _try_fast_serve(argv: list[str]) -> bool:
    """Bypass Typer/Rich CLI loading for standard `python -m stackos serve` daemon boots."""
    if not argv or argv[0] != "serve":
        return False
    host = "127.0.0.1"
    port = 5180
    log_level = "INFO"
    idx = 1
    rest = argv
    while idx < len(rest):
        token = rest[idx]
        if token in {"-h", "--help"}:
            return False
        if token == "--host":
            if idx + 1 >= len(rest):
                return False
            host = rest[idx + 1]
            idx += 2
        elif token.startswith("--host="):
            host = token.split("=", 1)[1]
            idx += 1
        elif token == "--port":
            if idx + 1 >= len(rest):
                return False
            try:
                port = int(rest[idx + 1])
            except ValueError:
                return False
            idx += 2
        elif token.startswith("--port="):
            try:
                port = int(token.split("=", 1)[1])
            except ValueError:
                return False
            idx += 1
        elif token == "--log-level":
            if idx + 1 >= len(rest):
                return False
            log_level = rest[idx + 1]
            idx += 2
        elif token.startswith("--log-level="):
            log_level = token.split("=", 1)[1]
            idx += 1
        else:
            return False

    from stackos.serve_runner import run_serve

    run_serve(host=host, port=port, log_level=log_level)
    return True


def main() -> None:
    """Invoke the Typer CLI app — kept as a function for testability."""
    if _try_fast_serve(sys.argv[1:]):
        return
    from stackos.cli import app

    app()


if __name__ == "__main__":
    main()
