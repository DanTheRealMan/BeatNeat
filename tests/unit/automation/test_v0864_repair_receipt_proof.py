"""0.8.64: the second review of the repair receipts (T1009b), and what it led to.

The first four tests are the review's probes as written. The fifth probe replaced the file inside
the hash of a path; the proof now reads an open file instead, so its tests replace the file at
the two moments that are left: between the first look at the name and the open, and between the
close and the last look. Added:

* the settling of a finished swap keeps the moved-aside original until the finish is recorded,
  and a stop between them is settled the same way;
* a backup kept on purpose (Backup strategy, or a release the policy refuses) closes the debt.
  A moved-aside original that can't be deleted now keeps it: the third review's tests delete it
  for real, through ``Path.unlink`` and a file held open
  (``test_v0864_repair_receipt_release.py``).

All media are synthetic temporary fixtures.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import IO, Any

import pytest
from sqlalchemy import text
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded
from tests.unit.automation.test_v0864_frame_trim_pending_receipt import (
    _execute,
    _private,
    _receipts,
    _Stop,
    _stop_after,
)

from beatneat.application import audio_integrity
from beatneat.application import frame_trim_receipts as receipts
from beatneat.application import truncated_frame_repair as trim
from beatneat.application.backup_policy import BackupPolicyError
from beatneat.db.audio_repair_repository import AudioRepairRepository

# ---- the review's probes -------------------------------------------------------------------------


def test_recovery_attributes_a_second_completed_swap_to_its_own_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "sequential-after-publication")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        first = _execute(service, source)["operation_id"]
        repaired = source.read_bytes()
        assert _truncate_seeded(service, seeded) == original
        with monkeypatch.context() as patch:
            _stop_after(patch, "_promote_verified")
            with pytest.raises(_Stop):
                _execute(service, source)
        assert source.read_bytes() == repaired
        (pending,) = [
            receipt for receipt in _receipts(service, source) if receipt.state == "pending"
        ]
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 0
        states = {receipt.operation_id: receipt.state for receipt in _receipts(service, source)}
        assert states == {first: "done", pending.operation_id: "done"}


def test_unreachable_audit_keeps_the_projection_and_backup_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "audit-unreachable", backup_strategy="database_history")
    source = seeded.source_path

    def unavailable(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("synthetic share interruption during audit")

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "_read_mpeg_samples", unavailable)
            patch.setattr(audio_integrity, "unreachable_failure", lambda *_args: True)
            item = _execute(service, source)
        assert item["outcome"] == "repaired"
        (owed,) = _receipts(service, source)
        assert (owed.projection_pending, owed.backup_path is not None) == (True, True)
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        assert not finished.projection_pending
        assert finished.backup_path is not None and finished.backup_path.read_bytes() == original


def test_temporary_backup_unlink_refusal_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "backup-busy", backup_strategy="database_history")
    source = seeded.source_path

    def busy(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("synthetic temporary backup lock")

    with closing(service):
        original = _truncate_seeded(service, seeded)
        # Simulate the temporary-copy rule on both sides of the restart.
        import beatneat.automation.service as operations

        rule = receipts.BackupRule(keep=False, root=seeded.backup_directory)
        monkeypatch.setattr(operations, "backup_rule", lambda _: rule)
        monkeypatch.setattr(receipts, "backup_rule", lambda _: rule)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "release_committed_backup", busy)
            item = _execute(service, source)
        assert item["outcome"] == "repaired"
        (owed,) = _receipts(service, source)
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original
        assert owed.projection_pending and item.get("projection_pending") is True
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        assert not finished.projection_pending and finished.backup_path is None


def test_replaced_library_snapshot_keeps_the_verified_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(
        tmp_path, "backup-with-unowned-row", backup_strategy="database_history"
    )
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            _stop_after(patch, "_publish")
            with pytest.raises(_Stop):
                _execute(service, source)
        with service.session_factory.begin() as session:
            session.execute(
                text("UPDATE inventory_records SET modified_time_ns = 5 WHERE path = :path"),
                {"path": str(source)},
            )
        # The row knows another snapshot: the file is judged in memory (the seventh review), and
        # only the moved-aside original goes after that judged audit.
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 0
        (finished,) = _receipts(service, source)
        assert finished.state == "done" and not finished.projection_pending
        assert finished.backup_path is not None and finished.backup_path.read_bytes() == original
        assert _private(source) == []


# ---- the proof reads an open file ----------------------------------------------------------------


def _twin(tmp_path: Path) -> tuple[Path, Path, str]:
    """A proven file and a replacement of other bytes with the same size and time."""

    source = tmp_path / "source.mp3"
    replacement = tmp_path / "replacement.mp3"
    source.write_bytes(b"proven audio")
    replacement.write_bytes(b"other bytes!")
    snapshot = source.stat()
    os.utime(replacement, ns=(snapshot.st_atime_ns, snapshot.st_mtime_ns))
    assert replacement.stat().st_ino != snapshot.st_ino
    return source, replacement, trim._sha256(source)


def test_a_file_replaced_before_it_is_opened_is_not_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, replacement, sha256 = _twin(tmp_path)
    opened = trim._open_for_proof

    def replace_then_open(path: Path) -> Any:
        replacement.replace(path)
        return opened(path)

    monkeypatch.setattr(trim, "_open_for_proof", replace_then_open)
    # The bytes it reads are the replacement's, and its identity is not the one first seen.
    assert trim.proven_identity(source, sha256) is None


def test_a_file_replaced_while_it_is_read_is_not_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's moment: inside the read. Windows refuses to replace a file that is open
    (the proof then has no answer, and the debt stays); elsewhere the name's identity after the
    close is not the open file's."""

    source, replacement, sha256 = _twin(tmp_path)
    digest = trim._sha256_of

    def read_and_replace(handle: IO[bytes]) -> str:
        actual = digest(handle)
        replacement.replace(source)
        return actual

    monkeypatch.setattr(trim, "_sha256_of", read_and_replace)
    if os.name == "nt":
        with pytest.raises(PermissionError):
            trim.proven_identity(source, sha256)
        assert source.read_bytes() == b"proven audio"
    else:  # pragma: no cover - POSIX
        assert trim.proven_identity(source, sha256) is None


def test_a_file_replaced_after_it_was_read_is_not_proven(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, replacement, sha256 = _twin(tmp_path)
    opened = trim._open_for_proof

    @contextmanager
    def read_then_replace(path: Path) -> Iterator[IO[bytes]]:
        with opened(path) as handle:
            yield handle
        replacement.replace(path)

    monkeypatch.setattr(trim, "_open_for_proof", read_then_replace)
    # The bytes read are the proven ones, but another file has the name now.
    assert trim.proven_identity(source, sha256) is None


def test_the_same_file_is_proven(tmp_path: Path) -> None:
    source, _replacement, sha256 = _twin(tmp_path)
    found = source.stat()
    proven = trim.proven_identity(source, sha256)
    assert proven == (found.st_size, found.st_mtime_ns)
    assert proven is not None and (proven.device, proven.file_id) == (found.st_dev, found.st_ino)
    assert trim.still_proven(source, proven)
    assert trim.proven_identity(source, "0" * 64) is None
    assert trim.proven_identity(tmp_path / "missing.mp3", sha256) is None


# ---- receipt-specific proof of the swap ----------------------------------------------------------


def test_a_stop_while_a_finished_swap_is_recorded_keeps_its_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settling deletes the moved-aside original only once the finish is recorded."""

    seeded, service = _seeded(tmp_path, "settled-then-stopped")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        first = _execute(service, source)["operation_id"]
        assert _truncate_seeded(service, seeded) == original
        with monkeypatch.context() as patch:
            _stop_after(patch, "_promote_verified")
            with pytest.raises(_Stop):
                _execute(service, source)
        (pending,) = [item for item in _receipts(service, source) if item.state == "pending"]
        with monkeypatch.context() as patch:
            patch.setattr(
                AudioRepairRepository, "finish", lambda *_args: (_ for _ in ()).throw(_Stop())
            )
            with pytest.raises(_Stop):
                receipts.recover_pending_frame_trims(service.session_factory)
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 0
        states = {receipt.operation_id: receipt.state for receipt in _receipts(service, source)}
        assert states == {first: "done", pending.operation_id: "done"}
        assert _private(source) == []


def test_the_moved_aside_original_goes_only_after_the_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "moved-aside-kept")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            _stop_after(patch, "_promote_verified")
            with pytest.raises(_Stop):
                _execute(service, source)
        (holder,) = [path for path in _private(source) if path.is_dir()]
        assert (holder / "original").read_bytes() == original
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        assert _private(source) == []


def test_a_moved_aside_folder_that_cannot_be_removed_does_not_keep_the_debt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "moved-aside-stray")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            _stop_after(patch, "_promote_verified")
            with pytest.raises(_Stop):
                _execute(service, source)
        (holder,) = [path for path in _private(source) if path.is_dir()]
        stray = holder / "left-by-another-program"
        stray.write_bytes(b"not ours")
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        assert finished.state == "done" and not finished.projection_pending
        assert not (holder / "original").exists()
        assert stray.read_bytes() == b"not ours"


# ---- a backup kept on purpose closes the debt ----------------------------------------------------


def test_a_release_the_policy_refuses_keeps_the_backup_and_closes_the_debt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "policy-keeps", backup_strategy="database_history")
    source = seeded.source_path

    def refused(*_args: Any, **_kwargs: Any) -> None:
        raise BackupPolicyError("synthetic: the backup is outside the recovery folder")

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "release_committed_backup", refused)
            item = _execute(service, source)
        assert item["outcome"] == "repaired" and "projection_pending" not in item
        (kept,) = _receipts(service, source)
        assert not kept.projection_pending
        assert kept.backup_path is not None and kept.backup_path.read_bytes() == original


def test_full_file_backups_stay_for_undo_and_close_the_debt(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "full-file-keeps", backup_strategy="full_file")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        item = _execute(service, source)
        assert item["outcome"] == "repaired" and "projection_pending" not in item
        (kept,) = _receipts(service, source)
        assert not kept.projection_pending
        assert kept.backup_path is not None and kept.backup_path.read_bytes() == original
