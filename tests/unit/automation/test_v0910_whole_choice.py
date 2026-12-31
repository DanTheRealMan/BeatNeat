"""Large choices still bind and account for every part."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from beatneat.automation import cover_facts_runs as facts
from beatneat.automation.batched_operations import BatchedOperations
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.automation.plex_playlist_operations import PlexPlaylistOperations


def test_all_skipped_groups_get_to_snapshot(monkeypatch, tmp_path):
    from beatneat.automation import duplicate_copy_operations as copies

    groups = [f"{i:032x}" for i in range(10001)]
    service = Mock()
    service.paths.cache_dir = tmp_path
    operation = Mock(_service=service)
    monkeypatch.setattr(copies, "DuplicateExclusionStore", Mock())
    monkeypatch.setattr(copies, "configuration_key", lambda *_: None)

    class ReadPage(Exception):
        pass

    def page(*args, **kwargs):
        assert kwargs["skipped_groups"] == groups
        raise ReadPage

    monkeypatch.setattr(copies, "pattern_page", page)
    with pytest.raises(ReadPage):
        DuplicateCopyOperations.audit_patterns(
            operation,
            mode="saved",
            pattern=None,
            limit=10,
            offset=0,
            subsets=["skipped"],
            skipped_groups=groups,
        )


def test_carry_plan_includes_last_playlist_entry():
    operation = Mock()
    operation._validated_assignments.return_value = {}
    operation._store.return_value.open_carries.return_value = [
        SimpleNamespace(
            carry_id=f"{i:032x}",
            successor_path=None,
            playlist_key="list",
            membership=SimpleNamespace(playlist_title="Songs", position=i),
            source_path=f"{i}.mp3",
            state="waiting",
            event_count=1,
        )
        for i in range(1001)
    ]
    result = PlexPlaylistOperations.preview_run(operation)
    assert result["needs_successor_count"] == 1001
    assert result["plan"][-1]["position"] == 1000


def test_restore_keeps_all_unknown_ids():
    operation = Mock()
    operation._restore_settings.return_value = {
        "recovery_restore_whole_albums": False,
        "recovery_restore_batch_size": 256,
    }
    operation._removals.return_value = {}
    operation._plan_playlists.return_value = ()
    operation._skip_standing.return_value = False
    ids = [f"{i:032x}" for i in range(100001)]
    plan = BatchedOperations._restore_plan(
        operation,
        run_ids=ids[:257],
        operation_ids=ids,
        undo_metadata_carry=False,
        synchronize_plex=False,
        retry_refused=False,
    )
    assert plan["unknown"] == ids
    assert plan["runs"] == ids[:257]


def test_read_cover_facts_names_every_failure(tmp_path, monkeypatch):
    store = Mock()
    store.return_value.put_many.return_value = 0
    monkeypatch.setattr(facts, "CoverFactsStore", store)
    targets = [facts.ReadTarget(i, str(tmp_path / f"{i}.mp3"), 1, 1) for i in range(501)]
    result = facts.read_targets(Mock(), targets, workers=1, reader=Mock(), record_activity=False)
    assert [item["path"] for item in result["failures"]] == [item.path for item in targets]
    assert all(item["reason"] for item in result["failures"])


@pytest.mark.parametrize("tool", ["media", "combined", "frames"])
def test_progress_cancel_before_each_new_repair(tool, tmp_path):
    from beatneat.automation import media_repairs, repair_files
    from beatneat.automation.service import AutomationService

    service = Mock()
    service._backup.return_value = service._ops._backup.return_value = tmp_path
    service._confirm.return_value = "choice"
    service._not_started = media_repairs.MediaRepairs._not_started
    service._outcome = lambda run, results, left: {"results": results}
    paths = [tmp_path / f"{i}.mp3" for i in range(3)]
    preview = {
        "items": [
            dict(path=str(p), size_bytes=1, repairs=[], status="ready", repairable=True)
            for p in paths
        ],
        "settings": {},
        "preview_id": "choice",
    }
    service.preview.return_value = service.preview_truncated_frame_repair.return_value = preview
    service._repair_song.return_value = {"path": str(paths[0]), "state": "repaired", "repairs": []}
    stops = []

    def progress(done, total, *_):
        stops.append(done)

    def cancel():
        return bool(stops)

    if tool == "media":
        write = Mock(return_value={})
        media_repairs.MediaRepairs._execute_confirmed(
            service, preview, "choice", write, cancel, progress
        )
    elif tool == "combined":
        write = service._repair_song
        repair_files.RepairFiles.execute(
            service, paths, confirmation_id="choice", is_cancelled=cancel, progress=progress
        )
    else:
        write = service._repair_truncated_frame
        AutomationService.execute_truncated_frame_repair(
            service, paths, "choice", is_cancelled=cancel, progress=progress
        )
    write.assert_not_called()
    assert stops == [0]


def test_rename_selected_albums_binds_copies_and_leaves_siblings_alone(tmp_path):
    from tests.naming_fixtures import named_library

    with named_library(tmp_path) as library:
        songs = library.album("Intake/A", 2) + library.album("Intake/B", 1, album="Wood")
        before = {path: path.read_bytes() for path in songs}
        service = library.service
        run = service.invoke(
            "library.rename.batch.preview", {"selected_paths": [str(songs[0]), str(songs[2])]}
        )
        assert run["status"] == "completed"
        plan = run["result"]
        assert plan["songs"]["held"] == 1 and plan["songs"]["move"] == 1
        assert plan["confirmation_id"] is None
        assert plan["copy_confirmation_id"]
        result = service.invoke(
            "library.rename.batch.execute",
            {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True},
        )
        assert result["result"]["renamed_count"] == 1
        assert all(path.read_bytes() == before[path] for path in songs[:2])


def test_selection_rename_undo_spans_receipt_pages(tmp_path):
    from tests.naming_fixtures import named_library

    from beatneat.application.activity_feed import read_activity

    with named_library(tmp_path) as library:
        songs = library.album("Intake/A", 2) + library.album("Intake/B", 1, album="Wood")
        original = {p: p.read_bytes() for p in songs}
        service = library.service
        plan = service.invoke(
            "library.rename.batch.preview", {"selected_paths": list(map(str, songs))}
        )["result"]
        run = service.invoke(
            "library.rename.batch.execute",
            {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True},
        )
        assert run["result"]["renamed_count"] == 3
        row = next(
            r
            for r in read_activity(service.session_factory, head_limit=1).entries
            if r.source == "whole_rename"
        )
        assert row.count == row.undo_asked == 3
        assert len(row.undo_parts) == 2
        assert tuple(p.operation_id for p in row.undo_parts) == row.operation_ids

        from beatneat.ui.activity_wiring import (
            _RENAME_PREVIEW,
            _RENAME_UNDO,
            ActivityController,
            _selected_rename_undo,
        )

        assert ActivityController._tool_undo(row)
        checked = _selected_rename_undo(
            row, _RENAME_PREVIEW, service.preview_filename_undo, lambda *_: None, None
        )
        assert len(checked["restored_paths"]) == 3
        reply = _selected_rename_undo(
            row, _RENAME_UNDO, service.undo_filename_rename, lambda *_: None, None
        )
        assert reply["restored_count"] == 3
        assert {p: p.read_bytes() for p in songs} == original


def test_separate_removals_in_one_minute_each_keep_all_members(tmp_path):
    from tests.naming_fixtures import named_library

    from beatneat.application.activity_feed import read_activity
    from beatneat.application.home_overview import read_recent_changes

    with named_library(tmp_path) as library:
        songs = library.album("Incoming", 3)
        service = library.service
        service.update_settings({"local_removal_destination": "managed_recovery"})
        for part in (songs[:1], songs[1:]):
            preview = service.preview_library_delete(list(part))
            receipt = service.execute_library_delete(
                list(part), confirmation_id=preview["confirmation_id"]
            )
            assert receipt["completed_count"] == len(part)
        for limit, counts in ((3, [2, 1]), (1, [2])):
            changes = read_recent_changes(service.session_factory, head_limit=limit)
            assert [c.count for c in changes if c.category == "library_removal"] == counts
            entries = read_activity(service.session_factory, head_limit=limit).entries
            assert [
                e.count for e in entries if e.change and e.change.category == "library_removal"
            ] == counts


@pytest.mark.parametrize("tool", ["cover facts", "remove", "rename", "rename undo", "playlist"])
def test_cancel_from_progress_prevents_the_next_part(tool, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tests.naming_fixtures import named_library

    stopped = False

    def report(done, total, *_):
        nonlocal stopped
        stopped = done > 0

    def cancel():
        return stopped

    if tool == "cover facts":
        store = Mock()
        store.return_value.put_many.return_value = 0
        monkeypatch.setattr(facts, "CoverFactsStore", store)
        targets = [
            facts.ReadTarget(i, str(tmp_path / f"{i}.mp3"), 1, 1) for i in range(facts.CHUNK + 1)
        ]
        result = facts.read_targets(
            Mock(),
            targets,
            workers=1,
            reader=Mock(),
            record_activity=False,
            controls=facts.ReadControls(progress=report, is_cancelled=cancel),
        )
        assert result["processed"] == facts.CHUNK and result["not_processed"] == 1
        assert result["status"] == "stopped"
        return
    if tool == "playlist":
        from beatneat.ui.plex_playlists_dialog import _PreviewControls

        hooks = _PreviewControls(cancel, report).hooks("playlist_recipe")
        hooks["position"](1, 2, "")
        assert not hooks["begin_write"](None)
        return
    if tool == "rename undo":
        from beatneat.ui.activity_wiring import _RENAME_UNDO, _selected_rename_undo

        parts = [SimpleNamespace(operation_id=str(i), count=1) for i in range(2)]
        entry = SimpleNamespace(undo_parts=parts, undo_asked=2)
        call = Mock(
            return_value=dict(
                operation_id="back",
                parent_operation_id="0",
                restored_count=1,
                restored_paths=["a.mp3"],
            )
        )
        answer = _selected_rename_undo(
            entry, _RENAME_UNDO, call, report, SimpleNamespace(checkpoint=cancel)
        )
        assert answer["cancelled"] and answer["restored_count"] == 1
        call.assert_called_once_with("0")
        return
    with named_library(tmp_path) as library:
        service = library.service
        service.update_settings({"local_removal_destination": "managed_recovery"})
        songs = list(library.album("A", 1)) + list(library.album("B", 1, album="Wood"))
        if tool == "remove":
            preview = service.preview_library_delete(songs)
            receipt = service.execute_library_delete(
                songs,
                confirmation_id=preview["confirmation_id"],
                progress=report,
                is_cancelled=cancel,
            )
            assert receipt["completed_count"] == 1 and receipt["remaining"] == [str(songs[1])]
        else:
            from beatneat.automation.runs import _RunState

            plan = service.invoke(
                "library.rename.batch.preview", {"selected_paths": list(map(str, songs))}
            )["result"]

            def position(state, value, _message):
                report(value["done"], value["total"])
                if cancel():
                    state.control = "cancel"

            monkeypatch.setattr(_RunState, "file_read_progress", position)
            run = service.invoke(
                "library.rename.batch.execute",
                {"confirmation_id": plan["copy_confirmation_id"], "keep_copies": True},
            )
            assert run["result"]["completed_albums"] == 1
            assert run["result"]["remaining_albums"] == 1
        assert sum(p.is_file() for p in songs) == 1


def test_lossless_choice_undo_contains_every_receipt_beyond_first_page(tmp_path, monkeypatch):
    from dataclasses import replace

    from tests.unit.application.test_v0910_activity_trim_runs import (
        _Journal,
        _rows,
        create_database,
        create_session_factory,
    )

    from beatneat.application import activity_feed
    from beatneat.ui.activity_wiring import tool_undo_spec

    engine = create_database(tmp_path / "songs.db")
    try:
        journal = _Journal(create_session_factory(engine))
        run = f"{1:032x}"
        steps = []
        for number in range(1, 4):
            start, *more = journal._song(run, number, "repaired", "duration_header", "Album")
            steps.append(replace(start, details={**start.details, "selection_id": run}))
            steps.extend(more)
        journal.events.append_many(steps)
        monkeypatch.setattr(activity_feed, "TOOL_JOURNAL_LIMIT", 1)
        (row,) = _rows(journal)
        assert row.count == row.undo_asked == 3
        assert row.undo_operation_id == run
        assert len(tool_undo_spec(row).rows) == 3
        journal.undone(run, 1)
        (row,) = _rows(journal)
        assert row.count == 3 and row.undo_asked == 2
        assert len(tool_undo_spec(row).rows) == 2
    finally:
        engine.dispose()
