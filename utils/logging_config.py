"""
Centralized logging setup.

Produces concise, professional log lines such as:

    2026-08-07 10:15:02 INFO     [Voice] Connected -> #general (Guild: My Server)
    2026-08-07 10:15:03 WARNING  [Voice] Reconnect attempt 2/5 after websocket drop

Every subsystem gets its own named logger (e.g. "voice", "announcements",
"tts", "scheduler") so log output can be filtered easily, but format and
level are configured centrally here.
"""

from __future__ import annotations

import logging
import sys


_CONFIGURED = False


def setup_logging(level: str = "INFO") -> None:
    """Idempotently configure root logging handlers/format."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    numeric_level = getattr(logging, level.upper(), logging.INFO)

    handler = logging.StreamHandler(stream=sys.stdout)
    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(numeric_level)
    root.handlers.clear()
    root.addHandler(handler)

    # discord.py's own loggers are extremely chatty at INFO/DEBUG; keep them
    # at WARNING unless the operator explicitly wants DEBUG-level bot logs.
    if numeric_level > logging.DEBUG:
        logging.getLogger("discord").setLevel(logging.WARNING)
        logging.getLogger("discord.http").setLevel(logging.WARNING)
        logging.getLogger("discord.gateway").setLevel(logging.WARNING)
        logging.getLogger("discord.client").setLevel(logging.WARNING)
        logging.getLogger("discord.voice_client").setLevel(logging.WARNING)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
