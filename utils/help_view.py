"""
The `/wisp help` panel.

Note: `/wisp help` (alongside owner-only `/wisp sync`) is a general index,
not a feature — it lives under its own top-level `/wisp` group precisely
because `/vc` and `/voice` each already have their own feature-scoped
`help` subcommand. Every voice feature is its own top-level slash command
group — `/vc` (connection), `/speak` (announcements), `/fun` (funny
sounds), `/tts` (live chat-to-voice), and `/voice` (voice selection) —
they are siblings, not nested under one another.

Goal: someone with zero context should be able to open this once and
immediately understand (a) what the bot does, (b) how to use its slash
commands, and (c) where to go for any specific feature — without needing
to read a wall of text up front.

Implementation: a single embed with a dropdown (discord.ui.Select). Picking
a category swaps the embed in place to that category's full command
reference.
"""

from __future__ import annotations

import discord

from utils import embeds

_FOOTER = "Restricted to Director/Admin/Developer/Moderator/Crew/Safehouse/Booster roles."


def _overview_embed(prefix: str) -> discord.Embed:
    embed = embeds.info_embed(
        "🎙️ Voice Bot — Commands",
        (
            f"Slash-command-only — type `{prefix}` in Discord and every command shows "
            f"up with inline descriptions and live autocomplete. Use the dropdown below "
            f"to jump to a category's full write-up with extra detail."
        ),
    )
    embed.add_field(
        name="🔊 Voice Presence — `/vc`",
        value=(
            f"`{prefix}vc stay` — join & stay indefinitely, auto-reconnects if dropped\n"
            f"`{prefix}vc join duration:` — join now, auto-leave after, e.g. `30m` · `2h` · `1d`\n"
            f"`{prefix}vc after delay: duration:` — join after a delay, e.g. delay `2h`, duration `30m`\n"
            f"`{prefix}vc at time: duration:` — join at a clock time, e.g. time `8:00PM`, duration `2h`\n"
            f"`{prefix}vc extend` / `{prefix}vc reduce` — adjust the active timer\n"
            f"`{prefix}vc cancel` — cancel the active timer or pending schedule\n"
            f"`{prefix}vc leave` — disconnect, disable auto-reconnect\n"
            f"`{prefix}vc reconnect` — force an immediate reconnect attempt\n"
            f"`{prefix}vc status` — full connection & session status"
        ),
        inline=False,
    )
    embed.add_field(
        name="📢 Join/Leave Announcements — `/speak`",
        value=(
            f"`{prefix}speak toggle` — flip announcements on/off\n"
            f"`{prefix}speak on` / `{prefix}speak off` — set explicitly\n"
            f"`{prefix}speak join` / `{prefix}speak leave` / `{prefix}speak both` — choose what's announced\n"
            f"`{prefix}speak test` — play a test announcement\n"
            f"`{prefix}speak status` — show current settings"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎉 Funny Sounds — `/fun`",
        value=(
            f"`{prefix}fun list` — list every available sound\n"
            f"`{prefix}fun joining-sound sound:` — play on join\n"
            f"`{prefix}fun leaving-sound sound:` — play on leave\n"
            f"`{prefix}fun both sound:` — play on both\n"
            f"`{prefix}fun stop` — turn it off\n"
            f"`{prefix}fun status` — show current setup"
        ),
        inline=False,
    )
    embed.add_field(
        name="🗣️ Live Chat-to-Voice — `/tts`",
        value=(
            f"`{prefix}tts start` — speak everything you type in this channel, automatically\n"
            f"`{prefix}tts stop` — turn it off for you\n"
            f"`{prefix}tts status` — see who's active and their assigned voice"
        ),
        inline=False,
    )
    embed.add_field(
        name="🌐 Voice Selection — `/voice`",
        value=(
            f"`{prefix}voice status` — show the current voice\n"
            f"`{prefix}voice list` — see every voice (English, Hindi, Bangla, Spanish, Arabic)\n"
            f"`{prefix}voice change key:` — switch, e.g. `hindi-male`\n"
            f"`{prefix}voice reset` — back to the default (English US male)"
        ),
        inline=False,
    )
    embed.add_field(
        name="ℹ️ More detail",
        value=(
            f"`{prefix}vc help` · `{prefix}speak help` · `{prefix}fun help` · "
            f"`{prefix}tts help` · `{prefix}voice help` — deep-dive per feature"
        ),
        inline=False,
    )
    embed.set_footer(text=_FOOTER)
    return embed


def _vc_embed(prefix: str) -> discord.Embed:
    embed = embeds.info_embed(
        "🔊 Voice Presence",
        "Join, schedule, and manage my voice channel presence.",
    )
    embed.add_field(
        name="Join & stay",
        value=(
            f"`{prefix}vc stay` — join now and stay indefinitely, auto-reconnecting if dropped\n"
            f"`{prefix}vc join duration:` — join now, auto-leave after a set time\n"
            f"　e.g. `30m`, `2h`, `1d`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Scheduling",
        value=(
            f"`{prefix}vc after delay: duration:` — join later, for a set time\n"
            f"　e.g. delay `2h`, duration `30m`\n"
            f"`{prefix}vc at time: duration:` — join at a clock time, for a set time\n"
            f"　e.g. time `8:00PM`, duration `2h`"
        ),
        inline=False,
    )
    embed.add_field(
        name="Timer control",
        value=(
            f"`{prefix}vc extend` — add time to the active timer\n"
            f"`{prefix}vc reduce` — cut time off the active timer\n"
            f"`{prefix}vc cancel` — cancel the active timer or pending schedule"
        ),
        inline=False,
    )
    embed.add_field(
        name="Connection",
        value=(
            f"`{prefix}vc leave` — disconnect, disable auto-reconnect\n"
            f"`{prefix}vc reconnect` — force a reconnect attempt right now\n"
            f"`{prefix}vc status` — full connection & session status"
        ),
        inline=False,
    )
    embed.set_footer(text=_FOOTER)
    return embed


def _speak_embed(prefix: str) -> discord.Embed:
    embed = embeds.info_embed(
        "📢 Join/Leave Announcements",
        "Announce members joining/leaving my voice channel out loud.",
    )
    embed.add_field(
        name="Toggle",
        value=f"`{prefix}speak toggle` — flip on/off\n`{prefix}speak on` · `{prefix}speak off` — set explicitly",
        inline=False,
    )
    embed.add_field(
        name="What gets announced",
        value=f"`{prefix}speak join` — joins only\n`{prefix}speak leave` — leaves only\n`{prefix}speak both` — both",
        inline=False,
    )
    embed.add_field(
        name="Status & testing",
        value=f"`{prefix}speak test` — play a test announcement\n`{prefix}speak status` — current settings",
        inline=False,
    )
    embed.set_footer(text=_FOOTER)
    return embed


def _fun_embed(prefix: str) -> discord.Embed:
    embed = embeds.info_embed(
        "🎉 Funny Sounds",
        f"Play a goofy sound clip (after saying the member's name) on join/leave. "
        f"`{prefix}fun list` shows the full list.",
    )
    embed.add_field(
        name="Setup",
        value=(
            f"`{prefix}fun joining-sound sound:` — play on join\n"
            f"`{prefix}fun leaving-sound sound:` — play on leave\n"
            f"`{prefix}fun both sound:` — play on both\n"
            f"`{prefix}fun stop` — turn it off\n"
            f"Use the sound's name or number — run `{prefix}fun list` to see them."
        ),
        inline=False,
    )
    embed.add_field(name="Status", value=f"`{prefix}fun status` — current setup", inline=False)
    embed.set_footer(text=_FOOTER)
    return embed


def _tts_embed(prefix: str) -> discord.Embed:
    embed = embeds.info_embed(
        "🗣️ Live Chat-to-Voice",
        "Everything *you* type gets spoken in the voice channel automatically — no "
        "command needed per message.",
    )
    embed.add_field(
        name="Setup",
        value=(
            f"`{prefix}tts start` — activate for you, in this channel\n"
            f"`{prefix}tts stop` — deactivate for you\n"
            f"`{prefix}tts status` — see who's active and their assigned voice"
        ),
        inline=False,
    )
    embed.add_field(
        name="How it works",
        value=(
            "Once active, each message you send is spoken as \"**Name** said, *your "
            "message*\". Your own slash commands never show up as chat messages, so "
            "they're never spoken. If more than one person is active at once, each "
            "gets a different voice (English, Hindi, Bangla, Spanish, or Arabic) so "
            "it's easy to tell who's talking."
        ),
        inline=False,
    )
    embed.set_footer(text=_FOOTER)
    return embed


def _voice_embed(prefix: str) -> discord.Embed:
    embed = embeds.info_embed(
        "🌐 Voice Selection",
        f"Choose which voice I speak with for announcements and `{prefix}speak test`.",
    )
    embed.add_field(
        name="Commands",
        value=(
            f"`{prefix}voice status` — show the current voice\n"
            f"`{prefix}voice list` — see every available voice\n"
            f"`{prefix}voice change key:` — switch voices, e.g. `hindi-male`\n"
            f"`{prefix}voice reset` — back to the default"
        ),
        inline=False,
    )
    embed.add_field(
        name="Default voice",
        value=(
            "**English (US), male (\"Guy\")** — a clear, natural American accent. "
            "Hindi, Bangla, Spanish, and Arabic voices are also available — see "
            f"`{prefix}voice list`."
        ),
        inline=False,
    )
    embed.add_field(
        name="Note",
        value=(
            f"This only changes announcements/`{prefix}speak test`. Live `{prefix}tts start` "
            "sessions keep using their own English/Hindi/Bangla/Spanish/Arabic voice pool "
            "so simultaneous speakers stay easy to tell apart."
        ),
        inline=False,
    )
    embed.set_footer(text=_FOOTER)
    return embed


_CATEGORIES: dict[str, tuple[str, str, str]] = {
    "overview": ("🏠", "Overview", "Start here"),
    "vc": ("🔊", "Voice Presence", "Join, stay, schedule"),
    "speak": ("📢", "Announcements", "Join/leave voice alerts"),
    "fun": ("🎉", "Funny Sounds", "Sound effects on join/leave"),
    "tts": ("🗣️", "Live Chat-to-Voice", "Type it, hear it"),
    "voice": ("🌐", "Voice Selection", "Pick which voice speaks"),
}

_BUILDERS = {
    "overview": _overview_embed,
    "vc": _vc_embed,
    "speak": _speak_embed,
    "fun": _fun_embed,
    "tts": _tts_embed,
    "voice": _voice_embed,
}


class HelpSelect(discord.ui.Select):
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        options = [
            discord.SelectOption(
                label=label, value=key, description=desc, emoji=emoji
            )
            for key, (emoji, label, desc) in _CATEGORIES.items()
        ]
        super().__init__(
            placeholder="Browse a category...",
            options=options,
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        key = self.values[0]
        embed = _BUILDERS[key](self.prefix)
        await interaction.response.edit_message(embed=embed, view=self.view)


class HelpView(discord.ui.View):
    def __init__(self, prefix: str, *, timeout: float = 300) -> None:
        super().__init__(timeout=timeout)
        self.message: discord.Message | None = None
        self.add_item(HelpSelect(prefix))

    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


def build_help(prefix: str) -> tuple[discord.Embed, HelpView]:
    """Returns the (embed, view) pair for the root help panel."""
    embed = _overview_embed(prefix)
    view = HelpView(prefix)
    return embed, view
