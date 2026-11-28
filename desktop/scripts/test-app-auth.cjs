"use strict";
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const servicePath = require.resolve("../src/service");
const selected = "http://127.0.0.1:19940";
const { resolveStackosDeepLink } = require('../src/deep-links');
assert.equal(resolveStackosDeepLink('stackos://sign-in', selected), selected + '/sign-in');
for (const target of ['stackos://sign-in?token=x', 'stackos://sign-in#token', 'stackos://user@sign-in', 'stackos://sign-in:19940', 'https://sign-in']) {
  assert.equal(resolveStackosDeepLink(target, selected), null, target);
}
process.env.STACKOS_SERVER_URL = selected;
const service = require(servicePath);
assert.equal(service.APP_URL, service.DAEMON_URL);
assert.equal(service.isAppUrl(`${selected}/api/v1/auth/callback?type=signup`), false);
for (const target of ["http://localhost:19940/", "http://127.0.0.1:19941/", "https://127.0.0.1:19940/", "http://user@127.0.0.1:19940/"]) {
  assert.equal(service.isAppUrl(target), false, target);
}
for (const target of ["", "http://example.test", "https://example.test/path", "https://user@example.test/", "https://example.test/?x=1"]) {
  const result = spawnSync(process.execPath, ["-e", `require(${JSON.stringify(servicePath)})`], {
    env: { ...process.env, STACKOS_SERVER_URL: target }, encoding: "utf8"
  });
  assert.notEqual(result.status, 0, target);
}
async function checkAdmission() {
  await assert.rejects(service.configureSelectedRuntime(), /private runtime environment/);
  assert.equal((await service.prepareConnectedRuntime()).ok, false);
  console.log("Desktop selected-origin auth checks passed");
}
async function checkRuntimeStartup() {
  const childProcess = require("node:child_process");
  const http = require("node:http");
  const { EventEmitter } = require("node:events");
  const originalSpawn = childProcess.spawn;
  const originalGet = http.get;
  const originalHost = process.env.STACKOS_HOST;
  const originalPort = process.env.STACKOS_PORT;
  const commands = [];
  const config = {
    process_role: "runtime", environment_id: "desktop-startup-proof",
    server_url: "http://127.0.0.1:19950", host: "127.0.0.1", port: 19951,
    state_dir: "/private/tmp/stackos-desktop-startup-proof/state"
  };
  delete process.env.STACKOS_SERVER_URL;
  delete process.env.STACKOS_HOST;
  delete process.env.STACKOS_PORT;
  process.env.STACKOS_ENV_FILE = "/private/tmp/stackos-desktop-startup-proof/runtime.env";
  let failConfig = false;
  let healthCalls = 0;
  let wrongTarget = false;
  try {
    childProcess.spawn = (_command, args, options) => {
      const cliArgs = args.slice(args.indexOf("stackos") + 1);
      // Repo Python uses -m stackos; packaged commands have no prefix.
      const actual = args.includes("-m") ? cliArgs : args;
      commands.push(actual);
      assert.equal(options.env.STACKOS_ENV_FILE, process.env.STACKOS_ENV_FILE);
      // Before runtime-config and after its parsed listener is applied, do not
      // generate field overrides. Inherited genuine conflicts remain intact.
      assert.equal(options.env.STACKOS_HOST, process.env.STACKOS_HOST);
      assert.equal(options.env.STACKOS_PORT, process.env.STACKOS_PORT);
      const child = new EventEmitter();
      child.stdout = new EventEmitter();
      child.stderr = new EventEmitter();
      child.kill = () => {};
      process.nextTick(() => {
        if (actual[0] === "runtime-config" && !failConfig) {
          child.stdout.emit("data", Buffer.from(JSON.stringify(config)));
        }
        child.emit("close", failConfig ? 1 : 0, null);
      });
      return child;
    };
    http.get = (url, callback) => {
      assert.equal(url, "http://127.0.0.1:19951/api/v1/health?readiness=local");
      const request = new EventEmitter();
      request.setTimeout = () => {};
      request.destroy = () => {};
      process.nextTick(() => {
        const response = new EventEmitter();
        response.statusCode = healthCalls++ === 0 ? 503 : 200;
        response.setEncoding = () => {};
        callback(response);
        response.emit("data", JSON.stringify({ ...config,
          environment_id: wrongTarget ? "foreign" : config.environment_id }));
        response.emit("end");
      });
      return request;
    };
    await service.configureSelectedRuntime();
    assert.equal(service.APP_URL, "http://127.0.0.1:19951/");
    assert.equal(service.SERVER_URL, `${config.server_url}/`);
    assert.equal(service.DAEMON_URL, "http://127.0.0.1:19951/");
    assert.equal(service.HEALTH_URL, "http://127.0.0.1:19951/api/v1/health?readiness=local");
    assert.equal(service.daemonLogPath(), `${config.state_dir}/daemon.log`);
    assert.equal(service.authTokenPath(), `${config.state_dir}/auth.token`);
    assert.equal(service.isAppUrl(selected), false);
    const ready = await service.prepareConnectedRuntime();
    assert.equal(ready.ok, true);
    assert.deepEqual(commands.map((args) => args[0]), ["runtime-config", "install", "start"]);
    assert.deepEqual(commands[1], ["install", "--mcp-only", "--skip-doctor"]);
    wrongTarget = true;
    assert.equal((await service.checkHealth()).ok, false);
    failConfig = true;
    await assert.rejects(service.configureSelectedRuntime(), /private runtime environment/);
    assert.equal(commands.at(-1)[0], "runtime-config");
    process.env.STACKOS_HOST = "127.0.0.2";
    process.env.STACKOS_PORT = "29999";
    await service.runStackos(["runtime-config"]);
    console.log("Desktop runtime startup and wrong-target refusal checks passed");
  } finally {
    childProcess.spawn = originalSpawn;
    http.get = originalGet;
    delete process.env.STACKOS_ENV_FILE;
    if (originalHost === undefined) delete process.env.STACKOS_HOST;
    else process.env.STACKOS_HOST = originalHost;
    if (originalPort === undefined) delete process.env.STACKOS_PORT;
    else process.env.STACKOS_PORT = originalPort;
  }
}

function checkStandaloneListenerEnvironment() {
  const script = `
    const assert = require('node:assert/strict');
    const { EventEmitter } = require('node:events');
    require('node:child_process').spawn = (_command, _args, options) => {
      assert.equal(options.env.STACKOS_ENV_FILE, undefined);
      assert.equal(options.env.STACKOS_HOST, '127.0.0.7');
      assert.equal(options.env.STACKOS_PORT, '19961');
      const child = new EventEmitter();
      child.stdout = new EventEmitter(); child.stderr = new EventEmitter(); child.kill = () => {};
      process.nextTick(() => child.emit('close', 0, null));
      return child;
    };
    const service = require(${JSON.stringify(servicePath)});
    assert.equal(service.DAEMON_URL, 'http://127.0.0.7:19961/');
    assert.equal(service.APP_URL, service.DAEMON_URL);
    assert.equal(service.HEALTH_URL, service.DAEMON_URL + 'api/v1/health');
    service.runStackos(['--version']).then(result => assert.equal(result.ok, true))
      .catch(error => { console.error(error); process.exitCode = 1; });
  `;
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('STACKOS_')));
  const result = spawnSync(process.execPath, ['-e', script], { encoding: 'utf8',
    env: { ...env, STACKOS_DESKTOP_DAEMON_HOST: '127.0.0.7', STACKOS_DESKTOP_DAEMON_PORT: '19961' } });
  assert.equal(result.status, 0, result.stderr);
  console.log('Standalone custom listener environment checks passed');
}
async function checkConnectedAvailabilityStartup() {
  const fs = require("node:fs");
  const path = require("node:path");
  const vm = require("node:vm");
  const { EventEmitter } = require("node:events");
  const source = fs.readFileSync(path.join(__dirname, "../src/main.js"), "utf8");
  const { createAvailabilityController } = require("../src/availability");

  const local = "http://127.0.0.1:19951";
  function startup({ runtime = { ok: true } } = {}) {
    const events = [];
    const handlers = new Map();
    const frame = { url: local + '/sign-in' };
    const contents = { mainFrame: frame };
    const app = new EventEmitter();
    const powerMonitor = new EventEmitter();
    app.whenReady = () => new Promise(() => {}); // This focused caller check skips window startup.
    const selectedService = {
      SERVER_URL: selected + "/", APP_URL: local + "/",
      isAppUrl: (url) => new URL(url).origin === local,
      prepareConnectedRuntime: async () => { events.push("runtime-ready"); return runtime; },
      openDesktopAvailability: () => {
        events.push("availability-opened");
        return { close() { events.push("availability-closed"); } };
      }
    };
    const context = vm.createContext({
      console: { warn() {} }, process, URL, setTimeout, clearTimeout,
      require(name) {
        if (name === "electron") return { app, powerMonitor,
          ipcMain: { handle(name, handler) { handlers.set(name, handler); } },
          shell: { openExternal: async (url) => events.push('external:' + url) } };
        if (name === "./service") return selectedService;
        if (name === "./availability") return { createAvailabilityController };
        if (name.startsWith("node:")) return require(name);
        return {}; // Unused notification/update/UI boundaries.
      },
      recordLoad: async (url) => events.push("loaded:" + url),
      bridgeContents: contents,
      recordFailure: async () => events.push("server-failed")
    });
    vm.runInContext(source + `
      mainWindow = { loadURL: recordLoad, webContents: bridgeContents };
      loadFailure = recordFailure;
      availabilityController = createAvailabilityController({ app, powerMonitor, service });
      globalThis.startup = prepareAndLoadStackOS;
    `, context, { filename: "desktop/src/main.js" });
    return { run: context.startup, events, app, powerMonitor,
      account: (flow, sender = contents, senderFrame = frame) => handlers.get('stackos:open-account')({ sender, senderFrame }, flow),
      frame };
  }

  const ready = startup();
  await ready.run();
  assert.deepEqual(ready.events, ["runtime-ready", "availability-opened", "loaded:" + local + "/"]);
  await ready.run();
  assert.equal(ready.events.filter(event => event === "availability-opened").length, 1);
  ready.powerMonitor.emit("suspend");
  assert.equal(ready.events.at(-1), "availability-closed");
  ready.powerMonitor.emit("resume");
  assert.equal(ready.events.filter(event => event === "availability-opened").length, 2);
  ready.app.emit("before-quit");
  assert.equal(ready.events.at(-1), "availability-closed");

  for (const runtime of [{ ok: false }]) {
    const unavailable = startup({ runtime });
    await unavailable.run();
    unavailable.powerMonitor.emit("resume");
    assert.deepEqual(unavailable.events, ["runtime-ready", "server-failed"]);
  }
  const account = startup();
  await account.account('register');
  assert.equal(account.events.at(-1), 'external:' + selected + '/sign-in?flow=register&client=desktop');
  await assert.rejects(account.account('unknown'));
  await assert.rejects(account.account('recover', {}));
  await assert.rejects(account.account('recover', undefined, {url:selected + '/sign-in'}));
  account.frame.url = 'http://localhost:19940/sign-in';
  await assert.rejects(account.account('recover'));
  assert.equal(account.events.length, 1);
  console.log("Connected main-process startup availability and refusal checks passed");
}

async function checkWindowStartupNavigation() {
  const fs = require('node:fs');
  const path = require('node:path');
  const vm = require('node:vm');
  const { EventEmitter } = require('node:events');
  const source = fs.readFileSync(path.join(__dirname, '../src/main.js'), 'utf8');
  const local = 'http://127.0.0.1:19951/';
  const tick = () => new Promise(resolve => setImmediate(resolve));
  for (const failure of [null, 'splash', 'workspace', 'workspace-aborted']) {
    const loads = [], errors = [], dialogs = [], unhandled = [];
    let pending, window, runtimeCalls = 0;
    const onUnhandled = error => unhandled.push(error);
    process.on('unhandledRejection', onUnhandled);
    try {
      const app = new EventEmitter();
      app.whenReady = () => Promise.resolve();
      app.isReady = () => true;
      app.setName = app.setAsDefaultProtocolClient = () => {};
      app.getPath = () => '/private/tmp/stackos-window-startup-test';
      class Window {
        static getAllWindows() { return window?.destroyed ? [] : [window]; }
        constructor() {
          window = this;
          this.webContents = { setWindowOpenHandler() {}, on() {},
            executeJavaScript: async () => false };
        }
        isDestroyed() { return Boolean(this.destroyed); }
        show() {}
        focus() {}
        loadURL(url) {
          loads.push(url);
          if (pending) {
            pending.reject(new Error('ERR_ABORTED (-3): superseded navigation'));
          }
          return new Promise((resolve, reject) => { pending = { resolve, reject, url }; });
        }
      }
      const service = {
        SERVER_URL: selected, APP_URL: local,
        setPackagedRuntime() {}, configureSelectedRuntime: async () => {},
        prepareConnectedRuntime: async ({ onProgress }) => {
          runtimeCalls++;
          // The real service can report progress without waiting for its UI.
          onProgress({ phase: 'Preparing runtime', progress: 30 });
          onProgress({ phase: 'Runtime ready', progress: 90 });
          return { ok: true };
        }
      };
      const context = vm.createContext({ process, URL, __dirname: path.join(__dirname, '../src'),
        console: { error: (...args) => errors.push(args) },
        require(name) {
          if (name === 'electron') return { app, BrowserWindow: Window,
            ipcMain: { handle() {} }, Menu: { buildFromTemplate: x => x, setApplicationMenu() {} },
            dialog: { showErrorBox: (...args) => dialogs.push(args) } };
          if (name === './service') return service;
          if (name === './deep-links') return require('../src/deep-links');
          if (name === './menu-template') return { buildApplicationMenuTemplate: () => [] };
          if (name === './updates') return { createUpdateController: () => ({}) };
          if (name === './notifications') return { createNotificationController: () => ({}) };
          if (name === './availability') return { createAvailabilityController: () => ({ start() {} }) };
          if (name.startsWith('node:')) return require(name);
          return {};
        }
      });
      // No replacement of createWindow, mainWindow, loadLoading, loadFailure,
      // prepareAndLoadStackOS, or the app readiness callback.
      vm.runInContext(source, context, { filename: 'desktop/src/main.js' });
      await tick();
      assert.ok(window);
      assert.equal(loads.length, 1, 'initial splash must own navigation until settled');
      assert.equal(runtimeCalls, 0, 'startup must await initial splash');
      if (failure === 'splash') {
        pending.reject(new Error('ERR_FAILED: splash unavailable'));
        pending = null;
      } else {
        // Drive pending loads deterministically; reject if another load starts
        // before its predecessor settles, as Electron does on supersession.
        for (let i = 0; i < 6; i++) {
          const current = pending;
          pending = null;
          if (current) {
            if (failure?.startsWith('workspace') && current.url === local) {
              current.reject(new Error(failure === 'workspace-aborted'
                ? 'ERR_ABORTED (-3): unsolicited navigation failure'
                : 'ERR_CONNECTION_REFUSED: local runtime unavailable'));
            } else current.resolve();
          }
          await tick();
        }
      }
      await tick();
      assert.equal(unhandled.length, 0, 'startup must handle navigation rejection');
      if (failure) {
        assert.ok(errors.length > 0);
        assert.equal(dialogs.length, 1);
        assert.match(dialogs[0][1], /Run Doctor/);
        assert.match(dialogs[0][1], failure === 'splash' ? /ERR_FAILED/
          : failure === 'workspace-aborted' ? /ERR_ABORTED/ : /ERR_CONNECTION_REFUSED/);
      } else {
        assert.equal(loads.at(-1), local);
        assert.equal(loads.length, 4, 'initial splash, two progress loads, then local workspace');
        assert.equal(errors.length, 0);
        assert.equal(dialogs.length, 0);
        // Closing the window and activating the retained app uses the same
        // awaited splash/startup owners, without replacing any of them.
        window.destroyed = true;
        app.emit('activate');
        await tick();
        assert.equal(runtimeCalls, 1);
        assert.ok(pending.url.startsWith('data:text/html'));
        for (let i = 0; i < 6; i++) {
          const current = pending;
          pending = null;
          current?.resolve();
          await tick();
        }
        assert.equal(runtimeCalls, 2);
        assert.equal(loads.at(-1), local);
        // Two accepted local links also join the navigation queue.
        app.emit('open-url', { preventDefault() {} }, 'stackos://sign-in');
        app.emit('open-url', { preventDefault() {} }, 'stackos://sign-in');
        await tick();
        for (let i = 0; i < 3; i++) {
          const current = pending;
          pending = null;
          current?.resolve();
          await tick();
        }
        assert.equal(loads.at(-1), local + 'sign-in');
        assert.equal(errors.length, 0);
        assert.equal(unhandled.length, 0);
      }
    } finally {
      process.removeListener('unhandledRejection', onUnhandled);
    }
  }
  console.log('Actual window/readiness startup navigation ordering and actionable failure checks passed');
}

checkAdmission().then(checkRuntimeStartup).then(checkStandaloneListenerEnvironment).then(checkConnectedAvailabilityStartup).then(checkWindowStartupNavigation)
  .catch((error) => { console.error(error); process.exitCode = 1; });
