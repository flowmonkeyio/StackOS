"""Write the source FastAPI OpenAPI document to a JSON file."""

from __future__ import annotations

import json
import sys
import types
import typing
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from stackos.operations.registry import build_operation_registry
from stackos.server import create_app

_SchemaMode = Literal["validation", "serialization"]


def _collect_models(tp: Any, mode: _SchemaMode) -> list[tuple[type[BaseModel], _SchemaMode]]:
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return [(tp, mode)]
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (types.UnionType, typing.Union):
        union_models: list[tuple[type[BaseModel], _SchemaMode]] = []
        for arg in args:
            union_models.extend(_collect_models(arg, mode))
        return union_models
    return []


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: write-openapi.py OUTPUT_JSON", file=sys.stderr)
        return 2
    target = Path(sys.argv[1])
    app = create_app()
    document = app.openapi()
    # The generic operation REST route intentionally has a dynamic envelope.
    # Export every REST-enabled OperationSpec's input and output schemas so
    # generated UI types remain the single wire contract without hand-written
    # duplicates.
    seen: set[tuple[type[BaseModel], _SchemaMode]] = set()
    models: list[tuple[type[BaseModel], _SchemaMode]] = []
    for spec in build_operation_registry().by_surface("rest"):
        spec_models: tuple[tuple[Any, _SchemaMode], ...] = (
            (spec.input_model, "validation"),
            (spec.output_model, "serialization"),
        )
        for raw_model, mode in spec_models:
            for entry in _collect_models(raw_model, mode):
                if entry not in seen:
                    seen.add(entry)
                    models.append(entry)
    _, operation_schema = models_json_schema(models, ref_template="#/components/schemas/{model}")
    components = document.setdefault("components", {}).setdefault("schemas", {})
    for name, schema in operation_schema.get("$defs", {}).items():
        components.setdefault(name, schema)
    target.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
