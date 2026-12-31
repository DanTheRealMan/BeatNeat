"""The bulk tools in chunks: stop between chunks, one action, one Undo (0.8.23).

* ``chunks_of``: chunks of 64, never a last chunk of one file (one file is no bulk transaction);
* ``write_isolating`` with stop hooks writes each chunk as its own isolating batch, asks
  ``is_cancelled`` before each chunk only, lists the files of the chunks not started as
  ``stopped``, records each written chunk and merges every chunk's receipt; without stop hooks it
  is one batch exactly as before;
* ``undo_run`` reverses every chunk of a run newest first, stops at the first refusal and says
  which chunks were undone and which were not; a write that was not chunked is undone as before;
* migration 0085 upgrades, downgrades and upgrades again, and a downgraded database keeps its
  bulk receipts (an older server undoes one chunk at a time).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from beatneat.automation.chunked_runs import chunk_fields, chunked_write, undo_run
from beatneat.automation.isolated_writes import (
    CHUNK_SIZE,
    STOPPED_REASON,
    IsolatedMetadataWriter,
    WriteOutcome,
    chunks_of,
)
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.engine import create_database, create_session_factory


def _plans(count: int) -> list[Any]:
    return [SimpleNamespace(path=Path(f"C:/Music/{index:03d}.mp3")) for index in range(count)]


def test_chunks_of_64_and_never_a_last_chunk_of_one() -> None:
    assert CHUNK_SIZE == 64
    assert [len(chunk) for chunk in chunks_of(_plans(64))] == [64]
    assert [len(chunk) for chunk in chunks_of(_plans(65))] == [63, 2]
    assert [len(chunk) for chunk in chunks_of(_plans(130))] == [64, 64, 2]
    assert [len(chunk) for chunk in chunks_of(_plans(200))] == [64, 64, 64, 8]
    assert [len(chunk) for chunk in chunks_of(_plans(1))] == [1]
    assert chunks_of([]) == []
    files = _plans(130)
    assert [plan for chunk in chunks_of(files) for plan in chunk] == files  # order kept


class FakeWriter(IsolatedMetadataWriter):
    """The writer with each batch faked: every file written, one bulk receipt per batch."""

    def __init__(self) -> None:
        self.batches: list[int] = []

    def _write_isolating_batch(  # type: ignore[override]
        self, files: Any, backup_root: Any, settings: Any, progress: Any, **_kwargs: Any
    ) -> WriteOutcome:
        self.batches.append(len(files))
        outcome = WriteOutcome()
        bulk = f"{len(self.batches):032x}"
        outcome.written = {
            "files": [{"source": str(plan.path), "operation_id": "f" * 32} for plan in files],
            "renames": [],
            "file_operation_ids": [f"{index:032x}" for index, _plan in enumerate(files)],
            "bulk_operation_id": bulk,
        }
        if progress is not None:
            progress(len(files), len(files), "written")
        return outcome


def test_without_stop_hooks_the_files_are_one_batch_as_before() -> None:
    writer = FakeWriter()
    outcome = writer.write_isolating(_plans(130), Path("C:/B"), None, None)  # type: ignore[arg-type]
    assert writer.batches == [130]
    assert "chunks" not in outcome.written and chunk_fields(outcome) == {}


def test_with_stop_hooks_each_chunk_is_its_own_batch_and_a_stop_ends_between_chunks() -> None:
    writer = FakeWriter()
    asked: list[int] = []
    recorded: list[tuple[int, str]] = []
    reports: list[tuple[int, int]] = []

    def is_cancelled() -> bool:
        asked.append(len(writer.batches))
        return len(writer.batches) == 2  # a Stop arrives during the second chunk

    outcome = writer.write_isolating(
        _plans(200),
        Path("C:/B"),
        None,  # type: ignore[arg-type]
        lambda done, total, _text: reports.append((done, total)),
        is_cancelled=is_cancelled,
        on_chunk=lambda position, chunk: recorded.append(
            (position, str(chunk["bulk_operation_id"]))
        ),
    )
    assert writer.batches == [64, 64]  # never asked inside a chunk; the third never started
    assert asked == [0, 1, 2]
    assert outcome.stopped
    assert len(outcome.written["files"]) == 128
    stopped = [item for item in outcome.not_written if item["reason"] == STOPPED_REASON]
    assert len(stopped) == 72 and stopped[0]["path"].endswith("128.mp3")
    assert outcome.written["bulk_operation_ids"] == [f"{1:032x}", f"{2:032x}"]
    assert outcome.written["bulk_operation_id"] == f"{1:032x}"
    assert recorded == [(0, f"{1:032x}"), (1, f"{2:032x}")]
    assert reports[-1] == (128, 200)  # the progress counts the whole run
    fields = chunk_fields(outcome)
    assert fields["cancelled"] and fields["remaining_count"] == 72
    assert [chunk["file_count"] for chunk in fields["chunks"]] == [64, 64]


@pytest.fixture
def session_factory(tmp_path: Path) -> Any:
    engine = create_database(tmp_path / "inventory.sqlite3")
    yield create_session_factory(engine)
    engine.dispose()


def _run(session_factory: Any, chunks: int) -> tuple[str, list[str]]:
    service = SimpleNamespace(session_factory=session_factory)
    record = chunked_write(service, "credits", lambda: False)["on_chunk"]
    ids = [f"{index + 10:032x}" for index in range(chunks)]
    documents = [
        {"bulk_operation_id": ids[index], "file_operation_ids": [], "file_count": 64}
        for index in range(chunks)
    ]
    for position, document in enumerate(documents):
        record(position, document)
    run_id = str(documents[0]["chunk_run_id"])
    return run_id, ids


def test_the_run_undo_reverses_every_chunk_newest_first(session_factory: Any) -> None:
    run_id, ids = _run(session_factory, 3)
    runs = BulkWriteRuns(session_factory)
    assert runs.run_of(ids[1]) == run_id and runs.run_of("e" * 32) is None
    assert [chunk.chunk_operation_id for chunk in runs.chunks(run_id)] == ids
    undone: list[str] = []

    def undo_chunk(operation_id: str) -> dict[str, Any]:
        undone.append(operation_id)
        return {"restored_count": 64, "restored": [operation_id]}

    service = SimpleNamespace(session_factory=session_factory)
    # Any chunk's id undoes the whole run, newest first.
    report = undo_run(service, ids[0], undo_chunk)
    assert report is not None
    assert undone == list(reversed(ids))
    assert report["status"] == "completed" and report["restored_count"] == 192
    assert report["chunks_undone"] == list(reversed(ids)) and report["chunks_not_undone"] == []
    # A write that was not chunked is undone as before (no run).
    assert undo_run(service, "e" * 32, undo_chunk) is None


def test_the_run_undo_stops_at_the_first_refusal_and_says_what_was_not_undone(
    session_factory: Any,
) -> None:
    _run_id, ids = _run(session_factory, 3)
    service = SimpleNamespace(session_factory=session_factory)

    def undo_chunk(operation_id: str) -> dict[str, Any]:
        if operation_id == ids[1]:
            raise ValueError("A file of this chunk changed since the write.")
        return {"restored_count": 64}

    report = undo_run(service, ids[2], undo_chunk)
    assert report is not None
    assert report["status"] == "partial"
    assert report["chunks_undone"] == [ids[2]]
    assert report["chunks_not_undone"] == [ids[1], ids[0]]
    assert "changed since the write" in str(report["refusal"])

    # Refused at the newest chunk: nothing undone, the refusal is raised.
    def refuse(_operation_id: str) -> dict[str, Any]:
        raise ValueError("Already undone.")

    with pytest.raises(ValueError, match="Undo refused: Already undone"):
        undo_run(service, ids[0], refuse)


# -- a real tool, end to end: the credits repair -------------------------------------------------


def test_a_credits_repair_with_stop_hooks_records_its_run_and_its_undo_reverses_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.automation.test_v0753_credits_repair import (
        _credits,
        _current_target,
        _written,
    )

    from beatneat.application import uat_seed

    original_writer = uat_seed._SYNTHETIC_WRITERS["mp3"]

    def credited(path: Path) -> None:
        original_writer(path)
        _credits(path)

    monkeypatch.setitem(uat_seed._SYNTHETIC_WRITERS, "mp3", credited)
    service, seeded, _original = _written(tmp_path, monkeypatch, journal=False, copy=True)
    try:
        target = _current_target(service, seeded)
        before = target.read_bytes()
        assert service.audit_credits(paths=[target])["count"] == 1
        preview = service.preview_credits_repair(paths=[target])
        assert preview["file_count"] == 1, preview
        # A Stop before the first chunk: nothing is written, the file is listed as left.
        stopped = service.execute_credits_repair(
            confirmation_id=str(preview["confirmation_id"]),
            paths=[target],
            is_cancelled=lambda: True,
        )
        assert stopped["cancelled"] is True and stopped["remaining_count"] == 1
        assert stopped["file_count"] == 0 and target.read_bytes() == before
        preview = service.preview_credits_repair(paths=[target])
        result = service.execute_credits_repair(
            confirmation_id=str(preview["confirmation_id"]),
            paths=[target],
            is_cancelled=lambda: False,
        )
        assert result["status"] == "completed", result
        assert result["chunk_run_id"] and [chunk["file_count"] for chunk in result["chunks"]] == [1]
        runs = BulkWriteRuns(service.session_factory)
        assert runs.run_of(str(result["undo"]["operation_id"])) == result["chunk_run_id"]
        undo = service.undo_credits_repair(str(result["undo"]["operation_id"]))
        assert undo["kind"] == "run" and undo["status"] == "completed"
        assert undo["restored_count"] == 1 and target.read_bytes() == before
    finally:
        service.close()


def test_activity_shows_a_chunked_run_as_one_row_with_each_chunks_undo() -> None:
    from datetime import UTC, datetime, timedelta

    from beatneat.application.activity_feed import ActivityEntry, _ChunkRuns, _fold_chunk_runs

    start = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
    first, second, other = "a" * 32, "b" * 32, "c" * 32

    def entry(operation: str, count: int, minutes: int) -> ActivityEntry:
        return ActivityEntry(
            key=f"bulk:{operation}",
            kind="tool",
            filters=("file_changes", "tools"),
            title=f"Repaired credits in {count} files",
            detail="Credits",
            at=start + timedelta(minutes=minutes),
            first_at=start + timedelta(minutes=minutes),
            journal="bulk",
            operation_ids=(operation,),
            count=count,
            source="credits",
            undo_operation="library.credits.repair.undo",
            undo_operation_id=operation,
        )

    entries = [entry(second, 2, 2), entry(first, 64, 1), entry(other, 5, 3)]
    folded = _fold_chunk_runs(entries, _ChunkRuns(of={first: "r" * 32, second: "r" * 32}))
    assert len(folded) == 2
    run = next(item for item in folded if item.key == f"chunkrun:{'r' * 32}")
    assert run.count == 66 and run.title == "Repaired credits in 66 files"
    assert run.detail.endswith("in 2 chunks")
    # Its Undo is the tool's run Undo (any chunk's id reverses them all, newest first) ...
    assert run.undo_operation == "library.credits.repair.undo"
    assert run.undo_operation_id == second
    # ... and each chunk keeps its own Undo in the details, oldest first.
    assert [(chunk.operation_id, chunk.count) for chunk in run.chunks] == [(first, 64), (second, 2)]
    assert all(chunk.undo_operation == "review.bulk_undo" for chunk in run.chunks)
    assert run.operation_ids == (second, first)
