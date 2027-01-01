"""Do two files hold the same sound, whatever their tags say? (0.9.10)

A backup copy and the Library file it belongs to rarely have the same bytes: a new title or a cover
changes the file around the sound. The comparison with backup copies asks here when the records do
not explain a difference. Without reading the files whole, the length of the sound alone is
compared: a file that lost its end is shorter by more than its tags.

Copies of one recording in two encodings have no bytes in common. Their fingerprints tell, of both
whole files as they are now: ``same_recording``. Read-only.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import BinaryIO, Final

from beatneat.application.audio_integrity import _is_exact_apev2_trailer
from beatneat.audio.ape_media import ApeStructureError, read_ape_layout
from beatneat.audio.asf_media import AsfStructureError, read_asf_layout
from beatneat.audio.flac_media import FlacStructureError, read_flac_layout
from beatneat.audio.id3_writer import ID3WriteError, mp3_audio_payload_span
from beatneat.audio.media import media_audio_payload_digest
from beatneat.domain.chromaprint import (
    MATCH_BIT_ERROR_RATE,
    SECONDS_PER_ITEM,
    SEGMENT_MATCH_BIT_ERROR_RATE,
    Fingerprint,
    decompress_fingerprint,
    fingerprint_bit_error_rate,
)
from beatneat.media_reads import read_slot

_MPEG: Final = frozenset({".mp3", ".mp2", ".mp1", ".mpga"})
_MP4: Final = frozenset({".m4a", ".mp4", ".m4b", ".m4p", ".m4r"})
_ASF: Final = frozenset({".wma", ".asf"})
_AIFF: Final = frozenset({".aif", ".aiff"})
_BOXES: Final = 200_000
# Tags behind an MP3's audio: at most this many, each at most this long (a cover fits).
_MOST_ADDED_TAGS: Final = 8
_LONGEST_ADDED_TAG: Final = 16 * 1024 * 1024
_CHUNK: Final = 1024 * 1024
# A part of a fingerprint that must match by itself (about five seconds), and how far it may lie
# from where the whole files match (half a second: another encoder, a slightly faster disc).
_PART_ITEMS: Final = 40
_PART_SHIFT_ITEMS: Final = 4
# Two copies of one recording: this much of an end can be an encoder's. Up to three seconds can be
# silence as well as a lost end.
_SAME_END_ITEMS: Final = 4
_SILENCE_ITEMS: Final = math.ceil(3 / SECONDS_PER_ITEM)
_UNREADABLE: Final = (
    ApeStructureError,
    AsfStructureError,
    FlacStructureError,
    ID3WriteError,
    OSError,
    ValueError,
)


def same_sound(ours: str, theirs: str, *, whole: bool, trims: Sequence[int] = (0,)) -> bool | None:
    """Whether our file holds the sound of theirs (None: it can't be told). ``whole`` reads every
    byte; otherwise the length of the sound decides where the format gives it. ``trims``: how
    many bytes less ours can have at its end (BeatNeat cut off a last frame that was not whole)."""

    first, second = Path(ours), Path(theirs)
    if _kind(first) != _kind(second):
        # Another container: only equal bytes say something.
        return _same_bytes(first, second) or None
    try:
        length = _sound_length(second)
    except _UNREADABLE:
        return None
    try:
        if length is not None:
            less = length - (_sound_length(first) or 0)
            if less not in trims or not whole:
                return less in trims
            if less:
                return _starts_with(second, first)
    except _UNREADABLE:
        return False  # their file has the structure of its format, ours lost it
    return _same_bytes(first, second)


def _kind(path: Path) -> object:
    """Files of one kind have the same container, whatever their names end with."""

    suffix = path.suffix.casefold()
    return next((kind for kind in (_MPEG, _MP4, _ASF, _AIFF) if suffix in kind), suffix)


def _starts_with(longer: Path, shorter: Path) -> bool:
    """Whether the sound of one MPEG file is the first part of another one's."""

    (at, _end), (start, end) = _mpeg_span(longer), _mpeg_span(shorter)
    with longer.open("rb") as whole, shorter.open("rb") as part:
        whole.seek(at)
        part.seek(start)
        for offset in range(start, end, _CHUNK):
            count = min(_CHUNK, end - offset)
            if whole.read(count) != part.read(count):
                return False
    return True


def every_part_matches(song: Fingerprint, other: Fingerprint, shift: int) -> bool:
    """Whether two whole files' fingerprints match in every part that both have, from the first to
    the last. The other file is ``shift`` items ahead.

    One average hides a stretch: another song after the same two minutes, or silence where the
    rest of a damaged file was."""

    first = max(0, -shift)
    last = min(len(song.items), len(other.items) - shift) - _PART_ITEMS
    return all(
        min(
            _bits_apart(song.items, start, other.items, start + shift + moved)
            for moved in range(-_PART_SHIFT_ITEMS, _PART_SHIFT_ITEMS + 1)
        )
        <= SEGMENT_MATCH_BIT_ERROR_RATE
        for start in (*range(first, last, _PART_ITEMS), last)
    )


def _bits_apart(
    song: Sequence[int], song_start: int, other: Sequence[int], other_start: int
) -> float:
    """The share of different bits in one part; 1.0 when the other file has no such part."""

    if other_start < 0 or other_start + _PART_ITEMS > len(other):
        return 1.0
    return sum(
        ((left ^ right) & 0xFFFFFFFF).bit_count()
        for left, right in zip(
            song[song_start : song_start + _PART_ITEMS],
            other[other_start : other_start + _PART_ITEMS],
            strict=True,
        )
    ) / (32 * _PART_ITEMS)


def same_recording(ours: str, theirs: str, fingerprint: Callable[[str], str | None]) -> bool | None:
    """Whether our file has the recording of theirs, from its start to its end. ``fingerprint``
    reads a whole file as it is now: what a header says of its length proves nothing.

    None: it can't be told. One of them does not open, theirs is too short, a part of ours is
    another one, or ours is a little shorter (that can be silence or a lost end)."""

    song, other = (
        None if text is None else decompress_fingerprint(text)
        for text in (fingerprint(theirs), fingerprint(ours))
    )
    if song is None or other is None or len(song.items) < _PART_ITEMS:
        return None
    if len(song.items) - len(other.items) > _SILENCE_ITEMS:
        return False
    whole = fingerprint_bit_error_rate(
        song.items, other.items, max_offset=_SILENCE_ITEMS, min_overlap=_PART_ITEMS
    )
    if whole is None or song.algorithm != other.algorithm:
        return None
    if whole.bit_error_rate > MATCH_BIT_ERROR_RATE:
        return False
    shift = whole.offset_items
    lacks = max(0, -shift) + max(0, len(song.items) + shift - len(other.items))
    return (lacks <= _SAME_END_ITEMS and every_part_matches(song, other, shift)) or None


def _same_bytes(first: Path, second: Path) -> bool | None:
    try:
        theirs = _sound_digest(second)
    except _UNREADABLE:
        return None
    try:
        return _sound_digest(first) == theirs
    except _UNREADABLE:
        return False


def _sound_length(path: Path) -> int | None:
    """The bytes of sound in a file, from its headers (None: its format has no simple answer)."""

    suffix = path.suffix.casefold()
    if suffix in _MPEG:
        start, end = _mpeg_span(path)
        return end - start
    size = path.stat().st_size
    with path.open("rb") as stream:
        if suffix == ".flac":
            return size - read_flac_layout(stream, size).audio_offset
        if suffix in _ASF:
            return size - read_asf_layout(stream, size).header_size
        if suffix == ".ape":
            layout = read_ape_layout(stream, size)
            return layout.audio_end - layout.audio_start
        if suffix in _MP4:
            return _media_boxes(stream, size)
        if suffix == ".wav":
            return _sound_chunk(stream, size, b"RIFF", b"data")
        if suffix in _AIFF:
            return _sound_chunk(stream, size, b"FORM", b"SSND")
    return None


def _sound_chunk(stream: BinaryIO, size: int, container: bytes, name: bytes) -> int | None:
    """The bytes of a WAV's or AIFF's sound chunk that are in the file."""

    if stream.read(4) != container:
        return None
    at = 12
    for _chunk in range(_BOXES):
        if at + 8 > size:
            return None
        stream.seek(at)
        head = stream.read(8)
        length = int.from_bytes(head[4:8], "little" if container == b"RIFF" else "big")
        if head[:4] == name:
            return min(length, size - at - 8)
        at += 8 + length + length % 2
    return None


def _media_boxes(stream: BinaryIO, size: int) -> int | None:
    """The bytes in an MP4's media boxes that are in the file (a cut file ends inside one)."""

    at = found = 0
    for _box in range(_BOXES):
        if at + 8 > size:
            return found or None
        stream.seek(at)
        head = stream.read(16)
        length, start = int.from_bytes(head[:4], "big"), 8
        if length == 1:
            length, start = int.from_bytes(head[8:16], "big"), 16
        elif length == 0:
            length = size - at
        if length < start:
            return None
        if head[4:8] == b"mdat":
            found += min(at + length, size) - at - start
        at += length
    return None


def _mpeg_span(path: Path) -> tuple[int, int]:
    start, end = mp3_audio_payload_span(path)
    with path.open("rb") as stream:
        return start, mpeg_audio_end(stream, start, end)


@read_slot()
def _sound_digest(path: Path) -> bytes:
    if path.suffix.casefold() not in _MPEG:
        return media_audio_payload_digest(path)
    start, end = _mpeg_span(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        stream.seek(start)
        for offset in range(start, end, _CHUNK):
            digest.update(stream.read(min(_CHUNK, end - offset)))
    return digest.digest()


def mpeg_audio_end(stream: BinaryIO, start: int, end: int) -> int:
    """Where the audio in ``start`` to ``end`` ends when whole tags follow it."""

    def read(first: int, last: int) -> bytes:
        stream.seek(first)
        return stream.read(last - first)

    for _tag in range(_MOST_ADDED_TAGS):
        tail, found = read(max(start, end - 128), end), None
        if len(tail) >= 32 and tail[-32:-24] == b"APETAGEX":
            header = 32 if tail[-9] & 0x80 else 0
            found = end - int.from_bytes(tail[-20:-16], "little") - header
            if not start <= found < end or end - found > _LONGEST_ADDED_TAG:
                return end
            tag = read(found, end)
            if not _is_exact_apev2_trailer(tag, 0, len(tag), maximum_bytes=_LONGEST_ADDED_TAG):
                return end
        elif len(tail) == 128 and tail[:3] == b"TAG":
            found = end - 128
        elif tail[-9:] == b"LYRICS200" and tail[-15:-9].isdigit():
            found = end - 15 - int(tail[-15:-9])
            if found < start or read(found, found + 11) != b"LYRICSBEGIN":
                return end
        elif tail[-9:] == b"LYRICSEND":
            first = max(start, end - 5120)  # its text is at most 5,100 bytes
            at = read(first, end).rfind(b"LYRICSBEGIN")
            found = None if at < 0 else first + at
        if found is None:
            return end
        end = found
    return end


__all__ = ["every_part_matches", "mpeg_audio_end", "same_recording", "same_sound"]
