#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Sovereignty Engine and Centralized Knowledge Validation Library.
Enforces YAML frontmatter schema, Obsidian tag taxonomy, and cross-reference integrity
across the Bastien-Antigravity ecosystem notes.

DATA FLOW:
1. Indexes workspace markdown files and builds link/stem registries.
2. Loads canonical tag taxonomy from 07-Core-KMS/tag_taxonomy.md.
3. Evaluates document frontmatter against REQUIRED_YAML keys.
4. Validates Obsidian tags and wikilinks against indexed notes.
5. Returns structured error and warning collections.

KEY PARAMETERS:
- taxonomy_path: Optional path to tag_taxonomy.md.
- workspace_root: Optional path to workspace parent folder.
"""
from os import W_OK as osWOk, access as osAccess, chmod as osChmod, walk as osWalk
from os.path import relpath as osPathRelPath
from pathlib import Path as pathlibPath, PureWindowsPath as pathlibPureWindowsPath
from re import (
    DOTALL as reDotall,
    IGNORECASE as reIgnorecase,
    findall as reFindall,
    match as reMatch,
    search as reSearch,
    sub as reSub,
)
from typing import Dict as typeDict, Optional as typeOptional

from lib.orchestration_lib import resolve_vault_and_workspace

try:
    from yaml import dump as yamlDump, safe_load as yamlSafeLoad
except ImportError:
    yamlDump = None
    yamlSafeLoad = None

# -----------------------------------------------------------------------------------------------

class Sovereignty:
    # --- Configuration ---
    REQUIRED_YAML = ["microservice", "type", "status"]
    MANDATORY_TAG_ROOTS = ["#type/", "#state/"]
    TRANSVERSAL_TAG_ROOTS = ["#tech/", "#tier/", "#zone/"]
    
    # -----------------------------------------------------------------------------------------------

    def __init__(self, taxonomy_path: typeOptional[pathlibPath] = None, workspace_root: typeOptional[pathlibPath] = None):
        self.errors = []
        self.warnings = []
        self.file_errors = {}
        self.file_warnings = {}
        self.current_file = None
        self.valid_tags = set()
        self.valid_stems = set()
        self.valid_paths = set()

        resolved_vault, resolved_workspace = resolve_vault_and_workspace(__file__)
        self.vault_root = resolved_vault

        # Determine workspace root (defaults to parent of vault)
        if workspace_root is None:
            self.workspace_root = resolved_workspace
        else:
            self.workspace_root = pathlibPath(workspace_root)

        self._index_workspace()

        if taxonomy_path and taxonomy_path.exists():
            self._load_taxonomy(taxonomy_path)

    def _index_workspace(self):
        exclude_dirs = {
            ".git", ".obsidian", ".gemini", ".claude", ".codex", ".deepseek",
            "experiments", "node_modules", ".venv", "venv", "11-Code-Doc",
            "dist-packages", "site-packages", "__pycache__", "target", "build"
        }
        for root, dirs, files in osWalk(self.workspace_root):
            # Prune directories in-place to avoid traversing ignored folders
            dirs[:] = [d for d in dirs if d not in exclude_dirs and not d.startswith(".")]

            for file in files:
                path = pathlibPath(root) / file
                self.valid_stems.add(path.stem)
                self.valid_paths.add(file)
                if path.is_relative_to(self.workspace_root):
                    rel_path = path.relative_to(self.workspace_root).as_posix()
                    self.valid_paths.add(rel_path)

    def _load_taxonomy(self, path: pathlibPath):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()
                # Find all #tag/ or #tag patterns
                found = reFindall(r'#[\w/-]+', content)
                for t in found:
                    self.valid_tags.add(t)
        except Exception as e:
            self.log_warning(f"Could not load taxonomy from {path}: {e}")

    def log_error(self, message: str):
        self.errors.append(message)
        if self.current_file:
            # Normalize path for reporting
            file_key = str(self.current_file)
            self.file_errors.setdefault(file_key, []).append(message)

    def log_warning(self, message: str):
        self.warnings.append(message)
        if self.current_file:
            # Normalize path for reporting
            file_key = str(self.current_file)
            self.file_warnings.setdefault(file_key, []).append(message)

    # --- Validation Methods ---

    def validate_frontmatter(self, content: str, file_name: str) -> bool:
        """Checks for mandatory YAML frontmatter fields."""
        if not content.startswith("---"):
            self.log_error(f"[{file_name}] Missing YAML frontmatter.")
            return False

        parts = content.split("---", 2)
        if len(parts) < 3:
            self.log_error(f"[{file_name}] Malformed YAML frontmatter.")
            return False

        yaml_block = parts[1]
        missing = [f for f in self.REQUIRED_YAML if f"{f}:" not in yaml_block]
        
        for field in missing:
            self.log_error(f"[{file_name}] Missing mandatory field: '{field}'")

        source_path_valid = True
        for raw_line in yaml_block.splitlines():
            stripped_line = raw_line.strip()
            if stripped_line.startswith("source_path:"):
                raw_val = stripped_line.split(":", 1)[1].strip().strip("'\"")
                if raw_val:
                    pw = pathlibPureWindowsPath(raw_val)
                    has_dot_seg = (
                        raw_val == "."
                        or raw_val.startswith(("./", ".\\"))
                        or raw_val.endswith(("/.", "\\."))
                        or "/./" in raw_val
                        or "\\.\\" in raw_val
                    )
                    if (
                        bool(pw.anchor)
                        or "://" in raw_val
                        or ".." in pw.parts
                        or has_dot_seg
                    ):
                        self.log_error(
                            f"[{file_name}] Invalid frontmatter source_path '{raw_val}' "
                            "(must be workspace-relative; absolute paths, URLs, and path traversal are forbidden)."
                        )
                        source_path_valid = False
                break

        return len(missing) == 0 and source_path_valid

    def validate_taxonomy(self, content: str, file_name: str):
        """Ensures mandatory and transversal tags are present."""
        # 1. Mandatory Roots
        for tag_root in self.MANDATORY_TAG_ROOTS:
            if tag_root not in content:
                self.log_warning(f"[{file_name}] Missing recommended taxonomy tag: '{tag_root}'")
        
        # 2. Transversal Trinity (Need at least one of these)
        if not any(t in content for t in self.TRANSVERSAL_TAG_ROOTS):
            self.log_error(f"[{file_name}] TRANSVERSAL ERROR: File must have at least one #tech/, #tier/, or #zone/ tag.")

    def validate_isolation_zone(self, repo_path: pathlibPath, repo_name: str) -> bool:
        """Checks for the presence and structure of the isolation zone."""
        is_brain = (repo_name == self.vault_root.name)
        zone_name = "99-Humans" if is_brain else "quick-overview"
        zone_dir = repo_path / zone_name
        
        if not zone_dir.exists():
            self.log_error(f"[{repo_name}] Missing mandatory isolation zone: {zone_name}")
            return False
            
        # Define mandatory files for the zone
        if is_brain:
            # Brain only requires the core dashboards
            mandatory = ["Sprint-Dashboard.md", "Domain-Dashboard.md"]
        else:
            # Microservices require the full structural quartet
            mandatory = [
                "Architecture-Overview.md", 
                "Features-Behavior.md", 
                "Testing-Playbook.md", 
                "General-Misc.md"
            ]
            
        success = True
        for filename in mandatory:
            if not (zone_dir / filename).exists():
                self.log_error(f"[{repo_name}] Missing file in {zone_name}: {filename}")
                success = False
        
        return success

    def validate_links(self, content: str, file_name: str):
        """Identifies broken [[Links]], ignoring those inside code blocks."""
        # Strip fenced code blocks (```vba ... ```) and inline code blocks (`code`)
        clean_content = reSub(r'```.*?```', '', content, flags=reDotall)
        clean_content = reSub(r'`[^`\n]+`', '', clean_content)

        # Extract [[Link]] or [[Link|Alias]]
        links = reFindall(r'\[\[([^|\]]+)(?:\|[^\]]*)?\]\]', clean_content)

        for link in links:
            raw_link = link.strip()
            # Strip anchor if present (e.g., filename#anchor -> filename)
            if "#" in raw_link:
                raw_link = raw_link.split("#", 1)[0]
            clean_link = pathlibPureWindowsPath(raw_link).as_posix() if raw_link else ""

            link_stem = pathlibPath(clean_link).stem
            
            # Check against stems, full relative paths, or exact filenames
            if clean_link in self.valid_stems or clean_link in self.valid_paths or link_stem in self.valid_stems:
                continue
                
            # If it's a direct file reference with extension
            if any(clean_link.endswith(ext) for ext in [".md", ".json"]):
                # This would need a full file list to be perfect, 
                # for now we flag it if not in paths
                if clean_link not in self.valid_paths:
                    self.log_error(f"[{file_name}] Broken link: [[{link}]]")
            else:
                # Assume .md if no extension
                if f"{clean_link}.md" not in self.valid_paths:
                    self.log_error(f"[{file_name}] Broken link: [[{link}]]")

    def validate_telemetry(self, content: str, file_name: str, file_path: typeOptional[pathlibPath] = None):
        """Ensures Role Prompts and runtime agent skills carry the mandatory [SCAN] telemetry block."""
        target_path = file_path or self.current_file
        if target_path is None:
            return
        parts = target_path.parts
        in_role_prompts = (
            "Role-Prompts" in parts
            and (
                file_name.startswith("Prompt-")
                or file_name.endswith("-Specialist.md")
                or file_name == "Mister-Straight-to-Goal.md"
            )
        )
        in_agent_skills = ".agents" in parts and "skills" in parts and target_path.name == "SKILL.md"
        if in_role_prompts or in_agent_skills:
            if "[SCAN]" not in content:
                self.log_error(f"[{file_name}] Role definition missing mandatory [SCAN] telemetry block.")

    def validate_utc_mandate(self, content: str, file_name: str):
        """Heuristic check for prohibited local time references outside normative prohibition docs."""
        clean_content = reSub(r'```.*?```', '', content, flags=reDotall)
        clean_content = reSub(r'`[^`\n]+`', '', clean_content)
        local_time_patterns = [
            r'\d{1,2}:\d{2}\s*(?:AM|PM)(?!.*UTC)',
            r'\bLocal Time\b',
            r'\bHeure locale\b',
        ]
        prohibition_markers = (
            r'\b(?:zero|no|never|prohibit\w*|forbid\w*|avoid|ambiguous|anti-pattern|mandate|ban(?:ned)?|naive)\b'
        )
        in_prohibited_list = False
        for raw_line in clean_content.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                in_prohibited_list = False
                continue
            if reSearch(prohibition_markers, raw_line, reIgnorecase):
                if stripped.endswith(":"):
                    in_prohibited_list = True
                continue
            if in_prohibited_list and raw_line[:1].isspace():
                continue
            in_prohibited_list = False
            for pattern in local_time_patterns:
                if reSearch(pattern, raw_line, reIgnorecase):
                    self.log_warning(f"[{file_name}] Potential 'Local Time' detected. Ensure UTC mandate is followed.")
                    return

    def validate_session_state(self, content: str, file_name: str):
        """Checks for Mission-ID in session states."""
        if "AI-Session-State" in file_name:
            if not reSearch(r'Mission-ID:|Trace-ID:|X-Bastien-Mission-ID', content, reIgnorecase):
                self.log_error(f"[{file_name}] Session state entry missing Mission/Trace ID.")

    def validate_orphan_tags(self, content: str, file_name: str):
        """Identifies tags not defined in the taxonomy, ignoring hex colors and code blocks."""
        if not self.valid_tags:
            return

        # Strip fenced code blocks (```vba ... ```) and inline code blocks (`code`)
        clean_content = reSub(r'```.*?```', '', content, flags=reDotall)
        clean_content = reSub(r'`[^`\n]+`', '', clean_content)

        # Strip internal markdown links to avoid matching section anchors like [[File#Section]]
        clean_content = reSub(r'\[\[.*?\]\]', '', clean_content)

        tags = reFindall(r'#([\w/-]+)', clean_content)
        for t in tags:
            full_tag = f"#{t}"

            # Skip hex colors (3 or 6 hex digits)
            if reMatch(r'^[0-9a-fA-F]{3}$|^[0-9a-fA-F]{6}$', t):
                continue

            # Check if valid
            is_valid = False
            for v in self.valid_tags:
                if full_tag == v or (v.endswith("/") and full_tag.startswith(v)):
                    is_valid = True
                    break

            if not is_valid:
                self.log_warning(f"[{file_name}] Orphan tag detected: {full_tag}")

    def is_ignored_by_firewall(self, path: pathlibPath, ignore_ai_tag: bool = False) -> bool:
        """Checks if a path is ignored by context firewalls (.aiignore etc) or carries the #ai/ignore tag."""
        try:
            current = path.resolve()
            root = self.workspace_root.resolve()
            check_dir = current if current.is_dir() else current.parent
            while True:
                for ignore_name in [".aiignore", ".geminiignore", ".mcpignore"]:
                    if (check_dir / ignore_name).exists():
                        return True
                if check_dir == root or check_dir.parent == check_dir:
                    break
                check_dir = check_dir.parent
        except OSError as exc:
            self.log_warning(f"Firewall directory walk skipped for {path}: {exc}")

        if ignore_ai_tag:
            return False

        try:
            if path.suffix == ".md":
                with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                    head = f.read(1000)
                    if '#ai/ignore' in head:
                        return True
        except (FileNotFoundError, IsADirectoryError):
            return False
        except OSError as exc:
            self.log_warning(f"Firewall header inspection skipped for {path}: {exc}")
        return False

    # --- Orchestration ---

    def audit_file(self, path: pathlibPath):
        """Runs the full suite against a single file."""
        if not path.suffix == ".md":
            return

        if "11-Code-Doc" in path.parts:
            return

        if self.is_ignored_by_firewall(path, ignore_ai_tag=True):
            return

        self.current_file = path
        try:
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()

            file_name = path.name

            self.validate_frontmatter(content, file_name)
            self.validate_taxonomy(content, file_name)
            self.validate_orphan_tags(content, file_name)
            self.validate_links(content, file_name)
            self.validate_telemetry(content, file_name, path)
            self.validate_utc_mandate(content, file_name)
            self.validate_session_state(content, file_name)
            self.validate_placeholders(content, file_name)
            self.validate_hardcoded_paths(content, file_name)

        except Exception as e:
            self.log_error(f"Failed to read {path.name}: {str(e)}")
        finally:
            self.current_file = None

    def validate_placeholders(self, content: str, file_name: str):
        """Ensures that template placeholders like {{microservice}} are resolved outside code blocks."""
        clean_content = reSub(r'```.*?```', '', content, flags=reDotall)
        clean_content = reSub(r'`[^`\n]+`', '', clean_content)
        placeholders = reFindall(r'\{\{[\w-]+\}\}', clean_content)
        if placeholders:
            for p in placeholders:
                self.log_error(f"[{file_name}] Unresolved placeholder detected: {p}")

    def validate_hardcoded_paths(self, content: str, file_name: str):
        """Ensures that no hardcoded absolute local paths are used in links."""
        matches = reFindall(r'(\bfile:///Users/[^\s)\]\n\r]+|\b/Users/[^\s)\]\n\r]+|\bfile:///home/[^\s)\]\n\r]+|\b/home/[^\s)\]\n\r]+)', content)
        if matches:
            for m in matches:
                self.log_error(f"[{file_name}] Hardcoded absolute path detected: {m}")

    def auto_fix_file(self, path: pathlibPath):
        """Fixes taxonomy issues, enforces YAML frontmatter schema, and automatically converts absolute links to relative ones."""
        if not path.suffix == ".md":
            return

        if "11-Code-Doc" in path.parts:
            return

        if self.is_ignored_by_firewall(path, ignore_ai_tag=True):
            return

        if yamlDump is None or yamlSafeLoad is None:
            self.log_warning("PyYAML not installed — frontmatter auto-fix skipped. Run: pip install pyyaml")
            return
            
        self.current_file = path
        try:
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()
                
            original_content = content
            
            # 1. Enforce YAML Frontmatter Schema
            # Zone metadata defaults mapping (from Hardening-YAML)
            zone_map = {
                "00-AI-Orchestration": {"type": "governance", "status": "active"},
                "01-Strategic-Nexus": {"type": "strategy", "status": "active"},
                "02-Business-BDD": {"type": "spec", "status": "frozen"},
                "03-Tech-Stack": {"type": "architecture", "status": "active"},
                "04-Rapid-Prototyping": {"type": "experiment", "status": "fluid"},
                "05-Fleet-Operation": {"type": "fleet-op", "status": "active"},
                "06-Microservices": {"type": "hub", "status": "active"},
                "07-Core-KMS": {"type": "kms", "status": "active"},
                "08-Squad-Agent": {"type": "automation", "status": "active"},
            }
            
            vault_root = self.vault_root
            try:
                rel_path = path.relative_to(vault_root)
            except ValueError:
                try:
                    rel_path = path.relative_to(self.workspace_root)
                    if rel_path.parts and rel_path.parts[0] == self.vault_root.name:
                        rel_path = pathlibPath(*rel_path.parts[1:])
                except ValueError:
                    rel_path = pathlibPath(path.name)

            parts = rel_path.parts
            zone = parts[0] if parts else ""
            defaults = zone_map.get(zone, {"type": "note", "status": "active"})

            # Determine microservice
            microservice = self.vault_root.name
            if zone == "06-Microservices" and len(parts) > 1:
                hub_match = reSearch(r"([\w-]+)-Hub", parts[-1])
                if hub_match:
                    microservice = hub_match.group(1).lower()
            elif zone == "02-Business-BDD" and len(parts) > 2 and parts[1] == "02-Behavior-Specs":
                microservice = parts[2]

            data = {}
            body = content

            has_fm = content.startswith("---")
            if has_fm:
                fm_parts = content.split("---", 2)
                if len(fm_parts) >= 3:
                    yaml_block = fm_parts[1]
                    body = fm_parts[2]

                    try:
                        parsed = yamlSafeLoad(yaml_block)
                    except Exception as parse_err:
                        self.log_error(f"[{path.name}] Auto-fix skipped to preserve malformed YAML frontmatter: {parse_err}")
                        return
                    if parsed is None:
                        data = {}
                    elif isinstance(parsed, dict):
                        data = parsed
                    else:
                        self.log_error(f"[{path.name}] Auto-fix skipped: YAML frontmatter root is not a mapping.")
                        return
            
            # Ensure mandatory fields
            if not isinstance(data, dict):
                data = {}
                
            # Inject defaults if missing or empty
            if not data.get("microservice"):
                data["microservice"] = microservice
            if not data.get("type"):
                data["type"] = defaults["type"]
            if not data.get("status"):
                data["status"] = defaults["status"]
                
            # Clean and normalize tags
            tags = data.get("tags", [])
            if not isinstance(tags, list):
                tags = [tags] if tags else []
                
            new_tags = []
            for tag in tags:
                if not tag or str(tag).lower() == 'null':
                    continue
                tag_str = str(tag).strip().replace("\\", "").strip("'\"")
                if not tag_str.startswith("#"):
                    if tag_str.startswith("domain/"):
                        tag_str = "#" + tag_str
                    elif tag_str.startswith("/"):
                        tag_str = "#" + tag_str[1:]
                    else:
                        tag_str = "#" + tag_str
                new_tags.append(tag_str)
                
            # Ensure #service tag is present if microservice is set
            service_tag = f"#service/{data['microservice']}"
            if service_tag not in new_tags:
                new_tags.append(service_tag)
                
            # Ensure type tag is present if type is set
            type_tag = f"#type/{data['type']}"
            if type_tag not in new_tags:
                new_tags.append(type_tag)
                
            # Ensure status tag is present if status is set
            status_tag = f"#state/{data['status']}"
            if status_tag not in new_tags:
                new_tags.append(status_tag)
                
            # Ensure at least one transversal tag (#tech/, #tier/, #zone/) is present
            if not any(t in str(tag) for t in ["#tech/", "#tier/", "#zone/"] for tag in new_tags):
                new_tags.append("#zone/3-fleet")
                
            # Remove duplicate tags while preserving order
            seen = set()
            dedup_tags = []
            for t in new_tags:
                if t not in seen:
                    seen.add(t)
                    dedup_tags.append(t)
            data["tags"] = dedup_tags
            
            # Serialize yaml with a clean structured style
            new_yaml = yamlDump(data, default_flow_style=False, sort_keys=False, allow_unicode=True)
            content = f"---\n{new_yaml}---{body}"

            # 2. Auto-fix absolute links to dynamic relative links
            absolute_links = reFindall(r'\[([^\]]*)\]\((file:///Users/[^\s)\]]+|/Users/[^\s)\]]+|file:///home/[^\s)\]]+|/home/[^\s)\]]+)\)', content)
            for text, target_url in absolute_links:
                clean_path_str = target_url.replace("file://", "")
                target_path = pathlibPath(clean_path_str).resolve()
                if target_path.exists():
                    rel_path = osPathRelPath(target_path, path.parent)
                    rel_path_str = pathlibPath(rel_path).as_posix()
                    old_link = f"[{text}]({target_url})"
                    new_link = f"[{text}]({rel_path_str})"
                    content = content.replace(old_link, new_link)

            if content != original_content:
                # Handle potential read-only files by temporarily adding write permissions
                is_readonly = not osAccess(path, osWOk)
                if is_readonly:
                    try:
                        osChmod(path, 0o644)
                    except OSError as exc:
                        self.log_warning(f"Could not make {path.name} writable: {exc}")

                with open(path, 'w', encoding='utf-8') as f:
                    f.write(content)

                if is_readonly:
                    try:
                        osChmod(path, 0o444)
                    except OSError as exc:
                        self.log_warning(f"Could not restore read-only mode on {path.name}: {exc}")

        except Exception as e:
            self.log_warning(f"Auto-fix failed for {path.name}: {str(e)}")
        finally:
            self.current_file = None

    def get_report(self) -> typeDict:
        return {
            "errors": self.errors,
            "warnings": self.warnings,
            "success": len(self.errors) == 0,
            "file_errors": self.file_errors,
            "file_warnings": self.file_warnings
        }

