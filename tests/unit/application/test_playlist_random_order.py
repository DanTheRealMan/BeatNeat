"""0.9.9: a saved random order stays when songs come or go. One song more or less used to draw a
completely different order, so every update rewrote the whole playlist."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import delete, insert, update
from tests.ui.plex_http_library import plex_library

from beatneat.application.playlist_recipe_query import order_stays, random_playlist_order
from beatneat.application.plex_playlist_selection import select_playlist_tracks
from beatneat.automation.service import AutomationService
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.plex_playlist_recipe import PlaylistRecipeInput


@pytest.mark.parametrize("songs", [500, 10_000])
def test_songs_that_come_or_go_leave_the_order_of_all_others(songs: int) -> None:
    library = range(1, songs + 1)
    drawn = random_playlist_order(library, 49)
    assert sorted(drawn) == list(library) and drawn != tuple(library)
    gone = {drawn[0], drawn[songs // 2], drawn[-1], *range(100, 140)}
    fewer = random_playlist_order([song for song in library if song not in gone], 49)
    assert fewer == tuple(song for song in drawn if song not in gone)
    # The same songs in any order of the list, and twenty new ones between them.
    more = random_playlist_order([*range(songs + 20, songs, -1), *reversed(library)], 49)
    assert tuple(song for song in more if song <= songs) == drawn
    new = [place for place, song in enumerate(more) if song > songs]
    assert len(new) == 20 and max(new) - min(new) > songs // 4  # spread, not at the end


def test_the_first_songs_of_a_random_order_change_one_for_one() -> None:
    first = random_playlist_order(range(1, 1_001), 7)[:100]
    after = random_playlist_order(range(1, 1_006), 7)[:100]
    arrived = [song for song in after if song > 1_000]
    assert [song for song in after if song <= 1_000] == list(first[: 100 - len(arrived)])
    without = random_playlist_order([song for song in range(1, 1_001) if song != first[3]], 7)
    assert without[:99] == first[:3] + first[4:]


def test_another_seed_mixes_everything() -> None:
    songs = range(1, 501)
    one, other = (random_playlist_order(songs, seed) for seed in (31, 32))
    assert sum(a == b for a, b in zip(one, other, strict=True)) < 10
    assert len(set(pairwise(one)) & set(pairwise(other))) < 10
    places = {song: place for place, song in enumerate(one)}
    assert 200 < sum(places[song] for song in range(1, 101)) / 100 < 300  # no trace of the list


def test_the_order_of_a_seed_is_the_same_on_every_computer() -> None:
    """Written down, so another system, Python or release can't draw another order."""

    assert random_playlist_order(range(1, 13), 0) == (10, 8, 7, 2, 9, 6, 3, 5, 11, 1, 12, 4)
    assert random_playlist_order((3, 70_000, 2**40, 12, 5), 2**63 - 1) == (5, 70_000, 3, 2**40, 12)


def test_only_the_songs_that_stay_count_for_a_new_order() -> None:
    assert order_stays("abcd", "abcd") and order_stays((), "abc") and order_stays("ab", "cd")
    assert order_stays("abcd", "xaybdz")
    assert not order_stays("abcd", "bacd")


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, Path]]:
    # A POSIX inventory keeps the case of its root, including a runner's temporary folder.
    base = tmp_path / "MixedCase"
    base.mkdir()
    service, _plex = plex_library(base, monkeypatch, songs=60)
    with closing(service):
        yield service, service._configured_plex()[2].windows_root


def _names(service: AutomationService, root: Path, **recipe: Any) -> list[str]:
    data = {"name": "Mixed", "sort": {"field": "random", "seed": 49}, **recipe}
    with service.session_factory() as session:
        selection = select_playlist_tracks(
            session, PlaylistRecipeInput.model_validate(data), Path(root)
        )
    return [track.title for track in selection.tracks]


JAZZ: dict[str, Any] = {"rule": {"metadata": [{"field": "genre", "value": "Jazz"}]}}


def test_a_rule_playlist_keeps_its_order_through_changes_of_the_library(library: Any) -> None:
    service, root = library
    drawn = _names(service, root, **JAZZ)
    assert len(drawn) == 60 and drawn != sorted(drawn)
    song = InventoryRecordModel
    with service.session_factory.begin() as session:
        row = session.query(song).filter(song.title == "Song 7").one()
        # Renamed, moved, tagged anew and read again: still the same song.
        moved = Path(root) / "Elsewhere" / "Renamed.mp3"
        row.path, row.normalized_path = str(moved), normalize_path(moved)
        row.filename, row.artist, row.size_bytes = moved.name, "Quiet Harbor", 4_100_000
        session.execute(delete(song).where(song.title.in_(("Song 20", "Song 33"))))
        session.execute(update(song).where(song.title == "Song 41").values(genre="Folk"))
        session.execute(
            insert(song),
            [
                {
                    "path": str(Path(root) / f"New {number}.mp3"),
                    "normalized_path": normalize_path(Path(root) / f"New {number}.mp3"),
                    "filename": f"New {number}.mp3",
                    "size_bytes": 1,
                    "modified_time_ns": 1,
                    "status": "ok",
                    "discovered_at": row.discovered_at,
                    "title": f"New {number}",
                    "genre": "Jazz",
                }
                for number in range(3)
            ],
        )
    after = _names(service, root, **JAZZ)
    left = {"Song 20", "Song 33", "Song 41"}
    assert [title for title in after if not title.startswith("New")] == [
        title for title in drawn if title not in left
    ]
    assert len(after) == 60
    other = {**JAZZ, "sort": {"field": "random", "seed": 50}}
    assert not order_stays(after, _names(service, root, **other))


def test_a_list_of_songs_and_a_rule_draw_the_same_order(library: Any) -> None:
    service, root = library
    with service.session_factory() as session:
        jazz = InventoryRecordModel.genre == "Jazz"
        ids = [row.id for row in session.query(InventoryRecordModel).filter(jazz)]
    assert _names(service, root, track_ids=ids[::-1]) == _names(service, root, **JAZZ)
