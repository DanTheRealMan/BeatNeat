"""0.8.61: a synthetic library with known values in every bucket the Analytics charts draw.

``qc_library`` writes inventory rows directly (the figures read only stored facts) under three
roots, one of them nested inside another's folder (``Music`` and ``Music/Live/Boots``, as
libraries that add show folders as their own roots: ``Music/Live`` is then a bar of ``Music``
holding only its other tracks), plus a second root. Every bucket of every Library chart holds
a known number of tracks, the boundaries included:

* years: 1900 and 1909 (the 1900s), 1910, the 1950s written seven ways (1950, 1955, 1959, a
  date only "1957-06-01", a year tag of 0 beside the date "1953", a two-digit "57" beside the
  date "1958-01-01", and a month-first date "8/6/1956"), 1999, 2000, 2009, 2010; unknown: no
  year at all, a lone "57", 1700, a future year and a date without a year ("Summer");
* genres: Rock in three spellings, Jazz, Pop, the junk genre, none, and tracks with several
  genres: Rock and Jazz, Rock and the junk genre, an empty entry and Pop, Rock twice in two
  spellings;
* formats (mp3, flac, m4a, ogg, ape, wav, opus, aiff and a file without an extension), bit-rate
  band edges (127, 128, 191, 192, 255, 256, 319, 320, 499 and 500 kbps, none and 0), sample
  rates (common, other, none), channels (1, 2, 6, none), lengths on every band edge (59.9,
  60, 179.99, 180, 1199, 1200 s; none and 0), identification, fingerprint, audio check and
  confidence states, embedded covers with their cover facts, albums (complete, missing tracks,
  no track total, multi-disc, Various Artists) and artists with known first decades.

``EXPECTED_DECADES`` and the other ``EXPECTED_*`` names hold the counts the charts must show.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text
from tests.unit.application.library_analytics_support import normalized
from tests.unit.application.library_statistics_support import add_root

from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.db.engine import create_session_factory
from beatneat.domain.cover_facts import CoverFacts

_AT = "2026-11-01 12:00:00.000000"
_COLUMNS = (
    "path",
    "normalized_path",
    "filename",
    "size_bytes",
    "modified_time_ns",
    "status",
    "discovered_at",
    "inspected_at",
    "title",
    "artist",
    "album_artist",
    "album",
    "track_number",
    "track_total",
    "disc_number",
    "year",
    "date",
    "genre",
    "genres",
    "artwork_count",
    "duration_seconds",
    "bitrate",
    "sample_rate",
    "channels",
    "metadata_state",
    "fingerprint_state",
    "identification_state",
    "review_state",
    "audio_integrity_state",
    "recording_confidence_band",
)

# (year tag, date tag) of the dated tracks and the decade each counts under.
YEAR_CASES: tuple[tuple[int | None, str | None, str], ...] = (
    (1900, None, "1900"),
    (1909, None, "1900"),
    (1910, None, "1910"),
    (1950, None, "1950"),
    (1955, None, "1950"),
    (1959, None, "1950"),
    (None, "1957-06-01", "1950"),
    (0, "1953", "1950"),
    (57, "1958-01-01", "1950"),
    (None, "8/6/1956", "1950"),
    (1999, None, "1990"),
    (2000, None, "2000"),
    (2009, None, "2000"),
    (2010, None, "2010"),
    (None, None, "unknown"),
    (57, None, "unknown"),
    (1700, None, "unknown"),
    (2999, None, "unknown"),
    (None, "Summer", "unknown"),
)
EXPECTED_DECADES: dict[str, int] = {}
for _year, _date, _decade in YEAR_CASES:
    EXPECTED_DECADES[_decade] = EXPECTED_DECADES.get(_decade, 0) + 1

# (genre tag, genres JSON) per track and what the Genres tab counts it under.
GENRE_CASES: tuple[tuple[str | None, str | None, tuple[str, ...]], ...] = (
    ("Rock", None, ("rock",)),
    ("rock", None, ("rock",)),
    ("ROCK", None, ("rock",)),
    ("Jazz", None, ("jazz",)),
    ("Pop", None, ("pop",)),
    ("BadMusic", None, ()),
    (None, None, ()),
    ("", None, ()),
    ("Rock", '["Rock", "Jazz"]', ("rock", "jazz")),
    ("Rock", '["Rock", "BadMusic"]', ("rock",)),
    ("", '["", "Pop"]', ("pop",)),
    ("Rock", '["Rock", "rock"]', ("rock",)),
    ("BadMusic", '["BadMusic", ""]', ()),
)
EXPECTED_GENRES = {"rock": 6, "jazz": 2, "pop": 2}
EXPECTED_NO_GENRE = 4
EXPECTED_JUNK = 2

FORMATS = ("mp3", "flac", "m4a", "ogg", "ape", "wav", "opus", "aiff", "")
BITRATES = (
    None,
    0,
    127_000,
    128_000,
    191_000,
    192_000,
    255_000,
    256_000,
    319_000,
    320_000,
    499_000,
    500_000,
)
SAMPLE_RATES = (44_100, 48_000, 37_800, None, 96_000)
CHANNELS = (1, 2, 6, None)
LENGTHS = (None, 0.0, 59.9, 60.0, 179.99, 180.0, 1199.0, 1200.0, 245.0, 301.0)
IDENTIFICATION = ("identified", "unresolved", "not_started", "ambiguous")
FINGERPRINT = ("ready", "not_started", "failed")
INTEGRITY = ("pass", "attention", "fail", "not_checked")
CONFIDENCE = ("certain", "likely", "review", "unmatched")


def _picture(width: int, height: int) -> CoverFacts:
    return CoverFacts(
        status="picture",
        width=width,
        height=height,
        byte_count=1000,
        mime_type="image/jpeg",
        sha256=f"{width:032x}{height:032x}",
        fingerprint="0" * 16,
    )


COVER_FACTS = (_picture(250, 250), _picture(400, 400), _picture(1200, 1200), _picture(3000, 1600))


def _insert(engine: Engine, rows: Iterable[dict[str, Any]]) -> dict[str, int]:
    names = ", ".join(_COLUMNS)
    placeholders = ", ".join(f":{name}" for name in _COLUMNS)
    with engine.begin() as connection:
        connection.execute(
            text(f"INSERT INTO inventory_records ({names}) VALUES ({placeholders})"), list(rows)
        )
        return {
            str(path): int(record_id)
            for record_id, path in connection.execute(
                text("SELECT id, path FROM inventory_records")
            )
        }


def _row(path: Path, index: int, **values: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "path": str(path),
        "normalized_path": normalized(path),
        "filename": path.name,
        "size_bytes": 1_000_000 + index * 1_000,
        "modified_time_ns": 1,
        "status": "ok",
        "discovered_at": f"2026-{1 + index % 11:02d}-15 12:00:00.000000",
        "inspected_at": _AT,
        "title": f"Track {index}",
        "artist": None,
        "album_artist": None,
        "album": None,
        "track_number": None,
        "track_total": None,
        "disc_number": None,
        "year": None,
        "date": None,
        "genre": None,
        "genres": None,
        "artwork_count": 0,
        "duration_seconds": None,
        "bitrate": None,
        "sample_rate": None,
        "channels": None,
        "metadata_state": "read",
        "fingerprint_state": "not_started",
        "identification_state": "not_started",
        "review_state": "not_ready",
        "audio_integrity_state": "not_checked",
        "recording_confidence_band": "unmatched",
    }
    row.update(values)
    return row


def qc_library(engine: Engine, base: Path) -> tuple[Path, Path, Path]:
    """The QC library under ``base``: returns the roots (outer, nested inner, second)."""

    outer, inner, second = base / "Music", base / "Music" / "Live" / "Boots", base / "Second"
    for root in (outer, inner, second):
        add_root(engine, root)
    rows: list[dict[str, Any]] = []
    index = 0

    def place(folder: Path, name: str, **values: Any) -> None:
        nonlocal index
        rows.append(_row(folder / name, index, **values))
        index += 1

    # The dated tracks: one artist each decade-ish, so the first decades are known.
    for number, (year, date, _decade) in enumerate(YEAR_CASES):
        artist = f"Era {number // 3:02d}"
        place(
            outer / artist / "Dated",
            f"{number:02d} Dated.mp3",
            artist=artist,
            album="Dated",
            year=year,
            date=date,
            track_number=1 + number % 3,
            track_total=3,
            genre="Rock",
            duration_seconds=200.0,
            bitrate=192_000,
        )
    # The genres, each its own track.
    for number, (genre, genres, _counted) in enumerate(GENRE_CASES):
        place(
            second / "Genres" / "Mixed",
            f"{number:02d} Genre.flac",
            artist="Genre Artist",
            album="Mixed Genres",
            genre=genre,
            genres=genres,
            year=1985,
            track_number=number + 1,
            track_total=len(GENRE_CASES),
        )
    # The technical facts, spread over many tracks under the nested root and its parent.
    for number in range(48):
        folder = (
            inner / f"Show {number % 3}"
            if number % 2
            else outer / "Live" / "Cuts"
            if number % 4 == 0
            else outer / "Studio" / "Sessions"
        )
        suffix = FORMATS[number % len(FORMATS)]
        name = f"{number:02d} Take" + (f".{suffix}" if suffix else "")
        place(
            folder,
            name,
            artist=f"Player {number % 5}",
            album_artist="Various Artists" if number % 7 == 0 else None,
            album=None if number % 11 == 0 else f"Session {number % 4}",
            track_number=None if number % 13 == 0 else 1 + number % 6,
            track_total=None if number % 4 == 3 else 6,
            disc_number=1 + number % 2 if number % 4 == 1 else None,
            year=1960 + number,
            title=None if number % 17 == 0 else f"Take {number}",
            artwork_count=1 if number % 3 else 0,
            duration_seconds=LENGTHS[number % len(LENGTHS)],
            bitrate=BITRATES[number % len(BITRATES)],
            sample_rate=SAMPLE_RATES[number % len(SAMPLE_RATES)],
            channels=CHANNELS[number % len(CHANNELS)],
            identification_state=IDENTIFICATION[number % len(IDENTIFICATION)],
            fingerprint_state=FINGERPRINT[number % len(FINGERPRINT)],
            audio_integrity_state=INTEGRITY[number % len(INTEGRITY)],
            recording_confidence_band=CONFIDENCE[number % len(CONFIDENCE)],
            genre=("Jazz", "Pop", None)[number % 3],
        )
    # Files directly in the outer root and in the nested root.
    place(outer, "Loose One.mp3", artist="Loose", year=1991, duration_seconds=90.0)
    place(inner, "Loose Two.mp3", artist="Loose", year=1992, duration_seconds=95.0)
    # Not in the Library: hidden, unavailable, outside every root.
    place(outer / "Hidden", ".secret.mp3", artist="Hidden", year=1955)
    place(outer / "Gone", "gone.mp3", artist="Gone", status="unavailable", year=1955)
    place(base / "Outside", "outside.mp3", artist="Outside", year=1955)
    ids = _insert(engine, rows)
    # Cover facts for some of the embedded covers (the others are not read yet).
    covered = [row for row in rows if row["artwork_count"] and "Take" in row["path"]]
    entries = [
        FactEntry(ids[row["path"]], row["size_bytes"], row["modified_time_ns"], fact)
        for row, fact in zip(covered, COVER_FACTS, strict=False)
    ]
    CoverFactsStore(create_session_factory(engine)).put_many(entries)
    return outer, inner, second


__all__ = [
    "EXPECTED_DECADES",
    "EXPECTED_GENRES",
    "EXPECTED_JUNK",
    "EXPECTED_NO_GENRE",
    "GENRE_CASES",
    "YEAR_CASES",
    "qc_library",
]
