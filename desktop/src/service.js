"use strict";

const childProcess = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const DAEMON_HOST = process.env.STACKOS_DESKTOP_DAEMON_HOST || "127.0.0.1";
const DAEMON_PORT = Number.parseInt(process.env.STACKOS_DESKTOP_DAEMON_PORT || "5180", 10);
const DAEMON_URL = `http://${DAEMON_HOST}:${DAEMON_PORT}/`;
const HEALTH_URL = `http://${DAEMON_HOST}:${DAEMON_PORT}/api/v1/health`;
const INSTALL_STATE_FILE = "install-state.json";
const PAYLOAD_BUILD_INFO_FILE = "build-info.json";
const STACKOS_STATE_DIR =
  process.env.STACKOS_STATE_DIR || path.join(os.homedir(), ".local", "state", "stackos");
const AUTH_TOKEN_PATH =
  process.env.STACKOS_DESKTOP_AUTH_TOKEN_PATH || path.join(STACKOS_STATE_DIR, "auth.token");
let packagedRuntime = false;
let browserPreparation = null;
let optionalHostSetup = null;

function isExecutable(filePath) {
  try {
    fs.accessSync(filePath, fs.constants.X_OK);
    return true;
  } catch (_error) {
    return false;
  }
}

function repoRoot() {
  return path.resolve(__dirname, "..", "..");
}

function packagedStackosRoot() {
  if (!process.resourcesPath) {
    return null;
  }
  return path.join(process.resourcesPath, "stackos");
}

function packagedStackosPath() {
  const root = packagedStackosRoot();
  if (!root) {
    return null;
  }
  return path.join(root, "bin", "stackos");
}

function readPackagedBuildInfo() {
  const root = packagedStackosRoot();
  if (!root) {
    return null;
  }
  try {
    const raw = JSON.parse(fs.readFileSync(path.join(root, PAYLOAD_BUILD_INFO_FILE), "utf8"));
    if (!raw || typeof raw !== "object") {
      return null;
    }
    return {
      name: typeof raw.name === "string" ? raw.name : "stackos",
      version: typeof raw.version === "string" ? raw.version : null,
      buildId: typeof raw.buildId === "string" ? raw.buildId : null,
      builtAt: typeof raw.builtAt === "string" ? raw.builtAt : null
    };
  } catch (_error) {
    return null;
  }
}

function resolveStackosCommand() {
  if (process.env.STACKOS_DESKTOP_CLI) {
    return {
      command: process.env.STACKOS_DESKTOP_CLI,
      baseArgs: [],
      mode: "env"
    };
  }

  const packaged = packagedStackosPath();
  if (packaged && isExecutable(packaged)) {
    return {
      command: packaged,
      baseArgs: [],
      mode: "packaged"
    };
  }

  if (packagedRuntime) {
    return {
      command: null,
      baseArgs: [],
      mode: "packaged-missing",
      error: `packaged StackOS CLI is missing or not executable at ${packaged || packagedStackosPath()}`
    };
  }

  const root = repoRoot();
  const venvPython = path.join(root, ".venv", "bin", "python");
  if (isExecutable(venvPython)) {
    return {
      command: venvPython,
      baseArgs: ["-m", "stackos"],
      mode: "repo-venv"
    };
  }

  return {
    command: "stackos",
    baseArgs: [],
    mode: "path"
  };
}

function setPackagedRuntime(value) {
  packagedRuntime = Boolean(value);
}

function trimOutput(value, limit = 12000) {
  if (!value) {
    return "";
  }
  if (value.length <= limit) {
    return value;
  }
  return `${value.slice(0, limit)}\n[trimmed ${value.length - limit} chars]`;
}

function normalizeLifecycleOptions(value, defaultTimeoutSeconds) {
  if (typeof value === "number") {
    return {
      timeoutSeconds: value
    };
  }
  if (value && typeof value === "object") {
    return {
      ...value,
      timeoutSeconds: Number.isFinite(value.timeoutSeconds)
        ? value.timeoutSeconds
        : defaultTimeoutSeconds
    };
  }
  return {
    timeoutSeconds: defaultTimeoutSeconds
  };
}

async function reportProgress(options, phase, progress) {
  if (!options || typeof options.onProgress !== "function") {
    return;
  }
  try {
    await options.onProgress({
      phase,
      progress
    });
  } catch (_error) {
    // Startup progress should never make lifecycle work fail.
  }
}

function reportInstallLineProgress(options, line) {
  const progressByPattern = [
    [/Install mode/i, ["Checking install mode...", 32]],
    [/Bootstrap state ready/i, ["Preparing local state...", 36]],
    [/Database schema/i, ["Updating local database...", 42]],
    [/Browser launcher/i, ["Checking browser launcher...", 48]],
    [/Installed \d+ skills/i, ["Installing agent skills...", 54]],
    [/Installed \d+ plugins/i, ["Installing plugins...", 58]],
    [/marketplace/i, ["Registering plugin marketplace...", 60]],
    [/(Codex|Claude|Gemini|MCP)/i, ["Registering app connections...", 63]],
    [/launchd|autostart/i, ["Installing autostart...", 66]]
  ];
  for (const [pattern, [phase, progress]] of progressByPattern) {
    if (pattern.test(line)) {
      void reportProgress(options, phase, progress);
      return;
    }
  }
}

function createInstallProgressReporter(options) {
  let buffer = "";
  return (chunk) => {
    buffer += chunk;
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() || "";
    for (const line of lines) {
      reportInstallLineProgress(options, line);
    }
  };
}

function escapePlistXml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function hasPreparedLaunchdPlist({
  homeDir = process.env.HOME || os.homedir(),
  root = packagedStackosRoot()
} = {}) {
  if (!root || !homeDir) {
    return false;
  }
  const plistPath = path.join(homeDir, "Library", "LaunchAgents", "com.stackos.daemon.plist");
  let content;
  try {
    content = fs.readFileSync(plistPath, "utf8");
  } catch (_error) {
    return false;
  }
  const expectedDataDir =
    process.env.STACKOS_DATA_DIR || path.join(homeDir, ".local", "share", "stackos");
  const expectedStateDir =
    process.env.STACKOS_STATE_DIR || path.join(homeDir, ".local", "state", "stackos");
  const requiredSnippets = [
    "<string>com.stackos.daemon</string>",
    `<string>${escapePlistXml(path.join(root, ".venv", "bin", "python"))}</string>`,
    "<key>STACKOS_PACKAGED_CLI</key>",
    `<string>${escapePlistXml(path.join(root, "bin", "stackos"))}</string>`,
    "<key>PYTHONHOME</key>",
    `<string>${escapePlistXml(path.join(root, ".venv"))}</string>`,
    "<key>STACKOS_DATA_DIR</key>",
    `<string>${escapePlistXml(expectedDataDir)}</string>`,
    "<key>STACKOS_STATE_DIR</key>",
    `<string>${escapePlistXml(expectedStateDir)}</string>`,
    "<key>STACKOS_HOST</key>",
    `<string>${escapePlistXml(DAEMON_HOST)}</string>`,
    "<key>STACKOS_PORT</key>",
    `<string>${escapePlistXml(String(DAEMON_PORT))}</string>`
  ];
  return requiredSnippets.every((snippet) => content.includes(snippet));
}

function runStackos(args, options = {}) {
  const resolved = resolveStackosCommand();
  const timeoutMs = options.timeoutMs || 120000;
  const abortSignal = options.signal || null;
  const outputLimit = Number.isFinite(options.outputLimit)
    ? Math.max(12000, Math.min(Math.floor(options.outputLimit), 1048576)) : 12000;
  const cwd = options.cwd || repoRoot();
  if (abortSignal && abortSignal.aborted) {
    return Promise.resolve({
      ok: false,
      cancelled: true,
      commandMode: resolved.mode,
      args,
      exitCode: null,
      signal: "SIGTERM",
      stdout: "",
      stderr: "aborted"
    });
  }
  if (resolved.error || !resolved.command) {
    return Promise.resolve({
      ok: false,
      commandMode: resolved.mode,
      args,
      exitCode: null,
      signal: null,
      stdout: "",
      stderr: resolved.error || "StackOS command is not available"
    });
  }
  const env = {
    ...process.env,
    STACKOS_HOST: DAEMON_HOST,
    STACKOS_PORT: String(DAEMON_PORT),
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONNOUSERSITE: "1",
    PYTHONUNBUFFERED: "1"
  };
  if (resolved.mode === "packaged") {
    const root = packagedStackosRoot();
    env.PYTHONHOME = path.join(root, ".venv");
    env.STACKOS_PACKAGED_CLI = packagedStackosPath();
    delete env.PYTHONPATH;
    delete env.VIRTUAL_ENV;
    delete env.__PYVENV_LAUNCHER__;
  }
  return new Promise((resolve) => {
    const child = childProcess.spawn(resolved.command, [...resolved.baseArgs, ...args], {
      cwd,
      env,
      stdio: ["ignore", "pipe", "pipe"]
    });

    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      child.kill("SIGTERM");
    }, timeoutMs);
    const onAbort = () => {
      child.kill("SIGTERM");
    };
    if (abortSignal) {
      if (abortSignal.aborted) {
        onAbort();
      } else {
        abortSignal.addEventListener("abort", onAbort, { once: true });
      }
    }
    const cleanupTimers = () => {
      clearTimeout(timer);
      if (abortSignal) {
        abortSignal.removeEventListener("abort", onAbort);
      }
    };

    child.stdout.on("data", (chunk) => {
      const text = chunk.toString();
      stdout += text;
      if (typeof options.onStdout === "function") {
        options.onStdout(text);
      }
    });
    child.stderr.on("data", (chunk) => {
      const text = chunk.toString();
      stderr += text;
      if (typeof options.onStderr === "function") {
        options.onStderr(text);
      }
    });
    child.on("error", (error) => {
      cleanupTimers();
      resolve({
        ok: false,
        cancelled: Boolean(abortSignal && abortSignal.aborted),
        commandMode: resolved.mode,
        args,
        exitCode: null,
        stdout: "",
        stderr: error.message
      });
    });
    child.on("close", (code, signal) => {
      cleanupTimers();
      const cancelled = Boolean(abortSignal && abortSignal.aborted);
      resolve({
        ok: !cancelled && code === 0,
        cancelled,
        commandMode: resolved.mode,
        args,
        exitCode: code,
        signal,
        stdout: trimOutput(stdout, outputLimit),
        stderr: trimOutput(stderr, outputLimit)
      });
    });
  });
}

function parseDoctorPayload(result) {
  const output = `${result.stdout || ""}\n${result.stderr || ""}`;
  const lines = output
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index];
    if (!line.startsWith("{")) {
      continue;
    }
    try {
      const parsed = JSON.parse(line);
      if (
        parsed &&
        typeof parsed === "object" &&
        typeof parsed.ok === "boolean" &&
        typeof parsed.code === "number" &&
        parsed.checks &&
        typeof parsed.checks === "object"
      ) {
        return parsed;
      }
    } catch (_error) {
      // Keep scanning for the JSON envelope.
    }
  }
  return null;
}

function parseMcpHostStatusPayload(result) {
  const output = `${result.stdout || ""}\n${result.stderr || ""}`;
  const lines = output
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    const line = lines[index];
    if (!line.startsWith("{")) {
      continue;
    }
    try {
      const parsed = JSON.parse(line);
      if (
        parsed &&
        typeof parsed === "object" &&
        typeof parsed.ok === "boolean" &&
        Array.isArray(parsed.hosts)
      ) {
        return parsed;
      }
    } catch (_error) {
      // Keep scanning for the JSON envelope.
    }
  }
  return null;
}

function readinessFromDoctor(result, { installation = false } = {}) {
  const parsed = result.parsed || parseDoctorPayload(result);
  if (!parsed) {
    return {
      ok: false,
      status: "doctor-unparsed",
      code: result.exitCode,
      repair: "run `stackos doctor --json` from a terminal"
    };
  }
  // The CLI owns install policy. A valid diagnosis may have a nonzero strict
  // exit while its installation result succeeds; process failures cannot.
  const diagnosis = installation && parsed.installation !== undefined ? parsed.installation : parsed;
  const valid = diagnosis && typeof diagnosis.ok === "boolean" &&
    Number.isInteger(diagnosis.code) && diagnosis.code >= 0 &&
    diagnosis.ok === (diagnosis.code === 0) &&
    parsed.ok === (parsed.code === 0) &&
    result.exitCode === parsed.code && result.ok === parsed.ok && !result.signal;
  if (!valid) {
    return {
      ok: false,
      status: "doctor-invalid",
      code: result.exitCode,
      repair: "run `stackos doctor --json` from a terminal"
    };
  }
  const provider = parsed.info?.provider_readiness || null;
  return {
    ok: diagnosis.ok,
    status: diagnosis.ok ? "ready" : "needs-repair",
    code: diagnosis.code,
    checks: parsed.checks,
    hosts: parsed.info?.mcp_hosts || [],
    providerReadiness: provider
  };
}

function checkHealth(timeoutMs = 2000, options = {}) {
  const effectiveTimeoutMs =
    typeof timeoutMs === "object" && timeoutMs !== null
      ? Number.isFinite(timeoutMs.timeoutMs)
        ? timeoutMs.timeoutMs
        : 2000
      : timeoutMs;
  const abortSignal =
    typeof timeoutMs === "object" && timeoutMs !== null
      ? timeoutMs.signal || null
      : options?.signal || null;
  if (abortSignal && abortSignal.aborted) {
    return Promise.resolve({
      ok: false,
      cancelled: true,
      error: "aborted"
    });
  }
  return new Promise((resolve) => {
    let settled = false;
    let onAbort = null;
    const finish = (outcome) => {
      if (settled) {
        return;
      }
      settled = true;
      if (abortSignal && onAbort) {
        abortSignal.removeEventListener("abort", onAbort);
      }
      resolve(outcome);
    };
    const req = http.get(HEALTH_URL, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => {
        body += chunk;
      });
      res.on("end", () => {
        if (abortSignal && abortSignal.aborted) {
          finish({
            ok: false,
            cancelled: true,
            error: "aborted"
          });
          return;
        }
        let dbReachable = true;
        if (body.trim()) {
          try {
            const parsed = JSON.parse(body);
            if (
              parsed &&
              typeof parsed === "object" &&
              (parsed.db_status === "unreachable" || parsed.ok === false)
            ) {
              dbReachable = false;
            }
          } catch (_error) {
            // Preserve compatibility with minimal non-JSON health test doubles.
          }
        }
        finish({
          ok: res.statusCode >= 200 && res.statusCode < 300 && dbReachable,
          statusCode: res.statusCode,
          body: trimOutput(body, 2000)
        });
      });
    });

    onAbort = () => {
      req.destroy(new Error("aborted"));
      finish({
        ok: false,
        cancelled: true,
        error: "aborted"
      });
    };
    if (abortSignal) {
      if (abortSignal.aborted) {
        onAbort();
        return;
      }
      abortSignal.addEventListener("abort", onAbort, { once: true });
    }

    req.setTimeout(effectiveTimeoutMs, () => {
      req.destroy(new Error("health check timed out"));
    });
    req.on("error", (error) => {
      finish({
        ok: false,
        cancelled: Boolean(abortSignal && abortSignal.aborted),
        error: error.message
      });
    });
  });
}

function authTokenPath() {
  return AUTH_TOKEN_PATH;
}

function readAuthToken() {
  return fs.readFileSync(authTokenPath(), "utf8").trim();
}

function daemonJsonGet(pathname, { auth = false, timeoutMs = 5000, json } = {}) {
  return new Promise((resolve, reject) => {
    let url;
    try {
      url = new URL(pathname, DAEMON_URL);
    } catch (error) {
      reject(error);
      return;
    }

    const headers = {};
    if (auth) {
      headers.Authorization = `Bearer ${readAuthToken()}`;
    }
    const payload = json === undefined ? null : JSON.stringify(json);
    if (payload !== null) {
      headers["Content-Type"] = "application/json";
      headers["Content-Length"] = Buffer.byteLength(payload);
    }

    const req = http.request(url, { headers, method: payload === null ? "GET" : "POST" }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => {
        body += chunk;
      });
      res.on("end", () => {
        if (res.statusCode < 200 || res.statusCode >= 300) {
          const error = new Error(`StackOS request failed with HTTP ${res.statusCode}`);
          error.statusCode = res.statusCode;
          error.body = trimOutput(body, 2000);
          reject(error);
          return;
        }
        if (!body.trim()) {
          resolve(null);
          return;
        }
        try {
          resolve(JSON.parse(body));
        } catch (error) {
          reject(error);
        }
      });
    });

    req.setTimeout(timeoutMs, () => {
      req.destroy(new Error("StackOS request timed out"));
    });
    req.on("error", reject);
    req.end(payload);
  });
}

function authenticatedJsonGet(pathname, options = {}) {
  return daemonJsonGet(pathname, { ...options, auth: true });
}

function authenticatedJsonPost(pathname, json, options = {}) {
  return daemonJsonGet(pathname, { ...options, json, auth: true });
}

function openDesktopAvailability(onDisconnect) {
  let closed = false;
  const disconnected = () => {
    if (closed) return;
    closed = true;
    req.destroy();
    onDisconnect();
  };
  const req = http.request(new URL("/api/v1/desktop/availability", DAEMON_URL), {
    method: "POST",
    headers: { Authorization: `Bearer ${readAuthToken()}` }
  }, (res) => {
    if (res.statusCode !== 200) {
      res.resume();
      disconnected();
      return;
    }
    req.setTimeout(0); // A live idle connection is presence; no polling/lease.
    res.on("error", disconnected);
    res.on("end", disconnected);
    res.on("close", disconnected);
    res.resume();
  });
  req.on("error", disconnected);
  req.on("close", disconnected);
  req.setTimeout(5000, disconnected); // Header/connect timeout only.
  req.end();
  return {
    close() {
      closed = true;
      req.destroy();
    }
  };
}

async function waitForHealth(timeoutMs = 20000) {
  const startedAt = Date.now();
  let last = await checkHealth();
  while (!last.ok && Date.now() - startedAt < timeoutMs) {
    await new Promise((resolve) => setTimeout(resolve, 500));
    last = await checkHealth();
  }
  return last;
}

async function startDaemon(options = 20) {
  const lifecycle = normalizeLifecycleOptions(options, 20);
  const timeoutSeconds = lifecycle.timeoutSeconds;
  await reportProgress(lifecycle, "Starting local service...", 58);
  const result = await runStackos(["start", "--timeout", String(timeoutSeconds)], {
    timeoutMs: (timeoutSeconds + 5) * 1000
  });
  if (!result.ok) {
    return result;
  }
  await reportProgress(lifecycle, "Waiting for local service...", 72);
  const health = await waitForHealth(timeoutSeconds * 1000);
  return {
    ...result,
    health
  };
}

async function restartDaemon(options = 20) {
  const lifecycle = normalizeLifecycleOptions(options, 20);
  const timeoutSeconds = lifecycle.timeoutSeconds;
  await reportProgress(lifecycle, "Restarting local service...", 62);
  const result = await runStackos(["restart", "--timeout", String(timeoutSeconds)], {
    timeoutMs: (timeoutSeconds + 120) * 1000
  });
  if (!result.ok) {
    return result;
  }
  await reportProgress(lifecycle, "Waiting for local service...", 74);
  const health = await waitForHealth(timeoutSeconds * 1000);
  return {
    ...result,
    health
  };
}

async function prepareUpdate(archivePath) {
  if (typeof archivePath !== "string" || !archivePath.endsWith(".zip")) {
    return { ok: false, reason: "The downloaded ZIP target is unavailable. Download the update again before installing." };
  }
  // Finish any host writes from this build before the updater can replace it.
  if (optionalHostSetup) await optionalHostSetup;
  const result = await runStackos(["prepare-upgrade", "--target-archive", archivePath], {
    timeoutMs: 120000
  });
  const maintenance = parseJsonResult(result);
  return {
    ...result,
    ok: result.ok && (maintenance?.status === "quiesced" || maintenance?.status === "quiescent-bootstrap"),
    reason: result.ok ? null : result.stderr?.trim().split(/\r?\n/)[0] || "Managed upgrade preparation failed; inspect maintenance.upgradeStatus before retrying.",
    maintenance
  };
}

function findBalancedJsonObjectEnd(text, startIndex) {
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let index = startIndex; index < text.length; index += 1) {
    const ch = text[index];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
    } else if (ch === "{") {
      depth += 1;
    } else if (ch === "}") {
      depth -= 1;
      if (depth === 0) {
        return index;
      }
    }
  }
  return -1;
}

function parseLastJsonObject(result) {
  const direct = parseJsonResult(result);
  if (direct && typeof direct === "object" && !Array.isArray(direct)) {
    return direct;
  }
  if (!result || typeof result.stdout !== "string" || !result.stdout.trim()) {
    return null;
  }
  const text = result.stdout;
  let lastParsed = null;
  for (let index = 0; index < text.length; index += 1) {
    if (text[index] !== "{") {
      continue;
    }
    const endIndex = findBalancedJsonObjectEnd(text, index);
    if (endIndex < 0) {
      continue;
    }
    try {
      const parsed = JSON.parse(text.slice(index, endIndex + 1));
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        lastParsed = parsed;
        index = endIndex;
      }
    } catch (_error) {
      // Ignore prose braces and continue scanning forward for real JSON envelopes.
    }
  }
  return lastParsed;
}

function extractUpgradeFailureInfo(payload) {
  if (!payload || typeof payload !== "object") {
    return {
      receipt: null,
      upgradeId: null,
      isPartialHold: false,
      isUpgradePostflightFailure: false,
      isImmediateCrash: false,
      isSlowReadiness: false
    };
  }
  const serviceCmd =
    payload.finishUpgrade ||
    payload.start ||
    payload.restart ||
    payload.externalRepair?.restart ||
    null;
  const installCmd = payload.install || payload.externalRepair?.install || null;
  const receipt = parseLastJsonObject(serviceCmd) || parseLastJsonObject(payload);
  const combinedStderr = [
    payload.finishUpgrade?.stderr,
    payload.start?.stderr,
    payload.restart?.stderr,
    payload.externalRepair?.restart?.stderr,
    payload.stderr
  ]
    .filter((item) => typeof item === "string" && item.trim())
    .join("\n");
  const combinedStdout = [
    installCmd?.stdout,
    serviceCmd?.stdout,
    payload.stdout
  ]
    .filter((item) => typeof item === "string" && item.trim())
    .join("\n");
  const combined = `${combinedStderr}\n${combinedStdout}`;

  const isPartialHold =
    Boolean(
      receipt &&
        (receipt.status === "partial" ||
          receipt.recovery_required === true ||
          (Array.isArray(receipt.checkpoints) &&
            receipt.checkpoints.some((item) => item && item.status === "held")))
    ) ||
    /(?:held checkpoints:|has held task\b|\(status partial\))/i.test(combinedStderr);

  const isUpgradePostflightFailure =
    /(?:continuation remains incomplete|Managed upgrade (?:finishUpgrade|prepareUpgrade|upgradeStatus) failed|target doctor (?:failed|did not complete)|cannot prove source quiescence|worker reservations remain|source lacks the managed-upgrade handshake|preparation did not confirm quiescence)/i.test(
      combinedStderr
    );

  let upgradeId = null;
  if (typeof receipt?.upgrade_id === "string" && /^upgrade-[A-Za-z0-9_-]+$/.test(receipt.upgrade_id)) {
    upgradeId = receipt.upgrade_id;
  } else {
    const idMatch = combined.match(/(?:managed upgrade|upgrade|--upgrade-id)\s+(upgrade-[A-Za-z0-9_-]+)/i);
    if (idMatch) {
      upgradeId = idMatch[1];
    }
  }

  const hasRunningLaunchdState = /\bstate=running\b/i.test(combinedStderr);
  const hasNonZeroExitCode = /\blast_exit_code=(?!0\b|\(never exited\))[A-Za-z0-9_: -]+/i.test(
    combinedStderr
  );
  const isImmediateCrash =
    /(?:daemon exited with code|daemon exited before becoming ready|launchd job exited before readiness)/i.test(
      combinedStderr
    ) ||
    (!hasRunningLaunchdState && hasNonZeroExitCode);

  const healthProbeFailed = Boolean(
    (payload.health && payload.health.ok === false) ||
      (payload.start?.health && payload.start.health.ok === false) ||
      (payload.restart?.health && payload.restart.health.ok === false) ||
      (payload.externalRepair?.restart?.health &&
        payload.externalRepair.restart.health.ok === false)
  );
  const isSlowReadiness =
    /(?:did not become ready|health check timed out|not yet listening|health probe timed out|timed out waiting for)/i.test(
      combinedStderr
    ) || healthProbeFailed;

  return {
    receipt,
    upgradeId,
    isPartialHold,
    isUpgradePostflightFailure,
    isImmediateCrash,
    isSlowReadiness
  };
}

function isLateReadinessRecoverable(payload) {
  if (!payload || typeof payload !== "object" || payload.ok !== false) {
    return false;
  }
  if (payload.commandMode === "packaged-missing") {
    return false;
  }
  const info = extractUpgradeFailureInfo(payload);
  if (
    info.isPartialHold ||
    info.isUpgradePostflightFailure ||
    info.isImmediateCrash ||
    !info.isSlowReadiness
  ) {
    return false;
  }
  const phase = typeof payload.phase === "string" ? payload.phase : null;
  if (
    phase === "restart" ||
    phase === "health" ||
    phase === "prepared-launchd-restart"
  ) {
    return true;
  }
  if (
    phase === null &&
    Array.isArray(payload.args) &&
    (payload.args[0] === "start" || payload.args[0] === "restart")
  ) {
    return true;
  }
  return false;
}

function parseJsonResult(result) {
  if (!result || !result.stdout) {
    return null;
  }
  try {
    return JSON.parse(result.stdout);
  } catch (_error) {
    return null;
  }
}

async function autostartStatus(options = 20) {
  const lifecycle = normalizeLifecycleOptions(options, 20);
  const timeoutSeconds = lifecycle.timeoutSeconds;
  const result = await runStackos(["autostart", "status", "--json"], {
    timeoutMs: timeoutSeconds * 1000
  });
  return {
    ...result,
    parsed: parseJsonResult(result)
  };
}

function packagedLaunchdIsCurrent(status) {
  const root = packagedStackosRoot();
  if (!root || !status || !status.ok || !status.parsed) {
    return false;
  }
  const message = String(status.parsed.launchctl_message || "");
  return (
    status.parsed.plist_present === true &&
    status.parsed.launchd_loaded === true &&
    message.includes(path.join(root, ".venv", "bin", "python")) &&
    message.includes("STACKOS_PACKAGED_CLI") &&
    message.includes("PYTHONHOME")
  );
}

async function ensureDaemonReady(options = 20) {
  const lifecycle = normalizeLifecycleOptions(options, 20);
  const timeoutSeconds = lifecycle.timeoutSeconds;
  await reportProgress(lifecycle, "Checking local service...", 48);
  const health = await checkHealth();
  if (health.ok) {
    await reportProgress(lifecycle, "Local service is running...", 78);
    return {
      ok: true,
      alreadyRunning: true,
      health
    };
  }
  const started = await startDaemon({
    ...lifecycle,
    timeoutSeconds
  });
  if (started.ok && (!started.health || !started.health.ok)) {
    return {
      ...started,
      ok: false,
      phase: "health"
    };
  }
  return started;
}

// Every ready launch (including repair) retries an incomplete download. The
// CLI owns cross-process locking, verification and reuse of the data-dir copy.
function prepareBrowserRuntime() {
  if (!packagedRuntime || resolveStackosCommand().mode !== "packaged") {
    return null;
  }
  if (!browserPreparation) {
    browserPreparation = runStackos(["install-browser"], { timeoutMs: 30 * 60 * 1000 })
      .catch(() => ({ ok: false }))
      .then((result) => {
        if (!result.ok) {
          console.warn("Browser preparation did not finish. Run Doctor and retry Install or Repair.");
        }
        return result;
      })
      .finally(() => { browserPreparation = null; });
  }
  return browserPreparation;
}

function connectOptionalHosts() {
  if (!packagedRuntime || resolveStackosCommand().mode !== "packaged") return null;
  if (!optionalHostSetup) {
    optionalHostSetup = runStackos(["install", "--optional-hosts-only", "--skip-doctor"], {
      timeoutMs: 60000
    })
      .catch(() => ({ ok: false }))
      .then((result) => {
        if (!result.ok) {
          console.warn("Optional app connections could not finish. Retry with Install or Repair.");
        }
        return result;
      })
      .finally(() => { optionalHostSetup = null; });
  }
  return optionalHostSetup;
}

async function runDesktopInstall(args, lifecycle) {
  const report = createInstallProgressReporter(lifecycle);
  const defer = lifecycle.deferOptionalHosts === true;
  // The human-readable output can exceed the diagnostic log limit. Retain
  // the small final receipt independently of that truncated log.
  let tail = "";
  const result = await runStackos(defer ? [...args, "--defer-optional-hosts"] : args, {
    timeoutMs: lifecycle.timeoutSeconds * 1000,
    onStdout(chunk) {
      if (defer) tail = (tail + chunk).slice(-256);
      report(chunk);
    }
  });
  if (!defer || !result.ok) return result;
  const receipt = parseJsonResult({ stdout: tail.trim().split(/\r?\n/).at(-1) });
  return { ...result, optionalHostsPending: receipt?.optional_hosts_pending === true };
}

async function installOrRepair(options = 240) {
  const lifecycle = normalizeLifecycleOptions(options, 240);
  const shouldRunDoctor = lifecycle.runDoctor !== false;
  const installArgs =
    process.platform === "darwin"
      ? ["install", "--launchd", "--no-launchd-bootstrap", "--force", "--skip-doctor"]
      : ["install", "--skip-doctor"];
  await reportProgress(lifecycle, "Preparing local files...", 30);
  const install = await runDesktopInstall(installArgs, lifecycle);
  if (!install.ok) {
    return {
      ok: false,
      phase: "install",
      install
    };
  }
  const start = await restartDaemon({
    ...lifecycle,
    timeoutSeconds: 20
  });
  const startReady = start.ok && start.health && start.health.ok;
  let doctor = null;
  if (startReady && shouldRunDoctor) {
    await reportProgress(lifecycle, "Running doctor...", 84);
    doctor = await runDoctor();
  }
  const readiness = doctor
    ? readinessFromDoctor(doctor, { installation: true })
    : startReady
      ? {
          ok: true,
          status: "health-ready",
          code: null,
          repair: null
        }
      : {
          ok: false,
          status: start.ok ? "health-failed" : "restart-failed",
          code: null,
          repair: start.ok
            ? "wait for the StackOS service, then run doctor"
            : "restart the StackOS service, then run doctor"
        };
  if (startReady && readiness.ok) {
    await reportProgress(lifecycle, "Local service is ready...", 88);
  }
  return {
    ok: startReady && readiness.ok,
    optionalHostsPending: install.optionalHostsPending,
    phase: !start.ok ? "restart" : startReady ? (readiness.ok ? "ready" : "doctor") : "health",
    install,
    start,
    doctor,
    readiness
  };
}

async function repairMcpRegistrations(options = 60) {
  const lifecycle = normalizeLifecycleOptions(options, 60);
  const timeoutSeconds = lifecycle.timeoutSeconds;
  await reportProgress(lifecycle, "Refreshing app connections...", 32);
  return runStackos(["install", "--mcp-only", "--skip-doctor"], {
    timeoutMs: timeoutSeconds * 1000,
    onStdout: createInstallProgressReporter(lifecycle)
  });
}

async function repairBrowserLauncher(options = 60) {
  const lifecycle = normalizeLifecycleOptions(options, 60);
  const timeoutSeconds = lifecycle.timeoutSeconds;
  await reportProgress(lifecycle, "Refreshing browser launcher...", 36);
  return runStackos(["install", "--browser-launcher-only", "--skip-doctor"], {
    timeoutMs: timeoutSeconds * 1000,
    onStdout: createInstallProgressReporter(lifecycle)
  });
}

async function repairPreparedIntegrations(options = 60) {
  const lifecycle = normalizeLifecycleOptions(options, 60);
  await reportProgress(lifecycle, "Refreshing app connections...", 32);
  const args = ["install", "--prepared-integrations", "--skip-doctor"];
  if (lifecycle.requireLaunchd) args.push("--require-launchd");
  const integrations = await runDesktopInstall(args, lifecycle);
  if (!integrations.ok) {
    return integrations;
  }
  return {
    ...integrations,
    ok: true,
    phase: "external-registration"
  };
}

async function repairPreparedInstall(options = 180) {
  const lifecycle = normalizeLifecycleOptions(options, 180);
  const commandInfo = resolveStackosCommand();
  if (process.platform !== "darwin" || commandInfo.mode !== "packaged") {
    return repairPreparedIntegrations(lifecycle);
  }

  await reportProgress(lifecycle, "Checking autostart...", 20);
  const checkHealthFn =
    typeof lifecycle.checkHealthFn === "function" ? lifecycle.checkHealthFn : checkHealth;
  let status;
  if (hasPreparedLaunchdPlist() && (await checkHealthFn(1500))?.ok) {
    // Check the loaded job and PID inside the existing CLI process. Only the
    // ownership preflight's exit 3 requests a full repair, never a host error.
    status = await repairPreparedIntegrations({ ...lifecycle, requireLaunchd: true });
    if (status.exitCode !== 3) {
      return status;
    }
  } else {
    status = await autostartStatus({ ...lifecycle, timeoutSeconds: 20 });
    if (packagedLaunchdIsCurrent(status)) {
      return repairPreparedIntegrations(lifecycle);
    }
  }

  await reportProgress(lifecycle, "Repairing autostart...", 46);
  const install = await runDesktopInstall(
    ["install", "--launchd", "--no-launchd-bootstrap", "--force", "--skip-doctor"],
    lifecycle
  );
  if (!install.ok) {
    return {
      ok: false,
      phase: "prepared-launchd-repair",
      status,
      install
    };
  }
  const restart = await restartDaemon({
    ...lifecycle,
    timeoutSeconds: 20
  });
  const restartReady = Boolean(restart.ok && restart.health && restart.health.ok);
  return {
    ok: restartReady,
    optionalHostsPending: install.optionalHostsPending,
    phase: restartReady ? "prepared-launchd-repaired" : "prepared-launchd-restart",
    status,
    install,
    restart
  };
}

function installStatePath(userDataPath) {
  return path.join(userDataPath, INSTALL_STATE_FILE);
}

function readInstallState(userDataPath) {
  try {
    return JSON.parse(fs.readFileSync(installStatePath(userDataPath), "utf8"));
  } catch (_error) {
    return {};
  }
}

function writeInstallState(userDataPath, state) {
  fs.mkdirSync(userDataPath, { recursive: true });
  fs.writeFileSync(installStatePath(userDataPath), `${JSON.stringify(state, null, 2)}\n`);
}

function installKeyFor({ version, payloadInfo, commandInfo = resolveStackosCommand() }) {
  if (!payloadInfo) {
    return [version, commandInfo.mode, commandInfo.command, ...commandInfo.baseArgs].join(":");
  }
  return [
    version,
    payloadInfo.version || "unknown",
    payloadInfo.buildId || "no-build-id",
    commandInfo.mode,
    commandInfo.command,
    ...commandInfo.baseArgs
  ].join(":");
}

async function prepareInstalledVersion({
  version,
  userDataPath,
  force = false,
  payloadInfo = readPackagedBuildInfo(),
  installOrRepairFn = installOrRepair,
  repairPreparedInstallFn = null,
  repairMcpRegistrationsFn = null,
  repairPreparedInstallBeforeReady = false,
  deferOptionalHosts = false,
  runDoctor = force,
  onProgress = null
}) {
  // A manual repair must never race a background host config write.
  if (optionalHostSetup) await optionalHostSetup;
  const progressOptions = { onProgress };
  const state = readInstallState(userDataPath);
  const commandInfo = resolveStackosCommand();
  const hostOptions = deferOptionalHosts && !force && !runDoctor && commandInfo.mode === "packaged"
    ? { deferOptionalHosts: true }
    : {};
  const installKey = installKeyFor({ version, payloadInfo, commandInfo });
  const preparedCurrentInstall =
    state.prepared === true &&
    (state.installKey === installKey || (!payloadInfo && !state.installKey && state.version === version));
  if (!force && preparedCurrentInstall) {
    await reportProgress(progressOptions, "Setup is current...", 30);
    if (repairPreparedInstallBeforeReady) {
      let externalRepair;
      try {
        externalRepair = await (
          repairPreparedInstallFn ||
          repairMcpRegistrationsFn ||
          repairPreparedInstall
        )({
          ...hostOptions,
          onProgress
        });
      } catch (error) {
        externalRepair = {
          ok: false,
          phase: "external-registration",
          error: error && error.message ? error.message : String(error)
        };
      }
      const repairOk = externalRepair && externalRepair.ok !== false;
      return {
        ok: repairOk,
        optionalHostsPending: externalRepair?.optionalHostsPending,
        phase: repairOk ? "prepared" : externalRepair.phase || "external-registration",
        skipped: true,
        version,
        installKey,
        payloadInfo,
        state,
        externalRepair
      };
    }

    return {
      ok: true,
      phase: "prepared",
      skipped: true,
      maintenanceRequired: true,
      version,
      installKey,
      payloadInfo,
      state
    };
  }

  await reportProgress(
    progressOptions,
    force ? "Repairing StackOS..." : "Preparing StackOS...",
    24
  );
  const result = await installOrRepairFn({
    ...hostOptions,
    runDoctor,
    onProgress
  });
  if (result.ok) {
    writeInstallState(userDataPath, {
      version,
      installKey,
      payloadInfo,
      prepared: true,
      preparedAt: new Date().toISOString()
    });
  }
  return {
    ...result,
    skipped: false,
    version,
    installKey,
    payloadInfo
  };
}

async function runDoctor(options = {}) {
  const result = await runStackos(["doctor", "--json"], {
    timeoutMs: 60000,
    outputLimit: 1048576,
    signal: options?.signal || null
  });
  const parsed = parseDoctorPayload(result);
  return {
    ...result,
    parsed,
    readiness: readinessFromDoctor({ ...result, parsed })
  };
}

async function inspectMcpHosts(options = {}) {
  const includeModels = options?.includeModels !== false;
  // Reuse the warm local daemon when reachable so Overview does not pay a
  // cold Python CLI startup on every visit; fall back to CLI when offline.
  try {
    const payload = await authenticatedJsonPost(
      "/api/v1/operations/hostMcp.status/call",
      { arguments: { include_models: includeModels } },
      // Allow for CLI discovery, a cold version retry and an 8s model list
      // before falling back to a second inspection in the local CLI.
      { timeoutMs: includeModels ? 22000 : 15000 }
    );
    if (payload && typeof payload.ok === "boolean" && Array.isArray(payload.items)) {
      return {
        ok: payload.ok,
        source: "daemon",
        parsed: { ok: payload.ok, hosts: payload.items },
        items: payload.items
      };
    }
  } catch (_error) {
    // Daemon may be stopped or unauthenticated; fall back to local CLI check.
  }
  const result = await runStackos([
    "mcp-host-status", "--json", includeModels ? "--include-models" : "--no-include-models"
  ], {
    timeoutMs: 30000
  });
  const parsed = parseMcpHostStatusPayload(result);
  return {
    ...result,
    parsed,
    items: parsed?.hosts || []
  };
}

async function recoverLateReadiness({
  failurePayload,
  version,
  userDataPath,
  payloadInfo = readPackagedBuildInfo(),
  runDoctor: shouldRunDoctor = false,
  signal = null,
  isCurrent = () => true,
  checkHealthFn = checkHealth,
  runStackosFn = runStackos,
  runDoctorFn = runDoctor
} = {}) {
  const isCancelled = () => Boolean((signal && signal.aborted) || !isCurrent());
  const cancelledResult = () => ({
    ok: false,
    pending: false,
    cancelled: true
  });

  if (isCancelled()) {
    return cancelledResult();
  }
  if (!isLateReadinessRecoverable(failurePayload)) {
    return {
      ok: false,
      pending: false,
      recoverable: false,
      reason: "not-recoverable"
    };
  }

  const health = await checkHealthFn({ signal });
  if (isCancelled()) {
    return cancelledResult();
  }
  if (!health || !health.ok) {
    return {
      ok: false,
      pending: true,
      health
    };
  }

  const info = extractUpgradeFailureInfo(failurePayload);
  const phase = typeof failurePayload.phase === "string" ? failurePayload.phase : null;
  const shouldFinishUpgrade = Boolean(
    info.upgradeId ||
      failurePayload.skipped === false ||
      phase === "restart" ||
      phase === "health" ||
      phase === "prepared-launchd-restart"
  );

  let finishUpgrade = null;
  if (shouldFinishUpgrade) {
    const finishArgs = info.upgradeId
      ? ["finish-upgrade", "--upgrade-id", info.upgradeId]
      : ["finish-upgrade"];
    finishUpgrade = await runStackosFn(finishArgs, { timeoutMs: 120000, signal });
    if (isCancelled() || finishUpgrade?.cancelled) {
      return cancelledResult();
    }
    const finishReceipt = parseLastJsonObject(finishUpgrade);
    if (
      !finishUpgrade.ok ||
      (finishReceipt &&
        (finishReceipt.status === "partial" ||
          finishReceipt.fenced === true ||
          finishReceipt.recovery_required === true))
    ) {
      return {
        ...failurePayload,
        ok: false,
        pending: false,
        phase: "restart",
        start: finishUpgrade,
        finishUpgrade,
        health
      };
    }
  }

  let doctor = null;
  let readiness = {
    ok: true,
    status: "health-ready",
    code: null,
    repair: null
  };
  if (shouldRunDoctor) {
    if (isCancelled()) {
      return cancelledResult();
    }
    doctor = await runDoctorFn({ signal });
    if (isCancelled() || doctor?.cancelled) {
      return cancelledResult();
    }
    readiness = readinessFromDoctor(doctor, { installation: true });
    if (!readiness.ok) {
      return {
        ...failurePayload,
        ok: false,
        pending: false,
        phase: "doctor",
        doctor,
        readiness,
        finishUpgrade,
        health
      };
    }
  }

  const confirmedHealth = await checkHealthFn({ signal });
  if (isCancelled()) {
    return cancelledResult();
  }
  if (!confirmedHealth || !confirmedHealth.ok) {
    return {
      ok: false,
      pending: true,
      health: confirmedHealth
    };
  }

  if (isCancelled()) {
    return cancelledResult();
  }
  if (userDataPath && version && failurePayload.skipped === false) {
    const installKey =
      failurePayload.installKey || installKeyFor({ version, payloadInfo });
    writeInstallState(userDataPath, {
      version,
      installKey,
      payloadInfo,
      prepared: true,
      preparedAt: new Date().toISOString()
    });
  }

  return {
    ok: true,
    pending: false,
    phase: "ready",
    health: confirmedHealth,
    finishUpgrade,
    doctor,
    readiness
  };
}

function daemonLogPath() {
  return path.join(os.homedir(), ".local", "state", "stackos", "daemon.log");
}

module.exports = {
  DAEMON_URL,
  HEALTH_URL,
  authenticatedJsonGet,
  authenticatedJsonPost,
  openDesktopAvailability,
  authTokenPath,
  checkHealth,
  connectOptionalHosts,
  daemonLogPath,
  daemonJsonGet,
  autostartStatus,
  ensureDaemonReady,
  extractUpgradeFailureInfo,
  hasPreparedLaunchdPlist,
  installOrRepair,
  installKeyFor,
  installStatePath,
  inspectMcpHosts,
  isLateReadinessRecoverable,
  prepareBrowserRuntime,
  prepareInstalledVersion,
  prepareUpdate,
  parseDoctorPayload,
  parseLastJsonObject,
  parseMcpHostStatusPayload,
  readinessFromDoctor,
  readAuthToken,
  readInstallState,
  readPackagedBuildInfo,
  recoverLateReadiness,
  packagedLaunchdIsCurrent,
  repairMcpRegistrations,
  repairBrowserLauncher,
  repairPreparedIntegrations,
  repairPreparedInstall,
  resolveStackosCommand,
  restartDaemon,
  runDoctor,
  runStackos,
  setPackagedRuntime,
  startDaemon
};
