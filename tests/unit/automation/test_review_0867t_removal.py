"""Claude review of T1059 (0.8.67): the desktop's start now runs the removal recovery too."""

from contextlib import closing

import pytest

from beatneat.application import volume_reachability
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.repositories import InventoryRepository
from beatneat.ui.app import run_startup_recovery


def test_a_start_without_the_recovery_drive_keeps_the_undo_of_a_removal(tmp_path, monkeypatch):
    """A removal was interrupted after its move. The recovery drive is off at the next desktop
    start and back for the one after. 0.8.65's desktop left the entry open (green there)."""
    paths = AppPaths.from_base(tmp_path / "app")
    recovery, source = tmp_path / "recovery", tmp_path / "source.mp3"
    recovery.mkdir()
    source.write_bytes(b"original-synthetic-audio")
    identity = source.stat()
    append = DuplicateRecoveryEventStore.append

    def interrupt(store, **values):
        if values["event_type"] == "COMPLETED":
            raise KeyboardInterrupt
        return append(store, **values)

    with closing(AutomationService.open(paths)) as service:
        with service.session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=source,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
        service.update_settings({"backup_directory": str(recovery)})
        preview = service.preview_library_delete([source])
        with monkeypatch.context() as patch:
            patch.setattr(DuplicateRecoveryEventStore, "append", interrupt)
            with pytest.raises(KeyboardInterrupt):
                service.execute_library_delete([source], confirmation_id=preview["confirmation_id"])
        store = DuplicateRecoveryEventStore(service.session_factory)
        (event,) = store.interrupted_managed_removals()

        recovery.rename(tmp_path / "unplugged")
        with monkeypatch.context() as patch:
            patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            run_startup_recovery(service.session_factory, paths)
        (tmp_path / "unplugged").rename(recovery)

        assert store.interrupted_managed_removals() == (event,), "judged without the drive"
        from beatneat.application.transaction_recovery import recover_media_transactions

        recover_media_transactions(service.session_factory)
        plan = service.preview_recovery_restore(operation_ids=[event.operation_id])
        service.execute_recovery_restore(
            operation_ids=[event.operation_id], confirmation_id=plan["confirmation_id"]
        )
    assert source.read_bytes() == b"original-synthetic-audio"
