"""Sync to Plex lists every change of a comparison and remembers the table's layout."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.plex_sync_form import PlexSyncForm
from beatneat.ui.plex_sync_rows import sync_review
from beatneat.ui.plex_sync_table import FIELD, TRACK


def test_every_change_is_in_one_list_with_a_remembered_layout(qtbot: Any, tmp_path: Path) -> None:
    controller = SimpleNamespace(
        owns_tool_job=lambda _form: False,
        clear_tool_preview=lambda _form: None,
        setup_reason=lambda: "",
        connection_problem=lambda: "",
        selected_track_count=lambda: 0,
        sync_job=None,
    )
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    compared = [
        {"source_path": f"C:/Music/Song {index:04}.mp3", "differences": {"title": ("New", "Old")}}
        for index in range(1500)
    ]
    review = sync_review({"preview": {"comparisons": compared}})

    def build() -> PlexSyncForm:
        form = PlexSyncForm(controller, session_factory=factory)  # type: ignore[arg-type]
        qtbot.addWidget(form)
        form.resize(1200, 700)
        form.show()
        form.show_comparison(review)
        return form

    form = build()
    model = form.table.model()
    assert model.rowCount() == 1500
    assert model.index(1499, TRACK).data() == "Song 1499.mp3"
    assert form.apply_button.isEnabled()
    width = form.table.columnWidth(FIELD) + 40
    form.table.horizontalHeader().resizeSection(FIELD, width)
    form.table.layout_state.flush()
    form.close()

    assert build().table.columnWidth(FIELD) == width
