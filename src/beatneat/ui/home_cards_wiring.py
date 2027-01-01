"""The window's side of Home's Your decisions and Recent activity cards (0.8.59).

Every action goes to a path that already exists; nothing here writes:

* **Apply…** (Your decisions) opens Review and its Apply confirmation for the approved changes
  (``ReviewQueueController.apply_approved_from_bar``, the amber Apply bar's own slot). In Safe
  Mode, or while a write runs, it is disabled with the reason in its tooltip; in a read-only
  window it says what Apply will do, as Review's bar does.
* **Undo…** (Recent activity) is Activity's Undo (``ActivityController.undo``): the window's own
  Undo slot for a Review write, or the tool's Undo after the one structured confirmation. Home
  offers it on exactly the rows Activity would (``ActivityController.undo_state``).
* An opened row's changes are Activity's detail read (``read_activity_detail``), off the GUI
  thread in the desktop application (on it in tests and embedders, like Home's other reads).
* The interrupted changes' row opens Activity, where the banner offers the recovery choices.
* **Try again now** (0.8.67) settles one waiting file change on a worker. It moves files, so it
  counts as a running write: other writes, the hand-over to the server and closing wait for it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer

from beatneat.application.activity_feed import (
    ActivityDetail,
    ActivityEntry,
    read_activity_detail,
)
from beatneat.application.recovery_availability import allow_again, ask_to_stop
from beatneat.ui.home_workspace import HomeWorkspace
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_queue_controller import review_apply_hint
from beatneat.ui.service_task import TaskRunner


class HomeCardsWiring(QObject):
    """Routes the two cards' buttons and reads an opened row's changes."""

    def __init__(self, window: Any, home: HomeWorkspace) -> None:
        super().__init__(window)
        self._window = window
        self.home = home
        self._detail_runner = TaskRunner(window)
        self._detail_runner.succeeded.connect(self._on_detail_read)
        self._detail_runner.failed.connect(self._on_detail_failed)
        self._retry = TaskRunner(window)
        self._retry.succeeded.connect(self._retry_finished)
        self._retry.failed.connect(self._retry_failed)
        self._retry.busy_changed.connect(self._retry_busy)
        self._details_wanted: list[ActivityEntry] = []
        self._closed = False
        home.apply_requested.connect(self.apply_approved)
        home.activity_undo_requested.connect(self.undo)
        home.file_retry_requested.connect(self.retry_file)
        home.activity_detail_requested.connect(self.load_detail)
        home.interrupted_requested.connect(self.open_interrupted)

    # Your decisions --------------------------------------------------------------------------

    def apply_approved(self) -> None:
        """Use Review's Apply bar, including its confirmation setting, for one approved batch."""

        window = self._window
        window.navigation.setCurrentRow(int(Workspace.REVIEW))
        controller = getattr(window, "review_queue_controller", None)
        if controller is not None:
            controller.apply_approved_from_bar()

    def apply_state(self) -> tuple[str, str]:
        """(why Apply can't write now, what it will do): Review's own rules for its bar."""

        window = self._window
        if getattr(window, "_safe_mode", False):
            return "Media writes are disabled in Safe Mode.", ""
        active = getattr(window, "_blocking_job_key", None)
        if callable(active) and (
            blocker := active(
                ignore_identification=True,
                ignore_library_processing=True,
                ignore_cover_discovery=True,
            )
        ):
            return window._retry_after_job(blocker), ""
        lease = getattr(window, "writer_lease_controller", None)
        return "", review_apply_hint(lease) if lease is not None else ""

    # Recent activity -------------------------------------------------------------------------

    def refresh_actions(self) -> None:
        """Follow what Undo and Apply may do now (in memory; no read)."""

        if self._closed:
            return
        controller = getattr(self._window, "activity_controller", None)
        undo_state = getattr(controller, "undo_state", None)
        self.home.set_activity_undo_state(undo_state() if callable(undo_state) else None)
        self.home.set_apply_state(*self.apply_state())

    def undo(self, entry: object) -> None:
        controller = getattr(self._window, "activity_controller", None)
        if controller is not None and isinstance(entry, ActivityEntry):
            controller.undo(entry)
            self.refresh_actions()

    @property
    def recovering(self) -> bool:
        """Whether Try again now works on files. Closing, the hand-over and other writes wait."""

        return self._retry.busy

    def stop_recovery(self) -> None:
        """Stop after the current song. The rest stays waiting for the next start."""

        ask_to_stop()

    def _retry_busy(self, busy: bool) -> None:
        if not busy:
            allow_again()
        if self._closed:
            return
        for row in self.home.change_rows():
            if row.retry_button is not None:
                row.retry_button.setEnabled(not busy)
        self.refresh_actions()
        window = self._window
        library = getattr(window, "library_actions_controller", None)
        if library is not None:
            library.update_library_actions()
        if not busy and window._close_after_scan:
            window._close_after_scan = False
            QTimer.singleShot(0, window.close)

    def retry_file(self, operation_id: str) -> None:
        if self._closed or self._retry.busy:
            return
        window = self._window
        show = window.status_label.setText
        if getattr(window, "_safe_mode", False):
            show("Media writes are disabled in Safe Mode.")
            return
        if window._has_active_job():
            show("Wait for the running task to finish before trying file recovery.")
            return
        if window.writer_lease_controller.change_refused(
            show, action="retry file recovery", retry=lambda: self.retry_file(operation_id)
        ):
            return
        service = window._automation_service_for_window()
        show("Checking the interrupted file change…")
        allow_again()
        self._retry.start(operation_id, lambda _progress: service.retry_file_recovery(operation_id))

    def _retry_finished(self, operation_id: str, result: object) -> None:
        if (
            self._closed
            or not isinstance(result, dict)
            or result.get("operation_id") != operation_id
        ):
            return
        self._window.status_label.setText(str(result["detail"]))
        self.home.refresh_requested.emit()
        if result.get("outcome") != "waiting":
            self._window.history_controller.after_recovery_resolution()

    def _retry_failed(self, _operation_id: str, message: str) -> None:
        if not self._closed:
            self._window.status_label.setText(message)
            self.home.refresh_requested.emit()

    def open_interrupted(self) -> None:
        controller = getattr(self._window, "activity_controller", None)
        if controller is not None:
            controller.open()

    def load_detail(self, entry: object) -> None:
        if self._closed or not isinstance(entry, ActivityEntry):
            return
        window = self._window
        if not getattr(window, "_defer_startup_work", False):
            try:
                detail = read_activity_detail(window._session_factory, entry)
            except Exception:
                self.home.activity_detail_failed(entry.key)
                return
            self.home.set_activity_detail(entry.key, detail)
            return
        self._details_wanted.append(entry)
        self._start_detail_read()

    def _start_detail_read(self) -> None:
        if self._closed or self._detail_runner.busy or not self._details_wanted:
            return
        entry = self._details_wanted.pop(0)
        factory = self._window._session_factory

        def read(_progress: Callable[[int, int, str], None]) -> object:
            return entry.key, read_activity_detail(factory, entry)

        self._detail_runner.start(entry.key, read)

    def _on_detail_read(self, _phase: str, result: object) -> None:
        if not self._closed and isinstance(result, tuple) and len(result) == 2:
            key, detail = result
            if isinstance(key, str) and isinstance(detail, ActivityDetail):
                self.home.set_activity_detail(key, detail)
        self._start_detail_read()

    def _on_detail_failed(self, phase: str, _message: str) -> None:
        if not self._closed:
            self.home.activity_detail_failed(phase)
        self._start_detail_read()

    def shutdown(self) -> None:
        """The window is closing: a read still running delivers nowhere."""

        self._closed = True
        self._details_wanted.clear()
        self._detail_runner.discard()
        self._retry.close()


__all__ = ["HomeCardsWiring"]
