"""PCM RIFF/WAVE layout validation and verified tag writes: an ID3 chunk and the RIFF INFO list.

A WAV file keeps its tags in two places. The ``id3 `` chunk holds every field, the cover and the
identifiers. The ``LIST``/``INFO`` chunk holds plain texts only; BeatNeat reads and writes
six of them (title ``INAM``, artist ``IART``, album ``IPRD``, date ``ICRD``, genre ``IGNR`` and
track ``ITRK`` or ``IPRT``), which Windows and many players read instead of ID3.

Reading takes the ID3 chunk's value and, for a field it lacks, the INFO list's. A write sets the
ID3 chunk and gives the INFO list the same values for the fields it writes (an INFO entry it
clears is removed, a new one is added at the end of the list, and a list is added at the end of
the file when there is none), so every player reads the same tags. Every other INFO text
(software, comment, copyright, engineer ...) and every other chunk is kept. The staged digest
covers every byte outside the ID3 chunk, the INFO list and the RIFF size.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Final, cast

from mutagen._util import resize_bytes
from mutagen.wave import WAVE

from beatneat.audio.embedded_id3_media import EmbeddedID3Backend, EmbeddedID3Region
from beatneat.audio.id3_reader import (
    EMPTY_ID3_METADATA,
    ID3Metadata,
    InspectionResult,
    _metadata_from_tags,
)
from beatneat.audio.id3_writer import CodecMismatchError, ID3WriteError, ManagedID3Values
from beatneat.audio.tag_support import format_position, leading_year, position
from beatneat.domain.genre_values import split_genre_values
from beatneat.media_reads import read_slot

if TYPE_CHECKING:
    from beatneat.audio.tag_preservation import TagItem, WriteScope
    from beatneat.domain.tag_editor import TagValue

_MAX_CHUNKS = 16_384
_PCM_SUBTYPE = b"\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
# The INFO list is read whole; a larger one is not read and refuses writes.
MAX_INFO_BYTES: Final = 256 * 1024
# The INFO entries BeatNeat reads and writes, and the field each one holds.
INFO_FIELDS: Final[Mapping[bytes, str]] = {
    b"INAM": "title",
    b"IART": "artist",
    b"IPRD": "album",
    b"ICRD": "date",
    b"IGNR": "genre",
    b"ITRK": "track",
    b"IPRT": "track",
}
# The entry a write adds when the list holds none for that field.
_NEW_ENTRY: Final[Mapping[str, bytes]] = {
    "title": b"INAM",
    "artist": b"IART",
    "album": b"IPRD",
    "date": b"ICRD",
    "genre": b"IGNR",
    "track": b"ITRK",
}
INFO_FIELD_NAMES: Final = frozenset(_NEW_ENTRY)

type Span = tuple[int, int, int, int]  # chunk start, end (with its pad byte), data offset, size


@dataclass(frozen=True, slots=True)
class WavLayout:
    """The ID3 chunk and every ``LIST``/``INFO`` chunk of one verified WAV file."""

    region: EmbeddedID3Region
    info_spans: tuple[Span, ...]


def read_layout(stream: BinaryIO, size: int) -> WavLayout:
    """Walk every top-level chunk once (bounded) and check the PCM layout."""

    stream.seek(0)
    header = stream.read(12)
    if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WAVE":
        raise CodecMismatchError("The file does not have a RIFF WAVE container header.")
    if struct.unpack_from("<I", header, 4)[0] + 8 != size:
        raise ValueError("The WAV container size does not match the file.")
    offset = bytes_read = 12
    tag = (size, size, size, 0)
    info: list[Span] = []
    frame_size = 0
    audio_size = 0
    for _ in range(_MAX_CHUNKS):
        if offset == size:
            break
        stream.seek(offset)
        chunk = stream.read(8)
        if len(chunk) != 8:
            raise ValueError("A WAV chunk header is incomplete.")
        name, length = struct.unpack("<4sI", chunk)
        data_offset = offset + 8
        end = data_offset + length + (length & 1)
        if end > size:
            raise ValueError("A WAV chunk extends beyond the file.")
        bytes_read += 8
        if name == b"fmt ":
            if frame_size or length < 16:
                raise ValueError("The WAV sample description is incomplete or repeated.")
            format_data = stream.read(min(length, 40))
            bytes_read += len(format_data)
            frame_size = _pcm_frame_size(format_data)
        elif name == b"data":
            if audio_size or not length:
                raise ValueError("The WAV audio region is empty or repeated.")
            audio_size = length
        elif name.lower() == b"id3 ":
            if tag[0] != size or length < 10:
                raise ValueError("The WAV file has an incomplete or duplicate ID3 chunk.")
            tag = (offset, end, data_offset, length)
        elif name == b"LIST" and length >= 4:
            kind = stream.read(4)
            bytes_read += len(kind)
            if kind == b"INFO":
                info.append((offset, end, data_offset, length))
        offset = end
    if offset != size:
        raise ValueError("The WAV file exceeds the safe chunk-count limit.")
    if not frame_size or not audio_size or audio_size % frame_size:
        raise ValueError("The WAV audio does not contain complete PCM frames.")
    return WavLayout(EmbeddedID3Region(8, *tag, bytes_read), tuple(info))


def _layout(stream: BinaryIO, size: int) -> EmbeddedID3Region:
    return read_layout(stream, size).region


def _pcm_frame_size(data: bytes) -> int:
    if len(data) < 16:
        raise ValueError("The WAV sample description is incomplete.")
    encoding, channels, rate, byte_rate, alignment, bits = struct.unpack_from("<HHIIHH", data)
    if encoding != 1 and (encoding != 0xFFFE or len(data) < 40 or data[24:40] != _PCM_SUBTYPE):
        raise CodecMismatchError("WAV metadata writes are available for linear integer PCM.")
    if (
        not 1 <= channels <= 64
        or not rate
        or bits not in {8, 16, 24, 32}
        or alignment != channels * (bits // 8)
        or byte_rate != rate * alignment
    ):
        raise ValueError("The WAV PCM format has an invalid sample width or rate.")
    return int(alignment)


# -- the RIFF INFO list -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Entry:
    """One INFO entry: its identifier, its value bytes and every byte it occupies (the header,
    the value and its pad byte exactly as stored)."""

    identifier: bytes
    stored: bytes
    raw: bytes

    @property
    def padded(self) -> bool:
        return len(self.raw) == 8 + len(self.stored) + (len(self.stored) & 1)


@dataclass(frozen=True, slots=True)
class _InfoList:
    """The entries of one INFO list and the zero bytes some writers leave after the last one."""

    entries: tuple[_Entry, ...] = ()
    trailing: bytes = b""


# Zero bytes a list may end with after its last entry (they are kept as they are).
_MAX_TRAILING_ZEROS: Final = 7


def _entries(body: bytes) -> _InfoList:
    """The entries of an INFO list after its ``INFO`` type."""

    entries: list[_Entry] = []
    offset = 0
    while offset < len(body):
        rest = body[offset:]
        if len(rest) < 8:
            if len(rest) <= _MAX_TRAILING_ZEROS and not any(rest):
                return _InfoList(tuple(entries), rest)
            raise ValueError("A RIFF INFO entry header is incomplete.")
        length = int.from_bytes(rest[4:8], "little")
        if 8 + length > len(rest):
            raise ValueError("A RIFF INFO entry extends beyond its list.")
        occupied = min(len(rest), 8 + length + (length & 1))
        entries.append(_Entry(rest[:4], rest[8 : 8 + length], rest[:occupied]))
        offset += occupied
    return _InfoList(tuple(entries))


def _read_info(stream: BinaryIO, spans: tuple[Span, ...]) -> list[_InfoList]:
    lists: list[_InfoList] = []
    for _start, _end, data_offset, length in spans:
        if length > MAX_INFO_BYTES:
            raise ValueError("The RIFF INFO list is too large to check safely.")
        stream.seek(data_offset)
        body = stream.read(length)
        if len(body) != length or body[:4] != b"INFO":
            raise ValueError("The RIFF INFO list is incomplete.")
        lists.append(_entries(body[4:]))
    return lists


def info_text(stored: bytes) -> str:
    """An INFO entry's text: up to its first NUL, UTF-8, else Windows-1252, else Latin-1."""

    raw = stored.split(b"\x00", 1)[0]
    for encoding in ("utf-8", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def info_fields(path: str | PathLike[str]) -> dict[str, str]:
    """The first non-blank text of each field the INFO list holds (empty when it holds none,
    or when the file or its list cannot be read)."""

    source = Path(path)
    try:
        with source.open("rb") as stream:
            layout = read_layout(stream, source.stat().st_size)
            lists = _read_info(stream, layout.info_spans[:1])
    except (OSError, ValueError):
        return {}
    fields: dict[str, str] = {}
    for entry in lists[0].entries if lists else ():
        field = INFO_FIELDS.get(entry.identifier)
        text = info_text(entry.stored).strip()
        if field is not None and text and field not in fields:
            fields[field] = text
    return fields


def info_items(path: Path) -> tuple[TagItem, ...]:
    """The tag-preservation items of every INFO entry, in stored order."""

    from beatneat.audio.tag_preservation import TagItem

    with path.open("rb") as stream:
        layout = read_layout(stream, path.stat().st_size)
        items: list[TagItem] = []
        for span in layout.info_spans:
            try:
                (listed,) = _read_info(stream, (span,))
            except ValueError:
                # A list no reader parses is kept whole, so any change to it refuses a write.
                stream.seek(span[2])
                digest = hashlib.sha256(stream.read(min(span[3], MAX_INFO_BYTES))).hexdigest()
                items.append(TagItem("INFO:(unreadable list)", json.dumps({"sha256": digest})))
                continue
            for entry in listed.entries:
                name = entry.identifier.decode("latin-1")
                value = json.dumps(info_text(entry.stored), ensure_ascii=False)
                items.append(TagItem(f"INFO:{name}", value, INFO_FIELDS.get(entry.identifier)))
    return tuple(items)


def with_info_metadata(metadata: ID3Metadata, info: Mapping[str, str]) -> ID3Metadata:
    """The ID3 chunk's values, with the INFO list's for each field the chunk lacks."""

    changes: dict[str, Any] = {}
    if metadata.title is None and "title" in info:
        changes["title"] = info["title"]
    if not metadata.artists and "artist" in info:
        changes["artists"] = (info["artist"],)
    if metadata.album is None and "album" in info:
        changes["album"] = info["album"]
    if metadata.date is None and "date" in info:
        changes["date"] = info["date"]
        changes["year"] = leading_year(info["date"])
    if metadata.genre is None and not metadata.genres and "genre" in info:
        changes["genre"] = info["genre"]
        changes["genres"] = split_genre_values((info["genre"],))
    if metadata.track_number is None and metadata.track_total is None and "track" in info:
        changes["track_number"], changes["track_total"] = position(info["track"], None)
    return replace(metadata, **changes) if changes else metadata


def with_info_values(path: Path, values: dict[str, TagValue]) -> dict[str, TagValue]:
    """The tag editor's values of a WAV: the ID3 chunk's, with the INFO list's for each field
    the chunk lacks (the same view as the Library's)."""

    info = info_fields(path)
    merged = dict(values)
    for field in ("title", "artist", "album", "date"):
        if not merged.get(field) and field in info:
            merged[field] = (info[field],)
    if not merged.get("genre") and "genre" in info:
        merged["genre"] = split_genre_values((info["genre"],))
    if not merged.get("track_number") and not merged.get("track_total") and "track" in info:
        number, total = position(info["track"], None)
        merged["track_number"] = () if number is None else (str(number),)
        merged["track_total"] = () if total is None else (str(total),)
    return merged


def _mirror_texts(metadata: ID3Metadata) -> dict[str, str | None]:
    return {
        "title": metadata.title,
        "artist": "; ".join(metadata.artists) or None,
        "album": metadata.album,
        "date": metadata.date,
        "genre": "; ".join(metadata.genres) or metadata.genre,
        "track": format_position(metadata.track_number, metadata.track_total),
    }


def _mirrored(
    listed: _InfoList,
    wanted: Mapping[str, str | None],
    fields: Iterable[str],
    text_choice: str,
) -> bytes:
    """The new list body after its ``INFO`` type: the entries of ``fields`` rewritten, every
    other entry and the trailing zero bytes copied byte for byte."""

    managed = set(fields)
    parts: list[bytes] = []
    seen: set[bytes] = set()
    placed: set[str] = set()
    for entry in listed.entries:
        field = INFO_FIELDS.get(entry.identifier)
        if field is None or field not in managed:
            parts.append(entry.raw)
            continue
        text = wanted.get(field)
        if text is None or entry.identifier in seen:
            continue  # a cleared field, or a repeated entry of a written one
        seen.add(entry.identifier)
        placed.add(field)
        parts.append(_entry_bytes(entry.identifier, _stored(text, text_choice)))
    for field in _NEW_ENTRY:
        text = wanted.get(field)
        if field in managed and text is not None and field not in placed:
            parts.append(_entry_bytes(_NEW_ENTRY[field], _stored(text, text_choice)))
    # A copied entry that ended the list without its pad byte gets one when another follows.
    for index, part in enumerate(parts[:-1]):
        if len(part) % 2:
            parts[index] = part + b"\x00"
    return b"".join(parts) + listed.trailing


def _entry_bytes(identifier: bytes, stored: bytes) -> bytes:
    return identifier + struct.pack("<I", len(stored)) + stored + b"\x00" * (len(stored) & 1)


def _stored(text: str, text_choice: str) -> bytes:
    """A text as stored: Windows-1252 under ``windows_compatible`` when every character fits
    and the bytes cannot be read as other UTF-8 text, else UTF-8; NUL-terminated."""

    if "\x00" in text:
        raise ID3WriteError("A RIFF INFO text cannot hold a NUL character.")
    if text_choice == "windows_compatible":
        try:
            encoded = text.encode("cp1252")
        except UnicodeEncodeError:
            encoded = b""
        if encoded and (encoded.isascii() or not _is_utf8(encoded)):
            return encoded + b"\x00"
    return text.encode("utf-8") + b"\x00"


def _is_utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def require_info_writable(path: Path) -> None:
    """Refuse a WAV whose INFO list a write could not rewrite exactly."""

    try:
        with path.open("rb") as stream:
            layout = read_layout(stream, path.stat().st_size)
            if len(layout.info_spans) > 1:
                raise ValueError("The WAV file has more than one RIFF INFO list.")
            _read_info(stream, layout.info_spans)
    except ValueError as exc:
        raise ID3WriteError(f"The WAV RIFF INFO list could not be verified: {exc}") from exc


def mirror_info(
    path: Path,
    wanted: Mapping[str, str | None],
    fields: Iterable[str],
    text_choice: str = "windows_compatible",
) -> None:
    """Give a staged copy's INFO list exactly the ``wanted`` texts of ``fields`` (the fields
    whose value the write changes), then verify that every entry of those fields reads back so."""

    managed = tuple(field for field in fields if field in INFO_FIELD_NAMES)
    if not managed:
        return
    require_info_writable(path)
    with path.open("r+b") as stream:
        size = path.stat().st_size
        layout = read_layout(stream, size)
        lists = _read_info(stream, layout.info_spans)
        body = _mirrored(lists[0] if lists else _InfoList(), wanted, managed, text_choice)
        if layout.info_spans:
            start, end, _offset, _length = layout.info_spans[0]
        elif body:
            start = end = size
        else:
            return
        chunk = b"LIST" + struct.pack("<I", 4 + len(body)) + b"INFO" + body
        chunk += b"\x00" * (len(chunk) & 1)
        new_size = size - (end - start) + len(chunk)
        if new_size - 8 > 0xFFFFFFFF:
            raise ID3WriteError("The WAV file would exceed the RIFF size limit.")
        resize_bytes(stream, end - start, len(chunk), start)
        stream.seek(start)
        stream.write(chunk)
        stream.seek(4)
        stream.write(struct.pack("<I", new_size - 8))
    with path.open("rb") as stream:
        layout = read_layout(stream, path.stat().st_size)
        written = _read_info(stream, layout.info_spans)
    for field in managed:
        texts = [
            info_text(entry.stored)
            for entry in (written[0].entries if written else ())
            if INFO_FIELDS.get(entry.identifier) == field
        ]
        expected = wanted.get(field)
        if (expected is None and texts) or (
            expected is not None and (not texts or any(text != expected for text in texts))
        ):
            raise ID3WriteError("The staged WAV RIFF INFO list could not be verified.")


# The fields a write plan clears, in the INFO list's names (a plan that manages none: none).
def _cleared_info_fields(values: ManagedID3Values) -> tuple[str, ...]:
    patch = values.tag_patch if values.inbox is None else values.inbox.tags
    if patch is not None:
        names = {"track_number": "track"}
        return tuple(
            names.get(field, field)
            for field, entries in patch.fields
            if not entries and names.get(field, field) in INFO_FIELD_NAMES
        )
    if any(
        value is not None
        for value in (
            values.inbox,
            values.lyrics,
            values.loudness_tags,
            values.musical_tags,
        )
    ):
        return ()
    plan = {
        "title": values.title,
        "artist": values.artist,
        "album": values.album,
        "date": values.date,
        "genre": values.genre,
        "track": values.track_number,
    }
    return tuple(field for field, value in plan.items() if value is None)


def _kept_info_message(fields: Iterable[str]) -> str:
    return (
        f"This write clears the {', '.join(fields)} that the WAV's RIFF INFO list still holds, "
        "and WAV: also write RIFF INFO is off, so the list is kept as it is. Turn the setting "
        "on to clear it from both places."
    )


def kept_info_clear(path: Path, values: ManagedID3Values) -> str | None:
    """Why a write plan is refused before it is staged: with ``riff_info`` off it clears a
    field the INFO list still holds, which would still be read (else None)."""

    if values.riff_info:
        return None
    held = info_fields(path)
    kept = [field for field in _cleared_info_fields(values) if field in held]
    return _kept_info_message(kept) if kept else None


class _WavBackend(EmbeddedID3Backend):
    """The shared embedded ID3 rules, with the RIFF INFO list read and written beside them."""

    def inspect(self, path: str | PathLike[str]) -> InspectionResult:
        result = super().inspect(path)
        if result.status == "error":
            return result
        info = info_fields(path)
        if not info:
            return result
        metadata = with_info_metadata(result.metadata, info)
        status = "ok" if metadata != EMPTY_ID3_METADATA else result.status
        return replace(result, metadata=metadata, status=status)

    def require_writable(self, path: Path) -> None:
        super().require_writable(path)
        require_info_writable(path)

    def stage_metadata_copy(
        self, source: Path, destination: Path, values: ManagedID3Values
    ) -> Path:
        if source.is_file():
            require_info_writable(source)
        return super().stage_metadata_copy(source, destination, values)

    def after_tag_saved(
        self, path: Path, scope: WriteScope, values: ManagedID3Values, before: ID3Metadata
    ) -> None:
        tags = self.load(path, load_v1=False).tags
        metadata = EMPTY_ID3_METADATA if tags is None else _metadata_from_tags(tags)
        wanted = _mirror_texts(metadata)
        previous = _mirror_texts(before)
        # Only the fields whose value the write changes (the changes its preview lists, from
        # the same view: the ID3 chunk's value, else the INFO list's) touch the INFO list.
        changed = [
            field
            for field in sorted(scope.fields & INFO_FIELD_NAMES)
            if wanted[field] != previous[field]
        ]
        if not changed:
            return
        if values.riff_info:
            mirror_info(path, wanted, changed, values.riff_info_text)
            return
        # The INFO list stays as it is (wav_riff_info_tags off). A field it holds would still
        # be read after the ID3 chunk loses it, so such a clear is refused with its reason.
        held = info_fields(path)
        kept = [field for field in changed if wanted[field] is None and field in held]
        if kept:
            raise ID3WriteError(_kept_info_message(kept))

    @read_slot()
    def audio_payload_digest(self, path: Path) -> bytes:
        try:
            digest = hashlib.sha256(b"WAV")
            file_size = path.stat().st_size
            with path.open("rb") as stream:
                layout = read_layout(stream, file_size)
                tag = layout.region
                skipped = sorted(
                    [(tag.tag_start, tag.tag_end)]
                    + [(start, end) for start, end, _offset, _size in layout.info_spans]
                )
                offset = 8
                for start, end in [*skipped, (file_size, file_size)]:
                    remaining = start - offset
                    stream.seek(offset)
                    while remaining > 0:
                        block = stream.read(min(remaining, 1024 * 1024))
                        if not block:
                            raise ValueError("The container ended during verification.")
                        digest.update(block)
                        remaining -= len(block)
                    offset = max(offset, end)
            return digest.digest()
        except (OSError, ValueError) as exc:
            raise ID3WriteError(f"The WAV audio payload could not be verified: {exc}") from exc


BACKEND = _WavBackend("WAV", ".wav", cast(Any, WAVE), _layout).backend()
