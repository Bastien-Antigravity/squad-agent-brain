#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Initializes the Bastien-Antigravity AI Squad Command Center. Handles MCP binding,
pre-session audits, role synchronization, and launches the selected AI client.

DATA FLOW:
1. Performs Preflight and Sovereignty audits to detect architecture drift.
2. Synchronizes Role-Prompts to agent definitions (convert_agents.py).
3. Invokes the Mode Selector and applies the protocol (switch_mode.py).
4. Configures the MCP server-filesystem based on mode isolation rules.
5. Launches the selected AI client in a re-launchable lifecycle loop.

KEY PARAMETERS:
- vault_root: Resolved path to the Obsidian Brain vault.
- mcp_args: Dynamic arguments for the filesystem MCP server.
"""

import sys
from pathlib import Path

try:
    import src.bootstrap as bootstrap
    from src.lib.bootstrap import ensure_virtualenv, prepend_venv_bin, ensure_import_paths, get_venv_python
except ImportError:
    from lib.bootstrap import ensure_virtualenv, prepend_venv_bin, ensure_import_paths, get_venv_python

# Ensure we are running inside the virtual environment
script_dir = Path(__file__).resolve().parent
vault_root_path = ensure_virtualenv(str(script_dir))
prepend_venv_bin(vault_root_path)
ensure_import_paths(script_dir, vault_root_path)
_venv_python = get_venv_python(vault_root_path)
vault_root = str(vault_root_path)
workspace_root = str(vault_root_path.parent)

from os import makedirs as osMakedirs, getenv as osGetenv, environ as osEnviron
from json import load as jsonLoad
from pathlib import Path as pathPath
from os.path import join as osPathJoin, exists as osPathExists
from sys import exit as sysExit, executable as sysExecutable, path as sysPath, stdout as sysStdout
from datetime import datetime, timezone
from typing import Any as typeAny, List as typeList, Optional as typeOptional

from src.core.squad_env_setup import (
    check_environment_impl,
    check_rag_attached_impl,
    check_session_health_impl,
    check_single_repo,
    ensure_background_services_impl,
    run_preflight_impl,
    setup_mcp_impl,
)
from src.core.squad_kms_rituals import (
    archive_strat_files_impl,
    generate_active_rituals_impl,
    protect_core_kms_impl,
    regenerate_agents_impl,
    strip_frontmatter,
    unlock_core_kms_impl,
)


try:
    try:
        from src.lib.orchestration_lib import get_logger, get_config
        from src.core.switch_mode import apply_mode_protocol, MODES
        from src.core.mission_help import MissionHelper
    except ImportError:
        from lib.orchestration_lib import get_logger, get_config
        from switch_mode import apply_mode_protocol, MODES
        from mission_help import MissionHelper
    logger = get_logger("SquadAgent")
except ImportError:
    print("❌ Error: Could not find required launcher modules in 08-Squad-Agent/")
    sysExit(1)

# -----------------------------------------------------------------------------------------------

def log_session_event(message: str) -> None:
    """Logs a message with timestamp to the session log file."""
    log_dir = osPathJoin(vault_root, "00-AI-Orchestration", "Logs")
    if not osPathExists(log_dir):
        try:
            osMakedirs(log_dir, exist_ok=True)
        except OSError as e:
            logger.warning(f"Could not create session log directory: {e}")
            return
            
    now_utc = datetime.now(timezone.utc)
    log_file = osPathJoin(log_dir, f"session-{now_utc.strftime('%Y-%m-%d')}.log")
    timestamp = now_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    try:
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"[{timestamp}] {message}\n")
    except OSError as e:
        logger.warning(f"Failed to write to session log: {e}")

def get_vault_python() -> str:
    """Return the vault virtualenv Python when available, otherwise current Python."""
    return _venv_python if osPathExists(_venv_python) else sysExecutable

# -----------------------------------------------------------------------------------------------

def print_process_manifest_summary() -> None:
    """
    Reads process-manifest.json and prints a beautiful status table of all active components.
    """
    C_RESET = "\033[0m"
    C_GREEN = "\033[92m"
    C_RED = "\033[91m"
    C_BOLD = "\033[1m"

    manifest_path = osPathJoin(vault_root, "00-AI-Orchestration", "Config", "process-manifest.json")
    if not osPathExists(manifest_path):
        print(f"{C_RED}⚠️ Process manifest not found at {manifest_path}{C_RESET}")
        return

    try:
        with open(manifest_path, 'r', encoding='utf-8') as f:
            manifest = jsonLoad(f)
    except (OSError, ValueError) as e:
        logger.error(f"⚠️ Error loading process manifest: {e}")
        return

    print("\n" + "═"*75)
    print(f"📊 {C_BOLD}BASTIEN-ANTIGRAVITY: MULTIDIMENSIONAL PROCESS REGISTRY SUMMARY{C_RESET}")
    print("═"*75)
    
    header_format = "{:<20} {:<10} {:<32} {:<10}"
    print(C_BOLD + header_format.format("Component Name", "Type", "Trigger Condition", "Status") + C_RESET)
    print("─"*75)

    all_ok = True
    for category in ["processes", "agents", "concepts"]:
        elements = manifest.get(category, [])
        for el in elements:
            name = el.get("name", "Unknown")
            trigger = el.get("trigger_condition", "N/A")
            assoc_file = el.get("associated_file", "")
            
            if len(trigger) > 30:
                trigger = trigger[:27] + "..."
                
            full_path = osPathJoin(vault_root, assoc_file)
            if osPathExists(full_path):
                status_str = f"{C_GREEN}GREEN [OK]{C_RESET}"
            else:
                status_str = f"{C_RED}RED [DRIFT]{C_RESET}"
                all_ok = False
                
            type_label = category[:-1].upper()
            print(header_format.format(name, type_label, trigger, status_str))

    print("═"*75)
    if all_ok:
        print(f"✨ {C_GREEN}SYSTEM COHERENCE: All active control elements are verified.{C_RESET}")
    else:
        print(f"⚠️  {C_RED}SYSTEM ALERT: Component drift detected! Check missing files.{C_RESET}")
    print("═"*75 + "\n")

# -----------------------------------------------------------------------------------------------

def archive_strat_files() -> None:
    """Moves STRAT-*.md files in 01-Strategic-Nexus into archive/ and rewrites wikilinks."""
    archive_strat_files_impl(vault_root=vault_root, logger=logger)


# -----------------------------------------------------------------------------------------------


def setup_mcp(mode_choice: str) -> None:
    """Configures MCP filesystem or obsidian_rag SSE servers across AI IDE/CLI JSON settings."""
    setup_mcp_impl(vault_root_path=vault_root_path, mode_choice=mode_choice, get_config_fn=get_config)


# -----------------------------------------------------------------------------------------------


def run_preflight() -> bool:
    """Runs the full preflight and brain health governance audit chain."""
    return run_preflight_impl(
        vault_root_path=vault_root_path,
        script_dir=script_dir,
        get_vault_python_fn=get_vault_python,
    )


def _check_single_repo(repo_info, exclusions):
    """Worker function for parallel git status checks."""
    return check_single_repo(repo_info, exclusions, logger)


def check_session_health(mode_choice: str) -> None:
    """Checks for uncommitted changes across the entire fleet and enforces mode rules."""
    check_session_health_impl(vault_root_path=vault_root_path, mode_choice=mode_choice, logger=logger)


def regenerate_agents() -> None:
    """Triggers the multi-AI agent converter to synchronize prompts."""
    regenerate_agents_impl()


def _strip_frontmatter(text: str) -> str:
    return strip_frontmatter(text)


def generate_active_rituals(mode_choice: str) -> None:
    """Combines global rituals, mode rituals, and strategic memory into ACTIVE-RITUALS.md."""
    generate_active_rituals_impl(vault_root=vault_root, mode_choice=mode_choice, logger=logger)


def unlock_core_kms() -> None:
    """Restores write permissions to 07-Core-KMS for audit updates."""
    unlock_core_kms_impl(vault_root=vault_root, logger=logger)


def protect_core_kms() -> None:
    """Sets 07-Core-KMS to read-only as an accidental-modification guardrail."""
    protect_core_kms_impl(vault_root=vault_root, logger=logger)


def check_rag_attached() -> bool:
    """Returns True if the 09-RAG-Engine exists and a valid server entrypoint is available."""
    return check_rag_attached_impl(vault_root_path=vault_root_path)


# -----------------------------------------------------------------------------------------------


def check_environment() -> bool:
    """Verifies required Python environment packages."""
    return check_environment_impl(get_vault_python_fn=get_vault_python)


# -----------------------------------------------------------------------------------------------


def ensure_background_services() -> None:
    """Ensures web-interface and tele-remote services are running in the background."""
    ensure_background_services_impl(
        vault_root=vault_root,
        get_config_fn=get_config,
        log_session_event_fn=log_session_event,
        logger=logger,
    )

# -----------------------------------------------------------------------------------------------

_CORE_SQUAD_ROLES = frozenset({
    "oracle",
    "orchestrator",
    "architect",
    "developer",
    "qa",
    "fleetarchitect",
    "docmaintainer",
    "fleetcommander",
    "purger",
    "sentinel",
    "docindexer",
    "codeindexer",
    "patternsentinel",
    "prototyper",
    "debloatsentinel",
    "autorepair",
})


def discover_domain_agents(
    *,
    bus: typeAny,
    logger: typeAny,
    central_vault_root: pathPath,
    central_workspace_root: pathPath,
    config: typeOptional[typeAny] = None,
    pg_pool: typeOptional[typeAny] = None,
) -> typeList[typeAny]:
    """
    Discovers external registered domain vaults (via EXTRA_WORKSPACES_DIR, EXTRA_WORKSPACES,
    and <central_vault_root>/09-RAG-Engine/workspaces.yaml) and instantiates lightweight
    BaseAgent workers for each custom domain role in <domain_vault>/07-Core-KMS/Role-Prompts/*/Prompt-*.md.
    """
    from src.agents.base_agent import BaseAgent, discover_registered_domain_workspaces, slugify_role_name

    active_config = config if config is not None else get_config()
    domain_entries = discover_registered_domain_workspaces(
        central_vault_root=pathPath(central_vault_root).resolve(),
        central_workspace_root=pathPath(central_workspace_root).resolve(),
        logger=logger,
    )

    domain_agents: typeList[typeAny] = []
    seen_pairs = set()

    for entry in domain_entries:
        brain_id = entry["brain_id"]
        domain_vault = entry["vault_path"]
        domain_workspace = entry["workspace_path"]
        prompts_dir = domain_vault / "07-Core-KMS" / "Role-Prompts"
        if not prompts_dir.is_dir():
            continue

        prompt_files: typeList[pathPath] = []
        try:
            prompt_files.extend(sorted(prompts_dir.glob("*/Prompt-*.md"), key=lambda p: str(p)))
            prompt_files.extend(sorted(prompts_dir.glob("Prompt-*.md"), key=lambda p: str(p)))
        except OSError as exc:
            logger.warning(f"SquadAgent : Failed scanning domain role prompts in '{prompts_dir}': {exc}")
            continue

        for prompt_path in prompt_files:
            if not prompt_path.is_file():
                continue
            role_slug = slugify_role_name(prompt_path.stem)
            if not role_slug or role_slug in _CORE_SQUAD_ROLES:
                continue
            pair_key = (brain_id, role_slug)
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            rel_prompt = str(prompt_path.relative_to(prompts_dir))
            agent = BaseAgent(
                role_name=role_slug,
                prompt_file=rel_prompt,
                config=active_config,
                logger=logger,
                pg_pool=pg_pool,
                event_bus=bus,
                target_brain_id=brain_id,
                domain_vault_root=domain_vault,
                domain_workspace_root=domain_workspace,
            )
            logger.info(
                f"SquadAgent : Discovered domain agent '{role_slug}' for brain '{brain_id}' "
                f"subscribed to '{agent.squad_chat_topic}'"
            )
            domain_agents.append(agent)

    return domain_agents


# -----------------------------------------------------------------------------------------------

def start_engine() -> None:
    """
    FUNCTIONAL ANALYSE:
    Launches the Squad Control Daemon web server, gRPC server, and Telegram manager.
    """
    import asyncio
    import src.bootstrap as bootstrap
    from src.core.controller import CommandController
    from src.grpc_control.service import start_grpc_server
    from src.telegram.manager import SetupTelegram
    from src.web.server import start_async_server
    from microservice_toolbox.utils.process_lock import prevent_double_start

    logger = bootstrap.logger
    config = bootstrap.config

    prevent_double_start("squad_agent_daemon", logger=logger)
    logger.info("Initializing Squad Control Daemon...")

    # Create controller instance
    controller = CommandController(config=config, logger=logger)

    # 1. Resolve host and ports strictly via standard toolbox accessors (zero silent fallback)
    sa_rest_addr = config.get_listen_addr("squad_agent")
    sa_grpc_addr = config.get_grpc_listen_addr("squad_agent")

    host, port_str = sa_rest_addr.split(":")
    port = int(port_str)
    _, grpc_port_str = sa_grpc_addr.split(":")
    grpc_port = int(grpc_port_str)

    # 2. Get/Create Event Loop
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    # --- Pre-Session Audits & Agent Sync (Coherent Integration) ---
    active_mode = loop.run_until_complete(controller.get_active_mode())
    
    unlock_core_kms()
    archive_strat_files()
    
    logger.info("🔄 Synchronizing AI Squad role prompts...")
    regenerate_agents()
    # ---------------------------------------------------------------

    # Initialize global hybrid Event Bus
    from src.interfaces import DualSquadEventBus
    from microservice_toolbox.messaging import (
        NatsConfig as toolboxNatsConfig,
        build_nats_config_from_app_config as toolboxBuildNatsConfig,
    )
    nats_cfg = toolboxBuildNatsConfig(
        config,
        default_client_id="python_agent_squad",
        connect_timeout=0.5,
        reconnect_wait=1.0,
        max_reconnects=1,
    )
    if nats_cfg is None:
        addr = config.get_listen_addr("nats")
        nats_cfg = toolboxNatsConfig(
            servers=[f"nats://{addr}"] if addr else [],
            client_id="python_agent_squad",
            subject_prefix="bastien-antigravity",
            connect_timeout=0.5,
            reconnect_wait=1.0,
            max_reconnects=1,
        )
    event_bus = DualSquadEventBus(nats_cfg=nats_cfg, logger=logger)
    loop.run_until_complete(event_bus.connect())
    
    # Store event_bus reference on controller for REST usage
    controller.event_bus = event_bus

    # 3. Start gRPC Squad Control Server with supervised readiness check
    try:
        grpc_srv = loop.run_until_complete(start_grpc_server(controller, host, grpc_port, logger))
        controller.grpc_ready = grpc_srv is not None
    except Exception as grpc_err:
        controller.grpc_ready = False
        logger.error(f"Failed to start gRPC Squad Control server: {grpc_err}")

    # 4. Start Telegram dynamic menu client
    SetupTelegram(config, controller, logger)

    # 4.0.5 Start AutoRepair Incident Healer coordinator (fail-fast on missing/invalid config)
    from src.agents.autorepair import AutoRepairCoordinator
    incident_healer = AutoRepairCoordinator(
        config=config,
        logger=logger,
        pg_pool=controller.pool,
        event_bus=event_bus,
        notif_client=controller.notif_client,
        on_incident_change=controller.refresh_telegram_menu,
    )
    controller.incident_healer = incident_healer
    controller.refresh_telegram_menu()
    healer_task = loop.create_task(incident_healer.start())
    controller.register_background_task(healer_task, name="autorepair_coordinator")

    # 4.1. Start Discord Multi-Agent Squad Chat Client (if configured)
    try:
        from src.clients.discord_client import DiscordClient, HAS_DISCORD
        discord_client = DiscordClient(config=config, logger=logger, controller=controller)
        if HAS_DISCORD and discord_client.token:
            logger.info("🎮 Discord token detected: Launching Discord Client for multi-agent squad chat...")
            discord_task = loop.create_task(discord_client.start_async())
            controller.register_background_task(discord_task, name="discord_client")
        elif not HAS_DISCORD and discord_client.token:
            logger.warning("Discord token provided but 'discord.py' is not installed.")
    except Exception as e:
        logger.warning(f"Failed to initialize Discord client: {e}")

    # 4.5. Start Collaborative Agent Daemons with explicit readiness verification
    try:
        from src.agents.orchestrator import OrchestratorAgent
        from src.agents.developer import DeveloperAgent
        from src.agents.qa import QAAgent
        from src.agents.architect import ArchitectAgent
        from src.agents.codeindexer import CodeIndexerAgent
        from src.agents.docindexer import DocIndexerAgent
        from src.agents.docmaintainer import DocMaintainerAgent
        from src.agents.fleetarchitect import FleetArchitectAgent
        from src.agents.fleetcommander import FleetCommanderAgent
        from src.agents.oracle import OracleAgent
        from src.agents.patternsentinel import PatternSentinelAgent
        from src.agents.prototyper import PrototyperAgent
        from src.agents.purger import PurgerAgent
        from src.agents.sentinel import SentinelAgent
        from src.agents.debloatsentinel import DebloatSentinelAgent
        
        agents = [
            OrchestratorAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            DeveloperAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            QAAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            ArchitectAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            CodeIndexerAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            DocIndexerAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            DocMaintainerAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            FleetArchitectAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            FleetCommanderAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            OracleAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            PatternSentinelAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            PrototyperAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            PurgerAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            SentinelAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
            DebloatSentinelAgent(config=config, logger=logger, pg_pool=controller.pool, event_bus=event_bus),
        ]

        domain_agents = discover_domain_agents(
            bus=event_bus,
            logger=logger,
            central_vault_root=vault_root_path,
            central_workspace_root=pathPath(workspace_root),
            config=config,
            pg_pool=controller.pool,
        )
        agents.extend(domain_agents)

        ready_count = loop.run_until_complete(controller.start_and_supervise_agents(agents))
        logger.info(
            f"Collaborative AI squad: {ready_count}/{len(agents)} agents verified ready and listening."
        )
    except Exception as e:
        logger.warning(f"Failed to start collaborative agents: {e}")

    # 5. Start FastAPI / Uvicorn Server
    server = start_async_server(controller, config, logger, host, port)
    
    # Run server forever
    loop.run_until_complete(server.serve())



# -----------------------------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Bastien-Antigravity AI Squad Command Center")
    parser.add_argument("--client", "-c", type=str, help="Specify the active client on startup.")
    parser.add_argument("--agent", "-a", type=str, help="Specify the active agent persona on startup.")
    args, unknown = parser.parse_known_args()

    if args.client:
        osEnviron["ACTIVE_CLIENT"] = args.client

    if args.agent:
        osEnviron["ACTIVE_AGENT"] = args.agent

    try:
        start_engine()
    except KeyboardInterrupt:
        import sys
        print("\n\n👋 Daemon terminated. Exiting.")
        sysExit(0)
    except Exception as e:
        logger.critical(f"Squad Agent Daemon fatal exception: {e}")
        try:
            import src.bootstrap as bootstrap
            from src.core.controller import CommandController
            ctrl = CommandController(config=bootstrap.config, logger=bootstrap.logger)
            ctrl.dispatch_alert_sync("CRITICAL", f"Squad Agent Daemon crashed: {e}", "squad", "fatal")
        except Exception as alert_err:
            logger.debug(f"SquadAgent : Could not dispatch fatal crash alert: {alert_err}")
        raise



if __name__ == "__main__":
    main()
