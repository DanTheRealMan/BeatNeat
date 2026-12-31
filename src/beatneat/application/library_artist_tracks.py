"""Which tracks of your library carry an artist's name (0.9.10).

For a typed name that Plex doesn't have: Plex lists a track under its album artist, or under its
artist where the tags have no album artist. So an artist's *own* tracks are those, and every other
track that names the artist stands *elsewhere*, on an album of another artist.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.artist_names import LibrarySpellings, read_library_spellings
from beatneat.domain.artist_names import ArtistField, loose_spelling_key
from beatneat.domain.near_names import NearNames

_FIELDS: Final[tuple[ArtistField, ...]] = ("artist", "album_artist")


def artist_tracks(
    library: LibrarySpellings, spellings: Mapping[ArtistField, Iterable[str]]
) -> tuple[list[str], int]:
    """The files of an artist's own tracks, and how many others name the artist."""

    rows = {
        name: {
            index
            for spelling in spellings.get(name, ())
            for index in library.rows_by_value.get((name, spelling), ())
        }
        for name in _FIELDS
    }
    own = rows["album_artist"] | {
        index for index in rows["artist"] if not library.rows[index].album_artist
    }
    # By path, so an album's songs keep their order (a scan stores files as the disk lists them).
    paths = sorted((library.rows[index].path for index in own), key=str.casefold)
    return paths, len(rows["artist"] - own)


class ArtistTracks:
    """The tracks of any name, in whichever spelling (case, accents, "The", "&" or "and")."""

    def __init__(self, library: LibrarySpellings) -> None:
        self._library = library
        self._spellings: dict[str, dict[ArtistField, list[str]]] = defaultdict(dict)
        for name in _FIELDS:
            for spelling in library.counts[name]:
                key = loose_spelling_key(spelling)
                self._spellings[key].setdefault(name, []).append(spelling)

    def of(self, name: str) -> tuple[list[str], int]:
        """The files of its own tracks, and how many others name it."""

        return artist_tracks(self._library, self._spellings.get(loose_spelling_key(name), {}))


def names_like(
    session_factory: sessionmaker[Session], name: str, *, intake_folders: Sequence[str]
) -> tuple[bool, tuple[str, ...]]:
    """Whether the Library has an artist of this name, in whichever spelling, and if not up to
    three of its artists whose names look like it. Nothing is sent anywhere."""

    counts = read_library_spellings(session_factory, intake_folders=intake_folders).counts
    names = dict.fromkeys(spelling for field in _FIELDS for spelling in counts[field])
    wanted = loose_spelling_key(name)
    if any(loose_spelling_key(one) == wanted for one in names):
        return True, ()
    return False, NearNames(names).of(name)


__all__ = ["ArtistTracks", "artist_tracks", "names_like"]
