"""Immutable Review decision history schema integration tests."""

from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.review_repository import IdentificationReviewRepository


def _valid_history_values() -> dict[str, object]:
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "batch_id": "22222222-2222-4222-8222-222222222222",
        "inventory_record_id": 1,
        "candidate_id": "candidate-1",
        "path": r"C:\Music\song.mp3",
        "decision": "approved",
        "reason": None,
        "provider": "acoustid+musicbrainz",
        "provider_recording_id": "recording-1",
        "provider_release_id": "release-1",
        "proposed_title": "Title",
        "proposed_artist": "Artist",
        "proposed_album": "Album",
        "confidence_score": 0.96,
        "decided_at": "2026-07-26 12:00:00",
    }


def test_review_decision_history_rejects_mutation_deletion_and_invalid_shape(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "history.sqlite3")
    insert_statement = text(
        """
        insert into review_decisions (
            id, batch_id, inventory_record_id, candidate_id, path, decision, reason,
            provider, provider_recording_id, provider_release_id, proposed_title,
            proposed_artist, proposed_album, confidence_score, decided_at
        ) values (
            :id, :batch_id, :inventory_record_id, :candidate_id, :path, :decision, :reason,
            :provider, :provider_recording_id, :provider_release_id, :proposed_title,
            :proposed_artist, :proposed_album, :confidence_score, :decided_at
        )
        """
    )
    with engine.begin() as connection:
        connection.execute(insert_statement, _valid_history_values())

    for statement in (
        "update review_decisions set proposed_title = 'Altered'",
        "delete from review_decisions",
    ):
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.execute(text(statement))

    invalid = _valid_history_values() | {
        "id": "decision-2",
        "candidate_id": "candidate-2",
        "reason": "approved rows cannot carry a reason",
    }
    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(insert_statement, invalid)


def test_review_decision_history_allows_missing_recording_id_and_rejects_malformed_snapshots(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "history-shape.sqlite3")
    insert_statement = text(
        """
        insert into review_decisions (
            id, batch_id, inventory_record_id, candidate_id, path, decision, reason,
            provider, provider_recording_id, provider_release_id, proposed_title,
            proposed_artist, proposed_album, confidence_score, decided_at
        ) values (
            :id, :batch_id, :inventory_record_id, :candidate_id, :path, :decision, :reason,
            :provider, :provider_recording_id, :provider_release_id, :proposed_title,
            :proposed_artist, :proposed_album, :confidence_score, :decided_at
        )
        """
    )
    without_recording_id = _valid_history_values() | {
        "id": "33333333-3333-4333-8333-333333333333",
        "candidate_id": "candidate-without-recording",
        "provider_recording_id": None,
    }
    with engine.begin() as connection:
        connection.execute(insert_statement, without_recording_id)

    invalid_overrides = (
        {"path": "   "},
        {"provider": ""},
        {"provider_recording_id": "   "},
        {"provider_release_id": "   "},
        {"proposed_title": ""},
        {"proposed_artist": "   "},
        {"proposed_album": "   "},
        {"confidence_score": -0.01},
        {"confidence_score": 1.01},
        {"inventory_record_id": 0},
    )
    for index, override in enumerate(invalid_overrides):
        invalid = (
            _valid_history_values()
            | {
                "id": f"invalid-{index}",
                "candidate_id": f"invalid-candidate-{index}",
            }
            | override
        )
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.execute(insert_statement, invalid)


@pytest.mark.parametrize(
    "override",
    [
        {"id": ""},
        {"id": "x" * 1000},
        {"id": "not-a-uuid-but-exactly-thirty-six!!"},
        {"decided_at": "not-a-timestamp"},
        {"decided_at": "0"},
        {"decided_at": "now"},
        {"decided_at": "2026-02-30 12:00:00"},
        {"id": "11111111-1111-4111-8111-11111111111-"},
        {"batch_id": "22222222-2222-4222-8222-22222222222-"},
        {"decided_at": "0000-01-01 00:00:00"},
    ],
)
def test_review_decision_history_rejects_malformed_identity_and_timestamp(
    override: dict[str, object], tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "history-identity.sqlite3")
    values = _valid_history_values() | override
    insert_statement = text(
        """
        insert into review_decisions (
            id, batch_id, inventory_record_id, candidate_id, path, decision, reason,
            provider, provider_recording_id, provider_release_id, proposed_title,
            proposed_artist, proposed_album, confidence_score, decided_at
        ) values (
            :id, :batch_id, :inventory_record_id, :candidate_id, :path, :decision, :reason,
            :provider, :provider_recording_id, :provider_release_id, :proposed_title,
            :proposed_artist, :proposed_album, :confidence_score, :decided_at
        )
        """
    )
    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(insert_statement, values)


def test_history_snapshot_excludes_later_equal_timestamp_rows(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "history-paging.sqlite3")
    insert_statement = text(
        """
        insert into review_decisions (
            id, batch_id, inventory_record_id, candidate_id, path, decision, reason,
            provider, provider_recording_id, provider_release_id, proposed_title,
            proposed_artist, proposed_album, confidence_score, decided_at
        ) values (
            :id, :batch_id, :inventory_record_id, :candidate_id, :path, :decision, :reason,
            :provider, :provider_recording_id, :provider_release_id, :proposed_title,
            :proposed_artist, :proposed_album, :confidence_score, :decided_at
        )
        """
    )
    with engine.begin() as connection:
        for index in range(101):
            connection.execute(
                insert_statement,
                _valid_history_values()
                | {
                    "id": f"00000000-0000-4000-8000-{index:012x}",
                    "candidate_id": f"candidate-{index}",
                    "inventory_record_id": index + 1,
                    "path": rf"C:\Music\song-{index:03}.mp3",
                },
            )
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        snapshot = repository.decision_history_snapshot()
        first_page = repository.list_decision_history(
            limit=100,
            offset=0,
            snapshot_max_sequence=snapshot.max_sequence,
        )
    assert len(first_page) == 100

    with engine.begin() as connection:
        connection.execute(
            insert_statement,
            _valid_history_values()
            | {
                "id": "ffffffff-ffff-4fff-8fff-ffffffffffff",
                "candidate_id": "candidate-new",
                "inventory_record_id": 999,
                "path": r"C:\Music\new.mp3",
            },
        )

    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        second_page = repository.list_decision_history(
            limit=100,
            offset=100,
            snapshot_max_sequence=snapshot.max_sequence,
        )
    assert len(second_page) == 1
    assert second_page[0].candidate_id == "candidate-100"


@pytest.mark.migration_round_trip
def test_review_decision_history_migration_downgrades_and_reupgrades(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.sqlite3"
    url = f"sqlite:///{database_path}"
    config = Config()
    config.set_main_option(
        "script_location",
        str(resources.files("beatneat.db.migrations")),
    )
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url, future=True)

    command.upgrade(config, "head")
    assert "review_decisions" in inspect(engine).get_table_names()
    with engine.connect() as connection:
        triggers = set(
            connection.execute(
                text(
                    "select name from sqlite_master "
                    "where type = 'trigger' and tbl_name = 'review_decisions'"
                )
            ).scalars()
        )
    assert triggers == {
        "review_decisions_update_guard",
        "review_decisions_delete_guard",
        "review_decisions_insert_date_guard",
        "review_decisions_insert_supplemental_guard",
        "review_decisions_lyrics_guard",
        "review_decisions_release_keeps_guard",
        "review_decisions_choices_guard",
        # 0.8.15 (migration 0084): the identification generation's triggers.
        "trg_generation_review_decisions_insert",
        "trg_generation_review_decisions_update",
        "trg_generation_review_decisions_delete",
    }

    command.downgrade(config, "0016_mutation_journal")
    assert "review_decisions" not in inspect(engine).get_table_names()
    command.upgrade(config, "head")
    assert "review_decisions" in inspect(engine).get_table_names()
