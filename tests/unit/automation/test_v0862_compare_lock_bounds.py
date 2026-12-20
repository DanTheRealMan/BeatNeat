"""0.8.62 (T0991): the Duplicates comparison's control lock never loops for ever.

A lock that can't be read (an unwritable folder) or a stale lock whose removal is refused used to
retry at once, without looking at the deadline. Both now end in the plain busy answer within the
wait. The clock and the wait are replaced, so nothing sleeps; a guard stops the old endless loop.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest

from beatneat.automation import duplicate_compare_checkpoint as checkpoints
from beatneat.automation.duplicate_compare_checkpoint import (
    CONTROL_LOCK_BUSY,
    CONTROL_LOCK_NAME,
    ComparisonCheckpoint,
)

# More attempts than any bounded wait makes here: the old loop never stopped by itself.
_ENDLESS = 5_000


class _Clock:
    """A clock that moves on by one retry each time the lock waits."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.waits = 0

    def __call__(self) -> float:
        return self.now

    def wait(self, seconds: float) -> None:
        self.waits += 1
        self.now += max(seconds, 0.5)


def _guarded_open(error: type[OSError]) -> Any:
    calls = {"count": 0}

    def fake_open(path: Any, flags: int, *args: Any) -> int:
        if Path(path).name != CONTROL_LOCK_NAME:
            raise AssertionError(f"unexpected open of {path}")
        calls["count"] += 1
        if calls["count"] > _ENDLESS:
            raise RuntimeError("the lock kept retrying without its deadline")
        raise error(13, "refused", str(path))

    return fake_open, calls


def _bounded(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(checkpoints, "_lock_clock", clock, raising=False)
    monkeypatch.setattr(checkpoints, "_lock_wait", clock.wait)
    return clock


def test_an_unwritable_folder_answers_busy_within_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ComparisonCheckpoint(tmp_path)
    tmp_path.mkdir(exist_ok=True)
    clock = _bounded(monkeypatch)
    fake_open, calls = _guarded_open(PermissionError)
    real_stat = Path.stat

    def stat(self: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if self.name == CONTROL_LOCK_NAME:
            raise PermissionError(13, "refused", str(self))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(checkpoints.os, "open", fake_open)
    monkeypatch.setattr(Path, "stat", stat)
    try:
        with (
            pytest.raises(ValueError, match="busy answering another request") as raised,
            store._control_lock(),
        ):
            pass
    finally:
        monkeypatch.undo()
    assert str(raised.value) == CONTROL_LOCK_BUSY
    assert calls["count"] < _ENDLESS
    assert clock.waits >= 1


def test_a_stale_lock_whose_removal_is_refused_answers_busy_within_the_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ComparisonCheckpoint(tmp_path)
    held = tmp_path / CONTROL_LOCK_NAME
    held.write_text("", encoding="utf-8")
    old = time.time() - checkpoints.CONTROL_LOCK_STALE_SECONDS - 60
    os.utime(held, (old, old))
    clock = _bounded(monkeypatch)
    fake_open, calls = _guarded_open(FileExistsError)
    real_unlink = Path.unlink

    def unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name == CONTROL_LOCK_NAME:
            raise PermissionError(13, "refused", str(self))
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(checkpoints.os, "open", fake_open)
    monkeypatch.setattr(Path, "unlink", unlink)
    try:
        with (
            pytest.raises(ValueError, match="busy answering another request"),
            store._control_lock(),
        ):
            pass
    finally:
        monkeypatch.undo()
    assert calls["count"] < _ENDLESS
    assert clock.waits >= 1
    assert held.exists()
