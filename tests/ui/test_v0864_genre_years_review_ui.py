"""0.8.64: the Genre explorer's year range after review (T1012b).

* A range edit keeps a selected style the style (its own marks take the new range), never its
  same-named family.
* While a kept cell waits for the redrawn figure, Show tracks is off; a failed redraw leaves a
  plain selection.
* A library write counts the selection again (a count begun before it is never kept), and an
  artist suggestion read before it never fills One artist.
* The relationship table never offers the previous range's rows while the next range's
  figures are read.

Synthetic tracks only.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from tests.unit.application.genre_history_support import Track, add_tracks, build_library

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.domain.genre_marks import YearSpan
from beatneat.ui.genre_relations import explorer
from beatneat.ui.genre_relations.base import RelationView
from beatneat.ui.genres_time_charts import cell_pick
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_models import ArtistChoice
from beatneat.ui.genres_time_section import GenresTimeSection, GenreViewSpec
from beatneat.ui.genres_time_source import SyntheticGenresSource

WAIT = 12_000


@pytest.fixture(autouse=True)
def _fresh_reads() -> Iterator[None]:
    CUBES.clear()
    yield
    CUBES.clear()


def _track(title: str, year: int | None, genre: str = "Rock") -> Track:
    return Track("Example", None, f"Album {year}", title, year, (genre,))


def _section(
    qtbot: Any,
    source: Any,
    *,
    background: bool = False,
    factory: Any = None,
    loader: Any = None,
) -> GenresTimeSection:
    section = GenresTimeSection(source, background=lambda: background, basis="release")
    if factory is not None:
        explorer.register_relation_views(section, GenreViewSpec, factory, loader=loader)
    qtbot.addWidget(section)
    section.resize(1400, 950)
    section.show()
    section.shown()
    return section


def _stream_pick(section: GenresTimeSection, year: str = "1980", series: str = "rock") -> Any:
    chart = section.chart("stream")
    assert chart is not None
    timeline = chart.figure.timeline
    period = next(i for i, item in enumerate(timeline.periods) if item.key == year)
    row = next(item for item in timeline.series if item.key == series)
    pick = cell_pick(timeline, row, period)
    assert pick is not None and pick.marks
    return pick


def _idle(qtbot: Any, section: GenresTimeSection) -> None:
    qtbot.waitUntil(
        lambda: (
            not section._runner.busy
            and not section._years_runner.busy
            and not section._count_runner.busy
            and not section._wanted
        ),
        timeout=WAIT,
    )


def _selected(factory: Any, section: GenresTimeSection) -> set[int]:
    marks = [mark for pick in section.selection.picks() for mark in pick.marks]
    if not marks:
        return set()
    chosen = reads.selection(factory, marks)
    return {row.id for row in reads.selection_page(factory, chosen)}


# ---- a range edit --------------------------------------------------------------------------------
def test_a_range_edit_keeps_a_style_the_style(qtbot: Any, tmp_path: Path) -> None:
    factory, ids = build_library(
        tmp_path,
        (_track("Rock", 1980), _track("Hard Rock", 1980, "Hard Rock"), _track("Later", 1990)),
    )
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    try:
        section.set_level("subgenres")
        before = _stream_pick(section)
        assert before.tracks == 1
        section.selection.select_only(before)
        assert _selected(factory, section) == {ids[0]}
        # Families draws Rock the family under the very same key: never taken for the style.
        section.show_view("families")
        section.set_year_range(1980, 1980)
        assert _selected(factory, section) == {ids[0]}, section.selection.picks()
        (kept,) = section.selection.picks()
        assert {mark.genre for mark in kept.marks} == {"rock"}
        assert {mark.span for mark in kept.marks} == {YearSpan(1980, 1980, "release")}
    finally:
        section.shutdown()


def test_show_tracks_is_off_while_a_kept_cell_waits(qtbot: Any, tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, (_track("Keep", 1980), _track("Later", 1990)))
    entered, release = Event(), Event()

    class Source(GenreHistorySource):
        def timeline(self, query: Any) -> Any:
            if query.years is not None:
                entered.set()
                assert release.wait(WAIT / 1_000)
            return super().timeline(query)

    section = _section(qtbot, Source(lambda: factory), background=True)
    try:
        qtbot.waitUntil(lambda: section.years.has_counts() and not section.reading, timeout=WAIT)
        section.selection.select_only(_stream_pick(section))
        qtbot.waitUntil(lambda: section.show_button.isEnabled(), timeout=WAIT)
        section.set_year_range(1980, 1980)
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        assert section.selection_plan().kind == "counting"
        assert not section.show_button.isEnabled(), section.show_button.text()
    finally:
        release.set()
        _idle(qtbot, section)
        section.shutdown()


def test_a_failed_ranged_redraw_leaves_a_plain_selection(qtbot: Any, tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path, (_track("Keep", 1980), _track("Later", 1990)))

    class Source(GenreHistorySource):
        def timeline(self, query: Any) -> Any:
            if query.years is not None:
                raise RuntimeError("synthetic figure unavailable")
            return super().timeline(query)

    section = _section(qtbot, Source(lambda: factory))
    try:
        section.selection.select_only(_stream_pick(section))
        qtbot.waitUntil(lambda: section.show_button.isEnabled(), timeout=WAIT)
        section.set_year_range(1980, 1980)
        assert section.error_banner.isVisible()
        assert section.selection_plan().kind != "counting"
    finally:
        section.shutdown()


# ---- a library write -----------------------------------------------------------------------------
def test_a_library_write_counts_the_selection_again(qtbot: Any, tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path, (_track("First", 1980), _track("Later", 1990)))
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    try:
        section.set_year_range(1980, 1980)
        section.selection.select_only(_stream_pick(section))
        qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=WAIT)
        assert section.selection_plan().tracks == 1
        added = add_tracks(factory, tmp_path / "More", (_track("Second", 1980),))
        section.mark_stale()
        assert _stream_pick(section).tracks == 2
        assert _selected(factory, section) == {ids[0], added[0]}
        assert section.selection_plan().tracks == 2, section.show_button.text()
        qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=WAIT)
        assert section.selection_plan().tracks == 2
    finally:
        section.shutdown()


def test_a_count_begun_before_a_library_write_is_counted_again(qtbot: Any, tmp_path: Path) -> None:
    factory, ids = build_library(tmp_path, (_track("First", 1980), _track("Later", 1990)))
    entered, release = Event(), Event()
    totals: list[int] = []

    class Source(GenreHistorySource):
        def selection(self, marks: Any, filters: Any, label: str, level: str) -> Any:
            found = super().selection(marks, filters, label, level)
            assert found is not None
            totals.append(found[1])
            if len(totals) == 1:
                entered.set()
                assert release.wait(WAIT / 1_000)
            return found

    section = _section(qtbot, Source(lambda: factory), background=True)
    try:
        qtbot.waitUntil(lambda: section.years.has_counts() and not section.reading, timeout=WAIT)
        section.selection.select_only(_stream_pick(section))
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        added = add_tracks(factory, tmp_path / "More", (_track("Second", 1980),))
        section.mark_stale()
        release.set()
        qtbot.waitUntil(
            lambda: not section.reading and _stream_pick(section).tracks == 2, timeout=WAIT
        )
        _idle(qtbot, section)
        assert _selected(factory, section) == {ids[0], added[0]}
        assert section.selection_plan().tracks == 2, (totals, section.show_button.text())
        qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=WAIT)
        assert section.selection_plan().tracks == 2
    finally:
        release.set()
        _idle(qtbot, section)
        section.shutdown()


def test_artists_read_before_a_library_write_never_fill_one_artist(qtbot: Any) -> None:
    entered, release = Event(), Event()
    calls: list[object] = []

    class Source(SyntheticGenresSource):
        def artists(self, filters: Any, *, years: Any = None) -> tuple[ArtistChoice, ...]:
            calls.append(years)
            old = len(calls) == 1
            if old:
                entered.set()
                assert release.wait(WAIT / 1_000)
            label = "Old artist" if old else "New artist"
            return (ArtistChoice(label.casefold(), label, 1),)

    section = _section(qtbot, Source(scale=1000), background=True)
    try:
        section.show_view("band")
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        section.hide()
        section.mark_stale()
        release.set()
        _idle(qtbot, section)
        section.show()
        section.shown()
        _idle(qtbot, section)
        assert section._artists is not None
        names = tuple(artist.name for artist in section._artists)
        assert (len(calls), names) == (2, ("New artist",))
    finally:
        release.set()
        _idle(qtbot, section)
        section.shutdown()


# ---- the relationship table ----------------------------------------------------------------------
def test_the_relationship_table_never_offers_the_previous_ranges_rows(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ids = build_library(tmp_path, (_track("Early", 1980), _track("Late", 1990, "Jazz")))
    entered, release = Event(), Event()
    read_figures = explorer.read_figures

    def held(factory: Any, filters: Any, basis: Any, span: Any) -> Any:
        if span == YearSpan(1990, 1990, "release"):
            entered.set()
            assert release.wait(WAIT / 1_000)
        return read_figures(factory, filters, basis, span)

    monkeypatch.setattr(explorer, "read_figures", held)
    loader = explorer.FiguresLoader()
    section = _section(qtbot, GenreHistorySource(lambda: factory), factory=factory, loader=loader)
    section.show_view("tree")
    card = section.card("tree")
    assert card is not None
    panel = card.content.panel

    def names() -> set[str]:
        return {
            panel.table.item(row, column).text()
            for row in range(panel.table.rowCount())
            for column in range(panel.table.columnCount())
            if panel.table.item(row, column) is not None
        }

    try:
        section.set_year_range(1980, 1980)
        section.table_button.click()
        qtbot.waitUntil(lambda: "Rock" in names(), timeout=WAIT)
        section.set_year_range(1990, 1990)
        qtbot.waitUntil(entered.is_set, timeout=WAIT)
        assert (
            "Rock" not in names()
            or not panel.table.isVisibleTo(section)
            or not panel.table.isEnabled()
        )
    finally:
        release.set()
        qtbot.waitUntil(lambda: not loader._runner.busy, timeout=WAIT)
    qtbot.waitUntil(lambda: "Jazz" in names(), timeout=WAIT)
    assert panel.table.isEnabled()
    for view in section.findChildren(RelationView):
        view.release_threads()
    section.shutdown()


def test_a_failed_relationship_read_says_so_and_offers_no_old_rows(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ids = build_library(tmp_path, (_track("Early", 1980), _track("Late", 1990, "Jazz")))
    read_figures = explorer.read_figures

    def failing(factory: Any, filters: Any, basis: Any, span: Any) -> Any:
        if span == YearSpan(1990, 1990, "release"):
            raise RuntimeError("synthetic relationship failure")
        return read_figures(factory, filters, basis, span)

    monkeypatch.setattr(explorer, "read_figures", failing)
    loader = explorer.FiguresLoader()
    section = _section(qtbot, GenreHistorySource(lambda: factory), factory=factory, loader=loader)
    section.show_view("tree")
    card = section.card("tree")
    assert card is not None
    view = card.content
    try:
        section.set_year_range(1980, 1980)
        qtbot.waitUntil(lambda: view.panel.isEnabled() and not loader._runner.busy, timeout=WAIT)
        section.set_year_range(1990, 1990)
        qtbot.waitUntil(lambda: "synthetic relationship failure" in view.problem(), timeout=WAIT)
        assert not view.panel.isEnabled()
    finally:
        qtbot.waitUntil(lambda: not loader._runner.busy, timeout=WAIT)
        for relation in section.findChildren(RelationView):
            relation.release_threads()
        section.shutdown()
