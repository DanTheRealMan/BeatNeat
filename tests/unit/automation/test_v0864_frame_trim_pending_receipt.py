"""0.8.64: the truncated-frame trim writes its receipt as pending before the swap.

Until 0.8.64 the trim's receipt (``audio_repair_receipts``) was written only after the swap, so a
hard stop in the middle of it left the original in two places (the private
``.{operation}.frame-retired`` folder beside the file, and the verified backup) and no receipt
named either. Now (migration 0165):

* the receipt is ``pending`` before anything moves, and finished (``done``) after the swap;
* start-up recovery ("Recover interrupted work") resolves a pending receipt from its own
  evidence: the trim took the name (the repaired bytes are there): finished; it did not: the
  original is put back (``rolled_back``, nothing changed);
* Undo resolves it toward the original in both cases;
* a pending receipt whose name another file holds while the original is in the private folder
  stays pending (nothing is guessed), and Undo puts the original back once the name is free;
* a repair refused in the middle (the source changed) closes its receipt as rolled back;
* the readers of finished repairs (Activity, the repair chain, the tranche checks) ignore a
  pending receipt; Activity offers its Undo.

A hard stop is simulated with a ``BaseException`` the trim does not handle. All media are
synthetic temporary fixtures.
"""

from __future__ import annotations

import hashlib
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded

from beatneat.application import truncated_frame_repair as trim
from beatneat.application.activity_feed import read_activity
from beatneat.application.repair_chain import repair_records
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.db.audio_repair_repository import AudioRepairRepository


class _Stop(BaseException):
    """The process stopping between two steps (no handler of the trim catches it)."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _receipts(service: AutomationService, path: Path) -> list[Any]:
    with service.session_factory() as session:
        return list(AudioRepairRepository(session).list_for_path(path))


def _private(path: Path) -> list[Path]:
    return sorted(path.parent.glob(".*frame-re*"))


def _execute(service: AutomationService, path: Path) -> dict[str, Any]:
    preview = service.preview_truncated_frame_repair([path])
    assert preview["repairable_count"] == 1
    result = service.execute_truncated_frame_repair([path], preview["preview_id"])
    (item,) = result["items"]
    return item


def _stop_after(monkeypatch: pytest.MonkeyPatch, name: str, *, when: Any = None) -> None:
    """Stop the process right after ``truncated_frame_repair.<name>`` returns."""

    real = getattr(trim, name)

    def then_stop(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        if when is None or when(*args):
            raise _Stop(name)
        return result

    monkeypatch.setattr(trim, name, then_stop)


def _stopped_trim(
    service: AutomationService, source: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> str:
    """Run the trim until the hard stop after ``step``; return the receipt's operation id."""

    with monkeypatch.context() as patch:
        if step == "moved_aside":
            # The original is in the private folder; the name is free.
            _stop_after(patch, "_rename_with_retry", when=lambda _source, target: True)
        elif step == "published":
            # The repaired file took the name; the original is still in the private folder.
            _stop_after(patch, "_publish")
        else:  # pragma: no cover - the tests name one of the two
            raise AssertionError(step)
        with pytest.raises(_Stop):
            _execute(service, source)
    (receipt,) = _receipts(service, source)
    return str(receipt.operation_id)


def test_the_receipt_is_pending_before_the_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "pending-before-swap")
    source = seeded.source_path
    seen: list[list[Any]] = []
    with closing(service):
        _truncate_seeded(service, seeded)
        promote = trim._promote_verified

        def look_then_promote(*args: Any, **kwargs: Any) -> None:
            seen.append(_receipts(service, source))
            promote(*args, **kwargs)

        monkeypatch.setattr(trim, "_promote_verified", look_then_promote)
        item = _execute(service, source)
        assert item["outcome"] == "repaired"
        (before_swap,) = seen
        (pending,) = before_swap
        assert pending.state == "pending"
        assert pending.operation_id == item["operation_id"]
        (finished,) = _receipts(service, source)
        assert finished.state == "done"
        assert finished.undoable


@pytest.mark.parametrize("recovery", ["start_up", "undo"])
def test_a_stop_after_the_trim_took_the_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    seeded, service = _seeded(tmp_path, f"stop-published-{recovery}")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _stopped_trim(service, source, monkeypatch, "published")
        repaired = source.read_bytes()
        assert _sha(repaired) != _sha(original)
        (pending,) = _receipts(service, source)
        assert pending.state == "pending"
        assert pending.backup_path is not None and pending.backup_path.read_bytes() == original
        # The readers of finished repairs ignore it; Activity offers its Undo.
        assert repair_records(service.session_factory, [str(source)]) == {}
        (row,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.key == f"audio_repair:{operation}"
        ]
        assert row.kind == "stopped"
        assert row.undo_operation_id == operation
        assert "not finished" in row.detail

        if recovery == "start_up":
            summary = recover_media_transactions(service.session_factory)
            assert summary.frame_trims_resolved == 1
            (finished,) = _receipts(service, source)
            assert finished.state == "done"
            # The trim took the name: it is finished; the private folder is gone.
            assert source.read_bytes() == repaired
            assert _private(source) == []
            assert finished.backup_path is not None  # full-file backups keep it
            assert repair_records(service.session_factory, [str(source)])
            service.undo_truncated_frame_repair(operation)
        else:
            undone = service.undo_truncated_frame_repair(operation)
            assert undone["outcome"] == "undone"
        assert source.read_bytes() == original
        assert _private(source) == []
        (closed,) = _receipts(service, source)
        assert closed.state == "done" and closed.undone_at is not None


@pytest.mark.parametrize("recovery", ["start_up", "undo"])
def test_a_stop_after_the_original_moved_aside_puts_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    seeded, service = _seeded(
        tmp_path, f"stop-moved-{recovery}", backup_strategy="database_history"
    )
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _stopped_trim(service, source, monkeypatch, "moved_aside")
        # The original is only in the private folder and the backup now.
        assert not source.exists()
        (pending,) = _receipts(service, source)
        assert pending.state == "pending"
        backup = pending.backup_path
        assert backup is not None and backup.read_bytes() == original
        assert [path.name for path in _private(source)] == [f".{operation}.frame-retired"]

        if recovery == "start_up":
            summary = recover_media_transactions(service.session_factory)
            assert summary.frame_trims_resolved == 1
        else:
            undone = service.undo_truncated_frame_repair(operation)
            assert undone["outcome"] == "undone"
        assert source.read_bytes() == original
        assert _private(source) == []
        (closed,) = _receipts(service, source)
        assert closed.state == "rolled_back"
        assert closed.undone_at is not None and not closed.undoable
        # Nothing changed, so its backup is released (database history keeps none).
        assert not backup.exists()
        assert closed.backup_path is None
        with pytest.raises(ValueError, match="did not finish"):
            service.undo_truncated_frame_repair(operation)


def test_another_file_at_the_name_keeps_the_receipt_pending_until_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "stop-taken")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _stopped_trim(service, source, monkeypatch, "moved_aside")
        arrival = b"another program wrote this file while the name was free"
        source.write_bytes(arrival)

        summary = recover_media_transactions(service.session_factory)
        assert summary.frame_trims_unresolved == 1
        (pending,) = _receipts(service, source)
        assert pending.state == "pending"
        # Nothing is guessed: the other file stays, the original stays in the private folder.
        assert source.read_bytes() == arrival
        (holder,) = _private(source)
        assert (holder / "original").read_bytes() == original
        assert pending.backup_path is not None and pending.backup_path.exists()
        with pytest.raises(ValueError, match="Another file holds the name"):
            service.undo_truncated_frame_repair(operation)

        source.rename(source.with_name("arrival.mp3"))
        undone = service.undo_truncated_frame_repair(operation)
        assert undone["outcome"] == "undone"
        assert source.read_bytes() == original
        assert _private(source) == []
        (closed,) = _receipts(service, source)
        assert closed.state == "rolled_back"


def test_a_trim_refused_in_the_middle_closes_its_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "refused-mid-swap")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        promote = trim._promote_verified
        changed = original[:-1] + bytes([original[-1] ^ 1])

        def change_then_promote(*args: Any, **kwargs: Any) -> None:
            source.write_bytes(changed)  # another program, after the last check
            promote(*args, **kwargs)

        monkeypatch.setattr(trim, "_promote_verified", change_then_promote)
        item = _execute(service, source)
        assert item["outcome"] == "failed"
        assert source.read_bytes() == changed
        assert _private(source) == []
        (closed,) = _receipts(service, source)
        assert closed.state == "rolled_back"
        assert repair_records(service.session_factory, [str(source)]) == {}


# ---- nothing is guessed, and a trim that still runs is never settled --------------------------


def test_a_trim_still_running_is_never_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its receipt is pending while it runs, so Activity offers an Undo: asked then, Undo (and a
    late start-up recovery in the same process) changes nothing."""

    seeded, service = _seeded(tmp_path, "still-running")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        promote = trim._promote_verified
        refused: list[str] = []

        def undo_then_promote(staged: Path, target: Path, **kwargs: Any) -> None:
            (running,) = _receipts(service, source)
            with pytest.raises(ValueError, match="still running") as stopped:
                service.undo_truncated_frame_repair(str(running.operation_id))
            refused.append(str(stopped.value))
            summary = recover_media_transactions(service.session_factory)
            assert (summary.frame_trims_resolved, summary.frame_trims_unresolved) == (0, 0)
            assert staged.exists()
            promote(staged, target, **kwargs)

        monkeypatch.setattr(trim, "_promote_verified", undo_then_promote)
        item = _execute(service, source)
        assert refused and item["outcome"] == "repaired"
        (receipt,) = _receipts(service, source)
        assert receipt.state == "done" and receipt.undoable
        assert receipt.backup_path is not None and receipt.backup_path.read_bytes() == original


def test_a_file_moved_away_after_the_stop_is_not_recreated_at_start_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "moved-away")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _stopped_trim(service, source, monkeypatch, "published")
        for folder in _private(source):
            (folder / "original").unlink(missing_ok=True)
            folder.rmdir()
        elsewhere = source.with_name("Moved by its owner.mp3")
        source.rename(elsewhere)

        summary = recover_media_transactions(service.session_factory)
        assert (summary.frame_trims_resolved, summary.frame_trims_unresolved) == (0, 1)
        assert not source.exists()
        (pending,) = _receipts(service, source)
        assert pending.state == "pending"
        assert pending.backup_path is not None and pending.backup_path.read_bytes() == original
        # Undo is the owner asking for the original: it comes back from its verified backup.
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert source.read_bytes() == original
        assert elsewhere.exists()


def test_a_file_that_is_neither_version_is_never_called_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "neither-version")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _stopped_trim(service, source, monkeypatch, "published")
        repaired = source.read_bytes()
        for folder in _private(source):
            (folder / "original").unlink(missing_ok=True)
            folder.rmdir()
        changed = repaired + b"written by another program after the stop"
        source.write_bytes(changed)

        summary = recover_media_transactions(service.session_factory)
        assert (summary.frame_trims_resolved, summary.frame_trims_unresolved) == (0, 1)
        (pending,) = _receipts(service, source)
        assert pending.state == "pending"
        assert source.read_bytes() == changed
        assert pending.backup_path is not None and pending.backup_path.read_bytes() == original
        with pytest.raises(ValueError, match="can't be proven"):
            service.undo_truncated_frame_repair(operation)
        assert source.read_bytes() == changed
        # With the repaired bytes back, the evidence settles it.
        source.write_bytes(repaired)
        assert recover_media_transactions(service.session_factory).frame_trims_resolved == 1
        (finished,) = _receipts(service, source)
        assert finished.state == "done"


def test_a_file_moved_aside_that_is_not_the_original_goes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "moved-aside-other")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        _stopped_trim(service, source, monkeypatch, "moved_aside")
        (holder,) = _private(source)
        (holder / "original").write_bytes(b"another program's file, moved aside by the swap")

        assert recover_media_transactions(service.session_factory).frame_trims_resolved == 1
        assert source.read_bytes() == b"another program's file, moved aside by the swap"
        assert _private(source) == []
        (closed,) = _receipts(service, source)
        assert closed.state == "rolled_back"
        # The backup is the only copy of the bytes the trim read, so it stays.
        assert closed.backup_path is not None and closed.backup_path.read_bytes() == original


def test_an_unreachable_folder_settles_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A NAS that is off at start-up looks like a free name; nothing is concluded from it."""

    seeded, service = _seeded(tmp_path, "unreachable")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _stopped_trim(service, source, monkeypatch, "moved_aside")
        away = source.parent.with_name(source.parent.name + " (offline)")
        source.parent.rename(away)
        assert recover_media_transactions(service.session_factory).frame_trims_unresolved == 1
        with pytest.raises(ValueError, match="can't be reached"):
            service.undo_truncated_frame_repair(operation)
        assert not source.parent.exists()
        away.rename(source.parent)
        assert recover_media_transactions(service.session_factory).frame_trims_resolved == 1
        assert source.read_bytes() == original


def test_the_desktop_settles_a_stopped_trim_at_its_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import app as app_module

    seeded, service = _seeded(tmp_path, "desktop-start")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        _stopped_trim(service, source, monkeypatch, "moved_aside")
        app_module.run_startup_recovery(service.session_factory, seeded.app_paths)
        assert source.read_bytes() == original
        (closed,) = _receipts(service, source)
        assert closed.state == "rolled_back"


def test_a_failed_recovery_never_keeps_the_desktop_from_opening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.ui import app as app_module

    seeded, service = _seeded(tmp_path, "desktop-start-failed")
    reported: list[str] = []

    def unreadable(_factory: Any) -> None:
        raise OSError("synthetic")

    from beatneat.application import transaction_recovery

    monkeypatch.setattr(transaction_recovery, "recover_pending_frame_trims", unreadable)
    monkeypatch.setattr(
        app_module, "diagnostic_event", lambda event, **_fields: reported.append(event)
    )
    with closing(service):
        app_module.run_startup_recovery(service.session_factory, seeded.app_paths)
        # The server still records a transaction error when its frame receipt check failed.
        with pytest.raises(OSError, match="synthetic"):
            transaction_recovery.recover_media_transactions(service.session_factory)
    assert "frame_trim_recovery_failed" in reported
