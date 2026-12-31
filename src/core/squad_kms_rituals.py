#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
KMS vault write-protection guardrails, STRAT audit archiving, agent role synchronization,
and ACTIVE-RITUALS.md preamble synthesis extracted from start_squad.py.

DATA FLOW:
1. Archives STRAT-*.md audits in 01-Strategic-Nexus and updates Obsidian wikilinks.
2. Synchronizes Role-Prompts across AI adapters via convert_agents.
3. Synthesizes ACTIVE-RITUALS.md combining Global/Mode rituals with Anti-Backlog & Strategic Patterns.
4. Toggles 07-Core-KMS accidental-modification read-only permissions (0555/0444 vs 0755/0644).

KEY PARAMETERS:
- vault_root: Path string to the obsidian-brain vault root.
- mode_choice: Active squad mode string ('1'-'4').
- logger: Unified SquadAgent logger instance.
"""

from os import chmod as osChmod, listdir as osListdir, makedirs as osMakedirs, remove as osRemove, walk as osWalk
from os.path import exists as osPathExists, join as osPathJoin
from re import sub as reSub
from shutil import move as shutilMove
from typing import Any as typeAny

# -----------------------------------------------------------------------------------------------


def archive_strat_files_impl(*, vault_root: str, logger: typeAny) -> None:
    """Moves STRAT-*.md files in 01-Strategic-Nexus root into archive/ and rewrites wikilinks."""
    nexus_dir = osPathJoin(vault_root, "01-Strategic-Nexus")
    if not osPathExists(nexus_dir):
        return

    archive_dir = osPathJoin(nexus_dir, "archive")
    moved_any = False

    try:
        for item in osListdir(nexus_dir):
            if item.startswith("STRAT-") and item.endswith(".md"):
                if not osPathExists(archive_dir):
                    try:
                        osMakedirs(archive_dir, exist_ok=True)
                        logger.info("📁 Created archive directory in 01-Strategic-Nexus")
                    except OSError as e:
                        logger.warning(f"⚠️ Warning: Could not create archive directory via python: {e}")

                src_path = osPathJoin(nexus_dir, item)
                dst_path = osPathJoin(archive_dir, item)

                try:
                    shutilMove(src_path, dst_path)
                    logger.info(f"📦 Archived STRAT audit: {item} -> archive/{item}")
                    moved_any = True
                except OSError as e_move:
                    try:
                        with open(src_path, "rb") as f_src:
                            with open(dst_path, "wb") as f_dst:
                                f_dst.write(f_src.read())
                        try:
                            osRemove(src_path)
                        except OSError as e_rm:
                            logger.warning(f"⚠️ Warning: Could not remove source file {item}: {e_rm}")
                        logger.info(f"📦 Archived STRAT audit (fallback): {item} -> archive/{item}")
                        moved_any = True
                    except OSError as e_copy:
                        logger.error(f"⚠️ Error: Could not move {item} to archive: {e_move} (fallback failed: {e_copy})")

        if moved_any:
            for file_item in osListdir(nexus_dir):
                if file_item.endswith(".md"):
                    file_path = osPathJoin(nexus_dir, file_item)
                    try:
                        with open(file_path, "r", encoding="utf-8") as f:
                            content = f.read()

                        updated_content = reSub(
                            r'\[\[(?!archive/)(STRAT-\d+-[^\]]+)\]\]',
                            r'[[archive/\1]]',
                            content,
                        )

                        if updated_content != content:
                            with open(file_path, "w", encoding="utf-8") as f:
                                f.write(updated_content)
                            logger.info(f"📝 Updated links in {file_item} to target the archive folder.")
                    except OSError as e:
                        logger.warning(f"⚠️ Warning: Could not update links in {file_item}: {e}")
    except OSError as e:
        logger.error(f"⚠️ Error scanning STRAT files: {e}")


# -----------------------------------------------------------------------------------------------


def regenerate_agents_impl() -> None:
    """Triggers the multi-AI agent converter in-process to synchronize squad role prompts."""
    try:
        from src.fleet.convert_agents import main as sync_agents
        print("🔄 Synchronizing AI Squad Roles across adapters...")
        sync_agents()
    except Exception as e:
        print(f"⚠️ Warning: Failed to run agent prompt synchronisation in-process: {e}")


# -----------------------------------------------------------------------------------------------


def unlock_core_kms_impl(*, vault_root: str, logger: typeAny) -> None:
    """Restores write permissions (0755/0644) to 07-Core-KMS for governance audits and updates."""
    kms_dir = osPathJoin(vault_root, "07-Core-KMS")
    if not osPathExists(kms_dir):
        return
    print("🔓 Restoring write permissions to 07-Core-KMS for audit phase...")
    for root, dirs, files in osWalk(kms_dir):
        for exclude_dir in [".git", "quick-overview"]:
            if exclude_dir in dirs:
                dirs.remove(exclude_dir)
        for d in dirs:
            dir_path = osPathJoin(root, d)
            try:
                osChmod(dir_path, 0o755)
            except OSError as exc:
                logger.debug(f"SquadAgent : Could not chmod dir '{dir_path}': {exc}")
        for f in files:
            if f.startswith(".git"):
                continue
            file_path = osPathJoin(root, f)
            try:
                osChmod(file_path, 0o644)
            except OSError as exc:
                logger.debug(f"SquadAgent : Could not chmod file '{file_path}': {exc}")
