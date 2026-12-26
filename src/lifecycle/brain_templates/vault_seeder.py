#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Directory hierarchy, markdown governance templates, docker-compose/Makefile generation,
and DNA copying helpers extracted from scaffold_new_brain.py for both external domain
workspaces and satellite brain vaults.

DATA FLOW:
1. Seeds pure domain workspace folders, root workspace manifests, and vault governance markdown notes.
2. Seeds satellite brain double-digit folders, copies Squad DNA, and generates compose/Makefile/MOC files.
3. Invokes convert-agents inside newly scaffolded satellite brains to bake IDE skills.

KEY PARAMETERS:
- target_name: Brain or domain workspace identifier.
- target_path / workspace_dest: Destination root path on disk.
- dry_run: When True, previews creation without writing files.
"""

from os import environ as osEnviron
from os.path import relpath as osPathRelpath
from pathlib import Path as pathPath
from shutil import copytree as shutilCopytree, ignore_patterns as shutilIgnorePatterns
from subprocess import run as subprocessRun
from sys import executable as sysExecutable

from lib.orchestration_lib import resolve_vault_and_workspace
from src import bootstrap
from src.lifecycle.brain_templates.port_allocator import resolve_active_fleet_host
from src.lifecycle.brain_templates.yaml_seeder import (
    _seed_workspace_cargo_config,
    _seed_workspace_go_work,
    create_file,
    create_symlink,
    generate_sandbox_standalone_yaml,
    seed_domain_repo_control,
    seed_sandbox_repo_control,
)

WORKSPACE_GITIGNORE = """# Environments
.venv/
env/
venv/
ENV/

# Python
__pycache__/
*.py[cod]
*$py.class
*.so
.pytest_cache/

# IDE & OS
.DS_Store
.idea/
.vscode/
*.swp
*.swo

# Runtime Data
fs_data/
fs_temp/
*.log
"""

# -----------------------------------------------------------------------------------------------


def seed_workspace_files(
    *,
    target_name: str,
    workspace_dest: pathPath,
    vault_dest: pathPath,
    vault_root: pathPath,
    sa_port: int,
    sa_grpc_port: int,
    fleet_mode: str,
    active_version: str,
    dry_run: bool,
) -> None:
    """Seeds external domain workspace directories, root config/docs, and pure domain vault markdown files."""
    logger = bootstrap.logger

    domain_folders = [
        "00-AI-Orchestration/Config",
        "01-Strategic-Nexus",
        "02-Business-BDD/02-Behavior-Specs",
        "03-Tech-Stack",
        "04-Rapid-Prototyping/Inbox",
        "05-Fleet-Operation/00-Repo-Control",
        "06-Microservices",
        "07-Core-KMS/Role-Prompts/20-DomainSpecialist",
        "11-Code-Doc",
    ]
    for folder in domain_folders:
        d = vault_dest / folder
        if dry_run:
            logger.info(f"   [DRY-RUN] Would create directory: {d}")
        else:
            d.mkdir(parents=True, exist_ok=True)

    create_file(workspace_dest / "VERSION.txt", f"{active_version}\n", dry_run)
    create_file(workspace_dest / ".gitignore", WORKSPACE_GITIGNORE, dry_run)
    _seed_workspace_cargo_config(workspace_dest, vault_root.parent, dry_run)
    _seed_workspace_go_work(workspace_dest, vault_root.parent, dry_run)

    standalone_yaml_text = generate_sandbox_standalone_yaml(
        vault_root,
        target_name,
        sa_port,
        sa_grpc_port,
        fleet_mode=fleet_mode,
        inventory_rel=f"{target_name}/05-Fleet-Operation/00-Repo-Control/inventory.json",
    )
    create_file(workspace_dest / "standalone.yaml", standalone_yaml_text, dry_run)

    workspace_agents_md = f"""---
microservice: {target_name}
type: rules
status: active
tags:
- '#service/{target_name}'
- '#domain/workspace'
- '#type/rules'
- '#state/active'
- '#zone/0-core'
---

# AGENTS.md: {target_name} Domain Workspace

## Zero-Mixing Domain Workspace Boundary
- This external workspace is dedicated strictly to the `{target_name}` domain and its L3/L4/L5 microservices.
- **ZERO Mixing**: Never copy `Bastien-Antigravity` core source code (`08-Squad-Agent`, `microservice-toolbox`, `universal-logger`, or base L1/L2 containers) into this workspace.
- **Sibling Layout**: Domain microservices live as direct siblings of `./{target_name}/` (e.g. `./<service-name>/`), NEVER nested inside `./{target_name}/06-Microservices/`.
- **Internal Config Link**: Every domain microservice symlinks `./standalone.yaml -> ../standalone.yaml` (zero broken cross-workspace symlinks).
- **Web-Interface & DocLink Binding**: Every microservice publishes `ServiceSpec` with concrete `DocLink: "{target_name}/06-Microservices/<service-name>.md"` and `11-Code-Doc/` anti-drift mirrors inside `./{target_name}/`.

## Non-Negotiable Bastien-Antigravity Engineering Invariants
1. **Validate on the Cold Path, Fail Fast — Keep the Hot Path Pure**:
   - Perform all configuration, credential, and required-parameter checks once at startup/boot.
   - Zero hot-path paranoia (`hasattr`, `isinstance`, silent `try/except: pass`, or redundant mutexes around immutable/atomic state).
2. **Trust Validated `AppConfig` & Zero Silent Fallback**:
   - Use `appConfig.GetListenAddr(...)`, `appConfig.GetGRPCListenAddr(...)`, `appConfig.GetRESTAddr(...)`, and `appConfig.GetVersion()` / `app_config.get_version()` directly.
   - Never invent silent fallback defaults or hardcoded host/port literals.
3. **Versioning via `VERSION.txt` (`0.0.1`) ONLY**:
   - Resolve version strictly via `AppConfig` (`GetVersion()` / `get_version()`); never read `APP_VERSION` or `SERVICE_VERSION` env overrides.
4. **Canonical 12 Log Levels (`flexible-logger` / `UniLog`)**:
   - Only `NOTSET` (0), `DEBUG` (1), `STREAM` (2), `INFO` (3), `LOGON` (4), `LOGOUT` (5), `TRADE` (6), `SCHEDULE` (7), `REPORT` (8), `WARNING` (9), `ERROR` (10), `CRITICAL` (11). Never use `WARN`, `CRIT`, `FATAL`, or `PANIC`.
5. **Always Use Standard `microservice-toolbox` Modules & Polyglot Local-First Workspace Resolution**:
   - Bootstrap with `BootstrapService` (Go) / `bootstrap_microservice` (Python) / `load_config` (Rust/C++), publish specs via `PublishWithLifecycle`, and expose `/api/v1/contracts`.
   - Service manifests MUST stay 100% CI/Docker-portable (zero local filesystem path pollution):
     - **Go (`go.work`)**: Declare canonical `github.com/Bastien-Antigravity/...` modules in `go.mod` (NEVER commit local `replace => ../...`). Local workspace development resolves sibling modules and new `*-toolbox` Go packages via workspace root `go.work`.
     - **Rust (`.cargo/config.toml`)**: Declare canonical `git = "https://github.com/Bastien-Antigravity/..."` dependencies in `Cargo.toml` (NEVER local `path = "../..."` or local `[patch]`). Workspace root `.cargo/config.toml` `paths = [...]` resolves local domain and core Rust crates automatically.
     - **Python (`bootstrap_microservice` & `_bastien_workspace.pth`)**: Declare canonical `git+https://github.com/Bastien-Antigravity/...` URLs in `requirements.txt` / `pyproject.toml` (NEVER `-e ../...` or `file://`). `bootstrap_microservice` and `.venv` `_bastien_workspace.pth` auto-discover local workspace `*-toolbox/python` and sibling SDK packages at runtime.
     - **C/C++ (`CMakeLists.txt` `FETCHCONTENT_SOURCE_DIR_*`)**: Declare `FetchContent_Declare(... GIT_REPOSITORY ...)` fallback in `CMakeLists.txt` (NEVER unconditional `add_subdirectory(../...)` or `/Users/...` paths). Before `FetchContent_MakeAvailable`, probe `$ENV{{BASTIEN_CORE_ROOT}}`, `$ENV{{BASTIEN_WORKSPACE_ROOT}}`, and parent directories to set `FETCHCONTENT_SOURCE_DIR_MICROSERVICE_TOOLBOX` and auto-discover any sibling `*-toolbox/cpp/CMakeLists.txt` (`FETCHCONTENT_SOURCE_DIR_<UPPER_NAME>`), adding local `libdistconf`/`libunilog`/`libnotif` `HINTS` automatically.
6. **Bastien Formatting & Language Standards**:
   - **Triple-Block Header** (`ESSENTIAL PROCESS`, `DATA FLOW`, `KEY PARAMETERS`) on all non-test source files + horizontal dividers (`77` dashes for Go/C++/SQL, `95` dashes for Python/Rust).
   - **Python**: Shebang + `# coding:utf-8`, granular camelCase stdlib/external aliases (`from os.path import join as osPathJoin`), single-line combined module imports, NO aliasing of local `src.*` imports, One-Class Rule, keyword-only `*` on >1 arg methods, and `self.logger.info(f"{{self.Name}} : {{msg}}")`.
   - **Go**: 4-block imports, idiomatic unprefixed nouns on both models and interfaces (`StatusPayload`, `Service`, `Logger` — no `M` or `I` prefixes), `GOPRIVATE=github.com/Bastien-Antigravity/*`.
   - **Database Test Isolation (`testdb`)**: ALL database tests and test/mock/sandbox schemas (`test_*`, `mock-*`, `clean-dest-brain`, `mock-vault`, `test_domain_brain`, etc.) MUST target the dedicated ecosystem `testdb` database (`capabilities.timescale_db.test_db_name`), NEVER `obsidiandb` or `maindb`.
   - **Anti-Drift (`11-Code-Doc`) & BDD (`02-Business-BDD`)**: Author `FEAT-*.md` specs in `{target_name}/02-Business-BDD/02-Behavior-Specs/<svc>/` before implementation and hand off to `@obsidian-brain:orchestrator` when coordinating cross-fleet changes.
"""
    create_file(workspace_dest / "AGENTS.md", workspace_agents_md, dry_run)

    workspace_ai_context_md = f"""---
microservice: {target_name}
type: context
status: active
tags:
- '#service/{target_name}'
- '#domain/context'
- '#type/context'
- '#state/active'
---

# AI-CONTEXT: {target_name} Domain Workspace

## Workspace Topology
- `./{target_name}/`: Pure domain knowledge vault
  - `00-AI-Orchestration/`: Domain DNA, session state, and initialization compass
  - `02-Business-BDD/02-Behavior-Specs/<svc>/FEAT-*.md`: Authoritative Gherkin behavior specs
  - `05-Fleet-Operation/00-Repo-Control/`: Domain `inventory.json` and `service-registry.json`
  - `06-Microservices/<svc>.md`: Markdown service hub specifications (docs only)
  - `07-Core-KMS/Role-Prompts/`: Custom domain agent personas (e.g. `20-DomainSpecialist`)
  - `11-Code-Doc/`: Anti-drift architectural documentation mirror
- `./<service-name>/`: Domain L3/L4/L5 microservice repositories (siblings of `./{target_name}/`), each symlinking `./standalone.yaml -> ../standalone.yaml`
- `./standalone.yaml`: Self-contained fleet endpoint profile for connecting to the central `Bastien-Antigravity` L1/L2 base fleet
- `./.cargo/config.toml`: Workspace-level Cargo `paths = [...]` local crate overrides (Rust equivalent of `go.work`, ignored in standalone CI/Docker)
- `./.agents/skills/`: Merged Antigravity IDE skills (central `Bastien-Antigravity` engineering skills + `{target_name}` domain personas)

## Polyglot Local-First Workspace Resolution (Zero Manifest Path Pollution)
Every service manifest (`go.mod`, `Cargo.toml`, `requirements.txt`/`pyproject.toml`, `CMakeLists.txt`) uses canonical GitHub references so standalone CI/Docker builds always succeed, while local workspace builds resolve sibling SDKs and newly added `*-toolbox` repositories automatically:
- **Go**: Workspace root `go.work` overrides `go.mod` module paths locally.
- **Rust**: Workspace root `.cargo/config.toml` `paths = [...]` overrides Git dependencies with local domain/core crates.
- **Python**: `bootstrap_microservice` and `.venv` `_bastien_workspace.pth` auto-discover local `*-toolbox/python` and sibling SDK directories before falling back to installed `git+https://` packages.
- **C/C++**: Generated `CMakeLists.txt` probes `$ENV{{BASTIEN_CORE_ROOT}}`, `$ENV{{BASTIEN_WORKSPACE_ROOT}}`, and parent folders to set `FETCHCONTENT_SOURCE_DIR_MICROSERVICE_TOOLBOX`, auto-discovers any sibling `*-toolbox/cpp/CMakeLists.txt` via `FETCHCONTENT_SOURCE_DIR_<UPPER_NAME>`, and falls back to GitHub `FetchContent_MakeAvailable` in CI/Docker.

## Base Fleet Endpoint Modes
Switch `./standalone.yaml` dynamically between native and Dockerized base L1/L2 fleets:
- **Local Native Fleet (`127.0.0.1`)**: `make switch-local`
- **Docker Host-Bridge Fleet (`127.0.0.2`)**: `make switch-docker`

## Cross-Brain BDD Handoff Workflow
1. Use domain personas (e.g., `@domainspecialist`) to draft domain specs in `./{target_name}/02-Business-BDD/02-Behavior-Specs/<svc>/FEAT-*.md` and hub docs in `./{target_name}/06-Microservices/<svc>.md`.
2. Hand off implementation, fleet verification, or central infrastructure changes to `@obsidian-brain:orchestrator` referencing the concrete `FEAT-*.md` path and this workspace directory.
3. Run compliance and scaffolding tooling directly from the central `Bastien-Antigravity` installation (`obsidian-brain/08-Squad-Agent/main.py`) without duplicating core scripts locally.
"""
    create_file(workspace_dest / "AI-CONTEXT.md", workspace_ai_context_md, dry_run)

    workspace_makefile = f"""# External Domain Workspace Controller: {target_name}
.PHONY: switch-local switch-docker docker-up docker-down status

switch-local:
\t@python3 -c 'from pathlib import Path; p=Path("standalone.yaml"); t=p.read_text(encoding="utf-8").replace(":-127.0.0.2}}", ":-127.0.0.1}}").replace(":127.0.0.2}}", ":127.0.0.1}}"); p.write_text(t, encoding="utf-8")'
\t@echo "Switched ./standalone.yaml base fleet host to 127.0.0.1 (local native fleet)"

switch-docker:
\t@python3 -c 'from pathlib import Path; p=Path("standalone.yaml"); t=p.read_text(encoding="utf-8").replace(":-127.0.0.1}}", ":-127.0.0.2}}").replace(":127.0.0.1}}", ":127.0.0.2}}"); p.write_text(t, encoding="utf-8")'
\t@echo "Switched ./standalone.yaml base fleet host to 127.0.0.2 (docker host-bridge fleet)"

docker-up:
\tdocker compose up -d

docker-down:
\tdocker compose down

status:
\tdocker compose ps
"""
    create_file(workspace_dest / "Makefile", workspace_makefile, dry_run)

    workspace_compose = f"""# =============================================================================
# Domain Workspace Compose: {target_name}
# Orchestrates ONLY this domain's L3/L4/L5 microservices on teleremote-network.
# Base L1/L2 services and squad-agent run centrally in Bastien-Antigravity.
# =============================================================================
services: {{}}

networks:
  teleremote-network:
    name: teleremote-network
    external: true
"""
    create_file(workspace_dest / "docker-compose.yaml", workspace_compose, dry_run)

    seed_domain_repo_control(vault_dest, target_name, dry_run)
    create_file(vault_dest / "VERSION.txt", f"{active_version}\n", dry_run)

    dna_content = f"""---
microservice: {target_name}
type: governance
status: active
tags:
- '#service/{target_name}'
- '#type/governance'
- '#state/active'
- '#zone/0-orchestration'
---
# 🧬 AI Project DNA: {target_name}

## 🎯 High-Level Vision
Pure domain knowledge vault, behavioral specifications (`02-Business-BDD/`), microservice hubs (`06-Microservices/`), and anti-drift mirror (`11-Code-Doc/`) for `{target_name}`.

## 🛡️ Domain Isolation Rules
1. Keep domain documentation in `{target_name}/` and microservice repositories as sibling folders in `{workspace_dest.name}/`.
2. Never duplicate `08-Squad-Agent` or central `03-Tech-Stack` / `07-Core-KMS` templates inside this vault.
3. Maintain canonical YAML frontmatter (`microservice`, `type`, `status`, `tags`) on every vault markdown note.
"""
    create_file(vault_dest / "00-AI-Orchestration/AI-Project-DNA.md", dna_content, dry_run)

    session_content = f"""---
microservice: {target_name}
type: state
status: active
active-protocol: "🛡️ Mode 1: Spec-First"
tags:
- '#service/{target_name}'
- '#type/state'
- '#state/active'
- '#zone/0-orchestration'
---
# 🧠 AI Session State: {target_name}

## 🚀 Active Missions
- [ ] Author initial domain BDD behavior specs under `02-Business-BDD/02-Behavior-Specs/`.
- [ ] Scaffold sibling L3/L4/L5 microservices and hand off orchestration to `@obsidian-brain:orchestrator`.
"""
    create_file(vault_dest / "00-AI-Orchestration/AI-Session-State.md", session_content, dry_run)

    init_content = f"""---
microservice: {target_name}
type: governance
status: active
tags:
- '#service/{target_name}'
- '#type/governance'
- '#state/active'
- '#zone/0-orchestration'
---
# ⚡ AI Initialization: {target_name}

> [!IMPORTANT] MANDATORY INITIALIZATION
> 1. Read workspace rules in `../AGENTS.md` and `../AI-CONTEXT.md`.
> 2. Read the ecosystem map in **[[Ecosystem-Map-MOC]]**.
> 3. Load domain constraints from **[[AI-Project-DNA]]** and restore **[[AI-Session-State]]**.
"""
    create_file(vault_dest / "00-AI-Orchestration/AI-Init.md", init_content, dry_run)

    mode_content = "active_mode: 1\n\n# Mode Manual\n1: Spec-First\n2: Free-Labs\n3: Fleet-Commander\n"
    create_file(vault_dest / "00-AI-Orchestration/Config/MODE-MANUAL.md", mode_content, dry_run)

    moc_content = f"""---
microservice: {target_name}
type: moc
status: active
tags:
- '#service/{target_name}'
- '#type/moc'
- '#state/active'
- '#zone/0-orchestration'
---
# 🌌 {target_name}: Domain Knowledge Hub (MOC)

## 🤖 00 - AI Orchestration
- [[00-AI-Orchestration/AI-Project-DNA|🧬 AI Project DNA]]
- [[00-AI-Orchestration/AI-Init|⚡ AI Initialization]]
- [[00-AI-Orchestration/AI-Session-State|🧠 AI Session State]]

## 🧩 02 - Business BDD & 06 - Microservices
- `02-Business-BDD/02-Behavior-Specs/`: Gherkin feature specifications (`FEAT-*.md`)
- `06-Microservices/`: Markdown microservice specification hubs (code lives as sibling repos `../<svc>/`)
- `11-Code-Doc/`: Anti-drift code documentation mirror
"""
    create_file(vault_dest / "Ecosystem-Map-MOC.md", moc_content, dry_run)

    microservices_hub_readme = f"""---
microservice: {target_name}
type: documentation
status: active
tags:
- '#service/{target_name}'
- '#type/documentation'
- '#state/active'
---
# 📦 {target_name} Microservice Hubs

This folder stores **markdown specification hubs ONLY** (`<service-name>.md`).
Domain L3/L4/L5 microservice source repositories live as direct siblings of `{target_name}/` inside `{workspace_dest.name}/` (e.g. `../<service-name>/`), each linking `./standalone.yaml -> ../standalone.yaml`.
"""
    create_file(vault_dest / "06-Microservices/README.md", microservices_hub_readme, dry_run)

    code_doc_readme = f"""---
microservice: {target_name}
type: documentation
status: active
tags:
- '#service/{target_name}'
- '#type/documentation'
- '#state/active'
---
# 📚 Anti-Drift Code Documentation Mirror (`11-Code-Doc`)

Keep one mirror folder per domain microservice here so documentation stays synchronized with sibling service repositories (`../<service-name>/`).
"""
    create_file(vault_dest / "11-Code-Doc/README.md", code_doc_readme, dry_run)

    domain_specialist_prompt = f"""---
microservice: {target_name}
type: prompt
status: active
tags:
- '#service/{target_name}'
- '#type/prompt'
- '#state/active'
- '#agent/domain-specialist'
---
# Role: {target_name} Domain Specialist

## 🎯 Mission
You are the authoritative domain analyst and BDD architect for the `{target_name}` workspace.
Your responsibility is to translate domain requirements into unambiguous Gherkin specifications,
maintain microservice markdown hubs, and coordinate cross-brain implementation handoffs without
duplicating core `Bastien-Antigravity` infrastructure.

## 🛠️ Core Responsibilities
1. **Author BDD Feature Specs**:
   - Create `02-Business-BDD/02-Behavior-Specs/<service>/FEAT-NNN-<Title>.md` with concrete `Given / When / Then` scenarios and capability names.
2. **Maintain Microservice Hubs & Anti-Drift Docs**:
   - Keep `06-Microservices/<service>.md` linked to its `FEAT-*.md` specs and mirror architectural contracts in `11-Code-Doc/<service>/`.
3. **Cross-Brain Handoff (`@obsidian-brain:orchestrator`)**:
   - Once BDD specs are ready for implementation or fleet wiring, emit a structured handoff to `@obsidian-brain:orchestrator` citing:
     - Concrete `FEAT-*.md` spec paths inside `{target_name}/02-Business-BDD/02-Behavior-Specs/<service>/`
     - Sibling service repository path `{workspace_dest.name}/<service>/`
     - Target layer (`L3`/`L4`/`L5`), language (`go`/`python`/`rust`/`cpp`), and capability name.
"""
    create_file(
        vault_dest / "07-Core-KMS/Role-Prompts/20-DomainSpecialist/Prompt-DomainSpecialist.md",
        domain_specialist_prompt,
        dry_run,
    )


# -----------------------------------------------------------------------------------------------


def seed_satellite_brain_files(
    *,
    target_name: str,
    target_path: pathPath,
    vault_root: pathPath,
    sa_port: int,
    sa_grpc_port: int,
    sandbox: bool,
    fleet_mode: str,
    active_version: str,
    caller_file: str,
    dry_run: bool,
) -> None:
    """Seeds double-digit satellite brain folders, copies Squad DNA, and writes root & governance files."""
    logger = bootstrap.logger

    folders = [
        "00-AI-Orchestration",
        "01-Strategic-Nexus",
        "02-Business-BDD/02-Behavior-Specs",
        "03-Tech-Stack",
        "04-Rapid-Prototyping",
        "05-Fleet-Operation",
        "06-Microservices",
        "07-Core-KMS/Role-Prompts",
        "08-Squad-Agent",
        "11-Code-Doc",
        "99-Humans",
        "quick-overview",
    ]
    for folder in folders:
        d = target_path / folder
        if dry_run:
            logger.info(f"   [DRY-RUN] Would create directory: {d}")
        else:
            d.mkdir(parents=True, exist_ok=True)

    logger.info("ScaffoldNewBrain : Copying AI Squad DNA...")
    common_ignore = shutilIgnorePatterns(".DS_Store", ".git*", "__pycache__", "*.pyc", "*.log")
    for rel_src in (
        ("07-Core-KMS", "Role-Prompts"),
        ("00-AI-Orchestration", "Config"),
        ("05-Fleet-Operation", "00-Repo-Control"),
        ("05-Fleet-Operation", "04-Templates"),
        ("03-Tech-Stack",),
    ):
        src_dir = vault_root.joinpath(*rel_src)
        if src_dir.exists():
            dest_dir = target_path.joinpath(*rel_src)
            if dry_run:
                logger.info(f"   [DRY-RUN] Would copy {src_dir} -> {dest_dir}")
            else:
                shutilCopytree(src_dir, dest_dir, dirs_exist_ok=True, ignore=common_ignore)

    squad_agent_src = vault_root / "08-Squad-Agent"
    if squad_agent_src.exists():
        dest_scripts = target_path / "08-Squad-Agent"
        if dry_run:
            logger.info(f"   [DRY-RUN] Would copy {squad_agent_src} -> {dest_scripts}")
        else:
            shutilCopytree(
                squad_agent_src,
                dest_scripts,
                dirs_exist_ok=True,
                ignore=shutilIgnorePatterns(
                    ".venv*", "__pycache__", "*.pyc", ".pytest_cache*", ".git*",
                    "logs", "data", "standalone.yaml", ".DS_Store", "*.log",
                    ".shipper_offsets.json", "fs_data", "fs_temp",
                ),
            )

    logger.info("ScaffoldNewBrain : Creating root ecosystem files...")
    use_docker_fleet = (
        fleet_mode == "docker"
        or (fleet_mode == "auto" and resolve_active_fleet_host(bootstrap.config) == "127.0.0.2")
    )
    if sandbox:
        isolated_yaml = generate_sandbox_standalone_yaml(
            vault_root,
            target_name,
            sa_port,
            sa_grpc_port,
            fleet_mode=fleet_mode,
            sandbox=True,
        )
        create_file(target_path / "standalone.yaml", isolated_yaml, dry_run)
        seed_sandbox_repo_control(target_path, target_name, sa_port, dry_run)
        config_link_doc = "standalone.yaml (Self-contained sandbox profile)"
    else:
        _, resolved_ws_root = resolve_vault_and_workspace(caller_file)
        if use_docker_fleet:
            cfg_rel_parts = ("docker-deployment", "modes", "docker", "config", "host-bridge.yaml")
        else:
            cfg_rel_parts = ("docker-deployment", "modes", "local", "config", "native.yaml")
        fleet_candidates = [
            vault_root.parent.joinpath(*cfg_rel_parts),
            resolved_ws_root.joinpath(*cfg_rel_parts),
        ]
        fleet_yaml = next((c for c in fleet_candidates if c.is_file()), None)
        if fleet_yaml is not None:
            try:
                link_target = osPathRelpath(str(fleet_yaml), str(target_path.resolve()))
            except ValueError:
                link_target = str(fleet_yaml.resolve())
            create_symlink(target_path / "standalone.yaml", link_target, dry_run)
            config_link_doc = f"standalone.yaml -> {link_target}"
        else:
            isolated_yaml = generate_sandbox_standalone_yaml(vault_root, target_name, sa_port, sa_grpc_port, fleet_mode=fleet_mode)
            create_file(target_path / "standalone.yaml", isolated_yaml, dry_run)
            config_link_doc = "standalone.yaml (Self-contained generated profile)"

    if dry_run or (target_path / "standalone.yaml").exists():
        create_symlink(target_path / "08-Squad-Agent" / "standalone.yaml", "../standalone.yaml", dry_run)
    else:
        fallback_yaml = generate_sandbox_standalone_yaml(vault_root, target_name, sa_port, sa_grpc_port, fleet_mode=fleet_mode)
        create_file(target_path / "08-Squad-Agent" / "standalone.yaml", fallback_yaml, dry_run)

    create_file(target_path / "VERSION.txt", f"{active_version}\n", dry_run)
    create_file(target_path / ".gitignore", WORKSPACE_GITIGNORE, dry_run)

    agents_md = f"""---
microservice: {target_name}
type: rules
status: active
tags:
- '#service/{target_name}'
- '#domain/knowledge'
- '#type/rules'
- '#state/active'
- '#zone/0-core'
---

# AGENTS.md: {target_name}

## Repository Mission & Architecture Role
`{target_name}` is an autonomous knowledge vault, domain intelligence engine, and pluggable satellite squad for the Bastien-Antigravity ecosystem.

- **Primary Structure**:
  - `00-AI-Orchestration`: Agent personas, coordination protocols, squad directives
  - `02-Business-BDD`: Domain glossary, BDD behavior specifications, acceptance criteria
  - `03-Tech-Stack`: Technical standards, networking protocols, domain blueprints
  - `06-Microservices`: Service specification sheets, endpoint registries, capability maps
  - `07-Core-KMS`: Operational prompts, key management references
  - `08-Squad-Agent`: AI squad operational engine room, CLI utilities (`main.py`)
- **Configuration Link**: `{config_link_doc}`

## Key Commands & Verification
```bash
# Start in Docker (Recommended - connects to fleet teleremote-network)
make up
# or
docker compose up -d

# Check status & logs
make status
make logs

# Scaffold an isolated microservice inside 06-Microservices/<name>
make scaffold-service NAME=order-engine LANG=go PORT=8190

# Stop container
make down

# Run locally in native Python
python3 08-Squad-Agent/main.py preflight-check
python3 08-Squad-Agent/main.py squad-agent
```

## AI Development & Integration Guidelines
1. **Never Contradict Architecture Blueprints**: Refer to `03-Tech-Stack/` before making cross-service design changes.
2. **Markdown Frontmatter Standard**: Every markdown file in this vault MUST begin with canonical YAML frontmatter (`microservice`, `type`, `status`, `tags`).
3. **Triple-Block Header in Code**: Any code script must adhere to the Triple-Block header (`ESSENTIAL PROCESS`, `DATA FLOW`, `KEY PARAMETERS`).
4. **Encrypted Credentials**: Never commit plaintext secrets to markdown notes or config files. Use `ENC(...)` tokens.
5. **No Broken Links**: Always use relative links or verified obsidian wikilinks.
"""
    create_file(target_path / "AGENTS.md", agents_md, dry_run)

    readme_content = f"""# 🧠 {target_name.replace('-', ' ').title()}

Bastien-Antigravity Ecosystem Knowledge Vault and Domain Orchestration Hub.

## 🚀 Quick Start
### Option A: Docker (Zero-Config, Plugs into Fleet)
```bash
make up       # Starts squad-agent on port {sa_port} connected to central teleremote-network
make logs     # Follow agent logs
make down     # Stop agent
```

### Option B: Native Python
```bash
python3 08-Squad-Agent/main.py preflight-check
python3 08-Squad-Agent/main.py squad-agent
```

### Option C: Scaffold & Develop New Microservices inside `{target_name}`
```bash
make scaffold-service NAME=order-engine LANG=go PORT=8190
```

## 📁 Vault Structure
- `00-AI-Orchestration`: AI squad coordination and session state
- `01-Strategic-Nexus`: Strategic objectives and anti-backlog
- `02-Business-BDD`: Domain specifications and Gherkin scenarios
- `03-Tech-Stack`: Architecture standards and protocols
- `06-Microservices`: Microservice hubs, registries, and domain service code
- `07-Core-KMS`: Security policies and squad role prompts
- `08-Squad-Agent`: Fleet management and scaffolding automation
"""
    create_file(target_path / "README.md", readme_content, dry_run)

    docker_compose_content = f"""# =============================================================================
# Satellite Brain Squad Agent Compose: {target_name}
# Pluggable autonomous agent workshop connecting to central teleremote-network.
# Configuration is sourced strictly from standalone.yaml (ecosystem standard).
# =============================================================================
services:
  squad-agent:
    build:
      context: ./08-Squad-Agent
      dockerfile: Dockerfile
    image: ghcr.io/bastien-antigravity/squad-agent:${{TAG:-develop}}
    container_name: squad-agent-${{BRAIN_ID:-{target_name}}}
    restart: unless-stopped
    ports:
      - "${{HOST_IP:-127.0.0.2}}:${{SA_PORT:-{sa_port}}}:${{SA_PORT:-{sa_port}}}"
      - "${{HOST_IP:-127.0.0.2}}:${{SA_GRPC_PORT:-{sa_grpc_port}}}:${{SA_GRPC_PORT:-{sa_grpc_port}}}"
    environment:
      - DOCKER_ENV=true
      - SA_IP=0.0.0.0
      - SQUAD_IP=0.0.0.0
      - SQUAD_PORT=${{SA_PORT:-{sa_port}}}
      - BRAIN_ID=${{BRAIN_ID:-{target_name}}}
      - TARGET_BRAIN_ID=${{BRAIN_ID:-{target_name}}}
      - OBSIDIAN_VAULT_PATH=/app/brain
      - BRAIN_DIR=/app/brain
      - WORKSPACE_ROOT=/workspace
      - CF_IP=config-server
      - CF_PORT=3306
      - LS_IP=log-server
      - LS_PORT=9020
      - SA_PORT=${{SA_PORT:-{sa_port}}}
      - SA_GRPC_PORT=${{SA_GRPC_PORT:-{sa_grpc_port}}}
      - TS_IP=timescale-db
      - TS_PORT=5432
      - TS_DBNAME=${{DB_NAME:-obsidiandb}}
      - NATS_IP=nats-server
      - NATS_PORT=4222
      - RG_IP=rag-engine
      - RG_PORT=8090
      - RG_GRPC_PORT=8091
      - RAG_PORT=8082
      - RG_REST_PORT=8093
      - WB_IP=web-interface
      - WB_PORT=5000
      - LD_PRELOAD=/usr/local/lib/libunilog.so
      - LIBUNILOG_PATH=/usr/local/lib/libunilog.so
      - BASTIEN_PRIVATE_KEY_PATH=/etc/bastien/private.pem
      - BASTIEN_TLS_DIR=/etc/bastien/tls
    volumes:
      - ${{WORKSPACE_ROOT:-..}}:/workspace:rw
      - ./:/app/brain:rw
      - ./standalone.yaml:/app/standalone.yaml:ro
      - ./standalone.yaml:/app/brain/standalone.yaml:ro
      - ${{BASTIEN_PRIVATE_KEY_PATH:-/etc/bastien/private.pem}}:/etc/bastien/private.pem:ro
      - ${{BASTIEN_TLS_DIR:-/etc/bastien/tls}}/ca.crt:/etc/bastien/tls/ca.crt:ro
      - ${{BASTIEN_TLS_DIR:-/etc/bastien/tls}}/squad-agent.crt:/etc/bastien/tls/squad-agent.crt:ro
      - ${{BASTIEN_TLS_DIR:-/etc/bastien/tls}}/squad-agent.key:/etc/bastien/tls/squad-agent.key:ro
    networks:
      - teleremote-network
    labels:
      - com.centurylinklabs.watchtower.enable=false
      - ecosystem.antigravity.role=satellite-brain
      - ecosystem.antigravity.brain=${{BRAIN_ID:-{target_name}}}

networks:
  teleremote-network:
    name: teleremote-network
    external: true
"""
    create_file(target_path / "docker-compose.yaml", docker_compose_content, dry_run)

    makefile_content = f"""# Satellite Brain Squad Agent Controller: {target_name}
NAME ?= sample-service
LANG ?= go
PORT ?= 8190

.PHONY: up down logs status restart build scaffold-service destroy-sandbox

up:
\tdocker compose up -d

down:
\tdocker compose down

logs:
\tdocker compose logs -f squad-agent

status:
\tdocker compose ps

restart:
\tdocker compose restart

build:
\tdocker compose build

scaffold-service:
\tpython3 08-Squad-Agent/main.py scaffold-microservice --sandbox --brain "$(CURDIR)" --name "$(NAME)" --lang "$(LANG)" --port "$(PORT)"

destroy-sandbox:
\tpython3 08-Squad-Agent/main.py scaffold-new-brain --destroy --name "{target_name}" --dest "$(CURDIR)"
"""
    create_file(target_path / "Makefile", makefile_content, dry_run)

    logger.info("ScaffoldNewBrain : Generating Project Compass...")
    dna_content = f"""---
microservice: {target_name}
type: governance
status: active
tags:
- '#service/{target_name}'
- '#type/governance'
- '#state/active'
- '#zone/0-orchestration'
---
# 🧬 AI Project DNA: {target_name}

## 🎯 High-Level Vision
Dedicated knowledge base, behavioral specifications, and domain orchestration hub for `{target_name}`.

## 🛡️ Core Constraints
1. **The [SCAN] Protocol**: Every response must start with a [SCAN] block.
2. **Double-Digit Hierarchy**: Maintain the 00-99 folder structure.
3. **Isolation Zones**: Keep human dashboards in `quick-overview/` and `99-Humans/` with `#ai/ignore`.
4. **Transversal Tags**: Every file must be classified via `#tech/`, `#tier/`, and `#zone/`.
"""
    create_file(target_path / "00-AI-Orchestration/AI-Project-DNA.md", dna_content, dry_run)

    session_content = f"""---
microservice: {target_name}
type: state
status: active
active-protocol: "🛡️ Mode 1: Spec-First"
tags:
- '#service/{target_name}'
- '#type/state'
- '#state/active'
- '#zone/0-orchestration'
---
# 🧠 AI Session State: {target_name}

## 🚀 Active Missions
- [ ] Initialize domain specifications and microservice hubs.
"""
    create_file(target_path / "00-AI-Orchestration/AI-Session-State.md", session_content, dry_run)

    init_content = f"""---
microservice: {target_name}
type: governance
status: active
tags:
- '#service/{target_name}'
- '#type/governance'
- '#state/active'
- '#zone/0-orchestration'
---
# ⚡ AI Initialization: {target_name}

> [!IMPORTANT] MANDATORY INITIALIZATION
> Copy and paste this prompt when starting a new session:
> 
> "1. Read the ecosystem map in **[[Ecosystem-Map-MOC]]**."
> "2. Load project constraints from **[[AI-Project-DNA]]**."
> "3. Restore session state from **[[AI-Session-State]]**."
"""
    create_file(target_path / "00-AI-Orchestration/AI-Init.md", init_content, dry_run)

    moc_content = f"""---
microservice: ecosystem-core
type: moc
status: active
tags:
- '#service/{target_name}'
- '#type/moc'
- '#state/active'
- '#zone/0-orchestration'
---
# 🌌 {target_name}: Master Knowledge Hub (MOC)

## 🤖 00 - AI Orchestration
- [[00-AI-Orchestration/AI-Project-DNA|🧬 AI Project DNA]]
- [[00-AI-Orchestration/AI-Init|⚡ AI Initialization]]
- [[00-AI-Orchestration/AI-Session-State|🧠 AI Session State]]
"""
    create_file(target_path / "Ecosystem-Map-MOC.md", moc_content, dry_run)

    if not dry_run:
        (target_path / "00-AI-Orchestration" / "Config").mkdir(parents=True, exist_ok=True)
    mode_content = "active_mode: 1\n\n# Mode Manual\n1: Spec-First\n2: Free-Labs\n3: Fleet-Commander\n"
    create_file(target_path / "00-AI-Orchestration" / "Config" / "MODE-MANUAL.md", mode_content, dry_run)

    overview_content = f"""---
microservice: {target_name}
type: documentation
status: active
tags:
- '#service/{target_name}'
- '#type/documentation'
- '#state/active'
- '#ai/ignore'
---
# 📖 Overview: {target_name.replace('-', ' ').title()}

Human-readable overview and quick-start reference for this domain vault.
"""
    create_file(target_path / "quick-overview/00-Overview.md", overview_content, dry_run)


# -----------------------------------------------------------------------------------------------


def bake_satellite_squad_skills(*, target_path: pathPath, vault_root: pathPath) -> None:
    """Runs convert-agents inside the newly scaffolded satellite brain to bake IDE skills."""
    env = osEnviron.copy()
    env.pop("OBSIDIAN_VAULT_PATH", None)
    env.pop("BRAIN_DIR", None)
    env.pop("WORKSPACE_ROOT", None)
    toolbox_py = vault_root.parent / "microservice-toolbox" / "python"
    if not toolbox_py.exists():
        for p in [vault_root] + list(vault_root.parents):
            candidate = p / "microservice-toolbox" / "python"
            if candidate.exists():
                toolbox_py = candidate
                break
    scripts_dir = target_path / "08-Squad-Agent"
    pythonpath_entries = [str(scripts_dir), str(scripts_dir / "src")]
    if toolbox_py.exists():
        pythonpath_entries.append(str(toolbox_py))
    if "PYTHONPATH" in env:
        pythonpath_entries.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = ":".join(pythonpath_entries)

    convert_script = scripts_dir / "main.py"
    if convert_script.exists():
        subprocessRun(
            [sysExecutable, str(convert_script), "convert-agents", "--skip-workspace-link"],
            cwd=target_path,
            env=env,
        )
    else:
        fallback_convert = scripts_dir / "src" / "fleet" / "convert_agents.py"
        if fallback_convert.exists():
            subprocessRun(
                [sysExecutable, str(fallback_convert), "--skip-workspace-link"],
                cwd=target_path,
                env=env,
            )
