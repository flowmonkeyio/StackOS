"use strict";

const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const zlib = require("node:zlib");
const {
  refreshNotarizedUpdateMetadata
} = require("./refresh-notarized-update-metadata.cjs");

async function main() {
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "stackos-release-metadata-"));
  const artifactName = "stackos-2.1.1-mac-arm64.dmg";
  const artifactPath = path.join(tempDir, artifactName);
  const metadataPath = path.join(tempDir, "latest-mac.yml");
  const artifact = Buffer.from("post-staple dmg bytes\n".repeat(1024));
  const expectedSha512 = crypto.createHash("sha512").update(artifact).digest("base64");
  const zipSha512 = "zip-sha512-must-not-change";

  fs.writeFileSync(artifactPath, artifact);
  fs.writeFileSync(
    metadataPath,
    [
      "version: 2.1.1",
      "files:",
      "  - url: stackos-2.1.1-mac-arm64.zip",
      `    sha512: ${zipSha512}`,
      "    size: 123",
      `  - url: ${artifactName}`,
      "    sha512: stale-dmg-sha512",
      "    size: 456",
      "path: stackos-2.1.1-mac-arm64.zip",
      `sha512: ${zipSha512}`,
      "releaseDate: '2026-07-11T00:00:00.000Z'",
      ""
    ].join("\n")
  );

  try {
    const { setMacUpdateFloor } = require("./release-artifacts.cjs");
    assert.throws(() => setMacUpdateFloor(metadataPath, "99.0.0"), /Unreviewed/);
    setMacUpdateFloor(metadataPath, "14.0.0");
    assert.throws(() => setMacUpdateFloor(metadataPath, "14.0.0"), /already/);
    const result = await refreshNotarizedUpdateMetadata(artifactPath, metadataPath);
    const metadata = fs.readFileSync(metadataPath, "utf8");
    const blockMap = JSON.parse(
      zlib.gunzipSync(fs.readFileSync(`${artifactPath}.blockmap`)).toString("utf8")
    );

    assert.match(metadata, /^minimumSystemVersion: 23\.0\.0$/m);
    const { verifyMacFloor } = require("./sign-stackos-runtime-mac.cjs");
    const floor = require("../package.json").build.mac.minimumSystemVersion;
    verifyMacFloor("fixture", floor, () => "minos 14.0");
    verifyMacFloor("fixture", floor, () => "LC_VERSION_MIN_MACOSX\n cmdsize 16\n version 11.0");
    assert.throws(() => verifyMacFloor("fixture", floor, () => "minos 14.1"), /requires/);
    assert.throws(() => verifyMacFloor("fixture", floor, () => ""), /Missing/);
    const { AppUpdater } = require("electron-updater/out/AppUpdater.js");
    const version = metadata.match(/^minimumSystemVersion: (.+)$/m)[1];
    const release = os.release;
    try {
      for (const [darwin, allowed] of [["22.6.0", false], ["23.0.0", true]]) {
        os.release = () => darwin;
        assert.equal(AppUpdater.prototype.checkIfUpdateSupported.call(
          { _logger: { info() {} } }, { minimumSystemVersion: version }
        ), allowed);
      }
    } finally {
      os.release = release;
    }
    assert.equal(result.sha512, expectedSha512);
    assert.equal(result.size, artifact.length);
    assert.match(metadata, new RegExp(`sha512: ${expectedSha512.replace(/\+/g, "\\+")}`));
    assert.match(metadata, new RegExp(`size: ${artifact.length}`));
    assert.equal(metadata.match(new RegExp(zipSha512, "g")).length, 2);
    assert.equal(blockMap.version, "2");
    assert.equal(blockMap.files[0].sizes.reduce((total, size) => total + size, 0), artifact.length);
    console.log("desktop notarized release metadata refresh test ok");
  } finally {
    fs.rmSync(tempDir, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
