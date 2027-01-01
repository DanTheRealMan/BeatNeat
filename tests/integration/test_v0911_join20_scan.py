"""Recovery on a scan is scoped, cancellable and best effort."""

from types import SimpleNamespace

import pytest
from tests.integration.test_scan_service import RecordingInspector

from beatneat.application.artwork_projection import ArtworkProjectionService
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.scan_service import ScanService
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.domain.scope import OperationScope, ScanRoot


@pytest.mark.parametrize("cover", [False, True])
def test_unexpected_failure_is_logged_and_scanning_continues(tmp_path, monkeypatch, caplog, cover):
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seen = []

    def damaged(*args, **kwargs):
        raise RuntimeError("unreadable entry")

    def other(*args, **kwargs):
        seen.append(True)

    first, second = FileProjectionService, ArtworkProjectionService
    if cover:
        first, second = second, first
    monkeypatch.setattr(first, "recover_pending", damaged)
    monkeypatch.setattr(second, "recover_pending", other)
    path = tmp_path / "Song.mp3"
    path.write_bytes(b"song")
    result = ScanService(factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(), selected_files=(path,))
    )
    assert result.files_seen == 1 and not result.errors
    assert seen and "recovery" in caplog.text.lower()


@pytest.mark.parametrize("cover", [False, True])
@pytest.mark.parametrize("stop_after", [None, 2])
def test_recovery_visits_every_matching_batch_and_stops_between_songs(
    tmp_path, monkeypatch, cover, stop_after
):
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    root = tmp_path / "Chosen"
    root.mkdir()
    store = ArtworkTransactionEventStore if cover else FileTransactionEventStore
    attempted = []

    def page(self, *, limit=100, after_sequence=0):
        assert limit <= 100
        rows = []
        for n in range(after_sequence + 1, min(205, after_sequence + limit) + 1):
            path = str((root if n > 100 else tmp_path) / f"{n}.mp3")
            rows.append(
                SimpleNamespace(
                    sequence=n,
                    operation_id=str(n),
                    transaction_kind="artwork_apply" if cover else "file_apply",
                    event_type="PROJECTION_INTENT",
                    payload={"target": path, "source_path": path},
                )
            )
        return rows

    def head(self, operation_id):
        attempted.append(int(operation_id))
        if operation_id == "101":
            raise ValueError("damaged entry")
        return (SimpleNamespace(event_type="COMMITTED"),)

    monkeypatch.setattr(store, "list_incomplete", page)
    monkeypatch.setattr(store, "list_events" if cover else "load_transaction", head)
    token = SimpleNamespace(is_cancelled=lambda: len(attempted) == stop_after)
    ScanService(factory, inspector=RecordingInspector()).scan(
        OperationScope(roots=(ScanRoot(root),)), cancellation_token=token
    )
    # The damaged one gets one more look after the songs were read, unless the scan stops first.
    again = [] if stop_after else [101]
    assert attempted == [*range(101, 101 + (stop_after or 105)), *again]
