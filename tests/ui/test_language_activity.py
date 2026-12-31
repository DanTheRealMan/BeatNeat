"""The trial translates Activity's controls without changing a job or journal identity."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_v08x_activity_workspace import _report

from beatneat.application.activity_feed import (
    ActivityDetail,
    ActivityEntry,
    ActivityTrack,
    entry_for_change,
)
from beatneat.application.home_overview import RecentChange
from beatneat.db.activity_repository import JournalStep
from beatneat.db.engine import create_database, create_session_factory
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.activity_strip import ActivityStripJobs
from beatneat.ui.activity_wiring import interrupted_summary
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityWorkspace, UndoState
from beatneat.ui.home_workspace import RunningJob
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.job_surface_controller import RecentActivity
from beatneat.ui.journal_time import JournalTimeItem
from beatneat.ui.main_window import MainWindow
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob


@pytest.mark.parametrize(
    ("lang", "of", "finished", "resume"),
    [
        ("de", "von", "Fertig", "Fortsetzen"),
        ("fr", "sur", "Terminé", "Reprendre"),
        ("es", "de", "Finalizado", "Reanudar"),
    ],
)
def test_strip_shows_running_jobs_and_keeps_the_completion(
    qtbot: Any, lang: str, of: str, finished: str, resume: str
) -> None:
    with using_catalog(load_catalog(lang)):
        jobs = [RunningJob("A {n}", "Track 7", 3, 12345), RunningJob("B")]
        clicked = []
        strip = ActivityStripJobs(
            lambda: jobs,
            open_activity=lambda: clicked.append(True),
            clock=lambda: datetime(2026, 10, 13, 20, 18),
        )
        qtbot.addWidget(strip.label)
        try:
            strip.refresh()
            assert f"A {{n}} · 3 {of} {QLocale(lang).toString(12345)} · Track 7" in strip.text()
            assert "1 more" not in strip.text() and "B" in strip.text()
            assert "Click" not in strip.label.toolTip() and "Track 7" in strip.label.toolTip()
            qtbot.mouseClick(strip.label, Qt.MouseButton.LeftButton)
            assert clicked == [True]
            strip.finished("Test.", "A {n}")
            strip.refresh()
            assert strip.text() == f"{finished} 20:18 · Test · A {{n}}"
        finally:
            strip.shutdown()
        job = WindowJob("test", label="A {n}", controls=ITEM_LOOP, busy=lambda: True)
        bar = JobControlBar("activityStrip", lambda: [job], show_line=False)
        qtbot.addWidget(bar)
        bar.refresh()
        assert bar.target is job
        assert bar.continue_button.text() == resume
        assert "A {n}" in bar.continue_button.accessibleName()
        assert "safe point" not in bar.pause_button.toolTip()
        assert "End the job" not in bar.cancel_button.toolTip()


@pytest.mark.parametrize(
    ("lang", "title", "everything", "today"),
    [
        ("de", "Aktivität", "Alles", "Heute"),
        ("fr", "Activité", "Tout", "Aujourd\u2019hui"),
        ("es", "Actividad", "Todo", "Hoy"),
    ],
)
def test_activity_keeps_original_search_and_undo_data(
    qtbot: Any, lang: str, title: str, everything: str, today: str
) -> None:
    now = datetime.now(UTC)
    calls: list[ActivityEntry] = []
    opened: list[str] = []
    entry = entry_for_change(RecentChange("tags", False, "file", ("example",), 1, 1, now, now))
    callbacks = ActivityCallbacks(
        lambda: None,
        calls.append,
        calls.append,
        calls.append,
        lambda _: None,
        opened.append,
        lambda: None,
        lambda: None,
    )
    with using_catalog(load_catalog(lang)):
        page = ActivityWorkspace(QWidget(), callbacks)
        qtbot.addWidget(page)
        assert page.findChild(QLabel, "activityTitle").text() == title
        assert page.filters.buttons["everything"].text() == everything
        assert "Show " not in page.filters.buttons["everything"].accessibleName()
        assert "Search " not in page.search.placeholderText()
        page.set_feed([entry], now, total_rows=12345, undo=UndoState(lambda _: True))
        assert page.findChild(QLabel, "activityDayHeading").text() == today
        assert QLocale(lang).toString(12345) in page.status_label.text()
        row = page.row(entry.key)
        assert row is not None and row.title_label.text() != entry.title
        assert "files verified" not in row.detail_label.text()
        assert row.title_label.text() in row.expand_button.accessibleName()
        assert row.glyph.toolTip() == row.glyph.accessibleName() != "File change"
        assert row.action_button is not None and row.action_button.text() != "Undo…"
        row.action_button.click()
        assert calls[0] is entry and calls[0].title == "Wrote 1 track"
        row.set_expanded(True)
        step = JournalStep("file", "example", 0, "COMMITTED", now)
        track = ActivityTrack("Today {n}", "Example", "M:/Album/Today.mp3")
        page.set_detail(entry.key, ActivityDetail(entry.key, (track,), (step,)))
        assert "1" in row.journal_button.text() and "verified step" not in row.journal_button.text()
        row.journal_button.setChecked(True)
        assert row.journal_button.text().startswith("▾")
        assert any("Today {n}" in label.text() for label in row.findChildren(QLabel))
        assert all("Committed" not in label.text() for label in row.findChildren(QLabel))
        page.set_saved_covers(["Today {n}", "Album", "Song", "Track"])
        assert "Today {n}" in page.saved_covers_text.text()
        assert "confirmed covers" not in page.saved_covers_title.text()
        page.filters.buttons["file_changes"].click()
        page.search.setText(" Today   {n} ")
        assert page.read_spec()[:2] == ("file_changes", "Today {n}")


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_interrupted_notice_keeps_the_file_and_recovery_options(lang: str) -> None:
    with using_catalog(load_catalog(lang)):
        summary = interrupted_summary(_report())
        assert summary is not None and summary.can_settle and summary.can_review
        assert "was interrupted" not in summary.sentence
        assert "Gravel Hymn.mp3" in summary.detail and "in the middle" not in summary.detail


@pytest.mark.parametrize(
    ("lang", "activity", "decision"),
    [
        ("de", "Aktivität", "Entscheidung"),
        ("fr", "Activité", "Décision"),
        ("es", "Actividad", "Decisión"),
    ],
)
def test_activity_journal_uses_ids_to_continue_a_scan(
    qtbot: Any, tmp_path: Path, lang: str, activity: str, decision: str
) -> None:
    with using_catalog(load_catalog(lang)):
        factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
        window = MainWindow(factory)
        qtbot.addWidget(window)
        jobs = window.job_surface_controller
        try:
            assert jobs.activity_strip_button.text() == activity
            assert jobs.activity_strip_button.accessibleName() != "Open Activity"
            assert window.status_label.text() != "Ready"
            jobs.activity_strip_button.click()
            window.activity_workspace.journal_button.click()
            assert window.activity_workspace.journal_shown
            history = window.history_controller
            assert history.history_tabs.tabText(7) != "Recent jobs"
            assert history.review_history_model.horizontalHeaderItem(0).text() == decision
            assert (
                "Immutable decisions" not in history.history_workspace.review_history_safety.text()
            )
            assert "Continue selected" not in jobs.resume_scan_job_button.text()
            now = datetime(2026, 12, 15, 20, 18).astimezone()
            stamp = JournalTimeItem(now)
            assert "20:18" in stamp.text() and "20:18:00" in stamp.toolTip()
            jobs._render_job_drawer(
                [
                    RecentActivity(
                        "Scan · abcdefgh",
                        "Queued",
                        "1 / 12345",
                        12345,
                        now,
                        "M:/Today",
                        "abcdefgh",
                        "queued",
                    )
                ]
            )
            jobs.job_table.selectRow(0)
            assert jobs.job_model.item(0, 0).data(Qt.ItemDataRole.UserRole) == "abcdefgh"
            assert jobs.job_model.item(0, 1).text() != "Queued"
            assert jobs.job_model.item(0, 1).data(Qt.ItemDataRole.UserRole) == "queued"
            assert jobs.job_model.item(0, 3).text() == QLocale(lang).toString(12345)
            assert jobs.job_model.item(0, 5).text() == "M:/Today"
            assert jobs.resume_scan_job_button.isEnabled()

            report = _report()
            history.render_recovery_attention(report)
            item = report.items[0]
            recovery = history.recovery_attention_model
            history.recovery_attention_table.selectRow(0)
            assert recovery.item(0, 0).data(Qt.ItemDataRole.UserRole) == item.operation_id
            assert recovery.item(0, 0).text() != "File Apply"
            assert recovery.item(0, 1).text() != item.stage
            assert recovery.item(0, 3).text() == item.path
            assert recovery.item(0, 6).text() == item.detail
            assert item.operation_id in recovery.item(0, 0).toolTip()
            assert history._selected_recovery_attention_items() == (item,)
            assert history.reconcile_recovery_inventory_button.isEnabled()
            assert "selected item" not in history.recovery_resolution_guidance.text()
        finally:
            window.close()


def test_one_more_journal_step(qtbot: Any) -> None:
    now = datetime.now(UTC)
    entry = entry_for_change(RecentChange("tags", False, "file", ("example",), 1, 0, now, now))
    callbacks = ActivityCallbacks(
        lambda: None,
        lambda _: None,
        lambda _: None,
        lambda _: None,
        lambda _: None,
        lambda _: None,
        lambda: None,
        lambda: None,
    )
    page = ActivityWorkspace(QWidget(), callbacks)
    qtbot.addWidget(page)
    page.set_feed([entry], now)
    row = page.row(entry.key)
    assert row is not None
    row.set_expanded(True)
    steps = tuple(JournalStep("file", "example", i, "COMMITTED", now) for i in range(201))
    page.set_detail(entry.key, ActivityDetail(entry.key, (), steps))
    assert any(label.text() == "and 1 more step" for label in row.steps_box.findChildren(QLabel))


def test_single_file_recent_job_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat.db.bulk_file_transaction_repository import (
        BulkFileTransactionEvent,
        BulkFileTransactionEventStore,
    )
    from beatneat.ui.job_surface_controller import _read_recent_activities

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    event = BulkFileTransactionEvent(
        1,
        "example",
        0,
        None,
        "bulk_file_apply",
        "COMMITTED",
        {"member_count": 1},
        datetime.now(UTC),
    )
    monkeypatch.setattr(BulkFileTransactionEventStore, "list_recent", lambda _store, limit: [event])
    rows = _read_recent_activities(factory)
    (row,) = (x for x in rows if x.label.startswith("Bulk tags/path"))
    assert row.scope == "1 file"
    for lang, scope in (("de", "1 Datei"), ("fr", "1 fichier"), ("es", "1 archivo")):
        with using_catalog(load_catalog(lang)):
            shown = row.rendered()
            assert shown.scope == scope
            assert shown.label.endswith(" · example") and shown.label != row.label
            assert shown.state != row.state and shown.progress != row.progress
            assert row.scope == "1 file"


def test_one_file_chunk_names_a_single_backup(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.activity_feed import ActivityChunk
    from beatneat.ui import activity_wiring

    asked = []

    def decline(_window: Any, spec: Any, *_args: Any, **_kwargs: Any) -> None:
        asked.append(spec)

    now = datetime.now(UTC)
    entry = entry_for_change(RecentChange("batch", False, "bulk", ("example",), 2, 0, now, now))
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        monkeypatch.setattr(activity_wiring, "confirm_apply_undo", decline)
        monkeypatch.setattr(activity_wiring, "confirm_write", decline)
        window.activity_controller.undo_chunk(entry, ActivityChunk("example", 1))
        assert asked[0].scope == "One chunk of 1 file of this run"
        assert "The 1 file this change wrote goes back to its verified backup" in asked[0].summary
        # A run that stopped has no Undo as a whole; the question names the files of its part.
        stopped = replace(entry, outcome="stopped")
        assert stopped.undo_count == 0
        window.activity_controller.undo_chunk(stopped, ActivityChunk("example", 256))
        assert "256" in asked[1].scope and "256" in asked[1].summary
    finally:
        window.close()


@pytest.mark.parametrize("lang", ["de", "fr", "es"])
def test_activity_localizes_structured_rows_without_changing_search_or_receipts(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lang: str
) -> None:
    from beatneat.application.activity_feed import (
        FieldChange,
        _decision_entries,
        _file_track,
        _scan_entries,
        detail_document,
        entry_document,
    )
    from beatneat.db.activity_repository import DecisionRow, FileWriteFacts
    from beatneat.db.repositories import ScanJobRecord, ScanJobRepository

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime.now(UTC)
    path = "M:/Today {n}/Scan finished.mp3"
    job = ScanJobRecord(
        "scan",
        {"roots": [{"path": "M:/Today {n}"}]},
        "interrupted",
        12345,
        12,
        3,
        now,
        now,
        now,
        None,
        None,
    )
    monkeypatch.setattr(ScanJobRepository, "list_recent", lambda _repo, **_asked: [job])
    scan = _scan_entries(factory)[0][0]
    decision = DecisionRow(
        1,
        "d",
        "b",
        1,
        path,
        "approved",
        "test",
        "review",
        "Scan finished",
        "Artist",
        "Today {n}",
        now,
    )
    approved = _decision_entries([decision], frozenset({"d"}), {})[0]
    write = entry_for_change(RecentChange("tags", False, "file", ("x",), 1, 0, now, now))
    facts = FileWriteFacts("x", path, path, "d", "Scan finished", "Artist", "Today {n}")
    track = _file_track(
        facts, undo=False, changes=(FieldChange("title", "Title", "Today {n}", "Scan finished"),)
    )
    detail = ActivityDetail(write.key, (track,), ())
    entries = (scan, approved, write)
    documents = [entry_document(e) for e in entries]
    original = detail_document(detail)
    assert documents[0]["title"] == "Scan interrupted"
    assert documents[1]["title"] == "Approved 1 proposal"
    assert documents[1]["tracks"] == [
        {"title": "Scan finished · Artist", "detail": "approved for Today {n}", "path": path}
    ]
    assert set(original["tracks"][0]) == {"title", "detail", "path", "changes"}
    calls = []
    with using_catalog(load_catalog(lang)):
        callbacks = ActivityCallbacks(
            lambda: None,
            calls.append,
            calls.append,
            calls.append,
            lambda _: None,
            lambda _: None,
            lambda: None,
            lambda: None,
        )
        page = ActivityWorkspace(QWidget(), callbacks)
        qtbot.addWidget(page)
        page.set_feed(entries, now)
        for entry in entries:
            row = page.row(entry.key)
            assert row.title_label.text() != entry.title
            assert row.detail_label.text() != entry.detail
            row.set_expanded(True)
        scan_row = page.row(scan.key)
        assert QLocale(lang).toString(12345) in scan_row.detail_label.text()
        scan_row.action_button.click()
        page.row(approved.key).action_button.click()
        assert calls == [scan, approved] and calls[1].revoke_paths == (path,)
        assert scan.matches("Today {n}") and approved.matches("Scan finished")
        page.set_detail(write.key, detail)
        labels = page.row(write.key).findChildren(QLabel, "activityTrack")
        assert any(
            "Today {n}" in label.text()
            and "Scan finished" in label.text()
            and path in label.toolTip()
            and "Title:" not in label.toolTip()
            for label in labels
        )
        assert [entry_document(e) for e in entries] == documents
        assert detail_document(detail) == original
