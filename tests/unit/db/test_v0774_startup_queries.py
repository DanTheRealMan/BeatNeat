"""0.7.74: the startup queries return exactly what the 0.7.73 queries returned, cheaper.

The desktop's start read every transaction event whole to find the restart-safe Undo, scanned
correlated maxima for recovery attention, sorted whole bulk rows for the Activity drawer, read
every provider-cache payload into Python for two numbers and paged the whole Review queue with
OFFSET. Each test here runs the old form beside the new one on the same synthetic journal.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from beatneat.db.bulk_file_transaction_repository import (
    _TERMINAL,
    BulkFileTransactionEventStore,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import BulkFileTransactionEventModel, ProviderCacheEntryModel
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.undo_eligibility import latest_undoable_sequence

_FILE_FAILED_UNDO = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})


def _row(
    sequence: int, operation: str, kind: str, event: str, parent: str | None = None
) -> tuple[int, str, str | None, str, str]:
    return (sequence, operation, parent, kind, event)


def _old_rule(
    rows: list[tuple[int, str, str | None, str, str]], failed: frozenset[str]
) -> int | None:
    """The 0.7.73 stores' loop, verbatim in substance."""

    latest = {row[1]: row for row in sorted(rows)}
    consumed = {
        row[2]
        for row in latest.values()
        if row[3] == "file_undo" and row[2] is not None and row[4] not in failed
    }
    eligible = [
        row
        for row in latest.values()
        if row[3] == "file_apply"
        and row[4] in {"COMMITTED", "RECOVERED_COMMITTED"}
        and row[1] not in consumed
    ]
    return max(eligible, key=lambda row: row[0])[0] if eligible else None


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([], None),
        ([_row(1, "a", "file_apply", "INTENT_RECORDED")], None),
        (
            [
                _row(1, "a", "file_apply", "INTENT_RECORDED"),
                _row(2, "a", "file_apply", "COMMITTED"),
            ],
            2,
        ),
        # The newest committed Apply wins.
        (
            [
                _row(1, "a", "file_apply", "COMMITTED"),
                _row(2, "b", "file_apply", "RECOVERED_COMMITTED"),
            ],
            2,
        ),
        # A live Undo consumes its Apply: the older one is undoable again.
        (
            [
                _row(1, "a", "file_apply", "COMMITTED"),
                _row(2, "b", "file_apply", "COMMITTED"),
                _row(3, "u", "file_undo", "INTENT_RECORDED", "b"),
            ],
            1,
        ),
        # An Undo that failed never consumed it.
        (
            [
                _row(1, "a", "file_apply", "COMMITTED"),
                _row(2, "b", "file_apply", "COMMITTED"),
                _row(3, "u", "file_undo", "INTENT_RECORDED", "b"),
                _row(4, "u", "file_undo", "ROLLED_BACK", "b"),
            ],
            2,
        ),
        # Each operation's latest event decides: an Apply later marked recovery-required.
        (
            [
                _row(1, "a", "file_apply", "COMMITTED"),
                _row(2, "b", "file_apply", "COMMITTED"),
                _row(3, "b", "file_apply", "RECOVERY_REQUIRED"),
            ],
            1,
        ),
    ],
)
def test_undo_eligibility_rule_matches_the_old_loop(
    rows: list[tuple[int, str, str | None, str, str]], expected: int | None
) -> None:
    new = latest_undoable_sequence(
        rows, apply_kind="file_apply", undo_kind="file_undo", failed_undo_events=_FILE_FAILED_UNDO
    )
    assert new == expected == _old_rule(rows, _FILE_FAILED_UNDO)


def test_undo_eligibility_rule_matches_the_old_loop_on_a_mixed_journal() -> None:
    rows: list[tuple[int, str, str | None, str, str]] = []
    sequence = 0
    for index in range(60):
        operation = f"apply-{index}"
        for event in ("INTENT_RECORDED", "PREPARED", "COMMITTED" if index % 3 else "ABORTED"):
            sequence += 1
            rows.append(_row(sequence, operation, "file_apply", event))
        if index % 4 == 0:
            sequence += 1
            undo = f"undo-{index}"
            rows.append(_row(sequence, undo, "file_undo", "INTENT_RECORDED", operation))
            if index % 8 == 0:
                sequence += 1
                rows.append(_row(sequence, undo, "file_undo", "RECOVERED_NOT_PROMOTED", operation))
    assert latest_undoable_sequence(
        rows, apply_kind="file_apply", undo_kind="file_undo", failed_undo_events=_FILE_FAILED_UNDO
    ) == _old_rule(rows, _FILE_FAILED_UNDO)


# --- the bulk store, end to end on a real journal ----------------------------------------------


def _payload() -> dict[str, object]:
    return {
        "plan_id": "a" * 64,
        "manifest_ids": ["b" * 64, "c" * 64],
        "member_operation_ids": ["1" * 32, "2" * 32],
        "member_count": 2,
    }


def _committed_batch(
    store: BulkFileTransactionEventStore, operation_id: str, *, at: datetime
) -> None:
    payload = _payload()
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
        occurred_at=at,
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="MEMBER_COMMITTED",
        payload={**payload, "member_index": 0, "member_operation_id": "1" * 32},
        occurred_at=at + timedelta(seconds=1),
    )
    store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="COMMITTED",
        payload=payload,
        occurred_at=at + timedelta(seconds=2),
    )


@pytest.fixture
def bulk_journal(tmp_path: Path) -> tuple[BulkFileTransactionEventStore, object]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = BulkFileTransactionEventStore(factory)
    start = datetime(2026, 10, 1, tzinfo=UTC)
    # Out-of-order times, an interrupted batch and member counts that sort differently.
    for index, hours in enumerate((5, 1, 9, 3)):
        _committed_batch(store, f"{index + 3:x}" * 32, at=start + timedelta(hours=hours))
    store.append(
        operation_id="9" * 32,
        transaction_kind="bulk_file_apply",
        event_type="INTENT_RECORDED",
        payload={
            "plan_id": "d" * 64,
            "manifest_ids": ["b" * 64, "c" * 64, "e" * 64],
            "member_operation_ids": ["1" * 32, "2" * 32, "3" * 32],
            "member_count": 3,
        },
        occurred_at=start + timedelta(hours=2),
    )
    return store, factory


def _old_bulk_latest(factory: object) -> str | None:
    model = BulkFileTransactionEventModel
    with factory() as session:  # type: ignore[operator]
        models = tuple(session.scalars(select(model).order_by(model.sequence.asc())))
    latest = {row.operation_id: row for row in models}
    consumed = {
        row.parent_operation_id
        for row in latest.values()
        if row.transaction_kind == "bulk_file_undo"
        and row.parent_operation_id is not None
        and row.event_type not in {"ROLLED_BACK", "RECOVERED_ROLLED_BACK"}
    }
    eligible = [
        row
        for row in latest.values()
        if row.transaction_kind == "bulk_file_apply"
        and row.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
        and row.operation_id not in consumed
    ]
    return max(eligible, key=lambda row: row.sequence).operation_id if eligible else None


def test_bulk_latest_undoable_apply_matches_the_old_full_load(
    bulk_journal: tuple[BulkFileTransactionEventStore, object],
) -> None:
    store, factory = bulk_journal
    latest = store.latest_undoable_apply()
    assert latest is not None
    assert latest.operation_id == _old_bulk_latest(factory) == "6" * 32
    assert latest.event_type == "COMMITTED"
    assert latest.payload == _payload()


def test_bulk_attention_matches_the_old_correlated_query(
    bulk_journal: tuple[BulkFileTransactionEventStore, object],
) -> None:
    store, factory = bulk_journal
    model = BulkFileTransactionEventModel
    prior = aliased(model)
    latest_sequence = (
        select(func.max(prior.sequence))
        .where(prior.operation_id == model.operation_id)
        .correlate(model)
        .scalar_subquery()
    )
    with factory() as session:  # type: ignore[operator]
        old = tuple(
            session.scalars(
                select(model.operation_id)
                .where(
                    model.sequence == latest_sequence,
                    (model.event_type == "RECOVERY_REQUIRED") | (~model.event_type.in_(_TERMINAL)),
                )
                .order_by(model.sequence.desc())
            )
        )
    assert tuple(event.operation_id for event in store.list_attention()) == old == ("9" * 32,)


@pytest.mark.parametrize("descending", [True, False])
@pytest.mark.parametrize("sort_column", range(6))
def test_bulk_recent_events_keep_the_old_order_for_every_column(
    bulk_journal: tuple[BulkFileTransactionEventStore, object],
    sort_column: int,
    descending: bool,
) -> None:
    store, factory = bulk_journal
    model = BulkFileTransactionEventModel
    expressions = (
        model.event_type,
        model.occurred_at,
        model.transaction_kind,
        func.json_extract(model.payload_document, "$.member_count"),
        model.operation_id,
        model.parent_operation_id,
    )
    primary = expressions[sort_column]
    with factory() as session:  # type: ignore[operator]
        old = [
            (row.operation_id, row.event_index)
            for row in session.scalars(
                select(model)
                .order_by(primary.desc() if descending else primary.asc(), model.sequence.desc())
                .limit(7)
            )
        ]
    new = store.list_recent(limit=7, sort_column=sort_column, descending=descending)
    assert [(event.operation_id, event.event_index) for event in new] == old
    assert all(isinstance(event.payload, dict) for event in new)


# --- the provider-cache summary ------------------------------------------------------------------


@pytest.mark.default_compression_threshold
def test_cache_summary_counts_the_same_utf8_bytes_in_sql(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime.now(UTC)
    payloads = (
        {"title": "plain"},
        {"title": "Beyoncé — Déjà Vu", "artist": "Sigur Rós"},
        {"emoji": "🎵🎶", "cjk": "東京事変"},
    )
    with factory() as session:
        repository = ProviderCacheRepository(session)
        assert (repository.summary().record_count, repository.summary().byte_count) == (0, 0)
        for index, payload in enumerate(payloads):
            repository.upsert(
                provider="provider-é",
                key=f"key-{index}-ü",
                payload=payload,
                retrieved_at=now,
            )
        session.commit()
    with factory() as session:
        rows = session.execute(
            select(
                ProviderCacheEntryModel.provider,
                ProviderCacheEntryModel.cache_key,
                ProviderCacheEntryModel.payload,
            )
        ).all()
        expected = sum(
            len(provider.encode("utf-8")) + len(key.encode("utf-8")) + len(payload.encode("utf-8"))
            for provider, key, payload in rows
        )
        summary = ProviderCacheRepository(session).summary()
    assert summary.record_count == len(payloads)
    assert summary.byte_count == expected
    assert expected > sum(len(json.dumps(payload)) for payload in payloads)  # non-ASCII counted


# --- the whole Review queue in one query ----------------------------------------------------------


def test_full_review_queue_is_the_paged_queue_in_one_query(tmp_path: Path) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0774-queue")
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with factory() as session:
        repository = IdentificationReviewRepository(session)
        paged: list[object] = []
        offset = 0
        while True:
            page = repository.list_queue(limit=1, offset=offset)
            paged.extend(page)
            if len(page) < 1:
                break
            offset += len(page)
        full = repository.list_full_queue()
        undecided = repository.list_full_queue(undecided_only=True)
    assert full
    assert [item.path for item in full] == [item.path for item in paged]  # type: ignore[attr-defined]
    assert full == paged
    assert {item.path for item in undecided} <= {item.path for item in full}
