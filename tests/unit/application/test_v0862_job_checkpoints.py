"""0.8.62: a paused desktop job's exact remaining work is kept on disk.

Pause keeps the progress on disk and survives a restart. The store keeps one
checkpoint per job beside the database, written atomically, and a copied or damaged one is never
mistaken for this library's. Synthetic paths only.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from beatneat.application.job_checkpoints import (
    FOLDER_NAME,
    JobCheckpointStore,
    make_checkpoint,
)


def _store(tmp_path: Path) -> JobCheckpointStore:
    database = tmp_path / "library" / "inventory.sqlite3"
    database.parent.mkdir(parents=True)
    database.write_bytes(b"")  # the database file: a checkpoint is bound to it
    return JobCheckpointStore.beside(database)


def test_a_checkpoint_survives_a_new_store_with_its_exact_scope_and_position(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    left = [str(tmp_path / "Music" / f"{index:03d}.mp3") for index in range(7, 10)]
    saved = make_checkpoint(
        "fingerprint",
        left,
        total=10,
        label="Fingerprinting",
        active_seconds=12.5,
        details={"automatic": False},
    )

    assert store.save(saved)
    assert (tmp_path / "library" / FOLDER_NAME / "fingerprint.json.gz").is_file()

    # A restart: a new store reads it back from disk.
    again = JobCheckpointStore.beside(tmp_path / "library" / "inventory.sqlite3")
    loaded = again.load("fingerprint")
    assert loaded is not None
    assert loaded.remaining == tuple(left)
    assert (loaded.done, loaded.total, loaded.left) == (7, 10, 3)
    assert loaded.active_seconds == pytest.approx(12.5)
    assert loaded.details == {"automatic": False}
    assert loaded.label == "Fingerprinting" and loaded.paused_at
    assert again.jobs() == ("fingerprint",)

    again.clear("fingerprint")
    assert again.load("fingerprint") is None
    assert JobCheckpointStore.beside(tmp_path / "library" / "inventory.sqlite3").jobs() == ()


def test_the_position_is_the_whole_scope_less_what_is_left(tmp_path: Path) -> None:
    checkpoint = make_checkpoint("identification", ["a", "b"], total=5)
    assert (checkpoint.done, checkpoint.total) == (3, 5)
    # A scope smaller than what is left is never negative.
    assert make_checkpoint("identification", ["a", "b"], total=1).done == 0
    assert make_checkpoint("identification", ["a"], total=None).total == 1


def test_another_databases_checkpoint_is_not_continued(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.save(make_checkpoint("fingerprint", ["x.mp3"], total=2))
    copied = tmp_path / "copy"
    (copied / FOLDER_NAME).mkdir(parents=True)
    source = tmp_path / "library" / FOLDER_NAME / "fingerprint.json.gz"
    (copied / FOLDER_NAME / "fingerprint.json.gz").write_bytes(source.read_bytes())

    assert JobCheckpointStore.beside(copied / "inventory.sqlite3").load("fingerprint") is None


# Named cases, and gzip without a time stamp: the parallel workers must collect the same ids.
@pytest.mark.parametrize(
    "content",
    [
        b"not gzip",
        gzip.compress(b"not json", mtime=0),
        gzip.compress(json.dumps({"version": 99, "job": "fingerprint"}).encode(), mtime=0),
        gzip.compress(
            json.dumps(
                {"version": 1, "job": "fingerprint", "remaining": [], "done": 0, "total": 0}
            ).encode(),
            mtime=0,
        ),
    ],
    ids=["not-gzip", "not-json", "another-version", "nothing-left"],
)
def test_a_damaged_checkpoint_is_ignored(tmp_path: Path, content: bytes) -> None:
    store = _store(tmp_path)
    folder = tmp_path / "library" / FOLDER_NAME
    folder.mkdir()
    (folder / "fingerprint.json.gz").write_bytes(content)

    assert store.load("fingerprint") is None


def test_an_in_memory_database_keeps_the_checkpoint_for_the_session_only(
    tmp_path: Path,
) -> None:
    store = JobCheckpointStore.beside(None)
    assert not store.durable
    assert not store.save(make_checkpoint("fingerprint", ["a.mp3"], total=3))
    loaded = store.load("fingerprint")
    assert loaded is not None and loaded.remaining == ("a.mp3",)
    assert JobCheckpointStore.beside(None).load("fingerprint") is None


def test_saving_nothing_left_clears_it_and_bad_names_are_refused(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.save(make_checkpoint("fingerprint", ["a.mp3"], total=1))
    store.save(make_checkpoint("fingerprint", [], total=1))
    assert store.load("fingerprint") is None
    with pytest.raises(ValueError, match="Not a job name"):
        store.load("../outside")


def test_a_failed_write_leaves_no_temporary_file_and_keeps_the_session_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    import beatneat.application.job_checkpoints as module

    def refuse(_source: object, _target: object) -> None:
        raise PermissionError("held")

    monkeypatch.setattr(module.os, "replace", refuse)
    assert not store.save(make_checkpoint("fingerprint", ["a.mp3"], total=2))
    folder = tmp_path / "library" / FOLDER_NAME
    assert not any(folder.glob("*.tmp"))
    loaded = store.load("fingerprint")
    assert loaded is not None and loaded.remaining == ("a.mp3",)
