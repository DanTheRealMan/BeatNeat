"""MP3 files that FFmpeg reads in another way than their players do.

Two parts of a radio show put together may change between mono and stereo. FFmpeg then starts its
filters again in the middle of the song: what they held back is lost, and a fade counts anew. And
a header that says fewer frames than there are makes FFmpeg leave out the encoder's padding where
the song would end by the header, in the middle of the music.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Final, NamedTuple

from beatneat.audio.mpeg_duration import (
    _audio_end,
    _side_info_size,
    count_frames,
    parse_frame_header,
    read_vbr_header,
)
from beatneat.media_reads import read_slot

_LOOK_BYTES: Final = 64 * 1024
_FRAME_BYTES: Final = 4 * 1024
_TAG_HEADER_BYTES: Final = 10
_CONTENTS_BYTES: Final = 100
# FFmpeg leaves out a padding only where one of these wrote it, less the decoder's own delay.
_ENCODERS: Final = (b"LAME", b"Lavf", b"Lavc")
_DECODER_DELAY: Final = 529
# AIFF, FLAC, Ogg, WavPack, Monkey's Audio, Musepack, DSF, Shorten and WMA.
_OTHER_FORMATS: Final = (
    *(b"FORM", b"fLaC", b"OggS", b"wvPk", b"MAC ", b"MPCK", b"MP+", b"DSD ", b"ajkg"),
    b"\x30\x26\xb2\x75\x8e\x66\xcf\x11",
)
_MP3_IN_WAV: Final = (b"\x50\x00", b"\x55\x00")


class OddMp3(NamedTuple):
    """What is unusual about an MP3. A song in another format has nothing of it."""

    changes_channels: bool = False
    cut_inside: bool = False


def look_at_mp3(path: Path) -> OddMp3:
    """Walk the headers of all frames, once as long as the file stays as it is.

    That takes a twentieth of a second for a song. A file that can't be read is left to FFmpeg."""

    try:
        found = path.stat()
        return _look(path, found.st_size, found.st_mtime_ns)
    except OSError:
        return OddMp3()


@lru_cache(maxsize=1024)
@read_slot()
def _look(path: Path, size: int, _changed: int) -> OddMp3:
    with path.open("rb") as stream:
        start = _after_tag(stream.read(_TAG_HEADER_BYTES))
        stream.seek(start)
        beginning = stream.read(_LOOK_BYTES)
        if _is_another_format(beginning) or not _has_frames(beginning):
            return OddMp3()
        counted = count_frames(stream, start, _audio_end(stream, size))
        if counted is None:
            return OddMp3()
        said = _frames_before_the_padding(stream, counted.first_frame)
    # Some encoders forget the last frame, which holds little more than padding.
    return OddMp3(counted.changes_channels, said is not None and said + 1 < counted.frames)


def _after_tag(head: bytes) -> int:
    if len(head) < _TAG_HEADER_BYTES or not head.startswith(b"ID3"):
        return 0
    size = 0
    for byte in head[6:]:
        size = size << 7 | byte & 0x7F
    return _TAG_HEADER_BYTES + size + (_TAG_HEADER_BYTES if head[5] & 0x10 else 0)


def _is_another_format(beginning: bytes) -> bool:
    """The samples of a quiet WAV file can look like the headers of MP3 frames."""

    if beginning.startswith((b"RIFF", b"RF64")):
        kind = beginning.find(b"fmt ", 0, _FRAME_BYTES)
        return beginning[kind + 8 : kind + 10] not in _MP3_IN_WAV
    return beginning.startswith(_OTHER_FORMATS) or beginning[4:8] == b"ftyp"


def _has_frames(data: bytes) -> bool:
    place = data.find(0xFF)
    while place >= 0:
        header = parse_frame_header(data, place)
        if header is not None:
            following = parse_frame_header(data, place + header.length)
            if following is not None and following.signature == header.signature:
                return True
        place = data.find(0xFF, place + 1)
    return False


def _frames_before_the_padding(stream: BinaryIO, first_frame: int) -> int | None:
    """After how many frames FFmpeg takes the padding away. None: nowhere."""

    stream.seek(first_frame)
    frame = stream.read(_FRAME_BYTES)
    header = parse_frame_header(frame)
    said = None if header is None else read_vbr_header(frame, header)
    if header is None or said is None or said.kind == "VBRI" or said.frames is None:
        return None
    mark = 4 + _side_info_size(header)
    flags = frame[mark + 7]
    encoder = mark + 8 + 4 * bool(flags & 1) + 4 * bool(flags & 2)
    encoder += _CONTENTS_BYTES * bool(flags & 4) + 4 * bool(flags & 8)
    padding = int.from_bytes(frame[encoder + 22 : encoder + 24], "big") & 0xFFF
    known = frame[encoder : encoder + 4] in _ENCODERS
    return said.frames if known and padding > _DECODER_DELAY else None
