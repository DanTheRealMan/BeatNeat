"""Changed songs in a scan share one read of the previous recording evidence."""

from sqlalchemy import event

from beatneat.application.scan_service import ScanService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository


def test_changed_review_songs_read_the_old_snapshot_together(tmp_path, monkeypatch):
    engine = create_database(tmp_path / "test.sqlite")
    factory = create_session_factory(engine)
    entries = [(tmp_path / f"{n}.mp3", None) for n in range(30)]
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        for path, _ in entries:
            path.write_bytes(b"synthetic audio")
            row = inventory.upsert_discovered_file(
                path=path, size_bytes=5, modified_time_ns=1, status="ok"
            )
            session.get(InventoryRecordModel, row.id).review_state = "required"

    reads = []
    checked = []

    def count(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            reads.append(statement)

    def match(settings, row, size, modified):
        checked.append(row.path)
        return False

    monkeypatch.setattr("beatneat.application.review_recording.scan_matches_recording", match)
    scan = ScanService(factory, inspector=lambda _: {"status": "ok"}, recording_settings=object())
    event.listen(engine, "before_cursor_execute", count)
    try:
        with factory() as session:
            assert len(list(scan._prepare_block(entries, session, lambda: None))) == len(entries)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert checked == [path for path, _ in entries]
    assert len(reads) <= 4
