"""Plain-language text the main window's surfaces share.

Durations (``format_duration``, ``format_duration_mentions``), sizes (``format_bytes``),
confidences, estimated times left for the long jobs (``measured_time_left``), local times
(``local_stamp``, ``local_time_text``), a pipeline
stage's friendly name, and the one-line, bounded form of an error for a status line or tooltip
(``safe_status_error``). Pure functions: no Qt widgets, no database.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from beatneat.application.job_progress import ScopeProgress, duration_left_text
from beatneat.domain.pipeline import (
    FingerprintState,
    IdentificationState,
    MetadataState,
    ProviderLookupState,
    ReviewState,
)
from beatneat.messages import display_date, display_number, display_time, viewing_draft
from beatneat.ui import messages_progress as timing
from beatneat.ui.system_error_words import plain_words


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


def measured_time_left(progress: ScopeProgress, *, stage: bool = False) -> str:
    """Show only a measured pace, never a history-based guess or a stale countdown."""
    seconds = progress.eta_seconds()
    if seconds is None or seconds <= 0 or progress.steps < 3:
        return timing.MEASURING()
    duration = duration_left_text(seconds)
    return timing.WORK_STAGE(time=duration) if stage else duration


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


def folder_and_name(path: Path | str) -> str:
    """A file with its folder: copies of one song often have the same name."""

    file = Path(path)
    return str(Path(file.parent.name) / file.name)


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
    sanitized = plain_words(message.strip())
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
    if viewing_draft():
        from beatneat.ui.write_space_words import space_words

        sanitized = space_words(sanitized)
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
