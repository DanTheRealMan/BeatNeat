"""Cooperative stop for a verified local client. Never send a process signal."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING

from beatneat.automation.writer_readiness import LocalDrain, WriterReadiness

if TYPE_CHECKING:
    from beatneat.automation.runs import OperationRunManager


class LocalStopController:
    """One server-side controller survives the menu closing and reopening."""

    def __init__(self, writer: WriterReadiness, runs: OperationRunManager) -> None:
        self._writer = writer
        self._runs = runs
        self._lock = Lock()
        self._current: LocalDrain | None = None
        self._requested: dict[str, int] = {}

    @property
    def cancellable(self) -> bool:
        request = self._current
        return request is not None and self._writer.may_cancel_local(request)

    def hold_for_session_end(self) -> Callable[[], None]:
        # A separate owner cannot cancel another person's stop, nor can the
        # menu reopen admission while Windows is waiting for the current file.
        hold = LocalStopController(self._writer, self._runs)
        try:
            hold.request(restart=False, pause=True, hold=True)
        except ValueError:
            return lambda: None

        def cancel() -> None:
            if hold.cancellable:
                hold.keep_running()

        return cancel

    def request(self, *, restart: bool, pause: bool, hold: bool = False) -> None:
        with self._lock:
            # Close admission first. Neither an empty queue nor a quiet gap between
            # two files is permission to exit while a pause is being recorded.
            armed = Event()
            request = LocalDrain(
                restart,
                lambda: not armed.is_set() or self._runs.live_run_count() > 0,
            )
            self._writer.request_drain(
                local=request,
                reason="Windows sign-out" if hold else "BeatNeat status",
                exit_when_drained=not hold,
            )
            self._current = request
            self._requested = {}
            try:
                if pause:
                    self._runs.stop_all_for_drain(requested=self._requested)
                else:
                    # 0.9.7: the background runs pause at their next chunk; the stop never
                    # waits for them (the next writer's look continues them).
                    self._runs.stop_all_for_drain(background_only=True)
            except Exception:
                self._writer.cancel_drain(local=request)
                self._current = None
                raise
            finally:
                armed.set()

    def keep_running(self) -> None:
        with self._lock:
            if self._current is None:
                raise ValueError("There is no stop to cancel here.")
            self._writer.cancel_drain(local=self._current)
            self._current = None
            requested, self._requested = self._requested, {}
            if requested:
                Thread(
                    target=self._continue, args=(requested,), daemon=True, name="cancel-local-stop"
                ).start()

    def _continue(self, requested: dict[str, int]) -> None:
        # A person may have pressed Pause meanwhile. Apply the normal segment, origin,
        # confirmation and access checks again at the database claim. A refused or slow
        # job stays paused and can be continued in the window.
        for run_id, segment in requested.items():
            if not self._writer.writes_accepted:
                return
            if not self._runs.wait_live(run_id, wait_seconds=60):
                continue
            if self._writer.writes_accepted:
                try:
                    self._runs.resume(
                        run_id, automatic=True, segment=segment, stop_reasons={"drain"}
                    )
                except (ValueError, RuntimeError):
                    continue
