"""Result envelope shapes for the REST surface.

Routes that declare ``WriteResponse[T]`` as their ``response_model`` expose
the typed repository result and its scope through OpenAPI and the generated
client types in ``ui/src/api.ts``.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from stackos.repositories.base import Envelope


class WriteResponse[T](BaseModel):
    """Write result with optional run and project identifiers."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"data": None, "run_id": None, "project_id": 1},
        }
    )

    data: T
    run_id: int | None = None
    project_id: int | None = None


def write_response[T](envelope: Envelope[T]) -> WriteResponse[T]:
    """Convert a repository ``Envelope[T]`` into a REST ``WriteResponse[T]``."""
    return WriteResponse[T](
        data=envelope.data,
        run_id=envelope.run_id,
        project_id=envelope.project_id,
    )


__all__ = ["WriteResponse", "write_response"]
