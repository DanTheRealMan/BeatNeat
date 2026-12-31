"""0.7.80: the reads that followed an action, a visit to History and Safety's dry runs.

With production's library each of these held the GUI thread: an action's Review refresh ~32 s
(the whole queue read and its 20,374 rows rebuilt), an Apply's continuation ~28 s, a visit to
History ~4 s, the retention dry run ~17 s and the Clear All preview ~46 s. The desktop
application (``defer_startup_work``) now reads them on background threads. An action's
follow-up (the Apply continuation, a reselection) runs when its refreshed rows are shown, while
the Review selection is still the one the action left; a read that predates the action is
ignored; Review's decisions and writes wait until rows read after the change are shown.
Everything here is synthetic; the reads are fakes that record the thread they ran on.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, Qt, Signal
from pytestqt.qtbot import QtBot

import beatneat.ui.review_queue_controller as review_queue_controller_module
from beatneat.application.backup_retention import (
    BackupClearPlan,
    BackupFileIdentity,
    BackupRetentionEntry,
    BackupRetentionPlan,
    BackupRetentionResult,
    BackupRetentionService,
)
from beatneat.application.recovery_attention import (
    RecoveryAttentionReport,
    RecoveryAttentionService,
)
from beatneat.application.recovery_capacity import clear_recovery_usage_cache
from beatneat.application.review_queue_rows import QueueRows
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewQueueItem,
)
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_items import operation_scope_matcher
from beatneat.ui.review_records import ReviewQueueContinuation
from beatneat.ui.write_dialog import WriteConfirmationDialog

# 0.7.95: 30 s for a background read to land (10 s ran out once in a loaded full matrix,
# where a discarded read is followed by a second walk).
_WAIT_MS = 30_000
_MAIN = threading.main_thread()


def _item(
    tmp_path: Path, index: int, *, title: str = "Track", name: str | None = None
) -> ReviewQueueItem:
    return ReviewQueueItem(
        inventory_record_id=index + 1,
        path=str(tmp_path / (name or f"track-{index:04d}.mp3")),
        current_title=None,
        current_artist=None,
        current_album=None,
        current_album_artist=None,
        current_track_number=None,
        current_track_total=None,
        current_disc_number=None,
        current_disc_total=None,
        top_candidate_id=f"candidate-{index}",
        proposed_title=f"{title} {index}",
        proposed_artist="Synthetic artist",
        proposed_album="Synthetic album",
        confidence_score=0.9,
        candidate_count=1,
        review_state="required",
        provider="Synthetic",
        reason="Synthetic evidence",
    )


def _decision_rows(tmp_path: Path, count: int) -> list[ReviewQueueItem]:
    """Only the queue read is controlled: decisions need real proposals and dossiers."""
    from tests.ui.test_main_window import _seed_review_candidate

    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    rows = []
    try:
        for index in range(count):
            path = tmp_path / f"track-{index:04d}.mp3"
            _seed_review_candidate(factory, path, title=f"Track {index}", with_run=True)
            with factory() as session:
                row = IdentificationReviewRepository(session).get_queue_item(path)
                assert row is not None
                rows.append(row)
    finally:
        engine.dispose()
    return rows


class _QueueReads:
    """``list_full_queue`` replaced: the rows when asked, the thread, held while ``hold``."""

    def __init__(self, items: list[ReviewQueueItem]) -> None:
        self.items = items
        self.threads: list[threading.Thread] = []
        self.release = threading.Event()
        self.release.set()
        self.fail_next = False

    def install(
        self, monkeypatch: pytest.MonkeyPatch, *, real_candidates: bool = False
    ) -> _QueueReads:
        reads = self

        def list_full_queue(_repository: object, **_filters: object) -> list[ReviewQueueItem]:
            reads.threads.append(threading.current_thread())
            items = list(reads.items)
            failing, reads.fail_next = reads.fail_next, False
            reads.release.wait(10)
            if failing:
                raise RuntimeError("synthetic read failure")
            return items

        monkeypatch.setattr(IdentificationReviewRepository, "list_full_queue", list_full_queue)
        if not real_candidates:
            monkeypatch.setattr(
                IdentificationReviewRepository,
                "list_current_candidates",
                lambda _self, _path, *, limit: (),
            )
        return self


@pytest.fixture(autouse=True)
def _fresh_recovery_cache() -> object:
    clear_recovery_usage_cache()
    yield
    clear_recovery_usage_cache()


def _window(qtbot: object, tmp_path: Path, *, defer: bool = True, **settings: object) -> MainWindow:
    tmp_path.mkdir(parents=True, exist_ok=True)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    # 0.8.58: every state, so the count line reads "N proposals" (To decide is a filter).
    settings.setdefault("review_start_state", "all")
    window = MainWindow(
        factory,
        user_settings=UserSettings(**settings),  # type: ignore[arg-type]
        defer_startup_work=defer,
    )
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window


def _settle(qtbot: object, window: MainWindow, rows: int | None = None) -> None:
    def done() -> bool:
        return (
            not window.review_queue_controller._review_queue_runner.busy
            # 0.8.33: and the selected row's proposal, read off the GUI thread, is shown.
            and not window.review_selection_controller.selection_pending
            and (rows is None or window.review_page.review_model.rowCount() == rows)
        )

    qtbot.waitUntil(done, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.wait(20)  # type: ignore[attr-defined]


def _visible_paths(window: MainWindow) -> list[str]:
    return [
        window.review_queue_controller.review_item_at_row(row).path
        for row in range(window.review_page.review_model.rowCount())
    ]


def _selected_paths(window: MainWindow) -> list[str]:
    return sorted(
        window.review_queue_controller.review_item_at_row(index.row()).path
        for index in window.review_page.review_table.selectionModel().selectedRows()
    )


def _select(window: MainWindow, path: str) -> None:
    assert window.review_queue_controller.select_review_path(Path(path))


# --- an action's Review refresh --------------------------------------------------------------


def test_an_actions_refresh_is_read_off_the_gui_thread_and_holds_writes(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _decision_rows(tmp_path, 5)
    reads = _QueueReads(rows[:4]).install(monkeypatch, real_candidates=True)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=4)
    _select(window, reads.items[1].path)
    approvals: list[object] = []
    monkeypatch.setattr(
        window.review_approvals_controller,
        "approve_selected_candidates",
        lambda **options: approvals.append(options) or True,
    )

    reads.release.clear()
    reads.items = rows
    before = len(reads.threads)
    window.reviewer_decisions_controller.on_review_decision_recorded("Decision recorded")

    # Nothing was read on the GUI thread; the rows shown predate the change, so they are
    # marked and Review's decisions and writes wait.
    qtbot.waitUntil(lambda: len(reads.threads) > before, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert all(thread is not _MAIN for thread in reads.threads)
    assert window.review_page.review_model.rowCount() == 4
    assert window.review_page.review_filter_count.text() == "4 proposals · refreshing…"
    assert window.review_page.review_action_status.text() == "Decision recorded"
    assert not window.review_page.approve_button.isEnabled()
    assert not window.review_page.apply_file_changes_button.isEnabled()
    window.approve_selected_candidate()
    assert approvals == []
    assert window.review_page.review_action_status.text().startswith(
        "Review is refreshing after the last"
    )

    reads.release.set()
    _settle(qtbot, window, rows=5)
    assert window.review_page.review_filter_count.text() == "5 proposals"
    assert not window.review_queue_controller._review_rows_predate_write
    assert _selected_paths(window) == [reads.items[1].path]
    window.approve_selected_candidate()
    assert approvals == [{"refresh_models": True}]


def test_a_read_that_predates_the_change_is_never_shown(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index, title="Start") for index in range(3)])
    reads.install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=3)
    shown: list[set[str | None]] = []
    real_show = window.review_queue_controller.show_review_queue

    def show(items: list[ReviewQueueItem], **options: bool) -> None:
        shown.append({item.proposed_title for item in items})
        real_show(items, **options)

    monkeypatch.setattr(window.review_queue_controller, "show_review_queue", show)

    # A visit's read is running (it saw the queue before the change) ...
    reads.release.clear()
    reads.items = [_item(tmp_path, index, title="Stale") for index in range(3)]
    window.review_queue_controller.reload_review_queue_in_background()
    qtbot.waitUntil(
        lambda: window.review_queue_controller._review_queue_runner.busy, timeout=_WAIT_MS
    )  # type: ignore[attr-defined]
    # ... when an action changes the queue and asks for its refresh.
    reads.items = [_item(tmp_path, index, title="Fresh") for index in range(2)]
    window.review_queue_controller.reload_review_queue()
    reads.release.set()
    _settle(qtbot, window, rows=2)

    assert shown == [{"Fresh 0", "Fresh 1"}]
    assert {item.proposed_title for item in window._review_items} == {"Fresh 0", "Fresh 1"}


def test_the_apply_continuation_follows_when_the_refreshed_rows_arrive(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(5)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=5)
    applied, following = reads.items[1].path, reads.items[2].path
    _select(window, applied)
    window.review_queue_controller.capture_review_continuation(replace_existing=True)
    assert window._pending_review_continuation is not None
    assert str(window._pending_review_continuation.next_path) == following

    # The Apply renamed its file: the refreshed queue has it under its new name.
    reads.release.clear()
    reads.items = [
        _item(tmp_path, index, name="Artist - Title.mp3" if index == 1 else None)
        for index in range(5)
    ]
    window.review_queue_controller.publish_completed_review_apply()

    assert window._pending_review_continuation is None
    assert _selected_paths(window) == [applied]
    reads.release.set()
    _settle(qtbot, window, rows=5)

    assert _selected_paths(window) == [following]
    assert str(tmp_path / "Artist - Title.mp3") in _visible_paths(window)


def test_a_row_chosen_while_the_refresh_is_read_is_kept(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(5)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=5)
    _select(window, reads.items[1].path)
    window.review_queue_controller.capture_review_continuation(replace_existing=True)

    reads.release.clear()
    window.review_queue_controller.publish_completed_review_apply()
    # The reviewer picks another row before the refreshed rows arrive.
    chosen = reads.items[4].path
    _select(window, chosen)
    reads.release.set()
    _settle(qtbot, window, rows=5)

    assert _selected_paths(window) == [chosen]


def test_refreshes_asked_meanwhile_share_one_read_and_follow_in_order(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(3)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=3)
    order: list[str] = []

    reads.release.clear()
    window.review_queue_controller.reload_review_queue(then=lambda: order.append("first"))
    window.review_queue_controller.reload_review_queue(then=lambda: order.append("second"))
    window.review_queue_controller.reload_review_queue(
        then=lambda: order.append("third"), after_write=False
    )
    assert order == []
    reads.release.set()
    _settle(qtbot, window, rows=3)

    assert order == ["first", "second", "third"]


def test_a_failed_refresh_keeps_writes_held_until_a_read_succeeds(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(3)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=3)
    followed: list[str] = []

    reads.fail_next = True
    window.review_queue_controller.reload_review_queue(then=lambda: followed.append("follow-up"))
    _settle(qtbot, window)

    assert followed == []
    assert (
        window.review_page.review_filter_count.text()
        == "Proposals could not be loaded · open Review again"
    )
    assert window.review_queue_controller._review_rows_predate_write

    window.review_queue_controller.reload_review_queue_in_background()  # opening Review again
    _settle(qtbot, window, rows=3)
    assert not window.review_queue_controller._review_rows_predate_write
    assert followed == []


def test_open_in_review_selects_the_affected_rows_when_they_arrive(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(4)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=4)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    _settle(qtbot, window)
    affected = (Path(reads.items[0].path), Path(reads.items[3].path))
    attention = type("Attention", (), {"affected_paths": tuple(str(path) for path in affected)})
    monkeypatch.setattr(
        window.history_controller, "_selected_recovery_attention_items", lambda: (attention(),)
    )

    reads.release.clear()
    window.history_controller._open_selected_recovery_in_review()
    # Nothing was changed: the visit's read serves the request, and nothing is held.
    assert not window.review_queue_controller._review_rows_predate_write
    reads.release.set()
    _settle(qtbot, window, rows=4)

    assert _selected_paths(window) == sorted(str(path) for path in affected)
    assert window.review_page.review_action_status.text().startswith("Opened 2 of 2 affected files")
    assert len(reads.threads) <= 3  # the start, the visit; never one read per request


def test_a_multi_row_approval_is_painted_now_and_its_rows_follow(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = _decision_rows(tmp_path, 4)
    _QueueReads(original).install(monkeypatch, real_candidates=True)
    window = _window(qtbot, tmp_path, review_queue_reread_seconds=600)
    controller = window.review_queue_controller
    model = window.review_page.review_model
    status = window.review_page.review_action_status
    message = "Approved 2 proposals. They wait under Approved for Apply."
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.resize(1366, 900)
    window.show()
    qtbot.waitExposed(window, timeout=_WAIT_MS)
    qtbot.waitUntil(
        lambda: (
            model.rowCount() == 4
            and not controller._review_queue_runner.busy
            and not window.review_selection_controller.selection_pending
        ),
        timeout=_WAIT_MS,
    )

    approvals: list[tuple[Path, ...]] = []

    def approve_candidates(
        _repository: object, targets: Sequence[ReviewDecisionTarget], **_options: object
    ) -> int:
        paths = tuple(target.path for target in targets)
        assert threading.current_thread() is not _MAIN
        approvals.append(paths)
        return len(paths)

    monkeypatch.setattr(IdentificationReviewRepository, "approve_candidates", approve_candidates)

    refresh_started = threading.Event()
    release_refresh = threading.Event()

    def read_queue_rows(_session: object, **wanted: Any) -> QueueRows:
        # Only the targeted refresh is gated. A whole-queue read still returns the old rows.
        assert threading.current_thread() is not _MAIN
        keys = {os.path.normcase(str(path)) for path in wanted.get("paths", ())}
        refresh_started.set()
        if not release_refresh.wait(_WAIT_MS / 1000):
            raise TimeoutError("The test did not release the row refresh")
        rows = tuple(_approved(item) for item in original if os.path.normcase(item.path) in keys)
        return QueueRows(rows=rows, gone=())

    monkeypatch.setattr(review_queue_controller_module, "read_queue_rows", read_queue_rows)
    selection = window.review_page.review_table.selectionModel()
    for row in (0, 1):
        selection.select(
            model.index(row, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
    qtbot.waitUntil(
        lambda: not window.review_selection_controller.selection_pending, timeout=_WAIT_MS
    )

    class ApprovalPaint(QObject):
        painted = Signal()

        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.Paint and status.text() == message:
                self.painted.emit()
            return False

    paint = ApprovalPaint(status)
    status.installEventFilter(paint)
    expected_paths = {Path(item.path) for item in original[:2]}
    try:
        window.approve_selected_candidate()
        qtbot.waitUntil(refresh_started.is_set, timeout=_WAIT_MS)
        # Ask Qt to paint the visible label once the held worker has started, even if the
        # label has already painted in an earlier turn.
        with qtbot.waitSignal(paint.painted, timeout=_WAIT_MS):
            status.update()
        assert controller._review_rows_runner.busy
        assert controller._review_rows_predate_write
        assert all(item.review_state == "required" for item in window._review_items)
        assert len(approvals) == 1 and set(approvals[0]) == expected_paths
        window.approve_selected_candidate()  # Review still holds decisions on the stale rows.
        assert len(approvals) == 1
    finally:
        status.removeEventFilter(paint)
        release_refresh.set()

    expected_states = {
        item.path: "approved" if Path(item.path) in expected_paths else "required"
        for item in original
    }
    qtbot.waitUntil(
        lambda: (
            not controller._review_rows_runner.busy
            and not controller._review_rows_predate_write
            and model.rowCount() == 4
            and {item.path: item.review_state for item in window._review_items} == expected_states
            and status.text() == message
        ),
        timeout=_WAIT_MS,
    )
    assert len(approvals) == 1


def _approved(item: ReviewQueueItem) -> ReviewQueueItem:
    return replace(item, review_state="approved", candidate_status="selected")


def test_filter_changes_filter_the_loaded_rows_without_a_read(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(6)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=6)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    _settle(qtbot, window, rows=6)
    before = len(reads.threads)

    window.library_page.show_applied_review_rows()
    assert window.review_page.review_model.rowCount() == 0
    window.review_queue_controller.clear_review_filters()
    assert window.review_page.review_model.rowCount() == 6
    assert len(reads.threads) == before


def test_a_few_rows_gone_or_added_are_patched_in_the_order_a_rebuild_gives(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = [_item(tmp_path, index) for index in range(12)]
    # One row left the queue, one joined it in the middle of the queue's order.
    second = [item for item in first if item.inventory_record_id != 4]
    second.insert(5, _item(tmp_path, 40))
    reads = _QueueReads([]).install(monkeypatch)
    window = _window(qtbot, tmp_path / "patched", defer=False)
    rebuilt = _window(qtbot, tmp_path / "rebuilt", defer=False)
    for view in (window, rebuilt):
        view.review_page.review_table.sortByColumn(
            6, Qt.SortOrder.AscendingOrder
        )  # every State ties
    reads.items = first
    window.review_queue_controller.reload_review_queue()
    model = window.review_page.review_model

    def drawn() -> dict[str, object]:
        """Each visible row's drawn cells, by path (0.8.33: the model's cells)."""

        items = window._review_items
        return {items[source].path: model.cells[source] for source in model.rows}

    before = drawn()

    reads.items = second
    window.review_queue_controller.reload_review_queue()
    rebuilt.review_queue_controller.reload_review_queue()

    after = drawn()
    # Only the row that joined was drawn; every kept row kept its drawn cells.
    assert [path for path, cells in after.items() if before.get(path) is not cells] == [
        second[5].path
    ]
    assert _visible_paths(window) == _visible_paths(rebuilt)
    assert [
        window.review_page.review_model.item(row, column).text()
        for row in range(window.review_page.review_model.rowCount())
        for column in range(window.review_page.review_model.columnCount())
    ] == [
        rebuilt.review_page.review_model.item(row, column).text()
        for row in range(rebuilt.review_page.review_model.rowCount())
        for column in range(rebuilt.review_page.review_model.columnCount())
    ]


def _scope_before_0775(path: Path, *, roots: tuple[ScanRoot, ...], files: tuple[Path, ...]) -> bool:
    """``_path_is_in_operation_scope`` as 0.7.74 wrote it (every root made absolute per row)."""

    if not roots and not files:
        return True
    source = path.absolute()
    if any(source == selected.absolute() for selected in files):
        return True
    return any(
        source == root.path.absolute()
        or (
            source.is_relative_to(root.path.absolute())
            and (root.recursive or source.parent == root.path.absolute())
        )
        for root in roots
    )


def test_the_summarys_scope_matcher_decides_as_before(tmp_path: Path) -> None:
    library = tmp_path / "Library"
    paths = (
        library / "a.mp3",
        library / "Album" / "b.mp3",
        library / "Album" / "Disc 1" / "c.mp3",
        tmp_path / "Elsewhere" / "d.mp3",
        tmp_path / "Library2" / "e.mp3",
        library,
    )
    scopes: tuple[tuple[tuple[ScanRoot, ...], tuple[Path, ...]], ...] = (
        ((), ()),
        ((ScanRoot(library),), ()),
        ((ScanRoot(library, recursive=False),), ()),
        ((ScanRoot(library / "Album", recursive=False),), (tmp_path / "Elsewhere" / "d.mp3",)),
        ((), (library / "Album" / "b.mp3",)),
        ((ScanRoot(library / "Album"), ScanRoot(tmp_path / "Library2")), ()),
    )
    for roots, files in scopes:
        matches = operation_scope_matcher(roots=roots, files=files)
        for path in paths:
            assert matches(path) == _scope_before_0775(path, roots=roots, files=files), (
                path,
                roots,
                files,
            )


def test_the_synchronous_window_still_reads_and_follows_at_once(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([_item(tmp_path, index) for index in range(3)]).install(monkeypatch)
    window = _window(qtbot, tmp_path, defer=False)
    followed: list[int] = []
    reads.items = [_item(tmp_path, index) for index in range(4)]

    window.review_queue_controller.reload_review_queue(
        then=lambda: followed.append(window.review_page.review_model.rowCount())
    )

    assert followed == [4]
    assert reads.threads[-1] is _MAIN
    assert not window.review_queue_controller._review_rows_predate_write


def test_a_continuation_with_no_next_row_falls_back_by_position(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([_item(tmp_path, index) for index in range(3)]).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window, rows=3)
    window._pending_review_continuation = ReviewQueueContinuation(
        next_path=tmp_path / "gone.mp3", fallback_row=1, scroll_value=0
    )

    window.review_queue_controller.publish_completed_review_apply()
    assert _selected_paths(window) == []
    _settle(qtbot, window, rows=3)

    assert _selected_paths(window) == [window.review_queue_controller.review_item_at_row(1).path]


# --- History ---------------------------------------------------------------------------------


def test_a_visit_to_history_reads_it_off_the_gui_thread(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    threads: list[threading.Thread] = []
    release = threading.Event()

    def inspect(_service: object, **_options: object) -> RecoveryAttentionReport:
        threads.append(threading.current_thread())
        release.wait(10)
        return RecoveryAttentionReport(())

    monkeypatch.setattr(RecoveryAttentionService, "inspect", inspect)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window)
    window.history_controller.recovery_attention_status.setText("before the visit")

    window.navigation.setCurrentRow(Workspace.HISTORY)

    qtbot.waitUntil(lambda: bool(threads), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    assert window.history_controller.recovery_attention_status.text() == "before the visit"
    release.set()
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.history_controller.recovery_attention_status.text().startswith(
            "No interrupted change needs attention"
        ),
        timeout=_WAIT_MS,
    )
    assert all(thread is not _MAIN for thread in threads)
    assert (
        window.history_controller.file_transaction_status.text()
        == "No managed tag/path transactions recorded"
    )
    assert window.history_controller.review_history_status.text() == "No Review decisions recorded"


def test_a_history_table_rendered_meanwhile_keeps_its_newer_render(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)
    release = threading.Event()
    reads: list[threading.Thread] = []
    real_list_recent = FileTransactionEventStore.list_recent

    def list_recent(store: FileTransactionEventStore, **options: object) -> object:
        reads.append(threading.current_thread())
        if threading.current_thread() is not _MAIN:
            release.wait(10)
        return real_list_recent(store, **options)  # type: ignore[arg-type]

    monkeypatch.setattr(FileTransactionEventStore, "list_recent", list_recent)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window)
    renders: list[str] = []
    real_render = window.history_controller._render_file_transaction_history
    monkeypatch.setattr(
        window.history_controller,
        "_render_file_transaction_history",
        lambda events: renders.append(threading.current_thread().name) or real_render(events),
    )

    window.history_controller.reload_all_history()
    qtbot.waitUntil(lambda: any(t is not _MAIN for t in reads), timeout=_WAIT_MS)  # type: ignore[attr-defined]
    # An action's own refresh, on the GUI thread:
    window.history_controller.reload_file_transaction_history()
    assert len(renders) == 1
    release.set()
    qtbot.waitUntil(lambda: not window.history_controller._history_runner.busy, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.wait(50)  # type: ignore[attr-defined]

    assert len(renders) == 1  # the background read of that table was older: not drawn
    assert window.history_controller.review_history_status.text() == "No Review decisions recorded"


def test_a_failed_history_read_says_so(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _QueueReads([]).install(monkeypatch)

    def inspect(_service: object, **_options: object) -> RecoveryAttentionReport:
        raise RuntimeError("synthetic journal failure")

    monkeypatch.setattr(RecoveryAttentionService, "inspect", inspect)
    window = _window(qtbot, tmp_path)
    _settle(qtbot, window)

    window.history_controller.reload_all_history()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: (
            window.history_controller.recovery_attention_status.text()
            == "The entries could not be read · open Activity again"
        ),
        timeout=_WAIT_MS,
    )
    assert (
        window.history_controller.recovery_attention_status.toolTip() == "synthetic journal failure"
    )


# --- Settings > Safety -----------------------------------------------------------------------


def _entry(root: Path, index: int) -> BackupRetentionEntry:
    return BackupRetentionEntry(
        operation_id=f"{index:032x}",
        path=root / f"{index:032x}",
        last_event_at=datetime(2026, 1, 1, tzinfo=UTC),
        files=(BackupFileIdentity("track.mp3", 1_000, 1, 1, index),),
    )


def _retention_plan(root: Path, entries: int) -> BackupRetentionPlan:
    return BackupRetentionPlan(
        backup_root=root,
        retention_days=30,
        cutoff=datetime(2026, 9, 1, tzinfo=UTC),
        entries=tuple(_entry(root, index) for index in range(entries)),
        protected_operation_count=2,
    )


class _PlanReads:
    """``preview`` / ``preview_clear`` / ``execute`` replaced; threads recorded; held."""

    def __init__(self, root: Path, *, entries: int = 2) -> None:
        self.root = root
        self.entries = entries
        self.threads: dict[str, list[threading.Thread]] = {}
        self.release = threading.Event()
        self.release.set()

    def _note(self, name: str) -> None:
        self.threads.setdefault(name, []).append(threading.current_thread())
        self.release.wait(10)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> _PlanReads:
        reads = self

        def preview(_service: object, **_options: object) -> BackupRetentionPlan:
            reads._note("preview")
            return _retention_plan(reads.root, reads.entries)

        def preview_clear(_service: object, **_options: object) -> BackupClearPlan:
            reads._note("preview_clear")
            return BackupClearPlan(
                backup_root=reads.root,
                entries=tuple(_entry(reads.root, index) for index in range(reads.entries)),
                protected_operation_count=3,
            )

        def execute(plan: BackupRetentionPlan, **_options: object) -> BackupRetentionResult:
            reads._note("execute")
            return BackupRetentionResult(plan.operation_count, plan.file_count, plan.total_bytes)

        monkeypatch.setattr(BackupRetentionService, "preview", preview)
        monkeypatch.setattr(BackupRetentionService, "preview_clear", preview_clear)
        monkeypatch.setattr(BackupRetentionService, "execute", staticmethod(execute))
        return self


def _safety_window(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, defer: bool = True
) -> tuple[MainWindow, Path]:
    _QueueReads([]).install(monkeypatch)
    root = tmp_path / "recovery"
    root.mkdir()
    window = _window(qtbot, tmp_path, defer=defer, backup_directory=str(root))
    _settle(qtbot, window)
    return window, root


def _confirmations(monkeypatch: pytest.MonkeyPatch, answer: bool) -> list[str]:
    asked: list[str] = []

    def confirm(_parent: object, spec: object) -> bool:
        asked.append(spec.title)  # type: ignore[attr-defined]
        assert threading.current_thread() is _MAIN
        return answer

    monkeypatch.setattr(WriteConfirmationDialog, "confirm", staticmethod(confirm))
    return asked


def test_the_retention_dry_run_is_read_in_the_background(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, root = _safety_window(qtbot, tmp_path, monkeypatch)
    reads = _PlanReads(root).install(monkeypatch)
    asked = _confirmations(monkeypatch, answer=False)
    reads.release.clear()

    window.backup_controls._review_backup_retention()

    assert (
        window.settings_controls.backup_retention_status.text()
        == "Reviewing eligible backups in the background…"
    )
    assert not window.settings_controls.review_backup_retention_button.isEnabled()
    assert not window.settings_controls.clear_all_backups_button.isEnabled()
    assert asked == []
    reads.release.set()
    qtbot.waitUntil(lambda: asked == ["Prune old transaction backups?"], timeout=_WAIT_MS)  # type: ignore[attr-defined]

    assert all(thread is not _MAIN for thread in reads.threads["preview"])
    assert window.settings_controls.backup_retention_status.text().startswith(
        "Dry run reviewed · no files removed"
    )
    assert "execute" not in reads.threads
    assert window.settings_controls.review_backup_retention_button.isEnabled()


def test_a_confirmed_prune_runs_off_the_gui_thread(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, root = _safety_window(qtbot, tmp_path, monkeypatch)
    reads = _PlanReads(root, entries=3).install(monkeypatch)
    _confirmations(monkeypatch, answer=True)

    window.backup_controls._review_backup_retention()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.settings_controls.backup_retention_status.text().startswith(
            "Pruned 3 transaction"
        ),
        timeout=_WAIT_MS,
    )
    assert reads.threads["execute"] and reads.threads["execute"][0] is not _MAIN


def test_nothing_expired_names_what_clear_all_could_retire(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, root = _safety_window(qtbot, tmp_path, monkeypatch)
    reads = _PlanReads(root, entries=0).install(monkeypatch)
    asked = _confirmations(monkeypatch, answer=True)

    window.backup_controls._review_backup_retention()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.settings_controls.backup_retention_status.text().startswith(
            "No retention-expired"
        ),
        timeout=_WAIT_MS,
    )
    assert (
        "Clear All can retire 0 terminal directories"
        in window.settings_controls.backup_retention_status.text()
    )
    assert asked == []
    assert all(thread is not _MAIN for thread in reads.threads["preview_clear"])


def test_the_clear_all_preview_is_read_in_the_background(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, root = _safety_window(qtbot, tmp_path, monkeypatch)
    reads = _PlanReads(root).install(monkeypatch)
    asked = _confirmations(monkeypatch, answer=False)
    reads.release.clear()

    window.backup_controls._clear_all_backups()

    assert window.settings_controls.backup_retention_status.text() == (
        "Preparing the Clear All preview in the background…"
    )
    window.backup_controls._clear_all_backups()  # a second click while it runs
    assert window.settings_controls.backup_retention_status.text() == (
        "Available when reviewing backups finishes."
    )
    reads.release.set()
    qtbot.waitUntil(lambda: bool(asked), timeout=_WAIT_MS)  # type: ignore[attr-defined]

    assert len(reads.threads["preview_clear"]) == 1
    assert reads.threads["preview_clear"][0] is not _MAIN
    assert asked == ["Clear All Reviewed Backups?"]
    assert (
        window.settings_controls.backup_retention_status.text()
        == "Backup clear cancelled · no files changed"
    )


def test_a_preview_of_a_folder_changed_meanwhile_is_not_used(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, root = _safety_window(qtbot, tmp_path, monkeypatch)
    reads = _PlanReads(root).install(monkeypatch)
    asked = _confirmations(monkeypatch, answer=True)
    reads.release.clear()

    window.backup_controls._clear_all_backups()
    other = tmp_path / "other"
    other.mkdir()
    window.settings_controls.backup_directory_setting.setText(str(other))
    reads.release.set()
    qtbot.waitUntil(lambda: not window.backup_controls._backup_plan_runner.busy, timeout=_WAIT_MS)  # type: ignore[attr-defined]
    qtbot.wait(50)  # type: ignore[attr-defined]

    assert asked == []
    assert window.settings_controls.backup_retention_status.text().startswith(
        "The Recovery folder changed. Nothing was changed."
    )


def test_backup_review_runs_in_the_background_with_eager_startup(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, root = _safety_window(qtbot, tmp_path, monkeypatch, defer=False)
    reads = _PlanReads(root).install(monkeypatch)
    asked = _confirmations(monkeypatch, answer=True)

    window.backup_controls._review_backup_retention()

    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: window.settings_controls.backup_retention_status.text().startswith(
            "Pruned 2 transaction"
        ),
        timeout=_WAIT_MS,
    )
    assert asked == ["Prune old transaction backups?"]
    assert reads.threads["preview"][0] is not _MAIN
    assert reads.threads["execute"][0] is not _MAIN
