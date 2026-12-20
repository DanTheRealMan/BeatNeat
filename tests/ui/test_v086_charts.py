"""0.8.6: the chart widgets (``ui/charts.py``) follow the design system's chart rules.

Series wear chart_1, chart_2, chart_3 in order and the rest chart_other (never amber or a state
colour); bars are at most 24 px thick with a 2 px surface gap between touching marks; a legend
appears for two or more series only; every mark has a tooltip with its exact value, the keyboard
moves between marks and opens one; every chart has a table view and a CSV export; and text sizes
follow the widget's font (the Text size setting).
"""

from __future__ import annotations

import csv
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QHeaderView, QWidget

from beatneat.application.library_analytics import (
    MetricResult,
    MetricRow,
    MetricSeries,
    library_drill,
)
from beatneat.ui.charts import (
    BAR_MAX,
    SURFACE_GAP,
    ChartCard,
    ChartView,
    Meter,
    MeterList,
    StatRow,
    compact,
    counted,
    csv_rows,
    describe,
    drill_for,
    format_bytes,
    format_duration,
    format_percent,
    format_value,
    ink_on,
    legend_entries,
    nice_ticks,
)
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

_AMBER = {
    THEME_TOKENS[theme][key].upper()
    for theme in ("midnight", "light")
    for key in ("write_danger", "write_danger_hover", "write_text", "write_soft", "toast_write")
}
_STATES = {
    THEME_TOKENS[theme][key].upper() for theme in ("midnight", "light") for key in ("ok", "danger")
}


def _bars(form: str = "bars", *, other: bool = True) -> MetricResult:
    rows = [
        MetricRow("mp3", "MP3", (120.0,), drill=library_drill("format", "mp3", "MP3")),
        MetricRow("flac", "FLAC <b>", (30.0,), drill=library_drill("format", "flac", "FLAC")),
    ]
    if other:
        rows.append(MetricRow("none", "No extension", (10.0,), other=True))
    return MetricResult(
        metric="tracks_by_format",
        title="Files by format",
        form=form,  # type: ignore[arg-type]
        unit="tracks",
        source="library",
        filtered=True,
        series=(MetricSeries("value", "Tracks"),),
        rows=tuple(rows),
        total=160.0,
        drill_label="See tracks",
        drill={"kind": "library", "facet": None, "label": "Every track"},
    )


def _stacked(form: str = "stacked_columns") -> MetricResult:
    series = (
        MetricSeries("tags", "Tag writes", {"kind": "history", "tab": "file", "label": "File"}),
        MetricSeries("renames", "Renames"),
        MetricSeries("covers", "Covers"),
        MetricSeries("other", "Other", other=True),
    )
    rows = tuple(
        MetricRow(f"2026-{month:02d}", f"M{month}", (float(month), 2.0, 1.0, 0.5))
        for month in range(1, 7)
    )
    return MetricResult(
        metric="changes_by_month",
        title="Changes per month",
        form=form,  # type: ignore[arg-type]
        unit="changes",
        source="journals",
        filtered=False,
        series=series,
        rows=rows,
    )


def _view(qtbot: Any, result: MetricResult, *, width: int = 480, **kwargs: Any) -> ChartView:
    view = ChartView(**kwargs)
    qtbot.addWidget(view)
    view.setStyleSheet(stylesheet_for_theme("midnight"))
    view.resize(width, 300)
    view.set_result(result)
    view.show()
    qtbot.waitExposed(view)
    view.resize(width, view.sizeHint().height())
    return view


def test_numbers_are_written_as_the_design_system_writes_them() -> None:
    assert format_bytes(1_210_000_000_000) == "1.21 TB"
    assert format_bytes(412_000_000) == "412 MB"
    assert format_bytes(512) == "512 bytes"
    assert format_duration(237) == "3:57"
    assert format_duration(3_723) == "1:02:03"
    assert format_duration(4_330_800) == "1,203 h"
    assert format_percent(64.0) == "64%" and format_percent(8.66) == "8.7%"
    assert format_value(18_402, "tracks") == "18,402"
    assert format_value(None, "tracks") == "No value"
    assert counted(1, "tracks") == "1 track" and counted(3_000, "tracks") == "3,000 tracks"
    assert compact(20_000, "tracks") == "20K" and compact(2_000, "tracks") == "2,000"
    assert nice_ticks(209) == [0, 100, 200, 300]
    assert nice_ticks(0) == [0, 1]
    assert nice_ticks(11)[-1] >= 11


def test_bars_wear_chart_1_and_the_rest_chart_other_never_amber(qtbot: Any) -> None:
    view = _view(qtbot, _bars())
    marks = view.marks()
    assert len(marks) == 3
    tokens = THEME_TOKENS["midnight"]
    assert marks[0].colour == QColor(tokens["chart_1"])
    assert marks[1].colour == QColor(tokens["chart_1"])
    assert marks[2].colour == QColor(tokens["chart_other"])
    scale = max(0.8, view.fontMetrics().height() / 16.0)
    for mark in marks:
        assert mark.rect.height() <= BAR_MAX * scale + 0.01
        assert mark.rounded == "right"
        assert mark.colour.name().upper() not in _AMBER | _STATES
        # The hit target is bigger than the mark: the whole row.
        assert mark.target.height() >= max(24.0, mark.rect.height())
    # Longest first: MP3's bar is the longest.
    assert marks[0].rect.width() > marks[1].rect.width() > marks[2].rect.width()


def test_stacked_series_take_chart_1_2_3_then_other_with_a_surface_gap(qtbot: Any) -> None:
    view = _view(qtbot, _stacked())
    tokens = THEME_TOKENS["midnight"]
    expected = [tokens["chart_1"], tokens["chart_2"], tokens["chart_3"], tokens["chart_other"]]
    first_column = [mark for mark in view.marks() if mark.row == 0]
    assert [mark.colour for mark in first_column] == [QColor(value) for value in expected]
    for lower, upper in pairwise(first_column):
        assert lower.rect.top() - upper.rect.bottom() == pytest.approx(SURFACE_GAP, abs=0.01)
    assert first_column[-1].rounded == "top" and first_column[0].rounded == ""
    assert [label for label, _token, _line in legend_entries(_stacked())] == [
        "Tag writes",
        "Renames",
        "Covers",
        "Other",
    ]
    assert legend_entries(_bars()) == [], "one series needs no legend"
    # A segment of a series with a drill opens it; the series drill wins on stacked marks.
    assert drill_for(_stacked(), 0, 0) == {"kind": "history", "tab": "file", "label": "File"}


def test_segmented_bar_prints_shares_that_fit_and_legends_its_parts(qtbot: Any) -> None:
    result = MetricResult(
        metric="covers",
        title="Covers",
        form="segmented",
        unit="tracks",
        source="library",
        filtered=True,
        series=(MetricSeries("value", "Tracks"),),
        rows=(
            MetricRow("embedded", "Embedded cover", (80.0,)),
            MetricRow("reviewed", "Chosen", (1.0,)),
            MetricRow("none", "No cover", (19.0,), other=True),
        ),
        total=100.0,
    )
    view = _view(qtbot, result)
    marks = view.marks()
    assert [mark.rounded for mark in marks] == ["all", "all", "all"]
    assert marks[1].rect.left() - marks[0].rect.right() == pytest.approx(SURFACE_GAP, abs=0.01)
    labels = [text for _rect, text, role, _align in view._labels if role == "ink"]
    assert "80%" in labels and "1%" not in labels, "a part too narrow for its share prints none"
    assert [label for label, _token, _line in legend_entries(result)] == [
        "Embedded cover",
        "Chosen",
        "No cover",
    ]
    light = THEME_TOKENS["light"]
    assert ink_on(QColor(light["chart_3"])).name().upper() in {
        light["text"].upper(),
        light["accent_ink"].upper(),
    }


def test_lines_and_columns_label_only_a_few_points(qtbot: Any) -> None:
    rows = tuple(MetricRow(f"d{index}", f"D{index}", (float(index % 5),)) for index in range(30))
    for form in ("columns", "line", "area"):
        result = MetricResult(
            metric="m",
            title="Over time",
            form=form,  # type: ignore[arg-type]
            unit="tracks",
            source="snapshots",
            filtered=False,
            series=(MetricSeries("value", "Tracks"),),
            rows=rows,
        )
        view = _view(qtbot, result, width=520)
        values = [
            text for _rect, text, role, _align in view._labels if role == "text2" and text.isdigit()
        ]
        assert 1 <= len(values) <= 2, (form, values)
        # Every label sits inside the widget (nothing clipped at the edges).
        for rect, _text, _role, _align in view._labels:
            assert rect.left() >= 0 and rect.right() <= view.width() + 0.5, (form, rect)


def test_tooltips_lead_with_the_value_and_escape_labels(qtbot: Any) -> None:
    view = _view(qtbot, _bars())
    tip = view.tooltip_html(1)
    assert tip.startswith("<b>30 tracks · 18.8%</b>")
    assert "FLAC &lt;b&gt;" in tip and "<b>FLAC" not in tip
    assert "open" in tip.casefold()
    stacked = _view(qtbot, _stacked())
    tip = stacked.tooltip_html(0)
    for name in ("Tag writes", "Renames", "Covers", "Other"):
        assert name in tip, "one tooltip lists every series at that point"


def test_the_keyboard_moves_between_marks_and_opens_one(qtbot: Any) -> None:
    view = _view(qtbot, _bars())
    opened: list[tuple[int, int]] = []
    view.activated.connect(lambda row, series: opened.append((row, series)))
    view.setFocus()
    qtbot.waitUntil(view.hasFocus)
    assert view.focus_mark() == 0
    QTest.keyClick(view, Qt.Key.Key_Right)
    assert view.focus_mark() == 1
    QTest.keyClick(view, Qt.Key.Key_End)
    assert view.focus_mark() == 2
    QTest.keyClick(view, Qt.Key.Key_Home)
    QTest.keyClick(view, Qt.Key.Key_Return)
    assert opened == [(0, 0)]
    center = view.marks()[1].rect.center().toPoint()
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=center)
    assert opened[-1] == (1, 0)
    assert view.accessibleName() == "Files by format"
    description = view.accessibleDescription()
    assert "MP3: 120 tracks (75%)" in description


def test_text_size_scales_every_chart(qtbot: Any) -> None:
    heights = []
    for size in ("small", "large"):
        for result in (_bars(), _stacked()):
            view = _view(qtbot, result)
            view.setStyleSheet(stylesheet_for_theme("midnight", size))
            heights.append(view.sizeHint().height())
            # Every label fits inside the widget at this Text size.
            view.resize(480, view.sizeHint().height())
            for rect, _text, _role, _align in view._labels:
                assert rect.right() <= view.width() + 0.5 and rect.left() >= 0
    assert heights[2] > heights[0] and heights[3] > heights[1]


def test_card_toggles_its_table_exports_csv_and_png_and_drills(qtbot: Any, tmp_path: Path) -> None:
    saved: list[str] = []
    card = ChartCard(
        "tracks_by_format",
        "Files by format",
        save_path=lambda suggested, _filter: saved.append(suggested) or tmp_path / suggested,
    )
    qtbot.addWidget(card)
    card.resize(480, 400)
    card.set_result(_bars())
    card.show()
    assert not card.showing_table()
    card.table_button.click()
    assert card.showing_table() and card.table.rowCount() == 3
    assert card.table.item(0, 1).text() == "120" and card.table.item(0, 2).text() == "75%"
    # Every header sorts and every column resizes (the table contract); a sorted row still
    # opens its own drill-down.
    header = card.table.horizontalHeader()
    assert header.isSortIndicatorShown() and header.sectionsClickable()
    assert all(
        header.sectionResizeMode(column) == QHeaderView.ResizeMode.Interactive
        for column in range(card.table.columnCount())
    )
    card.table.sortItems(1, Qt.SortOrder.AscendingOrder)
    assert [card.table.item(row, 0).text() for row in range(3)] == [
        "No extension",
        "FLAC <b>",
        "MP3",
    ]
    table_drills: list[Any] = []
    card.drill_requested.connect(table_drills.append)
    card.table.setCurrentCell(1, 0)
    QTest.keyClick(card.table, Qt.Key.Key_Return)
    assert table_drills[-1]["facet"] == {"dimension": "format", "value": "flac"}
    card.drill_requested.disconnect()
    card.table_button.click()
    assert not card.showing_table()
    csv_path = card.export_csv()
    assert csv_path == tmp_path / "tracks_by_format.csv" and saved == ["tracks_by_format.csv"]
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["Files by format"]
    assert rows[1] == ["Item", "Key", "Tracks", "Share"]
    assert rows[2] == ["MP3", "mp3", "120", "0.7500"]
    png = card.export_png(tmp_path / "chart.png")
    assert png is not None and png.stat().st_size > 0
    drills: list[Any] = []
    card.drill_requested.connect(drills.append)
    card.view.activated.emit(0, 0)
    assert drills[-1]["facet"] == {"dimension": "format", "value": "mp3"}
    card.drill_button.click()
    assert drills[-1] == {"kind": "library", "facet": None, "label": "Every track"}
    card.set_loading(True)
    assert card.loading()
    card.set_result(_bars())
    assert not card.loading(), "a new result ends the dimmed frame"
    assert csv_rows(_stacked())[0] == ["Month", "Key", "Tag writes", "Renames", "Covers", "Other"]
    assert [
        widget for widget in card.findChildren(QWidget) if widget.property("kind") == "write"
    ] == []


def test_empty_figures_say_so_instead_of_drawing_nothing(qtbot: Any) -> None:
    result = MetricResult(
        metric="changes_by_week",
        title="Changes per week",
        form="columns",
        unit="changes",
        source="journals",
        filtered=False,
        series=(MetricSeries("value", "Changes"),),
        rows=(MetricRow("w", "W", (0.0,)),),
        note="No changes were applied in the last 12 weeks.",
    )
    view = _view(qtbot, result)
    assert view.marks() == []
    assert "No changes were applied" in describe(result)


def test_stat_tiles_and_meters_open_their_tracks(qtbot: Any) -> None:
    result = MetricResult(
        metric="library_kpis",
        title="Library at a glance",
        form="stats",
        unit="tracks",
        source="library",
        filtered=True,
        series=(MetricSeries("value", "Tracks"),),
        rows=(
            MetricRow(
                "tracks",
                "Tracks",
                (18_402.0,),
                {"kind": "library", "facet": None, "label": "Every track"},
                unit="tracks",
            ),
            MetricRow("size", "Size", (1.21e12,), None, unit="bytes"),
        ),
    )
    row = StatRow("library_kpis")
    qtbot.addWidget(row)
    row.set_result(result)
    assert [tile.value.text() for tile in row.tiles] == ["18,402", "1.21 TB"]
    drills: list[Any] = []
    row.drill_requested.connect(drills.append)
    row.show()
    row.tiles[0].setFocus()
    QTest.keyClick(row.tiles[0], Qt.Key.Key_Return)
    assert drills and drills[0]["label"] == "Every track"
    meters = MeterList()
    qtbot.addWidget(meters)
    meters.resize(400, 200)
    meters.set_meters([Meter("identified", "Identified", 64.0, "Up 2.1 points in 7 days.")])
    opened: list[str] = []
    meters.activated.connect(opened.append)
    meters.show()
    QTest.mouseClick(meters, Qt.MouseButton.LeftButton, pos=meters.visual_rect(0).center())
    assert opened == ["identified"]
    assert "Identified: 64%." in meters.accessibleDescription()
    assert "<b>64%</b>" in meters.tooltip_html(0)
    assert QPointF(0, 0) is not None
