VERSION := $(strip $(shell cat VERSION.txt))
$(if $(VERSION),,$(error VERSION.txt is missing or empty))

VENV_DIR := .venv
REQ_FILE ?= requirements.txt
ifeq ($(OS),Windows_NT)
	VENV_PYTHON := $(VENV_DIR)/Scripts/python.exe
	SYS_PYTHON ?= python
else
	VENV_PYTHON := $(VENV_DIR)/bin/python
	SYS_PYTHON ?= python3
endif

.PHONY: all setup build-lib check-venv test run verify clean version

all: verify

version:
	@echo $(VERSION)

check-venv:
	@if [ ! -f "$(VENV_PYTHON)" ]; then \
		echo "ERROR: Local virtual environment (.venv) not found in $(CURDIR). Run 'make setup' first." >&2; \
		exit 1; \
	fi
	@"$(VENV_PYTHON)" -c "import pathlib, sys; expected = pathlib.Path('$(VENV_DIR)').resolve(); active = pathlib.Path(sys.prefix).resolve(); assert active == expected, f'Expected venv {expected}, active {active}'" || { \
		echo "ERROR: Interpreter '$(VENV_PYTHON)' is not bound to $(CURDIR)/$(VENV_DIR). Run 'make setup' to recreate it." >&2; \
		exit 1; \
	}

setup: build-lib
	@echo "Setting up local virtual environment for 08-Squad-Agent (version $(VERSION))..."
	@if [ ! -f "$(VENV_PYTHON)" ]; then \
		$(SYS_PYTHON) -m venv "$(VENV_DIR)"; \
	fi
	"$(VENV_PYTHON)" -m pip install --upgrade pip setuptools wheel
	"$(VENV_PYTHON)" -m pip install -r "$(REQ_FILE)"

build-lib:
	@echo "Ensuring shared ecosystem CGO libraries in $(HOME)/.bastien/lib..."
	@mkdir -p "$(HOME)/.bastien/lib"
	@OS=$$(uname -s); \
	case "$$OS" in \
		Darwin) EXT="dylib" ;; \
		MINGW*|MSYS*|CYGWIN*|Windows_NT) EXT="dll" ;; \
		*) EXT="so" ;; \
	esac; \
	if [ -f "fleet-ffi.lock" ]; then \
		set -a; . ./fleet-ffi.lock; set +a; \
	fi; \
	ensure_lib() { \
		repo="$$1"; lib="$$2"; pkg="$$3"; sibdir="$$4"; sha="$$5"; \
		dest="$(HOME)/.bastien/lib/$${lib}.$${EXT}"; \
		if [ -f "$$dest" ]; then \
			echo "  [OK] $$dest already present"; \
			return 0; \
		fi; \
		for prefix in ".." "../.."; do \
			if [ -d "$${prefix}/$$repo" ]; then \
				if [ ! -f "$${prefix}/$$sibdir/$${lib}.$${EXT}" ] && [ -f "$${prefix}/$$repo/Makefile" ]; then \
					$(MAKE) -C "$${prefix}/$$repo" build-lib; \
				fi; \
				if [ -f "$${prefix}/$$sibdir/$${lib}.$${EXT}" ]; then \
					cp -f "$${prefix}/$$sibdir/$${lib}.$${EXT}" "$$dest"; \
					[ -f "$${prefix}/$$sibdir/$${lib}.h" ] && cp -f "$${prefix}/$$sibdir/$${lib}.h" "$(HOME)/.bastien/lib/$${lib}.h" || true; \
					echo "  [OK] Staged $$dest from sibling $${prefix}/$$repo"; \
					return 0; \
				fi; \
			fi; \
		done; \
		if [ -z "$$sha" ]; then \
			echo "ERROR: missing pinned SHA for $$repo in fleet-ffi.lock" >&2; \
			exit 1; \
		fi; \
		tmp_dir=$$(mktemp -d); \
		trap 'rm -rf "$$tmp_dir"' EXIT; \
		echo "  [CI] Building $$lib from Bastien-Antigravity/$$repo@$$sha..."; \
		git init "$$tmp_dir/$$repo"; \
		git -C "$$tmp_dir/$$repo" fetch --depth 1 "https://github.com/Bastien-Antigravity/$${repo}.git" "$$sha"; \
		git -C "$$tmp_dir/$$repo" checkout FETCH_HEAD; \
		(cd "$$tmp_dir/$$repo" && GOWORK=off CGO_ENABLED=1 CGO_CFLAGS="-D_GNU_SOURCE -std=gnu11" go build -buildmode=c-shared -o "$$dest" "$$pkg"); \
		if [ "$$OS" = "Darwin" ]; then \
			install_name_tool -id "@rpath/$${lib}.dylib" "$$dest" 2>/dev/null || true; \
		fi; \
		rm -rf "$$tmp_dir"; \
		trap - EXIT; \
	}; \
	ensure_lib "universal-logger" "libunilog" "./src/cgo_bridge" "universal-logger/libunilog" "$$UNIVERSAL_LOGGER_SHA"; \
	ensure_lib "distributed-config" "libdistconf" "./cmd/libdistconf" "distributed-config/distconf/libdistconf" "$$DISTRIBUTED_CONFIG_SHA"

test: check-venv
	@echo "Running tests for 08-Squad-Agent (version $(VERSION))..."
	"$(VENV_PYTHON)" -m pytest tests/

run: check-venv
	"$(VENV_PYTHON)" main.py $(ARGS)

verify: check-venv
	@echo "Verifying 08-Squad-Agent (lint, compliance, unit tests)..."
	@if "$(VENV_PYTHON)" -c "import ruff" 2>/dev/null; then \
		"$(VENV_PYTHON)" -m ruff check --select F811,F821 .; \
	else \
		RUFF_BIN=$$("$(VENV_PYTHON)" -c "import pathlib, shutil, sys; b = pathlib.Path(sys.base_prefix) / ('Scripts/ruff.exe' if sys.platform == 'win32' else 'bin/ruff'); print(b if b.is_file() else (shutil.which('ruff') or ''))"); \
		if [ -z "$$RUFF_BIN" ]; then \
			echo "ERROR: ruff is not installed in $(VENV_DIR). Run 'make setup' first." >&2; \
			exit 1; \
		fi; \
		"$$RUFF_BIN" check --select F811,F821 .; \
	fi
	"$(VENV_PYTHON)" src/auditing/validate_compliance.py --strict-imports src/
	$(MAKE) test

clean:
	@echo "Cleaning cache and bytecode..."
	@rm -rf __pycache__ src/**/__pycache__ tests/__pycache__ .pytest_cache .ruff_cache
