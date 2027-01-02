"""Run one automation operation from the desktop, here or on the automation server.

A window that holds the database writer runs the operation in its own automation service; a
read-only window (the local automation server holds the writer lease) sends it to that server,
like the other server-backed actions. :class:`OperationRunJob` submits a long operation as an
operation run and follows it ("X of Y done · N%", time left, Pause, Continue and Cancel, also
in the activity strip and on Home); :class:`OperationCall` makes one short call. Both work off
the GUI thread. 0.8.61: Pause is the run's pause (its segment ends and keeps its saved
position, so it lets go of the writer), Cancel the run's cancel (it discards the saved
position), and ``start`` asks Continue or Start over when this job's run is paused
(``ui/job_choices.guard_start``, through ``start_or_continue``).

The accuracy report and the model refit use them (``ui/accuracy_report_panel``,
``ui/refit_dialog``), and Check matched tracks against MusicBrainz
(``ui/musicbrainz_recheck_page``).

0.8.61: a poll never holds a control up: Pause, Stop and Continue asked while a status read
runs replace it (``TaskRunner.replace_when_idle``), and ``command_pending`` counts only the
controls and the start. :meth:`OperationRunJob.attach` follows a run this window did not start
(one an earlier session left paused or interrupted), so Continue works after a restart.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, Final, Literal

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.automation.desktop_server import (
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.ui.action_availability import read_only_reason
from beatneat.ui.messages_tools_shared import JOB_WRITER_CHANGED
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_server_service import ServerRuns, continue_run, start_run, stop_run
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_ACTIVE = frozenset({"queued", "running"})
_POLL = "poll"
_STOPS: Final[Mapping[str, Literal["pause", "cancel"]]] = {
    "operations.runs.pause": "pause",
    "operations.runs.cancel": "cancel",
}
WRITER_REQUIRED = read_only_reason("run this job")

type Backend = AutomationService | ServerRuns
type ServiceFactory = Callable[[], AutomationService]
type ServerFactory = Callable[[], DesktopServer | None]


class _WriterUnavailable(RuntimeError):
    pass


def _writer(
    factory: ServiceFactory, server_factory: ServerFactory
) -> tuple[AutomationService, DesktopServer | None]:
    """This window's service, and the automation server when that one holds the lease."""

    local = factory()
    if local.derived_writes_allowed():
        return local, None
    remote = server_factory()
    if remote is None:
        raise _WriterUnavailable(WRITER_REQUIRED)
    return local, remote


def _backend(factory: ServiceFactory, server_factory: ServerFactory) -> Backend:
    """Where runs go: this window's service when it may write, else the server's runs."""

    local, remote = _writer(factory, server_factory)
    return local if remote is None else ServerRuns(local, remote)


def _where_now(service: Backend | None, factory: ServiceFactory, server: ServerFactory) -> Backend:
    """Where a run's controls go now (0.8.61): the run's own service while it still writes,
    else wherever the writer is now (the automation server after it took the writer over, this
    window's service after Take over writing), else the service it had (its refusal stands)."""

    if (
        service is not None
        and not isinstance(service, ServerRuns)
        and service.derived_writes_allowed()
    ):
        return service
    try:
        return _backend(factory, server)
    except (_WriterUnavailable, DesktopServerUnavailable):
        if service is None:
            raise
        return service


def _readable_error(message: str) -> str:
    if message == WRITER_REQUIRED or message.startswith(
        ("The local background server", "The background server")
    ):
        return message
    return message[:300] if message else "The action could not finish. Try again."


def refusal_text(message: str) -> str:
    """0.8.60: a run its operation refused before any work, in the job's words: the reason,
    and that nothing changed (never "failed")."""

    reason = message.strip()[:300].rstrip(".")
    return f"Not started: {reason}. Nothing changed." if reason else "Not started. Nothing changed."


def _settled(service: Backend, run: dict[str, Any]) -> dict[str, Any]:
    """A local run that ended stops this window's run executor (as the check-up's job does)."""

    if not isinstance(service, ServerRuns) and run.get("status") not in _ACTIVE:
        service.operation_runs.stop()
    return run


class OperationRunJob(QObject):
    """Submit an operation as a run and follow it to its end (see the module)."""

    changed = Signal()
    # The run's document when it ended (completed, paused, cancelled, refused or failed).
    finished = Signal(object)

    def __init__(
        self,
        parent: QObject,
        factory: ServiceFactory,
        operation: str,
        *,
        key: str,
        label: str,
        unit: str = "items",
        server_factory: ServerFactory = lambda: None,
        poll_milliseconds: int = 400,
    ) -> None:
        super().__init__(parent)
        self._factory = factory
        self._server_factory = server_factory
        self.operation = operation
        self.label = label
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finish)
        self._runner.failed.connect(self._fail)
        self._runner.busy_changed.connect(lambda _busy: self.changed.emit())
        self._timer = QTimer(self)
        self._timer.setInterval(poll_milliseconds)
        self._timer.timeout.connect(self.poll)
        self._service: Backend | None = None
        self.run: dict[str, Any] = {}
        self.error = ""
        # 0.9.9: the run that was followed when its service stopped answering. It may be paused
        # or go on: ``attach`` finds out.
        self.lost_run_id = ""
        # 0.8.61: Start over's fresh run, started once the paused run's Cancel has ended it.
        self._start_after_cancel: dict[str, Any] | None = None
        self.job: WindowJob[QObject] = WindowJob(
            key,
            label=label,
            unit=unit,
            controls=ITEM_LOOP,
            busy=lambda: self.active or self.can_continue,
            on_pause=self.pause,
            on_stop=self.pause,
            on_resume=self._resume_from_activity,
            on_continue=self.resume,
            continue_ready=lambda: self.can_continue,
            on_cancel=self.cancel,
            on_discard=self._discarded,
        )

    @property
    def active(self) -> bool:
        return self._runner.busy or self.run.get("status") in _ACTIVE

    @property
    def command_pending(self) -> bool:
        """A start or a control is on its way (a status poll is not)."""

        return self._runner.busy and self._runner.phase != _POLL

    @property
    def can_continue(self) -> bool:
        return bool((self.run.get("controls") or {}).get("resume"))

    @property
    def on_server(self) -> bool:
        return isinstance(self._service, ServerRuns)

    def start(
        self,
        arguments: Mapping[str, Any] | None = None,
        *,
        local_start: Callable[[AutomationService], dict[str, Any]] | None = None,
    ) -> bool:
        if self.active:
            return False
        values = dict(arguments or {})
        self.error = self.lost_run_id = ""
        self.run = {}
        self.job.begin(None)
        operation = self.operation
        factory, server_factory = self._factory, self._server_factory

        def work(_progress: Any) -> tuple[Backend, dict[str, Any]]:
            if local_start is not None:
                local = factory()
                run = local_start(local) if local.derived_writes_allowed() else {}
                return local, _settled(local, run)
            service = _backend(factory, server_factory)
            return service, _settled(service, start_run(service, operation, values))

        return self._runner.start(self.operation, work)

    def continue_run(self, run_id: str) -> bool:
        """0.8.59 (Home's Running and next): Continue an existing paused or interrupted run of
        this operation (``operations.runs.resume`` without new arguments), here or on the
        automation server like ``start``, and follow it to its end. An interrupted run continues
        as a new run, which this job then follows."""

        if self.active:
            return False
        self.error = ""
        self.run = {"run_id": run_id}
        self.job.begin(None)
        factory, server_factory = self._factory, self._server_factory

        def work(_progress: Any) -> tuple[Backend, dict[str, Any]]:
            service = _backend(factory, server_factory)
            return service, _settled(service, continue_run(service, run_id))

        return self._runner.start(self.operation, work)

    def _change(
        self,
        action: Callable[[Backend, str], dict[str, Any]],
        *,
        phase: str = "",
        follow_writer: bool = False,
    ) -> bool:
        """``follow_writer`` (the controls, 0.8.61): the call goes where the writer is now, so
        Continue after a writer change reaches the run's new home."""

        run_id, service = self.run.get("run_id"), self._service
        if not isinstance(run_id, str) or service is None:
            return False
        factory, server_factory = self._factory, self._server_factory

        def work(_progress: Any) -> tuple[Backend, dict[str, Any]]:
            active = _where_now(service, factory, server_factory) if follow_writer else service
            if not isinstance(active, ServerRuns):
                active.operation_runs.background = True
            return active, _settled(active, action(active, run_id))

        return self._runner.start(phase or self.operation, work)

    def _control(self, action: Callable[[Backend, str], dict[str, Any]]) -> bool:
        """A control replaces a status poll still running (its answer is superseded)."""

        if self._runner.phase == _POLL and self.run.get("run_id") and self._service is not None:
            # A status read owns no change. Leave just that read behind so a
            # hung connection cannot prevent the control reaching the writer.
            self._runner.leave_read()
        return self._change(action, follow_writer=True)

    def poll(self) -> None:
        self._change(
            lambda service, run_id: service.get_operation_run(run_id, items_limit=1), phase=_POLL
        )

    def attach(self, run_id: str) -> bool:
        """Follow ``run_id`` from where it lives now: a run this window did not start (an
        earlier session's), or its own again after a writer change. Reading needs no writer:
        without one the window's own service reads it (a control then finds the writer)."""

        if self.active:
            return False
        self.error = ""
        self.lost_run_id = run_id  # until it answers
        factory, server_factory = self._factory, self._server_factory

        def work(_progress: Any) -> tuple[Backend, dict[str, Any]]:
            try:
                service: Backend = _backend(factory, server_factory)
            except (_WriterUnavailable, DesktopServerUnavailable):
                service = factory()
            return service, _settled(service, service.get_operation_run(run_id, items_limit=1))

        return self._runner.start(_POLL, work)

    def pause(self) -> None:
        self._control(lambda service, run_id: stop_run(service, run_id, "pause"))

    def stop(self) -> None:
        """0.8.61: Stop is Pause (the run keeps its progress for Continue)."""

        self.pause()

    def cancel(self) -> None:
        """0.8.61: Cancel the run: it ends at its next safe point (a paused run at once) and its
        saved position is discarded. The caller asked first."""

        self._control(lambda service, run_id: stop_run(service, run_id, "cancel"))

    def _discarded(self) -> None:
        """After a Cancel nothing is left to continue."""

        if self.run.get("status") not in _ACTIVE:
            self.run = {key: self.run[key] for key in ("run_id", "status") if key in self.run}

    def start_or_continue(self, parent: Any, arguments: Mapping[str, Any] | None = None) -> bool:
        """0.8.61: Start, asking first when this job's run is paused: Continue from where it
        paused (the default) or Start over (the paused run is cancelled, then a fresh run
        starts)."""

        from beatneat.ui.job_choices import guard_start

        if not guard_start(parent, self.job):
            return False
        if self.run.get("status") in {"paused", "interrupted"}:
            # Start over: the paused run's Cancel was sent; the fresh run starts when it ends.
            self._start_after_cancel = dict(arguments or {})
            return True
        return self.start(arguments)

    def resume(self) -> bool:
        return self._control(continue_run)

    def _resume_from_activity(self) -> None:
        self.resume()

    def line(self) -> str:
        """The run's progress in words (its own message first)."""

        if self.error:
            return self.error
        if self.job.server_line and self.job.state == "running":
            return self.job.line()
        detail = (self.run.get("progress") or {}).get("message")
        line = self.job.line() or "Starting…"
        return f"{detail} · {line}" if detail else line

    @Slot(str, object)
    def _finish(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple):
            return
        self._service, run = result
        self.error = ""  # 0.9.10: an answer ends what a poll without one had said
        previous = self.run
        self.run, self.lost_run_id = dict(run), ""
        if (
            previous.get("run_id") == self.run.get("run_id")
            and previous.get("status") in {"paused", "interrupted"}
            and self.run.get("status") in _ACTIVE
            and not (self.run.get("progress") or {}).get("done")
            and (previous.get("progress") or {}).get("done")
        ):
            # Continue can answer before the worker has loaded its checkpoint.
            self.run["progress"] = previous["progress"]
        self.job.label = f"{self.label} · {SERVER_MODE_LABEL}" if self.on_server else self.label
        progress = self.run.get("progress") or {}
        total, done = progress.get("total"), progress.get("done") or 0
        if not self.job.progress.started:
            self.job.begin(total, done=done)
        else:
            self.job.advance(done, total)
        self.job.follow_progress(progress)
        state = self.run.get("status")
        if state in _ACTIVE:
            self.job.progress.resume()
            self.job.state = "running"
            self._timer.start()
        else:
            self._timer.stop()
            if self.can_continue:
                self.job.progress.pause()
                self.job.state = "paused"
            else:
                self.job.state = "finished"
            pending, self._start_after_cancel = self._start_after_cancel, None
            if pending is not None and state == "cancelled":
                # Start over: the paused run is cancelled; now the fresh run.
                self.changed.emit()
                self.start(pending)
                return
            if state in {"failed", "refused"}:
                error = self.run.get("error")
                message = error.get("message") if isinstance(error, Mapping) else None
                self.error = (
                    refusal_text(str(message or ""))
                    if state == "refused"
                    else _readable_error(str(message or ""))
                )
            self.finished.emit(dict(self.run))
        self.changed.emit()

    @Slot(str, str)
    def _fail(self, _phase: str, message: str) -> None:
        self._timer.stop()
        self.error = (
            JOB_WRITER_CHANGED()
            if self._runner.failure_code == "writer_changed"
            else _readable_error(message)
        )
        self.lost_run_id = str(self.run.get("run_id") or "") or self.lost_run_id
        self.run = {}
        self.job.state = "finished"
        self.changed.emit()

    def pause_for_close(self, wait_seconds: float = 5.0) -> bool:
        """The window is closing (0.8.61): a run of this window's own service is asked to pause
        at its next safe boundary, and waited for at most ``wait_seconds``, so it ends before
        the window releases its writer lease (in memory only: no database I/O here). 0.8.62:
        closing the window does this for every run of its own services (``ui/close_policy``),
        and a run on the automation server follows the setting "When you close the window
        during a server job" (keep it running there, or pause it; ``FOLLOWED_RUNS``). True when
        nothing of this window still runs."""

        service, run_id = self._service, self.run.get("run_id")
        if isinstance(service, ServerRuns) or service is None or not isinstance(run_id, str):
            return True
        runs = service.operation_runs
        if not runs.pause_live(run_id):
            return True
        return bool(runs.wait_live(run_id, wait_seconds))

    def shutdown(self) -> None:
        self._timer.stop()
        self._runner.discard()


class OperationCall(QObject):
    """One short operation call off the GUI thread, here or on the automation server."""

    succeeded = Signal(str, object)
    failed = Signal(str, str)
    busy_changed = Signal(bool)

    def __init__(
        self,
        parent: QObject,
        factory: ServiceFactory,
        *,
        server_factory: ServerFactory = lambda: None,
        writes: bool = True,
    ) -> None:
        super().__init__(parent)
        self._factory = factory
        self._server_factory = server_factory
        self._writes = writes
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(lambda phase, message: self.failed.emit(phase, message))
        self._runner.busy_changed.connect(self.busy_changed)

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def call(self, operation: str, arguments: Mapping[str, Any] | None = None) -> bool:
        values = dict(arguments or {})
        factory, server_factory, writes = self._factory, self._server_factory, self._writes

        def work(_progress: Any) -> dict[str, Any]:
            local, server = _writer(factory, server_factory) if writes else (factory(), None)
            if (how := _STOPS.get(operation)) is not None:
                service = local if server is None else ServerRuns(local, server)
                return stop_run(service, str(values["run_id"]), how)
            if server is not None:
                return server.call(operation, values)
            return local.invoke(operation, values)

        return self._runner.start(operation, work)

    @Slot(str, object)
    def _done(self, phase: str, result: object) -> None:
        self.succeeded.emit(phase, result)

    def shutdown(self) -> None:
        self._runner.discard()


__all__ = [
    "WRITER_REQUIRED",
    "DesktopServerUnavailable",
    "OperationCall",
    "OperationRunJob",
]
