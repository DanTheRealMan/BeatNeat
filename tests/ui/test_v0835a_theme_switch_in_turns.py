"""The theme and Text size switch in turns (0.8.35, part QA).

On the production-size copy (about 7,500 widgets) a theme switch held the window 1.5-1.6 s and a
Text size switch 3.3-3.5 s: Qt restyles every widget at once when the application style sheet
changes. The window built by ``build_main_window`` now keeps one keyed sheet for its whole life;
a switch changes the widgets' keys and restyles the window a few widgets per event-loop turn,
the shown ones first (``ui/theme_restyle.py``). These tests check that the switch is split, that
the shown part goes first, that the settled look is exactly the token sheet's (palettes, fonts,
pixels), and that a badge keeps its padding through a switch.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from tests.temporary_inventory import temporary_inventory
from tests.ui.home_clock import freeze_home_clock, local_moment

from beatneat.application import home_status
from beatneat.config import UserSettings
from beatneat.ui import home_running
from beatneat.ui.app import build_main_window
from beatneat.ui.appearance import (
    WindowsThemeFollower,
    apply_window_appearance,
    install_window_appearance,
    keyed_window_stylesheet,
    set_application_style_sheet,
    window_restyler,
)
from beatneat.ui.design_system import StateBadge
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.theme_restyle import (
    KEYED_MARKER,
    WindowRestyler,
    key_style,
    keyed_selector,
    keyed_stylesheet,
    parse_rules,
)


class EventCounter(QObject):
    def __init__(self, kind: QEvent.Type) -> None:
        super().__init__()
        self.kind = kind
        self.count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == self.kind:
            self.count += 1
        return False


@pytest.fixture
def application() -> Iterator[QApplication]:
    instance = QApplication.instance()
    assert isinstance(instance, QApplication)
    yield instance
    style = key_style(instance)
    if style is not None:
        style.keys = style.base_keys


def _page(name: str, rows: int) -> QWidget:
    page = QWidget()
    page.setObjectName(name)
    layout = QVBoxLayout(page)
    for row in range(rows):
        label = QLabel(f"{name} row {row}")
        label.setObjectName("documentationParagraph" if row % 2 else "settingsHint")
        layout.addWidget(label)
        if row % 10 == 0:
            combo = QComboBox()
            combo.addItems(["One", "Two"])
            layout.addWidget(combo)
            layout.addWidget(QPushButton(f"Button {row}"))
    return page


def _window(qtbot: Any) -> tuple[QMainWindow, QStackedWidget]:
    window = QMainWindow()
    qtbot.addWidget(window)
    stack = QStackedWidget()
    stack.setObjectName("workspaceStack")
    window.setCentralWidget(stack)
    window.workspace_stack = stack  # type: ignore[attr-defined]
    for index in range(3):
        stack.addWidget(_page(f"page{index}", 120))
    return window, stack


def _signature(widget: QWidget) -> tuple[object, ...]:
    palette = widget.palette()
    return (
        palette.color(QPalette.ColorRole.Window).name(),
        palette.color(QPalette.ColorRole.WindowText).name(),
        palette.color(QPalette.ColorRole.Button).name(),
        palette.color(QPalette.ColorRole.ButtonText).name(),
        widget.font().pointSizeF(),
        widget.font().family(),
    )


def _signatures(root: QWidget) -> list[tuple[object, ...]]:
    return [_signature(root)] + [_signature(widget) for widget in root.findChildren(QWidget)]


def _settle(application: QApplication, restyler: Any = None) -> None:
    for _ in range(2000):
        if restyler is None or not restyler.active:
            break
        application.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    application.processEvents()


# -- the keyed sheet ---------------------------------------------------------------------------


def test_a_key_goes_on_the_last_part_of_a_selector_before_its_states() -> None:
    key = '[mp3Theme="light"]'
    assert keyed_selector("QLabel", key) == 'QLabel[mp3Theme="light"]'
    assert keyed_selector("QPushButton:hover", key) == 'QPushButton[mp3Theme="light"]:hover'
    assert (
        keyed_selector("QComboBox::drop-down:hover", key)
        == 'QComboBox[mp3Theme="light"]::drop-down:hover'
    )
    assert (
        keyed_selector("QFrame#a QLabel#b:!enabled", key)
        == 'QFrame#a QLabel#b[mp3Theme="light"]:!enabled'
    )
    assert (
        keyed_selector('QFrame > QPushButton[kind="a:b"]:pressed', key)
        == 'QFrame > QPushButton[kind="a:b"][mp3Theme="light"]:pressed'
    )
    assert keyed_selector("*", key) == '*[mp3Theme="light"]'


def test_the_keyed_sheet_keeps_the_token_sheets_rule_indexes() -> None:
    token = stylesheet_for_theme("midnight", "medium")
    sheet = keyed_stylesheet("midnight", "medium")
    assert sheet.startswith(token)
    _plain, _marker, keyed = sheet.partition(KEYED_MARKER)
    rules = len(parse_rules(token))
    # One copy of the other theme and a block per other Text size, each as many rules long as
    # the token sheet (a rule a copy does not need is a spacer), so Qt weighs the rules of a
    # copy against each other exactly as in the token sheet.
    assert len(parse_rules(keyed)) == rules * (1 + 4)
    assert 'QLabel[mp3Theme="light"]' in keyed and '[mp3Theme="midnight"]' not in keyed
    assert '[mp3Text="large"]' in keyed and '[mp3Text="medium"]' not in keyed


# -- the switch --------------------------------------------------------------------------------


def test_a_switch_restyles_the_window_in_turns_the_shown_page_first(
    qtbot: Any, application: QApplication
) -> None:
    install_window_appearance(application, "midnight", "medium")
    window, stack = _window(qtbot)
    set_application_style_sheet(application, keyed_window_stylesheet("midnight", "medium"))
    window.resize(800, 600)
    window.show()
    application.processEvents()
    shown, hidden = stack.widget(0), stack.widget(2)
    shown_label = shown.findChild(QLabel)
    hidden_label = hidden.findChild(QLabel)
    assert shown_label is not None and hidden_label is not None
    before = _signature(hidden_label)
    counter = EventCounter(QEvent.Type.StyleChange)
    hidden_label.installEventFilter(counter)

    apply_window_appearance(window, "light", "medium")

    restyler = window_restyler(window)
    # Before: the whole application restyled within the call (every widget told at once).
    assert restyler.active
    assert counter.count == 0 and _signature(hidden_label) == before
    # The window's painting is held while the shown widgets are restyled, then let go.
    assert not window.updatesEnabled()
    turns = 0
    while restyler.showing and turns < 500:
        application.processEvents()
        turns += 1
    assert window.updatesEnabled()
    assert _signature(shown_label) != before  # the shown page has the new theme
    assert _signature(hidden_label) == before  # the hidden page follows later
    _settle(application, restyler)
    assert not restyler.active and restyler.turns > 1
    assert counter.count >= 1 and _signature(hidden_label) != before

    # Settled: exactly what the Daylight token sheet gives a window started in Daylight.
    switched = _signatures(window)
    reference, _stack = _window(qtbot)
    set_application_style_sheet(application, stylesheet_for_theme("light", "medium"))
    reference.resize(800, 600)
    reference.show()
    application.processEvents()
    assert _signatures(reference) == switched


def test_a_page_shown_during_a_switch_is_restyled_next(
    qtbot: Any, application: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(WindowRestyler, "TURN_SECONDS", 0.0)  # a widget per turn
    install_window_appearance(application, "midnight", "medium")
    window, stack = _window(qtbot)
    set_application_style_sheet(application, keyed_window_stylesheet("midnight", "medium"))
    window.resize(800, 600)
    window.show()
    application.processEvents()
    apply_window_appearance(window, "light", "medium")
    restyler = window_restyler(window)
    while restyler.showing:
        application.processEvents()
    late = stack.widget(2)
    early = stack.widget(1)
    stale = _signature(early.findChildren(QLabel)[-1])
    stack.setCurrentIndex(2)
    while restyler.showing:
        application.processEvents()
    # The page shown went before the hidden page that came first.
    assert _signature(late.findChildren(QLabel)[-1]) != stale
    assert _signature(early.findChildren(QLabel)[-1]) == stale
    _settle(application, restyler)
    assert _signature(early.findChildren(QLabel)[-1]) != stale


def test_a_text_size_switch_gives_the_token_sheets_sizes(
    qtbot: Any, application: QApplication
) -> None:
    install_window_appearance(application, "light", "medium")
    window, _stack = _window(qtbot)
    set_application_style_sheet(application, keyed_window_stylesheet("light", "medium"))
    window.show()
    application.processEvents()
    apply_window_appearance(window, "midnight", "large")
    _settle(application, window_restyler(window))
    switched = _signatures(window)
    # Back to the starting keys: the token sheet's first part again.
    apply_window_appearance(window, "light", "medium")
    _settle(application, window_restyler(window))
    started = _signatures(window)

    reference, _stack = _window(qtbot)
    set_application_style_sheet(application, stylesheet_for_theme("midnight", "large"))
    reference.show()
    application.processEvents()
    assert _signatures(reference) == switched
    set_application_style_sheet(application, stylesheet_for_theme("light", "medium"))
    application.processEvents()
    assert _signatures(reference) == started


def test_unchanged_keys_and_a_window_without_the_keyed_sheet(
    qtbot: Any, application: QApplication
) -> None:
    # A window without the keyed sheet (tests, before build_main_window): the whole sheet.
    window, _stack = _window(qtbot)
    set_application_style_sheet(application, stylesheet_for_theme("midnight"))
    window.show()
    application.processEvents()
    assert apply_window_appearance(window, "light", "medium") == "light"
    assert application.styleSheet() == stylesheet_for_theme("light", "medium")
    # The keyed sheet: the same keys change nothing.
    install_window_appearance(application, "light", "medium")
    set_application_style_sheet(application, keyed_window_stylesheet("light", "medium"))
    apply_window_appearance(window, "light", "medium")
    assert not window_restyler(window).active
    with pytest.raises(ValueError):
        apply_window_appearance(window, "light", "huge")


def test_follow_windows_applies_through_the_window(qtbot: Any) -> None:
    applied: list[tuple[str, str]] = []
    follower = WindowsThemeFollower(
        lambda: ("system", "medium"), apply=lambda theme, size: applied.append((theme, size))
    )
    follower._shown = "light" if follower.shown_theme == "midnight" else "midnight"
    assert follower.follow() is True
    assert applied == [("system", "medium")]


def test_a_badge_keeps_its_padding_through_a_switch(qtbot: Any, application: QApplication) -> None:
    set_application_style_sheet(application, stylesheet_for_theme("midnight"))
    badge = StateBadge("not_started")
    qtbot.addWidget(badge)
    badge.show()
    application.processEvents()
    fresh = badge.contentsMargins().left()
    box = badge.contentsMargins().right()  # the style sheet's padding and border
    assert box > 0 and fresh >= box + badge.glyph_size()
    # A switch re-polishes the badge and tells it its style changed. Before 0.8.35 the badge
    # then set its whole left margin to its glyph's room: the padding went and the glyph was
    # painted over the badge's border.
    badge.style().polish(badge)
    QCoreApplication.sendEvent(badge, QEvent(QEvent.Type.StyleChange))
    assert badge.contentsMargins().left() == fresh
    set_application_style_sheet(application, stylesheet_for_theme("light"))
    assert badge.contentsMargins().left() == fresh
    set_application_style_sheet(application, stylesheet_for_theme("light", "large"))
    assert badge.contentsMargins().left() >= fresh


# -- the real window ---------------------------------------------------------------------------


@contextmanager
def _main_window(qtbot: Any, settings: UserSettings, *, keyed: bool) -> Iterator[MainWindow]:
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    with temporary_inventory() as (_, factory):
        if keyed:
            window = build_main_window(application, settings, lambda: MainWindow(factory))
        else:
            window = MainWindow(factory)
        try:
            if not keyed:
                set_application_style_sheet(
                    application, stylesheet_for_theme(settings.theme, settings.font_size)
                )
            qtbot.addWidget(window)
            window.resize(1366, 768)
            window.show()
            QCoreApplication.processEvents()
            window.lazy_pages.build_all()
            QCoreApplication.processEvents()
            yield window
        finally:
            window.close()


def _grab(window: MainWindow, workspace: Workspace) -> Any:
    window.navigation_controller.go_to_workspace(workspace)
    for _ in range(10):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        QCoreApplication.processEvents()
    return window.grab().toImage()


def test_the_window_switched_looks_like_the_window_started_in_that_theme(
    qtbot: Any, application: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One moment for both windows: a new library's Home starts with Running and next, which
    # says how long ago it checked and when the next check is due.
    freeze_home_clock(monkeypatch, local_moment(2026, 11, 4))
    monkeypatch.setattr(home_status, "datetime", home_running.datetime)
    # As the application does: a page measured before the style sheet reached its children
    # (Settings' left column) takes the bundled fonts' measures either way.
    register_bundled_fonts()
    pages = (Workspace.HOME, Workspace.TOOLS, Workspace.SETTINGS)
    with _main_window(
        qtbot, UserSettings(theme="midnight", font_size="medium"), keyed=True
    ) as window:
        apply_window_appearance(window, "light", "medium")
        restyler = window_restyler(window)
        _settle(application, restyler)
        assert restyler.longest_turn < 1.0  # each turn about TURN_SECONDS (lenient for CI)
        switched = {page: _grab(window, page) for page in pages}
    with _main_window(
        qtbot, UserSettings(theme="light", font_size="medium"), keyed=False
    ) as reference:
        for page in pages:
            image = _grab(reference, page)
            if image != switched[page]:
                image.save(str(tmp_path / f"qa-ref-{page.name}.png"))
                switched[page].save(str(tmp_path / f"qa-switched-{page.name}.png"))
            assert image == switched[page], page
