"""Append-only managed-file transaction event invariants."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from tests.journal_lookups import FILE_LOOKUP_COLUMNS, file_lookup_values

from beatneat.application.mutation_plan import (
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.audio.id3_writer import ManagedID3Values
from beatneat.db.compressed_text import encode
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore

_MUSIC_ROOT = (Path.cwd() / "synthetic-music").resolve()
_BACKUP_ROOT = (Path.cwd() / "synthetic-backups").resolve()


def _valid_payload(
    *,
    decision_id: str = "11111111-1111-4111-8111-111111111111",
    candidate_id: str = "candidate-1",
    date: str | None = None,
) -> dict[str, object]:
    source = SourceIdentity(
        path=_MUSIC_ROOT / "song.mp3",
        size_bytes=1,
        modified_time_ns=1,
        sha256_hex="a" * 64,
    )
    manifest = build_mutation_manifest(
        decision_id=decision_id,
        source=source,
        managed_values=ManagedID3Values(
            title="Title",
            artist="Artist",
            album_artist=None,
            album=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=date,
            genre=None,
        ),
        library_root=_MUSIC_ROOT,
        target_relative_path=PureWindowsPath("song.mp3"),
        backup_root=_BACKUP_ROOT,
    )
    identity = {
        "path": str(source.path),
        "size_bytes": 1,
        "modified_time_ns": 1,
        "sha256_hex": "a" * 64,
    }
    return {
        "manifest_document": serialize_mutation_manifest(manifest),
        "review_candidate_id": candidate_id,
        "apply_authorized": True,
        "source_removal_authorized": manifest.requires_source_removal,
        "source": str(manifest.source.path),
        "target": str(manifest.target_path),
        "backup": str(manifest.backup_path),
        "staged": str(manifest.staging_path),
        "before": identity,
        "after": dict(identity),
    }


def _undo_intent_payload(payload: dict[str, object], operation_id: str) -> dict[str, object]:
    source = Path(str(payload["source"]))
    backup = Path(str(payload["backup"]))
    result = dict(payload)
    result["staged"] = str(source.parent / f".{source.stem}.{operation_id}.undo-stage.mp3")
    result["before"] = payload["after"]
    result.pop("after")
    result["undo_safety"] = str(backup.parent / f"{operation_id}.undo-safety.mp3")
    return result


def test_database_trigger_rejects_direct_illegal_file_event_transitions(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    _seed_review_approval(engine, _valid_payload())
    insert = text(
        f"""
        INSERT INTO file_transaction_events (
            operation_id, event_index, parent_operation_id, transaction_kind,
            event_type, payload_document, occurred_at, {FILE_LOOKUP_COLUMNS}
        ) VALUES (
            :operation_id, :event_index, NULL, 'file_apply',
            :event_type, :payload_document, :occurred_at, {file_lookup_values()}
        )
        """
    )
    values = {
        "operation_id": "1" * 32,
        "event_index": 1,
        "event_type": "PREPARED",
        "payload_document": json.dumps(_valid_payload(), sort_keys=True),
        "occurred_at": "2026-07-29 12:00:00.000000",
    }
    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(insert, values)

    with engine.begin() as connection:
        connection.execute(insert, values | {"event_type": "INTENT_RECORDED"})
    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            insert,
            values
            | {
                "event_index": 2,
                "event_type": "COMMITTED",
            },
        )


@pytest.mark.parametrize("compressed", [False, True])
def test_database_and_repository_reject_lyrics_without_exact_review_authority(
    tmp_path: Path, compressed: bool
) -> None:
    engine = create_database(tmp_path / "lyrics.sqlite3")
    payload = _valid_payload()
    original = deserialize_mutation_manifest(str(payload["manifest_document"]))
    tampered = build_mutation_manifest(
        decision_id=original.decision_id,
        source=original.source,
        managed_values=replace(original.managed_values, lyrics="A synthetic lyric" * 100),
        library_root=original.library_root,
        target_relative_path=original.target_relative_path,
        backup_root=original.backup_path.parent.parent,
    )
    payload.update(
        manifest_document=serialize_mutation_manifest(tampered),
        backup=str(tampered.backup_path),
        staged=str(tampered.staging_path),
    )
    payload.pop("after")
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(create_session_factory(engine))
    with pytest.raises(ValueError, match="exact immutable Review"):
        store.require_apply_authority(payload)

    document = json.dumps(payload, sort_keys=True)
    packed = encode(document, enabled=True) if compressed else None
    if compressed:
        assert isinstance(packed, bytes)
    insert = text(
        """
        INSERT INTO file_transaction_events (
            operation_id, event_index, transaction_kind, event_type, occurred_at,
            payload_document, payload_compressed, manifest_decision_id,
            before_size_bytes, before_sha256
        ) VALUES (
            :operation, 1, 'file_apply', 'INTENT_RECORDED', '2026-11-23 00:00:00.000000',
            :document, :compressed, :decision_id, :size, :sha
        )
        """
    )
    with (
        engine.begin() as connection,
        pytest.raises(IntegrityError, match="lyrics lack exact durable Review authority"),
    ):
        connection.execute(
            insert,
            {
                "operation": "1" * 32,
                "document": None if compressed else document,
                "compressed": packed,
                "decision_id": tampered.decision_id,
                "size": tampered.source.size_bytes,
                "sha": tampered.source.sha256_hex,
            },
        )


@pytest.mark.parametrize(
    ("forged_key", "forged_value"),
    (
        ("backup", "C:/backups/attacker.mp3"),
        ("staged", "C:/music/.attacker.undo-stage.mp3"),
        (
            "after",
            {
                "path": "C:/music/forged.mp3",
                "size_bytes": 1,
                "modified_time_ns": 1,
                "sha256_hex": "a" * 64,
            },
        ),
    ),
)
def test_repository_requires_committed_parent_and_exclusive_undo_claim(
    forged_key: str, forged_value: object, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(create_session_factory(engine))
    apply_id = "a" * 32
    undo_id = "b" * 32

    with pytest.raises(ValueError, match="require a parent"):
        store.append(
            operation_id=undo_id,
            transaction_kind="file_undo",
            event_type="INTENT_RECORDED",
            payload=payload,
        )

    for event_type in (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ):
        store.append(
            operation_id=apply_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
            occurred_at=datetime(2026, 7, 29, 12, tzinfo=UTC),
        )
    undo_payload = _undo_intent_payload(payload, undo_id)
    mismatched_payload = dict(undo_payload)
    mismatched_payload[forged_key] = forged_value
    with pytest.raises(ValueError, match="durable Apply parent"):
        store.append(
            operation_id=undo_id,
            parent_operation_id=apply_id,
            transaction_kind="file_undo",
            event_type="INTENT_RECORDED",
            payload=mismatched_payload,
        )
    store.append(
        operation_id=undo_id,
        parent_operation_id=apply_id,
        transaction_kind="file_undo",
        event_type="INTENT_RECORDED",
        payload=undo_payload,
    )

    with pytest.raises(ValueError, match="active or completed Undo"):
        next_undo_id = "c" * 32
        store.append(
            operation_id=next_undo_id,
            parent_operation_id=apply_id,
            transaction_kind="file_undo",
            event_type="INTENT_RECORDED",
            payload=_undo_intent_payload(payload, next_undo_id),
        )


def test_direct_sql_rejects_reusing_review_decision_for_second_file_apply(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(create_session_factory(engine))
    store.append(
        operation_id="a" * 32,
        transaction_kind="file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                f"""
                INSERT INTO file_transaction_events (
                    operation_id, event_index, parent_operation_id, transaction_kind,
                    event_type, payload_document, occurred_at, {FILE_LOOKUP_COLUMNS}
                ) VALUES (
                    :operation_id, 1, NULL, 'file_apply', 'INTENT_RECORDED',
                    :payload_document, :occurred_at, {file_lookup_values()}
                )
                """
            ),
            {
                "operation_id": "b" * 32,
                "payload_document": json.dumps(payload, sort_keys=True, separators=(",", ":")),
                "occurred_at": "2026-07-29 12:00:00.000000",
            },
        )


@pytest.mark.parametrize(
    ("forged_key", "forged_value"),
    (
        ("backup", "C:/backups/attacker.mp3"),
        ("staged", "C:/music/.attacker.undo-stage.mp3"),
        (
            "after",
            {
                "path": "C:/music/forged.mp3",
                "size_bytes": 1,
                "modified_time_ns": 1,
                "sha256_hex": "a" * 64,
            },
        ),
    ),
)
def test_direct_sql_rejects_file_undo_payload_mismatched_to_parent(
    forged_key: str, forged_value: object, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(create_session_factory(engine))
    parent_id = "a" * 32
    for event_type in (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ):
        store.append(
            operation_id=parent_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
        )
    undo_id = "b" * 32
    mismatched = _undo_intent_payload(payload, undo_id)
    mismatched[forged_key] = forged_value

    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                f"""
                INSERT INTO file_transaction_events (
                    operation_id, event_index, parent_operation_id, transaction_kind,
                    event_type, payload_document, occurred_at, {FILE_LOOKUP_COLUMNS}
                ) VALUES (
                    :operation_id, 1, :parent_operation_id, 'file_undo',
                    'INTENT_RECORDED', :payload_document, :occurred_at, {file_lookup_values()}
                )
                """
            ),
            {
                "operation_id": undo_id,
                "parent_operation_id": parent_id,
                "payload_document": json.dumps(mismatched, sort_keys=True, separators=(",", ":")),
                "occurred_at": "2026-07-29 12:00:00.000000",
            },
        )


@pytest.mark.parametrize("closed_count", [8, 128])
def test_attention_seeks_event_types_and_rejects_an_older_head(
    tmp_path: Path, closed_count: int
) -> None:
    engine = create_database(tmp_path / "attention.sqlite3")
    store = FileTransactionEventStore(create_session_factory(engine))

    def start(number: int) -> tuple[str, dict[str, object]]:
        payload = _valid_payload(decision_id=str(UUID(int=number)))
        _seed_review_approval(engine, payload)
        operation = f"{number:032x}"
        store.append(
            operation_id=operation,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload=payload,
        )
        return operation, payload

    for number in range(1, closed_count + 1):
        operation, payload = start(number)
        store.append(
            operation_id=operation,
            transaction_kind="file_apply",
            event_type="ABORTED",
            payload=payload,
        )
    operation, payload = start(closed_count + 1)
    pending = store.append(
        operation_id=operation,
        transaction_kind="file_apply",
        event_type="RECOVERY_REQUIRED",
        payload=payload,
    )

    with engine.begin() as connection:
        connection.exec_driver_sql("ANALYZE")
    plans: list[str] = []

    def explain(_conn, cursor, statement, parameters, _context, _executemany):
        if "file_transaction_events" in statement and statement.lstrip().startswith("SELECT"):
            plan = cursor.connection.execute("EXPLAIN QUERY PLAN " + statement, parameters)
            plans.extend(row[3] for row in plan)

    event.listen(engine, "before_cursor_execute", explain)
    try:
        assert store.list_attention(limit=1) == (pending,)
    finally:
        event.remove(engine, "before_cursor_execute", explain)

    assert any("COVERING INDEX ix_file_event_type_sequence" in row for row in plans), plans
    assert any("COVERING INDEX ix_file_event_operation_sequence" in row for row in plans), plans
    assert any("SEARCH candidate USING INTEGER PRIMARY KEY" in row for row in plans), plans


def test_file_transaction_requires_projection_checkpoints_before_commit(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    operation_id = "d" * 32
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(create_session_factory(engine))

    for event_type in (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ):
        store.append(
            operation_id=operation_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
        )

    assert [event.event_type for event in store.load_transaction(operation_id)] == [
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]
    assert store.list_attention() == ()


@pytest.mark.parametrize(
    "payload_document",
    (
        "not-json",
        "{}",
        json.dumps(
            {
                **_valid_payload(),
                "before": {
                    "path": "C:/music/song.mp3",
                    "size_bytes": -1,
                    "modified_time_ns": 1,
                    "sha256_hex": "not-a-digest",
                },
            },
            sort_keys=True,
        ),
    ),
    # Stable test ids: the third payload holds this checkout's absolute paths.
    ids=("not-json", "{}", "hostile-before-identity"),
)
def test_database_rejects_hostile_file_payload_shapes(
    payload_document: str, tmp_path: Path
) -> None:
    engine = create_database(tmp_path / "hostile-payload.sqlite3")
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="e" * 32,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=payload_document,
        )


def test_database_rejects_noncanonical_manifest_inside_valid_file_payload(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "hostile-manifest.sqlite3")
    payload = _valid_payload()
    payload["manifest_document"] = "{}"

    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="9" * 32,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(payload, sort_keys=True),
        )


def test_database_rejects_canonical_manifest_without_durable_review_approval(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "missing-review-approval.sqlite3")

    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="8" * 32,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(_valid_payload(), sort_keys=True),
        )


def test_database_rejects_file_apply_with_date_outside_durable_review_authority(
    tmp_path: Path,
) -> None:
    payload = _valid_payload(date="1974-09-13")
    engine = create_database(tmp_path / "date-authority.sqlite3")
    _seed_review_approval(engine, payload, proposed_date="1975")

    with (
        engine.begin() as connection,
        pytest.raises(IntegrityError, match="album date lacks durable Review authority"),
    ):
        _raw_insert(
            connection,
            operation_id="7" * 32,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(payload, sort_keys=True),
        )


def test_database_rejects_raw_identity_changes_and_exclusive_undo_bypass(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "hostile-events.sqlite3")
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(create_session_factory(engine))
    apply_id = "a" * 32
    for event_type in (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ):
        store.append(
            operation_id=apply_id,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
        )

    changed = dict(payload)
    changed["source"] = "C:/attacker/replaced.mp3"
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="f" * 32,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(changed, sort_keys=True),
            parent_operation_id=apply_id,
        )

    undo_id = "b" * 32
    with engine.begin() as connection:
        _raw_insert(
            connection,
            operation_id=undo_id,
            event_index=1,
            transaction_kind="file_undo",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(_undo_intent_payload(payload, undo_id), sort_keys=True),
            parent_operation_id=apply_id,
        )
    with engine.begin() as connection, pytest.raises(IntegrityError):
        second_undo_id = "c" * 32
        _raw_insert(
            connection,
            operation_id=second_undo_id,
            event_index=1,
            transaction_kind="file_undo",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(
                _undo_intent_payload(payload, second_undo_id), sort_keys=True
            ),
            parent_operation_id=apply_id,
        )

    operation_id = "d" * 32
    second_payload = _valid_payload(
        decision_id="33333333-3333-4333-8333-333333333333",
        candidate_id="candidate-2",
    )
    _seed_review_approval(engine, second_payload)
    with engine.begin() as connection:
        _raw_insert(
            connection,
            operation_id=operation_id,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(second_payload, sort_keys=True),
        )
    changed_second = dict(second_payload)
    changed_second["source"] = "C:/attacker/replaced.mp3"
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id=operation_id,
            event_index=2,
            transaction_kind="file_apply",
            event_type="PREPARED",
            payload_document=json.dumps(changed_second, sort_keys=True),
        )


def test_database_requires_immutable_exact_execution_snapshot_for_raw_sql(
    tmp_path: Path,
) -> None:
    payload = _valid_payload()
    manifest = json.loads(str(payload["manifest_document"]))
    engine = create_database(tmp_path / "missing-snapshot.sqlite3")
    _seed_review_approval(engine, payload, bind_snapshot=False)
    with engine.begin() as connection, pytest.raises(IntegrityError):
        _raw_insert(
            connection,
            operation_id="9" * 32,
            event_index=1,
            transaction_kind="file_apply",
            event_type="INTENT_RECORDED",
            payload_document=json.dumps(payload, sort_keys=True),
        )
    with engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(
            text(
                """
                INSERT INTO review_execution_snapshots (
                    decision_id, manifest_id, candidate_id, source_path,
                    manifest_document, apply_authorized,
                    source_removal_authorized, created_at
                ) VALUES (
                    :decision_id, :manifest_id, :candidate_id, :source_path,
                    :manifest_document, 1, :source_removal_authorized,
                    '2026-07-31 12:00:00.000000'
                )
                """
            ),
            {
                "decision_id": manifest["decision_id"],
                "manifest_id": manifest["manifest_id"],
                "candidate_id": payload["review_candidate_id"],
                "source_path": payload["source"],
                "manifest_document": json.dumps(manifest, indent=2),
                "source_removal_authorized": payload["source_removal_authorized"],
            },
        )

    immutable_engine = create_database(tmp_path / "immutable-snapshot.sqlite3")
    _seed_review_approval(immutable_engine, payload)
    with immutable_engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(text("UPDATE review_execution_snapshots SET candidate_id = 'changed'"))
    with immutable_engine.begin() as connection, pytest.raises(IntegrityError):
        connection.execute(text("DELETE FROM review_execution_snapshots"))


def _raw_insert(
    connection,  # type: ignore[no-untyped-def]
    *,
    operation_id: str,
    event_index: int,
    transaction_kind: str,
    event_type: str,
    payload_document: str,
    parent_operation_id: str | None = None,
) -> None:
    connection.execute(
        text(
            f"""
            INSERT INTO file_transaction_events (
                operation_id, event_index, parent_operation_id, transaction_kind,
                event_type, payload_document, occurred_at, {FILE_LOOKUP_COLUMNS}
            ) VALUES (
                :operation_id, :event_index, :parent_operation_id, :transaction_kind,
                :event_type, :payload_document, :occurred_at, {file_lookup_values()}
            )
            """
        ),
        {
            "operation_id": operation_id,
            "event_index": event_index,
            "parent_operation_id": parent_operation_id,
            "transaction_kind": transaction_kind,
            "event_type": event_type,
            "payload_document": payload_document,
            "occurred_at": "2026-07-31 12:00:00.000000",
        },
    )


def _seed_review_approval(
    engine,  # type: ignore[no-untyped-def]
    payload: dict[str, object],
    *,
    bind_snapshot: bool = True,
    proposed_date: str | None = None,
) -> None:
    manifest = json.loads(str(payload["manifest_document"]))
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO review_decisions (
                    id, batch_id, inventory_record_id, candidate_id, path, decision, reason,
                    provider, provider_recording_id, provider_release_id, proposed_title,
                    proposed_artist, proposed_album, proposed_date, confidence_score, decided_at
                ) VALUES (
                    :id, :batch_id, 1, :candidate_id, :path, 'approved', NULL,
                    'synthetic', NULL, NULL, :title, :artist, :album, :date, 0.99,
                    '2026-07-31 12:00:00.000000'
                )
                """
            ),
            {
                "id": manifest["decision_id"],
                "batch_id": "22222222-2222-4222-8222-222222222222",
                "candidate_id": payload["review_candidate_id"],
                "path": payload["source"],
                "title": manifest["managed_values"]["title"],
                "artist": manifest["managed_values"]["artist"],
                "album": manifest["managed_values"]["album"],
                "date": (
                    manifest["managed_values"]["date"] if proposed_date is None else proposed_date
                ),
            },
        )
        if not bind_snapshot:
            return
        connection.execute(
            text(
                """
                INSERT INTO review_execution_snapshots (
                    decision_id, manifest_id, candidate_id, source_path,
                    manifest_document, apply_authorized,
                    source_removal_authorized, created_at
                ) VALUES (
                    :decision_id, :manifest_id, :candidate_id, :source_path,
                    :manifest_document, 1, :source_removal_authorized,
                    '2026-07-31 12:00:00.000000'
                )
                """
            ),
            {
                "decision_id": manifest["decision_id"],
                "manifest_id": manifest["manifest_id"],
                "candidate_id": payload["review_candidate_id"],
                "source_path": payload["source"],
                "manifest_document": payload["manifest_document"],
                "source_removal_authorized": payload["source_removal_authorized"],
            },
        )
