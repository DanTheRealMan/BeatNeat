"""What a playlist's songs are spread by (0.9.11): the artist, album, genre, decade or mood.

Two spellings of one act are one group, named as most of its songs name it. An artist's guests
and later partners are ``also`` names, so they are kept apart where that costs nothing. Inside an
artist the albums take turns; inside any other group the artists do.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence

from beatneat.application.playlist_contract import PlaylistEntry, PlaylistReading, SongFacts
from beatneat.domain.artist_names import loose_spelling_key, split_featured_credit
from beatneat.domain.playlist_arrange import PlaylistSong
from beatneat.domain.spelling_splits import joint_credit_acts


def _acts(credit: str | None) -> tuple[str, ...]:
    return joint_credit_acts(credit) or ((credit,) if credit else ())


def _artist_names(credit: str | None) -> tuple[str, tuple[str, ...]]:
    """The whole credit without its guests, and every act it names, the first one first."""

    clean = " ".join((credit or "").split())
    featured = split_featured_credit(clean)
    if featured is None:
        return clean, _acts(clean)
    return featured.primary, (*_acts(featured.primary), *_acts(featured.guest))


def _album_key(entry: PlaylistEntry) -> str | None:
    """An album is its title and its artist: many artists have a "Greatest Hits"."""

    if not entry.album or not entry.album.strip():
        return None
    _name, acts = _artist_names(entry.album_artist or entry.artist)
    return f"{loose_spelling_key(entry.album)}\0{loose_spelling_key(acts[0]) if acts else ''}"


def _named(keys: Sequence[str | None], names: Sequence[str]) -> dict[str, str]:
    """Each group's name: the one most of its songs have (the first of several). Two groups
    never share a name, or they would be one for the engine."""

    counted: defaultdict[str, Counter[str]] = defaultdict(Counter)
    for key, name in zip(keys, names, strict=True):
        if key is not None:
            counted[key][name] += 1
    named: dict[str, str] = {}
    taken: set[str] = set()
    for key, spelled in counted.items():
        base = name = spelled.most_common(1)[0][0]
        number = 2
        while name in taken:
            name, number = f"{base} ({number})", number + 1
        named[key] = name
        taken.add(name)
    return named


def grouped_songs(
    entries: Sequence[PlaylistEntry],
    groups: Sequence[tuple[str | None, str]],
    also: Iterable[tuple[str, ...]],
    within: Iterable[str | None],
) -> SongFacts:
    """The engine's songs from each entry's (group key, name), its other keys and its part."""

    keys = [key for key, _name in groups]
    named = _named(keys, [name for _key, name in groups])
    songs = tuple(
        PlaylistSong(
            entry.repeat_key,
            None if key is None else named[key],
            tuple(dict.fromkeys(named.get(other, other) for other in others if other != key)),
            part,
        )
        for entry, key, others, part in zip(entries, keys, also, within, strict=True)
    )
    return SongFacts(songs, sum(key is None for key in keys))


def artist_facts(entries: Sequence[PlaylistEntry]) -> SongFacts:
    groups: list[tuple[str | None, str]] = []
    also: list[tuple[str, ...]] = []
    for entry in entries:
        name, acts = _artist_names(entry.artist)
        keys = [key for act in acts if (key := loose_spelling_key(act))]
        groups.append((keys[0], name) if keys else (None, ""))
        also.append(tuple(keys[1:]))
    return grouped_songs(entries, groups, also, map(_album_key, entries))


def _artist_parts(entries: Sequence[PlaylistEntry]) -> list[str | None]:
    return [song.group for song in artist_facts(entries).songs]


def album_facts(entries: Sequence[PlaylistEntry]) -> SongFacts:
    groups = [(_album_key(entry), entry.album or "") for entry in entries]
    return grouped_songs(entries, groups, [()] * len(entries), [None] * len(entries))


def value_facts(entries: Sequence[PlaylistEntry], values: Mapping[int, Sequence[str]]) -> SongFacts:
    """Genres, decades or moods by Library number, the main one first. A song outside the
    Library has none that BeatNeat knows."""

    rows = [
        tuple(value for value in values.get(entry.song, ()) if value.strip())
        if isinstance(entry.song, int)
        else ()
        for entry in entries
    ]
    groups = [(row[0].casefold(), row[0]) if row else (None, "") for row in rows]
    also = [tuple(value.casefold() for value in row[1:]) for row in rows]
    return grouped_songs(entries, groups, also, _artist_parts(entries))


def reading_facts(
    reading: PlaylistReading, spread_by: str, values: Mapping[int, Sequence[str]] | None = None
) -> SongFacts:
    """The facts of a whole reading. ``values`` are needed for genre, decade and mood."""

    if spread_by == "artist":
        return artist_facts(reading.entries)
    if spread_by == "album":
        return album_facts(reading.entries)
    return value_facts(reading.entries, values or {})


__all__ = ["album_facts", "artist_facts", "grouped_songs", "reading_facts", "value_facts"]
