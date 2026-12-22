"""An earlier Rename can take the folder copy back from songs left behind by Undo."""

from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v0950_full_auto_folder_order import _song
from tests.unit.automation.test_v0950_full_auto_names import _prepare

from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.metadata_mutation import MetadataMutationError

PATTERN = "{album_artist}/{album}/{title}.mp3"


@pytest.mark.parametrize("original", ["same", "edited", "missing"])
def test_rename_undo_names_the_song_that_followed_a_cover_copy(
    tmp_path: Path, original: str
) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        songs = [library.song(f"Incoming/x/a{n}.mp3", title=f"A{n}", track=n) for n in (1, 2, 3)]
        cover = songs[0].with_name("cover.jpg")
        cover.write_bytes(b"cover")
        before = {song: song.read_bytes() for song in songs}
        service = library.service
        first = library.rename(songs[:2])["operation_id"]
        copy = library.root / "The Alders/Coastlines/cover.jpg"
        assert copy.read_bytes() == cover.read_bytes()
        assert "folder_image_notes" not in service.preview_filename_undo(first)
        second = library.rename(songs[2:])["operation_id"]
        if original == "edited":
            cover.write_bytes(b"other")
        if original == "missing":
            cover.unlink()
        preview = service.preview_filename_undo(first)
        (warning,) = preview["folder_image_notes"]
        assert "Coastlines" in warning and "cover.jpg" in warning and "A3" in warning
        assert ("The picture is still in x." in warning) == (original == "same")
        assert copy.read_bytes() == b"cover"
        result = service.undo_filename_rename(first)
        assert result["folder_image_notes"] == [warning]
        assert not copy.exists()
        assert copy.with_name("A3.mp3").read_bytes() == before[songs[-1]]
        service.undo_filename_rename(second)
        assert before == {song: song.read_bytes() for song in songs}
        assert cover.exists() == (original != "missing")
        if cover.exists():
            assert cover.read_bytes() == (b"other" if original == "edited" else b"cover")


def test_undo_checks_neighbours_of_the_copy_without_requiring_a_scan(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        first, _ = library.album("Incoming/x", 2)
        first.with_name("Cover.JPG").write_bytes(b"cover")
        first.with_name("back.jpg").write_bytes(b"back")
        operation = library.rename([first])["operation_id"]
        folder = "The Alders/Coastlines"
        library.song(f"{folder}/a.mp3", title="A", album="Another", scan=False)
        (library.root / folder / "broken.mp3").write_bytes(b"broken")
        service = library.service
        assert "folder_image_notes" not in service.preview_filename_undo(operation)
        late = library.song(f"{folder}/late.mp3", title="Late", scan=False)
        (warning,) = service.preview_filename_undo(operation)["folder_image_notes"]
        assert "late" in warning and "Cover.JPG" in warning and "back.jpg" not in warning
        copy = late.with_name("Cover.JPG")
        copy.write_bytes(b"other")
        with pytest.raises(FilenameRenameError, match="changed"):
            service.undo_filename_rename(operation)
        assert not first.exists() and late.is_file() and copy.read_bytes() == b"other"


def test_undo_names_remaining_songs_only_when_the_folder_loses_its_cover(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=PATTERN) as library:
        old = library.song("The Alders/Coastlines/Earlier.mp3", title="Earlier")
        first, last = library.album("Incoming/x", 2)
        first.with_name("cover.jpg").write_bytes(b"cover")
        operation = library.rename([first])["operation_id"]
        later = library.rename([last])["operation_id"]
        service = library.service
        (warning,) = service.preview_filename_undo(operation)["folder_image_notes"]
        assert "Earlier" in warning and "Song 2" in warning and "Song 1" not in warning
        assert "arrived later" not in warning
        service.undo_filename_rename(later)
        (warning,) = service.preview_filename_undo(operation)["folder_image_notes"]
        assert "Earlier" in warning and "Song 2" not in warning
        alternate = old.with_name("folder.png")
        alternate.write_bytes(b"another front cover")
        assert "folder_image_notes" not in service.preview_filename_undo(operation)
        service.undo_filename_rename(operation)
        assert not old.with_name("cover.jpg").exists()
        assert alternate.read_bytes() == b"another front cover"


def test_full_auto_undo_names_the_later_rename_before_refusing_to_leave_a_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with named_library(tmp_path) as library:
        songs = [
            _song(library, n, "Downloads", n, "1999", date=year, edition="2012 remaster")
            for n, year in enumerate(["1969", "1969", None], 1)
        ]
        cover = songs[0].with_name("cover.jpg")
        cover.write_bytes(b"cover")
        before = {path: path.read_bytes() for path in [*songs, cover]}
        _prepare(library, monkeypatch)
        service = library.service
        preview = service.preview_full_auto(songs)
        result = service.execute_full_auto(songs, confirmation_id=preview["confirmation_id"])
        later = library.rename(songs[2:])["operation_id"]
        applied = [
            row["metadata_operation_id"]
            for row in result["items"]
            if row.get("metadata_operation_id")
        ]
        assert len(applied) == 2
        with pytest.raises(MetadataMutationError, match=r"Undo the later Rename first\."):
            service.undo_review_apply(applied[-1])
        assert all(not song.exists() for song in songs)
        assert cover.read_bytes() == b"cover"
        service.undo_filename_rename(later)
        for operation in reversed(applied):
            service.undo_review_apply(operation)
        assert before == {path: path.read_bytes() for path in before}


def test_the_album_reports_the_same_conflict_as_its_folder(tmp_path: Path) -> None:
    """The first folder's two covers take priority over a name clash on back.jpg."""
    with named_library(
        tmp_path, naming_template="{album_artist}/{album}< ({year})>/{title}.mp3"
    ) as library:
        first = library.song("The Alders/Coastlines (1990)/a.mp3", title="back", year="1969")
        second = library.song("The Alders/Coastlines (2003)/b.mp3", title="B", year="1969")
        first.with_name("cover.jpg").write_bytes(b"one")
        first.with_name("cover.png").write_bytes(b"two")
        first.with_suffix(".jpg").write_bytes(b"track")
        second.with_name("back.jpg").write_bytes(b"album")
        for selected in ([first, second], [second, first]):
            preview = library.service.preview_filename_rename(selected)
            (album,) = preview["kept_album_folders"]
            assert "cover.jpg" in album["message"] and "cover.png" in album["message"]
