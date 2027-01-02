"""The displayed words of Activity's rows for other programs and given-back approvals (0.9.9).

``activity_feed`` writes the same rows in English, for the search and the reports.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PureWindowsPath
from typing import Final

from beatneat.application.activity_feed import short_folder
from beatneat.application.playlist_addition_words import addition_words
from beatneat.application.program_activity import PROGRAM_UNDO_OPERATIONS, ProgramChange
from beatneat.db.playlist_versions import KeptPlaylist, kept_copies, kept_names
from beatneat.messages import Message
from beatneat.ui import review_messages as msg

_STATES: Final[dict[str, Message]] = {
    "open": msg.PLEX_PLAYLISTS_STATE_OPEN,
    "undo_open": msg.JRIVER_UNDO_OPEN,
    "kept": msg.PLEX_PLAYLISTS_STATE_KEPT,
    "gone": msg.M3U_GONE,
}
# How many playlists a repair names.
_NAMED: Final = 3


def program_words(change: ProgramChange) -> tuple[str, str]:
    """The title and the detail line of one row."""

    if change.source == "playlist_addition":
        title, detail = addition_words(change)
        said = _STATES[change.state]() if change.state in _STATES and change.state != "open" else ""
        return title, " · ".join(_plain(part) for part in (detail, said) if part)
    count, name = change.count, change.name
    finished = change.state not in {"open", "undo_open"}
    parts: list[str] = []
    match change.source:
        case "kodi_clean":
            title = f"Kodi · {msg.KODI_CLEAN()}"
            parts.append(name)
            if change.state == "superseded":
                parts.append(msg.ACTIVITY_KODI_SUPERSEDED())
            elif change.state == "uncertain":
                parts.append(msg.ACTIVITY_KODI_UNCERTAIN())
            elif finished:
                parts.append(msg.KODI_CLEAN_DONE(n=count))
        case "kodi_pictures":
            title = f"Kodi · {msg.KODI_PICTURES()}"
            parts += (name, msg.ACTIVITY_KODI_FORGOT(n=count))
        case "jriver_playlists" | "plex_removed_copies":
            program = "JRiver" if change.source == "jriver_playlists" else "Plex"
            title = f"{program} · {_plain(msg.JRIVER_REPAIRED(n=count))}"
            named = [item for item, _places in change.items]
            parts.append(", ".join(named[:_NAMED]) + ("…" if len(named) > _NAMED else ""))
            if change.failed:
                parts.append(msg.JRIVER_NOT_DONE(n=change.failed))
            if change.left:
                parts.append(msg.JRIVER_LEFT(n=change.left))
        case "jriver_copy":
            title = f"JRiver · {msg.ACTIVITY_PLAYLIST_COPY()} · {name}"
            if change.failed:
                parts.append(msg.ACTIVITY_COPY_FAILED())
            elif finished:
                parts.append(msg.PLEX_PLAYLISTS_SONGS(n=count))
        case "approval_restore":
            title = msg.ACTIVITY_GAVE_BACK(n=count)
            parts.append(msg.LOST_APPROVALS_NAME())
            if change.left:
                parts.append(msg.LOST_APPROVALS_STAYED(n=change.left))
        case "plex_repeats":
            title = _plain(msg.PLEX_REPEATS_DONE(n=count, title=name)) if finished else name
            parts.append(msg.TOOLS_CATALOG_PLEX_PLAYLIST_REPEATS_NAME())
        case "playlist_file":
            title = f"{msg.KODI_PLAYLISTS()} · {PureWindowsPath(name).name}"
            if change.state in {"done", "undone"}:
                parts.append(msg.PLEX_PLAYLISTS_DID_FILE())
            if finished:
                parts += (short_folder(name), *_kept_words(change.kept))
            if change.copy_unavailable:
                parts.append(msg.ACTIVITY_PLAYLIST_COPY_UNAVAILABLE())
        case _:
            title = _of_playlists(name)
            if finished:
                parts.append(
                    msg.PLEX_PLAYLISTS_DID_CREATE(n=count)
                    if change.before is None
                    else msg.PLEX_PLAYLISTS_DID_UPDATE(before=change.before, n=count)
                )
    if change.state in _STATES:
        parts.append(_STATES[change.state]())
    parts.append(change.note)
    if change.source not in PROGRAM_UNDO_OPERATIONS:
        parts.append(msg.TOOL_PAGE_NO_UNDO())
    return title, " · ".join(_plain(part) for part in parts if part)


def _kept_words(kept: Sequence[KeptPlaylist]) -> tuple[str, ...]:
    """0.9.11: the playlists a change left because another program had saved them."""

    if not kept:
        return ()
    copy = kept_copies(kept)
    said = msg.ACTIVITY_PLAYLIST_LEFT(names=kept_names(kept))
    return (said, msg.ACTIVITY_PLAYLIST_OLD(path=copy)) if copy else (said,)


def _of_playlists(name: str) -> str:
    return f"{msg.TOOLS_CATALOG_PLEX_PLAYLISTS_NAME()} · {name}"


def _plain(sentence: str) -> str:
    """A sentence as a part of a line, which has no full stop."""

    return sentence.removesuffix(".").removesuffix("。")


__all__ = ["program_words"]
