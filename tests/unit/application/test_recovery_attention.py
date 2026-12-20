from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from beatneat.application.recovery_attention import RecoveryAttentionService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEvent
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEvent
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEvent
from beatneat.db.file_transaction_repository import FileTransactionEvent


class _Store:
    def __init__(self, events: tuple[object, ...]) -> None:
        self.events = events

    def list_attention(self, *, limit: int = 1000) -> tuple[object, ...]:
        return self.events[:limit]

    def load_transaction(self, operation_id: str) -> tuple[object, ...]:
        return tuple(
            event for event in self.events if getattr(event, "operation_id", None) == operation_id
        )

    def list_events(self, operation_id: str) -> tuple[object, ...]:
        # The artwork store's name for one operation's events (read by 0.7.39's roll-forward check).
        return self.load_transaction(operation_id)

    def undo_heads(self, parent_operation_id: str) -> tuple[object, ...]:
        # 0.8.65: the latest event of each Undo of one Apply (the batch settlement reads it).
        latest = {
            event.operation_id: event  # type: ignore[attr-defined]
            for event in self.events
            if getattr(event, "transaction_kind", None) == "file_undo"
            and getattr(event, "parent_operation_id", None) == parent_operation_id
        }
        return tuple(latest.values())


class _MutableStore(_Store):
    def append(self, **kwargs):  # type: ignore[no-untyped-def]
        previous = self.load_transaction(kwargs["operation_id"])[-1]
        event_class = type(previous)
        event = event_class(
            sequence=len(self.events) + 1,
            event_index=previous.event_index + 1,
            occurred_at=datetime(2026, 8, 22, tzinfo=UTC),
            **kwargs,
        )
        self.events = (*self.events, event)
        return event

    def list_attention(self, *, limit: int = 1000) -> tuple[object, ...]:
        latest = {event.operation_id: event for event in self.events}  # type: ignore[attr-defined]
        return tuple(latest.values())[:limit]


class _RecoveryStore:
    def __init__(self, events: tuple[DuplicateRecoveryEvent, ...]) -> None:
        self.events = events

    def list_recent(self, *, limit: int = 1000) -> tuple[DuplicateRecoveryEvent, ...]:
        return self.events[:limit]

    def completed_for_source(
        self, *, transaction_kind: str, source_path: object
    ) -> tuple[DuplicateRecoveryEvent, ...]:
        # 0.7.43: the recovery check looks a removal up by its source path.
        return tuple(
            event
            for event in self.events
            if event.transaction_kind == transaction_kind
            and event.event_type == "COMPLETED"
            and event.payload.get("source_path") == str(source_path)
        )


def test_recovery_attention_explains_projection_and_ambiguous_transactions() -> None:
    now = datetime(2026, 8, 19, tzinfo=UTC)
    file_event = FileTransactionEvent(
        sequence=1,
        operation_id="a" * 32,
        event_index=2,
        parent_operation_id=None,
        transaction_kind="file_apply",
        event_type="PROJECTION_INTENT",
        payload={"source": "C:\\Music\\Old.mp3", "target": "C:\\Music\\New.mp3"},
        occurred_at=now,
    )
    artwork_event = ArtworkTransactionEvent(
        sequence=2,
        operation_id="b" * 32,
        event_index=3,
        parent_operation_id=None,
        transaction_kind="artwork_apply",
        event_type="RECOVERY_REQUIRED",
        payload={"source_path": "C:\\Music\\Cover.mp3"},
        occurred_at=now + timedelta(seconds=1),
    )
    bulk_event = BulkFileTransactionEvent(
        sequence=3,
        operation_id="c" * 32,
        event_index=1,
        parent_operation_id=None,
        transaction_kind="bulk_file_apply",
        event_type="RECOVERY_REQUIRED",
        payload={"member_count": 4},
        occurred_at=now + timedelta(seconds=2),
    )
    service = RecoveryAttentionService(
        file_store=_Store((file_event,)),  # type: ignore[arg-type]
        artwork_store=_Store((artwork_event,)),  # type: ignore[arg-type]
        bulk_store=_Store((bulk_event,)),  # type: ignore[arg-type]
    )

    report = service.inspect()

    assert report.total == 3
    assert report.projection_blocked == 1
    assert report.recovery_required == 2
    assert [item.category for item in report.items] == ["batch", "artwork", "file"]
    assert report.items[0].path == "4 selected files"
    assert report.items[1].stage == "Recovery required"
    assert report.items[2].stage == "Inventory projection blocked"
    assert "write is already durable" in report.items[2].detail
    assert report.items[2].affected_paths == (
        "C:\\Music\\New.mp3",
        "C:\\Music\\Old.mp3",
    )
    assert report.items[2].resolution_options == (
        "reconcile_inventory",
        "open_in_review",
    )


def test_recovery_attention_omits_append_only_superseded_resolution() -> None:
    event = ArtworkTransactionEvent(
        sequence=1,
        operation_id="d" * 32,
        event_index=6,
        parent_operation_id=None,
        transaction_kind="artwork_apply",
        event_type="RECOVERY_REQUIRED",
        payload={
            "source_path": "C:\\Music\\Cover.mp3",
            "recovery_resolution": "superseded",
        },
        occurred_at=datetime(2026, 8, 19, tzinfo=UTC),
    )
    service = RecoveryAttentionService(
        file_store=_Store(()),  # type: ignore[arg-type]
        artwork_store=_Store((event,)),  # type: ignore[arg-type]
        bulk_store=_Store(()),  # type: ignore[arg-type]
    )

    assert service.inspect().total == 0


def test_reconcile_inventory_projects_only_exact_eligible_selected_operations() -> None:
    now = datetime(2026, 8, 19, tzinfo=UTC)
    projection = FileTransactionEvent(
        sequence=1,
        operation_id="a" * 32,
        event_index=2,
        parent_operation_id=None,
        transaction_kind="file_apply",
        event_type="PROJECTION_INTENT",
        payload={"source": "C:\\Music\\Old.mp3", "target": "C:\\Music\\New.mp3"},
        occurred_at=now,
    )
    recovery = ArtworkTransactionEvent(
        sequence=2,
        operation_id="b" * 32,
        event_index=3,
        parent_operation_id=None,
        transaction_kind="artwork_apply",
        event_type="RECOVERY_REQUIRED",
        payload={"source_path": "C:\\Music\\Cover.mp3"},
        occurred_at=now,
    )
    service = RecoveryAttentionService(
        file_store=_Store((projection,)),  # type: ignore[arg-type]
        artwork_store=_Store((recovery,)),  # type: ignore[arg-type]
        bulk_store=_Store(()),  # type: ignore[arg-type]
    )
    projected_files: list[str] = []
    projected_artwork: list[str] = []

    result = service.reconcile_inventory(
        (projection.operation_id, recovery.operation_id, "missing"),
        project_file=projected_files.append,
        project_artwork=projected_artwork.append,
    )

    assert projected_files == [projection.operation_id]
    assert projected_artwork == []
    assert result.reconciled == 2
    assert result.review_required == 1
    assert result.blocked == 0
    assert result.items[1].outcome == "review_required"


def test_reconcile_inventory_reports_projection_failure_without_retrying_media_write() -> None:
    event = ArtworkTransactionEvent(
        sequence=1,
        operation_id="c" * 32,
        event_index=2,
        parent_operation_id=None,
        transaction_kind="artwork_apply",
        event_type="FILESYSTEM_COMMITTED",
        payload={"source_path": "C:\\Music\\Cover.mp3"},
        occurred_at=datetime(2026, 8, 19, tzinfo=UTC),
    )
    service = RecoveryAttentionService(
        file_store=_Store(()),  # type: ignore[arg-type]
        artwork_store=_Store((event,)),  # type: ignore[arg-type]
        bulk_store=_Store(()),  # type: ignore[arg-type]
    )

    def blocked(_operation_id: str) -> None:
        raise RuntimeError("durable bytes no longer match")

    result = service.reconcile_inventory(
        (event.operation_id,),
        project_file=lambda _operation_id: None,
        project_artwork=blocked,
    )

    assert result.blocked == 1
    assert result.reconciled == 0
    assert "no media write" in result.items[0].detail.lower()


def test_reconcile_closes_exact_managed_duplicate_without_media_write(tmp_path: Path) -> None:
    target = tmp_path / "Current.mp3"
    recovered = tmp_path / "managed" / "Old.mp3"
    recovered.parent.mkdir()
    target.write_bytes(b"exact duplicate")
    recovered.write_bytes(target.read_bytes())
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    operation_id = "a" * 32
    recovery_operation_id = "b" * 32
    file_event = FileTransactionEvent(
        sequence=1,
        operation_id=operation_id,
        event_index=4,
        parent_operation_id=None,
        transaction_kind="file_apply",
        event_type="RECOVERY_REQUIRED",
        payload={
            "source": str(tmp_path / "Old.mp3"),
            "target": str(target),
            "source_removal_authorized": True,
        },
        occurred_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    recovery_event = DuplicateRecoveryEvent(
        sequence=1,
        operation_id=recovery_operation_id,
        event_index=2,
        transaction_kind="library_delete",
        event_type="COMPLETED",
        payload={
            "source_path": str(tmp_path / "Old.mp3"),
            "details": {
                "recovery_path": str(recovered),
                "recovery_sha256": digest,
                "size_bytes": target.stat().st_size,
            },
        },
        occurred_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    file_store = _MutableStore((file_event,))
    service = RecoveryAttentionService(
        file_store=file_store,  # type: ignore[arg-type]
        artwork_store=_Store(()),  # type: ignore[arg-type]
        bulk_store=_Store(()),  # type: ignore[arg-type]
        duplicate_recovery_store=_RecoveryStore((recovery_event,)),  # type: ignore[arg-type]
    )

    assert service.inspect().items[0].resolution_options[0] == "reconcile_inventory"
    result = service.reconcile_inventory(
        (operation_id,),
        project_file=lambda _operation_id: None,
        project_artwork=lambda _operation_id: None,
    )

    assert result.reconciled == 1
    assert file_store.load_transaction(operation_id)[-1].payload["recovery_resolution"] == (
        "superseded"
    )
    assert service.inspect().total == 0


def test_reconcile_closes_settled_partial_batch_without_member_mutation() -> None:
    committed_id = "c" * 32
    absent_id = "d" * 32
    batch_id = "e" * 32
    member = FileTransactionEvent(
        sequence=1,
        operation_id=committed_id,
        event_index=7,
        parent_operation_id=None,
        transaction_kind="file_apply",
        event_type="COMMITTED",
        payload={},
        occurred_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    batch = BulkFileTransactionEvent(
        sequence=1,
        operation_id=batch_id,
        event_index=2,
        parent_operation_id=None,
        transaction_kind="bulk_file_apply",
        event_type="RECOVERY_REQUIRED",
        payload={"member_count": 2, "member_operation_ids": [committed_id, absent_id]},
        occurred_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    batch_store = _MutableStore((batch,))
    service = RecoveryAttentionService(
        file_store=_Store((member,)),  # type: ignore[arg-type]
        artwork_store=_Store(()),  # type: ignore[arg-type]
        bulk_store=batch_store,  # type: ignore[arg-type]
    )

    batch_attention = next(item for item in service.inspect().items if item.category == "batch")
    assert batch_attention.resolution_options[0] == "reconcile_inventory"
    result = service.reconcile_inventory(
        (batch_id,),
        project_file=lambda _operation_id: None,
        project_artwork=lambda _operation_id: None,
    )

    assert result.reconciled == 1
    latest = batch_store.load_transaction(batch_id)[-1]
    assert latest.payload["recovery_resolution"] == "settled_partial"
    assert latest.payload["committed_member_count"] == 1
    assert latest.payload["not_started_member_count"] == 1
    assert not any(item.category == "batch" for item in service.inspect().items)
