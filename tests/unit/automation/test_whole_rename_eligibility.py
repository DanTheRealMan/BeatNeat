"""The whole-album preview chooses copies before asking the user to confirm."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_local_lyrics_apply import exported as exported
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

from beatneat.application import move_without_copy as core


def _rows(service, preview):
    return service.invoke(ITEMS, {"preview_id": preview["preview_id"]})["items"]


@pytest.mark.parametrize("condition", ["missing", "edited", "moved"])
def test_tracked_lyrics_require_copies_even_without_a_sidecar_move(exported, condition) -> None:
    library, song, _, result = exported
    service = library.service
    words = Path(result["lyric_file"])
    if condition == "moved":
        song = Path(library.rename([song])["changes"][0]["target"])
        words = song.with_suffix(".txt")
        assert words.read_bytes() == b"First light"
    if condition == "edited":
        words.write_bytes(b"Edited outside")
    else:
        words.unlink()
    service.update_settings({"naming_template": "{title}.mp3"})
    second = library.song("Incoming/More.mp3", title="Lake", track=2)
    before = {path: path.read_bytes() for path in (song, second)}
    plan = _preview(service)
    rows = _rows(service, plan)
    assert plan["copy_albums"] == 1 and plan["recovery"]["files"] == 2
    assert len(rows) == 2 and all("lyrics" in row["copy_reason"] for row in rows)
    run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
    assert run["result"]["renamed_count"] == 2
    rows = _rows(service, plan)
    assert {row["route"] for row in rows} == {"copy"}
    service.undo_filename_rename(rows[0]["operation_id"])
    assert {path: path.read_bytes() for path in before} == before
    if condition == "edited":
        assert words.read_bytes() == b"Edited outside"
    else:
        assert not words.exists()


def test_a_tracked_export_on_an_unchanged_song_affects_only_its_album(exported) -> None:
    library, song, _, _ = exported
    service = library.service
    service.update_settings({"naming_template": "{title}.mp3"})
    song = Path(library.rename([song])["changes"][0]["target"])
    assert song.with_suffix(".txt").read_bytes() == b"First light"
    sibling = library.song("Incoming/More.mp3", title="Lake", track=2)
    other = library.song("Elsewhere/Wind.mp3", title="South", album="Wind")
    plan = _preview(service)
    rows = {Path(row["source"]): row for row in _rows(service, plan)}
    assert rows[song]["status"] == "unchanged"
    assert rows[sibling]["status"] == "move"
    assert "lyrics" in rows[sibling]["copy_reason"]
    assert "lyrics" not in rows[other]["copy_reason"]


def test_new_export_on_a_stationary_sibling_invalidates_a_sealed_move(exported) -> None:
    library, song, _, result = exported
    service = library.service
    service.invoke("library.lyrics.local.undo", {"operation_id": result["operation_id"]})
    service.update_settings({"naming_template": "{title}.mp3", "local_lyrics_enabled": True})
    song = Path(library.rename([song])["changes"][0]["target"])
    sibling = library.song("Incoming/More.mp3", title="Lake", track=2)
    report = _preview(service)
    assert not any("lyrics" in row["copy_reason"] for row in _rows(service, report))
    preview = service.invoke(
        "library.lyrics.local.preview",
        {
            "inventory_id": service.get_inventory(song)["id"],
            "path": str(song),
            "direction": "export",
        },
    )
    service.invoke(
        "library.lyrics.local.execute",
        {"direction": "export", "confirmation_id": preview["confirmation_id"]},
    )
    run = service.invoke(EXECUTE, {"confirmation_id": report["confirmation_id"]})
    assert run["result"]["failed_albums"] == 1 and sibling.is_file()
    assert song.with_suffix(".txt").read_bytes() == b"First light"


def test_folder_case_change_uses_copy_route_with_the_core_explanation(tmp_path: Path) -> None:
    with named_library(tmp_path, move_folder_rest=False) as library:
        song = library.song("The Alders/coastlines/Old.mp3", title="New")
        expected = library.root / "The Alders/Coastlines/01 - New.mp3"
        if not expected.parent.is_dir():
            pytest.skip("This filesystem distinguishes folder spellings by case")
        reason = core.check_eligibility(song, expected)
        assert reason and reason.reason == "folder_case_change"
        plan = _preview(library.service)
        (row,) = _rows(library.service, plan)
        assert row["copy_reason"] == reason.message and plan["copy_albums"] == 1
        assert row["target"] == str(expected)
        before = song.read_bytes()
        run = library.service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["renamed_count"] == 1
        (row,) = _rows(library.service, plan)
        assert row["route"] == "copy" and expected.read_bytes() == before
        library.service.undo_filename_rename(row["operation_id"])
        assert song.read_bytes() == before


def test_member_limit_includes_companions_and_allows_the_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert core.MAX_MEMBERS == 1024
    # Lower the core's limit so the real copy transaction exercises both sides in a tiny album.
    monkeypatch.setattr(core, "MAX_MEMBERS", 2)
    with named_library(tmp_path, move_folder_rest=False) as library:
        first, second = library.album("Rip", 2)
        service = library.service
        boundary = _preview(service)
        assert not any("limit" in row["copy_reason"] for row in _rows(service, boundary))
        lrc = first.with_suffix(".lrc")
        lrc.write_bytes(b"[00:01]Hello")
        before = {path: path.read_bytes() for path in (first, second, lrc)}
        plan = _preview(service)
        assert plan["copy_albums"] == 1 and plan["recovery"]["files"] == 3
        rows = _rows(service, plan)
        assert all("limit" in row["copy_reason"] and "2" in row["copy_reason"] for row in rows)
        run = service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert run["result"]["renamed_count"] == 2
        rows = _rows(service, plan)
        assert {row["route"] for row in rows} == {"copy"}
        service.undo_filename_rename(rows[0]["operation_id"])
        assert {path: path.read_bytes() for path in before} == before
