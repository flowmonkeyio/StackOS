"use strict";

const { spawnSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { assertNoBundledBrowser, playwrightDriver } = require("./verify-stackos-browser-cli.cjs");

const desktopDir = path.resolve(__dirname, "..");

function isTruthy(value) {
  return ["1", "true", "yes", "on"].includes(String(value || "").toLowerCase());
}

function run(command, args) {
  const result = spawnSync(command, args, {
    cwd: desktopDir,
    stdio: "inherit",
    shell: false
  });
  if (result.error) {
    throw result.error;
  }
  if (result.status !== 0) {
    throw new Error(`${command} ${args.join(" ")} failed with ${result.status}`);
  }
}

function runCapture(command, args) {
  const result = spawnSync(command, args, {
    cwd: desktopDir,
    encoding: "utf8",
    shell: false
  });
  if (result.error) {
    throw result.error;
  }
  if (result.status !== 0) {
    return "";
  }
  return `${result.stdout || ""}${result.stderr || ""}`;
}

function signingIdentity() {
  if (isTruthy(process.env.STACKOS_UNSIGNED_DEV)) {
    return null;
  }
  const cscName = String(process.env.CSC_NAME || "").trim();
  if (cscName) {
    return /^Developer ID Application:/i.test(cscName)
      ? cscName
      : `Developer ID Application: ${cscName}`;
  }
  const canDiscover =
    process.env.CSC_LINK || String(process.env.STACKOS_ALLOW_SIGNING_AUTO_DISCOVERY || "") === "1";
  if (canDiscover) {
    const identities = developerIdIdentities();
    if (identities.length === 1) {
      return identities[0];
    }
    throw new Error(
      `expected exactly one Developer ID Application identity for auto-discovery, found ${identities.length}`
    );
  }
  return null;
}

function developerIdIdentities() {
  const output = runCapture("security", ["find-identity", "-v", "-p", "codesigning"]);
  const identities = [];
  for (const line of output.split(/\r?\n/)) {
    const match = line.match(/"([^"]*Developer ID Application:[^"]+)"/);
    if (match) {
      identities.push(match[1]);
    }
  }
  return identities;
}

function walkFiles(root) {
  const out = [];
  for (const entry of fs.readdirSync(root, { withFileTypes: true })) {
    const fullPath = path.join(root, entry.name);
    if (entry.isDirectory()) {
      walkFiles(fullPath).forEach((filePath) => out.push(filePath));
    } else if (entry.isFile()) {
      out.push(fullPath);
    }
  }
  return out;
}

function bundledMachOFiles(stackosRoot) {
  // file(1) emits multiple lines per universal binary, even for one slice.
  // Check magic first to avoid spawning a process for each Python source file.
  const magic = new Set([
    0xfeedface, 0xcefaedfe, 0xfeedfacf, 0xcffaedfe,
    0xcafebabe, 0xbebafeca, 0xcafebabf, 0xbfbafeca
  ]);
  const header = Buffer.alloc(4);
  return walkFiles(stackosRoot).filter(filePath => {
    const fd = fs.openSync(filePath, "r");
    try {
      if (fs.readSync(fd, header, 0, 4, 0) !== 4 || !magic.has(header.readUInt32BE())) return false;
    } finally {
      fs.closeSync(fd);
    }
    const kind = runCapture("file", ["-b", filePath]);
    if (!kind) throw new Error(`Cannot identify native file ${filePath}`);
    return kind.includes("Mach-O");
  }).sort((a, b) => b.length - a.length);
}

function verifyMacFloor(binary, minimum, inspect = runCapture) {
  const loadCommands = inspect("otool", ["-arch", "arm64", "-l", binary]);
  const match = loadCommands.match(/\bminos\s+([\d.]+)/)
    || loadCommands.match(/LC_VERSION_MIN_MACOSX\s+cmdsize\s+\d+\s+version\s+([\d.]+)/);
  if (!match) throw new Error(`Missing macOS deployment target for ${binary}`);
  const floor = minimum.split(".").map(Number);
  const required = match[1].split(".").map(Number);
  for (let i = 0; i < floor.length; i++) {
    const delta = (required[i] || 0) - floor[i];
    if (delta < 0) return;
    if (delta > 0) throw new Error(`${binary} requires macOS ${match[1]} above ${minimum}`);
  }
}

function refreshTdlibLibraryDigest(stackosRoot) {
  const runtimeRoot = path.join(stackosRoot, "telegram-tdlib-runtime");
  const manifestPath = path.join(runtimeRoot, "manifest.json");
  if (!fs.existsSync(runtimeRoot)) {
    throw new Error(`packaged TDLib runtime is missing at ${runtimeRoot}`);
  }
  if (!fs.existsSync(manifestPath)) {
    throw new Error(`packaged TDLib runtime manifest is missing at ${manifestPath}`);
  }
  let manifest;
  try {
    manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  } catch (error) {
    throw new Error(`packaged TDLib runtime manifest is invalid: ${error.message}`);
  }
  const relativeLibraryPath = manifest?.library?.path;
  if (relativeLibraryPath !== "lib/libtdjson.dylib") {
    throw new Error("packaged TDLib runtime manifest has an unexpected library path");
  }
  const libraryPath = path.resolve(runtimeRoot, relativeLibraryPath);
  if (!libraryPath.startsWith(`${runtimeRoot}${path.sep}`) || !fs.statSync(libraryPath).isFile()) {
    throw new Error(`packaged TDLib library is missing at ${libraryPath}`);
  }
  manifest.library.sha256 = crypto.createHash("sha256").update(fs.readFileSync(libraryPath)).digest("hex");
  fs.writeFileSync(manifestPath, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
}

module.exports = async function signStackosRuntime(context) {
  if (context.electronPlatformName !== "darwin") {
    return;
  }

  const pkg = JSON.parse(fs.readFileSync(path.join(desktopDir, "package.json"), "utf8"));
  const productName = pkg.build?.productName || pkg.productName || pkg.name;
  const appPath = path.join(context.appOutDir, `${productName}.app`);
  const stackosRoot = path.join(appPath, "Contents", "Resources", "stackos");
  assertNoBundledBrowser(stackosRoot);
  const pythonPath = path.join(stackosRoot, ".venv", "bin", "python");
  const pythonLibDir = path.join(stackosRoot, ".venv", "lib");
  const pythonLibs = fs.existsSync(pythonLibDir)
    ? fs.readdirSync(pythonLibDir).filter((entry) => /^libpython.*\.dylib$/.test(entry))
    : [];

  if (!fs.existsSync(pythonPath) && !fs.existsSync(stackosRoot)) {
    return;
  }
  if (!fs.existsSync(pythonPath)) {
    throw new Error(`packaged Python executable is missing at ${pythonPath}`);
  }
  if (pythonLibs.length !== 1) {
    throw new Error(`expected exactly one packaged libpython dylib, found ${pythonLibs.length}`);
  }

  const driver = playwrightDriver(stackosRoot);
  const binaries = bundledMachOFiles(stackosRoot);
  for (const binary of binaries) verifyMacFloor(binary, pkg.build.mac.minimumSystemVersion);
  const identity = signingIdentity();
  if (!identity) {
    return;
  }

  const signingArgs = ["--force", "--sign", identity, "--timestamp", "--options", "runtime"];
  for (const filePath of binaries) {
    if (filePath !== driver.node) {
      run("codesign", [...signingArgs, filePath]);
    }
  }
  run("codesign", [
    ...signingArgs, "--entitlements", path.join(__dirname, "playwright-driver-entitlements.plist"),
    driver.node
  ]);
  run("codesign", ["--verify", "--strict", driver.node]);
  run(driver.node, [driver.cli, "--version"]);

  // Exclude only the driver and libtdjson from electron-builder's second
  // signing pass so it preserves the JIT entitlement and the TDLib digest.
  run("codesign", [
    "--verify",
    "--strict",
    path.join(stackosRoot, "telegram-tdlib-runtime", "lib", "libtdjson.dylib")
  ]);
  refreshTdlibLibraryDigest(stackosRoot);
};

module.exports.refreshTdlibLibraryDigest = refreshTdlibLibraryDigest;
module.exports.verifyMacFloor = verifyMacFloor;
