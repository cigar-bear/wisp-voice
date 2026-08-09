"""
Shared helpers for turning Discord names/messages into clean text that's
safe and pleasant to pass to TTS.

Kept Unicode-friendly throughout (no ASCII-only stripping) since Hindi
(Devanagari) and Bangla (Bengali script) display names and messages need
to survive sanitization intact for edge-tts to read them correctly.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

import discord

_MAX_NAME_LENGTH = 64
_MAX_MESSAGE_LENGTH = 300

# Punctuation that's fine to leave in when speaking a name/message.
_ALLOWED_PUNCTUATION = set("-'.,!?")

_URL_RE = re.compile(r"https?://\S+")
_CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w+):\d+>")
_SPOILER_RE = re.compile(r"\|\|.*?\|\|", re.DOTALL)
_CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_RAW_MENTION_RE = re.compile(r"<@!?\d+>|<#\d+>|<@&\d+>")
_MARKDOWN_CHARS_RE = re.compile(r"[*_~>`]")
_WHITESPACE_RE = re.compile(r"\s+")


def _is_speakable_char(ch: str) -> bool:
    """True for characters safe to leave in text destined for TTS.

    Deliberately NOT implemented with the regex `\\w` class: `\\w` only
    matches Unicode letter/digit/underscore categories and excludes
    combining marks (category M*) — which is exactly what Devanagari and
    Bengali vowel signs (matras) are. Filtering with `\\w` would silently
    mangle Hindi/Bangla names (e.g. "राहुल" losing its मात्रा). Checking
    the Unicode category directly keeps any script's combining marks
    attached to their base letter.
    """
    if ch.isspace():
        return True
    if ch in _ALLOWED_PUNCTUATION:
        return True
    category = unicodedata.category(ch)
    # L* = letters, M* = combining marks, Nd = decimal digits.
    return category[0] in ("L", "M") or category == "Nd"


def sanitize_display_name(name: str) -> str:
    """Clean a Discord display name down to something safe to speak,
    preserving non-Latin scripts (Devanagari, Bengali, etc.) intact."""
    cleaned = "".join(ch for ch in name if _is_speakable_char(ch)).strip()
    if not cleaned:
        cleaned = "Someone"
    return cleaned[:_MAX_NAME_LENGTH]


def sanitize_message_for_speech(
    message: discord.Message, max_length: int = _MAX_MESSAGE_LENGTH
) -> Optional[str]:
    """Turn a Discord message's content into clean, speakable text.

    Returns None if there's nothing worth speaking (e.g. an
    attachment-only message, or a message that's just a mention/emoji).

    Handles, in order:
        * code blocks / inline code -> dropped (rarely useful spoken)
        * spoilers ||text|| -> replaced with "spoiler" (content redacted)
        * custom/animated emoji <:name:id> -> replaced with the emoji name
        * user/channel/role mentions -> replaced with their real name
          (via the message's resolved mentions) rather than raw IDs
        * URLs -> replaced with "a link"
        * remaining markdown formatting characters -> stripped
        * whitespace collapsed, then truncated to `max_length` chars
    """
    text = message.content or ""
    if not text.strip():
        return None

    text = _CODE_BLOCK_RE.sub(" ", text)
    text = _INLINE_CODE_RE.sub(r"\1", text)
    text = _SPOILER_RE.sub(" spoiler ", text)
    text = _CUSTOM_EMOJI_RE.sub(r" \1 ", text)

    for user in message.mentions:
        display = sanitize_display_name(user.display_name)
        text = text.replace(f"<@{user.id}>", display).replace(f"<@!{user.id}>", display)
    for channel in message.channel_mentions:
        text = text.replace(f"<#{channel.id}>", f"the {channel.name} channel")
    for role in message.role_mentions:
        text = text.replace(f"<@&{role.id}>", f"the {role.name} role")

    # Catch-all for any mention syntax that survived (e.g. @everyone,
    # @here, or a mention discord.py didn't resolve into message.mentions).
    text = _RAW_MENTION_RE.sub(" someone ", text)
    text = text.replace("@everyone", "everyone").replace("@here", "here")

    text = _URL_RE.sub(" a link ", text)
    text = _MARKDOWN_CHARS_RE.sub("", text)

    text = _WHITESPACE_RE.sub(" ", text).strip()
    if not text:
        return None

    if len(text) > max_length:
        text = text[:max_length].rstrip() + "..."

    return text
