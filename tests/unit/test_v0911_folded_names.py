"""Grouping and matching must agree across database and Python spellings."""

import pytest
from sqlalchemy import literal, select
from tests.unit.application.library_statistics_support import Track, add_root, seed_tracks

from beatneat.application.genre_repair import artist_genre_counts
from beatneat.automation.lyrics_batch import LyricsBatchScope, _scope_query
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.folded_text import contains_text, folded_name, name_key
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.scope import ScanRoot


@pytest.fixture()
def songs(tmp_path):
    engine = create_database(tmp_path / "library.sqlite3")
    root = tmp_path / "music"
    add_root(engine, root)
    seed_tracks(
        engine,
        root,
        [
            Track("one.mp3", artist="Straße", album="BÄR", genre="Folk"),
            Track("two.mp3", artist="STRASSE", album="ba\u0308r", genre="Folk"),
            Track("three.mp3", artist="Straße", album="Bar", genre="Folk"),
        ],
    )
    with create_session_factory(engine)() as session:
        yield session, root
    engine.dispose()


def test_search_and_group_fold_in_both_directions(songs):
    session, _ = songs
    for one, other in [("BÄR", "ba\u0308r"), ("ba\u0308r", "BÄR")]:
        assert folded_name(one) == folded_name(other)
        assert session.scalar(select(name_key(literal(one)))) == folded_name(other)
        assert session.scalar(select(contains_text(other, (literal(one),))))
    assert not session.scalar(select(contains_text("bar", (literal("BÄR"),))))


def test_genres_combine_the_artists_spellings(songs):
    session, _ = songs
    assert artist_genre_counts(session, GenrePolicy()) == {"strasse": {"folk": 3}}


def test_cover_search_includes_all_spellings_even_when_the_source_matches(songs):
    session, root = songs
    matches = InventoryRepository(session).list_exact_album_artwork_paths(
        album="BÄR", artist="Straße"
    )
    assert matches == (root / "one.mp3", root / "two.mp3")


def test_lyrics_album_keeps_distinct_accents(songs):
    session, root = songs
    query = _scope_query(
        LyricsBatchScope(album="bär", album_artist="strasse"), (ScanRoot(root, True),)
    )
    assert {row.path for row in session.execute(query)} == {
        str(root / "one.mp3"),
        str(root / "two.mp3"),
    }
