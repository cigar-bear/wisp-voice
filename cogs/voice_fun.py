"""
Funny join/leave sound effects: /fun list (list the catalog) and /fun
joining-sound/leaving-sound/both/stop/status/help (configure it).

When enabled for a guild, a real (non-bot, non-self) member joining or
leaving the bot's current voice channel triggers the bot to speak that
member's display name via TTS, then immediately play the configured funny
sound clip.

This shares the same per-guild AnnouncementQueueManager instance as
VoiceAnnouncementsCog (passed in from bot.py) so that regular join/leave
announcements and funny sounds are strictly serialized through one
playback queue per guild and never talk over each other, even if both
features are enabled at once.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import embeds
from utils.announcement_queue import AnnouncementQueueManager
from utils.autocomplete import fun_sound_autocomplete
from utils.fun_sounds import FUN_SOUNDS, FunSound, resolve_sound, sound_path
from utils.permissions import has_voice_access
from utils.text_sanitize import sanitize_display_name
from utils.tts_manager import TTSManager
from utils.voice_state import VoiceStateManager

# Reuses the "announcements" log stream since these are the same kind of
# playback event, just triggered by a different feature.
logger = logging.getLogger("announcements")


class VoiceFunCog(commands.Cog, name="VoiceFun"):
    def __init__(
        self,
        bot: commands.Bot,
        config: Config,
        state_manager: VoiceStateManager,
        tts_manager: TTSManager | None = None,
        queue_manager: AnnouncementQueueManager | None = None,
    ):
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
        allowed roles, matching /vc's and /speak's gating."""
        if ctx.guild is None:
            return False
        member = ctx.author
        if not isinstance(member, discord.Member):
            return False
        return has_voice_access(member, self.config)

    def _get_voice_client(self, guild_id: int):
        guild = self.bot.get_guild(guild_id)
        return guild.voice_client if guild else None

    # ------------------------------------------------------------------ #
    # Trigger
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

        settings = self.states.get_fun_sound_settings(guild.id)
        if not settings.enabled_join and not settings.enabled_leave:
            return

        before_id = before.channel.id if before.channel else None
        after_id = after.channel.id if after.channel else None

        # Only react to actual channel membership changes relative to the
        # bot's channel — mute/deafen/streaming/camera-only updates leave
        # before_id == after_id and are correctly ignored by this check.
        joined_bot_channel = after_id == bot_channel_id and before_id != bot_channel_id
        left_bot_channel = before_id == bot_channel_id and after_id != bot_channel_id

        if joined_bot_channel and settings.enabled_join and settings.join_sound_key:
            await self._play_fun(guild, member, settings.join_sound_key)
        elif left_bot_channel and settings.enabled_leave and settings.leave_sound_key:
            await self._play_fun(guild, member, settings.leave_sound_key)

    async def _play_fun(self, guild: discord.Guild, member: discord.Member, sound_key: str) -> None:
        sound = resolve_sound(sound_key)
        if sound is None:
            # Shouldn't normally happen (keys are only ever set via
            # resolve_sound in the commands below), but guard defensively
            # in case the catalog changes between a setting being saved
            # and it being used.
            logger.warning("[Fun] Configured sound key %r no longer resolves, skipping", sound_key)
            return
        name = sanitize_display_name(member.display_name)
        queue = self.queues.get_or_create(guild.id, lambda: self._get_voice_client(guild.id))
        await queue.enqueue(name, sound_path=sound_path(sound))

    # ------------------------------------------------------------------ #
    # /fun — configuration
    # ------------------------------------------------------------------ #

    @commands.hybrid_group(
        name="fun", invoke_without_command=True, description="Configure funny join/leave sounds."
    )
    async def fun(self, ctx: commands.Context) -> None:
        # Same caveat as VoiceManagementCog.vc: bare "/fun" can't be
        # invoked via Discord's slash UI (no `fallback=` set) and text
        # commands are disabled bot-wide, so this body only runs via a
        # (disabled) text invocation. No functionality is lost though —
        # it does the exact same thing as the real slash subcommand
        # `/fun status` below.
        if ctx.invoked_subcommand is not None:
            return
        await self._send_status(ctx)

    @fun.command(name="list", description="See the list of available funny join/leave sounds.")
    async def fun_list(self, ctx: commands.Context) -> None:
        p = "/"
        embed = embeds.info_embed(
            "🎉 Funny Sounds",
            f"Set one with `{p}fun joining-sound <sound>`, `{p}fun leaving-sound <sound>`, or "
            f"`{p}fun both <sound>` — use the number or name shown below.",
        )
        lines = [f"**{i + 1}.** `{s.key}` — {s.label}" for i, s in enumerate(FUN_SOUNDS)]
        embed.add_field(name="Available Sounds", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Example: {p}fun both {FUN_SOUNDS[0].key}")
        await ctx.send(embed=embed)

    def _resolve_or_error(self, name: str) -> tuple[FunSound | None, discord.Embed | None]:
        sound = resolve_sound(name)
        if sound is None:
            p = "/"
            return None, embeds.error_embed(
                "Unknown sound",
                f"No funny sound matches `{name}`. Run `{p}fun list` to see the list.",
            )
        return sound, None

    @fun.command(name="joining-sound", description="Play a sound when someone joins the voice channel.")
    @app_commands.describe(sound="Which sound to play — start typing for suggestions")
    @app_commands.autocomplete(sound=fun_sound_autocomplete)
    async def fun_joining_sound(self, ctx: commands.Context, *, sound: str) -> None:
        resolved, err = self._resolve_or_error(sound)
        if err is not None:
            await ctx.send(embed=err)
            return
        settings = self.states.get_fun_sound_settings(ctx.guild.id)
        settings.join_sound_key = resolved.key
        settings.enabled_join = True
        await ctx.send(embed=embeds.success_embed(
            "Join sound set",
            f"**{resolved.label}** will play (after the bot says the member's name) when someone joins.",
        ))

    @fun.command(name="leaving-sound", description="Play a sound when someone leaves the voice channel.")
    @app_commands.describe(sound="Which sound to play — start typing for suggestions")
    @app_commands.autocomplete(sound=fun_sound_autocomplete)
    async def fun_leaving_sound(self, ctx: commands.Context, *, sound: str) -> None:
        resolved, err = self._resolve_or_error(sound)
        if err is not None:
            await ctx.send(embed=err)
            return
        settings = self.states.get_fun_sound_settings(ctx.guild.id)
        settings.leave_sound_key = resolved.key
        settings.enabled_leave = True
        await ctx.send(embed=embeds.success_embed(
            "Leave sound set",
            f"**{resolved.label}** will play (after the bot says the member's name) when someone leaves.",
        ))

    @fun.command(name="both", description="Play a sound on both join and leave.")
    @app_commands.describe(sound="Which sound to play — start typing for suggestions")
    @app_commands.autocomplete(sound=fun_sound_autocomplete)
    async def fun_both(self, ctx: commands.Context, *, sound: str) -> None:
        resolved, err = self._resolve_or_error(sound)
        if err is not None:
            await ctx.send(embed=err)
            return
        settings = self.states.get_fun_sound_settings(ctx.guild.id)
        settings.join_sound_key = resolved.key
        settings.leave_sound_key = resolved.key
        settings.enabled_join = True
        settings.enabled_leave = True
        await ctx.send(embed=embeds.success_embed(
            "Join & leave sound set",
            f"**{resolved.label}** will play for both joins and leaves.",
        ))

    @fun.command(name="stop", description="Turn off funny join/leave sounds.")
    async def fun_stop(self, ctx: commands.Context) -> None:
        settings = self.states.get_fun_sound_settings(ctx.guild.id)
        settings.enabled_join = False
        settings.enabled_leave = False
        settings.join_sound_key = None
        settings.leave_sound_key = None
        await ctx.send(embed=embeds.success_embed(
            "Funny sounds stopped", "Join/leave funny sounds are now off."
        ))

    @fun.command(name="status", description="Show the current funny-sound setup.")
    async def fun_status(self, ctx: commands.Context) -> None:
        await self._send_status(ctx)

    async def _send_status(self, ctx: commands.Context) -> None:
        settings = self.states.get_fun_sound_settings(ctx.guild.id)
        join_sound = resolve_sound(settings.join_sound_key) if settings.join_sound_key else None
        leave_sound = resolve_sound(settings.leave_sound_key) if settings.leave_sound_key else None

        embed = embeds.info_embed(f"Funny Sound Settings — {ctx.guild.name}")
        embed.add_field(
            name="Join Sound",
            value=(f"✅ {join_sound.label}" if settings.enabled_join and join_sound else "❌ Off"),
            inline=True,
        )
        embed.add_field(
            name="Leave Sound",
            value=(f"✅ {leave_sound.label}" if settings.enabled_leave and leave_sound else "❌ Off"),
            inline=True,
        )
        await ctx.send(embed=embed)

    @fun.command(name="help", description="Show full help for funny sounds.")
    async def fun_help(self, ctx: commands.Context) -> None:
        p = "/"
        embed = embeds.info_embed(
            "Funny Sounds — Commands", f"See the sound list with `{p}fun list`."
        )
        embed.add_field(
            name="Setup",
            value=(
                f"`{p}fun joining-sound <sound>` — play on join\n"
                f"`{p}fun leaving-sound <sound>` — play on leave\n"
                f"`{p}fun both <sound>` — play on both\n"
                f"`{p}fun stop` — turn it off\n"
                f"Use the sound's name or number, e.g. `{p}fun both {FUN_SOUNDS[0].key}`. "
                f"(Slash version autocompletes the `sound:` option for you.)"
            ),
            inline=False,
        )
        embed.add_field(name="Status", value=f"`{p}fun status` — show current setup", inline=False)
        embed.set_footer(text="Restricted to Director/Admin/Developer/Moderator/Crew/Safehouse/Booster roles.")
        await ctx.send(embed=embed)

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CheckFailure):
            await ctx.send(embed=embeds.error_embed(
                "Permission denied", "You don't have one of the roles allowed to use fun sound commands."
            ))
            return
        if isinstance(error, commands.MissingRequiredArgument):
            p = "/"
            await ctx.send(embed=embeds.error_embed(
                "Missing sound name",
                f"Usage example: `{p}fun both {FUN_SOUNDS[0].key}`. Run `{p}fun list` to see options.",
            ))
            return
        logger.exception("[Fun] Unhandled command error: %s", error)
        await ctx.send(embed=embeds.error_embed("Unexpected error", "Something went wrong handling that command."))
