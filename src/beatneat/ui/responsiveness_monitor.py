"""The built-in responsiveness monitor (0.8.33): GUI-thread stalls, logged with their stacks.

Settings > Appearance & diagnostics > Responsiveness monitor (``responsiveness_monitor_enabled``,
off by default) and its threshold (``responsiveness_monitor_threshold_ms``). While it is on:

* a heartbeat timer on the GUI thread notes the time every ``HEARTBEAT_MS``;
* a watchdog thread looks every ``SAMPLE_MS``: while the heartbeat is later than the threshold the
  GUI thread is blocked (a database read, a file read, many widgets built at once, or waiting for
  Python's interpreter lock held by a background thread), and the watchdog samples the GUI
  thread's Python stack and the other threads' tops;
* when the stall ends it appends one JSON line to ``responsiveness.jsonl`` in the application's
  Logs folder: when it started, how long the window did not answer, the most frequent stacks of
  the GUI thread and what the other threads were doing. The file is rotated at
  ``MAX_LOG_BYTES`` (one older file kept).

A stack holds code locations only (module, function and line of BeatNeat, Qt and Python's
own files), never a value, a path of a library file or a setting. The monitor never changes what
the window does; it only watches. It is the in-app form of the measuring script that found the
causes 0.8.33 fixed.
"""

from __future__ import annotations

import collections
import json
import os
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Final

from PySide6.QtCore import QObject, QTimer

LOG_FILE_NAME: Final = "responsiveness.jsonl"
# How often the GUI thread's heartbeat runs and how often the watchdog looks (ms).
HEARTBEAT_MS: Final = 20
SAMPLE_MS: Final = 20
# The log is rotated past this size; one older file is kept.
MAX_LOG_BYTES: Final = 2 * 1024 * 1024
# The most frequent stacks a stall line keeps, and the frames of each.
_STACKS_KEPT: Final = 4
_FRAMES_KEPT: Final = 24


def code_location(frame: FrameType) -> str:
    """One frame as ``module/file.py:function:line`` (a BeatNeat file from the package)."""

    code = frame.f_code
    name = code.co_filename.replace("\\", "/")
    if "/beatneat/" in name:
        name = "beatneat/" + name.rsplit("/beatneat/", 1)[1]
    else:
        parts = name.rsplit("/", 2)
        name = "/".join(parts[-2:]) if len(parts) > 1 else name
    return f"{name}:{code.co_name}:{frame.f_lineno}"


def stack_of(frame: FrameType | None, limit: int = _FRAMES_KEPT) -> list[str]:
    """The innermost ``limit`` frames of a stack, innermost first."""

    found: list[str] = []
    while frame is not None and len(found) < limit:
        found.append(code_location(frame))
        frame = frame.f_back
    return found


class ResponsivenessMonitor(QObject):
    """Watch the GUI thread and log each stall over the threshold (see the module)."""

    def __init__(
        self,
        log_dir: Path,
        *,
        threshold_ms: int,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._log_path = log_dir / LOG_FILE_NAME
        self._threshold_s = max(1, int(threshold_ms)) / 1000
        self._gui_ident = threading.get_ident()
        self._last_beat = time.perf_counter()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stalls_logged = 0
        self._timer = QTimer(self)
        self._timer.setInterval(HEARTBEAT_MS)
        self._timer.timeout.connect(self._beat)

    @property
    def log_path(self) -> Path:
        return self._log_path

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def threshold_ms(self) -> int:
        return round(self._threshold_s * 1000)

    def set_threshold(self, threshold_ms: int) -> None:
        self._threshold_s = max(1, int(threshold_ms)) / 1000

    def start(self) -> None:
        """Start watching (on the GUI thread)."""

        if self.running:
            return
        self._gui_ident = threading.get_ident()
        self._stop.clear()
        self._beat()
        self._timer.start()
        self._thread = threading.Thread(
            target=self._watch, name="mp3-cleaner-responsiveness-monitor", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop watching; a stall in progress is not logged."""

        self._timer.stop()
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2)

    def _beat(self) -> None:
        self._last_beat = time.perf_counter()

    # -- the watchdog thread -------------------------------------------------------------------

    def _watch(self) -> None:
        me = threading.get_ident()
        in_stall = False
        started = 0.0
        started_wall = ""
        gui: collections.Counter[str] = collections.Counter()
        others: collections.Counter[str] = collections.Counter()
        samples = 0
        while not self._stop.wait(SAMPLE_MS / 1000):
            beat = self._last_beat
            late = time.perf_counter() - beat
            if late > self._threshold_s:
                if not in_stall:
                    in_stall = True
                    started = beat
                    started_wall = datetime.now(UTC).isoformat(timespec="milliseconds")
                    gui.clear()
                    others.clear()
                    samples = 0
                samples += 1
                frames = sys._current_frames()
                names = {
                    thread.ident: thread.name
                    for thread in threading.enumerate()
                    if thread.ident is not None
                }
                gui_frame = frames.get(self._gui_ident)
                gui[" <- ".join(stack_of(gui_frame)) or "(inside Qt or waiting)"] += 1
                for ident, frame in frames.items():
                    if ident in (self._gui_ident, me):
                        continue
                    top = stack_of(frame, 4)
                    if top and ":wait:" not in top[0]:
                        others[f"{names.get(ident, ident)}: " + " <- ".join(top)] += 1
            elif in_stall:
                in_stall = False
                duration_ms = round((self._last_beat - started) * 1000)
                self._write(
                    {
                        "event": "gui_stall",
                        "started_at": started_wall,
                        "duration_ms": duration_ms,
                        "threshold_ms": self.threshold_ms,
                        "samples": samples,
                        "gui_stacks": gui.most_common(_STACKS_KEPT),
                        "other_threads": others.most_common(_STACKS_KEPT),
                    }
                )

    def _write(self, record: dict[str, object]) -> None:
        line = json.dumps(record, ensure_ascii=False) + "\n"
        try:
            with self._lock:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if self._log_path.stat().st_size + len(line) > MAX_LOG_BYTES:
                        os.replace(self._log_path, self._log_path.with_suffix(".jsonl.1"))
                except FileNotFoundError:
                    pass
                with self._log_path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
                self.stalls_logged += 1
        except OSError:
            return  # a diagnostic never fails the window


__all__ = [
    "HEARTBEAT_MS",
    "LOG_FILE_NAME",
    "MAX_LOG_BYTES",
    "SAMPLE_MS",
    "ResponsivenessMonitor",
    "code_location",
    "stack_of",
]
