#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Package exports for brain scaffolding helpers (port allocation, YAML/repo-control seeding,
and vault/workspace template seeding) extracted from scaffold_new_brain.py.

DATA FLOW:
1. Re-exports port allocation, standalone.yaml/Cargo/Go seeding, and markdown vault seeders.

KEY PARAMETERS:
- __all__: Public helper symbols consumed by src.lifecycle.scaffold_new_brain.
"""

from src.lifecycle.brain_templates.port_allocator import (
    get_allocated_ecosystem_ports,
    is_port_in_use,
    resolve_active_fleet_host,
    resolve_available_ports,
)
from src.lifecycle.brain_templates.vault_seeder import (
    bake_satellite_squad_skills,
    seed_satellite_brain_files,
    seed_workspace_files,
)
from src.lifecycle.brain_templates.yaml_seeder import (
    _build_full_capabilities_yaml,
    _seed_workspace_cargo_config,
    _seed_workspace_go_work,
    create_file,
    create_symlink,
    generate_sandbox_standalone_yaml,
    seed_domain_repo_control,
    seed_sandbox_repo_control,
)

__all__ = [
    "is_port_in_use",
    "resolve_active_fleet_host",
    "get_allocated_ecosystem_ports",
    "resolve_available_ports",
    "create_file",
    "create_symlink",
    "_build_full_capabilities_yaml",
    "generate_sandbox_standalone_yaml",
    "seed_sandbox_repo_control",
    "seed_domain_repo_control",
    "_seed_workspace_cargo_config",
    "_seed_workspace_go_work",
    "seed_workspace_files",
    "seed_satellite_brain_files",
    "bake_satellite_squad_skills",
]
