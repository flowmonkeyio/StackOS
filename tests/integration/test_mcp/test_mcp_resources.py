"""MCP tests for generic StackOS resources and artifacts."""

from __future__ import annotations

import json

import pytest
from sqlmodel import Session

from stackos.db.models import ResourceRecord
from stackos.repositories.resources import ResourceRepository

from .conftest import MCPClient


def test_resource_and_artifact_read_tools_are_callable(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    pid = seeded_project["data"]["id"]
    headers = mcp_client._headers()

    record_resp = mcp_client.test_client.post(
        f"/api/v1/projects/{pid}/resource-records",
        json={
            "plugin_slug": "core",
            "resource_key": "learning",
            "external_id": "lesson-1",
            "data_json": {
                "body": "Previous run context matters.",
                "api_key": "should-not-leak",
            },
        },
        headers=headers,
    )
    record_resp.raise_for_status()
    record_id = record_resp.json()["data"]["id"]

    artifact_resp = mcp_client.test_client.post(
        f"/api/v1/projects/{pid}/artifacts",
        json={
            "plugin_slug": "utils",
            "kind": "image",
            "uri": "/generated-assets/read-tool.png",
        },
        headers=headers,
    )
    artifact_resp.raise_for_status()
    artifact_id = artifact_resp.json()["data"]["id"]

    schema = mcp_client.call_tool_structured(
        "resource.get",
        {"resource_key": "learning", "plugin_slug": "core", "response_mode": "raw"},
    )
    assert schema["resource"]["key"] == "learning"

    record = mcp_client.call_tool_structured(
        "resource.get", {"record_id": record_id, "response_mode": "raw"}
    )
    assert record["record"]["data_json"]["body"] == "Previous run context matters."
    assert record["record"]["data_json"]["api_key"] == "[redacted]"

    resources = mcp_client.call_tool_structured(
        "resource.query",
        {"project_id": pid, "plugin_slug": "core", "response_mode": "raw"},
    )
    assert [item["id"] for item in resources["records"]] == [record_id]
    assert resources["records"][0]["data_json"]["api_key"] == "[redacted]"

    compact_resources = mcp_client.call_tool_structured(
        "resource.query", {"project_id": pid, "plugin_slug": "core"}
    )["data"]
    assert compact_resources["records_count"] == 1
    assert compact_resources["records"][0]["id"] == record_id
    assert compact_resources["records"][0]["data_json"]["api_key"] == "[redacted]"

    artifact = mcp_client.call_tool_structured(
        "artifact.get", {"artifact_id": artifact_id, "response_mode": "raw"}
    )
    assert artifact["uri"] == "/generated-assets/read-tool.png"
    assert artifact["status"] == "draft"

    artifacts = mcp_client.call_tool_structured(
        "artifact.query", {"project_id": pid, "response_mode": "raw"}
    )
    assert [item["id"] for item in artifacts["items"]] == [artifact_id]


@pytest.mark.parametrize(
    "plugin,key,constraint",
    [
        ("engineering", "engineering-evidence", "allOf"),
        ("seo", "keyword-opportunity", "$defs"),
        ("branding", "content-piece", "allOf"),
    ],
)
def test_resource_contracts_are_exact_or_recoverable_in_the_same_project(
    mcp_client: MCPClient, seeded_project: dict, plugin: str, key: str, constraint: str
) -> None:
    pid = seeded_project["data"]["id"]
    args = {"project_id": pid, "plugin_slug": plugin, "resource_key": key}
    call = mcp_client.call_tool_structured
    resource = call("resource.get", args)["data"]["resource"]
    assert call("resource.query", args)["data"]["resources"] == [resource]
    full = call("resource.get", {**args, "response_mode": "raw"})["resource"]
    assert constraint in full["schema_json"]
    assert len(json.dumps(resource["schema_json"], separators=(",", ":"))) <= 4096
    if len(json.dumps(full["schema_json"], separators=(",", ":"))) <= 4096:
        assert resource["schema_json"] == full["schema_json"]
        assert "schema_recovery" not in resource
    else:
        assert resource["schema_json_truncated"] is True
        recovery = resource["schema_recovery"]
        assert recovery["tool_name"] == "resource.get"
        assert "project_id" in recovery["hint"]
        assert recovery["arguments"] == {
            "plugin_slug": plugin,
            "resource_key": key,
            "response_mode": "raw",
        }
        assert (
            call(recovery["tool_name"], {"project_id": pid, **recovery["arguments"]})["resource"]
            == full
        )


def test_resource_query_compact_cursor_visits_every_matching_record_once(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    pid = seeded_project["data"]["id"]
    query = {"project_id": pid, "plugin_slug": "core", "resource_key": "learning"}
    with Session(mcp_client.test_client.app.state.engine) as session:
        repo = ResourceRepository(session)
        lesson = repo.get_resource(key="learning", plugin_slug="core")
        note = repo.get_resource(key="project-note", plugin_slug="core")
        # Interleaved IDs catch continuation based on a count instead of the last ID.
        rows = [
            ResourceRecord(project_id=pid, resource_id=resource.id, data_json={"body": str(i)})
            for i in range(51)
            for resource in (lesson, note)
        ]
        session.add_all(rows)
        session.flush()
        expected = [row.id for row in rows if row.resource_id == lesson.id]
        session.commit()

    # The default repository page has a cursor. An oversized final page has none.
    for options in ({}, {"limit": 200}, {"limit": 17}):
        seen = []
        after_id = None
        while True:
            page = mcp_client.call_tool_structured(
                "resource.query", {**query, **options, "after_id": after_id}
            )["data"]
            ids = [row["id"] for row in page["records"]]
            assert page["records_count"] == len(ids) <= 25
            assert page["total_estimate"] == len(expected)
            seen.extend(ids)
            assert seen == expected[: len(seen)]
            after_id = page["next_cursor"]
            if after_id is None:
                break
            assert after_id == ids[-1]
        assert seen == expected


def test_compact_resource_reads_target_the_complete_redacted_record_when_clipped(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    pid = seeded_project["data"]["id"]
    query = {"project_id": pid, "plugin_slug": "core", "resource_key": "learning"}
    data = [
        {"body": "x" * 800, "evidence": {"checks": list(range(25))}},
        {"body": "y" * 801},
        {"evidence": {"checks": list(range(26))}},
    ]
    for item in data:
        response = mcp_client.test_client.post(
            f"/api/v1/projects/{pid}/resource-records",
            json={
                "plugin_slug": "core",
                "resource_key": "learning",
                "data_json": {**item, "api_key": "should-not-leak"},
            },
            headers=mcp_client._headers(),
        )
        response.raise_for_status()

    records = mcp_client.call_tool_structured("resource.query", query)["data"]["records"]
    for index, (item, record) in enumerate(zip(data, records, strict=True)):
        args = {"project_id": pid, "record_id": record["id"]}
        assert mcp_client.call_tool_structured("resource.get", args)["data"]["record"] == record
        assert record["data_json"]["api_key"] == "[redacted]"
        expected = {**item, "api_key": "[redacted]"}
        if index == 0:
            assert record["data_json"] == expected
            assert "data_json_truncated" not in record
            assert "data_json_recovery" not in record
            continue
        assert record["data_json"] != expected
        assert record["data_json_truncated"] is True
        recovery = record["data_json_recovery"]
        assert recovery["arguments"] == {**args, "response_mode": "raw"}
        raw = mcp_client.call_tool_structured(recovery["tool_name"], recovery["arguments"])
        assert raw["record"]["data_json"] == expected


def test_resource_and_artifact_writes_are_registered_but_not_system_granted(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    pid = seeded_project["data"]["id"]

    resource_err = mcp_client.call_tool_error(
        "resource.upsert",
        {
            "project_id": pid,
            "plugin_slug": "core",
            "resource_key": "learning",
            "data_json": {"body": "not through system grant"},
        },
    )
    artifact_err = mcp_client.call_tool_error(
        "artifact.create",
        {"project_id": pid, "kind": "image", "uri": "/generated-assets/nope.png"},
    )
    artifact_update_err = mcp_client.call_tool_error(
        "artifact.update",
        {"project_id": pid, "artifact_id": 1, "status": "approved"},
    )
    artifact_archive_err = mcp_client.call_tool_error(
        "artifact.archive",
        {"project_id": pid, "artifact_id": 1, "reason": "cleanup"},
    )
    artifact_supersede_err = mcp_client.call_tool_error(
        "artifact.supersede",
        {"project_id": pid, "artifact_id": 1, "replacement_artifact_id": 2},
    )

    assert resource_err["code"] == -32007
    assert resource_err["data"]["tool"] == "resource.upsert"
    assert artifact_err["code"] == -32007
    assert artifact_err["data"]["tool"] == "artifact.create"
    assert artifact_update_err["code"] == -32007
    assert artifact_update_err["data"]["tool"] == "artifact.update"
    assert artifact_archive_err["code"] == -32007
    assert artifact_archive_err["data"]["tool"] == "artifact.archive"
    assert artifact_supersede_err["code"] == -32007
    assert artifact_supersede_err["data"]["tool"] == "artifact.supersede"
