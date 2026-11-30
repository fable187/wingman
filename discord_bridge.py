"""Chat with Wingman over Discord: DM its bot and it answers in text, as part of the same conversation.

Runs inside Wingman, on its own thread with its own asyncio loop. Only direct messages from one Discord
account (WINGMAN_DISCORD_OWNER, your user ID) are answered; everything else is ignored, because this bot
can see your screen and start Claude Code builds. Set up the bot as described in README.md.

    WINGMAN_DISCORD_TOKEN   the bot's token (Discord Developer Portal > your app > Bot > Reset Token)
    WINGMAN_DISCORD_OWNER   your Discord user ID (Settings > Advanced > Developer Mode, then right-click
                            yourself > Copy User ID)
"""

from __future__ import annotations

import asyncio
import os
import threading
from typing import Callable

LIMIT = 2000  # Discord's maximum message length


def configured() -> str:
    """'' when the bridge is off: not set up, or set up wrongly (the warning is returned instead)."""
    token, owner = os.environ.get("WINGMAN_DISCORD_TOKEN", ""), os.environ.get("WINGMAN_DISCORD_OWNER", "").strip()
    if not token:
        return ""
    if not owner.isdigit():
        return "warn"
    return "ok"


def chunks(text: str, limit: int = LIMIT) -> list[str]:
    """Split a reply into Discord-sized messages, at line breaks where possible. A code block cut in two
    is closed at the end of one message and reopened at the start of the next."""
    room = limit - 40  # leaves space to close and reopen a code fence
    lines: list[str] = []
    for line in text.split("\n"):  # a single enormous line is hard-split
        lines += [line[i:i + room] for i in range(0, len(line), room)] or [""]
    out: list[str] = []
    cur, fence = "", None  # fence: the opening ``` line we're inside, if any
    for line in lines:
        if cur and len(cur) + len(line) + 1 > room:
            out.append(cur.rstrip("\n") + ("\n```" if fence is not None else ""))
            cur = (fence + "\n") if fence is not None else ""
        cur += line + "\n"
        if line.strip().startswith("```"):
            fence = None if fence is not None else line.strip()
    if cur.strip():
        out.append(cur.rstrip("\n"))
    return [c for c in out if c.strip()] or ["(no reply)"]


class DiscordBridge:
    """`handler(text) -> str` answers one message. It's called on a worker thread and may block."""

    def __init__(self, handler: Callable[[str], str], log: Callable[[str, str], None],
                 token: str | None = None, owner: str | None = None) -> None:
        self.handler, self.log = handler, log
        self.token = token or os.environ.get("WINGMAN_DISCORD_TOKEN", "")
        self.owner = int(owner or os.environ.get("WINGMAN_DISCORD_OWNER", "0"))
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client = None
        self.ready = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name="discord").start()

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as e:
            self.log("discord", f"stopped: {e!r}")

    async def _main(self) -> None:
        import discord

        self.loop = asyncio.get_running_loop()
        # Default intents cover DMs, and Discord sends a DM's text without the privileged
        # message-content intent, so nothing needs switching on in the Developer Portal.
        client = discord.Client(intents=discord.Intents.default())
        self.client = client

        @client.event
        async def on_ready() -> None:
            self.ready.set()
            self.log("discord", f"connected as {client.user}; DM it from Discord to chat")

        @client.event
        async def on_message(message) -> None:
            if message.author.bot:
                return
            if message.guild is not None:
                return  # server channels: never. Only private DMs.
            if message.author.id != self.owner:
                self.log("discord", f"(ignored a DM from someone else: {message.author})")
                return
            text = message.content.strip()
            if not text:
                if message.attachments:
                    await message.channel.send("I can only read text so far, not attachments.")
                return
            async with message.channel.typing():
                try:
                    reply = await asyncio.to_thread(self.handler, text)
                except Exception as e:
                    self.log("error", f"discord reply: {e!r}")
                    reply = "Sorry, something went wrong. Check Wingman's console."
            for part in chunks(reply):
                await message.channel.send(part)

        try:
            async with client:  # closes the connection however it ends
                await client.start(self.token)
        except discord.LoginFailure:
            self.log("warn", "Discord rejected WINGMAN_DISCORD_TOKEN. Reset the token in the Developer Portal and update it.")

    def send(self, text: str) -> None:
        """Message the owner unprompted (e.g. a build finished). Safe from any thread; does nothing until connected."""
        if not (self.loop and self.client and self.ready.is_set()):
            return

        async def go() -> None:
            try:
                user = self.client.get_user(self.owner) or await self.client.fetch_user(self.owner)
                for part in chunks(text):
                    await user.send(part)
            except Exception as e:
                self.log("discord", f"couldn't message you: {e!r}")

        asyncio.run_coroutine_threadsafe(go(), self.loop)
