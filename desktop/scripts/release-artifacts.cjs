"use strict";

const fs = require("node:fs");
const path = require("node:path");

const VERSIONED_DMG_PATTERN = /^stackos-(?!latest-)(.+)-mac-([a-z0-9_]+)\.dmg$/i;

function latestDmgAliasPath(artifactPath) {
  const match = path.basename(artifactPath).match(VERSIONED_DMG_PATTERN);
  if (!match) {
    throw new Error(`cannot derive stable DMG alias from ${path.basename(artifactPath)}`);
  }
  return path.join(path.dirname(artifactPath), `stackos-latest-mac-${match[2]}.dmg`);
}

function createLatestDmgAliases(artifactPaths) {
  return artifactPaths.map((artifactPath) => {
    if (!fs.statSync(artifactPath).isFile()) {
      throw new Error(`DMG artifact is not a file: ${artifactPath}`);
    }

    const aliasPath = latestDmgAliasPath(artifactPath);
    const temporaryPath = `${aliasPath}.tmp-${process.pid}`;
    try {
      fs.copyFileSync(artifactPath, temporaryPath);
      fs.renameSync(temporaryPath, aliasPath);
    } finally {
      fs.rmSync(temporaryPath, { force: true });
    }
    return aliasPath;
  });
}

// electron-builder sets LSMinimumSystemVersion, but electron-updater compares
// the feed against os.release() (Darwin). Review both floors on major upgrades.
function setMacUpdateFloor(metadataPath, macVersion) {
  const darwin = { "14.0.0": "23.0.0" }[macVersion];
  if (!darwin) throw new Error(`Unreviewed macOS update floor: ${macVersion}`);
  const original = fs.readFileSync(metadataPath, "utf8");
  if (/^minimumSystemVersion:/m.test(original)) {
    throw new Error("Unexpected minimumSystemVersion already in latest-mac.yml");
  }
  fs.appendFileSync(metadataPath, `${original.endsWith("\n") ? "" : "\n"}minimumSystemVersion: ${darwin}\n`);
}

module.exports = {
  setMacUpdateFloor,
  createLatestDmgAliases,
  latestDmgAliasPath
};
