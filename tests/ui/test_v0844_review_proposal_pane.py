"""Synthetic desktop regressions for the Review proposal pane."""

from __future__ import annotations

import threading
from dataclasses import replace
from pathlib import Path

import pytest
from mutagen.id3 import ID3, TIT2
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton, QWidget
from pytestqt.qtbot import QtBot
from sqlalchemy import event, select
from tests.ui.test_main_window import _seed_review_candidate
from tests.unit.audio.duration_header_fixtures import vbr_frames

from beatneat.application.evidence_confidence import FIELDS, EvidenceConfidence
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

LONG_TITLE = "A long rain-soaked walk through the salt marsh under a midnight sky " * 5
GENRES = (
    "Indie Pop",
    "Dream Pop",
    "Ambient",
    "Folk Rock",
    "Power Pop",
    "Baroque Pop",
    "Post Rock",
    "Jazz Rock",
)


@pytest.fixture
def pane_window(qtbot: QtBot, tmp_path: Path, request: pytest.FixtureRequest) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "Music" / "Preview.mp3"
    song.parent.mkdir()
    song.write_bytes(vbr_frames())
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.save(song)
    case = getattr(request, "param", "")
    title = {
        "long title": LONG_TITLE.strip(),
        "capitalization": "Wind of Spring",
    }.get(case, "New title")
    inventory_id, _ = _seed_review_candidate(
        factory,
        song,
        title=title,
        artist="Example of Band" if case == "capitalization" else "Artist",
        album="Aster Sessions",
        release_date="2020",
        original_release_date="2020" if case == "dated source" else None,
        confidence_score=0.97,
        include_alternative=True,
        genre={
            "genres": ";".join(GENRES),
            "viewport": "Dream Pop",
            "same genres": "Dream Pop;Ambient",
        }.get(case),
    )
    with factory() as session:
        row = session.get(InventoryRecordModel, inventory_id)
        assert row is not None
        stat = song.stat()
        row.size_bytes, row.modified_time_ns = stat.st_size, stat.st_mtime_ns
        row.title = "Wind Of Spring" if case == "capitalization" else "Old title"
        if case == "capitalization":
            row.artist = "Example of Band"
        row.album = "Home Mixes"
        row.album_artist = "Example Of Band" if case == "capitalization" else "Various Artists"
        row.track_number = 3
        row.track_total = 12
        row.disc_number = 2
        row.disc_total = 3
        row.date = "2020-02-04" if case in {"retained date", "dated source"} else "2018"
        row.genre = {"genres": "Jazz Rock", "same genres": "Dream Pop; Ambient"}.get(case)
        for candidate in session.scalars(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.inventory_record_id == inventory_id
            )
        ):
            if case == "dated source" and candidate.rank == 1:
                candidate.release_date = "2020-03-06"
            if case == "capitalization" and candidate.rank == 1:
                candidate.album_artist = "Example of Band"
            candidate.release_track_number = 1
            candidate.release_track_total = 9
            candidate.release_disc_number = 1
            candidate.release_disc_total = 1
            candidate.evidence_confidence = 0.94 if candidate.rank == 1 else 0.78
            candidate.evidence_confidence_json = (
                EvidenceConfidence(
                    values=dict.fromkeys(FIELDS, 0.98),
                    supports=dict.fromkeys(FIELDS, ("fingerprint",)),
                    contradicts=dict.fromkeys(FIELDS, ()),
                    model="synthetic",
                ).json()
                if candidate.rank == 1
                else None
            )
        session.commit()
    settings = UserSettings(
        field_policy_date="never_change" if case == "policy" else "propose",
        research_confidence_routing="calibrated" if case == "calibrated" else "score",
        research_confidence_threshold_percent=85,
        research_hard_track_threshold="below_90",
    )
    window = MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    expected_date = {"retained date": "2020-02-04", "dated source": "2020-03-06"}.get(case, "2020")
    qtbot.waitUntil(lambda: window.review_page.proposed_date_value.text() == expected_date)
    return window


def test_pane_header_exposes_release_and_evidence_above_the_fields(pane_window: MainWindow) -> None:
    page = pane_window.review_page
    workspace = pane_window.review_workspace
    header = workspace.findChild(QWidget, "reviewProposalHeader")
    assert workspace.inspector_toggle_button.parentWidget() is header
    assert workspace.inspector_toggle_button.text() == "Evidence (E)"
    assert page.review_candidate_combo.isVisible()
    assert workspace.inspector_panel.isAncestorOf(page.review_candidate_combo)
    assert (
        workspace.proposal_scroll.horizontalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )


def test_keep_current_title_leaves_the_proposal_visible(pane_window: MainWindow) -> None:
    page = pane_window.review_page
    assert page.current_title_value.text() == "Old title"
    assert page.proposed_title_value.text() == "New title"
    page.lock_title_field_checkbox.click()
    assert page.lock_title_field_checkbox.isChecked()
    assert page.proposed_title_value.isVisible()
    assert page.proposed_title_value.text() == "New title"


@pytest.mark.parametrize("pane_window", ["retained date"], indirect=True)
def test_a_finer_file_date_is_not_a_changed_row(pane_window: MainWindow) -> None:
    page = pane_window.review_page
    assert page.current_date_value.text() == page.proposed_date_value.text() == "2020-02-04"
    assert not page.proposed_date_value.property("changed")
    assert page.lock_date_field_checkbox.isHidden()


@pytest.mark.parametrize("pane_window", ["dated source"], indirect=True)
def test_a_different_sourced_date_is_available_without_losing_keep(
    pane_window: MainWindow,
) -> None:
    page = pane_window.review_page
    combo = pane_window.findChild(QComboBox, "reviewProposedDateChoices")
    assert combo is None or combo.isHidden()
    assert page.current_date_value.text() == "2020-02-04"
    assert page.proposed_date_value.isVisible()
    assert page.proposed_date_value.text() == "2020-03-06"
    assert page.lock_date_field_checkbox.isVisible()
    assert not page.lock_date_field_checkbox.isChecked()
    item = pane_window._review_items[0]
    candidate = pane_window.review_selection.candidates[0]
    fields = pane_window.review_fields_controller
    assert fields.effective_review_values(item, candidate)[-1] == "2020-03-06"
    page.lock_date_field_checkbox.click()
    assert fields.effective_review_values(item, candidate)[-1] == "2020-02-04"
    page.lock_date_field_checkbox.click()
    assert fields.effective_review_values(item, candidate)[-1] == "2020-03-06"


@pytest.mark.parametrize("pane_window", ["dated source"], indirect=True)
def test_review_date_and_refresh_ignore_the_combo_caption(pane_window: MainWindow) -> None:
    fields = pane_window.review_fields_controller
    item = pane_window._review_items[0]
    candidates = pane_window.review_selection.candidates
    candidate = replace(
        candidates[0], original_release_date="2020-03-06", date_evidence=("2020-05-04",)
    )
    candidates[0] = candidate
    fields.refresh_review_field_presentation(item, candidate)
    combo = pane_window.findChild(QComboBox, "reviewProposedDateChoices")
    assert combo is not None and combo.count() == 2
    combo.setCurrentIndex(1)
    combo.setItemText(1, "Glimble")
    assert fields.effective_review_values(item, candidate)[-1] == "2020-05-04"
    fields.refresh_review_field_presentation(item, candidate)
    assert combo.currentIndex() == 1
    assert fields.review_date_choice(candidate) == "2020-05-04"


@pytest.mark.parametrize("pane_window", ["capitalization"], indirect=True)
def test_capitalization_rows_offer_keep_and_record_current_spelling(
    pane_window: MainWindow, qtbot: QtBot
) -> None:
    page = pane_window.review_page
    for value, keep in (
        (page.proposed_title_value, page.lock_title_field_checkbox),
        (page.proposed_album_artist_value, page.lock_album_artist_field_checkbox),
    ):
        assert value.property("differenceLabel") == "Capitals only"
        assert value.accessibleDescription() == "Capitals only"
        assert keep.isVisible()
        keep.click()

    item = pane_window._review_items[0]

    def approval():
        with pane_window._session_factory() as session:
            return IdentificationReviewRepository(session).get_approved_decision(
                Path(item.path), item.top_candidate_id
            )

    page.approve_button.click()
    qtbot.waitUntil(lambda: approval() is not None, timeout=30_000)
    recorded = approval()
    assert recorded is not None
    assert recorded.proposed_title == "Wind Of Spring"
    assert recorded.kept_release_values["album_artist"] == "Example Of Band"


@pytest.mark.parametrize("pane_window", ["same genres"], indirect=True)
def test_genres_with_the_same_chips_are_not_a_changed_row(pane_window: MainWindow) -> None:
    page = pane_window.review_page
    assert not page.proposed_genre_value.property("changed")
    assert page.proposed_genre_chips.isHidden()
    assert page.lock_genre_field_checkbox.isHidden()


def test_primary_values_and_covers_fit_within_the_narrow_pane(pane_window: MainWindow) -> None:
    page = pane_window.review_page
    assert page.current_title_value.geometry().left() < page.proposed_title_value.geometry().left()
    assert page.current_title_value.geometry().top() == page.proposed_title_value.geometry().top()
    assert page.current_cover_art_preview.width() == page.proposed_cover_art_preview.width() == 120
    current = page.current_cover_art_preview.mapToGlobal(
        page.current_cover_art_preview.rect().center()
    )
    proposed = page.proposed_cover_art_preview.mapToGlobal(
        page.proposed_cover_art_preview.rect().center()
    )
    assert current.x() < proposed.x()
    assert current.y() == proposed.y()


@pytest.mark.parametrize("theme", ["midnight", "light"])
@pytest.mark.parametrize("size", [(1366, 768), (1920, 1080)])
@pytest.mark.parametrize("pane_window", ["viewport"], indirect=True)
def test_fields_and_keyboard_controls_fit_at_supported_sizes(
    pane_window: MainWindow, qtbot: QtBot, theme: str, size: tuple[int, int]
) -> None:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    assert register_bundled_fonts().complete
    apply_appearance(application, theme, "medium")
    pane_window.resize(*size)
    QApplication.processEvents()
    page = pane_window.review_page
    workspace = pane_window.review_workspace
    viewport = workspace.proposal_scroll.viewport()
    genre = page.proposed_genre_chips.findChild(QPushButton, "reviewProposedGenreChip")
    assert genre is not None
    for control in (
        page.current_title_value,
        page.proposed_album_artist_value,
        page.proposed_track_value,
        page.proposed_disc_value,
        genre,
    ):
        point = control.mapTo(viewport, control.rect().bottomLeft())
        assert viewport.rect().contains(point), (control.objectName(), point, viewport.size())
    assert workspace.proposal_scroll.horizontalScrollBar().maximum() == 0
    header_evidence = workspace.inspector_toggle_button
    header_evidence.setFocus()
    qtbot.keyClick(header_evidence, Qt.Key.Key_Space)
    assert workspace.evidence_visible
    qtbot.keyClick(header_evidence, Qt.Key.Key_E)
    assert not workspace.evidence_visible


@pytest.mark.parametrize("pane_window", ["policy"], indirect=True)
def test_policy_and_album_reason_are_visible_and_link_to_settings(pane_window: MainWindow) -> None:
    page = pane_window.review_page
    assert page.proposed_date_value.text() == "2020"
    assert page.lock_date_field_checkbox.isHidden()
    date_reason = pane_window.findChild(QLabel, "datePolicyReason")
    album_reason = pane_window.findChild(QLabel, "albumPolicyReason")
    assert date_reason is not None and date_reason.isVisible()
    assert album_reason is not None and album_reason.isVisible()
    assert "Never change" in date_reason.text()
    assert "Keep the album" in album_reason.text()
    assert date_reason.textInteractionFlags() & Qt.TextInteractionFlag.LinksAccessibleByKeyboard
    date_reason.linkActivated.emit("policy")
    assert pane_window.navigation.currentRow() == Workspace.SETTINGS


@pytest.mark.parametrize("pane_window", ["long title"], indirect=True)
def test_long_title_can_expand_from_the_keyboard_and_fold_again(
    pane_window: MainWindow, qtbot: QtBot
) -> None:
    value = pane_window.review_page.proposed_title_value
    toggle = pane_window.findChild(QPushButton, "reviewWholeTitleButton")
    assert toggle is not None and toggle.isVisible()
    assert toggle.text() == f"Show the whole title ({len(LONG_TITLE.strip())} characters)"
    assert value.text().endswith("…")
    toggle.setFocus()
    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    assert value.text() == LONG_TITLE.strip()
    qtbot.waitUntil(lambda: value.height() >= value.heightForWidth(value.width()))
    qtbot.keyClick(toggle, Qt.Key.Key_Space)
    assert value.text().endswith("…")


@pytest.mark.parametrize(
    ("pane_window", "top", "other", "mode"),
    [("", "97%", "84%", "Research score"), ("calibrated", "84%", "78%", "Calibrated confidence")],
    indirect=["pane_window"],
)
def test_the_chosen_confidence_agrees_in_the_queue_picker_and_why(
    pane_window: MainWindow,
    top: str,
    other: str,
    mode: str,
) -> None:
    page = pane_window.review_page
    label = pane_window.findChild(QLabel, "reviewProposalConfidence")
    assert label is not None
    assert label.text().startswith(top)
    assert f"{mode} (your threshold " in label.toolTip()
    assert str(page.review_model.index(0, 4).data()) == top
    assert top in page.review_candidate_combo.itemText(0)
    pane_window.review_workspace.set_why_expanded(True)
    assert page.review_why_panel.song_meter.value.text() == top
    assert page.review_why_panel.album_meter.isHidden()
    page.review_candidate_combo.setCurrentIndex(1)
    assert label.text() == f"{other} · Needs review"
    assert other in page.review_candidate_combo.itemText(1)
    assert page.review_why_panel.song_meter.value.text() == other


def test_release_keeps_are_independent_and_survive_a_selection_reload(
    pane_window: MainWindow,
) -> None:
    page = pane_window.review_page
    assert page.current_album_artist_value.text() == "Various Artists"
    assert page.current_track_value.text() == "3 of 12"
    assert page.proposed_track_value.text() == "1 of 9"
    assert page.current_disc_value.text() == "2 of 3"
    assert page.proposed_disc_value.text() == "1 of 1"
    page.lock_album_artist_field_checkbox.click()
    page.lock_track_field_checkbox.click()
    assert page.proposed_album_artist_value.text() == "Artist"
    assert page.proposed_track_value.text() == "1 of 9"
    path = pane_window.review_selection.review_path
    candidate_id = pane_window.review_selection.candidate_id
    page.approve_button.click()
    with pane_window._session_factory() as session:
        approval = IdentificationReviewRepository(session).get_approved_decision(path, candidate_id)
        assert approval is not None
        assert approval.kept_release_values == {
            "album_artist": "Various Artists",
            "track_number": 3,
            "track_total": 12,
        }
    page.review_table.clearSelection()
    pane_window.review_queue_controller.set_review_state_filter("approved")
    assert pane_window.review_queue_controller.select_review_path(path)
    assert page.lock_album_artist_field_checkbox.isChecked()
    assert page.lock_track_field_checkbox.isChecked()
    assert not page.lock_disc_field_checkbox.isChecked()


@pytest.mark.parametrize("pane_window", ["genres"], indirect=True)
def test_genre_chips_wrap_and_save_the_reviewers_subset(
    pane_window: MainWindow, qtbot: QtBot
) -> None:
    page = pane_window.review_page
    chips = pane_window.findChildren(QPushButton, "reviewProposedGenreChip")
    assert len(chips) == 8
    assert len({chip.y() for chip in chips}) > 1
    assert all(chip.geometry().right() < chip.parentWidget().width() for chip in chips)
    for chip in chips:
        chip.click()
    assert "keeping Jazz Rock" in page.review_genre_choice_note.text()
    assert "Restore proposed genres" in page.review_genre_choice_note.text()
    page.review_genre_choice_note.linkActivated.emit("restore")
    assert page.review_genre_choice_note.isHidden()
    chip = next(chip for chip in chips if chip.accessibleName() == "Remove Dream Pop")
    chip.setFocus()
    qtbot.keyClick(chip, Qt.Key.Key_Space)
    assert chip.accessibleName() == "Put back Dream Pop"
    assert chip.isVisible()
    path = pane_window.review_selection.review_path
    candidate_id = pane_window.review_selection.candidate_id
    page.approve_button.click()
    with pane_window._session_factory() as session:
        approval = IdentificationReviewRepository(session).get_approved_decision(path, candidate_id)
        assert approval is not None and approval.proposed_genre is not None
        assert "Dream Pop" not in approval.proposed_genre
        assert "Indie Pop" in approval.proposed_genre


@pytest.mark.parametrize("keep_empty_album_artist", [False, True])
def test_inline_manual_approval_requires_a_note_and_keeps_the_chosen_proposal(
    qtbot: QtBot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    keep_empty_album_artist: bool,
) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-edit-proposal")
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: seeded.app_paths))
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    if keep_empty_album_artist:
        tags = ID3(seeded.source_path)
        tags.delall("TPE2")
        tags.save(seeded.source_path)
        stat = seeded.source_path.stat()
    with factory.begin() as session:
        candidate = session.get(IdentificationCandidateModel, seeded.candidate_id)
        assert candidate is not None
        if keep_empty_album_artist:
            inventory = session.get(InventoryRecordModel, candidate.inventory_record_id)
            assert inventory is not None
            inventory.album_artist = None
            inventory.size_bytes, inventory.modified_time_ns = stat.st_size, stat.st_mtime_ns
            run = session.get(IdentificationRunModel, candidate.identification_run_id)
            assert run is not None
            run.source_size_bytes, run.source_modified_time_ns = stat.st_size, stat.st_mtime_ns
        candidate.title = "Selected release title"
        candidate.album = "Selected release album"
        candidate.artist = "Selected release artist"
        candidate.provider_release_id = "synthetic-catalog-release"
        candidate.release_group_id = None
        candidate.genre = "Dream Pop"
        candidate.composer = "Aster Gale"
        candidate.producer = "Juniper Dale"
        candidate.publisher = "Coast Records"
        candidate.release_track_number = 7
        candidate.release_track_total = 12
    pane_window = MainWindow(factory, cache_dir=seeded.app_paths.cache_dir)
    qtbot.addWidget(pane_window)
    pane_window.resize(1366, 768)
    pane_window.show()
    pane_window.navigation.setCurrentRow(Workspace.REVIEW)
    page = pane_window.review_page
    pane_window.review_queue_controller.select_review_path(seeded.source_path)
    path = pane_window.review_selection.review_path
    assert path is not None
    original = path.read_bytes()
    reviewed_candidate_id = pane_window.review_selection.candidate_id
    if keep_empty_album_artist:
        assert page.current_album_artist_value.text() == "—"
        page.lock_album_artist_field_checkbox.click()
        assert page.lock_album_artist_field_checkbox.isChecked()
        page.lock_track_field_checkbox.click()
        assert page.lock_track_field_checkbox.isChecked()
    page.approve_values_action.trigger()
    title = pane_window.findChild(QLineEdit, "reviewEditTitle")
    note = pane_window.findChild(QLineEdit, "reviewEditEvidenceNote")
    assert title is not None and title.isVisible()
    assert note is not None and note.isVisible()
    assert title.text() == "Selected release title"
    assert page.approve_button.text() == "Approve with my values"
    artist = pane_window.findChild(QLineEdit, "reviewEditArtist")
    assert artist is not None
    pane_window.activateWindow()
    qtbot.waitUntil(pane_window.isActiveWindow)
    title.setFocus()
    qtbot.waitUntil(title.hasFocus)
    qtbot.keyClick(title, Qt.Key.Key_Tab)
    assert artist.hasFocus(), QApplication.focusWidget()
    statements = []

    def remember(_conn, _cursor, statement, *_rest):
        # Typing reads nothing on the GUI thread. 0.8.64: the start-up count of the recovery
        # folder (2 s after the window is built) reads the journals' mark on its worker, and
        # under the matrix's load that read fell inside this typing (matrix 0864k, qt-4).
        if threading.current_thread() is threading.main_thread():
            statements.append(statement)

    engine = factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", remember)
    try:
        title.selectAll()
        qtbot.keyClicks(title, "Confirmed version")
        assert not page.approve_button.isEnabled()
        assert "Evidence note" in page.review_operator_guidance.text()
        qtbot.keyClicks(note, "The printed sleeve credits this version.")
        assert "Evidence note" not in page.review_operator_guidance.text()
    finally:
        event.remove(engine, "before_cursor_execute", remember)
    assert not statements
    assert page.approve_button.isEnabled()
    queue = pane_window.review_queue_controller
    reload_review = queue.reload_review_queue
    refreshes = []

    def remember_refresh(**options):
        refreshes.append(options.get("changed_paths"))
        reload_review(**options)

    monkeypatch.setattr(queue, "reload_review_queue", remember_refresh)
    page.approve_button.click()
    assert refreshes == [(path,)]
    with pane_window._session_factory() as session:
        reviews = IdentificationReviewRepository(session)
        current = reviews.list_current_candidates(path, limit=10)
        approved = reviews.get_approved_decision(path, current[0].id)
        assert approved is not None and approved.provider == "manual-values"
        assert approved.proposed_title == "Confirmed version"
        assert approved.proposed_album == "Selected release album"
        assert approved.proposed_artist == "Selected release artist"
        assert approved.proposed_genre == "Dream Pop"
        assert approved.proposed_composer == "Aster Gale"
        assert approved.proposed_producer == "Juniper Dale"
        assert approved.proposed_publisher == "Coast Records"
        if keep_empty_album_artist:
            assert approved.kept_release_values == {
                "album_artist": None,
                "track_number": 1,
                "track_total": 1,
            }
            assert current[0].album_artist is None
            assert current[0].release_track_number == 1
        assert "The printed sleeve credits this version." in current[0].query_summary
        assert reviewed_candidate_id is not None
        assert reviewed_candidate_id in current[0].query_summary
    assert path.read_bytes() == original
