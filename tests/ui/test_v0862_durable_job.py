"""0.8.62: ``DurableJob`` gives one desktop job a Pause that survives a restart.

A Pause keeps the exact items left on disk; a new window (a restart) shows the job paused at
"N of M done", Continue starts exactly those items as a continued run (the line goes on over the
whole scope), and Cancel or a finished run removes the checkpoint. No worker thread runs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from beatneat.application.job_checkpoints import JobCheckpoint, JobCheckpointStore
from beatneat.ui.durable_job import DurableJob
from beatneat.ui.job_choices import answer_with, guard_start
from beatneat.ui.window_jobs import ITEM_LOOP, WindowJob


def _job() -> WindowJob[Any]:
    return WindowJob("fingerprint", label="Fingerprinting", controls=ITEM_LOOP)


def _database(folder: Path) -> Path:
    """The database file (0.8.62, T0991: a checkpoint is bound to the file itself)."""

    database = folder / "inventory.sqlite3"
    database.write_bytes(b"")
    return database


def _durable(
    store: JobCheckpointStore, started: list[JobCheckpoint]
) -> tuple[WindowJob[Any], DurableJob]:
    job = _job()

    def start_rest(saved: JobCheckpoint) -> bool:
        started.append(saved)
        job.begin(saved.left, carried=True)
        return True

    return job, DurableJob(job, store, start_rest=start_rest)


def _paused_after(job: WindowJob[Any], durable: DurableJob, done: int, files: list[str]) -> None:
    job.begin(len(files))
    job.advance(done, len(files))
    durable.keep(files[done:])
    job.state = "stopped"


def test_a_pause_survives_a_restart_and_continue_starts_exactly_what_was_left(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path)
    files = [str(tmp_path / f"{index:02d}.mp3") for index in range(10)]
    job, durable = _durable(JobCheckpointStore.beside(database), [])
    _paused_after(job, durable, 4, files)

    # A restart: a new window's job and store.
    started: list[JobCheckpoint] = []
    again, restored = _durable(JobCheckpointStore.beside(database), started)
    saved = restored.restore()

    assert saved is not None and saved.remaining == tuple(files[4:])
    assert again.state == "stopped" and again.can_continue() and again.can_cancel()
    assert (again.progress.done, again.progress.total) == (4, 10)
    assert "4 of 10 files done" in again.line()

    assert again.continue_()
    assert [item.remaining for item in started] == [tuple(files[4:])]
    # The continued run goes on over the whole scope.
    assert again.state == "running"
    assert (again.progress.done, again.progress.total) == (4, 10)
    again.advance(2)
    assert again.progress.done == 6

    # It finishes: nothing is left for another restart.
    restored.finished()
    assert JobCheckpointStore.beside(database).load("fingerprint") is None


def test_start_on_a_restored_job_asks_continue_or_start_over(tmp_path: Path) -> None:
    database = _database(tmp_path)
    files = [f"track-{index}" for index in range(5)]
    job, durable = _durable(JobCheckpointStore.beside(database), [])
    _paused_after(job, durable, 2, files)

    started: list[JobCheckpoint] = []
    again, restored = _durable(JobCheckpointStore.beside(database), started)
    restored.restore()
    with answer_with(start="continue") as asked:
        assert not guard_start(None, again)
    assert asked[-1].continue_label == "Continue from 2 of 5 files"
    assert started and started[0].remaining == tuple(files[2:])

    # Start over discards the paused progress, on disk too.
    third, durable_three = _durable(JobCheckpointStore.beside(database), [])
    durable_three.restore()
    with answer_with(start="start_over"):
        assert guard_start(None, third)
    assert JobCheckpointStore.beside(database).load("fingerprint") is None
    assert not third.can_continue()


def test_cancel_of_a_restored_job_removes_its_checkpoint(tmp_path: Path) -> None:
    database = _database(tmp_path)
    job, durable = _durable(JobCheckpointStore.beside(database), [])
    _paused_after(job, durable, 1, ["a", "b", "c"])

    again, restored = _durable(JobCheckpointStore.beside(database), [])
    restored.restore()
    assert again.cancel()
    assert again.state == "idle" and not again.can_continue()
    assert JobCheckpointStore.beside(database).load("fingerprint") is None


def test_nothing_left_is_a_finished_job(tmp_path: Path) -> None:
    database = _database(tmp_path)
    job, durable = _durable(JobCheckpointStore.beside(database), [])
    job.begin(2)
    job.advance(2)
    assert durable.keep([]) is None
    assert not durable.ready()
    assert JobCheckpointStore.beside(database).load("fingerprint") is None
