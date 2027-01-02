"""0.8.58: the workbench.

The title row's state segment and progress line, the filters rail with live counts and the chips
above the list, every sortable column with the Columns menu, the search box "/" focuses, the
floating bulk bar and the right column's summary of several rows, the one amber bar, Kept and
Skipped, and the K key. The pipeline band, its Next best action, the queue's tabs and the
key-hint block are gone; what they did is reachable from the segment, the rail and More.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QApplication, QLabel, QTabBar
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.ui_state_repository import ReviewColumnsStateRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_keys import KEYS_HINT, REVIEW_KEYS, key_text
from beatneat.ui.review_page import KEPT_PAGE, PROPOSALS_PAGE
from beatneat.ui.review_queue_index import CHANGES_COLUMN, CONFIDENCE_COLUMN, EVIDENCE_COLUMN
from beatneat.ui.review_queue_model import REVIEW_HEADERS, REVIEW_HIDDEN_COLUMNS

# Keep real title edits without flagging five different recordings.
# (file title, current album, proposed title, proposed album, confidence, has a cover)
_ROWS = (
    ("Ember Seasons", None, "Ember Season", "Glasshouse", 0.97, False),
    ("Lantern Bays", None, "Lantern Bay", "Glasshouse", 0.96, True),
    ("Copper Skies", "Glasshouse", "Copper Sky", "Glasshouse", 0.62, True),
    ("Gravel Hymns", "Back Roads", "Gravel Hymn", "Back Roads", 0.91, True),
    ("Midnight Diners", "Back Roads", "Midnight Diner", "Back Roads", 0.58, False),
)


def _library(tmp_path: Path) -> tuple[SessionFactory, list[Path]]:
    library = tmp_path / "library"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    paths = []
    for index, (file_title, current_album, title, album, score, cover) in enumerate(_ROWS):
        path = library / "Artist" / f"{index:02d} {file_title}.mp3"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"ID3" + b"\x00" * 64)
        _seed_review_candidate(
            factory,
            path,
            title=title,
            artist="Artist",
            album=album,
            confidence_score=score,
            current_album=current_album,
            # 0.8.60: only a registered proposal provider's confidence counts.
            provider="acoustid+musicbrainz",
        )
        with factory() as session:
            InventoryRepository(session).mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=file_title,
                artist="Artist",
                album=current_album,
                album_artist=None,
                track_number=index + 1,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=1 if cover else 0,
                duration_seconds=180.0,
                bitrate=320000,
                sample_rate=44100,
                channels=2,
            )
            session.commit()
        paths.append(path)
    return factory, paths


def _window(qtbot: Any, factory: SessionFactory, **settings: Any) -> MainWindow:
    window = MainWindow(factory, user_settings=UserSettings(**settings))
    qtbot.addWidget(window)
    window.resize(1500, 900)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(10)
    return window


def _shown_titles(window: MainWindow) -> list[str]:
    model = window.review_page.review_model
    return [str(model.item(row, 2).text()) for row in range(model.rowCount())]  # type: ignore[union-attr]


def _select_rows(window: MainWindow, rows: list[int]) -> None:
    table = window.review_page.review_table
    model = window.review_page.review_model
    selection = table.selectionModel()
    selection.clearSelection()
    for row in rows:
        selection.select(
            model.index(row, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )


def test_the_header_has_the_state_segment_progress_and_identify_more(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    workspace = window.review_workspace
    segment = workspace.state_segment
    assert workspace.filter_chips is segment
    assert [button.text() for button in segment.buttons.values()] == [
        "To decide 5",
        "Approved 0",
        "Applied 0",
        "Kept 0",
        "Skipped 0",
    ]
    assert segment.current() == "decide"  # Review opens on To decide (the default)
    progress = workspace.progress
    assert progress.decided_label.text() == "0 of 5 decided"
    # The pipeline band, its Next best action, the steps toggle and the key-hint block are gone.
    assert not hasattr(workspace, "pipeline_ribbon")
    assert not hasattr(window.review_page, "review_pipeline_ribbon")
    assert window.findChild(QLabel, "reviewKeysHintLabel") is None
    assert workspace.findChild(QLabel, "reviewKeyHintsTitle") is None
    assert not hasattr(workspace, "steps_toggle_button")
    # The queue's tabs are gone: their pages stay behind a hidden tab bar.
    assert window.review_page.review_queue_tabs.findChild(QTabBar).isHidden()
    # Identify more… opens Library with the tracks ready for provider lookup.
    workspace.identify_button.click()
    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert window.library_page.inventory_pipeline_filter.currentData() == "ready_to_identify"


def test_the_state_segment_filters_and_shows_every_state_when_chosen_again(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory, backup_directory=str(tmp_path / "Recovery"))
    queue = window.review_queue_controller
    assert queue.select_review_path(paths[0])
    window.review_page.approve_button.click()
    segment = window.review_workspace.state_segment
    assert segment.buttons["approved"].text() == "Approved 1"
    assert window.review_workspace.progress.decided_label.text() == "1 of 5 decided"
    segment.buttons["approved"].click()
    assert window._review_state_filter == "approved"
    assert _shown_titles(window) == ["Ember Season"]
    segment.buttons["approved"].click()  # chosen again: every state
    assert window._review_state_filter == "all"
    assert len(_shown_titles(window)) == 5
    # The amber bar: one bar with Review the N and Apply N changes….
    bar = window.review_workspace.apply_bar
    assert bar.summary_label.text() == "Approved files: 1 ready to write"
    assert bar.show_button.text() == "Review the 1"
    assert bar.apply_button.text() == "Apply 1 change…"
    assert "Ctrl+Enter" in bar.apply_button.toolTip()
    bar.show_button.click()
    assert segment.current() == "approved"


def test_the_rail_filters_combine_and_its_counts_follow(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_page
    rail = page.review_filters_rail
    queue = window.review_queue_controller
    cover = rail.entries["change:cover"]
    low = rail.entries["issue:low"]
    assert cover.count.text() == "2"  # two files have no cover
    assert low.count.text() == "2"  # 62 % and 58 % are below the 85 % threshold
    cover.click()
    assert queue.review_facets == frozenset({"change:cover"})
    assert sorted(_shown_titles(window)) == ["Ember Season", "Midnight Diner"]
    # Counts follow the other groups' choices; the chip mirrors the choice.
    assert low.count.text() == "1"
    assert list(page.review_filter_chip_row.chips) == ["change:cover"]
    low.click()  # AND across groups
    assert _shown_titles(window) == ["Midnight Diner"]
    rail.entries["change:title"].click()  # OR within a group
    assert sorted(_shown_titles(window)) == ["Copper Sky", "Midnight Diner"]
    assert window.review_page.review_filter_count.text() == "2 of 5 proposals"
    # A chip's ✕ removes its filter; Clear filters clears them all.
    page.review_filter_chip_row.chips["issue:low"].click()
    assert "issue:low" not in queue.review_facets
    assert not low.isChecked()
    page.clear_review_filter_button.click()
    assert queue.review_facets == frozenset()
    assert page.review_filter_chip_row.isHidden()
    assert len(_shown_titles(window)) == 5
    # Saved queues and access to named filter presets.
    rail.entries["queue:look"].click()
    assert sorted(_shown_titles(window)) == ["Copper Sky", "Midnight Diner"]
    assert rail.save_button.isEnabled()
    assert "reopen a saved preset" in rail.save_button.toolTip()


def test_every_column_sorts_and_the_columns_menu_shows_the_others(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.resize(1920, 1080)
    qtbot.wait(50)
    page = window.review_page
    header = page.review_header
    assert REVIEW_HEADERS == (
        "File",
        "Artist",
        "Title",
        "Album",
        "Confidence",
        "Provider",
        "State",
        "Integrity",
        "Changes",
        "Evidence",
    )
    shown = [
        REVIEW_HEADERS[header.logicalIndex(visual)]
        for visual in range(header.count())
        if not header.isSectionHidden(header.logicalIndex(visual))
    ]
    assert shown[:4] == ["Title", "Artist", "Album", "Changes"]
    assert {header.isSectionHidden(column) for column in REVIEW_HIDDEN_COLUMNS} == {True}
    menu = page.review_column_menu()
    actions = {action.text(): action for action in menu.actions() if action.isCheckable()}
    assert set(actions) == set(REVIEW_HEADERS)
    assert not actions["Title"].isEnabled()  # it holds the select-all box
    actions["Evidence"].setChecked(True)
    assert not header.isSectionHidden(EVIDENCE_COLUMN)
    # Header clicks sort, the new Changes column too.
    window.review_page.review_table.sortByColumn(CHANGES_COLUMN, Qt.SortOrder.AscendingOrder)
    model = page.review_model
    texts = [model.item(row, CHANGES_COLUMN).text() for row in range(model.rowCount())]  # type: ignore[union-attr]
    assert texts == sorted(texts)
    assert all(text for text in texts)
    window.review_page.review_table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    assert _shown_titles(window) == sorted(_shown_titles(window), reverse=True)


def test_slash_searches_and_the_keys_hint_shows_once(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_page
    page.review_table.setFocus()
    assert window.review_keyboard.trigger("search")
    assert QApplication.focusWidget() is page.review_search_box
    assert {key.keys for key in REVIEW_KEYS} >= {("/",), ("K",), ("P",), ("A",), ("S",)}
    # 0.8.65: no line of keys; once, the hint to press ?.
    line = window.job_surface_controller.review_keys_line
    assert not line.isHidden()
    assert line.text() == KEYS_HINT
    window.navigation.setCurrentRow(Workspace.HOME)
    assert line.isHidden()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert line.isHidden()


def test_several_rows_show_the_bulk_bar_and_the_summary(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    window.resize(1920, 1080)
    qtbot.wait(20)
    page = window.review_page
    workspace = window.review_workspace
    _select_rows(window, [0, 1, 2])
    bar = page.review_bulk_bar
    assert not bar.isHidden()
    assert bar.count_label.text() == "3 selected"
    assert bar.approve_button.text() == "Approve 3"
    assert bar.keep_button.text() == "Keep 3 as is"
    assert bar.skip_button.text() == "Skip 3"
    assert bar.album_button.isHidden()  # Album mode is off by default
    assert workspace.summary_shown and workspace.proposal_scroll.isHidden()
    summary = workspace.selection_summary
    assert summary.heading.text() == "Proposal · 3 tracks"
    assert "of 3 are confident" in summary.confidence_label.text()
    # Skip 3: they wait under Skipped.
    bar.skip_button.click()
    segment = workspace.state_segment
    assert segment.buttons["skipped"].text() == "Skipped 3"
    segment.buttons["skipped"].click()
    assert len(_shown_titles(window)) == 3
    segment.buttons["skipped"].click()
    # One row: the Proposal and Why cards again, no bulk bar.
    page.review_table.selectRow(0)
    assert not workspace.summary_shown and not workspace.proposal_scroll.isHidden()
    assert bar.isHidden()
    # A narrow list gets the short labels; the bar's ✕ clears the selection.
    _select_rows(window, [0, 1])
    bar.place(bar.count_label)  # far narrower than the bar
    assert bar.count_label.isHidden() and bar.keep_button.text() == "Keep 2"
    assert bar.keep_button.accessibleName() == "Keep 2 as is"
    page.place_bulk_bar()
    assert bar.keep_button.text() == "Keep 2 as is"
    bar.clear_button.click()
    assert not page.review_table.selectionModel().hasSelection()


def test_approve_the_ones_that_agree(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    titles = _shown_titles(window)
    rows = [titles.index(name) for name in ("Ember Season", "Lantern Bay", "Copper Sky")]
    _select_rows(window, sorted(rows))
    summary = window.review_workspace.selection_summary
    assert summary.look_box.isVisibleTo(summary)
    assert summary.approve_agreeing_button.text() == "Approve the 2 that agree"
    summary.approve_agreeing_button.click()
    assert window.review_workspace.state_segment.buttons["approved"].text() == "Approved 2"


def test_k_keeps_as_is_and_kept_lists_the_track(qtbot: Any, tmp_path: Path) -> None:
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    queue = window.review_queue_controller
    assert queue.select_review_path(paths[4])
    assert window.review_keyboard.trigger("keep")
    segment = window.review_workspace.state_segment
    assert segment.buttons["kept"].text() == "Kept 1"
    assert "Midnight Diner" not in _shown_titles(window)
    segment.buttons["kept"].click()
    page = window.review_page
    assert page.review_queue_tabs.currentIndex() == KEPT_PAGE
    assert not page.review_list_header.isHidden()
    kept = page.review_kept_view
    assert [Path(track.path).name for track in kept.tracks] == [paths[4].name]
    assert kept.table.model().index(0, 5).data() == "You kept the tags as they are."

    page.review_list_back_button.click()
    assert page.review_queue_tabs.currentIndex() == PROPOSALS_PAGE
    assert segment.current() == "all"


def test_the_k_key_setting_keeps_k_on_the_previous_proposal(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory, review_k_key="previous")
    page = window.review_page
    window.review_queue_controller._select_review_row(2)
    assert window.review_keyboard.trigger("keep")
    assert page.review_table.currentIndex().row() == 1
    assert window.review_workspace.state_segment.buttons["kept"].text() == "Kept 0"
    assert window.review_keyboard.trigger("previous")
    assert page.review_table.currentIndex().row() == 0
    # 0.8.65: the tooltips follow the setting (Keep as is has no key; K is the previous one).
    assert key_text("previous", "previous") == "K"
    assert "(K)" not in page.reject_button.toolTip()


def test_the_other_lists_stay_reachable(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_page
    page.review_filters_rail.list_buttons["damaged"].click()
    assert page.review_queue_tabs.currentWidget() is page.damaged_sources_panel
    assert page.review_list_title.text() == "Damaged files"
    page.review_filters_rail.list_buttons["decisions"].click()
    assert page.review_queue_tabs.currentWidget() is page.reviewer_decisions_view
    page.review_filters_rail.list_buttons["inbox"].click()
    assert page.review_queue_tabs.currentWidget() is page.intake_inbox
    page.show_proposals_list()
    assert page.review_queue_tabs.currentIndex() == PROPOSALS_PAGE
    # More keeps Album mode's Review as album… (shown while Album mode is on).
    texts = {action.text() for action in page.group_tools_button.menu().actions()}
    assert "Review as album…" in texts


def test_review_opens_on_to_decide_or_every_state(qtbot: Any, tmp_path: Path) -> None:
    factory, paths = _library(tmp_path)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        item = review.get_queue_item(paths[0])
        assert item is not None
        review.approve_candidate(paths[0], item.top_candidate_id)
    window = _window(qtbot, factory)
    segment = window.review_workspace.state_segment
    # The default: To decide, so the approved proposal waits under Approved.
    assert window._review_state_filter == "decide"
    assert segment.current() == "decide"
    assert segment.buttons["decide"].isChecked()
    assert "Ember Season" not in _shown_titles(window)
    assert len(_shown_titles(window)) == 4
    window.close()
    every = _window(qtbot, factory, review_start_state="all")
    assert every._review_state_filter == "all"
    assert every.review_workspace.state_segment.current() == "all"
    assert len(_shown_titles(every)) == 5


def test_the_columns_menu_choice_is_remembered(qtbot: Any, tmp_path: Path) -> None:
    factory, _paths = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_page
    actions = {
        action.text(): action
        for action in page.review_column_menu().actions()
        if action.isCheckable()
    }
    actions["Evidence"].setChecked(True)
    actions["Artist"].setChecked(False)
    assert not page.review_header.isSectionHidden(EVIDENCE_COLUMN)
    assert page.review_header.isSectionHidden(1)
    with factory() as session:
        assert ReviewColumnsStateRepository(session).load(column_count=10) == frozenset(
            (REVIEW_HIDDEN_COLUMNS - {EVIDENCE_COLUMN}) | {1}
        )
    window.close()
    again = _window(qtbot, factory)
    header = again.review_page.review_header
    assert not header.isSectionHidden(EVIDENCE_COLUMN)
    assert header.isSectionHidden(1)
    assert not header.isSectionHidden(2)  # Title always shows
    menu = {
        action.text(): action
        for action in again.review_page.review_column_menu().actions()
        if action.isCheckable()
    }
    assert menu["Evidence"].isChecked() and not menu["Artist"].isChecked()


def test_a_decided_row_leaves_the_tab_immediately(qtbot: Any, tmp_path: Path) -> None:
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory)
    queue = window.review_queue_controller
    segment = window.review_workspace.state_segment
    assert segment.current() == "decide"
    assert queue.select_review_path(paths[1])
    window.review_page.approve_button.click()
    assert "Lantern Bay" not in _shown_titles(window)
    assert segment.buttons["decide"].text() == "To decide 4"
    assert segment.buttons["approved"].text() == "Approved 1"
    # Another view, then To decide again: only what waits for a decision.
    segment.buttons["approved"].click()
    assert _shown_titles(window) == ["Lantern Bay"]
    segment.buttons["decide"].click()
    assert "Lantern Bay" not in _shown_titles(window)
    assert len(_shown_titles(window)) == 4


def test_first_proposal_and_skip_follow_the_visible_tab(qtbot: Any, tmp_path: Path) -> None:
    factory, _ = _library(tmp_path)
    window = _window(qtbot, factory)
    page = window.review_page
    assert window.review_selection_controller.selected_count() == 1
    first = _shown_titles(window)[0]
    page.review_skip_button.click()
    assert first not in _shown_titles(window)
    buttons = window.review_workspace.state_segment.buttons
    assert buttons["decide"].text() == "To decide 4"
    buttons["skipped"].click()
    assert _shown_titles(window) == [first]
    page.review_search_box.setText("unmatched words")
    qtbot.wait(350)
    assert not page.review_empty_state.isVisible()


def test_tick_all_reports_and_finds_the_excluded_warning(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.db.models import IdentificationCandidateModel
    from beatneat.domain.musicbrainz_recheck import RECHECK_MARKER, RECHECK_REASON

    factory, paths = _library(tmp_path)
    with factory.begin() as session:
        row = IdentificationReviewRepository(session).get_queue_item(paths[0])
        candidate = session.get(IdentificationCandidateModel, row.top_candidate_id)
        candidate.query_summary = RECHECK_MARKER
        candidate.why_json = None
    window = _window(qtbot, factory)
    page = window.review_page
    queue = window.review_queue_controller
    assert queue.select_review_path(paths[0])
    assert RECHECK_REASON in page.review_operator_guidance.text()
    assert "Confident" not in page.review_why_panel.compact_figures[0].text()
    assert page.approve_button.isEnabled()
    queue.toggle_all_review_rows(True)
    assert window.review_selection_controller.selected_count() == 4
    assert page.warning_notice.isVisible()
    assert "1" in page.warning_count.text() and "MusicBrainz" in page.warning_count.text()
    page.show_warnings.click()
    assert _shown_titles(window) == ["Ember Season"]
    assert window.review_selection_controller.selected_count() == 1
    assert RECHECK_REASON in page.review_operator_guidance.text()
    # The row names its changes, and its confidence says why it needs a look.
    assert "Title" in page.review_model.item(0, CHANGES_COLUMN).text()
    confidence = page.review_model.index(0, CONFIDENCE_COLUMN)
    assert RECHECK_REASON in confidence.data(Qt.ItemDataRole.ToolTipRole)
