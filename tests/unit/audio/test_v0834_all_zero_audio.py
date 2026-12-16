"""All-zero (or all-constant) audio is ``audio_all_zero`` (0.8.34, part SC), on synthetic files.

Example: 7 MP3s kept their ID3 tags and their first 16 KiB of frames (about 1 s of sound),
then zero bytes to the end (and an ID3v1 tag). fpcalc failed on them, and the classification
said ``mostly_undecodable`` (1 s of 157-272 s decodes) or ``damaged_frames`` (no length known)
instead of ``audio_all_zero``. Frames whose bodies hold one other byte value, a CRC or a leading
Info header frame were missed the same way.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

from beatneat.audio import unreadable_audio as ua
from beatneat.audio.synthetic_media import mpeg_frames

FRAME = 417  # MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding
SONG_FRAMES = 6000  # about 157 s
HEADER = mpeg_frames(layer=3, frames=1, kbps=128)[:4]


def _tagged(path: Path, body: bytes, *, id3v1: bool = True) -> Path:
    path.write_bytes(b"")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Song A"]))
    tags.add(TPE1(encoding=3, text=["Your Artist"]))
    tags.save(path, v2_version=3)
    with path.open("ab") as stream:
        stream.write(body)
        if id3v1:
            stream.write(b"TAG" + b"Song A".ljust(30, b"\x00") + b"\x00" * 95)
    return path


def _audio_frames(frames: int) -> bytes:
    """Frames whose bodies are full of varied bytes, as coded audio is."""

    body = bytes((index * 73 + 41) % 251 for index in range(FRAME - 4))
    return (HEADER + body) * frames


def _zero_filled(path: Path, *, fill: int = 0, audio: int = 40) -> Path:
    """A song's first ``audio`` frames (16 KiB is about 40), then ``fill`` bytes to its end."""

    tail = bytes([fill]) * ((SONG_FRAMES - audio) * FRAME)
    return _tagged(path, _audio_frames(audio) + tail)


def _short_decode(seconds: float) -> object:
    """ffmpeg's error-tolerant decode of the first frames: sound, then nothing."""

    return lambda _path: ua.DecodeFacts(seconds=seconds, silent=False)


def test_a_zero_filled_mpeg_file_is_all_zeros(tmp_path: Path) -> None:
    song = _zero_filled(tmp_path / "Your Artist - Song A.mp3")

    # The sniff sees real frames at the start (no decision); the bytes behind them decide.
    assert ua.sniff_unreadable(song) == ua.SniffResult(None, "frames", frames=True)
    assert ua.filled_with(song) == 0
    with_length = ua.classify_failure(song, duration_seconds=156.7, decoder=_short_decode(1.04))
    assert with_length == ua.FailureClass("audio_all_zero", None, "zero_filled")
    # Before 0.8.34: mostly_undecodable (1 s of 157 s) and damaged_frames (no length known).
    no_length = ua.classify_failure(song, duration_seconds=None, decoder=_short_decode(1.04))
    assert no_length.kind == "audio_all_zero"
    assert ua.classify_failure(song, duration_seconds=156.7).kind == "audio_all_zero"
    no_id3v1 = _tagged(tmp_path / "b.mp3", _audio_frames(40) + bytes(2_000_000), id3v1=False)
    assert ua.classify_failure(no_id3v1, duration_seconds=None).kind == "audio_all_zero"


def test_a_constant_filled_file_and_constant_frames_are_all_zeros(tmp_path: Path) -> None:
    filled = _zero_filled(tmp_path / "filled.mp3", fill=0xAA)
    assert ua.filled_with(filled) == 0xAA
    assert ua.classify_failure(
        filled, duration_seconds=156.7, decoder=_short_decode(1.04)
    ) == ua.FailureClass("audio_all_zero", None, "constant_filled")

    constant = _tagged(tmp_path / "constant.mp3", (HEADER + b"\x55" * (FRAME - 4)) * 600)
    assert ua.sniff_unreadable(constant) == ua.SniffResult(
        "audio_all_zero", "constant_frames", frames=True
    )
    # Before 0.8.34 nothing decoded ("big_values too big"): mostly_undecodable.
    nothing = ua.classify_failure(constant, duration_seconds=15.7, decoder=_short_decode(0.0))
    assert nothing.kind == "audio_all_zero"


def test_zero_frames_with_a_crc_or_an_info_frame_are_all_zeros(tmp_path: Path) -> None:
    crc_header = bytes([HEADER[0], HEADER[1] & 0xFE, HEADER[2], HEADER[3]])
    crc = _tagged(tmp_path / "crc.mp3", (crc_header + b"\x12\x34" + bytes(FRAME - 6)) * 600)
    info_body = bytearray(FRAME - 4)
    info_body[32:36] = b"Info"
    info_body[36:44] = (15).to_bytes(4, "big") + (600).to_bytes(4, "big")
    info_body[152:161] = b"LAME3.99r"
    info = _tagged(
        tmp_path / "info.mp3", HEADER + bytes(info_body) + mpeg_frames(layer=3, frames=600)
    )

    for path in (crc, info):
        assert ua.sniff_unreadable(path) == ua.SniffResult(
            "audio_all_zero", "zero_frames", frames=True
        )


def test_files_with_sound_in_them_are_not_all_zeros(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 40 % of the song decodes, then zeros: mostly undecodable, as before.
    partly = _zero_filled(tmp_path / "partly.mp3", audio=2400)
    assert ua.filled_with(partly) is None
    mostly = ua.classify_failure(partly, duration_seconds=156.7, decoder=_short_decode(62.7))
    assert (mostly.kind, mostly.decoded_share) == ("mostly_undecodable", 0.4)
    # A short clip that is all sound (fpcalc needs 3 s or more), and a whole song.
    clip = _tagged(tmp_path / "clip.mp3", _audio_frames(100))
    assert ua.filled_with(clip) is None
    song = _tagged(tmp_path / "song.mp3", _audio_frames(SONG_FRAMES))
    payload = song.read_bytes()
    reads: list[int] = []

    class ObservedAudio(BytesIO):
        def read(self, size: int = -1) -> bytes:
            reads.append(size)
            return super().read(size)

    with monkeypatch.context() as inspect_reads:
        inspect_reads.setattr(Path, "open", lambda _path, _mode: ObservedAudio(payload))
        assert ua.filled_with(song) is None
    assert reads == [10, 3, 32, 1, ua._WINDOW]
    damaged = ua.classify_failure(song, duration_seconds=156.7, decoder=_short_decode(150.0))
    assert damaged.kind == "damaged_frames"
    # A file that cannot be read stays damaged_frames.
    assert ua.classify_failure(tmp_path / "gone.mp3", duration_seconds=10).kind == (
        "damaged_frames"
    )
