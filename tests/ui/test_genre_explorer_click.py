"""In the Genre explorer a click selects and shows the analysis; opening the tracks is a step of
its own, whatever the "Clicking a chart" setting does in the other Analytics charts."""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget
from tests.unit.application.genre_history_support import Track, build_library

from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import GenresTimeSection


@pytest.mark.parametrize("click_selects", [False, True])
def test_a_key_wheel_click_shows_its_matches_and_a_double_click_opens_the_tracks(
    qtbot: Any, tmp_path: Path, click_selects: bool
) -> None:
    from beatneat.ui.analytics_workspace import _call

    factory, _ids = build_library(
        tmp_path,
        tuple(
            Track("Artist", None, "Example", f"Title {i}", 1990, ("Rock",), bpm=130, key=key)
            for i, key in enumerate(("Am", "Am", "Em"))
        ),
    )
    section = GenresTimeSection(GenreHistorySource(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    # As the Analytics page passes the "Clicking a chart" setting to its tabs.
    _call(section, "set_plain_click_selects", click_selects)
    section.resize(1300, 900)
    section.show()
    section.shown()
    section.show_view("keywheel")
    opened: list[object] = []
    section.drill_requested.connect(opened.append)
    chart = section.chart("keywheel")
    target = next(t for t in chart.targets() if t.pick is not None and t.pick.tracks == 2)
    point = target.centre.toPoint()

    QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=point)
    assert not opened
    assert section.selection.keys() == {target.pick.key}
    matches = chart.findChild(QWidget, "genreKeyWheelMatches")
    assert "E minor" in matches.text() and "1 track" in matches.text()

    QTest.mouseDClick(chart, Qt.MouseButton.LeftButton, pos=point)
    assert len(opened) == 1
    assert "Click to select" in chart._actions_text(target.pick)[0]


def test_a_click_in_any_chart_selects_and_never_leaves_for_the_library(
    qtbot: Any, tmp_path: Path
) -> None:
    """Fingerprints, and every other chart the explorer draws itself."""
    from tests.unit.application.test_genre_mood_map import _measure

    from beatneat.ui.analytics_workspace import _call

    factory, ids = build_library(
        tmp_path,
        tuple(
            Track(
                f"Artist {i % 3}",
                None,
                f"Album {i}",
                f"Title {i}",
                1970 + 5 * i,
                (genre,),
                bpm=90 + 10 * i,
                key="Am",
            )
            for i, genre in enumerate(("Rock", "Pop", "Jazz", "Rock", "Blues", "Metal"))
        ),
    )
    for record in ids:
        _measure(factory, record, valence=0.2, energy=0.15)
    section = GenresTimeSection(GenreHistorySource(lambda: factory), background=lambda: False)
    qtbot.addWidget(section)
    _call(section, "set_plain_click_selects", False)  # the setting's default
    section.resize(1300, 900)
    section.show()
    section.shown()
    opened: list[object] = []
    section.drill_requested.connect(opened.append)
    clicked = set()
    for view in (
        "stream",
        "decades",
        "lifecycle",
        "families",
        "every",
        "names",
        "fingerprints",
        "moodtempo",
        "keywheel",
        "played",
    ):
        section.show_view(view)
        section.clear_button.click()
        qtbot.wait(50)  # the card lays its chart out before a person could click
        chart = section.chart(view)
        assert chart is not None and chart.has_figure(), view
        for target in chart.targets():
            if target.pick is None or target.centre is None:
                continue
            # A whole pixel, as a mouse gives it: a mark's edge can round just outside it.
            index = chart._target_at(target.centre.toPoint().toPointF())
            if index is None or chart.targets()[index].pick is None:
                continue
            QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=target.centre.toPoint())
            assert not opened, view
            assert section.selection.picks(), view
            clicked.add(view)
            break
    assert len(clicked) >= 9 and "fingerprints" in clicked
