"""Changing the play period refreshes the selected bars and their Library tracks."""

from types import SimpleNamespace

import pytest
from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.genre_history_support import build_library

from beatneat.application.genre_history.plays import PlexPlays
from beatneat.ui.genres_time_data import GenreHistorySource


@pytest.mark.parametrize("basis", ["played", "original"])
def test_selected_tracks_follow_the_period(tmp_path, qtbot, monkeypatch, basis):
    factory, ids = build_library(tmp_path)
    source = PlexPlays(tmp_path, "synthetic")

    def copy(self, _factory, _ids):
        picked = ids[:1] if self.since else ids[:2]
        return {record: SimpleNamespace(total=1, years={2025: 1}) for record in picked}, None, ""

    monkeypatch.setattr(PlexPlays, "_plays", copy)
    monkeypatch.setattr(PlexPlays, "version", lambda self, _factory: self.since)
    data = GenreHistorySource(lambda: factory)
    monkeypatch.setattr(data, "_plays", lambda *_args, **_kw: (source,))
    monkeypatch.setattr(data, "played_in_problem", lambda *_args: "")
    section = _section(qtbot, data)
    section.show_view("played")
    section.set_basis(basis)
    chart = section.chart("played")
    key = ("played", "2025", "rock") if basis == "played" else ("owned", "rock")

    def bar():
        return next(t.pick for t in chart.targets() if t.pick and t.pick.key == key)

    section._picked(bar(), True)
    first = section.selection.identity()
    section.card("played").content.period_box.setCurrentIndex(1)
    (selected,) = section.selection.picks()
    assert selected == bar()
    if basis == "played":
        assert selected.tracks == 1
        assert first != section.selection.identity()
        opened = []
        section.drill_requested.connect(opened.append)
        qtbot.waitUntil(lambda: section.show_button.isEnabled())
        section.show_button.click()
        qtbot.waitUntil(lambda: bool(opened))
        assert list(opened[0]["played"].values()) == [[ids[0]]]
    else:
        assert "1 played at least once" in selected.detail


def test_two_families_count_the_same_played_track_only_once(tmp_path, qtbot, monkeypatch):
    from tests.unit.application.genre_history_support import Track

    from beatneat.application.genre_history.plays import SourcePlays

    factory, ids = build_library(
        tmp_path, (Track("Example", None, "Example", "One", 1987, ("Rock", "Pop")),)
    )

    class Copy:
        source = "jriver"
        label = "JRiver"

        def read(self, _factory, _ids):
            return SourcePlays({ids[0]: 5})

    data = GenreHistorySource(lambda: factory)
    monkeypatch.setattr(data, "_plays", lambda *_args: (Copy(),))
    section = _section(qtbot, data)
    section.show_view("played")
    chart = section.chart("played")
    picks = [t.pick for t in chart.targets() if t.pick]
    assert len(picks) == 2
    section.selection.set_picks(picks)
    assert "1 played at least once" in section.panel.detail.text()
    assert "1 of 1" in chart.figure.note


def test_original_release_fields_have_exact_years_counts_and_library_marks(
    tmp_path, qtbot, monkeypatch
):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from tests.unit.application.genre_history_support import Track, library_count

    from beatneat.application.genre_history.plays import SourcePlays
    from beatneat.domain.genre_marks import YearSpan

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(
                "Example",
                None,
                "Example",
                f"Track {i}",
                year,
                ("Rock",),
                added=2024 if i < 4 else 2023,
            )
            for i, year in enumerate((1977, 1977, 1980, None, 1977, None))
        ),
    )

    class Copy:
        source = "jriver"
        label = "JRiver"

        def read(self, _factory, _ids):
            return SourcePlays({ids[0]: 5, ids[3]: 2})

    data = GenreHistorySource(lambda: factory)
    monkeypatch.setattr(data, "_plays", lambda *_args: (Copy(),))
    section = _section(qtbot, data)
    section.show_view("played")
    section.set_basis("added")
    section.set_year_range(2024, 2024)
    view = section.card("played").content
    chart = view.chart
    for mode in ("owned", "plays"):
        view.release_box.setCurrentIndex(view.release_box.findData(mode))
        targets = chart.targets()
        assert len(targets) == 3
        assert targets[1].column - targets[0].column == 3
        assert targets[2].rect.left() > targets[1].rect.right()
        assert "No year" in chart.tooltip_html(2)
        text = chart.tooltip_html(0)
        assert all(
            part in text for part in ("1977", "2 tracks", "1 played at least once", "5 plays")
        )
        assert "original release year" in chart.describe().lower()
        assert len(chart.legend_entries()) >= 2
        table = chart.table_model()
        for target, row, num in zip(targets, table.picks, (2, 1, 1), strict=True):
            assert target.pick == row[1]
            assert target.pick.tracks == num
            (mark,) = target.pick.marks
            assert (
                mark.kind == "cell"
                and mark.basis == "original"
                and mark.span == YearSpan(2024, 2024, "added")
            )
            assert library_count(factory, [mark]) == num
        chart.setFocus()
        QTest.keyClick(chart, Qt.Key.Key_Right)
        assert chart.focus_index() == 1
        assert not chart.grab().isNull()


def test_scrolling_a_large_release_map_paints_only_visible_rows(qtbot, monkeypatch):
    from PySide6.QtGui import QImage, QPainter

    from beatneat.ui.genres_extras import (
        OwnedPlayedChart,
        OwnedPlayedFigure,
        OwnedPlayedRowView,
        OwnedReleaseYear,
    )
    from beatneat.ui.genres_time_style import tokens_of

    rows = tuple(
        OwnedPlayedRowView(str(i), f"Style {i}", "rock", 1, 1 / 400, 2, 1 / 400, track_count=1)
        for i in range(400)
    )
    years = tuple(OwnedReleaseYear(1980, row.key, 1, 1, 2) for row in rows)
    chart = OwnedPlayedChart()
    qtbot.addWidget(chart)
    chart.resize(1000, 14000)
    chart.set_release_view("owned")
    figure = OwnedPlayedFigure(rows, release_years=years)
    # A figure can hold tens of thousands of fields. Only their projection to pixels
    # depends on the widget, never build a fresh list of hits on a resize or scroll.
    import beatneat.ui.genres_extras as extras

    with monkeypatch.context() as patch:

        def late_target(*args, **kwargs):
            raise AssertionError("A release target was created on the window thread")

        patch.setattr(extras, "Target", late_target)
        chart.set_figure(figure)
        chart._relayout_now()
    image = QImage(1000, 220, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    painter.translate(0, -6000)
    painter.setClipRect(0, 6000, 1000, 220)
    labels = []
    text = painter.drawText
    monkeypatch.setattr(
        painter, "drawText", lambda *args: (labels.append(args[-1]), text(*args))[-1]
    )
    try:
        chart._paint(painter, tokens_of(chart))
    finally:
        painter.end()
    assert 0 < len([value for value in labels if str(value).startswith("Style ")]) <= 10


def test_table_keeps_play_controls_and_exports_the_start_of_the_period(
    tmp_path, qtbot, monkeypatch
):
    from datetime import date

    from beatneat.application.genre_history import plays

    class Fixed(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 12)

    factory, ids = build_library(tmp_path)
    source = PlexPlays(tmp_path, "synthetic")
    monkeypatch.setattr(plays, "date", Fixed)
    monkeypatch.setattr(
        PlexPlays,
        "_plays",
        lambda *_args: ({ids[0]: SimpleNamespace(total=2, years={2025: 2})}, None, ""),
    )
    monkeypatch.setattr(PlexPlays, "version", lambda self, _f: self.since)
    data = GenreHistorySource(lambda: factory)
    monkeypatch.setattr(data, "_plays", lambda *_args: (source,))
    monkeypatch.setattr(data, "played_in_problem", lambda *_args: "")
    section = _section(qtbot, data)
    section.show_view("played")
    card = section.card("played")
    view = card.content
    view.release_box.setCurrentIndex(1)
    section.table_button.click()
    assert view.period_box.isVisible() and view.release_box.isVisible()
    view.period_box.setCurrentIndex(1)
    for basis in ("original", "played", "added"):
        section.set_basis(basis)
        assert view.chart.isHidden()
        assert not view.period_box.isHidden()
        assert view.release_box.isEnabled() == (basis != "played")
        if basis == "played":
            assert "Played in" in view.release_box.toolTip()
        else:
            assert view.release_box.currentData() == "owned"
        note = "Plays since 12 December 2025."
        assert card.figure_note.text().startswith(note)
        assert "0 plays in the selected library have no date" not in card.figure_note.text()
        path = tmp_path / f"table-{basis}.csv"
        section.export_csv(path)
        assert note in path.read_text(encoding="utf-8-sig")
    assert section._play_period == "last_12_months" and section._release_mode == "owned"
    section.show_view("fingerprints")
    section.card("fingerprints").content.sort.setCurrentIndex(1)
    assert section._fingerprint_sort == "similarity"


def test_large_text_has_room_for_the_longest_ownership_value(qtbot):
    from PySide6.QtGui import QFontMetricsF

    from beatneat.ui.genres_extras import OwnedPlayedChart, OwnedPlayedFigure, OwnedPlayedRowView
    from beatneat.ui.theme import stylesheet_for_theme

    chart = OwnedPlayedChart()
    qtbot.addWidget(chart)
    chart.setStyleSheet(stylesheet_for_theme("light", font_size="large"))
    chart.resize(920, 370)
    chart.show()
    row = OwnedPlayedRowView("rock", "Rock", "rock", 100, 0.877, 100, 1, track_count=100)
    chart.set_figure(OwnedPlayedFigure((row,)))
    text = chart._value_text(row)
    assert "12.3 points more played" in text
    right = chart._middle + min(chart.width() * 0.12, 90) + chart._half + 6
    assert right + QFontMetricsF(chart.font()).horizontalAdvance(text) <= chart.width()
    assert "Plays minus tracks" in chart.table_model().headings
    assert "pp" not in chart.tooltip_html(0)


def test_release_map_follows_the_keyboard_and_wraps_the_period_note(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from tests.unit.application.genre_history_support import Track

    factory, _ = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Recording", f"Track {i}", year, ("Rock",))
            for i, year in enumerate((1900, 2024, None))
        ),
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("played")
    card = section.card("played")
    view = card.content
    view.release_box.setCurrentIndex(view.release_box.findData("owned"))
    scroll = section.scroll_area
    qtbot.waitUntil(lambda: scroll.horizontalScrollBar().maximum() > 0)
    chart = view.chart
    chart.setFocus()
    QTest.keyClick(chart, Qt.Key.Key_End)
    assert chart.focus_index() == 2
    end = chart.targets()[2].rect.center().toPoint()
    assert scroll.viewport().rect().contains(chart.mapTo(scroll.viewport(), end))
    assert card.figure_note.width() <= scroll.viewport().width()
    QTest.keyClick(chart, Qt.Key.Key_Home)
    first = chart.targets()[0].rect.center().toPoint()
    assert scroll.viewport().rect().contains(chart.mapTo(scroll.viewport(), first))
    section.table_button.click()
    table = card.table
    table.setFocus()
    table.setCurrentIndex(table.model().index(0, 1))
    QTest.keyClick(table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex().row() == 1 and len(section.selection) == 2
    assert section.selection.track_count() == 2


def test_wide_release_fields_leave_room_for_the_period_controls_at_large_text(qtbot, qapp, request):
    from dataclasses import replace

    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication

    from beatneat.ui.appearance import apply_appearance
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.genres_extras import OwnedReleaseYear
    from beatneat.ui.genres_time_source import SyntheticGenresSource

    class Source(SyntheticGenresSource):
        def owned_played(self, *args, **kwargs):
            figure = super().owned_played(*args, **kwargs)
            fields = tuple(
                OwnedReleaseYear(year, figure.rows[0].key, 1, 1, 2) for year in range(1970, 2024)
            )
            return replace(
                figure,
                release_years=fields,
                note=(
                    "Plays for everyone.\n"
                    "Earlier play counts include plays without dates.\n"
                    "684 of 1,025 songs played at least once.\n"
                    "15,539 plays have no date."
                ),
            )

    previous = qapp.styleSheet()
    request.addfinalizer(lambda: qapp.setStyleSheet(previous))
    register_bundled_fonts()
    apply_appearance(qapp, "midnight", "large")
    section = _section(qtbot, Source(scale=1000))
    # Space left for the section in the full 1080 x 680 window at Large text.
    section.setFixedSize(956, 389)
    section.show_view("played")
    view = section.card("played").content
    view.release_box.setCurrentIndex(view.release_box.findData("owned"))
    for _ in range(4):
        QApplication.processEvents()
    viewport = section.scroll_area.viewport()
    for control in (view.period_box, view.release_box):
        rect = QRect(control.mapTo(viewport, QPoint()), control.size())
        assert viewport.rect().contains(rect), (viewport.rect(), rect)


@pytest.mark.parametrize(
    "tracks,plays,displayed,points,words",
    [
        (0.11549, 0.11551, ("11.5%", "11.6%"), 0.1, "0.1 points more played"),
        (0.09851, 0.09949, ("9.9%", "9.9%"), 0.0, "Equal shares"),
        (0.11551, 0.11549, ("11.6%", "11.5%"), -0.1, "0.1 points less played"),
        (0.11451, 0.10451, ("11.5%", "10.5%"), -1.0, "1.0 point less played"),
    ],
)
def test_comparison_uses_displayed_shares_in_chart_table_and_csv(
    qtbot, tmp_path, tracks, plays, displayed, points, words
):
    import csv

    from beatneat.ui.genres_extras import OwnedPlayedFigure, OwnedPlayedRowView
    from beatneat.ui.genres_time_source import SyntheticGenresSource

    section = _section(qtbot, SyntheticGenresSource(scale=60000))
    section.show_view("played")
    chart = section.chart("played")
    row = OwnedPlayedRowView("rock", "Rock", "rock", 100, tracks, 100, plays, track_count=100)
    chart.set_figure(OwnedPlayedFigure((row,)))
    assert words in chart._value_text(row) and words in chart.tooltip_html(0)
    table = chart.table_model().rows[0]
    assert (table[2][0], table[4][0]) == displayed
    assert table[5] == (words, points)
    output = tmp_path / "shares.csv"
    assert section.export_csv(output) == output
    with output.open(encoding="utf-8-sig", newline="") as handle:
        title, headers, values = csv.reader(handle)
    assert title and values[headers.index("Plays minus tracks")] == words
