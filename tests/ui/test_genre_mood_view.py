"""The Mood and tempo view: the map's words, the switch for energy, the card of the selected box
and the ring of one style."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel
from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.genre_history_support import Track, build_library
from tests.unit.application.test_genre_mood_map import _measure

from beatneat.domain.mood_map import COLUMNS, ROWS
from beatneat.ui.genres_mood_map import shade_of
from beatneat.ui.genres_mood_view import DensityKey, MoodTempoView
from beatneat.ui.genres_rows import RowButton
from beatneat.ui.genres_time_charts import Pick
from beatneat.ui.genres_time_data import GenreHistorySource

# Genres, year, tempo, brightness and energy of each invented song.
SONGS = (
    (("Rock", "Hard Rock"), 1980, 124.0, 0.3, 0.2),
    (("Rock",), 1982, 126.0, 0.3, 0.2),
    (("Hard Rock",), 1984, 130.0, 0.35, -0.02),
    (("Pop",), 1986, 128.0, 0.4, 0.2),
    (("Disco",), 1978, 110.0, 0.2, 0.15),
    (("Disco",), 1979, 114.0, 0.4, 0.15),
    (("Jazz",), 1960, 90.0, -0.3, 0.0),
    (("Jazz",), 1961, None, -0.3, 0.0),
)


@pytest.fixture
def mood(tmp_path: Path, qtbot: Any) -> Any:
    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Album", f"Song {i}", year, genres, bpm=bpm)
            for i, (genres, year, bpm, _bright, _energy) in enumerate(SONGS)
        ),
    )
    for record, (_genres, _year, _bpm, bright, energy) in zip(ids, SONGS, strict=True):
        _measure(factory, record, valence=bright, energy=energy)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.resize(1500, 900)
    section.show_view("moodtempo")
    qtbot.wait(50)
    view = section.card("moodtempo").content
    assert isinstance(view, MoodTempoView)
    return section, view


def _drag(view: MoodTempoView, first: tuple[int, int], last: tuple[int, int]) -> None:
    chart = view.chart
    QTest.qWait(20)  # laid out, as before a person could drag

    def middle(cell: tuple[int, int]) -> QPoint:
        return ((chart._cell_point(cell) + chart._cell_point(cell, far=True)) / 2).toPoint()

    QTest.mousePress(chart, Qt.MouseButton.LeftButton, pos=middle(first))
    QTest.mouseRelease(chart, Qt.MouseButton.LeftButton, pos=middle(last))


def _offers(section: Any, tracks: int) -> bool:
    """Whether the Selection panel offers exactly ``tracks`` once they are counted."""

    words = f"Show {tracks:,} " + ("track" if tracks == 1 else "tracks")
    for _turn in range(100):
        if section.show_button.text() == words:
            return True
        QTest.qWait(20)
    return False


def _bright_box(view: MoodTempoView) -> None:
    """122 to 132 BPM, the bright half."""

    _drag(view, (27, 9), (31, ROWS - 1))


def _shown(view: MoodTempoView, name: str) -> list[str]:
    labels = [label for label in view.side.findChildren(QLabel, name) if label.isVisible()]
    return [label.text() for label in labels]


def _rows(view: MoodTempoView) -> list[RowButton]:
    return [row for row in view.families.findChildren(RowButton) if row.isVisible()]


def test_the_card_tells_what_the_selected_box_holds(mood: Any) -> None:
    section, view = mood
    opened: list[object] = []
    section.drill_requested.connect(opened.append)
    assert _shown(view, "genresMoodTitle") == ["Selected box"]
    assert "Drag a box" in _shown(view, "genresMoodHint")[0]
    assert not _shown(view, "genresMoodHeading") and not _rows(view)

    _bright_box(view)
    assert _shown(view, "genresMoodHeading") == ["122 to 132 BPM, bright"]
    assert _shown(view, "genresMoodCount") == ["4 tracks · 4 artists · mostly 1980 to 1984"]
    assert not _shown(view, "genresMoodHint")
    assert [(row.name, row.value) for row in _rows(view)] == [("Rock", "75%"), ("Pop", "25%")]
    assert _rows(view)[0].accessibleName() == "Rock, 75% of the box, 3 tracks"
    assert all(row.height() >= 24 for row in _rows(view))
    # The card says when a song has a word.
    assert _shown(view, "genresMoodChip") == ["Upbeat 100%"]
    assert any("both clear" in words for words in _shown(view, "genresMoodNote"))
    # The Selection panel doesn't say it all again while the card stands beside the map.
    assert section.panel.detail.text() == "4 tracks · 4 artists · mostly 1980 to 1984"
    assert _offers(section, 4)
    assert not opened  # a drag only selects


def test_songs_without_a_mood_word_are_counted_too() -> None:
    from beatneat.application.genre_history.mood_map import MoodMapSelection
    from beatneat.domain.genre_marks import GenreMark
    from beatneat.domain.mood_map import map_extent
    from beatneat.ui.genres_mood_map import mood_shares

    def shares(tracks: int, *moods: tuple[str, int]) -> list[tuple[str, float]]:
        mark = GenreMark("mood_box", group=map_extent("brightness").encoded())
        return mood_shares(
            MoodMapSelection(map_extent("brightness"), mark, tracks, 1, None, (), moods)
        )

    assert shares(10, ("Upbeat", 2), ("Calm", 1)) == [
        ("Upbeat", 0.2),
        ("Calm", 0.1),
        ("No clear mood", 0.7),
    ]
    assert shares(4, ("Tense", 4)) == [("Tense", 1.0)]
    assert shares(4) == [("No clear mood", 1.0)]


def test_a_family_of_the_box_is_chosen_and_given_back(mood: Any) -> None:
    section, view = mood
    opened: list[object] = []
    section.drill_requested.connect(opened.append)
    _bright_box(view)
    rock = _rows(view)[0]
    rock.setFocus()
    QTest.keyClick(rock, Qt.Key.Key_Return)
    assert section.panel.summary.text() == "Rock, 122 to 132 BPM, bright"
    assert section.panel.detail.text() == "3 tracks · 75% of the box"
    assert _offers(section, 3)
    # The box stays on the map and in the card, with its family marked.
    assert view.chart.shown_box() is not None and _rows(view)[0].selected
    assert _rows(view)[0].accessibleDescription() == "Selected"
    _rows(view)[0].click()
    assert section.panel.summary.text() == "122 to 132 BPM, bright"
    assert _offers(section, 4) and not _rows(view)[0].selected
    assert not opened


def test_the_selection_panel_names_the_boxs_largest_styles(mood: Any, qtbot: Any) -> None:
    section, view = mood
    _bright_box(view)
    qtbot.waitUntil(lambda: bool(section.panel.styles.rows()))
    assert [(row[0], row[1]) for row in section.panel.styles.rows()] == [("Hard Rock", 2)]
    _rows(view)[1].click()  # Pop, which has no style of its own here
    qtbot.wait(200)
    assert section.panel.styles.rows() == []


def test_an_empty_box_says_so(mood: Any) -> None:
    section, view = mood
    _drag(view, (COLUMNS - 5, 1), (COLUMNS - 2, 4))
    assert _shown(view, "genresMoodHeading") == ["162 to 170 BPM, dark"]
    assert _shown(view, "genresMoodCount") == ["No tracks in this box."]
    assert not _rows(view) and not section.selection.picks()


def test_a_selected_dot_fills_the_card_too(mood: Any) -> None:
    section, view = mood
    target = next(t for t in view.chart.targets() if t.pick.label == "Jazz & blues")
    QTest.mouseClick(view.chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())
    assert [pick.label for pick in section.selection.picks()] == ["Jazz & blues"]
    assert _shown(view, "genresMoodTitle") == ["Selected centre"]
    assert _shown(view, "genresMoodHeading") == ["Jazz & blues"]
    assert _shown(view, "genresMoodCount") == ["1 track · centre at 90.0 BPM"]
    tip = view.chart.tooltip_html(target.column)
    assert "1 track" in tip and "Click to select" in tip


@pytest.mark.parametrize("width", [1000, 1500])
def test_the_map_says_what_its_corners_and_ticks_stand_for(
    mood: Any, qtbot: Any, width: int
) -> None:
    section, view = mood
    section.resize(width, 820)
    qtbot.wait(100)
    chart = view.chart
    assert [words for words, _box in chart.corners()] == [
        "Slow and bright",
        "Slow and dark",
        "Fast and bright",
        "Fast and dark",
    ]
    ticks = dict(chart.ticks())
    assert {"Under 70", "100", "120", "140", "170+"} <= set(ticks)
    boxes = list(ticks.values())
    assert all(box.left() >= 0 and box.right() <= chart.width() for box in boxes)
    assert not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1 :])
    # The dots are named where they stand: the key has the shades only, and no legend is below.
    key = view.findChild(DensityKey)
    assert key is not None and key.isVisible() and not key.grab().isNull()
    assert not section.card("moodtempo").legend.isVisible()
    line = chart._line()
    for target, label in zip(chart.targets(), chart._centre_labels, strict=True):
        assert abs(label.center().y() - target.centre.y()) <= 2 * line, target.pick.label
    note = section.card("moodtempo").figure_note
    assert note.text().startswith("7 tracks with a mood reading and a tempo, 88% of 8.")
    assert note.mapTo(section, QPoint(0, 0)).y() < view.mapTo(section, QPoint(0, 0)).y()


def test_the_fullest_fields_have_the_strongest_shade_and_every_song_shows() -> None:
    shades = [shade_of(share)[0] for share in (0.001, 0.05, 0.12, 0.2, 0.33, 0.6, 0.61, 1.0)]
    assert shades == [0, 0, 0, 1, 2, 2, 3, 3]
    assert 0.5 < shade_of(0.0001)[1] < shade_of(0.1)[1] <= 1.0


def test_energy_takes_the_place_of_the_tempo(mood: Any) -> None:
    section, view = mood
    switch = section.across_switch
    assert switch.isVisible() and switch.value() == "tempo"
    _bright_box(view)
    section.set_mode("moodtempo", "intensity")
    switch.button("energy").click()
    # The energy is the calm to intense reading: with it across, the map is Bright or dark.
    assert section.mode("moodtempo") == "brightness" and section.mode_switch.value() == "brightness"
    figure = view.chart.map_figure
    assert (figure.across, figure.tracks) == ("energy", 8)  # also the song without a tempo
    assert not section.selection.picks() and view.chart.shown_box() is None
    assert view.chart.corners()[0][0] == "Calm and bright"
    assert [words for words, _box in view.chart.ticks()] == ["Calm", "Intense"]
    _drag(view, (0, 0), (14, 6))
    assert _shown(view, "genresMoodHeading") == ["Calm, dark"]
    assert _offers(section, 2)
    section.table_button.click()
    table = section.card("moodtempo").table
    assert table.heading(1) == "Energy" and table.cell_text(1, 0) == "Jazz & blues, in the box"
    section.table_button.click()
    # Calm or intense and Grid go by tempo.
    section.mode_switch.button("intensity").click()
    assert switch.value() == "tempo" and view.chart.map_figure.across == "tempo"
    assert not section.selection.picks()
    switch.button("energy").click()
    section.mode_switch.button("grid").click()
    assert switch.value() == "tempo" and view.chart.map_figure is None
    assert not view.head.isVisible() and not view.side.isVisible()
    section.show_view("keywheel")
    assert not switch.isVisible()


def test_one_style_is_ringed_on_the_map(mood: Any) -> None:
    section, view = mood
    chart = view.chart
    families = len(chart.targets())
    QTest.keyClicks(view.style_box, "disco")
    QTest.keyClick(view.style_box, Qt.Key.Key_Return)
    assert view.style_box.text() == "Disco" and len(chart.targets()) == families + 1
    ring = chart.targets()[-1]
    assert ring.pick.label == "Disco" and ring.pick.tracks == 2
    assert not chart.grab().isNull()
    chart.picked.emit(ring.pick, False)
    assert _offers(section, 2)
    assert _shown(view, "genresMoodCount") == ["2 tracks · centre at 112.0 BPM"]
    # It stays through another map, and a map without its songs says so.
    section.set_mode("moodtempo", "intensity")
    assert chart.targets()[-1].pick.label == "Disco"
    section.set_year_range(1980, 1990)
    assert "No track on this map" in view.style_note.text()
    section.set_year_range(None)
    assert not view.style_note.text() and chart.targets()[-1].pick.label == "Disco"
    view.style_box.clear()
    assert len(chart.targets()) == families
    QTest.keyClicks(view.style_box, "polka")
    QTest.keyClick(view.style_box, Qt.Key.Key_Return)
    assert "No track on this map" in view.style_note.text()


def test_a_narrow_window_puts_the_card_below_the_map(mood: Any, qtbot: Any) -> None:
    section, view = mood
    _bright_box(view)
    assert view.beside() and view.side.x() > view.map.x()
    height = view.chart.height()
    section.resize(1000, 760)
    qtbot.wait(100)
    assert not view.beside() and view.side.y() > view.map.y()
    # The card is out of sight down there: the Selection panel has the families and moods.
    detail = section.panel.detail.text()
    assert "Rock 75%, Pop 25%" in detail and "Moods: Upbeat 100%" in detail
    assert view.chart.height() >= 300
    # The map keeps its height when the selection goes.
    before = view.chart.height()
    section.clear_button.click()
    qtbot.wait(50)
    assert view.chart.height() == before
    section.resize(1500, 900)
    qtbot.wait(100)
    assert view.beside() and view.chart.height() == height


@pytest.mark.parametrize("size", [(1000, 760), (1500, 900)])
def test_the_card_never_cuts_its_words(mood: Any, qtbot: Any, size: tuple[int, int]) -> None:
    section, view = mood
    section.resize(*size)
    _bright_box(view)
    qtbot.wait(100)
    for child in (*view.side.findChildren(QLabel), *_rows(view)):
        if child.isVisible():
            corner = child.mapTo(view.side, QPoint(child.width(), child.height()))
            assert corner.y() <= view.side.height(), child.objectName()
            assert corner.x() <= view.side.width(), child.objectName()
            if isinstance(child, QLabel) and child.wordWrap():
                assert child.heightForWidth(child.width()) <= child.height(), child.text()


def test_the_grid_names_its_tempo_bands_whole_in_a_narrow_window(mood: Any, qtbot: Any) -> None:
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFontMetricsF

    section, view = mood
    section.set_mode("moodtempo", "grid")
    section.resize(1000, 760)
    qtbot.wait(100)
    chart = view.chart
    metrics = QFontMetricsF(chart._small_font())
    flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
    for target in chart.targets()[:4]:
        words = chart.figure.label(chart.figure.columns[target.column], "column")
        room = QRectF(target.rect.left(), 0, target.rect.width(), chart._line() * 1.9)
        needed = metrics.boundingRect(room, flags, words)
        assert needed.width() <= room.width() and needed.height() <= target.rect.top(), words


def _click(view: MoodTempoView, label: str) -> None:
    """A real click in the middle of a dot or a ring."""

    target = next(t for t in view.chart.targets() if t.pick and t.pick.label == label)
    QTest.mouseClick(view.chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())


@pytest.mark.parametrize("start", ["tempo", "energy"])
def test_another_map_lets_go_of_the_selected_centre(mood: Any, start: str) -> None:
    """Each map counts its own songs for a family, so an old centre is no selection on the new
    dot: one Jazz song has no tempo and is on the energy map only."""
    section, view = mood
    other, here, there = ("energy", 1, 2) if start == "tempo" else ("tempo", 2, 1)
    if start == "energy":
        section.across_switch.button("energy").click()
    _click(view, "Jazz & blues")
    assert _offers(section, here)
    section.across_switch.button(other).click()
    assert not section.selection.picks() and not section.show_button.isEnabled()
    assert view.chart.shown_centre() is None
    assert _shown(view, "genresMoodTitle") == ["Selected box"]
    _click(view, "Jazz & blues")
    assert _offers(section, there)
    ((mark,),) = [pick.marks for pick in section.selection.picks()]
    assert mark == next(dot.mark for dot in view.chart.map_figure.centres if dot.family == "jazz")


def test_the_other_mood_and_the_grid_let_go_of_a_centre_too(mood: Any) -> None:
    section, view = mood
    for mode in ("intensity", "grid"):
        section.set_mode("moodtempo", "brightness")
        _click(view, "Jazz & blues")
        assert section.selection.picks()
        section.mode_switch.button(mode).click()
        assert not section.selection.picks(), mode


def test_a_selection_from_another_view_stays_when_the_map_changes(mood: Any) -> None:
    section, _view = mood
    section.show_view("keywheel")
    other = Pick(("fact", "elsewhere"), "Elsewhere", 3, {"kind": "library"})
    section.selection.select_only(other)
    section.show_view("moodtempo")
    section.across_switch.button("energy").click()
    assert section.selection.picks() == [other]


@pytest.fixture
def crowded(tmp_path: Path, qtbot: Any) -> Any:
    """Disco's ring a few pixels from its family's dot, which counts every song."""

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Album", f"Song {i}", 1980, genres, bpm=bpm)
            for i, (genres, bpm) in enumerate(
                ((("Disco",), 119), (("Electronic",), 121), (("Electronic",), 120))
            )
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0.3, energy=0.15)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.resize(1500, 900)
    section.show_view("moodtempo")
    qtbot.wait(50)
    view = section.card("moodtempo").content
    QTest.keyClicks(view.style_box, "Disco")
    QTest.keyClick(view.style_box, Qt.Key.Key_Return)
    qtbot.wait(20)
    return section, view


def test_a_click_takes_the_nearest_centre(crowded: Any) -> None:
    section, view = crowded
    opened: list[Any] = []
    section.drill_requested.connect(opened.append)
    dot, ring = view.chart.targets()
    assert 4 < abs(ring.centre.x() - dot.centre.x()) < 12  # both squares hold both centres
    assert dot.rect.contains(ring.centre) and ring.rect.contains(dot.centre)
    _click(view, "Disco")
    assert section.panel.summary.text() == "Disco" and _offers(section, 1)
    _click(view, "Electronic")
    assert section.panel.summary.text() == "Electronic" and _offers(section, 3)
    assert not opened
    QTest.mouseDClick(view.chart, Qt.MouseButton.LeftButton, pos=ring.centre.toPoint())
    assert [drill["label"] for drill in opened] == ["Disco"]
    assert "Disco" in view.chart.tooltip_html(view.chart._target_at(ring.centre))


def test_dots_in_one_place_give_the_one_painted_on_top_and_the_keyboard_the_rest(
    crowded: Any,
) -> None:
    from dataclasses import replace

    section, view = crowded
    chart = view.chart
    figure = chart.map_figure
    (dot,), style = figure.centres, figure._styles[0]
    chart.set_figure(replace(figure, _styles=(replace(style, bpm=dot.bpm, value=dot.value),)))
    below, top = chart.targets()
    assert below.centre == top.centre
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=top.centre.toPoint())
    assert [pick.label for pick in section.selection.picks()] == ["Disco"]
    section.clear_button.click()
    chart.setFocus()
    chosen = []
    for key in (Qt.Key.Key_Home, Qt.Key.Key_End):
        QTest.keyClick(chart, key)
        QTest.keyClick(chart, Qt.Key.Key_Space)
        chosen.append([pick.label for pick in section.selection.picks()])
        QTest.keyClick(chart, Qt.Key.Key_Space)
    assert chosen == [["Electronic"], ["Disco"]]


@pytest.mark.parametrize("across", ["tempo", "energy"])
@pytest.mark.parametrize(
    "cells",
    [
        ((0, 3), (0, 28)),
        ((COLUMNS - 1, 3), (COLUMNS - 1, 28)),
        ((26, 3), (26, 28)),
        ((3, ROWS - 1), (40, ROWS - 1)),
        ((3, 0), (40, 0)),
        ((0, 0), (COLUMNS - 1, ROWS - 1)),
    ],
)
def test_the_outline_stays_where_the_drag_was(mood: Any, across: str, cells: Any) -> None:
    """Also in the outer columns and rows, which hold everything beyond the map's span."""
    section, view = mood
    chart = view.chart
    section.across_switch.button(across).click()
    _drag(view, *cells)
    first, last = chart._cell_box(*cells)
    outline = chart.box_outline()
    assert outline.width() >= 8 and outline.height() >= 8
    assert outline.left() == pytest.approx(first.x()) and outline.right() == pytest.approx(last.x())
    assert outline.bottom() == pytest.approx(first.y()) and outline.top() == pytest.approx(last.y())


def test_songs_without_a_tempo_are_pointed_to_energy(tmp_path: Path, qtbot: Any) -> None:
    factory, ids = build_library(
        tmp_path,
        tuple(Track(f"Artist {i}", None, "Album", f"Song {i}", 1980, ("Pop",)) for i in range(2)),
    )
    for record in ids:
        _measure(factory, record, valence=0.3, energy=0.2)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("moodtempo")
    assert section.mode("moodtempo") == "grid"
    note = section.card("moodtempo").figure_note.text()
    assert "no tempo" in note and "Choose Energy" in note and "Measure the mood" not in note
    section.across_switch.button("energy").click()
    assert section.chart("moodtempo").map_figure.tracks == 2


def test_the_selection_panel_counts_one_track_as_one(mood: Any) -> None:
    section, view = mood
    _click(view, "Jazz & blues")
    assert _offers(section, 1)
    assert section.panel.detail.text().startswith("1 track · centre at")


def test_a_style_too_long_to_open_is_ringed_but_offers_nothing(tmp_path: Path, qtbot: Any) -> None:
    endless = "q" * 1_025
    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(f"Artist {i}", None, "Album", f"Song {i}", 1980, genres, bpm=110 + 10 * i)
            for i, genres in enumerate(((endless,), ("Disco",)))
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0.3, energy=0.2)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.resize(1000, 760)
    section.show_view("moodtempo")
    qtbot.wait(50)
    view = section.card("moodtempo").content
    chart = view.chart
    view.mark_style(endless)
    ring = chart.targets()[-1]
    assert ring.pick is None and chart._centre_labels[-1].width() <= chart._plot.width() / 2
    assert "1 track" in chart.tooltip_html(len(chart.targets()) - 1)
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=ring.centre.toPoint())
    assert not section.selection.picks() and not chart.grab().isNull()
    section.table_button.click()
    section.table_button.click()
    _click(view, "Electronic")
    assert _offers(section, 1)
    view.mark_style("Disco")
    _click(view, "Disco")
    assert section.panel.summary.text() == "Disco" and _offers(section, 1)
