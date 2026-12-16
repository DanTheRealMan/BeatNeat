"""Activity distinguishes an interrupted Review admission from a possible write."""

from pathlib import Path

import pytest
from tests.unit.automation.test_v0778_operation_runs import EFFECTS, FakeOperations, _manager

from beatneat.application.activity_feed import find_entry, home_shows, read_activity
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository


@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("phase", ["admitted", "checking", "writing"])
def test_interruption_before_the_first_write_is_visible(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str, bulk: bool
) -> None:
    engine = create_database(tmp_path / "synthetic.sqlite")
    sessions = create_session_factory(engine)
    manager = _manager(engine, FakeOperations(), background=False)
    captured = []
    monkeypatch.setattr(manager, "_ensure_flusher", lambda: None)
    monkeypatch.setattr(manager, "_execute", lambda state, _: captured.append(state))
    operation = "review.apply.bulk_execute" if bulk else "review.apply.execute"
    choices = [{"candidate_id": str(i), "path": f"C:/Synthetic/Track{i}.mp3"} for i in range(2)]
    identity = "1" * 32
    try:
        manager.submit_identified(
            operation,
            {"selections": choices} if bulk else choices[0],
            transport="desktop_review",
            request_id=identity,
        )
        (state,) = captured
        if phase != "admitted":
            assert manager._admit(state)
            state.playlist_progress("Checking the confirmed proposal.")
            manager._flush(state)
        if phase == "writing":
            # No periodic flush or returned receipt. A published file may already exist.
            if bulk:
                state.hooks("tranche")["before_write"]()
            else:
                assert state.begin_playlist_write("Applying the confirmed file.")
        with engine.begin() as connection:
            assert OperationRunRepository(connection).mark_interrupted(keep_owner=None) == [
                identity
            ]
        entries = read_activity(sessions).entries
        if phase == "writing":
            assert not any("did not run" in item.title for item in entries)
            (entry,) = [item for item in entries if item.outcome == "interrupted"]
            assert "interrupted" in entry.title and "Apply" in entry.title
            assert "Activity" in entry.detail and "before writing" not in entry.detail
            assert not entry.writes_files and not entry.undo_operation
            assert home_shows(entry) and find_entry(sessions, entry.key) == entry
            return
        (entry,) = [item for item in entries if "did not run" in item.title]
        assert entry.outcome == "interrupted" and "Apply" in entry.title
        assert "before" in entry.detail and "preview" in entry.detail
        assert not entry.writes_files and not entry.undo_operation
        assert home_shows(entry) and find_entry(sessions, entry.key) == entry
    finally:
        engine.dispose()


def test_interrupted_undo_does_not_claim_that_a_file_came_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(EFFECTS, "review.undo", "writes media and database")
    engine = create_database(tmp_path / "synthetic.sqlite")
    manager = _manager(engine, FakeOperations(), background=False)
    captured = []
    monkeypatch.setattr(manager, "_ensure_flusher", lambda: None)
    monkeypatch.setattr(manager, "_execute", lambda state, _: captured.append(state))
    try:
        manager.submit_identified(
            "review.undo",
            {"operation_id": "2" * 32},
            transport="desktop_review",
            request_id="4" * 32,
        )
        (state,) = captured
        assert manager._admit(state)
        assert state.begin_playlist_write("Restoring the confirmed file.")
        with engine.begin() as connection:
            OperationRunRepository(connection).mark_interrupted(keep_owner=None)
        (entry,) = read_activity(create_session_factory(engine)).entries
        assert entry.title == "Undo Apply interrupted"
        assert entry.outcome == "interrupted" and "Activity" in entry.detail
        assert not entry.undo_operation and "restored" not in entry.detail
    finally:
        engine.dispose()


def test_legacy_queued_status_alone_never_proves_that_nothing_was_written(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "synthetic.sqlite")
    try:
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            repository.insert(
                run_id="2" * 32,
                operation="review.apply.execute",
                lane=None,
                status="queued",
                transport="desktop_review",
                arguments={},
                items=[],
                owner=None,
                owner_process_id=None,
            )
            repository.mark_interrupted(keep_owner=None)
        rows = read_activity(create_session_factory(engine)).entries
        assert not any("did not run" in entry.title for entry in rows)
    finally:
        engine.dispose()


def test_a_failed_review_boundary_cannot_let_a_write_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "synthetic.sqlite")
    manager = _manager(engine, FakeOperations(), background=False)
    monkeypatch.setattr(manager, "_ensure_flusher", lambda: None)
    captured = []
    monkeypatch.setattr(manager, "_execute", lambda state, _: captured.append(state))
    try:
        manager.submit_identified(
            "review.apply.execute",
            {"candidate_id": "1", "path": "C:/Synthetic/Track.mp3"},
            transport="desktop_review",
            request_id="3" * 32,
        )
        (state,) = captured
        assert manager._admit(state)

        def reject(*args, **kwargs):
            raise ValueError("synthetic database refusal")

        monkeypatch.setattr(manager, "_run_write", reject)
        with pytest.raises(ValueError, match="synthetic database refusal"):
            state.begin_playlist_write("Applying the confirmed file.")
        with engine.begin() as connection:
            repository = OperationRunRepository(connection)
            repository.mark_interrupted(keep_owner=None, reason="writer_lease_lost")
        (entry,) = read_activity(create_session_factory(engine)).entries
        assert "did not run" in entry.title and "writer changed" in entry.detail
    finally:
        engine.dispose()
