"""After Undo leaves two covers, no other album may take over the occupied folder."""

from pathlib import Path

import pytest
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_v0930_release_folders import PLAIN
from tests.unit.automation.test_v095_folder_owner import PATTERN, _choices, _songs
from tests.unit.automation.test_v0950_full_auto_folders import _album
from tests.unit.automation.test_v0950_full_auto_names import _prepare


def _two_covers(song: Path) -> None:
    song.with_name("cover.jpg").write_bytes(b"original")
    song.with_name("cover.png").write_bytes(b"second picture")


def _files(library: NamedLibrary) -> dict[Path, bytes]:
    return {file: file.read_bytes() for file in library.root.rglob("*") if file.is_file()}


def _check_holds(outgoing: list[Path], incoming: list[Path], reasons: dict[Path, str]) -> None:
    assert reasons.keys() == {*outgoing, *incoming}
    for song in outgoing:
        assert "cover.jpg" in reasons[song] and "cover.png" in reasons[song]
    for song in incoming:
        assert "Coastlines" in reasons[song] and "Piers" in reasons[song]


@pytest.mark.parametrize("arrivals_first", [False, True])
def test_rename_keeps_the_arriving_album_out_after_undo(
    tmp_path: Path, arrivals_first: bool
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        outgoing = _songs(library, "The Alders/Piers", "Coastlines")
        cover = outgoing[0].with_name("cover.jpg")
        cover.write_bytes(b"original")
        renamed = library.rename(outgoing)
        cover.parent.mkdir(parents=True, exist_ok=True)
        cover.with_suffix(".png").write_bytes(b"second picture")
        library.service.undo_filename_rename(renamed["operation_id"])
        incoming = _songs(library, "Incoming", "Piers")
        before = _files(library)
        songs = incoming + outgoing if arrivals_first else outgoing + incoming
        preview = library.service.preview_filename_rename(songs)
        assert not preview["changes"]
        reasons = {Path(row["source"]): row["reason"] for row in preview["skipped"]}
        _check_holds(outgoing, incoming, reasons)
        assert _files(library) == before


@pytest.mark.parametrize("arrivals_first", [False, True])
def test_bulk_writes_approved_tags_without_mixing_the_two_albums(
    tmp_path: Path, arrivals_first: bool
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        outgoing = _songs(library, "The Alders/Piers", "Coastlines")
        _two_covers(outgoing[0])
        incoming = _songs(library, "Incoming", "Piers")
        songs = incoming + outgoing if arrivals_first else outgoing + incoming
        choices = _choices(library, songs)
        before = _files(library)
        service = library.service
        preview = service.preview_bulk_review_apply(choices)
        assert not preview["path_changes"]
        reasons = {Path(row["path"]): row["reason"] for row in preview["path_change_holds"]}
        _check_holds(outgoing, incoming, reasons)
        assert _files(library) == before
        result = service.execute_bulk_review_apply(
            choices,
            confirmation_id=preview["confirmation_id"],
            source_removal_confirmation_id=preview["source_removal_confirmation_id"],
        )
        after = _files(library)
        assert after.keys() == before.keys()
        for path in songs:
            assert service.get_inventory(path)["title"] == f"New {path.stem}"
        for picture in before.keys() - set(songs):
            assert after[picture] == before[picture]
        service.undo_bulk_review_apply(result["operation_id"])
        assert _files(library) == before


@pytest.mark.parametrize("arrivals_first", [False, True])
def test_full_auto_plan_preview_and_result_hold_every_song_of_both_albums(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arrivals_first: bool
) -> None:
    with named_library(tmp_path, naming_template=PLAIN) as library:
        outgoing = _album(library, "approved approved", "The Alders/Piers")
        _two_covers(outgoing[0])
        incoming = _album(library, "approved approved", album="Piers")
        songs = incoming + outgoing if arrivals_first else outgoing + incoming
        _prepare(library, monkeypatch)
        service = library.service
        before = _files(library)
        plan = service.plan_full_auto(songs)
        preview = service.preview_full_auto(songs)
        assert _files(library) == before
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        assert result["applied_count"] == 0
        assert _files(library) == before
        assert len(preview["folder_image_holds"]) == len(songs)
        assert not preview["preview"].get("companion_moves")
        assert not any((row.get("filename") or {}).get("rename") for row in plan["items"])
        expected = {Path(row["path"]): row["expected_outcome"] for row in plan["items"]}
        actual = {Path(row["path"]): row["outcome"] for row in result["items"]}
        assert actual == expected == dict.fromkeys(songs, "companion_review_required")
        reasons = {Path(row["path"]): row["path_change_hold"] for row in result["items"]}
        _check_holds(outgoing, incoming, reasons)
