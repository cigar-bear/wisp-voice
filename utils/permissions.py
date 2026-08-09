"""
Access control for /vc and its subcommands (speak, fun, tts, voice).

Access is restricted to members holding one of the configured
`allowed_role_ids`. The server owner is always permitted as a safety net
so the bot can never lock out the one person guaranteed to be able to fix
role assignments — remove the owner check below if you want strictly
role-only enforcement with no exceptions.
"""

from __future__ import annotations

import discord
from discord.ext import commands

from config import Config


def has_voice_access(member: discord.Member, config: Config) -> bool:
    if member.guild.owner_id == member.id:
        return True
    member_role_ids = {role.id for role in member.roles}
    return bool(member_role_ids.intersection(config.allowed_role_ids))


def is_voice_admin(config: Config):
    """A commands.check() predicate factory (kept for optional per-command
    use; the cogs in this project use cog_check with has_voice_access
    directly instead)."""

    async def predicate(ctx: commands.Context) -> bool:
        if ctx.guild is None:
            return False
        member = ctx.author
        if not isinstance(member, discord.Member):
            return False
        return has_voice_access(member, config)

    return commands.check(predicate)
