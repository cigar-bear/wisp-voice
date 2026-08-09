"""
Voice connection management: /vc stay / duration / schedule / timer control
/ status / reconnect.

This cog owns the `/vc` command group (join/leave/schedule/status). The
other voice features — announcements (`/speak`), funny sounds (`/fun`),
live chat-to-voice (`/tts`), and voice selection (`/voice`) — are each
their own independent top-level command group, defined in their own cogs.
They're kept as siblings of `/vc` rather than nested under it, because
discord.py rebuilds each cog's command tree at instantiation time and
requires a subcommand's parent group to live in that same cog — nesting
across cogs isn't supported.

Design highlights:
    * `guild.voice_client` (maintained by discord.py itself) is treated as
      the single source of truth for "is there a voice client for this
      guild" — we never construct a second one. All connect operations go
      through `_connect_locked`, which is guarded by a per-guild
      asyncio.Lock, so concurrent commands cannot race into duplicate
      clients.
    * A single background watchdog task periodically verifies that any
      guild which should be connected still is, and reconnects with
      capped exponential backoff otherwise. This covers restarts (of the
      watchdog itself, not the process — process restarts always start
      fresh per the "no persistence" requirement), disconnects, websocket
      failures, and being moved/kicked.
    * Timers and schedules are plain asyncio.Tasks tracked on
      GuildVoiceState so they can always be cancelled cleanly and never
      leak.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import Config
from utils import embeds
from utils.autocomplete import clock_time_autocomplete, duration_autocomplete
from utils.permissions import has_voice_access
from utils.time_parser import (
    TimeParseError,
    parse_duration,
    parse_after_for,
    parse_at_for,
    parse_clock_time,
    format_duration,
)
from utils.voice_state import VoiceStateManager, GuildVoiceState, VoiceMode

logger = logging.getLogger("voice")

_WATCHDOG_INTERVAL_SECONDS = 15
_MAX_RECONNECT_BACKOFF_SECONDS = 60
_CONNECT_TIMEOUT_SECONDS = 20


class VoiceConnectionError(RuntimeError):
    """Raised for user-facing voice connection failures."""


class VoiceManagementCog(commands.Cog, name="VoiceManagement"):
    def __init__(self, bot: commands.Bot, config: Config, state_manager: VoiceStateManager):
        self.bot = bot
        self.config = config
        self.states = state_manager
        self._watchdog.start()

    def cog_unload(self) -> None:
        self._watchdog.cancel()
        for state in self.states.all_states():
            state.cancel_all_tasks()

    # ------------------------------------------------------------------ #
    # Connection primitives
    # ------------------------------------------------------------------ #

    async def _connect_locked(
        self, guild: discord.Guild, channel: discord.VoiceChannel
    ) -> discord.VoiceClient:
        """Connect (or move) to `channel`, guarded against duplicate voice
        clients and concurrent connect attempts. Must be called while
        holding state.lock."""
        existing = guild.voice_client

        if existing is not None and existing.is_connected():
            if existing.channel.id != channel.id:
                try:
                    await asyncio.wait_for(
                        existing.move_to(channel), timeout=_CONNECT_TIMEOUT_SECONDS
                    )
                except asyncio.TimeoutError as exc:
                    raise VoiceConnectionError(
                        f"Timed out moving to {channel.mention}."
                    ) from exc
                except discord.ClientException as exc:
                    raise VoiceConnectionError(f"Could not move channels: {exc}") from exc
            return existing

        # No live client — connect fresh. If a stale/disconnected client
        # object still exists, disconnect it first to avoid duplicates.
        if existing is not None:
            try:
                await existing.disconnect(force=True)
            except Exception:  # noqa: BLE001 - best-effort cleanup of stale client
                logger.warning("[Voice] Failed to clean up stale voice client, continuing")

        try:
            vc = await asyncio.wait_for(
                channel.connect(timeout=_CONNECT_TIMEOUT_SECONDS, reconnect=True),
                timeout=_CONNECT_TIMEOUT_SECONDS + 5,
            )
        except asyncio.TimeoutError as exc:
            raise VoiceConnectionError(f"Timed out connecting to {channel.mention}.") from exc
        except discord.ClientException as exc:
            raise VoiceConnectionError(f"Could not connect: {exc}") from exc
        except discord.Forbidden as exc:
            raise VoiceConnectionError(
                f"I don't have permission to join {channel.mention}."
            ) from exc
        except discord.HTTPException as exc:
            raise VoiceConnectionError(f"Discord error while connecting: {exc}") from exc

        return vc

    async def connect(self, guild: discord.Guild, channel: discord.VoiceChannel) -> discord.VoiceClient:
        # Note: this connects using discord.py's stock VoiceClient, which is
        # send-only — it has no ability to receive/record audio from the
        # channel. That capability would require a separate voice-receive
        # extension, which this project does not install or import. Do not
        # add one without updating README.md's "Voice privacy" section.
        state = self.states.get(guild.id)
        async with state.lock:
            vc = await self._connect_locked(guild, channel)
            state.voice_client = vc
            state.channel_id = channel.id
            state.reconnect_attempts = 0
            logger.info("[Voice] Connected -> #%s (Guild: %s)", channel.name, guild.name)
            return vc

    async def disconnect(self, guild: discord.Guild, *, disable_reconnect: bool) -> None:
        state = self.states.get(guild.id)
        async with state.lock:
            state.cancel_all_tasks()
            if disable_reconnect:
                state.auto_reconnect = False

            vc = guild.voice_client
            if vc is not None:
                try:
                    await vc.disconnect(force=True)
                except Exception:  # noqa: BLE001 - best-effort disconnect
                    logger.warning("[Voice] Error during disconnect, forcing state reset")

            had_session = state.mode != VoiceMode.DISCONNECTED
            state.reset_session()
            if had_session:
                logger.info("[Voice] Session Ended (Guild: %s)", guild.name)

    # ------------------------------------------------------------------ #
    # Timer / schedule machinery
    # ------------------------------------------------------------------ #

    def _start_timer(self, guild: discord.Guild, state: GuildVoiceState, duration: timedelta) -> None:
        state.cancel_timer()
        state.timer_expires_at = datetime.now(timezone.utc) + duration
        state.timer_task = asyncio.create_task(self._timer_worker(guild, state))
        logger.info("[Voice] Timer Started: %s (Guild: %s)", format_duration(duration), guild.name)

    async def _timer_worker(self, guild: discord.Guild, state: GuildVoiceState) -> None:
        try:
            while state.timer_expires_at is not None:
                remaining = (state.timer_expires_at - datetime.now(timezone.utc)).total_seconds()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(remaining, 60))
            await self.disconnect(guild, disable_reconnect=True)
        except asyncio.CancelledError:
            pass
        except Exception:  # noqa: BLE001 - never let the timer task die silently
            logger.exception("[Voice] Timer worker crashed unexpectedly (Guild: %s)", guild.name)

    def _start_schedule(
        self,
        guild: discord.Guild,
        state: GuildVoiceState,
        channel: discord.VoiceChannel,
        start_at: datetime,
        duration: timedelta,
    ) -> None:
        state.cancel_scheduler()
        state.mode = VoiceMode.SCHEDULED_PENDING
        state.scheduled_start_at = start_at
        state.scheduled_duration = duration
        state.scheduler_task = asyncio.create_task(
            self._schedule_worker(guild, state, channel, start_at, duration)
        )
        logger.info(
            "[Voice] Scheduled: start=%s duration=%s (Guild: %s)",
            start_at.isoformat(),
            format_duration(duration),
            guild.name,
        )

    async def _schedule_worker(
        self,
        guild: discord.Guild,
        state: GuildVoiceState,
        channel: discord.VoiceChannel,
        start_at: datetime,
        duration: timedelta,
    ) -> None:
        try:
            while True:
                remaining = (start_at - datetime.now(timezone.utc)).total_seconds()
                if remaining <= 0:
                    break
                await asyncio.sleep(min(remaining, 60))

            async with state.lock:
                vc = await self._connect_locked(guild, channel)
                state.voice_client = vc
                state.channel_id = channel.id
                state.mode = VoiceMode.SCHEDULED_ACTIVE
                state.session_started_at = datetime.now(timezone.utc)
                state.auto_reconnect = True
                state.reconnect_attempts = 0
                logger.info("[Voice] Session Started (scheduled) (Guild: %s)", guild.name)

            self._start_timer(guild, state, duration)
        except asyncio.CancelledError:
            pass
        except VoiceConnectionError as exc:
            logger.error("[Voice] Scheduled session failed to start (Guild: %s): %s", guild.name, exc)
            state.mode = VoiceMode.DISCONNECTED
        except Exception:  # noqa: BLE001 - never let the scheduler task die silently
            logger.exception("[Voice] Schedule worker crashed unexpectedly (Guild: %s)", guild.name)

    # ------------------------------------------------------------------ #
    # Watchdog / auto-reconnect
    # ------------------------------------------------------------------ #

    @tasks.loop(seconds=_WATCHDOG_INTERVAL_SECONDS)
    async def _watchdog(self) -> None:
        for state in self.states.all_states():
            if not state.auto_reconnect:
                continue
            if state.mode not in (VoiceMode.PERMANENT, VoiceMode.TIMED, VoiceMode.SCHEDULED_ACTIVE):
                continue
            if state.reconnecting:
                continue

            guild = self.bot.get_guild(state.guild_id)
            if guild is None:
                continue

            vc = guild.voice_client
            if vc is not None and vc.is_connected():
                continue  # healthy

            asyncio.create_task(self._reconnect(guild, state))

    @_watchdog.before_loop
    async def _before_watchdog(self) -> None:
        await self.bot.wait_until_ready()

    async def _reconnect(self, guild: discord.Guild, state: GuildVoiceState) -> None:
        if state.reconnecting:
            return
        state.reconnecting = True
        try:
            channel_id = state.channel_id
            if channel_id is None:
                return
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                logger.warning(
                    "[Voice] Cannot reconnect, channel %s no longer exists (Guild: %s)",
                    channel_id,
                    guild.name,
                )
                return

            backoff = min(2 ** state.reconnect_attempts, _MAX_RECONNECT_BACKOFF_SECONDS)
            if state.reconnect_attempts > 0:
                logger.warning(
                    "[Voice] Reconnect attempt %s (Guild: %s), waiting %ss",
                    state.reconnect_attempts + 1,
                    guild.name,
                    backoff,
                )
                await asyncio.sleep(backoff)

            async with state.lock:
                try:
                    vc = await self._connect_locked(guild, channel)
                    state.voice_client = vc
                    state.reconnect_attempts = 0
                    logger.info("[Voice] Recovered Connection (Guild: %s)", guild.name)
                except VoiceConnectionError as exc:
                    state.reconnect_attempts += 1
                    logger.warning(
                        "[Voice] Reconnect failed (Guild: %s): %s", guild.name, exc
                    )
        finally:
            state.reconnecting = False

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.id != self.bot.user.id:
            return  # only care about the bot's own voice state here

        guild = member.guild
        state = self.states.get(guild.id)

        if after.channel is not None:
            # Connected or moved — keep our record of the channel in sync.
            state.channel_id = after.channel.id
            return

        # after.channel is None => we were disconnected (kicked, manual
        # disconnect, voice server issue, etc).
        if not state.auto_reconnect:
            return
        if state.mode not in (VoiceMode.PERMANENT, VoiceMode.TIMED, VoiceMode.SCHEDULED_ACTIVE):
            return

        logger.warning("[Voice] Unexpected disconnect detected (Guild: %s)", guild.name)
        asyncio.create_task(self._reconnect(guild, state))

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    def _resolve_target_channel(self, ctx: commands.Context) -> Optional[discord.VoiceChannel]:
        author = ctx.author
        if isinstance(author, discord.Member) and author.voice and author.voice.channel:
            return author.voice.channel
        if self.config.default_voice_channel_id is not None:
            channel = ctx.guild.get_channel(self.config.default_voice_channel_id)
            if isinstance(channel, discord.VoiceChannel):
                return channel
        return None

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #

    async def cog_check(self, ctx: commands.Context) -> bool:
        """Applies to every command in this cog: access is restricted to
        members holding one of the configured allowed roles (see
        utils/permissions.py)."""
        if ctx.guild is None:
            return False
        member = ctx.author
        if not isinstance(member, discord.Member):
            return False
        return has_voice_access(member, self.config)

    @commands.hybrid_group(
        name="vc",
        invoke_without_command=True,
        description="Manage the bot's voice channel presence.",
    )
    async def vc(self, ctx: commands.Context, *, args: Optional[str] = None) -> None:
        # NOTE: Discord's slash-command API has no way to invoke a command
        # group without picking a subcommand, and this group doesn't set
        # `fallback=` (see VoiceAnnouncementsCog.speak for that pattern),
        # so this callback body is only reachable via a text/prefix
        # command — which this bot deliberately disables everywhere (see
        # bot.py's on_message and its placeholder command_prefix). It is
        # effectively dead code in this slash-only bot and is kept only
        # for parity with the free-text parsing style, in case a fork of
        # this project re-enables text commands. The equivalent
        # functionality is fully available via the real slash subcommands
        # below: `/vc join duration:`, `/vc after delay: duration:`, and
        # `/vc at time: duration:`.
        #   /vc <duration>              e.g. "/vc 30m"
        #   /vc after <delay> for <dur>
        #   /vc at <time> for <dur>
        if ctx.invoked_subcommand is not None:
            return

        if not args:
            await ctx.send(embed=embeds.error_embed(
                "Missing arguments",
                "Usage: `/vc stay`, `/vc join duration:<duration>`, "
                "`/vc after delay:<delay> duration:<duration>`, "
                "`/vc at time:<time> duration:<duration>`, or `/vc help` for the full list.",
            ))
            return

        stripped = args.strip()
        lowered = stripped.lower()

        try:
            if lowered.startswith("after "):
                await self._handle_after_for(ctx, stripped)
            elif lowered.startswith("at "):
                await self._handle_at_for(ctx, stripped)
            else:
                await self._handle_timed(ctx, stripped)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid input", str(exc)))
        except VoiceConnectionError as exc:
            await ctx.send(embed=embeds.error_embed("Connection failed", str(exc)))

    async def _handle_timed(self, ctx: commands.Context, duration_text: str) -> None:
        try:
            duration = parse_duration(duration_text)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid duration", str(exc)))
            return
        channel = self._resolve_target_channel(ctx)
        if channel is None:
            await ctx.send(embed=embeds.error_embed(
                "No voice channel", "Join a voice channel first, or configure a default one."
            ))
            return

        guild = ctx.guild
        state = self.states.get(guild.id)
        async with state.lock:
            vc = await self._connect_locked(guild, channel)
            state.voice_client = vc
            state.channel_id = channel.id
            state.mode = VoiceMode.TIMED
            state.session_started_at = datetime.now(timezone.utc)
            state.auto_reconnect = True
            state.reconnect_attempts = 0
            logger.info("[Voice] Session Started (Guild: %s)", guild.name)

        self._start_timer(guild, state, duration)
        await ctx.send(embed=embeds.success_embed(
            "Joined voice channel",
            f"Connected to {channel.mention} for **{format_duration(duration)}**.",
        ))

    async def _handle_after_for(self, ctx: commands.Context, text: str) -> None:
        try:
            spec = parse_after_for(text)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid input", str(exc)))
            return
        await self._schedule_after(ctx, spec.delay, spec.duration)

    async def _handle_at_for(self, ctx: commands.Context, text: str) -> None:
        try:
            spec = parse_at_for(text)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid input", str(exc)))
            return
        await self._schedule_at(ctx, spec.clock_text, spec.duration)

    async def _schedule_after(
        self, ctx: commands.Context, delay: timedelta, duration: timedelta
    ) -> None:
        channel = self._resolve_target_channel(ctx)
        if channel is None:
            await ctx.send(embed=embeds.error_embed(
                "No voice channel", "Join a voice channel first, or configure a default one."
            ))
            return

        guild = ctx.guild
        state = self.states.get(guild.id)
        start_at = datetime.now(timezone.utc) + delay
        self._start_schedule(guild, state, channel, start_at, duration)

        await ctx.send(embed=embeds.success_embed(
            "Session scheduled",
            f"Will join {channel.mention} in **{format_duration(delay)}** "
            f"for **{format_duration(duration)}**.",
        ))

    async def _schedule_at(
        self, ctx: commands.Context, clock_text: str, duration: timedelta
    ) -> None:
        channel = self._resolve_target_channel(ctx)
        if channel is None:
            await ctx.send(embed=embeds.error_embed(
                "No voice channel", "Join a voice channel first, or configure a default one."
            ))
            return

        now = datetime.now(timezone.utc)
        try:
            start_at = parse_clock_time(clock_text, now)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid time", str(exc)))
            return

        guild = ctx.guild
        state = self.states.get(guild.id)
        self._start_schedule(guild, state, channel, start_at, duration)

        await ctx.send(embed=embeds.success_embed(
            "Session scheduled",
            f"Will join {channel.mention} at **<t:{int(start_at.timestamp())}:F>** "
            f"for **{format_duration(duration)}**.",
        ))

    @vc.command(name="join", description="Join now and auto-leave after a set duration.")
    @app_commands.describe(duration="How long to stay, e.g. 30m, 2h, 1d")
    @app_commands.autocomplete(duration=duration_autocomplete)
    async def vc_join(self, ctx: commands.Context, *, duration: str) -> None:
        await self._handle_timed(ctx, duration)

    @vc.command(name="after", description="Join after a delay, for a set duration.")
    @app_commands.describe(
        delay="Wait this long before joining, e.g. 2h",
        duration="Then stay this long, e.g. 30m",
    )
    @app_commands.autocomplete(delay=duration_autocomplete, duration=duration_autocomplete)
    async def vc_after(self, ctx: commands.Context, delay: str, *, duration: str) -> None:
        try:
            parsed_delay = parse_duration(delay)
            parsed_duration = parse_duration(duration)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid input", str(exc)))
            return
        await self._schedule_after(ctx, parsed_delay, parsed_duration)

    @vc.command(name="at", description="Join at a clock time, for a set duration.")
    @app_commands.describe(
        time="Clock time to join at, e.g. 8:00PM",
        duration="Then stay this long, e.g. 2h",
    )
    @app_commands.autocomplete(time=clock_time_autocomplete, duration=duration_autocomplete)
    async def vc_at(self, ctx: commands.Context, time: str, *, duration: str) -> None:
        try:
            parsed_duration = parse_duration(duration)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid duration", str(exc)))
            return
        await self._schedule_at(ctx, time, parsed_duration)

    @vc.command(name="stay", description="Join now and stay indefinitely, auto-reconnecting if dropped.")
    async def vc_stay(self, ctx: commands.Context) -> None:
        channel = self._resolve_target_channel(ctx)
        if channel is None:
            await ctx.send(embed=embeds.error_embed(
                "No voice channel", "Join a voice channel first, or configure a default one."
            ))
            return

        guild = ctx.guild
        state = self.states.get(guild.id)
        try:
            async with state.lock:
                vc = await self._connect_locked(guild, channel)
                state.voice_client = vc
                state.channel_id = channel.id
                state.cancel_timer()
                state.cancel_scheduler()
                state.mode = VoiceMode.PERMANENT
                state.session_started_at = datetime.now(timezone.utc)
                state.auto_reconnect = True
                state.reconnect_attempts = 0
                logger.info("[Voice] Session Started (permanent) (Guild: %s)", guild.name)
        except VoiceConnectionError as exc:
            await ctx.send(embed=embeds.error_embed("Connection failed", str(exc)))
            return

        await ctx.send(embed=embeds.success_embed(
            "Staying in voice channel",
            f"Connected to {channel.mention} and will remain indefinitely, "
            f"reconnecting automatically if disconnected.",
        ))

    @vc.command(name="extend", description="Add time to the currently active timer.")
    @app_commands.describe(duration_text="How much longer to stay, e.g. 30m")
    @app_commands.autocomplete(duration_text=duration_autocomplete)
    async def vc_extend(self, ctx: commands.Context, *, duration_text: str) -> None:
        state = self.states.get(ctx.guild.id)
        try:
            extra = parse_duration(duration_text)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid duration", str(exc)))
            return

        if state.mode != VoiceMode.TIMED or state.timer_expires_at is None:
            await ctx.send(embed=embeds.warning_embed(
                "No active timer", "There is no timed session to extend."
            ))
            return

        state.timer_expires_at += extra
        remaining = state.timer_expires_at - datetime.now(timezone.utc)
        logger.info("[Voice] Timer Extended: +%s (Guild: %s)", format_duration(extra), ctx.guild.name)
        await ctx.send(embed=embeds.success_embed(
            "Timer extended",
            f"Added **{format_duration(extra)}**. Remaining: **{format_duration(remaining)}**.",
        ))

    @vc.command(name="reduce", description="Cut time off the currently active timer.")
    @app_commands.describe(duration_text="How much less to stay, e.g. 15m")
    @app_commands.autocomplete(duration_text=duration_autocomplete)
    async def vc_reduce(self, ctx: commands.Context, *, duration_text: str) -> None:
        state = self.states.get(ctx.guild.id)
        try:
            cut = parse_duration(duration_text)
        except TimeParseError as exc:
            await ctx.send(embed=embeds.error_embed("Invalid duration", str(exc)))
            return

        if state.mode != VoiceMode.TIMED or state.timer_expires_at is None:
            await ctx.send(embed=embeds.warning_embed(
                "No active timer", "There is no timed session to reduce."
            ))
            return

        new_expiry = state.timer_expires_at - cut
        now = datetime.now(timezone.utc)
        if new_expiry <= now:
            new_expiry = now + timedelta(seconds=1)
        state.timer_expires_at = new_expiry
        remaining = state.timer_expires_at - now
        logger.info("[Voice] Timer reduced: -%s (Guild: %s)", format_duration(cut), ctx.guild.name)
        await ctx.send(embed=embeds.success_embed(
            "Timer reduced",
            f"Removed **{format_duration(cut)}**. Remaining: **{format_duration(remaining)}**.",
        ))

    @vc.command(name="cancel", description="Cancel the active timer or pending schedule.")
    async def vc_cancel(self, ctx: commands.Context) -> None:
        state = self.states.get(ctx.guild.id)
        if state.mode in (VoiceMode.SCHEDULED_PENDING,):
            state.cancel_scheduler()
            state.mode = VoiceMode.DISCONNECTED
            logger.info("[Voice] Timer Cancelled (scheduled session) (Guild: %s)", ctx.guild.name)
            await ctx.send(embed=embeds.success_embed("Schedule cancelled", "The pending scheduled session was cancelled."))
            return

        if state.mode == VoiceMode.TIMED and state.timer_task is not None:
            state.cancel_timer()
            state.mode = VoiceMode.PERMANENT  # keep connection, just drop the timer
            logger.info("[Voice] Timer Cancelled (Guild: %s)", ctx.guild.name)
            await ctx.send(embed=embeds.success_embed(
                "Timer cancelled", "The auto-leave timer was cancelled; I'll stay until told otherwise."
            ))
            return

        await ctx.send(embed=embeds.warning_embed("Nothing to cancel", "There is no active timer or schedule."))

    @vc.command(name="leave", description="Disconnect now and disable auto-reconnect.")
    async def vc_leave(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        state = self.states.get(guild.id)
        if guild.voice_client is None and state.mode == VoiceMode.DISCONNECTED:
            await ctx.send(embed=embeds.warning_embed("Not connected", "I'm not in a voice channel."))
            return

        await self.disconnect(guild, disable_reconnect=True)
        await ctx.send(embed=embeds.success_embed("Disconnected", "Left the voice channel. Auto-reconnect disabled."))

    @vc.command(name="reconnect", description="Force an immediate reconnect attempt.")
    async def vc_reconnect(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        state = self.states.get(guild.id)
        if state.channel_id is None:
            await ctx.send(embed=embeds.warning_embed(
                "Nothing to reconnect to", "There is no remembered voice channel for this session."
            ))
            return

        state.auto_reconnect = True
        await ctx.send(embed=embeds.info_embed("Reconnecting", "Attempting to reconnect now..."))
        await self._reconnect(guild, state)

        if guild.voice_client is not None and guild.voice_client.is_connected():
            await ctx.send(embed=embeds.success_embed("Reconnected", "Successfully reconnected."))
        else:
            await ctx.send(embed=embeds.error_embed("Reconnect failed", "Could not reconnect. Will keep retrying automatically."))

    @vc.command(name="status", description="Show full connection & session status.")
    async def vc_status(self, ctx: commands.Context) -> None:
        guild = ctx.guild
        state = self.states.get(guild.id)
        vc = guild.voice_client

        connected = vc is not None and vc.is_connected()
        channel_name = vc.channel.name if connected and vc.channel else "None"

        now = datetime.now(timezone.utc)
        remaining_str = "N/A"
        if state.timer_expires_at is not None:
            remaining = max(state.timer_expires_at - now, timedelta(0))
            remaining_str = format_duration(remaining)

        scheduled_str = "N/A"
        if state.scheduled_start_at is not None:
            scheduled_str = f"<t:{int(state.scheduled_start_at.timestamp())}:F>"

        session_started_str = "N/A"
        if state.session_started_at is not None:
            session_started_str = f"<t:{int(state.session_started_at.timestamp())}:R>"

        # Queue status, if the announcements cog is loaded.
        queue_status = "N/A"
        announcements_cog = self.bot.get_cog("VoiceAnnouncements")
        if announcements_cog is not None:
            queue_status = announcements_cog.describe_queue(guild.id)

        embed = embeds.info_embed(f"Voice Status — {guild.name}")
        if guild.icon is not None:
            embed.set_thumbnail(url=guild.icon.url)
        embed.add_field(name="Connected", value="🟢 Yes" if connected else "🔴 No", inline=True)
        embed.add_field(name="Current VC", value=channel_name, inline=True)
        embed.add_field(name="Mode", value=state.mode.label, inline=True)
        embed.add_field(name="Remaining Time", value=remaining_str, inline=True)
        embed.add_field(name="Scheduled Time", value=scheduled_str, inline=True)
        embed.add_field(name="Session Started", value=session_started_str, inline=True)
        embed.add_field(
            name="Auto Reconnect",
            value="✅ Enabled" if state.auto_reconnect else "❌ Disabled",
            inline=True,
        )
        embed.add_field(
            name="Voice State",
            value=("Playing audio" if (connected and vc.is_playing()) else "Idle") if connected else "N/A",
            inline=True,
        )
        embed.add_field(name="Queue Status", value=queue_status, inline=True)

        await ctx.send(embed=embed)

    @vc.command(name="help", description="Show full help for voice presence commands.")
    async def vc_help(self, ctx: commands.Context) -> None:
        p = "/"
        embed = embeds.info_embed(
            "Voice Management — Commands",
            "Join, schedule, and manage the bot's voice channel presence.",
        )
        embed.add_field(
            name="Join & Stay",
            value=(
                f"`{p}vc stay` — join now, remain indefinitely, auto-reconnect if dropped\n"
                f"`{p}vc join duration:<duration>` — join now, leave automatically after the duration\n"
                f"Examples: `{p}vc join duration:30m` · `duration:2h` · `duration:1d` · `duration:45 minutes`"
            ),
            inline=False,
        )
        embed.add_field(
            name="Scheduling",
            value=(
                f"`{p}vc after <delay> for <duration>` — join after a delay\n"
                f"Example: `{p}vc after 2h for 30m` (slash: `/vc after delay:2h duration:30m`)\n\n"
                f"`{p}vc at <time> for <duration>` — join at a clock time (today or tomorrow)\n"
                f"Example: `{p}vc at 8:00PM for 2h` (slash: `/vc at time:8:00PM duration:2h`)"
            ),
            inline=False,
        )
        embed.add_field(
            name="Timer Control",
            value=(
                f"`{p}vc extend <duration>` — extend the active timer (e.g. `{p}vc extend 30m`)\n"
                f"`{p}vc reduce <duration>` — reduce the active timer (e.g. `{p}vc reduce 15m`)\n"
                f"`{p}vc cancel` — cancel the active timer or pending schedule"
            ),
            inline=False,
        )
        embed.add_field(
            name="Connection",
            value=(
                f"`{p}vc leave` — disconnect now, disable auto-reconnect\n"
                f"`{p}vc reconnect` — force an immediate reconnect attempt\n"
                f"`{p}vc status` — show full connection & session status"
            ),
            inline=False,
        )
        embed.set_footer(text="Restricted to Director/Admin/Developer/Moderator/Crew/Safehouse/Booster roles.")
        await ctx.send(embed=embed)

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CheckFailure):
            await ctx.send(embed=embeds.error_embed(
                "Permission denied", "You don't have one of the roles allowed to use voice commands."
            ))
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(embed=embeds.error_embed("Missing argument", str(error)))
            return
        logger.exception("[Voice] Unhandled command error in /vc: %s", error)
        await ctx.send(embed=embeds.error_embed("Unexpected error", "Something went wrong handling that command."))


async def setup(bot: commands.Bot) -> None:
    # Cog is actually added by bot.py with explicit config/state_manager
    # dependencies (see bot.py) — this function exists for discord.py's
    # extension-loading convention but bot.py uses direct instantiation
    # instead of load_extension, so it is not used in practice.
    raise NotImplementedError("VoiceManagementCog is wired up directly in bot.py")
