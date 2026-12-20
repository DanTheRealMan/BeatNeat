"""Claude's second file-safety review of the server-owned Review (0.8.67): the server ends after
the run said that writing begins and before the file's own journal has its first step (the Plex
playlists are read in between). The window sends the person to Activity, so Activity names it."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.automation.test_v0778_operation_runs import FakeOperations, _manager

from beatneat.application.activity_feed import read_activity
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.operation_run_repository import OperationRunRepository


def test_a_run_that_ended_between_its_start_and_the_first_file_step_is_in_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_database(tmp_path / "synthetic.sqlite")
    sessions = create_session_factory(engine)
    manager = _manager(engine, FakeOperations(), background=False)
    captured = []
    monkeypatch.setattr(manager, "_ensure_flusher", lambda: None)
    monkeypatch.setattr(manager, "_execute", lambda state, _: captured.append(state))
    try:
        manager.submit_identified(
            "review.apply.execute",
            {"candidate_id": "1", "path": "C:/Synthetic/Track.mp3"},
            transport="desktop_review",
            request_id="5" * 32,
        )
        (state,) = captured
        assert manager._admit(state)
        assert state.begin_playlist_write("Applying the confirmed file.")
        with engine.begin() as connection:
            OperationRunRepository(connection).mark_interrupted(keep_owner=None)
        # No file journal exists: nothing else in the app can tell what became of the run.
        entries = read_activity(sessions).entries
        assert any(entry.outcome == "interrupted" for entry in entries), [
            entry.title for entry in entries
        ]
    finally:
        engine.dispose()
