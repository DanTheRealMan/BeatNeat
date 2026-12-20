from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy import select
from tests.albums_fixtures import SeedTrack, seed_tracks

from beatneat.application.cover_originals import require_folder_originals
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel


def test_capped_cover_requires_the_exact_original_and_a_single_album(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    folder = tmp_path / "Album"
    folder.mkdir()
    first, second = folder / "A.mp3", folder / "B.mp3"
    paths = [first, second]
    for path in paths:
        path.write_bytes(b"synthetic audio")
    seed_tracks(
        factory,
        folder,
        [SeedTrack("Album", "Band", "One"), SeedTrack("Album", "Band", "Two")],
        files=paths,
    )
    with factory.begin() as session:
        for record in session.scalars(select(InventoryRecordModel)):
            facts = Path(record.path).stat()
            record.size_bytes, record.modified_time_ns = facts.st_size, facts.st_mtime_ns

    original = folder / "Folder.jpg"
    full_size = b"synthetic original"
    original.write_bytes(full_size)
    digest = hashlib.sha256(full_size).hexdigest()
    assert require_folder_originals(factory, paths, digest, len(full_size)) == (original,)

    original.write_bytes(b"different contents")
    with pytest.raises(ValueError, match="full-size original"):
        require_folder_originals(factory, paths, digest, len(full_size))

    original.write_bytes(full_size)
    with factory.begin() as session:
        record = session.scalars(
            select(InventoryRecordModel).where(InventoryRecordModel.path == str(second))
        ).one()
        record.album_artist = "Different band"
    with pytest.raises(ValueError, match="single album"):
        require_folder_originals(factory, paths, digest, len(full_size))
