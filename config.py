"""
Configuration loader for Wisp Voice (Discord Voice Management Bot).

All configuration is sourced from environment variables so the bot can be
deployed on Railway (or anywhere) without checking secrets into source
control. Nothing here is persisted to disk — this module only reads
environment variables at process startup.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _get_int(name: str, default: int | None = None) -> int | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"Environment variable {name!r} must be an integer, got {raw!r}")


def _get_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    """Immutable runtime configuration, loaded once at startup."""

    # --- Discord auth ---
    bot_token: str

    # --- Voice defaults ---
    # The VC that `/vc stay` / `/vc <duration>` will join if the caller does
    # not specify a channel. Optional: if unset, the caller must always be
    # in a voice channel (or specify one) when issuing commands.
    default_voice_channel_id: int | None = None

    # --- Admin gating ---
    # Only members holding one of these role IDs may run /vc / /speak /
    # /voice / /tts / /fun commands. The server owner can always use the
    # commands regardless of roles, as a safety net so the bot can never be
    # locked out from its own management (remove that check in
    # utils/permissions.py if you want strictly role-only enforcement with
    # no owner bypass).
    allowed_role_ids: tuple[int, ...] = (
        1533497768738426930,  # Director
        1530540710938546387,  # Admin
        1534879889688231988,  # Developer
        1530540772670050427,  # Moderator
        1530541060579921920,  # Crew
        1530543072054607883,  # Safehouse
        1535225767712260186,  # Booster
    )

    # --- Bot update channel ---
    # All bot-related status updates (connect/disconnect, timers,
    # reconnects, announcement events, errors) are mirrored into this
    # channel in addition to console logs.
    bot_updates_channel_id: int = 1533032863556177962

    # --- Logging ---
    log_level: str = "INFO"

    # --- TTS ---
    # Default voice is en-US-GuyNeural — a natural American male voice —
    # used for announcements, /speak test, and any spoken text where a
    # member hasn't picked something else with `/voice change`. Members with
    # bot access can change this per-server at any time; see
    # utils/voice_catalog.py for the full selectable list (includes the
    # original Hindi/Bangla voices this server used before). The live
    # "/tts start" feature (cogs/voice_tts.py) separately pulls from its
    # own small pool of Hindi + Bangla voices so multiple simultaneous
    # speakers sound distinct — that pool is independent of this default.
    tts_voice: str = "en-US-GuyNeural"
    tts_rate: str = "+0%"
    tts_volume: str = "+0%"
    tts_pitch: str = "+0Hz"

    @staticmethod
    def load() -> "Config":
        token = os.getenv("DISCORD_BOT_TOKEN") or os.getenv("BOT_TOKEN")
        if not token:
            raise RuntimeError(
                "DISCORD_BOT_TOKEN environment variable is required but was not set."
            )

        allowed_roles_env = os.getenv("ALLOWED_ROLE_IDS")
        if allowed_roles_env:
            allowed_role_ids = tuple(
                int(part.strip()) for part in allowed_roles_env.split(",") if part.strip()
            )
        else:
            allowed_role_ids = Config.allowed_role_ids

        return Config(
            bot_token=token,
            default_voice_channel_id=_get_int("DEFAULT_VOICE_CHANNEL_ID"),
            allowed_role_ids=allowed_role_ids,
            bot_updates_channel_id=_get_int(
                "BOT_UPDATES_CHANNEL_ID", Config.bot_updates_channel_id
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            tts_voice=os.getenv("TTS_VOICE", "en-US-GuyNeural"),
            tts_rate=os.getenv("TTS_RATE", "+0%"),
            tts_volume=os.getenv("TTS_VOLUME", "+0%"),
            tts_pitch=os.getenv("TTS_PITCH", "+0Hz"),
        )
