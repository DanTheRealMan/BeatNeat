"""Every genre BeatNeat knows, as a file or folder name spells it (0.9.2).

The MusicBrainz genres, the Discogs styles and the spellings the settings' defaults merge. Tag
values that are no genre, such as "Music" or "Other", are not among them, and neither is the name
of an intake folder: so a naming pattern's genre is told from any other word.
"""

from __future__ import annotations

import re
from functools import cache
from typing import Final

from beatneat.domain.genre_vocabulary import DEFAULT_MERGES
from beatneat.domain.naming import genre_folder_key

_LISTED: Final = re.compile(r"\s*[;,]\s*")


@cache
def known_genres() -> frozenset[str]:
    """The genres as ``naming.genre_folder_key`` writes them."""

    from beatneat.application.genre_history.families import bundled_family_map

    merged = (side for line in DEFAULT_MERGES if "*" not in line for side in line.split("="))
    return frozenset(map(genre_folder_key, (*bundled_family_map().genre_names, *merged)))


def is_known_genre(text: str) -> bool:
    """Whether ``text`` of a file name is a genre, or a list such as "Folk; Rock".

    "Hip-Hop/Rap" stands there as "Hip-Hop_Rap", and "_" may have been read as a space.
    """

    names = [name for part in _LISTED.split(text) if (name := _spoken(genre_folder_key(part)))]
    return bool(names) and all(name in _spoken_genres() for name in names)


@cache
def _spoken_genres() -> frozenset[str]:
    return frozenset(map(_spoken, known_genres()))


def _spoken(key: str) -> str:
    return " ".join(key.replace("_", " ").split())


__all__ = ["is_known_genre", "known_genres"]
