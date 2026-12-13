#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Unified CLI entry point router for Bastien-Antigravity base ecosystem tools.

DATA FLOW:
1. Imports src.bootstrap to align paths, relaunch in virtualenv, and load configuration.
2. Resolves the requested themed package mapping.
3. Parses the first argument (command) and forwards remaining arguments to the correct module main().

KEY PARAMETERS:
- sys.argv: Command line arguments containing target command and forwarded flags.
"""

import importlib
import sys
import traceback
from pathlib import Path

# Add 08-Squad-Agent root and src/ to sys.path so we can import src.* and lib.*/interfaces.*
_root_dir = str(Path(__file__).resolve().parent)
_src_dir = str(Path(__file__).resolve().parent / "src")
for _p in (_src_dir, _root_dir):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Enforce environment bootstrap & configuration loading
import src.bootstrap as bootstrap

# -----------------------------------------------------------------------------

# Commands map (CLI alias -> themed python module namespace relative to src)
COMMANDS_MAP = {
    "agent-dispatcher": "core.agent_dispatcher",
    "audit-architecture": "auditing.audit_architecture",
    "audit-dead-code": "auditing.audit_dead_code",
    "audit-ports": "auditing.audit_ports",
    "audit-secret-leakage": "auditing.audit_secret_leakage",
    "audit-toolbox": "auditing.audit_toolbox",
    "brain-health-audit": "auditing.brain_health_audit",
    "validate-compliance": "auditing.validate_compliance",
    "fleet-audit": "auditing.fleet_audit",
    "build-inventory": "fleet.build_inventory",
    "fleet-init-update": "fleet.fleet_init_update",
    "fleet-refresh": "fleet.fleet_refresh",
    "hardening-yaml": "auditing.hardening_yaml",
    "init-new-brain": "lifecycle.init_new_brain",
    "joint-audit-purger": "maintenance.joint_audit_purger",
    "maintenance-skill": "maintenance.maintenance_skill",
    "preflight-check": "auditing.preflight_check",
    "close-mission": "fleet.close_mission",
    "convert-agents": "fleet.convert_agents",
    "debloat-audit": "auditing.debloat_audit",
    "ensure-frontmatter": "auditing.ensure_frontmatter",
    "eval-agent": "auditing.eval_agent",
    "fleet-commander": "fleet.fleet_commander",
    "install-git-hooks": "lifecycle.install_git_hooks",
    "knowledge-compressor": "maintenance.knowledge_compressor",
    "mission-help": "core.mission_help",
    "persona-extractor": "extraction.persona_extractor",
    "scaffold-microservice": "lifecycle.scaffold_microservice",
    "scaffold-new-brain": "lifecycle.scaffold_new_brain",
    "destroy-sandbox": "lifecycle.scaffold_new_brain",
    "squad-agent": "core.start_squad",
    "switch-mode": "core.switch_mode",
    "unlock-vault": "lifecycle.unlock_vault",
    "check-coherence": "auditing.check_coherence",
    "map-feats": "fleet.map_feats",
    "fix-feats": "fleet.fix_feats",
    "fleet-version": "fleet.fleet_version",
    "bump-version": "fleet.fleet_version",
    "checkpoint": "fleet.checkpoint",
    "controller": "core.controller",
    "discord-client": "clients.discord_client",
    "format-compliance": "lib.improved_transformer"
}

# -----------------------------------------------------------------------------

def print_usage():
    cmds = "\n".join(f"  - {cmd}" for cmd in sorted(COMMANDS_MAP.keys()))
    bootstrap.logger.info(f"Usage: python3 08-Squad-Agent/main.py <command> [args...]\n\nAvailable commands:\n{cmds}")

# -----------------------------------------------------------------------------

def main():
    if len(sys.argv) < 2:
        print_usage()
        sys.exit(1)
        
    cmd_arg = sys.argv[1].lower()
    
    if cmd_arg not in COMMANDS_MAP:
        bootstrap.logger.error(f"Unknown command: {cmd_arg}")
        print_usage()
        sys.exit(1)
        
    module_path = COMMANDS_MAP[cmd_arg]
    
    # Shift arguments to remove "main.py" and the command name
    sys.argv = [sys.argv[0]] + sys.argv[2:]
    if cmd_arg == "destroy-sandbox" and "--destroy" not in sys.argv:
        sys.argv.append("--destroy")
    
    # Import and run command
    try:
        module = importlib.import_module(f"src.{module_path}")
        module.main()
    except Exception as e:
        bootstrap.logger.error(f"Error running command '{cmd_arg}': {e}\n{traceback.format_exc()}")
        sys.exit(1)

if __name__ == "__main__":
    main()

