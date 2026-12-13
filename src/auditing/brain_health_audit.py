#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Audits the Obsidian vault for structural integrity, YAML compliance, and link health.
Strictly read-only by default; only mutates frontmatter when --fix is explicitly passed.

DATA FLOW:
1. Scans all non-mirror .md files in the vault (excluding auto-generated 11-Code-Doc).
2. Parses frontmatter and extracts internal [[Links]].
3. Identifies taxonomy, frontmatter, telemetry, and link issues.
4. Optionally applies safe non-destructive fixes when --fix is explicitly supplied.
5. Emits a structured report (text or JSON) and exits non-zero when errors remain.

KEY PARAMETERS:
- VAULT_ROOT: The target directory for auditing.
- IGNORE_DIRS: Folders to skip during the scan.
"""

from argparse import ArgumentParser as argArgumentParser
from json import dumps as jsonDumps
from os import walk as osWalk
from pathlib import Path as pathPath
from sys import exit as sysExit, path as sysPath, stdout as sysStdout
from typing import List as typeList

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for parent in pathPath(__file__).resolve().parents:
        toolbox_py = parent / "microservice-toolbox" / "python"
        if toolbox_py.exists():
            sysPath.insert(0, str(toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_brain_health")

from lib.orchestration_lib import get_logger, resolve_vault_and_workspace
from lib.sovereignty import Sovereignty
from src.interfaces import Auditor

# Standardize terminal output encoding for Windows
if sysStdout.encoding != "utf-8":
    try:
        sysStdout.reconfigure(encoding="utf-8")
    except (AttributeError, Exception):
        pass

VAULT_ROOT, WORKSPACE_ROOT = resolve_vault_and_workspace(__file__)
logger = get_logger("BrainSentinel")

IGNORE_DIRS = {
    ".git", ".obsidian", ".gemini", ".claude", ".codex", ".mistral", ".deepseek", ".venv", "venv", "node_modules",
    "experiments", "deployments", "plans", "Templates", "04-Templates",
    "09-RAG-Engine", "11-Code-Doc"
}

# -----------------------------------------------------------------------------------------------


class BrainSentinel(Auditor):
    Name = "BrainSentinel"

    def __init__(self, root: pathPath) -> None:
        self.root = root
        self.files: typeList[pathPath] = []
        taxonomy_path = root / "07-Core-KMS" / "tag_taxonomy.md"
        if not taxonomy_path.exists():
            taxonomy_path = VAULT_ROOT / "07-Core-KMS" / "tag_taxonomy.md"
        self.engine = Sovereignty(taxonomy_path, WORKSPACE_ROOT)

    # -----------------------------------------------------------------------------------------------

    def scan(self) -> None:
        """
        Discovers all files and builds the relationship graph.
        """
        for root, dirs, files in osWalk(self.root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in IGNORE_DIRS]
            for file in files:
                if file.endswith(".md"):
                    self.files.append(pathPath(root) / file)

    # -----------------------------------------------------------------------------------------------

    def audit(self, *args, **kwargs) -> bool:
        """
        Runs the validation rules using the Sovereignty engine.
        """
        for file_path in self.files:
            self.engine.audit_file(file_path)
        return self.engine.get_report()["success"]


    # -----------------------------------------------------------------------------------------------

    def auto_fix(self) -> None:
        """
        Runs the auto-fix logic using the Sovereignty engine.
        """
        for file_path in self.files:
            self.engine.auto_fix_file(file_path)

    # -----------------------------------------------------------------------------------------------

    def report(self) -> None:
        """
        Outputs the audit summary to the terminal.
        """
        report = self.engine.get_report()
        errors = report["errors"]
        warnings = report["warnings"]

        logger.info("="*60)
        logger.info("🧠 BASTIEN BRAIN SENTINEL: HEALTH REPORT")
        logger.info("="*60)
        
        logger.info(f"📊 STATISTICS:")
        logger.info(f"  - Total Markdown Files: {len(self.files)}")
        logger.info(f"  - Total Errors: {len(errors)}")
        logger.info(f"  - Total Warnings: {len(warnings)}")

        if errors:
            logger.warning(f"🚨 CRITICAL VIOLATIONS ({len(errors)}):")
            for err in errors[:15]:
                logger.warning(f"  [!] {err}")
            if len(errors) > 15:
                logger.warning(f"  ... and {len(errors) - 15} more.")

        if warnings:
            logger.info(f"⚠️ HYGIENE WARNINGS ({len(warnings)}):")
            for warn in warnings[:10]:
                logger.info(f"  [~] {warn}")
            if len(warnings) > 10:
                logger.info(f"  ... and {len(warnings) - 10} more.")
            
        logger.info("="*60)
        logger.info("📈 SYNTHESIS VERDICT:")
        
        if report["success"]:
            logger.info("  - Accuracy:     High (0 Errors)")
            logger.info("✨ OVERALL RESULT: BRAIN IS IN PERFECT COHERENCE")
        else:
            logger.info(f"  - Accuracy:     Low ({len(errors)} Errors)")
            logger.warning("⚠️ OVERALL RESULT: DRIFT DETECTED. PLEASE RESOLVE THE ABOVE ISSUES.")
        logger.info("="*60)

# -----------------------------------------------------------------------------------------------

def main():
    parser = argArgumentParser(description="Bastien Brain Sentinel: Health Audit (read-only by default)")
    parser.add_argument("--path", type=str, help="Subdirectory to audit (relative to VAULT_ROOT)")
    parser.add_argument("--fix", action="store_true", help="Explicitly apply non-destructive frontmatter/link auto-fixes")
    parser.add_argument("--json", action="store_true", help="Output audit report as machine-readable JSON")
    args = parser.parse_args()

    target_root = VAULT_ROOT
    if args.path:
        target_root = VAULT_ROOT / args.path

    sentinel = BrainSentinel(target_root)
    sentinel.scan()
    if args.fix:
        sentinel.auto_fix()
    success = sentinel.audit()
    if args.json:
        rep = sentinel.engine.get_report()
        print(jsonDumps({
            "files_scanned": len(sentinel.files),
            "total_errors": len(rep["errors"]),
            "total_warnings": len(rep["warnings"]),
            "success": success,
            "errors": rep["errors"],
            "warnings": rep["warnings"],
        }, indent=2))
    else:
        sentinel.report()
    sysExit(0 if success else 1)


if __name__ == "__main__":
    main()
