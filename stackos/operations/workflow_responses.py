"""Template, extension and resolved preset previews."""

from __future__ import annotations

import copy
from typing import Any

from stackos.operations.response_fields import (
    _MAX_COMPACT_LIST_ITEMS,
    _compact_mapping,
    _compact_value,
    _mapping_items,
    _safe_dict,
    _string_items,
)


def _compact_workflow_extension(data: dict[str, Any]) -> dict[str, Any]:
    out = _compact_mapping(data)
    for source, target in (
        ("input_defaults_json", "default_input_keys"),
        ("selected_context_json", "selected_context_keys"),
        ("template_overrides_json", "template_override_keys"),
    ):
        value = data.get(source)
        if isinstance(value, dict):
            out[target] = sorted(str(key) for key in value)
    required = data.get("required_input_keys_json")
    if isinstance(required, list):
        out["required_input_keys"] = [str(item) for item in required if isinstance(item, str)]
    return out


def _compact_workflow_extension_list(data: dict[str, Any]) -> dict[str, Any]:
    extensions = data.get("extensions")
    extension_items = extensions if isinstance(extensions, list) else []
    out = _compact_mapping(data)
    out["extensions"] = [
        _compact_workflow_extension(item) if isinstance(item, dict) else _compact_value(item)
        for item in extension_items[:_MAX_COMPACT_LIST_ITEMS]
    ]
    out["extensions_count"] = len(extension_items)
    if len(extension_items) > _MAX_COMPACT_LIST_ITEMS:
        out["extensions_truncated"] = True
    return out


def _compact_workflow_template_list(data: dict[str, Any]) -> dict[str, Any]:
    templates = data.get("templates")
    template_items = templates if isinstance(templates, list) else []
    # Names and selection evidence fit in a single bounded catalog, including
    # all shipped workflows. Details belong to the selected template.
    limit = 64
    summaries = []
    for item in template_items[:limit]:
        summary = _compact_mapping(item)
        if data.get("include_shadowed"):
            for key in ("precedence", "shadowed_by"):
                if item.get(key) is not None:
                    summary[key] = item[key]
        summaries.append({k: v for k, v in summary.items() if v is not None})
    out: dict[str, Any] = {
        "templates": summaries,
        "templates_count": len(template_items),
        "templates_truncated": len(template_items) > limit,
        "include_shadowed": bool(data.get("include_shadowed")),
    }
    if out["templates_truncated"]:
        out["templates_recovery"] = (
            "Filter workflowTemplate.list by plugin_slug or use response_mode=raw."
        )
    return out


def _compact_workflow_template_describe(data: dict[str, Any]) -> dict[str, Any]:
    out = _compact_mapping(data)
    spec = data.get("spec")
    if isinstance(spec, dict):
        compact_spec = out.get("spec")
        if isinstance(compact_spec, dict):
            if isinstance(spec.get("metadata_json"), dict):
                compact_spec["metadata_json"] = copy.deepcopy(spec["metadata_json"])
            out["detail"] = (
                "Selection overview. Use workflowTemplate.describe with the same scope and "
                "response_mode=raw for the full effective template before setup or planning."
            )
            if isinstance(data.get("project_extension"), dict):
                out["project_extension"] = _compact_workflow_extension(data["project_extension"])
    return out


def _compact_workflow_authoring_guide(data: dict[str, Any]) -> dict[str, Any]:
    # These are bounded, authored records. The generic scalar allowlist would
    # silently drop the use, write and completion boundaries of each mode.
    keys = (
        "schema_version",
        "source_of_truth_operation",
        "title",
        "summary",
        "response_guidance",
        "intent_modes",
        "agent_materialization_policy",
    )
    out = {key: copy.deepcopy(data[key]) for key in keys if key in data}
    out["workflow_setup_protocol"] = [
        {key: copy.deepcopy(value) for key, value in phase.items() if key != "ordered_actions"}
        for phase in _mapping_items(data.get("workflow_setup_protocol"))
    ]
    method = data.get("project_setup_method")
    if isinstance(method, dict):
        # Prompt consumers must fetch the complete instructions, never a clipped prompt.
        out["project_setup_method"] = {
            "version": method.get("version"),
            "modes": list(method.get("mode_prompts", {})),
            "guidance_ref": {
                "tool_name": "workflowTemplate.authoringGuide",
                "arguments": {"response_mode": "raw"},
            },
        }
    return out


def _compact_preset_list(operation_name: str, data: dict[str, Any]) -> dict[str, Any]:
    presets = data.get("presets")
    preset_items = presets if isinstance(presets, list) else []
    summaries = []
    for item in preset_items[:_MAX_COMPACT_LIST_ITEMS]:
        summary = _compact_mapping(item)
        if data.get("include_shadowed"):
            for key in ("precedence", "shadowed_by"):
                if item.get(key) is not None:
                    summary[key] = item[key]
        summaries.append(summary)
    out: dict[str, Any] = {
        "presets": summaries,
        "presets_count": len(preset_items),
        "presets_truncated": len(preset_items) > _MAX_COMPACT_LIST_ITEMS,
        "include_shadowed": bool(data.get("include_shadowed")),
    }
    if out["presets_truncated"]:
        out["presets_recovery"] = (
            f"Repeat {operation_name} with response_mode=raw for the full list "
            "or filter by workflow_key or plugin_slug."
        )
    return out


def _compact_agent_preset_resolution(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    workflow = data.get("workflow")
    if isinstance(workflow, dict):
        out["workflow"] = _compact_mapping(workflow)
    skill_requirements = _mapping_items(data.get("skill_requirements"))
    out["skill_requirements"] = [_compact_mapping(item) for item in skill_requirements]
    out["skill_requirements_count"] = len(skill_requirements)
    for key in ("required_agents", "recommended_agents", "optional_agents"):
        items = _mapping_items(data.get(key))
        out[key] = [_compact_resolved_agent(item) for item in items]
        out[f"{key}_count"] = len(items)
    for key in (
        "required_skill_presets",
        "recommended_skill_presets",
        "optional_skill_presets",
    ):
        items = _mapping_items(data.get(key))
        out[key] = [_compact_resolved_skill_preset(item) for item in items]
        out[f"{key}_count"] = len(items)
    for key in ("unresolved_requirements", "unresolved_skill_preset_requirements"):
        items = _mapping_items(data.get(key))
        out[key] = [_compact_mapping(item) for item in items]
        out[f"{key}_count"] = len(items)
    guidance = _string_items(data.get("setup_guidance"))
    out["setup_guidance"] = guidance[:_MAX_COMPACT_LIST_ITEMS]
    out["setup_guidance_count"] = len(guidance)
    if len(guidance) > _MAX_COMPACT_LIST_ITEMS:
        out["setup_guidance_truncated"] = True
    return out


def _compact_skill_preset_resolution(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    workflow = data.get("workflow")
    if isinstance(workflow, dict):
        out["workflow"] = _compact_mapping(workflow)
    for key in (
        "required_skill_presets",
        "recommended_skill_presets",
        "optional_skill_presets",
    ):
        items = _mapping_items(data.get(key))
        out[key] = [_compact_resolved_skill_preset(item) for item in items]
        out[f"{key}_count"] = len(items)
    unresolved = _mapping_items(data.get("unresolved_skill_preset_requirements"))
    out["unresolved_skill_preset_requirements"] = [_compact_mapping(item) for item in unresolved]
    out["unresolved_skill_preset_requirements_count"] = len(unresolved)
    guidance = _string_items(data.get("setup_guidance"))
    out["setup_guidance"] = guidance[:_MAX_COMPACT_LIST_ITEMS]
    out["setup_guidance_count"] = len(guidance)
    if len(guidance) > _MAX_COMPACT_LIST_ITEMS:
        out["setup_guidance_truncated"] = True
    return out


def _mark_preset_truncation(
    packet: dict[str, Any], out: dict[str, Any], describe_tool: str
) -> None:
    """Identify incomplete instructions in both description and resolution packets."""
    loaded = _safe_dict(packet.get("preset"))
    field = "prompt_contract" if describe_tool == "agentPreset.describe" else "operating_contract"
    contract = _safe_dict(_safe_dict(loaded.get("preset")).get(field))
    # Resolutions flatten contract fields into the preset summary.
    projected = _safe_dict(out.get("preset"))
    if "preset" in projected:
        projected = _safe_dict(_safe_dict(projected["preset"]).get(field))
    if packet.get("project_adaptation") == out.get("project_adaptation") and all(
        projected.get(key) == value for key, value in contract.items()
    ):
        return
    summary = _safe_dict(loaded.get("summary"))
    out["preset_truncated"] = True
    out["preset_recovery"] = (
        f"Call {describe_tool} with key={summary.get('key')!r}, the same project and source "
        "context, and response_mode=raw for the complete contract and adaptation instructions."
    )


def _compact_resolved_agent(item: dict[str, Any]) -> dict[str, Any]:
    loaded = _safe_dict(item.get("preset"))
    summary = _safe_dict(loaded.get("summary"))
    spec = _safe_dict(loaded.get("preset"))
    contract = _safe_dict(spec.get("prompt_contract"))
    preset = {
        key: summary.get(key)
        for key in (
            "key",
            "name",
            "version",
            "role",
            "role_class",
            "source",
            "plugin_slug",
            "generic_preset",
            "adaptation_required",
        )
        if summary.get(key) is not None
    }
    for key in (
        "mission",
        "responsibilities",
        "must_do",
        "must_not_do",
        "handoff_inputs",
        "handoff_outputs",
        "success_criteria",
        "self_check",
    ):
        if contract.get(key) is not None:
            preset[key] = _compact_value(contract.get(key))
    tools = _string_items(spec.get("recommended_tools"))
    preset["recommended_tools"] = tools[:_MAX_COMPACT_LIST_ITEMS]
    preset["recommended_tools_count"] = len(tools)
    if len(tools) > _MAX_COMPACT_LIST_ITEMS:
        preset["recommended_tools_truncated"] = True
    out = {
        "role": item.get("role"),
        "requirement": item.get("requirement"),
        "purpose": item.get("purpose"),
        "applies_to_steps": _string_items(item.get("applies_to_steps")),
        "handoff_notes": _string_items(item.get("handoff_notes")),
        "preset": preset,
        "project_adaptation": _compact_adaptation(item.get("project_adaptation")),
    }
    _mark_preset_truncation(item, out, "agentPreset.describe")
    return out


def _compact_resolved_skill_preset(item: dict[str, Any]) -> dict[str, Any]:
    loaded = _safe_dict(item.get("preset"))
    summary = _safe_dict(loaded.get("summary"))
    spec = _safe_dict(loaded.get("preset"))
    contract = _safe_dict(spec.get("operating_contract"))
    preset = {
        key: summary.get(key)
        for key in (
            "key",
            "name",
            "version",
            "skill_type",
            "source",
            "plugin_slug",
            "generic_preset",
            "adaptation_required",
        )
        if summary.get(key) is not None
    }
    for key in (
        "mission",
        "responsibilities",
        "must_do",
        "must_not_do",
        "required_outputs",
        "success_criteria",
        "self_check",
    ):
        if contract.get(key) is not None:
            preset[key] = _compact_value(contract.get(key))
    tools = _string_items(spec.get("recommended_tools"))
    preset["recommended_tools"] = tools[:_MAX_COMPACT_LIST_ITEMS]
    preset["recommended_tools_count"] = len(tools)
    if len(tools) > _MAX_COMPACT_LIST_ITEMS:
        preset["recommended_tools_truncated"] = True
    out = {
        "requirement": item.get("requirement"),
        "purpose": item.get("purpose"),
        "applies_to_steps": _string_items(item.get("applies_to_steps")),
        "setup_notes": _string_items(item.get("setup_notes")),
        "preset": preset,
        "project_adaptation": _compact_adaptation(item.get("project_adaptation")),
    }
    _mark_preset_truncation(item, out, "skillPreset.describe")
    return out


def _compact_adaptation(value: Any) -> dict[str, Any]:
    adaptation = _safe_dict(value)
    out = {
        key: _compact_value(adaptation.get(key))
        for key in (
            "generic_preset",
            "adaptation_required",
            "do_not_use_verbatim",
            "adaptation_status",
            "instruction",
            "required_agent_action",
            "prompt_assembly_order",
        )
        if adaptation.get(key) is not None
    }
    for key in ("required_context_refs", "conditional_context_refs"):
        if adaptation.get(key) is not None:
            out[key] = [
                {
                    field: _compact_value(reference[field])
                    for field in ("ref", "purpose", "required", "when")
                    if reference.get(field) is not None
                }
                for reference in _mapping_items(adaptation[key])[:_MAX_COMPACT_LIST_ITEMS]
            ]
    return out
