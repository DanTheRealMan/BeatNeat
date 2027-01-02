"""Details use the selected rows in display order and keep the list bounded."""

from threading import Event

from PySide6.QtCore import Qt
from tests.ui.test_v0834a_library_selection import _paged_window

from beatneat.ui.navigation_map import Workspace


def test_paged_selection_excludes_unchecked_and_stops_at_one(qtbot, tmp_path):
    window = _paged_window(qtbot, tmp_path, count=20000, page=100)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.resize(1440, 900)
        window.show()
        workspace = window.library_workspace
        workspace.track_details_toggle.setChecked(True)
        table = workspace.inventory_table
        actions = window.library_actions_controller
        window.library_page.inventory_header.toggled_all.emit(True)
        qtbot.waitUntil(lambda: actions.inventory_selection_count() == 20000, timeout=30000)
        panel = workspace.track_details.multiple
        qtbot.waitUntil(lambda: panel.facts.get("count") == 20000)
        model = panel.songs.model()
        assert model.rowCount() == 20000
        assert panel.songs.rowHeight(0) >= 36
        assert panel.middle.isVisible()
        window.resize(1080, 700)
        qtbot.waitUntil(panel.fold.isVisible)
        panel.fold.click()
        assert panel.middle.isVisible()
        panel.fold.click()
        assert panel.songs.isVisible()
        first = window.inventory_model.record_at(0).id
        qtbot.waitUntil(lambda: model.record(0) is not None)
        assert model.record(0).id == first
        table.row_checks.toggle(
            table.selectionModel(),
            window.inventory_model.index(0, 0),
            Qt.KeyboardModifier.NoModifier,
        )
        qtbot.waitUntil(lambda: panel.facts.get("count") == 19999)
        assert model.rowCount() == 19999
        for row in (*range(1000, 13000, 1000), 19998):
            panel.songs.scrollTo(model.index(row, 0))
            qtbot.waitUntil(lambda row=row: model.record(row) is not None)
            assert len(model.blocks) <= 10
        assert model.record(0) is None
        assert model.record(19998).id == actions.every_filtered_row_selected.ids[-1]
        assert not workspace.tag_editor_button.isEnabled()
        assert not panel.change.isHidden()
        table.clearSelection()
        table.selectRow(0)
        assert panel.isHidden()
        assert workspace.tag_editor_button.isEnabled()
        assert model.rowCount() == 0
    finally:
        window.close()


def test_failure_retry_and_late_answer(qtbot, tmp_path, monkeypatch):
    from beatneat.ui import library_selection_details as details

    window = _paged_window(qtbot, tmp_path, count=3)
    from sqlalchemy import update

    from beatneat.db.models import InventoryRecordModel

    with window._session_factory.begin() as session:
        session.execute(update(InventoryRecordModel).values(genre="Folk", year=2009))
    window.resize(1440, 900)
    original = details.selection_parts
    entered = Event()
    release = Event()

    def fail(*args, **kwargs):
        raise ValueError("unavailable")

    def late(*args, **kwargs):
        entered.set()
        release.wait(5)
        yield {"count": 3, "artists": 999}

    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.show()
        workspace = window.library_workspace
        workspace.track_details_toggle.setChecked(True)
        panel = workspace.track_details.multiple
        table = workspace.inventory_table
        monkeypatch.setattr(details, "selection_parts", fail)
        table.selectAll()
        qtbot.waitUntil(panel.retry.isVisible)
        assert panel.songs.model().rowCount() == 3
        monkeypatch.setattr(details, "selection_parts", late)
        panel.retry.click()
        qtbot.waitUntil(entered.is_set)
        monkeypatch.setattr(details, "selection_parts", original)
        table.clearSelection()
        table.selectRow(0)
        table.row_checks.toggle(
            table.selectionModel(),
            window.inventory_model.index(1, 0),
            Qt.KeyboardModifier.NoModifier,
        )
        release.set()
        qtbot.waitUntil(lambda: "artists" in panel.facts)
        assert panel.facts["count"] == 2 and panel.facts["artists"] == 0
        assert not panel.retry.isVisible()
        for key, value in panel._tags[2:4]:
            assert key.isVisible() and value.isVisible()
            assert key.geometry().right() < value.geometry().left()
    finally:
        release.set()
        window.close()


def test_folder_status_survives_late_selection_notice_with_the_same_words(qtbot):
    from PySide6.QtWidgets import QWidget

    from beatneat.ui.activity_strip import StripStatusLabel
    from beatneat.ui.library_selection_details import SelectionDetails

    parent = QWidget()
    qtbot.addWidget(parent)
    panel = SelectionDetails(parent)
    panel.status = StripStatusLabel(parent)
    panel.status.setText("Library")
    panel._activity("Reading…")
    panel.status.setText("Reading…")
    panel._activity("")
    assert panel.status.text() == "Reading…"
