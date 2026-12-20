"""Any folder a pattern gives is recognised again for every other song of the album (0.9.2).

Invented names with everything that makes names hard: years, brackets, forbidden signs, other
scripts, long titles and short limits. A folder that is not recognised could split an album."""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from beatneat.domain.naming import (
    FilenameLimits,
    NamingError,
    NamingMetadata,
    album_parts_of_folder,
    folder_key,
    genre_folder_key,
    render_relative_media_path,
)
from beatneat.domain.naming_parts import AlbumParts, parse_naming_pattern

WORDS = (
    "Harbour", "Low", "Tide", "(1969)", "1987", "- Live", "[Deluxe]", "AC/DC", "Señor", "海辺",
    "Don\N{RIGHT SINGLE QUOTATION MARK}t", "...", "The", "A.", "CON", "ééé", "-", "2001",
    "Vol. 2", "{x}", "<b>", "Night:Day", "Mr.",
)  # fmt: skip
PATTERNS = (
    "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3",
    "{album_artist}/<{year} - >{album}/{title}.mp3",
    "{album_artist}/<[{year}] >{album}/<{disc}-><{track} - >{title}.mp3",
    "<{genre}/>{album_artist}/{album}< [{year}]>/{title}.mp3",
    "{first_letter}/{album_artist}/{album}< ({year})>/{title}.mp3",
    "{album_artist}/<{year}/>{album}/{title}.mp3",
    "{album}< ({year}, {genre})>/{artist} - {title}.mp3",
    "{album_artist} - <{year} - >{album}/{title}.mp3",
    "{artist}/{album}< ({year})>/{title}.mp3",
    "{first_letter}/<{genre} - >{album_artist}/<{year} >{album}/<{year} - >{title}.mp3",
)
KNOWN = frozenset(map(genre_folder_key, ("Folk", "Hip-Hop/Rap", "Rock")))
LIMITS = (
    FilenameLimits(),
    FilenameLimits(relative_path_characters=120),
    FilenameLimits(relative_path_characters=160),
)


@pytest.mark.parametrize("pattern", PATTERNS)
def test_the_albums_other_songs_find_the_same_folder(pattern: str) -> None:
    chance = random.Random(pattern)

    def words() -> str:
        count = chance.choice((1, 2, 3, 5, 9, 20, 45))
        return " ".join(chance.choice(WORDS) for _ in range(count))

    for _ in range(80):
        album_artist, album, artist = words(), words(), words()
        limits = chance.choice(LIMITS)
        parts = AlbumParts(
            chance.choice((None, "1969", "1987")),
            chance.choice((None, "Folk", "Hip-Hop/Rap")),
            chance.choice(("A", None)),
        )
        first = NamingMetadata(album_artist, album, words(), 1, None, 3, None, artist, parts)
        other = NamingMetadata(album_artist, album, words(), None, None, 9, None, artist)
        try:
            placed = render_relative_media_path(
                pattern, first, source_suffix=".mp3", include_disc_when_single=False, limits=limits
            )
        except NamingError:
            continue
        folders = tuple(placed.parts[:-1])
        # The genre is one BeatNeat knows, or the one the album's songs have.
        known, own = (
            (KNOWN, ()) if chance.random() < 0.5 else (frozenset(), ("Folk", "Hip-Hop/Rap"))
        )
        found = album_parts_of_folder(
            parse_naming_pattern(pattern),
            other,
            folders,
            genres=own,
            letters=("A",),
            known_genres=known,
            limits=limits,
        )
        assert found is not None, folders
        joined = render_relative_media_path(
            pattern,
            replace(other, album_parts=found),
            source_suffix=".mp3",
            include_disc_when_single=False,
            limits=limits,
        )
        assert folder_key(tuple(joined.parts[:-1])) == folder_key(folders)
