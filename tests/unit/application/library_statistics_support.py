"""Seeded Library databases for the library statistics tests (0.8.4, part C).

``seed_tracks`` writes inventory rows directly (the statistics read only the stored facts), so a
library of realistic size is built in a second; ``FIXTURE`` is a small library whose every metric
is known by hand.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from beatneat.domain.audit_currency import AUDIT_VERSION

_AT = "2026-11-01 12:00:00.000000"


@dataclass(frozen=True, slots=True)
class Track:
    relative: str
    artist: str | None = None
    album_artist: str | None = None
    album: str | None = None
    genre: str | None = None
    year: int | None = None
    date: str | None = None
    duration: float | None = None
    bitrate: int | None = None
    size: int = 1_000_000
    artwork: int = 0
    status: str = "ok"
    fingerprint_state: str = "not_started"
    identification_state: str = "not_started"
    review_state: str = "not_ready"
    integrity: str = "not_checked"
    fingerprint: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


def normalized(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def add_root(engine: Engine, root: Path, *, recursive: bool = True) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO scan_roots (path, normalized_path, recursive, available) "
                "VALUES (:path, :key, :recursive, 1)"
            ),
            {"path": str(root), "key": normalized(root), "recursive": recursive},
        )


def add_fingerprint(engine: Engine, digest: str, *, algorithm: str = "chromaprint") -> int:
    with engine.begin() as connection:
        return int(
            connection.execute(
                text(
                    "INSERT INTO fingerprints (algorithm, algorithm_version, duration_ms, "
                    "fingerprint_payload, fingerprint_digest, generated_at) VALUES "
                    "(:algorithm, '2', 180000, 'AQAA', :digest, :at) RETURNING id"
                ),
                {"algorithm": algorithm, "digest": digest, "at": _AT},
            ).scalar_one()
        )


def seed_tracks(
    engine: Engine,
    root: Path,
    tracks: Iterable[Track],
    *,
    fingerprints: Mapping[str, int] | None = None,
) -> dict[str, int]:
    """Insert the tracks under ``root``; returns their inventory ids by relative path."""

    rows = []
    for track in tracks:
        path = root / track.relative
        rows.append(
            {
                "path": str(path),
                "key": normalized(path),
                "filename": path.name,
                "size": track.size,
                "status": track.status,
                "at": _AT,
                "title": path.stem,
                "artist": track.artist,
                "album_artist": track.album_artist,
                "album": track.album,
                "genre": track.genre,
                "year": track.year,
                "date": track.date,
                "duration": track.duration,
                "bitrate": track.bitrate,
                "artwork": track.artwork,
                "metadata_state": "read",
                "fingerprint_state": track.fingerprint_state,
                "identification_state": track.identification_state,
                "review_state": track.review_state,
                "integrity": track.integrity,
                "integrity_version": None if track.integrity == "not_checked" else AUDIT_VERSION,
                "fingerprint_id": (fingerprints or {}).get(track.fingerprint or ""),
                **track.extra,
            }
        )
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, discovered_at, inspected_at, title, artist, "
                "album_artist, album, year, date, genre, artwork_count, duration_seconds, "
                "bitrate, metadata_state, fingerprint_state, identification_state, "
                "review_state, audio_integrity_state, audio_integrity_version, "
                "current_fingerprint_id) VALUES (:path, "
                ":key, :filename, :size, 1, :status, :at, :at, :title, :artist, :album_artist, "
                ":album, :year, :date, :genre, :artwork, :duration, :bitrate, :metadata_state, "
                ":fingerprint_state, :identification_state, :review_state, :integrity, "
                ":integrity_version, :fingerprint_id)"
            ),
            rows,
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


def add_cover_decision(
    engine: Engine,
    record_id: int,
    path: Path,
    *,
    keep_current: bool = False,
    event: str | None = None,
) -> str:
    """A reviewer's cover decision (optionally ended by ``event``: stale, superseded, revoked)."""

    decision_id = str(uuid.uuid4())
    cover = (
        '{"keep_current": true}'
        if keep_current
        else ('{"image_url": "https://coverartarchive.org/x.jpg", "sha256": "' + "a" * 64 + '"}')
    )
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, document, note, "
                "path, source_size_bytes, source_modified_time_ns, decided_at) VALUES (:id, "
                ":record, 'cover', :document, 'cover chosen', :path, 1, 1, :at)"
            ),
            {
                "id": decision_id,
                "record": record_id,
                "document": '{"cover": ' + cover + "}",
                "path": str(path),
                "at": _AT,
            },
        )
        if event is not None:
            connection.execute(
                text(
                    "INSERT INTO reviewer_decision_events (decision_id, event, reason, message, "
                    "details, occurred_at) VALUES (:id, :event, 'test', 'ended', '{}', :at)"
                ),
                {"id": decision_id, "event": event, "at": _AT},
            )
    return decision_id


# The journals the change counts read, as unchecked copies (their real checks and guards
# validate real writes; a statistics test only needs the columns and indexes).
_JOURNAL_COLUMNS = {
    # 0.8.x (part Z, migration 0091): the journals' compressed payload column.
    "file_transaction_events": (
        "parent_operation_id TEXT, transaction_kind TEXT NOT NULL, payload_compressed BLOB, "
        "manifest_decision_id TEXT"
    ),
    "artwork_transaction_events": (
        "parent_operation_id TEXT, transaction_kind TEXT NOT NULL, payload_compressed BLOB, "
        "before_size_bytes INTEGER, before_sha256 TEXT"
    ),
    "filename_rename_events": "parent_operation_id TEXT, transaction_kind TEXT NOT NULL",
    "duplicate_recovery_events": "transaction_kind TEXT NOT NULL",
}


def unchecked_journals(engine: Engine) -> None:
    with engine.begin() as connection:
        for table, columns in _JOURNAL_COLUMNS.items():
            connection.execute(text(f"DROP TABLE {table}"))
            connection.execute(
                text(
                    f"CREATE TABLE {table} (sequence INTEGER PRIMARY KEY, operation_id TEXT NOT "
                    f"NULL, event_index INTEGER NOT NULL, {columns}, event_type TEXT NOT NULL, "
                    "payload_document TEXT NOT NULL, occurred_at TEXT NOT NULL)"
                )
            )
            connection.execute(
                text(f"CREATE INDEX ix_{table}_operation ON {table} (operation_id, event_index)")
            )
        # The Undo reads name their indexes.
        for name, keys, where in (
            ("undo_parent", "parent_operation_id, sequence", "transaction_kind = 'file_undo'"),
            ("apply_decision_id", "manifest_decision_id", "transaction_kind = 'file_apply'"),
            ("operation_sequence", "operation_id, sequence", "manifest_decision_id IS NOT NULL"),
        ):
            connection.execute(
                text(
                    f"CREATE INDEX ix_file_event_{name} ON file_transaction_events ({keys}) "
                    f"WHERE {where}"
                )
            )


def add_event(
    engine: Engine,
    table: str,
    kind: str,
    event_type: str,
    operation: str,
    *,
    payload: str = "{}",
) -> None:
    with engine.begin() as connection:
        index = int(
            connection.execute(
                text(f"SELECT COUNT(*) FROM {table} WHERE operation_id = :operation"),
                {"operation": operation},
            ).scalar_one()
        )
        connection.execute(
            text(
                f"INSERT INTO {table} (operation_id, event_index, transaction_kind, event_type, "
                "payload_document, occurred_at) VALUES (:operation, :index, :kind, :event, "
                ":payload, :at)"
            ),
            {
                "operation": operation,
                "index": index + 1,
                "kind": kind,
                "event": event_type,
                "payload": payload,
                "at": _AT,
            },
        )


def add_scan_job(engine: Engine, finished_at: str, *, status: str = "completed") -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO scan_jobs (id, scope_snapshot, status, files_seen, files_completed, "
                "error_count, created_at, updated_at, started_at, finished_at) VALUES (:id, "
                "'{}', :status, 1, 1, 0, :at, :at, :at, :at)"
            ),
            {"id": str(uuid.uuid4()), "status": status, "at": finished_at},
        )


# The hand-checked library (see tests/unit/application/test_v0804c_library_statistics.py).
FIXTURE: Sequence[Track] = (
    Track(
        "A/01 First.mp3",
        artist="Artist A",
        album="Album One",
        genre="Rock",
        year=1975,
        duration=200.0,
        bitrate=320_000,
        size=8_000_000,
        artwork=1,
        fingerprint_state="ready",
        identification_state="identified",
        review_state="approved",
        integrity="pass",
        fingerprint="anchor",
    ),
    Track(
        "A/02 Second.mp3",
        artist=" artist a ",
        album=" album one",
        genre="rock",
        year=1975,
        duration=59.0,
        bitrate=128_000,
        size=2_000_000,
        fingerprint_state="ready",
        identification_state="unresolved",
        review_state="required",
        fingerprint="anchor",
    ),
    Track(
        "B/01 Hit.flac",
        artist="Band B",
        album_artist="Various Artists",
        album="Hits",
        genre="Pop",
        date="1988-05-01",
        duration=400.0,
        bitrate=900_000,
        size=30_000_000,
    ),
    Track(
        "B/02 Hit.flac",
        artist="Band C",
        album_artist="Various Artists",
        album="Hits",
        genre="Rock",
        year=1991,
        duration=610.0,
        size=31_000_000,
        fingerprint_state="ready",
        fingerprint="shared",
    ),
    Track(
        "B/03 Hit.flac",
        artist="Band C",
        album_artist="Various Artists",
        album="Hits",
        genre="Pop",
        year=2001,
        bitrate=1_000_000,
        size=32_000_000,
        fingerprint_state="ready",
        fingerprint="shared",
    ),
    Track(
        "C/Long Mix.M4A",
        duration=3_000.0,
        bitrate=64_000,
        size=5_000_000,
        status="no_tags",
        integrity="attention",
    ),
    # Not in the Library: hidden, gone, outside the root.
    Track("C/.hidden.mp3", artist="Hidden", album="Hidden", duration=100.0, size=7),
    Track("D/gone.mp3", artist="Gone", album="Gone", status="unavailable", size=9),
)


def seed_fixture(engine: Engine, base: Path) -> tuple[Path, dict[str, int]]:
    """The hand-checked library under ``base / "Library"`` and one track outside it."""

    root = base / "Library"
    add_root(engine, root)
    fingerprints = {
        "anchor": add_fingerprint(engine, "1" * 64, algorithm="unavailable"),
        "shared": add_fingerprint(engine, "2" * 64),
    }
    ids = seed_tracks(engine, root, FIXTURE, fingerprints=fingerprints)
    seed_tracks(engine, base / "Outside", (Track("x.mp3", artist="Outside", size=11),))
    add_cover_decision(engine, ids["C/Long Mix.M4A"], root / "C/Long Mix.M4A")
    add_cover_decision(engine, ids["A/02 Second.mp3"], root / "A/02 Second.mp3", keep_current=True)
    add_cover_decision(engine, ids["B/01 Hit.flac"], root / "B/01 Hit.flac", event="superseded")
    return root, ids


__all__ = [
    "FIXTURE",
    "Track",
    "add_cover_decision",
    "add_event",
    "add_fingerprint",
    "add_root",
    "add_scan_job",
    "normalized",
    "seed_fixture",
    "seed_tracks",
    "unchecked_journals",
]
