"""0.9.10: on the Artist names page, your own pick can be the other name of an artist in the
preferred spellings. It is written and undone like any pick, the row says which spelling is the
preferred one, and taking the pick back returns to that. Synthetic files only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.ui.test_v099i_artist_names import _checked, _panel, _saved_names
from tests.ui.tool_pages import apply, idle, row_of, run_menu_action
from tests.unit.automation.test_v0910_other_name import LISTED, OTHER, PAIR_ID, _open

from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache


@pytest.fixture(autouse=True)
def _fresh() -> None:
    invalidate_artist_name_model_cache()


def test_the_other_name_is_picked_written_undone_and_taken_back(qtbot: Any, tmp_path: Path) -> None:
    service, library, _plex = _open(tmp_path)
    folder = library / "Atlas"
    before = {path: path.read_bytes() for path in library.rglob("*.mp3")}
    try:
        page, _specs = _checked(qtbot, service)
        line = row_of(page, PAIR_ID)
        assert page.table.item(line, 3).text() == "Preferred spelling"
        _panel(page).pick(PAIR_ID, OTHER)
        says = f"Your choice. The preferred spelling is “{LISTED}”."
        assert page.table.item(row_of(page, PAIR_ID), 3).text() == says
        assert OTHER not in _saved_names(service)

        apply(qtbot, page, [PAIR_ID])
        assert page.undo_button.isVisible(), page.message_label.text()
        assert {str(ID3(path)["TPE1"]) for path in folder.glob("*.mp3")} == {OTHER}
        assert OTHER in _saved_names(service) and PAIR_ID not in page._rows_by_key

        page.undo_button.click()
        idle(qtbot, page, lambda: "Undo restored" in page.message_label.text())
        assert {path: path.read_bytes() for path in library.rglob("*.mp3")} == before
        idle(qtbot, page)
        # The choice stays the person's until they take it back; then the pair decides again.
        assert page.select_key(PAIR_ID)
        assert page.table.item(row_of(page, PAIR_ID), 3).text() == says
        run_menu_action(qtbot, page, "remove_choice")
        idle(qtbot, page, lambda: "Removed your choice" in page.message_label.text())
        assert OTHER not in _saved_names(service)
        idle(qtbot, page)
        assert page.table.item(row_of(page, PAIR_ID), 1).text() == LISTED
        assert page.table.item(row_of(page, PAIR_ID), 3).text() == "Preferred spelling"
    finally:
        service.close()
