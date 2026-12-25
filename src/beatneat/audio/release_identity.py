"""Read and write the MusicBrainz identifiers a file carries, per container (0.7.44, 0.7.50).

Taggers such as MusicBrainz Picard write the release ("MusicBrainz Album Id"), its release
group, the release track, the album artist, the artists, the recording and companions such as
the release type, status, country, barcode, catalog number and ASIN into every container's own
tag format. The duplicate-album audit (0.7.44) compares the release groups across the files of
Plex album containers.

0.7.50: metadata writes manage these identifiers (``domain/release_identity``). Reading and
writing stay symmetrical: a field is every key the reader maps to it (``FIELD_NAMES``: any
tagger's spelling, case and spacing folded), so a write removes every such key before it sets
the field's canonical key (Picard's spelling, ``TAG_SYSTEM_KEYS``), and the staged-copy
verification reads the field back with the same reader. The keys, as Picard writes them:

* ID3 (MP3, MP2): ``TXXX`` frames "MusicBrainz Album Id", "MusicBrainz Release Group Id",
  "MusicBrainz Release Track Id", "MusicBrainz Album Artist Id", "MusicBrainz Artist Id",
  "MusicBrainz Disc Id", "MusicBrainz Album Type", "MusicBrainz Album Status", "MusicBrainz
  Album Release Country", "BARCODE", "CATALOGNUMBER", "ASIN"; the recording is the ``UFID``
  frame of owner ``http://musicbrainz.org``;
* MP4/M4A: the same names as iTunes freeform atoms (``----:com.apple.iTunes:...``), the
  recording as "MusicBrainz Track Id";
* Vorbis comments (FLAC, Ogg Vorbis): ``MUSICBRAINZ_ALBUMID``, ``MUSICBRAINZ_RELEASEGROUPID``,
  ``MUSICBRAINZ_RELEASETRACKID``, ``MUSICBRAINZ_ALBUMARTISTID``, ``MUSICBRAINZ_ARTISTID``,
  ``MUSICBRAINZ_TRACKID`` (the recording), ``MUSICBRAINZ_DISCID``, ``RELEASETYPE``,
  ``RELEASESTATUS``, ``RELEASECOUNTRY``, ``BARCODE``, ``CATALOGNUMBER``, ``ASIN``;
* APEv2: the Vorbis names, with ``MUSICBRAINZ_ALBUMTYPE`` and ``MUSICBRAINZ_ALBUMSTATUS``;
* ASF (WMA): ``MusicBrainz/Album Id`` ... ``MusicBrainz/Track Id`` (the recording),
  ``MusicBrainz/Album Type``, ``MusicBrainz/Album Status``, ``MusicBrainz/Album Release
  Country``, ``WM/Barcode``, ``WM/CatalogNo``, ``ASIN``.

AcoustID ids, MusicIP/TRM ids, AccurateRip and other taggers' disc ids are never touched.
Reading never writes; an unreadable file reads as "no identifiers".
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from os import PathLike
from typing import TYPE_CHECKING, Any, Final, cast

from mutagen import File as MutagenFile
from mutagen import MutagenError
from mutagen.id3 import ID3, TXXX, UFID

from beatneat.domain.release_identity import (
    FIELDS,
    MusicBrainzIdentifiers,
    MusicBrainzTags,
    normalize_values,
)

if TYPE_CHECKING:
    from beatneat.audio.formats import MediaFormat
    from beatneat.audio.id3_reader import ID3Metadata

_MUSICBRAINZ_UFID_OWNER: Final = "http://musicbrainz.org"
_UFID_KEY: Final = f"ufid:{_MUSICBRAINZ_UFID_OWNER}"
_MP4_PREFIX: Final = "----:com.apple.iTunes:"
_DISCOGS_RELEASE_NAMES: Final = frozenset(
    {
        "discogs release id",
        "discogs_release_id",
        "discogs_releaseid",
        "discogs release url",
        "discogs_release_url",
        "discogs_url",
    }
)
_DISCOGS_RELEASE_ID: Final = re.compile(r"[1-9][0-9]{0,11}")
_DISCOGS_RELEASE_LINK: Final = re.compile(
    r"https://(?:(?:www\.)?discogs\.com/release/([1-9][0-9]{0,11})(?:-[^/\\?#\s]+)?"
    r"|api\.discogs\.com/releases/([1-9][0-9]{0,11}))/?",
    flags=re.IGNORECASE | re.ASCII,
)

# Every name a tagger gives each field (after ``_normalized_name``), in any container.
FIELD_NAMES: Final[dict[str, frozenset[str]]] = {
    "album_id": frozenset({"musicbrainz album id", "musicbrainz_albumid", "musicbrainz/album id"}),
    "release_group_id": frozenset(
        {
            "musicbrainz release group id",
            "musicbrainz_releasegroupid",
            "musicbrainz/release group id",
        }
    ),
    "release_track_id": frozenset(
        {
            "musicbrainz release track id",
            "musicbrainz_releasetrackid",
            "musicbrainz/release track id",
        }
    ),
    "album_artist_ids": frozenset(
        {
            "musicbrainz album artist id",
            "musicbrainz_albumartistid",
            "musicbrainz/album artist id",
        }
    ),
    "artist_ids": frozenset(
        {"musicbrainz artist id", "musicbrainz_artistid", "musicbrainz/artist id"}
    ),
    # Picard stores the recording in ID3's UFID; MP4, Vorbis, APEv2 and ASF call it "track id".
    "recording_id": frozenset(
        {
            _UFID_KEY,
            "musicbrainz track id",
            "musicbrainz_trackid",
            "musicbrainz/track id",
            "musicbrainz recording id",
            "musicbrainz_recordingid",
        }
    ),
    "disc_id": frozenset({"musicbrainz disc id", "musicbrainz_discid", "musicbrainz/disc id"}),
    "album_type": frozenset(
        {
            "musicbrainz album type",
            "releasetype",
            "musicbrainz_albumtype",
            "musicbrainz/album type",
        }
    ),
    "album_status": frozenset(
        {
            "musicbrainz album status",
            "releasestatus",
            "musicbrainz_albumstatus",
            "musicbrainz/album status",
        }
    ),
    "release_country": frozenset(
        {
            "musicbrainz album release country",
            "releasecountry",
            "musicbrainz/album release country",
        }
    ),
    "barcode": frozenset({"barcode", "wm/barcode"}),
    "catalog_number": frozenset({"catalognumber", "wm/catalogno"}),
    "asin": frozenset({"asin"}),
}
_FIELD_OF_NAME: Final[dict[str, str]] = {
    name: field for field, names in FIELD_NAMES.items() for name in names
}

# The key each container's write uses for a field (Picard's spelling).
_ID3_DESCRIPTIONS: Final[dict[str, str]] = {
    "album_id": "MusicBrainz Album Id",
    "release_group_id": "MusicBrainz Release Group Id",
    "release_track_id": "MusicBrainz Release Track Id",
    "album_artist_ids": "MusicBrainz Album Artist Id",
    "artist_ids": "MusicBrainz Artist Id",
    "disc_id": "MusicBrainz Disc Id",
    "album_type": "MusicBrainz Album Type",
    "album_status": "MusicBrainz Album Status",
    "release_country": "MusicBrainz Album Release Country",
    "barcode": "BARCODE",
    "catalog_number": "CATALOGNUMBER",
    "asin": "ASIN",
}
_MP4_NAMES: Final[dict[str, str]] = {**_ID3_DESCRIPTIONS, "recording_id": "MusicBrainz Track Id"}
VORBIS_KEYS: Final[dict[str, str]] = {
    "album_id": "MUSICBRAINZ_ALBUMID",
    "release_group_id": "MUSICBRAINZ_RELEASEGROUPID",
    "release_track_id": "MUSICBRAINZ_RELEASETRACKID",
    "album_artist_ids": "MUSICBRAINZ_ALBUMARTISTID",
    "artist_ids": "MUSICBRAINZ_ARTISTID",
    "recording_id": "MUSICBRAINZ_TRACKID",
    "disc_id": "MUSICBRAINZ_DISCID",
    "album_type": "RELEASETYPE",
    "album_status": "RELEASESTATUS",
    "release_country": "RELEASECOUNTRY",
    "barcode": "BARCODE",
    "catalog_number": "CATALOGNUMBER",
    "asin": "ASIN",
}
APE_KEYS: Final[dict[str, str]] = {
    **VORBIS_KEYS,
    "album_type": "MUSICBRAINZ_ALBUMTYPE",
    "album_status": "MUSICBRAINZ_ALBUMSTATUS",
}
ASF_KEYS: Final[dict[str, str]] = {
    "album_id": "MusicBrainz/Album Id",
    "release_group_id": "MusicBrainz/Release Group Id",
    "release_track_id": "MusicBrainz/Release Track Id",
    "album_artist_ids": "MusicBrainz/Album Artist Id",
    "artist_ids": "MusicBrainz/Artist Id",
    "recording_id": "MusicBrainz/Track Id",
    "disc_id": "MusicBrainz/Disc Id",
    "album_type": "MusicBrainz/Album Type",
    "album_status": "MusicBrainz/Album Status",
    "release_country": "MusicBrainz/Album Release Country",
    "barcode": "WM/Barcode",
    "catalog_number": "WM/CatalogNo",
    "asin": "ASIN",
}
# The key a write uses per tag system and field (documentation and the preview's format_keys).
TAG_SYSTEM_KEYS: Final[dict[str, dict[str, str]]] = {
    "id3": {
        **{field: f"TXXX:{description}" for field, description in _ID3_DESCRIPTIONS.items()},
        "recording_id": f"UFID:{_MUSICBRAINZ_UFID_OWNER}",
    },
    "mp4": {field: f"{_MP4_PREFIX}{name}" for field, name in _MP4_NAMES.items()},
    "vorbis": dict(VORBIS_KEYS),
    "apev2": dict(APE_KEYS),
    "asf": dict(ASF_KEYS),
    # 0.8.62: Matroska SimpleTags take the Vorbis comment names (FFmpeg's and TagLib's too).
    "matroska": dict(VORBIS_KEYS),
}


@dataclass(frozen=True, slots=True)
class ReleaseIdentifiers:
    """The MusicBrainz release and release-group ids of one file (``None`` when absent)."""

    album_id: str | None
    release_group_id: str | None


@dataclass(frozen=True, slots=True)
class ExactEditionTagKeys:
    """Read-only edition keys. The Discogs key never participates in managed tag writes."""

    musicbrainz: MusicBrainzIdentifiers
    discogs_release_id: int | None = None


def _texts(value: object) -> Iterable[str]:
    if value is None:
        return ()
    if isinstance(value, bytes):
        return (value.decode("utf-8", "replace"),)
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list | tuple):
        return tuple(text for item in value for text in _texts(item))
    if isinstance(value, UFID):
        return _texts(bytes(cast(Any, value).data))
    text_attribute = getattr(value, "text", None)
    if text_attribute is not None and text_attribute is not value:
        return tuple(_texts(text_attribute))
    value_attribute = getattr(value, "value", None)
    if value_attribute is not None and value_attribute is not value:
        return tuple(_texts(value_attribute))
    return (str(value),)


def _normalized_name(key: str) -> str:
    """``TXXX:MusicBrainz Album Id`` -> ``musicbrainz album id``; MP4 freeform likewise."""

    name = key
    for prefix in ("TXXX:", "----:com.apple.iTunes:", "----:com.apple.itunes:"):
        if name.startswith(prefix):
            name = name[len(prefix) :]
            break
    return " ".join(name.split()).casefold()


def field_of_key(key: str) -> str | None:
    """The MusicBrainz field a container key holds (``None``: no managed field)."""

    return _FIELD_OF_NAME.get(_normalized_name(str(key)))


def _items(tags: Mapping[str, Any] | Iterable[Any]) -> list[tuple[str, object]]:
    items_method = getattr(tags, "items", None)
    if callable(items_method):
        return [(str(key), value) for key, value in items_method()]
    found: list[tuple[str, object]] = []
    for entry in tags:
        if isinstance(entry, tuple) and len(entry) == 2:
            found.append((str(entry[0]), entry[1]))
    return found


def musicbrainz_identifiers_from_tags(
    tags: Mapping[str, Any] | Iterable[Any],
) -> MusicBrainzIdentifiers:
    """Every MusicBrainz field of any mutagen tag mapping (ID3, MP4, Vorbis, APEv2, ASF)."""

    raw: dict[str, list[str]] = {name: [] for name in FIELDS}
    for key, value in _items(tags):
        field = field_of_key(key)
        if field is not None:
            raw[field].extend(_texts(value))
    return MusicBrainzIdentifiers(**{name: normalize_values(name, raw[name]) for name in FIELDS})


def release_identifiers_from_tags(tags: Mapping[str, Any] | Iterable[Any]) -> ReleaseIdentifiers:
    """The release and release-group ids of any mutagen tag mapping."""

    identifiers = musicbrainz_identifiers_from_tags(tags)
    return ReleaseIdentifiers(
        album_id=identifiers.first_album_id,
        release_group_id=identifiers.first_release_group_id,
    )


def _file_tags(path: str | PathLike[str]) -> Any:
    from beatneat.audio.formats import MATROSKA, WEBM, media_format_for_path

    if media_format_for_path(path) in {MATROSKA, WEBM}:
        # 0.8.62: Matroska and WebM tags are read by BeatNeat's own reader.
        from beatneat.audio.ebml import EbmlError
        from beatneat.audio.matroska_media import read_file, tag_pairs

        try:
            return tag_pairs(read_file(path, quick=True))
        except (EbmlError, OSError):
            return None
    try:
        media = MutagenFile(path)
    except (MutagenError, OSError, ValueError, TypeError):
        media = None
    tags = getattr(media, "tags", None) if media is not None else None
    if tags is None:
        # An ID3 tag before audio mutagen cannot frame (a damaged MP3) is still readable.
        try:
            tags = ID3(path)  # type: ignore[no-untyped-call]
        except (MutagenError, OSError, ValueError, TypeError):
            return None
    return tags


def read_musicbrainz_identifiers(path: str | PathLike[str]) -> MusicBrainzIdentifiers | None:
    """Every MusicBrainz identifier of one file; ``None`` when the file cannot be opened.

    A file without tags (or whose tags no reader understands) carries no identifiers.
    """

    tags = _readable_tags(path)
    if tags is None:
        return None
    try:
        return musicbrainz_identifiers_from_tags(tags)
    except (TypeError, ValueError, AttributeError, KeyError):
        return MusicBrainzIdentifiers()


@dataclass(frozen=True, slots=True)
class AlbumTags:
    """What a file itself says of its album, from one read (0.9.9): the album and the album
    artist as a scan reads them, and its MusicBrainz identifiers."""

    identifiers: MusicBrainzIdentifiers
    album: str | None = None
    album_artist: str | None = None


def read_album_tags(path: str | PathLike[str]) -> AlbumTags | None:
    """The album tags of one file; ``None`` when its tags cannot be read: then nothing is known of
    its album, and nobody may write identifiers for one."""

    from beatneat.audio.formats import MATROSKA, WEBM, media_format_for_path

    metadata: ID3Metadata | None
    try:
        if media_format_for_path(path) in {MATROSKA, WEBM}:
            from beatneat.audio.matroska_media import metadata_of, read_file, tag_pairs

            file = read_file(path, quick=True)
            tags: Any = tag_pairs(file)
            metadata = metadata_of(file)
        else:
            tags = _readable_tags(path)
            if tags is None:
                return None
            metadata = _scanned_metadata(tags, media_format_for_path(path))
        if metadata is None:
            # Nothing read above, or a container whose scan looks in more than one place.
            from beatneat.audio.media import inspect_media

            inspection = inspect_media(path)
            if inspection.status == "error":
                return None
            metadata = inspection.metadata
        identifiers = musicbrainz_identifiers_from_tags(tags)
    except (OSError, TypeError, ValueError, AttributeError, KeyError):
        return None
    return AlbumTags(identifiers, metadata.album, metadata.album_artist)


def _scanned_metadata(tags: Any, media_format: MediaFormat | None) -> ID3Metadata | None:
    """The metadata a scan takes from these loaded tags; None when it also looks elsewhere (the
    INFO list of a WAV without an album in its ID3 tag) or not at this tag (ID3 before a FLAC)."""

    from mutagen._vorbis import VCommentDict
    from mutagen.apev2 import APEv2
    from mutagen.asf import ASFTags
    from mutagen.mp4 import MP4Tags

    if isinstance(tags, ID3):
        from beatneat.audio.formats import MP2, MP3, WAV
        from beatneat.audio.id3_reader import metadata_from_id3_tags

        metadata = metadata_from_id3_tags(tags)
        if type(tags) is ID3:
            return metadata if media_format in {MP3, MP2, None} else None
        return None if media_format == WAV and metadata.album is None else metadata
    if isinstance(tags, MP4Tags):
        from beatneat.audio.mp4_reader import metadata_from_mp4_tags

        return metadata_from_mp4_tags(tags)
    if isinstance(tags, VCommentDict):
        from beatneat.audio.vorbis_comments import metadata_from_comments

        return metadata_from_comments(tags, artwork_count=0)
    if isinstance(tags, APEv2):
        from beatneat.audio.ape_media import metadata_from_ape_tags

        return metadata_from_ape_tags(tags)
    if isinstance(tags, ASFTags):
        from beatneat.audio.asf_media import metadata_from_asf_tags

        return metadata_from_asf_tags(tags)
    return None


def read_exact_edition_tag_keys(path: str | PathLike[str]) -> ExactEditionTagKeys | None:
    """Read edition keys together so the metadata needs to be opened only once."""
    tags = _readable_tags(path)
    if tags is None:
        return None
    try:
        items = _items(tags)
        musicbrainz = musicbrainz_identifiers_from_tags(items)
        ids = {
            _discogs_release_id(text)
            for key, value in items
            if _normalized_name(key) in _DISCOGS_RELEASE_NAMES
            for text in _texts(value)
            if text.strip()
        }
    except (TypeError, ValueError, AttributeError, KeyError):
        return ExactEditionTagKeys(MusicBrainzIdentifiers())
    return ExactEditionTagKeys(musicbrainz, next(iter(ids)) if len(ids) == 1 else None)


def _readable_tags(path: str | PathLike[str]) -> Any:
    tags = _file_tags(path)
    if tags is not None:
        return tags
    try:
        with open(path, "rb"):
            return ()
    except OSError:
        return None


def _discogs_release_id(value: str) -> int | None:
    text = value.strip()
    if len(text) > 512:
        return None
    if _DISCOGS_RELEASE_ID.fullmatch(text):
        return int(text)
    match = _DISCOGS_RELEASE_LINK.fullmatch(text)
    return int(match[1] or match[2]) if match else None


# 0.7.90 (part B): every name a tagger gives the AcoustID id (Picard, Media Center, foobar2000).
ACOUSTID_NAMES: Final = frozenset({"acoustid id", "acoustid_id", "acoustid/id"})


def embedded_tagger_ids(path: str | PathLike[str]) -> tuple[str, ...]:
    """Which identifiers an automatic tagger left in a file (0.7.90 part B): "AcoustID id",
    "MusicBrainz recording id", "MusicBrainz release id", "MusicBrainz artist id"; ``()`` when
    none or the file cannot be read. Reading only."""

    tags = _file_tags(path)
    if tags is None:
        return ()
    found: list[str] = []
    try:
        names = {_normalized_name(str(key)) for key, _value in _items(tags)}
        if names & ACOUSTID_NAMES:
            found.append("AcoustID id")
        identifiers = musicbrainz_identifiers_from_tags(tags)
    except (TypeError, ValueError, AttributeError, KeyError):
        return tuple(found)
    if identifiers.recording_id:
        found.append("MusicBrainz recording id")
    if identifiers.album_id:
        found.append("MusicBrainz release id")
    if identifiers.artist_ids:
        found.append("MusicBrainz artist id")
    return tuple(found)


def read_release_identifiers(path: str | PathLike[str]) -> ReleaseIdentifiers:
    """Read one file's MusicBrainz release identifiers; an unreadable file has none."""

    identifiers = read_musicbrainz_identifiers(path)
    if identifiers is None:
        return ReleaseIdentifiers(None, None)
    return ReleaseIdentifiers(identifiers.first_album_id, identifiers.first_release_group_id)


# -- writing (into a staged copy the transaction controls) ----------------------------------------


def _keys_of(tags: Any, field: str) -> list[str]:
    """Every key of ``tags`` the reader maps to ``field`` (each spelling once)."""

    keys = getattr(tags, "keys", None)
    names = list(keys()) if callable(keys) else [str(name) for name, _value in tags]
    return list(dict.fromkeys(str(key) for key in names if field_of_key(str(key)) == field))


def apply_id3_musicbrainz(tags: Any, desired: MusicBrainzTags) -> None:
    """Write the managed fields into an ID3 tag (every alias of each field is removed first)."""

    for field in desired.managed_fields():
        for key in _keys_of(tags, field):
            del tags[key]
        values = desired.value(field) or ()
        if not values:
            continue
        if field == "recording_id":
            ufid_factory = cast(Any, UFID)
            tags.add(ufid_factory(owner=_MUSICBRAINZ_UFID_OWNER, data=values[0].encode("ascii")))
        else:
            txxx_factory = cast(Any, TXXX)
            tags.add(txxx_factory(encoding=1, desc=_ID3_DESCRIPTIONS[field], text=list(values)))


def apply_vorbis_musicbrainz(tags: Any, desired: MusicBrainzTags) -> None:
    """Write the managed fields into Vorbis comments (FLAC, Ogg Vorbis)."""

    _apply_keyed(tags, desired, VORBIS_KEYS, encode=False)


def apply_mp4_musicbrainz(tags: Any, desired: MusicBrainzTags) -> None:
    """Write the managed fields as iTunes freeform atoms (UTF-8)."""

    keys = {field: f"{_MP4_PREFIX}{name}" for field, name in _MP4_NAMES.items()}
    _apply_keyed(tags, desired, keys, encode=True)


def apply_ape_musicbrainz(tags: Any, desired: MusicBrainzTags) -> None:
    """Write the managed fields into an APEv2 tag (item names are case-insensitive)."""

    _apply_keyed(tags, desired, APE_KEYS, encode=False)


def apply_asf_musicbrainz(tags: Any, desired: MusicBrainzTags) -> None:
    """Write the managed fields as ASF (WMA) attributes."""

    _apply_keyed(tags, desired, ASF_KEYS, encode=False)


def _apply_keyed(
    tags: Any, desired: MusicBrainzTags, keys: Mapping[str, str], *, encode: bool
) -> None:
    for field in desired.managed_fields():
        for key in _keys_of(tags, field):
            del tags[key]
        values = desired.value(field) or ()
        if values:
            tags[keys[field]] = (
                [value.encode("utf-8") for value in values] if encode else list(values)
            )


def musicbrainz_values_written(tags: Any, desired: MusicBrainzTags | None) -> bool:
    """Whether a (reloaded) tag carries exactly the managed MusicBrainz values."""

    if desired is None:
        return True
    if tags is None:
        return desired.matches(MusicBrainzIdentifiers())
    return desired.matches(musicbrainz_identifiers_from_tags(tags))


__all__ = [
    "APE_KEYS",
    "ASF_KEYS",
    "FIELD_NAMES",
    "TAG_SYSTEM_KEYS",
    "VORBIS_KEYS",
    "AlbumTags",
    "MusicBrainzIdentifiers",
    "MusicBrainzTags",
    "ReleaseIdentifiers",
    "apply_ape_musicbrainz",
    "apply_asf_musicbrainz",
    "apply_id3_musicbrainz",
    "apply_mp4_musicbrainz",
    "apply_vorbis_musicbrainz",
    "field_of_key",
    "musicbrainz_identifiers_from_tags",
    "musicbrainz_values_written",
    "read_album_tags",
    "read_musicbrainz_identifiers",
    "read_release_identifiers",
    "release_identifiers_from_tags",
]
