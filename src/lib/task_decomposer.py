#!/usr/bin/env python
# coding:utf-8
# strict:imports
# strict:lean

"""
ESSENTIAL PROCESS:
TaskDecomposer — Graph-Backed Proportional Complexity Gate and Verification Planner for the AI Squad.
Evaluates incoming user prompts across file scope, Tier 0-2 shared library blast radius, code-graph
inbound consumer counts, architectural layer span, and polyglot scope, recommending the appropriate
operational mode and explicit Zone-1 verification contract.

DATA FLOW:
1. Input:   Raw user request string plus optional code-graph inbound dependent counts.
2. Logic:   Scores complexity (1..10), classifies blast radius (LOCAL/MEDIUM/HIGH), recommends
            proportional mode (Mode 4 Direct-Action vs Mode 1 Spec-First vs Mode 3 Fleet-Commander),
            and builds an atomic micro-step plan with explicit verification commands.
3. Output:  Structured decomposition dictionary and formatted markdown execution plan.

KEY PARAMETERS:
- max_files_per_turn: Maximum coherent files per single step (default: 4).
- split_threshold:    Complexity score threshold triggering task splitting (default: 4).
- graph_impact_resolver: Optional callable returning inbound consumer count for a file path.
"""

from re import IGNORECASE as reIGNORECASE, findall as reFindall, search as reSearch
from typing import Any as typeAny, Callable as typeCallable, Dict as typeDict, List as typeList, Optional as typeOptional

# -----------------------------------------------------------------------------------------------

LAYER_KEYWORDS: typeDict[str, typeList[str]] = {
    "config_and_contracts": [
        "standalone.yaml", "native.yaml", "appconfig", "capability", "capabilities",
        "proto", "capnp", "openmfe", "contract", "version.txt",
    ],
    "storage_and_db": [
        "postgres", "timescale", "sql", "schema", "migration", "table", "query",
        "pgvector", "embeddings", "memory",
    ],
    "core_engine": [
        "controller", "agent", "orchestrator", "algorithm", "transformer", "ast",
        "concurrency", "task", "lifecycle", "autorepair",
    ],
    "transport_and_api": [
        "rest", "fastapi", "endpoint", "grpc", "nats", "event_bus", "safesocket",
        "sse", "stream", "webhook", "http",
    ],
    "ui_and_clients": [
        "web-interface", "mfe", "telegram", "discord", "dashboard", "frontend", "ui",
    ],
    "verification_and_docs": [
        "pytest", "unittest", "go test", "cargo test", "bdd", "feat-", "compliance",
        "debloat", "doc", "blueprint", "obsidian",
    ],
}

LANGUAGE_PATTERNS: typeDict[str, str] = {
    "python": r"\b(\.py|python|pytest|fastapi|asyncio)\b",
    "go": r"\b(\.go|golang|go\s+test|goroutine)\b",
    "rust": r"\b(\.rs|rust|cargo|tokio)\b",
    "cpp": r"\b(\.cpp|\.hpp|c\+\+|cmake)\b",
    "sql": r"\b(\.sql|postgres|timescaledb|select|insert)\b",
}

FILE_EXT_TO_LANGUAGE: typeDict[str, str] = {
    ".py": "python",
    ".go": "go",
    ".rs": "rust",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".h": "cpp",
    ".c": "cpp",
    ".sql": "sql",
}

DOC_OR_CONFIG_EXTS = (".md", ".yaml", ".yml", ".json")

TIER_0_TO_2_SHARED_REPOS = (
    "05-Fleet-Operation",
    "safe-socket",
    "distributed-config",
    "flexible-logger",
    "universal-logger",
    "microservice-toolbox",
)

CANONICAL_TOOLBOX_REMINDERS: typeList[str] = [
    "Version Resolution: ALWAYS call `config.get_version()` (Python) or `appConfig.GetVersion()` (Go). NEVER scan parent directories for `VERSION.txt`.",
    "Dynamic Networking: ALWAYS call `config.get_listen_addr(cap)`, `config.get_grpc_listen_addr(cap)`, or `config.get_rest_addr(cap)`. NEVER hardcode `127.0.0.1` or ports.",
    "Single Config Source: Read settings from `config.get_capability('<service>')`. NEVER chain `os.getenv()` fallbacks in business logic (`standalone.yaml` expands `${VAR:default}` at boot).",
    "Zero Config Paranoia: Trust `bootstrap_microservice` / `BootstrapService`. NEVER write `hasattr(self.config, ...)` or `isinstance(self.config.data, dict)` on hot paths.",
    "Safe-by-Design Concurrency: NEVER wrap Go `atomic.*` in `sync.Mutex`, NEVER use `asyncio.Lock` without an inner `await`, and NEVER write `os.path.exists()` before `open()` (TOCTOU).",
    "Strong Task References: Store every `asyncio.create_task()` / `loop.create_task()` in a strong reference set (`register_background_task`).",
    "Obsidian Alignment: Bind core controllers and interfaces with `@obsidian [[Doc-Title]]` and keep `03-Tech-Stack/` blueprints synchronized.",
    "Proportional Simplicity: Prefer flat, direct implementations; NEVER introduce single-caller interfaces, pass-through wrapper classes, or speculative config knobs without >=2 real consumers or a boundary contract.",
]

# -----------------------------------------------------------------------------------------------


class TaskDecomposer:
    """
    @obsidian [[15-Safe-By-Design-Invariants]]
    Evaluates prompt complexity and graph blast radius, recommending the proportional
    operational mode and explicit Zone-1 verification contract before implementation.
    """

    Name = "TaskDecomposer"

    def __init__(
        self,
        *,
        max_files_per_turn: int = 4,
        split_threshold: int = 4,
        graph_impact_resolver: typeOptional[typeCallable[[str], typeOptional[int]]] = None,
    ) -> None:
        self.max_files_per_turn = max_files_per_turn
        self.split_threshold = split_threshold
        self.graph_impact_resolver = graph_impact_resolver

    # -----------------------------------------------------------------------------------------------

    def _build_verification_contract(
        self,
        *,
        detected_languages: typeList[str],
        detected_files: typeList[str],
        detected_layers: typeList[str],
        blast_radius: str,
    ) -> typeList[str]:
        """Generates deterministic Zone-1 test and compliance commands for the task."""
        commands: typeList[str] = []
        if "go" in detected_languages:
            commands.append("GOWORK=off go test -v -race ./...")
        if "python" in detected_languages:
            commands.append("pytest -q")
        if "rust" in detected_languages:
            commands.append("cargo test --locked")
        if "cpp" in detected_languages:
            commands.append("ctest --test-dir build --output-on-failure")

        has_markdown = any(f.lower().endswith(".md") for f in detected_files)
        if has_markdown or (not detected_languages and "verification_and_docs" in detected_layers):
            commands.append("python3 obsidian-brain/08-Squad-Agent/main.py ensure-frontmatter --check")

        code_or_cfg_files = [f for f in detected_files if not f.lower().endswith(".md")]
        if code_or_cfg_files or detected_languages or not has_markdown:
            target_hint = (
                code_or_cfg_files[0]
                if len(code_or_cfg_files) == 1
                else (detected_files[0] if len(detected_files) == 1 else "<target_repo_or_file>")
            )
            commands.append(
                f"python3 obsidian-brain/08-Squad-Agent/main.py validate-compliance {target_hint} --strict-imports --strict-lean"
            )
        if blast_radius == "HIGH":
            commands.append("./fleet.sh audit --fleet")
        return commands

    # -----------------------------------------------------------------------------------------------

    def evaluate_complexity(
        self,
        prompt: str,
        *,
        inbound_dependents: typeOptional[typeDict[str, int]] = None,
    ) -> typeDict[str, typeAny]:
        """Computes a deterministic, blast-radius-aware complexity breakdown for a user request."""
        text = (prompt or "").strip()
        lower_text = text.lower()

        # 1. Extract explicit file paths/names mentioned in the prompt
        raw_files = reFindall(
            r"[A-Za-z0-9_./-]+\.(?:py|go|rs|cpp|hpp|h|md|yaml|yml|json|proto|sql)",
            text,
        )
        detected_files: typeList[str] = []
        for f in raw_files:
            clean_f = f.strip(".,:;()[]{}\"'")
            if clean_f and clean_f not in detected_files:
                detected_files.append(clean_f)

        # 2. Detect architectural layers touched
        detected_layers: typeList[str] = []
        for layer_name, keywords in LAYER_KEYWORDS.items():
            if any(kw in lower_text for kw in keywords):
                detected_layers.append(layer_name)

        # 3. Detect programming languages involved (file extensions first, then keywords; no blind python fallback)
        detected_languages: typeList[str] = []
        for f in detected_files:
            fl = f.lower()
            for ext, lang in FILE_EXT_TO_LANGUAGE.items():
                if fl.endswith(ext) and lang not in detected_languages:
                    detected_languages.append(lang)
        for lang, pattern in LANGUAGE_PATTERNS.items():
            if lang not in detected_languages and reSearch(pattern, lower_text, reIGNORECASE):
                detected_languages.append(lang)

        # 4. Count distinct action verbs / clauses
        action_matches = reFindall(
            r"\b(implement|refactor|fix|add|remove|migrate|audit|test|update|create|scaffold|sync|verify|enforce)\b",
            lower_text,
        )
        distinct_actions = sorted(list(set(action_matches)))

        is_fleet_wide = bool(
            reSearch(r"\b(fleet|all\s+repos|all\s+services|across\s+the\s+ecosystem|every\s+microservice)\b", lower_text)
        )

        # 5. Evaluate Tier 0-2 shared library & code-graph blast radius
        shared_repos_touched = [
            repo for repo in TIER_0_TO_2_SHARED_REPOS
            if repo.lower() in lower_text or any(repo.lower() in f.lower() for f in detected_files)
        ]
        resolved_dependents: typeDict[str, int] = dict(inbound_dependents or {})
        graph_verified = bool(inbound_dependents)
        if self.graph_impact_resolver is not None:
            for f in detected_files:
                if f not in resolved_dependents:
                    raw_cnt = self.graph_impact_resolver(f)
                    if raw_cnt is not None:
                        resolved_dependents[f] = int(raw_cnt)
                        graph_verified = True
        graph_impact_status = "verified" if graph_verified else "heuristic_only"
        high_impact_targets = [f for f, cnt in resolved_dependents.items() if cnt >= 3]

        if is_fleet_wide or shared_repos_touched or high_impact_targets:
            blast_radius = "HIGH"
        elif len(detected_layers) >= 2 or len(detected_languages) > 1:
            blast_radius = "MEDIUM"
        else:
            blast_radius = "LOCAL"

        # 6. Compute proportional complexity score (1..10) without penalizing detailed specs
        score = 1
        if len(detected_files) > self.max_files_per_turn:
            score += 3
        elif len(detected_files) >= 3:
            score += 2
        elif len(detected_files) >= 1:
            score += 1

        score += max(0, len(detected_layers) - 1)
        score += max(0, len(detected_languages) - 1) * 2
        if len(distinct_actions) >= 3:
            score += 1
        if blast_radius == "HIGH":
            score += 2
        score = min(score, 10)

        requires_split = (
            score >= self.split_threshold
            or len(detected_files) > self.max_files_per_turn
            or len(detected_layers) > 2
            or len(detected_languages) > 1
            or blast_radius == "HIGH"
        )

        is_docs_or_config_only = (
            bool(detected_files)
            and all(f.lower().endswith(DOC_OR_CONFIG_EXTS) for f in detected_files)
            and not detected_languages
        )
        effective_layers = detected_layers or (["verification_and_docs"] if is_docs_or_config_only else ["core_engine"])
        effective_languages = list(detected_languages)

        if is_fleet_wide or shared_repos_touched:
            recommended_mode = "Mode 3 (Fleet-Commander)"
        elif (
            "config_and_contracts" in effective_layers
            or "storage_and_db" in effective_layers
            or requires_split
        ):
            recommended_mode = "Mode 1 (Spec-First)"
        else:
            recommended_mode = "Mode 4 (Direct-Action)"

        verification_contract = self._build_verification_contract(
            detected_languages=effective_languages,
            detected_files=detected_files,
            detected_layers=effective_layers,
            blast_radius=blast_radius,
        )

        requires_senior_review = (
            not is_docs_or_config_only
            and (
                blast_radius == "HIGH"
                or recommended_mode in ("Mode 1 (Spec-First)", "Mode 3 (Fleet-Commander)")
            )
        )

        return {
            "complexity_score": score,
            "classification": "MULTI_STEP_REQUIRED" if requires_split else "ATOMIC",
            "requires_split": requires_split,
            "requires_senior_review": requires_senior_review,
            "blast_radius": blast_radius,
            "graph_impact_status": graph_impact_status,
            "recommended_mode": recommended_mode,
            "shared_repos_touched": shared_repos_touched,
            "high_impact_targets": high_impact_targets,
            "inbound_dependents": resolved_dependents,
            "verification_contract": verification_contract,
            "detected_files": detected_files,
            "detected_layers": effective_layers,
            "detected_languages": effective_languages,
            "distinct_actions": distinct_actions,
            "is_fleet_wide": is_fleet_wide,
        }

    # -----------------------------------------------------------------------------------------------

    def decompose_request(
        self,
        prompt: str,
        *,
        inbound_dependents: typeOptional[typeDict[str, int]] = None,
    ) -> typeDict[str, typeAny]:
        """
        Evaluates a request and decomposes it into ordered atomic micro-steps
        with targeted ecosystem guardrail reminders and an explicit verification contract.
        """
        analysis = self.evaluate_complexity(prompt, inbound_dependents=inbound_dependents)
        files = analysis["detected_files"]
        layers = analysis["detected_layers"]
        subtasks: typeList[typeDict[str, typeAny]] = []

        if not analysis["requires_split"]:
            subtasks.append({
                "step": 1,
                "layer": layers[0],
                "target_files": files[: self.max_files_per_turn],
                "objective": (
                    "Execute coherent atomic change in Mode 4 (Direct-Action) and verify against "
                    "the Explicit Verification Contract (Zone-1 tests + validate-compliance --strict-imports --strict-lean)."
                ),
            })
        else:
            step_num = 1
            # Step A: Configuration & Contracts first (if applicable)
            if "config_and_contracts" in layers or "storage_and_db" in layers:
                cfg_files = [f for f in files if f.endswith((".yaml", ".yml", ".proto", ".sql", ".json"))]
                subtasks.append({
                    "step": step_num,
                    "layer": "config_and_contracts",
                    "target_files": cfg_files[: self.max_files_per_turn],
                    "objective": (
                        "Align canonical configuration keys in `standalone.yaml` / `AppConfig` and schema contracts "
                        "(zero hardcoded ports, single canonical field name, fail-fast cold-path validation)."
                    ),
                })
                step_num += 1

            # Step B: Chunk implementation files in batches of at most `max_files_per_turn`
            code_files = [f for f in files if not f.endswith((".yaml", ".yml", ".proto", ".sql", ".md")) and "test" not in f]
            if code_files:
                for idx in range(0, len(code_files), self.max_files_per_turn):
                    batch = code_files[idx : idx + self.max_files_per_turn]
                    subtasks.append({
                        "step": step_num,
                        "layer": "core_engine",
                        "target_files": batch,
                        "objective": (
                            f"Implement core logic in {', '.join(batch)} using canonical `microservice-toolbox` APIs "
                            "and Bastien granular camelCase imports. Run `validate_compliance --strict-lean` immediately."
                        ),
                    })
                    step_num += 1
            else:
                for layer in layers:
                    if layer in ("config_and_contracts", "verification_and_docs"):
                        continue
                    subtasks.append({
                        "step": step_num,
                        "layer": layer,
                        "target_files": [],
                        "objective": (
                            f"Implement changes isolated to the `{layer}` layer (max {self.max_files_per_turn} files per step) "
                            "adhering strictly to `15-Safe-By-Design-Invariants.md`."
                        ),
                    })
                    step_num += 1

            # Step C: Final Verification, Debloat Gate & Documentation Sync
            test_and_doc_files = [f for f in files if "test" in f or f.endswith(".md")]
            subtasks.append({
                "step": step_num,
                "layer": "verification_and_docs",
                "target_files": test_and_doc_files[: self.max_files_per_turn],
                "objective": (
                    "Run unit tests (`pytest` / `go test`), execute `validate_compliance --strict-imports --strict-lean`, "
                    "and synchronize `@obsidian [[...]]` links and `03-Tech-Stack/` documentation."
                ),
            })

        return {
            **analysis,
            "subtasks": subtasks,
            "canonical_toolbox_reminders": list(CANONICAL_TOOLBOX_REMINDERS),
        }

    # -----------------------------------------------------------------------------------------------

    def format_execution_plan(
        self,
        prompt: str,
        *,
        inbound_dependents: typeOptional[typeDict[str, int]] = None,
    ) -> str:
        """Formats the decomposition result as an actionable markdown directive for the LLM context."""
        plan = self.decompose_request(prompt, inbound_dependents=inbound_dependents)
        langs_label = ", ".join(plan["detected_languages"]) if plan["detected_languages"] else "docs/config (none)"
        review_label = (
            "Required (high-blast / contract gate)"
            if plan["requires_senior_review"]
            else "Skipped (proportional Mode 4 fast-track)"
        )
        lines = [
            f"### 🧭 Complexity Gate Assessment: `{plan['classification']}` (Score: {plan['complexity_score']}/10)",
            f"- **Recommended Mode**: `{plan['recommended_mode']}`",
            f"- **Blast Radius**: `{plan['blast_radius']}` (`graph_impact_status={plan['graph_impact_status']}`)",
            f"- **Post-Diff Review (DebloatSentinel)**: {review_label}",
            f"- **Detected Layers**: `{', '.join(plan['detected_layers'])}`",
            f"- **Detected Languages**: `{langs_label}`",
        ]
        if plan["shared_repos_touched"]:
            lines.append(f"- **Tier 0-2 Shared Libraries**: `{', '.join(plan['shared_repos_touched'])}`")
        if plan["high_impact_targets"]:
            lines.append(f"- **High-Fanout Graph Targets (>=3 consumers)**: `{', '.join(plan['high_impact_targets'])}`")
        if plan["detected_files"]:
            lines.append(f"- **Target Files ({len(plan['detected_files'])})**: `{', '.join(plan['detected_files'])}`")

        lines.append(f"\n#### 🛠️ Execution Plan (Max {self.max_files_per_turn} Coherent Files/Step):")
        for task in plan["subtasks"]:
            files_str = f" (`{', '.join(task['target_files'])}`)" if task["target_files"] else ""
            lines.append(f"{task['step']}. **[{task['layer']}]**{files_str}: {task['objective']}")

        lines.append("\n#### ✅ Explicit Verification Contract:")
        for cmd in plan["verification_contract"]:
            lines.append(f"- `{cmd}`")

        lines.append("\n#### 🛡️ Non-Negotiable Ecosystem & Anti-Bloat Guardrails:")
        for rem in plan["canonical_toolbox_reminders"]:
            lines.append(f"- {rem}")

        return "\n".join(lines)

