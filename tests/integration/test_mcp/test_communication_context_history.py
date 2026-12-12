"""Stored communication history uses the latest matching record IDs across the full project."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from stackos.db.models import ResourceRecord
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.resources import ResourceRepository

from .conftest import MCPClient

_FILTERS = {
    "provider_key": "slack-bot",
    "profile_ref": "communication-profile:support",
    "profile_key": "support",
    "direction": "inbound",
    "thread_ref": "slack-thread:C123:1",
}
_SURFACE = "slack-channel:C123"


def _seed_history(client: MCPClient, project_id: int) -> list[int]:
    other_id = client.call_tool_structured(
        "project.create", {"slug": "other-history", "name": "Other", "domain": "other.example"}
    )["data"]["id"]
    with Session(client.test_client.app.state.engine) as session:
        repo = ResourceRepository(session)
        message = repo.get_resource(plugin_slug="communications", key="communication-message")
        event = repo.get_resource(plugin_slug="communications", key="communication-event")

        def record(index: int, **changes: str) -> ResourceRecord:
            alias = "surface_ref" if index % 2 else "channel_ref"
            return ResourceRecord(
                project_id=project_id,
                resource_id=message.id,
                external_id=f"item-{index}",
                data_json={
                    **_FILTERS,
                    alias: _SURFACE,
                    "message_ref": f"message:{index}",
                    "text_preview": f"Reply {index}",
                    "sender_ref": f"user:{index}",
                    "body_artifact_ref": "private-body",
                    **changes,
                },
            )

        matches = [record(index) for index in range(207)]
        session.add_all(matches)
        session.flush()
        ids = [row.id for row in matches]

        # More than 200 newer rows miss one filter each. Neither end of an
        # unfiltered page of 200 can yield the expected latest matching page.
        for index, key in enumerate(_FILTERS, start=207):
            session.add(record(index, **{key: "outbound" if key == "direction" else "other"}))
        for index in range(212, 416):
            session.add(record(index, surface_ref="other", channel_ref="other"))
        foreign = record(416)
        foreign.project_id = other_id
        wrong_kind = record(417)
        wrong_kind.resource_id = event.id
        session.add_all([foreign, wrong_kind])
        session.commit()
        return ids


@pytest.mark.parametrize("selector", ["surface_ref", "channel_ref"])
def test_context_pages_filter_before_limit_in_both_response_modes(
    mcp_client: MCPClient, seeded_project: dict, selector: str
) -> None:
    project_id = seeded_project["data"]["id"]
    ids = _seed_history(mcp_client, project_id)
    query = {"project_id": project_id, **_FILTERS, selector: _SURFACE, "limit": 3}

    def page(**options):
        def read(mode: str):
            response = mcp_client.call_tool_structured(
                "communicationContext.query", {**query, **options, "response_mode": mode}
            )
            return response["items"]

        raw = read("raw")
        assert read("compact") == raw
        assert all(set(row) == {"record_id", "created_at", "updated_at", "fields"} for row in raw)
        return raw

    latest = page()
    assert [item["record_id"] for item in latest] == ids[-3:]
    assert [item["fields"] for item in latest] == [
        {"message_ref": f"message:{index}", "text_preview": f"Reply {index}"}
        for index in (204, 205, 206)
    ]
    older = page(before_record_id=latest[0]["record_id"], fields=["sender_ref", "direction"])
    assert [item["record_id"] for item in older] == ids[-6:-3]
    assert [item["fields"] for item in older] == [
        {"sender_ref": f"user:{index}", "direction": "inbound"} for index in (201, 202, 203)
    ]
    assert page(before_record_id=ids[0]) == []

    with Session(mcp_client.test_client.app.state.engine) as session:
        plugins = PluginRepository(session)
        plugins.enable(project_id=project_id, plugin_slug="communications")
        plugins.disable(project_id=project_id, plugin_slug="communications")
    assert page() == []
