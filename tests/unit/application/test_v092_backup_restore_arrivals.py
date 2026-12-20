"""A mirror restore must leave a competing file at the exact name where it appeared."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from uuid import uuid4

import pytest
from tests.unit.application.test_duplicate_recycle import _record_current_path

from beatneat.application import backup_copies, duplicate_recycle
from beatneat.application.backup_copies import BackupCopy, restore_from_backup
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    RecoverableFileRemovalService,
    RemovalJournal,
)
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.engine import create_database, create_session_factory


@pytest.mark.parametrize(
    "arrival", ["occupied", "verification", "timestamp", "publication", "cleanup", "target"]
)
def test_mirror_restore_preserves_a_competing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrival: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    target = tmp_path / "song.mp3"
    original = b"approved"
    target.write_bytes(original)
    _record_current_path(factory, target)
    events = DuplicateRecoveryEventStore(factory)
    removal = RemovalJournal(events, operation_id=uuid4().hex, kind="library_delete", source=target)
    removal.complete(
        RecoverableFileRemovalService(factory).remove(
            path=target, recovery_directory=tmp_path / "recovery", journal=removal
        )
    )
    mirror = tmp_path / "mirror.mp3"
    mirror.write_bytes(original)
    os.utime(mirror, (1_600_000_000, 1_600_000_000))
    proof = BackupCopy(
        str(mirror),
        str(tmp_path),
        len(original),
        mirror.stat().st_mtime_ns,
        hashlib.sha256(original).hexdigest(),
        "size_and_sha256",
    )
    # Even byte-identical content in an already occupied stage was never ours to delete.
    other = original if arrival == "occupied" else b"stranger"
    stage: Path | None = None
    stamp = 0

    def exchange(path: Path) -> None:
        nonlocal stamp
        stamp = path.stat().st_mtime_ns
        replacement = tmp_path / "other.tmp"
        replacement.write_bytes(other)
        os.utime(replacement, ns=(stamp, stamp))
        os.replace(replacement, path)

    write = duplicate_recycle._copy_from_stable_handle
    verify = backup_copies._copy_verified
    present = backup_copies.path_present

    def write_stage(source: Path, destination: Path) -> None:
        write(source, destination)
        if arrival == "verification":
            exchange(destination)

    def copy_stage(source: Path, destination: Path) -> str:
        nonlocal stage
        stage = destination
        if arrival == "occupied":
            destination.write_bytes(other)
        digest = verify(source, destination)
        if arrival == "timestamp":
            exchange(destination)
        return digest

    def before_publication(path: Path) -> bool:
        if path == target and stage is not None:
            if arrival in {"publication", "cleanup"}:
                exchange(stage)
            if arrival in {"cleanup", "target"}:
                target.write_bytes(b"another song")
        return present(path)

    monkeypatch.setattr(duplicate_recycle, "_copy_from_stable_handle", write_stage)
    monkeypatch.setattr(backup_copies, "_copy_verified", copy_stage)
    monkeypatch.setattr(backup_copies, "path_present", before_publication)
    with pytest.raises(DuplicateRecycleError):
        restore_from_backup(factory, operation_id=removal.operation_id, copy=proof)

    assert stage is not None
    assert events.list_recent(limit=1)[0].event_type == "FAILED"
    assert mirror.read_bytes() == original
    assert mirror.stat().st_mtime_ns == proof.modified_time_ns
    if arrival in {"cleanup", "target"}:
        assert target.read_bytes() == b"another song"
    else:
        assert not target.exists()
    if arrival == "target":
        assert not stage.exists()
    else:
        assert stage.read_bytes() == other
        if stamp:
            assert stage.stat().st_mtime_ns == stamp


@pytest.mark.parametrize("from_mirror", [False, True])
def test_a_restore_that_breaks_off_leaves_no_half_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, from_mirror: bool
) -> None:
    """For example a full disk. The hidden part of a song beside the others helps nobody."""
    import errno
    import shutil

    from tests.unit.application.test_v0773_rename_onto_removed_copy import _restore_receipt

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    target = tmp_path / "library" / "song.mp3"
    target.parent.mkdir()
    target.write_bytes(b"approved")
    _record_current_path(factory, target)
    removed = RecoverableFileRemovalService(factory).remove(
        path=target, recovery_directory=tmp_path / "recovery"
    )
    mirror = tmp_path / "mirror.mp3"
    mirror.write_bytes(b"approved")

    def broken(source: object, output: object, length: int = 0) -> None:
        output.write(b"appr")  # type: ignore[attr-defined]
        raise OSError(errno.ENOSPC, "No space left")

    monkeypatch.setattr(shutil, "copyfileobj", broken)
    if from_mirror:
        with pytest.raises(OSError):
            duplicate_recycle._copy_from_stable_handle(mirror, target.with_name(".part.restore"))
    else:
        with pytest.raises(DuplicateRecycleError):
            duplicate_recycle.DuplicateRecycleService(factory).restore(_restore_receipt(removed))
    assert list(target.parent.iterdir()) == []
