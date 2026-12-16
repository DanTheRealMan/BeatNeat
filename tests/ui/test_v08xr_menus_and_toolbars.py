"""0.8.21: the More buttons match their neighbours, and every menu highlights its item.

* R1: Library's **More** (0.8.3) was a tool button the theme did not style: 25 px tall beside
  38 px buttons. Every More of a workspace toolbar is now a push button with a menu, so it has
  the push buttons' height, padding, font and width rule; the split half of Approve is as tall as
  Approve.
* R2: the theme styled no menu at all, so on Windows 11 the item under the mouse was a faint tint
  that did not show on Midnight. ``QMenu::item:selected`` (the item under the mouse and the item
  reached by keyboard) is now the accent fill with its ink, in every theme, with AA contrast.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QAction, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QWidget,
)
from tests.albums_fixtures import seed_tracks
from tests.unit.test_theme_contrast import contrast

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.action_overflow import ActionOverflowBar
from beatneat.ui.appearance import window_restyler
from beatneat.ui.library_workspace import SelectionActionBar
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import THEME_CHOICES, THEME_TOKENS, stylesheet_for_theme
from beatneat.ui.theme_restyle import WindowRestyler, keyed_stylesheet, mark_keys

_THEMES = tuple(theme for theme in THEME_CHOICES if theme != "system")


def _rule(sheet: str, selector: str) -> dict[str, str]:
    """The declarations of the first rule whose selector list is exactly ``selector``."""

    pattern = re.compile(r"(?ms)^\s*" + re.escape(selector) + r"\s*\{(.*?)\}")
    match = pattern.search(sheet)
    assert match is not None, selector
    declarations: dict[str, str] = {}
    for line in match.group(1).split(";"):
        if ":" in line:
            name, value = line.split(":", 1)
            declarations[name.strip()] = value.strip()
    return declarations


# -- R2: menus -----------------------------------------------------------------------------------


@pytest.mark.parametrize("theme", _THEMES)
def test_every_theme_highlights_the_menu_item_with_aa_contrast(theme: str) -> None:
    assert set(_THEMES) == set(THEME_TOKENS)
    sheet = stylesheet_for_theme(theme)
    menu = _rule(sheet, "QMenu")
    selected = _rule(sheet, "QMenu::item:selected")
    item = _rule(sheet, "QMenu::item")
    assert selected["background"] != menu["background"]
    assert selected["background"] != item["background"]
    # The fill stands out from the menu (non-text contrast) and its words read on it.
    assert contrast(selected["background"], menu["background"]) >= 3.0
    assert contrast(selected["color"], selected["background"]) >= 4.5
    assert contrast(item["color"], menu["background"]) >= 4.5
    # A disabled item under the mouse is marked too, without looking runnable.
    disabled_selected = _rule(sheet, "QMenu::item:disabled:selected")
    assert disabled_selected["background"] not in {menu["background"], selected["background"]}
    assert contrast(disabled_selected["color"], disabled_selected["background"]) >= 4.5
    assert "QMenu::separator" in sheet
    # Combo box lists highlight their item the same way.
    combo = _rule(sheet, "QComboBox QAbstractItemView")
    assert combo["selection-background-color"] == selected["background"]


@pytest.mark.parametrize("theme", _THEMES)
def test_hovering_or_arrowing_to_an_item_makes_it_the_active_item(qtbot: Any, theme: str) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(stylesheet_for_theme(theme))
    menu = QMenu(host)
    first = menu.addAction("Play")
    menu.addSeparator()
    second = menu.addAction("Copy the path")
    menu.popup(QPoint(40, 40))
    qtbot.waitUntil(menu.isVisible, timeout=5_000)

    def hover(action: QAction) -> None:
        # A menu takes the pointer only once it has moved since the menu opened (several
        # motions): the pointer moves across the item, as a hand does.
        centre = menu.actionGeometry(action).center()
        for step in range(8):
            local = QPointF(centre + QPoint(step - 4, 0))
            event = QMouseEvent(
                QEvent.Type.MouseMove,
                local,
                QPointF(menu.mapToGlobal(local.toPoint())),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(menu, event)

    hover(second)
    qtbot.waitUntil(lambda: menu.activeAction() is second, timeout=5_000)
    hover(first)
    qtbot.waitUntil(lambda: menu.activeAction() is first, timeout=5_000)
    QTest.keyClick(menu, Qt.Key.Key_Down)
    assert menu.activeAction() is second
    menu.close()


# -- R1: the More buttons ---------------------------------------------------------------------


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def _shown_buttons(row: QWidget) -> list[QAbstractButton]:
    return [
        button
        for button in row.findChildren(QAbstractButton)
        if button.isVisibleTo(row) and button.isVisible() and button.width() > 0
    ]


def _assert_one_height(row: QWidget, *, label: str) -> None:
    buttons = _shown_buttons(row)
    assert len(buttons) >= 2, label
    heights = {button.objectName(): button.height() for button in buttons}
    assert len(set(heights.values())) == 1, (label, heights)


def _settle_toolbar(qtbot: Any, window: QWidget) -> None:
    """Finish queued style changes and the overflow bar's zero-delay layout before measuring."""

    QApplication.sendPostedEvents(None, QEvent.Type.PolishRequest)
    restyler = window.findChild(WindowRestyler)
    if restyler is not None and restyler.active:
        restyler.finish_now()
    QApplication.processEvents()
    bars = [bar for bar in window.findChildren(ActionOverflowBar) if bar.isVisible()]

    def laid_out() -> bool:
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        pending = window.findChild(WindowRestyler)
        if pending is not None and pending.active:
            return False
        return all(not bar._relayout_timer.isActive() for bar in bars)

    qtbot.waitUntil(laid_out)


def _assert_push_button_rule(more: QAbstractButton) -> None:
    """The More button is sized as a push button with its words and icon (never squeezed)."""

    assert isinstance(more, QPushButton), more.objectName()
    assert more.property("menuButton") is True
    assert more.menu() is not None
    twin = QPushButton(more.text(), more.parentWidget())
    twin.setIcon(more.icon())
    twin.setIconSize(more.iconSize())
    twin.ensurePolished()
    assert more.sizeHint() == twin.sizeHint(), more.objectName()
    if more.isVisible():
        assert more.width() >= more.sizeHint().width(), more.objectName()
    twin.deleteLater()


def test_more_is_measured_after_a_pending_text_size_change(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A new button picks up Large immediately. The existing toolbar keeps Medium until
    # its turn. Set the keys on this widget only, leaving the application's style alone.
    host = QWidget()
    qtbot.addWidget(host)
    bar = SelectionActionBar(
        object_name="librarySelectionActions", accessible_name="Selected tracks", parent=host
    )
    QHBoxLayout(host).addWidget(bar)
    more = bar.more_button
    target = ("light", "large")
    mark_keys(more, ("light", "medium"), target)
    host.setStyleSheet(keyed_stylesheet(*target))
    host.show()
    before = more.font().pointSizeF()
    mark_keys(more, target, target)
    restyler = window_restyler(host)
    monkeypatch.setattr(restyler, "TURN_SECONDS", 0)
    restyler.start()
    assert restyler.active and more.font().pointSizeF() == before
    _settle_toolbar(qtbot, host)
    _assert_push_button_rule(more)
    assert more.font().pointSizeF() > before


@pytest.mark.parametrize(("theme", "size"), [("midnight", "medium"), ("light", "large")])
def test_every_toolbar_row_has_one_button_height_and_more_follows_the_push_button_rule(
    qtbot: Any, session_factory: SessionFactory, tmp_path: Path, theme: str, size: str
) -> None:
    seed_tracks(session_factory, tmp_path / "Music")
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.setStyleSheet(stylesheet_for_theme(theme, size))
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_page.inventory_table.selectRow(0)
    _settle_toolbar(qtbot, window)

    library = window.library_workspace
    _assert_one_height(library.selection_bar, label="Library's selection bar")
    _assert_push_button_rule(library.selection_actions.more_button)

    library.albums_view_button.click()
    qtbot.waitUntil(lambda: window.albums_controller.index is not None, timeout=20_000)
    albums = window.albums_view
    albums.grid.selectAll()
    albums.details_toggle.setChecked(True)
    _settle_toolbar(qtbot, window)
    _assert_one_height(albums.selection_bar, label="the Albums selection bar")
    _assert_push_button_rule(albums.selection_actions.more_button)
    details = albums.details
    for button in (details.choose_cover_button, details.research_button):
        assert button.height() == details.more_button.height(), button.objectName()
    _assert_push_button_rule(details.more_button)
    library.tracks_view_button.click()

    window.navigation.setCurrentRow(Workspace.REVIEW)
    _settle_toolbar(qtbot, window)
    review = window.review_page
    decision_buttons = [
        review.approve_button,
        review.approve_menu_button,
        review.reject_button,
        review.review_skip_button,
        review.group_tools_button,
    ]
    assert len({button.height() for button in decision_buttons}) == 1, [
        (button.objectName(), button.height()) for button in decision_buttons
    ]
    _assert_push_button_rule(review.group_tools_button)

    window.navigation.setCurrentRow(Workspace.DUPLICATES)
    _settle_toolbar(qtbot, window)
    duplicates = window.duplicates_workspace
    assert duplicates.more_button.height() == duplicates.compare_again_button.sizeHint().height()
    _assert_push_button_rule(duplicates.more_button)
    comparison = duplicates.comparison
    assert (
        comparison.keep_other_button.sizeHint().height()
        == comparison.byte_check_button.sizeHint().height()
        == comparison.remove_button.sizeHint().height()
    )
    _assert_push_button_rule(comparison.keep_other_button)
    window.close()
