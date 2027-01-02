"""0.9.13: a change from before a music folder moved loses its Undo. The person hears it before the
takeover, with the number, and Activity says it on the row. Synthetic files."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.moved_folder_world import remember, take_over_folder
from tests.unit.automation.test_v0752_reviewer_artwork import _image
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0867_activity_group_undo import apply_one

from beatneat.application.activity_feed import ActivityEntry, find_entry, read_activity
from beatneat.automation.service import AutomationService
from beatneat.ui.activity_labels import entry_words
from beatneat.ui.home_activity import row_detail

type Made = tuple[AutomationService, list[dict[str, str]], list[Path]]


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Callable[[int], Made]]:
    opened: list[AutomationService] = []

    def make(count: int) -> Made:
        service, items = _library(tmp_path, "undos", count)
        opened.append(service)
        return service, items, [Path(item["path"]) for item in items]

    yield make
    for service in opened:
        service.close()


def _lost(service: AutomationService, old: Path, new: Path) -> int:
    """What the preview says before anything is taken over."""

    move = service.invoke(
        "library.moved_folder.compare", {"old_folder": str(old), "new_folder": str(new)}
    )
    preview = service.invoke("library.moved_folder.takeover.preview", {"move_id": move["move_id"]})
    assert preview["blockers"] == [], preview
    return int(preview["undos_lost"])


def _row(service: AutomationService, operation: str) -> ActivityEntry:
    return next(
        row
        for row in read_activity(service.session_factory).entries
        if operation in row.operation_ids and not (row.change and row.change.is_undo)
    )


def _move(service: AutomationService, songs: list[Path], old: Path, new: Path) -> dict[str, Any]:
    remember(service, *songs)
    new.parent.mkdir(exist_ok=True)
    old.rename(new)
    return {"lost": _lost(service, old, new), **take_over_folder(service, old, new)}


def _undo_takeover(service: AutomationService, move_id: str) -> None:
    preview = service.invoke("library.moved_folder.undo.preview", {"move_id": move_id})
    service.invoke(
        "library.moved_folder.undo.execute",
        {"move_id": move_id, "confirmation_id": preview["confirmation_id"]},
    )


def test_separate_writes_and_a_cover_say_that_their_undo_is_gone(
    library: Callable[[int], Made], tmp_path: Path
) -> None:
    service, items, songs = library(3)
    ids = [apply_one(service, item) for item in items]
    service.invoke("review.undo", {"operation_id": ids[2]})  # nothing to lose any more
    picture = tmp_path / "front.png"
    picture.write_bytes(_image())
    preview = service.preview_cover_only(songs[1], image_path=str(picture))
    cover = service.execute_cover_only(
        songs[1], confirmation_id=preview["confirmation_id"], synchronize_plex=False
    )["receipts"][0]["operation_id"]
    before = {operation: _row(service, operation) for operation in (ids[0], cover)}
    assert all(row.undo_moved_to is None and row.undo_count for row in before.values())

    old, new = songs[0].parent, tmp_path / "New drive" / "Songs"
    moved = _move(service, songs, old, new)
    assert (moved["state"], moved["lost"]) == ("taken", 3)

    for operation in (ids[0], cover):
        row = _row(service, operation)
        assert (row.undo_moved_to, row.undo_moved_in_part) == (str(new), False)
        assert row.undo_count == 0 and row.undo_operation is None and not row.undo_applies
        assert str(new) in entry_words(row)[1] and "can't be undone" in entry_words(row)[1]
        assert "can't be undone" in row_detail(row), "Home says it too"
        found = find_entry(service.session_factory, row.key)
        assert found is not None and found.undo_moved_to == str(new)
        detail = service.invoke("history.activity.detail", {"key": row.key})
        assert str(new) in detail["entry"]["undo_unavailable_reason"]
        assert detail["undo_items"] == detail["undo_albums"] == detail["undo_chunks"] == []
        assert detail["entry"]["undo_operation"] is None

    # Back at the old place, every one of them can be undone again.
    new.rename(old)
    _undo_takeover(service, moved["move_id"])
    after = {operation: _row(service, operation) for operation in (ids[0], cover)}
    assert after == before
    service.undo_artwork(cover)


def test_a_batch_goes_back_as_a_whole_or_not_at_all(
    library: Callable[[int], Made], tmp_path: Path
) -> None:
    """One song of the batch is in the folder that moved."""

    service, items, songs = library(2)
    preview = service.preview_bulk_review_apply(items)
    batch = service.execute_bulk_review_apply(
        items,
        confirmation_id=str(preview["confirmation_id"]),
        source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        synchronize_plex=False,
    )["operation_id"]
    assert _row(service, batch).undo_count == 2
    old, new = songs[1].parent, tmp_path / "New drive" / "Songs"
    assert _move(service, songs[1:], old, new)["lost"] == 1
    row = _row(service, batch)
    assert (row.undo_moved_to, row.undo_moved_in_part, row.undo_count) == (str(new), False, 0)


def test_the_songs_that_stayed_keep_their_undo(
    library: Callable[[int], Made], tmp_path: Path
) -> None:
    service, items, songs = library(3)
    originals = [song.read_bytes() for song in songs]
    ids = [apply_one(service, item) for item in items]
    old, new = songs[1].parent, tmp_path / "New drive" / "Songs"
    assert _move(service, songs[1:2], old, new)["lost"] == 1
    row = _row(service, ids[0])
    assert row.undo_moved_to == str(new) and row.undo_moved_in_part and row.undo_applies
    assert "Some of these files" in entry_words(row)[1]
    detail = service.invoke("history.activity.detail", {"key": row.key})
    assert [item["operation_id"] for item in detail["undo_items"]] == [ids[2], ids[0]]
    assert any("Track 1" in path for path in detail["undo_unavailable"])
    service.invoke("review.undo", {"operation_id": ids[2]})
    assert songs[2].read_bytes() == originals[2]


def test_a_change_from_after_the_takeover_keeps_its_undo(
    library: Callable[[int], Made], tmp_path: Path
) -> None:
    service, items, songs = library(2)
    old, new = songs[0].parent, tmp_path / "New drive" / "Songs"
    moved = _move(service, songs, old, new)
    assert moved["lost"] == 0
    here = new / songs[0].relative_to(old)
    original = here.read_bytes()
    operation = apply_one(service, {**items[0], "path": str(here)})
    row = _row(service, operation)
    assert row.undo_moved_to is None and row.undo_count == 1
    service.invoke("review.undo", {"operation_id": operation})
    assert here.read_bytes() == original
    preview = service.invoke("library.moved_folder.undo.preview", {"move_id": moved["move_id"]})
    assert preview["blockers"] == []
    _undo_takeover(service, moved["move_id"])


def test_a_renamed_song(library: Callable[[int], Made], tmp_path: Path) -> None:
    service, _items, songs = library(2)
    service.update_settings({"path_update_mode": "standardized"})
    plan = service.preview_filename_rename([songs[1]])
    renamed = service.execute_filename_rename([songs[1]], confirmation_id=plan["confirmation_id"])[
        "operation_id"
    ]
    target = Path(plan["changes"][0]["target"])
    assert _row(service, renamed).undo_count == 1
    old, new = songs[0].parent, tmp_path / "New drive" / "Songs"
    assert _move(service, [songs[0], target], old, new)["lost"] == 1
    row = _row(service, renamed)
    assert (row.undo_moved_to, row.undo_applies) == (str(new), False)
