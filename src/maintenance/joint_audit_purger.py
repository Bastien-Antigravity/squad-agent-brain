#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Dark Matter Scanner and Purger for the obsidian-brain knowledge base.
Scans markdown files in the vault to identify orphan documents without incoming Obsidian wikilinks.
Supports generating review checklists and executing authorized deletions.

DATA FLOW:
1. Bootstraps environment via src.bootstrap and resolves vault root.
2. Traverses obsidian-brain directory tree, respecting .aiignore and firewall exclusions.
3. Builds incoming reference graph using regular expressions for [[wikilinks]].
4. Identifies dark matter candidates (excluding protected MOCs, specs, and core paths).
5. Generates PURGE-CANDIDATES.json and PURGE-APPROVAL-REQUEST.md checklist.
6. When executed with --execute, deletes verified orphan notes.

KEY PARAMETERS:
- GLOBAL_EXCLUDES: Directories ignored during scanning.
- candidates_json_path: Path to cached candidates file in 00-AI-Orchestration.
- approval_md_path: Path to human review checklist.
"""

# Standard ecosystem bootstrap
import src.bootstrap as bootstrap

from datetime import datetime as dtDatetime, timezone as dtTimezone
from json import dump as jsonDump, load as jsonLoad
from os import makedirs as osMakedirs, walk as osWalk
from pathlib import Path as pathPath
from re import (
    DOTALL as reDotall,
    MULTILINE as reMultiline,
    findall as reFindall,
    search as reSearch,
    sub as reSub,
)
from sys import argv as sysArgv, exit as sysExit
from yaml import safe_load as yamlSafeLoad

logger = bootstrap.logger

# -----------------------------------------------------------------------------------------------

# Sync with RAG Engine's GLOBAL_EXCLUDES
GLOBAL_EXCLUDES = {
    '.git', '.obsidian', 'Templates', '.gemini', '.github', '.venv',
    'node_modules', 'build', 'dist', 'target', 'bin', 'out', 'venv',
    '__pycache__', '99-Humans', 'quick-overview', 'tests', '08-Squad-Agent', 
    '.claude', '.codex', '.deepseek', '.gemini'
}

# -----------------------------------------------------------------------------

def _find_vault_root() -> pathPath:
    """Finds the obsidian-brain directory relative to the script."""
    current = pathPath(__file__).resolve().parent
    for parent in [current] + list(current.parents):
        vault = parent / "obsidian-brain"
        if vault.is_dir():
            return vault
        if parent.name == "obsidian-brain":
            return parent
    return current.parent.parent

# -----------------------------------------------------------------------------------------------

def is_ignored_by_firewall(path: pathPath, root_dir: pathPath) -> bool:
    """Checks if a path is ignored by context firewalls (.aiignore etc) or carries the #ai/ignore tag."""
    try:
        current = path.resolve()
        root = root_dir.resolve()
        check_dir = current if current.is_dir() else current.parent
        while True:
            for ignore_name in [".aiignore", ".geminiignore", ".mcpignore"]:
                if (check_dir / ignore_name).exists():
                    return True
            if check_dir == root or check_dir.parent == check_dir:
                break
            check_dir = check_dir.parent
    except OSError as exc:
        logger.debug(f"JointAuditPurger : Firewall path walk skipped for {path}: {exc}")

    if path.suffix == ".md":
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                head = f.read(1000)
                if "#ai/ignore" in head:
                    return True
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            return False
        except OSError as exc:
            logger.debug(f"JointAuditPurger : Firewall header check skipped for {path}: {exc}")
    return False

# -----------------------------------------------------------------------------------------------

def joint_audit() -> None:
    """Scans the vault for orphaned markdown files and records purge candidates."""
    root = _find_vault_root()
    if not root:
        logger.error("JointAuditPurger : Could not find 'obsidian-brain' directory.")
        return

    all_md_files = []
    for r, d, fs in osWalk(root):
        # Prune excluded directories in-place
        d[:] = [dirname for dirname in d if dirname not in GLOBAL_EXCLUDES]
        
        # In-place directory ignore pruning
        current_dir = pathPath(r)
        is_dir_ignored = False
        for ignore_name in [".aiignore", ".geminiignore", ".mcpignore"]:
            if (current_dir / ignore_name).exists():
                is_dir_ignored = True
                break
        if is_dir_ignored:
            d[:] = []
            continue
            
        for f in fs:
            if f.endswith('.md'):
                file_path = current_dir / f
                if not is_ignored_by_firewall(file_path, root):
                    all_md_files.append(file_path)

    linked_stems = set()
    
    for f in all_md_files:
        try:
            with open(f, 'r', encoding='utf-8', errors='ignore') as fh:
                content = fh.read()
                # Match Obsidian [[links]]
                links = reFindall(r'\[\[([^|\]]+)(?:\|[^\]]*)?\]\]', content)
                for l in links:
                    linked_stems.add(pathPath(l).stem)
        except Exception:
            continue

    potential_deletions = []
    protected_count = 0
    
    for f in all_md_files:
        stem = f.stem
        rel_path = f.relative_to(root)
        
        try:
            with open(f, 'r', encoding='utf-8', errors='ignore') as fh:
                header = fh.read(1000)
        except Exception:
            header = ""

        # Protect MOCs, specifications, strategic nexus notes, and core components
        is_protected = (
            stem.endswith('-MOC') or
            stem == 'README' or
            'AI-Init' in stem or
            'Session-State' in stem or
            '#type/moc' in header or
            '#type/architecture' in header or
            '#state/frozen' in header or
            '10-State-and-Tasks' in str(rel_path) or
            'Role-Prompts' in str(rel_path) or
            '02-Business-BDD' in str(rel_path) or
            '01-Strategic-Nexus' in str(rel_path) or
            'ADRs' in str(rel_path) or
            '00-AI-Orchestration' in str(rel_path) or
            '06-Microservices' in str(rel_path)
        )
        
        if stem not in linked_stems and not is_protected:
            potential_deletions.append(str(rel_path))
        elif stem not in linked_stems and is_protected:
            protected_count += 1

    logger.info("JointAuditPurger : Total MD Files Scanned: {0}".format(len(all_md_files)))
    logger.info("JointAuditPurger : Protected Orphans (Kept): {0}".format(protected_count))
    logger.info("JointAuditPurger : Potential Dark Matter (For Deletion): {0}".format(len(potential_deletions)))
    
    candidates_json_path = root / "00-AI-Orchestration" / "PURGE-CANDIDATES.json"
    try:
        osMakedirs(candidates_json_path.parent, exist_ok=True)
        # Only write files if candidates are found, otherwise cleanup old ones
        if potential_deletions:
            with open(candidates_json_path, "w", encoding="utf-8") as jf:
                jsonDump(potential_deletions, jf, indent=2)
            logger.info("JointAuditPurger : Saved candidates checklist to: {0}".format(candidates_json_path))
        else:
            candidates_json_path.unlink(missing_ok=True)
            approval_md_path = root / "00-AI-Orchestration" / "PURGE-APPROVAL-REQUEST.md"
            approval_md_path.unlink(missing_ok=True)
            logger.info("JointAuditPurger : No dark matter found. Vault is highly coherent.")
    except Exception as e:
        logger.error("JointAuditPurger : Error saving candidates JSON: {0}".format(e))
        
    if potential_deletions:
        for p in sorted(potential_deletions):
            logger.warning("JointAuditPurger : Candidate for deletion: {0}".format(p))

# -----------------------------------------------------------------------------------------------

def generate_purge_approval_request() -> None:
    """Generates the Markdown approval checklist for human or agent review."""
    root = _find_vault_root()
    if not root:
        logger.error("JointAuditPurger : Could not find 'obsidian-brain' directory.")
        return

    candidates_json_path = root / "00-AI-Orchestration" / "PURGE-CANDIDATES.json"
    try:
        with open(candidates_json_path, "r", encoding="utf-8") as jf:
            candidates = jsonLoad(jf)
    except FileNotFoundError:
        logger.error("JointAuditPurger : Candidates file {0} does not exist. Run joint_audit first.".format(candidates_json_path))
        return
    except Exception as e:
        logger.error("JointAuditPurger : Error reading candidates JSON: {0}".format(e))
        return

    target_md_path = root / "00-AI-Orchestration" / "PURGE-APPROVAL-REQUEST.md"
    
    lines = []
    lines.append("---")
    lines.append("microservice: obsidian-brain")
    lines.append("type: orchestration")
    lines.append("status: active")
    lines.append("last-updated: {0}".format(dtDatetime.now(dtTimezone.utc).strftime('%Y-%m-%d')))
    lines.append("tags:")
    lines.append("- '#service/obsidian-brain'")
    lines.append("- '#type/orchestration'")
    lines.append("- '#state/active'")
    lines.append("- '#zone/3-fleet'")
    lines.append("---")
    lines.append("# 🧹 Dark Matter Purging Review Checklist")
    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append("> The following files are identified as 'Dark Matter' (orphan files with no incoming links).")
    lines.append("> Review the candidates below and toggle the checkbox to `[x] Keep` or `[x] Delete` to authorize action.")
    lines.append("")
    lines.append("## 📦 Scan Summary")
    lines.append("- **Scan Date**: {0}".format(dtDatetime.now(dtTimezone.utc).strftime('%Y-%m-%d')))
    lines.append("- **Total Candidates Found**: {0}".format(len(candidates)))
    lines.append("")
    lines.append("---")
    lines.append("")
    
    if not candidates:
        lines.append("### ✨ No candidates found. Vault is highly coherent!")
    else:
        for idx, rel_path in enumerate(sorted(candidates)):
            full_path = root / rel_path
            title = rel_path
            summary = "No description available."
            tags = []
            
            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as fh:
                    content = fh.read()

                title_match = reSearch(r"^#\s+(.*)$", content, reMultiline)
                if title_match:
                    title = title_match.group(1).strip()

                body_text = content
                if content.startswith("---"):
                    fm_parts = content.split("---", 2)
                    if len(fm_parts) >= 3:
                        body_text = fm_parts[2]
                        try:
                            fm = yamlSafeLoad(fm_parts[1])
                            if isinstance(fm, dict):
                                tags = fm.get("tags", [])
                        except Exception as yaml_err:
                            logger.debug(f"JointAuditPurger : Malformed YAML frontmatter in {rel_path}: {yaml_err}")

                clean_body = reSub(r"[#*`>_\-\[\]]", " ", body_text).strip()
                clean_body = reSub(r"\s+", " ", clean_body)
                if clean_body:
                    summary = clean_body[:180] + "..." if len(clean_body) > 180 else clean_body
            except FileNotFoundError:
                summary = "File no longer exists on disk."
            except Exception as e:
                summary = f"Error reading candidate: {e}"
            
            lines.append("### {0}. `{1}`".format(idx + 1, rel_path))
            lines.append("- **Document Title**: *{0}*".format(title))
            if tags:
                tag_str = ", ".join(["`{0}`".format(t) for t in tags])
                lines.append("- **Tags**: {0}".format(tag_str))
            lines.append("- **Preview**: {0}".format(summary))
            lines.append("- **Verification**: No other Obsidian note links to this file.")
            lines.append("- **Review Action**:")
            lines.append("  - [ ] **Keep** (Retain file as is)")
            lines.append("  - [ ] **Delete** (Remove file permanently)")
            lines.append("")
            lines.append("---")
            lines.append("")
            
    try:
        osMakedirs(target_md_path.parent, exist_ok=True)
        with open(target_md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        logger.info("JointAuditPurger : Generated Approval Request Checklist at: {0}".format(target_md_path))
    except Exception as e:
        logger.error("JointAuditPurger : Error generating approval request: {0}".format(e))

# -----------------------------------------------------------------------------------------------

def execute_purge() -> None:
    """Reads the approval checklist and deletes files marked for deletion."""
    root = _find_vault_root()
    if not root:
        logger.error("JointAuditPurger : Could not find 'obsidian-brain' directory.")
        return

    approval_md_path = root / "00-AI-Orchestration" / "PURGE-APPROVAL-REQUEST.md"
    try:
        with open(approval_md_path, "r", encoding="utf-8") as f:
            content = f.read()
    except FileNotFoundError:
        logger.error("JointAuditPurger : Approval checklist {0} does not exist.".format(approval_md_path))
        return
    except Exception as e:
        logger.error("JointAuditPurger : Error reading approval checklist: {0}".format(e))
        return

    purge_blocks = reFindall(r"### \d+\. `([^`]+)`.*?\[\s*\]\s+\*\*Keep\*\*.*?\[[xX]\]\s+\*\*Delete\*\*", content, reDotall)
    
    if not purge_blocks:
        logger.info("JointAuditPurger : No files marked for deletion in the checklist.")
        return

    logger.info("JointAuditPurger : Found {0} files authorized for deletion.".format(len(purge_blocks)))
    deleted_count = 0
    for rel_path in purge_blocks:
        full_path = root / rel_path
        try:
            full_path.unlink()
            logger.info("JointAuditPurger : Deleted: {0}".format(rel_path))
            deleted_count += 1
        except FileNotFoundError:
            logger.warning("JointAuditPurger : File already gone: {0}".format(rel_path))
        except Exception as e:
            logger.error("JointAuditPurger : Failed to delete {0}: {1}".format(rel_path, e))

    logger.info("JointAuditPurger : Purge complete. {0} files removed.".format(deleted_count))
    
    candidates_json_path = root / "00-AI-Orchestration" / "PURGE-CANDIDATES.json"
    try:
        approval_md_path.unlink(missing_ok=True)
        candidates_json_path.unlink(missing_ok=True)
        logger.info("JointAuditPurger : Cleanup: Removed checklist and candidates files.")
    except Exception as e:
        logger.error("JointAuditPurger : Error during cleanup: {0}".format(e))

# -----------------------------------------------------------------------------------------------

def main():
    if len(sysArgv) > 1:
        if sysArgv[1] == "--ai-classify":
            generate_purge_approval_request()
        elif sysArgv[1] == "--execute":
            execute_purge()
        elif sysArgv[1] in ("--help", "-h"):
            logger.info("Usage: python joint_audit_purger.py [--ai-classify | --execute | --help]")
        else:
            logger.error("JointAuditPurger : Unknown option: {0}".format(sysArgv[1]))
            sysExit(1)
    else:
        joint_audit()

# -----------------------------------------------------------------------------------------------

if __name__ == "__main__":
    main()
