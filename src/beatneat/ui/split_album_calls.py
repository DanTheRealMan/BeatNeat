"""What the page that splits an album asks BeatNeat, beside the window's thread (0.9.13).

:class:`RunFollower` starts one run, looks at it until it is over and sends its Cancel. The run
goes on by itself when an answer gets lost: the page looks again and never starts it twice.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from beatneat.messages import current_catalog, using_catalog
from beatneat.ui.measuring_page import writer
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.tool_server_service import (
    FROM_DATABASE,
    ToolService,
    look_at_run,
    start_run,
    stop_run,
)

type Document = dict[str, Any]

FIND: Final = "library.split_album.find"
PREVIEW: Final = "library.split_album.preview"
EXECUTE: Final = "library.split_album.execute"
UNDO: Final = "library.split_album.undo"

_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
_POLL_MS: Final = 500
_RETRY_MS: Final = 5_000


class ServiceCalls:
    """One service for all calls of the page. After an answer that only the database gave, the
    next call looks for the program that writes now."""

    def __init__(self, factory: Callable[[], ToolService]) -> None:
        self._factory = factory
        self._service: ToolService | None = None

    def work(
        self, action: Callable[[ToolService], Document]
    ) -> Callable[[Progress], tuple[ToolService, Document]]:
        service, factory, catalog = self._service, self._factory, current_catalog()

        def run(_progress: Progress) -> tuple[ToolService, Document]:
            active = service or factory()
            with using_catalog(catalog):
                return active, action(active)

        return run

    def answer(self, outcome: object) -> Document:
        """The answer of a call that ``work`` made; keeps its service for the next one."""

        if not isinstance(outcome, tuple):
            return {}
        self._service, document = outcome
        if document.get(FROM_DATABASE):
            self._service = None
        return dict(document)


class RunFollower(QObject):
    """One run of the page at a time."""

    # A look at the run that goes on, and the run at its end.
    moved = Signal(object)
    ended = Signal(str, object)
    # It never started, and why.
    refused = Signal(str, str)

    def __init__(self, owner: QObject, calls: ServiceCalls) -> None:
        super().__init__(owner)
        self._calls = calls
        self.kind = ""
        self.run: Document = {}
        self._cancel = self._cancel_sent = self._closed = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._answered)
        self._runner.failed.connect(self._unanswered)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._look)

    @property
    def busy(self) -> bool:
        return bool(self.kind)

    @property
    def cancelling(self) -> bool:
        return self.busy and self._cancel

    def start(self, operation: str, arguments: Mapping[str, Any]) -> bool:
        if self.busy or self._closed:
            return False
        self.kind, self.run = operation, {}
        self._cancel = self._cancel_sent = False
        values = dict(arguments)
        return self._runner.start(
            "start",
            self._calls.work(lambda service: start_run(writer(service), operation, values)),
        )

    def cancel(self) -> None:
        """End the run at its next safe point. While its start is on the way, right after that."""

        self._cancel = self.busy
        if self._cancel and not self._runner.busy:
            self._look()

    @Slot()
    def _look(self) -> None:
        run_id = self.run.get("run_id")
        if self._closed or self._runner.busy or not isinstance(run_id, str):
            return
        self._timer.stop()
        if self._cancel and not self._cancel_sent:
            self._runner.start(
                "cancel", self._calls.work(lambda service: stop_run(service, run_id, "cancel"))
            )
        else:
            self._runner.start(
                "look", self._calls.work(lambda service: look_at_run(service, run_id))
            )

    @Slot(str, object)
    def _answered(self, phase: str, outcome: object) -> None:
        if self._closed:
            return
        run = self._calls.answer(outcome)
        self._cancel_sent = self._cancel_sent or phase == "cancel"
        self.run = run
        if run.get("status") in _ACTIVE:
            self.moved.emit(run)
            if self._cancel and not self._cancel_sent:
                self._look()
            else:
                self._timer.start(_POLL_MS)
            return
        kind, self.kind = self.kind, ""
        self.ended.emit(kind, run)

    @Slot(str, str)
    def _unanswered(self, phase: str, message: str) -> None:
        if self._closed:
            return
        if phase == "start":
            kind, self.kind = self.kind, ""
            self.refused.emit(kind, message)
            return
        # The run goes on by itself: ask again soon.
        self._timer.start(_RETRY_MS)

    def close(self) -> None:
        """The window closes. The run keeps its place."""

        self._closed = True
        self._timer.stop()
        self._runner.close()


def run_error(run: Mapping[str, Any]) -> str:
    return str((run.get("error") or {}).get("message") or "")


__all__ = [
    "EXECUTE",
    "FIND",
    "PREVIEW",
    "UNDO",
    "Document",
    "RunFollower",
    "ServiceCalls",
    "run_error",
]
