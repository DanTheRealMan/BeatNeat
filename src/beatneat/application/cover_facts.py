"""Cover facts for the Albums view: coverage and each album's pictures (0.8.14).

This module is the contract between the Albums view (0.8.14) and the cover facts (0.8.14):
the names and signatures of :class:`CoverFactsCoverage`, :class:`AlbumCoverSummary`,
:func:`cover_facts_coverage` and :func:`summarize_album_covers` are fixed; change them only
together with the Albums view.

* :func:`cover_facts_coverage`: how many of the Library's tracks have facts for their current
  file, of how many, and when facts were last read (UTC). One aggregate over the Library scope
  (the saved roots, available and not hidden, as ``library.albums.list``).
* :func:`summarize_album_covers`: per album (album key -> inventory record ids), how many tracks
  have current facts, whether its covered tracks embed more than one picture (*Mixed covers*)
  and the shorter side of its majority picture (*Small cover*, compared by the view with its
  own setting). The rule is ``domain/cover_facts.summarize_pictures``. The facts are read in one
  pass (the whole table when the albums name many records, else bounded ``IN`` chunks), never a
  query per album, and without touching the inventory.

A fact row is current only while its record's size and modification time are the ones it was
read from: the upsert checks them, and since migration 0084 the trigger marks a row whose record
changed with ``stale_at`` (0083 deleted it). Every read here keeps only the current rows
(``stale_at IS NULL``, the reader's ``facts_version``); :func:`stale_fact_count` counts the
others ("changed since their cover facts were read"). Nothing here writes.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import and_, column, func, or_, select, table, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql.elements import ColumnElement

from beatneat.db.inventory_scope import scope_expressions
from beatneat.db.left_out_files import (
    LeftOutFiles,
    left_out_files,
    left_out_scope,
    left_out_sql,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.domain.cover_facts import FACTS_VERSION, PictureFact, summarize_pictures
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import ScanRoot

# Above this many distinct record ids the facts are read in one pass over the table (and the
# ids picked in memory) instead of bounded IN chunks.
WHOLE_TABLE_THRESHOLD: Final = 20_000
_IN_CHUNK: Final = 500


@dataclass(frozen=True)
class CoverFactsCoverage:
    tracks_with_facts: int  # tracks in the Library scope whose current file has facts
    tracks_in_scope: int
    last_read_at: datetime | None  # UTC
    # 0.8.15: tracks whose file changed since their facts were read (stale rows, not
    # counted in tracks_with_facts).
    tracks_stale: int = 0
    # 0.9.9: of tracks_with_facts, the tracks whose tag or picture could not be read:
    # nothing is known about their cover until their file changes.
    tracks_unreadable: int = 0
    # 0.9.9: the files outside tracks_in_scope that no read opens (db/left_out_files): the last
    # scan could not read them, or could not reach their folder. Those that are gone are no
    # Library files any more, and only named.
    scan_errors: int = 0
    not_found: int = 0
    gone: int = 0

    @property
    def unread(self) -> int:
        """The files whose cover nobody knows, however often they are read."""

        return self.tracks_unreadable + self.scan_errors + self.not_found


@dataclass(frozen=True)
class AlbumCoverSummary:
    tracks_with_facts: int
    tracks_total: int
    short_side: int | None  # the album's majority picture's shorter side in px (ties: the
    # largest); None without facts
    mixed: bool  # more than one distinct picture among the album's covered tracks (re-encodes
    # of one picture count as one)


# 0.8.15: a record whose inspection failed (status ``error``: for example a zero-filled
# file whose audio and tag are gone) has no picture to read; the cover facts leave it out, as
# the duplicates audit does, so the coverage never waits for it and no read selects it again.
FACTS_EXCLUDED_STATUSES: Final = ("error",)
# The facts of a file whose tag or picture could not be read (``domain/cover_facts``).
UNREADABLE_STATUSES: Final = ("tag_unreadable", "picture_unreadable")


def library_scope(session: Session) -> list[ColumnElement[bool]]:
    """The cover facts' scope over ``inventory_records``: the saved roots (every available row
    when none is saved), available and not hidden, as ``library.albums.list`` reads it, without
    the records whose inspection failed (``FACTS_EXCLUDED_STATUSES``, 0.8.15)."""

    roots = tuple(
        ScanRoot(root.path, recursive=root.recursive)
        for root in RootRepository(session).list_roots()
    )
    return [
        *scope_expressions(
            InventoryFilter(
                scope_roots=roots, scope_required=bool(roots), include_unavailable=False
            )
        ),
        InventoryRecordModel.status.not_in(FACTS_EXCLUDED_STATUSES),
    ]


def left_out_of_library(session: Session) -> LeftOutFiles:
    """0.9.9: the files below the saved roots that :func:`library_scope` leaves out."""

    return left_out_files(session)


def _aware(value: object) -> datetime | None:
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


# The facts table as SQL expressions (the table has no ORM model: rows are written in SQL).
FACTS_TABLE: Final = table(
    "cover_facts",
    column("inventory_record_id"),
    column("size_bytes"),
    column("modified_time_ns"),
    column("facts_version"),
    column("status"),
    column("read_at"),
    column("stale_at"),
)


def current_join_condition(record: Any = InventoryRecordModel) -> ColumnElement[bool]:
    """A fact row current for its inventory row (``CURRENT_ROW_SQL`` as an expression)."""

    facts = FACTS_TABLE.c
    return and_(
        facts.inventory_record_id == record.id,
        facts.size_bytes == record.size_bytes,
        facts.modified_time_ns == record.modified_time_ns,
        facts.facts_version == FACTS_VERSION,
        facts.stale_at.is_(None),
    )


def cover_facts_coverage(factory: sessionmaker[Session]) -> CoverFactsCoverage:
    """How many Library tracks have facts for their current file (see the module)."""

    record = InventoryRecordModel
    facts = FACTS_TABLE.c
    # The tracks of ``library_scope``; the files it leaves out are counted in the same read.
    inside = record.status.not_in(("unavailable", *FACTS_EXCLUDED_STATUSES))
    with factory() as session:
        left_out = left_out_sql(session)
        row = session.execute(
            select(
                func.count().filter(inside),
                func.count(facts.inventory_record_id),
                func.max(facts.read_at),
                func.count(facts.inventory_record_id).filter(facts.status.in_(UNREADABLE_STATUSES)),
                *left_out.counts(),
            )
            .select_from(
                InventoryRecordModel.__table__.outerjoin(
                    FACTS_TABLE, and_(inside, current_join_condition(record))
                )
            )
            .where(or_(inside, left_out.every), *left_out_scope(session))
        ).one()
    return CoverFactsCoverage(
        tracks_with_facts=int(row[1] or 0),
        tracks_in_scope=int(row[0] or 0),
        last_read_at=_aware(row[2]),
        tracks_stale=stale_fact_count(factory),
        tracks_unreadable=int(row[3] or 0),
        gone=int(row[4]),
        not_found=int(row[5]),
        scan_errors=int(row[6]),
    )


# A row is current exactly while it is not stale (the upsert checks the record's identity, the
# trigger marks a row whose record changed), so the summary reads the facts alone: no join to
# the inventory's wide rows. The reader's version is checked too.
_FACT_COLUMNS: Final = (
    "SELECT f.inventory_record_id, f.status, f.sha256, f.fingerprint, f.width, f.height, "
    "f.byte_count FROM cover_facts AS f WHERE f.stale_at IS NULL "
    "AND f.facts_version = :facts_version"
)
# The stale rows' records (the partial index ix_cover_facts_stale; 0.8.15).
STALE_RECORDS_SQL: Final = (
    "SELECT f.inventory_record_id FROM cover_facts AS f WHERE f.stale_at IS NOT NULL"
)
# Every current row with when it was read (one pass: the Albums view's coverage and summaries).
_FACT_COLUMNS_READ_AT: Final = (
    "SELECT f.inventory_record_id, f.status, f.sha256, f.fingerprint, f.width, f.height, "
    "f.byte_count, f.read_at FROM cover_facts AS f WHERE f.stale_at IS NULL "
    "AND f.facts_version = :facts_version"
)

# A record's current facts as the summary reads them: (covered picture or None).
type _Current = dict[int, PictureFact | None]
_ABSENT: Final = ("", None, 0, 0, 0)


def _cursor_rows(session: Session, sql: str, parameters: Mapping[str, Any]) -> list[Any]:
    """Rows of one read through the session's own DB-API connection: the summary reads up to
    every fact row at each Albums refresh, and plain tuples skip the per-row result objects."""

    connection = session.connection()
    driver = getattr(connection.connection, "driver_connection", None)
    if driver is None:  # pragma: no cover - every supported engine has one
        return list(session.execute(text(sql), dict(parameters)))
    cursor = driver.cursor()
    try:
        cursor.execute(sql, dict(parameters))
        return list(cursor.fetchall())
    finally:
        cursor.close()


def _rows(session: Session, wanted: set[int]) -> Iterator[Sequence[Any]]:
    if len(wanted) > WHOLE_TABLE_THRESHOLD:
        yield from _cursor_rows(session, _FACT_COLUMNS, {"facts_version": FACTS_VERSION})
        return
    ordered = sorted(wanted)
    for start in range(0, len(ordered), _IN_CHUNK):
        chunk = ordered[start : start + _IN_CHUNK]
        parameters: dict[str, Any] = {f"k{index}": value for index, value in enumerate(chunk)}
        parameters["facts_version"] = FACTS_VERSION
        placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
        yield from _cursor_rows(
            session,
            f"{_FACT_COLUMNS} AND f.inventory_record_id IN ({placeholders})",  # nosec B608
            parameters,
        )


def current_pictures(factory: sessionmaker[Session], record_ids: set[int]) -> _Current:
    """The records of ``record_ids`` with current facts: each covered picture, or None for a
    track without one (no picture, or one whose facts could not be read)."""

    found: _Current = {}
    if not record_ids:
        return found
    with factory() as session:
        for record_id, status, sha256, fingerprint, width, height, byte_count in _rows(
            session, record_ids
        ):
            if record_id not in record_ids:
                continue
            if status == "picture" and sha256 is not None and width is not None:
                found[record_id] = (sha256, fingerprint, width, height, byte_count or 0)
            else:
                found[record_id] = None
    return found


@dataclass(frozen=True, slots=True)
class CurrentFact:
    """One record's current facts with their status (0.8.17: the mixed-covers plan tells a
    track without a picture from one whose picture or tag did not read)."""

    status: str
    picture: PictureFact | None


def current_facts(factory: sessionmaker[Session], record_ids: set[int]) -> dict[int, CurrentFact]:
    """The records of ``record_ids`` with current facts: their status and covered picture (None
    for every status but a read ``picture``). Absent: no current facts."""

    found: dict[int, CurrentFact] = {}
    if not record_ids:
        return found
    with factory() as session:
        for record_id, status, sha256, fingerprint, width, height, byte_count in _rows(
            session, record_ids
        ):
            key = int(record_id)
            if key not in record_ids:
                continue
            picture: PictureFact | None = None
            if status == "picture" and sha256 is not None and width is not None:
                picture = (sha256, fingerprint, width, height, byte_count or 0)
            found[key] = CurrentFact(str(status), picture)
    return found


def summarize_album_covers(
    factory: sessionmaker[Session], albums: Mapping[str, Sequence[int]]
) -> dict[str, AlbumCoverSummary]:
    """albums: album key -> inventory record ids. Must handle all 22,269 albums in one call within
    about 1 s warm (batched reads, no per-album query)."""

    wanted = {int(record_id) for ids in albums.values() for record_id in ids}
    return summarize_pictures_by_album(current_pictures(factory, wanted), albums)


def summarize_pictures_by_album(
    current: Mapping[int, PictureFact | None], albums: Mapping[str, Sequence[int]]
) -> dict[str, AlbumCoverSummary]:
    """:func:`summarize_album_covers` from current pictures already read (record id -> picture,
    or None for a track with current facts and no picture; absent: no current facts)."""

    summaries: dict[str, AlbumCoverSummary] = {}
    absent = _ABSENT
    for key, ids in albums.items():
        unique = set(ids)
        with_facts = 0
        pictures: list[PictureFact] = []
        for record_id in unique:
            picture = current.get(record_id, absent)
            if picture is absent:
                continue
            with_facts += 1
            if picture is not None:
                pictures.append(picture)
        if not pictures:
            summaries[key] = AlbumCoverSummary(with_facts, len(unique), None, False)
            continue
        first = pictures[0]
        if all(picture[0] == first[0] for picture in pictures):
            # One picture (the common case): no grouping needed.
            summaries[key] = AlbumCoverSummary(
                with_facts, len(unique), min(first[2], first[3]), False
            )
            continue
        compared = summarize_pictures(pictures)
        summaries[key] = AlbumCoverSummary(
            tracks_with_facts=with_facts,
            tracks_total=len(unique),
            short_side=compared.short_side,
            mixed=compared.mixed,
        )
    return summaries


def all_current_pictures(
    session: Session,
) -> tuple[dict[int, PictureFact | None], dict[int, str]]:
    """Every current fact row in one pass: record id -> covered picture or None, and record id
    -> when it was read (stored text, fixed-width UTC)."""

    pictures: dict[int, PictureFact | None] = {}
    read_at: dict[int, str] = {}
    for record_id, status, sha256, fingerprint, width, height, byte_count, read in _cursor_rows(
        session, _FACT_COLUMNS_READ_AT, {"facts_version": FACTS_VERSION}
    ):
        key = int(record_id)
        if status == "picture" and sha256 is not None and width is not None:
            pictures[key] = (sha256, fingerprint, width, height, byte_count or 0)
        else:
            pictures[key] = None
        read_at[key] = str(read)
    return pictures, read_at


def aware_time(value: object) -> datetime | None:
    """A stored UTC time as an aware datetime (None when absent or unreadable)."""

    return _aware(value)


def stale_fact_count(factory: sessionmaker[Session]) -> int:
    """0.8.15: the Library's tracks whose file changed since their cover facts were read
    (a stale row, migration 0084), in the Library scope."""

    with factory() as session:
        return count_stale_cover_facts(session, library_scope(session))


def count_stale_cover_facts(session: Session, scope: list[ColumnElement[bool]]) -> int:
    """Count stale fact rows against the caller's existing read snapshot."""

    record = InventoryRecordModel
    facts = FACTS_TABLE.c
    value = session.execute(
        select(func.count())
        .select_from(
            InventoryRecordModel.__table__.join(FACTS_TABLE, facts.inventory_record_id == record.id)
        )
        .where(facts.stale_at.is_not(None), *scope)
    ).scalar_one()
    return int(value or 0)


__all__ = [
    "FACTS_EXCLUDED_STATUSES",
    "FACTS_TABLE",
    "STALE_RECORDS_SQL",
    "AlbumCoverSummary",
    "CoverFactsCoverage",
    "CurrentFact",
    "all_current_pictures",
    "aware_time",
    "cover_facts_coverage",
    "current_facts",
    "current_join_condition",
    "current_pictures",
    "left_out_of_library",
    "library_scope",
    "stale_fact_count",
    "summarize_album_covers",
    "summarize_pictures_by_album",
]
