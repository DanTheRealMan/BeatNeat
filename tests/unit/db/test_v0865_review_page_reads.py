"""0.8.65: what one Review page reads, and what it keeps for the next page.

The first page with names no page has shown costs the most: the server looked up every name in five
indexes, worked out the genre rules again and read each applied row's Undo on its own. These tests
hold the number of reads, and that a page shows the same rows as the whole queue."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import event, text

from beatneat.application import genre_policy as genres
from beatneat.config import UserSettings
from beatneat.db import review_repository, review_spelling_index, undone_applies
from beatneat.db.engine import create_database, create_session_factory


@pytest.fixture
def engine(tmp_path: Path):
    made = create_database(tmp_path / "inventory.sqlite3")
    yield made
    made.dispose()


def _statements(engine) -> list[str]:
    seen: list[str] = []
    event.listen(
        engine,
        "before_cursor_execute",
        lambda _connection, _cursor, sql, _parameters, _context, _many: seen.append(sql),
    )
    return seen


def test_the_spelling_indexes_are_looked_for_again_only_after_a_schema_change(engine) -> None:
    factory = create_session_factory(engine)
    with factory() as session:
        assert review_spelling_index.spelling_indexes_available(session)
    seen = _statements(engine)
    with factory() as session:
        assert review_spelling_index.spelling_indexes_available(session)
    assert seen == ["PRAGMA schema_version"]

    with factory() as session:
        # A write that is taken back leaves nothing behind.
        session.execute(text("BEGIN IMMEDIATE"))
        session.execute(text(f"DROP INDEX {review_spelling_index.ALBUM_INDEX.name}"))
        assert not review_spelling_index.spelling_indexes_available(session)
        session.rollback()
        assert review_spelling_index.spelling_indexes_available(session)

    with engine.begin() as connection:
        connection.exec_driver_sql(f"DROP INDEX {review_spelling_index.ALBUM_INDEX.name}")
    with factory() as session:
        assert not review_spelling_index.spelling_indexes_available(session)
    with engine.begin() as connection:
        connection.exec_driver_sql(review_spelling_index.ALBUM_INDEX.create_sql)
    with factory() as session:
        assert review_spelling_index.spelling_indexes_available(session)


def test_undone_rows_are_found_in_two_reads_by_their_indexes(engine) -> None:
    seen = _statements(engine)
    with create_session_factory(engine)() as session:
        asked = [f"candidate-{number}" for number in range(50)]
        assert undone_applies.undone_candidates(session, asked) == frozenset()
        assert undone_applies.undone_candidates(session, []) == frozenset()
        assert len([sql for sql in seen if "file_transaction_events" in sql]) == 1
        applies, undos = (
            [str(row[3]) for row in session.execute(text(f"EXPLAIN QUERY PLAN {sql}"), given)]
            for sql, given in (
                (undone_applies._NEWEST_APPLIES_SQL, {"candidates": '["synthetic"]'}),
                (undone_applies._UNDOS_OF_SQL, {"operations": '["synthetic"]'}),
            )
        )
    assert any("SEARCH decision USING" in step and "candidate_id=?" in step for step in applies)
    assert any("ix_file_event_apply_decision_id (manifest_decision_id=?)" in s for s in applies)
    assert any("ix_file_event_undo_parent (parent_operation_id=?)" in step for step in undos)
    for plan in (applies, undos):
        assert not [s for s in plan if s.startswith("SCAN") and "VIRTUAL TABLE" not in s], plan


def test_the_genre_rules_are_kept_until_the_genres_or_their_settings_change(
    engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    counts = {"Rock": 3, "rock": 1, "Children'S Music": 2}
    monkeypatch.setattr(genres, "cached_genre_counts", lambda _session, _junk: counts)
    genres.forget_spellings()
    with create_session_factory(engine)() as session:
        settings = UserSettings()
        first = genres.genre_policy(session, settings)
        assert genres.genre_policy(session, UserSettings()) is first
        assert first.written("rock") == "Rock"

        # A saved list changed in place is a different setting.
        settings.junk_genres.append("Rock")
        changed = genres.genre_policy(session, settings)
        assert changed is not first
        assert changed.written("rock") is None

        # New counts (a scan, a genre repair) make new rules.
        counts = {"Rock": 1, "ROCK": 9}
        assert genres.genre_policy(session, UserSettings()).written("rock") == "ROCK"
        assert (
            genres.genre_policy(session, UserSettings(genre_spelling="leave")).written("rock")
            == "rock"
        )
        kept = genres.genre_policy(session, UserSettings())
        genres.forget_spellings()
        assert genres.genre_policy(session, UserSettings()) is not kept


def test_a_page_and_one_track_start_from_the_queue_s_kept_statement() -> None:
    # Building the statement took 7 ms, longer than reading one track; a small library felt it.
    def statement(**changes: object):
        return review_repository._queue_statement(
            **{
                "limit": 100,
                "offset": 0,
                "normalized_path": None,
                "damaged_only": False,
                "undecided_only": False,
            }
            | changes  # type: ignore[arg-type]
        )

    assert statement() is statement()
    assert statement(offset=100) is not statement()
    # One statement for every track: its path is a parameter.
    one = statement(limit=1, normalized_path="c:/music/one.mp3")
    assert one is statement(limit=1, normalized_path="c:/music/two.mp3")
    assert ":queue_path" in str(one) and "one.mp3" not in str(one.compile().params)
