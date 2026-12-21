"""Operation specifications for communication delivery operations."""

from __future__ import annotations

from stackos.mcp.contract import WriteEnvelope
from stackos.operations._helpers import lazy_handler
from stackos.operations.spec import (
    OperationExample,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)

from .schemas import (
    CommunicationReplyInput,
    CommunicationSendBatchInput,
    CommunicationSendInput,
    CommunicationSendOut,
)

communication_reply = lazy_handler(
    "stackos.operations.communication_delivery.handlers", "communication_reply"
)
communication_send = lazy_handler(
    "stackos.operations.communication_delivery.handlers", "communication_send"
)
communication_send_batch = lazy_handler(
    "stackos.operations.communication_delivery.handlers", "communication_send_batch"
)


def _surfaces(name: str, command: str) -> OperationSurfaces:
    return OperationSurfaces(
        mcp=OperationSurface(enabled=True),
        rest=OperationSurface(enabled=True, path=f"/api/v1/operations/{name}/call"),
        cli=OperationSurface(enabled=True, command=command),
    )


def operation_specs() -> list[OperationSpec]:
    return [
        OperationSpec(
            name="communication.sendBatch",
            summary="Queue paced messages for an explicit recipient list on an authorized target.",
            input_model=CommunicationSendBatchInput,
            output_model=WriteEnvelope[CommunicationSendOut],
            handler=communication_send_batch,
            surfaces=_surfaces("communication.sendBatch", "ops call communication.sendBatch"),
            purpose=(
                "Seal supplied recipients and content into the shared durable ActionCall "
                "delivery lifecycle."
            ),
            when_to_use=(
                "An agent must deliver the same Telegram message to a bounded, explicitly "
                "provided recipient list.",
                "The configured target is an authorized recipient-list destination.",
            ),
            prerequisites=(
                "Target send_policy.destination_mode must be recipient-list with an explicit "
                "actor allowlist.",
                "Telegram recipient refs must identify Account-known users or chats; a user ID "
                "alone does not grant contact rights.",
                "Workflow calls require a communication.sendBatch grant with explicit target refs.",
            ),
            returns=(
                "Raw accepted receipt with actionCall.get polling, per-item results, partial "
                "failures and retry guidance.",
            ),
            examples=(
                OperationExample(
                    title="Notify supplied bot subscribers",
                    arguments={
                        "project_id": 1,
                        "to": "subscribers",
                        "text": "An update is available.",
                        "recipients": ["telegram-user:123", "telegram-user:456"],
                        "intent_id": "update-42",
                    },
                ),
            ),
            grant_policy="direct-communication-send",
        ),
        OperationSpec(
            name="communication.send",
            summary="Send a provider-neutral message to a named communication target.",
            input_model=CommunicationSendInput,
            output_model=WriteEnvelope[CommunicationSendOut],
            handler=communication_send,
            surfaces=_surfaces("communication.send", "ops call communication.send"),
            purpose=(
                "Use this as the normal agent path for Slack, Telegram, SMTP, HubSpot "
                "transactional templates, and future communication sends. The agent provides "
                "actor/destination/content/context; StackOS resolves profile, target, provider "
                "action, credential, policy, capabilities, idempotency, and audit."
            ),
            when_to_use=(
                "An agent needs to send one provider-neutral message to a named target.",
                "The destination is a configured communication target and not only a "
                "provider-specific escape hatch.",
                "Use dry_run=true first when the agent needs to inspect routing, policy, "
                "and provider payload shape without sending.",
            ),
            prerequisites=(
                "Pass to as a configured communication target key/ref.",
                "Pass from only when multiple profiles could send; otherwise StackOS resolves it.",
                "Set dry_run=true to validate payload and write a dry-run "
                "action_call audit row without calling the provider connector.",
                "Unsupported rich features reject by default with model-readable repair context.",
                "Template providers use content.template_ref and bounded scalar template_data; "
                "the configured target owns provider-specific eligibility policy.",
            ),
            returns=(
                "A raw redacted sent/validated/running result with message refs, file refs, "
                "action_call_id, provider output, and retry-safe audit context.",
                "Background acceptance includes poll_operation=actionCall.get, exact "
                "poll_arguments, and next_poll_after_ms; poll until terminal before "
                "claiming delivery.",
                "effects states whether the provider connector was called or "
                "only a dry-run audit row was written.",
            ),
            examples=(
                OperationExample(
                    title="Send update to roadmap",
                    arguments={
                        "project_id": 1,
                        "from": "ops-bot",
                        "to": "slack-roadmap",
                        "text": "Done. The fix shipped.",
                    },
                ),
            ),
            grant_policy="direct-communication-send",
        ),
        OperationSpec(
            name="communication.reply",
            summary="Reply to the origin of one agent request.",
            input_model=CommunicationReplyInput,
            output_model=WriteEnvelope[CommunicationSendOut],
            handler=communication_reply,
            surfaces=_surfaces("communication.reply", "ops call communication.reply"),
            purpose=(
                "Use this when an inbound Telegram or Slack agent request should receive "
                "a response in its origin surface/thread without manually reconstructing "
                "provider ids or credentials."
            ),
            when_to_use=(
                "An agent is responding to a stored agent request in the same origin "
                "surface/thread.",
                "The caller has request_id and should avoid manually rebuilding provider "
                "thread/message identifiers.",
                "Use dry_run=true first when checking reply policy or payload shape.",
            ),
            prerequisites=(
                "Pass request_id for a stored agent request.",
                "StackOS resolves origin provider, surface, thread, actor profile, credential, "
                "provider payload, and idempotency.",
                "Set dry_run=true to validate payload and write a dry-run "
                "action_call audit row without calling the provider connector.",
            ),
            returns=(
                "A raw redacted sent/validated/running result with origin/thread refs, "
                "message refs, action_call_id, provider output, and retry-safe audit context.",
                "Background acceptance includes poll_operation=actionCall.get, exact "
                "poll_arguments, and next_poll_after_ms; poll until terminal before "
                "claiming delivery.",
                "effects states whether the provider connector was called or "
                "only a dry-run audit row was written.",
            ),
            examples=(
                OperationExample(
                    title="Reply to inbound request",
                    arguments={"project_id": 1, "request_id": 42, "text": "Done."},
                ),
            ),
            grant_policy="direct-communication-send",
        ),
    ]


__all__ = [
    "CommunicationReplyInput",
    "CommunicationSendInput",
    "CommunicationSendOut",
    "communication_reply",
    "communication_send",
    "operation_specs",
]
