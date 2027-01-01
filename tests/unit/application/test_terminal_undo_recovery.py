"""Revisit old read failures only from exact receipts. Nothing on disk is cleaned up."""

from pathlib import Path

import pytest
from tests.unit.application import test_pending_artwork_recovery as covers
from tests.unit.application import test_pending_file_recovery as tags

from beatneat.application import artwork_recovery, file_recovery, volume_reachability
from beatneat.application.recovery_memo import RecoveryMemo


def _old_undo(tmp_path, monkeypatch, family, cut):
    if family == "artwork":
        store, event, path = covers._cut(tmp_path, monkeypatch, True, cut)
        read = store.list_events
        recover = artwork_recovery.recover_artwork_transactions
    else:
        store, event, path = tags._cut(tmp_path, monkeypatch, undo=True, cut=cut)
        read = store.load_transaction
        recover = file_recovery.recover_file_transactions
    head = store.append(
        operation_id=event.operation_id,
        parent_operation_id=event.parent_operation_id,
        transaction_kind=event.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=event.payload,
    )
    return store, head, path, lambda: read(event.operation_id), recover


def _files(head, source):
    paths = [source]
    for key in ("backup_path", "backup", "staged_path", "staged", "undo_safety"):
        if head.payload.get(key):
            paths.append(Path(head.payload[key]))
    return {
        path: (path.stat().st_ino, path.stat().st_mtime_ns, path.read_bytes())
        if path.exists()
        else None
        for path in paths
    }


@pytest.mark.parametrize("family", ["file", "artwork"])
@pytest.mark.parametrize("cut", ["PROMOTION_INTENT", "after_promotion"])
def test_retry_old_terminal_undo_after_share_returns_protects_every_surviving_copy(
    tmp_path, monkeypatch, family, cut
):
    store, head, path, read, recover = _old_undo(tmp_path, monkeypatch, family, cut)
    try:
        initial = _files(head, path)
        memo_path = tmp_path / "memo.json"
        with monkeypatch.context() as offline:
            offline.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            memo = RecoveryMemo(memo_path)
            recover(store, memo=memo)
            memo.save()
        assert read()[-1] == head
        assert initial == _files(head, path)
        recover(store, memo=RecoveryMemo(memo_path))
        outcome = "FILESYSTEM_COMMITTED" if cut == "after_promotion" else "RECOVERED_NOT_PROMOTED"
        assert read()[-1].event_type == outcome
        assert read()[-1].event_index == head.event_index + 2
        if family == "file" and cut == "PROMOTION_INTENT":
            initial[Path(head.payload["staged"])] = None
        assert initial == _files(head, path)
        if cut == "after_promotion":
            assert store.list_incomplete()[-1] == read()[-1]
        else:
            assert not store.list_attention()
    finally:
        store.session_factory.kw["bind"].dispose()


@pytest.mark.parametrize("foreign", [False, True])
def test_old_undo_with_song_back_checks_its_hidden_copy(tmp_path, monkeypatch, foreign):
    from beatneat.application.recovery_attention import RecoveryAttentionService
    from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
    from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore

    store, head, path, read, recover = _old_undo(tmp_path, monkeypatch, "file", "after_promotion")
    restored = path.read_bytes()
    staged = Path(head.payload["staged"])
    staged.write_bytes(b"other" if foreign else restored)
    recover(store)
    assert path.read_bytes() == restored
    if not foreign:
        assert read()[-1].event_type == "FILESYSTEM_COMMITTED"
        assert not staged.exists()
    else:
        assert staged.read_bytes() == b"other"
        service = RecoveryAttentionService(
            file_store=store,
            artwork_store=ArtworkTransactionEventStore(store.session_factory),
            bulk_store=BulkFileTransactionEventStore(store.session_factory),
        )
        item = service.inspect_one(head.operation_id)
        assert item and staged.name in item.detail
        assert read()[-1] == head


def test_cover_recheck_needs_the_unresolved_checkpoint_and_exact_payload(tmp_path, monkeypatch):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import IntegrityError
    from tests.migration_head import migration_scripts

    store, head, _path, read, _recover = _old_undo(
        tmp_path, monkeypatch, "artwork", "PROMOTION_INTENT"
    )
    engine = store.session_factory.kw["bind"]
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", str(engine.url).replace("%", "%%"))
    # Preserve the entire receipt, including the stored lookup fields.
    sql = """
        INSERT INTO artwork_transaction_events
        (operation_id, event_index, parent_operation_id, transaction_kind, event_type,
         payload_document, occurred_at, review_decision_id, before_size_bytes, before_sha256)
        SELECT operation_id, event_index + 1, parent_operation_id, transaction_kind, ?,
               json_set(coalesce(payload_document,mp3_cleaner_document(payload_compressed)),
                        '$.source_path', ?),
               occurred_at, review_decision_id, before_size_bytes, before_sha256
        FROM artwork_transaction_events WHERE sequence=?
    """
    intent = "RECOVERY_CLEANUP_INTENT"
    try:
        with engine.begin() as db:
            for kind, path in (
                ("FILESYSTEM_COMMITTED", head.payload["source_path"]),
                (intent, str(tmp_path / "foreign.mp3")),
            ):
                with pytest.raises(IntegrityError):
                    db.exec_driver_sql(sql, (kind, path, head.sequence))
        assert read()[-1] == head
        engine.dispose()
        command.downgrade(config, "0176_review_release_projection")
        with engine.begin() as db, pytest.raises(IntegrityError):
            db.exec_driver_sql(sql, (intent, head.payload["source_path"], head.sequence))
        command.upgrade(config, "head")
        assert read()[-1] == head
        store.append(
            operation_id=head.operation_id,
            parent_operation_id=head.parent_operation_id,
            transaction_kind=head.transaction_kind,
            event_type=intent,
            payload=head.payload,
        )
        assert read()[-1].event_type == intent
    finally:
        engine.dispose()


@pytest.mark.parametrize("family", ["file", "artwork"])
def test_ambiguous_undo_then_restored_evidence_can_still_be_checked(tmp_path, monkeypatch, family):
    store, head, path, read, recover = _old_undo(tmp_path, monkeypatch, family, "after_promotion")
    try:
        original = path.read_bytes()
        path.write_bytes(b"X" * len(original))
        recover(store)
        assert read()[-1] == head and path.read_bytes() == b"X" * len(original)
        path.write_bytes(original)
        recover(store)
        assert read()[-1].event_type == "FILESYSTEM_COMMITTED"
    finally:
        store.session_factory.kw["bind"].dispose()
