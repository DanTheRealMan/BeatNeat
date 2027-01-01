"""The playlists that an Undo leaves as they are, in words (0.9.10). Every page and Activity say
the same."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

from beatneat.ui import review_messages as msg
from beatneat.ui.window_text import folder_and_name

# How many playlists a sentence names before it only counts them.
_NAMED: Final = 3
# The playlists that have the song's line again, and that a person has to know of all the same.
_CHANGED: Final = {
    "playlist_placed": msg.LOOK_ALIKES_PLAYLISTS_PLACED,
    "playlist_own_lines": msg.LOOK_ALIKES_PLAYLISTS_OWN_LINES,
}


def playlists_left_words(results: Iterable[Mapping[str, Any]]) -> str:
    """0.9.10: the playlists that a restore leaves as they are, the first ones with their
    reasons ("": none)."""

    named = [each for result in results for each in result.get("playlists_left") or ()]
    count, left = _named_playlists(each for each in named if each.get("code") not in _CHANGED)
    words = [f"{msg.LOOK_ALIKES_PLAYLISTS_LEFT(n=count)} {left}."] if count else []
    for code, says in _CHANGED.items():
        if changed := {str(each.get("path")) for each in named if each.get("code") == code}:
            shown = [folder_and_name(path) for path in sorted(changed)[:_NAMED]]
            if len(changed) > _NAMED:
                shown.append(msg.LOOK_ALIKES_NOT_BACK_MORE(n=len(changed) - _NAMED))
            words.append(f"{says(n=len(changed))} {'; '.join(shown)}.")
    return " ".join(words)


def removal_left_words(removed: Iterable[Mapping[str, Any]]) -> str:
    """0.9.10: the playlists that something else saved while a song left its folder, and what to
    do ("": none)."""

    words = playlists_left_words(removed)
    return f"{words} {msg.DELETE_PLAYLIST_STAYS()}" if words else ""


def playlists_waiting_words(waiting: Iterable[Mapping[str, Any]]) -> str:
    """0.9.10: the playlists that a whole restore has to wait for, and that it works later."""

    count, named = _named_playlists(waiting)
    return f"{msg.LOOK_ALIKES_PLAYLISTS_WAIT(n=count)} {named}. {msg.LOOK_ALIKES_UNDO_LATER()}"


def _named_playlists(playlists: Iterable[Mapping[str, Any]]) -> tuple[int, str]:
    """How many playlists, and the first ones by name with the reason."""

    reasons = {
        "playlist_changed": msg.LOOK_ALIKES_PLAYLIST_CHANGED,
        "playlist_old_names": msg.LOOK_ALIKES_PLAYLIST_CHANGED,
        "playlist_missing": msg.LOOK_ALIKES_PLAYLIST_MISSING,
        "playlist_copy_missing": msg.LOOK_ALIKES_PLAYLIST_COPY_GONE,
        "playlist_busy": msg.LOOK_ALIKES_PLAYLIST_BUSY,
        "playlist_read_only": msg.LOOK_ALIKES_PLAYLIST_READ_ONLY,
        "playlist_folder_away": msg.LOOK_ALIKES_PLAYLIST_AWAY,
        "playlist_unfinished": msg.LOOK_ALIKES_PLAYLIST_UNFINISHED,
    }
    each_once: dict[str, str] = {}
    songs: dict[str, dict[str, None]] = {}
    kept: set[str] = set()
    for each in playlists:
        code = str(each.get("code"))
        if code == "playlist_not_needed":
            continue
        path = str(each.get("path"))
        each_once[path] = reasons.get(code, msg.LOOK_ALIKES_PLAYLIST_OUT_OF_REACH)()
        if code == "playlist_changed" and each.get("songs"):
            songs.setdefault(path, {})[str(each["songs"])] = None
            if each.get("kept_copy"):
                kept.add(path)
    for path, pairs in songs.items():
        reason = msg.LOOK_ALIKES_PLAYLIST_KEPT if path in kept else msg.LOOK_ALIKES_PLAYLIST_CHECK
        each_once[path] = reason(songs=", ".join(pairs))
    named = [
        msg.LOOK_ALIKES_NOT_BACK(name=folder_and_name(path), why=why)
        for path, why in list(each_once.items())[:_NAMED]
    ]
    if len(each_once) > _NAMED:
        named.append(msg.LOOK_ALIKES_NOT_BACK_MORE(n=len(each_once) - _NAMED))
    return len(each_once), "; ".join(named)


__all__ = ["playlists_left_words", "playlists_waiting_words", "removal_left_words"]
