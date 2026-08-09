"""
Time parsing utilities for the voice management system.

Supports:
    Durations:  30m, 45m, 2h, "3 hours", "1 day", "90 minutes", "2d6h30m",
                "1d 2h 30m", "45 minutes"
    Clock times: "8:00PM", "20:30", "9pm", "21:30"

Two public entry points:
    parse_duration(text) -> datetime.timedelta
    parse_clock_time(text, now) -> datetime.datetime  (next occurrence, today
                                                          or tomorrow)

Both raise TimeParseError with a human-readable message on invalid input —
callers should catch this and show the message to the user rather than
letting a raw exception surface.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta


class TimeParseError(ValueError):
    """Raised when user-supplied time/duration text cannot be parsed."""


# Unit -> minutes multiplier, longest/most-specific aliases first so regex
# alternation prefers e.g. "days" over "d" ambiguity is handled by anchoring.
_UNIT_ALIASES = {
    "d": 24 * 60,
    "day": 24 * 60,
    "days": 24 * 60,
    "h": 60,
    "hr": 60,
    "hrs": 60,
    "hour": 60,
    "hours": 60,
    "m": 1,
    "min": 1,
    "mins": 1,
    "minute": 1,
    "minutes": 1,
}

# Matches a number followed by a unit, e.g. "2d", "6h", "30m", "3 hours".
# Compound durations like "2d6h30m" have units immediately followed by the
# next number with no separator, so we can't require a trailing \b (that
# fails between a letter and an adjacent digit, since both are \w). Instead
# we use a negative lookahead for a following letter, which still rejects
# partial-word matches like "day" inside "daylight" while allowing a digit
# (or end of string) to follow immediately.
_COMPONENT_RE = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>days?|d|hours?|hrs?|h|minutes?|mins?|m)(?![a-zA-Z])",
    re.IGNORECASE,
)

_MAX_DURATION = timedelta(days=30)
_MIN_DURATION = timedelta(seconds=1)


def parse_duration(text: str) -> timedelta:
    """
    Parse a free-form duration string into a timedelta.

    Accepts compound durations like "2d6h30m" or "1d 2h 30m", single-unit
    forms like "30m" / "45 minutes" / "2h" / "1 day", and bare-number
    shorthand where a trailing unit is required (bare numbers are rejected
    to avoid ambiguity between minutes/hours).
    """
    if text is None:
        raise TimeParseError("No duration was provided.")

    cleaned = text.strip().lower()
    if not cleaned:
        raise TimeParseError("No duration was provided.")

    matches = list(_COMPONENT_RE.finditer(cleaned))
    if not matches:
        raise TimeParseError(
            f"Could not understand duration '{text}'. Examples: 30m, 2h, 1d, "
            f"3 hours, 2d6h30m"
        )

    # Ensure the entire string is accounted for by matches (plus whitespace)
    # so typos like "2hh" or "abc2h" are rejected rather than silently
    # partially parsed.
    rebuilt = "".join(m.group(0).replace(" ", "") for m in matches)
    # Loosely validate: every matched component's characters must appear in
    # order within the cleaned string with only whitespace/separators between.
    stripped_check = re.sub(r"[\s,]+", "", cleaned)
    if stripped_check != rebuilt:
        raise TimeParseError(
            f"Could not fully understand duration '{text}'. Examples: 30m, "
            f"2h, 1d, 3 hours, 2d6h30m"
        )

    total_minutes = 0.0
    for m in matches:
        value = float(m.group("value"))
        unit = m.group("unit")
        multiplier = _UNIT_ALIASES.get(unit)
        if multiplier is None:
            raise TimeParseError(f"Unknown time unit in '{text}'.")
        total_minutes += value * multiplier

    duration = timedelta(minutes=total_minutes)

    if duration < _MIN_DURATION:
        raise TimeParseError("Duration must be greater than zero.")
    if duration > _MAX_DURATION:
        raise TimeParseError("Duration cannot exceed 30 days.")

    return duration


_CLOCK_RE = re.compile(
    r"^(?P<hour>\d{1,2})(?:[:.](?P<minute>\d{2}))?\s*(?P<meridiem>am|pm)?$",
    re.IGNORECASE,
)


def parse_clock_time(text: str, now: datetime) -> datetime:
    """
    Parse a clock time like "8:00PM", "20:30", "9pm", "21:30" into the next
    upcoming datetime (today if that time hasn't passed yet, otherwise
    tomorrow). `now` must be timezone-aware or naive consistently with how
    the caller uses the result.
    """
    if text is None:
        raise TimeParseError("No time was provided.")

    cleaned = text.strip().lower().replace(" ", "")
    match = _CLOCK_RE.match(cleaned)
    if not match:
        raise TimeParseError(
            f"Could not understand time '{text}'. Examples: 8:00PM, 20:30, 9pm"
        )

    hour = int(match.group("hour"))
    minute = int(match.group("minute") or 0)
    meridiem = match.group("meridiem")

    if minute > 59:
        raise TimeParseError(f"Invalid minute value in '{text}'.")

    if meridiem:
        if not (1 <= hour <= 12):
            raise TimeParseError(f"Invalid hour '{hour}' for 12-hour time in '{text}'.")
        if meridiem == "am":
            hour = 0 if hour == 12 else hour
        else:  # pm
            hour = 12 if hour == 12 else hour + 12
    else:
        if not (0 <= hour <= 23):
            raise TimeParseError(f"Invalid hour '{hour}' for 24-hour time in '{text}'.")

    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    if candidate <= now:
        candidate += timedelta(days=1)

    return candidate


@dataclass
class AfterForSpec:
    delay: timedelta
    duration: timedelta


_AFTER_FOR_RE = re.compile(
    r"^after\s+(?P<delay>.+?)\s+for\s+(?P<duration>.+)$", re.IGNORECASE
)


def parse_after_for(text: str) -> AfterForSpec:
    """Parse '/vc after <delay> for <duration>' payloads (without the leading
    '/vc ' prefix, i.e. text == "after 2h for 30m")."""
    match = _AFTER_FOR_RE.match(text.strip())
    if not match:
        raise TimeParseError(
            "Could not understand schedule. Format: after <delay> for <duration> "
            "(e.g. 'after 2h for 30m')"
        )
    delay = parse_duration(match.group("delay"))
    duration = parse_duration(match.group("duration"))
    return AfterForSpec(delay=delay, duration=duration)


@dataclass
class AtForSpec:
    clock_text: str
    duration: timedelta


_AT_FOR_RE = re.compile(r"^at\s+(?P<clock>.+?)\s+for\s+(?P<duration>.+)$", re.IGNORECASE)


def parse_at_for(text: str) -> AtForSpec:
    """Parse '/vc at <time> for <duration>' payloads (without leading
    '/vc ', i.e. text == "at 8:00PM for 2h")."""
    match = _AT_FOR_RE.match(text.strip())
    if not match:
        raise TimeParseError(
            "Could not understand schedule. Format: at <time> for <duration> "
            "(e.g. 'at 8:00PM for 2h')"
        )
    duration = parse_duration(match.group("duration"))
    return AtForSpec(clock_text=match.group("clock").strip(), duration=duration)


def format_duration(duration: timedelta) -> str:
    """Human-readable duration, e.g. '1d 2h 30m' or '45m'."""
    total_seconds = int(duration.total_seconds())
    if total_seconds <= 0:
        return "0m"

    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, seconds = divmod(remainder, 60)

    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if not parts and seconds:
        parts.append(f"{seconds}s")
    return " ".join(parts) if parts else "0m"
