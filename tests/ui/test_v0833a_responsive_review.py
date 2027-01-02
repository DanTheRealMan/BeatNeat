"""Part RA (0.8.33): Review responds within about 100 ms on a production-size library.

On production's 11.45 GB database the Review page held the GUI thread for 10 s on every visit
(eight ``QStandardItem`` objects per proposal, every row's path parsed again for the rail's
count), 3-4 s per row selection (the candidates, dossier, why, approval, roots, tags and cover
read on the GUI thread; 28 s when the genre counts had expired) and 1.4 s per summary. Now:

* the table is a model over the loaded rows (``ReviewQueueModel``) whose cells, counts and scope
  keys the read's worker computes (``review_queue_index``), with the standard model's order;
* a selection is read on a worker; only the newest selection's result shows, the decisions
  that act on the shown candidate wait for it, and an action asked meanwhile runs once it is
  shown (never on another row);
* the summary's counts are read on a worker and remembered under the change generations;
* the genre counts are never read for a selection, and are refreshed ahead in the background.

Everything is synthetic: the reads are fakes that record the thread they ran on.
"""

from __future__ import annotations

import gc
import os
import random
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest
from PySide6.QtCore import QItemSelectionModel, QPersistentModelIndex, Qt, QTimer
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtTest import QSignalSpy
from tests.ui.progress_wait import wait_for_progress

import beatneat.application.genre_policy as genre_policy_module
import beatneat.ui.review_queue_controller as queue_module
import beatneat.ui.review_records as records_module
import beatneat.ui.review_selection_controller as selection_module
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import (
    CandidateRecord,
    EvidenceItem,
    ReviewDossier,
    ReviewQueueItem,
)
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot
from beatneat.ui import backup_controls as backup_controls_module
from beatneat.ui.app import GUI_SWITCH_INTERVAL_SECONDS
from beatneat.ui.damaged_sources_panel import DamagedSourceRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_items import operation_scope_matcher
from beatneat.ui.review_queue_index import (
    ReviewQueueIndex,
    build_review_queue_index,
    patched,
    scope_key,
)
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.review_records import (
    CurrentCoverRead,
    ReviewCandidateDetails,
    ReviewSelectionLoad,
)
from beatneat.ui.review_selection_controller import SELECTION_READ_FAILED_TEXT

_WAIT_MS = 30_000
# The longest the event loop may stand still (CI machines are slower than the desktop).
# CI's Linux runners share their CPUs between eight test lanes: twice the budget there.
_MAX_STALL_MS = 300.0 if os.environ.get("GITHUB_ACTIONS") == "true" else 150.0


@pytest.fixture(autouse=True)
def _desktop_switch_interval() -> Iterator[None]:
    """The desktop application's GIL switch interval (``launch_app``)."""

    previous = sys.getswitchinterval()
    sys.setswitchinterval(GUI_SWITCH_INTERVAL_SECONDS)
    yield
    sys.setswitchinterval(previous)


def _item(folder: Path, index: int, **changes: object) -> ReviewQueueItem:
    item = ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(folder / f"Artist {index % 7}" / f"track-{index:05d}.mp3"),
        current_title=None,
        current_artist=None,
        current_album=None,
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"Title {index % 13}",
        proposed_artist=f"Artist {index % 7}",
        proposed_album="Album",
        confidence_score=(index % 10) / 10,
        candidate_count=1,
        review_state="required" if index % 3 else "approved",
        provider="Synthetic",
        reason="Synthetic evidence",
        candidate_status="proposed" if index % 3 else "selected",
    )
    return replace(item, **changes) if changes else item


def _candidate(item: ReviewQueueItem) -> CandidateRecord:
    return CandidateRecord(
        id=item.top_candidate_id,
        inventory_record_id=item.inventory_record_id,
        provider="Synthetic",
        provider_recording_id=None,
        provider_release_id=None,
        title=item.proposed_title,
        artist=item.proposed_artist,
        album=item.proposed_album,
        release_group_id=None,
        release_date=None,
        original_release_date=None,
        edition=None,
        source_url=None,
        confidence_score=item.confidence_score,
        recording_confidence_score=None,
        release_confidence_score=None,
        rank=1,
        status=item.candidate_status,
        query_summary="synthetic",
        retrieved_at=datetime(2026, 11, 20, tzinfo=UTC),
    )


def _load(generation: int, item: ReviewQueueItem) -> ReviewSelectionLoad:
    candidate = _candidate(item)
    evidence = EvidenceItem(
        source="Synthetic",
        kind="fingerprint",
        supports=True,
        weight=0.5,
        summary="Synthetic evidence",
        source_url=None,
        retrieved_at=datetime(2026, 11, 20, tzinfo=UTC),
    )
    return ReviewSelectionLoad(
        generation=generation,
        path=item.path,
        candidates=(candidate,),
        details=ReviewCandidateDetails(
            candidate.id, ReviewDossier(candidate, (evidence,)), None, None
        ),
        current_tags=None,
        roots=(),
        cover=CurrentCoverRead(),
    )


class _Reads:
    """The queue read and the selection read replaced: synthetic rows, the threads the reads
    ran on, and a gate that holds a selection read until it is opened."""

    def __init__(self, items: list[ReviewQueueItem]) -> None:
        self.items = items
        self.queue_threads: list[threading.Thread] = []
        self.selection_threads: list[threading.Thread] = []
        self.selection_paths: list[str] = []
        self.queue_steps = 0
        self.gate = threading.Event()
        self.gate.set()
        self.fail = False

    def install(self, monkeypatch: pytest.MonkeyPatch) -> _Reads:
        reads = self
        pause = queue_module.pause_for_gui

        def between_rows() -> None:
            # The queue worker yields between rows of the index, redraw and sort.
            reads.queue_steps += 1
            pause()

        def list_full_queue(_repository: object, **_filters: object) -> list[ReviewQueueItem]:
            reads.queue_threads.append(threading.current_thread())
            return list(reads.items)

        def read_review_selection(
            _factory: object, *, generation: int, path: str, **_options: object
        ) -> ReviewSelectionLoad:
            reads.selection_threads.append(threading.current_thread())
            reads.selection_paths.append(path)
            reads.gate.wait(10)
            if reads.fail:
                raise RuntimeError("the database is away")
            item = next(value for value in reads.items if value.path == path)
            return _load(generation, item)

        monkeypatch.setattr(queue_module, "pause_for_gui", between_rows)
        monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", list_full_queue)
        monkeypatch.setattr(selection_module, "read_review_selection", read_review_selection)
        return self

    def wait_for(self, qtbot: Any, done: Callable[[], bool], *, idle_ms: int = 120_000) -> None:
        wait_for_progress(
            qtbot,
            done,
            lambda: (len(self.queue_threads), self.queue_steps, len(self.selection_threads)),
            idle_ms=idle_ms,
        )


def _window(
    qtbot: Any, tmp_path: Path, *, defer: bool = True, backup_directory: str | None = None
) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    # 0.8.58: every state, so the whole synthetic queue (approved rows too) is listed.
    window = MainWindow(
        factory,
        user_settings=UserSettings(review_start_state="all", backup_directory=backup_directory),
        defer_startup_work=defer,
    )
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    return window


def _settled(window: MainWindow, rows: int) -> bool:
    return (
        not window.review_queue_controller._review_queue_runner.busy
        and window.review_page.review_model.rowCount() == rows
        and not window.review_selection_controller.selection_pending
    )


class _Heartbeat:
    """A 10 ms timer on the GUI thread: its longest gap is how long the event loop stood still."""

    def __init__(self) -> None:
        self.times: list[float] = []
        self.timer = QTimer()
        self.timer.setInterval(10)
        self.timer.timeout.connect(lambda: self.times.append(time.perf_counter()))

    def __enter__(self) -> _Heartbeat:
        self.times.append(time.perf_counter())
        self.timer.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.timer.stop()
        self.times.append(time.perf_counter())

    def longest_ms(self) -> float:
        return (
            max(
                (
                    later - earlier
                    for earlier, later in zip(self.times, self.times[1:], strict=False)
                ),
                default=0.0,
            )
            * 1000
        )


# --- the model ----------------------------------------------------------------------------------


def _standard_model(rows: list[tuple[str, ...]]) -> QStandardItemModel:
    model = QStandardItemModel(0, len(rows[0]))
    for index, texts in enumerate(rows):
        items = [QStandardItem(text) for text in texts]
        items[0].setData(index, Qt.ItemDataRole.UserRole)
        model.appendRow(items)
    return model


def test_the_model_sorts_as_the_standard_model_did(qtbot: Any) -> None:
    """A stable sort of the current order by the column's text in Qt's string order (UTF-16
    code units, case-sensitive); descending keeps equal rows in their order."""

    generator = random.Random(833)
    words = ["b", "B", "a", "ä", "Ab", "ab", "", "10%", "9%", "𝄞 clef", "ﬁne", "z"]
    rows = [tuple(generator.choice(words) for _column in range(8)) for _row in range(300)]
    from beatneat.ui.review_queue_index import review_cells

    model = ReviewQueueModel()
    model.reset_rows(range(len(rows)), [review_cells(texts, None) for texts in rows])
    standard = _standard_model(rows)
    for column, order in (
        (3, Qt.SortOrder.AscendingOrder),
        (6, Qt.SortOrder.DescendingOrder),
        (0, Qt.SortOrder.AscendingOrder),
        (4, Qt.SortOrder.DescendingOrder),
        (4, Qt.SortOrder.AscendingOrder),
    ):
        model.sort(column, order)
        standard.sort(column, order)
        assert [model.source_index(row) for row in range(len(rows))] == [
            standard.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(len(rows))
        ]


def test_the_selection_follows_its_rows_when_the_model_sorts(qtbot: Any) -> None:
    from beatneat.ui.review_queue_index import review_cells

    model = ReviewQueueModel()
    texts = ["c", "a", "d", "b"]
    model.reset_rows(range(4), [review_cells((text,) * 8, None) for text in texts])
    selection = QItemSelectionModel(model)
    selection.select(
        model.index(0, 0),
        QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
    )
    kept = QPersistentModelIndex(model.index(2, 0))
    model.sort(0, Qt.SortOrder.AscendingOrder)

    assert [model.item(row, 0).text() for row in range(4)] == ["a", "b", "c", "d"]
    assert [index.row() for index in selection.selectedRows()] == [2]  # "c" moved to row 2
    assert kept.row() == 3  # "d"
    assert model.item(1, 0).data(Qt.ItemDataRole.UserRole) == 3
    assert model.item(1, 1).data(Qt.ItemDataRole.UserRole) is None
    assert model.item(0, 0).toolTip() == ""
    assert not model.flags(model.index(0, 0)) & Qt.ItemFlag.ItemIsEditable
    model.set_state_text(0, "Approved")
    assert model.item(0, 6).text() == "Approved"
    assert model.removeRows(0, 2)
    assert model.rowCount() == 2


# --- the index ----------------------------------------------------------------------------------


def test_review_scope_caches_stay_bounded_across_fifty_selections(tmp_path: Path) -> None:
    roots = (tmp_path / "Library",)
    items = [_item(roots[0], position) for position in range(50)]
    index = build_review_queue_index(items, settings=UserSettings(), roots=roots)
    for position, item in enumerate(items):
        scope = scope_key((), (Path(item.path),))
        assert index.in_scope(scope).index(True) == position
        assert index.waiting_count(scope) <= 1

    assert len(index._scopes) <= 4
    assert len(index._counts_by_scope) <= 4
    first = scope_key((), (Path(items[0].path),))
    assert sum(index.in_scope(first)) == 1


def test_review_row_patch_recounts_after_a_scope_mask_was_evicted(tmp_path: Path) -> None:
    roots = (tmp_path / "Library",)
    settings = UserSettings()
    items = [_item(roots[0], position) for position in range(10)]
    index = build_review_queue_index(items, settings=settings, roots=roots)
    first = scope_key((), (Path(items[1].path),))
    assert index.awaiting_review_count(first) == 1
    for item in items[2:]:
        index.in_scope(scope_key((), (Path(item.path),)))
    assert first not in index._scopes

    changed = replace(items[1], review_state="approved", candidate_status="selected")
    updated = patched(index, (changed,), (), settings=settings, roots=roots, artwork_path=None)
    assert updated.awaiting_review_count(first) == 0


def test_an_identical_review_read_reuses_the_published_index(tmp_path: Path) -> None:
    settings = UserSettings()
    roots = (tmp_path,)
    items = [_item(tmp_path, position) for position in range(50)]
    index = build_review_queue_index(items, settings=settings, roots=roots)
    reread = records_module.ReviewQueueLoad(
        generation=2, settings=settings, roots=roots, previous=items, previous_index=index
    ).loaded([replace(item) for item in items])

    assert reread.index is index
    assert reread.items is index.items


def test_review_cell_values_leave_the_cycle_collectors_working_set(tmp_path: Path) -> None:
    item = _item(tmp_path, 0)
    index = build_review_queue_index((item,), settings=UserSettings(), roots=(tmp_path,))
    # The inner text and key tuples can be visited after the containing tuple.
    gc.collect(2)
    gc.collect(2)
    assert not gc.is_tracked(index.cells[0])


def test_desktop_review_snapshot_does_not_keep_proposal_objects(tmp_path: Path) -> None:
    settings = UserSettings()
    roots = (tmp_path,)
    load = records_module.ReviewQueueLoad(
        generation=1, settings=settings, roots=roots, compact=True
    )

    def publish() -> records_module.ReviewQueueLoad:
        return load.loaded(
            [_item(tmp_path, 7, field_policy_kept=("title",), damage_findings=("duration",))]
        )

    published = publish()
    gc.collect(2)
    assert not any(
        type(value) is ReviewQueueItem and value.path.startswith(str(tmp_path))
        for value in gc.get_objects()
    )
    expected = _item(tmp_path, 7, field_policy_kept=("title",), damage_findings=("duration",))
    assert published.items[0] == expected
    assert published.index is not None
    assert published.index.items_at_paths((Path(expected.path),)) == {Path(expected.path): expected}
    changed = replace(expected, proposed_title="Changed title", review_state="approved")
    joined = _item(tmp_path, 8)
    updated = patched(
        published.index, (changed, joined), (), settings=settings, roots=roots, artwork_path=None
    )
    plain = build_review_queue_index(list(updated.items), settings=settings, roots=roots)
    assert list(updated.items) == [joined, changed]
    assert updated.cells == plain.cells
    assert updated.counts == plain.counts
    assert updated.flags_for(changed) == plain.flags[changed.path][1:]
    removed = patched(
        updated,
        (),
        (joined.inventory_record_id,),
        settings=settings,
        roots=roots,
        artwork_path=None,
    )
    assert list(removed.items) == [changed]
    assert removed.flags_for(joined) is None


def test_a_repeat_draw_does_not_unpack_an_unchanged_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    load = records_module.ReviewQueueLoad(
        generation=1, settings=UserSettings(), roots=(tmp_path,), compact=True
    ).loaded([_item(tmp_path, position) for position in range(4)])
    index = load.index
    assert index is not None

    def unwanted_iteration(_rows: object) -> Iterator[ReviewQueueItem]:
        raise AssertionError("The same snapshot comparison unpacked its rows")

    monkeypatch.setattr(type(index.items), "__iter__", unwanted_iteration)
    draw = queue_module._prepare_review_draw(
        index,
        visible=(1, 3),
        old_rows=[1, 3],
        previous_cells=index.cells,
        previous_list=index.items,
        previous_index=index,
        unchanged_draw=True,
        previous_sort=None,
        in_worker=True,
    )
    assert draw.rows == [1, 3]
    assert draw.cells == index.cells


def test_the_index_scope_and_counts_are_the_matchers_and_the_loops(tmp_path: Path) -> None:
    items = [_item(tmp_path / "lib", index) for index in range(60)]
    items.append(_item(tmp_path / "elsewhere", 60))
    settings = UserSettings()
    index = build_review_queue_index(items, settings=settings, roots=(tmp_path / "lib",))
    for roots, files in (
        ((), ()),
        ((ScanRoot(tmp_path / "lib", recursive=True),), ()),
        ((ScanRoot(tmp_path / "lib", recursive=False),), ()),
        ((ScanRoot(tmp_path / "LIB" / "Artist 3", recursive=False),), ()),
        ((), (Path(items[60].path), Path(items[2].path.upper()))),
    ):
        matcher = operation_scope_matcher(roots=roots, files=files)
        assert index.in_scope(scope_key(roots, files)) == [
            matcher(Path(item.path)) for item in items
        ]
    assert index.counts["all"] == 61
    assert index.counts["applied"] + index.counts["decide"] + index.counts["approved"] <= 61
    # A rebuild that reuses the unchanged rows gives the same values.
    replaced = list(items)
    replaced[5] = replace(items[5], review_state="approved", candidate_status="selected")
    reused = build_review_queue_index(
        replaced, settings=settings, roots=(tmp_path / "lib",), reuse=index
    )
    fresh = build_review_queue_index(replaced, settings=settings, roots=(tmp_path / "lib",))
    assert reused.counts == fresh.counts
    assert reused.cells == fresh.cells
    assert reused.user_action == fresh.user_action
    # A later read's equal rows (new objects, another order) keep their values too.
    read_again = [replace(item) for item in reversed(replaced)]
    again = build_review_queue_index(
        read_again,
        settings=settings,
        roots=(tmp_path / "lib",),
        reuse=reused,
        reuse_equal=True,
        previous=replaced,
    )
    rebuilt = build_review_queue_index(read_again, settings=settings, roots=(tmp_path / "lib",))
    assert again.cells == rebuilt.cells
    assert again.counts == rebuilt.counts
    assert again.ancestor_keys == rebuilt.ancestor_keys
    assert again.unchanged == [True] * len(read_again)
    assert all(again.flags[item.path][0] is item for item in replaced)


# --- the queue ----------------------------------------------------------------------------------


def test_publishing_a_changed_queue_releases_the_previous_rows(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, position) for position in range(4)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 4), timeout=_WAIT_MS)
    previous = window._review_items
    reads.items = [replace(item) for item in reads.items]
    reads.items[0] = replace(reads.items[0], proposed_title="A changed title")

    controller = window.review_queue_controller
    controller.reload_review_queue_in_background()
    qtbot.waitUntil(
        lambda: _settled(window, 4) and window._review_items is not previous, timeout=_WAIT_MS
    )
    index = controller._index

    assert index is not None
    assert index.previous is None
    assert index.unchanged is None
    assert window._review_items[0].proposed_title == "A changed title"
    assert window._review_items[1] is previous[1]


@pytest.fixture
def desktop_collector(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The desktop application's garbage collector (``freeze_start_up_objects``): what exists
    now is frozen (unfrozen again afterwards, so the test process keeps collecting it)."""

    import gc

    import beatneat.ui.gui_thread_priority as priority

    monkeypatch.setattr(priority, "_TUNED", [True])
    gc.collect()
    gc.freeze()
    yield
    gc.unfreeze()


def test_a_large_queue_arrives_filters_and_reloads_without_stalling(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, desktop_collector: None
) -> None:
    rows = 6_000
    items = [_item(tmp_path, number) for number in range(rows)]
    for number in range(0, rows, 13):
        items[number] = replace(items[number], proposed_title="Title Cobalt")
    reads = _Reads(items).install(monkeypatch)
    index_threads: list[threading.Thread] = []
    sorts: list[tuple[int, bool, threading.Thread]] = []
    build_index = build_review_queue_index
    prepare_sort = ReviewQueueIndex.prepare_sort

    def observed_index(items, **kwargs):
        if len(items) == rows:
            index_threads.append(threading.current_thread())
        return build_index(items, **kwargs)

    def observed_sort(index, column, descending, **kwargs):
        if len(index.items) == rows and index.full_order(column, descending) is None:
            sorts.append((column, descending, threading.current_thread()))
        return prepare_sort(index, column, descending, **kwargs)

    monkeypatch.setattr(records_module, "build_review_queue_index", observed_index)
    monkeypatch.setattr(queue_module, "build_review_queue_index", observed_index)
    monkeypatch.setattr(ReviewQueueIndex, "prepare_sort", observed_sort)
    # Exercise the large-queue sort path using the same fixture as the load and filter.
    monkeypatch.setattr(queue_module, "_ASYNC_SORT_ROWS", rows)

    window = _window(qtbot, tmp_path)
    # 0.9.8: a large queue's first load gets two minutes between steps; with eight test
    # groups running at once, 30 s was too short (the program is not slower).
    reads.wait_for(qtbot, lambda: _settled(window, rows), idle_ms=120_000)
    controller = window.review_queue_controller
    page = window.review_page
    model = page.review_model
    timer = controller._review_filter_typing
    before_typing = (len(reads.queue_threads), len(index_threads))
    for text in ("t", "ti", "tit", "title cobalt"):
        page.review_search_box.setText(text)
        assert timer.isActive() and model.rowCount() == rows
        timer.stop()
        timer.timeout.emit()
    cobalt = frozenset(range(0, rows, 13))
    reads.wait_for(qtbot, lambda: not controller._filter_runner.busy)
    assert set(model.rows) == cobalt

    controller.clear_review_filters()
    reads.wait_for(qtbot, lambda: not controller._filter_runner.busy)
    assert model.rowCount() == rows
    assert (len(reads.queue_threads), len(index_threads)) == before_typing

    # Returning to Review checks the database on a worker and retains the unchanged index.
    reloaded = QSignalSpy(controller._review_queue_runner.succeeded)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    reads.wait_for(qtbot, lambda: reloaded.count() > 0)
    reads.wait_for(qtbot, lambda: _settled(window, rows))
    assert (len(reads.queue_threads), len(index_threads)) == before_typing
    assert threading.main_thread() not in [*reads.queue_threads, *index_threads]

    # Sort ranks are prepared on the worker, then the table adopts the requested order.
    for column, order in (
        (6, Qt.SortOrder.DescendingOrder),
        (1, Qt.SortOrder.AscendingOrder),
    ):
        sorted_rows = QSignalSpy(controller._review_sort_runner.succeeded)
        page.review_table.sortByColumn(column, order)
        reads.wait_for(qtbot, lambda spy=sorted_rows: spy.count() > 0)
        assert model.sorted_by == (column, order)
        displayed = [str(model.data(model.index(row, column))) for row in range(rows)]
        assert displayed == sorted(displayed, reverse=order == Qt.SortOrder.DescendingOrder)
    assert {(column, descending) for column, descending, _thread in sorts} >= {
        (6, True),
        (1, False),
    }
    assert all(thread is not threading.main_thread() for _column, _descending, thread in sorts)


def test_spelling_check_waits_for_the_first_review_queue_to_be_shown(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from beatneat.application.review_index_maintenance import ReviewIndexMaintenance
    from beatneat.config import AppPaths
    from beatneat.ui.app import _start_review_index_check

    entered = threading.Event()
    finish = threading.Event()

    def queue(_self: IdentificationReviewRepository, **_kwargs: Any) -> list[ReviewQueueItem]:
        entered.set()
        assert finish.wait(_WAIT_MS / 1000)
        return [_item(tmp_path, 0)]

    monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", queue)
    monkeypatch.setattr(ReviewIndexMaintenance, "start", lambda _self: None)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(entered.is_set, timeout=_WAIT_MS)
    check = _start_review_index_check(
        window,
        AppPaths.from_base(tmp_path / "app"),
        SimpleNamespace(state="ready"),
        window._session_factory,
        lambda *_args: None,
        None,
    )
    try:
        assert not check._ready()
        finish.set()
        qtbot.waitUntil(lambda: _settled(window, 1), timeout=_WAIT_MS)
        assert check._ready()
    finally:
        finish.set()
        check.stop()


def test_the_damaged_sources_rows_are_made_with_the_queue_on_its_worker(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A visit draws the Damaged sources tab from the read's rows: never matched against every
    proposal again on the GUI thread."""

    import beatneat.ui.review_queue_controller as queue_module

    items = [_item(tmp_path, index) for index in range(40)]
    reads = _Reads(items).install(monkeypatch)
    record = DamagedSourceRow(
        path=Path(items[1].path), artist="Artist", title="Title", album=None, findings=()
    )
    made_on: list[threading.Thread] = []

    def damaged_source_rows(
        _records: object, rows: list[ReviewQueueItem], **_kwargs: object
    ) -> list[DamagedSourceRow]:
        made_on.append(threading.current_thread())
        return [record]

    monkeypatch.setattr(queue_module, "read_damaged_source_records", lambda _session: [])
    monkeypatch.setattr(queue_module, "damaged_source_rows", damaged_source_rows)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, len(items)), timeout=_WAIT_MS)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.waitUntil(lambda: len(reads.queue_threads) >= 2, timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: _settled(window, len(items)), timeout=_WAIT_MS)
    window.review_page.review_search_box.setText("title 1")
    qtbot.wait(50)

    assert made_on and threading.main_thread() not in made_on
    assert window.review_page.review_queue_tabs.tabText(1) == "Damaged sources (1)"


def test_the_summary_is_read_on_a_worker_and_remembered_until_a_change(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(5)]).install(monkeypatch)
    counted: list[threading.Thread] = []
    real_read = InventoryRepository._read_pipeline_counts

    def read(self: InventoryRepository, inventory_filter: InventoryFilter | None) -> Any:
        counted.append(threading.current_thread())
        return real_read(self, inventory_filter)

    monkeypatch.setattr(InventoryRepository, "_read_pipeline_counts", read)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 5), timeout=_WAIT_MS)
    qtbot.waitUntil(lambda: bool(counted), timeout=_WAIT_MS)
    assert all(thread is not threading.main_thread() for thread in counted)
    runner = window.library_page._summary_runner
    assert runner is not None
    qtbot.waitUntil(lambda: not runner.busy, timeout=_WAIT_MS)
    before = len(counted)

    window.library_page.refresh_summary()  # nothing changed: the remembered counts serve
    qtbot.waitUntil(lambda: not runner.busy, timeout=_WAIT_MS)
    assert len(counted) == before
    assert reads.queue_threads
    # The Library's track count of its scope (each filter keystroke) reuses the summary's.
    scope_counts: list[int] = []
    real_count = InventoryRepository.count
    monkeypatch.setattr(
        InventoryRepository,
        "count",
        lambda self, **kwargs: scope_counts.append(1) or real_count(self, **kwargs),
    )
    window.library_page.refresh_inventory_filter_count()
    assert scope_counts == []

    with window._session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "new.mp3", size_bytes=100, modified_time_ns=1, status="ok"
        )
        session.commit()
    window.library_page.refresh_summary()  # the inventory changed: read again
    qtbot.waitUntil(lambda: len(counted) > before, timeout=_WAIT_MS)


# --- the selection ------------------------------------------------------------------------------


def test_a_selection_is_read_on_a_worker_and_shown_on_the_gui_thread(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(6)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 6), timeout=_WAIT_MS)
    reads.gate.clear()
    with _Heartbeat() as click:
        window.review_page.review_table.selectRow(1)
        qtbot.wait(50)
    item = window.review_queue_controller.review_item_at_row(1)
    # The read waits on its worker; the decisions that act on the shown candidate wait too.
    assert window.review_selection_controller.selection_pending
    assert not window.review_page.approve_button.isEnabled()
    assert window.review_page.review_proposal_title.text() == (
        item.current_title or Path(item.path).stem
    )
    reads.gate.set()
    qtbot.waitUntil(
        lambda: not window.review_selection_controller.selection_pending, timeout=_WAIT_MS
    )

    assert click.longest_ms() < _MAX_STALL_MS
    assert reads.selection_threads[-1] is not threading.main_thread()
    assert window.review_selection.review_path == Path(item.path)
    assert window.review_selection.candidate_id == item.top_candidate_id
    assert window.review_page.proposed_title_value.text() == item.proposed_title


def test_rapid_reselection_shows_only_the_newest_row(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(12)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 12), timeout=_WAIT_MS)
    rendered: list[str] = []
    real_render = window.review_selection_controller.show_review_candidate

    def render(item: ReviewQueueItem, candidate: CandidateRecord) -> None:
        rendered.append(item.path)
        real_render(item, candidate)

    monkeypatch.setattr(window.review_selection_controller, "show_review_candidate", render)
    reads.gate.clear()
    reads.selection_paths.clear()
    with _Heartbeat() as clicks:
        for row in range(2, 10):
            window.review_page.review_table.selectRow(row)
            qtbot.wait(15)
    reads.gate.set()
    qtbot.waitUntil(
        lambda: not window.review_selection_controller.selection_pending, timeout=_WAIT_MS
    )
    qtbot.wait(100)
    last = window.review_queue_controller.review_item_at_row(9)

    assert clicks.longest_ms() < _MAX_STALL_MS
    # The first read ran, the newest waited for it; the six between were never read.
    assert reads.selection_paths[-1] == last.path
    assert len(reads.selection_paths) <= 2
    assert rendered == [last.path]
    assert window.review_selection.review_path == Path(last.path)


def test_an_action_asked_while_reading_runs_once_shown_and_never_on_another_row(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(6)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 6), timeout=_WAIT_MS)
    controller = window.review_selection_controller
    ran: list[Path | None] = []

    reads.gate.clear()
    window.review_page.review_table.selectRow(1)
    controller.after_selection_shown(lambda: ran.append(window.review_selection.review_path))
    assert ran == []
    reads.gate.set()
    qtbot.waitUntil(lambda: bool(ran), timeout=_WAIT_MS)
    assert ran == [Path(window.review_queue_controller.review_item_at_row(1).path)]

    reads.gate.clear()
    window.review_page.review_table.selectRow(2)
    controller.after_selection_shown(lambda: ran.append(Path("never")))
    window.review_page.review_table.selectRow(3)  # the reviewer chose another row meanwhile
    reads.gate.set()
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    qtbot.wait(50)
    assert Path("never") not in ran

    controller.after_selection_shown(lambda: ran.append(Path("now")))  # nothing read: now
    assert ran[-1] == Path("now")


def test_apply_click_survives_a_second_read_of_the_same_song(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [_item(tmp_path, index) for index in range(3)]
    reads = _Reads(items).install(monkeypatch)
    window = _window(qtbot, tmp_path, backup_directory=str(tmp_path / "recovery"))
    qtbot.waitUntil(lambda: _settled(window, 3), timeout=_WAIT_MS)
    queue = window.review_queue_controller
    controller = window.review_selection_controller
    assert queue.select_review_path(Path(items[1].path))
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    ran: list[Path | None] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "apply_selected_file_changes",
        lambda: ran.append(window.review_selection.review_path),
    )
    button = window.review_workspace.apply_bar.apply_button
    assert button.isEnabled()
    reads.selection_paths.clear()
    reads.gate.clear()
    try:
        button.click()
        assert controller.selection_pending
        qtbot.waitUntil(lambda: bool(reads.selection_paths), timeout=_WAIT_MS)
        controller.on_review_selection_changed()  # queue refresh before the first answer
        assert ran == []
    finally:
        reads.gate.set()
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    qtbot.wait(50)
    assert reads.selection_paths == [items[0].path, items[0].path]
    assert ran == [Path(items[0].path)]


def test_apply_click_cannot_follow_the_next_selection_on_the_event_loop(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [_item(tmp_path, index) for index in range(3)]
    _Reads(items).install(monkeypatch)
    window = _window(qtbot, tmp_path, backup_directory=str(tmp_path / "recovery"))
    qtbot.waitUntil(lambda: _settled(window, 3), timeout=_WAIT_MS)
    queue = window.review_queue_controller
    assert queue.select_review_path(Path(items[0].path))
    qtbot.waitUntil(lambda: _settled(window, 3), timeout=_WAIT_MS)
    ran: list[frozenset[str]] = []
    monkeypatch.setattr(
        window.review_apply_controller,
        "apply_selected_file_changes",
        lambda: ran.append(queue.review_selection_snapshot()[0]),
    )
    window.review_workspace.apply_bar.apply_button.click()
    assert queue.select_review_path(Path(items[1].path))
    qtbot.waitUntil(lambda: _settled(window, 3), timeout=_WAIT_MS)
    assert ran == [frozenset({items[0].path})]


def test_a_waiting_action_checks_every_song_even_when_the_first_stays_selected(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 4), timeout=_WAIT_MS)
    page = window.review_page
    controller = window.review_selection_controller
    ran: list[bool] = []
    reads.gate.clear()
    try:
        page.review_table.selectRow(1)
        flags = QItemSelectionModel.SelectionFlag
        selection = page.review_table.selectionModel()
        selection.select(page.review_model.index(2, 0), flags.Select | flags.Rows)
        controller.after_selection_shown(lambda: ran.append(True))
        selection.select(page.review_model.index(2, 0), flags.Deselect | flags.Rows)
        selection.select(page.review_model.index(3, 0), flags.Select | flags.Rows)
    finally:
        reads.gate.set()
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    assert ran == []
    assert page.review_action_status.text() == "The selection changed. Select the songs again."


@pytest.mark.parametrize("change", ["row and read", "read only", "second row", "none"])
def test_a_waiting_action_needs_the_original_proposal_for_every_song(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    items = [_item(tmp_path, index) for index in range(3)]
    reads = _Reads(items).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 3), timeout=_WAIT_MS)
    page = window.review_page
    controller = window.review_selection_controller
    ran: list[str | None] = []
    reads.gate.clear()
    try:
        page.review_table.selectRow(1)
        if change in {"second row", "none"}:
            flags = QItemSelectionModel.SelectionFlag
            page.review_table.selectionModel().select(
                page.review_model.index(2, 0), flags.Select | flags.Rows
            )
        controller.after_selection_shown(lambda: ran.append(window.review_selection.candidate_id))
        row = 2 if change == "second row" else 1
        item = window.review_queue_controller.review_item_at_row(row)
        if change != "none":
            replacement = replace(item, top_candidate_id="replacement")
            items[items.index(item)] = replacement
            if change != "read only":
                window._review_items = [
                    replacement if value == item else value for value in window._review_items
                ]
        controller.on_review_selection_changed()
        controller.on_review_selection_changed()
        assert ran == []
    finally:
        reads.gate.set()
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    if change == "none":
        assert ran == [item.top_candidate_id]
    else:
        assert ran == []
        assert page.review_action_status.text() == "The selection changed. Select the songs again."


@pytest.mark.parametrize("switch_back", [False, True])
def test_a_waiting_action_is_bound_to_the_explicit_candidate_choice(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch_back: bool
) -> None:
    item = _item(tmp_path, 0)
    other = replace(item, top_candidate_id="other")
    reads = _Reads([item]).install(monkeypatch)

    def read(
        _factory: object, *, generation: int, candidate_id: str | None = None, **_options: object
    ) -> ReviewSelectionLoad:
        reads.gate.wait(10)
        chosen = other if candidate_id == other.top_candidate_id else item
        return replace(_load(generation, chosen), candidates=(_candidate(item), _candidate(other)))

    monkeypatch.setattr(selection_module, "read_review_selection", read)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 1), timeout=_WAIT_MS)
    page = window.review_page
    controller = window.review_selection_controller
    page.review_table.selectRow(0)
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    assert page.review_candidate_combo.count() == 2
    ran: list[str | None] = []
    reads.gate.clear()
    try:
        page.review_candidate_combo.setCurrentIndex(1)
        assert controller.selection_pending
        controller.after_selection_shown(lambda: ran.append(window.review_selection.candidate_id))
        if switch_back:
            page.review_candidate_combo.setCurrentIndex(0)
    finally:
        reads.gate.set()
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    if switch_back:
        assert ran == []
        assert page.review_action_status.text() == "The selection changed. Select the songs again."
    else:
        assert ran == [other.top_candidate_id]


def test_a_waiting_action_cannot_follow_a_silently_restored_row(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 4), timeout=_WAIT_MS)
    table = window.review_page.review_table
    controller = window.review_selection_controller
    ran: list[Path | None] = []
    reads.gate.clear()
    table.selectRow(1)
    controller.after_selection_shown(lambda: ran.append(window.review_selection.review_path))
    selection = table.selectionModel()
    blocked = selection.blockSignals(True)
    try:
        table.selectRow(2)
    finally:
        selection.blockSignals(blocked)
        reads.gate.set()
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    assert ran == []
    assert window.review_page.review_action_status.text() == (
        "The selection changed. Select the songs again."
    )


def test_a_waiting_action_needs_a_readable_proposal(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Reads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 4), timeout=_WAIT_MS)
    controller = window.review_selection_controller
    ran: list[bool] = []
    read = selection_module.read_review_selection
    monkeypatch.setattr(
        selection_module,
        "read_review_selection",
        lambda *args, **kwargs: replace(read(*args, **kwargs), candidates=(), details=None),
    )
    window.review_page.review_table.selectRow(1)
    controller.after_selection_shown(lambda: ran.append(True))
    qtbot.waitUntil(lambda: not controller.selection_pending, timeout=_WAIT_MS)
    assert ran == []
    assert window.review_page.review_action_status.text() == SELECTION_READ_FAILED_TEXT


def test_a_failed_selection_read_says_so_and_shows_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _Reads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: _settled(window, 4), timeout=_WAIT_MS)
    reads.fail = True
    window.review_page.review_table.selectRow(2)
    qtbot.waitUntil(
        lambda: not window.review_selection_controller.selection_pending, timeout=_WAIT_MS
    )

    assert window.review_page.review_action_status.text() == SELECTION_READ_FAILED_TEXT
    assert "away" in window.review_page.review_action_status.toolTip()
    assert window.review_selection.review_path is None
    assert window.review_page.review_filename_value.text() == "Select a proposal"


# --- the reads behind them ----------------------------------------------------------------------


def test_reading_proposals_never_counts_the_library_genres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    counted: list[int] = []
    real = genre_policy_module.library_genre_counts

    def count(session: Any, junk: frozenset[str]) -> dict[str, int]:
        counted.append(1)
        return real(session, junk)

    monkeypatch.setattr(genre_policy_module, "library_genre_counts", count)
    genre_policy_module.forget_spellings()
    with factory() as session:
        repository = IdentificationReviewRepository(session)
        assert repository.get_dossier("missing") is None
        assert repository.why_documents(["missing"]) == {}
    assert counted == []
    with factory() as session:
        IdentificationReviewRepository(session)._genres.written("Rock")
    assert counted == [1]


def test_the_whole_queue_read_builds_its_statements_once() -> None:
    """Built per read, the statements' expression objects formed reference cycles (about a
    thousand objects, and a list of every approved row's id) that the desktop froze with the
    rows and kept. 0.8.65: a page's statement is kept, too; another page gets its own."""

    import beatneat.db.review_repository as review_repository

    def whole() -> object:
        return review_repository._queue_statement(
            limit=None, offset=0, normalized_path=None, damaged_only=False, undecided_only=False
        )

    def page(offset: int = 0) -> object:
        return review_repository._queue_statement(
            limit=500, offset=offset, normalized_path=None, damaged_only=False, undecided_only=False
        )

    assert whole() is whole()
    assert page() is page()
    assert page() is not whole()
    assert page(500) is not page()
    approvals = review_repository._approval_values_of_candidates()
    assert approvals is review_repository._approval_values_of_candidates()
    assert "candidate_ids" in {parameter.key for parameter in approvals.compile().binds.values()}


def test_old_genre_counts_are_refreshed_ahead_in_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    threads: list[threading.Thread] = []
    real = genre_policy_module.library_genre_counts

    def count(session: Any, junk: frozenset[str]) -> dict[str, int]:
        threads.append(threading.current_thread())
        return real(session, junk)

    clock = [1_000.0]
    monkeypatch.setattr(genre_policy_module, "library_genre_counts", count)
    monkeypatch.setattr(genre_policy_module.time, "monotonic", lambda: clock[0])
    genre_policy_module.forget_spellings()
    clock[0] += 1
    junk = frozenset({"badmusic"})
    with factory() as session:
        genre_policy_module.cached_genre_counts(session, junk)
        clock[0] += genre_policy_module.REFRESH_AHEAD_SECONDS + 1
        genre_policy_module.cached_genre_counts(session, junk)  # old: served, refreshed behind
    deadline = time.perf_counter() + 10
    while len(threads) < 2 and time.perf_counter() < deadline:
        time.sleep(0.01)

    assert threads[0] is threading.main_thread()
    assert len(threads) == 2 and threads[1] is not threading.main_thread()


def test_a_review_visit_warms_the_recovery_figures_once_per_period(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _Reads([_item(tmp_path, index) for index in range(2)]).install(monkeypatch)
    started: list[Path] = []
    monkeypatch.setattr(
        backup_controls_module,
        "warm_recovery_usage",
        lambda root, *, refresh_seconds, **_options: started.append(root) or {},
    )
    window = _window(qtbot, tmp_path)
    window._user_settings = window._user_settings.model_copy(
        update={"backup_directory": str(tmp_path / "recovery")}
    )
    for _visit in range(3):
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.navigation.setCurrentRow(Workspace.REVIEW)
    qtbot.wait(200)

    assert len(started) == 1


def test_the_collector_is_tuned_only_in_the_desktop_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tests and embedders build windows over and over: nothing is frozen or paused there."""

    import gc

    import beatneat.ui.gui_thread_priority as priority

    # A launch_app test that ran earlier in this process tuned it (it stays tuned for the
    # process, as the desktop's): this test starts from a process that never launched.
    monkeypatch.setattr(priority, "_TUNED", [False])
    thresholds = gc.get_threshold()
    with priority.full_collections_paused():
        assert gc.get_threshold() == thresholds
    monkeypatch.setattr(priority, "_TUNED", [True])
    calls: list[object] = []
    monkeypatch.setattr(priority.gc, "freeze", lambda: calls.append("freeze"))
    monkeypatch.setattr(priority.gc, "collect", lambda generation=2: calls.append(generation))
    with priority.full_collections_paused():
        # Young collections still run; the oldest generation is never collected automatically.
        assert gc.get_threshold()[:2] == thresholds[:2]
        assert gc.get_threshold()[2] > 10**8
        with priority.full_collections_paused():  # two readers at once
            assert gc.get_threshold()[2] > 10**8
        assert gc.get_threshold()[2] > 10**8
    assert gc.get_threshold() == thresholds
    assert gc.isenabled()
    with priority.long_lived_build():
        assert gc.get_threshold()[2] > 10**8
    assert gc.get_threshold() == thresholds
    assert calls == [1]


def test_a_runtime_build_does_not_freeze_old_reference_cycles() -> None:
    code = dedent(
        """\
        import gc
        import weakref

        from beatneat.ui.gui_thread_priority import freeze_start_up_objects, long_lived_build

        class OldResult:
            pass

        gc.disable()
        gc.collect()
        freeze_start_up_objects()
        with long_lived_build():
            result = OldResult()
            result.cycle = result
            reference = weakref.ref(result)
            gc.collect(1)
            del result
        gc.collect(2)
        assert reference() is None, "The desktop kept an obsolete result cycle."
        """
    )
    child = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert child.returncode == 0, child.stderr
