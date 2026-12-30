#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS:
Provides the dynamic Telegram TeleClient controller for Squad Control.
Exposes submenus to switch active modes, execute subcommands, and manage AutoRepair incidents.

DATA FLOW:
1. Instantiates TeleClient with configuration, TLS/auth policy, and logger.
2. Rebuilds dynamic interactive Telegram menu tree (Status, Mode Switch, Subcommands, AutoRepair).
3. Receives interactive button clicks and commands from authorized Telegram users.
4. Executes controller actions and reports telemetry back to Telegram.

KEY PARAMETERS:
- tc: TeleClient instance connected to tele-remote.
- controller: CommandController singleton instance.
- logger: UniLog or compatible logging handle.
- config: Distributed AppConfig handle.
"""

from asyncio import (
    get_event_loop as asyncioGetEventLoop,
    get_running_loop as asyncioGetRunningLoop,
)
from atexit import register as atexitRegister
from typing import Any as typeAny, Optional as typeOptional

from microservice_toolbox.teleremote import Action as toolboxAction, TeleClient as toolboxTeleClient
from src.core.switch_mode import MODES

# -----------------------------------------------------------------------------------------------


class MenuManager:
    """Orchestrates dynamic rebuild operations for the Squad Control Telegram menu."""

    Name = "SquadTelegramMenu"

    # -------------------------------------------------------------------------------------------

    def __init__(self, tc: toolboxTeleClient, controller: typeAny, logger: typeAny, config: typeAny = None):
        self.tc = tc
        self.controller = controller
        self.logger = logger
        self.config = config
        if controller is not None and callable(getattr(controller, "attach_telegram_menu", None)):
            controller.attach_telegram_menu(self)

    # -------------------------------------------------------------------------------------------

    def rebuild_menu(self) -> None:
        """Pulls status, modes, and commands to rebuild the Telegram menu."""
        self.logger.info(f"{self.Name} : Rebuilding dynamic action tree...")

        actions = []

        # 1. Status Check Action
        async def handle_status(_user_input: str) -> None:
            try:
                status = await self.controller.get_status()
                mode = await self.controller.get_active_mode()
                mode_name, _ = self.controller.get_mode_details(mode)
                msg = f"🚀 Squad Status: {status.get('status', 'running')}\n"
                msg += f"- Healthy: {status.get('healthy', True)}\n"
                msg += f"- Active Mode: {mode_name} (Mode {mode})\n"
                msg += f"- Version: {status['version']}"
                await self.tc.send_telemetry(msg)
            except Exception as err:
                await self.tc.send_telemetry(f"❌ Error fetching status: {err}")

        actions.append(toolboxAction(label="ℹ️ Status / Mode", callback=handle_status))

        # 2. Mode Switch Submenu
        mode_submenu = []
        for mode_key, (mode_name, _mode_desc) in MODES.items():
            def make_mode_callback(m_key: str, m_name: str):
                async def mode_cb(_user_input: str) -> None:
                    await self.tc.send_telemetry(f"⚡ Switching active mode to {m_name}...")
                    success, msg = await self.controller.switch_mode(m_key)
                    if success:
                        await self.tc.send_telemetry(f"✅ {msg}")
                        self.rebuild_menu()
                    else:
                        await self.tc.send_telemetry(f"❌ Failed: {msg}")
                return mode_cb
            mode_submenu.append(toolboxAction(label=mode_name, callback=make_mode_callback(mode_key, mode_name)))

        actions.append(toolboxAction(label="🕹️ Switch Mode", sub_menu=mode_submenu))

        # 3. Command Execution Submenu
        command_submenu = []
        commands = self.controller.list_commands()
        for cmd in commands:
            cmd_name = cmd["name"]
            if cmd_name == "squad-agent":
                continue

            def make_cmd_callback(c_name: str):
                async def cmd_cb(_user_input: str) -> None:
                    await self.tc.send_telemetry(f"🚀 Launching command {c_name} in the background...")
                    success, msg = await self.controller.run_subcommand_async(c_name, [])
                    if success:
                        await self.tc.send_telemetry(f"✅ {msg}")
                    else:
                        await self.tc.send_telemetry(f"❌ Failed: {msg}")
                return cmd_cb

            command_submenu.append(toolboxAction(label=f"Run {cmd_name}", callback=make_cmd_callback(cmd_name)))

        actions.append(toolboxAction(label="🚀 Execute Command", sub_menu=command_submenu))

        # 4. AutoRepair Incidents Submenu
        incident_submenu = []
        ar_status = self.controller.get_autorepair_status()
        ar_enabled = bool(ar_status.get("enabled", False))

        async def handle_toggle_autorepair(_user_input: str) -> None:
            next_state = not ar_enabled
            updated = self.controller.set_autorepair_enabled(next_state, reason="Toggled via Telegram menu")
            if "error" in updated:
                await self.tc.send_telemetry(f"❌ AutoRepair toggle failed: {updated['error']}")
                return
            badge = "ENABLED ▶️" if updated.get("enabled") else "PAUSED ⏸️"
            await self.tc.send_telemetry(
                f"🩺 Fleet AutoRepair is now {badge} (mode={updated.get('execution_mode', 'unknown')})."
            )
            self.rebuild_menu()

        toggle_label = "⏸️ Disable AutoRepair" if ar_enabled else "▶️ Enable AutoRepair"
        incident_submenu.append(toolboxAction(label=toggle_label, callback=handle_toggle_autorepair))

        incidents = self.controller.list_incidents(limit=10)
        pending = [i for i in incidents if i.get("status") in ("AWAITING_APPROVAL", "PROPOSAL_ONLY")]

        async def handle_list_incidents(_user_input: str) -> None:
            current = self.controller.list_incidents(limit=10)
            if not current:
                await self.tc.send_telemetry("✅ Fleet AutoRepair: No active or recent incidents recorded.")
                return
            lines = ["🩺 Recent Fleet Incidents:"]
            for item in current[:5]:
                lines.append(
                    f"- {item.get('incident_id')} | {item.get('service_name')} | T{item.get('tier', 4)} [{item.get('status')}]\n"
                    f"  Cause: {str(item.get('root_cause', ''))[:120]}"
                )
            await self.tc.send_telemetry("\n".join(lines))

        incident_submenu.append(toolboxAction(label="📋 Recent Incidents", callback=handle_list_incidents))

        for inc in pending[:5]:
            inc_id = inc.get("incident_id", "")
            svc_name = inc.get("service_name", "unknown")

            def make_approve_cb(target_id: str, target_svc: str):
                async def approve_cb(_user_input: str) -> None:
                    await self.tc.send_telemetry(f"🔧 Approving AutoRepair incident {target_id} ({target_svc})...")
                    ok, res = await self.controller.approve_incident(target_id)
                    if ok:
                        await self.tc.send_telemetry(f"✅ {target_id}: {res.get('status')} — {res.get('action_taken', '')}")
                        self.rebuild_menu()
                    else:
                        await self.tc.send_telemetry(
                            f"❌ {target_id}: {res.get('error') or res.get('action_taken', 'Approval aborted')}"
                        )
                return approve_cb

            def make_reject_cb(target_id: str):
                async def reject_cb(_user_input: str) -> None:
                    ok, res = await self.controller.reject_incident(target_id, reason="Rejected via Telegram menu")
                    if ok:
                        await self.tc.send_telemetry(f"🛑 Rejected {target_id}.")
                        self.rebuild_menu()
                    else:
                        await self.tc.send_telemetry(
                            f"❌ Failed to reject {target_id}: {res.get('error', 'Unknown error')}"
                        )
                return reject_cb

            incident_submenu.append(
                toolboxAction(label=f"✅ Approve {svc_name} ({inc_id[:10]})", callback=make_approve_cb(inc_id, svc_name))
            )
            incident_submenu.append(
                toolboxAction(label=f"🛑 Reject {inc_id[:10]}", callback=make_reject_cb(inc_id))
            )

        state_tag = "ON" if ar_enabled else "PAUSED"
        actions.append(toolboxAction(label=f"🩺 AutoRepair [{state_tag}] ({len(pending)})", sub_menu=incident_submenu))

        self.tc.update_actions(actions)

        async def push() -> None:
            await self.tc.push_menu_update()

        try:
            loop = asyncioGetRunningLoop()
            loop.create_task(push())
        except RuntimeError as exc:
            self.logger.debug(f"SquadTelegramMenu : Menu push deferred without running event loop ({exc})")


# -----------------------------------------------------------------------------------------------


def SetupTelegram(config: typeAny, controller: typeAny, logger: typeAny) -> typeOptional[toolboxTeleClient]:
    """Initializes dynamic Tele-Remote client, binds TLS/auth policy, and registers exit handlers."""
    try:
        tele_addr = config.get_listen_addr("tele_remote")
        host, port_str = tele_addr.rsplit(":", 1)
        port = int(port_str)
    except Exception as e:
        logger.info(f"SquadTelegramMenu : TeleRemote capability not configured ({e}). Skipping SetupTelegram.")
        return None

    logger.info(f"SquadTelegramMenu : Initializing dynamic Telegram Client connecting to {host}:{port}...")
    tc = toolboxTeleClient("Squad Control", host, port, logger)
    try:
        tc.configure_from_app_config(config, "squad_agent")
    except Exception as cfg_err:
        logger.warning(f"SquadTelegramMenu : TeleClient policy configuration warning: {cfg_err}")

    mgr = MenuManager(tc, controller, logger, config)
    mgr.rebuild_menu()

    async def start_tc() -> None:
        await tc.start()

    loop = asyncioGetEventLoop()
    if loop.is_running():
        loop.create_task(start_tc())
    else:
        loop.run_until_complete(start_tc())

    atexitRegister(lambda: loop.run_until_complete(tc.close()))

    return tc
