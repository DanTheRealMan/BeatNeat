"""Review shows approved field removals and carries them into the next decision."""

import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TCON, TDRC, TPOS, TRCK
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit
from pytestqt.qtbot import QtBot
from tests.ui.test_v0865_review_saved_covers import _window

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionRecord,
    decision_clears,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_bulk import summarise_selection
from beatneat.ui.review_hover_card import hover_changes
from beatneat.ui.review_queue_index import CHANGES_COLUMN

_CLEARS = ("date", "disc", "genre", "track")
type ClearedTrack = tuple[AutomationService, Path, MainWindow]


@pytest.fixture
def cleared_track(qtbot: QtBot, tmp_path: Path) -> Iterator[ClearedTrack]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-reapprove")
    service = AutomationService.open(seeded.app_paths)
    try:
        path = seeded.media_directory / "Tone.mp3"
        shutil.copyfile(seeded.source_path, path)
        tags = ID3(path)
        tags.add(TDRC(encoding=1, text=["2012-12-21"]))
        # A joined ID3v2.3 genre would normally offer separate genre chips.
        tags.add(TCON(encoding=1, text=["Ambient/Blues"]))
        tags.add(TRCK(encoding=1, text=["3/12"]))
        tags.add(TPOS(encoding=1, text=["2/4"]))
        tags.save(path, v2_version=3)
        service.scan(selected_files=[path])
        approval = service.approve_values(
            path,
            title="Test Tone",
            album="Test Tones",
            evidence_note="This test tone has no date, genre, track number or disc number.",
            clear=_CLEARS,
        )
        window = _window(qtbot, service.session_factory, tmp_path)
        try:
            window.show()
            assert window.review_queue_controller.select_review_path(path)
            qtbot.waitUntil(
                lambda: window.review_selection.candidate_id == approval["candidate_id"]
            )
            yield service, path, window
        finally:
            window.close()
    finally:
        service.close()


def _latest(service: AutomationService, path: Path) -> ReviewDecisionRecord:
    with service.session_factory() as session:
        decision = IdentificationReviewRepository(session).get_latest_decision(path)
        assert decision is not None and decision.decision == "approved"
        return decision


def test_review_shows_removals_beside_the_current_values(
    qtbot: QtBot, cleared_track: ClearedTrack
) -> None:
    _service, path, window = cleared_track
    page = window.review_page
    assert page.current_date_value.text() == "2012-12-21"
    assert page.current_track_value.text() == "3 of 12"
    assert page.current_disc_value.text() == "2 of 4"
    assert page.current_genre_chips.isVisible()
    assert not page.proposed_genre_chips.isVisible()
    proposed = (
        page.proposed_date_value,
        page.proposed_genre_value,
        page.proposed_track_value,
        page.proposed_disc_value,
    )
    for label in proposed:
        assert label.isVisible() and label.text() == "Removed"
        assert "Removed" in label.accessibleDescription()
    assert "Removed" in page.review_proposal_summary.text()
    # The same widgets now show a proposal without any removal.
    assert page.review_model.rowCount() == 2
    row = page.review_table.selectionModel().selectedRows()[0].row()
    page.review_table.selectRow(1 - row)
    qtbot.waitUntil(lambda: window.review_selection.review_path not in (path, None))
    assert all(
        label.text() != "Removed" and "Removed" not in label.accessibleDescription()
        for label in proposed
    )
    assert "Removed" not in page.review_proposal_summary.text()


def test_queue_and_hover_details_name_the_removals(cleared_track: ClearedTrack) -> None:
    service, path, window = cleared_track
    page = window.review_page
    row = page.review_table.selectionModel().selectedRows()[0].row()
    cell = page.review_model.index(row, CHANGES_COLUMN)
    changes = cell.data()
    assert "Removed" in changes
    assert all(word in changes for word in ("Date", "Genre", "Track", "Disc"))
    assert cell.data(Qt.ItemDataRole.AccessibleTextRole) == changes
    item = window.review_queue_controller.review_item_at_row(row)
    candidate_id = _latest(service, path).candidate_id
    with service.session_factory() as session:
        document = IdentificationReviewRepository(session).why_document(candidate_id)
    assert document is not None
    details = hover_changes(item, document)
    assert {change.label: change.old for change in details if change.new == "Removed"} == {
        "Date": "2012-12-21",
        "Genre": "Ambient/Blues",
        "Track": "3/12",
        "Disc": "2/4",
    }


def test_multi_selection_distinguishes_removals_from_omitted_values(
    cleared_track: ClearedTrack,
) -> None:
    _, _, window = cleared_track
    row = window.review_page.review_table.selectionModel().selectedRows()[0].row()
    item = window.review_queue_controller.review_item_at_row(row)
    other = replace(item, path="Other.mp3", cleared_fields=("date", "genre", "track"))
    summary = summarise_selection((item, other), (0, 0), threshold_percent=95)
    shared = dict(summary.shared)
    assert shared["Date"] == shared["Genre"] == shared["Track"] == "Removed"
    assert "Disc" not in shared
    assert any("Disc" in line and "Removed" in line for line in summary.differs)


@pytest.mark.parametrize("keep", ["title", "genre", "date", "track", "disc"])
def test_reapprove_retains_other_clears(
    qtbot: QtBot, cleared_track: ClearedTrack, keep: str
) -> None:
    service, path, window = cleared_track
    original = path.read_bytes()
    previous = _latest(service, path)
    assert previous.proposed_title == "Test Tone"
    assert previous.proposed_date is None and previous.proposed_genre is None
    page = window.review_page
    checkbox = getattr(page, f"lock_{keep}_field_checkbox")
    assert checkbox.isVisible() and checkbox.isEnabled()
    assert not checkbox.isChecked()
    checkbox.click()
    assert checkbox.isChecked()
    qtbot.waitUntil(page.approve_button.isEnabled)
    page.approve_button.click()
    qtbot.waitUntil(lambda: _latest(service, path).id != previous.id, timeout=10_000)
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=10_000)
    renewed = _latest(service, path)
    assert renewed.candidate_id == previous.candidate_id
    assert path.read_bytes() == original
    assert renewed.proposed_title == ("Synthetic Source" if keep == "title" else "Test Tone")
    assert renewed.proposed_album == "Test Tones"
    with service.session_factory() as session:
        assert decision_clears(session, previous.id) == _CLEARS
        remaining = decision_clears(session, renewed.id)
    assert remaining == tuple(field for field in _CLEARS if field != keep)
    assert renewed.proposed_date == ("2012-12-21" if keep == "date" else None)
    assert renewed.proposed_genre == ("Ambient/Blues" if keep == "genre" else None)
    if keep == "track":
        assert renewed.kept_release_values == {"track_number": 3, "track_total": 12}
    elif keep == "disc":
        assert renewed.kept_release_values == {"disc_number": 2, "disc_total": 4}
    else:
        assert renewed.keep_current_text_fields == {keep}


def test_edit_values_preserves_untouched_clears(qtbot: QtBot, cleared_track: ClearedTrack) -> None:
    service, path, window = cleared_track
    page = window.review_page
    previous = _latest(service, path)
    page.approve_values_action.trigger()
    editor = page.review_inline_values
    assert editor.target is not None
    for name in ("Date", "Genre", "Track", "Disc"):
        entry = window.findChild(QLineEdit, f"reviewEdit{name}")
        assert entry is not None and entry.text() == ""
        assert entry.placeholderText() == "Removed"
        assert entry.accessibleDescription() == "Removed"
    assert sorted(editor.values().clear) == list(_CLEARS)
    window.findChild(QLineEdit, "reviewEditDate").setText("2024")
    assert not window.findChild(QLineEdit, "reviewEditDate").accessibleDescription()
    editor.note.setText("The cue sheet confirms the recording year.")
    qtbot.waitUntil(page.approve_button.isEnabled)
    page.approve_button.click()
    qtbot.waitUntil(lambda: _latest(service, path).id != previous.id, timeout=10_000)
    renewed = _latest(service, path)
    assert renewed.proposed_date == "2024"
    assert renewed.proposed_genre is None
    with service.session_factory() as session:
        assert decision_clears(session, renewed.id) == ("disc", "genre", "track")


def test_inline_editor_keeps_position_removals_when_numbers_are_not_editable(
    cleared_track: ClearedTrack,
) -> None:
    _, _, window = cleared_track
    window._user_settings = window._user_settings.model_copy(
        update={"album_change_track_numbers": "keep"}
    )
    page = window.review_page
    page.lock_date_field_checkbox.click()
    page.approve_values_action.trigger()
    assert not window.findChild(QLineEdit, "reviewEditTrack").isEnabled()
    assert not window.findChild(QLineEdit, "reviewEditDisc").isEnabled()
    assert sorted(page.review_inline_values.values().clear) == ["disc", "genre", "track"]
