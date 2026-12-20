"""Folder-level album art that Plex or Windows Media Player applies to a whole folder (0.7.43).

Plex's local media assets treat a folder image named for album art as the poster of *every*
album with tracks in that folder, and Windows Media Player writes ``Folder.jpg``,
``AlbumArtSmall.jpg`` and ``AlbumArt_{GUID}_Large.jpg``/``_Small.jpg`` (often hidden and
system) beside the tracks it rips or syncs. In a folder that holds one album that image is right.
In a mixed-album folder (example: a "Club Style" folder of about 180 tracks of 140 albums) one
album's cover becomes the poster of all of them, which shows as the same, wrong album art.

These rules are pure: which names are folder art, how albums are counted and when a folder is mixed.
The filesystem and Plex work lives in ``application/folder_art.py``. ``compilations_left`` (0.7.70)
names the compilation a batch
moved a folder's tracks off and that no track of the folder still carries: the folder's art is then
that compilation's sleeve.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Literal

from beatneat.domain.duplicate_copies import compilation_series, is_various_artists

FolderArtKind = Literal["plex_poster", "plex_background", "wmp_album_art"]
FolderClassification = Literal["mixed_album", "single_album", "no_album_tags", "no_audio"]
MAX_QUARANTINE_FOLDERS: Final = 256
MAX_REPAIR_FOLDERS: Final = 256

# Plex "Local Media Assets - Music": an album poster is album/cover/default/folder/poster.<ext>;
# the legacy local-media agent also takes front/albumart/thumb. Backgrounds are art, backdrop,
# background and fanart. Extensions: jpg, jpeg, png, tbn.
PLEX_POSTER_STEMS: Final = (
    "cover",
    "folder",
    "front",
    "album",
    "albumart",
    "poster",
    "thumb",
    "default",
)
PLEX_BACKGROUND_STEMS: Final = ("art", "background", "backdrop", "fanart")
PLEX_IMAGE_SUFFIXES: Final = (".jpg", ".jpeg", ".png", ".tbn")
# Windows Media Player: one small folder thumbnail and a GUID-named large/small pair per album.
WMP_SMALL_NAME: Final = "albumartsmall.jpg"
_WMP_GUID_NAME: Final = re.compile(
    r"\Aalbumart_\{[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}_(?:large|small)"
    r"\.jpg\Z",
    re.IGNORECASE,
)
_POSTER_NAMES: Final = frozenset(
    f"{stem}{suffix}" for stem in PLEX_POSTER_STEMS for suffix in PLEX_IMAGE_SUFFIXES
)
_BACKGROUND_NAMES: Final = frozenset(
    f"{stem}{suffix}" for stem in PLEX_BACKGROUND_STEMS for suffix in PLEX_IMAGE_SUFFIXES
)
_BRACKETED: Final = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_DISC_SUFFIX: Final = re.compile(r"(?:\s|-|,|:)*(?:disc|disk|cd)\s*\d+\s*\Z", re.IGNORECASE)
_NON_WORD: Final = re.compile(r"[^0-9a-z]+")


def folder_art_kind(name: str) -> FolderArtKind | None:
    """The folder-art kind of a file name, or ``None`` for any other file."""

    folded = unicodedata.normalize("NFC", name).casefold()
    if folded in _POSTER_NAMES:
        return "plex_poster"
    if folded == WMP_SMALL_NAME or _WMP_GUID_NAME.match(folded):
        return "wmp_album_art"
    if folded in _BACKGROUND_NAMES:
        return "plex_background"
    return None


def album_title_key(album: str | None) -> str:
    """A tolerant album-title key: case, punctuation, bracketed and disc qualifiers ignored.

    "Essential Dance 2000", "Essential Dance 2000 (Disc 2)" and "essential dance 2000 [CD 1]" are
    one album. Folding too much only makes a folder look like one album, which keeps its art.
    """

    if album is None:
        return ""
    text = unicodedata.normalize("NFKC", album).casefold().strip()
    if not text:
        return ""
    stripped = _DISC_SUFFIX.sub("", _BRACKETED.sub(" ", text))
    key = " ".join(_NON_WORD.sub(" ", stripped).split())
    if key:
        return key
    # A title made only of punctuation or bracketed words still names an album.
    return " ".join(text.split())


def album_artist_key(album_artist: str | None, artist: str | None) -> str:
    """Plex files an album under its album artist, or the track artist when that is blank."""

    value = (album_artist or "").strip() or (artist or "").split(";")[0].strip()
    return " ".join(_NON_WORD.sub(" ", unicodedata.normalize("NFKC", value).casefold()).split())


def classify_folder(
    *, audio_track_count: int, album_title_keys: Iterable[str]
) -> FolderClassification:
    """Mixed when the folder's tracks name two or more different albums."""

    if audio_track_count <= 0:
        return "no_audio"
    titles = {key for key in album_title_keys if key}
    if not titles:
        return "no_album_tags"
    return "single_album" if len(titles) == 1 else "mixed_album"


def is_compilation_album(album: str | None, album_artist: str | None) -> bool:
    """A chart, promo or DJ compilation series, or a Various Artists album (0.7.70)."""

    return bool(album and album.strip()) and (
        compilation_series(album) is not None or is_various_artists(album_artist)
    )


def compilations_left(
    moves: Iterable[tuple[str | None, str | None, str | None]],
    current_album_title_keys: Iterable[str],
) -> tuple[str, ...]:
    """The compilations a folder's tracks were moved off that no track of it still names (0.7.70).

    ``moves`` are (album before, album artist before, album after) of the tracks a batch wrote
    in the folder; a move counts when the album before was a compilation (a recognized chart,
    promo or DJ series, or a Various Artists album) and the album after is another album.
    ``current_album_title_keys`` are the folder's albums now (``album_title_key``). Example: most
    Plex posters still wrong after the writes were in folders whose ``Folder.jpg`` /
    ``AlbumArt*.jpg`` was the compilation's sleeve.
    """

    current = {key for key in current_album_title_keys if key}
    left: dict[str, str] = {}
    for before, album_artist, after in moves:
        key = album_title_key(before)
        if (
            key
            and key != album_title_key(after)
            and key not in current
            and is_compilation_album(before, album_artist)
        ):
            left.setdefault(key, (before or "").strip())
    return tuple(left.values())


@dataclass(frozen=True, slots=True)
class FolderAlbum:
    """One album (as Plex groups it) among a folder's tracks."""

    album_artist: str | None
    album: str
    title_key: str
    track_count: int
    embedded_cover_track_count: int

    @property
    def without_embedded_cover(self) -> bool:
        return self.embedded_cover_track_count == 0


def summarize_albums(
    tracks: Iterable[tuple[str | None, str | None, str | None, bool]],
) -> tuple[tuple[FolderAlbum, ...], int]:
    """Group ``(album_artist, artist, album, has_cover)`` tracks into albums.

    Returns the albums (tracks without an album title are not an album) and how many tracks had
    no album title.
    """

    grouped: dict[tuple[str, str], list[tuple[str | None, str, bool]]] = {}
    untitled = 0
    for album_artist, artist, album, has_cover in tracks:
        title = album_title_key(album)
        if not title:
            untitled += 1
            continue
        key = (album_artist_key(album_artist, artist), title)
        display_artist = (album_artist or "").strip() or (artist or "").split(";")[0].strip()
        grouped.setdefault(key, []).append(
            (display_artist or None, (album or "").strip(), has_cover)
        )
    albums = tuple(
        FolderAlbum(
            album_artist=members[0][0],
            album=members[0][1],
            title_key=key[1],
            track_count=len(members),
            embedded_cover_track_count=sum(member[2] for member in members),
        )
        for key, members in sorted(grouped.items())
    )
    return albums, untitled
