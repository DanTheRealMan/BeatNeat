"""Owned & played: the slope chart and the release-year strip side by side, and year ranges."""

import csv
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history.plays import SourcePlays
from beatneat.ui.genres_release_strip import axis_start, peak_years, shade_steps
from beatneat.ui.genres_time_charts import spread_labels
from beatneat.ui.genres_time_data import GenreHistorySource


class Copy:
    source = "jriver"
    label = "JRiver"

    def __init__(self, plays: dict[int, int]) -> None:
        self.plays = plays

    def read(self, _factory: Any, _ids: Any) -> SourcePlays:
        return SourcePlays(self.plays)


def _songs() -> tuple[Track, ...]:
    songs = [
        Track(f"Artist {i % 4}", None, f"Album {i}", f"Song {i}", 1960 + i % 30, ("Rock",))
        for i in range(300)
    ]
    songs += [
        Track("Quintet", None, "Set", f"Tune {i}", 1960 + i % 10, ("Jazz",)) for i in range(20)
    ]
    songs.append(Track("Nobody", None, "Odd", "Stray", 1800, ("Rock",)))
    songs.append(Track("Nobody", None, "Odd", "Dateless", None, ("Rock",)))
    return tuple(songs)


@pytest.fixture
def board(tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    factory, ids = build_library(tmp_path, _songs())
    # Rock only: twice the songs released 1970 to 1975, and the stray and the dateless one.
    plays = {
        record: 1 + (i % 4 == 1) * 4 for i, record in enumerate(ids[:300]) if 10 <= i % 30 <= 15
    }
    plays[ids[-2]] = plays[ids[-1]] = 1
    data = GenreHistorySource(lambda: factory)
    monkeypatch.setattr(data, "_plays", lambda *_args, **_kw: (Copy(plays),))
    section = _section(qtbot, data)
    section.resize(1500, 900)
    section.show_view("played")
    QApplication.processEvents()
    view = section.card("played").content
    section.factory, section.played = factory, plays
    return section, view


def _drag(strip: Any, row: int, first: int, last: int, *, release: bool = True) -> None:
    start = strip.field_rect(row, first).center().toPoint()
    end = strip.field_rect(row, last).center().toPoint()
    QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=start)
    for step in range(1, 5):
        QTest.mouseMove(strip, start + (end - start) * step / 4)
    if release:
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=end)


def _rock(strip: Any) -> int:
    return next(i for i, row in enumerate(strip.rows()) if row.key == "rock")


# ---- what the strip is drawn from --------------------------------------------------------------
def test_a_few_stray_early_years_do_not_stretch_the_axis() -> None:
    years = {1800: 2, 1911: 1, 1953: 40, 1957: 300, 1980: 900, 2020: 500}
    assert axis_start(years) == 1953
    # Two ordinary songs are no strays, nor is a year close to the rest.
    assert axis_start({1900: 1, 2024: 1}) == 1900
    assert axis_start({1955: 1, 1960: 5_000}) == 1955
    assert axis_start({}) is None


def test_shades_follow_the_amounts_so_small_counts_stay_apart() -> None:
    assert shade_steps([1] * 5 + [2, 3, 4, 5, 60]) == (2, 4, 50)
    assert shade_steps([1, 1, 1]) == ()
    assert shade_steps([]) == ()


def test_the_most_played_span_is_the_shortest_run_with_a_third_of_the_plays() -> None:
    plays = {1970: 1.0, 1977: 4.0, 1978: 5.0, 1990: 6.0, 2000: 7.0}
    assert peak_years(plays) == (1977, 1978)
    assert peak_years({1999: 3.0}) == (1999, 1999)
    assert peak_years({}) is None


def test_labels_spread_apart_and_stay_inside() -> None:
    found = spread_labels([100.0, 101.0, 102.0, 300.0, 299.0], 16, 0, 310)
    ordered = sorted(found)
    assert all(b - a >= 15.99 for a, b in pairwise(ordered))
    assert ordered[0] >= 0 and ordered[-1] <= 310
    assert found[0] < found[1] < found[2] and found[4] < found[3]


# ---- both figures in one view ------------------------------------------------------------------
def test_both_figures_show_side_by_side_without_a_menu(board: Any) -> None:
    from PySide6.QtWidgets import QComboBox

    section, view = board
    assert view.chart.isVisible() and view.strip.isVisible()
    assert view.strip.mapTo(view, QPoint()).x() >= view.chart.geometry().right()
    assert not any(box.findText("Compare shares") >= 0 for box in view.findChildren(QComboBox))
    assert view.release_title.text() == "When the music you play was released"
    view.release_switch.button("owned").click()
    assert view.release_title.text() == "When the music you own was released"
    assert view.strip.mode() == "owned"
    view.period_box.button("last_12_months").click()
    assert section._play_period == "last_12_months" and view.strip.isVisible()


def test_a_narrow_window_stacks_them_and_never_scrolls_sideways(board: Any, qtbot: Any) -> None:
    section, view = board
    section.resize(900, 900)
    qtbot.waitUntil(
        lambda: view.strip.mapTo(view, QPoint()).y() >= view.chart.mapTo(view, QPoint()).y() + 100
    )
    assert section.scroll_area.horizontalScrollBar().maximum() == 0
    strip = view.strip
    assert all(t.rect.left() >= 0 and t.rect.right() <= strip.width() for t in strip.targets())


def test_the_slope_names_every_family_once_without_overlaps(board: Any) -> None:
    _, view = board
    left, right = view.chart.slope_labels()
    for boxes in (left, right):
        ordered = sorted(boxes, key=lambda box: box.top())
        assert len(ordered) == 2
        assert all(a.bottom() <= b.top() + 0.01 for a, b in pairwise(ordered))


def test_played_in_keeps_its_own_bars(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.genres_time_source import SyntheticGenresSource

    section = _section(qtbot, SyntheticGenresSource(scale=2_000))
    section.show_view("played")
    section.set_basis("played")
    view = section.card("played").content
    assert view.chart.isVisible() and not view.strip.isVisible()
    assert not view.release_switch.isVisible()


# ---- the axis ----------------------------------------------------------------------------------
def test_the_strip_opens_where_the_music_starts(board: Any) -> None:
    section, view = board
    strip = view.strip
    row = _rock(strip)
    assert strip.column_names()[:2] == ["Before 1960", "1960"]
    assert strip.column_names()[-1] == "No year"
    view.release_switch.button("owned").click()
    for column, count in ((0, 1), (1, 10), (len(strip.column_names()) - 1, 1)):
        pick = strip.range_pick(row, column, column)
        assert pick.tracks == count
        assert library_count(section.factory, pick.marks) == count
    assert "before 1960" in strip.range_pick(row, 0, 0).label
    assert "no release year" in strip.range_pick(row, 31, 31).label


def test_the_span_above_the_strip_names_the_years_played_most(board: Any) -> None:
    _, view = board
    assert view.strip.peak_text() == "Most played: 1971 to 1973"
    view.release_switch.button("owned").click()
    assert view.strip.peak_text().startswith("Most owned: 1960 to ")


def test_the_legend_says_what_each_shade_counts(board: Any) -> None:
    _, view = board
    words = [entry[0] for entry in view.strip.legend_entries()]
    assert all("play" in word for word in words)
    assert words[0].startswith("Under ") and words[-1].endswith("or more plays")


# ---- ranges ------------------------------------------------------------------------------------
def test_a_drag_selects_the_years_and_opens_exactly_the_played_songs(
    board: Any, qtbot: Any
) -> None:
    section, view = board
    strip = view.strip
    row = _rock(strip)
    _drag(strip, row, 1, 12)
    (pick,) = section.selection.picks()
    assert pick.label == "Rock, released 1960 to 1971, played at least once"
    assert section.panel.summary.text() == pick.label
    lines = section.panel.detail.text().splitlines()
    assert lines[0] == "Tracks owned: 120"
    assert lines[1] == "Played at least once: 20 (16.7%)"
    assert lines[2].startswith("Plays: ")
    assert lines[3].startswith("Most played: Artist ")
    qtbot.waitUntil(lambda: section.show_button.text() == "Show 20 tracks")
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    section.show_button.click()
    (tracks,) = opened[0]["played"].values()
    assert len(tracks) == 20 and set(tracks) <= set(section.played)


def test_the_owned_range_opens_every_owned_song(board: Any, qtbot: Any) -> None:
    section, view = board
    view.release_switch.button("owned").click()
    strip = view.strip
    _drag(strip, _rock(strip), 12, 1)  # right to left is the same range
    (pick,) = section.selection.picks()
    assert pick.label == "Rock, released 1960 to 1971"
    qtbot.waitUntil(lambda: section.show_button.text() == "Show 120 tracks")
    assert library_count(section.factory, pick.marks) == 120


def test_a_range_from_the_early_field_takes_the_strays_too(board: Any) -> None:
    section, view = board
    view.release_switch.button("owned").click()
    strip = view.strip
    _drag(strip, _rock(strip), 0, 2)
    (pick,) = section.selection.picks()
    assert pick.label == "Rock, released before 1962"
    assert pick.tracks == library_count(section.factory, pick.marks) == 21


def test_years_never_played_open_the_owned_songs(board: Any) -> None:
    section, view = board
    strip = view.strip
    jazz = next(i for i, row in enumerate(strip.rows()) if row.key == "jazz")
    _drag(strip, jazz, 1, 10)
    (pick,) = section.selection.picks()
    assert pick.tracks == 20 and pick.label == "Jazz & blues, released 1960 to 1969"
    assert "Played at least once: 0 (0%)" in section.panel.detail.text()


def test_the_switch_turns_the_selected_years_into_the_other_figure(board: Any, qtbot: Any) -> None:
    section, view = board
    strip = view.strip
    _drag(strip, _rock(strip), 1, 12)
    view.release_switch.button("owned").click()
    (pick,) = section.selection.picks()
    assert pick.label == "Rock, released 1960 to 1971" and pick.tracks == 120
    view.release_switch.button("played").click()
    (pick,) = section.selection.picks()
    assert pick.tracks == 20


def test_dragging_the_same_years_again_keeps_them_selected(board: Any) -> None:
    section, view = board
    strip = view.strip
    for _ in range(2):
        _drag(strip, _rock(strip), 1, 12)
        assert len(section.selection) == 1


def test_escape_cancels_a_drag(board: Any) -> None:
    section, view = board
    strip = view.strip
    _drag(strip, _rock(strip), 1, 12, release=False)
    assert "1960 to 1971" in strip.drag_text()
    QTest.keyClick(strip, Qt.Key.Key_Escape)
    QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
    assert not section.selection.picks()


def test_shift_and_the_arrows_select_years_from_the_keyboard(board: Any) -> None:
    section, view = board
    strip = view.strip
    strip.setFocus()
    strip.focus_field(_rock(strip), 11)
    for _ in range(2):
        QTest.keyClick(strip, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    (pick,) = section.selection.picks()
    assert pick.label == "Rock, released 1970 to 1972, played at least once"
    QTest.keyClick(strip, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    (pick,) = section.selection.picks()
    assert pick.label == "Rock, released 1970 to 1971, played at least once"
    assert "1970 to 1971" in strip.accessibleDescription()
    QTest.keyClick(strip, Qt.Key.Key_Escape)
    assert not section.selection.picks()


def test_a_field_names_its_year_songs_plays_and_artists(board: Any) -> None:
    _, view = board
    strip = view.strip
    row = _rock(strip)
    index = next(
        i
        for i, target in enumerate(strip.targets())
        if target.row == row and strip.column_names()[target.column] == "1971"
    )
    text = strip.tooltip_html(index)
    for part in ("Rock · 1971", "Tracks owned: 10", "Played at least once: 10 (100%)", "Plays: "):
        assert part in text
    assert "Most played: Artist 3" in text or "Most played: Artist 1" in text
    assert "<script" not in text


# ---- styles, the table and the CSV -------------------------------------------------------------
def test_styles_fill_the_strip_while_the_slope_stays_with_the_families(
    tmp_path: Path, qtbot: Any
) -> None:

    styles = [
        "Blues Rock",
        "Hard Rock",
        "Folk Rock",
        "Punk Rock",
        "Soft Rock",
        "Jazz",
        "Bebop",
        "Swing",
        "House",
        "Techno",
        "Trance",
        "Ambient",
        "Funk",
        "Soul",
        "Disco",
        "Reggae",
        "Ska",
        "Salsa",
        "Country",
        "Bluegrass",
        "Folk",
        "Opera",
        "Baroque",
        "Thrash Metal",
        "Death Metal",
        "Doom Metal",
        "Synth-Pop",
        "Dance-Pop",
    ]
    factory, _ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Album", f"{style} {n}", 1980, (style,))
            for i, style in enumerate(styles)
            for n in range(40 - i)
        ),
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("played")
    section.set_level("subgenres")
    view = section.card("played").content
    assert len(view.strip.rows()) == 24
    assert view.strip.rows()[0].label == styles[0].title() or view.strip.rows()[0].tracks == 40
    families = {row.label for row in view.chart.slope_rows()}
    assert "Rock" in families and "Blues Rock" not in families
    section.table_button.click()
    assert section.card("played").table.rowCount() == len(styles)


def test_the_table_gives_either_figure_and_the_csv_follows_it(board: Any, tmp_path: Path) -> None:
    section, view = board
    section.table_button.click()
    table = section.card("played").table
    assert table.rowCount() == 2 and table.heading(0) == "Family"
    assert view.table_switch.isVisible() and not view.strip.isVisible()
    view.table_switch.button("years").click()
    assert table.heading(0) == "Original release year"
    headings = [table.heading(i) for i in range(table.columnCount())]
    table.setCurrentIndex(table.model().index(1, 0))
    played = table._data.pick_at(
        next(r for r in range(table.rowCount()) if table.cell_text(r, 0) == "1970"),
        headings.index("Played at least once"),
    )
    assert played.label == "Rock, released 1970, played at least once"
    path = tmp_path / "years.csv"
    section.export_csv(path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[1][0] == "Original release year"
    assert "1800" in {row[0] for row in rows[2:]}


def test_the_figures_are_shaped_off_the_window_thread(board: Any) -> None:
    """Counting a range reads nothing: the figure already holds every year."""
    section, view = board
    calls: list[str] = []
    source = section.source
    source._read = lambda name, *args, **kw: calls.append(name)  # type: ignore[method-assign]
    strip = view.strip
    for last in range(2, 25):
        strip.range_pick(_rock(strip), 1, last)
    assert not calls
