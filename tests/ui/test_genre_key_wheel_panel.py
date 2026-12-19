"""The key wheel's panel: the selected key and tempo, its tempo histogram and its matches."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel
from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.genre_history_support import Track, build_library

from beatneat.ui.genre_key_wheel import TempoHistogram
from beatneat.ui.genres_rows import RowButton
from beatneat.ui.genres_time_data import GenreHistorySource

SONGS = (
    *((124, "Am"),) * 3,
    (122, "8A"),
    (128, "A minor"),
    (70, "Am"),
    (95, "Am"),
    (240, "Am"),
    (125, "Em"),
    (126, "Em"),
    (126, "C"),
)


@pytest.fixture
def wheel(tmp_path: Path, qtbot: Any) -> Any:
    factory, _ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Album", f"Song {i}", 1990, ("Rock",), bpm=bpm, key=key)
            for i, (bpm, key) in enumerate(SONGS)
        ),
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.resize(1500, 900)
    section.show_view("keywheel")
    return section, section.chart("keywheel")


def _label(chart: Any, name: str) -> str:
    label = chart.findChild(QLabel, name)
    assert label is not None and label.isVisible(), name
    assert label.accessibleName() == label.text()
    return label.text()


def _select(section: Any, chart: Any, label: str) -> None:
    target = next(t for t in chart.targets() if t.pick is not None and t.pick.label == label)
    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())


def test_the_panel_names_the_key_its_count_and_its_wheel_number(wheel: Any) -> None:
    section, chart = wheel
    assert "Select one key and tempo band" in _label(chart, "genreKeyWheelHint")
    assert not chart.findChild(TempoHistogram).isVisible()
    _select(section, chart, "A minor, Fast (120 to 149 BPM)")
    assert _label(chart, "genreKeyWheelHeading") == "A minor, 120 to 149 BPM"
    assert _label(chart, "genreKeyWheelCount") == "5 tracks · wheel number 8A"
    section.set_mode("keywheel", "numbers")
    assert _label(chart, "genreKeyWheelHeading") == "8A, 120 to 149 BPM"
    assert _label(chart, "genreKeyWheelCount") == "5 tracks · A minor"
    section.clear_button.click()
    assert chart.findChild(QLabel, "genreKeyWheelHint").isVisible()
    assert not chart.findChild(QLabel, "genreKeyWheelHeading").isVisible()


def test_the_histogram_holds_every_tempo_of_the_key_and_marks_the_band(wheel: Any) -> None:
    section, chart = wheel
    _select(section, chart, "A minor, Fast (120 to 149 BPM)")
    histogram = chart.findChild(TempoHistogram)
    assert histogram.isVisible()
    assert _label(chart, "genreKeyWheelTempoCaption") == "Tempo of A minor tracks"
    counts = histogram.counts()
    assert len(counts) == 28 and sum(counts) == 8
    assert counts[2] == 1 and counts[12] == 4 and counts[13] == 1
    assert counts[27] == 1  # 240 BPM joins the last bar, which says so
    chosen = [i for i in range(28) if histogram.in_band(i)]
    assert chosen == list(range(12, 18))
    assert sum(counts[i] for i in chosen) == 5
    assert histogram.bar_text(12) == "120 to 124 BPM: 4 tracks"
    assert histogram.bar_text(27) == "195 BPM or more: 1 track"
    assert histogram.bar_text(0) == "Under 65 BPM: 0 tracks"
    words = histogram.accessibleDescription()
    assert "most at 120 to 124 BPM" in words and "5 of 8" in words
    assert not histogram.grab().isNull()


def test_the_matches_are_rows_with_a_name_a_reason_and_a_count(wheel: Any) -> None:
    section, chart = wheel
    _select(section, chart, "A minor, Fast (120 to 149 BPM)")
    assert _label(chart, "genreKeyWheelMatchesCaption") == "Mixes well with, at the same tempo"
    rows = [row for row in chart.findChildren(RowButton) if row.isVisible()]
    assert [(row.name, row.detail, row.value) for row in rows] == [
        ("E minor", "Next key clockwise", "2"),
        ("D minor", "Next key counterclockwise", "0"),
        ("C major", "Relative major", "1"),
    ]
    assert rows[0].accessibleName() == "E minor, Next key clockwise, 2 tracks"
    assert all(row.height() >= 24 for row in rows)
    # A row without songs selects nothing; the others select that key at the same tempo.
    before = section.selection.keys()
    rows[1].click()
    assert section.selection.keys() == before
    rows[0].setFocus()
    QTest.keyClick(rows[0], Qt.Key.Key_Return)
    (pick,) = section.selection.picks()
    assert pick.label == "E minor, Fast (120 to 149 BPM)"
    assert rows[0].hasFocus() and _label(chart, "genreKeyWheelCount").startswith("2 tracks")


@pytest.mark.parametrize("size", [(1000, 700), (1500, 950)])
def test_the_panel_never_cuts_its_words(wheel: Any, qtbot: Any, size: tuple[int, int]) -> None:
    section, chart = wheel
    section.resize(*size)
    _select(section, chart, "A minor, Fast (120 to 149 BPM)")
    qtbot.wait(100)
    for child in (*chart.findChildren(QLabel), *chart.findChildren(RowButton)):
        if child.isVisible():
            bottom = child.mapTo(chart, QPoint(0, child.height())).y()
            assert bottom <= chart.height(), (child.objectName(), bottom, chart.height())


def test_the_automation_grid_gives_each_key_its_tempos(tmp_path: Path) -> None:
    from beatneat.application.genre_history import reads
    from beatneat.automation.genre_history_operations import to_document

    factory, _ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Album", f"Song {i}", 1990, ("Rock",), bpm=bpm, key=key)
            for i, (bpm, key) in enumerate(SONGS)
        ),
    )
    document = to_document(reads.read_fact_grid(factory, rows_by="key"))["key_wheel"]
    assert (document["tempo_from"], document["tempo_step"]) == (60, 5)
    minor = next(key for key in document["keys"] if key["key"] == "8A")
    assert len(minor["tempos"]) == 28 and sum(minor["tempos"]) == 8
    by_band = {cell["band"]: cell["tracks"] for cell in document["cells"] if cell["key"] == "8A"}
    assert by_band["fast"] == sum(minor["tempos"][12:18])
