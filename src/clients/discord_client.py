#!/usr/bin/env python
# coding:utf-8

"""
ESSENTIAL PROCESS: DiscordClient
  Discord bot client adapter connecting Discord chat channels to the unified
  squad command controller.

DATA FLOW:
  1. Input:   Discord text channel message payloads.
  2. Logic:   Maps channel IDs to persistent session scopes and forwards
              payloads to CommandController.
  3. Output:  Sends the controller result message back to the originating Discord channel.

KEY PARAMETERS:
  - token:    Discord bot authentication token.
"""

from asyncio import create_task as asyncioCreateTask
from inspect import isawaitable as inspectIsawaitable
from os import getenv as osGetenv
from re import search as reSearch
from typing import Any as typeAny, Optional as typeOptional

try:
    import discord as discordLib
    HAS_DISCORD = True
except ImportError:
    discordLib = None
    HAS_DISCORD = False

# -----------------------------------------------------------------------------------------------

class DiscordClient:
    """
    Discord bot client interface mapping channels to unified controller scopes.
    """

    Name = "DiscordClient"

    def __init__(self, *, config: typeAny, logger: typeAny, controller: typeAny):
        self.config = config
        self.logger = logger
        self.controller = controller
        self.token = self._resolve_token()
        self.channel_id = self._resolve_channel_id()
        self.client: typeOptional[typeAny] = None
        if HAS_DISCORD and self.token:
            self._setup_bot()

    # -----------------------------------------------------------------------------------------------

    def _resolve_token(self) -> typeOptional[str]:
        """Resolves the Discord bot token from environment or validated AppConfig."""
        token = osGetenv("DISCORD_BOT_TOKEN")
        if not token:
            cfg_data = self.config.data if self.config is not None else {}
            if isinstance(cfg_data, dict):
                squad_cfg = cfg_data.get("squad_agent", {}) or cfg_data.get("capabilities", {}).get("squad_agent", {})
                settings = squad_cfg.get("discord", {}) if isinstance(squad_cfg, dict) else {}
                token = settings.get("bot_token") or settings.get("token")
        if token and "${" in token and "}" in token:
            m = reSearch(r':-?([^}]+)', token)
            if m:
                token = m.group(1)
        if token and self.config is not None:
            try:
                token = self.config.decrypt_secret(str(token).strip())
            except Exception as err:
                self.logger.error(f"{self.Name} : Failed to decrypt discord.bot_token: {err}")
                return None
        return str(token).strip() if token else None

    # -----------------------------------------------------------------------------------------------

    def _resolve_channel_id(self) -> typeOptional[str]:
        """Resolves and decrypts the designated Discord channel ID for squad chat monitoring."""
        ch_id = osGetenv("DISCORD_CHANNEL_ID")
        if not ch_id:
            cfg_data = self.config.data if self.config is not None else {}
            if isinstance(cfg_data, dict):
                squad_cfg = cfg_data.get("squad_agent", {}) or cfg_data.get("capabilities", {}).get("squad_agent", {})
                settings = squad_cfg.get("discord", {}) if isinstance(squad_cfg, dict) else {}
                ch_id = settings.get("channel_id")
        if ch_id and "${" in str(ch_id):
            m = reSearch(r':-?([^}]+)', str(ch_id))
            if m:
                ch_id = m.group(1)
        if ch_id and self.config is not None:
            try:
                ch_id = self.config.decrypt_secret(str(ch_id).strip())
            except Exception as err:
                self.logger.error(f"{self.Name} : Failed to decrypt discord.channel_id: {err}")
                return None
        return str(ch_id).strip() if ch_id else None

    # -----------------------------------------------------------------------------------------------

    async def _stream_squad_events_to_discord(self) -> None:
        """Subscribes to NATS/LocalEventBus squad chat topics and mirrors agent communication into Discord."""
        event_bus = getattr(self.controller, "event_bus", None)
        if not event_bus:
            from src.messaging import LocalEventBus
            event_bus = LocalEventBus

        role_icons = {
            "orchestrator": "🤖",
            "developer": "🛠️",
            "qa": "🧪",
            "architect": "📐",
            "trader": "📈",
            "analyst": "📊",
            "docindexer": "📚",
            "purger": "🧹",
        }

        async def squad_event_callback(payload: dict) -> None:
            sender = payload.get("sender", "")
            # Filter out user messages to prevent echo loops
            if not sender or sender.lower() == "user":
                return

            content = payload.get("content", "")
            if not content:
                return

            try:
                ch = self.client.get_channel(int(self.channel_id))
                if not ch:
                    ch = await self.client.fetch_channel(int(self.channel_id))
                if ch:
                    icon = role_icons.get(sender.lower(), "🤖")
                    msg_text = f"{icon} **[{sender.upper()}]**\n{content}"
                    if len(msg_text) > 1950:
                        msg_text = msg_text[:1940] + "\n...[truncated]"
                    await ch.send(msg_text)
            except Exception as e:
                self.logger.warning(f"DiscordClient : Failed to relay squad event to Discord channel {self.channel_id}: {e}")

        res = event_bus.subscribe("bastien-antigravity.squad.chat", callback=squad_event_callback)
        if inspectIsawaitable(res):
            await res
        res_wildcard = event_bus.subscribe("bastien-antigravity.*.squad.chat", callback=squad_event_callback)
        if inspectIsawaitable(res_wildcard):
            await res_wildcard

    # -----------------------------------------------------------------------------------------------

    def _setup_bot(self) -> None:
        """Configures the discord.py client and registers handlers."""
        intents = discordLib.Intents.default()
        intents.message_content = True
        self.client = discordLib.Client(intents=intents)

        # -------------------------------------------------------------------------------------------
        @self.client.event
        async def on_ready() -> None:
            self.logger.info("DiscordClient : Logged in as {0.user}".format(self.client))
            if self.channel_id:
                self.logger.info(f"DiscordClient : Monitoring squad chat and mirroring to channel {self.channel_id}")
                asyncioCreateTask(self._stream_squad_events_to_discord())

        # -------------------------------------------------------------------------------------------
        @self.client.event
        async def on_message(message: typeAny) -> None:
            # Prevent bot self-triggering
            if message.author == self.client.user:
                return

            is_designated_channel = self.channel_id and str(message.channel.id) == str(self.channel_id)
            is_command = message.content.startswith("/") or self.client.user.mentioned_in(message)

            if is_designated_channel or is_command:
                clean_msg = message.content
                if message.content.startswith("/"):
                    clean_msg = message.content[1:]
                elif self.client.user.mentioned_in(message):
                    clean_msg = message.content.replace("<@{0.user.id}>".format(self.client), "").strip()

                session_id = f"discord_{message.channel.id}"
                self.logger.info(f"DiscordClient : User message received from {message.author} : {clean_msg}")

                # Publish directly onto NATS so all agents receive and process
                try:
                    await self.controller.publish_user_message(session_id, clean_msg)
                except Exception as ex:
                    self.logger.error(f"DiscordClient : Error publishing message onto squad event bus: {ex}")
                    await message.reply(f"Error: {ex}")

    # -----------------------------------------------------------------------------------------------

    def start(self) -> None:
        """Establishes connection to the Gateway."""
        if not HAS_DISCORD:
            self.logger.warning("DiscordClient : discord.py library is not installed in the python environment.")
            self.logger.info("💡 Suggestion: To use Discord features, run: pip install discord.py")
            return

        if not self.token:
            self.logger.warning("DiscordClient : DISCORD_BOT_TOKEN environment variable or config setting is missing.")
            return

        self.logger.info("DiscordClient : Starting bot Gateway connection...")
        try:
            self.client.run(self.token)
        except Exception as e:
            self.logger.error("DiscordClient : Failed to run Discord Client Gateway: {0}".format(e))

    # -----------------------------------------------------------------------------------------------

    async def start_async(self) -> None:
        """Asynchronously establishes connection to the Discord Gateway."""
        if not HAS_DISCORD:
            self.logger.warning("DiscordClient : discord.py library is not installed in the python environment.")
            return

        if not self.token:
            self.logger.warning("DiscordClient : DISCORD_BOT_TOKEN environment variable or config setting is missing.")
            return

        self.logger.info("DiscordClient : Starting bot Gateway connection asynchronously...")
        try:
            await self.client.start(self.token)
        except Exception as e:
            self.logger.error(f"DiscordClient : Failed to run Discord Client Gateway asynchronously: {e}")

# -----------------------------------------------------------------------------------------------

def main() -> None:
    """Invokes and starts the Discord Gateway Client adapter."""
    import src.bootstrap as bootstrap
    from core.controller import CommandController

    controller = CommandController(config=bootstrap.config, logger=bootstrap.logger)
    client_adapter = DiscordClient(config=bootstrap.config, logger=bootstrap.logger, controller=controller)
    client_adapter.start()

