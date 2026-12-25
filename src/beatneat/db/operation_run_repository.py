"""Durable asynchronous operation runs (0.7.78, migration ``0067_operation_runs``).

One row per run (``operations.runs.submit``) and one per item of the run (its paths). The
statuses and their legal transitions are :data:`TRANSITIONS`; the triggers of migration
``0067_operation_runs`` enforce the same, refuse any change to a finished run or its items and
allow only a finished run to be deleted (the retention setting). Every write here is one short
transaction; the caller (``automation/runs.py``) never calls it while it holds another write
transaction, and retries it when SQLite reports the database busy (:func:`retry_when_busy`).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import OperationalError

from beatneat.process_alive import program_still_runs

if TYPE_CHECKING:
    from .browser_apply_repository import BrowserApplyConsentRepository

type RunStatus = Literal[
    "queued", "running", "paused", "completed", "failed", "cancelled", "interrupted"
]
type ItemState = Literal["pending", "running", "completed", "failed", "skipped"]

STATUSES: Final[frozenset[str]] = frozenset(
    {"queued", "running", "paused", "completed", "failed", "cancelled", "interrupted"}
)
TERMINAL_STATUSES: Final[frozenset[str]] = frozenset(
    {"completed", "failed", "cancelled", "interrupted"}
)
# Statuses of a run some process is executing (or about to): interrupted when that process ends.
ACTIVE_STATUSES: Final[frozenset[str]] = frozenset({"queued", "running"})
# The transports of the automation server's runs (the desktop's own are ``desktop``).
SERVER_TRANSPORTS: Final[frozenset[str]] = frozenset(
    {"http", "mcp", "schedule", "browser_review", "desktop_review"}
)
ITEM_STATES: Final[frozenset[str]] = frozenset(
    {"pending", "running", "completed", "failed", "skipped"}
)
CONTROLS: Final[frozenset[str]] = frozenset({"pause", "cancel", "drain"})
# 0.8.64 review (migration 0172): who may be named as asking a stored Pause (``pause_origin``).
PAUSE_ORIGINS: Final[frozenset[str]] = frozenset({"user", "schedule_window", "schedule_disabled"})
# (from, to): the legal status changes (the migration's operation_runs_update_guard agrees).
TRANSITIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {
        ("queued", "queued"),
        ("paused", "queued"),
        ("queued", "running"),
        ("running", "running"),
        ("queued", "paused"),
        ("running", "paused"),
        ("paused", "paused"),
        ("running", "completed"),
        ("queued", "failed"),
        ("running", "failed"),
        ("queued", "cancelled"),
        ("running", "cancelled"),
        ("paused", "cancelled"),
        ("queued", "interrupted"),
        ("running", "interrupted"),
    }
)
FIRST_STATUSES: Final[frozenset[str]] = frozenset({"queued", "running"})
MAX_DOCUMENT_BYTES: Final = 33_554_432
MAX_ARGUMENTS_BYTES: Final = 16_777_216
MAX_DETAIL_BYTES: Final = 65_536
MAX_PROGRESS_BYTES: Final = 1_048_576
# ``cancel_paused`` without a new result keeps the stored one.
_KEEP_RESULT: Final = object()


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def dumps(document: object) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, default=str)


def _loads(value: object, default: Any) -> Any:
    if not isinstance(value, str):
        return default
    try:
        return json.loads(value)
    except ValueError:
        return default


def is_busy(error: BaseException) -> bool:
    """SQLite reported another connection's write (``database is locked`` / busy)."""

    message = str(getattr(error, "orig", error) or error).casefold()
    return isinstance(error, OperationalError) and ("locked" in message or "busy" in message)


def retry_when_busy[T](
    call: Callable[[], T],
    *,
    attempts: int = 20,
    delay_seconds: float = 0.25,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run one short write transaction again while SQLite reports the database busy.

    The engine already waits up to 60 s for the writer slot (``busy_timeout``); this covers a
    write that still found it taken, with a growing pause (at most 5 s) between the attempts.
    """

    pause = max(0.0, delay_seconds)
    for attempt in range(1, max(1, attempts) + 1):
        try:
            return call()
        except OperationalError as error:
            if not is_busy(error) or attempt >= attempts:
                raise
            sleep(pause)
            pause = min(5.0, pause * 2 or 0.25)
    raise AssertionError("unreachable")  # pragma: no cover


@dataclass(frozen=True, slots=True)
class RunRow:
    """One stored run."""

    run_id: str
    operation: str
    lane: str | None
    status: str
    transport: str
    arguments: dict[str, Any]
    control: str | None
    progress: dict[str, Any]
    result: Any
    error: dict[str, Any] | None
    segments: list[Any]
    segment: int
    item_count: int
    owner: str | None
    owner_process_id: int | None
    stop_reason: str | None
    submitted_at: str
    started_at: str | None
    finished_at: str | None
    updated_at: str
    # 0.8.64 review: who asked the Pause in ``control`` (``user``, ``schedule_window`` or
    # ``schedule_disabled``; None with a Pause: the user's).
    pause_origin: str | None = None

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


@dataclass(frozen=True, slots=True)
class RunCard:
    """A bounded Home summary. Arguments, paths, and results are not loaded.

    0.8.59 (Home's Running and next): where it runs (``transport``), a Pause or Cancel it was
    asked for and has not reached yet (``control``), why a paused run stopped (``stop_reason``),
    when it finished (Done today), and its pages (``steps_done`` of ``steps_total``) when a run
    counts its work finer than its items (a removal's files inside its batches). ``name``,
    ``unit`` and the controls are filled by ``application.home_status`` (plain words, and what
    Pause, Continue and Cancel can do now; 0.8.61: ``can_stop`` is a deprecated copy of
    ``can_pause``).
    """

    run_id: str
    operation: str
    status: str
    done: int | None
    total: int | None
    estimated_seconds: float | None
    updated_at: str
    transport: str = ""
    control: str | None = None
    stop_reason: str | None = None
    finished_at: str | None = None
    steps_done: int | None = None
    steps_total: int | None = None
    name: str = ""
    unit: str = ""
    writes: bool = False
    can_pause: bool = False
    can_stop: bool = False
    can_continue: bool = False
    continue_needs_preview: bool = False
    can_cancel: bool = False
    # 0.8.64 review (T1013d): who asked the Pause the run holds (an interrupted run keeps the
    # user's it never reached), and what Home says beside it: what a running run waits for
    # ("2 reads still finishing"), or why a paused one waits ("Paused by you; ...",
    # ``application.home_status``).
    pause_origin: str | None = None
    note: str = ""


# A run's pages: its items when it counts its work finer than them (each item spans several of
# its units) and has between these many items.
_MIN_STEPS: Final = 2
_MAX_STEPS: Final = 60


def _card(
    run_id: str,
    operation: str,
    status: str,
    raw_progress: object,
    updated_at: str,
    *,
    transport: str = "",
    control: str | None = None,
    stop_reason: str | None = None,
    finished_at: str | None = None,
    pause_origin: str | None = None,
) -> RunCard:
    progress = _loads(raw_progress, {})
    if not isinstance(progress, dict):
        progress = {}
    waiting = progress.get("waiting_for")
    note = ""
    if status in ACTIVE_STATUSES and isinstance(waiting, dict):
        message = waiting.get("message")
        note = message[:200] if isinstance(message, str) else ""
    done, total = progress.get("done"), progress.get("total")
    finished = sum(
        value
        for key in ("items_completed", "items_failed")
        if type(value := progress.get(key)) is int
    )
    items = progress.get("items_total")
    if type(done) is not int or type(total) is not int or total <= 0:
        done, total = finished, items
    eta = progress.get("eta_seconds")
    steps_done: int | None = None
    steps_total: int | None = None
    if (
        progress.get("unit") == "position"
        and type(items) is int
        and _MIN_STEPS <= items <= _MAX_STEPS
        and type(total) is int
        and total > items
    ):
        steps_done, steps_total = min(finished, items), items
    return RunCard(
        run_id,
        operation,
        status,
        max(0, done) if type(done) is int else None,
        total if type(total) is int and total > 0 else None,
        float(eta)
        if isinstance(eta, int | float)
        and not isinstance(eta, bool)
        and eta >= 0
        and status == "running"
        else None,
        updated_at,
        transport=transport,
        control=control,
        stop_reason=stop_reason,
        finished_at=finished_at,
        steps_done=steps_done,
        steps_total=steps_total,
        pause_origin=pause_origin,
        note=note,
    )


def _card_pause_origin(control: object, stored: object, status: str) -> str | None:
    """T1013d: who asked the Pause a run holds (the user's when unnamed); an interrupted run
    keeps the user's it never reached."""

    if control == "pause":
        return "user" if stored is None else str(stored)
    return "user" if status == "interrupted" and stored == "user" else None


@dataclass(frozen=True, slots=True)
class ItemRow:
    """One item of a run."""

    index: int
    item: str
    state: str
    stage: str | None
    outcome: str | None
    detail: dict[str, Any] | None
    segment: int
    updated_at: str

    def document(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "item": self.item,
            "state": self.state,
            "stage": self.stage,
            "outcome": self.outcome,
            "detail": self.detail,
            "segment": self.segment,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class ItemUpdate:
    """A new state of one item (``None`` fields keep what is stored)."""

    index: int
    state: str
    stage: str | None = None
    outcome: str | None = None
    detail: Mapping[str, Any] | None = None


_INSERT_COLUMNS = (
    "run_id, operation, lane, status, transport, arguments_document, control, "
    "progress_document, result_document, error_document, segments_document, segment, "
    "item_count, owner, owner_process_id, stop_reason, submitted_at, started_at, finished_at, "
    "updated_at"
)
# 0.8.64 review: ``pause_origin`` (migration 0172) is read, never named by an insert (a new run has
# no Pause asked).
_RUN_COLUMNS = f"{_INSERT_COLUMNS}, pause_origin"
_UPDATABLE = frozenset(
    {
        "status",
        "control",
        "pause_origin",
        "progress",
        "result",
        "error",
        "segments",
        "segment",
        "owner",
        "owner_process_id",
        "stop_reason",
        "started_at",
        "finished_at",
        "arguments",
        "lane",
    }
)
_DOCUMENT_COLUMNS = {
    "progress": "progress_document",
    "result": "result_document",
    "error": "error_document",
    "segments": "segments_document",
    "arguments": "arguments_document",
}


def _run_row(row: Any) -> RunRow:
    return RunRow(
        run_id=str(row[0]),
        operation=str(row[1]),
        lane=None if row[2] is None else str(row[2]),
        status=str(row[3]),
        transport=str(row[4]),
        arguments=_loads(row[5], {}),
        control=None if row[6] is None else str(row[6]),
        progress=_loads(row[7], {}),
        result=_loads(row[8], None),
        error=_loads(row[9], None),
        segments=_loads(row[10], []),
        segment=int(row[11]),
        item_count=int(row[12]),
        owner=None if row[13] is None else str(row[13]),
        owner_process_id=None if row[14] is None else int(row[14]),
        stop_reason=None if row[15] is None else str(row[15]),
        submitted_at=str(row[16]),
        started_at=None if row[17] is None else str(row[17]),
        finished_at=None if row[18] is None else str(row[18]),
        updated_at=str(row[19]),
        pause_origin=None if row[20] is None else str(row[20]),
    )


def _bounded(document: str, maximum: int, what: str) -> str:
    if len(document.encode("utf-8")) > maximum:
        raise ValueError(f"The run's {what} exceeds {maximum:,} bytes.")
    return document


class OperationRunRepository:
    """Read and write runs on one connection (the caller owns the transaction)."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    @property
    def browser_apply_consents(self) -> BrowserApplyConsentRepository:
        from .browser_apply_repository import BrowserApplyConsentRepository

        return BrowserApplyConsentRepository(self._connection)

    @property
    def connection(self) -> Connection:
        """The transaction that owns this operation-run change."""

        return self._connection

    # ---- writes -------------------------------------------------------------------------------
    def insert(
        self,
        *,
        run_id: str,
        operation: str,
        lane: str | None,
        status: str,
        transport: str,
        arguments: Mapping[str, Any],
        items: Sequence[str],
        owner: str | None,
        owner_process_id: int | None,
        progress: Mapping[str, Any] | None = None,
        now: str | None = None,
        continues: str | None = None,
    ) -> bool:
        """Store a new run (and its items); True when it was stored.

        0.8.61: ``continues`` names the interrupted run this one continues (or cancels): the
        run is stored only while no other run continues it yet, decided by one statement
        that holds SQLite's write lock (two Continues, or a Continue and a Cancel, never both
        claim the same interrupted run). False if another claim came first, the parent no
        longer exists for this operation or a Cancel was stored in the meantime. The new
        run's ``progress`` names ``resumed_from``, which the next claim reads.
        """

        if status not in FIRST_STATUSES:
            raise ValueError(f"A run starts queued or running, not {status}.")
        if continues is not None and dict(progress or {}).get("resumed_from") != continues:
            raise ValueError("A run that continues another names it as resumed_from.")
        stamp = now or utc_now()
        values = {
            "run_id": run_id,
            "operation": operation,
            "lane": lane,
            "status": status,
            "transport": transport,
            "arguments": _bounded(dumps(dict(arguments)), MAX_ARGUMENTS_BYTES, "arguments"),
            "progress": _bounded(dumps(dict(progress or {})), MAX_PROGRESS_BYTES, "progress"),
            "item_count": len(items),
            "owner": owner,
            "owner_process_id": owner_process_id,
            "now": stamp,
            "started_at": stamp if status == "running" else None,
        }
        row_values = (
            ":run_id, :operation, :lane, :status, :transport, :arguments, NULL, :progress, NULL, "
            "NULL, '[]', 1, :item_count, :owner, :owner_process_id, NULL, :now, :started_at, "
            "NULL, :now"
        )
        if continues is None:
            self._connection.execute(
                text(f"INSERT INTO operation_runs ({_INSERT_COLUMNS}) VALUES ({row_values})"),  # nosec B608 # fixed columns
                values,
            )
        else:
            # Continue and Cancel share one claim. Seek directly past the parent by rowid
            # even if the clock moved back between submissions. The operation index is
            # ordered by submission time and cannot serve this insertion-order range.
            stored = self._connection.execute(
                text(
                    f"INSERT INTO operation_runs ({_INSERT_COLUMNS}) SELECT {row_values} "  # nosec B608 # fixed columns
                    "FROM operation_runs AS parent "
                    "WHERE parent.run_id = :continues AND parent.operation = :operation "
                    "AND parent.status != 'cancelled' AND parent.control IS NOT 'cancel' "
                    "AND NOT EXISTS (SELECT 1 FROM operation_runs AS child NOT INDEXED "
                    "WHERE child.rowid > parent.rowid AND child.operation = :operation "
                    "AND json_extract(child.progress_document, '$.resumed_from') = :continues)"
                ),
                {**values, "continues": continues},
            ).rowcount
            if not stored:
                return False
        if items:
            self._connection.execute(
                text(
                    "INSERT INTO operation_run_items (run_id, item_index, item, state, stage, "
                    "outcome, detail_document, segment, updated_at) VALUES (:run_id, :index, "
                    ":item, 'pending', NULL, NULL, NULL, 1, :now)"
                ),
                [
                    {"run_id": run_id, "index": index, "item": item, "now": stamp}
                    for index, item in enumerate(items)
                ],
            )
        return True

    def update(self, run_id: str, *, now: str | None = None, **fields: Any) -> None:
        """Change the named fields (``progress``, ``result`` ... are documents)."""

        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"Unknown run fields: {', '.join(sorted(unknown))}")
        if "status" in fields and fields["status"] not in STATUSES:
            raise ValueError(f"Unknown run status: {fields['status']}")
        if fields.get("control") is not None and fields["control"] not in CONTROLS:
            raise ValueError(f"Unknown run control: {fields['control']}")
        if "control" in fields and fields["control"] is None:
            # 0.8.64 review: a request cleared takes its origin with it.
            fields.setdefault("pause_origin", None)
        if fields.get("pause_origin") is not None and fields["pause_origin"] not in PAUSE_ORIGINS:
            raise ValueError(f"Unknown pause origin: {fields['pause_origin']}")
        assignments = ["updated_at = :updated_at"]
        values: dict[str, Any] = {"run_id": run_id, "updated_at": now or utc_now()}
        for name, value in fields.items():
            column = _DOCUMENT_COLUMNS.get(name, name)
            if name in _DOCUMENT_COLUMNS and value is not None:
                maximum = {
                    "progress": MAX_PROGRESS_BYTES,
                    "arguments": MAX_ARGUMENTS_BYTES,
                    "error": MAX_PROGRESS_BYTES,
                }.get(name, MAX_DOCUMENT_BYTES)
                value = _bounded(dumps(value), maximum, name)
            assignments.append(f"{column} = :{name}")
            values[name] = value
        changed = self._connection.execute(
            # The assignments name only _UPDATABLE columns; every value is a bound parameter.
            text(f"UPDATE operation_runs SET {', '.join(assignments)} WHERE run_id = :run_id"),  # nosec B608
            values,
        ).rowcount
        if not changed:
            raise LookupError(f"Unknown operation run: {run_id}")

    def record_start_if_queued(self, run_id: str, started_at: str) -> None:
        """Publish a durably admitted run's start before its first terminal write."""
        self._connection.execute(
            text(
                "UPDATE operation_runs SET status = 'running', started_at = :started_at "
                "WHERE run_id = :run_id AND status = 'queued'"
            ),
            {"run_id": run_id, "started_at": started_at},
        )

    def claim_paused(
        self,
        run_id: str,
        *,
        segment: int,
        now: str | None = None,
        stop_reasons: Collection[str | None] | None = None,
    ) -> bool:
        """0.7.92: take a paused run's ``segment`` for its resume: ``paused`` becomes
        ``queued`` in the next segment.

        False when the run is no longer that paused segment (another resume or a cancel came
        first); then nothing changed. The caller writes the rest of the resumed segment in the
        same transaction. ``stop_reasons`` (0.8.64 review, T1013d: a schedule's Continue): the
        segment must also have paused for one of them.
        """

        values: dict[str, Any] = {
            "run_id": run_id,
            "segment": int(segment),
            "next": int(segment) + 1,
            "now": now or utc_now(),
        }
        reasons = ""
        if stop_reasons is not None:
            chosen = sorted(stop_reasons, key=lambda reason: (reason is None, reason or ""))
            if not chosen:
                return False
            names = [f"reason_{index}" for index in range(len(chosen))]
            values.update(zip(names, chosen, strict=True))
            # Bound parameters only; ``IS`` matches a missing stop reason too.
            reasons = " AND (" + " OR ".join(f"stop_reason IS :{name}" for name in names) + ")"
        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET status = 'queued', segment = :next, "
                "updated_at = :now "
                "WHERE run_id = :run_id AND status = 'paused' AND segment = :segment"
                f"{reasons}"  # nosec B608 # named placeholders only
            ),
            values,
        ).rowcount
        return bool(changed)

    def request_full_speed(self, run_id: str, *, operation: str, now: str | None = None) -> bool:
        """0.9.7: a person's request, from any process, that the queued or running run
        ``run_id`` of ``operation`` (the background BPM, key and mood tag read) go on at full
        speed: ``_full_speed`` in its stored arguments, read by the process that runs it between
        chunks (and kept by its Continue). False when it is no longer queued or running."""

        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET arguments_document = "
                "json_set(arguments_document, '$._full_speed', json('true')), updated_at = :now "
                "WHERE run_id = :run_id AND operation = :operation "
                "AND status IN ('queued', 'running')"
            ),
            {"run_id": run_id, "operation": operation, "now": now or utc_now()},
        ).rowcount
        return bool(changed)

    def full_speed_requested(self, run_id: str) -> bool:
        """0.9.7: whether :meth:`request_full_speed` was asked for ``run_id``."""

        value = self._connection.execute(
            text(
                "SELECT json_type(arguments_document, '$._full_speed') FROM operation_runs "
                "WHERE run_id = :run_id"
            ),
            {"run_id": run_id},
        ).scalar()
        return value == "true"

    def take_schedule_pause(
        self, run_id: str, *, segment: int, segments: Any, now: str | None = None
    ) -> bool:
        """0.8.64 review (T1013d): the user's Pause of a run its schedule paused: the paused
        ``segment``'s stop reason becomes the user's (``paused``; ``segments`` its records with
        the last one's changed the same way). False when the run is no longer that segment
        paused by its schedule."""

        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET stop_reason = 'paused', "
                "segments_document = :segments, updated_at = :now "
                "WHERE run_id = :run_id AND status = 'paused' AND segment = :segment "
                "AND stop_reason IN ('schedule_window', 'schedule_disabled')"
            ),
            {
                "run_id": run_id,
                "segment": int(segment),
                "segments": _bounded(dumps(segments), MAX_DOCUMENT_BYTES, "segments"),
                "now": now or utc_now(),
            },
        ).rowcount
        return bool(changed)

    def claim_paused_cancellation(self, run_id: str, *, segment: int, now: str) -> bool:
        """Hold the paused segment while discarding its operation-specific checkpoint."""

        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET updated_at = :now WHERE run_id = :run_id "
                "AND status = 'paused' AND segment = :segment"
            ),
            {"run_id": run_id, "segment": segment, "now": now},
        ).rowcount
        return bool(changed)

    def cancel_paused(
        self, run_id: str, *, segment: int, now: str, result: Any = _KEEP_RESULT
    ) -> bool:
        """End this exact paused segment while preserving item results and receipts.

        0.8.61: ``result`` replaces the stored result in the same statement (Cancel drops the
        run's saved position); left out, the result is kept."""

        if result is _KEEP_RESULT:
            changed = self._connection.execute(
                text(
                    "UPDATE operation_runs SET status = 'cancelled', stop_reason = 'cancelled', "
                    "finished_at = :now, updated_at = :now, control = NULL, pause_origin = NULL "
                    "WHERE run_id = :run_id AND status = 'paused' AND segment = :segment"
                ),
                {"run_id": run_id, "segment": segment, "now": now},
            ).rowcount
            return bool(changed)
        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET status = 'cancelled', stop_reason = 'cancelled', "
                "result_document = :result, "
                "finished_at = :now, updated_at = :now, control = NULL, pause_origin = NULL "
                "WHERE run_id = :run_id AND status = 'paused' AND segment = :segment"
            ),
            {
                "run_id": run_id,
                "segment": segment,
                "now": now,
                "result": None
                if result is None
                else _bounded(dumps(result), MAX_DOCUMENT_BYTES, "result"),
            },
        ).rowcount
        return bool(changed)

    def continuation_of(self, row: RunRow) -> tuple[str, bool] | None:
        """0.8.61: the run that continued ``row`` and whether it is the record of its Cancel
        (``cancelled_from``); None when no run continued it."""

        return self._continuation(row.operation, row.run_id)

    def _continuation(self, operation: str, run_id: str) -> tuple[str, bool] | None:
        """Find the first claim by insertion order, using the same identity as insert."""

        found = self._connection.execute(
            text(
                "SELECT run_id, json_extract(progress_document, '$.cancelled_from') "
                "FROM operation_runs NOT INDEXED "
                "WHERE rowid > (SELECT rowid FROM operation_runs "
                "WHERE run_id = :run_id AND operation = :operation) "
                "AND operation = :operation "
                "AND json_extract(progress_document, '$.resumed_from') = :run_id "
                "ORDER BY rowid LIMIT 1"
            ),
            {"operation": operation, "run_id": run_id},
        ).first()
        if found is None:
            return None
        return str(found[0]), found[1] == run_id

    def _continued(self, runs: Sequence[tuple[str, str, int]]) -> set[str]:
        """The runs among ``(run_id, operation, rowid)`` that a later run of the same operation
        continued (as ``_continuation``), found in one scan from the earliest of them."""

        if not runs:
            return set()
        found = self._connection.execute(
            text(
                "SELECT json_extract(progress_document, '$.resumed_from'), operation, rowid "
                "FROM operation_runs NOT INDEXED WHERE rowid > :first "
                "AND operation IN :operations "
                "AND json_extract(progress_document, '$.resumed_from') IN :run_ids"
            ).bindparams(
                bindparam("operations", expanding=True), bindparam("run_ids", expanding=True)
            ),
            {
                "first": min(rowid for _, _, rowid in runs),
                "operations": sorted({operation for _, operation, _ in runs}),
                "run_ids": [run_id for run_id, _, _ in runs],
            },
        ).all()
        latest: dict[tuple[str, str], int] = {}
        for origin, operation, rowid in found:
            key = (str(origin), str(operation))
            latest[key] = max(latest.get(key, 0), int(rowid))
        return {
            run_id
            for run_id, operation, rowid in runs
            if latest.get((run_id, operation), 0) > rowid
        }

    def request_control(
        self,
        run_id: str,
        control: str,
        *,
        segment: int,
        now: str | None = None,
        origin: str | None = None,
    ) -> bool:
        """0.8.61: store a Pause or Cancel for the process that runs this exact segment.

        A Cancel replaces a Pause (or a drain's pause) not applied yet; a Pause never replaces
        a stored Cancel or another request, except (0.8.64 review) the user's Pause replaces the
        schedule's. ``origin`` is who asks a Pause (``user``, the default, ``schedule_window``
        or ``schedule_disabled``), kept in ``pause_origin``. False when nothing changed: the run
        is no longer queued or running in ``segment``, or a request that wins is stored already.
        """

        if control not in {"pause", "cancel"}:
            raise ValueError(f"Unknown run control: {control}")
        asked = None if control == "cancel" else origin or "user"
        if asked is not None and asked not in PAUSE_ORIGINS:
            raise ValueError(f"Unknown pause origin: {asked}")
        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET control = :control, pause_origin = :origin, "
                "updated_at = :now "
                "WHERE run_id = :run_id AND segment = :segment "
                "AND status IN ('queued', 'running') "
                "AND (control IS NULL OR (:control = 'cancel' AND control != 'cancel') "
                "OR (:origin = 'user' AND control = 'pause' "
                "AND pause_origin IN ('schedule_window', 'schedule_disabled')))"
            ),
            {
                "run_id": run_id,
                "control": control,
                "origin": asked,
                "segment": int(segment),
                "now": now or utc_now(),
            },
        ).rowcount
        return bool(changed)

    def claim_pause(self, run_id: str, *, segment: int, now: str | None = None) -> bool:
        """0.8.61: whether the process running ``segment`` may end it paused: False when a
        Cancel was stored for it (Cancel wins over a Pause not finished yet).

        Its first statement takes SQLite's write lock, so a Cancel stored by another process
        cannot land between this check and the paused segment written after it in the same
        transaction.
        """

        touched = self._connection.execute(
            text(
                "UPDATE operation_runs SET updated_at = :now WHERE run_id = :run_id "
                "AND segment = :segment AND (control IS NULL OR control != 'cancel')"
            ),
            {"run_id": run_id, "segment": int(segment), "now": now or utc_now()},
        ).rowcount
        if touched:
            return True
        stored = self._connection.execute(
            text(
                "SELECT control FROM operation_runs WHERE run_id = :run_id AND segment = :segment"
            ),
            {"run_id": run_id, "segment": int(segment)},
        ).first()
        return stored is None or stored[0] != "cancel"

    def lease_row(self) -> tuple[str, str, str] | None:
        """0.8.64 review (T1013e): the writer lease row (its holder, heartbeat and acquisition
        time), None when no process holds a writer lease."""

        row = self._connection.execute(
            text("SELECT holder, heartbeat_at, acquired_at FROM writer_leases WHERE id = 1")
        ).first()
        return None if row is None else (str(row[0]), str(row[1]), str(row[2]))

    def lease_holder_locked(self) -> str | None:
        """T1013e: the writer lease's holder, read after a write that changes nothing has taken
        SQLite's write lock (``automation/writer_permit``'s fence), so no other process can take
        the lease over before this transaction ends. None: no writer lease is in use."""

        self._connection.execute(text("UPDATE writer_leases SET holder = holder WHERE id = 1"))
        row = self._connection.execute(
            text("SELECT holder FROM writer_leases WHERE id = 1")
        ).first()
        return None if row is None else str(row[0])

    def stored_pause_origin(self, run_id: str, *, segment: int) -> str | None:
        """0.8.64 review: who asked the Pause stored for ``segment``: ``user``,
        ``schedule_window``, ``schedule_disabled`` or (a drain's) ``drain``; None when no Pause
        is stored for it (none, a Cancel, or another segment)."""

        stored = self._connection.execute(
            text(
                "SELECT control, pause_origin FROM operation_runs "
                "WHERE run_id = :run_id AND segment = :segment"
            ),
            {"run_id": run_id, "segment": int(segment)},
        ).first()
        if stored is None or stored[0] not in {"pause", "drain"}:
            return None
        if stored[0] == "drain":
            return "drain"
        return "user" if stored[1] is None else str(stored[1])

    def update_items(
        self, run_id: str, updates: Iterable[ItemUpdate], *, segment: int, now: str | None = None
    ) -> int:
        """Store items' new states; returns how many rows changed."""

        stamp = now or utc_now()
        rows = []
        for update in updates:
            if update.state not in ITEM_STATES:
                raise ValueError(f"Unknown item state: {update.state}")
            detail = None
            if update.detail is not None:
                detail = _bounded(dumps(dict(update.detail)), MAX_DETAIL_BYTES, "item detail")
            rows.append(
                {
                    "run_id": run_id,
                    "index": update.index,
                    "state": update.state,
                    "stage": None if update.stage is None else update.stage[:64],
                    "outcome": None if update.outcome is None else update.outcome[:128],
                    "detail": detail,
                    "segment": segment,
                    "now": stamp,
                }
            )
        if not rows:
            return 0
        result = self._connection.execute(
            text(
                "UPDATE operation_run_items SET state = :state, "
                "stage = COALESCE(:stage, stage), outcome = COALESCE(:outcome, outcome), "
                "detail_document = COALESCE(:detail, detail_document), segment = :segment, "
                "updated_at = :now WHERE run_id = :run_id AND item_index = :index"
            ),
            rows,
        )
        return int(result.rowcount or 0)

    def reset_items(
        self, run_id: str, indexes: Iterable[int], *, segment: int, now: str | None = None
    ) -> None:
        """Mark items pending again for a resumed segment (their last outcome is kept)."""

        stamp = now or utc_now()
        rows = [
            {"run_id": run_id, "index": int(index), "segment": segment, "now": stamp}
            for index in indexes
        ]
        if rows:
            self._connection.execute(
                text(
                    "UPDATE operation_run_items SET state = 'pending', segment = :segment, "
                    "updated_at = :now WHERE run_id = :run_id AND item_index = :index"
                ),
                rows,
            )

    def persist_interrupted_checkpoint(self, row: RunRow) -> bool:
        """End an unchanged checkpoint-only run, honouring a stored Cancel.

        Match the observed control too. A Cancel can arrive on the same clock tick
        as an observation used to start a Continue.
        """

        stamp = utc_now()
        changed = self._connection.execute(
            text(
                "UPDATE operation_runs SET "
                "status = CASE WHEN control = 'cancel' THEN 'cancelled' ELSE 'interrupted' END, "
                "stop_reason = CASE WHEN control = 'cancel' THEN 'cancelled' "
                "ELSE 'process_ended' END, "
                "finished_at = :now, updated_at = :now, control = NULL, "
                # T1013d: a Pause of the user's it never reached is kept (the schedule leaves
                # the run for their Continue).
                "pause_origin = CASE WHEN control = 'pause' "
                "AND coalesce(pause_origin, 'user') = 'user' THEN 'user' ELSE NULL END "
                "WHERE run_id = :run_id AND status = :status AND status IN ('queued', 'running') "
                "AND owner IS :owner AND owner_process_id IS :pid AND segment = :segment "
                "AND updated_at = :observed_at AND control IS :control AND item_count = 0"
            ),
            {
                "run_id": row.run_id,
                "status": row.status,
                "owner": row.owner,
                "pid": row.owner_process_id,
                "segment": row.segment,
                "observed_at": row.updated_at,
                "control": row.control,
                "now": stamp,
            },
        ).rowcount
        return bool(changed)

    def interrupt_segment(
        self,
        run_id: str,
        *,
        segment: int,
        reason: str,
        user_pause: bool = False,
        cancel: bool = False,
        now: str | None = None,
    ) -> str | None:
        """0.8.64 review (T1013g, T1013h): end this segment of a queued or running run
        ``interrupted`` (its running items skipped), as :meth:`mark_interrupted` does for an
        ended program's; ``cancelled`` instead when ``cancel`` (a Cancel asked in memory) or a
        Cancel is stored for it. A Pause of the user's stored for it, or ``user_pause`` (one
        asked in memory), is kept (``pause_origin`` ``user``) by an interrupted end. The status
        written, or None when the run is no longer on that segment or active."""

        stamp = now or utc_now()
        values = {
            "run_id": run_id,
            "segment": segment,
            "reason": reason,
            "user_pause": bool(user_pause),
            "cancel": bool(cancel),
            "now": stamp,
        }
        # The items first: those of a finished run never change.
        self._connection.execute(
            text(
                "UPDATE operation_run_items SET state = 'skipped', updated_at = :now "
                "WHERE run_id = :run_id AND state = 'running' AND EXISTS (SELECT 1 FROM "
                "operation_runs AS run WHERE run.run_id = :run_id AND run.segment = :segment "
                "AND run.status IN ('queued','running'))"
            ),
            values,
        )
        written = self._connection.execute(
            text(
                "UPDATE operation_runs SET "
                "status = CASE WHEN :cancel OR control = 'cancel' THEN 'cancelled' "
                "ELSE 'interrupted' END, "
                "stop_reason = CASE WHEN :cancel OR control = 'cancel' THEN 'cancelled' "
                "ELSE :reason END, "
                "result_document = CASE WHEN (:cancel OR control = 'cancel') "
                "AND json_type(result_document, '$.checkpoint') IS NOT NULL THEN "
                "nullif(json_remove(result_document, '$.checkpoint'), '{}') "
                "ELSE result_document END, "
                "finished_at = :now, updated_at = :now, "
                "pause_origin = CASE WHEN :cancel OR control = 'cancel' THEN NULL "
                "WHEN :user_pause OR (control = 'pause' "
                "AND coalesce(pause_origin, 'user') = 'user') THEN 'user' ELSE NULL END, "
                "control = NULL "
                "WHERE run_id = :run_id AND segment = :segment "
                "AND status IN ('queued','running') RETURNING status"
            ),
            values,
        ).first()
        return None if written is None else str(written[0])

    def claim_abandoned_cancellations(self, *, keep_owner: str) -> dict[str, str]:
        """Claim abandoned Cancels before preparing receipts in the recovery transaction.

        Take SQLite's write lock even with no matches. No new Cancel can then land
        between this lookup and mark_interrupted without its operation's cleanup.
        """

        rows = self._connection.execute(
            text(
                "UPDATE operation_runs SET updated_at = :now "
                "WHERE status IN ('queued','running') AND control = 'cancel' "
                "AND owner IS NOT :keep RETURNING run_id, operation"
            ),
            {"keep": keep_owner, "now": utc_now()},
        )
        return {str(run_id): str(operation) for run_id, operation in rows}

    def mark_interrupted(
        self, *, keep_owner: str | None, reason: str = "process_ended", now: str | None = None
    ) -> list[str]:
        """End abandoned runs, reporting only interruptions, not stored cancellations."""

        stamp = now or utc_now()
        rows = self._connection.execute(
            text(
                "SELECT run_id, segment FROM operation_runs WHERE status IN ('queued','running') "
                "AND (:keep IS NULL OR owner IS NULL OR owner != :keep)"
            ),
            {"keep": keep_owner},
        ).all()
        run_ids: list[str] = []
        for run_id, segment in rows:
            status = self.interrupt_segment(run_id, segment=segment, reason=reason, now=stamp)
            if status == "interrupted":
                run_ids.append(run_id)
        return run_ids

    def prune_finished(self, *, finished_before: str, limit: int = 500) -> int:
        """Delete up to ``limit`` finished runs (and their items) finished before the cutoff."""

        rows = self._connection.execute(
            text(
                "SELECT run_id FROM operation_runs WHERE finished_at IS NOT NULL "
                "AND finished_at < :cutoff AND status IN "
                "('completed','failed','cancelled','interrupted') "
                "ORDER BY finished_at LIMIT :limit"
            ),
            {"cutoff": finished_before, "limit": max(1, int(limit))},
        ).all()
        removed = 0
        for row in rows:
            removed += int(
                self._connection.execute(
                    text("DELETE FROM operation_runs WHERE run_id = :run_id"),
                    {"run_id": str(row[0])},
                ).rowcount
                or 0
            )
        return removed

    # ---- reads --------------------------------------------------------------------------------
    def completed_review_apply(
        self, operation: str, matches: Callable[[str], bool], *, recent: bool
    ) -> bool:
        """Has another desktop run of this Apply saved a receipt for the same confirmation?

        The ordinary path inspects only recent confirmations via the operation index. Read
        a receipt only for a match. Look farther back for a known race or to explain a
        refusal, never to authorize a write.
        """

        rows = self._connection.execute(
            text(
                "SELECT run_id, json_extract(arguments_document, '$.confirmation_id') "
                "FROM operation_runs INDEXED BY ix_operation_run_operation "
                "WHERE operation = :operation AND transport = 'desktop_review' "
                "AND status = 'completed' ORDER BY submitted_at DESC LIMIT :limit"
            ),
            {"operation": operation, "limit": 16 if recent else -1},
        )
        for run_id, confirmation in rows:
            if not isinstance(confirmation, str) or not matches(confirmation):
                continue
            receipt = self._connection.execute(
                text(
                    "SELECT json_extract(result_document, '$.operation_id') FROM operation_runs "
                    "WHERE run_id = :run_id"
                ),
                {"run_id": run_id},
            ).scalar()
            if isinstance(receipt, str) and receipt:
                return True
        return False

    def get(self, run_id: str) -> RunRow | None:
        row = self._connection.execute(
            text(f"SELECT {_RUN_COLUMNS} FROM operation_runs WHERE run_id = :run_id"),  # nosec B608
            {"run_id": run_id},
        ).first()
        return None if row is None else _run_row(row)

    def items(
        self,
        run_id: str,
        *,
        offset: int = 0,
        limit: int = 1_000,
        states: Iterable[str] | None = None,
    ) -> list[ItemRow]:
        wanted = None if states is None else sorted(set(states))
        clause = ""
        values: dict[str, Any] = {
            "run_id": run_id,
            "offset": max(0, int(offset)),
            "limit": max(0, int(limit)),
        }
        if wanted is not None:
            names = [f":state{index}" for index in range(len(wanted))]
            clause = f" AND state IN ({', '.join(names) or 'NULL'})"
            values.update({f"state{index}": state for index, state in enumerate(wanted)})
        rows = self._connection.execute(
            text(
                "SELECT item_index, item, state, stage, outcome, detail_document, segment, "
                f"updated_at FROM operation_run_items WHERE run_id = :run_id{clause} "  # nosec B608 # bound states
                "ORDER BY item_index LIMIT :limit OFFSET :offset"
            ),
            values,
        ).all()
        return [
            ItemRow(
                index=int(row[0]),
                item=str(row[1]),
                state=str(row[2]),
                stage=None if row[3] is None else str(row[3]),
                outcome=None if row[4] is None else str(row[4]),
                detail=_loads(row[5], None),
                segment=int(row[6]),
                updated_at=str(row[7]),
            )
            for row in rows
        ]

    def item_counts(self, run_id: str) -> dict[str, int]:
        rows = self._connection.execute(
            text(
                "SELECT state, count(*) FROM operation_run_items WHERE run_id = :run_id "
                "GROUP BY state"
            ),
            {"run_id": run_id},
        ).all()
        counts = dict.fromkeys(sorted(ITEM_STATES), 0)
        counts.update({str(state): int(count) for state, count in rows})
        return counts

    def home_run_cards(
        self,
        *,
        interrupted_since: str | None = None,
        process_exists: Callable[[int], bool] | None = None,
        host: str | None = None,
    ) -> tuple[RunCard, ...]:
        """Home's runs (bounded; arguments, paths and results are not read).

        * the automation server's runs (transport ``http``, ``mcp`` or ``schedule``) that are
          queued, running or paused;
        * 0.8.59: paused runs of any transport (a desktop run paused in a window closed since),
          and interrupted ones since ``interrupted_since``: stored as interrupted, or queued or
          running for a process of ``host`` that has ended (``process_exists``), that were not
          continued already (no later run of the operation was resumed from them). A desktop run
          its live window executes is that window's, so it is left out.
        """

        params: dict[str, object] = {}
        interrupted = ""
        if interrupted_since is not None:
            interrupted = " OR (status = 'interrupted' AND updated_at >= :since)"
            params["since"] = interrupted_since
        sql = (
            "SELECT run_id, operation, status, progress_document, updated_at, transport, "
            "control, stop_reason, owner, owner_process_id, pause_origin, rowid "
            "FROM operation_runs WHERE status IN ('running', 'queued', 'paused')"
            f"{interrupted} ORDER BY updated_at DESC, run_id LIMIT 24"  # nosec B608 # fixed clause
        )
        rows = self._connection.execute(text(sql), params).all()
        listed: list[tuple[Any, str]] = []
        certain = 0  # rows that are cards whatever the continuations say
        for row in rows:
            if certain == 12:
                break  # twelve cards are certain: no later row can show
            shown = str(row.status)
            if shown in ACTIVE_STATUSES:
                holder = str(row.owner or "").split(":")[0]
                ended = (
                    interrupted_since is not None
                    and process_exists is not None
                    and host is not None
                    and type(row.owner_process_id) is int
                    and row.owner_process_id > 0
                    and holder.casefold() == host.casefold()
                    and not program_still_runs(row.owner, row.owner_process_id, process_exists)
                )
                if ended:
                    if row.control == "cancel":
                        continue
                    shown = "interrupted"
                elif row.transport not in SERVER_TRANSPORTS:
                    continue
            listed.append((row, shown))
            certain += shown != "interrupted"
        continued = self._continued(
            [
                (row.run_id, row.operation, row.rowid)
                for row, shown in listed
                if shown == "interrupted"
            ]
        )
        cards: list[RunCard] = []
        for (
            run_id,
            operation,
            _status,
            raw_progress,
            updated_at,
            transport,
            control,
            stop_reason,
            _owner,
            _owner_process_id,
            stored_origin,
            _rowid,
        ), shown in listed:
            if shown == "interrupted" and run_id in continued:
                continue
            cards.append(
                _card(
                    run_id,
                    operation,
                    shown,
                    raw_progress,
                    updated_at,
                    transport=transport,
                    control=control,
                    stop_reason=stop_reason,
                    pause_origin=_card_pause_origin(control, stored_origin, shown),
                )
            )
            if len(cards) == 12:
                break
        return tuple(cards)

    def home_failed_nights(self, run_ids: frozenset[str]) -> tuple[RunCard, ...]:
        """The schedule's tracked failures, looked up by their exact retained run IDs."""
        from beatneat.db.tempo_key_batch_repository import (
            CONTINUABLE_MEASUREMENTS,
            measurement_restart_message,
        )

        cards = []
        for run_id in sorted(run_ids):
            row = self._connection.execute(
                text(
                    "SELECT operation, updated_at, transport, progress_document, error_document, "
                    "stop_reason "
                    "FROM operation_runs WHERE run_id = :run_id AND status = 'failed'"
                ),
                {"run_id": run_id},
            ).first()
            if (
                row is None
                or row.operation not in CONTINUABLE_MEASUREMENTS
                or row.stop_reason == "refused"
            ):
                continue
            error = _loads(row.error_document, {})
            message = error.get("message") if isinstance(error, dict) else None
            cards.append(
                replace(
                    _card(
                        run_id,
                        row.operation,
                        "failed",
                        row.progress_document,
                        row.updated_at,
                        transport=row.transport,
                    ),
                    note=message[:300] if isinstance(message, str) else "The measurement failed.",
                    can_continue=isinstance(error, dict) and not measurement_restart_message(error),
                )
            )
        return tuple(cards)

    def home_release_fills(self, visible: Sequence[RunCard]) -> frozenset[str]:
        """Only the display flag of visible tag writes. No paths or arguments leave SQLite."""
        ids = [card.run_id for card in visible if card.operation == "library.tags.batch.apply"]
        if not ids:
            return frozenset()
        return frozenset(
            self._connection.scalars(
                text(
                    "SELECT run_id FROM operation_runs WHERE run_id IN :ids "
                    "AND operation = 'library.tags.batch.apply' "
                    "AND json_type(arguments_document, '$._release_fill') = 'true'"
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": ids},
            )
        )

    def home_done_today(self, since: str, *, limit: int = 3) -> tuple[RunCard, ...]:
        """0.8.59: the newest runs that completed at or after ``since`` (local midnight, as a
        UTC timestamp), any transport; bounded and read through the finished-at index."""

        rows = self._connection.execute(
            text(
                "SELECT run_id, operation, status, progress_document, updated_at, transport, "
                "finished_at FROM operation_runs "
                "WHERE finished_at >= :since AND status = 'completed' "
                "ORDER BY finished_at DESC, run_id LIMIT :limit"
            ),
            {"since": since, "limit": max(1, min(int(limit), 12))},
        )
        return tuple(
            _card(
                run_id,
                operation,
                status,
                raw_progress,
                updated_at,
                transport=transport,
                finished_at=finished_at,
            )
            for run_id, operation, status, raw_progress, updated_at, transport, finished_at in rows
        )

    def home_current_items(self, run_ids: Sequence[str]) -> dict[str, str]:
        """0.8.59: what each running run works on now (its progress message, else its first
        current item), for this computer's Home only: these can be paths, so they never go to
        ``system.status``."""

        wanted = tuple(dict.fromkeys(run_ids))[:12]
        if not wanted:
            return {}
        names = ", ".join(f":run_{index}" for index in range(len(wanted)))
        rows = self._connection.execute(
            text(
                "SELECT run_id, progress_document FROM operation_runs "  # nosec B608 # bound names
                f"WHERE run_id IN ({names})"
            ),
            {f"run_{index}": run_id for index, run_id in enumerate(wanted)},
        )
        found: dict[str, str] = {}
        for run_id, raw_progress in rows:
            progress = _loads(raw_progress, {})
            if not isinstance(progress, dict):
                continue
            current = progress.get("current_items")
            message = progress.get("message")
            if isinstance(message, str) and message.strip():
                found[str(run_id)] = message.strip()[:500]
            elif isinstance(current, list) and current and isinstance(current[0], str):
                found[str(run_id)] = current[0][:500]
        return found

    def newer_scheduled_run(
        self, operation: str, schedule: str, *, tracked: str | None
    ) -> tuple[str, str] | None:
        """The latest start by this schedule after its recorded run, including finished runs.

        Seek backwards from the last insert. Submission time only identifies the window.
        Checking the status only after selecting the latest avoids reviving an older pause.
        Manual jobs can share a transport with the schedule. Only its argument identifies it.
        """
        row = self._connection.execute(
            text(
                "SELECT run_id, status, stop_reason, submitted_at FROM operation_runs NOT INDEXED "
                "WHERE rowid > coalesce((SELECT rowid FROM operation_runs "
                "WHERE run_id = :tracked), 0) "
                "AND operation = :operation "
                "AND json_extract(arguments_document, '$._scheduled_by') = :schedule "
                "ORDER BY rowid DESC LIMIT 1"
            ),
            {"operation": operation, "schedule": schedule, "tracked": tracked},
        ).one_or_none()
        # A start refused before the first track remains eligible at the next look.
        if row is None or (row.status == "failed" and row.stop_reason == "refused"):
            return None
        return str(row.run_id), str(row.submitted_at)

    def latest_scheduled_deep_checkup(self) -> tuple[str, str] | None:
        """Read the latest completed opt-in check-up, without loading its saved result."""
        row = self._connection.execute(
            text(
                "SELECT run_id, finished_at FROM operation_runs "
                "WHERE operation = 'library.checkup.run' AND status = 'completed' "
                "AND transport IN ('schedule', 'desktop') AND finished_at IS NOT NULL "
                "AND json_type(arguments_document, '$.deep') = 'true' "
                "AND json_type(arguments_document, '$.scheduled_for') = 'text' "
                "ORDER BY finished_at DESC, run_id LIMIT 1"
            )
        ).one_or_none()
        return None if row is None else (str(row.run_id), str(row.finished_at))

    def list_runs(
        self,
        *,
        statuses: Iterable[str] | None = None,
        operation: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RunRow], int]:
        clauses: list[str] = []
        values: dict[str, Any] = {"limit": max(0, int(limit)), "offset": max(0, int(offset))}
        if statuses is not None:
            requested = set(statuses)
            # 0.8.60: a refused run is stored failed with the stop reason "refused"
            # (``automation.runs.REFUSED``); "failed" lists the other failed runs.
            wanted = sorted(requested - {"failed", "refused"})
            names = [f":status{index}" for index in range(len(wanted))]
            either = [f"status IN ({', '.join(names)})"] if names else []
            if {"failed", "refused"} <= requested:
                either.append("status = 'failed'")
            elif "failed" in requested:
                either.append("(status = 'failed' AND coalesce(stop_reason, '') != 'refused')")
            elif "refused" in requested:
                either.append("(status = 'failed' AND stop_reason = 'refused')")
            clauses.append(f"({' OR '.join(either) or 'status IS NULL'})")
            values.update({f"status{index}": status for index, status in enumerate(wanted)})
        if operation is not None:
            clauses.append("operation = :operation")
            values["operation"] = operation
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        total = int(
            self._connection.execute(
                text(f"SELECT count(*) FROM operation_runs{where}"),  # nosec B608 # fixed clauses
                values,
            ).scalar_one()
        )
        rows = self._connection.execute(
            text(
                f"SELECT {_RUN_COLUMNS} FROM operation_runs{where} "  # nosec B608 # fixed clauses
                "ORDER BY submitted_at DESC, run_id LIMIT :limit OFFSET :offset"
            ),
            values,
        ).all()
        return [_run_row(row) for row in rows], total
