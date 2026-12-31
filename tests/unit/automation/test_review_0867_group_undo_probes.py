# ruff: noqa: F811 - the tests take the part's fixtures by their names
"""Red probes of the 0.8.67 review: the one Undo of an Activity row of single Review writes.

Each names what a person sees. They fail on the joined tree of the review and are for the author
to turn green. Invented songs only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0861_repair_on_apply import _candidate, _second_track
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    _ORIGINAL,
    _PNG,
    _approve_with_cover,
    _cover,
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)
from tests.unit.automation.test_v0867_activity_group_undo import apply_one, without_old_tags

from beatneat.application import activity_feed
from beatneat.application.activity_feed import read_activity
from beatneat.automation.service import AutomationService

PREVIEW = "review.stopped_batch_undo.preview"
EXECUTE = "review.stopped_batch_undo.execute"


def _apply(service: AutomationService, path: Path, candidate: str, **options: Any) -> dict:
    preview = service.preview_review_apply(path, candidate, **options)
    return service.execute_review_apply(
        path,
        candidate,
        **options,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
    )


def _group(service: AutomationService, ids: list[str]) -> str:
    rows = read_activity(service.session_factory, offset=0).entries
    row = next(entry for entry in rows if entry.operation_ids == tuple(reversed(ids)))
    assert row.batch_undo_operation_id is not None
    return row.batch_undo_operation_id


def _undo(service: AutomationService, group: str) -> tuple[dict, dict]:
    preview = service.invoke(PREVIEW, {"operation_id": group})
    result = service.invoke(
        EXECUTE, {"operation_id": group, "confirmation_id": preview["confirmation_id"]}
    )
    return preview, result


def test_a_song_written_twice_in_the_row_comes_back_with_one_undo(tmp_path: Path) -> None:
    """Apply, look, approve a better title, Apply again: one row, one Undo, the old song."""

    service, items = _library(tmp_path, "twice", 2)
    try:
        song, other = (Path(item["path"]) for item in items)
        before = song.read_bytes(), other.read_bytes()
        ids = [apply_one(service, items[0]), apply_one(service, items[1])]
        second = _candidate(service, song, "A better title")
        ids.append(apply_one(service, {"path": str(song), "candidate_id": second}))
        preview, result = _undo(service, _group(service, ids))
        refused = [item["refused_reason"] for item in preview["files"] if item["refused_reason"]]
        assert refused == []
        assert result["undone_count"] == 3
        assert (song.read_bytes(), other.read_bytes()) == before
    finally:
        service.close()


def test_a_song_written_twice_offers_its_later_write_first(tmp_path: Path) -> None:
    """The earlier write can't come back while the later one stands, so it has no button yet."""

    service, items = _library(tmp_path, "one-by-one", 2)
    try:
        song, other = (Path(item["path"]) for item in items)
        before, other_before = song.read_bytes(), other.read_bytes()
        first, second = apply_one(service, items[0]), apply_one(service, items[1])
        after_first, other_after = song.read_bytes(), other.read_bytes()
        better = _candidate(service, song, "A better title")
        third = apply_one(service, {"path": str(song), "candidate_id": better})
        key = "file:" + third

        def offered() -> list[str]:
            detail = service.invoke("history.activity.detail", {"key": key})
            return [item["operation_id"] for item in detail["undo_items"] if not item["undone"]]

        assert offered() == [third, second]
        service.invoke("review.undo", {"operation_id": third})
        assert song.read_bytes() == after_first
        assert offered() == [second, first]
        service.invoke("review.undo", {"operation_id": first})
        assert offered() == [second]
        assert (song.read_bytes(), other.read_bytes()) == (before, other_after)
        service.invoke("review.undo", {"operation_id": second})
        assert offered() == [] and other.read_bytes() == other_before
    finally:
        service.close()


def test_renamed_songs_of_one_playlist_all_come_back(
    service: AutomationService,
    seeded: Any,
) -> None:
    """Two songs of one playlist file, each renamed by its own Apply."""

    options = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}
    first = seeded.source_path
    service.approve(first, seeded.candidate_id)
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    playlist = first.with_name("Favorites.m3u8")
    playlist.write_bytes(f"{first.name}\r\n{second.name}\r\n".encode())
    before = first.read_bytes(), second.read_bytes(), playlist.read_bytes()
    ids = [
        _apply(service, first, seeded.candidate_id, **options)["operation_id"],
        _apply(service, second, candidate, **options)["operation_id"],
    ]
    assert not first.exists() and not second.exists()
    preview, result = _undo(service, _group(service, ids))
    refused = [(i["name"], i["refused_reason"]) for i in preview["files"] if i["refused_reason"]]
    assert refused == []
    assert result["undone_count"] == 2
    assert (first.read_bytes(), second.read_bytes(), playlist.read_bytes()) == before


def test_a_song_whose_apply_also_wrote_its_saved_cover_comes_back(
    service: AutomationService,
    seeded: Any,
) -> None:
    """``review.undo`` of that one song puts back the cover and then the tags; so must the row."""

    first = seeded.source_path
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    _approve_with_cover(service, seeded)
    before = first.read_bytes(), second.read_bytes()
    ids = [_apply(service, second, candidate)["operation_id"]]
    written = _apply(service, first, seeded.candidate_id)
    ids.append(written["operation_id"])
    assert _cover(Path(written["target_path"])) == _PNG
    preview, result = _undo(service, _group(service, ids))
    refused = [(i["name"], i["refused_reason"]) for i in preview["files"] if i["refused_reason"]]
    assert refused == []
    assert result["undone_count"] == 2
    assert _cover(first) == _ORIGINAL
    assert (first.read_bytes(), second.read_bytes()) == before


def test_a_paused_undo_of_a_large_row_can_be_continued(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Activity reads the newest 1,000 file changes (here: 6). Each song put back is one more, so
    a row's own Undo pushes its older songs out of reach and the same row is not found again."""

    monkeypatch.setattr(activity_feed, "MAX_HEAD_LIMIT", 6)
    service, items = _library(tmp_path, "window", 5)
    try:
        before = [Path(item["path"]).read_bytes() for item in items]
        ids = [apply_one(service, item) for item in items]
        rows = read_activity(service.session_factory, head_limit=6, offset=0).entries
        group = next(e for e in rows if e.operation_ids == tuple(reversed(ids)))
        operation = str(group.batch_undo_operation_id)
        preview = service.invoke(PREVIEW, {"operation_id": operation})
        assert len([i for i in preview["files"] if not i["refused_reason"]]) == 5
        done: list[int] = []
        paused = service.execute_stopped_batch_undo(
            operation,
            preview["confirmation_id"],
            is_cancelled=lambda: len(done) > 2,
            progress=lambda count, _total, _path: done.append(count),
        )
        assert paused["undone_count"] == 2 and paused["not_attempted_count"] == 3
        result = service.execute_stopped_batch_undo(operation, preview["confirmation_id"])
        assert result["undone_count"] == 3
        assert [Path(item["path"]).read_bytes() for item in items] == before
    finally:
        service.close()


def test_a_row_without_any_backup_says_so_instead_of_offering_an_undo(tmp_path: Path) -> None:
    """Backups let go by an earlier version or by their retention: nothing can be put
    back. A stopped Bulk Apply's row says why and has no button; a grouped row must do the same."""

    service, items = _library(tmp_path, "no-backup", 2)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        ids = [apply_one(service, item) for item in items]
        without_old_tags(service)
        rows = read_activity(service.session_factory, offset=0).entries
        row = next(entry for entry in rows if entry.operation_ids == tuple(reversed(ids)))
        preview = service.invoke(PREVIEW, {"operation_id": _group(service, ids)})
        assert not preview["offered"], preview["reason"]
        assert row.batch_undo_operation_id is None or row.batch_undo_blocked
    finally:
        service.close()


def test_songs_applied_after_a_stopped_batch_keep_their_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Bulk Apply stops at a bad file; within ten minutes the owner applies two more songs one
    by one. The stopped batch has its own Undo; the two songs need theirs."""

    from tests.ui.test_v0865_stopped_batch_undo_ui import _stopped_apply_row

    service, items = _library(tmp_path, "after-stop", 5)
    try:
        _stopped_apply_row(service, items[:3], monkeypatch, failing=2)
        ids = {apply_one(service, item) for item in items[3:]}
        rows = read_activity(service.session_factory, offset=0).entries
        offered = [
            (entry.title, entry.batch_undo_operation_id is not None)
            for entry in rows
            if ids & set(entry.operation_ids)
        ]
        assert offered and all(found for _title, found in offered), offered
    finally:
        service.close()
