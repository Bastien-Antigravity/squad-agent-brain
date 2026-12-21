#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Switches the operational protocol of the AI Squad by atomically updating
the MODE-MANUAL.md and all associated AI-Session-State.md files.

DATA FLOW:
1. Parses optional CLI --mode flag or displays an interactive selection UI.
2. Resolves paths to 00-AI-Orchestration and root governance files.
3. Updates 'active_mode' in MODE-MANUAL.md.
4. Updates 'active-protocol' in both orchestration and root session states.

KEY PARAMETERS:
- MODES: Dict mapping numeric choices to (Name, Description) tuples.
- --mode: Optional non-interactive mode selector ('1'-'4').
"""

from argparse import ArgumentParser as argArgumentParser
from os import fsync as osFsync, replace as osReplace
from os.path import join as osPathJoin
from pathlib import Path as pathPath
from re import search as reSearch, sub as reSub
from sys import exit as sysExit
from typing import List as typeList, Optional as typeOptional, Tuple as typeTuple

from lib.bootstrap import ensure_virtualenv, prepend_venv_bin, ensure_import_paths
from lib.orchestration_lib import setup_terminal, resolve_vault_and_workspace

script_dir = pathPath(__file__).resolve().parent
vault_root = ensure_virtualenv(str(script_dir))
prepend_venv_bin(vault_root)

ensure_import_paths(script_dir, vault_root)

setup_terminal()

# --- Configuration ---
MODES = {
    "1": ("🛡️ Spec-First", "High safety, BDD mandatory for contract/behavioral changes."),
    "2": ("🧪 Free-Labs", "Isolated experiments inside 04-Rapid-Prototyping only."),
    "3": ("🛰️ Fleet-Commander", "Global sync, multi-repo lockfiles & releases."),
    "4": ("🥷 Direct-Action", "Everyday surgical fixes & verified direct execution.")
}

# -----------------------------------------------------------------------------------------------

def _atomic_write_text(file_path: str, content: str) -> None:
    """Writes UTF-8 content to a sibling .tmp file, fsyncs, and atomically replaces target."""
    target = pathPath(file_path)
    tmp_path = target.with_name(f".{target.name}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            osFsync(handle.fileno())
        osReplace(str(tmp_path), str(target))
    except OSError:
        tmp_path.unlink(missing_ok=True)
        raise


# -----------------------------------------------------------------------------------------------


def apply_mode_protocol(choice: str, *, vault_root_override: typeOptional[pathPath] = None) -> bool:
    """
    Atomically updates all 3 governance files (MODE-MANUAL.md + both AI-Session-State.md files).
    Pre-validates all target files and required fields before mutating disk, writes via
    .tmp + fsync + os.replace, and verifies post-write agreement across all 3 files.
    """
    if choice not in MODES:
        return False

    # Resolve paths relative to the obsidian-brain vault root
    if vault_root_override is not None:
        resolved_vault = pathPath(vault_root_override).resolve()
    else:
        resolved_vault, _ = resolve_vault_and_workspace(__file__)
    orchestration_dir = resolved_vault / "00-AI-Orchestration"

    mode_file = osPathJoin(str(orchestration_dir), "Config", "MODE-MANUAL.md")
    session_orch = osPathJoin(str(orchestration_dir), "AI-Session-State.md")
    session_root = osPathJoin(str(resolved_vault), "AI-Session-State.md")

    mode_pattern = r"active_mode:\s*\d+"
    mode_replacement = f"active_mode: {choice}"
    proto_pattern = r'active-protocol:\s*[\'"].*?[\'"]'
    proto_replacement = f'active-protocol: "[[MODE-MANUAL#Mode-{choice}]]"'

    targets: typeList[typeTuple[str, str, str, str]] = [
        ("MODE-MANUAL", mode_file, mode_pattern, mode_replacement),
        ("AI-Session-State (Orch)", session_orch, proto_pattern, proto_replacement),
        ("AI-Session-State (Root)", session_root, proto_pattern, proto_replacement),
    ]

    # Phase 1: Validate all 3 files & required fields upfront before writing anything
    staged_writes: typeList[typeTuple[str, str, str, bool]] = []
    for label, fpath, pattern, replacement in targets:
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                original = f.read()
        except OSError as exc:
            print(f"❌ Error: Required governance file missing or unreadable ({label}) at {fpath}: {exc}")
            return False

        if not reSearch(pattern, original):
            print(f"❌ Error: Required field pattern '{pattern}' missing in {label} ({fpath})")
            return False

        updated = reSub(pattern, replacement, original, count=1)
        staged_writes.append((label, fpath, updated, updated != original))

    # Phase 2: Atomic write (.tmp + fsync + os.replace)
    sync_status = {}
    for label, fpath, updated, changed in staged_writes:
        if changed:
            try:
                _atomic_write_text(fpath, updated)
            except OSError as exc:
                print(f"❌ Error: Atomic write failed for {label} ({fpath}): {exc}")
                return False
            sync_status[label] = "Synced"
        else:
            sync_status[label] = "Already correct"

    # Phase 3: Post-write agreement verification across all 3 governance files
    for label, fpath, _, expected in targets:
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                verified = f.read()
        except OSError as exc:
            print(f"❌ Error: Post-write verification failed for {label} ({fpath}): {exc}")
            return False
        if expected not in verified:
            print(f"❌ Error: Post-write state disagreement in {label} ({fpath}): expected '{expected}'")
            return False

    print(f"\n✅ SUCCESS: Protocol successfully set to: {MODES[choice][0]}")
    print(f"   MODE-MANUAL:             {sync_status['MODE-MANUAL']}")
    print(f"   AI-Session-State (Orch): {sync_status['AI-Session-State (Orch)']}")
    print(f"   AI-Session-State (Root): {sync_status['AI-Session-State (Root)']}")

    return True

# -----------------------------------------------------------------------------------------------

def get_mode_choice_interactive() -> typeOptional[str]:
    """
    FUNCTIONAL ANALYSE:
    Displays the Selection UI and returns the validated choice.
    Returns None if the user skips selection.
    """
    print("\n--- 🕹️ Bastien-Antigravity: Mode Selector ---")
    for key, (name, desc) in MODES.items():
        print(f"[{key}] {name.ljust(18)} : {desc}")

    choice = input("\nSelect new active mode [1-4] (Enter to skip): ").strip()
    return choice if choice in MODES else None

# -----------------------------------------------------------------------------------------------

def main() -> None:
    """Entry point for standalone execution."""
    parser = argArgumentParser(description="Switch Bastien-Antigravity Squad operational mode.")
    parser.add_argument(
        "--mode",
        "-m",
        choices=sorted(MODES.keys()),
        default=None,
        help="Non-interactive mode selection (1=Spec-First, 2=Free-Labs, 3=Fleet-Commander, 4=Direct-Action).",
    )
    args = parser.parse_args()
    choice = args.mode if args.mode is not None else get_mode_choice_interactive()
    if choice:
        if not apply_mode_protocol(choice):
            sysExit(1)
    else:
        print("➡️ No changes made.")

if __name__ == "__main__":
    main()
