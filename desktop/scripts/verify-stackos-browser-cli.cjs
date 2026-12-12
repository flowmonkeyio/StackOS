"use strict";

const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function assertNoBundledBrowser(stackosRoot) {
  for (const entry of ["browser-runtime", "playwright-browsers", "gstack", "browsers", "bin/bun", "bin/browse"]) {
    if (fs.lstatSync(path.join(stackosRoot, entry), { throwIfNoEntry: false })) {
      throw new Error(`StackOS must not bundle ${entry}. Rebuild the desktop payload.`);
    }
  }
}

function playwrightDriver(stackosRoot) {
  const lib = path.join(stackosRoot, ".venv", "lib");
  const drivers = fs.readdirSync(lib)
    .filter((name) => /^python3\.\d+$/.test(name))
    .map((name) => path.join(lib, name, "site-packages", "playwright", "driver"))
    .filter((driver) => fs.existsSync(path.join(driver, "node")));
  if (drivers.length !== 1) {
    throw new Error(`Expected one packaged Playwright driver, found ${drivers.length}`);
  }
  const node = path.join(drivers[0], "node");
  const cli = path.join(drivers[0], "package", "cli.js");
  if (fs.existsSync(path.join(drivers[0], "package", ".local-browsers"))) {
    throw new Error("StackOS must not bundle Playwright browser downloads");
  }
  if (!fs.lstatSync(node).isFile() || !fs.statSync(cli).isFile()) {
    throw new Error("Packaged Playwright driver is incomplete");
  }
  fs.accessSync(node, fs.constants.X_OK);
  return { node, cli };
}

function verifyStackosBrowserCli(cliPath, options = {}) {
  const resolvedCliPath = path.resolve(cliPath);
  assertNoBundledBrowser(path.dirname(path.dirname(resolvedCliPath)));
  const spawn = options.spawnSync || spawnSync;
  if (!fs.existsSync(resolvedCliPath)) {
    throw new Error(`packaged StackOS browser launcher is missing: ${resolvedCliPath}`);
  }
  if ((fs.statSync(resolvedCliPath).mode & 0o111) === 0) {
    throw new Error(`packaged StackOS browser launcher is not executable: ${resolvedCliPath}`);
  }

  const driver = playwrightDriver(path.dirname(path.dirname(resolvedCliPath)));
  const driverResult = spawn(driver.node, [driver.cli, "--version"], {
    env: { PATH: "/usr/bin:/bin" },
    encoding: "utf8",
    timeout: 15000,
    shell: false
  });
  if (driverResult.error || driverResult.status !== 0 || !/^Version 1\.66\.0\s*$/.test(driverResult.stdout)) {
    throw new Error("Packaged Playwright driver did not report the pinned version");
  }

  const smokeCwd = fs.mkdtempSync(path.join(os.tmpdir(), "stackos-browser-cli-smoke-"));
  const shadowPackage = path.join(smokeCwd, "stackos");
  fs.mkdirSync(shadowPackage);
  fs.writeFileSync(
    path.join(shadowPackage, "__init__.py"),
    'raise RuntimeError("ambient StackOS package was imported")\n',
    "utf8"
  );
  try {
    const result = spawn(resolvedCliPath, ["--help"], {
      cwd: smokeCwd,
      env: {
        ...process.env,
        PYTHONHOME: path.join(smokeCwd, "invalid-python-home"),
        PYTHONPATH: smokeCwd,
        VIRTUAL_ENV: path.join(smokeCwd, "invalid-venv")
      },
      encoding: "utf8",
      shell: false
    });
    if (result.error) {
      throw new Error(`packaged StackOS browser launcher could not start: ${result.error.message}`);
    }
    if (result.status !== 2) {
      const detail = String(result.stderr || result.stdout || "").trim();
      throw new Error(
        `packaged StackOS browser launcher expected usage exit 2, received ${result.status}: ` +
          `${detail || "no output"}`
      );
    }
    const stderr = String(result.stderr || "");
    if (!stderr.includes("Usage: stackos.browser --session <full-session-ref>")) {
      throw new Error(`packaged StackOS browser launcher reported unexpected usage: ${stderr}`);
    }
  } finally {
    fs.rmSync(smokeCwd, { recursive: true, force: true });
  }
}

function main(argv) {
  if (argv.length !== 1) {
    console.error("usage: node scripts/verify-stackos-browser-cli.cjs <cli-path>");
    return 2;
  }
  try {
    verifyStackosBrowserCli(argv[0]);
    console.log("packaged StackOS browser launcher smoke ok");
    return 0;
  } catch (error) {
    console.error(error instanceof Error ? error.message : String(error));
    return 1;
  }
}

if (require.main === module) {
  process.exitCode = main(process.argv.slice(2));
}

module.exports = {
  assertNoBundledBrowser,
  playwrightDriver,
  main,
  verifyStackosBrowserCli
};
