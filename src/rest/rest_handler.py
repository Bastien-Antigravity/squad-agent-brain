#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides the REST API endpoints wrapping the Squad Command Controller.
Allows external clients (like web-interface) to query status, switch modes, list commands, and run commands via SSE stream.

DATA FLOW:
1. Client sends HTTP GET/POST or SSE request to /api/v1/ routes.
2. Route handler validates query parameters and payload schema.
3. Controller evaluates command or publishes message onto event bus.
4. Handler returns JSON response or streams Server-Sent Events (SSE).

KEY PARAMETERS:
- controller: CommandController singleton instance.
- logger: UniLog or compatible logging handle.
"""

from asyncio import (
    CancelledError as asyncioCancelledError,
    Queue as asyncioQueue,
    TimeoutError as asyncioTimeoutError,
    create_subprocess_exec as asyncioCreateSubprocessExec,
    subprocess as asyncioSubprocess,
    wait_for as asyncioWaitFor,
)
from inspect import isawaitable as inspectIsawaitable
from json import dumps as jsonDumps
from os import environ as osEnviron
from shlex import split as shlexSplit
from sys import executable as sysExecutable
from time import time as timeTime
from fastapi import (
    APIRouter as fastapiAPIRouter,
    FastAPI as fastapiFastAPI,
    HTTPException as fastapiHTTPException,
    Query as fastapiQuery,
    Request as fastapiRequest,
)
from fastapi.responses import StreamingResponse as fastapiStreamingResponse

# -----------------------------------------------------------------------------------------------

SAFE_REST_COMMANDS = frozenset({
    "audit-architecture",
    "audit-dead-code",
    "audit-ports",
    "audit-secret-leakage",
    "audit-toolbox",
    "brain-health-audit",
    "check-coherence",
    "debloat-audit",
    "ensure-frontmatter",
    "eval-agent",
    "fleet-audit",
    "fleet-version",
    "map-feats",
    "mission-help",
    "preflight-check",
    "validate-compliance",
})

# -----------------------------------------------------------------------------------------------

class SquadRESTHandler:
    """REST API Handler exposing squad controller capabilities."""

    # -----------------------------------------------------------------------------------------------

    def __init__(self, controller, logger):
        self.controller = controller
        self.logger = logger

    # -----------------------------------------------------------------------------------------------

    def _decrypt_config_value(self, raw_val: str) -> str:
        """Decrypts ENC(...) secrets in memory via AppConfig.decrypt_secret() without manual prefix checks."""
        val = (raw_val or "").strip()
        if not val or val.startswith("${"):
            return ""
        cfg = getattr(self.controller, "config", None)
        decrypt_fn = getattr(cfg, "decrypt_secret", None) if cfg else None
        if callable(decrypt_fn):
            try:
                return str(decrypt_fn(val)).strip()
            except Exception as err:
                if self.logger:
                    self.logger.error(f"SquadRESTHandler : Failed to decrypt GitHub credential: {err}")
                return ""
        return val

    # -----------------------------------------------------------------------------------------------

    def is_github_configured(self) -> bool:
        """Verifies if a valid GitHub personal access token is configured and decryptable in memory."""
        raw_token = ""
        cfg_obj = getattr(self.controller, "config", None)
        cfg_data = getattr(cfg_obj, "data", None)
        if isinstance(cfg_data, dict):
            caps = cfg_data.get("capabilities")
            squad_cap = caps.get("squad_agent") if isinstance(caps, dict) else None
            gh_cfg = squad_cap.get("github") if isinstance(squad_cap, dict) else None
            cap_token = gh_cfg.get("token", "") if isinstance(gh_cfg, dict) else ""
            if isinstance(cap_token, str) and cap_token.strip() and not cap_token.strip().startswith("${"):
                raw_token = cap_token.strip()
        if not raw_token:
            raw_token = osEnviron.get("GITHUB_TOKEN", "").strip()
        token = self._decrypt_config_value(raw_token)
        return bool(token and not token.startswith("${"))

    # -----------------------------------------------------------------------------------------------

    def get_github_user(self) -> str:
        """Returns the decrypted configured GitHub user handle or default organization."""
        raw_user = ""
        cfg_obj = getattr(self.controller, "config", None)
        cfg_data = getattr(cfg_obj, "data", None)
        if isinstance(cfg_data, dict):
            caps = cfg_data.get("capabilities")
            squad_cap = caps.get("squad_agent") if isinstance(caps, dict) else None
            gh_cfg = squad_cap.get("github") if isinstance(squad_cap, dict) else None
            cap_user = gh_cfg.get("user", "") if isinstance(gh_cfg, dict) else ""
            if isinstance(cap_user, str) and cap_user.strip() and not cap_user.strip().startswith("${"):
                raw_user = cap_user.strip()
        if not raw_user:
            raw_user = osEnviron.get("GITHUB_USER", "").strip()
        user = self._decrypt_config_value(raw_user)
        return user or "Bastien-Antigravity"

    # -----------------------------------------------------------------------------------------------

    def register_routes(self, app: fastapiFastAPI):
        """Registers the REST routes to the FastAPI application."""
        router = fastapiAPIRouter()

        @router.get("/api/v1/status")
        async def get_status():
            status_info = await self.controller.get_status()
            gh_configured = self.is_github_configured()
            return {
                "healthy": status_info.get("healthy", True) and gh_configured,
                "status": status_info.get("status", "running") if gh_configured else "disabled",
                "version": status_info["version"],
                "timestamp": status_info.get("timestamp", int(timeTime())),
                "github_configured": gh_configured,
                "github_user": self.get_github_user(),
                "brain_id": status_info.get("brain_id", "obsidian-brain")
            }

        @router.get("/api/v1/contracts")
        async def get_contracts(request: fastapiRequest):
            from src.rest.contracts import build_squad_agent_contracts
            return build_squad_agent_contracts(app=request.app, config=getattr(self.controller, "config", None))

        @router.get("/api/v1/squad/commands")
        async def get_commands():
            return {
                "success": True,
                "commands": self.controller.list_commands(),
                "timestamp": int(timeTime())
            }

        @router.get("/api/v1/squad/brains")
        async def list_brains():
            return {
                "success": True,
                "brains": self.controller.list_brains(),
                "active_brain_id": getattr(self.controller, "brain_id", "obsidian-brain"),
                "timestamp": int(timeTime()),
            }

        @router.post("/api/v1/squad/brains/reload")
        async def reload_brains():
            if not self.is_github_configured():
                raise fastapiHTTPException(
                    status_code=403,
                    detail="Squad Agent is disabled: GITHUB_TOKEN environment variable is not configured.",
                )
            result = await self.controller.reload_domain_brains()
            return {
                "success": True,
                **result,
                "timestamp": int(timeTime()),
            }

        @router.get("/api/v1/squad/active-mode")
        async def get_active_mode():
            mode = await self.controller.get_active_mode()
            mode_details = self.controller.get_mode_details(mode)
            return {
                "success": True,
                "mode": mode,
                "name": mode_details[0],
                "description": mode_details[1],
                "timestamp": int(timeTime())
            }

        @router.post("/api/v1/squad/active-mode")
        async def switch_mode(request: fastapiRequest):
            if not self.is_github_configured():
                raise fastapiHTTPException(
                    status_code=403, 
                    detail="Squad Agent is disabled: GITHUB_TOKEN environment variable is not configured."
                )
            try:
                body = await request.json()
            except Exception:
                raise fastapiHTTPException(status_code=400, detail="Invalid JSON body")
            
            mode = body.get("mode")
            if not mode:
                raise fastapiHTTPException(status_code=400, detail="Missing 'mode' parameter")

            success, msg = await self.controller.switch_mode(str(mode))
            return {
                "success": success,
                "message": msg,
                "timestamp": int(timeTime())
            }

        @router.get("/api/v1/squad/run/{cmd_name}")
        async def run_command_stream(cmd_name: str, args: str = ""):
            if not self.is_github_configured():
                raise fastapiHTTPException(
                    status_code=403, 
                    detail="Squad Agent is disabled: GITHUB_TOKEN environment variable is not configured."
                )
            normalized_cmd = cmd_name.strip().lower()
            if normalized_cmd == "squad-agent":
                raise fastapiHTTPException(status_code=400, detail="Cannot recursively invoke squad-agent daemon.")
            if normalized_cmd not in SAFE_REST_COMMANDS:
                raise fastapiHTTPException(
                    status_code=403,
                    detail=f"Command '{cmd_name}' is not permitted over the REST runner allowlist.",
                )

            try:
                parsed_args = shlexSplit(args) if args else []
            except ValueError as parse_err:
                raise fastapiHTTPException(status_code=400, detail=f"Invalid command arguments: {parse_err}")

            async def event_generator():
                yield f"data: [START] Initiating execution of command: {normalized_cmd} {args}\n\n"
                
                cmd = [sysExecutable, "main.py", normalized_cmd] + parsed_args
                deadline = timeTime() + 120.0

                try:
                    proc = await asyncioCreateSubprocessExec(
                        *cmd,
                        stdout=asyncioSubprocess.PIPE,
                        stderr=asyncioSubprocess.STDOUT,
                        cwd=str(self.controller.repo_root)
                    )
                    
                    while True:
                        remaining = deadline - timeTime()
                        if remaining <= 0:
                            proc.kill()
                            await proc.wait()
                            yield "data: [TIMEOUT] Command exceeded 120s execution limit and was terminated.\n\n"
                            return
                        try:
                            line = await asyncioWaitFor(proc.stdout.readline(), timeout=remaining)
                        except asyncioTimeoutError:
                            proc.kill()
                            await proc.wait()
                            yield "data: [TIMEOUT] Command exceeded 120s execution limit and was terminated.\n\n"
                            return
                        if not line:
                            break
                        decoded_line = line.decode("utf-8", errors="replace").strip()
                        yield f"data: {decoded_line}\n\n"
                        
                    await proc.wait()
                    if proc.returncode == 0:
                        yield "data: [COMPLETE] Command executed successfully.\n\n"
                    else:
                        yield f"data: [FAILED] Command completed with exit code: {proc.returncode}\n\n"
                except Exception as e:
                    yield f"data: [ERROR] Failed to run command: {e}\n\n"

            return fastapiStreamingResponse(event_generator(), media_type="text/event-stream")

        @router.get("/api/v1/squad/chat/stream/{session_id}")
        async def stream_chat_messages(session_id: str, request: fastapiRequest, once: bool = False, brain_id: str = ""):
            async def event_generator():
                queue = asyncioQueue()
                
                async def msg_cb(payload):
                    if payload.get("session_id") == session_id:
                        await queue.put(payload)
                
                target_topic = f"bastien-antigravity.{brain_id}.squad.chat" if brain_id and brain_id not in ("obsidian-brain", "root", "main") else "bastien-antigravity.squad.chat"
                event_bus = getattr(self.controller, "event_bus", None)
                nats_subs = []
                if event_bus:
                    res = event_bus.subscribe(target_topic, callback=msg_cb)
                    if inspectIsawaitable(res):
                        nats_subs = await res
                    else:
                        nats_subs = res
                else:
                    from src.messaging import LocalEventBus
                    LocalEventBus.subscribe(target_topic, msg_cb)
                
                try:
                    yield f"data: {jsonDumps({'event': 'connected', 'session_id': session_id, 'brain_id': brain_id or 'obsidian-brain'})}\n\n"
                    if once:
                        return
                    while True:
                        if await request.is_disconnected():
                            break
                        try:
                            msg_payload = await asyncioWaitFor(queue.get(), timeout=0.1)
                            yield f"data: {jsonDumps(msg_payload)}\n\n"
                        except asyncioTimeoutError:
                            if await request.is_disconnected():
                                break
                            yield ": keep-alive\n\n"
                except asyncioCancelledError:
                    return
                except Exception as e:
                    yield f"data: {jsonDumps({'error': str(e)})}\n\n"
                finally:
                    if event_bus and hasattr(event_bus, "unsubscribe"):
                        unsub_res = event_bus.unsubscribe(target_topic, msg_cb, nats_subs)
                        if inspectIsawaitable(unsub_res):
                            await unsub_res
                    else:
                        from src.messaging import LocalEventBus
                        LocalEventBus.unsubscribe(target_topic, msg_cb)
                        
            return fastapiStreamingResponse(event_generator(), media_type="text/event-stream")

        @router.get("/api/v1/squad/chat/{session_id}")
        async def get_chat_history(session_id: str, brain_id: str = ""):
            if brain_id:
                history = await self.controller.get_chat_history(session_id, brain_id=brain_id)
            else:
                history = await self.controller.get_chat_history(session_id)
            return {"success": True, "history": history}

        @router.post("/api/v1/squad/chat/{session_id}")
        async def post_chat_message(session_id: str, request: fastapiRequest):
            if not self.is_github_configured():
                raise fastapiHTTPException(
                    status_code=403, 
                    detail="Squad Agent is disabled: GITHUB_TOKEN environment variable is not configured."
                )
            try:
                body = await request.json()
            except Exception:
                raise fastapiHTTPException(status_code=400, detail="Invalid JSON body")
            
            message = body.get("message")
            if not message:
                raise fastapiHTTPException(status_code=400, detail="Missing 'message' parameter")
            
            brain_id = body.get("brain_id") or request.query_params.get("brain_id")
            task_context = body.get("task_context") if isinstance(body.get("task_context"), dict) else None
            pub_kwargs = {}
            if brain_id:
                pub_kwargs["brain_id"] = brain_id
            if task_context is not None:
                pub_kwargs["task_context"] = task_context
            await self.controller.publish_user_message(session_id, message, **pub_kwargs)
            return {"success": True, "message": "Message published successfully"}

        @router.get("/api/v1/squad/incidents")
        async def list_incidents(limit: int = fastapiQuery(50, ge=1, le=200)):
            incidents = self.controller.list_incidents(limit=limit)
            return {"success": True, "incidents": incidents, "count": len(incidents)}

        @router.get("/api/v1/squad/incidents/{incident_id}")
        async def get_incident(incident_id: str):
            incident = self.controller.get_incident(incident_id)
            if not incident:
                raise fastapiHTTPException(status_code=404, detail=f"Incident '{incident_id}' not found")
            return {"success": True, "incident": incident}

        def require_github() -> None:
            if not self.is_github_configured():
                raise fastapiHTTPException(
                    status_code=403,
                    detail="Squad Agent is disabled: GITHUB_TOKEN environment variable is not configured.",
                )

        async def read_json_dict(request: fastapiRequest, *, required: bool = False) -> dict:
            raw = await request.body()
            if not raw or not raw.strip():
                if required:
                    raise fastapiHTTPException(status_code=400, detail="Invalid JSON body")
                return {}
            try:
                body = await request.json()
            except ValueError as exc:
                if required:
                    raise fastapiHTTPException(status_code=400, detail="Invalid JSON body") from exc
                return {}
            if not isinstance(body, dict):
                if required:
                    raise fastapiHTTPException(status_code=400, detail="Invalid JSON body")
                return {}
            return body

        @router.post("/api/v1/squad/incidents/{incident_id}/approve")
        async def approve_incident(incident_id: str):
            require_github()
            ok, result = await self.controller.approve_incident(incident_id)
            if not ok and "not found" in str(result.get("error", "")).lower():
                raise fastapiHTTPException(status_code=404, detail=result["error"])
            return {"success": ok, "incident": result}

        @router.post("/api/v1/squad/incidents/{incident_id}/reject")
        async def reject_incident(incident_id: str, request: fastapiRequest):
            require_github()
            body = await read_json_dict(request)
            reason = str(body.get("reason") or "")
            ok, result = await self.controller.reject_incident(incident_id, reason=reason)
            if not ok and "not found" in str(result.get("error", "")).lower():
                raise fastapiHTTPException(status_code=404, detail=result["error"])
            return {"success": ok, "incident": result}

        @router.post("/api/v1/squad/incidents/{incident_id}/resolve")
        async def resolve_incident(incident_id: str, request: fastapiRequest):
            require_github()
            body = await read_json_dict(request)
            note = str(body.get("note") or "")
            ok, result = await self.controller.resolve_incident(incident_id, note=note)
            if not ok and "not found" in str(result.get("error", "")).lower():
                raise fastapiHTTPException(status_code=404, detail=result["error"])
            return {"success": ok, "incident": result}

        @router.get("/api/v1/squad/autorepair/status")
        async def get_autorepair_status():
            status = self.controller.get_autorepair_status()
            return {"success": True, **status}

        @router.post("/api/v1/squad/autorepair/toggle")
        async def toggle_autorepair(request: fastapiRequest):
            require_github()
            body = await read_json_dict(request, required=True)
            if not isinstance(body.get("enabled"), bool):
                raise fastapiHTTPException(status_code=400, detail="Missing boolean 'enabled' parameter")
            reason = str(body.get("reason") or "")
            auto_apply = body.get("auto_apply")
            if auto_apply is not None and not isinstance(auto_apply, bool):
                raise fastapiHTTPException(status_code=400, detail="Optional 'auto_apply' must be boolean")
            status = self.controller.set_autorepair_enabled(body["enabled"], reason=reason, auto_apply=auto_apply)
            if "error" in status:
                raise fastapiHTTPException(status_code=503, detail=status["error"])
            return {"success": True, **status}

        @router.post("/api/v1/squad/autorepair/unfreeze")
        async def unfreeze_autorepair_service(request: fastapiRequest):
            require_github()
            body = await read_json_dict(request, required=True)
            svc = str(body.get("service_name") or "").strip()
            if not svc:
                raise fastapiHTTPException(status_code=400, detail="Missing 'service_name' parameter")
            brain_id = body.get("brain_id")
            res = self.controller.unfreeze_autorepair_service(svc, brain_id=brain_id)
            if "error" in res:
                raise fastapiHTTPException(status_code=503, detail=res["error"])
            return {"success": True, **res}

        app.include_router(router)
