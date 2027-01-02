"""Ogg Vorbis inspection, integrity structure and verified copy-on-stage writing (0.7.41).

An Ogg Vorbis stream is a sequence of CRC-protected pages carrying three header packets
(identification, comment, setup) and then the audio packets. Tags and covers live only in the
comment packet. Rewriting it can move the following pages and renumber their sequence numbers
(and so their CRCs), so a staged write is verified on the packets instead of raw bytes: every
packet except the comment packet, with the granule position of each audio packet's page, must be
byte-for-byte unchanged, and every page of the staged copy must pass its CRC check.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import partial
from os import PathLike
from pathlib import Path
from typing import Any, BinaryIO, cast

from mutagen import MutagenError
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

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

_PAGE_HEADER = struct.Struct("<4sBBqIIIB")
_MAX_HEADER_PAGES = 512
_MAX_PACKET_BYTES = 64 * 1024 * 1024
_TAIL_WINDOW = 131_072
_RESYNC_WINDOW = 65_536
# First-packet signatures of other Ogg codecs, named in the audit instead of "damaged structure".
_OTHER_OGG_CODECS = (
    (b"OpusHead", "Opus"),
    (b"\x7fFLAC", "FLAC"),
    (b"Speex   ", "Speex"),
    (b"\x80theora", "Theora video"),
)
_BITSWAP = bytes(sum(((value >> bit) & 1) << (7 - bit) for bit in range(8)) for value in range(256))
_FLAG_CONTINUED = 0x01
_FLAG_FIRST = 0x02
_FLAG_LAST = 0x04


# The first streams of a file that are looked at for its audio codec (a picture track can be ahead).
_FIRST_PAGES = 8


@dataclass(frozen=True, slots=True)
class _OggCodec:
    label: str
    suffix: str
    headers: tuple[bytes, ...]


_VORBIS = _OggCodec("Ogg Vorbis", ".ogg", (b"\x01vorbis", b"\x03vorbis", b"\x05vorbis"))
_OPUS = _OggCodec("Ogg Opus", ".opus", (b"OpusHead", b"OpusTags"))


class OggStructureError(ValueError):
    """The Ogg container structure is not what the specification requires."""


@dataclass(frozen=True, slots=True)
class OggPage:
    offset: int
    flags: int
    granule: int
    serial: int
    sequence: int
    lacing: bytes
    body: bytes
    crc_valid: bool
    # Bytes between the previous page and this one that are not an Ogg page (0.7.41: three
    # library files carry 762 zero bytes after their comment pages; decoders skip them).
    gap: int = 0

    @property
    def size(self) -> int:
        return 27 + len(self.lacing) + len(self.body)


# ---------------------------------------------------------------------------------------------
# Reading


def inspect_ogg(path: str | PathLike[str], *, codec: _OggCodec = _VORBIS) -> InspectionResult:
    """Inspect one Ogg audio stream without modifying it."""

    from beatneat.audio.tag_editor import read_native_custom_text

    try:
        audio = _load(path, codec)
        tags = audio.tags
        metadata = vc.metadata_from_comments(tags, artwork_count=vc.comment_artwork_count(tags))
        info = audio.info
        length = _positive_float(getattr(info, "length", None))
        bitrate = _positive_int(getattr(info, "bitrate", None))
        if bitrate is None and length:
            bitrate = _positive_int(int(Path(path).stat().st_size * 8 / length))
        technical = TechnicalMetadata(
            duration_seconds=length,
            bitrate=bitrate,
            sample_rate=48_000 if codec is _OPUS else _positive_int(info.sample_rate),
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
            f"The file is zero-filled and contains no recoverable {codec.label} audio data."
            if is_zero_filled(Path(path))
            else str(exc) or exc.__class__.__name__
        )
        return InspectionResult(
            status="error",
            metadata=EMPTY_ID3_METADATA,
            technical=EMPTY_TECHNICAL_METADATA,
            error_message=message,
        )


def read_ogg_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000, codec: _OggCodec = _VORBIS
) -> EmbeddedArtworkPreview | None:
    """The front cover of the METADATA_BLOCK_PICTURE comments (legacy COVERART otherwise)."""

    tags = _load(path, codec).tags
    pictures = vc.comment_pictures(tags)
    if pictures:
        return vc.front_cover_from_pictures(pictures, maximum_bytes=maximum_bytes)
    legacy = vc.values(tags, vc.LEGACY_COVER)
    if not legacy:
        return None
    mime_values = vc.values(tags, vc.LEGACY_COVER_MIME)
    picture = vc.Picture()
    picture.type = 3
    picture.mime = str(mime_values[0]) if mime_values else ""
    picture.desc = ""
    picture.data = base64.b64decode(str(legacy[0]))
    return vc.front_cover_from_pictures([picture], maximum_bytes=maximum_bytes)


def read_ogg_compilation_flag(path: str | PathLike[str], *, codec: _OggCodec = _VORBIS) -> bool:
    return vc.compilation_flag(_load(path, codec).tags)


# ---------------------------------------------------------------------------------------------
# Writing


def stage_ogg_metadata_copy(
    source: Path, destination: Path, values: ManagedID3Values, *, codec: _OggCodec = _VORBIS
) -> Path:
    """Create a verified staged copy whose audio packets are the source's."""

    require_staging_paths(source, destination)
    try:
        before = ogg_audio_payload_digest(source, codec=codec)
        artist_check = song_artists.prepare_song_artists(source, values)
        conductor_check = conductor.prepare_planned_conductor(source, values.conductor)
        credit_checks = classical_credits.prepare_planned_credits(source, values)
        # 0.7.54: every comment this write does not manage must come back exactly.
        preservation = tag_preservation.PreservationCheck.start(
            source,
            codec.suffix,
            tag_preservation.metadata_scope(values, inspect_ogg(source, codec=codec).metadata),
        )
        with read_slot():
            shutil.copy2(source, destination)
        audio = _load(destination, codec)
        disc_titles.add_planned_title(
            audio.tags, values.disc_title, preservation.before, kind="vorbis"
        )
        vc.apply_managed_values(audio.tags, values)
        song_artists.apply_song_artists(audio.tags, values, kind="vorbis")
        if values.tag_patch is None and values.conductor and values.conductor.value:
            conductor.apply_conductor(audio.tags, values.conductor.value, kind="vorbis")
        classical_credits.apply_planned_credits(audio.tags, values, kind="vorbis")
        audio.save()
        if ogg_audio_payload_digest(destination, codec=codec) != before:
            raise ID3WriteError(f"The staged {codec.label} copy changed the audio packets.")
        inspected = inspect_ogg(destination, codec=codec)
        if inspected.status == "error":
            raise ID3WriteError(f"The staged {codec.label} copy could not be parsed after writing.")
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(destination, values.tag_patch, suffix=codec.suffix)
        elif values.lyrics is None:
            require_managed_values(inspected.metadata, values, codec.label)
        saved_tags = _load(destination, codec).tags
        song_artists.verify_song_artists(artist_check, destination, suffix=codec.suffix)
        conductor.verify_conductor(conductor_check, destination, suffix=codec.suffix)
        classical_credits.verify_credits(credit_checks, destination, suffix=codec.suffix)
        require_musicbrainz_values(saved_tags, values, codec.label)
        disc_titles.verify_planned_title(saved_tags, values.disc_title, kind="vorbis")
        if values.classical_tags is not None and not vc.classical_values_written(
            saved_tags, values.classical_tags
        ):
            raise ID3WriteError(f"The staged {codec.label} copy failed classical tag verification.")
        if values.sort_names is not None and values.sort_names.changes():
            from beatneat.audio.sort_names import verify_planned_sorts

            verify_planned_sorts(saved_tags, values.sort_names, kind="vorbis")
        tag_preservation.require_exact_credits(
            destination, codec.suffix, values.exact_credits, label=codec.label
        )
        preservation.finish(destination, codec.label, lyrics=values.lyrics)
    except Exception as exc:
        discard_partial_copy(destination)
        if isinstance(exc, ID3WriteError):
            raise
        if (os_error := file_system_error(exc)) is not None:
            raise staging_os_error(os_error, codec.label) from exc
        raise ID3WriteError(
            f"The staged {codec.label} metadata copy could not be written and verified safely."
        ) from exc
    return destination


def apply_front_cover(audio: Any, artwork: EmbeddedArtwork) -> None:
    tags = audio.tags
    # 0.7.54: only front-cover pictures are replaced; the new cover goes before the kept
    # pictures (or at the end of the comments when none is left).
    vc.remove_front_cover_comments(tags)
    encoded = base64.b64encode(vc.front_cover_picture(artwork).write()).decode("ascii")
    entries = list(tags)
    insert_at = next(
        (index for index, (key, _value) in enumerate(entries) if str(key).upper() == vc.PICTURE),
        len(entries),
    )
    tags.insert(insert_at, (vc.PICTURE, encoded))


def verify_front_cover(audio: Any, artwork: EmbeddedArtwork, label: str = "Ogg") -> None:
    written = audio.tags
    pictures = vc.comment_pictures(written)
    fronts = [picture for picture in pictures if vc.is_front_cover_type(picture)]
    if (
        len(fronts) != 1
        or vc.comment_front_cover_count(written) != 1
        or not pictures
        or not vc.is_front_cover_type(pictures[0])
        or not vc.is_exact_front_cover(pictures[0], artwork)
    ):
        raise ID3WriteError(f"The staged {label} cover failed verification.")


def replace_ogg_artwork_in_staged_copy(
    staged: Path, artwork: EmbeddedArtwork, *, codec: _OggCodec = _VORBIS
) -> Path:
    """Make one METADATA_BLOCK_PICTURE front cover the only cover of a staged copy."""

    if not staged.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    portable_cover_required(artwork.mime_type, codec.label)
    try:
        before = ogg_audio_payload_digest(staged, codec=codec)
        preservation = tag_preservation.PreservationCheck.start(
            staged, codec.suffix, tag_preservation.cover_scope()
        )
        audio = _load(staged, codec)
        apply_front_cover(audio, artwork)
        audio.save()
        if ogg_audio_payload_digest(staged, codec=codec) != before:
            raise ID3WriteError(f"The staged {codec.label} artwork copy changed the audio packets.")
        verify_front_cover(_load(staged, codec), artwork, codec.label)
        preservation.finish(staged, codec.label)
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        raise ID3WriteError(
            f"The staged {codec.label} artwork copy could not be verified safely."
        ) from exc
    return staged


def ogg_codec_is_lossless(path: str | PathLike[str]) -> bool | None:
    """Whether an Ogg file holds FLAC, by the first packet of its audio stream. None: it names no
    codec that is known here."""

    with Path(path).open("rb") as stream:
        size, position = os.fstat(stream.fileno()).st_size, 0
        for _number in range(_FIRST_PAGES):
            page = read_page(stream, position, size)
            if page is None or not page.flags & _FLAG_FIRST:
                break
            if page.body.startswith(b"\x7fFLAC"):
                return True
            if page.body.startswith((b"\x01vorbis", b"OpusHead", b"Speex   ")):
                return False
            position += page.size
    return None


def require_ogg_writable(path: Path, *, codec: _OggCodec = _VORBIS) -> None:
    """Check the named codec and its comment header before staging starts."""
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            page = read_page(stream, 0, size)
            if page is None:
                raise CodecMismatchError(
                    "The file is not an Ogg stream (no OggS page first); another codec stored "
                    f"under a {codec.suffix} filename cannot be modified safely."
                )
        other = next(
            (name for signature, name in _OTHER_OGG_CODECS if page.body.startswith(signature)),
            None,
        )
        if not page.body.startswith(codec.headers[0]):
            if other is not None:
                raise CodecMismatchError(f"The Ogg stream is {other}; expected {codec.label}.")
            raise OggStructureError(f"The first Ogg packet does not identify {codec.label}.")
        _load(path, codec)
    except ID3WriteError:
        raise
    except (OSError, OggStructureError, MutagenError, ValueError, struct.error) as exc:
        raise ID3WriteError(f"The {codec.label} structure could not be verified: {exc}") from exc


@read_slot()
def ogg_audio_payload_digest(path: Path, *, codec: _OggCodec = _VORBIS) -> bytes:
    """SHA-256 of the codec header and audio packets, with their granule positions.

    Every page must pass its CRC check and the pages must cover the file (bytes after the last
    page, such as an appended tag, are hashed as they are).
    """

    digest = hashlib.sha256(b"mp3-cleaner-ogg-audio-v1")
    pending: dict[int, bytearray] = {}
    indexes: dict[int, int] = {}
    stream_serial: int | None = None
    last: OggPage | None = None
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            position = 0
            for page in iter_pages(stream, size):
                if not page.crc_valid:
                    raise OggStructureError("An Ogg page fails its CRC check.")
                if stream_serial is None:
                    if not page.flags & _FLAG_FIRST or not page.body.startswith(codec.headers[0]):
                        raise OggStructureError(f"The Ogg file does not start {codec.label}.")
                    stream_serial = page.serial
                if codec is _OPUS and (
                    page.serial != stream_serial or page.gap or (last and last.flags & _FLAG_LAST)
                ):
                    raise OggStructureError("Opus writes require one contiguous logical stream.")
                packet = pending.setdefault(page.serial, bytearray())
                if codec is _OPUS:
                    if last is None and (
                        not page.lacing
                        or page.lacing[-1] == 255
                        or any(size < 255 for size in page.lacing[:-1])
                        or page.granule != 0
                        or not _valid_identification(page.body, codec)
                    ):
                        raise OggStructureError("The Opus identification page is invalid.")
                    if bool(page.flags & _FLAG_CONTINUED) != bool(packet) or (
                        last is not None and page.sequence != (last.sequence + 1) & 0xFFFFFFFF
                    ):
                        raise OggStructureError("Opus pages are missing or out of order.")
                last = page
                offset = 0
                for lace in page.lacing:
                    packet += page.body[offset : offset + lace]
                    offset += lace
                    if len(packet) > _MAX_PACKET_BYTES:
                        raise OggStructureError("An Ogg packet exceeds the verification limit.")
                    if lace == 255:
                        continue
                    index = indexes.get(page.serial, 0)
                    indexes[page.serial] = index + 1
                    header_packet = page.serial == stream_serial and index < len(codec.headers)
                    if page.serial == stream_serial and index == 1:
                        if not packet.startswith(codec.headers[1]):
                            raise OggStructureError("The second Ogg packet is not a comment.")
                        if codec is _OPUS:
                            digest.update(_opus_comment_extra(packet))
                    else:
                        digest.update(
                            struct.pack(
                                ">IQQq",
                                page.serial,
                                index,
                                len(packet),
                                0 if header_packet else page.granule,
                            )
                        )
                        digest.update(packet)
                    packet.clear()
                position = page.offset + page.size
            if stream_serial is None or last is None:
                raise OggStructureError("The Ogg file has no pages.")
            if indexes.get(stream_serial, 0) < len(codec.headers):
                raise OggStructureError(f"The {codec.label} packets are incomplete.")
            if codec is _OPUS and (
                position != size
                or not last.flags & _FLAG_LAST
                or last.granule <= 0
                or pending[stream_serial]
                or indexes[stream_serial] <= len(codec.headers)
            ):
                raise OggStructureError("The Ogg Opus stream has an incomplete end.")
            stream.seek(position)
            trailer = stream.read(size - position)
            digest.update(struct.pack(">Q", len(trailer)))
            digest.update(trailer)
            for serial, leftover in sorted(pending.items()):
                digest.update(struct.pack(">IQ", serial, len(leftover)))
                digest.update(leftover)
    except (OSError, OggStructureError, UnicodeDecodeError, struct.error) as exc:
        raise ID3WriteError(f"The {codec.label} audio packets could not be verified.") from exc
    return digest.digest()


# ---------------------------------------------------------------------------------------------
# Structure


def iter_pages(stream: BinaryIO, file_size: int, *, start: int = 0) -> Iterator[OggPage]:
    """Yield the pages from ``start``, skipping stray bytes between pages as decoders do.

    Bytes that are not a page are skipped to the next CRC-valid page (recorded as its ``gap``);
    iteration stops when no further page follows (trailing bytes). A page whose header or body
    runs past the end of the file raises ``OggStructureError``.
    """

    position = start
    gap = 0
    while position + 27 <= file_size:
        page = read_page(stream, position, file_size)
        if page is None:
            resumed = _next_page_offset(stream, position + 1, file_size)
            if resumed is None:
                return
            gap += resumed - position
            position = resumed
            continue
        if gap:
            page = replace(page, gap=gap)
            gap = 0
        yield page
        position += page.size


def _next_page_offset(stream: BinaryIO, position: int, file_size: int) -> int | None:
    """The offset of the next CRC-valid page at or after ``position``, else None."""

    while position + 27 <= file_size:
        stream.seek(position)
        window = stream.read(min(_RESYNC_WINDOW, file_size - position))
        index = window.find(b"OggS")
        while index >= 0:
            candidate = position + index
            try:
                page = read_page(stream, candidate, file_size)
            except OggStructureError:
                page = None
            if page is not None and page.crc_valid:
                return candidate
            index = window.find(b"OggS", index + 1)
        if len(window) < 4:
            return None
        position += len(window) - 3
    return None


def read_page(stream: BinaryIO, position: int, file_size: int) -> OggPage | None:
    """The page at ``position``; None when the bytes there are not an Ogg page header."""

    stream.seek(position)
    header = stream.read(27)
    if len(header) != 27 or header[:4] != b"OggS":
        return None
    capture, version, flags, granule, serial, sequence, _crc, segments = _PAGE_HEADER.unpack(header)
    if capture != b"OggS" or version != 0:
        return None
    lacing = stream.read(segments)
    body_size = sum(lacing)
    if len(lacing) != segments or position + 27 + segments + body_size > file_size:
        raise OggStructureError("An Ogg page runs past the end of the file.")
    body = stream.read(body_size)
    if len(body) != body_size:
        raise OggStructureError("An Ogg page body is truncated.")
    return OggPage(
        offset=position,
        flags=flags,
        granule=granule,
        serial=serial,
        sequence=sequence,
        lacing=lacing,
        body=body,
        crc_valid=_page_crc_valid(header, lacing, body),
    )


def audit_ogg_structure(
    handle: BinaryIO, file_size: int, *, codec: _OggCodec = _VORBIS
) -> StructureAudit:
    """Inspect bounded header pages and packets plus the final page."""

    bytes_read = 0
    pages = 0
    stray = 0
    try:
        packets: list[bytes] = []
        current = bytearray()
        serial: int | None = None
        for page in iter_pages(handle, file_size):
            pages += 1
            bytes_read += page.size + page.gap
            stray += page.gap
            if not page.crc_valid:
                return _audit(
                    _invalid("An Ogg header page fails its CRC check."), pages, bytes_read
                )
            if serial is None:
                if not page.flags & _FLAG_FIRST:
                    return _audit(
                        _invalid("The first Ogg page does not begin a stream."), pages, bytes_read
                    )
                serial = page.serial
            if page.serial != serial:
                continue
            offset = 0
            for lace in page.lacing:
                current += page.body[offset : offset + lace]
                offset += lace
                if lace < 255:
                    packets.append(bytes(current[:300]))
                    current.clear()
            if len(packets) >= len(codec.headers) or pages >= _MAX_HEADER_PAGES:
                break
    except (OggStructureError, OSError) as exc:
        return _audit(_truncated(str(exc)), pages, bytes_read)
    wrong_codec = next(
        (
            name
            for prefix, name in _OTHER_OGG_CODECS
            if packets and prefix != codec.headers[0] and packets[0].startswith(prefix)
        ),
        None,
    )
    if wrong_codec is not None:
        return _audit(
            StructureFinding(
                "ogg_unsupported_codec",
                "fail",
                f"The Ogg stream carries {wrong_codec}; expected {codec.label}.",
            ),
            pages,
            bytes_read,
        )
    if len(packets) < len(codec.headers) or any(
        not packet.startswith(prefix)
        for packet, prefix in zip(packets, codec.headers, strict=False)
    ):
        return _audit(
            _invalid(f"The Ogg file does not carry the required {codec.label} headers."),
            pages,
            bytes_read,
        )
    if not _valid_identification(packets[0], codec):
        return _audit(
            _invalid(f"The {codec.label} identification header is invalid."), pages, bytes_read
        )
    tail_start = max(0, file_size - _TAIL_WINDOW)
    handle.seek(tail_start)
    tail = handle.read(file_size - tail_start)
    bytes_read += len(tail)
    last = _last_page(handle, tail, tail_start, file_size)
    if isinstance(last, StructureFinding):
        return _audit(last, pages, bytes_read)
    pages += 1
    if codec is _OPUS and last.serial != serial:
        return _audit(_invalid("Opus writes require one logical stream."), pages, bytes_read)
    findings: list[StructureFinding] = []
    if stray:
        findings.append(
            StructureFinding(
                "ogg_stray_bytes",
                "attention",
                f"{stray:,} bytes that are not Ogg pages lie between the header pages; players "
                "skip them, but a tag rewrite that changes the number of header pages is refused.",
            )
        )
    if not last.crc_valid:
        findings.append(
            StructureFinding(
                "ogg_structure_invalid", "fail", "The last Ogg page fails its CRC check."
            )
        )
    elif last.granule <= 0:
        findings.append(
            StructureFinding(
                "ogg_structure_invalid",
                "fail",
                "The last Ogg page carries no audio position.",
            )
        )
    elif last.offset + last.size < file_size:
        findings.append(
            StructureFinding(
                "ogg_trailing_bytes",
                "attention",
                "Bytes that are not an Ogg page follow the last audio page.",
            )
        )
    elif not last.flags & _FLAG_LAST:
        findings.append(
            StructureFinding(
                "ogg_end_of_stream_missing",
                "attention",
                "The last Ogg page is not marked as the end of the stream; the file may be an "
                "incomplete copy.",
            )
        )
    return StructureAudit(findings=tuple(findings), frames_confirmed=pages, bytes_read=bytes_read)


def _valid_identification(packet: bytes, codec: _OggCodec) -> bool:
    if codec is _VORBIS:
        return len(packet) >= 30 and packet[11] > 0 and any(packet[12:16])
    if len(packet) < 19 or packet[8] >= 16 or not packet[9]:
        return False
    channels, mapping = packet[9], packet[18]
    if mapping == 0:
        return channels in {1, 2}
    return len(packet) >= 21 + channels and 0 < packet[19] + packet[20] <= channels


def _opus_comment_extra(packet: bytearray) -> bytes:
    """Validate the text encoding and retain any binary data after the comments."""
    vendor_size = struct.unpack_from("<I", packet, 8)[0]
    offset = 12 + vendor_size
    packet[12:offset].decode("utf-8")
    count = struct.unpack_from("<I", packet, offset)[0]
    offset += 4
    if count > (len(packet) - offset) // 4:
        raise OggStructureError("OpusTags has an invalid comment count.")
    for _ in range(count):
        size = struct.unpack_from("<I", packet, offset)[0]
        offset += 4
        end = offset + size
        if end > len(packet):
            raise OggStructureError("An Opus comment crosses the end of OpusTags.")
        packet[offset:end].decode("utf-8")
        offset = end
    extra = packet[offset:]
    kept = extra if extra and extra[0] & 1 else b""
    return struct.pack(">Q", len(kept)) + kept


def _last_page(
    handle: BinaryIO, tail: bytes, tail_start: int, file_size: int
) -> OggPage | StructureFinding:
    """The last complete page in the tail window, or the finding that there is none."""

    marker = tail.rfind(b"OggS")
    while marker >= 0:
        try:
            page = read_page(handle, tail_start + marker, file_size)
        except OggStructureError:
            return _truncated(
                "The last Ogg page is cut short: its declared size runs past the end of the "
                "file; the file is an incomplete copy or download."
            )
        if page is not None:
            return page
        marker = tail.rfind(b"OggS", 0, marker)
    return _truncated("No complete Ogg page ends the file.")


def _page_crc_valid(header: bytes, lacing: bytes, body: bytes) -> bool:
    data = header[:22] + b"\x00\x00\x00\x00" + header[26:] + lacing + body
    crc = (~zlib.crc32(data.translate(_BITSWAP), -1)) & 0xFFFFFFFF
    return struct.pack(">I", crc).translate(_BITSWAP) == header[22:26]


def _audit(finding: StructureFinding, pages: int, bytes_read: int) -> StructureAudit:
    return StructureAudit(findings=(finding,), frames_confirmed=pages, bytes_read=bytes_read)


def _invalid(detail: str) -> StructureFinding:
    return StructureFinding("ogg_structure_invalid", "fail", detail)


def _truncated(detail: str) -> StructureFinding:
    return StructureFinding("ogg_truncated", "fail", detail)


# ---------------------------------------------------------------------------------------------


def _load(path: str | PathLike[str], codec: _OggCodec) -> Any:
    audio = cast(Any, OggOpus if codec is _OPUS else OggVorbis)(path)
    if audio.tags is None:
        raise ValueError(f"The {codec.label} comment header is missing.")
    return audio


def _positive_int(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None


def _positive_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


BACKEND = MediaBackend(
    inspect=inspect_ogg,
    read_front_cover=read_ogg_front_cover,
    read_compilation_flag=read_ogg_compilation_flag,
    stage_metadata_copy=stage_ogg_metadata_copy,
    replace_artwork_in_staged_copy=replace_ogg_artwork_in_staged_copy,
    audio_payload_digest=ogg_audio_payload_digest,
    audit_structure=audit_ogg_structure,
    require_writable=require_ogg_writable,
)

OPUS_BACKEND = MediaBackend(
    inspect=partial(inspect_ogg, codec=_OPUS),
    read_front_cover=partial(read_ogg_front_cover, codec=_OPUS),
    read_compilation_flag=partial(read_ogg_compilation_flag, codec=_OPUS),
    stage_metadata_copy=partial(stage_ogg_metadata_copy, codec=_OPUS),
    replace_artwork_in_staged_copy=partial(replace_ogg_artwork_in_staged_copy, codec=_OPUS),
    audio_payload_digest=partial(ogg_audio_payload_digest, codec=_OPUS),
    audit_structure=partial(audit_ogg_structure, codec=_OPUS),
    require_writable=partial(require_ogg_writable, codec=_OPUS),
)
