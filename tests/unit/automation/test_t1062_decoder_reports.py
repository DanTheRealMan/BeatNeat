"""Batch checkpoints retain decoder evidence without weakening source checks."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.audio import riff_fixtures

from beatneat.application import measurement_decode
from beatneat.audio import mood_signal
from beatneat.audio.lossless_codec import CompletedRun
from beatneat.automation import mood_batch, tempo_key_batch
from beatneat.db.tempo_key_batch_repository import BatchTrack
from beatneat.domain.mood_measurements import AxisReading, MoodReading


def _track(tmp_path: Path) -> BatchTrack:
    path = riff_fixtures.write_riff_mp3(
        tmp_path / "wrapped.mp3", riff_fixtures.synthetic_frames(120), leading_tag=True
    )
    status = path.stat()
    return BatchTrack(1, path, status.st_size, status.st_mtime_ns, True, 12.0, 1)


def _tempo(track: BatchTrack) -> dict:
    settings = tempo_key_batch._BoundSettings(
        bpm_policy="propose", key_policy="propose", ffmpeg="fixture-ffmpeg"
    )
    result = tempo_key_batch._measure_track(
        track, roots=(track.path.parent,), settings=settings, ffmpeg=settings.ffmpeg
    )
    return json.loads(result.checkpoint(track.ordinal).document)


def _mood(track: BatchTrack) -> dict:
    reading = MoodReading(
        AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
    )
    detector = SimpleNamespace(estimate=lambda pcm: reading)
    return mood_batch._track_mood(
        track, (track.path.parent,), detector, "fixture-ffmpeg", lambda: False
    ).report


@pytest.mark.parametrize("measure", [_tempo, _mood])
@pytest.mark.parametrize("late_lock", [False, True])
def test_a_rejected_forced_reader_cannot_start_a_third_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, measure, late_lock: bool
) -> None:
    pytest.importorskip("numpy")
    track = _track(tmp_path)
    commands = []

    def reject(command, **kwargs):
        commands.append(command)
        return CompletedRun(1, "one\nanother")

    monkeypatch.setattr(tempo_key_batch, "_read_track_tags", lambda _: {})
    monkeypatch.setattr(mood_batch, "current_mood", lambda _: {})
    monkeypatch.setattr(measurement_decode, "_supports_seekable_fd", lambda _: False)
    monkeypatch.setattr(measurement_decode, "run_streaming", reject)
    monkeypatch.setattr(mood_signal, "run_streaming", reject)
    if late_lock:

        def lock_after_read(*_):
            return "file_in_use" if len(commands) >= 2 else None

        monkeypatch.setattr(tempo_key_batch, "file_lock_kind", lock_after_read)
        monkeypatch.setattr(mood_batch, "file_lock_kind", lock_after_read)
    original = track.path.read_bytes()
    report = measure(track)
    assert report["status"] == ("read_failed" if late_lock else "decode_failed")
    if late_lock:
        assert report["failure_kind"] == "file_in_use"
        assert report["reason"] == "Another program has the file open."
    assert len(commands) == 2
    (window,) = report["decoder_windows"]
    assert window["forced_mp3"] and window["first_error_lines"] == window["error_lines"] == 2
    assert window["sample_share"] == 0.0 and not window["accepted"]
    assert track.path.read_bytes() == original


def test_padded_mood_records_the_original_share_and_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = _track(tmp_path)

    def partial(command, *, on_stdout, **kwargs):
        assert command[command.index("-t") + 1] == "10.5"
        on_stdout(bytes(9 * 4 * mood_signal.SAMPLE_RATE))
        return CompletedRun(0, "error")

    monkeypatch.setattr(mood_batch, "current_mood", lambda _: {})
    monkeypatch.setattr(mood_signal, "run_streaming", partial)
    report = _mood(track)
    assert report["status"] == "measured"
    assert "decoder skipped a faulty spot" in report["decoder_note"]
    (window,) = report["decoder_windows"]
    assert window["sample_share"] == 0.9 and window["error_lines"] == 1
