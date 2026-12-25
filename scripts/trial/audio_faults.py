"""Spoil the workshop's songs the way real files are spoiled, one fault for each repair.

Every function takes the finished bytes of a tagged file and returns the spoiled ones. The tags
and covers stay whole.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from typing import Any, Final

_FRAME_TAIL: Final = 150  # part of one MP3 frame: no player can play it
_VIDEO: Final = 750_000  # what a removed film track once took


def _mpeg(data: bytes) -> Any:
    from beatneat.audio import mpeg_header_repair

    layout = mpeg_header_repair.read_layout(data)
    if layout is None:
        raise RuntimeError("The demo song has no MP3 frames.")
    return layout


def cut_last_frame(data: bytes) -> bytes:
    """The last frame was not written to its end."""

    layout = _mpeg(data)
    first, end = layout.frame_offsets[0], layout.audio_end
    return data[:end] + data[first : first + _FRAME_TAIL] + data[end:]


def wrong_length(data: bytes) -> bytes:
    """The file says it plays three times as long as it does."""

    from beatneat.audio import mpeg_header_repair

    layout = _mpeg(data)
    first = layout.frame_offsets[0]
    header = mpeg_header_repair.build_xing_frame(
        layout.header_bytes,
        kind="Xing",
        frames=layout.frame_count * 3,
        stream_bytes_after=layout.audio_end - first,
        audio_offsets=[offset - first for offset in layout.frame_offsets],
    )
    return data[:first] + header + data[first:]


def both(data: bytes) -> bytes:
    return cut_last_frame(wrong_length(data))


def _flac_sound(data: bytes) -> int:
    """Where a FLAC file's sound starts, after its tags and pictures."""

    place = 4
    while True:
        last = data[place] & 0x80
        place += 4 + int.from_bytes(data[place + 1 : place + 4], "big")
        if last:
            return place


def lost_block(data: bytes) -> bytes:
    """An empty block between the tags and the sound that the file's own list forgot."""

    sound = _flac_sound(data)
    size = 2_048
    block = bytes((0x81,)) + size.to_bytes(3, "big") + bytes(size)
    return data[:sound] + block + data[sound:]


def junk(data: bytes) -> bytes:
    """Bytes that mean nothing between the tags and the sound."""

    sound = _flac_sound(data)
    return data[:sound] + b"\x55" * 700 + data[sound:]


def other_checksum(data: bytes) -> bytes:
    """The same junk, and the file's checksum is of other sound than the one inside."""

    spoiled = bytearray(junk(data))
    # "fLaC", the block's header, then 34 bytes about the sound that end with the checksum.
    spoiled[26:42] = bytes(255 - value for value in spoiled[26:42])
    return bytes(spoiled)


def removed_video(data: bytes) -> bytes:
    """The sound's size still counts a film track somebody removed."""

    place, last, size = 0, 0, 0
    while place + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, place)
        last, place = place, place + size
        if size < 8:
            break
    if kind != b"mdat" or place != len(data):
        raise RuntimeError("The demo song's sound is not at its end.")
    return data[:last] + struct.pack(">I", size + _VIDEO) + data[last + 4 :]


def scratched(data: bytes) -> bytes:
    """Other bytes in the middle of the sound."""

    middle = len(data) * 2 // 3
    spoiled = bytes(255 - value for value in data[middle : middle + 400])
    return data[:middle] + spoiled + data[middle + 400 :]


FAULTS: Final[dict[str, Callable[[bytes], bytes]]] = {
    "cut last frame": cut_last_frame,
    "wrong length": wrong_length,
    "both": both,
    "lost block": lost_block,
    "junk": junk,
    "other checksum": other_checksum,
    "removed video": removed_video,
    "scratched": scratched,
}
