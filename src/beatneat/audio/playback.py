"""Play one library track at a time on this PC (0.7.47).

``library.play`` (API, MCP, CLI and the desktop's Play buttons) hands a validated file to the one
:class:`PlaybackEngine` of the process. The engine owns a single daemon worker thread; every
player call happens on that thread, so callers on any thread (API request threads, the MCP event
loop, the Qt GUI thread) only queue commands and read a status snapshot.

Backend choice. The built-in player is Qt Multimedia (``QMediaPlayer`` with a ``QAudioOutput``):
PySide6 is already a dependency and its wheels ship Qt's FFmpeg media backend, so nothing new is
installed. It runs headless: when no Qt application exists (the API or MCP server) the worker
thread creates a ``QCoreApplication`` and pumps its own ``QEventLoop``; in the desktop it pumps an
event loop of its own thread beside the GUI's. Measured on a development PC (PySide6 6.11.1):
MP3, M4A/MP4, FLAC, Ogg Vorbis, WMA and MP2 play natively; APE loads (its duration is
read) but never advances, because Qt's bundled FFmpeg has no Monkey's Audio decoder. Formats
outside :data:`QT_NATIVE_SUFFIXES` are therefore decoded first by the external ``ffmpeg`` the
tool already uses for lossless conversion (the ``ffmpeg_executable`` setting) into a temporary WAV
file under the application's temp folder (``<cache>/temp/playback/<pid>-<id>/``), never next to
the media; the file is deleted when its track stops, finishes or is replaced, and leftovers of a
crashed process are removed after six hours. A decoded track covers at most
:data:`MAX_DECODED_SECONDS` unless a preview window is asked for.

ffplay was the alternative: it plays everything ffmpeg decodes, but it is not part of every ffmpeg
distribution, cannot pause, and reports no position; Qt gives pause, resume, position and duration
in the same process with no extra executable.

Nothing here writes media or the database.
"""

from __future__ import annotations

import atexit
import os
import queue
import shutil
import stat
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal, Protocol
from uuid import uuid4

from beatneat.audio.formats import SUPPORTED_MEDIA_LABEL
from beatneat.audio.lossless_codec import StreamingRunner, run_streaming
from beatneat.audio.media import is_supported_media_path
from beatneat.audio.sound_switch import ComparisonOutput
from beatneat.filesystem.executables import find_executable

# Containers Qt Multimedia's bundled FFmpeg decodes (verified with PySide6 6.11.1; WAV is the decode
# target). Everything else in the library (APE) goes through the external ffmpeg first.
QT_NATIVE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".mp3", ".m4a", ".mp4", ".flac", ".ogg", ".wma", ".mp2", ".wav"}
)
MAX_PREVIEW_SECONDS: Final = 600.0
MAX_START_SECONDS: Final = 24 * 3600.0
MAX_DECODED_SECONDS: Final = 900.0
DEFAULT_WAIT_SECONDS: Final = 10.0
LOAD_TIMEOUT_SECONDS: Final = 20.0
DECODE_TIMEOUT_SECONDS: Final = 180.0
STALE_TEMP_SECONDS: Final = 6 * 3600.0
_TICK_SECONDS: Final = 0.05
_IDLE_RETRY_SECONDS: Final = 0.5
_REPLY_SECONDS: Final = 3.0
_END_TOLERANCE_SECONDS: Final = 0.05
# After a move the backend may still report the old place for a moment.
_MOVE_SECONDS: Final = 1.0

type PlaybackState = Literal["idle", "loading", "playing", "paused", "stopped", "finished", "error"]
type BackendState = Literal["idle", "loading", "ready", "playing", "paused", "ended", "error"]
_ACTIVE: Final[frozenset[str]] = frozenset({"loading", "playing", "paused"})


class PlaybackError(ValueError):
    """A playback request was refused, or the player could not start it."""


class PlaybackUnavailable(PlaybackError):
    """The built-in player cannot run in this process (no Qt Multimedia or no audio device)."""


def audio_file_problem(path: Path) -> str | None:
    """Why ``path`` is not a current regular supported audio file, or ``None``.

    The desktop's Play actions and ``library.play`` share these checks (and messages): a
    supported extension, an existing path, not a symbolic link, a regular file.
    """

    if not is_supported_media_path(path):
        return f"Playback requires a supported {SUPPORTED_MEDIA_LABEL} file."
    try:
        identity = path.lstat()
    except OSError:
        return "The selected file is no longer available. Rescan the library."
    if stat.S_ISLNK(identity.st_mode) or not stat.S_ISREG(identity.st_mode):
        return "Playback requires a current regular audio file."
    return None


def validate_window(start_seconds: float | None, preview_seconds: float | None) -> None:
    """Refuse a negative, non-finite or oversized start or preview length."""

    if start_seconds is not None and not 0.0 <= float(start_seconds) <= MAX_START_SECONDS:
        raise PlaybackError("start_seconds must be between 0 and 86,400.")
    if preview_seconds is not None and not 1.0 <= float(preview_seconds) <= MAX_PREVIEW_SECONDS:
        raise PlaybackError("preview_seconds must be between 1 and 600.")


def resolve_window(
    duration: float | None, start_seconds: float | None, preview_seconds: float | None
) -> tuple[float, float | None]:
    """The track position to start at and to stop at (``None``: the end of the track).

    A preview without a start begins about one third into the track, early enough that the whole
    preview fits; without a preview the track plays from the start (or ``start_seconds``) to its
    end.
    """

    validate_window(start_seconds, preview_seconds)
    known = duration if duration is not None and duration > 0 else None
    if start_seconds is not None:
        start = float(start_seconds)
        if known is not None and start >= known:
            raise PlaybackError(
                f"start_seconds ({start:g}) is beyond the end of the track ({known:.1f} s)."
            )
    elif preview_seconds is not None and known is not None:
        start = float(int(min(known / 3.0, max(0.0, known - float(preview_seconds)))))
    else:
        start = 0.0
    if preview_seconds is None:
        return start, None
    end = start + float(preview_seconds)
    return start, (min(end, known) if known is not None else end)


def probe_duration(path: Path) -> float | None:
    """The track length from its headers (Mutagen; read-only), or ``None``."""

    try:
        import mutagen

        media = mutagen.File(path)
    except Exception:
        return None
    length = getattr(getattr(media, "info", None), "length", None)
    return float(length) if isinstance(length, (int, float)) and length > 0 else None


def ffmpeg_decode_window(
    ffmpeg: str,
    source: Path,
    target: Path,
    start_seconds: float,
    length_seconds: float,
    is_cancelled: Callable[[], bool],
    *,
    runner: StreamingRunner = run_streaming,
) -> None:
    """Decode ``length_seconds`` of ``source`` from ``start_seconds`` to a new 16-bit WAV file.

    An argument list (no shell), no stdin, never overwrites (``-n``), first audio stream only,
    no tags; bounded in time and cancellable. ``target`` must not exist.
    """

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-n",
        "-v",
        "error",
        "-ss",
        f"{max(0.0, start_seconds):.3f}",
        "-t",
        f"{max(0.001, length_seconds):.3f}",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(target),
    ]
    completed = runner(
        command, timeout=DECODE_TIMEOUT_SECONDS, on_stdout=None, is_cancelled=is_cancelled
    )
    if completed.cancelled:
        return
    if completed.timed_out:
        raise PlaybackError("ffmpeg did not finish decoding the track in time.")
    if completed.returncode != 0:
        detail = " ".join(completed.stderr.split())[:300]
        raise PlaybackError(
            f"ffmpeg could not decode the track (exit code {completed.returncode})"
            + (f": {detail}" if detail else ".")
        )
    try:
        size = target.stat().st_size
    except OSError:
        size = 0
    if size <= 44:
        raise PlaybackError("ffmpeg produced no audio for the requested window.")


@dataclass(frozen=True, slots=True)
class PlaybackRequest:
    """One validated file to play; the descriptive fields are only reported back in the status."""

    path: Path
    start_seconds: float | None = None
    preview_seconds: float | None = None
    duration_seconds: float | None = None
    rating_key: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    ffmpeg_executable: str = "ffmpeg"
    # Only for the aligned, temporary PCM stretches of the Sound workshop.
    comparison: bool = False
    # 0.9.10: whether the person asked for something else since.
    cancelled: Callable[[], bool] | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class BackendSnapshot:
    """What the backend reports on one tick (positions in the media file, in seconds)."""

    state: BackendState
    position_seconds: float = 0.0
    duration_seconds: float | None = None
    error: str | None = None


class PlayerBackend(Protocol):
    """The engine's player; every method is called on the engine's worker thread only."""

    name: str

    def load(self, media: Path) -> None: ...

    def seek(self, seconds: float) -> None: ...

    def play(self) -> None: ...

    def pause(self) -> None: ...

    def unload(self) -> None: ...

    def pump(self) -> None: ...

    def snapshot(self) -> BackendSnapshot: ...

    def close(self) -> None: ...


type BackendFactory = Callable[[], PlayerBackend]
type Decoder = Callable[[str, Path, Path, float, float, Callable[[], bool]], None]


class QtMultimediaBackend:
    """``QMediaPlayer`` + ``QAudioOutput`` on the engine's worker thread (Qt's FFmpeg backend).

    Creates a ``QCoreApplication`` on this thread when the process has none (a headless server)
    and pumps a ``QEventLoop`` of its own; ``close`` deletes every Qt object on this thread, so
    the process exits cleanly.
    """

    name = "qt_multimedia"

    def __init__(self) -> None:
        try:
            from PySide6.QtCore import QCoreApplication, QEventLoop, QLoggingCategory
            from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
        except ImportError as exc:  # pragma: no cover - PySide6 is a dependency
            raise PlaybackUnavailable(
                "Qt Multimedia is not available in this installation; use player=default_app."
            ) from exc
        self._owned_app: Any = None
        if QCoreApplication.instance() is None:
            # Headless server: FFmpeg's per-file stream dump would otherwise reach stderr.
            QLoggingCategory.setFilterRules("qt.multimedia*=false")
            self._owned_app = QCoreApplication([])
        self._loop = QEventLoop()
        if QMediaDevices.defaultAudioOutput().isNull():
            self._delete_qt_objects()
            raise PlaybackUnavailable("This PC has no audio output device; use player=default_app.")
        self.comparison: ComparisonOutput | None = None
        self._player = QMediaPlayer()
        self._output = QAudioOutput()
        self._player.setAudioOutput(self._output)
        self._error: str | None = None
        self._player.errorOccurred.connect(self._on_error)
        self._statuses = QMediaPlayer.MediaStatus
        self._states = QMediaPlayer.PlaybackState
        self._flags = QEventLoop.ProcessEventsFlag.AllEvents

    def _on_error(self, _error: object, text: str) -> None:
        self._error = text or "Qt Multimedia could not play the file."

    def load(self, media: Path) -> None:
        from PySide6.QtCore import QUrl

        self._error = None
        self._player.setSource(QUrl.fromLocalFile(str(media)))

    def seek(self, seconds: float) -> None:
        if self.comparison:
            self.comparison.stream.seek(seconds)
            return
        self._player.setPosition(int(seconds * 1000))

    def play(self) -> None:
        if self.comparison:
            self.comparison.play()
            return
        self._player.play()

    def pause(self) -> None:
        if self.comparison:
            self.comparison.pause()
            return
        self._player.pause()

    def unload(self) -> None:
        from PySide6.QtCore import QUrl

        if self.comparison:
            self.comparison.close()
            self.comparison = None
            return
        self._player.stop()
        self._player.setSource(QUrl())
        self._error = None
        self.pump()

    def pump(self) -> None:
        self._loop.processEvents(self._flags, 20)
        if self.comparison:
            self.comparison.pump()

    def snapshot(self) -> BackendSnapshot:
        if self.comparison:
            return self.comparison.snapshot()
        status = self._player.mediaStatus()
        playing = self._player.playbackState()
        duration_ms = self._player.duration()
        duration = duration_ms / 1000.0 if duration_ms > 0 else None
        position = max(0, self._player.position()) / 1000.0
        if self._error is not None or status == self._statuses.InvalidMedia:
            return BackendSnapshot(
                "error", position, duration, self._error or "Qt Multimedia cannot play this file."
            )
        if status == self._statuses.EndOfMedia:
            return BackendSnapshot("ended", position, duration)
        if status == self._statuses.NoMedia:
            return BackendSnapshot("idle", 0.0, None)
        if status == self._statuses.LoadingMedia:
            return BackendSnapshot("loading", position, duration)
        if playing == self._states.PlayingState:
            return BackendSnapshot("playing", position, duration)
        if playing == self._states.PausedState:
            return BackendSnapshot("paused", position, duration)
        return BackendSnapshot("ready", position, duration)

    def close(self) -> None:
        with suppress(Exception):
            self.unload()
        with suppress(Exception):
            player: Any = self._player
            player.setAudioOutput(None)
        self._delete_qt_objects()

    def _delete_qt_objects(self) -> None:
        import shiboken6

        for name in ("_player", "_output"):
            item = getattr(self, name, None)
            if item is not None:
                with suppress(Exception):
                    shiboken6.delete(item)
                setattr(self, name, None)
        with suppress(Exception):
            self._loop.processEvents()
            shiboken6.delete(self._loop)
        if self._owned_app is not None:
            with suppress(Exception):
                shiboken6.delete(self._owned_app)
            self._owned_app = None


@dataclass(slots=True)
class _Prepared:
    media: Path
    temp_file: Path | None
    decoded: bool
    offset: float
    start: float | None
    end: float | None
    duration: float | None
    decoded_until: float | None = None


@dataclass(slots=True)
class _Track:
    generation: int
    request: PlaybackRequest
    prepared: _Prepared
    state: PlaybackState
    started_at: str
    load_deadline: float
    position: float = 0.0
    duration: float | None = None
    message: str = ""
    moving_until: float | None = None


@dataclass(frozen=True, slots=True)
class _Command:
    kind: Literal["halt", "start", "stop", "pause", "resume", "move", "close"]
    generation: int = 0
    prepared: _Prepared | None = None
    request: PlaybackRequest | None = None
    by_seconds: float = 0.0
    to_seconds: float | None = None
    done: threading.Event | None = None


class PlaybackEngine:
    """One track at a time for this process; thread-safe; never writes media or the database."""

    def __init__(
        self,
        *,
        temp_root: Path,
        backend_factory: BackendFactory = QtMultimediaBackend,
        native_suffixes: frozenset[str] = QT_NATIVE_SUFFIXES,
        decoder: Decoder = ffmpeg_decode_window,
        which: Callable[[str], str | None] = find_executable,
        duration_probe: Callable[[Path], float | None] = probe_duration,
        clock: Callable[[], float] = time.monotonic,
        backend_name: str = QtMultimediaBackend.name,
    ) -> None:
        self._temp_root = temp_root
        self._backend_factory = backend_factory
        self._native_suffixes = native_suffixes
        self._decoder = decoder
        self._which = which
        self._duration_probe = duration_probe
        self._clock = clock
        self.backend_name = backend_name
        self._condition = threading.Condition()
        self._commands: queue.Queue[_Command] = queue.Queue()
        self._generation = 0
        self._asked = 0
        self._track: _Track | None = None
        self._thread: threading.Thread | None = None
        self._closed = False
        self._temp_dir: Path | None = None
        self._pending_deletions: list[Path] = []
        self._last_external: dict[str, str] | None = None
        self._unavailable: str | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def is_starting(self) -> bool:
        """Whether a file was asked for that :meth:`status` doesn't show yet."""

        with self._condition:
            shown = 0 if self._track is None else self._track.generation
            return not self._closed and shown < self._asked == self._generation

    def needs_decoder(self, path: Path) -> bool:
        """Whether the built-in player decodes ``path`` with ffmpeg first (APE)."""

        return path.suffix.casefold() not in self._native_suffixes

    # ------------------------------------------------------------------ public, any thread

    def play(
        self, request: PlaybackRequest, *, wait_seconds: float = DEFAULT_WAIT_SECONDS
    ) -> dict[str, Any]:
        """Stop what is playing and start ``request``; wait until it plays (or fails).

        Its ``cancelled`` is asked under the lock that :meth:`stop` takes too, so a stop that sets
        it first always wins: nothing starts, and the answer is the player's status."""

        validate_window(request.start_seconds, request.preview_seconds)
        with self._condition:
            if self._closed:
                raise PlaybackError("The player is shutting down.")
            if request.cancelled is not None and request.cancelled():
                return self._status_locked()
            self._generation += 1
            generation = self._asked = self._generation
        self._ensure_worker()
        self._commands.put(_Command("halt", generation))
        prepared = self._prepare(request, generation)
        if prepared is None:  # a newer play or a stop arrived while decoding
            return self.status()
        self._commands.put(_Command("start", generation, prepared, request))
        deadline = self._clock() + max(0.0, wait_seconds)
        with self._condition:
            while True:
                track = self._track
                settled = (
                    track is not None
                    and track.generation == generation
                    and track.state != "loading"
                ) or self._generation != generation
                remaining = deadline - self._clock()
                if settled or remaining <= 0:
                    break
                self._condition.wait(min(remaining, 0.25))
            track = self._track
            if track is not None and track.generation == generation and track.state == "error":
                raise PlaybackError(track.message or "The track could not be played.")
            return self._status_locked()

    def stop(self) -> dict[str, Any]:
        with self._condition:
            self._generation += 1
            generation = self._generation
            running = self._thread is not None and not self._closed
        if running:
            self._call(_Command("stop", generation))
        return self.status()

    def pause(self) -> dict[str, Any]:
        return self._control("pause", "playing")

    def resume(self) -> dict[str, Any]:
        return self._control("resume", "paused")

    def move(self, path: Path, *, by_seconds: float = 0.0, to_seconds: float | None = None) -> bool:
        """0.9.11: go on at another place of the file that plays, without loading it again.

        ``by_seconds`` moves the stretch that plays together with the place in it: a file that
        holds a song twice goes on at the same moment of the other one. ``to_seconds`` is a place
        within the stretch. It answers at once; False: that file neither plays nor is paused."""

        with self._condition:
            track = self._track
            if (
                self._closed
                or track is None
                or track.state not in _ACTIVE
                or track.generation != self._generation
                or track.request.path != path
                or track.prepared.decoded
            ):
                return False
            command = _Command(
                "move", track.generation, by_seconds=by_seconds, to_seconds=to_seconds
            )
        self._commands.put(command)
        return True

    def status(self) -> dict[str, Any]:
        with self._condition:
            return self._status_locked()

    def wait_until_settled(
        self, timeout_seconds: float, *, poll_seconds: float = 0.25
    ) -> dict[str, Any]:
        """Block until nothing plays (finished, stopped, error, idle) or the timeout passes."""

        deadline = self._clock() + max(0.0, timeout_seconds)
        with self._condition:
            while (
                self._track is not None
                and self._track.state in _ACTIVE
                and self._clock() < deadline
            ):
                self._condition.wait(poll_seconds)
            return self._status_locked()

    def note_external_open(self, path: Path) -> None:
        """Record a file handed to the registered Windows player (``player=default_app``)."""

        with self._condition:
            self._last_external = {"path": str(path), "opened_at": _now()}

    def close(self) -> None:
        """Stop playback, delete every Qt object on the worker and every temporary file."""

        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._generation += 1
            thread = self._thread
        if thread is not None:
            self._commands.put(_Command("close"))
            thread.join(timeout=10)
        with suppress(Exception):
            atexit.unregister(self.close)
        self._delete_pending()
        if self._temp_dir is not None:
            with suppress(OSError):
                shutil.rmtree(self._temp_dir)

    # ------------------------------------------------------------------ internals

    def _control(self, kind: Literal["pause", "resume"], required: str) -> dict[str, Any]:
        with self._condition:
            track = self._track
            if track is None or track.state != required:
                state = "idle" if track is None else track.state
                raise PlaybackError(f"Nothing to {kind}: the player is {state}.")
        self._call(_Command(kind))
        return self.status()

    def _call(self, command: _Command) -> None:
        done = threading.Event()
        self._commands.put(replace(command, done=done))
        done.wait(_REPLY_SECONDS)

    def _ensure_worker(self) -> None:
        with self._condition:
            if self._thread is not None:
                return
            self._thread = threading.Thread(
                target=self._run, name="mp3-cleaner-playback", daemon=True
            )
            self._thread.start()
        atexit.register(self.close)

    def _prepare(self, request: PlaybackRequest, generation: int) -> _Prepared | None:
        if not self.needs_decoder(request.path):
            return _Prepared(
                media=request.path,
                temp_file=None,
                decoded=False,
                offset=0.0,
                start=request.start_seconds,
                end=None,
                duration=request.duration_seconds,
            )
        ffmpeg = self._which(request.ffmpeg_executable.strip() or "ffmpeg")
        if ffmpeg is None:
            raise PlaybackError(
                f"{request.path.suffix.upper().lstrip('.')} files are decoded with FFmpeg "
                f"first, and the executable '{request.ffmpeg_executable}' was not found. "
                f"Check the FFmpeg executable in Settings or play the file in your default "
                f"app."
            )
        duration = request.duration_seconds or self._duration_probe(request.path)
        start, end = resolve_window(duration, request.start_seconds, request.preview_seconds)
        if end is not None:
            length = end - start
            decoded_until = None
        else:
            remaining = (duration - start) if duration is not None else MAX_DECODED_SECONDS
            length = min(remaining, MAX_DECODED_SECONDS)
            decoded_until = start + length if remaining > MAX_DECODED_SECONDS else None
        target = self._temp_directory() / f"{uuid4().hex}.wav"

        def cancelled() -> bool:
            return self._generation != generation or self._closed

        try:
            self._decoder(ffmpeg, request.path, target, start, length, cancelled)
        except BaseException:
            _delete(target)
            raise
        if cancelled():
            _delete(target)
            return None
        return _Prepared(
            media=target,
            temp_file=target,
            decoded=True,
            offset=start,
            start=start,
            end=start + length,
            duration=duration,
            decoded_until=decoded_until,
        )

    def _temp_directory(self) -> Path:
        with self._condition:
            if self._temp_dir is None:
                self._sweep_stale_temp()
                directory = self._temp_root / f"{os.getpid()}-{uuid4().hex[:8]}"
                directory.mkdir(parents=True, exist_ok=True)
                self._temp_dir = directory
            return self._temp_dir

    def _sweep_stale_temp(self) -> None:
        """Remove what a crashed process left behind (older than six hours)."""

        cutoff = time.time() - STALE_TEMP_SECONDS
        try:
            directories = [item for item in self._temp_root.iterdir() if item.is_dir()]
        except OSError:
            return
        for directory in directories:
            try:
                files = list(directory.iterdir())
                if all(item.stat().st_mtime < cutoff for item in files) and (
                    files or directory.stat().st_mtime < cutoff
                ):
                    for item in files:
                        item.unlink()
                    directory.rmdir()
            except OSError:
                continue

    # ------------------------------------------------------------------ worker thread

    def _run(self) -> None:
        backend: PlayerBackend | None = None
        try:
            while True:
                active = self._track is not None and self._track.state in _ACTIVE
                timeout = (
                    _TICK_SECONDS
                    if active
                    else (_IDLE_RETRY_SECONDS if self._pending_deletions else None)
                )
                if active and self._track is not None and self._track.request.comparison:
                    timeout = 0.01
                try:
                    command: _Command | None = self._commands.get(timeout=timeout)
                except queue.Empty:
                    command = None
                if command is not None:
                    if command.kind == "close":
                        break
                    try:
                        backend = self._handle(command, backend)
                    finally:
                        if command.done is not None:
                            command.done.set()
                if backend is not None:
                    try:
                        backend.pump()
                        self._tick(backend)
                    except Exception as exc:  # a backend fault ends the track, not the thread
                        self._end(backend, "error", f"The player failed: {exc}")
                self._delete_pending()
        finally:
            with self._condition:
                track = self._track
                if track is not None and track.state in _ACTIVE:
                    track.state = "stopped"
                    track.message = "The player shut down."
                if track is not None and track.prepared.temp_file is not None:
                    self._pending_deletions.append(track.prepared.temp_file)
                self._condition.notify_all()
            if backend is not None:
                with suppress(Exception):
                    backend.close()
            while not self._commands.empty():
                with suppress(queue.Empty):
                    pending = self._commands.get_nowait()
                    if pending.prepared is not None and pending.prepared.temp_file is not None:
                        self._pending_deletions.append(pending.prepared.temp_file)
                    if pending.done is not None:
                        pending.done.set()
            self._delete_pending()

    def _handle(self, command: _Command, backend: PlayerBackend | None) -> PlayerBackend | None:
        track = self._track
        if command.kind in {"halt", "stop"}:
            if (
                track is not None
                and track.generation < command.generation
                and track.state in _ACTIVE
                and backend is not None
            ):
                message = "Stopped." if command.kind == "stop" else "Replaced by another track."
                self._end(backend, "stopped", message)
            return backend
        if command.kind == "pause":
            if track is not None and track.state == "playing" and backend is not None:
                backend.pause()
                self._set_state(track, "paused", "Paused.")
            return backend
        if command.kind == "resume":
            if track is not None and track.state == "paused" and backend is not None:
                backend.play()
                self._set_state(track, "playing", "Playing.")
            return backend
        if command.kind == "move":
            if (
                track is not None
                and track.generation == command.generation
                and track.state in _ACTIVE
                and backend is not None
            ):
                self._move(backend, track, command)
            return backend
        # start
        prepared = command.prepared
        request = command.request
        if prepared is None or request is None:
            return backend
        if command.generation != self._generation or self._closed:
            if prepared.temp_file is not None:
                self._pending_deletions.append(prepared.temp_file)
            return backend
        if track is not None and track.state in _ACTIVE and backend is not None:
            self._end(backend, "stopped", "Replaced by another track.")
        new_track = _Track(
            generation=command.generation,
            request=request,
            prepared=prepared,
            state="loading",
            started_at=_now(),
            load_deadline=self._clock() + LOAD_TIMEOUT_SECONDS,
            position=prepared.start or 0.0,
            duration=prepared.duration,
            message="Loading.",
        )
        with self._condition:
            self._track = new_track
        if backend is None:
            try:
                backend = self._backend_factory()
                self._unavailable = None
                # PySide6 registers its own exit cleanup when QtCore is first imported (by the
                # backend, just now). Exit handlers run last-registered first, so registering
                # again here deletes the player before Qt's cleanup runs; otherwise the process
                # crashes on exit.
                atexit.register(self.close)
            except Exception as exc:
                self._unavailable = str(exc) or type(exc).__name__
                if prepared.temp_file is not None:
                    self._pending_deletions.append(prepared.temp_file)
                self._set_state(new_track, "error", self._unavailable)
                return None
        if request.comparison and isinstance(backend, QtMultimediaBackend):
            try:
                backend.comparison = ComparisonOutput(prepared.media)
            except Exception:
                self._end(backend, "error", "Qt Multimedia cannot play this file.")
        else:
            backend.load(prepared.media)
        return backend

    def _move(self, backend: PlayerBackend, track: _Track, command: _Command) -> None:
        by, to, request = command.by_seconds, command.to_seconds, track.request
        if track.state == "loading":
            # It isn't there yet, so it begins at the new place.
            start = (request.start_seconds or 0.0) + by
            length = request.preview_seconds
            if to is not None:
                length = None if length is None else max(1.0, start + length - to)
                start = to
            track.request = replace(request, start_seconds=max(0.0, start), preview_seconds=length)
            return
        prepared = track.prepared
        start = (prepared.start or 0.0) + by
        end = None if prepared.end is None else prepared.end + by
        if to is None:
            here = track.position
            if track.moving_until is None:
                here = backend.snapshot().position_seconds
            to = here + by
        to = max(0.0, to if end is None else min(to, end))
        if (
            by
            and command.to_seconds is None
            and isinstance(backend, QtMultimediaBackend)
            and backend.comparison
        ):
            backend.comparison.stream.switch(by)
        else:
            backend.seek(to)
        with self._condition:
            prepared.start, prepared.end = min(start, to), end
            track.position = to
            track.moving_until = self._clock() + _MOVE_SECONDS
            self._condition.notify_all()

    def _tick(self, backend: PlayerBackend) -> None:
        track = self._track
        if track is None or track.state not in _ACTIVE:
            return
        snapshot = backend.snapshot()
        if snapshot.state == "error":
            self._end(backend, "error", snapshot.error or "The track could not be played.")
            return
        prepared = track.prepared
        if track.state == "loading":
            if snapshot.state in {"ready", "playing", "paused"}:
                if not prepared.decoded:
                    duration = snapshot.duration_seconds or prepared.duration
                    try:
                        start, end = resolve_window(
                            duration, track.request.start_seconds, track.request.preview_seconds
                        )
                    except PlaybackError as exc:
                        self._end(backend, "error", str(exc))
                        return
                    prepared.start, prepared.end = start, end
                    with self._condition:
                        track.duration = duration
                        track.position = start
                    if start > 0:
                        backend.seek(start)
                backend.play()
                self._set_state(track, "playing", "Playing.")
            elif snapshot.state == "ended":
                self._end(backend, "finished", "Finished.")
            elif self._clock() > track.load_deadline:
                self._end(backend, "error", "The file did not load in time.")
            return
        position = prepared.offset + snapshot.position_seconds
        if track.moving_until is not None:
            gone_on = position - track.position
            arrived = -_END_TOLERANCE_SECONDS <= gone_on < _MOVE_SECONDS
            if not arrived and snapshot.state != "ended" and self._clock() < track.moving_until:
                return
            track.moving_until = None
        with self._condition:
            track.position = position
            if not prepared.decoded and snapshot.duration_seconds:
                track.duration = snapshot.duration_seconds
        if snapshot.state == "ended" or (
            prepared.end is not None and position >= prepared.end - _END_TOLERANCE_SECONDS
        ):
            self._end(backend, "finished", "Finished.")

    def _end(self, backend: PlayerBackend, state: PlaybackState, message: str) -> None:
        with suppress(Exception):
            backend.unload()
        track = self._track
        if track is None:
            return
        if track.prepared.temp_file is not None:
            self._pending_deletions.append(track.prepared.temp_file)
        self._set_state(track, state, message)

    def _set_state(self, track: _Track, state: PlaybackState, message: str) -> None:
        with self._condition:
            track.state = state
            track.message = message
            self._condition.notify_all()

    def _delete_pending(self) -> None:
        remaining: list[Path] = []
        for path in dict.fromkeys(self._pending_deletions):
            if not _delete(path):
                remaining.append(path)
        self._pending_deletions = remaining

    def _status_locked(self) -> dict[str, Any]:
        track = self._track
        document: dict[str, Any] = {
            "player": "builtin",
            "backend": self.backend_name,
            "state": "idle" if track is None else track.state,
            "path": None,
            "rating_key": None,
            "title": None,
            "artist": None,
            "album": None,
            "position_seconds": None,
            "duration_seconds": None,
            "start_seconds": None,
            "preview_seconds": None,
            "ends_at_seconds": None,
            "decoded_with_ffmpeg": False,
            "decoded_until_seconds": None,
            "started_at": None,
            "message": "",
            "last_external_open": self._last_external,
        }
        if track is None:
            document["message"] = "Nothing is playing."
            return document
        request = track.request
        prepared = track.prepared
        document.update(
            path=str(request.path),
            rating_key=request.rating_key,
            title=request.title,
            artist=request.artist,
            album=request.album,
            position_seconds=round(track.position, 3),
            duration_seconds=None if track.duration is None else round(track.duration, 3),
            start_seconds=None if prepared.start is None else round(prepared.start, 3),
            preview_seconds=request.preview_seconds,
            ends_at_seconds=None if prepared.end is None else round(prepared.end, 3),
            decoded_with_ffmpeg=prepared.decoded,
            decoded_until_seconds=(
                None if prepared.decoded_until is None else round(prepared.decoded_until, 3)
            ),
            started_at=track.started_at,
            message=track.message,
        )
        return document


def _delete(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_SHARED_LOCK = threading.Lock()
_SHARED: PlaybackEngine | None = None


def is_playing() -> bool:
    """Let background file reads yield to playback without starting the player."""
    with _SHARED_LOCK:
        engine = _SHARED
    return engine is not None and engine.status()["state"] in {"loading", "playing"}


def shared_engine(temp_root: Path) -> PlaybackEngine:
    """The process's one playback engine (created on first use; ``temp_root`` of the first)."""

    global _SHARED
    with _SHARED_LOCK:
        if _SHARED is None or _SHARED.closed:
            _SHARED = PlaybackEngine(temp_root=temp_root)
        return _SHARED


def close_shared_engine() -> None:
    """Close the process's engine if one was created (servers and the CLI call it on exit)."""

    with _SHARED_LOCK:
        engine = _SHARED
    if engine is not None:
        engine.close()


def playback_temp_root(cache_dir: Path) -> Path:
    """Where decoded temporary WAV files live: ``<cache>/temp/playback``."""

    return cache_dir / "temp" / "playback"
