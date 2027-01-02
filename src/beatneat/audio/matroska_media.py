"""Matroska (``.mka``, audio-only ``.mkv``) and WebM (``.webm``) audio: tags, covers and verified
writes by BeatNeat's own EBML writer (0.8.62).

**Tags.** A Matroska file keeps its tags in one Tags element: each Tag has Targets (the level it
describes, ``TargetTypeValue``: 50 an album, 30 a track, 60 an edition or set) and SimpleTags
(a ``TagName`` and a ``TagString``). The Matroska tagging specification names the album's title
and artist ``TITLE`` and ``ARTIST`` at level 50, the track's ``TITLE``, ``ARTIST`` and
``PART_NUMBER`` at level 30, the track total ``TOTAL_PARTS`` at 50, the disc number
``PART_NUMBER`` at 50 and the disc total ``TOTAL_PARTS`` at 60, the date ``DATE_RELEASED``.

FFmpeg writes another layout: one Tag without a level (so 50) holding ``ARTIST``, ``ALBUM``,
``ALBUM_ARTIST``, ``PART_NUMBER`` ("3/10"), ``DISC``, ``DATE`` and ``GENRE``, and the title in
the Segment's Info Title. FFmpeg also reads tags without their levels: every name of every
untargeted Tag lands in one list where the last one wins, and a Tag with a ``TargetType`` label
("ALBUM") has its names read as "ALBUM/TITLE". :func:`tag_layout` tells the two layouts apart;
a write keeps the file's layout:

- **FFmpeg layout** (every user tag in Tags without an explicit level, and FFmpeg's names or
  FFmpeg as the muxer): fields are written where FFmpeg writes them.
- **Matroska layout** (every other file): album fields at level 50 and track fields at 30, in an
  explicit-level Tag. Without a ``TargetType`` label (BeatNeat never writes one), and with
  the track Tag after the album Tag, FFmpeg reads the track's title, artist and number. While
  ``matroska_ffmpeg_names`` is on, the album Tag also holds ``ALBUM``, ``ALBUM_ARTIST``,
  ``DATE`` and ``DISC``, which FFmpeg-based players read for the album.

Other names a reader takes a field from (``TRACKTOTAL``, ``DISCNUMBER``, ``DATE_RECORDED``,
``LABEL`` ...) are kept in step when the file has them. A SimpleTag in another language
(``TagDefault`` off), a Tag aimed at one track, edition, chapter or attachment, and every name
BeatNeat does not manage are kept byte for byte.

**Covers.** Matroska stores a cover as an attachment: ``cover.jpg`` or ``cover.png`` with its
MIME type, stored first. A cover write replaces the attachments of those names (any letter
case, ``cover.jpeg`` too), keeps their FileUID, and keeps every other attachment
(``small_cover.jpg``, fonts ...). WebM has no attachments: a WebM file never gets a cover.

**Writes** go through :mod:`audio.matroska_layout`: in the file's Void padding when the new
elements fit, else a re-layout with the SeekHead and Cues recalculated. Each staged copy is read
again before it is promoted: the audio digest, the kept elements, the indexes, the tags and the
cover. Files with a video track, an encrypted or several Segments, data after the Segment or a
damaged index are read and never written.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import shutil
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO, Final, Literal

from beatneat.audio import ebml, tag_preservation
from beatneat.audio import matroska_layout as ml
from beatneat.audio.credit_values import credit_entries, credit_unchanged
from beatneat.audio.ebml import CRC32_ID, EbmlError, Element
from beatneat.audio.formats import MediaBackend, StructureAudit, StructureFinding
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    EMPTY_TECHNICAL_METADATA,
    EmbeddedArtworkPreview,
    EmbeddedPictureRefused,
    ID3Metadata,
    InspectionResult,
    TechnicalMetadata,
)
from beatneat.audio.id3_writer import (
    CodecMismatchError,
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    discard_partial_copy,
    file_system_error,
    staging_os_error,
)
from beatneat.audio.release_identity import VORBIS_KEYS, field_of_key
from beatneat.audio.tag_support import (
    clean_texts,
    first_text,
    joined_text,
    leading_year,
    parse_position,
    portable_cover_required,
    require_managed_values,
    require_staging_paths,
    validate_preview_limit,
    verified_image_type,
)
from beatneat.domain.audio_quality import LOSSLESS_CODECS, HeaderFacts
from beatneat.domain.genre_values import split_genre_values, stored_genre_values, value_form
from beatneat.domain.metadata import normalize_position
from beatneat.media_reads import read_slot

# -- element IDs of Tags and Attachments (RFC 9559) ---------------------------------------------

TAG: Final = 0x7373
TARGETS: Final = 0x63C0
TARGET_TYPE_VALUE: Final = 0x68CA
TARGET_TYPE: Final = 0x63CA
_TARGET_UIDS: Final = {0x63C5: "track", 0x63C9: "edition", 0x63C4: "chapter", 0x63C6: "attachment"}
SIMPLE_TAG: Final = 0x67C8
TAG_NAME: Final = 0x45A3
TAG_LANGUAGE: Final = 0x447A
TAG_DEFAULT: Final = 0x4484
TAG_STRING: Final = 0x4487
TAG_BINARY: Final = 0x4485
ATTACHED_FILE: Final = 0x61A7
FILE_DESCRIPTION: Final = 0x467E
FILE_NAME: Final = 0x466E
FILE_MEDIA_TYPE: Final = 0x4660
FILE_DATA: Final = 0x465C
FILE_UID: Final = 0x46AE

TRACK_LEVEL: Final = 30
ALBUM_LEVEL: Final = 50
EDITION_LEVEL: Final = 60
_VIDEO: Final = 1
_AUDIO: Final = 2
_COMPLEX: Final = 3
LABEL: Final = "Matroska"
WEBM_LABEL: Final = "WebM"
# Front covers by the Matroska attachment convention (compared ignoring letter case).
FRONT_COVER_NAMES: Final = frozenset({"cover.jpg", "cover.jpeg", "cover.png"})
_COVER_NAME: Final = {"image/jpeg": "cover.jpg", "image/png": "cover.png"}
# Names FFmpeg, mkvmerge and other muxers add that hold no music tag.
_TECHNICAL: Final = frozenset(
    {
        "ENCODER",
        "ENCODER_SETTINGS",
        "DURATION",
        "BPS",
        "NUMBER_OF_FRAMES",
        "NUMBER_OF_BYTES",
        "_STATISTICS_WRITING_APP",
        "_STATISTICS_WRITING_DATE_UTC",
        "_STATISTICS_TAGS",
        "CREATION_TIME",
        "HANDLER_NAME",
        "VENDOR_ID",
        "MAJOR_BRAND",
        "MINOR_VERSION",
        "COMPATIBLE_BRANDS",
    }
)
# Names only FFmpeg's flat layout uses (the Matroska specification has none of them).
_FFMPEG_ONLY: Final = frozenset(
    {
        "ALBUM",
        "ALBUM_ARTIST",
        "ALBUMARTIST",
        "DATE",
        "DISC",
        "DISCNUMBER",
        "TRACK",
        "TRACKNUMBER",
        "TRACKTOTAL",
        "TOTALTRACKS",
        "DISCTOTAL",
        "TOTALDISCS",
    }
)
# The order a name that may sit at any level is looked for in.
_LEVEL_ORDER: Final = (TRACK_LEVEL, ALBUM_LEVEL, EDITION_LEVEL, 40, 20, 70, 10)
MATROSKA_KEYS: Final[dict[str, str]] = dict(VORBIS_KEYS)
EDITABLE_FIELDS: Final = (
    "title",
    "artist",
    "album_artist",
    "album",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
)

type TagLayout = Literal["matroska", "ffmpeg"]


class MatroskaWriteError(ID3WriteError):
    """A Matroska write that is refused before anything is staged."""


# -- the parsed file ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SimpleTag:
    name: str
    text: str | None
    binary: bytes | None
    language: str
    default: bool
    exact: bool
    nested: tuple[SimpleTag, ...]
    # The stored SimpleTag (a nested one keeps none: its parent's bytes hold it).
    stored: bytes
    # The SHA-256 of a SimpleTag whose text is not valid UTF-8 (its snapshot compares bytes).
    stored_digest: str | None = None

    @property
    def key(self) -> str:
        return self.name.upper()


@dataclass(frozen=True, slots=True)
class Tag:
    level: int
    explicit_level: bool
    target_type: str | None
    uids: tuple[tuple[str, int], ...]
    simple: tuple[SimpleTag, ...]
    stored: bytes

    @property
    def file_level(self) -> bool:
        return not self.uids


@dataclass(frozen=True, slots=True)
class Attachment:
    name: str
    mime: str
    description: str
    data: bytes
    uid: int
    stored: bytes
    # Where the file's data is in the file and how long it is (a scan reads only the headers:
    # ``data`` and ``stored`` are then empty).
    data_offset: int = 0
    data_size: int = 0

    @property
    def front_cover(self) -> bool:
        return self.name.casefold() in FRONT_COVER_NAMES


@dataclass(frozen=True, slots=True)
class Track:
    number: int
    uid: int
    kind: int
    codec: str
    default: bool
    sample_rate: float | None
    channels: int
    bit_depth: int | None
    encrypted: bool


@dataclass(frozen=True, slots=True)
class Info:
    title: str | None
    has_title: bool
    title_exact: bool
    muxing_app: str
    writing_app: str
    timestamp_scale: int
    duration: float | None


@dataclass(frozen=True, slots=True)
class MatroskaFile:
    layout: ml.Layout
    info: Info
    info_stored: bytes
    tracks: tuple[Track, ...]
    tags: tuple[Tag, ...]
    tags_stored: bytes | None
    tags_crc: bool
    attachments: tuple[Attachment, ...]
    attachments_stored: bytes | None
    attachments_crc: bool

    @property
    def webm(self) -> bool:
        return self.layout.doc_type == "webm"

    @property
    def label(self) -> str:
        return WEBM_LABEL if self.webm else LABEL

    @property
    def audio_tracks(self) -> tuple[Track, ...]:
        return tuple(track for track in self.tracks if track.kind == _AUDIO)

    @property
    def main_audio(self) -> Track | None:
        audio = self.audio_tracks
        return next((track for track in audio if track.default), audio[0] if audio else None)

    def file_tags(self) -> tuple[Tag, ...]:
        return tuple(tag for tag in self.tags if tag.file_level)


def _text(data: bytes) -> str:
    return ebml.decode_text(data)[0]


def _value(stored: bytes) -> bytes:
    return stored[ebml.read_header(stored, 0).data_start :]


# SimpleTags nested deeper than this refuse the file (a sort name under a title is two levels).
_MAX_NESTING: Final = 4


def _parse_simple(data: bytes, element: Element, depth: int = 0) -> SimpleTag:
    """One SimpleTag of a Tags element held in ``data`` (read by offsets, nothing copied but
    its values)."""

    if depth > _MAX_NESTING:
        raise ml.MatroskaStructureError("SimpleTags are nested too deeply.")
    name = ""
    text: str | None = None
    binary: bytes | None = None
    language = "und"
    default = True
    exact = True
    nested: list[SimpleTag] = []
    for child in ml.master_children(data, element):
        if child.id == SIMPLE_TAG:
            nested.append(_parse_simple(data, child, depth + 1))
            continue
        value = data[child.data_start : child.end]
        if child.id == TAG_NAME:
            name, name_exact = ebml.decode_text(value)
            exact = exact and name_exact
        elif child.id == TAG_STRING:
            text, text_exact = ebml.decode_text(value)
            exact = exact and text_exact
        elif child.id == TAG_BINARY:
            binary = value
        elif child.id == TAG_LANGUAGE:
            language = _text(value) or "und"
        elif child.id == TAG_DEFAULT:
            default = ebml.decode_uint(value) != 0
    if not name:
        raise ml.MatroskaStructureError("A Matroska SimpleTag has no name.")
    raw = memoryview(data)[element.start : element.end]
    return SimpleTag(
        name,
        text,
        binary,
        language,
        default,
        exact,
        tuple(nested),
        bytes(raw) if depth == 0 else b"",
        None if exact else hashlib.sha256(raw).hexdigest(),
    )


def _parse_tag(data: bytes, element: Element) -> Tag:
    level = ALBUM_LEVEL
    explicit = False
    target_type: str | None = None
    uids: list[tuple[str, int]] = []
    simple: list[SimpleTag] = []
    for child in ml.master_children(data, element):
        if child.id == TARGETS:
            for target in ml.master_children(data, child):
                value = data[target.data_start : target.end]
                if target.id == TARGET_TYPE_VALUE:
                    level, explicit = ebml.decode_uint(value), True
                elif target.id == TARGET_TYPE:
                    target_type = _text(value)
                elif target.id in _TARGET_UIDS and (uid := ebml.decode_uint(value)):
                    uids.append((_TARGET_UIDS[target.id], uid))
        elif child.id == SIMPLE_TAG:
            simple.append(_parse_simple(data, child))
    return Tag(
        level, explicit, target_type, tuple(uids), tuple(simple), data[element.start : element.end]
    )


def _parse_attachment(data: bytes, element: Element, base: int) -> Attachment:
    """One AttachedFile of an Attachments element held in ``data``, which starts at byte
    ``base`` of the file."""

    values: dict[int, Element] = {}
    for child in ml.master_children(data, element):
        values.setdefault(child.id, child)

    def value(element_id: int, default: bytes = b"") -> bytes:
        found = values.get(element_id)
        return default if found is None else data[found.data_start : found.end]

    payload = values.get(FILE_DATA)
    return Attachment(
        name=_text(value(FILE_NAME)),
        mime=_text(value(FILE_MEDIA_TYPE)).casefold(),
        description=_text(value(FILE_DESCRIPTION)),
        data=value(FILE_DATA),
        uid=ebml.decode_uint(value(FILE_UID, b"\x00")),
        stored=data[element.start : element.end],
        data_offset=0 if payload is None else base + payload.data_start,
        data_size=0 if payload is None else payload.end - payload.data_start,
    )


# The longest name, type or description a scan reads from an attachment's headers.
_ATTACHMENT_TEXT_BYTES: Final = 64 * 1024


def _attachment_index(stream: BinaryIO, item: ml.TopElement) -> list[Attachment]:
    """The attachments' names, types, descriptions and UIDs, and where each one's data is,
    read without the data (a Library scan's read)."""

    found: list[Attachment] = []
    for attached in ml.stream_children(stream, item.data_start, item.end):
        if attached.id != ATTACHED_FILE:
            continue
        values: dict[int, bytes] = {}
        payload: Element | None = None
        for child in ml.stream_children(stream, attached.data_start, attached.end):
            if child.id == FILE_DATA:
                payload = child
            elif (
                child.id in {FILE_NAME, FILE_MEDIA_TYPE, FILE_DESCRIPTION, FILE_UID}
                and child.end - child.data_start <= _ATTACHMENT_TEXT_BYTES
            ):
                stream.seek(child.data_start)
                values.setdefault(child.id, stream.read(child.end - child.data_start))
        found.append(
            Attachment(
                name=_text(values.get(FILE_NAME, b"")),
                mime=_text(values.get(FILE_MEDIA_TYPE, b"")).casefold(),
                description=_text(values.get(FILE_DESCRIPTION, b"")),
                data=b"",
                uid=ebml.decode_uint(values.get(FILE_UID, b"\x00")[:8]),
                stored=b"",
                data_offset=0 if payload is None else payload.data_start,
                data_size=0 if payload is None else payload.end - payload.data_start,
            )
        )
    return found


def _parse_track(stored: bytes) -> Track:
    values: dict[int, bytes] = {}
    audio: dict[int, bytes] = {}
    encrypted = False
    for part_id, part in ml.child_parts(stored):
        values.setdefault(part_id, _value(part))
        if part_id == ml.AUDIO:
            for child_id, child in ml.child_parts(part):
                audio.setdefault(child_id, _value(child))
        elif part_id == ml.CONTENT_ENCODINGS:
            for _encoding_id, encoding in ml.child_parts(part):
                for child_id, child in ml.child_parts(encoding):
                    if child_id == ml.CONTENT_ENCODING_TYPE and ebml.decode_uint(_value(child)):
                        encrypted = True
    rate = audio.get(ml.OUTPUT_SAMPLING_FREQUENCY) or audio.get(ml.SAMPLING_FREQUENCY)
    depth = audio.get(ml.BIT_DEPTH)
    return Track(
        number=ebml.decode_uint(values.get(ml.TRACK_NUMBER, b"\x00")),
        uid=ebml.decode_uint(values.get(ml.TRACK_UID, b"\x00")),
        kind=ebml.decode_uint(values.get(ml.TRACK_TYPE, b"\x00")),
        codec=_text(values.get(ml.CODEC_ID, b"")),
        default=ebml.decode_uint(values.get(ml.FLAG_DEFAULT, b"\x01")) != 0,
        sample_rate=None if rate is None else ebml.decode_float(rate),
        channels=ebml.decode_uint(audio.get(ml.CHANNELS, b"\x01")),
        bit_depth=None if depth is None else ebml.decode_uint(depth),
        encrypted=encrypted,
    )


def _parse_info(stored: bytes) -> Info:
    values: dict[int, bytes] = {}
    for part_id, part in ml.child_parts(stored):
        values.setdefault(part_id, _value(part))
    title, title_exact = ebml.decode_text(values.get(ml.TITLE, b""))
    duration = values.get(ml.DURATION)
    return Info(
        title=title.strip() or None,
        has_title=ml.TITLE in values,
        title_exact=title_exact,
        muxing_app=_text(values.get(ml.MUXING_APP, b"")),
        writing_app=_text(values.get(ml.WRITING_APP, b"")),
        timestamp_scale=ebml.decode_uint(values.get(ml.TIMESTAMP_SCALE, b"\x0f\x42\x40")),
        duration=None if duration is None else ebml.decode_float(duration),
    )


def read_file(path: str | PathLike[str], *, quick: bool = False) -> MatroskaFile:
    """Read and check one Matroska or WebM file's structure, tracks, tags and attachments.

    ``quick`` reads the elements before the first Cluster and those the SeekHead names (a
    Library scan's read: a few reads per file); writers and the tag snapshot read every
    top-level element."""

    source = Path(path)
    with source.open("rb") as stream:
        return _read(stream, source.stat().st_size, quick=quick)


@dataclass(frozen=True, slots=True)
class _Structure:
    layout: ml.Layout
    info: Info
    info_stored: bytes
    tracks: tuple[Track, ...]


def _structure(stream: BinaryIO, size: int, *, quick: bool = False) -> _Structure:
    layout = ml.read_layout(stream, size, quick=quick)
    infos, tracks = layout.all(ml.INFO), layout.all(ml.TRACKS)
    if len(infos) != 1:
        raise ml.MatroskaStructureError("The Segment does not have exactly one Info element.")
    if len(tracks) != 1:
        raise ml.MatroskaStructureError("The Segment does not have exactly one Tracks element.")
    info_stored = ml.read_element(stream, infos[0], ml.MAX_OTHER_BYTES)
    tracks_stored = ml.read_element(stream, tracks[0], ml.MAX_OTHER_BYTES)
    entries = tuple(
        _parse_track(part)
        for part_id, part in ml.child_parts(tracks_stored)
        if part_id == ml.TRACK_ENTRY
    )
    return _Structure(layout, _parse_info(info_stored), info_stored, entries)


def _read(stream: BinaryIO, size: int, *, quick: bool = False) -> MatroskaFile:
    structure = _structure(stream, size, quick=quick)
    if quick and not structure.layout.all(ml.TAGS):
        # Tags stored after the Clusters that no SeekHead names: only the whole walk finds them.
        structure = _structure(stream, size)
        quick = False
    layout = structure.layout
    tags: list[Tag] = []
    tags_stored: bytes | None = None
    for item in layout.all(ml.TAGS):
        stored = ml.read_element(stream, item, ml.MAX_TAGS_BYTES)
        tags_stored = stored if tags_stored is None else tags_stored
        top = ebml.read_header(stored, 0)
        tags.extend(
            _parse_tag(stored, child)
            for child in ml.master_children(stored, top)
            if child.id == TAG
        )
    attachments: list[Attachment] = []
    attachments_stored: bytes | None = None
    for item in layout.all(ml.ATTACHMENTS):
        if quick:
            attachments.extend(_attachment_index(stream, item))
            continue
        stored = ml.read_element(stream, item, ml.MAX_ATTACHMENTS_BYTES)
        attachments_stored = stored if attachments_stored is None else attachments_stored
        top = ebml.read_header(stored, 0)
        attachments.extend(
            _parse_attachment(stored, child, item.start)
            for child in ml.master_children(stored, top)
            if child.id == ATTACHED_FILE
        )
    return MatroskaFile(
        layout=layout,
        info=structure.info,
        info_stored=structure.info_stored,
        tracks=structure.tracks,
        tags=tuple(tags),
        tags_stored=tags_stored,
        tags_crc=tags_stored is not None and ml.has_crc(tags_stored),
        attachments=tuple(attachments),
        attachments_stored=attachments_stored,
        attachments_crc=attachments_stored is not None and ml.has_crc(attachments_stored),
    )


# -- the two tag layouts and what each name means -------------------------------------------------


def tag_layout(file: MatroskaFile) -> TagLayout:
    """``ffmpeg`` when every user tag sits in Tags without an explicit level and the file names
    one of FFmpeg's own keys or was muxed by FFmpeg; else ``matroska`` (see the module)."""

    file_tags = file.file_tags()
    if any(tag.level < ALBUM_LEVEL for tag in file_tags):
        return "matroska"
    user = [tag for tag in file_tags if any(item.key not in _TECHNICAL for item in tag.simple)]
    if not user or any(tag.explicit_level for tag in user):
        return "matroska"
    names = {item.key for tag in user for item in tag.simple}
    apps = (file.info.muxing_app, file.info.writing_app)
    if names & _FFMPEG_ONLY or any(app.startswith("Lavf") for app in apps):
        return "ffmpeg"
    return "matroska"


def _taglib_totals(file: MatroskaFile) -> bool:
    """Whether the file keeps its track total at level 30 (TagLib's layout, which then keeps
    the disc total in level 50's ``TOTAL_PARTS``)."""

    return any(
        item.key == "TOTAL_PARTS" and item.default
        for tag in file.file_tags()
        if tag.level == TRACK_LEVEL
        for item in tag.simple
    )


def field_of(name: str, level: int, file_layout: TagLayout, taglib: bool) -> str | None:
    """The field a file-level SimpleTag named ``name`` at ``level`` holds, or None."""

    key = name.upper()
    if file_layout == "ffmpeg":
        if level != ALBUM_LEVEL:
            return None
        flat = {
            "TITLE": "title",
            "ARTIST": "artist",
            "ALBUM": "album",
            "ALBUM_ARTIST": "album_artist",
            "ALBUMARTIST": "album_artist",
            "PART_NUMBER": "track",
            "TRACK": "track",
            "TRACKNUMBER": "track",
            "TRACKTOTAL": "track",
            "TOTALTRACKS": "track",
            "TOTAL_PARTS": "track",
        }
        if key in flat:
            return flat[key]
    else:
        by_level = {
            ("TITLE", TRACK_LEVEL): "title",
            ("TITLE", ALBUM_LEVEL): "album",
            ("ARTIST", TRACK_LEVEL): "artist",
            ("ARTIST", ALBUM_LEVEL): "album_artist",
            ("PART_NUMBER", TRACK_LEVEL): "track",
            ("PART_NUMBER", ALBUM_LEVEL): "disc",
            ("TOTAL_PARTS", TRACK_LEVEL): "track",
            ("TOTAL_PARTS", ALBUM_LEVEL): "disc" if taglib else "track",
            ("TOTAL_PARTS", EDITION_LEVEL): None if taglib else "disc",
        }
        if (key, level) in by_level:
            return by_level[(key, level)]
        if key in {"TITLE", "ARTIST", "PART_NUMBER", "TOTAL_PARTS"}:
            return None
        anywhere = {
            "ALBUM": "album",
            "ALBUM_ARTIST": "album_artist",
            "ALBUMARTIST": "album_artist",
            "TRACKNUMBER": "track",
            "TRACKTOTAL": "track",
            "TOTALTRACKS": "track",
        }
        if key in anywhere:
            return anywhere[key]
    common = {
        "DISC": "disc",
        "DISCNUMBER": "disc",
        "DISCTOTAL": "disc",
        "TOTALDISCS": "disc",
        "DATE_RELEASED": "date",
        "DATE": "date",
        "DATE_RECORDED": "date",
        "GENRE": "genre",
        "COMPOSER": "composer",
        "PRODUCER": "producer",
        "PUBLISHER": "publisher",
        "LABEL": "publisher",
    }
    if key in common:
        return common[key]
    musicbrainz = field_of_key(key)
    return None if musicbrainz is None else f"musicbrainz:{musicbrainz}"


@dataclass(frozen=True, slots=True)
class _Found:
    """One managed SimpleTag: where it is (tag index, SimpleTag index) and what it holds."""

    tag: int
    index: int
    level: int
    item: SimpleTag


def _found(file: MatroskaFile, name: str, level: int | None = None) -> list[_Found]:
    """The default-language file-level SimpleTags named ``name`` (at ``level``, or at any level
    in :data:`_LEVEL_ORDER`)."""

    key = name.upper()
    matches = [
        _Found(tag_index, index, tag.level, item)
        for tag_index, tag in enumerate(file.tags)
        if tag.file_level and (level is None or tag.level == level)
        for index, item in enumerate(tag.simple)
        if item.key == key and item.default
    ]
    if level is None:
        order = {value: rank for rank, value in enumerate(_LEVEL_ORDER)}
        matches.sort(key=lambda found: (order.get(found.level, len(order)), found.tag))
    return matches


def _texts(found: Iterable[_Found]) -> tuple[str, ...]:
    return clean_texts(item.item.text for item in found if item.item.text is not None)


def _first(file: MatroskaFile, *locations: tuple[str, int | None]) -> str | None:
    for name, level in locations:
        text = first_text(_texts(_found(file, name, level)))
        if text is not None:
            return text
    return None


def _number(text: str | None) -> tuple[int | None, int | None]:
    return parse_position(text)


def metadata_of(file: MatroskaFile) -> ID3Metadata:
    """The Library's view of a file's tags (see the module for each field's names)."""

    flat = tag_layout(file) == "ffmpeg"
    taglib = _taglib_totals(file)
    if flat:
        title = _first(file, ("TITLE", ALBUM_LEVEL))
        artists = _texts(_found(file, "ARTIST", ALBUM_LEVEL))
        album = _first(file, ("ALBUM", ALBUM_LEVEL))
        album_artist = _first(file, ("ALBUM_ARTIST", ALBUM_LEVEL), ("ALBUMARTIST", ALBUM_LEVEL))
        track_number, track_total = _number(
            _first(file, ("PART_NUMBER", ALBUM_LEVEL), ("TRACKNUMBER", None), ("TRACK", None))
        )
        track_total = (
            track_total
            or _number(
                _first(file, ("TRACKTOTAL", None), ("TOTALTRACKS", None), ("TOTAL_PARTS", None))
            )[0]
        )
        disc_number, disc_total = _number(_first(file, ("DISC", None), ("DISCNUMBER", None)))
    else:
        title = _first(file, ("TITLE", TRACK_LEVEL))
        artists = _texts(_found(file, "ARTIST", TRACK_LEVEL))
        album = _first(file, ("TITLE", ALBUM_LEVEL), ("ALBUM", None))
        album_artist = _first(
            file, ("ARTIST", ALBUM_LEVEL), ("ALBUM_ARTIST", None), ("ALBUMARTIST", None)
        )
        track_number, slash_total = _number(
            _first(file, ("PART_NUMBER", TRACK_LEVEL), ("TRACKNUMBER", None))
        )
        total_level = TRACK_LEVEL if taglib else ALBUM_LEVEL
        track_total = (
            _number(_first(file, ("TOTAL_PARTS", total_level)))[0]
            or slash_total
            or _number(_first(file, ("TRACKTOTAL", None), ("TOTALTRACKS", None)))[0]
        )
        disc_number, disc_slash = _number(
            _first(file, ("PART_NUMBER", ALBUM_LEVEL), ("DISC", None), ("DISCNUMBER", None))
        )
        disc_total_level = ALBUM_LEVEL if taglib else EDITION_LEVEL
        disc_total = (
            _number(_first(file, ("TOTAL_PARTS", disc_total_level)))[0]
            or disc_slash
            or _number(_first(file, ("DISC", None)))[1]
        )
    disc_total = disc_total or _number(_first(file, ("DISCTOTAL", None), ("TOTALDISCS", None)))[0]
    track_number, track_total = normalize_position(track_number, track_total)
    disc_number, disc_total = normalize_position(disc_number, disc_total)
    if title is None and file.info.title is not None:
        title = file.info.title
    date = _first(
        file,
        *(("DATE_RELEASED", None), ("DATE", None), ("DATE_RECORDED", None))
        if not flat
        else (("DATE", None), ("DATE_RELEASED", None), ("DATE_RECORDED", None)),
    )
    genres = split_genre_values(_texts(_found(file, "GENRE")))
    return ID3Metadata(
        title=title,
        artists=artists,
        album_artist=album_artist,
        album=album,
        track_number=track_number,
        track_total=track_total,
        disc_number=disc_number,
        disc_total=disc_total,
        year=leading_year(date),
        date=date,
        genre=first_text(_texts(_found(file, "GENRE"))),
        genres=genres,
        artwork_count=sum(1 for item in file.attachments if item.mime.startswith("image/")),
        composer=_first(file, ("COMPOSER", None)),
        producer=joined_text(_texts(_found(file, "PRODUCER"))),
        publisher=_first(file, ("PUBLISHER", None), ("LABEL", None)),
    )


def editable_values(file: MatroskaFile) -> dict[str, tuple[str, ...]]:
    """The tag editor's view: each editable field's stored values (positions as numbers)."""

    metadata = metadata_of(file)
    values: dict[str, tuple[str, ...]] = {
        "title": () if metadata.title is None else (metadata.title,),
        "artist": metadata.artists,
        "album_artist": () if metadata.album_artist is None else (metadata.album_artist,),
        "album": () if metadata.album is None else (metadata.album,),
        "date": () if metadata.date is None else (metadata.date,),
        "genre": metadata.genres,
        "composer": _texts(_found(file, "COMPOSER")),
        "producer": _texts(_found(file, "PRODUCER")),
        "publisher": _texts(_found(file, "PUBLISHER")) or _texts(_found(file, "LABEL")),
    }
    for name in ("track_number", "track_total", "disc_number", "disc_total"):
        number = getattr(metadata, name)
        values[name] = () if number is None else (str(number),)
    return values


def tag_pairs(file: MatroskaFile) -> list[tuple[str, str]]:
    """``(name, text)`` of every default-language file-level SimpleTag (identifier readers)."""

    return [
        (item.name, item.text)
        for tag in file.file_tags()
        for item in tag.simple
        if item.default and item.text is not None
    ]


# -- snapshot items (audio/tag_preservation) ------------------------------------------------------


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _binary(data: bytes) -> dict[str, object]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def _simple_value(item: SimpleTag) -> str:
    stored: dict[str, object] = {"name": item.name, "lang": item.language, "default": item.default}
    if item.text is not None:
        stored["text"] = item.text
    if item.binary is not None:
        stored["binary"] = _binary(item.binary)
    if item.stored_digest is not None:
        stored["stored"] = item.stored_digest
    return _json(stored)


def snapshot_items(file: MatroskaFile) -> list[tuple[str, str, str | None]]:
    """``(key, canonical value, field)`` of every stored tag value and attachment."""

    file_layout = tag_layout(file)
    taglib = _taglib_totals(file)
    items: list[tuple[str, str, str | None]] = []

    def add(prefix: str, item: SimpleTag, field_name: str | None) -> None:
        key = f"{prefix}:{item.key}"
        items.append((key, _simple_value(item), field_name))
        for child in item.nested:
            add(key, child, field_name)

    for tag in file.tags:
        scope = ",".join(f"{kind}={uid}" for kind, uid in tag.uids)
        prefix = f"MKV:{tag.level}" + (f":{scope}" if scope else "")
        for item in tag.simple:
            managed = (
                field_of(item.name, tag.level, file_layout, taglib)
                if tag.file_level and item.default
                else None
            )
            add(prefix, item, managed)
    if file.info.has_title:
        items.append(
            (
                "MKV:info:Title",
                _json({"text": file.info.title or "", "exact": file.info.title_exact}),
                "title",
            )
        )
    for attachment in file.attachments:
        value = {
            "name": attachment.name,
            "mime": attachment.mime,
            "desc": attachment.description,
            "uid": attachment.uid,
            "data": _binary(attachment.data),
            "stored": _binary(attachment.stored),
        }
        cover = attachment.front_cover and attachment.mime in _COVER_NAME
        items.append(
            (
                f"MKV:attachment:{attachment.name}",
                _json(value),
                tag_preservation.COVER if cover else None,
            )
        )
    return items


# -- reading for the Library --------------------------------------------------------------------


def _duration_seconds(info: Info) -> float | None:
    duration = info.duration
    # An infinite or not-a-number Duration (a damaged Info) is an unknown length.
    if duration is not None and math.isfinite(duration) and duration > 0:
        seconds = duration * info.timestamp_scale / 1_000_000_000
        if math.isfinite(seconds):
            return seconds
    return None


def _technical(file: MatroskaFile) -> TechnicalMetadata:
    track = file.main_audio
    seconds = _duration_seconds(file.info)
    audio_bytes = file.layout.cluster_bytes
    bitrate = round(audio_bytes * 8 / seconds) if seconds and audio_bytes else None
    rate = None if track is None or not track.sample_rate else round(track.sample_rate)
    return TechnicalMetadata(
        duration_seconds=seconds,
        bitrate=bitrate or None,
        sample_rate=rate or None,
        channels=None if track is None else track.channels or None,
    )


def inspect_matroska(path: str | PathLike[str]) -> InspectionResult:
    """Inspect a Matroska or WebM file without modifying it."""

    try:
        file = read_file(path, quick=True)
        if not file.audio_tracks:
            raise ml.MatroskaStructureError("The file has no audio track.")
        metadata = metadata_of(file)
        tagged = bool(file.info.title) or any(
            item.key not in _TECHNICAL for tag in file.file_tags() for item in tag.simple
        )
        return InspectionResult(
            status="ok" if tagged else "no_tags",
            metadata=metadata,
            technical=_technical(file),
        )
    except Exception as exc:  # any damaged file is listed with its reason, never a crash
        return InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=EMPTY_TECHNICAL_METADATA,
            error_message=str(exc) or exc.__class__.__name__,
        )


def _front(file: MatroskaFile) -> Attachment | None:
    images = [
        item for item in file.attachments if item.mime.startswith("image/") and item.data_size
    ]
    named = [item for item in images if item.front_cover]
    if named:
        return named[0]
    covers = [item for item in images if item.name.casefold().startswith("cover")]
    others = [item for item in images if not item.name.casefold().startswith("small_")]
    return next(iter(covers or others), None)


def read_matroska_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """The ``cover.jpg``/``cover.png`` attachment (else another cover image), verified."""

    validate_preview_limit(maximum_bytes)
    cover = _front(read_file(path, quick=True))
    if cover is None:
        return None
    if cover.data_size > maximum_bytes:
        raise EmbeddedPictureRefused("The embedded cover is larger than the preview limit.")
    data = cover.data
    if not data:
        with Path(path).open("rb") as stream:
            stream.seek(cover.data_offset)
            data = stream.read(cover.data_size)
        if len(data) != cover.data_size:
            raise ml.MatroskaStructureError("The cover attachment is cut short.", truncated=True)
    mime_type = verified_image_type(data, cover.mime, maximum_bytes=maximum_bytes)
    return EmbeddedArtworkPreview(
        data=data,
        mime_type=mime_type,
        description=cover.description.strip() or "Embedded cover",
    )


def read_matroska_compilation_flag(path: str | PathLike[str]) -> bool:
    return any(
        name.upper() == "COMPILATION" and text.strip().casefold() in {"1", "true", "yes"}
        for name, text in tag_pairs(read_file(path, quick=True))
    )


# -- the writer: what changes -------------------------------------------------------------------


@dataclass(slots=True)
class _Simple:
    """One SimpleTag being edited: its stored form, or a new text, or removed."""

    stored: bytes | None
    name: str
    text: str | None = None
    default: bool = True
    removed: bool = False


@dataclass(slots=True)
class _TagEdit:
    level: int
    file_level: bool
    stored: bytes | None
    # Each child in order: ("simple", _Simple) or ("raw", stored bytes).
    parts: list[tuple[str, Any]] = field(default_factory=list)
    explicit_level: bool = True
    changed: bool = False

    def simple(self) -> list[_Simple]:
        return [part for kind, part in self.parts if kind == "simple"]


def _tag_edits(file: MatroskaFile) -> list[_TagEdit]:
    edits: list[_TagEdit] = []
    for tag in file.tags:
        edit = _TagEdit(tag.level, tag.file_level, tag.stored, explicit_level=tag.explicit_level)
        simple = iter(tag.simple)
        for part_id, part in ml.child_parts(tag.stored):
            if part_id == SIMPLE_TAG:
                item = next(simple)
                edit.parts.append(("simple", _Simple(part, item.name, item.text, item.default)))
            else:
                edit.parts.append(("raw", part))
        edits.append(edit)
    return edits


class _Editor:
    """Applies field writes to a file's Tags in the file's layout (see the module)."""

    def __init__(self, file: MatroskaFile, *, ffmpeg_names: bool) -> None:
        self.file = file
        self.layout = tag_layout(file)
        self.taglib = _taglib_totals(file)
        self.ffmpeg_names = ffmpeg_names
        self.edits = _tag_edits(file)
        self.info_title: tuple[bool, str | None] | None = None

    # -- slots

    def _matches(self, name: str, level: int | None) -> list[tuple[_TagEdit, _Simple]]:
        key = name.upper()
        order = {value: rank for rank, value in enumerate(_LEVEL_ORDER)}
        found: list[tuple[int, int, _TagEdit, _Simple]] = []
        for tag_index, edit in enumerate(self.edits):
            if not edit.file_level or (level is not None and edit.level != level):
                continue
            for item in edit.simple():
                if item.name.upper() == key and item.default and not item.removed:
                    found.append((order.get(edit.level, len(order)), tag_index, edit, item))
        if level is None:
            found.sort(key=lambda entry: (entry[0], entry[1]))
        return [(edit, item) for _rank, _index, edit, item in found]

    def _binary_check(self, name: str, level: int | None) -> None:
        for tag in self.file.file_tags():
            if level is not None and tag.level != level:
                continue
            for item in tag.simple:
                if item.key == name.upper() and item.default and item.text is None:
                    raise MatroskaWriteError(
                        f"The Matroska tag {item.name} holds binary data; BeatNeat does not "
                        "replace it."
                    )

    def set(self, name: str, level: int, values: Sequence[str]) -> None:
        """Give the slot ``name`` at ``level`` exactly ``values`` (an empty sequence clears it)."""

        self._binary_check(name, level)
        matches = self._matches(name, level)
        current = [item.text for _edit, item in matches]
        if current == list(values):
            return
        for (edit, item), value in zip(matches, values, strict=False):
            if item.text != value:
                item.text = value
                if item.stored is not None:
                    item.stored = _with_text(item.stored, value)
                edit.changed = True
        for edit, item in matches[len(values) :]:
            item.removed = True
            edit.changed = True
        extra = list(values[len(matches) :])
        if extra:
            home = matches[-1][0] if matches else self._tag_for(level)
            for value in extra:
                home.parts.append(("simple", _Simple(None, name.upper(), value)))
            home.changed = True

    def set_anywhere(self, name: str, home: int, values: Sequence[str]) -> None:
        """A name that may sit at any level: its first level keeps it, every other level's
        copy is removed; a new one goes to ``home``."""

        self._binary_check(name, None)
        levels = [edit.level for edit, _item in self._matches(name, None)]
        target = levels[0] if levels else home
        for level in dict.fromkeys(levels):
            if level != target:
                self.set(name, level, ())
        self.set(name, target, values)

    def in_step(self, name: str, values: Sequence[str]) -> None:
        """Keep an alias the file has in step (nothing when the file does not have it)."""

        if self._matches(name, None):
            self.set_anywhere(name, ALBUM_LEVEL, values)

    def _tag_for(self, level: int) -> _TagEdit:
        candidates = [edit for edit in self.edits if edit.file_level and edit.level == level]
        if self.layout == "matroska":
            explicit = [edit for edit in candidates if edit.explicit_level]
            candidates = explicit or candidates
        if candidates:
            return candidates[0]
        edit = _TagEdit(level, True, None, explicit_level=self.layout == "matroska", changed=True)
        position = next(
            (
                index
                for index, other in enumerate(self.edits)
                if other.file_level and other.level < level
            ),
            len(self.edits),
        )
        self.edits.insert(position, edit)
        return edit

    # -- fields

    def title(self, value: str | None) -> None:
        values = () if value is None else (value,)
        self.set("TITLE", ALBUM_LEVEL if self.layout == "ffmpeg" else TRACK_LEVEL, values)
        if self.file.info.has_title:
            self.info_title = (value is not None, value)

    def artists(self, values: Sequence[str]) -> None:
        self.set("ARTIST", ALBUM_LEVEL if self.layout == "ffmpeg" else TRACK_LEVEL, values)

    def album(self, value: str | None) -> None:
        values = () if value is None else (value,)
        if self.layout == "ffmpeg":
            self.set("ALBUM", ALBUM_LEVEL, values)
            return
        self.set("TITLE", ALBUM_LEVEL, values)
        self._mirror("ALBUM", values)

    def album_artist(self, value: str | None) -> None:
        values = () if value is None else (value,)
        if self.layout == "ffmpeg":
            self.set("ALBUM_ARTIST", ALBUM_LEVEL, values)
        else:
            self.set("ARTIST", ALBUM_LEVEL, values)
            self._mirror("ALBUM_ARTIST", values)
        self.in_step("ALBUMARTIST", values)

    def _mirror(self, name: str, values: Sequence[str]) -> None:
        """An FFmpeg name in the album Tag: written while ``matroska_ffmpeg_names`` is on,
        removed while it is off (it would otherwise go stale)."""

        for level in dict.fromkeys(edit.level for edit, _item in self._matches(name, None)):
            if level != ALBUM_LEVEL:
                self.set(name, level, ())
        self.set(name, ALBUM_LEVEL, values if self.ffmpeg_names else ())

    def track(self, number: int | None, total: int | None) -> None:
        number_text = () if number is None else (str(number),)
        total_text = () if total is None else (str(total),)
        if self.layout == "ffmpeg":
            joined = _joined(number, total)
            self.set("PART_NUMBER", ALBUM_LEVEL, joined)
            for alias in ("TRACKNUMBER", "TRACK"):
                self.in_step(alias, number_text)
            for alias in ("TRACKTOTAL", "TOTALTRACKS", "TOTAL_PARTS"):
                self.in_step(alias, total_text)
            return
        self.set("PART_NUMBER", TRACK_LEVEL, number_text)
        self.set("TOTAL_PARTS", TRACK_LEVEL if self.taglib else ALBUM_LEVEL, total_text)
        self.in_step("TRACKNUMBER", number_text)
        for alias in ("TRACKTOTAL", "TOTALTRACKS"):
            self.in_step(alias, total_text)

    def disc(self, number: int | None, total: int | None) -> None:
        number_text = () if number is None else (str(number),)
        total_text = () if total is None else (str(total),)
        joined = _joined(number, total)
        if self.layout == "ffmpeg":
            self.set("DISC", ALBUM_LEVEL, joined)
        else:
            # FFmpeg reads every PART_NUMBER as the track number (and a level-50 one first), so
            # while the FFmpeg names are written the disc number goes to DISC; a file that has a
            # level-50 PART_NUMBER already keeps it in step.
            if not self.ffmpeg_names or self._matches("PART_NUMBER", ALBUM_LEVEL):
                self.set("PART_NUMBER", ALBUM_LEVEL, number_text)
            self.set("TOTAL_PARTS", ALBUM_LEVEL if self.taglib else EDITION_LEVEL, total_text)
            self._mirror("DISC", joined)
        self.in_step("DISCNUMBER", number_text)
        for alias in ("DISCTOTAL", "TOTALDISCS"):
            self.in_step(alias, total_text)

    def date(self, value: str | None) -> None:
        values = () if value is None else (value,)
        if self.layout == "ffmpeg":
            self.set_anywhere("DATE", ALBUM_LEVEL, values)
            self.in_step("DATE_RELEASED", values)
        else:
            self.set_anywhere("DATE_RELEASED", ALBUM_LEVEL, values)
            self._mirror("DATE", values)
        self.in_step("DATE_RECORDED", values)

    def text(self, name: str, values: Sequence[str]) -> None:
        home = ALBUM_LEVEL if self.layout == "ffmpeg" else TRACK_LEVEL
        self.set_anywhere(name, home, values)

    def publisher(self, values: Sequence[str]) -> None:
        self.text("PUBLISHER", values)
        self.in_step("LABEL", values[:1])

    def musicbrainz(self, name: str, field_name: str, values: Sequence[str]) -> None:
        aliases = {
            item.key
            for tag in self.file.file_tags()
            for item in tag.simple
            if field_of_key(item.key) == field_name
        }
        for alias in aliases - {name.upper()}:
            self.set_anywhere(alias, TRACK_LEVEL, ())
        self.text(name, values)

    # -- the new Tags element

    def changed(self) -> bool:
        return self.info_title is not None or any(edit.changed for edit in self.edits)

    def tags_bytes(self) -> bytes | None:
        """The new Tags element (``b""``: no Tag left), or None when the Tags are unchanged."""

        if not any(edit.changed for edit in self.edits):
            return None
        tags: list[bytes] = []
        for edit in self.edits:
            if not edit.changed and edit.stored is not None:
                tags.append(edit.stored)
                continue
            built = self._tag_bytes(edit)
            if built:
                tags.append(built)
        if not tags:
            return b""
        return ml.rebuild(ml.TAGS, tags, crc=self.file.tags_crc)

    def _tag_bytes(self, edit: _TagEdit) -> bytes:
        parts: list[bytes] = []
        simple_count = 0
        other = False
        for kind, part in edit.parts:
            if kind == "raw":
                part_id = ebml.read_header(part, 0).id
                if part_id == TARGETS:
                    parts.append(self._targets(part, edit))
                elif part_id != CRC32_ID:
                    parts.append(part)
                    other = other or part_id != ebml.VOID_ID
                continue
            item: _Simple = part
            if item.removed:
                continue
            simple_count += 1
            parts.append(
                item.stored if item.stored is not None else _new_simple(item.name, item.text)
            )
        if not simple_count and not other:
            return b""
        if not any(ebml.read_header(part, 0).id == TARGETS for part in parts):
            parts.insert(0, _targets(edit.level, explicit=edit.explicit_level))
        crc = edit.stored is not None and ml.has_crc(edit.stored)
        return ml.rebuild(TAG, parts, crc=crc)

    def _targets(self, stored: bytes, edit: _TagEdit) -> bytes:
        children = ml.child_parts(stored)
        # While the FFmpeg names are written, a Tag written into loses its TargetType label
        # ("ALBUM", "TRACK"): FFmpeg would read each of its names as "ALBUM/TITLE". The level
        # stays in TargetTypeValue.
        label = self.ffmpeg_names and any(part_id == TARGET_TYPE for part_id, _part in children)
        implicit = not edit.explicit_level and self.layout == "matroska"
        if not label and not implicit:
            return stored
        kept = [
            part for part_id, part in children if not (self.ffmpeg_names and part_id == TARGET_TYPE)
        ]
        if implicit:
            # A Tag of the Matroska layout written into gets its level stored (50 is the
            # default, so its meaning is the same); FFmpeg's layout is told apart by levels
            # left implicit.
            kept.insert(0, ebml.element(TARGET_TYPE_VALUE, ebml.encode_uint(edit.level)))
        return ml.rebuild(TARGETS, kept, crc=ml.has_crc(stored))

    def info_bytes(self) -> bytes | None:
        if self.info_title is None:
            return None
        keep, value = self.info_title
        parts: list[bytes] = []
        for part_id, part in ml.child_parts(self.file.info_stored):
            if part_id == ml.TITLE:
                if keep and value is not None:
                    parts.append(ebml.element(ml.TITLE, value.encode("utf-8")))
                continue
            parts.append(part)
        new = ml.rebuild(ml.INFO, parts, crc=ml.has_crc(self.file.info_stored))
        return None if new == self.file.info_stored else new


def _joined(number: int | None, total: int | None) -> tuple[str, ...]:
    if number is None:
        return ()
    return (f"{number}/{total}",) if total is not None else (str(number),)


def _targets(level: int, *, explicit: bool = True) -> bytes:
    if not explicit:
        return ebml.master(TARGETS, ())
    return ebml.master(TARGETS, (ebml.element(TARGET_TYPE_VALUE, ebml.encode_uint(level)),))


def _new_simple(name: str, text: str | None) -> bytes:
    return ebml.master(
        SIMPLE_TAG,
        (
            ebml.element(TAG_NAME, name.encode("utf-8")),
            ebml.element(TAG_LANGUAGE, b"und"),
            ebml.element(TAG_DEFAULT, b"\x01"),
            ebml.element(TAG_STRING, (text or "").encode("utf-8")),
        ),
    )


def _with_text(stored: bytes, text: str) -> bytes:
    parts: list[bytes] = []
    replaced = False
    for part_id, part in ml.child_parts(stored):
        if part_id == TAG_STRING and not replaced:
            parts.append(ebml.element(TAG_STRING, text.encode("utf-8")))
            replaced = True
        else:
            parts.append(part)
    if not replaced:
        raise MatroskaWriteError("A Matroska SimpleTag to replace holds no text.")
    return ml.rebuild(SIMPLE_TAG, parts, crc=ml.has_crc(stored))


def _apply_values(editor: _Editor, values: ManagedID3Values) -> None:
    if values.tag_patch is not None:
        _apply_patch(editor, values.tag_patch)
        return
    current = metadata_of(editor.file)
    editor.title(values.title)
    editor.artists(() if values.artist is None else (values.artist,))
    editor.album_artist(values.album_artist)
    editor.album(values.album)
    editor.track(values.track_number, values.track_total)
    editor.disc(values.disc_number, values.disc_total)
    editor.date(values.date)
    if values.genres is not None:
        # Several genres are stored like WMA's: joined with ";" under the Plex form, since
        # FFmpeg-based players read only the last of several GENRE tags.
        editor.text(
            "GENRE", stored_genre_values(values.genres, value_form(values.genre_format, "asf"))
        )
    elif values.genre is None or current.genre != values.genre:
        editor.text("GENRE", () if values.genre is None else (values.genre,))
    exact = values.exact_credits
    if exact is not None and exact.composer is not None:
        editor.text("COMPOSER", exact.composer)
    elif values.composer is not None and not credit_unchanged(current.composer, values.composer):
        editor.text("COMPOSER", (values.composer,))
    if exact is not None and exact.producer is not None:
        editor.text("PRODUCER", exact.producer)
    elif values.producer is not None and not credit_unchanged(current.producer, values.producer):
        editor.text("PRODUCER", credit_entries(values.producer))
    if exact is not None and exact.publisher is not None:
        editor.publisher(exact.publisher)
    elif values.publisher is not None and not credit_unchanged(current.publisher, values.publisher):
        editor.publisher((values.publisher,))
    if values.musicbrainz is not None:
        for field_name in values.musicbrainz.managed_fields():
            editor.musicbrainz(
                MATROSKA_KEYS[field_name], field_name, values.musicbrainz.value(field_name) or ()
            )


def _apply_patch(editor: _Editor, patch: Any) -> None:
    from beatneat.audio.tag_editor import validate_tag_patch

    validate_tag_patch(patch)
    fields: dict[str, tuple[str, ...]] = dict(patch.fields)
    unknown = [name for name in fields if name not in EDITABLE_FIELDS]
    if unknown:
        raise MatroskaWriteError(
            f"{unknown[0].replace('_', ' ').capitalize()} is unavailable for Matroska files."
        )

    def one(name: str) -> str | None:
        return fields[name][0] if fields.get(name) else None

    def number(name: str) -> int | None:
        if name not in fields:
            # A position edited without its total keeps the total the file has.
            current = getattr(metadata_of(editor.file), name)
            return current if isinstance(current, int) else None
        text = one(name)
        return None if text is None else int(text)

    if "title" in fields:
        editor.set(
            "TITLE", ALBUM_LEVEL if editor.layout == "ffmpeg" else TRACK_LEVEL, fields["title"]
        )
        if editor.file.info.has_title:
            editor.info_title = (bool(fields["title"]), one("title"))
    if "artist" in fields:
        editor.artists(fields["artist"])
    if "album_artist" in fields:
        editor.album_artist(one("album_artist"))
    if "album" in fields:
        editor.album(one("album"))
    # A number or a total edited alone keeps the other as the file has it.
    if "track_number" in fields or "track_total" in fields:
        editor.track(number("track_number"), number("track_total"))
    if "disc_number" in fields or "disc_total" in fields:
        editor.disc(number("disc_number"), number("disc_total"))
    if "date" in fields:
        editor.date(one("date"))
    if "genre" in fields:
        editor.text("GENRE", fields["genre"])
    for name, tag_name in (("composer", "COMPOSER"), ("producer", "PRODUCER")):
        if name in fields:
            editor.text(tag_name, fields[name])
    if "publisher" in fields:
        editor.publisher(fields["publisher"])


def _attachments_with_cover(file: MatroskaFile, artwork: EmbeddedArtwork) -> bytes:
    replaced = [item for item in file.attachments if item.front_cover]
    kept = [item.stored for item in file.attachments if not item.front_cover]
    used = {item.uid for item in file.attachments if not item.front_cover}
    uid = replaced[0].uid if replaced and replaced[0].uid else _cover_uid(artwork.data, used)
    parts = [
        ebml.element(FILE_DESCRIPTION, artwork.description.encode("utf-8")),
        ebml.element(FILE_NAME, _COVER_NAME[artwork.mime_type].encode("utf-8")),
        ebml.element(FILE_MEDIA_TYPE, artwork.mime_type.encode("ascii")),
        ebml.element(FILE_DATA, artwork.data),
        ebml.element(FILE_UID, ebml.encode_uint(uid)),
    ]
    cover = ebml.master(ATTACHED_FILE, parts)
    return ml.rebuild(ml.ATTACHMENTS, [cover, *kept], crc=file.attachments_crc)


def _cover_uid(data: bytes, used: set[int]) -> int:
    seed = b"mp3-cleaner-matroska-cover"
    while True:
        digest = hashlib.sha256(seed + data).digest()
        uid = int.from_bytes(digest[:8], "big")
        if uid and uid not in used:
            return uid
        seed = digest


# -- the writer: where it goes ------------------------------------------------------------------


def _change(
    file: MatroskaFile,
    *,
    tags: bytes | None = None,
    attachments: bytes | None = None,
    info: bytes | None = None,
) -> ml.Change:
    replace_map: dict[int, bytes] = {}
    insert: list[tuple[int, bytes]] = []
    layout = file.layout
    for element_id, data in ((ml.TAGS, tags), (ml.ATTACHMENTS, attachments), (ml.INFO, info)):
        if data is None:
            continue
        existing = layout.first(element_id)
        if existing is not None:
            replace_map[existing.start] = data
        elif data:
            insert.append((element_id, data))
    # Attachments go before Tags (the order mkvmerge and the specification's examples use).
    insert.sort(key=lambda entry: entry[0] != ml.ATTACHMENTS)
    return ml.Change(replace=replace_map, insert=tuple(insert))


def _write_in_place(path: Path, file: MatroskaFile, change: ml.Change) -> ml.Plan:
    with path.open("rb") as stream:
        plan = ml.plan_relayout(file.layout, stream, change)
    ml.apply_plan(path, plan)
    return plan


@dataclass(frozen=True, slots=True)
class _Before:
    audio: bytes
    kept: bytes
    cues: tuple[str, ...]
    seek_targets: frozenset[int]
    # Per Cluster: whether its stored Position names its place (None: it stores none).
    positions: tuple[bool | None, ...] = ()


def _state(path: Path) -> _Before:
    with path.open("rb") as stream:
        layout = ml.read_layout(stream, path.stat().st_size)
        ml.require_indexes(layout, stream)
        clusters = layout.cluster_index()
        cues = tuple(
            ml.cue_digest(ml.read_element(stream, item, ml.MAX_OTHER_BYTES), clusters)
            for item in layout.all(ml.CUES)
        )
        targets: set[int] = set()
        for item in layout.all(ml.SEEK_HEAD):
            targets.update(
                target
                for target, _position in ml.seek_entries(
                    ml.read_element(stream, item, ml.MAX_OTHER_BYTES)
                )
            )
    audio, positions = ml.audio_state(path)
    return _Before(audio, ml.kept_digest(path), cues, frozenset(targets), positions)


def _verify(
    path: Path, before: _Before, label: str, *, removed: frozenset[int] = frozenset()
) -> None:
    try:
        after = _state(path)
    except Exception as exc:
        raise ID3WriteError(f"The staged {label} copy could not be read back: {exc}") from exc
    if after.audio != before.audio:
        raise ID3WriteError(f"The staged {label} copy changed the audio data.")
    if after.kept != before.kept:
        raise ID3WriteError(f"The staged {label} copy changed its chapters or other elements.")
    if after.cues != before.cues:
        raise ID3WriteError(f"The staged {label} copy changed its seek index (Cues).")
    if not (before.seek_targets - removed) <= after.seek_targets:
        raise ID3WriteError(f"The staged {label} copy lost an entry of its index (SeekHead).")
    # A Cluster's Position that named its place still does (or became a Void), and none is
    # added; one that was already wrong may be corrected.
    if len(after.positions) != len(before.positions) or any(
        (was is None and now is not None) or (was is not False and now is False)
        for was, now in zip(before.positions, after.positions, strict=True)
    ):
        raise ID3WriteError(
            f"The staged {label} copy would leave a Cluster's stored position wrong."
        )


def _require_file_writable(file: MatroskaFile) -> None:
    label = file.label
    if file.layout.trailing_bytes:
        raise MatroskaWriteError(
            f"{file.layout.trailing_bytes:,} bytes follow this {label} file's Segment (a second "
            "Segment or other data); BeatNeat reads the file and does not write it."
        )
    video = [track for track in file.tracks if track.kind in {_VIDEO, _COMPLEX}]
    if video:
        raise MatroskaWriteError(
            f"This {label} file has a video track ({video[0].codec or 'unknown codec'}). "
            f"BeatNeat writes {label} files with audio tracks only; it reads this one and does "
            "not write it."
        )
    if not file.audio_tracks:
        raise CodecMismatchError(f"The {label} file has no audio track.")
    if any(track.encrypted for track in file.tracks):
        raise MatroskaWriteError(
            f"This {label} file has an encrypted track; BeatNeat reads it and does not write it."
        )
    for name, count in (
        ("Tags", len(file.layout.all(ml.TAGS))),
        ("Attachments", len(file.layout.all(ml.ATTACHMENTS))),
    ):
        if count > 1:
            raise MatroskaWriteError(
                f"This {label} file has {count} {name} elements; BeatNeat writes files with "
                "one at most."
            )
    bad = [
        item.name
        for tag in file.file_tags()
        for item in tag.simple
        if not item.exact and field_of(item.name, tag.level, tag_layout(file), _taglib_totals(file))
    ]
    if bad or not file.info.title_exact:
        raise MatroskaWriteError(
            f"A {label} tag ({(bad or ['Title'])[0]}) is not valid UTF-8 text; BeatNeat does "
            "not replace it."
        )


def require_matroska_writable(path: Path) -> None:
    """The writer's source preconditions, read-only: an EBML Matroska or WebM header, the
    structure walk, the indexes, one Info and Tracks, an audio track and no video track."""

    try:
        file = read_file(path)
        _require_file_writable(file)
        with path.open("rb") as stream:
            ml.require_indexes(file.layout, stream)
    except ID3WriteError:
        raise
    except ml.NotMatroskaError as exc:
        raise CodecMismatchError(
            f"The file is not a Matroska or WebM container ({exc}); another format stored under "
            "a Matroska name cannot be modified safely."
        ) from exc
    except Exception as exc:  # a damaged file is a refusal with its reason, never a crash
        raise ID3WriteError(f"The Matroska structure could not be verified: {exc}") from exc


def _refuse_unsupported(values: ManagedID3Values, label: str) -> None:
    for name, refused in (
        ("disc titles", values.disc_title.title if values.disc_title is not None else None),
        ("classical work and movement tags", values.classical_tags),
        ("lyrics", values.lyrics),
        ("loudness tags", values.loudness_tags),
        ("BPM or key tags", values.musical_tags),
        ("rating frames", values.user_frames),
        ("album frames", values.album_frames),
        ("an exact involved-people list", values.involved_people),
    ):
        if refused is not None:
            raise MatroskaWriteError(f"BeatNeat does not write {name} to {label} files.")


def stage_matroska_metadata_copy(source: Path, destination: Path, values: ManagedID3Values) -> Path:
    """Create a verified staged copy whose audio, chapters and indexes are the source's."""

    if values.planned_sorts is not None:
        raise MatroskaWriteError("Sort names are not supported for Matroska or WebM.")
    require_staging_paths(source, destination)
    label = LABEL
    created = False
    try:
        file = read_file(source)
        label = file.label
        _refuse_unsupported(values, label)
        _require_file_writable(file)
        before = _state(source)
        preservation = tag_preservation.PreservationCheck.start(
            source,
            source.suffix,
            tag_preservation.metadata_scope(values, metadata_of(file)),
        )
        editor = _Editor(file, ffmpeg_names=values.matroska_ffmpeg_names)
        _apply_values(editor, values)
        with read_slot():
            shutil.copy2(source, destination)
        created = True
        tags = editor.tags_bytes()
        info = editor.info_bytes()
        if tags is not None or info is not None:
            _write_in_place(destination, file, _change(file, tags=tags, info=info))
        removed = frozenset({ml.TAGS}) if tags == b"" else frozenset()
        _verify(destination, before, label, removed=removed)
        written = read_file(destination)
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(destination, values.tag_patch, suffix=source.suffix)
        else:
            require_managed_values(metadata_of(written), values, label)
        if values.musicbrainz is not None:
            from beatneat.audio.release_identity import musicbrainz_values_written

            if not musicbrainz_values_written(tag_pairs(written), values.musicbrainz):
                raise ID3WriteError(
                    f"The staged {label} copy failed MusicBrainz identifier verification."
                )
        tag_preservation.require_exact_credits(
            destination, source.suffix, values.exact_credits, label=label
        )
        preservation.finish(destination, label)
    except Exception as exc:
        if created:
            discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := file_system_error(exc)) is not None:
            raise staging_os_error(os_error, label) from exc
        raise ID3WriteError(
            f"The staged {label} metadata copy could not be written and verified safely: {exc}"
        ) from exc
    return destination


def verify_front_cover(written: MatroskaFile, artwork: EmbeddedArtwork, label: str) -> None:
    fronts = [item for item in written.attachments if item.front_cover]
    if (
        len(fronts) != 1
        or not written.attachments
        or written.attachments[0] is not fronts[0]
        or fronts[0].data != artwork.data
        or fronts[0].mime != artwork.mime_type
        or fronts[0].name != _COVER_NAME[artwork.mime_type]
    ):
        raise ID3WriteError(f"The staged {label} copy failed embedded-artwork verification.")


def replace_matroska_artwork_in_staged_copy(staged: Path, artwork: EmbeddedArtwork) -> Path:
    """Make one ``cover.jpg``/``cover.png`` attachment the front cover of a staged copy."""

    if not staged.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    try:
        file = read_file(staged)
        label = file.label
        if file.webm:
            raise MatroskaWriteError(
                "WebM files cannot hold a cover: the WebM format has no attachments. Nothing "
                "was written."
            )
        portable_cover_required(artwork.mime_type, label)
        _require_file_writable(file)
        before = _state(staged)
        # The staged copy's name ends with the operation's marker: the snapshot is told the
        # format by the file's DocType.
        suffix = ".webm" if file.webm else ".mka"
        preservation = tag_preservation.PreservationCheck.start(
            staged, suffix, tag_preservation.cover_scope()
        )
        _write_in_place(
            staged, file, _change(file, attachments=_attachments_with_cover(file, artwork))
        )
        _verify(staged, before, label)
        written = read_file(staged)
        verify_front_cover(written, artwork, label)
        preservation.finish(staged, label)
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        raise ID3WriteError(
            f"The staged Matroska artwork copy could not be verified safely: {exc}"
        ) from exc
    return staged


def matroska_audio_payload_digest(path: Path) -> bytes:
    """SHA-256 of the tracks, the Info without its Title and every Cluster's blocks."""

    try:
        return ml.audio_digest(path)
    except (OSError, EbmlError) as exc:
        raise ID3WriteError("The Matroska audio data could not be verified.") from exc


# -- the integrity audit -----------------------------------------------------------------------


def audit_matroska_structure(handle: BinaryIO, file_size: int) -> StructureAudit:
    """Bounded checks: the EBML header, every top-level element's bounds, the metadata CRCs,
    the tracks (an audio track; a video track is noted) and the indexes. A file no check can
    read is a finding of its own, so one damaged file never stops an audit batch."""

    try:
        return _audit(handle, file_size)
    except OSError:
        raise  # the audit reports an unreadable file in its own words
    except Exception as exc:
        return StructureAudit(
            findings=(
                StructureFinding(
                    "matroska_structure_invalid",
                    "fail",
                    f"The Matroska structure could not be checked: {exc or exc.__class__.__name__}",
                ),
            ),
            bytes_read=4096,
        )


def _audit(handle: BinaryIO, file_size: int) -> StructureAudit:
    try:
        file = _structure(handle, file_size)
    except ml.MatroskaStructureError as exc:
        code = "matroska_truncated" if exc.truncated else "matroska_structure_invalid"
        return StructureAudit(findings=(StructureFinding(code, "fail", str(exc)),), bytes_read=4096)
    except EbmlError as exc:
        return StructureAudit(
            findings=(StructureFinding("matroska_structure_invalid", "fail", str(exc)),),
            bytes_read=4096,
        )
    findings: list[StructureFinding] = []
    label = WEBM_LABEL if file.layout.doc_type == "webm" else LABEL
    if not any(track.kind == _AUDIO for track in file.tracks):
        findings.append(
            StructureFinding(
                "matroska_structure_invalid", "fail", f"The {label} file has no audio track."
            )
        )
    video = [track.codec or "unknown codec" for track in file.tracks if track.kind == _VIDEO]
    if video:
        named = ", ".join(dict.fromkeys(video))
        findings.append(
            StructureFinding(
                "matroska_contains_video",
                "attention",
                f"Not an audio-only file: a {label} video track ({named}) was found. "
                "BeatNeat reads its tags and does not write them.",
            )
        )
    if any(track.encrypted for track in file.tracks):
        findings.append(
            StructureFinding(
                "matroska_encrypted",
                "attention",
                f"A {label} track is encrypted; it may not play without its key.",
            )
        )
    if file.layout.trailing_bytes:
        findings.append(
            StructureFinding(
                "matroska_trailing_bytes",
                "attention",
                f"{file.layout.trailing_bytes:,} bytes follow the {label} Segment (a second "
                "Segment or other data); BeatNeat does not write the file.",
            )
        )
    try:
        ml.require_indexes(file.layout, handle)
    except (EbmlError, ValueError) as exc:
        findings.append(StructureFinding("matroska_index_damaged", "attention", str(exc)))
    if not any(item.id == ml.CLUSTER for item in file.layout.elements):
        findings.append(
            StructureFinding(
                "matroska_truncated", "fail", f"The {label} file holds no audio clusters."
            )
        )
    clusters = sum(1 for item in file.layout.elements if item.id == ml.CLUSTER)
    return StructureAudit(
        findings=tuple(findings),
        frames_confirmed=min(clusters, 2),
        bytes_read=file.layout.bytes_read + len(file.info_stored),
    )


# -- what the audio is (the quality analysis and the duplicates ranking) ----------------------

_CODECS: Final[dict[str, str]] = {
    "A_FLAC": "flac",
    "A_ALAC": "alac",
    "A_VORBIS": "vorbis",
    "A_OPUS": "opus",
    "A_MPEG/L3": "mp3",
    "A_MPEG/L2": "mp2",
    "A_WAVPACK4": "wavpack",
    "A_AC3": "ac3",
    "A_EAC3": "eac3",
    "A_DTS": "dts",
    "A_TRUEHD": "truehd",
}


def codec_name(codec_id: str) -> str:
    """The quality analysis's name of a Matroska CodecID (``A_PCM/INT/LIT``: ``wav``, the
    uncompressed PCM a WAV holds)."""

    if codec_id in _CODECS:
        return _CODECS[codec_id]
    if codec_id.startswith("A_AAC"):
        return "aac"
    if codec_id.startswith("A_PCM/"):
        return "wav"
    return codec_id.removeprefix("A_").casefold() or "unknown"


def header_facts(path: Path) -> HeaderFacts:
    """What the Matroska headers say about the main audio track (read without decoding)."""

    file = read_file(path, quick=True)
    track = file.main_audio
    if track is None:
        raise ml.MatroskaStructureError("The file has no audio track.")
    codec = codec_name(track.codec)
    lossless = codec in LOSSLESS_CODECS or codec == "truehd"
    technical = _technical(file)
    return HeaderFacts(
        codec=codec,
        lossless=lossless,
        drm=track.encrypted,
        bitrate_kbps=round(technical.bitrate / 1000.0, 1) if technical.bitrate else None,
        sample_rate=technical.sample_rate,
        channels=technical.channels,
        bits_per_sample=track.bit_depth if lossless else None,
        encoder=file.info.writing_app or None,
        duration_seconds=round(technical.duration_seconds, 3)
        if technical.duration_seconds
        else None,
        replaygain=any("REPLAYGAIN" in name.upper() for name, _text in tag_pairs(file)),
    )


def truncated_duration(path: Path) -> float | None:
    """For a decode only. Recover Info and Tracks before the first Cluster of a short copy.

    Duration belongs to the whole Segment. Only use it for a single audio track, and only
    from complete elements (including their CRC checks). Never return a writable layout.
    """

    with path.open("rb") as stream:
        limit = min(path.stat().st_size, 1024 * 1024)
        _, reader, _, segment, _ = ml.read_segment_header(stream, limit)
        if segment.size is not None:
            limit = min(limit, segment.end)
        position = segment.data_start
        stored: dict[int, bytes] = {}
        for _ in range(64):
            item = reader.header(position, limit)
            if item.id == ml.CLUSTER:
                break
            if item.size is None or item.end > limit:
                return None
            if item.id in {ml.INFO, ml.TRACKS}:
                if item.id in stored:
                    return None
                element = ml.TopElement(item.id, item.start, item.data_start, item.end)
                stored[item.id] = ml.read_element(stream, element, limit)
            position = item.end
        else:
            return None
    if ml.INFO not in stored or ml.TRACKS not in stored:
        return None
    tracks = [
        _parse_track(part)
        for part_id, part in ml.child_parts(stored[ml.TRACKS])
        if part_id == ml.TRACK_ENTRY
    ]
    if len(tracks) != 1 or tracks[0].kind != _AUDIO:
        return None
    seconds = _duration_seconds(_parse_info(stored[ml.INFO]))
    return round(seconds, 3) if seconds else None


def matroska_lossless(path: str | PathLike[str]) -> bool:
    """Whether the main audio track is a lossless codec (FLAC, ALAC, PCM, TrueHD)."""

    try:
        return main_codec_is_lossless(path) is True
    except (OSError, EbmlError):
        return False


def main_codec_is_lossless(path: str | PathLike[str]) -> bool | None:
    """0.9.10: :func:`matroska_lossless`, but None without an audio track, and an error when the
    file can't be read."""

    track = read_file(path, quick=True).main_audio
    if track is None:
        return None
    codec = codec_name(track.codec)
    return codec in LOSSLESS_CODECS or codec == "truehd"


class ConversionComments:
    """A Matroska file's tags as Vorbis comments, for Format conversion's tag carry-over.

    The managed fields under their Vorbis names, every other default-language file-level name as
    it is stored, and each tag in another language as ``NAME-language`` (so the conversion lists
    it as a field the target leaves out). Supports what the carry-over asks of a Vorbis comment
    block: ``items()``, ``get()`` (any letter case), ``[]`` and iteration of (name, value).
    """

    def __init__(self, values: Mapping[str, Sequence[str]], *, chapters: bool = False) -> None:
        self._values = {name: list(texts) for name, texts in values.items() if texts}
        # 0.9.11: whether the file has chapters. Conversion doesn't read them, but names them.
        self.has_chapters = chapters

    def items(self) -> list[tuple[str, list[str]]]:
        return list(self._values.items())

    def get(self, name: str, default: object = None) -> object:
        for key, values in self._values.items():
            if key.casefold() == name.casefold():
                return values
        return default

    def __getitem__(self, name: str) -> list[str]:
        found = self.get(name)
        if not isinstance(found, list):
            raise KeyError(name)
        return found

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter([(key, value) for key, values in self._values.items() for value in values])

    def __len__(self) -> int:
        return len(self._values)


def conversion_comments(path: str | PathLike[str]) -> ConversionComments:
    """A Matroska or WebM source's tags for Format conversion (see ``ConversionComments``)."""

    file = read_file(path)
    metadata = metadata_of(file)
    file_layout = tag_layout(file)
    taglib = _taglib_totals(file)
    values: dict[str, list[str]] = {
        "TITLE": [] if metadata.title is None else [metadata.title],
        "ARTIST": list(metadata.artists),
        "ALBUMARTIST": [] if metadata.album_artist is None else [metadata.album_artist],
        "ALBUM": [] if metadata.album is None else [metadata.album],
        "GENRE": list(metadata.genres),
        "DATE": [] if metadata.date is None else [metadata.date],
        "COMPOSER": list(_texts(_found(file, "COMPOSER"))),
        "PRODUCER": list(_texts(_found(file, "PRODUCER"))),
        "PUBLISHER": [] if metadata.publisher is None else [metadata.publisher],
    }
    for name, number in (
        ("TRACKNUMBER", metadata.track_number),
        ("TRACKTOTAL", metadata.track_total),
        ("DISCNUMBER", metadata.disc_number),
        ("DISCTOTAL", metadata.disc_total),
    ):
        values[name] = [] if number is None else [str(number)]
    for tag in file.file_tags():
        for item in tag.simple:
            if item.text is None or item.key in _TECHNICAL:
                continue
            managed = field_of(item.name, tag.level, file_layout, taglib)
            if not item.default:
                values.setdefault(f"{item.key}-{item.language}", []).append(item.text)
            elif managed is None or managed.startswith("musicbrainz:"):
                values.setdefault(item.key, []).append(item.text)
    chapters = any(element.id == ml.CHAPTERS for element in file.layout.elements)
    return ConversionComments(values, chapters=chapters)


def has_video_track(path: str | PathLike[str]) -> bool:
    """Whether a Matroska or WebM file holds a video track (a music video or a concert film):
    such a file is read only and takes no part in Duplicates. False when it cannot be read."""

    try:
        source = Path(path)
        stat = source.stat()
        return _video_track(str(source), stat.st_size, stat.st_mtime_ns)
    except (OSError, EbmlError, ValueError):
        return False


@functools.lru_cache(maxsize=4096)
def _video_track(path: str, size: int, _modified: int) -> bool:
    with Path(path).open("rb") as stream:
        structure = _structure(stream, size, quick=True)
    return any(track.kind in {_VIDEO, _COMPLEX} for track in structure.tracks)


def matroska_video_tracks(stream: BinaryIO, size: int) -> tuple[str, ...] | None:
    """The codec IDs of an open Matroska or WebM file's video tracks (a video or a complex
    track; ``()`` for none), read like :func:`has_video_track` from the elements before the
    first Cluster, bounded. None when its tracks cannot be read. 0.8.62: the reader that
    ``application/video_tracks.VIDEO_TRACK_READERS`` holds for both formats."""

    try:
        structure = _structure(stream, size, quick=True)
    except (OSError, EbmlError, ValueError):
        return None
    return tuple(
        track.codec or "unknown codec"
        for track in structure.tracks
        if track.kind in {_VIDEO, _COMPLEX}
    )


def has_only_audio_tracks(path: str | PathLike[str]) -> bool | None:
    """Whether every track of a Matroska or WebM file is an audio track (0.8.62: only such a
    file is proposed the ``.mka`` name, ``matroska_rename_to_mka``).

    True for one or more tracks, all of TrackType 2 (audio). False when a track is of another
    type (video, subtitles, a complex, logo, buttons, control or metadata track, or a track
    without a type) or the file has no track. None when its tracks cannot be read: not an EBML
    Matroska or WebM file, a damaged header or Tracks element, or an unreadable file. Read like
    ``has_video_track``: the elements before the first Cluster, cached per file version.
    """

    try:
        source = Path(path)
        stat = source.stat()
        kinds = _track_kinds(str(source), stat.st_size, stat.st_mtime_ns)
    except (OSError, EbmlError, ValueError):
        return None
    return bool(kinds) and all(kind == _AUDIO for kind in kinds)


@functools.lru_cache(maxsize=4096)
def _track_kinds(path: str, size: int, _modified: int) -> tuple[int, ...]:
    with Path(path).open("rb") as stream:
        structure = _structure(stream, size, quick=True)
    return tuple(track.kind for track in structure.tracks)


def matroska_tag_names(path: str | PathLike[str]) -> Mapping[str, tuple[str, ...]]:
    """Every default-language file-level tag by name (diagnostics and tests)."""

    found: dict[str, list[str]] = {}
    for name, text in tag_pairs(read_file(path)):
        found.setdefault(name.upper(), []).append(text)
    return {name: tuple(values) for name, values in found.items()}


BACKEND = MediaBackend(
    inspect=inspect_matroska,
    read_front_cover=read_matroska_front_cover,
    read_compilation_flag=read_matroska_compilation_flag,
    stage_metadata_copy=stage_matroska_metadata_copy,
    replace_artwork_in_staged_copy=replace_matroska_artwork_in_staged_copy,
    audio_payload_digest=matroska_audio_payload_digest,
    audit_structure=audit_matroska_structure,
    require_writable=require_matroska_writable,
)
