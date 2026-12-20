"""The desktop's database writer lease: read-only state, refused changes and Take over writing.

``WriterLeaseController`` follows the window's ``DesktopWriter`` (``attach_database_writer``): the
title, the top bar's Read-only chip and the read-only banner (``window.banners.follow_writer``)
show who holds the lease; a change the lease refuses is reported once (``change_refused``,
``show_database_write_refused``). **Take over writing...** asks the automation API server holding
the lease to drain (``ui/writer_takeover.py``): it checks the route, asks for confirmation, waits
off the GUI thread with a progress window that can stop waiting, and reports how it ended; **Let
the server continue** cancels a drain. The wait's cancellation stays on the window, where closing
stops it; ``writer_takeover_access`` (tests replace it with a fake transport) stays there too.
The window's public writer interface (``attach_database_writer``, ``take_over_writing``, ...)
delegates here.

0.8.20: the server a take-over drained (``drained_server``) is started again when the
window closes (``shutdown``, ``restart_drained_server_on_close``): the command line, folder and
log it published, detached (``automation/server_restart.py``). A restart that fails is recorded,
and the next window says so in a banner (``show_server_restart_failure``); a server that
published no command line is named at the close with how to start it again.

0.8.59: **Hand writing to the server...** (``ui/writer_handover.py``): while this window writes,
a background probe (at the start, when the writer changes and every 30 s) looks for a read-only
automation API server on this computer; when one answers, the writer chip shows "Writing here"
with the action, and Settings' "Who writes" row offers it too. The action confirms, waits for
the window's own work (``desktop_work_in_progress``; Cancel changes nothing), saves the interface
positions waiting for their delay, then hands over on a background thread and reports how it
ended. Closing the window waits for a hand-over that has started.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from functools import partial
from pathlib import Path
from time import monotonic_ns
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from beatneat import APP_NAME
from beatneat.automation.access import connection_file_path, read_token_file
from beatneat.automation.desktop_server import (
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerUnavailable,
    DesktopVersionMismatch,
    local_api_holder,
)
from beatneat.automation.server_restart import (
    RestartResult,
    manual_start_hint,
    record_failure,
    start_detached,
    take_failure,
)
from beatneat.config import UserSettings
from beatneat.db.engine import database_path_of
from beatneat.db.writer_lease import LeaseHolder, _process_exists
from beatneat.installation_guard import (
    INSTALLATION_CHANGED_MESSAGE,
    current_installation,
    installation_changed,
)
from beatneat.logging import diagnostic_event
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import WriterOffer, read_only_reason
from beatneat.ui.desktop_writer import (
    DESKTOP_WRITER_KIND,
    DesktopWriter,
    album_files_left_message,
    unclosed_changes_message,
)
from beatneat.ui.home_recovery import ServerRecovery, failed_checks_line, server_recovery
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_controller import WindowController
from beatneat.ui.writer_handover import (
    HAND_OVER_TEXT,
    HANDOVER_STAGES,
    HandoverOutcome,
    HandoverStage,
    WaitingServerFound,
    failed_handover,
    find_waiting_server,
    hand_writing_to_server,
)
from beatneat.ui.writer_handover_dialog import (
    WriterHandoverDialogs,
    WriterHandoverProgressDialog,
    work_text,
)
from beatneat.ui.writer_takeover import (
    API_SERVER_KIND,
    CANCEL_DRAIN_TEXT,
    MCP_SERVER_KIND,
    TAKEOVER_STAGES,
    CancelDrainOutcome,
    DrainedServer,
    ServerCheck,
    TakeoverCancellation,
    TakeoverOutcome,
    TakeoverRoute,
    TakeoverStage,
    cancel_server_drain,
    check_server,
    take_over_from_server,
    takeover_route,
)
from beatneat.ui.writer_takeover_dialog import WriterTakeoverDialog, WriterTakeoverProgressDialog

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.writer_handover_settings import WriterHandoverRow


# 0.7.80: the two background tasks of "Take over writing…" (the status read, then the take-over).
_TAKEOVER_CHECK = "writer_takeover_check"
_MANUAL_CHECK = "writer_status_only"
_REVIEW_OUTCOMES = {
    label.text: label
    for label in (
        words.WRITER_NOT_APPROVED,
        words.WRITER_NOT_APPLIED,
        words.WRITER_NOT_BOTH,
        words.WRITER_NONE_APPROVED,
        words.WRITER_NOT_KEPT,
        words.WRITER_NOT_SAVED,
        words.WRITER_NOT_RECORDED,
        words.WRITER_NOT_VALUES,
    )
}


_TAKEOVER_RUN = "writer_takeover"
# 0.8.20: the banner of a drained server the last window could not start again.
SERVER_RESTART_FAILED_KEY: Final = "server-restart-failed"
# 0.8.59: Hand writing to the server: how often a window that writes looks for a read-only
# automation server beside it, and how often the wait for its own work looks again.
HANDOVER_PROBE_MS: Final = 30_000
HANDOVER_WAIT_POLL_MS: Final = 500
_HANDOVER_PROBE = "writer_handover_probe"
_RECOVERY_PROBE = "checking the server's recovery"
_HANDOVER_RUN = "writer_handover"
WRITING_HERE_CHIP: Final = "Writing here"
HANDING_OVER_CHIP: Final = "Handing over…"
_WORK_INPUT: Final = frozenset(
    {
        QEvent.Type.ContextMenu,
        QEvent.Type.Drop,
        QEvent.Type.InputMethod,
        QEvent.Type.KeyPress,
        QEvent.Type.KeyRelease,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease,
        QEvent.Type.Shortcut,
        QEvent.Type.TabletPress,
        QEvent.Type.TabletRelease,
        QEvent.Type.TouchBegin,
        QEvent.Type.TouchEnd,
        QEvent.Type.Wheel,
    }
)


class WriterLeaseController(WindowController):
    """Follows the database writer lease and runs Take over writing."""

    _server_connection_checked = Signal(str, bool, str, str, object, bool)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        # 0.7.80: the desktop's database writer lease (attach_database_writer); a window without
        # one (tests, embedders) writes as before.
        self._database_writer: DesktopWriter | None = None
        self._server_holder: str | None = None
        # A status read on the drain route is evidence for the offer only. It never
        # grants a server connection, starts a drain or bypasses the takeover checks.
        self._checked_server: tuple[LeaseHolder, bool] | None = None
        self._checking_server: LeaseHolder | None = None
        self._checking_revision = 0
        self._server_issue: tuple[str, str] | None = None
        self._review_request_blocker: str | None = None
        self._shown_writer_facts: tuple[str, str | None, bool, str, WriterOffer] | None = None
        self._server_connection_checked.connect(self._show_server_connection)
        self._tool_server_probe = TaskRunner(self)
        self._tool_server_probe.succeeded.connect(self._on_tool_server_found)
        self._server_recovery: tuple[str, ServerRecovery] | None = None
        self._recovery_timer = QTimer(self)
        self._recovery_timer.setInterval(5000)
        self._recovery_timer.timeout.connect(self._refresh_server_recovery)
        self._installation_timer = QTimer(self)
        self._installation_timer.setInterval(250)
        self._installation_timer.timeout.connect(self._offer_installation_restart)
        self._installation_notice: QMessageBox | None = None
        self._database_writer_runs_seen = 0
        self._initial_recovery = False
        self._closing = False
        self._writer_takeover_progress = ""
        self._writer_takeover_dialog: WriterTakeoverProgressDialog | None = None
        self._writer_takeover_runner = TaskRunner(self._window)
        self._writer_takeover_runner.succeeded.connect(self._on_writer_takeover_finished)
        self._writer_takeover_runner.failed.connect(self._on_writer_takeover_failed)
        self._writer_takeover_runner.progress.connect(self._on_writer_takeover_progress)
        # "Let the server continue (cancel the drain)" in the notice of a timeout or stopped wait.
        self._drain_cancel_runner = TaskRunner(self._window)
        self._drain_cancel_runner.succeeded.connect(self._on_drain_cancel_finished)
        self._drain_cancel_runner.failed.connect(self._on_drain_cancel_failed)
        self._drain_cancel_runner.progress.connect(self._on_drain_cancel_progress)
        # 0.8.20: the automation API server this window drained, started again
        # when the window closes; how it is started and whether a process is still running
        # (tests replace them with fakes).
        self.drained_server: DrainedServer | None = None
        self.start_server: Callable[..., RestartResult] = start_detached
        self.process_exists: Callable[[int], bool] = _process_exists
        # 0.8.59: Hand writing to the server (ui/writer_handover.py): the read-only automation
        # server found beside this window, the probe that looks for it, the wait for this
        # window's own work and the hand-over (tests replace the finder and the dialogs).
        self.handover_server: WaitingServerFound | None = None
        self._handover_refusal = ""
        self.find_waiting_server: Callable[[UserSettings], WaitingServerFound | None] = (
            find_waiting_server
        )
        self.handover_dialogs: type[WriterHandoverDialogs] = WriterHandoverDialogs
        self.handover_timeout_seconds: float | None = None  # None: the module's timeout
        self._handover_probe = TaskRunner(self)
        self._handover_probe.succeeded.connect(self._on_handover_probe_finished)
        self._handover_probe.failed.connect(self._on_handover_probe_failed)
        self._handover_probe_timer = QTimer(self)
        self._handover_probe_timer.setInterval(HANDOVER_PROBE_MS)
        self._handover_probe_timer.timeout.connect(self.probe_handover_server)
        self._handover_wait_timer = QTimer(self)
        self._handover_wait_timer.setInterval(HANDOVER_WAIT_POLL_MS)
        self._handover_wait_timer.timeout.connect(self._poll_handover_wait)
        self._handover_runner = TaskRunner(self._window)
        self._handover_runner.succeeded.connect(self._on_handover_finished)
        self._handover_runner.failed.connect(self._on_handover_failed)
        self._handover_runner.progress.connect(self._on_handover_progress)
        self._handover_target: WaitingServerFound | None = None
        self._handover_dialog: WriterHandoverProgressDialog | None = None
        self._handover_progress = ""

    def shutdown(self) -> None:
        """The window is closing: start the automation API server it drained again."""

        self._closing = True
        self._installation_timer.stop()
        self._recovery_timer.stop()
        self._tool_server_probe.discard()
        # 0.8.59: no more looking for a server; a wait for this window's work ends (nothing had
        # changed yet). A hand-over that started is waited for by the close itself.
        if self._handover_target is not None and not self._handover_runner.busy:
            self._end_handover_wait("", refresh=False)
        self._handover_probe_timer.stop()
        self._handover_probe.discard()
        application = QApplication.instance()
        if application is not None:
            application.removeEventFilter(self)
        drained, self.drained_server = self.drained_server, None
        if drained is not None:
            self.restart_drained_server(drained)

    def restart_drained_server(self, drained: DrainedServer) -> RestartResult | None:
        """Start ``drained`` again (``restart_drained_server_on_close``); ``None`` when it was
        not started (left stopped by the setting, still running, or its command is unknown)."""

        if self._window._user_settings.restart_drained_server_on_close != "restart":
            diagnostic_event("server_restart", outcome="left", reason="setting")
            return None
        process_id = drained.holder.process_id
        if process_id is not None and self.process_exists(process_id):
            # Its drain was cancelled, or it still drains: it never exited.
            diagnostic_event("server_restart", outcome="not_needed", reason="still running")
            return None
        writer = self._database_writer
        current = None if writer is None else writer.holder_record
        if (
            writer is not None
            and writer.state == "read_only"
            and current is not None
            and current.holder != drained.holder.holder
        ):
            # Another process writes now (a server someone started): not this window's to start.
            diagnostic_event("server_restart", outcome="not_needed", reason="another holder")
            return None
        command = drained.command
        if command is None:
            self._ask_to_start_by_hand(drained)
            diagnostic_event("server_restart", outcome="unknown_command")
            return None
        result = self.start_server(
            command,
            token=drained.target.token,
            playback_token=self._playback_token(drained),
        )
        if result.started:
            diagnostic_event(
                "server_restart",
                outcome="started",
                process_id=result.process_id,
                command=command.display(),
            )
        else:
            data_dir = self._data_dir()
            if data_dir is not None:
                record_failure(data_dir, reason=result.reason, command=command.display())
            diagnostic_event(
                "server_restart", outcome="failed", reason=result.reason, command=command.display()
            )
        return result

    @staticmethod
    def _playback_token(drained: DrainedServer) -> str | None:
        published = drained.published or {}
        path = published.get("playback_token_file")
        return read_token_file(Path(path)) if isinstance(path, str) and path else None

    def _data_dir(self) -> Path | None:
        database = database_path_of(self._window._session_factory)
        return None if database is None else database.parent

    def _ask_to_start_by_hand(self, drained: DrainedServer) -> None:
        """The closing window names the stopped server and how to start it (no command line).

        A window that is not on screen (closed by the system, a test) cannot say so: the next
        desktop start shows it as a banner instead."""

        hint = manual_start_hint(drained.published)
        if not self._window.isVisible():
            data_dir = self._data_dir()
            if data_dir is not None:
                record_failure(
                    data_dir,
                    reason="it did not say how it was started (an older version), so it could "
                    "not be started again automatically.",
                    command=hint,
                )
            return
        QMessageBox.information(
            self._window,
            "Start the automation API server again",
            "This window stopped the automation API server for Take over writing, but that "
            "server did not say how it was started (an older version), so it can't be started "
            "again automatically. Until it runs, nothing writes in the background (automation, "
            "operation runs, Plex health and sync from the API).\n\n"
            f"Start it with: {hint}.",
        )

    def show_server_restart_failure(self) -> None:
        """The banner of a drained server the last window could not start again (once)."""

        data_dir = self._data_dir()
        failure = None if data_dir is None else take_failure(data_dir)
        if failure is None:
            return
        when = failure["failed_at"]
        with suppress(ValueError):
            when = datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M")
        command = failure["command"]
        self._window.banners.problem(
            "The automation API server didn't restart",
            f"When BeatNeat closed at {when}, it couldn't start the automation API server it "
            f"had stopped for Take over writing: {failure['reason']}"
            + (f"\n\nStart it again with: {command}" if command else ""),
            tone="warning",
            key=SERVER_RESTART_FAILED_KEY,
            name="serverRestartFailedBanner",
        )

    def attach_database_writer(self, writer: DesktopWriter) -> None:
        """Follow the desktop's database writer lease (0.7.80, ``ui/desktop_writer.py``).

        The top bar shows a chip and the title says "Read-only" while another process holds the
        lease (or this window's later recovery runs or failed). When a change made later takes
        the lease, the recovery that follows ends as a start that took the lease does: released
        work is resumed, otherwise the transactions that need attention are inspected.
        """

        if self._database_writer is not None:
            return
        self._database_writer = writer
        self._database_writer_runs_seen = writer.recovery_runs
        self._initial_recovery = writer.state == "recovering"
        self._show_recovery_progress(writer)
        self._window._database_writer_changed.connect(self._on_database_writer_changed)
        self._window._database_write_refused.connect(self.show_database_write_refused)

        def changed() -> None:
            with suppress(RuntimeError):  # the window is already gone
                self._window._database_writer_changed.emit()

        writer.add_listener(changed)
        application = QApplication.instance()
        if application is not None and current_installation() is not None:
            application.installEventFilter(self)
            self._installation_timer.start()
        self.show_database_writer_state()
        self.probe_tool_server()
        # 0.8.59: a read-only automation server beside this window that writes.
        self.probe_handover_server()
        # 0.8.20: the last window could not start the server it had drained.
        self.show_server_restart_failure()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # The worker watcher does the file scan. Suppress action input even if
        # it arrives before the next GUI timer tick, but permit cleanup signals
        # and the normal window close path.
        if (
            installation_changed()
            and event.type() in _WORK_INPUT
            and isinstance(watched, QWidget)
            and watched.window() is not self._installation_notice
        ):
            self._offer_installation_restart()
            return True
        return False

    @Slot()
    def _offer_installation_restart(self) -> None:
        if not installation_changed() or self._installation_notice is not None:
            return
        self._installation_timer.stop()
        self.show_database_writer_state()
        self._window.status_label.setText(INSTALLATION_CHANGED_MESSAGE)
        notice = QMessageBox(
            QMessageBox.Icon.Warning,
            "Restart BeatNeat",
            INSTALLATION_CHANGED_MESSAGE,
            QMessageBox.StandardButton.Close,
            self._window,
        )
        notice.setObjectName("installationChangedNotice")
        notice.setAccessibleName("Restart BeatNeat")
        notice.setInformativeText("BeatNeat will finish or safely stop active work as it closes.")
        notice.button(QMessageBox.StandardButton.Close).setText("Close BeatNeat")
        notice.setWindowModality(Qt.WindowModality.ApplicationModal)
        notice.finished.connect(self._window.close)
        self._installation_notice = notice
        notice.show()

    def report_database_write_refused(self, message: str) -> None:
        """Show a change the writer lease refused (any thread: the exception hooks call it)."""

        with suppress(RuntimeError):  # the window is already gone
            self._window._database_write_refused.emit(message)

    @Slot(str)
    def show_database_write_refused(self, message: str) -> None:
        self.show_database_writer_state()
        self._window.status_label.setText("Change refused · " + self.database_refusal_label())
        # 0.8.15: a banner (one, updated by each refusal) rather than a box.
        self._window.banners.write_refused(message)

    def change_refused(
        self, show: Callable[[str], None], *, action: str = "make this change"
    ) -> bool:
        """Refuse a change whose first step is not a database write while read-only (0.7.80).

        The writer lease's guard refuses a database write before it runs, and every journaled
        writer records its intent first. Truncated-frame repair rewrites a file before it records
        it, backup pruning records nothing and Clear All moves files even when its activity
        record is refused, so they ask first (``DesktopWriter.check_change``: a free lease is
        taken, as a write would take it).
        """

        writer = self._database_writer
        if writer is None:
            return False
        refusal = writer.check_change()
        if refusal is None:
            return False
        self.show_database_writer_state()
        reason = (
            self.read_only_change_reason(action)
            if self._window.database_writer_state == "read_only"
            else refusal
        )
        show("Not started · " + reason)
        return True

    # ---- 0.8.x (unreleased, part X5): Review's decisions and writes in a read-only window -----
    # Example: 14 proposals were approved in a window opened while the
    # automation API server held the lease. Each approval ran on its job, the lease refused it
    # there, and Review said "Review changed · refreshed current state" with the reason in a
    # tooltip: none was saved, and nothing said so. Review now asks before it starts and says
    # why nothing happened, in its status line, the window's status line and the write-refused
    # banner.

    def review_refusal_text(self, done: str, verb: str) -> str:
        """Why a Review change did not happen, in plain words: ``done`` says what did not
        happen ("Not approved"), ``verb`` what the user wanted to do ("approve")."""

        label = _REVIEW_OUTCOMES.get(done)
        return f"{label() if label else done} · {self._review_reason(verb)}"

    def review_read_only_hint(self, verb: str) -> str:
        """While this window may not write: what a Review control will say, for its tooltip and
        the apply bar (empty while it may)."""

        if self._window.database_writer_state == "ready":
            return ""
        reason = self._review_reason(verb)
        return reason[:1].upper() + reason[1:]

    def _review_reason(self, verb: str) -> str:
        return self._transition_reason(verb) or self.read_only_change_reason(verb)

    def _transition_reason(self, verb: str) -> str:
        if installation_changed():
            return INSTALLATION_CHANGED_MESSAGE
        writer = self._database_writer
        state = self._window.database_writer_state
        if state == "recovering":
            return "startup recovery is running; try again in a moment."
        if state == "recovery_failed":
            return "read-only: startup recovery failed. Close BeatNeat and start it again."
        if writer is not None and getattr(writer, "handing_over", False):
            # 0.8.59: no change starts here while writing is handed to the server.
            return f"this window is handing writing to the server; {verb} again in a moment."
        return ""

    def account_connection_hint(self) -> str:
        """Describe the current holder without probing or changing it from the setup page."""
        if self._window.database_writer_state == "ready":
            return ""
        if (
            reason := self._transition_reason("connect your AcoustID account")
            or self._version_refusal()
        ):
            return reason[:1].upper() + reason[1:]
        return {
            WriterOffer.TAKE_OVER: words.SETUP_SERVER_WRITING,
            WriterOffer.CHECK: words.SETUP_SERVER_WAIT,
            WriterOffer.CHECKING: words.SETUP_SERVER_WAIT,
            WriterOffer.SERVER: words.SETUP_SERVER_WAIT,
            WriterOffer.HELPER: words.SETUP_HELPER_WRITING,
            WriterOffer.WINDOW: words.SETUP_WINDOW_WRITING,
            WriterOffer.PROCESS: words.SETUP_PROCESS_WRITING,
        }[self.writer_offer()]()

    def writer_offer(self) -> WriterOffer:
        """One decision for the chip, banner, Settings, Review and unrouted tools."""
        record = getattr(self._database_writer, "holder_record", None)
        if not isinstance(record, LeaseHolder):
            return WriterOffer.PROCESS
        if record.kind == MCP_SERVER_KIND:
            return WriterOffer.HELPER
        if record.kind == DESKTOP_WRITER_KIND:
            return WriterOffer.WINDOW
        if record.kind != API_SERVER_KIND:
            return WriterOffer.PROCESS
        if not local_api_holder(record) or installation_changed():
            return WriterOffer.SERVER
        if self._checking_server == record and self._writer_takeover_runner.phase == _MANUAL_CHECK:
            return WriterOffer.CHECKING
        if self._checked_server is not None and self._checked_server[0] == record:
            answered = self._checked_server[1]
        else:
            answered = not record.quiet_since and self.tool_server_connected()
        return WriterOffer.TAKE_OVER if answered else WriterOffer.CHECK

    def read_only_change_reason(self, action: str) -> str:
        """Name this window's current writer in the shared read-only sentence."""
        return self._version_refusal() or read_only_reason(action, offer=self.writer_offer())

    def refuse_review_change(self, done: str, verb: str, show: Callable[[str], None]) -> bool:
        """Before a Review decision or write starts: refuse it, visibly, while this window may
        not write (``DesktopWriter.check_change``: a free lease is taken first, as a write would
        take it). True when refused."""

        writer = self._database_writer
        if writer is None or writer.check_change() is None:
            return False
        self.show_review_refusal(self.review_refusal_text(done, verb), show)
        return True

    def show_review_refusal(self, text: str, show: Callable[[str], None]) -> None:
        """Say that a Review change did not happen: where it was asked (``show``), the window's
        status line and the write-refused banner."""

        self.show_database_writer_state()
        show(text)
        self._window.status_label.setText(text)
        self._window.banners.write_refused(text)

    def database_refusal_label(self) -> str:
        if installation_changed():
            return INSTALLATION_CHANGED_MESSAGE
        state = self._window.database_writer_state
        if state == "recovering":
            return "startup recovery is running"
        if state == "recovery_failed":
            return "read-only (startup recovery failed)"
        writer = self._database_writer
        if writer is not None and getattr(writer, "handing_over", False):
            return "handing writing to the server"
        return "read-only (another BeatNeat process holds the database writer lease)"

    def _show_recovery_progress(self, writer: DesktopWriter) -> None:
        if self._server_recovery is not None:
            holder = self.tool_server_holder()
            if holder is not None and holder.holder == self._server_recovery[0]:
                return
            self._server_recovery = None
            self._recovery_timer.stop()
        text = ""
        if writer.state == "recovering":
            part = writer.recovery_progress or "Checking interrupted changes."
            text = f"{part} You can browse while changes wait."
        elif writer.state == "recovery_failed" or (
            writer.state == "ready" and bool(getattr(writer, "failed_checks", ()))
        ):
            text = failed_checks_line(
                getattr(writer, "failed_checks", ()), getattr(writer, "recovery_started_at", None)
            )
        self._set_recovery_line(text)

    def _set_recovery_line(self, text: str) -> None:
        line = self._window.home_workspace.recovery_line
        if line.text() != text:
            line.setText(text)
            line.setAccessibleName(text or "Checking interrupted changes")
            line.setVisible(bool(text))

    @Slot()
    def _on_database_writer_changed(self) -> None:
        if self._closing or getattr(self._window, "_components_shut_down", False):
            return
        if installation_changed():
            self._offer_installation_restart()
            return
        writer = self._database_writer
        if writer is None:
            return
        self._show_recovery_progress(writer)
        if writer.state == "recovering" and writer.recovery_progress:
            # Each new family updates just the Home line, without another server probe.
            return
        self.show_database_writer_state()
        self.probe_tool_server()
        self.probe_handover_server()
        state = writer.state
        if state == "recovering":
            self._window.status_label.setText(
                "Took the database writer lease · startup recovery runs first; changes are "
                "refused until it has finished"
            )
            return
        if writer.recovery_runs == self._database_writer_runs_seen:
            return
        # The first recovery and a later acquisition both finish here.
        self._database_writer_runs_seen = writer.recovery_runs
        initial, self._initial_recovery = self._initial_recovery, False
        if state != "ready":
            # 0.8.15: the read-only banner says so (WindowBanners.follow_writer).
            return
        # 0.8.64: settings the server saved while this window was read-only (from the browser
        # or an agent) become the window's own and show in Settings, so no later save here puts
        # them back. Read once the window accepts changes, so what follows a changed setting
        # may write.
        if not initial:
            self._window.settings_form.refresh_from_database()
        if writer.unclosed_changes:
            self._window.show_startup_health_notice(
                "An interrupted change could not be closed",
                unclosed_changes_message(writer.unclosed_changes),
            )
        if left := getattr(writer, "album_files_left", ()):
            self._window.show_startup_health_notice(
                "Some files didn't follow their album", album_files_left_message(left)
            )
        self._window.home_workspace.refresh_requested.emit()
        self._window.status_label.setText(
            "Startup recovery finished · this window holds the database writer lease and "
            "accepts changes"
        )
        # 0.8.64: a final frame repair whose cleanup still waits is shown in Needs you.
        check_repair_cleanups(self._window)
        if writer.recovered_jobs:
            self._window.resume_recovered_jobs(writer.recovered_jobs)
        else:
            self._window.inspect_transaction_recovery_in_background()

    def tool_server_holder(self) -> LeaseHolder | None:
        writer = self._database_writer
        if (
            writer is None
            or writer.state != "read_only"
            or self._window._safe_mode
            or installation_changed()
        ):
            return None
        holder = getattr(writer, "holder_record", None)
        return holder if isinstance(holder, LeaseHolder) and local_api_holder(holder) else None

    def unrouted_tool_reason(self) -> str | None:
        """Say why a tool that still needs the desktop writer cannot start."""

        if self._window.database_writer_state == "ready":
            return None
        return self._review_reason("run this tool")

    def probe_tool_server(self) -> None:
        """Check the candidate writer before offering routed menu actions."""

        if (
            self.tool_server_holder() is None
            or self.tool_server_connected()
            or self._tool_server_probe.busy
        ):
            return
        self._tool_server_probe.start(
            "checking the automation server", lambda _progress: self.connect_tool_server()
        )

    @Slot(str, object)
    def _on_tool_server_found(self, _phase: str, server: object) -> None:
        """Announce an initial connection. A recovery refresh never owns the status bar."""

        if _phase != _RECOVERY_PROBE and server is not None and self.tool_server_connected():
            self._window.status_label.setText(SERVER_MODE_LABEL)

    @Slot()
    def _refresh_server_recovery(self) -> None:
        """Recheck only while a server result is on Home. All I/O stays on the worker."""
        if self._closing or self._database_writer is None:
            return
        self._show_recovery_progress(self._database_writer)
        holder = self.tool_server_holder()
        if holder is not None:
            self._tool_server_probe.start(
                _RECOVERY_PROBE, lambda _progress: self.connect_tool_server(expected_holder=holder)
            )

    def connect_tool_server(
        self, *, expected_holder: LeaseHolder | None = None
    ) -> DesktopServer | None:
        """Connect from the tool worker after proving the current lease."""

        holder = self.tool_server_holder()
        if expected_holder is not None and holder != expected_holder:
            raise DesktopServerUnavailable("The database writer changed. Review the action again.")
        if holder is None:
            return None
        database = database_path_of(self._window._session_factory)
        if database is None:
            raise DesktopServerUnavailable("The application database is unavailable.")
        requested = monotonic_ns()
        try:
            client = DesktopServer.connect(database, holder, self._window._user_settings)
        except DesktopServerUnavailable as error:
            issue = str(error) if isinstance(error, DesktopVersionMismatch) else ""
            self._server_connection_checked.emit(
                holder.holder,
                False,
                issue,
                "",
                server_recovery(requested, error.recovery),
                not isinstance(error, DesktopServerDisconnected),
            )
            raise
        # A different release can still answer queries, but cannot accept a change.
        issue = getattr(client, "write_refusal", "")
        self._server_connection_checked.emit(
            holder.holder,
            not issue,
            issue,
            client.review_request_blocker() or "",
            server_recovery(requested, getattr(client, "recovery", None)),
            bool(issue),
        )
        return client

    @Slot(str, bool, str, str, object, bool)
    def _show_server_connection(
        self,
        holder_id: str,
        available: bool,
        issue: str,
        review_blocker: str = "",
        recovery: ServerRecovery | None = None,
        keep_manual_check: bool = False,
    ) -> None:
        """Every connection made or refused comes here, a timer's and a view switch's too. Only a
        change in who writes, or in whether that server answers, redraws the writer state (the
        chip, the banner, Review's buttons), and none writes the status line: that belongs to what
        the window's own work says."""

        holder = self.tool_server_holder()
        if self._closing or holder is None or holder.holder != holder_id:
            return
        if recovery is not None:
            if self._server_recovery is not None and self._server_recovery[0] == holder_id:
                last = self._server_recovery[1]
                if recovery.requested < last.requested or (
                    recovery.runs and recovery.runs < last.runs
                ):
                    return
            self._server_recovery = (holder_id, recovery)
            self._set_recovery_line(recovery.text)
            if not recovery.text:
                self._recovery_timer.stop()
            elif not self._recovery_timer.isActive():
                self._recovery_timer.start()
        # A version or publication refusal is about tool access. It says nothing
        # about a separate status reply from this same lease holder. Only a new
        # connection or a failed attempt to get a reply supersedes that check.
        if not keep_manual_check:
            self._checked_server = None
        self._server_holder = holder_id if available else None
        self._server_issue = (holder_id, issue) if issue else None
        prior_blocker = self._review_request_blocker
        self._review_request_blocker = review_blocker or None
        if (
            prior_blocker != self._review_request_blocker
            or self._writer_facts() != self._shown_writer_facts
        ):
            self.show_database_writer_state()

    def _version_refusal(self) -> str:
        """Only show a warning for the server that still holds this lease."""
        if self._server_issue is not None:
            holder = self.tool_server_holder()
            if holder is not None and holder.holder == self._server_issue[0]:
                return self._server_issue[1]
        return ""

    def _writer_facts(self) -> tuple[str, str | None, bool, str, WriterOffer]:
        """Who writes, and whether that server answers: what the window shows about writing."""

        record = getattr(self._database_writer, "holder_record", None)
        holder = record.describe() if isinstance(record, LeaseHolder) else None
        state = self._window.database_writer_state
        refusal = self._handover_refusal if state == "ready" else self._version_refusal()
        return state, holder, self.tool_server_connected(), refusal, self.writer_offer()

    def tool_server_connected(self) -> bool:
        holder = self.tool_server_holder()
        return holder is not None and holder.holder == self._server_holder

    def review_request_blocker(self) -> str | None:
        """Explain an old server before Undo asks, using the worker's last connection."""

        if not self.tool_server_connected():
            self.probe_tool_server()
            return "Waiting for the automation server to connect. Try Undo again once it connects."
        return self._review_request_blocker

    def show_database_writer_state(self) -> None:
        # Read before drawing: a writer that changes meanwhile is then drawn at the next check.
        facts = self._writer_facts()
        writer = self._database_writer
        state, _, server_connected, server_refusal, offer = facts
        if self._checked_server is not None and (
            state != "read_only"
            or self._checked_server[0] != getattr(writer, "holder_record", None)
        ):
            self._checked_server = None
        taking_over = (
            state == "read_only"
            and self._writer_takeover_runner.busy
            and self._writer_takeover_runner.phase != _MANUAL_CHECK
        )
        detail = server_refusal or ("" if writer is None else writer.refusal() or "")
        handing_over = self.handover_active
        if installation_changed():
            self._window.top_bar.set_writer_state(
                "Restart needed", tone="warning", lock=True, detail=INSTALLATION_CHANGED_MESSAGE
            )
        elif handing_over:
            # 0.8.59: waiting for this window's work, or handing writing to the server.
            self._window.top_bar.set_writer_state(
                HANDING_OVER_CHIP,
                tone="accent",
                detail=f"Handing writing to the server: {self._handover_progress or 'working'}.",
            )
        elif taking_over:
            self._window.top_bar.set_writer_state(
                "Taking over…",
                tone="accent",
                detail=f"Taking over writing: {self._writer_takeover_progress}. {detail}",
                taking_over=True,
            )
        elif state == "read_only":
            self._window.top_bar.set_writer_state(
                words.WRITER_READ_ONLY(),
                tone="neutral",
                lock=True,
                detail=server_refusal or self._writer_explanation(offer),
                can_take_over=offer is WriterOffer.TAKE_OVER,
                can_check=offer is WriterOffer.CHECK,
            )
        elif state == "recovering":
            self._window.top_bar.set_writer_state("Recovering", tone="accent", detail=detail)
        elif state == "recovery_failed":
            self._window.top_bar.set_writer_state(
                "Read-only · recovery failed", tone="danger", detail=detail
            )
        elif server_refusal:
            self._window.top_bar.set_writer_state(
                WRITING_HERE_CHIP, tone="warning", detail=server_refusal
            )
        elif self.handover_server is not None:
            # 0.8.59: this window writes beside a read-only automation server.
            self._window.top_bar.set_writer_state(
                WRITING_HERE_CHIP,
                tone="neutral",
                detail="This window writes the library database. The automation server on this "
                f"computer runs read-only beside it; {HAND_OVER_TEXT} (this chip's menu) lets "
                "the server write instead.",
                can_hand_over=True,
            )
        else:
            self._window.top_bar.set_writer_state(None)
        self._refresh_handover_row()
        self.refresh_window_title()
        maintenance = getattr(self._window, "maintenance_controller", None)
        if maintenance is not None:
            maintenance.refresh_busy_controls()
        # 0.8.x (unreleased, part X5): Review's decisions and Apply say what they will do now.
        selection = getattr(self._window, "review_selection_controller", None)
        if writer is not None and selection is not None:
            selection.update_review_decision_actions()
            selection.update_file_write_actions()
            selection.update_review_operator_guidance()
        if hasattr(self._window, "banners"):
            self._window.banners.follow_writer(
                writer,
                offer,
                taking_over=taking_over,
                progress=self._writer_takeover_progress,
                server_connected=server_connected,
                server_refusal=server_refusal,
                handing_over=handing_over,
            )
        self._shown_writer_facts = facts

    # ---- 0.8.59: hand writing to the automation server (ui/writer_handover.py) -----------------
    @property
    def handover_active(self) -> bool:
        """Waiting for this window's work, or handing writing to the server."""

        return self._handover_target is not None

    def handover_running(self) -> bool:
        """The hand-over itself has started (writing was let go of): closing waits for it."""

        return self._handover_runner.busy

    def _refresh_handover_row(self) -> None:
        controls = getattr(self._window, "settings_controls", None)
        self.refresh_handover_row(getattr(controls, "writer_handover_row", None))

    def refresh_handover_row(self, row: WriterHandoverRow | None) -> None:
        """Settings' "Who writes" row (0.8.59), once Settings has been built."""

        if row is None:
            return
        writer = self._database_writer
        state = self._window.database_writer_state
        offer = self.writer_offer()
        if self.handover_active:
            text = f"Handing writing to the server: {self._handover_progress or 'working'}."
        elif writer is None or state == "ready":
            text = self._handover_refusal or (
                "This window writes the library database. The automation server on this "
                "computer runs read-only beside it."
                if self.handover_server is not None
                else "This window writes the library database. No read-only automation server "
                "answers on this computer, so there is nothing to hand writing to."
            )
        elif state == "read_only":
            text = self._version_refusal() or read_only_reason(offer=offer)
        elif state == "recovering":
            text = "This window checks for interrupted work before it writes."
        else:
            text = "This window is read-only: its check for interrupted work failed."
        row.show_state(
            text,
            can_hand_over=self.handover_server is not None
            and state == "ready"
            and not self.handover_active,
            can_take_over=state == "read_only"
            and offer is WriterOffer.TAKE_OVER
            and not self.handover_active
            and not self._writer_takeover_runner.busy,
            can_check=state == "read_only"
            and offer is WriterOffer.CHECK
            and not self.handover_active
            and not self._writer_takeover_runner.busy,
        )

    def probe_handover_server(self) -> None:
        """Look for a read-only automation server beside this window that writes (a worker)."""

        writer = self._database_writer
        if writer is None or self.handover_active:
            return
        if writer.state != "ready" or self._window._safe_mode or installation_changed():
            self._handover_probe_timer.stop()
            self._handover_probe.discard()
            self._set_handover_server(None)
            return
        if not self._handover_probe_timer.isActive():
            self._handover_probe_timer.start()
        if self._handover_probe.busy:
            return
        settings = self._window._user_settings
        find = self.find_waiting_server
        self._handover_probe.start(_HANDOVER_PROBE, lambda _progress: find(settings))

    @Slot(str, object)
    def _on_handover_probe_finished(self, _phase: str, result: object) -> None:
        server = result if isinstance(result, WaitingServerFound) else None
        writer = self._database_writer
        if writer is None or writer.state != "ready" or self.handover_active:
            server = None
        self._set_handover_server(server)

    def _set_handover_server(self, server: WaitingServerFound | None) -> None:
        refusal = server.write_refusal if server is not None else ""
        if refusal:
            server = None
        current = self.handover_server
        changed = (
            refusal != self._handover_refusal
            or (server is None) != (current is None)
            or (server is not None and not server.same_server(current))
        )
        self._handover_refusal = refusal
        self.handover_server = server
        if changed:
            self.show_database_writer_state()

    @Slot(str, str)
    def _on_handover_probe_failed(self, _phase: str, _message: str) -> None:
        self._set_handover_server(None)

    @Slot()
    def hand_writing_to_server(self) -> None:
        """Hand writing to the read-only automation server beside this window (0.8.59).

        Confirms first, then waits until nothing runs here (offering to cancel), then hands over
        on a background thread (``ui/writer_handover.py``).
        """

        if installation_changed():
            self._offer_installation_restart()
            return
        if self.handover_active:
            self._window.status_label.setText(
                "Handing writing to the server · still working; see its progress window"
            )
            return
        writer = self._database_writer
        server = self.handover_server
        if writer is None or writer.state != "ready" or server is None:
            self.show_database_writer_state()
            self._window.status_label.setText(
                "Hand writing to the server is not available · "
                + (
                    "this window is not writing now"
                    if writer is None or writer.state != "ready"
                    else self._handover_refusal
                    or "no read-only automation server answers on this computer"
                )
            )
            self.probe_handover_server()
            return
        if not self.handover_dialogs.confirm(self._window):
            self._window.status_label.setText(
                "Hand-over cancelled · nothing changed; this window keeps writing"
            )
            return
        work = desktop_work_in_progress(self._window)
        if work and not self.handover_dialogs.ask_wait(self._window, work):
            self._window.status_label.setText(
                "Hand-over cancelled · nothing changed; this window keeps writing"
            )
            return
        self._handover_target = server
        self._handover_probe_timer.stop()
        self._handover_probe.discard()
        dialog = WriterHandoverProgressDialog(self._window)
        dialog.cancel_requested.connect(self.cancel_handover_wait)
        self._handover_dialog = dialog
        dialog.show()
        self._handover_wait_timer.start()
        self._poll_handover_wait()

    @Slot()
    def _poll_handover_wait(self) -> None:
        """While waiting: look at this window's work; once none runs, start the hand-over."""

        writer = self._database_writer
        server = self._handover_target
        if server is None or self._handover_runner.busy:
            self._handover_wait_timer.stop()
            return
        if writer is None or writer.state != "ready":
            self._end_handover_wait(
                "Hand-over cancelled · this window is not writing now, so there is nothing to "
                "hand over"
            )
            return
        work = desktop_work_in_progress(self._window)
        if work:
            self._show_handover_wait(work)
            return
        # Drain what waits for a delay: the interface positions are saved now.
        self._flush_interface_saves()
        refusal = writer.begin_handover()
        if refusal is not None:
            self._end_handover_wait("Hand-over not started · " + refusal)
            return
        work = desktop_work_in_progress(self._window)
        if work:
            # Something started meanwhile: keep writing here and wait again.
            writer.end_handover()
            self._show_handover_wait(work)
            return
        self._handover_wait_timer.stop()
        timeout = self.handover_timeout_seconds

        def hand_over(progress: Progress) -> HandoverOutcome:
            def report(stage: HandoverStage, text: str) -> None:
                progress(HANDOVER_STAGES.index(stage), len(HANDOVER_STAGES), text)

            try:
                if timeout is None:
                    return hand_writing_to_server(writer, server, progress=report)
                return hand_writing_to_server(
                    writer, server, progress=report, timeout_seconds=timeout
                )
            except Exception as exc:  # never left without a writer and no explanation
                return failed_handover(writer, server, exc)

        if not self._handover_runner.start(_HANDOVER_RUN, hand_over):
            writer.end_handover()
            self._end_handover_wait("Hand-over not started · try again in a moment")
            return
        self._handover_progress = "letting go of writing here"
        if self._handover_dialog is not None:
            self._handover_dialog.set_progress("releasing", self._handover_progress)
        self.show_database_writer_state()
        self._window.status_label.setText("Handing writing to the server…")

    def _show_handover_wait(self, work: list[str]) -> None:
        self._handover_progress = "waiting for " + "; ".join(work)
        if self._handover_dialog is not None:
            self._handover_dialog.set_progress(
                "waiting",
                "Running here now:\n"
                f"{work_text(work)}\n\nThe hand-over starts once it has finished.",
            )
        self.show_database_writer_state()
        self._window.status_label.setText("Hand writing to the server · " + self._handover_progress)

    def _flush_interface_saves(self) -> None:
        review = self._window.__dict__.get("review_workspace")
        if review is not None:
            review.flush_split_save()
        settings = self._window.__dict__.get("settings_workspace")
        if settings is not None:
            settings.flush_share_save()

    @Slot()
    def cancel_handover_wait(self) -> None:
        """Cancel while waiting for this window's work; once handing over, it cannot stop."""

        if self._handover_runner.busy:
            self._window.status_label.setText(
                "Handing writing to the server · it takes at most about a minute and cannot "
                "stop halfway"
            )
            return
        if self._handover_target is None:
            return
        self._end_handover_wait("Hand-over cancelled · nothing changed; this window keeps writing")

    def _end_handover_wait(self, status: str, *, refresh: bool = True) -> None:
        """End the wait before anything was let go of (``refresh``: show it; not at close)."""

        self._handover_wait_timer.stop()
        writer = self._database_writer
        if writer is not None and writer.handing_over and not self._handover_runner.busy:
            writer.end_handover()
        self._close_handover_dialog()
        self._handover_target = None
        self._handover_progress = ""
        if not refresh:
            return
        if status:
            self._window.status_label.setText(status)
        self.show_database_writer_state()
        self.probe_handover_server()

    def _close_handover_dialog(self) -> None:
        dialog, self._handover_dialog = self._handover_dialog, None
        if dialog is not None:
            dialog.finish()
            dialog.deleteLater()

    @Slot(str, int, int, str)
    def _on_handover_progress(self, _phase: str, done: int, _total: int, text: str) -> None:
        self._handover_progress = text
        dialog = self._handover_dialog
        if dialog is not None and 0 <= done < len(HANDOVER_STAGES):
            dialog.set_progress(HANDOVER_STAGES[done], text)
        self.show_database_writer_state()
        self._window.status_label.setText("Handing writing to the server · " + text)

    @Slot(str, object)
    def _on_handover_finished(self, _phase: str, outcome: object) -> None:
        writer = self._database_writer
        if writer is not None:
            writer.end_handover()  # already ended by the hand-over; never left on
        self._close_handover_dialog()
        self._handover_target = None
        self._handover_progress = ""
        self.handover_server = None
        if not isinstance(outcome, HandoverOutcome):
            self.show_database_writer_state()
            return
        self.show_database_writer_state()
        self.probe_tool_server()
        self.probe_handover_server()
        self._window.status_label.setText(f"{outcome.title} · {outcome.message}")
        diagnostic_event("writer_handover", outcome=outcome.result)
        if outcome.handed_over:
            self._window.banners.success(outcome.title, outcome.message)
            if outcome.server_starting:
                # Its check for interrupted work ends shortly: connect then.
                QTimer.singleShot(5000, self, self.probe_tool_server)
            return
        self.show_writer_takeover_notice(
            outcome.title, outcome.message, warning=outcome.warning, name="writerHandoverNotice"
        )

    @Slot(str, str)
    def _on_handover_failed(self, _phase: str, message: str) -> None:
        writer = self._database_writer
        if writer is not None:
            writer.end_handover()
        self._close_handover_dialog()
        self._handover_target = None
        self._handover_progress = ""
        self.handover_server = None
        self.show_database_writer_state()
        self.probe_handover_server()
        text = (
            f"The hand-over to the server failed ({message}). If the server did not take "
            "writing, the next change made here takes it back; the server also takes it by "
            "itself within about 20 seconds."
        )
        self._window.status_label.setText("Hand-over failed · " + text)
        self.show_writer_takeover_notice(
            "Hand-over failed", text, warning=True, name="writerHandoverNotice"
        )

    def refresh_window_title(self) -> None:
        title = APP_NAME
        if self._window._safe_mode:
            title += " — Safe Mode"
        if self._window.database_writer_state != "ready":
            title += " — Read-only"
        self._window.setWindowTitle(title)

    # ---- 0.7.80: take over writing from the automation API server (ui/writer_takeover.py) -----
    def writer_takeover_route(self) -> TakeoverRoute | None:
        """The drain route to the lease holder while this window is read-only, else ``None``."""

        writer = self._database_writer
        if writer is None or writer.state != "read_only" or installation_changed():
            return None
        access = self._window.writer_takeover_access
        return takeover_route(
            writer.holder_record,
            wait_seconds=access.wait_seconds,
            restart_on_close=access.restart_on_close,
        )

    def _writer_explanation(self, offer: WriterOffer) -> str:
        text = read_only_reason(offer=offer)
        record = getattr(self._database_writer, "holder_record", None)
        if isinstance(record, LeaseHolder) and record.quiet_since:
            return f"{text} {record.describe()}"
        return text

    @Slot()
    def explain_writer(self) -> None:
        """The chip without a server action explains who can make changes."""
        if (
            self._window.database_writer_state != "read_only"
            or self._window.top_bar.writer_chip.menu()
        ):
            return
        text = self._writer_explanation(self.writer_offer())
        self._window._show_notice_box(
            words.WRITER_READ_ONLY(), text, warning=False, name="writerTakeoverNotice"
        )

    def show_read_only_notice(self) -> None:
        """Show the current writer banner again, even after dismissal."""

        if self._database_writer is None:
            return
        self._window.banners.show_writer_again()
        self.show_database_writer_state()

    @Slot()
    def check_writer_server(self) -> None:
        """A separate command. A server reply can change the offer, never take it up."""
        route = self.writer_takeover_route()
        if (
            route is None
            or not route.available
            or route.holder is None
            or self.writer_offer() is not WriterOffer.CHECK
            or self._writer_takeover_runner.busy
            or self._drain_cancel_runner.busy
        ):
            self.show_database_writer_state()
            return
        self._start_writer_check(route.holder, manual=True)

    def _finish_manual_check(self, outcome: object) -> None:
        holder, self._checking_server = self._checking_server, None
        self._window._writer_takeover_cancellation = None
        route = self.writer_takeover_route()
        if self._closing:
            return
        if route is None or holder is None or route.holder != holder:
            if self._window.status_label.revision == self._checking_revision:
                self._window.status_label.clear()
            self.show_database_writer_state()
            return
        self._checked_server = (
            holder,
            isinstance(outcome, ServerCheck) and outcome.holder == holder,
        )
        self.show_database_writer_state()
        if self._window.status_label.revision == self._checking_revision:
            self._window.status_label.setText(
                words.WRITER_ANSWERED()
                if self.writer_offer() is WriterOffer.TAKE_OVER
                else words.WRITER_FAILED()
            )

    @Slot()
    def take_over_writing(self) -> None:
        """Ask the automation API server holding the lease to drain, then take the lease.

        First reads what the server is doing (a background task; a status that cannot be read
        asks nothing), then a confirmation that names the holder and that activity; by default
        the drain is asked for only once the server is idle. The waits run on a background
        thread, and the lease is then taken through ``DesktopWriter.check_change`` (startup
        recovery first).
        """

        if installation_changed():
            self._offer_installation_restart()
            return
        if self._writer_takeover_runner.busy:
            self._window.status_label.setText(
                "Taking over writing · still waiting for the automation API server"
            )
            return
        if self._drain_cancel_runner.busy:
            self._window.status_label.setText(
                "Take over writing · still cancelling the server's drain; try again once the "
                "server has answered"
            )
            return
        writer = self._database_writer
        route = self.writer_takeover_route()
        if writer is None or route is None:
            self.show_database_writer_state()
            self._window.status_label.setText(
                "Take over writing · this window already holds the database writer lease"
                if self._window.database_writer_state == "ready"
                else "Take over writing is not available · " + self.database_refusal_label()
            )
            return
        holder = route.holder
        if not route.available or holder is None:
            # Answers the click: a box, as before (the banner carries the outcomes of the work).
            self._window._show_notice_box(
                route.title, route.message, warning=False, name="writerTakeoverNotice"
            )
            self._window.status_label.setText(
                "Take over writing is not available · nothing was asked of the lease holder"
            )
            return
        self._start_writer_check(holder, manual=False)

    def _start_writer_check(self, holder: LeaseHolder, *, manual: bool) -> None:
        cancellation = TakeoverCancellation()
        access = self._window.writer_takeover_access
        connection_file = connection_file_path(self._window._user_settings)

        def check(_progress: Progress) -> ServerCheck | TakeoverOutcome:
            return check_server(
                holder, connection_file=connection_file, cancellation=cancellation, access=access
            )

        phase = _MANUAL_CHECK if manual else _TAKEOVER_CHECK
        if not self._writer_takeover_runner.start(phase, check):
            self._window.status_label.setText(
                "Taking over writing · still waiting for the automation API server"
            )
            return
        self._window._writer_takeover_cancellation = cancellation
        self._checking_server = holder
        if manual:
            self.show_database_writer_state()
            self._window.status_label.setText(words.WRITER_CHECKING())
            self._checking_revision = self._window.status_label.revision
            return
        self._writer_takeover_progress = "reading what the automation API server is doing"
        self.show_database_writer_state()
        self._window.status_label.setText(
            "Take over writing · reading what the automation API server is doing"
        )

    def _confirm_writer_takeover(self, check: ServerCheck) -> None:
        """The confirmation with the server's activity; then the take-over (wait or now)."""

        writer = self._database_writer
        if writer is None or writer.state != "read_only":
            self.show_database_writer_state()
            self._window.status_label.setText(
                "Take over writing · nothing to take over: " + self.database_refusal_label()
                if writer is not None and writer.state != "ready"
                else "Take over writing · this window already holds the database writer lease"
            )
            return
        access = self._window.writer_takeover_access
        route = takeover_route(
            check.holder,
            wait_seconds=access.wait_seconds,
            restart_on_close=access.restart_on_close,
        )
        choice = WriterTakeoverDialog.confirm(self._window, route, check, access)
        if choice is None:
            self._window.status_label.setText(
                "Take over cancelled · nothing was asked of the server; the window stays read-only"
            )
            return
        cancellation = TakeoverCancellation()

        def take_over(progress: Progress) -> TakeoverOutcome:
            def report(stage: TakeoverStage, text: str) -> None:
                progress(TAKEOVER_STAGES.index(stage), len(TAKEOVER_STAGES), text)

            return take_over_from_server(
                writer,
                check,
                cancellation=cancellation,
                progress=report,
                access=access,
                wait_for_idle=choice == "wait",
            )

        if not self._writer_takeover_runner.start(_TAKEOVER_RUN, take_over):
            return
        self._window._writer_takeover_cancellation = cancellation
        first: TakeoverStage = "waiting_for_idle" if choice == "wait" else "draining"
        self._writer_takeover_progress = (
            "waiting for the automation API server to be idle"
            if choice == "wait"
            else "asking the automation API server to drain"
        )
        dialog = WriterTakeoverProgressDialog(self._window)
        dialog.stop_requested.connect(self.stop_writer_takeover)
        dialog.drain_now_requested.connect(self._drain_writer_takeover_now)
        dialog.set_progress(first, self._writer_takeover_progress)
        self._writer_takeover_dialog = dialog
        dialog.show()
        self.show_database_writer_state()
        self._window.status_label.setText("Taking over writing · " + self._writer_takeover_progress)

    @Slot()
    def stop_writer_takeover(self) -> None:
        """Stop the take-over; after the drain request the server keeps draining."""

        cancellation = self._window._writer_takeover_cancellation
        if cancellation is None or not self._writer_takeover_runner.busy:
            self._window.status_label.setText(
                "There is no request to take over writing in progress."
            )
            return
        cancellation.request_cancel()
        self._window.status_label.setText(
            "Taking over writing · stopping; once asked to drain, the server keeps draining"
        )

    @Slot()
    def _drain_writer_takeover_now(self) -> None:
        """ "Drain now" during the idle wait (the user's explicit choice)."""

        cancellation = self._window._writer_takeover_cancellation
        if cancellation is None or not self._writer_takeover_runner.busy:
            self._window.status_label.setText(
                "There is no request to take over writing in progress."
            )
            return
        cancellation.request_drain_now()
        self._window.status_label.setText(
            "Taking over writing · draining now, without waiting for the server to be idle"
        )

    @Slot(str, int, int, str)
    def _on_writer_takeover_progress(self, _phase: str, done: int, _total: int, text: str) -> None:
        self._writer_takeover_progress = text
        dialog = self._writer_takeover_dialog
        if dialog is not None and 0 <= done < len(TAKEOVER_STAGES):
            dialog.set_progress(TAKEOVER_STAGES[done], text)
        self.show_database_writer_state()
        self._window.status_label.setText("Taking over writing · " + text)

    def _end_writer_takeover(self, *, unreadable: bool = False) -> None:
        # A fresh failure on the takeover route supersedes an earlier offer. Leave
        # the separate automatic connection and the actual writer lease untouched.
        if unreadable and self._checking_server is not None:
            self._checked_server = (self._checking_server, False)
        self._checking_server = None
        self._window._writer_takeover_cancellation = None
        self._writer_takeover_progress = ""
        dialog, self._writer_takeover_dialog = self._writer_takeover_dialog, None
        if dialog is not None:
            dialog.finish()
            dialog.deleteLater()
        self.show_database_writer_state()

    @Slot(str, object)
    def _on_writer_takeover_finished(self, phase: str, outcome: object) -> None:
        if phase == _MANUAL_CHECK:
            self._finish_manual_check(outcome)
            return
        cancellation = self._window._writer_takeover_cancellation
        stopped = cancellation is not None and cancellation.is_cancelled()
        self._end_writer_takeover(
            unreadable=phase == _TAKEOVER_CHECK
            and not stopped
            and not isinstance(outcome, ServerCheck)
        )
        if phase == _TAKEOVER_CHECK and isinstance(outcome, ServerCheck):
            if stopped:  # "Stop" or the window closing while the status was read
                self._window.status_label.setText(
                    "Take over stopped · nothing was asked of the server; the window stays "
                    "read-only"
                )
                return
            self._confirm_writer_takeover(outcome)
            return
        if not isinstance(outcome, TakeoverOutcome):
            return
        if outcome.drained is not None:
            # 0.8.20: started again when this window closes.
            self.drained_server = outcome.drained
        if outcome.taken:
            state = self._window.database_writer_state
            if state == "recovering":
                self._window.status_label.setText(
                    "Took over writing · the automation API server has exited; startup recovery "
                    "runs first, changes are refused until it has finished"
                )
            elif state == "ready":
                self._window.status_label.setText(
                    "Took over writing · the automation API server has exited; this window holds "
                    "the database writer lease and accepts changes"
                )
            # recovery_failed: the writer's own notice says so (_on_database_writer_changed).
            return
        self._window.status_label.setText("Still read-only · " + outcome.message)
        message = outcome.message
        if outcome.left_draining is not None:
            message += (
                f"\n\n{CANCEL_DRAIN_TEXT} asks the server from here, after checking that it "
                "still holds the lease (refused once it has started exiting)."
            )
        self.show_writer_takeover_notice(
            "Still read-only",
            message,
            warning=outcome.result != "stopped",
            cancel_drain=outcome.left_draining,
        )

    @Slot(str, str)
    def _on_writer_takeover_failed(self, _phase: str, message: str) -> None:
        if _phase == _MANUAL_CHECK:
            self._finish_manual_check(None)
            return
        self._end_writer_takeover(unreadable=_phase == _TAKEOVER_CHECK)
        self._window.status_label.setText("Still read-only · take over writing failed")
        self.show_writer_takeover_notice(
            "Still read-only",
            f"Take over writing failed ({message}); this window stays read-only.",
            warning=True,
        )

    def let_server_continue(self, holder: LeaseHolder) -> None:
        """Cancel the drain a take-over left running ("Let the server continue"), in a worker.

        Only from the "Still read-only" notice of a timeout or a stopped wait; the connection file
        and the answering server are checked against ``holder`` before the server is asked.
        """

        if self._drain_cancel_runner.busy:
            self._window.status_label.setText(
                "Cancelling the drain · still waiting for the server's answer"
            )
            return
        if self._writer_takeover_runner.busy:
            # Its drain is the one a new take-over waits for: cancelling it would strand the wait.
            self._window.status_label.setText(
                "Drain not cancelled · Take over writing is waiting for the server again; stop "
                "waiting first (the Taking over… chip's menu)"
            )
            return
        writer = self._database_writer
        if writer is None:
            return
        access = self._window.writer_takeover_access
        connection_file = connection_file_path(self._window._user_settings)

        def cancel(progress: Progress) -> CancelDrainOutcome:
            return cancel_server_drain(
                writer,
                holder,
                connection_file=connection_file,
                progress=lambda text: progress(0, 0, text),
                access=access,
            )

        if self._drain_cancel_runner.start("drain_cancel", cancel):
            self._window.status_label.setText(
                "Cancelling the drain · asking the automation API server to accept writes again"
            )

    @Slot(str, int, int, str)
    def _on_drain_cancel_progress(self, _phase: str, _done: int, _total: int, text: str) -> None:
        self._window.status_label.setText("Cancelling the drain · " + text)

    @Slot(str, object)
    def _on_drain_cancel_finished(self, _phase: str, outcome: object) -> None:
        if not isinstance(outcome, CancelDrainOutcome):
            return
        if outcome.cancelled:
            # The server accepts writes again: nothing to start when this window closes.
            self.drained_server = None
        self.show_database_writer_state()
        self._window.status_label.setText(f"{outcome.title} · {outcome.message}")
        self.show_writer_takeover_notice(
            outcome.title, outcome.message, warning=outcome.warning, name="drainCancelNotice"
        )

    @Slot(str, str)
    def _on_drain_cancel_failed(self, _phase: str, message: str) -> None:
        self._window.status_label.setText("Drain not cancelled · cancelling the drain failed")
        self.show_writer_takeover_notice(
            "Drain not cancelled",
            f"Cancelling the server's drain failed ({message}); it may still be draining. This "
            "window stays read-only.",
            warning=True,
            name="drainCancelNotice",
        )

    def show_writer_takeover_notice(
        self,
        title: str,
        message: str,
        *,
        warning: bool,
        name: str = "writerTakeoverNotice",
        cancel_drain: LeaseHolder | None = None,
    ) -> None:
        # 0.8.15: a banner. Its cancel button is an action of its own: Dismiss and Esc ask the
        # server nothing.
        self._window.banners.takeover_notice(
            title,
            message,
            warning=warning,
            name=name,
            cancel_drain=(
                None if cancel_drain is None else partial(self.let_server_continue, cancel_drain)
            ),
            cancel_drain_label=CANCEL_DRAIN_TEXT,
        )


def desktop_work_in_progress(window: MainWindow) -> list[str]:
    """What runs or waits in this window that writes the database, in plain words (0.8.59).

    The hand-over waits until this is empty: the jobs the window waits for when it closes (a
    scan, research, Full Auto, a write), a duplicate removal or restore, the Albums view's cover
    write, a tool's write, an Undo, Home's Try again now (0.8.67), and what is queued to start
    after them (queued Review Applies, a queued Plex update, a cover a metadata Apply carries).
    Read on the GUI thread.
    """

    work: list[str] = []

    def add(text: str) -> None:
        if text not in work:
            work.append(text)

    for job in window.controller_jobs():
        if job.closing_status is not None and job.active():
            add(_job_name(job.label, job.key))
    for job in window.__dict__.get("_tool_jobs", []):
        if job.active():
            add(_job_name(job.label, job.key))
    duplicates = getattr(window, "duplicates_controller", None)
    if duplicates is not None and duplicates.write_running():
        add("removing or restoring duplicate copies")
    home_cards = getattr(getattr(window, "shell", None), "home_cards", None)
    for owner, running, text in (
        (home_cards, "recovering", "settling an interrupted file change"),
        (window.__dict__.get("albums_controller"), "writing", "writing album covers"),
        (getattr(window, "tools_workspace", None), "writing", "a tool's write"),
        (getattr(window, "activity_controller", None), "busy", "an Undo"),
    ):
        if owner is not None and getattr(owner, running):
            add(text)
    if not work and window._has_active_job():
        add("a background job")
    applies = getattr(window, "review_apply_controller", None)
    queued = len(getattr(applies, "_queued_review_applies", ()) or ())
    if queued:
        add(f"{queued:,} queued Review Appl{'y' if queued == 1 else 'ies'}")
    plex = getattr(window, "plex_sync_controller", None)
    pending = int(getattr(plex, "pending_automatic_count", 0) or 0)
    if pending:
        add(f"a queued Plex update of {pending:,} file{'' if pending == 1 else 's'}")
    if window.__dict__.get("_pending_bundled_artwork_source") is not None:
        add("a queued cover write")
    return work


def _job_name(label: str, key: str) -> str:
    return (label or key.replace("_", " ")).strip() or "a background job"
