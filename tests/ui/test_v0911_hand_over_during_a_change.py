"""0.9.11: a window that hands writing to the server in the middle of a change names the change and
goes on being painted, writes again at once when it takes writing back, and leaves nothing half
done when Windows ends it."""

from __future__ import annotations

import multiprocessing
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.closing_changes import WAIT, ClosingLibrary, slow_steps, small_groups
from tests.integration.test_v0911_proof_writing_role import STANDS, _undone
from tests.ui.test_v0859_server_handover_window import _Dialogs, _Server
from tests.ui.test_v0911_close_during_a_change import _Open

from beatneat import cli
from beatneat.application.run_names import run_kind
from beatneat.application.session_end import END, QUERY, SessionEnd
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY
from beatneat.config import AppPaths
from beatneat.db.engine import create_session_factory
from beatneat.db.pending_file_recovery import pending_recoveries
from beatneat.ui import desktop_end
from beatneat.ui.session_end import DesktopPause
from beatneat.ui.writer_handover import HANDED_OVER_TITLE
from beatneat.ui.writer_handover_dialog import WriterHandoverProgressDialog

SPAWN = multiprocessing.get_context("spawn")


@pytest.fixture
def opened(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Open]:
    monkeypatch.setattr(desktop_end, "_KEPT", [])
    small_groups(monkeypatch)
    opened = _Open(qtbot, ClosingLibrary(tmp_path))
    yield opened
    opened.writer._lease.stop()
    opened.engine.dispose()


@pytest.fixture
def server(qtbot: Any, opened: _Open) -> Iterator[_Server]:
    """The background server that waits beside the window."""

    server = _Server(opened.library.paths.database_path)
    assert not server.lease.start()
    controller = opened.window.writer_lease_controller
    controller.find_waiting_server = lambda _settings: server.found()
    controller.handover_dialogs = _Dialogs()  # type: ignore[assignment]
    controller.probe_handover_server()
    qtbot.waitUntil(lambda: controller.handover_server is not None, timeout=WAIT * 1000)
    yield server
    server.lease.stop()
    server.engine.dispose()


class _Said:
    """What the hand-over's dialog says, who writes meanwhile, and how long the window stood still
    while it waited for the change. (Without a program around it, Home then reads on this thread.)
    """

    def __init__(self, qtbot: Any, opened: _Open, server: _Server) -> None:
        self._qtbot, self._opened, self._server = qtbot, opened, server
        self.texts: list[str] = []
        self.gap = 0.0

    def until(self, done: Any) -> None:
        last = time.perf_counter()

        def look() -> bool:
            nonlocal last
            now = time.perf_counter()
            if self._opened.writer._lease.held:
                self.gap = max(self.gap, now - last)
            last = now
            dialog = self._opened.window.findChild(
                WriterHandoverProgressDialog, "writerHandoverProgress"
            )
            if dialog is not None and dialog.detail_label.text() not in self.texts:
                self.texts.append(dialog.detail_label.text())
            if self._opened.writer._lease.changes_running():
                assert not self._server.lease.held, "the server may write beside this change"
            return bool(done())

        self._qtbot.waitUntil(look, timeout=WAIT * 1000)


def _has_writing(opened: _Open) -> bool:
    return opened.window.status_label.text().startswith(HANDED_OVER_TITLE)


@pytest.mark.parametrize("seen", (True, False), ids=("seen", "overlooked"))
def test_a_window_names_the_change_that_a_hand_over_waits_for(
    qtbot: Any, opened: _Open, server: _Server, monkeypatch: pytest.MonkeyPatch, seen: bool
) -> None:
    """``overlooked``: the look before the hand-over missed the change. Then giving the role back
    waits for it on a thread beside the window."""

    opened.plans("tags")
    reached = threading.Event()
    slow_steps(monkeypatch, reached.set, nth=1, seconds=0.3)
    opened.changes()
    qtbot.waitUntil(reached.is_set, timeout=WAIT * 1000)
    if not seen:
        monkeypatch.setattr(opened.window.writer_lease_controller, "_handover_work", list)
    said = _Said(qtbot, opened, server)
    opened.window.top_bar.hand_writing_action.trigger()
    said.until(lambda: _has_writing(opened))
    assert said.gap < 0.25
    words = run_kind(TAG_BATCH_APPLY).name if seen else "Letting go of writing"
    assert any(words in one for one in said.texts), said.texts
    assert server.lease.held and opened.writer.state == "read_only"
    assert server.readiness.wait_for_recovery(timeout=WAIT)
    assert _finished(opened.library, server.engine) == len(opened.library.songs)


def _finished(library: ClosingLibrary, engine: Any) -> int:
    """How many songs are changed. Each has its record, and no change is open."""

    changed = [name for name, one in library.files().items() if one != library.old.get(name)]
    factory = create_session_factory(engine)
    with factory() as session:
        assert session.execute(text(STANDS)).scalar_one() == len(changed)
    assert not pending_recoveries(factory)
    return len(changed)


def test_a_window_that_takes_writing_back_changes_songs_at_once(
    qtbot: Any, opened: _Open, server: _Server
) -> None:
    opened.plans("tags")
    said = _Said(qtbot, opened, server)
    opened.window.top_bar.hand_writing_action.trigger()
    said.until(lambda: _has_writing(opened))
    server.lease.release()
    assert opened.writer.take_back()
    qtbot.waitUntil(lambda: opened.writer.state == "ready", timeout=WAIT * 1000)
    opened.changes()
    songs = len(opened.library.songs)
    qtbot.waitUntil(lambda: not opened.runner.busy, timeout=WAIT * 1000)
    assert _finished(opened.library, opened.engine) == songs


# ---- the end of the Windows session ------------------------------------------------------------


def _signed_out(base: str, pipe: Connection) -> None:
    """The window gets the two messages that Windows sends while it writes its third song."""

    from PySide6.QtWidgets import QApplication

    app = QApplication([])

    class _Bot:
        def addWidget(self, _widget: Any) -> None:
            """The process ends with it."""

        def waitUntil(self, done: Any, timeout: int) -> None:
            ends = time.monotonic() + timeout / 1000
            while not done():
                assert time.monotonic() < ends
                app.processEvents()

    library = object.__new__(ClosingLibrary)
    library.base, library.music = Path(base), Path(base) / "Music"
    library.paths = AppPaths.from_base(library.base / "app")
    library.songs = sorted((library.music / "Intake").rglob("*.mp3"))
    reached = threading.Event()
    opened = _Open(_Bot(), library)
    with pytest.MonkeyPatch.context() as patch:
        small_groups(patch)
        opened.plans("tags")
        slow_steps(patch, reached.set, nth=5, seconds=0.5)
        opened.changes()
        while not reached.is_set():
            app.processEvents()
        pause = DesktopPause(opened.window)
        end = SessionEnd(pause.pause, pause.writing, reason=lambda *_: None)
        end.message(1, QUERY, 0, 0)
        pipe.send("signing out")
        end.message(1, END, 1, 0)
        opened.ends()
        time.sleep(WAIT)


def test_windows_ends_the_window_in_a_change_and_the_next_start_repairs_it(
    tmp_path: Path,
) -> None:
    library = ClosingLibrary(tmp_path)
    here, there = SPAWN.Pipe()
    program = SPAWN.Process(target=_signed_out, args=(str(tmp_path), there))
    program.start()
    there.close()
    try:
        assert here.poll(WAIT) and here.recv() == "signing out"
        time.sleep(0.2)
    finally:
        program.kill()  # TerminateProcess, as Windows does it
        program.join(30)
    with closing(AutomationService.open(library.paths)) as service:
        lease = cli._start_writer_lease(service, "automation API server", "automation api")
        try:
            assert lease.held, "the role of a program that has gone is free at once"
            assert service.writer_readiness is not None
            assert service.writer_readiness.wait_for_recovery(timeout=WAIT)
            assert 0 < _finished(library, service.engine) < len(library.songs)
            for row in service.invoke("history.activity", {"filter": "tools"})["entries"]:
                list(_undone(service, row))
            assert library.files() == library.old  # and writing goes on
        finally:
            lease.stop()
