"""A configured intake folder hands off its cover only with a proven whole album."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0950_full_auto_folders import _album
from tests.unit.automation.test_v0950_full_auto_names import _prepare


@pytest.mark.parametrize(
    "states",
    [
        "approved approved approved",
        "new new new",
        "approved",
        "right right right",
        "approved right right",
    ],
)
def test_intake_full_auto_moves_one_album_with_the_confirmed_cover_and_undo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, states: str
) -> None:
    with named_library(tmp_path) as library:
        service = library.service
        folder = library.root / "Incoming"
        service.update_settings({"intake_folders": [str(folder)], "intake_full_auto": True})
        songs = _album(library, states)
        image = folder / "cover.jpg"
        image.write_bytes(b"album cover")
        before = {path: path.read_bytes() for path in [*songs, image]}
        _prepare(library, monkeypatch)
        plan = service.plan_full_auto(songs)
        preview = service.preview_full_auto(songs)
        assert before == {path: path.read_bytes() for path in before}
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        destination = library.root / "The Alders" / "Coastlines (1969)"
        assert {Path(row.get("target_path", row["path"])).parent for row in result["items"]} == {
            destination
        }, [
            (
                item["outcome"],
                item.get("path_change_hold"),
                item.get("warnings"),
                item.get("message"),
            )
            for item in result["items"]
        ]
        assert {row["filename"]["target_path"] for row in plan["items"]} == {
            row["target_path"] for row in result["items"]
        }
        assert not image.exists() and (destination / image.name).read_bytes() == before[image]
        assert any(
            row.get("intake_album") is True
            and any(
                move["shared_folder"]
                and move["source"]["path"] == str(image)
                and move["target_path"] == str(destination / image.name)
                for move in row["companions"]
            )
            for row in preview["preview"]["companion_moves"]
        )
        for row in result["items"]:
            if row.get("metadata_operation_id"):
                service.undo_review_apply(row["metadata_operation_id"])
            else:
                service.undo_filename_rename(row["filename_operation_id"])
        assert before == {path: path.read_bytes() for path in before}
        assert not (destination / image.name).exists()


def test_mixed_intake_last_song_stays_with_unproven_cover_as_planned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        service = library.service
        folder = library.root / "Incoming"
        service.update_settings({"intake_folders": [str(folder)], "intake_full_auto": True})
        songs = _album(library, "approved approved") + _album(library, "approved", album="Piers")
        image = folder / "cover.jpg"
        image.write_bytes(b"shared")
        _prepare(library, monkeypatch)
        plan = service.plan_full_auto(songs)
        preview = service.preview_full_auto(songs)
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        assert image.read_bytes() == b"shared"
        planned = {row["path"]: row for row in plan["items"]}
        assert result["applied_count"] == len(songs)
        for row in result["items"]:
            item = planned[row["path"]]
            name = item["filename"]
            assert (name.get("target_path") or item["path"]) == row["target_path"]
            if row["target_path"] == row["path"]:
                assert not name["rename"]
                assert "companion" in name["reason"]
                assert "companion" in row["path_change_hold"]
        assert sum(song.exists() for song in songs) == 1


@pytest.mark.parametrize("change", ["new_audio", "image_changed", "destination", "disabled"])
def test_modified_intake_album_requires_another_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    with named_library(tmp_path) as library:
        service = library.service
        folder = library.root / "Incoming"
        service.update_settings({"intake_folders": [str(folder)], "intake_full_auto": True})
        songs = _album(library, "approved approved")
        cover = folder / "cover.jpg"
        cover.write_bytes(b"original")
        _prepare(library, monkeypatch)
        preview = service.preview_full_auto(songs)
        if change == "new_audio":
            library.song("Incoming/03.mp3", title="Another album", album="Elsewhere")
        elif change == "image_changed":
            cover.write_bytes(b"new art!")
        elif change == "disabled":
            service.update_settings({"intake_full_auto": False})
        else:
            extra = library.root / "The Alders" / "Coastlines (1969)" / "cover.png"
            extra.parent.mkdir(parents=True)
            extra.write_bytes(b"external")
        before = {path: path.read_bytes() for path in library.root.rglob("*") if path.is_file()}
        with pytest.raises(ValueError):
            service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        assert before == {
            path: path.read_bytes() for path in library.root.rglob("*") if path.is_file()
        }


def test_incomplete_selection_never_claims_the_intake_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        service = library.service
        folder = library.root / "Incoming"
        service.update_settings({"intake_folders": [str(folder)], "intake_full_auto": True})
        songs = _album(library, "approved approved approved")
        cover = folder / "cover.jpg"
        cover.write_bytes(b"original")
        _prepare(library, monkeypatch)
        preview = service.preview_full_auto(songs[:2])
        assert not any(
            row.get("intake_album") for row in preview["preview"].get("companion_moves", ())
        )
        result = service.execute_full_auto(songs[:2], confirmation_id=preview["confirmation_id"])
        assert result["applied_count"] == 2
        assert songs[-1].is_file() and cover.read_bytes() == b"original"
        assert list(library.root.rglob("cover.jpg")) == [cover]
