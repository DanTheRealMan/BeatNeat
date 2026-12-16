"""Competing writers must keep their files during a failed recovery or Undo."""

import errno
import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from tests.unit.application.test_pending_file_recovery import _cut
from tests.unit.application.test_review_0867w_no_links import no_hard_links

from beatneat.application import database_maintenance as maintenance
from beatneat.application import file_recovery
from beatneat.application import metadata_mutation as mutation
from beatneat.application.database_retention import (
    DatabaseRetentionError,
    DatabaseRetentionService,
)
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.interrupted_stage import set_aside_interrupted_stage
from beatneat.db.engine import create_database, create_session_factory
from beatneat.filesystem import no_replace

__all__ = ["no_hard_links"]


@pytest.mark.parametrize(
    ("platform", "primitive", "flag"), [("linux", "renameat2", 1), ("darwin", "renameatx_np", 4)]
)
def test_no_replace_uses_the_open_directories_on_both_platforms(
    monkeypatch, platform, primitive, flag
):
    rename = Mock(return_value=0)
    native = SimpleNamespace(**{primitive: rename})
    monkeypatch.setattr(no_replace.ctypes, "CDLL", lambda *_a, **_kw: native)
    no_replace.move_posix(Path("file"), Path("file"), platform, src_dir_fd=12, dst_dir_fd=34)
    rename.assert_called_once_with(12, b"file", 34, b"file", flag)


@pytest.mark.parametrize("unsafe", [Path(".."), Path("a/b"), Path("/absolute")])
def test_a_descriptor_relative_move_cannot_escape_its_open_directories(monkeypatch, unsafe):
    native = Mock()
    monkeypatch.setattr(no_replace.ctypes, "CDLL", lambda *_a, **_kw: native)
    for old, new in [(unsafe, Path("file")), (Path("file"), unsafe)]:
        with pytest.raises(ValueError):
            no_replace.move_posix(old, new, "linux", src_dir_fd=12, dst_dir_fd=34)
    native.renameat2.assert_not_called()


@pytest.mark.parametrize("fail_publication", [False, True])
def test_undo_cannot_replace_a_successor_to_its_exclusive_claim(
    tmp_path, no_hard_links, monkeypatch, fail_publication
):
    """Another writer takes the name after the placeholder is closed, before publication."""
    backup, destination = tmp_path / "backup.mp3", tmp_path / "copy.mp3"
    backup.write_bytes(b"original")
    outsider = tmp_path / "incoming.mp3"
    outsider.write_bytes(b"another writer's file")
    replace = os.replace

    def competed(source, target):
        if target == destination and outsider.exists():
            replace(outsider, destination)
            if fail_publication:
                raise OSError(errno.EIO, "publication failed")
        replace(source, target)

    monkeypatch.setattr(no_hard_links, "replace", competed)
    with suppress(OSError, mutation.MetadataMutationError):
        mutation._durable_copy(backup, destination)
    assert backup.read_bytes() == b"original"
    # A no-replace move can also publish directly, without any placeholder.
    remaining = outsider if outsider.exists() else destination
    assert remaining.exists() and remaining.read_bytes() == b"another writer's file"


def test_a_failed_stage_copy_does_not_remove_a_replacement(tmp_path, monkeypatch):
    """A failed write closes its partial copy. Another file appears before cleanup."""
    staged = tmp_path / ".song.mp3.stage.mp3"
    staged.write_bytes(b"unfinished bytes")
    root = tmp_path / "backups"
    operation = "a" * 32
    destination = root / "interrupted-stage" / operation / "song.mp3.stage.mp3"
    outsider = tmp_path / "incoming"
    outsider.write_bytes(b"another writer's file")
    real_open = Path.open

    def intercept(path, *args, **kwargs):
        stream = real_open(path, *args, **kwargs)
        if path == destination and stream.writable():
            close = stream.close

            def close_and_replace():
                close()
                if outsider.exists():
                    os.replace(outsider, destination)

            monkeypatch.setattr(stream, "close", close_and_replace)
        return stream

    def full(source, target, length):
        target.write(source.read(4))
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "open", intercept)
    monkeypatch.setattr("shutil.copyfileobj", full)
    assert not set_aside_interrupted_stage(
        staged=staged,
        backup_root=root,
        operation_id=operation,
        manifest_id="b" * 64,
        source=tmp_path / "song.mp3",
        reason="not_larger_than_source",
        remove=remove_verified_file_by_handle,
    )
    assert staged.read_bytes() == b"unfinished bytes"
    assert not outsider.exists()
    assert destination.exists() and destination.read_bytes() == b"another writer's file"


def test_no_links_tries_the_native_exclusive_move_before_copying(
    tmp_path, monkeypatch, no_hard_links
):
    staged = tmp_path / "input.tmp"
    staged.write_bytes(b"finished")
    target = tmp_path / "final"
    moves = []

    def native(source, destination, platform):
        moves.append((source, destination))
        assert not destination.exists()
        source.rename(destination)

    monkeypatch.setattr(maintenance, "move_posix", native)
    maintenance.publish_new_file(staged, target)
    assert moves == [(staged, target)]
    assert target.read_bytes() == b"finished" and not staged.exists()


@pytest.mark.parametrize("failure", ["corruption", "full", "successor"])
def test_final_copy_is_verified_and_only_its_own_failed_file_is_removed(
    tmp_path, monkeypatch, no_hard_links, failure
):
    staged = tmp_path / "input.tmp"
    staged.write_bytes(b"complete")
    destination = tmp_path / "output"
    displaced = tmp_path / "held-open"
    outsider = b"someone else's file"
    claim = os.open

    def compete(path, flags, *args, **kwargs):
        if failure == "successor" and path == destination and flags & os.O_EXCL:
            # Model a POSIX rename away after opening, even on Windows.
            descriptor = claim(displaced, flags, *args, **kwargs)
            destination.write_bytes(outsider)
            return descriptor
        return claim(path, flags, *args, **kwargs)

    def flush(descriptor):
        if failure == "corruption":
            os.lseek(descriptor, 0, os.SEEK_SET)
            os.write(descriptor, b"!")
        else:
            raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(no_hard_links, "open", compete)
    monkeypatch.setattr(no_hard_links, "fsync", flush)
    with pytest.raises(OSError) as error:
        maintenance.publish_new_file(staged, destination)
    assert staged.read_bytes() == b"complete"
    if failure == "successor":
        assert destination.read_bytes() == outsider
        assert str(destination) in str(error.value)
    else:
        assert not destination.exists()
        if failure == "full":
            assert error.value.errno == errno.ENOSPC


@pytest.mark.parametrize("slot", ["staged", "undo_safety"])
def test_a_short_final_copy_is_never_taken_for_the_song(tmp_path, monkeypatch, no_hard_links, slot):
    store, event, song = _cut(tmp_path, monkeypatch, undo=True)
    try:
        current = song.read_bytes()
        backup = Path(event.payload["backup"])
        original = backup.read_bytes()
        source = backup if slot == "staged" else song
        destination = Path(event.payload[slot])
        temporary = tmp_path / "intermediate.tmp"
        temporary.write_bytes(source.read_bytes())

        def stop(reader, writer, length):
            writer.write(reader.read(31))
            writer.flush()
            raise SystemExit("stopped in the middle of a copy")

        with monkeypatch.context() as patch:
            patch.setattr(shutil, "copyfileobj", stop)
            with pytest.raises(SystemExit):
                maintenance.publish_new_file(temporary, destination)
        assert destination.read_bytes() == source.read_bytes()[:31]
        assert file_recovery._assess_intent(event).staged == destination
        file_recovery.recover_file_transactions(store)
        head = store.load_transaction(event.operation_id)[-1]
        if os.name == "nt" or sys.platform == "linux":
            assert head.event_type == "RECOVERED_NOT_PROMOTED"
            assert not destination.exists()
            receipt = file_recovery.recorded_disposal(backup.parent.parent, event.operation_id)
            assert receipt is not None
            assert Path(receipt.recovery_path).read_bytes() == source.read_bytes()[:31]
        else:
            assert head.event_type == "RECOVERY_REQUIRED"
        assert song.read_bytes() == current
        assert backup.read_bytes() == original
    finally:
        store.session_factory.kw["bind"].dispose()


@pytest.mark.parametrize("same_size", [True, False])
def test_a_stranger_at_the_undo_stage_is_not_an_interrupted_copy(tmp_path, monkeypatch, same_size):
    store, event, song = _cut(tmp_path, monkeypatch, undo=True)
    try:
        current = song.read_bytes()
        backup = Path(event.payload["backup"]).read_bytes()
        outsider = b"!" * (len(backup) if same_size else 31)
        staged = Path(event.payload["staged"])
        staged.write_bytes(outsider)
        assert not file_recovery._assess_intent(event).not_promoted
        file_recovery.recover_file_transactions(store)
        assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERY_REQUIRED"
        assert song.read_bytes() == current
        assert staged.read_bytes() == outsider
    finally:
        store.session_factory.kw["bind"].dispose()


@pytest.mark.parametrize("slot", ["staged", "undo_safety"])
@pytest.mark.parametrize("same_bytes", [True, False])
def test_an_undo_copy_replaced_after_inspection_is_never_set_aside(
    tmp_path, monkeypatch, slot, same_bytes
):
    store, event, song = _cut(tmp_path, monkeypatch, undo=True)
    try:
        current = song.read_bytes()
        backup = Path(event.payload["backup"])
        partial = Path(event.payload[slot])
        partial.write_bytes((backup.read_bytes() if slot == "staged" else current)[:31])
        outsider = tmp_path / "other"
        other = partial.read_bytes() if same_bytes else b"!" * 31
        outsider.write_bytes(other)
        move = file_recovery.set_aside_interrupted_stage

        def replaced(**kwargs):
            outsider.replace(partial)
            return move(**kwargs)

        monkeypatch.setattr(file_recovery, "set_aside_interrupted_stage", replaced)
        file_recovery.recover_file_transactions(store)
        assert not outsider.exists()
        assert partial.read_bytes() == other
        assert not (backup.parent.parent / "interrupted-stage").exists()
        assert song.read_bytes() == current
        assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERY_REQUIRED"
    finally:
        store.session_factory.kw["bind"].dispose()


@pytest.mark.parametrize("failure", ["link", "rename"])
def test_undo_refuses_a_substitute_between_publication_methods(
    tmp_path, monkeypatch, no_hard_links, failure
):
    source = tmp_path / "original"
    target = tmp_path / "copy"
    source.write_bytes(b"authorised bytes")
    outsider = b"a stranger"
    incoming = tmp_path / "incoming"
    incoming.write_bytes(outsider)
    occupied = []

    def swap(staged, destination, *_args):
        occupied.append(staged)
        incoming.replace(staged)
        raise OSError(errno.ENOTSUP, "Operation not supported")

    if failure == "link":
        monkeypatch.setattr(no_hard_links, "link", swap)
    else:
        monkeypatch.setattr(maintenance, "move_posix", swap)
    with pytest.raises((OSError, mutation.MetadataMutationError)):
        mutation._durable_copy(source, target)
    assert not target.exists()
    assert occupied[0].read_bytes() == outsider
    assert source.read_bytes() == b"authorised bytes"


@pytest.mark.parametrize("compact", [False, True])
def test_database_copy_cleanup_cannot_remove_a_successor_to_the_validated_file(
    tmp_path, monkeypatch, compact
):
    database = tmp_path / "library.sqlite3"
    engine = create_database(database)
    destination = tmp_path / "copy.sqlite3"
    occupied = []
    incoming = tmp_path / "incoming"
    outsider = b"someone else's file"
    incoming.write_bytes(outsider)

    def swap(temporary, destination):
        occupied.append(temporary)
        incoming.replace(temporary)
        raise FileExistsError("Name occupied")

    try:
        monkeypatch.setattr(maintenance, "publish_new_file", swap)
        if compact:
            retention = DatabaseRetentionService(
                create_session_factory(engine), database_path=database, data_dir=tmp_path
            )
            with pytest.raises(DatabaseRetentionError, match="appeared"):
                retention.compact(destination)
        else:
            service = maintenance.DatabaseMaintenanceService(database, tmp_path)
            with pytest.raises(maintenance.DatabaseMaintenanceError, match="appeared"):
                service.create_backup(destination)
        assert not destination.exists()
        assert occupied[0].read_bytes() == outsider
    finally:
        engine.dispose()
