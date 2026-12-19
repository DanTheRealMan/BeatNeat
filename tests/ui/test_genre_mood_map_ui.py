"""Mouse and keyboard can select the same mood box in the normal Genre explorer."""

from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.unit.application.genre_history_support import build_library
from tests.unit.application.test_genre_mood_map import _measure

from beatneat.domain.mood_map import COLUMNS, ROWS
from beatneat.ui.genres_mood_map import MoodTempoChart
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import GenresTimeSection
from beatneat.ui.theme import stylesheet_for_theme


@pytest.mark.parametrize("theme", ["light", "midnight"])
def test_mouse_and_keyboard_select_the_same_exact_range(
    qtbot: Any, tmp_path: Path, theme: str
) -> None:
    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.25, energy=-0.3)
    section = GenresTimeSection(GenreHistorySource(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    section.setStyleSheet(stylesheet_for_theme(theme))
    section.resize(1080, 680)
    section.show()
    section.shown()
    section.show_view("moodtempo")
    chart = section.chart("moodtempo")
    assert isinstance(chart, MoodTempoChart)
    assert chart.map_figure is not None and chart.map_figure.tracks == 1
    assert not chart.grab().isNull()

    def centre(x: int, y: int) -> Any:
        cell = (x, y)
        return ((chart._cell_point(cell) + chart._cell_point(cell, far=True)) / 2).toPoint()

    boxes = []
    chart.box_requested.connect(boxes.append)
    start, finish = centre(0, 0), centre(COLUMNS - 1, ROWS - 1)
    QTest.mousePress(chart, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseRelease(chart, Qt.MouseButton.LeftButton, pos=finish)
    assert len(boxes) == 1
    assert chart.map_figure.selection is not None
    assert chart.map_figure.selection.tracks == 1
    assert "1 artist" in section.panel.detail.text()

    section.clear_button.click()
    assert not section.selection.picks()
    # The keyboard goes on where the pointer was: the box's far corner.
    chart.setFocus()
    QTest.keyClick(chart, Qt.Key.Key_Space)
    for _ in range(COLUMNS - 1):
        QTest.keyClick(chart, Qt.Key.Key_Left)
    for _ in range(ROWS - 1):
        QTest.keyClick(chart, Qt.Key.Key_Down)
    QTest.keyClick(chart, Qt.Key.Key_Return)
    assert len(boxes) == 2 and boxes[0] == boxes[1]
    assert chart.map_figure.selection is not None
    assert chart.map_figure.selection.tracks == 1

    section.set_mode("moodtempo", "intensity")
    assert chart.map_figure is not None and chart.map_figure.axis == "intensity"
    section.set_mode("moodtempo", "grid")
    assert chart.map_figure is None and chart.has_figure()


@pytest.mark.parametrize(("theme", "size"), [("midnight", "medium"), ("light", "large")])
def test_all_coincident_family_centres_keep_separate_labels(
    qtbot: Any, tmp_path: Path, theme: str, size: str
) -> None:
    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.25, energy=-0.3)
    section = GenresTimeSection(GenreHistorySource(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    section.setStyleSheet(stylesheet_for_theme(theme, font_size=size))
    section.resize(1080, 680)
    section.show()
    section.shown()
    section.show_view("moodtempo")
    chart = section.chart("moodtempo")
    assert isinstance(chart, MoodTempoChart) and chart.map_figure is not None
    original = chart.map_figure.centres[0]
    labels = (
        "Rock",
        "Metal",
        "Pop",
        "Electronic",
        "Hip hop",
        "Soul & R&B",
        "Jazz & blues",
        "Folk & country",
        "Classical",
        "Latin & world",
    )
    centres = tuple(
        replace(original, family=str(index), label=label) for index, label in enumerate(labels)
    )
    chart.set_figure(replace(chart.map_figure, centres=centres))
    assert not chart.grab().isNull()
    assert len(chart._centre_labels) == len(labels)
    assert all(chart._plot.contains(box) for box in chart._centre_labels)
    assert all(not a.intersects(b) for a, b in combinations(chart._centre_labels, 2))


def test_mood_cells_use_the_same_bounds_at_every_width_and_include_each_song_once(qtbot, tmp_path):
    from tests.unit.application.genre_history_support import Track, library_count

    from beatneat.application.genre_history import reads

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track("Example", None, "Test", f"Track {tempo}", 1980, ("Rock",), bpm=tempo)
            for tempo in (1, 40, 129, 130, 131, 220, 900)
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0, energy=0.4)
    chart = MoodTempoChart()
    qtbot.addWidget(chart)
    figure = reads.read_mood_map(factory)
    chart.set_figure(figure)
    boxes = []
    chart.box_requested.connect(boxes.append)
    for width in range(700, 1301):
        chart.resize(width, 411)
        chart._relayout()
        chart._send((0, 0), (30, ROWS - 1))
    assert len(set(boxes)) == 1
    assert boxes[0].bpm_max < 130
    last = COLUMNS - 1
    for low, high, n in (
        (0, 30, 3),
        (31, last, 4),
        (0, last, 7),
        (0, 0, 2),
        (last, last, 2),
    ):
        chart._send((high, ROWS - 1), (low, 0))
        selection = reads.read_mood_map(factory, box=boxes[-1]).selection
        assert (
            selection.tracks
            == n
            == sum(cell.tracks for cell in figure.cells if low <= cell.column <= high)
        )
        assert library_count(factory, [selection.mark]) == n


def test_cursor_names_each_field_and_never_opens_a_different_family(qtbot, tmp_path):
    from beatneat.application.genre_history import reads

    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.25, energy=-0.3)
    _measure(factory, ids[2], valence=0.5, energy=0.35)
    chart = MoodTempoChart()
    qtbot.addWidget(chart)
    chart.resize(720, 460)
    chart.set_figure(reads.read_mood_map(factory))
    chart.show()
    chart.setFocus()
    opened = []
    chart.opened.connect(opened.append)
    assert chart.map_figure.note in chart.accessibleDescription()
    assert "arrow keys" in chart.accessibleDescription()
    QTest.keyClick(chart, Qt.Key.Key_Right)
    text = chart.accessibleDescription()
    assert "BPM" in text and "0 tracks" in text and "dark" in text.lower()
    rect = chart._focus_rect(chart.targets()[0])
    assert rect.contains(chart._cell_point((1, 0)))
    QTest.keyClick(chart, Qt.Key.Key_Return)
    assert not opened
    QTest.keyClick(chart, Qt.Key.Key_Home)
    QTest.keyClick(chart, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    assert chart.focus_index() == 1
    second = chart.targets()[1].pick
    assert second.label in chart.accessibleDescription()
    QTest.keyClick(chart, Qt.Key.Key_Return)
    assert opened == [second]
    cell = chart.map_figure.cells[0]
    point = chart._cell_point((cell.column, cell.row))
    far = chart._cell_point((cell.column, cell.row), far=True)
    QTest.mouseMove(chart, ((point + far) / 2).toPoint())
    assert "1 track" in chart._cell_words((cell.column, cell.row))

    from tests.ui.test_v0864_played_in_ui import _section

    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("moodtempo")
    section.table_button.click()
    table = section.card("moodtempo").table
    table.setFocus()
    table.setCurrentIndex(table.model().index(0, 0))
    QTest.keyClick(table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex().row() == 1 and len(section.selection) == 2


def test_tagged_mood_with_no_numeric_axes_opens_the_grid_with_a_reason(qtbot, tmp_path):
    from tests.ui.test_v0864_played_in_ui import _section
    from tests.unit.application.genre_history_support import Track

    factory, _ = build_library(
        tmp_path, (Track("Artist", None, "Test", "Title", 1990, ("Rock",), bpm=120, mood="Upbeat"),)
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("moodtempo")
    chart = section.chart("moodtempo")
    assert section.mode("moodtempo") == "grid"
    assert chart.map_figure is None and chart.has_figure()
    assert (
        "Measure the mood in Tools > Mood to see the map."
        in section.card("moodtempo").figure_note.text()
    )
    assert any(row[0][0] == "Upbeat" for row in chart.table_model().rows)


@pytest.mark.parametrize("change", ["filter", "basis", "mode"])
def test_a_new_mood_scope_discards_the_previous_box_and_table_row(qtbot, tmp_path, change):
    from tests.ui.test_v0864_played_in_ui import _section

    from beatneat.domain.analytics import AnalyticsFilters

    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.3, energy=-0.4)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("moodtempo")
    chart = section.chart("moodtempo")
    chart._send((0, 0), (COLUMNS - 1, ROWS - 1))
    assert section.selection.picks()
    if change == "filter":
        section.set_filters(AnalyticsFilters(year_from=1977))
    elif change == "basis":
        section.set_basis("added")
    else:
        section.set_mode("moodtempo", "intensity")
    assert not section.selection.picks()
    assert section._mood_box is None and section._pending_mood_box is None
    assert chart.map_figure.selection is None
    assert all(row[0][0] != "Selected box" for row in chart.table_model().rows)


@pytest.mark.parametrize("change", ["range_while_drawing", "family"])
def test_new_range_or_family_cannot_restore_a_stale_box(qtbot, tmp_path, monkeypatch, change):
    from tests.ui.test_v0864_played_in_ui import _section

    factory, ids = build_library(tmp_path)
    _measure(factory, ids[0], valence=0.3, energy=-0.4)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("moodtempo")
    chart = section.chart("moodtempo")
    if change == "range_while_drawing":
        with monkeypatch.context() as patch:
            patch.setattr(section, "load_current", lambda: None)
            chart._send((0, 0), (COLUMNS - 1, ROWS - 1))
            assert section._pending_mood_box is not None
        section.set_year_range(1977, 2000)
    else:
        chart._send((0, 0), (COLUMNS - 1, ROWS - 1))
        section.selection.select_only(chart.targets()[0].pick)
    assert section._mood_box is None and section._pending_mood_box is None
    assert chart.map_figure.selection is None
    assert all(row[0][0] != "Selected box" for row in chart.table_model().rows)


def test_mood_family_colours_match_every_other_figure_after_filtering(qtbot, tmp_path, monkeypatch):
    from tests.unit.application.genre_history_support import Track

    from beatneat.application.genre_history import reads
    from beatneat.domain.analytics import AnalyticsFilters
    from beatneat.ui.genres_time_data import colour_order

    styles = ("Pop", "Electronic", "Hip Hop", "Latin", "Soul", "Jazz", "Rock")
    factory, ids = build_library(
        tmp_path,
        tuple(
            Track("A", None, "B", style, 1970 + i, (style,), bpm=120, key="Am")
            for i, style in enumerate(styles)
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0.2, energy=0.4)
    source = GenreHistorySource(lambda: factory)
    monkeypatch.setattr(source, "_plays", lambda *_args: ())
    chart = MoodTempoChart()
    qtbot.addWidget(chart)
    chart.resize(900, 620)
    chart.show()
    expected = colour_order(reads.read_series(factory).families)
    colours = chart.colours(expected)
    slots = []
    original = chart.colours

    def record_order(families):
        slots.append(families)
        return original(families)

    monkeypatch.setattr(chart, "colours", record_order)
    for filters in (AnalyticsFilters(), AnalyticsFilters(year_from=1974)):
        for other in (
            source.fact_grid(filters, "mood"),
            source.fact_grid(filters, "key"),
            source.fingerprints(filters),
            source.owned_played(filters, "families"),
        ):
            assert other.families == expected
        figure = source.mood_map(filters, "brightness")
        assert figure.centres and len(figure.centres) < len(expected)
        chart.set_figure(figure)
        slots.clear()
        assert not chart.grab().isNull()
        entries = {name: colour for name, colour, _ in chart.legend_entries()}
        patterns = chart.legend_patterns()
        assert slots and all(order == expected for order in slots)
        for centre in figure.centres:
            assert entries[centre.label] == colours.family(centre.family)
            assert patterns[centre.label] == colours.pattern(centre.family)
