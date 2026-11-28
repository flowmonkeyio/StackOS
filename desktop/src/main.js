"use strict";

const { app, BrowserWindow, dialog, ipcMain, Menu, Notification, powerMonitor, safeStorage, shell } = require("electron");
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

let mainWindow = null;
let updateController = null;
let notificationController = null;
let publishTaskNotice = null;
let availabilityController = null;
let pendingDeepLink = null;

function escapeHtml(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function isStackosUrl(candidate) {
  return service.isAppUrl(candidate);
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
  const targetUrl = resolveStackosDeepLink(candidate, service.APP_URL);
  if (!targetUrl) {
    return false;
  }
  if (!mainWindow || mainWindow.isDestroyed()) {
    if (!app.isReady()) {
      pendingDeepLink = candidate;
      return true;
    }
    createWindow().then(() => loadStackosDeepLink(candidate)).catch(reportStartupFailure);
    return true;
  }
  loadMainWindowUrl(targetUrl).catch(reportStartupFailure);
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

function loadingHtml({ phase, progress, from = 0 }) {
  const clamp = (value) => Math.max(0, Math.min(100, Number(value) || 0));
  const target = Math.max(5, clamp(progress));
  const safePhase = escapeHtml(phase);
  const logo = getSplashLogo();
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>StackOS</title>
  <style>
    :root {
      --bg: #0b0b0e;
      --surface: #151519;
      --ink: #fafafa;
      --fg: #d4d4d8;
      --muted: #92929c;
      --track: #2a2a30;
      --brand: #a3e635;
    }
    * { box-sizing: border-box; }
    html, body { height: 100%; }
    body {
      margin: 0;
      font-family: "Inter Variable", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      color: var(--fg);
      background: var(--bg);
      -webkit-font-smoothing: antialiased;
    }
    main {
      align-items: center;
      display: flex;
      min-height: 100vh;
      justify-content: center;
      padding: 32px;
    }
    .panel {
      width: 100%;
      max-width: 380px;
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 14px;
      background: var(--surface);
      padding: 28px;
      text-align: left;
      box-shadow: 0 24px 70px rgba(0, 0, 0, 0.34);
      animation: fade 180ms ease-out both;
    }
    .logo {
      width: 64px;
      height: 64px;
      display: block;
      margin: 0 0 18px;
      filter: drop-shadow(0 8px 20px rgba(0, 0, 0, 0.28));
    }
    .brand {
      color: var(--ink);
      font-size: 22px;
      font-weight: 600;
      letter-spacing: -0.011em;
      margin: 0 0 4px;
    }
    .tagline {
      color: var(--muted);
      font-size: 13px;
      margin: 0 0 28px;
    }
    .phase {
      font-size: 13px;
      font-weight: 500;
      margin: 0 0 10px;
    }
    .track {
      position: relative;
      overflow: hidden;
      width: 100%;
      height: 6px;
      border-radius: 999px;
      background: var(--track);
    }
    .fill {
      height: 100%;
      width: ${target}%;
      border-radius: inherit;
      background: var(--brand);
      transition: width 520ms cubic-bezier(0.22, 0.61, 0.36, 1);
    }
    .local-note {
      color: var(--muted);
      font-size: 11px;
      line-height: 16px;
      margin: 14px 0 0;
    }
    @keyframes fade {
      from { opacity: 0; }
      to { opacity: 1; }
    }
    @media (prefers-reduced-motion: reduce) {
      .panel, .phase { animation: none !important; }
      .fill { transition: none !important; }
    }
  </style>
</head>
<body>
  <main>
    <section class="panel" aria-label="StackOS is starting">
      ${logo ? `<img class="logo" src="${logo}" alt="" aria-hidden="true">` : ""}
      <h1 class="brand">StackOS</h1>
      <p class="tagline">Local runtime for connected agents</p>
      <p class="phase" data-loading-phase aria-live="polite">${safePhase}</p>
      <div class="track" data-loading-track role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${target}" aria-label="${safePhase}">
        <div class="fill" data-loading-fill></div>
      </div>
      <p class="local-note">Projects and credentials stay on this machine.</p>
    </section>
  </main>
</body>
</html>`;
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
    .catch(reportStartupFailure)
    .then(async () => {
      const phase = typeof update === "string" ? update : update && update.phase;
      const requestedProgress =
        typeof update === "string" ? fallbackProgress : update && update.progress;
      const progress = Math.max(lastLoadingProgress, Number(requestedProgress) || fallbackProgress);
      await loadLoading(phase || "Starting StackOS...", progress);
    });
  return startupProgressQueue;
}

function loadMainWindowUrl(url) {
  // Drain progress before leaving the splash, and retain this navigation in the
  // same queue for a pending deep link or another startup navigation.
  startupProgressQueue = startupProgressQueue.then(async () => {
    loadingPageActive = false;
    await mainWindow.loadURL(url);
  });
  return startupProgressQueue;
}

function failureHtml(title, { summary, repair, details }) {
  return `<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>StackOS</title>
  <style>
    body {
      margin: 0;
      font-family: "Inter Variable", "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      background: #0b0b0e;
      color: #d4d4d8;
      -webkit-font-smoothing: antialiased;
    }
    main {
      max-width: 720px;
      margin: 10vh auto;
      padding: 0 32px;
    }
    h1 {
      color: #fafafa;
      font-size: 26px;
      font-weight: 600;
      letter-spacing: -0.011em;
      margin: 0 0 16px;
    }
    p {
      color: #b4b4bd;
      line-height: 1.55;
      margin: 0 0 16px;
    }
    .summary {
      background: #1a1a20;
      border: 1px solid #2a2a30;
      border-radius: 10px;
      padding: 20px;
      margin-bottom: 16px;
    }
    .label {
      color: #a3e635;
      font-size: 12px;
      font-weight: 600;
      letter-spacing: 0.05em;
      margin-bottom: 4px;
      text-transform: uppercase;
    }
    details {
      background: #151519;
      border: 1px solid #242429;
      border-radius: 10px;
      padding: 16px 20px;
    }
    summary {
      cursor: pointer;
      color: #d4d4d8;
      font-weight: 600;
    }
    pre {
      color: #9c9ca5;
      font-family: "SF Mono", Menlo, Consolas, monospace;
      font-size: 12px;
      line-height: 1.55;
      white-space: pre-wrap;
      margin: 16px 0 0;
      overflow: auto;
    }
  </style>
</head>
<body>
  <main>
    <h1>${escapeHtml(title)}</h1>
    <div class="summary">
      <div class="label">What happened</div>
      <p>${escapeHtml(summary)}</p>
      <div class="label">What to do</div>
      <p>${escapeHtml(repair)}</p>
    </div>
    <details>
      <summary>Technical details</summary>
      <pre>${escapeHtml(details)}</pre>
    </details>
  </main>
</body>
</html>`;
}

function payloadText(payload, key) {
  const value = payload && typeof payload === "object" ? payload[key] : null;
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function commandError(result) {
  if (!result || typeof result !== "object") {
    return null;
  }
  return payloadText(result, "stderr") || payloadText(result, "error") || payloadText(result, "stdout");
}

function failureCopy(title, payload) {
  if (service.SERVER_URL) {
    return {
      summary: "The selected StackOS server is unavailable or does not support user sign-in.",
      repair: "Check STACKOS_SERVER_URL and the selected server, then reopen StackOS."
    };
  }
  if (!payload || typeof payload !== "object") {
    return {
      summary: typeof payload === "string" && payload.trim() ? payload.trim() : title,
      repair: "Try Install or Repair from the StackOS menu. If it fails again, open the daemon log from the Service menu."
    };
  }

  const phase = payloadText(payload, "phase");
  const installError = commandError(payload.install);
  const startError = commandError(payload.start);
  const doctorError = commandError(payload.doctor);
  const readinessRepair =
    payload.readiness && typeof payload.readiness === "object"
      ? payloadText(payload.readiness, "repair")
      : null;

  if (phase === "restart") {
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
  await loadMainWindowUrl(
    `data:text/html;charset=utf-8,${encodeURIComponent(
      failureHtml(title, {
        summary: copy.summary,
        repair: copy.repair,
        details
      })
    )}`
  );
}

async function prepareAndLoadStackOS({ forceInstall = false } = {}) {
  if (service.SERVER_URL) {
    const runtime = await service.prepareConnectedRuntime({ onProgress: showStartupProgress });
    if (!runtime.ok) {
      await loadFailure("Selected StackOS runtime unavailable", "Check the private runtime environment and local service, then reopen StackOS.");
      return;
    }
    if (runtime.ok && !runtime.browsingOnly) {
      availabilityController.start();
    }
    await loadMainWindowUrl(service.APP_URL);
    if (pendingDeepLink) {
      const candidate = pendingDeepLink;
      pendingDeepLink = null;
      loadStackosDeepLink(candidate);
    }
    return;
  }
  if (!loadingPageActive) {
    lastLoadingProgress = 0;
  }
  startupProgressQueue = Promise.resolve();
  await showStartupProgress(forceInstall ? "Repairing StackOS..." : "Checking your setup...", 8);
  const install = await service.prepareInstalledVersion({
    version: app.getVersion(),
    userDataPath: app.getPath("userData"),
    payloadInfo: service.readPackagedBuildInfo(),
    force: forceInstall,
    runDoctor: forceInstall,
    repairPreparedInstallBeforeReady: true,
    onProgress: showStartupProgress
  });
  if (!install.ok) {
    await loadFailure("StackOS install or repair failed", install);
    return;
  }

  const ready = await service.ensureDaemonReady({
    onProgress: showStartupProgress
  });
  if (!ready.ok) {
    await loadFailure("StackOS service is not ready", ready);
    return;
  }

  availabilityController.start();

  await showStartupProgress("Opening your workspace...", 94);
  await loadMainWindowUrl(service.DAEMON_URL);
  if (pendingDeepLink) {
    const candidate = pendingDeepLink;
    pendingDeepLink = null;
    loadStackosDeepLink(candidate);
  }
}

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    title: "StackOS",
    backgroundColor: "#f7f7f8",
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

  const guardNavigation = (event, url) => {
    if (!isStackosUrl(url)) {
      event.preventDefault();
      openExternalUrl(url);
    }
  };
  mainWindow.webContents.on("will-navigate", guardNavigation);
  mainWindow.webContents.on("will-redirect", guardNavigation);

  loadingPageActive = false;
  lastLoadingProgress = 0;
  // Initial splash and later progress share one owner. Await it before startup
  // can navigate again; Electron rejects a load superseded while still pending.
  await showStartupProgress("Getting things ready...", 10);
  return mainWindow;
}

function reportStartupFailure(error) {
  console.error("StackOS startup navigation failed", error);
  dialog.showErrorBox("StackOS could not open its workspace",
    "Try reopening StackOS. If it fails again, run Service > Run Doctor.\n\n" +
    String(error && error.message || error));
}

async function showCommandResult(title, result) {
  const readiness = result && typeof result === "object" ? result.readiness : null;
  const health = result && typeof result === "object" ? result.health : null;
  let copy;
  if (!result || result.ok === false) {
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
      const result = await service.restartDaemon();
      await showCommandResult("Restart Service", result);
      if (result.ok) {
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
  // Online pages receive no local installation/credential/backup capabilities.
  if (service.SERVER_URL) return;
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
    const result = await service.installOrRepair();
    if (result.ok) {
      await prepareAndLoadStackOS({ forceInstall: true });
    }
    return result;
  });
  ipcMain.handle("stackos:restart-service", async () => service.restartDaemon());
  ipcMain.handle("stackos:doctor", async () => service.runDoctor());
  ipcMain.handle("stackos:mcp-host-status", async (_event, options) => service.inspectMcpHosts(options));
  ipcMain.handle("stackos:updates:state", async () => updateController.state);
  ipcMain.handle("stackos:updates:check", async () => updateController.checkForUpdates());
  ipcMain.handle("stackos:updates:download", async () => updateController.downloadUpdate());
  ipcMain.handle("stackos:updates:install", async () => updateController.quitAndInstall());
}

async function startNotifications() {
  if (service.SERVER_URL) return;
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

// Finite, same-origin account entry points. No renderer-supplied URL or token
// crosses this bridge, and server pages receive no local maintenance authority.
ipcMain.handle("stackos:open-account", async (event, flow) => {
  if (!service.SERVER_URL || !mainWindow || event.sender !== mainWindow.webContents ||
      event.senderFrame !== mainWindow.webContents.mainFrame || !service.isAppUrl(event.senderFrame.url) ||
      !["register", "recover"].includes(flow)) {
    throw new Error("Account browser navigation is unavailable.");
  }
  const target = new URL("/sign-in", service.SERVER_URL);
  target.searchParams.set("flow", flow);
  target.searchParams.set("client", "desktop");
  await shell.openExternal(target.toString());
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("activate", async () => {
  if (BrowserWindow.getAllWindows().length === 0) {
    try {
      await createWindow();
      if (pendingDeepLink) {
        const candidate = pendingDeepLink;
        pendingDeepLink = null;
        loadStackosDeepLink(candidate);
      } else {
        await prepareAndLoadStackOS();
      }
    } catch (error) {
      reportStartupFailure(error);
    }
  }
});

app.on("before-quit", () => {
  if (notificationController) {
    notificationController.stop();
  }
});

app.whenReady().then(async () => {
  app.setName("StackOS");
  service.setPackagedRuntime(app.isPackaged);
  try {
    await service.configureSelectedRuntime();
  } catch {
    await createWindow();
    await loadFailure("Selected runtime configuration unavailable", {
      summary: "The selected runtime environment could not be loaded.",
      repair: "Check STACKOS_ENV_FILE and reopen StackOS."
    });
    return;
  }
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
  await createWindow();
  await prepareAndLoadStackOS();
  await startNotifications();
}).catch(reportStartupFailure);
