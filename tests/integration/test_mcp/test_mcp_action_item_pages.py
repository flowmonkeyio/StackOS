"""Durable receipt inspection across the MCP wire budget, without any dispatch."""

import json
from datetime import datetime

from sqlmodel import Session, select

from stackos.actions import ActionRepository
from stackos.db.models import ActionCall, ActionCallStatus, Credential, DurableActionItem
from stackos.mcp.bridge.protocol import BRIDGE_MAX_RESPONSE_BYTES, bounded_stdio_response
from tests.integration.account_test_support import seed_test_account

from .conftest import MCPClient


def _seal(session: Session, project_id: int, credential_ref: str, count: int) -> int:
    call = ActionCall(
        project_id=project_id,
        action_key="message.broadcast",
        plugin_slug="communications",
        provider_key="telegram",
        operation="message.broadcast",
        status=ActionCallStatus.RUNNING,
        credential_ref=credential_ref,
    )
    session.add(call)
    session.flush()
    assert call.id is not None
    ActionRepository(session).create_durable_action_job(
        project_id=project_id,
        action_call_id=call.id,
        credential_ref=credential_ref,
        action_ref="communications.telegram.message.broadcast",
        due_at=datetime(2099, 1, 1),
        items=[
            {"destination_ref": f"telegram-user:{1000000 + i}", "input_json": {"text": "fixture"}}
            for i in range(count)
        ],
    )
    return call.id


def test_large_item_list_fits_stdio_and_preserves_every_receipt(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = seeded_project["data"]["id"]
    with Session(mcp_client.test_client.app.state.engine) as session:
        seed_test_account(
            session,
            project_id=project_id,
            provider_key="telegram",
            secret_payload=b"synthetic-fixture",
        )
        account = session.exec(
            select(Credential.credential_ref).where(Credential.provider_key == "telegram")
        ).one()
        call_id = _seal(session, project_id, account, 1000)
        other_call_id = _seal(session, project_id, account, 1)
        # An extra provider body on the second page must never widen a raw lookup.
        item = session.exec(select(DurableActionItem).where(DurableActionItem.ordinal == 50)).one()
        item.result_json = {"messages": [{"text": "private detail"}], "message_ref": "receipt:51"}
        session.add(item)
        session.commit()

    base = {"project_id": project_id, "action_call_id": call_id}
    args = dict(base)
    seen: list[int] = []
    for page_index in range(20):
        reply = mcp_client.call_tool("actionCall.items", args)
        wire = json.dumps(reply, separators=(",", ":"))
        request = {
            "id": reply["id"],
            "method": "tools/call",
            "params": {"name": "actionCall.items", "arguments": args},
        }
        assert len(wire.encode()) + 1 <= BRIDGE_MAX_RESPONSE_BYTES
        assert bounded_stdio_response(wire, request_payload=request) == wire
        page = reply["result"]["structuredContent"]
        assert page["count"] == page["limit"] == len(page["items"]) == 50
        assert page["total_estimate"] == page["job"]["item_count"] == 1000
        assert all(row["can_retry"] is False for row in page["items"])
        assert all("input_json" not in row for row in page["items"])
        if page_index == 1:
            repair = page["receipt_recovery"]
            assert repair["arguments"] == {**args, "response_mode": "raw", "limit": 50}
            detail = mcp_client.call_tool_structured(repair["operation"], repair["arguments"])
            assert [row["id"] for row in detail["items"]] == [row["id"] for row in page["items"]]
            assert detail["items"][0]["result_json"]["messages"][0]["text"] == "private detail"
        seen.extend(row["id"] for row in page["items"])
        cursor = page["next_cursor"]
        if page_index < 19:
            assert cursor == seen[-1]
            args = {**base, "after_id": cursor}
        else:
            assert cursor is None

    raw = mcp_client.call_tool_structured("actionCall.items", {**base, "response_mode": "raw"})
    assert raw["count"] == 1000
    assert raw["next_cursor"] is None
    assert [row["ordinal"] for row in raw["items"]] == list(range(1000))
    assert seen == [row["id"] for row in raw["items"]]
    last = mcp_client.call_tool_structured(
        "actionCall.items", {**base, "after_id": seen[-1], "limit": 1}
    )
    assert last["items"] == [] and last["next_cursor"] is None
    assert last["count"] == 0 and last["total_estimate"] == 1000
    blocked = mcp_client.call_tool_error(
        "actionCall.items", {**base, "action_call_id": other_call_id, "after_id": seen[0]}
    )
    assert blocked["code"] == -32602
    assert "after_id" in blocked["data"]["detail"]
