"""0.8.64 (review T1016c): what the Genre explorer keeps and opens while figures, counts and
openings are read.

* A read a newer request replaced fails quietly: no banner, and a kept cell waits for the newer
  figure instead of being dropped.
* Showing the same view again keeps a Library opening still on its way. Switching the
  Year choice away from Played in drops it.
* A library write counts a whole genre picked in another view again, instead of dropping it.
* While a figure is read again, its chart and table can't open the old figure's marks.
* Enter on a fresh mark of a relationship view opens it in Library once it is counted.

Synthetic tracks and a fake Plex server only; offscreen Qt.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from PySide6.QtCore import Qt
from tests.ui.test_v0864_played_in_review_ui import Sample, _picks, _played_section
from tests.ui.test_v0864_played_in_review_ui import sample as sample
from tests.unit.application.genre_history_support import Track, add_tracks, build_library

from beatneat.application.genre_history.cube import CUBES
from beatneat.domain.genre_marks import YearSpan
from beatneat.ui.genre_relations import explorer
from beatneat.ui.genre_relations.base import RelationView
from beatneat.ui.genres_extras import OwnedPlayedFigure
from beatneat.ui.genres_time_charts import cell_pick
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import GenresTimeSection, GenreViewSpec

WAIT = 12_000


@pytest.fixture(autouse=True)
def _fresh_reads() -> Iterator[None]:
    CUBES.clear()
    yield
    CUBES.clear()


def _track(title: str, year: int, genre: str = "Rock") -> Track:
    return Track("Example", None, f"Album {year}", title, year, (genre,))


def _section(
    qtbot: Any, source: Any, *, factory: Any = None, loader: Any = None
) -> GenresTimeSection:
    section = GenresTimeSection(source, background=lambda: False, basis="release")
    if factory is not None:
        explorer.register_relation_views(section, GenreViewSpec, factory, loader=loader)
    qtbot.addWidget(section)
    section.resize(1400, 950)
    section.show()
    section.shown()
    return section


def _stream_pick(section: GenresTimeSection, year: str = "1980") -> Any:
    chart = section.chart("stream")
    assert chart is not None
    timeline = chart.figure.timeline
    period = next(index for index, item in enumerate(timeline.periods) if item.key == year)
    series = next(item for item in timeline.series if item.key == "rock")
    pick = cell_pick(timeline, series, period)
    assert pick is not None and pick.marks
    return pick


def _idle(qtbot: Any, section: GenresTimeSection) -> None:
    qtbot.waitUntil(
        lambda: (
            not section.reading
            and not section._years_runner.busy
            and not section._count_runner.busy
            and not section._wanted
        ),
        timeout=WAIT,
    )


def _ready(qtbot: Any, section: GenresTimeSection) -> None:
    qtbot.waitUntil(lambda: section.show_button.isEnabled(), timeout=WAIT)


def _hold(monkeypatch: pytest.MonkeyPatch, owner: Any, method: str) -> tuple[Event, Event]:
    """The first call of ``owner.method`` waits until released (later calls run at once)."""

    original = getattr(owner, method)
    started, release = Event(), Event()
    calls: list[int] = []

    def waiting(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            started.set()
            assert release.wait(WAIT / 1_000)
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, method, waiting)
    return started, release


def _playing(section: GenresTimeSection, view: str) -> Any:
    return next(
        pick for pick in _picks(section, view) if any(mark.needs_plays for mark in pick.marks)
    )


# ---- a replaced read that fails ------------------------------------------------------------------
def test_a_replaced_range_read_that_fails_keeps_the_waiting_cell(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _ = build_library(
        tmp_path, (_track("Early", 1970), _track("Keep", 1980), _track("Late", 1990))
    )
    entered, release = Event(), Event()
    replaced = YearSpan(1970, 1980, "release")

    class Source(GenreHistorySource):
        def timeline(self, query: Any) -> Any:
            if query.years == replaced:
                entered.set()
                assert release.wait(WAIT / 1_000)
                raise RuntimeError("synthetic replaced read")
            return super().timeline(query)

    section = _section(qtbot, Source(lambda: factory))
    section.selection.select_only(_stream_pick(section))
    _ready(qtbot, section)
    section._background = lambda: True
    try:
        section.set_year_range(1970, 1980)
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        section.set_year_range(1980, 1990)
    finally:
        release.set()
        _idle(qtbot, section)
    span = YearSpan(1980, 1990, "release")
    assert not section.error_banner.isVisible()
    assert [pick.marks[0].span for pick in section.selection.picks()] == [span]
    _ready(qtbot, section)


# ---- openings still on their way -----------------------------------------------------------------
def test_showing_the_same_view_again_keeps_an_opening_on_its_way(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _played_section(qtbot, sample)
    pick = _playing(section, "stream")
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    started, release = _hold(monkeypatch, section.source, "selection")
    section._background = lambda: True
    try:
        section.open_pick(pick)
        qtbot.waitUntil(started.is_set, timeout=WAIT)
        section.shown()  # the tab shown again: nothing drawn changes
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._open_runner.busy, timeout=WAIT)
        qtbot.waitUntil(lambda: not section._played_runner.busy, timeout=WAIT)
    qtbot.waitUntil(lambda: len(opened) == 1, timeout=WAIT)
    assert sample.listed(opened[0]) == pick.tracks


def test_another_chart_of_the_view_drops_an_opening_on_its_way(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _played_section(qtbot, sample, "played")
    section.set_mode("played", "years")
    pick = _playing(section, "played")
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    started, release = _hold(monkeypatch, section.source, "selection")
    section._background = lambda: True
    try:
        section.open_pick(pick)
        qtbot.waitUntil(started.is_set, timeout=WAIT)
        section.set_basis("original")
        qtbot.waitUntil(lambda: not section.reading, timeout=WAIT)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section._open_runner.busy, timeout=WAIT)
    chart = section.chart("played")
    assert section.basis.currentData() == "original"
    assert chart is not None and isinstance(chart.figure, OwnedPlayedFigure)
    assert not opened


# ---- a library write and a whole genre -----------------------------------------------------------
def test_a_library_write_counts_a_whole_genre_from_another_view_again(
    qtbot: Any, tmp_path: Path
) -> None:
    factory, _ = build_library(
        tmp_path, (_track("Before", 1980), _track("Elsewhere", 1990, "Jazz"))
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("every")
    pick = next(
        found
        for found in _picks(section, "every")
        if found.kind == "genre" and any(mark.genre == "rock" for mark in found.marks)
    )
    chart = section.chart("every")
    assert chart is not None
    chart.picked.emit(pick, False)
    _ready(qtbot, section)
    assert section.selection_plan().tracks == 1
    section.show_view("stream")
    add_tracks(factory, tmp_path / "Music", (_track("Added", 1990),))
    section.mark_stale()
    assert section.selection.picks() == [pick]
    _ready(qtbot, section)
    assert section.selection_plan().tracks == 2


# ---- the figure being replaced -----------------------------------------------------------------
def test_enter_on_a_table_being_read_again_opens_nothing(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ = build_library(tmp_path, (_track("Old", 1980), _track("New", 1990, "Jazz")))
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.set_year_range(1980, 1980)
    card = section.card("stream")
    assert card is not None
    section.table_button.click()
    table = card.table
    old = _stream_pick(section)
    cell = next(
        table.model().index(row, column)
        for row in range(table.rowCount())
        for column in range(table.columnCount())
        if table._data.pick_at(row, column) == old
    )
    table.setCurrentIndex(cell)
    table.setFocus()
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    started, release = _hold(monkeypatch, section.source, "timeline")
    section._background = lambda: True
    try:
        section.set_year_range(1990, 1990)
        qtbot.waitUntil(started.is_set, timeout=WAIT)
        assert not card.body.isEnabled()
        qtbot.keyClick(table, Qt.Key.Key_Return)
    finally:
        release.set()
        qtbot.waitUntil(lambda: not section.reading, timeout=WAIT)
    assert not opened
    assert card.body.isEnabled()
    # The new figure's table opens its own marks again.
    fresh = next(
        table.model().index(row, column)
        for row in range(table.rowCount())
        for column in range(table.columnCount())
        if table._data.pick_at(row, column) is not None
    )
    table.setCurrentIndex(fresh)
    qtbot.keyClick(table, Qt.Key.Key_Return)
    assert len(opened) == 1 and "1990" in str(opened[0])


# ---- a relationship view's activation ------------------------------------------------------------
def test_enter_on_a_fresh_relationship_mark_opens_it(qtbot: Any, tmp_path: Path) -> None:
    factory, _ = build_library(tmp_path, (_track("First", 1980), _track("Second", 1990, "Jazz")))
    loader = explorer.FiguresLoader()
    section = _section(qtbot, GenreHistorySource(lambda: factory), factory=factory, loader=loader)
    section.show_view("tree")
    card = section.card("tree")
    assert card is not None
    body = card.content
    opened: list[dict[str, Any]] = []
    section.drill_requested.connect(opened.append)
    try:
        view = body.view
        # Reading the figure enables the panel before the tree finishes laying it out.
        qtbot.waitUntil(lambda: body.panel.isEnabled() and view.plan() is not None, timeout=WAIT)
        found = next(
            selection
            for key in view._model.items
            if key.startswith("family|")
            if (selection := view._selection_for(key)) is not None
        )
        view._focus_key = found.key
        view.setFocus()
        qtbot.keyClick(view, Qt.Key.Key_Return)
        _ready(qtbot, section)
        assert len(opened) == 1
    finally:
        for relation in section.findChildren(RelationView):
            relation.release_threads()
        section.shutdown()
