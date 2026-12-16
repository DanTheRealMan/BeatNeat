"""The conversion run of 0.8.x part Z on a real-schema database (synthetic rows).

Rows written while ``database_compression`` was off stay plain text; the run converts them in
verified chunks; every reader returns the same text afterwards; a stopped run resumes; a
repeated run converts nothing; a verification failure writes nothing; a converted journal still
serves Undo, and a converted fingerprint is stored once.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from tests.integration.test_file_transaction_events import (
    _seed_review_approval,
    _undo_intent_payload,
    _valid_payload,
)

from beatneat.application import database_compression as conversion
from beatneat.application.database_compression import (
    DatabaseCompressionError,
    DatabaseCompressionService,
)
from beatneat.db import compressed_text
from beatneat.db.compressed_text import inventory_fingerprint_sql, journal_document_sql
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import (
    FileTransactionEventModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderCacheEntryModel,
    ProviderResultModel,
)

_AT = datetime(2026, 11, 19, 12, tzinfo=UTC)
_APPLY = "a" * 32
_UNDO = "b" * 32
_FINGERPRINT = "AQAAE" + "Zk3s-Jm9_xQ" * 300
_STEPS = (
    "INTENT_RECORDED",
    "PREPARED",
    "PROMOTION_INTENT",
    "FILESYSTEM_COMMITTED",
    "PROJECTION_INTENT",
    "PROJECTION_UPDATED",
    "COMMITTED",
)


@pytest.fixture(autouse=True)
def _compression_on() -> Iterator[None]:
    compressed_text.set_compression_enabled(True)
    yield
    compressed_text.set_compression_enabled(True)


def _payloads() -> list[str]:
    """Provider payloads around the threshold, Unicode, empty-ish and large."""

    def padded(size: int) -> str:
        base = json.dumps({"title": "Song", "notes": ""}, separators=(",", ":"))
        return base[:-2] + "x" * (size - len(base)) + '"}'

    return [
        "{}",
        padded(compressed_text.THRESHOLD_BYTES),
        padded(compressed_text.THRESHOLD_BYTES + 1),
        json.dumps({"title": "Ça plane pour moi ✓ 日本語 🎵", "tracks": list(range(400))}),
        json.dumps(
            {"releases": [{"release_id": str(index), "x": "y" * 40} for index in range(5000)]}
        ),
    ]


def _seed(factory: SessionFactory, engine: Any) -> dict[str, Any]:
    """Rows of every compressed table, written while compression is off."""

    compressed_text.set_compression_enabled(False)
    payload = _valid_payload()
    _seed_review_approval(engine, payload)
    store = FileTransactionEventStore(factory)
    for event_type in _STEPS:
        store.append(
            operation_id=_APPLY,
            transaction_kind="file_apply",
            event_type=event_type,  # type: ignore[arg-type]
            payload=payload,
            occurred_at=_AT,
        )
    with factory.begin() as session:
        record = InventoryRecordModel(
            path="D:\\Music\\Your Artist - Song A.mp3",
            normalized_path="d:\\music\\your artist - song a.mp3",
            filename="Your Artist - Song A.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
            discovered_at=_AT,
        )
        session.add(record)
        session.flush()
        record_id = record.id
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=record_id,
            fingerprint_payload=_FINGERPRINT,
            duration_seconds=181.5,
            generated_at=_AT,
        )
        fingerprint_id = session.get(InventoryRecordModel, record_id).current_fingerprint_id  # type: ignore[union-attr]
        run = IdentificationRunModel(
            id=str(uuid.uuid4()),
            inventory_record_id=record_id,
            fingerprint_id=fingerprint_id,
            source_size_bytes=10,
            source_modified_time_ns=20,
            resolver_version="test",
            scoring_policy_version="test",
            status="completed",
            created_at=_AT,
        )
        session.add(run)
        session.flush()
        for index, document in enumerate(_payloads() * 30):
            session.add(
                ProviderResultModel(
                    id=str(uuid.uuid4()),
                    identification_run_id=run.id,
                    provider="musicbrainz",
                    result_kind="recording",
                    external_id=f"recording-{index}",
                    payload=document,
                    retrieved_at=_AT,
                )
            )
            session.add(
                ProviderCacheEntryModel(
                    provider="musicbrainz",
                    cache_key=f"key-{index}",
                    payload=document,
                    retrieved_at=_AT,
                )
            )
    return {"payload": payload, "record_id": record_id}


def _everything(factory: SessionFactory) -> dict[str, Any]:
    """Every value as the application reads it: the ORM and raw SQL with the read helpers."""

    with factory() as session:
        return {
            "events_orm": [
                model.payload_document
                for model in session.scalars(
                    select(FileTransactionEventModel).order_by(FileTransactionEventModel.sequence)
                )
            ],
            "events_sql": [
                row[0]
                for row in session.execute(
                    text(
                        f"SELECT {journal_document_sql()} FROM file_transaction_events "
                        "ORDER BY sequence"
                    )
                )
            ],
            "events_json": [
                row[0]
                for row in session.execute(
                    text(
                        f"SELECT json_extract({journal_document_sql()}, '$.source') "
                        "FROM file_transaction_events ORDER BY sequence"
                    )
                )
            ],
            "results": [
                (model.external_id, model.payload)
                for model in session.scalars(
                    select(ProviderResultModel).order_by(ProviderResultModel.external_id)
                )
            ],
            "cache": [
                (model.cache_key, model.payload)
                for model in session.scalars(
                    select(ProviderCacheEntryModel).order_by(ProviderCacheEntryModel.cache_key)
                )
            ],
            "fingerprint_orm": [
                model.fingerprint for model in session.scalars(select(InventoryRecordModel))
            ],
            "fingerprint_sql": [
                row[0]
                for row in session.execute(
                    text(f"SELECT {inventory_fingerprint_sql()} FROM inventory_records")
                )
            ],
            "snapshots": [
                row[0]
                for row in session.execute(
                    text(
                        "SELECT mp3_cleaner_document(manifest_document) "
                        "FROM review_execution_snapshots"
                    )
                )
            ],
        }


@pytest.fixture
def database(tmp_path: Path) -> tuple[Any, SessionFactory]:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return engine, create_session_factory(engine)


@pytest.mark.default_compression_threshold
def test_the_run_converts_every_table_and_every_value_reads_back_the_same(
    database: tuple[Any, SessionFactory],
) -> None:
    engine, factory = database
    seeded = _seed(factory, engine)
    before = _everything(factory)
    compressed_text.set_compression_enabled(True)
    service = DatabaseCompressionService(factory, database_path=None)

    preview = service.preview(seed=3, sample_rows=200).document()
    by_table = {entry["table"] + "." + entry["column"]: entry for entry in preview["tables"]}
    assert by_table["provider_results.payload"]["convertible_share"] > 0
    assert preview["expected_saving_bytes"] > 0
    assert preview["database_compression"] == "on"

    result = service.execute(chunk_rows=50).document()

    assert result["status"] == "completed" and result["bytes_saved"] > 0
    converted = {entry["table"]: entry["rows_converted"] for entry in result["tables"]}
    assert converted["file_transaction_events"] == len(_STEPS)
    assert converted["provider_results"] == 3 * 30  # the three values over the threshold
    assert converted["review_execution_snapshots"] == 1
    assert _everything(factory) == before
    with factory() as session:
        stored = session.execute(
            text(
                "SELECT count(*) FROM file_transaction_events WHERE payload_document IS NULL "
                "AND payload_compressed IS NOT NULL"
            )
        ).scalar_one()
        shared = session.execute(
            text("SELECT fingerprint IS NULL, fingerprint_shared FROM inventory_records")
        ).one()
        lookups = session.execute(
            text(
                "SELECT manifest_decision_id, before_size_bytes, before_sha256 "
                "FROM file_transaction_events WHERE event_type = 'COMMITTED'"
            )
        ).one()
    assert stored == len(_STEPS)
    assert tuple(shared) == (1, 1)
    manifest = json.loads(str(seeded["payload"]["manifest_document"]))
    assert tuple(lookups) == (manifest["decision_id"], 1, "a" * 64)

    # Idempotent: a second run finds nothing left to convert.
    again = service.execute(chunk_rows=50).document()
    assert again["rows_converted"] == 0
    assert _everything(factory) == before

    # A converted Apply still serves its Undo (the guard reads the compressed parent).
    FileTransactionEventStore(factory).append(
        operation_id=_UNDO,
        parent_operation_id=_APPLY,
        transaction_kind="file_undo",
        event_type="INTENT_RECORDED",
        payload=_undo_intent_payload(seeded["payload"], _UNDO),
    )


@pytest.mark.default_compression_threshold
def test_a_stopped_run_resumes_where_the_rows_are_still_plain(
    database: tuple[Any, SessionFactory],
) -> None:
    engine, factory = database
    _seed(factory, engine)
    before = _everything(factory)
    compressed_text.set_compression_enabled(True)
    service = DatabaseCompressionService(factory, database_path=None)
    asked = {"count": 0}

    def stop_after_two_chunks() -> bool:
        asked["count"] += 1
        return asked["count"] > 4

    stopped = service.execute(chunk_rows=50, is_cancelled=stop_after_two_chunks).document()
    assert stopped["cancelled"] is True and stopped["status"] == "stopped"
    assert _everything(factory) == before
    resumed = service.execute(chunk_rows=50).document()
    assert resumed["status"] == "completed"
    assert stopped["rows_converted"] > 0 and resumed["rows_converted"] > 0
    assert service.execute(chunk_rows=50).document()["rows_converted"] == 0
    assert _everything(factory) == before
    with factory() as session:
        plain = session.execute(
            text(
                "SELECT count(*) FROM provider_results WHERE typeof(payload) = 'text' "
                "AND length(payload) > :threshold"
            ),
            {"threshold": compressed_text.THRESHOLD_BYTES},
        ).scalar_one()
    assert plain == 0


def test_a_verification_failure_writes_nothing(
    database: tuple[Any, SessionFactory], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, factory = database
    _seed(factory, engine)
    compressed_text.set_compression_enabled(True)
    real_encode = compressed_text.encode

    def corrupt(value: str, *, enabled: bool | None = None) -> str | bytes:
        packed = real_encode(value, enabled=enabled)
        if isinstance(packed, bytes):
            return compressed_text.MARKER + __import__("zlib").compress(b"something else")
        return packed

    monkeypatch.setattr(conversion, "encode", corrupt)
    with pytest.raises(DatabaseCompressionError, match="nothing of this chunk"):
        DatabaseCompressionService(factory, database_path=None).execute(tables=["provider_results"])
    with factory() as session:
        blobs = session.execute(
            text("SELECT count(*) FROM provider_results WHERE typeof(payload) = 'blob'")
        ).scalar_one()
    assert blobs == 0


def test_with_compression_off_new_writes_stay_text_and_the_run_refuses(
    database: tuple[Any, SessionFactory],
) -> None:
    engine, factory = database
    _seed(factory, engine)
    with factory() as session:
        blobs = session.execute(
            text(
                "SELECT (SELECT count(*) FROM provider_results WHERE typeof(payload) = 'blob') + "
                "(SELECT count(*) FROM file_transaction_events WHERE payload_compressed IS NOT "
                "NULL) + (SELECT count(*) FROM inventory_records WHERE fingerprint_shared = 1)"
            )
        ).scalar_one()
    assert blobs == 0
    with pytest.raises(DatabaseCompressionError, match="off in Settings"):
        DatabaseCompressionService(factory, database_path=None).execute()


def test_new_writes_with_compression_on_are_stored_compressed_and_once(
    database: tuple[Any, SessionFactory],
) -> None:
    engine, factory = database
    seeded = _seed(factory, engine)
    compressed_text.set_compression_enabled(True)
    with factory.begin() as session:
        session.add(
            ProviderResultModel(
                id=str(uuid.uuid4()),
                identification_run_id=session.scalars(select(IdentificationRunModel.id)).first(),
                provider="musicbrainz",
                result_kind="recording",
                external_id="new",
                payload=_payloads()[3],
                retrieved_at=_AT,
            )
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=seeded["record_id"],
            fingerprint_payload=_FINGERPRINT + "AB",
            duration_seconds=181.5,
            generated_at=_AT,
        )
    with factory() as session:
        stored = session.execute(
            text("SELECT typeof(payload) FROM provider_results WHERE external_id = 'new'")
        ).scalar_one()
        record = session.get(InventoryRecordModel, seeded["record_id"])
        assert record is not None
        assert record.fingerprint == _FINGERPRINT + "AB"
        assert record.fingerprint_stored is None and record.fingerprint_shared
    assert stored == "blob"


@pytest.mark.default_compression_threshold
def test_the_preview_samples_every_row_alike_across_gaps_in_the_keys(
    database: tuple[Any, SessionFactory], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Keys in blocks of four: two removed, then a large row, then a small one. A draw that lands
    # in a gap must not count as the large row after it, or the estimate grows by a third.
    _engine, factory = database
    compressed_text.set_compression_enabled(False)
    with factory.begin() as session:
        for index in range(2000):
            size = 4000 if index % 4 == 2 else 600
            session.add(
                ProviderCacheEntryModel(
                    provider="musicbrainz",
                    cache_key=f"key-{index:05d}",
                    payload='{"x":"' + "y" * (size - 8) + '"}',
                    retrieved_at=_AT,
                )
            )
    with factory.begin() as session:
        session.execute(text("DELETE FROM provider_cache_entries WHERE (rowid - 1) % 4 IN (0, 1)"))
    compressed_text.set_compression_enabled(True)
    monkeypatch.setattr(conversion, "SAMPLE_ROWS_PER_PROBE", 1)

    preview = DatabaseCompressionService(factory, database_path=None).preview(
        tables=["provider_cache_entries"], sample_rows=2000, seed=11
    )

    (estimate,) = preview.estimates
    exact = 500 * 4000 + 500 * 600
    assert estimate.rows == 1000
    assert abs(estimate.stored_bytes / exact - 1) < 0.08
