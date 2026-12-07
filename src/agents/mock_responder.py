#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Deterministic offline/mock agent responder used by BaseAgent when running without a live
Gemini API key during unit tests or offline evaluation.

DATA FLOW:
1. Fetches recent chat history from BaseAgent and inspects role_name and task_context.
2. Produces deterministic role-specific responses and simulated tool call telemetry.
3. Saves logs and publishes the mock response back onto the SquadEventBus.

KEY PARAMETERS:
- agent: Active BaseAgent instance invoking mock execution.
- session_id: Conversation session identifier.
- task_context: Optional cross-brain handoff metadata dictionary.
"""

from asyncio import sleep as asyncioSleep
from typing import Any as typeAny, Dict as typeDict, List as typeList, Optional as typeOptional

# -----------------------------------------------------------------------------------------------


async def run_mock_think_and_respond(
    *,
    agent: typeAny,
    session_id: str,
    reply_topic: typeOptional[str] = None,
    source_brain: typeOptional[str] = None,
    task_context: typeOptional[typeDict[str, typeAny]] = None,
    fallback_message: typeOptional[str] = None,
) -> None:
    """Generates a simulated role-specific mock response for testing offline."""
    agent.current_source_brain = source_brain
    if task_context is not None:
        agent.current_task_context = dict(task_context)

    history = await agent._fetch_history(session_id)
    last_msg = history[-1]["content"] if history else (fallback_message or "")

    answer_text = ""
    tool_calls_data: typeList[typeDict[str, typeAny]] = []
    ctx = agent.current_task_context or {}

    if agent.role_name == "orchestrator":
        if ctx:
            target_brain = ctx.get("target_brain_id", "obsidian-brain")
            target_ws = ctx.get("target_workspace_path", "")
            bdd_spec = ctx.get("bdd_spec_path", "")
            fleet_mode = ctx.get("fleet_mode", "local")
            answer_text = (
                f"🤖 **[Orchestrator]** Coordinating cross-brain handoff for brain '{target_brain}' "
                f"(workspace: '{target_ws}', spec: '{bdd_spec}', fleet_mode: '{fleet_mode}'). "
                f"@developer Please implement/scaffold and audit compliance. @qa Please verify tests and health endpoints."
            )
        elif "status" in last_msg.lower() or "check" in last_msg.lower():
            answer_text = (
                "🤖 **[Orchestrator]** Hello! I have initiated a status check across all squad agent services. "
                "The system is healthy and responsive. Let me loop in the developer and QA agents to verify details. @developer @qa"
            )
        else:
            answer_text = (
                f"🤖 **[Orchestrator]** Understood. I am coordinating the squad to address your request: '{last_msg}'. "
                "@developer, please review the workspace files. @qa, prepare the verification tests."
            )
    elif agent.role_name == "developer":
        answer_text = (
            "🛠️ **[Developer]** Developer here. I have scanned the repository workspace. "
            "All python and Go codebase files conform to standard architecture layout guidelines. "
            "I stand ready to apply edits as requested."
        )
        tool_calls_data.append({
            "name": "read_workspace_file",
            "args": {"path": "src/agents/developer.py"},
            "result": "Success: Read 107 lines of code.",
        })
    elif agent.role_name == "qa":
        answer_text = (
            "🧪 **[QA]** Greetings, this is QA. I have executed the syntax verification suite. "
            "Codebase integrity is verified: all tests pass successfully, and no config drift was detected."
        )
    elif agent.role_name == "architect":
        answer_text = (
            "📐 **[Architect]** Hello! Architect here. The current system architecture conforms to our standard "
            "multi-agent decoupled layout. The dual-layer memory persistence and event routing schemes are fully aligned."
        )
    elif agent.domain_vault_root is not None:
        answer_text = (
            f"🧠 **[{agent.role_name}]** Domain specialist for '{agent.target_brain_id}' ready. "
            "Preparing BDD specification handoff for @obsidian-brain:orchestrator."
        )
    else:
        answer_text = (
            f"[SCAN] Role: {agent.role_name} | Source: offline-mock | State: Ready\n"
            f"🔍 **[{agent.role_name}]** Offline read-only mock response (set GEMINI_API_KEY for live LLM evaluation)."
        )

    if answer_text:
        await asyncioSleep(0.05)
        await agent._save_log(session_id, answer_text, tool_calls_data)
        publish_topic = reply_topic or agent.squad_chat_topic
        await agent._publish_agent_response(
            session_id=session_id,
            answer_text=answer_text,
            tool_calls_data=tool_calls_data,
            publish_topic=publish_topic,
            source_brain=source_brain or agent.target_brain_id,
        )
