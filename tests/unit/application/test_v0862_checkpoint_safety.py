"""0.8.62 (T0991): a checkpoint is checked before it is offered, and an old place never is.

* A checkpoint with a wrong type anywhere (the database binding, the counts, the details), with
  no database binding, or of a job that keeps none, is set aside with a plain notice; reading it
  never raises.
* A checkpoint is bound to the database file itself: a database replaced at the same path (a
  restore) does not inherit it.
* A Continue marks its checkpoint in use first. When the job's next place can't be written, the
  old checkpoint is not offered after a restart (it would repeat work silently): it is set aside
  with a notice. A declined Continue frees it again.

Synthetic files only.
"""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
from typing import Any

import pytest

import beatneat.application.job_checkpoints as module
from beatneat.application.job_checkpoints import (
    CHECKPOINT_VERSION,
    FOLDER_NAME,
    JobCheckpointStore,
    make_checkpoint,
)


def _database(tmp_path: Path) -> Path:
    database = tmp_path / "library" / "inventory.sqlite3"
    database.parent.mkdir(parents=True, exist_ok=True)
    database.write_bytes(b"SQLite format 3\x00")
    return database


def _write(database: Path, job: str, document: dict[str, Any]) -> Path:
    folder = database.parent / FOLDER_NAME
    folder.mkdir(exist_ok=True)
    path = folder / f"{job}.json.gz"
    path.write_bytes(gzip.compress(json.dumps(document).encode("utf-8"), mtime=0))
    return path


def _good(library: Path, job: str = "fingerprint", **changes: Any) -> dict[str, Any]:
    """A checkpoint document as this version writes it, with ``changes``."""

    store = JobCheckpointStore.beside(library)
    document = make_checkpoint(job, ["a.mp3", "b.mp3"], total=4, label="Job").document(
        store.binding()
    )
    document.update(changes)
    return document


def _set_aside(database: Path) -> list[Path]:
    return sorted((database.parent / FOLDER_NAME / "set-aside").glob("*"))


@pytest.mark.parametrize(
    "changes",
    [
        {"version": CHECKPOINT_VERSION, "database": []},
        {"version": CHECKPOINT_VERSION, "database": None},
        {"version": CHECKPOINT_VERSION, "database": {"path": 1, "identity": []}},
        {"version": CHECKPOINT_VERSION, "unit": 5},
        {"version": CHECKPOINT_VERSION, "label": ["x"]},
        {"version": CHECKPOINT_VERSION, "active_seconds": "soon"},
        {"version": CHECKPOINT_VERSION, "details": ["automatic"]},
        {"version": CHECKPOINT_VERSION, "generation": "1"},
        {"version": CHECKPOINT_VERSION, "remaining": "a.mp3"},
    ],
    ids=[
        "database-list",
        "database-missing",
        "database-wrong-types",
        "unit-number",
        "label-list",
        "seconds-text",
        "details-list",
        "generation-text",
        "remaining-text",
    ],
)
def test_a_malformed_checkpoint_is_set_aside_with_a_notice_and_never_raises(
    tmp_path: Path, changes: dict[str, Any]
) -> None:
    database = _database(tmp_path)
    original = _write(database, "fingerprint", _good(database, **changes))
    store = JobCheckpointStore.beside(database)
    told: list[str] = []
    store.notify = told.append

    assert store.load("fingerprint") is None

    assert not original.exists()
    assert len(_set_aside(database)) == 1
    assert told == store.notices and len(told) == 1
    assert told[0].startswith("Fingerprinting could not be continued:")
    assert "nothing was changed" in told[0]
    # Set aside, so the next start says nothing more.
    assert JobCheckpointStore.beside(database).load("fingerprint") is None


@pytest.mark.parametrize(
    ("job", "details"),
    [
        ("fingerprint", {"automatic": "yes"}),
        ("identification", {"mode": 3}),
        ("library_coverage", {"walk": ["folder"]}),
        ("library_delete", {"server": "no"}),
        ("auto_deduplicate", {"plans": {"digest": "x"}}),
        ("auto_deduplicate", {"groups": [{"digest": "x", "duration_ms": 1, "stays": ["a.mp3"]}]}),
        ("auto_deduplicate", {"destinations": {"a.mp3": 5}}),
        ("duplicate_swaps", {"confirm_review": 1}),
        ("full_auto_server", {"run_id": 7}),
        ("track_server_run", {"operation": None}),
        ("track_server_run_0123456789abcdef", {"run_id": 5}),
        ("backup_clear", {"stage": "elsewhere"}),
        ("backup_retention", {"retention_days": "7"}),
        ("mystery_job", {}),
    ],
)
def test_details_a_job_does_not_write_are_set_aside(
    tmp_path: Path, job: str, details: dict[str, Any]
) -> None:
    database = _database(tmp_path)
    _write(database, job, _good(database, job=job, details=details))
    store = JobCheckpointStore.beside(database)

    assert store.load(job) is None
    assert store.notices and "could not be continued" in store.notices[0]
    assert _set_aside(database)


def test_details_each_job_writes_are_accepted(tmp_path: Path) -> None:
    database = _database(tmp_path)
    valid = {
        "fingerprint": {"automatic": True},
        "identification": {"mode": "deep_research"},
        "library_delete": {"server": True, "server_run_id": "run-1"},
        "duplicate_swaps": {"confirm_review": False},
        "full_auto_server": {"run_id": "run-1", "segment": 2},
        "track_server_run_0123456789abcdef": {"operation": "library.identify", "run_id": "r"},
        "backup_retention": {
            "stage": "retention",
            "root": "backups",
            "retention_days": 30,
            "scope": "no_longer_needed",
            "scanned": [
                {
                    "operation_id": "op",
                    "path": "backups/op",
                    "last_event_at": "2026-11-28T00:00:00+00:00",
                    "files": [["a.bin", 3, 4, 5, 6]],
                }
            ],
        },
        # A field a later version adds is not checked.
        "audio_integrity": {"added_later": [1, 2]},
    }
    for job, details in valid.items():
        _write(database, job, _good(database, job=job, details=details))
    store = JobCheckpointStore.beside(database)
    for job in valid:
        assert store.load(job) is not None, job
    assert not store.notices


def test_a_database_replaced_at_the_same_path_does_not_inherit_the_checkpoint(
    tmp_path: Path,
) -> None:
    database = _database(tmp_path)
    store = JobCheckpointStore.beside(database)
    assert store.save(make_checkpoint("fingerprint", ["a.mp3"], total=2))
    # A restore: another database file put in its place.
    replacement = database.with_name("restored.sqlite3")
    replacement.write_bytes(b"SQLite format 3\x00restored")
    os.replace(replacement, database)

    again = JobCheckpointStore.beside(database)
    assert again.load("fingerprint") is None
    assert again.notices and "another copy of the library database" in again.notices[0]


def test_a_continued_checkpoint_whose_next_place_failed_is_never_offered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _database(tmp_path)
    store = JobCheckpointStore.beside(database)
    told: list[str] = []
    store.notify = told.append
    first = make_checkpoint("fingerprint", [f"{index}.mp3" for index in range(6, 10)], total=10)
    assert store.save(first)
    # Continue starts from it (marked first), then the job pauses again later.
    assert store.mark_in_use(first)
    later = make_checkpoint("fingerprint", ["8.mp3", "9.mp3"], total=10)

    def refuse(_source: object, _target: object) -> None:
        raise PermissionError(13, "refused")

    monkeypatch.setattr(module.os, "replace", refuse)
    monkeypatch.setattr(module.Path, "unlink", lambda *_args, **_kwargs: _refused())
    assert not store.save(later)
    monkeypatch.undo()

    assert told and "couldn't save where this job paused" in told[0]
    assert "until you close the window" in told[0]
    # This session still continues from the later place.
    assert store.load("fingerprint") == later

    restarted = JobCheckpointStore.beside(database)
    assert restarted.load("fingerprint") is None
    assert restarted.notices and "was continued after it paused" in restarted.notices[0]
    assert _set_aside(database)


def _refused() -> None:
    raise PermissionError(13, "refused")


def test_a_declined_continue_frees_its_checkpoint_again(tmp_path: Path) -> None:
    database = _database(tmp_path)
    store = JobCheckpointStore.beside(database)
    saved = make_checkpoint("library_delete", ["a.mp3"], total=3, details={"server": False})
    assert store.save(saved)
    assert store.mark_in_use(saved)
    store.release_in_use("library_delete")

    loaded = JobCheckpointStore.beside(database).load("library_delete")
    assert loaded is not None and loaded.remaining == ("a.mp3",)


def test_a_later_save_makes_an_old_marker_harmless(tmp_path: Path) -> None:
    database = _database(tmp_path)
    store = JobCheckpointStore.beside(database)
    first = make_checkpoint("fingerprint", ["a.mp3", "b.mp3"], total=2)
    store.save(first)
    store.mark_in_use(first)
    later = make_checkpoint("fingerprint", ["b.mp3"], total=2)
    assert store.save(later)

    loaded = JobCheckpointStore.beside(database).load("fingerprint")
    assert loaded is not None and loaded.remaining == ("b.mp3",)
    assert later.generation > first.generation


def test_a_continue_that_cannot_be_marked_removes_the_old_file_or_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _database(tmp_path)
    store = JobCheckpointStore.beside(database)
    saved = make_checkpoint("fingerprint", ["a.mp3"], total=1)
    store.save(saved)
    path = store.path_of("fingerprint")
    assert path is not None and path.exists()

    def refuse(_source: object, _target: object) -> None:
        raise PermissionError(13, "refused")

    monkeypatch.setattr(module.os, "replace", refuse)
    # No marker: the old file goes instead, so it can't be offered after a restart.
    assert store.mark_in_use(saved)
    assert not path.exists()

    store.save(saved)  # still refused: memory only
    monkeypatch.undo()
    store.save(saved)
    assert path.exists()
    monkeypatch.setattr(module.os, "replace", refuse)
    real_unlink = Path.unlink

    def unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == path:
            _refused()
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(module.Path, "unlink", unlink)
    told: list[str] = []
    store.notify = told.append
    assert not store.mark_in_use(saved)
    assert told and told[-1].startswith("Fingerprinting can't continue safely")
    assert "Nothing was changed" in told[-1]
