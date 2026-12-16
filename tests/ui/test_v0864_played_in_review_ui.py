"""0.8.64: Played in after review (the Genre explorer).

* Opening a cell by the year played straight from the chart (a double-click, Enter on the
  chart or on its table) gives Library the tracks it counted, as Show N tracks does.
* Show N tracks never opens another account's or an earlier read's tracks: the selection is
  counted again (or dropped) when whose plays or the published read changes.
* Played in follows the published read: a first read enables it, a read where Plex didn't
  share its history greys it with the reason (even within the same second), on any view.
* An explicit range over every year played is kept apart from all years while some plays
  have no date.
* Whole rows open what they counted (No genre, and Other with its rule), the largest styles
  are ranked within the selected years, and the selection opens tracks under Played in.

Synthetic tracks, a fake Plex server and generic account names; no network.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from tests.ui.test_v0864_played_in_ui import _choose_account, _played_item, _section
from tests.unit.application.genre_history_support import Track, build_library
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES, AnalyticsFilters, slice_from_drill
from beatneat.domain.genre_marks import YearSpan
from beatneat.domain.library import InventoryFilter
from beatneat.ui.genres_time_charts import series_pick
from beatneat.ui.genres_time_data import GenreHistorySource, timeline_from
from beatneat.ui.genres_time_section import GenresTimeSection

REMOTE = "/synthetic/music"


def _at(year: int) -> int:
    return int(datetime(year, 6, 15, 12, tzinfo=UTC).timestamp())


def _rules(*, other: str = "when_alone") -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, other, "split", basis="release", plays="sum")


class FakeControl:
    """Owned and played's Plex control, reporting the published read without its key (an
    older status)."""

    def __init__(self, sample: Sample) -> None:
        self.sample = sample

    def status(self) -> dict[str, Any]:
        read = self.sample.store.published("synthetic")
        return {"configured": True, "read_at": None if read is None else read.read_at}

    def read_now(self) -> dict[str, Any]:
        raise AssertionError("The tests publish reads through the fake Plex server.")


@dataclass
class Sample:
    root: Path
    factory: Any
    ids: list[int]
    plex: FakePlex

    @property
    def store(self) -> PlexPlaysStore:
        return PlexPlaysStore(self.root / "cache")

    def source(self, account: str = "") -> PlexPlays:
        return PlexPlays(self.root / "cache", "synthetic", account)

    def publish(self) -> dict[str, Any]:
        result = read_plex_plays(
            PlexPlaysSetup(
                "synthetic",
                "7",
                self.plex.client(),
                PlexPathMapper(str(self.root / "Music"), REMOTE),
            ),
            self.store,
            owner="test",
            pause=0,
            sleep=lambda _seconds: None,
        )
        if result.get("status") == "read":
            name_token_account(self.root / "cache", 1)  # too few tracks for the plays to name it
        return result

    def series(self, account: str = "", **options: Any) -> Any:
        options.setdefault("plays_sources", [self.source(account)])
        options.setdefault("rules", _rules())
        if "span" not in options:
            options.setdefault("basis", "played")
        options.setdefault("grain", "year")
        return reads.read_series(self.factory, measure="plays", **options)

    def selected(self, mark: Any) -> set[int]:
        selection = reads.selection(self.factory, [mark], plays_sources=[self.source()])
        return {item.id for item in reads.selection_page(self.factory, selection, limit=50)}

    def listed(self, drill: dict[str, Any]) -> int:
        """How many tracks Library lists for ``drill``."""

        analytics = slice_from_drill(drill, AnalyticsFilters())
        with self.factory() as session:
            return int(
                InventoryRepository(session).count(
                    inventory_filter=InventoryFilter(analytics=analytics)
                )
            )

    def desktop(self, control: Any = None) -> GenreHistorySource:
        sample = self

        class Source(GenreHistorySource):
            def _plays(self, _factory: Any, account: str | None = None) -> tuple[Any, ...]:
                return (sample.source(account or ""),)

        return Source(lambda: self.factory, plays_control=control)


def make_sample(tmp_path: Path) -> Sample:
    """Six synthetic tracks and a fake Plex server with their plays (nothing read yet)."""

    specs = (
        ("North", "Crossing", ("Rock",)),
        ("West", "Echo", ("Jazz",)),
        ("East", "Kept", ("Rock", "Invented Style")),
        ("South", "Undated", ("Pop",)),
        ("West", "Unlabelled", ()),
        ("East", "Untouched", ("Rock",)),
    )
    tracks = [
        Track(artist, None, f"Release {index}", title, 1990 + index, genres)
        for index, (artist, title, genres) in enumerate(specs)
    ]
    factory, ids = build_library(tmp_path, tracks)
    plex = FakePlex(
        tracks=[
            FakeTrack(str(index + 1), [f"{REMOTE}/{index:03d} {track.title}.mp3"], plays=plays)
            for index, (track, plays) in enumerate(zip(tracks, (3, 0, 1, 4, 0, 0), strict=True))
        ],
        history=[
            FakeHistory(1, 1, "1", _at(2019)),
            FakeHistory(2, 2, "1", _at(2020)),
            FakeHistory(3, 2, "2", _at(2020)),
            FakeHistory(4, 1, "3", _at(2020)),
            FakeHistory(5, 2, "3", _at(2021)),
            FakeHistory(6, 2, "5", _at(2021)),
        ],
    )
    return Sample(tmp_path, factory, ids, plex)


@pytest.fixture
def sample(tmp_path: Path) -> Iterator[Sample]:
    yield make_sample(tmp_path)
    CUBES.clear()


def _picks(section: GenresTimeSection, view: str) -> list[Any]:
    chart = section.chart(view)
    assert chart is not None
    return [pick for row in chart.table_model().picks for pick in row if pick is not None]


def _rock(section: GenresTimeSection) -> Any:
    return next(pick for pick in _picks(section, "stream") if pick.key[1] == "rock")


def _played_section(qtbot: Any, sample: Sample, view: str = "stream") -> GenresTimeSection:
    assert sample.publish()["history_read"]
    section = _section(qtbot, sample.desktop())
    section.show_view(view)
    section.set_basis("played")
    return section


# ---- opening a cell straight from the chart ------------------------------------------------------
def test_opening_a_cell_by_the_year_played_lists_its_tracks(qtbot: Any, sample: Sample) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2020, 2020)
    pick = _picks(section, "stream")[0]
    assert pick.marks[0].needs_plays
    chart = section.chart("stream")
    assert chart is not None
    with qtbot.waitSignal(section.drill_requested) as opened:
        chart.opened.emit(pick)
    assert sample.listed(opened.args[0]) == pick.tracks


def test_enter_on_the_chart_and_its_table_lists_the_counted_tracks(
    qtbot: Any, sample: Sample
) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2020, 2021)
    chart = section.chart("stream")
    assert chart is not None
    targets = chart._targets
    index = next(i for i, target in enumerate(targets) if target.pick is not None)
    pick = targets[index].pick
    chart.setFocus()
    chart._focus = index
    with qtbot.waitSignal(section.drill_requested) as opened:
        QTest.keyClick(chart, Qt.Key.Key_Return)
    assert sample.listed(opened.args[0]) == pick.tracks
    card = section.card("stream")
    assert card is not None
    section._show_table(True)
    assert card.showing_table()
    table = card.table
    model = table.model()
    cell = next(
        model.index(row, column)
        for row in range(model.rowCount())
        for column in range(model.columnCount())
        if table._data.pick_at(row, column) is not None
    )
    wanted = table._data.pick_at(cell.row(), cell.column())
    table.setFocus()
    table.setCurrentIndex(cell)
    with qtbot.waitSignal(section.drill_requested) as opened:
        QTest.keyClick(table, Qt.Key.Key_Return)
    assert sample.listed(opened.args[0]) == wanted.tracks


def test_a_double_click_on_the_grid_lists_the_counted_tracks(qtbot: Any, sample: Sample) -> None:
    section = _played_section(qtbot, sample, "decades")
    chart = section.chart("decades")
    assert chart is not None
    qtbot.waitUntil(lambda: bool(chart._targets), timeout=10_000)
    found = next(
        (index, target)
        for index, target in enumerate(chart._targets)
        if target.pick is not None
        and target.pick.marks
        and chart._target_at(target.rect.center()) == index
    )
    _index, target = found
    assert target.pick.marks[0].needs_plays
    with qtbot.waitSignal(section.drill_requested) as opened:
        QTest.mouseDClick(chart, Qt.MouseButton.LeftButton, pos=target.rect.center().toPoint())
    assert sample.listed(opened.args[0]) == target.pick.tracks


# ---- the selection follows whose plays and the published read -----------------------------------
def test_show_tracks_never_keeps_another_accounts_selection(qtbot: Any, sample: Sample) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2020, 2020)
    pick = _rock(section)
    assert pick.tracks == 2
    section._picked(pick, False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    assert section.selection_plan().tracks == 2
    _choose_account(section, "Listener B")
    section.show_view("stream")
    current = _rock(section)
    assert current.tracks == 1
    plan = section.selection_plan()
    assert plan.kind in {"none", "counting"} or plan.tracks == current.tracks
    assert not section.show_button.isEnabled() or plan.tracks == current.tracks


def test_a_new_read_counts_the_selection_again(qtbot: Any, sample: Sample) -> None:
    section = _played_section(qtbot, sample)
    section.set_year_range(2021, 2021)
    pick = _rock(section)
    assert pick.tracks == 1
    section._picked(pick, False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    sample.plex.history.append(FakeHistory(7, 2, "6", _at(2021) + 10))
    assert sample.publish()["history_read"]
    assert sample.selected(pick.marks[0]) == {sample.ids[2], sample.ids[5]}
    section.plays_changed()
    section.show_view("stream")
    assert _rock(section).tracks == 2
    plan = section.selection_plan()
    assert plan.kind in {"none", "counting"} or plan.tracks == 2
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    assert section.selection_plan().tracks == 2


# ---- Played in follows the published read -------------------------------------------------------
def test_a_first_read_enables_played_in(qtbot: Any, sample: Sample) -> None:
    section = _section(qtbot, sample.desktop(FakeControl(sample)))
    section.show_view("stream")
    assert not _played_item(section).isEnabled()
    assert sample.publish()["history_read"]
    section.show_view("played")
    section.show_view("stream")
    assert _played_item(section).isEnabled()


def test_a_refusal_in_the_same_second_greys_played_in(
    qtbot: Any, sample: Sample, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = PlexPlaysStore.publish

    def same_second(store: PlexPlaysStore, read: Any, **options: Any) -> Any:
        return original(store, read, **{**options, "now": 1_780_000_000.0})

    monkeypatch.setattr(PlexPlaysStore, "publish", same_second)
    assert sample.publish()["history_read"]
    shown = sample.store.published("synthetic")
    assert shown is not None
    section = _section(qtbot, sample.desktop(FakeControl(sample)))
    section.show_view("played")
    section.set_mode("played", "years")
    section.set_basis("played")
    section.set_year_range(2020, 2020)
    chart = section.chart("played")
    assert chart is not None and chart.figure.years == (2020,)
    card = section.card("played")
    assert card is not None
    sample.plex.refuse_history = 403
    assert sample.publish()["history_read"] is False
    new = sample.store.published("synthetic")
    assert new is not None and new.key != shown.key and new.published_at == shown.published_at
    card.content.refresh_status()
    assert _played_item(section).isEnabled()  # the undated comparison still applies here
    assert not section.years.applies
    section.show_view("stream")
    assert not _played_item(section).isEnabled()
    assert "didn't share its play history" in _played_item(section).toolTip()


def test_refresh_on_another_view_sees_a_refusal(qtbot: Any, sample: Sample) -> None:
    section = _played_section(qtbot, sample)
    chart = section.chart("stream")
    assert chart is not None and chart.figure.timeline.basis == "played"
    sample.plex.refuse_history = 403
    assert sample.publish()["history_read"] is False
    section.refresh()
    assert not _played_item(section).isEnabled()
    assert "didn't share its play history" in _played_item(section).toolTip()
    # The chart counts by the earlier Year choice now, not zeros by the year played.
    chart = section.chart("stream")
    assert chart is not None and chart.figure.timeline.basis != "played"


# ---- a range over every year played -------------------------------------------------------------
def test_a_range_over_every_year_played_is_not_every_year(qtbot: Any, sample: Sample) -> None:
    section = _played_section(qtbot, sample, "played")
    section.set_mode("played", "years")
    chart = section.chart("played")
    assert chart is not None and chart.figure.undated == 6
    section.set_year_range(2019, 2021)
    assert section.year_span() == YearSpan(2019, 2021, "played")
    chart = section.chart("played")
    assert chart is not None and chart.figure.undated == 0


# ---- whole rows, the styles panel and the selection's level -------------------------------------
def test_the_no_genre_row_opens_its_played_track(sample: Sample) -> None:
    assert sample.publish()["history_read"]
    rows = timeline_from(sample.series(level="genre")).series
    pick = series_pick(next(row for row in rows if row.key == "none"))
    assert pick is not None and pick.tracks == 1
    assert sample.selected(pick.marks[0]) == {sample.ids[4]}


def test_the_other_row_keeps_its_rule(sample: Sample) -> None:
    assert sample.publish()["history_read"]
    series = sample.series(rules=_rules(other="always"))
    pick = series_pick(next(row for row in timeline_from(series).series if row.key == "other"))
    assert pick is not None and pick.tracks == 1
    assert sample.selected(pick.marks[0]) == {sample.ids[2]}


def test_the_largest_styles_are_ranked_within_the_selected_year(qtbot: Any, tmp_path: Path) -> None:
    genres = (
        "Blues Rock",
        "Art Rock",
        "Garage Rock",
        "Hard Rock",
        "Indie Rock",
        "Progressive Rock",
        "Psychedelic Rock",
    )
    tracks = [
        Track("Example", None, f"Release {i}", f"Song {i}", 1990, (genre,))
        for i, genre in enumerate(genres)
    ]
    factory, ids = build_library(tmp_path, tracks)
    plex = FakePlex(
        tracks=[
            FakeTrack(str(i + 1), [f"{REMOTE}/{i:03d} {track.title}.mp3"])
            for i, track in enumerate(tracks)
        ],
        history=[FakeHistory(1, 1, "1", _at(2020))]
        + [
            FakeHistory(2 + i * 2 + j, 1, str(i + 2), _at(2021)) for i in range(6) for j in range(2)
        ],
    )
    found = Sample(tmp_path, factory, ids, plex)
    assert found.publish()["history_read"]
    section = _section(qtbot, found.desktop())
    section.show_view("stream")
    section.set_level("families")
    section.set_basis("played")
    pick = next(pick for pick in _picks(section, "stream") if pick.key[1:3] == ("rock", "2020"))
    section._picked(pick, False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    assert section.selection_plan().tracks == 1
    qtbot.waitUntil(lambda: bool(section.panel.styles.rows()), timeout=10_000)
    rows = [(label, count) for label, count, _colour in section.panel.styles.rows()]
    assert rows == [("Blues Rock", 1)]


def test_the_selection_opens_tracks_under_played_in(qtbot: Any, sample: Sample) -> None:
    assert sample.publish()["history_read"]
    section = _section(qtbot, sample.desktop())
    section.show_view("stream")
    section.set_measure("albums")
    section.set_basis("played")
    chart = section.chart("stream")
    assert chart is not None and chart.figure.timeline.measure == "plays"
    section._picked(_picks(section, "stream")[0], False)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
    drill = section.selection_drill()
    assert drill is not None and drill["level"] == "tracks"
