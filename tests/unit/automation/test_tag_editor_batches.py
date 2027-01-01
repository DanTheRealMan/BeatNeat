"""A large tag edit: one preview and confirmation, chunked writes with Pause, Stop and Continue,
and one Undo for the whole edit (synthetic media, chunks of two tracks)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

import pytest
from mutagen.id3 import ID3, TIT2, TPE1

from beatneat.application.filesystem_safety import IN_USE_WINERRORS
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation import tag_editor_batches
from beatneat.automation.service import AutomationService
from beatneat.automation.tag_editor_batches import (
    TAG_BATCH_APPLY,
    TAG_BATCH_ITEMS,
    TAG_BATCH_PREVIEW,
    TAG_UNDO,
    TagEditorBatches,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.operation_run_repository import OperationRunRepository

_UPPER = [{"action": "case", "field": "title", "mode": "upper"}]


@pytest.fixture
def library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[AutomationService, list[dict[str, Any]]]]:
    monkeypatch.setattr(tag_editor_batches, "CHUNK_TRACKS", 2)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "music"
    music.mkdir()
    for index in range(5):
        source = music / f"clip{index}.mp3"
        source.write_bytes(mpeg_frames(layer=3))
        tag = ID3()
        tag.add(TIT2(encoding=3, text=[f"Title {index}"]))
        tag.add(TPE1(encoding=3, text=["Artist"]))
        tag.save(source)
    service.add_root(music)
    service.scan(roots=[music])
    service.update_settings(
        {
            "backup_directory": str(tmp_path / "recovery"),
            "tag_editor_enabled": True,
            "tag_editor_batch_size": None,
        }
    )
    tracks = [
        {"inventory_id": service.get_inventory(path)["id"], "path": str(path)}
        for path in sorted(music.glob("*.mp3"))
    ]
    try:
        yield service, tracks
    finally:
        service.close()


def _titles(tracks: list[dict[str, Any]]) -> list[list[str]]:
    return [list(ID3(track["path"])["TIT2"].text) for track in tracks]


def _preview(service: AutomationService, tracks: list[dict[str, Any]]) -> dict[str, Any]:
    run = service.invoke(TAG_BATCH_PREVIEW, {"tracks": tracks, "actions": _UPPER})
    assert run["status"] == "completed", run
    return dict(run["result"])


def test_unlimited_is_a_setting_choice_and_a_number_still_bounds_the_edit(library) -> None:
    service, tracks = library
    assert UserSettings().tag_editor_batch_size == 50
    assert UserSettings(tag_editor_batch_size=None).tag_editor_batch_size is None
    assert UserSettings(tag_editor_batch_size=1_000).tag_editor_batch_size == 1_000
    with pytest.raises(ValueError):
        UserSettings(tag_editor_batch_size=0)
    service.update_settings({"tag_editor_batch_size": 4})
    with pytest.raises(ValueError, match="Narrow the selection to between 1 and 4"):
        service.invoke(TAG_BATCH_PREVIEW, {"tracks": tracks, "actions": _UPPER})
    service.update_settings({"tag_editor_batch_size": None})
    assert _preview(service, tracks)["status"] == "ready"


def test_large_edit_previews_pages_and_writes_with_stop_continue_and_one_undo(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, tracks = library
    before = [Path(track["path"]).read_bytes() for track in tracks]
    preview = _preview(service, tracks)
    assert preview["status"] == "ready"
    assert (preview["write_count"], preview["chunk_count"], preview["chunk_size"]) == (5, 3, 2)
    assert preview["fields_changed"] == {"title": 5}
    assert preview["items"][0]["changes"] == [
        {"field": "title", "before": ["Title 0"], "after": ["TITLE 0"]}
    ]
    assert "manifest" not in preview["items"][0]
    page = service.invoke(
        TAG_BATCH_ITEMS, {"confirmation_id": preview["confirmation_id"], "offset": 3, "limit": 2}
    )
    assert page["total"] == 5
    assert [item["path"] for item in page["items"]] == [track["path"] for track in tracks[3:]]
    assert [Path(track["path"]).read_bytes() for track in tracks] == before

    original = TagEditorBatches._write_chunk
    first_done, release = Event(), Event()

    def write_chunk(self, index, payload, run, expires):
        outcome = original(self, index, payload, run, expires)
        if index == 0:
            first_done.set()
            assert release.wait(15)
        return outcome

    monkeypatch.setattr(TagEditorBatches, "_write_chunk", write_chunk)
    service.operation_runs.background = True
    run = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": preview["confirmation_id"]})
    run_id = run["run_id"]
    try:
        assert first_done.wait(15)
        service.stop_operation_run(run_id)
    finally:
        release.set()
    stopped = service.get_operation_run(run_id, wait_seconds=20)
    assert stopped["status"] == "paused", stopped
    assert stopped["stop_reason"] == "paused"
    assert stopped["result"]["written"] == 2
    assert stopped["result"]["stopped"] is True
    assert stopped["result"]["remaining_count"] == 3
    assert _titles(tracks) == [["TITLE 0"], ["TITLE 1"], ["Title 2"], ["Title 3"], ["Title 4"]]
    with pytest.raises(ValueError, match="already confirmed"):
        service.invoke(TAG_BATCH_APPLY, {"confirmation_id": preview["confirmation_id"]})
    with pytest.raises(ValueError, match="original tag edit"):
        service.resume_operation_run(run_id, arguments={"confirmation_id": "0" * 64})

    service.resume_operation_run(run_id)
    completed = service.get_operation_run(run_id, wait_seconds=20)
    assert completed["status"] == "completed", completed
    result = completed["result"]
    assert (result["status"], result["written"], result["chunks_written"]) == ("written", 5, 3)
    assert result["undo_operation"] == TAG_UNDO
    assert _titles(tracks) == [[f"TITLE {index}"] for index in range(5)]
    chunks = BulkWriteRuns(service.session_factory).chunks(result["chunk_run_id"])
    assert [chunk.file_count for chunk in chunks] == [2, 2, 1]

    rows = service.invoke("history.activity", {"filter": "tools"})["entries"]
    edits = [row for row in rows if row["source"] == "tag-editor"]
    assert len(edits) == 1, edits
    assert edits[0]["title"] == "Edited tags in 5 files"
    assert edits[0]["undo_operation"] == TAG_UNDO

    undone = service.invoke(TAG_UNDO, {"operation_id": edits[0]["undo_operation_id"]})
    assert undone["status"] == "completed"
    assert undone["restored_count"] == 5
    assert [Path(track["path"]).read_bytes() for track in tracks] == before


def test_paused_preview_continues_with_only_the_chunks_left(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, tracks = library
    original = TagEditorBatches._plan_chunk
    planned: list[int] = []
    first_done, release = Event(), Event()

    def plan_chunk(self, chunk, actions, settings):
        payload = original(self, chunk, actions, settings)
        planned.append(len(chunk))
        if len(planned) == 1:
            first_done.set()
            assert release.wait(15)
        return payload

    monkeypatch.setattr(TagEditorBatches, "_plan_chunk", plan_chunk)
    service.operation_runs.background = True
    run = service.invoke(TAG_BATCH_PREVIEW, {"tracks": tracks, "actions": _UPPER})
    try:
        assert first_done.wait(15)
        service.pause_operation_run(run["run_id"])
    finally:
        release.set()
    paused = service.get_operation_run(run["run_id"], wait_seconds=20)
    assert paused["status"] == "paused", paused
    assert paused["stop_reason"] == "paused"
    assert paused["progress"]["done"] == 2
    assert paused["progress"]["total"] == 5

    service.resume_operation_run(run["run_id"])
    completed = service.get_operation_run(run["run_id"], wait_seconds=20)
    assert completed["status"] == "completed", completed
    assert completed["result"]["write_count"] == 5
    assert planned == [2, 2, 1]


def test_interrupted_preview_estimates_from_new_plans_when_checkpoint_is_ahead(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, tracks = library
    before = [Path(track["path"]).read_bytes() for track in tracks]
    batches = TagEditorBatches(service)
    arguments = batches.arguments_for_submit({"tracks": tracks, "actions": _UPPER})
    selection = arguments["_tag_selection"]["id"]
    checkpoint = f"plan:{selection}:0"
    actions = tag_editor_batches._ACTIONS.validate_python(_UPPER)
    settings = batches.editor._settings("editor", len(tracks))
    payload = batches._plan_chunk(batches._selection_chunk(selection, 0), actions, settings)
    batches._store(checkpoint, payload, datetime.now(UTC) + timedelta(days=1))

    # The first plan committed before the progress flusher wrote its position.
    previous_id = uuid4().hex
    with service.engine.begin() as connection:
        OperationRunRepository(connection).insert(
            run_id=previous_id,
            operation=TAG_BATCH_PREVIEW,
            lane="research",
            status="running",
            transport="http",
            arguments=arguments,
            items=(),
            owner="another-host:4242:deadbeef",
            owner_process_id=4242,
            progress={"done": 0, "total": 5, "position": {"done": 0, "total": 5}},
        )
    assert service.operation_runs.recover_interrupted() == [previous_id]

    extra_seconds = 0.0
    planned: list[int] = []
    planning, final_chunk = Event(), Event()
    release_first, release_final = Event(), Event()
    original_read = TagEditorBatches._read
    original_plan = TagEditorBatches._plan_chunk

    def clock() -> float:
        return time.monotonic() + extra_seconds

    def read(self, key):
        nonlocal extra_seconds
        payload = original_read(self, key)
        if key == checkpoint:
            assert payload is not None
            extra_seconds += 1.0
        return payload

    def plan(self, chunk, actions, settings):
        nonlocal extra_seconds
        planned.append(len(chunk))
        if len(planned) == 1:
            planning.set()
            assert release_first.wait(15)
            extra_seconds += 20.0
        else:
            final_chunk.set()
            assert release_final.wait(15)
        return original_plan(self, chunk, actions, settings)

    monkeypatch.setattr(service.operation_runs, "_clock", clock)
    monkeypatch.setattr(TagEditorBatches, "_read", read)
    monkeypatch.setattr(TagEditorBatches, "_plan_chunk", plan)
    service.operation_runs.background = True
    resumed = service.resume_operation_run(previous_id)
    run_id = resumed["run_id"]
    try:
        assert planning.wait(15)
        after_checkpoint = service.get_operation_run(run_id)["progress"]
        release_first.set()
        assert final_chunk.wait(15)
        after_new_work = service.get_operation_run(run_id)["progress"]
    finally:
        release_first.set()
        release_final.set()
    completed = service.get_operation_run(run_id, wait_seconds=20)
    assert run_id != previous_id and after_checkpoint["resumed_from"] == previous_id
    assert service.get_operation_run(previous_id)["status"] == "interrupted"
    assert service.get_operation_run(previous_id)["progress"]["done"] == 0
    assert after_checkpoint["position"] == {"done": 2, "total": 5}
    assert after_checkpoint["percent"] == 40.0
    assert after_checkpoint["eta_seconds"] is None
    assert after_new_work["position"] == {"done": 4, "total": 5}
    assert after_new_work["percent"] == 80.0
    assert after_new_work["eta_seconds"] == pytest.approx(10.5, abs=2)
    assert completed["status"] == "completed", completed
    assert completed["result"]["write_count"] == 5
    assert planned == [2, 1]
    assert [Path(track["path"]).read_bytes() for track in tracks] == before


def test_a_changed_track_is_left_out_and_the_rest_are_written(library) -> None:
    service, tracks = library
    preview = _preview(service, tracks)
    Path(tracks[2]["path"]).unlink()
    run = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": preview["confirmation_id"]})
    assert run["status"] == "completed", run
    result = run["result"]
    assert (result["status"], result["written"], result["left_out_count"]) == ("partial", 4, 1)
    assert result["left_out"][0]["path"] == tracks[2]["path"]
    assert result["left_out"][0]["reason"]
    assert result["activity_operation_id"]
    kept = [track for index, track in enumerate(tracks) if index != 2]
    assert _titles(kept) == [["TITLE 0"], ["TITLE 1"], ["TITLE 3"], ["TITLE 4"]]


@pytest.mark.parametrize("lost", [0, 2, 4])
def test_missing_backup_leaves_its_transaction_out_and_retry_skips_undone_chunks(library, lost):
    service, tracks = library
    saved = [Path(track["path"]).read_bytes() for track in tracks]
    plan = _preview(service, tracks)
    backup = Path(plan["items"][lost]["backup_path"])
    written = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})[
        "result"
    ]
    operation = {"operation_id": written["operation_id"]}
    parked = backup.with_suffix(".parked")
    backup.rename(parked)
    first = service.invoke(TAG_UNDO, operation)
    blocked = range(lost, min(lost + 2, 5))
    assert first["status"] == "partial"
    assert first["restored_count"] == 5 - len(blocked)
    assert [row["path"] for row in first["left_out"]] == [tracks[i]["path"] for i in blocked]
    assert tracks[lost]["path"] in first["left_out"][0]["reason"]
    assert all(
        (Path(track["path"]).read_bytes() == saved[i]) == (i not in blocked)
        for i, track in enumerate(tracks)
    )
    parked.rename(backup)
    retry = service.invoke(TAG_UNDO, operation)
    assert retry["status"] == "completed"
    assert retry["restored_count"] == len(blocked)
    assert len(retry["already_undone"]) == 2
    assert [Path(track["path"]).read_bytes() for track in tracks] == saved


@pytest.mark.parametrize("chunk_size, lost", [(2, 0), (2, 4), (1, 2)])
def test_history_keeps_one_undo_until_all_chunks_are_restored(
    library, monkeypatch: pytest.MonkeyPatch, chunk_size: int, lost: int
) -> None:
    from beatneat.application.activity_feed import read_activity

    monkeypatch.setattr(tag_editor_batches, "CHUNK_TRACKS", chunk_size)
    service, tracks = library
    before = [Path(track["path"]).read_bytes() for track in tracks]
    plan = _preview(service, tracks)
    written = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})[
        "result"
    ]
    key = "chunkrun:" + written["chunk_run_id"]

    def entry():
        rows = service.invoke("history.activity", {"filter": "tools"})["entries"]
        return next(row for row in rows if row["key"] == key)

    initial = entry()
    assert initial["undo_operation"] == TAG_UNDO
    backup = Path(plan["items"][lost]["backup_path"])
    parked = backup.with_suffix(".parked")
    backup.rename(parked)
    result = service.invoke(TAG_UNDO, {"operation_id": initial["undo_operation_id"]})
    assert result["status"] == "partial"
    partial = entry()
    assert partial["outcome"] == "done" and partial["undo_operation"] == TAG_UNDO
    assert "partly undone" in partial["detail"] and "undone later" not in partial["detail"]
    assert partial["count"] == len(tracks)
    page = read_activity(service.session_factory, offset=0)
    row = next(item for item in page.entries if item.key == key)
    assert row.undo_applies and row.undo_operation == TAG_UNDO
    assert sum(c.count for c in row.chunks if c.undone) == result["restored_count"]
    detail = service.invoke("history.activity.detail", {"key": key})
    assert detail["undo_chunks"] == [
        {"operation_id": c.operation_id, "count": c.count, "undo_operation": c.undo_operation}
        for c in row.chunks
        if not c.undone
    ]
    assert not detail["undo_albums"]
    for chunk in row.chunks:
        assert chunk.undo_operation == ("review.undo" if chunk.count == 1 else "review.bulk_undo")
    if lost == 0:
        # This bounded page sees the restored second chunk but not the first.
        feed = read_activity(service.session_factory, head_limit=2, offset=0)
        cut = next(row for row in feed.entries if row.key == key)
        assert cut.count == len(tracks) and cut.undo_operation == TAG_UNDO
        assert "partly undone" in cut.detail
    parked.rename(backup)
    retry = service.invoke(TAG_UNDO, {"operation_id": partial["undo_operation_id"]})
    assert retry["status"] == "completed"
    assert result["restored_count"] + retry["restored_count"] == len(tracks)
    complete = entry()
    assert complete["outcome"] == "undone"
    assert complete["undo_operation"] is None and complete["undo_operation_id"] is None
    assert "partly undone" not in complete["detail"]
    assert [Path(track["path"]).read_bytes() for track in tracks] == before


@pytest.mark.parametrize("changed", [False, True], ids=["missing", "changed"])
@pytest.mark.parametrize("index", [2, 4], ids=["bulk", "single"])
def test_unavailable_song_only_blocks_its_own_transaction(library, index, changed):
    service, tracks = library
    before = [Path(track["path"]).read_bytes() for track in tracks]
    plan = _preview(service, tracks)
    written = service.invoke(TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})[
        "result"
    ]
    operation = {"operation_id": written["operation_id"]}
    after = [Path(track["path"]).read_bytes() for track in tracks]
    path = Path(tracks[index]["path"])
    parked = path.with_suffix(".parked")
    # A Windows scanner may briefly hold the newly tagged song. Match wait_for_tag_access.
    for delay in (0.05, 0.10, 0.20, 0.40, 0.60, 0.65, None):
        try:
            path.rename(parked)
        except OSError as error:
            if delay is None or getattr(error, "winerror", None) not in IN_USE_WINERRORS:
                raise
            time.sleep(delay)
        else:
            break
    if changed:
        path.write_bytes(parked.read_bytes())
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["My edit"]))
        tags.save(path)
        edited = path.read_bytes()
    first = service.invoke(TAG_UNDO, operation)
    blocked = range(index, min(index + 2, len(tracks)))
    assert first["status"] == "partial" and first["restored_count"] == len(tracks) - len(blocked)
    assert first["refusal"] is None
    assert [row["path"] for row in first["left_out"]] == [tracks[i]["path"] for i in blocked]
    reason = "changed since Apply" if changed else "file is gone"
    assert all(reason in row["reason"] and str(path) in row["reason"] for row in first["left_out"])
    again = service.invoke(TAG_UNDO, operation)
    assert again["status"] == "refused" and again["restored_count"] == 0
    assert again["left_out"] == first["left_out"]
    assert all(
        Path(track["path"]).read_bytes() == (after[i] if i in blocked else before[i])
        for i, track in enumerate(tracks)
        if i != index
    )
    if changed:
        assert path.read_bytes() == edited
        path.rename(path.with_suffix(".edited"))
    else:
        assert not path.exists()
    parked.rename(path)
    retry = service.invoke(TAG_UNDO, operation)
    assert retry["status"] == "completed" and retry["restored_count"] == len(blocked)
    assert len(retry["already_undone"]) == 2
    assert [Path(track["path"]).read_bytes() for track in tracks] == before
