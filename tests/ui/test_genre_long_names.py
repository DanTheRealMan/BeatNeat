"""Genre explorer with old, unusually long genre tags."""

from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.ui.test_v0864_played_in_ui import _section
from tests.unit.application.genre_history_support import Track, build_library, library_count

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.models import GraphLimits
from beatneat.domain.analytics import MAX_TEXT_LENGTH
from beatneat.domain.genre_marks import GenreMark
from beatneat.ui.genre_relations.adapters import relation_graph
from beatneat.ui.genres_release_strip import ReleaseTotals, release_pick
from beatneat.ui.genres_time_charts import cell_pick
from beatneat.ui.genres_time_data import (
    GenreHistorySource,
    band_from,
    every_from,
    names_from,
    owned_from,
    timeline_from,
)
from beatneat.ui.genres_time_models import SUBGENRE_SERIES


def _song(title: str, name: str) -> Track:
    return Track("Band", None, "Record", title, 1980, (name,))


def test_the_window_keeps_ordinary_marks_around_two_oversized_neighbours(
    tmp_path: Path, qtbot: Any
) -> None:
    prefix = "q" * 1_024
    names = (prefix + "a", prefix + "b", "rock")
    factory, _ = build_library(tmp_path, [_song(f"Song {i}", n) for i, n in enumerate(names)])
    timeline = timeline_from(reads.read_series(factory, level="genre"))
    for row in timeline.series:
        assert len(row.label) <= 60
        if row.key == "rock":
            assert library_count(factory, [row.mark]) == 1
        else:
            assert row.mark is row.cell_mark(0) is row.drill is row.cell_drill(0) is None
            assert cell_pick(timeline, row, 0) is None
    overview = reads.read_overview(factory)
    every = every_from(overview, "tracks")
    assert all(len(item.label) <= 60 for item in every.genres)
    assert all(len(item.text) <= 60 for item in names_from(overview).loose)
    artist = band_from(reads.read_artist_evolution(factory, ["Band"]))
    assert all(len(lane.label) <= 60 for lane in artist.lanes)
    assert {genre for _, genre in artist.lane_marks} == {"rock"}
    family = band_from(reads.read_artist_evolution(factory, ["Band"], grouping="family"))
    assert {genre for _, genre in family.lane_marks} == {"rock"}
    graph = relation_graph(
        taxonomy=reads.read_taxonomy(factory),
        graph=reads.read_graph(factory, limits=GraphLimits(min_tracks=1)),
    )
    assert len({item.name for item in graph.subgenres}) == 3
    assert all(len(item.name) <= 60 for item in graph.subgenres)
    blocked = [item for item in graph.subgenres if item.query is None]
    assert len(blocked) == 2 and all(item.artist_queries == (None,) for item in blocked)
    assert graph.combine([item.query for item in graph.subgenres]) is None
    section = _section(qtbot, GenreHistorySource(lambda: factory))
    section.show_view("stream")
    section.set_basis("release")
    section.set_level("subgenres")
    shown = section.chart("stream").figure.timeline
    rock = next(row for row in shown.series if row.key == "rock")
    pick = cell_pick(shown, rock, 0)
    assert pick is not None
    section.selection.select_only(pick)
    qtbot.waitUntil(lambda: section.selection_plan().kind == "marks")
    assert section.selection_plan().tracks == 1
    section.shutdown()


def test_other_names_the_problem_without_offering_an_inexact_selection(tmp_path: Path) -> None:
    songs = [_song(f"Song {n}", f"genre{n:055d}") for n in range(SUBGENRE_SERIES + 1)]
    factory, _ = build_library(tmp_path, songs)
    timeline = timeline_from(reads.read_series(factory, level="genre", top=SUBGENRE_SERIES))
    other = next(row for row in timeline.series if row.other)
    assert SUBGENRE_SERIES == 12
    assert other.cell_mark(0) is not None and library_count(factory, [other.cell_mark(0)]) == 1
    assert "too long" not in timeline.note
    longer = [_song(f"Song {n}", f"genre{n:0100d}") for n in range(SUBGENRE_SERIES + 1)]
    folder = tmp_path / "longer"
    folder.mkdir()
    factory, _ = build_library(folder, longer)
    timeline = timeline_from(reads.read_series(factory, level="genre", top=SUBGENRE_SERIES))
    other = next(row for row in timeline.series if row.other)
    assert other.tracks == (1,) and cell_pick(timeline, other, 0) is None
    assert "Other" in timeline.note and "too long" in timeline.note


def test_a_release_year_can_put_a_valid_genre_mark_over_the_limit(tmp_path: Path) -> None:
    exemplar = GenreMark("genre", genre="q", counting="split")
    key = "q" * (MAX_TEXT_LENGTH - len(exemplar.encoded()) + 1)
    factory, _ = build_library(tmp_path, [_song("One", key), _song("Two", "rock")])
    owned = reads.read_owned_played(factory, level="genre", period="all_time", plays_sources=[])
    row = next(item for item in owned.rows if item.key == key)
    assert row.mark is not None and len(row.mark.encoded()) == MAX_TEXT_LENGTH
    assert library_count(factory, [row.mark]) == 1
    view = owned_from(owned)
    assert (1980, key) not in view.release_picks
    assert view.release_picks[1980, "rock"].tracks == 1
    # The whole genre still has a drill. A missing played mark must not substitute
    # that drill or a list of track IDs when narrowing it to a release year.
    row_view = next(item for item in view.rows if item.key == key)
    whole = replace(row_view, played_tracks=1, plays=1.0, played_ids=(1,))
    assert whole.drill is not None and whole.played_mark is None
    played = ReleaseTotals(1, 1, 1.0, (), (1,))
    assert release_pick(whole, "1980-1980", played, played=True) is None
    timeline = timeline_from(reads.read_series(factory, level="genre"))
    series = next(item for item in timeline.series if item.key == key)
    assert series.cell_mark(0) is None and series.mark is None
