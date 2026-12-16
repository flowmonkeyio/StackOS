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
  vm.runInNewContext(mainSource, {
    __dirname: src,
    process: { platform },
    require(name) {
      if (name === "electron") return { app };
      if (name === "node:path") return path;
      if (name === "./service") return { setPackagedRuntime() { throw startup; } };
      return {};
    },
  });
  assert.deepEqual(icons, [], "wait for app readiness");
  await assert.rejects(ready(), (error) => error === startup);
  assert.deepEqual(icons, platform === "darwin" ? [path.join(src, "stackos-splash.png")] : []);
}

async function main() {
  const mainSource = fs.readFileSync(path.join(__dirname, "..", "src", "main.js"), "utf8");
  await checkDockIcon(mainSource, "darwin");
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

    const currentWithFailedMcpRepair = await service.prepareInstalledVersion({
      version: "1.0.0",
      userDataPath,
      payloadInfo: payloadB,
      repairPreparedInstallBeforeReady: true,
      installOrRepairFn: okInstall,
      repairMcpRegistrationsFn: async () => ({
        ok: false,
        phase: "external-registration",
        stderr: "Claude unavailable"
      })
    });
    assert.equal(currentWithFailedMcpRepair.ok, false);
    assert.equal(currentWithFailedMcpRepair.skipped, true);
    assert.equal(currentWithFailedMcpRepair.externalRepair.ok, false);
    assert.equal(currentWithFailedMcpRepair.phase, "external-registration");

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
    // partial result is a failed continuation even after its global fence clears.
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
  console.log(JSON.stringify(${JSON.stringify(partialReceipt)}));
  console.error("Managed upgrade: upgrade-partial-fixture has held task held-task handoff original; after repair use stackos finish-upgrade --upgrade-id upgrade-partial-fixture.");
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
    assert.deepEqual(JSON.parse(partialInstall.start.stdout), partialReceipt);
    assert.match(partialInstall.start.stderr, /finish-upgrade --upgrade-id upgrade-partial-fixture/);
    assert.deepEqual(service.readInstallState(failedUpgradeUserDataPath), lastGoodState);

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
