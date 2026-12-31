"""Genres over time: every figure on a small exact Library, and every mark's count equal to
what the Library lists for it (the drill-down's own count)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from tests.unit.application.genre_history_support import TRACKS, Track, build_library, library_count

from beatneat.application.genre_history import figures, reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.models import REST_KEY, GenreMark, GraphLimits
from beatneat.application.genre_history.plays import SourcePlays
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES, AnalyticsFilters

SPLIT = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split")
FULL = CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "full")
ALWAYS = CubeRules(DEFAULT_JUNK_GENRES, "always", "split")


def cells(series: Any) -> dict[tuple[str, str], tuple[float, int]]:
    return {(cell.period, cell.key): (round(cell.value, 6), cell.tracks) for cell in series.cells}


def assert_marks_open_their_tracks(factory: Any, marks: Iterable[tuple[GenreMark, int]]) -> int:
    checked = 0
    for mark, tracks in marks:
        assert library_count(factory, [mark]) == tracks, mark
        checked += 1
    return checked


@pytest.fixture
def library(tmp_path: Path) -> Any:
    factory, ids = build_library(tmp_path)
    yield factory, ids
    CUBES.clear()


def test_families_by_decade_share_a_track_between_its_genres(library: Any) -> None:
    factory, _ids = library
    series = reads.read_series(factory, basis="release", rules=SPLIT)
    assert series.periods == ("1940", "1950", "1960", "1970", "1980")
    found = cells(series)
    assert found[("1980", "pop")] == (3.5, 4)
    assert found[("1980", "rock")] == (2.5, 4)
    assert found[("1980", "metal")] == (1.5, 2)
    assert found[("1980", "hiphop")] == (0.5, 1)
    assert found[("1970", "rock")] == (3.0, 3)
    assert found[("1940", "other")] == (1.0, 1)
    assert series.period_totals["1980"] == pytest.approx(9.0)
    shares = [cell.share for cell in series.cells if cell.period == "1980"]
    assert sum(shares) == pytest.approx(1.0)
    # The unknown year is reported, not hidden: the junk-tagged demo has no genre either.
    assert [(cell.key, cell.tracks) for cell in series.unknown] == [("none", 1)]
    assert series.unknown_tracks == 1 and series.tracks == len(TRACKS)
    assert series.keys[0] == "rock" and series.labels["hiphop"] == "Hip hop"
    marks = [(cell.mark, cell.tracks) for cell in (*series.cells, *series.unknown)]
    assert assert_marks_open_their_tracks(factory, marks) == len(marks)


def test_full_counting_and_the_rule_for_other(library: Any) -> None:
    factory, _ids = library
    full = cells(reads.read_series(factory, basis="release", rules=FULL))
    assert full[("1980", "pop")] == (4.0, 4)
    assert full[("1980", "rock")] == (4.0, 4)
    always = reads.read_series(factory, basis="release", rules=ALWAYS)
    found = cells(always)
    # "Christmas, Pop" counts half under Pop and half under Other when Other always counts.
    assert found[("1980", "other")] == (0.5, 1)
    assert found[("1980", "pop")] == (3.0, 4)
    other = next(cell for cell in always.cells if cell.key == "other" and cell.period == "1980")
    assert library_count(factory, [other.mark]) == 1


def test_albums_and_artists_count_once_under_their_main_family(library: Any) -> None:
    factory, _ids = library
    albums = reads.read_series(factory, basis="release", measure="albums", rules=SPLIT)
    found = cells(albums)
    # Tango in the Night and Christmas Hits (its 1984 track) are Pop; AC/DC, ACDC (a rock and
    # metal tie goes to Rock, the first family) and Raising Hell are Rock.
    assert found[("1980", "pop")] == (2.0, 4)
    assert found[("1980", "rock")] == (3.0, 3)
    assert found[("1980", "metal")] == (1.0, 1)
    assert found[("1980", "classical")] == (1.0, 1)
    assert albums.period_totals["1980"] == 7.0
    marks = [(cell.mark, cell.tracks) for cell in albums.cells]
    assert_marks_open_their_tracks(factory, marks)
    rock = next(cell for cell in albums.cells if cell.key == "rock" and cell.period == "1980")
    assert rock.mark.counted == "albums"
    assert reads.selection(factory, [rock.mark], level="albums").drill["level"] == "albums"
    artists = reads.read_series(factory, basis="release", measure="artists", rules=SPLIT)
    marks = [(cell.mark, cell.tracks) for cell in artists.cells]
    assert_marks_open_their_tracks(factory, marks)
    assert cells(artists)[("1980", "pop")][0] == 2.0  # fleetwood mac and wham!


def test_decade_reuses_disjoint_years_without_voting_again(
    library: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory, _ids = library
    yearly = reads.read_series(
        factory, basis="release", measure="albums", grain="year", rules=SPLIT
    )

    def recount(*args: Any) -> str:
        pytest.fail("No album here spans multiple years of the same decade")

    monkeypatch.setattr(figures, "main_key", recount)
    decade = reads.read_series(factory, basis="release", measure="albums", rules=SPLIT)
    assert cells(decade)[("1980", "pop")] == (2.0, 4)
    assert sum(decade.period_totals.values()) == sum(yearly.period_totals.values())


def test_spanning_album_combines_votes_without_altering_its_years(tmp_path: Path) -> None:
    factory, _ids = build_library(
        tmp_path,
        [
            Track("A", None, "Shared", "One", 1981, ("Rock",)),
            Track("A", None, "Shared", "Two", 1982, ("Pop",)),
            Track("A", None, "Shared", "Three", 1983, ("Pop",)),
            Track("B", None, "Other", "Four", 1981, ("Rock",)),
            Track("B", None, "Other", "Five", 1981, ("Rock",)),
        ],
    )
    try:

        def albums(grain: Any) -> Any:
            return cells(reads.read_series(factory, basis="release", measure="albums", grain=grain))

        yearly = albums("year")
        assert yearly[("1981", "rock")] == (2.0, 3)
        assert albums("decade") == {("1980", "pop"): (1.0, 3), ("1980", "rock"): (1.0, 2)}
        assert albums("year") == yearly
    finally:
        CUBES.clear()


def test_genres_of_one_family_fold_the_rest(library: Any) -> None:
    factory, _ids = library
    series = reads.read_series(
        factory, level="genre", family="rock", grain="decade", basis="release", top=2, rules=SPLIT
    )
    assert series.keys[:2] == ("rock", "hard rock") or series.keys[:2] == ("rock", "pop rock")
    assert series.keys[-1] == REST_KEY and series.labels[REST_KEY] == "Other genres"
    marks = [(cell.mark, cell.tracks) for cell in series.cells]
    assert_marks_open_their_tracks(factory, marks)
    every = reads.read_series(factory, level="genre", grain="year", basis="release", rules=SPLIT)
    assert any(cell.key == "none" for cell in every.unknown)
    assert "1977" in every.periods and every.periods == tuple(
        str(year) for year in range(1942, 1988)
    )


def test_the_added_and_original_years(library: Any) -> None:
    factory, _ids = library
    added = reads.read_series(factory, basis="added", rules=SPLIT)
    assert added.periods == ("2020",) and not added.unknown
    original = reads.read_series(factory, basis="original", rules=SPLIT)
    assert cells(original) == cells(reads.read_series(factory, basis="release", rules=SPLIT))


def test_plays_from_several_sources_add_up_or_take_the_highest(library: Any) -> None:
    factory, ids = library

    class Source:
        def __init__(self, source: str, plays: dict[int, int]) -> None:
            self.source, self.label, self._plays = source, source.title(), plays

        def read(self, _factory: Any, _ids: Sequence[int]) -> SourcePlays:
            return SourcePlays(self._plays, datetime(2026, 11, 1, tzinfo=UTC))

    sources = [Source("plex", {ids[0]: 3, ids[2]: 4}), Source("jriver", {ids[0]: 2})]
    summed = reads.read_series(
        factory, basis="release", measure="plays", plays_sources=sources, rules=SPLIT
    )
    found = cells(summed)
    assert found[("1970", "rock")][0] == 5.0
    assert found[("1980", "pop")][0] == 4.0
    rock = next(cell for cell in summed.cells if cell.key == "rock" and cell.period == "1970")
    assert rock.by_source == {"plex": 3.0, "jriver": 2.0}
    assert [(info.source, info.tracks, info.plays) for info in summed.plays_sources] == [
        ("plex", 2, 7),
        ("jriver", 1, 2),
    ]
    highest = reads.read_series(
        factory,
        basis="release",
        measure="plays",
        plays_sources=sources,
        rules=CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", plays="highest"),
    )
    assert cells(highest)[("1970", "rock")][0] == 3.0
    one = reads.read_series(
        factory,
        basis="release",
        measure="plays",
        plays_sources=sources,
        plays_source="jriver",
        rules=SPLIT,
    )
    assert cells(one)[("1970", "rock")][0] == 2.0 and one.plays_source == "jriver"
    owned = reads.read_owned_played(factory, plays_sources=sources, rules=SPLIT)
    rows = {row.key: row for row in owned.rows}
    assert rows["rock"].plays == 5.0 and rows["pop"].plays == 4.0
    assert owned.plays == 9.0 and rows["rock"].play_share == pytest.approx(5 / 9)
    assert sum(row.track_share for row in owned.rows) == pytest.approx(1.0)
    assert_marks_open_their_tracks(factory, [(row.mark, row.track_count) for row in owned.rows])
    nothing = reads.read_series(factory, measure="plays", plays_sources=[], rules=SPLIT)
    assert nothing.total == 0 and nothing.note


def test_every_genre_and_the_names_board(library: Any) -> None:
    factory, _ids = library
    overview = reads.read_overview(factory, rules=SPLIT)
    rows = {row.genre: row for row in overview.rows}
    assert rows["rock"].tracks == 5 and rows["rock"].family == "rock" and rows["rock"].depth == 0
    assert rows["hard rock"].depth == 1 and rows["hard rock"].label == "Hard Rock"
    assert rows["hip hop"].family == "hiphop"
    assert rows["christmas music"].family == "other"
    assert overview.top_ten == overview.rows[:10]
    assert overview.median_tracks >= 1
    coverage = overview.coverage
    assert (coverage.tracks, coverage.with_genre, coverage.without_genre) == (17, 16, 1)
    assert coverage.only_other == 1 and coverage.in_family == 15
    names = {row.text: row for row in overview.names}
    assert names["Hip Hop"].genres == ("hip hop",) and names["Hip Hop"].families == ("hiphop",)
    assert "BadMusic" not in names
    marks = [(row.mark, row.tracks) for row in (*overview.rows, *overview.names)]
    marks += [(row.mark, row.tracks) for row in overview.families]
    assert_marks_open_their_tracks(factory, marks)


def test_decade_flows_follow_each_artists_main_family(library: Any) -> None:
    factory, _ids = library
    flows = reads.read_flows(factory, basis="release", rules=SPLIT)
    assert [(link.from_decade, link.from_family, link.to_family) for link in flows.links] == [
        ("1970", "rock", "pop")
    ]
    link = flows.links[0]
    assert (link.members, link.albums, link.tracks) == (1, 2, 6)
    assert link.sample[0].name == "Fleetwood Mac" and link.sample[0].tracks_from == 3
    assert library_count(factory, [link.mark]) == link.tracks
    members = reads.flow_members(factory, link.mark, rules=SPLIT)
    assert [member.key for member in members.members] == ["fleetwood mac"]
    assert {(node.decade, node.family) for node in flows.nodes} == {
        ("1970", "rock"),
        ("1980", "pop"),
    }
    for node in flows.nodes:
        assert node.mark is not None and node.mark.kind == "node"
        assert library_count(factory, [node.mark]) == node.tracks, node
    owners = reads.read_flows(factory, unit="album_artists", basis="release", rules=SPLIT)
    for item in owners.links:
        assert library_count(factory, [item.mark]) == item.tracks
    for node in owners.nodes:
        assert node.mark is not None and library_count(factory, [node.mark]) == node.tracks


def test_the_genre_graph_is_pruned_and_carries_lifts(library: Any) -> None:
    factory, _ids = library
    graph = reads.read_graph(
        factory, limits=GraphLimits(min_tracks=1, min_together=1, max_nodes=20), rules=SPLIT
    )
    together = {(edge.source, edge.target): edge for edge in graph.edges if edge.kind == "together"}
    edge = together[("pop rock", "rock")]
    assert edge.together == 1 and edge.lift == pytest.approx(16 / (2 * 5))
    assert edge.tracks == 1 and library_count(factory, [edge.mark]) == 1
    assert any(edge.kind == "subgenre" for edge in graph.edges)
    small = reads.read_graph(
        factory, limits=GraphLimits(min_tracks=2, min_together=1, max_edges=1), rules=SPLIT
    )
    assert all(node.tracks >= 2 for node in small.nodes)
    assert len([edge for edge in small.edges if edge.kind == "together"]) <= 1
    assert small.genres_dropped > 0
    albums = reads.read_graph(
        factory, scope="album", limits=GraphLimits(min_tracks=1, min_together=1), rules=SPLIT
    )
    for item in albums.edges:
        if item.mark is not None:
            assert library_count(factory, [item.mark]) == item.tracks


def test_the_taxonomy_tree_and_its_artists(library: Any) -> None:
    factory, _ids = library
    tree = reads.read_taxonomy(factory, rules=SPLIT)
    families = {family.family: family for family in tree.families}
    assert "none" not in families
    assert [item.family_id for item in tree.genre_families][:2] == ["rock", "metal"]
    assert [family.order for family in tree.families] == sorted(
        family.order for family in tree.families
    )
    rock = families["rock"]
    assert rock.genres[0].genre == "rock" and rock.genres[0].artists[0].name == "Fleetwood Mac"
    marks = [(family.mark, family.tracks) for family in tree.families]
    for family in tree.families:
        for genre in family.genres:
            marks.append((genre.mark, genre.tracks))
            marks += [(artist.mark, artist.tracks) for artist in genre.artists]
            assert all(artist.key != "various artists" for artist in genre.artists)
    assert_marks_open_their_tracks(factory, marks)


def test_an_artists_albums_in_release_order_with_name_variants(library: Any) -> None:
    factory, ids = library
    found = reads.find_artists(factory, "fleet", rules=SPLIT)
    assert found[0].name == "Fleetwood Mac" and found[0].tracks == 6
    assert set(found[0].spellings) == {"Fleetwood Mac", "fleetwood mac"}
    evolution = reads.read_artist_evolution(
        factory, ["Fleetwood Mac"], grouping="family", basis="release", rules=SPLIT
    )
    assert [album.title for album in evolution.albums] == ["Rumours", "Tango in the Night"]
    rumours, tango = evolution.albums
    assert rumours.year == 1977 and rumours.cover_record_id == ids[0]
    assert tango.cover_record_id is None and tango.tracks == 3
    assert [group.value for group in tango.groups] == ["pop", "rock"]
    assert [track.title for track in rumours.groups[0].tracks] == ["Dreams", "Go Your Own Way"]
    assert [group.value for group in evolution.loose_tracks] == ["rock"]
    assert evolution.tracks == 6 and library_count(factory, [evolution.mark]) == 6
    marks = [(album.mark, album.tracks) for album in evolution.albums]
    marks += [(lane.mark, lane.tracks) for lane in evolution.lanes]
    for group in (*evolution.loose_tracks, *(g for a in evolution.albums for g in a.groups)):
        marks.append((group.mark, len(group.tracks)))
    assert_marks_open_their_tracks(factory, marks)
    acdc = reads.read_artist_evolution(factory, ["AC/DC"], rules=SPLIT)
    assert acdc.tracks == 2 and len(acdc.albums) == 2  # two album artists' spellings
    exact = reads.read_artist_evolution(factory, ["AC/DC"], matching="exact", rules=SPLIT)
    assert exact.tracks == 1
    beatles = reads.read_artist_evolution(factory, ["Beatles"], grouping="genre", rules=SPLIT)
    assert beatles.tracks == 2
    various = reads.read_artist_evolution(factory, ["Wham!"], grouping="mood", rules=SPLIT)
    assert various.albums[0].owner == "Various Artists"
    assert various.albums[0].groups[0].value == "upbeat"
    assert library_count(factory, [various.albums[0].mark]) == 1
    for grouping in ("genre", "style", "mood", "tempo", "key"):
        evolution = reads.read_artist_evolution(
            factory,
            ["Fleetwood Mac", "AC/DC"],
            grouping=grouping,
            rules=SPLIT,  # type: ignore[arg-type]
        )
        assert_marks_open_their_tracks(
            factory, [(lane.mark, lane.tracks) for lane in evolution.lanes]
        )
    pair = reads.read_artist_comparison(factory, ["Fleetwood Mac"], ["Beatles"], rules=SPLIT)
    assert (pair.first_year, pair.last_year) == (1969, 1987)
    with pytest.raises(ValueError):
        reads.read_artist_evolution(factory, [], rules=SPLIT)


def test_mood_tempo_and_key_grids_fingerprints_and_lifecycles(library: Any) -> None:
    factory, _ids = library
    grid = reads.read_fact_grid(factory, rules=SPLIT)
    found = {(cell.row, cell.column): cell for cell in grid.cells}
    assert found[("calm", "unknown")].tracks == 2
    assert found[("unknown", "fast")].tracks == 1  # 120 BPM
    assert found[("unknown", "slow")].tracks == 1  # 85 BPM
    assert grid.rows[-1] == "unknown" and grid.labels["row:calm"] == "Calm"
    assert_marks_open_their_tracks(factory, [(cell.mark, cell.tracks) for cell in grid.cells])
    keys = reads.read_fact_grid(factory, rows_by="key", family="rock", rules=SPLIT)
    assert {cell.row for cell in keys.cells} == {"am", "unknown"}
    assert_marks_open_their_tracks(factory, [(cell.mark, cell.tracks) for cell in keys.cells])
    prints = reads.read_fingerprints(factory, artists=3, rules=SPLIT)
    assert prints.artists[0].artist.name == "Fleetwood Mac"
    assert sum(mix.share for mix in prints.artists[0].families) == pytest.approx(1.0)
    lives = reads.read_lifecycles(factory, level="family", basis="release", rules=SPLIT)
    rock = next(line for line in lives.lines if line.key == "rock")
    assert (rock.first, rock.last) == (1969, 1987) and lives.years[0] == 1942
    assert len(rock.values) == len(lives.years) and lives.unknown_tracks == 1
    assert library_count(factory, [rock.mark]) == rock.tracks


def test_reads_are_remembered_until_the_library_changes(library: Any) -> None:
    factory, ids = library
    CUBES.clear()
    first = reads.read_series(factory, basis="release", rules=SPLIT)
    assert not first.version.from_memory
    again = reads.read_series(factory, basis="release", rules=SPLIT)
    assert again.version.from_memory and cells(again) == cells(first)
    other = reads.read_series(factory, basis="release", grain="year", rules=SPLIT)
    assert other.version.from_memory  # another figure of the same read
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[2])
            .values(genres='["Jazz"]', genre="Jazz")
        )
    changed = reads.read_series(factory, basis="release", rules=SPLIT)
    assert not changed.version.from_memory and changed.version.key != first.version.key
    assert cells(changed)[("1980", "jazz")] == (1.0, 1)


def test_filters_scope_every_figure_and_its_marks(library: Any) -> None:
    factory, _ids = library
    filters = AnalyticsFilters(year_from=1980, year_to=1989)
    series = reads.read_series(factory, basis="release", filters=filters, rules=SPLIT)
    assert series.periods == ("1980",) and series.tracks == 9
    for cell in series.cells:
        assert reads.selection(factory, [cell.mark], filters=filters).tracks == cell.tracks


def test_several_marks_open_together(library: Any) -> None:
    factory, _ids = library
    series = reads.read_series(factory, basis="release", rules=SPLIT)
    rock = [cell for cell in series.cells if cell.key == "rock"]
    chosen = reads.selection(factory, [cell.mark for cell in rock])
    assert chosen.tracks == sum(cell.tracks for cell in rock)
    assert chosen.drill["kind"] == "library" and len(chosen.drill["facets"]) == len(rock)
    assert chosen.label.startswith("Rock, ")
    page = reads.selection_page(factory, chosen, limit=3)
    assert len(page) == 3


def test_the_shared_read_is_kept_on_disk_until_the_library_changes(
    library: Any, tmp_path: Path
) -> None:
    factory, ids = library
    store = tmp_path / "genre-history"
    CUBES.clear()
    CUBES.configure_store(store)
    try:
        first = reads.read_series(factory, basis="release", rules=SPLIT)
        CUBES.flush_store()
        assert list(store.glob("cube-*.json.gz"))
        CUBES.clear()
        loads = CUBES.loads
        again = reads.read_series(factory, basis="release", rules=SPLIT)
        assert CUBES.loads == loads + 1
        assert cells(again) == cells(first) and again.unknown == first.unknown
        evolution = reads.read_artist_evolution(factory, ["Fleetwood Mac"], rules=SPLIT)
        assert evolution.tracks == 6
        with factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.id == ids[0])
                .values(genres='["Jazz"]', genre="Jazz")
            )
        CUBES.clear()
        changed = reads.read_series(factory, basis="release", rules=SPLIT)
        assert CUBES.loads == loads + 1  # the stored read was not used
        assert cells(changed)[("1970", "jazz")] == (1.0, 1)
    finally:
        CUBES.flush_store()
        CUBES.configure_store(None)
        CUBES.clear()
