"""The desktop's built-in Play and Stop buttons (0.7.47).

Library and Duplicates play the selected file in the process's one playback engine
(:mod:`beatneat.audio.playback`, the same engine ``library.play`` uses), so comparing copies
plays one track at a time. ``play`` validates and starts the file on a short background thread
(an APE file is decoded by ffmpeg first) that never touches a widget; a GUI-thread timer reads the
engine's status and reports it through :attr:`DesktopPlaybackController.status_changed`. When
the built-in player cannot run on this PC the file opens in the registered Windows player
instead. Double-clicking a row still opens the registered player.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal, Slot

from beatneat.audio.playback import MAX_PREVIEW_SECONDS, PlaybackUnavailable

if TYPE_CHECKING:
    from beatneat.automation.playback_operations import PlaybackOperations

_POLL_MILLISECONDS = 400
_SAMPLE_SECONDS = 30.0
_ACTIVE = frozenset({"loading", "playing", "paused"})

type SwapSamplePlayer = Callable[[str, bool, Callable[[], bool]], None]


@dataclass(frozen=True, slots=True)
class _SwapSample:
    key: str
    preferred: bool
    play: SwapSamplePlayer


def _clock(seconds: object) -> str:
    if not isinstance(seconds, (int, float)):
        return "--:--"
    whole = int(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def describe_status(status: dict[str, Any]) -> str:
    """One status-bar sentence for an engine status document."""

    state = str(status.get("state", "idle"))
    raw_path = status.get("path")
    name = Path(str(raw_path)).name if raw_path else ""
    if state == "loading":
        return f"Loading {name}…"
    if state in {"playing", "paused"}:
        verb = "Playing" if state == "playing" else "Paused"
        window = ""
        if status.get("ends_at_seconds") is not None and status.get("preview_seconds"):
            window = f" (preview to {_clock(status.get('ends_at_seconds'))})"
        return (
            f"{verb} {name} · {_clock(status.get('position_seconds'))} / "
            f"{_clock(status.get('duration_seconds'))}{window}"
        )
    if state == "finished":
        return f"Finished playing {name}."
    if state == "stopped":
        return f"Stopped {name}."
    if state == "error":
        return str(status.get("message") or "The track could not be played.")
    return "Nothing is playing."


class DesktopPlaybackController(QObject):
    """Play one selected file in the built-in player and report its progress."""

    status_changed = Signal(str, bool)

    def __init__(
        self,
        operations: Callable[[], PlaybackOperations],
        *,
        fallback: Callable[[Path], tuple[bool, str]],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._operations_factory = operations
        self._operations: PlaybackOperations | None = None
        self._fallback = fallback
        self._lock = threading.Lock()
        self._pending = 0
        # 0.9.10: which start is wanted: each new one, and Stop, ends the ones before it.
        self._ticket = 0
        self._samples: deque[Path | _SwapSample] = deque()
        self._swap_cancelled = threading.Event()
        self._swap_label = ""
        self._outcome: tuple[str, Path | None, str] | None = None
        self._last: tuple[str, bool] | None = None
        self._hooked = False
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MILLISECONDS)
        self._timer.timeout.connect(self._poll)

    def play(self, path: Path) -> None:
        self._clear_samples()
        self._start(path)

    def play_part(self, path: Path, start_seconds: float, seconds: float) -> None:
        """0.9.1: play one stretch of a file, such as what a trim would remove. The player's
        shortest stretch is a second."""

        self._clear_samples()
        self._start(
            path,
            start_seconds=max(0.0, start_seconds),
            preview_seconds=min(MAX_PREVIEW_SECONDS, max(1.0, seconds)),
        )

    def play_samples(self, paths: Sequence[Path]) -> None:
        self._clear_samples()
        self._samples.extend(paths[:5])
        self._next_sample()

    def play_swap_samples(self, keys: Sequence[str], play: SwapSamplePlayer) -> None:
        self._clear_samples()
        self._swap_cancelled = threading.Event()
        self._samples.extend(
            _SwapSample(key, preferred, play) for key in keys[:5] for preferred in (False, True)
        )
        self._next_sample()

    def _clear_samples(self) -> None:
        self._swap_cancelled.set()
        self._swap_label = ""
        self._samples.clear()

    def _next_sample(self) -> None:
        if self._samples:
            sample = self._samples.popleft()
            if isinstance(sample, _SwapSample):
                self._start_swap_sample(sample)
            else:
                self._start(sample, preview_seconds=_SAMPLE_SECONDS)

    def _start_swap_sample(self, sample: _SwapSample) -> None:
        self._ensure_operations()
        cancelled = self._swap_cancelled
        self._swap_label = "Now preferred" if sample.preferred else "Kept then"
        with self._lock:
            self._pending += 1
            self._outcome = None

        def play() -> None:
            message = ""
            try:
                sample.play(sample.key, sample.preferred, cancelled.is_set)
            except Exception as exc:  # reported on the GUI thread
                message = str(exc) or type(exc).__name__
            with self._lock:
                self._pending -= 1
                if message and not cancelled.is_set():
                    self._outcome = ("error", None, message)

        self._emit(f"{self._swap_label} · Checking sample…", True)
        threading.Thread(target=play, name="mp3-cleaner-swap-sample", daemon=True).start()
        self._timer.start()

    def switch_copy(self, path: Path, members: Sequence[Path]) -> None:
        self._clear_samples()
        position: float | None = None
        if self._operations is not None:
            status = self._operations.engine().status()
            current = status.get("path")
            moment = status.get("position_seconds")
            if (
                isinstance(current, str)
                and Path(current) in members
                and isinstance(moment, int | float)
            ):
                position = float(moment)
        self._start(path, start_seconds=position)

    def _start(
        self,
        path: Path,
        *,
        start_seconds: float | None = None,
        preview_seconds: float | None = None,
    ) -> None:
        operations = self._ensure_operations()
        with self._lock:
            self._pending += 1
            self._ticket += 1
            ticket = self._ticket
            self._outcome = None
        self._emit(f"Loading {path.name}…", True)
        threading.Thread(
            target=self._play_in_background,
            args=(operations, path, start_seconds, preview_seconds, ticket),
            name="mp3-cleaner-desktop-play",
            daemon=True,
        ).start()
        self._timer.start()

    def stop(self) -> None:
        self._clear_samples()
        with self._lock:
            # A file that is still being checked must not begin to play after this.
            self._ticket += 1
            self._outcome = None
        if self._operations is None:
            self._emit("Nothing is playing.", False)
            return
        self._emit(describe_status(self._operations.stop()), False)
        self._poll()

    def _ensure_operations(self) -> PlaybackOperations:
        if self._operations is None:
            self._operations = self._operations_factory()
        if not self._hooked:
            application = QCoreApplication.instance()
            if application is not None:
                # Delete the player's Qt objects on its own thread before Qt tears down.
                application.aboutToQuit.connect(self._operations.engine().close)
            self._hooked = True
        return self._operations

    def _play_in_background(
        self,
        operations: PlaybackOperations,
        path: Path,
        start_seconds: float | None,
        preview_seconds: float | None,
        ticket: int,
    ) -> None:
        outcome: tuple[str, Path, str] | None = None

        def cancelled() -> bool:
            return self._ticket != ticket

        try:
            if start_seconds is None and preview_seconds is None:
                operations.play(path=str(path), player="builtin", cancelled=cancelled)
            else:
                operations.play(
                    path=str(path),
                    player="builtin",
                    start_seconds=start_seconds,
                    preview_seconds=preview_seconds,
                    cancelled=cancelled,
                )
        except PlaybackUnavailable as exc:
            if start_seconds is None and preview_seconds is None:
                outcome = ("unavailable", path, str(exc))
            else:
                outcome = ("error", path, f"Built-in player unavailable: {exc}")
        except Exception as exc:  # reported on the GUI thread
            outcome = ("error", path, str(exc) or type(exc).__name__)
        with self._lock:
            self._pending -= 1
            if outcome is not None and not cancelled():
                self._outcome = outcome

    @Slot()
    def _poll(self) -> None:
        with self._lock:
            outcome, self._outcome = self._outcome, None
            pending = self._pending > 0
        if outcome is not None:
            self._clear_samples()
            kind, path, message = outcome
            if kind == "unavailable" and path is not None:
                _opened, fallback_message = self._fallback(path)
                self._emit(f"Built-in player unavailable ({message}) {fallback_message}", False)
            else:
                self._emit(message, False)
            if not pending:
                self._timer.stop()
            return
        if self._operations is None:
            return
        status = self._operations.engine().status()
        active = pending or str(status.get("state")) in _ACTIVE
        if pending and str(status.get("state")) not in _ACTIVE:
            return  # still validating or decoding; keep the "Loading" message
        message = describe_status(status)
        self._emit(f"{self._swap_label} · {message}" if self._swap_label else message, active)
        if not active:
            if status.get("state") == "finished" and self._samples:
                self._next_sample()
            else:
                self._clear_samples()
                self._timer.stop()

    def _emit(self, message: str, active: bool) -> None:
        if self._last != (message, active):
            self._last = (message, active)
            self.status_changed.emit(message, active)
