# StackOS Makefile
# All targets idempotent unless documented otherwise.
# Reserved targets print a clear placeholder and exit 0.

SHELL := /bin/bash
PYTHON ?= uv run python
UV ?= uv
UI_TEST_ARGS ?=

ifneq (,$(wildcard .env.local))
include .env.local
export
endif

.DEFAULT_GOAL := help

.PHONY: help install serve dev-ui build-ui signoff register-codex register-claude \
        install-agent-assets install-skills-codex install-skills-claude \
        install-plugins desktop-install desktop-dev desktop-payload \
        desktop-dist desktop-doctor \
        install-launchd doctor test test-python test-transfer-connectors ui-deps test-ui-unit test-ui-e2e migrate lint \
        format typecheck gen-types clean uninstall backup restore \
        rotate-seed rotate-token

help: ## Show this help with all targets
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  \033[36m%-26s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Full dev install — deps + migrate + UI bundle + plugin + MCP + doctor
	@echo "==> Preparing existing runtime before dependency replacement"
	@if [ -x .venv/bin/python ]; then .venv/bin/python -m stackos prepare-upgrade; fi
	@echo "==> Installing Python deps"
	$(UV) sync --all-extras
	@echo "==> Bootstrapping daemon state (creates seed + auth.token if absent)"
	$(PYTHON) -m stackos init
	@echo "==> Installing native gstack browser runtime"
	$(PYTHON) -m stackos install --skip-doctor
	@echo "==> Verifying committed UI bundle (stackos/ui_dist/ is committed)"
	@if [ -f stackos/ui_dist/index.html ]; then \
	  echo "  ui_dist/index.html present"; \
	else \
	  echo "  ui_dist/ missing — running \`make build-ui\` to regenerate"; \
	  $(MAKE) build-ui; \
	fi
	@echo "==> Repairing bridge MCP registrations"
	@if [ -x .venv/bin/python ]; then \
	  .venv/bin/python -m stackos install --mcp-only --skip-doctor; \
	else \
	  $(PYTHON) -m stackos install --mcp-only --skip-doctor; \
	fi
	@echo "==> Installing runtime skill mirrors"
	@bash scripts/install-codex.sh
	@bash scripts/install-claude.sh
	@echo "==> Installing plugins"
	@bash scripts/install-plugins.sh
	@echo "==> Running doctor (daemon-down is allowed before \`make serve\`; hard failures stop install)"
	@bash scripts/install-doctor.sh
	@echo "==> install complete"

serve: ## Run the daemon foreground on 127.0.0.1:5180
	$(PYTHON) -m stackos serve

dev-ui: ## Run Vite dev server alongside the daemon
	@if [ -d ui ]; then cd ui && pnpm dev; else echo "ui/ not available in this checkout"; exit 0; fi

ui-deps: ## Prepare locked UI dependencies once for all requested UI targets
	@if [ -d ui ]; then \
	  cd ui && pnpm install --frozen-lockfile --reporter=append-only; \
	  status=$$?; \
	  if [ "$$status" -ne 0 ]; then \
	    echo "UI dependency setup failed (exit $$status): pnpm install --frozen-lockfile" >&2; \
	  fi; \
	  exit "$$status"; \
	else echo "ui/ not available in this checkout"; exit 0; fi

build-ui: ui-deps ## Build Vue UI into stackos/ui_dist/
	@if [ -d ui ]; then cd ui && pnpm build; else echo "ui/ not available in this checkout"; exit 0; fi

desktop-install: ## Install Electron desktop dependencies
	@if [ -d desktop ]; then cd desktop && pnpm install --frozen-lockfile --strict-peer-dependencies && pnpm exec install-electron; else echo "desktop/ not available in this checkout"; exit 0; fi

desktop-dev: ## Run the macOS Electron shell against the local daemon
	@if [ -d desktop ]; then cd desktop && pnpm start; else echo "desktop/ not available in this checkout"; exit 0; fi

desktop-payload: ## Build the packaged StackOS Python payload for Electron
	@if [ -d desktop ]; then cd desktop && pnpm run payload; else echo "desktop/ not available in this checkout"; exit 0; fi

desktop-dist: build-ui desktop-install ## Build unsigned macOS development artifacts
	@if [ -d desktop ]; then cd desktop && pnpm run dist:mac:dev; else echo "desktop/ not available in this checkout"; exit 0; fi

desktop-doctor: ## Validate desktop scaffold, updater contracts, and lifecycle smoke tests
	@if [ -d desktop ]; then cd desktop && pnpm run check; else echo "desktop/ not available in this checkout"; exit 0; fi

signoff: lint typecheck test-python test-ui-unit ## Before commit/release: lint, types, complete Python suite, UI tests and build
	@if [ -d ui ]; then cd ui && pnpm build; else echo "ui/ not available in this checkout"; exit 0; fi

test-transfer-connectors: ## Verify Amazon S3 and FTP contracts, auth, actions, MCP/audit, and packaging
	$(UV) run pytest \
		tests/unit/test_connector_contract_docs.py \
		tests/unit/test_plugin_manifest.py \
		tests/unit/test_operation_responses.py \
		tests/integration/test_integrations/test_s3.py \
		tests/integration/test_integrations/test_ftp.py \
		tests/integration/test_repositories/test_s3_actions.py \
		tests/integration/test_repositories/test_ftp_actions.py \
		tests/integration/test_repositories/test_auth_providers.py \
		tests/integration/test_mcp/test_mcp_s3_actions.py \
		tests/integration/test_mcp/test_mcp_ftp_cloudflare_actions.py \
		tests/integration/test_install_scripts/test_pipx_wheel_layout.py \
		-q

migrate: ## Run alembic migrations forward
	$(UV) run alembic upgrade head

test: test-python test-ui-unit ## Run the complete Python suite and UI unit tests

test-python: ## Run every Python test once and report the slowest tests
	$(UV) run pytest tests -q --durations=20

test-ui-unit: ui-deps ## Run UI unit tests
	@if [ -d ui ]; then cd ui && pnpm test $(UI_TEST_ARGS); else echo "ui/ not available in this checkout"; exit 0; fi

test-ui-e2e: ui-deps ## Run UI E2E tests
	@if [ -d ui ]; then cd ui && pnpm e2e; else echo "ui/ not available in this checkout"; exit 0; fi

lint: ## Run ruff check + format-check
	$(UV) run ruff check .
	$(UV) run ruff format --check .

format: ## Apply ruff format + auto-fix lints
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

typecheck: ## Run mypy on the package
	$(UV) run mypy stackos

gen-types: ## Regenerate ui/src/api.ts from the source OpenAPI spec
	bash scripts/gen-types.sh

doctor: ## Diagnose local install state
	@bash scripts/doctor.sh

clean: ## Remove caches and build artifacts (preserves DB at ~/.local/share/stackos/)
	rm -rf __pycache__ .ruff_cache .mypy_cache .pytest_cache build dist
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type d -name '*.egg-info' -prune -exec rm -rf {} +

register-codex: ## Register bridge MCP server with Codex CLI
	@bash scripts/register-mcp-codex.sh

register-claude: ## Register bridge MCP server with Claude Code
	@bash scripts/register-mcp-claude.sh

install-agent-assets: ## Refresh StackOS skills and plugin assets for local agent runtimes
	@echo "==> Installing runtime skill mirrors"
	@bash scripts/install-codex.sh
	@bash scripts/install-claude.sh
	@echo "==> Installing plugins"
	@bash scripts/install-plugins.sh

install-skills-codex: ## Install skills into ~/.codex/skills/stackos/
	@bash scripts/install-codex.sh

install-skills-claude: ## Install skills into ~/.claude/skills/stackos/
	@bash scripts/install-claude.sh

install-plugins: ## Install StackOS plugin into ~/.codex/plugins and ~/.agents marketplace
	@bash scripts/install-plugins.sh

install-launchd: ## Install launchd autostart for the daemon
	@bash scripts/install-launchd.sh

uninstall: ## Remove installed skills/plugins/MCP entries; preserve DB + seed
	@echo "==> Booting out launchd job (if loaded)"
	@bash scripts/install-launchd.sh --uninstall
	@echo "==> Removing managed global browser launcher"
	@$(PYTHON) -c 'from stackos.install import remove_browser_launcher; ok, message = remove_browser_launcher(); print(message); raise SystemExit(0 if ok else 1)'
	@echo "==> Removing skills"
	@rm -rf "$(HOME)/.codex/skills/stackos" "$(HOME)/.claude/skills/stackos"
	@echo "==> Removing plugins"
	@bash scripts/install-plugins.sh --remove || true
	@echo "==> Unregistering bridge MCP for Codex CLI"
	@bash scripts/register-mcp-codex.sh --remove || true
	@echo "==> Unregistering bridge MCP for Claude Code"
	@bash scripts/register-mcp-claude.sh --remove || true
	@echo "==> Note: ~/.local/share/stackos/ (DB) and ~/.local/state/stackos/ (seed + token) preserved."
	@echo "==> uninstall complete"

backup: ## Create encrypted backup of local state and enrolled external folders
	$(PYTHON) -m stackos backup

restore: ## Verify encrypted archive into fresh folder (ARCHIVE= KEY= OUTPUT=)
	@test -n "$(ARCHIVE)" -a -n "$(KEY)" -a -n "$(OUTPUT)" || { echo "Usage: make restore ARCHIVE=/path/archive.sbak KEY=/path/private.pem OUTPUT=/new/recovery"; exit 2; }
	$(PYTHON) -m stackos restore "$(ARCHIVE)" --private-key-file "$(KEY)" --output-dir "$(OUTPUT)"

rotate-seed: ## Re-encrypt all integration_credentials with a new seed
	$(PYTHON) -m stackos rotate-seed --reencrypt

rotate-token: ## Generate new auth token and update MCP configs
	$(PYTHON) -m stackos rotate-token --yes
