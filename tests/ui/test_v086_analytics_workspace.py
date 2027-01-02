"""0.8.6: the Analytics workspace and Home's library health, in the main window.

Analytics has its rail row before Settings (Ctrl+6), a Help topic with keys and a tour stop; it
reads each tab's figures when shown, every chart opens its tracks in Library (which then lists
exactly the bar's count, named in a chip with Clear) or History, the filter row scopes the
Library figures and their drill-downs, Export saves CSV and PNG, a failed read is a banner, and
closing the window stops its reads. Home's health panel shows the snapshot's shares, formats and
changes per week, opens Analytics and drills into Library.
"""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QFrame,
    QHeaderView,
    QLabel,
    QPushButton,
    QTabBar,
    QTableWidget,
    QWidget,
)
from tests.ui.lazy_pages import build_page
from tests.unit.application.library_analytics_support import varied_library

from beatneat.application.library_analytics import (
    TABS,
    AnalyticsResult,
    FilterOptions,
    HealthShare,
    HomeHealth,
    compute_tab,
    filter_options,
)
from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.analytics import AnalyticsFilters, AnalyticsSlice
from beatneat.ui.analytics_workspace import AnalyticsSection, AnalyticsWorkspace
from beatneat.ui.charts import ChartCard, StatRow
from beatneat.ui.help_topics import TOPIC_KEYS, WORKSPACE_TOPICS, help_topic
from beatneat.ui.home_health import NO_SNAPSHOT, HomeHealthPanel, short_trend, trend_text
from beatneat.ui.library_page import (
    analytics_slice_chips,
    analytics_slice_label,
    analytics_slice_without,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import NAV_ENTRIES, Workspace
from beatneat.ui.tour_steps import TOUR_STEPS

TRACKS = 240


@pytest.fixture
def seeded(tmp_path: Path) -> Any:
    engine = create_database(tmp_path / "inventory.sqlite3")
    roots = varied_library(engine, tmp_path, tracks=TRACKS)
    factory = create_session_factory(engine)
    LibraryStatisticsService(factory).take("daily")
    return factory, roots


@pytest.fixture
def window(qtbot: Any, seeded: Any) -> Any:
    factory, _roots = seeded
    opened = MainWindow(factory)
    qtbot.addWidget(opened)
    opened.resize(1440, 960)
    opened.show()
    yield opened
    opened.close()


def _card(window: MainWindow, metric: str) -> ChartCard:
    for card in window.analytics_workspace.findChildren(ChartCard):
        if card.metric_id == metric:
            return card
    raise AssertionError(f"no card for {metric}")


def test_analytics_has_its_rail_row_help_topic_keys_and_tour_stop(window: MainWindow) -> None:
    build_page(window, Workspace.ANALYTICS)  # 0.8.x: built when it is first opened
    entry = next(entry for entry in NAV_ENTRIES if entry.workspace == Workspace.ANALYTICS)
    assert entry.label == "Analytics" and entry.object_name == "analyticsNavItem"
    assert Workspace.ANALYTICS < Workspace.SETTINGS
    assert window.workspace_stack.widget(Workspace.ANALYTICS) is window.analytics_workspace
    assert not window.navigation.item(Workspace.ANALYTICS).icon().isNull()
    assert window.findChild(QWidget, "analyticsNavItem") is not None
    shortcuts = {shortcut.key().toString(): shortcut for shortcut in window._workspace_shortcuts}
    # 0.8.9: Tools and Activity before it (Ctrl+5, Ctrl+6).
    shortcuts["Ctrl+7"].activated.emit()
    assert window.current_workspace() == Workspace.ANALYTICS
    shortcuts["Ctrl+8"].activated.emit()
    assert window.current_workspace() == Workspace.SETTINGS
    assert WORKSPACE_TOPICS["analyticsWorkspace"] == "analytics"
    topic = help_topic("analytics")
    assert topic.title == "Analytics" and topic.keys == TOPIC_KEYS["analytics"]
    assert "Every bar opens" in topic.intro
    stop = next(step for step in TOUR_STEPS if step.key == "analytics")
    assert window.findChild(QWidget, stop.target) is window.analytics_workspace.tab_bar
    keys = [step.key for step in TOUR_STEPS]
    assert keys.index("activity-filters") < keys.index("analytics") < keys.index("settings")


def test_overview_and_genres_share_the_width_at_1440(window: MainWindow, qtbot: Any) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    overview = workspace.page("overview")
    totals = overview.stat_rows["library_kpis"]
    # Each grid lays out its cards on a separate turn after its width changes.
    qtbot.waitUntil(
        lambda: (
            overview.grid.width() > 1000
            and totals.width() > 1000
            and (overview.grid.columns(), totals.columns()) == (2, 3)
        )
    )
    workspace.show_tab("genres")
    grid = workspace.page("genres").grid
    qtbot.waitUntil(lambda: grid.width() > 1000 and grid.columns() == 2)
    assert all(card.width() > grid.width() * 0.45 for card in grid.cards())


def test_every_tab_reads_and_shows_its_figures_with_no_amber(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    assert workspace.current_tab() == "overview"
    assert [workspace.tab_bar.tabText(index) for index in range(workspace.tab_bar.count())] == [
        "Overview",
        "Collection",
        "Quality",
        "Genre explorer",
        "Changes and services",
    ]
    for tab in TABS:
        workspace.show_tab(tab.tab)
        if tab.tab == "formats":
            assert workspace.page_bar.tabText(1) == "Formats && quality"
            assert workspace.page_bar.tabText(0) == "Growth and storage"
        page = workspace.page(tab.tab)
        shown = {**page.cards, **page.stat_rows}
        assert set(shown) == set(tab.metrics), tab.tab
        for card in page.cards.values():
            assert card.result is not None, (tab.tab, card.metric_id)
            assert card.view.accessibleName() == card.result.title
            assert card.view.accessibleDescription()
            assert not card.loading()
        for row in page.stat_rows.values():
            assert row.result is not None and row.tiles
        assert workspace.last_read_seconds[tab.tab] < 5
    assert "Read at" in workspace.status_label.text()
    # Every table Analytics adds keeps the table contract (sortable, resizable columns).
    for table in workspace.findChildren(QTableWidget):
        header = table.horizontalHeader()
        assert header.isSortIndicatorShown() and header.sectionsClickable(), table.objectName()
        for column in range(table.columnCount()):
            assert header.sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
    assert not workspace.error_banner.isVisibleTo(workspace)
    assert [
        widget for widget in workspace.findChildren(QWidget) if widget.property("kind") == "write"
    ] == []


def test_group_links_read_only_the_requested_page_and_remember_it(qtbot: Any) -> None:
    reads: list[str] = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        reads.append(tab)
        return AnalyticsResult((), filters, datetime.now(UTC), 0)

    class Panel(QWidget):
        def shown(self) -> None:
            reads.append(self.objectName())

    accuracy = Panel(objectName="accuracy")
    section = AnalyticsSection(
        "genre_explorer",
        "Genre explorer",
        "Explore",
        lambda parent: Panel(parent, objectName="genre_explorer"),
    )
    workspace = AnalyticsWorkspace(
        read,
        lambda: FilterOptions((), (), None),
        background=lambda: False,
        accuracy_panel=accuracy,
        sections=(section,),
    )
    qtbot.addWidget(workspace)
    groups = {
        "overview": ("overview",),
        "collection": ("genres", "artists", "collection", "formats", "lengths", "time"),
        "quality": ("accuracy", "health"),
        "genre_explorer": ("genre_explorer",),
        "changes_and_services": ("providers", "changes", "plex"),
    }
    assert not reads
    workspace.workspace_shown()
    expected = []
    for group, pages in groups.items():
        for page in pages:
            workspace.show_tab(page)
            workspace.show_tab(page)
            expected.append(page)
            assert reads == expected
            assert workspace.current_tab() == page
            assert workspace.tab_bar.tabData(workspace.tab_bar.currentIndex()) == group
            assert workspace.page_bar.isVisibleTo(workspace) == (len(pages) > 1)
            if len(pages) > 1:
                assert workspace.page_bar.tabData(workspace.page_bar.currentIndex()) == page
    for index in (1, 2, 4, 0):
        workspace.tab_bar.setCurrentIndex(index)
        assert workspace.current_tab() == list(groups.values())[index][-1]
    assert reads == expected
    workspace.shutdown()


def test_returning_to_a_pending_page_does_not_queue_a_second_read(qtbot: Any) -> None:
    release = Event()
    reads = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        reads.append(tab)
        release.wait(5)
        return AnalyticsResult((), filters, datetime.now(UTC), 0)

    workspace = AnalyticsWorkspace(read, lambda: FilterOptions((), (), None))
    qtbot.addWidget(workspace)
    try:
        workspace.show_tab("artists")
        qtbot.waitUntil(lambda: bool(reads))
        workspace.show_tab("health")
        workspace.show_tab("artists")
        workspace.workspace_shown()
        release.set()
        qtbot.waitUntil(lambda: not workspace.reading)
        assert reads == ["artists"]
    finally:
        release.set()
        workspace.shutdown()


def test_activity_names_the_page_being_read(window: MainWindow, qtbot: Any) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    release = Event()
    workspace._background = lambda: True

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        release.wait(5)
        return AnalyticsResult((), filters, datetime.now(UTC), 0)

    workspace._read_tab = read
    try:
        workspace.show_tab("formats")
        strip = window.job_surface_controller.strip_jobs
        strip.refresh()
        assert strip.label.isVisibleTo(window)
        assert "Formats & quality" in strip.text()
    finally:
        release.set()
        qtbot.waitUntil(lambda: not workspace.reading)
    strip.refresh()
    assert not strip.label.isVisibleTo(window) or "Formats & quality" not in strip.text()


def test_group_keyboard_and_wrap(qtbot: Any) -> None:
    workspace = AnalyticsWorkspace(
        lambda _, filters: AnalyticsResult((), filters, datetime.now(UTC), 0),
        lambda: FilterOptions((), (), None),
        background=lambda: False,
    )
    qtbot.addWidget(workspace)
    workspace.resize(830, 650)
    workspace.show()
    groups = workspace.tab_bar
    groups.setFocus()
    QTest.keyClick(groups, Qt.Key.Key_Right)
    assert workspace.current_tab() == "collection"
    QTest.keyClick(groups, Qt.Key.Key_Tab)
    qtbot.waitUntil(workspace.page_bar.hasFocus)
    assert workspace.page_bar.accessibleName() and groups.accessibleName()
    QTest.keyClick(workspace.page_bar, Qt.Key.Key_Right)
    assert workspace.current_tab() == "formats"
    QTest.keyClick(workspace.page_bar, Qt.Key.Key_Left)
    assert workspace.current_tab() == "collection"
    workspace.page_bar.parentWidget().setFixedWidth(340)
    qtbot.waitUntil(
        lambda: (
            len([b for b in workspace.findChildren(QTabBar, "analyticsPageBar") if b.isVisible()])
            > 1
        )
    )
    visible = [
        bar.tabData(i)
        for bar in workspace.findChildren(QTabBar, "analyticsPageBar")
        if bar.isVisible()
        for i in range(bar.count())
        if bar.isTabVisible(i)
    ]
    assert visible == ["collection", "formats", "lengths", "time", "genres", "artists"]
    for page in visible[1:]:
        QTest.keyClick(workspace.focusWidget(), Qt.Key.Key_Right)
        assert workspace.current_tab() == page
        focused = workspace.focusWidget()
        assert isinstance(focused, QTabBar) and focused.isTabVisible(focused.currentIndex())
    workspace.page_bar.parentWidget().setFixedWidth(780)
    qtbot.waitUntil(lambda: workspace.page_bar.isTabVisible(5))
    assert workspace.current_tab() == "artists"
    workspace.shutdown()


def test_a_bar_opens_exactly_its_tracks_in_library_with_a_named_chip(
    window: MainWindow,
) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    card = _card(window, "tracks_by_format")
    result = card.result
    assert result is not None
    row_index = next(index for index, row in enumerate(result.rows) if row.key == "flac")
    expected = int(result.rows[row_index].values[0] or 0)
    card.view.activated.emit(row_index, 0)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == expected
    chip = window.findChild(QFrame, "libraryAnalyticsFilter")
    label = window.findChild(QLabel, "libraryAnalyticsFilterLabel")
    assert chip.isVisibleTo(window.library_workspace)
    assert label.text() == "From Analytics: Files by format: FLAC"
    assert f"{expected} of {TRACKS} tracks" == window.library_page.inventory_filter_count.text()
    window.findChild(QPushButton, "libraryAnalyticsFilterClear").click()
    assert not chip.isVisibleTo(window.library_workspace)
    assert window.inventory_model.total_rows == TRACKS
    # Clear filters clears the drill-down too.
    card.view.activated.emit(row_index, 0)
    window.library_page.clear_inventory_filters_button.click()
    assert window.inventory_model.total_rows == TRACKS
    assert not chip.isVisibleTo(window.library_workspace)


def test_the_filters_scope_the_figures_and_their_drill_downs(
    window: MainWindow, seeded: Any
) -> None:
    _factory, roots = seeded
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    filters = AnalyticsFilters(folders=(str(roots[0]),), genres=("rock",))
    workspace.set_filters(filters)
    assert workspace.clear_filters_button.isVisibleTo(workspace)
    assert workspace.genres_button.text() == "Genres: rock"
    assert workspace.folders_button.text() == "Folders: 1 chosen"
    assert not workspace.scope_note.isVisibleTo(workspace)
    assert not workspace.page("overview").cards["changes_by_month"].scope_label.isHidden()
    kpis = workspace.page("overview").stat_rows["library_kpis"].result
    assert kpis is not None
    tracks = int(kpis.rows[0].values[0] or 0)
    assert 0 < tracks < TRACKS
    assert workspace.track_count.text() == f"{tracks} tracks"
    card = _card(window, "tracks_by_decade")
    assert card.result is not None
    index = 0
    expected = int(card.result.rows[index].values[0] or 0)
    card.view.activated.emit(index, 0)
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == expected
    label = window.findChild(QLabel, "libraryAnalyticsFilterLabel").text()
    assert "Genre: rock" in label and "Folder:" in label
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace.show_tab("formats")
    assert not workspace.scope_note.isVisibleTo(workspace), "every Formats figure is filtered"
    workspace.clear_filters_button.click()
    assert workspace.filters == AnalyticsFilters()
    assert not workspace.clear_filters_button.isVisibleTo(workspace)


def test_duplicate_tiles_disclose_missing_fingerprints(window: MainWindow) -> None:
    from dataclasses import replace

    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab("health")
    page = workspace.page("health")
    report = page._result
    prints = next(item for item in report.metrics if item.metric == "fingerprints")
    copies = next(item for item in report.metrics if item.metric == "duplicate_kpis")
    zero = replace(copies, rows=tuple(replace(r, values=(0,)) for r in copies.rows))
    for checked in (0, 1, 4):
        rows = (
            replace(prints.rows[0], key="ready", values=(checked,)),
            replace(prints.rows[0], key="not_started", values=(4 - checked,)),
        )
        page.show_result(replace(report, metrics=(zero, replace(prints, rows=rows))))
        for tile in page.stat_rows["duplicate_kpis"].tiles:
            if checked < 4:
                assert f"{checked} of 4" in tile.detail.text()
                assert "fingerprint" in tile.detail.text()
            else:
                assert "of 4" not in tile.detail.text()
            if not checked:
                assert "0" not in tile.value.text()
    assert zero.rows[1].values == (0,)


def test_change_tiles_and_charts_open_history_and_duplicates(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab("changes")
    _card(window, "changes_by_month").drill_button.click()
    # 0.8.9: Activity (which replaced History) at its newest file change; the journal's tab
    # follows the drill-down.
    assert window.current_workspace() == Workspace.ACTIVITY
    assert window.history_controller.history_tabs.currentIndex() == 2  # File transactions
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace.show_tab("health")
    duplicates: StatRow = workspace.page("health").stat_rows["duplicate_kpis"]
    duplicates.tiles[0].activated.emit()
    assert window.current_workspace() == Workspace.DUPLICATES
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace.show_tab("providers")
    _card(window, "provider_errors").drill_button.click()
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.library_page.inventory_pipeline_filter.currentData() == "failures"


def test_export_saves_the_tab_as_csv_and_png(window: MainWindow, tmp_path: Path) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    workspace = window.analytics_workspace
    workspace.show_tab("lengths")
    target = workspace.export_tab_csv(tmp_path / "lengths.csv")
    assert target is not None
    with target.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    titles = [row[0] for row in rows if len(row) == 1]
    assert titles == ["Lengths", "Song lengths", "Longest tracks"]
    png = workspace.export_tab_png(tmp_path / "lengths.png")
    assert png is not None and png.stat().st_size > 1_000


def test_a_failed_read_is_a_banner_with_try_again(qtbot: Any, seeded: Any) -> None:
    factory, _roots = seeded
    calls: list[str] = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        calls.append(tab)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return compute_tab(factory, tab, filters)

    workspace = AnalyticsWorkspace(read, lambda: filter_options(factory), background=lambda: False)
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.workspace_shown()
    assert workspace.error_banner.isVisibleTo(workspace)
    assert "database is locked" in workspace.error_label.text()
    workspace.retry_button.click()
    assert not workspace.error_banner.isVisibleTo(workspace)
    assert workspace.page("overview").cards["tracks_by_format"].result is not None


def test_reads_run_off_the_gui_thread_and_stop_with_the_window(qtbot: Any, seeded: Any) -> None:
    factory, _roots = seeded
    threads: list[object] = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        import threading

        threads.append(threading.current_thread())
        return compute_tab(factory, tab, filters)

    workspace = AnalyticsWorkspace(read, lambda: filter_options(factory), background=lambda: True)
    qtbot.addWidget(workspace)
    workspace.show()
    workspace.workspace_shown()
    # 0.8.35 (part QA): the desktop builds the tab's cards a turn at a time while it reads.
    page = workspace.page("overview")
    assert page.stat_rows and not page.complete_built
    qtbot.waitUntil(lambda: page.complete_built)
    built = page.cards["tracks_by_format"]
    assert built.loading() or built.result is not None
    qtbot.waitUntil(lambda: not workspace.reading and "overview" in workspace.last_read_seconds)
    import threading

    assert threads and threads[0] is not threading.main_thread()
    card = workspace.page("overview").cards["tracks_by_format"]
    assert card.result is not None and not card.loading()
    # A completed write marks the figures stale; the shown tab reads again.
    workspace.mark_stale()
    qtbot.waitUntil(lambda: not workspace.reading)
    assert len(threads) == 2
    workspace.show_tab("time")
    workspace.shutdown()
    qtbot.waitUntil(lambda: not workspace.reading)
    workspace.show_tab("genres")
    assert workspace.closed and not workspace.reading
    assert "genres" not in workspace.last_read_seconds


def test_closing_the_window_stops_analytics(qtbot: Any, seeded: Any) -> None:
    factory, _roots = seeded
    window = MainWindow(factory)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    window.close()
    assert window.analytics_workspace.closed
    window.analytics_workspace.load_current()
    assert not window.analytics_workspace.reading


def test_the_slice_label_names_the_chart_bar_and_filters() -> None:
    drill = {"chart": "Albums by genre", "label": "Rock"}
    assert analytics_slice_label(drill, AnalyticsFilters()) == "Albums by genre: Rock"
    assert (
        analytics_slice_label(
            drill, AnalyticsFilters(genres=("", "Pop"), year_from=1970, year_to=1979)
        )
        == "Albums by genre: Rock · Genres: No genre, Pop · 1970\u20131979, release year"
    )
    chosen = AnalyticsFilters(genres=("Jazz",), year_from=1975, year_to=1989, year_by="original")
    selection = AnalyticsSlice(chosen)
    assert analytics_slice_chips(selection)[-1][1] == "1975\u20131989, original release"
    less = analytics_slice_without(selection, "genre:0")
    assert less and less.filters.year_by == "original"
    assert less.label.endswith("1975\u20131989, original release")
    assert analytics_slice_without(less, "years") is None
    assert analytics_slice_label(drill, AnalyticsFilters(year_from=2020, year_by="added")).endswith(
        "From 2020, date added"
    )


def test_library_reads_and_drills_only_use_an_effective_year_range(qtbot: Any) -> None:
    reads: list[AnalyticsFilters] = []

    def read(_tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        reads.append(filters)
        return AnalyticsResult((), filters, datetime(2026, 1, 1, tzinfo=UTC), 0)

    workspace = AnalyticsWorkspace(
        read, lambda: FilterOptions((), (), None), background=lambda: False
    )
    qtbot.addWidget(workspace)
    workspace.workspace_shown()
    first = workspace._cache[("overview", AnalyticsFilters())]
    for basis in ("original", "added", "release"):
        workspace.set_filters(AnalyticsFilters(year_by=basis))
    assert reads == [AnalyticsFilters()]
    assert workspace._cache[("overview", AnalyticsFilters())] is first
    played = AnalyticsFilters(year_by="played", year_from=2020, year_to=2021)
    workspace.set_filters(played)
    assert workspace.filters == played
    assert len(reads) == 1
    with qtbot.waitSignal(workspace.drill_requested) as opened:
        workspace._drill({"kind": "library"}, "Formats")
    assert opened.args[1] == AnalyticsFilters()
    workspace._apply_genres(["Folk"])
    assert workspace.filters.year_by == "played"
    assert reads[-1] == AnalyticsFilters(genres=("Folk",))
    workspace.set_filters(AnalyticsFilters(year_from=1973, year_by="original"))
    assert reads[-1] == workspace.filters
    workspace.set_filters(AnalyticsFilters())
    newest = workspace._cache[("overview", AnalyticsFilters())]
    workspace._accept(first)
    assert workspace._cache[("overview", AnalyticsFilters())] is newest
    workspace.mark_stale()
    workspace._accept(newest)
    assert not workspace._cache


# ---- Home's library health -------------------------------------------------------------------
def test_home_shows_the_snapshots_health_and_opens_analytics_and_library(
    window: MainWindow,
) -> None:
    panel = window.findChild(HomeHealthPanel, "homeHealthPanel")
    assert panel is not None
    health = panel.health
    assert health is not None and health.has_snapshot and health.tracks == TRACKS
    meters = panel.meters.meters()
    assert [meter.label for meter in meters] == ["Identified", "With a cover", "Fingerprinted"]
    assert meters[0].percent == pytest.approx(60 / TRACKS * 100)
    assert meters[0].detail.startswith("Not enough history yet")
    legend = [label for label, _token, _line in panel.formats_legend.entries()]
    assert legend[0].startswith("MP3 ") and legend[-1].startswith("Other ")
    assert panel.changes_chart.result is not None
    assert len(panel.changes_chart.result.rows) == 8
    assert "No changes were applied" in panel.changes_chart.result.note
    # 0.8.59: the snapshot's time sits on Library quality's Needs you heading.
    assert panel.snapshot_label.text().startswith("Statistics from ")
    assert "from the statistics saved " in panel.snapshot_label.toolTip()
    assert not panel.note.isVisibleTo(panel)
    panel.table_button.click()
    assert panel.showing_table() and panel.table.rowCount() >= 3 + 8
    panel.table_button.click()
    panel.meters.activated.emit("identified")
    assert window.current_workspace() == Workspace.LIBRARY
    assert window.inventory_model.total_rows == 60
    window.navigation.setCurrentRow(Workspace.HOME)
    window.findChild(QPushButton, "homeOpenAnalyticsButton").click()
    assert window.current_workspace() == Workspace.ANALYTICS


def test_home_says_plainly_when_there_is_no_snapshot_or_history(qtbot: Any) -> None:
    panel = HomeHealthPanel()
    qtbot.addWidget(panel)
    panel.set_health(HomeHealth(None, 0, (), (), ()))
    assert panel.note.text() == NO_SNAPSHOT
    assert not panel.meters.isVisibleTo(panel)
    panel.set_health(None)
    assert "could not be read" in panel.note.text()
    from datetime import UTC, datetime

    taken = datetime(2026, 11, 9, 12, tzinfo=UTC)
    share = HealthShare("identified", "Identified", 64, 100, 2.14)
    complete = HomeHealth(taken, 100, (share,), (), (), baseline_at=taken, baseline_complete=True)
    assert trend_text(share, complete) == "Up 2.1 points in 7 days."
    down = HealthShare("identified", "Identified", 60, 100, -1.0)
    assert trend_text(down, complete) == "Down 1.0 points in 7 days."
    flat = HealthShare("identified", "Identified", 60, 100, 0.0)
    assert trend_text(flat, complete) == "No change in 7 days."
    partial = HomeHealth(taken, 100, (share,), (), (), baseline_at=taken, baseline_complete=False)
    assert trend_text(share, partial).startswith("Up 2.1 points since ")
    none = HealthShare("identified", "Identified", 60, 100, None)
    assert "Not enough history yet" in trend_text(none, partial)
    # The table says it shorter (its header names the 7 days).
    assert [short_trend(item) for item in (share, down, flat, none)] == [
        "up 2.1 points",
        "down 1.0 points",
        "no change",
        "no history yet",
    ]


def test_the_help_panel_opens_the_analytics_topic_on_analytics(window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.ANALYTICS)
    window.guidance.toggle_help()
    QCoreApplication.processEvents()
    panel = window.help_panel
    assert not panel.isHidden()
    assert panel.topic_id == "analytics"
    window.guidance.toggle_help()
    assert panel.isHidden()


def test_old_analytics_filters_do_not_accumulate_results(qtbot: Any) -> None:
    reads: list[tuple[str, AnalyticsFilters]] = []

    def read(tab: str, filters: AnalyticsFilters) -> AnalyticsResult:
        reads.append((tab, filters))
        return AnalyticsResult((), filters, datetime(2026, 1, 1, tzinfo=UTC), 0)

    workspace = AnalyticsWorkspace(
        read, lambda: FilterOptions((), (), None), background=lambda: False
    )
    qtbot.addWidget(workspace)
    workspace.workspace_shown()
    previous_read = workspace._cache[("overview", AnalyticsFilters())]
    for year in range(1960, 2010):
        workspace.set_filters(AnalyticsFilters(year_from=year))

    # A background read may complete after the filter has changed.
    workspace._accept(previous_read)
    assert set(workspace._cache) == {("overview", workspace.filters)}
    workspace.show_tab("health")
    workspace.show_tab("overview")
    assert reads.count(("overview", workspace.filters)) == 1
