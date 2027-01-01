"""0.8.64: the sixth review of the repair receipts: no copy goes without a judged audit.

The first four tests are the review's probes as written (its two desktop probes are in
``tests/ui/test_v0864_repair_cleanup_ui.py``). Added:

* a file the Library has no row for (not scanned, outside the Library folders, another spelling
  of its name) is audited in memory, told which file was proven, and nothing is saved. Both
  copies go only when that audit judged the file; otherwise the step waits and is listed;
* once the name no longer holds the proven file (its time touched, its bytes written again),
  nothing goes and the step waits. A touched file is judged once the Library read it again;
* **Keep both copies** clears the file's saved check, so the next audit reads it again;
* the test hold is set where the check is defined, so no load order can miss it.

The seventh review's three findings follow (its probes as written, then mine):

* a row that knows another snapshot (a touched file, or a folder no scan visits any more) no
  longer makes the step wait for a scan: the file is judged in memory, as one with no row, and
  the row is left to the scan;
* **Keep both copies** resets only a failed check of the receipt's own proven file, as the row
  knows it: not a clean audit of a file written since, nor a judged one;
* **Keep both copies** looks at the file before its database transaction.

The eighth review's finding: while another program holds the file without sharing it, Keep both
copies tries a few times, then refuses, plainly (nothing changes, the step still waits). So the
failed check is never left for good just because the file was busy for a moment.

All media are synthetic temporary fixtures.
"""

from __future__ import annotations

import errno
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mutagen import MutagenError
from tests.retry_clock import clock_with_sleep
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded, _truncated
from tests.unit.automation.test_v0864_frame_trim_pending_receipt import (
    _execute,
    _private,
    _receipts,
)

from beatneat.application import audio_integrity, filesystem_safety
from beatneat.application import frame_trim_receipts as receipts
from beatneat.audio import id3_reader
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.source_damage import classify_source_integrity

# ---- helpers (the review's) ----------------------------------------------------------------------


def _record(service: Any, source: Path) -> Any:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None
    return record


def _io_error_as_mutagen_raises_it() -> Exception:
    try:
        raise OSError(errno.EIO, "synthetic read interrupted")
    except OSError as error:
        try:
            raise MutagenError(error)
        except MutagenError as wrapped:
            return wrapped


def _failing_technical_read(*targets: Path) -> Any:
    """``id3_reader.MP3`` whose read of ``targets`` hits an I/O error (Mutagen's own shape)."""

    factory = id3_reader.MP3

    def mp3(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) in targets:
            raise _io_error_as_mutagen_raises_it()
        return factory(path, *args, **kwargs)

    return mp3


def _copies(seeded: Any, source: Path) -> list[bytes]:
    found = sorted(seeded.backup_directory.rglob(source.name))
    found.extend(holder / "original" for holder in _private(source))
    return [path.read_bytes() for path in found if path.exists()]


# ---- the review's probes -------------------------------------------------------------------------


def test_f1_no_library_row_releases_both_copies_without_any_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An API/MCP/CLI repair of a file the Library has no row for (``no_row``): the receipt never
    audits the file, and both full copies go, although the parser cannot read it."""

    seeded, service = _seeded(tmp_path, "no-row", backup_strategy="database_history")
    unscanned = seeded.source_path.with_name("Synthetic Unscanned Track.mp3")
    with closing(service):
        unscanned.write_bytes(_truncated(seeded.source_path.read_bytes()))
        original = unscanned.read_bytes()
        with service.session_factory() as session:
            assert InventoryRepository(session).get_by_path(unscanned) is None
        audited: list[Path] = []
        real_audit = audio_integrity.inspect_audio_integrity

        def counted(record: Any, **kwargs: Any) -> Any:
            audited.append(record.path)
            return real_audit(record, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "inspect_audio_integrity", counted)
            patch.setattr(id3_reader, "MP3", _failing_technical_read(unscanned))
            item = _execute(service, unscanned)
            # The parser can't read it (on e909027b5: reads_complete is False).
            assert getattr(id3_reader.inspect_mp3(unscanned), "reads_complete", False) is False
        assert item["outcome"] == "repaired" and unscanned.read_bytes() != original
        (receipt,) = _receipts(service, unscanned)
        # Expected under the round's rule: no fully judged audit, so both copies stay, step owed.
        assert (receipt.projection_pending, _copies(seeded, unscanned)) == (
            True,
            [original, original],
        ), f"audits run: {audited}; copies left: {len(_copies(seeded, unscanned))}"


def test_f2_keep_both_copies_leaves_a_failed_reads_damaged_verdict_for_good(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-verdict", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(id3_reader, "MP3", _failing_technical_read(source))
            item = _execute(service, source)
        assert item["projection_pending"] is True
        record = _record(service, source)
        saved = classify_source_integrity(
            record.audio_integrity_state, record.audio_integrity_findings
        )
        assert saved.classification == "damaged"  # what the failed read saved
        # The file reads fine again; the owner chooses Keep both copies from the notice.
        assert audio_integrity.inspect_audio_integrity(record).fully_judged
        assert service.keep_frame_trim_copies(item["operation_id"])["kept"] is True
        assert _copies(seeded, source) == [original, original]  # nothing deleted (good)
        assert receipts.recover_pending_frame_trims(service.session_factory).examined == 0
        service.scan(selected_files=[source])  # "left to the next scan"
        record = _record(service, source)
        status = classify_source_integrity(
            record.audio_integrity_state, record.audio_integrity_findings
        )
        # Expected: a verdict saved from a read that failed is not left as the file's verdict
        # once nothing will read it again.
        assert status.classification != "damaged", (
            record.audio_integrity_state,
            record.audio_integrity_findings,
        )


@pytest.mark.parametrize("change", ["time_touched", "bytes_rewritten"])
def test_f4_an_unjudged_receipt_releases_the_moved_aside_original_once_the_name_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    seeded, service = _seeded(tmp_path, f"name-{change}", backup_strategy="database_history")
    source = seeded.source_path

    def unreadable_samples(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError(errno.EIO, "synthetic audit sample read interrupted")

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            # A read error the receipt treats as "not judged" on both heads (read_failed).
            patch.setattr(audio_integrity, "_read_mpeg_samples", unreadable_samples)
            patch.setattr(audio_integrity, "unreachable_failure", lambda *_args: False)
            item = _execute(service, source)
        assert item["projection_pending"] is True  # the audit did not judge the repaired file
        repaired = source.read_bytes()
        stamp = source.stat()
        if change == "time_touched":  # same bytes; a program touched its time
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 7_000_000_000))
        else:  # a tag write after the repair (Full Auto's write, another tagger)
            source.write_bytes(repaired[:-1] + bytes([repaired[-1] ^ 0x01]))
        judged: list[bool] = []
        real_audit = audio_integrity.inspect_audio_integrity

        def spied(record: Any, **kwargs: Any) -> Any:
            result = real_audit(record, **kwargs)
            judged.append(bool(getattr(result, "fully_judged", False)))
            return result

        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "inspect_audio_integrity", spied)
            receipts.recover_pending_frame_trims(service.session_factory)
        (receipt,) = _receipts(service, source)
        if change == "time_touched":
            # The seventh review: the same bytes, so the file is still proven; its row knows the
            # earlier time, so it is judged in memory, and only the recovery backup stays.
            assert judged == [True]
            assert (receipt.projection_pending, _copies(seeded, source)) == (False, [original])
            return
        # Expected under the round's rule: no fully judged audit, so both copies stay (or at
        # least the step stays owed and visible).
        assert (receipt.projection_pending, _copies(seeded, source)) == (
            True,
            [original, original],
        ), f"judged: {judged}; copies left: {len(_copies(seeded, source))}"


# ---- a file with no Library row is judged in memory ----------------------------------------------


def _unscanned(seeded: Any, service: Any) -> tuple[Path, bytes]:
    unscanned = seeded.source_path.with_name("Synthetic Unscanned Track.mp3")
    unscanned.write_bytes(_truncated(seeded.source_path.read_bytes()))
    with service.session_factory() as session:
        assert InventoryRepository(session).get_by_path(unscanned) is None
    return unscanned, unscanned.read_bytes()


def test_a_file_with_no_row_is_judged_in_memory_and_nothing_is_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "no-row-judged", backup_strategy="database_history")
    with closing(service):
        unscanned, _original = _unscanned(seeded, service)
        told: list[object] = []
        real_audit = audio_integrity.inspect_audio_integrity

        def spied(record: Any, **kwargs: Any) -> Any:
            told.append(kwargs.get("expected_file"))
            return real_audit(record, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "inspect_audio_integrity", spied)
            item = _execute(service, unscanned)
        assert item["outcome"] == "repaired" and "projection_pending" not in item
        found = unscanned.stat()
        assert told == [(found.st_dev, found.st_ino)]  # the proven file, and no other
        (done,) = _receipts(service, unscanned)
        assert not done.projection_pending and done.backup_path.read_bytes() == _original
        assert _copies(seeded, unscanned) == [_original]
        with service.session_factory() as session:  # nothing was saved for it
            assert InventoryRepository(session).get_by_path(unscanned) is None


def test_a_file_with_no_row_that_cant_be_read_waits_and_is_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "no-row-waits", backup_strategy="database_history")
    with closing(service):
        unscanned, original = _unscanned(seeded, service)
        with monkeypatch.context() as patch:
            patch.setattr(id3_reader, "MP3", _failing_technical_read(unscanned))
            item = _execute(service, unscanned)
            assert item["projection_pending"] is True
            assert [owed["operation_id"] for owed in service.frame_trim_cleanups_owed()] == [
                item["operation_id"]
            ]
            assert service.retry_frame_trim_cleanups() == {"resolved": 0, "unresolved": 1}
            assert _copies(seeded, unscanned) == [original, original]
        # It reads again: the next try judges it, and both copies go.
        assert service.retry_frame_trim_cleanups() == {"resolved": 1, "unresolved": 0}
        assert service.frame_trim_cleanups_owed() == []
        assert _copies(seeded, unscanned) == [original]


# ---- the name no longer holds the proven file ----------------------------------------------------


def _owed_after_a_failed_read(
    service: Any, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, bytes]:
    source = seeded.source_path
    original = _truncate_seeded(service, seeded)
    with monkeypatch.context() as patch:
        patch.setattr(id3_reader, "MP3", _failing_technical_read(source))
        item = _execute(service, source)
    assert item["projection_pending"] is True
    return str(item["operation_id"]), original


def test_a_touched_file_is_judged_in_memory_and_its_row_left_to_the_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The seventh review: a touched file's row knows the earlier time. The next try judges the
    file in memory, both copies go, and the row is left as it was for the next scan."""

    seeded, service = _seeded(tmp_path, "touched", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        _operation, _original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        stamp = source.stat()
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 7_000_000_000))
        row = _record(service, source)
        told: list[object] = []
        real_audit = audio_integrity.inspect_audio_integrity

        def spied(record: Any, **kwargs: Any) -> Any:
            told.append((record.id, kwargs.get("expected_file")))
            return real_audit(record, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "inspect_audio_integrity", spied)
            assert service.retry_frame_trim_cleanups() == {"resolved": 1, "unresolved": 0}
        found = source.stat()
        assert told == [(0, (found.st_dev, found.st_ino))]  # in memory, told the proven file
        (done,) = _receipts(service, source)
        assert not done.projection_pending and _copies(seeded, source) == [_original]
        after = _record(service, source)  # nothing saved: the scan reads the file
        assert (after.size_bytes, after.modified_time_ns, after.audio_integrity_state) == (
            row.size_bytes,
            row.modified_time_ns,
            row.audio_integrity_state,
        )


def test_a_stale_row_whose_file_cant_be_read_still_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "touched-unread", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        _operation, original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        stamp = source.stat()
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 7_000_000_000))
        with monkeypatch.context() as patch:
            patch.setattr(id3_reader, "MP3", _failing_technical_read(source))
            assert service.retry_frame_trim_cleanups() == {"resolved": 0, "unresolved": 1}
        assert _copies(seeded, source) == [original, original]


def test_a_file_written_again_keeps_both_copies_until_the_owner_keeps_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "written", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        repaired = source.read_bytes()
        source.write_bytes(repaired[:-1] + bytes([repaired[-1] ^ 0x01]))
        for _ in range(2):
            assert service.retry_frame_trim_cleanups() == {"resolved": 0, "unresolved": 1}
            assert _copies(seeded, source) == [original, original]
        assert [owed["operation_id"] for owed in service.frame_trim_cleanups_owed()] == [operation]
        assert service.keep_frame_trim_copies(operation)["kept"] is True
        assert service.frame_trim_cleanups_owed() == []
        assert _copies(seeded, source) == [original, original]


# ---- Keep both copies: the next audit reads the file again ---------------------------------------


def test_keep_both_copies_clears_the_files_saved_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-clears", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        assert _record(service, source).audio_integrity_state == "fail"
        assert service.keep_frame_trim_copies(operation)["kept"] is True
        record = _record(service, source)
        assert (record.audio_integrity_state, record.audio_integrity_findings) == (
            "not_checked",
            None,
        )
        assert record.integrity_class == "not_checked"  # an audit pass reads it again
        assert _copies(seeded, source) == [original, original]


@contextmanager
def _never_held(*_args: Any) -> Iterator[None]:
    yield None


def test_keep_both_copies_leaves_a_judged_check_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The seventh review: the audit judged the file, but the hold failed, so the step waits.
    Keep both copies keeps that judged check: only a failed one is reset."""

    seeded, service = _seeded(tmp_path, "keep-judged", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "held_proof", _never_held)
            item = _execute(service, source)
        assert item["projection_pending"] is True
        judged = _record(service, source).audio_integrity_state
        assert judged in {"pass", "attention"}
        assert service.keep_frame_trim_copies(item["operation_id"])["kept"] is True
        assert _record(service, source).audio_integrity_state == judged
        assert _copies(seeded, source) == [original, original]


def test_keep_both_copies_leaves_a_failed_check_of_a_file_written_since(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The seventh review: the file was written again after the repair (cut short once more),
    rescanned and judged a failure. That judged failure is about another file than the one the
    receipt proves, so Keep both copies leaves it."""

    seeded, service = _seeded(tmp_path, "keep-written-fail", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, _original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        source.write_bytes(_truncated(source.read_bytes()))
        service.scan(selected_files=[source])

        class _Never:
            def is_cancelled(self) -> bool:
                return False

        audited = audio_integrity.AudioIntegrityAuditService(service.session_factory).audit(
            [_record(service, source)], _Never()
        )
        assert len(audited.results) == 1 and audited.results[0].fully_judged
        assert _record(service, source).audio_integrity_state == "fail"
        assert service.keep_frame_trim_copies(operation)["kept"] is True
        assert _record(service, source).audio_integrity_state == "fail"


def test_keep_both_copies_leaves_the_check_of_another_file_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-other", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, _original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        stamp = source.stat()
        os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 7_000_000_000))
        assert service.keep_frame_trim_copies(operation)["kept"] is True
        # The row knows the file as it was: its saved check is about that snapshot, and the next
        # scan replaces it.
        assert _record(service, source).audio_integrity_state == "fail"


# ---- the test hold -------------------------------------------------------------------------------


def test_the_test_hold_is_set_where_the_check_is_defined() -> None:
    """``tests/conftest.py`` replaces ``filesystem_safety.files_can_be_held`` for every test, and
    the receipts read it there at each call: no load order can miss it (Linux CI)."""

    assert filesystem_safety.files_can_be_held() is True
    assert filesystem_safety.files_can_be_held.__module__ != filesystem_safety.__name__
    assert not hasattr(receipts, "files_can_be_held")


# ---- the seventh review's probes, as written (their helper renamed: mine has the name) ---------


def _owed_after_a_failed_read_as_written(
    service: Any, seeded: Any, monkeypatch: pytest.MonkeyPatch
) -> str:
    """A repair whose receipt audit hit an I/O error in the parser: the step waits, the row
    follows the repaired file, and a fail verdict from the failed read is saved."""

    with monkeypatch.context() as patch:
        patch.setattr(id3_reader, "MP3", _failing_technical_read(seeded.source_path))
        item = _execute(service, seeded.source_path)
    assert item["outcome"] == "repaired" and item["projection_pending"] is True
    return str(item["operation_id"])


def _touch(path: Path, seconds: int = 7) -> None:
    found = path.stat()
    os.utime(path, ns=(found.st_atime_ns, found.st_mtime_ns + seconds * 1_000_000_000))


def _snapshot_of(record: Any, source: Path) -> Any:
    found = source.stat()
    return SimpleNamespace(
        id=record.id,
        path=source,
        size_bytes=found.st_size,
        modified_time_ns=found.st_mtime_ns,
        fingerprint_duration_seconds=None,
    )


def test_g1_a_stale_row_no_scan_visits_waits_for_good_although_the_file_is_judged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "unvisited", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        service.add_root(seeded.media_directory)
        original = _truncate_seeded(service, seeded)
        _owed_after_a_failed_read_as_written(service, seeded, monkeypatch)
        _touch(source)  # same bytes; a program touched its time
        service.remove_root(seeded.media_directory)  # its rows stay; no scan visits it again
        elsewhere = tmp_path / "Other Music"
        elsewhere.mkdir()
        service.add_root(elsewhere)
        service.scan(roots=[elsewhere])  # a normal scan
        for _ in range(3):  # three starts
            receipts.recover_pending_frame_trims(service.session_factory)
        record = _record(service, source)
        found = source.stat()
        # The row still knows the older snapshot; no scan will tell it otherwise.
        assert (record.size_bytes, record.modified_time_ns) != (found.st_size, found.st_mtime_ns)
        judged_now = audio_integrity.inspect_audio_integrity(_snapshot_of(record, source))
        assert judged_now.fully_judged  # the file at the name is healthy and judged in memory
        (receipt,) = _receipts(service, source)
        kept = _copies(seeded, source)
        # The seventh review's fix releases both copies after the judged audit (the probe as
        # written asserted they were kept while the step waited: no longer the case).
        assert kept == [original]
        # Expected: a judged, proven file finishes its step (as a file with no row does).
        assert not receipt.projection_pending, "still waiting after three starts and a scan"


def test_g2_keep_both_copies_clears_a_clean_audit_of_a_file_written_after_the_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-clean", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        _truncate_seeded(service, seeded)
        operation = _owed_after_a_failed_read_as_written(service, seeded, monkeypatch)
        # Another tagger writes the file after the repair (an ID3v1 trailer); the owner rescans
        # and audits it: a clean audit of the file as it is now.
        source.write_bytes(source.read_bytes() + b"TAG" + b"Synthetic Title".ljust(125, b"\x00"))
        service.scan(selected_files=[source])
        record = _record(service, source)

        class _Never:
            def is_cancelled(self) -> bool:
                return False

        audited = audio_integrity.AudioIntegrityAuditService(service.session_factory).audit(
            [record], _Never()
        )
        assert len(audited.results) == 1 and audited.results[0].fully_judged
        clean = _record(service, source).audio_integrity_state
        assert clean in {"pass", "attention"}
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 1
        assert service.keep_frame_trim_copies(operation)["kept"] is True
        # Expected: only a check saved from the receipt's failed read is reset.
        assert _record(service, source).audio_integrity_state == clean


def test_g3_keep_both_copies_stats_the_file_while_holding_the_write_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-lock", backup_strategy="database_history")
    source = seeded.source_path
    database = seeded.app_paths.database_path
    with closing(service):
        _truncate_seeded(service, seeded)
        operation = _owed_after_a_failed_read_as_written(service, seeded, monkeypatch)
        real_stat = Path.stat
        seen: list[str] = []

        def stat(path: Path, *args: Any, **kwargs: Any) -> Any:
            if path == source and not seen:
                other = sqlite3.connect(str(database), timeout=0)
                try:
                    other.execute("BEGIN IMMEDIATE")
                    other.execute("ROLLBACK")
                    seen.append("free")
                except sqlite3.OperationalError as error:
                    seen.append(str(error))  # a NAS that does not answer holds every writer here
                finally:
                    other.close()
            return real_stat(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "stat", stat)
            assert service.keep_frame_trim_copies(operation)["kept"] is True
        # Expected: the file is looked at before (or after) the write transaction.
        assert seen == ["free"], seen


# ---- the eighth review: Keep while another program holds the file -------------------------------


@contextmanager
def _held_exclusively(path: Path) -> Iterator[None]:
    """Another program has the file open without sharing (Windows): every other open fails with
    a sharing violation until it lets go. (The review's helper, as written.)"""

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    create = kernel32.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    handle = create(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle != ctypes.c_void_p(-1).value
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing violation")
def test_h1_keep_while_another_program_holds_the_file_leaves_the_failed_verdict_for_good(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's probe. With its preferred fix Keep refuses while the file is held, so the
    probe's "kept" line inside the hold now expects the refusal; Keep runs once it is free."""

    seeded, service = _seeded(tmp_path, "keep-locked", backup_strategy="database_history")
    source = seeded.source_path
    monkeypatch.setattr(receipts, "time", clock_with_sleep())
    with closing(service):
        original = _truncate_seeded(service, seeded)
        operation = _owed_after_a_failed_read_as_written(service, seeded, monkeypatch)
        assert _record(service, source).audio_integrity_state == "fail"  # from the failed read
        with _held_exclusively(source):  # a player or tagger has it for a moment
            with pytest.raises(ValueError, match="in use by another program"):
                service.keep_frame_trim_copies(operation)
            assert [owed["operation_id"] for owed in service.frame_trim_cleanups_owed()] == [
                operation
            ]
        assert service.keep_frame_trim_copies(operation)["kept"] is True
        assert _copies(seeded, source) == [original, original]  # nothing deleted (good)
        # The file is free and readable again; nothing will read it again.
        record = _record(service, source)
        assert audio_integrity.inspect_audio_integrity(record).fully_judged
        assert receipts.recover_pending_frame_trims(service.session_factory).examined == 0
        service.scan(selected_files=[source])
        # Expected: a check saved from a read that failed is no verdict, and once nothing will
        # read the file again it does not stay as the file's verdict.
        assert _record(service, source).audio_integrity_state != "fail"


class _SharingViolation(PermissionError):
    winerror = 32  # ERROR_SHARING_VIOLATION, on any system


class _AccessDenied(PermissionError):
    winerror = 5  # ERROR_ACCESS_DENIED: not a busy file


def test_keep_tries_again_while_the_file_is_busy_for_a_moment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-busy-moment", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, _original = _owed_after_a_failed_read(service, seeded, monkeypatch)
        real_proof = receipts.proven_identity
        tries: list[int] = []
        waits: list[float] = []

        def busy_twice(path: Path, digest: str) -> Any:
            tries.append(1)
            if len(tries) <= 2:
                raise _SharingViolation(errno.EACCES, "synthetic sharing violation")
            return real_proof(path, digest)

        with monkeypatch.context() as patch:
            patch.setattr(receipts, "proven_identity", busy_twice)
            patch.setattr(receipts, "time", clock_with_sleep(waits.append))
            assert service.keep_frame_trim_copies(operation)["kept"] is True
        assert len(tries) == 3 and len(waits) == 2 and sum(waits) < 2
        assert _record(service, source).audio_integrity_state == "not_checked"


def test_keep_refuses_while_the_file_stays_busy_and_nothing_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "keep-busy", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, original = _owed_after_a_failed_read(service, seeded, monkeypatch)

        def always_busy(_path: Path, _digest: str) -> Any:
            raise _SharingViolation(errno.EACCES, "synthetic sharing violation")

        with monkeypatch.context() as patch:
            patch.setattr(receipts, "proven_identity", always_busy)
            patch.setattr(receipts, "time", clock_with_sleep())
            with pytest.raises(ValueError) as refused:
                service.keep_frame_trim_copies(operation)
        assert str(refused.value) == (
            "The repaired file is in use by another program, so nothing changed. Try again once "
            "it is closed."
        )
        assert [owed["operation_id"] for owed in service.frame_trim_cleanups_owed()] == [operation]
        assert _record(service, source).audio_integrity_state == "fail"
        assert _copies(seeded, source) == [original, original]


def test_keep_goes_ahead_when_the_file_cant_be_read_for_another_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Access denied for good, or another read error, is no busy file: Keep closes the step and
    the failed check stays (a file that can't be read)."""

    seeded, service = _seeded(tmp_path, "keep-denied", backup_strategy="database_history")
    source = seeded.source_path
    with closing(service):
        operation, original = _owed_after_a_failed_read(service, seeded, monkeypatch)

        def denied(_path: Path, _digest: str) -> Any:
            raise _AccessDenied(errno.EACCES, "synthetic access denied")

        with monkeypatch.context() as patch:
            patch.setattr(receipts, "proven_identity", denied)
            patch.setattr(
                receipts, "time", clock_with_sleep(lambda _seconds: pytest.fail("no retry"))
            )
            assert service.keep_frame_trim_copies(operation)["kept"] is True
        assert service.frame_trim_cleanups_owed() == []
        assert _record(service, source).audio_integrity_state == "fail"
        assert _copies(seeded, source) == [original, original]
