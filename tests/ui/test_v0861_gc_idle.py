"""Deterministic oldest-generation scheduling checks for the desktop application."""

from __future__ import annotations

import gc

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from beatneat.ui import gui_thread_priority as priority


def test_desktop_defers_automatic_full_collection_until_quiet(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = gc.get_threshold()
    monkeypatch.setattr(priority, "_TUNED", [True])
    stop = priority.track_gui_activity(qapp)
    try:
        deferred = gc.get_threshold()
        assert deferred[0] == priority._WITHOUT_A_TURN  # 0.9.10: the young ones wait as well
        assert deferred[1] == previous[1]
        assert deferred[2] > previous[2]

        clock = [max(priority._LAST_BUILD_END, priority.monotonic()) + 100.0]
        monkeypatch.setattr(priority, "monotonic", lambda: clock[0])
        monkeypatch.setattr(gc, "get_count", lambda: (0, 0, previous[2] + 1))
        calls: list[int] = []
        monkeypatch.setattr(gc, "collect", lambda generation=2: calls.append(generation))
        collector = qapp.findChild(priority._IdleCollection)
        assert collector is not None

        with priority.long_lived_build():
            assert gc.get_threshold() == deferred
            collector.look()
            assert calls == []
        assert calls == []  # 0.9.10: the build's end only asks for it
        collector.look()
        assert calls == [1]
        assert gc.get_threshold() == deferred
        collector.collect_if_idle()
        assert calls == [1]

        clock[0] += priority._IDLE_SECONDS
        collector.eventFilter(qapp, QEvent(QEvent.Type.Wheel))
        collector.collect_if_idle()
        assert calls == [1]
        clock[0] += priority._IDLE_SECONDS
        # Reading a confirmation should not invite a sweep of the whole Library.
        from PySide6.QtWidgets import QDialog

        question = QDialog()
        question.setModal(True)
        question.show()
        try:
            clock[0] += priority._IDLE_SECONDS
            collector.collect_if_idle()
            assert calls == [1]
        finally:
            question.close()
        clock[0] += priority._IDLE_SECONDS
        collector.collect_if_idle()
        assert calls == [1, 2]

        clock[0] += priority._IDLE_SECONDS
        collector.collect_if_idle()
        assert calls == [1, 2]
    finally:
        stop()
    assert gc.get_threshold() == previous
