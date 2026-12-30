#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Read-only post-diff code review helpers for 08-Squad-Agent personas: bounded git diff inspection,
ripgrep-accelerated workspace code search, and 09-RAG-Engine AST code-graph queries.

DATA FLOW:
1. Validates workspace containment and input constraints (no path traversal, no git option injection).
2. Executes read-only git/search subprocesses (shell=False, bounded timeouts) or RAG REST GET queries
   with X-Bastien-Mission-ID trace propagation.
3. Formats bounded text/markdown responses for read-only and sandboxed Squad agent turns.

KEY PARAMETERS:
- active_workspace_root: Guarded workspace root directory for containment checks.
- config: Application configuration object providing dynamic rag_engine REST address.
- logger: Structured logger instance for diagnostic telemetry.
"""

from fnmatch import fnmatch as fnmatchMatch
from json import loads as jsonLoads
from os import walk as osWalk
from pathlib import Path as pathPath, PureWindowsPath as pathPureWindowsPath
from re import IGNORECASE as reIGNORECASE, compile as reCompile, error as reError, match as reMatch
from shutil import which as shutilWhich
from subprocess import TimeoutExpired as subprocessTimeoutExpired, run as subprocessRun
from typing import Any as typeAny, Dict as typeDict, FrozenSet as typeFrozenSet, List as typeList, Optional as typeOptional
from urllib.parse import urlencode as urllibUrlencode
from urllib.request import Request as urllibRequest, urlopen as urllibUrlopen

from microservice_toolbox.trace import inject_headers as toolboxInjectHeaders

# -----------------------------------------------------------------------------------------------

_SAFE_GIT_REF_RE = reCompile(r"^[A-Za-z0-9_./~^-]{1,128}$")
_BINARY_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".pdf", ".zip", ".gz", ".tar", ".tgz",
    ".woff", ".woff2", ".ttf", ".so", ".dylib", ".dll", ".exe", ".bin", ".pyc", ".db", ".sqlite",
})
_MAX_GRAPH_RESPONSE_BYTES = 1_048_576
_MAX_SEARCH_MATCHES = 100
_MAX_SEARCH_FILE_BYTES = 2 * 1024 * 1024

# -----------------------------------------------------------------------------------------------


def execute_get_git_diff(
    *,
    active_workspace_root: pathPath,
    path_arg: str = ".",
    staged: bool = False,
    base_ref: str = "",
    max_chars: int = 64000,
) -> str:
    """Inspects read-only git status and unified diff scoped strictly inside active_workspace_root."""
    raw_path = (path_arg or ".").strip() or "."
    target_path = (active_workspace_root / raw_path).resolve()
    try:
        target_path.relative_to(active_workspace_root)
    except ValueError:
        return f"Error: Access denied. Path {path_arg} is outside the workspace root."

    ref_clean = (base_ref or "").strip()
    if ref_clean:
        if ref_clean.startswith("-") or not reMatch(_SAFE_GIT_REF_RE, ref_clean):
            return f"Error: Invalid base_ref '{base_ref}'. Leading dashes and shell characters are prohibited."

    if not target_path.exists():
        return f"Error: Path '{path_arg}' does not exist."

    git_cwd = target_path if target_path.is_dir() else target_path.parent
    try:
        top_proc = subprocessRun(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=str(git_cwd),
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except subprocessTimeoutExpired:
        return "Error: Git repository resolution timed out."
    except OSError as exc:
        return f"Error: Failed to execute git: {exc}"

    if top_proc.returncode != 0 or not top_proc.stdout.strip():
        return f"Error: Path '{path_arg}' is not inside a Git repository ({top_proc.stderr.strip()})."

    repo_root = pathPath(top_proc.stdout.strip()).resolve()
    try:
        rel_spec = str(target_path.relative_to(repo_root))
    except ValueError:
        return f"Error: Target '{path_arg}' cannot be resolved inside repository '{repo_root.name}'."
    if not rel_spec:
        rel_spec = "."

    diff_cmd: typeList[str] = ["git", "diff"]
    if staged:
        diff_cmd.append("--staged")
    if ref_clean:
        diff_cmd.append(ref_clean)
    diff_cmd.extend(["--", rel_spec])

    try:
        status_proc = subprocessRun(
            ["git", "status", "--short", "--", rel_spec],
            cwd=str(repo_root),
            shell=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        diff_proc = subprocessRun(
            diff_cmd,
            cwd=str(repo_root),
            shell=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocessTimeoutExpired:
        return "Error: Git diff inspection timed out after 15 seconds."
    except OSError as exc:
        return f"Error running git diff: {exc}"

    if diff_proc.returncode != 0:
        return f"Error running git diff: {diff_proc.stderr.strip() or diff_proc.stdout.strip()}"

    status_out = status_proc.stdout.strip()
    diff_out = diff_proc.stdout.strip()
    if not status_out and not diff_out:
        return f"Clean working tree for '{raw_path}' — no git diff found."

    sections: typeList[str] = []
    if status_out:
        sections.append(f"### Git Status ({raw_path})\n```\n{status_out}\n```")
    if diff_out:
        sections.append(f"### Git Diff ({raw_path})\n```diff\n{diff_out}\n```")

    combined = "\n\n".join(sections)
    if len(combined) > max_chars:
        return combined[:max_chars] + "\n... [truncated]"
    return combined


# -----------------------------------------------------------------------------------------------


def execute_search_workspace_code(
    *,
    active_workspace_root: pathPath,
    pattern: str,
    path_arg: str = ".",
    file_glob: str = "",
    excluded_dirs: typeFrozenSet[str],
    max_chars: int = 64000,
) -> str:
    """Runs a read-only regex/keyword search scoped strictly inside active_workspace_root."""
    pat_clean = (pattern or "").strip()
    if not pat_clean:
        return "Error: Non-empty 'pattern' is required for search_workspace_code."

    try:
        regex = reCompile(pat_clean, reIGNORECASE)
    except reError as exc:
        return f"Error: Invalid regex pattern '{pattern}': {exc}"

    raw_path = (path_arg or ".").strip() or "."
    target_path = (active_workspace_root / raw_path).resolve()
    try:
        target_path.relative_to(active_workspace_root)
    except ValueError:
        return f"Error: Access denied. Path {path_arg} is outside the workspace root."

    if not target_path.exists():
        return f"Error: Path '{path_arg}' does not exist."

    glob_clean = (file_glob or "").strip()
    if glob_clean.startswith("-"):
        return f"Error: Invalid file_glob '{file_glob}'."

    matches: typeList[str] = []
    rg_used = False
    if target_path.is_dir():
        rg_bin = shutilWhich("rg")
        if rg_bin:
            rg_cmd: typeList[str] = [
                rg_bin,
                "--no-ignore",
                "--line-number",
                "--no-heading",
                "--color=never",
                "--ignore-case",
                "--max-filesize=2M",
                "--max-count",
                str(_MAX_SEARCH_MATCHES),
                "-g",
                "!.*",
                "-g",
                "!**/.*",
            ]
            for excl in sorted(excluded_dirs):
                rg_cmd.extend(["-g", f"!{excl}", "-g", f"!**/{excl}/**"])
            if glob_clean:
                rg_cmd.extend(["-g", glob_clean])
            rg_cmd.extend(["--", pat_clean, str(target_path)])

            try:
                proc = subprocessRun(
                    rg_cmd,
                    cwd=str(active_workspace_root),
                    shell=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    timeout=15,
                )
                if proc.returncode in (0, 1):
                    rg_used = True
                    for raw_line in proc.stdout.splitlines():
                        parts = raw_line.split(":", 2)
                        if len(parts) != 3:
                            continue
                        file_part, line_no, text_line = parts
                        try:
                            rel_p = pathPath(file_part).resolve().relative_to(active_workspace_root).as_posix()
                        except ValueError:
                            rel_p = (pathPureWindowsPath(file_part).as_posix() if file_part else "").lstrip("./")
                        matches.append(f"{rel_p}:{line_no}: {text_line.strip()}")
                        if len(matches) >= _MAX_SEARCH_MATCHES:
                            break
            except (OSError, subprocessTimeoutExpired):
                rg_used = False

    if not rg_used:
        candidate_files: typeList[pathPath] = []
        if target_path.is_file():
            candidate_files.append(target_path)
        else:
            for root_str, dirs, files in osWalk(str(target_path)):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in excluded_dirs)
                root_p = pathPath(root_str)
                for fname in sorted(files):
                    if fname.startswith(".") or ".min." in fname:
                        continue
                    fp = root_p / fname
                    if fp.suffix.lower() in _BINARY_SUFFIXES:
                        continue
                    if glob_clean and not fnmatchMatch(fname, glob_clean):
                        continue
                    candidate_files.append(fp)

        for fp in candidate_files:
            try:
                if fp.stat().st_size > _MAX_SEARCH_FILE_BYTES:
                    continue
                rel_p = fp.relative_to(active_workspace_root).as_posix()
                with open(fp, "r", encoding="utf-8", errors="ignore") as handle:
                    for idx, line in enumerate(handle, start=1):
                        if regex.search(line):
                            matches.append(f"{rel_p}:{idx}: {line.strip()}")
                            if len(matches) >= _MAX_SEARCH_MATCHES:
                                break
            except OSError:
                continue
            if len(matches) >= _MAX_SEARCH_MATCHES:
                break

    if not matches:
        return f"No matches found for '{pat_clean}' in '{raw_path}'."

    output = f"Found {len(matches)} match(es) for '{pat_clean}':\n\n" + "\n".join(matches)
    if len(matches) >= _MAX_SEARCH_MATCHES:
        output += f"\n\n... (truncated to first {_MAX_SEARCH_MATCHES} matches)"
    if len(output) > max_chars:
        return output[:max_chars] + "\n... [truncated]"
    return output


# -----------------------------------------------------------------------------------------------


def _build_rag_base_url(*, config: typeAny, rag_addr: str) -> str:
    """Builds the RAG Engine REST base URL honoring configured TLS settings."""
    addr = rag_addr.strip().rstrip("/")
    if addr.startswith("http://") or addr.startswith("https://"):
        return addr
    scheme = "http"
    get_cap = getattr(config, "get_capability", None)
    if callable(get_cap):
        rag_cap = get_cap("rag_engine")
        if type(rag_cap) is dict and (rag_cap.get("tls_enabled") or rag_cap.get("use_tls")):
            scheme = "https"
    return f"{scheme}://{addr}"


# -----------------------------------------------------------------------------------------------


def _format_dependencies_payload(*, target: str, payload: typeDict[str, typeAny]) -> str:
    """Formats a RAG code-dependencies JSON payload into concise markdown."""
    file_label = payload.get("file", target)
    inbound = payload.get("inbound") or []
    outbound = payload.get("outbound") or []
    lines = [f"### Code Graph Dependencies for `{file_label}`", ""]
    lines.append(f"#### Inbound Consumers ({len(inbound)}):")
    if inbound:
        for edge in inbound[:60]:
            lines.append(f"- `{edge.get('source', '')}` --[{edge.get('type', 'calls')}]--> `{edge.get('target', '')}`")
    else:
        lines.append("- (None found)")
    lines.append("")
    lines.append(f"#### Outbound Dependencies ({len(outbound)}):")
    if outbound:
        for edge in outbound[:60]:
            lines.append(f"- `{edge.get('source', '')}` --[{edge.get('type', 'calls')}]--> `{edge.get('target', '')}`")
    else:
        lines.append("- (None found)")
    return "\n".join(lines)


# -----------------------------------------------------------------------------------------------


def _format_symbols_payload(*, query: str, symbols: typeList[typeDict[str, typeAny]]) -> str:
    """Formats a RAG code-symbols JSON list into concise markdown."""
    if not symbols:
        return f"No AST symbols found in code graph matching '{query}'."
    lines = [f"### Code Graph Symbols Matching `{query}` ({len(symbols)})", ""]
    for sym in symbols[:50]:
        lines.append(
            f"- **{sym.get('label', '')}** (`{sym.get('type', 'symbol')}` — "
            f"`{sym.get('file', '')}:{sym.get('line', 1)}`, workspace: `{sym.get('workspace', '')}`)"
        )
    return "\n".join(lines)


# -----------------------------------------------------------------------------------------------


def execute_query_code_graph(
    *,
    config: typeAny,
    logger: typeAny,
    target: str,
    mode: str = "dependencies",
    brain_id: typeOptional[str] = None,
) -> str:
    """Queries 09-RAG-Engine AST code-graph endpoints (or an injected client) for blast radius and reuse."""
    clean_target = (target or "").strip()
    if not clean_target:
        return "Error: Non-empty 'target' is required for query_code_graph."

    clean_mode = (mode or "dependencies").strip().lower()
    if clean_mode not in ("dependencies", "symbols"):
        return f"Error: Invalid mode '{mode}'. Use 'dependencies' or 'symbols'."

    clean_brain = (brain_id or "").strip()

    raw_data = getattr(config, "data", None)
    rag_client = raw_data.get("rag_client") if type(raw_data) is dict else None
    if rag_client is not None:
        if clean_mode == "symbols":
            sym_fn = getattr(rag_client, "search_symbols", None)
            if callable(sym_fn):
                return _format_symbols_payload(
                    query=clean_target,
                    symbols=sym_fn(query=clean_target, brain_id=clean_brain or None),
                )
        else:
            dep_fn = getattr(rag_client, "get_file_dependencies", None)
            if callable(dep_fn):
                return _format_dependencies_payload(
                    target=clean_target,
                    payload=dep_fn(file_path=clean_target, brain_id=clean_brain or None),
                )

    get_rest = getattr(config, "get_rest_addr", None)
    rag_addr = get_rest("rag_engine") if callable(get_rest) else ""
    if not rag_addr:
        return "Error: Capability 'rag_engine' REST address is unresolvable from configuration."

    base_url = _build_rag_base_url(config=config, rag_addr=str(rag_addr))
    if clean_mode == "symbols":
        params: typeDict[str, typeAny] = {"query": clean_target, "limit": 30}
        if clean_brain:
            params["brain_id"] = clean_brain
        url = f"{base_url}/api/v1/code/symbols?{urllibUrlencode(params)}"
    else:
        params = {"file_path": clean_target}
        if clean_brain:
            params["brain_id"] = clean_brain
        url = f"{base_url}/api/v1/code/dependencies?{urllibUrlencode(params)}"

    req = urllibRequest(
        url,
        method="GET",
        headers=toolboxInjectHeaders({"Accept": "application/json"}),
    )
    try:
        with urllibUrlopen(req, timeout=5.0) as resp:
            raw_bytes = resp.read(_MAX_GRAPH_RESPONSE_BYTES + 1)
            if len(raw_bytes) > _MAX_GRAPH_RESPONSE_BYTES:
                return f"Error: Code graph response exceeded maximum size ({_MAX_GRAPH_RESPONSE_BYTES} bytes)."
            payload = jsonLoads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        if logger is not None:
            logger.debug(f"ReadOnlyReviewTools : Code graph REST query failed ({url}): {exc}")
        return (
            f"Code graph query unavailable via RAG Engine ({exc}). "
            "Use search_workspace_code or read_workspace_file as fallback."
        )

    if not payload.get("success", True):
        return f"Code graph query returned an error: {payload.get('error', 'unknown error')}"

    if clean_mode == "symbols":
        return _format_symbols_payload(query=clean_target, symbols=payload.get("symbols") or [])
    return _format_dependencies_payload(target=clean_target, payload=payload)
