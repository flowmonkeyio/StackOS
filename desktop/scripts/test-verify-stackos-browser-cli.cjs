"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { verifyStackosBrowserCli } = require("./verify-stackos-browser-cli.cjs");

const fixtureRoot = fs.mkdtempSync(path.join(os.tmpdir(), "stackos-browser-cli-verifier-test-"));
const cliPath = path.join(fixtureRoot, "bin", "stackos.browser");
fs.mkdirSync(path.dirname(cliPath));
fs.writeFileSync(cliPath, "#!/bin/sh\nexit 0\n", { encoding: "utf8", mode: 0o755 });
const driver = path.join(fixtureRoot, ".venv/lib/python3.12/site-packages/playwright/driver");
const nodePath = path.join(driver, "node");
const driverCli = path.join(driver, "package", "cli.js");
fs.mkdirSync(path.dirname(driverCli), { recursive: true });
fs.writeFileSync(driverCli, "");
const version = { status: 0, stdout: "Version 1.66.0\n" };

try {
  assert.throws(() => verifyStackosBrowserCli(cliPath), /Expected one packaged Playwright driver/);
  fs.writeFileSync(nodePath, "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  assert.throws(() => verifyStackosBrowserCli(cliPath), /did not report the pinned version/);
  const embedded = path.join(driver, "package", ".local-browsers");
  fs.mkdirSync(embedded);
  assert.throws(() => verifyStackosBrowserCli(cliPath), /must not bundle/);
  fs.rmdirSync(embedded);
  let observedCwd;
  verifyStackosBrowserCli(cliPath, {
    spawnSync(command, args, options) {
      if (command === nodePath) {
        assert.deepEqual(args, [driverCli, "--version"]);
        return version;
      }
      assert.equal(command, cliPath);
      assert.deepEqual(args, ["--help"]);
      assert.notEqual(options.cwd, fixtureRoot);
      assert.equal(options.env.PYTHONPATH, options.cwd);
      assert.equal(options.env.PYTHONHOME, path.join(options.cwd, "invalid-python-home"));
      assert.equal(options.env.VIRTUAL_ENV, path.join(options.cwd, "invalid-venv"));
      assert.equal(fs.existsSync(path.join(options.cwd, "stackos", "__init__.py")), true);
      observedCwd = options.cwd;
      return {
        status: 2,
        stdout: "",
        stderr: "Usage: stackos.browser --session <full-session-ref> [native browse arguments...]\n"
      };
    }
  });
  assert.equal(fs.existsSync(observedCwd), false);

  for (const forbidden of ["browser-runtime", "playwright-browsers", "bin/bun", "bin/browse", "gstack", "browsers"]) {
    const leftover = path.join(fixtureRoot, forbidden);
    fs.writeFileSync(leftover, "stale payload");
    assert.throws(() => verifyStackosBrowserCli(cliPath), /must not bundle/);
    fs.unlinkSync(leftover);
  }

  assert.throws(
    () =>
      verifyStackosBrowserCli(cliPath, {
        spawnSync(command) {
          if (command === nodePath) return version;
          return { status: 0, stdout: "", stderr: "" };
        }
      }),
    /expected usage exit 2/
  );

  assert.throws(
    () =>
      verifyStackosBrowserCli(cliPath, {
        spawnSync(command) {
          if (command === nodePath) return version;
          return { status: 2, stdout: "", stderr: "unexpected" };
        }
      }),
    /unexpected usage/
  );
} finally {
  fs.rmSync(fixtureRoot, { recursive: true, force: true });
}

console.log("packaged StackOS browser launcher verifier tests ok");
