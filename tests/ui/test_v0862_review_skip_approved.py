"""0.8.62: Skip on an approved proposal says what it does.

Pressing Skip on an approved proposal that was not written yet should keep it out of a
bulk Apply. Previously Skip only marked proposals that waited for a decision and
just moved on, leaving the approval in the next Apply. Now Skip on such a proposal says so in its
tooltip and asks whether to take it out of the next Apply (Undo the decision, U); the bulk bar's
Skip N skips the ones that wait for a decision and says how many are approved, which stay
selected for Undo the decision. A proposal that waits for a decision skips as before.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox
from tests.ui.test_v0858_review_workbench import _library, _window

from beatneat.ui.main_window import MainWindow
from beatneat.ui.review_items import (
    SKIP_APPROVED_KEPT_TEXT,
    SKIP_APPROVED_TOOLTIP,
    SKIP_TOOLTIP,
    skipped_with_approved_text,
)


def _state(window: MainWindow, path: Path) -> str:
    queue = window.review_queue_controller
    item = queue.review_queue_index().items_at_paths([path]).get(path)
    assert item is not None
    return item.review_state


def _approve(qtbot: Any, window: MainWindow, path: Path) -> None:
    queue = window.review_queue_controller
    assert queue.select_review_path(path)
    page = window.review_page
    qtbot.waitUntil(page.approve_button.isEnabled, timeout=10_000)
    page.approve_button.click()
    qtbot.waitUntil(lambda: _state(window, path) == "approved", timeout=10_000)
    qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=10_000)


def _selected_paths(window: MainWindow) -> set[Path]:
    return set(window.reviewer_decisions_controller.review_decision_paths())


def _skipped(window: MainWindow, path: Path) -> bool:
    return os.path.normcase(str(path)) in window.review_queue_controller._skipped


@pytest.fixture
def review(qtbot: Any, tmp_path: Path) -> tuple[MainWindow, list[Path]]:
    factory, paths = _library(tmp_path)
    window = _window(qtbot, factory, review_start_state="all")
    window.resize(1920, 1080)
    qtbot.wait(20)
    return window, paths


def test_skip_on_an_approved_proposal_asks_to_take_it_out_of_the_next_apply(
    qtbot: Any, review: tuple[MainWindow, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    window, paths = review
    page = window.review_page
    queue = window.review_queue_controller
    _approve(qtbot, window, paths[0])
    assert queue.select_review_path(paths[0])
    assert page.review_skip_button.toolTip() == SKIP_APPROVED_TOOLTIP
    asked: list[str] = []
    answer = QMessageBox.StandardButton.No

    def question(_parent: Any, title: str, text: str, *_args: Any) -> Any:
        asked.append(f"{title}: {text}")
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    # No: it stays approved, selected and in the next Apply; nothing is skipped.
    page.review_skip_button.click()
    assert len(asked) == 1 and "Take this approval out of the next Apply?" in asked[0]
    assert page.review_action_status.text() == SKIP_APPROVED_KEPT_TEXT
    assert _state(window, paths[0]) == "approved"
    assert _selected_paths(window) == {paths[0]}
    assert not _skipped(window, paths[0])
    # The S key asks the same.
    assert window.review_keyboard.trigger("skip")
    assert len(asked) == 2
    assert _state(window, paths[0]) == "approved"
    # Yes: Undo the decision takes it out; the proposal waits for a decision again.
    answer = QMessageBox.StandardButton.Yes
    page.review_skip_button.click()
    assert len(asked) == 3
    qtbot.waitUntil(lambda: _state(window, paths[0]) == "required", timeout=10_000)
    assert queue.select_review_path(paths[0])
    assert page.review_skip_button.toolTip() == SKIP_TOOLTIP


def test_skip_on_a_proposal_to_decide_skips_as_before(
    qtbot: Any, review: tuple[MainWindow, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    window, paths = review
    page = window.review_page
    queue = window.review_queue_controller

    def unexpected(*_args: Any) -> Any:
        raise AssertionError("Skip asked about a proposal that waits for a decision")

    monkeypatch.setattr(QMessageBox, "question", unexpected)
    assert queue.select_review_path(paths[1])
    assert page.review_skip_button.toolTip() == SKIP_TOOLTIP
    assert _state(window, paths[1]) == "required"
    page.review_skip_button.click()
    assert _skipped(window, paths[1])
    selected = _selected_paths(window)
    assert len(selected) == 1 and paths[1] not in selected
    (moved_to,) = selected
    assert _state(window, moved_to) == "required"
    assert window.review_workspace.state_segment.buttons["skipped"].text() == "Skipped 1"


def test_skip_n_skips_those_to_decide_and_keeps_the_approved_ones_selected(
    qtbot: Any, review: tuple[MainWindow, list[Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    window, paths = review
    page = window.review_page
    queue = window.review_queue_controller
    bar = page.review_bulk_bar
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: pytest.fail("Skip N asks nothing"))
    _approve(qtbot, window, paths[0])
    _approve(qtbot, window, paths[1])
    four = tuple(path.absolute() for path in paths[:4])
    assert queue.select_review_paths(four)
    assert window.review_selection_controller.approved_pending_count() == 2
    assert "2 are approved" in bar.skip_button.toolTip()
    assert "Undo the decision (U)" in bar.skip_button.toolTip()
    bar.skip_button.click()
    assert page.review_action_status.text() == skipped_with_approved_text(2, 2)
    assert page.review_action_status.text() == (
        "Skipped 2 · 2 approved stay in the next Apply and are still selected: Undo the "
        "decision (U) takes them out"
    )
    assert _skipped(window, paths[2]) and _skipped(window, paths[3])
    assert not _skipped(window, paths[0]) and not _skipped(window, paths[1])
    assert _selected_paths(window) == {paths[0], paths[1]}
    assert _state(window, paths[0]) == _state(window, paths[1]) == "approved"
    # Only approved ones selected: nothing is skipped and the selection stays.
    bar.skip_button.click()
    assert page.review_action_status.text() == (
        "Nothing skipped · 2 approved stay in the next Apply and are still selected: Undo the "
        "decision (U) takes them out"
    )
    assert _selected_paths(window) == {paths[0], paths[1]}
    # Undo the decision (U) then takes them out of the next Apply.
    assert window.review_keyboard.trigger("undo_decision")
    qtbot.waitUntil(
        lambda: _state(window, paths[0]) == _state(window, paths[1]) == "required",
        timeout=10_000,
    )


def test_skip_n_without_approved_proposals_skips_as_before(
    qtbot: Any, review: tuple[MainWindow, list[Path]]
) -> None:
    window, paths = review
    page = window.review_page
    queue = window.review_queue_controller
    assert queue.select_review_paths(tuple(path.absolute() for path in paths[1:4]))
    bar = page.review_bulk_bar
    assert bar.skip_button.toolTip().startswith("Skip the 3 selected proposals for now (S)")
    bar.skip_button.click()
    assert all(_skipped(window, path) for path in paths[1:4])
    assert "Skipped 3" in page.review_action_status.text()


def test_the_words_for_one_approved_proposal() -> None:
    assert skipped_with_approved_text(3, 1) == (
        "Skipped 3 · 1 approved stays in the next Apply and is still selected: Undo the "
        "decision (U) takes it out"
    )
    assert skipped_with_approved_text(0, 1).startswith("Nothing skipped · 1 approved stays")
