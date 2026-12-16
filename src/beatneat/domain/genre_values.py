"""Several genres per track: how each format stores them, read and written (0.8.36 part LM).

Rulings (dp)-(dr) let a track carry several genres (``genre_values`` = ``multiple``). The file
formats store several genres differently:

* **ID3v2.4** (MP3, MP2): one TCON frame with several values, separated by NUL characters.
* **ID3v2.3**: no list of its own. Taggers join the genres with "/" (the separator ID3v2.3 gives
  other text frames) or ";".
* **Vorbis comments** (FLAC, Ogg): one GENRE field per genre.
* **MP4/M4A**: several values in the ``©gen`` atom (the numeric ``gnre`` atom holds one ID3v1
  code; Mutagen reads it as a ``©gen`` name and never writes it back).
* **WMA**: several ``WM/Genre`` attributes.
* **APEv2**: one Genre item holding several values, separated by NUL characters.

**Reading.** Every reader keeps the file's genre values in order (``genres``): the container's
values, each split at ";" and NUL. ";" never belongs to a genre name, so it always separates. "/"
does not split on reading: "Hip-Hop/Rap", "R&B/Soul" and "Religious/Nature" are single genre names.
The genre policy tells a joined list ("Rock/Pop/Soul") from such a name when it classifies the
value (``GenrePolicy.parts``). ``genre`` stays the first stored value, exactly as before, so a
reader of "the first genre" works unchanged.

**Writing** (``genre_multi_value_format``). Plex reads embedded genres through ffmpeg and splits
the text it gets back at ";", never at "/". Since Plex Media Server 1.40 it also reads ID3v2.4's
NUL-separated values. Repeated MP4 values were read only from 1.43.2, and repeated WMA attributes
are not known to be read. So the default, ``plex``, writes:

==========  =========================  ===========================  ====================
Container   ``plex`` (default)          ``separate``                 ``semicolon``
==========  =========================  ===========================  ====================
ID3v2.4     separate values (NUL)      separate values (NUL)        one value, ";"
ID3v2.3     one value joined with ";"  one value joined with "/"    one value, ";"
Vorbis      one GENRE field per genre  one GENRE field per genre    one field, ";"
MP4         one value joined with ";"  several ``©gen`` values      one value, ";"
WMA         one value joined with ";"  several ``WM/Genre``         one value, ";"
APEv2       one item, several values   one item, several values     one value, ";"
==========  =========================  ===========================  ====================

A joined value never has spaces around its separators: Plex has been reported to keep the space
("Rock" and " Rock" as two genres). A "/"-joined write of a genre whose name contains "/" is
written with ";" instead, so it reads back as the same genres. A joined value never starts with
a genre that starts with a digit ("80s;Rock" is written "Rock;80s"): ffmpeg reads such a text as
an ID3v1 genre code.

This module is pure.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final, Literal

type GenreMultiValueFormat = Literal["plex", "separate", "semicolon"]
type GenreContainer = Literal["id3v24", "id3v23", "vorbis", "mp4", "asf", "ape"]
type GenreValueForm = Literal["separate", "semicolon", "slash"]

GENRE_MULTI_VALUE_FORMATS: Final[tuple[GenreMultiValueFormat, ...]] = (
    "plex",
    "separate",
    "semicolon",
)
DEFAULT_GENRE_MULTI_VALUE_FORMAT: Final[GenreMultiValueFormat] = "plex"
GENRE_CONTAINERS: Final[tuple[GenreContainer, ...]] = (
    "id3v24",
    "id3v23",
    "vorbis",
    "mp4",
    "asf",
    "ape",
)
# At most this many genres in one write (the ID3 writer's limit for a frame's values).
MAX_WRITTEN_GENRES: Final = 64
MAX_GENRE_NAME_LENGTH: Final = 1_024
_SPLIT: Final = re.compile(r"[;\x00]")

_FORMS: Final[dict[GenreMultiValueFormat, dict[GenreContainer, GenreValueForm]]] = {
    "plex": {
        "id3v24": "separate",
        "id3v23": "semicolon",
        "vorbis": "separate",
        "mp4": "semicolon",
        "asf": "semicolon",
        "ape": "separate",
    },
    "separate": {
        "id3v24": "separate",
        "id3v23": "slash",
        "vorbis": "separate",
        "mp4": "separate",
        "asf": "separate",
        "ape": "separate",
    },
    "semicolon": {container: "semicolon" for container in GENRE_CONTAINERS},
}


def split_genre_values(values: Iterable[object]) -> tuple[str, ...]:
    """The genres a file's stored genre values hold, in order: each value split at ";" and NUL,
    trimmed, blanks and exact repeats dropped ("/" is kept: it may be part of a name)."""

    found: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        for part in _SPLIT.split(str(value)):
            name = " ".join(part.split())
            if name and name not in seen:
                seen.add(name)
                found.append(name)
    return tuple(found)


def multi_value_format(value: object) -> GenreMultiValueFormat:
    """A saved ``genre_multi_value_format`` (an unknown value is the default)."""

    for known in GENRE_MULTI_VALUE_FORMATS:
        if value == known:
            return known
    return DEFAULT_GENRE_MULTI_VALUE_FORMAT


def value_form(setting: object, container: GenreContainer) -> GenreValueForm:
    """How ``container`` stores several genres under the ``genre_multi_value_format`` setting."""

    return _FORMS[multi_value_format(setting)][container]


def stored_genre_values(genres: Sequence[str], form: GenreValueForm) -> tuple[str, ...]:
    """The values a write stores for ``genres`` in ``form``: the genres themselves (``separate``)
    or one value joined with ";" or "/" (a "/" join of a name holding "/" uses ";")."""

    names = tuple(genres)
    if len(names) <= 1 or form == "separate":
        return names
    names = _digit_safe_order(names)
    if form == "slash" and not any("/" in name for name in names):
        return ("/".join(names),)
    return (";".join(names),)


def _digit_safe_order(names: tuple[str, ...]) -> tuple[str, ...]:
    """``names`` with the first name that does not start with a digit first, when the first
    one does: ffmpeg (and so Plex) reads a genre text that starts with a number up to 191 as that
    ID3v1 genre code, so "80s;Rock" would read as "Folk" while "Rock;80s" reads as both."""

    if not names[0][:1].isdigit():
        return names
    for index, name in enumerate(names):
        if not name[:1].isdigit():
            return (name, *names[:index], *names[index + 1 :])
    return names


def read_back_genres(genres: Sequence[str], form: GenreValueForm) -> tuple[str, ...]:
    """What a reader reads back (``split_genre_values``) after ``genres`` are written in
    ``form``: the genres for every form except a "/" join, which reads as one value."""

    return split_genre_values(stored_genre_values(genres, form))


def writable_genres_refusal(genres: object) -> str | None:
    """Why ``genres`` cannot be written as several values (``None`` when they can): 2 to 64
    distinct, trimmed names of at most 1,024 characters, without ";" or NUL."""

    if not isinstance(genres, tuple) or not 2 <= len(genres) <= MAX_WRITTEN_GENRES:
        return f"Several genres are 2 to {MAX_WRITTEN_GENRES} names."
    seen: set[str] = set()
    for name in genres:
        if not isinstance(name, str) or not name or name != " ".join(name.split()):
            return "Each genre is a non-blank name without surrounding or repeated spaces."
        if len(name) > MAX_GENRE_NAME_LENGTH:
            return f"A genre name is at most {MAX_GENRE_NAME_LENGTH:,} characters."
        if _SPLIT.search(name):
            return "A genre name cannot contain ';' (it separates genres)."
        if name in seen:
            return "Each genre is named once."
        seen.add(name)
    return None


def genres_document(genres: Sequence[str]) -> str:
    """The inventory's ``genres`` text for a file's genres: a JSON array, in order."""

    import json

    return json.dumps(list(genres), ensure_ascii=False, separators=(",", ":"))


def genres_from_document(document: object, first: str | None = None) -> tuple[str, ...]:
    """A file's genres from the inventory's ``genres`` text (a JSON array); when the row has
    none yet (read before 0.8.36), the first genre (``first``) split as a reader splits it."""

    import json

    if isinstance(document, str) and document:
        try:
            loaded = json.loads(document)
        except ValueError:
            loaded = None
        if isinstance(loaded, list):
            return tuple(str(item) for item in loaded if isinstance(item, str) and item)
    return split_genre_values(() if first is None else (first,))


__all__ = [
    "DEFAULT_GENRE_MULTI_VALUE_FORMAT",
    "GENRE_CONTAINERS",
    "GENRE_MULTI_VALUE_FORMATS",
    "MAX_GENRE_NAME_LENGTH",
    "MAX_WRITTEN_GENRES",
    "GenreContainer",
    "GenreMultiValueFormat",
    "GenreValueForm",
    "genres_document",
    "genres_from_document",
    "multi_value_format",
    "read_back_genres",
    "split_genre_values",
    "stored_genre_values",
    "value_form",
    "writable_genres_refusal",
]
