"""
Shared catalog of selectable TTS voices for the `/voice` command.

Every voice is an edge-tts neural voice ID (see `edge-tts --list-voices`
for the full upstream list — this is a curated subset picked for quality
and to cover this server's languages). Each entry has a short, typeable
`key` members use with `/voice change <key>`, plus a human label shown in
`/voice list`.

Ordered by language priority for this server: English (default) -> Hindi
-> Bangla -> Spanish -> Arabic. The first entry is the catalog default
(American male) — this matches Config.tts_voice out of the box. Changing
the order here does not change the configured default; that's controlled
separately by TTS_VOICE / the Config.tts_voice field in config.py.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VoiceOption:
    key: str          # short id used in `/voice change <key>`
    voice_id: str      # edge-tts voice name
    label: str         # human-readable description shown in /voice list


VOICE_CATALOG: tuple[VoiceOption, ...] = (
    # --- 1. English (default language) ---
    VoiceOption("english-male", "en-US-GuyNeural", "English (US) — Guy, Male [default]"),
    VoiceOption("english-female", "en-US-AriaNeural", "English (US) — Aria, Female"),
    VoiceOption("english-uk-male", "en-GB-RyanNeural", "English (UK) — Ryan, Male"),
    VoiceOption("english-uk-female", "en-GB-SoniaNeural", "English (UK) — Sonia, Female"),
    # --- 2. Hindi ---
    VoiceOption("hindi-male", "hi-IN-MadhurNeural", "Hindi (India) — Madhur, Male"),
    VoiceOption("hindi-female", "hi-IN-SwaraNeural", "Hindi (India) — Swara, Female"),
    # --- 3. Bangla ---
    VoiceOption("bangla-male", "bn-BD-PradeepNeural", "Bangla (Bangladesh) — Pradeep, Male"),
    VoiceOption("bangla-female", "bn-BD-NabanitaNeural", "Bangla (Bangladesh) — Nabanita, Female"),
    VoiceOption("bangla-in-male", "bn-IN-BashkarNeural", "Bangla (India) — Bashkar, Male"),
    VoiceOption("bangla-in-female", "bn-IN-TanishaaNeural", "Bangla (India) — Tanishaa, Female"),
    # --- 4. Spanish ---
    VoiceOption("spanish-male", "es-ES-AlvaroNeural", "Spanish (Spain) — Alvaro, Male"),
    VoiceOption("spanish-female", "es-ES-ElviraNeural", "Spanish (Spain) — Elvira, Female"),
    # --- 5. Arabic ---
    VoiceOption("arabic-male", "ar-SA-HamedNeural", "Arabic (Saudi Arabia) — Hamed, Male"),
    VoiceOption("arabic-female", "ar-SA-ZariyahNeural", "Arabic (Saudi Arabia) — Zariyah, Female"),
)

_BY_KEY = {opt.key: opt for opt in VOICE_CATALOG}
_BY_VOICE_ID = {opt.voice_id: opt for opt in VOICE_CATALOG}

DEFAULT_VOICE_KEY = "english-male"


def get_by_key(key: str) -> VoiceOption | None:
    return _BY_KEY.get(key.strip().lower())


def label_for_voice_id(voice_id: str) -> str:
    """Human label for a raw edge-tts voice id, falling back to the id
    itself if it isn't in the curated catalog (e.g. set directly via
    TTS_VOICE with something not listed here)."""
    opt = _BY_VOICE_ID.get(voice_id)
    return opt.label if opt else voice_id
