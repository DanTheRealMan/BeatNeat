"""0.8.64: the fifth review of the repair receipts, and what it led to.

The first nine tests are the review's probes as written. Added:

* a full copy of the original goes only after an audit that judged the file through every read
  (the bounded samples, and the parser's tag and technical reads): an inspection says so
  positively (``reads_complete``, ``fully_judged``), and an I/O error in any read keeps both
  copies and the step owed. A file that is no audio is still a verdict;
* where the repaired file can't be held (not Windows), no full copy goes; and the moved-aside
  original goes on the strength of the backup only while the backup is held;
* an owed step is listed, can be tried again now, or the owner can keep both copies and stop the
  retries; Activity says the cleanup is waiting.

All media are synthetic temporary fixtures.
"""

from __future__ import annotations

import dataclasses
import errno
import os
import stat
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from mutagen import MutagenError
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded
from tests.unit.automation.test_v0864_frame_trim_pending_receipt import (
    _execute,
    _private,
    _receipts,
)

from beatneat.application import audio_integrity, filesystem_safety
from beatneat.application import frame_trim_receipts as receipts
from beatneat.application import truncated_frame_repair as trim
from beatneat.application.activity_feed import read_activity
from beatneat.audio import id3_reader, read_failures
from beatneat.audio.mpeg_duration import measure_mpeg_duration
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.source_damage import classify_source_integrity

if TYPE_CHECKING:
    from typing import IO

# ---- the review's probes -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("parser", "expected_finding"),
    [("ID3", "parser_failed"), ("MP3", "duration_missing")],
)
def test_receipt_does_not_release_copies_after_parser_io_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parser: str, expected_finding: str
) -> None:
    seeded, service = _seeded(tmp_path, "parser-read", backup_strategy="database_history")
    source = seeded.source_path
    audit = audio_integrity.AudioIntegrityAuditService.audit
    factory = getattr(id3_reader, parser)
    read_failures: list[Path] = []
    findings: list[str] = []

    def fail_one_parser_read(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == source:
            read_failures.append(path)
            raise OSError(errno.EIO, "synthetic parser read interrupted")
        return factory(path, *args, **kwargs)

    def capture(instance: Any, *args: Any, **kwargs: Any) -> Any:
        with monkeypatch.context() as patch:
            patch.setattr(id3_reader, parser, fail_one_parser_read)
            batch = audit(instance, *args, **kwargs)
        findings.extend(finding.code for result in batch.results for finding in result.findings)
        return batch

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity.AudioIntegrityAuditService, "audit", capture)
            result = _execute(service, source)
        assert read_failures and expected_finding in findings
        assert result["outcome"] == "repaired"
        assert source.read_bytes() != original
        (receipt,) = _receipts(service, source)
        copies = list(seeded.backup_directory.rglob("*.mp3"))
        copies.extend(holder / "original" for holder in _private(source))
        assert (receipt.projection_pending, [path.read_bytes() for path in copies]) == (
            True,
            [original, original],
        ), findings


def test_recurring_read_fault_keeps_copies_and_allows_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "persistent-read", backup_strategy="database_history")
    source = seeded.source_path
    attempts: list[int] = []

    def failed_read(*_args: Any, **_kwargs: Any) -> Any:
        attempts.append(1)
        raise OSError(errno.EIO, "synthetic audit sample denied")

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "_read_mpeg_samples", failed_read)
            patch.setattr(audio_integrity, "unreachable_failure", lambda *_args: False)
            result = _execute(service, source)
            assert result["projection_pending"] is True
            (owed,) = _receipts(service, source)
            assert owed.backup_path is not None
            for _ in range(3):
                before = len(attempts)
                recovery = receipts.recover_pending_frame_trims(service.session_factory)
                assert len(attempts) == before + 1
                assert (recovery.examined, recovery.unresolved) == (1, 1)
                assert owed.backup_path.read_bytes() == original
                assert [(holder / "original").read_bytes() for holder in _private(source)] == [
                    original
                ]
            with service.session_factory() as session:
                record = InventoryRepository(session).get_by_path(source)
            assert record is not None
            status = classify_source_integrity(
                record.audio_integrity_state, record.audio_integrity_findings
            )
            # Record what the current shared classifier presents for a receipt-only failure.
            assert status.classification == "damaged"
            undone = service.undo_truncated_frame_repair(result["operation_id"])
            assert undone["outcome"] == "undone" and undone["projection_pending"] is True
            assert source.read_bytes() == original
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        assert not finished.projection_pending
        assert source.read_bytes() == original


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_existing_writer_defers_cleanup_and_closing_it_unblocks_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "writer-open", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", lambda *_args: "audit_pending")
            result = _execute(service, source)
        assert result["projection_pending"] is True
        (owed,) = _receipts(service, source)
        assert owed.backup_path is not None
        with source.open("r+b"):
            recovery = receipts.recover_pending_frame_trims(service.session_factory)
            assert recovery.unresolved == 1
            assert owed.backup_path.read_bytes() == original
            assert [(holder / "original").read_bytes() for holder in _private(source)] == [original]
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (done,) = _receipts(service, source)
        assert not done.projection_pending
        assert done.backup_path is not None and done.backup_path.read_bytes() == original


class _Interrupted(BaseException):
    """Simulate unwinding a stop before process exit."""


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_hold_closes_after_body_or_hash_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "synthetic.bin"
    source.write_bytes(b"synthetic samples")
    digest = sha256(source.read_bytes()).hexdigest()
    with pytest.raises(_Interrupted), trim.held_proof(source, digest) as held:
        assert held is not None
        raise _Interrupted
    with source.open("r+b"):
        pass

    def failed_hash(_handle: IO[bytes]) -> str:
        raise OSError(errno.EIO, "synthetic proof read failed")

    with monkeypatch.context() as patch:
        patch.setattr(trim, "_sha256_of", failed_hash)
        with (
            pytest.raises(OSError, match="synthetic proof read failed"),
            trim.held_proof(source, digest),
        ):
            pytest.fail("A failed hash must never produce a proof")
    with source.open("r+b"):
        pass


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_hold_closes_raw_descriptor_if_stream_creation_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "synthetic.bin"
    source.write_bytes(b"synthetic samples")
    digest = sha256(source.read_bytes()).hexdigest()
    raw_descriptors: list[int] = []

    def allocation_failed(descriptor: int, *_args: Any, **_kwargs: Any) -> Any:
        raw_descriptors.append(descriptor)
        raise MemoryError("synthetic stream allocation failed")

    try:
        with monkeypatch.context() as patch:
            # Model a failure before the wrapper takes ownership of the raw descriptor.
            patch.setattr(trim.os, "fdopen", allocation_failed)
            with (
                pytest.raises(MemoryError, match="synthetic stream allocation failed"),
                trim.held_proof(source, digest),
            ):
                pytest.fail("A failed stream must never produce a proof")
        assert len(raw_descriptors) == 1
        with source.open("r+b"):
            pass
    finally:
        for descriptor in raw_descriptors:
            try:
                os.close(descriptor)
            except OSError as error:
                if error.errno != errno.EBADF:
                    raise


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_read_only_file_and_existing_reader_allow_a_hold(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.bin"
    data = b"synthetic samples"
    source.write_bytes(data)
    source.chmod(stat.S_IREAD)
    try:
        with source.open("rb") as player, trim.held_proof(source, sha256(data).hexdigest()) as held:
            assert held is not None
            assert player.read() == data
    finally:
        source.chmod(stat.S_IREAD | stat.S_IWRITE)
    with source.open("r+b"):
        pass


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
def test_local_parent_rename_waits_until_file_hold_ends(tmp_path: Path) -> None:
    album = tmp_path / "Synthetic Album"
    album.mkdir()
    source = album / "synthetic.bin"
    data = b"synthetic samples"
    source.write_bytes(data)
    renamed = tmp_path / "Renamed Album"
    with trim.held_proof(source, sha256(data).hexdigest()) as held:
        assert held is not None
        with pytest.raises(OSError):
            album.rename(renamed)
        assert source.read_bytes() == data
    album.rename(renamed)
    assert (renamed / source.name).read_bytes() == data


@pytest.mark.skipif(os.name != "nt", reason="Windows reparse points")
def test_junction_is_refused_as_the_proven_object(tmp_path: Path) -> None:
    import _winapi

    album = tmp_path / "Synthetic Album"
    album.mkdir()
    source = album / "synthetic.bin"
    data = b"synthetic samples"
    source.write_bytes(data)
    alias = tmp_path / "Album Junction"
    _winapi.CreateJunction(str(album), str(alias))
    try:
        with trim.held_proof(alias, sha256(data).hexdigest()) as held:
            assert held is None
        assert source.read_bytes() == data
    finally:
        alias.rmdir()


# ---- A. a full copy goes only after an audit that judged the file through every read -------------


def _record(service: Any, source: Path) -> Any:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None
    return record


def _io_error_as_mutagen_raises_it() -> Exception:
    """Mutagen re-raises an I/O error as its own error, from inside the handler."""

    try:
        raise OSError(errno.EIO, "synthetic read interrupted")
    except OSError as error:
        try:
            raise MutagenError(error)
        except MutagenError as wrapped:
            return wrapped


def test_an_inspection_says_when_every_read_completed(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "reads-complete")
    with closing(service):
        result = id3_reader.inspect_mp3(seeded.source_path)
        assert result.status in {"ok", "no_id3"} and result.reads_complete


@pytest.mark.parametrize("parser", ["ID3", "MP3"])
def test_an_io_error_in_a_parser_read_is_no_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parser: str
) -> None:
    seeded, service = _seeded(tmp_path, f"parser-{parser.lower()}")

    def interrupted(*_args: Any, **_kwargs: Any) -> Any:
        raise _io_error_as_mutagen_raises_it()

    with closing(service):
        monkeypatch.setattr(id3_reader, parser, interrupted)
        result = id3_reader.inspect_mp3(seeded.source_path)
        assert not result.reads_complete


def test_an_io_error_measuring_the_length_is_noted(tmp_path: Path) -> None:
    with read_failures.recording() as failures:
        measured = measure_mpeg_duration(
            tmp_path / "missing.mp3",
            header_seconds=10.0,
            header_bitrate=128_000,
            frame_offset=0,
            has_vbr_header=False,
        )
    assert measured is None and len(failures) == 1


def test_a_file_that_is_not_audio_is_a_verdict(tmp_path: Path) -> None:
    source = tmp_path / "not audio.mp3"
    source.write_bytes(b"synthetic bytes that are no MPEG audio" * 64)
    result = id3_reader.inspect_mp3(source)
    assert result.technical.duration_seconds is None and result.reads_complete


def test_the_audit_is_fully_judged_only_when_every_read_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "fully-judged")
    source = seeded.source_path
    with closing(service):
        record = _record(service, source)
        assert audio_integrity.inspect_audio_integrity(record).fully_judged
        incomplete = dataclasses.replace(id3_reader.inspect_mp3(source), reads_complete=False)
        judged = audio_integrity.inspect_audio_integrity(record, inspector=lambda _path: incomplete)
        assert not judged.fully_judged
        monkeypatch.setattr(audio_integrity, "unreachable_failure", lambda *_args: False)
        monkeypatch.setattr(
            audio_integrity,
            "_read_mpeg_samples",
            lambda *_args: (_ for _ in ()).throw(OSError(errno.EIO, "synthetic")),
        )
        assert not audio_integrity.inspect_audio_integrity(record).fully_judged


# ---- B. without a hold, no full copy goes --------------------------------------------------------


def test_without_a_hold_both_copies_stay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seeded, service = _seeded(tmp_path, "no-hold", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(filesystem_safety, "files_can_be_held", lambda: False)
            item = _execute(service, source)
            assert item["outcome"] == "repaired" and "projection_pending" not in item
            (done,) = _receipts(service, source)
            assert not done.projection_pending
            assert done.backup_path is not None and done.backup_path.read_bytes() == original
            (holder,) = _private(source)
            assert (holder / "original").read_bytes() == original
            undone = service.undo_truncated_frame_repair(item["operation_id"])
            assert undone["outcome"] == "undone" and source.read_bytes() == original


def test_the_backup_never_stands_in_for_the_file_at_the_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sixth review: with no proof at the name, the moved-aside original no longer goes on
    the strength of the backup (held or not). Nothing goes, and the step waits."""

    seeded, service = _seeded(tmp_path, "backup-held", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", lambda *_args: "audit_pending")
            _execute(service, source)
        (owed,) = _receipts(service, source)
        backup = owed.backup_path
        assert backup is not None
        (holder,) = _private(source)
        source.rename(tmp_path / "renamed synthetic track.mp3")  # no proof at the name
        released: list[str] = []
        with monkeypatch.context() as patch:
            patch.setattr(
                receipts, "release_moved_aside", lambda *args, **_options: released.append("x")
            )
            assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 1
        assert released == []
        assert (holder / "original").read_bytes() == backup.read_bytes() == original
        (still,) = _receipts(service, source)
        assert still.projection_pending


# ---- D. an owed step is shown, and can be tried again or kept ------------------------------------


def _owed(service: Any, seeded: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[str, bytes]:
    original = _truncate_seeded(service, seeded)
    with monkeypatch.context() as patch:
        patch.setattr(receipts, "_project", lambda *_args: "audit_pending")
        item = _execute(service, seeded.source_path)
    assert item["projection_pending"] is True
    return str(item["operation_id"]), original


def test_an_owed_cleanup_is_listed_and_can_keep_both_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-both", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, original = _owed(service, seeded, monkeypatch)
        (owed,) = service.frame_trim_cleanups_owed()
        assert owed["operation_id"] == operation and owed["path"] == str(source)
        assert service.keep_frame_trim_copies(operation) == {
            "operation_id": operation,
            "kept": True,
        }
        assert service.frame_trim_cleanups_owed() == []
        (kept,) = _receipts(service, source)
        assert not kept.projection_pending
        assert kept.backup_path is not None and kept.backup_path.read_bytes() == original
        (holder,) = _private(source)
        assert (holder / "original").read_bytes() == original
        assert receipts.recover_pending_frame_trims(service.session_factory).examined == 0
        assert service.keep_frame_trim_copies(operation) == {
            "operation_id": operation,
            "kept": False,
        }


def test_try_again_now_finishes_an_owed_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "try-again", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        _, original = _owed(service, seeded, monkeypatch)
        assert service.retry_frame_trim_cleanups() == {"resolved": 1, "unresolved": 0}
        (done,) = _receipts(service, source)
        assert not done.projection_pending
        assert done.backup_path is not None and done.backup_path.read_bytes() == original
        assert _private(source) == [] and service.frame_trim_cleanups_owed() == []


def test_activity_says_the_cleanup_is_waiting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "activity-waiting", backup_strategy="database_history")
    with closing(service):
        operation, _original = _owed(service, seeded, monkeypatch)
        (row,) = [
            entry
            for entry in read_activity(service.session_factory).entries
            if entry.key == f"audio_repair:{operation}"
        ]
        assert row.title == "Repaired a final frame · cleanup waiting"
        assert "both copies of the original are kept" in row.detail
        assert row.undo_operation is not None
