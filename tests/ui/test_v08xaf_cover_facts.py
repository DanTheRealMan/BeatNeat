"""Desktop for the cover facts (0.8.14): the Read cover facts page (coverage card, read,
pause, continue, cancel, hide while reading, the window's close stopping it), MainWindow's
``open_cover_facts_dialog`` and ``cover_facts_changed``, the Tools entry and its badge, and the
two Library & files rows. Temporary synthetic files only."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QComboBox, QPushButton, QSpinBox
from tests.ui.settings_layout_check import assert_placed
from tests.ui.test_v0784_curation_rule_settings import _form_row
from tests.unit.automation.cover_facts_support import picture, track

from beatneat.application.cover_fact_reader import read_cover_facts
from beatneat.application.settings_profile import V08XAF_PROFILE_FIELDS
from beatneat.application.tool_states import read_tool_states
from beatneat.automation import cover_facts_runs
from beatneat.config import AppPaths, UserSettings
from beatneat.db.cover_facts_repository import CoverFactsStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.cover_facts_dialog import CoverFactsPage, coverage_text, result_text
from beatneat.ui.cover_facts_settings import ROW_LABELS
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.setting_details import SETTING_DETAILS
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW


def _library(tmp_path: Path) -> tuple[Any, Path]:
    from beatneat.automation.service import AutomationService

    music = tmp_path / "Music"
    for index in range(5):
        track(
            music / f"{index:02d}.mp3",
            title=f"T{index}",
            cover=picture(300 + index, seed=index) if index else None,
        )
    paths = AppPaths.from_base(tmp_path / "app")
    service = AutomationService.open(paths)
    service.add_root(music)
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(roots=[music])
    service.close()
    return create_session_factory(create_database(paths.database_path)), music


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> Any:
    factory, _music = _library(tmp_path)
    opened = MainWindow(factory)
    qtbot.addWidget(opened)
    opened.show()
    try:
        yield opened, factory
    finally:
        opened.close()


def _dialog(window: MainWindow) -> CoverFactsPage:
    window.open_cover_facts_dialog()
    dialog = window._cover_facts_page
    assert isinstance(dialog, CoverFactsPage)
    dialog.songs.set_value("all")
    assert not dialog.songs.paths
    return dialog


def test_the_window_reads_the_facts_and_announces_the_change(qtbot: Any, window: Any) -> None:
    main, factory = window
    dialog = _dialog(main)
    assert dialog.isVisible() and dialog.accessibleName() == "Read cover facts"
    card, start = dialog.card, dialog.start_button
    qtbot.waitUntil(lambda: dialog.left == 5, timeout=10_000)
    assert card.headline_label.text() == "0% of your tracks have cover facts"
    assert [figure.number.text() for figure in (card.read, card.left, card.changed)] == [
        "0",
        "5",
        "0",
    ]
    assert start.isEnabled() and start.isVisible() and start.text() == "Read 5 tracks"
    assert start.property("kind") == "primary"  # a read, never amber
    # 0.8.58: a tool that only reads has no Apply and no Undo (0.9.9: on the redesigned frame).
    assert TOOLS_BY_KEY["cover_facts"].writes is False and dialog.header.touches.touches == (
        "reads",
    )
    assert dialog.steps.names == ("Scope", "Check", "Review") and dialog.bar.isHidden()
    assert dialog.steps.current == PAGE_CHECK
    with qtbot.waitSignal(main.cover_facts_changed, timeout=20_000):
        start.click()
        # One button at a time: Pause and Cancel stand where Read was.
        assert not start.isVisible() and dialog.run_line.isVisible()
    qtbot.waitUntil(lambda: not dialog.running, timeout=20_000)
    assert dialog.steps.current == PAGE_REVIEW and dialog.run_line.isHidden()
    status = dialog.outcome.message_label
    assert "Read the cover facts of 5 tracks" in status.text()
    assert "No file changed" in status.text() and dialog.outcome.tone == "ok"
    qtbot.waitUntil(lambda: dialog.left == 0, timeout=10_000)
    assert card.headline_label.text() == "100% of your tracks have cover facts"
    assert card.last_label.text().startswith("Last read today")
    assert "Covers read for 5 of 5 tracks" in card.accessibleName()
    # Nothing is left to read: no start that would do nothing.
    assert not start.isEnabled() and "already has cover facts" in start.toolTip()
    assert CoverFactsStore(factory).counts()["rows"] == 5
    # Opening it again shows the same window.
    main.open_cover_facts_dialog()
    assert main._cover_facts_page is dialog


def test_pause_resume_stop_and_hide_while_reading(
    qtbot: Any, window: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, factory = window
    gate = threading.Event()
    started = threading.Event()

    def slow_reader(path: str) -> Any:
        started.set()
        gate.wait(10)
        return read_cover_facts(path)

    monkeypatch.setattr(cover_facts_runs, "read_cover_facts", slow_reader)
    monkeypatch.setattr(cover_facts_runs, "CHUNK", 1)
    dialog = _dialog(main)
    # 0.8.61: Pause, Continue and Cancel; no Stop.
    pause, stop, go_on = dialog.pause_button, dialog.cancel_button, dialog.continue_button
    assert dialog.findChild(QPushButton, "coverFactsStopButton") is None
    assert stop.text() == "Cancel…"
    assert not pause.isEnabled() and not stop.isEnabled()
    assert dialog.start()
    assert started.wait(10)
    qtbot.waitUntil(pause.isEnabled, timeout=10_000)
    # In another workspace, the read goes on.
    main.navigation.setCurrentRow(Workspace.LIBRARY)
    assert not dialog.isVisible() and dialog.running
    # 0.8.62: Pause ends the read's segment after the file being read (an operation run, kept
    # for Continue after a restart too); Continue then stands where Pause was.
    pause.click()
    gate.set()
    qtbot.waitUntil(lambda: dialog.paused, timeout=20_000)
    main.open_cover_facts_dialog()
    assert go_on.isVisible() and pause.isHidden() and not dialog.running
    assert dialog.run_line.title_label.text() == "Paused"
    assert "also after you close BeatNeat" in dialog.run_line.note_label.text()
    # 0.9.8: one way to go on, not two.
    assert not dialog.start_button.isVisible() and not dialog.start_button.isEnabled()
    go_on.click()
    qtbot.waitUntil(lambda: dialog.read.run_job.run.get("status") == "completed", timeout=20_000)
    assert not dialog.paused and dialog.run_line.isHidden()
    assert CoverFactsStore(factory).counts()["rows"] == 5


def test_stop_keeps_what_was_read_and_close_stops_the_read(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _music = _library(tmp_path)
    main = MainWindow(factory)
    qtbot.addWidget(main)
    calls: list[str] = []
    gate = threading.Event()
    free_calls = [2]

    def gated_reader(path: str) -> Any:
        calls.append(path)
        if len(calls) > free_calls[0]:
            gate.wait(10)
        return read_cover_facts(path)

    monkeypatch.setattr(cover_facts_runs, "read_cover_facts", gated_reader)
    monkeypatch.setattr(cover_facts_runs, "CHUNK", 1)
    dialog = _dialog(main)
    assert dialog.start()
    qtbot.waitUntil(lambda: len(calls) >= 3, timeout=10_000)
    qtbot.waitUntil(dialog.cancel_button.isEnabled, timeout=10_000)
    # 0.8.61: Cancel asks first ("Keep it" changes nothing), then ends the read; the facts
    # already read are kept.
    with answer_with(cancel=False) as asked:
        assert not dialog.cancel()
    assert dialog.running and asked and asked[-1].title == "Cancel: Reading cover facts"
    with qtbot.waitSignal(dialog.facts_changed, timeout=20_000):
        with answer_with(cancel=True):
            assert dialog.cancel()
        gate.set()
    qtbot.waitUntil(lambda: not dialog.running, timeout=20_000)
    status = dialog.outcome.message_label
    qtbot.waitUntil(lambda: status.text().startswith("Cancelled after"), timeout=10_000)
    assert "facts read are kept" in status.text()
    stored = CoverFactsStore(factory).counts()["rows"]
    assert 2 <= stored < 5
    # 0.8.62: the window's close pauses a read of its own service that still runs (kept for
    # Continue after the next start) and stops its timer; later results go nowhere.
    calls.clear()
    assert dialog.start()
    qtbot.waitUntil(lambda: len(calls) >= 1, timeout=10_000)
    main.close()
    assert dialog._closed and not dialog.read._write_timer.isActive()
    assert not dialog.start()

    def newest() -> str:
        from sqlalchemy import text

        with factory() as session:
            return str(
                session.execute(
                    text(
                        "SELECT status FROM operation_runs WHERE operation = :operation "
                        "ORDER BY submitted_at DESC LIMIT 1"
                    ),
                    {"operation": cover_facts_runs.OPERATION},
                ).scalar_one()
            )

    qtbot.waitUntil(lambda: newest() in {"completed", "paused"}, timeout=20_000)


def test_the_read_waits_while_a_write_of_the_window_runs(qtbot: Any, window: Any) -> None:
    main, factory = window
    writing = threading.Event()
    writing.set()
    dialog = CoverFactsPage(main._create_ui_automation_service, writes_running=writing.is_set)
    qtbot.addWidget(dialog)
    original = cover_facts_runs.WRITE_WAIT_POLL_SECONDS
    cover_facts_runs.WRITE_WAIT_POLL_SECONDS = 0.05
    try:
        assert dialog.start()
        note = dialog.run_line.note_label
        qtbot.waitUntil(lambda: "Waiting for a write" in note.text(), timeout=10_000)
        assert CoverFactsStore(factory).counts()["rows"] == 0
        writing.clear()
        qtbot.waitUntil(lambda: not dialog.running, timeout=20_000)
        assert "waited while a write ran" in dialog.outcome.message_label.text()
    finally:
        cover_facts_runs.WRITE_WAIT_POLL_SECONDS = original
        dialog.shutdown()
    assert CoverFactsStore(factory).counts()["rows"] == 5


def test_tools_lists_the_tool_with_its_badge(qtbot: Any, window: Any) -> None:
    main, factory = window
    entry = TOOLS_BY_KEY["cover_facts"]
    assert (entry.group, entry.opens, entry.help_topic) == ("tags", "run", "cover-facts")
    assert read_tool_states(factory)["cover_facts"].text == "Never run"
    main.tools_wiring.open_tool_window("cover_facts")
    dialog = main._cover_facts_page
    assert isinstance(dialog, CoverFactsPage) and dialog.isVisible()
    dialog.songs.set_value("all")
    assert not dialog.songs.paths
    assert dialog.start()
    qtbot.waitUntil(lambda: not dialog.running, timeout=20_000)
    state = read_tool_states(factory)["cover_facts"]
    assert state.state == "applied" and state.text.startswith("OK")
    assert "Covers read for 5 of 5 tracks" in state.tooltip


def test_texts() -> None:
    assert coverage_text(None).startswith("Reading how many")
    assert coverage_text({"tracks_with_facts": 3, "tracks_in_scope": 1_200}) == (
        "Covers read for 3 of 1,200 tracks"
    )
    assert result_text({"selected": 0, "by_outcome": {}}) == (
        "Every track already has cover facts. No file changed."
    )
    assert result_text(
        {"selected": 4, "status": "completed", "by_outcome": {"picture": 3, "unavailable": 1}}
    ) == (
        "Read the cover facts of 3 tracks. 1 could not be read now and waits for the next read. "
        "No file changed."
    )
    assert "1 changed since the last scan and is read after the next scan." in result_text(
        {
            "selected": 2,
            "status": "completed",
            "by_outcome": {"picture": 1, "changed_since_scan": 1},
        }
    )


def test_the_rows_sit_in_library_and_files_save_and_reload(qtbot: Any, tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    main = MainWindow(factory)
    qtbot.addWidget(main)
    try:
        # 0.8.15: the same group builds the write-time read's row (Covers > Albums
        # view in Settings).
        assert set(ROW_LABELS) == set(V08XAF_PROFILE_FIELDS) | {"cover_facts_at_write"}
        for field, label in ROW_LABELS.items():
            reference = SETTINGS_BY_FIELD[field]
            assert reference.tab == "library" and reference.label == label
            assert len(SETTING_DETAILS[field].example) >= 90
        at_scan = main.findChild(QComboBox, "coverFactsAtScanComboBox")
        workers = main.findChild(QSpinBox, "coverFactsReadWorkersSpinBox")
        assert at_scan is not None and workers is not None
        placed = _form_row(at_scan)
        assert placed is not None and placed[1] == "Cover facts during scans"
        assert_placed(main, "library_statistics_retention", "cover_facts_at_scan")
        assert_placed(main, "cover_facts_at_scan", "cover_facts_read_workers")
        assert at_scan.currentData() == "record" and workers.value() == 2
        assert (workers.minimum(), workers.maximum()) == (1, 4)
        assert SETTING_DETAILS["cover_facts_at_scan"].option_values() == {"record", "off"}
        at_scan.setCurrentIndex(at_scan.findData("off"))
        workers.setValue(3)
        main.save_settings()
        with factory() as session:
            saved = UserSettingsRepository(session).load()
        assert (saved.cover_facts_at_scan, saved.cover_facts_read_workers) == ("off", 3)
        assert UserSettings().cover_facts_at_scan == "record"
    finally:
        main.close()
