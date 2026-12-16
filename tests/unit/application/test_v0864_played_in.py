"""0.8.64: "Played in" on the Genre explorer's Year choice (the data layer and the operations).

Under Played in each play is placed at the year it was played (Plex's play history; local
time). The series figures count plays only, the year range keeps the years played, and every
mark opens exactly the tracks its cell counted (the plays live outside the database, so a mark
by the year played has its tracks counted again from the plays copies). JRiver's and Kodi's
plays, and your Plex plays from before the history, have no date: they are reported apart.

A fake Plex server, generic account names, no network.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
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
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.automation.genre_history_operations import GenreHistoryOperations
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES
from beatneat.domain.genre_marks import DATE_BASES, GenreMark, YearSpan

PLEX_ROOT = "/share/Music"


def _at(year: int) -> int:
    return int(datetime(year, 6, 15, 12, tzinfo=UTC).timestamp())


# Everyone's dated plays: 2015 Hells Bells (B); 2020 Dreams (A) and Go Your Own Way (B);
# 2021 Little Lies (A); 2023 Dreams twice (B) and Little Lies (A). Without a date: Dreams 3
# (A counted 4, one of them dated) and Big Love 3 (A).
PLAYED = {0: {2020, 2023}, 1: {2020}, 3: {2021, 2023}, 5: {2015}}


def _file(index: int) -> str:
    return f"{PLEX_ROOT}/{index:03d} {TRACKS[index].title}.mp3"


@dataclass
class Library:
    factory: Any
    ids: list[int]
    plex: FakePlex
    cache: Path
    tmp: Path

    def source(self, account: str = "") -> PlexPlays:
        return PlexPlays(self.cache, "config-1", account)

    def read(self) -> dict[str, Any]:
        result = read_plex_plays(
            PlexPlaysSetup(
                "config-1",
                "7",
                self.plex.client(),
                PlexPathMapper(str(self.tmp / "Music"), PLEX_ROOT),
            ),
            PlexPlaysStore(self.cache),
            owner="test",
            pause=0,
            sleep=lambda _s: None,
        )
        if result.get("status") == "read":
            name_token_account(self.cache, 1)  # too few tracks for the plays to name it
        CUBES.clear()
        return result

    def played_in(self, years: set[int] | None = None) -> set[int]:
        """The tracks with a dated play in ``years`` (every year: None)."""

        return {
            self.ids[index] for index, played in PLAYED.items() if years is None or played & years
        }


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    factory, ids = build_library(tmp_path)
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [_file(0)], plays=4),
            FakeTrack("2", [_file(1)]),
            FakeTrack("3", [_file(2)], plays=3),
            FakeTrack("4", [_file(3)], plays=2),
            FakeTrack("6", [_file(5)]),
        ],
        history=[
            FakeHistory(1, 1, "1", _at(2020)),
            FakeHistory(2, 2, "1", _at(2023)),
            FakeHistory(3, 2, "1", _at(2023)),
            FakeHistory(4, 2, "2", _at(2020)),
            FakeHistory(5, 1, "4", _at(2021)),
            FakeHistory(6, 1, "4", _at(2023)),
            FakeHistory(7, 2, "6", _at(2015)),
        ],
    )
    found = Library(factory, ids, plex, tmp_path / "cache", tmp_path)
    assert found.read()["status"] == "read"
    yield found
    CUBES.clear()


def _rules(plays: str = "sum") -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", basis="release", plays=plays)


def _series(library: Library, **options: Any) -> Any:
    options.setdefault("plays_sources", [library.source()])
    options.setdefault("rules", _rules())
    options.setdefault("measure", "plays")
    if "span" not in options:
        options.setdefault("basis", "played")
    return reads.read_series(library.factory, **options)


# ---- the domain ---------------------------------------------------------------------------------
def test_played_is_a_year_basis_of_marks_and_ranges() -> None:
    assert "played" in DATE_BASES
    span = YearSpan(2020, 2021, "played")
    assert span.contains(2020) and not span.contains(2019)
    mark = GenreMark(
        "cell",
        family="rock",
        grain="decade",
        period="2020",
        basis="played",
        account="Listener B",
        plays="highest",
        year_from=2020,
        year_to=2021,
    )
    assert mark.needs_plays and mark.span == span
    assert GenreMark.decoded(mark.encoded()) == mark
    assert GenreMark("family", family="rock", basis="played").needs_plays
    assert GenreMark("period", grain="year", period="2020", basis="played").needs_plays
    assert not GenreMark("cell", family="rock", grain="year", period="1977").needs_plays
    with pytest.raises(ValueError, match="year played"):
        GenreMark("album", album="x", basis="played")
    with pytest.raises(ValueError, match="year played counts tracks"):
        GenreMark(
            "cell", family="rock", grain="year", period="2020", basis="played", counted="albums"
        )
    with pytest.raises(ValueError, match="whose plays"):
        GenreMark("cell", family="rock", grain="year", period="1977", account="Listener B")


# ---- the series ---------------------------------------------------------------------------------
def test_the_series_by_year_played_counts_what_by_year_played_counts(library: Library) -> None:
    series = _series(library, level="family", grain="year")
    by_year = reads.read_played_by_year(
        library.factory, plays_sources=[library.source()], rules=_rules()
    )
    assert series.basis == "played" and series.measure == "plays"
    assert series.periods == tuple(str(year) for year in range(2015, 2024))
    cells = {(cell.period, cell.key): cell.value for cell in series.cells}
    assert cells == pytest.approx({(str(c.year), c.key): c.plays for c in by_year.cells})
    totals = {key: value for key, value in series.period_totals.items() if value}
    assert totals == pytest.approx({"2015": 1.0, "2020": 2.0, "2021": 1.0, "2023": 3.0})
    # The plays without a date are reported apart, never drawn.
    assert "no date" in series.note
    assert all(cell.period == "unknown" for cell in series.unknown)


def test_decades_and_the_year_range_keep_to_the_years_played(library: Library) -> None:
    decades = _series(library, grain="decade")
    assert decades.periods == ("2010", "2020")
    assert decades.period_totals == pytest.approx({"2010": 1.0, "2020": 6.0})
    span = YearSpan(2020, 2021, "played")
    ranged = _series(library, grain="year", span=span)
    assert ranged.periods == ("2020", "2021") and ranged.span == span
    assert sum(ranged.period_totals.values()) == pytest.approx(3.0)
    assert {cell.mark.span for cell in ranged.cells} == {span}
    with pytest.raises(ValueError, match="Played in counts plays"):
        _series(library, measure="tracks")


@pytest.mark.parametrize(
    ("span", "grain"),
    [
        (None, "year"),
        (YearSpan(2020, 2023, "played"), "year"),
        (YearSpan(2015, 2021, "played"), "decade"),
    ],
)
def test_every_mark_opens_exactly_the_tracks_it_counted(
    library: Library, span: YearSpan | None, grain: str
) -> None:
    options: dict[str, Any] = {"grain": grain, "named_families": 1}
    if span is not None:
        options["span"] = span
    found = _series(library, **options)
    assert found.cells
    for cell in found.cells:
        chosen = reads.selection(library.factory, [cell.mark], plays_sources=[library.source()])
        assert chosen.tracks == cell.tracks, cell
    for period in found.periods:
        start = int(period)
        years = set(range(start, start + (10 if grain == "decade" else 1)))
        if span is not None:
            years &= set(range(span.first, span.last + 1))
        wanted = library.played_in(years)
        chosen = reads.selection(
            library.factory, [found.period_marks[period]], plays_sources=[library.source()]
        )
        assert chosen.tracks == len(wanted), period
        page = reads.selection_page(library.factory, chosen, limit=50)
        assert {record.id for record in page} == wanted


def test_a_whole_family_counts_each_track_played_once(library: Library) -> None:
    span = YearSpan(2020, 2023, "played")
    found = _series(library, grain="year", span=span)
    # Dreams and Little Lies were played in two years each: their family counts them once.
    rock = found.key_tracks.get("rock")
    assert rock is not None and rock < sum(
        cell.tracks for cell in found.cells if cell.key == "rock"
    )
    for key in found.keys:
        mark = GenreMark(
            "family",
            family=key,
            basis="played",
            counting="split",
            year_from=span.first,
            year_to=span.last,
        )
        chosen = reads.selection(library.factory, [mark], plays_sources=[library.source()])
        assert chosen.tracks == found.key_tracks[key], key


def test_a_style_counts_each_track_played_once_in_the_chosen_years(library: Library) -> None:
    # The selection panel's largest styles: each style's tracks played in the selected years,
    # each once, as Library lists that style's cells of those years.
    span = YearSpan(2020, 2023, "played")
    chosen = frozenset({"2020", "2021", "2023"})
    found = _series(
        library, level="genre", family="rock", grain="year", span=span, key_periods=chosen
    )
    rock = [cell for cell in found.cells if cell.key == "rock" and cell.period in chosen]
    # Dreams (2020, 2023), Go Your Own Way (2020), Little Lies (2021, 2023): five cells' tracks,
    # three tracks.
    assert sum(cell.tracks for cell in rock) == 5
    assert found.key_tracks["rock"] == 3
    for key in found.keys:
        marks = [cell.mark for cell in found.cells if cell.key == key and cell.period in chosen]
        if not marks:
            assert not found.key_tracks.get(key), key
            continue
        opened = reads.selection(library.factory, marks, plays_sources=[library.source()])
        assert opened.tracks == found.key_tracks[key], key
    # One year only: Little Lies (2021).
    one = _series(
        library,
        level="genre",
        family="rock",
        grain="year",
        span=span,
        key_periods=frozenset({"2021"}),
    )
    assert one.key_tracks["rock"] == 1
    # The cells are the same, whichever years count (and rank) the keys.
    assert one.cells == found.cells and set(one.keys) == set(found.keys)


def test_whose_plays_follow_the_account_and_its_marks(library: Library) -> None:
    theirs = _series(library, grain="year", plays_sources=[library.source("Listener B")])
    assert sum(theirs.period_totals.values()) == pytest.approx(4.0)
    assert {cell.mark.account for cell in theirs.cells} == {"Listener B"}
    cell = next(cell for cell in theirs.cells if cell.period == "2020")
    # Counted again from everyone's copy: the mark's own account decides.
    again = reads.selection(library.factory, [cell.mark], plays_sources=[library.source()])
    assert again.tracks == cell.tracks == 1


def test_the_years_strip_counts_the_tracks_played_each_year(library: Library) -> None:
    found = reads.read_years(library.factory, basis="played", plays_sources=[library.source()])
    assert found.basis == "played"
    assert found.years == ((2015, 1), (2020, 2), (2021, 1), (2023, 2))
    # Dreams and Big Love have plays without a date.
    assert found.unknown == 2


def test_played_in_says_why_it_cannot_count(library: Library, tmp_path: Path) -> None:
    assert reads.played_in_problem([library.source()]) == ""
    assert "isn't set up" in reads.played_in_problem([])
    unread = PlexPlays(tmp_path / "elsewhere", "config-1", "")
    assert "not been read" in reads.played_in_problem([unread])
    library.plex.refuse_history = 403
    assert library.read()["history_read"] is False
    assert "didn't share its play history" in reads.played_in_problem([library.source()])
    # Stored history counts nowhere after a refusal: no year played has plays.
    assert not _series(library, grain="year").cells


# ---- the other figures under a range of years played ---------------------------------------
def test_by_year_played_keeps_to_the_year_range(library: Library) -> None:
    span = YearSpan(2020, 2021, "played")
    found = reads.read_played_by_year(
        library.factory, plays_sources=[library.source()], rules=_rules(), span=span
    )
    assert found.years == (2020, 2021)
    assert found.plays == pytest.approx(3.0) and found.undated == 0
    assert "range" in found.note
    # A range of the tracks' own years keeps their plays, every year played.
    tracks = reads.read_played_by_year(
        library.factory,
        plays_sources=[library.source()],
        rules=_rules(),
        span=YearSpan(1977, 1977, "release"),
    )
    assert tracks.years == (2020, 2023)
    assert tracks.plays == pytest.approx(7.0)  # Dreams 6 (3 without a date), Go Your Own Way 1
    assert tracks.undated == pytest.approx(3.0)
    for cell in tracks.cells:
        assert cell.mark is not None
        chosen = reads.selection(library.factory, [cell.mark], plays_sources=[library.source()])
        assert chosen.tracks == len(cell.track_ids)


def test_owned_and_played_counts_the_plays_of_the_years_played(library: Library) -> None:
    whole = reads.read_owned_played(
        library.factory, plays_sources=[library.source()], rules=_rules()
    )
    ranged = reads.read_owned_played(
        library.factory,
        plays_sources=[library.source()],
        rules=_rules(),
        span=YearSpan(2020, 2021, "played"),
    )
    assert ranged.plays == pytest.approx(3.0)
    assert ranged.tracks == pytest.approx(whole.tracks)
    assert [row.track_share for row in ranged.rows] == pytest.approx(
        [row.track_share for row in whole.rows]
    )
    assert "range" in ranged.note


# ---- the operations --------------------------------------------------------------------------
@pytest.fixture
def operations(library: Library, monkeypatch: pytest.MonkeyPatch) -> GenreHistoryOperations:
    def sources(_factory: Any, _cache_dir: Any, account: str | None = None) -> tuple[Any, ...]:
        return (library.source(account or ""),)

    monkeypatch.setattr(reads, "default_plays_sources", sources)
    return GenreHistoryOperations(library.factory, data_dir=library.cache)


def test_the_series_operation_takes_played(operations: GenreHistoryOperations) -> None:
    found = operations.invoke("analytics.genres.series", {"basis": "played", "grain": "year"})
    assert found["basis"] == "played" and found["measure"] == "plays"
    ranged = operations.invoke(
        "analytics.genres.series",
        {"basis": "played", "grain": "year", "year_from": 2020, "year_to": 2021},
    )
    assert ranged["periods"] == ["2020", "2021"]
    cell = ranged["cells"][0]
    chosen = operations.invoke("analytics.genres.select", {"marks": [cell["mark"]]})
    assert chosen["total"] == cell["tracks"]
    # analytics.tracks counts a mark by the year played again from the plays too.
    from beatneat.automation.analytics_operations import AnalyticsOperations

    listed = AnalyticsOperations(
        operations._factory,
        document=lambda item: item,
        plays_sources=lambda: reads.default_plays_sources(operations._factory, None),
    ).tracks(facets=[cell["mark"]["facet"]])
    assert listed["total"] == cell["tracks"]
    with pytest.raises(ValueError, match="Played in counts plays"):
        operations.invoke("analytics.genres.series", {"basis": "played", "measure": "tracks"})


def test_owned_played_includes_the_yearly_comparison(
    operations: GenreHistoryOperations,
) -> None:
    played = {"basis": "played", "year_from": 2020, "year_to": 2021}
    owned = operations.invoke("analytics.genres.owned_played", played)
    assert owned["plays"] == pytest.approx(3.0)
    years = owned["by_year"]
    assert years["years"] == [2020, 2021] and years["undated"] == 0
    whole = operations.invoke("analytics.genres.owned_played", {"basis": "played"})["by_year"]
    assert whole["undated"] > 0
    cell = whole["cells"][0]
    picked = operations.invoke("analytics.genres.select", {"marks": [cell["mark"]]})
    assert picked["total"] == cell["tracks"]
    assert "by_year" not in operations.invoke("analytics.genres.owned_played", {})
    with pytest.raises(ValueError, match="Unknown Genres over time operation"):
        operations.invoke("analytics.genres.played_by_year", played)


@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("analytics.genres.overview", {}),
        ("analytics.genres.flows", {}),
        ("analytics.genres.graph", {}),
        ("analytics.genres.taxonomy", {}),
        ("analytics.genres.artists", {"text": "Fleetwood"}),
        ("analytics.genres.evolution", {"artists": ["Fleetwood Mac"]}),
        ("analytics.genres.grid", {}),
        ("analytics.genres.fingerprints", {}),
        ("analytics.genres.lifecycles", {}),
    ],
)
def test_the_other_figures_say_they_count_by_the_tracks_own_years(
    operations: GenreHistoryOperations, operation: str, arguments: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="Played in"):
        operations.invoke(operation, {**arguments, "basis": "played"})
