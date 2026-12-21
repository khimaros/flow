# activate toolchains pinned in .mise.toml even when make runs from a shell
# where mise shims are not on PATH. falls back cleanly when mise is absent.
MISE_PATH := $(shell mise exec -- printenv PATH 2>/dev/null)
ifneq ($(MISE_PATH),)
export PATH := $(MISE_PATH)
endif

# pyo3's build script runs with cwd inside the cargo registry, where the mise
# shims resolve python from the global config rather than this project's pin.
# hand it the pinned interpreter directly so it cannot pick up a python newer
# than pyo3 supports. left empty when mise is absent, so cargo falls back to
# its own interpreter discovery.
PYO3_PYTHON := $(shell mise which python 2>/dev/null)
ifneq ($(PYO3_PYTHON),)
export PYO3_PYTHON
endif

# the venv holding the python user nodes' packages. mise activates it already;
# exported here as well so a make-driven run or test finds it from a shell where
# mise is not active. a path that does not exist is ignored at runtime.
VENV := $(if $(VIRTUAL_ENV),$(VIRTUAL_ENV),$(CURDIR)/.venv)
export VIRTUAL_ENV := $(VENV)

# what `make clean-build` takes: cargo's output, the built ui, release bundles,
# playwright's results and python's caches, which `make build`, `make release`,
# and `make test` make again. NOT workflows/.state (saved runs), or
# .flow_cache.json and generated_assets (paid-for model output). no target
# takes those.
CLEAN_BUILD := target ui/dist ui/test-results ui/playwright-report dist
# `make clean-intermediates`: target less the files at the top of each
# release/ dir. the next build compiles every crate again
CLEAN_INTERMEDIATES := target
# `make clean-deps`: what `make deps` fetches again. playwright's browsers sit
# in ~/.cache, shared with other repos, so they stay.
CLEAN_DEPS := ui/node_modules .venv

REMAP_RUSTFLAGS := --remap-path-prefix=$(CURDIR)=/src$(if $(HOME), --remap-path-prefix=$(HOME)=/build,)

build: build-ui build-release
.PHONY: build

precommit: update-gitignore lint build test
.PHONY: precommit

test: test-api-e2e test-ui-e2e test-cli-e2e test-e2e test-release test-brand
.PHONY: test

test-brand:
	python3 tests/test_brand_media.py
.PHONY: test-brand

test-release:
	python3 tests/test_release_version.py
	python3 tests/test_release_workflow.py
.PHONY: test-release

test-e2e: build-api deps-python
	./tests/run_workflow_e2e.sh
.PHONY: test-e2e

test-api-e2e: build-api
	./tests/run_e2e.sh
.PHONY: test-api-e2e

test-cli-e2e: build-api
	./tests/run_cli_tests.sh
.PHONY: test-cli-e2e

test-ui-e2e: build-ui build-api
	./tests/run_ui_e2e.sh
.PHONY: test-ui-e2e

build-release: build-ui
	RUSTFLAGS="$(if $(RUSTFLAGS),$(RUSTFLAGS) ,)$(REMAP_RUSTFLAGS)" cargo build --release --locked --workspace
.PHONY: build-release

build-api: build-ui
	cargo build --locked --workspace
.PHONY: build-api

build-debug: build-api
.PHONY: build-debug

ui/node_modules: ui/package-lock.json
	cd ui && npm ci && touch node_modules

build-ui: ui/node_modules
	cd ui && npm run build
.PHONY: build-ui

deps: deps-python ui/node_modules
	cd ui && npx playwright install chromium
	cargo fetch --locked
.PHONY: deps

# the packages the shipped python user nodes import. mise creates and activates
# .venv (see .mise.toml); without mise, uv creates it here. skipped when uv is
# absent -- the nodes that need no package still work, and the ones that do say
# what is missing when they run.
deps-python:
	@if ! command -v uv >/dev/null 2>&1; then \
		echo "SKIP: uv not found, python node packages not installed"; \
		echo "      see requirements-nodes.txt"; \
	else \
		uv venv --allow-existing "$(VENV)" $(if $(PYO3_PYTHON),--python "$(PYO3_PYTHON)",); \
		uv pip install --python "$(VENV)/bin/python" -r requirements-nodes.txt; \
	fi
.PHONY: deps-python

start: build-ui
	cargo run --bin flow-server
.PHONY: start

lint: ui/node_modules build-ui
	cd ui && npm run lint
	cargo clippy --locked
.PHONY: lint

update-gitignore:
	./scripts/update-gitignore-assets.sh
.PHONY: update-gitignore

release: ui/node_modules
	./scripts/bundle-release.sh $(BUNDLE_ARGS)
	cd dist && LC_ALL=C sha256sum -- *.tgz > SHA256SUMS
.PHONY: release

bundle: release
.PHONY: bundle

bump:
	python3 scripts/bump.py $(if $(LEVEL),--level "$(LEVEL)",) $(if $(VERSION),--version "$(VERSION)",)
.PHONY: bump

media: build ui/node_modules
	./scripts/capture-media.sh
.PHONY: media

format: ui/node_modules
	cd ui && npm run format
	cargo fmt
	black user_nodes/
.PHONY: format

clean-build:
	rm -rf $(CLEAN_BUILD)
	find . -name __pycache__ -not -path './.venv/*' -not -path './ui/node_modules/*' -prune -exec rm -rf {} +
.PHONY: clean-build

clean-intermediates:
	for t in $(CLEAN_INTERMEDIATES); do [ ! -d $$t ] || { \
		find $$t -regextype posix-extended ! -type d ! -name CACHEDIR.TAG \
			\( -name '*.d' -o ! -regex "$$t/([^/]+/)?release/[^/]+" \) -delete && \
		find $$t -mindepth 1 -type d -empty -delete; } || exit 1; done
	find . -name __pycache__ -not -path './.venv/*' -not -path './ui/node_modules/*' -prune -exec rm -rf {} +
.PHONY: clean-intermediates

clean-deps:
	rm -rf $(CLEAN_DEPS)
.PHONY: clean-deps

clean: clean-build clean-deps
.PHONY: clean
