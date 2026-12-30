from stackos.operations.actions import _approval_ref_for_action, _compact_action_output


def test_inline_requires_one_read_contract_per_resolved_key() -> None:
    from stackos.operations.actions.execution import _prefers_inline_read

    action = "linear.issues.get"
    first = {"key": "first", "action_ref": action}
    second = {"key": "second", "action_ref": action}
    read = {
        "key": "first",
        "risk_level": "read",
        "config_json": {"default_output_policy_json": {"mode": "inline"}},
    }
    other = {**read, "key": "second"}
    grants = {"resolved_action_contracts": [first, second], "action_contracts": [read, other]}
    assert _prefers_inline_read(grants, action)
    for contracts in (
        [read],
        [read, read],
        [read, other, other],
        [read, {**other, "risk_level": "write"}],
        [read, {**other, "key": []}],
        [read, {**other, "config_json": None}],
        None,
        1,
    ):
        assert not _prefers_inline_read({**grants, "action_contracts": contracts}, action)
    for resolved in (
        [first, first],
        [first, second, {**first, "action_ref": "other"}],
        [first, {"action_ref": action}],
        [first, {"key": "second"}],
        [first, {**second, "key": ""}],
        1,
    ):
        assert not _prefers_inline_read({**grants, "resolved_action_contracts": resolved}, action)


def test_approval_ref_for_action_resolves_template_contract_refs() -> None:
    grant_snapshot = {
        "template_plugin_slug": "branding",
        "resolved_action_contracts": [
            {
                "key": "image_generate",
                "action_ref": "utils.image.generate",
            }
        ],
        "action_contracts": [
            {
                "key": "image_generate",
                "action": "utils.image.generate",
                "approval_ref": "image_generation_approval",
            },
            {
                "key": "publish_linkedin",
                "action": "publish.linkedin",
            },
        ],
    }

    assert (
        _approval_ref_for_action(grant_snapshot, "utils.image.generate")
        == "image_generation_approval"
    )
    assert _approval_ref_for_action(grant_snapshot, "branding.publish.linkedin") is None


def test_telegram_file_download_compact_output_keeps_artifact_handoff_fields() -> None:
    compact = _compact_action_output(
        provider_key="telegram",
        operation="file.download",
        output_json={
            "artifact_ref": "/generated-assets/communication-media/telegram/issue.png",
            "artifact_id": 42,
            "filename": "issue.png",
            "mime_type": "image/png",
            "size_bytes": 123,
            "source_file_id": "tg_file_1",
            "source_message_ref": "telegram-message:12345:21",
        },
    )

    assert compact == {
        "artifact_ref": "/generated-assets/communication-media/telegram/issue.png",
        "artifact_id": 42,
        "filename": "issue.png",
        "mime_type": "image/png",
        "size_bytes": 123,
        "source_file_id": "tg_file_1",
        "source_message_ref": "telegram-message:12345:21",
    }


def test_file_backed_action_compact_output_keeps_file_pointer() -> None:
    compact = _compact_action_output(
        provider_key="provider",
        operation="operation.execute",
        output_json={
            "output_mode": "file",
            "file": {
                "path": "/tmp/generated/action-output.json",
                "absolute_path": "/tmp/generated/action-output.json",
                "uri": "/generated-assets/action-outputs/project-1/action-output.json",
                "content_type": "application/json",
                "schema_version": "stackos.action-output.v1",
                "schema_ref": "stackos.action-output.v1",
                "schema_operation": "schema.get",
                "semantic_name": "action-output",
                "bytes": 1200,
                "sha256": "abc",
                "top_level_shape": {"type": "object"},
            },
        },
    )

    assert compact == {
        "output_mode": "file",
        "path": "/tmp/generated/action-output.json",
        "content_type": "application/json",
        "schema_version": "stackos.action-output.v1",
        "schema_ref": "stackos.action-output.v1",
        "schema_operation": "schema.get",
        "semantic_name": "action-output",
        "bytes": 1200,
        "sha256": "abc",
    }
