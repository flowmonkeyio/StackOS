# Engineering workflow audit · 11 December 2026

**Fix the handoff and recovery rules first.** A delegated planner receives instructions both to launch delivery and to leave launch to its owner. A reviewer can also cause repeated work by reopening an earlier step while the accepted implementation stays unchanged. Exact criterion matching is valuable, but it can preserve a poorly defined requirement all the way to verification.

This audit covers `engineering.tracked-delivery` 0.8.10 on `7b66fe8c`, project 1 extension 21, the shipped engineering presets and this repository’s Codex adaptations. Plan 1029, revision 1, records the audit. The recommendations below use the existing owners and steps. This report changes no behavior.

## High priority

### 1. Give one actor the handoff

The [planning preset](../../plugins/engineering/agent-presets/sdlc.yaml#L291) tells the planner to claim verification and call `tracker.startDelivery`. Lines 295–299 prohibit that in both delegated modes. The [local planner](../../.codex/agents/sdlc-planning.toml#L68) repeats the launch direction. The [ticket step](../../plugins/engineering/workflows/tracked-delivery.yaml#L534) names the right parent, then line 546 says to activate from the active step. During planning that would be `plan-tickets`. Its child could become eligible early or fail the [parent bridge check](../../stackos/repositories/tracker/graph.py#L336).

**Repair and test.** Align those sources with the [orchestrator’s authority rules](../../.codex/orchestrator/sdlc-delivery-orchestrator.md#L336). In terminal delivery, delegated planning returns packets and main writes the graph. Main can choose one automatic handoff after readiness. A planner already running under automation may materialize only explicitly assigned children and dependencies, then return its result. Exercise both paths and assert one orchestration owner, no second launch, activation from the attached `verify-delivery` mirror and terminal children blocking `review-delivery`. Plan 1029 used that graph at tracker revision 32222. The instruction conflict is confirmed. A duplicate launch was not observed.

### 2. Distinguish a rewind from new work

The [runner](../../stackos/task_delivery.py#L4981) remembers all completed tickets, including mirrors. Its [progress check](../../stackos/task_delivery.py#L5665) can rescan if any one becomes unstarted when the current step returns to pending. [Reopening an earlier step](../../stackos/repositories/run_plans.py#L592) can satisfy that check by itself. The [three-repair limit](../../stackos/task_delivery.py#L5520) applies to ordinary ticket review.

A bounded variant of the [reopen integration fixture](../../tests/integration/test_repositories/test_task_delivery.py#L399) exercised the real delivery loop with a test scheduler and simulated agent returns.

1. Start from `False-repair`. Deliver and approve one producer commit. Keep its ticket complete and omit both the correction patch and producer requeue.
2. On the first four visits to `measure`, store the same missing-consumer observation, reopen `assemble` and return `repair`. Keep the candidate and sessions unchanged.
3. Force success on visit five. The trace contained **13 agent calls** across one producer delivery and review, five assemble/measure pairs and one finish. It ended complete with one commit.

An independent version omitted even the context update. Direct success took five calls. Four preceding-step rewinds again took 13. Reopening only the current step with `repair`, or reopening the earlier step and returning `blocked`, each stopped at four calls. This demonstrates redundant cycles on a generic three-step fixture. It does not establish an infinite loop or a deployed incident. An earlier mirror can legitimately need new proof.

**Repair and test.** Have the assigned reviewer identify the changed prerequisite, owner correction or bounded diagnostic before repeating a finding, as [verification already requires](../../plugins/engineering/workflows/tracked-delivery.yaml#L613). At the runner’s progress check, distinguish repeated resets of the same mirrors from a substantive change using persisted correction and attempt evidence. Preserve the first legitimate mirror correction. Test an unchanged repeat stopping with its original finding, a changed prerequisite resuming, a real child requeue progressing, and the [ordinary fourth rejection](../../tests/integration/test_repositories/test_task_delivery.py#L8192) still stopping. Keep engineering judgment in the role contract.

### 3. Separate failed evidence from successful output

The shared [result instruction](../../plugins/engineering/agent-presets/sdlc.yaml#L458) and [local delivery role](../../.codex/agents/sdlc-delivery.toml#L57) direct agents to validate decoded mirror outputs against the frozen schema. The [verification schema](../../plugins/engineering/workflows/tracked-delivery.yaml#L1133) allows only valid evidence with all required checks passed. A one-case schema probe passed the successful control and rejected both truthful variants, a failure in `failed_checks` and a blocked check in `required_unexecuted`. The [run-plan owner](../../stackos/repositories/run_plans.py#L892) applies this validation only on success.

**For failed checks**, tell delivery and review to validate the launcher envelope on every return. For success, validate the complete acceptance output. For failed or blocked work, preserve the actual check, result and reason in the existing receipt. For authorized correction, preserve evidence before reopening and return `repair`. Exercise all four outcomes with the real engineering schema. Only success may advance the gate. No agent should have to omit a failure to produce a valid report.

The reverse mismatch also matters. An additional probe created separate one-step plans with the [engineering output contracts](../../plugins/engineering/workflows/tracked-delivery.yaml#L979). [Recording success](../../stackos/repositories/run_plans.py#L894) completed each of four plans carrying, respectively, an all-empty test plan, readiness `block`, review `repair` and tracker audit `block`. Removing the readiness reason correctly failed with `step_output_validation`. This isolates the generic lifecycle boundary. The full engineering workflow was not executed in these probes.

**Repair and test.** Give main and the assigned mirror role matching examples that map block, repair and approval to their permitted outer statuses. Constrain the existing engineering success schemas to accepting decisions. Keep non-success evidence intact. Replay the four mismatches and a legitimate approval against the engineering contract, leaving unrelated workflow vocabulary outside the generic runner.

### 4. Let withdrawn work stay withdrawn

[Verification](../../plugins/engineering/workflows/tracked-delivery.yaml#L603) requires every attached implementation child to have independent acceptance. The [main preset](../../plugins/engineering/skill-presets/sdlc.yaml#L151) repeats that direction immediately before explaining exclusions. The [tracker](../../docs/task-tracker.md#L2119) permits an authorized withdrawal. The [runner](../../stackos/task_delivery.py#L2612) presents `child_dispositions` separately from `accepted_receipts`.

**Repair and test.** In planning, verification and [local main guidance](../../.codex/orchestrator/sdlc-delivery-orchestrator.md#L275), require independent acceptance of every remaining obligation and reconciliation of each exclusion. Simulate an operator keeping export A and withdrawing notification B after design.

- Main quiesces affected work, preserves receipts, reopens from the earliest affected gate, increments the constraint revision and retires B. Record B’s exclusion with the exact parent, status, reason and decision source. Deferral also needs a resume owner and condition. Remove only obsolete success dependencies.
- [Coverage probes](../../stackos/repositories/run_plan_output_contracts.py#L79) rejected A alone while B was current, accepted A alone after retirement, rejected B as extra afterward and rejected edited wording for A.
- [Tracker controls](../../tests/integration/test_repositories/test_task_delivery.py#L6717) block bare skipped status, accept valid exclusions for containment, preserve explicit blocking edges and [protect nested obligations](../../tests/integration/test_repositories/test_task_delivery.py#L6861). A newly discovered caller necessary for export stays in scope. Work on B stops.

## Medium priority

### 5. Catch empty work before it travels

In a historical sample of direct Codex and Claude tool calls from November 11 through December 10, 25 submitted requirements briefs had a nonempty effective contract. Of 26 current acceptance cases, **nine lacked a nonblank source**. None had a blank statement. The sample retained 12 files explicitly referencing the workflow and 29 file/plan groups containing at least three distinct current engineering step names. It excluded lines over 1 MB and deduplicated call IDs per host. Submissions may include retries and older versions. The counts cannot establish an acceptance rate.

In-memory probes passed the shipped contracts to [the output validator](../../stackos/repositories/run_plan_output_contracts.py#L146). They isolated the following boundaries.

| Input | Observed result | Narrow repair and check |
| --- | --- | --- |
| [Current criterion](../../plugins/engineering/workflows/tracked-delivery.yaml#L817) missing its source or with an empty statement | Both survived definition and exact verification. Duplicate current IDs failed only at verification. | Require nonblank source and statement for new current cases. Check identity collisions during definition. Exercise a valid retirement and a duplicated current ID. |
| [Design, test and ticket plans](../../plugins/engineering/workflows/tracked-delivery.yaml#L942) with every required field present but all values empty | All three passed. Omission of each output failed. | Require an identifiable owner, a traceable task and an evidence basis. Allow empty inapplicable lists. Have readiness walk one criterion to its receiving consumer and a check that fails if the behavior is missing. |
| Readiness approval with a blocker or [review approval](../../plugins/engineering/workflows/tracked-delivery.yaml#L1163) with a required repair, both lacking evidence | Both passed. Omission of either output failed. | Constrain approval in the workflow schema to evidence-backed decisions without unresolved blockers or required repairs. Retain historical fixes and unrelated suggestions in their own fields. Test rejection of contradictions and approval with an unrelated followup. |

These probes isolated structural acceptance. Actual independent review still owns the quality decision.

### 6. Remove stale duties and shorten the path to the assignment

- [Local main instructions](../../.codex/orchestrator/sdlc-delivery-orchestrator.md#L517) carry an imperative to extend P07 storage and reader proof from `c1368030`. Retire this task-specific paragraph and keep the adjacent failure classification. Simulate a documentation assignment and confirm it produces no P07 work. A speculative module rename belongs in [nonblocking followups](../../plugins/engineering/agent-presets/sdlc.yaml#L574).
- All five local preparation roles require a separate repair commit for each pass, including [planning](../../.codex/agents/sdlc-planning.toml#L27). [Shipped guidance](../../plugins/engineering/agent-presets/sdlc.yaml#L117) limits this to source repairs. Align the wording. Exercise both an independently reviewed descendant commit and an [admitted evidence-only recheck](../../tests/integration/test_repositories/test_task_delivery.py#L9512) at its pinned candidate.
- The seven parsed Codex `developer_instructions` total 163,698 UTF-8 bytes. Exact lines longer than ten trimmed characters repeated across files account for 84,139 bytes after counting each line once per file and discounting its first copy globally, excluding line breaks. The mission begins after 8,716–9,741 bytes. Put the mission, decision boundary and return first. Route queue administration, source adoption and setup detail to the applicable owner. Retain authority and stop rules inline. Compare fresh and resumed assignments for correct decisions before measuring payload savings. Actual token savings remain unmeasured.

## Handoff map

The [workflow](../../plugins/engineering/workflows/tracked-delivery.yaml#L63) declares four required roles and three recommended roles. The [main skill](../../plugins/engineering/skill-presets/sdlc.yaml#L2) is 0.8.39. The [local main guide](../../.codex/orchestrator/sdlc-delivery-orchestrator.md#L3) names workflow 0.8.8 and skill 0.8.25 with scoped amendments through 0.8.39. Likewise, the [seven Codex registrations](../../.codex/config.toml#L37) use adapted contracts. Version differences warrant a content comparison before adoption.

| Step | Responsible method and handoff | Frozen automatic assignment |
| --- | --- | --- |
| [scope-work](../../plugins/engineering/workflows/tracked-delivery.yaml#L386) | Main and [planning](../../.codex/agents/sdlc-planning.toml#L36) fix outcome, exclusions, authority and revision. | Delivery |
| [define-requirements](../../plugins/engineering/workflows/tracked-delivery.yaml#L419) | The [requirements specialist](../../.codex/agents/sdlc-requirements-flow-definer.toml#L30) links cases to the request and retains supersession. | Delivery |
| [discover-impact](../../plugins/engineering/workflows/tracked-delivery.yaml#L448) | Recommended [explorer](../../.codex/agents/sdlc-codebase-explorer.toml#L30) follows actual producers and readers. | Delivery |
| [design-approach](../../plugins/engineering/workflows/tracked-delivery.yaml#L472) | Recommended [architecture](../../.codex/agents/sdlc-architecture.toml#L30) selects the owner and records rejected alternatives. | Delivery |
| [design-tests](../../plugins/engineering/workflows/tracked-delivery.yaml#L495) | Recommended [test designer](../../.codex/agents/sdlc-test-designer.toml#L31) separates ticket proof from integration proof. | Delivery |
| [plan-tickets](../../plugins/engineering/workflows/tracked-delivery.yaml#L529) | Planning carries criteria, dependencies and evidence into executable packets. | Delivery |
| [review-design](../../plugins/engineering/workflows/tracked-delivery.yaml#L574) | Independent [reviewer](../../.codex/agents/sdlc-delivery-reviewer.toml#L36) checks actual readiness against original scope. | Review |
| [verify-delivery](../../plugins/engineering/workflows/tracked-delivery.yaml#L598) | [Delivery](../../.codex/agents/sdlc-delivery.toml#L34) uses independently accepted children and closes remaining proof. | Delivery |
| [review-delivery](../../plugins/engineering/workflows/tracked-delivery.yaml#L635) | Reviewer reconciles findings with the assembled candidate and current contract. | Review |
| [audit-tracker](../../plugins/engineering/workflows/tracked-delivery.yaml#L673) | Main in terminal delivery checks evidence, dependencies and unresolved work. | Review |
| [release-closeout](../../plugins/engineering/workflows/tracked-delivery.yaml#L712) | Main reconciles readiness, release authority and actual deployment. | Review |

The [assignment resolver](../../stackos/task_delivery.py#L3365) chose seven `delivery_agent` and four `review_agent` assignments with either the two base roles or all seven declared roles added. Explicit task selection overrode a frozen alias. If handing off before verification, check the actual assignment against the required preparation contract. The usual handoff at verification has one delivery and three review mirrors remaining. The separate [release-ops preset](../../plugins/engineering/agent-presets/sdlc.yaml#L606) 0.2.4 has no declared role here and grants no release authority.

An isolated [resume check](../../stackos/task_delivery.py#L2990) selected current instructions on a fresh launch, kept the retained snapshot for the same source and rejected a changed source reference. These function checks did not launch an installed host.

## What happened in plan 1023

The preceding [agent experience audit](agent-experience-audit-2026-12-11.md) began as direct tracker work. After the operator required tracked delivery, main closed the original task as provenance and used plan 1023 as the sole delivery record. Resolve workflow intent before the first tracker write. The correction preserved the earlier work and still required design and independent review.

| Full signoff candidate | Python result | What justified continuing or stopping |
| --- | --- | --- |
| `293758c0` | 9,838 passed, 2 failed, 4 skipped | Two type checks reached validation before provider ranges. Preserve separate type and range controls. |
| `a73f65d0` | 9,852 passed, 3 failed, 4 skipped | Two retry fixtures changed grants. The scheduler finished after a single aggregate deadline. Test same-claim reuse and different-run rejection, then check progress per invocation and final retirement. |
| `7b66fe8c` | 9,857 passed, 4 skipped | Full signoff passed, including UI tests and build. Four pinned-package rejection controls skipped. Three independent reviewers accepted the integrated revision. Stop here for local source delivery. |

The final suite included 518 cases in the task delivery module. The separate rewind variant above is an audit experiment. This report does not claim installed activation, deployment or independent acceptance of any proposed fix.
