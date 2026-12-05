#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Unit tests for FleetCommander topological tier ordering, unpushed upstream library guards,
and stale go.mod / Cargo.lock pin detection.

DATA FLOW:
1. Instantiates FleetCommander in temporary mock workspaces without hitting GitHub or pushing.
2. Asserts topological tier sorting (Tier 0 -> Tier 4).
3. Asserts single-repo unpushed upstream blocking and stale manifest detection in dry-run mode.

KEY PARAMETERS:
- None (Test suite).
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SQUAD_AGENT_DIR = Path(__file__).resolve().parent.parent
for _p in (str(SQUAD_AGENT_DIR), str(SQUAD_AGENT_DIR / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from src.fleet.fleet_commander import FleetCommander, TOPOLOGICAL_TIERS


# -----------------------------------------------------------------------------------------------

class TestFleetCommanderTopology(unittest.TestCase):
    """Verifies topological tier ordering and Option A lockfile synchronization guards."""

    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="fc_topo_"))
        self.commander = FleetCommander(str(self.tmp_dir), dry_run=True, is_fleet=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # -----------------------------------------------------------------------------------------------

    def test_topological_tier_ordering(self) -> None:
        """Libraries and central workflows must precede microservices and sandbox-testing."""
        shuffled = [
            "sandbox-testing",
            "config-server",
            "obsidian-brain/09-RAG-Engine",
            "microservice-toolbox",
            "distributed-config",
            "safe-socket",
            "obsidian-brain/05-Fleet-Operation",
            "log-server",
            "flexible-logger",
            "universal-logger",
            "obsidian-brain/08-Squad-Agent",
        ]
        ordered = self.commander._sort_repos_topologically(repos=shuffled)
        names = [Path(r).name for r in ordered]

        self.assertLess(names.index("05-Fleet-Operation"), names.index("distributed-config"))
        self.assertLess(names.index("safe-socket"), names.index("distributed-config"))
        self.assertLess(names.index("distributed-config"), names.index("microservice-toolbox"))
        self.assertLess(names.index("flexible-logger"), names.index("config-server"))
        self.assertLess(names.index("universal-logger"), names.index("config-server"))
        self.assertLess(names.index("microservice-toolbox"), names.index("log-server"))
        self.assertLess(names.index("config-server"), names.index("sandbox-testing"))
        self.assertLess(names.index("09-RAG-Engine"), names.index("sandbox-testing"))
        self.assertEqual(names[-1], "sandbox-testing")
        self.assertEqual(TOPOLOGICAL_TIERS["05-Fleet-Operation"], 0)

    # -----------------------------------------------------------------------------------------------

    def test_single_repo_push_blocks_when_upstream_lib_has_unpushed_commits(self) -> None:
        """Single-repo mode must reject pushing a consumer when its upstream library has unpushed commits."""
        svc_dir = self.tmp_dir / "config-server"
        svc_dir.mkdir(parents=True)
        (svc_dir / "go.mod").write_text(
            "module github.com/Bastien-Antigravity/config-server\n\n"
            "go 1.25.4\n\n"
            "require github.com/Bastien-Antigravity/safe-socket v0.0.2-0.20261123230542-2a4f4de20a0f\n",
            encoding="utf-8",
        )
        single_cmd = FleetCommander(str(self.tmp_dir), dry_run=True, target_repo="config-server")
        upstream = {
            "safe-socket": ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "2a4f4de20a0f2a4f4de20a0f2a4f4de20a0f2a4f", True),
        }
        ok = single_cmd._sync_repo_go_manifests(
            repo_path=svc_dir,
            repo_name="config-server",
            upstream_shas=upstream,
        )
        self.assertFalse(ok)

    # -----------------------------------------------------------------------------------------------

    def test_stale_go_mod_and_cargo_lock_detection_in_dry_run(self) -> None:
        """Dry-run dependency sync detects stale Go pseudo-versions and Cargo.lock SHAs without mutating files."""
        svc_dir = self.tmp_dir / "log-server"
        svc_dir.mkdir(parents=True)
        (svc_dir / "go.mod").write_text(
            "module github.com/Bastien-Antigravity/log-server\n\n"
            "go 1.25.4\n\n"
            "require github.com/Bastien-Antigravity/microservice-toolbox v0.0.2-0.20261124065922-5ac029d74c96\n",
            encoding="utf-8",
        )
        (svc_dir / "Cargo.lock").write_text(
            '[[package]]\nname = "microservice-toolbox"\nversion = "0.0.1"\n'
            'source = "git+https://github.com/Bastien-Antigravity/microservice-toolbox.git?branch=develop#70a06666cfa88bb2f102ec02a2ed35788547c3bf"\n',
            encoding="utf-8",
        )

        new_sha = "a004ca0aad62a004ca0aad62a004ca0aad62a004"
        upstream = {
            "microservice-toolbox": (new_sha, new_sha, False),
        }
        steps = []
        with patch.object(self.commander, "_step", side_effect=lambda r, a: steps.append((r, a))):
            go_ok = self.commander._sync_repo_go_manifests(
                repo_path=svc_dir,
                repo_name="log-server",
                upstream_shas=upstream,
            )
            rust_ok = self.commander._sync_repo_rust_lockfiles(
                repo_path=svc_dir,
                repo_name="log-server",
                upstream_shas=upstream,
            )

        self.assertTrue(go_ok)
        self.assertTrue(rust_ok)
        self.assertTrue(any("Would bump" in action and "a004ca0aad62" in action for _, action in steps))
        self.assertTrue(any("Would update" in action and "a004ca0aad62" in action for _, action in steps))
