"""Activity can follow a receipt after a restart, a later Apply and an Undo."""

from pathlib import Path
from typing import Any

from tests.unit.automation.test_v0865_saved_cover_confirmations import _execute
from tests.unit.automation.test_v0865_saved_cover_server_writes import _approve_with_cover
from tests.unit.automation.test_v0865_saved_cover_server_writes import seeded as seeded
from tests.unit.automation.test_v0865_saved_cover_server_writes import service as service

from beatneat.application.activity_feed import find_entry, read_activity, read_activity_detail
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


def test_old_song_even_when_a_newer_removal_fills_the_window(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    factory = create_session_factory(engine)
    try:
        store = DuplicateRecoveryEventStore(factory)
        for n, name in enumerate(("Morning", "Night"), 1):
            for event in ("STARTED", "COMPLETED"):
                store.append(
                    operation_id=f"{n:032x}",
                    transaction_kind="duplicate_remove",
                    event_type=event,
                    source_path=tmp_path / name / "Song.mp3",
                    message="Moved a copy",
                    details={
                        "batch_operation_id": f"{n + 10:032x}",
                        "duplicate_removed_song": [name, "Artist", "Lake"],
                        "destination": "managed_recovery",
                    },
                )
        (entry,) = read_activity(factory, query="morning lake", head_limit=1, offset=0).entries
        assert entry.undo_operation is None
        assert "Morning" in read_activity_detail(factory, entry).tracks[0].title
        assert entry.matches("Morning Lake")
        assert entry.match and "Morning" in entry.match.title
        reopened = find_entry(factory, entry.key)
        assert reopened and reopened.match is None
        assert reopened.undo_operation is None and reopened.key == entry.key
        assert not read_activity(factory, query="unrelated", head_limit=1, offset=0).entries
    finally:
        engine.dispose()


def test_one_apply_and_its_undo_keep_both_journals(service: Any, seeded: Any) -> None:
    _approve_with_cover(service, seeded)
    applied = _execute(service, seeded)
    factory = service.session_factory
    for undone in (False, True):
        if undone:
            service.undo_review_apply(applied["operation_id"])
        (row,) = read_activity(factory, activity_filter="file_changes", offset=0).entries
        assert row.journal == "file"
        assert (row.undo_operation is None) == undone
        detail = read_activity_detail(factory, row)
        assert len(detail.tracks) == 1
        assert {step.journal for step in detail.steps} == {"file", "artwork"}
        assert len({step.operation_id for step in detail.steps}) == (4 if undone else 2)
        for title in ("Synthetic Verified Title", "Synthetic Source"):
            assert [
                entry.key
                for entry in read_activity(
                    factory, query=title, offset=0, activity_filter="file_changes"
                ).entries
            ] == [row.key]


def test_only_the_linked_plex_refresh_joins_the_removal(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "events.sqlite3")
    factory = create_session_factory(engine)
    try:
        store = DuplicateRecoveryEventStore(factory)
        run = "a" * 32
        for event in ("STARTED", "COMPLETED"):
            store.append(
                operation_id="c" * 32,
                transaction_kind="library_delete",
                event_type=event,
                source_path=tmp_path / "Lake.mp3",
                message="Moved a copy",
                details={"duplicate_run_id": run, "destination": "managed_recovery"},
            )
        activity = WorkflowActivityEventStore(factory)
        for number, scope in enumerate(
            (f"1 Plex library track · Duplicates {run}", "1 Plex library track"), 1
        ):
            for state in ("STARTED", "COMPLETED"):
                activity.append(
                    operation_kind="plex_sync",
                    event_type=state,
                    source_path=scope,
                    message="Plex accepted 0 changes",
                    operation_id=f"{number:032x}",
                )
        rows = read_activity(factory, offset=0).entries
        assert len(rows) == 2
        removed = next(e for e in rows if e.journal == "recovery")
        assert "Plex accepted" in " ".join(
            t.detail for t in read_activity_detail(factory, removed).tracks
        )
    finally:
        engine.dispose()
