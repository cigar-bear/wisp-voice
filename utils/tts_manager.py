"""
Text-to-speech generation using edge-tts (Microsoft Edge's neural voices).

Why edge-tts:
    * Natural-sounding neural voices (not robotic offline TTS), including
      solid Hindi (hi-IN) and Bengali (bn-IN / bn-BD) voices.
    * Fast generation, low latency, no API key required.
    * Runs fine on Railway (outbound HTTPS only).

Design notes:
    * Generated audio bytes are cached in-memory per (text, voice, rate,
      pitch, volume) so repeated phrases (e.g. the same member
      joining/leaving repeatedly in a session) don't re-hit the network.
      Cache is bounded to avoid unbounded memory growth over a
      long-running process.
    * Each playback gets its own temp file on disk (discord.py's ffmpeg
      audio source reads from a path), which is deleted immediately after
      playback finishes or fails — no leftover files accumulate.
    * `voice`/`rate`/`pitch`/`volume` set on the manager are defaults;
      every generation method also accepts a per-call override for any of
      them (used by the live "/tts start" feature so several people
      talking at once each get a distinct voice, while everything else in
      the bot just uses the manager's configured defaults).
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from collections import OrderedDict
from typing import Optional

logger = logging.getLogger("tts")

_MAX_CACHE_ENTRIES = 200


class TTSGenerationError(RuntimeError):
    """Raised when TTS audio could not be generated."""


class TTSManager:
    def __init__(
        self,
        voice: str = "en-US-GuyNeural",
        rate: str = "+0%",
        volume: str = "+0%",
        pitch: str = "+0Hz",
    ):
        self.voice = voice
        self.rate = rate
        self.volume = volume
        self.pitch = pitch
        # cache_key -> mp3 bytes, insertion-ordered for simple LRU eviction.
        self._cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._cache_lock = asyncio.Lock()

    async def _synthesize(self, text: str, voice: str, rate: str, volume: str, pitch: str) -> bytes:
        """Generate audio bytes for `text` via edge-tts. Raises
        TTSGenerationError on failure."""
        try:
            import edge_tts  # imported lazily so the module import cost
            # (and the hard dependency) is only paid when TTS is actually
            # used, and so a missing dependency gives a clear error instead
            # of crashing the whole bot at import time.
        except ImportError as exc:
            raise TTSGenerationError(
                "The 'edge-tts' package is not installed. Add it to requirements.txt."
            ) from exc

        try:
            communicator = edge_tts.Communicate(
                text=text, voice=voice, rate=rate, volume=volume, pitch=pitch
            )
            chunks = bytearray()
            async for chunk in communicator.stream():
                if chunk["type"] == "audio":
                    chunks.extend(chunk["data"])
            if not chunks:
                raise TTSGenerationError("TTS produced no audio data.")
            return bytes(chunks)
        except TTSGenerationError:
            raise
        except Exception as exc:  # noqa: BLE001 - convert any TTS backend error
            raise TTSGenerationError(f"TTS generation failed: {exc}") from exc

    async def get_audio_bytes(
        self,
        text: str,
        *,
        voice: Optional[str] = None,
        rate: Optional[str] = None,
        volume: Optional[str] = None,
        pitch: Optional[str] = None,
    ) -> bytes:
        """Return cached audio bytes for `text`, generating and caching on
        a cache miss. Any of voice/rate/volume/pitch can be overridden
        per-call; unset ones fall back to this manager's configured
        defaults."""
        eff_voice = voice or self.voice
        eff_rate = rate or self.rate
        eff_volume = volume or self.volume
        eff_pitch = pitch or self.pitch

        cache_key = f"{eff_voice}|{eff_rate}|{eff_volume}|{eff_pitch}|{text}"

        async with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached is not None:
                # Move to the end to mark as recently used.
                self._cache.move_to_end(cache_key)
                return cached

        audio_bytes = await self._synthesize(text, eff_voice, eff_rate, eff_volume, eff_pitch)

        async with self._cache_lock:
            self._cache[cache_key] = audio_bytes
            self._cache.move_to_end(cache_key)
            while len(self._cache) > _MAX_CACHE_ENTRIES:
                self._cache.popitem(last=False)

        return audio_bytes

    async def synthesize_to_tempfile(
        self,
        text: str,
        *,
        voice: Optional[str] = None,
        rate: Optional[str] = None,
        volume: Optional[str] = None,
        pitch: Optional[str] = None,
    ) -> str:
        """Generate (or fetch from cache) audio for `text` and write it to a
        fresh temp file, returning the file path. Caller is responsible for
        deleting the file (use `cleanup_file`) once playback is done."""
        audio_bytes = await self.get_audio_bytes(
            text, voice=voice, rate=rate, volume=volume, pitch=pitch
        )

        fd, path = tempfile.mkstemp(prefix=f"tts_{uuid.uuid4().hex}_", suffix=".mp3")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio_bytes)
        except Exception:
            cleanup_file(path)
            raise
        return path


def cleanup_file(path: Optional[str]) -> None:
    """Best-effort temp file deletion; never raises."""
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError as exc:
        logger.warning("[TTS] Failed to clean up temp file %s: %s", path, exc)
