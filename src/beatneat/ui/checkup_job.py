"""Run a Library check-up off the GUI thread and share its controls with Activity.

0.8.61: Pause, Continue and Cancel (no Stop). Pause pauses the run and keeps its checkpoint for
Continue, after a restart too; Cancel discards it; Check again on a paused check-up asks
Continue or Start over (``start_or_continue``).

0.9.9: one check-up at a time, whoever started it. A start first looks for one that runs or is
paused (this window's, the server's weekly one, another program's) and shows that one instead of
starting a second; ``follow`` does the same when Tools opens, so a deep check that was paused when
the window closed has its Continue on the page again. The quick check-up reads saved facts only: it
may run while a deep check is paused.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.application.deep_check_facts import UnfinishedCheckup, unfinished_checkups
from beatneat.automation.desktop_server import (
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.ui.action_availability import waits_for
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob

if TYPE_CHECKING:
    from beatneat.automation.checkup_operations import DeepCheckPlan
    from beatneat.automation.service import AutomationService

_ACTIVE = {"queued", "running"}
_FOLLOW = "follow"
# How often a run's progress is read; a deep check on the server goes on for hours.
_POLL_MS, _SLOW_POLL_MS = 400, 2_000
_LABEL = "Library check-up"
_WRITER_REQUIRED = "Check again when this window can write to the database."

type _Backend = AutomationService | DesktopServer


class _WriterUnavailable(RuntimeError):
    pass


def _read(service: _Backend, run_id: str) -> dict[str, Any]:
    if isinstance(service, DesktopServer):
        return service.get(run_id, items_limit=1)
    return service.get_operation_run(run_id, items_limit=1)


def _resumable(run: Mapping[str, Any]) -> bool:
    return bool((run.get("controls") or {}).get("resume"))


def _run(service: _Backend, action: Callable[[_Backend], dict[str, Any]]) -> dict[str, Any]:
    """``action`` in the backend's run manager, which rests again unless a run goes on in it."""

    if isinstance(service, DesktopServer):
        return action(service)
    service.operation_runs.background = True
    result = action(service)
    if result.get("status") not in _ACTIVE:
        service.operation_runs.stop()
    return result


class CheckupJob(QObject):
    changed = Signal()
    results_changed = Signal()
    start_refused = Signal(str)

    def __init__(
        self,
        parent: QObject,
        factory: Callable[[], AutomationService],
        *,
        server_factory: Callable[[], DesktopServer | None] = lambda: None,
    ) -> None:
        super().__init__(parent)
        self._factory = factory
        self._server_factory = server_factory
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finish)
        self._runner.failed.connect(self._fail)
        self._runner.busy_changed.connect(lambda _busy: self.changed.emit())
        # Looking for a check-up to follow holds no button back.
        self._follower = TaskRunner(self, asked=False)
        self._follower.succeeded.connect(self._followed)
        self._timer = QTimer(self)
        self._timer.setInterval(_POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._service: _Backend | None = None
        self.run: dict[str, Any] = {}
        self.error = ""
        self.job: WindowJob[QObject] = WindowJob(
            "library_checkup",
            label=_LABEL,
            unit="checks",
            controls=ITEM_LOOP,
            busy=lambda: self.active or self.can_continue,
            on_pause=self.pause,
            on_stop=self.pause,
            on_resume=self._resume_from_activity,
            on_continue=self.resume,
            continue_ready=lambda: self.can_continue,
            on_cancel=self.cancel,
        )
        # Start over: the paused check-up's Cancel was sent; a fresh one starts when it ends.
        self._start_after_cancel = False

    @property
    def active(self) -> bool:
        return self._runner.busy or self.run.get("status") in _ACTIVE

    @property
    def start_blocker(self) -> str:
        return waits_for("the Library check-up") if self.active else ""

    @property
    def command_pending(self) -> bool:
        return self._runner.busy

    @property
    def can_continue(self) -> bool:
        return _resumable(self.run)

    @property
    def deep(self) -> bool:
        """Whether the check-up shown is a deep check."""

        return (self.run.get("arguments") or {}).get("deep") is True

    def deep_plan(self) -> DeepCheckPlan:
        """What a deep check would read now. It only counts; call it off the window's thread."""

        from beatneat.automation.checkup_operations import plan_deep_checkup

        return plan_deep_checkup(self._factory())

    def start(
        self,
        checks: Sequence[str] | None = None,
        *,
        automatic: bool = False,
        deep_due: datetime | None = None,
        deep: bool = False,
    ) -> None:
        """Start the check-up, or show the one that runs or is paused. ``deep``: the deep check
        the person asked for now (0.9.9); ``deep_due``: the weekly one, while this window
        writes."""

        wants_deep = deep or deep_due is not None
        if self.active or (self.can_continue and (wants_deep or not self.deep)):
            return
        if not automatic:
            self.error = ""
            self.job.begin(None)

        arguments: dict[str, Any] = {} if checks is None else {"checks": list(checks)}
        if deep:
            arguments["deep"] = True

        def submit(service: _Backend) -> dict[str, Any]:
            if isinstance(service, DesktopServer):
                return service.submit("library.checkup.run", arguments)
            if deep_due is not None:
                from beatneat.automation.checkup_operations import start_desktop_deep_checkup

                return start_desktop_deep_checkup(service, deep_due)
            return service.submit_operation_run(
                "library.checkup.run", arguments, transport="desktop"
            )

        def one(service: _Backend, unfinished: Sequence[UnfinishedCheckup]) -> dict[str, Any]:
            for found in unfinished:
                if wants_deep != found.deep and (wants_deep or not found.active):
                    continue  # a quick check-up beside a paused deep one
                if automatic and not found.active:
                    continue
                run = _read(service, found.run_id)
                paused = _resumable(run) and (wants_deep or run.get("status") == "paused")
                if run.get("status") in _ACTIVE or paused:
                    return run
            return submit(service)

        self._task(one, automatic=automatic, requires_local_writer=deep_due is not None)

    def follow(self, unfinished: UnfinishedCheckup | None) -> None:
        """0.9.9: show the check-up that runs or is paused already (``unfinished``, as the saved
        runs have it), and read a paused one again, which may have gone on or ended elsewhere."""

        own = self.run.get("run_id")
        run_id = own if unfinished is None else unfinished.run_id
        if self.active or not isinstance(run_id, str):
            return
        if run_id == own and not self.can_continue:
            return  # this window saw it end

        def look(service: _Backend) -> dict[str, Any]:
            run = _read(service, run_id)
            known = run_id == own or run.get("status") in _ACTIVE or _resumable(run)
            return run if known else {}

        def work(_progress: Any) -> tuple[_Backend, dict[str, Any]]:
            service = self._backend(self._factory())
            return service, _run(service, look)

        self._follower.start(_FOLLOW, work)

    @Slot(str, object)
    def _followed(self, phase: str, result: object) -> None:
        # A check-up this window started meanwhile is the one to show.
        if not self.active:
            self._finish(phase, result)

    def _backend(self, local: AutomationService) -> _Backend:
        """Where check-ups run now: this window while it writes, else the server."""

        if local.derived_writes_allowed():
            return local
        remote = self._server_factory()
        if remote is None:
            raise _WriterUnavailable(_WRITER_REQUIRED)
        return remote

    def _task(
        self,
        start: Callable[[_Backend, Sequence[UnfinishedCheckup]], dict[str, Any]],
        *,
        requires_local_writer: bool = False,
        automatic: bool = False,
    ) -> bool:
        """``start`` gets the check-ups that did not end, read just before."""

        def work(_progress: Any) -> tuple[_Backend | None, dict[str, Any]]:
            local = self._factory()
            if automatic:
                from beatneat.application.library_checkup import checkup_due

                if not checkup_due(local.session_factory):
                    return None, {}
            if requires_local_writer and not local.derived_writes_allowed():
                raise _WriterUnavailable(_WRITER_REQUIRED)
            try:
                service = self._backend(local)
            except (DesktopServerUnavailable, _WriterUnavailable):
                if automatic:
                    return None, {}
                raise
            unfinished: tuple[UnfinishedCheckup, ...] = ()
            if (factory := getattr(local, "session_factory", None)) is not None:
                with factory() as session:
                    unfinished = unfinished_checkups(session)
            return service, _run(service, lambda backend: start(backend, unfinished))

        return self._runner.start("checkup", work)

    def _change(self, action: Callable[[_Backend, str], dict[str, Any]]) -> bool:
        run_id, service = self.run.get("run_id"), self._service
        if not isinstance(run_id, str):
            return False

        def work(_progress: Any) -> tuple[_Backend, dict[str, Any]]:
            backend = self._backend(self._factory()) if service is None else service
            return backend, _run(backend, lambda one: action(one, run_id))

        return self._runner.start("checkup", work)

    def _poll(self) -> None:
        self._change(_read)

    def pause(self) -> None:
        self._change(
            lambda service, run_id: (
                service.control(run_id, "pause")
                if isinstance(service, DesktopServer)
                else service.pause_operation_run(run_id)
            )
        )

    def stop(self) -> None:
        """0.8.61: Stop is Pause (the check-up keeps its checkpoint for Continue)."""

        self.pause()

    def cancel(self) -> None:
        """0.8.61: Cancel the check-up (the caller asked first): its checkpoint is discarded."""

        self._change(
            lambda service, run_id: (
                service.control(run_id, "cancel")
                if isinstance(service, DesktopServer)
                else service.cancel_operation_run(run_id)
            )
        )

    def start_or_continue(self, parent: Any) -> None:
        """0.8.61: Check again, asking first when the last check-up is paused: Continue from
        where it paused (the default) or Start over (the paused one is cancelled first)."""

        if reason := self.start_blocker:
            self.start_refused.emit(reason)
            return
        if not self.can_continue or self.deep:
            self.start()  # beside a paused deep check, which keeps its place
            return
        from beatneat.ui.job_choices import run_start_choice

        choice = run_start_choice(parent, _LABEL, self.run, unit=self.job.unit)
        if choice == "continue":
            self.resume()
        elif choice == "start_over":
            self._start_after_cancel = True
            self.cancel()

    def resume(self) -> bool:
        return self._change(
            lambda service, run_id: (
                service.resume(run_id, None)
                if isinstance(service, DesktopServer)
                else service.resume_operation_run(run_id)
            )
        )

    def _resume_from_activity(self) -> None:
        self.resume()

    @Slot(str, object)
    def _finish(self, phase: str, result: object) -> None:
        if not isinstance(result, tuple):
            return
        service, run = result
        if not run:
            self.changed.emit()
            return
        another = run.get("run_id") != self.run.get("run_id")
        self._service, self.run = service, run
        self.job.label = (
            f"{_LABEL} · {SERVER_MODE_LABEL}"
            if isinstance(self._service, DesktopServer)
            else _LABEL
        )
        self.job.unit = "items" if self.deep else "checks"
        state = run.get("status")
        progress = run.get("progress") or {}
        # The operation run owns the counted scope, including previously completed checks.
        total, done = progress.get("total"), progress.get("done") or 0
        if not self.job.progress.started or (another and phase == _FOLLOW):
            self.job.begin(total, done=done)
        else:
            self.job.advance(done, total)
        if state in _ACTIVE:
            self.job.progress.resume()
            self.job.state = "running"
            far = self.deep and isinstance(self._service, DesktopServer)
            self._timer.start(_SLOW_POLL_MS if far else _POLL_MS)
        else:
            self._timer.stop()
            if self.can_continue:
                self.job.progress.pause()
                self.job.state = "paused"
            else:
                self.job.state = "finished"
            if state == "failed":
                self.error = "Could not check the library. Use Check again to retry."
            if phase != _FOLLOW or not self.can_continue:
                self.results_changed.emit()
            if self._start_after_cancel and state == "cancelled":
                self._start_after_cancel = False
                self.changed.emit()
                self.start()
                return
        self.changed.emit()

    @Slot(str, str)
    def _fail(self, _phase: str, _message: str) -> None:
        self._timer.stop()
        self.error = (
            _message
            if _message == _WRITER_REQUIRED
            or _message.startswith(("The local background server", "The database writer changed"))
            else "Could not read the check-up run. Use Check again to retry."
        )
        if self.can_continue:
            self.job.state = "paused"  # it still waits for Continue
        else:
            self.run = {}
            self.job.state = "finished"
        self.changed.emit()

    def shutdown(self) -> None:
        self._timer.stop()
        self._runner.discard()
        self._follower.discard()
