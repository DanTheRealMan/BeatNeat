"""0.9.10: Repair files and Integrity check with the keyboard alone, and in a real window that may
only read. Real small songs; nothing outside the test's folder is touched."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QRadioButton,
    QScrollArea,
    QTableView,
    QTableWidget,
    QWidget,
)
from tests.ui.test_v0775_writer_takeover_window import _FakeLease, _settings, _Threads, _Transport
from tests.ui.test_v097_write_access_question import HELPER, _flush, _Questions
from tests.ui.tool_pages import idle, open_page
from tests.unit.audio import duration_header_fixtures as fx
from tests.unit.automation.test_repair_files import _both, _cut_flac, _healthy
from tests.unit.automation.test_v08xd_audio_repairs import _service

from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.desktop_writer import DesktopWriter
from beatneat.ui.integrity_check_page import DAMAGED, LOOK, NEVER, IntegrityCheckPage
from beatneat.ui.integrity_check_page import PLACE as FOLDER
from beatneat.ui.integrity_recheck import IntegrityRecheck
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.repair_files_tool import PLACE, RepairFilesTool

pytestmark = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")


def _songs(tmp_path: Path) -> dict[str, Path]:
    music = tmp_path / "Music"
    music.mkdir()
    return {
        "both": _both(music / "both.mp3"),
        "fine": _healthy(music / "fine.mp3"),
        "lossy": _cut_flac(music / "lossy.flac"),
        "padding": fx.stray_padding_flac(music / "padding.flac"),
    }


def _at() -> QWidget:
    widget = QApplication.focusWidget()
    assert widget is not None, "nothing has the focus"
    return widget


def _press(key: Qt.Key, times: int = 1) -> None:
    for _time in range(times):
        QTest.keyClick(_at(), key)


def _tab_to(arrived: Callable[[QWidget], bool]) -> QWidget:
    """Tab like a person until the focus is where they want it. Every stop on the way can be
    seen and has a name for a screen reader."""

    for _stop in range(60):
        _press(Qt.Key.Key_Tab)
        widget = _at()
        assert widget.isVisible(), widget.objectName()
        name = widget.accessibleName() or getattr(widget, "text", lambda: "")()
        # The shared page's own parts: a list and an area that the arrow keys scroll.
        shared = isinstance(widget, (QTableView, QTableWidget, QScrollArea))
        assert name or shared or widget.toolTip(), f"a stop without a name: {widget!r}"
        if arrived(widget):
            return widget
    raise AssertionError(f"Tab never arrived; the last stop was {_at()!r}")


def _says(*words: str) -> Callable[[QWidget], bool]:
    def named(widget: QWidget) -> bool:
        text = f"{getattr(widget, 'text', lambda: '')()} {widget.accessibleName()}"
        return any(word in text for word in words)

    return named


def _choose(title: str) -> None:
    """The scope is one stop: the arrow keys go from card to card as they lie, and choose."""

    _tab_to(lambda widget: isinstance(widget, QRadioButton))
    for key in (*(Qt.Key.Key_Left,) * 4, *(Qt.Key.Key_Right,) * 4, Qt.Key.Key_Down):
        if title in getattr(_at(), "text", lambda: "")():
            break
        _press(key)
    chosen: Any = _at()
    assert title in chosen.text()
    if not chosen.isChecked():
        _press(Qt.Key.Key_Space)
    assert chosen.isChecked()


def _shown(qtbot: Any, page: QWidget) -> None:
    page.activateWindow()
    qtbot.waitUntil(lambda: page.isActiveWindow(), timeout=5_000)


def test_repair_files_with_the_keyboard_alone(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    with closing(_service(tmp_path)) as service:
        tool = RepairFilesTool((), 0, service_factory=lambda: service, blocker=lambda _fresh: None)
        page, specs = open_page(qtbot, service, tool)
        _shown(qtbot, page)
        page.back_button.setFocus(Qt.FocusReason.TabFocusReason)
        _choose("folder")
        _tab_to(lambda widget: widget is page.audit_button)
        _press(Qt.Key.Key_Return)
        idle(qtbot, page, lambda: len(page.rows) == 4)
        # The results have the focus: up and down move, Space ticks.
        assert _at() is page.table or page.table.isAncestorOf(_at())
        ticked = {row.key for row in page.checked_rows()}
        assert ticked == {str(songs["padding"])}
        keys = [
            page.table.item(row, 0).text() or page.table.item(row, 1).text()
            for row in range(page.table.rowCount())
        ]
        page.table.setCurrentCell(0, 0)
        _press(Qt.Key.Key_Down, next(n for n, name in enumerate(keys) if name == "both.mp3"))
        _press(Qt.Key.Key_Space)
        assert {row.key for row in page.checked_rows()} == ticked | {str(songs["both"])}
        _tab_to(lambda widget: widget is page.apply_button)
        assert page.apply_button.text() == "Repair 2 files…"
        _press(Qt.Key.Key_Return)
        idle(qtbot, page, lambda: len(specs) == 1 and page.undo_button.isEnabled())
        assert songs["both"].read_bytes() != before[songs["both"]]
        # The focus never falls off the page: Undo is a few steps away.
        _tab_to(lambda widget: widget is page.undo_button)
        _press(Qt.Key.Key_Return)
        idle(qtbot, page, lambda: len(specs) == 2)
        assert {path: path.read_bytes() for path in songs.values()} == before
        assert page.isAncestorOf(_at())


def test_integrity_check_with_the_keyboard_alone(qtbot: Any, tmp_path: Path) -> None:
    songs = _songs(tmp_path)
    with closing(_service(tmp_path)) as service:
        recheck = IntegrityRecheck(lambda: service)
        page = IntegrityCheckPage(recheck, service.session_factory)
        qtbot.addWidget(page)
        page.resize(1100, 800)
        page.show()
        _shown(qtbot, page)
        qtbot.waitUntil(lambda: page._coverage is not None and not page._counter.busy)
        page.header.back_button.setFocus(Qt.FocusReason.TabFocusReason)
        _choose("folder")
        assert page.cards.value() == FOLDER
        box = _tab_to(lambda widget: widget is page.folder.widgets["folder"])
        QTest.keyClicks(box, str(tmp_path / "Music"))
        _press(Qt.Key.Key_Return)  # Enter in the box counts first, then checks
        qtbot.waitUntil(lambda: page._results is not None, timeout=30_000)
        assert page.summary.headline_label.text().endswith("need a look")
        assert _at() is page.table, "the results have the focus"
        _tab_to(lambda widget: widget.objectName() == "toolPageChip")
        _press(Qt.Key.Key_Right, 2)  # from "Needs a look" over "Passes" to "Damaged"
        assert page.chips.value() == DAMAGED and page.model.rowCount() == 0
        _press(Qt.Key.Key_Left, 2)
        assert page.chips.value() == LOOK and page.model.rowCount() == 4
        _tab_to(lambda widget: widget is page.table)
        first = page.why.text.text()
        _press(Qt.Key.Key_Down)
        assert first
        reached = _tab_to(_says("Repair these files"))
        asked: list[object] = []
        page.repair_requested.connect(asked.append)
        for key in (Qt.Key.Key_Space, Qt.Key.Key_Return):
            asked.clear()
            QTest.keyClick(reached, key)
            assert asked, key
            assert set(asked[0]) == {path for path in songs.values() if path.name != "fine.mp3"}
        recheck.shutdown()


def test_both_tools_in_a_real_window_that_may_only_read(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An AI app's helper holds writing. Repair files checks all the same; everything that writes
    asks first and changes nothing."""

    songs = _songs(tmp_path)
    before = {path: path.read_bytes() for path in songs.values()}
    _service(tmp_path).close()
    database = AppPaths.from_base(tmp_path / "app").database_path
    factory = create_session_factory(create_database(database))
    window = MainWindow(factory, user_settings=_settings(tmp_path))
    qtbot.addWidget(window)
    lease = _FakeLease(HELPER)
    writer = DesktopWriter(lease, recover=lambda: 0, start_thread=_Threads())
    assert writer.start() is False
    window.attach_database_writer(writer)
    window.writer_takeover_access = _Transport(lease).access()
    questions = _Questions("no")
    window.writer_lease_controller.write_access_dialogs = questions
    window.resize(1300, 850)
    window.show()

    window.tools_wiring.open_tool_window("repair_files")
    _flush(qtbot)
    page = window.tools_workspace.run_page
    page.set_filter_values({"scope": PLACE, "folder": ""})
    page.audit()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 4, timeout=30_000)
    assert page.headline_label.text() == "3 files can be repaired" and questions.asked == []
    page.apply_button.click()
    _flush(qtbot)
    qtbot.waitUntil(lambda: not page.busy, timeout=20_000)
    assert [ask.action for ask in questions.asked] == ["apply these changes"]
    assert "AI app's helper" in questions.asked[0].text

    window.tools_wiring.open_tool_window("integrity")
    _flush(qtbot)
    assert window.navigation.currentRow() == Workspace.TOOLS
    checks = window._integrity_check_page
    qtbot.waitUntil(lambda: checks._coverage is not None and not checks._counter.busy)
    checks.cards.set_value(NEVER)
    checks.press_check()
    assert not checks.start_button.isEnabled() and len(questions.asked) == 1
    checks.notice.switch_button.click()
    assert [ask.action for ask in questions.asked][1:] == ["make changes with this tool"]
    assert not checks.running and checks._results is None
    assert {path: path.read_bytes() for path in songs.values()} == before
