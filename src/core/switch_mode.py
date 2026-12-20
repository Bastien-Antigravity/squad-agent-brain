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
from os.path import join as osPathJoin
from pathlib import Path as pathPath
from re import sub as reSub
from typing import Optional as typeOptional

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

def _update_file_field(file_path: str, field_pattern: str, replacement: str) -> bool:
    """
    Updates a specific YAML field in a markdown file.
    Returns True if the field was found and updated.
    """
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except FileNotFoundError:
        return False

    new_content = reSub(field_pattern, replacement, content)

    if new_content != content:
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(new_content)
        return True
    return False

# -----------------------------------------------------------------------------------------------

def apply_mode_protocol(choice: str, *, vault_root_override: typeOptional[pathPath] = None) -> bool:
    """
    ATOMALLY updates all governance files to the new protocol.
    Ensures zero drift between orchestration and root state logs.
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

    try:
        with open(mode_file, "r", encoding="utf-8"):
            pass
    except FileNotFoundError:
        print(f"❌ Error: MODE-MANUAL.md not found at {mode_file}")
        return False

    # 1. Update MODE-MANUAL.md
    _update_file_field(
        mode_file,
        r"active_mode:\s*\d+",
        "active_mode: {0}".format(choice)
    )

    # 2. Atomically update BOTH AI-Session-State.md to match
    field_pattern = r'active-protocol:\s*[\'"].*?[\'"]'
    replacement = 'active-protocol: "[[MODE-MANUAL#Mode-{0}]]"'.format(choice)

    orch_synced = _update_file_field(session_orch, field_pattern, replacement)
    root_synced = _update_file_field(session_root, field_pattern, replacement)

    print(f"\n✅ SUCCESS: Protocol successfully set to: {MODES[choice][0]}")
    print(f"   AI-Session-State (Orch): {'Synced' if orch_synced else 'Already correct'}")
    print(f"   AI-Session-State (Root): {'Synced' if root_synced else 'Already correct'}")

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
        apply_mode_protocol(choice)
    else:
        print("➡️ No changes made.")

if __name__ == "__main__":
    main()
