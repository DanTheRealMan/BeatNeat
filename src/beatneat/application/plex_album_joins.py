"""Which album already in Plex a song joins when a sync changes its album or album artist (0.9.10).

A merge has no Undo in Plex, so BeatNeat lets a song into an album that was there before only when
the song's confirmed row named that album. The page writes the row and the service does the merge:
both ask here, and both mean the album by its key.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final, NamedTuple

# What Plex shows for an album without a title.
UNTITLED: Final = frozenset({"[unknown album]", "unknown album"})


class Joined(NamedTuple):
    """The album that a song joins, and the places of its songs in the comparison.

    ``album`` is "" when the comparison has several albums of this name: then ``songs`` has the
    songs of all of them, the row names none, and the song stays apart from each."""

    album: str
    songs: tuple[int, ...]


def folded(value: object) -> str:
    return " ".join(value.split()).casefold() if isinstance(value, str) else ""


def full_date(value: object) -> str:
    """A date as Plex completes it: a year or a month begins on its first day."""

    clean = value.strip() if isinstance(value, str) else ""
    return clean + {4: "-01-01", 7: "-01"}.get(len(clean), "")


def expected_tags(item: Mapping[str, Any]) -> Mapping[str, Any]:
    tags = item.get("effective_expected") or item.get("expected")
    return tags if isinstance(tags, Mapping) else {}


def release_of(item: Mapping[str, Any]) -> tuple[str, str]:
    """The album a file says it is of: its album artist and its album."""

    tags = expected_tags(item)
    return folded(tags.get("album_artist")), folded(tags.get("album"))


def places_of(item: Mapping[str, Any]) -> frozenset[str]:
    """The folder and the date of a file: two albums of one name that share either are one."""

    folder = str(PureWindowsPath(str(item.get("source_path") or "")).parent).casefold()
    return frozenset({f"in {folder}", f"on {folded(expected_tags(item).get('date'))}"} - {"on "})


def album_in_plex(item: Mapping[str, Any]) -> str:
    """The album of Plex that holds the song now ("": none)."""

    key = item.get("artwork_rating_key")
    return key.strip() if isinstance(key, str) else ""


def untitled_in_plex(item: Mapping[str, Any]) -> bool:
    """Whether Plex has no title for the album that holds the song: its songs are no album."""

    differences = item.get("differences")
    if not isinstance(differences, Mapping) or "album" not in differences:
        return False
    values = differences["album"]
    current = values[1] if isinstance(values, tuple | list) and len(values) == 2 else ""
    return folded(current) in {"", *UNTITLED}


def album_joins(
    items: Sequence[Mapping[str, Any]], moving: Mapping[int, tuple[str, str]]
) -> dict[int, Joined]:
    """What each of the ``moving`` songs (``{its place: the album it moves to}``) joins."""

    wanted = {release for release in moving.values() if all(release)}
    there: dict[tuple[str, str], dict[str, list[int]]] = {}
    for index, item in enumerate(items if wanted else ()):
        if index in moving or (release := release_of(item)) not in wanted:
            continue
        if held := album_in_plex(item):
            there.setdefault(release, {}).setdefault(held, []).append(index)
    # Read once for each album: its folders and its dates.
    about = {
        held: frozenset().union(*(places_of(items[one]) for one in songs))
        for albums in there.values()
        for held, songs in albums.items()
    }
    several = {
        release: tuple(sorted(one for songs in albums.values() for one in songs))
        for release, albums in there.items()
        if len(albums) > 1
    }
    single = {
        release: Joined(held, tuple(songs))
        for release, albums in there.items()
        if len(albums) == 1
        for held, songs in albums.items()
    }
    found: dict[int, Joined] = {}
    for index, release in moving.items():
        own, places = album_in_plex(items[index]), places_of(items[index])
        # A sync joins an album that shares the folder or the date.
        if not any(
            held != own and not places.isdisjoint(about[held]) for held in there.get(release, ())
        ):
            continue
        found[index] = single.get(release) or Joined("", several[release])
    return found


__all__ = [
    "UNTITLED",
    "Joined",
    "album_in_plex",
    "album_joins",
    "expected_tags",
    "folded",
    "full_date",
    "places_of",
    "release_of",
    "untitled_in_plex",
]
