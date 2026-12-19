# Changelog

## Unreleased

- Add project-local Markdown notes with searchable tags, aliases, links,
  backlinks, trash and revision checks across the console, MCP, CLI and HTTP.
- Add a shared documentation pattern for choosing between a repository
  guide and project Notes. Improve navigation and checks for repository docs.

## 2.1.47 - 2026-11-23

- Track managed project setup and updates as ordinary workflows with preparation
  and readiness tickets, shared delivery controls, retained evidence and direct
  navigation from Setup to Work. Clarify exact role identifiers in setup reports.
- Replace Gemini CLI integration with Antigravity, including native execution,
  MCP registration, StackOS skills, available plan and quota information.
- Configure delivery and review harnesses and models from project Agents settings.
  Preserve supported Codex model choices and report native execution capabilities
  separately from MCP connection status.
- Improve native worker continuation, account-switch recovery and usage reporting
  across harnesses while preserving conversations, accepted work and repair limits.
  Retain Codex model attribution through supported large rollout records.
- Load Overview and Project Home more efficiently by reducing repeated database
  and filesystem work, avoiding blocking reads and prioritizing task and chart data.
- Simplify the Finance console, reuse Board-style filters, improve reporting
  readiness and provide guarded recovery for retained Finance records. Move
  Finance activation into its own page instead of adding controls to plugin cards.
- Keep unavailable optional harnesses from blocking installation or account
  loading, retain actionable account errors, and improve workspace/setup recovery.
- Reserve daemon listeners before recovery starts so a competing process cannot
  interrupt active work. Preserve managed continuation through install and repair.
- Use pinned, cached TDLib build inputs and the ElevenLabs provider logo.

## 2.1.46 - 2026-11-19

- Add saved native accounts for Codex, Claude Code and Grok, with email-based
  selection on Overview cards while preserving each harness's normal settings
  and conversation history.
- Resume StackOS Codex delivery and review workers in the same conversation
  after an account switch, preserving their phase, repair allowance and usage
  history. Show switching progress immediately and explain when personal Codex
  processes need a manual restart.
- Show available subscription plans, used-quota bars and reset times alongside
  harness connection status. Keep quota responses tied to the selected account
  and confirm account changes before refreshing quotas.
- Expose ElevenLabs connections and twelve existing connector actions for
  speech with timing, audio alignment, models, voices, settings, voice design,
  shared voices, pronunciation dictionaries and subscription usage. Save
  generated audio as project artifacts without automatically retrying charged
  requests.
- Discover the CFOBooth organization from a verified API key and bind its
  actions to that organization, with consistent catalog replay and identity
  validation.
- Improve delivery recovery and stop diagnostics while preserving accepted
  work, retained conversations and reporting receipts. Redact sensitive local
  paths from exceptional outcomes and correct model attribution for large
  native outputs.
- Strengthen engineering proof handoffs, route changed areas to maintained
  checks, and include a reusable pattern for improving delivery from run
  evidence.

## 2.1.41 - 2026-10-28

- Present Work in seven fixed, read-only status columns with inline Board and
  Graph navigation, remembered map selection, and explicit ticket inspection.
- Keep task and ticket details in one stable, reusable dialog with bounded
  ticket lists and preserved drafts, scroll position and keyboard focus.
- Let humans edit task descriptions and add input from the detail dialog,
  with conflict checks, safe retries, draft protection and visible save feedback.
- Improve Board readability with wider columns, status icons, owner initials,
  source labels, creation times and counts of successfully completed tickets.

## 2.1.40 - 2026-10-28

- Separate app-wide setup, accounts and backups from project navigation in the
  sidebar.
- Set up backups through native folder and recovery-key dialogs, save a
  protected convenience copy of the key, and create the first backup. Preserve
  existing backup destinations, recipients and settings.
- Export the latest encrypted backup and its recovery key from the Backups
  page. Recover into a separate, inert folder without replacing the running
  installation. Keep both files somewhere accessible if this device is lost.
- Simplify the Backups page with a compact status area, separate file exports
  and a Manage menu for settings and history. Keep controls and keyboard focus
  stable through loading, refresh, success and failure states.

Before upgrading or rolling back, create an encrypted backup that includes the
database, matching seed and auth token, and managed project files. Keep the
private recovery key separately. Existing runs retain their frozen workflow
snapshots. Replacing the app does not roll back data; verify recovery into a
fresh, inert folder before adopting recovered state. See
[upgrade and rollback](docs/upgrade.md#rollback).

## 2.1.39 - 2026-10-26

- Add a project-scoped Finance console for source-backed overviews, record
  editing, correction history, invoice and receipt originals, and reviewed
  reports with comparison graphs and category proposals. Store managed Finance
  files with project data and include them in encrypted backup and recovery.
- Add the Finance management-review workflow and align changed Finance
  workflow, preset, and local adaptation versions with their shipped guidance.
- Persist sanitized, private bridge diagnostics with lifecycle correlation,
  bounded startup requests, JSON-RPC validation, and connection-only retries
  for eligible initialize and ping requests. Add resumable internal diagnostics
  and attempt-specific doctor evidence for incident handoffs.
- Recheck current job controls, cancellation, deadline, and lease authority
  immediately before durable connector entry, preserving prepared credentials
  during that refresh. Keep audit heartbeat reporting separate from maintenance
  activity; the final authority check and provider call remain non-atomic.
- Validate approval evidence before mutating approval state, including bounded
  token accounting. Define a pure advisory receipt contract without
  granting execution authority.
- Preserve the selected installation's state directory and encryption seed
  context during credential migrations. Permit verified packaged TDLib reuse
  for local desktop builds while retaining pinned public-release inputs.
- Retain `stackos-connectors==0.2.8` and correct its setup documentation.

Before upgrading or rolling back, create an encrypted backup that includes the
database, matching seed and auth token, and managed project files, and keep the
private recovery key separately. Existing runs retain their frozen workflow
snapshots. Replacing the app alone does not undo database or project-file
changes; validate recovery into a fresh, inert directory before adopting a
matching recovered state. See [upgrade and rollback](docs/upgrade.md#rollback).

## 2.1.38 - 2026-10-15

- Persist canonical work-item ownership epochs with explicit reassignment,
  revision checks, scoped grants, continuity preservation, and audit history.
- Enforce canonical attempt and failure budgets when clearing stopped work,
  and reject cached attempt receipts when the child's lifecycle or binding
  has changed.
- Move backup controls into Setup and add an always-visible Local setup page
  so installation-wide settings remain reachable when no projects exist.
- Retain the latest published `stackos-connectors==0.2.8` package in the desktop
  runtime.

## 2.1.37 - 2026-10-15

- Encrypt all new backups with an independent recovery key, including the
  database, matching credential seed, daemon token and explicitly enrolled
  external finance folders with invoice originals and review evidence.
- Add opt-in automatic backups, retention, coverage and failure status through
  local CLI setup and installation-wide controls under Setup. Fresh and upgraded
  installs remain disabled until configured and enabled.
- Replace the restore placeholder with authenticated, verified recovery into
  a fresh inert directory. Existing plaintext ZIP archives remain plaintext.
- Reject canonically equivalent macOS paths at backup and recovery boundaries,
  and allow automatic backups to be disabled when their setup needs repair.
- Include the published `stackos-connectors==0.2.8` package in the desktop runtime.

## 2.1.36 - 2026-10-09

- Let global chats start without creating a project or folder binding. Agents
  select an existing project explicitly on each project-scoped call, while
  sessions opened in a chosen workspace retain their existing project scope.
- Keep startup discovery read-only until the agent declares its session intent,
  and reject missing or mismatched project scope before resolving run grants.
- Prevent reuse of project IDs deleted after migration. Reconfirm saved
  project IDs from before migration before relying on them.
- Update agent guidance for global startup, named project setup, and explicit
  project selection in recurring tasks.

## 2.1.35 - 2026-10-06

- Consolidated the current branding guidance, SEO workflows, website content,
  article layouts, and downloadable examples into the release source.
- Restored Search Console sitemap submission and HTTP batch actions alongside
  the separate Google Indexing actions, preserving the selected Account access
  mode and canonical connector authentication contracts.
- Updated the packaged connector dependency to 0.2.4, retaining the Search Console
  write-scope repair and restoring Google Indexing's service-account token contract.
- Added QuickBooks Online company and invoice reads, generic Account setup and
  testing, and company-bound OAuth callbacks. Fresh authorization now records
  only returned permission evidence and clears stale grants when scopes are unknown.

## 2.1.34 - 2026-10-06

- Restore the Google Search Console read-only and sitemap-write access choices
  in the canonical connector package. Preserve the selected scope when renewing
  service-account tokens and keep read actions available with write access.
- Clear cached authorization when the selected access scope changes, so the
  next authorization uses the updated setting.
- Pin `stackos-connectors==0.2.1` and publish a signed, notarized macOS build.

## 2.1.33 - 2026-10-05

- Delegate explicit provider OAuth/JWT grants, credential probes, Telegram auth
  translation and Slack v0/HubSpot v3 signature mechanics to
  `stackos-connectors==0.2.0`. StackOS retains Account custody, callback state,
  refresh decisions and concurrency, permissions, ingress policy and audit.
- Keep existing API-key execution and explicit OAuth/manual-token methods under
  the same Account attachment, permission and audit boundaries. Authentication
  uses declared method keys without legacy-method inference or migration.

## 2.1.32 - 2026-10-05

- Consume the published `stackos-connectors==0.1.1` package from PyPI, including
  connector resources in desktop builds without a sibling source checkout.
- Fix FTP actions using textual passive-mode values saved by the account
  selector, preserving explicit enabled and disabled choices.

## 2.1.31 - 2026-09-29

- Restored the previously tested Google Search Console sitemap submission
  actions, including single and batch submission, in the desktop runtime.
- Included Search Console HTTP batch reads and the separate Google Indexing
  API connector with single and batch operations.
- Consolidated the connector implementations, authentication contracts, action
  manifests, tests, and documentation into the release source.

## 2.1.30 - 2026-09-28

- Added reusable writing guidance to the branding plugin, with primary research
  sources and clear limits on what that research supports.
- Updated branding workflows and reviewer guidance to preserve source context,
  distinguish operator endorsement from review comments, and assess the whole
  piece before sentence-level edits. Project voice remains project-owned.
- Added packaged-reference checks so installed workflows can resolve the writing
  guidance without a source checkout.

## 2.1.29 - 2026-09-23

- Added scoped Stripe customer and invoice corrections, customer tax IDs and
  invoice custom fields, with independent current-state verification.
- Added workflow contract drift diagnostics and MCP recording of existing
  owner approvals. Finance workflows validate external presentation and manual
  delivery evidence while preserving run history and existing invoice identities.
- Added finalized invoice PDF downloads with redirect support, private staging,
  hash verification and explicit cleanup after external evidence custody.
- Replaced Telegram Bot API transport with TDLib bot and user sessions, shared
  application credentials and explicit account connection controls. The cutover
  preserves history and requires explicit setup for replacement bindings.
- Added durable action jobs, delivery pacing and receipt-based recovery, plus
  communication surfaces bound to their exact profiles and accounts.

## 2.1.28 - 2026-09-21

- Replaced browser command wrappers with native gstack sessions and a packaged
  `stackos.browser` session selector; aligned browser guidance and install wiring.
- Expanded company-root and standalone finance setup guidance with explicit
  document ownership, source evidence, account identity, and receipt custody.
  Optional host-side helpers validate and update the external JSON master and
  generate derived views; financial records remain outside StackOS.
- Refreshed the website's public workflow, agent, and integration catalogs.

- Moved AIGNC chat, image, and audio requests onto the existing background
  action ID/polling flow used by FTP and S3. Generation read timeout defaults to
  ten minutes and is configurable from one to thirty minutes. Run-plan success
  or skip recording now waits for linked background actions to become terminal.
- Fixed AIGNC image generation for the verified `message.images` JPEG data URI
  response with null text content. Images use the existing generated artifact
  path; malformed, multiple, or remote image outputs are rejected.
- Updated the AIGNC service endpoint to `https://cli-api.f2nd.com/v1` per the
  operator's 2026-09-13 instruction, preserving provider identity and existing
  account bindings.
- Added AIGNC Utilities actions for model discovery, explicit text with optional
  Google grounding, JPEG generation, and managed-audio analysis. The connector
  uses daemon-held credentials and existing grants, response files, and generic
  artifacts, with no model routing or pricing integration. Verification uses
  the supplier-provided contract and mocked provider responses.

## 2.1.27 - 2026-09-07

- Added Stripe product/price discovery and invoice lines using an existing price
  and quantity, while preserving manual amount lines.
- Added optional invoice issue dates through Stripe's `effective_at`, with
  pricing and date readback for verification.
- Aligned finance workflows and agent guidance for dated invoices, existing
  payment attachment, and explicit no-send handoffs. Documented the additional
  Products Read and Prices Read restricted-key permissions.

## 2.1.26 - 2026-09-07

- Replaced the Stripe initials with the supplied logo in the app and website.
- Fixed custom workflow save/fork returning permission errors through approved
  agent setup and CLI calls. Validated templates can be saved in the bound
  project without starting a run or changing execution permissions.
- Invalid workflow drafts and fork names now return validation details, and
  unresolved required actions no longer report execution-ready.

## 2.1.25 - 2026-09-07

- Added compact, clickable ticket-status snapshots to the global Overview and
  project Home, using the same design and existing status filters.
- Restored the full local-service section and AI app connectivity cards on the
  Overview, including real connection status in the browser.

## 2.1.24 - 2026-09-07

- Fixed SMTP preflight validation of protected recipient references while
  preserving resolved email-address checks before delivery.

- Finance follow-ups now use the same billing agent for operator-directed Stripe
  resends or SMTP email, with optional IMAP reply evidence. Finance role guidance
  reuses documented inputs and clarifies only material gaps or conflicts.

- Fixed IMAP search continuation and explicit MIME/field completeness reporting,
  Slack history's opt-in full selected content and provider-limit indicators,
  and Google Ads report cursor round-tripping through sanitized action outputs.
  Google Ads paging input is now `page_cursor`, matching GA4 and Tag Manager.

- Added explicitly requested Stripe business-detail reads for invoice/PDF and
  receipt links, invoice numbers, customer identity and invoice-item descriptions,
  preserving compact defaults, account-bound references and credential redaction.

## 2.1.23 - 2026-09-06

- Added minimal agency and client-project setup workflows using existing
  project-scoped resources and the shared main-agent orchestrator.
- Kept finance independently usable from a standalone business folder or agency
  root, with optional source-backed project attribution on invoices and prepared
  bookkeeping records, one external financial master, and aligned agent guidance.

## 2.1.22 - 2026-09-06

- Added the finance workflow package for receipt intake, bookkeeping close,
  payment requests and follow-ups, cashflow management, and tax estimates.
  Finance records remain in the selected external backend rather than in
  StackOS.
- Added restricted-key Stripe invoice and received-payment workflows plus IMAP
  evidence handoff, with explicit approval, recovery, and audit boundaries.
- Added the local JSON finance-workspace template and finance-specific agent
  presets, orchestration guidance, connector contracts, and verification
  coverage for the new operational path.

## 2.1.21 - 2026-08-15

- Migrated the MCP adapter to Python SDK 2 and protocol revision `2026-07-28`,
  while retaining legacy initialize-handshake support through `2025-11-25`.
- Replaced removed low-level handler decorators and ambient request context with
  SDK 2 constructor handlers and explicit per-request context propagation.
- Updated the public MCP authorization reference to the current `2026-07-28`
  specification.
- Corrected daemon startup telemetry to report the canonical `M10` milestone
  instead of a stale duplicated milestone value.

## 2.1.20 - 2026-07-29

- Kept the current operating page selected when switching projects, preserving
  only portable filters while clearing old-project detail selections.
- Centralized project route scope, scoped loading, and stale-response guards so
  the selected project renders only its own data, including before pending
  requests resolve.

## 2.1.19 - 2026-07-28

- Fixed macOS desktop packaging to install the frozen production dependency
  set from `uv.lock` instead of independently resolving the wheel's transitive
  dependencies, and bounded wheel installs to the supported MCP 1.x SDK.
- Added fail-closed payload and final-app CLI execution checks that use an
  isolated working directory and hostile ambient Python environment, preventing
  incompatible dependencies or checkout shadowing from escaping release.

## 2.1.18 - 2026-07-28

- Clarified the product contract and agent operating model, then synchronized
  branding workflows, presets, project-local agents, and orchestrator guidance
  around sequential, evidence-led content delivery and independent review.
- Improved agent-facing integration readiness so normal discovery favors
  executable actions and attached Accounts that need repair surface targeted,
  non-secret repair guidance in both MCP responses and the generic UI.
- Reworked the public Library and static-site release path around shared route
  and SEO ownership, generated public agent contracts, stricter static-output
  validation, and five new evidence-reviewed articles.

## 2.1.17 - 2026-07-26

- Added an optional validated Amazon S3 path that scopes Account testing and
  every connector action to one logical object-key root while preserving
  bucket-root compatibility for existing Accounts.
- Replaced the bucket-level `HeadBucket` Account test with a one-object
  `ListObjectsV2` probe at the configured path so prefix-scoped read-only
  authorization can be verified without unrelated bucket-level permission.
- Replaced free-text S3 region entry with a provider-owned dropdown of the
  bundled AWS SDK's supported S3 regions across AWS partitions, added
  server-side option validation, and preserved existing non-commercial-region
  Accounts through upgrade.

## 2.1.16 - 2026-07-26

- Added an Amazon S3 connector for one general-purpose bucket with the same
  seven file-management action categories as FTP where object-store semantics
  permit: listing, upload, download, object deletion, directory-marker
  creation, bounded prefix deletion, and exact-object rename.
- Added daemon-held AWS access-key authentication bound to an exact bucket and
  region, with AWS IAM and bucket policy determining access; conditional
  mutations, bounded pagination, multipart upload/copy handling, explicit
  cleanup uncertainty, versioning facts, and non-atomic move receipts remain
  explicit.
- Added manifest-driven MCP, background execution, response-file, grant, audit,
  package, admin UI, public integration catalog, documentation, and regression
  coverage for the S3 provider while preserving the existing FTP behavior.

## 2.1.9 - 2026-07-23

- Added the OAuth-only Linear integration with reviewed GraphQL read/write
  actions, account binding, scope enforcement, shared lifecycle handling, and
  no API-key, admin, webhook, or provider-specific authentication path.
- Added Linear to the public integration catalog and operational Connections
  experience with the reviewed white wordmark on theme-safe inverse surfaces.
- Expanded integration-contract, connector, generated-surface, and release
  verification coverage for the new provider.

## 2.1.8 - 2026-07-22

- Added a provider-neutral OAuth authorization-code lifecycle with encrypted
  credential storage, refresh handling, state validation, connection readiness,
  and the fixed `https://auth.stackos.flowmonkey.io/oauth/callback` relay for
  local StackOS installations.
- Added the HubSpot customer-lifecycle integration across CRM core, sales,
  marketing, bulk import/export, signed webhook ingress, and custom workflow
  actions, with capability-scoped OAuth readiness and typed safe provider
  references.
- Refreshed the public integration catalog and shared app/website provider
  presentation so HubSpot exposes its complete delivered action inventory and
  uses the reviewed HubSpot wordmark in both surfaces.
- Made FTP transfers durable background work and preserved canonical Trackbooth
  catalog schemas through runtime synchronization and validation.
- Expanded the reviewed integration logo family used by the website and
  operational app while keeping one shared provider-presentation source.

## 2.1.6 - 2026-07-18

- Split oversized action, run-plan, tracker, operation, and CLI modules into
  focused owners while preserving their existing public contracts.
- Fixed workflow mirror identity and plan-scoped recovery handling, removed
  action-list read side effects, and centralized shared Slack provider-ID and
  artifact JSON-path behavior.
- Added project-scoped encrypted payload secret references that remain symbolic
  in audit data and materialize only immediately before connector dispatch.
- Aligned local setup, repair, Doctor, host-MCP registration, and supporting
  documentation with the shared lifecycle owners.

## 2.1.5 - 2026-07-16

- Moved the public macOS download and updater feed to
  `https://stackos.flowmonkey.io/StackOS/`; future packaged releases use that
  endpoint.
- Added bidirectional FTP/explicit-FTPS directory listing, recursive multi-path
  upload/download, file deletion, directory creation/deletion, and remote
  rename/move, plus Cloudflare DNS-only zone and record actions.
- Added the agency-style `seo.website-analysis` workflow with public-site
  fallback, optional connected Search Console/Analytics/research evidence, and
  evidence-classified reporting.
- Added credential editing through the existing provider schema, Connections
  form, and encrypted storage path; omitted secrets are preserved and failed
  credential tests remain diagnostic instead of disabling agent actions.
- Made UI mutation authorization follow the provider-auth REST namespace and
  operation-owned browser-safety contracts, with a real credential-edit E2E
  covering the derived browser token boundary.
- Added one canonical, user-first getting-started guide: a designed and
  SEO-ready website page with body diagrams, a public Markdown representation,
  persistent desktop home/project links plus a Help-menu fallback, and the
  global `guide.gettingStarted` operation for agents that must read the same
  source and link people back to it.
- Made desktop navigation and AI-tool status literal and consistent: StackOS
  home now shows navigation for the selected project, host checks use the fast
  `mcp-host-status` path, Codex discovery covers `Codex.app` and common Node
  managers, Claude Desktop repair no longer asks for a restart when its config
  was already current, Gemini CLI registration uses user scope and verifies its
  settings when `mcp list` is silent, and the UI distinguishes connected,
  restart/repair needed, and not detected without calling optional tools "not
  installed."
- Added the `marketing` plugin: `marketing.campaign-production` workflow
  template (brief intake, campaign workspace with `campaign.md`, planned media
  manifest, operator plan approval, media production, landing page variants,
  visual signoff, local gallery, closeout), `brand-profile` /
  `campaign-brief` / `campaign-evidence` resources, five campaign agent
  presets, and the campaign production orchestrator skill preset.
- Added `utils.image.edit`: GPT Image edits with input reference images from
  generated assets for product-faithful marketing shots, including
  `input_fidelity` handling for supported GPT Image 1.x models. OpenAI image
  actions now expose capability metadata, enforce documented prompt/input-image
  limits, keep gpt-image-2 custom sizes deferred until budget modeling lands,
  and register persisted outputs as generic image artifacts during
  repository-backed execution.
- Added the provider-neutral `video-generation` provider with credential
  wiring and the deferred `utils.video.generate` action contract
  (`deferred-video-backend-selection`); execution becomes available once a
  supported vendor backend connector lands.
- Added xAI Imagine actions `utils.xai.image.generate`, `utils.xai.image.edit`,
  and `utils.xai.video.generate` with latest Grok models, provider-specific
  capability metadata, generated-assets persistence, generic media artifact
  registration, run-plan grant coverage, official-doc-based pre-call budget
  estimates, and actual-cost reconciliation from xAI usage ticks when present.
- Added provider-specific video actions `utils.google.video.generate`,
  `utils.byteplus.video.generate`, `utils.alibaba.video.generate`, and
  `utils.kling.video.generate` with async submit/poll/download/persist
  wrappers, daemon-held credential handling, provider capability metadata,
  generated-assets video artifact registration, mocked wrapper/action execution
  tests, and official documentation references. Provider-neutral
  `utils.video.generate` remains deferred as a planning placeholder.
- Added Reve image actions `utils.reve.image.generate`,
  `utils.reve.image.edit`, and `utils.reve.image.remix` with provider-specific
  capability metadata, generated-assets persistence, generic image artifact
  registration, run-plan grant coverage, official credit-based budget
  estimates, official 32M-pixel remix input preflight, and `credits_used` cost
  reconciliation. Reve `auth.test` is intentionally non-billable format-only
  because the provider does not document a free live credential probe.
- Added Google Gemini Image actions `utils.google.image.generate` and
  `utils.google.image.edit` for Gemini Nano Banana image models, with
  generated-assets persistence, generic image artifact registration, run-plan
  grant coverage, official-doc capability metadata, model-specific aspect
  ratios/image sizes/input counts, inline 20 MB request preflight, and official
  output image budget estimates. Google Gemini image `auth.test` is non-billable
  format-only because the provider does not document a free live image probe.
- Added Ideogram actions `utils.ideogram.image.generate` and
  `utils.ideogram.image.remix` for Ideogram 4.0, with multipart API execution,
  immediate temporary URL download, generated-assets persistence, generic image
  artifact registration, run-plan grant coverage, exact 23-resolution metadata,
  `FLASH` exclusion, signed JPEG/PNG/WEBP remix upload validation at the
  official 10 MB cap, and official per-output rendering-speed budget estimates
  reconciled against returned image count. Ideogram `auth.test` is non-billable
  format-only because the provider does not document a free live image probe.
- Added BytePlus Seedream actions `utils.byteplus.image.generate` and
  `utils.byteplus.image.edit` through the reusable `byteplus-ark` ModelArk
  wrapper, with generated-assets persistence, generic image artifact
  registration, run-plan grant coverage, official model/region/size/reference
  validation, priced Seedream 5 Lite / 4.5 / 4.0 budget estimates, and
  successful-output cost reconciliation. BytePlus `auth.test` is non-billable
  format-only because ModelArk does not document a free media credential probe.
- Documented the media-generation runbook and updated the contract ledgers for
  executable Google Veo, BytePlus Seedance, Alibaba Wan, and Kling video
  actions. Live credential smoke and pricing-budget modeling remain follow-up
  verification items, not connector blockers.

## 1.0.0 - 2026-05-26

- Pivoted the product architecture to StackOS: project-scoped plugins,
  workflow templates, run plans, generic resources/artifacts, no-secret auth
  references, context, learnings, experiments, decisions, and action execution.
- Reframed SEO as a first-party plugin domain rather than the core product
  shape.
- Simplified the UI direction around generic StackOS renderers.
- Updated documentation to describe the current clean-cut architecture.
