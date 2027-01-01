"""The ways out of a tag change that reached its song but not the Library."""

from __future__ import annotations

from contextlib import closing

import pytest
from mutagen.id3 import ID3, TIT2
from tests.unit.automation.test_v0861_repair_on_apply import _seeded

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import InventoryRepository


def _stopped_apply(service, seed, monkeypatch):  # type: ignore[no-untyped-def]
    """The drive goes away right after the write, then the person takes the approval back."""
    path = seed.source_path
    folder = path.parent
    away = folder.with_name(folder.name + " away")
    preview = service.preview_review_apply(path, seed.candidate_id)
    project = FileProjectionService.project

    def gone(self, operation_id):  # type: ignore[no-untyped-def]
        folder.rename(away)
        return project(self, operation_id)

    with monkeypatch.context() as patch:
        patch.setattr(FileProjectionService, "project", gone)
        with pytest.raises((OSError, RuntimeError)):
            service.execute_review_apply(
                path,
                seed.candidate_id,
                confirmation_id=preview["confirmation_id"],
                synchronize_plex=False,
            )
    away.rename(folder)
    store = FileTransactionEventStore(service.session_factory)
    (head,) = store.list_incomplete()
    assert service.unapprove(path)["withdrawn"]
    return store, head.operation_id


def _title(service, path):  # type: ignore[no-untyped-def]
    with service.session_factory() as session:
        row = InventoryRepository(session).get_by_path(path)
    found = path.stat()
    current = (row.size_bytes, row.modified_time_ns) == (found.st_size, found.st_mtime_ns)
    return row.title if current else None


@pytest.mark.parametrize("way", ["scan", "settle", "restart"])
def test_every_way_out_records_the_change_and_keeps_its_undo(
    tmp_path, monkeypatch: pytest.MonkeyPatch, way: str
) -> None:
    seed, service = _seeded(tmp_path, way, path_update_mode="keep_current")
    path = seed.source_path
    before = path.read_bytes()
    with closing(service):
        store, operation = _stopped_apply(service, seed, monkeypatch)
        written = str(ID3(path)["TIT2"])
    service = AutomationService.open(seed.app_paths)
    with closing(service):
        if way == "restart":
            recover_media_transactions(service.session_factory, collect_failures=True)
        elif way == "settle":
            result = service.reconcile_recovery_attention([operation])
            assert (result["reconciled"], result["blocked"]) == (1, 0)
        else:
            service.scan(roots=[path.parent])
        store = FileTransactionEventStore(service.session_factory)
        assert _title(service, path) == written
        assert store.load_transaction(operation)[-1].event_type == "COMMITTED"
        service.undo_review_apply(operation)
        assert path.read_bytes() == before
        assert _title(service, path) == str(ID3(path)["TIT2"]) != written


def test_an_outside_change_settles_after_a_scan_and_its_undo_says_why(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed, service = _seeded(tmp_path, "outside", path_update_mode="keep_current")
    path = seed.source_path
    with closing(service):
        store, operation = _stopped_apply(service, seed, monkeypatch)
        tags = ID3(path)
        tags.setall("TIT2", [TIT2(encoding=3, text=["Another program"])])
        tags.save(path)
        # The Library doesn't know the new song yet, so nothing is settled behind its back.
        assert service.reconcile_recovery_attention([operation])["blocked"] == 1
        with monkeypatch.context() as patch:
            # Only this scan's own second look is left out: Settle automatically does it.
            patch.setattr(FileProjectionService, "settle", FileProjectionService.project)
            patch.setattr(
                FileProjectionService, "_settle_locked", FileProjectionService._project_locked
            )
            service.scan(roots=[path.parent])
        assert _title(service, path) == "Another program"
        result = service.reconcile_recovery_attention([operation])
        assert (result["reconciled"], result["blocked"]) == (1, 0)
        assert result["items"][0]["resolution"] == "superseded"
        assert store.list_incomplete() == ()
        assert service.recovery_attention()["items"] == []
        theirs = path.read_bytes()
        with pytest.raises(MetadataMutationError, match="it changed since Apply") as refused:
            service.undo_review_apply(operation)
        assert refused.value.kind == "undo_target_unavailable"
        assert path.read_bytes() == theirs
