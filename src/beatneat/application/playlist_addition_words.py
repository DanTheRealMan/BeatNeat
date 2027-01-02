"""What Activity says of songs that BeatNeat added to playlists (0.9.13).

One click is one row, also for several playlists or programs. ``say`` renders a message: in the
language of the window, or in English for the search, the reports and the automation tools.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import PureWindowsPath
from typing import Final

from beatneat.application.playlist_additions import added_paths
from beatneat.application.program_activity import AddedSongs, ProgramChange
from beatneat.db.playlist_additions import Document, Entries
from beatneat.messages import Catalog, Message
from beatneat.ui import messages_playlist_additions as words

type Say = Callable[..., str]

ENGLISH: Final[Say] = Catalog("en").render
PROGRAMS: Final = {
    "plex": "Plex",
    "jellyfin": "Jellyfin",
    "emby": "Emby",
    "jriver": "JRiver",
    "kodi": "Kodi",
    "navidrome": "Navidrome",
}
# How many playlists and songs a line names.
_NAMED: Final = 3


def shown(message: Message, /, **values: object) -> str:
    return message(**values)


def song_names(paths: Sequence[str]) -> str:
    """The first songs of a list, and how many more there are."""

    names = [PureWindowsPath(path.replace("/", "\\")).name or path for path in paths]
    more = f" (+{len(names) - _NAMED:,})" if len(names) > _NAMED else ""
    return ", ".join(names[:_NAMED]) + more


def place_name(songs: AddedSongs, say: Say = shown) -> str:
    """A playlist with its program: Road Songs (Plex)."""

    program = PROGRAMS.get(songs.program)
    return f"{songs.playlist} ({program or say(words.ADDED_FILE)})"


def addition_words(change: ProgramChange, say: Say = shown) -> tuple[str, str]:
    """The title and the detail line of one row."""

    lists = change.additions
    parts: list[str] = []
    if len(lists) == 1:
        (only,) = lists
        arrived = only.state not in {"open", "uncertain"}
        title = (
            say(words.ADDED_TO, n=only.count, name=only.playlist)
            if arrived or only.count
            else say(words.ADDED_OPEN, name=only.playlist)
        )
        parts.append(PROGRAMS.get(only.program) or say(words.ADDED_FILE))
    else:
        title = say(words.ADDED_LISTS, n=len(lists))
        named = [
            say(words.ADDED_LIST, n=songs.count, name=place_name(songs, say))
            for songs in lists[:_NAMED]
        ]
        parts += (*named, *(["…"] if len(lists) > _NAMED else []))
    for message, count in (
        (words.ADDED_ALREADY, sum(songs.already for songs in lists)),
        (words.ADDED_UNKNOWN, sum(songs.unknown for songs in lists)),
        (words.ADDED_SHORT, sum(songs.short for songs in lists)),
    ):
        if count:
            parts.append(say(message, n=count))
    if any(songs.state == "uncertain" for songs in lists):
        parts.append(say(words.ADDED_UNSURE))
    if any(songs.state == "open" for songs in lists):
        parts.append(say(words.ADDED_WAITS))
    if any(songs.state == "undo_open" and songs.program == "jriver" for songs in lists):
        parts.append(say(words.ADDED_MISSING))
    return title, " · ".join(parts)


def song_lines(songs: AddedSongs, plan: Document, entries: Entries) -> list[tuple[str, Message]]:
    """Each song of an addition, in the order of the click, and what became of it. ``entries``: the
    songs that arrived."""

    there = {item for _entry, item in entries}
    said: dict[str, Message] = {}
    for path, item in zip(added_paths(plan), plan["items"], strict=False):
        if item in there:
            said[path] = words.ADDED_SONG
        elif songs.state not in {"open", "uncertain"}:
            said[path] = words.ADDED_SONG_SHORT
    said.update(dict.fromkeys(plan["already"], words.ADDED_SONG_ALREADY))
    said.update(dict.fromkeys(plan["unknown"], words.ADDED_SONG_UNKNOWN))
    return [(path, said[path]) for path in dict.fromkeys(plan["request"]["paths"]) if path in said]


__all__ = ["ENGLISH", "addition_words", "place_name", "shown", "song_lines", "song_names"]
