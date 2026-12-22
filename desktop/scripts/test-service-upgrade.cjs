"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const service = require("../src/service");

function makeUserDataPath() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "stackos-upgrade-test-"));
}

function cleanup(paths) {
  for (const target of paths) {
    fs.rmSync(target, { recursive: true, force: true });
  }
}

// Run the real ready callback up to service startup without launching Electron.
async function checkDockIcon(mainSource, platform, unavailable = false) {
  const src = path.resolve(__dirname, "../src");
  const icons = [];
  let ready;
  const app = {
    on() {},
    whenReady: () => ({ then: (callback) => { ready = callback; } }),
    setName() {},
    dock: {
      setIcon(icon) {
        icons.push(icon);
        if (unavailable) throw new Error("Dock unavailable");
      },
    },
  };
  const startup = new Error("reached service startup");
  const desktop = {
    __dirname: src,
    process: { platform },
    require(name) {
      if (name === "electron") return { app };
      if (name === "node:path") return path;
      if (name === "./service") return { setPackagedRuntime() { throw startup; } };
      return {};
    },
  };
  vm.runInNewContext(mainSource, desktop);
  assert.deepEqual(icons, [], "wait for app readiness");
  await assert.rejects(ready(), (error) => error === startup);
  assert.deepEqual(icons, platform === "darwin" ? [path.join(src, "stackos-splash.png")] : []);
  return desktop;
}

function checkWindowTheme(mainSource, userDataPath) {
  const src = path.resolve(__dirname, "../src");
  const origin = "http://127.0.0.1:5180";
  const frame = { url: origin + "/projects" };
  const contents = { mainFrame: frame, on() {}, setWindowOpenHandler() {} };
  const event = { sender: contents, senderFrame: frame };
  const channels = new Map();
  let updated;
  const nativeTheme = {
    themeSource: "system",
    get shouldUseDarkColors() { return this.themeSource === "dark"; },
    on(name, listener) { assert.equal(name, "updated"); updated = listener; },
  };
  const electron = {
    app: { on() {}, whenReady: () => ({ then() {} }), getPath: () => userDataPath },
    BrowserWindow: class {
      constructor(options) { this.background = options.backgroundColor; this.webContents = contents; }
      isDestroyed() { return false; }
      setBackgroundColor(color) { this.background = color; }
      loadURL() {}
    },
    nativeTheme,
    ipcMain: { handle: (name, handler) => channels.set(name, handler) },
  };
  const desktop = {
    __dirname: src, URL,
    require(name) {
      if (name === "electron") return electron;
      if (name === "node:path") return path;
      if (name === "node:fs") return fs;
      if (name === "./service") return { DAEMON_URL: origin };
      return {};
    },
  };
  const cache = path.join(userDataPath, "window-theme");
  fs.writeFileSync(cache, "dark");
  vm.runInNewContext(mainSource, desktop);
  desktop.registerThemeIpc();
  const window = desktop.createWindow();
  assert.equal(nativeTheme.themeSource, "dark");
  assert.equal(window.background, "#121310");
  let bridge;
  vm.runInNewContext(fs.readFileSync(path.join(src, "preload.js"), "utf8"), {
    require: () => ({
      contextBridge: { exposeInMainWorld: (_name, value) => { bridge = value; } },
      ipcRenderer: { invoke: (name, source) => channels.get(name)(event, source) },
    }),
  });
  assert.equal(bridge.setTheme("light"), true);
  updated();
  assert.equal(window.background, "#f6f6f6");
  assert.equal(nativeTheme.themeSource, "light");
  assert.equal(bridge.setTheme("system"), true);
  assert.equal(bridge.setTheme("unknown"), false);
  event.senderFrame = { url: frame.url };
  assert.equal(bridge.setTheme("dark"), false);
  event.senderFrame = frame;
  frame.url = "http://127.0.0.1:5181/";
  assert.equal(bridge.setTheme("dark"), false);
  assert.equal(nativeTheme.themeSource, "system");
  assert.equal(fs.readFileSync(cache, "utf8"), "system");
}

async function main() {
  const mainSource = fs.readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  const desktop = await checkDockIcon(mainSource, "darwin");
  await checkDockIcon(mainSource, "darwin", true);
  await checkDockIcon(mainSource, "linux");
  assert.match(
    mainSource,
    /prepareInstalledVersion\(\{[\s\S]*repairPreparedInstallBeforeReady:\s*true/,
    "desktop startup must reconcile prepared host registrations before loading the workspace"
  );
  assert.doesNotMatch(
    mainSource,
    /schedulePreparedInstallMaintenance\(install\)/,
    "desktop startup must not defer host reconciliation until after the workspace loads"
  );

  const tempPaths = [];
  const originalDesktopCli = process.env.STACKOS_DESKTOP_CLI;
  const originalLauncherLog = process.env.STACKOS_TEST_BROWSER_LAUNCHER_LOG;
  try {
    const userDataPath = makeUserDataPath();
    tempPaths.push(userDataPath);
    checkWindowTheme(mainSource, userDataPath);

    const payloadA = {
      name: "stackos",
      version: "1.0.0",
      buildId: "payload-a",
      builtAt: "2026-06-23T00:00:00.000Z"
    };
    const payloadB = {
      ...payloadA,
      buildId: "payload-b"
    };

    let calls = 0;
    let mcpRepairCalls = 0;
    let lastInstallOptions = null;
    const okInstall = async (options = {}) => {
      calls += 1;
      lastInstallOptions = options;
      return {
        ok: true,
        phase: "ready"
      };
    };
    const okMcpRepair = async () => {
      mcpRepairCalls += 1;
      return {
        ok: true,
        phase: "external-registration"
      };
    };

    const first = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(first.ok, true);
    assert.equal(first.skipped, false);
    assert.equal(calls, 1);
    assert.equal(lastInstallOptions.runDoctor, false);
    assert.equal(mcpRepairCalls, 0);
    assert.equal(
      service.readInstallState(userDataPath).installKey,
      service.installKeyFor({ version: "1.0.0", payloadInfo: payloadA })
    );

    const current = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(current.ok, true);
    assert.equal(current.skipped, true);
    assert.equal(calls, 1);
    assert.equal(mcpRepairCalls, 0);
    assert.equal(current.maintenanceRequired, true);
    assert.equal(current.externalRepair, undefined);

    const progressEvents = [];
    const currentWithProgress = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: okMcpRepair,
      onProgress: (event) => {
        progressEvents.push(event);
      }
    });
    assert.equal(currentWithProgress.ok, true);
    assert.equal(currentWithProgress.skipped, true);
    assert.equal(calls, 1);
    assert.deepEqual(progressEvents, [
      {
        phase: "Setup is current...",
        progress: 30
      }
    ]);

    const upgradedPayload = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadB,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(upgradedPayload.ok, true);
    assert.equal(upgradedPayload.skipped, false);
    assert.equal(calls, 2);
    assert.equal(mcpRepairCalls, 0);
    assert.equal(
      service.readInstallState(userDataPath).installKey,
      service.installKeyFor({ version: "1.0.0", payloadInfo: payloadB })
    );

    const forced = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadB,
      force: true,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(forced.ok, true);
    assert.equal(forced.skipped, false);
    assert.equal(calls, 3);
    assert.equal(lastInstallOptions.runDoctor, true);
    assert.equal(mcpRepairCalls, 0);

    const skillFailure = "==> antigravity: Antigravity MCP is connected, but its StackOS skill could not be installed.";
    const currentWithFailedMcpRepair = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadB,
      repairPreparedInstallBeforeReady: true,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: async () => ({
        ok: false,
        stdout: [
          skillFailure,
          "==> grok: Grok Build has an unmanaged StackOS skill; it was left unchanged. Repair: private details"
        ].join("\n"),
        stderr: "private details"
      })
    });
    assert.equal(currentWithFailedMcpRepair.ok, false);
    assert.equal(currentWithFailedMcpRepair.skipped, true);
    assert.equal(currentWithFailedMcpRepair.externalRepair.ok, false);
    assert.equal(currentWithFailedMcpRepair.phase, "external-registration");
    const failure = desktop.failureCopy("Setup failed", currentWithFailedMcpRepair);
    assert.match(failure.summary, /skill for Antigravity/);
    assert.doesNotMatch(failure.summary, /Grok Build/);
    assert.match(failure.repair, /Service > Open StackOS/);
    assert.doesNotMatch(failure.summary + failure.repair, /private details|Restart Service/);
    const bothFailed = desktop.failureCopy("Setup failed", {
      phase: "external-registration",
      externalRepair: {
        stdout: skillFailure + "\n==> grok: Grok Build MCP is connected, but its StackOS skill could not be installed."
      }
    });
    assert.match(bothFailed.summary, /skill for Antigravity and Grok Build/);
    const installFailure = desktop.failureCopy("Setup failed", {
      phase: "install",
      install: { stdout: skillFailure, stderr: "private details" }
    });
    assert.match(installFailure.summary, /skill for Antigravity/);
    assert.doesNotMatch(installFailure.summary, /Grok Build|private details/);
    const autostartFailure = desktop.failureCopy("Setup failed", {
      phase: "prepared-launchd-repair",
      externalRepair: { install: { stdout: skillFailure } }
    });
    assert.equal(autostartFailure.summary, installFailure.summary);

    const currentWithThrownMcpRepair = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadB,
      repairPreparedInstallBeforeReady: true,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: async () => {
        throw new Error("Claude repair crashed");
      }
    });
    assert.equal(currentWithThrownMcpRepair.ok, false);
    assert.equal(currentWithThrownMcpRepair.skipped, true);
    assert.equal(currentWithThrownMcpRepair.externalRepair.ok, false);
    assert.equal(currentWithThrownMcpRepair.externalRepair.phase, "external-registration");
    const unknown = desktop.failureCopy("Setup failed", currentWithThrownMcpRepair);
    assert.match(unknown.summary, /connections/);
    assert.match(unknown.repair, /Service > Run Doctor/);
    assert.doesNotMatch(unknown.summary + unknown.repair, /Claude repair crashed|Restart Service/);

    let preparedRepairCalls = 0;
    const currentWithPreparedRepair = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadB,
      repairPreparedInstallBeforeReady: true,
      installOrRepairFn: okInstall,
      repairPreparedInstallFn: async () => {
        preparedRepairCalls += 1;
        return {
          ok: true,
          phase: "prepared-launchd-repaired"
        };
      }
    });
    assert.equal(currentWithPreparedRepair.ok, true);
    assert.equal(currentWithPreparedRepair.skipped, true);
    assert.equal(preparedRepairCalls, 1);
    assert.equal(currentWithPreparedRepair.externalRepair.phase, "prepared-launchd-repaired");

    assert.match(
      service.installKeyFor({
        version: "2.0.0",
        payloadInfo: {
          name: "stackos",
          version: "2.0.0"
        }
      }),
      /^2\.0\.0:2\.0\.0:no-build-id:/
    );

    const movedAppUserDataPath = makeUserDataPath();
    tempPaths.push(movedAppUserDataPath);
    let movedInstallCalls = 0;
    process.env.STACKOS_DESKTOP_CLI = "/tmp/StackOS-A.app/Contents/Resources/stackos/bin/stackos";
    await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: movedAppUserDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: async () => {
        movedInstallCalls += 1;
        return { ok: true, phase: "ready" };
      },
      repairMcpRegistrationsFn: okMcpRepair
    });
    process.env.STACKOS_DESKTOP_CLI = "/tmp/StackOS-B.app/Contents/Resources/stackos/bin/stackos";
    const movedPathResult = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: movedAppUserDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: async () => {
        movedInstallCalls += 1;
        return { ok: true, phase: "ready" };
      },
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(movedPathResult.skipped, false);
    assert.equal(movedInstallCalls, 2);
    delete process.env.STACKOS_DESKTOP_CLI;

    const launcherRepairLog = path.join(makeUserDataPath(), "launcher-repair.log");
    tempPaths.push(path.dirname(launcherRepairLog));
    const fakeStackos = path.join(path.dirname(launcherRepairLog), "stackos");
    fs.writeFileSync(
      fakeStackos,
      "#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$STACKOS_TEST_BROWSER_LAUNCHER_LOG\"\n",
      { encoding: "utf8", mode: 0o755 }
    );
    process.env.STACKOS_DESKTOP_CLI = fakeStackos;
    process.env.STACKOS_TEST_BROWSER_LAUNCHER_LOG = launcherRepairLog;
    const launcherRepair = await service.repairBrowserLauncher({ timeoutSeconds: 5 });
    assert.equal(launcherRepair.ok, true);
    assert.deepEqual(
      fs.readFileSync(launcherRepairLog, "utf8").trim().split("\n"),
      ["install", "--browser-launcher-only", "--skip-doctor"]
    );
    fs.writeFileSync(launcherRepairLog, "");
    const combinedIntegrationsRepair = await service.repairPreparedIntegrations({ timeoutSeconds: 5 });
    assert.equal(combinedIntegrationsRepair.ok, true);
    assert.equal(combinedIntegrationsRepair.phase, "external-registration");
    assert.deepEqual(
      fs.readFileSync(launcherRepairLog, "utf8").trim().split("\n"),
      ["install", "--prepared-integrations", "--skip-doctor"]
    );
    delete process.env.STACKOS_DESKTOP_CLI;
    delete process.env.STACKOS_TEST_BROWSER_LAUNCHER_LOG;

    const failedUserDataPath = makeUserDataPath();
    tempPaths.push(failedUserDataPath);
    const failed = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: failedUserDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: async () => ({
        ok: false,
        phase: "install",
        install: { exitCode: 1 }
      }),
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(failed.ok, false);
    assert.equal(failed.skipped, false);
    assert.deepEqual(service.readInstallState(failedUserDataPath), {});

    const failedUpgradeUserDataPath = makeUserDataPath();
    tempPaths.push(failedUpgradeUserDataPath);
    await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: failedUpgradeUserDataPath,
      payloadInfo: payloadA,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: okMcpRepair
    });

    let failedUpgradeCalls = 0;
    const failedUpgrade = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: failedUpgradeUserDataPath,
      payloadInfo: payloadB,
      installOrRepairFn: async () => {
        failedUpgradeCalls += 1;
        return {
          ok: false,
          phase: "install",
          install: { exitCode: 1 }
        };
      },
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(failedUpgrade.ok, false);
    assert.equal(failedUpgrade.skipped, false);
    assert.equal(failedUpgradeCalls, 1);
    assert.equal(
      service.readInstallState(failedUpgradeUserDataPath).installKey,
      service.installKeyFor({ version: "1.0.0", payloadInfo: payloadA })
    );

    const failedUpgradeRetry = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: failedUpgradeUserDataPath,
      payloadInfo: payloadB,
      installOrRepairFn: async () => {
        failedUpgradeCalls += 1;
        return {
          ok: false,
          phase: "install",
          install: { exitCode: 1 }
        };
      },
      repairMcpRegistrationsFn: okMcpRepair
    });
    assert.equal(failedUpgradeRetry.ok, false);
    assert.equal(failedUpgradeRetry.skipped, false);
    assert.equal(failedUpgradeCalls, 2);

    // Exercise the actual service subprocess and install-state consumer. A CLI
    // partial result emits progress lines followed by indented multiline JSON (_echo_json)
    // and is a failed continuation even after its global fence clears (Audit P1-3).
    const partialCliDir = makeUserDataPath();
    tempPaths.push(partialCliDir);
    const partialCli = path.join(partialCliDir, "stackos");
    const partialReceipt = {
      upgrade_id: "upgrade-partial-fixture",
      status: "partial",
      fenced: false,
      checkpoints: [{ project_id: 7, task_key: "held-task", handoff_id: "original", status: "held" }]
    };
    fs.writeFileSync(partialCli, `#!${process.execPath}
if (process.argv[2] === "restart") {
  console.log("restart: managed upgrade upgrade-partial-fixture; finishing target continuation...");
  console.log(JSON.stringify(${JSON.stringify(partialReceipt)}, null, 2));
  console.error("Managed upgrade: upgrade upgrade-partial-fixture continuation remains incomplete (status partial); held checkpoints: project 7 task held-task handoff original. After repairing these original checkpoints, use \`stackos finish-upgrade --upgrade-id upgrade-partial-fixture\`.");
  process.exitCode = 1;
}
`, { encoding: "utf8", mode: 0o755 });
    process.env.STACKOS_DESKTOP_CLI = partialCli;
    const lastGoodState = service.readInstallState(failedUpgradeUserDataPath);
    const partialInstall = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: failedUpgradeUserDataPath,
      payloadInfo: payloadB
    });
    assert.equal(partialInstall.ok, false);
    assert.equal(partialInstall.phase, "restart");
    assert.equal(partialInstall.start.exitCode, 1);
    assert.deepEqual(service.parseLastJsonObject(partialInstall.start), partialReceipt);
    assert.equal(service.extractUpgradeFailureInfo(partialInstall).isPartialHold, true);
    assert.match(partialInstall.start.stderr, /finish-upgrade --upgrade-id upgrade-partial-fixture/);
    assert.deepEqual(service.readInstallState(failedUpgradeUserDataPath), lastGoodState);
    assert.equal(service.isLateReadinessRecoverable(partialInstall), false);
    delete process.env.STACKOS_DESKTOP_CLI;

    // Audit P1-3: Non-readiness restart/postflight failures without slow-readiness signals
    // must NOT arm automatic late-readiness retries.
    const postflightDoctorFailure = {
      ok: false,
      phase: "restart",
      skipped: false,
      start: {
        ok: false,
        exitCode: 1,
        stdout: "restart: managed upgrade upgrade-doc-fail\n",
        stderr:
          "Managed upgrade: target doctor failed (exit 9); continuation remains incomplete.\nRetry upgrade upgrade-doc-fail with `stackos finish-upgrade --upgrade-id upgrade-doc-fail` after repair.\n"
      }
    };
    assert.equal(service.extractUpgradeFailureInfo(postflightDoctorFailure).isSlowReadiness, false);
    assert.equal(
      service.extractUpgradeFailureInfo(postflightDoctorFailure).isUpgradePostflightFailure,
      true
    );
    assert.equal(service.isLateReadinessRecoverable(postflightDoctorFailure), false);

    // Audit P2-3: A running replacement daemon whose launchd summary still reports a prior
    // non-zero last_exit_code must NOT be misclassified as an immediate crash.
    const runningWithHistoricalExitCode = {
      ok: false,
      phase: "restart",
      skipped: false,
      start: {
        ok: false,
        exitCode: 1,
        stdout: "",
        stderr:
          "restart: launchd job loaded but daemon did not become ready (port 127.0.0.1:5180 not yet listening) (state=running, pid=84059, runs=2, last_exit_code=1); launchd job loaded\n"
      }
    };
    const runningExitInfo = service.extractUpgradeFailureInfo(runningWithHistoricalExitCode);
    assert.equal(runningExitInfo.isImmediateCrash, false);
    assert.equal(runningExitInfo.isSlowReadiness, true);
    assert.equal(service.isLateReadinessRecoverable(runningWithHistoricalExitCode), true);

    // Verify hasPreparedLaunchdPlist() warm packaged macOS fast path and fallback behavior.
    if (process.platform === "darwin") {
      const plistRoot = makeUserDataPath();
      tempPaths.push(plistRoot);
      const fakeHome = path.join(plistRoot, "home");
      const fakeResources = path.join(plistRoot, "Resources");
      const fakeStackosRoot = path.join(fakeResources, "stackos");
      const fakePackagedCli = path.join(fakeStackosRoot, "bin", "stackos");
      const fakeCallLog = path.join(plistRoot, "cli-calls.jsonl");
      fs.mkdirSync(path.dirname(fakePackagedCli), { recursive: true });
      fs.writeFileSync(
        fakePackagedCli,
        `#!${process.execPath}
const fs = require("node:fs");
fs.appendFileSync(${JSON.stringify(fakeCallLog)}, JSON.stringify(process.argv.slice(2)) + "\\n");
if (fs.existsSync(${JSON.stringify(fakeCallLog + ".detached")})) {
  // No live job. Stop the fixture at the full repair, before restart.
  process.exitCode = process.argv.includes("--require-launchd") ? 3 : 1;
}
if (process.argv.includes("--defer-optional-hosts")) {
  console.log("verbose installer output".repeat(600));
  console.log(JSON.stringify({ optional_hosts_pending: true }));
}
if (process.argv[2] === "restart") {
  console.error("restart: daemon did not become ready");
  process.exitCode = 1;
}
if (process.argv[2] === "prepare-upgrade") {
  console.log(JSON.stringify({ status: "quiesced" }));
}
if (process.argv[2] === "autostart") {
  console.log(JSON.stringify({
    plist_present: true,
    launchd_loaded: true,
    launchctl_message: ${JSON.stringify(
      `${path.join(fakeStackosRoot, ".venv", "bin", "python")} STACKOS_PACKAGED_CLI PYTHONHOME`
    )}
  }));
}
`,
        { encoding: "utf8", mode: 0o755 }
      );
      const launchAgentsDir = path.join(fakeHome, "Library", "LaunchAgents");
      fs.mkdirSync(launchAgentsDir, { recursive: true });
      const plistFile = path.join(launchAgentsDir, "com.stackos.daemon.plist");
      const validPlistXml = `<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
  <key>Label</key><string>com.stackos.daemon</string>
  <key>ProgramArguments</key><array>
    <string>${path.join(fakeStackosRoot, ".venv", "bin", "python")}</string>
    <string>-m</string><string>stackos</string><string>serve</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>STACKOS_DATA_DIR</key><string>${path.join(fakeHome, ".local", "share", "stackos")}</string>
    <key>STACKOS_STATE_DIR</key><string>${path.join(fakeHome, ".local", "state", "stackos")}</string>
    <key>STACKOS_HOST</key><string>127.0.0.1</string>
    <key>STACKOS_PORT</key><string>5180</string>
    <key>STACKOS_PACKAGED_CLI</key><string>${fakePackagedCli}</string>
    <key>PYTHONHOME</key><string>${path.join(fakeStackosRoot, ".venv")}</string>
  </dict>
</dict></plist>`;
      fs.writeFileSync(plistFile, validPlistXml, "utf8");

      const prevHome = process.env.HOME;
      const prevDataDir = process.env.STACKOS_DATA_DIR;
      const prevStateDir = process.env.STACKOS_STATE_DIR;
      const prevResourcesPath = process.resourcesPath;
      try {
        process.env.HOME = fakeHome;
        delete process.env.STACKOS_DATA_DIR;
        delete process.env.STACKOS_STATE_DIR;
        delete process.env.STACKOS_DESKTOP_CLI;
        process.resourcesPath = fakeResources;
        service.setPackagedRuntime(true);

        assert.equal(service.hasPreparedLaunchdPlist(), true);
        // Matching plist + healthy daemon skips `autostart status --json` subprocess!
        const fastWarm = await service.repairPreparedInstall({
          checkHealthFn: async () => ({ ok: true, statusCode: 200 })
        });
        assert.equal(fastWarm.ok, true);
        assert.equal(fastWarm.phase, "external-registration");
        const fastCalls = fs
          .readFileSync(fakeCallLog, "utf8")
          .trim()
          .split("\n")
          .map(JSON.parse);
        const guarded = ["install", "--prepared-integrations", "--skip-doctor", "--require-launchd"];
        assert.deepEqual(fastCalls, [guarded]);

        fs.writeFileSync(fakeCallLog, "");
        const auto = await service.prepareInstalledVersion({
          version: "1.0.0",
          userDataPath: plistRoot,
          payloadInfo: payloadB,
          deferOptionalHosts: true,
          installOrRepairFn: async (options) => {
            assert.equal(options.deferOptionalHosts, true);
            return { ok: true };
          }
        });
        assert.equal(auto.ok, true);
        const warm = await service.prepareInstalledVersion({
          version: "1.0.0",
          userDataPath: plistRoot,
          payloadInfo: payloadB,
          deferOptionalHosts: true,
          repairPreparedInstallBeforeReady: true,
          repairPreparedInstallFn: (options) => service.repairPreparedInstall({
            ...options, checkHealthFn: async () => ({ ok: true })
          })
        });
        assert.equal(warm.optionalHostsPending, true, "preserve the receipt beyond the log limit");
        const connecting = service.connectOptionalHosts();
        assert.equal(service.connectOptionalHosts(), connecting);
        await service.prepareInstalledVersion({
          version: "1.0.0",
          userDataPath: plistRoot,
          payloadInfo: payloadB,
          force: true,
          deferOptionalHosts: true,
          installOrRepairFn: async (options) => {
            assert.equal(options.deferOptionalHosts, undefined);
            assert.equal(options.runDoctor, true);
            assert.deepEqual(fs.readFileSync(fakeCallLog, "utf8").trim().split("\n").map(JSON.parse), [
              [...guarded, "--defer-optional-hosts"],
              ["install", "--optional-hosts-only", "--skip-doctor"]
            ]);
            return { ok: true };
          }
        });
        assert.equal((await connecting).ok, true);

        fs.writeFileSync(fakeCallLog, "");
        const pending = await service.prepareInstalledVersion({
          version: "1.0.1",
          userDataPath: plistRoot,
          payloadInfo: payloadB,
          deferOptionalHosts: true
        });
        assert.equal(pending.ok, false);
        assert.equal(pending.phase, "restart");
        assert.equal(pending.optionalHostsPending, true);
        assert.equal(service.readInstallState(plistRoot).version, "1.0.0");
        assert.deepEqual(fs.readFileSync(fakeCallLog, "utf8").trim().split("\n").map(JSON.parse), [
          ["install", "--launchd", "--no-launchd-bootstrap", "--force", "--skip-doctor", "--defer-optional-hosts"],
          ["restart", "--timeout", "20"]
        ]);

        fs.writeFileSync(fakeCallLog, "");
        let connected = false;
        service.connectOptionalHosts().then(() => { connected = true; });
        const update = await service.prepareUpdate("next.zip");
        assert.equal(update.ok, true);
        assert.equal(connected, true);
        assert.deepEqual(fs.readFileSync(fakeCallLog, "utf8").trim().split("\n").map(JSON.parse), [
          ["install", "--optional-hosts-only", "--skip-doctor"],
          ["prepare-upgrade", "--target-archive", "next.zip"]
        ]);

        // A detached service can be healthy while the matching plist is unloaded.
        fs.writeFileSync(fakeCallLog, "");
        fs.writeFileSync(fakeCallLog + ".detached", "");
        const detached = await service.repairPreparedInstall({
          checkHealthFn: async () => ({ ok: true, statusCode: 200 })
        });
        assert.equal(detached.phase, "prepared-launchd-repair");
        assert.deepEqual(fs.readFileSync(fakeCallLog, "utf8").trim().split("\n").map(JSON.parse), [
          guarded,
          ["install", "--launchd", "--no-launchd-bootstrap", "--force", "--skip-doctor"]
        ]);
        fs.unlinkSync(fakeCallLog + ".detached");

        // Unhealthy daemon falls back to `autostart status --json`!
        fs.writeFileSync(fakeCallLog, "");
        const fallbackWarm = await service.repairPreparedInstall({
          checkHealthFn: async () => ({ ok: false, error: "ECONNREFUSED" })
        });
        assert.equal(fallbackWarm.ok, true);
        const fallbackCalls = fs
          .readFileSync(fakeCallLog, "utf8")
          .trim()
          .split("\n")
          .map(JSON.parse);
        assert.deepEqual(fallbackCalls, [
          ["autostart", "status", "--json"],
          ["install", "--prepared-integrations", "--skip-doctor"]
        ]);

        // Mismatched plist path returns false and falls back to `autostart status --json`!
        fs.writeFileSync(plistFile, validPlistXml.replace(fakeStackosRoot, "/Applications/OldStackOS.app/Contents/Resources/stackos"));
        assert.equal(service.hasPreparedLaunchdPlist(), false);
      } finally {
        service.setPackagedRuntime(false);
        process.resourcesPath = prevResourcesPath;
        if (prevHome === undefined) delete process.env.HOME;
        else process.env.HOME = prevHome;
        if (prevDataDir === undefined) delete process.env.STACKOS_DATA_DIR;
        else process.env.STACKOS_DATA_DIR = prevDataDir;
        if (prevStateDir === undefined) delete process.env.STACKOS_STATE_DIR;
        else process.env.STACKOS_STATE_DIR = prevStateDir;
      }
    }

    // Verify classification of crash vs slow-startup vs non-readiness phases.
    const existingStart = {
      ok: false,
      args: ["start", "--timeout", "20"],
      stderr: "start: existing StackOS daemon did not become ready (port 127.0.0.1:5180 not yet listening)"
    };
    assert.equal(service.isLateReadinessRecoverable(existingStart), true);
    for (const stderr of [
      "start: existing StackOS daemon exited before becoming ready",
      "error: daemon process or port is present but health is not ready; run `stackos restart`."
    ]) {
      assert.equal(service.isLateReadinessRecoverable({ ...existingStart, stderr }), false);
    }
    const crashRestart = {
      ok: false,
      phase: "restart",
      skipped: false,
      start: {
        ok: false,
        exitCode: 1,
        stdout: "restart: managed upgrade upgrade-crash-1; failed restart leaves checkpoints fenced for repair/retry.\n",
        stderr: "restart: launchd job loaded but daemon exited before becoming ready; launchd job exited before readiness (state=spawn scheduled, last_exit_code=78: EX_CONFIG, runs=0)\n"
      }
    };
    assert.equal(service.isLateReadinessRecoverable(crashRestart), false);
    assert.equal(service.extractUpgradeFailureInfo(crashRestart).isImmediateCrash, true);

    const slowFencedRestart = {
      ok: false,
      phase: "restart",
      skipped: false,
      version: "1.0.0",
      payloadInfo: payloadB,
      install: {
        ok: true,
        exitCode: 0,
        stdout: "==> Managed upgrade: quiesced; run `stackos restart` after install\n==> launchd bootstrap deferred\n",
        stderr: ""
      },
      start: {
        ok: false,
        exitCode: 1,
        stdout: "restart: managed upgrade upgrade-late-42; failed restart leaves checkpoints fenced for repair/retry.\n",
        stderr: [
          "restart: launchd job loaded but daemon did not become ready (port 127.0.0.1:5180 not yet listening) (state=running, pid=84059, runs=1); launchd job loaded",
          "restart: managed upgrade upgrade-late-42 remains fenced; once the daemon is healthy, run `stackos finish-upgrade --upgrade-id upgrade-late-42` instead of deleting state."
        ].join("\n")
      }
    };
    assert.equal(service.isLateReadinessRecoverable(slowFencedRestart), true);
    assert.equal(service.extractUpgradeFailureInfo(slowFencedRestart).upgradeId, "upgrade-late-42");
    assert.equal(service.isLateReadinessRecoverable({ ok: false, phase: "install" }), false);
    assert.equal(service.isLateReadinessRecoverable({ ok: false, phase: "doctor" }), false);
    assert.equal(service.isLateReadinessRecoverable({ ok: false, phase: "external-registration" }), false);
    assert.equal(service.isLateReadinessRecoverable({ ok: false, phase: "prepared-launchd-repair" }), false);
    assert.equal(
      service.isLateReadinessRecoverable({
        ok: false,
        args: ["start", "--timeout", "20"],
        stderr: "start: daemon did not become ready on 127.0.0.1:5180 (port 127.0.0.1:5180 not yet listening)"
      }),
      true
    );

    // Verify recoverLateReadiness postflight ordering, install-state writes, and partial-hold rejection.
    const lateUserData = makeUserDataPath();
    tempPaths.push(lateUserData);
    await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath: lateUserData,
      payloadInfo: payloadA,
      installOrRepairFn: okInstall
    });
    const baselineLateState = service.readInstallState(lateUserData);

    const stillDown = await service.recoverLateReadiness({
      failurePayload: slowFencedRestart,
      version: "1.0.0",
      userDataPath: lateUserData,
      payloadInfo: payloadB,
      checkHealthFn: async () => ({ ok: false, error: "ECONNREFUSED" }),
      runStackosFn: async () => {
        throw new Error("must not invoke finish-upgrade while unhealthy");
      }
    });
    assert.equal(stillDown.ok, false);
    assert.equal(stillDown.pending, true);
    assert.deepEqual(service.readInstallState(lateUserData), baselineLateState);

    const partialLate = await service.recoverLateReadiness({
      failurePayload: slowFencedRestart,
      version: "1.0.0",
      userDataPath: lateUserData,
      payloadInfo: payloadB,
      checkHealthFn: async () => ({ ok: true, statusCode: 200 }),
      runStackosFn: async (args) => {
        assert.deepEqual(args, ["finish-upgrade", "--upgrade-id", "upgrade-late-42"]);
        return {
          ok: false,
          exitCode: 1,
          stdout: JSON.stringify(partialReceipt),
          stderr: "upgrade upgrade-late-42 continuation remains incomplete (status partial)"
        };
      }
    });
    assert.equal(partialLate.ok, false);
    assert.equal(partialLate.pending, false);
    assert.deepEqual(service.readInstallState(lateUserData), baselineLateState);

    const failedDoctorLate = await service.recoverLateReadiness({
      failurePayload: slowFencedRestart,
      version: "1.0.0",
      userDataPath: lateUserData,
      payloadInfo: payloadB,
      runDoctor: true,
      checkHealthFn: async () => ({ ok: true, statusCode: 200 }),
      runStackosFn: async () => ({
        ok: true,
        exitCode: 0,
        stdout: JSON.stringify({ upgrade_id: "upgrade-late-42", status: "continued", fenced: false }),
        stderr: ""
      }),
      runDoctorFn: async () => ({
        ok: false,
        exitCode: 9,
        stdout: JSON.stringify({
          ok: false,
          code: 9,
          checks: { daemon_up: true },
          installation: { ok: false, code: 9 }
        }),
        stderr: ""
      })
    });
    assert.equal(failedDoctorLate.ok, false);
    assert.equal(failedDoctorLate.pending, false);
    assert.equal(failedDoctorLate.phase, "doctor");
    assert.deepEqual(service.readInstallState(lateUserData), baselineLateState);

    const finishCalls = [];
    const recoveredOk = await service.recoverLateReadiness({
      failurePayload: slowFencedRestart,
      version: "1.0.0",
      userDataPath: lateUserData,
      payloadInfo: payloadB,
      checkHealthFn: async () => ({ ok: true, statusCode: 200 }),
      runStackosFn: async (args) => {
        finishCalls.push(args);
        return {
          ok: true,
          exitCode: 0,
          stdout: JSON.stringify({ upgrade_id: "upgrade-late-42", status: "continued", fenced: false }),
          stderr: ""
        };
      }
    });
    assert.equal(recoveredOk.ok, true);
    assert.equal(recoveredOk.pending, false);
    assert.equal(recoveredOk.phase, "ready");
    assert.deepEqual(finishCalls, [["finish-upgrade", "--upgrade-id", "upgrade-late-42"]]);
    assert.equal(
      service.readInstallState(lateUserData).installKey,
      service.installKeyFor({ version: "1.0.0", payloadInfo: payloadB })
    );

    // Exercise main.js end-to-end late-readiness monitor, failureCopy, retry, and before-quit cancellation.
    {
      const src = path.resolve(__dirname, "../src");
      const timers = new Map();
      let nextTimerId = 1;
      const appHandlers = new Map();
      const loadedUrls = [];
      let availabilityStarts = 0;
      let browserPrepCalls = 0;
      let prepareInstallResult = { ...slowFencedRestart, optionalHostsPending: true };
      let optionalConnections = 0;
      let ensureReadyResult = { ok: true, alreadyRunning: true };
      let restartDaemonResult = {
        ok: false,
        args: ["restart", "--timeout", "20"],
        exitCode: 1,
        stdout: "",
        stderr: "restart: daemon did not become ready on 127.0.0.1:5180 (port 127.0.0.1:5180 not yet listening); log=/Users/private-engineer/.local/state/stackos/daemon.log"
      };
      let recoverHandler = async () => ({ ok: false, pending: true });
      let menuCallbacks = null;
      const ipcHandlers = new Map();
      const shownDialogs = [];

      let nowMs = 1_000_000;
      const FakeDate = function (...args) {
        return new Date(...args);
      };
      FakeDate.now = () => nowMs;
      let prepareInstallCalls = 0;
      let directInstallOrRepairCalls = 0;

      const fakeService = {
        DAEMON_URL: "http://127.0.0.1:5180/",
        setPackagedRuntime() {},
        readPackagedBuildInfo: () => payloadB,
        extractUpgradeFailureInfo: service.extractUpgradeFailureInfo,
        isLateReadinessRecoverable: service.isLateReadinessRecoverable,
        prepareInstalledVersion: async ({ force, deferOptionalHosts }) => {
          assert.equal(deferOptionalHosts, !force);
          prepareInstallCalls += 1;
          return prepareInstallResult;
        },
        connectOptionalHosts: () => {
          assert.equal(loadedUrls.at(-1), fakeService.DAEMON_URL);
          optionalConnections += 1;
          return new Promise(() => {}); // Opening must not wait on host setup.
        },
        ensureDaemonReady: async () => ensureReadyResult,
        restartDaemon: async () => restartDaemonResult,
        installOrRepair: async () => {
          directInstallOrRepairCalls += 1;
          return { ok: false, phase: "install" };
        },
        prepareBrowserRuntime: () => { browserPrepCalls += 1; },
        recoverLateReadiness: async (opts) => recoverHandler(opts)
      };

      const electronStub = {
        app: {
          isPackaged: true,
          isReady: () => true,
          setName() {},
          setAsDefaultProtocolClient() {},
          getVersion: () => "1.0.0",
          getPath: () => lateUserData,
          on(name, cb) { appHandlers.set(name, cb); },
          whenReady: () => ({ then() {} })
        },
        BrowserWindow: class {
          constructor() {
            this.webContents = {
              on() {},
              setWindowOpenHandler() {},
              executeJavaScript: async () => true
            };
          }
          isDestroyed() { return false; }
          show() {}
          focus() {}
          async loadURL(url) { loadedUrls.push(url); }
        },
        nativeTheme: { shouldUseDarkColors: false, on() {} },
        ipcMain: { handle(name, cb) { ipcHandlers.set(name, cb); } },
        Menu: { buildFromTemplate: (t) => t, setApplicationMenu() {} },
        dialog: { showMessageBox: async (_w, opts) => { shownDialogs.push(opts); } },
        shell: { openExternal() {}, openPath() {} },
        powerMonitor: { on() {} }
      };

      const harness = {
        __dirname: src,
        AbortController,
        URL,
        Date: FakeDate,
        encodeURIComponent,
        JSON,
        Math,
        Number,
        String,
        Boolean,
        Promise,
        process: { platform: "darwin" },
        console,
        setTimeout(fn) {
          const id = nextTimerId++;
          timers.set(id, fn);
          return { id, unref() {} };
        },
        clearTimeout(handle) {
          const id = handle && typeof handle === "object" ? handle.id : handle;
          timers.delete(id);
        },
        require(name) {
          if (name === "electron") return electronStub;
          if (name === "node:path") return path;
          if (name === "node:fs") return fs;
          if (name === "./service") return fakeService;
          if (name === "./deep-links") return { resolveStackosDeepLink: () => null };
          if (name === "./menu-template") return { buildApplicationMenuTemplate: (cbs) => { menuCallbacks = cbs; return []; } };
          if (name === "./notifications") return { createNotificationController: () => ({ start: async () => ({ ok: true }), stop() {} }), registerNotificationIpc: () => () => {} };
          if (name === "./updates") return { createUpdateController: () => ({ state: {} }) };
          if (name === "./backups") return { createBackupController: () => ({}), registerBackupIpc() {} };
          if (name === "./availability") return { createAvailabilityController: () => ({ start() { availabilityStarts += 1; } }) };
          return {};
        }
      };

      vm.runInNewContext(mainSource, harness);

      // Verify failureCopy with real service helpers mounted, including path/env/JSON scrubbing.
      const crashCopy = harness.failureCopy("Setup failed", crashRestart);
      assert.match(crashCopy.summary, /exited before becoming ready/);
      assert.match(crashCopy.repair, /daemon log/);
      assert.doesNotMatch(crashCopy.repair, /waiting for the local service in the background/);

      const detachedCrashCopy = harness.failureCopy("Setup failed", {
        ok: false,
        args: ["start", "--timeout", "20"],
        stderr:
          "start: daemon exited with code 3; log=/Users/private-engineer/.local/state/stackos/daemon.log\nSECRET_TOKEN=super-secret-value"
      });
      assert.match(detachedCrashCopy.summary, /daemon exited with code 3/);
      assert.doesNotMatch(
        detachedCrashCopy.summary + detachedCrashCopy.repair,
        /private-engineer|SECRET_TOKEN|super-secret-value|daemon\.log/
      );

      const healthPhaseCopy = harness.failureCopy("Setup failed", {
        ok: false,
        phase: "health",
        start: {
          ok: true,
          exitCode: 0,
          stdout: "restart: launchd job loaded; url=http://127.0.0.1:5180",
          stderr: "",
          health: { ok: false }
        }
      });
      assert.match(healthPhaseCopy.summary, /taking longer than expected to become ready/);
      assert.doesNotMatch(healthPhaseCopy.summary, /launchd job loaded/);

      const doctorPhaseCopy = harness.failureCopy("Setup failed", {
        ok: false,
        phase: "doctor",
        doctor: {
          ok: false,
          exitCode: 9,
          stdout: '{"ok":false,"code":9,"info":{"home_dir":"/Users/private-engineer"}}',
          stderr: ""
        }
      });
      assert.equal(doctorPhaseCopy.summary, "StackOS started, but doctor found a setup issue.");
      assert.doesNotMatch(doctorPhaseCopy.summary, /private-engineer|\{/);

      const slowCopy = harness.failureCopy("Setup failed", slowFencedRestart);
      assert.match(slowCopy.repair, /waiting for the local service in the background/);
      assert.match(slowCopy.repair, /upgrade-late-42/);

      const partialCopy = harness.failureCopy("Setup failed", partialInstall);
      assert.match(partialCopy.repair, /finish-upgrade --upgrade-id upgrade-partial-fixture/);
      assert.doesNotMatch(partialCopy.repair, /open automatically/);

      // Mount window and availability controller and run late-readiness recovery flow.
      vm.runInNewContext(
        "availabilityController = createAvailabilityController({}); createWindow();",
        harness
      );
      loadedUrls.length = 0;

      await harness.prepareAndLoadStackOS();
      assert.equal(availabilityStarts, 0);
      assert.equal(timers.size, 1, "recoverable restart timeout must arm one background poll timer");
      assert.equal(optionalConnections, 0);
      assert.match(decodeURIComponent(loadedUrls.at(-1)), /waiting for the local service in the background/);

      // Tick 1: daemon still not ready -> stays pending and re-arms timer.
      const [firstId, firstTick] = [...timers.entries()][0];
      timers.delete(firstId);
      await firstTick();
      assert.equal(availabilityStarts, 0);
      assert.equal(timers.size, 1);

      // Tick 2: daemon becomes healthy and postflight succeeds -> starts availability and opens DAEMON_URL!
      recoverHandler = async () => ({ ok: true, pending: false, phase: "ready" });
      const [secondId, secondTick] = [...timers.entries()][0];
      timers.delete(secondId);
      await secondTick();
      assert.equal(timers.size, 0);
      assert.equal(availabilityStarts, 1);
      assert.equal(browserPrepCalls, 1);
      assert.equal(optionalConnections, 1);
      assert.equal(loadedUrls.at(-1), fakeService.DAEMON_URL);

      // Postflight hold stops background polling without opening workspace.
      availabilityStarts = 0;
      loadedUrls.length = 0;
      recoverHandler = async () => ({
        ...partialInstall,
        ok: false,
        pending: false
      });
      await harness.prepareAndLoadStackOS();
      assert.equal(timers.size, 1);
      const [holdId, holdTick] = [...timers.entries()][0];
      timers.delete(holdId);
      await holdTick();
      assert.equal(timers.size, 0, "terminal postflight failure must stop polling");
      assert.equal(optionalConnections, 1);
      assert.equal(availabilityStarts, 0);
      assert.doesNotMatch(loadedUrls.at(-1), /^http:\/\/127\.0\.0\.1:5180\/$/);
      assert.match(decodeURIComponent(loadedUrls.at(-1)), /upgrade-partial-fixture/);

      // Manual retry cancels previous timer; before-quit cancels active timer permanently.
      recoverHandler = async () => ({ ok: false, pending: true });
      await harness.prepareAndLoadStackOS();
      assert.equal(timers.size, 1);
      prepareInstallResult = { ok: true, phase: "ready", skipped: false, optionalHostsPending: true };
      await harness.prepareAndLoadStackOS();
      assert.equal(optionalConnections, 2);
      assert.equal(timers.size, 0, "manual retry must cancel prior late-readiness timer");
      assert.equal(loadedUrls.at(-1), fakeService.DAEMON_URL);

      prepareInstallResult = slowFencedRestart;
      await harness.prepareAndLoadStackOS();
      assert.equal(timers.size, 1);
      const priorTimerId = [...timers.keys()][0];

      // Service > Restart Service cancels prior timer and arms fresh background recovery on timeout.
      harness.createMenu();
      harness.registerIpc();
      await menuCallbacks.onRestartService();
      assert.equal(timers.has(priorTimerId), false, "onRestartService must cancel prior timer");
      assert.equal(timers.size, 1, "onRestartService timeout must arm fresh late-readiness timer");
      assert.doesNotMatch(
        shownDialogs.at(-1).message + shownDialogs.at(-1).detail,
        /private-engineer|daemon\.log/
      );

      // IPC stackos:install-or-repair cancels active late-readiness timer and executes
      // installation ONCE (not twice — Audit P2-6).
      prepareInstallResult = { ok: true, phase: "ready", skipped: false };
      prepareInstallCalls = 0;
      directInstallOrRepairCalls = 0;
      const ipcRepairResult = await ipcHandlers.get("stackos:install-or-repair")();
      assert.equal(timers.size, 0, "IPC install-or-repair must cancel active late-readiness timer");
      assert.equal(ipcRepairResult.ok, true);
      assert.equal(prepareInstallCalls, 1, "IPC install-or-repair must prepare installation exactly once");
      assert.equal(directInstallOrRepairCalls, 0, "IPC install-or-repair must not run duplicate direct installOrRepair()");
      assert.equal(loadedUrls.at(-1), fakeService.DAEMON_URL);

      // Audit P1-4: Cancelled in-flight late-readiness recovery must NOT execute postflight
      // (finish-upgrade / doctor) or overwrite install-state.json after a newer manual repair supersedes it.
      {
        const raceUserData = makeUserDataPath();
        tempPaths.push(raceUserData);
        await service.prepareInstalledVersion({
          version: "1.0.0",
          userDataPath: raceUserData,
          payloadInfo: payloadA,
          installOrRepairFn: okInstall
        });
        const baselineRaceState = service.readInstallState(raceUserData);
        electronStub.app.getPath = () => raceUserData;

        let resolveInFlightHealth = null;
        let finishUpgradeInvocations = 0;
        recoverHandler = (opts) =>
          service.recoverLateReadiness({
            ...opts,
            checkHealthFn: () =>
              new Promise((resolve) => {
                resolveInFlightHealth = resolve;
              }),
            runStackosFn: async () => {
              finishUpgradeInvocations += 1;
              return {
                ok: true,
                exitCode: 0,
                stdout: JSON.stringify({ upgrade_id: "upgrade-late-42", status: "continued", fenced: false }),
                stderr: ""
              };
            }
          });

        prepareInstallResult = slowFencedRestart;
        await harness.prepareAndLoadStackOS();
        assert.equal(timers.size, 1);
        const [raceTimerId, raceTick] = [...timers.entries()][0];
        timers.delete(raceTimerId);
        // Start tick 1 (now awaiting checkHealthFn inside service.recoverLateReadiness)
        const inFlightTickPromise = raceTick();
        assert.equal(typeof resolveInFlightHealth, "function");

        // Newer manual repair supersedes Gen 1 and fails (without arming recovery).
        prepareInstallResult = { ok: false, phase: "install", skipped: false };
        await ipcHandlers.get("stackos:install-or-repair")();

        // Now the superseded Gen 1 health check resolves healthy:
        resolveInFlightHealth({ ok: true, statusCode: 200 });
        await inFlightTickPromise;

        assert.equal(finishUpgradeInvocations, 0, "cancelled recovery must not invoke finish-upgrade");
        assert.deepEqual(
          service.readInstallState(raceUserData),
          baselineRaceState,
          "cancelled recovery must not overwrite install-state.json"
        );
        electronStub.app.getPath = () => lateUserData;
      }

      // Audit P2-5: After the 5-minute late-readiness window expires, background polling
      // stops and the failure screen updates truthfully so it no longer promises automatic opening.
      recoverHandler = async () => ({ ok: false, pending: true });
      prepareInstallResult = slowFencedRestart;
      await harness.prepareAndLoadStackOS();
      assert.equal(timers.size, 1);
      assert.match(decodeURIComponent(loadedUrls.at(-1)), /will finish setup \(upgrade-late-42\) and open automatically/);
      nowMs += 5 * 60 * 1000 + 1000;
      const [expTimerId, expTick] = [...timers.entries()][0];
      timers.delete(expTimerId);
      await expTick();
      assert.equal(timers.size, 0, "expired late-readiness recovery must stop scheduling polls");
      const expiredPage = decodeURIComponent(loadedUrls.at(-1));
      assert.match(expiredPage, /Automatic background recovery has stopped waiting/);
      assert.match(expiredPage, /finish-upgrade --upgrade-id upgrade-late-42/);
      assert.doesNotMatch(expiredPage, /open automatically/);

      prepareInstallResult = slowFencedRestart;
      await harness.prepareAndLoadStackOS();
      assert.equal(timers.size, 1);
      appHandlers.get("before-quit")();
      assert.equal(timers.size, 0, "before-quit must cancel active late-readiness timer");
    }

    console.log("desktop service upgrade test ok");
  } finally {
    if (originalDesktopCli === undefined) {
      delete process.env.STACKOS_DESKTOP_CLI;
    } else {
      process.env.STACKOS_DESKTOP_CLI = originalDesktopCli;
    }
    if (originalLauncherLog === undefined) {
      delete process.env.STACKOS_TEST_BROWSER_LAUNCHER_LOG;
    } else {
      process.env.STACKOS_TEST_BROWSER_LAUNCHER_LOG = originalLauncherLog;
    }
    cleanup(tempPaths);
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
