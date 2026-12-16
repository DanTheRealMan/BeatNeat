"""Run a Library check-up off the GUI thread and share its controls with Activity.

0.8.61: Pause, Continue and Cancel (no Stop). Pause pauses the run and keeps its checkpoint for
Continue, after a restart too; Cancel discards it; Check again on a paused check-up asks
Continue or Start over (``start_or_continue``).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.automation.desktop_server import (
    SERVER_MODE_LABEL,
    DesktopServer,
    DesktopServerUnavailable,
)
from beatneat.ui.action_availability import waits_for
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_ACTIVE = {"queued", "running"}
_LABEL = "Library check-up"
_WRITER_REQUIRED = "Check again when this window can write to the database."

type _Backend = AutomationService | DesktopServer


class _WriterUnavailable(RuntimeError):
    pass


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
        self._timer = QTimer(self)
        self._timer.setInterval(400)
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
        return bool((self.run.get("controls") or {}).get("resume"))

    def start(
        self,
        checks: Sequence[str] | None = None,
        *,
        automatic: bool = False,
        deep_due: datetime | None = None,
    ) -> None:
        if self.active or self.can_continue:
            return
        if not automatic:
            self.error = ""
            self.job.begin(None)

        arguments: dict[str, Any] = {} if checks is None else {"checks": list(checks)}

        def submit(service: _Backend) -> dict[str, Any]:
            if isinstance(service, DesktopServer):
                return service.submit("library.checkup.run", arguments)
            if deep_due is not None:
                from beatneat.automation.checkup_operations import start_desktop_deep_checkup

                return start_desktop_deep_checkup(service, deep_due)
            return service.submit_operation_run(
                "library.checkup.run", arguments, transport="desktop"
            )

        self._task(
            submit, starting=True, automatic=automatic, requires_local_writer=deep_due is not None
        )

    def _task(
        self,
        action: Callable[[_Backend], dict[str, Any]],
        *,
        starting: bool = False,
        requires_local_writer: bool = False,
        automatic: bool = False,
    ) -> bool:
        current, factory, server_factory = self._service, self._factory, self._server_factory

        def work(_progress: Any) -> tuple[_Backend, dict[str, Any]]:
            if starting or current is None:
                local = factory()
                if automatic:
                    from beatneat.application.library_checkup import checkup_due

                    if not checkup_due(local.session_factory):
                        return local, {}
                service: _Backend = local
                if not local.derived_writes_allowed():
                    if requires_local_writer:
                        raise _WriterUnavailable(_WRITER_REQUIRED)
                    try:
                        remote = server_factory()
                    except DesktopServerUnavailable:
                        if automatic:
                            return local, {}
                        raise
                    if remote is None:
                        if automatic:
                            return local, {}
                        raise _WriterUnavailable(_WRITER_REQUIRED)
                    service = remote
            else:
                service = current
            if not isinstance(service, DesktopServer):
                service.operation_runs.background = True
            result = action(service)
            if not isinstance(service, DesktopServer) and result.get("status") not in _ACTIVE:
                service.operation_runs.stop()
            return service, result

        return self._runner.start("checkup", work)

    def _change(self, action: Callable[[_Backend, str], dict[str, Any]]) -> bool:
        run_id = self.run.get("run_id")
        if not isinstance(run_id, str):
            return False
        return self._task(lambda service: action(service, run_id))

    def _poll(self) -> None:
        self._change(
            lambda service, run_id: (
                service.get(run_id, items_limit=1)
                if isinstance(service, DesktopServer)
                else service.get_operation_run(run_id, items_limit=1)
            )
        )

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
        if not self.can_continue:
            self.start()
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
    def _finish(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple):
            return
        self._service, run = result
        if not run:
            self.changed.emit()
            return
        self.run = run
        self.job.label = (
            f"{_LABEL} · {SERVER_MODE_LABEL}"
            if isinstance(self._service, DesktopServer)
            else _LABEL
        )
        self.job.unit = "items" if (run.get("arguments") or {}).get("deep") is True else "checks"
        state = run.get("status")
        progress = run.get("progress") or {}
        # The operation run owns the counted scope, including previously completed checks.
        total, done = progress.get("total"), progress.get("done") or 0
        if not self.job.progress.started:
            self.job.begin(total, done=done)
        else:
            self.job.advance(done, total)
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
            if state == "failed":
                self.error = "Could not check the library. Use Check again to retry."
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
            or _message.startswith(("The local automation server", "The database writer changed"))
            else "Could not read the check-up run. Use Check again to retry."
        )
        self.run = {}
        self.job.state = "finished"
        self.changed.emit()

    def shutdown(self) -> None:
        self._timer.stop()
        self._runner.discard()
