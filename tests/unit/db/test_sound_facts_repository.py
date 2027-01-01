"""What the library knows of its songs' sound is read at once, and only of the file as it is."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select, text

from beatneat.db.audio_quality_repository import AudioQualityStore, ProfileEntry
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.sound_facts_repository import known_songs
from beatneat.domain.audio_quality import (
    ANALYSIS_VERSION,
    DecodedFacts,
    HeaderFacts,
    QualityProfile,
)
from beatneat.domain.sound_sample import KnownSong


def test_the_facts_of_the_songs_that_were_chosen(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "library.sqlite3"))
    names = ("Grey Harbour.flac", "Static Garden.mp3", "Changed.mp3", "Gone.mp3", "Other.mp3")
    paths = [tmp_path / "Music" / name for name in names]
    with factory() as session:
        for path in paths:
            InventoryRepository(session).upsert_discovered_file(
                path=path,
                size_bytes=1000,
                modified_time_ns=5,
                status="missing" if path.name == "Gone.mp3" else "ok",
            )
        for row in session.scalars(select(InventoryRecordModel)):
            row.title, row.artist, row.album = Path(row.path).stem, "Juno Marsh", "Tides"
            row.duration_seconds, row.bitrate = 201.5, 192_000
        session.commit()
    profile = QualityProfile(
        HeaderFacts(codec="flac", lossless=True, bitrate_kbps=870.0),
        DecodedFacts(
            loudness_lufs=-19.25,
            loudness_range_lu=11.0,
            peak_dbfs=-0.4,
            cutoff_hz=16_100.0,
            clipped_runs=3,
            longest_gap_seconds=4.0,
            stereo_side_db=-12.0,
        ),
        "analysed",
    )
    AudioQualityStore(factory).put_many(
        [
            ProfileEntry(str(paths[0]), 1000, 5, profile),
            # Measured before the file was changed.
            ProfileEntry(str(paths[2]), 999, 4, profile),
        ]
    )
    with factory() as session:
        session.execute(
            text(
                "INSERT INTO lossy_origin_results (normalized_path, size_bytes, "
                "modified_time_ns, analysis_version, sensitivity, verdict, confidence, "
                "cutoff_hz, evidence, profile_document) SELECT normalized_path, "
                "1000, 5, :version, 'balanced', 'probably_lossy_origin', 'high', 16100, '[]', "
                "'{}' FROM inventory_records WHERE path = :path"
            ),
            {"version": ANALYSIS_VERSION, "path": str(paths[0])},
        )
        session.commit()

        chosen = known_songs(session, paths[:4])
        everything = known_songs(session)

    facts = {song.path.name: song for song in chosen}
    assert set(facts) == {"Grey Harbour.flac", "Static Garden.mp3", "Changed.mp3"}
    assert facts["Grey Harbour.flac"] == KnownSong(
        paths[0],
        "Grey Harbour",
        "Juno Marsh",
        "Tides",
        201.5,
        "flac",
        True,
        870.0,
        True,
        -19.25,
        11.0,
        -0.4,
        16_100.0,
        3,
        None,
        -12.0,
    )
    plain = facts["Static Garden.mp3"]
    assert (plain.bitrate_kbps, plain.loudness_lufs, plain.lossless) == (192.0, None, None)
    assert facts["Changed.mp3"].loudness_lufs is None
    assert len(everything) == 4
