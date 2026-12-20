"""Write the source FastAPI OpenAPI document to a JSON file."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast, get_args

from pydantic import BaseModel
from pydantic.json_schema import JsonSchemaMode, models_json_schema

from stackos.operations.registry import build_operation_registry
from stackos.server import create_app


def _contract_models(model: Any) -> Iterator[type[BaseModel]]:
    """Keep the named models of registry output unions in generated UI types."""
    if isinstance(model, type) and issubclass(model, BaseModel):
        yield model
    else:
        for member in get_args(model):
            yield from _contract_models(member)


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
    models: list[tuple[type[BaseModel], JsonSchemaMode]] = [
        (model, cast(JsonSchemaMode, mode))
        for spec in build_operation_registry().by_surface("rest")
        if (
            spec.name.startswith("actionCall.")
            or spec.name.startswith("inbox.")
            or spec.name.startswith("note.")
            or spec.name.startswith("pattern.")
            or spec.name.startswith("projectSetup.")
            or spec.name.startswith("schedule.")
            or spec.name
            in {
                "action.list",
                "integration.list",
                "tracker.agentStats",
                "tracker.agentStatsAll",
                "tracker.activeTasks",
                "tracker.activeTasksAll",
                "tracker.get",
                "tracker.taskActivity",
                "tracker.taskResults",
                "tracker.updateTaskPriority",
                "tracker.reorderTask",
                "tracker.placeTask",
                "project.move",
                "project.update",
                "project.delete",
                "project.reconcileFileOwnership",
            }
            or spec.grant_policy in {"local-admin-console-read", "local-admin-console-write"}
            or spec.name == "localAgentChat.createMessage"
        )
        for contract, mode in (
            (spec.input_model, "validation"),
            (spec.output_model, "serialization"),
        )
        for model in _contract_models(contract)
    ]
    _, operation_schema = models_json_schema(models, ref_template="#/components/schemas/{model}")
    components = document.setdefault("components", {}).setdefault("schemas", {})
    for name, schema in operation_schema.get("$defs", {}).items():
        components.setdefault(name, schema)
    target.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
