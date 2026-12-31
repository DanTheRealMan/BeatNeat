"""0.8.65: Review's layout.

1. "Why this proposal" is part of the top card, opened by a downward caret, folded by default.
2. An Apply's progress shows at the bottom with the amber Apply bar (and in Activity), no longer
   under Why this proposal where it looked like part of that card. The controller sends it to the
   progress line; the status label shows whatever it is given (bus 0153: it no longer guesses
   from a text's shape which texts are progress).
3. The line of keyboard shortcuts at the bottom is gone: each control's tooltip names its key,
   Help (?) lists them grouped by task, and a one-time hint says "Press ? for keyboard shortcuts".
4. The hover card follows the pointer and waits twice as long before it opens.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
from tests.ui.test_v08xh_review_hover_card import _controller
from tests.ui.test_v08xw_review_why_panel import _library, _select

from beatneat.config import UserSettings
from beatneat.db.ui_state_repository import ReviewKeysHintRepository, ReviewWhyStateRepository
from beatneat.ui.help_panel import _key_grid
from beatneat.ui.help_topics import TOPIC_KEYS
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_hover_card import (
    HOVER_DELAY_MS,
    POINTER_GAP,
    PREVIOUS_HOVER_DELAY_MS,
    WINDOW_MARGIN,
    place_card,
)
from beatneat.ui.review_keys import KEY_GROUPS, KEYS_HINT, REVIEW_KEYS, key_text, with_key


def _window(qtbot: Any, factory: Any, **settings: Any) -> MainWindow:
    settings.setdefault("review_start_state", "all")
    window = MainWindow(factory, user_settings=UserSettings(**settings))
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    return window


# -- 1. Why this proposal in the top card ---------------------------------------------------------


def test_why_sits_in_the_top_card_folded_by_default_behind_a_downward_caret(
    qtbot: Any, tmp_path: Path
) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    workspace = window.review_workspace
    panel = workspace.why_panel
    assert panel.parentWidget() is workspace.metadata_proposal
    assert workspace.proposal_content.isAncestorOf(panel)
    layout = workspace.inspector_layout
    header = window.findChild(QWidget, "reviewProposalHeader")
    assert 0 <= layout.indexOf(header) < layout.indexOf(panel)
    # Folded by default; a downward caret opens it and an upward one folds it again.
    assert not panel.is_expanded and panel.body.isHidden()
    assert panel.heading_row.isVisible()
    assert panel._caret.property("actionIconKey") == "caret-down"
    panel.heading_row.click()
    assert panel.is_expanded and panel.body.isVisible()
    assert panel._caret.property("actionIconKey") == "caret-up"
    # It grows the card (which scrolls): no pane height of its own, no fixed height.
    assert panel.maximumHeight() >= 16_777_215 // 2
    assert workspace.proposal_scroll.isAncestorOf(panel)
    panel.heading_row.click()
    assert not panel.is_expanded and panel.body.isHidden()
    window.close()


def test_why_remembers_its_fold(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory, review_why_pane_start="last")
    _select(window, "Afterglow")
    panel = window.review_workspace.why_panel
    assert not panel.is_expanded
    panel.heading_row.click()
    window.review_workspace.flush_split_save()
    window.close()
    with factory() as session:
        assert ReviewWhyStateRepository(session).load().expanded
    again = _window(qtbot, factory, review_why_pane_start="last")
    assert again.review_workspace.why_panel.is_expanded
    again.close()


def test_the_decisions_are_a_card_of_their_own(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    workspace = window.review_workspace
    QApplication.processEvents()
    scroll = workspace.proposal_scroll
    bar = workspace.decision_bar
    assert bar.parentWidget() is workspace.inspector_panel
    # A gap between the Proposal card and the decisions card; the decisions keep all four
    # rounded corners (no longer the foot of a Why card above them).
    assert bar.geometry().top() > scroll.geometry().bottom() + 1
    assert window.findChild(QWidget, "reviewWhyScroll") is None
    window.close()


@pytest.mark.parametrize("expanded", [False, True], ids=["folded", "open"])
def test_tab_goes_from_evidence_to_the_why_heading_then_to_the_release_picker(
    qtbot: Any, tmp_path: Path, expanded: bool
) -> None:
    """Codex's review (bus 0153): Evidence led straight to the release picker, and the Why
    heading between them took 46 Tabs at 1366 x 768. Now Evidence leads to the heading; an open
    Why's own controls follow it, and then the release picker."""

    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    workspace = window.review_workspace
    panel = workspace.why_panel
    if panel.is_expanded != expanded:
        panel.heading_row.click()
    assert panel.is_expanded == expanded
    evidence = workspace.inspector_toggle_button
    picker = window.review_page.review_candidate_combo
    assert evidence.isVisible() and picker.isVisible()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    evidence.setFocus()
    qtbot.waitUntil(evidence.hasFocus)

    qtbot.keyClick(evidence, Qt.Key.Key_Tab)
    assert panel.heading_row.hasFocus(), QApplication.focusWidget()
    visited: list[QWidget] = []
    for _press in range(40):
        current = QApplication.focusWidget()
        assert current is not None
        qtbot.keyClick(current, Qt.Key.Key_Tab)
        focused = QApplication.focusWidget()
        assert focused is not None
        if focused is picker:
            break
        # Between the heading and the picker: only Why's own controls, and only when it is open.
        assert expanded and panel.isAncestorOf(focused), focused.objectName()
        visited.append(focused)
    else:
        raise AssertionError(
            f"the release picker was not reached: {[w.objectName() for w in visited]}"
        )
    assert bool(visited) == expanded
    window.close()


# -- 2. Apply progress at the bottom -------------------------------------------------------------


def test_apply_progress_shows_in_the_apply_bar_not_under_why(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    page = window.review_page
    workspace = window.review_workspace
    status = page.review_action_status
    line = page.review_progress
    # The line is in the Apply changes panel at the bottom, not in the decisions under Why.
    assert workspace.apply_panel.isAncestorOf(line)
    assert not workspace.decision_bar.isAncestorOf(line)
    # A bulk Apply of 20 files starts and reports each file, as the controller's count and step
    # handlers pass them on while its write runs.
    line.start("Applying 20 changes", "Backing up 20 files to the recovery folder…")
    for done in range(1, 13):
        line.set_progress(done, 20)
        line.set_step(f"Backing up and writing Song {done}.mp3…")
    assert "12 of 20" not in " ".join(
        label.text() for label in workspace.decision_bar.findChildren(QLabel)
    )
    # At the bottom, with the amber bar: the count, the time left and the file.
    text = line.text()
    assert text.startswith("Applying 20 changes · 12 of 20 files done · 60% · ")
    assert "left" in text or "Working out the time" in text
    assert "Backing up and writing Song 12.mp3…" in text
    assert line.isVisibleTo(window)
    # The activity strip reads the same line.
    assert line.step_text().startswith("12 of 20 files done")
    # The result shows under the decisions again once the job ends.
    line.finish()
    status.setText("Applied 20 changes.")
    assert status.text() == "Applied 20 changes." and not status.isHidden()
    window.close()


def test_the_status_label_shows_what_it_is_given_while_the_line_is_busy(
    qtbot: Any, tmp_path: Path
) -> None:
    """The label no longer hides a text because of its shape (bus 0153, Codex's review): the
    artwork lookup's "continuing" text ends in an ellipsis and must show during a busy line."""

    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    page = window.review_page
    status = page.review_action_status
    line = page.review_progress
    line.start("Applying 20 changes", "Backing up 20 files to the recovery folder…")
    assert line.busy
    for text in (
        # artwork_lookup_controller: the search ended and Approve & Apply goes on.
        "Artwork search complete - continuing Approve & Apply...",
        "Rechecking the album…",
        "Applying reviewed changes to 20 files: 12 of 20 · Song 12.mp3 · ETA 0:42",
        "Opened 2 of 2 affected files",
    ):
        status.setText(text)
        assert status.text() == text
        assert not status.isHidden()
    line.finish()
    window.close()


# -- 3. Keys: tooltips, Help grouped by task, the one-time hint ----------------------------------


def test_the_shortcut_line_is_gone_and_the_hint_shows_once(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    line = window.job_surface_controller.review_keys_line
    assert line.isVisible() and line.text() == KEYS_HINT
    assert not window.review_workspace.isAncestorOf(line)
    assert all("+".join(key.keys) + " " not in line.text() for key in REVIEW_KEYS)
    with factory() as session:
        assert ReviewKeysHintRepository(session).seen()
    window.navigation.setCurrentRow(Workspace.HOME)
    assert line.isHidden()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert line.isHidden()
    window.close()
    again = _window(qtbot, factory)
    assert again.job_surface_controller.review_keys_line.isHidden()
    again.close()


def test_every_action_names_its_key_in_its_tooltip(qtbot: Any, tmp_path: Path) -> None:
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    page = window.review_page
    workspace = window.review_workspace
    workspace.apply_bar.set_pending(2)
    expected = {
        page.approve_button: "Approve (A)",
        page.reject_button: "Keep as is (K)",
        page.review_skip_button: "Skip (S)",
        page.review_search_box: "Search (/)",
        workspace.inspector_toggle_button: "Evidence (E)",
        workspace.close_evidence_button: "Close the evidence (E)",
        workspace.why_panel.open_evidence_button: "Open the full evidence (E)",
        workspace.apply_bar.apply_button: "Apply (Ctrl+Enter)",
    }
    for control, head in expected.items():
        assert control.toolTip().startswith(head), (control.objectName(), control.toolTip())
    assert page.approve_values_action.toolTip().startswith("Edit proposal values (C)")
    assert with_key("approve", "Approve", "x") == "Approve (A): x"
    assert key_text("keep", "previous") == "" and key_text("previous", "previous") == "K"
    window.close()


def test_help_lists_the_keys_grouped_by_task(qtbot: Any, tmp_path: Path) -> None:
    specs = TOPIC_KEYS["review"]
    assert [spec.keys for spec in specs] == [key.keys for key in REVIEW_KEYS]
    assert [spec.group for spec in specs if spec.group] == [key.group for key in REVIEW_KEYS]
    grid = _key_grid(specs)
    qtbot.addWidget(grid)
    headings = [label.text() for label in grid.findChildren(QLabel, "helpKeyGroup")]
    assert headings == list(KEY_GROUPS)
    actions = [label.text() for label in grid.findChildren(QLabel, "keyHintAction")]
    assert actions == [key.action for key in REVIEW_KEYS]
    # The real Help pop-out (what ? opens) on Review's topic shows the same groups.
    factory = _library(tmp_path)
    window = _window(qtbot, factory)
    window.guidance.show_topic("review")
    panel = window.guidance.help_panel
    panel.ensure_built()
    QApplication.processEvents()
    for link in panel.findChildren(QPushButton, "helpShowAllKeysLink"):
        if not link.isHidden():
            link.click()
    QApplication.processEvents()
    shown = [
        label.text()
        for label in window.guidance.help_panel.findChildren(QLabel, "helpKeyGroup")
        if label.isVisibleTo(window.guidance.help_panel)
    ]
    assert shown == list(KEY_GROUPS)
    window.close()


# -- 4. The hover card ---------------------------------------------------------------------------


def test_the_hover_card_waits_twice_as_long() -> None:
    assert HOVER_DELAY_MS == 2 * PREVIOUS_HOVER_DELAY_MS == 1000


def test_the_card_opens_near_the_pointer_and_stays_on_screen() -> None:
    window = QRect(0, 0, 1366, 768)
    size = QSize(420, 300)
    row = QRect(100, 200, 800, 46)
    near = place_card(size, row, QPoint(300, 220), window)
    assert near == QPoint(300 + POINTER_GAP, row.bottom() + 6)
    # The right edge: to the pointer's left, still beside it.
    right = place_card(size, row, QPoint(1300, 220), window)
    assert right.x() == 1300 - POINTER_GAP - size.width()
    assert right.x() + size.width() <= window.right() - WINDOW_MARGIN + 1
    # The bottom edge: above the row. The left edge: inside the window.
    low = place_card(size, QRect(100, 700, 800, 46), QPoint(10, 720), window)
    assert low.y() == 700 - 6 - size.height()
    assert low.x() >= WINDOW_MARGIN
    # A window narrower than the card: pinned inside its left margin.
    tiny = place_card(size, QRect(0, 10, 300, 30), QPoint(150, 20), QRect(0, 0, 300, 700))
    assert tiny.x() == WINDOW_MARGIN


def _move_to(window: Any, row: int, x: int) -> None:
    viewport = window.table.viewport()
    rect = window.table.visualRect(window.table.model().index(row, 0))
    local = QPointF(x, rect.center().y())
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        local,
        QPointF(viewport.mapToGlobal(local.toPoint())),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(viewport, event)


def test_the_card_follows_the_pointer_along_its_row(qtbot: Any) -> None:
    window, controller, _builds = _controller(qtbot, delay=20)
    window.table.horizontalHeader().setStretchLastSection(True)
    QApplication.processEvents()
    _move_to(window, 3, 40)
    qtbot.waitUntil(lambda: controller.card_visible, timeout=5_000)
    first = controller.card.pos()
    viewport = window.table.viewport()
    pointer = viewport.mapTo(window, QPoint(40, 0))
    assert first.x() == pointer.x() + POINTER_GAP
    _move_to(window, 3, 240)
    assert controller.card_visible
    moved = controller.card.pos()
    assert moved.x() == viewport.mapTo(window, QPoint(240, 0)).x() + POINTER_GAP
    assert moved.y() == first.y()
    # Near the window's right edge it goes to the pointer's left and stays inside.
    edge = viewport.width() - 4
    _move_to(window, 3, edge)
    card = controller.card
    assert card.pos().x() + card.width() <= window.width() - WINDOW_MARGIN + 1
    assert card.pos().x() < viewport.mapTo(window, QPoint(edge, 0)).x()
    window.close()
