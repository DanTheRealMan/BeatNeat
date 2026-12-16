"""0.8.64: the Genre explorer counts Plex plays from the whole-library read.

Owned and played (and the plays measure) read Plex's plays from the Plex plays cache, matched to
the Library by path through the Plex mapping: a track BeatNeat rewrote keeps its plays. How
several programs combine (sum, highest, per source) is unchanged; plays by the year played come
from Plex's history, JRiver's and Kodi's under No dates. Fake Plex server, generic names.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from tests.unit.application.genre_history_support import TRACKS, build_library
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.genre_history import reads
from beatneat.application.genre_history.cube import CUBES, CubeRules
from beatneat.application.genre_history.plays import PlexPlays, SourcePlays, plays_sources
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup, read_plex_plays
from beatneat.config import UserSettings
from beatneat.db.models import InventoryRecordModel
from beatneat.db.plex_plays import PlexPlaysStore
from beatneat.domain.analytics import DEFAULT_JUNK_GENRES

PLEX_ROOT = "/share/Music"
Y2020 = int(datetime(2020, 6, 15, 12, tzinfo=UTC).timestamp())
Y2023 = int(datetime(2023, 6, 15, 12, tzinfo=UTC).timestamp())


def rules(plays: str) -> CubeRules:
    return CubeRules(DEFAULT_JUNK_GENRES, "when_alone", "split", basis="release", plays=plays)


def _file(index: int) -> str:
    return f"{PLEX_ROOT}/{index:03d} {TRACKS[index].title}.mp3"


class JRiver:
    source, label = "jriver", "JRiver Media Center"

    def __init__(self, plays: dict[int, int]) -> None:
        self._plays = plays

    def read(self, _factory: Any, _ids: Sequence[int]) -> SourcePlays:
        return SourcePlays(self._plays, datetime(2026, 11, 1, tzinfo=UTC))


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[Any, list[int], Path]]:
    factory, ids = build_library(tmp_path)
    plex = FakePlex(
        tracks=[
            # Dreams (Rock): 4 counted for you, 1 in your history (2020), 2 by Listener B (2023).
            FakeTrack("1", [_file(0)], plays=4),
            # Big Love (Pop): 3 counted, none in history.
            FakeTrack("2", [_file(2)], plays=3),
            # Battery (Metal): only Listener B's history.
            FakeTrack("3", [_file(7)]),
        ],
        history=[
            FakeHistory(1, 1, "1", Y2020),
            FakeHistory(2, 2, "1", Y2023),
            FakeHistory(3, 2, "1", Y2023),
            FakeHistory(4, 2, "3", Y2020),
        ],
    )
    cache = tmp_path / "cache"
    result = read_plex_plays(
        PlexPlaysSetup(
            "config-1", "7", plex.client(), PlexPathMapper(str(tmp_path / "Music"), PLEX_ROOT)
        ),
        PlexPlaysStore(cache),
        owner="test",
        pause=0,
        sleep=lambda _s: None,
    )
    assert result["status"] == "read"
    # The token's account is Listener A (three tracks are too few for the plays to say).
    name_token_account(cache, 1)
    yield factory, ids, cache
    CUBES.clear()


def _rows(found: Any) -> dict[str, float]:
    return {row.key: row.plays for row in found.rows if row.plays}


def test_owned_and_played_counts_the_plex_read(library: Any) -> None:
    factory, _ids, cache = library
    plex = PlexPlays(cache, "config-1")
    found = reads.read_owned_played(factory, plays_sources=[plex], rules=rules("sum"))
    # Rock: 4 (yours) + 2 (Listener B); Pop: 3; Metal: 1.
    assert _rows(found) == {"rock": 6.0, "pop": 3.0, "metal": 1.0}
    [info] = found.sources
    assert (info.source, info.tracks, info.plays) == ("plex", 3, 10)
    assert info.read_at is not None
    assert "everyone in your Plex Home" in info.note


def test_a_track_mp3_cleaner_rewrote_keeps_its_plays(library: Any) -> None:
    factory, ids, cache = library
    with factory.begin() as session:
        session.execute(
            update(InventoryRecordModel)
            .where(InventoryRecordModel.id == ids[0])
            .values(size_bytes=99_999, modified_time_ns=123_456_789)
        )
    CUBES.clear()
    found = reads.read_owned_played(
        factory, plays_sources=[PlexPlays(cache, "config-1")], rules=rules("sum")
    )
    assert _rows(found)["rock"] == 6.0


def test_one_account_and_the_setting_default(library: Any) -> None:
    factory, _ids, cache = library
    other = reads.read_owned_played(
        factory, plays_sources=[PlexPlays(cache, "config-1", "Listener B")], rules=rules("sum")
    )
    assert _rows(other) == {"rock": 2.0, "metal": 1.0}
    assert other.sources[0].note == "Plex plays for Listener B."
    yours = reads.read_owned_played(
        factory, plays_sources=[PlexPlays(cache, "config-1", "Listener A")], rules=rules("sum")
    )
    assert _rows(yours) == {"rock": 4.0, "pop": 3.0}

    settings = UserSettings(
        plex_enabled=True,
        plex_credential_ref="keyring:mp3-cleaner/plex",
        plex_library_key="7",
        plex_windows_root=str(cache.parent / "Music"),
        plex_server_root=PLEX_ROOT,
        genres_over_time_plays_account="Listener B",
    )
    [default] = [item for item in plays_sources(settings, cache) if item.source == "plex"]
    assert isinstance(default, PlexPlays) and default.account == "Listener B"
    [chosen] = [item for item in plays_sources(settings, cache, "") if item.source == "plex"]
    assert isinstance(chosen, PlexPlays) and chosen.account == ""
    assert not plays_sources(settings, None)


def test_the_programs_combine_as_before(library: Any) -> None:
    factory, ids, cache = library
    plex = PlexPlays(cache, "config-1")
    jriver = JRiver({ids[0]: 10, ids[2]: 1})
    summed = reads.read_owned_played(factory, plays_sources=[plex, jriver], rules=rules("sum"))
    assert _rows(summed) == {"rock": 16.0, "pop": 4.0, "metal": 1.0}
    highest = reads.read_owned_played(factory, plays_sources=[plex, jriver], rules=rules("highest"))
    assert _rows(highest) == {"rock": 10.0, "pop": 3.0, "metal": 1.0}
    per_source = reads.read_owned_played(
        factory, plays_sources=[plex, jriver], rules=rules("per_source")
    )
    assert _rows(per_source) == _rows(summed)
    rock = next(row for row in per_source.rows if row.key == "rock")
    assert rock.by_source == {"plex": 6.0, "jriver": 10.0}


def test_plays_by_the_year_played(library: Any) -> None:
    factory, ids, cache = library
    plex = PlexPlays(cache, "config-1")
    jriver = JRiver({ids[0]: 10})
    found = reads.read_played_by_year(factory, plays_sources=[plex, jriver], rules=rules("sum"))
    assert found.years == (2020, 2023)
    cells = {(cell.year, cell.key): cell.plays for cell in found.cells}
    # Dated: your 2020 play and Listener B's two 2023 plays of Dreams, B's 2020 play of Battery.
    assert cells == {(2020, "rock"): 1.0, (2020, "metal"): 1.0, (2023, "rock"): 2.0}
    assert found.year_totals == {2020: 2.0, 2023: 2.0}
    undated = {row.key: row.undated for row in found.rows if row.undated}
    # Your 3 Dreams plays from before the history and JRiver's 10; your 3 Big Love plays.
    assert undated == {"rock": 13.0, "pop": 3.0}
    assert found.dated_by_source == {"plex": 4.0}
    assert found.undated_by_source == {"plex": 6.0, "jriver": 10.0}
    owned = reads.read_owned_played(factory, plays_sources=[plex, jriver], rules=rules("sum"))
    assert found.plays == owned.plays == 20.0
    assert "No dates" in found.note and "JRiver Media Center 10" in found.note
    shares = [cell.share for cell in found.cells if cell.year == 2020]
    assert sum(shares) == pytest.approx(1.0)
    assert sum(row.track_share for row in found.rows) == pytest.approx(1.0)


def test_plays_by_year_under_the_highest_count(library: Any) -> None:
    factory, ids, cache = library
    plex = PlexPlays(cache, "config-1")
    jriver = JRiver({ids[0]: 10, ids[7]: 1})
    found = reads.read_played_by_year(factory, plays_sources=[plex, jriver], rules=rules("highest"))
    owned = reads.read_owned_played(factory, plays_sources=[plex, jriver], rules=rules("highest"))
    assert found.plays == owned.plays
    cells = {(cell.year, cell.key): cell.plays for cell in found.cells}
    # Dreams counts JRiver's 10 (undated); Battery's tie goes to Plex (its 2020 play).
    assert cells == {(2020, "metal"): 1.0}
    assert {row.key: row.undated for row in found.rows if row.undated} == {
        "rock": 10.0,
        "pop": 3.0,
    }


def test_no_read_yet_says_so(tmp_path: Path) -> None:
    factory, _ids = build_library(tmp_path)
    plex = PlexPlays(tmp_path / "cache", "config-1")
    found = reads.read_owned_played(factory, plays_sources=[plex], rules=rules("sum"))
    assert not _rows(found) and found.sources[0].note == "Plex plays have not been read yet."
    years = reads.read_played_by_year(factory, plays_sources=[plex], rules=rules("sum"))
    assert years.years == () and years.note.startswith("No plays have been read")
    CUBES.clear()
