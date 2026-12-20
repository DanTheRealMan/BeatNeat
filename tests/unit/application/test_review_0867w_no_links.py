"""Second review of T1059 (0.8.67): a music folder on a drive without hard links (Linux, macOS).

A USB drive with FAT or exFAT refuses ``os.link``, and so do some network mounts. Tags in place
need none: 0.8.65 writes them and puts them back there. Both tests are green on 0.8.65.
"""

import errno
import os
import types

import pytest
from tests.unit.application.test_v0865_apply_safety import (
    _apply,
    _complete_projection,
    _identity,
    _in_place_manifest,
)

from beatneat.application import database_maintenance
from beatneat.application import metadata_mutation as mutation


@pytest.fixture
def no_hard_links(monkeypatch):
    """A POSIX mount that offers neither hard links nor an exclusive rename."""

    def refuse(source, destination, **_kwargs):
        raise PermissionError(errno.EPERM, "Operation not permitted", str(source))

    def no_rename(*_args):
        raise OSError(errno.ENOTSUP, "No exclusive rename")

    posix = types.ModuleType("os")
    posix.__dict__.update(os.__dict__)
    posix.name = "posix"
    posix.link = refuse
    monkeypatch.setattr(mutation, "os", posix)
    monkeypatch.setattr(database_maintenance, "os", posix)
    monkeypatch.setattr(database_maintenance, "move_posix", no_rename)
    return posix


def test_tags_written_to_a_drive_without_hard_links_can_be_undone(tmp_path, no_hard_links):
    store, manifest, source = _in_place_manifest(tmp_path, "usb")
    original = source.read_bytes()
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    assert source.read_bytes() != original
    mutation.MetadataMutationExecutor(event_store=store).undo(receipt)
    assert source.read_bytes() == original


def test_a_failed_write_is_put_back_on_a_drive_without_hard_links(tmp_path, no_hard_links):
    source, backup = tmp_path / "song.mp3", tmp_path / "backup.mp3"
    source.write_bytes(b"the original")
    before = _identity(source)
    backup.write_bytes(source.read_bytes())
    source.write_bytes(b"the written file")
    assert mutation._restore_from_backup(
        source=source, backup=backup, before=before, current=_identity(source)
    )
    assert source.read_bytes() == b"the original"


def test_a_file_that_takes_the_name_meanwhile_stays(tmp_path, no_hard_links, monkeypatch):
    source, destination = tmp_path / "backup.mp3", tmp_path / "copy.mp3"
    source.write_bytes(b"the original")
    claim = no_hard_links.open

    def arrive(path, flags, *args, **kwargs):
        if path == destination and flags & os.O_EXCL:
            destination.write_bytes(b"another program's file")
        return claim(path, flags, *args, **kwargs)

    monkeypatch.setattr(no_hard_links, "open", arrive)
    with pytest.raises(FileExistsError):
        mutation._durable_copy(source, destination)
    assert destination.read_bytes() == b"another program's file"
    assert {path.name for path in tmp_path.iterdir()} == {"backup.mp3", "copy.mp3"}


def test_an_undo_that_can_make_no_copy_there_changes_nothing(tmp_path, no_hard_links, monkeypatch):
    """Not even the claimed name works. The Undo is refused at its first copy, with the reason."""
    store, manifest, source = _in_place_manifest(tmp_path, "usb")
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    written = source.read_bytes()
    claim = no_hard_links.open

    def read_only(path, flags, *args, **kwargs):
        if flags & os.O_EXCL and "undo" in os.fspath(path) and not str(path).endswith(".tmp"):
            raise OSError(errno.EROFS, "Read-only file system", os.fspath(path))
        return claim(path, flags, *args, **kwargs)

    monkeypatch.setattr(no_hard_links, "open", read_only)
    with pytest.raises(mutation.MetadataMutationError, match="Read-only file system"):
        mutation.MetadataMutationExecutor(event_store=store).undo(receipt)
    assert source.read_bytes() == written
    assert [path.name for path in source.parent.iterdir()] == [source.name]
