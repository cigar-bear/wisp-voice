"""
Shared slash-command autocomplete callbacks.

These power the little suggestion dropdown Discord shows while someone is
typing a slash command option (e.g. `/vc join duration:` -> suggests "30m",
"1h", "2h", ...). Purely a UX nicety for the slash side; text (`!`) commands
are unaffected since autocomplete is a Discord slash-command feature.

Every callback follows discord.py's autocomplete signature:
    async def cb(interaction: discord.Interaction, current: str) -> list[app_commands.Choice]
and returns at most 25 choices (Discord's hard limit), filtered/re-ordered
so whatever the user already typed is prioritized.
"""

from __future__ import annotations

import discord
from discord import app_commands

from utils.fun_sounds import FUN_SOUNDS
from utils.voice_catalog import VOICE_CATALOG

_MAX_CHOICES = 25

# Common duration presets shown for any "duration"/"delay" style option.
COMMON_DURATIONS: tuple[str, ...] = (
    "10m", "15m", "30m", "45m",
    "1h", "1h30m", "2h", "3h", "4h", "6h", "8h", "12h",
    "1d", "2d", "7d",
)

# Common clock-time presets shown for "at <time>" style options.
COMMON_CLOCK_TIMES: tuple[str, ...] = (
    "6:00PM", "7:00PM", "8:00PM", "9:00PM", "10:00PM", "11:00PM",
    "12:00AM", "9:00AM", "12:00PM",
)


def _filtered(options: tuple[str, ...], current: str) -> list[str]:
    current = (current or "").strip().lower()
    if not current:
        return list(options[:_MAX_CHOICES])
    starts = [o for o in options if o.lower().startswith(current)]
    contains = [o for o in options if current in o.lower() and o not in starts]
    combined = starts + contains
    if not combined:
        # Nothing matches a preset — let the user's own typed value through
        # as the single suggestion so they can still submit free-form text.
        return [current]
    return combined[:_MAX_CHOICES]


async def duration_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=v, value=v) for v in _filtered(COMMON_DURATIONS, current)]


async def clock_time_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=v, value=v) for v in _filtered(COMMON_CLOCK_TIMES, current)]


async def voice_key_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    current = (current or "").strip().lower()
    matches = [
        opt for opt in VOICE_CATALOG
        if current in opt.key.lower() or current in opt.label.lower()
    ]
    if not matches:
        matches = list(VOICE_CATALOG)
    return [
        app_commands.Choice(name=f"{opt.label} ({opt.key})"[:100], value=opt.key)
        for opt in matches[:_MAX_CHOICES]
    ]


async def fun_sound_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    current = (current or "").strip().lower()
    matches = [
        s for s in FUN_SOUNDS
        if current in s.key.lower() or current in s.label.lower()
    ]
    if not matches:
        matches = list(FUN_SOUNDS)
    return [
        app_commands.Choice(name=f"{s.label} ({s.key})"[:100], value=s.key)
        for s in matches[:_MAX_CHOICES]
    ]
