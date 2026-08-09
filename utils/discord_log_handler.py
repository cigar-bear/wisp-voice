"""
Mirrors this bot's own log lines (connects, disconnects, timers, reconnects,
announcement events, errors) into a designated Discord channel, in addition
to the normal console logs.

Design:
    * A standard logging.Handler whose `emit()` just pushes the formatted
      line onto an asyncio.Queue (thread-safe via call_soon_threadsafe) —
      it never blocks and never awaits from a non-async context.
    * A background worker task drains the queue, batches whatever has
      accumulated within a short window into as few messages as possible,
      and sends them as code-block messages, chunked to fit Discord's
      2000-character message limit.
    * If the channel can't be found/accessed, this logs a single warning
      to the console (via a separate logger not attached to this handler,
      to avoid feedback loops) and simply stops — it never crashes the bot.
    * Never attach this handler to the root logger or to discord.py's own
      loggers; it's intended for this project's own named loggers only
      (see bot.py), to avoid flooding the channel with library internals.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import discord
from discord.ext import commands

_internal_logger = logging.getLogger("discord_log_handler")

_MAX_MESSAGE_CHARS = 1900  # leaves headroom for the ``` fences
_BATCH_WINDOW_SECONDS = 1.0


def _chunk_text(text: str, max_len: int) -> list[str]:
    if len(text) <= max_len:
        return [text]
    chunks = []
    lines = text.split("\n")
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > max_len:
            if current:
                chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


class DiscordChannelLogHandler(logging.Handler):
    def __init__(self, bot: commands.Bot, channel_id: int, level: int = logging.INFO):
        super().__init__(level)
        self.bot = bot
        self.channel_id = channel_id
        self._queue: "asyncio.Queue[str]" = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None
        self.setFormatter(logging.Formatter(fmt="%(asctime)s %(levelname)-8s %(message)s", datefmt="%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:  # noqa: BLE001 - formatting must never raise into logging
            return
        try:
            self.bot.loop.call_soon_threadsafe(self._queue.put_nowait, msg)
        except (RuntimeError, AttributeError):
            pass  # loop not running/ready yet (e.g. very early startup, or shutdown) — drop silently

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._worker())

    def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _worker(self) -> None:
        await self.bot.wait_until_ready()

        channel = self.bot.get_channel(self.channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(self.channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
                _internal_logger.warning(
                    "[Bot] Could not access bot-updates channel %s, updates will only "
                    "go to console: %s",
                    self.channel_id,
                    exc,
                )
                return

        try:
            while True:
                first = await self._queue.get()
                batch = [first]
                # Drain whatever else has queued up within a short window
                # so a burst of events becomes one message, not many.
                await asyncio.sleep(_BATCH_WINDOW_SECONDS)
                while not self._queue.empty():
                    try:
                        batch.append(self._queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                text = "\n".join(batch)
                for chunk in _chunk_text(text, _MAX_MESSAGE_CHARS):
                    try:
                        await channel.send(f"```{chunk}```")
                    except discord.HTTPException as exc:
                        _internal_logger.warning("[Bot] Failed to send log update to channel: %s", exc)
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - never let this worker die silently
            _internal_logger.exception("[Bot] Discord log forwarding worker crashed unexpectedly")
