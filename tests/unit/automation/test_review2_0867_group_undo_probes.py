# ruff: noqa: F811 - the tests take the part's fixtures by their names
"""Probes of the second 0.8.67 review (T1064): the one Undo of an Activity row.

Invented songs only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0865_stopped_batch_undo_ui import _stopped_apply_row
from tests.unit.automation.test_review_0867_group_undo_probes import (
    EXECUTE,
    PREVIEW,
    _apply,
    _group,
    _undo,
)
from tests.unit.automation.test_v0861_repair_on_apply import _candidate, _second_track
from tests.unit.automation.test_v0863_rolled_back_approvals import _library
from tests.unit.automation.test_v0865_saved_cover_server_writes import (
    seeded,  # noqa: F401 - the part's fixture
    service,  # noqa: F401 - the part's fixture
)
from tests.unit.automation.test_v0867_activity_group_undo import apply_one, without_old_tags

from beatneat.application.activity_feed import read_activity
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore

_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
RENAMES = {"path_update_mode": "standardized", "naming_template": "{artist} - {title}.mp3"}


def _refused(preview: dict[str, Any]) -> list[tuple[str, str]]:
    return [(i["name"], i["refused_reason"]) for i in preview["files"] if i["refused_reason"]]


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _rename(service: Any, song: Path, candidate: str) -> tuple[Path, str]:
    applied = _apply(service, song, candidate, **RENAMES)
    return Path(applied["target_path"]), applied["operation_id"]


def _rename_chain(service: Any, seeded: Any, titles: tuple[str, ...]) -> list[str]:
    """One song: its seeded title first, then each of ``titles``."""

    service.approve(seeded.source_path, seeded.candidate_id)
    song, first = _rename(service, seeded.source_path, seeded.candidate_id)
    ids = [first]
    for title in titles:
        song, operation = _rename(service, song, _candidate(service, song, title))
        ids.append(operation)
        assert title in song.name
    return ids


def test_a_song_renamed_twice_comes_back(service: Any, seeded: Any) -> None:
    folder = seeded.source_path.parent
    before = _tree(folder)
    ids = _rename_chain(service, seeded, ("Dawn", "Dusk"))
    preview, result = _undo(service, _group(service, ids))
    assert _refused(preview) == []
    assert result["undone_count"] == 3
    assert _tree(folder) == before


def test_a_song_renamed_twice_comes_back_with_its_lyrics_file(service: Any, seeded: Any) -> None:
    """Fixed. The preview looks for the lyrics file at the first Apply's name, where the newer Undo
    of the same row will put it back. One Undo leaves the song at its first new name."""

    seeded.source_path.with_suffix(".lrc").write_bytes(b"[00:01.00]An invented line\n")
    folder = seeded.source_path.parent
    before = _tree(folder)
    ids = _rename_chain(service, seeded, ("Dawn",))
    preview, result = _undo(service, _group(service, ids))
    print(_refused(preview), result["message"])
    assert _refused(preview) == []
    assert result["undone_count"] == 2
    assert _tree(folder) == before


def test_a_song_renamed_twice_comes_back_in_its_playlist(service: Any, seeded: Any) -> None:
    folder = seeded.source_path.parent
    second, candidate = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    (folder / "Favorites.m3u8").write_bytes(
        f"{seeded.source_path.name}\r\n{second.name}\r\n".encode()
    )
    before = _tree(folder)
    service.approve(seeded.source_path, seeded.candidate_id)
    song, first = _rename(service, seeded.source_path, seeded.candidate_id)
    _second, middle = _rename(service, second, candidate)
    _song, last = _rename(service, song, _candidate(service, song, "Dusk"))
    preview, result = _undo(service, _group(service, [first, middle, last]))
    assert _refused(preview) == []
    assert result["undone_count"] == 3
    assert _tree(folder) == before


def test_a_song_that_took_an_older_songs_name(service: Any, seeded: Any) -> None:
    """Song 1 is renamed to "Dawn", then to "Dusk"; song 2 is renamed to the free "Dawn"."""

    folder = seeded.source_path.parent
    second, _unused = _second_track(service, seeded, "Second Source.mp3", "Second Title")
    before = _tree(folder)
    ids = _rename_chain(service, seeded, ("Dawn", "Dusk"))
    taken, operation = _rename(service, second, _candidate(service, second, "Dawn"))
    assert taken.exists() and "Dawn" in taken.name
    preview, result = _undo(service, _group(service, [*ids, operation]))
    assert _refused(preview) == []
    assert result["undone_count"] == 4
    assert _tree(folder) == before


def test_an_album_folder_moved_twice_comes_back_with_its_cover_image(
    service: Any, seeded: Any
) -> None:
    """Fixed. The same with ``cover.jpg`` of an album folder that two Applies moved."""

    options = {**RENAMES, "naming_template": "{title}/{artist} - {title}.mp3"}
    folder = seeded.source_path.parent
    (folder / "cover.jpg").write_bytes(_JPEG)
    before = _tree(folder)
    service.approve(seeded.source_path, seeded.candidate_id)
    first = _apply(service, seeded.source_path, seeded.candidate_id, **options)
    song = Path(first["target_path"])
    second = _apply(service, song, _candidate(service, song, "Dawn"), **options)
    assert Path(second["target_path"]).with_name("cover.jpg").exists()
    ids = [first["operation_id"], second["operation_id"]]
    preview, result = _undo(service, _group(service, ids))
    print(_refused(preview), result["message"])
    assert _refused(preview) == []
    assert _tree(folder) == before


def test_a_song_at_its_newer_name_is_not_called_missing(service: Any, seeded: Any) -> None:
    """Fixed. A song renamed twice; the newest file was edited by another program. Nothing can come
    back, and the older write is reported as "The song is missing from its folder", although the
    song lies there under the name Review gave it last."""

    ids = _rename_chain(service, seeded, ("Dawn",))
    song = next(seeded.source_path.parent.glob("*Dawn*"))
    song.write_bytes(song.read_bytes() + b"another program")
    preview = service.invoke(PREVIEW, {"operation_id": _group(service, ids)})
    print([(item["name"], item["refused_kind"]) for item in preview["files"]])
    assert song.exists()
    assert "song_missing" not in {item["refused_kind"] for item in preview["files"]}


def test_the_undos_result_does_not_call_a_song_missing_that_it_just_put_back(
    service: Any, seeded: Any
) -> None:
    """Fixed. The first write's backup was let go: the preview says so and offers the second one.
    The result then says "1 put back, 1 missing" of one and the same song."""

    ids = _rename_chain(service, seeded, ("Dawn",))
    store = FileTransactionEventStore(service.session_factory)
    Path(store.load_transaction(ids[0])[-1].payload["backup"]).unlink()
    preview, result = _undo(service, _group(service, ids))
    print(_refused(preview), "->", result["message"])
    assert [kind for kind in (i["refused_kind"] for i in preview["files"]) if kind] == ["no_backup"]
    assert "missing" not in result["message"]


def _rows(service: Any) -> list[Any]:
    return list(read_activity(service.session_factory, offset=0).entries)


def test_the_songs_a_stopped_bulk_apply_wrote_stay_in_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fixed. A Bulk Apply writes three songs and stops at the fourth. Until now Activity and Home
    listed "Wrote 3 tracks" with their names. The row is gone, and the approvals of the three
    now read "Decisions only; nothing written"."""

    service, items = _library(tmp_path, "stopped", 4)
    try:
        _stopped_apply_row(service, items, monkeypatch, failing=3)
        rows = _rows(service)
        print([(row.title, row.detail) for row in rows if row.kind != "read"])
        written = [row for row in rows if row.kind == "write"]
        assert [row.count for row in written] == [3]
        assert not any(
            row.kind == "decision" and row.count > 1 and "nothing written" in row.detail
            for row in rows
        )
    finally:
        service.close()


def test_one_song_of_a_stopped_bulk_apply_put_back_on_its_own_is_in_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fixed. The person undoes one of those songs. The file changes, and Activity says nothing."""

    service, items = _library(tmp_path, "stopped-one", 3)
    try:
        batch = _stopped_apply_row(service, items, monkeypatch, failing=2)
        event = BulkFileTransactionEventStore(service.session_factory).load_transaction(batch)[-1]
        undone = service.undo_review_apply(event.payload["member_operation_ids"][0])
        assert any(undone["operation_id"] in row.operation_ids for row in _rows(service))
    finally:
        service.close()


def test_the_detail_of_a_row_without_backups_says_the_same_as_the_list(tmp_path: Path) -> None:
    """Fixed. ``history.activity`` says that the row's Undo is blocked; ``history.activity.detail``
    of the same row offers it."""

    service, items = _library(tmp_path, "detail", 2)
    try:
        service.update_settings({"backup_strategy": "database_history"})
        ids = [apply_one(service, item) for item in items]
        without_old_tags(service)
        listed = service.invoke("history.activity", {})["entries"]
        row = next(entry for entry in listed if entry["operation_ids"] == ids[::-1])
        assert row["batch_undo_blocked"]
        detail = service.invoke("history.activity.detail", {"key": row["key"]})["entry"]
        assert detail["batch_undo_blocked"] == row["batch_undo_blocked"]
    finally:
        service.close()


def test_a_song_edited_between_the_undos_of_its_two_writes_is_kept(tmp_path: Path) -> None:
    """Right. Another program saves the song right after its newer write was put back."""

    service, items = _library(tmp_path, "between", 2)
    try:
        song = Path(items[0]["path"])
        ids = [apply_one(service, items[0]), apply_one(service, items[1])]
        second = _candidate(service, song, "A better title")
        ids.append(apply_one(service, {"path": str(song), "candidate_id": second}))
        group = _group(service, ids)
        preview = service.invoke(PREVIEW, {"operation_id": group})
        original = service.undo_review_apply

        def edit_after(operation_id: str, **options: Any) -> Any:
            result = original(operation_id, **options)
            if operation_id == ids[-1]:
                song.write_bytes(b"saved by another program")
            return result

        service.undo_review_apply = edit_after  # type: ignore[method-assign]
        result = service.invoke(
            EXECUTE, {"operation_id": group, "confirmation_id": preview["confirmation_id"]}
        )
        assert (result["undone_count"], result["refused_count"]) == (2, 1)
        assert song.read_bytes() == b"saved by another program"
    finally:
        service.close()
