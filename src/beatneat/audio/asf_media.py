"""WMA (ASF) inspection, integrity structure and verified copy-on-stage writing (0.7.41).

An ASF file is a Header Object (file and stream properties, codec list, the content description
and extended content description that hold most tags, and a header extension whose metadata
objects can hold more), a Data Object with the audio packets, and optional index objects. Tags
and covers live only in the Header Object, so a write rewrites the header and never an audio
packet: the staged copy is verified by comparing a digest of the stream properties, the file
properties (without the file size field) and every byte from the Data Object to the end of the
file.

Managed attributes: Title, Author (artist), WM/AlbumArtist, WM/AlbumTitle, WM/TrackNumber (with
TotalTracks for a total), WM/PartOfSet ("n/N"), WM/Year, WM/Genre, WM/Composer, WM/Producer and
WM/Publisher. A write keeps the attribute type a file uses for WM/TrackNumber (text or number),
keeps aliases it already carries (WM/TrackTotal, TotalDiscs, the zero-based WM/Track) in step and
touches no other attribute (MusicBrainz identifiers, WM/ARTISTS, ratings ...). Names are compared
ignoring case for the managed fields: ffmpeg writes a lower-case "title" next to Title and reads it
first. The front cover is one WM/Picture attribute (type 3).
"""

from __future__ import annotations

import hashlib
import shutil
import struct
import uuid
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO, cast

from mutagen import MutagenError
from mutagen.asf import ASF
from mutagen.asf._attrs import ASFByteArrayAttribute, ASFDWordAttribute

from beatneat.audio import tag_preservation
from beatneat.audio.credit_values import credit_entries, credit_unchanged
from beatneat.audio.formats import MediaBackend, StructureAudit, StructureFinding
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    EMPTY_TECHNICAL_METADATA,
    EmbeddedArtworkPreview,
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
from beatneat.audio.release_identity import apply_asf_musicbrainz
from beatneat.audio.tag_support import (
    FRONT_COVER,
    clean_texts,
    first_text,
    format_position,
    is_zero_filled,
    joined_text,
    leading_year,
    portable_cover_required,
    position,
    require_managed_values,
    require_musicbrainz_values,
    require_staging_paths,
    validate_preview_limit,
    verified_image_type,
)
from beatneat.domain.genre_values import split_genre_values, stored_genre_values, value_form
from beatneat.media_reads import read_slot

_LABEL = "WMA"
_CHUNK = 1024 * 1024
_MAX_HEADER_OBJECTS = 1_024


def _guid(text: str) -> bytes:
    return uuid.UUID(text).bytes_le


HEADER_GUID = _guid("75B22630-668E-11CF-A6D9-00AA0062CE6C")
DATA_GUID = _guid("75B22636-668E-11CF-A6D9-00AA0062CE6C")
# GUID, size, file id, total data packets, reserved: the Data Object header before its packets.
_DATA_OBJECT_HEADER = 50
FILE_PROPERTIES_GUID = _guid("8CABDCA1-A947-11CF-8EE4-00C00C205365")
STREAM_PROPERTIES_GUID = _guid("B7DC0791-A9B7-11CF-8EE6-00C00C205365")
AUDIO_STREAM_GUID = _guid("F8699E40-5B4D-11CF-A8FD-00805F5C442B")
VIDEO_STREAM_GUID = _guid("BC19EFC0-5B4D-11CF-A8FD-00805F5C442B")
MARKER_GUID = _guid("F487CD01-A951-11CF-8EE6-00C00C205365")
_ENCRYPTION_GUIDS = frozenset(
    {
        _guid("2211B3FB-BD23-11D2-B4B7-00A0C955FC6E"),  # Content Encryption
        _guid("298AE614-2622-4C17-B935-DAE07EE9289C"),  # Extended Content Encryption
    }
)

_TITLE = "Title"
_AUTHOR = "Author"
_ALBUM_ARTIST = "WM/AlbumArtist"
_ALBUM = "WM/AlbumTitle"
_TRACK = "WM/TrackNumber"
_LEGACY_TRACK = "WM/Track"
_TRACK_TOTAL_KEYS = ("TotalTracks", "WM/TrackTotal")
_DISC = "WM/PartOfSet"
_DISC_TOTAL = "TotalDiscs"
_YEAR = "WM/Year"
_GENRE = "WM/Genre"
_COMPOSER = "WM/Composer"
_PRODUCER = "WM/Producer"
_PUBLISHER = "WM/Publisher"
_PICTURE = "WM/Picture"
_COMPILATION = "WM/IsCompilation"
_FRONT_COVER_PICTURE_TYPES = frozenset({0, 3})


class AsfStructureError(ValueError):
    """The ASF container structure is not what the specification requires."""


@dataclass(frozen=True, slots=True)
class AsfLayout:
    """What a bounded walk of the ASF Header Object found."""

    header_size: int
    file_properties: bytes
    stream_properties: tuple[bytes, ...]
    encrypted: bool
    marks: int = 0  # 0.9.12: the entries of the Marker Object, as chapters have them

    def stream_types(self) -> tuple[bytes, ...]:
        return tuple(payload[:16] for payload in self.stream_properties)


# ---------------------------------------------------------------------------------------------
# Reading


def inspect_asf(path: str | PathLike[str]) -> InspectionResult:
    """Inspect a WMA (ASF) file without modifying it."""

    try:
        audio = _load(path)
        tags = audio.tags
        info = audio.info
        length = _positive_float(getattr(info, "length", None))
        bitrate = _positive_int(getattr(info, "bitrate", None))
        if bitrate is None and length:
            # 0.7.58: the stream properties' average bytes per second may be 0; the rate is
            # then the Data Object's audio packets over the playing time.
            bitrate = _data_object_bitrate(Path(path), length)
        technical = TechnicalMetadata(
            duration_seconds=length,
            bitrate=bitrate,
            sample_rate=_positive_int(getattr(info, "sample_rate", None)),
            channels=_positive_int(getattr(info, "channels", None)),
        )
        return InspectionResult(
            status="ok" if len(tags) else "no_tags",
            metadata=_metadata(tags),
            technical=technical,
        )
    except (MutagenError, OSError, TypeError, ValueError, IndexError, struct.error) as exc:
        message = (
            "The file is zero-filled and contains no recoverable WMA audio data."
            if is_zero_filled(Path(path))
            else str(exc) or exc.__class__.__name__
        )
        return InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=EMPTY_TECHNICAL_METADATA,
            error_message=message,
        )


def read_asf_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """The front WM/Picture (else the first picture), verified and bounded."""

    validate_preview_limit(maximum_bytes)
    pictures = [
        picture
        for value in _values(_load(path).tags, _PICTURE)
        if (picture := parse_picture(_raw(value))) is not None
    ]
    if not pictures:
        return None
    _kind, mime, description, data = next(
        (item for item in pictures if item[0] == FRONT_COVER), pictures[0]
    )
    mime_type = verified_image_type(data, mime, maximum_bytes=maximum_bytes)
    return EmbeddedArtworkPreview(
        data=data, mime_type=mime_type, description=description.strip() or "Embedded cover"
    )


def read_asf_compilation_flag(path: str | PathLike[str]) -> bool:
    return any(
        _raw(value) is True or str(_raw(value)).strip().casefold() in {"1", "true", "yes"}
        for value in _values(_load(path).tags, _COMPILATION)
    )


# ---------------------------------------------------------------------------------------------
# Writing


def stage_asf_metadata_copy(source: Path, destination: Path, values: ManagedID3Values) -> Path:
    """Create a verified staged WMA copy whose audio packets are the source's."""

    if values.disc_title is not None and values.disc_title.title is not None:
        raise ID3WriteError("WMA has no supported disc title encoding.")
    if values.classical_tags is not None:
        raise ID3WriteError("WMA has no supported classical movement tag encoding.")
    if values.planned_sorts is not None:
        raise ID3WriteError("Sort names are not supported for WMA.")
    require_staging_paths(source, destination)
    try:
        before = asf_audio_payload_digest(source)
        # 0.7.54: every attribute this write does not manage must come back exactly.
        preservation = tag_preservation.PreservationCheck.start(
            source,
            ".wma",
            tag_preservation.metadata_scope(values, inspect_asf(source).metadata),
        )
        with read_slot():
            shutil.copy2(source, destination)
        audio = _load(destination)
        _apply_managed_values(audio.tags, values)
        audio.save()
        if asf_audio_payload_digest(destination) != before:
            raise ID3WriteError("The staged WMA copy changed the audio packets.")
        inspected = inspect_asf(destination)
        if inspected.status == "error":
            raise ID3WriteError("The staged WMA copy could not be parsed after writing.")
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(destination, values.tag_patch, suffix=".wma")
        else:
            require_managed_values(inspected.metadata, values, _LABEL)
        require_musicbrainz_values(_load(destination).tags, values, _LABEL)
        tag_preservation.require_exact_credits(
            destination, ".wma", values.exact_credits, label=_LABEL
        )
        preservation.finish(destination, _LABEL)
    except Exception as exc:
        discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := file_system_error(exc)) is not None:
            raise staging_os_error(os_error, _LABEL) from exc
        raise ID3WriteError(
            "The staged WMA metadata copy could not be written and verified safely."
        ) from exc
    return destination


def apply_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    # 0.7.54: only front-cover pictures (type 3 and the "other" type 0) are replaced; every
    # other WM/Picture (back cover, artist ...) is kept after the new front cover.
    kept = [
        value
        for value in _values(audio.tags, _PICTURE)
        if (picture := parse_picture(_raw(value))) is None
        or picture[0] not in _FRONT_COVER_PICTURE_TYPES
    ]
    audio.tags[_PICTURE] = [
        cast(Any, ASFByteArrayAttribute)(
            build_picture(FRONT_COVER, artwork.mime_type, artwork.description, artwork.data)
        ),
        *kept,
    ]


def verify_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    written = [parse_picture(_raw(value)) for value in _values(audio.tags, _PICTURE)]
    fronts = [
        picture
        for picture in written
        if picture is not None and picture[0] in _FRONT_COVER_PICTURE_TYPES
    ]
    expected = (FRONT_COVER, artwork.mime_type, artwork.description, artwork.data)
    if fronts != [expected] or written[0] != expected:
        raise ID3WriteError("The staged WMA copy failed embedded-artwork verification.")


def replace_asf_artwork_in_staged_copy(staged: Path, artwork: EmbeddedArtwork) -> Path:
    """Make one front-cover WM/Picture the only cover of a staged WMA copy and verify it."""

    if not staged.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    portable_cover_required(artwork.mime_type, _LABEL)
    try:
        before = asf_audio_payload_digest(staged)
        preservation = tag_preservation.PreservationCheck.start(
            staged, ".wma", tag_preservation.cover_scope()
        )
        audio = _load(staged)
        apply_front_cover(audio, artwork)
        audio.save()
        if asf_audio_payload_digest(staged) != before:
            raise ID3WriteError("The staged WMA artwork copy changed the audio packets.")
        verify_front_cover(_load(staged), artwork)
        preservation.finish(staged, _LABEL)
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        raise ID3WriteError("The staged WMA artwork copy could not be verified safely.") from exc
    return staged


def require_asf_writable(path: Path) -> None:
    """The WMA writer's source preconditions, read-only and bounded (0.7.48).

    An ASF Header Object first (anything else is another codec), its bounded object walk, an
    audio stream (a file without one is no audio file) and the Data Object right after the header
    (the start of ``asf_audio_payload_digest``), and attributes Mutagen reads.
    """

    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            if stream.read(16) != HEADER_GUID:
                raise CodecMismatchError(
                    "The file is not an ASF (WMA) container; another codec stored under a .wma "
                    "filename cannot be modified safely."
                )
            layout = read_asf_layout(stream, size)
            if not any(kind == AUDIO_STREAM_GUID for kind in layout.stream_types()):
                raise CodecMismatchError("The ASF file has no audio stream.")
            stream.seek(layout.header_size)
            if stream.read(16) != DATA_GUID:
                raise AsfStructureError("The ASF Data Object does not follow the header.")
        _load(path)
    except ID3WriteError:
        raise
    except (OSError, AsfStructureError, MutagenError, ValueError, struct.error) as exc:
        raise ID3WriteError(f"The WMA (ASF) structure could not be verified: {exc}") from exc


@read_slot()
def asf_audio_payload_digest(path: Path) -> bytes:
    """SHA-256 of the stream properties, the file properties (but its file size) and every
    byte from the Data Object to the end of the file."""

    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            layout = read_asf_layout(stream, size)
            if not any(kind == AUDIO_STREAM_GUID for kind in layout.stream_types()):
                raise AsfStructureError("The ASF file has no audio stream.")
            stream.seek(layout.header_size)
            if stream.read(16) != DATA_GUID:
                raise AsfStructureError("The ASF Data Object does not follow the header.")
            digest = hashlib.sha256(b"mp3-cleaner-asf-audio-v1")
            properties = layout.file_properties
            digest.update(struct.pack(">I", len(properties)))
            digest.update(properties[:16] + properties[24:])
            for payload in layout.stream_properties:
                digest.update(struct.pack(">I", len(payload)))
                digest.update(payload)
            remaining = size - layout.header_size
            digest.update(struct.pack(">Q", remaining))
            stream.seek(layout.header_size)
            while remaining:
                chunk = stream.read(min(_CHUNK, remaining))
                if not chunk:
                    raise AsfStructureError("The ASF data ended unexpectedly.")
                digest.update(chunk)
                remaining -= len(chunk)
    except (OSError, AsfStructureError, struct.error) as exc:
        raise ID3WriteError("The WMA audio packets could not be verified.") from exc
    return digest.digest()


# ---------------------------------------------------------------------------------------------
# Structure


def _data_object_bitrate(path: Path, length: float) -> int | None:
    """Bits per second of the Data Object's packets (present bytes) over ``length`` (0.7.58)."""

    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            layout = read_asf_layout(stream, size)
            stream.seek(layout.header_size)
            head = stream.read(_DATA_OBJECT_HEADER)
    except (OSError, AsfStructureError, struct.error):
        return None
    if len(head) != _DATA_OBJECT_HEADER or head[:16] != DATA_GUID:
        return None
    declared = struct.unpack("<Q", head[16:24])[0]
    packets = min(declared, size - layout.header_size) - _DATA_OBJECT_HEADER
    return _positive_int(round(packets * 8 / length)) if packets > 0 else None


def read_asf_layout(stream: BinaryIO, file_size: int) -> AsfLayout:
    """Walk the Header Object's children (bounded) for the properties the audio depends on."""

    stream.seek(0)
    head = stream.read(30)
    if len(head) != 30 or head[:16] != HEADER_GUID:
        raise AsfStructureError("The file does not start with an ASF Header Object.")
    header_size, count = struct.unpack("<QI", head[16:28])
    if header_size < 30 or header_size > file_size or count > _MAX_HEADER_OBJECTS:
        raise AsfStructureError("The ASF Header Object size is invalid.")
    position = 30
    file_properties = b""
    stream_properties: list[bytes] = []
    encrypted = False
    marks = 0
    for _index in range(count):
        if position + 24 > header_size:
            raise AsfStructureError("An ASF header object runs past the header.")
        stream.seek(position)
        guid, size = struct.unpack("<16sQ", stream.read(24))
        if size < 24 or position + size > header_size:
            raise AsfStructureError("An ASF header object has an invalid size.")
        if guid in {FILE_PROPERTIES_GUID, STREAM_PROPERTIES_GUID}:
            payload = stream.read(size - 24)
            if guid == FILE_PROPERTIES_GUID:
                file_properties = payload
            else:
                stream_properties.append(payload)
        elif guid in _ENCRYPTION_GUIDS:
            encrypted = True
        elif guid == MARKER_GUID and size >= 44:
            marks += int.from_bytes(stream.read(20)[16:], "little")
        position += size
    if len(file_properties) < 80:
        raise AsfStructureError("The ASF File Properties Object is missing or truncated.")
    if not stream_properties:
        raise AsfStructureError("The ASF header has no stream properties.")
    return AsfLayout(
        header_size=header_size,
        file_properties=file_properties,
        stream_properties=tuple(stream_properties),
        encrypted=encrypted,
        marks=marks,
    )


def has_marks(path: Path) -> bool:
    """0.9.12: whether a WMA file has chapter marks. They are no tags, so Mutagen shows none."""

    try:
        with path.open("rb") as stream:
            return read_asf_layout(stream, path.stat().st_size).marks > 0
    except AsfStructureError:
        return False


def audit_asf_structure(handle: BinaryIO, file_size: int) -> StructureAudit:
    """Bounded ASF checks: the header objects, the audio stream and the Data Object's extent."""

    try:
        layout = read_asf_layout(handle, file_size)
    except (AsfStructureError, OSError, struct.error) as exc:
        return StructureAudit(findings=(_invalid(str(exc)),), bytes_read=min(file_size, 4_096))
    bytes_read = 30 + len(layout.file_properties) + sum(map(len, layout.stream_properties))
    findings: list[StructureFinding] = []
    kinds = layout.stream_types()
    if AUDIO_STREAM_GUID not in kinds:
        findings.append(_invalid("The ASF file has no audio stream."))
    if VIDEO_STREAM_GUID in kinds:
        findings.append(
            StructureFinding(
                "asf_contains_video",
                "attention",
                "Not an audio-only file: an ASF video stream was found.",
            )
        )
    if layout.encrypted:
        findings.append(
            StructureFinding(
                "asf_drm_protected",
                "attention",
                "The WMA is DRM-protected (Windows Media DRM); it may not play or fingerprint "
                "outside the original licence.",
            )
        )
    handle.seek(layout.header_size)
    data_head = handle.read(50)
    bytes_read += len(data_head)
    if len(data_head) < 50 or data_head[:16] != DATA_GUID:
        findings.append(
            _truncated("The ASF Data Object is missing after the header; the audio is absent.")
        )
        return StructureAudit(findings=tuple(findings), frames_confirmed=1, bytes_read=bytes_read)
    data_size = struct.unpack("<Q", data_head[16:24])[0]
    packets = struct.unpack("<Q", data_head[40:48])[0]
    present = file_size - layout.header_size
    packet_size = struct.unpack("<I", layout.file_properties[68:72])[0]
    if data_size > present:
        findings.append(
            _truncated(
                f"The ASF Data Object declares {data_size:,} bytes but only {present:,} are "
                f"present ({present / data_size:.0%}); the file is an incomplete copy or "
                "download."
            )
        )
    elif packets and packet_size and data_size and 50 + packets * packet_size > data_size:
        findings.append(
            _truncated(
                f"The ASF Data Object holds fewer than its {packets:,} declared packets; the "
                "file is an incomplete copy or download."
            )
        )
    return StructureAudit(findings=tuple(findings), frames_confirmed=2, bytes_read=bytes_read)


def _invalid(detail: str) -> StructureFinding:
    return StructureFinding("asf_structure_invalid", "fail", detail)


def _truncated(detail: str) -> StructureFinding:
    return StructureFinding("asf_truncated", "fail", detail)


# ---------------------------------------------------------------------------------------------
# WM/Picture


def build_picture(kind: int, mime_type: str, description: str, data: bytes) -> bytes:
    """The WM/Picture structure: type, data length, MIME and description (UTF-16LE), data."""

    return (
        struct.pack("<BI", kind, len(data))
        + mime_type.encode("utf-16-le")
        + b"\x00\x00"
        + description.encode("utf-16-le")
        + b"\x00\x00"
        + data
    )


def parse_picture(value: object) -> tuple[int, str, str, bytes] | None:
    """``(type, MIME type, description, data)`` of a WM/Picture value, or None if malformed."""

    if not isinstance(value, bytes | bytearray) or len(value) < 9:
        return None
    raw = bytes(value)
    kind, length = struct.unpack("<BI", raw[:5])
    position = 5
    texts: list[str] = []
    for _field in range(2):
        end = position
        while end + 1 < len(raw) and raw[end : end + 2] != b"\x00\x00":
            end += 2
        if end + 1 >= len(raw):
            return None
        texts.append(raw[position:end].decode("utf-16-le", errors="replace"))
        position = end + 2
    data = raw[position : position + length]
    if len(data) != length:
        return None
    return kind, texts[0], texts[1], data


# ---------------------------------------------------------------------------------------------
# Tags


def _keys(tags: Any, key: str) -> list[str]:
    """Every attribute name equal to ``key`` ignoring case, the exact spelling first.

    ASF names are case-sensitive, but ffmpeg (and so Plex's transcoder and other readers)
    writes a lower-case "title"/"artist" extended attribute next to the content description,
    and reads it first. A managed field treats every spelling as the same field.
    """

    if tags is None:
        return []
    folded = key.casefold()
    names = dict.fromkeys(str(name) for name, _value in tags if str(name).casefold() == folded)
    return sorted(names, key=lambda name: name != key)


def _values(tags: Any, key: str) -> list[Any]:
    return [value for name in _keys(tags, key) for value in tags[name]]


def _raw(value: Any) -> Any:
    return getattr(value, "value", value)


def _texts(tags: Any, key: str) -> tuple[str, ...]:
    return clean_texts(
        str(raw) for value in _values(tags, key) if not isinstance(raw := _raw(value), bytes)
    )


def metadata_from_asf_tags(tags: Any) -> ID3Metadata:
    """The metadata the reader reports for loaded tags."""

    return _metadata(tags)


def _metadata(tags: Any) -> ID3Metadata:
    track_number, track_total = position(
        first_text(_texts(tags, _TRACK)),
        next((text for key in _TRACK_TOTAL_KEYS if (text := first_text(_texts(tags, key)))), None),
    )
    disc_number, disc_total = position(
        first_text(_texts(tags, _DISC)), first_text(_texts(tags, _DISC_TOTAL))
    )
    date = first_text(_texts(tags, _YEAR))
    return ID3Metadata(
        title=first_text(_texts(tags, _TITLE)),
        artists=_texts(tags, _AUTHOR),
        album_artist=first_text(_texts(tags, _ALBUM_ARTIST)),
        album=first_text(_texts(tags, _ALBUM)),
        track_number=track_number,
        track_total=track_total,
        disc_number=disc_number,
        disc_total=disc_total,
        year=leading_year(date),
        date=date,
        genre=first_text(_texts(tags, _GENRE)),
        genres=split_genre_values(_texts(tags, _GENRE)),
        artwork_count=len(_values(tags, _PICTURE)),
        composer=first_text(_texts(tags, _COMPOSER)),
        producer=joined_text(_texts(tags, _PRODUCER)),
        publisher=first_text(_texts(tags, _PUBLISHER)),
    )


def _apply_managed_values(tags: Any, values: ManagedID3Values) -> None:
    if values.tag_patch is not None:
        from beatneat.audio.tag_editor import apply_asf_patch

        apply_asf_patch(tags, values.tag_patch)
        return
    current = _metadata(tags)
    _set(tags, _TITLE, values.title)
    _set(tags, _AUTHOR, values.artist)
    _set(tags, _ALBUM_ARTIST, values.album_artist)
    _set(tags, _ALBUM, values.album)
    numeric_track = any(isinstance(value, ASFDWordAttribute) for value in _values(tags, _TRACK))
    legacy_track = bool(_values(tags, _LEGACY_TRACK))
    _delete(tags, _TRACK)
    _delete(tags, _LEGACY_TRACK)
    if values.track_number is not None:
        tags[_TRACK] = [
            cast(Any, ASFDWordAttribute)(values.track_number)
            if numeric_track
            else str(values.track_number)
        ]
        if legacy_track:
            tags[_LEGACY_TRACK] = [cast(Any, ASFDWordAttribute)(values.track_number - 1)]
    present_totals = [key for key in _TRACK_TOTAL_KEYS[1:] if _values(tags, key)]
    for key in _TRACK_TOTAL_KEYS:
        _delete(tags, key)
    if values.track_total is not None:
        for key in (_TRACK_TOTAL_KEYS[0], *present_totals):
            tags[key] = [str(values.track_total)]
    had_disc_total = bool(_values(tags, _DISC_TOTAL))
    _set(tags, _DISC, format_position(values.disc_number, values.disc_total))
    _delete(tags, _DISC_TOTAL)
    if had_disc_total and values.disc_total is not None:
        tags[_DISC_TOTAL] = [str(values.disc_total)]
    _set(tags, _YEAR, values.date)
    if values.genres is not None:
        # 0.8.36 part LM: one WM/Genre joined with ";" by default (Plex splits it).
        form = value_form(values.genre_format, "asf")
        _set(tags, _GENRE, stored_genre_values(values.genres, form))
    elif values.genre is None or current.genre != values.genre:
        # An unchanged first genre keeps every WM/Genre attribute.
        _set(tags, _GENRE, values.genre)
    # 0.7.51: a credit set to what the file already reads keeps its attributes exactly (several
    # WM/Composer or WM/Producer values); a changed producer is one attribute value per person.
    exact = values.exact_credits
    if exact is not None and exact.composer is not None:
        # 0.7.54: a credits repair writes the exact values its evidence holds.
        _set(tags, _COMPOSER, exact.composer)
    elif values.composer is not None and not credit_unchanged(current.composer, values.composer):
        _set(tags, _COMPOSER, values.composer)
    if exact is not None and exact.producer is not None:
        _set(tags, _PRODUCER, exact.producer)
    elif values.producer is not None and not credit_unchanged(current.producer, values.producer):
        _set(tags, _PRODUCER, credit_entries(values.producer))
    if exact is not None and exact.publisher is not None:
        _set(tags, _PUBLISHER, exact.publisher)
    elif values.publisher is not None and not credit_unchanged(current.publisher, values.publisher):
        _set(tags, _PUBLISHER, values.publisher)
    if values.musicbrainz is not None:
        apply_asf_musicbrainz(tags, values.musicbrainz)
    if values.album_frames is not None:
        # 0.7.96 part B (ruling cl for WMA): the original-release year and time,
        # WM/IsCompilation and a Various Artists WM/AlbumArtistSortOrder, aligned with the album.
        from beatneat.audio.album_frames import apply_asf_album_frames

        apply_asf_album_frames(tags, values.album_frames)
    if values.user_frames is not None:
        # 0.7.98 part A: a removed duplicate's ratings and play counts.
        from beatneat.audio.user_frames import apply_asf_user_frames

        if values.user_frames.tag_system != "asf":
            raise ValueError("The planned rating frames are not ASF attributes.")
        apply_asf_user_frames(tags, values.user_frames)


def _set(tags: Any, key: str, value: str | tuple[str, ...] | None) -> None:
    _delete(tags, key)
    if value is not None:
        tags[key] = list(value) if isinstance(value, tuple) else [value]


def _delete(tags: Any, key: str) -> None:
    for name in _keys(tags, key):
        del tags[name]


# ---------------------------------------------------------------------------------------------


def _load(path: str | PathLike[str]) -> Any:
    audio = cast(Any, ASF)(path)
    if not getattr(audio.info, "sample_rate", 0):
        raise ValueError("The ASF file has no audio stream properties.")
    return audio


def _positive_int(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


def _positive_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


BACKEND = MediaBackend(
    inspect=inspect_asf,
    read_front_cover=read_asf_front_cover,
    read_compilation_flag=read_asf_compilation_flag,
    stage_metadata_copy=stage_asf_metadata_copy,
    replace_artwork_in_staged_copy=replace_asf_artwork_in_staged_copy,
    audio_payload_digest=asf_audio_payload_digest,
    audit_structure=audit_asf_structure,
    require_writable=require_asf_writable,
)
