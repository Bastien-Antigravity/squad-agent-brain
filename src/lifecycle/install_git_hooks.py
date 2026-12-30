#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Installs fleet-wide pre-commit, pre-push (with Raw-Push Guard), and vault post-commit/post-merge
Git hooks across obsidian-brain and all repositories listed in inventory.json.

DATA FLOW:
1. Bootstraps microservice environment via bootstrap_microservice.
2. Resolves target repositories (--fleet default, --vault-only, or --repo <name_or_path>).
3. Resolves each repository's Git hooks directory via `git rev-parse --git-path hooks`.
4. Writes executable POSIX hook scripts invoking strict staged compliance, staged secret scanning,
   and FleetCommander raw-push governance enforcement.

KEY PARAMETERS:
- --fleet: Install hooks across obsidian-brain and all repositories in inventory.json (default).
- --vault-only: Install hooks strictly inside obsidian-brain.
- --repo: Install hooks for a single repository name or path.
"""

from argparse import ArgumentParser as argArgumentParser
from json import loads as jsonLoads
from os import chmod as osChmod, replace as osReplace, stat as osStat
from os.path import join as osPathJoin
from pathlib import Path as pathPath
from stat import S_IEXEC as statSIexec
from subprocess import run as subprocessRun
from sys import exit as sysExit
from typing import Dict as typeDict, List as typeList, Optional as typeOptional

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice

toolboxBootstrapMicroservice(__file__, app_name="squad_agent_install_git_hooks")

from lib.orchestration_lib import resolve_vault_and_workspace

# -----------------------------------------------------------------------------------------------

_HOOK_MARKER = "# [BASTIEN-FLEET-HOOK]"
_LEGACY_BASTIEN_SIGNATURES = (
    "Bastien-Antigravity governance",
    "validate-compliance --staged",
    "persona-extractor --daemon",
    "Running pre-commit Compliance & Staged Secret Gate",
    "Direct 'git push' is blocked by Bastien-Antigravity governance",
)

_LOCAL_HOOK_CHAIN_SNIPPET = """
LOCAL_HOOK="$0.local"
if [ -x "$LOCAL_HOOK" ]; then
    "$LOCAL_HOOK" "$@" || exit $?
fi
""".strip()

_RESOLVE_SQUAD_SNIPPET = """
REPO_TOP="$(git rev-parse --show-toplevel 2>/dev/null)"
[ -n "$REPO_TOP" ] || REPO_TOP="$(pwd)"
cd "$REPO_TOP" || exit 1

SQUAD_MAIN=""
if [ -f "$REPO_TOP/main.py" ] && [ -f "$REPO_TOP/src/auditing/validate_compliance.py" ]; then
    SQUAD_MAIN="$REPO_TOP/main.py"
fi
if [ -z "$SQUAD_MAIN" ]; then
    for candidate in \\
        "$REPO_TOP/08-Squad-Agent/main.py" \\
        "$REPO_TOP/../obsidian-brain/08-Squad-Agent/main.py" \\
        "$REPO_TOP/../08-Squad-Agent/main.py" \\
        "$REPO_TOP/../../obsidian-brain/08-Squad-Agent/main.py"; do
        if [ -f "$candidate" ]; then
            SQUAD_MAIN="$candidate"
            break
        fi
    done
fi

SQUAD_DIR=""
PY_BIN=""
if [ -n "$SQUAD_MAIN" ]; then
    SQUAD_DIR="$(dirname "$SQUAD_MAIN")"
    if [ -f "$SQUAD_DIR/.venv/Scripts/python.exe" ]; then
        PY_BIN="$SQUAD_DIR/.venv/Scripts/python.exe"
    elif [ -f "$SQUAD_DIR/.venv/bin/python" ]; then
        PY_BIN="$SQUAD_DIR/.venv/bin/python"
    elif [ -f "$SQUAD_DIR/.venv/bin/python3" ]; then
        PY_BIN="$SQUAD_DIR/.venv/bin/python3"
    fi
fi
""".strip()

# -----------------------------------------------------------------------------------------------


def resolve_git_hooks_dir(*, repo_root: pathPath) -> pathPath:
    """Resolves the Git hooks directory using git rev-parse (handles submodules and worktrees)."""
    res = subprocessRun(
        ["git", "rev-parse", "--git-path", "hooks"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode == 0 and res.stdout.strip():
        cand = pathPath(res.stdout.strip())
        return cand if cand.is_absolute() else (repo_root / cand).resolve()
    return (repo_root / ".git" / "hooks").resolve()


# -----------------------------------------------------------------------------------------------


def build_hooks_map(*, is_vault_repo: bool) -> typeDict[str, str]:
    """Constructs POSIX hook script contents for either obsidian-brain or a microservice repository."""
    frontmatter_step = ""
    if is_vault_repo:
        frontmatter_step = """
if [ -n "$SQUAD_MAIN" ]; then
    "$PY_BIN" "$SQUAD_MAIN" ensure-frontmatter --check || exit 1
fi
""".rstrip()

    pre_commit_content = f"""#!/bin/sh
{_HOOK_MARKER}
{_RESOLVE_SQUAD_SNIPPET}
{_LOCAL_HOOK_CHAIN_SNIPPET}

echo "🔍 Running pre-commit Compliance & Staged Secret Gate..."
if [ -z "$SQUAD_MAIN" ]; then
    if [ "${{BASTIEN_ALLOW_STANDALONE_COMMIT:-0}}" = "1" ]; then
        echo "⚠️ Bastien governance engine (08-Squad-Agent/main.py) not found; proceeding due to BASTIEN_ALLOW_STANDALONE_COMMIT=1." >&2
        exit 0
    fi
    echo "❌ Bastien-Antigravity governance engine (08-Squad-Agent/main.py) not found." >&2
    echo "👉 Commit blocked to prevent silent bypass. Set BASTIEN_ALLOW_STANDALONE_COMMIT=1 only for standalone non-workspace checkouts." >&2
    exit 1
fi
if [ -z "$PY_BIN" ]; then
    echo "❌ Local virtual environment missing at $SQUAD_DIR/.venv." >&2
    echo "👉 Run 'make -C \\"$SQUAD_DIR\\" setup' first (Git hooks never fall back to global Python or auto-install packages)." >&2
    exit 1
fi
{frontmatter_step}
"$PY_BIN" "$SQUAD_MAIN" validate-compliance "$REPO_TOP" --staged --strict-imports --strict-lean || exit 1
"$PY_BIN" "$SQUAD_MAIN" audit-secret-leakage --staged --repo "$REPO_TOP" || exit 1
"""

    pre_push_content = f"""#!/bin/sh
{_HOOK_MARKER}
{_RESOLVE_SQUAD_SNIPPET}
{_LOCAL_HOOK_CHAIN_SNIPPET}

if [ "${{FLEET_COMMANDER_PUSH:-0}}" != "1" ]; then
    echo "❌ Direct 'git push' is blocked by Bastien-Antigravity governance."
    echo "👉 Use './fleet.sh push --repo <repo> -m \"...\"' (or '--fleet') so topological lockfiles, standalone builds, and non-regression gates execute."
    exit 1
fi

if [ "${{FLEET_COMMANDER_SKIP_HOOK_COMPLIANCE:-0}}" != "1" ]; then
    if [ -z "$SQUAD_MAIN" ]; then
        echo "❌ Bastien-Antigravity governance engine (08-Squad-Agent/main.py) not found during pre-push check." >&2
        exit 1
    fi
    if [ -z "$PY_BIN" ]; then
        echo "❌ Local virtual environment missing at $SQUAD_DIR/.venv." >&2
        echo "👉 Run 'make -C \\"$SQUAD_DIR\\" setup' first (Git hooks never fall back to global Python or auto-install packages)." >&2
        exit 1
    fi
    echo "🛡️ Running pre-push Ecosystem Compliance Gate..."
    "$PY_BIN" "$SQUAD_MAIN" validate-compliance "$REPO_TOP" || exit 1
fi
"""

    hooks_config: typeDict[str, str] = {
        "pre-commit": pre_commit_content,
        "pre-push": pre_push_content,
    }

    if is_vault_repo:
        post_hook_content = f"""#!/bin/sh
{_HOOK_MARKER}
{_RESOLVE_SQUAD_SNIPPET}
{_LOCAL_HOOK_CHAIN_SNIPPET}

# Note: Do NOT spawn CLI '09-RAG-Engine/main.py index' in the background here.
# When the fleet is running, rag-engine's UnifiedWatcher indexes changed files incrementally.
if [ -n "$SQUAD_MAIN" ] && [ -n "$PY_BIN" ]; then
    "$PY_BIN" "$SQUAD_MAIN" persona-extractor --daemon > /dev/null 2>&1 &
fi
"""
        hooks_config["post-commit"] = post_hook_content
        hooks_config["post-merge"] = post_hook_content

    return hooks_config


# -----------------------------------------------------------------------------------------------


def install_hooks(
    vault_root: str,
    git_hooks_dir: str,
    *,
    is_vault_repo: bool = True,
) -> bool:
    """Writes and enables pre-commit, pre-push, and (for vault repos) post-commit/post-merge hooks."""
    hooks_config = build_hooks_map(is_vault_repo=is_vault_repo)

    hooks_dir_path = pathPath(git_hooks_dir)
    hooks_dir_path.mkdir(parents=True, exist_ok=True)

    all_ok = True
    for hook, content in hooks_config.items():
        hook_path = osPathJoin(git_hooks_dir, hook)
        local_backup = f"{hook_path}.local"
        try:
            existing_content: typeOptional[str] = None
            try:
                with open(hook_path, "r", encoding="utf-8", errors="ignore") as prev_f:
                    existing_content = prev_f.read()
            except FileNotFoundError:
                existing_content = None

            is_bastien_managed = (
                existing_content is not None
                and (
                    _HOOK_MARKER in existing_content
                    or any(sig in existing_content for sig in _LEGACY_BASTIEN_SIGNATURES)
                )
            )
            if existing_content is not None and not is_bastien_managed:
                if not pathPath(local_backup).exists():
                    osReplace(hook_path, local_backup)
                    st_local = osStat(local_backup)
                    osChmod(local_backup, st_local.st_mode | statSIexec)
                    print(f"🔗 Preserved pre-existing {hook} hook at {local_backup} (chained)")

            with open(hook_path, "w", encoding="utf-8") as f:
                f.write(content)

            st = osStat(hook_path)
            osChmod(hook_path, st.st_mode | statSIexec)
            print(f"✅ Installed {hook} hook at {hook_path}")
        except OSError as e:
            print(f"❌ Failed to install {hook} hook at {hook_path}: {e}")
            all_ok = False
    return all_ok


# -----------------------------------------------------------------------------------------------


def discover_fleet_repositories(*, vault_root: pathPath, workspace_root: pathPath) -> typeList[pathPath]:
    """Loads existing Git repository roots from inventory.json alongside obsidian-brain."""
    repos: typeList[pathPath] = []
    seen = set()

    def _add(cand: pathPath) -> None:
        resolved = cand.resolve()
        if resolved not in seen and resolved.is_dir() and (resolved / ".git").exists():
            seen.add(resolved)
            repos.append(resolved)

    _add(vault_root)

    inv_path = vault_root / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
    try:
        inv_data = jsonLoads(inv_path.read_text(encoding="utf-8"))
        for entry in inv_data.get("repositories", []):
            rel_path = str(entry.get("path", "")).lstrip("./")
            if rel_path:
                _add(workspace_root / rel_path)
    except OSError as exc:
        print(f"⚠️ Could not read fleet inventory at {inv_path}: {exc}")

    return repos


# -----------------------------------------------------------------------------------------------


def install_fleet_hooks(
    *,
    vault_root: pathPath,
    workspace_root: pathPath,
    vault_only: bool = False,
    target_repo: typeOptional[str] = None,
) -> int:
    """Installs hooks across requested repositories and returns the number of failed repos."""
    if target_repo:
        cand = pathPath(target_repo)
        if not cand.is_absolute():
            by_ws = workspace_root / target_repo
            by_vault = vault_root / target_repo
            cand = by_ws if by_ws.is_dir() else by_vault
        targets = [cand.resolve()]
    elif vault_only:
        targets = [vault_root.resolve()]
    else:
        targets = discover_fleet_repositories(vault_root=vault_root, workspace_root=workspace_root)

    vault_resolved = vault_root.resolve()
    kms_resolved = (vault_resolved / "07-Core-KMS").resolve()
    failures = 0

    for repo_path in targets:
        if not (repo_path / ".git").exists():
            print(f"❌ Skipping non-Git directory: {repo_path}")
            failures += 1
            continue
        hooks_dir = resolve_git_hooks_dir(repo_root=repo_path)
        is_vault = repo_path in (vault_resolved, kms_resolved)
        print(f"🪝 Configuring Git hooks for {repo_path.name} ({hooks_dir})...")
        ok = install_hooks(str(repo_path), str(hooks_dir), is_vault_repo=is_vault)
        if not ok:
            failures += 1

    return failures


# -----------------------------------------------------------------------------------------------


def main() -> None:
    parser = argArgumentParser(description="Install Bastien-Antigravity fleet-wide Git hooks.")
    parser.add_argument("--fleet", action="store_true", help="Install hooks across obsidian-brain and all inventory repositories (default).")
    parser.add_argument("--vault-only", action="store_true", help="Install hooks strictly inside obsidian-brain.")
    parser.add_argument("--repo", "-r", type=str, default=None, help="Install hooks for a single repository name or path.")
    args = parser.parse_args()

    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    failures = install_fleet_hooks(
        vault_root=vault_root,
        workspace_root=workspace_root,
        vault_only=args.vault_only,
        target_repo=args.repo,
    )
    if failures > 0:
        sysExit(1)


if __name__ == "__main__":
    main()
