"""Agent-facing communication delivery operations."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from .schemas import (
    CommunicationAttachmentInput,
    CommunicationContentInput,
    CommunicationContextInput,
    CommunicationControlInput,
    CommunicationDeliveryInput,
    CommunicationFallbackInput,
    CommunicationReplyInput,
    CommunicationSendInput,
    CommunicationSendOut,
)
from .specs import operation_specs

if TYPE_CHECKING:
    from .handlers import communication_reply, communication_send

_LAZY_EXPORTS: dict[str, str] = {
    "communication_reply": "stackos.operations.communication_delivery.handlers",
    "communication_send": "stackos.operations.communication_delivery.handlers",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    "CommunicationAttachmentInput",
    "CommunicationContentInput",
    "CommunicationContextInput",
    "CommunicationControlInput",
    "CommunicationDeliveryInput",
    "CommunicationFallbackInput",
    "CommunicationReplyInput",
    "CommunicationSendInput",
    "CommunicationSendOut",
    "communication_reply",
    "communication_send",
    "operation_specs",
]
