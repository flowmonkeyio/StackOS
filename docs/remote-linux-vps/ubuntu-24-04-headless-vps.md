# Remote Linux VPS Deployment and Unattended Multi-Model Trial

Running `stackos serve` and `stackos headless` on a remote Ubuntu 24.04 LTS virtual machine (such as Vultr, Hetzner, or DigitalOcean) decouples unattended multi-model delivery from an operator's laptop while keeping the Web UI reachable over a private network.

This guide documents the architecture, step-by-step setup, headless subscription sign-in flows across **Claude Code** (`claude`), **Codex** (`codex`), and **Antigravity** (`agy`), empirical findings from an isolated Ubuntu 24.04 LTS VM trial, and VPS sizing benchmarks. See [Unattended delivery](../unattended-delivery.md) for the [`engineering.tracked-delivery`](../../plugins/engineering/workflows/tracked-delivery.yaml) contract, [Setup](../setup.md) for host registration mechanics, and [Security](../security.md) for local daemon trust boundaries.

## Architecture and Security Boundaries

`stackos serve` is designed around a strict loopback trust model and must **never** bind directly to `0.0.0.0` on a remote VPS:

1. **Loopback host enforcement (`HTTP 421`)**: `HostHeaderMiddleware` rejects requests whose `Host` header is not `127.0.0.1`, `localhost`, or `[::1]` with `HTTP 421 Misdirected Request`.
2. **Local UI token bootstrap (`/api/v1/auth/ui-token`)**: The local browser UI obtains its bearer token from `/api/v1/auth/ui-token` without separate user credentials, relying on OS loopback isolation so external hosts cannot mint tokens.
3. **Browser CSRF protection**: Exposing a naive reverse proxy that blindly rewrites `Host` without validating `Origin` would let an untrusted webpage opened in an authorized browser issue cross-origin requests against the proxy address.

### Tailscale + Caddy Split-Proxy Topology

Keep `stackos serve` bound to `127.0.0.1:5180`, place the VPS on a private tailnet (Tailscale or WireGuard) with zero public inbound HTTP ports, and put a local Caddy listener in front of `:5180` that enforces exact `Origin` matching before rewriting `Host` and `Origin` upstream:

1. **Firewall (`ufw`)**: Deny all public inbound traffic except tailnet UDP (`41641/udp`) and traffic arriving on `tailscale0` (or SSH restricted to tailnet/bastion IPs).
2. **Caddy reverse proxy** (bound solely to the VPS tailnet IP, or to `127.0.0.1:5181` during a local VM rehearsal):

```caddyfile
http://<TAILSCALE_IPV4>:5181 {
    @cross_origin {
        header Origin *
        not header Origin http://<TAILSCALE_IPV4>:5181
    }
    respond @cross_origin "Forbidden: cross-origin request rejected" 403

    reverse_proxy 127.0.0.1:5180 {
        header_up Host 127.0.0.1:5180
        header_up Origin http://127.0.0.1:5180
    }
}
```

If HTTPS is terminated via `tailscale cert` (`https://<node>.<tailnet>.ts.net`), match `https://<node>.<tailnet>.ts.net` in `@cross_origin` instead. Any request carrying a foreign `Origin` header is rejected with `HTTP 403` before reaching StackOS.

## Ubuntu 24.04 LTS Provisioning

### 1. System Packages, Node LTS, and `uv`

Install Bubblewrap (`bwrap`), Git, GitHub CLI (`gh`), Caddy, build tools, Python 3.12 (`uv`), and the Node.js LTS runtime required by target repositories. Ubuntu 24.04's default `apt` `nodejs` package is `18.19.x`; projects specifying `engines.node` (such as Node 20 or Node 24) should install the official Linux tarball into `/usr/local`:

```bash
sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
  bubblewrap build-essential caddy ca-certificates curl git gh jq tar xz-utils

curl -LsSf https://astral.sh/uv/install.sh | sh
```

If a target repository combines older peer ranges (for example `react-scripts` with TypeScript 5.x), add `legacy-peer-deps=true` to `~/.npmrc` on the VPS so unattended `npm ci` runs deterministically without modifying tracked repository files.

### 2. Ubuntu 24.04 AppArmor Profile for Agent Sandboxes

Ubuntu 24.04 enables `kernel.apparmor_restrict_unprivileged_userns=1` by default. Both `codex` (`codex-linux-sandbox`) and `agy` invoke `bwrap` with unprivileged user namespaces for `workspace-write` isolation and will fail at launch unless `bwrap` (or the agent binaries) is granted `userns` permission in AppArmor:

```bash
sudo tee /etc/apparmor.d/stackos_agent_sandboxes >/dev/null <<'EOF'
abi <abi/4.0>,
include <tunables/global>

profile stackos_bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
}
EOF

sudo apparmor_parser -r /etc/apparmor.d/stackos_agent_sandboxes
```

### 3. `systemd --user` Supervision (Replacing macOS `launchd`)

Enable user lingering so `systemd --user` services survive SSH logout and VPS reboots without an interactive desktop login:

```bash
sudo loginctl enable-linger "$USER"
mkdir -p ~/.config/systemd/user
```

Create `~/.config/systemd/user/stackos-daemon.service`:

```ini
[Unit]
Description=StackOS Loopback Daemon
After=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/StackOS
Environment="PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22"
Environment="STACKOS_REPOS_FILE=%h/.config/stackos/repos.yaml"
Environment="STACKOS_DATA_DIR=%h/.local/share/stackos"
Environment="STACKOS_STATE_DIR=%h/.local/state/stackos"
UnsetEnvironment=ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY GOOGLE_API_KEY
ExecStart=%h/StackOS/.venv/bin/python -m stackos serve --host 127.0.0.1 --port 5180
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

For recurring unattended queue polling and automatic parked-issue resume, pair a oneshot service (`~/.config/systemd/user/stackos-headless-watch.service`) with a timer (`~/.config/systemd/user/stackos-headless-watch.timer`):

```ini
# ~/.config/systemd/user/stackos-headless-watch.service
[Unit]
Description=StackOS Headless Watch Pass
After=stackos-daemon.service

[Service]
Type=oneshot
WorkingDirectory=%h/StackOS
Environment="PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
Environment="SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22"
Environment="STACKOS_REPOS_FILE=%h/.config/stackos/repos.yaml"
Environment="STACKOS_DATA_DIR=%h/.local/share/stackos"
Environment="STACKOS_STATE_DIR=%h/.local/state/stackos"
UnsetEnvironment=ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY GOOGLE_API_KEY
ExecStart=%h/StackOS/.venv/bin/python -m stackos headless watch --once
```

```ini
# ~/.config/systemd/user/stackos-headless-watch.timer
[Unit]
Description=Run StackOS Headless Watch Every 5 Minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
Persistent=true

[Install]
WantedBy=timers.target
```

Enable both units:

```bash
systemctl --user daemon-reload
systemctl --user enable --now stackos-daemon.service
systemctl --user enable --now stackos-headless-watch.timer
```

## Headless Subscription Authentication Across Three Model Hosts

All three supported subscription CLIs in [`stackos/headless/`](../../stackos/headless/) can authenticate on a headless Linux VPS without X11 or a local browser:

| Host Key | CLI Binary | Headless Linux Sign-In Flow | Credential Storage on Linux |
| --- | --- | --- | --- |
| `claude-code` | `claude` | Run `claude` (or `claude auth login`), open the printed OAuth URL in a laptop browser, and paste the authorization code back into the terminal. | `~/.claude/.credentials.json` (`0600`) |
| `codex` | `codex` | Connect over SSH with local port `1455` forwarded (`ssh -L 1455:127.0.0.1:1455 operator@vps`), run `codex login`, and open the printed URL in the laptop browser so the `http://localhost:1455/auth/callback` redirect reaches the VPS listener directly. | `~/.codex/auth.json` (`0600`) |
| `antigravity` | `agy` | Run `SSH_CONNECTION="127.0.0.1 0 127.0.0.1 22" agy login --no-browser`, open the Google OAuth URL in a laptop browser, and paste the final localhost callback URL back into the terminal prompt. | File-backed token store (selected when `SSH_CONNECTION` is non-empty) |

### Authentication Notes

- **Avoiding Codex `oauth callback state mismatch`**: Only run one `codex login` attempt at a time and forward `127.0.0.1:1455` over SSH before opening the authorization link. Completing an older browser tab against a newly started `codex login` process produces an OAuth state mismatch.
- **GitHub CLI (`gh`)**: Authenticate once with `gh auth login --hostname github.com --git-protocol https` followed by `gh auth setup-git`, and set `git config --global user.name` and `user.email` (without `<...>` template placeholders) so `stackos headless` can commit in isolated worktrees, push `stackos/<ISSUE>` branches, and open Draft PRs. Unattended agents and proof commands still receive no `gh` or Git credentials inside their sandboxed stages.
- **Tracker Credential**: Open the StackOS Web UI over the private tailnet/Caddy URL and add a read/write tracker connection (such as a Linear Personal API Key), then bind it to each project.

## Project Wiring and Multi-Model Role Isolation

Keep all project-specific repository paths, queue selectors, proof gates, and diff budgets in `~/.config/stackos/repos.yaml` (`chmod 600`), outside every repository checkout, per [`bounded_slice.py`](../../plugins/engineering/scripts/bounded_slice.py):

```yaml
repos:
  python-service:
    path: /home/operator/code/python-service
    baseBranch: main
    projectId: 1
    queueLabel: stackos-python
    ownerPrincipalRefs:
      - principal_example_owner
    gateCommand:
      - python3
      - -B
      - tools/verify_guard.py
  web-app:
    path: /home/operator/code/web-app
    baseBranch: main
    projectId: 2
    queueLabel: stackos-web
    ownerPrincipalRefs:
      - principal_example_owner
    bootstrapCommand:
      - sh
      - -c
      - test -d node_modules || cp -al ../../node_modules node_modules
    gateCommand:
      - sh
      - -c
      - npm run typecheck && npm run check:public && npm run test:public-check
    maxFiles: 30
    maxDiffLines: 2500
```

For each project on a shared tracker workspace:

1. Assign **cross-model builder and reviewer hosts** (for example `codex` building + `antigravity` reviewing on Project 1, and `claude-code` building + `codex` reviewing on Project 2) so no model family ever reviews its own work.
2. Set a **distinct `queueLabel`** per project (and per watcher machine) in `~/.config/stackos/repos.yaml`; `stackos headless watch` refuses overlapping tracker queue claims across projects.
3. Populate **`ownerPrincipalRefs`** with the operator's installation-scoped tracker principal ref (reported as `viewer_principal_ref` by `stackos headless preflight`, and refreshed whenever an installation seed or tracker credential is rotated) so owner replies on `### StackOS Decision Card` comments automatically resume parked worktrees on the next `stackos headless watch` pass.
4. Clone full Git histories (`git fetch --unshallow` if initially shallow-cloned), install any repo-required helper CLIs in `/usr/local/bin` (rather than private `$HOME` directories masked by `bwrap`), and pre-install local project dependencies (`uv venv` / `npm ci`) before enabling unattended runs.

## Empirical Trial Process and Measured Findings

To validate Linux parity before provisioning a cloud VPS, the full stack was executed inside an isolated Ubuntu 24.04 LTS ARM64 virtual machine (`Linux 6.8.0-155-generic`, zero shared host filesystem mounts, 4 vCPUs, 5.8 GiB RAM, 30 GiB disk) running StackOS `3.0.8` (`stackos-connectors 0.2.10`), Caddy, `systemd --user`, and all three subscription CLIs.

### 1. Daemon Footprint and Split-Proxy Web UI Latency

| Measurement | Observed Value |
| --- | --- |
| `stackos-daemon.service` steady-state RSS | `122.6 MiB` (`128,557,056` B) |
| Idle guest OS + daemon + Caddy total RAM | `~740 - 798 MiB` |
| Proxied `GET /api/v1/health` | `56.21 ms` cold / `2.90 - 6.56 ms` warm |
| Proxied `GET /api/v1/auth/ui-token` | `2.55 ms` |
| Proxied Vue Web UI shell (`GET /`, `3,677` B) | `5.17 ms` |
| Cross-origin `Origin` CSRF probe against Caddy | `HTTP 403` (blocked before daemon) |
| `hostMcp.status` (`include_models=true` across 3 signed-in hosts) | `2,313.3 ms` |

### 2. Synthetic Three-Model `Jail` + Unattended `run_agent` Benchmark

Each host CLI executed the identical two-file implementation + five-test verification task inside a StackOS `Jail` worktree (`unattended=True`, `sandbox="workspace-write"`, MCP tools disabled/denied, JSON-schema structured output enforced):

| Host Key & CLI Version | Wall Time | Peak RSS Delta | Total Tokens (In / Cache Read / Out) | Outcome |
| --- | --- | --- | --- | --- |
| `claude-code` (`claude 2.1.358`) | `11.19 s` | `+230.5 MiB` | `91,737` (`90,852` / `67,281` / `885`) | `PASS` (`5/5` tests) |
| `codex` (`codex-cli 0.180.0`) | `16.78 s` | `+253.9 MiB` | `50,945` (`50,443` / `37,158` / `502`) | `PASS` (`5/5` tests) |
| `antigravity` (`agy 1.6.7`, pinned model) | `30.71 s` | `+565.5 MiB` | `78,855` (`76,446` / `51,298` / `2,409`) | `PASS` (`5/5` tests) |

### 3. Multi-Project Online Preflight and End-to-End Issue Lifecycle

After wiring two production repositories (one Python repository with `codex` -> `antigravity` and one Node `v24.24.0` TypeScript repository with `claude-code` -> `codex`), `stackos headless preflight` passed online (`status: "READY"`, exit `0`) across both projects and all three model hosts.

An unblocked tracked issue on the Node 24 TypeScript repository was then executed end-to-end through both `stackos headless deliver` and automatic `stackos headless watch --once` resume:

1. **Initial Delivery (`stackos headless deliver <ISSUE>`) - Cross-Model `BLOCK` and Fail-Closed Park**:
   - **Build Iteration 1**: `claude-code` claimed the issue (`In Progress`), created `.worktrees/<ISSUE>` off `origin/main`, authored a 70-line documentation draft, and returned `status: "ready"`.
   - **Proof Gate 1**: StackOS committed the candidate tree and ran `npm run typecheck && npm run check:public && npm run test:public-check` with `CI=true` (`exit 0`, `44/44` tests passing, zero worktree residue).
   - **Independent Review 1**: `codex` audited the exact commit in a separate cold session (`codex-linux-sandbox` / `bwrap`) and returned **`BLOCK`** with two genuine findings: (`P1`) external reference URLs had returned `HTTP 403`/`405` anti-bot errors when fetched from the headless VM, yet the draft labeled them verified on that date; and (`P2`) an application workflow link omitted an intermediate split step visible in the React source.
   - **Build Iteration 2 & Decision Card**: `claude-code` stripped verification dates from every `403`/`405`-blocked link rather than fabricating dates, re-verified all `44/44` proof checks, and returned `status: "blocked"` requesting primary-page confirmation. StackOS published nothing, posted a `### StackOS Decision Card` comment on Linear, applied the `needs-owner` label, and parked the worktree cleanly.
2. **Automatic Parked-Issue Resume (`stackos headless watch --once`, `140 s` end-to-end)**:
   - After an owner reply supplying verified primary-source excerpts was posted on the Linear issue, `stackos headless watch --once` (invoked with no issue key, matching a `systemd` timer tick) detected `1` unread owner reply via `ReplyCursor.unread` (ignoring StackOS's own `### StackOS` comment posted by the same tracker account) and resumed `.worktrees/<ISSUE>` in place.
   - **Resumed Build (`55 s`)**: `claude-code` applied the verified citations, corrected the application workflow steps, and re-validated locally.
   - **Proof Gate (`15 s`, peak total VM RAM `2,193 MiB / 5,911 MiB`)**: Committed the updated candidate and passed `tsc --noEmit`, the public secret scan, and `44/44` Node tests with a clean worktree.
   - **Independent Review & Publication (`55 s`, `861 - 920 MiB` total VM RAM)**: `codex` re-audited the new commit in a fresh cold session, ran a read-only `CI=true` build check, and returned **`PASS`**. StackOS pushed `stackos/<ISSUE>`, opened an unmerged GitHub Draft PR via `gh pr create --draft`, posted the `Delivery Note` on Linear, removed `needs-owner`, cleared `parked_needs_attention`, and moved the issue to **`In Review`**.

## Six Linux and VPS Operational Findings

1. **Strict `stackos doctor` vs `stackos doctor --installation` on Linux**: [`stackos/install.py`](../../stackos/install.py) gates managed Chromium provisioning on `platform_supports_managed_browser()` (`Darwin` + `arm64`). Consequently, `stackos install`, `stackos doctor --installation`, `stackos restart`, and `stackos finish-upgrade` skip managed Chromium on Linux and exit `0` cleanly (unfencing `ManagedUpgradeRepository`), while strict `stackos doctor` still reports `exit code 9` (`browser_runtime_ready=false`, `telegram_tdlib_runtime_ready=false`, `launchd_plist_present=false`). VPS health scripts should check `/api/v1/health`, `stackos doctor --installation`, and `stackos headless preflight` rather than gating on strict `stackos doctor` exit `0`.
2. **`agy` requires `SSH_CONNECTION` for headless file-backed auth**: On Linux, `agy` uses a desktop keyring unless `SSH_CONNECTION` is set in the process environment. Because `systemd` units do not inherit interactive SSH variables, set `Environment="SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22"` in both `stackos-daemon.service` and `stackos-headless-watch.service`.
3. **`agy` explicit model pin and in-worktree offline dependencies**: `agy 1.6.7` requires an explicit `--model` pin in project delivery settings for consistent `structured_output`, and its Linux `bwrap` sandbox (`allowNonWorkspaceAccess: false`) blocks network downloads and virtualenvs/packages outside the worktree. Hydrate `.venv` or `node_modules` inside each worktree via `bootstrapCommand` (for example `["sh", "-c", "test -d node_modules || cp -al ../../node_modules node_modules"]`) before running unattended jobs.
4. **Explicit non-interactive `gateCommand` for Node repositories**: When `package.json` defines `"test": "react-scripts test"`, `bounded_slice.py`'s default derived gate (`npm run test`) runs CRA Jest without static-site or TypeScript checks. Declare an explicit deterministic `gateCommand` in `~/.config/stackos/repos.yaml` that exits `0` without dirtying tracked or non-ignored files.
5. **External gitignored test assets**: Repositories whose proof gates depend on gitignored data directories or local binary fixtures must sync or restore those assets onto the VPS alongside `git clone`; otherwise headless agents will immediately park on missing fixture files.
6. **Datacenter IP anti-bot filtering (`HTTP 403` / `405`)**: Cloud VPS and VM egress IPs frequently trigger Cloudflare or WAF blocks when agents attempt to verify third-party documentation URLs. Cross-model review plus `### StackOS Decision Card` parking prevents hallucinated citations and lets the operator supply verified text via a single tracker reply.

## Recommended VPS Sizing

`stackos headless watch` processes one issue at a time per pass. Memory peaks are dominated by the target repository's proof toolchain (such as TypeScript `tsc --noEmit` at `~1.35 GiB` node RSS) rather than StackOS itself (`122.6 MiB` RSS):

| Workload Profile | vCPUs | RAM | NVMe Disk | Notes |
| --- | --- | --- | --- | --- |
| Lightweight Python / Go / Markdown repos | `2 vCPUs` | `4 GiB` | `40 GiB` | Peak observed VM usage without `tsc` stayed under `1.5 GiB`. |
| Full-stack TypeScript (`tsc`, Jest, Vite) + Python | `4 vCPUs` | `6 - 8 GiB` | `60 - 80 GiB` | Peak observed VM RAM during Node 24 `tsc --noEmit` + `claude` + daemon was `2.14 GiB` (`2,193 MiB`), leaving comfortable headroom for multi-worktree caches. |
