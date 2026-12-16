"""0.8.64 review (T1011): By year played's bars open exactly the tracks they counted.

Each year's bar of a family, and its No dates bar, carries a mark of kind ``played`` and the
tracks it counted. The plays live outside the database, so the Library lists those tracks (the
drill-down's ``played``), and a mark that arrives alone (an automation client) has them counted
again from the plays copies. Fake Plex server, generic names.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import FakeHistory, FakePlex, FakeTrack

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.plays import PlexPlays
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.analytics import (
    DEFAULT_JUNK_GENRES,
    AnalyticsFilters,
    AnalyticsSlice,
    slice_from_drill,
)
from beatneat.domain.genre_marks import GenreMark
from beatneat.domain.library import InventoryFilter

PLEX_ROOT = "/share/Music"
Y2020 = int(datetime(2020, 6, 15, 12, tzinfo=UTC).timestamp())
Y2023 = int(datetime(2023, 6, 15, 12, tzinfo=UTC).timestamp())


def _file(index: int) -> str:
    return f"{PLEX_ROOT}/{index:03d} {TRACKS[index].title}.mp3"


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[Any, list[int], PlexPlays]]:
    factory, ids = build_library(tmp_path)
    plex = FakePlex(
        tracks=[
            # Dreams (Rock): 4 counted for you, 1 in your history (2020), 2 by Listener B (2023).
            FakeTrack("1", [_file(0)], plays=4),
            # Go Your Own Way (Rock): one play by Listener B in 2020.
            FakeTrack("2", [_file(1)]),
            # Big Love (Pop): 3 counted, none in the history.
            FakeTrack("3", [_file(2)], plays=3),
        ],
        history=[
            FakeHistory(1, 1, "1", Y2020),
            FakeHistory(2, 2, "1", Y2023),
            FakeHistory(3, 2, "1", Y2023),
            FakeHistory(4, 2, "2", Y2020),
        ],
    )
    result = read_plex_plays(
        PlexPlaysSetup(
            "config-1", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
        ),
        PlexPlaysStore(tmp_path / "cache"),
        owner="test",
        pause=0,
        sleep=lambda _s: None,
    )
    assert result["status"] == "read"
    yield factory, ids, PlexPlays(tmp_path / "cache", "config-1")
    CUBES.clear()


def _rules() -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", basis="release", plays="sum")


def _count(factory: Any, analytics: AnalyticsSlice) -> int:
    with factory() as session:
        return InventoryRepository(session).count(
            inventory_filter=InventoryFilter(analytics=analytics)
        )


def test_each_bar_carries_a_played_mark_with_exactly_its_tracks(library: Any) -> None:
    factory, ids, plex = library
    found = reads.read_played_by_year(factory, plays_sources=[plex], rules=_rules())
    rows = {row.key: row for row in found.rows}
    rock = next(key for key, row in rows.items() if row.label == "Rock")
    cells = {(cell.year, cell.key): cell for cell in found.cells}
    in_2020 = cells[(2020, rock)]
    assert in_2020.mark is not None and in_2020.mark.kind == "played"
    assert (in_2020.mark.family, in_2020.mark.period) == (rock, "2020")
    # Dreams (your 2020 play) and Go Your Own Way (Listener B's), not the unplayed rock tracks.
    assert in_2020.track_ids == (ids[0], ids[1])
    assert cells[(2023, rock)].track_ids == (ids[0],)
    # Dreams' plays from before the history (4 counted, 1 of them dated) have no date.
    assert rows[rock].undated_ids == (ids[0],)
    assert rows[rock].undated_mark is not None and rows[rock].undated_mark.period == "unknown"
    pop = next(key for key, row in rows.items() if row.label == "Pop")
    assert rows[pop].undated_ids == (ids[2],)


def test_a_played_mark_opens_and_counts_exactly_its_tracks(library: Any) -> None:
    factory, ids, plex = library
    found = reads.read_played_by_year(factory, plays_sources=[plex], rules=_rules())
    cell = next(cell for cell in found.cells if cell.year == 2023)
    mark = cell.mark
    assert mark is not None
    # Counted again from the plays copies (a mark that arrives alone).
    chosen = reads.selection(factory, [mark], plays_sources=[plex])
    assert chosen.tracks == 1
    assert chosen.drill["played"] == {mark.facet().value: [ids[0]]}
    page = reads.selection_page(factory, chosen, limit=10)
    assert [record.id for record in page] == [ids[0]]
    # The tracks the figure gave are taken as they are.
    given = reads.selection(factory, [mark], played={mark.facet().value: (ids[0], ids[2])})
    assert given.tracks == 2
    # The Library lists the drill-down's tracks.
    analytics = slice_from_drill(chosen.drill, AnalyticsFilters())
    assert _count(factory, analytics) == 1


def test_a_played_mark_counts_its_own_account(library: Any) -> None:
    factory, ids, plex = library
    theirs = PlexPlays(plex.data_dir, plex.configuration, "Listener B")
    found = reads.read_played_by_year(factory, plays_sources=[theirs], rules=_rules())
    cell = next(cell for cell in found.cells if cell.year == 2020)
    assert cell.mark is not None and cell.mark.account == "Listener B"
    assert cell.track_ids == (ids[1],)
    # Counted again from everyone's plays: the mark's account decides.
    again = reads.played_tracks(factory, [cell.mark], plays_sources=[plex])
    assert again == {cell.mark.facet().value: (ids[1],)}


def test_a_played_mark_without_its_tracks_is_refused(library: Any) -> None:
    factory, _ids, _plex = library
    mark = GenreMark("played", family="rock", grain="year", period="2020")
    with pytest.raises(ValueError, match="Owned & played with Played in again"):
        _count(factory, AnalyticsSlice(facets=(mark.facet(),)))


def test_a_played_mark_is_valid_only_as_a_year_played_of_a_family_or_genre() -> None:
    mark = GenreMark(
        "played",
        family="rock",
        grain="year",
        period="unknown",
        account="Listener B",
        plays="highest",
    )
    assert GenreMark.decoded(mark.encoded()) == mark
    assert GenreMark("played", genre="pop rock", grain="year", period="2020").family is None
    with pytest.raises(ValueError, match="names a family or a genre"):
        GenreMark("played", grain="year", period="2020")
    with pytest.raises(ValueError, match="one year played"):
        GenreMark("played", family="rock", grain="decade", period="1970")
    with pytest.raises(ValueError, match="Only a played mark"):
        GenreMark("family", family="rock", plays="highest")
    with pytest.raises(ValueError, match="Only a played mark"):
        GenreMark("family", family="rock", account="Listener B")
