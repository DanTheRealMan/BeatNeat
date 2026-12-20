"""0.7.47: the one-track playback engine, through a fake backend (no audio is played)."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

import beatneat.audio.playback as playback_module
from beatneat.audio.lossless_codec import CompletedRun
from beatneat.audio.playback import (
    MAX_DECODED_SECONDS,
    BackendSnapshot,
    PlaybackEngine,
    PlaybackError,
    PlaybackRequest,
    PlaybackUnavailable,
    audio_file_problem,
    ffmpeg_decode_window,
    resolve_window,
)


class FakeBackend:
    """Loads instantly, plays at whatever position the test sets; records every call."""

    name = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.media: Path | None = None
        self.state = "idle"
        self.position = 0.0
        self.duration: float | None = 240.0
        self.error: str | None = None
        self.closed = False
        self.lock = threading.Lock()

    def load(self, media: Path) -> None:
        with self.lock:
            self.calls.append(("load", media))
            self.media = media
            self.state = "ready" if self.error is None else "error"
            self.position = 0.0

    def seek(self, seconds: float) -> None:
        with self.lock:
            self.calls.append(("seek", seconds))
            self.position = seconds

    def play(self) -> None:
        with self.lock:
            self.calls.append(("play", None))
            self.state = "playing"

    def pause(self) -> None:
        with self.lock:
            self.calls.append(("pause", None))
            self.state = "paused"

    def unload(self) -> None:
        with self.lock:
            self.calls.append(("unload", None))
            self.media = None
            self.state = "idle"

    def pump(self) -> None:
        return None

    def snapshot(self) -> BackendSnapshot:
        with self.lock:
            if self.error is not None and self.media is not None:
                return BackendSnapshot("error", self.position, self.duration, self.error)
            return BackendSnapshot(
                self.state,  # type: ignore[arg-type]
                self.position,
                self.duration,
            )

    def close(self) -> None:
        self.closed = True

    def set_position(self, seconds: float) -> None:
        with self.lock:
            self.position = seconds

    def kinds(self) -> list[str]:
        with self.lock:
            return [kind for kind, _ in self.calls]


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


def _media(tmp_path: Path, name: str) -> Path:
    path = tmp_path / "Music" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"audio")
    return path


def _engine(
    tmp_path: Path,
    backend: FakeBackend,
    *,
    decoder: Callable[..., None] | None = None,
    which: Callable[[str], str | None] = lambda name: r"C:\ffmpeg\ffmpeg.exe",
    duration: float | None = 300.0,
) -> PlaybackEngine:
    def fake_decoder(
        ffmpeg: str,
        source: Path,
        target: Path,
        start: float,
        length: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        target.write_bytes(b"RIFF" + b"\0" * 100)

    return PlaybackEngine(
        temp_root=tmp_path / "cache" / "temp" / "playback",
        backend_factory=lambda: backend,
        decoder=decoder or fake_decoder,
        which=which,
        duration_probe=lambda path: duration,
        backend_name="fake",
    )


def test_a_native_track_plays_and_reports_its_status(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend)
    track = _media(tmp_path, "a.mp3")
    try:
        status = engine.play(
            PlaybackRequest(path=track, rating_key="123", title="Song", artist="Band")
        )
        assert status["state"] == "playing"
        assert status["player"] == "builtin" and status["backend"] == "fake"
        assert status["path"] == str(track) and status["rating_key"] == "123"
        assert status["title"] == "Song" and status["decoded_with_ffmpeg"] is False
        assert backend.calls[0] == ("load", track)
        assert "seek" not in backend.kinds()  # from the start
        backend.set_position(42.5)
        wait_for(lambda: engine.status()["position_seconds"] == 42.5)
        assert engine.status()["duration_seconds"] == 240.0
    finally:
        engine.close()
    assert backend.closed


def test_a_preview_starts_one_third_in_and_stops_at_its_end(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend)
    try:
        status = engine.play(PlaybackRequest(path=_media(tmp_path, "a.flac"), preview_seconds=30))
        assert ("seek", 80.0) in backend.calls  # 240 s / 3
        assert status["start_seconds"] == 80.0 and status["ends_at_seconds"] == 110.0
        backend.set_position(109.99)
        wait_for(lambda: engine.status()["state"] == "finished")
        assert backend.kinds()[-1] == "unload"
    finally:
        engine.close()


def test_an_explicit_start_and_a_start_past_the_end(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend)
    try:
        engine.play(PlaybackRequest(path=_media(tmp_path, "a.m4a"), start_seconds=12))
        assert ("seek", 12.0) in backend.calls
        with pytest.raises(PlaybackError, match="beyond the end"):
            engine.play(PlaybackRequest(path=_media(tmp_path, "b.m4a"), start_seconds=999))
        with pytest.raises(PlaybackError, match="preview_seconds"):
            engine.play(PlaybackRequest(path=_media(tmp_path, "b.m4a"), preview_seconds=601))
        with pytest.raises(PlaybackError, match="start_seconds"):
            engine.play(PlaybackRequest(path=_media(tmp_path, "b.m4a"), start_seconds=-1))
    finally:
        engine.close()


def test_stop_pause_resume_and_one_track_at_a_time(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend)
    first, second = _media(tmp_path, "a.mp3"), _media(tmp_path, "b.mp3")
    try:
        with pytest.raises(PlaybackError, match="Nothing to pause"):
            engine.pause()
        engine.play(PlaybackRequest(path=first))
        assert engine.pause()["state"] == "paused"
        with pytest.raises(PlaybackError, match="Nothing to pause"):
            engine.pause()
        assert engine.resume()["state"] == "playing"
        status = engine.play(PlaybackRequest(path=second))
        assert status["path"] == str(second) and status["state"] == "playing"
        loads = [value for kind, value in backend.calls if kind == "load"]
        assert loads == [first, second]
        assert backend.kinds().count("unload") >= 1
        assert engine.stop()["state"] == "stopped"
        assert engine.status()["message"] == "Stopped."
    finally:
        engine.close()


def test_ape_is_decoded_to_a_temporary_wav_that_is_deleted_after_playback(
    tmp_path: Path,
) -> None:
    backend = FakeBackend()
    seen: list[tuple[str, Path, Path, float, float]] = []

    def decoder(
        ffmpeg: str,
        source: Path,
        target: Path,
        start: float,
        length: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        seen.append((ffmpeg, source, target, start, length))
        target.write_bytes(b"RIFF" + b"\0" * 100)

    engine = _engine(tmp_path, backend, decoder=decoder, duration=300.0)
    source = _media(tmp_path, "album.ape")
    temp_root = tmp_path / "cache" / "temp" / "playback"
    try:
        status = engine.play(
            PlaybackRequest(path=source, preview_seconds=20, ffmpeg_executable="ffmpeg")
        )
        ((ffmpeg, decoded_source, target, start, length),) = seen
        assert ffmpeg == r"C:\ffmpeg\ffmpeg.exe" and decoded_source == source
        assert (start, length) == (100.0, 20.0)
        assert target.parent.parent == temp_root and target.suffix == ".wav"
        assert target.parent != source.parent  # never next to the media
        assert backend.calls[0] == ("load", target)
        assert "seek" not in backend.kinds()  # the WAV already starts at the window
        assert status["decoded_with_ffmpeg"] is True and status["start_seconds"] == 100.0
        backend.set_position(5.0)
        wait_for(lambda: engine.status()["position_seconds"] == 105.0)
        engine.stop()
        wait_for(lambda: not target.exists())
        assert sorted(source.parent.iterdir()) == [source]
    finally:
        engine.close()
    assert not any(temp_root.rglob("*.wav"))


def test_a_long_non_native_track_is_decoded_for_at_most_fifteen_minutes(tmp_path: Path) -> None:
    backend = FakeBackend()
    lengths: list[float] = []

    def decoder(
        ffmpeg: str,
        source: Path,
        target: Path,
        start: float,
        length: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        lengths.append(length)
        target.write_bytes(b"RIFF" + b"\0" * 100)

    engine = _engine(tmp_path, backend, decoder=decoder, duration=3_600.0)
    try:
        status = engine.play(PlaybackRequest(path=_media(tmp_path, "live.ape")))
        assert lengths == [MAX_DECODED_SECONDS]
        assert status["decoded_until_seconds"] == MAX_DECODED_SECONDS
    finally:
        engine.close()


def test_a_missing_ffmpeg_or_a_failed_decode_leaves_nothing_behind(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend, which=lambda name: None)
    try:
        with pytest.raises(PlaybackError, match="play the file in your default app"):
            engine.play(PlaybackRequest(path=_media(tmp_path, "a.ape")))
    finally:
        engine.close()

    def failing(
        ffmpeg: str,
        source: Path,
        target: Path,
        start: float,
        length: float,
        is_cancelled: Callable[[], bool],
    ) -> None:
        target.write_bytes(b"partial")
        raise PlaybackError("ffmpeg could not decode the track (exit code 1).")

    broken = _engine(tmp_path, FakeBackend(), decoder=failing)
    try:
        with pytest.raises(PlaybackError, match="could not decode"):
            broken.play(PlaybackRequest(path=_media(tmp_path, "b.ape")))
    finally:
        broken.close()
    assert not any((tmp_path / "cache").rglob("*.wav"))


def test_an_unavailable_player_or_an_unplayable_file_is_reported(tmp_path: Path) -> None:
    def unavailable() -> FakeBackend:
        raise PlaybackUnavailable("This PC has no audio output device; use player=default_app.")

    engine = PlaybackEngine(
        temp_root=tmp_path / "temp", backend_factory=unavailable, duration_probe=lambda p: None
    )
    try:
        with pytest.raises(PlaybackError, match="no audio output device"):
            engine.play(PlaybackRequest(path=_media(tmp_path, "a.mp3")))
        assert engine.status()["state"] == "error"
    finally:
        engine.close()

    backend = FakeBackend()
    backend.error = "Unsupported codec"
    failing = _engine(tmp_path, backend)
    try:
        with pytest.raises(PlaybackError, match="Unsupported codec"):
            failing.play(PlaybackRequest(path=_media(tmp_path, "c.mp3")))
    finally:
        failing.close()


def test_close_stops_playback_and_refuses_new_tracks(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend)
    engine.play(PlaybackRequest(path=_media(tmp_path, "a.mp3")))
    engine.close()
    engine.close()  # idempotent
    assert backend.closed and engine.closed
    assert engine.status()["state"] == "stopped"
    with pytest.raises(PlaybackError, match="shutting down"):
        engine.play(PlaybackRequest(path=_media(tmp_path, "a.mp3")))


def test_external_opens_are_reported_and_wait_until_settled(tmp_path: Path) -> None:
    backend = FakeBackend()
    engine = _engine(tmp_path, backend)
    track = _media(tmp_path, "a.mp3")
    try:
        engine.note_external_open(track)
        assert engine.status()["last_external_open"]["path"] == str(track)
        engine.play(PlaybackRequest(path=track, preview_seconds=5))
        assert engine.wait_until_settled(0.1)["state"] == "playing"
        backend.set_position(1_000.0)
        assert engine.wait_until_settled(5.0)["state"] == "finished"
    finally:
        engine.close()


def test_stale_temporary_files_of_a_crashed_process_are_swept(tmp_path: Path) -> None:
    temp_root = tmp_path / "cache" / "temp" / "playback"
    stale = temp_root / "999-deadbeef"
    fresh = temp_root / "998-cafebabe"
    for directory in (stale, fresh):
        directory.mkdir(parents=True)
        (directory / "x.wav").write_bytes(b"RIFF")
    old = time.time() - 7 * 3600
    os.utime(stale / "x.wav", (old, old))
    engine = _engine(tmp_path, FakeBackend())
    try:
        engine.play(PlaybackRequest(path=_media(tmp_path, "a.ape")))
    finally:
        engine.close()
    assert not stale.exists()
    assert (fresh / "x.wav").exists()


def test_resolve_window_rules() -> None:
    assert resolve_window(300.0, None, None) == (0.0, None)
    assert resolve_window(300.0, None, 30.0) == (100.0, 130.0)
    assert resolve_window(40.0, None, 30.0) == (10.0, 40.0)
    assert resolve_window(20.0, None, 30.0) == (0.0, 20.0)
    assert resolve_window(None, None, 30.0) == (0.0, 30.0)
    assert resolve_window(300.0, 290.0, 30.0) == (290.0, 300.0)
    assert resolve_window(None, 15.0, None) == (15.0, None)


def test_ffmpeg_decode_window_runs_a_bounded_argument_list(tmp_path: Path) -> None:
    target = tmp_path / "out.wav"
    commands: list[list[str]] = []

    def runner(
        command: list[str],
        *,
        timeout: float,
        on_stdout: object,
        is_cancelled: Callable[[], bool] | None,
    ) -> CompletedRun:
        commands.append(list(command))
        target.write_bytes(b"RIFF" + b"\0" * 100)
        return CompletedRun(returncode=0, stderr="")

    source = tmp_path / "a b.ape"
    ffmpeg_decode_window("ffmpeg.exe", source, target, 61.5, 30.0, lambda: False, runner=runner)
    (command,) = commands
    assert command[0] == "ffmpeg.exe" and "-n" in command and "-nostdin" in command
    assert command[command.index("-ss") + 1] == "61.500"
    assert command[command.index("-t") + 1] == "30.000"
    assert command[command.index("-i") + 1] == str(source)
    assert command[command.index("-c:a") + 1] == "pcm_s16le"
    assert command[-1] == str(target)

    def failing(command: list[str], **_: object) -> CompletedRun:
        return CompletedRun(returncode=1, stderr="Invalid data found")

    with pytest.raises(PlaybackError, match="Invalid data found"):
        ffmpeg_decode_window(
            "ffmpeg", source, tmp_path / "f.wav", 0, 1, lambda: False, runner=failing
        )  # type: ignore[arg-type]

    def slow(command: list[str], **_: object) -> CompletedRun:
        return CompletedRun(returncode=-9, stderr="", timed_out=True)

    with pytest.raises(PlaybackError, match="in time"):
        ffmpeg_decode_window("ffmpeg", source, tmp_path / "s.wav", 0, 1, lambda: False, runner=slow)  # type: ignore[arg-type]

    def empty(command: list[str], **_: object) -> CompletedRun:
        return CompletedRun(returncode=0, stderr="")

    with pytest.raises(PlaybackError, match="no audio"):
        ffmpeg_decode_window(
            "ffmpeg", source, tmp_path / "e.wav", 0, 1, lambda: False, runner=empty
        )  # type: ignore[arg-type]

    def cancelled(command: list[str], **_: object) -> CompletedRun:
        return CompletedRun(returncode=-9, stderr="", cancelled=True)

    ffmpeg_decode_window("ffmpeg", source, tmp_path / "c.wav", 0, 1, lambda: True, runner=cancelled)  # type: ignore[arg-type]


def test_audio_file_problem_matches_the_desktop_checks(tmp_path: Path) -> None:
    track = _media(tmp_path, "a.mp3")
    assert audio_file_problem(track) is None
    assert "supported" in (audio_file_problem(tmp_path / "notes.txt") or "")
    assert "no longer available" in (audio_file_problem(tmp_path / "missing.mp3") or "")
    folder = tmp_path / "folder.mp3"
    folder.mkdir()
    assert "regular audio file" in (audio_file_problem(folder) or "")
    link = tmp_path / "link.mp3"
    try:
        link.symlink_to(track)
    except OSError:
        pytest.skip("Creating a symbolic link needs Developer Mode or elevation here.")
    assert "regular audio file" in (audio_file_problem(link) or "")


def test_exit_cleanup_is_registered_after_the_backend_imports_qt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PySide6 registers its exit cleanup on import; ours must run first (registered later)."""

    order: list[str] = []
    backend = FakeBackend()

    def factory() -> FakeBackend:
        order.append("backend")
        return backend

    monkeypatch.setattr(playback_module.atexit, "register", lambda _fn: order.append("atexit"))
    engine = PlaybackEngine(
        temp_root=tmp_path / "temp", backend_factory=factory, duration_probe=lambda p: None
    )
    try:
        engine.play(PlaybackRequest(path=_media(tmp_path, "a.mp3")))
    finally:
        engine.close()
    assert order.index("backend") < len(order) - 1 and order[-1] == "atexit"


def test_close_shared_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playback_module, "_SHARED", None)
    playback_module.close_shared_engine()  # nothing created: nothing to do
    engine = playback_module.shared_engine(tmp_path / "temp")
    assert playback_module.shared_engine(tmp_path / "other") is engine
    playback_module.close_shared_engine()
    assert engine.closed
    assert playback_module.shared_engine(tmp_path / "temp") is not engine
