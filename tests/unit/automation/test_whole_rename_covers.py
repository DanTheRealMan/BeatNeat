"""Two albums leaving one folder share its picture until the last departure."""

import os
from pathlib import Path

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_whole_rename import EXECUTE, ITEMS, _preview

_TEMPLATE = "{album_artist}/{album}/{title}.mp3"


@pytest.mark.parametrize("copies", [False, True])
def test_only_the_last_album_takes_the_picture_and_undo_puts_it_back(
    tmp_path: Path, copies: bool
) -> None:
    with named_library(tmp_path, naming_template=_TEMPLATE) as library:
        service = library.service
        first = library.song("Incoming/x/c.mp3", title="C", album="Coastlines")
        last = library.song("Incoming/x/w.mp3", title="W", album="Wood")
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"shared picture")
        before = {path: path.read_bytes() for path in (first, last, cover)}
        report = _preview(service)
        scope = {"preview_id": report["preview_id"]}
        warnings = service.invoke(ITEMS, {**scope, "kind": "warnings"})["items"]
        assert report["albums"]["move"] == 2
        confirm = report["copy_confirmation_id" if copies else "confirmation_id"]
        run = service.invoke(EXECUTE, {"confirmation_id": confirm, "keep_copies": copies})
        assert run["status"] == "completed", run
        assert run["result"]["failed_albums"] == 0, run
        assert run["result"]["completed_albums"] == 2
        rows = service.invoke(ITEMS, scope)["items"]
        early, final = rows
        assert [Path(row["source"]) for row in rows] == [first, last]
        old_cover = Path(early["target"]).with_name(cover.name)
        new_cover = Path(final["target"]).with_name(cover.name)
        assert not old_cover.exists() and not cover.exists()
        assert new_cover.read_bytes() == before[cover]
        assert report["copy_recovery"]["files"] == 3
        assert report["copy_recovery"]["bytes"] == sum(map(len, before.values()))
        assert [
            note["album"]
            for note in warnings
            if "check that it is the right cover" in note["reason"]
        ] == [final["album"]]
        assert any(f"Move {cover} to {new_cover}." == note["reason"] for note in warnings)
        for row in reversed(rows):
            service.preview_filename_undo(row["operation_id"])
            service.undo_filename_rename(row["operation_id"])
            assert cover.read_bytes() == before[cover]
        assert before == {path: path.read_bytes() for path in before}
        assert not new_cover.exists()


@pytest.mark.parametrize("copies", [False, True])
def test_the_last_album_cannot_take_a_changed_cover(tmp_path: Path, copies: bool) -> None:
    with named_library(tmp_path, naming_template=_TEMPLATE) as library:
        service = library.service
        first = library.song("Incoming/a.mp3", title="A", album="One")
        last = library.song("Incoming/b.mp3", title="B", album="Two")
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"first")
        report = _preview(service)
        assert report["copy_recovery"]["files"] == 3
        saved = cover.stat()
        cover.write_bytes(b"other")
        os.utime(cover, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        confirm = report["copy_confirmation_id" if copies else "confirmation_id"]
        run = service.invoke(EXECUTE, {"confirmation_id": confirm, "keep_copies": copies})
        assert run["status"] == "completed", run
        assert run["result"]["completed_albums"] == run["result"]["failed_albums"] == 1
        assert not first.exists() and last.exists()
        assert cover.read_bytes() == b"other"
        assert list(library.root.rglob("cover.jpg")) == [cover]


def test_a_missing_predecessor_is_not_proof_of_a_successful_departure(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=_TEMPLATE) as library:
        service = library.service
        first = library.song("Incoming/a.mp3", title="A", album="One")
        last = library.song("Incoming/b.mp3", title="B", album="Two")
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"shared")
        report = _preview(service)
        first.rename(library.root / "outside.mp3")
        run = service.invoke(EXECUTE, {"confirmation_id": report["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["failed_albums"] == 2
        assert run["result"]["renamed_count"] == 0
        assert last.exists() and cover.read_bytes() == b"shared"


@pytest.mark.parametrize("resident_album", ["Other", "Two"])
def test_an_unscanned_neighbour_keeps_the_cover(tmp_path: Path, resident_album: str) -> None:
    with named_library(tmp_path, naming_template=_TEMPLATE) as library:
        service = library.service
        first = library.song("Incoming/a.mp3", title="A", album="One")
        library.song("Incoming/b.mp3", title="B", album="Two")
        resident = library.song("Incoming/c.mp3", title="C", album=resident_album, scan=False)
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"shared")
        report = _preview(service)
        # The ordinary partial Rename may copy the image when both songs are one album.
        assert report["copy_recovery"]["files"] == (3 if resident_album == "Two" else 2)
        run = service.invoke(EXECUTE, {"confirmation_id": report["confirmation_id"]})
        assert run["status"] == "completed", run
        assert run["result"]["completed_albums"] == 2
        assert resident.exists() and cover.read_bytes() == b"shared"
        assert len(list(library.root.rglob("cover.jpg"))) == (2 if resident_album == "Two" else 1)


def test_a_playlist_hold_also_stops_the_shared_cover_departure(tmp_path: Path) -> None:
    with named_library(tmp_path, naming_template=_TEMPLATE) as library:
        service = library.service
        first = library.song("Incoming/a.mp3", title="A", album="One")
        last = library.song("Incoming/b.mp3", title="B", album="Two")
        other = library.song("Other/c.mp3", title="C", album="Other")
        cover = first.with_name("cover.jpg")
        cover.write_bytes(b"shared")
        playlist = library.root / "Set.m3u"
        playlist.write_bytes(b"Incoming/a.mp3\nOther/c.mp3\n")
        # 0.9.8: a playlist that names several albums holds none of them. One Rename changes
        # at most 64 playlists, so the 65 that name "One" hold it.
        for number in range(64):
            (library.root / f"A {number:02d}.m3u").write_bytes(b"Incoming/a.mp3\n")
        report = _preview(service)
        assert report["albums"]["held"] == 2 and report["albums"]["move"] == 1
        rows = service.invoke(ITEMS, {"preview_id": report["preview_id"]})["items"]
        reasons = {Path(row["source"]): row["reason"] for row in rows}
        assert "More than 64 playlists" in reasons[first]
        assert "shared picture" in reasons[last]
        run = service.invoke(EXECUTE, {"confirmation_id": report["confirmation_id"]})
        assert run["result"]["renamed_count"] == 1
        assert first.exists() and last.exists() and not other.exists()
        assert cover.read_bytes() == b"shared"
        assert playlist.read_bytes() == b"Incoming/a.mp3\nThe Alders/Other/C.mp3\n"
