#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS: CommandController
  Unified backend router and operational controller for Bastien-Antigravity squad execution.
  Exposes centralized handlers for user chat events across CLI, Web, Discord, and Telegram.

DATA FLOW:
  1. Input:   Raw user text payload, session/channel ID, and target options.
  2. Logic:   Retrieves recent context + long-term semantic RAG context, stores the turn
              in PostgreSQL, and routes/triggers command and agent lifecycles.
  3. Output:  Structured result payload (text answer and action flags).

KEY PARAMETERS:
  - config:   Active bootstrap configuration settings.
  - logger:   UniLog logger instance.
"""

from asyncio import (
    Task as asyncioTask,
    create_subprocess_exec as asyncioCreateSubprocessExec,
    create_task as asyncioCreateTask,
    get_running_loop as asyncioGetRunningLoop,
    run as asyncioRun,
    subprocess as asyncioSubprocess,
)
from inspect import isawaitable as inspectIsawaitable
from json import dumps as jsonDumps
from pathlib import Path as pathPath
from sys import argv as sysArgv, executable as sysExecutable
from time import time as timeTime
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

from microservice_toolbox.utils.bootstrap import bootstrap_microservice as toolboxBootstrapMicroservice

toolboxBootstrapMicroservice(__file__, app_name="squad_agent_controller")

from interfaces import Command, MemoryStore
from lib.pg_pool import ensure_fleet_error_schema, get_pg_pool, list_fleet_incidents, resolve_schema_name
from lib.memory import ShortTermMemory, PostgresMemoryStore, RAGMemoryStore, DualLayerMemoryStore

# -----------------------------------------------------------------------------------------------

class CommandController(Command):
    """
    Unified controller coordinating conversational context flow, RAG queries,
    and agent subcommand dispatching.
    """

    Name = "CommandController"

    def __init__(self, *, config: typeAny, logger: typeAny):
        self.config = config
        self.logger = logger
        self.schema = resolve_schema_name(__file__)
        self.pool = get_pg_pool(config=self.config, logger=self.logger)
        if self.pool:
            ensure_fleet_error_schema(self.pool, self.logger)
        self.incident_healer: typeOptional[typeAny] = None
        self.event_bus: typeOptional[typeAny] = None
        self._telegram_menu: typeOptional[typeAny] = None
        self._background_tasks: set = set()
        self.agents: typeList[typeAny] = []
        self.agent_states: typeDict[str, str] = {}
        self.grpc_ready: bool = True
        self.repo_root = pathPath(__file__).resolve().parent.parent.parent
        caps = (self.config.data or {}).get("capabilities") or {}
        squad_cap = caps.get("squad_agent") or {}
        self.brain_id = squad_cap.get("target_brain_id") or "obsidian-brain"
        self.version = self._load_version()
        self.memory = self._setup_memory()
        self.notif_client = self._setup_notification_client()

    # -----------------------------------------------------------------------------------------------

    def register_background_task(self, task: asyncioTask, name: str = "background_task") -> None:
        """
        Retains a strong reference to a background asyncio Task per ecosystem concurrency standards
        and logs any unhandled exception upon completion.
        """
        self._background_tasks.add(task)

        def _on_done(done_task: asyncioTask) -> None:
            self._background_tasks.discard(done_task)
            if done_task.cancelled():
                return
            exc = done_task.exception()
            if exc is not None:
                self.logger.error(f"{self.Name} : Background task '{name}' failed with exception: {exc}")
                if name in self.agent_states:
                    self.agent_states[name] = "failed"

        task.add_done_callback(_on_done)

    # -----------------------------------------------------------------------------------------------

    async def publish_fleet_state_mutation(
        self,
        *,
        mutation_type: str,
        payload: typeDict[str, typeAny],
        brain_id: typeOptional[str] = None,
    ) -> typeDict[str, typeAny]:
        """Publishes a durable fleet state mutation via the attached SquadEventBus JetStream transport."""
        bus = self.event_bus
        if bus is None:
            return {"published": False, "durable": False, "reason": "no_event_bus"}
        pub_fn = getattr(bus, "publish_state_mutation", None)
        if not callable(pub_fn):
            return {"published": False, "durable": False, "reason": "unsupported_event_bus"}
        target_brain = brain_id or self.brain_id
        try:
            result = pub_fn(mutation_type=mutation_type, payload=payload, brain_id=target_brain)
            if inspectIsawaitable(result):
                result = await result
            return result if isinstance(result, dict) else {"published": True, "durable": False}
        except Exception as exc:
            self.logger.error(f"{self.Name} : Failed to publish fleet state mutation '{mutation_type}': {exc}")
            return {"published": False, "durable": False, "error": str(exc)}

    # -----------------------------------------------------------------------------------------------

    def _emit_state_mutation_bg(
        self,
        *,
        mutation_type: str,
        payload: typeDict[str, typeAny],
        brain_id: typeOptional[str] = None,
    ) -> None:
        """Schedules a fleet state mutation publish from synchronous controller methods."""
        if self.event_bus is None:
            return
        coro = self.publish_fleet_state_mutation(
            mutation_type=mutation_type,
            payload=payload,
            brain_id=brain_id,
        )
        try:
            loop = asyncioGetRunningLoop()
        except RuntimeError:
            asyncioRun(coro)
            return
        task = loop.create_task(coro)
        self.register_background_task(task, name=f"state_mutation:{mutation_type}")

    # -----------------------------------------------------------------------------------------------

    async def start_and_supervise_agents(self, agents: typeList[typeAny]) -> int:
        """
        Starts collaborative agent daemons with explicit lifecycle state tracking
        ('starting' -> 'ready' | 'failed') and readiness verification.
        """
        self.agents = list(agents)
        ready_count = 0
        for agent in self.agents:
            role = getattr(agent, "role_name", agent.__class__.__name__)
            target_brain = getattr(agent, "target_brain_id", None)
            state_key = (
                role
                if role not in self.agent_states or target_brain in ("obsidian-brain", "root", "main", None)
                else f"{target_brain}:{role}"
            )
            self.agent_states[state_key] = "starting"
            try:
                await agent.start()
                if getattr(agent, "running", False):
                    self.agent_states[state_key] = "ready"
                    ready_count += 1
                else:
                    self.agent_states[state_key] = "failed"
                    self.logger.error(f"{self.Name} : Agent '{state_key}' completed start() without entering running state.")
            except Exception as exc:
                self.agent_states[state_key] = "failed"
                self.logger.error(f"{self.Name} : Agent '{state_key}' failed during startup: {exc}")
        await self.publish_fleet_state_mutation(
            mutation_type="agents_supervised",
            payload={
                "ready_count": ready_count,
                "total_agents": len(self.agents),
                "agent_states": dict(self.agent_states),
            },
        )
        return ready_count

    # -----------------------------------------------------------------------------------------------

    def _setup_notification_client(self) -> typeOptional[typeAny]:
        """Dynamically initializes NotificationClient from microservice-toolbox."""
        try:
            from microservice_toolbox.notification import NotificationClient
            return NotificationClient.from_config(self.config, self.logger)
        except Exception as e:
            self.logger.warning(f"{self.Name} : Could not initialize NotificationClient ({e}). Alert dispatch will be skipped.")
            return None

    # -----------------------------------------------------------------------------------------------

    async def dispatch_alert(self, level: str, message: str, *tags: str) -> bool:
        """Dispatches operational alerts to notif-server via NotificationClient."""
        if not self.notif_client:
            return False
        try:
            await self.notif_client.send_alert(level, message, *tags)
            return True
        except Exception as e:
            self.logger.error(f"{self.Name} : Failed to dispatch notification alert ({e})")
            return False

    # -----------------------------------------------------------------------------------------------

    def dispatch_alert_sync(self, level: str, message: str, *tags: str) -> bool:
        """Synchronously dispatches operational alerts to notif-server via NotificationClient."""
        if not self.notif_client:
            return False
        try:
            self.notif_client.send_alert_sync(level, message, *tags)
            return True
        except Exception as e:
            self.logger.error(f"{self.Name} : Failed to dispatch synchronous notification alert ({e})")
            return False

    # -----------------------------------------------------------------------------------------------

    def _load_version(self) -> str:
        """Loads version dynamically from AppConfig / VERSION.txt (fail-fast)."""
        if self.config is not None:
            return self.config.get_version()
        from microservice_toolbox.version import get_version
        return get_version(caller_file=__file__)

    # -----------------------------------------------------------------------------------------------

    def _setup_memory(self) -> MemoryStore:
        """Sets up the dynamic dual-layer memory layers."""
        # 1. Setup short-term memory layer
        if self.pool:
            short_term = PostgresMemoryStore(
                config=self.config,
                logger=self.logger,
                pg_pool=self.pool,
                schema=self.schema,
                brain_id=self.brain_id
            )
        else:
            short_term = ShortTermMemory(
                config=self.config,
                logger=self.logger,
                max_size=50
            )

        # 2. Setup long-term semantic layer
        long_term = RAGMemoryStore(
            config=self.config,
            logger=self.logger,
            tenant=self.brain_id,
            client=self.config.data.get("rag_client")
        )

        # 3. Combine into unified DualLayer memory manager
        return DualLayerMemoryStore(
            config=self.config,
            logger=self.logger,
            short_term=short_term,
            long_term=long_term
        )

    # -----------------------------------------------------------------------------------------------

    def process_message(
        self,
        *,
        channel: str,
        session_id: str,
        user_msg: str,
        task_context: typeOptional[typeDict[str, typeAny]] = None,
    ) -> typeDict[str, typeAny]:
        """
        Receives user input from a synchronous client/CLI facade, persists the user turn,
        hydrates short-term and semantic RAG context, and dispatches onto the Squad Event Bus.
        """
        self.logger.info("{0} : Incoming message on channel '{1}' (session: {2})".format(self.Name, channel, session_id))

        # 1. Persist user turn
        user_turn = {"role": "user", "sender": "user", "content": user_msg}
        self.memory.add(user_turn, session_id)

        # 2. Retrieve integrated short-term & long-term history context
        context_turns = self.memory.retrieve(user_msg, session_id, limit=10)

        # 3. Dispatch to active Squad Event Bus / LocalEventBus for autonomous agent execution
        target_topic = (
            f"bastien-antigravity.{self.brain_id}.squad.chat"
            if self.brain_id and self.brain_id not in ("obsidian-brain", "root", "main")
            else "bastien-antigravity.squad.chat"
        )
        payload_data: typeDict[str, typeAny] = {
            "sender": "user",
            "channel": channel,
            "session_id": session_id,
            "content": user_msg,
            "source_brain_id": self.brain_id,
            "reply_topic": target_topic,
        }
        if task_context is not None:
            payload_data["task_context"] = dict(task_context)
        dispatched = False
        try:
            if hasattr(self, "event_bus") and self.event_bus:
                try:
                    loop = asyncioGetRunningLoop()
                    pub_task = loop.create_task(self.event_bus.publish(target_topic, payload_data))
                    self.register_background_task(pub_task, name=f"publish:{session_id}")
                except RuntimeError:
                    asyncioRun(self.event_bus.publish(target_topic, payload_data))
                dispatched = True
            else:
                from src.messaging import LocalEventBus
                LocalEventBus.publish(target_topic, payload_data)
                dispatched = True
        except Exception as e:
            self.logger.warning(f"{self.Name} : Event bus dispatch warning in process_message: {e}")

        response_text = (
            "Received message. Context window hydrated with {0} history turn(s). "
            "Dispatched to squad topic '{1}'."
        ).format(len(context_turns), target_topic)
        
        # 4. Persist assistant acknowledgement turn
        assistant_turn = {"role": "assistant", "sender": "orchestrator", "content": response_text}
        self.memory.add(assistant_turn, session_id)

        return {
            "status": "success",
            "answer": response_text,
            "context_size": len(context_turns),
            "session_id": session_id,
            "brain_id": self.brain_id,
            "dispatched": dispatched
        }

    # -----------------------------------------------------------------------------------------------

    async def get_status(self) -> typeDict[str, typeAny]:
        """Checks Squad daemon layer health including gRPC and agent readiness states."""
        failed_agents = [r for r, state in self.agent_states.items() if state == "failed"]
        is_healthy = bool(self.grpc_ready) and len(failed_agents) == 0
        status_label = "Healthy" if is_healthy else "Degraded"
        return {
            "healthy": is_healthy,
            "status": status_label,
            "version": self.version,
            "timestamp": int(timeTime()),
            "brain_id": self.brain_id,
            "grpc_ready": self.grpc_ready,
            "agent_states": dict(self.agent_states)
        }

    async def get_active_mode(self) -> str:
        """Reads active mode from the orchestration manual."""
        mode_file = self.repo_root.parent / "00-AI-Orchestration" / "Config" / "MODE-MANUAL.md"
        choice = "4"
        try:
            with open(mode_file, 'r', encoding='utf-8') as f:
                for line in f:
                    if line.startswith("active_mode:"):
                        choice = line.split(":")[1].strip()
                        break
        except FileNotFoundError:
            return choice
        except Exception as e:
            self.logger.warning(f"{self.Name} : Error reading active mode: {e}")
        return choice

    def get_mode_details(self, mode: str) -> tuple:
        """Returns name and description for a mode."""
        from src.core.switch_mode import MODES
        return MODES.get(mode, ("Unknown Mode", "N/A"))

    async def switch_mode(self, mode: str) -> tuple[bool, str]:
        """Switches active mode in configuration files."""
        from src.core.switch_mode import apply_mode_protocol, MODES
        if mode not in MODES:
            return False, f"Invalid mode: {mode}"
        try:
            success = apply_mode_protocol(mode, vault_root_override=self.repo_root.parent)
            if success:
                await self.publish_fleet_state_mutation(
                    mutation_type="mode_switched",
                    payload={"mode": mode, "mode_name": MODES[mode][0]},
                )
                return True, f"Successfully switched to {MODES[mode][0]}"
            return False, "Failed to apply mode protocol"
        except Exception as e:
            return False, str(e)

    def list_commands(self) -> typeList[typeDict[str, typeAny]]:
        """Returns a list of available subcommands, descriptions, and REST allowlist flags."""
        from main import COMMANDS_MAP
        from src.rest.rest_handler import SAFE_REST_COMMANDS
        descriptions = {
            "squad-agent": "Launches the persistent background agent daemon and WebSocket/REST API web services to orchestrate the AI squad.",
            "convert-agents": "Compiles raw markdown persona templates from the KMS/Nexus vaults into standardized Gemini skills definitions.",
            "ensure-frontmatter": "Enforces structure on vault notes by validating and injecting missing metadata and YAML frontmatter.",
            "fleet-commander": "Audits compliance across the fleet microservices, auto-formats BDD notes, and runs standardized Git branch pushes.",
            "install-git-hooks": "Registers Git commit hooks to automatically validate file syntax, frontmatter alignment, and verify code coherence.",
            "preflight-check": "Executes pre-session verification checks (submodules, mode alignment, inventory, specs) and runs auto-repairs.",
            "check-coherence": "Performs syntactic audits of codebase configurations, workspace files, and JSON/YAML files to verify consistency.",
            "switch-mode": "Toggles the global active squad orchestration mode and updates session states across all manuals.",
            "persona-extractor": "Parses codebase repositories to extract structural AST elements and generate telemetry context cards.",
            "joint-audit-purger": "Conducts garbage collection, purging stale Nexus plans, invalid draft cards, and out-of-date strategic files.",
            "agent-dispatcher": "Triggers individual agent executions and routes targeted communication events across NATS queues.",
            "brain-health-audit": "Runs a comprehensive health check on vault notes to detect metadata drift, dangling links, or structure violations.",
            "fleet-init-update": "Generates and propagates standard AI-Init.md instructions across all registered repositories in the fleet.",
            "hardening-yaml": "Crawls the entire Obsidian vault and enforces zone-specific YAML tags based on folder taxonomy rules.",
            "init-new-brain": "Initializes a pristine Obsidian workspace vault containing standard structural folders and governance templates.",
            "maintenance-skill": "Triggers routine squad index checks, compacts local databases, and audits system metadata files.",
            "close-mission": "Performs the final end-of-session sign-off audits and synchronizes changed notes across fleet repositories.",
            "knowledge-compressor": "Processes telemetry files and compiles dense codebase summaries to hydrate the AI RAG context window.",
            "mission-help": "Displays detailed usage help, subcommand documentation, and structural layout requirements.",
            "scaffold-new-brain": "Scaffolds empty template notes, system manuals, and mode manuals for new orchestration nodes.",
            "audit-ports": "Audits 4 architectural layers (native.yaml, docker-compose, service-registry, docs) to guarantee zero port drift.",
            "validate-compliance": "Mechanically verifies source code invariants including shebangs, Triple-Block headers, dividers, ports, and mock pollution.",
            "format-compliance": "AST-based code refactorer and compliance auto-repair tool for Python source files.",
            "build-inventory": "Recursively scans the workspace to build and update the fleet-wide inventory.json.",
            "scaffold-microservice": "Scaffolds standard-compliant Go, Rust, Python, or C++ microservices with complete mandatory layout.",
            "discord-client": "Connects Discord chat channels to the unified squad command controller.",
            "map-feats": "Crawls BDD specifications to map microservices to their behavioral feature files and displays the coverage map.",
            "fix-feats": "Standardizes BDD spec files by injecting missing domain tags, normalizing folder locations, and adding parent hub links.",
            "unlock-vault": "Removes KMS lock protections on sensitive vault files to permit maintenance and updates.",
            "fleet-version": "Audits and verifies dynamic semantic versioning across all fleet repositories against VERSION.txt.",
            "bump-version": "Increments semantic versioning (patch, minor, major) across fleet repositories and updates VERSION.txt.",
            "fleet-refresh": "Synchronizes local git branches, pulls updates across submodules, and refreshes the repository workspace state.",
            "controller": "Invokes command router execution, handling direct subprocess spawning and command outputs."
        }
        return [
            {
                "name": cmd,
                "description": descriptions.get(cmd, "Custom subcommand"),
                "allowed_over_rest": cmd in SAFE_REST_COMMANDS,
            }
            for cmd in sorted(COMMANDS_MAP.keys())
        ]

    # -----------------------------------------------------------------------------------------------

    def list_brains(self) -> typeList[typeDict[str, typeAny]]:
        """Lists the primary brain and all discovered domain brains or external repositories."""
        from src.agents.workspace_discovery import (
            discover_registered_domain_workspaces,
            is_bastien_compliant_workspace,
        )
        from src.lib.orchestration_lib import resolve_vault_and_workspace

        central_vault, central_ws = resolve_vault_and_workspace(__file__)
        central_ws_resolved = central_ws.resolve()
        primary_id = self.brain_id or "obsidian-brain"
        brains: typeList[typeDict[str, typeAny]] = [
            {
                "brain_id": primary_id,
                "workspace_path": str(central_ws_resolved),
                "vault_path": str(central_vault.resolve()),
                "workspace_kind": "primary_brain",
                "bastien_compliant": True,
                "is_primary": True,
                "domain_agents": [],
            }
        ]
        discovered = discover_registered_domain_workspaces(
            central_vault_root=central_vault.resolve(),
            central_workspace_root=central_ws_resolved,
            logger=self.logger,
        )
        for entry in discovered:
            bid = entry["brain_id"]
            ws_path = entry["workspace_path"]
            domain_roles = sorted({
                getattr(agent, "role_name", "")
                for agent in self.agents
                if getattr(agent, "target_brain_id", None) == bid and getattr(agent, "role_name", "")
            })
            brains.append({
                "brain_id": bid,
                "workspace_path": str(ws_path),
                "vault_path": str(entry["vault_path"]),
                "workspace_kind": entry.get("workspace_kind", "domain_brain"),
                "bastien_compliant": is_bastien_compliant_workspace(
                    workspace_path=ws_path,
                    central_workspace_root=central_ws_resolved,
                ),
                "is_primary": False,
                "domain_agents": domain_roles,
            })
        return brains

    # -----------------------------------------------------------------------------------------------

    async def reload_domain_brains(self) -> typeDict[str, typeAny]:
        """Dynamically discovers and starts any newly added domain agents without restarting the daemon."""
        from src.core.start_squad import discover_domain_agents
        from src.lib.orchestration_lib import resolve_vault_and_workspace

        central_vault, central_ws = resolve_vault_and_workspace(__file__)
        added_keys: typeList[str] = []
        bus = getattr(self, "event_bus", None)
        if bus is not None:
            existing_pairs = {
                (getattr(a, "target_brain_id", None), getattr(a, "role_name", None))
                for a in self.agents
            }
            discovered_agents = discover_domain_agents(
                bus=bus,
                logger=self.logger,
                central_vault_root=central_vault.resolve(),
                central_workspace_root=central_ws.resolve(),
                config=self.config,
                pg_pool=self.pool,
            )
            for agent in discovered_agents:
                pair = (getattr(agent, "target_brain_id", None), getattr(agent, "role_name", None))
                if pair in existing_pairs:
                    continue
                state_key = f"{pair[0]}:{pair[1]}"
                self.agent_states[state_key] = "starting"
                try:
                    await agent.start()
                    if getattr(agent, "running", False):
                        self.agent_states[state_key] = "ready"
                        self.agents.append(agent)
                        existing_pairs.add(pair)
                        added_keys.append(state_key)
                    else:
                        self.agent_states[state_key] = "failed"
                except Exception as exc:
                    self.agent_states[state_key] = "failed"
                    self.logger.error(f"{self.Name} : Failed starting reloaded domain agent '{state_key}': {exc}")

        result = {
            "brains": self.list_brains(),
            "added_agents": added_keys,
            "total_agents": len(self.agents),
        }
        await self.publish_fleet_state_mutation(
            mutation_type="domain_brains_reloaded",
            payload={"added_agents": list(added_keys), "total_agents": len(self.agents)},
        )
        return result

    async def run_subcommand_async(self, cmd_name: str, args: typeList[str]) -> tuple[bool, str]:
        """Triggers a subcommand in a non-blocking background task."""
        if cmd_name == "squad-agent":
            return False, "Cannot trigger squad-agent asynchronously (already running)."
        
        from main import COMMANDS_MAP
        if cmd_name not in COMMANDS_MAP:
            return False, f"Unknown command: {cmd_name}"

        async def _task():
            cmd = [sysExecutable, "main.py", cmd_name]
            if args:
                cmd.extend(args)
            try:
                proc = await asyncioCreateSubprocessExec(
                    *cmd,
                    stdout=asyncioSubprocess.PIPE,
                    stderr=asyncioSubprocess.STDOUT,
                    cwd=str(self.repo_root)
                )
                await proc.wait()
                if proc.returncode == 0:
                    self.logger.info(f"Subcommand {cmd_name} finished successfully.")
                else:
                    self.logger.error(f"Subcommand {cmd_name} failed with return code {proc.returncode}")
                    await self.dispatch_alert("ERROR", f"Subcommand '{cmd_name}' failed with return code {proc.returncode}", "squad", "cli")
            except Exception as e:
                self.logger.error(f"Failed to run subcommand {cmd_name}: {e}")
                await self.dispatch_alert("CRITICAL", f"Subcommand '{cmd_name}' execution exception: {e}", "squad", "cli")

        sub_task = asyncioCreateTask(_task())
        self.register_background_task(sub_task, name=f"subcommand:{cmd_name}")
        return True, f"Subcommand {cmd_name} triggered successfully in the background."

    # -----------------------------------------------------------------------------------------------

    def run_subcommand(self, *, cmd_name: str, args: typeList[str]) -> typeDict[str, typeAny]:
        """Runs a direct sub-command script dynamically routing via controller."""
        self.logger.info("{0} : Routing subcommand '{1}' with args {2}".format(self.Name, cmd_name, args))
        
        try:
            import importlib
            from main import COMMANDS_MAP
            module_path = COMMANDS_MAP.get(cmd_name)
            if not module_path:
                return {"status": "error", "message": "Unknown command: {0}".format(cmd_name)}

            old_argv = list(sysArgv)
            sysArgv[:] = [sysArgv[0]] + args
            try:
                module = importlib.import_module("src.{0}".format(module_path))
                if hasattr(module, "main"):
                    module.main()
                    result = {"status": "success", "message": "Subcommand completed successfully."}
                else:
                    result = {"status": "error", "message": "Subcommand has no main function."}
            finally:
                sysArgv[:] = old_argv
            return result
        except Exception as e:
            self.logger.error("{0} : Error running subcommand: {1}".format(self.Name, e))
            return {"status": "error", "message": str(e)}

    # -----------------------------------------------------------------------------------------------

    async def get_chat_history(self, session_id: str, brain_id: typeOptional[str] = None) -> typeList[typeDict[str, typeAny]]:
        """Retrieves squad chat logs from Postgres or in-memory memory store as fallback."""
        import json
        active_brain = brain_id or self.brain_id
        if self.pool:
            loop = asyncioGetRunningLoop()
            def db_query():
                conn = self.pool.getconn()
                try:
                    with conn.cursor() as cursor:
                        cursor.execute('SET search_path TO "08-Squad-Agent", public')
                        cursor.execute(
                            "SELECT sender, content, tool_calls, created_at FROM squad_chat_logs WHERE session_id = %s AND brain_id = %s ORDER BY created_at ASC",
                            (session_id, active_brain)
                        )
                        rows = cursor.fetchall()
                        return [
                            {
                                "sender": r[0],
                                "content": r[1],
                                "tool_calls": r[2] if isinstance(r[2], list) else (json.loads(r[2]) if r[2] else []),
                                "created_at": r[3].isoformat() if r[3] else ""
                            }
                            for r in rows
                        ]
                except Exception as e:
                    self.logger.error(f"Failed to query squad_chat_logs: {e}")
                    return []
                finally:
                    self.pool.putconn(conn)
            db_results = await loop.run_in_executor(None, db_query)
            if db_results:
                return db_results

        # In-memory fallback from self.memory
        try:
            turns = self.memory.retrieve("", session_id=session_id, limit=50)
            history = []
            for t in turns:
                if t.get("role") in ("system", "context"):
                    continue
                history.append({
                    "sender": t.get("sender", t.get("role", "user")),
                    "content": t.get("content", ""),
                    "tool_calls": t.get("tool_calls", []),
                    "created_at": ""
                })
            return history
        except Exception as e:
            self.logger.warning(f"Failed to retrieve memory fallback: {e}")
            return []

    async def publish_user_message(
        self,
        session_id: str,
        message: str,
        brain_id: typeOptional[str] = None,
        task_context: typeOptional[typeDict[str, typeAny]] = None,
    ) -> None:
        """Saves a user message and publishes it to EventBus to trigger agents."""
        # 1. Save to in-memory memory store
        try:
            self.memory.add({"role": "user", "sender": "user", "content": message}, session_id=session_id)
        except Exception as e:
            self.logger.warning(f"Failed to add message to memory store: {e}")

        # 2. Save user turn to PostgreSQL if pool exists
        if self.pool:
            loop = asyncioGetRunningLoop()
            def db_insert():
                conn = self.pool.getconn()
                try:
                    with conn.cursor() as cursor:
                        cursor.execute('SET search_path TO "08-Squad-Agent", public')
                        cursor.execute(
                            "INSERT INTO squad_chat_logs (session_id, sender, content, tool_calls, brain_id) VALUES (%s, %s, %s, %s, %s)",
                            (session_id, "user", message, "[]", brain_id or "obsidian-brain")
                        )
                    conn.commit()
                except Exception as e:
                    self.logger.error(f"Failed to insert user squad_chat_log: {e}")
                finally:
                    self.pool.putconn(conn)
            await loop.run_in_executor(None, db_insert)

        # 3. Publish to SquadEventBus or LocalEventBus
        try:
            target_topic = f"bastien-antigravity.{brain_id}.squad.chat" if brain_id and brain_id not in ("obsidian-brain", "root", "main") else "bastien-antigravity.squad.chat"
            payload_data: typeDict[str, typeAny] = {
                "sender": "user",
                "session_id": session_id,
                "content": message,
                "source_brain_id": brain_id or "obsidian-brain",
                "reply_topic": target_topic
            }
            if task_context is not None:
                payload_data["task_context"] = dict(task_context)
            if hasattr(self, "event_bus") and self.event_bus:
                await self.event_bus.publish(target_topic, payload_data)
            else:
                from src.messaging import LocalEventBus
                LocalEventBus.publish(target_topic, payload_data)
        except Exception as e:
            self.logger.error(f"Failed to publish user message: {e}")

    # -----------------------------------------------------------------------------------------------

    def attach_telegram_menu(self, menu: typeAny) -> None:
        """Registers the active Telegram MenuManager for reactive incident menu rebuilds."""
        self._telegram_menu = menu

    def refresh_telegram_menu(self) -> None:
        """Triggers a live Telegram inline menu rebuild when fleet incidents change."""
        if self._telegram_menu:
            try:
                self._telegram_menu.rebuild_menu()
            except Exception as e:
                self.logger.warning(f"{self.Name} : Could not refresh Telegram menu ({e}).")

    def list_incidents(self, limit: int = 50) -> typeList[typeDict[str, typeAny]]:
        """Lists recent fleet incidents tracked by AutoRepairCoordinator or TimescaleDB."""
        if self.incident_healer:
            return self.incident_healer.list_incidents(limit=limit)
        if self.pool:
            return list_fleet_incidents(self.pool, self.logger, brain_id=self.brain_id, limit=limit)
        return []

    def get_incident(self, incident_id: str) -> typeOptional[typeDict[str, typeAny]]:
        """Retrieves a single fleet incident record by ID."""
        if self.incident_healer:
            return self.incident_healer.get_incident(incident_id)
        if self.pool:
            for item in list_fleet_incidents(self.pool, self.logger, limit=200):
                if item.get("incident_id") == incident_id:
                    return item
        return None

    async def approve_incident(self, incident_id: str) -> tuple[bool, typeDict[str, typeAny]]:
        """Applies an approved AutoRepair proposal and triggers Watchdog service restart."""
        if not self.incident_healer:
            return False, {"error": "AutoRepair coordinator is not initialized."}
        ok, result = await self.incident_healer.approve_incident(incident_id)
        if ok:
            await self.publish_fleet_state_mutation(
                mutation_type="incident_mutated",
                payload={"action": "approved", "incident_id": incident_id, "status": result.get("status", "")},
                brain_id=result.get("brain_id"),
            )
        return ok, result

    async def reject_incident(self, incident_id: str, reason: str = "") -> tuple[bool, typeDict[str, typeAny]]:
        """Marks an AutoRepair incident proposal as rejected."""
        if not self.incident_healer:
            return False, {"error": "AutoRepair coordinator is not initialized."}
        ok, result = await self.incident_healer.reject_incident(incident_id, reason=reason)
        if ok:
            await self.publish_fleet_state_mutation(
                mutation_type="incident_mutated",
                payload={
                    "action": "rejected",
                    "incident_id": incident_id,
                    "reason": reason,
                    "status": result.get("status", ""),
                },
                brain_id=result.get("brain_id"),
            )
        return ok, result

    async def resolve_incident(self, incident_id: str, note: str = "") -> tuple[bool, typeDict[str, typeAny]]:
        """Marks an AutoRepair incident manually resolved without restarting services."""
        if not self.incident_healer:
            return False, {"error": "AutoRepair coordinator is not initialized."}
        ok, result = await self.incident_healer.resolve_incident(incident_id, note=note)
        if ok:
            await self.publish_fleet_state_mutation(
                mutation_type="incident_mutated",
                payload={
                    "action": "resolved",
                    "incident_id": incident_id,
                    "note": note,
                    "status": result.get("status", ""),
                },
                brain_id=result.get("brain_id"),
            )
        return ok, result

    def get_autorepair_status(self) -> typeDict[str, typeAny]:
        """Returns runtime AutoRepair enable/disable status, capabilities, and metrics."""
        if not self.incident_healer:
            return {"enabled": False, "initialized": False, "paused_reason": "AutoRepair coordinator is not initialized."}
        status = self.incident_healer.get_autorepair_status()
        status["initialized"] = True
        return status

    def set_autorepair_enabled(self, enabled: bool, reason: str = "", auto_apply: typeOptional[bool] = None) -> typeDict[str, typeAny]:
        """Enables or disables AutoRepair real-time triage dynamically on the fly."""
        if not self.incident_healer:
            return {"enabled": False, "initialized": False, "error": "AutoRepair coordinator is not initialized."}
        status = self.incident_healer.set_enabled(enabled, reason=reason, auto_apply=auto_apply)
        status["initialized"] = True
        self._emit_state_mutation_bg(
            mutation_type="autorepair_toggled",
            payload={
                "enabled": bool(status.get("enabled", enabled)),
                "reason": reason,
                "auto_apply": status.get("auto_apply"),
            },
        )
        return status

    def unfreeze_autorepair_service(self, service_name: str, brain_id: typeOptional[str] = None) -> typeDict[str, typeAny]:
        """Resets 3-strike circuit breaker freeze for a service."""
        if not self.incident_healer:
            return {"error": "AutoRepair coordinator is not initialized."}
        res = self.incident_healer.unfreeze_service(service_name, brain_id=brain_id)
        if "error" not in res:
            self._emit_state_mutation_bg(
                mutation_type="autorepair_service_unfrozen",
                payload={"service_name": service_name, "was_frozen": bool(res.get("was_frozen", False))},
                brain_id=brain_id,
            )
        return res

    # -----------------------------------------------------------------------------------------------

    def execute(self, *args, **kwargs) -> None:
        """Implements Command interface to run a quick mock verification check."""
        mock_msg = "test message"
        if len(sysArgv) > 1:
            mock_msg = " ".join(sysArgv[1:])

        res = self.process_message(channel="CLI_MOCK", session_id="test_session", user_msg=mock_msg)
        self.logger.info(jsonDumps(res, indent=2))

# -----------------------------------------------------------------------------------------------

def main() -> None:
    """Entry point for mock verification command run."""
    import src.bootstrap as bootstrap
    controller = CommandController(config=bootstrap.config, logger=bootstrap.logger)
    controller.execute()
