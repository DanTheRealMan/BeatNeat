"""0.9.11: a window that closes in the middle of a change waits for it, says which one it is and
goes on being painted. Only then writing is given back."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel
from tests.closing_changes import (
    AT_STEP,
    KINDS,
    WAIT,
    ClosingLibrary,
    slow_steps,
    small_groups,
)

from beatneat.application import exact_files
from beatneat.application.run_names import run_kind
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.writer_lease import WriterLease, live_holder
from beatneat.ui import app as desktop
from beatneat.ui import desktop_end
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.main_window import MainWindow
from beatneat.ui.service_task import TaskRunner


class _Open:
    """The window over a made-up library, writing with its own role."""

    def __init__(self, qtbot: Any, library: ClosingLibrary) -> None:
        self.library = library
        self.engine = create_database(library.paths.database_path)
        self.window = MainWindow(
            create_session_factory(self.engine),
            user_settings=UserSettings(online_lookup_enabled=False),
            cache_dir=library.paths.cache_dir,
        )
        qtbot.addWidget(self.window)
        lease = WriterLease(
            self.engine,
            kind=DESKTOP_WRITER_KIND,
            acquire_in_background=False,
            heartbeat_seconds=3600,
        )
        self.writer = DesktopWriter(lease, recover=lambda: 0)
        assert self.writer.start()
        self.window.attach_database_writer(self.writer)
        self.window.show()
        qtbot.waitUntil(lambda: not self.window._has_active_job(), timeout=WAIT * 1000)
        self.service: AutomationService = self.window._create_ui_automation_service()
        self.runner = TaskRunner(self.window)
        self.operation, self._arguments = "", {}

    def plans(self, kind: str) -> None:
        self.operation, self._arguments = self.library.planned(kind, self.service)

    def changes(self) -> None:
        """As a page of the window does it: on a thread of its own."""

        assert self.runner.start(
            "change", lambda _progress: self.service.invoke(self.operation, self._arguments)
        )

    def ends(self) -> bool:
        """What the program does after its event loop."""

        desktop.finish_background_threads(self.window)
        return desktop_end.end_window_writing(
            self.window, self.writer, after_release=self.engine.dispose
        )


@pytest.fixture
def opened(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Open]:
    monkeypatch.setattr(desktop_end, "_KEPT", [])
    small_groups(monkeypatch)
    opened = _Open(qtbot, ClosingLibrary(tmp_path))
    yield opened
    opened.writer._lease.stop()
    opened.engine.dispose()


class _Watched:
    """What the window shows while it closes, and the longest time in which it painted nothing."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.gap = 0.0
        self._last = time.perf_counter()
        self._timer = QTimer()
        self._timer.timeout.connect(self._look)
        self._timer.start(20)

    def _look(self) -> None:
        now = time.perf_counter()
        self.gap, self._last = max(self.gap, now - self._last), now
        for widget in QApplication.topLevelWidgets():
            label = widget.findChild(QLabel, "closeWaitReason")
            if label is not None and label.isVisible() and label.text() not in self.texts:
                self.texts.append(label.text())


@pytest.mark.parametrize("kind", KINDS)
def test_a_window_waits_for_its_change_and_names_it(
    qtbot: Any, opened: _Open, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    opened.plans(kind)
    reached = threading.Event()
    slow_steps(monkeypatch, reached.set, nth=AT_STEP.get(kind, 4), seconds=0.4)
    opened.changes()
    qtbot.waitUntil(reached.is_set, timeout=WAIT * 1000)
    watched = _Watched()
    assert opened.window.close()
    name = "Changing files" if kind == "playlist" else run_kind(opened.operation).name
    assert any(name in text for text in watched.texts), watched.texts
    assert watched.gap < 0.25
    assert opened.ends()
    assert not desktop_end.role_kept()
    library = opened.library
    changed = [name for name, one in library.files().items() if one != library.old.get(name)]
    assert changed
    with closing(library.the_next_program_finds_nothing_to_repair()) as service:
        try:
            runs = [
                run
                for run in service.list_operation_runs()["runs"]
                if run["operation"] == opened.operation
            ]
            # A run stopped between two songs, for Continue. A playlist file is one step.
            assert [run["status"] for run in runs] == ([] if kind == "playlist" else ["paused"])
        finally:
            assert service.writer_lease is not None
            service.writer_lease.stop()


def test_a_change_that_does_not_end_keeps_the_role_until_the_program_is_gone(
    qtbot: Any, opened: _Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened.plans("tags")
    stuck, go_on = threading.Event(), threading.Event()
    replace = exact_files._replace_checked

    def slow(*how: Any) -> None:
        if not stuck.is_set():
            stuck.set()
            assert go_on.wait(WAIT)
        replace(*how)

    monkeypatch.setattr(exact_files, "_replace_checked", slow)
    monkeypatch.setattr(desktop_end, "CLOSE_WAIT_SECONDS", 1.5)
    ended: list[int] = []
    monkeypatch.setattr(desktop, "_end_process_now", ended.append)
    try:
        opened.changes()
        qtbot.waitUntil(stuck.is_set, timeout=WAIT * 1000)
        assert opened.window.close()
        desktop.finish_background_threads(opened.window)
        began = time.monotonic()
        assert opened.ends() is False
        assert time.monotonic() - began < 1.0  # the whole close waits once
        assert desktop_end.role_kept()
        holder = live_holder(opened.library.paths.database_path)
        assert holder is not None, "another program could repair the song that is being written"
        desktop.end_desktop_process(0)
        assert ended == [0]
    finally:
        go_on.set()
        qtbot.waitUntil(lambda: not opened.writer.changes_running(), timeout=WAIT * 1000)
    # Whatever this thread still did, it changed no other song.
    library = opened.library
    changed = [name for name, one in library.files().items() if one != library.old.get(name)]
    assert len(changed) <= 1


def test_the_program_waits_also_without_a_close_event(
    qtbot: Any, opened: _Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The end of a Windows session, or an event loop that something else stopped."""

    opened.plans("tags")
    reached = threading.Event()
    slow_steps(monkeypatch, reached.set, nth=4, seconds=0.4)
    opened.changes()
    qtbot.waitUntil(reached.is_set, timeout=WAIT * 1000)
    assert opened.ends()
    with closing(opened.library.the_next_program_finds_nothing_to_repair()) as service:
        assert service.writer_lease is not None
        service.writer_lease.stop()


def test_a_hand_over_waits_for_every_change_of_the_window(
    qtbot: Any, opened: _Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened.plans("tags")
    controller = opened.window.writer_lease_controller
    assert controller._handover_work() == []
    reached = threading.Event()
    slow_steps(monkeypatch, reached.set, nth=1, seconds=0.2)
    opened.changes()
    qtbot.waitUntil(reached.is_set, timeout=WAIT * 1000)
    assert controller._handover_work() == [run_kind(opened.operation).name]
    qtbot.waitUntil(lambda: controller._handover_work() == [], timeout=WAIT * 1000)
    assert opened.writer.begin_handover() is None
    assert opened.writer.release_for_handover()


def test_the_window_keeps_writing_when_a_change_does_not_let_it_hand_over() -> None:
    from beatneat.ui.writer_handover import hand_writing_to_server

    steps: list[str] = []
    writer: Any = SimpleNamespace(
        lease_holder_id="here:1:a",
        release_for_handover=lambda: False,
        end_handover=lambda: steps.append("ended"),
    )
    server: Any = SimpleNamespace(
        pid=2, client=SimpleNamespace(status=lambda: {}, take_writing=lambda **_: steps.append("?"))
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("beatneat.ui.writer_handover.check_handover", lambda *_: None)
        outcome = hand_writing_to_server(writer, server)
    assert (outcome.result, steps) == ("not_started", ["ended"])
    assert "has not ended yet" in outcome.message
