"""Check indexed library facts and summarize the saved findings."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from beatneat.application.cover_facts import FACTS_TABLE, current_join_condition, library_scope
from beatneat.application.duplicate_service import fingerprint_group_ids
from beatneat.application.library_checkup_sources import (
    PROJECTED_AUDIT_TOOLS,
    STORED_AUDIT_TOOLS,
    read_projected_audit,
)
from beatneat.application.server_checks import fold_server_checks
from beatneat.application.unchecked_files import (
    library_is_empty,
    read_unchecked_counts,
    unchecked_by_tool,
)
from beatneat.db.audit_currency_sql import current_audit_expression
from beatneat.db.engine import SessionFactory
from beatneat.db.library_checkup_repository import (
    MAX_RANGES_TO_REFRESH,
    RANGE_BITS,
    RANGE_SIZE,
    CheckupGeneration,
    CheckupRecord,
    CheckupRepository,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.ui_state_repository import ToolAuditRecord, ToolAuditRepository
from beatneat.domain.cover_facts import FACTS_VERSION

if TYPE_CHECKING:
    from beatneat.config import UserSettings

RANGED_CHECKUP_TOOLS = ("look_alikes", "integrity", "genres", "cover_facts")
CHECKUP_TOOLS = (*RANGED_CHECKUP_TOOLS, *STORED_AUDIT_TOOLS, *PROJECTED_AUDIT_TOOLS)
# 0.9.9: the checks of the whole Library, and of the whole Plex library. Only when each of them
# is clear does nothing need the person. The others speak of the last sync, a server or a folder.
WHOLE_CHECKUP_TOOLS = tuple(
    key for key in CHECKUP_TOOLS if key not in {"plex_sync", "plex_sidecars", "media_servers"}
)
# These have nothing to check until Plex is set up.
PLEX_CHECKUP_TOOLS = frozenset({"plex_artists", "album_duplicates", "plex_sync"})
# It compares with copies whose folder the person has to name: it counts once it ran.
_AFTER_SETUP = "backup_compare"
_SUMMARIES = {
    "look_alikes": "Groups that share a saved fingerprint.",
    "integrity": "Tracks whose saved integrity audit found damage.",
    "genres": "Scanned tracks without a genre.",
    "cover_facts": "Tracks whose current cover facts have yet to be read.",
}


@dataclass(frozen=True, slots=True)
class CheckupSummary:
    checked_at: datetime | None = None
    checks: int = 0
    findings: int = 0
    largest_tool: str | None = None
    largest_count: int = 0
    # 0.9.9: every check of the whole Library ran, covered everything and found nothing. Without
    # a finding and without this, something was not checked.
    clear: bool = False


@dataclass(frozen=True, slots=True)
class CheckupRunOverview:
    scope_tracks: int
    checks: int = 0
    finished_at: datetime | None = None
    elapsed_seconds: int = 0
    files_changed: int | None = None


def covering_tools(offered: Collection[str], checked: Collection[str]) -> tuple[str, ...]:
    """The tools whose checks have to be clear before nothing needs the person. ``offered``: the
    tools that are on; ``checked``: the ones with a result."""

    return tuple(
        key
        for key in WHOLE_CHECKUP_TOOLS
        if key in offered and (key != _AFTER_SETUP or key in checked)
    )


def read_checkup_summary(
    session_factory: SessionFactory, settings: UserSettings | None = None
) -> CheckupSummary:
    """Summarize recorded audits without reading files, starting tools or opening Qt.
    ``settings``: whether the checks of Plex belong to them; without it they do."""

    with session_factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        saved = read_saved_audits(session)
        audits = {key: saved.audits[key] for key in CHECKUP_TOOLS if key in saved.audits}
        if any(audit.found for audit in audits.values()):
            return summarize_audits(audits)
        # Only an all-clear needs the inventory: a file that nobody checked takes it away.
        audits = saved.checked(_whole_counts(session)) if audits else {}
        summary = summarize_audits({key: audits[key] for key in CHECKUP_TOOLS if key in audits})
        plex = settings is None or settings.plex_enabled
        offered = [key for key in CHECKUP_TOOLS if plex or key not in PLEX_CHECKUP_TOOLS]
        clear = (
            summary.clear
            and audits.keys() >= set(covering_tools(offered, audits))
            and not stale_checkup_audits(session, saved.audits)
        )
        return replace(summary, clear=clear)


def _whole_counts(session: Session) -> dict[str, int]:
    """Everything that the saved results say nothing about."""

    counts = read_unchecked_counts(session)
    counts["covers_never"] = _without_cover_facts(session)
    return counts


def _without_cover_facts(session: Session) -> int:
    """The tracks whose covers nobody read: the finding of Read cover facts."""

    repository = CheckupRepository(session)
    saved = repository.load(("cover_facts",)).get("cover_facts")
    if saved is not None and _current(
        "cover_facts", saved, repository.generations()["cover_facts"]
    ):
        return saved.audit.found
    return sum(_count_ranges(session, "cover_facts", ()).values())


def _scope_tracks(session: Session) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(InventoryRecordModel).where(*library_scope(session))
        )
        or 0
    )


def read_checkup_run_overview(
    session_factory: SessionFactory, *, current_scope_tracks: int | None = None
) -> CheckupRunOverview:
    with session_factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        repository = CheckupRepository(session)
        clock = repository.file_clock()
        if clock.checked_generation is None:
            return CheckupRunOverview(
                _scope_tracks(session) if current_scope_tracks is None else current_scope_tracks
            )
        changes = (
            repository.changed_files(clock.checked_generation)
            if clock.generation != clock.checked_generation
            else 0
        )
        return CheckupRunOverview(
            clock.scope_tracks, clock.checks, clock.checked_at, clock.elapsed_seconds, changes
        )


@dataclass(frozen=True, slots=True)
class _CheckupStart:
    generation: int
    scope_generation: int
    started: float
    # What the saved facts say nothing about (``unchecked_files``), and the Library's tracks.
    counts: dict[str, int]


def _start_checkup(session_factory: SessionFactory, *, every: bool) -> _CheckupStart:
    """``every``: all checks run, so the check-up is saved with the files' clock as of now."""

    started = time.monotonic()
    with session_factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        if not every:
            return _CheckupStart(0, 0, started, read_unchecked_counts(session))
        repository = CheckupRepository(session)
        clock = repository.file_clock()
        scope = repository.generations()["cover_facts"].scope_generation
        # A metadata-only refresh keeps the previous counted track scope.
        tracks = (
            clock.scope_tracks
            if clock.generation == clock.checked_generation
            and scope == clock.checked_scope_generation
            else None
        )
        counts = read_unchecked_counts(session, tracks=tracks)
        return _CheckupStart(clock.generation, scope, started, counts)


@dataclass(frozen=True, slots=True)
class SavedAudits:
    """The newest saved result of each tool. ``quick``: the results of the quick check-up. It
    counts what other checks saved and does not know which files they left out."""

    audits: dict[str, ToolAuditRecord]
    quick: frozenset[str] = frozenset()

    def checked(self, counts: Mapping[str, Any]) -> dict[str, ToolAuditRecord]:
        """The results with the files that nobody checked, from ``unchecked_files``. In an empty
        Library no result says that all is well."""

        if library_is_empty(counts):
            return {key: audit for key, audit in self.audits.items() if audit.attention}
        unchecked = unchecked_by_tool(counts)
        return {
            key: replace(audit, unread=unchecked[key].unread, never=unchecked[key].never)
            if key in self.quick and key in unchecked
            else audit
            for key, audit in self.audits.items()
        }


def read_checkup_audits(session: Session) -> dict[str, ToolAuditRecord]:
    """Each tool's newest saved result, with the files that nobody checked."""

    return read_saved_audits(session).checked(_whole_counts(session))


def read_saved_audits(session: Session) -> SavedAudits:
    # 0.9.9: the tasks of Media servers have a check each, and the tool has one result.
    audits = fold_server_checks(session, ToolAuditRepository(session).load_all())
    checks = CheckupRepository(session).load(CHECKUP_TOOLS)
    quick: set[str] = set()
    for key, record in checks.items():
        if key == "plex_sync" and not record.audit.attention:
            continue  # Older versions saved a finished update as a clean check of the Library.
        previous = audits.get(key)
        # An exact audit takes precedence over a projection at the same tick.
        if previous is not None and key in PROJECTED_AUDIT_TOOLS and previous.at == record.audit.at:
            continue
        if previous is None or previous.at <= record.audit.at:
            audits[key] = record.audit
            quick.add(key)
    return SavedAudits(audits, frozenset(quick))


def stale_checkup_audits(session: Session, audits: Mapping[str, ToolAuditRecord]) -> frozenset[str]:
    """The tools whose saved result (:func:`read_saved_audits`) is older than changes in the
    Library."""

    repository = CheckupRepository(session)
    clock = repository.file_clock()
    ranges = repository.load(RANGED_CHECKUP_TOOLS)
    generations = repository.generations()
    stale: set[str] = set()
    for key, audit in audits.items():
        ranged = ranges.get(key)
        if ranged is not None and audit == ranged.audit:
            if not _current(key, ranged, generations[key]):
                stale.add(key)
        elif audit.older_than(clock.changed_at):
            stale.add(key)
    return frozenset(stale)


def summarize_audits(audits: Mapping[str, ToolAuditRecord]) -> CheckupSummary:
    if not audits:
        return CheckupSummary()

    largest_tool, largest_audit = min(audits.items(), key=lambda item: (-item[1].found, item[0]))
    return CheckupSummary(
        checked_at=max(audit.at for audit in audits.values()),
        checks=len(audits),
        findings=sum(audit.found for audit in audits.values()),
        largest_tool=largest_tool if largest_audit.found else None,
        largest_count=largest_audit.found,
        clear=all(audit.clear for audit in audits.values()),
    )


def _scope(key: str, observed: CheckupGeneration) -> str:
    # Bump the prefix if a check's eligibility changes. A new cover reader also
    # changes what counts as current even if no cover record changed.
    cover_version = FACTS_VERSION if key == "cover_facts" else 0
    return f"ranges-v1:{observed.scope_generation}:{cover_version}"


def _current(key: str, record: CheckupRecord | None, observed: CheckupGeneration) -> bool:
    return (
        record is not None
        and record.generation == observed.generation
        and record.scope == _scope(key, observed)
    )


def checkup_due(session_factory: SessionFactory) -> bool:
    with session_factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        repository = CheckupRepository(session)
        cached = repository.load(CHECKUP_TOOLS)
        generations = repository.generations()
        clock = repository.file_clock()
        return clock.checked_generation != clock.generation or any(
            not _current(key, cached.get(key), current) for key, current in generations.items()
        )


def run_checkup(
    session_factory: SessionFactory,
    *,
    checks: Sequence[str] | None = None,
    settings: UserSettings | None = None,
    may_save: Callable[[], bool] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Count findings using saved facts only, recording each finished check separately."""

    selected = tuple(dict.fromkeys(CHECKUP_TOOLS if checks is None else checks))
    if not selected or any(key not in CHECKUP_TOOLS for key in selected):
        raise ValueError("Choose a Library check-up check listed by the operation.")

    started = _start_checkup(session_factory, every=checks is None)
    counts = started.counts
    items: list[dict[str, Any]] = []
    if progress is not None:
        progress(0, len(selected), "Checking the library")
    for key in selected:
        if is_cancelled is not None and is_cancelled():
            break
        audit: ToolAuditRecord | None
        if key == "cover_only":
            with session_factory() as session:
                counts["covers_never"] = _without_cover_facts(session)
        if key in RANGED_CHECKUP_TOOLS:
            audit, reused = _refresh(session_factory, key, may_save)
            status, exact = "current", False
        else:
            audit, reused, status, exact = _extended_check(
                session_factory, key, settings, may_save, counts
            )
        if audit is not None:
            quick = frozenset(() if exact else (key,))
            audit = SavedAudits({key: audit}, quick).checked(counts).get(key)
            status = "never_run" if audit is None else status
        items.append(
            {
                "tool": key,
                "found": None if audit is None else audit.found,
                # 0.9.9: what the check says nothing about, or can't put right.
                "unread": None if audit is None else audit.unread,
                "unsolved": None if audit is None else audit.unsolved,
                "never": None if audit is None else audit.never,
                "summary": None if audit is None else audit.summary,
                "checked_at": None if audit is None else audit.at.isoformat(),
                "reused": reused,
                "status": status,
            }
        )
        if progress is not None:
            progress(len(items), len(selected), "Checking the library")
    if checks is None and len(items) == len(selected) and (may_save is None or may_save()):
        with session_factory.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            CheckupRepository(session).complete_checkup(
                generation=started.generation,
                scope_generation=started.scope_generation,
                checked_at=datetime.now(UTC),
                scope_tracks=counts["tracks"],
                checks=sum(item["checked_at"] is not None for item in items),
                elapsed_seconds=int(time.monotonic() - started.started),
            )
    return {"items": items, "count": len(items), "total": len(selected)}


def _extended_check(
    factory: SessionFactory,
    key: str,
    settings: UserSettings | None,
    may_save: Callable[[], bool] | None,
    counts: Mapping[str, int],
) -> tuple[ToolAuditRecord | None, bool, str, bool]:
    """The result, whether it was reused, its status and whether it is the tool's own check."""

    # A present exact audit retains its own scope, timestamp and count, even if a later
    # inventory change calls for another explicit audit.
    if settings is not None:
        disabled = (
            key in {"plex_artists", "album_duplicates", "plex_sync"} and not settings.plex_enabled
        ) or (key == "plex_sidecars" and not settings.plex_music_nfo_enabled)
        if disabled:
            return None, True, "disabled", False
    with factory() as session:
        session.connection().exec_driver_sql("BEGIN")
        repository = CheckupRepository(session)
        clock = repository.file_clock()
        changed_at = clock.changed_at
        exact = ToolAuditRepository(session).load_all().get(key)
        saved = repository.load((key,)).get(key)
        scope = repository.generations()["cover_facts"].scope_generation if key == "lossless" else 0
    if exact is not None:
        # 0.9.9: a result that may come from one folder asks for a new check too.
        old = exact.older_than(changed_at) or not (exact.whole or exact.found)
        return exact, True, "stale" if old else "current", True
    if key in STORED_AUDIT_TOOLS:
        return None, True, "never_run", False
    # Conversion eligibility is tied only to file names, availability and saved roots.
    marker = f"conversion:{scope}" if key == "lossless" else ""
    if (
        marker
        and saved is not None
        and saved.scope == marker
        and saved.generation == clock.generation
    ):
        return saved.audit, True, "current", False
    audit = read_projected_audit(factory, key, settings, counts)
    if audit is None:
        if saved is None:
            return None, True, "never_run", False
        if key != "plex_sync":
            return saved.audit, True, "stale", False
        # 0.9.9: the update that failed is not the last one any more.
        if may_save is None or may_save():
            with factory.begin() as session:
                CheckupRepository(session).forget(key)
        return None, True, "never_run", False
    stale = audit.older_than(changed_at)
    if (
        saved is not None
        and (saved.audit.found, saved.audit.unread, saved.audit.never)
        == (audit.found, audit.unread, audit.never)
        and saved.audit.summary == audit.summary
        and not marker
        and (changed_at is None or saved.audit.at >= changed_at or stale)
    ):
        return saved.audit, True, "stale" if stale else "current", False
    if may_save is None or may_save():
        with factory.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            repository = CheckupRepository(session)
            observed = repository.file_clock()
            current = repository.load((key,)).get(key)
            if (
                observed.generation == clock.generation
                and (
                    not marker or scope == repository.generations()["cover_facts"].scope_generation
                )
                # Preserve a concurrent refresh of the same facts or a new exact audit.
                and current == saved
                and ToolAuditRepository(session).load_all().get(key) is None
                # Some projections carry the source event's time, not this check's start.
                and (saved is None or saved.audit.at <= audit.at)
            ):
                repository.save(key, CheckupRecord(clock.generation, audit, marker))
    return audit, False, "stale" if stale else "current", False


def _refresh(
    session_factory: SessionFactory, key: str, may_save: Callable[[], bool] | None
) -> tuple[ToolAuditRecord, bool]:
    with session_factory() as session:
        # Bind the range journal, prior count and indexed facts to one read snapshot.
        session.connection().exec_driver_sql("BEGIN")
        repository = CheckupRepository(session)
        observed = repository.generations()[key]
        previous = repository.load((key,)).get(key)
        if previous is not None and _current(key, previous, observed):
            return previous.audit, True

        scope = _scope(key, observed)
        dirty = repository.dirty_ranges(key)
        full = (
            previous is None
            or previous.scope != scope
            or not dirty
            or len(dirty) > MAX_RANGES_TO_REFRESH
            or previous.audit.found < sum(dirty.values())
        )
        counts = _count_ranges(session, key, () if full else tuple(dirty))
        if full or previous is None:
            found = sum(counts.values())
        else:
            found = previous.audit.found - sum(dirty.values()) + sum(counts.values())
            counts = {partition: counts.get(partition, 0) for partition in dirty}

    audit = ToolAuditRecord(datetime.now(UTC), found, _SUMMARIES[key])
    if may_save is None or may_save():
        with session_factory.begin() as session:
            # Never clear notifications for a writer that committed during the count.
            # The expensive read is over before entering this short writer transaction.
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            repository = CheckupRepository(session)
            if repository.generations()[key] == observed:
                repository.save_ranges(key, counts, full=full)
                repository.save(key, CheckupRecord(observed.generation, audit, scope))
    return audit, False


def _count_ranges(session: Session, key: str, ranges: tuple[int, ...]) -> dict[int, int]:
    bounds = tuple((part * RANGE_SIZE, (part + 1) * RANGE_SIZE) for part in ranges)
    if key == "look_alikes":
        eligible = fingerprint_group_ids(ranges=bounds)
    else:
        eligible = _eligible_ids(session, key)
    if bounds and key != "look_alikes":
        identity = InventoryRecordModel.id
        eligible = eligible.where(
            or_(*((identity >= low) & (identity < high) for low, high in bounds))
        )
    ids = eligible.subquery()
    partition = ids.c.id.op(">>")(RANGE_BITS)
    return {
        int(bucket): int(found)
        for bucket, found in session.execute(
            select(partition, func.count()).select_from(ids).group_by(partition)
        )
    }


def _eligible_ids(session: Session, key: str) -> Select[int]:
    record = InventoryRecordModel
    match key:
        case "integrity":
            return select(record.id).where(
                record.status != "unavailable",
                record.audio_integrity_state.in_(("attention", "fail")),
                # 0.8.63: a verdict from an older audit version is not counted as damage.
                current_audit_expression(),
            )
        case "genres":
            return select(record.id).where(
                record.status != "unavailable",
                record.metadata_state == "read",
                func.nullif(func.trim(record.genre), "").is_(None),
            )
        case "cover_facts":
            return (
                select(record.id)
                .outerjoin(FACTS_TABLE, current_join_condition(record))
                .where(*library_scope(session), FACTS_TABLE.c.inventory_record_id.is_(None))
            )
        case _:
            raise ValueError("Unknown Library check-up tool.")
