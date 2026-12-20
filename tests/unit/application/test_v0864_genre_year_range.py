"""0.8.64: the Genre explorer's year range in the data layer.

A range (``YearSpan``: first and last year by a year basis) keeps every figure to the tracks of
those years, counted from the one remembered read; the series keep reporting the tracks of an
unknown year; a decade only partly inside says which years it counts; every mark keeps to the
range, so its count is what Library lists for it; the Analytics filter narrows the tracks first;
the automation operations take the same range.

Synthetic tracks only.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.unit.application.genre_history_support import TRACKS, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES
from beatneat.automation.genre_history_operations import GenreHistoryOperations
from beatneat.domain.analytics import AnalyticsFilters
from beatneat.domain.genre_marks import GenreMark, YearSpan

type Factory = sessionmaker[Session]


@pytest.fixture(autouse=True)
def _forget() -> Iterator[None]:
    CUBES.clear()
    yield
    CUBES.clear()


@pytest.fixture
def factory(tmp_path: Path) -> Factory:
    found, _ids = build_library(tmp_path)
    return found


def _years(basis: str = "release") -> Counter[int | None]:
    if basis == "added":
        return Counter(track.added for track in TRACKS)
    return Counter(track.year for track in TRACKS)


# ---- the value ----------------------------------------------------------------------------------
def test_a_year_span_is_checked_and_names_its_decades_and_years() -> None:
    span = YearSpan(1975, 1994, "release")
    assert span.decades() == (1970, 1980, 1990)
    assert span.contains(1975) and span.contains(1994)
    assert not span.contains(1974) and not span.contains(None)
    assert span.years_of("1970", "decade") == (1975, 1979)
    assert span.years_of("1980", "decade") == (1980, 1989)
    assert span.years_of("1960", "decade") is None
    assert span.years_of("1984", "year") == (1984, 1984)
    assert span.text() == "1975 to 1994"
    assert YearSpan(1984, 1984).text() == "1984"
    with pytest.raises(ValueError):
        YearSpan(1995, 1994)
    with pytest.raises(ValueError):
        YearSpan(1700, 1994)
    with pytest.raises(ValueError):
        YearSpan(1975, 1994, "someday")  # type: ignore[arg-type]


def test_a_mark_takes_both_years_or_neither_and_never_an_unknown_period() -> None:
    mark = GenreMark("family", family="rock", basis="release", year_from=1975, year_to=1994)
    assert mark.span == YearSpan(1975, 1994, "release")
    assert GenreMark.from_document(mark.document()) == mark
    with pytest.raises(ValueError):
        GenreMark("family", family="rock", year_from=1975)
    with pytest.raises(ValueError):
        GenreMark("family", family="rock", year_from=1995, year_to=1994)
    with pytest.raises(ValueError):
        GenreMark(
            "cell",
            family="rock",
            grain="year",
            period="unknown",
            year_from=1975,
            year_to=1994,
        )


# ---- the strip's counts -------------------------------------------------------------------------
@pytest.mark.parametrize("basis", ["release", "original", "added"])
def test_the_years_count_each_track_once_by_the_chosen_year(factory: Factory, basis: str) -> None:
    found = reads.read_years(factory, basis=basis)  # type: ignore[arg-type]
    expected = _years(basis)
    unknown = expected.pop(None, 0)
    assert found.basis == basis
    assert dict(found.years) == expected
    assert found.unknown == unknown
    assert found.tracks == len(TRACKS)
    assert (found.first, found.last) == (min(expected), max(expected))


def test_the_analytics_years_filter_narrows_the_strip_first(factory: Factory) -> None:
    filters = AnalyticsFilters(year_from=1980, year_to=1989)
    found = reads.read_years(factory, basis="release", filters=filters)
    assert {year for year, _tracks in found.years} <= set(range(1980, 1990))
    assert sum(tracks for _year, tracks in found.years) == sum(
        1 for track in TRACKS if track.year is not None and 1980 <= track.year <= 1989
    )
    assert found.unknown == 0  # a range in the filter leaves the unknown years out


# ---- series -------------------------------------------------------------------------------------
@pytest.mark.parametrize("level", ["family", "genre"])
def test_a_ranged_series_has_only_the_range_years_and_reports_the_unknown(
    factory: Factory, level: str
) -> None:
    span = YearSpan(1975, 1987, "release")
    series = reads.read_series(
        factory,
        level=level,  # type: ignore[arg-type]
        grain="year",
        basis="release",
        span=span,
    )
    assert series.span == span
    assert series.periods == tuple(str(year) for year in range(1975, 1988))
    assert {cell.period for cell in series.cells} <= set(series.periods)
    assert series.unknown_tracks == 1
    whole = reads.read_series(factory, level=level, grain="year", basis="release")  # type: ignore[arg-type]
    for cell in series.cells:
        same = next(
            other for other in whole.cells if (other.period, other.key) == (cell.period, cell.key)
        )
        assert cell.tracks == same.tracks
        assert cell.value == same.value


def test_every_ranged_mark_opens_exactly_what_library_lists(factory: Factory) -> None:
    span = YearSpan(1975, 1987, "release")
    for level in ("family", "genre"):
        for grain in ("year", "decade"):
            series = reads.read_series(
                factory,
                level=level,  # type: ignore[arg-type]
                grain=grain,  # type: ignore[arg-type]
                basis="release",
                span=span,
            )
            for cell in series.cells:
                assert cell.mark is not None
                assert cell.mark.span == span
                assert library_count(factory, [cell.mark]) == cell.tracks, (level, grain, cell)
    rock = GenreMark("family", family="rock", basis="release", year_from=1975, year_to=1987)
    in_range = reads.read_series(factory, level="family", grain="year", basis="release", span=span)
    assert library_count(factory, [rock]) == sum(
        cell.tracks for cell in in_range.cells if cell.key == "rock"
    )


def test_a_decade_partly_inside_counts_and_names_only_its_years(factory: Factory) -> None:
    span = YearSpan(1977, 1984, "release")
    series = reads.read_series(factory, level="family", grain="decade", basis="release", span=span)
    assert series.periods == ("1970", "1980")
    seventies = [cell for cell in series.cells if cell.period == "1970"]
    assert sum(cell.tracks for cell in seventies) == sum(
        1 for track in TRACKS if track.year is not None and 1977 <= track.year <= 1979
    )
    mark = next(cell.mark for cell in seventies if cell.mark is not None)
    assert "(1977 to 1979)" in reads.mark_label(mark)
    whole_decade = YearSpan(1970, 1989, "release")
    full = reads.read_series(
        factory, level="family", grain="decade", basis="release", span=whole_decade
    )
    full_mark = next(cell.mark for cell in full.cells if cell.mark is not None)
    assert "to" not in reads.mark_label(full_mark).split(",")[-1]


def test_the_basis_counts_the_range_and_another_basis_beside_it_is_refused(
    factory: Factory,
) -> None:
    added = reads.read_series(
        factory, grain="year", basis="added", span=YearSpan(2026, 2026, "added")
    )
    assert added.periods == ("2026",)
    assert sum(cell.tracks for cell in added.cells) == 1
    with pytest.raises(ValueError, match="basis"):
        reads.read_series(factory, basis="added", span=YearSpan(1975, 1994, "release"))


def test_the_analytics_filter_and_the_range_combine(factory: Factory) -> None:
    filters = AnalyticsFilters(year_from=1980)
    span = YearSpan(1975, 1987, "release")
    series = reads.read_series(factory, grain="year", basis="release", span=span, filters=filters)
    assert all(int(cell.period) >= 1980 for cell in series.cells)
    unfiltered = reads.read_series(factory, grain="year", basis="release", span=span)
    expected = {
        (cell.period, cell.key): cell.tracks
        for cell in unfiltered.cells
        if int(cell.period) >= 1980
    }
    assert {(cell.period, cell.key): cell.tracks for cell in series.cells} == expected
    for cell in series.cells:
        assert cell.mark is not None
        found = reads.selection(factory, [cell.mark], filters=filters)
        assert found.tracks == cell.tracks


# ---- the other figures --------------------------------------------------------------------------
def test_the_other_figures_count_only_the_tracks_of_the_range(factory: Factory) -> None:
    span = YearSpan(1980, 1987, "release")
    inside = sum(1 for track in TRACKS if track.year is not None and 1980 <= track.year <= 1987)
    overview = reads.read_overview(factory, span=span)
    assert overview.span == span
    assert overview.coverage.tracks == inside
    played = reads.read_owned_played(factory, span=span, plays_sources=())
    assert played.span == span
    assert sum(row.track_count for row in played.rows) >= 1
    flows = reads.read_flows(factory, span=span)
    assert {node.decade for node in flows.nodes} <= {"1980"}
    grid = reads.read_fact_grid(factory, span=span)
    assert grid.tracks == inside
    whole = reads.read_overview(factory)
    assert whole.coverage.tracks == len(TRACKS)


# ---- automation ---------------------------------------------------------------------------------
def test_the_operations_take_the_year_range_on_their_basis(factory: Factory) -> None:
    operations = GenreHistoryOperations(factory)
    found: Any = operations.invoke(
        "analytics.genres.series",
        {"grain": "year", "basis": "release", "year_from": 1975, "year_to": 1987},
    )
    assert found["periods"][0] == "1975" and found["periods"][-1] == "1987"
    overview: Any = operations.invoke(
        "analytics.genres.overview", {"basis": "release", "year_from": 1980, "year_to": 1987}
    )
    assert overview["coverage"]["tracks"] == sum(
        1 for track in TRACKS if track.year is not None and 1980 <= track.year <= 1987
    )
    with pytest.raises(ValueError, match="both"):
        operations.invoke("analytics.genres.overview", {"year_from": 1980})
    with pytest.raises(ValueError, match="after"):
        operations.invoke("analytics.genres.overview", {"year_from": 1990, "year_to": 1980})
    with pytest.raises(ValueError, match="whole year"):
        operations.invoke("analytics.genres.overview", {"year_from": 1500, "year_to": 1980})


@pytest.mark.parametrize("measure", ["albums", "artists"])
def test_albums_and_artists_in_a_range_are_those_of_its_years(
    factory: Factory, measure: str
) -> None:
    span = YearSpan(1977, 1987, "release")
    ranged = reads.read_series(
        factory,
        grain="year",
        basis="release",
        measure=measure,
        span=span,  # type: ignore[arg-type]
    )
    whole = reads.read_series(factory, grain="year", basis="release", measure=measure)  # type: ignore[arg-type]
    inside = {
        (cell.period, cell.key): (cell.value, cell.tracks)
        for cell in whole.cells
        if 1977 <= int(cell.period) <= 1987
    }
    assert {(c.period, c.key): (c.value, c.tracks) for c in ranged.cells} == inside
    # Whole decades in a range count as without one; a decade partly inside counts its years.
    decades = reads.read_series(
        factory,
        grain="decade",
        basis="release",
        measure=measure,  # type: ignore[arg-type]
        span=YearSpan(1970, 1989, "release"),
    )
    every = reads.read_series(factory, grain="decade", basis="release", measure=measure)  # type: ignore[arg-type]
    assert {(c.period, c.key): c.value for c in decades.cells} == {
        (c.period, c.key): c.value for c in every.cells if c.period in {"1970", "1980"}
    }
    part = reads.read_series(
        factory,
        grain="decade",
        basis="release",
        measure=measure,  # type: ignore[arg-type]
        span=YearSpan(1980, 1984, "release"),
    )
    for cell in part.cells:
        assert cell.mark is not None
        assert library_count(factory, [cell.mark]) == cell.tracks
