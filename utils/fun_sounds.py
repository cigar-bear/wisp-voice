"""
Catalog of the 5 bundled "funny" join/leave sound effects.

The actual audio files ship in `assets/sounds/` (relative to the project
root) and are referenced here by filename. Nothing in this module touches
the network or disk beyond resolving paths — the files themselves are
static assets bundled with the bot.

Users pick a sound with `/fun joining-sound|leaving-sound|both <name>`,
where `<name>` can be the short key, the 1-5 list position shown by
`/fun list`, or a loose match against the sound's label/filename.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

# Project root is one level up from this file (utils/fun_sounds.py -> root).
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOUNDS_DIR = os.path.join(_PROJECT_ROOT, "assets", "sounds")


@dataclass(frozen=True)
class FunSound:
    key: str        # short identifier used in commands, e.g. "chacha"
    filename: str    # file under SOUNDS_DIR
    label: str       # human-readable name shown in embeds


# The 5 sounds provided for this feature.
FUN_SOUNDS: tuple[FunSound, ...] = (
    FunSound("chacha", "vastegana-huyee-chacha.mp3", "Vastegana Huyee Chacha"),
    FunSound("hell", "welcome-to-hell-bitc.mp3", "Welcome To Hell"),
    FunSound("byebuddy", "9-bye-buddy.mp3", "Bye Buddy"),
    FunSound("chalaja", "chala-ja-bsdk.mp3", "Chala Ja"),
    FunSound("mystery", "tmpxffc72rf.mp3", "Mystery Sound"),
)

_BY_KEY = {sound.key: sound for sound in FUN_SOUNDS}


def resolve_sound(user_input: Optional[str]) -> Optional[FunSound]:
    """Resolve a user-supplied sound reference to a FunSound, or None if
    nothing matches. Accepts (in order of preference):
        * the exact short key (e.g. "chacha")
        * a 1-based list position (e.g. "3", matching /fun list's numbering)
        * a loose match against the display label or filename
    """
    if not user_input:
        return None
    text = user_input.strip().lower()
    if not text:
        return None

    if text in _BY_KEY:
        return _BY_KEY[text]

    if text.isdigit():
        idx = int(text) - 1
        if 0 <= idx < len(FUN_SOUNDS):
            return FUN_SOUNDS[idx]
        return None

    normalized = text.replace(" ", "-").replace("_", "-")
    for sound in FUN_SOUNDS:
        label_norm = sound.label.lower().replace(" ", "-")
        filename_norm = sound.filename.lower().rsplit(".", 1)[0]
        if normalized in (label_norm, filename_norm):
            return sound
    for sound in FUN_SOUNDS:
        label_norm = sound.label.lower().replace(" ", "-")
        filename_norm = sound.filename.lower().rsplit(".", 1)[0]
        if normalized in filename_norm or normalized in label_norm:
            return sound

    return None


def sound_path(sound: FunSound) -> str:
    return os.path.join(SOUNDS_DIR, sound.filename)
