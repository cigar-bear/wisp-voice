"""
Per-guild announcement queue.

Guarantees:
    * Announcements for a guild always play strictly in order.
    * Never overlap (a single worker task per guild plays one item at a
      time and waits for playback to finish before starting the next).
    * A burst of joins/leaves queues up instead of being dropped or
      talking over itself.
    * A failed playback is retried once; if the retry also fails, that
      item is skipped (logged) and the queue moves on rather than stalling
      forever.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Callable, Optional

import discord

from utils.tts_manager import TTSManager, TTSGenerationError, cleanup_file

logger = logging.getLogger("announcements")

_MAX_QUEUE_SIZE = 50


@dataclass
class AnnouncementItem:
    text: str
    # Optional path to a bundled local audio file (e.g. a "funny sound")
    # to play immediately after the spoken `text` finishes. When None,
    # only the TTS speech plays. This file is never deleted by the queue
    # (unlike the TTS temp file) since it's a static project asset, not
    # generated per-play.
    sound_path: Optional[str] = None
    # Optional per-item voice override (e.g. so several simultaneous
    # "/tts start" users each get a distinct voice). None uses the
    # TTSManager's configured default voice.
    voice: Optional[str] = None


class GuildAnnouncementQueue:
    """One instance per guild. Owns a single background worker task that
    drains the queue and plays items through the guild's active voice
    client, one at a time."""

    def __init__(
        self,
        guild_id: int,
        tts_manager: TTSManager,
        get_voice_client: Callable[[], Optional[discord.VoiceClient]],
    ):
        self.guild_id = guild_id
        self._tts = tts_manager
        self._get_voice_client = get_voice_client
        self._queue: "asyncio.Queue[AnnouncementItem]" = asyncio.Queue(maxsize=_MAX_QUEUE_SIZE)
        self._worker_task: Optional[asyncio.Task] = None
        self._current_item: Optional[AnnouncementItem] = None

    @property
    def pending_count(self) -> int:
        return self._queue.qsize()

    @property
    def is_playing(self) -> bool:
        return self._current_item is not None

    def start(self) -> None:
        """Idempotently ensure the worker task is running."""
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker_loop())

    def stop(self) -> None:
        """Stop the worker and drop any pending items (used on full
        disconnect so nothing tries to play into a dead voice client)."""
        if self._worker_task and not self._worker_task.done():
            self._worker_task.cancel()
        self._worker_task = None
        self._current_item = None
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
                self._queue.task_done()
            except asyncio.QueueEmpty:
                break

    async def enqueue(
        self, text: str, sound_path: Optional[str] = None, voice: Optional[str] = None
    ) -> bool:
        """Queue an announcement. Returns False (and logs) if the queue is
        full rather than raising, so a burst can never crash the bot.

        If `sound_path` is given, that local audio file plays immediately
        after the spoken `text` finishes (used by the funny-sounds
        feature). If `voice` is given, it overrides the TTSManager's
        default voice for this item only (used by the live "/tts start"
        feature so simultaneous speakers sound distinct). Both are
        optional and default to prior behaviour when omitted."""
        item = AnnouncementItem(text=text, sound_path=sound_path, voice=voice)
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            logger.warning(
                "[Voice] Announcement queue full for guild %s, dropping: %r",
                self.guild_id,
                text,
            )
            return False
        logger.info("[Voice] Announcement Queued: %r (guild %s)", text, self.guild_id)
        self.start()
        return True

    async def _worker_loop(self) -> None:
        try:
            while True:
                item = await self._queue.get()
                self._current_item = item
                try:
                    await self._play_with_retry(item)
                finally:
                    self._current_item = None
                    self._queue.task_done()
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - never let the worker die silently
            logger.exception(
                "[Voice] Announcement worker crashed unexpectedly for guild %s", self.guild_id
            )

    async def _play_with_retry(self, item: AnnouncementItem) -> None:
        for attempt in (1, 2):
            vc = self._get_voice_client()
            if vc is None or not vc.is_connected():
                logger.warning(
                    "[Voice] Skipping announcement, no active voice connection: %r", item.text
                )
                return
            try:
                await self._play_once(vc, item)
                logger.info("[Voice] Announcement Played: %r (guild %s)", item.text, self.guild_id)
                return
            except TTSGenerationError as exc:
                logger.warning(
                    "[Voice] TTS generation failed (attempt %s/2) for %r: %s",
                    attempt,
                    item.text,
                    exc,
                )
            except Exception as exc:  # noqa: BLE001 - corrupted/failed audio playback
                logger.warning(
                    "[Voice] Playback failed (attempt %s/2) for %r: %s", attempt, item.text, exc
                )
            if attempt == 1:
                await asyncio.sleep(0.5)
        logger.error(
            "[Voice] Announcement permanently failed after retry, skipping: %r", item.text
        )

    async def _play_source_file(
        self, vc: discord.VoiceClient, path: str, *, delete_after: bool, label: str
    ) -> None:
        """Play a single local audio file at `path` to completion. If
        `delete_after`, the file is removed once playback finishes or
        fails (used for generated TTS temp files, never for bundled
        static assets like funny sounds)."""
        finished = asyncio.Event()
        playback_error: list[Exception] = []

        def _after(error: Optional[Exception]) -> None:
            if error is not None:
                playback_error.append(error)
            if delete_after:
                cleanup_file(path)
            # after() runs on the event loop thread via call_soon in
            # discord.py's implementation, but to be safe we schedule the
            # event set through the loop.
            try:
                loop = asyncio.get_event_loop()
                loop.call_soon_threadsafe(finished.set)
            except RuntimeError:
                finished.set()

        if vc.is_playing():
            vc.stop()

        logger.info("[Voice] Playback Started: %r (guild %s)", label, self.guild_id)
        source = discord.FFmpegPCMAudio(path)
        vc.play(source, after=_after)

        # Guard against a hung ffmpeg process / lost 'after' callback.
        try:
            await asyncio.wait_for(finished.wait(), timeout=30)
        except asyncio.TimeoutError:
            logger.warning("[Voice] Playback timed out, forcing stop: %r", label)
            if vc.is_playing():
                vc.stop()
            if delete_after:
                cleanup_file(path)
            raise RuntimeError("Playback timed out")

        logger.info("[Voice] Playback Finished: %r (guild %s)", label, self.guild_id)

        if playback_error:
            raise playback_error[0]

    async def _play_once(self, vc: discord.VoiceClient, item: AnnouncementItem) -> None:
        tts_path = await self._tts.synthesize_to_tempfile(item.text, voice=item.voice)
        await self._play_source_file(vc, tts_path, delete_after=True, label=item.text)

        if item.sound_path:
            await self._play_source_file(
                vc, item.sound_path, delete_after=False, label=f"sound:{item.sound_path}"
            )


class AnnouncementQueueManager:
    """Owns one GuildAnnouncementQueue per guild."""

    def __init__(self, tts_manager: TTSManager):
        self._tts = tts_manager
        self._queues: dict[int, GuildAnnouncementQueue] = {}

    def get_or_create(
        self, guild_id: int, get_voice_client: Callable[[], Optional[discord.VoiceClient]]
    ) -> GuildAnnouncementQueue:
        queue = self._queues.get(guild_id)
        if queue is None:
            queue = GuildAnnouncementQueue(guild_id, self._tts, get_voice_client)
            self._queues[guild_id] = queue
        return queue

    def stop_all(self) -> None:
        for queue in self._queues.values():
            queue.stop()
