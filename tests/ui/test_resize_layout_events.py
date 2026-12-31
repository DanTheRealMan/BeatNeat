"""Stress the resize paths that used to mutate layouts in a native Qt event."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QStyle,
    QWidget,
)
from tests.duplicate_group_fixtures import CASES
from tests.ui.test_resize_layout_reentrancy import _mount, _running

from beatneat.application.activity_feed import ActivityEntry
from beatneat.application.library_analytics import MetricResult, MetricRow
from beatneat.application.library_checkup import CHECKUP_TOOLS
from beatneat.application.tool_states import ToolState
from beatneat.config import UserSettings
from beatneat.db.ui_state_repository import ToolAuditRecord
from beatneat.ui.action_overflow import ActionOverflowBar
from beatneat.ui.activity_workspace import ActivityCallbacks, ActivityRow, UndoState
from beatneat.ui.analytics_workspace import ChartGrid
from beatneat.ui.charts import ChartLegend, StatRow
from beatneat.ui.documentation_related_widgets import _Groups
from beatneat.ui.documentation_workspace import DocumentationWorkspace
from beatneat.ui.duplicate_why import why_view
from beatneat.ui.duplicates_presenter import CopyView, GroupView
from beatneat.ui.duplicates_workspace import DuplicateComparison
from beatneat.ui.folder_art_panel import FolderArtworkPanel
from beatneat.ui.help_panel import MIN_WIDTH, PANEL_WIDTH, WORKSPACE_ROOM, HelpPanel
from beatneat.ui.home_running import DENSE_BELOW
from beatneat.ui.overflow_toolbar import KEEP, OverflowToolbar
from beatneat.ui.pipeline_ribbon import PipelineRibbon
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog, _Builder
from beatneat.ui.review_cover_strip import ReviewCoverStrip
from beatneat.ui.review_genre_chips import ReviewGenreChips
from beatneat.ui.review_title_label import ReviewTitleLabel
from beatneat.ui.review_why_panel import ReviewWhyPanel
from beatneat.ui.review_workspace import ReviewWorkspace
from beatneat.ui.settings_workspace import (
    NARROW_WIDTH,
    SettingsCallbacks,
    SettingsTabFactories,
    SettingsWorkspace,
)
from beatneat.ui.shell_banners import Banner, BannerAction, BannerSpec
from beatneat.ui.tool_adapters_folder_art import FolderArtworkTool
from beatneat.ui.tool_catalog import TOOLS_BY_KEY
from beatneat.ui.tool_run import ToolRunPage
from beatneat.ui.tools_checkup import LibraryCheckup
from beatneat.ui.write_cover_cards import AlbumCard
from beatneat.ui.write_cover_page import AuditedCover, WriteCoverTool


def _ignore(*args: object) -> None:
    pass


def _actions() -> ActionOverflowBar:
    bar = ActionOverflowBar(object_name="testActions", accessible_name="Test actions")
    for title in ("First action", "Another action", "Last action"):
        bar.addWidget(QPushButton(title))
    return bar


def _overflow_toolbar() -> OverflowToolbar:
    bar = OverflowToolbar(object_name="testOverflowToolbar", accessible_name="Test controls")
    for priority, title in ((KEEP, "First action"), (20, "Another action"), (10, "Last action")):
        bar.add(QPushButton(title), priority)
    return bar


def _activity() -> ActivityRow:
    now = datetime(2026, 11, 27, tzinfo=UTC)
    detail = " ".join(["The catalog now has the changed album."] * 8)
    entry = ActivityEntry("test", "plex", ("plex",), "Plex synced", detail, now, now)
    callbacks = ActivityCallbacks(*([_ignore] * 8))
    return ActivityRow(entry, callbacks, UndoState(lambda _entry: True))


def _grid() -> ChartGrid:
    grid = ChartGrid()
    for name in ("First chart", "Second chart", "Third chart"):
        grid.add(QLabel(name))
    return grid


def _legend() -> ChartLegend:
    legend = ChartLegend()
    legend.set_entries([(name, "accent", False) for name in ("Layer III", "FLAC", "Opus")])
    return legend


def _stats() -> StatRow:
    stats = StatRow("test")
    stats.set_result(
        MetricResult(
            metric="test",
            title="Library facts",
            form="stats",
            unit="count",
            source="library",
            filtered=False,
            series=(),
            rows=tuple(
                MetricRow(name.lower(), name, (10,))
                for name in ("Albums", "Tracks", "Artists", "Genres")
            ),
        )
    )
    return stats


def _duplicates() -> DuplicateComparison:
    panel = DuplicateComparison()
    copies = tuple(
        CopyView(
            f"Music/Album {i}/Song.mp3",
            i == 0,
            "Copy",
            f"Album {i}",
            "Song.mp3",
            "FLAC",
            "3:10",
            "Complete tags",
            "Cover present",
            "Unchecked",
        )
        for i in range(5)
    )
    why = why_view(CASES["owner"]())
    panel.show_group(GroupView("test", "Song", "Artist", "Same audio", copies, why, False))
    return panel


def _groups() -> _Groups:
    return _Groups([QLabel(name) for name in ("Current topic", "Related topic")])


def _strip() -> ReviewCoverStrip:
    gallery = QListWidget()
    gallery.addItems(["First", "Second", "Third", "Fourth"])
    strip = ReviewCoverStrip(gallery)
    gallery.setParent(strip)
    strip.show()
    return strip


def _genres() -> ReviewGenreChips:
    chips = ReviewGenreChips(proposed=True)
    chips.set_genres(("An unusually long synthetic genre for the test", "Jazz"))
    return chips


def _title() -> ReviewTitleLabel:
    toggle = QPushButton()
    label = ReviewTitleLabel(toggle)
    toggle.setParent(label)
    label.setText(" ".join(["Synthetic track title"] * 10))
    return label


def _why() -> ReviewWhyPanel:
    panel = ReviewWhyPanel()
    panel.set_expanded(False)
    for figure in panel.compact_figures:
        figure.setText("Match 93%")
    return panel


def _banner() -> Banner:
    return Banner(
        BannerSpec(
            "test",
            "info",
            "Check finished",
            "The catalog was refreshed.",
            actions=(BannerAction("Show details", _ignore), BannerAction("Open Activity", _ignore)),
        )
    )


def _playlist() -> PlexPlaylistsDialog:
    return PlexPlaylistsDialog(lambda: pytest.fail("A layout test must not open a service"))


def _checkup() -> LibraryCheckup:
    panel = LibraryCheckup(_ignore, _ignore)
    now = datetime.now(UTC)
    keys = tuple(key for key in TOOLS_BY_KEY if key in CHECKUP_TOOLS)[:13]
    panel.show_results(
        {
            key: ToolState("ready", "To fix", audit=ToolAuditRecord(now, count, "Example finding."))
            for count, key in enumerate(keys, 1)
        },
        plex_enabled=True,
    )
    return panel


def _settings() -> SettingsWorkspace:
    return SettingsWorkspace(
        SettingsCallbacks(_ignore, _ignore),
        SettingsTabFactories(*([QWidget] * 7)),
        defer_group_pages=True,
    )


def _panel_service():
    pytest.fail("Resizing a picture panel must not start an operation")


def _folder_art() -> ToolRunPage:
    page = ToolRunPage(object)
    page.open_tool(FolderArtworkTool(), last_audit=None)
    return page


def _write_cover() -> ToolRunPage:
    page = ToolRunPage(_panel_service)
    tool = WriteCoverTool(UserSettings(), _panel_service)
    page.open_tool(tool, last_audit=None)
    tracks = [
        AuditedCover(Path(f"{name}.mp3"), "Cinder", name, name)
        for name in ("Paper Moons", "Glass Orchard")
    ]
    page.update_review_rows(tool._review_rows(tracks, shared=False))
    return page


@pytest.mark.parametrize("embedded", [False, True], ids=["window", "embedded"])
@pytest.mark.parametrize(
    ("cls", "build", "method", "center"),
    [
        (ActionOverflowBar, _actions, "_relayout", 270),
        (ActivityRow, _activity, "_fit_height", 590),
        (Banner, _banner, "_fit", 510),
        (ChartGrid, _grid, "_relayout", 640),
        (ChartLegend, _legend, "setFixedHeight", 191),
        (DuplicateComparison, _duplicates, "_fit_cards", 1298),
        (FolderArtworkPanel, _folder_art, "_fit_tiles", 940),
        (OverflowToolbar, _overflow_toolbar, "_relayout", 270),
        (_Groups, _groups, "_arrange", 540),
        (LibraryCheckup, _checkup, "_arrange", 1400),
        (PipelineRibbon, PipelineRibbon, "_fit_form", 1290),
        (_Builder, _playlist, "_arrange", 1400),
        (ReviewCoverStrip, _strip, "_fit_height", 290),
        (ReviewGenreChips, _genres, "_style_chip", 250),
        (ReviewTitleLabel, _title, "_refresh_title", 250),
        (ReviewWhyPanel, _why, "_fit_compact_figures", 380),
        (SettingsWorkspace, _settings, "_set_narrow", NARROW_WIDTH),
        (StatRow, _stats, "_relayout", 600),
        (AlbumCard, _write_cover, "_arrange", 760),
    ],
    ids=[
        "actions",
        "activity",
        "banner",
        "chart-grid",
        "chart-legend",
        "duplicates",
        "folder-art",
        "overflow-toolbar",
        "guide-groups",
        "checkup",
        "ribbon",
        "playlist",
        "cover-strip",
        "genres",
        "proposal-title",
        "why",
        "settings",
        "stats",
        "write-cover",
    ],
)
def test_resizing_does_not_run_layout_mutations_inline(
    qtbot,
    monkeypatch,
    cls: type[QWidget],
    build: Callable[[], QWidget],
    method: str,
    center: int,
    embedded: bool,
):
    calls = 0
    original = getattr(cls, method)

    def observe(widget, *args, **kwargs):
        nonlocal calls
        calls += 1
        return original(widget, *args, **kwargs)

    monkeypatch.setattr(cls, method, observe)
    if cls is _Builder:
        monkeypatch.setattr(PlexPlaylistsDialog, "_load", _ignore)
    widget = build()
    window = _mount(qtbot, widget, embedded=embedded)
    window.resize(center + 52, 900)
    window.show()
    qtbot.waitExposed(window)
    QApplication.processEvents()
    initial_calls = calls
    widths = list(range(center + 51, center - 53, -1))
    for width in (*widths, *reversed(widths[:-1]), center + 52):
        before = calls
        window.resize(width, 900)
        assert widget.width() == width
        assert calls == before, f"{method} ran inside a resize at {width} px"
        for _ in range(3):
            QApplication.processEvents()
        layout = widget.layout()
        minimum = layout.minimumSize() if layout is not None else widget.minimumSize()
        geometry = widget.size()
        QApplication.processEvents()
        assert widget.size() == geometry
        assert minimum.width() <= width, f"Layout minimum exceeds {width} px"
        assert (layout.minimumSize() if layout is not None else widget.minimumSize()) == minimum
    assert calls > initial_calls


@pytest.mark.parametrize("embedded", [False, True], ids=["window", "embedded"])
def test_guide_builds_the_overview_after_show(qtbot, monkeypatch, embedded):
    builds = []
    original = DocumentationWorkspace._build_for

    def observe(guide, section):
        builds.append(section)
        return original(guide, section)

    monkeypatch.setattr(DocumentationWorkspace, "_build_for", observe)
    guide = DocumentationWorkspace()
    window = _mount(qtbot, guide, embedded=embedded)
    window.resize(1200, 780)
    window.show()
    assert builds == []
    qtbot.waitUntil(lambda: builds == ["overview"])


def test_help_fits_beside_the_workspace_after_resize(qtbot):
    panel = HelpPanel()
    window = _mount(qtbot, panel, embedded=True)
    center = WORKSPACE_ROOM + PANEL_WIDTH
    window.resize(center + 52, 780)
    window.show()
    panel.show()
    qtbot.waitUntil(lambda: panel.width() == PANEL_WIDTH)
    widths = list(range(center + 51, center - 53, -1))
    for width in (*widths, *reversed(widths[:-1]), center + 52):
        before = panel.width()
        window.resize(width, 780)
        assert panel.width() == before
        wanted = max(MIN_WIDTH, min(PANEL_WIDTH, width - WORKSPACE_ROOM))
        for _ in range(2):
            QApplication.processEvents()
        assert panel.width() == wanted
        QApplication.processEvents()
        assert panel.width() == wanted


def test_resize_burst_uses_the_latest_chart_grid_width(qtbot, monkeypatch):
    widths = []
    original = ChartGrid._relayout

    def observe(grid, *, force=False):
        widths.append(grid.width())
        original(grid, force=force)

    monkeypatch.setattr(ChartGrid, "_relayout", observe)
    grid = _grid()
    window = _mount(qtbot, grid, embedded=True)
    window.show()
    qtbot.waitExposed(window)
    QApplication.processEvents()
    widths.clear()
    for width in range(600, 808):
        window.resize(width, 900)
    assert widths == []
    qtbot.waitUntil(lambda: widths == [807])


def _settled_height(qtbot, widget: QWidget) -> int:
    """``widget``'s minimum height once Qt has handled what its last change posted.

    A form switches at once (Home running's ``dense`` flips in ``_apply_width``), but its new
    margins, polish and wrapping reach ``minimumSizeHint()`` only after the posted layout-request
    and polish events. A read at the switch gave the full height under load (laptop CI, 2026-12-04:
    ``407 < 407``), so the height counts once two reads 50 ms apart agree."""

    previous = None
    for _attempt in range(100):
        QApplication.sendPostedEvents()
        qtbot.wait(50)
        height = widget.minimumSizeHint().height()
        if height == previous:
            return height
        previous = height
    raise AssertionError(f"The minimum height never settled (last {previous}).")


@pytest.mark.parametrize(
    ("build", "is_short", "threshold"),
    # 0.9.9: Folder artwork's drawer scrolls by itself (test_v099j_folder_artwork.py).
    [(_running, lambda w: w.dense, DENSE_BELOW)],
    ids=["running"],
)
def test_shorter_narrow_forms_settle_in_a_scroll_area(qtbot, build, is_short, threshold):
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    widget = build()
    scroll.setWidget(widget)
    fits = QSignalSpy(widget._width_timer.timeout)
    scrollbar = scroll.verticalScrollBar()
    extent = widget.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, widget)

    scroll.resize(threshold + 100, 1100)
    scroll.show()
    qtbot.waitExposed(scroll)
    qtbot.waitUntil(lambda: fits.count() > 0 and not is_short(widget))
    tall = _settled_height(qtbot, widget)
    scroll.resize(threshold - 1, 1100)
    qtbot.waitUntil(lambda: is_short(widget))
    short = _settled_height(qtbot, widget)
    assert short < tall
    height = (tall + short) // 2

    scroll.resize(threshold + 100, height)
    qtbot.waitUntil(lambda: not is_short(widget) and scrollbar.isVisible())
    busy = {}
    states = []
    widths = (threshold, threshold + extent // 2, threshold + extent - 1, threshold + extent + 2)
    for width in widths:
        scroll.resize(width, height)
        qtbot.wait(100)
        before = fits.count()
        qtbot.wait(1000)
        if ran := fits.count() - before:
            busy[width] = ran
        states.append((is_short(widget), scrollbar.isVisible()))
    assert not busy, f"Fits per second at height {height} by width: {busy}"
    assert states == [(True, False)] * 3 + [(False, True)]


def test_duplicate_cards_fit_the_stack_and_preserve_the_selection_when_compact(qtbot):
    panel = _duplicates()
    qtbot.addWidget(panel)
    panel.resize(600, 350)
    panel.show()
    qtbot.waitExposed(panel)
    viewport = panel.cards_scroll.viewport()
    qtbot.waitUntil(lambda: panel.cards[0].height() <= viewport.height())
    assert panel.cards_layout.direction() == QBoxLayout.Direction.TopToBottom
    panel.copy_table.selectRow(2)
    panel.set_compact_threshold(5)
    shown = [card for card in panel.cards if card.isVisible()]
    assert shown == [panel.cards[2]]


def test_the_folded_why_panel_pins_no_height_of_its_own(qtbot):
    # 0.8.65: Why this proposal is part of the top card. Folding it pins no height: the 0.8.25
    # pane, its grip and the timer that fitted its folded height to each layout request are gone.
    review = ReviewWorkspace()
    qtbot.addWidget(review)
    review.resize(1200, 900)
    review.set_why_expanded(False)
    review.show()
    qtbot.waitExposed(review)
    for _ in range(4):
        QApplication.sendEvent(review.why_panel, QEvent(QEvent.Type.LayoutRequest))
    QApplication.processEvents()
    assert review.why_panel.parentWidget() is review.metadata_proposal
    assert review.why_panel.maximumHeight() == 16_777_215
    assert review.why_panel.minimumHeight() == 0
    assert not hasattr(review, "_size_why_pane")


@pytest.mark.parametrize("embedded", [False, True], ids=["window", "embedded"])
def test_help_direct_show_builds_the_first_frame_after_the_event(qtbot, embedded):
    panel = HelpPanel()
    panel.show_topic("review")
    window = _mount(qtbot, panel, embedded=embedded)
    if embedded:
        window.resize(1350, 780)
        window.show()
    panel.show()
    assert panel.findChild(QLabel, "helpTopicAnswer") is None
    qtbot.waitUntil(lambda: panel.findChild(QLabel, "helpTopicAnswer") is not None)
