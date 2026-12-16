"""0.8.64: "Played in" on the Genre explorer's Year choice.

* Played in is offered where the shown view can place plays at the year they were played
  (Streams, Grid, Lines, Families, Owned and played); elsewhere, and while the plays have no
  dates (no Plex read yet, or a read without the play history), it is greyed with the reason;
* chosen, Count is plays (greyed, saying why), the year range keeps years played, and whose
  plays follow Owned and played's choice (the strip's counts too);
* every plays figure follows that choice, Count = Plays by a track's own year too;
* a view that can't follow it counts by the earlier Year choice, every year, and says why;
* By year played follows the year range (years played, or the tracks' own years);
* Show N tracks under a range of years played is exactly what the Library lists, and the
  largest styles count each track played in the selected years once, as Library lists them.

Synthetic data and a fake Plex server only.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_marks import YearSpan
from beatneat.ui.genres_extras import OwnedPlayedView
from beatneat.ui.genres_time_charts import series_pick
from beatneat.ui.genres_time_data import GenreHistorySource
from beatneat.ui.genres_time_section import PLAYED_MEASURE, GenresTimeSection
from beatneat.ui.genres_time_source import SyntheticGenresSource, TimelineQuery

REMOTE = "/test/music"


class Recording(SyntheticGenresSource):
    """The synthetic library, keeping each timeline's query."""

    def __init__(self) -> None:
        super().__init__(scale=4_000)
        self.queries: list[TimelineQuery] = []

    def timeline(self, query: TimelineQuery) -> Any:
        self.queries.append(query)
        return super().timeline(query)


def _section(qtbot: Any, source: Any) -> GenresTimeSection:
    CUBES.clear()
    section = GenresTimeSection(source, background=lambda: False)
    qtbot.addWidget(section)
    section.resize(1_300, 900)
    section.show()
    qtbot.waitExposed(section)
    section.shown()
    return section


def _played_item(section: GenresTimeSection) -> Any:
    model = section.basis.model()
    return model.item(section.basis.findData("played"))  # type: ignore[attr-defined]


def test_played_in_is_offered_where_it_can_count(qtbot: Any) -> None:
    source = Recording()
    section = _section(qtbot, source)
    section.show_view("stream")
    item = _played_item(section)
    assert item is not None and item.text() == "Played in" and item.isEnabled()
    section.set_basis("played")
    query = source.queries[-1]
    assert (query.basis, query.measure) == ("played", "plays")
    measure = section.choices["measure"]
    assert not measure.applies and measure.reason == PLAYED_MEASURE
    section.set_year_range(2020, 2022)
    assert source.queries[-1].years == YearSpan(2020, 2022, "played")
    assert section.year_span("stream") == YearSpan(2020, 2022, "played")
    # A view that counts tracks by their own year: Played in greyed there, with the reason.
    section.show_view("moodtempo")
    assert not _played_item(section).isEnabled()
    reason = _played_item(section).toolTip()
    assert "Played in doesn't apply" in reason
    assert not section.years.applies and "Played in" in section.years.toolTip()
    assert section.year_span("moodtempo") is None
    assert section.view_basis("moodtempo") == "original"
    # Back on a time view, Played in and its range count again.
    section.show_view("decades")
    assert section.years.applies
    assert source.queries[-1].basis == "played" and source.queries[-1].granularity == "decade"
    section.set_basis("release")
    assert section.choices["measure"].applies


def test_played_in_is_greyed_while_the_plays_have_no_dates(qtbot: Any) -> None:
    source = Recording()
    source.played_problem = "Plex didn't share its play history at the last read."
    section = _section(qtbot, source)
    section.show_view("stream")
    item = _played_item(section)
    assert not item.isEnabled() and item.toolTip() == source.played_problem
    section.set_basis("played")  # chosen anyway (as by an older saved state)
    assert not section.years.applies
    assert source.queries[-1].basis == "original"  # the earlier choice, not zeros


def test_owned_and_played_offers_the_undated_comparison_even_without_plex_dates(qtbot: Any) -> None:
    source = Recording()
    source.played_problem = "Plex didn't share its play history at the last read."
    section = _section(qtbot, source)
    assert not _played_item(section).isEnabled()
    section.show_view("played")
    assert _played_item(section).isEnabled()
    section.set_basis("played")
    assert not section.years.applies
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    assert "No dates" in [row[0][0] for row in card.content.chart.table_model().rows]


def test_played_in_owns_the_yearly_comparison_and_follows_the_year_range(qtbot: Any) -> None:
    source = Recording()
    section = _section(qtbot, source)
    section.show_view("played")
    assert not section.mode_switch.isVisible()
    section.set_basis("played")
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    labels = [row[0][0] for row in card.content.chart.table_model().rows]
    assert "You own" in labels and "No dates" in labels
    section.set_year_range(2020, 2022)
    assert section.years.applies
    assert source.calls[-1] == "years:played:2020-2022"
    assert "No dates" not in [row[0][0] for row in card.content.chart.table_model().rows]
    section.set_basis("original")
    section.set_year_range(1970, 1979)
    assert card.content.chart.table_model().headings[0] == "Family"


def test_old_played_year_view_and_saved_mode_open_played_in(qtbot: Any) -> None:
    section = GenresTimeSection(Recording(), background=lambda: False, basis="years")
    qtbot.addWidget(section)
    assert section.basis.currentData() == "played"
    section.show_view("played_by_year")
    assert section.current_view() == "played" and section.played_chosen()
    section.set_basis("release")
    section.set_mode("played", "years")
    assert section.played_chosen()
    section.set_mode("played", "all")
    assert section.basis.currentData() == "release"


def test_played_in_counts_whose_plays_owned_and_played_counts(qtbot: Any) -> None:
    source = Recording()
    section = _section(qtbot, source)
    section.show_view("played")
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    box = card.content.account_box
    box.addItem("Listener B", "Listener B")
    box.setCurrentIndex(box.count() - 1)
    section.show_view("stream")
    section.set_basis("played")
    assert source.queries[-1].account == "Listener B"
    assert "years:played:Listener B" in source.calls
    assert "played_in:Listener B" in source.calls


def _choose_account(section: GenresTimeSection, name: str) -> None:
    section.show_view("played")
    card = section.card("played")
    assert card is not None and isinstance(card.content, OwnedPlayedView)
    box = card.content.account_box
    if box.findData(name) < 0:
        box.addItem(name, name)
    box.setCurrentIndex(box.findData(name))


def test_every_plays_figure_follows_whose_plays(qtbot: Any) -> None:
    source = Recording()
    section = _section(qtbot, source)
    _choose_account(section, "Listener B")
    section.show_view("stream")
    section.set_basis("release")
    section.set_measure("plays")
    query = source.queries[-1]
    assert (query.basis, query.measure, query.account) == ("release", "plays", "Listener B")
    for view in ("decades", "lifecycle", "families"):
        section.show_view(view)
        query = source.queries[-1]
        assert (query.measure, query.account) == ("plays", "Listener B"), view
    # Another account: the plays figures are read again with it, together.
    _choose_account(section, "Listener A")
    for view in ("stream", "decades", "lifecycle", "families"):
        before = len(source.queries)
        section.show_view(view)
        assert len(source.queries) > before, view
        assert source.queries[-1].account == "Listener A", view
    # Counting tracks: whose plays don't matter.
    section.set_measure("tracks")
    assert source.queries[-1].account is None


# ---- the real data layer ----------------------------------------------------------------------
def _at(year: int) -> int:
    return int(datetime(year, 6, 15, 12, tzinfo=UTC).timestamp())


@pytest.fixture
def plex_library(tmp_path: Path) -> Any:
    factory, _ids = build_library(tmp_path)
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{REMOTE}/000 {TRACKS[0].title}.mp3"], plays=4),
            FakeTrack("2", [f"{REMOTE}/001 {TRACKS[1].title}.mp3"]),
            FakeTrack("4", [f"{REMOTE}/003 {TRACKS[3].title}.mp3"], plays=2),
            FakeTrack("6", [f"{REMOTE}/005 {TRACKS[5].title}.mp3"]),
        ],
        history=[
            FakeHistory(1, 1, "1", _at(2020)),
            FakeHistory(2, 2, "1", _at(2023)),
            FakeHistory(3, 2, "2", _at(2020)),
            FakeHistory(4, 1, "4", _at(2021)),
            FakeHistory(5, 1, "4", _at(2023)),
            FakeHistory(6, 2, "6", _at(2015)),
        ],
    )
    result = read_plex_plays(
        PlexPlaysSetup(
            "config", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), REMOTE)
        ),
        PlexPlaysStore(tmp_path / "cache"),
        owner="test",
        pause=0,
        sleep=lambda _s: None,
    )
    assert result["status"] == "read"
    name_token_account(tmp_path / "cache", 1)  # too few tracks for the plays to name it

    class Source(GenreHistorySource):
        def _plays(self, factory: Any, account: str | None = None) -> Any:
            return (PlexPlays(tmp_path / "cache", "config", account or ""),)

    yield Source(lambda: factory)
    CUBES.clear()


def test_show_tracks_is_what_was_counted_under_a_range_of_years_played(
    qtbot: Any, plex_library: Any
) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("stream")
    assert _played_item(section).isEnabled()
    section.set_basis("played")
    section.set_year_range(2020, 2023)
    card = section.card("stream")
    assert card is not None
    chart = card.content
    figure = chart.figure
    assert figure is not None and figure.timeline.basis == "played"
    picks = [pick for row in chart.table_model().picks for pick in row if pick is not None]
    assert picks
    rows = [found for item in figure.timeline.series if (found := series_pick(item)) is not None]
    assert rows
    for pick in (*picks, *rows):
        section._picked(pick, False)
        qtbot.waitUntil(lambda: section.selection_plan().kind == "marks", timeout=10_000)
        assert section.selection_plan().tracks == pick.tracks, pick.label
        section.selection.clear()


def test_largest_styles_count_each_track_played_once(qtbot: Any, plex_library: Any) -> None:
    section = _section(qtbot, plex_library)
    section.show_view("stream")
    section.set_level("families")
    section.set_basis("played")
    section.set_year_range(2020, 2023)
    card = section.card("stream")
    assert card is not None
    chosen = {"2020", "2021", "2023"}
    picks = [
        pick
        for row in card.content.table_model().picks
        for pick in row
        if pick is not None and pick.key[1] == "rock" and pick.key[2] in chosen
    ]
    assert len(picks) == 3
    for pick in picks:
        section._picked(pick, True)
    qtbot.waitUntil(lambda: bool(section.panel.styles.rows()), timeout=10_000)
    qtbot.waitUntil(lambda: section.selection_plan().tracks > 0, timeout=10_000)
    rows = {name: count for name, count, _colour in section.panel.styles.rows()}
    # Dreams (2020, 2023), Go Your Own Way (2020) and Little Lies (2021, 2023): three tracks,
    # not the five a sum of the years would give.
    assert rows["Rock"] == 3
    shown = section.selection_plan().tracks
    assert shown == 3 and max(rows.values()) <= shown
    # Each style's count is what Library lists for that style in the selected years.
    timeline = plex_library.timeline(
        TimelineQuery(
            measure="plays",
            basis="played",
            level="subgenres",
            family="rock",
            years=YearSpan(2020, 2023, "played"),
        )
    )
    checked = 0
    for item in timeline.series:
        if item.other or item.label not in rows:
            continue
        marks = [
            item.marks[j]
            for j, period in enumerate(timeline.periods)
            if period.key in chosen and item.marks[j] is not None
        ]
        found = plex_library.selection(marks, AnalyticsFilters(), item.label, "tracks")
        assert found is not None and found[1] == rows[item.label], item.label
        checked += 1
    assert checked == len(rows)


def test_count_plays_follows_whose_plays_on_real_data(qtbot: Any, plex_library: Any) -> None:
    section = _section(qtbot, plex_library)
    _choose_account(section, "Listener B")
    section.show_view("stream")
    section.set_basis("release")
    section.set_measure("plays")
    card = section.card("stream")
    assert card is not None
    qtbot.waitUntil(lambda: card.content.figure is not None, timeout=10_000)
    figure = card.content.figure
    assert figure.timeline.measure == "plays" and figure.timeline.basis == "release"
    factory = plex_library._factory()
    whose = {
        name: reads.read_series(
            factory,
            level="family",
            grain="year",
            measure="plays",
            basis="release",
            plays_sources=plex_library._plays(factory, name),
        ).total
        for name in ("", "Listener B")
    }
    assert whose[""] != whose["Listener B"]
    assert sum(figure.timeline.totals) == pytest.approx(whose["Listener B"])
