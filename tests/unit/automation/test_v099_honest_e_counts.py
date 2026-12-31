"""0.9.9: the Plex checks say what they could not compare.

A name without an album in Plex, an artist with tracks that BeatNeat does not know, and a file
whose compilation flag can't be read used to leave no trace in the answer, so a page could say
that everything is right.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.automation.test_v0744_plex_album_duplicates import _library as albums_library
from tests.unit.automation.test_v0762_plex_artist_repair import _library as artists_library

from beatneat.automation import plex_album_duplicate_operations as albums
from beatneat.automation.artist_name_operations import invalidate_artist_name_model_cache
from beatneat.automation.plex_artist_repair_operations import invalidate_plex_artist_cache
from beatneat.automation.plex_check_operations import compilation_flags


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    albums.invalidate_album_catalog_cache()
    invalidate_plex_artist_cache()
    invalidate_artist_name_model_cache()
    yield
    albums.invalidate_album_catalog_cache()


def test_the_album_check_names_the_artists_that_plex_does_not_have(tmp_path: Path) -> None:
    service, _plex, _music = albums_library(tmp_path)
    everything = service.audit_plex_album_duplicates()
    assert everything["artists_not_found"] == [] and everything["albums_without_artist"] == 0

    # One artist without a duplicate, one spelled another way, and one that nobody has.
    named = service.audit_plex_album_duplicates(artists=["QUEEN", "Nobody Here", "beatles, the"])
    assert "Nobody Here" in named["artists_not_found"]
    assert "QUEEN" not in named["artists_not_found"]
    # The next page of the same check says the same.
    again = service.audit_plex_album_duplicates(artists=["Nobody Here"], offset=1, limit=1)
    assert again["total"] == 0 and again["artists_not_found"] == ["Nobody Here"]


def test_the_album_check_says_what_plex_has_for_each_name(tmp_path: Path) -> None:
    """0.9.10: a line for each typed name, from the albums that the check just read."""

    service, plex, _music = albums_library(tmp_path)
    names = ["QUEEN", "Nobody Here", "Queeen"]
    service.audit_plex_album_duplicates(artists=names)
    before = len(plex.requests)
    found = service._plex_album_duplicates().artists_named(names)
    assert len(plex.requests) == before
    assert found[0]["title"] == "Queen" and found[0]["albums"] >= 1
    assert [about["albums"] for about in found[1:]] == [0, 0]
    assert found[1]["near"] == () and found[2]["near"] == ("Queen",)
    assert found[1]["paths"] == [] and found[1]["elsewhere"] == 0


def test_the_artist_check_counts_the_artists_with_tracks_it_could_not_compare(
    tmp_path: Path,
) -> None:
    service, plex, _music = artists_library(tmp_path)
    plex.artist("600", "Alpha Unheard")
    plex.album("1006", "600", "Not Scanned")
    plex.track("16", "1006", "/music/New/Alpha Unheard - Later.mp3")  # no file of the library
    plex.artist("700", "Jay Partly")
    before = service.audit_plex_artists(classes=["ok"])
    assert before["partly_known_count"] == 0

    # An artist whose other tracks agree keeps its class, and comes first among those.
    service.execute_plex_artist_repair(
        ["185471"],
        confirmation_id=service.preview_plex_artist_repair(["185471"])["confirmation_id"],
    )
    plex.track("17", "1001", "/music/Jay/Jay-Z - Not Scanned.mp3")
    result = service.audit_plex_artists(classes=["ok"], refresh=True)
    assert [item["rating_key"] for item in result["items"]][:1] == ["185471"]
    assert result["items"][0]["unknown_track_count"] == 1
    assert result["partly_known_count"] == 1
    unknown = service.audit_plex_artists(classes=["unknown_tracks"])
    assert unknown["partly_known_count"] == unknown["total"] == 1


def test_a_file_whose_compilation_flag_cannot_be_read_is_counted(tmp_path: Path) -> None:
    paths = [str(tmp_path / f"{name}.mp3") for name in ("one", "two", "three", "four")]
    flags = {paths[0]: True, paths[1]: None, paths[2]: False, paths[3]: None}
    found, unread = compilation_flags(paths, reader=flags.__getitem__)
    assert sorted(found.values()) == [False, True] and unread == 2
    # The files behind the limit are counted with them.
    found, unread = compilation_flags(paths, limit=2, reader=flags.__getitem__)
    assert list(found.values()) == [True] and unread == 3
