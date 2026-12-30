---
microservice: squad-agent-brain
type: overview
status: active
tags:
- '#service/squad-agent-brain'
- '#type/overview'
- '#state/active'
- '#zone/3-fleet'
---
# AGENTS.md: 08-Squad-Agent (`squad-agent-brain`)

## Service Mission & Architecture Role
`08-Squad-Agent` is the operational engine room, autonomous AI squad coordinator, and fleet governance automation hub for the Bastien-Antigravity ecosystem. It exposes a unified CLI router (`main.py`) providing **42 commands** for ecosystem compliance audits, fleet-wide git and architecture management, polyglot microservice scaffolding, AI persona compilation, and real-time Squad / AutoRepair daemon orchestration.

- **Exposed Capability**: `squad_agent`
  - **REST & OpenMFE Web**: Dynamically resolved via `config.get_listen_addr("squad_agent")` (`capabilities.squad_agent.port`)
  - **gRPC Squad Control**: Dynamically resolved via `config.get_grpc_listen_addr("squad_agent")` (`capabilities.squad_agent.grpc_port`)
  - **OpenMFE Dynamic Registration**: Auto-registers with `web-interface` via `microservice_toolbox.spec` with infinite background retry and exponential backoff
- **Execution Environment & Standard Commands**: Owns its local `.venv` (`08-Squad-Agent/.venv`, unified with `/app/.venv` in Docker and CI). Never invoke bare `pip`, `pytest`, or global `python3`.
  ```bash
  # Provision local .venv, stage FFI shared libraries, and install requirements
  make setup

  # Run ruff F811/F821, strict-imports compliance audit, and full Zone-1 pytest suite
  make verify

  # Run unit tests via local .venv only
  make test

  # Launch the Squad Control daemon via local .venv
  make run

  # Invoke any of the 42 CLI commands via local .venv
  .venv/bin/python main.py <command> [args...]
  ```
- **RAG Engine Integration**: Paired with [`09-RAG-Engine`](../09-RAG-Engine) (FastMCP `obsidian_rag`) for semantic context retrieval, symbol graph discovery, and `11-Code-Doc` drift checks.
- **Shared Libraries**: `microservice-toolbox`, `universal-logger`, `distributed-config`, `safe-socket`
- **Database Dependency**: PostgreSQL with dynamic schema `08-Squad-Agent` in `obsidiandb` (live) and dedicated **`testdb`** (`capabilities.timescale_db.test_db_name: ${TEST_DBNAME:testdb}`) strictly for all database tests, sandbox brains, and test/mock schemas.
- **Configuration Link**: `standalone.yaml -> ../../docker-deployment/modes/local/config/native.yaml`
- **Operational Requirement (`GITHUB_TOKEN`)**: The REST API and OpenMFE dashboard require `GITHUB_TOKEN` in the environment. If unset, `/api/v1/status` returns `healthy: false, status: disabled` and management endpoints return HTTP 403.

---

## Unified Command Directory (42 Commands)

All operational scripts are invoked through `.venv/bin/python main.py <command> [args...]`:

### 1. Squad Lifecycle & Scaffolding (9)
- `squad-agent`: Main daemon orchestrator (REST/gRPC/NATS/AutoRepair/collaborative squad agents).
- `scaffold-microservice`: Automated polyglot microservice generator (Go, Python, Rust, C++) with Exchange Contracts, OpenMFE, Makefile, Dockerfile, and Zone-1 tests.
- `scaffold-new-brain`: Generates a new standardized Obsidian domain workspace or satellite brain vault.
- `destroy-sandbox`: Tears down an isolated sandbox brain or domain workspace and purges its RAG/DB state.
- `init-new-brain`: Resets and initializes a fresh Obsidian workspace vault with structural templates.
- `switch-mode`: Protocol switcher toggling between Mode 1 (Spec-First), Mode 2 (Free-Labs), Mode 3 (Fleet-Commander), and Mode 4 (Direct-Action).
- `unlock-vault`: Removes KMS lock protections on sensitive vault files to permit maintenance.
- `install-git-hooks`: Installs local-`.venv`-enforcing pre-commit and pre-push hooks across the fleet.
- `mission-help`: Displays squad cheat sheet and mission delegation help.

### 2. Auditing & Compliance Verification (15)
- `preflight-check`: 12-gate pre-session audit (essential files, submodules, local Python `.venv`s, modes, inventory portability, spec-code parity, ports, semver, tooling, GHCR governance, adversarial tests).
- `fleet-audit`: Unified 6-gate mechanical audit (`validate-compliance`, `audit-dead-code`, `debloat-audit`, `audit-architecture`, `audit-toolbox`, `audit-secret-leakage`, plus optional `--with-tests`).
- `audit-architecture`: SoC ring DAG, Tier 0–4 boundaries, dynamic Docker slice capability & secret-mount parity, and 0-removed-tests non-regression.
- `audit-dead-code`: Polyglot dead-code gate (Go `staticcheck U1000`, Rust `cargo check`, Python `ruff F401/F811/F841`).
- `audit-ports`: 4-layer port drift verification across `native.yaml`, `docker-compose.yaml`, YAML slices, and `service-registry.json`.
- `audit-secret-leakage`: Staged diff, source tree, and config plaintext secret/key leakage scanner.
- `audit-toolbox`: `microservice-toolbox` bypass enforcement, mandatory microservice startup contract checks, polyglot SDK parity, and Rule-of-Three promotion radar.
- `validate-compliance`: Mechanical polyglot AST/source compliance auditor (`--strict-imports`, `--strict-lean`, `PYTHON_MANUAL_PATH_SEPARATOR_NORMALIZATION`, `LEGACY_PATH_CLIMBING`, manifest hygiene).
- `debloat-audit`: Differential AST over-defensive and concurrency-bloat auditor against `debloat_baseline.json`.
- `format-compliance`: AST compliance refactorer for headers, dividers, and imports (`--fix`).
- `brain-health-audit`: Scans `obsidian-brain` for orphan notes, missing tags, and invalid frontmatter.
- `eval-agent`: Single-agent read-only or ephemeral `/tmp` `git worktree` sandbox evaluation harness.
- `check-coherence`: Audits all 23 compiled `.agents/skills/*/SKILL.md` files against `07-Core-KMS/Role-Prompts/`.
- `ensure-frontmatter`: Validates and repairs YAML frontmatter across markdown documentation.
- `hardening-yaml`: Audits and hardens ecosystem YAML files against schema and zone taxonomy drift.

### 3. Fleet & Feature Management (11)
- `build-inventory`: Scans workspace repositories and regenerates `05-Fleet-Operation/00-Repo-Control/inventory.json`.
- `fleet-commander`: Topological multi-repo Git orchestrator, lockfile sync (`sync-deps`), and pre-push CI preflight gate.
- `fleet-refresh`: Safely synchronizes or clones clean repositories without touching dirty working trees.
- `fleet-init-update`: Propagates standardized `AI-Init.md` instructions across fleet repositories.
- `fleet-version`: Audits dynamic semantic versioning across fleet repositories against `VERSION.txt`.
- `bump-version`: Increments semantic versioning (`patch`, `minor`, `major`) and updates `VERSION.txt`.
- `checkpoint`: Deterministic Git restore-point manager (`create`, `status`, `rollback`, `release`).
- `map-feats`: Maps BDD feature specifications (`02-Business-BDD`) to implementation repositories.
- `fix-feats`: Aligns feature documentation metadata and hub links with codebase state.
- `close-mission`: Terminal session wrap-up and `AI-Session-State.md` persistence.
- `convert-agents`: Compiles the 23 squad & specialist role prompts from `07-Core-KMS/Role-Prompts/` into `.agents/skills/<role>/SKILL.md`.

### 4. Knowledge, Dispatching & Interfaces (7)
- `agent-dispatcher`: Routes work to AI agent personas based on frontmatter or semantic keywords.
- `controller`: Unified command and conversation controller CLI runner.
- `discord-client`: Real-time Discord bridge to NATS squad chat events.
- `knowledge-compressor`: Distills session transcripts into persistent knowledge notes.
- `persona-extractor`: Extracts polyglot AST statistics into `07-Core-KMS/quick-overview/ast-patterns/`.
- `joint-audit-purger`: Identifies obsolete notes, orphan branches, and dead-code candidates.
- `maintenance-skill`: Runs routine squad metadata maintenance and index checks.

---

## Autonomous Microservice Development Workflow

```mermaid
flowchart LR
    BDD["1. BDD Spec<br/>02-Business-BDD"] --> RAG["2. RAG Discovery<br/>09-RAG-Engine MCP"]
    RAG --> SCAF["3. Scaffold<br/>scaffold-microservice"]
    SCAF --> CODE["4. Code with SDKs<br/>microservice-toolbox"]
    CODE --> REG["5. Register Fleet<br/>The 8 Touchpoints"]
    REG --> VERIF["6. Verify & Audit<br/>make verify & fleet-audit"]
```

1. **BDD Specification (`02-Business-BDD`)**: Author or verify `02-Business-BDD/02-Behavior-Specs/<service>/FEAT-*.md`.
2. **Architecture & RAG Discovery (`03-Tech-Stack` & `09-RAG-Engine`)**: Query `obsidian_rag` MCP tools for existing interfaces, protocols, and ADRs.
3. **Automated Scaffolding**: Run `.venv/bin/python main.py scaffold-microservice --name <service-name> --lang <go|python|rust|cpp>`.
4. **Implementation via Ecosystem SDKs**: Boot via `BootstrapService` (Go) / `init_microservice` (Python) / `load_config` (Rust/C++), resolve ports via `AppConfig`, manage shutdown via `LifecycleManager`, and publish specs/contracts via `publish_with_lifecycle`.
5. **Fleet Registration (The 8 Touchpoints)**: Register in `service-registry.json`, `inventory.json`, `native.yaml`, `docker-compose.yaml`, `modes/docker/config/services/<name>.yaml`, `docker-deployment/scripts/common.py`, `watchdog-agent/src/config/heal.go`, and OpenMFE/Tele-Remote.
6. **Verification & Preflight Audit**: Run `make verify`, `.venv/bin/python main.py preflight-check`, and `../../fleet.sh audit --fleet`.

---

## AI Development Guidelines
1. **Authoritative Python Standard SSoT**: Follow `../07-Core-KMS/Role-Prompts/03-Developer/Squad/Python-Integration-Specialist.md` (compiled to `.agents/skills/pythonspecialist/SKILL.md`):
   - **Startup & `.venv`**: `src/bootstrap/__init__.py` enforces local `08-Squad-Agent/.venv` and initializes `(config, logger)` via `microservice_toolbox.init_microservice`. Never add `.parents` `sys.path` climbing loops or legacy `lib.bootstrap` wrappers.
   - **Granular CamelCase Imports (`--strict-imports`)**: Every non-test file in `src/` MUST pass `validate_compliance.py --strict-imports src/` (single-line granular camelCase aliases for external/stdlib imports; unaliased internal imports).
   - **Portable `pathlib` Paths**: Use `pathlib.Path` / `.as_posix()` and `PureWindowsPath` (never `.replace("\\", "/")` or `os.sep` normalization).
   - **Formatting**: Triple-Block header (`ESSENTIAL PROCESS`, `DATA FLOW`, `KEY PARAMETERS`) + **95-dash** dividers (`# ---...`).
2. **Dynamic Discovery & Fail-Fast**: Never hardcode ports, IP addresses, or static fleet repo lists; resolve capabilities from `AppConfig` and fleet topology dynamically from `inventory.json` / `service-registry.json` / Docker YAML slices.
3. **Satellite Brain Sovereignty & Multi-Tenant NATS**: Pass `--dest` and `--brain` for satellite brains; partition NATS chat topics by `bastien-antigravity.{brain_id}.squad.chat` with compound tags `@{target_brain}:{role}` for cross-brain routing.
4. **Authoritative Exchange Contracts & AutoRepair**: Keep `src/rest/contracts.py` synchronized with live FastAPI routes, `squad_control.proto`, NATS topics, and PostgreSQL DDLs; keep `src/agents/autorepair.py` gated by `/tmp` `git worktree` verification and the 3-strike circuit breaker.



