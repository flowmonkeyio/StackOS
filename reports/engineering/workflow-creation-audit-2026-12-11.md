# Workflow creation audit · 11 December 2026

**Historical baseline.** At the audited revision, a valid template update could silently drop a project's instructions. Large setup receipts were inaccessible through the bridge and managed workers lacked the report contract.

Plan 1030, ticket `audit-1030-a`, revision 1, source `02f47991`. Findings and proposed checks use isolated installs, a test daemon, simulated host processes and source inspection. No live hosts, customer changes or external actions.

## Follow-up in plan 1034

Use the current [template and extension rules](../../docs/workflow-templates.md#built-in-and-project-templates) for updates and forks. The loader checks the resulting active steps, including a plugin fallback exposed by disabling the project template. Failed compatibility checks preserve the working selection.

The [setup guide](../../docs/workflow-templates.md#agent-workflow-setup-lifecycle) covers mode selection, strict validation, the report schema and activation checks. [Scoped evidence reads](../../docs/operations.md#reading-setup-evidence-on-a-bounded-connection) recover prior and current sources. [Complete role resolution](../../docs/operations.md#reading-a-workflows-role-contracts) fit all eight engineering contracts in 387,437 bytes on the same bridge fixture. The measurements and reproduction steps below describe the earlier revision. Installed activation is tracked separately in the release record.

## What worked

| Path | Observed result |
| --- | --- |
| Discover and author | The [bridge](../../stackos/mcp/bridge/proxy.py#L80) exposed 11 direct tools across all six runtime identities. Grouped discovery and an exact batch of 12 descriptions found the workflow operations. The `workflowTemplate.authoringGuide` raw `minimal_template_yaml` validated and saved. Only the owning project saw it in the compact catalog. Malformed YAML and an invalid fork key returned 422. Changing content at the same version returned 409 and left the original intact. |
| Customize and run | The example passed structural validation. Strict validation failed without `goal`, then passed with an explicit input or an extension default. Updating selected context preserved omitted extension fields. Authoring, setup checks and forking created zero business plans. An explicit run completed both steps with the local instruction applied exactly once. |
| Package inspection | The [publish_plugin path](../../stackos/workflows/authoring_guide.py#L667) covers new distributed behavior. All 39 shipped workflow YAML files validated. They and the 11 agent and five skill preset YAML files matched the [wheel assets](../../pyproject.toml#L82) byte for byte. |
| CLI and console | The [documented CLI save](../../docs/workflow-templates.md#L915) with a wrapped JSON draft and `--project` produced the expected POST and arguments at the intercepted HTTP boundary. [Workflow detail](../../ui/src/views/WorkflowDetailView.vue#L53) reads the selected project and source for inspection. The console has no template builder. |
| Install and upgrade | Both a fresh wheel and an upgrade completed all 11 steps of engineering 0.8.11 with synthetic results. Each rejected eight invalid success reports without advancing the step, then accepted the corrected results. Seven role versions and the main skill (0.8.40) resolved. The old plan retained 0.8.10. Each new plan included the project instruction once. |

## Where work gets lost or repeated

### High · Check existing extensions when changing the active template

1. Save the guide example at 0.1.0. Add `step_overrides_json.clarify-goal.extra_instructions` through `workflowExtension.validate` and `upsert`. Complete a run.
2. Rename `clarify-goal` and its dependency reference to `clarify-purpose` in 0.2.0. Save succeeds. `workflowTemplate.validate` passes. `workflowExtension.validate` reports `unknown_step`. Strict `runPlan.validate` with a goal passes and `runPlan.create` succeeds without the instruction.
3. Validate and upsert the complete reviewed override map with the new key. The resulting claim has the default goal, selected context and one copy of the instruction. Saving the original 0.1.0 content again reactivates it and strands the 0.2.0 override. The completed run stays frozen and reports the version mismatch when 0.2.0 is active.

[The loader](../../stackos/workflows/template_loader.py#L879) switches versions. [Extension validation](../../stackos/workflows/template_loader.py#L659) catches the obsolete key only on its own path. [Plan construction](../../stackos/workflows/run_plan_template_builder.py#L186) looks up overrides by each current step ID. Reuse the same compatibility check before switching versions and when validating or creating new plans, including after plugin updates. Test both directions. An incompatible change should identify the missing key and preserve the working selection and historical runs. A compatible update should apply each instruction once.

### High · Let an agent recover a single workflow's setup evidence

The [setup repository](../../stackos/repositories/project_setup.py#L2180) preserved the local adaptation digest and restored nine full sources from their identities. A synthetic infrastructure-only report made 0.8.10 current at revision 1. Upgrading to 0.8.11 flagged an update and retained the old sources. A new report made 0.8.11 current at revision 2. No run plans appeared.

The bridge blocked full setup reads. We applied the [stdio limit](../../stackos/mcp/bridge/protocol.py#L34) to responses from the [bound setup fixture](../../tests/integration/test_mcp/test_mcp_project_setup.py#L418). The [detail reference](../../stackos/repositories/project_setup.py#L2417) already filtered `projectSetup.get` to `engineering.tracked-delivery`. Raw replies before setup and after a partial report with a successful workflow measured 678,943 and 2,060,516 bytes. Both exceeded the 524,288-byte limit. [Compact](../../stackos/operations/responses.py#L196) and `summary_only` replies fit but omitted source records and prior or latest results. Repeating the suggested read cannot recover that comparison.

Return source identities and support revision-pinned reads of one source or receipt in [projectSetup.get](../../stackos/operations/project_setup_state.py#L39). Test fresh setup and update across the actual byte boundary. Recover all nine records and prior results without gaps, and signal a changed revision before mixing pages.

### High · Supply the actual setup report contract

The [guide](../../stackos/workflows/authoring_guide.py#L305) asks managed workers to validate the final report. An empty object passes the [declared schema](../../plugins/core/workflows/project-setup.yaml#L71) and fails the [actual consumer](../../stackos/project_setup_workflow.py#L464) on `status` and `progress`. The [assignment](../../stackos/project_setup_execution.py#L416) points to the guide. Neither the guide nor the coordinator instructions names `workflow_results` or `expected_digest`.

Point the assignment to the existing read-only `toolbox.describe` for `projectSetup.report`. Its `report` property references [SetupReport](../../stackos/repositories/project_setup.py#L433) with all 22 definitions in a 43,396-byte reply. Verify a fresh agent can construct partial, needs-input and successful reports, catch missing fields before submission and return through the managed envelope. Preserve the existing-agent session's separate `projectSetup.report` ownership.

The three managed hosts using inline instructions share a [digest requirement](../../stackos/repositories/project_setup.py#L118). For `Review: résumé` followed by a newline, all three rejected SHA-256 of plain UTF-8 and of JSON with literal Unicode. All accepted the digest of the JSON string with ASCII escapes, including the quotes. The field schema specifies only the hex shape. Supply the owner-derived value or an exact serialization example. Round-trip Unicode and multiline text on every inline host and retain rejection after an instruction changes.

### Medium · Make discovery point to data agents can actually read

| Observation | Owner and acceptance check |
| --- | --- |
| The [guide](../../stackos/workflows/authoring_guide.py#L746) tells agents to compare outcomes and use boundaries in `workflowTemplate.list`. Even the [raw summary](../../stackos/workflows/template_loader.py#L114) lacks `experience.outcome`, `when_to_use` and `when_not_to_use`. | Use list summaries to narrow candidates and `workflowTemplate.describe` for the actual decision. Test a vague goal with two similar names and opposite exclusions. |
| The [compact guide](../../stackos/operations/workflow_responses.py#L92) measured about 26.6 KB on the wire versus 131.2 KB raw. All six modes retained only keys. Phases retained only key and purpose. The response still suggests performing setup from compact. | Preserve concise use and mutation boundaries, direct setup and authoring to the existing raw reference once and assert the nested fields in the bridge result. |
| Seven of eight [guide examples](../../stackos/workflows/authoring_guide.py#L1329) were callable verbatim. The describe example pins project 1 and was correctly refused on project 6 with `-32007`. | Omit the injected ID on a bound bridge. Explain explicit IDs for global sessions and project-scoped CLI calls. Run every example against a different project number. |
| The combined raw engineering preset packet measured 707,584 bytes on the Claude Code bridge fixture, above the 524,288-byte limit. Compact used 280,830 and flagged all eight contracts as incomplete. Each individual raw read fit (58,546–145,802 bytes). | Align [local guidance](../../.codex/orchestrator/sdlc-delivery-orchestrator.md#L32) with the [shipped skill](../../plugins/stackos/skills/stackos/SKILL.md#L111). Keep targeted raw reads. Start with compact resolution, retrieve missing applicable roles by key and test reuse of current contracts. Raw workflow detail fit at 177,666 bytes. |

### Medium · Clarify the next action

- In a bound Grok bridge fixture the [save schema example](../../stackos/mcp/tools/workflows.py#L95) became `{}` after project injection stripped the only field. Calling it yielded `-32602` for a missing draft. The second validate example used `template_json={}` and lacked key, name and steps. The fork example worked. Reuse a [valid operation draft](../../stackos/operations/workflow_templates.py#L342) and replay examples after injection.
- [Readiness](../../stackos/operations/readiness/workflow.py#L106) returned `context_status=not_evaluated` and `execution_ready=false` for the sample, yet the only conditional suggestion was `runPlan.create` without a goal. Nothing executed. Lead with context inspection and read-only validation. Test that missing inputs surface during setup and defer creation to authorized operation.
- [Fork](../../stackos/workflows/template_loader.py#L975) copied the overridden description and recorded `based_on`. The default goal, local step instruction and extension stayed with the original key. Describe this split in the operation contract. Test that a fork requires fresh setup and strict validation without the old default fails.
- The [plugin tutorial](../../docs/extending.md#L229) produced three `list_type` errors at `steps.0–2.instructions`. Use instruction lists or link to the validated guide example. Run each retained YAML example through the shipped validator.

## Host coverage

[Host capabilities](../../stackos/host_mcp/service.py#L1825) determine managed launch and requested review mode. The same MCP authoring path applies in each case.

| Host | Managed role input | MCP routing for managed work | Requested review mode |
| --- | --- | --- | --- |
| ChatGPT / Codex | Project source reference | Per call | Workspace write |
| Claude Code | Inline | Per call | Workspace write |
| Grok | Inline | Workspace | Workspace write |
| Antigravity | Inline | Workspace | Normal |
| Claude Desktop | Existing session only | Unavailable | Unavailable |
| Hermes | Existing profile registration only | Unavailable | Unavailable |

Seven roles across four managed hosts and fresh plus resumed sessions gave 56 simulated transport checks. The two remaining hosts accounted for 28 policy checks. These establish routing and eligibility. Native activation, effective local permissions and model behavior require evidence from each actual host.
