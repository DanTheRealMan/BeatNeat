"""0.8.21: the KPI cards at the top of an Analytics page are all one height.

On some Analytics pages the KPI cards at the top did not all have the same height. Every
tab with a row of headline numbers is checked in Midnight and Daylight at 1366
and with Large text at 1024: the cards of a row share one height, nothing in a card is cut off,
a long value ends in an ellipsis instead of widening its card, and the page never scrolls
sideways. The row wraps into balanced lines when the cards do not fit side by side.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from tests.unit.application.library_analytics_support import varied_library

from beatneat.application.library_analytics import (
    METRICS,
    TABS,
    MetricResult,
    MetricRow,
    MetricSeries,
)
from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.app import load_user_settings
from beatneat.ui.charts import MAX_TILE_COLUMNS, StatRow
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme

VARIANTS = (
    ("midnight", "medium", 1366, 768),
    ("light", "medium", 1366, 768),
    ("midnight", "large", 1024, 768),
)
KPI_TABS = {"overview", "collection", "lengths", "genres", "health", "changes"}


@pytest.fixture
def seeded(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    varied_library(engine, tmp_path, tracks=240)
    with engine.begin() as connection:
        # A library whose genres are mostly the junk "BadMusic" (a long caption on Genres).
        connection.execute(text("UPDATE inventory_records SET genre = 'BadMusic' WHERE id % 5 < 3"))
    factory = create_session_factory(engine)
    LibraryStatisticsService(factory).take("daily")
    return factory


@pytest.fixture
def application(qtbot: Any) -> Any:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    original = app.styleSheet()
    yield app
    app.setStyleSheet(original)


def _settle() -> None:
    for _ in range(5):
        QCoreApplication.processEvents()


def assert_one_height(row: StatRow, where: str) -> None:
    """One height per row, nothing cut off."""

    heights = [tile.height() for tile in row.tiles]
    assert row.tiles and len(set(heights)) == 1, (where, row.metric_id, heights)
    for tile in row.tiles:
        wanted = tile.heightForWidth(tile.width())
        assert tile.height() >= wanted, (where, row.metric_id, tile.label.text(), wanted)
        assert tile.value.width() <= tile.contentsRect().width(), (where, tile.label.text())


@pytest.mark.parametrize(("theme", "size", "width", "height"), VARIANTS)
def test_every_kpi_row_has_cards_of_one_height(
    qtbot: Any,
    seeded: sessionmaker[Session],
    application: QApplication,
    theme: str,
    size: str,
    width: int,
    height: int,
) -> None:
    application.setStyleSheet(stylesheet_for_theme(theme, size))
    settings = load_user_settings(seeded).model_copy(update={"theme": theme, "font_size": size})
    window = MainWindow(seeded, user_settings=settings)
    qtbot.addWidget(window)
    window.resize(width, height)
    window.show()
    checked: set[str] = set()
    try:
        window.navigation.setCurrentRow(Workspace.ANALYTICS)
        workspace = window.analytics_workspace
        for tab in TABS:
            if not any(METRICS[metric].form == "stats" for metric in tab.metrics):
                continue
            workspace.show_tab(tab.tab)
            _settle()
            page = workspace.page(tab.tab)
            assert page.stat_rows, tab.tab
            for row in page.stat_rows.values():
                assert_one_height(row, f"{tab.tab} {theme} {size} {width}")
            assert page.horizontalScrollBar().maximum() == 0, tab.tab
            checked.add(tab.tab)
    finally:
        window.close()
    assert checked == KPI_TABS


def _result(rows: list[MetricRow]) -> MetricResult:
    return MetricResult(
        metric="library_kpis",
        title="Library at a glance",
        form="stats",
        unit="tracks",
        source="library",
        filtered=True,
        series=(MetricSeries("value", "Tracks"),),
        rows=tuple(rows),
    )


def test_a_row_wraps_into_balanced_lines_and_keeps_one_height(qtbot: Any) -> None:
    rows = [
        MetricRow("tracks", "Tracks", (18_402.0,), unit="tracks"),
        MetricRow("albums", "Albums", (1_402.0,), unit="albums"),
        MetricRow(
            "space",
            "Space the extra copies use when you keep the largest copy",
            (31_000_000.0,),
            unit="bytes",
        ),
        MetricRow(
            "freed",
            "Space freed",
            (0.0,),
            unit="bytes",
            detail="From the removals whose receipt recorded the file's size.",
        ),
        MetricRow("time", "Playing time", (37_778_425.0,), unit="seconds"),
        MetricRow("long", "A very long value", (123_456_789_012_345.0,), unit="tracks"),
    ]
    row = StatRow("library_kpis")
    qtbot.addWidget(row)
    row.set_result(_result(rows))
    row.show()
    for width in (1400, 900, 520, 330):
        row.resize(width, 400)
        _settle()
        columns = row.columns()
        assert 2 <= columns <= MAX_TILE_COLUMNS
        # Balanced: no line is emptier than it has to be (6 tiles: 6, 3 + 3 or 2 + 2 + 2).
        assert columns in {6, 3, 2}, (width, columns)
        lines = math.ceil(len(rows) / columns)
        assert row.layout().rowCount() >= lines  # type: ignore[union-attr]
        assert_one_height(row, f"width {width}")
    assert row.columns() == 2
    # The long value keeps its text and offers it in full; it never widens the tile.
    long_value = row.tiles[-1].value
    assert long_value.text() == "123,456,789,012,345"
    row.resize(250, 400)
    _settle()
    assert long_value.elided() and long_value.toolTip() == "123,456,789,012,345"
    assert_one_height(row, "width 250")


def test_a_wider_row_takes_more_columns_and_stays_even(qtbot: Any) -> None:
    rows = [MetricRow(f"k{index}", f"Figure {index}", (float(index),)) for index in range(5)]
    row = StatRow("length_kpis")
    qtbot.addWidget(row)
    row.set_result(_result(rows))
    row.show()
    row.resize(1600, 300)
    _settle()
    assert row.columns() == 5
    assert_one_height(row, "five across")
    row.resize(600, 300)
    _settle()
    # Five tiles that do not fit side by side: 3 + 2, not 4 + 1.
    assert row.columns() in {3, 2}
    assert_one_height(row, "two lines")
