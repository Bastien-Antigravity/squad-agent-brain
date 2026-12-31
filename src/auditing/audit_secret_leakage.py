#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Ecosystem Secret Leakage and Plaintext Parameter Auditor.
Scans configurations, manifests, and log files across the Bastien-Antigravity fleet to guarantee:
  1. No sensitive parameter (token, password, secret, chat_id, api_key) is stored in plaintext in YAML/JSON configs.
  2. All secret configuration values are strictly wrapped in ENC(...) tokens.
  3. No decrypted secret value or sensitive credential appears in plaintext inside log files.
  4. Optionally scrubs historical log files of leaked credentials.

DATA FLOW:
1. Loads configuration files (native.yaml, config-server.yaml, config_store.json) and audits for plaintext secrets.
2. Resolves active RSA private key and decrypts known secrets in memory.
3. Scans active log files in the ecosystem for occurrences of decrypted plaintext secrets.
4. Generates structured findings report and returns exit status (0 = SECURE, 1 = LEAK_DETECTED).
5. If --scrub is supplied, scrubs and redacts detected leaks from target log files.

KEY PARAMETERS:
- workspace_root: Root directory of the Bastien-Antigravity ecosystem.
- priv_key_path: Path to the sovereign RSA private key (/etc/bastien/private.pem).
- scrub: When True, overwrites leaked instances in log files with [REDACTED_SECRET].
"""

from argparse import ArgumentParser as argArgumentParser
from base64 import b64decode as base64B64decode
from hashlib import sha256 as hashlibSha256
from json import dumps as jsonDumps, loads as jsonLoads
from os import environ as osEnviron, replace as osReplace, walk as osWalk
from pathlib import Path as pathlibPath
from re import IGNORECASE as reIgnoreCase, compile as reCompile, escape as reEscape, match as reMatch, search as reSearch
from subprocess import DEVNULL as subprocessDEVNULL, PIPE as subprocessPIPE, Popen as subprocessPopen, run as subprocessRun
from sys import exit as sysExit
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

# -----------------------------------------------------------------------------------------------

SENSITIVE_KEY_REGEX = reCompile(
    r"^(token|password|secret|chat_id|chatid|auth_token|api_key|apikey|private_key)$|"
    r"(_token|_password|_secret|_chatid|_chat_id|_api_key|_apikey)$",
    reIgnoreCase
)

IGNORED_LOG_DIRS = {
    ".git", ".venv", "venv", "node_modules", "target", "obj", "dist", "build", ".rag_cache", "__pycache__"
}

BINARY_OR_ARCHIVE_SUFFIXES = frozenset({
    ".gz", ".zip", ".tar", ".tgz", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp",
    ".pdf", ".woff", ".woff2", ".ttf", ".eot", ".so", ".dylib", ".dll", ".exe", ".bin",
    ".o", ".a", ".pyc", ".db", ".sqlite",
})

PROHIBITED_STAGED_FILENAMES = frozenset({
    ".env", ".env.local", ".env.production", ".env.development",
    "id_rsa", "id_ed25519", "credentials.json",
})

PROHIBITED_STAGED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")

DUMMY_SECRET_MARKERS = (
    "EXAMPLE", "DUMMY", "FAKE", "PLACEHOLDER", "TEST_TOKEN", "TESTKEY",
    "00000000", "XXXXXXXX", "REDACTED", "CHANGEME", "YOUR_",
    "1234567890ABCDEF", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "-TEST-",
)

SOURCE_SECRET_PATTERNS = (
    ("PLAINTEXT_PRIVATE_KEY", reCompile(r"-----BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+|DSA\s+|PRIVATE\s+)?PRIVATE\s+KEY-----")),
    ("HARDCODED_GITHUB_TOKEN", reCompile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255}\b")),
    ("HARDCODED_GITHUB_TOKEN", reCompile(r"\bgithub_pat_[A-Za-z0-9_]{50,255}\b")),
    ("HARDCODED_GCP_API_KEY", reCompile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("HARDCODED_AWS_KEY", reCompile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("HARDCODED_BOT_TOKEN", reCompile(r"\bxox[baprs]-[0-9A-Za-z-]{24,}\b")),
    ("HARDCODED_BOT_TOKEN", reCompile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b")),
    ("HARDCODED_LLM_API_KEY", reCompile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{32,}\b")),
)

# -----------------------------------------------------------------------------------------------

def _safe_is_dir(path: pathlibPath) -> bool:
    """Returns True if path is an accessible directory; returns False on PermissionError/OSError."""
    try:
        return path.is_dir()
    except OSError:
        return False


def _safe_is_file(path: pathlibPath) -> bool:
    """Returns True if path is an accessible regular file; returns False on PermissionError/OSError."""
    try:
        return path.is_file()
    except OSError:
        return False

# -----------------------------------------------------------------------------------------------

class SecretLeakAuditor:
    Name = "SecretLeakAuditor"

    def __init__(self, *, workspace_root: pathlibPath, priv_key_path: typeOptional[pathlibPath] = None):
        self.workspace_root = workspace_root
        self.priv_key_paths: typeList[pathlibPath] = self._resolve_private_keys(explicit_key=priv_key_path)
        self.priv_key_path: typeOptional[pathlibPath] = self.priv_key_paths[0] if self.priv_key_paths else None

    def _resolve_private_keys(self, *, explicit_key: typeOptional[pathlibPath] = None) -> typeList[pathlibPath]:
        """Resolves sovereign and Phase 2 per-service scoped RSA private keys strictly outside Git."""
        candidates: typeList[pathlibPath] = []
        if explicit_key and _safe_is_file(explicit_key):
            candidates.append(explicit_key)
        env_key_path = osEnviron.get("BASTIEN_PRIVATE_KEY_PATH")
        if env_key_path:
            try:
                p = pathlibPath(env_key_path).expanduser().resolve()
            except OSError:
                p = None
            if p and _safe_is_file(p) and p not in candidates:
                candidates.append(p)
        env_keys_dir = osEnviron.get("BASTIEN_KEYS_DIR")
        key_dirs = [
            pathlibPath(env_keys_dir).expanduser() if env_keys_dir else None,
            pathlibPath("/etc/bastien/keys"),
            pathlibPath.home() / ".bastien" / "keys",
        ]
        for kd in key_dirs:
            if kd and _safe_is_dir(kd):
                try:
                    pems = sorted(kd.glob("*.pem"))
                except OSError:
                    continue
                for pem in pems:
                    if _safe_is_file(pem) and pem not in candidates:
                        candidates.append(pem)
        for fallback in (pathlibPath("/etc/bastien/private.pem"), pathlibPath.home() / ".bastien" / "keys" / "private.pem"):
            if _safe_is_file(fallback) and fallback not in candidates:
                candidates.append(fallback)
        return candidates

    def decrypt_secret(self, *, cipher_str: str) -> typeOptional[str]:
        if not self.priv_key_paths:
            return None
        m = reSearch(r"ENC\(([^)]+)\)", cipher_str)
        if not m:
            return None
        raw_b64 = m.group(1).strip()
        try:
            data = base64B64decode(raw_b64)
        except Exception:
            return None
        for key_path in self.priv_key_paths:
            if not _safe_is_file(key_path):
                continue
            try:
                p = subprocessPopen(
                    ["openssl", "pkeyutl", "-decrypt", "-inkey", str(key_path), "-pkeyopt", "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"],
                    stdin=subprocessPIPE, stdout=subprocessPIPE, stderr=subprocessDEVNULL
                )
                out, _ = p.communicate(input=data)
                if p.returncode == 0:
                    return out.decode("utf-8", errors="replace")
            except OSError:
                continue
        return None

    def audit_config_files(self, *, include_runtime_store: bool = True) -> typeList[typeDict[str, typeAny]]:
        violations: typeList[typeDict[str, typeAny]] = []
        target_configs: typeList[pathlibPath] = []
        deploy_modes = self.workspace_root / "docker-deployment" / "modes"
        for mode_name in ("local", "docker", "production"):
            cfg_dir = deploy_modes / mode_name / "config"
            if cfg_dir.is_dir():
                target_configs.extend(sorted(cfg_dir.rglob("*.yaml")))
        if include_runtime_store:
            cs_store = self.workspace_root / "config-server" / "bin" / "config_store.json"
            if cs_store.exists():
                target_configs.append(cs_store)

        for cfg_path in target_configs:
            if not cfg_path.exists():
                continue
            try:
                content = cfg_path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue

            for idx, line in enumerate(content.splitlines(), start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or stripped.startswith("//"):
                    continue

                if ":" not in stripped:
                    continue

                parts = stripped.split(":", 1)
                key = parts[0].strip().strip('"\'')
                val = parts[1].strip().rstrip(",").strip().strip('"\'')

                if not SENSITIVE_KEY_REGEX.search(key):
                    continue

                if not val or val == '""' or val == "''":
                    continue

                if "${" in val:
                    m = reMatch(r"^\$\{([^}:]+)(?::[-?]?(.*))?\}$", val)
                    if m:
                        default_part = m.group(2) if m.group(2) is not None else ""
                        default_part = default_part.strip().rstrip(",").strip().strip('"\'')
                        if not default_part or (default_part.startswith("ENC(") and default_part.endswith(")")):
                            continue
                        violations.append({
                            "file": str(cfg_path),
                            "line": idx,
                            "key": key,
                            "rule": "UNENCRYPTED_CONFIG_SECRET",
                            "message": f"Sensitive key '{key}' defines a plaintext default value: '{default_part}'. Must use ENC(...) encryption."
                        })
                        continue

                if val.startswith("ENC(") and val.endswith(")"):
                    continue

                violations.append({
                    "file": str(cfg_path),
                    "line": idx,
                    "key": key,
                    "rule": "UNENCRYPTED_CONFIG_SECRET",
                    "message": f"Sensitive key '{key}' has plaintext value '{val}'. Must be encrypted to ENC(...) format."
                })

        return violations

    def extract_known_secrets(self) -> typeDict[str, str]:
        """Decrypts only ENC(...) tokens belonging to sensitive YAML keys (excluding generic usernames/identifiers)."""
        secrets_map: typeDict[str, str] = {}
        native_yaml = self.workspace_root / "docker-deployment" / "modes" / "local" / "config" / "native.yaml"
        if not native_yaml.exists():
            return secrets_map

        try:
            content = native_yaml.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return secrets_map

        enc_re = reCompile(r"ENC\([^)]+\)")
        for raw_line in content.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or ":" not in stripped:
                continue
            key_part = stripped.split(":", 1)[0].strip().strip('"\'')
            if not SENSITIVE_KEY_REGEX.search(key_part):
                continue
            for match in enc_re.finditer(stripped):
                enc_token = match.group(0)
                decrypted = self.decrypt_secret(cipher_str=enc_token)
                if decrypted and len(decrypted.strip()) >= 4:
                    trimmed = decrypted.strip()
                    secrets_map[f"{key_part}:{enc_token[:16]}..."] = trimmed

        return secrets_map

    def _cursor_file_path(self) -> typeOptional[pathlibPath]:
        """Returns the gitignored local incremental cursor path when running inside the fleet workspace."""
        data_dir = self.workspace_root / "obsidian-brain" / "08-Squad-Agent" / "data"
        if data_dir.is_dir():
            return data_dir / ".secret_leak_cursor.json"
        return None

    def _compute_secrets_fingerprint(self, *, known_secrets: typeDict[str, str]) -> str:
        """Computes a non-reversible SHA-256 fingerprint of monitored secrets for cursor invalidation."""
        parts = [
            f"{label}={hashlibSha256(val.encode('utf-8')).hexdigest()}"
            for label, val in sorted(known_secrets.items())
        ]
        return hashlibSha256("\n".join(parts).encode("utf-8")).hexdigest()

    def _load_cursor(self, *, cursor_path: typeOptional[pathlibPath]) -> typeDict[str, typeAny]:
        if cursor_path is None:
            return {}
        try:
            data = jsonLoads(cursor_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_cursor(self, *, cursor_path: typeOptional[pathlibPath], cursor: typeDict[str, typeAny]) -> None:
        if cursor_path is None:
            return
        tmp_path = cursor_path.with_name(f".{cursor_path.name}.tmp")
        try:
            tmp_path.write_text(jsonDumps(cursor, indent=2) + "\n", encoding="utf-8")
            osReplace(str(tmp_path), str(cursor_path))
        except OSError:
            tmp_path.unlink(missing_ok=True)

    def _chunk_stream_has_candidate(
        self,
        *,
        log_file: pathlibPath,
        start_offset: int,
        combined_re: typeAny,
        overlap: int,
        chunk_size: int = 1048576,
    ) -> bool:
        """Streams raw bytes in 1 MiB chunks with boundary overlap using a single C-level bytes regex."""
        tail = b""
        with open(log_file, "rb") as fh:
            if start_offset > 0:
                fh.seek(start_offset)
            while True:
                buf = fh.read(chunk_size)
                if not buf:
                    break
                window = tail + buf
                if combined_re.search(window):
                    return True
                tail = window[-overlap:] if overlap > 0 and len(window) > overlap else window
        return False

    def audit_log_files(
        self,
        *,
        known_secrets: typeDict[str, str],
        scrub: bool = False,
        include_rotated: bool = False,
        full_scan: bool = False,
        cursor_path: typeOptional[pathlibPath] = None,
    ) -> typeList[typeDict[str, typeAny]]:
        """
        Streams active log files in 1 MiB binary chunks with an incremental (inode, byte_offset, secrets_hash)
        cursor cache and emits compact 1-record-per-(file, secret) aggregated summaries (zero token burn).
        """
        violations: typeList[typeDict[str, typeAny]] = []
        if not known_secrets:
            return violations

        rotated_re = reCompile(r"\.log\.\d+$")
        log_files: typeList[pathlibPath] = []
        for root, dirs, files in osWalk(str(self.workspace_root)):
            rel_parts = pathlibPath(root).relative_to(self.workspace_root).parts
            if len(rel_parts) >= 4:
                dirs.clear()
            dirs[:] = [d for d in dirs if d not in IGNORED_LOG_DIRS and not d.startswith(".")]
            for f in files:
                if f.endswith(".log"):
                    log_files.append(pathlibPath(root) / f)
                elif (include_rotated or scrub) and rotated_re.search(f):
                    log_files.append(pathlibPath(root) / f)

        secret_bytes = sorted({val.encode("utf-8") for val in known_secrets.values() if val}, key=len, reverse=True)
        if not secret_bytes:
            return violations
        combined_re = reCompile(b"|".join(reEscape(sb) for sb in secret_bytes))
        overlap = max(len(sb) for sb in secret_bytes) + 32

        active_cursor_path = cursor_path if cursor_path is not None else self._cursor_file_path()
        secrets_fp = self._compute_secrets_fingerprint(known_secrets=known_secrets)
        cursor_data = {} if (full_scan or scrub) else self._load_cursor(cursor_path=active_cursor_path)
        cursor_dirty = False

        common_identifiers = {
            "admin", "dbuser", "user", "root", "postgres", "bastien",
            "obsidiandb", "localhost", "127.0.0.1", "password",
        }

        for log_file in log_files:
            try:
                st = log_file.stat()
            except OSError:
                continue
            file_key = str(log_file.resolve())
            prev_entry = cursor_data.get(file_key, {}) if isinstance(cursor_data.get(file_key), dict) else {}
            start_offset = 0
            if (
                not full_scan
                and not scrub
                and prev_entry.get("inode") == st.st_ino
                and prev_entry.get("secrets_hash") == secrets_fp
                and isinstance(prev_entry.get("offset"), int)
                and 0 <= prev_entry["offset"] <= st.st_size
            ):
                if prev_entry["offset"] == st.st_size:
                    continue
                start_offset = max(0, prev_entry["offset"] - overlap)

            # 1. Fast C-level streaming binary chunk scan (zero UTF-8 decode on clean chunks)
            try:
                has_candidate = self._chunk_stream_has_candidate(
                    log_file=log_file,
                    start_offset=start_offset,
                    combined_re=combined_re,
                    overlap=overlap,
                )
            except OSError:
                continue

            if not has_candidate:
                if active_cursor_path is not None:
                    cursor_data[file_key] = {
                        "inode": st.st_ino,
                        "offset": st.st_size,
                        "secrets_hash": secrets_fp,
                    }
                    cursor_dirty = True
                continue

            # 2. Candidate hit: inspect matched lines, scrub if requested, and aggregate to 1 summary per (file, secret)
            try:
                raw_bytes = log_file.read_bytes()
            except OSError:
                continue
            matched_secrets = {label: val for label, val in known_secrets.items() if val.encode("utf-8") in raw_bytes}
            if not matched_secrets:
                continue

            content = raw_bytes.decode("utf-8", errors="replace")
            lines = content.splitlines()
            file_modified = False
            summary_by_label: typeDict[str, typeDict[str, typeAny]] = {}

            for idx, line in enumerate(lines, start=1):
                for label, secret_val in matched_secrets.items():
                    is_match = False
                    if secret_val.lower() in common_identifiers:
                        if reSearch(rf"(?:password|passwd|pwd|token|secret)\s*[=:]\s*['\"]?{reEscape(secret_val)}['\"]?", line, reIgnoreCase):
                            is_match = True
                    elif len(secret_val) >= 7 and secret_val in line:
                        is_match = True

                    if is_match:
                        masked_line = line.replace(secret_val, "[REDACTED_SECRET]")
                        entry = summary_by_label.get(label)
                        if entry is None:
                            summary_by_label[label] = {
                                "count": 1,
                                "first_line": idx,
                                "last_line": idx,
                                "sample": masked_line[:80],
                            }
                        else:
                            entry["count"] += 1
                            entry["last_line"] = idx
                        if scrub:
                            lines[idx - 1] = masked_line
                            file_modified = True

            for label, agg in summary_by_label.items():
                line_span = (
                    f"L{agg['first_line']}"
                    if agg["first_line"] == agg["last_line"]
                    else f"L{agg['first_line']}-L{agg['last_line']}"
                )
                violations.append({
                    "file": str(log_file),
                    "line": agg["first_line"],
                    "last_line": agg["last_line"],
                    "occurrences": agg["count"],
                    "secret_label": label,
                    "rule": "SECRET_LEAK_IN_LOGS",
                    "message": (
                        f"Plaintext secret leak ({agg['count']} occurrence(s), {line_span}): "
                        f"{agg['sample']}"
                    ),
                })

            if scrub and file_modified:
                try:
                    new_text = "\n".join(lines) + "\n"
                    log_file.write_text(new_text, encoding="utf-8")
                    if active_cursor_path is not None:
                        new_st = log_file.stat()
                        cursor_data[file_key] = {
                            "inode": new_st.st_ino,
                            "offset": new_st.st_size,
                            "secrets_hash": secrets_fp,
                        }
                        cursor_dirty = True
                except OSError:
                    continue
            elif not summary_by_label and active_cursor_path is not None:
                # Candidate bytes were benign common-identifier false hits -> safe to advance cursor
                cursor_data[file_key] = {
                    "inode": st.st_ino,
                    "offset": st.st_size,
                    "secrets_hash": secrets_fp,
                }
                cursor_dirty = True

        if cursor_dirty:
            self._save_cursor(cursor_path=active_cursor_path, cursor=cursor_data)

        return violations

    # -----------------------------------------------------------------------------------------------

    @staticmethod
    def _is_suppressed_or_dummy(*, line: str, prev_line: str, matched_token: str) -> bool:
        """Returns True if line/prev_line carries inline suppression, single-line PEM stub, or dummy token."""
        combined_ctx = f"{prev_line}\n{line}"
        if "safe:ignore" in combined_ctx or "gitleaks:allow" in combined_ctx:
            return True
        if matched_token.startswith("-----BEGIN "):
            start_idx = line.find(matched_token)
            if start_idx != -1:
                body_start = start_idx + len(matched_token)
                end_idx = line.find("-----END ", body_start)
                if end_idx != -1:
                    inner = line[body_start:end_idx].replace("\\n", "").replace("&#10;", "").strip()
                    if len(inner) < 64 or " " in inner:
                        return True
        upper_tok = matched_token.upper()
        return any(marker in upper_tok for marker in DUMMY_SECRET_MARKERS)

    # -----------------------------------------------------------------------------------------------

    @staticmethod
    def _is_prohibited_secret_path(*, rel_path: str) -> bool:
        """Checks whether a tracked or staged path represents a raw secret/key file."""
        p = pathlibPath(rel_path)
        name_lower = p.name.lower()
        if name_lower == ".env.example":
            return False
        if name_lower in PROHIBITED_STAGED_FILENAMES or name_lower.startswith(".env."):
            return True
        return name_lower.endswith(PROHIBITED_STAGED_SUFFIXES)

    # -----------------------------------------------------------------------------------------------

    def _scan_text_line(
        self,
        *,
        file_label: str,
        line_no: int,
        line: str,
        prev_line: str,
        known_secrets: typeDict[str, str],
    ) -> typeList[typeDict[str, typeAny]]:
        """Scans a single source/diff line against high-confidence secret patterns and known secrets."""
        hits: typeList[typeDict[str, typeAny]] = []
        for rule_name, pattern in SOURCE_SECRET_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            token = match.group(0)
            if self._is_suppressed_or_dummy(line=line, prev_line=prev_line, matched_token=token):
                continue
            redacted = f"{token[:6]}...[REDACTED]" if len(token) > 10 else "[REDACTED]"
            hits.append({
                "file": file_label,
                "line": line_no,
                "rule": rule_name,
                "message": f"High-confidence credential/key pattern detected ({redacted}). Remove and revoke/rotate immediately.",
            })

        for label, secret_val in known_secrets.items():
            if len(secret_val) < 12 or secret_val not in line:
                continue
            if self._is_suppressed_or_dummy(line=line, prev_line=prev_line, matched_token=secret_val):
                continue
            hits.append({
                "file": file_label,
                "line": line_no,
                "rule": "HARDCODED_KNOWN_SECRET",
                "message": f"Plaintext value of encrypted secret '{label}' detected in source file.",
            })
        return hits

    # -----------------------------------------------------------------------------------------------

    def _audit_staged_diff(
        self,
        *,
        target_repo: pathlibPath,
        known_secrets: typeDict[str, str],
    ) -> typeList[typeDict[str, typeAny]]:
        """Scans staged filenames and staged added diff lines inside a Git repository."""
        violations: typeList[typeDict[str, typeAny]] = []

        names_res = subprocessRun(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            cwd=str(target_repo),
            capture_output=True,
            text=True,
            check=False,
        )
        if names_res.returncode == 0:
            for rel_str in names_res.stdout.splitlines():
                rel_clean = rel_str.strip()
                if rel_clean and self._is_prohibited_secret_path(rel_path=rel_clean):
                    violations.append({
                        "file": str(target_repo / rel_clean),
                        "line": 1,
                        "rule": "STAGED_SECRET_FILE",
                        "message": f"Prohibited secret/key file staged for commit: '{rel_clean}'.",
                    })

        diff_res = subprocessRun(
            ["git", "diff", "--cached", "-U0", "--no-color"],
            cwd=str(target_repo),
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
        if diff_res.returncode != 0:
            return violations

        current_file = ""
        current_line = 0
        prev_added = ""
        hunk_re = reCompile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")

        for raw_line in diff_res.stdout.splitlines():
            if raw_line.startswith("+++ b/"):
                current_file = raw_line[6:].strip()
                prev_added = ""
                continue
            hunk_m = hunk_re.match(raw_line)
            if hunk_m:
                current_line = int(hunk_m.group(1))
                prev_added = ""
                continue
            if raw_line.startswith("+") and not raw_line.startswith("+++"):
                added_line = raw_line[1:]
                file_label = str(target_repo / current_file) if current_file else str(target_repo)
                violations.extend(
                    self._scan_text_line(
                        file_label=file_label,
                        line_no=max(current_line, 1),
                        line=added_line,
                        prev_line=prev_added,
                        known_secrets=known_secrets,
                    )
                )
                prev_added = added_line
                current_line += 1

        return violations

    # -----------------------------------------------------------------------------------------------

    def _collect_tracked_source_files(self, *, target_repo: pathlibPath) -> typeList[pathlibPath]:
        """Collects tracked files via git ls-files, falling back to a pruned walk when not a git repo."""
        ls_res = subprocessRun(
            ["git", "ls-files"],
            cwd=str(target_repo),
            capture_output=True,
            text=True,
            check=False,
        )
        if ls_res.returncode == 0 and ls_res.stdout.strip():
            return [target_repo / rel.strip() for rel in ls_res.stdout.splitlines() if rel.strip()]

        collected: typeList[pathlibPath] = []
        for root_str, dirs, files in osWalk(str(target_repo)):
            dirs[:] = [d for d in dirs if d not in IGNORED_LOG_DIRS]
            root_p = pathlibPath(root_str)
            for fname in files:
                collected.append(root_p / fname)
        return collected

    # -----------------------------------------------------------------------------------------------

    def audit_source_secrets(
        self,
        *,
        repo_path: typeOptional[pathlibPath] = None,
        staged_only: bool = False,
        known_secrets: typeOptional[typeDict[str, str]] = None,
    ) -> typeList[typeDict[str, typeAny]]:
        """Scans staged git diffs or tracked source files for hardcoded credentials and private keys."""
        target_repo = (repo_path or self.workspace_root).resolve()
        active_known = known_secrets if known_secrets is not None else self.extract_known_secrets()

        if staged_only:
            return self._audit_staged_diff(target_repo=target_repo, known_secrets=active_known)

        violations: typeList[typeDict[str, typeAny]] = []
        for candidate in self._collect_tracked_source_files(target_repo=target_repo):
            if candidate.suffix.lower() in BINARY_OR_ARCHIVE_SUFFIXES or ".min." in candidate.name:
                continue
            try:
                rel_str = candidate.relative_to(target_repo).as_posix()
            except ValueError:
                rel_str = candidate.name

            if self._is_prohibited_secret_path(rel_path=rel_str):
                violations.append({
                    "file": str(candidate),
                    "line": 1,
                    "rule": "TRACKED_SECRET_FILE",
                    "message": f"Prohibited secret/key file tracked in repository: '{rel_str}'.",
                })
                continue

            try:
                if candidate.stat().st_size > 1_048_576:
                    continue
                text = candidate.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue

            prev_line = ""
            for idx, line in enumerate(text.splitlines(), start=1):
                violations.extend(
                    self._scan_text_line(
                        file_label=str(candidate),
                        line_no=idx,
                        line=line,
                        prev_line=prev_line,
                        known_secrets=active_known,
                    )
                )
                prev_line = line

        return violations

# -----------------------------------------------------------------------------------------------

def main() -> None:
    parser = argArgumentParser(description="Audit ecosystem configurations and logs for plaintext secrets and credential leaks.")
    parser.add_argument("--check", action="store_true", help="Exit with code 1 if any secret leaks are found (default behavior).")
    parser.add_argument("--all-logs", action="store_true", help="Also scan rotated archive logs (*.log.1, *.log.2, etc.).")
    parser.add_argument("--full", action="store_true", help="Ignore incremental cursor cache and rescan all logs from byte 0.")
    parser.add_argument("--scrub", action="store_true", help="Automatically scrub leaked secrets from detected log files.")
    parser.add_argument("--staged", action="store_true", help="Scan only staged git diff lines and filenames (fast pre-commit mode).")
    parser.add_argument("--scan-source", action="store_true", help="Also scan tracked repository source files for hardcoded secrets/private keys.")
    parser.add_argument("--repo", type=str, default=None, help="Target repository directory for --staged or --scan-source.")
    parser.add_argument("--json", action="store_true", help="Output results in JSON format.")
    args = parser.parse_args()

    workspace_root = pathlibPath.cwd()
    if not ((workspace_root / "AGENTS.md").is_file() and (workspace_root / "docker-deployment").is_dir()):
        resolved_ws = None
        for anchor in (workspace_root, pathlibPath(__file__).resolve()):
            for parent in (anchor, *anchor.parents):
                if (parent / "AGENTS.md").is_file() and (parent / "docker-deployment").is_dir():
                    resolved_ws = parent
                    break
            if resolved_ws is not None:
                break
        if resolved_ws is not None:
            workspace_root = resolved_ws

    auditor = SecretLeakAuditor(workspace_root=workspace_root)
    known_secrets = auditor.extract_known_secrets()

    if args.staged:
        target_repo = pathlibPath(args.repo).resolve() if args.repo else pathlibPath.cwd().resolve()
        all_violations = auditor.audit_source_secrets(
            repo_path=target_repo,
            staged_only=True,
            known_secrets=known_secrets,
        )
        if args.json:
            print(jsonDumps({"violations": all_violations, "total": len(all_violations)}, indent=2))
            sysExit(1 if all_violations else 0)
        if not all_violations:
            print("✅ Staged Secret Scan: 0 leaked credentials or prohibited secret files.")
            sysExit(0)
        print(f"❌ STAGED SECRET SCAN BLOCKED ({len(all_violations)} violation(s)):")
        for v in all_violations:
            print(f"  ❌ [{v['rule']}] {v['file']}:{v['line']} — {v['message']}")
        sysExit(1)

    config_violations = auditor.audit_config_files()
    log_violations = auditor.audit_log_files(
        known_secrets=known_secrets,
        scrub=args.scrub,
        include_rotated=args.all_logs,
        full_scan=args.full,
    )
    source_violations: typeList[typeDict[str, typeAny]] = []
    if args.scan_source:
        if args.repo:
            source_violations = auditor.audit_source_secrets(
                repo_path=pathlibPath(args.repo).resolve(),
                staged_only=False,
                known_secrets=known_secrets,
            )
        else:
            inv_path = workspace_root / "obsidian-brain" / "05-Fleet-Operation" / "00-Repo-Control" / "inventory.json"
            scanned_roots: typeList[pathlibPath] = []
            try:
                inv_data = jsonLoads(inv_path.read_text(encoding="utf-8"))
                for entry in inv_data.get("repositories", []):
                    rel_p = str(entry.get("path", "")).lstrip("./")
                    if rel_p:
                        cand = (workspace_root / rel_p).resolve()
                        if cand.is_dir() and cand not in scanned_roots:
                            scanned_roots.append(cand)
            except OSError:
                scanned_roots = [workspace_root]
            if not scanned_roots:
                scanned_roots = [workspace_root]
            for repo_dir in scanned_roots:
                source_violations.extend(
                    auditor.audit_source_secrets(
                        repo_path=repo_dir,
                        staged_only=False,
                        known_secrets=known_secrets,
                    )
                )

    all_violations = config_violations + log_violations + source_violations

    if args.json:
        print(jsonDumps({"violations": all_violations, "total": len(all_violations)}, indent=2))
        sysExit(1 if all_violations else 0)

    print("===============================================================================")
    print("🔒 Bastien-Antigravity Ecosystem Secret & Credential Leak Auditor")
    print("===============================================================================")
    print(f"📁 Workspace Root: {workspace_root}")
    print(f"🔑 Sovereign RSA Key: {auditor.priv_key_path or 'NOT_FOUND'}")
    print(f"🔐 Known Decrypted Secrets Monitored: {len(known_secrets)}")
    print("-------------------------------------------------------------------------------")

    if not all_violations:
        print("✅ 100% SECURE: No plaintext secrets in configs and zero credential leaks in logs.")
        sysExit(0)

    print(f"⚠️  DETECTED {len(all_violations)} POTENTIAL LEAK(S) / UNENCRYPTED PARAMETER(S):")
    for v in all_violations:
        rel_path = pathlibPath(v["file"]).relative_to(workspace_root) if str(workspace_root) in v["file"] else v["file"]
        print(f"  ❌ [{v['rule']}] {rel_path}:{v['line']}")
        print(f"     {v['message']}")

    if args.scrub:
        print("\n🧹 Leaked secrets in logs have been scrubbed with [REDACTED_SECRET].")

    sysExit(1)

if __name__ == "__main__":
    main()
