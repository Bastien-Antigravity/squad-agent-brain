#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Verifies Wave 3 Separation-of-Concerns ring boundaries and backward-compatible
re-export parity across 08-Squad-Agent (interfaces/messaging, memory stores,
inventory builder, compliance rules, fleet git/dependency helpers, and scaffolding).

DATA FLOW:
1. Imports canonical ring modules and legacy compatibility paths side by side.
2. Asserts class identity, unprefixed model naming, and helper delegation parity.

KEY PARAMETERS:
- pytest test functions verifying architectural invariants without external network calls.
"""

from src.auditing.compliance import (
    audit_cargo_toml_impl,
    audit_dockerfile_impl,
    audit_github_workflow_impl,
    audit_go_mod_impl,
    audit_python_imports_impl,
    load_canonical_ports_from_ssot,
)
from src.fleet.build_inventory import InventoryBuilder, MInventoryBuilder
from src.fleet.dependency_sync import (
    collect_upstream_develop_shas,
    find_repo_manifests,
    sync_repo_go_manifests,
    sync_repo_rust_lockfiles,
)
from src.fleet.git_ops import (
    audit_worktree_safety,
    execute_fleet_status_impl,
    execute_fleet_sync_impl,
    execute_vault_sync_impl,
    validate_tag_matches_version,
)
from src.interfaces import (
    DualSquadEventBus as InterfacesDualBus,
    EventDeduplicator as InterfacesDeduplicator,
    LocalEventBus as InterfacesLocalBus,
    SquadEventBus as InterfacesEventBus,
    normalize_topic as interfaces_normalize_topic,
)
from src.interfaces.event_bus import SquadEventBus, normalize_topic
from src.lib.memory import (
    DualLayerMemoryStore as CompatDualLayerMemoryStore,
    PostgresMemoryStore as CompatPostgresMemoryStore,
    RAGMemoryStore as CompatRAGMemoryStore,
    ShortTermMemory as CompatShortTermMemory,
)
from src.lifecycle.brain_templates import (
    create_file as templates_create_file,
    create_symlink as templates_create_symlink,
    generate_sandbox_standalone_yaml as templates_generate_yaml,
    get_allocated_ecosystem_ports as templates_get_ports,
    resolve_available_ports as templates_resolve_ports,
)
from src.lifecycle.scaffold_new_brain import (
    create_file,
    create_symlink,
    generate_sandbox_standalone_yaml,
    get_allocated_ecosystem_ports,
    resolve_available_ports,
)
from src.lifecycle.scaffolder import common as scaffolder_common
from src.lifecycle.scaffolder.mfe_bdd_templates import generate_bdd_spec_impl, generate_openmfe_component_js
from src.lifecycle.scaffolder.workspace_wiring import register_sandbox_service, resolve_workspace_root
from src.memory import DualLayerMemoryStore, PostgresMemoryStore, RAGMemoryStore, ShortTermMemory
from src.messaging import DualSquadEventBus, EventDeduplicator, LocalEventBus

# -----------------------------------------------------------------------------------------------


def test_event_bus_ring_separation_and_compat_reexports() -> None:
    """Interfaces ring holds abstract contract; messaging ring holds concrete event buses."""
    assert InterfacesEventBus is SquadEventBus
    assert interfaces_normalize_topic is normalize_topic
    assert InterfacesDeduplicator is EventDeduplicator
    assert InterfacesLocalBus is LocalEventBus
    assert InterfacesDualBus is DualSquadEventBus
    assert issubclass(LocalEventBus, SquadEventBus)
    assert issubclass(DualSquadEventBus, SquadEventBus)
    assert normalize_topic("antigravity.squad.chat") == "bastien-antigravity.squad.chat"
    assert normalize_topic("custom.topic") == "custom.topic"


# -----------------------------------------------------------------------------------------------


def test_memory_ring_single_class_stores_and_compat_reexports() -> None:
    """Single-class stores under src/memory/ remain identically re-exported from src/lib/memory.py."""
    assert CompatShortTermMemory is ShortTermMemory
    assert CompatPostgresMemoryStore is PostgresMemoryStore
    assert CompatRAGMemoryStore is RAGMemoryStore
    assert CompatDualLayerMemoryStore is DualLayerMemoryStore
    assert ShortTermMemory.__module__ == "src.memory.short_term"
    assert PostgresMemoryStore.__module__ == "src.memory.postgres_store"
    assert RAGMemoryStore.__module__ == "src.memory.rag_store"
    assert DualLayerMemoryStore.__module__ == "src.memory.dual_store"


# -----------------------------------------------------------------------------------------------


def test_inventory_builder_unprefixed_and_compat_alias() -> None:
    """InventoryBuilder uses idiomatic unprefixed naming with MInventoryBuilder alias preserved."""
    assert InventoryBuilder.__name__ == "InventoryBuilder"
    assert MInventoryBuilder is InventoryBuilder


# -----------------------------------------------------------------------------------------------


def test_compliance_fleet_and_lifecycle_decomposition_parity() -> None:
    """Extracted compliance, fleet, and lifecycle helper modules are wired and re-exported cleanly."""
    assert callable(load_canonical_ports_from_ssot)
    assert callable(audit_python_imports_impl)
    assert callable(audit_go_mod_impl)
    assert callable(audit_cargo_toml_impl)
    assert callable(audit_dockerfile_impl)
    assert callable(audit_github_workflow_impl)

    assert callable(collect_upstream_develop_shas)
    assert callable(find_repo_manifests)
    assert callable(sync_repo_go_manifests)
    assert callable(sync_repo_rust_lockfiles)
    assert callable(audit_worktree_safety)
    assert callable(execute_fleet_status_impl)
    assert callable(execute_fleet_sync_impl)
    assert callable(execute_vault_sync_impl)
    assert callable(validate_tag_matches_version)

    assert create_file is templates_create_file
    assert create_symlink is templates_create_symlink
    assert generate_sandbox_standalone_yaml is templates_generate_yaml
    assert get_allocated_ecosystem_ports is templates_get_ports
    assert resolve_available_ports is templates_resolve_ports

    assert scaffolder_common.register_sandbox_service is register_sandbox_service
    assert scaffolder_common.resolve_workspace_root is resolve_workspace_root
    assert scaffolder_common.generate_openmfe_component_js is generate_openmfe_component_js
    assert callable(generate_bdd_spec_impl)
