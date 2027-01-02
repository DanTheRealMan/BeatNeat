"""Read from one song what the players look at when they build albums (``domain/player_albums``)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from beatneat.audio.release_identity import _items, _texts, musicbrainz_identifiers_from_tags
from beatneat.audio.tag_editor import _editable_values, _read_tag_data

# The names under which Navidrome 0.65 reads an edition.
_VERSION = frozenset({"albumversion", "musicbrainzalbumcomment"})
_COMPILATION = frozenset({"tcmp", "cpil", "compilation", "wmiscompilation"})
_SORT = {
    "tsoa": "album_sort",
    "soal": "album_sort",
    "albumsort": "album_sort",
    "wmalbumsortorder": "album_sort",
    "tso2": "album_artist_sort",
    "soaa": "album_artist_sort",
    "albumartistsort": "album_artist_sort",
    "wmalbumartistsortorder": "album_artist_sort",
}


@dataclass(frozen=True, slots=True)
class AlbumTags:
    """The values as they stand in the file, with every album artist and artist by itself."""

    title: str = ""
    album: str = ""
    owners: tuple[str, ...] = ()
    singers: tuple[str, ...] = ()
    number: int | None = None
    disc: int | None = None
    release_id: str = ""
    version: str = ""
    compilation: bool = False
    # Differences for which no player splits an album: the field and its text.
    others: tuple[tuple[str, str], ...] = ()
    # A player can choose another value for a field we can only model once.
    ambiguous: bool = False


def _plain(key: str) -> str:
    for prefix in ("TXXX:", "----:com.apple.iTunes:", "----:com.apple.itunes:"):
        key = key.removeprefix(prefix)
    return "".join(one for one in key.casefold() if one.isalnum())


def _first(values: tuple[str, ...]) -> str:
    return values[0] if values else ""


def _number(values: tuple[str, ...]) -> int | None:
    text = _first(values)
    return int(text) if text.isdecimal() and int(text) > 0 else None


def read_album_tags(path: Path) -> AlbumTags:
    """Open the song once, for reading only. An unreadable song raises ``ID3WriteError`` or
    ``OSError``, as in the tag editor."""

    system, tags = _read_tag_data(path, None)
    values = _editable_values(path, None, (), system, tags)
    if system == "matroska":
        from beatneat.audio.matroska_media import tag_pairs

        tags = tag_pairs(tags)
    versions: list[str] = []
    compilation = False
    owners = values.get("album_artist", ())
    several: list[str] = []
    ids = musicbrainz_identifiers_from_tags(tags or ())
    others = {
        "date": _first(values.get("date", ())),
        "format": path.suffix.lower().removeprefix("."),
        "release_type": " · ".join(ids.album_type),
        "artist_id": " · ".join(ids.album_artist_ids),
    }
    for key, value in _items(tags or ()):
        name = _plain(key)
        if name in _VERSION:
            versions.extend(text for text in _texts(value) if text.strip())
        elif name in _COMPILATION:
            flag = _first(tuple(_texts(value))).strip().casefold()
            compilation = compilation or flag in {"1", "true", "yes"}
        elif name == "albumartist" and system == "matroska":
            # The editor's reader takes the first one only.
            several += _texts(value)
        elif name in _SORT:
            others[_SORT[name]] = _first(tuple(_texts(value)))
    albums = values.get("album", ())
    return AlbumTags(
        title=_first(values.get("title", ())),
        album=next((text for text in albums if text.strip()), ""),
        owners=tuple(name for name in max(owners, tuple(several), key=len) if name.strip()),
        singers=tuple(name for name in values.get("artist", ()) if name.strip()),
        number=_number(values.get("track_number", ())),
        disc=_number(values.get("disc_number", ())),
        release_id=ids.first_album_id or "",
        version=versions[0] if versions else "",
        compilation=compilation,
        others=tuple((name, text) for name, text in others.items() if text),
        ambiguous=len(albums) > 1 or len(ids.album_id) > 1 or len(set(versions)) > 1,
    )


__all__ = ["AlbumTags", "read_album_tags"]
