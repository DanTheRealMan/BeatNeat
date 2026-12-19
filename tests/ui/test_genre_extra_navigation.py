"""Keyboard navigation and spoken descriptions in the Genre explorer."""

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.ui.test_v0864_played_in_ui import _section

from beatneat.ui.genres_time_source import SyntheticGenresSource


def test_fingerprint_space_toggles_the_focused_artist_even_when_sorted_by_likeness(qtbot):
    section = _section(qtbot, SyntheticGenresSource(scale=60000))
    section.show_view("fingerprints")
    chart = section.chart("fingerprints")
    chart.setFocus()
    for _ in range(5):
        QTest.keyClick(chart, Qt.Key.Key_Right)
    before = chart.focus_index()
    assert before > 0
    artist = chart.targets()[before].pick
    QTest.keyClick(chart, Qt.Key.Key_Space)
    assert chart.targets()[chart.focus_index()].pick == artist
    section.card("fingerprints").content.sort.setCurrentIndex(1)
    assert chart.targets()[chart.focus_index()].pick == artist
    QTest.keyClick(chart, Qt.Key.Key_Space)
    assert len(section.selection) == 0 and chart.focus_index() == before


def test_fingerprint_shift_down_keeps_the_cursor_and_updates_only_likeness(qtbot):
    section = _section(qtbot, SyntheticGenresSource(scale=60000))
    section.show_view("fingerprints")
    section.table_button.click()
    table = section.card("fingerprints").table
    table.setFocus()
    table.setCurrentIndex(table.model().index(3, 0))
    resets = []
    table.model().modelReset.connect(lambda: resets.append(True))
    for step in range(1, 4):
        QTest.keyClick(table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        assert table.currentIndex().row() == 3 + step
        assert len(section.selection) == step + 1
        assert not resets


def test_wheel_explains_the_shading_dashed_matches_and_missing_readings(qtbot, tmp_path):
    from tests.unit.application.genre_history_support import Track, build_library

    from beatneat.ui.genres_time_data import GenreHistorySource

    factory, _ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Album", f"Track {i}", 1990, ("Rock",), bpm=bpm, key=key)
            for i, (bpm, key) in enumerate(((120, "Am"), (130, "8m"), (100, None), (None, "C")))
        ),
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("keywheel")
    wheel = section.chart("keywheel")
    assert "1 has no tempo, 1 no key, 1 a key we can't read" in wheel.figure.note
    assert "missing a reading" not in wheel._summary.text()
    entries = [label for label, *_ in wheel.legend_entries()]
    assert "Fewer tracks" in entries and "More tracks" in entries
    assert any("dashed" in label.lower() and "mixes well" in label.lower() for label in entries)


def test_empty_fingerprint_names_the_missing_style_coverage(qtbot):
    from dataclasses import replace

    section = _section(qtbot, SyntheticGenresSource(scale=60000))
    section.show_view("fingerprints")
    chart = section.chart("fingerprints")
    figure = chart.figure
    empty = replace(figure.artists[0], spoke_shares=(0.0,) * 21)
    chart.set_figure(replace(figure, artists=(empty,)))
    assert "None of these 21 styles" in chart.describe()
    assert "None of these 21 styles" in chart.table_model().rows[0][4][0]
    assert not chart.grab().isNull()


def test_two_styles_use_bars_and_say_why_they_have_no_shape(qtbot, tmp_path):
    from tests.unit.application.genre_history_support import Track, build_library

    from beatneat.ui.genres_time_data import GenreHistorySource

    factory, _ = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Test", f"Track {i}", 1990, (name,))
            for i, name in enumerate(("Rock", "Pop", "Christmas", "Rock"))
        ),
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("fingerprints")
    view = section.card("fingerprints").content
    assert "This library has 2 genre styles, too few for a shape" in view.explanation.text()
    assert "up to 21" in section.card("fingerprints").spec.description
    assert not view.sort.button("similarity").isEnabled()
    chart = view.chart
    assert "25 % of these songs have other or no genres" in chart.tooltip_html(0)
    assert not chart.grab().isNull()


def test_wheel_describes_and_announces_each_keyboard_position_and_keeps_table_selection(
    qtbot, monkeypatch
):
    from beatneat.ui import genre_key_wheel

    section = _section(qtbot, SyntheticGenresSource(scale=60000))
    section.show_view("keywheel")
    chart = section.chart("keywheel")
    spoken = []
    monkeypatch.setattr(
        genre_key_wheel, "announce", lambda _widget, words: spoken.append(words), raising=False
    )
    chart.setFocus()
    for arrow in (Qt.Key.Key_Right, Qt.Key.Key_Down):
        QTest.keyClick(chart, arrow)
        current = chart.targets()[chart.focus_index()]
        wheel = chart.figure.wheel
        key = wheel.keys[current.row]
        _, tempo = wheel.bands[current.column]
        count = current.pick.tracks if current.pick is not None else 0
        assert spoken
        for part in (key.name, key.key, tempo, f"{count:,} track"):
            assert part in spoken[-1] and part in chart.accessibleDescription()
        assert "Space selects" in chart.accessibleDescription()
    section.table_button.click()
    table = section.card("keywheel").table
    table.setFocus()
    table.setCurrentIndex(table.model().index(0, 1))
    QTest.keyClick(table, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert table.currentIndex().row() == 1 and len(section.selection) == 2
