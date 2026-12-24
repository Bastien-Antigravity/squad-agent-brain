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

    # -----------------------------------------------------------------------------------------------

    def test_sync_deps_includes_repositories_excluded_from_compliance(self) -> None:
        """Compliance exclusions must not skip dependency synchronization."""
        repo_dir = self.tmp_dir / "sample-svc"
        (repo_dir / ".git").mkdir(parents=True)
        commander = FleetCommander(str(self.tmp_dir), dry_run=True, target_repo="sample-svc")
        commander.excluded_repos.add("sample-svc")

        with patch.object(commander, "_collect_upstream_develop_shas", return_value={}), \
             patch.object(commander, "sync_repo_dependencies", return_value=True) as sync_dependencies:
            failures = commander.execute_sync_deps()

        self.assertEqual(failures, 0)
        sync_dependencies.assert_called_once_with(
            repo_path=repo_dir,
            repo_name="sample-svc",
            upstream_shas={},
        )

    # -----------------------------------------------------------------------------------------------

    def test_fleet_push_syncs_dependencies_for_compliance_excluded_repository(self) -> None:
        """Excluded repositories still run the dependency/build gate before push."""
        repo_dir = self.tmp_dir / "sample-svc"
        (repo_dir / ".git").mkdir(parents=True)
        commander = FleetCommander(str(self.tmp_dir), dry_run=True, target_repo="sample-svc")
        commander.excluded_repos.add("sample-svc")
        commands = []

        def fake_run(cmd, cwd, env=None):
            commands.append(cmd)
            if cmd == ["git", "--version"]:
                return "git version 2.45.0", None
            if cmd == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
                return "develop", None
            return "", None

        with patch.object(commander, "_collect_upstream_develop_shas", return_value={}), \
             patch.object(commander, "_run_command", side_effect=fake_run), \
             patch.object(commander, "sync_repo_dependencies", return_value=False) as sync_dependencies:
            failures = commander.execute_fleet_push()

        self.assertEqual(failures, 1)
        sync_dependencies.assert_called_once_with(
            repo_path=repo_dir,
            repo_name="sample-svc",
            upstream_shas={},
        )
        self.assertNotIn(["git", "push", "origin", "develop"], commands)

    # -----------------------------------------------------------------------------------------------

    def test_rebase_fallback_resyncs_dependencies_for_compliance_excluded_repository(self) -> None:
        """A rebase must rerun dependency verification even when compliance audits are excluded."""
        repo_dir = self.tmp_dir / "sample-svc"
        repo_dir.mkdir()
        commander = FleetCommander(str(self.tmp_dir), dry_run=False, target_repo="sample-svc")
        commander.excluded_repos.add("sample-svc")
        push_attempts = 0

        def fake_run(cmd, cwd, env=None):
            nonlocal push_attempts
            if cmd == ["git", "push", "origin", "develop"]:
                push_attempts += 1
                if push_attempts == 1:
                    return "", "! [rejected] develop -> develop (non-fast-forward)"
            return "", None

        with patch.object(commander, "_run_command", side_effect=fake_run), \
             patch.object(commander, "_collect_upstream_develop_shas", return_value={}), \
             patch.object(commander, "sync_repo_dependencies", return_value=True) as sync_dependencies:
            pushed = commander._push_with_rebase_fallback(
                repo_path=repo_dir,
                name="sample-svc",
                branch="develop",
            )

        self.assertTrue(pushed)
        sync_dependencies.assert_called_once_with(
            repo_path=repo_dir,
            repo_name="sample-svc",
            upstream_shas={},
        )

    # -----------------------------------------------------------------------------------------------

    def test_parent_vault_sorts_after_all_submodules_and_before_sandbox(self) -> None:
        """obsidian-brain must sort after all Tier 3 submodules (even z-prefixed) and before sandbox-testing."""
        shuffled = [
            "sandbox-testing",
            "obsidian-brain",
            "obsidian-brain/z-future-module",
            "obsidian-brain/08-Squad-Agent",
            "web-interface",
        ]
        ordered = self.commander._sort_repos_topologically(repos=shuffled)
        names = [Path(r).name for r in ordered]
        self.assertLess(names.index("08-Squad-Agent"), names.index("obsidian-brain"))
        self.assertLess(names.index("z-future-module"), names.index("obsidian-brain"))
        self.assertLess(names.index("web-interface"), names.index("obsidian-brain"))
        self.assertLess(names.index("obsidian-brain"), names.index("sandbox-testing"))

    # -----------------------------------------------------------------------------------------------

    def test_active_workspace_expansion_includes_vault_submodules(self) -> None:
        """When obsidian-brain is in active workspaces, registered obsidian-brain/* submodules are included."""
        matched = self.commander._match_active_repos(active_names={"obsidian-brain", "safe-socket"})
        self.assertIn("safe-socket", matched)
        self.assertIn("obsidian-brain", matched)
        self.assertIn("obsidian-brain/08-Squad-Agent", matched)
        self.assertIn("obsidian-brain/09-RAG-Engine", matched)

    # -----------------------------------------------------------------------------------------------

    def test_sovereignty_vault_root_and_code_block_placeholders(self) -> None:
        """Sovereignty resolves obsidian-brain as vault_root, validates quick-overview on 08-Squad-Agent, and ignores backticked {{end}}."""
        from src.lib.sovereignty import Sovereignty

        engine = Sovereignty(workspace_root=self.tmp_dir)
        self.assertEqual(engine.vault_root.name, "obsidian-brain")

        squad_mock = self.tmp_dir / "08-Squad-Agent"
        qo = squad_mock / "quick-overview"
        qo.mkdir(parents=True)
        for fn in ("Architecture-Overview.md", "Features-Behavior.md", "Testing-Playbook.md", "General-Misc.md"):
            (qo / fn).write_text("# Doc\n", encoding="utf-8")
        self.assertTrue(engine.validate_isolation_zone(squad_mock, "08-Squad-Agent"))

        engine.errors.clear()
        engine.validate_placeholders("Suppressed header via `{{define \"h\"}}{{end}}`.\n```go\n{{end}}\n```\n", "AI-Session-State.md")
        self.assertEqual(engine.errors, [])

        engine.validate_placeholders("Unresolved {{microservice}} in prose.", "AI-Init.md")
        self.assertEqual(len(engine.errors), 1)
        self.assertIn("{{microservice}}", engine.errors[0])

    # -----------------------------------------------------------------------------------------------

    def test_worktree_safety_pem_block_detection_and_dry_run_pending_upstream(self) -> None:
        """audit_worktree_safety blocks real PEM private keys without flagging scanner/mock code, and dry-run defers build on unpushed upstream."""
        from src.fleet.git_ops import audit_worktree_safety

        # 1. Scanner source itself and short mock string literals must pass
        squad_root = SQUAD_AGENT_DIR
        self.assertTrue(
            audit_worktree_safety(
                commander=self.commander,
                repo_path=squad_root,
                repo_name="08-Squad-Agent",
                status_out=" M src/fleet/git_ops.py\n",
            )
        )

        mock_repo = self.tmp_dir / "pem_check"
        mock_repo.mkdir(parents=True)
        (mock_repo / "mock.js").write_text(
            "const k = '-----BEGIN RSA " + "PRIVATE KEY-----\\nPRIV\\n-----END RSA " + "PRIVATE KEY-----';\n",
            encoding="utf-8",
        )
        self.assertTrue(
            audit_worktree_safety(
                commander=self.commander,
                repo_path=mock_repo,
                repo_name="pem_check",
                status_out="?? mock.js\n",
            )
        )

        # 2. A real multi-line PEM private key block MUST be blocked
        pem_body = "MIIEpAIBAAKCAQEA" + ("A" * 80) + "\n"
        (mock_repo / "leaked.txt").write_text(
            "-----BEGIN RSA " + "PRIVATE KEY-----\n" + pem_body + "-----END RSA " + "PRIVATE KEY-----\n",
            encoding="utf-8",
        )
        self.assertFalse(
            audit_worktree_safety(
                commander=self.commander,
                repo_path=mock_repo,
                repo_name="pem_check",
                status_out="?? leaked.txt\n",
            )
        )

        # 3. Fleet dry-run defers GOWORK=off build when upstream library has unpushed local changes
        dc_dir = self.tmp_dir / "distributed-config"
        dc_dir.mkdir(parents=True)
        same_sha = "2a4f4de20a0f2a4f4de20a0f2a4f4de20a0f2a4f"
        (dc_dir / "go.mod").write_text(
            "module github.com/Bastien-Antigravity/distributed-config\n\n"
            "go 1.25.4\n\n"
            f"require github.com/Bastien-Antigravity/safe-socket v0.0.2-0.20261123230542-{same_sha[:12]}\n",
            encoding="utf-8",
        )
        steps = []
        with patch.object(self.commander, "_step", side_effect=lambda r, a: steps.append((r, a))), \
             patch.object(self.commander, "_run_command", side_effect=AssertionError("go build must be deferred")):
            ok = self.commander._sync_repo_go_manifests(
                repo_path=dc_dir,
                repo_name="distributed-config",
                upstream_shas={"safe-socket": (same_sha, same_sha, True)},
            )
        self.assertTrue(ok)
        self.assertTrue(any("pending safe-socket push" in action for _, action in steps))
        self.assertTrue(any("Standalone GOWORK=off build deferred" in action for _, action in steps))

    # -----------------------------------------------------------------------------------------------

    def test_ahead_commit_push_and_rebase_fallback_with_clean_abort(self) -> None:
        """execute_fleet_push pushes unpushed local commits, rebases on fetch-first rejection, and aborts cleanly on conflict."""
        repo_dir = self.tmp_dir / "sample-svc"
        (repo_dir / ".git").mkdir(parents=True)

        live_cmd = FleetCommander(str(self.tmp_dir), dry_run=False, target_repo="sample-svc", skip_dep_sync=True)
        live_cmd.excluded_repos.add("sample-svc")

        calls = []

        def fake_run(cmd, cwd, env=None):
            calls.append(list(cmd) if isinstance(cmd, list) else cmd)
            if cmd == ["git", "--version"]:
                return "git version 2.45.0", None
            if cmd == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
                return "develop", None
            if cmd == ["git", "status", "--porcelain"]:
                return "", None
            if cmd == ["git", "rev-parse", "HEAD"]:
                return "1111111111111111111111111111111111111111", None
            if cmd == ["git", "rev-parse", "origin/develop"]:
                return "0000000000000000000000000000000000000000", None
            if cmd == ["git", "push", "origin", "develop"]:
                push_attempts = sum(1 for c in calls if c == ["git", "push", "origin", "develop"])
                if push_attempts == 1:
                    return "", "! [rejected] develop -> develop (fetch first)"
                return "", None
            if cmd == ["git", "pull", "--rebase", "origin", "develop"]:
                return "Successfully rebased", None
            return "", None

        with patch.object(live_cmd, "_run_command", side_effect=fake_run), \
             patch.object(live_cmd, "_collect_upstream_develop_shas", return_value={}):
            failures = live_cmd.execute_fleet_push()

        self.assertEqual(failures, 0)
        self.assertEqual(calls.count(["git", "push", "origin", "develop"]), 2)
        self.assertIn(["git", "pull", "--rebase", "origin", "develop"], calls)

        # Verify rebase conflict triggers git rebase --abort and returns False cleanly
        abort_calls = []

        def fake_conflict(cmd, cwd, env=None):
            abort_calls.append(list(cmd))
            if cmd == ["git", "push", "origin", "develop"]:
                return "", "! [rejected] develop -> develop (non-fast-forward)"
            if cmd == ["git", "pull", "--rebase", "origin", "develop"]:
                return "", "CONFLICT (content): Merge conflict in foo.py"
            return "", None

        with patch.object(live_cmd, "_run_command", side_effect=fake_conflict):
            ok = live_cmd._push_with_rebase_fallback(
                repo_path=repo_dir,
                name="sample-svc",
                branch="develop",
            )

        self.assertFalse(ok)
        self.assertIn(["git", "rebase", "--abort"], abort_calls)

    # -----------------------------------------------------------------------------------------------

    def test_dynamic_workspace_manifest_scc_tiers(self) -> None:
        """Tarjan SCC topology resolves Tier-2 Go library cycles deterministically across real workspace manifests."""
        workspace_root = SQUAD_AGENT_DIR.parent.parent
        if not (workspace_root / "go.work").is_file():
            self.skipTest("Standalone single-repo CI checkout without sibling workspace")

        live_cmd = FleetCommander(str(workspace_root), dry_run=True, is_fleet=True)
        tiers = live_cmd.topological_tiers

        self.assertEqual(tiers["05-Fleet-Operation"], 0)
        self.assertEqual(tiers["safe-socket"], 0)
        self.assertEqual(tiers["distributed-config"], 1)
        self.assertEqual(tiers["flexible-logger"], 2)
        self.assertEqual(tiers["universal-logger"], 2)
        self.assertEqual(tiers["microservice-toolbox"], 2)
        self.assertEqual(tiers["config-server"], 3)
        self.assertEqual(tiers["log-server"], 3)
        self.assertEqual(tiers["08-Squad-Agent"], 3)
        self.assertEqual(tiers["obsidian-brain"], 3)
        self.assertEqual(tiers["sandbox-testing"], 4)

    # -----------------------------------------------------------------------------------------------

    def test_github_metadata_extraction_and_rest_api_sync(self) -> None:
        """Native GitHub REST API metadata sync extracts README frontmatter/summary and updates description+topics without gh CLI."""
        import os
        from src.fleet.github_sync import execute_github_sync_impl, extract_repo_github_metadata

        repo_dir = self.tmp_dir / "sample-lib"
        repo_dir.mkdir(parents=True)
        (repo_dir / "README.md").write_text(
            "---\n"
            "language: Go\n"
            "type: Infrastructure Library\n"
            "tags:\n"
            "  - Core/Networking\n"
            "  - mTLS\n"
            "---\n"
            "# Sample Lib\n\n"
            "High-throughput **framed** transport for [Bastien](https://example.com) services.\n",
            encoding="utf-8",
        )

        desc, topics = extract_repo_github_metadata(
            repo_path=repo_dir,
            repo_name="sample-lib",
            repo_type="library",
        )
        self.assertEqual(desc, "High-throughput framed transport for Bastien services.")
        self.assertIn("bastien-antigravity", topics)
        self.assertIn("library", topics)
        self.assertIn("go", topics)
        self.assertIn("networking", topics)
        self.assertIn("mtls", topics)

        live_cmd = FleetCommander(str(self.tmp_dir), dry_run=False, target_repo="sample-lib")
        live_cmd.repos = ["sample-lib"]
        calls = []

        def fake_api_req(*, method: str, url: str, token: str, payload: dict):
            calls.append((method, url, token, payload))
            return None

        with patch.dict(os.environ, {"GITHUB_TOKEN": "test-token", "FLEET_ACCESS_TOKEN": ""}, clear=False), \
             patch("src.fleet.github_sync.shutilWhich", return_value=None), \
             patch("src.fleet.github_sync._github_api_request", side_effect=fake_api_req):
            failures = execute_github_sync_impl(
                commander=live_cmd,
                repo_remotes={"sample-lib": "https://github.com/Bastien-Antigravity/sample-lib.git"},
                repo_types={"sample-lib": "library"},
            )

        self.assertEqual(failures, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "PATCH")
        self.assertEqual(calls[0][1], "https://api.github.com/repos/Bastien-Antigravity/sample-lib")
        self.assertEqual(calls[0][3], {"description": desc})
        self.assertEqual(calls[1][0], "PUT")
        self.assertEqual(calls[1][1], "https://api.github.com/repos/Bastien-Antigravity/sample-lib/topics")
        self.assertEqual(calls[1][3], {"names": topics})

    # -----------------------------------------------------------------------------------------------

    def test_workspace_lock_rejects_concurrent_holder(self) -> None:
        """FleetWorkspaceLock blocks concurrent mutating sessions and releases cleanly on exit."""
        from src.fleet.workspace_lock import FleetWorkspaceLock

        with FleetWorkspaceLock(workspace_root=self.tmp_dir, action="push") as active_lock:
            self.assertTrue(active_lock.lock_path.exists())
            with self.assertRaises(RuntimeError) as ctx:
                with FleetWorkspaceLock(workspace_root=self.tmp_dir, action="sync-deps"):
                    self.fail("Expected concurrent FleetWorkspaceLock acquisition to fail fast")
            self.assertIn("push", str(ctx.exception))
            self.assertIn("sync-deps", str(ctx.exception))

        # After first lock exits, re-acquiring succeeds immediately
        with FleetWorkspaceLock(workspace_root=self.tmp_dir, action="sync-deps") as second_lock:
            self.assertTrue(second_lock.lock_path.exists())
        self.assertFalse((self.tmp_dir / ".fleet-commander.lock").exists())

    # -----------------------------------------------------------------------------------------------

    def test_execute_fleet_push_staged_only_ignores_unstaged_files(self) -> None:
        """execute_fleet_push(staged_only=True) commits only staged index files without running 'git add .'."""
        import subprocess

        remote_dir = self.tmp_dir / "remote.git"
        repo_dir = self.tmp_dir / "staged-svc"
        subprocess.run(["git", "init", "--bare", "-b", "develop", str(remote_dir)], check=True, capture_output=True)
        subprocess.run(["git", "init", "-b", "develop", str(repo_dir)], check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "ci@bastien.local"], cwd=str(repo_dir), check=True)
        subprocess.run(["git", "config", "user.name", "Bastien CI"], cwd=str(repo_dir), check=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote_dir)], cwd=str(repo_dir), check=True)

        (repo_dir / "base.txt").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "add", "base.txt"], cwd=str(repo_dir), check=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=str(repo_dir), check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "develop"], cwd=str(repo_dir), check=True, capture_output=True)

        # Stage only staged.txt; leave unstaged.txt untracked/unstaged in the working tree
        (repo_dir / "staged.txt").write_text("ready\n", encoding="utf-8")
        (repo_dir / "unstaged.txt").write_text("wip\n", encoding="utf-8")
        subprocess.run(["git", "add", "staged.txt"], cwd=str(repo_dir), check=True)

        commander = FleetCommander(
            str(self.tmp_dir),
            dry_run=False,
            target_repo="staged-svc",
            commit_msg="feat(test): commit staged only",
            skip_dep_sync=True,
            staged_only=True,
        )
        commander.excluded_repos.add("staged-svc")

        failures = commander.execute_fleet_push()
        self.assertEqual(failures, 0)

        committed_files = subprocess.run(
            ["git", "show", "--name-only", "--pretty=format:", "HEAD"],
            cwd=str(repo_dir),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        self.assertIn("staged.txt", committed_files)
        self.assertNotIn("unstaged.txt", committed_files)

        remaining_status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(repo_dir),
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        self.assertIn("?? unstaged.txt", remaining_status)

    # -----------------------------------------------------------------------------------------------

    def test_run_command_injects_github_extraheader_without_terminal_prompt(self) -> None:
        """FleetCommander._run_command configures GIT_TERMINAL_PROMPT=0 and GitHub basic auth header natively from AppConfig/env."""
        import base64
        import os

        captured = {}

        class _FakeResult:
            stdout = "ok\n"

        def _fake_subprocess_run(cmd_list, **kwargs):
            captured["cmd"] = list(cmd_list)
            captured["env"] = dict(kwargs.get("env", {}))
            return _FakeResult()

        class _FakeConfig:
            def get_capability(self, name):
                if name == "squad_agent":
                    return {"github": {"user": "ENC(enc-user)", "token": "ENC(enc-tok)"}}
                return {}

            def decrypt_secret(self, raw):
                if raw == "ENC(enc-user)":
                    return "Bastien-Antigravity"
                if raw == "ENC(enc-tok)":
                    return "dummy-test-token-value"
                return raw

        cmdr = FleetCommander(str(self.tmp_dir), config=_FakeConfig(), dry_run=True, target_repo="sample-svc")

        clean_env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_USER", "GH_USER", "GITHUB_TOKEN", "GH_TOKEN", "GHCR_TOKEN")}
        with patch.dict("src.fleet.github_sync.osEnviron", clean_env, clear=True), \
             patch("src.fleet.fleet_commander.subprocessRun", side_effect=_fake_subprocess_run):
            out, err = cmdr._run_command(["git", "push", "origin", "develop"], str(self.tmp_dir))

        self.assertEqual(out, "ok")
        self.assertIsNone(err)
        self.assertEqual(captured["env"].get("GIT_TERMINAL_PROMPT"), "0")
        expected_b64 = base64.b64encode(b"Bastien-Antigravity:dummy-test-token-value").decode("ascii")
        self.assertEqual(
            captured["cmd"],
            [
                "git",
                "-c",
                f"http.https://github.com/.extraheader=AUTHORIZATION: basic {expected_b64}",
                "push",
                "origin",
                "develop",
            ],
        )

        captured.clear()
        with patch.dict("src.fleet.github_sync.osEnviron", clean_env, clear=True), \
             patch("src.fleet.fleet_commander.subprocessRun", side_effect=_fake_subprocess_run):
            go_out, go_err = cmdr._run_command(
                ["go", "get", "github.com/Bastien-Antigravity/web-interface@abc123"],
                str(self.tmp_dir),
            )

        self.assertEqual(go_out, "ok")
        self.assertIsNone(go_err)
        self.assertEqual(captured["env"].get("GIT_CONFIG_COUNT"), "1")
        self.assertEqual(captured["env"].get("GIT_CONFIG_KEY_0"), "http.https://github.com/.extraheader")
        self.assertEqual(captured["env"].get("GIT_CONFIG_VALUE_0"), f"AUTHORIZATION: basic {expected_b64}")
