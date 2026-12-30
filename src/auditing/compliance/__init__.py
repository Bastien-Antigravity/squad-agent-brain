#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Package exports for modularized ComplianceAuditor rule implementations.

DATA FLOW:
1. Re-exports port SSoT constants and Python import, build manifest, and infrastructure rule modules.

KEY PARAMETERS:
- CANONICAL_PORTS: Canonical port map loaded from native.yaml SSoT.
- EXCLUDED_DIRS: Ignored build and cache directories during recursive audits.
"""

from .infra_rules import (
    audit_dependabot_impl,
    audit_dockerfile_impl,
    audit_dockerenv_prohibited_impl,
    audit_github_workflow_impl,
    audit_relative_source_path_safety_impl,
    audit_tier0_pure_config_impl,
    audit_tier1_distconf_dynamism_impl,
    audit_tier2_flexible_logger_dynamism_impl,
    audit_tier2_toolbox_dynamism_impl,
    audit_tier2_universal_logger_dynamism_impl,
    audit_toolbox_bypass_impl,
    audit_top_level_sys_path_climbing_impl,
    audit_unit_test_isolation_impl,
)
from .manifest_rules import (
    CANONICAL_GO_VERSION,
    audit_cargo_toml_impl,
    audit_cmake_lists_impl,
    audit_go_mod_impl,
    audit_python_manifest_impl,
    fix_go_mod_impl,
    is_external_local_path,
)
from .ports_ssot import (
    CANONICAL_PORTS,
    EXCLUDED_DIRS,
    PLATFORM_EXCLUSIVE_MODULES,
    PLATFORM_EXCLUSIVE_OS_SYMBOLS,
    _FALLBACK_BASE_PORTS,
    load_canonical_ports_from_ssot,
)
from .python_import_rules import (
    audit_cross_os_top_level_imports_impl,
    audit_python_imports_impl,
)
