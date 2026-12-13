#!/usr/bin/env python
# coding:utf-8
# cli:allow-print

"""
ESSENTIAL PROCESS:
Unified Debloat Sentinel & AST Pattern Engine.
Merges structural AST pattern extraction with bottom-up bloat, over-engineering, and
over-defensive analysis across Python, Go, Rust, and C++:
- Level 1: Hardware & Memory Primitives (atomic types, immutable state, stack values).
- Level 2: Runtime Concurrency Models (Go CSP channels, Python single-threaded asyncio).
- Level 3: Component & Package Boundaries (1-to-1 / dead interfaces, pass-through wrappers,
  precision TOCTOU disk checks, structural complexity budgets).
- Level 4: Fleet & Network Boundaries (binary serialization schemas, DB constraints,
  auto-reconnecting transports, hot-path AppConfig trust).

DATA FLOW:
1. Walks the workspace excluding tests, generated protobuf/capnp stubs, and archive trees.
2. Parses Python, Go, and Rust ASTs / structural tokens while honoring `safe:ignore`.
3. Separates hard over-defensive defects (High/Medium) from structural Advisories.
4. Emits pure JSON (--json), formatted CLI summaries, baseline diffs, or Safe-by-Design specs.

KEY PARAMETERS:
- path: Directory or repository to audit.
- json_output: Emits pure JSON on stdout for machine/agent consumption.
- generate_safe_doc: Writes 15-Safe-By-Design-Invariants.md.
"""

from argparse import ArgumentParser as argArgumentParser
from ast import (
    AST as astNode,
    AsyncFor as astAsyncFor,
    AsyncFunctionDef as astAsyncFunctionDef,
    AsyncWith as astAsyncWith,
    Attribute as astAttribute,
    Await as astAwait,
    BoolOp as astBoolOp,
    Call as astCall,
    ClassDef as astClassDef,
    Constant as astConstant,
    Dict as astDict,
    ExceptHandler as astExceptHandler,
    Expr as astExpr,
    For as astFor,
    FunctionDef as astFunctionDef,
    If as astIf,
    Import as astImport,
    ImportFrom as astImportFrom,
    List as astList,
    Name as astName,
    NodeVisitor as astNodeVisitor,
    Or as astOr,
    Pass as astPass,
    Return as astReturn,
    Try as astTry,
    While as astWhile,
    With as astWith,
    dump as astDump,
    parse as astParse,
    unparse as astUnparse,
    walk as astWalk,
)
from collections import Counter as colCounter
from datetime import datetime as dtDateTime, timezone as dtTimezone
from json import dumps as jsonDumps, loads as jsonLoads
from os import walk as osWalk
from os.path import basename as osPathBasename
from pathlib import Path as pathPath
from re import (
    IGNORECASE as reIgnoreCase,
    MULTILINE as reMultiline,
    compile as reCompile,
    finditer as reFinditer,
)
from sys import path as sysPath
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional, Tuple as typeTuple

try:
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice
except ImportError:
    for _parent in pathPath(__file__).resolve().parents:
        _toolbox_py = _parent / "microservice-toolbox" / "python"
        if _toolbox_py.exists():
            sysPath.insert(0, str(_toolbox_py))
            break
    from microservice_toolbox.utils.bootstrap import bootstrap_microservice

bootstrap_microservice(__file__, app_name="squad_agent_debloat_audit")

# -----------------------------------------------------------------------------------------------

EXCLUDED_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "target",
    "dist",
    "build",
    "archive",
    "integration",
    "tests",
    "test",
    "examples",
})

LIBRARY_REPOS = frozenset({
    "safe-socket",
    "distributed-config",
    "flexible-logger",
    "universal-logger",
    "microservice-toolbox",
})

MAX_FILE_LOC_ADVISORY = 650
MAX_FUNC_LOC_ADVISORY = 100
MAX_NESTING_DEPTH_ADVISORY = 4

# -----------------------------------------------------------------------------------------------


def is_excluded_source_file(*, file_path: pathPath) -> bool:
    """Returns True if file_path is a test, generated stub, or inside an excluded directory."""
    parts = set(file_path.parts)
    if parts & EXCLUDED_DIRS:
        return True
    name = file_path.name
    if (
        name.endswith("_test.go")
        or name.endswith("_test.py")
        or name.startswith("test_")
        or name.endswith(".test.js")
        or name.endswith("_pb2.py")
        or name.endswith("_pb2_grpc.py")
        or name.endswith(".pb.go")
        or name.endswith(".capnp.go")
        or "_gen.go" in name
    ):
        return True
    return False


# -----------------------------------------------------------------------------------------------


def is_line_safe_ignored(*, lines: typeList[str], line_num: int) -> bool:
    """Checks for `safe:ignore` marker on the flagged line or immediately preceding comment line."""
    if line_num < 1 or line_num > len(lines):
        return False
    if "safe:ignore" in lines[line_num - 1]:
        return True
    if line_num >= 2 and "safe:ignore" in lines[line_num - 2]:
        return True
    return False


# -----------------------------------------------------------------------------------------------


class Finding:
    def __init__(
        self,
        category: str,
        severity: str,
        file_path: str,
        line: int,
        title: str,
        explanation: str,
        recommendation: str,
    ):
        self.category = category
        self.severity = severity
        self.file_path = file_path
        self.line = line
        self.title = title
        self.explanation = explanation
        self.recommendation = recommendation

    def to_dict(self) -> typeDict[str, typeAny]:
        return {
            "category": self.category,
            "severity": self.severity,
            "file": self.file_path,
            "line": self.line,
            "title": self.title,
            "explanation": self.explanation,
            "recommendation": self.recommendation,
        }


# -----------------------------------------------------------------------------------------------


class SafeByDesignItem:
    def __init__(self, level: int, kind: str, file_path: str, line: int, identifier: str, reason: str):
        self.level = level
        self.kind = kind
        self.file_path = file_path
        self.line = line
        self.identifier = identifier
        self.reason = reason

    def to_dict(self) -> typeDict[str, typeAny]:
        return {
            "level": self.level,
            "kind": self.kind,
            "file": self.file_path,
            "line": self.line,
            "identifier": self.identifier,
            "reason": self.reason,
        }


# -----------------------------------------------------------------------------------------------
# Python AST Visitor (Merged Structural + Precision Over-Defensive + Over-Engineering Analyzer)
# -----------------------------------------------------------------------------------------------


def _extract_exists_target(test_node: astNode) -> typeOptional[str]:
    """Extracts the exact path expression checked by exists()/is_file() in an `if` test."""
    for sub in astWalk(test_node):
        if not isinstance(sub, astCall):
            continue
        func = sub.func
        if isinstance(func, astName) and func.id in ("osPathExists", "osPathIsfile", "exists"):
            if sub.args:
                return astUnparse(sub.args[0]).strip()
        elif isinstance(func, astAttribute):
            if func.attr in ("exists", "is_file"):
                if sub.args:
                    return astUnparse(sub.args[0]).strip()
                return astUnparse(func.value).strip()
    return None


def _extract_file_open_target(call_node: astCall) -> typeOptional[typeTuple[str, str]]:
    """Extracts (func_name, target_expr) from open(X), X.read_text(), or X.read_bytes()."""
    func = call_node.func
    if isinstance(func, astName) and func.id == "open" and call_node.args:
        return "open", astUnparse(call_node.args[0]).strip()
    if isinstance(func, astAttribute) and func.attr in ("read_text", "read_bytes"):
        return func.attr, astUnparse(func.value).strip()
    return None


def _compute_max_nesting(node: astNode, depth: int = 0) -> int:
    """Computes maximum control-flow nesting depth inside a Python function body."""
    branch_types = (astIf, astFor, astAsyncFor, astWhile, astTry, astWith, astAsyncWith)
    max_d = depth
    for child in getattr(node, "body", []) or []:
        next_d = depth + 1 if isinstance(child, branch_types) else depth
        max_d = max(max_d, _compute_max_nesting(child, next_d))
    for alt_attr in ("orelse", "handlers", "finalbody"):
        for child in getattr(node, alt_attr, []) or []:
            next_d = depth + 1 if isinstance(child, branch_types) else depth
            max_d = max(max_d, _compute_max_nesting(child, next_d))
    return max_d


def _is_trivial_passthrough(func_node: astNode) -> typeOptional[str]:
    """Detects functions whose sole body statement forwards identical parameters to another call."""
    body = list(getattr(func_node, "body", []) or [])
    if body and isinstance(body[0], astExpr) and isinstance(body[0].value, astConstant) and isinstance(body[0].value.value, str):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], astReturn):
        return None
    ret_val = body[0].value
    if not isinstance(ret_val, astCall):
        return None
    args = func_node.args
    if args.vararg or args.kwarg:
        return None
    param_names = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs if a.arg not in ("self", "cls")]
    if not param_names:
        return None
    call_pos = [astUnparse(a) for a in ret_val.args]
    call_kw = [f"{kw.arg}={astUnparse(kw.value)}" for kw in ret_val.keywords if kw.arg]
    if call_pos == param_names and not call_kw:
        return astUnparse(ret_val.func)
    if not call_pos and len(call_kw) == len(param_names):
        expected = {f"{p}={p}" for p in param_names}
        if set(call_kw) == expected:
            return astUnparse(ret_val.func)
    return None


# -----------------------------------------------------------------------------------------------


class PythonAnalyzer(astNodeVisitor):
    def __init__(self, filename: str, *, allow_compat_wrappers: bool = False):
        self.filename = filename
        self.allow_compat_wrappers = allow_compat_wrappers
        self.findings: typeList[Finding] = []
        self.safe_items: typeList[SafeByDesignItem] = []
        self.imports = colCounter()
        self.classes: typeList[str] = []
        self.functions: typeList[str] = []
        self.async_functions = 0
        self.exceptions_caught = colCounter()

    def visit_Import(self, node: astImport) -> None:
        for alias in node.names:
            self.imports[alias.name] += 1
        self.generic_visit(node)

    def visit_ImportFrom(self, node: astImportFrom) -> None:
        if node.module:
            self.imports[node.module] += 1
        self.generic_visit(node)

    def visit_ClassDef(self, node: astClassDef) -> None:
        self.classes.append(node.name)
        self.generic_visit(node)

    def _audit_function_structure(self, node: astNode) -> None:
        end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
        func_loc = end_line - node.lineno + 1
        if func_loc > MAX_FUNC_LOC_ADVISORY:
            self.findings.append(Finding(
                category="Structural Complexity",
                severity="Advisory",
                file_path=self.filename,
                line=node.lineno,
                title=f"Long function `{node.name}` ({func_loc} LOC > {MAX_FUNC_LOC_ADVISORY})",
                explanation=f"`{node.name}` spans {func_loc} lines, making control flow harder to reason about and test.",
                recommendation="Decompose cohesive sub-steps into focused helper functions.",
            ))

        nesting = _compute_max_nesting(node)
        if nesting > MAX_NESTING_DEPTH_ADVISORY:
            self.findings.append(Finding(
                category="Structural Complexity",
                severity="Advisory",
                file_path=self.filename,
                line=node.lineno,
                title=f"Deep control-flow nesting in `{node.name}` (depth {nesting} > {MAX_NESTING_DEPTH_ADVISORY})",
                explanation=f"`{node.name}` reaches branch nesting depth {nesting}, indicating over-defensive ladders or mixed responsibilities.",
                recommendation="Flatten with guard-clause early returns or extract an inner helper.",
            ))

        if not self.allow_compat_wrappers and not node.name.startswith("__"):
            target_callee = _is_trivial_passthrough(node)
            if target_callee and target_callee != node.name:
                self.findings.append(Finding(
                    category="Over-Engineering Wrapper",
                    severity="Advisory",
                    file_path=self.filename,
                    line=node.lineno,
                    title=f"Trivial pass-through wrapper `{node.name}` -> `{target_callee}`",
                    explanation=f"`{node.name}` solely forwards identical arguments directly to `{target_callee}` without transforming types, errors, or boundaries.",
                    recommendation="Call the underlying function directly unless preserving a documented compatibility facade (`# compat:reexport`).",
                ))

    def visit_FunctionDef(self, node: astFunctionDef) -> None:
        self.functions.append(node.name)
        self._audit_function_structure(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: astAsyncFunctionDef) -> None:
        self.async_functions += 1
        self.functions.append(node.name)
        self._audit_function_structure(node)
        self.safe_items.append(SafeByDesignItem(
            level=2,
            kind="asyncio_cooperative",
            file_path=self.filename,
            line=node.lineno,
            identifier=f"async def {node.name}()",
            reason="Runs on single-threaded event loop. Pure synchronous statements are atomic relative to other coroutines.",
        ))
        self.generic_visit(node)

    def visit_AsyncWith(self, node: astAsyncWith) -> None:
        has_yield_point = False
        for child in astWalk(node):
            if child is not node and isinstance(child, (astAwait, astAsyncFor, astAsyncWith)):
                has_yield_point = True
                break

        if not has_yield_point:
            self.findings.append(Finding(
                category="Concurrency Bloat",
                severity="High",
                file_path=self.filename,
                line=node.lineno,
                title="Useless asyncio.Lock in pure synchronous block",
                explanation="The `async with` critical section contains ZERO `await` yield points. Because Python asyncio is single-threaded, cooperative context switching cannot occur here.",
                recommendation="Remove `async with self.lock:` to eliminate unnecessary lock acquisition overhead and state complexity.",
            ))
        self.generic_visit(node)

    def visit_If(self, node: astIf) -> None:
        # Precision TOCTOU: only flag when exists(X)/is_file(X) checks the EXACT same path expression X passed to open/read_text/read_bytes
        checked_expr = _extract_exists_target(node.test)
        if checked_expr:
            for stmt in node.body:
                found_match = False
                for child in astWalk(stmt):
                    if isinstance(child, astCall):
                        open_info = _extract_file_open_target(child)
                        if open_info and open_info[1] == checked_expr:
                            self.findings.append(Finding(
                                category="Defensive TOCTOU",
                                severity="Medium",
                                file_path=self.filename,
                                line=node.lineno,
                                title="Check-then-act disk read (TOCTOU redundancy)",
                                explanation=f"`exists()` check on `{checked_expr}` is followed by `{open_info[0]}({checked_expr})` in the same branch. This wastes a stat syscall and introduces a file race condition.",
                                recommendation="Directly attempt to open/read the file and catch `FileNotFoundError` / `OSError` instead.",
                            ))
                            found_match = True
                            break
                if found_match:
                    break
        self.generic_visit(node)

    def visit_Assign(self, node: astNode) -> None:
        for target in getattr(node, "targets", []):
            if isinstance(target, astName) and target.id.isupper() and len(target.id) > 2:
                self.safe_items.append(SafeByDesignItem(
                    level=1,
                    kind="immutable_constant",
                    file_path=self.filename,
                    line=node.lineno,
                    identifier=target.id,
                    reason="Module-level constant initialized at load time. Thread-safe for read-only access without locks.",
                ))
        self.generic_visit(node)

    def visit_Call(self, node: astCall) -> None:
        func_name = getattr(node.func, "id", "")
        if func_name == "hasattr" and len(node.args) >= 2:
            arg0_dump = astDump(node.args[0])
            if "attr='config'" in arg0_dump or "id='config'" in arg0_dump:
                self.findings.append(Finding(
                    category="Over-Defensive Config Paranoia",
                    severity="Medium",
                    file_path=self.filename,
                    line=node.lineno,
                    title="Redundant hasattr(self.config, ...) check on pre-validated AppConfig",
                    explanation="`AppConfig` is guaranteed at boot by `bootstrap_microservice`. Checking `hasattr(self.config, ...)` adds defensive clutter.",
                    recommendation="Call canonical `self.config.get_capability(...)` / `self.config.get_listen_addr(...)` / `self.config.get_version()` directly.",
                ))
        elif func_name == "isinstance" and len(node.args) >= 2:
            arg0_dump = astDump(node.args[0])
            if "attr='data'" in arg0_dump and "attr='config'" in arg0_dump:
                self.findings.append(Finding(
                    category="Over-Defensive Config Paranoia",
                    severity="Medium",
                    file_path=self.filename,
                    line=node.lineno,
                    title="Redundant isinstance(self.config.data, dict) check",
                    explanation="`AppConfig.data` is guaranteed to be a `dict` at initialization. Re-checking its type on hot paths violates the Safe-by-Design invariant.",
                    recommendation="Trust `self.config.get_capability(...)` or `self.config.data` directly without `isinstance` guards.",
                ))
        self.generic_visit(node)

    def visit_BoolOp(self, node: astBoolOp) -> None:
        if isinstance(node.op, astOr) and len(node.values) >= 3:
            dump_str = astDump(node)
            has_env_lookup = any(k in dump_str for k in ("getenv", "environ"))
            has_dict_get = "attr='get'" in dump_str
            if has_env_lookup and has_dict_get:
                self.findings.append(Finding(
                    category="Multi-Fallback Config Chain",
                    severity="High",
                    file_path=self.filename,
                    line=node.lineno,
                    title="Multi-fallback config/env chain (`a.get() or os.getenv() or ...`)",
                    explanation="Chaining 3+ config and environment fallbacks creates naming drift and masks missing configuration (`ZERO_SILENT_FALLBACK`). `AppConfig` already expands `${VAR:default}` in YAML.",
                    recommendation="Resolve the setting from a single canonical `AppConfig` capability key and let `standalone.yaml` handle `${ENV:default}` expansion.",
                ))
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: astExceptHandler) -> None:
        if len(node.body) == 1 and isinstance(node.body[0], astPass):
            self.findings.append(Finding(
                category="Silent Exception Swallowing",
                severity="Medium",
                file_path=self.filename,
                line=node.lineno,
                title="Silent `except ...: pass` block hides runtime failures",
                explanation="Swallowing exceptions with a bare `pass` masks unexpected failures and violates the Fail-Fast / Observability invariants.",
                recommendation="Log the error with `self.logger.warning/error` or catch only the specific expected exception (e.g. `FileNotFoundError`).",
            ))
        elif len(node.body) == 1 and isinstance(node.body[0], astReturn):
            exc_type = astUnparse(node.type) if node.type else ""
            if exc_type in ("", "Exception", "BaseException"):
                ret_val = node.body[0].value
                is_empty_fallback = (
                    (isinstance(ret_val, astConstant) and ret_val.value in (None, False, ""))
                    or (isinstance(ret_val, astDict) and not ret_val.keys)
                    or (isinstance(ret_val, astList) and not ret_val.elts)
                )
                if is_empty_fallback:
                    self.findings.append(Finding(
                        category="Silent Error Fallback",
                        severity="Advisory",
                        file_path=self.filename,
                        line=node.lineno,
                        title="Broad `except Exception` returns silent empty fallback without logging",
                        explanation="Catching broad `Exception` and returning None/{}/[]/False hides unexpected runtime faults.",
                        recommendation="Catch a specific expected exception or log at WARNING/ERROR before returning fallback (`# safe:ignore` if intentional).",
                    ))
        self.generic_visit(node)


# -----------------------------------------------------------------------------------------------
# Go Parser & Precision Static Analyzer
# -----------------------------------------------------------------------------------------------


def audit_go_file(path: pathPath) -> typeTuple[typeList[Finding], typeList[SafeByDesignItem]]:
    findings: typeList[Finding] = []
    safe_items: typeList[SafeByDesignItem] = []

    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return findings, safe_items

    lines = content.splitlines()

    if len(lines) > MAX_FILE_LOC_ADVISORY:
        findings.append(Finding(
            category="Structural Complexity",
            severity="Advisory",
            file_path=str(path),
            line=1,
            title=f"Large Go source file ({len(lines)} LOC > {MAX_FILE_LOC_ADVISORY})",
            explanation="Monolithic source files accumulate unrelated concerns and hinder surgical edits.",
            recommendation="Split cohesive sub-responsibilities into focused files within the package.",
        ))

    re_atomic = reCompile(r"atomic\.(Bool|Int64|Int32|Uint64|Pointer|Value)")
    re_chan = reCompile(r"chan\s+([*A-Za-z0-9_]+)")
    re_stat = reCompile(r"os\.Stat\(([^)]+)\)")
    re_open = reCompile(r"os\.(Open|ReadFile|OpenFile)\(([^)]+)\)")
    re_hot_trim = reCompile(r"""strings\.Trim(?:Space)?\(\s*(?:appConfig|cfg|ac)\.Get(?:ListenAddr|GRPCListenAddr|RESTAddr|Version|Local)\([^)]*\)\s*,\s*["'`]""")

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("//"):
            continue

        match = re_atomic.search(line)
        if match:
            safe_items.append(SafeByDesignItem(
                level=1,
                kind="atomic_primitive",
                file_path=str(path),
                line=idx + 1,
                identifier=f"atomic.{match.group(1)}",
                reason="Hardware-level atomic operations (cache-coherency barrier). Requires zero mutex locking.",
            ))

        chan_match = re_chan.search(line)
        if chan_match and "make(" in line:
            safe_items.append(SafeByDesignItem(
                level=2,
                kind="channel_ownership",
                file_path=str(path),
                line=idx + 1,
                identifier=f"chan {chan_match.group(1)}",
                reason="CSP message passing transfers memory ownership. The receiving goroutine is the sole owner (zero mutex needed).",
            ))

        # Precision TOCTOU: os.Stat(X) immediately followed by os.Open/ReadFile(X)
        stat_match = re_stat.search(line)
        if stat_match and idx + 5 < len(lines):
            target_var = stat_match.group(1).strip()
            window = "\n".join(lines[idx + 1:idx + 6])
            open_match = re_open.search(window)
            if open_match and target_var == open_match.group(2).strip():
                findings.append(Finding(
                    category="Defensive TOCTOU",
                    severity="Medium",
                    file_path=str(path),
                    line=idx + 1,
                    title="Check-then-act os.Stat() before os.Open/ReadFile",
                    explanation="Calling `os.Stat` to check file existence before `os.Open` / `os.ReadFile` on the exact same path incurs a redundant stat syscall and TOCTOU race.",
                    recommendation="Open/read the file directly and inspect `os.IsNotExist(err)`.",
                ))

        # Precision Mutex protecting ONLY atomic primitives (ignore mutexes protecting maps/slices/plain fields)
        if ".Lock()" in stripped and "RUnlock" not in stripped and "Unlock" not in stripped:
            crit_lines: typeList[str] = []
            for probe in lines[idx + 1:min(idx + 10, len(lines))]:
                ps = probe.strip()
                if not ps or ps.startswith("//") or ps.startswith("defer ") and "Unlock()" in ps:
                    continue
                if ".Unlock()" in ps or ps == "}":
                    break
                crit_lines.append(ps)
            if crit_lines:
                has_atomic_op = any(
                    any(tok in cl for tok in ("atomic.", ".Load(", ".Store(", ".Swap(", ".Add(", ".CompareAndSwap("))
                    for cl in crit_lines
                )
                has_non_atomic_state = any(
                    any(tok in cl for tok in ("[", "append(", "delete(", "make(", "map[", "range ", "close("))
                    or (
                        "=" in cl
                        and "==" not in cl
                        and "!=" not in cl
                        and not any(tok in cl for tok in ("atomic.", ".Load(", ".Store(", ".Swap(", ".Add(", ".CompareAndSwap("))
                    )
                    for cl in crit_lines
                )
                if has_atomic_op and not has_non_atomic_state:
                    findings.append(Finding(
                        category="Concurrency Bloat",
                        severity="High",
                        file_path=str(path),
                        line=idx + 1,
                        title="Mutex guarding atomic primitive operations",
                        explanation="A `sync.Mutex` critical section only performs `atomic.*` operations with no non-atomic shared state.",
                        recommendation="Rely solely on atomic operations, or remove the atomic wrapper if a mutex is genuinely required.",
                    ))

        # Hot-path AppConfig quote-stripping paranoia
        if re_hot_trim.search(line):
            findings.append(Finding(
                category="Over-Defensive Config Paranoia",
                severity="Medium",
                file_path=str(path),
                line=idx + 1,
                title="Redundant quote-stripping on pre-validated AppConfig accessor",
                explanation="AppConfig guarantees clean validated strings at startup. Quote-stripping on hot paths adds defensive noise.",
                recommendation="Consume `appConfig.GetListenAddr(...)` / `GetVersion()` directly.",
            ))

    filtered = [f for f in findings if not is_line_safe_ignored(lines=lines, line_num=f.line)]
    return filtered, safe_items


# -----------------------------------------------------------------------------------------------
# Rust Parser & Static Analyzer
# -----------------------------------------------------------------------------------------------


def audit_rust_file(path: pathPath) -> typeTuple[typeList[Finding], typeList[SafeByDesignItem]]:
    findings: typeList[Finding] = []
    safe_items: typeList[SafeByDesignItem] = []

    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return findings, safe_items

    lines = content.splitlines()
    if len(lines) > MAX_FILE_LOC_ADVISORY:
        findings.append(Finding(
            category="Structural Complexity",
            severity="Advisory",
            file_path=str(path),
            line=1,
            title=f"Large Rust source file ({len(lines)} LOC > {MAX_FILE_LOC_ADVISORY})",
            explanation="Large Rust modules blend transport, parsing, and state concerns.",
            recommendation="Split cohesive sub-responsibilities into focused submodules.",
        ))

    re_rs_atomic = reCompile(r"Atomic(Bool|Usize|I64|U64)")
    re_rwlock_config = reCompile(r"Arc<RwLock<([A-Za-z0-9_]*Config[A-Za-z0-9_]*)>>")
    for idx, line in enumerate(lines):
        match = re_rs_atomic.search(line)
        if match:
            safe_items.append(SafeByDesignItem(
                level=1,
                kind="atomic_primitive",
                file_path=str(path),
                line=idx + 1,
                identifier=f"Atomic{match.group(1)}",
                reason="Hardware-level atomic instruction. Requires zero mutex or RwLock wrapping.",
            ))

        rw_match = re_rwlock_config.search(line)
        if rw_match and ".write()" not in content:
            findings.append(Finding(
                category="Concurrency Bloat",
                severity="Medium",
                file_path=str(path),
                line=idx + 1,
                title="RwLock wrapping read-only immutable configuration",
                explanation=f"`{rw_match.group(0)}` uses a read-write lock, but no `.write()` operations exist in this file. Immutable state is thread-safe by design.",
                recommendation=f"Replace `{rw_match.group(0)}` with `Arc<{rw_match.group(1)}>` to eliminate lock acquisition overhead.",
            ))

    filtered = [f for f in findings if not is_line_safe_ignored(lines=lines, line_num=f.line)]
    return filtered, safe_items


# -----------------------------------------------------------------------------------------------
# Level 3 Repo-Wide Interface-to-Implementor Analyzer (Advisory)
# -----------------------------------------------------------------------------------------------


def audit_repo_interfaces(*, target: pathPath) -> typeList[Finding]:
    """Audits Tier 3 microservices for zero-consumer or 1-to-1 single-implementation interfaces."""
    findings: typeList[Finding] = []
    if not target.is_dir():
        return findings

    if any(lib in target.parts for lib in LIBRARY_REPOS):
        return findings

    go_files: typeDict[pathPath, str] = {}
    py_files: typeDict[pathPath, str] = {}
    test_text_chunks: typeList[str] = []

    for root, dirs, files in osWalk(target):
        dirs[:] = [d for d in dirs if d not in {".git", ".venv", "venv", "target", "node_modules", "__pycache__", "archive", "integration"}]
        for fn in files:
            fp = pathPath(root) / fn
            if fn.endswith(("_test.go", "_test.py")) or fn.startswith("test_") or "tests" in fp.parts:
                try:
                    test_text_chunks.append(fp.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    continue
                continue
            if is_excluded_source_file(file_path=fp):
                continue
            if fn.endswith(".go"):
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if "[STARTER TEMPLATE" not in txt:
                    go_files[fp] = txt
            elif fn.endswith(".py"):
                try:
                    txt = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if "[STARTER TEMPLATE" not in txt:
                    py_files[fp] = txt

    all_test_text = "\n".join(test_text_chunks)
    all_go_prod = "\n".join(go_files.values())

    # Go interfaces: check production reference count and test mock usage
    go_iface_re = reCompile(r"^\s*type\s+([A-Z][A-Za-z0-9_]*)\s+interface\s*\{", reMultiline)
    for fp, txt in go_files.items():
        if any(lib in fp.parts for lib in LIBRARY_REPOS):
            continue
        lines = txt.splitlines()
        for match in reFinditer(go_iface_re, txt):
            iface_name = match.group(1)
            line_num = txt[:match.start()].count("\n") + 1
            if is_line_safe_ignored(lines=lines, line_num=line_num):
                continue
            prod_refs = len(reCompile(rf"\b{iface_name}\b").findall(all_go_prod))
            test_refs = len(reCompile(rf"\b{iface_name}\b").findall(all_test_text))
            if prod_refs <= 1 and test_refs == 0:
                findings.append(Finding(
                    category="Interface Bloat",
                    severity="Advisory",
                    file_path=str(fp),
                    line=line_num,
                    title=f"Dead Go interface `{iface_name}` (0 consumers)",
                    explanation=f"Interface `{iface_name}` is declared once and never referenced across production or test code.",
                    recommendation=f"Delete unused interface `{iface_name}` or expose the concrete struct directly.",
                ))
            elif prod_refs == 2 and test_refs == 0:
                findings.append(Finding(
                    category="Interface Bloat",
                    severity="Advisory",
                    file_path=str(fp),
                    line=line_num,
                    title=f"Low-usage Go interface `{iface_name}` (only 1 non-declaration reference, 0 test mocks)",
                    explanation=f"Interface `{iface_name}` has only 1 reference in production code and no test mocks.",
                    recommendation=f"Verify whether `{iface_name}` backs multiple implementations; if 1-to-1, prefer the concrete struct.",
                ))

    # Python Protocol / ABC classes
    all_py_prod = "\n".join(py_files.values())
    for fp, txt in py_files.items():
        if any(lib in fp.parts for lib in LIBRARY_REPOS):
            continue
        lines = txt.splitlines()
        try:
            tree = astParse(txt, filename=str(fp))
        except SyntaxError:
            continue
        for node in tree.body:
            if not isinstance(node, astClassDef):
                continue
            base_names = {astUnparse(b) for b in node.bases}
            is_proto_or_abc = any(
                any(tok in bn for tok in ("Protocol", "ABC", "typeProtocol", "abcABC"))
                for bn in base_names
            )
            if not is_proto_or_abc or is_line_safe_ignored(lines=lines, line_num=node.lineno):
                continue
            cname = node.name
            prod_refs = len(reCompile(rf"\b{cname}\b").findall(all_py_prod))
            test_refs = len(reCompile(rf"\b{cname}\b").findall(all_test_text))
            if prod_refs <= 1 and test_refs == 0:
                findings.append(Finding(
                    category="Interface Bloat",
                    severity="Advisory",
                    file_path=str(fp),
                    line=node.lineno,
                    title=f"Dead Python interface `{cname}` (0 consumers)",
                    explanation=f"`{cname}` inherits from Protocol/ABC but is never referenced in production or tests.",
                    recommendation=f"Remove unused protocol `{cname}` or connect concrete implementations.",
                ))

    return findings


# -----------------------------------------------------------------------------------------------
# Cross-Language Cognitive & Architectural Checks
# -----------------------------------------------------------------------------------------------


def audit_architectural_patterns(path: pathPath) -> typeList[Finding]:
    findings: typeList[Finding] = []
    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return findings

    lines = content.splitlines()
    re_select_where = reCompile(r"SELECT\s+.*FROM\s+\S+\s+WHERE", reIgnoreCase)
    re_insert = reCompile(r"INSERT\s+INTO", reIgnoreCase)

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(("//", "#", "*")):
            continue

        # Level 4: In-memory uniqueness check before INSERT in SQL
        if re_select_where.search(line) and idx + 15 < len(lines):
            window = "\n".join(lines[idx:idx + 15])
            if re_insert.search(window) and ("not found" in window.lower() or "len(" in window or "rows.Next" in window or "row is null" in window.lower()):
                findings.append(Finding(
                    category="Architectural Duplication",
                    severity="Medium",
                    file_path=str(path),
                    line=idx + 1,
                    title="Manual SELECT-before-INSERT uniqueness check",
                    explanation="Querying the database to check whether a record exists before executing INSERT creates a race condition and adds network latency.",
                    recommendation="Use `INSERT ... ON CONFLICT (...) DO NOTHING / DO UPDATE` or database unique constraints directly.",
                ))

        # Level 4: Manual retry loop around NATS or SafeSocket
        if ("for " in line or "while " in line) and idx + 10 < len(lines):  # safe:ignore
            window = "\n".join(lines[idx:idx + 10])
            if ("nc.Publish" in window or "nats." in window or "safesock" in window) and ("sleep" in window.lower() or "time.Sleep" in window):
                findings.append(Finding(
                    category="Redundant Retry Loop",
                    severity="Medium",
                    file_path=str(path),
                    line=idx + 1,
                    title="Manual retry/sleep loop around auto-reconnecting transport",
                    explanation="NATS and SafeSocket transports maintain internal reconnect buffers and automatic reconnection handlers. Adding manual retry loops causes latency spikes and thread exhaustion.",
                    recommendation="Rely on the transport client's connection lifecycle and error handlers instead of manual retry loops.",
                ))

        # Level 3: Silent placeholder fallbacks
        if "fallback" in line.lower() and ("127.0.0.1:" in line or "localhost:" in line):
            if "http://" in line or "tcp://" in line or "90" in line:
                findings.append(Finding(
                    category="Fail-Fast Violation",
                    severity="High",
                    file_path=str(path),
                    line=idx + 1,
                    title="Hardcoded loopback fallback address",
                    explanation="Providing a fallback IP:port masks configuration loading failures instead of aborting immediately.",
                    recommendation="Fail fast: return an error if dynamic capability resolution fails.",
                ))

    return [f for f in findings if not is_line_safe_ignored(lines=lines, line_num=f.line)]


# -----------------------------------------------------------------------------------------------
# Audit Runner & Document Generator
# -----------------------------------------------------------------------------------------------


def resolve_target_path(target_path: str) -> pathPath:
    p = pathPath(target_path)
    if p.is_absolute():
        return p
    if p.exists():
        return p.resolve()
    cwd = pathPath.cwd().resolve()
    for parent in [cwd] + list(cwd.parents):
        cand = parent / target_path
        if cand.exists():
            return cand.resolve()
        cand_vault = parent / "obsidian-brain" / target_path
        if cand_vault.exists():
            return cand_vault.resolve()
    return p.resolve()


# -----------------------------------------------------------------------------------------------


def audit_single_file_bloat(file_path: pathPath) -> typeList[typeDict[str, typeAny]]:
    """Audits a single non-test source file for mechanical and cognitive over-engineering."""
    if not file_path.is_file() or is_excluded_source_file(file_path=file_path):
        return []
    suffix = file_path.suffix.lower()
    findings: typeList[Finding] = []
    if suffix == ".py":
        try:
            content = file_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        lines = content.splitlines()
        allow_compat = file_path.name == "__init__.py" or "compat:reexport" in content[:1500]
        py_analyzer = PythonAnalyzer(str(file_path), allow_compat_wrappers=allow_compat)
        try:
            tree = astParse(content, filename=str(file_path))
            py_analyzer.visit(tree)
            if len(lines) > MAX_FILE_LOC_ADVISORY:
                py_analyzer.findings.append(Finding(
                    category="Structural Complexity",
                    severity="Advisory",
                    file_path=str(file_path),
                    line=1,
                    title=f"Large Python source file ({len(lines)} LOC > {MAX_FILE_LOC_ADVISORY})",
                    explanation="Large modules accumulate multiple responsibilities and slow down audits and testing.",
                    recommendation="Split cohesive sub-responsibilities into focused single-class modules.",
                ))
            for f in py_analyzer.findings:
                if not is_line_safe_ignored(lines=lines, line_num=f.line):
                    findings.append(f)
        except SyntaxError:
            return []
        findings.extend(audit_architectural_patterns(file_path))
    elif suffix == ".go":
        go_finds, _ = audit_go_file(file_path)
        findings.extend(go_finds)
        findings.extend(audit_architectural_patterns(file_path))
    elif suffix == ".rs":
        rs_finds, _ = audit_rust_file(file_path)
        findings.extend(rs_finds)
        findings.extend(audit_architectural_patterns(file_path))
    elif suffix in (".cpp", ".hpp", ".c", ".h"):
        findings.extend(audit_architectural_patterns(file_path))
    return [f.to_dict() for f in findings]


# -----------------------------------------------------------------------------------------------


def run_debloat_audit(target_path: str) -> typeDict[str, typeAny]:
    target = resolve_target_path(target_path)
    if not target.exists():
        return {
            "status": "error",
            "error": f"Path '{target_path}' (resolved: '{target}') does not exist",
            "scanned_path": str(target),
            "scanned_files": {"python": 0, "go": 0, "rust": 0},
            "total_findings": 0,
            "error_findings": 0,
            "advisory_findings": 0,
            "total_safe_invariants": 0,
            "findings": [],
            "safe_by_design": [],
        }

    all_findings: typeList[Finding] = []
    all_safe_items: typeList[SafeByDesignItem] = []
    scanned_counts = {"python": 0, "go": 0, "rust": 0}

    for root, dirs, files in osWalk(target):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith(".")]
        for f in sorted(files):
            file_path = pathPath(root) / f
            if is_excluded_source_file(file_path=file_path):
                continue
            suffix = file_path.suffix.lower()

            if suffix == ".py":
                scanned_counts["python"] += 1
                try:
                    content = file_path.read_text(encoding="utf-8", errors="ignore")
                    lines = content.splitlines()
                    allow_compat = file_path.name == "__init__.py" or "compat:reexport" in content[:1500]
                    py_analyzer = PythonAnalyzer(str(file_path), allow_compat_wrappers=allow_compat)
                    tree = astParse(content, filename=str(file_path))
                    py_analyzer.visit(tree)
                    if len(lines) > MAX_FILE_LOC_ADVISORY:
                        py_analyzer.findings.append(Finding(
                            category="Structural Complexity",
                            severity="Advisory",
                            file_path=str(file_path),
                            line=1,
                            title=f"Large Python source file ({len(lines)} LOC > {MAX_FILE_LOC_ADVISORY})",
                            explanation="Large modules accumulate multiple responsibilities.",
                            recommendation="Split cohesive sub-responsibilities into focused single-class modules.",
                        ))
                    for item in py_analyzer.findings:
                        if not is_line_safe_ignored(lines=lines, line_num=item.line):
                            all_findings.append(item)
                    all_safe_items.extend(py_analyzer.safe_items)
                except (OSError, SyntaxError):
                    continue
                all_findings.extend(audit_architectural_patterns(file_path))

            elif suffix == ".go":
                scanned_counts["go"] += 1
                go_finds, go_safes = audit_go_file(file_path)
                all_findings.extend(go_finds)
                all_safe_items.extend(go_safes)
                all_findings.extend(audit_architectural_patterns(file_path))

            elif suffix == ".rs":
                scanned_counts["rust"] += 1
                rs_finds, rs_safes = audit_rust_file(file_path)
                all_findings.extend(rs_finds)
                all_safe_items.extend(rs_safes)
                all_findings.extend(audit_architectural_patterns(file_path))

            elif suffix in (".cpp", ".hpp", ".c"):
                all_findings.extend(audit_architectural_patterns(file_path))

    # Level 3 repo-wide interface check (Advisory)
    all_findings.extend(audit_repo_interfaces(target=target))

    error_count = sum(1 for f in all_findings if f.severity in ("High", "Medium"))
    advisory_count = sum(1 for f in all_findings if f.severity == "Advisory")

    return {
        "status": "success",
        "scanned_path": str(target),
        "scanned_files": scanned_counts,
        "total_findings": len(all_findings),
        "error_findings": error_count,
        "advisory_findings": advisory_count,
        "total_safe_invariants": len(all_safe_items),
        "findings": [f.to_dict() for f in all_findings],
        "safe_by_design": [s.to_dict() for s in all_safe_items],
    }


# -----------------------------------------------------------------------------------------------


def generate_safe_by_design_markdown(results: typeDict[str, typeAny]) -> str:
    now_utc = dtDateTime.now(dtTimezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    path = results.get("scanned_path", "Workspace")
    safe_items = results.get("safe_by_design", [])
    iface_advisories = [f for f in results.get("findings", []) if f.get("category") == "Interface Bloat"]

    by_level = {1: [], 2: [], 3: [], 4: []}
    for item in safe_items:
        by_level[item["level"]].append(item)

    lines = [
        "---",
        "microservice: ecosystem-wide",
        "type: architecture",
        "status: active",
        "tags:",
        "- '#zone/3-fleet'",
        "- '#domain/architecture'",
        "- '#layer/standard'",
        "- '#type/architecture'",
        "- '#state/active'",
        "- '#service/ecosystem-wide'",
        "---",
        "# 15. Safe-by-Design Invariants & Concurrency Invariant Ledger",
        f"*Generated: {now_utc} | Target: `{path}`*",
        "",
        "> [!IMPORTANT]",
        "> This ledger establishes what is **formally safe by design** without locks, mutexes, or defensive double-checking.",
        "> AI agents and developers must consult this matrix before adding concurrency primitives or redundant validation.",
        "",
        "## 📊 Summary of Invariants",
        f"- **Level 1 (Memory & Primitives)**: {len(by_level[1])} verified atomic / immutable structures.",
        f"- **Level 2 (Runtime Concurrency)**: {len(by_level[2])} verified channel-transferred / asyncio-cooperative workflows.",
        f"- **Level 3 (Component Boundaries)**: Automated interface audit found {len(iface_advisories)} low-usage/dead interface advisory item(s).",
        "- **Level 4 (Fleet & Transports)**: Wire-format & database constraint guarantees.",
        "",
        "## 🔬 Level 1: Hardware & Memory Primitives (Zero Mutex Required)",
        "| File | Line | Identifier | Architecture Reason |",
        "| :--- | :--- | :--- | :--- |",
    ]

    for it in by_level[1][:25]:
        rel_f = osPathBasename(it["file"])
        lines.append(f"| `{rel_f}` | L{it['line']} | `{it['identifier']}` | {it['reason']} |")
    if not by_level[1]:
        lines.append("| - | - | None detected in target | - |")

    lines.extend([
        "",
        "## ⚡ Level 2: Runtime Concurrency Models (CSP & Cooperative Scheduling)",
        "| File | Line | Identifier | Concurrency Model Reason |",
        "| :--- | :--- | :--- | :--- |",
    ])

    for it in by_level[2][:25]:
        rel_f = osPathBasename(it["file"])
        lines.append(f"| `{rel_f}` | L{it['line']} | `{it['identifier']}` | {it['reason']} |")
    if not by_level[2]:
        lines.append("| - | - | None detected in target | - |")

    lines.extend([
        "",
        "## 🌐 Level 4: Fleet & Network Boundary Invariants",
        "- **Wire Serialization**: Cap'n Proto / Protobuf ensure strict byte-level type guarantees at socket ingress.",
        "- **Database Engine**: PostgreSQL `obsidiandb` handles uniqueness via unique indexes & `ON CONFLICT`.",
        "- **Transport Mesh**: SafeSocket & NATS maintain auto-reconnection pools; manual retry loops are prohibited.",
        "",
    ])

    return "\n".join(lines)


# -----------------------------------------------------------------------------------------------


def _find_workspace_root() -> pathPath:
    """Resolves the Bastien-Antigravity workspace root dynamically without hardcoded absolute paths."""
    resolved_here = pathPath(__file__).resolve()
    for parent in resolved_here.parents:
        if (parent / "AGENTS.md").is_file() and (parent / "docker-deployment").is_dir():
            return parent
    if len(resolved_here.parents) > 4:
        return resolved_here.parents[4]
    return resolved_here.parents[-1]


# -----------------------------------------------------------------------------------------------


def normalize_debloat_file_path(
    *,
    file_path: str,
    workspace_root: typeOptional[pathPath] = None,
) -> str:
    """Normalizes a finding file path to a portable POSIX workspace-relative path."""
    raw = str(file_path or "").replace("\\", "/").strip()
    if not raw:
        return ""
    ws = workspace_root
    if ws is None:
        ws = _find_workspace_root()
    p = pathPath(raw)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(ws.resolve()).as_posix()
        except ValueError:
            marker = f"/{ws.name}/"
            if marker in raw:
                return raw.split(marker, 1)[1]
            return p.as_posix()
    return raw.lstrip("./")


# -----------------------------------------------------------------------------------------------


def make_debloat_finding_key(
    *,
    file_path: str,
    category: str,
    title: str,
    workspace_root: typeOptional[pathPath] = None,
) -> str:
    """Builds a collision-free workspace-relative finding key (<rel_path>::<category>::<title>)."""
    norm_path = normalize_debloat_file_path(file_path=file_path, workspace_root=workspace_root)
    return f"{norm_path}::{category}::{title}"


# -----------------------------------------------------------------------------------------------


def get_default_baseline_path() -> pathPath:
    candidates = [
        "obsidian-brain/08-Squad-Agent/data/debloat_baseline.json",
        "08-Squad-Agent/data/debloat_baseline.json",
        "data/debloat_baseline.json",
        ".debloat_baseline.json",
    ]
    for c in candidates:
        resolved = resolve_target_path(c)
        if resolved.exists():
            return resolved
    return resolve_target_path("obsidian-brain/08-Squad-Agent/data/debloat_baseline.json")


# -----------------------------------------------------------------------------------------------


def main() -> None:
    parser = argArgumentParser(description="Unified Debloat Sentinel & AST Pattern Engine")
    parser.add_argument("pos_path", nargs="?", default=None, help="Optional positional target path to audit")
    parser.add_argument("--path", "-p", default=None, help="Target path to audit (default: .)")
    parser.add_argument("--json", "-j", action="store_true", help="Emit pure JSON output on stdout for agents")
    parser.add_argument("--generate-safe-doc", "-s", help="Output path for Safe-By-Design markdown ledger")
    parser.add_argument("--save-baseline", "-b", nargs="?", const="DEFAULT", help="Save current findings as baseline ledger")
    parser.add_argument("--diff", "-d", nargs="?", const="DEFAULT", help="Only show new findings compared to baseline ledger")
    args = parser.parse_args()

    target_path = args.path if args.path is not None else (args.pos_path if args.pos_path is not None else ".")
    results = run_debloat_audit(target_path)

    if args.save_baseline:
        base_p = get_default_baseline_path() if args.save_baseline == "DEFAULT" else resolve_target_path(args.save_baseline)
        base_p.parent.mkdir(parents=True, exist_ok=True)
        ws_root = _find_workspace_root()
        normalized_findings = []
        keys = []
        for f in results.get("findings", []):
            norm_f = dict(f)
            norm_f["file"] = normalize_debloat_file_path(file_path=f["file"], workspace_root=ws_root)
            normalized_findings.append(norm_f)
            keys.append(
                make_debloat_finding_key(
                    file_path=norm_f["file"],
                    category=f["category"],
                    title=f["title"],
                    workspace_root=ws_root,
                )
            )
        baseline_data = {
            "saved_at": dtDateTime.now(dtTimezone.utc).isoformat(),
            "target": normalize_debloat_file_path(file_path=str(results.get("scanned_path", "")), workspace_root=ws_root) or ".",
            "findings_count": len(normalized_findings),
            "findings": normalized_findings,
            "keys": sorted(set(keys)),
        }
        base_p.write_text(jsonDumps(baseline_data, indent=2), encoding="utf-8")
        print(f"💾 Saved Debloat Baseline ({len(baseline_data['findings'])} findings) to: {base_p}")
        return

    if args.diff:
        base_p = get_default_baseline_path() if args.diff == "DEFAULT" else resolve_target_path(args.diff)
        if not base_p.exists():
            if not args.json:
                print(f"⚠️ Baseline file not found: {base_p}. Run with --save-baseline first.")
        else:
            try:
                ws_root = _find_workspace_root()
                baseline_data = jsonLoads(base_p.read_text(encoding="utf-8"))
                known_keys = set(baseline_data.get("keys", []))
                for bf in baseline_data.get("findings", []):
                    if isinstance(bf, dict) and bf.get("file"):
                        known_keys.add(
                            make_debloat_finding_key(
                                file_path=bf["file"],
                                category=bf.get("category", ""),
                                title=bf.get("title", ""),
                                workspace_root=ws_root,
                            )
                        )
                new_findings = [
                    f for f in results.get("findings", [])
                    if make_debloat_finding_key(
                        file_path=f["file"],
                        category=f["category"],
                        title=f["title"],
                        workspace_root=ws_root,
                    ) not in known_keys
                ]
                results["findings"] = new_findings
                results["total_findings"] = len(new_findings)
                results["error_findings"] = sum(1 for f in new_findings if f.get("severity") in ("High", "Medium"))
                results["advisory_findings"] = sum(1 for f in new_findings if f.get("severity") == "Advisory")
                if not args.json:
                    print(f"🔍 Differential Audit against baseline: {base_p} ({len(known_keys)} known items ignored)")
            except Exception as e:
                if not args.json:
                    print(f"⚠️ Failed to parse baseline: {e}")

    if args.generate_safe_doc:
        doc = generate_safe_by_design_markdown(results)
        out_p = resolve_target_path(args.generate_safe_doc)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(doc, encoding="utf-8")
        print(f"✅ Generated Safe-by-Design Ledger: {out_p}")
        return

    if args.json:
        print(jsonDumps(results, indent=2))
        return

    print("=" * 75)
    print("🧹 UNIFIED DEBLOAT SENTINEL: LEAN AUDIT & SAFE-BY-DESIGN MATRIX")
    print("=" * 75)
    print(f"Target: {results.get('scanned_path')}")
    print(f"Files Scanned: {results.get('scanned_files')}")
    print(f"Safe-by-Design Invariants: {results.get('total_safe_invariants', 0)}")
    print(
        f"Findings: {results.get('total_findings', 0)} "
        f"(High/Medium: {results.get('error_findings', 0)}, Advisory: {results.get('advisory_findings', 0)})\n"
    )

    findings = results.get("findings", [])
    if not findings:
        print("✅ Lean Architecture Verified: Zero mechanical or cognitive bloat detected.")
        print("=" * 75)
        return

    for idx, f in enumerate(findings, 1):
        sev = f["severity"]
        color = "\033[96m" if sev == "Advisory" else ("\033[93m" if sev == "Medium" else "\033[91m")
        reset = "\033[0m"
        print(f"[{idx}] {color}[{sev}] {f['title']}{reset}")
        print(f"    File: {f['file']}:{f['line']}")
        print(f"    Category: {f['category']}")
        print(f"    Issue: {f['explanation']}")
        print(f"    👉 Recommendation: {f['recommendation']}\n")

    print("=" * 75)


if __name__ == "__main__":
    main()
