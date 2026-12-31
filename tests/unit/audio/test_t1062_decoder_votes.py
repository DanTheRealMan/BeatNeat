"""Only bounded decoded samples qualify for a tempo, key or mood estimate."""

from __future__ import annotations

from pathlib import Path
from threading import Event, get_ident

import pytest
from tests.unit.audio.test_tempo_signal import _chord, _decoder, _windowed_decoder

from beatneat.audio import mood_signal, tempo_signal
from beatneat.audio.lossless_codec import CompletedRun

RATE = tempo_signal.SAMPLE_RATE
ONE = CompletedRun(0, "one bad spot\n")
CLEAN = CompletedRun(0, "")


@pytest.mark.parametrize("cancel", [False, True])
def test_one_vote_can_overlap_the_next_seek_but_never_outlive_the_track(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    pytest.importorskip("numpy")
    track = tmp_path / "sample.mp3"
    windows = [_chord((48, 60, 64, 67), 15), _chord((48, 60, 64, 67), 15), bytes(30 * RATE)]
    scheduled = Event()
    read_two = Event()
    finished = Event()
    caller = get_ident()
    analyse = tempo_signal._analyse_pcm
    reads = 0

    def wait_for_next_seek(pcm, *, key_seconds, is_cancelled):
        if not scheduled.is_set():
            scheduled.set()
            assert read_two.wait(2), "First vote must not block the second seek"
            if cancel:
                for _ in range(200):
                    if is_cancelled():
                        break
                    finished.wait(0.01)
                assert is_cancelled(), "Decoder cancellation must reach the pending vote"
            finished.set()
        return analyse(pcm, key_seconds=key_seconds, is_cancelled=is_cancelled)

    def decode(command, *, on_stdout, **kwargs):
        nonlocal reads
        assert get_ident() == caller
        reads += 1
        if reads == 2:
            assert scheduled.wait(2)
            read_two.set()
            if cancel:
                return CompletedRun(1, "", cancelled=True)
        if reads == 3:
            assert finished.is_set(), "There can be only one waiting window"
        on_stdout(windows[reads - 1])
        return CLEAN

    monkeypatch.setattr(tempo_signal, "_analyse_pcm", wait_for_next_seek)
    result = tempo_signal.analyse_file(
        track, ffmpeg="fixture-ffmpeg", duration_seconds=180.0, runner=decode
    )
    assert finished.is_set()
    if cancel:
        assert result.status == "cancelled" and reads == 2 and not result.pcm_sha256
    else:
        from hashlib import sha256

        assert reads == 3 and result.initial_key == "C major"
        assert result.pcm_sha256 == tuple(sha256(data).hexdigest() for data in windows)


@pytest.mark.parametrize("seconds", [8, 15])
@pytest.mark.parametrize("missing", [0, 1])
def test_nine_tenths_of_the_actual_window_is_enough(
    tmp_path: Path, seconds: int, missing: int
) -> None:
    pytest.importorskip("numpy")
    asked = RATE * seconds
    received = (asked * 9 + 9) // 10 - missing
    song = _chord((48, 60, 64, 67), seconds)
    result = tempo_signal.analyse_file(
        tmp_path / "sample.mp3",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=seconds,
        runner=_decoder(song[: 2 * received], ONE),
    )
    # One window under 10 seconds is too short for a key (0.9.10), though its sound was read.
    short = seconds < 10
    read = "insufficient_signal" if short else "measured"
    assert result.status == ("decode_failed" if missing else read)
    assert result.initial_key == (None if missing or short else "C major")
    (place,) = result.decoder_windows
    assert place.error_lines == 1 and place.sample_share == pytest.approx(received / asked)
    assert place.requested_samples == asked and place.received_samples == received
    if not missing:
        assert "decoder skipped a faulty spot" in result.decoder_note.lower()


def test_only_accepted_windows_vote_and_the_song_error_budget_still_applies(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    song = _chord((48, 60, 64, 67), 15)
    bad = CompletedRun(1, "error\n\nerror\n")

    def measure(outcomes):
        return tempo_signal.analyse_file(
            tmp_path / "sample.mp3",
            ffmpeg="synthetic-ffmpeg",
            duration_seconds=45,
            runner=_windowed_decoder([(song, r) for r in outcomes], []),
        )

    two = measure([ONE, bad, CLEAN])
    assert two.initial_key == "C major" and two.key_agreements == two.windows_read == 2
    assert [place.error_lines for place in two.decoder_windows] == [1, 2, 0]
    assert two.windows_failed == 1
    assert measure([ONE, ONE, ONE]).windows_read == 3
    assert measure([ONE, bad, ONE]).status == "decode_failed"


@pytest.mark.parametrize("received", [8.999, 9.0, 9.5, 10.5])
def test_mood_needs_nine_seconds_and_preserves_the_original_share(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, received: float
) -> None:
    size = mood_signal.SAMPLE_RATE * 4
    source = b"\x00\x00\x80\x3f" * round(received * mood_signal.SAMPLE_RATE)

    def decode(command, *, on_stdout, **kwargs):
        assert "-xerror" not in command and command[command.index("-t") + 1] == "10.5"
        on_stdout(source)
        return ONE

    monkeypatch.setattr(mood_signal, "run_streaming", decode)
    evidence = []
    pcm = mood_signal.decode_window(
        tmp_path / "mood.mp3",
        ffmpeg="synthetic-ffmpeg",
        start=10,
        duration=30,
        evidence=evidence,
    )
    assert pcm == (source[: 10 * size].ljust(10 * size, b"\x00") if received >= 9 else None)
    (place,) = evidence
    assert place.error_lines == 1
    assert place.sample_share == pytest.approx(min(received / 10, 1), abs=0.00001)


def test_a_timeout_with_output_is_never_a_success_or_a_stable_failure(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    result = tempo_signal.analyse_file(
        tmp_path / "sample.mp3",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=15,
        runner=_decoder(bytes(2 * RATE * 15), CompletedRun(1, "error", timed_out=True)),
    )
    assert result.status == "decode_failed"
    assert result.decoder_windows[0].timed_out


def test_a_temporary_input_error_cannot_pass_as_a_damaged_frame(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    result = tempo_signal.analyse_file(
        tmp_path / "sample.mp3",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=15,
        runner=_decoder(
            bytes(2 * RATE * 14), CompletedRun(0, "Error during demuxing: Input/output error")
        ),
    )
    assert result.status == "decode_failed"
    assert result.decoder_windows[0].interrupted


def test_interrupted_mp3_retry_is_transient_without_inventing_a_timeout(tmp_path: Path) -> None:
    from tests.unit.audio import riff_fixtures

    pytest.importorskip("numpy")
    path = riff_fixtures.write_riff_mp3(
        tmp_path / "wrapped.mp3", riff_fixtures.synthetic_frames(120), leading_tag=True
    )

    def interrupted(command, **kwargs):
        if command.count("-f") == 2:
            raise OSError
        return ONE

    result = tempo_signal.analyse_file(
        path, ffmpeg="synthetic-ffmpeg", duration_seconds=10, runner=interrupted
    )
    (place,) = result.decoder_windows
    assert place.forced_mp3 and place.interrupted and not place.timed_out and not place.accepted


@pytest.mark.parametrize("leading", [False, True])
def test_only_verified_id3_before_riff_can_force_mp3_once(tmp_path: Path, leading: bool) -> None:
    from tests.unit.audio import riff_fixtures

    pytest.importorskip("numpy")
    path = riff_fixtures.write_riff_mp3(
        tmp_path / "wrapped.mp3", riff_fixtures.synthetic_frames(120), leading_tag=leading
    )
    commands = []
    result = tempo_signal.analyse_file(
        path,
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=10,
        runner=_windowed_decoder([(b"", ONE), (b"", ONE)], commands),
    )
    assert len(commands) == (2 if leading else 1)
    assert result.status == "decode_failed" and result.decoder_windows[0].forced_mp3 is leading
    if leading:
        follow = commands[1]
        index = follow.index("-i")
        start = path.read_bytes().index(riff_fixtures.synthetic_frames(2))
        assert follow[index - 4 : index] == ("-skip_initial_bytes", str(start), "-f", "mp3")
        assert follow[: index - 4] + follow[index:] == commands[0]
    path.write_bytes(b"ID3\x03" + bytes(6) + b"RIFF\x00\x00\x00\x00WAVE")
    commands.clear()
    tempo_signal.analyse_file(
        path,
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=10,
        runner=_windowed_decoder([(b"", ONE)], commands),
    )
    assert len(commands) == 1


def test_too_little_of_one_place_and_no_other_vote_is_a_decoder_failure(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    result = tempo_signal.analyse_file(
        tmp_path / "short decode.mp3",
        ffmpeg="synthetic-ffmpeg",
        duration_seconds=15,
        runner=_decoder(bytes(2 * RATE * 6), CLEAN),
    )
    assert result.status == "decode_failed" and result.decoder_windows[0].sample_share == 0.4


def test_a_longer_opening_judges_the_twelve_second_key_separately(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    song = _chord((48, 60, 64, 67), 45)
    result = tempo_signal.analyse_file(
        tmp_path / "opening.mp3",
        ffmpeg="synthetic-ffmpeg",
        runner=_decoder(song, CompletedRun(0, "one\ntwo")),
    )
    assert result.initial_key is None
    assert result.decoder_windows[0].accepted and not result.decoder_windows[0].key_accepted
    result = tempo_signal.analyse_file(
        tmp_path / "opening.mp3",
        ffmpeg="synthetic-ffmpeg",
        runner=_decoder(song[: 2 * RATE * 12], ONE),
    )
    assert result.initial_key == "C major" and result.bpm is None
    assert not result.decoder_windows[0].accepted and result.decoder_windows[0].key_accepted
