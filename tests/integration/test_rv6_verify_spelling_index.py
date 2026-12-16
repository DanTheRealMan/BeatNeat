"""Fifth verification (0.8.65, Review comparisons): the Review spelling index against the
inventory it is derived from. Invented names; a temporary database."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from tests.integration.test_review_repository import _inspected_file

from beatneat.application.credit_spelling import LibraryArtistSpellings
from beatneat.application.review_spellings import review_spelling_sources
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_spelling_index import (
    ARTIST_INDEX,
    rebuild_mismatched_spelling_indexes,
    register_spelling_index_functions,
)
from beatneat.domain.artist_names import artist_spelling_key

_NAMES = ("Glass Harbor", "Tallow Choir", "The Asters", "Winter Benefit")


def _served(factory: sessionmaker[Session], names: tuple[str, ...]) -> dict[str, Counter[str]]:
    """What a bounded Review read is served for these artists, in a new session."""

    with factory() as session:
        artists, _albums = review_spelling_sources(session, indexed=True)
        spellings = artists.get()
        return {
            name: Counter(spellings.artists.get(artist_spelling_key(name)) or {}) for name in names
        }


def _truth(factory: sessionmaker[Session], names: tuple[str, ...]) -> dict[str, Counter[str]]:
    with factory() as session:
        spellings = LibraryArtistSpellings.read_session(session)
        return {
            name: Counter(spellings.artists.get(artist_spelling_key(name)) or {}) for name in names
        }


def _library(tmp_path: Path) -> tuple[sessionmaker[Session], list[Path]]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = [tmp_path / f"song-{index}.mp3" for index in range(8)]
    for index, path in enumerate(paths):
        _inspected_file(factory, path)
        with factory.begin() as session:
            session.execute(
                text("UPDATE inventory_records SET artist = :artist WHERE path = :path"),
                {"artist": _NAMES[index % len(_NAMES)], "path": str(path)},
            )
    return factory, paths


def test_the_startup_check_finds_a_mismatch_that_is_not_in_the_first_row(tmp_path: Path) -> None:
    """Ruling: a mismatch is never served silently. One row's index entry was written under
    another key (an older build, or a spelling rule that changed for some names only). The
    check looks at one sampled key per index; this row is not the sample."""

    factory, paths = _library(tmp_path)
    with factory.begin() as session:
        connection = session.connection()
        raw = connection.connection.driver_connection
        assert raw is not None
        raw.create_function(
            ARTIST_INDEX.function,
            1,
            lambda value: "stale" if value == "TALLOW CHOIR" else artist_spelling_key(value or ""),
            deterministic=True,
        )
        # The write that the differing rule indexed.
        connection.execute(
            text("UPDATE inventory_records SET artist = 'TALLOW CHOIR' WHERE path = :path"),
            {"path": str(paths[5])},
        )
        register_spelling_index_functions(raw)
    assert _truth(factory, ("Tallow Choir",))["Tallow Choir"] == Counter(
        {"Tallow Choir": 1, "TALLOW CHOIR": 1}
    )
    with factory.begin() as session:
        rebuilt = rebuild_mismatched_spelling_indexes(session.connection())
    served = _served(factory, ("Tallow Choir",))
    assert served == _truth(factory, ("Tallow Choir",)), (rebuilt, served)


def test_one_repository_observes_its_sessions_inventory_writes(tmp_path: Path) -> None:
    from dataclasses import replace

    from tests.integration.test_review_repository import _candidate

    from beatneat.db.review_repository import IdentificationReviewRepository

    factory, paths = _library(tmp_path)
    with factory.begin() as session:
        session.execute(
            text("""
            UPDATE inventory_records
            SET album = 'Current LP', album_artist = artist
        """)
        )
        repo = IdentificationReviewRepository(session)
        repo.replace_candidates(
            paths[0],
            (replace(_candidate(), artist="Tallow Choir", album_artist="Tallow Choir"),),
        )
        before = repo.get_queue_item(paths[0])
        assert before is not None and before.proposed_album_artist == "Tallow Choir"
        session.execute(
            text("""
            UPDATE inventory_records
            SET artist = 'TALLOW CHOIR', album_artist = 'TALLOW CHOIR'
            WHERE artist = 'Tallow Choir'
        """)
        )
        expected = IdentificationReviewRepository(session).get_queue_item(paths[0])
        assert expected is not None and expected.proposed_album_artist == "TALLOW CHOIR"
        after = repo.get_queue_item(paths[0])
        assert after is not None
        assert after.proposed_album_artist == expected.proposed_album_artist


def test_the_stored_rules_version_requires_all_indexes_to_be_rebuilt(tmp_path: Path) -> None:
    from beatneat.db.review_spelling_index import SPELLING_INDEXES, SPELLING_RULES_STAMP

    factory, _paths = _library(tmp_path)
    with factory.begin() as session:
        connection = session.connection()
        connection.exec_driver_sql(
            "UPDATE review_spelling_rules SET rules_stamp = 'old-unicode-rules' WHERE id = 1"
        )
        assert rebuild_mismatched_spelling_indexes(connection) == tuple(
            index.name for index in SPELLING_INDEXES
        )
        assert (
            connection.exec_driver_sql("SELECT rules_stamp FROM review_spelling_rules").scalar_one()
            == SPELLING_RULES_STAMP
        )
        assert rebuild_mismatched_spelling_indexes(connection) == ()
