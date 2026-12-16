"""A small, exact Library for the Genres over time tests (no media files).

Seventeen tracks with multi-genre tags, unknown years, junk genres, a Various Artists
compilation, artist-name variants (AC/DC and ACDC, The Beatles and Beatles, a lower-case
spelling) and a track without an album.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.genre_history.cube import CUBES
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel, TrackMoodObservationModel
from beatneat.domain.genre_values import genres_document


@dataclass(frozen=True, slots=True)
class Track:
    artist: str
    album_artist: str | None
    album: str | None
    title: str
    year: int | None
    genres: Sequence[str]
    number: int = 1
    added: int = 2025
    bpm: float | None = None
    key: str | None = None
    artwork: int = 0
    mood: str | None = None


TRACKS: tuple[Track, ...] = (
    Track("Fleetwood Mac", None, "Rumours", "Dreams", 1977, ("Rock",), 2, bpm=120, artwork=1),
    Track("Fleetwood Mac", None, "Rumours", "Go Your Own Way", 1977, ("Rock", "Pop Rock"), 5),
    Track("Fleetwood Mac", None, "Tango in the Night", "Big Love", 1987, ("Pop",), 1, bpm=85),
    Track("Fleetwood Mac", None, "Tango in the Night", "Little Lies", 1987, ("Pop", "Rock"), 3),
    Track("fleetwood mac", None, "Tango in the Night", "Seven Wonders", 1987, ("Pop",), 2),
    Track("AC/DC", None, "Back in Black", "Hells Bells", 1980, ("Hard Rock",), 1, key="Am"),
    Track("ACDC", None, "Back in Black", "Shoot to Thrill", 1980, ("Hard Rock", "Heavy Metal"), 2),
    Track("Metallica", None, "Master of Puppets", "Battery", 1986, ("Thrash Metal",), 1),
    Track("Run-D.M.C.", None, "Raising Hell", "Walk This Way", 1986, ("Hip Hop", "Rock"), 4),
    Track(
        "Bing Crosby", "Various Artists", "Christmas Hits", "White Christmas", 1942, ("Christmas",)
    ),
    Track(
        "Wham!",
        "Various Artists",
        "Christmas Hits",
        "Last Christmas",
        1984,
        ("Christmas", "Pop"),
        2,
        mood="Upbeat",
    ),
    Track("Unknown Band", None, None, "Demo", None, ("BadMusic",), added=2026),
    Track("The Beatles", None, "Abbey Road", "Come Together", 1969, ("Rock",), 1),
    Track("Beatles", None, "Abbey Road", "Something", 1969, ("Pop Rock",), 2),
    Track("Miles Davis", None, "Kind of Blue", "So What", 1959, ("Jazz",), 1, mood="Calm"),
    Track("Yo-Yo Ma", None, "Bach", "Prelude", 1983, ("Classical",), 1, mood="Calm"),
    Track("Fleetwood Mac", None, None, "B-side", 1979, ("Blues Rock",)),
)


def build_library(
    tmp_path: Path, tracks: Sequence[Track] = TRACKS
) -> tuple[sessionmaker[Session], list[int]]:
    """A database holding ``tracks`` (no saved folders: every row is the Library's)."""

    CUBES.clear()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    return factory, add_tracks(factory, tmp_path / "Music", tracks)


def add_tracks(
    factory: sessionmaker[Session], folder: Path, tracks: Sequence[Track] = TRACKS
) -> list[int]:
    """Add ``tracks`` below ``folder`` (no files are written)."""

    CUBES.clear()
    ids: list[int] = []
    with factory.begin() as session:
        for index, track in enumerate(tracks):
            path = folder / f"{index:03d} {track.title}.mp3"
            record = InventoryRecordModel(
                path=str(path),
                normalized_path=normalize_path(path),
                filename=path.name,
                size_bytes=1_000 + index,
                modified_time_ns=10_000 + index,
                status="ok",
                discovered_at=datetime(track.added, 3, 1, tzinfo=UTC),
                title=track.title,
                artist=track.artist,
                album_artist=track.album_artist,
                album=track.album,
                track_number=track.number,
                year=track.year,
                genre=track.genres[0] if track.genres else None,
                genres=genres_document(tuple(track.genres)) if track.genres else None,
                playlist_bpm=track.bpm,
                playlist_musical_key=track.key,
                artwork_count=track.artwork,
            )
            session.add(record)
            session.flush()
            ids.append(record.id)
            if track.mood is not None:
                session.add(
                    TrackMoodObservationModel(
                        track_id=record.id,
                        size_bytes=record.size_bytes,
                        modified_time_ns=record.modified_time_ns,
                        sha256="0" * 64,
                        review_id="0" * 32,
                        profile="profile",
                        mood=track.mood,
                        mood_confidence=0.9,
                    )
                )
    return ids


def library_count(factory: sessionmaker[Session], marks: Sequence[object]) -> int:
    """How many tracks the Library lists for ``marks`` (its own count)."""

    from beatneat.application.genre_history.reads import selection

    return selection(factory, list(marks)).tracks  # type: ignore[arg-type]


__all__ = ["TRACKS", "Track", "add_tracks", "build_library", "library_count"]
