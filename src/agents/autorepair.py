#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Real-Time Fleet Incident Subscriber & Capability-Aware Tiered Auto-Repair Coordinator.
Listens on brain-partitioned NATS subjects emitted by watchdog-agent, enriches incidents
with correlated TimescaleDB history & source snippets, classifies severity Tiers 1-4 per
Prompt-Fleet-AutoRepair.md, and gates mutations behind isolated /tmp git worktree tests
and 3-strike circuit breakers.

DATA FLOW:
1. Subscribes to '<prefix>[.<brain_id>].fleet.incident' on SquadEventBus.
2. Enforces RestartCircuitBreaker (<=3 strikes / 120s) and EventDeduplicator.
3. Queries watchdog_agent.fleet_error_logs + read-only source context around target file.
4. Performs Gemini/deterministic Tier 1-4 triage; verifies patches inside /tmp git worktrees
   when writable host & toolchains exist, else creates proposal for 1-click Telegram/REST approval.
5. Persists incident records into watchdog_agent.fleet_incidents and dispatches alerts.

KEY PARAMETERS:
- event_bus: SquadEventBus NATS/Local pub-sub handle.
- pg_pool: PostgreSQL pool targeting obsidiandb schema watchdog_agent.
- notif_client: NotificationClient for real-time operator alerts.
"""

from asyncio import get_running_loop as asyncioGetRunningLoop, to_thread as asyncioToThread
from collections import deque as collectionsDeque
from datetime import datetime as dtDateTime, timezone as dtTimezone
from json import dumps as jsonDumps, loads as jsonLoads
from logging import getLogger as loggingGetLogger
from os import environ as osEnviron
from pathlib import Path as pathlibPath
from subprocess import (
    DEVNULL as subprocessDevnull,
    PIPE as subprocessPipe,
    CompletedProcess as subprocessCompletedProcess,
    run as subprocessRun,
)
from typing import (
    Any as typeAny,
    Callable as typeCallable,
    Dict as typeDict,
    List as typeList,
    Optional as typeOptional,
    Tuple as typeTuple,
)

from google import genai as googleGenai
from google.genai import types as googleGenaiTypes

from src.interfaces import SquadEventBus
from src.lib.orchestration_lib import resolve_vault_and_workspace
from src.lib.pg_pool import (
    ensure_fleet_error_schema,
    list_fleet_incidents,
    query_recent_fleet_errors,
    upsert_fleet_incident,
)
from .autorepair_breaker import RestartCircuitBreaker
from .autorepair_models import (
    _BLOCKED_PATCH_DIRS,
    _BLOCKED_PATCH_FILES,
    _MAX_MEMORY_INCIDENTS,
    _MAX_PATCH_LINES,
    _OPEN_INCIDENT_STATUSES,
    _TIER_NAMES,
    RuntimeCapabilities,
    _get_cap_section,
    _incident_signature,
    _parse_bool_flag,
    _resolve_autorepair_enabled,
    classify_incident_tier,
    resolve_incident_subject,
    validate_proposed_diff,
)
from .autorepair_worktree import (
    apply_patch_in_dir,
    check_upstream_dependencies,
    resolve_git_root,
    select_verification_command,
    trigger_watchdog_restart,
    verify_patch_in_worktree,
)

# -----------------------------------------------------------------------------------------------


class AutoRepairCoordinator:
    """Real-time Watchdog incident consumer and capability-aware Tiered Auto-Repair coordinator."""

    def __init__(
        self,
        *,
        config: typeAny,
        logger: typeAny,
        pg_pool: typeAny,
        event_bus: typeOptional[SquadEventBus],
        notif_client: typeOptional[typeAny] = None,
        on_incident_change: typeOptional[typeCallable[[], None]] = None,
    ):
        self.config = config
        self.logger = logger if logger is not None else loggingGetLogger("AutoRepair")
        self.pool = pg_pool
        self.event_bus = event_bus
        self.notif_client = notif_client
        self.on_incident_change = on_incident_change

        vault_root, workspace_root = resolve_vault_and_workspace(__file__)
        self.vault_root = vault_root
        self.workspace_root = workspace_root

        if self.config is None:
            raise ValueError("AutoRepair : Validated AppConfig is required at startup")

        self._squad_cap = _get_cap_section(self.config, "squad_agent")
        self._nats_cap = _get_cap_section(self.config, "nats")
        self.enabled = _resolve_autorepair_enabled(self._squad_cap)
        self._last_cfg_enabled = self.enabled

        # auto_apply always starts disabled (False) and requires authenticated runtime toggle
        self.capabilities = RuntimeCapabilities.detect(
            self.workspace_root,
            self.config,
            auto_apply=False,
        )
        self.circuit_breaker = RestartCircuitBreaker(max_strikes=3, window_sec=120.0)

        self.brain_id = self._resolve_brain_id()
        self.subject_prefix = self._resolve_subject_prefix()
        self.incident_topic = resolve_incident_subject(self.subject_prefix, self.brain_id)
        self.system_prompt = self._load_autorepair_prompt()
        self.genai_client = self._resolve_genai_client()
        self.model_name = self._resolve_model_name()

        self._recent_order: collectionsDeque = collectionsDeque(maxlen=_MAX_MEMORY_INCIDENTS)
        self._incidents: typeDict[str, typeDict[str, typeAny]] = {}
        self._open_by_signature: typeDict[typeTuple[str, str, str, str, str], str] = {}
        self._seen_order: collectionsDeque = collectionsDeque(maxlen=1000)
        self._seen_hashes: set = set()
        self._nats_subs: typeList[typeAny] = []
        self._incident_cb: typeOptional[typeCallable[[typeDict[str, typeAny]], typeAny]] = None
        self._worktree_seq: int = 0

        self.paused_reason: str = "" if self.enabled else "Disabled via configuration (squad_agent.autorepair.enabled=false)"
        self.updated_at: str = dtDateTime.now(dtTimezone.utc).isoformat()
        self._metrics: typeDict[str, int] = {
            "processed": 0,
            "coalesced": 0,
            "skipped_while_disabled": 0,
            "repaired": 0,
        }

        live_cb = getattr(self.config, "on_live_conf_update", None)
        if callable(live_cb):
            live_cb(self._on_live_conf_update)

    def _on_live_conf_update(self, _updated: typeAny) -> None:
        """Applies live AppConfig changes to autorepair.enabled and refreshes decrypted LLM credentials."""
        squad_cap = _get_cap_section(self.config, "squad_agent")
        self._squad_cap = squad_cap
        self.model_name = self._resolve_model_name()
        self.genai_client = self._resolve_genai_client()
        if "autorepair" not in squad_cap:
            return
        try:
            cfg_enabled = _resolve_autorepair_enabled(squad_cap)
        except ValueError as err:
            self.logger.error(f"AutoRepair : Ignoring malformed live config update ({err})")
            return
        if cfg_enabled == self._last_cfg_enabled:
            return
        self._last_cfg_enabled = cfg_enabled
        reason = "" if cfg_enabled else "Disabled via live configuration update"
        self.set_enabled(cfg_enabled, reason=reason)

    def set_enabled(self, enabled: bool, reason: str = "", auto_apply: typeOptional[bool] = None) -> typeDict[str, typeAny]:
        """Enables or disables autonomous AutoRepair incident triage dynamically on the fly."""
        self.enabled = bool(enabled)
        if auto_apply is not None:
            self.capabilities.auto_apply = bool(auto_apply)
        self.paused_reason = "" if self.enabled else (reason.strip() or "Paused on the fly by operator")
        self.updated_at = dtDateTime.now(dtTimezone.utc).isoformat()
        self.logger.info(
            f"AutoRepair : Runtime state updated -> enabled={self.enabled}, auto_apply={self.capabilities.auto_apply}"
            + (f" ({self.paused_reason})" if self.paused_reason else "")
        )
        if self.on_incident_change:
            self.on_incident_change()
        return self.get_autorepair_status()

    def get_autorepair_status(self) -> typeDict[str, typeAny]:
        """Returns current runtime toggle, capabilities, open incident count, and circuit breaker snapshot."""
        open_count = sum(
            1 for inc in self._incidents.values() if inc.get("status") in _OPEN_INCIDENT_STATUSES
        )
        cap_dict = self.capabilities.to_dict()
        return {
            "enabled": self.enabled,
            "paused_reason": self.paused_reason,
            "updated_at": self.updated_at,
            "incident_topic": self.incident_topic,
            "brain_id": self.brain_id,
            "open_incidents": open_count,
            "metrics": dict(self._metrics),
            "circuit_breaker": self.circuit_breaker.status_snapshot(),
            **cap_dict,
        }

    def unfreeze_service(self, service_name: str, brain_id: typeOptional[str] = None) -> typeDict[str, typeAny]:
        """Resets 3-strike circuit breaker freeze for a service and closes stale FROZEN signature locks."""
        target_brain = brain_id or self.brain_id
        was_frozen = self.circuit_breaker.unfreeze(target_brain, service_name)
        for sig, inc_id in list(self._open_by_signature.items()):
            if sig[0] == target_brain and sig[1] == service_name:
                rec = self._incidents.get(inc_id)
                if rec and rec.get("status") == "FROZEN":
                    self._open_by_signature.pop(sig, None)
        if self.on_incident_change:
            self.on_incident_change()
        return {
            "service_name": service_name,
            "brain_id": target_brain,
            "was_frozen": was_frozen,
            "circuit_breaker": self.circuit_breaker.status_snapshot(),
        }

    def _resolve_brain_id(self) -> str:
        configured = self._squad_cap.get("target_brain_id")
        if configured:
            return str(configured).strip()
        env_brain = osEnviron.get("TARGET_BRAIN_ID", "").strip()
        return env_brain if env_brain else "obsidian-brain"

    def _resolve_subject_prefix(self) -> str:
        raw = self._nats_cap.get("subject_prefix")
        return str(raw).strip() if raw and str(raw).strip() else "bastien-antigravity"

    def _resolve_model_name(self) -> str:
        configured = self._squad_cap.get("gemini_model")
        if isinstance(configured, str) and configured.strip() and not configured.strip().startswith("${"):
            return configured.strip()
        llm_slice = self._squad_cap.get("llm")
        if isinstance(llm_slice, dict):
            llm_model = llm_slice.get("model")
            if isinstance(llm_model, str) and llm_model.strip() and not llm_model.strip().startswith("${"):
                return llm_model.strip()
        env_model = osEnviron.get("GEMINI_MODEL", "").strip()
        if env_model and not env_model.startswith("${"):
            return env_model
        return ""

    def _resolve_genai_client(self) -> typeOptional[typeAny]:
        data = getattr(self.config, "data", None)
        if isinstance(data, dict) and data.get("genai_client"):
            return data["genai_client"]
        configured_key = self._squad_cap.get("gemini_api_key")
        raw_key = (
            str(configured_key).strip()
            if configured_key and not str(configured_key).strip().startswith("${")
            else osEnviron.get("GEMINI_API_KEY", "").strip()
        )
        if raw_key.startswith("${"):
            raw_key = ""
        if raw_key:
            decrypt_fn = getattr(self.config, "decrypt_secret", None)
            if callable(decrypt_fn):
                try:
                    raw_key = str(decrypt_fn(raw_key)).strip()
                except Exception as err:
                    self.logger.error(f"AutoRepair : Failed to decrypt squad_agent.gemini_api_key ({err}).")
                    return None
        if not raw_key:
            return None
        try:
            return googleGenai.Client(api_key=raw_key)
        except Exception as e:
            self.logger.warning(f"AutoRepair : Could not initialize Gemini client ({e}); deterministic triage active.")
            return None

    def _load_autorepair_prompt(self) -> str:
        prompt_path = self.vault_root / "07-Core-KMS" / "Role-Prompts" / "15-AutoRepair" / "Prompt-Fleet-AutoRepair.md"
        try:
            return prompt_path.read_text(encoding="utf-8")
        except OSError:
            return "You are the Fleet Healer & Auto-Repair Sentinel. Produce concise root_cause and minimal unified diff."

    # -----------------------------------------------------------------------------------------------

    async def start(self) -> None:
        """Verifies schema readiness, hydrates open incidents, and subscribes to NATS incident alerts."""
        loop = asyncioGetRunningLoop()
        if self.pool:
            await loop.run_in_executor(None, ensure_fleet_error_schema, self.pool, self.logger)
            existing = await loop.run_in_executor(
                None, lambda: list_fleet_incidents(self.pool, self.logger, brain_id=self.brain_id, limit=100)
            )
            for item in reversed(existing):
                self._index_incident_memory(item)

        if not self.event_bus:
            self.logger.warning("AutoRepair : EventBus not configured; running without live NATS incident subscription.")
            return

        async def _incident_cb(payload: typeDict[str, typeAny]) -> None:
            try:
                await self.handle_incident(payload)
            except Exception as err:
                self.logger.error(f"AutoRepair : Unhandled incident processing failure: {err}")

        self._incident_cb = _incident_cb
        subs = await self.event_bus.subscribe(self.incident_topic, callback=_incident_cb)
        if subs:
            self._nats_subs = subs
        self.logger.info(
            f"AutoRepair : Listening on '{self.incident_topic}' (enabled={self.enabled}, mode={self.capabilities.to_dict()['execution_mode']})"
        )

    async def stop(self) -> None:
        if self.event_bus and (self._nats_subs or self._incident_cb is not None):
            await self.event_bus.unsubscribe(self.incident_topic, self._incident_cb, self._nats_subs)
            self._nats_subs = []
            self._incident_cb = None

    # -----------------------------------------------------------------------------------------------

    def _index_incident_memory(self, record: typeDict[str, typeAny]) -> None:
        inc_id = record["incident_id"]
        if inc_id not in self._incidents and len(self._recent_order) == self._recent_order.maxlen:
            evicted = self._recent_order[0]
            self._incidents.pop(evicted, None)
        if inc_id not in self._incidents:
            self._recent_order.append(inc_id)
        self._incidents[inc_id] = record

        sig = _incident_signature(
            str(record.get("brain_id") or self.brain_id),
            str(record.get("service_name", "")),
            record,
        )
        if record.get("status") in _OPEN_INCIDENT_STATUSES:
            self._open_by_signature[sig] = inc_id
        elif self._open_by_signature.get(sig) == inc_id:
            self._open_by_signature.pop(sig, None)

    def _remember_incident(self, record: typeDict[str, typeAny]) -> None:
        self._index_incident_memory(record)
        if self.pool:
            upsert_fleet_incident(self.pool, self.logger, record)

    async def _remember_incident_async(self, record: typeDict[str, typeAny]) -> None:
        self._index_incident_memory(record)
        if self.pool is not None:
            loop = asyncioGetRunningLoop()
            await loop.run_in_executor(None, upsert_fleet_incident, self.pool, self.logger, dict(record))

    def _resolve_service_repo(self, service_name: str) -> typeOptional[pathlibPath]:
        if not service_name:
            return None
        direct = (self.workspace_root / service_name).resolve()
        if direct.is_dir():
            return direct
        dashed = (self.workspace_root / service_name.replace("_", "-")).resolve()
        if dashed.is_dir():
            return dashed
        if service_name in ("squad_agent", "squad-agent", "08-Squad-Agent"):
            cand = self.vault_root / "08-Squad-Agent"
            if cand.is_dir():
                return cand
        if service_name in ("rag_engine", "rag-engine", "09-RAG-Engine"):
            cand = self.vault_root / "09-RAG-Engine"
            if cand.is_dir():
                return cand
        for candidate_name in (service_name, service_name.replace("_", "-")):
            sat_cand = (self.vault_root / "06-Microservices" / candidate_name).resolve()
            if sat_cand.is_dir():
                return sat_cand
        return None

    def _read_source_context(self, service_name: str, filename: str, line_number: str) -> typeTuple[str, str]:
        """Reads a bounded 30-line source excerpt without leaving workspace_root."""
        if not filename:
            return "", ""
        repo_dir = self._resolve_service_repo(service_name)
        search_root = repo_dir or self.workspace_root

        target: typeOptional[pathlibPath] = None
        rel_candidate = pathlibPath(filename)
        if not rel_candidate.is_absolute():
            direct = (search_root / rel_candidate).resolve()
            try:
                direct.relative_to(self.workspace_root)
                if direct.is_file():
                    target = direct
            except ValueError:
                return "", ""

        if target is None:
            basename = pathlibPath(filename).name
            for found in search_root.rglob(basename):
                if any(part in (".git", "target", "node_modules", ".venv", "vendor") for part in found.parts):
                    continue
                try:
                    resolved = found.resolve()
                    resolved.relative_to(self.workspace_root)
                    if resolved.is_file():
                        target = resolved
                        break
                except ValueError:
                    continue

        if target is None:
            return "", ""

        try:
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            relpath = str(target.relative_to(self.workspace_root))
        except (OSError, ValueError):
            return "", ""

        try:
            ln = max(1, int(line_number))
        except (ValueError, TypeError):
            ln = 1
        start = max(0, ln - 15)
        end = min(len(lines), ln + 15)
        excerpt = "\n".join(f"{idx + 1}: {lines[idx]}" for idx in range(start, end))
        return relpath, excerpt

    # -----------------------------------------------------------------------------------------------

    async def _run_rca(
        self,
        payload: typeDict[str, typeAny],
        tier: int,
        recent_errors: typeList[typeDict[str, typeAny]],
        relpath: str,
        excerpt: str,
    ) -> typeDict[str, str]:
        tier_label = _TIER_NAMES.get(tier, _TIER_NAMES[4])
        default_rca = {
            "root_cause": f"{tier_label} detected in {payload.get('service_name', 'unknown')}: {payload.get('message', '')}",
            "target_relpath": relpath,
            "proposed_diff": "",
            "action_hint": payload.get("suggested_action") or f"Inspect {relpath or payload.get('filename', 'service logs')} around line {payload.get('line_number', '?')}",
        }
        if not self.genai_client or not self.model_name:
            if self.genai_client and not self.model_name:
                self.logger.error(
                    "AutoRepair : Missing 'capabilities.squad_agent.gemini_model' in configuration YAML; deterministic triage active."
                )
            return default_rca

        prompt_body = jsonDumps(
            {
                "incident": payload,
                "classified_tier": tier,
                "target_relpath": relpath,
                "source_excerpt": excerpt[:4000],
                "recent_db_errors": recent_errors[:5],
                "capabilities": self.capabilities.to_dict(),
                "instruction": (
                    "Respond strictly with JSON object keys: "
                    "root_cause (string), target_relpath (string), proposed_diff (minimal unified diff or empty string), action_hint (string)."
                ),
            },
            indent=2,
        )
        try:
            resp = await asyncioToThread(
                self.genai_client.models.generate_content,
                model=self.model_name,
                contents=[googleGenaiTypes.Content(role="user", parts=[googleGenaiTypes.Part.from_text(text=prompt_body)])],
                config=googleGenaiTypes.GenerateContentConfig(
                    system_instruction=self.system_prompt,
                    response_mime_type="application/json",
                ),
            )
            parsed = jsonLoads(resp.text or "{}")
            return {
                "root_cause": str(parsed.get("root_cause") or default_rca["root_cause"]),
                "target_relpath": str(parsed.get("target_relpath") or relpath),
                "proposed_diff": str(parsed.get("proposed_diff") or ""),
                "action_hint": str(parsed.get("action_hint") or default_rca["action_hint"]),
            }
        except Exception as e:
            self.logger.warning(f"AutoRepair : Gemini RCA fallback ({e}); returning deterministic triage.")
            return default_rca

    # -----------------------------------------------------------------------------------------------

    def _resolve_git_root(self, repo_dir: pathlibPath) -> typeTuple[typeOptional[pathlibPath], pathlibPath]:
        """Resolves the enclosing git repository root inside workspace_root and its relative service subdir."""
        return resolve_git_root(workspace_root=self.workspace_root, repo_dir=repo_dir)

    def _apply_patch_in_dir(self, git_root: pathlibPath, diff_text: str) -> subprocessCompletedProcess:
        """Applies a unified diff at git_root, handling workspace-prefixed paths (-p2 / -p3) cleanly."""
        return apply_patch_in_dir(git_root=git_root, diff_text=diff_text)

    def _verify_patch_in_worktree(self, service_name: str, target_relpath: str, diff_text: str, incident_id: str) -> typeTuple[bool, str]:
        """Verifies a candidate unified diff inside an isolated temporary git worktree without mutating HEAD."""
        self._worktree_seq += 1
        repo_dir = self._resolve_service_repo(service_name)
        return verify_patch_in_worktree(
            workspace_root=self.workspace_root,
            capabilities=self.capabilities,
            repo_dir=repo_dir,
            service_name=service_name,
            diff_text=diff_text,
            incident_id=incident_id,
            worktree_seq=self._worktree_seq,
        )

    def _select_verification_command(self, repo_dir: pathlibPath) -> typeOptional[typeList[str]]:
        return select_verification_command(repo_dir=repo_dir, capabilities=self.capabilities)

    # -----------------------------------------------------------------------------------------------

    def _check_upstream_dependencies(self) -> typeTuple[bool, str]:
        """Checks configured upstream dependency listeners cleanly before restarting a Tier 3 service."""
        return check_upstream_dependencies(config=self.config)

    def _trigger_watchdog_restart(self, service_name: str) -> typeTuple[bool, str]:
        return trigger_watchdog_restart(
            watchdog_rest_url=self.capabilities.watchdog_rest_url,
            service_name=service_name,
        )

    def _append_audit_log(self, record: typeDict[str, typeAny]) -> None:
        if not self.capabilities.workspace_writable:
            return
        log_path = self.vault_root / "05-Fleet-Operation" / "02-Deployment-Logs" / "AutoRepair-Log.md"
        ts = dtDateTime.now(dtTimezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = (
            f"\n### [{ts}] Incident {record['incident_id']}: {record['service_name']}\n"
            f"- **Error**: {record.get('filename', '')}:{record.get('line_number', '')} - {record['message']}\n"
            f"- **Root Cause**: Tier {record['tier']} - {record.get('root_cause', '')}\n"
            f"- **Remedial Action**: {record.get('action_taken', record['status'])}\n"
            f"- **Verification**: {record.get('verification_output', 'N/A')[:240]}\n"
        )
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(entry)
        except OSError as e:
            self.logger.warning(f"AutoRepair : Could not append AutoRepair-Log.md ({e}).")

    # -----------------------------------------------------------------------------------------------

    def _seen_event(self, dedupe_key: str) -> bool:
        if not dedupe_key:
            return False
        if dedupe_key in self._seen_hashes:
            return True
        if len(self._seen_order) == self._seen_order.maxlen:
            evicted = self._seen_order[0]
            self._seen_hashes.discard(evicted)
        self._seen_order.append(dedupe_key)
        self._seen_hashes.add(dedupe_key)
        return False

    async def handle_incident(self, payload: typeDict[str, typeAny]) -> typeDict[str, typeAny]:
        """Processes an incoming IncidentEvent cleanly with toggle gating, coalescing, and bounded side effects."""
        incident_id = str(payload.get("incident_id") or "").strip()
        service_name = str(payload.get("service_name") or "").strip()
        if not incident_id or not service_name:
            return {}

        if not self.enabled:
            self._metrics["skipped_while_disabled"] += 1
            return {
                "incident_id": incident_id,
                "service_name": service_name,
                "status": "DISABLED",
                "enabled": False,
                "reason": self.paused_reason,
            }

        dedupe_key = str(payload.get("event_hash") or incident_id)
        if self._seen_event(dedupe_key):
            return self._incidents.get(incident_id, {})

        brain_id = str(payload.get("brain_id") or self.brain_id)
        sig = _incident_signature(brain_id, service_name, payload)
        existing_id = self._open_by_signature.get(sig)
        if existing_id and existing_id in self._incidents:
            existing = self._incidents[existing_id]
            if existing.get("status") in _OPEN_INCIDENT_STATUSES:
                existing["occurrence_count"] = int(existing.get("occurrence_count", 1)) + int(payload.get("occurrence_count", 1))
                self._metrics["coalesced"] += 1
                await self._remember_incident_async(existing)
                if self.on_incident_change:
                    self.on_incident_change()
                return existing

        self._metrics["processed"] += 1
        tier = classify_incident_tier(payload)
        loop = asyncioGetRunningLoop()

        if self.circuit_breaker.is_frozen(brain_id, service_name):
            record = {
                "incident_id": incident_id,
                "brain_id": brain_id,
                "event_hash": str(payload.get("event_hash", "")),
                "service_name": service_name,
                "hostname": str(payload.get("hostname", "")),
                "level_str": str(payload.get("level_str", "ERROR")),
                "tier": tier,
                "status": "FROZEN",
                "filename": str(payload.get("filename", "")),
                "line_number": str(payload.get("line_number", "")),
                "message": str(payload.get("message", "")),
                "root_cause": "3-strike circuit breaker already tripped (>3 incidents in 120s).",
                "proposed_patch": "",
                "target_relpath": "",
                "verification_output": "",
                "action_taken": "Frozen: manual review required.",
                "occurrence_count": int(payload.get("occurrence_count", 1)),
            }
            await self._remember_incident_async(record)
            await self._notify_operator("CRITICAL", record)
            return record

        recent_errors: typeList[typeDict[str, typeAny]] = []
        if self.pool:
            recent_errors = await loop.run_in_executor(
                None,
                lambda: query_recent_fleet_errors(self.pool, self.logger, brain_id=brain_id, service_name=service_name, limit=10),
            )

        relpath, excerpt = self._read_source_context(
            service_name, str(payload.get("filename", "")), str(payload.get("line_number", ""))
        )
        rca = await self._run_rca(payload, tier, recent_errors, relpath, excerpt)

        verified = False
        verify_out = "Proposal-only mode: runtime lacks writable workspace or isolated test verification."
        if rca["proposed_diff"] and self.capabilities.workspace_writable and self.capabilities.git_available:
            verified, verify_out = await loop.run_in_executor(
                None,
                self._verify_patch_in_worktree,
                service_name,
                rca["target_relpath"],
                rca["proposed_diff"],
                incident_id,
            )

        record = {
            "incident_id": incident_id,
            "brain_id": brain_id,
            "event_hash": str(payload.get("event_hash", "")),
            "service_name": service_name,
            "hostname": str(payload.get("hostname", "")),
            "level_str": str(payload.get("level_str", "ERROR")),
            "tier": tier,
            "status": "AWAITING_APPROVAL",
            "filename": str(payload.get("filename", "")),
            "line_number": str(payload.get("line_number", "")),
            "message": str(payload.get("message", "")),
            "root_cause": rca["root_cause"],
            "proposed_patch": rca["proposed_diff"],
            "target_relpath": rca["target_relpath"],
            "verification_output": verify_out,
            "action_taken": rca["action_hint"],
            "occurrence_count": int(payload.get("occurrence_count", 1)),
        }

        await self._remember_incident_async(record)

        can_auto_execute = self.capabilities.auto_apply and (tier in (1, 2, 3) or verified)
        if can_auto_execute:
            _, record = await self.approve_incident(incident_id)
        else:
            await self._notify_operator("ERROR", record)

        if self.on_incident_change:
            self.on_incident_change()
        return record

    # -----------------------------------------------------------------------------------------------

    async def approve_incident(self, incident_id: str) -> typeTuple[bool, typeDict[str, typeAny]]:
        """Applies a verified patch (when applicable) and restarts the affected service via Watchdog REST."""
        record = self.get_incident(incident_id)
        if not record:
            return False, {"error": f"Incident '{incident_id}' not found"}

        brain_id = record.get("brain_id", self.brain_id)
        service_name = record["service_name"]
        tier = int(record.get("tier", 4))

        frozen, strikes = self.circuit_breaker.record_strike(brain_id, service_name)
        if frozen:
            record["status"] = "FROZEN"
            record["action_taken"] = f"Circuit breaker tripped ({strikes} strikes/120s); restart aborted."
            await self._remember_incident_async(record)
            await self._notify_operator("CRITICAL", record)
            return False, record

        loop = asyncioGetRunningLoop()
        if tier == 3:
            deps_ok, dep_msg = await loop.run_in_executor(None, self._check_upstream_dependencies)
            if not deps_ok:
                record["status"] = "UPSTREAM_BLOCKED"
                record["action_taken"] = f"Deferred restart per Tier 3 invariant: {dep_msg}"
                await self._remember_incident_async(record)
                return False, record

        has_patch = bool(record.get("proposed_patch"))
        if has_patch:
            if not self.capabilities.workspace_writable or not self.capabilities.git_available:
                record["status"] = "PROPOSAL_ONLY"
                record["action_taken"] = "Cannot apply diff in read-only or git-less environment."
                await self._remember_incident_async(record)
                return False, record

            repo_dir = self._resolve_service_repo(service_name)
            git_root, _ = self._resolve_git_root(repo_dir) if repo_dir is not None else (None, pathlibPath("."))
            if repo_dir is None or git_root is None:
                return False, {"error": f"Git repository for '{service_name}' not found"}

            diff_ok, diff_reason, target_files = validate_proposed_diff(record["proposed_patch"], git_root, repo_dir)
            if not diff_ok:
                record["status"] = "VERIFICATION_FAILED"
                record["action_taken"] = f"Patch safety gate rejected diff: {diff_reason}"
                await self._remember_incident_async(record)
                return False, record

            dirty_check = await loop.run_in_executor(
                None,
                lambda: subprocessRun(
                    ["git", "status", "--porcelain", "--", *target_files],
                    cwd=str(git_root),
                    stdout=subprocessPipe,
                    stderr=subprocessDevnull,
                    text=True,
                ),
            )
            if dirty_check.stdout.strip():
                record["status"] = "DIRTY_WORKTREE_BLOCKED"
                record["action_taken"] = f"Aborted apply: uncommitted local changes detected in {', '.join(target_files)}"
                await self._remember_incident_async(record)
                return False, record

            verified, verify_out = await loop.run_in_executor(
                None,
                self._verify_patch_in_worktree,
                service_name,
                record.get("target_relpath", ""),
                record["proposed_patch"],
                incident_id,
            )
            record["verification_output"] = verify_out
            if not verified:
                record["status"] = "VERIFICATION_FAILED"
                record["action_taken"] = "Patch aborted: isolated worktree verification failed."
                await self._remember_incident_async(record)
                return False, record

            ts_tag = dtDateTime.now(dtTimezone.utc).strftime("%Y%m%d%H%M%S")
            await loop.run_in_executor(
                None,
                lambda: subprocessRun(
                    ["git", "tag", f"restore-point/autorepair-{service_name}-{ts_tag}"],
                    cwd=str(git_root),
                    stdout=subprocessDevnull,
                    stderr=subprocessDevnull,
                ),
            )
            apply_res = await loop.run_in_executor(
                None,
                lambda: self._apply_patch_in_dir(git_root, record["proposed_patch"]),
            )
            if apply_res.returncode != 0:
                record["status"] = "APPLY_FAILED"
                record["action_taken"] = f"git apply failed: {apply_res.stdout.strip()}"
                await self._remember_incident_async(record)
                return False, record

        restarted, restart_msg = await loop.run_in_executor(None, self._trigger_watchdog_restart, service_name)
        if restarted:
            record["status"] = "REPAIRED"
            self._metrics["repaired"] += 1
        elif has_patch:
            record["status"] = "PATCH_APPLIED_RESTART_PENDING"
        else:
            record["status"] = "RESTART_PENDING"
        record["action_taken"] = f"Watchdog restart ({'ok' if restarted else 'deferred'}): {restart_msg}"
        await self._remember_incident_async(record)
        self._append_audit_log(record)

        if self.on_incident_change:
            self.on_incident_change()
        return True, record

    async def reject_incident(self, incident_id: str, reason: str = "") -> typeTuple[bool, typeDict[str, typeAny]]:
        record = self.get_incident(incident_id)
        if not record:
            return False, {"error": f"Incident '{incident_id}' not found"}
        record["status"] = "REJECTED"
        record["action_taken"] = reason or "Rejected by operator."
        await self._remember_incident_async(record)
        if self.on_incident_change:
            self.on_incident_change()
        return True, record

    async def resolve_incident(self, incident_id: str, note: str = "") -> typeTuple[bool, typeDict[str, typeAny]]:
        """Marks an active incident manually resolved without applying automated restarts."""
        record = self.get_incident(incident_id)
        if not record:
            return False, {"error": f"Incident '{incident_id}' not found"}
        record["status"] = "RESOLVED"
        record["action_taken"] = note or "Marked resolved by operator."
        await self._remember_incident_async(record)
        if self.on_incident_change:
            self.on_incident_change()
        return True, record

    def list_incidents(self, limit: int = 50) -> typeList[typeDict[str, typeAny]]:
        if self.pool:
            rows = list_fleet_incidents(self.pool, self.logger, brain_id=self.brain_id, limit=limit)
            if rows:
                return rows
        ordered = [self._incidents[inc_id] for inc_id in reversed(self._recent_order) if inc_id in self._incidents]
        return ordered[:limit]

    def get_incident(self, incident_id: str) -> typeOptional[typeDict[str, typeAny]]:
        if incident_id in self._incidents:
            return self._incidents[incident_id]
        if self.pool:
            for item in list_fleet_incidents(self.pool, self.logger, limit=200):
                if item.get("incident_id") == incident_id:
                    self._incidents[incident_id] = item
                    return item
        return None

    async def _notify_operator(self, level: str, record: typeDict[str, typeAny]) -> None:
        if not self.notif_client:
            return
        msg = (
            f"[AutoRepair:{record['status']}] {record['incident_id']} | "
            f"{record['service_name']} (Tier {record['tier']})\n"
            f"Cause: {record.get('root_cause', '')[:220]}\n"
            f"Action: {record.get('action_taken', '')[:220]}"
        )
        try:
            await self.notif_client.send_alert(level, msg, "autorepair", record["service_name"])
        except Exception as e:
            self.logger.warning(f"AutoRepair : Notification alert dispatch failed ({e}).")
