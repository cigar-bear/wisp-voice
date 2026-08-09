"""
Voice join/leave announcements: /speak toggle/on/off/join/leave/both/
test/status/help.

When enabled, announces "{DisplayName} joined the voice channel." and
"{DisplayName} left the voice channel." for real (non-bot, non-self)
members entering/leaving whichever channel the bot is currently connected
to. Mute, deafen, streaming, and camera-only changes are explicitly
ignored — only channel membership transitions trigger an announcement.
"""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

from config import Config
from utils import embeds
from utils.announcement_queue import AnnouncementQueueManager
from utils.permissions import has_voice_access
from utils.text_sanitize import sanitize_display_name
from utils.tts_manager import TTSManager
from utils.voice_state import VoiceStateManager

logger = logging.getLogger("announcements")


class VoiceAnnouncementsCog(commands.Cog, name="VoiceAnnouncements"):
    def __init__(
        self,
        bot: commands.Bot,
        config: Config,
        state_manager: VoiceStateManager,
        tts_manager: TTSManager | None = None,
        queue_manager: AnnouncementQueueManager | None = None,
    ):
        # tts_manager/queue_manager are optional so this cog still works
        # standalone (e.g. copied into another project per this project's
        # README instructions). When wired up alongside VoiceFunCog in
        # bot.py, both cogs are given the *same* queue_manager so join/leave
        # announcements and funny sounds never play over each other.
        self.bot = bot
        self.config = config
        self.states = state_manager
        self.tts = tts_manager or TTSManager(
            voice=config.tts_voice, rate=config.tts_rate, volume=config.tts_volume, pitch=config.tts_pitch
        )
        self.queues = queue_manager or AnnouncementQueueManager(self.tts)

    def cog_unload(self) -> None:
        self.queues.stop_all()

    async def cog_check(self, ctx: commands.Context) -> bool:
        """Access is restricted to members holding one of the configured
        allowed roles, matching /vc's gating (see utils/permissions.py)."""
        if ctx.guild is None:
            return False
        member = ctx.author
        if not isinstance(member, discord.Member):
            return False
        return has_voice_access(member, self.config)

    def describe_queue(self, guild_id: int) -> str:
        queue = self.queues.get_or_create(guild_id, lambda: self._get_voice_client(guild_id))
        if queue.is_playing:
            return f"Playing (+{queue.pending_count} queued)" if queue.pending_count else "Playing"
        if queue.pending_count:
            return f"{queue.pending_count} queued"
        return "Idle"

    def _get_voice_client(self, guild_id: int):
        guild = self.bot.get_guild(guild_id)
        return guild.voice_client if guild else None

    # ------------------------------------------------------------------ #
    # Announcement trigger
    # ------------------------------------------------------------------ #

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        if member.id == self.bot.user.id:
            return

        guild = member.guild
        vc = guild.voice_client
        if vc is None or not vc.is_connected():
            return
        bot_channel_id = vc.channel.id

        settings = self.states.get_announcement_settings(guild.id)
        if not settings.enabled:
            return

        before_id = before.channel.id if before.channel else None
        after_id = after.channel.id if after.channel else None

        # Only react to actual channel membership changes relative to the
        # bot's channel — mute/deafen/streaming/camera-only updates leave
        # before_id == after_id and are correctly ignored by this check.
        joined_bot_channel = after_id == bot_channel_id and before_id != bot_channel_id
        left_bot_channel = before_id == bot_channel_id and after_id != bot_channel_id

        if joined_bot_channel and settings.announce_join:
            await self._announce(guild, f"{sanitize_display_name(member.display_name)} joined the voice channel.")
        elif left_bot_channel and settings.announce_leave:
            await self._announce(guild, f"{sanitize_display_name(member.display_name)} left the voice channel.")

    async def _announce(self, guild: discord.Guild, text: str) -> None:
        queue = self.queues.get_or_create(guild.id, lambda: self._get_voice_client(guild.id))
        selection = self.states.get_voice_selection(guild.id)
        await queue.enqueue(text, voice=selection.voice_id)  # None -> TTSManager's configured default

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #

    @commands.hybrid_group(
        name="speak",
        invoke_without_command=True,
        # Discord's slash-command API has no concept of "invoking a group
        # with no subcommand" — a bare "/speak" literally cannot be sent.
        # `fallback` publishes this group's own callback as an actual
        # slash subcommand ("/speak toggle") so the toggle behavior is
        # reachable from the slash UI, not just from a (disabled) text
        # command.
        fallback="toggle",
        description="Toggle voice join/leave announcements.",
    )
    async def speak(self, ctx: commands.Context) -> None:
        if ctx.invoked_subcommand is not None:
            return
        settings = self.states.get_announcement_settings(ctx.guild.id)
        settings.enabled = not settings.enabled
        state_word = "enabled" if settings.enabled else "disabled"
        await ctx.send(embed=embeds.success_embed("Announcements toggled", f"Voice announcements are now **{state_word}**."))

    @speak.command(name="on", description="Turn announcements on.")
    async def speak_on(self, ctx: commands.Context) -> None:
        settings = self.states.get_announcement_settings(ctx.guild.id)
        settings.enabled = True
        await ctx.send(embed=embeds.success_embed("Announcements enabled", "Voice join/leave announcements are on."))

    @speak.command(name="off", description="Turn announcements off.")
    async def speak_off(self, ctx: commands.Context) -> None:
        settings = self.states.get_announcement_settings(ctx.guild.id)
        settings.enabled = False
        await ctx.send(embed=embeds.success_embed("Announcements disabled", "Voice join/leave announcements are off."))

    @speak.command(name="join", description="Announce joins only.")
    async def speak_join(self, ctx: commands.Context) -> None:
        settings = self.states.get_announcement_settings(ctx.guild.id)
        settings.enabled = True
        settings.announce_join = True
        settings.announce_leave = False
        await ctx.send(embed=embeds.success_embed("Announcing joins only", "Only join announcements will play."))

    @speak.command(name="leave", description="Announce leaves only.")
    async def speak_leave(self, ctx: commands.Context) -> None:
        settings = self.states.get_announcement_settings(ctx.guild.id)
        settings.enabled = True
        settings.announce_join = False
        settings.announce_leave = True
        await ctx.send(embed=embeds.success_embed("Announcing leaves only", "Only leave announcements will play."))

    @speak.command(name="both", description="Announce both joins and leaves.")
    async def speak_both(self, ctx: commands.Context) -> None:
        settings = self.states.get_announcement_settings(ctx.guild.id)
        settings.enabled = True
        settings.announce_join = True
        settings.announce_leave = True
        await ctx.send(embed=embeds.success_embed("Announcing joins and leaves", "Both join and leave announcements will play."))

    @speak.command(name="test", description="Play a test announcement in the current voice channel.")
    async def speak_test(self, ctx: commands.Context) -> None:
        vc = ctx.guild.voice_client
        if vc is None or not vc.is_connected():
            p = "/"
            await ctx.send(embed=embeds.error_embed("Not connected", f"I need to be in a voice channel to play a test announcement. Try `{p}vc stay` first."))
            return
        await self._announce(ctx.guild, "This is a test announcement.")
        await ctx.send(embed=embeds.success_embed("Test queued", "A test announcement has been queued."))

    @speak.command(name="status", description="Show current announcement settings.")
    async def speak_status(self, ctx: commands.Context) -> None:
        settings = self.states.get_announcement_settings(ctx.guild.id)
        embed = embeds.info_embed(f"Announcement Settings — {ctx.guild.name}")
        embed.add_field(name="Enabled", value="✅ Yes" if settings.enabled else "❌ No", inline=True)
        embed.add_field(name="Announce Joins", value="✅ Yes" if settings.announce_join else "❌ No", inline=True)
        embed.add_field(name="Announce Leaves", value="✅ Yes" if settings.announce_leave else "❌ No", inline=True)
        embed.add_field(name="Queue", value=self.describe_queue(ctx.guild.id), inline=True)
        await ctx.send(embed=embed)

    @speak.command(name="help", description="Show full help for voice announcements.")
    async def speak_help(self, ctx: commands.Context) -> None:
        p = "/"
        embed = embeds.info_embed(
            "Voice Announcements — Commands",
            "Announce members joining/leaving the bot's voice channel.",
        )
        embed.add_field(
            name="Toggle",
            value=(
                f"`{p}speak toggle` — flip announcements on/off\n"
                f"`{p}speak on` · `{p}speak off` — set explicitly"
            ),
            inline=False,
        )
        embed.add_field(
            name="What Gets Announced",
            value=(
                f"`{p}speak join` — joins only\n"
                f"`{p}speak leave` — leaves only\n"
                f"`{p}speak both` — joins and leaves"
            ),
            inline=False,
        )
        embed.add_field(
            name="Status & Testing",
            value=(
                f"`{p}speak test` — play a test announcement in the current VC\n"
                f"`{p}speak status` — show current announcement settings"
            ),
            inline=False,
        )
        embed.set_footer(text="Restricted to Director/Admin/Developer/Moderator/Crew/Safehouse/Booster roles.")
        await ctx.send(embed=embed)

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CheckFailure):
            await ctx.send(embed=embeds.error_embed("Permission denied", "You don't have one of the roles allowed to use announcement commands."))
            return
        logger.exception("[Voice] Unhandled command error in /speak: %s", error)
        await ctx.send(embed=embeds.error_embed("Unexpected error", "Something went wrong handling that command."))
