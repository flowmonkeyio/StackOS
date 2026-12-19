# Dependency map

The December 11, 2026 registry review covered 88 direct declarations at
`81fd2bb0`. The manifests at `befc3969` contain **91**. Of the original
entries, 54 moved up, 22 kept their locked versions and 12 were removed.
Fifteen became direct dependencies, including packages already in the lockfiles.
Of the 76 retained entries, 70 match the review's PyPI stable version or npm
`latest` tag. The six exceptions are listed below.

| Component | Direct before → after | Locked versions before → after | Dependency sources |
|---|---:|---:|---|
| Python | 30 → 36 | 112 → 99 | [Manifest](../pyproject.toml) · [Lock](../uv.lock) |
| Vue console | 35 → 31 | 451 → 361 | [Manifest](../ui/package.json) · [Lock](../ui/pnpm-lock.yaml) |
| Desktop | 4 → 4 | 282 → 276 | [Manifest](../desktop/package.json) · [Lock](../desktop/pnpm-lock.yaml) |
| Website | 19 → 20 | 1,152 → 1,011 | [Manifest](../website/package.json) · [Lock](../website/pnpm-lock.yaml) |
| OAuth callback relay | 0 → 0 | 0 → 0 | [Manifest](../workers/oauth-callback-relay/package.json) · [Lock](../workers/oauth-callback-relay/pnpm-lock.yaml) |

Versions below are lock resolutions. A dash means the package had no direct
declaration in that component. The [CSV of all changed resolutions](../reports/dependencies/versions.csv)
includes transitive packages and every parallel version of each affected name.
The manifests control allowed ranges. A fresh wheel install can resolve
different versions within them.

## Compatibility decisions

| Component | Selected | Registry comparison | Constraint |
|---|---|---|---|
| Python | HTTPX 0.28.1 | 0.29.0 | [pytest-httpx 0.36.2](https://pypi.org/pypi/pytest-httpx/0.36.2/json) requires 0.28.x. The wheel keeps the same API as the tests. |
| Python | Boto3 and Botocore 1.43.127 | 1.44.23 each | [stackos-connectors 0.2.10](https://pypi.org/pypi/stackos-connectors/0.2.10/json) requires both below 1.44. Botocore also requires python-dateutil below 3, locked at 2.9.0.post0. |
| Console | TypeScript 5.9.3 | 7.0.2 | openapi-typescript 7.13.0 requires 5.x. typescript-eslint 8.75.0 requires a version below 6.1. |
| Website | TypeScript 6.0.3 | 7.0.2 | Strict peer resolution rejected 7.0.2 because @volar/typescript and @volar/language-service 2.4.33 require a version below 7. |
| Console and website | @types/node 22.20.8 | 26.6.12 | Match the Node 22 build environment. Only the console declared these types previously. |

## Build tools and installed assets

- StackOS requires Python 3.12 or newer. The migration used uv 0.13.14
  (previously 0.9.28) and Node.js 22.23.1. These are build environment
  versions. All four JavaScript manifests moved from pnpm 10.28.0 to
  12.29.0 with integrity hashes. The relay
  uses the Node test runner and the system zip utility.
- The [desktop build](desktop-distribution.md) targets Apple silicon on
  macOS 14 or newer. The updater uses Darwin 23.0.0. The new minimum covers
  [TDLib](../stackos/integrations/telegram_tdlib/distribution.py) 1.8.67 → 1.8.71,
  staged from `@prebuilt-tdlib/darwin-arm64@0.1008071.0` by default.
  The original input remains available for explicit legacy builds.
- The [browser runtime](browser-automation.md) replaces gstack 1.91.242.0,
  Bun 1.4.4 and their Playwright 1.62.1 dependency with Python Playwright
  1.66.0 and its Node driver. After service readiness the desktop downloads
  full Chromium revision 1259 and FFmpeg revision 1013 into the data directory.
  [Distribution checks](../stackos/browser/distribution.py) verify the matched
  trees before activation. Browser repair preserves profiles. The Playwright
  test packages below serve the two web projects separately.

## Python

FastAPI drops the standard extras. Uvicorn keeps its standard extras.
Starlette, websockets, SQLAlchemy and Pydantic now have explicit runtime
requirements. The unused Anthropic SDK and Freezegun leave the manifest.
The OTLP HTTP exporter is a test dependency. The isolated build backend
changes from unpinned Hatchling to the same 1.33.0 pin as the dev group,
counted once.

| Package | Group | Before | After |
|---|---|---:|---:|
| `alembic` | runtime | 1.20.1 | 1.20.1 |
| `anthropic` | runtime | 0.100.0 | — |
| `apscheduler` | runtime | 3.11.3 | 3.11.3 |
| `boto3` | runtime | 1.43.121 | 1.43.127 |
| `botocore` | runtime | 1.43.121 | 1.43.127 |
| `cryptography` | runtime | 48.0.1 | 51.0.1 |
| `fastapi` | runtime | 0.162.0 | 0.168.0 |
| `httpx` | runtime | 0.28.1 | 0.28.1 |
| `jsonschema` | runtime | 4.26.0 | 4.26.0 |
| `mcp` | runtime | 2.3.0 | 2.3.0 |
| `playwright` | runtime | — | 1.66.0 |
| `pydantic` | runtime | — | 2.14.4 |
| `pydantic-settings` | runtime | 2.16.2 | 2.16.4 |
| `python-dotenv` | runtime | 1.2.4 | 1.2.4 |
| `pyyaml` | runtime | 6.0.3 | 6.0.4 |
| `s3transfer` | runtime | 0.19.3 | 0.19.3 |
| `sqlalchemy` | runtime | — | 2.1.10 |
| `sqlmodel` | runtime | 0.0.44 | 0.0.50 |
| `stackos-connectors` | runtime | 0.2.10 | 0.2.10 |
| `starlette` | runtime | — | 1.10.0 |
| `structlog` | runtime | 26.1.0 | 26.1.0 |
| `tomlkit` | runtime | 0.15.2 | 0.15.3 |
| `typer` | runtime | 0.27.3 | 0.29.3 |
| `uvicorn` | runtime | 0.54.0 | 0.56.0 |
| `websockets` | runtime | — | 17.4 |
| `build` | dev | 1.6.1 | 1.6.1 |
| `freezegun` | dev | 1.5.5 | — |
| `graphql-core` | dev | 3.2.13 | 3.3.2 |
| `hatchling` | dev | 1.33.0 | 1.33.0 |
| `httpcore` | dev | — | 1.0.9 |
| `mypy` | dev | 2.4.1 | 2.4.1 |
| `opentelemetry-exporter-otlp-proto-http` | dev | — | 1.46.1 |
| `packaging` | dev | — | 26.4 |
| `pytest` | dev | 9.2.0 | 9.2.0 |
| `pytest-asyncio` | dev | 1.4.1 | 1.5.0 |
| `pytest-httpx` | dev | 0.36.2 | 0.36.2 |
| `pytest-xdist` | dev | 3.8.0 | 3.9.0 |
| `ruff` | dev | 0.17.3 | 0.17.7 |

Project Notes uses the already locked `markdown-it-py` 4.3.0 directly for
Markdown tokens, including recognition of code blocks and inline code.

## Vue console

The console and website move from the individual Vue Flow packages to
`@xyflow/vue`. Tailwind 4 uses its Vite plugin in place of the direct
PostCSS and Autoprefixer setup. DOMPurify provides its own types.

| Package | Group | Before | After |
|---|---|---:|---:|
| `@dagrejs/dagre` | runtime | 3.1.3 | 3.1.5 |
| `@fontsource-variable/inter` | runtime | 5.3.0 | 5.3.1 |
| `@fontsource-variable/jetbrains-mono` | runtime | 5.3.0 | 5.3.1 |
| `@heroicons/vue` | runtime | 2.2.0 | 2.2.0 |
| `@vue-flow/background` | runtime | 1.3.2 | — |
| `@vue-flow/controls` | runtime | 1.1.3 | — |
| `@vue-flow/core` | runtime | 1.48.2 | — |
| `@vue-flow/minimap` | runtime | 1.5.4 | — |
| `@xyflow/vue` | runtime | — | 2.1.0 |
| `chart.js` | runtime | 4.6.1 | 4.6.3 |
| `dompurify` | runtime | 3.4.17 | 3.5.1 |
| `marked` | runtime | 14.1.4 | 18.4.1 |
| `pinia` | runtime | 2.3.1 | 4.1.0 |
| `vue` | runtime | 3.5.44 | 3.5.47 |
| `vue-router` | runtime | 4.6.4 | 5.7.1 |
| `@axe-core/playwright` | dev | 4.14.0 | 4.14.1 |
| `@eslint/js` | dev | 9.39.5 | 10.0.1 |
| `@playwright/test` | dev | 1.64.1 | 1.66.0 |
| `@tailwindcss/vite` | dev | — | 4.3.5 |
| `@types/dompurify` | dev | 3.2.0 | — |
| `@types/node` | dev | 20.19.43 | 22.20.8 |
| `@vitejs/plugin-vue` | dev | 5.2.4 | 6.1.1 |
| `@vue/test-utils` | dev | 2.5.1 | 2.6.0 |
| `autoprefixer` | dev | 10.6.2 | — |
| `eslint` | dev | 9.39.5 | 10.17.0 |
| `eslint-plugin-vue` | dev | 9.33.0 | 10.13.0 |
| `globals` | dev | — | 17.15.0 |
| `jsdom` | dev | 25.0.1 | 31.2.0 |
| `openapi-typescript` | dev | 7.13.0 | 7.13.0 |
| `postcss` | dev | 8.5.32 | — |
| `prettier` | dev | 3.9.10 | 3.10.2 |
| `tailwindcss` | dev | 3.4.19 | 4.3.5 |
| `typescript` | dev | 5.9.3 | 5.9.3 |
| `typescript-eslint` | dev | 8.72.1 | 8.75.0 |
| `vite` | dev | 5.4.21 | 8.4.2 |
| `vitest` | dev | 2.1.9 | 5.1.2 |
| `vue-eslint-parser` | dev | 9.4.3 | 10.5.1 |
| `vue-tsc` | dev | 2.2.12 | 3.4.1 |

## Desktop

Electron is a development dependency for packaging and supplies the desktop
runtime. The [build policy](../desktop/pnpm-workspace.yaml) allows Electron's
install script and disables the Windows installer script.

| Package | Group | Before | After |
|---|---|---:|---:|
| `electron-log` | runtime | 5.4.4 | 5.4.4 |
| `electron-updater` | runtime | 6.8.11 | 6.8.11 |
| `electron` | dev | 39.8.10 | 45.7.0 |
| `electron-builder` | dev | 26.18.0 | 26.18.0 |

## Website

Nuxt SEO uses Satori and Zod with an explicit unstorage 1.17.6 to satisfy
the image generator's 1.x peer. Stable direct versions can still bring in
prereleases. The locked `@nuxt/nitro-v3-server@4.7.1` separately resolves
unstorage 2.0.0-beta.0, ofetch 2.0.0-alpha.3 and unenv 2.0.0-rc.25.

| Package | Group | Before | After |
|---|---|---:|---:|
| `@fontsource-variable/jetbrains-mono` | runtime | 5.3.0 | 5.3.1 |
| `@fontsource-variable/manrope` | runtime | 5.3.0 | 5.3.2 |
| `@nuxt/content` | runtime | 3.16.2 | 3.17.0 |
| `@nuxt/image` | runtime | 2.2.0 | 2.2.1 |
| `@nuxt/scripts` | runtime | 1.3.12 | 1.3.15 |
| `@nuxtjs/seo` | runtime | 5.3.16 | 6.2.0 |
| `@resvg/resvg-js` | runtime | 2.6.2 | 2.6.2 |
| `@vue-flow/background` | runtime | 1.3.2 | — |
| `@vue-flow/controls` | runtime | 1.1.3 | — |
| `@vue-flow/core` | runtime | 1.48.2 | — |
| `@xyflow/vue` | runtime | — | 2.1.0 |
| `better-sqlite3` | runtime | 12.11.1 | 13.2.0 |
| `nuxt` | runtime | 4.6.3 | 4.7.1 |
| `satori` | runtime | 0.33.5 | 0.64.3 |
| `unstorage` | runtime | — | 1.17.6 |
| `vue` | runtime | 3.5.44 | 3.5.47 |
| `yaml` | runtime | 2.9.1 | 2.9.1 |
| `zod` | runtime | — | 4.6.7 |
| `@axe-core/playwright` | dev | 4.14.0 | 4.14.1 |
| `@playwright/test` | dev | 1.64.1 | 1.66.0 |
| `@types/node` | dev | — | 22.20.8 |
| `typescript` | dev | 5.9.3 | 6.0.3 |
| `vue-tsc` | dev | 2.2.12 | 3.4.1 |

## Reproduce the locked version comparison

From the repository root with both revisions available, use the project's
Python environment with PyYAML. The command prints the CSV to standard output.
It counts unique package and version pairs across platforms and dependency
groups, excluding the local StackOS package. For pnpm 12 the last YAML
document describes application packages. The first covers the package manager
and its optional binaries. Peer combinations, integrity hashes and dependency
edges remain in the locks. Multiple versions in a CSV field are space-separated.

```sh
.venv/bin/python - <<'PY'
import csv
import subprocess
import sys
import tomllib

import yaml

before = "81fd2bb0a490f9cc6fd01af07e35a072a370afa3"
after = "befc3969bae62af89d1f851914cb1e994d358155"
projects = ["python", "ui", "desktop", "website", "workers/oauth-callback-relay"]


def read(ref, path):
    return subprocess.check_output(["git", "show", f"{ref}:{path}"], text=True)


def versions(ref, project):
    if project == "python":
        packages = tomllib.loads(read(ref, "uv.lock"))["package"]
        return {p["name"] + "@" + p["version"] for p in packages if p["name"] != "stackos"}
    if project == "workers/oauth-callback-relay" and ref == before:
        return set()  # The relay had no lockfile or dependencies.
    lock = list(yaml.safe_load_all(read(ref, project + "/pnpm-lock.yaml")))[-1]
    return set(lock.get("packages", {}))


writer = csv.writer(sys.stdout, lineterminator="\n")
writer.writerow(["project", "package", "before", "after"])
for project in projects:
    old, new = versions(before, project), versions(after, project)
    changes = {}
    for key in old | new:
        name, version = key.rsplit("@", 1)
        pair = changes.setdefault(name, [[], []])
        if key in old:
            pair[0].append(version)
        if key in new:
            pair[1].append(version)
    for name, (a, b) in sorted(changes.items()):
        if a != b:
            writer.writerow([project, name, " ".join(sorted(a)), " ".join(sorted(b))])
PY
```
