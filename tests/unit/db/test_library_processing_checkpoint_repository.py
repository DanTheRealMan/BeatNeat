"""Restart-safe Process To Approval checkpoint persistence tests."""

from pathlib import Path

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.library_processing_checkpoint_repository import (
    LibraryProcessingCheckpointRepository,
)


def test_library_processing_checkpoint_survives_restart_and_tracks_progress(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "one.mp3", tmp_path / "two.m4a")

    with session_factory.begin() as session:
        repository = LibraryProcessingCheckpointRepository(session)
        repository.begin(paths, selected_scope=True)
        repository.update(stage="Deep Research", completed_units=7, total_units=10)
        repository.mark_resumable()

    with session_factory() as session:
        restored = LibraryProcessingCheckpointRepository(session).load()

    assert restored is not None
    assert restored.paths == tuple(path.absolute() for path in paths)
    assert restored.selected_scope
    assert restored.status == "resumable"
    assert restored.stage == "Deep Research"
    assert restored.completed_units == 7
    assert restored.total_units == 10

    with session_factory.begin() as session:
        LibraryProcessingCheckpointRepository(session).clear()
    with session_factory() as session:
        assert LibraryProcessingCheckpointRepository(session).load() is None
