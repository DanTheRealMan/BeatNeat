"""Follow one Saved Views export in the dialog and the window's job controls.

0.8.61: Pause, Continue and Cancel (no Stop). Cancel discards the export's progress; Export CSV
on a paused export asks Continue or Start over (``start(..., replace_paused=True)`` cancels the
paused run first).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from threading import Event, Thread
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.automation.saved_views_operations import SAVED_VIEW_EXPORT
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_jobs import ITEM_LOOP, JobControls, JobState, WindowJob

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.tool_server_service import ToolService

_ACTIVE = frozenset({"queued", "running"})
_RECOVERABLE = _ACTIVE | {"paused", "interrupted"}
_CONTROLLING: dict[str, JobState] = {"pause": "pausing", "cancel": "cancelling"}


class _ExportWindowJob(WindowJob[QObject]):
    def can_continue(self) -> bool:
        return self.continue_ready is not None and self.continue_ready()


class SavedViewExportJob(WindowController):
    changed = Signal()

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._updated)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(lambda _busy: self.changed.emit())
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self._poll)
        self._closed = Event()
        self._service: ToolService | None = None
        self._pending: str | None = None
        self.run: dict[str, Any] = {}
        self.message = ""
        self.job: WindowJob[QObject] = _ExportWindowJob(
            "saved_view_csv",
            label="Saved view CSV",
            unit="rows",
            controls=ITEM_LOOP,
            busy=lambda: self.active or self.can_continue,
            on_pause=self._pause,
            on_stop=self._pause,
            on_resume=self._resume,
            on_continue=lambda: self._control("resume"),
            continue_ready=lambda: self.can_continue,
            on_cancel=self._cancel,
        )
        window.register_tool_job(self.job)

    @property
    def active(self) -> bool:
        return self._runner.busy or self.run.get("status") in _ACTIVE

    @property
    def can_continue(self) -> bool:
        return bool((self.run.get("controls") or {}).get("resume"))

    def start(
        self,
        writer: Callable[[], ToolService],
        arguments: dict[str, Any],
        *,
        replace_paused: bool = False,
    ) -> None:
        """Export; ``replace_paused`` (Start over, 0.8.61): cancel the paused export first."""

        if self.active or (self.can_continue and not replace_paused):
            return
        paused = self.run.get("run_id") if self.can_continue else None
        self.message = ""
        self.job.begin(None)

        def submit(service: ToolService) -> dict[str, Any]:
            if isinstance(paused, str):
                service.cancel_operation_run(paused)
            return service.submit_operation_run(SAVED_VIEW_EXPORT, arguments, transport="desktop")

        self._task("submit", submit, writer=writer)

    def attach(self, writer: Callable[[], ToolService]) -> None:
        if self.run or self._runner.busy:
            return

        def discover(service: ToolService) -> dict[str, Any]:
            listed = service.list_operation_runs(operation=SAVED_VIEW_EXPORT, limit=20)
            active = next(
                (run for run in listed["runs"] if run.get("status") in _RECOVERABLE), None
            )
            return {} if active is None else service.get_operation_run(active["run_id"])

        self._task("attach", discover, writer=writer)

    def _task(
        self,
        label: str,
        action: Callable[[ToolService], dict[str, Any]],
        *,
        writer: Callable[[], ToolService] | None = None,
    ) -> bool:
        current, closed = self._service, self._closed

        def work(_progress: Any) -> tuple[ToolService, dict[str, Any]]:
            attached = writer() if writer is not None else current
            if attached is None:
                raise ValueError("The CSV export no longer has a writer.")
            local = not isinstance(attached, ToolServerService)
            if local:
                attached.operation_runs.background = True
            result = action(attached)
            if local and (closed.is_set() or result.get("status") not in _ACTIVE):
                if closed.is_set():
                    _pause_if_running(attached, result)
                attached.operation_runs.stop()
            return attached, result

        return self._runner.start(label, work)

    def _poll(self) -> None:
        run_id = self.run.get("run_id")
        if isinstance(run_id, str):
            self._task("poll", lambda service: service.get_operation_run(run_id))

    def _pause(self) -> None:
        self._control("pause")

    def _cancel(self) -> None:
        """0.8.61: Cancel (asked first by the controls): the export's progress is discarded."""

        self._control("cancel")

    def _resume(self) -> None:
        self._control("resume")

    def _control(self, name: str) -> bool:
        run_id = self.run.get("run_id")
        if not isinstance(run_id, str):
            return False
        if self._runner.busy:
            self._pending = name
            return True

        def action(service: ToolService) -> dict[str, Any]:
            if name == "pause":
                return service.pause_operation_run(run_id)
            if name == "cancel":
                return service.cancel_operation_run(run_id)
            return service.resume_operation_run(run_id)

        return self._task(name, action)

    @Slot(str, object)
    def _updated(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple):
            return
        self._service, run = result
        self.run = run
        status = run.get("status")
        controls = run.get("controls") or {}
        self.job.controls = JobControls(
            pause=True, stop=bool(controls.get("cancel")), continue_after_stop=True
        )
        progress = run.get("progress") or {}
        if status:
            done, total = int(progress.get("done") or 0), progress.get("total")
            if not self.job.progress.started:
                self.job.begin(total, done=done)
            else:
                self.job.advance(done, total)
        if status in _ACTIVE:
            control = run.get("control")
            self.job.state = _CONTROLLING.get(control, "running")
            if self.job.state == "running":
                self.job.progress.resume()
            self._timer.start()
        else:
            self._timer.stop()
            self.job.progress.pause()
            if self.can_continue:
                self.job.state = "paused"
            else:
                self.job.state = "finished" if status else "idle"
            if status == "completed":
                count = int((run.get("result") or {}).get("record_count") or 0)
                self.message = f"Exported {count:,} rows."
            elif status == "cancelled":
                self.message = "Export cancelled. The next export starts from the beginning."
            elif status == "failed":
                self.message = str((run.get("error") or {}).get("message") or "The export failed.")
        pending, self._pending = self._pending, None
        if pending is not None and controls.get(pending):
            self._control(pending)
        self.changed.emit()

    @Slot(str, str)
    def _failed(self, _phase: str, message: str) -> None:
        self._timer.stop()
        self._pending = None
        self.run = {}
        self.message = message
        self.job.state = "finished"
        self.changed.emit()

    def shutdown(self) -> None:
        self._closed.set()
        self._timer.stop()
        self._runner.discard()
        service, run = self._service, self.run
        if service is None or isinstance(service, ToolServerService):
            return

        def release() -> None:
            _pause_if_running(service, run)
            service.operation_runs.stop()

        Thread(target=release, name="saved-view-export-close", daemon=True).start()


def _pause_if_running(service: ToolService, run: dict[str, Any]) -> None:
    run_id = run.get("run_id")
    if isinstance(run_id, str) and run.get("status") in _ACTIVE:
        with suppress(RuntimeError, ValueError):
            service.pause_operation_run(run_id)
