"""The Activity search and details need the actual paths from the removal receipt."""

from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.activity_feed import read_activity, read_activity_detail
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel


def test_each_removed_and_kept_copy_is_named_and_searchable(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "activity.sqlite3")
    factory = create_session_factory(engine)
    store = DuplicateRecoveryEventStore(factory)
    kept = tmp_path / "Albums" / "Dawn.mp3"
    try:
        with factory.begin() as session:
            session.add(
                InventoryRecordModel(
                    path=str(kept),
                    normalized_path=normalize_path(kept),
                    filename=kept.name,
                    title="Bright Sky",
                    artist="Summer",
                    size_bytes=24,
                    modified_time_ns=1,
                    discovered_at=datetime.now(UTC),
                )
            )
        for i, folder in enumerate(("Phone", "Player"), 1):
            for event in ("STARTED", "COMPLETED"):
                store.append(
                    operation_id=f"{i:032x}",
                    transaction_kind="duplicate_remove",
                    event_type=event,
                    source_path=tmp_path / folder / f"Copy{i}.mp3",
                    message="Moved a copy",
                    details={
                        "duplicate_kept_path": str(kept),
                        "batch_operation_id": "a" * 32,
                        "destination": "managed_recovery",
                    },
                )
        for term in ("Phone", "Player", "Dawn", "Summer", "Bright Sky"):
            hits = read_activity(factory, query=term).entries
            assert len(hits) == 1, term
            tracks = read_activity_detail(factory, hits[0]).tracks
            assert len(tracks) == 2
            for track in tracks:
                assert track.path and track.path in track.detail
                assert str(kept) in track.detail and "Summer" in track.detail
    finally:
        engine.dispose()
