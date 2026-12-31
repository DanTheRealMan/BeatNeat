"""Review state badges, comparisons and album actions in the draft languages."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton
from tests.ui.test_v08xh_review_hover_card import _document, _item

from beatneat.domain.source_damage import DAMAGED_SOURCE_BADGE, OUTDATED_LABEL
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.design_system import integrity_badge, review_state_parts
from beatneat.ui.messages_review import UNDONE_AT
from beatneat.ui.review_album_dialog import ReviewAlbumDialog
from beatneat.ui.review_bulk import ReviewBulkBar
from beatneat.ui.review_hover_card import HoverChange, hover_card_content, selection_summary
from beatneat.ui.review_queue_index import review_cells
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.review_title_label import ReviewTitleLabel


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_english_states_are_only_translated_when_shown(language: str) -> None:
    source = "Ready · Filename/Path Change"
    assert review_state_parts(source)[2] == "Filename/path change"
    with using_catalog(load_catalog(language)):
        state, word, detail = review_state_parts(source)
        assert state.key == "ready"
        assert word is None  # Overriding this word would suppress the state glyph.
        assert state.word == words.LIBRARY_BADGE_READY()
        assert detail and detail != "Filename/path change"
        assert review_state_parts("No Changes")[0].word == words.LIBRARY_BADGE_UP_TO_DATE()
        assert review_state_parts("Applied · Cover waiting")[2] != "Cover waiting"
        assert review_state_parts("Approved · Cover only")[2] != "Cover only"
        undone, word, detail = review_state_parts("Undone at 14:05 · Cover kept")
        assert (undone.key, word) == ("undone", None)
        assert undone.word == UNDONE_AT(time="14:05")
        assert detail == words.QUEUE_COVER_KEPT() != "Cover kept"
        assert review_state_parts("Album Recheck Needed")[1] != "Album recheck needed"
        assert integrity_badge(DAMAGED_SOURCE_BADGE) == ("failed", words.LIBRARY_DAMAGED())
        assert integrity_badge(OUTDATED_LABEL)[1] == words.LIBRARY_INTEGRITY_OUTDATED()
        assert integrity_badge("Unknown detail") == ("not_started", "Unknown detail")
    assert review_state_parts(source)[1:] == (None, "Filename/path change")
    undone, word, detail = review_state_parts("Undone at 14:05 · Cover kept")
    assert (undone.key, undone.word, word, detail) == (
        "undone",
        "Undone at 14:05",
        None,
        "Cover kept",
    )


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_only_queue_labels_are_translated(qtbot: Any, language: str) -> None:
    model = ReviewQueueModel()
    source = (
        "Signal.mp3",
        "Cover",
        "Date",
        "Artist",
        "98%",
        "Title",
        "Ready · Metadata Changes",
        OUTDATED_LABEL,
        "Date · Cover",
        "Fingerprint · MusicBrainz",
    )
    cells = review_cells(source, None)
    model.reset_rows([0], [cells])
    with using_catalog(load_catalog(language)):
        assert model.text_for_paint(0, 1) == "Cover"
        assert model.text_for_paint(0, 2) == "Date"
        assert model.text_for_paint(0, 5) == "Title"
        assert model.text_for_paint(0, 8) == f"{words.WHY_DATE()} · {words.LIBRARY_COVER()}"
        assert model.text_for_paint(0, 9) == f"{words.LIBRARY_FINGERPRINT()} · MusicBrainz"
        spoken = model.data(model.index(0, 6), Qt.ItemDataRole.AccessibleTextRole)
        assert spoken and words.LIBRARY_BADGE_READY() in spoken
        assert (
            model.data(model.index(0, 7), Qt.ItemDataRole.AccessibleTextRole)
            == words.LIBRARY_INTEGRITY_OUTDATED()
        )
    assert model.cells == [cells]
    assert model.text_for_paint(0, 8) == source[8]


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_hover_and_long_title(qtbot: Any, language: str) -> None:
    item, document = _item(), _document()
    before = document.to_json()
    with using_catalog(load_catalog(language)):
        hover = hover_card_content(item, document)
        assert hover.check_title == words.WHY_CHECK()
        undone = _item(candidate_status="applied", apply_undone=True)
        badge = hover_card_content(undone, document).state_word
        assert badge not in ("Undone", words.LIBRARY_BADGE_APPLIED())
        assert selection_summary([undone] * 2, {}) == (words.RECOVERY_ROW_UNDONE(n=2),)
        assert HoverChange("Artist", "Track", "TRACK").difference_label != "Capitals only"
        lines = selection_summary([item] * 3, {})
        assert "3" in lines[0] and "need review" not in lines[0]
        assert document.to_json() == before
        button = QPushButton()
        qtbot.addWidget(button)
        title = ReviewTitleLabel(button)
        qtbot.addWidget(title)
        long_name = "Music {name} " * 80
        title.setText(long_name)
        assert "Show the whole title" not in button.text()
        assert title.toolTip() == long_name


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_album_actions(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, language: str
) -> None:
    monkeypatch.setattr(ReviewAlbumDialog, "_load", lambda self: None)
    with using_catalog(load_catalog(language)):
        bar = ReviewBulkBar()
        qtbot.addWidget(bar)
        bar._apply_texts(compact=False)
        assert bar.album_button.text() != "Review as album…"
        bar._apply_texts(compact=True)
        assert bar.album_button.text() == ("Álbum…" if language == "es" else "Album…")
        assert bar.album_button.accessibleName() == words.QUEUE_ALBUM_NAMED()
        album = ReviewAlbumDialog(
            tmp_path / "test.mp3",
            lambda: pytest.fail("no service"),
            approve_blocker=lambda: None,
            write_blocker=lambda: None,
        )
        qtbot.addWidget(album)
        album._album = {"tracks": [{"state": "ready"}]}
        album._update_controls()
        assert album.approve_button.text() == words.QUEUE_AGREEING_TRACKS()
        assert not album.approve_button.isEnabled()
        assert album.preview_button.text() == words.QUEUE_PREVIEW_ALBUM()
        assert album.pause_button.text() == words.LIBRARY_PAUSE()
        assert album.continue_button.text() == words.LIBRARY_RESUME()
        assert album.cancel_button.text() == words.LIBRARY_CANCEL()
