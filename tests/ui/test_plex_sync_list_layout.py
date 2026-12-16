"""Plex differences browse the preview without redoing it."""

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QComboBox, QToolButton

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.plex_sync_form import PlexSyncForm


def test_plex_preview_remembers_rows_per_page(qtbot: Any, tmp_path: Path) -> None:
    class Controller:
        def owns_tool_job(self, _form: PlexSyncForm) -> bool:
            return False

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    rows = tuple((f"Song {index:03}", "Title", "Old", "New") for index in range(51))

    def build() -> PlexSyncForm:
        form = PlexSyncForm(Controller(), session_factory=factory)
        qtbot.addWidget(form)
        form.show()
        form.show_comparison(rows, len(rows), 0)
        return form

    form = build()
    pager = form.pager
    picker = pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(25))
    assert form.table.model().rowCount() == 25
    pager.findChild(QToolButton, "pageControlsLast").click()
    assert form.table.model().rowCount() == 1
    assert form.table.model().index(0, 0).data() == "Song 050"
    assert form.apply_button.isEnabled()
    form.close()
    reopened = build()
    assert reopened.table.model().rowCount() == 25
