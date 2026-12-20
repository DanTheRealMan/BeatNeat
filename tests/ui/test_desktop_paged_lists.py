"""Counted lists navigate to the final page and reopen with independent page sizes."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QLabel, QToolButton, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.intake_inbox import IntakeInboxView
from beatneat.ui.lossy_origin_dialog import AudioOriginDialog
from beatneat.ui.page_controls import PageControls


@pytest.mark.parametrize(("kind", "size"), [("inbox", 25), ("origin", 50)])
def test_counted_list_restores_its_layout_after_reopening(
    qtbot: Any, tmp_path: Path, kind: str, size: int
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    calls: list[tuple[int, int]] = []
    window = QWidget()

    def read(limit: int, offset: int) -> dict[str, Any]:
        calls.append((limit, offset))
        return {"items": [], "offset": offset, "total": 151, "count": 0, "csv": ""}

    class Service:
        def list_lossy_origin(self, *, limit: int, offset: int, **_: Any) -> dict[str, Any]:
            return read(limit, offset)

    def build() -> Any:
        if kind == "inbox":
            view = IntakeInboxView(read, session_factory=factory)
            load = view.reload
        else:
            view = AudioOriginDialog(window, Service, lambda: None, session_factory=factory)
            load = view.refresh
        view.show()
        load()
        return view

    view = build()
    pager = view.findChild(PageControls)
    status = pager.findChild(QLabel, "pageControlsStatus")
    last = pager.findChild(QToolButton, "pageControlsLast")
    picker = pager.findChild(QComboBox)
    qtbot.waitUntil(lambda: status.text() == "Page 1 of 2")
    picker.setCurrentIndex(picker.findData(size))
    qtbot.waitUntil(lambda: pager.isEnabled() and status.text() == f"Page 1 of {150 // size + 1}")
    assert calls[-1] == (size, 0)
    last.click()
    qtbot.waitUntil(lambda: status.text().split()[1] == status.text().split()[-1])
    assert calls[-1] == (size, (150 // size) * size)
    view.table.horizontalHeader().moveSection(1, 0)
    view.table.setColumnWidth(0, 252)
    view.close()

    reopened = build()
    assert reopened.table.horizontalHeader().logicalIndex(0) == 1
    assert reopened.table.columnWidth(0) == 252
    assert reopened.findChild(QComboBox).currentData() == size
    qtbot.waitUntil(lambda: calls[-1] == (size, 0))
    qtbot.waitUntil(lambda: reopened.findChild(PageControls).isEnabled())
    reopened.close()


def test_saved_pairs_can_read_250_and_remember_the_size(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.duplicate_exclusions_dialog import DuplicateExclusionsDialog

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    reads: list[tuple[int, int]] = []

    class PairsWindow(QWidget):
        _session_factory = factory

        def _create_ui_automation_service(self) -> Any:
            return self

        def duplicate_exclusions(self, *, limit: int, offset: int) -> dict[str, Any]:
            reads.append((limit, offset))
            return {"exclusions": [], "total": 0, "next_offset": None}

    window = PairsWindow()
    dialog = DuplicateExclusionsDialog(window, changed=lambda: None)
    dialog.show()
    pager = dialog.findChild(PageControls)
    qtbot.waitUntil(pager.isEnabled)
    picker = pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(250))
    qtbot.waitUntil(lambda: pager.isEnabled() and reads[-1] == (250, 0))
    dialog.close()

    reopened = DuplicateExclusionsDialog(window, changed=lambda: None)
    qtbot.waitUntil(lambda: len(reads) == 3)
    assert reads[-1] == (250, 0)
    reopened.close()
