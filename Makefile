# Tik Manager 5 jobs on macOS and Linux: make help, make dev, make check, make installer...
# Every target runs packaging/make.py, which make.bat runs too (see docs/maintaining/packaging.md).
# A target that takes a platform reads TARGET (win-x64, osx-arm64, osx-x64, linux-x64);
# without it, the computer you run it on.

# The .venv's Python only when it runs: a venv whose base Python was removed or upgraded
# keeps a dangling bin/python, and "make dev" (run by python3) then makes it again.
ifndef PYTHON
PYTHON := $(shell .venv/bin/python -c "" >/dev/null 2>&1 && echo .venv/bin/python || echo python3)
endif
MAKE_PY := $(PYTHON) packaging/make.py

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show available commands
	@echo ""
	@echo "Usage: make <target> [TARGET=osx-arm64] [PROJECT=/path/to/project]"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	 | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --------------------------------------------------
# Development
# --------------------------------------------------

.PHONY: dev
# DCC=maya,houdini puts the checkout into those DCCs only; DCC=none into none.
dev: ## Make .venv (or reuse it), install what is missing, then the DCCs (DCC=...)
	$(MAKE_PY) dev $(DCC)

.PHONY: shell
shell: ## Open a new shell with .venv active (exit to leave)
	@$(MAKE_PY) shell

.PHONY: check
check: ## Lint, format check and every test (run before a commit)
	$(MAKE_PY) check

.PHONY: lint
lint: ## ruff check and ruff format --check
	$(MAKE_PY) lint

.PHONY: format
format: ## ruff format and ruff check --fix
	$(MAKE_PY) format

# make.bat takes "make tests --unit"; GNU make reads --unit as its own option, so here
# the suites are targets of their own. ARGS go to pytest (make tests-unit ARGS="-k publish").
.PHONY: tests
tests: ## Every test (engine, bridge, hub)
	$(MAKE_PY) tests $(ARGS)

.PHONY: tests-unit
tests-unit: ## Engine, bridge and services: no real projects or processes
	$(MAKE_PY) tests --unit $(ARGS)

.PHONY: tests-integration
tests-integration: ## Real projects on disk, many processes, builds, Maya, slow tests
	$(MAKE_PY) tests --integration $(ARGS)

.PHONY: tests-hub
tests-hub: ## The hub's tests (PySide6, off screen)
	$(MAKE_PY) tests --hub $(ARGS)

.PHONY: hub
hub: ## Run the hub from this checkout (PROJECT=... opens a project)
	$(MAKE_PY) hub $(PROJECT)

.PHONY: dcc-list
dcc-list: ## The DCCs found here and whether Tik Manager is in them
	$(MAKE_PY) dcc-list

.PHONY: dcc-install
# DCC=trigger3 (or maya,houdini) names the DCCs; Trigger is installed only when named.
dcc-install: ## Put this checkout's Tik Manager into every DCC found (DCC=...)
	$(MAKE_PY) dcc-install $(DCC)

.PHONY: dcc-uninstall
dcc-uninstall: ## Take it out of the DCCs again (DCC=...)
	$(MAKE_PY) dcc-uninstall $(DCC)

.PHONY: docs-ref
docs-ref: ## Regenerate the command line and sidecar pages from the code
	$(MAKE_PY) docs-ref

.PHONY: docs
docs: ## Build the documentation site into build/docs
	$(MAKE_PY) docs

# --------------------------------------------------
# Packaging
# --------------------------------------------------

.PHONY: version
version: ## Print the version stamp
	@$(MAKE_PY) version

.PHONY: installer
installer: ## The installer for this computer (.dmg on a Mac, .deb and .tar.gz on Linux)
	$(MAKE_PY) installer $(TARGET)

.PHONY: stage
stage: ## Only lay out the install folder in build/stage-<TARGET>
	$(MAKE_PY) stage $(TARGET)

.PHONY: server
server: ## The relay and gateway package
	$(MAKE_PY) server $(TARGET)

.PHONY: smoke
smoke: ## Smoke-test build/stage-<TARGET> as CI tests an installed copy
	$(MAKE_PY) smoke $(TARGET)

.PHONY: release
release: ## check, installer, server and smoke in one go
	$(MAKE_PY) release

.PHONY: clean
clean: ## Delete build/
	$(MAKE_PY) clean
