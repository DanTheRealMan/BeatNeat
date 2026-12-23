"""Undo of a Rename that moved a cover names the later songs that would stay without it."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library

PATTERN = "{album_artist}/{album}/{title}.mp3"


def test_rename_undo_names_a_later_song_left_without_the_moved_cover(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        first, second = (
            library.song(f"Incoming/x/a{n}.mp3", title=f"A{n}", track=n) for n in (1, 2)
        )
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"cover")
        service = library.service
        operation = library.rename([first, second])["operation_id"]
        moved = library.root / "The Alders/Coastlines/cover.jpg"
        assert moved.read_bytes() == b"cover" and not cover.exists()
        assert "folder_image_notes" not in service.preview_filename_undo(operation)
        late = library.song("Incoming/y/a3.mp3", title="A3", track=3)
        library.rename([late])
        (warning,) = service.preview_filename_undo(operation)["folder_image_notes"]
        assert warning == (
            "After this Undo, A3 will stay in Coastlines without cover.jpg. "
            "The picture goes back to x."
        )
        result = service.undo_filename_rename(operation)
        assert result["folder_image_notes"] == [warning]
        assert cover.read_bytes() == b"cover" and not moved.exists()
        assert moved.with_name("A3.mp3").is_file()


@pytest.mark.parametrize("neighbour", ["other album", "another front cover", "none"])
def test_moved_cover_note_needs_a_song_of_the_album_and_no_other_cover(
    tmp_path: Path, neighbour: str
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        songs = [library.song(f"Incoming/x/a{n}.mp3", title=f"A{n}", track=n) for n in (1, 2)]
        songs[0].with_name("cover.jpg").write_bytes(b"cover")
        operation = library.rename(songs)["operation_id"]
        if neighbour == "other album":
            library.song("The Alders/Coastlines/z.mp3", title="Z", album="Low Tide", scan=False)
        if neighbour == "another front cover":
            library.rename([library.song("Incoming/y/a3.mp3", title="A3", track=3)])
            (library.root / "The Alders/Coastlines/folder.png").write_bytes(b"front")
        preview = library.service.preview_filename_undo(operation)
        assert "folder_image_notes" not in preview


def test_album_move_undo_names_a_later_song_left_without_the_cover(tmp_path: Path) -> None:
    from beatneat.application.activity_feed import read_activity

    with named_library(tmp_path, naming_template=PATTERN, move_folder_rest=False) as library:
        songs = [library.song(f"Incoming/x/a{n}.mp3", title=f"A{n}", track=n) for n in (1, 2)]
        cover = songs[0].with_name("cover.jpg")
        cover.write_bytes(b"cover")
        service = library.service
        plan = service.invoke("library.rename.batch.preview")["result"]
        if plan["copy_albums"]:
            pytest.skip("These temporary files cannot move by handle.")
        run = service.invoke(
            "library.rename.batch.execute", {"confirmation_id": plan["confirmation_id"]}
        )
        assert run["status"] == "completed", run.get("error")
        (operation,) = [
            entry.undo_operation_id
            for entry in read_activity(service.session_factory).entries
            if entry.source == "whole_rename"
        ]
        assert operation is not None
        assert service.preview_filename_undo(operation)["folder_image_notes"] == []
        library.rename([library.song("Incoming/y/a3.mp3", title="A3", track=3)])
        (warning,) = service.preview_filename_undo(operation)["folder_image_notes"]
        assert warning == (
            "After this Undo, A3 will stay in Coastlines without cover.jpg. "
            "The picture goes back to x."
        )
        result = service.undo_filename_rename(operation)
        assert result["folder_image_notes"] == [warning]
        assert cover.read_bytes() == b"cover"
        assert (library.root / "The Alders/Coastlines/A3.mp3").is_file()
