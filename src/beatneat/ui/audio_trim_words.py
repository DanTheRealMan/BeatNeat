"""What **Trim song starts and ends** says about a look, a trim and its Undo, in words.

Every text comes from what a run or the trim tool answered (``ui/audio_trim_page.py``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from beatneat.messages import display_locale, viewing_draft
from beatneat.ui import messages_tools_audio as audio_words
from beatneat.ui import review_messages as words
from beatneat.ui.audio_problems import audio_problem
from beatneat.ui.audio_trim_detail import seconds_text, song_name
from beatneat.ui.audio_trim_work import Document
from beatneat.ui.sound_words import said_by_service
from beatneat.ui.tool_left_open import CHANGED, SCAN, UNREACHABLE, UNREADABLE, LeftOpen
from beatneat.ui.trim_waveform import Side
from beatneat.ui.whole_check_tool import away_text
from beatneat.ui.write_confirmation import ChangeRow

_SIDES: Final[tuple[Side, ...]] = ("start", "end")
# A refusal that is about the settings, and not about a song.
_SETTINGS: Final = frozenset({"no_backup_directory", "ffmpeg_unavailable"})
# These hold for good for the cut a song was marked with.
_FOR_GOOD: Final = frozenset({"already_trimmed", "changed_since_plan", "nothing_to_trim"})
_NOTICES = {
    item.text: item
    for item in (
        words.AUDIO_TRIM_WRITER,
        words.AUDIO_TRIM_FFMPEG,
        words.AUDIO_TRIM_MISSING,
        words.AUDIO_TRIM_CANNOT_READ,
        words.TOOL_LEVEL_GONE,
    )
}


def notice(value: str) -> str:
    """Only localize exact built-in notices. Keep any service details intact."""
    if value == "Set the ffmpeg executable in Settings to look for songs to trim.":
        return words.TRIM_NEEDS_FFMPEG()
    if value.startswith("Set the ffmpeg executable in Settings to look for songs to trim. "):
        return value
    label = _NOTICES.get(value)
    return label() if label else audio_problem(value)


def so_far(trimmed: int, half: int, back: int) -> str:
    """What a trim did before it stopped, and what was undone since."""

    if not (trimmed or half):
        return words.AUDIO_TRIM_NONE_CHANGED()
    parts = (
        words.AUDIO_TRIM_COUNT_TRIMMED(n=trimmed) if trimmed else "",
        words.AUDIO_TRIM_COUNT_WAIT(n=half) if half else "",
        words.AUDIO_TRIM_COUNT_BACK(n=back) if back else "",
    )
    undo = words.AUDIO_TRIM_UNDO_ACTIVITY() if trimmed else ""
    return words.AUDIO_TRIM_SO_FAR(parts=", ".join(part for part in parts if part), undo=undo)


def undo_title(count: int) -> str:
    return audio_words.SOUND_TRIM_UNDO(n=count) if count > 1 else words.AUDIO_TRIM_UNDO_TITLE()


def looked(state: str, result: Document, error: str) -> str:
    """One look in a sentence or two."""

    error = notice(error)
    if not result:
        return error or words.AUDIO_TRIM_EARLY()
    read = int(result.get("read") or 0) + int(result.get("reused") or 0)
    # The read counter includes attempts. Files the scan could not open were never attempted.
    unread = result.get("unread") or {}
    read = max(0, read - int(unread.get("unreadable", result.get("unreadable")) or 0))
    found = int(result.get("found") or 0)
    parts = [
        words.AUDIO_TRIM_CANCELLED() if state == "cancelled" else "",
        words.AUDIO_TRIM_FINDINGS(files=words.AUDIO_TRIM_COUNT_FILES(n=read), n=found),
    ]
    problems = int(result.get("unreadable") or 0) + int(result.get("not_checked") or 0)
    if problems:
        named = [name for name, _message in problems_of(result)]
        parts.append(
            words.AUDIO_TRIM_PROBLEM_EXAMPLE(n=problems, name=named[0])
            if named
            else words.AUDIO_TRIM_PROBLEM(n=problems)
        )
    away = int(result.get("unreachable") or 0)
    if away:
        parts.append(words.AUDIO_TRIM_AWAY(n=away))
    changed = int(result.get("changed_or_unavailable") or 0) - away
    if changed > 0:
        parts.append(words.AUDIO_TRIM_CHANGED(n=changed))
    if result.get("not_supported"):
        parts.append(words.AUDIO_TRIM_UNSUPPORTED(n=int(result["not_supported"])))
    parts.append(str(result.get("radio_check_message") or ""))
    parts.append(away_text(result))
    parts.append(error)
    return " ".join(part for part in parts if part)


def left_open(unread: Mapping[str, int], unreadable: int) -> LeftOpen:
    """The files that got no answer. ``unread``: by reason, as the looks tell them. ``unreadable``:
    the ones that could not be read, as the records have them now: a later look can have read
    them. Songs that a look left alone on purpose, and formats the tool can't cut, are not among
    them."""

    reasons = {
        UNREACHABLE: unread.get("unreachable", 0),
        UNREADABLE: unreadable,
        SCAN: unread.get("scan", 0),
        CHANGED: unread.get("changed", 0),
    }
    more = unread.get("not_checked", 0) + unread.get("not_reached", 0)
    return LeftOpen(sum(reasons.values()) + more, unread_reasons=reasons)


def problems_of(result: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The songs a look could not read or check, by file name, each with its reason."""

    return [
        (Path(str(item["path"])).name, str(item["message"]))
        for item in result.get("problems") or ()
    ]


def refusal(item: Mapping[str, Any]) -> str:
    return str(item.get("error") or item.get("message") or "")


def about_settings(items: Sequence[Mapping[str, Any]]) -> str:
    """What the settings lack for any trim, or nothing: it says nothing about the songs."""

    return next(
        (refusal(item) for item in items if item.get("reason") in _SETTINGS and refusal(item)), ""
    )


def can_wait(item: Mapping[str, Any]) -> bool:
    """0.9.10: whether a song that can't be trimmed now may be trimmed later: its folder comes
    back, its drive gets room, or another program lets go of it."""

    return item["status"] == "refused" and item.get("reason") not in _FOR_GOOD


def named(left: Mapping[str, str]) -> list[str]:
    """Songs (by path) that were left out, each by name with its reason."""

    return [f"{Path(path).name}: {why.rstrip('.')}." for path, why in left.items()]


def left_out(why: str) -> str:
    return words.TRIM_RESULT_LEFT(why=(why or words.AUDIO_TRIM_REFUSED()).rstrip("."))


def why_not(items: Sequence[Mapping[str, Any]]) -> str:
    """What the trim tool has against songs it was ready to trim before, or nothing."""

    refused = [item for item in items if item["status"] == "refused" and refusal(item)]
    if not refused:
        return ""
    for item in refused:
        if item.get("reason") in _SETTINGS:
            return refusal(item)
    first = f"{Path(str(refused[0]['path'])).name}: {refusal(refused[0])}"
    if len(refused) == 1:
        return first
    return words.AUDIO_TRIM_REFUSALS(n=len(refused), first=first)


def plain(error: str) -> str:
    """The first line of an error, without the name of its class: what happened."""

    error = audio_problem(error)
    first = re.sub(r"^\([\w.]+\)\s*", "", error.strip().partition("\n")[0]).rstrip(". ")
    return f"{first[:1].upper()}{first[1:]}." if first else ""


def _duration(reason: str, seconds: float) -> str:
    label = {
        "silence": words.AUDIO_TRIM_SILENCE_LENGTH,
        "previous_song": words.AUDIO_TRIM_PREVIOUS_LENGTH,
        "next_song": words.AUDIO_TRIM_NEXT_LENGTH,
    }.get(reason)
    duration = seconds_text(seconds)
    return label(seconds=duration) if label else f"{duration} s"


def change_rows(item: Mapping[str, Any], song: Mapping[str, Any]) -> list[ChangeRow]:
    """What the confirmation shows for one song: its length, and what goes at each end."""

    path = str(item["path"])
    name = song_name(song) if song else Path(path).name
    removed = item["removed"]
    before, after = float(item["length_before_seconds"]), float(item["length_after_seconds"])
    rows = [
        ChangeRow(name, words.AUDIO_TRIM_LENGTH(), _minutes(before), _minutes(after), tooltip=path)
    ]
    for side in _SIDES:
        seconds, reason = float(removed[f"{side}_seconds"]), removed[f"{side}_reason"]
        if not reason or seconds <= 0:
            continue
        overlap = float(song.get(f"overlap_{side}_seconds") or 0.0) if song else 0.0
        after_text = words.AUDIO_TRIM_REMOVED()
        if reason != "silence" and overlap >= 0.1:
            after_text = (
                words.AUDIO_TRIM_OVERLAP_START if side == "start" else words.AUDIO_TRIM_OVERLAP_END
            )(seconds=seconds_text(overlap))
        rows.append(
            ChangeRow(
                name,
                words.AUDIO_EDGE_START() if side == "start" else words.AUDIO_EDGE_END(),
                _duration(reason, seconds),
                after_text,
                tooltip=path,
            )
        )
    plan = item.get("plan") or {}
    for change in plan.get("tag_changes") or ():
        if change["action"] == "moved":
            said = [f"{audio_words.TRIM_MARKS_MOVED()}."]
            said += map(said_by_service, plan.get("notes") or ())
            rows.append(
                ChangeRow(name, audio_words.TRIM_MARKS(), None, " ".join(said), tooltip=path)
            )
            continue
        done = (
            words.AUDIO_TRIM_REMOVED()
            if change["action"] == "removed"
            else words.AUDIO_TRIM_NEW_LENGTH()
        )
        rows.append(ChangeRow(name, str(change["name"]), None, done, tooltip=str(change["reason"])))
    if item.get("library_note"):
        rows.append(
            ChangeRow(
                name, words.AUDIO_TRIM_REVIEW(), None, str(item["library_note"]), tooltip=path
            )
        )
    return rows


def to_hear(count: int) -> str:
    """Among several songs, the ones that only a person can judge."""

    if not count:
        return ""
    return words.AUDIO_TRIM_LISTEN_ONE() if count == 1 else words.AUDIO_TRIM_LISTEN_MANY(n=count)


def players(ready: Sequence[Mapping[str, Any]]) -> str:
    """How far off a cut MP3 is in a player that ignores its gapless header, or nothing."""

    found = [item["header_ignored"] for item in ready if item.get("header_ignored")]
    if not found:
        return ""
    start = max(one["silence_before_ms"] + one["old_audio_before_ms"] for one in found)
    end = max(one["old_audio_after_ms"] for one in found)
    return words.AUDIO_TRIM_GAPLESS(
        start=seconds_text(start / 1000, 2), end=seconds_text(end / 1000, 2)
    )


def to_scan(items: Sequence[Mapping[str, Any]]) -> list[str]:
    """The songs whose file is right while the Library has the old one, as when it was locked."""

    told = [item.get("registration") or {} for item in items]
    count = sum("error" in one or one.get("scan", "done") != "done" for one in told)
    if not count:
        return []
    return [words.AUDIO_TRIM_RESCAN(n=count)]


def _minutes(seconds: float) -> str:
    minutes, rest = divmod(round(seconds, 1), 60)
    value = f"{int(minutes)}:{rest:04.1f}"
    return value.replace(".", display_locale().decimalPoint()) if viewing_draft() else value


__all__ = [
    "about_settings",
    "change_rows",
    "left_open",
    "left_out",
    "looked",
    "named",
    "notice",
    "plain",
    "players",
    "problems_of",
    "refusal",
    "so_far",
    "to_hear",
    "to_scan",
    "why_not",
]
