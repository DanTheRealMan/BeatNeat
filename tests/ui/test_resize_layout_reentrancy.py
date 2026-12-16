"""Responsive cards settle after the native resize pass, at every breakpoint."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QFont
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QLayout, QSizePolicy, QStyle, QVBoxLayout, QWidget

from beatneat.application.activity_feed import ActivityEntry
from beatneat.ui.home_activity import NARROW_ROW, HomeActivityRow
from beatneat.ui.home_configuration_panel import NARROW_WIDTH, ConfigurationPanel
from beatneat.ui.home_dashboard import StatusRow
from beatneat.ui.home_decisions import DecisionsPanel
from beatneat.ui.home_health import WRAP_BELOW, HomeHealthPanel
from beatneat.ui.home_quality import QualityIcon
from beatneat.ui.home_running import DENSE_BELOW, LANES_FROM, JobView, RunningPanel
from beatneat.ui.home_workspace import HomeWorkspace


def _activity() -> HomeActivityRow:
    now = datetime(2026, 11, 27, tzinfo=UTC)
    entry = ActivityEntry(
        "test", "plex", ("plex",), "Plex synced", "The album was refreshed", now, now
    )
    return HomeActivityRow(
        entry,
        first=True,
        can_undo=True,
        undo_enabled=True,
        undo_reason="",
        on_undo=lambda _entry: None,
        on_view=lambda _entry: None,
    )


def _configuration() -> ConfigurationPanel:
    panel = ConfigurationPanel()
    panel.set_rows((StatusRow("Database", "Ready", "Ready", "ok"),))
    return panel


def _health() -> HomeHealthPanel:
    panel = HomeHealthPanel(show_meters=False)
    panel.set_paths_line("2 files have paths too long to write", checked=True)
    return panel


def _running() -> RunningPanel:
    panel = RunningPanel()
    panel.set_jobs(
        [
            JobView(
                "test",
                "Refreshing the collection",
                "running",
                done=10,
                total=25,
                current="Synthetic track.mp3",
                steps=(1, 4),
                run_id="test",
                can_pause=True,
                can_cancel=True,
            )
        ]
    )
    return panel


def _mount(qtbot: Any, widget: QWidget, *, embedded: bool) -> QWidget:
    if embedded:
        window = QWidget()
        layout = QVBoxLayout(window)
        layout.setContentsMargins(0, 0, 0, 0)
        policy = widget.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        widget.setSizePolicy(policy)
        layout.addWidget(widget)
    else:
        window = widget
    layout = window.layout()
    if layout is not None:
        layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
    qtbot.addWidget(window)
    return window


def _sweep(
    qtbot: Any,
    widget: QWidget,
    state: Callable[[], object],
    threshold: int,
    *,
    embedded: bool,
    minimum: Callable[[], int],
    span: int = 52,
    narrow_span: int = 52,
    measure: Callable[[], int] = lambda: 0,
    measurement_width: int = 0,
    widen_by: int = 0,
) -> None:
    window = _mount(qtbot, widget, embedded=embedded)
    window.resize(max(threshold + span, measurement_width), 900)
    window.show()
    qtbot.waitExposed(window)
    QApplication.processEvents()
    threshold = max(threshold, measure())
    window.resize(threshold + span, 900)
    QApplication.processEvents()
    wide = state()
    narrow = None
    widths = list(range(threshold + span - 1, threshold - narrow_span - 1, -1))
    rising_widths = (*reversed(widths[:-1]), threshold + span)
    for width, switch in (
        *((width, threshold) for width in widths),
        *((width, threshold + widen_by) for width in rising_widths),
    ):
        before = state()
        window.resize(width, 900)
        assert widget.width() == width
        assert state() == before, f"Rearranged during resize to {width} px"
        QApplication.processEvents()
        settled = state()
        QApplication.processEvents()
        assert state() == settled, f"Arrangement did not settle at {width} px"
        assert width >= minimum(), f"Arrangement does not fit at {width} px"
        if width >= switch:
            assert settled == wide
        else:
            if narrow is None:
                narrow = settled
            assert settled == narrow
            assert settled != wide, f"Wide arrangement persisted at {width} px"


@pytest.mark.parametrize("embedded", [False, True], ids=["window", "embedded"])
@pytest.mark.parametrize(
    ("build", "is_narrow", "threshold"),
    [
        (_activity, lambda w: w._narrow, NARROW_ROW),
        (_configuration, lambda w: w._narrow, NARROW_WIDTH),
        (_health, lambda w: w.quality._wrap, WRAP_BELOW),
        (RunningPanel, lambda w: w.stacked, LANES_FROM),
        (HomeWorkspace, lambda w: w._column_count, 850),
    ],
    ids=["activity", "configuration", "health", "running", "dashboard"],
)
def test_home_cards_defer_width_changes(qtbot, build, is_narrow, threshold, embedded):
    widget = build()
    _sweep(
        qtbot,
        widget,
        lambda: is_narrow(widget),
        threshold,
        embedded=embedded,
        minimum=lambda: widget.layout().minimumSize().width(),
        measure=widget._lanes_need if isinstance(widget, RunningPanel) else lambda: 0,
        # The card's header sets a hard minimum on this fixture. Sweep farther above the break.
        span=74 if isinstance(widget, HomeHealthPanel) else 52,
        narrow_span=30 if isinstance(widget, HomeHealthPanel) else 52,
        widen_by=(
            widget.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, widget) + 2
            if isinstance(widget, ConfigurationPanel)
            else 0
        ),
    )


@pytest.mark.parametrize("embedded", [False, True], ids=["window", "embedded"])
def test_home_activity_measures_the_wide_row(qtbot, embedded):
    row = _activity()
    # A wider button models an arrangement needing more than the original 440 px.
    row.title.setMinimumWidth(240)
    row.view_button.setMinimumWidth(260)
    _sweep(
        qtbot,
        row,
        lambda: row._narrow,
        NARROW_ROW,
        embedded=embedded,
        minimum=lambda: row.layout().minimumSize().width(),
        measure=lambda: row.layout().minimumSize().width(),
        measurement_width=1200,
    )


@pytest.mark.parametrize("embedded", [False, True], ids=["window", "embedded"])
def test_quality_glyph_size_follows_font_after_change_event(qtbot, embedded):
    icon = QualityIcon("check")
    window = _mount(qtbot, icon, embedded=embedded)
    window.show()
    qtbot.waitExposed(window)
    QApplication.processEvents()
    for index in range(208):
        font = QFont(icon.font())
        font.setPointSize(10 if index % 2 else 24)
        old = icon.minimumWidth()
        icon.setFont(font)
        assert icon.minimumWidth() == old
        wanted = max(14, round(icon.fontMetrics().height() * 0.9))
        QApplication.processEvents()
        assert icon.minimumWidth() == wanted
        assert icon.minimumHeight() == wanted


class _LayoutRequests(QObject):
    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.window = window
        self.count = 0

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.LayoutRequest
            and isinstance(watched, QWidget)
            and (watched is self.window or self.window.isAncestorOf(watched))
        ):
            self.count += 1
        return False


@pytest.mark.parametrize(
    ("build", "narrow_width", "timer"),
    [
        (_activity, NARROW_ROW - 20, "_width_timer"),
        (DecisionsPanel, 520, "_width_timer"),
        (_health, WRAP_BELOW - 20, "_width_timer"),
        (_running, DENSE_BELOW - 20, "_width_timer"),
        (HomeWorkspace, 830, "_width_timer"),
        (lambda: QualityIcon("check"), 400, "_fit_timer"),
    ],
    ids=["activity", "decisions", "health", "running", "dashboard", "quality-icon"],
)
def test_home_cards_idle_in_a_layout(qtbot, qapp, build, narrow_width, timer):
    card = build()
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(card)
    fits = QSignalSpy(getattr(card, timer).timeout)
    requests = _LayoutRequests(window)
    qapp.installEventFilter(requests)
    try:
        window.resize(1700, 1000)
        window.show()
        qtbot.waitExposed(window)
        for width in (1700, narrow_width):
            window.resize(width, 1000)
            # The last steps follow the resize by 30 ms, and by much more on a busy machine.
            # A layout that keeps asking for another pass never finds 300 quiet milliseconds.
            for _step in range(20):
                before = fits.count(), requests.count
                qtbot.wait(300)
                if (fits.count(), requests.count) == before:
                    break
            qtbot.wait(1000)
            assert (fits.count(), requests.count) == before, f"Layout stayed active at {width}px"
    finally:
        qapp.removeEventFilter(requests)
