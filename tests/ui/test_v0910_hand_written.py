"""A check of earlier writes answers for the songs the person named."""

from pathlib import Path

import pytest
from tests.ui.tool_pages import idle, open_page

from beatneat.ui.selection_tools import for_tracks
from beatneat.ui.tool_catalog import ADAPTERS


@pytest.mark.parametrize("key", ["release_ids", "credits", "comment_frames"])
def test_no_selected_song_has_an_earlier_write(qtbot, key):
    songs = (Path("Songs/One.mp3"), Path("Songs/Two.mp3"))

    class Service:
        def audit(self, **options):
            assert tuple(options["paths"]) == songs
            return {"written_files_total": 0, "scanned": 0, "items": [], "summary": {}}

        audit_release_ids = audit_credits = audit_comment_frames = audit

    page, questions = open_page(qtbot, Service(), for_tracks(ADAPTERS[key], songs))
    page._view.cards["target"].cards["selected"].button.click()
    page.audit_button.click()
    idle(qtbot, page, lambda: page._audit_summary is not None)
    assert "Read all 0" not in page.note_label.text()
    assert "BeatNeat has no record of writing any file in this selection." in page.note_label.text()
    assert [row.cells[0] for row in page.visible_rows()] == [p.name for p in songs]
    for row in page.visible_rows():
        assert not row.selectable and "Not written by BeatNeat" in row.cells
        assert "never wrote" in page.adapter.why(row).text
    assert not questions and not page.apply_button.isEnabled()
