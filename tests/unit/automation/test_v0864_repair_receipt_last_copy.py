"""0.8.64: the fourth review of the repair receipts, and what it led to.

The first four tests are the review's probes as written. Added:

* the last full copy of the original goes only while the copy it relies on is held: on Windows
  the repaired file stays open, so no other program can replace, delete or write it, until the
  backup or the moved-aside original is gone (``held_proof``);
* each attempt to delete the moved-aside original first checks that the name still holds the file
  that was checked; another file there is left;
* the receipt's audit is told which file was proven, and saves nothing about another one;
* a backup that is proven gone keeps the moved-aside original.

The sixth review changed three of these tests: no copy goes without a judged audit, so a step
whose file is gone now waits with both copies kept (they said it closed, or released the
moved-aside original on the backup's proof). Since the seventh review a row that knows another
snapshot no longer waits: the file is judged in memory.

All media are synthetic temporary fixtures.
"""

from __future__ import annotations

import errno
import os
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded
from tests.unit.automation.test_v0864_frame_trim_pending_receipt import (
    _execute,
    _private,
    _receipts,
)
from tests.unit.automation.test_v0864_repair_receipt_proof import _twin
from tests.unit.automation.test_v0864_repair_receipt_release import (
    _moved_aside,
    _same_size_and_time,
)

from beatneat.application import audio_integrity
from beatneat.application import frame_trim_receipts as receipts
from beatneat.application import truncated_frame_repair as trim
from beatneat.db.repositories import InventoryRepository

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import IO

# ---- the review's probes -------------------------------------------------------------------------


def test_local_audit_read_error_keeps_the_receipt_and_backup_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "audit-local-io-error", backup_strategy="database_history")
    source = seeded.source_path
    seen: list[str] = []
    original_audit = audio_integrity.AudioIntegrityAuditService.audit

    def interrupted_read(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError(errno.EIO, "synthetic local read interrupted")

    def capture_audit(instance: Any, *args: Any, **kwargs: Any) -> Any:
        batch = original_audit(instance, *args, **kwargs)
        seen.extend(finding.code for result in batch.results for finding in result.findings)
        return batch

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "_read_mpeg_samples", interrupted_read)
            patch.setattr(audio_integrity, "unreachable_failure", lambda *_args: False)
            patch.setattr(audio_integrity.AudioIntegrityAuditService, "audit", capture_audit)
            result = _execute(service, source)

        backups = list(seeded.backup_directory.rglob("*.mp3"))
        assert seen == ["read_failed"]
        assert result["outcome"] == "repaired"
        (owed,) = _receipts(service, source)
        assert (
            owed.projection_pending,
            bool(backups),
            any((holder / "original").is_file() for holder in _private(source)),
        ) == (True, True, True)
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        assert not finished.projection_pending
        assert finished.backup_path is not None and finished.backup_path.read_bytes() == original


def test_backup_read_denial_keeps_moved_aside_cleanup_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "backup-local-io-error", backup_strategy="database_history")
    source = seeded.source_path
    proof = receipts.proven_identity

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", lambda *_args: "audit_pending")
            result = _execute(service, source)
        assert result["outcome"] == "repaired"
        (owed,) = _receipts(service, source)
        assert owed.projection_pending and owed.backup_path is not None
        backup = owed.backup_path
        (holder,) = _private(source)
        retired = holder / "original"
        source.rename(tmp_path / "renamed synthetic track.mp3")
        attempted: list[Path] = []

        def interrupted_backup_read(path: Path, digest: str) -> Any:
            if path == backup:
                attempted.append(path)
                raise PermissionError(errno.EACCES, "synthetic transient backup access refusal")
            return proof(path, digest)

        with monkeypatch.context() as patch:
            patch.setattr(receipts, "proven_identity", interrupted_backup_read)
            recovery = receipts.recover_pending_frame_trims(service.session_factory)
        # The sixth review: with no proof at the name, the backup is not even read; both copies
        # stay and the step waits (it no longer goes on the backup's proof).
        assert attempted == []
        assert retired.read_bytes() == backup.read_bytes() == original
        (pending,) = _receipts(service, source)
        assert (recovery.unresolved, pending.projection_pending) == (1, True)
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 1
        # The file is back: the next start judges it and keeps the verified backup.
        (tmp_path / "renamed synthetic track.mp3").rename(source)
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        assert _private(source) == [] and backup.read_bytes() == original


def test_mtime_change_during_projection_keeps_original_copy_on_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(
        tmp_path, "inventory-update-file-changed", backup_strategy="database_history"
    )
    source = seeded.source_path
    project = InventoryRepository.project_artwork_source_identity
    refreshed_mtime: list[int] = []

    def touch_during_inventory_write(repository: Any, **kwargs: Any) -> Any:
        if kwargs["path"] == source:
            found = source.stat()
            os.utime(source, ns=(found.st_atime_ns, found.st_mtime_ns + 2_000_000_000))
            refreshed_mtime.append(source.stat().st_mtime_ns)
        return project(repository, **kwargs)

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(
                InventoryRepository, "project_artwork_source_identity", touch_during_inventory_write
            )
            result = _execute(service, source)

        assert result["outcome"] == "repaired"
        assert len(refreshed_mtime) == 1
        (owed,) = _receipts(service, source)
        assert owed.projection_pending and owed.backup_path is not None
        assert owed.backup_path.read_bytes() == original
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(source)
        assert record is not None and record.modified_time_ns != refreshed_mtime[0]

        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        # The existing row is a different snapshot here, so the file is judged in memory (the
        # seventh review). The row is left to the scan. The backup still supports Undo.
        assert not finished.projection_pending
        assert finished.backup_path is not None and finished.backup_path.read_bytes() == original
        assert _private(source) == []
        with service.session_factory() as session:
            assert InventoryRepository(session).get_by_path(source) == record
        assert service.undo_truncated_frame_repair(result["operation_id"])["outcome"] == "undone"
        assert source.read_bytes() == original


def test_proof_rechecks_the_path_after_closing_its_read_handle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source.mp3"
    source.write_bytes(b"synthetic instrument samples")
    original_open = trim._open_for_proof
    opened: list[Path] = []

    @contextmanager
    def move_after_close(path: Path) -> Iterator[IO[bytes]]:
        with original_open(path) as handle:
            yield handle
        path.rename(path.with_name("renamed.mp3"))
        opened.append(path)

    digest = trim._sha256(source)
    monkeypatch.setattr(trim, "_open_for_proof", move_after_close)
    assert trim.proven_identity(source, digest) is None
    assert opened == [source]


# ---- the last full copy goes only while the file it relies on is held ----------------------------


def _try_to_change(path: Path) -> list[str]:
    """Try to replace, delete and write ``path``; the names of the errors that refused it."""

    alternate = path.with_name("synthetic-replacement.bin")
    alternate.write_bytes(b"\0" * path.stat().st_size)
    refused: list[str] = []

    def write() -> None:
        with path.open("r+b") as handle:
            handle.write(b"\0")

    for change in (lambda: alternate.replace(path), path.unlink, write):
        try:
            change()
        except PermissionError as error:
            refused.append(type(error).__name__)
    alternate.unlink(missing_ok=True)
    return refused


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses changes to a held file")
def test_the_repaired_file_is_held_while_the_backup_is_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "held-for-backup", backup_strategy="database_history")
    source = seeded.source_path
    release = receipts.release_committed_backup
    refused: list[str] = []

    def change_then_release(backup: Path, root: Path, **options: Any) -> Any:
        refused.extend(_try_to_change(source))
        return release(backup, root, **options)

    with closing(service):
        _truncate_seeded(service, seeded)
        # Exercise the release path explicitly. New repairs keep the verified copy for Undo.
        import beatneat.automation.service as operations

        with monkeypatch.context() as patch:
            patch.setattr(
                operations,
                "backup_rule",
                lambda _: receipts.BackupRule(keep=False, root=seeded.backup_directory),
            )
            patch.setattr(receipts, "release_committed_backup", change_then_release)
            item = _execute(service, source)
        assert refused == ["PermissionError"] * 3
        assert item["outcome"] == "repaired" and "projection_pending" not in item
        (done,) = _receipts(service, source)
        assert done.backup_path is None and trim._sha256(source) == done.after_sha256


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses changes to a held file")
def test_the_repaired_file_is_held_while_the_moved_aside_original_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "held-for-original", backup_strategy="database_history")
    source = seeded.source_path
    release = receipts.release_moved_aside
    refused: list[str] = []

    def change_then_release(path: Path, operation_id: str, digest: str, **options: Any) -> bool:
        refused.extend(_try_to_change(source))
        return release(path, operation_id, digest, **options)

    with closing(service):
        _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "release_moved_aside", change_then_release)
            item = _execute(service, source)
        assert refused == ["PermissionError"] * 3
        assert item["outcome"] == "repaired" and "projection_pending" not in item
        assert _private(source) == []


def test_held_proof_proves_only_the_expected_file(tmp_path: Path) -> None:
    source, replacement, sha256 = _twin(tmp_path)
    with trim.held_proof(source, sha256) as proven:
        assert proven is not None and proven == trim.proven_identity(source, sha256)
    other = trim.proven_identity(replacement, trim._sha256(replacement))
    assert other is not None
    with trim.held_proof(source, sha256, other) as proven:
        assert proven is None
    with trim.held_proof(source, "0" * 64) as proven:
        assert proven is None
    with trim.held_proof(tmp_path / "missing.mp3", sha256) as proven:
        assert proven is None


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses changes to a held file")
def test_held_proof_keeps_the_file_as_it_is(tmp_path: Path) -> None:
    source, replacement, sha256 = _twin(tmp_path)
    with trim.held_proof(source, sha256) as proven:
        assert proven is not None
        assert _try_to_change(source) == ["PermissionError"] * 3
    assert trim._sha256(source) == sha256
    replacement.replace(source)  # free again once the block ends
    assert source.read_bytes() == b"other bytes!"


@pytest.mark.skipif(os.name != "nt", reason="Windows share modes")
def test_held_proof_waits_for_a_writer(tmp_path: Path) -> None:
    source, _replacement, sha256 = _twin(tmp_path)
    with source.open("r+b"), pytest.raises(PermissionError), trim.held_proof(source, sha256):
        pass


# ---- the moved-aside original: each attempt deletes the file that was checked --------------------


def test_a_moved_aside_original_swapped_between_attempts_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, holder, sha256 = _moved_aside(tmp_path, b"original")
    retired = holder / "original"
    unlink = Path.unlink
    swapped: list[Path] = []

    def swap_then_refuse(path: Path, *args: Any, **kwargs: Any) -> None:
        if path == retired and not swapped:
            swapped.append(path)
            stranger = holder / "stranger"
            stranger.write_bytes(b"original")  # the same bytes, another file
            os.replace(stranger, retired)
            raise PermissionError("synthetic sharing violation")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", swap_then_refuse)
    assert trim.release_moved_aside(source, "synthetic-operation", sha256) is False
    assert swapped == [retired] and retired.read_bytes() == b"original"


# ---- the audit judges the proven file, or saves nothing ------------------------------------------


def test_the_audit_never_saves_a_verdict_on_another_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "audit-other-file", backup_strategy="database_history")
    source = seeded.source_path
    inspect = audio_integrity.inspect_audio_integrity
    persist = audio_integrity.AudioIntegrityAuditService.persist
    inspected: list[tuple[str, ...]] = []
    saved: list[tuple[str, ...]] = []

    def replace_then_inspect(record: Any, **kwargs: Any) -> Any:
        if kwargs.get("expected_file") is not None:  # the receipt's audit
            _same_size_and_time(source)
            result = inspect(record, **kwargs)
            inspected.append(tuple(finding.code for finding in result.findings))
            return result
        return inspect(record, **kwargs)

    def spy(instance: Any, record: Any, result: Any) -> bool:
        saved.append(tuple(finding.code for finding in result.findings))
        return bool(persist(instance, record, result))

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "inspect_audio_integrity", replace_then_inspect)
            patch.setattr(audio_integrity.AudioIntegrityAuditService, "persist", spy)
            item = _execute(service, source)
        assert inspected == [("changed_during_audit",)]
        assert saved == []
        assert item["outcome"] == "repaired" and item["projection_pending"] is True
        (owed,) = _receipts(service, source)
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original


# ---- a backup proven absent keeps the moved-aside original ---------------------------------------


def test_a_missing_backup_keeps_the_moved_aside_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "backup-gone", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", lambda *_args: "audit_pending")
            _execute(service, source)
        (owed,) = _receipts(service, source)
        assert owed.backup_path is not None
        (holder,) = _private(source)
        source.rename(tmp_path / "renamed synthetic track.mp3")
        owed.backup_path.unlink()
        # The sixth review: no proof at the name, so nothing goes and the step waits.
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 1
        (waiting,) = _receipts(service, source)
        assert waiting.projection_pending
        assert (holder / "original").read_bytes() == original
