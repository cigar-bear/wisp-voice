"""
`/voice` — pick which TTS voice the bot speaks with: list · change ·
status · reset · help.

The selected voice is per-guild, in-memory only (same "no persistence"
design as the rest of this bot's state — a restart resets it back to the
configured default, en-US-GuyNeural / American male, unless TTS_VOICE is
set to something else). It's used for join/leave announcements and
`/speak test`. It does not change the live "/tts start" feature
(cogs/voice_tts.py), which intentionally cycles through its own pool of
Hindi/Bangla voices so simultaneous speakers stay distinguishable.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from utils import embeds
from utils.autocomplete import voice_key_autocomplete
from utils.permissions import has_voice_access
from utils.voice_catalog import VOICE_CATALOG, get_by_key, label_for_voice_id
from utils.voice_state import VoiceStateManager

logger = logging.getLogger("voice")


class VoiceSelectionCog(commands.Cog, name="VoiceSelection"):
    def __init__(self, bot: commands.Bot, config: Config, state_manager: VoiceStateManager):
        self.bot = bot
        self.config = config
        self.states = state_manager

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        member = ctx.author
        if not isinstance(member, discord.Member):
            return False
        return has_voice_access(member, self.config)

    def effective_voice_id(self, guild_id: int) -> str:
        """The voice id actually used for announcements / /speak test in
        this guild: the member-selected override if one is set, otherwise
        the configured default."""
        selection = self.states.get_voice_selection(guild_id)
        return selection.voice_id or self.config.tts_voice

    # ------------------------------------------------------------------ #
    # Commands
    # ------------------------------------------------------------------ #

    @commands.hybrid_group(
        name="voice",
        invoke_without_command=True,
        description="Show or change which voice the bot speaks with.",
    )
    async def voice(self, ctx: commands.Context) -> None:
        # Same caveat as VoiceManagementCog.vc: bare "/voice" can't be
        # invoked via Discord's slash UI and text commands are disabled
        # bot-wide, so this body only runs via a (disabled) text
        # invocation. No functionality is lost — it's identical to the
        # real slash subcommand `/voice status` below.
        if ctx.invoked_subcommand is not None:
            return
        await self._send_status(ctx)

    @voice.command(name="list", description="See every available voice.")
    async def voice_list(self, ctx: commands.Context) -> None:
        p = "/"
        lines = [f"`{opt.key}` — {opt.label}" for opt in VOICE_CATALOG]
        embed = embeds.info_embed(
            "Available voices",
            "\n".join(lines) + f"\n\nRun `{p}voice change <key>` (slash version: `/voice change`) to switch.",
        )
        await ctx.send(embed=embed)

    @voice.command(name="change", description="Switch which voice the bot speaks with.")
    @app_commands.describe(key="Which voice to switch to — start typing to see suggestions")
    @app_commands.autocomplete(key=voice_key_autocomplete)
    async def voice_change(self, ctx: commands.Context, key: str | None = None) -> None:
        p = "/"
        if not key:
            await ctx.send(embed=embeds.error_embed(
                "Missing voice", f"Usage: `{p}voice change <key>` — run `{p}voice list` (or `/voice list`) to see options."
            ))
            return

        option = get_by_key(key)
        if option is None:
            await ctx.send(embed=embeds.error_embed(
                "Unknown voice", f"No voice matches `{key}`. Run `{p}voice list` to see valid keys."
            ))
            return

        selection = self.states.get_voice_selection(ctx.guild.id)
        selection.voice_id = option.voice_id
        await ctx.send(embed=embeds.success_embed(
            "Voice updated",
            f"This server will now speak with **{option.label}**.\n"
            f"Try it with `{p}speak test` (bot must be in a voice channel).",
        ))

    @voice.command(name="reset", description="Reset back to the default voice.")
    async def voice_reset(self, ctx: commands.Context) -> None:
        selection = self.states.get_voice_selection(ctx.guild.id)
        selection.voice_id = None
        await ctx.send(embed=embeds.success_embed(
            "Voice reset",
            f"Back to the default voice: **{label_for_voice_id(self.config.tts_voice)}**.",
        ))

    @voice.command(name="status", description="Show the current voice.")
    async def voice_status(self, ctx: commands.Context) -> None:
        await self._send_status(ctx)

    async def _send_status(self, ctx: commands.Context) -> None:
        p = "/"
        selection = self.states.get_voice_selection(ctx.guild.id)
        current_id = self.effective_voice_id(ctx.guild.id)
        embed = embeds.info_embed(f"Current voice — {ctx.guild.name}")
        embed.add_field(name="Voice", value=label_for_voice_id(current_id), inline=False)
        embed.add_field(
            name="Source",
            value="Set with `/voice change`" if selection.voice_id else "Server default",
            inline=False,
        )
        embed.add_field(
            name="Change it",
            value=f"`{p}voice list` — see all voices\n`{p}voice change <key>` — switch\n`{p}voice reset` — back to default",
            inline=False,
        )
        await ctx.send(embed=embed)

    @voice.command(name="help", description="Show full help for voice selection.")
    async def voice_help(self, ctx: commands.Context) -> None:
        p = "/"
        embed = embeds.info_embed(
            "Voice Selection — Commands",
            "Choose which TTS voice announcements and `/speak test` use in this server.",
        )
        embed.add_field(
            name="Commands",
            value=(
                f"`{p}voice` / `{p}voice status` — show the current voice\n"
                f"`{p}voice list` — see all available voices\n"
                f"`{p}voice change <key>` — switch voices, e.g. `{p}voice change hindi-male`\n"
                f"`{p}voice reset` — go back to the default (American male voice)"
            ),
            inline=False,
        )
        embed.add_field(
            name="Note",
            value=(
                "This only changes announcements/`/speak test`. Live `/tts start` sessions "
                "keep using their own Hindi/Bangla voice pool so simultaneous speakers stay "
                "easy to tell apart."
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
        logger.exception("[Voice] Unhandled command error in /voice: %s", error)
        await ctx.send(embed=embeds.error_embed("Unexpected error", "Something went wrong handling that command."))
