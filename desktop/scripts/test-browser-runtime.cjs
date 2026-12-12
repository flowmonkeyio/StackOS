"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFileSync } = require("node:child_process");

const desktopDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(desktopDir, "..");
const payload = fs.readFileSync(path.join(desktopDir, "scripts", "build-stackos-payload.sh"), "utf8");
const service = fs.readFileSync(path.join(desktopDir, "src", "service.js"), "utf8");
const signer = fs.readFileSync(
  path.join(desktopDir, "scripts", "sign-stackos-runtime-mac.cjs"),
  "utf8"
);
const runtime = fs.readFileSync(path.join(repoRoot, "stackos", "browser", "runtime.py"), "utf8");
const distribution = fs.readFileSync(path.join(repoRoot, "stackos", "browser", "distribution.py"), "utf8");
const bunEntitlements = path.join(desktopDir, "scripts", "bun-entitlements.plist");

// Execute the builder's selector in isolation: exact maintenance default and
// operator overrides must both reach the existing uv interpreter selection.
const pythonSelector = payload.match(/^PYTHON_VERSION=.*$/m)?.[0];
assert.ok(pythonSelector, "payload builder must select its Python version");
for (const [override, expected] of [["", "3.12.16"], ["3.13.11", "3.13.11"]]) {
  const selected = execFileSync("bash", ["-c", `${pythonSelector}\nprintf '%s' "$PYTHON_VERSION"`], {
    env: { ...process.env, STACKOS_DESKTOP_PYTHON: override },
    encoding: "utf8",
  });
  assert.equal(selected, expected);
}

assert.doesNotMatch(payload, /ensure_(gstack|browser)_runtime|install-browser|playwright install/);
assert.match(payload, /bin\/stackos\.browser/);
assert.match(payload, /verify-stackos-browser-cli\.cjs/);
assert.doesNotMatch(payload, /ensure_chromium_runtime/);
assert.doesNotMatch(service, /PLAYWRIGHT_BROWSERS_PATH/);
assert.match(signer, /bundledMachOFiles/);
assert.match(signer, /assertNoBundledBrowser/);
assert.doesNotMatch(signer, /browserAppBundles|browserSigningTargets|bun-entitlements/);
assert.doesNotMatch(signer, /Chromium\.app/);
assert.match(signer, /codesign/);
assert.match(runtime, /packaged_stackos_root/);
assert.match(distribution, /browser_runtime_root/);
assert.match(distribution, /chromium_executable_path/);
assert.match(signer, /playwright-driver-entitlements\.plist/);
assert.match(service, /--browser-launcher-only/);
assert.match(
  fs.readFileSync(path.join(desktopDir, "scripts", "build-mac.mjs"), "utf8"),
  /verify-stackos-browser-cli\.cjs/
);
assert.equal(fs.existsSync(bunEntitlements), false);
assert.ok(
  fs.existsSync(path.join(desktopDir, "scripts", "verify-stackos-browser-cli.cjs")),
  "packaged browser launcher verifier must ship with desktop scripts"
);

const main = fs.readFileSync(path.join(desktopDir, "src", "main.js"), "utf8");
assert.match(main, /if \(!ready\.ok\) \{[^}]*return;\s*\}\s*void service\.prepareBrowserRuntime\(\);/);

async function checkBrowserPreparation() {
  const lifecycle = require("../src/service");
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "browser-preparation-"));
  const payloadRoot = path.join(root, "stackos");
  const executable = path.join(payloadRoot, "bin", "stackos");
  const calls = path.join(root, "calls");
  const originalEnv = { ...process.env };
  const resourcesPath = process.resourcesPath;
  try {
    fs.mkdirSync(path.dirname(executable), { recursive: true });
    fs.writeFileSync(executable, `#!/bin/sh
set -eu
test "$STACKOS_PACKAGED_CLI" = "$0"
echo "$*|$STACKOS_DATA_DIR" >> "$HOME/calls"
test -e "$HOME/online"
`, { mode: 0o755 });
    process.resourcesPath = root;
    process.env.HOME = root;
    process.env.STACKOS_DATA_DIR = path.join(root, "custom data");
    delete process.env.STACKOS_DESKTOP_CLI;
    assert.equal(lifecycle.prepareBrowserRuntime(), null);
    lifecycle.setPackagedRuntime(true);
    const first = lifecycle.prepareBrowserRuntime();
    assert.equal(lifecycle.prepareBrowserRuntime(), first);
    assert.equal((await first).ok, false);
    fs.writeFileSync(path.join(root, "online"), "");
    assert.equal((await lifecycle.prepareBrowserRuntime()).ok, true);
    const expected = "install-browser|" + process.env.STACKOS_DATA_DIR + "\n";
    assert.equal(fs.readFileSync(calls, "utf8"), expected.repeat(2));
    process.env.STACKOS_DESKTOP_CLI = executable;
    assert.equal(lifecycle.prepareBrowserRuntime(), null);
  } finally {
    lifecycle.setPackagedRuntime(false);
    process.resourcesPath = resourcesPath;
    process.env = originalEnv;
    fs.rmSync(root, { recursive: true, force: true });
  }
}

checkBrowserPreparation().then(() => console.log("desktop browser runtime contract test ok"))
  .catch((error) => { console.error(error); process.exitCode = 1; });
