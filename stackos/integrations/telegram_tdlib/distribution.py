"""Reviewed macOS TDLib input shared by the standalone builder and daemon."""

TDLIB_VERSION = "1.8.71"
TDLIB_SOURCE_COMMIT = "1b9efe84d6e9a2e2f6eadeeea32b0726d2b8c25d"
PACKAGE_VERSION = "0.1008071.0"
TDLIB_REGISTRY_INPUT = {
    "input_variant": f"npm-prebuilt-{PACKAGE_VERSION}",
    "mode": "verified-registry-prebuilt",
    "source_verification": "registry-integrity-pinned",
    "package": "@prebuilt-tdlib/darwin-arm64",
    "package_version": PACKAGE_VERSION,
    "package_url": (
        "https://registry.npmjs.org/@prebuilt-tdlib/darwin-arm64/-/"
        f"darwin-arm64-{PACKAGE_VERSION}.tgz"
    ),
    "package_integrity": (
        "sha512-vBESDiVOeCe54c1l/tQeHYJtnXpeFDV5jc8DmfkEc3q9cSOpzZrsst7pT+V1/"
        "xfP05QOi2YmnSjLDO5Va/IT6A=="
    ),
    "package_sha256": "12655d4ae7f1ddbd913584e79259de62ebd2f773caca559535f9e4c7d37cbc63",
    "input_sha256": "316aa515d2d271796bec1ae5e2b0106fa771217d23f4a9359218c23f80e556ab",
}
