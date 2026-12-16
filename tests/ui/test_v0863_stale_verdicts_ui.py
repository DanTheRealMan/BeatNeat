"""0.8.63: the desktop stops showing saved integrity verdicts from older audit versions as
damage, offers "Check again", and runs the MP4 container repair from Tools.

Synthetic files and names only. The verdicts are stored as an older audit left them
(``media-structural-v6``: "No MPEG audio header found near the start") next to today's damage.
"""

from __future__ import annotations

import json
import shutil
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QListWidget, QTableView, QTabWidget
from tests.ui.test_main_window import _seed_review_candidate
from tests.unit.automation.cover_facts_support import track
from tests.unit.automation.test_v0863_audit_false_positives import (
    _aac_m4a,
    _stale_media_size,
    _top_boxes,
)

from beatneat.automation import integrity_recheck_runs
from beatneat.automation.integrity_recheck_runs import count_outdated
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION
from beatneat.domain.library import InventoryFilter
from beatneat.domain.source_damage import OUTDATED_LABEL
from beatneat.ui.home_decisions import DecisionsPanel
from beatneat.ui.integrity_recheck_dialog import IntegrityRecheckDialog
from beatneat.ui.inventory_table_model import InventoryTableModel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.tool_catalog import TOOLS_BY_KEY

OLD_DAMAGE = [
    {
        "code": "mpeg_header_missing",
        "severity": "fail",
        "summary": "No consecutive MPEG Layer III audio frames were found near the start.",
    }
]
CURRENT_DAMAGE = [
    {"code": "parser_failed", "severity": "fail", "summary": "The parser could not read it."}
]


def _audit(
    session_factory: Any, path: Path, findings: list[dict[str, str]], *, version: str
) -> None:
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
            audit_version=version,
            checked_at=datetime(2026, 11, 1, tzinfo=UTC),
        )
        session.commit()


def _row_for(table: QTableView, name: str) -> int:
    model = table.model()
    for row in range(model.rowCount()):
        if model.index(row, 0).data() == name:
            return row
    raise AssertionError(name)


def test_library_and_review_show_an_outdated_verdict_as_checked_by_an_older_version(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    old = tmp_path / "Synthetic Act - Old Song.mp3"
    damaged = tmp_path / "Synthetic Act - Broken Song.mp3"
    _seed_review_candidate(factory, old, title="Old Song", album="Synthetic Album")
    _audit(factory, old, OLD_DAMAGE, version="media-structural-v6")
    _audit(factory, damaged, CURRENT_DAMAGE, version=AUDIT_VERSION)

    # Library's Integrity column and its tooltip.
    model = InventoryTableModel(factory)
    labels = {model.record_at(row).path: model.data(model.index(row, 3)) for row in range(2)}
    assert labels == {old: OUTDATED_LABEL, damaged: "Damaged (manual review)"}
    row = next(r for r in range(model.rowCount()) if model.record_at(r).path == old)
    tooltip = model.data(model.index(row, 3), Qt.ItemDataRole.ToolTipRole)
    assert tooltip.startswith(OUTDATED_LABEL) and "Damaged" not in tooltip
    # The filters count it apart from current damage.
    model.set_filter(InventoryFilter(pipeline="damaged_source"))
    assert [model.record_at(r).path for r in range(model.rowCount())] == [damaged]
    model.set_filter(InventoryFilter(pipeline="integrity_outdated"))
    assert [model.record_at(r).path for r in range(model.rowCount())] == [old]

    window = MainWindow(factory)
    qtbot.addWidget(window)
    pipeline = window.findChild(QComboBox, "inventoryPipelineFilter")
    index = pipeline.findData("integrity_outdated")
    assert pipeline.itemText(index) == "Checked by an older version"
    assert "check them again" in pipeline.itemData(index, Qt.ItemDataRole.ToolTipRole)
    pipeline.setCurrentIndex(index)
    assert window.inventory_model.total_rows == 1
    assert window.inventory_model.record_at(0).path == old

    # Review: the proposal's badge says so, and Damaged sources lists only today's damage.
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.reload_review_queue()
    tabs = window.findChild(QTabWidget, "reviewQueueTabs")
    assert tabs.tabText(1) == "Damaged sources (1)"
    review_table = window.findChild(QTableView, "reviewQueueTable")
    badge = review_table.model().index(_row_for(review_table, old.name), 7).data()
    assert badge == OUTDATED_LABEL
    window.close()


def test_home_counts_outdated_files_apart_and_check_again_opens_the_job(qtbot: Any) -> None:
    panel = DecisionsPanel()
    qtbot.addWidget(panel)
    panel.set_pipeline(0, 0)
    panel.set_damaged(2)
    panel.set_queue("outdated", 3)
    panel.show()
    rows = panel.queue_rows()
    outdated = rows["outdated"]
    assert outdated.isVisibleTo(panel) and rows["damaged"].isVisibleTo(panel)
    words = outdated.words.text()
    assert "files were checked by an older version" in words
    assert outdated.number.text() == "3"
    assert outdated.number.property("tone") == "neutral"  # never the damaged files' red
    assert outdated.button.text() == "Check again"
    asked: list[str] = []
    panel.destination_requested.connect(asked.append)
    outdated.button.click()
    assert asked == ["integrity_recheck"]
    panel.set_queue("outdated", 0)
    assert not outdated.isVisibleTo(panel)


def test_check_files_again_runs_from_tools_and_makes_the_badges_current(
    qtbot: Any, tmp_path: Path
) -> None:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    songs = [
        track(music / "Synthetic Act" / f"0{index} Song {index}.mp3", title=f"Song {index}")
        for index in (1, 2)
    ]
    with closing(service):
        service.add_root(music)
        service.update_settings({"cover_facts_at_scan": "off"})
        service.scan(roots=[music])
        for song in songs:
            _audit(service.session_factory, song, OLD_DAMAGE, version="media-structural-v6")
        before = {song: song.read_bytes() for song in songs}
        assert count_outdated(service.session_factory) == 2
        assert TOOLS_BY_KEY["integrity_recheck"].writes is False

        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        window.shell._home_destination("integrity_recheck")
        assert window.navigation.currentRow() == Workspace.TOOLS
        dialog = window.findChild(IntegrityRecheckDialog, "integrityRecheckDialog")
        assert dialog is not None
        assert tuple(label.text() for label in dialog.steps.labels) == (
            "Choose what to check",
            "Run",
            "Results",
        )
        qtbot.waitUntil(lambda: dialog._finished, timeout=30_000)
        assert dialog.status_label.text().startswith("Checked 2 files again")
        assert count_outdated(service.session_factory) == 0
        qtbot.waitUntil(lambda: dialog.outdated == 0, timeout=10_000)
        assert dialog.count_label.text() == (
            "Every checked file was checked by today's integrity audit."
        )
        with service.session_factory() as session:
            records = [InventoryRepository(session).get_by_path(song) for song in songs]
        assert all(record is not None for record in records)
        assert {record.integrity_class for record in records if record is not None} <= {
            "pass",
            "attention",
        }
        assert {song: song.read_bytes() for song in songs} == before
        window.close()


def test_a_paused_check_continues_after_a_restart_with_exactly_the_files_left(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    music = tmp_path / "Music"
    songs = [
        track(music / "Synthetic Act" / f"0{index} Song {index}.mp3", title=f"Song {index}")
        for index in range(1, 5)
    ]
    with closing(service):
        service.add_root(music)
        service.update_settings({"cover_facts_at_scan": "off"})
        service.scan(roots=[music])
        for song in songs:
            _audit(service.session_factory, song, OLD_DAMAGE, version="media-structural-v6")
    factory = create_session_factory(create_database(paths.database_path))
    before = {song: song.read_bytes() for song in songs}
    monkeypatch.setattr(integrity_recheck_runs, "CHUNK", 1)
    holding, release = threading.Event(), threading.Event()
    audited: list[str] = []
    real = integrity_recheck_runs.inspect_audio_integrity

    def held(record: Any, **arguments: Any) -> Any:
        audited.append(record.path.name)
        if len(audited) == 2:
            holding.set()
            release.wait(10)
        return real(record, **arguments)

    monkeypatch.setattr(integrity_recheck_runs, "inspect_audio_integrity", held)
    first = MainWindow(factory)
    qtbot.addWidget(first)
    first.open_integrity_recheck()
    dialog = first._integrity_recheck_dialog
    assert dialog is not None and dialog.start()
    assert holding.wait(10)
    qtbot.waitUntil(lambda: dialog.pause_button.isEnabled(), timeout=10_000)
    dialog.toggle_pause()
    release.set()
    qtbot.waitUntil(lambda: dialog.paused, timeout=20_000)
    assert dialog.pause_button.text() == "Continue"
    left = count_outdated(factory)
    assert left == 2  # the two files read before the Pause are current
    first.close()

    # A restart: the new window finds the paused check and offers its Continue.
    audited.clear()
    again = MainWindow(factory)
    qtbot.addWidget(again)
    again.follow_paused_integrity_recheck()
    run_job = again.integrity_recheck().run_job
    qtbot.waitUntil(lambda: run_job.can_continue, timeout=15_000)
    job = run_job.job
    assert job in again.tool_jobs() and job.state == "paused"
    assert "2 of 4 files done" in job.line()
    assert job.continue_()
    qtbot.waitUntil(lambda: run_job.run.get("status") == "completed", timeout=20_000)
    assert sorted(audited) == sorted(song.name for song in songs[2:])
    assert count_outdated(factory) == 0
    assert {song: song.read_bytes() for song in songs} == before
    again.close()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_the_mp4_container_repair_runs_from_tools_with_preview_apply_and_undo(
    qtbot: Any, tmp_path: Path
) -> None:
    song = _aac_m4a(tmp_path / "Music" / "Synthetic Band - Stale Size_H264_AAC_360p.m4a")
    stale = _stale_media_size(song)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    (tmp_path / "backups").mkdir()
    with closing(service):
        service.add_root(tmp_path / "Music")
        service.scan(roots=[tmp_path / "Music"])
        service.update_settings({"backup_directory": str(tmp_path / "backups")})
        entry = TOOLS_BY_KEY["mp4_container"]
        assert entry.group == "audio" and entry.opens == "run" and entry.writes

        window = MainWindow(service.session_factory)
        qtbot.addWidget(window)
        window.show()
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        table = window.library_page.inventory_table
        row = next(
            index
            for index in range(window.inventory_model.rowCount())
            if window.inventory_model.record_at(index).path == song
        )
        table.selectRow(row)
        window.tools_wiring.open_tool_window("mp4_container")
        page = window.tools_workspace.run_page
        assert page.adapter is not None and page.adapter.key == "mp4_container"
        assert len(page.steps.labels) == 5
        # Audit: the file is listed ready; nothing changes.
        page.audit_button.click()
        qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 1, timeout=30_000)
        assert page.rows[0].key == str(song) and page.rows[0].selectable
        assert song.read_bytes() == stale
        # Preview: the exact change; nothing changes yet.
        page.preview_button.click()
        qtbot.waitUntil(page.apply_button.isEnabled, timeout=30_000)
        assert song.read_bytes() == stale
        # Apply: one structured confirmation, then only the size field changes.
        asked: list[Any] = []
        page._confirm = lambda _parent, spec: asked.append(spec) or True
        page.apply_button.click()
        qtbot.waitUntil(lambda: not page.busy and page.undo_button.isEnabled(), timeout=60_000)
        (spec,) = asked
        assert spec.title == "Repair 1 MP4 container"
        assert spec.rows[0].field == "MP4 container size"
        repaired = song.read_bytes()
        assert len(repaired) == len(stale) and repaired != stale
        _kind, offset, _size = _top_boxes(stale)[-1]
        changed = [i for i, (a, b) in enumerate(zip(stale, repaired, strict=True)) if a != b]
        assert all(offset <= index < offset + 4 for index in changed)
        # Undo puts the exact original back.
        page.undo_button.click()
        qtbot.waitUntil(lambda: not page.busy and not page.undo_button.isEnabled(), timeout=60_000)
        assert song.read_bytes() == stale
        window.close()
