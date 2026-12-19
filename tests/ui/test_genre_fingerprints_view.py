"""Fingerprints: the wheel, the cards beside it, the search and the pinned cards."""

import math
import threading
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QToolButton
from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.genre_history_support import Track, build_library

from beatneat.domain.genre_fingerprints import FINGERPRINT_SPOKES, WHEEL_FAMILIES
from beatneat.ui.genres_fingerprints import (
    ARTISTS_SHOWN,
    FingerprintKey,
    spoke_length,
    wheel_shape,
)
from beatneat.ui.genres_rows import RowButton
from beatneat.ui.genres_time_data import GenreHistorySource


def _songs(artist: str, album: str, *genres: tuple[str, ...]) -> list[Track]:
    return [
        Track(artist, None, album, f"{album} {n}", 1990 + n, names, number=n)
        for n, names in enumerate(genres, 1)
    ]


TRACKS = [
    *_songs("Loud", "First", *[("Hard Rock",)] * 8, *[("Punk",)] * 4),
    *_songs("Louder", "Second", *[("Hard Rock",)] * 6, *[("Punk",)] * 5),
    *_songs("Plain", "Third", *[("Rock",)] * 10),
    *_songs("Guitars", "Fourth", *[("Indie Rock",)] * 7, ("Grunge",), ("Blues",)),
    *_songs("Players", "Fifth", *[("Swing",)] * 4, *[("Bebop",)] * 3, ("Blues",)),
    *_songs("Players", "Night Songs", *[("Blues",)] * 3),
    *_songs("Singers", "Sixth", *[("Vocal",)] * 4, *[("Dance-Pop",)] * 2),
    *_songs("Carols", "Seventh", *[("Christmas",)] * 5),
    # Thirty artists with one song each, so the board has more than it shows.
    *(track for n in range(30) for track in _songs(f"One {n:02d}", f"Single {n:02d}", ("Punk",))),
]


@pytest.fixture
def prints(tmp_path: Path, qtbot: Any) -> Any:
    factory, _ids = build_library(tmp_path, TRACKS)
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.resize(1500, 950)
    section.show_view("fingerprints")
    section.activateWindow()
    qtbot.waitUntil(section.isActiveWindow)
    return section, section.card("fingerprints").content


def _click(chart: Any, name: str) -> None:
    target = next(t for t in chart.targets() if t.pick is not None and t.pick.label == name)
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())


def _cards(chart: Any) -> list[str]:
    return [chart._artists[target.column].name for target in chart.targets()]


# ---- the wheel ----------------------------------------------------------------------------
def test_spokes_grow_with_the_square_root_from_an_inner_circle_to_the_rim() -> None:
    inner, rim = spoke_length(0.0), spoke_length(1.0)
    assert 0 < inner < rim * 0.25
    assert spoke_length(0.25) == pytest.approx(inner + (rim - inner) / 2)
    assert spoke_length(0.25) > rim / 2
    assert rim > 44 * 0.85  # the whole diameter, up to the family's arc


def test_each_family_has_its_sector_with_neighbouring_spokes() -> None:
    shape = wheel_shape(FINGERPRINT_SPOKES, WHEEL_FAMILIES)
    sector = math.tau / 7
    assert [family for family, _first, _last in shape.sectors] == list(WHEEL_FAMILIES)
    assert shape.sectors[0][1] == -sector / 2  # Rock is centred at the top
    assert shape.spokes[1] == 0.0
    for index, spoke in enumerate(FINGERPRINT_SPOKES):
        place = WHEEL_FAMILIES.index(spoke.family)
        assert abs(shape.spokes[index] - place * sector) <= sector / 4 + 1e-9
        assert shape.spoke_at(shape.spokes[index]) == index
        assert shape.family_at(shape.spokes[index]) == place


def test_a_fingerprint_reaches_the_rim_and_fills_its_familys_arc(prints: Any) -> None:
    _own, view = prints
    chart = view.chart
    names = [spoke.label for spoke in chart.figure.spokes]
    assert "Rock" not in names and {"Hard Rock", "Punk", "Indie Rock"} <= set(names)
    target = next(t for t in chart.targets() if t.pick.label == "Plain")
    unit = chart._diameter / 2 / 44
    tip = chart._pointer_tooltip(target.column, target.centre - QPointF(0, 41.5 * unit))
    assert tip.startswith("<b>Rock, all styles 100%") or "100" in tip
    middle = chart._pointer_tooltip(target.column, target.centre)
    assert middle.startswith("<b>Other or no genres 0")
    image = chart.grab().toImage()
    ratio = image.devicePixelRatio()
    arc = chart.colours(chart.figure.families).family("rock")
    sector = math.tau / 7
    for angle in (-sector * 0.3, 0.0, sector * 0.3):
        at = target.centre + QPointF(math.sin(angle), -math.cos(angle)) * 41.5 * unit
        colour = image.pixelColor((at * ratio).toPoint())
        assert abs(colour.red() - arc.red()) < 40 and abs(colour.blue() - arc.blue()) < 40


# ---- the cards beside the board -------------------------------------------------------------
def test_the_card_names_every_family_and_states_the_scale(prints: Any) -> None:
    _own, view = prints
    key = view.findChild(FingerprintKey)
    assert key.isVisible()
    assert key.names()[:2] == ["Rock", "Pop"] and "Jazz" in key.names()
    assert key.accessibleDescription().startswith("Rock at the top, then clockwise Pop")
    area = key.rect()
    boxes = [box for _name, box in key.labels()]
    assert all(area.contains(box.toAlignedRect()) for box in boxes)
    assert not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1 :])
    words = view.how_text.text()
    assert "Rock at the top and the rest clockwise" in words
    assert "Long spokes in one sector: a one-genre artist" in words
    assert "square root" in words and "25 %" in words


def test_most_like_lists_five_artists_to_choose_from(prints: Any) -> None:
    section, view = prints
    chart = view.chart
    assert view.closest_title.text() == "Most like the selected"
    assert "Select one artist" in view.closest_note.text()
    _click(chart, "Loud")
    assert view.closest_title.text() == "Most like Loud"
    rows = [row for row in view.closest.findChildren(RowButton) if row.isVisible()]
    assert len(rows) == 5 and rows[0].name == "Louder"
    percent = [float(row.value.removesuffix(" %")) for row in rows]
    assert percent == sorted(percent, reverse=True) and percent[0] > 90
    assert rows[0].accessibleName() == f"Louder, {rows[0].value} alike"
    rows[0].click()
    assert [pick.label for pick in section.selection.picks()] == ["Louder"]
    assert view.closest_title.text() == "Most like Louder"


def test_no_likeness_says_why(prints: Any) -> None:
    _own, view = prints
    _click(view.chart, "Carols")
    assert "too few to compare" in view.closest_note.text()
    assert not view.closest.isVisible()
    _click(view.chart, "Plain")
    assert "have a style beyond their family's name" in view.closest_note.text()
    assert view.closest.isVisible()


def test_the_cards_stand_beside_the_board_or_below_it(prints: Any, qtbot: Any) -> None:
    section, view = prints
    assert view.side.geometry().left() >= view.board.geometry().right()
    section.resize(1000, 950)
    qtbot.waitUntil(lambda: view.side.geometry().top() >= view.board.geometry().bottom())
    for label in view.findChildren(QLabel):
        if label.isVisible():
            assert label.mapTo(view, QPoint(label.width(), 0)).x() <= view.width() + 1


def test_the_selection_panel_names_the_likest_while_their_card_is_below(
    prints: Any, qtbot: Any
) -> None:
    section, body = prints
    _click(body.chart, "Loud")
    qtbot.waitUntil(lambda: section.show_button.isEnabled())
    assert "Most like" not in section.panel.detail.text()  # the card beside the board says it
    section.resize(1000, 950)
    qtbot.waitUntil(lambda: "Most like: Louder" in section.panel.detail.text())
    section.resize(1500, 950)
    qtbot.waitUntil(lambda: "Most like" not in section.panel.detail.text())


def test_show_more_adds_artists_to_the_board(prints: Any) -> None:
    section, view = prints
    chart = view.chart
    assert len(chart.targets()) == ARTISTS_SHOWN
    assert view.more.isVisible() and view.more.text() == "Show 13 more artists"
    reads = len(section.timings)
    view.more.click()
    assert len(chart.targets()) == 37 and not view.more.isVisible()
    assert len(section.timings) == reads
    # The table has every artist either way.
    assert len(chart.table_model().rows) == 37


# ---- the search -----------------------------------------------------------------------------
def _find(view: Any, qtbot: Any, text: str) -> None:
    view.search.setFocus()
    view.search.clear()
    QTest.keyClicks(view.search, text)
    qtbot.waitUntil(lambda: view.search._answered == text, timeout=5000)


def test_the_search_groups_artists_albums_and_songs(prints: Any, qtbot: Any) -> None:
    _own, view = prints
    search = view.search
    _find(view, qtbot, "night")
    assert search.panel.isVisible()
    assert not search.headings["artists"].isVisible()
    assert search.headings["albums"].isVisible() and search.headings["songs"].isVisible()
    rows = search.rows()
    assert (rows[0].name, rows[0].detail, rows[0].value) == ("Night Songs", "Players", "3 tracks")
    assert rows[1].detail == "Players · Night Songs"
    window = search.window()
    assert window.rect().contains(search.panel.geometry())
    # Down goes into the answers, Up from the first one and Esc go back.
    QTest.keyClick(search, Qt.Key.Key_Down)
    assert rows[0].hasFocus()
    QTest.keyClick(rows[0], Qt.Key.Key_Down)
    assert rows[1].hasFocus() and search.panel.isVisible()
    QTest.keyClick(rows[1], Qt.Key.Key_Up)
    QTest.keyClick(rows[0], Qt.Key.Key_Up)
    assert search.hasFocus()
    QTest.keyClick(search, Qt.Key.Key_Escape)
    assert not search.panel.isVisible() and search.text() == "night"
    _find(view, qtbot, "zzz")
    assert "Nothing found for zzz" in search.note.text()


def test_an_artist_album_or_song_is_pinned_first_and_selected(prints: Any, qtbot: Any) -> None:
    section, view = prints
    chart = view.chart
    _find(view, qtbot, "one 29")
    QTest.keyClick(view.search, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: _cards(chart)[0] == "One 29")
    assert view.search.text() == "" and not view.search.panel.isVisible()
    assert [pick.label for pick in section.selection.picks()] == ["One 29"]
    assert view.closest_title.text() == "Most like One 29"
    # An album has a fingerprint of its own, labelled as an album.
    _find(view, qtbot, "night songs")
    view.search.rows()[0].click()
    qtbot.waitUntil(lambda: _cards(chart)[:2] == ["Night Songs", "One 29"])
    album = chart._artists[0]
    assert album.kind == "album" and chart._third_line(album) == "Album by Players"
    assert [pick.kind for pick in section.selection.picks()] == ["pinned album"]
    qtbot.waitUntil(lambda: section.show_button.text() == "Show 3 tracks")
    assert section.panel.detail.text() == "3 tracks · album by Players"
    assert view.closest.findChildren(RowButton)[0].name == "Players"
    # A song pins its artist and marks the spokes of the song's genres.
    _find(view, qtbot, "fourth 7")
    view.search.rows()[0].click()
    qtbot.waitUntil(lambda: _cards(chart)[0] == "Guitars")
    card = chart._artists[0]
    assert [chart.figure.spokes[i].label for i in card.song_spokes] == ["Indie Rock"]
    assert chart._third_line(card) == "Marked: Fourth 7"
    assert _cards(chart).count("Guitars") == 1
    # Pins stay through a change of the sort, and each has its remove button.
    view.sort.set_value("similarity")
    assert _cards(chart)[:3] == ["Guitars", "Night Songs", "One 29"]
    buttons = [b for b in chart.findChildren(QToolButton) if b.isVisible()]
    assert [b.accessibleName() for b in buttons] == [
        "Remove Guitars",
        "Remove Night Songs",
        "Remove One 29",
    ]
    assert all(b.width() >= 24 and b.height() >= 24 for b in buttons)
    buttons[1].click()
    qtbot.waitUntil(lambda: _cards(chart)[:2] == ["Guitars", "One 29"])
    chart.setFocus()
    QTest.keyClick(chart, Qt.Key.Key_Home)
    QTest.keyClick(chart, Qt.Key.Key_Delete)
    qtbot.waitUntil(lambda: _cards(chart)[0] == "One 29")


def test_a_pin_stays_when_the_years_leave_it_without_songs(prints: Any, qtbot: Any) -> None:
    from beatneat.domain.analytics import AnalyticsFilters

    section, view = prints
    _find(view, qtbot, "night songs")
    QTest.keyClick(view.search, Qt.Key.Key_Return)
    chart = view.chart
    qtbot.waitUntil(lambda: _cards(chart)[0] == "Night Songs")
    section.set_filters(AnalyticsFilters(year_from=1995, year_to=2005))
    qtbot.waitUntil(lambda: chart._artists[0].tracks == 0)
    assert _cards(chart)[0] == "Night Songs"
    assert chart._third_line(chart._artists[0]) == "None in these years or filters"
    assert not chart.grab().isNull()


def test_searching_for_the_selected_artist_keeps_it_selected(prints: Any, qtbot: Any) -> None:
    section, view = prints
    _click(view.chart, "Loud")
    _find(view, qtbot, "loud")
    QTest.keyClick(view.search, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(view.chart.pinned()) == 1)
    assert [pick.label for pick in section.selection.picks()] == ["Loud"]
    assert view.closest_title.text() == "Most like Loud"


@pytest.mark.parametrize("leave", ["escape", "elsewhere", "another view"])
def test_answers_never_open_after_the_box_was_left(prints: Any, qtbot: Any, leave: str) -> None:
    section, view = prints
    search = view.search
    for waits in ("typing", "searching"):
        search.setFocus()
        search.clear()
        QTest.keyClicks(search, "night")
        if waits == "searching":  # asked, and the answers come after leaving
            answers = section.source.find_music("night", section._filters)
            search.blockSignals(True)
            search._search()
            search.blockSignals(False)
            assert search.panel.isVisible()
        if leave == "escape":
            QTest.keyClick(search, Qt.Key.Key_Escape)
        elif leave == "elsewhere":
            view.chart.setFocus()
        else:
            section.show_view("keywheel")
        qtbot.wait(20)
        if waits == "searching":
            search.set_matches("night", answers)
        qtbot.wait(350)
        assert not search.panel.isVisible()
        section.show_view("fingerprints")
    # Typing again searches as before.
    _find(view, qtbot, "night songs")
    assert search.panel.isVisible()


def test_a_failed_search_says_so_and_can_be_tried_again(prints: Any, qtbot: Any) -> None:
    section, view = prints
    works = section.source.find_music

    def fails(*_args: Any, **_years: Any) -> Any:
        raise RuntimeError("no reply")

    section.source.find_music = fails
    view.search.setText("night")
    view.search._search()
    qtbot.waitUntil(section.error_banner.isVisible)
    assert "no reply" in section.error_label.text() and not view.search.panel.isVisible()
    assert view.chart.has_figure()
    section.source.find_music = works
    section._failure.retry()
    qtbot.waitUntil(lambda: view.search._answered == "night")
    assert not section.error_banner.isVisible() and view.search.panel.isVisible()


@pytest.mark.parametrize("first_fails", [False, True])
def test_off_the_window_thread_only_the_latest_search_is_answered(
    prints: Any, qtbot: Any, first_fails: bool
) -> None:
    section, view = prints
    works = section.source.find_music
    begun, release = threading.Event(), threading.Event()
    asked: list[str] = []
    window = threading.get_ident()

    def slow(text: str, *args: Any, **years: Any) -> Any:
        assert threading.get_ident() != window
        asked.append(text)
        if text == "nig":
            begun.set()
            release.wait(10)
            if first_fails:
                raise RuntimeError("no reply")
        return works(text, *args, **years)

    section.source.find_music = slow
    section._background = lambda: True
    view.search.setText("nig")
    view.search._search()
    assert "Searching for nig" in view.search.note.text()
    assert begun.wait(10)
    for later in ("night", "night songs"):
        view.search.setText(later)
        view.search._search()
    # Enter before the answers chooses the first of them once they are there.
    QTest.keyClick(view.search, Qt.Key.Key_Return)
    release.set()
    qtbot.waitUntil(lambda: _cards(view.chart)[0] == "Night Songs", timeout=10_000)
    assert asked == ["nig", "night songs"]
    assert not section.error_banner.isVisible()


@pytest.mark.parametrize("size", ["medium", "large"])
@pytest.mark.parametrize("theme", ["midnight", "light"])
def test_nothing_is_cut_in_any_theme_or_large_text(
    prints: Any, qtbot: Any, theme: str, size: str
) -> None:
    from beatneat.ui.theme import stylesheet_for_theme

    section, view = prints
    section.setStyleSheet(stylesheet_for_theme(theme, font_size=size))
    section.resize(1080, 800)
    _find(view, qtbot, "night")
    _click(view.chart, "Loud")
    qtbot.wait(100)
    key = view.key_wheel
    assert all(key.rect().contains(box.toAlignedRect()) for _name, box in key.labels())
    for label in view.findChildren(QLabel):
        if label.isVisible() and label.text():
            assert label.height() >= label.heightForWidth(label.width()) - 1, label.text()
