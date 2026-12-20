"""Interrupted cover writes use the same wait and retry as changes to tags."""

from pathlib import Path

import pytest
from tests.unit.application import test_artwork_mutation as art

from beatneat.application import artwork_recovery, volume_reachability
from beatneat.application.pending_file_recovery import (
    guard_file_paths,
    retry_file_recovery,
    waiting_entries,
)
from beatneat.db.pending_file_recovery import pending_recoveries


def _cut(tmp_path, monkeypatch, undo, cut):
    source = art._source_mp3(tmp_path / "music" / "song.mp3")
    executor, proof, auth, store = art._authorized_executor(tmp_path, source)

    def write():
        return executor.apply(
            source=source,
            artwork=art.EmbeddedArtwork(art._PNG, "image/png"),
            backup_directory=tmp_path / "backups",
            provenance=proof,
            authorization=auth,
        )

    if undo:
        receipt = write()
        art._finalize_projection(store, receipt.operation_id)
    append = store.append

    def stop(**kwargs):
        if cut == "after_promotion" and kwargs["event_type"] == "FILESYSTEM_COMMITTED":
            raise SystemExit("cut")
        event = append(**kwargs)
        if event.event_type == cut:
            raise SystemExit("cut")
        return event

    with monkeypatch.context() as patch, pytest.raises(SystemExit):
        patch.setattr(store, "append", stop)
        if undo:
            executor.undo(receipt.operation_id)
        else:
            write()
    (head,) = store.list_incomplete()
    return store, head, source


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("cut", ["INTENT_RECORDED", "PROMOTION_INTENT"])
@pytest.mark.parametrize("fault", ["root", "share", "timeout"])
def test_cover_apply_and_undo_wait_before_a_terminal_decision(
    tmp_path, monkeypatch, undo, cut, fault
):
    store, event, source = _cut(tmp_path, monkeypatch, undo, cut)
    factory = store.session_factory
    op = event.operation_id
    original = source.read_bytes()
    try:
        with monkeypatch.context() as patch:
            if fault == "root":
                patch.setattr(volume_reachability, "volume_answers", lambda *a, **kw: False)
            else:

                def busy(path):
                    if fault == "timeout":
                        raise TimeoutError("slow read")
                    raise PermissionError("busy")

                patch.setattr(artwork_recovery, "_identity", busy)
            artwork_recovery.recover_artwork_transactions(store)
            (item,) = pending_recoveries(factory)
            assert (item.family, item.operation_id, item.event_sequence) == (
                "artwork",
                op,
                event.sequence,
            )
            label = "Undo of a cover change" if undo else "cover change"
            assert waiting_entries(factory) == [(op, label, event.occurred_at)]
            assert retry_file_recovery(factory, op)["outcome"] == "waiting"
            for path in (
                source,
                Path(event.payload["staged_path"]),
                Path(event.payload["backup_path"]),
            ):
                with pytest.raises(ValueError, match=r"cover change.*waiting"):
                    guard_file_paths(factory, [path])
            assert store.list_events(op)[-1].sequence == event.sequence
            assert source.read_bytes() == original
        if undo:
            volume_reachability.forget_volume_answers()  # half a minute later
            guard_file_paths(factory, [source])
        else:
            assert retry_file_recovery(factory, op)["outcome"] == "rolled_back"
        assert not pending_recoveries(factory)
        assert source.read_bytes() == original
        assert store.list_events(op)[-1].event_type == "RECOVERED_NOT_PROMOTED"
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.parametrize("action", ["missing", "changed"])
def test_cover_on_an_answering_drive_demands_attention_for_a_real_conflict(
    tmp_path, monkeypatch, action
):
    store, event, source = _cut(tmp_path, monkeypatch, False, "INTENT_RECORDED")
    factory = store.session_factory
    try:
        if action == "missing":
            source.rename(source.with_suffix(".kept"))
        else:
            source.write_bytes(b"replacement")
        artwork_recovery.recover_artwork_transactions(store)
        assert not pending_recoveries(factory)
        assert store.list_events(event.operation_id)[-1].event_type == "RECOVERY_REQUIRED"
        if action == "changed":
            assert source.read_bytes() == b"replacement"
    finally:
        factory.kw["bind"].dispose()
