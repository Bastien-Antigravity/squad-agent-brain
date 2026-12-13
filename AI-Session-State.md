---
microservice: squad-agent
type: session-state
status: active
last-updated: 2026-09-16
Mission-ID: SQUAD-AGENT-AUDIT-2026-09-16
tags:
- '#tech/python'
- '#zone/3-fleet'
- '#service/squad-agent'
- '#type/session-state'
- '#state/active'
---

# 🛠️ Squad Agent - AI Session & State

## 🎯 Active Status
- **Current Mission**: Automated microservice scaffolding hardening, single source of truth inventory enforcement, and 21-agent squad coherence.
- **Scaffolding Generator**: `src/lifecycle/scaffold_microservice.py` provides explicit `[STARTER TEMPLATE / DUMMY ...]` banners in Python and Go, enforcing one-class rule, keyword-only constructors, typing.Protocol, StatusPayload dataclass, and pytest starter suites.
- **Coherence Verification**: `main.py check-coherence` verifies 100% coherence across all 21 agent skills and obsidian vault role prompts (with `[SCAN]` trailer deduplication in `convert_agents.py` and harmonized Go interface rules across `Go-Systems-Specialist.md` and `Prompt-Debloat-Sentinel.md`).
- **Preflight Verification**: `main.py preflight-check` ensures green state across essential files, submodules, modes, and inventories.
- **Single-Agent Read-Only & Worktree Sandbox Evaluation Harness (`2026-11-24`)**: Added `list_workspace_files`, surgical `edit_workspace_file`, role-scoped read-only permissions, `enable_worktree_sandbox_mode` (`shell=False` test allowlist, protected file & symlink blocklist, Complexity Gate cap), `fold_bodies=False` default + folded-body write guard in `src/agents/base_agent.py`, offline CLI `"minimal"` logger fast-path in `src/bootstrap/__init__.py`, positional `[path]` support in `src/auditing/debloat_audit.py`, and `main.py eval-agent --mode readonly|worktree` (`src/auditing/eval_agent.py` + `tests/test_eval_agent_readonly.py` + `tests/test_eval_agent_worktree.py`).
- **Wave 3: SoC Architecture Restructuring (`2026-12-06`)**: Separated abstract `SquadEventBus` (`src/interfaces/event_bus.py`) from concrete event buses (`src/messaging/{deduplicator,local_bus,dual_bus}.py`), split `src/lib/memory.py` into single-class adapters under `src/memory/{short_term,postgres_store,rag_store,dual_store}.py`, renamed `MInventoryBuilder` to `InventoryBuilder` (with compat alias), extracted `src/agents/{agent_tools,workspace_discovery,mock_responder,autorepair_models,autorepair_breaker,autorepair_worktree}.py`, modularized `validate_compliance.py` into `src/auditing/compliance/{ports_ssot,python_import_rules,manifest_rules,infra_rules}.py`, extracted `src/core/{squad_kms_rituals,squad_env_setup}.py`, `src/fleet/{dependency_sync,git_ops}.py`, `src/lifecycle/brain_templates/{port_allocator,yaml_seeder,vault_seeder}.py`, and `src/lifecycle/scaffolder/{workspace_wiring,mfe_bdd_templates}.py`. Verified with `tests/test_soc_architecture_rings.py` (+4 tests; AST parity `HEAD=166 -> WT=170`, `0` removed), `validate-compliance --strict-imports --strict-lean` `ALL CLEAR`, `check-coherence` 23/23 coherent, and `170 passed` in pytest.

- **2026-12-07 (Phase 4 Data-Plane Security)**: Wired `start_squad.py` to `microservice_toolbox.messaging.build_nats_config_from_app_config` for automatic NATS mTLS; refactored `src/lib/pg_pool.py` to strict Bastien compliance with `sslmode=verify-full`, `local.squad_agent.tls` / `local.tls` mTLS kwargs, scoped `squad_incident_manager` credentials, and non-superuser `to_regclass` DDL guard.

- **2026-12-07 (Polyglot Compliance & Anti-Regression Suite)**: Fixed `--json` stdout purity in `src/bootstrap/__init__.py`, upgraded `debloat_audit.py` (test/gen exclusions, `safe:ignore`, precision TOCTOU/Go mutex-vs-atomic, Level 3 `Advisory` over-engineering signals), added `audit_toolbox_bypass_impl` in `src/auditing/compliance/infra_rules.py`, built `audit_dead_code.py`, `audit_architecture.py`, `audit_toolbox.py`, and unified `fleet_audit.py`, wired pre-push `audit_code_and_tests` (`ComplianceAuditor` + `TEST_REMOVAL_REGRESSION`) in `fleet_commander.py`, upgraded `audit_secret_leakage.py` for scoped keys, and refreshed `data/debloat_baseline.json`.

- **2026-12-09 (Reproducible Locks, Compliance Inversion & Standalone CI)**: Created `fleet-ffi.lock`, pinned `requirements.txt` to exact 40-char SHAs, refactored `Dockerfile` to build `libunilog.so` from `fleet-ffi.lock` with `GOWORK=off`, added `Makefile` `build-lib` target, automated `sync_repo_python_and_ffi_locks` in `src/fleet/dependency_sync.py` + `fleet_commander.py`, enforced `DOCKERFILE_UNPINNED_GIT_CLONE`, `DOCKERFILE_GOWORK_OVERRIDE`, `PYTHON_UNPINNED_GIT_REF`, and expanded `UNIT_TEST_CROSS_REPO_LEAK` in `src/auditing/compliance/`, updated `src/lifecycle/scaffolder/` to emit lockfile-exact Dockerfiles/requirements, ensured `src/` is on `sys.path` in `main.py` & `tests/conftest.py`, enriched single-repo Zone-1 CI vault fixtures in `tests/conftest.py`, and added unit tests in `tests/test_advanced_compliance_engines.py`.

- **2026-12-09 (CI Hotfix — `ruff` Pin & Pure-AST Dead-Code Fallback Parity)**: Pinned `ruff==0.15.11` in `requirements.txt`, upgraded `_fallback_python_unused_imports` in `src/auditing/audit_dead_code.py` with full facade/internal re-export protection and `DEAD_CODE_PY_F811` detection when `ruff` is absent, and extended `tests/test_advanced_compliance_engines.py` to test both `ruff` and pure-AST fallback modes.

- **2026-12-13 (Quality Gates Hardening, Secret Leakage Optimization, Python Manifest Completeness & Go `1.25.8` Parity — Mission: `QUALITY-HARDENING-2026-12-13`)**: Resolved 8 `F821` undefined-name crashes across squad tools; upgraded `audit_dead_code.py` to block `E9/F63/F7/F821/F811`; converted `data/debloat_baseline.json` to portable workspace-relative keys (zero `/Users/` paths); protected `11-Code-Doc` and read-only default in `sovereignty.py` / `brain_health_audit.py`; added HTTP 403 allowlist in `rest_handler.py`; permanently removed `vulture` from `requirements.txt` and added `PYTHON_RETIRED_DEPENDENCY`, AST-based `PYTHON_MISSING_MANIFEST_DEPENDENCY`, and `GO_VERSION_SUBVERSION_DRIFT` (`1.25.8`) in `manifest_rules.py` + `fleet_commander.py` + `dependency_sync.py` (`GOTOOLCHAIN=local`, `go mod tidy -go=1.25.8`); upgraded `audit_secret_leakage.py` (`pathlibPath`, 1 MiB chunked streaming bytes regex, gitignored incremental cursor cache, 1-record-per-`(file, secret)` aggregation, fleet root detection); added `tests/test_quality_gates_hardening.py` (198/198 pytest passed; `./fleet.sh audit --fleet` 0 errors across 16 repos).
