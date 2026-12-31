"""0.9.10: the songs of a scope by name, and the parts in which a comparison reads them."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from beatneat.db.engine import create_database
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.sync_tracks import ListedTracks, folder_tracks, in_parts, named_tracks
from beatneat.domain.scope import ScanRoot


def _tracks(*albums: tuple[str, str, int]) -> ListedTracks:
    return ListedTracks.of(
        (f"{artist}/{album}/{at}.mp3", f"Song {at}", artist, album, artist)
        for artist, album, count in albums
        for at in range(count)
    )


def test_a_part_ends_where_an_artist_or_an_album_ends() -> None:
    songs = _tracks(("Ember", "One", 6), ("ember", "One", 2), ("Fern", "One", 4), ("Gull", "A", 9))
    assert list(in_parts(songs, size=10)) == [range(8), range(8, 21)]

    # An artist with more songs than a part takes: between two albums.
    large = _tracks(("Ember", "One", 7), ("Ember", "Two", 7), ("Ember", "Three", 7))
    assert list(in_parts(large, size=10)) == [range(7), range(7, 14), range(14, 21)]

    # One album larger than a part stays in one piece; songs without any tag are cut.
    assert list(in_parts(_tracks(("Ember", "One", 25), ("Fern", "Two", 3)), size=10)) == [
        range(25),
        range(25, 28),
    ]
    assert [len(part) for part in in_parts(_tracks(("", "", 100)), size=10)] == [40, 40, 20]
    assert list(in_parts(songs, start=12, size=100)) == [range(12, 21)]
    assert list(in_parts(ListedTracks())) == []


def _library(tmp_path: Path) -> tuple[Session, dict[str, Path]]:
    engine = create_database(tmp_path / "library.sqlite3")
    session = Session(engine)
    folders = {name: tmp_path / name for name in ("Music", "More")}
    for folder in folders.values():
        RootRepository(session).upsert_root(ScanRoot(folder, recursive=True), available=True)
    songs = [
        ("Music/b/1.mp3", "Brook", "Mara Quill", "Paper Moons", None),
        ("Music/a/2.mp3", "Aster", "Dell Ives", "Paper Moons", "Mara Quill"),
        ("Music/c/3.mp3", None, None, None, None),
        ("More/4.mp3", "Cinder", "ash choir", "Zinc", None),
        ("Music/gone.mp3", "Gone", "Ash Choir", "Zinc", None),
    ]
    for at, (name, title, artist, album, owner) in enumerate(songs):
        path = tmp_path / name
        session.add(
            InventoryRecordModel(
                path=str(path),
                normalized_path=str(path).lower() if path.drive else str(path),
                filename=path.name,
                size_bytes=1,
                modified_time_ns=1,
                discovered_at=datetime(2026, 12, 1, tzinfo=UTC),
                status="missing" if "gone" in name else "scanned",
                title=title,
                artist=artist,
                album=album,
                album_artist=owner,
                id=at + 1,
            )
        )
    session.commit()
    return session, folders


def test_the_songs_of_folders_come_by_album_and_a_missing_file_is_none(tmp_path: Path) -> None:
    session, folders = _library(tmp_path)
    with session:
        counts: list[int] = []
        found = folder_tracks(session, list(folders.values()), progress=counts.append)
        # The guest's song stands in the album of its album artist.
        assert found.title == ["Cinder", "Aster", "Brook", ""]
        assert found.album_artist == ["ash choir", "Mara Quill", "Mara Quill", ""]
        assert counts == [4]
        assert found[1].artist == "Dell Ives"
        assert folder_tracks(session, [folders["More"]]).title == ["Cinder"]
        assert len(folder_tracks(session, [tmp_path / "Elsewhere"])) == 0


def test_chosen_songs_need_no_limit(tmp_path: Path) -> None:
    session, _folders = _library(tmp_path)
    with session:
        paths = [tmp_path / f"Nowhere/{at}.mp3" for at in range(120_000)]
        found = named_tracks(session, [*paths, tmp_path / "More/4.mp3", tmp_path / "Music/b/1.mp3"])
        assert found.title[:2] == ["Cinder", "Brook"]
        # Every file that was chosen is listed, one that no scan has found too.
        assert found.path[2:] == [str(path) for path in paths] and set(found.title[2:]) == {""}
