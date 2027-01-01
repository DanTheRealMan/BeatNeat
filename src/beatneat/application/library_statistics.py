"""Library statistics snapshots: periodic aggregate history of the Library (0.8.4, part C).

The Home charts and the Analytics workspace (0.8.6) show how the Library changes over
time. Most current-state figures can be computed live, but trends need history, so the process
that holds the database writer lease keeps a snapshot of the Library's aggregate statistics in
``library_statistics_snapshots`` (migration ``0082_library_statistics_snapshots``,
``db/library_statistics_repository``). Nothing here reads or writes a media file.

**What a snapshot holds** (``compute_metrics``, SQL aggregates over the current Library: the
inventory rows under the saved roots, not marked unavailable and not hidden, as the Library
lists them):

* scalar columns: tracks, albums (album artist and album title), artists, total size, total
  duration;
* the payload's ``metrics``: counts and bytes by file format, bit-rate bands, song lengths,
  identification (fingerprinted, identified, unidentified, every state), covers (embedded, a
  reviewer's cover decision, either), genres (tracks, and albums by their most common genre),
  tracks and artists by year and by decade, proposals (Review states and the Library's
  pipeline partition), duplicates outstanding (copies sharing one stored audio fingerprint,
  which the duplicates audit then proves), integrity verdicts, tag status and unsupported audio;
* ``changes``: what was applied since the previous snapshot, by kind (tag writes, moves and
  renames, covers, removals to the Recycle Bin or the recovery folder, restores, undos), counted
  from the append-only journals between that snapshot's ``marks`` (each journal's last sequence)
  and this one's; ``None`` for the first snapshot or after a database restore moved a journal
  back;
* ``totals``: the same kinds cumulated since the first snapshot, so the changes between any two
  snapshots kept by retention are the difference of their totals.

**When** (``LibraryStatisticsMonitor``, a daemon thread in each writer process: the automation
API and MCP servers and the desktop): the first time on each local day that the process holds
the writer lease and accepts writes (``daily``); after a completed scan (``after_scan``; the
scan's end wakes it); after applied changes, once the journals have been quiet for
``DEBOUNCE_SECONDS`` and no write runs, so a burst of applies yields one snapshot
(``after_apply``); and on request (``manual``, ``library.statistics.snapshots.take``). A
process that does not hold the lease, is recovering or draining takes none.

**Retention** (``retention_plan``; setting ``library_statistics_retention``), applied after each
snapshot: ``standard`` keeps every snapshot for 90 days, then the last one of each local day up
to two years, then the last one of each ISO week; ``compact`` 30 days, then daily up to a year,
then weekly; ``keep_all`` keeps every snapshot.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, Final, Literal

from sqlalchemy import (
    Float,
    Integer,
    String,
    and_,
    case,
    column,
    distinct,
    exists,
    func,
    literal,
    or_,
    select,
    table,
    text,
)
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.analytics_expressions import (
    album_key,
    artist_key,
    main_genre,
    owner_key,
    tags_read,
)
from beatneat.db.analytics_expressions import known_year as release_year_expression
from beatneat.db.audit_currency_sql import effective_state_expression
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.engine import SessionFactory
from beatneat.db.folded_text import text_key
from beatneat.db.inventory_scope import library_filter
from beatneat.db.library_statistics_repository import (
    TRIGGERS,
    LibraryStatisticsRepository,
    NewSnapshot,
    SnapshotRow,
)
from beatneat.db.models import FingerprintModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository, _inventory_filter_expression
from beatneat.db.settings_repository import junk_genres_in
from beatneat.domain.library import InventoryFilter

SCHEMA_VERSION: Final = 1
# A burst of applies is one snapshot: the journals must be quiet this long (and no write run).
DEBOUNCE_SECONDS: Final = 300.0
# How often the monitor looks (cheap: each journal's last sequence and today's snapshot).
POLL_SECONDS: Final = 60.0
# The first look waits this long after the process starts (startup work goes first).
START_DELAY_SECONDS: Final = 30.0
# The genre breakdowns keep the most common genres; the rest are counted as ``*_other``.
TOP_GENRES: Final = 50
# A track's year: db/analytics_expressions.known_year (1800 to next year, else unknown).

type Trigger = Literal["daily", "after_scan", "after_apply", "manual"]
type RetentionChoice = Literal["standard", "compact", "keep_all"]

CHANGE_KINDS: Final[tuple[str, ...]] = (
    "tags",
    "moves_renames",
    "covers",
    "removals",
    "restores",
    "undos",
)
# Journal -> the payload mark that names its last sequence.
_JOURNALS: Final[tuple[tuple[str, str], ...]] = (
    ("file_transaction_events", "file_transaction_events"),
    ("artwork_transaction_events", "artwork_transaction_events"),
    ("filename_rename_events", "filename_rename_events"),
    ("duplicate_recovery_events", "duplicate_recovery_events"),
)
_SCAN_MARK: Final = "last_completed_scan_at"
BITRATE_BANDS: Final[tuple[str, ...]] = (
    "under_128",
    "128_to_191",
    "192_to_255",
    "256_to_319",
    "320_to_499",
    "500_and_over",
    "unknown",
)
LENGTH_BANDS: Final[tuple[str, ...]] = (
    "under_1_min",
    "1_to_2_min",
    "2_to_3_min",
    "3_to_4_min",
    "4_to_5_min",
    "5_to_7_min",
    "7_to_10_min",
    "10_to_20_min",
    "20_min_and_over",
    "unknown",
)
# The scalar columns every listed snapshot carries.
SCALARS: Final[tuple[str, ...]] = (
    "track_count",
    "album_count",
    "artist_count",
    "total_bytes",
    "total_duration_seconds",
)
# The metric groups a snapshot's payload holds (``library.statistics.*`` select them by path).
METRIC_GROUPS: Final[tuple[str, ...]] = (
    "tracks",
    "albums",
    "artists",
    "album_artists",
    "total_bytes",
    "total_duration_seconds",
    "average_duration_seconds",
    "tracks_without_duration",
    "roots",
    "formats",
    "bitrate_bands",
    "lengths",
    "identification",
    "covers",
    "genres",
    "years",
    "decades",
    "proposals",
    "duplicates",
    "integrity",
    "tag_status",
    "unsupported_audio",
)


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    """Keep every snapshot ``keep_all_days``, then one a day up to ``daily_days``, then one a
    week (the last of each local day or ISO week)."""

    keep_all_days: int
    daily_days: int


RETENTION_POLICIES: Final[Mapping[str, RetentionPolicy | None]] = {
    "standard": RetentionPolicy(keep_all_days=90, daily_days=730),
    "compact": RetentionPolicy(keep_all_days=30, daily_days=365),
    "keep_all": None,
}


def retention_plan(
    rows: Sequence[tuple[int, datetime, str]], choice: str, *, now: datetime
) -> list[int]:
    """The ids retention deletes from ``rows`` (id, UTC time, local date), oldest first.

    Every snapshot newer than ``keep_all_days`` stays; older ones are grouped by local day (up
    to ``daily_days``) or by ISO week of their local date, and only the last of each group stays.
    """

    if choice not in RETENTION_POLICIES:
        raise ValueError(f"Unknown library statistics retention: {choice}")
    policy = RETENTION_POLICIES[choice]
    if policy is None:
        return []
    keep_all_after = now - timedelta(days=policy.keep_all_days)
    daily_after = now - timedelta(days=policy.daily_days)
    newest: dict[tuple[str, str], tuple[datetime, int]] = {}
    members: dict[tuple[str, str], list[int]] = {}
    for row_id, taken_at, local_date in rows:
        if taken_at >= keep_all_after:
            continue
        if taken_at >= daily_after:
            key = ("day", local_date)
        else:
            year, week, _weekday = date.fromisoformat(local_date).isocalendar()
            key = ("week", f"{year:04d}-W{week:02d}")
        members.setdefault(key, []).append(row_id)
        stamp = (taken_at, row_id)
        if key not in newest or stamp > newest[key]:
            newest[key] = stamp
    doomed = [row_id for key, ids in members.items() for row_id in ids if row_id != newest[key][1]]
    return sorted(doomed)


# ---- metrics ------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ComputedMetrics:
    """The scalar columns and the payload's ``metrics`` of one snapshot."""

    track_count: int
    album_count: int
    artist_count: int
    total_bytes: int
    total_duration_seconds: float
    metrics: dict[str, Any]


def _nonempty(column: Any) -> ColumnElement[Any]:
    """``trim(column)``, NULL when it is empty."""

    return func.nullif(func.trim(column), "")


def compute_metrics(session: Session, *, now: datetime) -> ComputedMetrics:
    """Every metric of a snapshot from SQL aggregates over the current Library (read-only)."""

    record = InventoryRecordModel
    inventory_filter = library_filter(session)
    where = _inventory_filter_expression(inventory_filter)
    # 0.8.61: Analytics' own year rule (the year tag, else the date's first or last four
    # digits), so the snapshots and the figures count the same tracks as dated.
    known_year = release_year_expression(record, now.year + 1)
    extension = case(
        (func.instr(record.filename, ".") == 0, literal("none")),
        else_=func.lower(
            func.substr(
                record.filename,
                func.length(func.rtrim(record.filename, func.replace(record.filename, ".", "")))
                + 1,
            )
        ),
    )
    rows = select(
        record.id.label("id"),
        record.size_bytes.label("size_bytes"),
        record.duration_seconds.label("duration_seconds"),
        record.bitrate.label("bitrate"),
        record.artwork_count.label("artwork_count"),
        record.current_fingerprint_id.label("fingerprint_id"),
        record.fingerprint_state.label("fingerprint_state"),
        record.identification_state.label("identification_state"),
        record.review_state.label("review_state"),
        # 0.8.63: outdated when today's audit does not stand behind the saved verdict.
        effective_state_expression(record).label("integrity_state"),
        record.status.label("tag_status"),
        tags_read(record).label("tags_read"),
        main_genre(record, junk_genres_in(session)).label("genre"),
        artist_key(record).label("artist_key"),
        owner_key(record).label("owner_key"),
        album_key(record).label("album_key"),
        known_year.label("year"),
        extension.label("extension"),
    ).where(where if where is not None else literal(True))
    library = _materialize(session, rows)
    try:
        return _metrics_of(session, library, inventory_filter=inventory_filter)
    finally:
        _drop_materialized(session)


# The Library's rows of one snapshot, with their grouping keys computed once (a temporary table
# of this connection: every grouped scan below reads it instead of filtering the inventory and
# folding its text again; created inside the snapshot's read transaction, never in the database
# file).
_ROWS_TABLE: Final = "library_statistics_rows"
_ROWS_COLUMNS: Final[tuple[tuple[str, Any], ...]] = (
    ("id", Integer),
    ("size_bytes", Integer),
    ("duration_seconds", Float),
    ("bitrate", Integer),
    ("artwork_count", Integer),
    ("fingerprint_id", Integer),
    ("fingerprint_state", String),
    ("identification_state", String),
    ("review_state", String),
    ("integrity_state", String),
    ("tag_status", String),
    ("tags_read", Integer),
    ("genre", String),
    ("artist_key", String),
    ("owner_key", String),
    ("album_key", String),
    ("year", Integer),
    ("extension", String),
)


def _materialize(session: Session, rows: Any) -> Any:
    connection = session.connection()
    # The words of an IN are bound one by one: this statement does not run through the ORM.
    compiled = rows.compile(dialect=connection.dialect, compile_kwargs={"render_postcompile": True})
    parameters = tuple(compiled.params[name] for name in compiled.positiontup or ())
    _drop_materialized(session)
    connection.exec_driver_sql(
        f"CREATE TEMP TABLE {_ROWS_TABLE} AS {compiled}",  # nosec B608 # fixed name, compiled select with bound values
        parameters,
    )
    return table(
        _ROWS_TABLE,
        *(column(name, kind) for name, kind in _ROWS_COLUMNS),
        schema="temp",
    )


def _drop_materialized(session: Session) -> None:
    session.connection().exec_driver_sql(f"DROP TABLE IF EXISTS temp.{_ROWS_TABLE}")


def _metrics_of(
    session: Session, library: Any, *, inventory_filter: InventoryFilter
) -> ComputedMetrics:
    """Every metric from the materialized Library rows (see ``compute_metrics``)."""

    c = library.c

    scalars = session.execute(
        select(
            func.count(),
            func.coalesce(func.sum(c.size_bytes), 0),
            func.coalesce(
                func.sum(case((c.duration_seconds > 0, c.duration_seconds), else_=0.0)), 0.0
            ),
            func.coalesce(
                func.sum(
                    case((or_(c.duration_seconds.is_(None), c.duration_seconds <= 0), 1), else_=0)
                ),
                0,
            ),
            func.count(distinct(c.artist_key)),
            func.count(distinct(c.album_key)),
            func.count(distinct(c.owner_key)),
            func.coalesce(func.sum(case((c.artwork_count > 0, 1), else_=0)), 0),
        ).select_from(library)
    ).one()
    tracks = int(scalars[0])
    total_bytes = int(scalars[1])
    total_duration = float(scalars[2])
    without_duration = int(scalars[3])
    artists = int(scalars[4])
    albums = int(scalars[5])
    album_artists = int(scalars[6])
    embedded = int(scalars[7])

    formats: dict[str, dict[str, Any]] = {"counts": {}, "bytes": {}, "duration_seconds": {}}
    for name, count, size, seconds in session.execute(
        select(
            c.extension,
            func.count(),
            func.coalesce(func.sum(c.size_bytes), 0),
            func.coalesce(
                func.sum(case((c.duration_seconds > 0, c.duration_seconds), else_=0.0)), 0.0
            ),
        )
        .select_from(library)
        .group_by(c.extension)
        .order_by(func.count().desc(), c.extension)
    ):
        key = str(name or "none")
        formats["counts"][key] = int(count)
        formats["bytes"][key] = int(size)
        formats["duration_seconds"][key] = round(float(seconds), 3)

    kbps = c.bitrate / 1000.0
    bitrate_band = case(
        (or_(c.bitrate.is_(None), c.bitrate <= 0), "unknown"),
        (kbps < 128, "under_128"),
        (kbps < 192, "128_to_191"),
        (kbps < 256, "192_to_255"),
        (kbps < 320, "256_to_319"),
        (kbps < 500, "320_to_499"),
        else_="500_and_over",
    )
    bitrate_bands = dict.fromkeys(BITRATE_BANDS, 0)
    for band, count in session.execute(
        select(bitrate_band, func.count()).select_from(library).group_by(bitrate_band)
    ):
        bitrate_bands[str(band)] = int(count)

    seconds = c.duration_seconds
    length_band = case(
        (or_(seconds.is_(None), seconds <= 0), "unknown"),
        (seconds < 60, "under_1_min"),
        (seconds < 120, "1_to_2_min"),
        (seconds < 180, "2_to_3_min"),
        (seconds < 240, "3_to_4_min"),
        (seconds < 300, "4_to_5_min"),
        (seconds < 420, "5_to_7_min"),
        (seconds < 600, "7_to_10_min"),
        (seconds < 1200, "10_to_20_min"),
        else_="20_min_and_over",
    )
    lengths = dict.fromkeys(LENGTH_BANDS, 0)
    for band, count in session.execute(
        select(length_band, func.count()).select_from(library).group_by(length_band)
    ):
        lengths[str(band)] = int(count)

    # One pass over the per-track states (a few hundred combinations at most).
    states: dict[str, dict[str, int]] = {
        "fingerprint": {},
        "identification": {},
        "review": {},
        "integrity": {},
        "tag_status": {},
    }
    for fingerprint, identification, review, integrity, tag_status, count in session.execute(
        select(
            c.fingerprint_state,
            c.identification_state,
            c.review_state,
            c.integrity_state,
            c.tag_status,
            func.count(),
        )
        .select_from(library)
        .group_by(
            c.fingerprint_state,
            c.identification_state,
            c.review_state,
            c.integrity_state,
            c.tag_status,
        )
    ):
        for group, value in (
            ("fingerprint", fingerprint),
            ("identification", identification),
            ("review", review),
            ("integrity", integrity),
            ("tag_status", tag_status),
        ):
            key = str(value or "unknown")
            states[group][key] = states[group].get(key, 0) + int(count)
    fingerprinted = states["fingerprint"].get("ready", 0)
    identified = states["identification"].get("identified", 0)

    covers = _covers(session, library, embedded=embedded, tracks=tracks)
    genres = _genres(session, library)
    years, decades = _years_and_decades(session, library)
    pipeline = InventoryRepository(session).pipeline_summary(inventory_filter=inventory_filter)
    duplicates = _duplicates(session, library)
    unsupported = _unsupported_audio(session)

    metrics: dict[str, Any] = {
        "tracks": tracks,
        "albums": albums,
        "artists": artists,
        "album_artists": album_artists,
        "total_bytes": total_bytes,
        "total_duration_seconds": round(total_duration, 3),
        "average_duration_seconds": (
            round(total_duration / (tracks - without_duration), 3)
            if tracks > without_duration
            else None
        ),
        "tracks_without_duration": without_duration,
        "roots": len(inventory_filter.scope_roots),
        "formats": formats,
        "bitrate_bands": bitrate_bands,
        "lengths": lengths,
        "identification": {
            "fingerprinted": fingerprinted,
            "identified": identified,
            "unidentified": tracks - identified,
            "fingerprint_states": _sorted(states["fingerprint"]),
            "identification_states": _sorted(states["identification"]),
        },
        "covers": covers,
        "genres": genres,
        "years": years,
        "decades": decades,
        "proposals": {
            "review_states": _sorted(states["review"]),
            "pipeline": {
                "applied": pipeline.applied,
                "approved": pipeline.approved,
                "review": pipeline.review,
                "attention": pipeline.attention,
                "preparing": pipeline.preparing,
                "no_changes": pipeline.no_changes,
            },
        },
        "duplicates": duplicates,
        "integrity": _sorted(states["integrity"]),
        "tag_status": _sorted(states["tag_status"]),
        "unsupported_audio": unsupported,
    }
    return ComputedMetrics(
        track_count=tracks,
        album_count=albums,
        artist_count=artists,
        total_bytes=total_bytes,
        total_duration_seconds=round(total_duration, 3),
        metrics=metrics,
    )


def _sorted(values: Mapping[str, int]) -> dict[str, int]:
    return {key: values[key] for key in sorted(values)}


def _covers(session: Session, library: Any, *, embedded: int, tracks: int) -> dict[str, int]:
    """Embedded covers, an active reviewer's cover decision (not "keep the current cover"),
    either, neither, and (0.9.10) the files nobody knows it of: their tags could not be read."""

    c = library.c
    decisions = table(
        "reviewer_decisions",
        column("id"),
        column("inventory_record_id"),
        column("kind"),
        column("document"),
    )
    events = table("reviewer_decision_events", column("decision_id"), column("event"))
    reviewed = exists().where(
        decisions.c.inventory_record_id == c.id,
        decisions.c.kind == "cover",
        func.coalesce(func.json_extract(decisions.c.document, "$.cover.keep_current"), 0) != 1,
        ~exists().where(
            events.c.decision_id == decisions.c.id,
            events.c.event.in_(("stale", "superseded", "revoked")),
        ),
    )
    covered = or_(c.artwork_count > 0, reviewed)
    row = session.execute(
        select(
            func.coalesce(func.sum(case((reviewed, 1), else_=0)), 0),
            func.coalesce(func.sum(case((covered, 1), else_=0)), 0),
            func.coalesce(func.sum(case((and_(~covered, c.tags_read == 0), 1), else_=0)), 0),
        ).select_from(library)
    ).one()
    with_cover, unread = int(row[1]), int(row[2])
    return {
        "embedded": embedded,
        "reviewed": int(row[0]),
        "with_cover": with_cover,
        "without_cover": tracks - with_cover - unread,
        "unread": unread,
    }


def _genres(session: Session, library: Any) -> dict[str, Any]:
    """Tracks by genre, and albums by their most common genre (a genre before none)."""

    c = library.c
    genre_key = text_key(c.genre)
    track_rows = session.execute(
        select(func.min(c.genre), func.count())
        .select_from(library)
        .where(c.genre.is_not(None))
        .group_by(genre_key)
        .order_by(func.count().desc(), func.min(c.genre))
    ).all()
    tracks_none, tracks_unread = session.execute(
        select(
            func.count().filter(c.tags_read == 1),
            func.count().filter(c.tags_read == 0),
        )
        .select_from(library)
        .where(c.genre.is_(None))
    ).one()
    per_album = (
        select(
            c.album_key.label("album_key"),
            func.min(c.genre).label("genre"),
            func.count().label("tracks"),
        )
        .select_from(library)
        .where(c.album_key.is_not(None))
        .group_by(c.album_key, genre_key)
        .subquery("per_album")
    )
    ranked = select(
        per_album.c.album_key,
        per_album.c.genre,
        func.row_number()
        .over(
            partition_by=per_album.c.album_key,
            order_by=(
                case((per_album.c.genre.is_(None), 1), else_=0),
                per_album.c.tracks.desc(),
                per_album.c.genre,
            ),
        )
        .label("rank"),
    ).subquery("ranked")
    album_rows = session.execute(
        select(func.min(ranked.c.genre), func.count())
        .where(ranked.c.rank == 1)
        .group_by(text_key(ranked.c.genre))
        .order_by(func.count().desc(), func.min(ranked.c.genre))
    ).all()
    albums_none = sum(int(count) for genre, count in album_rows if genre is None)
    album_genres = [(str(genre), int(count)) for genre, count in album_rows if genre is not None]
    track_genres = [(str(genre), int(count)) for genre, count in track_rows]
    return {
        "tracks": dict(track_genres[:TOP_GENRES]),
        "tracks_other": sum(count for _genre, count in track_genres[TOP_GENRES:]),
        "tracks_none": int(tracks_none),
        # 0.9.10: their tags could not be read, so nobody knows whether they have one.
        "tracks_unread": int(tracks_unread),
        "albums": dict(album_genres[:TOP_GENRES]),
        "albums_other": sum(count for _genre, count in album_genres[TOP_GENRES:]),
        "albums_none": albums_none,
        "distinct": len(track_genres),
    }


def _years_and_decades(session: Session, library: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    c = library.c
    years: dict[str, Any] = {"tracks": {}, "artists": {}}
    unknown = 0
    for year, count, artists in session.execute(
        select(c.year, func.count(), func.count(distinct(c.artist_key)))
        .select_from(library)
        .group_by(c.year)
        .order_by(c.year)
    ):
        if year is None:
            unknown = int(count)
            continue
        years["tracks"][str(int(year))] = int(count)
        years["artists"][str(int(year))] = int(artists)
    # Integer division of an integer year (SQLite), then the decade's first year.
    decade = c.year.op("/")(10).op("*")(10).label("decade")
    decades: dict[str, Any] = {"tracks": {}, "artists": {}, "albums": {}}
    for value, count, artists, albums in session.execute(
        select(
            decade,
            func.count(),
            func.count(distinct(c.artist_key)),
            func.count(distinct(c.album_key)),
        )
        .select_from(library)
        .where(c.year.is_not(None))
        .group_by(decade)
        .order_by(decade)
    ):
        key = str(int(value))
        decades["tracks"][key] = int(count)
        decades["artists"][key] = int(artists)
        decades["albums"][key] = int(albums)
    years["unknown_tracks"] = unknown
    decades["unknown_tracks"] = unknown
    return years, decades


def _duplicates(session: Session, library: Any) -> dict[str, Any]:
    """Copies sharing one stored audio fingerprint (an anchor row is no audio identity)."""

    c = library.c
    groups = (
        select(c.fingerprint_id, func.count().label("copies"))
        .select_from(library)
        .join(FingerprintModel, FingerprintModel.id == c.fingerprint_id)
        .where(FingerprintModel.algorithm.not_in(("unavailable", "manual")))
        .group_by(c.fingerprint_id)
        .having(func.count() > 1)
        .subquery("groups")
    )
    row = session.execute(
        select(func.count(), func.coalesce(func.sum(groups.c.copies - 1), 0)).select_from(groups)
    ).one()
    return {"basis": "same_fingerprint", "groups": int(row[0]), "extra_copies": int(row[1])}


def _table_exists(session: Session, name: str) -> bool:
    return (
        session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
            {"name": name},
        ).first()
        is not None
    )


def _unsupported_audio(session: Session) -> dict[str, Any]:
    """The audio files a scan listed that BeatNeat does not read (present ones)."""

    if not _table_exists(session, "unsupported_media_files"):
        return {"files": 0, "bytes": 0, "by_format": {}}
    by_format: dict[str, int] = {}
    files = size = 0
    for suffix, count, total in session.execute(
        text(
            "SELECT suffix, COUNT(*), COALESCE(SUM(size_bytes), 0) FROM unsupported_media_files "
            "WHERE status = 'present' GROUP BY suffix ORDER BY suffix"
        )
    ):
        key = str(suffix).lstrip(".") or "none"
        by_format[key] = by_format.get(key, 0) + int(count)
        files += int(count)
        size += int(total)
    return {"files": files, "bytes": size, "by_format": by_format}


# ---- changes since the previous snapshot -------------------------------------------------------
def read_marks(session: Session) -> dict[str, Any]:
    """Each journal's last sequence and the last completed scan's end (cheap index reads)."""

    marks: dict[str, Any] = {}
    for mark, journal in _JOURNALS:
        marks[mark] = (
            int(
                session.execute(
                    text(f"SELECT COALESCE(MAX(sequence), 0) FROM {journal}")  # nosec B608 # fixed table names
                ).scalar_one()
            )
            if _table_exists(session, journal)
            else 0
        )
    finished = session.execute(
        text("SELECT MAX(finished_at) FROM scan_jobs WHERE status = 'completed'")
    ).scalar_one()
    marks[_SCAN_MARK] = None if finished is None else str(finished)
    return marks


def marks_moved_back(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    """A journal's last sequence went back (a database restored from an older backup)."""

    return any(
        int(current.get(mark, 0) or 0) < int(previous.get(mark, 0) or 0)
        for mark, _table in _JOURNALS
    )


def journals_advanced(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    return any(
        int(current.get(mark, 0) or 0) != int(previous.get(mark, 0) or 0)
        for mark, _table in _JOURNALS
    )


def scan_completed_since(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    before = previous.get(_SCAN_MARK)
    after = current.get(_SCAN_MARK)
    return after is not None and (before is None or str(after) > str(before))


# The change counts: (kind, journal, statement over its sequence interval ``(:after, :through]``).
# Complete literal statements: nothing is interpolated.
_CHANGE_COUNTS: Final[tuple[tuple[str, str, str], ...]] = (
    (
        "tags",
        "file_transaction_events",
        "SELECT COUNT(*) FROM file_transaction_events event WHERE event.sequence > :after "
        "AND event.sequence <= :through AND event.transaction_kind = 'file_apply' "
        "AND event.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')",
    ),
    (
        "moves_renames",
        "file_transaction_events",
        "SELECT COUNT(*) FROM file_transaction_events event WHERE event.sequence > :after "
        "AND event.sequence <= :through AND event.transaction_kind = 'file_apply' "
        "AND event.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') AND EXISTS "
        "(SELECT 1 FROM file_transaction_events promoted "
        "WHERE promoted.operation_id = event.operation_id "
        "AND promoted.event_type = 'TARGET_PROMOTED')",
    ),
    (
        "covers",
        "file_transaction_events",
        "SELECT COUNT(*) FROM file_transaction_events event WHERE event.sequence > :after "  # nosec B608 # fixed column expression
        "AND event.sequence <= :through AND event.transaction_kind = 'file_apply' "
        "AND event.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED') AND "
        # 0.8.x (unreleased; part Z): a journal payload is text or compressed (0091).
        f"json_type(json_extract({journal_document_sql('event')}, '$.manifest_document'), "
        "'$.artwork') "
        "= 'object'",
    ),
    (
        "undos",
        "file_transaction_events",
        "SELECT COUNT(*) FROM file_transaction_events event WHERE event.sequence > :after "
        "AND event.sequence <= :through AND event.transaction_kind = 'file_undo' "
        "AND event.event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')",
    ),
    (
        "covers",
        "artwork_transaction_events",
        "SELECT COUNT(*) FROM artwork_transaction_events WHERE sequence > :after "
        "AND sequence <= :through AND transaction_kind = 'artwork_apply' "
        "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')",
    ),
    (
        "undos",
        "artwork_transaction_events",
        "SELECT COUNT(*) FROM artwork_transaction_events WHERE sequence > :after "
        "AND sequence <= :through AND transaction_kind = 'artwork_undo' "
        "AND event_type IN ('COMMITTED', 'RECOVERED_COMMITTED')",
    ),
    (
        "moves_renames",
        "filename_rename_events",
        "SELECT COUNT(*) FROM filename_rename_events member WHERE member.sequence > :after "
        "AND member.sequence <= :through AND member.transaction_kind = 'filename_apply' "
        "AND member.event_type = 'MEMBER_COMMITTED' AND EXISTS (SELECT 1 FROM "
        "filename_rename_events done WHERE done.operation_id = member.operation_id "
        "AND done.event_type = 'COMMITTED')",
    ),
    (
        "undos",
        "filename_rename_events",
        "SELECT COUNT(*) FROM filename_rename_events member WHERE member.sequence > :after "
        "AND member.sequence <= :through AND member.transaction_kind = 'filename_undo' "
        "AND member.event_type = 'MEMBER_RESTORED' AND EXISTS (SELECT 1 FROM "
        "filename_rename_events done WHERE done.operation_id = member.operation_id "
        "AND done.event_type = 'COMMITTED')",
    ),
    (
        "removals",
        "duplicate_recovery_events",
        "SELECT COUNT(*) FROM duplicate_recovery_events WHERE sequence > :after "
        "AND sequence <= :through AND event_type = 'COMPLETED' "
        "AND transaction_kind IN ('duplicate_remove', 'library_delete')",
    ),
    (
        "restores",
        "duplicate_recovery_events",
        "SELECT COUNT(*) FROM duplicate_recovery_events WHERE sequence > :after "
        "AND sequence <= :through AND event_type = 'COMPLETED' "
        "AND transaction_kind = 'duplicate_restore'",
    ),
)


def count_changes(
    session: Session, previous: Mapping[str, Any], current: Mapping[str, Any]
) -> dict[str, int]:
    """What the journals record between two marks, by kind (each journal's sequence interval).

    * ``tags``: committed file Applies (managed tags written, single or in a batch);
    * ``moves_renames``: those that moved or renamed the file (a ``TARGET_PROMOTED`` event), and
      the files of committed filename-only renames;
    * ``covers``: committed cover writes, and file Applies whose manifest embedded a cover;
    * ``removals``: files moved to the Recycle Bin or the managed recovery folder (duplicate
      removals and Library removals); ``restores``: restored ones;
    * ``undos``: committed Undos of file, cover and filename changes.
    """

    counts = dict.fromkeys(CHANGE_KINDS, 0)
    present: dict[str, bool] = {}
    for kind, journal, statement in _CHANGE_COUNTS:
        bounds = {
            "after": int(previous.get(journal, 0) or 0),
            "through": int(current.get(journal, 0) or 0),
        }
        if bounds["through"] <= bounds["after"]:
            continue
        if journal not in present:
            present[journal] = _table_exists(session, journal)
        if present[journal]:
            counts[kind] += int(session.execute(text(statement), bounds).scalar_one())
    return counts


# ---- times ---------------------------------------------------------------------------------------
def local_day(moment: datetime, zone: tzinfo | None = None) -> tuple[str, int]:
    """The local date (``YYYY-MM-DD``) and UTC offset in minutes of ``moment``."""

    local = moment.astimezone(zone) if zone is not None else moment.astimezone()
    offset = local.utcoffset() or timedelta(0)
    return local.date().isoformat(), int(offset.total_seconds() // 60)


def local_time(moment: datetime, zone: tzinfo | None = None) -> str:
    """``moment`` in the reading process's local time, as ISO 8601 with its offset."""

    local = moment.astimezone(zone) if zone is not None else moment.astimezone()
    return local.isoformat(timespec="seconds")


# ---- the service ---------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class TakenSnapshot:
    row: SnapshotRow
    thinned: int


@dataclass(frozen=True, slots=True)
class Observation:
    """What the monitor reads at each look (no payload is parsed but the latest's marks)."""

    today_taken: bool
    marks: dict[str, Any]
    latest_marks: dict[str, Any] | None


class LibraryStatisticsService:
    """Take, read and thin snapshots (thread-safe: one snapshot at a time per process)."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        retention: Callable[[], str] = lambda: "standard",
        clock: Callable[[], datetime] | None = None,
        zone: tzinfo | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._retention = retention
        self._clock = clock or (lambda: datetime.now(UTC))
        self.zone = zone
        self._lock = threading.Lock()

    def now(self) -> datetime:
        return self._clock()

    def session(self) -> Session:
        """A session of the service's database (the operations' reads)."""

        return self._session_factory()

    def available(self) -> bool:
        with self._session_factory() as session:
            return LibraryStatisticsRepository(session).available

    def take(self, trigger: str, *, now: datetime | None = None) -> TakenSnapshot:
        """Compute the Library's statistics now and store them as one snapshot, then thin.

        The figures, the marks and the previous snapshot are read in one read transaction; the
        row and the retention's deletions are written in one short write transaction afterwards
        (a read transaction cannot take the write lock once another writer has committed).
        """

        if trigger not in TRIGGERS:
            raise ValueError(f"Unknown snapshot trigger: {trigger}")
        with self._lock:
            moment = now or self._clock()
            started = time.perf_counter()
            with self._session_factory() as session:
                _begin_read(session)
                repository = LibraryStatisticsRepository(session)
                if not repository.available:
                    raise RuntimeError(
                        "This database has no library statistics table (migration 0082)."
                    )
                previous = repository.latest(payload=True)
                computed = compute_metrics(session, now=moment)
                marks = read_marks(session)
                previous_payload = None if previous is None else previous.payload or {}
                previous_marks = (previous_payload or {}).get("marks")
                changes: dict[str, Any] | None = None
                reset = False
                if previous is not None and isinstance(previous_marks, dict):
                    if marks_moved_back(previous_marks, marks):
                        reset = True
                    else:
                        changes = {
                            "since_snapshot_id": previous.id,
                            "since": previous.taken_at.isoformat(),
                            **count_changes(session, previous_marks, marks),
                        }
                session.rollback()
            previous_totals = (previous_payload or {}).get("totals")
            totals = {
                kind: int((previous_totals or {}).get(kind, 0) or 0)
                + int((changes or {}).get(kind, 0) or 0)
                for kind in CHANGE_KINDS
            }
            elapsed = max(0, round((time.perf_counter() - started) * 1000))
            local_date, offset = local_day(moment, self.zone)
            payload: dict[str, Any] = {
                "metrics": computed.metrics,
                "changes": changes,
                "totals": totals,
                "marks": marks,
                "previous_id": None if previous is None else previous.id,
                "marks_reset": reset,
            }
            snapshot = NewSnapshot(
                taken_at=moment,
                local_date=local_date,
                utc_offset_minutes=offset,
                trigger=trigger,
                schema_version=SCHEMA_VERSION,
                track_count=computed.track_count,
                album_count=computed.album_count,
                artist_count=computed.artist_count,
                total_bytes=computed.total_bytes,
                total_duration_seconds=computed.total_duration_seconds,
                compute_milliseconds=int(elapsed),
                payload=payload,
            )
            with self._session_factory() as session:
                repository = LibraryStatisticsRepository(session)
                snapshot_id = repository.insert(snapshot)
                doomed = retention_plan(repository.retention_rows(), self._retention(), now=moment)
                thinned = repository.delete(item for item in doomed if item != snapshot_id)
                session.commit()
                row = repository.get(snapshot_id, payload=True)
            if row is None:
                raise RuntimeError("The snapshot just written could not be read back.")
            return TakenSnapshot(row=row, thinned=thinned)

    def thin(self, *, now: datetime | None = None) -> int:
        """Apply the retention now (the snapshots it no longer keeps are deleted)."""

        with self._lock, self._session_factory() as session:
            repository = LibraryStatisticsRepository(session)
            doomed = retention_plan(
                repository.retention_rows(), self._retention(), now=now or self._clock()
            )
            thinned = repository.delete(doomed)
            session.commit()
            return thinned

    def observe(self, *, now: datetime | None = None) -> Observation | None:
        """Whether today's snapshot exists, the current marks and the latest snapshot's marks
        (``None`` without the table)."""

        moment = now or self._clock()
        today, _offset = local_day(moment, self.zone)
        with self._session_factory() as session:
            repository = LibraryStatisticsRepository(session)
            if not repository.available:
                return None
            marks = read_marks(session)
            latest_marks = None
            latest_id = session.execute(
                text(
                    "SELECT json_extract(payload_document, '$.marks') FROM "
                    "library_statistics_snapshots ORDER BY taken_at DESC, id DESC LIMIT 1"
                )
            ).first()
            if latest_id is not None and latest_id[0] is not None:
                with suppress(ValueError, TypeError):
                    parsed = json.loads(str(latest_id[0]))
                    latest_marks = parsed if isinstance(parsed, dict) else None
            return Observation(
                today_taken=repository.has_local_date(today),
                marks=marks,
                latest_marks=latest_marks,
            )


def _begin_read(session: Session) -> None:
    """Open one read transaction so every figure of a snapshot comes from one database state.

    The SQLite driver opens transactions only before writes; an explicit ``BEGIN`` (a deferred
    transaction: no lock until the first read, never a write lock) makes the reads consistent.
    """

    with suppress(Exception):
        session.connection().exec_driver_sql("BEGIN")


# ---- the monitor ---------------------------------------------------------------------------------
class LibraryStatisticsMonitor:
    """Take the ``daily``, ``after_scan`` and ``after_apply`` snapshots of a writer process.

    ``can_write`` says whether this process holds the writer lease and accepts writes now
    (recovered, not draining); ``busy`` whether a write is running (an ``after_apply`` snapshot
    waits for it). ``step`` is one look (tests call it with a fake clock); ``start`` runs it on a
    daemon thread every ``poll_seconds`` (sooner while a debounce is pending, and at once after
    ``notify``). A step never raises: a refused or failed snapshot is reported and retried at the
    next look.
    """

    def __init__(
        self,
        service: LibraryStatisticsService,
        *,
        can_write: Callable[[], bool],
        busy: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
        poll_seconds: float = POLL_SECONDS,
        debounce_seconds: float = DEBOUNCE_SECONDS,
        start_delay_seconds: float = START_DELAY_SECONDS,
        report: Callable[[str], None] | None = None,
        label: str = "library statistics",
    ) -> None:
        self.service = service
        self._can_write = can_write
        self._busy = busy
        self._clock = clock
        self.poll_seconds = max(0.01, float(poll_seconds))
        self.debounce_seconds = max(0.0, float(debounce_seconds))
        self.start_delay_seconds = max(0.0, float(start_delay_seconds))
        self._report = report or (lambda message: print(message, file=sys.stderr, flush=True))
        self._label = label
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._observed: dict[str, Any] | None = None
        self._quiet_since: float | None = None
        self.last_trigger: str | None = None
        self.last_taken_at: datetime | None = None
        self.last_error: str | None = None
        self.snapshots_taken = 0

    # ---- lifecycle --------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        thread = threading.Thread(
            target=self._loop, name="mp3-cleaner-library-statistics", daemon=True
        )
        self._thread = thread
        thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=max(0.0, timeout))
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def notify(self) -> None:
        """Look now (a scan or a write just ended)."""

        self._wake.set()

    def _loop(self) -> None:
        if self._stop.wait(self.start_delay_seconds):
            return
        while not self._stop.is_set():
            self.step()
            self._wake.wait(self._next_wait())
            self._wake.clear()

    def _next_wait(self) -> float:
        if self._quiet_since is None:
            return self.poll_seconds
        remaining = self.debounce_seconds - (self._clock() - self._quiet_since)
        if remaining <= 0:
            # Quiet long enough but a write runs: look again at the usual pace.
            return self.poll_seconds
        return max(0.5, min(self.poll_seconds, remaining + 0.05))

    # ---- one look ---------------------------------------------------------------------------
    def step(self) -> str | None:
        """Take the snapshot that is due now, if any; returns its trigger."""

        try:
            if not self._can_write():
                return None
            observation = self.service.observe()
            if observation is None:
                return None
            if not observation.today_taken:
                return self._take("daily")
            latest = observation.latest_marks or {}
            if scan_completed_since(latest, observation.marks):
                return self._take("after_scan")
            if not journals_advanced(latest, observation.marks):
                self._observed = None
                self._quiet_since = None
                return None
            journal_marks = {mark: observation.marks.get(mark) for mark, _table in _JOURNALS}
            now = self._clock()
            if self._observed != journal_marks or self._quiet_since is None:
                self._observed = journal_marks
                self._quiet_since = now
                return None
            if now - self._quiet_since < self.debounce_seconds or self._busy():
                return None
            return self._take("after_apply")
        except Exception as exc:  # the monitor must keep running; the next look retries
            message = f"{type(exc).__name__}: {exc}"
            if message != self.last_error:
                self._report(f"{self._label}: snapshot not taken ({message})")
            self.last_error = message
            return None

    def _take(self, trigger: str) -> str:
        taken = self.service.take(trigger)
        self._observed = None
        self._quiet_since = None
        self.last_trigger = trigger
        self.last_taken_at = taken.row.taken_at
        self.last_error = None
        self.snapshots_taken += 1
        return trigger

    def document(self) -> dict[str, Any]:
        """This process's collection state (for the interfaces; no database read)."""

        return {
            "running": self.running,
            "accepts_writes": _safe(self._can_write),
            "snapshots_taken": self.snapshots_taken,
            "last_trigger": self.last_trigger,
            "last_taken_at": None if self.last_taken_at is None else self.last_taken_at.isoformat(),
            "last_error": self.last_error,
            "debounce_seconds": self.debounce_seconds,
            "poll_seconds": self.poll_seconds,
        }


def _safe(call: Callable[[], bool]) -> bool | None:
    try:
        return bool(call())
    except Exception:
        return None


__all__ = [
    "BITRATE_BANDS",
    "CHANGE_KINDS",
    "DEBOUNCE_SECONDS",
    "LENGTH_BANDS",
    "METRIC_GROUPS",
    "POLL_SECONDS",
    "RETENTION_POLICIES",
    "SCALARS",
    "SCHEMA_VERSION",
    "START_DELAY_SECONDS",
    "ComputedMetrics",
    "LibraryStatisticsMonitor",
    "LibraryStatisticsService",
    "Observation",
    "RetentionPolicy",
    "TakenSnapshot",
    "compute_metrics",
    "count_changes",
    "library_filter",
    "local_day",
    "local_time",
    "read_marks",
    "retention_plan",
]
