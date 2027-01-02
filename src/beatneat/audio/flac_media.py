"""FLAC inspection, integrity structure and verified copy-on-stage tag/artwork writing (0.7.41).

A FLAC file is ``fLaC`` (optionally after an ID3v2 tag), a chain of metadata blocks (STREAMINFO
first, then Vorbis comments, pictures, padding, seek table ...) and the audio frames. Tags and
covers live only in metadata blocks, so a write never needs to touch an audio frame: the staged
copy is verified by comparing a digest of the STREAMINFO block and every byte from the first
audio frame to the end of the file before and after the write.

The integrity audit stays bounded (block headers, the first frame header and a tail window): the
first frame must carry a valid header CRC-8 and start at sample 0, and the final frame must end
the file with a matching CRC-16 and end at the total sample count STREAMINFO declares. A truncated
copy fails both. Decoding every sample to compare STREAMINFO's MD5 would read and decode the whole
file and is not part of the audit.
"""

from __future__ import annotations

import hashlib
import shutil
import struct
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO, cast

from mutagen import MutagenError
from mutagen.flac import FLAC

from beatneat.audio import classical_credits, conductor, disc_titles, song_artists, tag_preservation
from beatneat.audio import vorbis_comments as vc
from beatneat.audio.formats import MediaBackend, StructureAudit, StructureFinding
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    EMPTY_TECHNICAL_METADATA,
    EmbeddedArtworkPreview,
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
from beatneat.audio.tag_support import (
    is_zero_filled,
    portable_cover_required,
    require_managed_values,
    require_musicbrainz_values,
    require_staging_paths,
)
from beatneat.media_reads import read_slot

_LABEL = "FLAC"
_CHUNK = 1024 * 1024
_MAX_METADATA_BLOCKS = 1_024
_STREAMINFO_LENGTH = 34
_TAIL_WINDOW = 262_144
_MAX_FINAL_FRAME_CHECKS = 16
_BLOCK_STREAMINFO = 0
_BLOCK_PICTURE = 6


class FlacStructureError(ValueError):
    """The FLAC container structure is not what the specification requires."""


@dataclass(frozen=True, slots=True)
class FlacLayout:
    """Where the metadata and the audio frames of a FLAC file are."""

    marker_offset: int
    streaminfo: bytes
    audio_offset: int
    metadata_blocks: int

    @property
    def min_blocksize(self) -> int:
        return int.from_bytes(self.streaminfo[0:2], "big")

    @property
    def max_blocksize(self) -> int:
        return int.from_bytes(self.streaminfo[2:4], "big")

    @property
    def max_framesize(self) -> int:
        return int.from_bytes(self.streaminfo[7:10], "big")

    @property
    def sample_rate(self) -> int:
        return int.from_bytes(self.streaminfo[10:13], "big") >> 4

    @property
    def total_samples(self) -> int:
        return int.from_bytes(self.streaminfo[13:18], "big") & 0xFFFFFFFFF


@dataclass(frozen=True, slots=True)
class FlacFrameHeader:
    variable_blocksize: bool
    number: int
    blocksize: int
    length: int


# ---------------------------------------------------------------------------------------------
# Reading


def inspect_flac(path: str | PathLike[str]) -> InspectionResult:
    """Inspect a FLAC file without modifying it."""

    from beatneat.audio.tag_editor import read_native_custom_text

    try:
        audio = _load(path)
        tags = audio.tags
        metadata = vc.metadata_from_comments(tags, artwork_count=_artwork_count(audio))
        info = audio.info
        technical = TechnicalMetadata(
            duration_seconds=_positive_float(getattr(info, "length", None)),
            bitrate=_positive_int(getattr(info, "bitrate", None)),
            sample_rate=_positive_int(getattr(info, "sample_rate", None)),
            channels=_positive_int(getattr(info, "channels", None)),
        )
        return InspectionResult(
            status="ok" if tags else "no_tags",
            metadata=metadata,
            technical=technical,
            custom_tag_values=read_native_custom_text("vorbis", tags),
        )
    except (MutagenError, OSError, TypeError, ValueError, IndexError) as exc:
        message = (
            "The file is zero-filled and contains no recoverable FLAC audio data."
            if is_zero_filled(Path(path))
            else str(exc) or exc.__class__.__name__
        )
        return InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=EMPTY_TECHNICAL_METADATA,
            error_message=message,
        )


def read_flac_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """The front cover of the picture blocks (else a METADATA_BLOCK_PICTURE comment)."""

    audio = _load(path)
    pictures = list(audio.pictures) or vc.comment_pictures(audio.tags)
    return vc.front_cover_from_pictures(pictures, maximum_bytes=maximum_bytes)


def read_flac_compilation_flag(path: str | PathLike[str]) -> bool:
    return vc.compilation_flag(_load(path).tags)


# ---------------------------------------------------------------------------------------------
# Writing


def stage_flac_metadata_copy(source: Path, destination: Path, values: ManagedID3Values) -> Path:
    """Create a verified staged FLAC copy whose audio frames are byte-for-byte the source's."""

    require_staging_paths(source, destination)
    try:
        before = flac_audio_payload_digest(source)
        artist_check = song_artists.prepare_song_artists(source, values)
        conductor_check = conductor.prepare_planned_conductor(source, values.conductor)
        credit_checks = classical_credits.prepare_planned_credits(source, values)
        # 0.7.54: every block and comment this write does not manage must come back exactly.
        preservation = tag_preservation.PreservationCheck.start(
            source,
            ".flac",
            tag_preservation.metadata_scope(values, inspect_flac(source).metadata),
        )
        with read_slot():
            shutil.copy2(source, destination)
        audio = _load(destination)
        if audio.tags is None:
            audio.add_tags()
        disc_titles.add_planned_title(
            audio.tags, values.disc_title, preservation.before, kind="vorbis"
        )
        vc.apply_managed_values(audio.tags, values)
        song_artists.apply_song_artists(audio.tags, values, kind="vorbis")
        if values.tag_patch is None and values.conductor and values.conductor.value:
            conductor.apply_conductor(audio.tags, values.conductor.value, kind="vorbis")
        classical_credits.apply_planned_credits(audio.tags, values, kind="vorbis")
        audio.save(deleteid3=False)
        if flac_audio_payload_digest(destination) != before:
            raise ID3WriteError("The staged FLAC copy changed the audio frames.")
        inspected = inspect_flac(destination)
        if inspected.status == "error":
            raise ID3WriteError("The staged FLAC copy could not be parsed after writing.")
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(destination, values.tag_patch, suffix=".flac")
        elif values.lyrics is None:
            require_managed_values(inspected.metadata, values, _LABEL)
        saved_tags = _load(destination).tags
        song_artists.verify_song_artists(artist_check, destination, suffix=".flac")
        conductor.verify_conductor(conductor_check, destination, suffix=".flac")
        classical_credits.verify_credits(credit_checks, destination, suffix=".flac")
        require_musicbrainz_values(saved_tags, values, _LABEL)
        disc_titles.verify_planned_title(saved_tags, values.disc_title, kind="vorbis")
        if values.classical_tags is not None and not vc.classical_values_written(
            saved_tags, values.classical_tags
        ):
            raise ID3WriteError(f"The staged {_LABEL} copy failed classical tag verification.")
        if values.sort_names is not None and values.sort_names.changes():
            from beatneat.audio.sort_names import verify_planned_sorts

            verify_planned_sorts(saved_tags, values.sort_names, kind="vorbis")
        tag_preservation.require_exact_credits(
            destination, ".flac", values.exact_credits, label=_LABEL
        )
        preservation.finish(destination, _LABEL, lyrics=values.lyrics)
    except Exception as exc:
        discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := file_system_error(exc)) is not None:
            raise staging_os_error(os_error, _LABEL) from exc
        raise ID3WriteError(
            "The staged FLAC metadata copy could not be written and verified safely."
        ) from exc
    return destination


def apply_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    blocks = list(audio.metadata_blocks)
    first_picture = next(
        (index for index, block in enumerate(blocks) if int(block.code) == _BLOCK_PICTURE),
        None,
    )
    kept = [
        block
        for block in blocks
        if not (int(block.code) == _BLOCK_PICTURE and vc.is_front_cover_type(block))
    ]
    cover = vc.front_cover_picture(artwork)
    if first_picture is None:
        kept.append(cover)
    else:
        position = sum(
            1
            for block in blocks[:first_picture]
            if not (int(block.code) == _BLOCK_PICTURE and vc.is_front_cover_type(block))
        )
        kept.insert(position, cover)
    audio.metadata_blocks[:] = kept
    if audio.tags is not None:
        vc.remove_front_cover_comments(audio.tags)


def verify_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    pictures = list(audio.pictures)
    fronts = [picture for picture in pictures if vc.is_front_cover_type(picture)]
    if (
        len(fronts) != 1
        or pictures[0] is not fronts[0]
        or not vc.is_exact_front_cover(pictures[0], artwork)
        or vc.comment_front_cover_count(audio.tags)
    ):
        raise ID3WriteError("The staged FLAC copy failed embedded-artwork verification.")


def replace_flac_artwork_in_staged_copy(staged: Path, artwork: EmbeddedArtwork) -> Path:
    """Make one front-cover picture block the only front cover of a staged FLAC copy.

    Since 0.7.54 only front-cover pictures (type 3 and the "other" type 0) are replaced; every
    other picture block (back cover, leaflet, artist ...) is kept, after the new front cover.
    """

    if not staged.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    portable_cover_required(artwork.mime_type, _LABEL)
    try:
        before = flac_audio_payload_digest(staged)
        preservation = tag_preservation.PreservationCheck.start(
            staged, ".flac", tag_preservation.cover_scope()
        )
        audio = _load(staged)
        apply_front_cover(audio, artwork)
        audio.save(deleteid3=False)
        if flac_audio_payload_digest(staged) != before:
            raise ID3WriteError("The staged FLAC artwork copy changed the audio frames.")
        verify_front_cover(_load(staged), artwork)
        preservation.finish(staged, _LABEL)
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        raise ID3WriteError("The staged FLAC artwork copy could not be verified safely.") from exc
    return staged


def require_flac_writable(path: Path) -> None:
    """The FLAC writer's source preconditions, read-only and bounded (0.7.48).

    ``fLaC`` (after an optional ID3v2 tag), the metadata block chain with STREAMINFO first, a
    valid first audio frame header (the start of ``flac_audio_payload_digest``) and stream
    information Mutagen reads. Raises ``CodecMismatchError`` when the bytes are not FLAC and
    ``ID3WriteError`` for a damaged structure.
    """

    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            head = stream.read(10)
            marker = 0
            if head.startswith(b"ID3") and len(head) == 10:
                if any(value & 0x80 for value in head[6:10]):
                    raise FlacStructureError(
                        "The ID3v2 tag in front of the FLAC stream is malformed."
                    )
                tag_size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
                marker = 10 + tag_size + (10 if head[5] & 0x10 else 0)
            stream.seek(marker)
            if stream.read(4) != b"fLaC":
                raise CodecMismatchError(
                    "The file is not a FLAC stream (no fLaC marker); another codec stored under "
                    "a .flac filename cannot be modified safely."
                )
            layout = read_flac_layout(stream, size)
            stream.seek(layout.audio_offset)
            if parse_frame_header(stream.read(16), 0) is None:
                raise FlacStructureError("The first FLAC audio frame header is invalid.")
        _load(path)
    except ID3WriteError:
        raise
    except (OSError, FlacStructureError, MutagenError, ValueError) as exc:
        raise ID3WriteError(f"The FLAC structure could not be verified: {exc}") from exc


@read_slot()
def flac_audio_payload_digest(path: Path) -> bytes:
    """SHA-256 of STREAMINFO and every byte from the first audio frame to the end of the file."""

    try:
        with path.open("rb") as stream:
            size = path.stat().st_size
            layout = read_flac_layout(stream, size)
            stream.seek(layout.audio_offset)
            first = stream.read(16)
            if parse_frame_header(first, 0) is None:
                raise FlacStructureError("The first FLAC audio frame header is invalid.")
            digest = hashlib.sha256(b"mp3-cleaner-flac-audio-v1")
            digest.update(layout.streaminfo)
            remaining = size - layout.audio_offset
            digest.update(struct.pack(">Q", remaining))
            stream.seek(layout.audio_offset)
            while remaining:
                chunk = stream.read(min(_CHUNK, remaining))
                if not chunk:
                    raise FlacStructureError("The FLAC audio ended unexpectedly.")
                digest.update(chunk)
                remaining -= len(chunk)
    except (OSError, FlacStructureError) as exc:
        raise ID3WriteError("The FLAC audio frames could not be verified.") from exc
    return digest.digest()


# ---------------------------------------------------------------------------------------------
# Structure


def read_flac_layout(stream: BinaryIO, file_size: int) -> FlacLayout:
    """Walk the metadata block headers (bounded) to the first audio frame."""

    stream.seek(0)
    head = stream.read(10)
    marker = 0
    if head.startswith(b"ID3") and len(head) == 10:
        if any(value & 0x80 for value in head[6:10]):
            raise FlacStructureError("The ID3v2 tag in front of the FLAC stream is malformed.")
        tag_size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
        marker = 10 + tag_size + (10 if head[5] & 0x10 else 0)
    stream.seek(marker)
    if stream.read(4) != b"fLaC":
        raise FlacStructureError("The file does not start with the FLAC stream marker.")
    position = marker + 4
    streaminfo = b""
    blocks = 0
    while True:
        if blocks >= _MAX_METADATA_BLOCKS:
            raise FlacStructureError("The FLAC metadata block chain does not end.")
        header = stream.read(4)
        if len(header) != 4:
            raise FlacStructureError("A FLAC metadata block header is truncated.")
        last = bool(header[0] & 0x80)
        block_type = header[0] & 0x7F
        length = int.from_bytes(header[1:4], "big")
        start = position + 4
        if block_type == 127 or start + length > file_size:
            raise FlacStructureError("A FLAC metadata block is invalid or runs past the file.")
        if blocks == 0:
            if block_type != _BLOCK_STREAMINFO or length != _STREAMINFO_LENGTH:
                raise FlacStructureError("The first FLAC metadata block is not STREAMINFO.")
            streaminfo = stream.read(_STREAMINFO_LENGTH)
            if len(streaminfo) != _STREAMINFO_LENGTH:
                raise FlacStructureError("The FLAC STREAMINFO block is truncated.")
        elif block_type == _BLOCK_STREAMINFO:
            raise FlacStructureError("The FLAC stream has a second STREAMINFO block.")
        blocks += 1
        position = start + length
        stream.seek(position)
        if last:
            break
    if position >= file_size:
        raise FlacStructureError("The FLAC file has no audio frames.")
    return FlacLayout(
        marker_offset=marker,
        streaminfo=streaminfo,
        audio_offset=position,
        metadata_blocks=blocks,
    )


def audit_flac_structure(handle: BinaryIO, file_size: int) -> StructureAudit:
    """Bounded FLAC checks: metadata chain, STREAMINFO, first and final audio frames."""

    bytes_read = 0
    try:
        layout = read_flac_layout(handle, file_size)
    except (FlacStructureError, OSError) as exc:
        return StructureAudit(
            findings=(_structure_invalid(str(exc)),),
            bytes_read=min(file_size, 4_096),
        )
    bytes_read += 4 * layout.metadata_blocks + _STREAMINFO_LENGTH + 4
    sample_rate = layout.sample_rate
    if sample_rate == 0 or layout.min_blocksize < 16 or layout.max_blocksize < layout.min_blocksize:
        return StructureAudit(
            findings=(_structure_invalid("The FLAC STREAMINFO block is invalid."),),
            bytes_read=bytes_read,
        )
    handle.seek(layout.audio_offset)
    first_bytes = handle.read(16)
    bytes_read += len(first_bytes)
    first = parse_frame_header(first_bytes, 0)
    if first is None or first.number != 0:
        return StructureAudit(
            findings=(
                _structure_invalid(
                    "The first FLAC audio frame header is missing or fails its CRC-8 check."
                ),
            ),
            bytes_read=bytes_read,
        )
    window = max(_TAIL_WINDOW, 2 * layout.max_framesize + 64)
    tail_start = max(layout.audio_offset, file_size - window)
    handle.seek(tail_start)
    tail = handle.read(file_size - tail_start)
    bytes_read += len(tail)
    end = len(tail)
    if end >= 128 and tail[-128:-125] == b"TAG":
        end -= 128
    final = _final_frame(tail, end)
    if final is None:
        return StructureAudit(
            findings=(
                StructureFinding(
                    "flac_truncated",
                    "fail",
                    "The last FLAC frame is incomplete or damaged (no frame header ends the "
                    "file with a matching CRC-16); the file is an incomplete copy or download.",
                ),
            ),
            frames_confirmed=1,
            bytes_read=bytes_read,
        )
    end_sample = (
        final.number + final.blocksize
        if final.variable_blocksize
        else final.number * layout.max_blocksize + final.blocksize
    )
    total = layout.total_samples
    if total and end_sample < total:
        missing = (total - end_sample) / sample_rate
        return StructureAudit(
            findings=(
                StructureFinding(
                    "flac_truncated",
                    "fail",
                    f"The FLAC audio ends at {end_sample / sample_rate:.1f} s of the "
                    f"{total / sample_rate:.1f} s STREAMINFO declares ({missing:.1f} s missing); "
                    "the file is an incomplete copy or download.",
                ),
            ),
            frames_confirmed=2,
            bytes_read=bytes_read,
        )
    if total and end_sample > total:
        return StructureAudit(
            findings=(
                _structure_invalid(
                    "The FLAC frames run past the total sample count STREAMINFO declares."
                ),
            ),
            frames_confirmed=2,
            bytes_read=bytes_read,
        )
    return StructureAudit(frames_confirmed=2, bytes_read=bytes_read)


def parse_frame_header(data: bytes, offset: int) -> FlacFrameHeader | None:
    """Parse one FLAC frame header at ``offset`` and check its CRC-8, else None."""

    if offset + 6 > len(data) or data[offset] != 0xFF or data[offset + 1] & 0xFE != 0xF8:
        return None
    variable = bool(data[offset + 1] & 0x01)
    blocksize_code = data[offset + 2] >> 4
    rate_code = data[offset + 2] & 0x0F
    channel_code = data[offset + 3] >> 4
    size_code = (data[offset + 3] >> 1) & 0x07
    if (
        blocksize_code == 0
        or rate_code == 15
        or channel_code > 10
        or size_code == 3
        or data[offset + 3] & 0x01
    ):
        return None
    position = offset + 4
    coded = _utf8_number(data, position, maximum_bytes=7 if variable else 6)
    if coded is None:
        return None
    number, position = coded
    if blocksize_code == 1:
        blocksize = 192
    elif 2 <= blocksize_code <= 5:
        blocksize = 576 << (blocksize_code - 2)
    elif blocksize_code == 6:
        if position + 1 > len(data):
            return None
        blocksize = data[position] + 1
        position += 1
    elif blocksize_code == 7:
        if position + 2 > len(data):
            return None
        blocksize = int.from_bytes(data[position : position + 2], "big") + 1
        position += 2
    else:
        blocksize = 256 << (blocksize_code - 8)
    position += {12: 1, 13: 2, 14: 2}.get(rate_code, 0)
    if position + 1 > len(data) or _crc8(data[offset:position]) != data[position]:
        return None
    return FlacFrameHeader(
        variable_blocksize=variable,
        number=number,
        blocksize=blocksize,
        length=position + 1 - offset,
    )


def _final_frame(tail: bytes, end: int) -> FlacFrameHeader | None:
    """The frame header nearest the end whose CRC-16 covers exactly the rest of the audio."""

    if end < 8:
        return None
    expected_crc = int.from_bytes(tail[end - 2 : end], "big")
    checks = 0
    position = tail.rfind(b"\xff", 0, end - 8)
    while position >= 0 and checks < _MAX_FINAL_FRAME_CHECKS:
        header = parse_frame_header(tail, position)
        if header is not None:
            checks += 1
            if _crc16(tail[position : end - 2]) == expected_crc:
                return header
        position = tail.rfind(b"\xff", 0, position)
    return None


def _utf8_number(data: bytes, position: int, *, maximum_bytes: int) -> tuple[int, int] | None:
    if position >= len(data):
        return None
    first = data[position]
    if first < 0x80:
        return first, position + 1
    # The number of continuation bytes is the count of leading one bits after the first.
    count = next(
        (
            continuation
            for continuation in range(1, 7)
            if first & ((0xFF << (6 - continuation)) & 0xFF) == (0xFF << (7 - continuation)) & 0xFF
        ),
        None,
    )
    if count is None or count + 1 > maximum_bytes or position + count + 1 > len(data):
        return None
    value = first & (0xFF >> (count + 2))
    for index in range(1, count + 1):
        byte = data[position + index]
        if byte & 0xC0 != 0x80:
            return None
        value = (value << 6) | (byte & 0x3F)
    return value, position + count + 1


def _crc8_table() -> tuple[int, ...]:
    table = []
    for value in range(256):
        crc = value
        for _bit in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
        table.append(crc)
    return tuple(table)


def _crc16_table() -> tuple[int, ...]:
    table = []
    for value in range(256):
        crc = value << 8
        for _bit in range(8):
            crc = ((crc << 1) ^ 0x8005) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        table.append(crc)
    return tuple(table)


_CRC8 = _crc8_table()
_CRC16 = _crc16_table()


def _crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc = _CRC8[crc ^ byte]
    return crc


def _crc16(data: bytes) -> int:
    crc = 0
    table = _CRC16
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ table[(crc >> 8) ^ byte]
    return crc


def _structure_invalid(detail: str) -> StructureFinding:
    return StructureFinding("flac_structure_invalid", "fail", detail)


# ---------------------------------------------------------------------------------------------


def _load(path: str | PathLike[str]) -> Any:
    audio = cast(Any, FLAC)(path)
    if not getattr(audio.info, "sample_rate", 0):
        raise ValueError("The FLAC stream information is invalid.")
    return audio


def _artwork_count(audio: Any) -> int:
    return len(audio.pictures) + vc.comment_artwork_count(audio.tags)


def _positive_int(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


def _positive_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


BACKEND = MediaBackend(
    inspect=inspect_flac,
    read_front_cover=read_flac_front_cover,
    read_compilation_flag=read_flac_compilation_flag,
    stage_metadata_copy=stage_flac_metadata_copy,
    replace_artwork_in_staged_copy=replace_flac_artwork_in_staged_copy,
    audio_payload_digest=flac_audio_payload_digest,
    audit_structure=audit_flac_structure,
    require_writable=require_flac_writable,
)
