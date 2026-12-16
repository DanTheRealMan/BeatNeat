"""0.8.4 (part C): a library statistics snapshot of an 18,000-track library in well under 2 s.

The snapshot is SQL aggregates over the Library (``application/library_statistics``): a dozen
grouped scans of the inventory, the reviewer cover decisions, the fingerprints, the Library's
pipeline partition and the journals' sequence interval since the previous snapshot. The seeded
library has the production shape: 18,000 tracks in 1,500 albums by 1,200 artists under two
roots, 300 genre spellings, 1950-2025, mostly MP3 with FLAC and AAC, 2,000 cover decisions, 400
duplicate fingerprint groups, and 6,000 committed file Applies (2 KB payloads) of which the last
1,500 follow the previous snapshot. Measured here on Windows: about 0.2 s; the bound leaves room
for a loaded machine.
"""

from __future__ import annotations

import json
import random
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from tests.unit.application.library_statistics_support import (
    Track,
    add_fingerprint,
    add_root,
    seed_tracks,
)

from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory

pytestmark = pytest.mark.performance

TRACKS = 18_000
ALBUMS = 1_500
ARTISTS = 1_200
GENRES = 300
COVER_DECISIONS = 2_000
DUPLICATE_GROUPS = 400
FILE_EVENTS = 6_000
EVENTS_SINCE_PREVIOUS = 1_500
BOUND_SECONDS = 2.0
CLOCK = datetime(2026, 11, 8, 12, 0, tzinfo=UTC)


def _library(engine: Engine, base: Path) -> None:
    generator = random.Random(84)
    roots = (base / "Music", base / "Music2")
    for root in roots:
        add_root(engine, root)
    shared = {f"dup{index}": add_fingerprint(engine, f"{index:064x}") for index in range(400)}
    genres = [f"Genre {index}" for index in range(GENRES // 2)]
    genres += [name.lower() for name in genres]
    formats = (("mp3", 0.8), ("flac", 0.12), ("m4a", 0.08))
    tracks: list[list[Track]] = [[], []]
    for index in range(TRACKS):
        album = index % ALBUMS
        artist = album % ARTISTS
        suffix = generator.choices([name for name, _w in formats], [w for _n, w in formats])[0]
        lossless = suffix == "flac"
        duplicate = f"dup{index % DUPLICATE_GROUPS}" if index < DUPLICATE_GROUPS * 2 else None
        tracks[index % 2].append(
            Track(
                f"Artist {artist:04d}/Album {album:04d}/{index:05d} Title {index}.{suffix}",
                artist=f"Artist {artist:04d}" if index % 97 else None,
                album_artist="Various Artists" if album % 20 == 0 else None,
                album=f"Album {album:04d}" if index % 89 else None,
                genre=genres[album % len(genres)] if index % 13 else None,
                year=1950 + album % 76 if index % 11 else None,
                duration=30.0 + generator.random() * 870.0 if index % 51 else None,
                bitrate=(900_000 if lossless else generator.choice((128_000, 192_000, 320_000))),
                size=generator.randint(2_000_000, 60_000_000),
                artwork=1 if index % 5 < 3 else 0,
                fingerprint_state="ready" if index % 10 < 7 else "not_started",
                identification_state="identified" if index % 2 == 0 else "unresolved",
                review_state=("required", "approved", "not_ready")[index % 3],
                fingerprint=duplicate,
            )
        )
    ids: dict[str, int] = {}
    for root, chunk in zip(roots, tracks, strict=True):
        ids.update(seed_tracks(engine, root, chunk, fingerprints=shared))
    record_ids = sorted(ids.values())
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, document, note, "
                "path, source_size_bytes, source_modified_time_ns, decided_at) VALUES (:id, "
                ":record, 'cover', :document, 'cover chosen', 'x', 1, 1, "
                "'2026-11-01 12:00:00.000000')"
            ),
            [
                {
                    "id": str(uuid.UUID(int=index + 1)),
                    "record": record_ids[index * 7 % len(record_ids)],
                    "document": json.dumps(
                        {"cover": {"image_url": f"https://x/{index}.jpg", "sha256": "a" * 64}}
                    ),
                }
                for index in range(COVER_DECISIONS)
            ],
        )
        # The journal's checks and guards validate real Applies; this database only needs the
        # journal's columns and indexes (an unchecked copy of the table).
        connection.execute(text("DROP TABLE file_transaction_events"))
        connection.execute(
            text(
                "CREATE TABLE file_transaction_events (sequence INTEGER PRIMARY KEY, "
                "operation_id TEXT NOT NULL, event_index INTEGER NOT NULL, parent_operation_id "
                "TEXT, transaction_kind TEXT NOT NULL, payload_compressed BLOB, event_type TEXT "
                "NOT NULL, payload_document TEXT NOT NULL, occurred_at TEXT NOT NULL)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX ix_file_event_operation_sequence ON file_transaction_events "
                "(operation_id, event_index)"
            )
        )
        connection.execute(
            text(
                "CREATE INDEX ix_file_event_type_sequence ON file_transaction_events "
                "(event_type, sequence)"
            )
        )
        payload = json.dumps({"manifest_document": json.dumps({"x": "y" * 2_000})})
        connection.execute(
            text(
                "INSERT INTO file_transaction_events (operation_id, event_index, "
                "transaction_kind, event_type, payload_document, occurred_at) VALUES "
                "(:operation, 1, 'file_apply', 'COMMITTED', :payload, "
                "'2026-11-01 12:00:00.000000')"
            ),
            [{"operation": f"{index:032x}", "payload": payload} for index in range(FILE_EVENTS)],
        )


def test_a_snapshot_of_eighteen_thousand_tracks_takes_well_under_two_seconds(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    _library(engine, tmp_path)
    service = LibraryStatisticsService(create_session_factory(engine), clock=lambda: CLOCK)
    first = service.take("daily")
    assert first.row.track_count == TRACKS
    # The previous snapshot's mark sits EVENTS_SINCE_PREVIOUS Applies back.
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE library_statistics_snapshots SET payload_document = json_set("
                "payload_document, '$.marks.file_transaction_events', :mark) WHERE id = :id"
            ),
            {"mark": FILE_EVENTS - EVENTS_SINCE_PREVIOUS, "id": first.row.id},
        )

    started = time.perf_counter()
    taken = service.take("after_apply")
    elapsed = time.perf_counter() - started

    row = taken.row
    payload = row.payload or {}
    metrics = payload["metrics"]
    assert row.track_count == TRACKS == metrics["tracks"]
    assert row.album_count == metrics["albums"] > ALBUMS // 2
    assert sum(metrics["formats"]["counts"].values()) == TRACKS
    assert sum(metrics["bitrate_bands"].values()) == TRACKS
    assert sum(metrics["lengths"].values()) == TRACKS
    assert metrics["duplicates"]["groups"] == DUPLICATE_GROUPS
    assert metrics["covers"]["reviewed"] == COVER_DECISIONS
    assert len(metrics["genres"]["tracks"]) == 50
    assert payload["changes"]["tags"] == EVENTS_SINCE_PREVIOUS
    document = json.dumps(payload, separators=(",", ":"))
    print(
        f"snapshot of {TRACKS} tracks: {elapsed:.3f} s "
        f"(compute {row.compute_milliseconds} ms), payload {len(document)} bytes"
    )
    assert elapsed < BOUND_SECONDS
    assert row.compute_milliseconds < BOUND_SECONDS * 1000
