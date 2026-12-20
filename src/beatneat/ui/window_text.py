"""Plain-language text the main window's surfaces share.

Durations (``format_duration``, ``format_duration_mentions``), sizes (``format_bytes``),
confidences, estimated times left for the long jobs (``batch_eta_label``,
``deep_stage_eta_label``), local times (``local_stamp``, ``local_time_text``), a pipeline
stage's friendly name, and the one-line, bounded form of an error for a status line or tooltip
(``safe_status_error``). Pure functions: no Qt widgets, no database.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal

from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    MetadataState,
    ProviderLookupState,
    ReviewState,
)
from beatneat.messages import display_date, display_number, display_time, viewing_draft


def folder_art_attention_notice(attention: object) -> str | None:
    """A line for a Plex sync or Full Auto result that touched shared folder images."""
    if not isinstance(attention, Mapping):
        return None
    folders, tracks = attention.get("folder_count"), attention.get("track_count")
    if not isinstance(folders, int) or folders <= 0:
        return None
    track_count = tracks if isinstance(tracks, int) else 0
    track_word = "track" if track_count == 1 else "tracks"
    folder_word = "folder" if folders == 1 else "folders"
    return (
        f"{track_count:,} {track_word} in {folders:,} mixed-album {folder_word} whose "
        "folder artwork Plex shows on every album (Tools > Folder artwork)"
    )


def format_duration(seconds: float, display: Literal["seconds", "minutes_seconds"]) -> str:
    """Format a duration consistently for every user-facing surface."""

    if display == "minutes_seconds":
        rounded = max(0, round(seconds))
        minutes, remaining = divmod(rounded, 60)
        return f"{minutes}:{remaining:02d}"
    if viewing_draft():
        return f"{display_number(seconds, decimals=1)} s"
    return f"{seconds:.1f} s"


_DURATION_MENTION = re.compile(r"(?P<seconds>\d+(?:\.\d+)?)\s*(?:seconds?|s)\b")


def format_duration_mentions(
    text: str,
    display: Literal["seconds", "minutes_seconds"],
) -> str:
    if display == "seconds":
        return text
    return _DURATION_MENTION.sub(
        lambda match: format_duration(float(match.group("seconds")), display),
        text,
    )


def batch_eta_label(
    *,
    started_at: float,
    completed: int,
    total: int,
    now: float | None = None,
    historical_seconds_per_unit: float | None = None,
    completed_elapsed_seconds: float | None = None,
) -> str:
    """Return a history-seeded countdown of estimated time remaining."""

    if total <= completed:
        return "ETA 0:00"
    if completed < 1 and historical_seconds_per_unit is None:
        return "ETA calculating"
    elapsed = max(0.0, (time.monotonic() if now is None else now) - started_at)
    observed_completed_elapsed = (
        elapsed
        if completed_elapsed_seconds is None
        else max(0.0, min(elapsed, completed_elapsed_seconds))
    )
    live_seconds_per_unit = observed_completed_elapsed / completed if completed > 0 else None
    if historical_seconds_per_unit is None:
        seconds_per_unit = live_seconds_per_unit or 0.0
    elif live_seconds_per_unit is None:
        seconds_per_unit = historical_seconds_per_unit
    else:
        # Three historical pseudo-samples prevent the first slow/fast item from making the ETA
        # simply mirror elapsed time; completed current items progressively take over.
        seconds_per_unit = (historical_seconds_per_unit * 3 + live_seconds_per_unit * completed) / (
            3 + completed
        )
    # Deduct all elapsed work, including the portion already spent on the active item. Using
    # only ``total - completed`` is accurate at item boundaries but otherwise shows a projected
    # batch duration instead of a true time-remaining countdown.
    remaining_seconds = round(seconds_per_unit * total - elapsed)
    minutes, seconds = divmod(max(0, remaining_seconds), 60)
    return f"ETA ~{minutes}:{seconds:02d}"


def deep_stage_eta_label(
    *,
    started_at: float,
    completed: int,
    total: int,
    historical_seconds_per_item: float,
    completed_elapsed_seconds: float,
    active: bool,
    now: float | None = None,
) -> str:
    """Estimate Deep Research time remaining without diluting it with cheap pipeline stages."""

    if total <= completed:
        return "Deep Research ETA 0:00"
    current = time.monotonic() if now is None else now
    elapsed = max(0.0, current - started_at)
    finished_elapsed = max(0.0, min(elapsed, completed_elapsed_seconds))
    observed = finished_elapsed / completed if completed > 0 else None
    seconds_per_item = historical_seconds_per_item
    if observed is not None:
        seconds_per_item = (historical_seconds_per_item * 3 + observed * completed) / (
            completed + 3
        )
    active_elapsed = max(0.0, elapsed - finished_elapsed) if active else 0.0
    active_projection = min(
        max(seconds_per_item, active_elapsed * 1.15),
        max(seconds_per_item * 3, seconds_per_item + 30),
    )
    active_remaining = max(0.0, active_projection - active_elapsed) if active else 0.0
    queued = max(0, total - completed - int(active))
    remaining = round(active_remaining + queued * seconds_per_item)
    minutes, seconds = divmod(max(0, remaining), 60)
    return f"Deep Research ETA ~{minutes}:{seconds:02d}"


def local_time_text(value: datetime) -> str:
    """A recorded check time in the computer's local time (0.7.72)."""

    if viewing_draft():
        return local_stamp(value.astimezone())
    return value.astimezone().strftime("%Y-%m-%d %H:%M")


def format_bytes(byte_count: int) -> str:
    """Format non-negative storage measurements without hiding small values."""

    value = max(0, byte_count)
    if value < 1024:
        return f"{value:,} B"
    for suffix in ("KiB", "MiB", "GiB", "TiB"):
        value_float = value / 1024
        if value_float < 1024 or suffix == "TiB":
            if viewing_draft():
                return f"{display_number(value_float, decimals=1)} {suffix}"
            return f"{value_float:.1f} {suffix}"
        value = round(value_float)
    raise AssertionError("unreachable byte formatter state")


# 0.8.26: a long path wraps at its folders: a zero-width space after each separator gives Qt's
# word wrap a place to break (a path's backslashes are not break opportunities of their own).
BREAK_MARK = "​"


def breakable_at_separators(text: str) -> str:
    """``text`` with a break mark after each ``\\`` and ``/`` (display only: copy and compare
    the original, or ``without_break_marks``)."""

    return text.replace("\\", "\\" + BREAK_MARK).replace("/", "/" + BREAK_MARK)


def without_break_marks(text: str) -> str:
    """The text ``breakable_at_separators`` was given (what a copy of the shown text puts on the
    clipboard)."""

    return text.replace(BREAK_MARK, "")


def safe_status_error(message: str, *, limit: int = 500) -> str:
    """Return a concise non-secret worker error suitable for a tooltip.

    ``limit`` (0.8.62): a stopped Apply's plain sentence names the file, the reason and the
    next step, and keeps them all (1,200 characters).
    """
    sanitized = message.strip()
    patterns = (
        r"(?i)(api[_-]?key\s*[:=]\s*)\S+",
        r"(?i)(token\s*[:=]\s*)\S+",
        r"(?i)(password\s*[:=]\s*)\S+",
        r"(?i)(secret\s*[:=]\s*)\S+",
    )
    for pattern in patterns:
        sanitized = re.sub(pattern, r"\1[redacted]", sanitized)
    if not sanitized:
        sanitized = "The scan worker failed without an error message."
    return sanitized[:limit]


def local_stamp(value: datetime, *, seconds: bool = False) -> str:
    """A stored UTC moment as the user's local date and time (0.8.9: every time is local).

    A naive value is UTC (SQLite returns the stored text without its offset).
    """

    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if viewing_draft():
        return f"{display_date(aware.astimezone().date())} {display_time(aware, seconds=seconds)}"
    return aware.astimezone().strftime("%Y-%m-%d %H:%M:%S" if seconds else "%Y-%m-%d %H:%M")


def friendly_pipeline_label(
    state: (
        MetadataState
        | FingerprintState
        | ProviderLookupState
        | IdentificationState
        | ReviewState
        | str
    ),
) -> str:
    """Render typed pipeline states without implying a later stage has run."""
    value = state if isinstance(state, str) else state.value
    if isinstance(state, FingerprintState) and state is FingerprintState.READY:
        return "Completed"
    return value.replace("_", " ").capitalize()


def format_confidence(score: float | None) -> str:
    if score is None:
        return "\N{EM DASH}"
    return f"{score:.0%}"
