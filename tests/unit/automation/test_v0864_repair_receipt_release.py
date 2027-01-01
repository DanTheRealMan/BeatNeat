"""0.8.64: the third review of the repair receipts, and what it led to.

The first ten tests are the review's probes as written. Added:

* the proof is checked again at each step that relies on it. A file put at the name with the same
  size and time (another file id) keeps the debt and both copies of the original: before the
  projection of a file the Library doesn't know, during the audit, and between the projection and
  the release (since the sixth review the moved-aside original stays there too);
* an audit that could not judge the file (it changed, or was unavailable) is no audit: the backup
  and the debt stay, and the next start finishes them;
* a moved-aside original that is gone is done; another file at its name is left, and closes the
  debt; one that can't be deleted now (a real open file) raises, and stays.

All media are synthetic temporary fixtures.
"""

from __future__ import annotations

import dataclasses
import os
import stat
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _seeded, _truncate_seeded
from tests.unit.automation.test_v0864_frame_trim_pending_receipt import (
    _execute,
    _private,
    _receipts,
)

from beatneat.application import audio_integrity
from beatneat.application import frame_trim_receipts as receipts
from beatneat.application import truncated_frame_repair as trim

# ---- the review's probes -------------------------------------------------------------------------


def test_real_unlink_sharing_error_keeps_moved_aside_copy_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "real-unlink-error", backup_strategy="database_history")
    source = seeded.source_path
    unlink = Path.unlink
    attempts: list[Path] = []

    def lock_retired(path: Path, *args: Any, **kwargs: Any) -> None:
        if path.name == "original" and path.parent.name.endswith(".frame-retired"):
            attempts.append(path)
            raise PermissionError("synthetic sharing violation at Path.unlink")
        unlink(path, *args, **kwargs)

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(Path, "unlink", lock_retired)
            item = _execute(service, source)
        assert item["outcome"] == "repaired"
        assert len(attempts) == trim._REPLACE_ATTEMPTS
        assert attempts[0].read_bytes() == original
        (owed,) = _receipts(service, source)
        assert owed.projection_pending and item.get("projection_pending") is True
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        assert _private(source) == []


def test_inaccessible_retired_name_keeps_cleanup_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "retired-lookup", backup_strategy="database_history")
    source = seeded.source_path
    lstat = os.lstat
    refused: list[Path] = []

    def deny_retired_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if isinstance(path, str | Path):
            candidate = Path(path)
            if candidate.name == "original" and candidate.parent.name.endswith(".frame-retired"):
                refused.append(candidate)
                raise PermissionError("synthetic temporary denial of the retired name")
        return lstat(path, *args, **kwargs)

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(os, "lstat", deny_retired_stat)
            item = _execute(service, source)
        assert item["outcome"] == "repaired" and refused
        assert refused[0].read_bytes() == original
        (owed,) = _receipts(service, source)
        assert owed.projection_pending and item.get("projection_pending") is True
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original


def test_audit_with_stale_snapshot_retains_backup_and_projection_debt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "audit-stale", backup_strategy="database_history")
    source = seeded.source_path
    audit = audio_integrity.AudioIntegrityAuditService.audit
    findings: list[str] = []

    def edit_mtime_then_audit(instance: Any, records: Any, cancellation: Any) -> Any:
        snapshot = source.stat()
        os.utime(source, ns=(snapshot.st_atime_ns, snapshot.st_mtime_ns + 2_000_000_000))
        batch = audit(instance, records, cancellation)
        findings.extend(finding.code for result in batch.results for finding in result.findings)
        return batch

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(
                audio_integrity.AudioIntegrityAuditService, "audit", edit_mtime_then_audit
            )
            item = _execute(service, source)
        assert item["outcome"] == "repaired" and findings == ["stale_inventory"]
        (owed,) = _receipts(service, source)
        assert owed.backup_path is not None and owed.backup_path.read_bytes() == original
        assert owed.projection_pending and item.get("projection_pending") is True


def test_proof_is_bound_to_file_used_for_projection_and_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "changed-after-proof", backup_strategy="database_history")
    source = seeded.source_path
    project = receipts._project
    replacement_inodes: list[tuple[int, int]] = []

    def replace_before_projection(
        session_factory: Any, path: Path, identity: Any, priors: Any
    ) -> Any:
        snapshot = path.stat()
        alternate = path.with_name("synthetic-replacement.bin")
        alternate.write_bytes(b"\0" * snapshot.st_size)
        os.utime(alternate, ns=(snapshot.st_atime_ns, snapshot.st_mtime_ns))
        alternate.replace(path)
        replacement = path.stat()
        assert (replacement.st_size, replacement.st_mtime_ns) == identity
        assert replacement.st_ino != snapshot.st_ino
        replacement_inodes.append((snapshot.st_ino, replacement.st_ino))
        return project(session_factory, path, identity, priors)

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", replace_before_projection)
            _execute(service, source)
        assert replacement_inodes and not any(source.read_bytes())
        (current,) = _receipts(service, source)
        retained = current.backup_path is not None and current.backup_path.read_bytes() == original
        assert retained, {
            "moved_aside_original_remains": any(
                (holder / "original").is_file() for holder in _private(source)
            ),
            "projection_pending": current.projection_pending,
        }


def test_undo_settles_the_retired_original_when_trim_audit_was_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "undo-with-retired", backup_strategy="database_history")
    source = seeded.source_path

    def unreachable(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("synthetic share interruption at the trim audit")

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "_read_mpeg_samples", unreachable)
            patch.setattr(audio_integrity, "unreachable_failure", lambda *_args: True)
            trimmed = _execute(service, source)
        assert trimmed["outcome"] == "repaired" and trimmed["projection_pending"] is True
        (holder,) = _private(source)
        assert (holder / "original").read_bytes() == original
        undone = service.undo_truncated_frame_repair(trimmed["operation_id"])
        assert undone["outcome"] == "undone" and source.read_bytes() == original
        (current,) = _receipts(service, source)
        assert current.undone_at is not None
        if current.projection_pending:
            assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        assert _private(source) == []


def test_even_identical_bytes_do_not_prove_a_replacement_before_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "synthetic-original.mp3"
    replacement = tmp_path / "synthetic-replacement.mp3"
    source.write_bytes(b"same bytes")
    replacement.write_bytes(source.read_bytes())
    before = source.stat()
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert replacement.stat().st_ino != before.st_ino
    digest = trim._sha256(source)
    opened = trim._open_for_proof

    def swap_then_open(path: Path) -> Any:
        replacement.replace(path)
        return opened(path)

    monkeypatch.setattr(trim, "_open_for_proof", swap_then_open)
    assert trim.proven_identity(source, digest) is None


def test_identity_accepts_plain_stats_and_rejects_changed_inode_or_reparse_flag(
    tmp_path: Path,
) -> None:
    source = tmp_path / "synthetic.mp3"
    source.write_bytes(b"proof")
    before = source.stat()
    with source.open("rb") as handle:
        opened = os.fstat(handle.fileno())
    assert before.st_ino and trim._same_file(before, opened)
    plain: Any = SimpleNamespace(
        st_dev=before.st_dev,
        st_ino=before.st_ino,
        st_size=before.st_size,
        st_mtime_ns=before.st_mtime_ns,
        st_mode=stat.S_IFREG | 0o600,
    )
    assert trim._same_file(plain, plain)
    new_inode: Any = SimpleNamespace(**{**vars(plain), "st_ino": plain.st_ino + 1})
    assert not trim._same_file(plain, new_inode)
    reparse: Any = SimpleNamespace(**vars(plain), st_file_attributes=0x400)
    assert not trim._same_file(plain, reparse)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permits an open file to be replaced")
def test_posix_rename_during_handle_read_refuses_old_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "original.mp3"
    replacement = tmp_path / "replacement.mp3"
    source.write_bytes(b"old")
    replacement.write_bytes(b"new")
    before = source.stat()
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    digest = trim._sha256(source)
    read = trim._sha256_of

    def read_after_name_changes(handle: IO[bytes]) -> str:
        replacement.replace(source)
        assert os.fstat(handle.fileno()).st_ino == before.st_ino
        assert source.stat().st_ino != before.st_ino
        return read(handle)

    monkeypatch.setattr(trim, "_sha256_of", read_after_name_changes)
    assert trim.proven_identity(source, digest) is None


@pytest.mark.skipif(os.name != "nt", reason="Windows open-file sharing")
def test_native_open_retired_original_remains_owed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "native-retired-lock", backup_strategy="database_history")
    source = seeded.source_path
    release = receipts.release_moved_aside

    def release_with_read_handle(
        path: Path, operation_id: str, digest: str, **options: Any
    ) -> bool:
        retired = trim.retired_trim_folder(path, operation_id) / "original"
        with retired.open("rb"):
            return release(path, operation_id, digest, **options)

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "release_moved_aside", release_with_read_handle)
            trimmed = _execute(service, source)
        assert trimmed["outcome"] == "repaired"
        (holder,) = _private(source)
        assert (holder / "original").read_bytes() == original
        assert trimmed.get("projection_pending") is True
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        assert _private(source) == []


def test_no_library_row_allows_clean_copy_release_after_proven_repair(tmp_path: Path) -> None:
    seeded, service = _seeded(tmp_path, "not-in-library", backup_strategy="database_history")
    source = seeded.source_path.with_name("Unindexed synthetic.mp3")
    with closing(service):
        original = _truncate_seeded(service, seeded)
        source.write_bytes(original)
        trimmed = _execute(service, source)
        assert trimmed["outcome"] == "repaired"
        (done,) = _receipts(service, source)
        assert not done.projection_pending and done.backup_path.read_bytes() == original
        assert _private(source) == []
        assert service.undo_truncated_frame_repair(trimmed["operation_id"])["outcome"] == "undone"
        assert source.read_bytes() == original


# ---- the proof is checked again where it is relied on --------------------------------------------


def _same_size_and_time(path: Path) -> None:
    """Put another file at ``path``: other bytes, the same size and time, another file id."""

    snapshot = path.stat()
    alternate = path.with_name("synthetic-replacement.bin")
    alternate.write_bytes(b"\0" * snapshot.st_size)
    os.utime(alternate, ns=(snapshot.st_atime_ns, snapshot.st_mtime_ns))
    alternate.replace(path)
    replaced = path.stat()
    assert (replaced.st_size, replaced.st_mtime_ns) == (snapshot.st_size, snapshot.st_mtime_ns)
    assert replaced.st_ino != snapshot.st_ino


def _both_copies_kept(service: Any, source: Path, original: bytes) -> None:
    (owed,) = _receipts(service, source)
    assert owed.projection_pending
    assert owed.backup_path is not None and owed.backup_path.read_bytes() == original
    (holder,) = [path for path in _private(source) if path.is_dir()]
    assert (holder / "original").read_bytes() == original


def test_a_replaced_file_the_library_does_not_know_keeps_both_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "no-row-replaced", backup_strategy="database_history")
    source = seeded.source_path.with_name("Unindexed synthetic.mp3")
    project = receipts._project
    outcomes: list[str] = []

    def replace_then_project(session_factory: Any, path: Path, identity: Any, priors: Any) -> Any:
        _same_size_and_time(path)
        outcomes.append(project(session_factory, path, identity, priors))
        return outcomes[-1]

    with closing(service):
        original = _truncate_seeded(service, seeded)
        source.write_bytes(original)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", replace_then_project)
            item = _execute(service, source)
        assert outcomes == ["changed"]
        assert item["outcome"] == "repaired" and item["projection_pending"] is True
        _both_copies_kept(service, source, original)
        # The next start proves nothing at the name: both copies stay, and the step waits (the
        # sixth review; it closed with the backup alone before).
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 1
        _both_copies_kept(service, source, original)


def test_a_file_replaced_during_the_audit_keeps_both_copies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "replaced-in-audit", backup_strategy="database_history")
    source = seeded.source_path
    audit = audio_integrity.AudioIntegrityAuditService.audit

    def audit_then_replace(instance: Any, records: Any, cancellation: Any) -> Any:
        batch = audit(instance, records, cancellation)
        assert len(batch.results) == 1  # the audit read the proven file
        _same_size_and_time(source)
        return batch

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity.AudioIntegrityAuditService, "audit", audit_then_replace)
            item = _execute(service, source)
        assert item["outcome"] == "repaired" and item["projection_pending"] is True
        _both_copies_kept(service, source, original)


def test_a_file_replaced_before_the_release_keeps_the_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "replaced-at-release", backup_strategy="database_history")
    source = seeded.source_path
    project = receipts._project
    outcomes: list[str] = []

    def project_then_replace(session_factory: Any, path: Path, identity: Any, priors: Any) -> Any:
        outcomes.append(project(session_factory, path, identity, priors))
        _same_size_and_time(path)
        return outcomes[-1]

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(receipts, "_project", project_then_replace)
            item = _execute(service, source)
        assert outcomes == ["judged"]
        assert item["outcome"] == "repaired" and item["projection_pending"] is True
        # Both releases rely on the file at the name, which is no longer the judged one: both
        # copies stay, and the step waits (the sixth review: the moved-aside original went on
        # the backup's proof before).
        _both_copies_kept(service, source, original)
        assert receipts.recover_pending_frame_trims(service.session_factory).unresolved == 1
        _both_copies_kept(service, source, original)


def test_an_audit_that_could_not_judge_the_file_keeps_the_debt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _seeded(tmp_path, "audit-incomplete", backup_strategy="database_history")
    source = seeded.source_path
    inspect = audio_integrity.inspect_audio_integrity
    saved: list[tuple[str, ...]] = []

    def incomplete(record: Any, **kwargs: Any) -> Any:
        result = inspect(record, **kwargs)
        found = (*result.findings, audio_integrity._changed_during_audit())
        saved.append(tuple(finding.code for finding in found))
        return dataclasses.replace(result, findings=found)

    with closing(service):
        original = _truncate_seeded(service, seeded)
        with monkeypatch.context() as patch:
            patch.setattr(audio_integrity, "inspect_audio_integrity", incomplete)
            item = _execute(service, source)
        assert saved and saved[-1][-1] == "changed_during_audit"
        assert item["outcome"] == "repaired" and item["projection_pending"] is True
        _both_copies_kept(service, source, original)
        assert receipts.recover_pending_frame_trims(service.session_factory).resolved == 1
        (finished,) = _receipts(service, source)
        assert not finished.projection_pending and finished.backup_path.read_bytes() == original
        assert _private(source) == []


# ---- the moved-aside original ------------------------------------------------------------------


def _moved_aside(tmp_path: Path, content: bytes) -> tuple[Path, Path, str]:
    source = tmp_path / "synthetic.mp3"
    source.write_bytes(b"repaired")
    holder = trim.retired_trim_folder(source, "synthetic-operation")
    holder.mkdir()
    (holder / "original").write_bytes(content)
    return source, holder, trim._sha256(holder / "original")


def test_a_moved_aside_original_that_is_gone_is_done(tmp_path: Path) -> None:
    source, holder, sha256 = _moved_aside(tmp_path, b"original")
    assert trim.release_moved_aside(source, "synthetic-operation", sha256)
    assert not holder.exists()
    assert trim.release_moved_aside(source, "synthetic-operation", sha256)  # gone already


def test_another_file_at_the_moved_aside_name_is_left(tmp_path: Path) -> None:
    source, holder, _sha256 = _moved_aside(tmp_path, b"another program's")
    assert not trim.release_moved_aside(source, "synthetic-operation", "0" * 64)
    assert (holder / "original").read_bytes() == b"another program's"


@pytest.mark.skipif(os.name != "nt", reason="Windows refuses to delete an open file")
def test_a_moved_aside_original_that_is_open_raises_and_stays(tmp_path: Path) -> None:
    source, holder, sha256 = _moved_aside(tmp_path, b"original")
    with (holder / "original").open("rb"), pytest.raises(PermissionError):
        trim.release_moved_aside(source, "synthetic-operation", sha256)
    assert (holder / "original").read_bytes() == b"original"
    assert trim.release_moved_aside(source, "synthetic-operation", sha256)
    assert not holder.exists()
