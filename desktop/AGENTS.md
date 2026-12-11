# Desktop App Agent Notes

Read with the [root guide](../AGENTS.md),
[desktop distribution](../docs/desktop-distribution.md),
[setup contract](../docs/setup.md),
[upgrade contract](../docs/upgrade.md),
[backups contract](../docs/backups.md), and
[UI agent guide](../ui/AGENTS.md).

## Responsibility & Ownership Map

`desktop/` is the macOS Electron shell, preload bridge, native service
supervision, auto-update, backup picker, and packaging/notarization toolchain
wrapping the local StackOS payload and committed UI bundle:

- [`src/main.js`](src/main.js) owns the Electron app lifecycle, single-instance
  handling, BrowserWindow creation, IPC handlers, and Desktop Catalogue vs.
  standalone local console startup.
- [`src/preload.js`](src/preload.js) exposes the strictly typed, context-isolated
  `window.stackosDesktop` bridge consumed by `ui/src/lib/desktop.ts`.
- [`src/service.js`](src/service.js) and [`src/availability.js`](src/availability.js)
  own packaged daemon/runtime discovery, `/api/v1/health` readiness checks,
  install/repair/restart/doctor delegation, and packaged path refresh on move.
- [`src/updates.js`](src/updates.js), [`src/backups.js`](src/backups.js),
  [`src/notifications.js`](src/notifications.js),
  [`src/deep-links.js`](src/deep-links.js), and
  [`src/menu-template.js`](src/menu-template.js) own auto-update state,
  native backup/recovery-key file dialogs, native task notifications, `stackos://`
  deep links, and application menus.
- [`scripts/`](scripts/) owns payload assembly (`build-stackos-payload.sh`,
  `build-tdlib-runtime-mac.sh`), macOS signing/notarization (`build-mac.mjs`,
  `sign-stackos-runtime-mac.cjs`, `release-preflight.mjs`,
  `refresh-notarized-update-metadata.cjs`), doctor checks (`doctor.mjs`), and
  focused Node regression suites (`test-*.cjs`).

## Invariants & Non-Goals

- Keep `contextIsolation: true` and `nodeIntegration: false`; expose only
  explicit, narrow IPC methods through `src/preload.js` and never pass raw
  secrets, recovery keys, or arbitrary shell execution to the renderer.
- Desktop package replacement (including same-version app moves) must refresh
  launchd and `host_mcp` registrations when the packaged command path changes.
- Surface operator-readable repair guidance in the desktop UI rather than raw
  JSON errors; keep the packaged app self-contained without hardcoding repo
  checkout paths.
- Never request Apple certificates, `.p8` keys, or passwords in chat; follow
  `docs/desktop-distribution.md` and `scripts/desktop-release.py` for signing
  and notarization.

## Focused Verification

```bash
pnpm --dir desktop run check
pnpm --dir desktop run doctor
```
