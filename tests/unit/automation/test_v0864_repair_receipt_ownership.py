"""0.8.64: the review's probes of the repair receipts (T1009), and what they led to.

The first five are the review's own (its two reservation probes are in
``test_v0864_batch_reservations``). One is adapted: two trims of one file can no longer overlap, so
the second is refused while the first runs, and the review's exact flow runs with every guard
lifted (the settling must still give the swap to one receipt). Added:

* the Library row keeps its evidence only with proof (the bytes, and the row's size and time);
* the projection and the release of the backup are retried until they are done;
* one open receipt per file;
* an Undo stopped in the middle of its own swap is settled like a stopped repair.

All media are synthetic temporary fixtures.
"""

from __future__ import annotations

from contextlib import closing, nullcontext
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded
from tests.unit.automation.test_v0864_frame_trim_pending_receipt import (
    _execute,
    _private,
    _receipts,
    _Stop,
    _stop_after,
    _stopped_trim,
)

from beatneat.application import frame_trim_receipts as trims
from beatneat.application import truncated_frame_repair as trim
from beatneat.application.activity_feed import read_activity
from beatneat.application.frame_trim_receipts import recover_pending_frame_trims
from beatneat.automation import service as service_module
from beatneat.automation.service import AutomationService
from beatneat.db.audio_repair_repository import AudioRepairRepository
from beatneat.db.repositories import InventoryRepository


def _inventory(service: AutomationService, source: Path) -> tuple[int, int]:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
        assert record is not None
        return record.size_bytes, record.modified_time_ns


def _inventory_size(service: AutomationService, source: Path) -> int:
    return _inventory(service, source)[0]


def _identity(source: Path) -> tuple[int, int]:
    found = source.stat()
    return found.st_size, found.st_mtime_ns


def _raise_stop(*_args: Any, **_kwargs: Any) -> None:
    raise _Stop


def _recover(service: AutomationService) -> tuple[int, int]:
    found = recover_pending_frame_trims(service.session_factory)
    return found.resolved, found.unresolved


# ---- the review's probes -------------------------------------------------------------------------


def test_refused_trim_keeps_old_evidence_bound_to_original_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "review-refused-trim")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        old_size = _inventory_size(service, source)
        foreign = b"Replacement bytes of a different recording"
        promote = trim._promote_verified

        def replace_before_promote(staged: Path, target: Path, **kwargs: Any) -> None:
            target.unlink()
            target.write_bytes(foreign)
            promote(staged, target, **kwargs)

        monkeypatch.setattr(trim, "_promote_verified", replace_before_promote)
        assert _execute(service, source)["outcome"] == "failed"
        (receipt,) = _receipts(service, source)
        assert receipt.state == "rolled_back"
        assert receipt.backup_path is not None
        assert receipt.backup_path.read_bytes() == original
        assert source.read_bytes() == foreign
        assert _inventory_size(service, source) == old_size


def test_restart_projects_a_trim_whose_receipt_already_finished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "review-trim-projection")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)

        def stop_before_projection(*_args: Any, **_kwargs: Any) -> None:
            raise _Stop

        with monkeypatch.context() as patch:
            patch.setattr(service, "_project_repaired_source", stop_before_projection)
            with pytest.raises(_Stop):
                _execute(service, source)
        (receipt,) = _receipts(service, source)
        assert receipt.state == "done"
        assert source.read_bytes() != original

    with closing(AutomationService.open(seeded.app_paths)) as reopened:
        recover_pending_frame_trims(reopened.session_factory)
        assert _inventory_size(reopened, source) == source.stat().st_size


def test_second_session_settles_only_the_later_trim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's control (a stop, then another process's start)."""

    seeded, service = _seeded(tmp_path, "review-second-frame-trim")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        first = _execute(service, source)["operation_id"]
        second_original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            _stop_after(patch, "_rename_with_retry")
            with pytest.raises(_Stop):
                _execute(service, source)
        assert not source.exists()

    with closing(AutomationService.open(seeded.app_paths)) as reopened:
        from subprocess import run
        from sys import executable

        code = """
from contextlib import closing
from pathlib import Path
from sys import argv

from beatneat.application.frame_trim_receipts import recover_pending_frame_trims
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

with closing(AutomationService.open(AppPaths.from_base(Path(argv[1])))) as service:
    result = recover_pending_frame_trims(service.session_factory)
    assert (result.examined, result.resolved, result.unresolved) == (1, 1, 0)
"""
        run([executable, "-c", code, str(seeded.root)], check=True, timeout=60)
        assert source.read_bytes() == second_original
        receipts = {receipt.operation_id: receipt.state for receipt in _receipts(reopened, source)}
        assert receipts.pop(first) == "done"
        assert list(receipts.values()) == ["rolled_back"]


def test_a_second_trim_of_a_file_is_refused_while_the_first_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's overlapping trims, adapted: the second one can no longer win."""

    seeded, service = _seeded(tmp_path, "review-overlapping-trim")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        promote = trim._promote_verified
        second: list[dict[str, Any]] = []

        def other_trim_tries(staged: Path, target: Path, **kwargs: Any) -> None:
            with monkeypatch.context() as patch:
                patch.setattr(trim, "_promote_verified", promote)
                second.append(_execute(service, source))
            promote(staged, target, **kwargs)

        monkeypatch.setattr(trim, "_promote_verified", other_trim_tries)
        assert _execute(service, source)["outcome"] == "repaired"
        (refused,) = second
        assert refused["outcome"] == "failed"
        assert "still running" in refused["message"]
        (receipt,) = _receipts(service, source)
        assert receipt.state == "done"


def test_overlapping_trims_do_not_both_claim_the_same_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's exact flow, with every guard lifted: one swap, one finished receipt."""

    seeded, service = _seeded(tmp_path, "review-overlapping-unguarded")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with service.session_factory.begin() as session:
            session.execute(text("DROP INDEX uq_audio_repair_receipts_open"))
        monkeypatch.setattr(service_module, "active_intent", lambda _path: nullcontext())
        monkeypatch.setattr(service, "_unsettled_frame_trim", lambda _path, **_options: None)
        promote = trim._promote_verified
        winner: list[str] = []

        def other_trim_wins(staged: Path, target: Path, **kwargs: Any) -> None:
            with monkeypatch.context() as patch:
                patch.setattr(trim, "_promote_verified", promote)
                inner = _execute(service, source)
            assert inner["outcome"] == "repaired"
            winner.append(str(inner["operation_id"]))
            promote(staged, target, **kwargs)

        with monkeypatch.context() as hooked:
            hooked.setattr(trim, "_promote_verified", other_trim_wins)
            assert _execute(service, source)["outcome"] == "failed"
        states = {receipt.operation_id: receipt.state for receipt in _receipts(service, source)}
        assert states.pop(winner[0]) == "done"
        assert list(states.values()) == ["rolled_back"]
        (loser,) = states
        with pytest.raises(ValueError, match="did not finish"):
            service.undo_truncated_frame_repair(loser)
        service.undo_truncated_frame_repair(winner[0])
        assert source.read_bytes() == original


# ---- evidence only with proof --------------------------------------------------------------------


def test_a_row_scanned_since_the_stop_keeps_its_own_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row no longer knows the bytes the trim read, so its evidence is not moved (since the
    seventh review the file is judged in memory, and the row is left to the scan)."""

    seeded, service = _seeded(tmp_path, "row-scanned-since")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _stopped_trim(service, source, monkeypatch, "published")
        with service.session_factory.begin() as session:
            session.execute(
                text("UPDATE inventory_records SET modified_time_ns = 5 WHERE path = :path"),
                {"path": str(source)},
            )
        row = _inventory(service, source)
        assert _recover(service) == (1, 0)
        (receipt,) = _receipts(service, source)
        assert receipt.state == "done" and not receipt.projection_pending
        assert _inventory(service, source) == row


def test_a_file_replaced_after_the_stop_never_gets_the_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "replaced-after-done", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        row = _inventory(service, source)
        with monkeypatch.context() as patch:
            patch.setattr(service, "_project_repaired_source", _raise_stop)
            with pytest.raises(_Stop):
                _execute(service, source)
        source.write_bytes(b"another recording, delivered before the next start")
        assert _recover(service) == (0, 1)
        (receipt,) = _receipts(service, source)
        assert receipt.state == "done" and receipt.projection_pending
        assert _inventory(service, source) == row
        # Nothing was judged, so both copies are kept, and the step waits (the sixth review).
        assert receipt.backup_path is not None and receipt.backup_path.read_bytes() == original
        assert [(holder / "original").read_bytes() for holder in _private(source)] == [original]


# ---- the projection, and the backup after it -----------------------------------------------------


def test_the_backup_is_released_only_after_the_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "release-after", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(trims, "_project", _raise_stop)
            with pytest.raises(_Stop):
                _execute(service, source)
        (owed,) = _receipts(service, source)
        assert owed.state == "done" and owed.projection_pending
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original

        # Simulate the legacy temporary-copy rule to exercise interruption during release.
        monkeypatch.setattr(
            trims,
            "backup_rule",
            lambda _: trims.BackupRule(keep=False, root=seeded.backup_directory),
        )
        with monkeypatch.context() as patch:
            patch.setattr(trims, "release_committed_backup", _raise_stop)
            with pytest.raises(_Stop):
                recover_pending_frame_trims(service.session_factory)
        assert _inventory(service, source) == _identity(source)
        assert owed.backup_path.exists()
        assert _recover(service) == (1, 0)
        assert not owed.backup_path.exists()
        (closed,) = _receipts(service, source)
        assert not closed.projection_pending and closed.backup_path is None
        assert recover_pending_frame_trims(service.session_factory).examined == 0


def test_a_projection_that_fails_is_reported_and_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "projection-fails")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)

        def locked(*_args: Any, **_kwargs: Any) -> None:
            raise OSError("synthetic: the database is busy")

        with monkeypatch.context() as patch:
            patch.setattr(trims, "_project", locked)
            item = _execute(service, source)
        # The file is repaired, and the result says what is still owed.
        assert item["outcome"] == "repaired" and item["projection_pending"] is True
        assert _inventory(service, source) != _identity(source)
        assert _recover(service) == (1, 0)
        assert _inventory(service, source) == _identity(source)


def test_a_file_that_cannot_be_read_now_keeps_its_projection_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lock or a share that fails for a moment is no proof that another file has the name."""

    seeded, service = _seeded(tmp_path, "projection-unreadable")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(trims, "_project", _raise_stop)
            with pytest.raises(_Stop):
                _execute(service, source)

        def locked(_handle: object) -> str:
            raise PermissionError("synthetic: another program has the file open")

        with monkeypatch.context() as patch:
            # Every proof reads through an open file (0.8.64): the file at the name, the
            # moved-aside original and the backup.
            patch.setattr(trim, "_sha256_of", locked)
            assert _recover(service) == (0, 1)
        (owed,) = _receipts(service, source)
        assert owed.projection_pending
        assert _recover(service) == (1, 0)
        assert _inventory(service, source) == _identity(source)


def test_a_repair_whose_earlier_projection_still_fails_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "projection-still-fails")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)

        def locked(*_args: Any, **_kwargs: Any) -> None:
            raise OSError("synthetic: the database is busy")

        monkeypatch.setattr(trims, "_project", locked)
        assert _execute(service, source)["projection_pending"] is True
        repaired = source.read_bytes()
        refused = service._repair_truncated_frame(source)
        assert refused["outcome"] == "failed"
        assert "earlier repair of this file is not finished" in refused["message"]
        assert source.read_bytes() == repaired
        assert len(_receipts(service, source)) == 1


def test_an_undo_right_after_an_owed_projection_keeps_the_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Library row never followed the repair: it still knows the original, which is back."""

    seeded, service = _seeded(tmp_path, "undo-after-owed")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)

        def locked(*_args: Any, **_kwargs: Any) -> None:
            raise OSError("synthetic: the database is busy")

        with monkeypatch.context() as patch:
            patch.setattr(trims, "_project", locked)
            operation = str(_execute(service, source)["operation_id"])
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert source.read_bytes() == original
        assert _inventory(service, source) == _identity(source)
        (undone,) = _receipts(service, source)
        assert not undone.projection_pending


# ---- one open receipt per file -------------------------------------------------------------------


def test_an_unfinished_repair_is_settled_before_the_next_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "settled-before-next")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        first = _stopped_trim(service, source, monkeypatch, "published")
        other = bytearray(_truncate_seeded(service, seeded))
        other[len(other) // 2] ^= 1
        second_original = bytes(other)
        source.write_bytes(second_original)
        # Its name now holds a file of other bytes, with the first original still beside it.
        refused = service._repair_truncated_frame(source)
        assert refused["outcome"] == "failed"
        assert "earlier repair of this file is not finished" in refused["message"]
        assert source.read_bytes() == second_original
        assert [receipt.operation_id for receipt in _receipts(service, source)] == [first]


def test_the_database_allows_one_open_receipt_per_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "one-open")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _stopped_trim(service, source, monkeypatch, "moved_aside")
        with pytest.raises(IntegrityError), service.session_factory.begin() as session:
            AudioRepairRepository(session).add(
                operation_id="f" * 32,
                inventory_record_id=None,
                path=source,
                removed_bytes=1,
                before_size=2,
                before_sha256="a" * 64,
                after_size=1,
                after_sha256="b" * 64,
                backup_path=None,
                state="pending",
            )


def test_another_spelling_of_the_file_is_the_same_file(tmp_path: Path) -> None:
    source = tmp_path / "Music" / "Song.mp3"
    source.parent.mkdir()
    source.write_bytes(b"x")
    other = tmp_path / "Music" / ".." / "Music" / "Song.mp3"
    with (
        trims.active_intent(source),
        pytest.raises(trims.SourceBusyError, match="still running"),
        trims.active_intent(other),
    ):
        pass
    with trims.active_intent(other):
        assert trims.source_is_busy(source)
    assert not trims.source_is_busy(source)


# ---- an Undo stopped in the middle of its own swap -----------------------------------------------


def _stopped_undo(
    service: AutomationService, source: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> tuple[str, bytes, bytes]:
    """A finished trim whose Undo stops after ``step``: its id, the original and the repaired
    bytes."""

    (receipt,) = _receipts(service, source)
    repaired = source.read_bytes()
    with monkeypatch.context() as patch:
        _stop_after(patch, {"moved_aside": "_rename_with_retry", "published": "_publish"}[step])
        with pytest.raises(_Stop):
            service.undo_truncated_frame_repair(receipt.operation_id)
    assert receipt.backup_path is not None
    return receipt.operation_id, receipt.backup_path.read_bytes(), repaired


@pytest.mark.parametrize("recovery", ["start_up", "undo"])
def test_an_undo_stopped_with_the_repaired_file_moved_aside(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    seeded, service = _seeded(tmp_path, f"undo-moved-{recovery}")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _execute(service, source)
        operation, original, repaired = _stopped_undo(service, source, monkeypatch, "moved_aside")
        assert not source.exists()
        (open_receipt,) = _receipts(service, source)
        assert open_receipt.state == "undo_pending"
        (row,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.key == f"audio_repair:{operation}"
        ]
        assert row.title == "Undo of a final frame repair not finished"
        assert row.undo_operation_id == operation

        if recovery == "start_up":
            # The repaired file goes back: the repair is in effect again, and Undo works.
            assert _recover(service) == (1, 0)
            assert source.read_bytes() == repaired
            (receipt,) = _receipts(service, source)
            assert receipt.state == "done" and receipt.undone_at is None
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert source.read_bytes() == original
        assert _private(source) == []
        (undone,) = _receipts(service, source)
        assert undone.state == "done" and undone.undone_at is not None
        assert _inventory(service, source) == _identity(source)


@pytest.mark.parametrize("recovery", ["start_up", "undo"])
def test_an_undo_stopped_after_the_original_took_the_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recovery: str
) -> None:
    seeded, service = _seeded(tmp_path, f"undo-published-{recovery}")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _execute(service, source)
        operation, original, _repaired = _stopped_undo(service, source, monkeypatch, "published")
        assert source.read_bytes() == original
        if recovery == "start_up":
            assert _recover(service) == (1, 0)
        else:
            assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert source.read_bytes() == original
        assert _private(source) == []
        (undone,) = _receipts(service, source)
        assert undone.state == "done" and undone.undone_at is not None
        assert undone.backup_path is None
        assert _inventory(service, source) == _identity(source)
        with pytest.raises(ValueError, match="already undone"):
            service.undo_truncated_frame_repair(operation)


def test_an_undo_stopped_before_its_projection_is_projected_at_the_next_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-projection")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        operation = str(_execute(service, source)["operation_id"])
        with monkeypatch.context() as patch:
            patch.setattr(trims, "_project", _raise_stop)
            with pytest.raises(_Stop):
                service.undo_truncated_frame_repair(operation)
        (owed,) = _receipts(service, source)
        assert owed.undone_at is not None and owed.projection_pending
        assert owed.backup_path is not None and owed.backup_path.exists()
        assert _inventory(service, source) != _identity(source)
        assert _recover(service) == (1, 0)
        assert _inventory(service, source) == _identity(source)
        assert not owed.backup_path.exists()


def test_an_undo_that_settles_a_stopped_one_reports_an_owed_projection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-settles-owed")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _execute(service, source)
        operation, original, _repaired = _stopped_undo(service, source, monkeypatch, "published")

        def locked(*_args: Any, **_kwargs: Any) -> None:
            raise OSError("synthetic: the database is busy")

        with monkeypatch.context() as patch:
            patch.setattr(trims, "_project", locked)
            settled = service.undo_truncated_frame_repair(operation)
        assert settled["outcome"] == "undone" and settled["projection_pending"] is True
        assert source.read_bytes() == original
        assert _recover(service) == (1, 0)
        assert _inventory(service, source) == _identity(source)


def test_an_undo_whose_name_another_file_took_stays_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-taken")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _execute(service, source)
        operation, original, repaired = _stopped_undo(service, source, monkeypatch, "moved_aside")
        arrival = b"another program wrote this file while the name was free"
        source.write_bytes(arrival)
        assert _recover(service) == (0, 1)
        assert source.read_bytes() == arrival
        (holder,) = [path for path in _private(source) if path.is_dir()]
        assert (holder / "original").read_bytes() == repaired
        with pytest.raises(ValueError, match="Another file holds the name"):
            service.undo_truncated_frame_repair(operation)
        source.rename(source.with_name("arrival.mp3"))
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert source.read_bytes() == original


def test_a_file_moved_away_during_a_stopped_undo_is_not_recreated_at_start_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-moved-away")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        _execute(service, source)
        operation, original, _repaired = _stopped_undo(service, source, monkeypatch, "published")
        for folder in _private(source):
            if folder.is_dir():
                (folder / "original").unlink(missing_ok=True)
                folder.rmdir()
        source.rename(source.with_name("Moved by its owner.mp3"))
        assert _recover(service) == (0, 1)
        assert not source.exists()
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert source.read_bytes() == original


def test_an_undo_refused_in_the_middle_leaves_the_repair_in_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-refused")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        operation = str(_execute(service, source)["operation_id"])
        repaired = source.read_bytes()
        arrival = b"written between Undo's check and its swap"
        promote = trim._promote_verified

        def change_then_promote(staged: Path, target: Path, **kwargs: Any) -> None:
            target.write_bytes(arrival)
            promote(staged, target, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(trim, "_promote_verified", change_then_promote)
            with pytest.raises(RuntimeError, match="Undo was refused"):
                service.undo_truncated_frame_repair(operation)
        assert source.read_bytes() == arrival
        assert _private(source) == []
        (receipt,) = _receipts(service, source)
        assert receipt.state == "done" and receipt.undone_at is None
        source.write_bytes(repaired)
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"


def test_a_trim_is_refused_while_an_undo_of_the_file_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-runs")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        operation = str(_execute(service, source)["operation_id"])
        promote = trim._promote_verified
        during: list[Any] = []

        def look_then_promote(staged: Path, target: Path, **kwargs: Any) -> None:
            during.append(service._repair_truncated_frame(source)["message"])
            with pytest.raises(ValueError, match="still running"):
                service.undo_truncated_frame_repair(operation)
            during.append(_recover(service))
            promote(staged, target, **kwargs)

        monkeypatch.setattr(trim, "_promote_verified", look_then_promote)
        assert service.undo_truncated_frame_repair(operation)["outcome"] == "undone"
        assert "still running" in during[0] and during[1] == (0, 0)
