"""Artwork verifies a version by bytes and time when a share cannot identify a file."""

from __future__ import annotations

import hashlib
import itertools
import os
from dataclasses import replace
from pathlib import Path

import pytest
from tests.unit.application import test_artwork_mutation as covers

from beatneat.application import artwork_mutation as artwork
from beatneat.application import artwork_recovery as recovery
from beatneat.application.exact_files import Opened


def _drive(patch: pytest.MonkeyPatch, mode: str, *files: Path) -> None:
    """Vary IDs only on these synthetic objects, including already-open handles."""
    watched = {(file.stat().st_dev, file.stat().st_ino) for file in files}
    ids = itertools.count(100)
    fstat, lstat = os.fstat, Path.lstat

    def observe(info: os.stat_result) -> os.stat_result:
        if (info.st_dev, info.st_ino) not in watched:
            return info
        fields = {key: getattr(info, key) for key in dir(info) if key.startswith("st_")}
        values = list(info)
        fields["st_ino"] = values[1] = 0 if mode == "missing" else next(ids)
        return os.stat_result(values, fields)

    patch.setattr(os, "fstat", lambda fd: observe(fstat(fd)))
    patch.setattr(Path, "lstat", lambda path: observe(lstat(path)))


def _write_at(path: Path, data: bytes, mtime: int) -> None:
    path.write_bytes(data)
    os.utime(path, ns=(mtime, mtime))


@pytest.mark.parametrize("mode", ["missing", "changing"])
def test_reuse_the_open_source_for_both_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    source = tmp_path / "song.mp3"
    source.write_bytes(b"original")
    expected = artwork._identity(source)
    _drive(monkeypatch, mode, source)
    assert artwork._identity(source).data == expected.data
    fd = artwork._open_stable_source_handle(source)
    try:
        assert artwork._identity_from_open_handle(source, fd).data == expected.data
        for name in ("backup", "stage"):
            copy = tmp_path / name
            artwork._copy_from_open_handle(source, fd, copy)
            assert artwork._identity(copy).data == expected.data
    finally:
        os.close(fd)


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("difference", ["none", "bytes", "time"])
@pytest.mark.parametrize("operation", ["read", "copy", "open", "identity"])
def test_bind_the_open_handle_to_the_named_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, difference: str, operation: str
) -> None:
    opened, named, copy = tmp_path / "opened", tmp_path / "named", tmp_path / "copy"
    opened.write_bytes(b"original")
    at = opened.stat().st_mtime_ns
    named_data = b"external" if difference == "bytes" else b"original"
    _write_at(named, named_data, at + (2_000_000_000 if difference == "time" else 0))
    _drive(monkeypatch, mode, opened, named)

    def use(descriptor: int) -> str:
        fd = Opened(descriptor)
        if operation == "read":
            return artwork._identity_from_open_handle(named, fd).sha256
        if operation == "copy":
            artwork._copy_from_open_handle(named, fd, copy)
            return hashlib.sha256(copy.read_bytes()).hexdigest()

        # The first open races a rename. A fresh read must see the actual name.
        normal_open = os.open

        def open_previous(path: Path, flags: int) -> int:
            assert path == named
            monkeypatch.setattr(os, "open", normal_open)
            return os.dup(fd)

        monkeypatch.setattr(os, "open", open_previous)
        if operation == "identity":
            return artwork._identity(named).sha256
        with os.fdopen(artwork._open_stable_source_handle(named), "rb") as verified:
            return hashlib.file_digest(verified, "sha256").hexdigest()

    with opened.open("rb") as stream:
        if difference == "none":
            assert use(stream.fileno()) == hashlib.sha256(b"original").hexdigest()
        else:
            with pytest.raises(artwork.ArtworkMutationError):
                use(stream.fileno())
            assert not copy.exists()
    assert opened.read_bytes() == b"original"
    assert named.read_bytes() == named_data


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("target", ["source", "copy"])
def test_copy_refuses_a_late_same_length_save_with_the_old_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, target: str
) -> None:
    source, copy = tmp_path / "source", tmp_path / "copy"
    source.write_bytes(b"original")
    timestamp = source.stat().st_mtime_ns
    replacement = tmp_path / "other"
    _write_at(replacement, b"external", timestamp)
    _drive(monkeypatch, mode, source, replacement)
    flush = artwork._fsync_file

    def save_after_copy(path: Path) -> None:
        flush(path)
        if target == "source":
            _write_at(source, b"external", timestamp)
        else:
            replacement.replace(copy)

    monkeypatch.setattr(artwork, "_fsync_file", save_after_copy)
    with pytest.raises(artwork.ArtworkMutationError):
        artwork._copy_from_stable_handle(source, copy)
    if target == "source":
        assert source.read_bytes() == b"external"
    else:
        assert source.read_bytes() == b"original"
        assert copy.read_bytes() == b"external"


def test_apply_handles_a_new_number_after_recording_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = covers._source_mp3(tmp_path / "music" / "song.mp3")
    executor, provenance, authorization, store = covers._authorized_executor(tmp_path, source)
    identity = artwork._identity
    original = identity(source)
    observed = replace(original, file_id=original.file_id + 1)

    def number_before_open(path: Path) -> artwork.FileIdentity:
        found = identity(path)
        return observed if path == source and found == original else found

    monkeypatch.setattr(artwork, "_identity", number_before_open)
    receipt = executor.apply(
        source=source,
        artwork=covers.EmbeddedArtwork(covers._PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    assert receipt.before == observed
    assert receipt.authorization == authorization
    assert identity(receipt.backup_path).data == original.data
    assert identity(source).data == receipt.after.data
    assert store.list_events(receipt.operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"


def test_rebuild_receipt_with_another_number_but_never_another_version(tmp_path: Path) -> None:
    source = covers._source_mp3(tmp_path / "music" / "song.mp3")
    executor, provenance, authorization, store = covers._authorized_executor(tmp_path, source)
    receipt = executor.apply(
        source=source,
        artwork=covers.EmbeddedArtwork(covers._PNG, "image/png"),
        backup_directory=tmp_path / "backups",
        provenance=provenance,
        authorization=authorization,
    )
    covers._finalize_projection(store, receipt.operation_id)
    committed = store.list_events(receipt.operation_id)[-1]
    replacement = source.with_suffix(".copy")
    data = source.read_bytes()
    stamp = receipt.after.modified_time_ns
    _write_at(replacement, data, stamp)
    replacement.replace(source)
    rebuilt = artwork.receipt_from_committed_event(committed)
    assert rebuilt.after == receipt.after
    assert rebuilt.authorization == authorization
    for changed, when in ((data, stamp + 2_000_000_000), (data[:-1] + b"!", stamp)):
        _write_at(source, changed, when)
        with pytest.raises(artwork.ArtworkMutationError, match="source"):
            artwork.receipt_from_committed_event(committed)
        assert source.read_bytes() == changed


@pytest.mark.parametrize("mode", ["missing", "changing"])
@pytest.mark.parametrize("difference", ["none", "bytes", "time"])
def test_recovery_removes_only_the_recorded_stage_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, difference: str
) -> None:
    stage = tmp_path / "stage"
    stage.write_bytes(b"prepared")
    expected = artwork._identity(stage)
    _drive(monkeypatch, mode, stage)
    observe = recovery._identity

    def edit_before_removal(path: Path) -> artwork.FileIdentity:
        found = observe(path)
        if difference == "bytes":
            _write_at(path, b"external", expected.modified_time_ns)
        elif difference == "time":
            _write_at(path, b"prepared", expected.modified_time_ns + 2_000_000_000)
        return found

    monkeypatch.setattr(recovery, "_identity", edit_before_removal)
    if difference == "none":
        assert recovery._remove_verified_stage(stage, expected)
        assert not stage.exists()
    else:
        assert not recovery._remove_verified_stage(stage, expected)
        assert stage.read_bytes() == (b"external" if difference == "bytes" else b"prepared")
