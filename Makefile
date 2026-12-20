.PHONY: help build build-go build-mojo build-python build-release-assets test test-unit test-release test-release-assets test-integration test-perf test-python test-python-unit test-python-gui test-go test-mojo test-web setup-web lint lint-tests lint-python lint-go lint-mojo format format-python format-mojo format-tests format-go install sync sync-root sync-python sync-go run-python-cli run-python-gui run-go-cli run-mojo-cli run-mojo-py-cli run-web clean

VERSION := $(shell cat VERSION)
RELEASE_DIR := dist/release

help: ## Show available targets
	@awk -F ':.*?## ' '/^#########/ {printf "\n%s\n", $$0} /^[a-zA-Z_-]+:.*?## / {printf "%-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

######### TEST #########

test: test-python test-go test-mojo test-integration test-perf ## Run all suites (unit + integration + perf)

test-unit: test-python-unit test-go test-mojo ## Run all unit suites (python/go/mojo)

test-release: ## Release automation unit tests (tools/release.py)
	uv run --project python pytest -p no:pytest-qt -o python_files=test_release.py tests/test_release.py

test-release-assets: ## Smoke-test staged release assets in dist/release (incl. clean-container mojo)
	uv run --no-project --python 3.15 python tools/check_release_assets.py

test-perf: ## Python pytest-benchmark performance tests
	$(MAKE) -C python test-perf

test-integration: build-go ## Cross-flavour comparison via tests/test_integration.py
	uv run pytest tests/test_integration.py -v

test-python: ## Python pytest suite (unit only; GUI has own target)
	$(MAKE) -C python test

test-python-unit: ## Python unit tests only (fast)
	$(MAKE) -C python test-unit

test-python-gui: ## Python Qt GUI tests (needs display/xvfb)
	$(MAKE) -C python test-gui

test-go: ## Go test suite
	$(MAKE) -C go test

test-mojo: ## Mojo test suite (needs mojo toolchain)
	$(MAKE) -C mojo test

######### LINT #########

lint: lint-python lint-go lint-mojo lint-tests ## Run all linters

lint-python: ## Ruff check+format, mypy, ty, bandit, lock check on python/
	$(MAKE) -C python lint

lint-go: ## golangci-lint, gofmt check, tidy diff
	$(MAKE) -C go lint

lint-mojo: ## mblack on mojo/
	$(MAKE) -C mojo lint

lint-tests: ## Ruff check+format + mypy + ty on tests/, web/ and tools/
	uv run ruff check tests web tools
	uv run ruff format --check tests web tools
	uv run --group dev --group web mypy tests web tools
	uv run --group dev --group web ty check tests web tools

######### FORMAT #########

format: format-python format-mojo format-tests format-go ## Auto-format all flavours

format-python: ## ruff format on python/
	$(MAKE) -C python format

format-mojo: ## mblack on mojo/
	$(MAKE) -C mojo format

format-tests: ## ruff format on tests/, web/ and tools/
	uv run ruff format tests web tools

format-go: ## gofmt -s
	$(MAKE) -C go format

######### SYNC #########

sync: sync-root sync-python sync-go ## Upgrade dep versions & re-sync all flavours

sync-root:
	uv lock --upgrade
	uv sync --group dev --group web

sync-python:
	$(MAKE) -C python sync

sync-go:
	$(MAKE) -C go sync

######### BUILD / INSTALL #########

build: build-go build-mojo build-python ## Build all packages into ./dist (go/mojo CLIs + python wheel/sdist)

build-release-assets: ## Build versioned release assets into dist/release (go cross, mojo, python, checksums)
	rm -rf $(RELEASE_DIR)
	mkdir -p $(RELEASE_DIR)
	$(MAKE) -C go build-release-assets VERSION=$(VERSION) RELEASE_DIR="$(abspath $(RELEASE_DIR))"
	$(MAKE) -C mojo build-release-assets VERSION=$(VERSION) RELEASE_DIR="$(abspath $(RELEASE_DIR))"
	uv build --project python --out-dir $(RELEASE_DIR)
	rm -f $(RELEASE_DIR)/.gitignore
	cd $(RELEASE_DIR) && sha256sum * > SHA256SUMS.txt

build-go: ## Build the go CLI binary (dist/pim_calc-go)
	$(MAKE) -C go build

build-mojo: ## Build the pure Mojo CLI binary (dist/pim_calc-mojo-pure)
	$(MAKE) -C mojo build

build-python: ## Build the python package (wheel + sdist into dist/)
	uv build --project python --out-dir dist

install: ## Editable-install the python package (uv)
	$(MAKE) -C python install

######### RUN #########

# Target-specific CALC_ARGS defaults: a bare call must forward real args,
# forwarding an empty root value would override the sub-make defaults.
run-python-cli: CALC_ARGS ?= 2152,1932 -r 1752,1900
run-python-cli: ## Run python CLI: CALC_ARGS="2152,1932 -r 1752,1900"
	$(MAKE) -C python run-cli CALC_ARGS="$(CALC_ARGS)"

run-python-gui: ## Run the Qt GUI
	$(MAKE) -C python run-gui

# Flags must come before the positional TX list: the go flag package stops
# parsing at the first non-flag argument. rx_band must be explicit too, the
# go flavour does not auto-expand band lists and panics on a length mismatch.
run-go-cli: CALC_ARGS ?= -rx_list 1752,1900 -rx_band 5,5 -tx_band 5,5 2152,1932
run-go-cli: ## Build & run the go CLI
	$(MAKE) -C go run-cli CALC_ARGS="$(CALC_ARGS)"

run-mojo-cli: CALC_ARGS ?= 2152,1932 -r 1752,1900
run-mojo-cli: ## Build & run the pure Mojo CLI binary: CALC_ARGS="2152,1932 -r 1752,1900"
	$(MAKE) -C mojo run-mojo-cli CALC_ARGS="$(CALC_ARGS)"

run-mojo-py-cli: CALC_ARGS ?= 2152,1932 -r 1752,1900
run-mojo-py-cli: ## Run the mojo wrapper CLI (python interop): CALC_ARGS="2152,1932 -r 1752,1900"
	$(MAKE) -C mojo run-mojo-py-cli CALC_ARGS="$(CALC_ARGS)"

run-web: ## Launch streamlit web UI
	uv run --group dev --group web streamlit run web/app.py

test-web: setup-web ## Web UI unit + playwright e2e tests
	uv run --group dev --group web pytest tests/test_pim_web.py tests/test_pim_web_e2e.py

setup-web: ## One-time web deps: env sync + chromium into ~/.cache (no sudo)
	uv sync --group dev --group web
	uv run --group dev --group web playwright install chromium

######### CLEAN #########

clean: ## Remove build and cache artifacts
	$(MAKE) -C python clean
	$(MAKE) -C go clean
	$(MAKE) -C mojo clean
	rm -rf dist .pytest_cache .ruff_cache .mypy_cache .coverage
	rm -rf tests/__pycache__ web/__pycache__ __pycache__
