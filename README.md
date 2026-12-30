---
microservice: squad-agent-brain
type: automation
status: active
tags:
- '#service/squad-agent-brain'
- '#type/automation'
- '#state/active'
- '#zone/3-fleet'
---
# 🕹️ Bastien-Antigravity: Squad Agent

This directory (`squad-agent-brain` / `08-Squad-Agent`) contains the core operational scripts and AI squad orchestration daemon for the Bastien-Antigravity AI Squad and Knowledge Management System (KMS). It acts as the "Engine Room" for the entire ecosystem.

---

## 🚀 Quick Start

### 1. Local Environment Setup
`08-Squad-Agent` owns its own isolated virtual environment at `08-Squad-Agent/.venv` (never shared with the vault root or system Python).
```bash
cd 08-Squad-Agent
make setup

# Run lint, compliance, and unit tests strictly inside .venv
make verify

# Optional: export your GitHub token for OpenMFE Web UI and GitHub status integration
export GITHUB_TOKEN="ghp_your_personal_access_token"
```

### 2. Launch the AI Squad
The primary entry point is the unified CLI router `main.py`, executed strictly via the local `.venv` interpreter:
```bash
# Via standard Makefile interface
make -C 08-Squad-Agent run ARGS="squad-agent"

# Or directly via the local .venv interpreter
08-Squad-Agent/.venv/bin/python 08-Squad-Agent/main.py squad-agent
```

---

## 🛠️ Core Toolset (42 Commands)

All tools are unified under the `main.py` router (`08-Squad-Agent/.venv/bin/python 08-Squad-Agent/main.py <command>`):

| Command | Purpose |
| :--- | :--- |
| `squad-agent` | **Main Orchestrator**. Handles pre-session audits, role sync, event bus, and launches daemons. |
| `preflight-check` | **Preflight Gate**. Verifies essential files, submodules, local `.venv`s, inventory, modes, dynamic semver, and port drift. |
| `audit-ports` | **Port Invariant Auditor**. Checks 4 architectural layers for zero port drift. |
| `audit-secret-leakage` | **Secret & Key Leak Auditor**. Blocks tracked secret files, plaintext private keys, and credential leaks in source or staged diffs. |
| `validate-compliance` | **Mechanical Code Compliance**. Verifies headers, dividers, ports, mock pollution, `TOOLBOX_BYPASS_*`, and portable `pathlib` usage. |
| `fleet-audit` | **Unified Compliance Gate**. Single-command orchestrator running `validate-compliance`, `audit-dead-code`, `debloat-audit`, `audit-architecture`, and `audit-toolbox` (wired to `./fleet.sh audit`). |
| `audit-dead-code` | **Polyglot Dead-Code Auditor**. Combines Go `staticcheck U1000`, Rust `cargo check --all-targets`, and Python `ruff F401/F811/F841` with facade re-export protection. |
| `audit-architecture` | **Big-Picture Architecture Auditor**. Enforces SoC Ring DAG, Tier 0–4 manifest DAG, Code <-> YAML capability & compose secret-mount parity, and AST 0-removed-tests non-regression (`TEST_REMOVAL_REGRESSION`). |
| `audit-toolbox` | **Toolbox Enforcement & Promotion Radar**. Enforces `TOOLBOX_BYPASS_*`, verifies polyglot Go/Python/Rust/C++ SDK parity, and detects Rule-of-Three candidates to promote into `microservice-toolbox`. |
| `format-compliance` | **Auto-Compliance Refactorer**. AST-based transformer repairing headers, dividers, and imports (`--fix`). |
| `debloat-audit` | **Debloat & Lean Code Sentinel**. Performs mechanical AST inspections (useless mutexes, TOCTOU checks, single-impl interfaces) and flags non-mechanical over-engineering. |
| `eval-agent` | **Single-Agent Evaluator**. Runs any squad or specialist persona independently in `readonly` mode or an isolated `/tmp` detached `worktree` sandbox with compliance, test, and host-fingerprint grading. |
| `check-coherence` | **Integrity Auditor**. Ensures runtime agent skills are 100% coherent with vault role prompts across all compiled personas. |
| `ensure-frontmatter` | **Doc Taxonomist**. Enforces YAML frontmatter schema and tag taxonomy on markdown notes. |
| `hardening-yaml` | **YAML Hardener**. Enforces folder zone taxonomy rules on YAML configurations. |
| `build-inventory` | **Inventory Builder**. Scans workspace repositories and regenerates `05-Fleet-Operation/00-Repo-Control/inventory.json`. |
| `fleet-commander` | **Fleet Manager**. Performs topological Git push/sync, status inspection, and lockfile pinning across the fleet. |
| `fleet-refresh` | **Fleet Synchronizer**. Synchronizes local branches, submodules, and repository workspace state. |
| `fleet-init-update` | **Init Propagator**. Distributes standardized `AI-Init.md` instructions across fleet repositories. |
| `fleet-version` | **Semver Auditor**. Verifies dynamic semantic versioning across fleet repositories against `VERSION.txt`. |
| `bump-version` | **Semver Bumper**. Increments semver (`patch`, `minor`, `major`) across fleet repositories. |
| `checkpoint` | **Fleet Checkpoint**. Captures reproducible workspace branch/SHA snapshots before major refactors. |
| `switch-mode` | **Protocol Switcher**. Atomically toggles between Spec-First, Labs, and Fleet modes. |
| `scaffold-microservice` | **Microservice Generator**. Generates compliant Go, Rust, Python, or C++ microservices with Exchange Contracts & standard Makefiles. |
| `scaffold-new-brain` | **Vault Generator**. Creates new domain repositories or sandbox vault structures following standard DNA. |
| `destroy-sandbox` | **Sandbox Teardown**. Safely destroys isolated sandbox brains and cleans up temporary registrations. |
| `init-new-brain` | **Vault Reset**. Resets project variables, purges inbox tasks, and initializes session state. |
| `unlock-vault` | **KMS Unlocker**. Removes KMS lock protections on sensitive vault files for updates. |
| `install-git-hooks` | **Git Hooks Installer**. Installs fleet-wide `pre-commit`, `pre-push`, and vault post hooks enforcing the local `.venv` contract. |
| `mission-help` | **Help System**. Displays detailed subcommand usage and structural layout guides. |
| `agent-dispatcher` | **Task Dispatcher**. Routes tasks to specific AI agent personas based on frontmatter or semantic keywords. |
| `controller` | **Command Router**. Manages backend execution, subprocess spawning, and memory coordination. |
| `discord-client` | **Discord Client**. Connects Discord chat channels to the unified squad command controller. |
| `map-feats` | **BDD Feature Mapper**. Crawls specifications to map microservices to behavioral feature files. |
| `fix-feats` | **BDD Feature Normalizer**. Standardizes BDD spec files with missing domain tags and hub links. |
| `close-mission` | **Mission Sign-off**. Validates git branches, dirty repositories, and session sign-off seal. |
| `convert-agents` | **Persona Compiler**. Compiles role prompts from KMS/Nexus into runtime Antigravity skills. |
| `brain-health-audit` | **Vault Health Audit**. Scans notes for missing links, broken tags, and orphaned files. |
| `knowledge-compressor` | **Memory Distiller**. Distills recent session logs into structured decision patterns. |
| `persona-extractor` | **RAG Telemetry Helper**. Scans codebase metrics (Go, Rust, Python) for AI context. |
| `joint-audit-purger` | **Dark Matter Purger**. Identifies orphan notes without links and generates deletion checklists. |
| `maintenance-skill` | **System Maintenance**. Runs routine index checks, compacts databases, and audits system metadata. |

---

## 📁 Directory Structure

- **`src/core/`**: Orchestration entry points (`start_squad.py`, `controller.py`, `switch_mode.py`).
- **`src/auditing/`**: Verification and compliance tools (`audit_ports.py`, `validate_compliance.py`, `preflight_check.py`, `check_coherence.py`, `ensure_frontmatter.py`, `fleet_audit.py`).
- **`src/fleet/`**: Multi-repository management (`fleet_commander.py`, `build_inventory.py`, `fix_feats.py`, `map_feats.py`, `close_mission.py`, `ci_preflight.py`).
- **`src/lifecycle/`**: Scaffolding, initialization, and hooks (`scaffold_microservice.py`, `scaffold_new_brain.py`, `unlock_vault.py`, `install_git_hooks.py`).
- **`src/maintenance/`**: Vault cleanup and pattern distillation (`joint_audit_purger.py`, `knowledge_compressor.py`).
- **`src/lib/`**: AST transformer, PostgreSQL connection pool, memory stores, and `Sovereignty` engine.
- **`src/interfaces/`**: Event bus (`DualSquadEventBus`, `LocalEventBus`) and abstract contracts.
- **`src/web/`, `src/rest/`, `src/grpc_control/`, `src/telegram/`**: Control interfaces and OpenMFE host.

---

## 🛡️ Governance & Standards
- **Authoritative Python Coding Standards**: [[07-Core-KMS/Role-Prompts/03-Developer/Squad/Python-Integration-Specialist]]
- **Preflight & Verification**: Run `make verify` (or `preflight-check`) inside `08-Squad-Agent/.venv`.
- **Contributing**: See [[CONTRIBUTING]] for command registration and client integration workflow.
