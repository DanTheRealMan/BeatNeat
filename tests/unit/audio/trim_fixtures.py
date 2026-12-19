"""Generated music for the trim tests: a tone that changes all the time (so every sample says
where it belongs) with bursts of noise, encoded by ffmpeg, and MP3 streams rebuilt by hand for
what libmp3lame does not write: frame checksums, a VBRI header, a genuine LAME tag."""

from __future__ import annotations

import array
import functools
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from beatneat.audio import mpeg_header_repair as mhr
from beatneat.audio.mp3_trim import Mp3Stream, read_stream
from beatneat.audio.mpeg_duration import parse_frame_header

FFMPEG = shutil.which("ffmpeg")
_TONE = (
    "0.5*sin(2*PI*(200+60*t)*t)*(0.6+0.4*sin(7*t))+0.15*(random(0)*2-1)*gt(mod(t\\,1.3)\\,0.9)"
    "|0.4*sin(2*PI*(330+40*t)*t)+0.1*(random(1)*2-1)*gt(mod(t\\,0.7)\\,0.4)"
)


@functools.cache
def encoded(
    suffix: str,
    arguments: tuple[str, ...],
    *,
    sample_rate: int = 44_100,
    channels: int = 2,
    seconds: float = 4.0,
    silence: float = 0.0,
) -> bytes:
    """One generated song as ffmpeg writes it; its first ``silence`` seconds are digital silence."""

    assert FFMPEG is not None
    music = "|".join(f"({part})*gte(t\\,{silence})" for part in _TONE.split("|"))
    with TemporaryDirectory(prefix="beatneat-trim-", dir=None) as folder:
        target = Path(folder) / f"song{suffix}"
        subprocess.run(
            [
                FFMPEG,
                "-nostdin",
                "-hide_banner",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"aevalsrc={music if silence else _TONE}:s={sample_rate}:d={seconds}",
                "-ac",
                str(channels),
                *arguments,
                str(target),
            ],
            check=True,
            timeout=120,
        )
        return target.read_bytes()


def mp3(
    *arguments: str,
    sample_rate: int = 44_100,
    channels: int = 2,
    seconds: float = 4.0,
    header: bool = True,
    silence: float = 0.0,
) -> bytes:
    """A libmp3lame stream without tags; ``header`` False leaves out the Xing/Info header."""

    return encoded(
        ".mp3",
        (
            "-c:a",
            "libmp3lame",
            *arguments,
            "-id3v2_version",
            "0",
            "-write_xing",
            "1" if header else "0",
        ),
        sample_rate=sample_rate,
        channels=channels,
        seconds=seconds,
        silence=silence,
    )


def pcm(path: Path, *options: str) -> tuple[bytes, str]:
    """The file as ffmpeg's gapless decoder plays it (32-bit float), and its complaints."""

    assert FFMPEG is not None
    done = subprocess.run(
        [
            FFMPEG,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            *options,
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-c:a",
            "pcm_f32le",
            "-f",
            "f32le",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=120,
    )
    return done.stdout, done.stderr.decode("utf-8", "replace")


def pcm_exact(path: Path, sample_format: str) -> bytes:
    """The decoded integer samples (``s16le``, ``s24le``)."""

    assert FFMPEG is not None
    output = ("-map", "0:a:0", "-f", sample_format, "pipe:1")
    done = subprocess.run(
        (FFMPEG, "-nostdin", "-v", "error", "-i", str(path), *output),
        capture_output=True,
        check=True,
        timeout=120,
    )
    assert not done.stderr
    return done.stdout


def largest_difference(first: bytes, second: bytes) -> float:
    """The largest difference between two equally long runs of float samples."""

    if first == second:
        return 0.0
    left, right = array.array("f", first), array.array("f", second)
    return max(abs(a - b) for a, b in zip(left, right, strict=True))


def frame_bytes(data: bytes, stream: Mp3Stream) -> list[bytes]:
    return [data[frame.offset : frame.end] for frame in stream.frames]


def started_mid_stream(data: bytes, frames: int) -> bytes:
    """What a recorder that joins a running stream saves: ``frames`` frames are missing."""

    return data[read_stream(data).frames[frames].offset :]


def with_checksums(data: bytes, *, kbps: int = 320) -> bytes:
    """The same audio data in larger frames that each carry a checksum.

    Every frame's main data is laid out again: it starts in the space the frame before left free
    (so the stream uses the bit reservoir) and the side information's pointer says how far.
    """

    stream = read_stream(data)
    logical = bytearray()
    starts: list[int] = []
    for frame in stream.frames:
        starts.append(len(logical) - frame.reservoir_bytes)
        logical += data[frame.slot_start : frame.end]
    slots: list[bytearray] = []
    heads: list[bytes] = []
    free = 0  # unused bytes at the end of the previous slots
    for number, frame in enumerate(stream.frames):
        head = bytearray(data[frame.offset : frame.offset + 4])
        header = parse_frame_header(head)
        assert header is not None and header.version_bits == 3
        side_start = frame.slot_start - mhr._side_info_size(header)
        side = int.from_bytes(data[side_start : frame.slot_start], "big")
        side_bits = 8 * mhr._side_info_size(header)
        mono = header.channel_mode == 3
        blocks = 2 if mono else 4
        prefix = 18 if mono else 20
        used = sum(side >> side_bits - prefix - index * 59 - 12 & 0xFFF for index in range(blocks))
        payload = bytes(logical[starts[number] : starts[number] + (used + 7) // 8])
        table = mhr._bitrate_table(3)
        length = mhr._frame_length(3, kbps, header.sample_rate)
        slot = length - 4 - 2 - mhr._side_info_size(header)
        begin = min(free, 511, len(payload) // 2)
        assert len(payload) <= begin + slot
        side = side & (1 << side_bits - 9) - 1 | begin << side_bits - 9
        head[1] &= 0xFE
        head[2] = (table.index(kbps) + 1) << 4 | head[2] & 0x0C
        body = side.to_bytes(side_bits // 8, "big")
        heads.append(bytes(head) + mhr._mpeg_checksum(bytes(head[2:4]) + body) + body)
        if begin:
            slots[-1][len(slots[-1]) - begin :] = payload[:begin]
        rest = payload[begin:]
        slots.append(bytearray(rest.ljust(slot, b"\0")))
        free = slot - len(rest)
    return b"".join(head + bytes(slot) for head, slot in zip(heads, slots, strict=True))


def with_vbri(data: bytes) -> bytes:
    """The frames behind a Fraunhofer (VBRI) header instead of a Xing/Info one."""

    stream = read_stream(data)
    audio = data[stream.frames[0].offset : stream.frames[-1].end]
    frame = bytearray(stream.frames[0].length)
    frame[:4] = bytes((0xFF, audio[1] | 1, audio[2] & 0xFD, audio[3] & 0xCF))
    header = parse_frame_header(frame)
    assert header is not None
    frame = frame[: header.length]
    frame[36:40] = b"VBRI"
    entries = (len(stream.frames) + 49) // 50
    frame[40:46] = bytes((0, 1, 0, 0, 0, 75))
    frame[46:50] = (len(frame) + len(audio)).to_bytes(4, "big")
    frame[50:54] = len(stream.frames).to_bytes(4, "big")
    for at, value in ((54, entries), (56, 1), (58, 4), (60, 50)):
        frame[at : at + 2] = value.to_bytes(2, "big")
    start = stream.frames[0].offset - len(frame)
    for entry in range(entries):
        stop = min((entry + 1) * 50, len(stream.frames))
        end = stream.frames[stop - 1].end
        frame[62 + 4 * entry : 66 + 4 * entry] = (end - start).to_bytes(4, "big")
        start = end
    return bytes(frame) + audio


def with_lame_tag(
    data: bytes, *, flags: int = 0, peak: int = 0x00800000, gains: bytes = b"\x2c\x40\x4c\x35"
) -> bytes:
    """The stream's header rewritten as LAME 3.100's own, with a peak, gains and flags."""

    layout = mhr.read_layout(data)
    assert layout is not None and layout.vbr is not None
    header = parse_frame_header(data, layout.vbr.offset)
    assert header is not None
    at = layout.vbr.offset + 4 + mhr._side_info_size(header) + 8 + 4 + 4 + 100 + 4
    changed = bytearray(data)
    changed[at : at + 9] = b"LAME3.100"
    changed[at + 11 : at + 15] = peak.to_bytes(4, "big")
    changed[at + 15 : at + 19] = gains
    changed[at + 19] = flags
    checked = bytes(changed[layout.vbr.offset : at + 34])
    changed[at + 34 : at + 36] = mhr._crc16_arc(checked).to_bytes(2, "big")
    return bytes(changed)


def samples(data: bytes, channels: int, start: int, stop: int, width: int = 4) -> bytes:
    return data[start * channels * width : stop * channels * width]
