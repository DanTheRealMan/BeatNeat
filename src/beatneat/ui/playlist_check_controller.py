"""The desktop's checks of the whole library for new playlists (0.8.64).

``PlaylistCheckController`` runs the whole check (``application/playlist_check.run_whole_check``)
on its own thread (``WindowJob`` key ``playlist_check``, in the Library's job controls and the
activity strip) when Check for new playlists (``playlist_index_check_mode``) makes it due
(``CheckSchedule``: once start-up has settled; every 6 hours while nothing else runs), and when
Settings' Check for new playlists now is clicked.

* Pause ends it at its next answer and keeps what it checked; Continue goes on. While it stays
  paused, no scheduled check starts.
* Cancel ends it and keeps nothing it found this time; the next scheduled check is 6 hours later.
* It steps aside on its own while another job of the window runs or an Apply waits for the
  playlist index: it ends as a pause would, out of sight, and starts again at the next quiet
  moment (a scheduled check at the schedule's next look; an asked one about 30 s later).

Completed scans check the whole library themselves (``application/scan_service``). Only the
desktop application schedules checks (a window built with ``defer_startup_work``); every window
has the button.

**Playlists to catch up.** When a whole check finds playlists that still name a moved song's old
place (``application/playlist_catch_up.py``), a notice says so on Home (Configuration and
health) and in Needs you. Its Preview… shows every entry that would change in the one write
confirmation; Apply there keeps a verified copy of each playlist first and records one History
line, whose Undo puts the copies back (``application/playlist_catch_up.undo_catch_up``). Leave
unchanged takes them off the list.

Review fixes: Preview… follows the desktop's regular write guard (Safe Mode, a window that may
not write, the writer lease) when it is clicked and again right before the confirmed write;
the playlists are read, and written, on a worker (``TaskRunner``), and only the confirmation is
on the window's thread.
"""

from __future__ import annotations

import hashlib
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import shiboken6
from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from beatneat.application.maintenance_activity import MaintenanceActivity
from beatneat.application.playlist_check import (
    CheckOutcome,
    CheckSchedule,
    age_words,
    check_mode,
    checks_enabled,
    run_whole_check,
)
from beatneat.ui import thread_lifetime
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerAction, BannerSpec
from beatneat.ui.window_jobs import JobController, JobControls, WindowJob
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

# How often the schedule is looked at, the window's other jobs while a check runs, and how soon
# an asked check that stepped aside tries again (milliseconds).
TICK_MS = 30_000
_WATCH_MS = 1_000
_ASKED_AGAIN_MS = 30_000
# The notice of the playlists to catch up (Home's Configuration and health, Needs you).
CATCH_UP_KEY: Final = "playlistCatchUp"

CHECK_CONTROLS = JobControls(
    pause=True,
    stop=True,
    continue_after_stop=True,
    pause_note=(
        "Pause the check of every library folder: the folders it checked are kept, and Continue "
        "goes on from there."
    ),
    stop_note=(
        "End the check of every library folder and keep nothing it found this time; the "
        "playlists known from the last check stay. It asks first."
    ),
    continue_note="Go on checking the library folders from where the check paused.",
)


class _CheckWorker(QObject):
    """One whole check on the job's thread."""

    progress = Signal(int, int)
    file_started = Signal(str)

    def checking_file(self, name: str) -> None:
        self.file_started.emit(name)

    def __call__(self, done: int, total: int | None) -> None:
        self.progress.emit(done, -1 if total is None else total)

    # (CheckOutcome, whether it stepped aside for another job or an Apply)
    finished = Signal(object)

    def __init__(
        self,
        session_factory: Any,
        settings: Any,
        token: ScanCancellationToken,
        others_busy: threading.Event,
        activity: MaintenanceActivity | None = None,
    ) -> None:
        super().__init__()
        self._factory = session_factory
        self._settings = settings
        self._token = token
        self._others_busy = others_busy
        self._activity = activity

    def _paused(self) -> bool:
        if self._token.is_cancelled() and not self._token.discard_requested:
            return True
        return self._others_busy.is_set()

    @Slot()
    def run(self) -> None:
        if self._activity is not None:
            self._activity.record("STARTED")
        outcome = run_whole_check(
            self._factory,
            self._settings,
            cancelled=lambda: self._token.discard_requested,
            paused=self._paused,
            progress=self,
        )
        # A pause the person did not ask for: another job or an Apply came first.
        stepped_aside = outcome.state == "paused" and not self._token.is_cancelled()
        if self._activity is not None:
            match outcome.state:
                case "failed":
                    self._activity.record("FAILED", outcome.message)
                case "cancelled" | "paused":
                    self._activity.record("CANCELLED", outcome.message)
                case "busy" | "off" | "no_folders":
                    self._activity.record("BLOCKED", outcome.message)
                case _:
                    self._activity.record("COMPLETED", outcome.message)
        self.finished.emit((outcome, stepped_aside))


class PlaylistCheckController(JobController):
    """The whole check's job, its schedule, and Settings' button and status line."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.job: WindowJob[_CheckWorker] = WindowJob(
            "playlist_check",
            closing_status="Pausing the check for new playlists before exit...",
            label="Checking for new playlists",
            unit="folders",
            controls=CHECK_CONTROLS,
        )
        self.job.on_continue = self._continue
        self.job.continue_ready = lambda: True
        self.schedule = CheckSchedule(started=time.monotonic())
        self.last_outcome: CheckOutcome | None = None
        self._others_busy = threading.Event()
        self._reason = ""
        self._stepped_aside = False
        self._connected_button: object | None = None
        self._watch = QTimer(self)
        self._watch.setInterval(_WATCH_MS)
        self._watch.timeout.connect(self._follow_window)
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.setInterval(_ASKED_AGAIN_MS)
        self._again.timeout.connect(self._start_again)
        self._again_reason = ""
        self._tick = QTimer(self)
        self._tick.setInterval(TICK_MS)
        self._tick.timeout.connect(self.tick)
        # 0.8.64 (review fix): Preview… reads the playlists and Apply writes them on a worker;
        # only the confirmation is on the window's thread.
        self._summary = TaskRunner(window, asked=False)
        self._summary.succeeded.connect(self._show_summary)
        self._catch_up = TaskRunner(window)
        self._catch_up.succeeded.connect(self._on_catch_up_done)
        self._catch_up.failed.connect(self._on_catch_up_failed)
        if window._defer_startup_work:
            self._tick.start()
        QTimer.singleShot(0, self, self._first_look)

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.job,)

    def shutdown(self) -> None:
        """The window is closing: a catch-up still running finishes, its outcome arrives
        nowhere."""

        self._summary.leave_read()
        self._catch_up.discard()
        super().shutdown()

    @Slot()
    def _first_look(self) -> None:
        self.refresh_status()

    # -- when ---------------------------------------------------------------------------------
    def window_busy(self) -> bool:
        """Another job of the window runs, or Review's Apply checks or writes."""

        return bool(self._blocking_job_label())

    def _blocking_job_label(self) -> str:
        window = self._window
        for job in window.controller_jobs():
            if job.key != self.job.key and job.active():
                return job.label or "the current job"
        for job in window.tool_jobs():
            if job.active():
                return job.label or "the current tool job"
        review = getattr(window, "review_apply_controller", None)
        return "checking or applying Review changes" if review is not None and review.busy() else ""

    @Slot()
    def tick(self) -> None:
        """The schedule's look (every 30 s in the desktop application)."""

        self._read_summary(schedule=True)

    def _consider_check(self, checked: int | None, checking: bool) -> None:
        settings = self._window._user_settings
        if checking or self.job.active() or self.job.state == "stopped":
            return
        if not checks_enabled(settings) or self.window_busy():
            return
        reason = self.schedule.due(
            check_mode(settings),
            now=time.monotonic(),
            whole_check_ns=checked,
            now_ns=time.time_ns(),
        )
        if reason is not None:
            self.start(reason=reason)

    @Slot()
    def check_now(self) -> bool:
        """Settings' Check for new playlists now."""

        if self.job.active():
            self._status("A check for new playlists is running.")
            return False
        if not checks_enabled(self._window._user_settings):
            self._status(
                "Turn on Update playlist files and Use the playlist index to check for playlists."
            )
            return False
        reason = self._busy_reason()
        if reason:
            self._status(reason)
            self._window.status_label.setText(reason)
            return False
        return self.start(reason="asked")

    def _continue(self) -> bool:
        return self.start(reason="continued", carried=True)

    @Slot()
    def _start_again(self) -> None:
        """An asked or continued check that stepped aside starts again once the window is
        quiet."""

        reason = self._again_reason
        if not reason or self.job.active() or self.job.state == "stopped":
            return
        if self.window_busy():
            self._again.start()
            return
        self._again_reason = ""
        self.start(reason=reason)

    def start(self, *, reason: str, carried: bool = False) -> bool:
        if self.job.active():
            return False
        self._summary.discard()
        self._again.stop()
        self._reason = reason
        self._stepped_aside = False
        self.last_outcome = None
        self._others_busy.clear()
        token = ScanCancellationToken()
        self.job.begin(None, carried=carried)
        self.job.cancellation = token
        self.job.thread = QThread(self._window)
        activity = (
            self._window.maintenance_controller.activity(
                "Check for new playlists", "Library folders"
            )
            if reason in {"asked", "continued"}
            else None
        )
        self.job.worker = _CheckWorker(
            self._window._session_factory,
            self._window._user_settings,
            token,
            self._others_busy,
            activity,
        )
        self.job.worker.moveToThread(self.job.thread)
        self.job.worker.progress.connect(self._on_progress)
        self.job.worker.file_started.connect(self._checking_file)
        self.job.worker.finished.connect(self._on_finished)
        self.job.worker.finished.connect(self.job.thread.quit)
        self.job.worker.finished.connect(self.job.worker.deleteLater)
        self.job.thread.finished.connect(self._on_thread_finished)
        self.job.thread.finished.connect(self.job.thread.deleteLater)
        self._watch.start()
        self._status("Checking every library folder for new playlists…")
        thread_lifetime.start_worker(self.job.thread, self.job.worker)
        return True

    @Slot()
    def _follow_window(self) -> None:
        """While the check runs, it steps aside when another job of the window starts."""

        if self.job.active() and self.window_busy():
            self._others_busy.set()

    @Slot(int, int)
    def _on_progress(self, done: int, total: int) -> None:
        from beatneat.ui.messages_tools_plex import LISTS_CHECK_FINISH

        self.job.advance(
            done,
            max(done + 1, total)
            if total >= 0
            else max(self.job.total, done + 1)
            if self.job.total
            else None,
        )
        if total == done:
            self._status(LISTS_CHECK_FINISH())

    @Slot(str)
    def _checking_file(self, name: str) -> None:
        from beatneat.ui.messages_tools_plex import LISTS_CHECK_FILE

        self._status(LISTS_CHECK_FILE(name=name))

    @Slot(object)
    def _on_finished(self, result: object) -> None:
        outcome, stepped_aside = result if isinstance(result, tuple) else (None, False)
        if not isinstance(outcome, CheckOutcome):
            return
        self.last_outcome = outcome
        self._stepped_aside = bool(stepped_aside) and not self.job.cancel_requested
        if self._stepped_aside:
            # Out of sight: not shown as paused, and started again at a quiet moment.
            self.schedule.finished("paused", now=time.monotonic())
            self.job.cancellation = None
            self.job.state = "running"
            self._status("The check for new playlists waits for the running work to finish.")
            return
        if outcome.state == "done" and self.job.total:
            self.job.advance(self.job.total, self.job.total)
        self.schedule.finished(outcome.state, now=time.monotonic())
        self._status(outcome.message)
        if self._reason in {"asked", "continued"}:
            if outcome.state == "done":
                self._window.shell.announce(
                    "Playlist check finished",
                    outcome.message,
                    elapsed_seconds=time.monotonic() - self.job.started_at,
                )
            elif outcome.state == "failed":
                self._window._show_operation_failure("Playlist check failed", outcome.message)

    @Slot()
    def _on_thread_finished(self) -> None:
        self._watch.stop()
        outcome = self.last_outcome
        paused_by_person = outcome is not None and outcome.state == "paused"
        self.job.release()
        if self._stepped_aside or not paused_by_person:
            self.job.forget()
        if self._stepped_aside and self._reason in {"asked", "continued"}:
            self._again_reason = self._reason
            self._again.start()
        self.refresh_status()
        surface = getattr(self._window, "job_surface_controller", None)
        if surface is not None:
            surface.refresh_job_bars()
        if self._window._close_after_scan:
            # 0.9.10: closing waited for this check. The window stayed open after it.
            self._window._close_after_scan = False
            self._window.close()

    # -- Settings' line -------------------------------------------------------------------------
    def _group(self) -> Any:
        """Settings' group with the button (its editors, once a deferred group is built)."""

        controls = getattr(self._window, "settings_controls", None)
        group = getattr(controls, "path_naming_settings", None)
        candidates = (group, *getattr(group, "built_editors", tuple)())
        for candidate in candidates:
            button = getattr(candidate, "playlist_check_now_button", None)
            if button is not None and shiboken6.isValid(button):
                return candidate
        return None

    def attach_settings(self, group: Any) -> None:
        """Settings' group was built: its button checks now and its line says the state."""

        button = group.playlist_check_now_button
        if self._connected_button is not button:
            button.clicked.connect(self.check_now)
            self._connected_button = button
        self.refresh_catch_up()

    def _status(self, text: str) -> None:
        group = self._group()
        if group is not None and text:
            group.playlist_check_status.setText(text)

    def _busy_reason(self) -> str:
        if self.job.active():
            return "Available when the playlist check finishes."
        label = self._blocking_job_label()
        return f"Available when {label} finishes." if label else ""

    def refresh_busy_control(self) -> None:
        group = self._group()
        if group is None:
            return
        reason = self._busy_reason()
        enabled = group.playlist_index_enabled_setting.isChecked()
        group.playlist_check_now_button.setEnabled(enabled and not reason)
        group.playlist_check_blocked.setVisible(bool(reason) and enabled)
        group.playlist_check_blocked.setText(reason if enabled else "")

    @Slot()
    def refresh_status(self) -> None:
        """Settings' line (when the playlists were last checked, and how many wait to be caught
        up); the button is connected once its group is built."""

        group = self._group()
        if group is not None:
            self.attach_settings(group)
        else:
            self.refresh_catch_up()

    def refresh_catch_up(self) -> None:
        self._read_summary(schedule=False)

    def _read_summary(self, *, schedule: bool) -> None:
        if self.job.active() or getattr(self._window, "_components_shut_down", False):
            return
        factory = self._window._session_factory
        schedule = schedule or self._summary.phase == "schedule"

        def read(_progress: object) -> tuple[int | None, bool, tuple[tuple[str, Any], ...]]:
            from beatneat.application.playlist_index import playlist_index_for

            index = playlist_index_for(factory)
            return index.whole_check_ns(), index.checking(), index.catch_up()

        def start() -> None:
            self._summary.start("schedule" if schedule else "summary", read)

        self._summary.replace_when_idle(start)

    @Slot(str, object)
    def _show_summary(self, phase: str, result: Any) -> None:
        if self.job.active() or getattr(self._window, "_components_shut_down", False):
            return
        checked, checking, items = result
        words = age_words(checked)
        waiting = len(items)
        if waiting:
            words += (
                f" · {waiting:,} playlist{'' if waiting == 1 else 's'} to catch up (Home lists "
                f"{'it' if waiting == 1 else 'them'})"
            )
        self._status(words)
        if phase == "schedule":
            self._consider_check(checked, checking)
        banners = getattr(self._window, "banners", None)
        if banners is None:
            return
        if not items:
            banners.area.remove(CATCH_UP_KEY)
            return
        banners.show(catch_up_notice(items, self.preview_catch_up, self.leave_catch_up))

    def catch_up_busy(self) -> bool:
        """0.8.64: a catch-up's preview or write runs on its worker."""

        return self._catch_up.busy

    def _write_refused(self) -> bool:
        """0.8.64 (review fix): the desktop's regular write guard (Safe Mode, a window that may
        not write now, the writer lease); the status line says why."""

        from beatneat.ui.track_menu_controller import SAFE_MODE_REASON

        window = self._window
        menu = getattr(window, "track_menu_controller", None)
        if menu is not None:
            reason = menu.change_blocker("files")
        else:
            reason = SAFE_MODE_REASON if window._safe_mode else None
        lease = getattr(window, "writer_lease_controller", None)
        if reason:
            window.status_label.setText(f"Playlists were not caught up · {reason}")
            if lease is not None:
                # 0.9.7: while another program writes, the click asks whether to switch.
                lease.ask_to_write("catch up playlists")
            return True
        return bool(
            lease is not None
            and lease.change_refused(
                window.status_label.setText, action="catch up playlists", ask=True
            )
        )

    @Slot()
    def preview_catch_up(self) -> bool:
        """Preview… : every entry that would change, then Apply in the write confirmation. The
        playlists are read on a worker; False when nothing started (the write guard refused, or
        a catch-up runs)."""

        if self._catch_up.busy:
            self._window.status_label.setText("Playlists are being caught up.")
            return False
        if self._write_refused():
            return False
        factory = self._window._session_factory

        def preview(_progress: Any) -> object:
            from beatneat.application import playlist_catch_up
            from beatneat.application.playlist_index import playlist_index_for

            plan = playlist_catch_up.preview_catch_up(factory)
            if not plan.edits:
                playlist_index_for(factory).forget_catch_up(plan.settled)
            return plan

        return self._catch_up.start("preview", preview)

    def _apply_catch_up(self, plan: Any) -> None:
        """The confirmation, then (the write guard asked again) the write on the worker."""

        window = self._window
        if not plan.edits:
            window.banners.success(
                "Playlists to catch up",
                "Nothing is left to change: the playlists already name the songs' current places.",
            )
            self.refresh_catch_up()
            return
        if not confirm_write(window, catch_up_confirmation(plan.document())):
            return
        # Right before the confirmed write: Safe Mode or another writer may have come since.
        if self._write_refused():
            return
        factory = window._session_factory
        settings = window._user_settings
        confirmation = plan.confirmation_id or ""

        def apply(_progress: Any) -> object:
            from beatneat.application import playlist_catch_up

            try:
                return playlist_catch_up.apply_catch_up(factory, settings, confirmation)
            except playlist_catch_up.CatchUpStopped as stopped:
                return stopped

        self._catch_up.start("apply", apply)

    @Slot(str, object)
    def _on_catch_up_done(self, phase: str, result: object) -> None:
        from beatneat.application.playlist_catch_up import CatchUpStopped

        if phase == "preview":
            self._apply_catch_up(result)
            return
        window = self._window
        if isinstance(result, CatchUpStopped):
            window.banners.problem("Catching up playlists stopped", result.result.message)
        else:
            window.banners.success("Playlists caught up", str(getattr(result, "message", "")))
        self.refresh_status()

    @Slot(str, str)
    def _on_catch_up_failed(self, phase: str, message: str) -> None:
        title = (
            "Playlists to catch up could not be previewed"
            if phase == "preview"
            else "Playlists were not caught up"
        )
        self._window.banners.problem(title, message)
        self.refresh_status()

    @Slot()
    def leave_catch_up(self) -> None:
        """Leave unchanged: the listed playlists leave the list as they are."""

        from beatneat.application.playlist_catch_up import leave_catch_up

        leave_catch_up(self._window._session_factory)
        self.refresh_status()


def catch_up_notice(items: tuple[tuple[str, Any], ...], preview: Any, leave: Any) -> BannerSpec:
    """The notice of ``items`` (the index's list) with Preview… and Leave unchanged."""

    count = len(items)
    plural = count != 1
    state = hashlib.sha256("\n".join(key for key, _record in items).encode()).hexdigest()[:16]
    return BannerSpec(
        key=CATCH_UP_KEY,
        tone="info",
        title="Playlists to catch up",
        text=(
            f"{count:,} playlist{'s' if plural else ''} still name{'' if plural else 's'} a "
            "moved song's old place. They were added or changed after the last check of every "
            "folder, so the Apply that moved the songs didn't see them. Preview shows each "
            "change before anything is written."
        ),
        actions=(
            BannerAction(
                "Preview…",
                preview,
                name="playlistCatchUpPreviewButton",
                tooltip="Show every entry that would change, then choose Catch up or Cancel.",
            ),
            BannerAction(
                "Leave unchanged",
                leave,
                name="playlistCatchUpLeaveButton",
                tooltip="Take these playlists off the list without changing them.",
                dismisses=True,
            ),
        ),
        state=state,
        name="playlistCatchUpBanner",
        health_notice=True,
    )


def catch_up_confirmation(preview: dict[str, Any]) -> WriteConfirmationSpec:
    """The write confirmation of a catch-up preview (``CatchUpPlan.document``)."""

    playlists = preview.get("playlists", ())
    rows = tuple(
        ChangeRow(
            Path(item["path"]).name,
            f"Playlist line {entry['line']}",
            entry["before"],
            entry["after"],
            tooltip=item["path"],
        )
        for item in playlists
        for entry in item["entries"]
    )
    count = len(playlists)
    problems = tuple(
        f"{Path(str(problem.get('path') or '')).name or 'A playlist'}: {problem.get('reason')} "
        "It stays on the list."
        for problem in preview.get("playlist_problems", ())
    )
    return WriteConfirmationSpec(
        title=f"Catch up {count:,} playlist{'' if count == 1 else 's'}",
        summary=(
            "Each playlist's entries are changed to the songs' current places. A verified copy "
            "of each playlist is kept in the recovery folder first, and Activity records the "
            "change."
        ),
        rows=rows,
        steps=(
            "Read each playlist again; stop if it changed since this preview.",
            "Keep a verified copy of each playlist in the recovery folder.",
            "Replace each playlist with its new version, without overwriting.",
            "Record one line in Activity.",
        ),
        problems=problems,
        reversibility=(
            "Undo in Activity puts each playlist back from its copy, as long as nobody changed "
            "the playlist after this catch-up."
        ),
        unchanged=("The songs themselves", "Every other playlist"),
    )


__all__ = [
    "CATCH_UP_KEY",
    "CHECK_CONTROLS",
    "TICK_MS",
    "PlaylistCheckController",
    "catch_up_confirmation",
    "catch_up_notice",
]
