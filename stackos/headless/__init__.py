"""Native headless delivery runner, canonical repo binding, lease reaper, and review arbiter."""

from __future__ import annotations

CANONICAL_REPOS_USER_CONFIG = "~/.config/stackos/repos.yaml"
CANONICAL_REPOS_LOADER_PATH = "plugins/engineering/scripts/bounded_slice.py"
CANONICAL_PROJECT_TABLES = ("projects", "workspace_bindings", "task_trackers")
CANONICAL_SLICE_LOCK_STORES = ("slice_leases.json", "tracker_tasks.metadata_json.delivery")

__all__ = [
    "CANONICAL_PROJECT_TABLES",
    "CANONICAL_REPOS_LOADER_PATH",
    "CANONICAL_REPOS_USER_CONFIG",
    "CANONICAL_SLICE_LOCK_STORES",
]
