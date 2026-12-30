#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Scans the fleet repositories for Go, Rust, and Python code, extracting structural patterns
(AST, Regex matching of structs, traits, interfaces) to build persona context for the AI RAG engine.

DATA FLOW:
1. Bootstraps the virtual environment.
2. Acquires a cross-platform process lock (via microservice-toolbox) to prevent concurrent runs.
3. Walks the directory structure to identify Go, Rust, and Python files.
4. Parses files and extracts metrics (imports, unwraps, exceptions, goroutines).
5. Writes Markdown RAG profiles to the Core KMS telemetry store.
6. Prunes old run profiles (keeping the latest 3).

KEY PARAMETERS:
- repo_path: Workspace root to scan.
- output_dir: Destination folder for telemetry reports.
"""

from argparse import ArgumentParser as argparseArgumentParser
from ast import Attribute as astAttribute, Name as astName, NodeVisitor as astNodeVisitor, Tuple as astTuple, parse as astParse
from collections import Counter as colCounter
from datetime import datetime as dtDatetime, timezone as dtTimezone
from json import dump as jsonDump
from os import listdir as osListdir, makedirs as osMakedirs, remove as osRemove, walk as osWalk
from os.path import abspath as osPathAbspath, getsize as osPathGetsize, join as osPathJoin
from re import findall as reFindall, finditer as reFinditer
from time import time as timeTime

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice
from microservice_toolbox.utils.process_lock import prevent_double_start as toolboxPreventDoubleStart

# -----------------------------------------------------------------------------
# Extractor Classes
# -----------------------------------------------------------------------------

class PythonExtractor(astNodeVisitor):
    def __init__(self):
        self.imports = colCounter()
        self.exceptions_caught = colCounter()
        self.logging_calls = colCounter()
        self.class_names = []
        self.func_names = []
        self.async_funcs = 0

    def visit_Import(self, node):
        for alias in node.names:
            self.imports[alias.name] += 1
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.module:
            self.imports[node.module] += 1
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        self.class_names.append(node.name)
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        self.func_names.append(node.name)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node):
        self.async_funcs += 1
        self.func_names.append(node.name)
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        if node.type:
            names = self._get_exception_names(node.type)
            for name in names:
                self.exceptions_caught[name] += 1
        self.generic_visit(node)

    def _get_exception_names(self, node):
        if isinstance(node, astName):
            return [node.id]
        elif isinstance(node, astAttribute):
            val = getattr(node.value, 'id', '')
            if val:
                return [f"{val}.{node.attr}"]
            return [node.attr]
        elif isinstance(node, astTuple):
            res = []
            for elt in node.elts:
                res.extend(self._get_exception_names(elt))
            return res
        return []

    def visit_Call(self, node):
        if isinstance(node.func, astAttribute):
            if isinstance(node.func.value, astName) and node.func.value.id in ('log', 'logger', 'logging'):
                self.logging_calls[node.func.attr] += 1
            elif isinstance(node.func.value, astAttribute) and getattr(node.func.value, 'attr', None) in ('logger', 'log'):
                self.logging_calls[node.func.attr] += 1
        self.generic_visit(node)


class GoExtractor:
    def __init__(self):
        self.interfaces = colCounter()
        self.structs = colCounter()
        self.goroutines = 0
        self.panics = 0
        self.error_checks = 0

    def parse(self, content):
        for match in reFinditer(r'type\s+([A-Z]\w*)\s+interface', content):
            self.interfaces[match.group(1)] += 1
        for match in reFinditer(r'type\s+([A-Z]\w*)\s+struct', content):
            self.structs[match.group(1)] += 1
        self.goroutines += len(reFindall(r'go\s+func', content))
        self.panics += len(reFindall(r'panic\(', content))
        self.error_checks += len(reFindall(r'if\s+err\s*!=\s*nil', content))


class RustExtractor:
    def __init__(self):
        self.traits = colCounter()
        self.structs = colCounter()
        self.unwraps = 0
        self.matches = 0

    def parse(self, content):
        for match in reFinditer(r'(?:pub(?:\([^)]+\))?\s+)?trait\s+([A-Z]\w*)', content):
            self.traits[match.group(1)] += 1
        for match in reFinditer(r'(?:pub(?:\([^)]+\))?\s+)?struct\s+([A-Z]\w*)', content):
            self.structs[match.group(1)] += 1
        self.unwraps += len(reFindall(r'\.unwrap\(\)', content))
        self.matches += len(reFindall(r'match\s+', content))


def extract_personas(repo_path, output_dir, is_daemon, logger=None):
    osMakedirs(output_dir, exist_ok=True)
    start_time = timeTime()
    scanned_files = {"python": 0, "go": 0, "rust": 0}

    py_ext = PythonExtractor()
    go_ext = GoExtractor()
    rs_ext = RustExtractor()

    for root, dirs, files in osWalk(repo_path):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in ('venv', '.venv', '__pycache__', 'node_modules', 'target', 'dist', 'build', 'vendor')]
        
        for file in files:
            filepath = osPathJoin(root, file)
            try:
                if osPathGetsize(filepath) > 1024 * 1024:
                    continue
                if file.endswith('.py'):
                    scanned_files["python"] += 1
                    with open(filepath, 'r', encoding='utf-8') as f:
                        tree = astParse(f.read(), filename=filepath)
                        py_ext.visit(tree)
                elif file.endswith('.go'):
                    scanned_files["go"] += 1
                    with open(filepath, 'r', encoding='utf-8') as f:
                        go_ext.parse(f.read())
                elif file.endswith('.rs'):
                    scanned_files["rust"] += 1
                    with open(filepath, 'r', encoding='utf-8') as f:
                        rs_ext.parse(f.read())
            except (OSError, SyntaxError, UnicodeDecodeError):
                continue

    now_utc = dtDatetime.now(dtTimezone.utc)
    timestamp = now_utc.strftime("%Y%m%d_%H%M%S")

    py_content = [
        f"# 🐍 Python Persona RAG Context",
        f"*Generated: {now_utc.isoformat()}*",
        f"",
        f"> [!WARNING]",
        f"> This is static telemetry showing current codebase statistics. It does NOT define standard rules.",
        f"> Always prioritize the hard-coded rules in `07-Core-KMS/Role-Prompts/03-Developer/Squad/Python-Integration-Specialist.md`.",
        f"",
        f"## ⚙️ Architecture Trends",
        f"- **Async Adoptions**: {py_ext.async_funcs} asynchronous functions defined.",
        f"## 🔥 Core Dependencies (Top 10)",
        "\n".join([f"- `{imp}` ({c} times)" for imp, c in py_ext.imports.most_common(10)]),
        f"## 🛡️ Error Handling (Top 10)",
        "\n".join([f"- `except {exc}:` ({c} times)" for exc, c in py_ext.exceptions_caught.most_common(10)]),
        f"## 📝 Logging Culture (Top 10)",
        "\n".join([f"- `logger.{meth}()` ({c} times)" for meth, c in py_ext.logging_calls.most_common(10)])
    ]
    with open(osPathJoin(output_dir, f"persona_python_{timestamp}.md"), 'w', encoding='utf-8') as f:
        f.write("\n".join(py_content))

    go_content = [
        f"# 🐹 Go Persona RAG Context",
        f"*Generated: {now_utc.isoformat()}*",
        f"",
        f"> [!WARNING]",
        f"> This is static telemetry showing current codebase statistics. It does NOT define standard rules.",
        f"> Always prioritize the hard-coded rules in `07-Core-KMS/Role-Prompts/03-Developer/Squad/Go-Systems-Specialist.md`.",
        f"",
        f"## ⚙️ Architecture Trends",
        f"- **Standard Error Checks (`if err != nil`)**: {go_ext.error_checks}",
        f"- **Panics**: {go_ext.panics}",
        f"- **Goroutines (`go func`)**: {go_ext.goroutines}",
        f"## 🧩 Top Interfaces",
        "\n".join([f"- `type {i} interface`" for i, c in go_ext.interfaces.most_common(10)]),
        f"## 🏗️ Top Structs",
        "\n".join([f"- `type {s} struct`" for s, c in go_ext.structs.most_common(10)])
    ]
    with open(osPathJoin(output_dir, f"persona_go_{timestamp}.md"), 'w', encoding='utf-8') as f:
        f.write("\n".join(go_content))

    rs_content = [
        f"# 🦀 Rust Persona RAG Context",
        f"*Generated: {now_utc.isoformat()}*",
        f"",
        f"> [!WARNING]",
        f"> This is static telemetry showing current codebase statistics. It does NOT define standard rules.",
        f"> Always prioritize the hard-coded rules in `07-Core-KMS/Role-Prompts/03-Developer/Squad/Rust-Safety-Specialist.md`.",
        f"",
        f"## ⚙️ Architecture Trends",
        f"- **Pattern Matching (`match`)**: {rs_ext.matches}",
        f"- **Unwraps (`.unwrap()`)**: {rs_ext.unwraps} (Hint: try to minimize these!)",
        f"## 🧩 Top Traits",
        "\n".join([f"- `pub trait {t}`" for t, c in rs_ext.traits.most_common(10)]),
        f"## 🏗️ Top Structs",
        "\n".join([f"- `struct {s}`" for s, c in rs_ext.structs.most_common(10)])
    ]
    with open(osPathJoin(output_dir, f"persona_rust_{timestamp}.md"), 'w', encoding='utf-8') as f:
        f.write("\n".join(rs_content))

    try:
        output_entries = osListdir(output_dir)
    except OSError:
        output_entries = []
    for lang in ['python', 'go', 'rust']:
        files = [f for f in output_entries if f.startswith(f"persona_{lang}_") and f.endswith(".md")]
        files.sort(reverse=True)
        for old_file in files[3:]:
            try:
                osRemove(osPathJoin(output_dir, old_file))
            except OSError:
                continue

    duration_ms = int((timeTime() - start_time) * 1000)
    manifest = {
        "timestamp": timestamp,
        "generated_at": dtDatetime.now(dtTimezone.utc).isoformat(),
        "status": "ready",
        "duration_ms": duration_ms,
        "files_scanned": scanned_files,
        "artifacts": {
            "python": f"persona_python_{timestamp}.md",
            "go": f"persona_go_{timestamp}.md",
            "rust": f"persona_rust_{timestamp}.md"
        },
        "metrics_summary": {
            "python": {
                "async_functions": py_ext.async_funcs,
                "total_classes": len(py_ext.class_names),
                "total_functions": len(py_ext.func_names),
                "top_imports": dict(py_ext.imports.most_common(10)),
                "top_exceptions": dict(py_ext.exceptions_caught.most_common(10)),
                "top_logging_calls": dict(py_ext.logging_calls.most_common(10))
            },
            "go": {
                "error_checks": go_ext.error_checks,
                "panics": go_ext.panics,
                "goroutines": go_ext.goroutines,
                "top_interfaces": dict(go_ext.interfaces.most_common(10)),
                "top_structs": dict(go_ext.structs.most_common(10))
            },
            "rust": {
                "matches": rs_ext.matches,
                "unwraps": rs_ext.unwraps,
                "top_traits": dict(rs_ext.traits.most_common(10)),
                "top_structs": dict(rs_ext.structs.most_common(10))
            }
        }
    }

    manifest_path = osPathJoin(output_dir, "manifest.json")
    with open(manifest_path, 'w', encoding='utf-8') as f:
        jsonDump(manifest, f, indent=2)

    flag_path = osPathJoin(output_dir, ".persona_ready")
    with open(flag_path, 'w', encoding='utf-8') as f:
        f.write(timestamp)
    
    total_files = sum(scanned_files.values())
    if logger:
        logger.info(f"Persona Extraction complete ({duration_ms}ms, {total_files} files scanned). Manifest saved to {manifest_path}")


def main():
    toolboxBootstrapMicroservice(__file__, app_name="squad_agent_persona_extractor")

    parser = argparseArgumentParser(description="Fleet Persona Extractor")
    parser.add_argument("--daemon", action="store_true", help="Run silently in background")
    args = parser.parse_args()

    toolboxPreventDoubleStart("persona_extractor")

    from lib.orchestration_lib import resolve_vault_and_workspace, get_logger
    logger = get_logger("PersonaExtractor")
    vault_root, workspace_root = resolve_vault_and_workspace(__file__)
    
    output_dir = osPathJoin(str(vault_root), "07-Core-KMS", "quick-overview", "ast-patterns")
    output_dir = osPathAbspath(output_dir)

    if logger:
        logger.info(f"Initiating AST persona extraction across {workspace_root}...")
    extract_personas(str(workspace_root), output_dir, args.daemon, logger=logger)


if __name__ == '__main__':
    main()
