"""Review gives the proposal a third of wide windows and remembers a dragged divider."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from tests.albums_fixtures import seed_tracks

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import AppSettingModel
from beatneat.db.ui_state_repository import (
    REVIEW_SPLIT_KEY,
    ReviewSplitState,
    ReviewSplitStateRepository,
)
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_rail import RAIL_WIDTH
from beatneat.ui.review_workspace import (
    DEFAULT_QUEUE_SHARE,
    PROPOSAL_COMFORT_WIDTH,
    PROPOSAL_MIN_WIDTH,
    QUEUE_WIDTH,
)
from beatneat.ui.wrapping_row import WrappingRowLayout


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    return factory


def _window(qtbot: Any, session_factory: SessionFactory, width: int) -> MainWindow:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(width, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _settle(qtbot: Any, ms: int = 60) -> None:
    QApplication.processEvents()
    qtbot.wait(ms)


def _share(window: MainWindow) -> float:
    queue, proposal = window.review_workspace.workspace_splitter.sizes()[:2]
    return queue / (queue + proposal)


@pytest.mark.parametrize("width", [1920, 2560])
def test_the_review_queue_takes_two_thirds_and_the_proposal_one(
    qtbot: Any, session_factory: SessionFactory, width: int
) -> None:
    window = _window(qtbot, session_factory, width)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        assert _share(window) == pytest.approx(DEFAULT_QUEUE_SHARE, abs=0.01)
        assert window.review_workspace.user_queue_share is None
        # A resize keeps the default share.
        window.resize(width + 400, 900)
        _settle(qtbot)
        assert _share(window) == pytest.approx(DEFAULT_QUEUE_SHARE, abs=0.01)
        # The queue's table fills its pane.
        table = window.review_page.review_table
        assert table.horizontalHeader().length() >= table.viewport().width() - 2
    finally:
        window.close()


@pytest.mark.parametrize("width", [1366, 1440])
def test_a_narrow_window_gives_the_proposal_its_comfortable_width(
    qtbot: Any, session_factory: SessionFactory, width: int
) -> None:
    # Give the proposal 420 px in narrower windows until the user drags.
    window = _window(qtbot, session_factory, width)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        page = window.review_workspace
        queue, proposal = page.workspace_splitter.sizes()[:2]
        assert (queue + proposal) * (1 - DEFAULT_QUEUE_SHARE) < PROPOSAL_COMFORT_WIDTH
        assert proposal == PROPOSAL_COMFORT_WIDTH
        assert queue >= QUEUE_WIDTH and queue > proposal
        assert page.user_queue_share is None
        # A wider window gives the proposal one third.
        window.resize(1920, 900)
        _settle(qtbot)
        assert _share(window) == pytest.approx(DEFAULT_QUEUE_SHARE, abs=0.01)
        window.resize(width, 900)
        _settle(qtbot)
        assert page.workspace_splitter.sizes()[1] == PROPOSAL_COMFORT_WIDTH
        # A dragged share always wins, below the comfortable width too (0.8.58: 0.72, as the
        # filters rail beside the list leaves the proposal its narrowest width there).
        splitter = page.workspace_splitter
        queue, proposal = splitter.sizes()[:2]
        splitter.moveSplitter(round((queue + proposal) * 0.72), 1)
        _settle(qtbot)
        assert page.user_queue_share == pytest.approx(0.72, abs=0.01)
        assert splitter.sizes()[1] < PROPOSAL_COMFORT_WIDTH
        window.resize(width + 20, 900)
        _settle(qtbot)
        assert _share(window) == pytest.approx(0.72, abs=0.01)
    finally:
        window.close()


def test_a_narrow_window_keeps_the_queues_width_and_the_proposals_narrowest(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    # 0.8.58: 1100 px beside the filters rail (its 220 px and the gap to the list).
    window = _window(qtbot, session_factory, 1100 + RAIL_WIDTH + 12)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        queue, proposal = window.review_workspace.workspace_splitter.sizes()[:2]
        assert proposal >= PROPOSAL_MIN_WIDTH
        # Too narrow for both widths: the queue keeps 380, the proposal takes the rest (420 here
        # at most).
        assert queue >= QUEUE_WIDTH
        assert proposal <= PROPOSAL_COMFORT_WIDTH
    finally:
        window.close()


def test_a_dragged_divider_is_remembered_and_wins(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 1920)
    page = window.review_workspace
    splitter = page.workspace_splitter
    window.navigation.setCurrentRow(Workspace.REVIEW)
    _settle(qtbot)
    queue, proposal = splitter.sizes()[:2]
    # The user drags the divider to the middle (only a drag moves it by signal).
    splitter.moveSplitter((queue + proposal) // 2, 1)
    _settle(qtbot)
    assert page.user_queue_share == pytest.approx(0.5, abs=0.01)
    assert _share(window) == pytest.approx(0.5, abs=0.01)
    window.resize(1500, 900)
    _settle(qtbot)
    assert _share(window) == pytest.approx(0.5, abs=0.01)
    # The save waits for the divider to rest; closing the window saves it now and stops the
    # delay.
    timer = page._split_save_timer
    assert timer.isActive()
    window.close()
    assert not timer.isActive()
    with session_factory() as session:
        saved = ReviewSplitStateRepository(session).load().queue_share
    assert saved == pytest.approx(0.5, abs=0.01)

    # The next window opens at the remembered position, not at 3:1.
    again = _window(qtbot, session_factory, 1440)
    try:
        again.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        assert again.review_workspace.user_queue_share == pytest.approx(0.5, abs=0.01)
        assert _share(again) == pytest.approx(0.5, abs=0.01)
    finally:
        again.close()


def test_a_divider_resting_after_a_drag_is_saved(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 1920)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        splitter = window.review_workspace.workspace_splitter
        queue, proposal = splitter.sizes()[:2]
        saved: list[float] = []
        window.review_workspace.split_changed.connect(saved.append)
        splitter.moveSplitter(round((queue + proposal) * 0.6), 1)
        qtbot.waitUntil(lambda: bool(saved), timeout=3_000)
        assert saved[-1] == pytest.approx(0.6, abs=0.01)
        with session_factory() as session:
            share = ReviewSplitStateRepository(session).load().queue_share
        assert share == pytest.approx(0.6, abs=0.01)
    finally:
        window.close()


def test_no_saved_position_or_a_bad_one_reads_as_three_to_one(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    with session_factory() as session:
        # Nothing was saved before: the document does not exist.
        assert ReviewSplitStateRepository(session).load() == ReviewSplitState()
        session.add(
            AppSettingModel(
                key=REVIEW_SPLIT_KEY,
                value=json.dumps({"queue_share": 1.5}),
                updated_at=datetime.now(UTC),
            )
        )
        session.commit()
    with session_factory() as session:
        assert ReviewSplitStateRepository(session).load().queue_share is None
    with pytest.raises(ValueError):
        ReviewSplitState(queue_share=0.0)
    window = _window(qtbot, session_factory, 1920)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        assert _share(window) == pytest.approx(DEFAULT_QUEUE_SHARE, abs=0.01)
    finally:
        window.close()


def test_the_queue_toggle_and_the_evidence_keep_the_split(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 1920)
    try:
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        page = window.review_workspace
        page.queue_toggle_button.click()
        _settle(qtbot)
        assert page.queue_panel.isHidden()
        assert page.workspace_splitter.sizes()[1] > 0
        page.queue_toggle_button.click()
        _settle(qtbot)
        assert _share(window) == pytest.approx(DEFAULT_QUEUE_SHARE, abs=0.01)
        # The evidence drawer takes its own width; the queue and the proposal share the rest.
        page.set_evidence_visible(True)
        _settle(qtbot)
        queue, proposal, drawer = page.workspace_splitter.sizes()
        assert drawer > 0
        assert proposal >= PROPOSAL_MIN_WIDTH
        assert queue > proposal
        page.set_evidence_visible(False)
        _settle(qtbot)
        assert _share(window) == pytest.approx(DEFAULT_QUEUE_SHARE, abs=0.01)
    finally:
        window.close()


def test_primary_decisions_fit_one_line_at_the_comfort_width(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = _window(qtbot, session_factory, 1280)
    try:
        application = QApplication.instance()
        assert isinstance(application, QApplication)
        assert register_bundled_fonts().complete
        apply_appearance(application, "midnight", "medium")
        window.navigation.setCurrentRow(Workspace.REVIEW)
        _settle(qtbot)
        page = window.review_workspace
        row = page.decision_layout
        assert isinstance(row, WrappingRowLayout)
        host = row.parentWidget()
        assert host is not None
        buttons = [
            button
            for button in host.findChildren(QPushButton)
            if button.isVisibleTo(host) and button.parentWidget() is host
        ]
        assert buttons
        tops = set()
        for button in buttons:
            geometry = button.geometry()
            # Every button is whole inside the row (none clipped at the right).
            assert geometry.left() >= 0 and geometry.right() <= host.width(), button.text()
            tops.add(geometry.top())
        assert max(tops) - min(tops) < min(button.height() for button in buttons)
    finally:
        window.close()


def test_the_wrapping_row_skips_hidden_items_and_keeps_the_stretch(qtbot: Any) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    row = WrappingRowLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    first, hidden, last = QPushButton("First"), QPushButton("Hidden"), QPushButton("Last")
    row.addWidget(first)
    row.addWidget(hidden)
    row.addStretch(1)
    row.addWidget(last)
    hidden.hide()
    host.resize(600, 60)
    host.show()
    qtbot.waitExposed(host)
    QApplication.processEvents()
    # One line: the stretch pushes the last button to the right end.
    assert first.geometry().top() == last.geometry().top()
    assert last.geometry().right() == host.width() - 1
    # The narrowest the row can be is its widest single button.
    assert row.minimumSize().width() == max(first.sizeHint().width(), last.sizeHint().width())
    host.resize(row.minimumSize().width(), 200)
    QApplication.processEvents()
    assert last.geometry().top() > first.geometry().top()
    assert row.heightForWidth(row.minimumSize().width()) > row.heightForWidth(600)
