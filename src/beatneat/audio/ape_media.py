"""Monkey's Audio (APE) inspection, integrity structure and verified tag/artwork writing (0.7.41).

A Monkey's Audio file is the ``MAC `` descriptor and header, a seek table, the compressed frames,
and an APEv2 tag at the end (sometimes followed by an ID3v1 trailer). Tags and covers live only in
the APEv2 tag, so a write rewrites the end of the file and never an audio byte: the staged copy is
verified by comparing a digest of every byte from the descriptor to the start of the tag, and any
ID3v1 trailer is kept exactly where it was.

APEv2 item names are case-insensitive. The managed fields are Title, Artist, Album Artist, Album,
Track ("n/N"), Disc ("n/N"), Year, Genre, Composer, Producer and Label; a write keeps the aliases a
file already carries (AlbumArtist, Publisher) in step and touches no other item. The front cover
is the binary ``Cover Art (Front)`` item (a file name, a zero byte, then the image).

The bounded integrity check reads the descriptor, header and seek table: the frames the header
declares must fit in the bytes before the tag (a truncated copy fails).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
from dataclasses import dataclass
from itertools import pairwise
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO, cast

from mutagen import MutagenError
from mutagen.apev2 import BINARY, APEValue
from mutagen.monkeysaudio import MonkeysAudio

from beatneat.audio import disc_titles, tag_preservation
from beatneat.audio.classical_tags import comment_values as classical_comment_values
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
from beatneat.audio.release_identity import apply_ape_musicbrainz
from beatneat.audio.tag_support import (
    clean_texts,
    first_text,
    format_position,
    is_zero_filled,
    joined_text,
    leading_year,
    parse_position,
    portable_cover_required,
    require_managed_values,
    require_musicbrainz_values,
    require_staging_paths,
    validate_preview_limit,
    verified_image_type,
)
from beatneat.domain.genre_values import split_genre_values, stored_genre_values, value_form
from beatneat.domain.metadata import normalize_position
from beatneat.media_reads import read_slot

_LABEL = "APE"
_CHUNK = 1024 * 1024
_TITLE = "Title"
_ARTIST = "Artist"
_ALBUM = "Album"
_TRACK = "Track"
_DISC = "Disc"
_YEAR = "Year"
_GENRE = "Genre"
_COMPOSER = "Composer"
_PRODUCER = "Producer"
_COMPILATION = "Compilation"
_ALBUM_ARTIST_KEYS = ("Album Artist", "AlbumArtist", "Album_Artist")
_PUBLISHER_KEYS = ("Label", "Publisher")
_COVER_PREFIX = "cover art ("
_FRONT_COVER = "Cover Art (Front)"
_MAX_SEEK_TABLE_BYTES = 4 * 1024 * 1024
_HAS_HEADER = 1 << 31


class ApeStructureError(ValueError):
    """The Monkey's Audio container structure is not what the format requires."""


@dataclass(frozen=True, slots=True)
class ApeLayout:
    """Where the audio and the tags of a Monkey's Audio file are."""

    audio_start: int
    audio_end: int
    id3v1: bytes


# ---------------------------------------------------------------------------------------------
# Reading


def inspect_ape(path: str | PathLike[str]) -> InspectionResult:
    """Inspect a Monkey's Audio file without modifying it."""

    from beatneat.audio.tag_editor import read_native_custom_text

    try:
        audio = _load(path)
        tags = audio.tags
        info = audio.info
        length = _positive_float(getattr(info, "length", None))
        bitrate = _positive_int(int(Path(path).stat().st_size * 8 / length)) if length else None
        technical = TechnicalMetadata(
            duration_seconds=length,
            bitrate=bitrate,
            sample_rate=_positive_int(getattr(info, "sample_rate", None)),
            channels=_positive_int(getattr(info, "channels", None)),
        )
        return InspectionResult(
            status="ok" if tags else "no_tags",
            metadata=_metadata(tags),
            technical=technical,
            custom_tag_values=read_native_custom_text("apev2", tags),
        )
    except (MutagenError, OSError, TypeError, ValueError, IndexError, struct.error) as exc:
        message = (
            "The file is zero-filled and contains no recoverable Monkey's Audio data."
            if is_zero_filled(Path(path))
            else str(exc) or exc.__class__.__name__
        )
        return InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=EMPTY_TECHNICAL_METADATA,
            error_message=message,
        )


def read_ape_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """The ``Cover Art (Front)`` item (else the first cover item), verified and bounded."""

    validate_preview_limit(maximum_bytes)
    tags = _load(path).tags
    covers = _cover_items(tags)
    if not covers:
        return None
    value = next(
        (item for key, item in covers if key.casefold() == _FRONT_COVER.casefold()),
        covers[0][1],
    )
    description, data = _split_cover(value)
    mime_type = verified_image_type(data, None, maximum_bytes=maximum_bytes)
    label = description.rsplit(".", 1)[0].strip() if description else ""
    return EmbeddedArtworkPreview(
        data=data, mime_type=mime_type, description=label or "Embedded cover"
    )


def read_ape_compilation_flag(path: str | PathLike[str]) -> bool:
    tags = _load(path).tags
    return any(value.casefold() in {"1", "true", "yes"} for value in _texts(tags, _COMPILATION))


# ---------------------------------------------------------------------------------------------
# Writing


def stage_ape_metadata_copy(source: Path, destination: Path, values: ManagedID3Values) -> Path:
    """Create a verified staged APE copy whose audio bytes are the source's."""

    if values.planned_sorts is not None:
        raise ID3WriteError("Sort names are not supported for APE.")
    require_staging_paths(source, destination)
    try:
        before = ape_audio_payload_digest(source)
        source_layout = _layout_of(source)
        # 0.7.54: every item this write does not manage must come back exactly.
        preservation = tag_preservation.PreservationCheck.start(
            source,
            ".ape",
            tag_preservation.metadata_scope(values, inspect_ape(source).metadata),
        )
        with read_slot():
            shutil.copy2(source, destination)
        audio = _load(destination)
        if audio.tags is None:
            audio.add_tags()
        disc_titles.add_planned_title(
            audio.tags, values.disc_title, preservation.before, kind="apev2"
        )
        _apply_managed_values(audio.tags, values)
        classical = values.classical_tags
        if classical is not None:
            for key, value in classical_comment_values(classical).items():
                _replace(audio.tags, (key,), value)
        _save_keeping_id3v1(audio, destination)
        _verify_audio(destination, before, source_layout.id3v1)
        inspected = inspect_ape(destination)
        if inspected.status == "error":
            raise ID3WriteError("The staged APE copy could not be parsed after writing.")
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(destination, values.tag_patch, suffix=".ape")
        else:
            require_managed_values(inspected.metadata, values, _LABEL)
        saved_tags = _load(destination).tags
        require_musicbrainz_values(saved_tags, values, _LABEL)
        disc_titles.verify_planned_title(saved_tags, values.disc_title, kind="apev2")
        if classical is not None and any(
            _texts(saved_tags, key) != (value,)
            for key, value in classical_comment_values(classical).items()
        ):
            raise ID3WriteError("The staged APE copy failed classical tag verification.")
        tag_preservation.require_exact_credits(
            destination, ".ape", values.exact_credits, label=_LABEL
        )
        preservation.finish(destination, _LABEL)
    except Exception as exc:
        discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := file_system_error(exc)) is not None:
            raise staging_os_error(os_error, _LABEL) from exc
        raise ID3WriteError(
            "The staged APE metadata copy could not be written and verified safely."
        ) from exc
    return destination


def apply_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    # 0.7.54: only the front cover items ("Cover Art (Front)" and "Cover Art (Other)") are
    # replaced; "Cover Art (Back)" and the other pictures are kept.
    for key, _value in _front_cover_items(audio.tags):
        del audio.tags[key]
    extension = "png" if artwork.mime_type == "image/png" else "jpg"
    payload = f"{artwork.description}.{extension}".encode() + b"\x00" + artwork.data
    audio.tags[_FRONT_COVER] = cast(Any, APEValue)(payload, BINARY)


def verify_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    covers = _front_cover_items(audio.tags)
    if (
        len(covers) != 1
        or covers[0][0].casefold() != _FRONT_COVER.casefold()
        or _split_cover(covers[0][1])[1] != artwork.data
    ):
        raise ID3WriteError("The staged APE copy failed embedded-artwork verification.")


def replace_ape_artwork_in_staged_copy(staged: Path, artwork: EmbeddedArtwork) -> Path:
    """Make one ``Cover Art (Front)`` item the only cover of a staged APE copy and verify it."""

    if not staged.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    portable_cover_required(artwork.mime_type, _LABEL)
    try:
        before = ape_audio_payload_digest(staged)
        id3v1 = _layout_of(staged).id3v1
        preservation = tag_preservation.PreservationCheck.start(
            staged, ".ape", tag_preservation.cover_scope()
        )
        audio = _load(staged)
        if audio.tags is None:
            audio.add_tags()
        apply_front_cover(audio, artwork)
        _save_keeping_id3v1(audio, staged)
        _verify_audio(staged, before, id3v1)
        verify_front_cover(_load(staged), artwork)
        preservation.finish(staged, _LABEL)
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        raise ID3WriteError("The staged APE artwork copy could not be verified safely.") from exc
    return staged


def require_ape_writable(path: Path) -> None:
    """The APE writer's source preconditions, read-only and bounded (0.7.48).

    The audio span between an optional ID3v2 prefix and the APEv2 tag / ID3v1 trailer, a
    ``MAC `` descriptor at its start (anything else is another codec) and a header Mutagen reads.
    """

    try:
        layout = _layout_of(path)
        with path.open("rb") as stream:
            stream.seek(layout.audio_start)
            if stream.read(4) != b"MAC ":
                raise CodecMismatchError(
                    "The file is not Monkey's Audio (no MAC descriptor); another codec stored "
                    "under an .ape filename cannot be modified safely."
                )
        _load(path)
    except ID3WriteError:
        raise
    except (OSError, ApeStructureError, MutagenError, ValueError, struct.error) as exc:
        raise ID3WriteError(f"The Monkey's Audio structure could not be verified: {exc}") from exc


@read_slot()
def ape_audio_payload_digest(path: Path) -> bytes:
    """SHA-256 of every byte from the ``MAC `` descriptor to the APEv2 tag (or ID3v1 trailer)."""

    try:
        layout = _layout_of(path)
        digest = hashlib.sha256(b"mp3-cleaner-ape-audio-v1")
        remaining = layout.audio_end - layout.audio_start
        digest.update(struct.pack(">Q", remaining))
        with path.open("rb") as stream:
            stream.seek(layout.audio_start)
            if stream.read(4) != b"MAC ":
                raise ApeStructureError("The file does not start with a Monkey's Audio header.")
            stream.seek(layout.audio_start)
            while remaining:
                chunk = stream.read(min(_CHUNK, remaining))
                if not chunk:
                    raise ApeStructureError("The Monkey's Audio data ended unexpectedly.")
                digest.update(chunk)
                remaining -= len(chunk)
    except (OSError, ApeStructureError, struct.error) as exc:
        raise ID3WriteError("The Monkey's Audio data could not be verified.") from exc
    return digest.digest()


def _verify_audio(path: Path, expected_digest: bytes, expected_id3v1: bytes) -> None:
    if ape_audio_payload_digest(path) != expected_digest:
        raise ID3WriteError("The staged APE copy changed the audio data.")
    if _layout_of(path).id3v1 != expected_id3v1:
        raise ID3WriteError("The staged APE copy did not keep its ID3v1 trailer.")


def _save_keeping_id3v1(audio: Any, path: Path) -> None:
    """Save the APEv2 tag at the end of the file, before an existing ID3v1 trailer.

    Mutagen removes an ID3v1 trailer when it rewrites an APEv2 tag (and appends after it when the
    file has no APEv2 tag yet), so the trailer is set aside first and restored afterwards.
    """

    id3v1 = _layout_of(path).id3v1
    if id3v1:
        with path.open("r+b") as stream:
            stream.truncate(path.stat().st_size - len(id3v1))
    audio.save(path)
    if id3v1:
        with path.open("ab") as stream:
            stream.write(id3v1)
            stream.flush()
            os.fsync(stream.fileno())


# ---------------------------------------------------------------------------------------------
# Structure


def _layout_of(path: Path) -> ApeLayout:
    with path.open("rb") as stream:
        return read_ape_layout(stream, path.stat().st_size)


def _inside_ape_header(stream: BinaryIO, end: int) -> bool:
    """0.9.9: whether the "TAG" 128 bytes before ``end`` is the one in "APETAGEX": an APEv2 tag of
    exactly 131 bytes puts it where an ID3v1 trailer has its own."""

    stream.seek(max(0, end - 131))
    return stream.read(8) == b"APETAGEX"


def read_ape_layout(stream: BinaryIO, file_size: int) -> ApeLayout:
    """Locate the audio between an optional ID3v2 prefix and the APEv2 tag / ID3v1 trailer."""

    stream.seek(0)
    head = stream.read(10)
    start = 0
    if head.startswith(b"ID3") and len(head) == 10:
        if any(value & 0x80 for value in head[6:10]):
            raise ApeStructureError("The ID3v2 tag in front of the APE data is malformed.")
        start = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9])
        start += 10 if head[5] & 0x10 else 0
    end = file_size
    id3v1 = b""
    if end - start >= 128:
        stream.seek(end - 128)
        trailer = stream.read(128)
        if trailer.startswith(b"TAG") and not _inside_ape_header(stream, end):
            id3v1 = trailer
            end -= 128
    if end - start >= 32:
        stream.seek(end - 32)
        footer = stream.read(32)
        if footer.startswith(b"APETAGEX"):
            size, _items, flags = struct.unpack("<III", footer[12:24])
            tag_start = end - size - (32 if flags & _HAS_HEADER else 0)
            if size < 32 or tag_start < start:
                raise ApeStructureError("The APEv2 tag size is invalid.")
            end = tag_start
    if end <= start:
        raise ApeStructureError("The file has no Monkey's Audio data.")
    return ApeLayout(audio_start=start, audio_end=end, id3v1=id3v1)


def audit_ape_structure(handle: BinaryIO, file_size: int) -> StructureAudit:
    """Bounded APE checks: descriptor, header, seek table and the declared data length."""

    try:
        layout = read_ape_layout(handle, file_size)
        handle.seek(layout.audio_start)
        header = handle.read(76)
    except (ApeStructureError, OSError) as exc:
        return StructureAudit(findings=(_invalid(str(exc)),), bytes_read=min(file_size, 4_096))
    bytes_read = 128 + 32 + len(header)
    if len(header) < 32 or not header.startswith(b"MAC "):
        return StructureAudit(
            findings=(_invalid("The file does not start with a Monkey's Audio header."),),
            bytes_read=bytes_read,
        )
    version = struct.unpack("<H", header[4:6])[0]
    available = layout.audio_end - layout.audio_start
    if version < 3980:
        channels, sample_rate = struct.unpack("<HI", header[10:16])
        total_frames = struct.unpack("<I", header[24:28])[0]
        if not 1 <= channels <= 32 or sample_rate == 0 or total_frames == 0:
            return StructureAudit(
                findings=(_invalid("The Monkey's Audio header is invalid."),),
                bytes_read=bytes_read,
            )
        # The pre-3.98 format does not declare its data length; the parser and duration checks
        # judge the rest.
        return StructureAudit(frames_confirmed=1, bytes_read=bytes_read)
    if len(header) < 76:
        return StructureAudit(
            findings=(_truncated("The Monkey's Audio header is cut short."),),
            bytes_read=bytes_read,
        )
    (
        descriptor_bytes,
        header_bytes,
        seek_table_bytes,
        wav_header_bytes,
        frame_data_low,
        frame_data_high,
        terminating_bytes,
    ) = struct.unpack("<7I", header[8:36])
    blocks_per_frame, _final_blocks, total_frames, _bits, channels, sample_rate = struct.unpack(
        "<IIIHHI", header[56:76]
    )
    if (
        descriptor_bytes < 52
        or header_bytes < 24
        or not 1 <= channels <= 32
        or sample_rate == 0
        or total_frames == 0
        or blocks_per_frame == 0
    ):
        return StructureAudit(
            findings=(_invalid("The Monkey's Audio descriptor or header is invalid."),),
            bytes_read=bytes_read,
        )
    declared = (
        descriptor_bytes
        + header_bytes
        + seek_table_bytes
        + wav_header_bytes
        + (frame_data_high << 32 | frame_data_low)
        + terminating_bytes
    )
    findings: list[StructureFinding] = []
    if declared > available:
        missing = declared - available
        findings.append(
            _truncated(
                f"The Monkey's Audio data is {missing:,} bytes shorter than its header declares "
                f"({available / declared:.0%} present); the file is an incomplete copy or "
                "download."
            )
        )
    elif seek_table_bytes and seek_table_bytes <= _MAX_SEEK_TABLE_BYTES:
        handle.seek(layout.audio_start + descriptor_bytes + header_bytes)
        table = handle.read(min(seek_table_bytes, total_frames * 4))
        bytes_read += len(table)
        offsets = struct.unpack(f"<{len(table) // 4}I", table[: len(table) // 4 * 4])
        if any(later < earlier for earlier, later in pairwise(offsets)) or (
            offsets and offsets[-1] >= available
        ):
            findings.append(
                _invalid("The Monkey's Audio seek table points outside the audio data.")
            )
    return StructureAudit(findings=tuple(findings), frames_confirmed=1, bytes_read=bytes_read)


def _invalid(detail: str) -> StructureFinding:
    return StructureFinding("ape_structure_invalid", "fail", detail)


def _truncated(detail: str) -> StructureFinding:
    return StructureFinding("ape_truncated", "fail", detail)


# ---------------------------------------------------------------------------------------------
# Tags


def _texts(tags: Any, key: str) -> tuple[str, ...]:
    if tags is None:
        return ()
    value = tags.get(key)
    if value is None or getattr(value, "kind", None) == BINARY:
        return ()
    return clean_texts(list(value))


def _first_of(tags: Any, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        text = first_text(_texts(tags, key))
        if text is not None:
            return text
    return None


def metadata_from_ape_tags(tags: Any) -> ID3Metadata:
    """The metadata the reader reports for loaded tags."""

    return _metadata(tags)


def _metadata(tags: Any) -> ID3Metadata:
    track_number, track_total = normalize_position(
        *parse_position(first_text(_texts(tags, _TRACK)))
    )
    disc_number, disc_total = normalize_position(*parse_position(first_text(_texts(tags, _DISC))))
    date = first_text(_texts(tags, _YEAR))
    return ID3Metadata(
        title=first_text(_texts(tags, _TITLE)),
        artists=_texts(tags, _ARTIST),
        album_artist=_first_of(tags, _ALBUM_ARTIST_KEYS),
        album=first_text(_texts(tags, _ALBUM)),
        track_number=track_number,
        track_total=track_total,
        disc_number=disc_number,
        disc_total=disc_total,
        year=leading_year(date),
        date=date,
        genre=first_text(_texts(tags, _GENRE)),
        genres=split_genre_values(_texts(tags, _GENRE)),
        artwork_count=len(_cover_items(tags)),
        composer=first_text(_texts(tags, _COMPOSER)),
        producer=joined_text(_texts(tags, _PRODUCER)),
        publisher=_first_of(tags, _PUBLISHER_KEYS),
        work=first_text(_texts(tags, "WORK")),
        movement_name=first_text(_texts(tags, "MOVEMENTNAME")),
        movement_number=first_text(_texts(tags, "MOVEMENT")),
    )


def _apply_managed_values(tags: Any, values: ManagedID3Values) -> None:
    if values.tag_patch is not None:
        from beatneat.audio.tag_editor import apply_ape_patch

        apply_ape_patch(tags, values.tag_patch)
        return
    if values.user_frames is not None:
        # 0.7.98 part A: no rating-frame plan is made for APEv2 (fail closed).
        raise ID3WriteError("The APEv2 writer does not manage rating frames.")
    current = _metadata(tags)
    _replace(tags, (_TITLE,), values.title)
    _replace(tags, (_ARTIST,), values.artist)
    _replace(tags, _ALBUM_ARTIST_KEYS, values.album_artist)
    _replace(tags, (_ALBUM,), values.album)
    _replace(tags, (_TRACK,), format_position(values.track_number, values.track_total))
    _replace(tags, (_DISC,), format_position(values.disc_number, values.disc_total))
    _replace(tags, (_YEAR,), values.date)
    if values.genres is not None:
        # 0.8.36 part LM: one Genre item holding several values by default.
        form = value_form(values.genre_format, "ape")
        _replace(tags, (_GENRE,), stored_genre_values(values.genres, form))
    elif values.genre is None or current.genre != values.genre:
        # An unchanged first genre keeps every value of the Genre item.
        _replace(tags, (_GENRE,), values.genre)
    # 0.7.51: a credit set to what the file already reads keeps its item exactly (several values
    # in one item, the label aliases); a changed producer is one value per person.
    exact = values.exact_credits
    if exact is not None and exact.composer is not None:
        # 0.7.54: a credits repair writes the exact values its evidence holds.
        _replace(tags, (_COMPOSER,), exact.composer)
    elif values.composer is not None and not credit_unchanged(current.composer, values.composer):
        _replace(tags, (_COMPOSER,), values.composer)
    if exact is not None and exact.producer is not None:
        _replace(tags, (_PRODUCER,), exact.producer)
    elif values.producer is not None and not credit_unchanged(current.producer, values.producer):
        _replace(tags, (_PRODUCER,), credit_entries(values.producer))
    if exact is not None and exact.publisher is not None:
        _replace(tags, _PUBLISHER_KEYS, exact.publisher)
    elif values.publisher is not None and not credit_unchanged(current.publisher, values.publisher):
        _replace(tags, _PUBLISHER_KEYS, values.publisher)
    if values.musicbrainz is not None:
        apply_ape_musicbrainz(tags, values.musicbrainz)


def _replace(tags: Any, keys: tuple[str, ...], value: str | tuple[str, ...] | None) -> None:
    """Set the canonical item (``keys[0]``) and every alias present, or delete them all.

    A tuple value (0.7.51, a changed producer) is one item holding several values.
    """

    canonical, *aliases = keys
    present_aliases = [key for key in aliases if key in tags]
    for key in (canonical, *aliases):
        if key in tags:
            del tags[key]
    if value is None:
        return
    item: str | list[str] = (
        (value[0] if len(value) == 1 else list(value)) if isinstance(value, tuple) else value
    )
    tags[canonical] = item
    for key in present_aliases:
        tags[key] = item


def _cover_items(tags: Any) -> list[tuple[str, Any]]:
    if tags is None:
        return []
    return [
        (str(key), tags[key])
        for key in tags.keys()  # noqa: SIM118 - APEv2 is a case-insensitive mapping
        if str(key).casefold().startswith(_COVER_PREFIX)
        and getattr(tags[key], "kind", None) == BINARY
    ]


_FRONT_COVER_KEYS = frozenset({_FRONT_COVER.casefold(), "cover art (other)"})


def _front_cover_items(tags: Any) -> list[tuple[str, Any]]:
    """The binary cover items a cover write replaces (0.7.54: front and "other" only)."""

    return [item for item in _cover_items(tags) if item[0].casefold() in _FRONT_COVER_KEYS]


def _split_cover(value: Any) -> tuple[str, bytes]:
    data = bytes(value.value)
    name, separator, image = data.partition(b"\x00")
    if not separator:
        return "", data
    return name.decode("utf-8", errors="replace"), image


# ---------------------------------------------------------------------------------------------


def _load(path: str | PathLike[str]) -> Any:
    audio = cast(Any, MonkeysAudio)(path)
    if not getattr(audio.info, "sample_rate", 0):
        raise ValueError("The Monkey's Audio header has no sample rate.")
    return audio


def _positive_int(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


def _positive_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


BACKEND = MediaBackend(
    inspect=inspect_ape,
    read_front_cover=read_ape_front_cover,
    read_compilation_flag=read_ape_compilation_flag,
    stage_metadata_copy=stage_ape_metadata_copy,
    replace_artwork_in_staged_copy=replace_ape_artwork_in_staged_copy,
    audio_payload_digest=ape_audio_payload_digest,
    audit_structure=audit_ape_structure,
    require_writable=require_ape_writable,
)
