"""0.8.62: a Shift-click or Ctrl+A over thousands of Review rows costs what one row costs.

Clicking one file in Review, then Shift-clicking another, froze
the desktop for 5-10 s. On a copy of production (57,130 rows shown) a 10,000-row Shift-click
stood still for 6.4 s and Ctrl+A for 37 s: each selection change listed every selected row
(``selectedRows``: a model index per row, a Python ``flags`` call per cell) a dozen times and
made a record, a ``Path`` and both rechecks per selected row for each decision and label; all
of it ran again when the first row's proposal arrived.

These tests count the work instead of timing it (stable on a busy PC and on Linux CI): the
records made, the rechecks worked out and the model indexes listed do not grow with the
selection. The behaviour tests check that the decisions, their words and the actions follow the
same rows as before.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, Qt
from PySide6.QtTest import QTest
from tests.ui.test_v0833a_responsive_review import (
    _candidate,
    _item,
    _Reads,
    _settled,
    _window,
)

import beatneat.ui.review_selection_controller as selection_module
from beatneat.application.review_rows import (
    FACT_ALBUM_RECHECK,
    FACT_APPROVED,
    FACT_DAMAGED,
    FACT_IDENTITY_RECHECK,
    FACT_REQUIRED,
    review_item_requires_album_recheck,
    review_item_requires_identity_recheck,
    review_row_facts,
)
from beatneat.config import UserSettings
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import ReviewState
from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_proposal_rows import ReviewProposalRows
from beatneat.ui.review_queue_controller import ReviewQueueController
from beatneat.ui.review_queue_index import (
    build_review_queue_index,
    patched,
    redrawn_for,
)
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.review_selection_facts import (
    ReviewViewFacts,
    SelectedReviewPaths,
    SelectedSpans,
)
from beatneat.ui.review_selection_reads import DECISION_TRACKS
from beatneat.ui.reviewer_decisions import MAXIMUM_TRACKS

_WAIT_MS = 60_000
_ROWS = 12_000


def _queue(folder: Path, count: int) -> list[ReviewQueueItem]:
    """Every state the decisions tell apart: waiting, approved, applied, damaged, and both
    rechecks (an album proposal missing, a filename naming another song)."""

    rows: list[ReviewQueueItem] = []
    for index in range(count):
        item = _item(folder, index)
        if index % 11 == 0:
            item = replace(item, candidate_status="applied", review_state="not_ready")
        if index % 17 == 0:
            item = replace(item, damaged_source=True, damage_summary="Truncated")
        if index % 23 == 0:
            item = replace(
                item,
                proposed_album=None,
                provider="acoustid+musicbrainz",
                review_state="required",
                candidate_status="proposed",
            )
        if index % 29 == 0:
            item = replace(
                item,
                path=str(folder / "Other" / f"Someone Else {index} - Another Song {index}.mp3"),
                review_state="required",
                candidate_status="proposed",
                effective_change_state="metadata_changes",
            )
        rows.append(item)
    return rows


class _Work:
    """Counts what the GUI thread does per selected row: records made, rechecks worked out,
    rows listed as model indexes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: Counter[str] = Counter()
        work = self

        def counted(name: str, function: Callable[..., Any]) -> Callable[..., Any]:
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                work.calls[name] += 1
                return function(*args, **kwargs)

            return wrapper

        monkeypatch.setattr(
            ReviewQueueController,
            "review_item_at_row",
            counted("review_item_at_row", ReviewQueueController.review_item_at_row),
        )
        monkeypatch.setattr(
            ReviewProposalRows,
            "__getitem__",
            counted("record", ReviewProposalRows.__getitem__),
        )
        monkeypatch.setattr(
            selection_module,
            "review_item_requires_album_recheck",
            counted("album_recheck", selection_module.review_item_requires_album_recheck),
        )
        monkeypatch.setattr(
            selection_module,
            "review_item_requires_identity_recheck",
            counted("identity_recheck", selection_module.review_item_requires_identity_recheck),
        )
        monkeypatch.setattr(
            QItemSelectionModel,
            "selectedRows",
            counted("selectedRows", QItemSelectionModel.selectedRows),
        )
        monkeypatch.setattr(ReviewQueueModel, "flags", counted("flags", ReviewQueueModel.flags))

    def take(self) -> Counter[str]:
        taken, self.calls = self.calls, Counter()
        return taken


def _point(window: MainWindow, row: int) -> QPoint:
    table = window.review_page.review_table
    index = table.model().index(row, 2)
    table.scrollTo(index)
    return table.visualRect(index).center()


def _click(window: MainWindow, row: int, modifier: Qt.KeyboardModifier) -> None:
    table = window.review_page.review_table
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, _point(window, row))


def _shown(qtbot: Any, window: MainWindow) -> None:
    qtbot.waitUntil(
        lambda: not window.review_selection_controller.selection_pending, timeout=_WAIT_MS
    )
    qtbot.wait(20)


@pytest.fixture
def scaled(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    items = _queue(tmp_path / "lib", _ROWS)
    reads = _Reads(items).install(monkeypatch)
    window = _window(qtbot, tmp_path)
    window.resize(1600, 1000)
    # 0.9.8: the large queue's first load gets two minutes between steps; with eight test
    # groups running at once, 30 s was too short (the program is not slower).
    reads.wait_for(qtbot, lambda: _settled(window, _ROWS), idle_ms=120_000)
    return window


def _selected_items(window: MainWindow) -> list[ReviewQueueItem]:
    """The selected rows' records, the long way (a model index per row, as before 0.8.62)."""

    queue = window.review_queue_controller
    table = window.review_page.review_table
    rows = sorted(index.row() for index in table.selectionModel().selectedRows())
    return [queue.review_item_at_row(row) for row in rows]


# -- the work does not grow with the selection --------------------------------------------------


@pytest.mark.timeout(600)
def test_a_shift_click_over_10000_rows_does_the_work_of_a_few(
    qtbot: Any, scaled: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = scaled
    work = _Work(monkeypatch)
    spent: dict[int, Counter[str]] = {}
    for count in (2_000, 10_000):
        _click(window, 5, Qt.KeyboardModifier.NoModifier)
        _shown(qtbot, window)
        point = _point(window, 5 + count)
        work.take()
        QTest.mouseClick(
            window.review_page.review_table.viewport(),
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ShiftModifier,
            point,
        )
        _shown(qtbot, window)
        spent[count] = work.take()
        assert window.review_selection_controller.selected_count() == count + 1
        assert window.review_page.review_bulk_bar.isVisible()
    for count, calls in spent.items():
        # No model index per selected row, a handful of records (the first row's proposal), and
        # no recheck worked out per selected row.
        assert calls["selectedRows"] == 0, (count, calls)
        assert calls["review_item_at_row"] <= 40, (count, calls)
        assert calls["record"] <= 60, (count, calls)
        assert calls["album_recheck"] + calls["identity_recheck"] <= 8, (count, calls)
    # Repainting the edge of the viewport can read one more record. Five times
    # as many selected rows must still cost the same number of other calls.
    small, large = spent[2_000], spent[10_000]
    assert abs(large["record"] - small["record"]) <= 1, spent
    assert {key: n for key, n in large.items() if key != "record"} == {
        key: n for key, n in small.items() if key != "record"
    }


@pytest.mark.timeout(600)
def test_ctrl_a_and_shift_down_over_the_whole_queue_do_the_work_of_a_few(
    qtbot: Any, scaled: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = scaled
    table = window.review_page.review_table
    _click(window, 5, Qt.KeyboardModifier.NoModifier)
    _shown(qtbot, window)
    work = _Work(monkeypatch)
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    _shown(qtbot, window)
    # The header is painted with every row selected: it never asks the model about each row
    # (Qt asked whether each painted column was selected: a flags call per row and column).
    header = window.review_page.review_header
    header.viewport().repaint()
    qtbot.wait(50)
    every = work.take()
    assert every["flags"] <= 2_000, every
    assert window.review_selection_controller.selected_count() == _ROWS
    assert every["selectedRows"] == 0, every
    assert every["review_item_at_row"] <= 40, every
    assert every["record"] <= 60, every
    assert every["album_recheck"] + every["identity_recheck"] <= 8, every
    # The header's box says every row is selected; the proposal header counts them.
    assert window.review_page.review_header.checkbox.checkState() == Qt.CheckState.Checked
    assert window.review_page.review_proposal_position.text() == (
        f"{_ROWS:,} selected of {_ROWS:,}"
    )
    # Back to one row, then Shift+Down twice from a 3,000-row range: each step as cheap.
    _click(window, 100, Qt.KeyboardModifier.NoModifier)
    _shown(qtbot, window)
    _click(window, 3_099, Qt.KeyboardModifier.ShiftModifier)
    _shown(qtbot, window)
    work.take()
    for _ in range(2):
        QTest.keyClick(table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        _shown(qtbot, window)
    extended = work.take()
    assert window.review_selection_controller.selected_count() == 3_002
    assert extended["selectedRows"] == 0, extended
    assert extended["review_item_at_row"] <= 80, extended
    assert extended["album_recheck"] + extended["identity_recheck"] <= 16, extended


# -- the decisions and their words follow the same rows ----------------------------------------


def _expected(items: list[ReviewQueueItem]) -> dict[str, Any]:
    """What the decisions worked out before 0.8.62, row by row."""

    states = [item.review_state for item in items]
    return {
        "pending": all(state == ReviewState.REQUIRED.value for state in states),
        "actionable": all(
            state in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value} for state in states
        ),
        "approved": sum(state == ReviewState.APPROVED.value for state in states),
        "all_approved": bool(items)
        and all(state == ReviewState.APPROVED.value for state in states),
        "album": any(review_item_requires_album_recheck(item) for item in items),
        "identity": any(review_item_requires_identity_recheck(item) for item in items),
        "damaged": sum(1 for item in items if item.damaged_source),
    }


def _select_spans(window: MainWindow, spans: list[tuple[int, int]]) -> None:
    model = window.review_page.review_model
    selection = QItemSelection()
    for top, bottom in spans:
        selection.select(model.index(top, 0), model.index(bottom, model.columnCount() - 1))
    window.review_page.review_table.selectionModel().select(
        selection,
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )


@pytest.mark.timeout(600)
def test_the_decisions_and_their_words_follow_the_selected_rows(
    qtbot: Any, scaled: MainWindow
) -> None:
    window = scaled
    page = window.review_page
    controller = window.review_selection_controller
    queue = window.review_queue_controller
    # The queue has every kind of row the decisions tell apart.
    items = [queue.review_item_at_row(row) for row in range(page.review_model.rowCount())]
    assert any(review_item_requires_album_recheck(item) for item in items)
    assert any(review_item_requires_identity_recheck(item) for item in items)
    assert any(item.damaged_source for item in items)
    required_rows = [
        row for row, item in enumerate(items) if item.review_state == ReviewState.REQUIRED.value
    ]
    approved_rows = [
        row for row, item in enumerate(items) if item.review_state == ReviewState.APPROVED.value
    ]
    pending_run = next(
        (first, first + 1)
        for first in required_rows
        if first + 1 in required_rows
        and not review_item_requires_album_recheck(items[first])
        and not review_item_requires_album_recheck(items[first + 1])
        and not items[first].damaged_source
        and not items[first + 1].damaged_source
    )
    cases: list[list[tuple[int, int]]] = [
        [(0, 9_999)],
        [(3, 3_000), (5_000, 5_100), (11_000, 11_999)],
        [pending_run],
        [(row, row) for row in approved_rows[:40]],
        [(row, row) for row in required_rows[:300]],
    ]
    random.seed(862)
    for _ in range(4):
        tops = sorted(random.sample(range(_ROWS), 6))
        cases.append([(top, min(top + random.randint(0, 900), _ROWS - 1)) for top in tops])
    for spans in cases:
        _select_spans(window, spans)
        _shown(qtbot, window)
        chosen = _selected_items(window)
        expected = _expected(chosen)
        selected = SelectedSpans.of(page.review_table.selectionModel())
        facts = controller.selection_facts()
        assert facts.count(FACT_REQUIRED | FACT_APPROVED, selected) == sum(
            item.review_state in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value}
            for item in chosen
        )
        assert controller.selected_count() == len(chosen)
        assert page.reject_button.isEnabled() is expected["pending"], spans
        assert page.keep_unresolved_action.isEnabled() is expected["pending"], spans
        assert page.approve_button.isEnabled() is expected["actionable"], spans
        assert page.recheck_selected_albums_action.isEnabled() is expected["album"], spans
        tooltip = page.approve_button.toolTip()
        if expected["identity"]:
            assert "file names disagree" in tooltip.casefold()
        elif expected["album"]:
            assert "Album recheck is recommended" in tooltip
        else:
            assert "recheck" not in tooltip.lower()
        guidance = page.review_operator_guidance.text()
        assert guidance.startswith(f"{len(chosen)} selected · {expected['approved']} approved")
        banner = page.review_damage_banner
        if expected["damaged"]:
            assert not banner.isHidden()
            assert f"{expected['damaged']} of the {len(chosen)} selected files" in banner.text()
        else:
            assert banner.isHidden()
        assert page.delete_review_files_button.text() == f"Remove {len(chosen):,} selected…"
        assert page.delete_review_files_button.isEnabled() is (len(chosen) <= 256)
        assert page.bulk_apply_button.isEnabled() is (
            expected["all_approved"] and 2 <= len(chosen) <= 256
        )
        assert page.reject_button.text() == f"Keep {len(chosen)} as is"
        assert page.review_proposal_position.text() == (
            f"{len(chosen):,} selected of {page.review_model.rowCount():,}"
        )


@pytest.mark.timeout(600)
def test_the_actions_take_the_same_rows_after_a_sort_and_a_shift_click(
    qtbot: Any, scaled: MainWindow
) -> None:
    window = scaled
    page = window.review_page
    controller = window.review_selection_controller
    # Sorted by title: the rows' order changes, and the facts follow it.
    page.review_table.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    qtbot.waitUntil(lambda: page.review_model.sorted_by is not None, timeout=_WAIT_MS)
    _click(window, 40, Qt.KeyboardModifier.NoModifier)
    _shown(qtbot, window)
    _click(window, 1_440, Qt.KeyboardModifier.ShiftModifier)
    _shown(qtbot, window)
    chosen = _selected_items(window)
    assert len(chosen) == 1_401
    expected_paths = tuple(Path(item.path) for item in chosen)
    # What Approve, Keep as is and Set aside act on, and the reviewer decisions' tracks.
    targets = window.review_approvals_controller.selected_review_targets()
    assert tuple(target.path for target in targets) == expected_paths
    paths = window.reviewer_decisions_controller.review_decision_paths()
    assert paths == expected_paths
    assert expected_paths == paths
    assert len(paths) == len(expected_paths)
    assert tuple(paths) == expected_paths
    assert paths[:DECISION_TRACKS] == expected_paths[:DECISION_TRACKS]
    assert paths[-1] == expected_paths[-1]
    snapshot, _current = window.review_queue_controller.review_selection_snapshot()
    assert snapshot == frozenset(item.path for item in chosen)
    facts = controller.selection_facts()
    spans = controller.selection_spans()
    assert facts.count(FACT_APPROVED, spans) == sum(
        item.review_state == ReviewState.APPROVED.value for item in chosen
    )
    assert facts.count(FACT_DAMAGED, spans) == sum(item.damaged_source for item in chosen)
    # The reviewer decision panel counts every selected track; too many to record at once.
    panel = page.reviewer_decision_panel
    qtbot.waitUntil(lambda: "1401 tracks selected" in panel.status.text(), timeout=_WAIT_MS)
    assert not panel.record_button.isEnabled()


@pytest.mark.timeout(600)
def test_a_busy_track_in_a_large_selection_holds_its_decisions(
    qtbot: Any, scaled: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = scaled
    controller = window.review_selection_controller
    queue = window.review_queue_controller
    _click(window, 10, Qt.KeyboardModifier.NoModifier)
    _shown(qtbot, window)
    _click(window, 5_010, Qt.KeyboardModifier.ShiftModifier)
    _shown(qtbot, window)
    inside = Path(queue.review_item_at_row(4_321).path).absolute()
    outside = Path(queue.review_item_at_row(9_000).path).absolute()
    spans = controller.selection_spans()
    assert controller.selection_includes(frozenset({inside}), spans)
    assert not controller.selection_includes(frozenset({outside}), spans)
    assert controller.selection_includes(frozenset({outside, inside}), spans)
    monkeypatch.setattr(window, "_active_background_processing_paths", lambda: frozenset({inside}))
    assert controller.selection_conflicts_with_background_work()
    assert window._background_processing_conflicts(
        tuple(Path(item.path) for item in _selected_items(window))
    )
    monkeypatch.setattr(window, "_active_background_processing_paths", lambda: frozenset({outside}))
    assert not controller.selection_conflicts_with_background_work()
    monkeypatch.setattr(controller, "review_busy_paths", lambda: frozenset({inside}))
    assert controller.selection_is_busy()
    monkeypatch.setattr(controller, "review_busy_paths", lambda: frozenset({outside}))
    assert not controller.selection_is_busy()


@pytest.mark.timeout(600)
def test_several_rows_never_build_the_hidden_why_card(
    qtbot: Any, scaled: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = scaled
    page = window.review_page
    controller = window.review_selection_controller
    built: list[object] = []
    monkeypatch.setattr(page.review_why_panel, "show_why", built.append)
    _click(window, 5, Qt.KeyboardModifier.NoModifier)
    _shown(qtbot, window)
    _click(window, 3_005, Qt.KeyboardModifier.ShiftModifier)
    _shown(qtbot, window)
    assert window.review_workspace.summary_shown
    item = window.review_queue_controller.review_item_at_row(5)
    # The first row's proposal arrives with a why: the hidden card is cleared, not built.
    controller.show_review_why(item, _candidate(item), cast(Any, object()))
    assert built == []
    assert not page.review_why_panel.copy_button.isEnabled()


# -- the pieces ---------------------------------------------------------------------------------


def test_selected_spans_count_list_and_clip_rows() -> None:
    spans = SelectedSpans.from_rows([9, 3, 4, 5, 5, 12, 10, 11])
    assert spans.spans == ((3, 5), (9, 12))
    assert spans.count == len(spans) == 7
    assert spans.first == 3
    assert list(spans.rows()) == [3, 4, 5, 9, 10, 11, 12]
    assert list(spans.rows(4)) == [3, 4, 5, 9]
    assert list(spans.rows(0)) == []
    assert spans.clipped(11).spans == ((3, 5), (9, 10))
    assert spans.clipped(4).spans == ((3, 3),)
    assert spans.clipped(100) is spans
    assert not SelectedSpans() and SelectedSpans().first is None
    assert SelectedSpans.from_rows([1, 2]) == SelectedSpans([(1, 2)])


def test_view_facts_count_and_find_as_a_walk_over_the_rows_would() -> None:
    random.seed(8620)
    facts = bytes(random.randrange(32) for _ in range(5_000))
    order = list(range(5_000))
    random.shuffle(order)
    view = ReviewViewFacts(facts, order)
    assert len(view) == 5_000
    for _ in range(25):
        rows = random.sample(range(5_000), random.randint(1, 1_200))
        spans = SelectedSpans.from_rows(rows)
        for fact in (
            FACT_IDENTITY_RECHECK,
            FACT_ALBUM_RECHECK,
            FACT_REQUIRED,
            FACT_APPROVED,
            FACT_DAMAGED,
            FACT_REQUIRED | FACT_APPROVED,
        ):
            wanted = [row for row in sorted(set(rows)) if facts[order[row]] & fact]
            assert view.count(fact, spans) == len(wanted)
            assert list(view.rows_with(fact, spans)) == wanted
    # A row of another queue has no facts (never once the rows and the index agree).
    assert (
        ReviewViewFacts(b"\x04\x08", [0, 1, 7]).count(FACT_REQUIRED, SelectedSpans([(0, 2)])) == 1
    )


def test_selected_paths_equal_the_tuple_they_replace(tmp_path: Path) -> None:
    items = ReviewProposalRows.from_items(_queue(tmp_path, 900), lambda: None)
    order = list(reversed(range(900)))
    spans = SelectedSpans([(0, 3), (10, 699)])
    paths = SelectedReviewPaths.of(items, order, spans)
    expected = tuple(Path(items[order[row]].path) for row in spans.rows())
    assert len(paths) == len(expected) == 694
    assert paths == expected and expected == paths
    assert (paths != expected) is False
    assert list(paths) == list(expected)
    assert paths[:DECISION_TRACKS] == expected[:DECISION_TRACKS]
    assert paths[0] == expected[0] and paths[-1] == expected[-1]
    assert paths[300:310] == expected[300:310]
    assert paths == SelectedReviewPaths.of(items, order, spans)
    assert paths != SelectedReviewPaths.of(items, order, SelectedSpans([(0, 3)]))
    assert paths != expected[:-1]
    assert hash(paths) == hash(expected)
    # The panel's reads and its limit fit in the paths made at once.
    assert DECISION_TRACKS < SelectedReviewPaths.HEAD and MAXIMUM_TRACKS < SelectedReviewPaths.HEAD
    # Rows past the end of the queue are left out, as before.
    assert len(SelectedReviewPaths.of(items, order, SelectedSpans([(895, 950)]))) == 5
    assert SelectedReviewPaths.of(items, order, SelectedSpans()) == ()


def _facts_of(items: Iterator[ReviewQueueItem] | list[ReviewQueueItem]) -> list[int]:
    return [review_row_facts(item) for item in items]


def test_the_queue_index_keeps_each_rows_facts_through_its_changes(tmp_path: Path) -> None:
    items = _queue(tmp_path / "lib", 400)
    roots = (tmp_path / "lib",)
    settings = UserSettings()
    index = build_review_queue_index(items, settings=settings, roots=roots)
    assert index.row_facts == _facts_of(items)
    assert index.facts_bytes() == bytes(_facts_of(items))
    # Drawn for other naming settings: the same facts.
    other = settings.model_copy(update={"naming_template": "{album}/{track:02} - {title}"})
    assert redrawn_for(index, settings=other, roots=roots).row_facts == index.row_facts
    # The last artwork write's row is drawn again: the facts stay.
    assert index.with_artwork_path(Path(items[3].path)).row_facts == index.row_facts
    # An approval read again: its row's facts follow it.
    approved = replace(items[7], review_state="approved", candidate_status="selected")
    joining = _item(tmp_path / "lib", 9_999)
    changed = patched(
        index,
        [approved, joining],
        [items[12].inventory_record_id],
        settings=settings,
        roots=roots,
        artwork_path=None,
    )
    assert changed.row_facts == _facts_of(changed.items)
    assert changed.facts_bytes() == bytes(_facts_of(changed.items))
    # Built again from the old index's rows: the kept rows' facts are its own.
    again = build_review_queue_index(changed.items, settings=settings, roots=roots, reuse=changed)
    assert again.row_facts == _facts_of(changed.items)
    # An index made without facts (by hand) works them out when asked.
    bare = replace(index, row_facts=[], _facts_bytes=None)
    assert bare.facts_bytes() == bytes(_facts_of(items))
    assert patched(
        bare, [approved], [], settings=settings, roots=roots, artwork_path=None
    ).row_facts == (
        _facts_of(
            patched(index, [approved], [], settings=settings, roots=roots, artwork_path=None).items
        )
    )
