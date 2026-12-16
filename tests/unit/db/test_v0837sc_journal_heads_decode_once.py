"""0.8.37 (part SC): Home's and Activity's file journal heads decode each payload once.

A journal payload is compressed (0.8.31) and every reference to it in a statement inflated it
again (``mp3_cleaner_document``): seven times a head for Activity's written values. The newest
heads are now taken with their payload in a materialized step and read from that, with the same
expressions; the heads are the ones the 0.8.36 statement (copied below) gives.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import case, create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from beatneat.db import compressed_text
from beatneat.db.home_overview_repository import (
    HomeOverviewRepository,
    JournalHead,
    _required_time,
    _text,
)
from beatneat.db.models import FileTransactionEventModel


@pytest.fixture
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    calls: list[int] = []
    real = compressed_text.sql_document

    def counted(value: object) -> object:
        calls.append(1)
        return real(value)

    monkeypatch.setattr(compressed_text, "sql_document", counted)
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE file_transaction_events (sequence INTEGER PRIMARY KEY "
                "AUTOINCREMENT, operation_id VARCHAR(32) NOT NULL, event_index INTEGER NOT NULL, "
                "parent_operation_id VARCHAR(32), transaction_kind VARCHAR(20) NOT NULL, "
                "event_type VARCHAR(32) NOT NULL, payload_document TEXT, payload_compressed "
                "BLOB, manifest_decision_id VARCHAR(200), before_size_bytes INTEGER, "
                "before_sha256 VARCHAR(64), occurred_at DATETIME NOT NULL)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX ix_file_event_type_sequence ON file_transaction_events "
                "(event_type, sequence)"
            )
        )
        for index in range(40):
            manifest: object = json.dumps(
                {
                    "decision_id": f"decision-{index}",
                    "managed_values": {
                        "title": f"Title {index}" if index % 5 else None,
                        "artist": "Artist",
                        "album": 1999 if index % 7 == 0 else f"Album {index % 3}",
                    },
                }
            )
            if index % 9 == 0:
                manifest = "{not json"
            payload = json.dumps(
                {
                    "source": f"M:\\Music\\Artist\\Album\\{index:02d} Title.mp3",
                    "target": f"M:\\Music\\Artist\\Album\\{index:02d} Title.mp3",
                    "manifest_document": manifest,
                    "padding": "x" * 900,
                }
            )
            packed = compressed_text.encode(payload) if index % 4 else None
            event = "RECOVERED_COMMITTED" if index % 11 == 0 else "COMMITTED"
            if index % 13 == 0:
                event = "PREPARED"
            connection.execute(
                text(
                    "INSERT INTO file_transaction_events (operation_id, event_index, "
                    "transaction_kind, event_type, payload_document, payload_compressed, "
                    "occurred_at) VALUES (:operation, 1, :kind, :event, :text, :packed, :at)"
                ),
                {
                    "operation": f"{index:032x}",
                    "kind": "file_undo" if index % 10 == 3 else "file_apply",
                    "event": event,
                    "text": payload if packed is None else None,
                    "packed": packed,
                    "at": f"2026-11-22 12:{index:02d}:00.000000",
                },
            )
    made = sessionmaker(bind=engine)
    made.calls = calls  # type: ignore[attr-defined]
    return made


def _heads_0836(session: Any, limit: int) -> list[JournalHead]:
    """The 0.8.36 statement: every field read from the payload expression itself."""

    model = FileTransactionEventModel
    manifest = func.json_extract(model.payload_document, "$.manifest_document")
    valid = func.json_valid(manifest)
    written = [
        valid,
        *(
            case((valid == 1, func.json_extract(manifest, path)), else_=None)
            for path in (
                "$.decision_id",
                "$.managed_values.title",
                "$.managed_values.artist",
                "$.managed_values.album",
            )
        ),
    ]
    rows: list[Any] = []
    for event_type in ("COMMITTED", "RECOVERED_COMMITTED"):
        rows.extend(
            session.execute(
                select(
                    model.sequence,
                    model.operation_id,
                    model.parent_operation_id,
                    model.transaction_kind,
                    model.occurred_at,
                    func.json_extract(model.payload_document, "$.source"),
                    func.json_extract(model.payload_document, "$.target"),
                    *written,
                )
                .where(model.event_type == event_type)
                .order_by(model.sequence.desc())
                .limit(limit)
            )
        )
    rows.sort(key=lambda row: int(row[0]), reverse=True)
    return [
        JournalHead(
            journal="file",
            sequence=int(row[0]),
            operation_id=str(row[1]),
            parent_operation_id=_text(row[2]),
            transaction_kind=str(row[3]),
            occurred_at=_required_time(row[4]),
            source=_text(row[5]),
            target=_text(row[6]),
            written=(
                (_text(row[8]), _text(row[9]), _text(row[10]), _text(row[11]))
                if row[7] == 1
                else None
            ),
        )
        for row in rows[:limit]
    ]


@pytest.mark.parametrize("limit", [1000, 7])
def test_each_head_is_decoded_once_and_reads_as_before(factory: Any, limit: int) -> None:
    with factory() as session:
        expected = _heads_0836(session, limit)
        factory.calls.clear()
        found = HomeOverviewRepository(session)._file_heads(limit, written_values=True)
    assert found == expected
    assert len(found) == min(limit, 36)
    assert any(head.written is None for head in found) or limit == 7
    # One inflation per compressed event taken (the newest ``limit`` of each event type); 0.8.36
    # inflated each such payload seven times (source, target, the manifest five times).
    with factory() as session:
        taken = sum(
            int(
                session.execute(
                    text(
                        "SELECT count(*) FROM (SELECT payload_compressed FROM "
                        "file_transaction_events WHERE event_type = :event "
                        "ORDER BY sequence DESC LIMIT :limit) WHERE payload_compressed IS NOT NULL"
                    ),
                    {"event": event, "limit": limit},
                ).scalar_one()
            )
            for event in ("COMMITTED", "RECOVERED_COMMITTED")
        )
    assert taken > 3
    assert len(factory.calls) == taken
