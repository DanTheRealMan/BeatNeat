"""Recoverable duplicate-member removal safety behavior."""

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pytest import MonkeyPatch

from beatneat.application import duplicate_recycle
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    DuplicateRecycleService,
    RecoverableFileRemovalService,
    is_network_path,
    removal_destination,
)
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository


def _record_current_path(session_factory: SessionFactory, path: Path) -> None:
    identity = path.stat()
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=identity.st_size,
            modified_time_ns=identity.st_mtime_ns,
            status="ok",
        )
        session.commit()


def test_library_removal_rejects_stale_or_unsafe_sources(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    service = RecoverableFileRemovalService(session_factory)

    with pytest.raises(DuplicateRecycleError, match="not current inventory"):
        service.remove(path=tmp_path / "unknown.mp3")

    missing = tmp_path / "missing.mp3"
    missing.write_bytes(b"present-at-scan")
    _record_current_path(session_factory, missing)
    missing.unlink()
    with pytest.raises(DuplicateRecycleError, match="no longer available"):
        service.remove(path=missing)

    directory = tmp_path / "directory.mp3"
    directory.mkdir()
    _record_current_path(session_factory, directory)
    with pytest.raises(DuplicateRecycleError, match="regular file"):
        service.remove(path=directory)

    changed = tmp_path / "changed.mp3"
    changed.write_bytes(b"before")
    _record_current_path(session_factory, changed)
    changed.write_bytes(b"different-size")
    with pytest.raises(DuplicateRecycleError, match="changed after inventory"):
        service.remove(path=changed)

    network = tmp_path / "network.mp3"
    network.write_bytes(b"network")
    _record_current_path(session_factory, network)
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    with pytest.raises(DuplicateRecycleError, match="configured backup directory"):
        service.remove(path=network)


def test_library_removal_requires_recycle_bin_source_disappearance(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    source.write_bytes(b"current")
    _record_current_path(session_factory, source)
    service = RecoverableFileRemovalService(
        session_factory, local_destination="windows_recycle_bin"
    )

    def unavailable(_value: str) -> None:
        raise OSError("recycle service unavailable")

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", unavailable)
    with pytest.raises(DuplicateRecycleError, match="could not move"):
        service.remove(path=source)

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", lambda _value: None)
    with pytest.raises(DuplicateRecycleError, match="did not confirm removal"):
        service.remove(path=source)


@pytest.mark.parametrize("network", [False, True])
def test_library_removal_defaults_to_verified_managed_recovery(
    monkeypatch: MonkeyPatch, tmp_path: Path, network: bool
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "network-library.mp3"
    source.write_bytes(b"recoverable-library-bytes")
    _record_current_path(session_factory, source)
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: network
    )
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.send2trash",
        lambda _path: pytest.fail("Default removals must never call the Windows Recycle Bin"),
    )

    receipt = RecoverableFileRemovalService(session_factory).remove(
        path=source,
        recovery_directory=tmp_path / "backups",
    )

    assert receipt.destination == "managed_recovery"
    assert not source.exists()
    assert receipt.recovery_path is not None
    assert receipt.recovery_path.read_bytes() == b"recoverable-library-bytes"
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(source)
    assert record is not None and record.status == "unavailable"


def test_library_removal_refuses_when_the_confirmed_destination_changes(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    source.write_bytes(b"current")
    _record_current_path(session_factory, source)
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    recovery = tmp_path / "backups"

    with pytest.raises(DuplicateRecycleError, match="removal destination changed"):
        RecoverableFileRemovalService(
            session_factory, local_destination="windows_recycle_bin"
        ).remove(
            path=source, recovery_directory=recovery, expected_destination="windows_recycle_bin"
        )

    assert source.read_bytes() == b"current"
    assert not recovery.exists()


def test_managed_removal_preserves_a_different_file_with_the_same_size_and_mtime(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    source.write_bytes(b"first")
    _record_current_path(session_factory, source)
    approved = source.stat()
    original_copy = duplicate_recycle._copy_verified

    def copy_then_replace(path: Path, backup: Path) -> str:
        digest = original_copy(path, backup)
        swap = path.with_name("other.mp3")
        swap.write_bytes(b"other")
        os.utime(swap, ns=(approved.st_atime_ns, approved.st_mtime_ns))
        os.replace(swap, path)
        return digest

    monkeypatch.setattr(duplicate_recycle, "_copy_verified", copy_then_replace)
    with pytest.raises(DuplicateRecycleError, match=r"safely retired|replaced"):
        RecoverableFileRemovalService(session_factory).remove(
            path=source, recovery_directory=tmp_path / "recovery"
        )
    assert source.read_bytes() == b"other"


def test_recycle_revalidates_then_invalidates_only_the_removed_member(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    now = datetime(2026, 8, 2, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            path.write_bytes(b"same")
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared",
                duration_seconds=10,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()
    from beatneat.application.duplicate_service import DuplicateAnalysisService

    digest = DuplicateAnalysisService(session_factory).list_groups()[0].fingerprint_digest
    recycled: list[Path] = []

    def recycle(value: str) -> None:
        path = Path(value)
        recycled.append(path)
        path.unlink()

    monkeypatch.setattr("beatneat.application.duplicate_recycle.send2trash", recycle)

    service = DuplicateRecycleService(session_factory, local_destination="windows_recycle_bin")
    receipt = service.recycle(
        fingerprint_digest=digest,
        path=paths[0],
    )

    assert recycled == [paths[0]]
    assert receipt.remaining_group_members == 1
    with session_factory() as session:
        removed = InventoryRepository(session).get_by_path(paths[0])
        retained = InventoryRepository(session).get_by_path(paths[1])
    assert removed is not None and removed.status == "unavailable"
    assert removed.current_fingerprint_id is None
    assert retained is not None and retained.current_fingerprint_id is not None


def test_unc_path_is_network_path() -> None:
    path = Path(r"\\server\music\duplicate.mp3")
    assert is_network_path(path)
    assert removal_destination(path, "windows_recycle_bin") == "managed_recovery"


def test_network_recovery_removes_group_and_restores_exact_file(
    monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    paths = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    now = datetime(2026, 8, 2, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        work = IdentificationWorkRepository(session)
        for path in paths:
            path.write_bytes(b"same-network-bytes")
            identity = path.stat()
            record = inventory.upsert_discovered_file(
                path=path,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            work.attach_fingerprint(
                inventory_record_id=record.id,
                fingerprint_payload="shared-network",
                duration_seconds=10,
                generated_at=now,
                algorithm_version="2",
            )
        session.commit()
    from beatneat.application.duplicate_service import DuplicateAnalysisService

    duplicates = DuplicateAnalysisService(session_factory)
    digest = duplicates.list_groups()[0].fingerprint_digest
    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )

    receipt = DuplicateRecycleService(
        session_factory, local_destination="windows_recycle_bin"
    ).recycle(
        fingerprint_digest=digest,
        path=paths[0],
        recovery_directory=tmp_path / "backups",
    )

    assert receipt.destination == "managed_recovery"
    assert not paths[0].exists()
    assert receipt.recovery_path is not None and receipt.recovery_path.read_bytes() == (
        b"same-network-bytes"
    )
    assert duplicates.count_groups() == 0

    DuplicateRecycleService(session_factory).restore(receipt)

    assert paths[0].read_bytes() == b"same-network-bytes"
    assert receipt.recovery_path is not None and not receipt.recovery_path.exists()
    assert duplicates.count_groups() == 1
