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

from datetime import datetime as dtDateTime, timezone as dtTimezone
from os import chmod as osChmod, listdir as osListdir, makedirs as osMakedirs, remove as osRemove, walk as osWalk
from os.path import exists as osPathExists, join as osPathJoin
from re import sub as reSub
from shutil import move as shutilMove
from typing import Any as typeAny

# -----------------------------------------------------------------------------------------------


def strip_frontmatter(text: str) -> str:
    """Strips leading YAML frontmatter delimited by '---' from a markdown document."""
    if text.strip().startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            return parts[2].lstrip()
    return text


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


def generate_active_rituals_impl(*, vault_root: str, mode_choice: str, logger: typeAny) -> None:
    """Combines global rituals, mode-specific rituals, and strategic memory into ACTIVE-RITUALS.md."""
    rituals_dir = osPathJoin(vault_root, "00-AI-Orchestration", "Workflows", "Rituals")
    active_rituals_path = osPathJoin(vault_root, "00-AI-Orchestration", "Workflows", "ACTIVE-RITUALS.md")

    global_ritual = osPathJoin(rituals_dir, "Ritual-Global.md")
    mode_ritual = None
    if mode_choice == "1":
        mode_ritual = osPathJoin(rituals_dir, "Ritual-SpecFirst.md")
    elif mode_choice == "3":
        mode_ritual = osPathJoin(rituals_dir, "Ritual-Fleet.md")

    content = [
        "---",
        "microservice: ecosystem-core",
        "type: ritual",
        "status: active",
        "tags:",
        "- '#zone/0-orchestration'",
        "- '#tier/ritual'",
        "---",
        "# ⚡ ACTIVE SESSION RITUALS",
        f"> **Mode {mode_choice} Active** | Generated: {dtDateTime.now(dtTimezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        "\n",
    ]

    try:
        with open(global_ritual, "r", encoding="utf-8") as f:
            content.append(strip_frontmatter(f.read()))
            content.append("\n---\n")
    except FileNotFoundError:
        logger.debug(f"Global ritual not found at {global_ritual}")

    if mode_ritual:
        try:
            with open(mode_ritual, "r", encoding="utf-8") as f:
                content.append(strip_frontmatter(f.read()))
        except FileNotFoundError:
            logger.debug(f"Mode ritual not found at {mode_ritual}")

    content.append("\n---\n")
    content.append("# 🧠 STRATEGIC MEMORY (ACTIVE DECISIONS & PATTERNS)\n")
    content.append("> Do NOT re-implement or debate rejected features listed in the Anti-Backlog. Follow standard Strategic Patterns.\n")

    anti_backlog_path = osPathJoin(vault_root, "01-Strategic-Nexus", "Anti-Backlog.md")
    try:
        with open(anti_backlog_path, "r", encoding="utf-8") as f:
            content.append("## ❌ The Anti-Backlog (Rejected Choices)")
            content.append(strip_frontmatter(f.read()))
            content.append("\n")
    except FileNotFoundError:
        logger.debug(f"Anti-Backlog not found at {anti_backlog_path}")
    except Exception as e:
        logger.warning(f"Could not read Anti-Backlog: {e}")

    patterns_path = osPathJoin(vault_root, "01-Strategic-Nexus", "Strategic", "Strategic-Patterns.md")
    try:
        with open(patterns_path, "r", encoding="utf-8") as f:
            content.append("## 🛠️ Strategic Patterns (Proven Abstractions)")
            content.append(strip_frontmatter(f.read()))
            content.append("\n")
    except FileNotFoundError:
        logger.debug(f"Strategic Patterns not found at {patterns_path}")
    except Exception as e:
        logger.warning(f"Could not read Strategic Patterns: {e}")

    try:
        with open(active_rituals_path, "w", encoding="utf-8") as f:
            f.write("\n".join(content))
        print(f"✨ Generated session preamble: [[00-AI-Orchestration/Workflows/ACTIVE-RITUALS]] (Level: {mode_choice})")
    except Exception as e:
        print(f"⚠️ Warning: Could not generate ACTIVE-RITUALS.md: {e}")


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


# -----------------------------------------------------------------------------------------------


def protect_core_kms_impl(*, vault_root: str, logger: typeAny) -> None:
    """Sets 07-Core-KMS directory and files to read-only (0555/0444) as an accidental-edit guardrail."""
    kms_dir = osPathJoin(vault_root, "07-Core-KMS")
    if not osPathExists(kms_dir):
        return
    print("🔒 Enforcing accidental-modification read-only guardrail on 07-Core-KMS directory...")
    for root, dirs, files in osWalk(kms_dir):
        for exclude_dir in [".git", "quick-overview"]:
            if exclude_dir in dirs:
                dirs.remove(exclude_dir)
        for d in dirs:
            dir_path = osPathJoin(root, d)
            try:
                osChmod(dir_path, 0o555)
            except OSError as exc:
                logger.debug(f"SquadAgent : Could not protect dir '{dir_path}': {exc}")
        for f in files:
            if f.startswith(".git"):
                continue
            file_path = osPathJoin(root, f)
            try:
                osChmod(file_path, 0o444)
            except OSError as exc:
                logger.debug(f"SquadAgent : Could not protect file '{file_path}': {exc}")
