"""Part RA (0.8.36): Review and its writes at scale (300,000 tracks, 200,000 proposals).

Before 0.8.36, at 200,000 queue rows:

* saving a naming or path setting rebuilt the whole queue index on the GUI thread (98 s);
* Approve and Approve and apply now walked every row twice, building a ``Path`` per row (6.2 s
  for one proposal);
* after a write or an Undo, Review held every decision until the whole queue had been read again
  (92 s and more than 120 s);
* the queue's sorts sorted every row's text on the GUI thread (0.7-2.8 s);
* a filter selected its first match (keep the selection, or select nothing);
* a Library removal into the recovery folder had no Undo in the desktop.

Each test checks that the results are the ones the slower way gave.
"""

from __future__ import annotations

import random
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from tests.ui.test_v0833a_responsive_review import _item, _Reads, _settled, _window

import beatneat.ui.review_approvals_controller as approvals_module
import beatneat.ui.review_queue_controller as queue_module
import beatneat.ui.review_queue_index as index_module
from beatneat.application.home_overview import RecentChange
from beatneat.config import UserSettings
from beatneat.domain.identification import ReviewQueueItem
from beatneat.ui.review_queue_index import (
    CELL_KEYS,
    CELL_TEXTS,
    CELL_TONE,
    ReviewQueueIndex,
    build_review_queue_index,
    patched,
    redrawn_for,
)
from beatneat.ui.review_queue_model import ReviewQueueModel

_WAIT_MS = 30_000


def _queue(folder: Path, count: int) -> list[ReviewQueueItem]:
    """Rows with every state the index draws: applied, damaged, metadata-only, unchanged."""

    rows: list[ReviewQueueItem] = []
    for index in range(count):
        item = _item(folder, index, current_track_number=index % 9 + 1, current_track_total=9)
        if index % 11 == 0:
            item = replace(item, candidate_status="applied", review_state="not_ready")
        if index % 17 == 0:
            item = replace(item, damaged_source=True, damage_summary="Truncated")
        if index % 5 == 0:
            item = replace(
                item,
                current_title=item.proposed_title,
                current_artist=item.proposed_artist,
                current_album=item.proposed_album,
                effective_change_state="no_changes",
                current_artwork_count=index % 2,
            )
        if index % 13 == 0:
            item = replace(item, duration_kind="edit", duration_delta_percent=-12.0)
        rows.append(item)
    return rows


def _shown(index: ReviewQueueIndex) -> object:
    """What an index shows and counts, row by row (``ReviewQueueIndex`` compares by identity)."""

    return (
        [cells[CELL_TEXTS] for cells in index.cells],
        [cells[CELL_TONE] for cells in index.cells],
        [cells[CELL_KEYS] for cells in index.cells],
        [index.flags[item.path][1:] for item in index.items],
        {path: kind for path, (_item, kind) in index.path_kinds.items()},
        index.keys,
        index.path_keys,
        index.absolute_keys,
        index.parent_keys,
        index.ancestor_keys,
        index.search_texts,
        index.applied,
        index.decide,
        index.awaits_apply,
        index.user_action,
        index.counts,
        index.kinds,
        index.state_pairs,
    )


# --- the index -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"naming_template": "{album}/{track:02} - {title}"},
        {"path_update_mode": "keep_current"},
        {"duration_display": "seconds"},
        {"include_disc_when_single": True, "duration_display": "seconds"},
    ],
)
def test_a_redraw_for_other_settings_is_the_index_built_again(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    items = _queue(tmp_path / "lib", 240)
    roots = (tmp_path / "lib",)
    settings = UserSettings(duration_display="minutes_seconds")
    index = build_review_queue_index(items, settings=settings, roots=roots)
    other = settings.model_copy(update=changes)

    redrawn = redrawn_for(index, settings=other, roots=roots, previous=items)
    fresh = build_review_queue_index(items, settings=other, roots=roots)

    assert _shown(redrawn) == _shown(fresh)
    assert redrawn.draws_with(other, roots)
    # Only the State, Integrity and (0.8.58) Changes texts can change; unchanged rows keep
    # their cells.
    assert redrawn.changed_columns is not None and redrawn.changed_columns <= {6, 7, 8}
    assert redrawn.unchanged == [
        new is old for new, old in zip(redrawn.cells, index.cells, strict=True)
    ]
    # Other library roots draw the rows again too.
    moved_roots = (tmp_path / "lib" / "Artist 3",)
    assert _shown(redrawn_for(index, settings=other, roots=moved_roots)) == _shown(
        build_review_queue_index(items, settings=other, roots=moved_roots)
    )


def test_a_patch_is_the_index_built_again_for_the_patched_rows(tmp_path: Path) -> None:
    # In queue order (confidence, then the record), as the queue lists them.
    items = sorted(
        _queue(tmp_path / "lib", 300),
        key=lambda item: (-item.confidence_score, item.inventory_record_id),
    )
    roots = (tmp_path / "lib",)
    settings = UserSettings()
    index = build_review_queue_index(items, settings=settings, roots=roots)
    for column in (0, 2, 4, 6):
        index.prepare_sort(column, False)
    index.prepare_sort(6, True)
    applied = replace(
        items[4], candidate_status="applied", review_state="not_ready", proposed_title="Zz new"
    )
    renamed = replace(items[9], path=str(tmp_path / "lib" / "Renamed" / "new name.mp3"))
    joined = _item(tmp_path / "lib", 900, confidence_score=0.55)

    result = patched(
        index,
        (applied, renamed, joined),
        (items[20].inventory_record_id, 123_456),
        settings=settings,
        roots=roots,
        artwork_path=None,
        previous=items,
        orders=True,
    )
    expected_rows = [
        applied if position == 4 else renamed if position == 9 else item
        for position, item in enumerate(items)
        if position != 20
    ]
    position = next(
        (
            number
            for number, item in enumerate(expected_rows)
            if (-item.confidence_score, item.inventory_record_id) > (-0.55, 901)
        ),
        len(expected_rows),
    )
    expected_rows.insert(position, joined)
    fresh = build_review_queue_index(expected_rows, settings=settings, roots=roots)

    assert list(result.items) == expected_rows
    assert _shown(result) == _shown(fresh)
    assert result.unchanged is not None and result.unchanged.count(False) == 3
    # The ranks carried over order every row as its texts do (the changed rows among them).
    for column, descending in ((0, False), (2, False), (4, False), (6, False), (6, True)):
        keys = [cells[CELL_KEYS][column] for cells in result.cells]
        assert result.full_order(column, descending) == sorted(
            range(len(keys)), key=keys.__getitem__, reverse=descending
        )


def test_the_model_sorts_by_the_index_ranks_as_by_the_texts(tmp_path: Path) -> None:
    generator = random.Random(836)
    items = _queue(tmp_path / "lib", 400)
    index = build_review_queue_index(items, settings=UserSettings(), roots=(tmp_path / "lib",))
    for column in range(8):
        index.prepare_sort(column, generator.random() < 0.5)
    index.prepare_sort(2, False)
    index.prepare_sort(2, True)
    shown_rows = sorted(generator.sample(range(len(items)), 150))
    for rows in (list(range(len(items))), shown_rows):
        ranked = ReviewQueueModel()
        plain = ReviewQueueModel()
        ranked.reset_rows(rows, index.cells, cells_source=index, orders=index)
        plain.reset_rows(rows, index.cells)
        for column, order in (
            (1, Qt.SortOrder.AscendingOrder),
            (6, Qt.SortOrder.DescendingOrder),
            (3, Qt.SortOrder.DescendingOrder),
            (0, Qt.SortOrder.AscendingOrder),
            (4, Qt.SortOrder.DescendingOrder),
            (7, Qt.SortOrder.AscendingOrder),
            (2, Qt.SortOrder.AscendingOrder),
            (2, Qt.SortOrder.DescendingOrder),  # from the other full order of the column
            (2, Qt.SortOrder.AscendingOrder),
        ):
            ranked.sort(column, order)
            plain.sort(column, order)
            assert ranked.rows == plain.rows, (column, order)
    # A column whose drawn texts differ from the index's sorts by its texts.
    stale = ReviewQueueModel()
    stale.reset_rows(range(5), index.cells[:5], orders=index, stale_columns=frozenset({6}))
    assert stale._indexed_order(6, False) is None


# --- the window ----------------------------------------------------------------------------------


def _desktop(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: int) -> Any:
    reads = _Reads(_queue(tmp_path, rows)).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, rows), timeout=_WAIT_MS)
    return window, reads


def test_a_naming_setting_is_drawn_off_the_gui_thread_while_review_holds(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = 1_500
    window, reads = _desktop(qtbot, tmp_path, monkeypatch, rows)
    controller = window.review_queue_controller
    built_on: list[str] = []
    redrawn_on: list[str] = []
    real_build = index_module.build_review_queue_index
    real_redraw = queue_module.redrawn_for

    def build(*args: Any, **kwargs: Any) -> ReviewQueueIndex:
        built_on.append(threading.current_thread().name)
        return real_build(*args, **kwargs)

    def redraw(*args: Any, **kwargs: Any) -> ReviewQueueIndex:
        redrawn_on.append(threading.current_thread().name)
        return real_redraw(*args, **kwargs)

    monkeypatch.setattr(queue_module, "build_review_queue_index", build)
    monkeypatch.setattr(queue_module, "redrawn_for", redraw)
    gate = threading.Event()
    real_kinds = queue_module.path_change_kinds

    def kinds(rows_: Any, **kwargs: Any) -> Any:
        gate.wait(10)
        return real_kinds(rows_, **{**kwargs, "processes": 1})

    monkeypatch.setattr(queue_module, "path_change_kinds", kinds)
    reads_before = len(reads.queue_threads)
    settings = window._user_settings.model_copy(update={"path_update_mode": "keep_current"})
    window._user_settings = settings
    # The settings save asks for the index before it asks for the redraw: never drawn here.
    controller.review_queue_index()
    assert controller._review_redraw_pending
    controller.redraw_for_settings()  # the redraw running serves it

    assert controller._review_redraw_pending
    assert controller.review_refresh_holds()
    assert "refreshing" in window.review_page.review_filter_count.text()
    controller.show_review_queue(list(window._review_items))  # a filter meanwhile: no rebuild
    gate.set()
    qtbot.waitUntil(lambda: not controller._review_redraw_pending, timeout=_WAIT_MS)

    assert redrawn_on and "MainThread" not in redrawn_on
    assert "MainThread" not in built_on
    assert len(reads.queue_threads) == reads_before  # the queue was not read again
    expected = build_review_queue_index(
        window._review_items, settings=settings, roots=window._review_root_paths
    )
    assert _shown(controller.review_queue_index()) == _shown(expected)
    assert not controller.review_refresh_holds()


def test_after_a_decision_only_its_rows_are_read_again(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(queue_module, "_FULL_READ_AFTER_CHANGES_MS", 300)
    rows = 1_200
    window, reads = _desktop(qtbot, tmp_path, monkeypatch, rows)
    controller = window.review_queue_controller
    # 0.8.37: the wait is the saved review_queue_reread_seconds now (30 s by default), which
    # outranks the module default patched above; the test asks for 300 ms directly.
    monkeypatch.setattr(controller, "full_read_after_changes_ms", lambda: 300)
    target = window._review_items[7]
    approved = replace(target, review_state="approved", candidate_status="selected")
    read_on: list[str] = []
    asked: list[int] = []

    class _Rows:
        rows = (approved,)
        gone: tuple[int, ...] = ()

    def read_queue_rows(_session: object, *, record_ids: Any, paths: Any) -> _Rows:
        read_on.append(threading.current_thread().name)
        asked.extend(record_ids)
        return _Rows()

    monkeypatch.setattr(queue_module, "read_queue_rows", read_queue_rows)
    reads.items = [approved if item.path == target.path else item for item in reads.items]
    full_reads = len(reads.queue_threads)

    controller.reload_review_queue(changed_paths=(Path(target.path),))
    assert controller.review_refresh_holds()
    qtbot.waitUntil(lambda: not controller.review_refresh_holds(), timeout=_WAIT_MS)

    assert read_on and "MainThread" not in read_on
    assert target.inventory_record_id in asked
    assert len(reads.queue_threads) == full_reads  # no whole-queue read held Review
    row = controller.review_items_at((Path(target.path),))[Path(target.path)]
    assert row.review_state == "approved"
    # The whole queue is read again later, without holding Review.
    qtbot.waitUntil(lambda: len(reads.queue_threads) > full_reads, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: _settled(window, rows), timeout=_WAIT_MS)
    assert not controller.review_refresh_holds()


def test_approving_finds_the_selected_rows_without_a_path_per_row(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = 3_000
    window, _reads = _desktop(qtbot, tmp_path, monkeypatch, rows)
    made: list[object] = []
    real_path = approvals_module.Path

    def counting_path(*parts: Any) -> Path:
        made.append(parts)
        return real_path(*parts)

    monkeypatch.setattr(approvals_module, "Path", counting_path)
    # Only the synchronous part is measured: the approval itself waits for the shown row.
    monkeypatch.setattr(
        window.review_selection_controller, "after_selection_shown", lambda _step: None
    )
    controller = window.review_approvals_controller
    page = window.review_page
    page.review_table.selectionModel().select(
        page.review_model.index(1, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    targets = controller.selected_review_targets()
    controller.approve_and_apply_selected()

    assert len(targets) == 1
    assert len(made) < 50  # one Path per selected row, not two per queue row


def test_a_review_filter_keeps_the_selection_or_selects_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _reads = _desktop(qtbot, tmp_path, monkeypatch, 60)
    page = window.review_page
    target_row = next(
        row
        for row in range(page.review_model.rowCount())
        if "Title 1" in page.review_model.item(row, 2).text()
    )
    target = page.review_model.item(target_row, 2).text()
    page.review_table.selectionModel().select(
        page.review_model.index(target_row, 0),
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )

    page.review_search_box.setText(target.casefold())
    window.review_queue_controller._apply_review_filter()
    selected = page.review_table.selectionModel().selectedRows()
    assert [page.review_model.item(index.row(), 2).text() for index in selected] == [target]

    page.review_search_box.setText("no proposal is called this")
    window.review_queue_controller._apply_review_filter()
    page.review_search_box.setText("title 2")
    window.review_queue_controller._apply_review_filter()
    assert page.review_model.rowCount() > 0
    assert page.review_table.selectionModel().selectedRows() == []


def test_a_removal_into_recovery_is_undone_from_home_and_activity(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.ui.library_delete_controller as delete_module

    window, _reads = _desktop(qtbot, tmp_path, monkeypatch, 5)
    removed = tmp_path / "Artist 1" / "track-00001.mp3"
    calls: list[tuple[str, object]] = []

    class _Service:
        def preview_recovery_restore(self, *, operation_ids: list[str]) -> dict[str, object]:
            calls.append(("preview", tuple(operation_ids)))
            return {
                "confirmation_id": "preview-1",
                "restorable": [{"operation_id": "op-1", "path": str(removed), "size_bytes": 10}],
            }

        def execute_recovery_restore(self, **options: Any) -> dict[str, object]:
            calls.append(("execute", options["confirmation_id"]))
            return {"restored": [{"operation_id": "op-1", "path": str(removed)}], "failed": []}

    monkeypatch.setattr(window, "_automation_service_for_window", lambda: _Service())
    confirmations: list[str] = []

    def confirm(_parent: object, spec: Any, **_options: object) -> bool:
        confirmations.append(spec.title)
        return True

    monkeypatch.setattr(delete_module, "confirm_write", confirm)
    controller = window.library_delete_controller
    change = RecentChange(
        category="library_removal",
        is_undo=False,
        journal="recovery",
        operation_ids=("op-1",),
        count=1,
        moved=0,
        last_at=window_now(),
        first_at=window_now(),
        name=removed.name,
        path=str(removed),
    )
    assert window.shell.undo_route(change) is None  # not a removal of this session
    controller._managed_removals["op-1"] = removed
    route = window.shell.undo_route(change)
    assert route is not None

    route()
    qtbot.waitUntil(lambda: ("execute", "preview-1") in calls, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: not controller.job.active(), timeout=_WAIT_MS)

    assert calls[0] == ("preview", ("op-1",))
    assert confirmations == ["Restore 1 file from the recovery folder"]
    assert "Restored 1 file" in window.status_label.text()
    assert window.shell.undo_route(change) is None  # restored: no Undo any more
    assert controller.job.label == "Moving files to recovery"


def test_a_finished_removal_into_recovery_offers_its_undo_in_home_and_activity(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """U-14 end to end (the sweep, 1,500 tracks): the execute result names the removals into
    Recovery folder, and Home and Activity read their rows again. An Activity opened before
    the removal kept its old rows, so the removal's row and its Undo never showed."""

    window, _reads = _desktop(qtbot, tmp_path, monkeypatch, 5)
    removed = tmp_path / "Artist 1" / "track-00001.mp3"
    controller = window.library_delete_controller
    activity = window.activity_controller
    activity._stale = False
    window.shell._home_stale = False
    controller._library_delete_phase = "execute"
    controller._library_delete_error = None
    controller._library_delete_paths = (removed,)
    controller._library_delete_result = {
        "completed": [
            {
                "operation_id": "op-1",
                "receipt": {"destination": "managed_recovery", "path": str(removed)},
            },
            {
                "operation_id": "op-2",
                "receipt": {"destination": "windows_recycle_bin", "path": str(removed)},
            },
        ],
        "completed_count": 2,
        "failed": [],
        "failed_count": 0,
    }
    controller._on_library_delete_thread_finished()

    assert controller.can_restore(("op-1",))
    assert not controller.can_restore(("op-2",))  # the Recycle Bin restores its own
    assert not controller.can_restore(("op-1", "op-2"))  # a row is undone whole or not at all
    # Neither is shown (Review is), so each reads when it is opened next.
    assert activity._stale
    assert window.shell._home_stale


def window_now() -> Any:
    from datetime import UTC, datetime

    return datetime.now(UTC)


def test_a_rows_refresh_never_reads_the_whole_queue_on_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The partial read runs on a worker; a failed one falls back to the whole queue."""

    window, reads = _desktop(qtbot, tmp_path, monkeypatch, 40)
    controller = window.review_queue_controller

    def failing(_session: object, **_options: object) -> Any:
        raise RuntimeError("the database is away")

    monkeypatch.setattr(queue_module, "read_queue_rows", failing)
    before = len(reads.queue_threads)
    controller.reload_review_queue(changed_paths=(Path(window._review_items[0].path),))
    qtbot.waitUntil(lambda: len(reads.queue_threads) > before, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: not controller.review_refresh_holds(), timeout=_WAIT_MS)
    assert all(thread is not threading.main_thread() for thread in reads.queue_threads)


def test_the_selected_proposals_cover_search_does_not_hold_a_rename(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """U-21: Rename was refused (the click lost) while the automatic cover search ran."""

    from PySide6.QtCore import QThread

    from beatneat.ui.filename_rename_controller import rename_job_conflict

    window, _reads = _desktop(qtbot, tmp_path, monkeypatch, 5)
    search = QThread(window)
    window.artwork_lookup_controller.job.thread = search
    try:
        window._cover_art_operation = "discovery"
        assert window._has_active_job()
        assert not rename_job_conflict(window)
        # The Library's action update passed its own busy (the search counted) to Rename's
        # readiness, so Rename was disabled while the search ran and a click then did nothing.
        actions = window.library_actions_controller
        seen: list[bool] = []
        real_readiness = actions.rename_readiness

        def readiness(count: int, source: str, *, busy: bool | None = None) -> Any:
            seen.append(rename_job_conflict(window) if busy is None else busy)
            return real_readiness(count, source, busy=busy)

        monkeypatch.setattr(actions, "rename_readiness", readiness)
        actions.update_library_actions()
        assert seen and not any(seen)
        # The Undo routes (Home, Activity, the Review and Activity Undo buttons) too: a bulk
        # Undo pressed as the search started said "waiting for the active task" and was lost.
        assert window.shell.undo_blocked_reason() == ""
        assert not window._has_active_job(ignore_identification=True, ignore_cover_discovery=True)
        # A read-only cover search can run beside a confirmed Apply or Undo. A cover write
        # still holds both until that transaction finishes.
        import beatneat.ui.review_apply_controller as apply_module

        started: list[object] = []
        monkeypatch.setattr(
            apply_module.thread_lifetime,
            "start_worker",
            lambda thread, _w, asked=True: started.append(thread),
        )
        apply = window.review_apply_controller
        for cover_operation, starts in (("discovery", True), ("embed", False)):
            window._cover_art_operation = cover_operation
            for action in ("apply", "bulk_undo"):
                started.clear()
                apply._start_file_mutation(lambda: None, action=action, status="Writing…")
                assert bool(started) is starts, (cover_operation, action)
                if started:
                    apply.mutation_job.thread = apply.mutation_job.worker = None
        assert rename_job_conflict(window)
        assert window.shell.undo_blocked_reason() != ""
        window._cover_art_operation = "discovery"
        window.library_delete_controller.job.thread = QThread(window)
        assert rename_job_conflict(window)  # any other job still holds a rename
        assert window.shell.undo_blocked_reason() != ""
    finally:
        window.library_delete_controller.job.thread = None
        window.artwork_lookup_controller.job.thread = None
        window._cover_art_operation = None


def test_parallel_fresh_index_rows_match_the_serial_projection(tmp_path: Path) -> None:
    from beatneat.application.parallel_work import SHARED_POOL, shutdown_worker_pool

    settings = UserSettings(
        path_update_mode="keep_current",
        over_long_paths="shorten",
        research_confidence_routing="calibrated",
    )
    roots = (tmp_path,)
    items = _queue(tmp_path, 2_050)
    serial = build_review_queue_index(items, settings=settings, roots=roots)

    shutdown_worker_pool(wait_seconds=5.0)
    try:
        parallel = build_review_queue_index(items, settings=settings, roots=roots, processes=2)
        assert SHARED_POOL.started > 0
    finally:
        shutdown_worker_pool(wait_seconds=5.0)

    assert _shown(parallel) == _shown(serial)
    assert parallel.facets() == serial.facets()
