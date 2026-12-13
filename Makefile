VERSION := $(strip $(shell cat VERSION.txt))
$(if $(VERSION),,$(error VERSION.txt is missing or empty))

PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: all build-lib test run clean version

all: test

version:
	@echo $(VERSION)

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

test:
	@echo "Running tests for 08-Squad-Agent (version $(VERSION))..."
	$(PYTHON) -m pytest tests/

run:
	$(PYTHON) main.py

clean:
	@echo "Cleaning cache and bytecode..."
	@rm -rf __pycache__ src/**/__pycache__ tests/__pycache__ .pytest_cache
