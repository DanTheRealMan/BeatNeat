"""Whole-library reads must ignore songs left over from a previous folder."""

from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import select, text

from beatneat.application.playlist_index import _inventory_folder_count
from beatneat.application.replacement_copies import replacement_candidates
from beatneat.application.sound_copies import SoundCopies
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.sound_facts_repository import known_songs


def test_only_the_saved_folder_counts(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    root = tmp_path / "Music"
    inside, outside = root / "Song.flac", tmp_path / "Former" / "Song.flac"
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                "VALUES (:path, :key, 1, 1)"
            ),
            {"path": str(root), "key": normalize_path(root)},
        )
        InventoryRepository(session).upsert_discovered_file(
            path=inside, size_bytes=1000, modified_time_ns=5, status="ok"
        )
    folders = _inventory_folder_count(factory)
    with factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=outside, size_bytes=1000, modified_time_ns=5, status="ok"
        )
        for row in session.scalars(select(InventoryRecordModel)):
            row.title, row.artist, row.duration_seconds = "Song", "Example", 82.0

    with factory() as session:
        songs = [song.path.name for song in known_songs(session)]
        assert [song.path for song in known_songs(session, [outside])] == [outside]
    copies = SoundCopies(factory)
    copies._made["example"] = SimpleNamespace(size_bytes=1000)
    places = [path.parent.name for path, _ in copies._elsewhere[1000]]
    candidates = replacement_candidates(factory, [inside])[0]["candidates"]
    assert (
        len(candidates),
        len(songs),
        places,
        _inventory_folder_count(factory) == folders,
    ) == (0, 1, ["Music"], True)
