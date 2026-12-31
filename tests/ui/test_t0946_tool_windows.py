"""The eight desktop tool entry points share the Tools workspace."""

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from tests.unit.application.test_v0711_truncated_frame_repair import (
    _mp3,
    _service_with_truncated_source,
)

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.ui.job_controls import current_job
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY

EXPECTED_READ_STEPS = ("Choose what to check", "Run", "Results")


def _back_by_keyboard(qtbot: Any, page: Any) -> None:
    _focus(qtbot, page.back_button)
    qtbot.keyClick(page.back_button, Qt.Key.Key_Tab)
    help_button = QApplication.focusWidget()
    assert help_button is not None
    assert help_button.objectName() in {"toolRunHelpButton", "toolPageHelpButton"}
    qtbot.keyClick(help_button, Qt.Key.Key_Escape)


def _focus(qtbot: Any, button: Any) -> None:
    QApplication.setActiveWindow(button.window())
    button.setFocus()
    qtbot.waitUntil(button.hasFocus)


def test_cover_facts_opens_on_the_redesigned_page(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)

    window.open_cover_facts_dialog()

    page = window._cover_facts_page
    assert page is not None and not page.isWindow()
    assert window.tools_workspace.pages.currentWidget() is page
    # 0.9.9: the redesigned frame. A tool that only reads ends at Review.
    assert tuple(label.text() for label in page.steps.labels) == ("Scope", "Check", "Review")
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert page.header.back_button.text() == "Back to Library"
    _focus(qtbot, page.header.back_button)
    qtbot.keyClick(page.header.back_button, Qt.Key.Key_Escape)
    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert TOOLS_BY_KEY["cover_facts"].opens == "run"


def test_full_decode_opens_on_the_redesigned_page(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    assert window.navigation.currentRow() == Workspace.HOME
    gui_thread = threading.get_ident()
    service_calls = []

    def service():
        service_calls.append(threading.get_ident())
        return SimpleNamespace(decode_findings=lambda **_kwargs: {})

    monkeypatch.setattr(window, "_create_ui_automation_service", service)

    window.shell.open_decode_verify()

    page = window.shell._decode_page
    assert page is not None and not page.isWindow()
    assert window.tools_workspace.pages.currentWidget() is page
    # 0.9.10: it can put a file back from a backup, so its steps go on to Apply.
    steps = ("Scope", "Check", "Review", "Apply", "Done")
    assert tuple(label.text() for label in page.steps.labels) == steps
    assert window.navigation.currentRow() == Workspace.TOOLS
    assert page.header.back_button.text() == "Back to Home"
    qtbot.waitUntil(lambda: bool(service_calls) and not page._reader.busy)
    assert gui_thread not in service_calls
    _focus(qtbot, page.header.back_button)
    qtbot.keyClick(page.header.back_button, Qt.Key.Key_Escape)
    assert window.navigation.currentRow() == Workspace.HOME
    assert TOOLS_BY_KEY["decode_verify"].opens == "run"


@pytest.mark.parametrize(
    "key", ("repair_files", "final_frames", "duration_header", "flac_rebuild", "mp4_container")
)
def test_scoped_audio_tool_opens_without_starting_work(
    qtbot: Any, tmp_path: Path, key: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.TOOLS)

    window.tools_workspace.open_tool(key)

    page = window.tools_workspace.run_page
    assert window.tools_workspace.pages.currentWidget() is page
    # 0.9.10: the four repairs are one tool; their old keys open it.
    assert page.adapter is not None and page.adapter.key == "repair_files"
    assert not page.busy and page.rows == ()
    assert not page.apply_button.isEnabled()
    assert TOOLS_BY_KEY["repair_files"].opens == "run"
    _back_by_keyboard(qtbot, page)
    assert window.tools_workspace.pages.currentWidget() is not page


def test_selected_final_frames_need_confirmation_and_undo_restores_exact_bytes(
    qtbot: Any, tmp_path: Path
) -> None:
    service, selected = _service_with_truncated_source(tmp_path, "repair", "database_history")
    other = selected.with_name("unselected.mp3")
    original = _mp3()
    other.write_bytes(original)
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=other,
            size_bytes=other.stat().st_size,
            modified_time_ns=other.stat().st_mtime_ns,
            status="ok",
        )
    try:
        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        table = window.library_page.inventory_table
        row = next(
            index
            for index in range(window.inventory_model.rowCount())
            if window.inventory_model.record_at(index).path == selected
        )
        table.selectRow(row)
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.tools_workspace.open_tool("final_frames")
        page = window.tools_workspace.run_page
        _focus(qtbot, page.audit_button)
        qtbot.keyClick(page.audit_button, Qt.Key.Key_Return)
        qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 1, timeout=20_000)
        assert page.rows[0].key == str(selected)
        # 0.9.10: sound may be missing at this ending, so the person ticks it.
        assert not page.checked_rows()
        page.set_checked([str(selected)])
        assert page.job.state == "idle"
        assert current_job(window.job_surface_controller.strip_order_jobs()) is not page.job
        assert selected.read_bytes() == other.read_bytes() == original

        responses = iter((False, True, True))
        asked = []
        page._confirm = lambda _parent, spec: asked.append(spec) or next(responses)
        window._safe_mode = True
        page.apply_button.click()
        assert not asked and selected.read_bytes() == original
        window._safe_mode = False
        # Apply plans, then asks: the first answer is No.
        page.apply_button.click()
        qtbot.waitUntil(lambda: len(asked) == 1 and not page.busy, timeout=20_000)
        assert selected.read_bytes() == original
        page.apply_button.click()
        qtbot.waitUntil(lambda: not page.busy and page.undo_button.isEnabled(), timeout=20_000)
        assert selected.read_bytes() == _mp3(partial=0)
        assert other.read_bytes() == original
        page.undo_button.click()
        qtbot.waitUntil(lambda: not page.busy and not page.undo_button.isEnabled(), timeout=20_000)
        assert selected.read_bytes() == other.read_bytes() == original
        assert len(asked) == 3
        assert [spec.rows[0].tooltip for spec in asked] == [str(selected)] * 3
        window.close()
    finally:
        service.close()
