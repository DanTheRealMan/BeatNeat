"""0.8.65: a file write that meets a slow or busy share is finished, not half-written.

A delete the storage is still settling is not a failure, rollback checks compare a file's
bytes and never its modification time, brief sharing clashes on a copy are retried, and an
Undo that cannot finish records why.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK

import beatneat.application.metadata_mutation as mutation_module
import beatneat.application.removal_settling as settling_module
from beatneat.application.failure_detail import FAILURE_KEY
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenameMember,
    FilenameRenameService,
)
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
)
from beatneat.application.move_folders import MoveFolders
from beatneat.application.mutation_plan import (
    ManagedID3Values,
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
)
from beatneat.application.removal_settling import (
    DELETE_PENDING,
    SETTLE_DELAYS,
    SOURCE_REMOVAL_KEY,
    settle_removal,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository

WINDOWS_ONLY = pytest.mark.skipif(
    os.name != "nt",
    reason=(
        "A delete that stays pending while another program holds the file open is how "
        "Windows and SMB shares remove files; POSIX removes the name at once."
    ),
)
POSIX_ONLY = pytest.mark.skipif(
    os.name == "nt",
    reason="POSIX removes the name at once, while another program keeps reading the file.",
)


# --- A: a delete that is still settling ---------------------------------------------------


def test_the_look_is_repeated_until_the_name_disappears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = tmp_path / "Old Name.mp3"
    looks = iter([True, True, True, False])
    waits: list[float] = []
    monkeypatch.setattr(Path, "exists", lambda _self, **_kw: next(looks))
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=waits.append))

    assert settle_removal(gone) == "gone"
    assert waits == list(SETTLE_DELAYS[:3])


def test_the_looks_take_about_five_seconds_in_all() -> None:
    assert sum(SETTLE_DELAYS) == pytest.approx(5.0)
    assert list(SETTLE_DELAYS) == sorted(SETTLE_DELAYS)


@pytest.mark.parametrize("refusal", ["posix", "windows 5", "windows 303"])
def test_a_name_still_listed_that_cannot_be_opened_is_a_pending_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    lingering = tmp_path / "Old Name.mp3"
    lingering.write_bytes(b"still listed")
    waits: list[float] = []
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=waits.append))
    _refuse_the_look(monkeypatch, refusal, lingering)

    assert settle_removal(lingering) == "delete_pending"
    assert waits == list(SETTLE_DELAYS)


def test_a_name_still_listed_that_opens_was_not_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    present = tmp_path / "Old Name.mp3"
    present.write_bytes(b"still here")
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))

    assert settle_removal(present) == "present"


def test_on_windows_a_file_that_opens_for_its_attributes_was_not_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another program holds the file sharing nothing: an ordinary open is refused, as for a
    pending delete, and with the same error (the C runtime's errno 13, no Windows code). The
    look on Windows never makes one: it opens only the attributes, which a held file allows."""

    held = tmp_path / "Old Name.mp3"
    held.write_bytes(b"still here")
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))

    def sharing_violation(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(settling_module.os, "open", sharing_violation)
    monkeypatch.setattr(settling_module, "_WINDOWS", True)
    monkeypatch.setattr(settling_module, "_open_attributes", lambda _path: 0)

    assert settle_removal(held) == "present"


@WINDOWS_ONLY
def test_a_file_another_program_holds_sharing_nothing_was_not_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new file at the old name, held by the program writing it (a sync tool, a restore)
    without sharing anything: it is still there, never a pending delete."""

    held = tmp_path / "Still Here.mp3"
    held.write_bytes(b"still here, opened exclusively by another program")
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))

    with _held_open_by_another_program(held, share=0):
        with pytest.raises(PermissionError):  # an ordinary open is refused
            held.read_bytes()
        assert settle_removal(held) == "present"
    assert held.read_bytes().startswith(b"still here")


@WINDOWS_ONLY
def test_the_attribute_look_tells_a_held_file_from_a_pending_delete(tmp_path: Path) -> None:
    held = tmp_path / "Held.mp3"
    held.write_bytes(b"still here, opened exclusively by another program")
    with _held_open_by_another_program(held, share=0):
        assert settling_module._open_attributes(held) == 0

    pending = tmp_path / "Pending.mp3"
    pending.write_bytes(b"deleted while a media server reads it")
    with _held_open_sharing_delete(pending):
        assert remove_verified_file_by_handle(pending, lambda _descriptor: True)
        assert pending.exists()  # still listed: its delete is pending
        assert settling_module._open_attributes(pending) in {5, 303}
    assert settling_module._open_attributes(pending) in {2, 3}


def test_a_rename_whose_old_name_lingers_for_a_moment_is_committed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _move_manifest(tmp_path, "lingering-name")
    waits: list[float] = []
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=waits.append))
    real_exists = Path.exists
    lies = {"left": 3}

    def lingering(self: Path, **kwargs: object) -> bool:
        actual = real_exists(self, **kwargs)  # type: ignore[arg-type]
        if self == source and not actual and manifest.target_path.is_file() and lies["left"]:
            lies["left"] -= 1
            return True
        return actual

    monkeypatch.setattr(Path, "exists", lingering)

    receipt = _apply(store, manifest)

    assert lies["left"] == 0
    assert waits == list(SETTLE_DELAYS[:3])
    events = store.load_transaction(receipt.operation_id)
    assert events[-1].event_type == "FILESYSTEM_COMMITTED"
    assert SOURCE_REMOVAL_KEY not in events[-1].payload
    assert not real_exists(source)
    assert manifest.target_path.is_file()


@pytest.mark.parametrize("refusal", ["posix", "windows 303"])
def test_a_rename_whose_old_name_stays_listed_but_unopenable_is_committed_with_a_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refusal: str
) -> None:
    store, manifest, source = _move_manifest(tmp_path, "pending-delete")
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    real_exists = Path.exists

    def still_listed(self: Path, **kwargs: object) -> bool:
        actual = real_exists(self, **kwargs)  # type: ignore[arg-type]
        return True if self == source and not actual else actual

    monkeypatch.setattr(Path, "exists", still_listed)
    _refuse_the_look(monkeypatch, refusal, source, once_gone=True)

    receipt = _apply(store, manifest)
    monkeypatch.setattr(Path, "exists", real_exists)
    _complete_projection(store, receipt.operation_id)

    events = store.load_transaction(receipt.operation_id)
    assert [event.event_type for event in events][-4:] == [
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    ]
    assert events[-1].payload[SOURCE_REMOVAL_KEY] == DELETE_PENDING
    assert manifest.target_path.is_file()


def test_a_rename_whose_original_is_still_there_fails_and_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _move_manifest(tmp_path, "never-removed")
    original = source.read_bytes()
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    retire = mutation_module.exact_files.retire

    def keep_the_source(path, *args, **kwargs):
        if path != source:
            retire(path, *args, **kwargs)

    monkeypatch.setattr(mutation_module.exact_files, "retire", keep_the_source)

    with pytest.raises(MetadataMutationError, match="source removal did not complete"):
        _apply(store, manifest)

    assert source.read_bytes() == original
    assert not manifest.target_path.exists()
    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"


def test_a_file_another_program_saved_at_the_old_name_is_never_replaced_by_the_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.65 review: the original was removed, then another program saved a new file at the
    old name before the look. The Apply rolls back, and its restore replaced that file with the
    original once it was let go. Now it is left as it is, the original stays in its backup and
    the Apply needs recovery, with the reason."""

    store, manifest, source = _move_manifest(tmp_path, "old-name-taken")
    original = source.read_bytes()
    another_programs_file = b"ID3 a new file another program saved under the old name"
    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    retire = mutation_module.exact_files.retire

    def another_program_saves_there(path, *args, **kwargs):
        retire(path, *args, **kwargs)
        if path == source:
            path.write_bytes(another_programs_file)

    monkeypatch.setattr(mutation_module.exact_files, "retire", another_program_saves_there)

    with pytest.raises(MetadataMutationError, match="source removal did not complete"):
        _apply(store, manifest)

    # Before, the rollback put the original over the other program's file.
    assert source.read_bytes() == another_programs_file
    head = store.list_recent(limit=1)[0]
    assert head.event_type == "RECOVERY_REQUIRED"
    assert head.payload[FAILURE_KEY]["reason"] == mutation_module.OLD_NAME_TAKEN
    assert Path(str(head.payload["backup"])).read_bytes() == original


def test_the_journal_refuses_an_unknown_source_removal_note(tmp_path: Path) -> None:
    store, manifest, _source = _move_manifest(tmp_path, "unknown-note")
    receipt = _apply(store, manifest)
    latest = store.load_transaction(receipt.operation_id)[-1]

    with pytest.raises(ValueError, match="unknown source removal note"):
        store.append(
            operation_id=receipt.operation_id,
            transaction_kind="file_apply",
            event_type="PROJECTION_INTENT",
            payload={**latest.payload, SOURCE_REMOVAL_KEY: "guessed"},
        )


@WINDOWS_ONLY
def test_an_apply_commits_while_another_program_still_holds_the_original_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The NAS case on a local folder: the delete is accepted, but the name stays listed
    until the other program closes the file (the delete is applied to the file, as a share
    does, not to its name)."""

    store, manifest, source = _move_manifest(tmp_path, "held-open")
    monkeypatch.setattr(settling_module, "SETTLE_DELAYS", (0.01, 0.01, 0.01))
    with _held_open_sharing_delete(source):
        receipt = _apply(store, manifest)
        events = store.load_transaction(receipt.operation_id)
        assert events[-1].event_type == "FILESYSTEM_COMMITTED"
        assert events[-1].payload[SOURCE_REMOVAL_KEY] == DELETE_PENDING
        assert source.exists()  # still listed: its delete is pending

    assert not source.exists()
    assert manifest.target_path.is_file()


@WINDOWS_ONLY
def test_a_filename_rename_accepts_an_original_whose_delete_is_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settling_module, "SETTLE_DELAYS", (0.01, 0.01, 0.01))
    source = tmp_path / "library" / "Old Name.mp3"
    _write_source(source)
    original = source.read_bytes()
    target = source.with_name("New Name.mp3")
    move = FilenameRenameMember(
        source=_identity(source), target_path=target, library_root=source.parent.resolve()
    )

    with _held_open_sharing_delete(source):
        FilenameRenameService._move_member(
            move,
            operation_id=uuid5(NAMESPACE_URL, "r").hex,
            folders=MoveFolders([source.parent]),
        )
        assert source.exists()

    assert not source.exists()
    assert target.read_bytes() == original


def test_a_filename_rename_whose_original_is_still_there_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import beatneat.application.filename_rename as rename_module

    monkeypatch.setattr(settling_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    monkeypatch.setattr(rename_module, "_remove_verified_source", lambda *_a, **_k: None)
    source = tmp_path / "library" / "Old Name.mp3"
    _write_source(source)
    move = FilenameRenameMember(
        source=_identity(source),
        target_path=source.with_name("New Name.mp3"),
        library_root=source.parent.resolve(),
    )

    with pytest.raises(FilenameRenameError) as refused:
        FilenameRenameService._move_member(
            move,
            operation_id=uuid5(NAMESPACE_URL, "s").hex,
            folders=MoveFolders([source.parent]),
        )

    assert "source removal did not complete" in str(refused.value.__cause__)
    assert source.is_file()


@POSIX_ONLY
def test_on_posix_an_apply_commits_while_another_program_holds_the_original_open(
    tmp_path: Path,
) -> None:
    """The POSIX counterpart of the Windows test above, with a real open descriptor: the name
    goes at once while the other program keeps reading the original, so the Apply commits with
    no note."""

    store, manifest, source = _move_manifest(tmp_path, "held-open-posix")
    original = source.read_bytes()
    descriptor = os.open(source, os.O_RDONLY)
    try:
        receipt = _apply(store, manifest)
        events = store.load_transaction(receipt.operation_id)
        assert events[-1].event_type == "FILESYSTEM_COMMITTED"
        assert SOURCE_REMOVAL_KEY not in events[-1].payload
        assert not source.exists()
        assert os.read(descriptor, len(original) + 1) == original  # still reading the original
    finally:
        os.close(descriptor)
    assert manifest.target_path.is_file()


@POSIX_ONLY
def test_on_posix_a_filename_rename_finishes_while_another_program_holds_the_original_open(
    tmp_path: Path,
) -> None:
    source = tmp_path / "library" / "Old Name.mp3"
    _write_source(source)
    original = source.read_bytes()
    target = source.with_name("New Name.mp3")
    move = FilenameRenameMember(
        source=_identity(source), target_path=target, library_root=source.parent.resolve()
    )
    descriptor = os.open(source, os.O_RDONLY)
    try:
        FilenameRenameService._move_member(
            move,
            operation_id=uuid5(NAMESPACE_URL, "p").hex,
            folders=MoveFolders([source.parent]),
        )
        assert not source.exists()
        assert os.read(descriptor, len(original) + 1) == original
    finally:
        os.close(descriptor)
    assert target.read_bytes() == original


# --- B: rollback checks compare bytes, never modification times ------------------------------


def test_a_failed_rename_is_put_back_although_the_share_rounded_the_new_file_s_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _move_manifest(tmp_path, "rounded-rename")
    original = source.read_bytes()
    real_promote = mutation_module._promote_without_replace
    real_copy = mutation_module._durable_copy

    def promote_then_round(staged, target: Path) -> None:
        real_promote(staged, target)
        _round_to_the_whole_second(target)

    def copy_then_round(copy_source: Path, destination: Path) -> None:
        real_copy(copy_source, destination)
        _round_to_the_whole_second(destination)

    monkeypatch.setattr(mutation_module, "_promote_without_replace", promote_then_round)
    monkeypatch.setattr(mutation_module, "_durable_copy", copy_then_round)
    _fail_the_commit(store, monkeypatch, kind="file_apply")

    with pytest.raises(MetadataMutationError, match="Apply failed safely"):
        _apply(store, manifest)

    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"
    assert source.read_bytes() == original
    assert not manifest.target_path.exists()


def test_a_failed_write_in_place_is_put_back_although_the_share_rounded_its_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _in_place_manifest(tmp_path, "rounded-in-place")
    original = source.read_bytes()
    real_replace = mutation_module._replace_current_path_with_retry
    real_copy = mutation_module._durable_copy

    def replace_then_round(**kwargs: object) -> None:
        real_replace(**kwargs)  # type: ignore[arg-type]
        _round_to_the_whole_second(source)

    def copy_then_round(copy_source: Path, destination: Path) -> None:
        real_copy(copy_source, destination)
        _round_to_the_whole_second(destination)

    monkeypatch.setattr(mutation_module, "_replace_current_path_with_retry", replace_then_round)
    monkeypatch.setattr(mutation_module, "_durable_copy", copy_then_round)
    _fail_the_commit(store, monkeypatch, kind="file_apply")

    with pytest.raises(MetadataMutationError, match="Apply failed safely"):
        _apply(store, manifest)

    assert store.list_recent(limit=1)[0].event_type == "RECOVERED_NOT_PROMOTED"
    assert source.read_bytes() == original


@pytest.mark.parametrize("moved", [True, False], ids=["renamed", "in place"])
def test_a_failed_undo_leaves_the_written_file_although_the_share_rounded_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool
) -> None:
    store, manifest, source = (
        _move_manifest(tmp_path, "rounded-undo")
        if moved
        else _in_place_manifest(tmp_path, "rounded-undo")
    )
    executor = MetadataMutationExecutor(event_store=store)
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    written = manifest.target_path.read_bytes()
    # The share reports the written file's time rounded, and rounds every file Undo creates.
    _round_to_the_whole_second(manifest.target_path)
    real_promote = mutation_module._promote_without_replace
    real_copy = mutation_module._durable_copy

    def promote_then_round(staged, target: Path) -> None:
        real_promote(staged, target)
        _round_to_the_whole_second(target)

    def copy_then_round(copy_source: Path, destination: Path) -> None:
        real_copy(copy_source, destination)
        _round_to_the_whole_second(destination)

    monkeypatch.setattr(mutation_module, "_promote_without_replace", promote_then_round)
    monkeypatch.setattr(mutation_module, "_durable_copy", copy_then_round)
    _fail_the_commit(store, monkeypatch, kind="file_undo")

    with pytest.raises(MetadataMutationError, match="Undo failed safely"):
        executor.undo(receipt)

    latest = store.list_recent(limit=1)[0]
    assert (latest.transaction_kind, latest.event_type) == ("file_undo", "RECOVERED_NOT_PROMOTED")
    assert manifest.target_path.read_bytes() == written
    if moved:
        assert not source.exists()


# --- C: brief sharing violations on a copy are retried ---------------------------------------


@pytest.mark.parametrize("step", ["_fsync_file", "_publish_copy", "utime"])
def test_a_durable_copy_retries_a_brief_sharing_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    original = tmp_path / "backup" / "original.mp3"
    original.parent.mkdir()
    original.write_bytes(b"the exact original")
    destination = tmp_path / "library" / ".restored.mp3"
    waits: list[float] = []
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=waits.append))
    owner = mutation_module.os if step == "utime" else mutation_module
    real = getattr(owner, step)
    calls = {"count": 0}

    def busy_once(*args: object, **kwargs: object) -> object:
        calls["count"] += 1
        if calls["count"] == 1:
            raise PermissionError(13, "The process cannot access the file")
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, step, busy_once)

    mutation_module._durable_copy(original, destination)

    assert destination.read_bytes() == b"the exact original"
    assert waits == [0.05]
    assert [entry.name for entry in destination.parent.iterdir()] == [".restored.mp3"]


def test_a_durable_copy_that_stays_refused_still_fails_and_leaves_no_temporary_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = tmp_path / "original.mp3"
    original.write_bytes(b"the exact original")
    destination = tmp_path / "library" / ".restored.mp3"
    waits: list[float] = []
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=waits.append))

    def always_busy(_path: Path) -> None:
        raise PermissionError(13, "The process cannot access the file")

    monkeypatch.setattr(mutation_module, "_fsync_file", always_busy)

    with pytest.raises(PermissionError):
        mutation_module._durable_copy(original, destination)

    assert len(waits) == len(mutation_module._POST_PROMOTION_ACCESS_RETRY_DELAYS)
    assert list(destination.parent.iterdir()) == []


@pytest.mark.parametrize("moved", [True, False], ids=["renamed", "in place"])
def test_an_undo_finishes_when_its_first_flush_meets_a_file_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved: bool
) -> None:
    store, manifest, source = (
        _move_manifest(tmp_path, "busy-undo")
        if moved
        else _in_place_manifest(tmp_path, "busy-undo")
    )
    original = source.read_bytes()
    executor = MetadataMutationExecutor(event_store=store)
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    real_flush = mutation_module._fsync_file
    refused: list[Path] = []

    def busy_the_first_time(path: Path) -> None:
        if path not in refused:
            refused.append(path)
            raise PermissionError(13, "The process cannot access the file")
        real_flush(path)

    monkeypatch.setattr(mutation_module, "_fsync_file", busy_the_first_time)

    undone = executor.undo(receipt)

    assert refused  # every flush was refused once and retried
    assert store.load_transaction(undone.operation_id)[-1].event_type == "FILESYSTEM_COMMITTED"
    assert source.read_bytes() == original
    if moved:
        assert not manifest.target_path.exists()


def test_an_undo_in_place_retries_a_replace_refused_while_the_file_is_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _in_place_manifest(tmp_path, "busy-replace")
    original = source.read_bytes()
    executor = MetadataMutationExecutor(event_store=store)
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    real_replace = mutation_module.exact_files.replace
    refusals = {"left": 2}

    def busy_twice(staged: object, target: object, **proof) -> None:
        if Path(str(target)) == source and ".undo-stage" in str(staged) and refusals["left"]:
            refusals["left"] -= 1
            raise PermissionError(13, "The process cannot access the file")
        real_replace(staged, target, **proof)  # type: ignore[arg-type]

    monkeypatch.setattr(mutation_module.exact_files, "replace", busy_twice)

    executor.undo(receipt)

    assert refusals["left"] == 0
    assert source.read_bytes() == original


def test_an_undo_in_place_stops_when_the_file_changed_while_it_waited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _in_place_manifest(tmp_path, "changed-while-waiting")
    executor = MetadataMutationExecutor(event_store=store)
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=lambda _delay: None))
    real_replace = mutation_module.exact_files.replace
    someone_else_s_bytes = bytes([0xFF, 0xFB, 0x90, 0x64]) + b"written by another program"

    def busy_then_changed(staged: object, target: object, **proof) -> None:
        if (
            Path(str(target)) == source
            and ".undo-stage" in str(staged)
            and source.read_bytes() != someone_else_s_bytes
        ):
            source.write_bytes(someone_else_s_bytes)
            raise PermissionError(13, "The process cannot access the file")
        real_replace(staged, target, **proof)  # type: ignore[arg-type]

    monkeypatch.setattr(mutation_module.exact_files, "replace", busy_then_changed)

    with pytest.raises(MetadataMutationError, match="changed while Undo was waiting"):
        executor.undo(receipt)

    # Another program's bytes are never replaced: the file is left for recovery to look at.
    assert source.read_bytes() == someone_else_s_bytes
    assert store.list_recent(limit=1)[0].event_type == "RECOVERY_REQUIRED"


def test_an_undo_in_place_reads_the_file_again_after_each_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The program that held the file (why the replace was refused) saves it during Undo's
    last wait. Undo read the file before that wait and replaced the save with the original;
    it now reads both files again after each wait, right before the next replace."""

    written = tmp_path / "Song.mp3"
    written.write_bytes(b"the bytes the Apply wrote")
    staged = tmp_path / "staged" / "Song.mp3"
    staged.parent.mkdir()
    staged.write_bytes(b"the original bytes")
    expected_current = mutation_module._identity(written)
    expected_staged = mutation_module._identity(staged)
    real_replace = mutation_module.exact_files.replace
    refusals = {"left": 4}
    waits: list[float] = []

    def in_use(source: object, destination: object, **proof) -> None:
        if refusals["left"]:
            refusals["left"] -= 1
            raise PermissionError(13, "The process cannot access the file")
        real_replace(source, destination, **proof)  # type: ignore[arg-type]

    def wait(delay: float) -> None:
        waits.append(delay)
        if len(waits) == 4:  # the last wait: the other program saves the file and lets go
            written.write_bytes(b"saved by another program while Undo waited")

    monkeypatch.setattr(mutation_module.exact_files, "replace", in_use)
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=wait))

    with pytest.raises(MetadataMutationError, match="changed while Undo was waiting"):
        mutation_module._replace_restored_path_with_retry(
            staged=staged,
            target=written,
            expected_current=expected_current,
            expected_staged=expected_staged,
        )
    assert written.read_bytes() == b"saved by another program while Undo waited"
    assert staged.read_bytes() == b"the original bytes"
    assert refusals["left"] == 0


def test_an_undo_in_place_replaces_once_the_file_is_free_after_its_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = tmp_path / "Song.mp3"
    written.write_bytes(b"the bytes the Apply wrote")
    staged = tmp_path / "staged" / "Song.mp3"
    staged.parent.mkdir()
    staged.write_bytes(b"the original bytes")
    expected_current = mutation_module._identity(written)
    expected_staged = mutation_module._identity(staged)
    real_replace = mutation_module.exact_files.replace
    refusals = {"left": 4}
    monkeypatch.setattr(mutation_module, "time", SimpleNamespace(sleep=lambda _delay: None))

    def in_use(source: object, destination: object, **proof) -> None:
        if refusals["left"]:
            refusals["left"] -= 1
            raise PermissionError(13, "The process cannot access the file")
        real_replace(source, destination, **proof)  # type: ignore[arg-type]

    monkeypatch.setattr(mutation_module.exact_files, "replace", in_use)

    mutation_module._replace_restored_path_with_retry(
        staged=staged,
        target=written,
        expected_current=expected_current,
        expected_staged=expected_staged,
    )
    assert written.read_bytes() == b"the original bytes"
    assert not staged.exists()


# --- D: an Undo that cannot finish records why ---------------------------------------------


def test_an_undo_that_cannot_finish_records_the_step_and_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui.job_surface_controller import transaction_detail

    store, manifest, source = _move_manifest(tmp_path, "undo-reason")
    executor = MetadataMutationExecutor(event_store=store)
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    written = manifest.target_path.read_bytes()
    real_copy = mutation_module._durable_copy
    copies = {"count": 0}

    def full_on_the_second_copy(copy_source: Path, destination: Path) -> None:
        copies["count"] += 1
        if copies["count"] == 2:
            raise OSError(28, "No space left on device")
        real_copy(copy_source, destination)

    monkeypatch.setattr(mutation_module, "_durable_copy", full_on_the_second_copy)

    with pytest.raises(MetadataMutationError, match="Undo failed safely") as raised:
        executor.undo(receipt)

    latest = store.list_recent(limit=1)[0]
    events = store.load_transaction(latest.operation_id)
    assert [event.event_type for event in events] == [
        "INTENT_RECORDED",
        "RECOVERY_INTENT",
        "RECOVERED_NOT_PROMOTED",
    ]
    for event in events[1:]:
        failure = event.payload[FAILURE_KEY]
        assert isinstance(failure, dict)
        assert failure["error_kind"] == "OSError"
        assert failure["step"] == "stage_original_copy"
        assert failure["message"] == "[Errno 28] No space left on device"
        assert failure["reason"] == "the file system refused a step of the write"
        # Activity and Recent jobs show the recorded reason.
        assert transaction_detail(event.payload) == "The file system refused a step of the write."
    assert FAILURE_KEY not in events[0].payload
    assert raised.value.detail == events[-1].payload[FAILURE_KEY]
    assert raised.value.reason == "the file system refused a step of the write"
    # Nothing changed: the written file stays, and it can be undone again.
    assert manifest.target_path.read_bytes() == written
    assert not source.exists()
    assert executor.latest_undoable_receipt() == receipt


def test_an_undo_refusal_keeps_its_own_words_in_the_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manifest, source = _in_place_manifest(tmp_path, "undo-refusal")
    executor = MetadataMutationExecutor(event_store=store)
    receipt = _apply(store, manifest)
    _complete_projection(store, receipt.operation_id)
    written = source.read_bytes()
    real_copy = mutation_module._durable_copy

    def damage_the_safety_copy(copy_source: Path, destination: Path) -> None:
        real_copy(copy_source, destination)
        if ".undo-safety" in destination.name:
            destination.write_bytes(b"not the written file")

    monkeypatch.setattr(mutation_module, "_durable_copy", damage_the_safety_copy)

    with pytest.raises(MetadataMutationError, match="safety copy failed") as raised:
        executor.undo(receipt)

    latest = store.list_recent(limit=1)[0]
    assert latest.event_type == "RECOVERED_NOT_PROMOTED"
    failure = latest.payload[FAILURE_KEY]
    assert isinstance(failure, dict)
    assert failure["step"] == "create_safety_copy"
    assert failure["message"] == "Undo safety copy failed exact verification."
    assert raised.value.detail == failure
    assert source.read_bytes() == written


# --- helpers --------------------------------------------------------------------------------


def _refuse_the_look(
    monkeypatch: pytest.MonkeyPatch, refusal: str, path: Path, *, once_gone: bool = False
) -> None:
    """Make the last look at ``path`` refused, as for a pending delete: on POSIX an open that
    raises "permission denied" (with ``once_gone``, only once the file is really gone, so an
    Apply can still read it first); on Windows the attribute-only open answering
    ``refusal``'s code (5, access denied; 303, delete pending). Either look runs anywhere."""

    if refusal == "posix":
        real_open = os.open

        def refused(opened: object, *args: object, **kwargs: object) -> int:
            if Path(str(opened)) == path and not (once_gone and os.path.lexists(path)):
                raise PermissionError(13, "Permission denied")
            return real_open(opened, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(settling_module, "_WINDOWS", False)
        monkeypatch.setattr(settling_module.os, "open", refused)
        return
    code = int(refusal.removeprefix("windows "))
    monkeypatch.setattr(settling_module, "_WINDOWS", True)

    def answered(opened: Path) -> int:
        assert opened == path
        return code

    monkeypatch.setattr(settling_module, "_open_attributes", answered)


@contextmanager
def _held_open_by_another_program(path: Path, *, share: int) -> Iterator[None]:
    """Hold ``path`` open for reading, as another program would, sharing only ``share``."""

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = create_file(str(path), 0x80000000, share, None, 3, 0, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()  # type: ignore[attr-defined]
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


@contextmanager
def _held_open_sharing_delete(path: Path) -> Iterator[None]:
    """Hold ``path`` open the way a media server does: reading, and allowing its delete."""

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    create_file = kernel32.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    share_read_write_delete = 0x1 | 0x2 | 0x4
    handle = create_file(str(path), 0x80000000, share_read_write_delete, None, 3, 0, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()  # type: ignore[attr-defined]
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


def _round_to_the_whole_second(path: Path) -> None:
    """Give ``path`` a whole-second modification time that differs from its current one."""

    status = path.stat()
    rounded = (status.st_mtime_ns // 1_000_000_000) * 1_000_000_000
    if rounded == status.st_mtime_ns:
        rounded -= 1_000_000_000
    os.utime(path, ns=(status.st_atime_ns, rounded))


def _fail_the_commit(
    store: FileTransactionEventStore, monkeypatch: pytest.MonkeyPatch, *, kind: str
) -> None:
    """Make recording ``kind``'s completed write fail, so the write is rolled back."""

    real_append = store.append

    def fail(**kwargs):  # type: ignore[no-untyped-def]
        if kwargs["transaction_kind"] == kind and kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            raise RuntimeError("injected commit failure")
        return real_append(**kwargs)

    monkeypatch.setattr(store, "append", fail)


def _move_manifest(
    tmp_path: Path, label: str
) -> tuple[FileTransactionEventStore, MutationManifest, Path]:
    library_root = tmp_path / "library"
    source = library_root / "incoming" / "Old Name.mp3"
    _write_source(source)
    store = _store(tmp_path)
    manifest = build_mutation_manifest(
        decision_id=_decision_id(label),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("Invented Artist/Invented Album/02 - New Name.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    return store, manifest, manifest.source.path


def _in_place_manifest(
    tmp_path: Path, label: str
) -> tuple[FileTransactionEventStore, MutationManifest, Path]:
    library_root = tmp_path / "library"
    source = library_root / "Same Name.mp3"
    _write_source(source)
    store = _store(tmp_path)
    manifest = build_mutation_manifest(
        decision_id=_decision_id(label),
        source=_identity(source),
        managed_values=_managed_values(),
        library_root=library_root.resolve(),
        target_relative_path=PureWindowsPath("Same Name.mp3"),
        backup_root=(tmp_path / "planned-backups").resolve(),
    )
    _approve_manifest(store, manifest)
    return store, manifest, manifest.source.path


def _store(tmp_path: Path) -> FileTransactionEventStore:
    return FileTransactionEventStore(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )


def _apply(store: FileTransactionEventStore, manifest: MutationManifest) -> MetadataMutationReceipt:
    return MetadataMutationExecutor(event_store=store).apply(
        manifest=manifest,
        authorization=MutationAuthorization(
            manifest.manifest_id, True, manifest.requires_source_removal, "candidate-1"
        ),
    )


def _managed_values() -> ManagedID3Values:
    return ManagedID3Values(
        title="New Name",
        artist="Invented Artist",
        album_artist="Invented Artist",
        album="Invented Album",
        track_number=2,
        track_total=10,
        disc_number=1,
        disc_total=1,
        date="2026",
        genre="Rock",
    )


def _decision_id(label: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"mp3-cleaner-test-0865:{label}"))


def _approve_manifest(store: FileTransactionEventStore, manifest: MutationManifest) -> None:
    with store.session_factory.begin() as session:
        session.add(
            ReviewDecisionModel(
                id=manifest.decision_id,
                batch_id=_decision_id(f"batch:{manifest.decision_id}"),
                inventory_record_id=1,
                candidate_id="candidate-1",
                path=str(manifest.source.path),
                decision="approved",
                reason=None,
                provider="synthetic",
                provider_recording_id=None,
                provider_release_id=None,
                proposed_title=manifest.managed_values.title,
                proposed_artist=manifest.managed_values.artist,
                proposed_album=manifest.managed_values.album,
                proposed_date=manifest.managed_values.date,
                proposed_genre=manifest.managed_values.genre,
                proposed_composer=manifest.managed_values.composer,
                proposed_producer=manifest.managed_values.producer,
                proposed_publisher=manifest.managed_values.publisher,
                confidence_score=0.99,
                decided_at=datetime(2026, 12, 6, tzinfo=UTC),
            )
        )
        session.flush()
        ReviewExecutionSnapshotRepository(session).bind(
            manifest,
            MutationAuthorization(
                manifest.manifest_id, True, manifest.requires_source_removal, "candidate-1"
            ),
        )


def _complete_projection(store: FileTransactionEventStore, operation_id: str) -> None:
    latest = store.load_transaction(operation_id)[-1]
    for event_type in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
        latest = store.append(
            operation_id=operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type=event_type,  # type: ignore[arg-type]
            payload=latest.payload,
        )


def _identity(path: Path) -> SourceIdentity:
    stat = path.stat()
    return SourceIdentity(
        path=path.resolve(),
        size_bytes=stat.st_size,
        modified_time_ns=stat.st_mtime_ns,
        sha256_hex=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _write_source(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfb\x90\x64" + b"invented-audio-payload")
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old Name"]))
    tags.add(TPE1(encoding=3, text=["Old Artist"]))
    tags.add(TPE2(encoding=3, text=["Old Artist"]))
    tags.add(TALB(encoding=3, text=["Old Album"]))
    tags.add(TRCK(encoding=3, text=["1/10"]))
    tags.save(path)
