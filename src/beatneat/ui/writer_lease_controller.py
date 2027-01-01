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

import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from time import monotonic, monotonic_ns, sleep
from typing import TYPE_CHECKING, Final

import shiboken6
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
    DesktopWriterChanged,
    local_api_holder,
)
from beatneat.automation.server_restart import (
    RestartCommand,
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
from beatneat.ui import desktop_end
from beatneat.ui import messages_pages as texts
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import WriterOffer, read_only_reason
from beatneat.ui.desktop_writer import (
    DESKTOP_WRITER_KIND,
    DesktopWriter,
    album_files_left_message,
    hidden_folders_message,
    unclosed_changes_message,
)
from beatneat.ui.home_recovery import ServerRecovery, failed_checks_line, server_recovery
from beatneat.ui.messages_tools_shared import TOOL_PAGE_READ_ONLY
from beatneat.ui.notices import job_notice, show_notice
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_controller import WindowController
from beatneat.ui.write_access_question import (
    GONE,
    NOW_QUIET_TEXT,
    NOW_RUNNING_TEXT,
    WAIT_SWITCH_TEXT,
    ReadOnlyReason,
    SameClick,
    WriteAccessAsk,
    WriteAccessDialogs,
    ask_at_click,
    read_targets,
)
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
from beatneat.ui.writer_takeover_dialog import (
    TakeoverChoice,
    WriterTakeoverDialog,
    WriterTakeoverProgressDialog,
    switch_details,
)

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.writer_handover_settings import WriterHandoverRow


# 0.7.80: the two background tasks of "Take over writing…" (the status read, then the take-over).
_TAKEOVER_CHECK = "writer_takeover_check"
_MANUAL_CHECK = "writer_status_only"
# 0.9.7: the status read before the question at a click (one box: it names the server's work).
_ASK_CHECK = "writer_status_before_question"
# 0.9.9: a click that needs writing takes the role that nobody holds any more.
_FREE_ROLE = "writer_free_role"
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
# 0.9.7: Give writing back (start the server this window drained, then hand writing to it):
# how long the started server has to answer, and how often the window looks for it meanwhile.
GIVE_BACK_TEXT: Final = "Give writing back"
GIVE_BACK_ANSWER_SECONDS: Final = 90.0
GIVE_BACK_POLL_SECONDS: Final = 0.5
_GIVE_BACK_RUN = "writer_give_back"
GIVING_BACK_CHIP: Final = "Giving back…"
GIVE_BACK_DETAIL: Final = (
    "This window writes the library database. It took writing over from the background server, "
    f"which is stopped; {GIVE_BACK_TEXT} starts it again and lets it write."
)
# 0.9.7: what the closing window says at once when it starts the server it drained again.
CLOSING_HANDBACK_TEXT: Final = "Closing: handing writing back to the background server…"


@dataclass(frozen=True, slots=True)
class _PendingWrite:
    """0.9.7: the action that asked to switch this window to writing; it starts again once a
    take-over has made this window write (``None``: the user starts it again)."""

    action: str
    retry: Callable[[], None] | None
    # What was clicked (``SameClick.targets`` read at the click), compared before the retry.
    clicked: object = None

    @property
    def button(self) -> str:
        retry = self.retry
        return retry.button if isinstance(retry, SameClick) else self.action


def _pending(action: str, retry: Callable[[], None] | None) -> _PendingWrite:
    owner = getattr(retry, "__self__", None)
    if (
        retry is not None
        and not isinstance(retry, SameClick)
        and isinstance(owner, QWidget)
        and owner.isWindow()
    ):
        # A dialog's own button: it starts again only while that dialog is still open.
        retry = SameClick(retry, partial(_open_window, owner), action)
    clicked = read_targets(retry.targets) if isinstance(retry, SameClick) else None
    return _PendingWrite(action, retry, clicked)


def _open_window(window: QWidget) -> object:
    return window.isVisible()  # RuntimeError (``GONE``) once it was deleted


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
        # 0.9.7 (owner ruling 21 Dec 2026): a click that needs writing while this window is
        # read-only asks whether to switch to writing (ui/write_access_question.py); the action
        # that asked starts again once a take-over made this window write (tests replace the
        # dialogs).
        self.write_access_dialogs: type[WriteAccessDialogs] = WriteAccessDialogs
        self._write_question: QMessageBox | None = None
        self._after_takeover: _PendingWrite | None = None
        # 0.9.7: the click whose question waits for the server's status read.
        self._asking: _PendingWrite | None = None
        # 0.9.7 review: a click asks once, even when two checks of that click ask.
        self._asked_this_event = False
        # 0.9.7: Give writing back: the server this window drained is started again and, once
        # it answers, writing is handed to it (the hand-over below).
        self._give_back_runner = TaskRunner(self._window)
        self._give_back_runner.succeeded.connect(self._on_give_back_found)
        self._give_back_runner.failed.connect(self._on_give_back_failed)
        self._give_back_runner.progress.connect(self._on_give_back_progress)
        self._give_back_stop = False
        self._give_back_lock = threading.Lock()
        # 0.9.7 review: the close during a give-back's start (its worker records a failure for
        # the next start), the start's result, and the end of the start (the close waits).
        self._give_back_closing = False
        self._give_back_start_result: RestartResult | None = None
        self._give_back_start_done = threading.Event()
        self._give_back_start_done.set()
        # The drained server until the give-back's worker starts it (the close starts it else).
        self._give_back_drained: DrainedServer | None = None
        # The server a running give-back starts (kept for the close when its start fails).
        self._give_back_target: DrainedServer | None = None
        self._give_back_dialog: WriterHandoverProgressDialog | None = None
        self._give_back_progress = ""
        self.give_back_answer_seconds = GIVE_BACK_ANSWER_SECONDS
        # 0.9.7: the closing window's start of the drained server (begin_close_handback).
        self._restart_thread: threading.Thread | None = None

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
        # 0.9.7: a Give writing back that waits for its server ends (the close below starts the
        # server it had not started yet); an open question at a click is answered No.
        with self._give_back_lock:
            self._give_back_stop = True
            self._give_back_closing = True
            waiting, self._give_back_drained = self._give_back_drained, None
            ended = self._give_back_start_result
        target, self._give_back_target = self._give_back_target, None
        self._give_back_runner.discard()
        self._close_give_back_dialog()
        if waiting is not None and self.drained_server is None:
            self.drained_server = waiting  # its worker had not started it yet
        elif (
            ended is not None
            and not ended.started
            and target is not None
            and self.drained_server is None
        ):
            # Its start failed before the close and the window had not said so yet: the close
            # starts it once more (and records a failure for the next start).
            self.drained_server = target
        # A start still running records its own failure for the next start (its worker); the
        # app waits for it (``wait_for_server_restart``).
        self._after_takeover = None
        self._asking = None
        question, self._write_question = self._write_question, None
        if question is not None:
            with suppress(RuntimeError):
                question.close()
        self.begin_close_handback()

    def begin_close_handback(self) -> bool:
        """The close is allowed: start the server this window drained again (0.8.20).

        0.9.7: the window says at once that it hands writing back, and the server starts on a
        background thread (its start and the check that it did not exit at once took about two
        seconds on the GUI thread, with no sign of life); ``wait_for_server_restart`` waits for
        it after the window has gone. True when a start began."""

        drained, self.drained_server = self.drained_server, None
        if drained is None:
            return False
        command = self._restart_command(drained, on_close=True)
        if command is None:
            return False
        status = self._window.status_label
        status.setText(CLOSING_HANDBACK_TEXT)
        with suppress(RuntimeError):
            status.repaint()  # shown now: the close goes on in this same event
        data_dir = self._data_dir()
        playback_token = self._playback_token(drained)
        thread = threading.Thread(
            target=self._start_drained,
            args=(drained, command, playback_token, data_dir),
            name="beatneat-server-restart",
        )
        thread.start()
        self._restart_thread = thread
        return True

    def wait_for_server_restart(self, timeout: float | None = None) -> bool:
        """Wait for the start ``begin_close_handback`` began, and for a Give writing back's
        start the close interrupted (after the event loop, so a failure is recorded for the
        next start); True when none runs any more."""

        deadline = None if timeout is None else monotonic() + timeout
        thread = self._restart_thread
        if thread is not None:
            thread.join(timeout)
            if thread.is_alive():
                return False
        # 0.9.7 review: a Give writing back whose start was running when the window closed.
        left = None if deadline is None else max(0.0, deadline - monotonic())
        return self._give_back_start_done.wait(left)

    def restart_drained_server(
        self, drained: DrainedServer, *, on_close: bool = True
    ) -> RestartResult | None:
        """Start ``drained`` again; ``None`` when it was not started (left stopped by the
        setting, still running, or its command is unknown). ``on_close``: the window closes
        (``restart_drained_server_on_close`` applies, and a failure is recorded for the next
        start); otherwise Give writing back asked for it (0.9.7)."""

        command = self._restart_command(drained, on_close=on_close)
        if command is None:
            return None
        return self._start_drained(
            drained,
            command,
            self._playback_token(drained),
            self._data_dir() if on_close else None,
        )

    def _restart_command(self, drained: DrainedServer, *, on_close: bool) -> RestartCommand | None:
        """Whether ``drained`` is to be started (GUI thread): its command line, else ``None``
        with the reason recorded (and, at a close, how to start it by hand)."""

        if on_close and self._window._user_settings.restart_drained_server_on_close != "restart":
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
            if on_close:
                self._ask_to_start_by_hand(drained)
            diagnostic_event("server_restart", outcome="unknown_command")
            return None
        return command

    def _start_drained(
        self,
        drained: DrainedServer,
        command: RestartCommand,
        playback_token: str | None,
        data_dir: Path | None,
    ) -> RestartResult:
        """Start the server (any thread: it touches no widget). A failure is recorded in
        ``data_dir`` for the next start (``None``: Give writing back says so at once)."""

        result = self.start_server(
            command, token=drained.target.token, playback_token=playback_token
        )
        if result.started:
            diagnostic_event(
                "server_restart",
                outcome="started",
                process_id=result.process_id,
                command=command.display(),
            )
        else:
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
        show_notice(
            "information",
            self._window,
            "Start the background server again",
            "This window stopped the background server for Take over writing, but that "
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
            "The background server didn't restart",
            f"When BeatNeat closed at {when}, it couldn't start the background server it "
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
        notice = show_notice(
            "box",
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
        job_notice(self._window, notice, "blocked")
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
        self,
        show: Callable[[str], None],
        *,
        action: str = "make this change",
        ask: bool = False,
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """Refuse a change whose first step is not a database write while read-only (0.7.80).

        The writer lease's guard refuses a database write before it runs, and every journaled
        writer records its intent first. Truncated-frame repair rewrites a file before it records
        it, backup pruning records nothing and Clear All moves files even when its activity
        record is refused, so they ask first (``DesktopWriter.check_change``: a free lease is
        taken, as a write would take it).

        0.9.7: at a click (``ask``, or a ``retry`` to start again), a refusal while another
        program writes also asks whether to switch this window to writing (``ask_to_write``).
        A check that only reads the reason (a button's state) passes neither.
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
        if ask or retry is not None:
            self.ask_to_write(action, retry=retry)
        return True

    # ---- 0.9.7 (owner ruling 21 Dec 2026): ask at the click (ui/write_access_question.py) -----
    def ask_to_write(self, action: str, *, retry: Callable[[], None] | None = None) -> bool:
        """``action`` needs writing and another program writes: say why at the click and ask
        whether to switch this window to writing, in one box. Where the background server can
        be drained, its status is read first (as Take over writing reads it): with no work in
        flight, Yes takes over at once; with work in flight, the box offers to switch once the
        server is idle or now. The drain, the exit and the lease are Take over writing's,
        unchanged. Once this window writes, ``retry`` starts again (a ``SameClick`` only on what
        was clicked); No changes nothing. Where this window cannot take writing over, the box
        says who writes and how writing is freed. True when the click was answered (a box, a
        status read before it, or a take-over the action joins)."""

        writer = self._database_writer
        if (
            writer is None
            or self._closing
            or self._window.database_writer_state != "read_only"
            or installation_changed()
        ):
            return False
        self._ask(_pending(action, retry))
        return True

    def _ask(self, pending: _PendingWrite) -> None:
        if self._asked_this_event:
            # The same click again (a blocker that asked, then the dialog showing its reason):
            # one click asks once.
            return
        self._asked_this_event = True
        QTimer.singleShot(0, self, self._end_click_event)
        runner = self._writer_takeover_runner
        if runner.busy and runner.phase in {_TAKEOVER_CHECK, _TAKEOVER_RUN, _FREE_ROLE}:
            self._join_take_over(pending)
            return
        if runner.busy:
            # "Check the server", or the status read for an earlier click: the question opens
            # once it has answered (0.9.7 review: Yes no longer meets a busy take-over).
            earlier, self._asking = self._asking, pending
            text = (
                "reading what the background server is doing; the question opens once it has "
                "answered"
            )
            if earlier is not None:
                text += f" (only for your last click: {earlier.action} will not ask)"
            self._add_status(text)
            return
        question = self._write_question
        if question is not None:
            with suppress(RuntimeError):
                # The open box comes forward; this click's action did not start (review: say
                # so, after the click's own reason).
                question.raise_()
                question.activateWindow()
                self._add_status(f"{pending.action} did not start: answer the open question first")
                return
            self._write_question = None
        if not self._take_free_role(pending):
            self._ask_about_the_writer(pending)

    def _take_free_role(self, pending: _PendingWrite) -> bool:
        """0.9.9: the window or program that wrote has ended. Take the free role as a write here
        would, with its startup recovery first; then the action continues as after a take-over.
        One try for each click, in a worker (SQLite may wait for its lock). A living writer keeps
        the role (``WriterLease.acquire``), and the question names it. True when tried."""

        writer = self._database_writer
        if writer is None or not self._nobody_writes():
            return False
        self._after_takeover = pending  # before the worker: recovery can finish at once
        if self._writer_takeover_runner.start(_FREE_ROLE, lambda _progress: writer.check_change()):
            return True
        self._after_takeover = None
        return False

    def _nobody_writes(self) -> bool:
        seems_free = getattr(self._database_writer, "role_seems_free", None)
        return callable(seems_free) and bool(seems_free())

    def _free_role_tried(self) -> None:
        """The role was free: recovery runs, and its end continues the action or says that it
        did not start (``_on_database_writer_changed``). Else the question says who writes."""

        if self._closing or self._window.database_writer_state != "read_only":
            return
        pending, self._after_takeover = self._after_takeover, None
        self.show_database_writer_state()
        if pending is not None:
            self._ask_about_the_writer(pending)

    def _ask_about_the_writer(self, pending: _PendingWrite) -> None:
        route = self.writer_takeover_route()
        if (
            route is not None
            and route.available
            and route.holder is not None
            and not self._drain_cancel_runner.busy
            and self._start_writer_check(route.holder, phase=_ASK_CHECK)
        ):
            # The reason the click showed stays; the box follows in a moment (the chip says
            # that the server is being checked).
            self._asking = pending
            return
        self._open_write_question(pending, None)

    def _add_status(self, text: str) -> None:
        """After the reason the click showed (kept), what happens next."""

        status = self._window.status_label
        current = status.text()
        if not current:
            status.setText(f"Not started · {text}")
        elif text not in current:
            status.setText(f"{current} · {text}")

    def _end_click_event(self) -> None:
        self._asked_this_event = False

    def _join_take_over(self, pending: _PendingWrite) -> None:
        """A click that needs writing while a take-over runs: its action follows the take-over
        (0.9.7 review: says so, and that only the last click continues)."""

        earlier = self._after_takeover
        if pending.retry is None:
            then = f"start {pending.action} again here once this window writes"
            if earlier is not None:
                then += f"; {earlier.action} continues"
        else:
            self._after_takeover = pending
            then = f"{pending.action} continues once this window writes"
            if earlier is not None:
                then = (
                    f"only your last click continues once this window writes: {pending.action}"
                    + ("" if earlier.action == pending.action else f" ({earlier.action} does not)")
                )
        self._window.status_label.setText("Taking over writing · " + then)
        dialog = self._writer_takeover_dialog
        if dialog is not None:
            continues = self._after_takeover
            dialog.set_then(
                "" if continues is None else f"Then: {continues.action} (where you clicked)."
            )
            with suppress(RuntimeError):
                dialog.raise_()

    def _open_write_question(
        self, pending: _PendingWrite, check: ServerCheck | None, *, failure: str = ""
    ) -> None:
        """The one box at the click (``check``: the server's status, read just before)."""

        writer = self._database_writer
        state = self._window.database_writer_state
        if writer is None or state == "ready":
            # Writing came here meanwhile (the server stopped by itself): the action starts.
            self._after_takeover = pending
            self._continue_after_takeover()
            return
        if state != "read_only":
            self._window.status_label.setText(
                f"Not started · {pending.action}: " + self.database_refusal_label()
            )
            return
        record = getattr(writer, "holder_record", None)
        holder = record if isinstance(record, LeaseHolder) else None
        route = self.writer_takeover_route()
        access = self._window.writer_takeover_access
        can_switch = bool(
            check is not None
            and route is not None
            and route.available
            and holder is not None
            and holder.holder == check.holder.holder
            and not self._drain_cancel_runner.busy
        )
        waits = running = False
        details = ""
        if can_switch and check is not None and route is not None:
            idle = check.activity.idle_seconds(check.observed_at)
            # Work in flight: an operation runs, or the take-over's idle wait would not pass yet.
            waits = idle is None or idle < access.idle_seconds
            running = check.activity.busy
            details = switch_details(
                route,
                check,
                access,
                waits=waits,
                wait=WAIT_SWITCH_TEXT(),
                now=NOW_RUNNING_TEXT() if running else NOW_QUIET_TEXT(),
            )
        ask = WriteAccessAsk(
            pending.action,
            holder,
            self.writer_offer(),
            can_switch=can_switch,
            continues=pending.retry is not None,
            details=details,
            waits=waits,
            running=running,
            unreadable="" if can_switch else failure,
        )

        def answered(choice: TakeoverChoice | None) -> None:
            self._write_question = None
            if self._closing:
                return
            if choice is not None and check is not None:
                self._switch_to_writing(pending, check, choice)
            elif ask.can_switch:
                self._window.status_label.setText(
                    "Not started · this window stays read-only; nothing changed"
                )

        self._write_question = self.write_access_dialogs.ask(self._window, ask, answered)

    def _switch_to_writing(
        self, pending: _PendingWrite, check: ServerCheck, choice: TakeoverChoice
    ) -> None:
        """The box's answer: Take over writing's drain and lease (``choice``: once the server
        is idle, or now), then ``_continue_after_takeover``."""

        self._after_takeover = pending
        writer = self._database_writer
        state = self._window.database_writer_state
        if state == "ready":
            # Writing came here meanwhile (the server stopped by itself).
            self._continue_after_takeover()
            return
        if installation_changed():
            self._after_takeover = None
            self._offer_installation_restart()
            return
        runner = self._writer_takeover_runner
        if runner.busy and runner.phase in {_TAKEOVER_CHECK, _TAKEOVER_RUN}:
            self._after_takeover = None
            self._join_take_over(pending)
            return
        record = None if writer is None else writer.holder_record
        if (
            writer is None
            or state != "read_only"
            or runner.busy
            or record is None
            or record.holder != check.holder.holder
        ):
            # Another program writes now, or the server is being checked: nothing was asked.
            self._after_takeover = None
            self.show_database_writer_state()
            self._window.status_label.setText(
                f"Not started · what writes changed while the question was open; click "
                f"{pending.button} again"
            )
            return
        if not self._start_take_over_run(writer, check, choice):
            self._drop_pending_write()

    def _continue_after_takeover(self) -> None:
        """This window writes now: start the action that asked again (it checks everything
        again and asks its own confirmations), or say how to start it."""

        pending, self._after_takeover = self._after_takeover, None
        if pending is None or self._closing:
            return
        if self._window.database_writer_state != "ready":
            self._say_not_started(pending)
            return
        action = pending.action[:1].upper() + pending.action[1:]
        if pending.retry is None:
            self._window.status_label.setText(f"This window writes now · {action} again here")
            return
        self._window.status_label.setText(f"This window writes now · continuing: {action}")
        QTimer.singleShot(0, self, partial(self._run_pending, pending))

    def _run_pending(self, pending: _PendingWrite) -> None:
        """Start the action again, only on what was clicked (0.9.7 review): a selection that
        changed while the window switched, or a window that closed, runs nothing."""

        retry = pending.retry
        if retry is None or self._closing:
            return
        status = self._window.status_label
        if isinstance(retry, SameClick):
            now = read_targets(retry.targets)
            closed = pending.clicked is True and now is False  # a dialog that was open
            if pending.clicked is GONE or now is GONE or closed:
                status.setText(
                    f"Not started · the window you clicked {retry.button} in has closed; open it "
                    f"and click {retry.button} again"
                )
                return
            if now != pending.clicked:
                status.setText(
                    "Not started · what you clicked changed while this window switched to "
                    f"writing; click {retry.button} again"
                )
                return
        owner = getattr(retry, "__self__", None)
        if isinstance(owner, QObject) and not shiboken6.isValid(owner):
            status.setText(
                f"Not started · the window you clicked in has closed; open it and {pending.action} "
                "again"
            )
            return
        retry()

    def _drop_pending_write(self) -> None:
        """A take-over ended without writing here: the action that asked does not start, and
        the window says so (0.9.7 review: never silently)."""

        pending, self._after_takeover = self._after_takeover, None
        if pending is not None:
            # After the take-over's own words (set by the caller in this same event).
            QTimer.singleShot(0, self, partial(self._say_not_started, pending))

    def _say_not_started(self, pending: _PendingWrite) -> None:
        if self._closing:
            return
        status = self._window.status_label
        note = f"{pending.action} did not start"
        text = status.text()
        if note not in text:
            status.setText(f"{text} · {note}" if text else f"Not started · {note}")

    @property
    def write_continues(self) -> str | None:
        """The action that starts again once a take-over makes this window write (tests)."""

        pending = self._after_takeover
        return None if pending is None else pending.action

    def refuse_unrouted(
        self,
        action: str,
        *,
        show: Callable[[str], None] | None = None,
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """A change that only this window can make (not routed to the automation server):
        refuse it while this window may not write, say why (``show``, else the status line) and
        ask as ``ask_to_write`` does. True when refused."""

        reason = self.unrouted_tool_reason(action)
        if reason is None:
            return False
        (show or self._window.status_label.setText)(reason[:1].upper() + reason[1:])
        self.ask_to_write(action, retry=retry)
        return True

    def refuse_without_server(
        self,
        action: str,
        *,
        show: Callable[[str], None] | None = None,
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """A change that runs here while this window writes, else on the automation server that
        writes: refuse it (and ask) only when neither can make it now. True when refused."""

        if self.tool_server_holder() is not None:
            return False
        return self.refuse_unrouted(action, show=show, retry=retry)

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

    def refuse_review_change(
        self,
        done: str,
        verb: str,
        show: Callable[[str], None],
        *,
        ask: bool = False,
        retry: Callable[[], None] | None = None,
    ) -> bool:
        """Before a Review decision or write starts: refuse it, visibly, while this window may
        not write (``DesktopWriter.check_change``: a free lease is taken first, as a write would
        take it). True when refused. 0.9.7: at a click (``ask`` or ``retry``) it also asks
        whether to switch this window to writing (``ask_to_write``)."""

        writer = self._database_writer
        if writer is None or writer.check_change() is None:
            return False
        self.show_review_refusal(self.review_refusal_text(done, verb), show)
        if ask or retry is not None:
            self.ask_to_write(verb, retry=retry)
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
        return words.WINDOW_OTHER()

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
            self._window.status_label.setText(words.WINDOW_CHECKING())
            return
        if writer.recovery_runs == self._database_writer_runs_seen:
            return
        # The first recovery and a later acquisition both finish here.
        self._database_writer_runs_seen = writer.recovery_runs
        initial, self._initial_recovery = self._initial_recovery, False
        if state != "ready":
            # 0.8.15: the read-only banner says so (WindowBanners.follow_writer).
            self._drop_pending_write()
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
        if places := getattr(writer, "hidden_folders_left", ()):
            from beatneat.ui.shell_banners import BannerAction

            self._window.banners.problem(
                texts.HIDDEN_FOLDERS(),
                hidden_folders_message(places),
                key="hiddenFolders",
                name="startupNoticeBanner",
                health_notice=True,
                actions=(
                    BannerAction(
                        texts.FOLDERS_ACTIVITY(),
                        self._window.job_surface_controller.open_activity_from_strip,
                        "openFolderActivity",
                    ),
                ),
            )
        self._window.home_workspace.refresh_requested.emit()
        self._window.status_label.setText(words.WINDOW_CAN_CHANGE())
        activity = getattr(self._window, "activity_controller", None)
        if activity is not None:
            activity.update_undo_state()  # 0.9.9: its rows' Undo waited for this
        # 0.8.64: a final frame repair whose cleanup still waits is shown in Needs you.
        check_repair_cleanups(self._window)
        if writer.recovered_jobs:
            self._window.resume_recovered_jobs(writer.recovered_jobs)
        else:
            self._window.inspect_transaction_recovery_in_background()
        # 0.9.7: a take-over a click asked for has made this window write: that action starts
        # again.
        self._continue_after_takeover()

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

    def unrouted_tool_reason(self, action: str = "run this tool") -> str | None:
        """Say why a tool that still needs the desktop writer cannot start."""

        if self._window.database_writer_state == "ready":
            return None
        return self.read_only_reason_for(action) or self._review_reason(action)

    def ask_if_read_only(self, reason: str | None, action: str = "") -> str | None:
        """0.9.7 (owner ruling): ``reason`` refused a click; when it is only that this window is
        read-only (a ``ReadOnlyReason``), ask whether to switch to writing. ``reason`` back."""

        if isinstance(reason, ReadOnlyReason) and action:
            reason.ask = None  # asked here, by the action's own name: not again when shown
            self.ask_to_write(action)
            return reason
        return ask_at_click(reason)

    def read_only_reason_for(self, action: str) -> ReadOnlyReason | None:
        """0.9.7 (owner ruling): when the only reason a control can't act is that this window is
        read-only, that reason (a ``ReadOnlyReason``): the control stays clickable and its
        click asks to switch (``ask_to_write``). ``None`` for every other reason."""

        if (
            self._window.database_writer_state != "read_only"
            or self._database_writer is None
            or self._closing
            or self._transition_reason(action)
        ):
            return None
        # 0.9.9: once the other program has ended, no writer is named.
        free = self._nobody_writes()
        reason = TOOL_PAGE_READ_ONLY() if free else self.read_only_change_reason(action)
        return ReadOnlyReason(reason, action, partial(self.ask_to_write, action))

    def probe_tool_server(self) -> None:
        """Check the candidate writer before offering routed menu actions."""

        if (
            self.tool_server_holder() is None
            or self.tool_server_connected()
            or self._tool_server_probe.busy
        ):
            return
        self._tool_server_probe.start(
            "checking the background server", lambda _progress: self.connect_tool_server()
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
            raise DesktopWriterChanged("The database writer changed. Review the action again.")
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
            return "Waiting for the background server to connect. Try Undo again once it connects."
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
            # 0.9.7: the status read before the question at a click takes nothing over yet.
            and self._writer_takeover_runner.phase not in {_MANUAL_CHECK, _ASK_CHECK, _FREE_ROLE}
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
        elif self.giving_back:
            # 0.9.7: Give writing back starts the server again and waits for it to answer.
            self._window.top_bar.set_writer_state(
                GIVING_BACK_CHIP,
                tone="accent",
                detail=f"Giving writing back: {self._give_back_progress or 'working'}.",
            )
        elif self.handover_server is not None:
            # 0.8.59: this window writes beside a read-only automation server.
            self._window.top_bar.set_writer_state(
                WRITING_HERE_CHIP,
                tone="neutral",
                detail="This window writes the library database. The background server on this "
                f"computer runs read-only beside it; {HAND_OVER_TEXT} (this chip's menu) lets "
                "the server write instead.",
                can_hand_over=True,
            )
        elif self.give_back_offered:
            # 0.9.7: this window took writing over and the server is stopped.
            self._window.top_bar.set_writer_state(
                WRITING_HERE_CHIP,
                tone="neutral",
                detail=GIVE_BACK_DETAIL,
                can_give_back=True,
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
        tools = getattr(self._window, "tools_workspace", None)
        if tools is not None:
            tools.refresh_write_access()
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
        elif self.giving_back:
            text = f"Giving writing back: {self._give_back_progress or 'working'}."
        elif self.give_back_offered and self.handover_server is None:
            text = GIVE_BACK_DETAIL
        elif writer is None or state == "ready":
            text = self._handover_refusal or (
                "This window writes the library database. The background server on this "
                "computer runs read-only beside it."
                if self.handover_server is not None
                else "This window writes the library database. No read-only background server "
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
            can_give_back=self.give_back_offered
            and self.handover_server is None
            and not self.handover_active
            and not self.giving_back,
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
                    or "no read-only background server answers on this computer"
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
        self._begin_handover(server)

    def _begin_handover(self, server: WaitingServerFound) -> None:
        """Wait for this window's work (with its progress window), then hand over."""

        self._handover_target = server
        self._handover_probe_timer.stop()
        self._handover_probe.discard()
        dialog = WriterHandoverProgressDialog(self._window)
        dialog.cancel_requested.connect(self.cancel_handover_wait)
        self._handover_dialog = dialog
        dialog.show()
        self._handover_wait_timer.start()
        self._poll_handover_wait()

    # ---- 0.9.7: Give writing back (start the drained server again, then hand over) ------------
    @property
    def give_back_offered(self) -> bool:
        """This window writes after taking writing over from the server, which is stopped."""

        writer = self._database_writer
        return (
            writer is not None
            and writer.state == "ready"
            and self.drained_server is not None
            and not self._window._safe_mode
            and not installation_changed()
        )

    @property
    def giving_back(self) -> bool:
        """Starting the server again and waiting for it to answer (the hand-over follows)."""

        return self._give_back_runner.busy

    @Slot()
    def give_writing_back(self) -> None:
        """Give writing back to the background server this window took it from (0.9.7).

        Confirms first, then starts the server again on a background thread (the path the window
        runs when it closes: the same command line, folder, log and token; event
        ``server_restart``), waits until it answers read-only, and hands writing to it as Hand
        writing to the server does (it waits for this window's work first). Each step shows in
        a progress window; the end is a banner.
        """

        if installation_changed():
            self._offer_installation_restart()
            return
        if self.handover_active or self.giving_back:
            self._window.status_label.setText(
                "Giving writing back · still working; see its progress window"
            )
            return
        drained = self.drained_server
        if not self.give_back_offered or drained is None:
            self.show_database_writer_state()
            self._window.status_label.setText(
                "Give writing back is not available · this window did not take writing over "
                "from the background server, or it is not writing now"
            )
            return
        if self.handover_server is not None:
            # The server already runs read-only beside this window: hand over to it.
            self.hand_writing_to_server()
            return
        command = self._restart_command(drained, on_close=False)
        if command is None:
            self._give_back_not_startable(drained)
            return
        if not self.handover_dialogs.confirm_give_back(self._window):
            self._window.status_label.setText(
                "Give writing back cancelled · nothing changed; this window keeps writing"
            )
            return
        work = desktop_work_in_progress(self._window)
        if work and not self.handover_dialogs.ask_wait(self._window, work):
            self._window.status_label.setText(
                "Give writing back cancelled · nothing changed; this window keeps writing"
            )
            return
        self._start_give_back(drained, command)

    def _give_back_not_startable(self, drained: DrainedServer) -> None:
        process_id = drained.holder.process_id
        if process_id is not None and self.process_exists(process_id):
            # Its drain was cancelled or it still drains: it never exited.
            self.drained_server = None
            self.show_database_writer_state()
            self.probe_handover_server()
            text = (
                "The background server still runs. Once it answers read-only beside this "
                f"window, {HAND_OVER_TEXT} (the writer chip's menu) hands writing to it."
            )
        else:
            hint = manual_start_hint(drained.published)
            text = (
                "The background server did not say how it was started (an older version), so "
                f"it can't be started from here. Start it with: {hint}. Once it answers, "
                f"{HAND_OVER_TEXT} hands writing to it."
            )
        self._window.status_label.setText("Give writing back not started · " + text)
        self.show_writer_takeover_notice(
            "Give writing back not started", text, warning=False, name="writerGiveBackNotice"
        )

    def _start_give_back(self, drained: DrainedServer, command: RestartCommand) -> None:
        settings = self._window._user_settings
        find = self.find_waiting_server
        playback_token = self._playback_token(drained)
        answer_seconds = self.give_back_answer_seconds
        data_dir = self._data_dir()
        self._give_back_stop = False
        # Until the worker starts it, the close starts it (``shutdown``); after, nobody else.
        self._give_back_drained = drained
        self._give_back_target = drained
        self._give_back_start_result = None
        self._give_back_start_done.clear()
        self.drained_server = None

        def start(progress: Progress) -> RestartResult | None:
            try:
                with self._give_back_lock:
                    if self._give_back_stop or self._give_back_drained is None:
                        return None
                    self._give_back_drained = None
                progress(0, 2, "starting the background server")
                try:
                    result = self._start_drained(drained, command, playback_token, None)
                except Exception as exc:  # said as a start that failed
                    result = RestartResult(False, reason=f"it failed ({type(exc).__name__}).")
                with self._give_back_lock:
                    self._give_back_start_result = result
                    # 0.9.7 review: the window closed during the start; nobody else says so.
                    record = self._give_back_closing and not result.started
                if record and data_dir is not None:
                    record_failure(data_dir, reason=result.reason, command=command.display())
                return result
            finally:
                self._give_back_start_done.set()

        def start_and_find(progress: Progress) -> object:
            result = start(progress)
            if result is None or not result.started:
                return result
            progress(1, 2, "waiting for the background server to answer")
            deadline = monotonic() + answer_seconds
            while not self._give_back_stop and monotonic() < deadline:
                found = find(settings)
                if found is not None:
                    return found
                sleep(GIVE_BACK_POLL_SECONDS)
            return result

        if not self._give_back_runner.start(_GIVE_BACK_RUN, start_and_find):
            self._give_back_drained = self._give_back_target = None
            self._give_back_start_done.set()
            self.drained_server = drained
            self._window.status_label.setText("Give writing back not started · try again")
            return
        self._handover_probe_timer.stop()
        self._handover_probe.discard()
        dialog = WriterHandoverProgressDialog(self._window, title=GIVE_BACK_TEXT)
        dialog.cancel_requested.connect(self.cancel_give_back)
        dialog.set_progress("starting_server", "starting the background server")
        self._give_back_dialog = dialog
        dialog.show()
        self._give_back_progress = "starting the background server"
        self.show_database_writer_state()
        self._window.status_label.setText("Giving writing back · starting the background server")

    @Slot()
    def cancel_give_back(self) -> None:
        """Stop waiting for the server: this window keeps writing (a server already started
        keeps running read-only; Hand writing to the server is offered once it answers)."""

        self._give_back_stop = True
        self._window.status_label.setText(
            "Giving writing back · stopping; this window keeps writing"
        )

    def _close_give_back_dialog(self) -> None:
        dialog, self._give_back_dialog = self._give_back_dialog, None
        self._give_back_progress = ""
        if dialog is not None:
            dialog.finish()
            dialog.deleteLater()

    @Slot(str, int, int, str)
    def _on_give_back_progress(self, _phase: str, done: int, _total: int, text: str) -> None:
        self._give_back_progress = text
        if self._give_back_dialog is not None:
            self._give_back_dialog.set_progress(
                "starting_server" if done == 0 else "server_answering", text
            )
        self.show_database_writer_state()
        self._window.status_label.setText("Giving writing back · " + text)

    @Slot(str, object)
    def _on_give_back_found(self, _phase: str, outcome: object) -> None:
        self._close_give_back_dialog()
        if self._closing:
            return
        stopped = self._give_back_stop
        if isinstance(outcome, WaitingServerFound | RestartResult) and (
            isinstance(outcome, WaitingServerFound) or outcome.started
        ):
            self._give_back_target = None  # it runs again: nothing left to start
        if isinstance(outcome, WaitingServerFound):
            self.show_database_writer_state()
            if outcome.write_refusal:
                self._set_handover_server(outcome)
                self._give_back_ended(
                    "The background server can't take writing",
                    f"It started again, but it can't take writing from this window: "
                    f"{outcome.write_refusal} This window keeps writing.",
                    warning=True,
                    outcome="refused",
                )
                return
            if stopped:
                self._set_handover_server(outcome)
                self._give_back_ended(
                    "Give writing back stopped",
                    "The background server runs again, read-only; this window keeps writing. "
                    f"{HAND_OVER_TEXT} (the writer chip's menu) hands writing to it.",
                    warning=False,
                    outcome="stopped",
                )
                return
            self.handover_server = outcome
            writer = self._database_writer
            if writer is None or writer.state != "ready":
                # 0.9.7 review: this window stopped writing as the server answered.
                self.show_database_writer_state()
                self._give_back_ended(
                    "Give writing back stopped",
                    "The background server runs again, but this window no longer writes, so "
                    "nothing was handed over. " + f"Now: {self.database_refusal_label()}.",
                    warning=False,
                    outcome="not_writing",
                )
                return
            self._window.status_label.setText(
                "Giving writing back · the background server answers; handing writing to it"
            )
            self._begin_handover(outcome)
            return
        if isinstance(outcome, RestartResult) and outcome.started and stopped:
            self.show_database_writer_state()
            self.probe_handover_server()
            self._give_back_ended(
                "Give writing back stopped",
                "The background server runs again, read-only; this window keeps writing. Once "
                f"it answers, {HAND_OVER_TEXT} (the writer chip's menu) hands writing to it.",
                warning=False,
                outcome="stopped",
            )
            return
        if isinstance(outcome, RestartResult) and outcome.started:
            self.show_database_writer_state()
            self.probe_handover_server()
            self._give_back_ended(
                "The background server started",
                "It started again but has not answered yet, so this window keeps writing. "
                f"Once it answers, {HAND_OVER_TEXT} (the writer chip's menu) hands writing to it.",
                warning=False,
                outcome="not_answering",
            )
            return
        self._restore_give_back(outcome)

    def _restore_drained(self) -> None:
        """The give-back did not start its server: the close still starts it."""

        with self._give_back_lock:
            self._give_back_drained = None
        target, self._give_back_target = self._give_back_target, None
        if self.drained_server is None and target is not None:
            self.drained_server = target

    def _restore_give_back(self, outcome: object) -> None:
        """The server was not started: this window keeps writing and still starts it when it
        closes."""

        self._restore_drained()
        self.show_database_writer_state()
        self.probe_handover_server()  # its timer stopped while the give-back ran
        if isinstance(outcome, RestartResult):
            self._give_back_ended(
                "The background server didn't start",
                f"It could not be started again: {outcome.reason} This window keeps writing.",
                warning=True,
                outcome="start_failed",
            )
        else:
            self._window.status_label.setText(
                "Give writing back stopped · nothing changed; this window keeps writing"
            )

    @Slot(str, str)
    def _on_give_back_failed(self, _phase: str, message: str) -> None:
        self._close_give_back_dialog()
        if self._closing:
            return
        self._restore_drained()
        self.show_database_writer_state()
        self.probe_handover_server()
        self._give_back_ended(
            "Give writing back failed",
            f"Starting the background server failed ({message}). This window keeps writing.",
            warning=True,
            outcome="failed",
        )

    def _give_back_ended(self, title: str, message: str, *, warning: bool, outcome: str) -> None:
        self._window.status_label.setText(f"{title} · {message}")
        diagnostic_event("writer_give_back", outcome=outcome)
        self.show_writer_takeover_notice(
            title, message, warning=warning, name="writerGiveBackNotice"
        )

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
        work = self._handover_work()
        if work:
            self._show_handover_wait(work)
            return
        # Drain what waits for a delay: the interface positions are saved now.
        self._flush_interface_saves()
        refusal = writer.begin_handover()
        if refusal is not None:
            self._end_handover_wait("Hand-over not started · " + refusal)
            return
        work = self._handover_work()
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

    def _handover_work(self) -> list[str]:
        """What the hand-over waits for: this window's work, and (0.9.7) its own background
        runs (the BPM, key and mood tag read), which are asked to pause at their next chunk as
        a drain pauses them, so letting writing go never cuts a chunk. The server's look
        continues them."""

        work = desktop_work_in_progress(self._window)
        pausing = False
        for manager in self._window.local_run_managers().managers():
            manager.stop_all_for_drain(background_only=True)
            pausing = pausing or manager.live_run_count() > manager.live_run_count(
                include_background=False
            )
        if pausing:
            work.append(_BACKGROUND_READ_PAUSING)
        if not work:
            # 0.9.11: every other change of this window too, a run of its own services or a
            # dialog's: the server would repair the song it is at as interrupted.
            managers = self._window.local_run_managers().managers()
            writer = self._database_writer
            if words := desktop_end.waiting_words(self._window, managers, writer):
                work.append(words)
        return work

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
            getattr(writer, "holder_record", None),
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
        self._start_writer_check(route.holder, phase=_MANUAL_CHECK)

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

        self._begin_take_over()

    def _begin_take_over(self) -> bool:
        """``take_over_writing``; True when the server's status read started (0.9.7: the
        question at a click follows that take-over)."""

        if installation_changed():
            self._offer_installation_restart()
            return False
        if self._writer_takeover_runner.busy:
            self._window.status_label.setText(
                "Taking over writing · still waiting for the background server"
            )
            return False
        if self._drain_cancel_runner.busy:
            self._window.status_label.setText(
                "Take over writing · still cancelling the server's drain; try again once the "
                "server has answered"
            )
            return False
        writer = self._database_writer
        route = self.writer_takeover_route()
        if writer is None or route is None:
            self.show_database_writer_state()
            self._window.status_label.setText(
                words.WINDOW_CAN_CHANGE()
                if self._window.database_writer_state == "ready"
                else "Take over writing is not available · " + self.database_refusal_label()
            )
            return False
        holder = route.holder
        if not route.available or holder is None:
            # Answers the click: a box, as before (the banner carries the outcomes of the work).
            self._window._show_notice_box(
                route.title, route.message, warning=False, name="writerTakeoverNotice"
            )
            self._window.status_label.setText(
                "Take over writing is not available · nothing was asked of the lease holder"
            )
            return False
        return self._start_writer_check(holder, phase=_TAKEOVER_CHECK)

    def _start_writer_check(self, holder: LeaseHolder, *, phase: str) -> bool:
        cancellation = TakeoverCancellation()
        access = self._window.writer_takeover_access
        connection_file = connection_file_path(self._window._user_settings)

        def check(_progress: Progress) -> ServerCheck | TakeoverOutcome:
            return check_server(
                holder, connection_file=connection_file, cancellation=cancellation, access=access
            )

        if not self._writer_takeover_runner.start(phase, check):
            if phase != _ASK_CHECK:
                self._window.status_label.setText(
                    "Taking over writing · still waiting for the background server"
                )
            return False
        self._window._writer_takeover_cancellation = cancellation
        self._checking_server = holder
        if phase == _ASK_CHECK:
            self.show_database_writer_state()
            return True
        if phase == _MANUAL_CHECK:
            self.show_database_writer_state()
            self._window.status_label.setText(words.WRITER_CHECKING())
            self._checking_revision = self._window.status_label.revision
            return True
        self._writer_takeover_progress = "reading what the background server is doing"
        self.show_database_writer_state()
        self._window.status_label.setText(
            "Take over writing · reading what the background server is doing"
        )
        return True

    def _confirm_writer_takeover(self, check: ServerCheck) -> None:
        """The confirmation with the server's activity; then the take-over (wait or now)."""

        writer = self._database_writer
        if writer is None or writer.state != "read_only":
            self.show_database_writer_state()
            self._window.status_label.setText(
                "Take over writing · nothing to take over: " + self.database_refusal_label()
                if writer is not None and writer.state != "ready"
                else words.WINDOW_CAN_CHANGE()
            )
            if writer is not None and writer.state == "ready":
                self._continue_after_takeover()
            else:
                self._drop_pending_write()
            return
        access = self._window.writer_takeover_access
        route = takeover_route(
            check.holder,
            wait_seconds=access.wait_seconds,
            restart_on_close=access.restart_on_close,
        )
        choice = WriterTakeoverDialog.confirm(self._window, route, check, access)
        if choice is None:
            self._drop_pending_write()
            self._window.status_label.setText(
                "Take over cancelled · nothing was asked of the server; the window stays read-only"
            )
            return
        self._start_take_over_run(writer, check, choice)

    def _start_take_over_run(
        self, writer: DesktopWriter, check: ServerCheck, choice: TakeoverChoice
    ) -> bool:
        """The take-over after its confirmation (or the question at a click, 0.9.7): the idle
        wait (``wait``) or not, the drain, the exit and the lease, in a worker with its
        progress window. False when it could not start (the action that asked is dropped)."""

        access = self._window.writer_takeover_access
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
            self._drop_pending_write()
            return False
        self._window._writer_takeover_cancellation = cancellation
        first: TakeoverStage = "waiting_for_idle" if choice == "wait" else "draining"
        self._writer_takeover_progress = (
            "waiting for the background server to be idle"
            if choice == "wait"
            else "asking the background server to drain"
        )
        dialog = WriterTakeoverProgressDialog(self._window)
        dialog.stop_requested.connect(self.stop_writer_takeover)
        dialog.drain_now_requested.connect(self._drain_writer_takeover_now)
        dialog.set_progress(first, self._writer_takeover_progress)
        if (pending := self._after_takeover) is not None:
            dialog.set_then(f"Then: {pending.action} (where you clicked).")
        self._writer_takeover_dialog = dialog
        dialog.show()
        self.show_database_writer_state()
        self._window.status_label.setText("Taking over writing · " + self._writer_takeover_progress)
        return True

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
        if phase == _FREE_ROLE:
            self._free_role_tried()
            return
        if phase == _ASK_CHECK:
            self._finish_ask_check(outcome)
            return
        if phase == _MANUAL_CHECK:
            self._finish_manual_check(outcome)
            self._ask_after_check()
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
                self._drop_pending_write()
                self._window.status_label.setText(
                    "Take over stopped · nothing was asked of the server; the window stays "
                    "read-only"
                )
                return
            self._confirm_writer_takeover(outcome)
            return
        if not isinstance(outcome, TakeoverOutcome):
            self._drop_pending_write()
            return
        if outcome.drained is not None:
            # 0.8.20: started again when this window closes (0.9.7: or by Give writing back).
            self.drained_server = outcome.drained
            self.show_database_writer_state()
        if outcome.taken:
            state = self._window.database_writer_state
            if state == "recovering":
                self._window.status_label.setText(
                    "Took over writing · the background server has exited; startup recovery "
                    "runs first, changes are refused until it has finished"
                )
            elif state == "ready":
                self._window.status_label.setText(words.WINDOW_CAN_CHANGE())
                # 0.9.7: the action that asked to switch starts again.
                self._continue_after_takeover()
            else:
                # recovery_failed: the writer's own notice says so
                # (_on_database_writer_changed); the action that asked does not start.
                self._drop_pending_write()
            # recovering: the action that asked starts once recovery has finished.
            return
        self._drop_pending_write()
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
        if _phase == _FREE_ROLE:
            self._free_role_tried()
            return
        if _phase == _ASK_CHECK:
            self._finish_ask_check(None, failure=f"reading it failed ({message}).")
            return
        if _phase == _MANUAL_CHECK:
            self._finish_manual_check(None)
            self._ask_after_check()
            return
        self._end_writer_takeover(unreadable=_phase == _TAKEOVER_CHECK)
        self._drop_pending_write()
        self._window.status_label.setText("Still read-only · take over writing failed")
        self.show_writer_takeover_notice(
            "Still read-only",
            f"Take over writing failed ({message}); this window stays read-only.",
            warning=True,
        )

    def _finish_ask_check(self, outcome: object, *, failure: str = "") -> None:
        """The server's status, read for the question at a click: open the one box."""

        cancellation = self._window._writer_takeover_cancellation
        stopped = cancellation is not None and cancellation.is_cancelled()
        check = outcome if isinstance(outcome, ServerCheck) else None
        self._end_writer_takeover(unreadable=not stopped and check is None)
        pending, self._asking = self._asking, None
        if pending is None or stopped or self._closing:
            return
        if isinstance(outcome, TakeoverOutcome):
            failure = outcome.message
        self._open_write_question(pending, check, failure=failure)

    def _ask_after_check(self) -> None:
        """ "Check the server" has answered: the click that waited for it asks now."""

        pending, self._asking = self._asking, None
        if pending is not None and not self._closing:
            if self._window.database_writer_state == "read_only":
                self._ask(pending)
            else:
                self._open_write_question(pending, None)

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
                "Cancelling the drain · asking the background server to accept writes again"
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


# 0.9.7: what the hand-over waits for while the window's background tag read pauses.
_BACKGROUND_READ_PAUSING: Final = "pausing the background read of BPM, key and mood tags"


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
