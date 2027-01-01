"""The journals' lookups read their plain columns (0.8.36, part JX), on the real chain.

Since 0.8.31 every journal payload is compressed, so the JSON expression indexes over the text
payload index NULL; with fresh statistics SQLite scanned the whole journal for every Apply's
decision checks. The revision (``*_journal_lookup_columns``) fills the lookup columns of the
events that lack them, makes every event carry them, reads them in the decision triggers through
their indexes by name and drops the expression indexes. These tests prove that every existing row
keeps its guarantees (the same intents are refused and accepted before and after, the same rows
and payloads, the columns equal to the payloads), that an unknown definition or a disagreeing row
changes nothing, the round trip, and that the checks read one index whatever the statistics say;
and that a start after the revision refreshes the two journals' statistics, bounded, only when the
database keeps statistics.

The revision is found by its name, so its number lives in the migration alone.
"""

from __future__ import annotations

import importlib
import json
import shutil
import uuid
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from alembic import command
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from tests.integration.test_artwork_transaction_events import _payload as _artwork_payload
from tests.integration.test_artwork_transaction_events import _seed_review as _seed_artwork_review
from tests.integration.test_file_transaction_events import _seed_review_approval, _valid_payload
from tests.journal_lookups import (
    ARTWORK_LOOKUP_COLUMNS,
    FILE_LOOKUP_COLUMNS,
    artwork_lookup_values,
    file_lookup_values,
)
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config
from tests.unit.db.test_v0835b_schema_converge_migration import _connect, _engine, _schema

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.db import compressed_text
from beatneat.db.activity_repository import ActivityRepository
from beatneat.db.artwork_execution_repository import (
    ArtworkAuthorizationRepository,
    serialize_artwork_execution_snapshot,
)
from beatneat.db.engine import create_database, create_session_factory, refresh_statistics
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ArtworkExecutionSnapshotModel
from beatneat.db.written_twin_repository import WrittenTwinRepository


def _migration() -> ModuleType:
    versions = resources.files("beatneat.db.migrations.versions")
    (name,) = [
        entry.name.removesuffix(".py")
        for entry in versions.iterdir()
        if entry.name.endswith("_journal_lookup_columns.py")
    ]
    return importlib.import_module(f"beatneat.db.migrations.versions.{name}")


MIGRATION = _migration()
REVISION: str = MIGRATION.revision
PREVIOUS: str = MIGRATION.down_revision
_AT = "2026-11-22 12:00:00.000000"
_FILE = "file_transaction_events"
_ARTWORK = "artwork_transaction_events"
_CHAIN = (
    "INTENT_RECORDED",
    "PREPARED",
    "PROMOTION_INTENT",
    "FILESYSTEM_COMMITTED",
    "PROJECTION_INTENT",
    "PROJECTION_UPDATED",
    "COMMITTED",
)
_LIVE = "Review decision already has a live or committed file Apply"
_ARTWORK_TAKEN = "artwork Review decision already has an Apply"
# Every column of a journal row the revision may not change, then its three lookup columns.
_ROW = (
    "sequence, operation_id, event_index, parent_operation_id, transaction_kind, event_type, "
    "payload_document, payload_compressed, occurred_at"
)
_DECODED = "COALESCE(payload_document, mp3_cleaner_document(payload_compressed))"
_FIELDS = {
    _FILE: (
        "manifest_decision_id",
        f"json_extract(json_extract({_DECODED}, '$.manifest_document'), '$.decision_id')",
        "before_size_bytes",
        f"json_extract({_DECODED}, '$.before.size_bytes')",
        "before_sha256",
        f"json_extract({_DECODED}, '$.before.sha256_hex')",
    ),
    _ARTWORK: (
        "review_decision_id",
        f"json_extract({_DECODED}, '$.review_decision_id')",
        "before_size_bytes",
        f"json_extract({_DECODED}, '$.before.size_bytes')",
        "before_sha256",
        f"json_extract({_DECODED}, '$.before.sha256')",
    ),
}


def _decision(index: int) -> str:
    return f"{index:08d}-1111-4111-8111-111111111111"


def _raw_file_event(
    connection: Any,
    *,
    operation_id: str,
    index: int,
    event_type: str,
    document: str,
    columns: bool,
    compress: bool = False,
) -> None:
    """Seed a historical event with its stored payload and optional lookup columns."""

    extra = (
        (f", {FILE_LOOKUP_COLUMNS}", f", {file_lookup_values(':canonical')}")
        if columns
        else ("", "")
    )
    sql = (
        "INSERT INTO file_transaction_events (operation_id, event_index, parent_operation_id, "  # nosec B608
        "transaction_kind, event_type, payload_document, payload_compressed, "
        f"occurred_at{extra[0]}) "
        f"VALUES (:operation_id, :index, NULL, 'file_apply', :event_type, :document, "
        f":compressed, :at{extra[1]})"
    )
    stored = compressed_text.encode(document, enabled=compress)
    parameters = {
        "operation_id": operation_id,
        "index": index,
        "event_type": event_type,
        "document": document if isinstance(stored, str) else None,
        "compressed": stored if isinstance(stored, bytes) else None,
        "at": _AT,
    }
    if columns:
        parameters["canonical"] = document
    if not hasattr(connection, "exec_driver_sql"):
        connection.execute(sql, parameters)
    else:
        connection.execute(text(sql), parameters)


def _raw_artwork_intent(
    connection: Any, *, operation_id: str, document: str, columns: bool
) -> None:
    extra = (
        (f", {ARTWORK_LOOKUP_COLUMNS}", f", {artwork_lookup_values(':document')}")
        if columns
        else ("", "")
    )
    sql = (
        "INSERT INTO artwork_transaction_events (operation_id, event_index, "  # nosec B608
        "parent_operation_id, transaction_kind, event_type, payload_document, "
        f"occurred_at{extra[0]}) VALUES (:operation_id, 1, NULL, 'artwork_apply', "
        f"'INTENT_RECORDED', :document, :at{extra[1]})"
    )
    parameters = {"operation_id": operation_id, "document": document, "at": _AT}
    if not hasattr(connection, "exec_driver_sql"):
        connection.execute(sql, parameters)
    else:
        connection.execute(text(sql), parameters)


# How each decision's earlier Apply ends, how it is stored, and whether a new intent for the
# same decision is refused (the rule: one live or committed Apply per decision).
_SCENARIOS: dict[int, tuple[tuple[str, ...], str, bool]] = {
    1: (_CHAIN[:1], "older text", True),  # live, written before 0091 (no columns)
    2: (_CHAIN, "older text", True),  # committed, written before 0091
    3: (("INTENT_RECORDED", "ABORTED"), "older text", False),  # failed safely: retryable
    4: (("INTENT_RECORDED", "ROLLED_BACK"), "older text", False),
    5: (_CHAIN, "compressed", True),  # committed, written by 0.8.31 and later
    6: (_CHAIN[:3], "text with columns", True),  # live, compression off
    7: (("INTENT_RECORDED", "PREPARED", "ABORTED"), "compressed", False),
    8: ((), "", False),  # no earlier Apply
}


def _seed_file_journal(engine: Any) -> dict[int, str]:
    """Each scenario's decision approved and its earlier Apply written; operation per scenario."""

    operations: dict[int, str] = {}
    for number, (events, form, _refused) in _SCENARIOS.items():
        payload = _valid_payload(decision_id=_decision(number), candidate_id=f"candidate-{number}")
        _seed_review_approval(engine, payload)
        if not events:
            continue
        operation = f"{number:032x}"
        operations[number] = operation
        document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        # Seed the schema at this revision. The current writer also expects the lyrics column.
        with engine.begin() as connection:
            for index, event_type in enumerate(events, start=1):
                _raw_file_event(
                    connection,
                    operation_id=operation,
                    index=index,
                    event_type=event_type,
                    document=document,
                    columns=form != "older text",
                    compress=form == "compressed",
                )
    return operations


def _seed_artwork_journal(engine: Any, tmp_path: Path) -> dict[str, str]:
    """Two artwork decisions: one with an Apply written before 0091 (no columns), one without."""

    documents: dict[str, str] = {}
    factory = create_session_factory(engine)
    for name in ("older", "fresh"):
        payload = _artwork_payload(tmp_path / name)
        source = Path(str(payload["source_path"]))
        provenance = payload["artwork_provenance"]
        assert isinstance(provenance, dict)
        with factory.begin() as session:
            authorization = ArtworkAuthorizationRepository(session).authorize(
                source=source, candidate_id=str(payload["review_candidate_id"])
            )
            # The old schema predates the inventory fields used to check a current
            # cover pin. Seed its immutable snapshot directly with the original authority.
            document = serialize_artwork_execution_snapshot(
                source=source,
                provenance=ArtworkProvenance(**provenance),
                authorization=authorization,
            )
            session.add(
                ArtworkExecutionSnapshotModel(
                    decision_id=authorization.decision_id,
                    candidate_id=authorization.review_candidate_id,
                    source_path=str(source),
                    snapshot_document=document,
                    apply_authorized=True,
                    created_at=datetime.now(UTC),
                )
            )
        payload["review_decision_id"] = authorization.decision_id
        documents[name] = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    with engine.begin() as connection:
        _raw_artwork_intent(
            connection, operation_id="a" * 32, document=documents["older"], columns=False
        )
    return documents


def _journal_rows(database: Path, table: str) -> list[tuple[Any, ...]]:
    columns = ", ".join(_FIELDS[table][0::2])
    connection = _connect(database)
    try:
        return [
            tuple(row)
            for row in connection.execute(
                f"SELECT {_ROW}, {columns} FROM {table} ORDER BY sequence"  # nosec B608
            )
        ]
    finally:
        connection.close()


def _disagreeing(database: Path, table: str) -> int:
    """Rows whose lookup columns are not exactly their decoded payload's fields."""

    fields = _FIELDS[table]
    condition = " OR ".join(
        f"{fields[index]} IS NOT {fields[index + 1]}" for index in range(0, len(fields), 2)
    )
    connection = _connect(database)
    try:
        return int(
            connection.execute(
                f"SELECT count(*) FROM {table} WHERE {condition}"  # nosec B608
            ).fetchone()[0]
        )
    finally:
        connection.close()


def _try_file_intent(database: Path, number: int) -> str:
    """A new intent for a scenario's decision, inserted and rolled back: accepted or the reason."""

    payload = _valid_payload(decision_id=_decision(number), candidate_id=f"candidate-{number}")
    document = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    connection = _connect(database)
    try:
        _raw_file_event(
            connection,
            operation_id=uuid.uuid4().hex,
            index=1,
            event_type="INTENT_RECORDED",
            document=document,
            columns=True,
        )
        return "accepted"
    except Exception as error:  # the database's refusal is the outcome
        return str(error)
    finally:
        connection.rollback()
        connection.close()


def _try_artwork_intent(database: Path, document: str) -> str:
    connection = _connect(database)
    try:
        _raw_artwork_intent(
            connection, operation_id=uuid.uuid4().hex, document=document, columns=True
        )
        return "accepted"
    except Exception as error:
        return str(error)
    finally:
        connection.rollback()
        connection.close()


@pytest.mark.migration_round_trip
def test_every_existing_row_keeps_its_guarantees(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(database), PREVIOUS)
    engine = _engine(database)
    operations = _seed_file_journal(engine)
    artwork = _seed_artwork_journal(engine, tmp_path)
    engine.dispose()
    before = {table: _journal_rows(database, table) for table in (_FILE, _ARTWORK)}
    # The rows written as before 0091 lack their columns; every other row has them.
    assert sum(1 for row in before[_FILE] if row[-3] is None) == 1 + 7 + 2 + 2
    assert sum(1 for row in before[_ARTWORK] if row[-3] is None) == 1
    older = tmp_path / "older.sqlite3"
    shutil.copyfile(database, older)

    command.upgrade(_config(database), REVISION)

    for table in (_FILE, _ARTWORK):
        after = _journal_rows(database, table)
        # The same rows, payloads and keys, byte for byte (the count before and after).
        assert len(after) == len(before[table])
        assert [row[:-3] for row in after] == [row[:-3] for row in before[table]]
        # A column that was set is unchanged; every column now equals its payload's field.
        for old, new in zip(before[table], after, strict=True):
            if old[-3] is not None:
                assert new[-3:] == old[-3:]
            else:
                assert None not in new[-3:]
        assert _disagreeing(database, table) == 0
    # The rule, on the database before and after: the same intents refused and accepted.
    for number, (_events, _form, refused) in _SCENARIOS.items():
        outcomes = {_try_file_intent(older, number), _try_file_intent(database, number)}
        assert outcomes == ({_LIVE} if refused else {"accepted"}), (number, outcomes)
    assert {
        _try_artwork_intent(older, artwork["older"]),
        _try_artwork_intent(database, artwork["older"]),
    } == {_ARTWORK_TAKEN}
    assert {
        _try_artwork_intent(older, artwork["fresh"]),
        _try_artwork_intent(database, artwork["fresh"]),
    } == {"accepted"}
    # The Apply's own check reads the filled columns.
    engine = _engine(database)
    store = FileTransactionEventStore(create_session_factory(engine))
    for number, (_events, _form, refused) in _SCENARIOS.items():
        found = store.latest_blocking_apply_for_decision(_decision(number))
        assert (None if found is None else found.operation_id) == (
            operations[number] if refused else None
        ), number
    engine.dispose()


@pytest.mark.migration_round_trip
def test_the_revision_round_trips_and_keeps_every_trigger_in_its_place(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    previous = _schema(database)

    command.upgrade(config, REVISION)
    upgraded = _schema(database)
    objects = upgraded["objects"]
    for table, name, _older, newer in MIGRATION.REPLACED:
        if newer is None:
            assert f"trigger:{name}" not in objects
        else:
            assert objects[f"trigger:{name}"] == [table, newer]
    for table, name, sql in MIGRATION.ADDED:
        assert objects[f"trigger:{name}"] == [table, sql]
        # A new trigger fires after every other (it was created last on its table).
        assert upgraded["triggers"][table][-1] == name
    for name, _table, _sql in MIGRATION.DROPPED_INDEXES:
        assert f"index:{name}" not in objects
    # Every other trigger keeps its text and its place.
    for table in (_FILE, _ARTWORK):
        changed = {name for owner, name, *_rest in (*MIGRATION.REPLACED, *MIGRATION.ADDED)}
        assert [name for name in upgraded["triggers"][table] if name not in changed] == [
            name for name in previous["triggers"][table] if name not in changed
        ]
    kept = {
        key: value
        for key, value in previous["objects"].items()
        if key.split(":", 1)[1]
        not in {name for _table, name, *_rest in MIGRATION.REPLACED}
        | {name for name, _table, _sql in MIGRATION.DROPPED_INDEXES}
    }
    assert {key: objects[key] for key in kept} == kept

    command.downgrade(config, PREVIOUS)
    assert _schema(database) == previous

    command.upgrade(config, REVISION)
    assert _schema(database) == upgraded
    # A new database has the same definitions, in the same order.
    new = tmp_path / "new.sqlite3"
    command.upgrade(_config(new), REVISION)
    assert _schema(new)["objects"] == upgraded["objects"]
    assert _schema(new)["triggers"] == upgraded["triggers"]


def _drop_and_restore(
    database: Path, trigger: str, statements: list[tuple[str, tuple[Any, ...]]]
) -> None:
    """Run ``statements`` with one trigger dropped (a row no current release could write)."""

    connection = _connect(database)
    try:
        sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (trigger,)
        ).fetchone()[0]
        connection.execute(f'DROP TRIGGER "{trigger}"')
        for statement, parameters in statements:
            connection.execute(statement, parameters)
        connection.execute(sql)
        connection.commit()
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_a_compressed_event_without_its_columns_is_filled_from_its_decoded_text(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(database), PREVIOUS)
    engine = _engine(database)
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    engine.dispose()
    document = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    packed = compressed_text.encode(document, enabled=True)
    assert isinstance(packed, bytes)
    _drop_and_restore(
        database,
        "trg_file_event_stored_payload",
        [
            (
                "INSERT INTO file_transaction_events (operation_id, event_index, transaction_kind, "
                "event_type, payload_compressed, occurred_at) VALUES (?, 1, 'file_apply', "
                "'INTENT_RECORDED', ?, ?)",
                ("c" * 32, packed, _AT),
            )
        ],
    )

    command.upgrade(_config(database), REVISION)

    manifest = json.loads(str(payload["manifest_document"]))
    (row,) = _journal_rows(database, _FILE)
    assert row[6] is None and bytes(row[7]) == packed
    assert row[-3:] == (manifest["decision_id"], 1, "a" * 64)


@pytest.mark.migration_round_trip
def test_a_column_that_disagrees_with_its_payload_aborts_and_changes_nothing(
    tmp_path: Path,
) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    engine = _engine(database)
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    engine.dispose()
    document = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    _drop_and_restore(
        database,
        "trg_file_event_stored_payload",
        [
            (
                "INSERT INTO file_transaction_events (operation_id, event_index, transaction_kind, "
                "event_type, payload_document, manifest_decision_id, occurred_at) VALUES "
                "(?, 1, 'file_apply', 'INTENT_RECORDED', ?, 'another decision', ?)",
                ("d" * 32, document, _AT),
            )
        ],
    )
    schema = _schema(database)
    rows = _journal_rows(database, _FILE)

    # Alembic loads the revision as its own module, so the error class is matched by name.
    with pytest.raises(Exception, match="disagrees with its payload") as refused:
        command.upgrade(config, REVISION)
    assert type(refused.value).__name__ == "JournalLookupColumnsError"

    # One transaction: the triggers it had dropped, the columns, the indexes are all as before.
    assert _schema(database) == schema
    assert _journal_rows(database, _FILE) == rows


@pytest.mark.migration_round_trip
def test_an_unknown_trigger_text_aborts_before_anything_is_written(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    _table, name, older, _newer = MIGRATION.REPLACED[0]
    connection = _connect(database)
    try:
        connection.execute(f'DROP TRIGGER "{name}"')
        connection.execute(older.replace("BEGIN\n", "BEGIN \n", 1))
        connection.commit()
    finally:
        connection.close()
    schema = _schema(database)

    with pytest.raises(Exception, match="does not have the definition") as refused:
        command.upgrade(config, REVISION)
    assert type(refused.value).__name__ == "JournalLookupColumnsError"
    assert _schema(database) == schema


def test_an_event_must_carry_its_payloads_lookup_columns(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    document = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    insert = (
        "INSERT INTO file_transaction_events (operation_id, event_index, transaction_kind, "
        "event_type, payload_document, manifest_decision_id, before_size_bytes, before_sha256, "
        "occurred_at) VALUES (:operation, 1, 'file_apply', 'INTENT_RECORDED', :document, "
        ":decision, :size, :sha, :at)"
    )
    decision = json.loads(str(payload["manifest_document"]))["decision_id"]
    right = {"decision": decision, "size": 1, "sha": "a" * 64}
    wrong = (
        {"decision": None, "size": None, "sha": None},  # a text payload without its columns
        {**right, "decision": None},
        {**right, "decision": "another decision"},
        {**right, "size": 2},
        {**right, "sha": "b" * 64},
    )
    for values in wrong:
        with engine.begin() as connection, pytest.raises(DBAPIError, match="lookup columns"):
            connection.execute(
                text(insert), {"operation": "1" * 32, "document": document, "at": _AT, **values}
            )
    with engine.begin() as connection:
        connection.execute(
            text(insert), {"operation": "1" * 32, "document": document, "at": _AT, **right}
        )
    # The artwork journal: the same rule.
    artwork = _artwork_payload(tmp_path, decision_id=_decision(99))
    _seed_artwork_review(engine, artwork)
    artwork_document = json.dumps(artwork, sort_keys=True, separators=(",", ":"))
    with engine.begin() as connection, pytest.raises(DBAPIError, match="lookup columns"):
        _raw_artwork_intent(
            connection, operation_id="2" * 32, document=artwork_document, columns=False
        )
    with engine.begin() as connection:
        _raw_artwork_intent(
            connection, operation_id="2" * 32, document=artwork_document, columns=True
        )
    engine.dispose()


# Production's statistics of the two journals (the 11.45 GB copy of 2026-11-20): as left by the
# ANALYZE after 0091, when every lookup column was still NULL ("stale"), and after a full ANALYZE
# of the compressed journals ("full"). Planted in a small database, they make SQLite plan its
# queries as it would on production.
_PRODUCTION_STATISTICS = {
    "stale": {
        "ix_file_event_apply_decision_id": (_FILE, "1287527 1001"),
        "ix_file_event_committed_apply_before": (_FILE, "175075 1001 1001"),
        "ix_file_event_operation_sequence": (_FILE, "1290865 8 1"),
        "ix_file_event_type_sequence": (_FILE, "1290865 1001 1"),
        "ix_file_event_occurred_sequence": (_FILE, "1290865 1 1"),
        "ix_file_event_undo_parent": (_FILE, "3338 9 1"),
        "ix_artwork_event_committed_apply_before": (_ARTWORK, "56514 1001 1001"),
        "ix_artwork_event_type_sequence": (_ARTWORK, "398288 334 1"),
        "ix_artwork_event_operation_sequence": (_ARTWORK, "398288 7 1"),
        "uq_artwork_apply_review_decision_id": (_ARTWORK, "56978 1001"),
        "uq_artwork_apply_review_decision": (_ARTWORK, "56978 1"),
    },
    "full": {
        "ix_file_event_apply_decision_id": (_FILE, "1287527 8"),
        "ix_file_event_committed_apply_before": (_FILE, "175075 2 1"),
        "ix_file_event_operation_sequence": (_FILE, "1290865 8 1"),
        "ix_file_event_type_sequence": (_FILE, "1290865 107573 1"),
        "ix_file_event_occurred_sequence": (_FILE, "1290865 1 1"),
        "ix_file_event_undo_parent": (_FILE, "3338 9 1"),
        "ix_artwork_event_committed_apply_before": (_ARTWORK, "56514 2 2"),
        "ix_artwork_event_type_sequence": (_ARTWORK, "398288 30638 1"),
        "ix_artwork_event_operation_sequence": (_ARTWORK, "398288 7 1"),
        "uq_artwork_apply_review_decision_id": (_ARTWORK, "56978 1"),
        "uq_artwork_apply_review_decision": (_ARTWORK, "56978 56978"),
    },
}


def _plant_statistics(database: Path, name: str) -> None:
    connection = _connect(database)
    try:
        connection.execute("ANALYZE")
        for index, (table, stat) in _PRODUCTION_STATISTICS[name].items():
            connection.execute("DELETE FROM sqlite_stat1 WHERE idx = ?", (index,))
            connection.execute(
                "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES (?, ?, ?)", (table, index, stat)
            )
        # sqlite_stat4 exists only where SQLite was built with it (the bundled library).
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat4'").fetchone():
            connection.execute("DELETE FROM sqlite_stat4")
        connection.commit()
    finally:
        connection.close()


def _trigger_query(database: Path, name: str) -> str:
    """The decision trigger's EXISTS, standalone (NEW's columns as parameters)."""

    connection = _connect(database)
    try:
        sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
        ).fetchone()[0]
    finally:
        connection.close()
    exists = sql[sql.index("EXISTS (") + len("EXISTS (") : sql.index(") THEN")]
    for column in ("payload_document", "payload_compressed", "operation_id"):
        exists = exists.replace(f"NEW.{column}", f":{column}")
    return f"SELECT EXISTS ({exists})"


@pytest.mark.parametrize("statistics", sorted(_PRODUCTION_STATISTICS))
def test_the_checks_read_one_index_whatever_the_statistics(tmp_path: Path, statistics: str) -> None:
    database = tmp_path / "inventory.sqlite3"
    create_database(database).dispose()
    _plant_statistics(database, statistics)
    engine = _engine(database)
    factory = create_session_factory(engine)
    statements: list[tuple[str, Any]] = []

    def capture(_conn: Any, _cursor: Any, statement: str, parameters: Any, *_rest: Any) -> None:
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            statements.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture)
    store = FileTransactionEventStore(factory)
    assert store.latest_blocking_apply_for_decision(_decision(1)) is None
    with factory() as session:
        assert ActivityRepository(session).apply_events_of_decisions([_decision(1)]) == {}
        assert WrittenTwinRepository(session).has_events_from_size(4_000_000) is False
        assert WrittenTwinRepository(session).events_from(4_000_000, "a" * 64) == ()
    event.remove(engine, "before_cursor_execute", capture)
    plans: list[str] = []
    with engine.connect() as connection:
        for statement, parameters in statements:
            rows = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters)
            plans.append(" | ".join(str(row[3]) for row in rows.all()))
        for name in (
            "trg_file_apply_single_live_decision",
            "trg_artwork_apply_unique_decision_stored",
        ):
            rows = connection.exec_driver_sql(
                "EXPLAIN QUERY PLAN " + _trigger_query(database, name),
                {"payload_document": "{}", "payload_compressed": None, "operation_id": "0" * 32},
            )
            plans.append(" | ".join(str(row[3]) for row in rows.all()))
    engine.dispose()
    journal_plans = [plan for plan in plans if "transaction_events" in plan or "prior" in plan]
    joined = "\n".join(journal_plans)
    for index in (
        "ix_file_event_apply_decision_id",
        "ix_file_event_committed_apply_before",
        "ix_artwork_event_committed_apply_before",
        "uq_artwork_apply_review_decision_id",
    ):
        assert f"INDEX {index} " in joined, (index, joined)
    for plan in journal_plans:
        assert "SCAN file_transaction_events" not in plan and "SCAN prior" not in plan, plan
        assert "SCAN artwork_transaction_events" not in plan, plan
        assert "AUTOMATIC" not in plan and "type_sequence" not in plan, plan


# ---- the statistics refresh after the revision (db/engine.py, ANALYZE_AFTER) ---------------


def _stat(database: Path, index: str) -> str | None:
    connection = _connect(database)
    try:
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'"
        ).fetchone():
            return None
        row = connection.execute("SELECT stat FROM sqlite_stat1 WHERE idx = ?", (index,)).fetchone()
        return None if row is None else str(row[0])
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_a_start_after_the_revision_refreshes_the_journals_statistics(tmp_path: Path) -> None:
    assert set(MIGRATION.ANALYZE_AFTER) == {_FILE, _ARTWORK}
    database = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(database), PREVIOUS)
    engine = _engine(database)
    _seed_file_journal(engine)
    engine.dispose()
    _plant_statistics(database, "stale")
    connection = _connect(database)
    try:
        connection.execute(
            "INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES (?, ?, '100 100')",
            (_FILE, "ix_file_event_apply_decision"),
        )
        connection.commit()
    finally:
        connection.close()
    assert _stat(database, "ix_file_event_apply_decision_id") == "1287527 1001"
    connection = _connect(database)
    try:
        other, untouched = connection.execute(
            "SELECT idx, stat FROM sqlite_stat1 WHERE tbl = 'review_decisions' AND idx IS NOT NULL "
            "ORDER BY idx LIMIT 1"
        ).fetchone()
        connection.execute("UPDATE sqlite_stat1 SET stat = '99 99' WHERE idx = ?", (other,))
        connection.commit()
    finally:
        connection.close()

    create_database(database).dispose()

    # The journals' indexes were analysed again (a sample of each), the others were left alone,
    # and a dropped index has no statistics left.
    fresh = _stat(database, "ix_file_event_apply_decision_id")
    assert fresh is not None and fresh != "1287527 1001"
    assert _stat(database, "ix_artwork_event_committed_apply_before") != "56514 1001 1001"
    assert _stat(database, "ix_file_event_apply_decision") is None
    assert untouched and _stat(database, other) == "99 99"
    connection = _connect(database)
    try:
        assert connection.execute("PRAGMA analysis_limit").fetchone()[0] == 0
    finally:
        connection.close()


@pytest.mark.migration_round_trip
def test_a_database_without_statistics_gets_none_from_the_start(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    command.upgrade(_config(database), PREVIOUS)
    create_database(database).dispose()
    connection = _connect(database)
    try:
        assert (
            connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'").fetchone()
            is None
        )
    finally:
        connection.close()
    # A new database (no revision stored) gathers none either.
    new = tmp_path / "new.sqlite3"
    create_database(new).dispose()
    assert _stat(new, "ix_file_event_apply_decision_id") is None


def test_the_refresh_reports_a_failure_and_never_raises(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    with engine.connect() as connection:
        connection.exec_driver_sql("ANALYZE")
        connection.commit()
        refused = refresh_statistics(connection, ("file_transaction_events; DROP TABLE x",))
        assert refused["status"] == "failed"
        missing = refresh_statistics(connection, ("no_such_table",))
        assert missing["status"] == "failed"
        done = refresh_statistics(connection, (_FILE,))
        assert done["status"] == "completed"
        assert connection.exec_driver_sql("PRAGMA analysis_limit").scalar_one() == 0
    engine.dispose()
