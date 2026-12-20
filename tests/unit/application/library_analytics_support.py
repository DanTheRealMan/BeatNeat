"""Seeded Library databases for the Analytics tests (0.8.6).

``seed_rows`` writes inventory rows directly with every column the Analytics figures read (the
figures read only stored facts), and ``varied_library`` builds a deterministic library of a few
hundred tracks that exercises every dimension: formats, bit and sample rates, channels, lengths,
years and decades (with unknown and out-of-range years), genres in several spellings and none,
artists, compilations, multi-disc albums with and without track totals, identification,
fingerprint, integrity and confidence states, covers and duplicate copies.
"""

from __future__ import annotations

import os
import random
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text
from tests.unit.application.library_statistics_support import add_fingerprint, add_root

from beatneat.domain.audit_currency import AUDIT_VERSION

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
    "disc_total",
    "year",
    "date",
    "genre",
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
    "audio_integrity_version",
    "recording_confidence_band",
    "current_fingerprint_id",
)


def normalized(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def seed_rows(engine: Engine, root: Path, rows: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """Insert rows (``relative`` and any column of ``_COLUMNS``) under ``root``; returns their
    ids by relative path."""

    prepared = []
    for row in rows:
        path = root / str(row["relative"])
        values: dict[str, Any] = {
            "path": str(path),
            "normalized_path": normalized(path),
            "filename": path.name,
            "size_bytes": 1_000_000,
            "modified_time_ns": 1,
            "status": "ok",
            "discovered_at": _AT,
            "inspected_at": _AT,
            "title": path.stem,
            "artist": None,
            "album_artist": None,
            "album": None,
            "track_number": None,
            "track_total": None,
            "disc_number": None,
            "disc_total": None,
            "year": None,
            "date": None,
            "genre": None,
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
            "current_fingerprint_id": None,
        }
        values.update({key: value for key, value in row.items() if key != "relative"})
        # 0.8.63: an audited state is today's audit (an older one reads as outdated).
        values.setdefault(
            "audio_integrity_version",
            None if values["audio_integrity_state"] == "not_checked" else AUDIT_VERSION,
        )
        prepared.append(values)
    names = ", ".join(_COLUMNS)
    placeholders = ", ".join(f":{name}" for name in _COLUMNS)
    with engine.begin() as connection:
        connection.execute(
            text(f"INSERT INTO inventory_records ({names}) VALUES ({placeholders})"), prepared
        )
        ids = {
            str(path): int(record_id)
            for record_id, path in connection.execute(
                text("SELECT id, path FROM inventory_records")
            )
        }
    return {
        str(Path(path).relative_to(root)).replace("\\", "/"): record_id
        for path, record_id in ids.items()
        if Path(path).is_relative_to(root)
    }


def varied_library(engine: Engine, base: Path, *, tracks: int = 480) -> tuple[Path, Path]:
    """A deterministic varied library under two roots; returns the roots."""

    generator = random.Random(810)
    roots = (base / "Music", base / "More Music")
    for root in roots:
        add_root(engine, root)
    shared = [add_fingerprint(engine, f"{index:064x}") for index in range(12)]
    anchor = add_fingerprint(engine, "f" * 64, algorithm="unavailable")
    genres = ["Rock", "rock", "Pop", "Jazz", "jazz ", "Électro", "électro", "Folk", None]
    formats = ["mp3", "mp3", "mp3", "flac", "m4a", "ogg", "ape"]
    rows: list[list[dict[str, Any]]] = [[], []]
    for index in range(tracks):
        album = index % 37
        artist = album % 23
        disc = 1 + (index % 2 if album % 5 == 0 else 0)
        suffix = generator.choice(formats)
        year: int | None = 1955 + (album * 3 + artist) % 70
        if index % 17 == 0:
            year = None
        elif index % 41 == 0:
            year = 1700  # out of range: unknown
        row: dict[str, Any] = {
            "relative": f"Artist {artist:02d}/Album {album:02d}/{index:04d} Track.{suffix}",
            "title": None if index % 29 == 0 else f"Track {index}",
            "artist": None if index % 31 == 0 else f"Artist {artist:02d}",
            "album_artist": "Various Artists" if album % 9 == 0 else None,
            "album": None if index % 43 == 0 else f"Album {album:02d}",
            "track_number": None if index % 19 == 0 else 1 + index % 12,
            "track_total": None if album % 7 == 0 else 12,
            "disc_number": disc,
            "year": year,
            "date": "1988-04-01" if year is None and index % 34 == 0 else None,
            "genre": genres[(album + index % 3) % len(genres)],
            "artwork_count": 1 if index % 4 else 0,
            "duration_seconds": None if index % 23 == 0 else 20.0 + generator.random() * 1500.0,
            "bitrate": (
                None
                if index % 27 == 0
                else 900_000
                if suffix in {"flac", "ape"}
                else generator.choice((96_000, 128_000, 192_000, 256_000, 320_000))
            ),
            "sample_rate": generator.choice((44_100, 44_100, 48_000, 96_000, 22_050, 37_800, None)),
            "channels": generator.choice((2, 2, 2, 1, 6, None)),
            "size_bytes": generator.randint(1_000_000, 40_000_000),
            "fingerprint_state": ("ready", "not_started", "failed")[index % 3],
            "identification_state": ("identified", "unresolved", "not_started", "ambiguous")[
                index % 4
            ],
            "audio_integrity_state": ("pass", "attention", "fail", "not_checked")[index % 4],
            "recording_confidence_band": ("certain", "likely", "review", "unmatched")[index % 4],
            "discovered_at": f"2026-{1 + index % 11:02d}-15 12:00:00.000000",
            "current_fingerprint_id": (
                shared[index % len(shared)] if index < 36 else anchor if index < 40 else None
            ),
        }
        rows[index % 2].append(row)
    for root, chunk in zip(roots, rows, strict=True):
        seed_rows(engine, root, chunk)
    # Not in the Library: hidden, unavailable, outside the roots.
    seed_rows(
        engine,
        roots[0],
        (
            {"relative": "Hidden/.secret.mp3", "artist": "Hidden", "genre": "Rock"},
            {"relative": "Gone/gone.mp3", "artist": "Gone", "status": "unavailable"},
        ),
    )
    seed_rows(engine, base / "Outside", ({"relative": "x.mp3", "artist": "Outside"},))
    return roots


__all__ = ["normalized", "seed_rows", "varied_library"]
