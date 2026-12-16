"""A decoder retry must measure the RIFF audio, never an unrelated chunk."""

from __future__ import annotations

import struct
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest
from tests.unit.audio import riff_fixtures as riff
from tests.unit.audio.test_tempo_signal import _chord

from beatneat.application.measurement_decode import measurement_runner
from beatneat.application.source_revision import source_revision
from beatneat.audio import mood_signal, tempo_signal
from beatneat.audio.riff_mp3 import inspect_riff_mp3


def _mp3(notes: tuple[int, ...]) -> bytes:
    assert riff.FFMPEG is not None
    return subprocess.run(
        [
            riff.FFMPEG,
            "-nostdin",
            "-v",
            "error",
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            str(tempo_signal.SAMPLE_RATE),
            "-i",
            "pipe:0",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            "-write_xing",
            "0",
            "-id3v2_version",
            "0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=_chord(notes, 18),
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


@pytest.fixture(scope="module")
def songs() -> tuple[bytes, bytes]:
    pytest.importorskip("numpy")
    if not riff.has_lame():
        pytest.skip("These synthetic MP3s need FFmpeg with libmp3lame.")
    return _mp3((45, 57, 60, 64)), _mp3((48, 60, 64, 67))


def _wrap(data: bytes, other: bytes = b"") -> bytes:
    header = b"WAVE" + riff.chunk(b"fmt ", riff.mp3_wave_format())
    junk = riff.chunk(b"JUNK", other) if other else b""
    body = header + junk + riff.chunk(b"data", data)
    return riff.tag_bytes() + b"RIFF" + struct.pack("<I", len(body)) + body


def _tempo(path: Path) -> tempo_signal.TempoKeyMeasurement:
    assert riff.FFMPEG is not None
    with measurement_runner(path, ffmpeg=riff.FFMPEG, expected=source_revision(path)) as runner:
        return tempo_signal.analyse_file(
            path, ffmpeg=riff.FFMPEG, duration_seconds=18, runner=runner
        )


@pytest.mark.parametrize("damaged", [False, True], ids=["real-data", "empty-data"])
def test_mp3_retry_cannot_vote_from_a_riff_junk_chunk(
    tmp_path: Path, songs: tuple[bytes, bytes], damaged: bool
) -> None:
    audio, unrelated = songs
    path = tmp_path / "track.mp3"
    path.write_bytes(b"padding" * 120 + audio)
    good = _tempo(path)
    assert good.initial_key == "A minor"
    path.write_bytes(_wrap(audio))
    assert _tempo(path).pcm_sha256 == good.pcm_sha256
    path.write_bytes(unrelated)
    other = _tempo(path)
    assert other.initial_key == "C major"

    content = _wrap(bytes(len(audio)) if damaged else audio, unrelated)
    path.write_bytes(content)
    if not damaged:
        layout = inspect_riff_mp3(path)
        assert layout is not None and layout.frames == layout.data_chunk
        assert content[layout.frames.offset : layout.frames.end] == audio
    result = _tempo(path)
    assert path.read_bytes() == content
    assert result.pcm_sha256 != other.pcm_sha256, result
    if damaged:
        assert result.status == "decode_failed"
    else:
        assert result.status == "decode_failed" or result.initial_key == good.initial_key


def test_mood_retry_cannot_measure_a_riff_junk_chunk(
    tmp_path: Path, songs: tuple[bytes, bytes]
) -> None:
    audio, unrelated = songs
    path = tmp_path / "track.mp3"

    def read(content: bytes) -> str | None:
        assert riff.FFMPEG is not None
        path.write_bytes(content)
        pcm = mood_signal.decode_window(path, ffmpeg=riff.FFMPEG, start=4.0, duration=18)
        return sha256(pcm).hexdigest() if pcm is not None else None

    good = read(_wrap(audio))
    other = read(_wrap(unrelated))
    assert good is not None and other is not None and good != other
    result = read(_wrap(audio, unrelated))
    assert result != other
    assert result is None or result == good


def test_mp3_retry_uses_only_the_declared_stream_at_every_seek(
    tmp_path: Path, songs: tuple[bytes, bytes]
) -> None:
    audio, unrelated = songs
    assert riff.FFMPEG is not None
    path = tmp_path / "places.mp3"
    # Enough unrelated audio for the second and third seeks as well as the first.
    path.write_bytes(_wrap(audio * 3, unrelated * 3))
    with measurement_runner(path, ffmpeg=riff.FFMPEG, expected=source_revision(path)) as runner:
        result = tempo_signal.analyse_file(
            path, ffmpeg=riff.FFMPEG, duration_seconds=54, runner=runner
        )
    assert result.initial_key == "A minor" and result.key_agreements == 3

    # Too little real audio for the request. The raw reader must not finish on a trailer.
    path.write_bytes(_wrap(audio[: 417 * 12]) + unrelated)
    assert _tempo(path).status == "decode_failed"
