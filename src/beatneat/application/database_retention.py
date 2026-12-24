"""Dry-run-first database retention: superseded research, expired cache, compacted copies.

0.7.78 (part B, roadmap item 18). A real library's database grew to about 12 GB, about 1.5 GB of
it provider results of research runs that a newer run replaced and 0.5 GB expired provider
cache. Three operations keep it bounded:

* :meth:`DatabaseRetentionService.preview` (``maintenance.database.preview_prune``) measures,
  read-only, what a prune would remove and records the exact runs in a plan file;
* :meth:`DatabaseRetentionService.execute` (``maintenance.database.prune``) handles exactly the
  previewed runs that are still eligible, in short transactions, and removes the cache entries
  that had expired at the preview's clock;
* :meth:`DatabaseRetentionService.compact` (``maintenance.database.compact``) writes a compacted
  copy with ``VACUUM INTO`` to a chosen file after checking that its volume has room.

A research run is *superseded* when it is terminal, is not its file's current run, a newer run
of the same file exists, and it was created before the cutoff (``older_than_days``). Superseded
does not mean unused: the 0.7.78 audit of every reader of the research tables found readers that
look past the current run. Each superseded run therefore gets one of three outcomes.

**Kept whole** (nothing is deleted) when a rule of :data:`WHOLE_RUN_REASONS` holds:

``selected_or_applied``
    a candidate is selected or applied: Review's applied fallback, the pipeline summary, the
    applied markers, the duplicate grouping and the Plex audit read applied candidates of any
    run;
``referenced_candidate``
    a candidate id is named by a Review decision, an execution snapshot, an artwork
    authorization or its execution snapshot, a file or artwork transaction (``review_candidate_id``,
    ``artwork_provenance.context_id``), a reviewer-decision event (``candidate_id``) or a reviewed
    cover retry: History, Undo, recovery, the release-id audit, the written twin and reviewer
    decisions read those candidates and the provider results of their runs;
``referenced_run``
    a reviewer-decision event names the run (``identification_run_id``);
``reusable_evidence``
    a candidate could be reused by later research of the same audio (the exact-snapshot and
    fingerprint-cohort reuse): a completed run on a fingerprint some file has now, a candidate
    proposed, selected or applied, from AcoustID+MusicBrainz or Deep Research, recording
    confidence at least 0.95, release confidence at least 0.48, with an album (a superset of
    ``deep_research_service._retained_fingerprint_proposals``);
``version_marker``
    a candidate carries the live- or remix-source marker the written-twin version check reads
    from a twin's research before its write.

**Thinned** (the run, its candidates and their evidence stay; its other provider results and its
lookup attempts go) when only a rule of :data:`ROW_REASONS` holds; the rows it names stay:

``fingerprint_match``
    the run's AcoustID fingerprint matches: Deep Research reads them from every run of the file's
    fingerprint (``fingerprint_recording_leads``) and never asks AcoustID itself;
``newest_recording``
    a recording's newest stored MusicBrainz ``recording`` result (the release-identity fallback
    reads the newest from any run): one row per recording, the newest by retrieval time, then
    by its run's creation (rows a cache hit copied share the time and the payload);
``alias_evidence``
    the newest 64 ``recording`` and ``recording_search_hit`` results (ties included) of every
    recording a current or applied candidate names, which the artist-alias check reads from any
    run; candidates naming such a recording also keep their run from removal (the check reads
    their artists).

**Removed** with its candidates, evidence, provider results and lookup attempts otherwise.

Only those tables are touched: Review decisions, execution snapshots, authorizations, every
transaction journal, reviewer decisions and their events, the inventory path history, receipts
and provider lookup jobs are never deleted. Execute checks every rule again inside each delete
transaction, against the journals as they are then, so a run that became protected after the
preview stays. Each handled run is first recorded in ``research_retention_log`` (migration 0069)
as ``removed`` or ``thinned``: its insert guard refuses an unfinished, current or newest run, a
selected or applied candidate, a candidate a decision or snapshot names, and (for ``removed``)
AcoustID matches in the database itself; the research history guards let only a logged run's
rows be deleted, and never a thinned run's run row, candidates, evidence or AcoustID matches.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal
from uuid import uuid4

from sqlalchemy import Connection, text

from beatneat.application.release_policy import LIVE_SOURCE_MARKER, REMIX_SOURCE_MARKER
from beatneat.db import sqlite_library
from beatneat.db.compressed_text import journal_document_sql
from beatneat.db.engine import SessionFactory, register_sqlite_validation_functions
from beatneat.db.repositories import PRUNE_KEPT_KEYS
from beatneat.db.reviewed_cover_retry_repository import REVIEWED_COVER_RETRIES_KEY
from beatneat.db.sqlite_uri import sqlite_file_uri

PLAN_SCHEMA: Final = "mp3-cleaner-database-retention-plan-v1"
PLAN_DIRECTORY: Final = "database-retention"
DEFAULT_OLDER_THAN_DAYS: Final = 30
# A plan is executable on the UTC day it was previewed (its clock) and the next.
PLAN_LIFETIME: Final = timedelta(days=2)
DELETE_BATCH_RUNS: Final = 200
CACHE_DELETE_BATCH: Final = 5000
# 0.9.8: saved MusicBrainz artist aliases stay in effect past their cache days (artist names in
# your own alphabet; a lookup refreshes them), so pruning never deletes them.
_KEPT_CACHE: Final = (
    "AND NOT (provider = :kept_provider "
    "AND substr(cache_key, 1, length(:kept_prefix)) = :kept_prefix)"
)
_KEPT_VALUES: Final = {
    "kept_provider": PRUNE_KEPT_KEYS[0][0],
    "kept_prefix": PRUNE_KEPT_KEYS[0][1],
}
# What execute reports to ``progress(done, total, phase)`` (0.7.81): the planned runs handled so
# far, then the expired cache entries removed so far.
PHASE_RESEARCH: Final = "research runs"
PHASE_CACHE: Final = "expired provider cache entries"
# Rows a prune removes also free their record headers and index entries: these averages (bytes
# per row beyond the measured payload, 0.7.78, from real rows rebuilt with the current
# schema) turn removed rows into the bytes a compaction would free.
ROW_OVERHEAD_BYTES: Final[Mapping[str, int]] = {
    "identification_runs": 466,
    "identification_candidates": 559,
    "candidate_evidence": 179,
    "provider_results": 600,
    "provider_lookup_attempts": 400,
    "provider_cache_entries": 511,
}
WHOLE_RUN_REASONS: Final = (
    "selected_or_applied",
    "referenced_candidate",
    "referenced_run",
    "reusable_evidence",
    "version_marker",
)
ROW_REASONS: Final = ("fingerprint_match", "newest_recording", "alias_evidence")
KEEP_REASONS: Final = (*WHOLE_RUN_REASONS, *ROW_REASONS)
REUSABLE_PROVIDERS: Final = ("acoustid+musicbrainz", "musicbrainz-deep-research")
REUSABLE_RECORDING_CONFIDENCE: Final = 0.95
REUSABLE_RELEASE_CONFIDENCE: Final = 0.48
# automation/service._provider_backed_artist_aliases reads this many newest payloads.
ALIAS_WINDOW: Final = 64
ALIAS_RESULT_KINDS: Final = ("recording", "recording_search_hit")
# VACUUM INTO writes at most the used pages; this much more must be free on the target volume.
COMPACT_FREE_SPACE_MARGIN_BYTES: Final = 256 * 1024 * 1024
COMPACT_FREE_SPACE_FACTOR: Final = 1.05
_RESEARCH_TABLES: Final = (
    "identification_runs",
    "identification_candidates",
    "candidate_evidence",
    "provider_results",
    "provider_lookup_attempts",
)

RetentionAction = Literal["removed", "thinned"]


class DatabaseRetentionError(RuntimeError):
    """A retention plan or compacted copy could not be proven safe."""


@dataclass(frozen=True, slots=True)
class TableRemoval:
    """Rows of one table a prune removes and their stored payload bytes."""

    table: str
    rows: int
    payload_bytes: int

    @property
    def estimated_bytes(self) -> int:
        return self.payload_bytes + self.rows * ROW_OVERHEAD_BYTES.get(self.table, 0)


@dataclass(frozen=True, slots=True)
class DatabaseFileFacts:
    """The database file's size and page accounting (read-only PRAGMAs)."""

    path: str
    file_bytes: int
    wal_bytes: int
    page_size: int
    page_count: int
    freelist_count: int

    @property
    def used_bytes(self) -> int:
        return (self.page_count - self.freelist_count) * self.page_size

    @property
    def free_page_bytes(self) -> int:
        return self.freelist_count * self.page_size


def _removals_document(removals: Iterable[TableRemoval]) -> dict[str, Any]:
    return {
        removal.table: {
            "rows": removal.rows,
            "payload_bytes": removal.payload_bytes,
            "estimated_bytes": removal.estimated_bytes,
        }
        for removal in removals
    }


@dataclass(frozen=True, slots=True)
class DatabaseRetentionPreview:
    """What a prune would remove, measured read-only; nothing is changed by a preview."""

    clock: datetime
    older_than_days: int
    research_cutoff: datetime
    runs_total: int
    runs_superseded: int
    runs_removed: int
    runs_thinned: int
    runs_kept: dict[str, int]
    removals: tuple[TableRemoval, ...]
    cache_entries_expired: int
    cache_expired_bytes: int
    run_ids_sha256: str
    database: DatabaseFileFacts | None
    run_ids: tuple[str, ...] = field(default=(), repr=False)
    thin_ids: tuple[str, ...] = field(default=(), repr=False)

    @property
    def estimated_bytes(self) -> int:
        return sum(removal.estimated_bytes for removal in self.removals)

    def document(self) -> dict[str, Any]:
        """The preview as JSON, without the run ids (the plan file holds them)."""

        return {
            "clock": self.clock.isoformat(),
            "older_than_days": self.older_than_days,
            "research_cutoff": self.research_cutoff.isoformat(),
            "runs": {
                "total": self.runs_total,
                "superseded": self.runs_superseded,
                "removed": self.runs_removed,
                "thinned": self.runs_thinned,
                "kept_whole": self.runs_superseded - self.runs_removed - self.runs_thinned,
                "kept_by_reason": dict(self.runs_kept),
            },
            "removals": _removals_document(self.removals),
            "cache": {
                "expired_entries": self.cache_entries_expired,
                "expired_bytes": self.cache_expired_bytes,
            },
            "estimated_bytes": self.estimated_bytes,
            "run_ids_sha256": self.run_ids_sha256,
            "database": None
            if self.database is None
            else {
                "path": self.database.path,
                "file_bytes": self.database.file_bytes,
                "wal_bytes": self.database.wal_bytes,
                "page_size": self.database.page_size,
                "page_count": self.database.page_count,
                "freelist_count": self.database.freelist_count,
                "used_bytes": self.database.used_bytes,
                "free_page_bytes": self.database.free_page_bytes,
            },
            "effect": (
                "Removes superseded research runs, reduces the research kept only for "
                "AcoustID matches, keeps the newest recording payloads and alias "
                "evidence, and removes expired provider cache rows. Schedule database "
                "compaction to reclaim space. Review decisions, journals, reviewer "
                "decisions, receipts and path history are kept."
            ),
        }


@dataclass(frozen=True, slots=True)
class DatabaseRetentionResult:
    """What an executed plan removed."""

    runs_removed: int
    runs_thinned: int
    runs_kept_since_preview: int
    removals: tuple[TableRemoval, ...]
    cache_entries_removed: int
    cache_bytes_removed: int
    # 0.8.22: a Stop ended it between two batches (the expired cache was not touched).
    stopped: bool = False

    def document(self) -> dict[str, Any]:
        return {
            "runs_removed": self.runs_removed,
            "runs_thinned": self.runs_thinned,
            "runs_kept_since_preview": self.runs_kept_since_preview,
            "removals": _removals_document(self.removals),
            "cache": {
                "entries_removed": self.cache_entries_removed,
                "bytes_removed": self.cache_bytes_removed,
            },
            "estimated_bytes": sum(removal.estimated_bytes for removal in self.removals),
            "next_step": (
                "Later writes reuse the freed pages. Schedule database compaction at the "
                "next start to make the file smaller."
            ),
        }


@dataclass(frozen=True, slots=True)
class CompactedCopyReceipt:
    """A verified ``VACUUM INTO`` copy."""

    path: Path
    size_bytes: int
    sha256: str
    schema_revision: str
    source_bytes: int
    required_free_bytes: int
    free_bytes_before: int
    # 0.7.83: the folders this copy created (the target's folder did not exist).
    created_folders: tuple[Path, ...] = ()


@dataclass(slots=True)
class _Protection:
    """Every id the rules protect, with each journal's highest row id read."""

    candidates: set[str] = field(default_factory=set)
    runs: set[str] = field(default_factory=set)
    marks: dict[str, int] = field(default_factory=dict)
    # provider_results ids: each recording's newest result; the alias windows' results.
    newest_rows: set[str] = field(default_factory=set)
    alias_rows: set[str] = field(default_factory=set)
    # Recordings a current or applied candidate names (the alias check's subjects).
    alias_recordings: set[str] = field(default_factory=set)
    alias_since: str = ""


# Journals and decision tables whose rows name research candidates or runs, by the SQL that
# reads the ids of rows above a mark (``:mark``; ``rowid`` order). Every statement returns
# (rowid, candidate id, run id).
_REFERENCE_SOURCES: Final[Mapping[str, str]] = {
    "review_decisions": (
        "SELECT sequence, candidate_id, NULL FROM review_decisions WHERE sequence > :mark"
    ),
    "review_execution_snapshots": (
        "SELECT rowid, candidate_id, NULL FROM review_execution_snapshots WHERE rowid > :mark"
    ),
    "artwork_authorizations": (
        "SELECT rowid, candidate_id, NULL FROM artwork_authorizations WHERE rowid > :mark"
    ),
    "artwork_execution_snapshots": (
        "SELECT rowid, candidate_id, NULL FROM artwork_execution_snapshots WHERE rowid > :mark"
    ),
    # Every event of a file transaction repeats its intent's review candidate; the manifest's
    # artwork provenance names the same id (metadata_mutation refuses any other).
    # 0.8.x (unreleased; part Z): a journal payload is text or compressed (migration 0091).
    "file_transaction_events": (
        f"SELECT sequence, json_extract({journal_document_sql()}, '$.review_candidate_id'), "  # nosec B608 # fixed column expression
        "NULL FROM file_transaction_events WHERE sequence > :mark AND event_index = 1"
    ),
    "artwork_transaction_events": (
        f"SELECT sequence, json_extract({journal_document_sql()}, '$.review_candidate_id'), "  # nosec B608 # fixed column expression
        "NULL FROM artwork_transaction_events WHERE sequence > :mark AND event_index = 1 "
        "UNION ALL SELECT sequence, "
        f"json_extract({journal_document_sql()}, '$.artwork_provenance.context_id'), NULL "
        "FROM artwork_transaction_events WHERE sequence > :mark AND event_index = 1"
    ),
    "reviewer_decision_events": (
        "SELECT sequence, json_extract(details, '$.candidate_id'), "
        "json_extract(details, '$.identification_run_id') "
        "FROM reviewer_decision_events WHERE sequence > :mark"
    ),
}


@dataclass(slots=True)
class _Classification:
    """The outcome of a set of superseded runs under the rules."""

    remove: list[str] = field(default_factory=list)
    thin: dict[str, tuple[str, ...]] = field(default_factory=dict)  # run -> deletable rows
    reasons: dict[str, list[str]] = field(default_factory=dict)
    # (rows, payload bytes) per table of what the outcome deletes.
    sizes: dict[str, list[int]] = field(
        default_factory=lambda: {table: [0, 0] for table in _RESEARCH_TABLES}
    )


class DatabaseRetentionService:
    """Preview, execute and compact; every write goes through ``session_factory``."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        database_path: Path | None = None,
        data_dir: Path | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._database_path = None if database_path is None else database_path.resolve()
        self._plan_dir = None if data_dir is None else data_dir.resolve() / PLAN_DIRECTORY

    # ---- preview ---------------------------------------------------------------------------

    def preview(
        self,
        *,
        clock: datetime,
        older_than_days: int = DEFAULT_OLDER_THAN_DAYS,
        connection: Connection | None = None,
    ) -> DatabaseRetentionPreview:
        """Measure a prune read-only. ``connection`` may be a read-only connection (0.7.78:
        the original measurement used ``mode=ro`` and ``PRAGMA query_only``)."""

        days = _validated_days(older_than_days)
        moment = _as_utc(clock)
        cutoff = moment - timedelta(days=days)
        if connection is not None:
            return self._preview(connection, moment, days, cutoff)
        with self._session_factory() as session:
            return self._preview(session.connection(), moment, days, cutoff)

    def _preview(
        self, connection: Connection, clock: datetime, days: int, cutoff: datetime
    ) -> DatabaseRetentionPreview:
        superseded = _superseded_runs(connection, cutoff)
        protection = _Protection()
        _protect(connection, protection, research=bool(superseded))
        outcome = _classify(connection, sorted(superseded), protection)
        reasons = {reason: 0 for reason in KEEP_REASONS}
        for run_reasons in outcome.reasons.values():
            for reason in run_reasons:
                reasons[reason] += 1
        expired, expired_bytes = _expired_cache(connection, clock)
        runs_total = int(
            connection.execute(text("SELECT count(*) FROM identification_runs")).scalar_one()
        )
        removed = tuple(sorted(outcome.remove))
        thinned = tuple(sorted(outcome.thin))
        return DatabaseRetentionPreview(
            clock=clock,
            older_than_days=days,
            research_cutoff=cutoff,
            runs_total=runs_total,
            runs_superseded=len(superseded),
            runs_removed=len(removed),
            runs_thinned=len(thinned),
            runs_kept=reasons,
            removals=(
                *(
                    TableRemoval(table, rows, payload)
                    for table, (rows, payload) in outcome.sizes.items()
                ),
                TableRemoval("provider_cache_entries", expired, expired_bytes),
            ),
            cache_entries_expired=expired,
            cache_expired_bytes=expired_bytes,
            run_ids_sha256=_ids_digest((*removed, *(f"thin:{run}" for run in thinned))),
            database=_file_facts(connection, self._database_path),
            run_ids=removed,
            thin_ids=thinned,
        )

    # ---- plan files -------------------------------------------------------------------------

    def save_plan(self, preview: DatabaseRetentionPreview, preview_id: str) -> Path:
        """Record the previewed runs so execute handles exactly them (and no later ones)."""

        directory = self._required_plan_dir()
        directory.mkdir(parents=True, exist_ok=True)
        self._discard_stale_plans(directory, now=preview.clock)
        path = directory / f"{_validated_preview_id(preview_id)}.json"
        document = {
            "schema": PLAN_SCHEMA,
            "preview_id": preview_id,
            "clock": preview.clock.isoformat(),
            "older_than_days": preview.older_than_days,
            "run_ids_sha256": preview.run_ids_sha256,
            "run_ids": list(preview.run_ids),
            "thin_ids": list(preview.thin_ids),
        }
        temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8", newline="\n") as handle:
                json.dump(document, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    def load_plan(
        self, preview_id: str, *, now: datetime
    ) -> tuple[datetime, int, tuple[str, ...], tuple[str, ...]]:
        """(clock, older_than_days, runs to remove, runs to thin) of a saved plan, refused when
        stale or altered."""

        path = self._required_plan_dir() / f"{_validated_preview_id(preview_id)}.json"
        if not path.is_file() or path.is_symlink():
            raise DatabaseRetentionError(
                "No saved retention plan matches this confirmation; run the preview again."
            )
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            clock = datetime.fromisoformat(document["clock"])
            days = document["older_than_days"]
            run_ids = document["run_ids"]
            thin_ids = document["thin_ids"]
            digest = document["run_ids_sha256"]
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise DatabaseRetentionError("The saved retention plan is invalid.") from exc
        if (
            document.get("schema") != PLAN_SCHEMA
            or document.get("preview_id") != preview_id
            or not isinstance(run_ids, list)
            or not isinstance(thin_ids, list)
            or not all(isinstance(value, str) for value in (*run_ids, *thin_ids))
            or _ids_digest((*run_ids, *(f"thin:{run}" for run in thin_ids))) != digest
            or isinstance(days, bool)
            or not isinstance(days, int)
        ):
            raise DatabaseRetentionError("The saved retention plan is invalid.")
        clock = _as_utc(clock)
        if not clock <= _as_utc(now) < clock + PLAN_LIFETIME:
            raise DatabaseRetentionError(
                "The retention plan is out of date; run the preview again."
            )
        return clock, _validated_days(days), tuple(run_ids), tuple(thin_ids)

    def discard_plan(self, preview_id: str) -> None:
        path = self._required_plan_dir() / f"{_validated_preview_id(preview_id)}.json"
        path.unlink(missing_ok=True)

    def _required_plan_dir(self) -> Path:
        if self._plan_dir is None:
            raise DatabaseRetentionError("Retention plans need the application data folder.")
        return self._plan_dir

    @staticmethod
    def _discard_stale_plans(directory: Path, *, now: datetime) -> None:
        for path in directory.glob("*.json"):
            try:
                modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            except OSError:
                continue
            if modified < now - PLAN_LIFETIME - timedelta(days=1):
                path.unlink(missing_ok=True)

    # ---- execute ----------------------------------------------------------------------------

    def execute(
        self,
        *,
        clock: datetime,
        older_than_days: int,
        run_ids: Sequence[str],
        plan_id: str,
        thin_ids: Sequence[str] = (),
        progress: Callable[[int, int, str], None] | None = None,
        now: Callable[[], datetime] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> DatabaseRetentionResult:
        """Handle the planned runs that are still eligible, then the expired cache entries.

        A planned run is removed or thinned only as today's rules decide, never more than the
        plan said: a run the plan thinned is never removed. Each batch is one transaction that
        checks every rule again against the journals and decisions as they are then.

        ``progress(done, total, phase)`` (0.7.81) is called when each phase starts and after
        each of its transactions: :data:`PHASE_RESEARCH` counts the planned runs handled,
        :data:`PHASE_CACHE` the expired cache entries removed.
        """

        days = _validated_days(older_than_days)
        plan = _validated_preview_id(plan_id)
        moment = _as_utc(clock)
        cutoff = moment - timedelta(days=days)
        planned_remove = set(run_ids)
        planned = tuple(dict.fromkeys((*run_ids, *thin_ids)))
        clock_now = now or (lambda: datetime.now(UTC))
        protection = _Protection()
        with self._session_factory() as session:
            # Each recording's newest result and the alias windows only move to newer rows,
            # never into a planned run, so what they protect now stays protected (conservative);
            # recordings that become current later are added batch by batch.
            _protect(session.connection(), protection, research=bool(planned))
        totals = {table: [0, 0] for table in _RESEARCH_TABLES}
        removed_runs = thinned_runs = 0
        if progress is not None:
            progress(0, len(planned), PHASE_RESEARCH)
        stopped = False
        for start in range(0, len(planned), DELETE_BATCH_RUNS):
            # 0.8.22: a stop is honoured between two batches (each its own transaction).
            if is_cancelled is not None and is_cancelled():
                stopped = True
                break
            batch = planned[start : start + DELETE_BATCH_RUNS]
            with self._session_factory.begin() as session:
                connection = session.connection()
                _refresh_protection(connection, protection)
                still = _superseded_runs(connection, cutoff, among=batch)
                outcome = _classify(connection, sorted(still), protection)
                remove = sorted(run for run in outcome.remove if run in planned_remove)
                # A planned removal the rules now only thin is thinned; a run the plan thinned
                # but the rules would now remove is only thinned too.
                thin = dict(outcome.thin)
                for run in outcome.remove:
                    if run not in planned_remove:
                        thin[run] = _deletable_results(connection, run, protection)
                if remove or thin:
                    for table, (rows, payload) in _delete(
                        connection,
                        remove=remove,
                        thin=thin,
                        plan_id=plan,
                        pruned_at=clock_now(),
                    ).items():
                        totals[table][0] += rows
                        totals[table][1] += payload
                removed_runs += len(remove)
                thinned_runs += len(thin)
            if progress is not None:
                progress(min(start + len(batch), len(planned)), len(planned), PHASE_RESEARCH)
        cache_rows, cache_bytes = (
            (0, 0) if stopped else self._delete_expired_cache(moment, progress)
        )
        return DatabaseRetentionResult(
            stopped=stopped,
            runs_removed=removed_runs,
            runs_thinned=thinned_runs,
            runs_kept_since_preview=len(planned) - removed_runs - thinned_runs,
            removals=(
                *(TableRemoval(table, rows, payload) for table, (rows, payload) in totals.items()),
                TableRemoval("provider_cache_entries", cache_rows, cache_bytes),
            ),
            cache_entries_removed=cache_rows,
            cache_bytes_removed=cache_bytes,
        )

    def _delete_expired_cache(
        self, clock: datetime, progress: Callable[[int, int, str], None] | None = None
    ) -> tuple[int, int]:
        """Remove the entries expired at ``clock``, ``CACHE_DELETE_BATCH`` per transaction.

        0.7.81: each deleted entry makes SQLite look for lookup jobs naming it (``ON DELETE SET
        NULL``); migration 0070 indexes ``provider_lookup_jobs.cache_entry_id``, so that is one
        index probe instead of a scan of every job (with nearly 500,000 jobs, about 10,000
        entries took 1.5 hours before). Each batch continues after the last id the previous one
        removed instead of reading the table from its start again; an entry before it cannot
        newly expire at ``clock`` (a refreshed entry expires later).
        """

        bound = _sql_time(clock)
        rows = 0
        payload = 0
        after = 0
        total = 0
        if progress is not None:
            with self._session_factory() as session:
                total = int(
                    session.connection()
                    .execute(
                        text(
                            "SELECT count(*) FROM provider_cache_entries "
                            "WHERE expires_at IS NOT NULL AND expires_at <= :bound " + _KEPT_CACHE  # nosec B608
                        ),
                        {"bound": bound, **_KEPT_VALUES},
                    )
                    .scalar_one()
                )
            progress(0, total, PHASE_CACHE)
        while True:
            with self._session_factory.begin() as session:
                connection = session.connection()
                chosen = connection.execute(
                    text(
                        "SELECT id, octet_length(provider) + octet_length(cache_key) + "  # nosec B608
                        "octet_length(payload) FROM provider_cache_entries "
                        "WHERE id > :after AND expires_at IS NOT NULL AND expires_at <= :bound "
                        + _KEPT_CACHE
                        + " ORDER BY id LIMIT :limit"
                    ),
                    {"after": after, "bound": bound, "limit": CACHE_DELETE_BATCH, **_KEPT_VALUES},
                ).all()
                if not chosen:
                    return rows, payload
                for chunk in _chunks([int(row[0]) for row in chosen], 500):
                    names, values = _bind_list("entry", chunk)
                    connection.execute(
                        text(
                            f"DELETE FROM provider_cache_entries WHERE id IN ({names}) "  # nosec B608 # bound placeholders only
                            "AND expires_at IS NOT NULL AND expires_at <= :bound " + _KEPT_CACHE
                        ),
                        {**values, "bound": bound, **_KEPT_VALUES},
                    )
                rows += len(chosen)
                payload += sum(int(row[1] or 0) for row in chosen)
                after = int(chosen[-1][0])
            if progress is not None:
                progress(rows, max(total, rows), PHASE_CACHE)

    # ---- compaction --------------------------------------------------------------------------

    def compact(
        self,
        target: Path,
        *,
        replace: bool = False,
        disk_usage: Callable[[Path], Any] = shutil.disk_usage,
    ) -> CompactedCopyReceipt:
        """Write a compacted, verified copy of the live database with ``VACUUM INTO``.

        Refused before anything is written when the target is the live database (or one of
        its sidecars), exists (unless ``replace``), is a link or a folder, or when its volume
        has less free space than the used pages plus a margin.

        0.7.83: a target folder that does not exist is created (with its parents, as
        ``maintenance.database.backup`` does; ``created_folders`` names them) after the
        free-space check, which measures the nearest existing folder; a copy that then fails
        removes the folders it created again (when empty). A target on a network (UNC) path or
        a mapped drive validates (SQLite URIs keep the server in the path), and a filesystem
        without hard links uses a no-replace rename or a verified copy through an exclusive open.
        """

        from beatneat.application.database_maintenance import (
            DatabaseMaintenanceError,
            _validate_database,
            publish_new_file,
            require_created_copy,
            reserve_database_copy,
        )
        from beatneat.application.filesystem_safety import discard_created_file

        if self._database_path is None or not self._database_path.is_file():
            raise DatabaseRetentionError("The application database is not initialized.")
        live = self._database_path
        destination = target.expanduser().absolute()
        forbidden = {live, live.with_name(live.name + "-wal"), live.with_name(live.name + "-shm")}
        resolved = destination.resolve(strict=False)
        if resolved in forbidden or destination in forbidden:
            raise DatabaseRetentionError("The compacted copy must not replace the live database.")
        if destination.is_symlink() or (destination.exists() and not destination.is_file()):
            raise DatabaseRetentionError("The compacted-copy target is a link or a folder.")
        if destination.exists() and not replace:
            raise DatabaseRetentionError("The compacted-copy target already exists.")
        parent = destination.parent
        existing = _nearest_existing_folder(parent)
        if existing is None:
            raise DatabaseRetentionError(
                f"The compacted-copy folder {parent} cannot be created: a file is in the way "
                "or no part of its path exists. Nothing was written."
            )
        facts = _sqlite_file_facts(live)
        required = int(facts.used_bytes * COMPACT_FREE_SPACE_FACTOR) + (
            COMPACT_FREE_SPACE_MARGIN_BYTES
        )
        free = int(disk_usage(existing).free)
        if free < required:
            raise DatabaseRetentionError(
                f"The target volume has {free:,} bytes free; the compacted copy needs up to "
                f"{required:,} (the database's used pages plus a margin). Nothing was written."
            )
        created = _create_folders(parent, existing)
        temporary = parent / f".{destination.name}.{uuid4().hex}.tmp"
        completed = False
        reserved = None
        try:
            reserved = reserve_database_copy(temporary)
            with closing(sqlite_library.connect(live)) as source:
                register_sqlite_validation_functions(source)
                source.execute("VACUUM INTO ?", (str(temporary),))
            try:
                receipt = _validate_database(temporary)
            except DatabaseMaintenanceError as exc:
                raise DatabaseRetentionError(
                    "The compacted copy failed its integrity or schema check."
                ) from exc
            require_created_copy(temporary, reserved)
            if replace:
                os.replace(temporary, destination)
            else:
                try:
                    publish_new_file(temporary, destination)
                except FileExistsError as exc:
                    raise DatabaseRetentionError(
                        "The compacted-copy target appeared while the copy was written; "
                        "nothing was replaced."
                    ) from exc
            completed = True
        except sqlite_library.error_types(OSError) as exc:
            raise DatabaseRetentionError(
                f"The compacted copy could not be written ({type(exc).__name__}: {exc})."
            ) from exc
        finally:
            if reserved is not None:
                discard_created_file(temporary, reserved)
            if not completed:
                _remove_created_folders(created)
        return CompactedCopyReceipt(
            path=destination,
            size_bytes=receipt.size_bytes,
            sha256=receipt.sha256,
            schema_revision=receipt.schema_revision,
            source_bytes=facts.file_bytes,
            required_free_bytes=required,
            free_bytes_before=free,
            created_folders=tuple(created),
        )


def _nearest_existing_folder(folder: Path) -> Path | None:
    """``folder`` or its closest ancestor that is an existing folder (``None`` when a file or a
    link is in the way, or nothing of the path exists)."""

    for candidate in (folder, *folder.parents):
        if candidate.is_symlink():
            return None
        if candidate.is_dir():
            return candidate
        if candidate.exists():
            return None
    return None


def _create_folders(folder: Path, existing: Path) -> list[Path]:
    """Create the folders from ``existing`` (exclusive) down to ``folder``; the ones created."""

    chain = [folder, *folder.parents]
    missing = chain[: chain.index(existing)]
    created: list[Path] = []
    try:
        for candidate in reversed(missing):
            candidate.mkdir()
            created.append(candidate)
    except OSError as exc:
        _remove_created_folders(created)
        raise DatabaseRetentionError(
            f"The compacted-copy folder {folder} could not be created ({exc}). Nothing was written."
        ) from exc
    return created


def _remove_created_folders(created: Sequence[Path]) -> None:
    """Remove the folders a failed copy created, innermost first, while they are empty."""

    for candidate in reversed(created):
        try:
            candidate.rmdir()
        except OSError:
            return


# ---- the rules -----------------------------------------------------------------------------


def _protect(connection: Connection, protection: _Protection, *, research: bool) -> None:
    """Collect every protection (``research``: also the row-level ones, which scan results)."""

    _collect_references(connection, protection)
    if not research:
        return
    protection.newest_rows = _newest_recording_rows(connection)
    protection.alias_since = str(
        connection.execute(
            text("SELECT coalesce(max(created_at), '') FROM identification_runs")
        ).scalar_one()
    )
    recordings = _alias_recordings(connection)
    protection.alias_recordings = recordings
    protection.alias_rows = _alias_window_rows(connection, recordings)


def _refresh_protection(connection: Connection, protection: _Protection) -> None:
    """Inside a delete transaction: journal rows and current recordings added since the start."""

    _collect_references(connection, protection)
    if not protection.alias_since:
        return
    added = {
        str(row[0])
        for row in connection.execute(
            text(
                "SELECT DISTINCT candidate.provider_recording_id FROM identification_runs AS run "
                "JOIN inventory_records AS inventory "
                "ON inventory.current_identification_run_id = run.id "
                "JOIN identification_candidates AS candidate "
                "ON candidate.identification_run_id = run.id "
                "WHERE run.created_at >= :since AND candidate.provider_recording_id IS NOT NULL "
                "UNION SELECT DISTINCT provider_recording_id FROM identification_candidates "
                "WHERE status = 'applied' AND provider_recording_id IS NOT NULL"
            ),
            {"since": protection.alias_since},
        )
    } - protection.alias_recordings
    if added:
        protection.alias_recordings |= added
        protection.alias_rows |= _alias_window_rows(connection, added)


def _collect_references(connection: Connection, protection: _Protection) -> None:
    """Add the ids every journal and decision table names above its last mark."""

    for source, statement in _REFERENCE_SOURCES.items():
        mark = protection.marks.get(source, 0)
        highest = mark
        for row_id, candidate_id, run_id in connection.execute(text(statement), {"mark": mark}):
            highest = max(highest, int(row_id))
            if isinstance(candidate_id, str) and candidate_id:
                protection.candidates.add(candidate_id)
            if isinstance(run_id, str) and run_id:
                protection.runs.add(run_id)
        protection.marks[source] = highest
    # The reviewed-cover retries (Settings store) name candidates too; read whole each time.
    raw = connection.execute(
        text("SELECT value FROM app_settings WHERE key = :key"),
        {"key": REVIEWED_COVER_RETRIES_KEY},
    ).scalar_one_or_none()
    protection.candidates.update(_cover_retry_candidates(raw))


def _cover_retry_candidates(raw: object) -> set[str]:
    if not isinstance(raw, str):
        return set()
    try:
        document = json.loads(raw)
    except ValueError:
        return set()
    items = document.get("items") if isinstance(document, dict) else None
    if not isinstance(items, list):
        return set()
    return {
        str(item["candidate_id"])
        for item in items
        if isinstance(item, dict) and isinstance(item.get("candidate_id"), str)
    }


_RUN_COLUMNS: Final = (
    "SELECT id, inventory_record_id, status, completed_at IS NOT NULL, created_at "
    "FROM identification_runs"
)


def _superseded_runs(
    connection: Connection, cutoff: datetime, *, among: Sequence[str] | None = None
) -> set[str]:
    """Terminal, non-current runs created before ``cutoff`` that a newer run of the same file
    follows (``among``: only those runs, reading just their files' runs)."""

    if among is None:
        rows = connection.execute(text(_RUN_COLUMNS)).all()
        current = {
            str(row[0])
            for row in connection.execute(
                text(
                    "SELECT current_identification_run_id FROM inventory_records "
                    "WHERE current_identification_run_id IS NOT NULL"
                )
            )
        }
    else:
        records: set[int] = set()
        for chunk in _chunks(list(among), 500):
            names, values = _bind_list("run", chunk)
            records.update(
                int(row[0])
                for row in connection.execute(
                    text(
                        "SELECT DISTINCT inventory_record_id FROM identification_runs "
                        f"WHERE id IN ({names})"  # nosec B608 # bound placeholders only
                    ),
                    values,
                )
            )
        rows = []
        current = set()
        for record_chunk in _chunks(sorted(records), 500):
            names, values = _bind_list("record", record_chunk)
            rows.extend(
                connection.execute(
                    text(f"{_RUN_COLUMNS} WHERE inventory_record_id IN ({names})"),  # nosec B608
                    values,
                ).all()
            )
            current.update(
                str(row[0])
                for row in connection.execute(
                    text(
                        "SELECT current_identification_run_id FROM inventory_records "
                        f"WHERE id IN ({names}) "  # nosec B608 # bound placeholders only
                        "AND current_identification_run_id IS NOT NULL"
                    ),
                    values,
                )
            )
    latest: dict[int, str] = {}
    for _run_id, record_id, _status, _completed, created_at in rows:
        moment = str(created_at)
        if moment > latest.get(int(record_id), ""):
            latest[int(record_id)] = moment
    bound = _sql_time(cutoff)
    wanted = None if among is None else set(among)
    return {
        str(run_id)
        for run_id, record_id, status, completed, created_at in rows
        if (wanted is None or run_id in wanted)
        and status not in {"queued", "running"}
        and completed
        and str(created_at) < bound
        and str(run_id) not in current
        and str(created_at) < latest[int(record_id)]
    }


def _newest_recording_rows(connection: Connection) -> set[str]:
    """The id of each recording's newest stored MusicBrainz ``recording`` result: the newest
    retrieval time, then the newest run, then the highest id (rows a cache hit copied share a
    retrieval time and a payload, so any of them answers the newest-payload fallback)."""

    newest: dict[str, tuple[str, str, str]] = {}
    # One sequential scan: most rows are MusicBrainz's, so the (provider, external_id) index
    # would only add a random lookup per row.
    for row_id, external_id, retrieved_at, created_at in connection.execute(
        text(
            "SELECT result.id, result.external_id, result.retrieved_at, run.created_at "
            "FROM provider_results AS result NOT INDEXED "
            "JOIN identification_runs AS run ON run.id = result.identification_run_id "
            "WHERE result.provider = 'musicbrainz' AND result.result_kind = 'recording'"
        )
    ):
        key = (str(retrieved_at), str(created_at), str(row_id))
        held = newest.get(str(external_id))
        if held is None or key > held:
            newest[str(external_id)] = key
    return {row_id for _retrieved, _created, row_id in newest.values()}


def _alias_recordings(connection: Connection) -> set[str]:
    """Recordings a current run's candidate or an applied candidate names (a superset of the
    alias check's subject, the current top candidate's recording)."""

    return {
        str(row[0])
        for row in connection.execute(
            text(
                "SELECT DISTINCT candidate.provider_recording_id "
                "FROM inventory_records AS inventory JOIN identification_candidates AS candidate "
                "ON candidate.identification_run_id = inventory.current_identification_run_id "
                "WHERE candidate.provider_recording_id IS NOT NULL "
                "UNION SELECT DISTINCT provider_recording_id FROM identification_candidates "
                "WHERE status = 'applied' AND provider_recording_id IS NOT NULL"
            )
        )
    }


def _alias_window_rows(connection: Connection, recordings: Iterable[str]) -> set[str]:
    """The ids inside each recording's newest-``ALIAS_WINDOW`` window (ties at its edge kept)."""

    ordered = sorted(recordings)
    if not ordered:
        return set()
    providers = [
        str(row[0])
        for row in connection.execute(text("SELECT DISTINCT provider FROM provider_results"))
    ]
    if not providers:
        return set()
    provider_names, provider_values = _bind_list("provider", providers)
    kept: set[str] = set()
    for chunk in _chunks(ordered, 400):
        names, values = _bind_list("recording", chunk)
        stamps: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for row_id, external_id, retrieved_at in connection.execute(
            text(
                "SELECT id, external_id, retrieved_at FROM provider_results "
                f"WHERE provider IN ({provider_names}) AND external_id IN ({names}) "  # nosec B608
                "AND result_kind IN ('recording', 'recording_search_hit')"
            ),
            {**provider_values, **values},
        ):
            stamps[str(external_id)].append((str(retrieved_at), str(row_id)))
        for rows in stamps.values():
            rows.sort(reverse=True)
            edge = rows[min(ALIAS_WINDOW, len(rows)) - 1][0]
            kept.update(row_id for retrieved_at, row_id in rows if retrieved_at >= edge)
    return kept


def _classify(
    connection: Connection, runs: Sequence[str], protection: _Protection
) -> _Classification:
    """Kept whole, thinned or removed, for each superseded run, with what that deletes."""

    outcome = _Classification()

    def keep(run_id: str, reason: str) -> None:
        listed = outcome.reasons.setdefault(run_id, [])
        if reason not in listed:
            listed.append(reason)

    for chunk in _chunks(list(runs), 500):
        names, values = _bind_list("run", chunk)
        fingerprints = {
            str(row[0]): int(row[1])
            for row in connection.execute(
                text(
                    f"SELECT id, fingerprint_id FROM identification_runs WHERE id IN ({names})"  # nosec B608 # bound placeholders only
                ),
                values,
            )
        }
        current_fingerprints: set[int] = set()
        for fingerprint_chunk in _chunks(sorted(set(fingerprints.values())), 500):
            fingerprint_names, fingerprint_values = _bind_list("fingerprint", fingerprint_chunk)
            current_fingerprints.update(
                int(row[0])
                for row in connection.execute(
                    text(
                        "SELECT DISTINCT current_fingerprint_id FROM inventory_records "
                        f"WHERE current_fingerprint_id IN ({fingerprint_names})"  # nosec B608
                    ),
                    fingerprint_values,
                )
            )
        for run_id in chunk:
            if run_id in protection.runs:
                keep(run_id, "referenced_run")
        candidate_rows: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for (
            run_id,
            candidate_id,
            status,
            provider,
            recording_confidence,
            release_confidence,
            has_album,
            version_marker,
            run_status,
            recording_id,
            candidate_bytes,
            evidence_rows,
            evidence_bytes,
        ) in connection.execute(
            text(
                "SELECT candidate.identification_run_id, candidate.id, candidate.status, "
                "candidate.provider, coalesce(candidate.recording_confidence_score, "
                "candidate.confidence_score), candidate.release_confidence_score, "
                "candidate.album IS NOT NULL AND length(trim(candidate.album)) > 0, "
                "instr(candidate.query_summary, :live) > 0 "
                "OR instr(candidate.query_summary, :remix) > 0, run.status, "
                "candidate.provider_recording_id, octet_length(candidate.title) + "
                "octet_length(candidate.artist) + coalesce(octet_length(candidate.album), 0) + "
                "octet_length(candidate.query_summary) + "
                "coalesce(octet_length(candidate.source_url), 0) + "
                "coalesce(octet_length(candidate.why_json), 0), "
                "(SELECT count(*) FROM candidate_evidence AS evidence "
                " WHERE evidence.candidate_id = candidate.id), "
                "(SELECT coalesce(sum(octet_length(evidence.summary) + "
                " coalesce(octet_length(evidence.source_url), 0)), 0) "
                " FROM candidate_evidence AS evidence WHERE evidence.candidate_id = candidate.id) "
                "FROM identification_candidates AS candidate "
                "JOIN identification_runs AS run ON run.id = candidate.identification_run_id "
                f"WHERE candidate.identification_run_id IN ({names})"  # nosec B608 # bound placeholders
            ),
            {**values, "live": LIVE_SOURCE_MARKER, "remix": REMIX_SOURCE_MARKER},
        ):
            run_id = str(run_id)
            sizes = candidate_rows[run_id]
            sizes[0] += 1
            sizes[1] += int(candidate_bytes or 0)
            candidate_rows[f"evidence:{run_id}"][0] += int(evidence_rows or 0)
            candidate_rows[f"evidence:{run_id}"][1] += int(evidence_bytes or 0)
            if status in {"selected", "applied"}:
                keep(run_id, "selected_or_applied")
            if candidate_id in protection.candidates:
                keep(run_id, "referenced_candidate")
            if version_marker:
                keep(run_id, "version_marker")
            if (
                run_status == "completed"
                and fingerprints.get(run_id) in current_fingerprints
                and status in {"proposed", "selected", "applied"}
                and provider in REUSABLE_PROVIDERS
                and (recording_confidence or 0.0) >= REUSABLE_RECORDING_CONFIDENCE
                and (release_confidence or 0.0) >= REUSABLE_RELEASE_CONFIDENCE
                and has_album
            ):
                keep(run_id, "reusable_evidence")
            if recording_id is not None and str(recording_id) in protection.alias_recordings:
                keep(run_id, "alias_evidence")
        deletable: dict[str, list[tuple[str, int]]] = defaultdict(list)
        all_results: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for row_id, run_id, provider, kind, payload_bytes in connection.execute(
            text(
                "SELECT id, identification_run_id, provider, result_kind, octet_length(payload) "
                f"FROM provider_results WHERE identification_run_id IN ({names})"  # nosec B608
            ),
            values,
        ):
            run_id = str(run_id)
            row_id = str(row_id)
            all_results[run_id][0] += 1
            all_results[run_id][1] += int(payload_bytes or 0)
            if provider == "acoustid" and kind == "fingerprint_match":
                keep(run_id, "fingerprint_match")
            elif row_id in protection.newest_rows:
                keep(run_id, "newest_recording")
            elif row_id in protection.alias_rows:
                keep(run_id, "alias_evidence")
            else:
                deletable[run_id].append((row_id, int(payload_bytes or 0)))
        attempts = {
            str(row[0]): (int(row[1]), int(row[2]))
            for row in connection.execute(
                text(
                    "SELECT identification_run_id, count(*), "
                    "coalesce(sum(coalesce(octet_length(error), 0)), 0) "
                    f"FROM provider_lookup_attempts WHERE identification_run_id IN ({names}) "  # nosec B608
                    "GROUP BY identification_run_id"
                ),
                values,
            )
        }
        summaries = {
            str(row[0]): int(row[1])
            for row in connection.execute(
                text(
                    "SELECT id, coalesce(octet_length(summary), 0) FROM identification_runs "
                    f"WHERE id IN ({names})"  # nosec B608 # bound placeholders only
                ),
                values,
            )
        }
        for run_id in chunk:
            reasons = set(outcome.reasons.get(run_id, ()))
            attempt_rows, attempt_bytes = attempts.get(run_id, (0, 0))
            if reasons & set(WHOLE_RUN_REASONS):
                continue
            if reasons:
                rows = deletable.get(run_id, [])
                if not rows and not attempt_rows:
                    continue
                outcome.thin[run_id] = tuple(row_id for row_id, _bytes in rows)
                outcome.sizes["provider_results"][0] += len(rows)
                outcome.sizes["provider_results"][1] += sum(size for _id, size in rows)
            else:
                outcome.remove.append(run_id)
                for table, (count, size) in (
                    ("identification_runs", (1, summaries.get(run_id, 0))),
                    ("identification_candidates", tuple(candidate_rows.get(run_id, (0, 0)))),
                    ("candidate_evidence", tuple(candidate_rows.get(f"evidence:{run_id}", (0, 0)))),
                    ("provider_results", tuple(all_results.get(run_id, (0, 0)))),
                ):
                    outcome.sizes[table][0] += count
                    outcome.sizes[table][1] += size
            outcome.sizes["provider_lookup_attempts"][0] += attempt_rows
            outcome.sizes["provider_lookup_attempts"][1] += attempt_bytes
    return outcome


def _deletable_results(
    connection: Connection, run_id: str, protection: _Protection
) -> tuple[str, ...]:
    """A run's provider results no row-level rule protects (for thinning it)."""

    return tuple(
        str(row_id)
        for row_id, provider, kind in connection.execute(
            text(
                "SELECT id, provider, result_kind FROM provider_results "
                "WHERE identification_run_id = :run"
            ),
            {"run": run_id},
        )
        if not (provider == "acoustid" and kind == "fingerprint_match")
        and str(row_id) not in protection.newest_rows
        and str(row_id) not in protection.alias_rows
    )


_REMOVE_STATEMENTS: Final = (
    "DELETE FROM candidate_evidence WHERE candidate_id IN (SELECT id FROM "
    "identification_candidates WHERE identification_run_id IN ({names}))",
    "DELETE FROM identification_candidates WHERE identification_run_id IN ({names})",
    "DELETE FROM provider_results WHERE identification_run_id IN ({names})",
    "DELETE FROM provider_lookup_attempts WHERE identification_run_id IN ({names})",
    "DELETE FROM identification_runs WHERE id IN ({names})",
)
_REMOVAL_QUERIES: Final = (
    (
        "candidate_evidence",
        "SELECT count(*), coalesce(sum(octet_length(evidence.summary) + "
        "coalesce(octet_length(evidence.source_url), 0)), 0) FROM candidate_evidence AS evidence "
        "JOIN identification_candidates AS candidate ON candidate.id = evidence.candidate_id "
        "WHERE candidate.identification_run_id IN ({names})",
    ),
    (
        "identification_candidates",
        "SELECT count(*), coalesce(sum(octet_length(title) + octet_length(artist) + "
        "coalesce(octet_length(album), 0) + octet_length(query_summary) + "
        "coalesce(octet_length(source_url), 0) + coalesce(octet_length(why_json), 0)), 0) "
        "FROM identification_candidates "
        "WHERE identification_run_id IN ({names})",
    ),
    (
        "provider_results",
        "SELECT count(*), coalesce(sum(octet_length(payload)), 0) FROM provider_results "
        "WHERE identification_run_id IN ({names})",
    ),
    (
        "provider_lookup_attempts",
        "SELECT count(*), coalesce(sum(coalesce(octet_length(error), 0)), 0) "
        "FROM provider_lookup_attempts WHERE identification_run_id IN ({names})",
    ),
    (
        "identification_runs",
        "SELECT count(*), coalesce(sum(coalesce(octet_length(summary), 0)), 0) "
        "FROM identification_runs WHERE id IN ({names})",
    ),
)


def _log(
    connection: Connection,
    runs: Sequence[str],
    action: RetentionAction,
    *,
    plan_id: str,
    pruned_at: datetime,
) -> None:
    """Record the runs in ``research_retention_log`` (its guard checks the core rules again);
    a run already logged with that action is not logged twice."""

    for chunk in _chunks(list(runs), 500):
        names, values = _bind_list("run", chunk)
        connection.execute(
            text(
                "INSERT INTO research_retention_log (run_id, action, inventory_record_id, "
                "run_created_at, plan_id, pruned_at) SELECT run.id, :action, "
                "run.inventory_record_id, run.created_at, :plan, :pruned "
                f"FROM identification_runs AS run WHERE run.id IN ({names}) "  # nosec B608 # bound placeholders
                "AND NOT EXISTS (SELECT 1 FROM research_retention_log AS logged "
                "WHERE logged.run_id = run.id AND logged.action = :action) ORDER BY run.id"
            ),
            {**values, "action": action, "plan": plan_id, "pruned": _sql_time(pruned_at)},
        )


def _delete(
    connection: Connection,
    *,
    remove: Sequence[str],
    thin: Mapping[str, Sequence[str]],
    plan_id: str,
    pruned_at: datetime,
) -> dict[str, tuple[int, int]]:
    """Log and delete; the research history guards let only logged runs' rows go."""

    sizes = {table: [0, 0] for table in _RESEARCH_TABLES}
    if remove:
        names, values = _bind_list("run", remove)
        for table, statement in _REMOVAL_QUERIES:
            rows, payload = connection.execute(text(statement.format(names=names)), values).one()
            sizes[table][0] += int(rows)
            sizes[table][1] += int(payload)
        _log(connection, remove, "removed", plan_id=plan_id, pruned_at=pruned_at)
        for statement in _REMOVE_STATEMENTS:
            connection.execute(text(statement.format(names=names)), values)
    if thin:
        _log(connection, sorted(thin), "thinned", plan_id=plan_id, pruned_at=pruned_at)
        names, values = _bind_list("run", sorted(thin))
        rows, payload = connection.execute(
            text(
                "SELECT count(*), coalesce(sum(coalesce(octet_length(error), 0)), 0) "
                f"FROM provider_lookup_attempts WHERE identification_run_id IN ({names})"  # nosec B608
            ),
            values,
        ).one()
        sizes["provider_lookup_attempts"][0] += int(rows)
        sizes["provider_lookup_attempts"][1] += int(payload)
        connection.execute(
            text(
                f"DELETE FROM provider_lookup_attempts WHERE identification_run_id IN ({names})"  # nosec B608 # bound placeholders
            ),
            values,
        )
        doomed = [row_id for rows_of_run in thin.values() for row_id in rows_of_run]
        for chunk in _chunks(doomed, 500):
            row_names, row_values = _bind_list("result", chunk)
            rows, payload = connection.execute(
                text(
                    "SELECT count(*), coalesce(sum(octet_length(payload)), 0) FROM "
                    f"provider_results WHERE id IN ({row_names})"  # nosec B608 # bound placeholders
                ),
                row_values,
            ).one()
            sizes["provider_results"][0] += int(rows)
            sizes["provider_results"][1] += int(payload)
            connection.execute(
                text(
                    f"DELETE FROM provider_results WHERE id IN ({row_names}) "  # nosec B608
                    "AND NOT (provider = 'acoustid' AND result_kind = 'fingerprint_match')"
                ),
                row_values,
            )
    return {table: (rows, payload) for table, (rows, payload) in sizes.items()}


def _expired_cache(connection: Connection, clock: datetime) -> tuple[int, int]:
    count, payload = connection.execute(
        text(
            "SELECT count(*), coalesce(sum(octet_length(provider) + octet_length(cache_key) + "
            "octet_length(payload)), 0) FROM provider_cache_entries "
            "WHERE expires_at IS NOT NULL AND expires_at <= :bound " + _KEPT_CACHE  # nosec B608
        ),
        {"bound": _sql_time(clock), **_KEPT_VALUES},
    ).one()
    return int(count), int(payload)


def _file_facts(connection: Connection, database_path: Path | None) -> DatabaseFileFacts | None:
    page_size = int(connection.exec_driver_sql("PRAGMA page_size").scalar_one())
    page_count = int(connection.exec_driver_sql("PRAGMA page_count").scalar_one())
    freelist = int(connection.exec_driver_sql("PRAGMA freelist_count").scalar_one())
    if database_path is None:
        return DatabaseFileFacts("", page_size * page_count, 0, page_size, page_count, freelist)
    wal = database_path.with_name(database_path.name + "-wal")
    return DatabaseFileFacts(
        path=str(database_path),
        file_bytes=_size(database_path),
        wal_bytes=_size(wal),
        page_size=page_size,
        page_count=page_count,
        freelist_count=freelist,
    )


def _sqlite_file_facts(path: Path) -> DatabaseFileFacts:
    with closing(
        sqlite_library.connect(sqlite_file_uri(path, mode="ro"), uri=True, timeout=5.0)
    ) as raw:
        page_size = int(raw.execute("PRAGMA page_size").fetchone()[0])
        page_count = int(raw.execute("PRAGMA page_count").fetchone()[0])
        freelist = int(raw.execute("PRAGMA freelist_count").fetchone()[0])
    return DatabaseFileFacts(
        path=str(path),
        file_bytes=_size(path),
        wal_bytes=_size(path.with_name(path.name + "-wal")),
        page_size=page_size,
        page_count=page_count,
        freelist_count=freelist,
    )


# ---- helpers -------------------------------------------------------------------------------


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _validated_days(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 3650:
        raise ValueError("older_than_days must be a whole number of days between 1 and 3650.")
    return value


def _validated_preview_id(value: str) -> str:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise DatabaseRetentionError("A retention confirmation is 64 lowercase hex digits.")
    return value


def _ids_digest(ids: Iterable[str]) -> str:
    digest = hashlib.sha256()
    for value in sorted(ids):
        digest.update(value.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _sql_time(value: datetime) -> str:
    """The text SQLAlchemy stores for a UTC timestamp, for comparisons in SQL."""

    return _as_utc(value).replace(tzinfo=None).isoformat(sep=" ")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _chunks[T](values: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def _bind_list(prefix: str, values: Sequence[object]) -> tuple[str, dict[str, object]]:
    names = [f"{prefix}{index}" for index in range(len(values))]
    return ", ".join(f":{name}" for name in names), dict(zip(names, values, strict=True))


__all__ = [
    "DEFAULT_OLDER_THAN_DAYS",
    "KEEP_REASONS",
    "PHASE_CACHE",
    "PHASE_RESEARCH",
    "ROW_REASONS",
    "WHOLE_RUN_REASONS",
    "CompactedCopyReceipt",
    "DatabaseFileFacts",
    "DatabaseRetentionError",
    "DatabaseRetentionPreview",
    "DatabaseRetentionResult",
    "DatabaseRetentionService",
    "TableRemoval",
]
