"""A missing original cannot disable independent Fill receipts or re-enable settled ones."""

import os
from pathlib import Path

import pytest
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished
from tests.unit.automation.test_release_fill_interruptions import held_song

from beatneat.automation.tag_editor_batches import TAG_UNDO


def _entries(service):
    return [
        row
        for row in service.invoke("history.activity", {"filter": "tools"})["entries"]
        if row["source"] == "tag-editor" and row["key"].startswith("chunkrun:")
    ]


def test_undo_restores_other_songs_and_history_retires_a_completed_run(finished):
    service, tracks, _, _ = finished
    before = [Path(track["path"]).read_bytes() for track in tracks]
    plan = preview(service, whole_library=True)
    result = apply(service, plan)
    backup = Path(plan["items"][2]["backup_path"])
    saved = backup.with_suffix(".parked")
    backup.rename(saved)
    first = service.invoke(TAG_UNDO, {"operation_id": result["operation_id"]})
    assert first["restored_count"] == 3 and first["status"] == "partial"
    assert first["left_out"][0]["path"] == tracks[2]["path"]
    assert all(
        Path(track["path"]).read_bytes() == before[i] for i, track in enumerate(tracks) if i != 2
    )
    (entry,) = _entries(service)
    assert entry["undo_operation"] == TAG_UNDO
    assert "partly undone" in entry["detail"] and "3 of 4 files restored" in entry["detail"]
    saved.rename(backup)
    retry = service.invoke(TAG_UNDO, {"operation_id": entry["undo_operation_id"]})
    assert retry["restored_count"] == 1
    assert [Path(track["path"]).read_bytes() for track in tracks] == before
    (entry,) = _entries(service)
    assert not entry.get("undo_operation") and not entry.get("undo_operation_id")
    assert entry["outcome"] == "undone" and "partly undone" not in entry["detail"]


def test_cancel_undo_only_between_receipts_and_retry_keeps_exact_progress(finished, monkeypatch):
    from threading import Event

    from beatneat.automation.tag_editor_batches import TagEditorBatches

    service, tracks, _, _ = finished
    before = [Path(track["path"]).read_bytes() for track in tracks]
    written = apply(service, preview(service, whole_library=True))
    operation = {"operation_id": written["operation_id"]}
    real = TagEditorBatches._undo_one
    reached, release = Event(), Event()
    calls = []

    def hold(batch, key):
        result = real(batch, key)
        calls.append(key)
        if len(calls) == 2:
            reached.set()
            assert release.wait(20)
        return result

    monkeypatch.setattr(TagEditorBatches, "_undo_one", hold)
    service.operation_runs.background = True
    run = service.submit_operation_run(TAG_UNDO, operation)
    try:
        assert reached.wait(10)
        progress = service.get_operation_run(run["run_id"])["progress"]
        assert (progress["done"], progress["total"]) == (1, 4)
        service.cancel_operation_run(run["run_id"])
    finally:
        release.set()
    stopped = service.get_operation_run(run["run_id"], wait_seconds=20)
    assert stopped["status"] == "cancelled" and len(calls) == 2
    (entry,) = _entries(service)
    assert "partly undone" in entry["detail"] and "2 of 4 files restored" in entry["detail"]
    assert entry["undo_operation"] == TAG_UNDO
    service.operation_runs.background = False
    retried = service.submit_operation_run(TAG_UNDO, operation)
    assert retried["status"] == "completed"
    assert (
        retried["result"]["restored_count"] == 2 and len(retried["result"]["already_undone"]) == 2
    )
    assert len(set(calls)) == len(calls) == 4
    assert [Path(track["path"]).read_bytes() for track in tracks] == before


def test_invalid_receipt_cannot_be_queued_as_a_tag_undo(finished):
    import pytest

    service, _, _, _ = finished
    for args in ({"operation_id": "bad"}, {"operation_id": "a" * 32, "other": True}):
        with pytest.raises(ValueError):
            service.submit_operation_run(TAG_UNDO, args)


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")
@pytest.mark.parametrize("mode", ["exclusive", "share_read", "share_read_write"])
def test_undo_names_a_held_song_and_leaves_only_that_receipt_for_retry(finished, mode):
    service, tracks, _, _ = finished
    songs = [Path(track["path"]) for track in tracks]
    before = [song.read_bytes() for song in songs]
    result = apply(service, preview(service, whole_library=True))
    current = songs[1].read_bytes()
    request = {"operation_id": result["operation_id"]}
    with held_song(songs[1], mode):
        first = service.invoke(TAG_UNDO, request)
    assert first["status"] == "partial" and first["restored_count"] == 3
    (left,) = first["left_out"]
    assert left["path"] == str(songs[1])
    assert "open in another program" in left["reason"]
    assert [song.read_bytes() for song in songs] == [before[0], current, *before[2:]]
    (entry,) = _entries(service)
    assert entry["undo_operation"] == TAG_UNDO
    retry = service.invoke(TAG_UNDO, request)
    assert retry["restored_count"] == 1 and len(retry["already_undone"]) == 3
    assert [song.read_bytes() for song in songs] == before
