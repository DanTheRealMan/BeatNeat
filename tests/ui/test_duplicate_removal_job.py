"""The desktop's pattern controls act on the same durable run."""

from threading import get_ident
from types import SimpleNamespace
from typing import Any

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from beatneat.ui.duplicate_removal_job import DuplicateRemovalJob

OPERATION = "library.duplicates.remove.batches.execute"


class _Service:
    def __init__(self) -> None:
        self.operation_runs = SimpleNamespace(background=False, stop=lambda: None)
        self.status = "running"
        self.reason = None
        self.calls: list[str] = []
        self.gui_thread = get_ident()

    def derived_writes_allowed(self) -> bool:
        return True

    def _document(self) -> dict[str, Any]:
        assert get_ident() != self.gui_thread
        return {
            "run_id": "one-run",
            "transport": "desktop",
            "status": self.status,
            "stop_reason": self.reason,
            "controls": {
                "resume": self.status == "paused",
                "cancel": self.status in {"running", "paused"},
            },
            "progress": {"done": 2, "total": 6},
            "result": {"files_removed": 2},
        }

    def submit_operation_run(
        self, name: str, arguments: dict[str, Any], *, transport: str
    ) -> dict[str, Any]:
        assert (name, arguments, transport) == (
            OPERATION,
            {"batches": [{}], "confirmation_id": "ok"},
            "desktop",
        )
        self.calls.append("submit")
        return self._document()

    def list_operation_runs(self, **filters: Any) -> dict[str, Any]:
        assert filters["status"] == "paused" and filters["operation"] == OPERATION
        self.calls.append("list")
        return {"runs": [self._document()]}

    def get_operation_run(self, run_id: str, *, items_limit: int) -> dict[str, Any]:
        assert run_id == "one-run" and items_limit == 0
        return self._document()

    def pause_operation_run(self, run_id: str) -> dict[str, Any]:
        assert run_id == "one-run"
        self.calls.append("pause")
        self.status = "paused"
        return self._document()

    def resume_operation_run(self, run_id: str) -> dict[str, Any]:
        assert run_id == "one-run"
        self.calls.append("continue")
        self.status = "running"
        self.reason = None
        return self._document()

    def cancel_operation_run(self, run_id: str) -> dict[str, Any]:
        assert run_id == "one-run"
        self.calls.append("cancel")
        self.status = "cancelled"
        self.reason = "cancelled"
        return self._document()


def _new_job(qtbot: Any, service: _Service) -> tuple[QWidget, DuplicateRemovalJob]:
    widget = QWidget()
    qtbot.addWidget(widget)
    layout = QVBoxLayout(widget)
    status = QLabel(widget)
    layout.addWidget(status)
    return widget, DuplicateRemovalJob(widget, lambda: service, anchor=status, window=None)


def test_pause_and_continue_use_one_pattern_run_after_reopen(qtbot: Any) -> None:
    service = _Service()
    _window, active = _new_job(qtbot, service)
    assert active.start([{}], "ok")
    qtbot.waitUntil(lambda: active.job.can_pause() and bool(active.run))
    assert active.job.controls.writes_files
    assert active.job.pause()
    qtbot.waitUntil(lambda: active.can_continue and active.job.state == "paused")
    assert active.job.continue_()
    qtbot.waitUntil(lambda: active.job.can_pause() and active.run.get("status") == "running")
    # 0.8.61: the old Stop is Pause; the run keeps what is left for Continue.
    assert active.job.pause()
    qtbot.waitUntil(lambda: active.can_continue and active.job.state == "paused")
    assert not active.active and active.job.progress.done == 2
    active.shutdown()

    _reopened_window, reopened = _new_job(qtbot, service)
    reopened.load_pending()
    qtbot.waitUntil(lambda: reopened.job.can_continue() and reopened.job.state == "paused")
    assert reopened.job.progress.done == 2
    assert not reopened.start([{}], "another")
    assert reopened.job.continue_()
    qtbot.waitUntil(lambda: reopened.run.get("status") == "running")
    assert service.calls == ["submit", "pause", "continue", "pause", "list", "continue"]
    reopened.shutdown()


def test_cancel_discards_the_paused_removal_and_the_next_start_begins_fresh(qtbot: Any) -> None:
    service = _Service()
    _window, job = _new_job(qtbot, service)
    assert job.start([{}], "ok")
    qtbot.waitUntil(lambda: job.job.can_pause() and bool(job.run))
    assert job.job.pause()
    qtbot.waitUntil(lambda: job.can_continue and job.job.state == "paused")
    assert job.job.can_cancel()
    assert job.job.cancel()
    qtbot.waitUntil(lambda: job.run.get("status") == "cancelled")
    assert not job.can_continue and not job.job.can_continue()
    assert service.calls[-1] == "cancel"
    service.status = "running"
    assert job.start([{}], "ok")
    qtbot.waitUntil(lambda: job.run.get("status") == "running")
    assert service.calls[-1] == "submit"
    job.shutdown()


def test_sign_out_waits_for_the_removal_to_confirm_its_pause(qtbot: Any) -> None:
    from threading import Event

    from beatneat.application.session_end import END, QUERY, SessionEnd
    from beatneat.ui.session_end import DesktopPause

    release = Event()

    class Writing(_Service):
        def pause_operation_run(self, run_id: str) -> dict[str, Any]:
            # The current file is still being written when the request arrives.
            assert release.wait(5)
            return super().pause_operation_run(run_id)

    service = Writing()
    _window, active = _new_job(qtbot, service)
    pause = DesktopPause(SimpleNamespace(controller_jobs=list, tool_jobs=lambda: [active.job]))
    reasons = []
    hook = SessionEnd(pause.pause, pause.writing, reason=lambda _, text: reasons.append(text))
    try:
        assert active.start([{}], "ok")
        qtbot.waitUntil(lambda: active.job.can_pause() and bool(active.run))
        assert hook.message(12, QUERY, 0, 0) == 1
        assert pause.writing() == 1
        assert reasons == ["Finishing 1 file"]
        release.set()
        qtbot.waitUntil(lambda: active.can_continue and pause.writing() == 0)
        assert hook.message(12, END, 1, 0) == 0
        assert reasons == ["Finishing 1 file", None]
    finally:
        release.set()
        active.shutdown()
