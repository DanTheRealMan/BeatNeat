"""Damaged sources retained for manual review in the desktop (0.7.40).

Library labels and filters them apart from repairable truncated frames; Review lists them in a
Damaged sources section with or without a proposal, badges a damaged file's proposal, warns in
Evidence, and Approve All and multi-row approvals skip them.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtWidgets import QComboBox, QLabel, QListWidget, QMessageBox, QTableView, QTabWidget
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.library import InventoryFilter
from beatneat.domain.source_damage import DAMAGED_SOURCE_GUIDANCE
from beatneat.ui.damaged_sources_panel import DamagedSourceRow, DamagedSourcesPanel
from beatneat.ui.inventory_table_model import InventoryTableModel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.table_widgets import PIPELINE_ROW_TONE_ROLE

MPEG_MISSING = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    },
    {"code": "low_bitrate", "severity": "attention", "summary": "Bitrate is 32 kbps; review."},
]
MP4_TRUNCATED = [
    {
        "code": "mp4_structure_invalid",
        "severity": "fail",
        "summary": "The MP4 container is truncated: its media-data ('mdat') box declares 400 "
        "bytes but only 100 are present (25%); the file is an incomplete copy or download.",
    }
]
TRUNCATED_FRAME = [
    {
        "code": "truncated_final_frame",
        "severity": "fail",
        "summary": "A final MPEG frame header declares bytes beyond the available audio tail.",
    }
]


def _audit(session_factory, path: Path, findings: list[dict[str, str]]) -> None:  # type: ignore[no-untyped-def]
    with session_factory() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        if record is None:
            record = repository.upsert_discovered_file(
                path=path, size_bytes=100, modified_time_ns=1, status="ok"
            )
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary=f"Fail · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings),
            # 0.8.63: today's audit version (an older one reads as outdated).
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 10, 2, tzinfo=UTC),
        )
        session.commit()


@pytest.fixture
def library(tmp_path: Path):  # type: ignore[no-untyped-def]
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    damaged_proposal = tmp_path / "damaged-proposal.mp3"
    healthy_proposal = tmp_path / "Healthy.mp3"
    unresearched = tmp_path / "Cally & Juice - Handlebars_H264_AAC_360p.m4a"
    repairable = tmp_path / "Simpsons - Okily Dokily.mp3"
    _seed_review_candidate(
        session_factory,
        damaged_proposal,
        title="Ain't Wastin' Time",
        album="Example Album",
        provider="acoustid+musicbrainz",
    )
    _seed_review_candidate(
        session_factory,
        healthy_proposal,
        title="Healthy Title",
        album="Example Album",
        provider="acoustid+musicbrainz",
    )
    _audit(session_factory, damaged_proposal, MPEG_MISSING)
    _audit(session_factory, unresearched, MP4_TRUNCATED)
    _audit(session_factory, repairable, TRUNCATED_FRAME)
    return session_factory, damaged_proposal, healthy_proposal, unresearched, repairable


def _row_for(table: QTableView, name: str) -> int:
    model = table.model()
    for row in range(model.rowCount()):
        if model.index(row, 0).data() == name:
            return row
    raise AssertionError(name)


def test_library_labels_and_filters_damaged_apart_from_repairable(library) -> None:  # type: ignore[no-untyped-def]
    session_factory, damaged_proposal, _healthy, unresearched, repairable = library
    model = InventoryTableModel(session_factory)

    labels = {
        model.record_at(row).path: model.data(model.index(row, 3))
        for row in range(model.rowCount())
    }
    assert labels[damaged_proposal] == "Damaged (manual review)"
    assert labels[unresearched] == "Damaged (manual review)"
    assert labels[repairable] == "Repairable (lossless repair)"
    row = next(r for r in range(model.rowCount()) if model.record_at(r).path == unresearched)
    tooltip = model.data(model.index(row, 3), Qt.ItemDataRole.ToolTipRole)
    assert "Damaged source · Damaged (manual review)" in tooltip
    assert "• The MP4 container is truncated" in tooltip
    assert DAMAGED_SOURCE_GUIDANCE in tooltip
    repairable_row = next(
        r for r in range(model.rowCount()) if model.record_at(r).path == repairable
    )
    assert "Repair Frames" in model.data(
        model.index(repairable_row, 3), Qt.ItemDataRole.ToolTipRole
    )

    model.set_filter(InventoryFilter(pipeline="damaged_source"))
    assert {model.record_at(r).path for r in range(model.rowCount())} == {
        damaged_proposal,
        unresearched,
    }
    model.set_filter(InventoryFilter(pipeline="integrity_repairable"))
    assert [model.record_at(r).path for r in range(model.rowCount())] == [repairable]


def test_library_filter_offers_damaged_and_repairable(qtbot: object, library) -> None:  # type: ignore[no-untyped-def]
    session_factory, damaged_proposal, _healthy, unresearched, _repairable = library
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    pipeline = window.findChild(QComboBox, "inventoryPipelineFilter")

    damaged_index = pipeline.findData("damaged_source")
    assert pipeline.itemText(damaged_index) == "Damaged sources (manual review)"
    assert "Never written automatically" in pipeline.itemData(
        damaged_index, Qt.ItemDataRole.ToolTipRole
    )
    assert pipeline.itemText(pipeline.findData("integrity_repairable")) == (
        "Repairable (final frame or header)"
    )
    pipeline.setCurrentIndex(damaged_index)
    assert window.inventory_model.total_rows == 2
    assert {
        window.inventory_model.record_at(r).path for r in range(window.inventory_model.rowCount())
    } == {damaged_proposal, unresearched}


def test_review_lists_damaged_sources_with_and_without_a_proposal(qtbot: object, library) -> None:  # type: ignore[no-untyped-def]
    session_factory, damaged_proposal, healthy, unresearched, repairable = library
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.reload_review_queue()

    tabs = window.findChild(QTabWidget, "reviewQueueTabs")
    assert tabs.tabText(0) == "Proposals"
    assert tabs.tabText(1) == "Damaged sources (2)"
    panel = window.findChild(DamagedSourcesPanel, "reviewDamagedSourcesPanel")
    table = panel.findChild(QTableView, "reviewDamagedSourcesTable")
    assert table.accessibleName() == "Damaged sources"
    names = {table.model().index(r, 0).data() for r in range(table.model().rowCount())}
    assert names == {damaged_proposal.name, unresearched.name}
    assert repairable.name not in names and healthy.name not in names
    unresearched_row = _row_for(table, unresearched.name)
    assert (
        table.model().index(unresearched_row, 4).data().startswith("The MP4 container is truncated")
    )
    assert table.model().index(unresearched_row, 5).data() == "No research proposal"
    proposal_row = _row_for(table, damaged_proposal.name)
    assert table.model().index(proposal_row, 5).data() == ("Artist - Ain't Wastin' Time (Required)")
    assert DAMAGED_SOURCE_GUIDANCE in table.model().index(proposal_row, 4).data(
        Qt.ItemDataRole.ToolTipRole
    )

    table.selectRow(unresearched_row)
    detail = panel.findChild(QLabel, "reviewDamagedSourceDetail")
    assert detail.accessibleName() == "Selected damaged source"
    assert "Damaged (manual review)" in detail.text()
    assert "• The MP4 container is truncated" in detail.text()
    assert "No research proposal" in detail.text()
    assert panel.show_in_library_button.isEnabled()
    assert not panel.open_proposal_button.isEnabled()

    # Open Proposal shows the badged proposal in the Proposals list.
    table.selectRow(_row_for(table, damaged_proposal.name))
    assert panel.open_proposal_button.isEnabled()
    panel.open_proposal_button.click()
    assert tabs.currentIndex() == 0
    review_table = window.findChild(QTableView, "reviewQueueTable")
    selected = review_table.selectionModel().selectedRows()
    assert [review_table.model().index(i.row(), 0).data() for i in selected] == [
        damaged_proposal.name
    ]
    badge_row = selected[0].row()
    assert review_table.model().index(badge_row, 7).data() == (
        "Damaged source · No MPEG audio header found near the start of the file."
    )
    assert review_table.model().index(badge_row, 0).data(PIPELINE_ROW_TONE_ROLE) == "failure"
    banner = window.findChild(QLabel, "reviewDamagedSourceBanner")
    assert banner.isVisibleTo(window)
    assert banner.accessibleName() == "Damaged source warning"
    assert banner.text().startswith("Damaged source · retained for manual review")
    assert "• No MPEG audio header found near the start of the file." in banner.text()
    healthy_row = _row_for(review_table, healthy.name)
    assert not review_table.model().index(healthy_row, 7).data().startswith("Damaged")
    review_table.selectRow(healthy_row)
    assert not banner.isVisibleTo(window)

    # The Review text filter finds a damaged source by its damage.
    window.review_page.review_search_box.setText("mpeg header")
    assert [review_table.model().index(0, 0).data()] == [damaged_proposal.name]
    assert review_table.model().rowCount() == 1


def test_show_in_library_filters_to_the_damaged_file(qtbot: object, library) -> None:  # type: ignore[no-untyped-def]
    session_factory, _damaged_proposal, _healthy, unresearched, _repairable = library
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.review_queue_controller.reload_review_queue()
    panel = window.review_page.damaged_sources_panel
    panel.table.selectRow(_row_for(panel.table, unresearched.name))

    panel.show_in_library_button.click()

    assert window.navigation.currentRow() == Workspace.LIBRARY
    assert window.library_page.inventory_pipeline_filter.currentData() == "damaged_source"
    assert window.library_page.inventory_search_box.text() == unresearched.name
    assert window.inventory_model.total_rows == 1
    assert window.inventory_model.record_at(0).path == unresearched


def test_approve_all_skips_damaged_sources(
    qtbot: object,
    library,
    monkeypatch: pytest.MonkeyPatch,  # type: ignore[no-untyped-def]
) -> None:
    session_factory, damaged_proposal, healthy, _unresearched, _repairable = library
    prompts: list[str] = []

    def answer(*args: object, **_kwargs: object) -> QMessageBox.StandardButton:
        prompts.append(str(args[2]))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)

    window.review_approvals_controller.approve_all_proposals()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.status_label.text().startswith("Approved 1 proposals"), timeout=15_000
    )
    assert "1 damaged source(s) are skipped" in prompts[0]
    assert window.status_label.text() == (
        "Approved 1 proposals · no MP3 files were changed · 1 damaged source(s) left for "
        "manual review"
    )
    with session_factory() as session:
        states = {
            item.path: item.review_state
            for item in IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
        }
    assert states == {str(damaged_proposal): "required", str(healthy): "approved"}


def test_multi_row_approval_skips_and_approve_and_apply_stops_for_damaged(
    qtbot: object,
    library,  # type: ignore[no-untyped-def]
) -> None:
    session_factory, damaged_proposal, healthy, _unresearched, _repairable = library
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.reload_review_queue()
    table = window.review_page.review_table
    selection = table.selectionModel()

    def select_both() -> None:
        selection.select(
            table.model().index(0, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        selection.select(
            table.model().index(1, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )

    select_both()
    banner = window.findChild(QLabel, "reviewDamagedSourceBanner")
    assert "1 of the 2 selected files are damaged sources" in banner.text()

    window.review_approvals_controller.approve_and_apply_selected()
    assert window.review_page.review_action_status.text() == (
        "Approve & Apply stopped · 1 selected track(s) are damaged sources; deselect them or "
        "handle each one on its own · no file changed"
    )
    assert damaged_proposal.exists() is False and healthy.exists() is False

    select_both()
    window.approve_selected_candidate()
    assert window.review_page.review_action_status.text() == (
        "Approved 1 proposals · current tags unchanged · 1 damaged source(s) skipped for "
        "manual review"
    )
    with session_factory() as session:
        states = {
            item.path: item.review_state
            for item in IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
        }
    assert states == {str(damaged_proposal): "required", str(healthy): "approved"}


def test_panel_without_damaged_sources_explains_the_empty_state(qtbot: object) -> None:
    panel = DamagedSourcesPanel()
    qtbot.addWidget(panel)

    panel.set_rows([])
    # 0.8.59 (design decision 5A): the list's EmptyState says it, with a title.
    assert panel.empty_state.showing()
    assert panel.empty_state.state.heading() == "No damaged files"
    assert "Every audited file is readable" in panel.empty_state.state.message()
    assert panel.detail.isHidden()
    assert not panel.show_in_library_button.isEnabled()

    rows = [
        DamagedSourceRow(Path("C:/m/b.mp3"), None, None, None, ("No playing time could be read.",)),
        DamagedSourceRow(Path("C:/m/a.mp3"), "A", "T", "Al", (), proposal="A - T (Required)"),
    ]
    panel.set_rows(rows)
    assert panel.heading.text() == "Damaged sources · retained for manual review (2)"
    assert panel.select_path(Path("C:/m/a.mp3"))
    emitted: list[str] = []
    panel.open_proposal_requested.connect(emitted.append)
    panel.open_proposal_button.click()
    assert emitted == [str(Path("C:/m/a.mp3"))]
    # A refresh keeps the selected path.
    panel.set_rows(list(reversed(rows)))
    assert panel.selected_path() == Path("C:/m/a.mp3")
    assert not panel.select_path(Path("C:/m/missing.mp3"))
    unknown = panel.model.index(_row_for(panel.table, "b.mp3"), 2).data()
    assert unknown == "Unknown title"
