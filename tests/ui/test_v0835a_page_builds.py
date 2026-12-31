"""First opens and Help's long parts in pieces (0.8.35, part QA).

On a copy of the production database (146,000 tracks), Analytics' first open held the window
0.16 s, then 0.3-0.75 s: Qt styled and laid out a tab's chart cards at once (each with a hidden
table widget), and painting the first card's loading effect delivered the pending move and
resize events of the whole window. These tests check that the cards come a turn at a time and
take the figures read meanwhile, that a card's table is built when it is first shown, Settings'
Advanced buttons a form per turn, the Albums choices saved off the GUI thread, the loading veil
against the effect's pixels and the pending events delivered ahead.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget
from tests.temporary_inventory import temporary_inventory

from beatneat.application.library_analytics import (
    TABS,
    AnalyticsResult,
    FilterOptions,
    compute_tab,
)
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.ui.analytics_workspace import AnalyticsWorkspace
from beatneat.ui.charts import TABLE_ROW_HEIGHT_PROPERTY, ChartCard


class EventCounter(QObject):
    def __init__(self, kind: QEvent.Type) -> None:
        super().__init__()
        self.kind = kind
        self.count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == self.kind:
            self.count += 1
        return False


def _empty_read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
    return AnalyticsResult(
        metrics=(), filters=filters, read_at=datetime.now(UTC), elapsed_milliseconds=0
    )


def _options() -> FilterOptions:
    return FilterOptions(folders=(), genres=(), year_range=None)


def test_analytics_builds_a_tabs_cards_a_turn_at_a_time(qtbot: Any) -> None:
    workspace = AnalyticsWorkspace(_empty_read, _options, background=lambda: False)
    qtbot.addWidget(workspace)
    page = workspace.page(TABS[0].tab)
    metrics = TABS[0].metrics
    page.build(metrics, lambda _drill, _title: None, lambda _name, _kind: None, progressive=True)
    charts = [metric for metric in metrics if metric not in page.stat_rows]
    assert charts and not page.cards and not page.complete_built
    page.set_loading(True)
    turns = 0
    while not page.complete_built and turns < 100:
        QApplication.processEvents()
        turns += 1
    assert page.complete_built and set(page.cards) == set(charts)
    # A card built after the read began shows it is loading, as the cards built before.
    assert all(card.loading() for card in page.cards.values())
    # Not progressive (tests, embedders): every card at once, as before.
    other = workspace.page(TABS[1].tab)
    other.build(TABS[1].metrics, lambda _d, _t: None, lambda _n, _k: None)
    assert other.complete_built


def test_a_card_built_after_the_figures_arrived_takes_them(qtbot: Any) -> None:
    tab = TABS[0]
    with temporary_inventory() as (_, factory):
        result = compute_tab(factory, tab.tab, AnalyticsFilters())
    workspace = AnalyticsWorkspace(_empty_read, _options, background=lambda: False)
    qtbot.addWidget(workspace)
    page = workspace.page(tab.tab)
    page.build(tab.metrics, lambda _d, _t: None, lambda _n, _k: None, progressive=True)
    page.show_result(result)  # before any card is built
    page.complete()
    for item in result.metrics:
        if item.metric in page.cards:
            assert page.cards[item.metric].result == item


def test_a_cards_table_is_built_when_first_shown_with_the_windows_row_height(
    qtbot: Any,
) -> None:
    window = QMainWindow()
    qtbot.addWidget(window)
    window.setProperty(TABLE_ROW_HEIGHT_PROPERTY, 37)
    card = ChartCard("tracks_by_format", "Formats")
    window.setCentralWidget(card)
    assert card._table is None and not card.showing_table()
    card.show_table(False)
    assert card._table is None  # hiding a table never built builds nothing
    card.table_button.click()
    assert card.showing_table()
    assert card.table.verticalHeader().defaultSectionSize() == 37


@pytest.mark.parametrize("seconds", [0.0, 60.0])
def test_settings_adds_a_groups_advanced_info_buttons_a_form_per_turn(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    with temporary_inventory() as (_, factory):
        window = MainWindow(factory)
        try:
            qtbot.addWidget(window)
            window.show()
            workspace = window.settings_workspace
            workspace.progressive_info = True  # as in the desktop application
            monkeypatch.setattr(workspace, "INFO_TURN_SECONDS", seconds)
            # Hold the Advanced forms' turns until the first open is checked: the shown group's
            # deferred fit can make that open long enough for a queued turn to run in the same
            # event-loop pass as the show timer.
            workspace._info_timer.blockSignals(True)
            with qtbot.waitSignal(workspace._show_timer.timeout):
                window.navigation_controller.go_to_workspace(Workspace.SETTINGS)
            index = workspace.group_stack.currentIndex()
            group = workspace._groups[index]
            first = set(workspace._info_buttons.get(index, ()))
            done = workspace._info_done[index]
            # The essentials' buttons at once, as many as the turn has time for (0.9.10: a form
            # can go on in the next turn); the Advanced forms' not yet.
            shown = [form for form in group.forms if id(form) in done]
            assert len(shown) == (len(group.forms) if seconds else 0)
            assert group.advanced_forms and not any(
                id(form) in done for form in group.advanced_forms
            )
            assert workspace._info_waiting == [index]
            workspace._info_timer.blockSignals(False)
            workspace._info_timer.start()
            turns = 0
            while workspace._info_waiting and turns < 200:
                QApplication.processEvents()
                turns += 1
            assert not workspace._info_waiting and turns >= 1
            assert all(id(form) in done for form in (*group.forms, *group.advanced_forms))
            assert first < set(workspace._info_buttons[index])
            # Everything at once when asked (tests, the tour), as before.
            assert workspace.install_info_buttons() == workspace.setting_info_buttons
        finally:
            window.close()


def test_the_albums_views_choices_are_saved_off_the_gui_thread(qtbot: Any) -> None:
    import threading

    from beatneat.ui import albums_controller

    with temporary_inventory() as (_, factory):
        threads: list[str] = []
        original = albums_controller._save_albums_state

        def save(target: Any, state: Any) -> None:
            threads.append(threading.current_thread().name)
            original(target, state)

        window = None
        albums_controller._save_albums_state = save
        try:
            from beatneat.ui.main_window import MainWindow

            window = MainWindow(factory)
            qtbot.addWidget(window)
            controller = window.albums_controller
            controller.host = albums_controller.replace(
                controller.host, save_in_background=lambda: True
            )
            controller.remember_view("albums" if controller.state.view != "albums" else "tracks")
            qtbot.waitUntil(lambda: bool(threads), timeout=10_000)
            assert threads[0].startswith("albums-state")
            albums_controller._state_saver().submit(lambda: None).result(timeout=10)
            assert controller._load_state().view == controller.state.view
        finally:
            albums_controller._save_albums_state = original
            if window is not None:
                window.close()


def _formats() -> Any:
    from beatneat.application.library_analytics import MetricResult, MetricRow, MetricSeries

    return MetricResult(
        metric="tracks_by_format",
        title="Files by format",
        form="bars",
        unit="tracks",
        source="library",
        filtered=True,
        series=(MetricSeries("value", "Tracks"),),
        rows=(MetricRow("mp3", "MP3", (120.0,)), MetricRow("flac", "FLAC", (30.0,))),
        total=150.0,
    )


def test_a_reloading_card_is_veiled_as_the_opacity_effect_drew_it(qtbot: Any) -> None:
    """A reloading figure keeps its render at 45 % opacity without a graphics effect: drawing an
    effect rendered the card after Qt delivered every pending move and resize event of the whole
    window (0.3-0.75 s in the first open of Analytics on the production copy)."""

    from PySide6.QtWidgets import QGraphicsOpacityEffect

    from beatneat.ui.charts import LoadingVeil, StatRow
    from beatneat.ui.theme import stylesheet_for_theme

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    application.setStyleSheet(stylesheet_for_theme("light"))  # restored by the conftest
    window = QMainWindow()
    qtbot.addWidget(window)
    card = ChartCard("tracks_by_format", "Formats")
    window.setCentralWidget(card)
    window.resize(520, 360)
    window.show()
    qtbot.waitExposed(window)
    card.set_result(_formats())
    QApplication.processEvents()
    # What the effect drew: the card's chart at 45 % over the card's surface.
    effect = QGraphicsOpacityEffect(card.stack)
    effect.setOpacity(0.45)
    card.stack.setGraphicsEffect(effect)
    QApplication.processEvents()
    dimmed = card.grab().toImage()
    card.stack.setGraphicsEffect(None)  # type: ignore[arg-type]
    QApplication.processEvents()
    card.set_loading(True)
    QApplication.processEvents()
    assert card.loading() and card.stack.graphicsEffect() is None
    veil = card.stack.findChild(LoadingVeil)
    assert veil is not None and veil.isVisible() and veil.geometry() == card.stack.rect()
    veiled = card.grab().toImage()
    assert veiled.size() == dimmed.size()
    worst = 0
    for y in range(veiled.height()):
        for x in range(veiled.width()):
            one, two = veiled.pixelColor(x, y), dimmed.pixelColor(x, y)
            worst = max(
                worst,
                abs(one.red() - two.red()),
                abs(one.green() - two.green()),
                abs(one.blue() - two.blue()),
            )
    assert worst <= 2, worst  # rounding of 0.55 alpha against 0.45 opacity
    card.set_result(_formats())
    assert not card.loading() and not veil.isVisible()
    # A stat row too (the page's background is behind it).
    row = StatRow("library_totals")
    qtbot.addWidget(row)
    row.set_loading(True)
    assert row.loading() and row.graphicsEffect() is None
    assert row.findChild(LoadingVeil) is not None


def test_pending_geometry_delivers_a_hidden_pages_events_a_turn_at_a_time(qtbot: Any) -> None:
    """A hidden page laid out keeps its widgets' move and resize events pending; Qt delivered
    the whole window's at once before it rendered any shown widget (a toast's shadow, a loading
    effect). ``PendingGeometry`` delivers them ahead, a turn at a time, each widget before its
    children, and a render then finds nothing pending."""

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel, QStackedWidget, QVBoxLayout

    from beatneat.ui import pending_geometry as module

    window = QWidget()
    qtbot.addWidget(window)
    stack = QStackedWidget(window)
    QVBoxLayout(window).addWidget(stack)
    shown = QLabel("shown", stack)
    stack.addWidget(shown)
    hidden = QWidget(stack)
    stack.addWidget(hidden)
    hidden_layout = QVBoxLayout(hidden)
    labels = [QLabel(f"label {number}", hidden) for number in range(40)]
    for label in labels:
        hidden_layout.addWidget(label)
    window.resize(400, 300)
    window.show()
    qtbot.waitExposed(window)
    pending = Qt.WidgetAttribute.WA_PendingResizeEvent
    resized = EventCounter(QEvent.Type.Resize)
    for label in labels:
        label.installEventFilter(resized)
    hidden.resize(380, 900)
    hidden_layout.activate()  # laid out while hidden: its labels' events are pending
    assert all(label.testAttribute(pending) for label in labels) and resized.count == 0
    shown.grab()  # what Qt does before it renders a shown widget: the whole window's at once
    assert resized.count == len(labels)
    for label in labels:
        label.removeEventFilter(resized)
    resized = EventCounter(QEvent.Type.Resize)
    hidden.resize(360, 1000)
    hidden_layout.invalidate()
    hidden_layout.activate()
    assert all(label.testAttribute(pending) for label in labels)
    order: list[QWidget] = []

    class Order(QObject):
        def eventFilter(self, watched: QObject, event: QEvent) -> bool:
            if event.type() == QEvent.Type.Resize and isinstance(watched, QWidget):
                order.append(watched)
            return False

    ordering = Order()
    for widget in (hidden, *labels):
        widget.installEventFilter(resized)
        widget.installEventFilter(ordering)
    original = module.TURN_SECONDS
    module.TURN_SECONDS = 0.0  # one widget per turn
    try:
        settler = module.pending_geometry(window)
        assert module.pending_geometry(window) is settler
        settler.start()
        assert settler.active and resized.count == 0  # nothing in the call itself
        qtbot.waitUntil(lambda: not settler.active, timeout=10_000)
    finally:
        module.TURN_SECONDS = original
    assert settler.turns > len(labels)
    assert resized.count == len(labels) + 1 and order[0] is hidden
    assert not any(label.testAttribute(pending) for label in labels)
    shown.grab()  # a render: nothing left to deliver
    assert resized.count == len(labels) + 1
