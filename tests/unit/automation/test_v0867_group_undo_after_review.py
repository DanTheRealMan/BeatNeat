"""What the second 0.8.67 review of the grouped Undo changed: the songs of a stopped Bulk Apply
keep their own row, a paused Undo finds its songs again, Activity looks at the recovery folder
once, and the words count songs. Invented songs only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0865_stopped_batch_undo_ui import _stopped_apply_row
from tests.unit.automation.test_v0861_repair_on_apply import _candidate
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one, group_id

from beatneat.application import stopped_batch_undo as batch
from beatneat.application.activity_feed import read_activity

PREVIEW = "review.stopped_batch_undo.preview"
EXECUTE = "review.stopped_batch_undo.execute"


def test_a_stopped_batch_and_the_songs_written_beside_it_are_two_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, items = _library(tmp_path, "beside", 5)
    try:
        singles = [apply_one(service, item) for item in items[:2]]
        _stopped_apply_row(service, items[2:], monkeypatch, failing=2)
        rows = [
            row
            for row in read_activity(service.session_factory, offset=0).entries
            if row.kind == "write"
        ]
        assert [(row.count, bool(row.batch_undo_operation_id)) for row in rows] == [
            (2, False),
            (2, True),
        ]
        assert rows[1].operation_ids == tuple(reversed(singles))
    finally:
        service.close()


def test_a_paused_undo_goes_on_although_another_song_was_written_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The window holds six writes. The two Undos and the new write push the group out of it."""

    from beatneat.application import activity_feed

    service, items = _library(tmp_path, "meanwhile", 6)
    try:
        paths = [Path(item["path"]) for item in items]
        before = [path.read_bytes() for path in paths[:5]]
        ids = [apply_one(service, item) for item in items[:5]]
        group = group_id(service, ids)
        monkeypatch.setattr(activity_feed, "MAX_HEAD_LIMIT", 6)
        preview = service.invoke(PREVIEW, {"operation_id": group})
        assert preview["group_members"] == ids
        seen: list[int] = []
        paused = service.execute_stopped_batch_undo(
            group,
            preview["confirmation_id"],
            is_cancelled=lambda: len(seen) > 2,
            progress=lambda done, _total, _path: seen.append(done),
        )
        assert paused["undone_count"] == 2
        newest = apply_one(service, items[5])
        written = paths[5].read_bytes()
        assert not service.invoke(PREVIEW, {"operation_id": group})["offered"]
        again = service.invoke(
            PREVIEW, {"operation_id": group, "group_members": paused["group_members"]}
        )
        assert [item["member_operation_id"] for item in again["files"]] == ids[2::-1]
        result = service.invoke(
            EXECUTE,
            {
                "operation_id": group,
                "confirmation_id": again["confirmation_id"],
                "group_members": again["group_members"],
            },
        )
        assert result["undone_count"] == 3
        assert [path.read_bytes() for path in paths[:5]] == before
        assert paths[5].read_bytes() == written
        # Another list of songs never makes a group.
        other = service.invoke(PREVIEW, {"operation_id": group, "group_members": [*ids, newest]})
        assert not other["offered"] and not other["files"]
    finally:
        service.close()


def test_a_song_written_twice_is_one_song_in_the_words(tmp_path: Path) -> None:
    from beatneat.ui.activity_wiring import batch_undo_notice_title

    service, items = _library(tmp_path, "words", 2)
    try:
        ids = [apply_one(service, item) for item in items]
        song = Path(items[0]["path"])
        second = _candidate(service, song, "A better title")
        ids.append(apply_one(service, {"path": str(song), "candidate_id": second}))
        group = group_id(service, ids)
        preview = service.invoke(PREVIEW, {"operation_id": group})
        result = service.invoke(
            EXECUTE, {"operation_id": group, "confirmation_id": preview["confirmation_id"]}
        )
        assert (result["undone_count"], result["undone_song_count"]) == (3, 2)
        assert result["message"] == "3 changes put back."
        assert batch_undo_notice_title(result) == "2 songs put back"
    finally:
        service.close()


def test_activity_looks_at_the_recovery_folder_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "recovery"
    root.mkdir()
    backups = [root / f"{number:032x}" / "song.mp3" for number in range(200)]
    looks: list[Path] = []
    original = Path.stat

    def stat(path: Path, **options: Any) -> Any:
        if root in path.parents:
            looks.append(path)
        return original(path, **options)

    monkeypatch.setattr(Path, "stat", stat)
    assert batch.no_backup_left(backups)
    assert len(looks) == batch._LOOKS_BEFORE_LISTING
    looks.clear()
    assert batch.no_backup_left(backups)
    assert looks == []
    # One original came back: the folder's entries changed, and the row offers its Undo again.
    backups[150].parent.mkdir()
    backups[150].write_bytes(b"original")
    folder = original(root)
    if batch._FOLDERS[root].stamp == folder.st_mtime_ns:  # a coarse clock
        batch._FOLDERS.clear()
    assert not batch.no_backup_left(backups)
    # A recovery folder that does not answer says nothing about its originals.
    assert not batch.no_backup_left([tmp_path / "away" / "operation" / "song.mp3"])
    # 0.9.9: and the rows of one page ask it once between them.
    away = tmp_path / "away"
    asked: list[Path] = []
    monkeypatch.setattr(
        Path, "stat", lambda path, **options: asked.append(path) or original(path, **options)
    )
    folders: dict[Path, Any] = {}
    for number in range(9):
        assert not batch.no_backup_left([away / f"{number}" / "song.mp3"], folders)
    assert asked.count(away) == 1


def test_a_refused_preview_keeps_the_paused_undo_unless_nothing_is_left() -> None:
    from beatneat.ui.activity_wiring import _nothing_left

    group = {"operation_id": "activity-group", "files": [], "put_back_count": 0, "left_out": []}
    assert not _nothing_left(group)  # the group could not be read
    assert _nothing_left({**group, "put_back_count": 5})
    assert _nothing_left({**group, "files": [{"refused_kind": "changed"}]})
    assert not _nothing_left({**group, "files": [{"refused_kind": "song_unreachable"}]})
    assert not _nothing_left({**group, "files": [{"refused_kind": "backup_unreachable"}]})
    assert not _nothing_left({**group, "put_back_count": 4, "left_out": [{"name": "One.mp3"}]})
    assert _nothing_left({"operation_id": "0" * 32, "files": [], "put_back_count": 0})
