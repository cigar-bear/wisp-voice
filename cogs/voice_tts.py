"""
Live chat-to-voice relay: `/tts start` / `/tts stop` /
`/tts status` / `/tts help`.

Once a member runs `/tts start` in a text channel, everything *they*
type in that same channel afterwards is spoken in the bot's voice channel
automatically — no command needed per message. Only that member is
affected; everyone else keeps using `/speak`/`/fun` as before.

If more than one member has live TTS active at once (in the same guild or
different ones), each is assigned a distinct voice from a small pool
covering English, Hindi, Bangla, Spanish, and Arabic, so they're easy to
tell apart — the first speaker always gets the English (US, male) default.
Every spoken message is prefixed with "<name> said, ..." so it's always
clear who's talking.

Shares the same per-guild AnnouncementQueueManager as
VoiceAnnouncementsCog/VoiceFunCog (passed in from bot.py), so live TTS
lines are strictly serialized alongside join/leave announcements and funny
sounds — nothing ever talks over anything else.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import discord
from discord.ext import commands

from config import Config
from utils import embeds
from utils.announcement_queue import AnnouncementQueueManager
from utils.permissions import has_voice_access
from utils.text_sanitize import sanitize_display_name, sanitize_message_for_speech
from utils.tts_manager import TTSManager
from utils.voice_state import VoiceStateManager

logger = logging.getLogger("announcements")

# A pool of neural voices used to tell simultaneous live-TTS speakers
# apart, one per this server's language, in priority order: English
# (default — the first speaker always gets this one), Hindi, Bangla,
# Spanish, Arabic. Additional simultaneous speakers beyond 5 fall back to
# round-robin (see _assign_voice below).
VOICE_POOL: tuple[tuple[str, str], ...] = (
    ("en-US-GuyNeural", "English (US) — Guy, Male [default]"),
    ("hi-IN-MadhurNeural", "Hindi (India) — Madhur, Male"),
    ("bn-BD-PradeepNeural", "Bangla (Bangladesh) — Pradeep, Male"),
    ("es-ES-AlvaroNeural", "Spanish (Spain) — Alvaro, Male"),
    ("ar-SA-HamedNeural", "Arabic (Saudi Arabia) — Hamed, Male"),
)
_VOICE_LABELS = dict(VOICE_POOL)


def _voice_label(voice_id: str) -> str:
    return _VOICE_LABELS.get(voice_id, voice_id)


@dataclass
class LiveTTSSession:
    text_channel_id: int
    voice: str


class VoiceTTSCog(commands.Cog, name="VoiceTTS"):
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
        # guild_id -> {user_id: LiveTTSSession}. In-memory only, per this
        # project's "no persistence" design — a restart clears all active
        # live-TTS sessions, same as every other piece of state here.
        self._sessions: dict[int, dict[int, LiveTTSSession]] = {}

    def cog_unload(self) -> None:
        self.queues.stop_all()

    async def cog_check(self, ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        member = ctx.author
        if not isinstance(member, discord.Member):
            return False
        return has_voice_access(member, self.config)

    def _get_voice_client(self, guild_id: int):
        guild = self.bot.get_guild(guild_id)
        return guild.voice_client if guild else None

    def _assign_voice(self, guild_id: int) -> str:
        used = {s.voice for s in self._sessions.get(guild_id, {}).values()}
        for voice_id, _label in VOICE_POOL:
            if voice_id not in used:
                return voice_id
        # More concurrent speakers than pool entries (unlikely) — fall back
        # to a deterministic round robin rather than refusing to assign.
        idx = len(self._sessions.get(guild_id, {})) % len(VOICE_POOL)
        return VOICE_POOL[idx][0]

    # ------------------------------------------------------------------ #
    # Live relay
    # ------------------------------------------------------------------ #

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return

        sessions = self._sessions.get(message.guild.id)
        if not sessions:
            return
        session = sessions.get(message.author.id)
        if session is None or session.text_channel_id != message.channel.id:
            return

        vc = message.guild.voice_client
        if vc is None or not vc.is_connected():
            return  # bot not currently connected; session stays active for when it is

        spoken = sanitize_message_for_speech(message)
        if not spoken:
            return

        name = sanitize_display_name(message.author.display_name)
        phrase = f"{name} said, {spoken}"

        queue = self.queues.get_or_create(message.guild.id, lambda: self._get_voice_client(message.guild.id))
        await queue.enqueue(phrase, voice=session.voice)

    # ------------------------------------------------------------------ #
    # /tts — configuration
    # ------------------------------------------------------------------ #

    @commands.hybrid_group(
        name="tts", invoke_without_command=True, description="Live chat-to-voice: type it, hear it."
    )
    async def tts(self, ctx: commands.Context) -> None:
        # Same caveat as VoiceManagementCog.vc: bare "/tts" can't be
        # invoked via Discord's slash UI and text commands are disabled
        # bot-wide, so this body only runs via a (disabled) text
        # invocation. No functionality is lost — it's identical to the
        # real slash subcommand `/tts status` below.
        if ctx.invoked_subcommand is not None:
            return
        await self._send_status(ctx)

    @tts.command(name="start", description="Speak everything you type in this channel, automatically.")
    async def tts_start(self, ctx: commands.Context) -> None:
        p = "/"
        guild = ctx.guild
        member = ctx.author
        sessions = self._sessions.setdefault(guild.id, {})

        existing = sessions.get(member.id)
        if existing is not None:
            channel = guild.get_channel(existing.text_channel_id)
            where = channel.mention if channel else "another channel"
            await ctx.send(embed=embeds.info_embed(
                "Already active",
                f"Live TTS is already on for you in {where}. Run `{p}tts stop` to turn it off.",
            ))
            return

        vc = guild.voice_client
        if vc is None or not vc.is_connected():
            voice_state = member.voice
            if voice_state is None or voice_state.channel is None:
                await ctx.send(embed=embeds.error_embed(
                    "Not in a voice channel",
                    f"Join a voice channel first, or get the bot into one with `{p}vc stay`, "
                    f"then run `{p}tts start` again.",
                ))
                return

            vm_cog = self.bot.get_cog("VoiceManagement")
            if vm_cog is None:
                await ctx.send(embed=embeds.error_embed(
                    "Unavailable", "The voice connection manager isn't loaded."
                ))
                return

            try:
                await vm_cog.connect(guild, voice_state.channel)
            except Exception as exc:  # noqa: BLE001 - surface any connect failure to the user
                await ctx.send(embed=embeds.error_embed("Couldn't join voice", str(exc)))
                return

        voice_id = self._assign_voice(guild.id)
        sessions[member.id] = LiveTTSSession(text_channel_id=ctx.channel.id, voice=voice_id)

        await ctx.send(embed=embeds.success_embed(
            "Live TTS activated",
            f"Everything you type in {ctx.channel.mention} will now be spoken in the voice "
            f"channel automatically — no command needed.\n"
            f"Your voice: **{_voice_label(voice_id)}**\n"
            f"Run `{p}tts stop` when you're done.",
        ))

    @tts.command(name="stop", description="Turn off live chat-to-voice for you.")
    async def tts_stop(self, ctx: commands.Context) -> None:
        sessions = self._sessions.get(ctx.guild.id, {})
        if ctx.author.id not in sessions:
            await ctx.send(embed=embeds.info_embed("Not active", "Live TTS wasn't on for you."))
            return
        del sessions[ctx.author.id]
        await ctx.send(embed=embeds.success_embed(
            "Live TTS stopped", "You're back to needing commands as usual."
        ))

    @tts.command(name="status", description="See who has live TTS active and their assigned voice.")
    async def tts_status(self, ctx: commands.Context) -> None:
        await self._send_status(ctx)

    async def _send_status(self, ctx: commands.Context) -> None:
        p = "/"
        sessions = self._sessions.get(ctx.guild.id, {})
        embed = embeds.info_embed(f"Live TTS — {ctx.guild.name}")

        if not sessions:
            embed.description = f"No one has live TTS on right now. Run `{p}tts start` to begin."
        else:
            lines = []
            for user_id, session in sessions.items():
                member = ctx.guild.get_member(user_id)
                who = member.mention if member else f"<@{user_id}>"
                channel = ctx.guild.get_channel(session.text_channel_id)
                where = channel.mention if channel else "unknown channel"
                lines.append(f"{who} in {where} — **{_voice_label(session.voice)}**")
            embed.add_field(name="Active", value="\n".join(lines), inline=False)

        await ctx.send(embed=embed)

    @tts.command(name="help", description="Show full help for live chat-to-voice.")
    async def tts_help(self, ctx: commands.Context) -> None:
        p = "/"
        embed = embeds.info_embed(
            "Live TTS — Commands",
            "Turn your own chat messages into live voice-channel speech, no command "
            "needed per message.",
        )
        embed.add_field(
            name="Setup",
            value=(
                f"`{p}tts start` — activate for you, in this channel\n"
                f"`{p}tts stop` — deactivate for you\n"
                f"`{p}tts status` — see who's active and their assigned voice"
            ),
            inline=False,
        )
        embed.add_field(
            name="How it works",
            value=(
                "Once active, every message you send in that channel is spoken as "
                "\"**Name** said, *your message*\" — slash commands you run (like "
                f"`{p}tts stop`) never show up as chat messages, so they're never spoken. "
                "If more than one person is active at once, each gets a distinct voice "
                "(English, Hindi, Bangla, Spanish, or Arabic — the "
                "first speaker always gets English) so it's easy to tell who's talking."
            ),
            inline=False,
        )
        embed.set_footer(text="Restricted to Director/Admin/Developer/Moderator/Crew/Safehouse/Booster roles.")
        await ctx.send(embed=embed)

    async def cog_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CheckFailure):
            await ctx.send(embed=embeds.error_embed(
                "Permission denied", "You don't have one of the roles allowed to use live TTS."
            ))
            return
        logger.exception("[TTS] Unhandled command error: %s", error)
        await ctx.send(embed=embeds.error_embed("Unexpected error", "Something went wrong handling that command."))
