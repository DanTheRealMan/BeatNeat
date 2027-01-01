"""Finished songs get a separate opt-in preview and only its exact field additions."""

from __future__ import annotations

from pathlib import Path
from threading import Event

import pytest
from mutagen.id3 import ID3
from tests.unit.application.test_release_fill import approved, evidence_for, fixed_sorts
from tests.unit.audio.test_release_fill_write import _song

from beatneat.application import release_folder_evidence as evidence
from beatneat.automation import tag_editor_batches as batches
from beatneat.automation.service import AutomationService
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.platform_paths import AppPaths

PREVIEW = "library.tags.release.preview"


def saved_releases(monkeypatch, saved):
    from beatneat.application import disc_titles, sort_names

    def read(session, ids, readings, *, rename, exact_values=None):
        assert rename
        readings.update({key: saved.get(key) for key in ids})

    monkeypatch.setattr(evidence, "read_approved_releases", read)
    monkeypatch.setattr(
        disc_titles, "finished_disc_title", lambda *args, **kwargs: ("Late takes", "")
    )
    monkeypatch.setattr(sort_names, "finished_sort_names", fixed_sorts)


@pytest.fixture
def finished(tmp_path, monkeypatch, request):
    monkeypatch.setattr(batches, "CHUNK_TRACKS", 2)
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    root = tmp_path / "songs"
    root.mkdir()
    try:
        paths = [root / f"title-{n}.mp3" for n in range(getattr(request, "param", 4) + 1)]
        for path in paths:
            _song(path)
        service.add_root(root)
        service.scan(roots=[root])
        service.update_settings({"backup_directory": str(tmp_path / "recovery")})
        flags = {"fill_missing_disc_titles": True, "fill_missing_sort_names": True}
        load = UserSettingsRepository.load

        def settings(repository):
            return load(repository).model_copy(update=flags)

        monkeypatch.setattr(UserSettingsRepository, "load", settings)
        tracks = [
            {"inventory_id": service.get_inventory(path)["id"], "path": str(path)} for path in paths
        ]
        # The fill goes by library number, and a Linux folder lists its files in any order.
        tracks.sort(key=lambda track: track["inventory_id"])
        saved = {}
        with service.session_factory.begin() as session:
            for track in tracks[:-1]:
                row = approved(track["inventory_id"], track["path"])
                session.add(row)
                saved[row.inventory_record_id] = evidence_for(row)

        saved_releases(monkeypatch, saved)
        assert not service._settings().tag_editor_enabled
        yield service, tracks, flags, saved
    finally:
        service.close()


def preview(service, **values):
    run = service.invoke(PREVIEW, values)
    assert run["status"] == "completed", run
    return run["result"]


def test_one_preview_for_either_scope_binds_the_exact_missing_fields(finished):
    service, tracks, flags, _ = finished
    original = [Path(row["path"]).read_bytes() for row in tracks]
    chosen = preview(service, tracks=tracks[:2])
    assert chosen["selection_count"] == chosen["write_count"] == 2
    result = preview(service, whole_library=True)
    assert result["status"] == "ready"
    assert result["selection_count"] == 5 and result["chunk_count"] == 3
    assert result["fields_changed"] == {"disc_title": 4, "artist_sort": 4, "album_artist_sort": 4}
    assert result["write_count"] == 4 and result["needs_research_count"] == 1
    assert result["left_out"][0]["path"] == tracks[-1]["path"]
    assert result["left_out"][0]["reason"] == "Needs research first."
    assert result["backup_retained"] and "Undo is possible" in result["backup_note"]
    page = service.invoke(
        batches.TAG_BATCH_ITEMS,
        {"confirmation_id": result["confirmation_id"], "offset": 2, "limit": 1},
    )
    assert page["total"] == 4
    (item,) = page["items"]
    assert item["path"] == tracks[2]["path"] and "manifest" not in item
    assert {entry["field"]: entry["after"] for entry in item["changes"]} == {
        "disc_title": ["Late takes"],
        "artist_sort": ["Pines, The"],
        "album_artist_sort": ["Alders, The"],
    }
    assert all(entry["before"] == [] for entry in item["changes"])
    assert [Path(row["path"]).read_bytes() for row in tracks] == original
    flags["fill_missing_sort_names"] = False
    assert preview(service, tracks=tracks[:1])["fields_changed"] == {"disc_title": 1}
    flags["fill_missing_disc_titles"] = False
    with pytest.raises(ValueError, match="Turn on"):
        service.invoke(PREVIEW, {"tracks": tracks})


def test_missing_research_is_named_even_when_nothing_can_be_written(finished):
    service, tracks, _, saved = finished
    saved.clear()
    result = preview(service, whole_library=True)
    assert result["needs_research_count"] == 5 and "confirmation_id" not in result
    page = service.invoke(
        batches.TAG_BATCH_ITEMS,
        {"confirmation_id": result["preview_id"], "kind": "left_out", "offset": 3},
    )
    assert [item["path"] for item in page["items"]] == [track["path"] for track in tracks[3:]]
    with pytest.raises(ValueError):
        service.invoke(batches.TAG_BATCH_APPLY, {"confirmation_id": result["preview_id"]})


def test_release_preview_never_accepts_arbitrary_paths_actions_or_an_implicit_scope(finished):
    service, tracks, _, _ = finished
    for values in (
        {},
        {"whole_library": "yes"},
        {"tracks": []},
        {"tracks": [tracks[0], tracks[0]]},
        {"whole_library": True, "tracks": tracks},
        {"tracks": tracks, "actions": []},
        {"whole_library": True, "_tag_selection": {"id": "x", "count": 0}},
    ):
        with pytest.raises(ValueError):
            service.invoke(PREVIEW, values)
    bad = preview(service, tracks=[{**tracks[0], "path": tracks[1]["path"]}])
    assert not bad["write_count"] and bad["left_out_count"] == 1


def apply(service, plan):
    run = service.invoke(batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})
    assert run["status"] == "completed", run.get("error")
    return run["result"]


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("offline", [False, True])
def test_fill_names_a_missing_or_offline_song_without_treating_it_as_filled(
    finished, monkeypatch, late, offline
):
    service, tracks, _, _ = finished
    path = Path(tracks[0]["path"])
    original = path.read_bytes()
    plan = preview(service, tracks=tracks[:1]) if late else None
    if offline:
        lstat = Path.lstat

        def unavailable(self):
            if self == path:
                raise OSError("The drive is offline")
            return lstat(self)

        monkeypatch.setattr(Path, "lstat", unavailable)
    else:
        path = path.rename(path.with_suffix(".away"))

    if plan is None:
        result = preview(service, tracks=tracks[:1])
        assert result["write_count"] == 0 and "confirmation_id" not in result
    else:
        result = apply(service, plan)
        assert result["written"] == 0
    (row,) = result["left_out"]
    assert row["path"] == tracks[0]["path"]
    assert row["reason"] == "The file can't be read now."
    assert path.read_bytes() == original


def test_one_confirmed_fill_skips_changed_songs_and_one_undo_skips_a_later_edit(finished):
    import os

    service, tracks, _, saved = finished
    paths = [Path(row["path"]) for row in tracks]
    before = [path.read_bytes() for path in paths]
    plan = preview(service, whole_library=True)
    stamp = paths[1].stat().st_mtime_ns
    changed = before[1][:-1] + bytes([before[1][-1] ^ 1])
    paths[1].write_bytes(changed)
    os.utime(paths[1], ns=(stamp, stamp))
    saved.pop(tracks[2]["inventory_id"])
    result = apply(service, plan)
    assert result["written"] == 2 and result["left_out_count"] == 2
    assert {item["path"] for item in result["left_out"]} == {str(paths[1]), str(paths[2])}
    assert not result.get("activity_operation_id")
    next_page = service.invoke(
        batches.TAG_BATCH_ITEMS,
        {"confirmation_id": result["report_id"], "kind": "left_out", "offset": 1},
    )
    assert next_page["total"] == 2 and next_page["items"][0]["path"] == str(paths[2])
    with pytest.raises(ValueError, match="no changes"):
        service.invoke(batches.TAG_BATCH_APPLY, {"confirmation_id": result["report_id"]})
    assert paths[1].read_bytes() == changed and paths[2].read_bytes() == before[2]
    assert paths[-1].read_bytes() == before[-1]
    for index in (0, 3):
        tags = ID3(paths[index])
        assert tags["TSST"].text == ["Late takes"]
        assert tags["TSOP"].text == ["Pines, The"]
        assert tags["TSO2"].text == ["Alders, The"]
        assert tags["TXXX:Local"].text == ["Keep this"]
        assert tags["TIT2"].text == ["By the shed"]
    with pytest.raises(ValueError):
        apply(service, plan)
    rows = service.invoke("history.activity", {"filter": "tools"})["entries"]
    edits = [row for row in rows if row["source"] == "tag-editor"]
    assert len(edits) == 1 and edits[0]["count"] == 2
    assert edits[0]["undo_operation"] == batches.TAG_UNDO
    later = paths[3].read_bytes() + b"outside edit"
    paths[3].write_bytes(later)
    result = service.invoke(batches.TAG_UNDO, {"operation_id": edits[0]["undo_operation_id"]})
    assert result["status"] == "partial" and result["restored_count"] == 1
    assert result["left_out"][0]["path"] == str(paths[3])
    assert paths[3].read_bytes() == later and paths[0].read_bytes() == before[0]


def test_history_only_keeps_the_old_tags_for_undo(finished):
    service, tracks, flags, _ = finished
    plan = preview(service, tracks=tracks[:1])
    flags["backup_strategy"] = "database_history"
    with pytest.raises(ValueError, match="backup choice"):
        apply(service, plan)
    plan = preview(service, tracks=tracks[:1])
    path = Path(plan["items"][0]["path"])
    before = path.read_bytes()
    assert plan["backup_retained"] is False and "undo" in plan["backup_note"].lower()
    result = apply(service, plan)
    assert result["written"] == 1 and result["undo_operation"] == batches.TAG_UNDO
    assert not Path(plan["items"][0]["backup_path"]).exists()
    rows = service.invoke("history.activity", {"filter": "tools"})["entries"]
    edit = next(row for row in rows if row["source"] == "tag-editor")
    assert edit["undo_operation"] == batches.TAG_UNDO
    service.invoke(batches.TAG_UNDO, {"operation_id": edit["undo_operation_id"]})
    assert path.read_bytes() == before


def test_history_detail_lists_exactly_the_added_fields_for_each_finished_song(finished):
    from beatneat.application.activity_feed import read_activity, read_activity_detail

    service, tracks, _, _ = finished
    apply(service, preview(service, tracks=tracks[:2]))
    feed = read_activity(service.session_factory, activity_filter="tools")
    entry = next(row for row in feed.entries if row.source == "tag-editor")
    report = read_activity_detail(service.session_factory, entry)
    assert len(report.tracks) == 2
    for item in report.tracks:
        assert {change.field: (change.before, change.after) for change in item.changes} == {
            "disc_title": (None, "Late takes"),
            "artist_sort": (None, "Pines, The"),
            "album_artist_sort": (None, "Alders, The"),
        }


def test_history_groups_only_the_confirmation_and_counts_beyond_its_read_window(finished):
    from beatneat.application.activity_feed import read_activity

    service, tracks, _, _ = finished
    paths = [Path(row["path"]) for row in tracks]
    original = [p.read_bytes() for p in paths]
    first = apply(service, preview(service, tracks=tracks[:1]))
    second = apply(service, preview(service, tracks=tracks[1:4]))
    entries = service.invoke("history.activity", {"filter": "tools"})["entries"]
    fills = [entry for entry in entries if entry["source"] == "tag-editor"]
    assert [entry["count"] for entry in fills] == [3, 1]
    assert all("Filled missing" in row["title"] for row in fills)
    assert [entry["key"] for entry in fills] == [
        "chunkrun:" + job["chunk_run_id"] for job in (second, first)
    ]
    # Read just the newest journal head. Undo still includes all three receipts.
    feed = read_activity(service.session_factory, activity_filter="tools", head_limit=1)
    entry = next(row for row in feed.entries if row.source == "tag-editor")
    assert entry.count == 3 and not entry.chunks
    undone = service.invoke(batches.TAG_UNDO, {"operation_id": entry.undo_operation_id})
    assert undone["restored_count"] == 3
    assert paths[0].read_bytes() != original[0]
    assert [p.read_bytes() for p in paths[1:]] == original[1:]


@pytest.mark.parametrize("after_group_record", [False, True])
def test_interruption_after_projection_never_writes_the_same_song_again(
    finished, monkeypatch, after_group_record
):
    from types import SimpleNamespace

    from beatneat.db.bulk_write_runs import BulkWriteRuns

    service, tracks, _, _ = finished
    batch = batches.TagEditorBatches(service)
    plan = preview(service, tracks=tracks[:2])
    confirmation = plan["confirmation_id"]
    controls = SimpleNamespace(
        run_id="a" * 32,
        segment=1,
        arguments={},
        resumed_from=None,
        should_stop=lambda: False,
        position_progress=lambda *_: None,
    )
    path = Path(tracks[0]["path"])
    before = path.read_bytes()
    record = BulkWriteRuns.record

    def interrupt(groups, **row):
        if after_group_record:
            record(groups, **row)
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(BulkWriteRuns, "record", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            batch.apply(confirmation, controls)
    changed = path.read_bytes()
    stamp = path.stat().st_mtime_ns
    assert changed != before
    controls.segment = 2
    result = batch.apply(confirmation, controls)
    assert result["written"] == 2 and result["left_out_count"] == 0
    assert path.stat().st_mtime_ns == stamp and path.read_bytes() == changed
    assert len(BulkWriteRuns(service.session_factory).chunks(controls.run_id)) == 2
    assert batch.undo(result["operation_id"])["restored_count"] == 2
    assert path.read_bytes() == before


def test_insufficient_space_stops_before_the_first_song(finished, monkeypatch):
    service, tracks, _, _ = finished
    paths = [Path(row["path"]) for row in tracks]
    before = [path.read_bytes() for path in paths]
    plan = preview(service, whole_library=True)
    calls = []

    def full(self, folder, *, planned_file_count, planned_bytes, **kwargs):
        calls.append((planned_file_count, planned_bytes, kwargs.get("reserve")))
        raise ValueError("The recovery drive is full.")

    monkeypatch.setattr(AutomationService, "_recovery_capacity", full)
    run = service.invoke(batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})
    assert run["status"] == "refused" and "recovery drive" in str(run["error"])
    assert calls == [(4, sum(map(len, before[:4])), True)]
    assert [p.read_bytes() for p in paths] == before


@pytest.mark.parametrize("step", ["projection", "before_record", "after_record"])
@pytest.mark.parametrize("later_edit", ["", "song", "backup"])
def test_resume_history_only_releases_only_the_verified_projected_copy(
    finished, monkeypatch, step, later_edit
):
    import os
    from types import SimpleNamespace

    from beatneat.application.file_projection import FileProjectionService
    from beatneat.db.bulk_write_runs import BulkWriteRuns

    service, tracks, flags, _ = finished
    flags["backup_strategy"] = "database_history"
    batch = batches.TagEditorBatches(service)
    plan = preview(service, tracks=tracks[:1])
    controls = SimpleNamespace(
        run_id="a" * 32,
        segment=1,
        arguments={},
        resumed_from=None,
        should_stop=lambda: False,
        position_progress=lambda *_: None,
    )
    path = Path(tracks[0]["path"])
    backup = Path(plan["items"][0]["backup_path"])
    before = path.read_bytes()
    record = BulkWriteRuns.record

    def interrupt(groups, *args, **kwargs):
        if step == "after_record":
            record(groups, **kwargs)
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        if step == "projection":
            patch.setattr(FileProjectionService, "project", interrupt)
        else:
            patch.setattr(BulkWriteRuns, "record", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            batch.apply(plan["confirmation_id"], controls)
    changed = path.read_bytes()
    stamp = path.stat().st_mtime_ns
    assert changed != before and backup.read_bytes() == before
    if later_edit:
        modified = path if later_edit == "song" else backup
        saved = modified.read_bytes()
        later = saved[:-1] + bytes([saved[-1] ^ 1])
        when = modified.stat().st_mtime_ns
        modified.write_bytes(later)
        os.utime(modified, ns=(when, when))
        if later_edit == "song":
            changed = later
        else:
            before = later
    controls.segment = 2
    result = batch.apply(plan["confirmation_id"], controls)
    assert path.stat().st_mtime_ns == stamp and path.read_bytes() == changed
    if later_edit:
        assert backup.read_bytes() == before
        assert result["backup_notices"] or result["left_out"]
    else:
        assert not backup.exists() and result["written"] == 1
        assert not result["backup_notices"]
        assert len(BulkWriteRuns(service.session_factory).chunks(controls.run_id)) == 1


@pytest.mark.parametrize("which", ["song", "backup"])
def test_an_edit_after_the_receipt_is_never_released_as_the_verified_copy(
    finished, monkeypatch, which
):
    import os

    from beatneat.db.bulk_write_runs import BulkWriteRuns

    service, tracks, flags, _ = finished
    flags["backup_strategy"] = "database_history"
    plan = preview(service, tracks=tracks[:1])
    backup = Path(plan["items"][0]["backup_path"])
    path = Path(tracks[0]["path"])
    record = BulkWriteRuns.record
    altered = path if which == "song" else backup
    changed = []

    def intervene(groups, **kwargs):
        record(groups, **kwargs)
        data = altered.read_bytes()
        changed.append(data[:-1] + bytes([data[-1] ^ 1]))
        stamp = altered.stat().st_mtime_ns
        altered.write_bytes(changed[0])
        os.utime(altered, ns=(stamp, stamp))

    monkeypatch.setattr(BulkWriteRuns, "record", intervene)
    result = apply(service, plan)
    assert altered.read_bytes() == changed[0]
    assert backup.is_file() and result["backup_notices"]


def test_resuming_cannot_release_an_original_confirmed_for_undo(finished, monkeypatch):
    from types import SimpleNamespace

    from beatneat.db.bulk_write_runs import BulkWriteRuns

    service, tracks, flags, _ = finished
    plan = preview(service, tracks=tracks[:1])
    path = Path(tracks[0]["path"])
    before = path.read_bytes()
    backup = Path(plan["items"][0]["backup_path"])
    batch = batches.TagEditorBatches(service)
    controls = SimpleNamespace(
        run_id="b" * 32,
        segment=1,
        arguments={},
        resumed_from=None,
        should_stop=lambda: False,
        position_progress=lambda *_: None,
    )

    def interrupt(*args, **kwargs):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(BulkWriteRuns, "record", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            batch.apply(plan["confirmation_id"], controls)
    flags["backup_strategy"] = "database_history"
    controls.segment = 2
    with pytest.raises(ValueError, match="backup choice"):
        batch.apply(plan["confirmation_id"], controls)
    assert backup.read_bytes() == before
    flags["backup_strategy"] = "full_file"
    result = batch.apply(plan["confirmation_id"], controls)
    assert result["written"] == 1 and backup.read_bytes() == before
    assert batch.undo(result["operation_id"])["restored_count"] == 1
    assert path.read_bytes() == before


def test_writer_lease_lost_after_recheck_prevents_a_fill(finished, monkeypatch):
    from beatneat.application import release_fill

    service, tracks, _, _ = finished
    plan = preview(service, tracks=tracks[:1])
    path = Path(tracks[0]["path"])
    before = path.read_bytes()
    original = release_fill.plan

    def lose_lease(*args, **kwargs):
        data = original(*args, **kwargs)
        monkeypatch.setattr(AutomationService, "derived_writes_allowed", lambda self: False)
        return data

    monkeypatch.setattr(release_fill, "plan", lose_lease)
    run = service.invoke(batches.TAG_BATCH_APPLY, {"confirmation_id": plan["confirmation_id"]})
    assert path.read_bytes() == before
    assert "writer" in str(run).lower() and not (run.get("result") or {}).get("written")
    assert "Check Activity" not in str(run)


@pytest.mark.parametrize("writing", [False, True])
def test_stop_and_continue_reuses_committed_work_and_the_original_scope(
    finished, monkeypatch, writing
):
    from beatneat.automation import release_fill

    service, tracks, _, _ = finished
    argument = {"tracks": tracks}
    operation = PREVIEW
    step = "plan_chunk"
    if writing:
        plan = preview(service, **argument)
        argument = {"confirmation_id": plan["confirmation_id"]}
        operation = batches.TAG_BATCH_APPLY
        step = "write_song"
    original = getattr(release_fill, step)
    calls = []
    reached, release = Event(), Event()

    def hold(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(result)
        if len(calls) == 1:
            reached.set()
            assert release.wait(15)
        return result

    monkeypatch.setattr(release_fill, step, hold)
    service.operation_runs.background = True
    run = service.invoke(operation, argument)
    try:
        assert reached.wait(15)
        service.stop_operation_run(run["run_id"])
    finally:
        release.set()
    paused = service.get_operation_run(run["run_id"], wait_seconds=20)
    assert paused["status"] == "paused" and len(calls) == 1
    with pytest.raises(ValueError):
        service.resume_operation_run(run["run_id"], arguments={"whole_library": True})
    service.operation_runs.background = False
    resumed = service.resume_operation_run(run["run_id"])
    assert resumed["status"] == "completed", resumed.get("error")
    if writing:
        assert len(calls) == 4 and resumed["result"]["written"] == 4
        restored = service.invoke(
            batches.TAG_UNDO, {"operation_id": resumed["result"]["operation_id"]}
        )
        assert restored["restored_count"] == 4, restored.get("left_out", restored.get("refusal"))
    else:
        assert len(calls) == 3 and resumed["result"]["write_count"] == 4
