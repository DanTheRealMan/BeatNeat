"""What the Genres page says of a check, a track and a repair (0.9.9: out of ``genres_page.py``).

Plain functions of the service's answers: no widget, no state.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.application.job_progress import (
    ETA_MIN_FRACTION,
    ETA_MIN_ITEMS,
    duration_left_text,
    eta_text,
)
from beatneat.application.job_progress import progress_text as shared_progress_text
from beatneat.domain.genre_hierarchy import HIERARCHY_REASON
from beatneat.domain.genre_restore import REASON_LABELS
from beatneat.messages import Message, display_date, display_number, viewing_draft
from beatneat.ui import messages_progress as timing
from beatneat.ui import review_messages as words
from beatneat.ui.tool_left_open import LeftOpen
from beatneat.ui.write_results import files_in_doubt

HIERARCHY_HOLDS: Final = {
    "content_label": words.GENRE_HOLD_CONTENT,
    "genre_rules": words.GENRE_HOLD_RULES,
    "one_genre": words.GENRE_HOLD_SINGLE,
}
# The group of the tracks that no repair writes (``application/genre_repair.groups``).
LEFT_ALONE: Final = "left_alone"
# 0.8.36 part LM: how a list of genres reads in the window.
GENRE_JOINER: Final = " · "
_REASON_MESSAGES: Final = {
    "junk": words.GENRE_REASON_JUNK,
    "missing": words.GENRE_REASON_MISSING,
    "spelling": words.GENRE_REASON_SPELLING,
    "merge": words.GENRE_REASON_MERGE,
    "list": words.GENRE_REASON_LIST,
    "descriptor": words.GENRE_REASON_DESCRIPTOR,
    "holiday": words.GENRE_REASON_HOLIDAY,
    "refused": words.GENRE_REASON_REFUSED,
    "lost": words.GENRE_REASON_LOST,
    "hierarchy": words.GENRE_REASON_HIERARCHY,
}
_SOURCE_MESSAGES: Final = {
    "backups": words.GENRE_SOURCE_BACKUPS,
    "mirrors": words.GENRE_SOURCE_MIRRORS,
    "spelling": words.GENRE_SOURCE_SPELLING,
    "merge": words.GENRE_SOURCE_MERGE,
    "value": words.GENRE_SOURCE_VALUE,
    "album_title": words.GENRE_SOURCE_ALBUM,
    "none": words.GENRE_SOURCE_NONE,
    "musicbrainz_hierarchy": words.GENRE_SOURCE_TREE,
}
# Only complete built-in explanations are recognized. Leave other recorded notes whole.
_NOTES: Final = {
    note.text: note
    for note in (
        words.GENRE_TREE_NOTE,
        words.GENRE_STYLE_NOTE,
        words.GENRE_NOTE_MERGE,
        words.GENRE_NOTE_SPELLING,
        words.GENRE_NOTE_ID3,
        words.GENRE_NOTE_NONE,
        words.GENRE_NOTE_FALLBACK,
        words.GENRE_NOTE_REFUSED,
        words.GENRE_NOTE_ONE,
        words.GENRE_NOTE_HOLIDAY,
    )
}


def label_of(key: str, labels: Mapping[str, str]) -> str:
    messages = (
        _REASON_MESSAGES
        if labels is REASON_LABELS or labels is HIERARCHY_REASON
        else _SOURCE_MESSAGES
    )
    source = labels.get(key, key)
    message = messages.get(key)
    return message() if message and message.text == source else source


def counts_of(counts: Mapping[str, int], labels: Mapping[str, str]) -> str:
    return ", ".join(
        f"{label_of(key, labels)} {display_number(value)}" for key, value in counts.items()
    )


def duration_text(seconds: float) -> str:
    """'1 h 20 min', '12 min', 'under a minute' (the shared words without "about … left")."""

    if seconds < 30:
        return words.HOME_UNDER_MINUTE()
    text = duration_left_text(max(60.0, seconds))
    return text.removeprefix("about ").removesuffix(" left")


def progress_text(
    done: int,
    total: int,
    active_seconds: float,
    *,
    noun: str = "files",
    live: bool = False,
    now: datetime | None = None,
) -> str:
    """'31,700 of 85,738 files done · 37% · about 1 h 20 min left · done around 15:40'.

    The share is of the whole scope counted before the work started; the time left is
    ``active_seconds`` (elapsed, paused time left out) / share done x share left, and
    "Estimating…" until about 3% or 20 items are done (0.8.61, the shared rule)."""

    if total <= 0:
        if viewing_draft():
            from beatneat.ui.home_running import _unit

            return words.GENRE_EMPTY_PROGRESS(unit=_unit(noun))
        return f"0 of 0 {noun}"
    fraction = min(max(done / total, 0.0), 1.0)
    if viewing_draft():
        from beatneat.ui.home_running import _progress, eta_words

        text = _progress(done, total, noun, live=live)
    else:
        text = shared_progress_text(done, total, noun, live=live)
    measuring = words.HOME_ESTIMATING() if viewing_draft() else timing.MEASURING()
    if 0 < fraction < 1 and active_seconds > 0:
        if fraction < ETA_MIN_FRACTION and done < ETA_MIN_ITEMS:
            return f"{text} · {measuring}"
        left = active_seconds / fraction * (1 - fraction)
        estimate = eta_words(left, now) if viewing_draft() else eta_text(left, now=now)
        text += f" · {estimate}"
    elif fraction < 1:
        text += f" · {measuring}"
    return text


def evidence_text(row: Mapping[str, Any]) -> str:
    """One line of a row's evidence: the release a MusicBrainz genre comes from, the mirror copy
    or backup a genre was read from, the rule behind a merge or spelling."""

    evidence = row.get("evidence") or {}
    if not isinstance(evidence, Mapping):
        return ""
    source = row.get("source")
    if source == "musicbrainz":
        release = evidence.get("release") or words.GENRE_RECORDING()
        date = evidence.get("release_date")
        return f"MusicBrainz: {release}" + (f" ({str(date)[:4]})" if date else "")
    if source == "mirrors":
        return words.GENRE_MIRROR(path=str(evidence.get("mirror") or evidence.get("path") or ""))
    if source == "backups":
        if evidence.get("kind") == "lost":
            # 0.8.37 part QX: genres an older write lost.
            lost = ", ".join(str(item) for item in evidence.get("lost") or ())
            recorded = str(evidence.get("occurred_at") or "")
            if not recorded:
                return words.GENRE_LOST(genres=lost)
            day = recorded[:10]
            if viewing_draft():
                try:
                    stamp = datetime.fromisoformat(recorded)
                except ValueError:
                    pass  # Keep the recorded fallback for older entries.
                else:
                    if len(recorded) > 10:
                        if stamp.tzinfo is None:
                            stamp = stamp.replace(tzinfo=UTC)
                        stamp = stamp.astimezone()
                    day = display_date(stamp.date())
            return words.GENRE_LOST_ON(day=day, genres=lost)
        if evidence.get("kind") == "journal":
            return words.GENRE_JOURNAL()
        return words.GENRE_BACKUP(path=str(evidence.get("backup") or ""))
    if evidence.get("kind") == "most_applicable":
        order = ", ".join(str(item) for item in evidence.get("order") or ())
        return words.GENRE_ORDER(genres=order)
    note = str(evidence.get("note") or "")
    sentence = note[:1].upper() + note[1:]
    message = _NOTES.get(sentence)
    return message() if message else sentence


def backup_size(value: int) -> str:
    if 0 < value < 100_000:
        return words.GENRES_TINY()
    if value < 100_000_000:
        return words.GENRES_MB(size=display_number(value / 1e6, decimals=1))
    return words.GENRES_GB(size=display_number(value / 1e9, decimals=1))


def recovery_text(recovery: Mapping[str, Any] | None) -> str:
    """The backups' space in the recovery folder."""

    if not recovery:
        return ""
    needed = int(recovery.get("backup_bytes_needed") or 0)
    text = words.GENRES_BACKUPS(size=backup_size(needed))
    if recovery.get("folder_bytes_now") is not None:
        occupied = int(recovery["folder_bytes_now"])
        parts = [words.GENRES_OCCUPIED(size=backup_size(occupied))]
        if limit := recovery.get("limit_bytes"):
            parts.append(words.GENRES_LIMIT(size=backup_size(int(limit))))
        free = recovery.get("volume_free_bytes")
        if free is not None:
            parts.append(words.GENRES_FREE(size=backup_size(int(free))))
        text += " (" + ", ".join(parts) + ")"
    if recovery.get("fits") is False:
        return text + ". " + words.GENRE_FULL()
    return text + "."


def read_text(result: Mapping[str, Any]) -> str:
    """0.8.36 part LM: what Read every genre found, in plain words."""

    stored = int(result.get("stored") or 0)
    several = int(result.get("several_genres") or 0)
    remaining = int(result.get("remaining") or 0)
    if not int(result.get("selected") or 0):
        return words.GENRE_ALL_READ()
    parts = [words.GENRE_READ_RESULT(count=stored, several=several)]
    if remaining:
        parts.append(words.GENRE_READ_LEFT(n=remaining))
    parts.append(words.GENRES_READ_NEXT())
    return " ".join(parts)


def _stat(plan: Mapping[str, Any], name: str) -> int:
    return int((plan.get("stats") or {}).get(name) or 0)


def _open(plan: Mapping[str, Any]) -> list[tuple[Message, int, bool]]:
    """What a check left open: its words, the number, and whether it was checked (it is not
    right, but no repair writes it)."""

    order = plan.get("kind") == "hierarchy"
    stopped = plan.get("status") == "stopped"
    left = _stat(plan, "total") - _stat(plan, "examined") if order else _stat(plan, "not_reached")
    kept = (plan.get("groups") or {}).get(LEFT_ALONE) or {}
    counts = [
        (words.GENRES_NOT_REACHED, left if stopped else 0, False),
        (words.GENRES_FILES_UNREAD, _stat(plan, "files_unread"), False),
        (words.TAGS_NOT_AT_SCAN, _stat(plan, "out_of_reach_count"), False),
        (
            words.GENRE_REQUIRED if order else words.GENRES_FIRST_ONLY,
            _stat(plan, "read_required"),
            False,
        ),
        (words.GENRES_MISSING_OUT, _stat(plan, "missing_left_out"), True),
        (words.GENRES_UNWRITABLE, _stat(plan, "unwritable"), True),
        (words.GENRES_SILENT, _stat(plan, "mirror_lookup_failures"), False),
        (words.GENRES_STAY, int(kept.get("files") or 0), True),
    ]
    return [(text, count, checked) for text, count, checked in counts if count > 0]


def unchecked_lines(plan: Mapping[str, Any]) -> list[str]:
    """What a check left open, each with its number and the reason."""

    lines = [text(n=count).rstrip(".") + "." for text, count, _checked in _open(plan)]
    return [words.GENRES_PART(), *lines] if plan.get("status") == "stopped" else lines


def left_open(plan: Mapping[str, Any]) -> LeftOpen:
    """The same as the two numbers of the shared tool page. MusicBrainz counts once, however
    many questions it did not answer."""

    counts = [
        (1 if text is words.GENRES_SILENT else count, checked)
        for text, count, checked in _open(plan)
    ]
    return LeftOpen(
        sum(count for count, checked in counts if not checked),
        sum(count for count, checked in counts if checked),
    )


def all_clear(plan: Mapping[str, Any]) -> bool:
    """Whether every track was checked, so that finding nothing says that all is fine."""

    ended = plan.get("status") != "stopped"
    return ended and bool(_stat(plan, "examined")) and not left_open(plan)


def nothing_found(plan: Mapping[str, Any]) -> str:
    """The headline of a check that found nothing to repair."""

    if all_clear(plan):
        # Each check answers for what it looked at only.
        return (
            words.GENRES_ORDER_CLEAN() if plan.get("kind") == "hierarchy" else words.GENRE_CLEAN()
        )
    if plan.get("status") == "stopped":
        return words.TOOL_RUN_NONE_YET()
    if checked := _stat(plan, "examined"):
        return words.GENRES_NONE_IN(n=checked)
    return words.GENRES_NO_TRACKS()


def result_text(result: Mapping[str, Any], *, cancelled: bool = False) -> str:
    """The finished line of a repair (``cancelled``: a Cancel ended it, so nothing is left to
    continue)."""

    written = int(result.get("written") or 0)
    remaining = int(result.get("remaining") or 0)
    parts = [words.GENRE_WRITTEN(n=written)]
    outcomes = result.get("outcomes") or {}
    changed = int(outcomes.get("changed_since_preview") or 0)
    if changed:
        parts.append(words.GENRE_CHANGED_PREVIEW(n=changed))
    # A file that could not be put back is not one of those that merely failed.
    if doubt := files_in_doubt(result):
        parts.append(words.TOOL_FILES_IN_DOUBT(n=doubt))
    failed = int(outcomes.get("failed") or 0) - doubt
    if failed > 0:
        parts.append(words.GENRE_FAILED(n=failed))
    # 0.8.x (unreleased; over_long_paths): renamed to fit, and left out with a reason.
    fitted = int(result.get("renamed_to_fit_count") or 0)
    if fitted:
        parts.append(words.GENRE_FITTED(n=fitted))
    refused = int(result.get("refused_count") or 0) - changed
    if refused > 0:
        parts.append(words.GENRE_EXCLUDED(n=refused))
    if result.get("status") == "stopped" and cancelled and result.get("resume"):
        parts.append(words.GENRE_CANCELLED(n=remaining))
    elif result.get("status") == "stopped" and remaining:
        parts.append(words.GENRE_PAUSED(n=remaining))
        if result.get("stop_reason") == "recovery_capacity":
            parts.append(words.GENRE_CAPACITY())
    if (result.get("undo") or {}).get("available", True):
        parts.append(words.GENRE_UNDO_INFO())
    return " ".join(parts)


__all__ = [
    "GENRE_JOINER",
    "HIERARCHY_HOLDS",
    "LEFT_ALONE",
    "all_clear",
    "counts_of",
    "duration_text",
    "evidence_text",
    "label_of",
    "left_open",
    "nothing_found",
    "progress_text",
    "read_text",
    "recovery_text",
    "result_text",
    "unchecked_lines",
]
