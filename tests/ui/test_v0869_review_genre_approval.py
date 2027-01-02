"""The Genre row must have exactly one visible proposal, including during approval feedback."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QPushButton
from pytestqt.qtbot import QtBot

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

_GENRES = (
    "Alternative Rock",
    "Indie Rock",
    "Madchester",
    "Shoegaze",
    "Progressive Electronic Rock",
)


def _window(
    qtbot: QtBot, song: Path, other: Path, *, settings: UserSettings | None = None
) -> MainWindow:
    factory = create_session_factory(create_database(song.parent / "inventory.sqlite3"))
    with factory.begin() as session:
        for path in (song, other):
            path.write_bytes(b"ID3" + bytes(64))
            stat = path.stat()
            record = InventoryRepository(session).upsert_discovered_file(
                path=path, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
            )
            row = session.get(InventoryRecordModel, record.id)
            assert row is not None
            if path == song:
                row.title = path.stem
                row.genre = (
                    "Alternative Rock;Britpop;Indie Rock;Art Pop;Pop Rock;Shoegaze;Art Rock;Lo-Fi"
                )
            proposal = CandidateProposal(
                provider="synthetic",
                provider_recording_id=path.stem,
                provider_release_id=None,
                title=f"{path.stem} Song",
                artist="Artist",
                album="Dusk",
                genre=";".join(_GENRES) if path == song else None,
                release_group_id=None,
                release_date=None,
                original_release_date=None,
                edition=None,
                source_url=None,
                confidence_score=0.9,
                rank=1,
                query_summary="synthetic",
                retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
            )
            IdentificationReviewRepository(session).replace_candidates(path, (proposal,))
    settings = settings or UserSettings(review_start_state="all", path_update_mode="keep_current")
    window = MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.resize(1500, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    return window


def _check_genre_cell(window: MainWindow, *, approved: bool) -> None:
    page = window.review_page
    chips = page.proposed_genre_chips
    editor = window.findChild(QLineEdit, "reviewEditGenre")
    assert editor is not None and editor.isHidden()
    assert chips.isVisible() and chips.selected_genres() == _GENRES
    assert page.proposed_genre_value.isHidden(), "raw genre label overlaps the chip row"
    assert page.current_genre_value.isHidden()
    assert page.current_genre_chips.isVisible()
    assert bool(page.proposed_title_value.property("approved")) == approved
    assert bool(chips.property("approved")) == approved
    buttons = chips.findChildren(QPushButton, "reviewProposedGenreChip")
    assert len(buttons) == len(_GENRES)
    assert len({button.y() for button in buttons}) > 1
    for button in buttons:
        assert button.isVisible() and chips.rect().contains(button.geometry())
    for first, second in combinations(buttons, 2):
        assert not first.geometry().intersects(second.geometry())


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("text_size", ["medium", "large"])
def test_approve_undo_and_reselect_show_only_the_wrapped_genre_chips(
    qtbot: QtBot, tmp_path: Path, theme: str, text_size: str
) -> None:
    song, other = tmp_path / "Night.mp3", tmp_path / "Day.mp3"
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    assert register_bundled_fonts().complete
    apply_appearance(app, theme, text_size)
    window = _window(qtbot, song, other)
    page = window.review_page
    queue = window.review_queue_controller

    def check_cell(*, approved: bool) -> None:
        # The chip width timer and its parent's height-for-width pass can take separate
        # event-loop turns. Require the entire cell to be correct in the same turn.
        qtbot.waitUntil(lambda: _check_genre_cell(window, approved=approved))

    assert queue.select_review_path(song)
    qtbot.waitUntil(page.approve_button.isEnabled)
    check_cell(approved=False)

    page.approve_button.click()
    qtbot.waitUntil(lambda: page.review_action_status.text().startswith("Approved"))
    check_cell(approved=True)

    # A fresh read of an approved song must match the immediate feedback, even after reflow.
    assert queue.select_review_path(other)
    assert page.proposed_genre_chips.isHidden()
    splitter = window.review_workspace.workspace_splitter
    sizes = splitter.sizes()
    splitter.setSizes((500, 700, 0))
    assert queue.select_review_path(song)
    check_cell(approved=True)
    splitter.setSizes(sizes)

    assert window.review_keyboard.trigger("undo_decision")
    qtbot.waitUntil(lambda: page.review_action_status.text().startswith("Decision undone"))
    check_cell(approved=False)

    page.lock_genre_field_checkbox.click()
    window.review_fields_controller.show_selected_approval_feedback()
    assert page.lock_genre_field_checkbox.isChecked()
    assert page.proposed_genre_value.isVisible()
    assert page.proposed_genre_value.text() == "; ".join(_GENRES)
    assert page.proposed_genre_chips.isHidden()
    assert not page.proposed_genre_chips.isEnabled()
    assert not page.proposed_genre_chips.property("approved")

    assert queue.select_review_path(other)
    assert page.proposed_genre_chips.isHidden()
    assert queue.select_review_path(song)
    check_cell(approved=False)

    page.approve_values_action.trigger()
    editor = window.findChild(QLineEdit, "reviewEditGenre")
    assert editor is not None and editor.isVisible()
    assert page.proposed_genre_chips.isHidden() and page.proposed_genre_value.isHidden()
    page.review_inline_values.cancel_button.click()
    check_cell(approved=False)


def test_cancel_edits_restores_keep_boxes_only_for_the_edited_song(
    qtbot: QtBot, tmp_path: Path
) -> None:
    song, other = tmp_path / "Night.mp3", tmp_path / "Day.mp3"
    settings = UserSettings(field_policy_title="fill_if_empty", path_update_mode="keep_current")
    window = _window(qtbot, song, other, settings=settings)
    page = window.review_page
    editor = page.review_inline_values
    queue = window.review_queue_controller
    title, genre = page.lock_title_field_checkbox, page.lock_genre_field_checkbox
    keeps = [
        box
        for box in window.review_workspace.inspector_panel.findChildren(QCheckBox)
        if box.objectName().endswith("FieldCheckBox")
    ]
    assert title in keeps and genre in keeps

    # Changing songs already closes the editor. A late Cancel must not enable a title
    # the new song's policy keeps, or disable a title the policy permits.
    assert queue.select_review_path(other)
    assert title.isEnabled()
    for path in (song, other, song):
        page.approve_values_action.trigger()
        assert editor.cancel_button.isVisible()
        assert queue.select_review_path(path)
        assert editor.target is None and not editor.cancel_button.isVisible()
        window.review_approvals_controller.cancel_inline_values()
        assert title.isEnabled() == (path == other)
        assert genre.isEnabled()

    assert title.property("policyLocked") is True and title.isChecked()
    before = {box.objectName(): box.isEnabled() for box in keeps}
    page.approve_values_action.trigger()
    assert editor.cancel_button.isVisible() and not genre.isEnabled()
    editor.cancel_button.click()
    assert editor.target is None
    assert {box.objectName(): box.isEnabled() for box in keeps} == before
    genre.click()
    assert genre.isChecked() and not page.proposed_genre_chips.isEnabled()
    assert title.isChecked() and not title.isEnabled()
