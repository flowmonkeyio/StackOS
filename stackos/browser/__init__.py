"""StackOS browser automation runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stackos.browser.runtime import get_browser_runtime as get_browser_runtime

__all__ = ["get_browser_runtime"]


def __getattr__(name: str) -> Any:
    if name != "get_browser_runtime":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    # Standalone clients and detached workers never need the daemon runtime.
    from stackos.browser.runtime import get_browser_runtime

    globals()[name] = get_browser_runtime
    return get_browser_runtime
