#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Installs pre-commit, pre-push, post-commit, and post-merge git hooks inside the vault's
resolved Git hooks directory (supporting standard repositories and Git submodules).

DATA FLOW:
1. Bootstraps microservice environment via bootstrap_microservice.
2. Resolves the vault's Git hooks directory via `git rev-parse --git-path hooks`.
3. Generates executable hook scripts invoking compliance (`--strict-imports --strict-lean`) and persona sync.
4. Marks all generated hook scripts executable (chmod +x).

KEY PARAMETERS:
- vault_root: Obsidian vault root directory.
- git_hooks_dir: Resolved absolute path to the Git hooks directory.
"""

from os import chmod as osChmod, stat as osStat
from os.path import join as osPathJoin
from pathlib import Path as pathPath
from stat import S_IEXEC as statSIexec
from subprocess import run as subprocessRun
from sys import exit as sysExit, path as sysPath

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for _parent in pathPath(__file__).resolve().parents:
        _toolbox_py = _parent / "microservice-toolbox" / "python"
        if _toolbox_py.exists():
            sysPath.insert(0, str(_toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_install_git_hooks")

from lib.orchestration_lib import resolve_vault_and_workspace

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


def install_hooks(vault_root: str, git_hooks_dir: str) -> None:
    """Writes and enables pre-commit, pre-push, post-commit, and post-merge Git hooks."""
    hook_content = """#!/bin/sh

cd "$(git rev-parse --show-toplevel)"

# Note: Do NOT spawn CLI '09-RAG-Engine/main.py index' in the background here.
# When the fleet is running, rag-engine's UnifiedWatcher indexes changed files incrementally,
# and spawning 'rag_engine_index' collides with 'rag_engine_server' process locks.

if [ -f "./08-Squad-Agent/.venv/bin/python3" ]; then
    ./08-Squad-Agent/.venv/bin/python3 ./08-Squad-Agent/main.py persona-extractor --daemon > /dev/null 2>&1 &
elif [ -f "./08-Squad-Agent/.venv/Scripts/python.exe" ]; then
    ./08-Squad-Agent/.venv/Scripts/python.exe ./08-Squad-Agent/main.py persona-extractor --daemon > /dev/null 2>&1 &
elif [ -f "./.venv/bin/python3" ]; then
    ./.venv/bin/python3 ./08-Squad-Agent/main.py persona-extractor --daemon > /dev/null 2>&1 &
elif [ -f "./.venv/Scripts/python.exe" ]; then
    ./.venv/Scripts/python.exe ./08-Squad-Agent/main.py persona-extractor --daemon > /dev/null 2>&1 &
else
    python3 ./08-Squad-Agent/main.py persona-extractor --daemon > /dev/null 2>&1 &
fi
"""

    pre_commit_content = """#!/bin/sh

cd "$(git rev-parse --show-toplevel)"

if [ -f "./08-Squad-Agent/.venv/bin/python3" ]; then
    PY_BIN="./08-Squad-Agent/.venv/bin/python3"
elif [ -f "./08-Squad-Agent/.venv/Scripts/python.exe" ]; then
    PY_BIN="./08-Squad-Agent/.venv/Scripts/python.exe"
elif [ -f "./09-RAG-Engine/.venv/bin/python3" ]; then
    PY_BIN="./09-RAG-Engine/.venv/bin/python3"
elif [ -f "./09-RAG-Engine/.venv/Scripts/python.exe" ]; then
    PY_BIN="./09-RAG-Engine/.venv/Scripts/python.exe"
elif [ -f "./.venv/bin/python3" ]; then
    PY_BIN="./.venv/bin/python3"
elif [ -f "./.venv/Scripts/python.exe" ]; then
    PY_BIN="./.venv/Scripts/python.exe"
else
    PY_BIN="python3"
fi

echo "🔍 Running pre-commit Frontmatter & Strict Ecosystem Compliance Gate..."
$PY_BIN ./08-Squad-Agent/main.py ensure-frontmatter --check || exit 1
$PY_BIN ./08-Squad-Agent/main.py validate-compliance --staged --strict-imports --strict-lean || exit 1
"""

    pre_push_content = """#!/bin/sh

cd "$(git rev-parse --show-toplevel)"

if [ -f "./08-Squad-Agent/.venv/bin/python3" ]; then
    PY_BIN="./08-Squad-Agent/.venv/bin/python3"
elif [ -f "./08-Squad-Agent/.venv/Scripts/python.exe" ]; then
    PY_BIN="./08-Squad-Agent/.venv/Scripts/python.exe"
elif [ -f "./09-RAG-Engine/.venv/bin/python3" ]; then
    PY_BIN="./09-RAG-Engine/.venv/bin/python3"
elif [ -f "./09-RAG-Engine/.venv/Scripts/python.exe" ]; then
    PY_BIN="./09-RAG-Engine/.venv/Scripts/python.exe"
elif [ -f "./.venv/bin/python3" ]; then
    PY_BIN="./.venv/bin/python3"
elif [ -f "./.venv/Scripts/python.exe" ]; then
    PY_BIN="./.venv/Scripts/python.exe"
else
    PY_BIN="python3"
fi

echo "🛡️ Running pre-push Ecosystem Compliance Gate..."
$PY_BIN ./08-Squad-Agent/main.py validate-compliance . || exit 1
"""

    hooks_config = {
        "pre-commit": pre_commit_content,
        "pre-push": pre_push_content,
        "post-commit": hook_content,
        "post-merge": hook_content,
    }

    hooks_dir_path = pathPath(git_hooks_dir)
    hooks_dir_path.mkdir(parents=True, exist_ok=True)

    for hook, content in hooks_config.items():
        hook_path = osPathJoin(git_hooks_dir, hook)
        try:
            with open(hook_path, "w", encoding="utf-8") as f:
                f.write(content)

            st = osStat(hook_path)
            osChmod(hook_path, st.st_mode | statSIexec)
            print(f"✅ Successfully installed {hook} hook at {hook_path}")
        except Exception as e:
            print(f"❌ Failed to install {hook} hook: {e}")


# -----------------------------------------------------------------------------------------------


def main() -> None:
    vault_root, _ = resolve_vault_and_workspace(__file__)
    git_hooks_dir = resolve_git_hooks_dir(repo_root=vault_root)

    if not git_hooks_dir.parent.exists():
        print(f"❌ Error: Git directory not found for {vault_root}. Make sure you are inside a Git repository.")
        sysExit(1)

    install_hooks(str(vault_root), str(git_hooks_dir))


if __name__ == "__main__":
    main()
