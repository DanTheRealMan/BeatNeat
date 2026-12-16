"""Ctrl+C while approvals are given back, each scenario in a process of its own (0.8.63).

``test_v0863_rolled_back_approval_failures`` runs these one at a time, each in a child pytest: a
Ctrl+C that reached the test process would end its worker. pytest does not collect this file by its
name.
"""

from __future__ import annotations

import _thread
import os
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.sqlite_lock_support import LockHolder
from tests.unit.automation.test_v0863_rolled_back_approval_guards import (
    _execute,
    _flip,
    _given,
    _stranded,
    _undo_takes_back,
)
from tests.unit.automation.test_v0863_rolled_back_approvals import PREVIEW

import beatneat.automation.rolled_back_approval_operations as operations


@pytest.fixture(autouse=True)
def ctrl_c() -> Iterator[None]:
    """The command line's Ctrl+C: Python's own handler, on the main thread."""

    assert threading.current_thread() is threading.main_thread()
    former = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
        signal.signal(signal.SIGINT, former)


def _press_from_another_thread() -> None:
    if os.name == "nt":
        _thread.interrupt_main()
    else:
        os.kill(os.getpid(), signal.SIGINT)  # the terminal's own signal, to the whole process


def test_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """While another process holds the write lock: the wait (20 s) ends at once."""

    monkeypatch.setattr("beatneat.db.engine._SQLITE_BUSY_TIMEOUT_MILLISECONDS", 20_000)
    service, selections = _stranded(tmp_path, "ctrl-c-wait", monkeypatch, count=4)
    first, *rest = (item["path"] for item in selections[:3])
    with closing(service), LockHolder(service.engine.url.database) as other:
        preview = service.invoke(PREVIEW, {})
        pressed: list[float] = []

        def press() -> None:
            pressed.append(time.monotonic())
            _press_from_another_thread()

        def progress(done: int, _total: int, _message: str) -> None:
            if done == 1:
                other.take()
                threading.Timer(0.5, press).start()

        result = _execute(service, preview, progress=progress)
        assert len(pressed) == 1 and time.monotonic() - pressed[0] < 8
        other.release()
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (path, "cancelled") for path in rest
        ]
        _undo_takes_back(service, result, [first])


@pytest.mark.parametrize("presses", [1, 2])
def test_in_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, presses: int) -> None:
    service, selections = _stranded(tmp_path, "ctrl-c", monkeypatch, count=5)
    first, second, *rest = (item["path"] for item in selections[:4])
    with closing(service):
        preview = service.invoke(PREVIEW, {})

        def progress(done: int, total: int, _message: str) -> None:
            if done in {1, total}:
                for _press in range(presses):
                    signal.raise_signal(signal.SIGINT)

        result = _execute(service, preview, progress=progress)
        # The file it was pressed in is finished or left out whole; none after it is tried.
        assert _given(result) in ([first], [first, second]) and result["status"] == "partial"
        assert {item["reason"] for item in result["left_out"]} == {"cancelled"}
        assert [item["path"] for item in result["left_out"]][-2:] == rest
        _undo_takes_back(service, result, _given(result))


def test_between_two_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Pressed while the run notes that the second file changed, and again for the next ones."""

    service, selections = _stranded(tmp_path, "ctrl-c-between", monkeypatch, count=5)
    first, second, *rest = (item["path"] for item in selections[:4])
    with closing(service):
        preview = service.invoke(PREVIEW, {})
        real = operations._Classified.leave

        def leave(self: Any, *args: Any, **kwargs: Any) -> None:
            real(self, *args, **kwargs)
            signal.raise_signal(signal.SIGINT)

        def progress(done: int, _total: int, _message: str) -> None:
            if done == 1:
                _flip(Path(second))

        with monkeypatch.context() as patch:
            patch.setattr(operations._Classified, "leave", leave)
            result = _execute(service, preview, progress=progress)
        assert _given(result) == [first] and result["status"] == "partial"
        assert [(item["path"], item["reason"]) for item in result["left_out"]] == [
            (second, "file_changed_since_preview"),
            *((path, "cancelled") for path in rest),
        ]
        _undo_takes_back(service, result, [first])
