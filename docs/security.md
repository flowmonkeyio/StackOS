# StackOS Security Notes

This document records security trade-offs and threat-model decisions that
deviate from the simplest "lock everything down" posture. Each section
explains *what* is loosened, *why*, and *what* still defends the surface.

## Selected online server authentication

An explicit `process_role=server` uses Supabase Auth through StackOS alone.
The standalone daemon posture below does not authorize an online request:
neither the disk daemon bearer nor `/api/v1/auth/ui-token` grants server access.
Fresh environments prepared by `scripts/prepare-local-supabase.py` require
email confirmation and private confirmation/recovery templates pointing to
StackOS. Settings validates those templates and their selected origin. No
registration path assigns ownership to existing projects or Accounts.

Projects created by a verified user persist that user's ID and the selected
environment ID on the existing project record. Project discovery filters in
SQL, including counts and portfolio cursors. Reads of admitted child IDs resolve
their persisted project before accessing state; a supplied project ID cannot
override a child's owner. Foreign, missing and ownerless legacy projects return
the same not-found result. Existing run/project grants still apply after the
owner check, including before idempotent replay.

Server REST admission is closed in `api/project_access.py`; audited state
operations use `repositories/project_access.py`. Global streams, Accounts,
files, native runtime and other unadapted routes/operations remain denied until
their owning delivery adapts them. Login supplies no local-admin authority.
Project timeline streams recheck session expiry/logout, provider identity and
persisted ownership on each poll, and stop if access is lost. Standalone local
administration retains its existing behavior; signup never adopts its data.

The REST contract under `/api/v1/auth` is:

| Route | Behavior |
| --- | --- |
| `POST /register` | Email/password registration; returns `verification_pending`. |
| `POST /resend`, `POST /recover` | Request another confirmation or recovery email. Provider throttling returns `retry_later`; unavailable Auth returns retryable 503. |
| `GET /callback` | Redirect to the shared `/sign-in` UI with a pending purpose-specific callback; never consume the code. |
| `POST /callback`, `POST /verify` | Exchange the one-time `token_hash` and `type=signup/recovery` server-side. Form callbacks redirect to the shared UI on success or ordinary failure; API errors expose the same safe callback outcome and next action. |
| `POST /login` | Password sign-in, followed by provider verification of the confirmed user. |
| `GET /session` | Safe user/environment identity, state and CSRF token; renew rejected provider access for an existing valid server session under a row lock. |
| `POST /refresh` | Rotate server-held Supabase credentials under a row lock; contention returns retryable `session_busy` (409). |
| `POST /logout` | Revoke the local session immediately; report whether provider revocation succeeded. |
| `POST /password` | Recovery-session password reset; invalidate all StackOS sessions for that user/environment and require sign-in. |

Browser credentials are random opaque HttpOnly, SameSite=Strict, host-only
cookies. Their names include a digest of environment and exact origin because
cookies ignore ports. The persisted session also binds user, environment and
origin; renaming a cookie cannot replay it into another environment. Supabase
access/refresh tokens remain encrypted in `user_sessions` with the server seed
and authenticated session/environment/origin identity. They never appear in
browser JSON or URLs. Normal sessions expire after seven days; recovery sessions
expire after fifteen minutes and permit only session inspection, reset and logout.
Provider `/user` verification protects authenticated requests. A fresh document
bootstraps through `GET /session`, which can renew server-held provider credentials
before returning identity and CSRF. Renewal rechecks the stored session under the
same lock as explicit refresh and verifies the returned user matches its owner;
it preserves the cookie, CSRF, recovery restrictions and absolute session expiry.
Other private requests still require explicit refresh after access-token expiry.
Expired/invalid server sessions and revoked refresh credentials require sign-in;
provider outages remain retryable failures. Supabase documents the
[access/refresh token lifecycle](https://supabase.com/docs/guides/auth/sessions).

Every unsafe online HTTP request requires the exact selected `Origin`, including
sign-in, registration and verification. Session POSTs also require `X-CSRF-Token`
from the same-origin session response. Bootstrap GET uses the existing private
GET origin and SameSite cookie checks; its credential maintenance changes no
application data, principal or CSRF token. Online auth responses disable caching; email
callbacks suppress query-bearing referrers and framing. HTTPS uses Secure cookies; the approved
isolated loopback HTTP topology cannot use that flag. Explicit confirmation
avoids consuming links on email-scanner GETs. See Supabase's
[email template contract](https://supabase.com/docs/guides/local-development/customizing-email-templates)
and [local sign-out scope](https://supabase.com/docs/guides/auth/signout).

### Email callback contract

Email links carry the standard Supabase `token_hash` and `type` to StackOS.
`GET /api/v1/auth/callback` redirects only to
`/sign-in?auth=callback&purpose=signup|recovery&outcome=pending&token_hash=...`.
Missing or unsupported purposes become `purpose=unknown&outcome=invalid`; other
malformed links retain their known purpose. No GET verifies a link or creates a
session, even if a scanner follows the redirect. The shared client must retain
the one-time hash only in memory, remove it from URL/history before subsequent
work, and wait for an explicit user action before posting to StackOS.

The client sends `POST /verify` with `{token_hash, type}`. Success preserves the
existing session/CSRF response and adds `callback`; failure preserves the safe
HTTP error and adds `detail.callback`. That object has `purpose`, `outcome`,
`next_action` and `retryable`. The form-compatible `POST /callback` accepts the
same fields and redirects to `/sign-in?auth=callback&purpose=...&outcome=...`.
Its pending/retry destinations retain the hash for an explicit retry; success,
invalid and expired/used destinations contain no hash or provider error text.
Caller-selected return URLs are ignored. Browser redirects are presentation
facts; the session endpoint remains the authority for authenticated access.

| Outcome | Signup next action | Recovery next action |
| --- | --- | --- |
| `pending` | `confirm_email` | `continue_reset` |
| `success` | `continue` | `set_password` |
| `sign_in_required` | `sign_in` | Not used |
| `expired_or_used` | `resend_verification` | `request_recovery` |
| `invalid` | `resend_verification` | `request_recovery` |
| `retry` | `retry_verification` | `retry_verification` |

Unknown-purpose invalid links use `sign_in`. Only `retry` sets `retryable=true`.
Rate limits known to precede verification retain the same-link retry action.
Once a recovery exchange succeeds, a later session failure requires a new
recovery email: the link was consumed. When signup confirmation succeeded,
the email is already verified, so a later session failure instead returns
`sign_in_required`; sign-in can establish the normal session without another
confirmation email. Provider unavailability can also leave consumption
uncertain, so it conservatively uses the same renewal action. HTTP statuses
(including 409/429/503) remain explicit; both the API's `retryable` flag and the
form redirect preserve this exchange-phase classification. Supabase's
`otp_expired` can represent an expired, consumed or
unusable code; StackOS returns the combined `expired_or_used` renewal state
without claiming to distinguish causes or creating another token ledger.
Malformed links and other provider verification rejections use `invalid`.
Origin/CSRF denials retain their 403 boundary and do not consume a link.

Fresh environment recovery emails say “Reset your StackOS password” in their
subject and action; signup emails retain confirmation wording. Older disposable
configurations need their recovery template refreshed before Settings accepts
them. No live template or installed configuration is updated implicitly.
The provider's [password reset sequence](https://supabase.com/docs/guides/auth/passwords)
and [scanner-safe email link guidance](https://supabase.com/docs/guides/auth/auth-email-templates#email-prefetching)
inform this contract. Shared UI rendering, URL cleanup, accessible controls and
mail-to-desktop return remain with `online-796-clients` and final verification;
opening the desktop app alone does not establish its authenticated session.

A provider-verified `UserPrincipal` is carried on request state and into operation
context through the server-owned session; caller arguments cannot assert that
identity. Unadapted consumers return `owner_boundary_required`. Native runtime
admission and installed-product proof are separate work. The selected desktop
renders a bounded local sign-in/project catalogue, without local maintenance or
backup IPC. The local adapter admits only auth bootstrap/session/login/refresh/
logout, `GET /api/v1/projects`, three finite `tracker.get` shapes,
`tracker.updateTaskContent`, the seven finite Automations POSTs
(`schedule.list/set/toggle/remove/runs`, `workflowTemplate.list`,
`localRuntime.list`), the nine bounded interactive Work POSTs
(`tracker.updateTaskPriority`, `tracker.reorderTask`, `tracker.placeTask`,
`tracker.createTask`, `tracker.taskActivity`, `tracker.taskResults`,
`tracker.startDelivery`, `runPlan.abort` with no caller `actor`, and
`localRuntime.reconcile`), and canonical
`GET /api/v1/projects/{project_id}/files/artifact/{artifact_id}` artifact
downloads (50 MiB stream cap, safe MIME/disposition sanitization downgrading
active HTML/SVG/JS/XML to `application/octet-stream`, `nosniff`, `no-store`);
see [server placement](server-placement.md#desktopserver-module-contract-hcv1)
for the canonical capability and HCv1 transport contract. All other operation
routes and writes remain unavailable through this adapter. The `tracker.get`
task-index read uses `projection=ui`, a positive safe project ID, no graph, and
at most 200 unique nonempty task metric keys with empty `ticket_keys`; the UI
focused read uses `projection=ui`, one nonempty scalar `task_key`,
`task_index_only=false`, no graph, and empty task/ticket metric demand; and the
focused full read uses `projection=full`, one nonempty scalar `task_key`,
`task_index_only=false`, and `include_graph=false`. Unknown arguments, duplicate
JSON keys, unsupported fields (`source_ref`, server-selected folders, caller MCP
configuration, caller `actor` on abort), and oversized bodies are refused before
credentials are attached. The adapter checks the exact selected local Host, port
and Origin, refuses caller credentials and forwarding headers, and constructs
fixed upstream requests without redirects and without automatic mutation retries
(uncertain `tracker.createTask` timeouts/5xx refresh the board instead of
replaying with a new key, and uncertain invocations require explicit verified
owner confirmation via `localRuntime.reconcile`). Projects, Work, Automations,
artifact downloads, and session refresh/logout all require a single current
native `X-CSRF-Token` before upstream credential attachment. Native session
identity is rechecked after upstream work; delayed replaced-session results are
refused. The renderer fences pending reads and mutations on logout, expiry,
project/task changes, and account changes (including resetting shared
`useRunAbort` state), never automatically selects a project or connected
computer, and never mounts the full standalone shell in catalogue mode.
Explicit project selection opens interactive `catalogueMode` Work (bounded board
edits, manual task creation, H2 content editing, focused full task/ticket
receipt/history/results inspection with CSRF-authenticated Blob previews in
`ArtifactRenderer`, workflow abort, explicit computer selection for connected
delivery, and uncertain-outcome reconciliation), while retaining
`readOnlyBoard` as an explicit non-mutating compatibility mode (Goal,
Description, and static ticket statuses without editing or ticket drilldown).
Refresh refetches the selected task; permission/missing-target refusal
(401/403/404) clears private content, while transient transport failure labels
retained content stale. Both the tracker and all returned task/ticket
memberships must match the current project/task before display. Standalone-only
plumbing—Graph mode (`include_graph=true`), SSE/usage streams, shared
usage-cache merges, `DeliveryCapacityControl`, `useTrackerExecutionContexts` /
Task context (`executionContext.*`), `/api/v1/resources` schema lookups, and
`localStorage`/`sessionStorage` board-filter persistence (filters stay
ephemeral)—remains excluded in catalogue mode, and server-only Create Task and
Connected Delivery/Reconcile controls stay strictly gated out of standalone
mode. Upstream failure never activates a local console token or application-data
fallback, and source-level enforcement remains separate from installed-app
activation and live hosted verification.

Native CLI/MCP clients sign in through the same StackOS endpoints. Their opaque
StackOS session cookie and CSRF value stay in a private local `0600` file, bound
to the selected origin, environment and verified user. No Supabase token is
exported. Stdio MCP rechecks this identity plus the revocable computer credential
and local folder before requests; its HTTP request supplies the verified user
to the existing operation dispatcher. Legacy unadapted MCP handlers remain
denied. The local workspace handshake reports the existing computer/project
binding without sending local paths or bootstrapping another project. Missing
targets and expired authorization stop; a runtime-selected bridge never starts
a standalone data daemon. Private downloads retain their registered direct-read
policy and still require server ownership checks and explicit local destinations.
Authorized uploads (`artifact.upload` / `POST /api/v1/projects/{project_id}/files/upload`)
require a verified owner session (`Origin` + `X-CSRF-Token`) or standalone
daemon-admin authority—never UI tokens or computer runtime credentials—and
workflow MCP calls require an active run-plan step grant for `artifact.upload`.
The native MCP bridge strips `source_path` (the server never opens client paths),
opens one `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` regular-file descriptor with
pre/mid/post `fstat` TOCTOU verification, streams one no-redirect multipart POST
without automatic retry, and verifies response project identity and checksums.

### Computer authorization and local folders

`localRuntime.authorize` requires the verified owner of an existing private
project. It issues a random, 30-day revocable computer credential for that exact
user/environment/project/server origin. The server stores only its digest and
safe connection identity. `localRuntime.list`, `status` and `revoke` check that
same persisted ownership; ownership changes invalidate existing credentials.
The desktop Automations catalogue admits only the five schedule operations plus
project-scoped workflow/computer listing through the finite native session
adapter. It exposes safe connection IDs and status, never computer credentials
or local paths. A supplied schedule connection must belong to the current
owner/environment/project even in a disabled draft. Missing-target and owned
unavailable disabled drafts remain supported. Enabling requires authorization;
online availability is checked separately at execution admission.
The credential permits its own status, revocation and finite invocation
poll/report operations. It grants no browser session, local-admin access, project
browsing, arbitrary tool calls or filesystem access. Only the existing server
controller can offer a scoped host invocation; the computer cannot enqueue work
or advance tracker/run lifecycle. Poll/report require the computer bearer even
when a verified browser session belongs to the same user.
Only that verified owner can use `localRuntime.reconcile` to confirm a stopped,
exact task/handoff/invocation after inspecting the native outcome. The computer
credential cannot clear uncertainty or accept its own result. Confirmation
preserves ticket evidence and does not execute or kill native work.
The existing `runPlan.abort` and audit-run abort operation resolve persisted
project ownership before cancelling work. A computer credential cannot invoke
them. The finite exchange can relay only an already recorded abort to the exact
invocation/attempt's local process control; offline or unconfirmed termination
remains needs attention and grants no new admission.

The local connection module stores the endpoint, identity and credential in a
user-owned `0600` file under a private `0700` directory. The signed-in owner must
deliberately select an existing folder. Its canonical path and device/inode stay
on that computer; the server receives no path. Reuse checks the exact signed-in
owner, environment, server and project, the current credential, and the folder's
identity. Changed, missing, expired, revoked and foreign bindings refuse reuse;
they never implicitly rebind or create a project. Disconnect confirms server
revocation before removing the local record. No local application database,
scheduler, repository synchronization or host registration is created here.
The same private file may retain multiple exact project/folder bindings for one
origin/environment/owner. Collection validation rejects duplicate project,
connection, canonical folder or device/inode identity and mixed owners/targets.
Explicit selectors must all match one record before its credential is used.
Private stable advisory locking serializes connect/disconnect read-modify-write;
atomic replacement preserves siblings and legacy reads do not migrate state.
After a publication/fsync error, compensation first rereads the exact collection:
a persisted credential must not be revoked while still configured. Unreadable or
unexpected publication remains explicit uncertainty, without guessed rollback.

Invocation transport binds owner/environment/project/origin/computer plus the
existing host invocation/attempt and exact resume session. Pending work is handed
out once; terminal results are accepted once. A lost response never authorizes
another native launch. Ambiguous work requires attention and blocks admission;
this boundary neither reconstructs restart history nor kills a process. The
outbound consumer validates its finite input and rechecks the locally chosen
folder before passing it to the native runner. Server paths never select local
cwd, commands, files or MCP configuration. See [operation exchange](operations.md#computer-connection-setup).

## Local Daemon Auth Posture

Google service-account JSON keys use the existing encrypted Account backing.
Only the explicit saved `service-account` method on the five reviewed providers
can select signing. The daemon explicitly calls the installed connector package
to validate service-account identity and RSA keys, sign in memory, and exchange
only at `https://oauth2.googleapis.com/token`
without redirects or ambient credentials. Key-provided certificate URLs and
credential-source configuration never select network destinations.

The shared lifecycle owns token expiry, renewal locking, compare-and-swap
updates, scope enforcement and audit. Key/delegated-user changes invalidate
cached identity and scope state. Assertions, keys and token responses are not
agent output; shared redaction covers nested JSON keys, assertions and PEM text.
An accepted signed grant can establish the requested scopes when Google's
response omits `scope`, as allowed by OAuth 2.0 section 5.1; an explicitly
returned scope remains authoritative. This narrow grant rule does not change
manual OAuth refresh behavior. Scope evidence does not grant Google resource
permissions. See the [reviewed provider contract](integration-contracts/google-service-accounts.md).

The daemon binds to `127.0.0.1:5180` only and serves the committed StackOS UI
bundle from the same origin. The Vue/Vite development UI, when used, runs on
`127.0.0.1:5173` and proxies `/api` and `/mcp` to the daemon on `5180`. Every
direct `/api/v1/*` and `/mcp/*` call must carry `Authorization: Bearer <token>`
where the token is the contents of `~/.local/state/stackos/auth.token`
(32 bytes, mode 0600, generated atomically when missing). Installs and upgrades
do not rotate an existing token; operators rotate explicitly with
`stackos rotate-token --yes` or `make rotate-token`.

Three middlewares form the request gauntlet, applied in this order
(outermost first):

1. **`HostHeaderMiddleware`** rejects any non-ingress `Host:` header that is not
   `localhost`, `127.0.0.1`, or `[::1]` with HTTP 421. Provider webhook ingress
   paths accept tunnel/deployed hosts because Slack and HubSpot must call them
   from outside the machine; those paths still verify provider secrets or
   signatures before any write. The only other host exception is an exact GET
   to `/api/v1/auth/oauth/callback` whose host must equal the operator-configured
   OAuth callback origin.
2. **`CORSMiddleware`** is configured `same-origin` only — a cross-origin
   browser fetch can never read responses even if the request went out.
3. **`BearerTokenMiddleware`** enforces the constant-time bearer check,
   minus an explicit whitelist (see below).

## Agent project scope

An established directory or named-workspace binding fixes the bridge session's
project. Explicit cross-project calls, rebinding, and global downgrade are
refused. An explicit `--workspace-root` or `STACKOS_WORKSPACE_ROOT` also protects
workspace intent before binding, including after failed/malformed resolution.
`CLAUDE_PROJECT_DIR` and cwd remain ambient hints; runtime names and generated
paths do not prove intent. Unbound ambient discovery is read-only until the
agent starts the session with known intent.

A first `workspace.startSession(global_session=true)` accepts global work
without creating a project or directory binding. The optional startup project
is validated, but is never a default: every global scoped call requires a
positive existing `project_id`. This includes direct browser calls and
run-aware `toolbox.describe`. Nonboolean global intent is rejected before
dispatch. An explicit project ID in unbound non-global directory startup is
rejected before writes. Missing targets never use a last-used/name fallback.

Project scope is checked before run authority is refreshed. Run, plan, token,
and current step must belong together; failed or mismatched refresh discards
usable cached authority. Ordinary direct read/audit operations retain their
daemon-owned target checks. Selection supplies no filesystem access, provider
credentials, or action grant, and provider JSON is not rewritten as scope data.

Migration `0033_project_id_nonreuse` prevents future project-ID reuse after
deletion. Recurring selections confirmed after migration can safely fail when
their saved ID is missing. Older numeric-only references require explicit
reselection/confirmation because an ID may already have been reused; the
migration cannot reconstruct historical identity or perform automatic cleanup.

## Public auth exceptions

`WHITELIST_PREFIXES` in `stackos/auth.py` lists paths that bypass
the bearer-token check. OAuth callback handling is a separate exact-method and
exact-path exception so no sibling route inherits it. Currently:

| Path | Why it is whitelisted | Residual exposure |
|---|---|---|
| `/api/v1/health` | `doctor` probes liveness before it has resolved the token (when diagnosing token-related failures). | None worth caring about; the response carries only liveness booleans + version. |
| `/api/v1/auth/ui-token` | The Vue SPA cannot read the on-disk daemon token file from the browser, so it fetches a derived console bearer token at app boot via this endpoint. | **See below.** |
| `GET /api/v1/auth/oauth/callback` (exact route) | OAuth providers cannot carry the daemon bearer token when redirecting the browser. The short-lived, one-time state transaction authorizes only this callback. | The request host must equal the configured callback host; state is digested, bound, expiring, and atomically consumed. The response is an immediate sanitized 303 redirect. |
| `/api/v1/ingress/slack/*` | Slack Events API and Interactivity requests cannot carry the daemon bearer token. The route verifies `X-Slack-Signature` against the encrypted Slack signing secret using the raw body and timestamp before writing communication resources or agent requests. | A caller with the Slack signing secret can submit Slack-shaped events for that profile. This path also bypasses loopback-only Host checks so deployed/tunnel hosts work; all non-ingress API paths remain loopback-host guarded. |
| `/api/v1/ingress/hubspot/*` | HubSpot webhook and custom workflow-action requests cannot carry the daemon bearer token. The route verifies the provider-documented v3 timestamped HMAC against the daemon-held app client secret and configured public HTTPS URI before parsing or writing. v2 verification is unsupported. | A caller with the app client secret can submit HubSpot-shaped events for the one configured app/account profile. Exact portal/app checks and event/definition allowlists gate agent-request creation. This path bypasses loopback-only Host checks; the signed URI is derived from the configured ingress endpoint, never the incoming `Host` header. |

## Internal project cleanup

`ProjectCleanupService` is the permanent-cleanup owner behind `project.delete`.
It requires `permanent=true`, the exact project ID and its immutable slug before
mutation; it never resolves the target by display name. All admitted adapters
delegate to this owner. The unconfirmed archive route and raw `hard=true` route
are removed. Bound MCP calls retain injected-project scope; global calls require
an explicit existing ID; the browser-safe generic REST call requires catalog
scope. Deletion revalidates retries without keeping a replay row or deleted
project history. Compact and raw preserve the complete typed receipt; ack rejects.

Cleanup rejects actual native invocations, admitted delivery, running actions,
durable work/leases, active request claims, owned browser processes (including
unhealthy processes) and busy managed-file writers. It does not stop work or
terminate external agents. The existing native launch lock, browser profile
locks, managed-file writer locks and SQLite admission transactions coordinate
with a project-local `cleanup_json` state. Fresh admission rechecks that state;
an old Session object or inactive project flag does not authorize a new writer.
Future project schedules are disabled and reconciled when cleanup is admitted.
The global native launch lock covers only the quiescence check and committed
fence. Custody recovery, schedule reconciliation, file removal and final purge
retain the existing project writer locks without holding the global lock.
A project-specific lock uses the existing flock writer boundary in private
runtime state, outside the managed roots being removed. Final purge reserves
the project row and rechecks the fence and blockers. The lock pathname survives
failed purge rollback and incomplete-state persistence; it is retired only after
successful purge commit, while the original flock is still held. Concurrent
retries reserve and recheck the row before opening the lock, so they cannot
replace its inode during failure handling or reopen it after committed deletion.
No deleted-project lock file remains after success.
Admission writers reserve the project row through their write, so a check made
before fencing cannot authorize a late write. Run-plan creation reserves after
catalog/template setup commits; reopen and recovery reserve at their retained
lifecycle owners before reactivating an existing run.

The project row and source records remain while managed files are removed.
Pending/incomplete projects remain discoverable through the full catalog and
cannot admit new work. Retry uses the same ID, slug and cleanup operation ID,
including after restart; some files may already be gone. Only after file cleanup
succeeds does one database transaction remove durable artifact pins, explicit
session/OAuth/auth-event exceptions and the cascading project records. No
deleted-project history or tombstone is retained. SQLite's project ID high-water
mark remains intact.

Only derived managed roots and individual files with private producer custody
are cleanup candidates. Editable artifact URI/provenance/metadata cannot grant
that custody. Media, Telegram download and HubSpot export owners register the
actual regular file, managed root and filesystem identity through the artifact
owner; public artifact create/update cannot set that internal record. Cleanup
does not traverse artifact-referenced directories or remove replaced files.
Legacy files can recover custody from successful daemon-owned action receipts
for the demonstrated media, Telegram download and HubSpot export producers.
The action-output owner interprets the finite recognized legacy receipts; the
artifact repository validates their normalized file facts. Generic cleanup uses
private custody and requests reconciliation for unresolved producer hints.
Recovery correlates the project, artifact ID, creation before completion and
exact current artifact/producer output URI. File-backed receipts must match their
stored digest and project, call, action and successful non-dry envelope identity;
recovery is committed before those receipt files are removed.
Ambiguous legacy generated references retain their source rows and return
`ownership_required_artifact_ids` in an incomplete cleanup. Editable provenance
alone never establishes ownership. The admin REST/CLI-only
`project.reconcileFileOwnership` operation delegates to the existing artifact
reconciliation method. It requires trusted local-admin context and an exact project
ID/slug, artifact ID/URI and current content SHA-256 ownership decision. It is
limited to the stopped cleanup's reported gaps; retry retains its operation ID.
It is unavailable to MCP and browser-console callers and grants no automatic
agent authority. The authenticated exact registered REST path owns its trusted
context; headers, run tokens and caller fields cannot grant it.
Shared references preserve bytes, including the original private file reference
when public metadata is later edited. During final purge, verified file custody
passes to surviving artifact references in the same database transaction. The
last referencing project's cleanup removes those files; a rollback retains the
original owner and rolls back the handoff. This includes shared action-response
files and other leaves owned through derived project directories without a
source Artifact. Cleanup inventories those remaining roots through no-follow
directory descriptors; a reference never selects an additional inventory root.
Transferred custody retains the original project-root boundary and leaf type,
device and inode. Final-reference cleanup removes the matching leaf and prunes
only empty parents inside that original root, preserving unrelated files and
symlink targets. A durable pin or project-template
binding owned by another project blocks deletion rather than deleting that
owner's dependency. Repository folders, external exports,
shared Accounts/catalog/browser runtimes and whole-instance backup archives are
preserved. Arbitrary artifact URIs and request paths never grant file ownership.
Cleanup errors retain a safe error class and truthful incomplete/retry status;
they do not claim rollback or secure erasure of historical copies.
Finance publication cleanup may recreate a lock already removed by the same
cleanup only after project admission is fenced and the parent writer locks are
held. Existing busy locks, symlinks and unsafe aliases remain failures.

## Generated asset and IMAP staging boundary

On a selected online server, generated media is private: the legacy static mount
is not admitted by the server owner boundary. Authenticated download operations
resolve existing Artifact or ActionCall rows and recheck their project ownership
at the file route. Caller-authored references cannot adopt another project's
namespace, arbitrary server paths, symlink aliases, or private staging. See
[private downloads](resources-and-artifacts.md#private-files-and-explicit-local-downloads)
and [authorized local file uploads](resources-and-artifacts.md#authorized-local-file-uploads).

Authorized uploads stream to private `0600` temporary files inside
`projects/<project_id>/uploads/` (online) or `uploads/` (standalone), enforce
`STACKOS_MAX_UPLOAD_BYTES` (default 50 MiB, max int32), bounded multipart
parts/headers/metadata (64 KiB, max JSON depth 32), explicit ASCII RFC 6838 MIME
types, UTF-8/finite JSON, and `expected_bytes`/`expected_sha256` matching. Files
publish atomically via `os.link` with private `managed_file_json` custody and
intent-bound `IdempotencyKey` (`request_sha256`, HTTP 409 on conflict); failed
uploads unlink staged/published bytes and `project.delete` cleans up uploaded
files and rows together.

In standalone mode ordinary generated media remains available from the loopback-local
`/generated-assets/*` mount without bearer authentication. The reserved
`imap-transfers` first path component is different: it contains temporary raw
mail evidence, so the mount rejects that normalized subtree with HTTP 404
before file lookup. Duplicate separators, dot segments, percent encoding, and
supplying either the daemon or UI bearer token do not make the subtree
HTTP-readable. The mount also checks the resolved filesystem target, so a
symlink or other path alias beneath a public-looking generated-assets directory
cannot expose a file inside `imap-transfers`.

An IMAP export `staging_uri` is therefore a host-filesystem-only locator under
the daemon-owned generated-assets root, not an HTTP URL. A trusted local host
may map the locator to the exact allowlisted manifest files and read them with
its own filesystem authority. StackOS does not provide an API for those bytes,
and this narrow connector handoff is not a general filesystem connector,
storage service, finance evidence store, resource, or artifact path.

## No-secret auth provider boundary

Provider credentials are daemon-owned. Agents may inspect sanitized auth status
and run daemon-side health probes, but they do not receive raw API keys, OAuth
tokens, refresh tokens, encrypted payloads, or local setup secrets.

The installed connector package performs explicit stateless provider protocol
calls inside this boundary. StackOS retains secret/state/PKCE custody, renewal
timing and locks, scope/readiness enforcement, persistence and audit. Package
token results are sensitive in-process values even when their representations
hide secrets. Pure Slack v0 and HubSpot v3 signature helpers receive exact raw
bytes; StackOS validates timestamp windows, replay, app/account/project matching
and trusted ingress routes before storage. Telegram translation helpers never
open sessions or own challenge expiry/disclosure.

`credentials` are global reusable Account records with opaque refs and safe
lifecycle state. `project_credentials` authorizes an Account for a project.
`integration_credentials` is encrypted backing only: it carries no project,
provider, or display identity and is not an agent-facing API. OAuth state rows
are the provider-neutral transaction core; trusted provider contracts supply
protocol data without turning OAuth into agent-visible or plugin-stored secret
state.

In normal agent sessions, the MCP bridge exposes `account.list`,
`connection.list`, and `account.test` through `toolbox.call`; it does not
advertise them as direct tools. Local human/admin REST operations such as
`account.start`, the REST-only `account.create/get/update` contracts,
`account.revoke`, and project Connection attach/detach are daemon-admin setup
paths. Their exact REST routes dispatch through the operation registry, while
credential fields remain write-only and unavailable on MCP/CLI. When a tool
needs a credential, the agent passes an opaque `credential_ref`; the daemon
verifies that the Account is attached to the project, then resolves and
decrypts the backing secret inside the vendor wrapper process.
Every MCP or CLI `account.test` probe requires the current project and an
Account attached to it before credential resolution or provider access. Only
explicit trusted local-admin REST, including the local Accounts Test button,
can probe a global Account before attachment. A Telegram test reads only safe
identity/authorization status through TDLib; it does not start a durable session
or expose a sign-in challenge.

Provider manifests declare typed `auth_methods`. The UI renders those methods
directly, so an API-key system, SMTP system, OAuth2 system, and custom webhook
system each get the right fields without exposing secrets to agents or storing
credential material in plugin config.

All methods use the ownership, evidence, profile-isolation, migration, and
local-versus-provider revocation rules in the
[one-brain auth-method contract](./auth-providers.md#one-brain-auth-method-contract).
One Account is bound to one saved method; changing methods requires a
separately verified Account and deliberate Connection reassignment.

Every auth usage/refresh audit payload is passed through the shared redactor
before persistence. Secret-like keys such as `api_key`, `access_token`,
`refresh_token`, `authorization`, and nested equivalents are stored as
`[redacted]`.

Text scanning recognizes quoted credentials, equals assignments, line headers,
explicit object/log delimiters, bearer credentials, private keys and signed URLs.
Bare unquoted inline colons after sentence text are ambiguous and treated as
prose, for example `After separate authorization: verify the environment.` This
syntax boundary does not exempt structured secret fields or impose a minimum
credential length.

Run-plan secret rejections expose the stable `raw_secret` rule and at most eight
paths of 256 characters each. Paths preserve a fixed vocabulary of known fields;
key segments over 48 characters or outside that vocabulary become `[field]`,
and long paths end with `...`. This changes diagnostics only: original keys and
values still undergo secret checks.
Automatic delivery retains these paths with `runPlan.recordStep` and the phase
in its validation context. Before any receipt write, it checks decoded native
output with the shared guard, including cancelled, superseded and native-error
returns. Secret-bearing or unparseable output is omitted from the result receipt;
safe output evidence, session identity, history and lifecycle observations remain.
Canonical output validation still owns acceptance. Diagnostics preserve a concise
stop reason without forwarding arbitrary exception data.

Workflow validation distinguishes the exact `operator_authorization` instruction
field in supported metadata from authentication material. Both template and
run-plan validators still inspect that field's contents and nested keys; it is
not an exemption for raw secrets. Tracker task metadata similarly preserves
`delivery.agent_assignments` references only when the key identifies an actual
ticket in that task and the value is a valid role identifier bound in the
sanitized `delivery.agents` map. Ticket identifiers containing words such as
`secret` are selectors in this map. Unknown mappings, credential-bearing values,
agent contents and other metadata retain normal redaction. This persistence
rule does not replace delivery admission's role and independent-review checks.

When changing public error or tracker output, trace the exceptional write through the consuming UI using the [sanitization cases](./integration-testing.md#state-history-and-lifetime).

Telegram's shared application hash is encrypted as daemon-held configuration.
Native Accounts keep their own bot tokens, TDLib database keys, and proxy
authentication in encrypted Account backing.
Account-owned database/file directories use private filesystem permissions.
Authorization answers and device-confirmation links are local-admin-only and
must not appear in MCP, action audit, logs, or profile resources. The native
receiver fences stale generations and applies project policy through the shared
communications processor. Proxy failure keeps networking paused; no direct
fallback is permitted. Telegram has no public HTTP ingress exception.

## OAuth callback and renewal threat model

StackOS owns one callback path: `/api/v1/auth/oauth/callback`. The callback
origin defaults to the local daemon and can be changed with
`STACKOS_OAUTH_CALLBACK_BASE_URL`; a configured value must be one origin with
no path, query, credentials, or fragment, and must use HTTPS except for an HTTP
loopback origin. `account.start` never accepts a redirect URI from its caller, so a
tool or UI request cannot turn the daemon into an open OAuth redirect target.

Each start creates a random state value but persists only its SHA-256 digest,
binds it to the project/provider/credential transaction, gives it a short TTL,
and atomically consumes both earlier attempts and the callback attempt. PKCE
S256 is generated when the provider contract marks it supported or required;
the verifier and pending provider application values stay in the encrypted
credential payload. Reconnect uses compare-and-swap semantics so a late or
duplicate callback cannot overwrite newer credentials, and a denied or failed
reconnect does not destroy a still-active prior token.

The callback accepts only bounded `state`, `code`, and provider error fields.
It never logs, persists, or forwards raw callback values to the UI. Success and
failure both leave the callback URL through an HTTP 303 response with
`Cache-Control: no-store`, `Pragma: no-cache`, `Referrer-Policy: no-referrer`,
and a deny-all content security policy. The destination query contains only a
sanitized status plus safe project/provider identity when known.

At action time, refresh and client-credentials acquisition happen inside the
daemon under a per-credential async lock. An `updated_at` compare-and-swap
prevents a slow response from replacing a newer token. Known action-required
scopes are checked before connector dispatch. Token endpoint failures and
missing/unknown scope failures return repair guidance and persist only redacted
audit data. Timeouts, network failures, rate limits, and provider 5xx responses
remain retryable without poisoning the stored connection; terminal authorization
failures such as `invalid_grant` mark it `repair-required`. Replacing manual
token material clears the prior token's recorded grants.

## Write-only action payload transit

Some multi-tenant actions need a tenant-owned string such as an SMTP password
while the connected provider credential belongs to an administrator. These are
different trust domains. Do not create another provider Connection or overload
`credential_ref` for the tenant value.

The authorized agent sends the value once to the project-scoped, MCP-only
`secret.set` operation and receives an opaque `secret_ref`. StackOS encrypts the
value at rest and exposes no plaintext read/list operation. Action input carries
only the exact marker `{"$secret_ref":"secret_..."}`. Validation checks the
reference without decryption; immediately before connector dispatch the daemon
resolves it into a fresh request copy. Audit, idempotency, and file-backed
request envelopes retain the symbolic marker.

For every value StackOS resolves, the shared action boundary removes exact
occurrences from connector results, structured errors, metadata, response
files, and controlled exception text before persistence or return. Connector
outputs may retain an exact opaque provider-object reference after the repository
verifies its project, provider, and account ownership. This only protects a
coincidental substring match: whole-value secrets, keys, unregistered lookalikes,
foreign references, and references embedded in text remain subject to redaction.
Connector
request representations omit payloads entirely. This defense does not claim to
control telemetry in an external agent host or a provider that transforms or
partially echoes a value; connectors must still avoid logging input and
providers should not return credentials.

## REST vs agent execution

Managed-upgrade administration uses the exact registered
`maintenance.prepareUpgrade` and `maintenance.upgradeStatus` REST/CLI operations
with the daemon administrator token. MCP, the derived browser console token,
project selection and workflow run grants confer no installation authority.
Preparation fences admission across projects and stops only exact registered
native handles of eligible task deliveries; external sessions are never killed
by PID inference. Its minimal installation row stores build identities and task
refs; original settings, sessions and redaction-safe source fingerprints remain
with existing task/ticket evidence. An uncertain owner or retirement leaves a
durable hold. Preparation does not establish installed activation or authorize
runtime replacement. See [managed upgrade preparation](task-tracker.md#managed-upgrade-preparation).

REST mutation routes are local-admin surfaces behind the daemon bearer token.
The browser UI receives only a derived REST-only console token. That token can
read REST state, call operation-registry entries whose specs are read-only,
create projects during local setup, and manage provider auth setup for a
project (`account.start`, secret storage and edits, sanitized auth tests, and
revoke). Provider-auth route definitions own method validity inside that
namespace. Mutating operation calls are allowed only when the operation's REST
surface declares `browser_safe=True` for explicit local setup, the bounded
human finance console contract described below, the task-content contract, or
the bounded run abort control.
`plugin.enable` is browser-safe for explicit local project setup through its
registered operation. It validates one installed plugin and an available project;
it neither provisions Finance files nor grants workflow execution. Finance file
initialization remains with authenticated `finance.status` after explicit enablement.
The UI cannot supply `config_json`, even as null. `plugin.disable` and other
legacy plugin mutation URLs remain daemon-admin surfaces.
`project.update` and `project.move` are browser-safe only for the bounded
project management contract: explicit `scope: "catalog"`, display-name-only
patches and single-project moves. Catalog scope requires authenticated REST
console/admin authority and is rejected through MCP. Bound agents retain the
existing project-ID injection and may rename/move only their own target;
move anchors must be active visible projects. `project.delete` separately permits
only explicit permanent confirmation under that same target/catalog boundary.
File ownership reconciliation remains admin REST/CLI only. This grants no
general cross-project bridge access.
The explicit project automation setup operations `schedule.set`,
`schedule.toggle` and `schedule.remove` are browser-safe. They validate the
selected project and saved setup without granting workflow action approvals;
delivery-default administration and other run lifecycle mutations retain their
existing separate authority. `runPlan.abort` is the sole browser-safe run-plan
mutation. It validates the selected project and run, preserves completed
evidence, and terminates only registered StackOS-owned automated invocations;
external agent sessions receive a status change only. This permission does not
grant workflow action approvals or enable starting, reopening, or advancing runs.
`tracker.updateTaskContent` is MCP-disabled and uses the exact-path
`direct-human-content-write` boundary. Standalone keeps its local-console
authority. Server access requires the typed environment-matching verified user,
REST `verified-user` scope, no run token, and current persisted project/task
ownership. It never grants that user local-admin authority. The existing reserved
content transaction refreshes ownership/availability before reading a task or
replaying a receipt. It permits only description correction
and appended operator input on an existing project task. Server-owned actor,
timestamp checks, intent-bound retry receipts and tracker revisions prevent
this content path from becoming a lifecycle or arbitrary-JSON patch surface.
The server stores a narrow five-field task receipt; the native adapter validates
its exact shape, target, principal-bound digest, input actor and advancing time.
Uncertain or malformed write responses are sanitized without automatic retry.
It cannot access
MCP, arbitrary mutating operation calls, tracker lifecycle writes, or general
mutation routes. The
installable MCP bridge keeps the daemon bearer inside the bridge process rather
than giving it to the agent. Normal agent workflow writes and external action
execution go through MCP run-plan grants (`runPlan.claimStep` + step-scoped
`resource.upsert`, `artifact.create`, `artifact.upload`, `artifact.update`, `artifact.archive`,
`artifact.supersede`, `learning.create`, `decision.record`, `experiment.*`,
`context.snapshot`, and `action.execute`). One explicit direct
provider action can use `action.run`, which still requires workspace project
scope, daemon-held credentials, direct-action confirmation, derived or
caller-provided idempotency for non-read calls, redaction, and action-call
audit. External provider action outputs are sanitized and file-backed by
default; callers receive response-file paths, `schema_ref`, metadata, and no
plaintext secrets. Intentional artifact rows can be inspected with bounded
`artifact.read`. Possession of the raw daemon token is therefore treated as
local administrator authority, not as a normal agent credential.

Inert project configuration is a separate setup boundary: operator-authorized
`workflowTemplate.save` and `workflowTemplate.fork` are normal project-scoped
setup writes, like workflow extensions. The bound bridge rejects cross-project
arguments; template schema/secret checks and immutable version conflicts still
apply. These operations do not create runs or grant actions, are not run-step
tools, and remain unavailable to the browser console token. Their CLI path uses
the ordinary authenticated operation route, not a caller-asserted admin bypass.

### Native harness account custody

Native harness sign-in and reusable credential storage belong to the native
CLI and its configured secure backend. StackOS keeps an opaque profile
reference, native principal and workspace, last verified display email, and
desired selection generation in private user-local host metadata. The store
serializes writes and atomically replaces metadata. StackOS creates isolated
profile roots and checks ownership, permissions and symlinks before use.
Native adapters own credential files or keychain entries within their
profile contract. Codex, Claude Code and Grok validate outgoing native identity
against the registry's previously verified principal and workspace, allowing
valid live refreshes to replace stale saved credentials. Selected credentials
must also verify against their recorded identity before a switch. Each adapter
retains its native credential backend and restoration behavior.

Codex adoption saves its file-backed native credentials into an existing private
host profile. Selection saves outgoing native refreshes to that profile before
atomically replacing the regular `CODEX_HOME/auth.json`. Credentials remain
inside native adapter file handling and never enter inventory or operation
responses. Settings and transcripts stay in the same native home. A foreign
native principal or workspace, or an unsupported credential backend, prevents
switching. The outgoing identity check uses the private registry's previously
verified principal and workspace, so a stale saved login does not block saving
valid refreshed native credentials. Re-adoption and current-account reselection
verify a staged capture before replacing an unusable saved profile. Failed
verification or persistence must preserve a usable profile and registry binding;
credential changes during native verification are rejected before replacement.

Codex, Claude Code and Grok account selection can restart only registered StackOS
delivery workers with an exact retained native session. It stops their owned
process groups before credential replacement and resumes through the existing agent runner; it does
not discover, signal or control personal terminal processes. Cancellation retains
precedence over account-switch continuation. Unknown session ownership prevents
the switch, and unconfirmed process retirement never counts as a successful swap.

Claude selection changes only the native `claudeAiOauth` subscription object
and its `oauthAccount` metadata. Other secure-store entries and native global
configuration remain intact. macOS Keychain reads and stdin-only writes stay
inside the provider adapter; a locked primary item cannot silently fall back
to file storage. Isolated enrollment overrides both native configuration and
secure-storage directories so inherited settings cannot target another login.

The exact registered `hostMcp` account operation routes require local operator
REST authority. The account inventory is separate from the general
`hostMcp.status` feed. Provider replies stay inside the adapter. The local
console receives enrolled account references, display email, verification
status and enrollment or selection receipts. Account management stays on the
local-console routes. See [the operation contract](operations.md#native-harness-account-controls).

Handled account failures expose fixed host-specific recovery messages and the
existing reason/identity-status codes, never native exception text or payloads.
The configured daemon log records a `host_account.rejected` event with the
operation, allowlisted host, reason, identity status and HTTP status. Its
`request_id` matches the response's `X-Request-Id`, which the console includes
in the displayed error. Use that exact ID to find new failures in the daemon
log; this does not recover missing diagnostics for historical requests.
Programmatic startup migrations retain that configured logging pipeline;
standalone Alembic commands keep their own console logging configuration.

Request IDs share the logging context owner and are retired after each request.
Caller-supplied IDs are opaque correlation tokens: 1–128 ASCII characters,
starting with a letter or digit and otherwise containing only letters, digits,
`.`, `_`, `:` or `-`. Other values, including empty or oversized headers, are
replaced with a fresh UUID without logging the original input. Put no account
identity, credential or other private data in a correlation token.

### Private finance console

The exact registered MCP-disabled Finance REST operations use
`local-admin-console-read` or `local-admin-console-write` according to mutability.
Only the authenticated exact-path policy establishes trusted REST context; an
operation name prefix, run token, caller admin/actor field or CLI response header
does not. Finance derives its private storage from the permanent project ID;
callers cannot supply a root or associate another project's files. Each call checks
the enabled plugin, project identity, canonical derived root and generation;
writes recheck inside the existing Finance writer lock. Handler-owned replay validates current
authority and intent instead of returning stale cached financial success.

Financial originals remain in the owner-private project Finance directory. Registered
attachment refs require containment, no-follow descriptor reads, size/hash checks
and current snapshot. Console responses are no-store; active HTML/SVG is
download-only, never a public generated asset. Private search text is refused in
analysis intake until the operator clears it and applies filters. Browser local
chat accepts only a bounded inbound human intent with safe query/snapshot refs;
it cannot spoof an agent, send outbound content or run a model. Reviewed result
reads bind original request/query/source and exact published result/report hashes.

`finance.status` is an authenticated initialization write: it prepares one default
store only for a never-provisioned enabled project. Missing or corrupt existing
data never becomes an empty replacement. Legacy adoption accepts only an
unambiguous, unshared source, preserves originals, and rejects unsafe aliases.
Managed project files are automatically included in [encrypted backups](./backups.md).
Recovery publishes an inert directory. After explicit adoption, Finance verifies
the database project identity and file custody before refreshing its storage
generation; restoring files never grants cross-project access or resumes old requests.
The retained `finance/.finance-owner.json` marker binds the physical files to
their project ID, creation identity and storage incarnation. A valid directory
copied from another project cannot be adopted merely because it occupies the
expected path. Known missing/disposed/quarantined originals remain inspectable
availability gaps; unsafe links or altered retained evidence require repair.

## Daemon-Owned Browser Sessions

StackOS owns project-scoped profile/session lifecycle for the native gstack
browser. A selected usable session returns its real executable, working
directory, and environment through `native_cli`. This includes local profile
and state-file paths needed for direct CLI access; the state-file contents,
root token, cookies, and stored credentials are never serialized by lifecycle
or discovery operations. Bulk session discovery omits the native context.

The native context is a local capability. `stackos.browser --session <full-ref>`
resolves it once through the authenticated project-scoped status operation, then
executes the native CLI in the agent terminal. Only the leading selection is
consumed; browser arguments never enter StackOS dispatch, grants, or audit.
Ambient browser-control environment variables are removed before the selected
context is applied. Ordinary terminal environment and streams are inherited.

Native output may include sensitive page data when the client explicitly
requests it. Output remains native terminal bytes. Agents choose what evidence to preserve
through generic artifact operations under their normal authority. Historical
browser receipt rows remain stored.

A live native process owns its profile even when unhealthy or busy. Startup
cannot replace that process based on health alone, and stop waits for exact
process/state retirement. Discovery after daemon restart validates the owned
state and OS process identity. Runtime repair preserves profile directories.
The native upstream extension may write `~/.gstack/.auth.json`; StackOS does not
read it or use it as its session registry.

See [native browser sessions](browser-automation.md) for the full transport and
lifecycle contract.

## UI Token Bootstrap Trade-Off

The console bearer permits the exact POST route
`/api/v1/projects/{positive_numeric_id}/plugins/{installed_slug}/enable`
as local setup. Its body must be absent or an empty JSON object. Middleware
rejects all configuration fields (including `config_json: null`), unknown keys,
and other bodies before repository mutation. Normal project/plugin validation
still applies. Enabling preserves existing configuration and does not provision,
reset, or reconcile Finance files. The registered `plugin.enable` operation is
also available for explicit setup, but the UI may not supply `config_json`.
Neither path permits disable/install routes, MCP, or changes to agent grants.
The daemon admin token retains its existing configuration-write authority.

Selected-server verified sessions have a separate, finite project preparation
surface: tracker task/ticket setup, run-plan preparation and granted step calls,
workflow extension setup, and direct or granted private actions. Shared owner
checks resolve persisted project/child references, including nested bulk targets,
before the existing operation grants run. This does not grant local-admin
authority or expand standalone UI-token permissions. Provider Accounts remain
private and project-attached; separate payload secrets enter only through MCP
`secret.set`. Computer credentials cannot use these preparation/action paths.

Adding `/api/v1/auth/ui-token` accepts a reduction in defence depth.

**What's gained.** The browser-based UI works without prompting the user
to paste a token by hand. The disk-backed daemon token never leaves the
daemon machine and never lands in a localStorage / sessionStorage where
a hostile script could read it (the SPA holds only the derived UI token
in a Pinia-store ref).

**What's lost.** Any other process on the same machine that can connect
to `127.0.0.1:5180` can fetch the UI token by sending `GET
/api/v1/auth/ui-token` with no credentials. That token is accepted only
for REST reads, read-only `POST /api/v1/operations/{operation}/call` transport
calls, `POST /api/v1/projects`, narrow no-secret setup operations such as
`communicationProfile.upsert` and `ingressEndpoint.*`, and the
global Account routes under `/api/v1/auth/accounts/*` plus explicit project
Connection attach/detach routes. It can also
call local setup operations, bounded task-content updates, and `runPlan.abort`
whose REST surfaces are explicitly marked browser-safe. Abort changes only the
selected run and its linked workflow task/tickets, and stops only its owned
automated invocations. The token cannot access `/mcp`, make other run lifecycle
changes, or mutate existing projects, tracker lifecycle directly, resources,
action execution, templates, or project data.
Previously, only a process that could read `auth.token` (mode 0600, owned by
the daemon's user) could obtain any bearer token. On a single-user macOS or
Linux box that's a near-zero delta (same-user processes already had file
access). On a multi-user / shared-tenant box, the residual exposure is read
access to the local operator console data plus the ability to create projects
and add/test/revoke provider credentials through the local setup surface.

**Mitigations already in place.**

- The endpoint never logs the token. Server logs and structured-logging
  output redact it as part of normal practice.
- The returned token is derived from, but not equal to, the disk-backed
  daemon token. `BearerTokenMiddleware` accepts it only for `GET`,
  `HEAD`, and `OPTIONS` requests under `/api/v1/*`, `POST /api/v1/projects`,
  read-only operation-registry calls, narrow no-secret setup operations, and
  explicit local console operations such as `tracker.updateTaskContent`, plus `POST`
  to the exact project auth setup endpoints. It is never accepted for `/mcp`.
- The `HostHeaderMiddleware` rejects requests with a forged `Host:`
  header, so a remote attacker who has somehow proxied to the loopback
  port (e.g. through a compromised tunnel) is rebuffed.
- `CORSMiddleware` is same-origin, so a malicious page in another tab of
  the user's browser cannot read the response — the browser will refuse
  to expose the body to the attacker's JavaScript.
- The daemon binds to loopback only and rejects `--host 0.0.0.0` at CLI
  parse time, so off-machine callers get connection-refused before any
  middleware runs.

**When to reach for stricter posture.** Operators who run multi-user
machines and want browser bootstrap removed can:

1. **Run the UI in a separate browser profile** that has no other tabs.
   This eliminates same-origin script attacks against the SPA itself.
2. **Disable the bootstrap and paste a UI token by hand.** A future
   hardening flag could let operators turn the bootstrap off; the SPA would
   then prompt for a token at first load and store it in `sessionStorage` for
   the tab's lifetime. Operators who need this today can `chmod 0400` the
   token file and short-circuit the bootstrap by editing `stackos/auth.py`
   `WHITELIST_PREFIXES`. This is intentionally a code change, not a runtime
   flag, to make sure any operator going down that path has read the
   implications.

## Encrypted backup custody

All newly created backups encrypt the complete database, matching seed, daemon
token, manifest, managed project files and enrolled external folders with an independent X25519
recovery key and authenticated AES-256-GCM encryption. The seed inside a backup
cannot unlock its outer encryption. Creation and scheduling use only the
public key; recovery private keys stay in operator-controlled files outside
the sources and destination and never traverse REST, MCP or status responses.

Backup setup is explicit local administration. Automatic execution starts
disabled. Managed project files are included automatically under persistent
initialization/writer locks. Only additional external folders need enrollment;
project bindings and workflow references imply no agent-host filesystem permission.
Missing, busy, unsafe or changing sources fail closed. Backup outputs cannot
be placed in the publicly served generated-assets directory. Private key
exclusions survive configuration changes and reject later enrollment or a
copied matching recovery key.

Desktop setup uses the same guarded local CLI and existing backup lock. Before
native ciphertext or plaintext staging writes, it reserves the entire private
custody directory in the existing exclusion metadata. Exclusions remain after
failures and crashes, and initialization rechecks the current recipient under
the lock. Any existing recipient refuses first-time setup. The native app saves
a portable recovery key chosen by the operator and a separate `safeStorage`
encrypted convenience copy before enabling backups. Ciphertext is scoped by
installation and recipient under desktop user data, with private directory/file
permissions. Unavailable secure storage stops setup; Linux `basic_text` and
unknown storage backends are not accepted as protected storage.

Only five no-argument backup methods cross the desktop preload bridge. The
handlers verify the main window, its top frame and the trusted UI origin, and
serialize backup actions. Native dialogs own all selected paths. Private bytes
stay in main-process memory or local files and never enter renderer responses,
REST, MCP, stdout or logs. Cached exports use exclusive plaintext staging only
inside reserved custody and remove it afterward; exclusions protect staging
left by a process crash. Missing or undecryptable app copies require the original
matching key, never automatic key rotation. A portable export can still use the
original key when OS protected storage is unavailable; no plaintext convenience
copy is saved. Restore always chooses the key for the selected archive and
publishes only into a fresh inert folder.

Private staging files are removed on normal completion or failure. Archive
publication is exclusive and atomic; failed attempts preserve prior successful
archives. Restore authenticates before inspecting plaintext and validates
member paths, types, hashes and database integrity into a fresh inert folder.
It neither replaces live state nor activates a saved policy. Old plaintext ZIP
archives remain plaintext and are rejected by the new restore command.
See [backup and recovery](./backups.md) for custody, exclusions and commands.

## Rate-Limit Posture

StackOS does not currently advertise a global per-tool request-rate middleware.
Provider wrappers may apply provider-specific pacing, retries, and budget
pre-checks where those contracts are implemented. Do not document hard
per-tool daemon rate limits until enforcement exists in middleware and tests.

## Distribution And Install Posture

The canonical setup contract is in [`./setup.md`](./setup.md). Clone-mode
`make install` and package-mode `stackos install` land at the same local
state, plugin, and MCP bridge contract:

- **Auth token**: created by `stackos init`, `stackos install`,
  or `make install` before MCP registration. `pipx upgrade` does NOT rotate
  by itself; operators rotate explicitly via `stackos rotate-token
  --yes` or `make rotate-token`. Rotation refreshes saved MCP configs, but a
  daemon that is already running keeps the token it loaded at startup until it
  is restarted.
- **Seed file**: never rotated by install. Cross-machine moves
  require copying `seed.bin` alongside the DB; without it,
  encrypted provider credentials and payload transit values are unrecoverable.
  See [`./upgrade.md#cross-machine-moves`](./upgrade.md). Rotation stages
  `seed.bin.new` before committing re-encrypted rows; if a crash leaves
  that staged file behind, daemon startup refuses to continue until the
  operator finishes or restores the rotation.
- **Wheel layout (pipx)**: the StackOS plugin and any root-level skills that
  exist in the source tree are bundled under `stackos/_assets/`. The console
  script hydrates the user-local plugin from those assets via
  `importlib.resources` so users without the repo on disk get the same install.
  The committed `ui_dist/` ships inside the package, so no `pnpm` is needed at
  user install time.
- **launchd plist**: optional. The plist runs the daemon as the invoking user;
  never as root. `stackos autostart install` owns plist generation in
  both clone and package installs; `make install-launchd` delegates to that
  command. The plist itself does not store the auth token; the daemon reads it
  from `~/.local/state/stackos/auth.token` at startup.
- **macOS desktop app**: the `stackos` Electron shell loads only the loopback
  daemon UI, keeps Node.js out of a sandboxed renderer, uses a preload bridge
  for bounded service/update commands, and opens non-StackOS links in the
  system browser. First launch and post-update repair call the existing CLI
  install path, so desktop distribution does not add a second credential store
  or rotate seed/token material.

The pipx + launchd path does not change the threat model: the daemon binds
loopback only, the bearer token gates every call, and the seed encrypts
integration credentials at rest. The only delta is installation ergonomics.
