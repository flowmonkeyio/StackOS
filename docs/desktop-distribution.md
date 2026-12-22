# StackOS Desktop Distribution

The macOS desktop app is named `StackOS`. It wraps the existing local daemon
and UI instead of replacing them.

## Architecture

The desktop app has three layers:

1. Electron shell in `desktop/`.
2. Packaged StackOS Python payload in `desktop/payload/stackos/`.
3. Existing loopback daemon and UI at `http://127.0.0.1:5180/`.

Electron owns app launch, menus, service status, repair commands, and update
checks. The Python daemon still owns API/MCP, provider credentials, database
migrations, the committed UI bundle, plugin/skill assets, browser automation,
and audit.

The app resolves the `stackos` CLI in this order:

1. `STACKOS_DESKTOP_CLI`
2. packaged `resources/stackos/bin/stackos`
3. repository `.venv/bin/python -m stackos` in development only
4. `stackos` on `PATH` in development only

Packaged desktop builds fail closed if `resources/stackos/bin/stackos` is
missing or not executable. They must not fall back to a developer checkout or a
global `stackos` on `PATH`, because that hides broken release artifacts on the
build machine.

Current desktop distribution is **Apple Silicon (`arm64`) only**. Do not publish
an x64 DMG/ZIP until the build creates a separate x64 standalone Python payload
or a verified universal2 payload.

## Packaging Dependencies

Runtime users should not need Python, uv, Node, pnpm, Homebrew, Xcode, or a
source checkout. The DMG must contain the standalone StackOS Python payload
and its managed TDLib runtime; the daemon never locates `libtdjson` through a
system, Homebrew, `DYLD_*`, or user-library search path.

Build machines need:

| Dependency | Purpose | Required for |
| --- | --- | --- |
| Node.js + pnpm | Electron build scripts and dependencies | all desktop builds |
| `uv` | Build the StackOS wheel and install locked Python dependencies into the payload | all desktop builds |
| `bash` + `rsync` | Build/copy the standalone Python runtime | all desktop builds |
| `file`, `lipo`, `otool`, `codesign`, `security` | Inspect/thin/sign bundled Mach-O runtime files | all desktop builds |
| Pinned TDLib proof artifact (see acquisition below) | Stage the exact ARM64 `libtdjson` asset and prove its source/build identity | all desktop payload builds |
| `xcrun notarytool` + `xcrun stapler` | Submit, staple, and validate notarization | public release |
| Developer ID Application certificate | Sign the app and DMG | signed/release builds |
| Apple notarization credentials | Apple malware/trust ticket for non-App-Store distribution | public release |

The payload builder builds the StackOS wheel and exports locked dependencies.
Host wheel metadata requires the published
`stackos-connectors==0.2.10` package. `uv.lock` records its registry source and
distribution hashes; the frozen export uses those accepted distributions
without a Git override, sibling checkout, or local dependency path.
The builder installs the exported dependencies, installs the host wheel without
resolving dependencies again, and runs `pip check`. Provider schemas, documents
and icons ship inside the connector wheel. Connector publication and verification
precede the host dependency update; host packaging does not publish either
Python package. The payload contains neither
editable installs nor build-machine paths; the existing packaged CLI
verification runs outside the repository with hostile ambient Python settings.

Retain the accepted source commit, uv and build-backend identities, exported
requirements and artifact hashes in the release receipt. Compare rebuilt
connector wheel contents with the accepted artifact, including metadata and
bundled schemas/icons; equal source contents do not imply byte-identical wheel
archives. The integration owner freezes the final accepted host source after
ticket review, retaining excluded work and rollback references as described in
[release signoff](release-signoff.md#accepted-sources-and-release-identity).

This repository's established release route uses the existing App Store Connect
API key in private `.env.local` and the Developer ID identity already in the
keychain. Inspect the latest successful release receipt and existing local
configuration before requesting new setup. A missing example notarytool profile
does not block this API-key route. Do not print or copy `.env.local` or key
contents into logs, receipts, or chat.

Run the preflight from the repository root before public release packaging:

```bash
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py preflight
```

The preflight prints only whether required inputs are visible; it does not print
secret values. To also validate notarization credentials with Apple:

```bash
STACKOS_PREFLIGHT_VALIDATE_NOTARY=1 \
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py preflight
```

## Build Commands

The main integration/release owner first reconciles the intended accepted source
set and explicit exclusions using [accepted sources and release
identity](./release-signoff.md#accepted-sources-and-release-identity). Run the
verified UI build, payload and package stages in order with exclusive ownership
of shared outputs. Keep the source-to-produced-artifact receipt separate from
installed identity and install/repair/restart proof. A successful package build
does not establish an installed-complete result or grant installation authority.

Install desktop dependencies:

```bash
make desktop-install
```

Run the Electron shell from the repo:

```bash
make desktop-dev
```

### Obtain the pinned TDLib build input

Normal builds now fetch a versioned, checksum-pinned npm distribution automatically:
[`@prebuilt-tdlib/darwin-arm64@0.1008071.0`](https://www.npmjs.com/package/@prebuilt-tdlib/darwin-arm64/v/0.1008071.0),
published by the [tdl project](https://github.com/eilvelia/tdl), not Telegram itself.
Its package metadata identifies TDLib **1.8.71** and upstream commit
`1b9efe84d6e9a2e2f6eadeeea32b0726d2b8c25d`. This is a separately reviewed
distribution, **not** the previously retained local proof artifact below.
During input review, `npm audit signatures` cryptographically verified its npm
registry signature and provenance attestation. Builds verify the exact
reviewed bytes against committed pins rather than resolving a mutable latest
version or claiming that npm provenance independently proves Telegram source
reproducibility.

```bash
# Optional prefetch; ordinary payload/build commands do this automatically.
python3 desktop/scripts/fetch-tdlib-input.py
pnpm --dir desktop run dist:mac:dev
```

The fixed input URL is
`https://registry.npmjs.org/@prebuilt-tdlib/darwin-arm64/-/darwin-arm64-0.1008071.0.tgz`.
The downloader pins both the registry SHA-512 integrity and archive SHA-256
`12655d4ae7f1ddbd913584e79259de62ebd2f773caca559535f9e4c7d37cbc63`,
then verifies the extracted library SHA-256
`316aa515d2d271796bec1ae5e2b0106fa771217d23f4a9359218c23f80e556ab`.
It reads only the exact expected regular-file archive entries, checks package
identity/platform/source metadata, and never executes npm install scripts.
The builder additionally verifies ARM64, system-only dependencies and native
JSON ABI/version before activation. App signing subsequently changes the staged
library digest; the manifest retains the original input digest separately.

Verified input is cached in
`${XDG_CACHE_HOME:-$HOME/.cache}/stackos/build-inputs/tdlib-npm-0.1008071.0/`,
outside payload directories deleted by rebuilds. Every reuse revalidates the
archive. Corrupt archives are downloaded again and only replaced atomically
after verification; missing/corrupt extracted libraries are repaired from the
verified archive. A verified cache supports offline builds. If the registry is
unavailable and the cache is invalid, the build fails rather than substituting
an arbitrary library. To preseed another machine, copy the verified `package.tgz`
to the same cache directory and run the prefetch command, which rechecks it.

The npm manifest uses `input_variant=npm-prebuilt-0.1008071.0` and
`source_verification=registry-integrity-pinned`, retaining package URL, version,
integrity and input digest. It does not claim a locally reconstructed source
archive. For this distribution there is no need to install OpenSSL or compile
TDLib. Explicit `TDLIB_LIBRARY_PATH` without a variant retains the legacy
`original` contract; to supply this exact registry library explicitly, also set
`TDLIB_INPUT_VARIANT=npm-prebuilt-0.1008071.0`. No checksum override is supported.

#### Legacy retained proof inputs (not the default build path)

The upstream source is [TDLib at commit
`d1085f9cebc5a62379991ae1652673954f229c1f`](https://github.com/tdlib/td/tree/d1085f9cebc5a62379991ae1652673954f229c1f),
version **1.8.67**. That source link is not a download of the exact binary
required by the legacy `original` input variant. For that variant, the builder
pins this SHA-256 for the ARM64 library before StackOS app signing:

```text
c397db26e7596eaf4a37ffb6d9400f2a34d764a26f388e4f4b9bfd41b070d5af
```

**There is currently no recorded, verified download URL for that exact build
input.** The legacy `original` variant relies on a retained local proof artifact.
The retained library contains local StackOS build paths, consistent with a
local source build. A machine explicitly using this variant needs this artifact
from a release/build owner, verified against the hash above. Publishing a
versioned build-input archive with provenance and checksums remains an open
requirement for this legacy variant, not a blocker for the automatic npm path.

Do not substitute a package merely because it reports TDLib 1.8.67. The
`@prebuilt-tdlib/darwin-arm64@0.1008067.0` npm package and the
`tdjson-1.8.67-cp312-cp312-macosx_11_0_arm64.whl` PyPI wheel were checked on
2026-10-23; neither contains the pinned library bytes.

On a build machine that still has a matching staged payload, preserve it before
rebuilding. From the repository root:

```bash
TDLIB_INPUT_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/stackos/build-inputs/tdlib-1.8.67-arm64"
mkdir -p "$TDLIB_INPUT_DIR"
cp desktop/payload/stackos/telegram-tdlib-runtime/lib/libtdjson.dylib \
  "$TDLIB_INPUT_DIR/libtdjson.1.8.67.dylib"
export TDLIB_LIBRARY_PATH="$TDLIB_INPUT_DIR/libtdjson.1.8.67.dylib"
printf '%s  %s\n' \
  c397db26e7596eaf4a37ffb6d9400f2a34d764a26f388e4f4b9bfd41b070d5af \
  "$TDLIB_LIBRARY_PATH" | shasum -a 256 -c -
```

Continue only when the checksum check reports `OK`. For a supplied artifact,
copy that file into the same input directory instead and run the same check.
Keep the input outside both `desktop/payload/stackos` and
`desktop/payload-build`: the payload builder deletes both before staging TDLib.
An installed or packaged app's library may have a different hash after signing
and does not replace the pinned input for the legacy `original` variant.

#### Explicit local reuse of the existing 2.1.38 runtime

For an operator-authorized local development build, the retained StackOS
2.1.38 payload built at `20261015T194308Z` is also an accepted, separately
pinned input. Its packaged library SHA-256 is
`25959b20294cd194a77a3f392718b518fc1c0ff12ed8eaf8c555845146da3739`.
Copy that library outside the payload/build directories, then use:

```bash
TDLIB_LIBRARY_PATH=/absolute/path/to/retained/libtdjson.dylib \
TDLIB_INPUT_VARIANT=stackos-2.1.38-packaged-local \
  pnpm --dir desktop run dist:mac:dev
```

This variant requires `STACKOS_UNSIGNED_DEV=1` (set by `dist:mac:dev`) and
rejects signing/update release requirements and any update URL, even when
unsigned-release bypass flags are present. Normal builds default to the pinned
npm input described above. An explicit `TDLIB_LIBRARY_PATH` without a variant
selects `original` and requires the `c397db26…` input. No caller-supplied checksum
override is supported.

The builder checks the exact packaged input digest before inspecting or loading
it, preserves the supplied file, and ad hoc signs and verifies only its staged
copy. This replaces the retained artifact's unusable signature; it does not
establish publisher identity. Architecture, system-only dependencies, TDLib
version and native JSON ABI checks still run. The manifest retains the original
input digest separately from the newly signed library digest and identifies
source provenance as inherited from the packaged artifact, not independently
rebuilt or verified from source. This local reuse path does not satisfy public
release provenance or fix the source-build reproducibility gap.

### Build the payload

Build the Python payload using the automatic registry input (or an explicitly
selected, verified legacy input):

```bash
make desktop-payload
```

`desktop/scripts/build-tdlib-runtime-mac.sh` stages only the selected pinned
artifact with its expected SHA-256, ARM64-only slice, system-library-only
dependencies, and TDLib JSON ABI smoke. It writes the pinned source identity
into the payload-local `telegram-tdlib-runtime/manifest.json` beside the verified
library. The registry variant records package integrity and input digest; only
legacy proof variants record the inherited source archive digest. Prebuilt
staging does not download or independently rebuild that source. The native asset
remains outside the pure-Python wheel.

The legacy `TDLIB_INPUT_VARIANT=original` source-build branch requires `git`, CMake, and an
explicit static OpenSSL root. It checks a `git archive` digest before compiling
and still requires the exact library hash above afterward. A clean fetch of
the pinned commit checked on 2026-10-23 with Git 2.49.0 produced archive SHA-256
`95da0cdae15b90abe54117499187c66380e5bed6ef760f11e01ce94ee44b4508`,
which differs from the script's pinned
`5f5ebdb7f658b1a71ba6cb4f823017ad6649352427ce2a274cebc4b0dd2216e9`.
This digest mismatch makes the fallback stop before compilation. It is not a
verified way for a fresh machine to reproduce the pinned artifact; compiler, SDK, OpenSSL,
and build-path inputs are not fully pinned either. Do not bypass either hash
check to unblock a build. Repairing and proving source reproducibility is
separate from obtaining the existing build input.

The after-pack hook owns the final TDLib library signature and refreshes its
manifest digest afterward. Electron-builder excludes that library and the
Playwright Node driver from its later signing pass so their signatures and
the driver's JIT entitlement survive. It signs the enclosing app and performs
deep signature verification. The packaged CLI smoke runs the packaged Python
runtime's TDLib integrity validator after app signing, before DMG notarization
and stable download alias creation. No runtime files are changed after app signing.

For a source-checkout daemon, restage the pinned registry build in the
managed development runtime root. This also replaces an older npm variant
whose manifest the current validator rejects. Leave `TDLIB_LIBRARY_PATH`
and `TDLIB_INPUT_VARIANT` unset to select the default.

```bash
TDLIB_RUNTIME_ROOT="${STACKOS_DATA_DIR:-$HOME/.local/share/stackos}/telegram-tdlib-runtime" \
bash desktop/scripts/build-tdlib-runtime-mac.sh
```

`stackos doctor` reports this as `telegram_tdlib_runtime_ready` and returns a
repair message without native paths or secrets. It remains advisory until a
Telegram Account is used; the Account-owned TDLib service verifies the same
manifest before it loads the library.

Build unsigned local development artifacts:

```bash
pnpm --dir desktop run dist:mac:dev
```

This command sets `STACKOS_UNSIGNED_DEV=1` and
`CSC_IDENTITY_AUTO_DISCOVERY=false`, so electron-builder writes `mac.identity`
to `null`, leaves the DMG unsigned, and disables notarization even on a machine
that has a Developer ID certificate in the keychain.

Build signed local artifacts without notarization:

```bash
pnpm --dir desktop run dist:mac:signed
```

This command sets `STACKOS_ALLOW_SIGNING_AUTO_DISCOVERY=1`, so it works on a
developer Mac when exactly one Developer ID Application identity is visible. Set
`CSC_NAME="Example Org (ABCDE12345)"` as well when multiple identities are
present or when CI should pin the signing identity.

### Current direct-distribution signing command

The current Developer ID identity installed for StackOS releases is:

```text
SERGEY RURA (TSHN26FR48)
```

Pass the identity without the `Developer ID Application:` prefix. For the
website-hosted static distribution that is signed but intentionally not
notarized, use:

```bash
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
pnpm --dir desktop run dist:mac:signed
```

This produces the DMG, ZIP, blockmaps, and `latest-mac.yml` with Developer ID
signatures and the production update endpoint, while
`STACKOS_SKIP_NOTARIZATION=1` is supplied by the script. This is distinct from
an App Store submission. It is also distinct from a notarized direct download:
macOS Gatekeeper can still warn or reject a signed-but-not-notarized app on a
different Mac. Use the configured API-key release route below for notarized
public downloads; it does not require a notarytool keychain profile.

Every completed macOS build also refreshes
`stackos-latest-mac-arm64.dmg` from the finished versioned DMG. Release builds
create this alias only after notarization and stapling, so the stable website
download is byte-identical to the verified release artifact.

### Repository API-key release

Notarization is Apple's security scan for Developer ID software distributed
outside the App Store. The existing repository configuration uses
`APPLE_API_KEY` (the private key file path), `APPLE_API_KEY_ID`, and
`APPLE_API_ISSUER` in `.env.local`. No new password or keychain profile is
required when that route is configured.

`scripts/desktop-release.py` reads `.env.local` as literal dotenv data and loads
only `APPLE_*` and `CSC_*` variables into its child environment. Explicit caller
values take precedence. It requires the complete API-key trio, removes competing
profile/Apple-ID settings and signing/notarization bypass flags, and enables the
strict release requirements. It never reads the `.p8` contents or prints these
values. Public signing identity and update URL stay explicit nonsecret inputs.
The wrapper delegates to `release:preflight` or `dist:mac:release`; the existing
desktop scripts remain the validation and packaging owners. Direct `pnpm`
commands do not load `.env.local` themselves.

Validate the existing API credentials and all release inputs:

```bash
STACKOS_PREFLIGHT_VALIDATE_NOTARY=1 \
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py preflight
```

Then build, submit, wait for acceptance, staple, and validate the public
release artifacts:

```bash
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py build
```

Public release builds require `CSC_NAME` and a non-localhost HTTPS
`STACKOS_UPDATE_URL`. `CSC_LINK` may still be supplied when CI imports a
certificate, but `CSC_NAME` pins the Developer ID identity used by the packaged
runtime signing hook. The update URL makes electron-builder emit
generic-provider update metadata for the custom endpoint.

Unsigned local development builds intentionally do not require Apple signing or
notarization parameters and deliberately disable signing auto-discovery. Signed
local builds require signing inputs and explicitly set
`STACKOS_SKIP_NOTARIZATION=1`; they are not public release evidence. Release
builds use `STACKOS_REQUIRE_SIGNING=1` and `STACKOS_REQUIRE_UPDATE_URL=1`, and
require `CSC_NAME`, notarization inputs, and update metadata. A
release-intent build is also detected when `STACKOS_UPDATE_URL` points at a
non-localhost HTTPS endpoint. Release-intent builds require signing and
notarization inputs unless an operator explicitly sets
`STACKOS_ALLOW_UNSIGNED_RELEASE=1` for a non-release smoke.

The release wrapper rebuilds the standalone Python payload, signs the generated
app bundle, signs the generated DMG, submits to Apple notarization, staples the
DMG ticket, validates the staple, and then regenerates the DMG blockmap and its
`latest-mac.yml` hash and size. That final metadata refresh is required because
stapling changes the DMG bytes after electron-builder first emits updater
metadata.

## Signing and Notarization Environment

Do not commit Apple credentials or paste them into agent chat. The repository
wrapper privately loads the existing `.env.local` API-key route. Other operators
and CI may supply credentials directly through the environment or a secret
manager; the following alternatives are explicit setup choices, not requirements
to replace this repository's working configuration.

Signing accepts one of these inputs:

```bash
# Local keychain identity.
export CSC_NAME="Example Org (ABCDE12345)"

# Or CI/imported certificate.
export CSC_LINK="/absolute/path/to/developer-id-application.p12"
export CSC_KEY_PASSWORD="..."

# Or deliberate local auto-discovery for release smoke only.
export STACKOS_ALLOW_SIGNING_AUTO_DISCOVERY=1
```

`CSC_NAME` is required for public release because StackOS signs the bundled
Python runtime in an `afterPack` hook before electron-builder performs the
final app signing and notarization. `CSC_LINK` is supported as a certificate
import mechanism when `CSC_NAME` also names the imported identity.
Auto-discovery is reserved for local signed smokes and only works when exactly
one Developer ID Application identity is visible to `security find-identity`
during the full Electron build.

Notarization accepts one of these methods. App Store Connect API key is preferred:

```bash
export APPLE_API_KEY="/absolute/path/to/AuthKey_XXXXXXXXXX.p8"
export APPLE_API_KEY_ID="XXXXXXXXXX"
export APPLE_API_ISSUER="00000000-0000-0000-0000-000000000000"
```

Apple ID app-specific password is also supported:

```bash
export APPLE_ID="developer@example.com"
export APPLE_APP_SPECIFIC_PASSWORD="xxxx-xxxx-xxxx-xxxx"
export APPLE_TEAM_ID="ABCDE12345"
```

Alternatively, explicitly select a macOS keychain profile. This is not the
repository's default route. In a local terminal, enter the app-specific password
at the secure prompt; do not put it in the command:

```bash
xcrun notarytool store-credentials "YOUR_CHOSEN_PROFILE" \
  --apple-id "developer@example.com" \
  --team-id "ABCDE12345"

export APPLE_KEYCHAIN_PROFILE="YOUR_CHOSEN_PROFILE"
export APPLE_KEYCHAIN="login.keychain"
```

Select only one method in that child environment: unset the API-key and Apple-ID
variables when choosing a profile. Run the canonical `pnpm --dir desktop run
release:preflight` and `pnpm --dir desktop run dist:mac:release` commands with
`CSC_NAME` and the HTTPS update URL explicitly supplied. The API-key wrapper
deliberately does not select or fall back to these alternative methods.

For a strict release dry-run that validates the env contract without invoking
electron-builder:

```bash
STACKOS_DESKTOP_BUILD_DRY_RUN=1 \
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py build
```

Each build writes generated Electron and update configuration into its own
temporary directory and keeps it until the build's children finish. Normal
success and failure remove only that invocation's directory. Config tests use
their own temporary roots, so running desktop doctor cannot remove a build's
configuration. Payload, icon and distribution outputs still require exclusive
ownership as described above.

Dry runs do not write files by default. Set
`STACKOS_DESKTOP_DRY_RUN_WRITE_CONFIG=1` to inspect generated configuration;
successful dry runs print `generatedConfig` and `generatedUpdateConfig` paths
and leave those files for the caller to remove. Optionally set
`STACKOS_DESKTOP_CONFIG_ROOT` to an existing caller-owned directory to contain
the unique invocation directories (the default is the OS temporary directory).
The update resource uses an absolute source path, while its packaged name stays
`update-config.json`. Signing inputs and release commands are unchanged.

For an unsigned local smoke where release metadata should still be generated,
make the bypass explicit:

```bash
STACKOS_ALLOW_UNSIGNED_RELEASE=1 \
STACKOS_UNSIGNED_DEV=1 \
STACKOS_SKIP_NOTARIZATION=1 \
CSC_IDENTITY_AUTO_DISCOVERY=false \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
pnpm --dir desktop run dist:mac
```

That bypass is not valid public release evidence.

## Installer Flow

The macOS app ships as a DMG and ZIP from electron-builder.
[Desktop startup](../desktop/src/main.js) delegates installation and explicit
repair to the [service](../desktop/src/service.js). For an automatic full install
on macOS the desktop shell invokes the CLI in this order.

```bash
stackos install --launchd --no-launchd-bootstrap --force --skip-doctor --defer-optional-hosts
stackos restart --timeout 20
```

Restart owns the single bootstrap. On a warm launch with a matching plist and
healthy service, Desktop calls `install --prepared-integrations --skip-doctor
--require-launchd --defer-optional-hosts`. The CLI checks the loaded program and daemon PID against
the selected installation before refreshing integrations. Exit 3 requests a
full repair, including when a detached daemon is serving HTTP. If a known
daemon is still starting, `start` waits for readiness and Desktop keeps polling
after a timeout. An unknown listener does not qualify for recovery.

The installer repairs existing owned registrations before opening. When its
final JSON line reports `optional_hosts_pending: true`, Desktop waits for
successful workspace load, including after late readiness, then runs
`install --optional-hosts-only --skip-doctor` in the background. This pass
rechecks ownership and connects only unselected, unmanaged hosts eligible
for automatic setup. A failed background connection can retry on the next
launch. Explicit Install or Repair runs the full host pass synchronously.

The service checks daemon health after restart. Explicit repair runs
`stackos doctor --json` separately and validates the installation result.
Ordinary startup can open the UI without that extra check. The
[managed upgrade postflight](upgrade.md#what-happens-during-upgrade) still
requires Doctor for continuation. Verify both paths with the
[service tests](../desktop/scripts/test-service-upgrade.cjs).

The [installer](../stackos/cli/local_commands.py) uses `--force` to replace
a differing launchd plist, including one from a clone. Repeating the install
creates or repairs local state, migrations, plugin and skill mirrors, MCP
registration, the browser launcher and launchd autostart. It does not rotate
`auth.token` or `seed.bin`.

Generated payloads are ignored by git. `desktop/scripts/build-stackos-payload.sh`
builds a wheel, exports the frozen production dependency set from `uv.lock`,
installs those exact dependencies followed by the wheel without re-resolving
them, writes `build-info.json`, and writes a small `bin/stackos` wrapper that
the packaged Electron app can run. A stale lock or dependency conflict fails
the payload build. The payload vendors a standalone CPython runtime under
`.venv` (CPython `3.12.16` by default, overridable with
`STACKOS_DESKTOP_PYTHON`), including the standard library, `lib-dynload`, `site-packages`,
`bin/python`, and `libpython*.dylib`. The payload ships Playwright's Python package, its Node driver and
`bin/stackos.browser`. The signing hook grants JIT to the driver and excludes
that exact file from the second signing pass. The installer refreshes the
owned `~/.local/bin/stackos.browser` launcher with the current app path
and daemon settings. Desktop readiness triggers the external Chromium
download. Offline startup remains usable. See [browser sessions](browser-automation.md).

The app requires macOS 14 on Apple silicon. The TDLib library requires 14.0
and the Playwright driver requires 13.5. The build checks the native targets
against the app floor. The update feed uses Darwin 23.0.0 because the
updater compares against the kernel release reported by Node.

The existing `afterPack` signing hook recursively signs every Mach-O file under
the packaged `Resources/stackos` root, including `telegram-tdlib-runtime/lib/libtdjson.dylib`,
before Electron signs the outer app bundle. After signing the native library,
the hook refreshes its manifest digest inside the payload so integrity checks
validate the signed bytes.
The wrapper sets the
packaged `PYTHONHOME`, disables bytecode writes,
ignores user site packages, and clears ambient Python environment variables so
another Mac does not need uv, Python, Homebrew or the source checkout. It also enables Python safe-path mode so the
caller's working directory cannot shadow the packaged `stackos` module. Payload
creation executes the generated CLI from an isolated, deliberately hostile
Python environment before packaging. The macOS build repeats that smoke after
electron-builder finishes the signed/notarized `.app` bundle and before the
separate DMG notarization, metadata refresh, or stable artifact alias.

The app records a successful install using its version, payload version and
build ID, command mode, command path and base arguments. A changed build or
packaged executable path triggers repair even at the same public version.
For an unchanged install, see [startup reconciliation](setup.md#macos-desktop-app).

The macOS bundle icon is generated from the high-resolution desktop PNG:
`desktop/assets/stackos-icon.png`. `desktop/scripts/build-icons.mjs` builds
`desktop/assets/stackos-icon.icns` from that PNG for electron-builder. Keep
`ui/src/assets/stackos-icon.png` visually aligned with the desktop PNG. Vite
fingerprints the console icon for the browser tab, header and recovery screens.
On macOS, Electron sets the running Dock icon at readiness from the packaged
`desktop/src/stackos-splash.png`. Desktop doctor checks the console and splash
PNGs match. A Dock failure leaves the bundle icon in place and startup continues.

## Update Flow

The app uses a custom generic update endpoint through `electron-updater`'s
generic provider. The endpoint is a static HTTPS URL prefix served by the
website, for example:

```text
https://stackos.flowmonkey.io/StackOS/
```

FTP or another deploy tool may upload files into that website directory later,
but FTP is release infrastructure only. The desktop app never stores FTP
credentials and never speaks FTP; installed apps read update metadata and
artifacts over HTTPS.

At runtime, the endpoint comes from:

1. `STACKOS_UPDATE_URL`
2. packaged `resources/update-config.json`
3. development `desktop/update-config.json`

Release builds should set `STACKOS_UPDATE_URL` so `desktop/scripts/build-mac.mjs`
packages `resources/update-config.json` and asks electron-builder to emit the
generic-provider metadata. Production endpoints must use HTTPS. Local update
smokes may use `http://127.0.0.1:<port>/...` or `http://localhost:<port>/...`.
StackOS uses the public `electron-updater` event lifecycle: check emits
availability, download emits progress, `update-downloaded` is the only
install-ready signal, and install calls `quitAndInstall()` after that event.

The endpoint should serve the generated electron-updater metadata and artifacts,
for example:

```text
https://stackos.flowmonkey.io/StackOS/latest-mac.yml
https://stackos.flowmonkey.io/StackOS/stackos-1.1.1-mac-arm64.zip
https://stackos.flowmonkey.io/StackOS/stackos-1.1.1-mac-arm64.dmg
https://stackos.flowmonkey.io/StackOS/stackos-1.1.1-mac-arm64.zip.blockmap
https://stackos.flowmonkey.io/StackOS/stackos-latest-mac-arm64.dmg
```

Set `STACKOS_UPDATE_URL` to the directory URL (`https://stackos.flowmonkey.io/StackOS/`),
not to `latest-mac.yml`, a DMG, a ZIP, or a blockmap file. Electron's macOS
generic updater checks `latest-mac.yml` at that base URL; the YAML then points
to the downloadable ZIP artifact. The DMG can live in the same directory for
manual download and drag-and-drop installation. The website should link to the
stable `stackos-latest-mac-arm64.dmg` alias; updater metadata must continue to
reference the versioned ZIP and checksums from the same release build.

The website download link and future packaged `update-config.json` should both
use `https://stackos.flowmonkey.io/StackOS/`.

After an app update, the next launch sees a new app version or new packaged
payload build id and repeats the [installer flow](#installer-flow) to restart
the daemon so the running process uses the newly packaged code. Local DB,
generated assets, `seed.bin`, `auth.token`, and provider credentials remain in
the existing user-local StackOS state paths.

## Release Inputs

Release-grade macOS builds still need operator-supplied values:

- Apple Developer Team ID
- signing identity or certificate setup
- notarization credentials
- production update endpoint URL
- hosted `latest-mac.yml`, DMG, ZIP, and generated blockmap artifacts
- release notes and rollback instructions

macOS auto-update install/relaunch cannot be signed off from an unsigned build.
Unsigned local builds are useful for feed, discovery, download, and UI smoke
coverage only; the final install/relaunch gate must run from a signed installed
app copied out of the DMG.

Keep the Python package version, `stackos/__init__.py`, and
`desktop/package.json` synchronized for release updates. `electron-updater`
advertises new app versions from the desktop package metadata; the packaged
payload build info then decides whether the post-update install/repair path
needs to run even when a local test reuses the same public app version.

Do not commit these values. Pass them through the build environment or the
release system.

## Verification

Managed updates prepare through the packaged CLI before calling Electron's
installer. The controller retains MacUpdater's `update-downloaded.downloadedFile`
ZIP ref even when `downloadUpdate()` resolves an empty array, and disables
installation on ordinary app quit. The CLI reads the exact staged build-info
bytes; subsequent install/restart uses the shared maintenance transaction and
requires target identity, health and doctor. Keep actual signed app
install/relaunch proof separate from these source/fixture checks. See
[upgrade continuity and bootstrap](upgrade.md#what-happens-during-upgrade).

Dependency-light scaffold inspection needs Node.js and the source checkout,
without installed desktop packages or a running Electron app:

```bash
node desktop/scripts/doctor.mjs
node --check desktop/src/main.js
```

The complete desktop check requires the packages in `desktop/package.json`,
including the `electron-builder` dev dependency. Prepare them with the frozen
lockfile before running either equivalent check command:

```bash
pnpm --dir desktop install --frozen-lockfile
pnpm --dir desktop check
# Equivalent to the preceding check, not an additional gate:
make desktop-doctor
```

The `check` script runs syntax inspection, the scaffold doctor and regression
scripts. In particular, `test-release-metadata-refresh.cjs` invokes
`refresh-notarized-update-metadata.cjs`, which loads electron-builder's blockmap
implementation; `test-build-mac-isolation.cjs` also loads its configuration and
file-matching implementation. These checks use synthetic artifacts and do not
launch the desktop app or perform signed release packaging. A missing builder
module is a dependency setup failure, not a successful scaffold-only check.
Do not install dependencies concurrently with checks or packaging that use the
same dependency directory.

Release checks, using the configured private API-key route:

```bash
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py preflight
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py build
```

Build-config smoke without invoking electron-builder:

```bash
STACKOS_DESKTOP_BUILD_DRY_RUN=1 \
STACKOS_UPDATE_URL="http://127.0.0.1:8765/stackos/macos" \
node desktop/scripts/build-mac.mjs
```

Strict release-config smoke with the same private API-key loader:

```bash
STACKOS_DESKTOP_BUILD_DRY_RUN=1 \
CSC_NAME="SERGEY RURA (TSHN26FR48)" \
STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" \
.venv/bin/python scripts/desktop-release.py build
```

After building signed artifacts, verify signatures and stapling before sharing
outside the build machine:

```bash
version=$(node -p "require('./desktop/package.json').version")
dmg="desktop/dist/stackos-${version}-mac-arm64.dmg"
codesign --verify --deep --strict --verbose=2 desktop/dist/mac-arm64/StackOS.app
spctl --assess --type open --context context:primary-signature --verbose "$dmg"
xcrun stapler validate "$dmg"
PYTHONHOME=/tmp/bad PYTHONPATH=/tmp/bad desktop/dist/mac-arm64/StackOS.app/Contents/Resources/stackos/bin/stackos --version
```

The build already runs the packaged CLI smoke and fails closed; the explicit
command above remains release evidence from the signed artifact.

For a browser change, exercise the built package in a temporary home with
its own daemon, project and local test page. This downloads Chromium and
opens a visible window. It verifies that two tabs and the worker survive
a daemon restart, then checks the saved session and site storage after a
full browser stop. If shutdown cannot be confirmed, the test prints the
fixture path and keeps it intact for recovery.

```bash
.venv/bin/python desktop/scripts/smoke-browser.py desktop/dist/mac-arm64/StackOS.app
```

Standalone payload checks should also confirm no build-machine paths leak into
the app resources:

```bash
rg "/Users/|\\.local/share/uv|payload-build" desktop/dist/mac-arm64/StackOS.app/Contents/Resources/stackos
find desktop/dist/mac-arm64/StackOS.app/Contents/Resources/stackos/.venv -name '*.pyc' -o -name '__pycache__'
```

Manual release smoke should install the DMG, launch the installed app, confirm
the UI loads from `127.0.0.1:5180`, run Doctor from the app menu, and verify
update metadata is reachable from the custom endpoint. Do not run the update
smoke from the mounted DMG volume: Squirrel.Mac cannot update an app from a
read-only volume, so the app must be copied to `/Applications` or another
writable app location before testing download/install.

Local update-channel smoke before website hosting exists:

1. Build or keep an older installed `StackOS.app` in `/Applications` or another
   writable app location. Do not launch it from the mounted DMG.
2. Build a newer desktop artifact with
   `STACKOS_UPDATE_URL="http://127.0.0.1:8765/stackos/macos" pnpm --dir desktop run dist:mac:dev`.
3. Serve the generated metadata and artifacts from a local static server rooted
   at the directory that contains `stackos/macos/latest-mac.yml`.
4. Launch the installed older app with the same `STACKOS_UPDATE_URL` override
   or with a packaged update config pointed at the local URL.
5. Check for updates and download. Install/relaunch is a valid pass only when
   the app is signed; unsigned local apps may stop after download/UI evidence.
6. Confirm the UI loads from `127.0.0.1:5180`, Doctor passes, and
   `~/.local/share/stackos/stackos.db`, `~/.local/state/stackos/seed.bin`, and
   `~/.local/state/stackos/auth.token` still exist and were not rotated.

For a failure smoke, point `STACKOS_UPDATE_URL` at a missing or malformed local
feed. The app should show a readable update error and leave local StackOS state
unchanged.

For a cold-start smoke, stop the disposable daemon before launching the
app. Verify service recovery, daemon health and UI load. To exercise the
[full installer](#installer-flow), use a new payload or request repair.
Stopping the daemon alone does not change the recorded payload identity.
