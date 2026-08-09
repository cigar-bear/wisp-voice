"""
Shared embed builders so every command response looks consistent.

Every embed gets a timestamp. Deliberately no author/footer branding here —
Discord already shows the bot's name and avatar as the message sender, so
repeating it inside every embed is redundant clutter.
"""

from __future__ import annotations

from datetime import datetime, timezone

import discord

COLOR_SUCCESS = 0x57F287
COLOR_ERROR = 0xED4245
COLOR_WARNING = 0xFEE75C
COLOR_INFO = 0x5865F2


def _base_embed(*, title: str, description: str, color: int) -> discord.Embed:
    return discord.Embed(
        title=title,
        description=description,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )


def success_embed(title: str, description: str = "") -> discord.Embed:
    return _base_embed(title=f"✅ {title}", description=description, color=COLOR_SUCCESS)


def error_embed(title: str, description: str = "") -> discord.Embed:
    return _base_embed(title=f"❌ {title}", description=description, color=COLOR_ERROR)


def warning_embed(title: str, description: str = "") -> discord.Embed:
    return _base_embed(title=f"⚠️ {title}", description=description, color=COLOR_WARNING)


def info_embed(title: str, description: str = "") -> discord.Embed:
    return _base_embed(title=title, description=description, color=COLOR_INFO)
