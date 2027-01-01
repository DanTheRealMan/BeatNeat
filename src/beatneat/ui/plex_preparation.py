"""Home's review reminder. The worker has no path to an automatic Plex send."""

from __future__ import annotations

import time
from collections.abc import Callable
from threading import Event
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer

from beatneat.automation.plex_preparation import Waiting, prepare, reminder
from beatneat.db.plex_preparation import pending_songs, preparation_changed, preparation_profile
from beatneat.ui import messages_tools_plex as words
from beatneat.ui import review_messages as msg
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerAction

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.plex_sync_controller import PlexSyncController

_KEY = "plex_prepared"


class PreparePlex(QObject):
    def __init__(self, controller: PlexSyncController, window: MainWindow) -> None:
        super().__init__(controller)
        self.controller = controller
        self.window = window
        self.waiting: Waiting | None = None
        self._stopped = Event()
        self._started = self._last = 0.0
        self._profile: str | None = None
        self._writer = False
        self._runner = TaskRunner(self, asked=False)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.progress.connect(self._progress)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.check)
        self._timer.start(2000)

    def close(self) -> None:
        self._timer.stop()
        self._stopped.set()
        self._runner.close()

    def _current(self) -> str | None:
        if self._stopped.is_set() or self.window._safe_mode:
            return None
        return preparation_profile(self.window._user_settings)

    def check(self) -> None:
        profile = self._current()
        if not profile and self._profile is None:
            return
        writer = self.window.database_writer_state == "ready"
        if profile != self._profile or (profile and writer != self._writer):
            self._profile = profile
            self._writer = writer
            self.waiting = None
            self.window.banners.area.remove(_KEY)
        if (
            not profile
            or self._runner.busy
            or self.window.database_writer_state not in {"ready", "read_only"}
            or self.controller.sync_job.active()
            or self.controller.automatic_sync_waits()
        ):
            return
        holder = self.controller._new_sync_service() if writer else None
        factory = self.window._session_factory
        marker = self.waiting.marker if self.waiting else None
        stopped = self._stopped.is_set

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is None:
                pending = pending_songs(
                    factory, profile, since=marker, progress=progress, stopped=stopped
                )
                if pending is None:
                    return None
                return reminder(*pending)
            if not preparation_changed(factory, marker) or stopped():
                return None
            return prepare(holder.get(), since=marker, progress=progress, stopped=stopped)

        self._started = self._last = time.monotonic()
        self._runner.start(profile, work)

    def _progress(self, profile: str, done: int, total: int, _text: str) -> None:
        from beatneat.ui.home_running import eta_words

        now = time.monotonic()
        if profile != self._current() or not total or now - self._last < 0.5:
            return
        self._last = now
        elapsed = now - self._started
        eta = eta_words(elapsed * (total - done) / done if done else None)
        counts = words.PLEX_SYNC_PROGRESS(done=done, total=total, percent=int(100 * done / total))
        self.window.banners.problem(
            words.PLEX_SYNC_PREPARING(), f"{counts} · {eta}", key=_KEY, tone="info"
        )

    def _failed(self, profile: str, _reason: str) -> None:
        if profile == self._current():
            self.window.banners.problem(
                words.PLEX_SYNC_PREPARED(), words.PLEX_SYNC_INCOMPLETE(), key=_KEY
            )

    def _finished(self, profile: str, result: object) -> None:
        if profile != self._current() or not isinstance(result, Waiting):
            return
        self.waiting = result
        if not result.paths and not result.incomplete:
            self.window.banners.area.remove(_KEY)
            return
        text = words.PLEX_SYNC_WAITING_REVIEW(n=len(result.paths)) if result.paths else ""
        if result.incomplete:
            text = (text + " " + words.PLEX_SYNC_INCOMPLETE()).strip()

        def review() -> None:
            if profile == self._current() and result is self.waiting and result.paths:
                self.controller.open_sync_page("prepared", result.paths)

        action = BannerAction(
            msg.TOOLS_CATALOG_PLEX_SYNC_NAME(), review, name="plexReviewPreparedButton"
        )
        self.window.banners.problem(
            words.PLEX_SYNC_PREPARED(),
            text,
            key=_KEY,
            name="plexPreparedBanner",
            actions=(action,) if result.paths else (),
        )
