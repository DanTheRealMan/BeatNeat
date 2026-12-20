"""A lost connection is never a final decision about a person's files."""

import errno
from pathlib import Path

import pytest
from sqlalchemy import text
from tests.unit.application.test_v0760_bounded_staging import _approve, _manifest, _session_factory

from beatneat.application import file_recovery, volume_reachability
from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def _cut(tmp_path, monkeypatch, *, undo, cut="INTENT_RECORDED"):
    factory = _session_factory(tmp_path)
    store = FileTransactionEventStore(factory)
    manifest = _manifest(tmp_path, "sample.mp3", label="interrupted tags")
    auth = _approve(factory, manifest, "test", 1)
    executor = MetadataMutationExecutor(event_store=store)
    if undo:
        receipt = executor.apply(manifest=manifest, authorization=auth)
        head = store.load_transaction(receipt.operation_id)[-1]
        for phase in ("PROJECTION_INTENT", "PROJECTION_UPDATED", "COMMITTED"):
            head = store.append(
                operation_id=receipt.operation_id,
                transaction_kind="file_apply",
                event_type=phase,
                payload=head.payload,
            )
    append = store.append

    def stop(**kwargs):
        if cut == "after_promotion" and kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            raise SystemExit("cut after promotion")
        event = append(**kwargs)
        if event.event_type == cut:
            raise SystemExit("cut after receipt")
        return event

    with monkeypatch.context() as change, pytest.raises(SystemExit):
        change.setattr(store, "append", stop)
        if undo:
            executor.undo(receipt)
        else:
            executor.apply(manifest=manifest, authorization=auth)
    (head,) = store.list_incomplete()
    return store, head, manifest.source.path


def _waiting(store):
    with store.session_factory() as session:
        return session.execute(
            text(
                "SELECT family,operation_id,event_sequence "
                "FROM pending_file_recovery WHERE volume <> ''"
            )
        ).all()


@pytest.mark.parametrize("reader", ["backup", "playlist"])
def test_a_busy_rename_backup_or_playlist_is_not_a_mismatch(tmp_path, monkeypatch, reader):
    from beatneat.application import filename_rename, playlist_file_transactions
    from beatneat.application import recovery_availability as availability

    def busy(*args, **kwargs):
        raise PermissionError("share locked the file")

    if reader == "backup":
        monkeypatch.setattr(filename_rename, "capture_file_identity", busy)

        def check():
            return filename_rename._matches(tmp_path / "backup", None)
    else:
        monkeypatch.setattr(playlist_file_transactions, "align_playlist_swap", busy)

        def check():
            return playlist_file_transactions.settle_review_playlist_swaps(
                (object(),), "a" * 32, commit=True
            )

    assert check() is False
    with availability.checking_files(), pytest.raises(availability.RecoveryUnavailable):
        check()
    assert check() is False


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("failure", ["drive", "lock", "timeout", "network"])
def test_tags_wait_then_finish_from_the_same_receipt(tmp_path, monkeypatch, undo, failure):
    store, event, path = _cut(tmp_path, monkeypatch, undo=undo)
    try:
        original = path.read_bytes()
        with monkeypatch.context() as patch:
            if failure == "drive":
                patch.setattr(
                    volume_reachability, "volume_answers", lambda *_args, **_kwargs: False
                )
            else:
                error = {
                    "lock": PermissionError("busy"),
                    "timeout": TimeoutError("late"),
                    "network": OSError(errno.ECONNRESET, "connection lost"),
                }[failure]

                def unreadable(*_args, **_kwargs):
                    raise error

                patch.setattr(file_recovery, "_identity", unreadable)
            for _ in range(2):
                file_recovery.recover_file_transactions(store)
                head = store.load_transaction(event.operation_id)[-1]
                assert head.event_type in {"INTENT_RECORDED", "RECOVERY_INTENT"}
                assert _waiting(store) == [("file", event.operation_id, head.sequence)]
                assert path.read_bytes() == original
        file_recovery.recover_file_transactions(store)
        assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"
        assert not _waiting(store) and path.read_bytes() == original
    finally:
        store.session_factory.kw["bind"].dispose()


def test_a_missing_file_in_an_answering_folder_is_not_deferred(tmp_path: Path, monkeypatch):
    store, event, path = _cut(tmp_path, monkeypatch, undo=False)
    try:
        path.rename(path.with_suffix(".aside"))
        file_recovery.recover_file_transactions(store)
        assert not _waiting(store)
        assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERY_REQUIRED"
    finally:
        store.session_factory.kw["bind"].dispose()


@pytest.mark.parametrize("through", ["guard", "button"])
def test_interrupted_tag_write_retries_only_the_named_waiting_operation(
    tmp_path, monkeypatch, through
):
    from beatneat.application.activity_feed import _file_recovery_entries
    from beatneat.application.filename_playlist_recovery import guard_rename_paths

    store, event, path = _cut(tmp_path, monkeypatch, undo=False)
    factory = store.session_factory
    try:
        with monkeypatch.context() as change:
            change.setattr(volume_reachability, "volume_answers", lambda *args, **kwargs: False)
            file_recovery.recover_file_transactions(store)
            assert _waiting(store)
            with pytest.raises(ValueError, match=r"interrupted tag.*waiting"):
                guard_rename_paths(factory, [path])
            with pytest.raises(ValueError, match=r"interrupted tag.*waiting"):
                guard_rename_paths(factory, [Path(str(event.payload["staged"]))])
            [entry] = [
                row
                for row in _file_recovery_entries(factory)
                if event.operation_id in row.operation_ids
            ]
            assert "waiting" in entry.title and "tag" in entry.title.lower()
        from beatneat.application.pending_file_recovery import retry_file_recovery

        with pytest.raises(ValueError, match="waiting"):
            retry_file_recovery(factory, "f" * 32)
        if through == "button":
            assert retry_file_recovery(factory, event.operation_id)["outcome"] == "rolled_back"
        else:
            guard_rename_paths(factory, [path.parent / "unrelated.mp3"])
            assert _waiting(store), "another song's write leaves it alone"
            with pytest.raises(ValueError, match="waiting"):
                guard_rename_paths(factory, [path])  # the drive was away a moment ago
            volume_reachability.forget_volume_answers()  # half a minute later
            guard_rename_paths(factory, [path])
        assert not _waiting(store)
        assert store.load_transaction(event.operation_id)[-1].event_type == "RECOVERED_NOT_PROMOTED"
        with pytest.raises(ValueError, match="waiting"):
            retry_file_recovery(factory, event.operation_id)
    finally:
        factory.kw["bind"].dispose()
