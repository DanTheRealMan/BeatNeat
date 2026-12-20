"""Desktop Review shares the writer's durable terminal-state fence."""

from pathlib import Path

import pytest
from tests.unit.automation.test_v0778_operation_runs import FakeOperations, _manager

from beatneat.automation.runs import stop_note
from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository


@pytest.mark.parametrize("flushed", [False, True], ids=["queued", "running"])
def test_desktop_review_terminal_write_retries_after_lease_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flushed: bool
) -> None:
    engine = create_database(tmp_path / "synthetic.sqlite")
    request_id = "6" * 32
    operations = FakeOperations()

    class Permit:
        holder = "synthetic:42:writer"
        acquired_count = 1
        acquired_at = "original"
        acquired = True

        def __call__(self) -> bool:
            return self.acquired

        def holds_lease_in(self, _connection) -> bool:
            return self.acquired

    permit = Permit()
    holder = [permit.holder]
    monkeypatch.setattr(OperationRunRepository, "lease_holder_locked", lambda _self: holder[0])
    invoke = operations.invoke

    def lose_lease_after_dispatch(operation, arguments, *, controls):
        controls.begin_playlist_write("Writing the confirmed tags.")
        if flushed:
            manager._flush(controls)
        result = invoke(operation, arguments, controls=controls)
        permit.acquired = False
        holder[0] = "other:84:holder"
        return result

    monkeypatch.setattr(operations, "invoke", lose_lease_after_dispatch)
    manager = _manager(engine, operations, background=False)
    monkeypatch.setattr(manager, "_current_writer", lambda: permit.holder)
    try:
        manager.submit_identified(
            "review.apply.execute",
            {"path": "C:/Synthetic/track.mp3", "candidate_id": "selected"},
            transport="desktop_review",
            request_id=request_id,
            writer_permit=permit,
        )
        with engine.connect() as connection:
            row = OperationRunRepository(connection).get(request_id)
            assert row is not None and row.status in {"running", "queued"}
        holder[0] = permit.holder
        manager._retry_kept_ends(final=True)
        with engine.connect() as connection:
            row = OperationRunRepository(connection).get(request_id)
            assert row is not None and row.status == "interrupted" and row.finished_at
        assert len(operations.calls) == 1 and not permit.acquired
    finally:
        engine.dispose()


@pytest.mark.parametrize("operation", ["review.apply.execute", "review.undo", "review.bulk_undo"])
def test_review_stop_explains_the_write_without_calling_it_a_playlist(operation: str) -> None:
    text = stop_note(operation)
    assert text and "Cancel" in text and "playlist" not in text.lower()
