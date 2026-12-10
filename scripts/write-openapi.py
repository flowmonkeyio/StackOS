"""Write the source FastAPI OpenAPI document to a JSON file."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from stackos.operations.registry import build_operation_registry
from stackos.server import create_app


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: write-openapi.py OUTPUT_JSON", file=sys.stderr)
        return 2
    target = Path(sys.argv[1])
    app = create_app()
    document = app.openapi()
    # The generic operation REST route intentionally has a dynamic envelope.
    # Include the registry-owned contracts used by the local console so
    # the UI does not maintain a second copy of durable job/receipt schemas.
    models = [
        (model, mode)
        for spec in build_operation_registry().by_surface("rest")
        if (
            spec.name.startswith("actionCall.")
            or spec.name.startswith("artifact.")
            or spec.name.startswith("localRuntime.")
            or spec.name.startswith("pattern.")
            or spec.name.startswith("projectSetup.")
            or spec.name.startswith("schedule.")
            or spec.name
            in {
                "action.list",
                "integration.list",
                "plugin.disable",
                "plugin.enable",
                "plugin.list",
                "project.create",
                "project.delete",
                "project.move",
                "project.reconcileFileOwnership",
                "project.update",
                "runPlan.abort",
                "tracker.activeTasks",
                "tracker.activeTasksAll",
                "tracker.agentStats",
                "tracker.agentStatsAll",
                "tracker.createTask",
                "tracker.get",
                "tracker.placeTask",
                "tracker.rejectTask",
                "tracker.reorderTask",
                "tracker.startDelivery",
                "tracker.taskActivity",
                "tracker.taskResults",
                "tracker.updateTaskContent",
                "tracker.updateTaskPriority",
            }
            or spec.grant_policy in {"local-admin-console-read", "local-admin-console-write"}
            or spec.name == "localAgentChat.createMessage"
        )
        for model, mode in (
            (spec.input_model, "validation"),
            (spec.output_model, "serialization"),
        )
        if isinstance(model, type) and issubclass(model, BaseModel)
    ]
    _, operation_schema = models_json_schema(models, ref_template="#/components/schemas/{model}")
    components = document.setdefault("components", {}).setdefault("schemas", {})
    for name, schema in operation_schema.get("$defs", {}).items():
        components.setdefault(name, schema)
    target.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
