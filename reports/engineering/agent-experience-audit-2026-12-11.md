# StackOS agent experience audit · 11 December 2026

Compared with `1112c1cc` on `main`. The candidate changes the shipped bridge, operation contracts, compact responses, package skill and documentation. It adds no operations, workflows, approvals or agent presets.

## Coverage

| Inventory | What was checked |
| --- | --- |
| [273 operations](agent-operations-2026-12-11.csv) | Surface, grant policy, bridge path, response modes, advertised schemas, examples and exact discovery size. 229 MCP, 271 REST and 245 CLI registrations overlap. |
| [424 actions in 17 plugins](agent-actions-2026-12-11.csv) | Unique public refs, fresh-project availability, connector registration, 424 input, 424 output and four provider-scope schemas, compact descriptions and references from workflows. |
| [39 workflows](agent-workflows-2026-12-11.csv) | 192 steps, 243 references to 211 action contracts covering 155 actions, 89 agent requirements and 39 main-agent skill preset requirements. All resolve. |

The operation inventory uses `1` for any mismatch between registered example arguments and compact `operation.describe` output. Byte columns for gated calls measure the denial, and blank cells indicate operations outside MCP. Only accessible descriptions contribute to the size comparison. Eleven REST or CLI entries lack authored samples, covering an account status, an OAuth callback, backups and the finance console. All 229 MCP operations have samples.

The bridge offers nine direct operations and two virtual toolbox tools. A bound project without a run can also reach 187 operations through the toolbox. Two more need controller authority, 20 require a step grant and 11 require local administration. The remaining 44 registry operations have no MCP surface. Discovery counts describe routing. Project scope, approval, readiness and argument checks still govern execution.

The fresh offline project had five ready actions, 376 missing credentials, 34 deferred, eight requiring a project implementation and one internal non-executable action. Of the 381 connector-backed actions, all 122 dispatched by the package matched its action and operation directly. For the 259 custom adapters, 230 matched package names, 19 had no same-key package entry and ten used a different underlying operation. Those 29 rely on adapter mappings. Static comparison alone cannot verify external behavior. Nine workflow contracts use deferred actions and nine use project-local actions. The four nonoptional references among those fall within alternative routes. Readiness for the selected route still matters.

## Evidence from agent sessions

Sampled direct StackOS tool envelopes dated November 11 through December 10 in local Codex and Claude histories across multiple working directories. Counted unique call IDs per host, excluding composed calls and records over 1 MB. The report contains aggregate counts only.

| Host | Files with calls | Direct calls | Same tool and arguments seen earlier in file | Adjacent identical calls |
| --- | ---: | ---: | ---: | ---: |
| Codex | 67 | 2,215 | 283 | 21 |
| Claude | 34 | 3,856 | 90 | 4 |

Across 6,071 direct calls, 373 repeated an earlier call in the same file and 25 were adjacent repeats. The comparison requires both the tool name and full arguments to match. Adjacency is within each file's StackOS sequence. Other work may intervene. Of 188 startup calls, 127 repeated a previous startup with identical arguments. Four claims changed from `ack` to `compact` on the next call. Eight results contained run-context diagnostics, eight had unknown-tool indicators, and three tracker reads had oversized-response indicators. These are leads for reproductions. Polling, state changes and fresh sessions can justify repeats. The sample cannot establish a waste rate or a production improvement.

Within each file, three-call windows showed 107 Codex record → claim → record sequences, 106 claim → record → claim sequences and 30 consecutive tracker read triples. Three run-context errors involved startup followed by two descriptions. Claude had 35 startup → connection inventory → action sequences, 45 inventory → action → action sequences and 3,267 consecutive action triples. One host-error sequence ended in an action receipt read. Windows overlap and consecutive actions can represent distinct intents.

## Design and verification scope

[Engineering delivery](../../plugins/engineering/workflows/tracked-delivery.yaml) plan 1023, revision 1, treats the earlier manual audit as input. Its approved design gives each decision one existing owner.

- **Discovery and dispatch (AC1)** share operation metadata, bridge scope and current grant checks. A host alias changes spelling only. Direct reads use target IDs, while step work uses outer run authority. Reuse known catalog metadata, refresh stale diagnostics explicitly and fail a failed refresh before dispatch. Keep project and grant checks fresh even when the schema is cached.
- **Workflow continuity (AC2)** keeps full data with the original owner. Give agents the next decision in compact form. Preserve execution fields, ordered dependencies, board state and empty values where absence is ambiguous. Provide a scoped read for any omitted contract. Never re-claim a step to fetch its details.
- **Volume and recovery (AC3)** bound the response at the appropriate query or presentation layer. Keep stable pagination, raw compatibility and effect receipts. Receipts and the original intent determine whether a retry is safe. The final transport guard must distinguish a recoverable read from an uncertain mutation.
- **Independent evidence (AC4)** uses new reviewers on a frozen revision. Simulate the historical call order with synthetic inputs in isolated projects. Count host requests, daemon calls and provider invocations separately. Store the exact revision, checks and decisions on delivery ticket `ax-1023-contract`.

As of December 11, [Codex MCP guidance](https://developers.openai.com/codex/mcp/) describes the host integration. The [MCP tool result specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) recommends a text copy of structured results for compatibility. Retain that copy and measure the complete wire response. [Anthropic’s guidance on tool design](https://www.anthropic.com/research/writing-tools-for-agents) also informed the use of actual call sequences, scoped filters and actionable recovery.

## Findings and changes

| Agent problem | Correction and verification |
| --- | --- |
| Startup suggested further setup and ordinary discovery repeated the same metadata. | Reuse the binding, give global calls explicit project guidance, deduplicate names and avoid reloading an already fresh catalog on a miss. Exact discovery keeps input constraints, access requirements and read/write hints. Explicit diagnostics refresh the full schema. |
| Run discovery offered dual-use tools without the active grant. Direct setup attempts could also be sent through unnecessary run resolution. | Derive availability from the shared scope decision. Preserve direct use outside workflows. Route granted browser operations through the toolbox with outer run authority. Test both sides and keep the same read/write diagnosis on hosts using underscores. |
| The first explicit workspace read and a global project read duplicated matching lookups. Grant errors treated an unclaimed step as an active step with no grants. | Reuse a matching authoritative read within the request. Keep distinct scope checks. Use the observed running step to distinguish claim guidance from a missing grant. |
| Grouped discovery counted zero rows. Action receipts and account connections appeared under system. | Count the names in groups, default bridge discovery to MCP, group lifecycle calls under actions and accounts and connections under auth. Preserve explicit surface filters and host naming conventions. |
| The generic field filter changed example arguments for 99 operations. Thirty-one MCP operations lacked examples. | All 229 now have examples. All 270 MCP registry examples and the embedded input examples validated. Compact examples match their registered arguments. An oversized example list has an explicit raw recovery request. Response modes use a single policy-specific selector. |
| Catalog and enum reads returned empty objects. Some workflow roles resolved but could not be found in filtered lists. | Added bounded catalog summaries, specific recovery calls, complete enum values and effective-template lookup. Filtered discovery now includes three previously missing agent matches and four skill matches. Checked 52 agent and five skill presets and all 518 recommended operation references. |
| Claims and tracker reads dropped handoffs, acceptance details or dependency previews. | Preserve bounded step instructions, outputs, direct dependencies, approval and recovery context. Use an exact step read for missing detail. Preserve tracker execution and dry-run dependency evidence. Full revision pages now expose a cursor. |
| A lossy resource schema preview could omit constraints or make a valid record look invalid. | Preserve a complete schema or an explicit read for recovery. The reference census covered 74 schemas, 70 complete and four with recovery. |
| Three workflow labels disagreed with their actions. | [GTM follow-up 0.1.1](../../plugins/gtm/workflows/customer-follow-up.yaml) identifies optional note and task writes as CRM operations. [SEO website analysis 0.6.2](../../plugins/seo/workflows/website-analysis.yaml) identifies scraping as a read and makes its paid credits explicit. Optionality, approvals and budget controls are unchanged. Existing plans keep their frozen versions and may report drift. The catalog comparison now finds zero provider, capability or risk mismatches. |
| Attached children were told to record a parent step. Failed verification checks asserted that their conditions passed. | Only generated mirrors get step instructions. All three brief readers direct attached children to tracker updates. Verification reuses the ticket’s blocker list and reports actual unmet prerequisites, missing criteria and open blockers. |
| The full opt-in action inventory repeated setup directions until the bridge rejected the reply. | Compact results above 50 rows share identical visibility and setup decisions through `exposures[exposure_ref]`. All 424 rows matched the raw decisions, order, risk and availability. Smaller searches keep inline decisions. Raw clients keep full rows. |
| Incomplete and wrongly typed inputs could trigger connector exceptions. | Check payload structure before calling validators that assume typed fields. Keep independent context and account issues. Test missing invoice dates and malformed values across action families without any provider call. |
| Compact action reads hid availability, provider scope, compatibility and replay state. | Keep the policy decision, scope and repair fields. Fit complete small schemas in the first call and mark larger schemas with a raw recovery request. Distinguish action-owner reuse from dispatcher replay. A mocked repeat produced one provider write. |
| Five mismatched retries returned an earlier success. One simulated request to dispatch received a dry-run result. | Bind the dispatcher receipt for explicitly keyed action and communication calls to the parsed request and execution scope. An exact retry can change response mode. A changed request or an older receipt without proof returns a conflict with inspection guidance before another dispatch. |
| An explicit key could cross direct and workflow entry points when the action owner recovered an earlier receipt. | Check the stored run, plan and step before returning foreground results, background reservations and durable jobs, including a concurrent reservation winner. Direct calls require absent workflow links. Test in both directions and preserve same-scope recovery. |
| Large pages skipped resources, obscured messages or exceeded the bridge ceiling. | Cursor after the last visible resource. Apply project and message filters before selecting the latest history. Preserve requested fields. Page durable receipts in sealed order. A 1,000-item fixture returned 20 pages of 50 once each, all below 34 KB. Cross-job cursors failed. |
| Routing policy, ingress diagnostics, request leases, money and budget totals, and sitemap results lost decision fields. | Preserve the relevant typed fields and warn on omissions. Test both permitted and denied destinations. Normal delivery stays on the raw-only communication tools. Browser listing uses one reconciled inventory. |

## Output cost

| Measure in bytes | Before | Candidate |
| --- | ---: | ---: |
| Exact descriptions summed across the 196 ordinary paths | 986,946 | 397,212 |
| Median exact description | 4,551 | 1,600 |
| `tracker.get` exact description | 10,015 | 4,688 |
| Median compact `action.describe` data | 2,609 | 2,563 |
| Largest compact `action.describe` data | 21,438 | 5,955 |
| Shipped StackOS skill | 37,685 | 28,400 |

Sizes use UTF-8 JSON with compact separators for the structured result of one exact name per request with bound project injection, or the action's compact data object from an isolated SQLite catalog. They exclude the MCP text mirror. The skill uses file bytes. The 59.8% aggregate reduction in exact discovery measures serialized volume. Token use depends on the host and tokenizer. Complete policies and handoffs can increase individual responses.

The 512 KiB stdio ceiling includes both MCP representations. The full compact `action.list` with unavailable integrations included fell from 952,874 to 446,689 wire bytes. It uses 94 distinct exposure records. All 13 plugin-scoped action inventories also fit, the largest at 118,858 bytes. Keep using narrow searches when the provider, plugin or action is known.

In the offline fixture, `catalog.list` measured 5,112,660 wire bytes raw and 35,636 compact. Raw communications, GTM and utilities catalogs each exceeded the ceiling. Recovery now points to scoped action lists. Seven compact action descriptions still mark one or more oversized schema sections for full inspection.

## Verification

The preliminary selection passed 1,983 tests. Independent review still exposed incorrect grant availability, lossy resource schemas and missing tracker board state. The broader suite passed 9,814 tests with four skips during implementation. These observations predate the freeze. Final review and signoff results belong to the revision-specific receipt on the delivery ticket.

### Independent findings and repair history

| Revision | What changed the decision |
| --- | --- |
| `293758c0` | Three independent reviewers simulated real call sequences. They found duplicate matching lookups, misleading guidance before claiming a step, a manual child described as its parent, failure messages that said the check passed, and successful dispatcher replay after changing an action, account, payload or dry-run choice. |
| `f5abb839` | Four independent simulations and 178 tracker tests verified the corrected child, mirror, resume and blocker behavior. |
| `8b2d0b66` | The 2,215-test integration selection passed. Simulations covered all 13 dual-use tools across four grant states and confirmed one matching workspace or project read. A 22-call approval sequence survived four fresh bridges, a deliberate denial and two successful claims and records. All five changed requests were rejected. Testing the same explicit key across direct and workflow entry points then exposed an independent fallback to an action receipt owned by another execution context. |
| `371ae674` | Full signoff on the initial commit had 9,838 passes, four skips and two failures on expected error codes. Stripe and Shopify tests now assert the precise path and actual type for malformed values. They separately reject typed values outside the domain range. The two repository suites passed 435 tests. |
| `a73f65d0` | Direct and granted calls could no longer exchange receipts. Both original records stayed intact. A reviewer then advanced only the dispatcher clock past its 24-hour window after reopening a step. The fallback still returned the old claim’s receipt. Retained action and job creation times now distinguish prior claims with the same IDs. The regression checks both an unchanged claim and a new claim after expiry. |

### Measured workflow

A synthetic global session used an existing isolated project, exact discovery, validation, creation, startup, run-scoped discovery, two claim/record pairs with a dependency and a final tracker read. Each record used `ack`. A missing board column required one raw tracker read on the baseline. Both runs ended on `done` with two complete tickets and the expected evidence handoff. No message was sent.

| Simulation | Agent requests | Daemon requests | Response bytes including text mirror and newline | Ungranted send advertised as allowed |
| --- | ---: | ---: | ---: | --- |
| `1112c1cc` | 12 | 31 | 126,501 | Yes |
| Candidate | 11 | 29 | 59,325 | No |

An isolated `action.validate` repository sweep exercised 1,149 cases. For every shipped action, pass an empty object (424). Then supply wrongly typed containers for required fields (333) and for all declared fields except authentication and secret fields (392). These are distinct checks and can overlap. Before correction, 18 cases across 12 actions raised exceptions. After correction, one empty input validated and the other 1,148 cases returned structured issues, preserving the complete invalid result through compact shaping. The largest simulated MCP response was 50,649 bytes. No provider was contacted. Connector diagnostics for malformed types can now be replaced by a precise schema `type_mismatch` with its field path.

Across 343 isolated catalog and role reads covering all 39 templates, combined and standalone workflow skill packets agreed. The raw engineering agent bundle exceeded the stdio ceiling. The bridge points to the compact resolution, then agents can request individual full presets as needed. A full diagnostic request may still exceed transport limits.

- Checked the complete registry against the MCP tool list and grouped discovery. [Discovery contract tests](../../tests/unit/test_agent_discovery_contract.py) enforce one route per name, repair guidance on denials, policy and example validity, and a size budget relative to full diagnostics.
- Exercised the bridge and operations against isolated stores and mocked providers, including [receipt pagination](../../tests/integration/test_mcp/test_mcp_action_item_pages.py), [action schema recovery](../../tests/unit/test_action_discovery_responses.py), [communication history](../../tests/integration/test_mcp/test_communication_context_history.py) and [preset discovery](../../tests/integration/test_mcp/test_mcp_preset_discovery.py).
- Used the same locked environment for both revisions after refreshing the checkout's virtual environment offline. Ruff checks and formatting, mypy, the UI type check and `git diff --check` passed.

## Remaining decisions and limits

- The inventory covers the shipped registry and static manifests. Dynamic customer catalogs, installed overrides, authenticated external effects and every host UI were outside the offline checks. Sparse history filters may still scan older records. Large unpaged raw responses can still exceed the bridge ceiling.
- Consumers of compact `action.list` responses over 50 rows need to resolve the response-local `exposure_ref` and use `action.describe` for full metadata. The shipped UI requests raw list data. Oversized dynamic catalogs may still need a provider or plugin filter.
- Changes are in the source checkout. Adoption requires the normal StackOS update and host reconnection. No installed skill override, release, daemon replacement or project migration was performed.
