"""
In-memory state model for per-guild voice sessions.

Nothing here touches disk — by design (per project requirements) all state
lives in process memory and is lost on restart. This module's job is to
make that state easy to reason about and free of race conditions:

    * One GuildVoiceState per guild.
    * One asyncio.Lock per guild guards connect/disconnect/reconnect so
      concurrent commands can never spawn duplicate voice clients or
      duplicate reconnect loops.
    * Timer/scheduler asyncio.Tasks are tracked explicitly so they can be
      cancelled cleanly (no task leaks) when replaced or cancelled.
"""

from __future__ import annotations

import asyncio
import enum
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

import discord


class VoiceMode(enum.Enum):
    DISCONNECTED = "disconnected"
    PERMANENT = "permanent"      # /vc stay
    TIMED = "timed"               # /vc <duration>
    SCHEDULED_PENDING = "scheduled_pending"  # waiting for the scheduled start
    SCHEDULED_ACTIVE = "scheduled_active"    # currently in the scheduled session

    @property
    def label(self) -> str:
        return {
            VoiceMode.DISCONNECTED: "Disconnected",
            VoiceMode.PERMANENT: "Permanent (stay)",
            VoiceMode.TIMED: "Timed",
            VoiceMode.SCHEDULED_PENDING: "Scheduled (pending)",
            VoiceMode.SCHEDULED_ACTIVE: "Scheduled (active)",
        }[self]


@dataclass
class GuildVoiceState:
    guild_id: int

    voice_client: Optional[discord.VoiceClient] = None
    channel_id: Optional[int] = None
    mode: VoiceMode = VoiceMode.DISCONNECTED

    # Whether the system should automatically reconnect on drop. Set False
    # by an explicit `/vc leave`.
    auto_reconnect: bool = True

    # Session bookkeeping
    session_started_at: Optional[datetime] = None
    timer_expires_at: Optional[datetime] = None

    # Scheduled session bookkeeping (for `/vc after`/`/vc at`)
    scheduled_start_at: Optional[datetime] = None
    scheduled_duration: Optional[timedelta] = None

    # Active asyncio tasks, tracked so they can be cancelled without leaks.
    timer_task: Optional[asyncio.Task] = field(default=None, repr=False)
    scheduler_task: Optional[asyncio.Task] = field(default=None, repr=False)
    reconnect_task: Optional[asyncio.Task] = field(default=None, repr=False)

    # Guards connect/disconnect/reconnect operations for this guild so
    # concurrent commands/events cannot race each other.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    # True while a reconnect attempt is already in flight — cheap extra
    # guard on top of the lock so we can short-circuit without awaiting.
    reconnecting: bool = False

    # Consecutive reconnect failures, reset to 0 on any successful connect.
    reconnect_attempts: int = 0

    def cancel_timer(self) -> None:
        if self.timer_task and not self.timer_task.done():
            self.timer_task.cancel()
        self.timer_task = None
        self.timer_expires_at = None

    def cancel_scheduler(self) -> None:
        if self.scheduler_task and not self.scheduler_task.done():
            self.scheduler_task.cancel()
        self.scheduler_task = None
        self.scheduled_start_at = None
        self.scheduled_duration = None

    def cancel_reconnect(self) -> None:
        if self.reconnect_task and not self.reconnect_task.done():
            self.reconnect_task.cancel()
        self.reconnect_task = None
        self.reconnecting = False

    def cancel_all_tasks(self) -> None:
        self.cancel_timer()
        self.cancel_scheduler()
        self.cancel_reconnect()

    def reset_session(self) -> None:
        """Clear session bookkeeping after a full disconnect."""
        self.voice_client = None
        self.channel_id = None
        self.mode = VoiceMode.DISCONNECTED
        self.session_started_at = None
        self.timer_expires_at = None


@dataclass
class GuildAnnouncementSettings:
    guild_id: int
    enabled: bool = False
    announce_join: bool = True
    announce_leave: bool = True


@dataclass
class GuildVoiceSelection:
    """Per-guild override of which TTS voice to speak with. `voice_id` is
    None until a member runs `/voice change <key>`, in which case everything
    that speaks dynamic text (announcements, `/speak test`, etc.) uses it
    instead of Config.tts_voice. Does not affect the live "/tts start"
    multi-speaker pool in cogs/voice_tts.py, which intentionally assigns
    its own distinct voices."""

    guild_id: int
    voice_id: Optional[str] = None


@dataclass
class GuildFunSoundSettings:
    """Per-guild config for the /fun / /fun list join-leave sound effects
    feature. Independent of GuildAnnouncementSettings above — both can be
    enabled at once (they share the same playback queue, so they never
    talk over each other)."""

    guild_id: int
    enabled_join: bool = False
    enabled_leave: bool = False
    join_sound_key: Optional[str] = None
    leave_sound_key: Optional[str] = None


class VoiceStateManager:
    """Owns all per-guild voice state. One instance shared across cogs."""

    def __init__(self) -> None:
        self._states: dict[int, GuildVoiceState] = {}
        self._announcement_settings: dict[int, GuildAnnouncementSettings] = {}
        self._fun_sound_settings: dict[int, GuildFunSoundSettings] = {}
        self._voice_selections: dict[int, GuildVoiceSelection] = {}

    def get(self, guild_id: int) -> GuildVoiceState:
        state = self._states.get(guild_id)
        if state is None:
            state = GuildVoiceState(guild_id=guild_id)
            self._states[guild_id] = state
        return state

    def get_announcement_settings(self, guild_id: int) -> GuildAnnouncementSettings:
        settings = self._announcement_settings.get(guild_id)
        if settings is None:
            settings = GuildAnnouncementSettings(guild_id=guild_id)
            self._announcement_settings[guild_id] = settings
        return settings

    def get_fun_sound_settings(self, guild_id: int) -> GuildFunSoundSettings:
        settings = self._fun_sound_settings.get(guild_id)
        if settings is None:
            settings = GuildFunSoundSettings(guild_id=guild_id)
            self._fun_sound_settings[guild_id] = settings
        return settings

    def get_voice_selection(self, guild_id: int) -> GuildVoiceSelection:
        selection = self._voice_selections.get(guild_id)
        if selection is None:
            selection = GuildVoiceSelection(guild_id=guild_id)
            self._voice_selections[guild_id] = selection
        return selection

    def all_states(self):
        return list(self._states.values())
