"""Synthetic Review writes and the boundary between a row's preview and its Undo."""

from pathlib import Path

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _candidate
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one, group_id

from beatneat.application import activity_feed
from beatneat.application.activity_feed import read_activity
from beatneat.db.file_transaction_repository import FileTransactionEventStore


def test_a_later_refused_song_does_not_authorize_an_earlier_write(tmp_path: Path) -> None:
    service, items = _library(tmp_path, "twice", 2)
    try:
        song = Path(items[0]["path"])
        ids = [apply_one(service, item) for item in items]
        second = _candidate(service, song, "A different title")
        ids.append(apply_one(service, {"path": str(song), "candidate_id": second}))
        group = group_id(service, ids)
        offered = service.preview_stopped_batch_undo(group)
        assert not offered["changed_count"]
        song.write_bytes(b"changed outside the app")
        preview = service.preview_stopped_batch_undo(group)
        assert preview["changed_count"] == 2
        assert all(
            "song was changed after Review wrote it" in item["refused_reason"]
            for item in preview["files"]
            if item["refused_reason"]
        )
        result = service.execute_stopped_batch_undo(group, offered["confirmation_id"])
        assert result["undone_count"] == 1 and result["refused_count"] == 2
        assert song.read_bytes() == b"changed outside the app"
    finally:
        service.close()


def test_a_partial_undo_says_how_many_are_back_and_checks_the_remaining_backups(
    tmp_path: Path,
) -> None:
    service, items = _library(tmp_path, "partial", 3)
    try:
        ids = [apply_one(service, item) for item in items]
        group = group_id(service, ids)
        service.undo_review_apply(ids[-1])
        store = FileTransactionEventStore(service.session_factory)
        for op in ids[:-1]:
            backup = Path(store.load_transaction(op)[-1].payload["backup"])
            assert backup.resolve().is_relative_to(tmp_path.resolve())
            backup.unlink()
        rows = read_activity(service.session_factory, offset=0).entries
        row = next(row for row in rows if row.batch_undo_operation_id == group)
        assert "1 already put back" in row.title
        assert row.batch_undo_blocked and "backup" in row.batch_undo_blocked
    finally:
        service.close()


def test_a_missing_song_and_a_changed_backup_have_different_reasons(tmp_path: Path) -> None:
    service, items = _library(tmp_path, "reasons", 3)
    try:
        ids = [apply_one(service, item) for item in items]
        group = group_id(service, ids)
        store = FileTransactionEventStore(service.session_factory)
        backup = Path(store.load_transaction(ids[1])[-1].payload["backup"])
        assert backup.resolve().is_relative_to(tmp_path.resolve())
        backup.write_bytes(b"no longer the backup")
        Path(items[0]["path"]).unlink()
        preview = service.preview_stopped_batch_undo(group)
        valid, changed, missing = preview["files"]
        assert not valid["refused_reason"]
        assert "backup of this song has changed" in changed["refused_reason"]
        assert missing["refused_kind"] == "song_missing"
        assert "missing" in missing["refused_reason"]
    finally:
        service.close()


def test_removing_a_folder_after_preview_keeps_its_songs_and_names_the_outage(
    tmp_path: Path,
) -> None:
    service, items = _library(tmp_path, "reconnect", 2)
    try:
        ids = [apply_one(service, item) for item in items]
        group = group_id(service, ids)
        confirmed = service.preview_stopped_batch_undo(group)["confirmation_id"]
        folder = Path(items[1]["path"]).parent.parent
        paths = [Path(item["path"]) for item in items]
        assert folder.is_relative_to(tmp_path) and all(
            path.is_relative_to(folder) for path in paths
        )
        before = [path.read_bytes() for path in paths]
        away = folder.with_name("Away")
        folder.rename(away)
        preview = service.preview_stopped_batch_undo(group)
        assert not preview["offered"]
        assert {item["refused_kind"] for item in preview["files"]} == {"song_unreachable"}
        result = service.execute_stopped_batch_undo(group, confirmed)
        assert result["undone_count"] == 0 and result["refused_count"] == 2
        assert "could not be reached" in result["message"] and "changed" not in result["message"]
        assert [(away / path.relative_to(folder)).read_bytes() for path in paths] == before
    finally:
        service.close()


def test_continuation_keeps_the_ordered_group_and_rechecks_the_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, items = _library(tmp_path, "journal", 4)
    try:
        ids = [apply_one(service, item) for item in items]
        group = group_id(service, ids)
        preview = service.preview_stopped_batch_undo(group)
        monkeypatch.setattr(activity_feed, "MAX_HEAD_LIMIT", 4)
        done: list[int] = []
        paused = service.execute_stopped_batch_undo(
            group,
            preview["confirmation_id"],
            is_cancelled=lambda: len(done) > 1,
            progress=lambda count, *_: done.append(count),
        )
        assert paused["group_members"] == ids
        assert paused["undone_count"] == 1
        for members in (ids[:-1], ids[::-1], ["0" * 32, *ids[1:]]):
            with pytest.raises(ValueError):
                service.execute_stopped_batch_undo(
                    group,
                    preview["confirmation_id"],
                    previous_result={**paused, "group_members": members},
                )
        result = service.execute_stopped_batch_undo(
            group, preview["confirmation_id"], previous_result=paused
        )
        assert result["undone_count"] == 3
    finally:
        service.close()


def test_operation_run_passes_the_original_group_to_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, items = _library(tmp_path, "continue", 3)
    try:
        ids = [apply_one(service, item) for item in items]
        group = group_id(service, ids)
        preview = service.preview_stopped_batch_undo(group)
        operation = "review.stopped_batch_undo.execute"
        original = service.undo_review_apply
        execute = service.execute_stopped_batch_undo
        seen = []

        def pause_after_one(member, **options):
            result = original(member, **options)
            if member == ids[-1]:
                (run,) = service.list_operation_runs(operation=operation, limit=1)["runs"]
                service.pause_operation_run(run["run_id"])
            return result

        def check_members(*args, **options):
            previous = options.get("previous_result")
            seen.append(None if previous is None else previous["group_members"])
            return execute(*args, **options)

        monkeypatch.setattr(activity_feed, "MAX_HEAD_LIMIT", len(items))
        monkeypatch.setattr(service, "undo_review_apply", pause_after_one)
        monkeypatch.setattr(service, "execute_stopped_batch_undo", check_members)
        paused = service.submit_operation_run(
            operation, {"operation_id": group, "confirmation_id": preview["confirmation_id"]}
        )
        assert paused["status"] == "paused", paused.get("error")
        assert paused["result"]["group_members"] == ids
        finished = service.resume_operation_run(paused["run_id"])
        assert finished["status"] == "completed", finished.get("error")
        assert finished["result"]["undone_count"] == 2
        assert seen == [None, ids]
    finally:
        service.close()
