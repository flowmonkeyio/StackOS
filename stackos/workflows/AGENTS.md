# Workflows Agent Notes

Read with the [root guide](../../AGENTS.md),
[workflow templates](../../docs/workflow-templates.md),
[run plans](../../docs/run-plans.md),
[agent presets](../../docs/agent-presets.md), and
[agent operating model](../../docs/agent-operating-model.md).

## Responsibility & Ownership Map

`stackos/workflows/` owns workflow template loading/validation, authoring guides,
project extension merge/policy rules, run-plan schemas, and grant snapshot
parsing:

- [`template_loader.py`](template_loader.py) and
  [`template_schema.py`](template_schema.py) load, cache, and validate built-in
  and project workflow templates against schema and engine invariants.
- [`authoring_guide.py`](authoring_guide.py) builds the canonical
  `workflowTemplate.authoringGuide` setup method, materialization policy, and
  completion contract consumed by both session and managed setup.
- [`workflow_extension_policy.py`](workflow_extension_policy.py) enforces
  project extension merge/replace/clear rules without silent field drops.
- [`run_plan_schema.py`](run_plan_schema.py) and
  [`run_plan_template_builder.py`](run_plan_template_builder.py) validate and
  instantiate concrete run-plan step graphs, inputs, and frozen contracts from
  effective workflow templates.
- [`run_plan_grants.py`](run_plan_grants.py) defines grantable vs. admin-only
  MCP tool sets (`RUN_PLAN_GRANTABLE_TOOL_NAMES`, `RUN_PLAN_OWNER_TOOL_NAMES`,
  `RUN_PLAN_ADMIN_ONLY_TOOL_NAMES`) and parses static step grant snapshots.
- [`secret_policy.py`](secret_policy.py) rejects embedded secrets in workflow
  templates, extensions, and run-plan metadata.
- [`advisory_receipts.py`](advisory_receipts.py) structures non-blocking
  advisory receipts recorded during workflow verification.

## Invariants & Non-Goals

- Core workflow code enforces structural, schema, grant, and secret-safety
  boundaries only; domain methods belong in plugins/templates and runtime
  judgment belongs with agents and operators.
- Admin/setup operations (`plugin.enable`, `account.revoke`, `connection.attach`,
  etc.) are never run-plan grantable.
- Do not add workflow-name or step-name special-casing in core code to drive
  domain quality gates or business routing.

## Focused Verification

- [`tests/unit/test_workflow_template_schema.py`](../../tests/unit/test_workflow_template_schema.py)
- [`tests/unit/test_run_plan_schema.py`](../../tests/unit/test_run_plan_schema.py)
- [`tests/unit/test_workflow_metadata_secrets.py`](../../tests/unit/test_workflow_metadata_secrets.py)
- [`tests/unit/test_advisory_receipts.py`](../../tests/unit/test_advisory_receipts.py)
- [`tests/integration/test_mcp/test_mcp_workflow_templates.py`](../../tests/integration/test_mcp/test_mcp_workflow_templates.py)
- [`tests/integration/test_mcp/test_mcp_run_plans.py`](../../tests/integration/test_mcp/test_mcp_run_plans.py)
