"use strict";

const { app, BrowserWindow, dialog, ipcMain, Menu, nativeTheme, Notification, powerMonitor, safeStorage, shell } = require("electron");
const path = require("node:path");
const fs = require("node:fs");
const service = require("./service");
const { resolveStackosDeepLink } = require("./deep-links");
const { buildApplicationMenuTemplate } = require("./menu-template");
const { createNotificationController, registerNotificationIpc } = require("./notifications");
const { createUpdateController } = require("./updates");
const { createBackupController, registerBackupIpc } = require("./backups");
const { createAvailabilityController } = require("./availability");

const GETTING_STARTED_URL = "https://stackos.flowmonkey.io/getting-started";
const LATE_READINESS_POLL_MS = 1500;
const LATE_READINESS_MAX_WAIT_MS = 5 * 60 * 1000;

let mainWindow = null;
let updateController = null;
let notificationController = null;
let publishTaskNotice = null;
let availabilityController = null;
let pendingDeepLink = null;
let startupGeneration = 0;
let lateReadinessTimer = null;
let lateReadinessAbort = null;
let lateReadinessQuitting = false;

function escapeHtml(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function isStackosUrl(candidate) {
  try {
    const parsed = new URL(candidate);
    const allowed = new URL(service.DAEMON_URL);
    return (
      parsed.protocol === allowed.protocol &&
      ["127.0.0.1", "localhost", "[::1]"].includes(parsed.hostname) &&
      String(parsed.port || "80") === String(allowed.port || "80")
    );
  } catch (_error) {
    return false;
  }
}

function openExternalUrl(candidate) {
  try {
    const parsed = new URL(candidate);
    if (["http:", "https:", "mailto:"].includes(parsed.protocol)) {
      shell.openExternal(candidate);
    }
  } catch (_error) {
    // Ignore malformed external navigation attempts.
  }
}

function loadStackosDeepLink(candidate) {
  const targetUrl = resolveStackosDeepLink(candidate, service.DAEMON_URL);
  if (!targetUrl) {
    return false;
  }
  if (!mainWindow || mainWindow.isDestroyed()) {
    if (!app.isReady()) {
      pendingDeepLink = candidate;
      return true;
    }
    createWindow();
  }
  loadingPageActive = false;
  mainWindow.loadURL(targetUrl);
  mainWindow.show();
  mainWindow.focus();
  return true;
}

function handleStackosDeepLink(candidate) {
  if (!app.isReady()) {
    pendingDeepLink = candidate;
    return true;
  }
  return loadStackosDeepLink(candidate);
}

let lastLoadingProgress = 0;
let startupProgressQueue = Promise.resolve();
let loadingPageActive = false;
let splashLogoDataUri = null;

function getSplashLogo() {
  if (splashLogoDataUri === null) {
    try {
      const buffer = fs.readFileSync(path.join(__dirname, "stackos-splash.png"));
      splashLogoDataUri = `data:image/png;base64,${buffer.toString("base64")}`;
    } catch {
      splashLogoDataUri = "";
    }
  }
  return splashLogoDataUri;
}

// Before the service starts, include the same local artwork the console bundles.
function launchDocument(content, loading = false) {
  let artwork = "";
  let recoveryLogo = "";
  if (loading) {
    try {
      artwork = fs.readFileSync(path.join(__dirname, "launch.css"), "utf8");
    } catch {
      // A missing presentation asset must not interrupt service startup.
      artwork = ".launch-mark { display: none; } .track { height: 4px; background: var(--track); } .fill { height: 100%; background: var(--orange); }";
    }
  } else {
    const logo = getSplashLogo();
    recoveryLogo = logo ? `<img src="${logo}" alt="StackOS" width="45" height="45">` : "<strong>StackOS</strong>";
  }
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>StackOS</title>
  <style>
    :root {
      color-scheme: light dark;
      --bg: #f6f6f6;
      --panel: #fff;
      --soft: #f6f6f6;
      --text: #20211b;
      --muted: #5f605a;
      --track: #dcdcd8;
      --orange: #f26435;
      --focus: #bd4416;
    }
    @media (prefers-color-scheme: dark) {
      :root {
        --bg: #121310;
        --panel: #1e1f1c;
        --soft: #282a26;
        --text: #f7f7f0;
        --muted: #b9bab2;
        --track: #484a42;
        --orange: #ff794a;
        --focus: #ff9467;
      }
    }
    * { box-sizing: border-box; margin: 0; min-width: 0; }
    body {
      background: var(--bg);
      color: var(--text);
      font: 14px/1.5 "Inter Variable", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      -webkit-font-smoothing: antialiased;
    }
    main {
      min-height: 100dvh;
      display: grid;
      grid-template-columns: minmax(0, 548px);
      place-content: center;
      padding: clamp(12px, 2vw, 32px);
    }
    .panel {
      display: grid;
      gap: 23px;
      padding: clamp(24px, 3vw, 46px);
      background: var(--panel);
      border-radius: 20px;
      overflow-wrap: anywhere;
    }
    h1 {
      font-size: clamp(24px, 2.5vw, 32px);
      line-height: 1.18;
      letter-spacing: -.034em;
      font-weight: 565;
    }
    h2 { font-size: 15px; font-weight: 560; margin-bottom: 6px; }
    p { color: var(--muted); }
    .fill {
      transform-origin: left;
      animation: reveal 180ms ease-out;
    }
    @keyframes reveal { from { transform: scaleX(var(--start)); } }
    summary {
      cursor: pointer;
      font-size: 13px;
      padding-block: 6px;
      border-radius: 6px;
    }
    summary:hover { color: var(--focus); }
    summary:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
    pre {
      margin-top: 10px;
      padding: 15px;
      background: var(--soft);
      border-radius: 13px;
      white-space: pre-wrap;
      font: 12px/1.55 "SF Mono", Menlo, Consolas, monospace;
    }
    @media (prefers-reduced-motion: reduce) {
      .fill { animation: none; }
    }
    ${artwork}
  </style>
</head>
<body>
  <main${loading ? ' class="launch-screen launch-arrival"' : ""}>
    <section class="panel${loading ? " launch-content" : ""}" aria-label="StackOS">
      ${recoveryLogo}
      ${content}
    </section>
  </main>
</body>
</html>`;
}

function loadingHtml({ phase, progress, from = 0 }) {
  const clamp = (value) => Math.max(0, Math.min(100, Number(value) || 0));
  const target = Math.max(5, clamp(progress));
  const safePhase = escapeHtml(phase);
  return launchDocument(`
    <div class="launch-mark" aria-hidden="true">
      <i class="launch-stone"></i><i class="launch-stone"></i><i class="launch-stone"></i><i class="launch-stone"></i><i class="launch-stone"></i>
    </div>
    <h1>StackOS</h1>
    <p class="launch-phase" data-loading-phase aria-live="polite" role="status">${safePhase}</p>
    <div class="track launch-track" data-loading-track role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${target}" aria-label="${safePhase}">
      <div class="fill" data-loading-fill style="width:${target}%;--start:${Math.min(1, clamp(from) / target)}"></div>
    </div>
  `, true);
}
async function updateLoadingPage(phase, progress) {
  if (!loadingPageActive || !mainWindow || mainWindow.isDestroyed()) {
    return false;
  }
  try {
    return await mainWindow.webContents.executeJavaScript(
      `(() => {
        const phase = ${JSON.stringify(phase)};
        const progress = ${JSON.stringify(progress)};
        const phaseEl = document.querySelector("[data-loading-phase]");
        const trackEl = document.querySelector("[data-loading-track]");
        const fillEl = document.querySelector("[data-loading-fill]");
        if (!phaseEl || !trackEl || !fillEl) {
          return false;
        }
        phaseEl.textContent = phase;
        trackEl.setAttribute("aria-valuenow", String(Math.round(progress)));
        trackEl.setAttribute("aria-label", phase);
        fillEl.style.width = progress + "%";
        return true;
      })()`,
      true
    );
  } catch (_error) {
    loadingPageActive = false;
    return false;
  }
}

async function loadLoading(phase, progress) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    return;
  }
  const target = Math.max(5, Math.min(100, Number(progress) || 5));
  const from = target >= lastLoadingProgress ? lastLoadingProgress : 0;
  lastLoadingProgress = target;
  if (await updateLoadingPage(phase, target)) {
    return;
  }
  await mainWindow.loadURL(
    `data:text/html;charset=utf-8,${encodeURIComponent(loadingHtml({ phase, progress: target, from }))}`
  );
  loadingPageActive = true;
}

function showStartupProgress(update, fallbackProgress = 5) {
  startupProgressQueue = startupProgressQueue
    .catch(() => {})
    .then(async () => {
      const phase = typeof update === "string" ? update : update && update.phase;
      const requestedProgress =
        typeof update === "string" ? fallbackProgress : update && update.progress;
      const progress = Math.max(lastLoadingProgress, Number(requestedProgress) || fallbackProgress);
      await loadLoading(phase || "Starting StackOS...", progress);
    });
  return startupProgressQueue;
}

function failureHtml(title, { summary, repair, details }) {
  return launchDocument(`
    <h1>${escapeHtml(title)}</h1>
    <div>
      <h2>What happened</h2>
      <p role="alert">${escapeHtml(summary)}</p>
    </div>
    <div>
      <h2>What to do</h2>
      <p>${escapeHtml(repair)}</p>
    </div>
    <details>
      <summary>Technical details</summary>
      <pre>${escapeHtml(details)}</pre>
    </details>
  `);
}

function payloadText(payload, key) {
  const value = payload && typeof payload === "object" ? payload[key] : null;
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function sanitizeSummaryText(raw) {
  if (typeof raw !== "string" || !raw.trim()) {
    return null;
  }
  const lines = raw
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .filter(
      (line) =>
        !line.startsWith("{") &&
        !line.startsWith("[") &&
        !/^[A-Za-z_][A-Za-z0-9_]*\s*(?:=|=>)/.test(line)
    );
  if (!lines.length) {
    return null;
  }
  const cleaned = lines[0]
    .replace(/;\s*log=\S+/gi, "")
    .replace(/(?:\/Users|\/home|\/private|\/var|\/tmp|\/Applications|~\/)\S*/g, "<local-path>")
    .replace(
      /\b[A-Za-z_][A-Za-z0-9_]*(?:TOKEN|SECRET|KEY|PASSWORD|AUTH)[A-Za-z0-9_]*=\S+/gi,
      "<redacted>"
    )
    .trim();
  return cleaned || null;
}

function commandError(result) {
  if (!result || typeof result !== "object" || result.ok === true) {
    return null;
  }
  return (
    sanitizeSummaryText(payloadText(result, "stderr")) ||
    sanitizeSummaryText(payloadText(result, "error")) ||
    sanitizeSummaryText(payloadText(result, "stdout"))
  );
}

function failureCopy(title, payload) {
  if (!payload || typeof payload !== "object") {
    return {
      summary: typeof payload === "string" && payload.trim() ? payload.trim() : title,
      repair: "Try Install or Repair from the StackOS menu. If it fails again, open the daemon log from the Service menu."
    };
  }

  const phase = payloadText(payload, "phase");
  if (phase === "external-registration" || phase === "install" || phase === "prepared-launchd-repair") {
    const result = phase === "external-registration"
      ? payload.externalRepair
      : payload.install || payload.externalRepair?.install;
    const output = payloadText(result, "stdout") || "";
    // CLI output includes nonblocking review notices. Name only explicit failures.
    const hosts = ["Antigravity", "Grok Build"].filter((name) =>
      output.includes(`${name} MCP is connected, but its StackOS skill could not be installed.`)
    );
    if (hosts.length) {
      return {
        summary: `StackOS couldn’t update its skill for ${hosts.join(" and ")}.`,
        repair: "Review any custom files and check that StackOS can write to the skill folder. Then choose Service > Open StackOS to retry."
      };
    }
    if (phase === "external-registration") {
      return {
        summary: "StackOS couldn’t refresh your AI tool connections.",
        repair: "Choose Service > Run Doctor to identify the affected connection. Once you resolve the issue, choose Service > Open StackOS to retry."
      };
    }
  }
  const installError = commandError(payload.install || payload.externalRepair?.install);
  const startError = commandError(
    payload.finishUpgrade ||
      payload.start ||
      payload.restart ||
      payload.externalRepair?.restart ||
      (Array.isArray(payload.args) ? payload : null)
  );
  const doctorError = commandError(payload.doctor);
  const readinessRepair =
    payload.readiness && typeof payload.readiness === "object"
      ? payloadText(payload.readiness, "repair")
      : null;
  const upgradeInfo =
    typeof service.extractUpgradeFailureInfo === "function"
      ? service.extractUpgradeFailureInfo(payload)
      : null;
  const lateRecoverable =
    typeof service.isLateReadinessRecoverable === "function" &&
    service.isLateReadinessRecoverable(payload);

  if (phase === "restart" || phase === "prepared-launchd-restart" || phase === "health") {
    if (upgradeInfo && upgradeInfo.isPartialHold) {
      return {
        summary:
          startError ||
          "StackOS started, but some managed tasks remain held after the upgrade.",
        repair: upgradeInfo.upgradeId
          ? `Inspect held task checkpoints with Service > Run Doctor, then run 'stackos finish-upgrade --upgrade-id ${upgradeInfo.upgradeId}' after resolving them.`
          : readinessRepair ||
            "Inspect held task checkpoints with Service > Run Doctor before continuing."
      };
    }
    if (upgradeInfo && upgradeInfo.isImmediateCrash) {
      return {
        summary:
          startError || "The local StackOS service exited before becoming ready.",
        repair:
          "Open the daemon log from the Service menu to inspect the startup error, then choose Service > Install or Repair."
      };
    }
    if (payload.lateReadinessExpired === true) {
      return {
        summary:
          startError || "The local StackOS service did not become ready within 5 minutes.",
        repair:
          upgradeInfo && upgradeInfo.upgradeId
            ? `Automatic background recovery has stopped waiting. Open the daemon log from the Service menu, choose Service > Open StackOS once the service is healthy, or run 'stackos finish-upgrade --upgrade-id ${upgradeInfo.upgradeId}'.`
            : "Automatic background recovery has stopped waiting. Open the daemon log from the Service menu, then choose Service > Open StackOS or Service > Install or Repair to retry."
      };
    }
    if (lateRecoverable) {
      const upgradeNote =
        upgradeInfo && upgradeInfo.upgradeId ? ` (${upgradeInfo.upgradeId})` : "";
      return {
        summary:
          startError ||
          "StackOS installed or repaired successfully, but the local service is taking longer than expected to become ready.",
        repair: `StackOS is still waiting for the local service in the background and will finish setup${upgradeNote} and open automatically once ready. You can also choose Service > Open StackOS to retry now, or open the daemon log from the Service menu.`
      };
    }
    return {
      summary: startError || "StackOS installed or repaired successfully, but the local service did not restart.",
      repair:
        readinessRepair ||
        "Use Service > Install or Repair once more. If the service was wedged, quit StackOS and reopen it after the repair finishes."
    };
  }
  if (phase === "install") {
    return {
      summary: installError || "StackOS could not finish installing the local runtime.",
      repair:
        readinessRepair ||
        "Make sure the app is in /Applications, then use Service > Install or Repair again."
    };
  }
  if (phase === "doctor") {
    return {
      summary: doctorError || "StackOS started, but doctor found a setup issue.",
      repair:
        readinessRepair ||
        "Open Service > Run Doctor for details, then use the Connections page to finish provider setup if needed."
    };
  }

  if (upgradeInfo && upgradeInfo.isImmediateCrash) {
    return {
      summary: startError || "The local StackOS service exited before becoming ready.",
      repair:
        "Open the daemon log from the Service menu to inspect the startup error, then choose Service > Install or Repair."
    };
  }
  if (payload.lateReadinessExpired === true) {
    return {
      summary:
        startError || "The local StackOS service did not become ready within 5 minutes.",
      repair:
        upgradeInfo && upgradeInfo.upgradeId
          ? `Automatic background recovery has stopped waiting. Open the daemon log from the Service menu, choose Service > Open StackOS once the service is healthy, or run 'stackos finish-upgrade --upgrade-id ${upgradeInfo.upgradeId}'.`
          : "Automatic background recovery has stopped waiting. Open the daemon log from the Service menu, then choose Service > Open StackOS or Service > Install or Repair to retry."
    };
  }
  if (lateRecoverable) {
    return {
      summary:
        startError || "The local StackOS service is taking longer than expected to become ready.",
      repair:
        "StackOS is still waiting for the local service in the background and will open automatically once ready. You can also choose Service > Open StackOS to retry now, or open the daemon log from the Service menu."
    };
  }

  return {
    summary: startError || installError || doctorError || "StackOS could not finish preparing the local service.",
    repair:
      readinessRepair ||
      "Try Service > Restart Service, then Service > Run Doctor. If it fails again, open the daemon log from the Service menu."
  };
}

async function loadFailure(title, payload) {
  const details = typeof payload === "string" ? payload : JSON.stringify(payload, null, 2);
  const copy = failureCopy(title, payload);
  loadingPageActive = false;
  await mainWindow.loadURL(
    `data:text/html;charset=utf-8,${encodeURIComponent(
      failureHtml(title, {
        summary: copy.summary,
        repair: copy.repair,
        details
      })
    )}`
  );
}

function cancelLateReadinessRecovery() {
  if (lateReadinessTimer !== null) {
    clearTimeout(lateReadinessTimer);
    lateReadinessTimer = null;
  }
  if (lateReadinessAbort !== null) {
    lateReadinessAbort.abort();
    lateReadinessAbort = null;
  }
}

async function completeWorkspaceOpen(
  generation,
  { showProgress = true, prepareBrowser = true, optionalHostsPending = false } = {}
) {
  if (
    generation !== startupGeneration ||
    lateReadinessQuitting ||
    !mainWindow ||
    mainWindow.isDestroyed()
  ) {
    return false;
  }
  if (prepareBrowser) {
    void service.prepareBrowserRuntime();
  }
  if (availabilityController) {
    availabilityController.start();
  }
  if (showProgress) {
    await showStartupProgress("Opening your workspace...", 94);
  }
  if (
    generation !== startupGeneration ||
    lateReadinessQuitting ||
    !mainWindow ||
    mainWindow.isDestroyed()
  ) {
    return false;
  }
  loadingPageActive = false;
  await mainWindow.loadURL(service.DAEMON_URL);
  if (
    generation !== startupGeneration ||
    lateReadinessQuitting ||
    !mainWindow ||
    mainWindow.isDestroyed()
  ) {
    return false;
  }
  if (optionalHostsPending) {
    void service.connectOptionalHosts();
  }
  if (pendingDeepLink) {
    const candidate = pendingDeepLink;
    pendingDeepLink = null;
    loadStackosDeepLink(candidate);
  }
  return true;
}

function scheduleLateReadinessRecovery(
  failurePayload,
  generation,
  forceInstall = false,
  payloadInfo = null,
  failureTitle = "StackOS install or repair failed"
) {
  if (
    generation !== startupGeneration ||
    lateReadinessQuitting ||
    typeof service.isLateReadinessRecoverable !== "function" ||
    typeof service.recoverLateReadiness !== "function" ||
    !service.isLateReadinessRecoverable(failurePayload)
  ) {
    return;
  }
  const deadline = Date.now() + LATE_READINESS_MAX_WAIT_MS;
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  lateReadinessAbort = controller;
  let inFlight = false;
  const isCurrent = () =>
    Boolean(
      (!controller || !controller.signal.aborted) &&
        generation === startupGeneration &&
        !lateReadinessQuitting &&
        mainWindow &&
        !mainWindow.isDestroyed()
    );

  const scheduleNext = () => {
    if (!isCurrent()) {
      return;
    }
    lateReadinessTimer = setTimeout(async () => {
      lateReadinessTimer = null;
      if (!isCurrent()) {
        return;
      }
      if (inFlight) {
        if (Date.now() < deadline) {
          scheduleNext();
        }
        return;
      }
      inFlight = true;
      let recovered;
      try {
        recovered = await service.recoverLateReadiness({
          failurePayload,
          version: app.getVersion(),
          userDataPath: app.getPath("userData"),
          payloadInfo,
          runDoctor: forceInstall,
          signal: controller ? controller.signal : null,
          isCurrent
        });
      } catch (error) {
        recovered = {
          ...failurePayload,
          ok: false,
          pending: false,
          error: error && error.message ? error.message : String(error)
        };
      } finally {
        inFlight = false;
      }

      if (!isCurrent() || (recovered && recovered.cancelled)) {
        return;
      }
      if (recovered && recovered.ok) {
        if (lateReadinessAbort === controller) {
          lateReadinessAbort = null;
        }
        await completeWorkspaceOpen(generation, {
          showProgress: false,
          optionalHostsPending: failurePayload.optionalHostsPending
        });
        return;
      }
      if (recovered && recovered.pending) {
        if (Date.now() < deadline) {
          scheduleNext();
          return;
        }
        if (lateReadinessAbort === controller) {
          lateReadinessAbort = null;
        }
        await loadFailure(failureTitle, {
          ...failurePayload,
          lateReadinessExpired: true
        });
        return;
      }
      if (lateReadinessAbort === controller) {
        lateReadinessAbort = null;
      }
      await loadFailure(failureTitle, recovered || failurePayload);
    }, LATE_READINESS_POLL_MS);
    lateReadinessTimer?.unref?.();
  };

  scheduleNext();
}

async function prepareAndLoadStackOS({ forceInstall = false, outcomeRef = null } = {}) {
  const generation = ++startupGeneration;
  cancelLateReadinessRecovery();
  if (!loadingPageActive) {
    lastLoadingProgress = 0;
  }
  startupProgressQueue = Promise.resolve();
  await showStartupProgress(forceInstall ? "Repairing StackOS..." : "Checking your setup...", 8);
  if (generation !== startupGeneration || lateReadinessQuitting) {
    if (outcomeRef) outcomeRef.result = { ok: false, cancelled: true };
    return;
  }
  const payloadInfo = service.readPackagedBuildInfo();
  const install = await service.prepareInstalledVersion({
    version: app.getVersion(),
    userDataPath: app.getPath("userData"),
    payloadInfo,
    force: forceInstall,
    runDoctor: forceInstall,
    deferOptionalHosts: !forceInstall,
    repairPreparedInstallBeforeReady: true,
    onProgress: showStartupProgress
  });
  if (generation !== startupGeneration || lateReadinessQuitting) {
    if (outcomeRef) outcomeRef.result = { ok: false, cancelled: true };
    return;
  }
  if (!install.ok) {
    if (outcomeRef) outcomeRef.result = install;
    await loadFailure("StackOS install or repair failed", install);
    scheduleLateReadinessRecovery(
      install,
      generation,
      forceInstall,
      payloadInfo,
      "StackOS install or repair failed"
    );
    return;
  }

  const ready = {
    ...await service.ensureDaemonReady({ onProgress: showStartupProgress }),
    optionalHostsPending: install.optionalHostsPending
  };
  if (generation !== startupGeneration || lateReadinessQuitting) {
    if (outcomeRef) outcomeRef.result = { ok: false, cancelled: true };
    return;
  }
  if (!ready.ok) {
    if (outcomeRef) outcomeRef.result = ready;
    await loadFailure("StackOS service is not ready", ready);
    scheduleLateReadinessRecovery(
      ready,
      generation,
      false,
      payloadInfo,
      "StackOS service is not ready"
    );
    return;
  }
  void service.prepareBrowserRuntime();
  const opened = await completeWorkspaceOpen(generation, {
    showProgress: true,
    optionalHostsPending: install.optionalHostsPending,
    prepareBrowser: false
  });
  if (outcomeRef) {
    outcomeRef.result = opened
      ? { ...install, ok: true, health: ready.health }
      : { ok: false, cancelled: true };
  }
}

function windowBackground() {
  return nativeTheme.shouldUseDarkColors ? "#121310" : "#f6f6f6";
}

function registerThemeIpc() {
  // The console owns the preference. Cache just its value so the native frame
  // and splash can match before the daemon serves the first page.
  const cache = path.join(app.getPath("userData"), "window-theme");
  const valid = (value) => ["light", "dark", "system"].includes(value);
  try {
    const saved = fs.readFileSync(cache, "utf8");
    if (valid(saved)) nativeTheme.themeSource = saved;
  } catch {
    // First launch and unreadable preferences follow the system.
  }
  nativeTheme.on("updated", () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.setBackgroundColor(windowBackground());
  });
  ipcMain.handle("stackos:set-theme", (event, source) => {
    if (!valid(source) || !mainWindow || mainWindow.isDestroyed() ||
        event.sender !== mainWindow.webContents || !event.senderFrame ||
        event.senderFrame !== mainWindow.webContents.mainFrame ||
        new URL(event.senderFrame.url).origin !== new URL(service.DAEMON_URL).origin) return false;
    if (nativeTheme.themeSource !== source) {
      nativeTheme.themeSource = source;
      try {
        fs.writeFileSync(cache, source, { mode: 0o600 });
      } catch {
        // A read-only profile can still change the current window.
      }
    }
    return true;
  });
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    title: "StackOS",
    backgroundColor: windowBackground(),
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true
    }
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isStackosUrl(url)) {
      return { action: "allow" };
    }
    openExternalUrl(url);
    return { action: "deny" };
  });

  mainWindow.webContents.on("will-navigate", (event, url) => {
    if (!isStackosUrl(url)) {
      event.preventDefault();
      openExternalUrl(url);
    }
  });

  loadingPageActive = false;
  lastLoadingProgress = 0;
  void loadLoading("Getting things ready...", 10);
  return mainWindow;
}

async function showCommandResult(title, result) {
  const readiness = result && typeof result === "object" ? result.readiness : null;
  const health = result && typeof result === "object" ? result.health : null;
  let copy;
  if (title === "Doctor" && readiness?.status === "needs-repair" && result.parsed?.installation?.ok &&
      result.parsed.checks?.browser_runtime_ready === false && result.parsed.info?.browser_runtime?.repair) {
    copy = {
      type: "warning",
      message: "StackOS is ready, but browser setup is incomplete",
      detail: result.parsed.info.browser_runtime.repair
    };
  } else if (!result || result.ok === false) {
    const failure = failureCopy(title, result);
    copy = {
      type: "error",
      message: failure.summary,
      detail: failure.repair
    };
  } else if (readiness && readiness.ok === false) {
    copy = {
      type: "error",
      message: "Doctor found setup issues",
      detail: readiness.repair || "Use Service > Install or Repair, then run Doctor again."
    };
  } else if (title === "Doctor") {
    copy = {
      type: "info",
      message: "Doctor passed",
      detail: "StackOS local setup is ready."
    };
  } else if (health && health.ok === false) {
    copy = {
      type: "error",
      message: "Service restarted, but health is not ready",
      detail: "Run Doctor from the Service menu, then use Install or Repair if needed."
    };
  } else {
    copy = {
      type: "info",
      message: `${title} complete`,
      detail: "StackOS completed the service action."
    };
  }
  await dialog.showMessageBox(mainWindow, {
    type: copy.type,
    title: copy.message,
    message: copy.message,
    detail: copy.detail
  });
}

function updateVersionFrom(result) {
  const info =
    result && typeof result === "object"
      ? result.updateInfo || (result.state && result.state.updateInfo)
      : null;
  if (!info || typeof info !== "object") {
    return null;
  }
  return typeof info.version === "string" && info.version ? `v${info.version}` : null;
}

function updateFailureReason(result) {
  if (!result || typeof result !== "object") {
    return "StackOS could not complete the update action.";
  }
  return (
    result.reason ||
    result.lastError ||
    (result.state && (result.state.reason || result.state.lastError)) ||
    "StackOS could not complete the update action."
  );
}

function updateResultCopy(action, result) {
  const state = result && typeof result === "object" ? result.state || result : null;
  const status = state && typeof state === "object" ? state.status : null;
  const version = updateVersionFrom(result);

  if (!result || result.ok === false) {
    return {
      type: "error",
      message:
        action === "download"
          ? "Couldn’t download the update"
          : action === "install"
            ? "Update is not ready to install"
            : "Couldn’t check for updates",
      detail: updateFailureReason(result)
    };
  }

  if (action === "check") {
    if (status === "available") {
      return {
        type: "info",
        message: "Update available",
        detail: `${version || "A new StackOS version"} is available. Use the in-app update prompt or choose Updates > Download Update.`
      };
    }
    if (status === "not-available") {
      return {
        type: "info",
        message: "StackOS is up to date",
        detail: "No newer desktop update is available from the configured channel."
      };
    }
    if (status === "disabled") {
      return {
        type: "info",
        message: "Desktop updates are disabled",
        detail: updateFailureReason(result)
      };
    }
  }

  if (action === "download") {
    if (status === "downloaded") {
      return {
        type: "info",
        message: "Update ready to install",
        detail: `${version || "The update"} is ready. Use the in-app update prompt or choose Updates > Install Downloaded Update to restart into the new app.`
      };
    }
    return {
      type: "info",
      message: "Downloading update",
      detail: "StackOS started downloading the desktop update."
    };
  }

  return {
    type: "info",
    message: "Update action complete",
    detail: "StackOS finished the update action."
  };
}

async function showUpdateResult(action, result) {
  const copy = updateResultCopy(action, result);
  await dialog.showMessageBox(mainWindow, {
    type: copy.type,
    title: copy.message,
    message: copy.message,
    detail: copy.detail
  });
}

function createMenu() {
  const template = buildApplicationMenuTemplate({
    appLabel: "StackOS",
    onOpenStackOS: () => prepareAndLoadStackOS(),
    onInstallOrRepair: async () => {
      await prepareAndLoadStackOS({ forceInstall: true });
    },
    onRestartService: async () => {
      const generation = ++startupGeneration;
      cancelLateReadinessRecovery();
      const result = await service.restartDaemon();
      const restartReady = Boolean(result && result.ok && (!result.health || result.health.ok));
      const effectiveResult = restartReady
        ? result
        : {
            ...result,
            ok: false,
            phase: result && result.ok ? "health" : null
          };
      if (!restartReady && generation === startupGeneration && !lateReadinessQuitting) {
        scheduleLateReadinessRecovery(
          effectiveResult,
          generation,
          false,
          service.readPackagedBuildInfo(),
          "StackOS service is not ready"
        );
      }
      await showCommandResult("Restart Service", effectiveResult);
      if (restartReady && generation === startupGeneration && !lateReadinessQuitting) {
        await prepareAndLoadStackOS();
      }
    },
    onRunDoctor: async () => {
      await showCommandResult("Doctor", await service.runDoctor());
    },
    onOpenDaemonLog: () => {
      shell.openPath(service.daemonLogPath());
    },
    onOpenGettingStarted: () => {
      openExternalUrl(GETTING_STARTED_URL);
    },
    onCheckForUpdates: async () => {
      await showUpdateResult("check", await updateController.checkForUpdates());
    },
    onDownloadUpdate: async () => {
      await showUpdateResult("download", await updateController.downloadUpdate());
    },
    onInstallUpdate: async () => {
      const result = await updateController.quitAndInstall();
      if (!result.ok) {
        showUpdateResult("install", result);
      }
    }
  });
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function registerIpc() {
  registerThemeIpc();
  publishTaskNotice = registerNotificationIpc({
    ipcMain, controller: notificationController, getWindow: () => mainWindow,
    trustedUrl: service.DAEMON_URL
  });
  registerBackupIpc({
    ipcMain,
    controller: createBackupController({
      dialog, safeStorage, service, shell,
      getWindow: () => mainWindow,
      userData: app.getPath("userData")
    }),
    getWindow: () => mainWindow,
    trustedUrl: service.DAEMON_URL
  });
  ipcMain.handle("stackos:status", async () => ({
    health: await service.checkHealth(),
    command: service.resolveStackosCommand(),
    payload: service.readPackagedBuildInfo(),
    notifications: notificationController ? notificationController.state : null
  }));
  ipcMain.handle("stackos:install-or-repair", async () => {
    const outcomeRef = { result: { ok: false, cancelled: true } };
    await prepareAndLoadStackOS({ forceInstall: true, outcomeRef });
    return outcomeRef.result;
  });
  ipcMain.handle("stackos:restart-service", async () => {
    const generation = ++startupGeneration;
    cancelLateReadinessRecovery();
    const result = await service.restartDaemon();
    const restartReady = Boolean(result && result.ok && (!result.health || result.health.ok));
    if (!restartReady && generation === startupGeneration && !lateReadinessQuitting) {
      scheduleLateReadinessRecovery(
        {
          ...result,
          ok: false,
          phase: result && result.ok ? "health" : null
        },
        generation,
        false,
        service.readPackagedBuildInfo(),
        "StackOS service is not ready"
      );
    }
    return result;
  });
  ipcMain.handle("stackos:doctor", async () => service.runDoctor());
  ipcMain.handle("stackos:mcp-host-status", async (_event, options) => service.inspectMcpHosts(options));
  ipcMain.handle("stackos:updates:state", async () => updateController.state);
  ipcMain.handle("stackos:updates:check", async () => updateController.checkForUpdates());
  ipcMain.handle("stackos:updates:download", async () => updateController.downloadUpdate());
  ipcMain.handle("stackos:updates:install", async () => updateController.quitAndInstall());
}

async function startNotifications() {
  if (!notificationController) {
    return;
  }
  const result = await notificationController.start();
  if (!result.ok && result.reason !== "notifications are not supported") {
    console.warn("StackOS notifications did not start:", result.error || result.reason);
  }
}

app.on("open-url", (event, url) => {
  event.preventDefault();
  handleStackosDeepLink(url);
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    createWindow();
    if (pendingDeepLink) {
      const candidate = pendingDeepLink;
      pendingDeepLink = null;
      loadStackosDeepLink(candidate);
    } else {
      prepareAndLoadStackOS();
    }
  }
});

app.on("before-quit", () => {
  lateReadinessQuitting = true;
  startupGeneration += 1;
  cancelLateReadinessRecovery();
  if (notificationController) {
    notificationController.stop();
  }
});

app.whenReady().then(async () => {
  app.setName("StackOS");
  if (process.platform === "darwin") {
    try {
      // A same-version upgrade can leave an older tile in the running Dock.
      app.dock?.setIcon(path.join(__dirname, "stackos-splash.png"));
    } catch {
      // Keep the bundle icon if the Dock or packaged artwork is unavailable.
    }
  }
  service.setPackagedRuntime(app.isPackaged);
  availabilityController = createAvailabilityController({ app, powerMonitor, service });
  app.setAsDefaultProtocolClient("stackos");
  updateController = createUpdateController();
  notificationController = createNotificationController({
    service,
    Notification,
    onNotice: (notice) => publishTaskNotice?.(notice),
    openDeepLink: handleStackosDeepLink,
    userDataPath: app.getPath("userData")
  });
  registerIpc();
  createMenu();
  createWindow();
  await prepareAndLoadStackOS();
  await startNotifications();
});
