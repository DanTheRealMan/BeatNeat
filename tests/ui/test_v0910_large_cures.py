"""Large library regressions with synthetic counts and rows only."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject

from beatneat.application.job_progress import ScopeProgress
from beatneat.ui import messages_pages, review_messages
from beatneat.ui.home_workspace import HomeWorkspace
from beatneat.ui.library_page import LibraryPage
from beatneat.ui.review_queue_controller import ReviewQueueController
from beatneat.ui.tool_page_view import PAGE_CHECK, PAGE_REVIEW, ToolPageView
from beatneat.ui.tool_run import ToolRunPage


def test_home_uses_review_batch_in_either_refresh_order(qtbot):
    home = HomeWorkspace()
    qtbot.addWidget(home)
    window = QObject()
    window.home_workspace = home
    window._safe_mode = False
    window._provider_settings_ready = Mock(return_value=False)
    window.scan_controller = Mock()
    window.review_workspace = Mock()
    window.library_workspace = Mock()
    window.writer_lease_controller = Mock()
    window._user_settings = Mock()
    window._has_active_job = Mock(return_value=False)
    window._review_blocking_job = Mock(return_value=None)
    window.scan_controller._selected_scope_files = ()
    queue = ReviewQueueController(window)
    window.review_queue_controller = queue
    queue.awaiting_review_count = Mock(return_value=0)
    queue.to_decide_count = Mock(return_value=0)
    queue.show_review_rail_count_for_scope = Mock()
    page = Mock(_window=window)
    page.library_pipeline_counts.buttons = {"scanned": Mock()}
    summary = SimpleNamespace(
        total=453,
        approved=453,
        applied=0,
        fingerprint_ready=453,
        fingerprint_attention=0,
        review=0,
        preparing=0,
        no_changes=0,
        attention=0,
    )
    read = SimpleNamespace(
        scope_roots=(),
        scope_files=(),
        root_count=0,
        matroska_names=0,
        counts=SimpleNamespace(
            summary=summary, not_fingerprinted=0, ready_to_identify=0, identified=453
        ),
    )
    LibraryPage._show_summary(page, read)
    assert home._decision_counts == (0, 0)
    queue._review_pending_counts = {"approved": 2}
    queue.render_review_apply_bar()
    assert home._decision_counts == (0, 2)
    LibraryPage._show_summary(page, read)
    assert home._decision_counts == (0, 2)
    queue._review_rows_predate_write = True
    queue.render_review_apply_bar()
    assert not home.approvals_next


def test_no_old_track_limits():
    assert "256" not in review_messages.LIBRARY_ALBUM_DEEP_TIP()
    assert "256" not in messages_pages.LIBRARY_RENAME_CHOOSE()
    assert "100,000" not in review_messages.TOOL_SYNC_TRACKS_NEEDED()


def test_batched_check_waits_for_a_consistent_rate():
    now = 0.0
    progress = ScopeProgress(clock=lambda: now)
    progress.require_steady_pace = True
    progress.start(310091)
    for done in (600, 900, 1200, 14200, 27200):
        now += 1.1
        progress.advance(done)
        assert progress.eta_seconds() is None
    now += 1.1
    progress.advance(40200)
    assert progress.eta_seconds() == pytest.approx((310091 - 40200) * 1.1 / 13000)
    now += 1.1
    progress.advance(40300)
    assert progress.eta_seconds() is None


@pytest.mark.parametrize("state", ["paused", "idle"])
def test_stop_while_counting_never_claims_zero_total(state):
    page = SimpleNamespace(_rows=[])
    note = ToolRunPage._stopped_note(page, state, 0, 0, "")
    assert "0 of 0" not in note
    assert ("Continue" if state == "paused" else "Check") in note
    assert "3 of 10" in ToolRunPage._stopped_note(page, state, 3, 10, "")


@pytest.mark.parametrize("continuing", [True, False])
def test_continue_shows_check_step_but_load_more_stays_in_review(continuing):
    page = SimpleNamespace(
        _runner=SimpleNamespace(phase="audit"),
        _apply_paused=lambda: False,
        _refresh=False,
        _continuing=continuing,
        check_paused=lambda: False,
        _check_number=2,
        _audit_summary="partial",
    )
    view = SimpleNamespace(page=page, stopped_at=None, following_check=1, done=False)
    assert ToolPageView.step(view) == (PAGE_CHECK if continuing else PAGE_REVIEW)


def test_changed_file_review_breaks_out_missing_from_in_scope():
    from beatneat.ui.changed_files_results import review_fact

    values = {
        "total": 310091,
        "out_of_reach_count": 54595,
        "groups": {"everything": 116},
        "counts": {"remembered": 116},
    }
    text = review_fact(values, completed=False).replace(",", "")
    assert "309975 not checked" in text
    assert "54595 could not be reached" in text


def test_trim_does_not_fold_missing_into_not_checked():
    from beatneat.ui.audio_trim_page import PAGE_REVIEW, AudioTrimPage
    from beatneat.ui.audio_trim_words import left_open

    facts = {}
    page = SimpleNamespace(
        _trimming=False,
        _found={},
        _marks=[],
        _looked_at=None,
        _undo_runs=[],
        _view="",
        _left_open=lambda: left_open({"unreachable": 54595, "not_checked": 310091}, 0),
        steps=SimpleNamespace(set_facts=facts.update, set_current=lambda *a, **kw: None),
    )
    AudioTrimPage._show_steps(page, running=True, paused=False)
    assert "310091 not checked" in facts[PAGE_REVIEW].replace(",", "")


def test_selection_reports_batches_and_checks_active_paths_without_gui_walk(
    qtbot, tmp_path, monkeypatch
):
    from pathlib import Path
    from threading import current_thread, main_thread

    from tests.ui.test_v0834a_library_selection import _paged_window

    window = _paged_window(qtbot, tmp_path, count=4100)
    actions = window.library_actions_controller
    active = window.inventory_model.record_at(0).path.absolute()
    monkeypatch.setattr(window, "_active_background_processing_paths", lambda: frozenset({active}))
    original = Path.absolute
    gui_calls = []
    notes = []
    status = window.status_label.setText

    def absolute(path):
        if current_thread() is main_thread() and actions.every_filtered_row_selected is not None:
            if not path.name.startswith("track-"):
                return original(path)
            gui_calls.append(path)
        return original(path)

    monkeypatch.setattr(Path, "absolute", absolute)
    monkeypatch.setattr(window.status_label, "setText", lambda s: (notes.append(s), status(s)))
    actions.toggle_all_inventory_rows(True)
    qtbot.waitUntil(lambda: actions.every_filtered_row_selected is not None, timeout=30000)
    assert actions.inventory_selection_count() == 4100
    assert not window.library_page.delete_library_files_button.isEnabled()
    assert len(gui_calls) < 20
    assert any("2,000" in s and "4,100" in s for s in notes)
    monkeypatch.setattr(window, "_active_background_processing_paths", frozenset)
    actions.update_library_actions()
    assert window.library_page.delete_library_files_button.isEnabled()


def test_identify_enumerates_the_clicked_scope_on_worker(qtbot, tmp_path, monkeypatch):
    from threading import current_thread, main_thread

    from tests.ui.test_v0834a_library_selection import _paged_window

    from beatneat.application.library_processing import LibraryProcessingService
    from beatneat.db.library_processing_checkpoint_repository import (
        LibraryProcessingCheckpointRepository,
    )
    from beatneat.db.repositories import InventoryRepository

    window = _paged_window(qtbot, tmp_path)
    path = window.inventory_model.record_at(0).path
    window.scan_controller._selected_scope_files = (path,)
    seen = []
    called = []
    read = InventoryRepository.processing_paths
    begin = LibraryProcessingCheckpointRepository.begin

    def reading(repository, *args, **kwargs):
        seen.append(current_thread())
        return read(repository, *args, **kwargs)

    def saving(repository, *args, **kwargs):
        seen.append(current_thread())
        return begin(repository, *args, **kwargs)

    def process(service, paths, *args, **kwargs):
        called.append(paths)
        raise RuntimeError("synthetic stop before lookup")

    monkeypatch.setattr(InventoryRepository, "processing_paths", reading)
    monkeypatch.setattr(LibraryProcessingCheckpointRepository, "begin", saving)
    monkeypatch.setattr(LibraryProcessingService, "process", process)
    window.library_processing_controller.start_automatic_processing_from_inventory()
    window.scan_controller._selected_scope_files = ()
    qtbot.waitUntil(
        lambda: bool(called) and window._library_processing_thread is None, timeout=15000
    )
    assert called == [(path,)]
    assert len(seen) == 2 and main_thread() not in seen


def test_slow_artist_rows_yield_before_a_whole_batch(qtbot, monkeypatch):
    from tests.ui.test_v099i_artist_names import _artist, _checked, _Service
    from tests.ui.tool_pages import idle

    from beatneat.ui import tool_run

    # Simulate a costly row renderer without relying on scheduler timing.
    turns = []
    elapsed = 0
    original = ToolRunPage._write_rows
    fill = ToolRunPage._fill_rows

    def slow_rows(page, data, rows):
        nonlocal elapsed
        for row in rows:
            elapsed += 0.002
            original(page, data, [row])

    def measure(page, *args, **kwargs):
        before = elapsed
        result = fill(page, *args, **kwargs)
        turns.append(elapsed - before)
        return result

    monkeypatch.setattr(tool_run, "time", Mock(wraps=tool_run.time, perf_counter=lambda: elapsed))
    monkeypatch.setattr(ToolRunPage, "_write_rows", slow_rows)
    monkeypatch.setattr(ToolRunPage, "_fill_rows", measure)
    items = [_artist({f"Act {i}": 9, f"act {i}": 1}) for i in range(501)]
    page, _ = _checked(qtbot, _Service(items))
    idle(qtbot, page, lambda: not page.filling)
    assert max(turns) <= 0.25
    assert page.table.rowCount() == len(items)
    assert all(page.table.item(i, 0) is not None for i in range(len(items)))


def test_selection_rechecks_paths_and_exclusions_on_a_hash_collision(tmp_path, monkeypatch):
    from tests.ui.test_v0834a_library_selection import _insert_tracks

    from beatneat.domain.library import InventoryFilter
    from beatneat.ui import library_selection

    monkeypatch.setattr(library_selection, "hash", lambda path: 7, raising=False)
    picked = library_selection.read_filter_selection(
        _insert_tracks(tmp_path / "tracks.sqlite3", 3),
        inventory_filter=InventoryFilter(),
        sort_column=0,
        descending=False,
        model_generation=1,
    )
    from pathlib import Path

    active = frozenset({Path(picked.paths[1]).absolute()})
    assert picked.overlaps(active, set())
    assert not picked.overlaps(active, {picked.ids[1]})
    assert not picked.overlaps(frozenset({tmp_path / "absent.mp3"}), set())

    from dataclasses import replace

    with pytest.raises(ValueError, match="path index"):
        replace(picked, by_hash=None).overlaps(active, set())


@pytest.mark.parametrize("stop", [False, True])
def test_unproven_identify_scope_keeps_previous_checkpoint(qtbot, tmp_path, monkeypatch, stop):
    from threading import Event

    from tests.ui.test_v0834a_library_selection import _paged_window

    from beatneat.application.library_processing import LibraryProcessingService
    from beatneat.db.library_processing_checkpoint_repository import (
        LibraryProcessingCheckpointRepository,
    )
    from beatneat.db.repositories import InventoryRepository

    window = _paged_window(qtbot, tmp_path)
    controller = window.library_processing_controller
    path = window.inventory_model.record_at(0).path
    with window._session_factory.begin() as session:
        previous = LibraryProcessingCheckpointRepository(session)
        previous.begin((path,), selected_scope=True)
        previous.mark_resumable()
        before = previous.load()
    entered, release = Event(), Event()
    process = Mock(side_effect=AssertionError("must not identify"))
    monkeypatch.setattr(LibraryProcessingService, "process", process)

    def held_read(repository, scope, *, between_chunks):
        entered.set()
        assert release.wait(10)
        between_chunks()
        return ()

    monkeypatch.setattr(InventoryRepository, "processing_paths", held_read)
    try:
        controller.start_automatic_processing_from_inventory()
        qtbot.waitUntil(entered.is_set)
        assert window._has_active_job(ignore_library_processing=True)
        if stop:
            assert controller.job.cancel()
    finally:
        release.set()
    qtbot.waitUntil(lambda: controller.job.thread is None)
    process.assert_not_called()
    with window._session_factory() as session:
        assert LibraryProcessingCheckpointRepository(session).load() == before
    assert "retry Identify" in window.status_label.text()
