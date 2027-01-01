"""Show and control the durable run for one confirmed duplicate removal pattern.

0.8.61: Pause, Continue and Cancel (no Stop). Pause pauses the run between groups and keeps
what is left for Continue; Cancel (asked first by the shared controls) discards the run's
progress: no more copies are removed, and the copies already removed stay removed, with Restore.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtWidgets import QWidget

from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import display_writer_reason, read_only_reason
from beatneat.ui.job_controls import JobControlBar, tool_job
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_server_service import continue_run, start_run, stop_run
from beatneat.ui.window_jobs import JobControls

# A removal writes files: Cancel's question says that the copies already removed stay, with
# their Undo (Restore).
_RUNNING = JobControls(pause=True, stop=True, continue_after_stop=True, writes_files=True)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_OPERATION = "library.duplicates.remove.batches.execute"
_ACTIVE = frozenset({"queued", "running", "pausing", "cancelling"})


def _display_failure(phase: str, message: str) -> str:
    """The worker may pass through a custom or version refusal verbatim."""
    if phase not in ("start", "resume_operation_run"):
        return message
    notice = msg.DUP_WRITER_REMOVE if phase == "start" else msg.DUP_WRITER_RESUME
    if message == notice.text.format(holder=msg.DUP_WRITER_SERVER.text):
        return notice(holder=msg.DUP_WRITER_SERVER())
    return display_writer_reason(message)


class DuplicateRemovalJob(QObject):
    changed = Signal()
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        owner: QWidget,
        factory: Callable[[], AutomationService],
        *,
        anchor: QWidget,
        window: QObject | None,
        read_only_hint: Callable[[str], str] = read_only_reason,
        allow_resume: Callable[[Mapping[str, Any]], bool] = lambda _run: True,
    ) -> None:
        super().__init__(owner)
        self._factory = factory
        self._read_only_hint = read_only_hint
        self._allow_resume = allow_resume
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._done)
        self._runner.failed.connect(self._failed)
        self._timer = QTimer(self)
        self._timer.setInterval(400)
        self._timer.timeout.connect(lambda: self._change("get_operation_run"))
        self._service: AutomationService | None = None
        self._next_control: str | None = None
        self.run: Mapping[str, Any] = {}
        self.job = tool_job(
            owner,
            "duplicate_pattern_removal",
            msg.DUP_JOBS_REMOVE(),
            busy=lambda: self.active or self.run.get("status") == "paused",
            controls=_RUNNING,
            window=window,
            anchor=anchor,
            on_stop=self.pause,
        )
        self.job.on_cancel = self.cancel
        self.job.on_pause = self.pause
        self.job.on_resume = self._resume_from_paused
        self.job.on_continue = self.resume
        self.job.on_state = self._requested_state
        self.job.continue_ready = lambda: self.can_continue

    def _requested_state(self, state: str) -> None:
        # WindowJob accepts a pause immediately. Only the service response in _done
        # confirms this writer reached a boundary, including during Windows sign-out.
        if state == "paused" and self.active:
            self.job.state = "pausing"

    @property
    def active(self) -> bool:
        return (self._runner.busy and self._runner.phase != "restore") or self.run.get(
            "status"
        ) in _ACTIVE

    @property
    def can_continue(self) -> bool:
        return bool((self.run.get("controls") or {}).get("resume"))

    def start(self, batches: list[dict[str, Any]], confirmation_id: str) -> bool:
        if self._runner.busy or self.active or self.can_continue:
            return False
        self.run = {}
        self.job.begin(None)

        def submit(service: AutomationService) -> dict[str, Any]:
            if not service.derived_writes_allowed():
                raise ValueError(self._read_only_hint("remove copies"))
            return start_run(
                service, _OPERATION, {"batches": batches, "confirmation_id": confirmation_id}
            )

        return self._task("start", submit)

    def load_pending(self) -> None:
        if self._runner.busy or self.run:
            return

        def find(service: AutomationService) -> dict[str, Any]:
            listing = service.list_operation_runs(status="paused", operation=_OPERATION, limit=25)
            for item in listing["runs"]:
                if item.get("transport") == "desktop" and (item.get("controls") or {}).get(
                    "resume"
                ):
                    return service.get_operation_run(item["run_id"], items_limit=0)
            return {}

        self._task("restore", find)

    def resume(self) -> bool:
        return self.can_continue and self._change("resume_operation_run")

    def pause(self) -> None:
        self._change("pause_operation_run")

    def stop(self) -> None:
        """0.8.61: Stop is Pause (the run keeps what is left for Continue)."""

        self.pause()

    def cancel(self) -> None:
        """0.8.61: Cancel the run (the caller asked first): its progress is discarded."""

        self._change("cancel_operation_run")

    def _resume_from_paused(self) -> None:
        if self.active and not self.can_continue:
            self._next_control = "resume_operation_run"
        else:
            self.resume()

    def _task(self, phase: str, action: Callable[[AutomationService], dict[str, Any]]) -> bool:
        current = self._service

        def work(_progress: Any) -> tuple[AutomationService, dict[str, Any]]:
            service = current or self._factory()
            service.operation_runs.background = True
            document = action(service)
            if document.get("status") not in _ACTIVE:
                service.operation_runs.stop()
            return service, document

        return self._runner.start(phase, work)

    def _change(self, command: str) -> bool:
        if self._runner.busy:
            if command != "get_operation_run":
                self._next_control = command
            return False
        run_id = self.run.get("run_id")
        if not isinstance(run_id, str):
            return False
        if command == "get_operation_run":
            return self._task(
                command, lambda service: service.get_operation_run(run_id, items_limit=0)
            )
        if command == "resume_operation_run" and not self._allow_resume(self.run):
            return False

        def change(service: AutomationService) -> dict[str, Any]:
            if command == "resume_operation_run":
                if not service.derived_writes_allowed():
                    raise ValueError(self._read_only_hint("resume removing copies"))
                return continue_run(service, run_id)
            return stop_run(
                service, run_id, "pause" if command == "pause_operation_run" else "cancel"
            )

        return self._task(command, change)

    @Slot(str, object)
    def _done(self, _phase: str, result: object) -> None:
        if not isinstance(result, tuple):
            return
        self._service, self.run = result
        if not self.run:
            return
        state = self.run.get("status")
        control = self.run.get("control")
        progress = self.run.get("progress") or {}
        done, total = int(progress.get("done") or 0), progress.get("total")
        if self.job.progress.started:
            self.job.advance(done, total)
        else:
            self.job.begin(total, done=done)
        if state in _ACTIVE:
            self.job.controls = _RUNNING
            self.job.progress.resume()
            if control == "pause":
                self.job.state = "pausing"
            elif control == "cancel":
                self.job.state = "cancelling"
            else:
                self.job.state = "running"
            self._timer.start()
        else:
            self._timer.stop()
            self.job.progress.pause()
            # 0.8.61: a paused removal can still be cancelled (its progress discarded).
            cancel = bool((self.run.get("controls") or {}).get("cancel"))
            self.job.controls = JobControls(
                pause=True, stop=cancel, continue_after_stop=True, writes_files=True
            )
            self.job.state = "paused" if self.can_continue else "finished"
        self._refresh_bar()
        self.changed.emit()
        following = self._next_control
        if following is not None:
            resume = following == "resume_operation_run"
            if self.can_continue if resume else state in _ACTIVE:
                self._next_control = None
                self._change(following)
            elif state not in _ACTIVE:
                self._next_control = None
        if state not in _ACTIVE and not self.can_continue:
            if state == "failed":
                self.failed.emit(
                    str((self.run.get("error") or {}).get("message") or msg.DUP_WRITER_FAILED())
                )
            else:
                self.finished.emit(self.run.get("result") or {})

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase == "restore":
            return
        if phase == "start":
            self._next_control = None
            self.job.state = "finished"
        elif self.can_continue:
            self.job.state = "paused"
        self._refresh_bar()
        self.changed.emit()
        self.failed.emit(_display_failure(phase, message))

    def _refresh_bar(self) -> None:
        bar = self.job.bar
        if isinstance(bar, JobControlBar):
            bar.refresh()

    def shutdown(self) -> None:
        self._timer.stop()
        self._runner.discard()
