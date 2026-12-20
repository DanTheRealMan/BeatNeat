"""Review looks artist names up when it needs them; it never loads a whole name table (0.8.65).

On a real library (78,463 rows in Review, 234,660 stored artist names) every queue range, page and
single row loaded every stored name: the queue took 32 s in 14 worker processes instead of 6 s, and
one row 2.7 s instead of 0.09 s. The test libraries had no stored names, so nothing showed it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session

from beatneat.application.review_album_artist import ReviewAlbumArtistEvidence
from beatneat.config import UserSettings
from beatneat.db.artist_name_repository import ArtistNameAuthorityStore, RecordedArtistSpellings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import (
    IdentificationWorkRepository,
    _provider_artist_alias_key,
)
from beatneat.db.models import ProviderArtistAliasModel
from beatneat.domain.artist_names import artist_spelling_key

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_ALIASES = (
    ("id-oak", "The Oaks"),
    ("id-oak", "Oaks"),
    ("id-oak", "Oaks & Friends"),
    ("id-elm", "Elm"),
    ("id-ivy-1", "Ivy"),
    ("id-ivy-2", "Ivy"),
)


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    with create_session_factory(engine)() as opened:
        for identity, alias in _ALIASES:
            opened.add(
                ProviderArtistAliasModel(
                    provider="musicbrainz",
                    provider_artist_id=identity,
                    normalized_alias=_provider_artist_alias_key(alias),
                    alias=alias,
                    retrieved_at=_NOW,
                )
            )
        opened.add(
            ProviderArtistAliasModel(
                provider="discogs",
                provider_artist_id="other",
                normalized_alias=_provider_artist_alias_key("Elm"),
                alias="Elm (2)",
                retrieved_at=_NOW,
            )
        )
        opened.commit()
        yield opened
    engine.dispose()


def _statements(session: Session) -> list[tuple[str, Any]]:
    seen: list[tuple[str, Any]] = []
    event.listen(
        session.get_bind(),
        "before_cursor_execute",
        lambda _c, _u, statement, parameters, _x, _m: seen.append((statement, parameters)),
    )
    return seen


def test_a_name_belongs_to_one_artist_or_to_none(session: Session) -> None:
    index = IdentificationWorkRepository(session).artist_alias_index(provider="musicbrainz")

    assert index.identity("  the   OAKS ") == "id-oak"
    assert index.aliases("Oaks") == ("Oaks", "Oaks & Friends", "The Oaks")
    assert index.identity("Elm") == "id-elm"  # another provider's "Elm" doesn't count
    assert index.identity("Ivy") is None and index.aliases("Ivy") == ()  # two artists
    for unknown in ("", "   ", "???", "Nobody", "x" * 501):
        assert index.identity(unknown) is None
        assert index.aliases(unknown) == ()


def test_the_lookups_agree_with_the_one_name_routes(session: Session) -> None:
    repository = IdentificationWorkRepository(session)
    index = repository.artist_alias_index(provider="musicbrainz")
    for name in ("Oaks", "The Oaks", "Elm", "Ivy", "Nobody", "oaks and friends", "!!!"):
        assert index.identity(name) == repository.provider_artist_id_for_name(
            provider="musicbrainz", alias=name
        )
        assert index.aliases(name) == repository.provider_artist_aliases_for_name(
            provider="musicbrainz", alias=name
        )


def test_review_evidence_reads_no_name_table_whole(session: Session) -> None:
    ArtistNameAuthorityStore(create_session_factory(session.get_bind())).set_override(
        artist_spelling_key("Oaks"), "The Oaks"
    )
    seen = _statements(session)

    evidence = ReviewAlbumArtistEvidence.read(session, UserSettings(), [])
    tables = ("provider_artist_aliases", "artist_name_authority")
    assert [s for s, _ in seen if any(table in s for table in tables)] == []

    for _ in range(3):  # a name is looked up once, also when nothing is found
        assert evidence.same_provider_artist("Oaks", "The Oaks")
        assert evidence.recorded_name(artist_spelling_key("Oaks")) == "The Oaks"
        assert evidence.recorded_name(artist_spelling_key("Nobody")) is None
        assert evidence.aliases.aliases("Nobody") == ()
    lookups = [(s, p) for s, p in seen if any(table in s for table in tables)]
    assert len(lookups) == 5  # three names, two confirmed spellings
    for statement, parameters in lookups:
        plan = session.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)
        steps = [str(row[3]) for row in plan]
        assert all(step.startswith("SEARCH ") for step in steps), (statement, steps)


def test_a_lookup_never_writes_what_the_session_holds(session: Session) -> None:
    session.add(
        ProviderArtistAliasModel(
            provider="musicbrainz",
            provider_artist_id="id-new",
            normalized_alias="fern",
            alias="Fern",
            retrieved_at=_NOW,
        )
    )
    index = IdentificationWorkRepository(session).artist_alias_index(provider="musicbrainz")
    assert index.identity("Fern") is None
    assert RecordedArtistSpellings(session).entry("fern") is None
    assert len(session.new) == 1
    session.rollback()
    assert session.scalar(text("SELECT count(*) FROM provider_artist_aliases")) == 7


def test_the_names_of_a_page_are_looked_up_together(session: Session) -> None:
    ArtistNameAuthorityStore(create_session_factory(session.get_bind())).set_override(
        artist_spelling_key("Elm"), "ELM"
    )
    names = ("Oaks", "The Oaks", "Elm", "Ivy", "Nobody", "!!!", "x" * 501)
    single = IdentificationWorkRepository(session).artist_alias_index(provider="musicbrainz")
    expected = [(single.identity(name), single.aliases(name)) for name in names]
    seen = _statements(session)

    evidence = ReviewAlbumArtistEvidence.read(session, UserSettings(), [], names=names)
    lookups = [
        (statement, parameters)
        for statement, parameters in seen
        if "provider_artist_aliases" in statement or "artist_name_authority" in statement
    ]
    assert len(lookups) == 3  # the confirmed spellings, the artists, the artists' other names
    for statement, parameters in lookups:
        plan = session.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)
        steps = [str(row[3]) for row in plan]
        assert not any(
            step.startswith("SCAN ") and "asked" not in step and "json_each" not in step
            for step in steps
        ), (statement, steps)

    seen.clear()
    assert [
        (evidence.aliases.identity(name), evidence.aliases.aliases(name)) for name in names
    ] == expected
    assert evidence.recorded_name(artist_spelling_key("Elm")) == "ELM"
    assert evidence.recorded_name(artist_spelling_key("Nobody")) is None
    assert seen == []  # everything asked for was there, also what doesn't exist
