"""Pause, Continue and Cancel for the runs Home lists (0.8.59, Home's Running and next).

0.8.61 (Start, Pause, Continue and Cancel; no Stop).

Home lists every operation run that has started and not finished: the automation server's runs,
and paused or interrupted runs of any kind (a run paused in a window that was closed since, or one
whose program ended). Their controls use the existing run operations only, the way the Tools
pages and the accuracy report do (``ui/operation_run_job``): this window's automation service when
it holds the database writer, else the automation server that holds it. Nothing here writes
anything else.

* **Pause** is ``operations.runs.pause`` (``OperationCall``): the run holds at its next safe
  point and keeps its progress. **Cancel** (asked first, by Home) is ``operations.runs.cancel``:
  the run ends at its next safe point (a paused run at once) and its progress is discarded.
* **Continue** is ``operations.runs.resume`` without new arguments
  (``OperationRunJob.continue_run``), followed to its end like a run the window started: it
  joins the window's jobs, so Home and the
  activity strip show it with its own Pause, Continue and Cancel, and a run continued here keeps
  its executor until it ends.

``window_job_run_id`` names the run a window job follows, so a run already shown by its window
is not listed twice.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot

from beatneat.db.operation_run_repository import RunCard


def window_job_run_id(job: Any) -> str | None:
    """The run a window job follows: an ``OperationRunJob``'s, the check-up's, a duplicate
    removal's or a tool page's (each keeps the run's document in ``run`` or ``_run``)."""

    owners = (
        job,
        getattr(getattr(job, "on_continue", None), "__self__", None),
        getattr(getattr(job, "on_pause", None), "__self__", None),
        getattr(getattr(job, "on_stop", None), "__self__", None),
    )
    for owner in owners:
        if owner is None:
            continue
        for name in ("run", "_run"):
            run = getattr(owner, name, None)
            if isinstance(run, Mapping):
                run_id = run.get("run_id")
                if isinstance(run_id, str) and run_id:
                    return run_id
    return None


def window_job_operation(job: Any) -> str:
    """The operation of the run a window job follows ("" when it follows none)."""

    owner = getattr(getattr(job, "on_continue", None), "__self__", None)
    operation = getattr(owner, "operation", "")
    return operation if isinstance(operation, str) else ""


class HomeRunControls(QObject):
    """The controls of the runs Home lists (see the module)."""

    # A control was sent (or a continued run moved on): read the runs again.
    changed = Signal()
    # (run_id, message): a control could not be sent.
    failed = Signal(str, str)

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self._window = window
        self._call: Any = None
        self._pending: str = ""
        self._followers: dict[str, Any] = {}

    def _server(self) -> Any:
        return self._window.writer_lease_controller.connect_tool_server()

    def _operation_call(self) -> Any:
        if self._call is None:
            from beatneat.ui.operation_run_job import OperationCall

            self._call = OperationCall(
                self, self._window._create_ui_automation_service, server_factory=self._server
            )
            self._call.succeeded.connect(self._sent)
            self._call.failed.connect(self._refused)
        return self._call

    @property
    def busy(self) -> bool:
        return self._call is not None and bool(self._call.busy)

    def followers(self) -> tuple[Any, ...]:
        return tuple(self._followers.values())

    def is_follower(self, job: Any) -> bool:
        return any(follower.job is job for follower in self._followers.values())

    def owned_run_ids(self) -> frozenset[str]:
        """The runs a continued run's job shows already (the run it continued, too: an
        interrupted run continues as a new one)."""

        owned: set[str] = set()
        for run_id, follower in self._followers.items():
            if follower.active or follower.can_continue:
                owned.add(run_id)
                current = follower.run.get("run_id")
                if isinstance(current, str):
                    owned.add(current)
        return frozenset(owned)

    def pause(self, run_id: str) -> bool:
        return self._send("operations.runs.pause", run_id)

    def stop(self, run_id: str) -> bool:
        """0.8.61: Stop is Pause."""

        return self.pause(run_id)

    def cancel(self, run_id: str) -> bool:
        """0.8.61: Cancel the run (the caller asked first): it discards its progress."""

        return self._send("operations.runs.cancel", run_id)

    def _send(self, operation: str, run_id: str) -> bool:
        follower = self._followers.get(run_id)
        if follower is not None and follower.active:
            (follower.pause if operation.endswith("pause") else follower.cancel)()
            return True
        call = self._operation_call()
        if call.busy:
            self.failed.emit(run_id, "Wait for the last request to finish, then try again.")
            return False
        self._pending = run_id
        return bool(call.call(operation, {"run_id": run_id}))

    def continue_(self, card: RunCard) -> bool:
        """Continue a paused or interrupted run and follow it (see the module)."""

        # The preview's result is the only chance to inspect its paths and choose copies.
        # Give the dialog the original run instead of dropping its result on completion.
        if card.operation in {"library.rename.batch.preview", "library.rename.batch.execute"}:
            return bool(card.can_continue and self._window.library_page.show_whole_rename(card))

        follower = self._followers.get(card.run_id)
        if follower is None:
            from beatneat.ui.operation_run_job import OperationRunJob

            follower = OperationRunJob(
                self,
                self._window._create_ui_automation_service,
                card.operation,
                key=f"continued_{card.run_id[:8]}",
                label=card.name or "A job",
                unit=card.unit or "items",
                server_factory=self._server,
                poll_milliseconds=1_000,
            )
            follower.changed.connect(self.changed)
            follower.finished.connect(lambda _run, run_id=card.run_id: self._ended(run_id))
            register = getattr(self._window, "register_tool_job", None)
            if callable(register):
                register(follower.job)
            self._followers[card.run_id] = follower
        if follower.active:
            return False
        started = bool(follower.continue_run(card.run_id))
        if started:
            self.changed.emit()
        return started

    def _ended(self, run_id: str) -> None:
        follower = self._followers.get(run_id)
        if follower is not None and follower.error:
            self.failed.emit(run_id, follower.error)
        self.changed.emit()

    @Slot(str, object)
    def _sent(self, _phase: str, _result: object) -> None:
        self._pending = ""
        self.changed.emit()

    @Slot(str, str)
    def _refused(self, _phase: str, message: str) -> None:
        run_id, self._pending = self._pending, ""
        text = message.strip().splitlines()[0][:300] if message.strip() else ""
        self.failed.emit(run_id, text or "The request could not be sent. Try again.")
        self.changed.emit()

    def shutdown(self) -> None:
        if self._call is not None:
            self._call.shutdown()
        for follower in self._followers.values():
            follower.shutdown()


__all__ = ["HomeRunControls", "window_job_operation", "window_job_run_id"]
