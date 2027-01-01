"""Interrupt jobs after they have started, with real files and no external services."""

from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel
from tests.ui.test_uat_workflow import _accept_confirmations
from tests.ui.test_v08xr_track_menus import _open
from tests.ui.test_v0865_review_saved_covers import _library
from tests.ui.test_v0911_owner_checks import _songs
from tests.ui.test_v099k_decode_check import _idle, _names
from tests.unit.automation.plex_library import Song, opened_library
from tests.unit.automation.test_v0782_full_auto_plan import enable
from tests.unit.automation.test_v0782_tranche_jobs import Library
from tests.unit.automation.test_v0837rp_decode_verify_runs import _Decoder
from tests.unit.automation.test_v0911_changed_plans import _edit

from beatneat.application.activity_feed import read_activity
from beatneat.automation import decode_verify_runs
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_sync_controller import _SyncService
from beatneat.ui.track_context_menu import menu_action
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def test_back_during_paused_decode_and_continue_keep_exact_songs(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions, tracks = _library(tmp_path, ("one", "two", "three"), same_tags=False)
    before = _songs(tracks[0].parent)
    with sessions.begin() as session:
        UserSettingsRepository(session).save(UserSettings(decode_verify_workers=1))
    # Only replace the external decoder. Block the first read so the window can pause the job.
    decoder = _Decoder()
    entered, release = Event(), Event()

    def decode(path: str, ffmpeg: str | None, **kwargs: Any) -> tuple[Any, ...]:
        result = decoder(path, ffmpeg)
        entered.set()
        if not release.wait(10):
            raise RuntimeError("The first read was never released.")
        return result

    monkeypatch.setattr(decode_verify_runs, "resolve_ffmpeg", lambda _: "synthetic")
    monkeypatch.setattr(decode_verify_runs, "verify_detached", decode)
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: table.model().rowCount() == 3)
    table.selectRow(0)
    flags = QItemSelectionModel.SelectionFlag
    table.selectionModel().select(table.model().index(2, 0), flags.Select | flags.Rows)
    chosen = window.library_actions_controller.selected_inventory_paths()
    assert len(chosen) == 2

    def open_tool() -> None:
        menu, _ = _open(window, "library")
        tools = menu_action(menu, "open_in_tool").menu()
        next(item for item in tools.actions() if item.data() == "decode_verify").trigger()

    open_tool()
    page = window.shell._decode_page
    _idle(qtbot, page)
    assert page.start_button.text() == "Check 2 files" and not decoder.calls
    try:
        page.start_button.click()
        qtbot.waitUntil(entered.is_set)
        page.toggle_pause()
        assert page.paused
        page.header.back_button.click()
        qtbot.waitUntil(lambda: window.navigation.currentRow() == Workspace.LIBRARY)
        assert window.library_actions_controller.selected_inventory_paths() == chosen
        table.selectRow(1)
        open_tool()
        assert page._selection == chosen and page.paused
    finally:
        release.set()
    page.toggle_pause()
    _idle(qtbot, page)
    assert sorted(map(Path, decoder.calls)) == sorted(chosen)
    assert sorted(_names(page)) == sorted(path.name for path in chosen)
    assert all(page.table.item(row, 1).text() != "Not checked" for row in range(2))

    # Stop a recheck after the first file. Old results must not make this look complete.
    decoder.calls.clear()
    entered.clear()
    release.clear()
    try:
        page.start_button.click()
        qtbot.waitUntil(entered.is_set)
        with answer_with(cancel=True) as asked:
            page.cancel_button.click()
        assert len(asked) == 1
    finally:
        release.set()
    _idle(qtbot, page)
    assert len(decoder.calls) == 1 and Path(decoder.calls[0]) in chosen
    assert page._selection == chosen and page._ended == "early"
    assert sorted(_names(page)) == sorted(path.name for path in chosen)
    assert any(page.table.item(row, 1).text() == "Not checked" for row in range(2))
    decoder.calls.clear()
    page.start_button.click()
    _idle(qtbot, page)
    assert sorted(map(Path, decoder.calls)) == sorted(chosen)
    assert _songs(tracks[0].parent) == before
    window.close()


def test_restart_after_pilot_leaves_an_outside_edit_alone_through_undo(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path, monkeypatch, "pause")
    seed = library.seeded
    first, second, third = library.paths
    before = _songs(seed.media_directory)
    try:
        library.service.update_settings({"tranche_pilot_size": 1, "backup_strategy": "full_file"})
        paused = library.run(library.items(), stop_after_pilot=True)
        assert paused["status"] == "paused" and paused["stop_reason"] == "pilot_review"
        written = first.read_bytes()
        assert written != before[first]
        assert _songs(seed.media_directory) == {**before, first: written}
        assert before[first] in _songs(seed.backup_directory).values()
    finally:
        library.close()

    # The second song keeps its size and timestamp, but another program changed the bytes.
    changed = _edit(second)
    sessions = create_session_factory(create_database(seed.app_paths.database_path))
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    window.show()
    service = window._create_ui_automation_service()
    try:
        enable(service, seed, monkeypatch)
        result = service.execute_tranche(tranche_id=paused["tranche_id"])
        assert _songs(seed.media_directory) == {**before, first: written, second: changed}
        assert result["receipt"]["written_count"] == 1
        assert result["receipt"]["unwritten_check"]["changed"] == 1
        assert third.read_bytes() == before[third]
    finally:
        service.close()

    questions: list[str] = []
    _accept_confirmations(monkeypatch, questions)
    window.navigation.setCurrentRow(Workspace.ACTIVITY)
    (entry,) = [
        row
        for row in read_activity(sessions).entries
        if row.source == "full_auto" and row.undo_operation == "review.bulk_undo"
    ]
    assert entry.count == 1
    qtbot.waitUntil(lambda: not window.shell.undo_blocked_reason())
    window.activity_controller.undo(entry)
    qtbot.waitUntil(lambda: not window.activity_controller.busy, timeout=15_000)
    assert len(questions) == 1
    assert _songs(seed.media_directory) == {**before, second: changed}
    window.close()


def test_unticked_date_survives_sync_on_simulated_plex(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = Song("North", "Second", plex={"title": "Former", "date": "2003"})
    with opened_library(
        tmp_path, monkeypatch, [song], settings={"plex_sync_mode": "manual"}
    ) as lib:
        before = _songs(lib.root)
        window = MainWindow(lib.service.session_factory)
        qtbot.addWidget(window)
        window.show()
        controller = window.plex_sync_controller
        monkeypatch.setattr(controller, "plex_setup_blocker", lambda: None)
        monkeypatch.setattr(controller, "_connection_check", lambda: lambda: "")
        monkeypatch.setattr(
            controller, "_new_sync_service", lambda: _SyncService(lambda: lib.service)
        )
        questions: list[WriteConfirmationSpec] = []

        def confirm(parent: Any, spec: WriteConfirmationSpec) -> bool:
            questions.append(spec)
            return True

        monkeypatch.setattr("beatneat.ui.plex_sync_controller.confirm_write", confirm)
        controller.open_sync_page("tracks", tuple(lib.paths))
        page = window.tools_workspace.pages.currentWidget()
        qtbot.waitUntil(lambda: page.review is not None and not page.busy, timeout=15_000)
        rows = {row.chip: row for row in page.review.sent}
        assert set(rows) == {"title", "date"}
        page.table.rows.tick(rows["date"], False)
        (item,) = lib.plex.items.values()
        assert (item.title, item.date) == ("Former", "2003")
        page.apply_button.click()
        qtbot.waitUntil(
            lambda: bool(questions) and not page.busy and not controller.sync_job.active(),
            timeout=15_000,
        )
        (preview,) = questions
        assert [(row.field, row.after) for row in preview.rows] == [("Title", "Second")]
        (after,) = lib.plex.items.values()
        assert (after.title, after.date) == ("Second", "2003")
        assert lib.changes() == {"Second": {"date"}}
        assert _songs(lib.root) == before
        window.close()
