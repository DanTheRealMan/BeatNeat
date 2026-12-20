"""Synthetic albums for the Albums view's tests (no media files unless a test writes them)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from beatneat.db.engine import SessionFactory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot


@dataclass(frozen=True)
class SeedTrack:
    album: str | None
    album_artist: str | None
    title: str
    artist: str = "Band"
    artwork: int = 1
    genre: str | None = None
    year: int | None = 2001
    disc: int | None = None
    track: int | None = None
    review_state: str = "not_ready"
    identification_state: str = "not_started"
    extras: dict[str, object] = field(default_factory=dict)


# The albums the view's tests share: no cover, some missing, covered, a one-track album, a live
# show by genre, a date-and-venue title and a two-disc album.
SAMPLE_TRACKS: tuple[SeedTrack, ...] = (
    SeedTrack("Glasshouse", "Juniper Vale", "Intro", artwork=0, track=1, year=2019),
    SeedTrack("Glasshouse", "Juniper Vale", "Ember", artwork=0, track=2, year=2019),
    SeedTrack("Hymns for Low Water", "Saltmarsh Choir", "One", artwork=1, track=1, year=2009),
    SeedTrack("Hymns for Low Water", "Saltmarsh Choir", "Two", artwork=0, track=2, year=2009),
    SeedTrack("Northern Line", "Harbor Lights", "North", artwork=1, track=1, year=2017),
    SeedTrack("Northern Line", "Harbor Lights", "South", artwork=1, track=2, year=2017),
    SeedTrack("Radio Heart", "Mara Okafor", "Radio Heart", artwork=1, year=2011),
    SeedTrack(
        "Live at the Orpheum",
        "Neon Atlas",
        "City of Sparks",
        artwork=0,
        genre="Live Performance",
        track=1,
        year=1988,
    ),
    SeedTrack(
        "Live at the Orpheum",
        "Neon Atlas",
        "Afterglow",
        artwork=0,
        genre="Live Performance",
        track=2,
        year=1988,
    ),
    SeedTrack("Cornell, 1977-05-08", "Neon Atlas", "Scarlet", artwork=1, genre="Rock"),
    SeedTrack("Box", "The Copper Foxes", "Disc one", artwork=1, disc=1, track=1),
    SeedTrack(
        "Box", "The Copper Foxes", "Disc two", artwork=1, disc=2, track=1, review_state="required"
    ),
    SeedTrack(None, None, "Loose track", artwork=0),
)


def seed_tracks(
    session_factory: SessionFactory,
    root: Path,
    tracks: Sequence[SeedTrack] = SAMPLE_TRACKS,
    *,
    files: Sequence[Path] | None = None,
) -> list[Path]:
    """Inventory rows under ``root`` (a saved library folder) with these tags."""

    paths = (
        list(files)
        if files is not None
        else [root / f"{index:03d} - {track.title}.mp3" for index, track in enumerate(tracks)]
    )
    with session_factory() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
        inventory = InventoryRepository(session)
        for index, path in enumerate(paths):
            inventory.upsert_discovered_file(
                path=path, size_bytes=1000 + index, modified_time_ns=index + 1, status="ok"
            )
        session.commit()
        for track, path in zip(tracks, paths, strict=True):
            record = session.scalar(
                select(InventoryRecordModel).where(InventoryRecordModel.path == str(path))
            )
            assert record is not None
            record.album = track.album
            record.album_artist = track.album_artist
            record.artist = track.artist
            record.title = track.title
            record.artwork_count = track.artwork
            record.genre = track.genre
            record.year = track.year
            record.disc_number = track.disc
            record.track_number = track.track
            record.review_state = track.review_state
            record.identification_state = track.identification_state
            for name, value in track.extras.items():
                setattr(record, name, value)
        session.commit()
    return paths


__all__ = ["SAMPLE_TRACKS", "SeedTrack", "seed_tracks"]
