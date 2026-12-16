"""A Library database shaped like a large production database, at a chosen scale (0.8.8).

The measured library (13.8 GB): 190,660 tracks, 175,651 fingerprints, 667,363 file
transaction events, 398,288 artwork transaction events, 97,578 duplicate recovery events, 14,852
workflow activity events, 549,502 provider lookup jobs, 716,596 provider lookup attempts and
481,774 provider cache entries (``PRODUCTION``). ``build_library(path, scale=...)`` writes those
row counts times ``scale`` with the shapes that made Analytics slow there:

* inventory rows carry their 3 KB fingerprint text before the pipeline, review and integrity
  columns, so a full scan of the table reads about 3.5 KB per track;
* journal rows carry 1 to 2 KB payloads before ``occurred_at``;
* provider cache rows carry a 4 KB answer before ``expires_at`` (production's answers are larger:
  the cache is most of its 13.8 GB);
* events and attempts are appended in time order over 14 months, denser lately.

The journals are unchecked copies (their checks and guards validate real writes; the figures read
only the columns and indexes), with every index of the real tables. Writes go straight to SQLite;
nothing here reads or writes a media file.
"""

from __future__ import annotations

import json
import random
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine

from beatneat.application.library_statistics import LibraryStatisticsService
from beatneat.db.engine import create_database, create_session_factory

PRODUCTION: Final[dict[str, int]] = {
    "tracks": 190_660,
    "fingerprints": 175_651,
    "file_events": 667_363,
    "artwork_events": 398_288,
    "rename_events": 12_000,
    "recovery_events": 97_578,
    "workflow_events": 14_852,
    "lookup_jobs": 549_502,
    "lookup_attempts": 716_596,
    "cache_entries": 481_774,
    "reviewer_decisions": 93_770,
}
HISTORY_DAYS: Final = 425
FINGERPRINT_TEXT: Final = 3_000
FILE_PAYLOAD: Final = 1_800
ARTWORK_PAYLOAD: Final = 1_000
CACHE_PAYLOAD: Final = 4_000
GENRES: Final = 400
_CHUNK: Final = 20_000
_JOURNALS: Final = (
    "file_transaction_events",
    "artwork_transaction_events",
    "filename_rename_events",
    "duplicate_recovery_events",
)
_PROVIDERS: Final = (
    ("musicbrainz", 0.5),
    ("acoustid", 0.25),
    ("discogs", 0.1),
    ("coverartarchive", 0.1),
    ("itunes", 0.03),
    ("deezer", 0.02),
)
_JOB_STATUSES: Final = (
    ("succeeded", 0.6),
    ("no_match", 0.25),
    ("failed_terminal", 0.05),
    ("failed_retryable", 0.02),
    ("blocked", 0.01),
    ("queued", 0.04),
    ("superseded", 0.03),
)
_ATTEMPT_STATUSES: Final = (
    ("succeeded", 0.62),
    ("no_match", 0.27),
    ("failed_retryable", 0.07),
    ("failed_terminal", 0.03),
    ("blocked", 0.01),
)
_HTTP_FAILURES: Final = (429, 503, 500, 404, None)


def counts(scale: float) -> dict[str, int]:
    return {name: max(1, round(value * scale)) for name, value in PRODUCTION.items()}


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def _times(count: int, clock: datetime, generator: random.Random) -> list[str]:
    """``count`` ascending times over the last HISTORY_DAYS, denser lately."""

    start = clock - timedelta(days=HISTORY_DAYS)
    span = (clock - start).total_seconds() - 3_600
    return [
        _stamp(start + timedelta(seconds=span * ((index + generator.random()) / count) ** 0.7))
        for index in range(count)
    ]


def _pick(generator: random.Random, choices: Sequence[tuple[Any, float]]) -> Any:
    return generator.choices([value for value, _w in choices], [w for _v, w in choices])[0]


def _chunks(rows: Iterator[tuple[Any, ...]]) -> Iterator[list[tuple[Any, ...]]]:
    chunk: list[tuple[Any, ...]] = []
    for row in rows:
        chunk.append(row)
        if len(chunk) >= _CHUNK:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def _insert(connection: Any, statement: str, rows: Iterator[tuple[Any, ...]]) -> None:
    for chunk in _chunks(rows):
        connection.executemany(statement, chunk)
        connection.commit()


def _unchecked_journals(connection: Any) -> None:
    """Each journal as a copy without its checks and guards, with the same columns and indexes."""

    for journal in _JOURNALS:
        columns = connection.execute(f"PRAGMA table_info({journal})").fetchall()
        indexes = [
            row[0]
            for row in connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS "
                "NOT NULL",
                (journal,),
            )
        ]
        definition = ", ".join(
            f"{name} INTEGER PRIMARY KEY" if name == "sequence" else f"{name} {kind}"
            for _cid, name, kind, *_rest in columns
        )
        connection.execute(f"DROP TABLE {journal}")
        connection.execute(f"CREATE TABLE {journal} ({definition})")
        for index in indexes:
            connection.execute(index)
    connection.commit()


def _roots(base: Path) -> tuple[Path, Path]:
    return base / "Music", base / "Music2"


def _tracks(
    connection: Any, base: Path, amount: dict[str, int], clock: datetime, gen: random.Random
) -> list[int]:
    roots = _roots(base)
    for root in roots:
        connection.execute(
            "INSERT INTO scan_roots (path, normalized_path, recursive, available) VALUES "
            "(?, ?, 1, 1)",
            (str(root), _normalized(root)),
        )
    tracks = amount["tracks"]
    fingerprints = min(amount["fingerprints"], tracks)
    fingerprint_text = ["".join(gen.choices("ABCDEFGHabcdefgh0123-_", k=FINGERPRINT_TEXT))]
    fingerprint_text += [text[1:] + text[0] for text in fingerprint_text * 15]
    genres = [f"Genre {index}" for index in range(GENRES // 2)]
    genres += [name.lower() for name in genres]
    discovered = _times(tracks, clock, gen)
    _insert(
        connection,
        "INSERT INTO fingerprints (id, algorithm, algorithm_version, duration_ms, "
        "fingerprint_payload, fingerprint_digest, generated_at) VALUES (?, ?, '2', 180000, "
        "'AQAA', ?, ?)",
        (
            (
                index + 1,
                "unavailable" if index % 97 == 0 else "chromaprint",
                f"{index:064x}",
                discovered[0],
            )
            for index in range(fingerprints)
        ),
    )
    albums = max(1, tracks // 12)
    artists = max(1, tracks // 30)

    def rows() -> Iterator[tuple[Any, ...]]:
        for index in range(tracks):
            album = index % albums
            artist = album % artists
            root = roots[0] if index % 10 else roots[1]
            suffix = _pick(gen, (("mp3", 0.82), ("flac", 0.1), ("m4a", 0.07), ("wma", 0.01)))
            name = f"{index % 20 + 1:02d} Title {index}.{suffix}"
            if index % 500 == 0:
                name = "." + name
            path = root / f"Artist {artist:05d}" / f"Album {album:05d}" / name
            ready = index % 25 != 0
            # 3 % of the fingerprinted tracks share a fingerprint with the track before them.
            fingerprint_id = (
                None if not ready else (index % fingerprints) + 1 - (1 if index % 33 == 1 else 0)
            )
            lossless = suffix == "flac"
            checked = index % 5 < 3
            yield (
                str(path),
                _normalized(path),
                name,
                gen.randint(2_000_000, 60_000_000),
                1,
                "unavailable" if index % 100 == 7 else "ok",
                discovered[index],
                discovered[index],
                f"Title {index}",
                f"Artist {artist:05d}" if index % 97 else None,
                "Various Artists" if album % 25 == 0 else None,
                f"Album {album:05d}" if index % 89 else None,
                index % 20 + 1 if index % 41 else None,
                20 if index % 7 else None,
                1,
                genres[album % len(genres)] if index % 14 else None,
                1950 + album % 76 if index % 12 else None,
                1 if index % 10 < 7 else 0,
                30.0 + gen.random() * 870.0 if index % 51 else None,
                900_000 if lossless else gen.choice((128_000, 192_000, 256_000, 320_000)),
                gen.choice((44_100, 44_100, 48_000, 96_000)),
                2 if index % 40 else 1,
                "ready" if ready else "not_started",
                fingerprint_text[index % len(fingerprint_text)] if ready else None,
                180.0 if ready else None,
                discovered[index] if ready else None,
                _pick(
                    gen,
                    (
                        ("identified", 0.7),
                        ("unresolved", 0.15),
                        ("ambiguous", 0.05),
                        ("failed", 0.02),
                        ("not_started", 0.08),
                    ),
                ),
                ("required", "approved", "not_ready", "applied")[index % 4],
                "succeeded" if ready else "not_started",
                fingerprint_id,
                _pick(
                    gen,
                    (("certain", 0.55), ("likely", 0.2), ("review", 0.1), ("unmatched", 0.15)),
                ),
                discovered[index],
                ("pass" if index % 20 else "attention") if checked else "not_checked",
                '{"findings": 0}' if checked else None,
                json.dumps([{"kind": "ok", "detail": "x" * 120}]) if checked else None,
            )

    _insert(
        connection,
        "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
        "modified_time_ns, status, discovered_at, inspected_at, title, artist, album_artist, "
        "album, track_number, track_total, disc_number, genre, year, artwork_count, "
        "duration_seconds, bitrate, sample_rate, channels, metadata_state, fingerprint_state, "
        "fingerprint, fingerprint_duration_seconds, fingerprinted_at, identification_state, "
        "review_state, provider_lookup_state, current_fingerprint_id, recording_confidence_band, "
        "pipeline_updated_at, audio_integrity_state, audio_integrity_summary, "
        "audio_integrity_findings) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "?, ?, ?, ?, ?, 'read', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows(),
    )
    return [row[0] for row in connection.execute("SELECT id FROM inventory_records ORDER BY id")]


def _normalized(path: Path) -> str:
    import os

    return os.path.normcase(os.path.abspath(str(path)))


def _decisions(
    connection: Any, record_ids: list[int], amount: dict[str, int], clock: datetime
) -> None:
    decided = _stamp(clock - timedelta(days=30))
    cover = json.dumps({"cover": {"image_url": "https://x/c.jpg", "sha256": "a" * 64}})
    keep = json.dumps({"keep": {"reason": "fine"}})
    total = amount["reviewer_decisions"]
    _insert(
        connection,
        "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, document, note, path, "
        "source_size_bytes, source_modified_time_ns, decided_at) VALUES (?, ?, ?, ?, 'decided', "
        "'x', 1, 1, ?)",
        (
            (
                str(uuid.UUID(int=index + 1)),
                record_ids[index * 7 % len(record_ids)],
                "cover" if index % 5 == 0 else "keep",
                cover if index % 5 == 0 else keep,
                decided,
            )
            for index in range(total)
        ),
    )


def _file_events(
    connection: Any, amount: dict[str, int], clock: datetime, gen: random.Random
) -> None:
    payload = json.dumps({"manifest_document": json.dumps({"x": "y" * FILE_PAYLOAD})})
    total = amount["file_events"]
    times = _times(total, clock, gen)

    def rows() -> Iterator[tuple[Any, ...]]:
        written = 0
        operation = 0
        applies: list[str] = []
        while written < total:
            operation += 1
            operation_id = f"{operation:032x}"
            undo = operation % 33 == 0 and applies
            kind = "file_undo" if undo else "file_apply"
            parent = applies[-1] if undo else None
            moved = operation % 5 < 3
            steps = ["INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"]
            if moved:
                steps += ["TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"]
            steps += ["FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"]
            steps.append("COMMITTED" if operation % 40 else "ROLLED_BACK")
            if not undo:
                applies.append(operation_id)
            for event_index, event_type in enumerate(steps, start=1):
                if written >= total:
                    return
                yield (
                    operation_id,
                    event_index,
                    parent,
                    kind,
                    event_type,
                    payload,
                    times[written],
                )
                written += 1

    _insert(
        connection,
        "INSERT INTO file_transaction_events (operation_id, event_index, parent_operation_id, "
        "transaction_kind, event_type, payload_document, occurred_at) VALUES (?, ?, ?, ?, ?, ?, "
        "?)",
        rows(),
    )


def _artwork_events(
    connection: Any, amount: dict[str, int], clock: datetime, gen: random.Random
) -> None:
    payload = json.dumps({"schema_version": 1, "x": "z" * ARTWORK_PAYLOAD})
    total = amount["artwork_events"]
    times = _times(total, clock, gen)
    steps = (
        "INTENT_RECORDED",
        "PREPARED",
        "PROMOTION_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
        "PROJECTION_UPDATED",
        "COMMITTED",
    )

    def rows() -> Iterator[tuple[Any, ...]]:
        written = 0
        operation = 0
        while written < total:
            operation += 1
            undo = operation % 50 == 0
            for event_index, event_type in enumerate(steps, start=1):
                if written >= total:
                    return
                yield (
                    f"{operation:032x}",
                    event_index,
                    f"{operation - 1:032x}" if undo else None,
                    "artwork_undo" if undo else "artwork_apply",
                    event_type,
                    payload,
                    times[written],
                )
                written += 1

    _insert(
        connection,
        "INSERT INTO artwork_transaction_events (operation_id, event_index, parent_operation_id, "
        "transaction_kind, event_type, payload_document, occurred_at) VALUES (?, ?, ?, ?, ?, ?, "
        "?)",
        rows(),
    )


def _rename_events(
    connection: Any, amount: dict[str, int], clock: datetime, gen: random.Random
) -> None:
    payload = json.dumps({"plan_id": "a" * 64, "plan_document": json.dumps({"p": "q" * 300})})
    total = amount["rename_events"]
    times = _times(total, clock, gen)

    def rows() -> Iterator[tuple[Any, ...]]:
        written = 0
        operation = 0
        while written < total:
            operation += 1
            undo = operation % 20 == 0
            member = "MEMBER_RESTORED" if undo else "MEMBER_COMMITTED"
            steps = ["INTENT_RECORDED", member, member, member, "COMMITTED"]
            for event_index, event_type in enumerate(steps, start=1):
                if written >= total:
                    return
                yield (
                    f"{operation:032x}",
                    event_index,
                    f"{operation - 1:032x}" if undo else None,
                    "filename_undo" if undo else "filename_apply",
                    event_type,
                    payload,
                    times[written],
                )
                written += 1

    _insert(
        connection,
        "INSERT INTO filename_rename_events (operation_id, event_index, parent_operation_id, "
        "transaction_kind, event_type, payload_document, occurred_at) VALUES (?, ?, ?, ?, ?, ?, "
        "?)",
        rows(),
    )


def _recovery_events(
    connection: Any, amount: dict[str, int], clock: datetime, gen: random.Random
) -> None:
    total = amount["recovery_events"]
    times = _times(total, clock, gen)

    def rows() -> Iterator[tuple[Any, ...]]:
        for index in range(total):
            operation = index // 2
            kind = (
                "duplicate_restore"
                if operation % 20 == 0
                else ("library_delete" if operation % 20 == 1 else "duplicate_remove")
            )
            payload = json.dumps(
                {
                    "source_path": f"M:\\Music\\Artist {operation:05d}\\Track {operation}.mp3",
                    "message": "Moved to the Recycle Bin.",
                    "details": {
                        "size_bytes": 4_000_000 + operation,
                        "batch_operation_id": f"{operation // 100:032x}",
                        "note": "n" * 300,
                    },
                }
            )
            yield (
                f"{operation:032x}",
                index % 2 + 1,
                kind,
                "STARTED" if index % 2 == 0 else "COMPLETED",
                payload,
                times[index],
            )

    _insert(
        connection,
        "INSERT INTO duplicate_recovery_events (operation_id, event_index, transaction_kind, "
        "event_type, payload_document, occurred_at) VALUES (?, ?, ?, ?, ?, ?)",
        rows(),
    )


def _workflow_events(
    connection: Any, amount: dict[str, int], clock: datetime, gen: random.Random
) -> None:
    total = amount["workflow_events"]
    times = _times(total, clock, gen)
    kinds = ("metadata_apply", "bulk_apply", "artwork_embed", "research", "plex_sync")

    def rows() -> Iterator[tuple[Any, ...]]:
        for index in range(total):
            operation = index // 2
            yield (
                f"{operation:032x}",
                index % 2,
                kinds[operation % len(kinds)],
                "STARTED" if index % 2 == 0 else ("COMPLETED" if operation % 9 else "FAILED"),
                "M:\\Music",
                "Done.",
                times[index],
            )

    _insert(
        connection,
        "INSERT INTO workflow_activity_events (operation_id, event_index, operation_kind, "
        "event_type, source_path, message, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        rows(),
    )


def _providers(
    connection: Any, amount: dict[str, int], clock: datetime, gen: random.Random
) -> None:
    jobs = amount["lookup_jobs"]
    attempts = amount["lookup_attempts"]
    entries = amount["cache_entries"]
    fingerprints = amount["fingerprints"]
    job_times = _times(jobs, clock, gen)
    summary = json.dumps({"query": "q" * 160})

    def job_rows() -> Iterator[tuple[Any, ...]]:
        for index in range(jobs):
            status = _pick(gen, _JOB_STATUSES)
            failed = status.startswith("failed") or status == "blocked"
            yield (
                str(uuid.UUID(int=index + 1)),
                index % fingerprints + 1,
                _pick(gen, _PROVIDERS),
                ("recording", "release", "fingerprint", "artwork")[index % 4],
                f"{index:064x}",
                summary,
                status,
                1,
                None,
                503 if failed else 200,
                "Service unavailable" if failed else None,
                job_times[index],
                job_times[index],
            )

    _insert(
        connection,
        "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
        "lookup_key, request_summary, status, attempt_count, next_attempt_at, last_http_status, "
        "last_error, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        job_rows(),
    )
    attempt_times = _times(attempts, clock, gen)

    def attempt_rows() -> Iterator[tuple[Any, ...]]:
        for index in range(attempts):
            status = _pick(gen, _ATTEMPT_STATUSES)
            failed = status.startswith("failed") or status == "blocked"
            http = gen.choice(_HTTP_FAILURES) if failed else 200
            yield (
                str(uuid.UUID(int=(1 << 64) + index)),
                str(uuid.UUID(int=(1 << 65) + index // 3)),
                str(uuid.UUID(int=index % jobs + 1)),
                status,
                http,
                f"HTTP {http}: the provider did not answer." if failed else None,
                attempt_times[index],
                attempt_times[index],
            )

    _insert(
        connection,
        "INSERT INTO provider_lookup_attempts (id, identification_run_id, "
        "provider_lookup_job_id, status, http_status, error, created_at, completed_at) VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?)",
        attempt_rows(),
    )
    answer = json.dumps({"answer": "a" * CACHE_PAYLOAD})
    cache_times = _times(entries, clock, gen)

    def cache_rows() -> Iterator[tuple[Any, ...]]:
        for index in range(entries):
            retrieved = datetime.strptime(cache_times[index], "%Y-%m-%d %H:%M:%S.%f")
            choice = index % 10
            expires = (
                None
                if choice == 0
                else _stamp((retrieved + timedelta(days=180)).replace(tzinfo=UTC))
            )
            yield (
                _pick(gen, _PROVIDERS),
                f"https://provider.example/ws/2/recording/{uuid.UUID(int=index + 7)}?inc=all",
                answer,
                cache_times[index],
                expires,
            )

    _insert(
        connection,
        "INSERT INTO provider_cache_entries (provider, cache_key, payload, retrieved_at, "
        "expires_at) VALUES (?, ?, ?, ?, ?)",
        cache_rows(),
    )


def _snapshots(engine: Engine, clock: datetime, days: int) -> None:
    """One snapshot taken now, and copies of it for each of the ``days`` days before."""

    factory = create_session_factory(engine)
    taken = LibraryStatisticsService(factory, clock=lambda: clock).take("daily")
    raw = engine.raw_connection()
    try:
        for back in range(1, days + 1):
            moment = clock - timedelta(days=back)
            raw.execute(
                "INSERT INTO library_statistics_snapshots (taken_at, local_date, "
                "utc_offset_minutes, trigger_kind, schema_version, track_count, album_count, "
                "artist_count, total_bytes, total_duration_seconds, compute_milliseconds, "
                "payload_document) SELECT ?, ?, utc_offset_minutes, trigger_kind, schema_version, "
                "track_count - ?, album_count, artist_count, total_bytes, total_duration_seconds, "
                "compute_milliseconds, payload_document FROM library_statistics_snapshots WHERE "
                "id = ?",
                (
                    moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00"),
                    moment.astimezone().date().isoformat(),
                    back * 25,
                    taken.row.id,
                ),
            )
        raw.commit()
    finally:
        raw.close()


def build_library(
    path: Path,
    *,
    scale: float,
    clock: datetime,
    snapshot_days: int = 14,
    seed: int = 88,
) -> Engine:
    """A new database at ``path`` with ``PRODUCTION`` times ``scale`` rows (see the module)."""

    generator = random.Random(seed)
    amount = counts(scale)
    engine = create_database(path)
    raw = engine.raw_connection()
    try:
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute("PRAGMA synchronous=OFF")
        _unchecked_journals(raw)
        record_ids = _tracks(raw, path.parent, amount, clock, generator)
        _decisions(raw, record_ids, amount, clock)
        _file_events(raw, amount, clock, generator)
        _artwork_events(raw, amount, clock, generator)
        _rename_events(raw, amount, clock, generator)
        _recovery_events(raw, amount, clock, generator)
        _workflow_events(raw, amount, clock, generator)
        _providers(raw, amount, clock, generator)
        raw.execute("ANALYZE")
        raw.commit()
    finally:
        raw.close()
    _snapshots(engine, clock, snapshot_days)
    return engine


def library_roots(base: Path) -> tuple[Path, Path]:
    """The two roots ``build_library`` writes under (beside the database)."""

    return _roots(base)


__all__ = ["PRODUCTION", "build_library", "counts", "library_roots"]
