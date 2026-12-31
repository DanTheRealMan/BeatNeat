"""Deep Research's completion pass and the deferred-rows audit (0.7.94 part B, A1).

Groups 32-39 of the Various Artists group processing left 1,058 rows (12.4%) without a candidate
for transient reasons: a provider temporarily unavailable with its deferred provider jobs left
queued (MusicBrainz HTTP 503 answers opened the shared circuit breaker, which then blocked 4,859
lookups), the per-track safety budget, a network failure (IncompleteRead) and a stale fingerprint
("requires a current fingerprint for duration proof"). Nothing came back to those rows: the
research script moved on to the next chunk, and reviewers found the evidence for 687 of them by
hand.

* :class:`ResearchCompletion` is the pass ``library.deep_research`` runs at the end of a call
  (``deep_research_complete_deferred = retry_once``, or ``complete_deferred``): it classifies each
  outcome's deferral (:func:`deferral_reason`), fingerprints the rows that need it first (a stale
  or missing fingerprint; a fingerprint A8's identity check flagged with
  :data:`~beatneat.application.release_policy.FINGERPRINT_REFRESH_NOTE`, which is researched
  again only when the fresh fingerprint differs), waits until the shared circuit breakers of the
  providers Deep Research asks are closed (at most ``deep_research_completion_wait_seconds``) and
  researches every deferred row once more through the same lanes. The result's ``completion``
  block reports what happened; a retried item is replaced by its new outcome and keeps the first
  one in ``deferred_first``.
* :func:`deferred_research_audit` is ``library.deep_research.deferred`` (read-only): the rows whose
  saved Deep Research run is incomplete for one of those reasons, and the rows whose fingerprint
  went stale after research, for a later pass.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from beatneat.application import provider_runtime
from beatneat.application.fingerprint_service import (
    FingerprintAdapter,
    FingerprintService,
    configure_decode_fallback,
)
from beatneat.application.identification_service import IDENTIFICATION_RESOLVER_VERSION
from beatneat.application.release_policy import FINGERPRINT_REFRESH_NOTE
from beatneat.application.written_twin import WRITTEN_TWIN_RESOLVER_VERSION
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintAvailability,
    FingerprintResult,
)
from beatneat.db.identification_repository import (
    MANUAL_VALUES_RUN_VERSION,
    IdentificationWorkRepository,
)
from beatneat.db.inventory_scope import library_files
from beatneat.db.models import IdentificationRunModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.transient_errors import is_transient_message

if TYPE_CHECKING:
    from beatneat.config import UserSettings

# The transient reasons a Deep Research row can end without a candidate.
PROVIDER_UNAVAILABLE: Final = "provider_unavailable"
BUDGET_TIMEOUT: Final = "budget_timeout"
NETWORK_FAILURE: Final = "network_failure"
STALE_FINGERPRINT: Final = "stale_fingerprint"
MISSING_FINGERPRINT: Final = "missing_fingerprint"
FINGERPRINT_REFRESH: Final = "fingerprint_refresh"
DEFERRAL_REASONS: Final = (
    PROVIDER_UNAVAILABLE,
    BUDGET_TIMEOUT,
    NETWORK_FAILURE,
    STALE_FINGERPRINT,
    MISSING_FINGERPRINT,
    FINGERPRINT_REFRESH,
)
_FINGERPRINT_REASONS: Final = frozenset({STALE_FINGERPRINT, MISSING_FINGERPRINT})

# Deep Research's summary of a run a provider outage left incomplete
# (deep_research_service._resolve: "Deep Research is incomplete because a provider is temporarily
# unavailable; ... Deferred provider jobs remain queued for recovery").
_PROVIDER_UNAVAILABLE_PHRASES: Final = (
    "provider is temporarily unavailable",
    "Deferred provider jobs remain queued",
)
_FINGERPRINT_REQUIRED_PHRASE: Final = "requires a current fingerprint"
# An unexpected error's reason names the exception (unexpected_research_error_reason).
_NETWORK_MARKERS: Final = (
    "IncompleteRead",
    "RemoteDisconnected",
    "ConnectionResetError",
    "ConnectionAbortedError",
    "ConnectionRefusedError",
    "network transport error",
    "Provider transport failed",
)
# Runs that are not Deep Research's: fingerprint identification, a carried written twin, a
# reviewer's own values.
_NOT_DEEP_RESEARCH: Final = frozenset(
    {IDENTIFICATION_RESOLVER_VERSION, WRITTEN_TWIN_RESOLVER_VERSION, MANUAL_VALUES_RUN_VERSION}
)
_GONE_STATUSES: Final = ("unavailable", "missing", "error")
_SUMMARY_LIMIT: Final = 300
_MAXIMUM_AUDIT_PAGE: Final = 5_000
_WAIT_STEP_SECONDS: Final = 1.0


def _monotonic() -> float:
    return time.monotonic()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


def _cooldown_remaining() -> float:
    """Seconds until the shared breakers of the providers Deep Research asks are closed."""

    return provider_runtime.research_provider_cooldown_remaining()


def _open_breakers() -> list[str]:
    return provider_runtime.open_research_provider_breakers()


def _fingerprint_adapter(settings: UserSettings) -> FingerprintAdapter:
    """The fingerprint service's adapter (``library.fingerprint``'s: Chromaprint ``fpcalc``)."""

    adapter = ChromaprintAdapter(executable=settings.fingerprint_executable)
    # 0.7.97 part A (P3-4): with the error-tolerant decode as fallback.
    configure_decode_fallback(adapter, settings)
    return adapter


def _now() -> datetime:
    return datetime.now(UTC)


def _summary(outcome: Mapping[str, Any]) -> str:
    return str(outcome.get("summary") or "")


def _is_network_failure(summary: str) -> bool:
    return any(marker in summary for marker in _NETWORK_MARKERS) or is_transient_message(summary)


def deferral_reason(outcome: Mapping[str, Any]) -> str | None:
    """Why a Deep Research outcome ended deferred, or ``None`` when it is an answer.

    ``stale_fingerprint``: the track had no current fingerprint ("requires a current fingerprint
    for duration proof"); ``budget_timeout``: a per-track safety limit ended it (``timed_out``);
    ``network_failure``: an unexpected IncompleteRead, a dropped connection or a network
    transport error failed it; ``provider_unavailable``: no candidate because a provider was
    temporarily unavailable (deferred provider jobs left queued). A cancelled track, a changed
    source and every outcome with candidates are answers.
    """

    disposition = str(outcome.get("disposition") or "")
    kind = outcome.get("summary_kind")
    if kind is not None:
        if disposition == "failed" and kind in (STALE_FINGERPRINT, NETWORK_FAILURE):
            return str(kind)
        if disposition == "failed_retryable" and outcome.get("timed_out") is True:
            return BUDGET_TIMEOUT
        if (
            disposition == "unresolved"
            and not outcome.get("candidate_count")
            and kind in (PROVIDER_UNAVAILABLE, "provider_unavailable_refresh")
        ):
            return PROVIDER_UNAVAILABLE
        return None
    # Outcomes produced before the kind travelled with the summary.
    summary = _summary(outcome)
    if disposition == "failed" and _FINGERPRINT_REQUIRED_PHRASE in summary:
        return STALE_FINGERPRINT
    if outcome.get("timed_out") is True:
        return BUDGET_TIMEOUT
    if disposition == "failed" and _is_network_failure(summary):
        return NETWORK_FAILURE
    if (
        disposition not in {"failed", "cancelled", "stale_source"}
        and not outcome.get("candidate_count")
        and any(phrase in summary for phrase in _PROVIDER_UNAVAILABLE_PHRASES)
    ):
        return PROVIDER_UNAVAILABLE
    return None


def needs_fingerprint_refresh(outcome: Mapping[str, Any]) -> bool:
    """Whether research flagged the stored fingerprint as disagreeing with the AcoustID match."""

    kind = outcome.get("summary_kind")
    if kind is not None:
        return kind in (FINGERPRINT_REFRESH, "provider_unavailable_refresh")
    return FINGERPRINT_REFRESH_NOTE in _summary(outcome)


@dataclass(slots=True)
class _Deferred:
    index: int
    path: Path
    reason: str | None  # None: only the fingerprint refresh
    refresh: bool
    first: dict[str, Any]
    research: bool = True
    detail: str | None = None


def _first_outcome(outcome: Mapping[str, Any], reason: str) -> dict[str, Any]:
    return {
        "reason": reason,
        "disposition": outcome.get("disposition"),
        "run_id": outcome.get("run_id") or None,
        "candidate_count": outcome.get("candidate_count"),
        "summary": _summary(outcome)[:_SUMMARY_LIMIT] or None,
        "limiter_wait_seconds": outcome.get("limiter_wait_seconds"),
        "timed_out": bool(outcome.get("timed_out")),
    }


class _PrecomputedAdapter:
    """The fingerprint adapter with one result already computed (the refresh's comparison), so
    persisting a changed fingerprint does not run fpcalc a second time."""

    def __init__(self, adapter: FingerprintAdapter, path: Path, result: FingerprintResult) -> None:
        self._adapter = adapter
        self._path = path
        self._result: FingerprintResult | None = result

    def availability(self) -> FingerprintAvailability:
        return self._adapter.availability()

    def fingerprint(self, path: Path) -> FingerprintResult:
        result, self._result = self._result, None
        if result is not None and path == self._path:
            return result
        return self._adapter.fingerprint(path)


def _same_fingerprint(record: Any, fresh: FingerprintResult) -> bool:
    stored = getattr(record, "fingerprint", None)
    duration = getattr(record, "fingerprint_duration_seconds", None)
    if not stored or duration is None:
        return False
    return str(stored).strip() == fresh.fingerprint.strip() and round(
        float(duration) * 1000
    ) == round(fresh.duration_seconds * 1000)


def _has_research_run(session: Any, inventory_id: int) -> bool:
    return (
        session.scalar(
            select(IdentificationRunModel.id)
            .where(
                IdentificationRunModel.inventory_record_id == inventory_id,
                IdentificationRunModel.resolver_version.not_in(_NOT_DEEP_RESEARCH),
            )
            .limit(1)
        )
        is not None
    )


class ResearchCompletion:
    """The completion pass of one ``library.deep_research`` call (see the module).

    ``service`` is the automation service (its session factory, ``_inventory_records`` and
    ``_deep_research_in_lanes``); the clock, sleep, breaker state and fingerprint adapter are
    this module's functions, which tests replace.
    """

    def __init__(self, service: Any, settings: UserSettings) -> None:
        self._service = service
        self._settings = settings

    # -- the pass -----------------------------------------------------------------------------

    def complete(
        self,
        selected: Sequence[Any],
        items: list[Any],
        *,
        progress: Callable[[int, Path, Any], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Research the call's deferred rows once more; ``items`` (aligned with ``selected``,
        ``None`` for a track a stop left out) is updated in place. Returns the ``completion``
        block."""

        cancelled = is_cancelled or (lambda: False)
        deferred = self._classify(selected, items)
        report = _Report(deferred)
        if not deferred:
            return report.document(waited=0.0, cancelled=False, open_breakers=[])
        if cancelled():
            report.stop_all("cancelled before the completion pass")
            return report.document(waited=0.0, cancelled=True, open_breakers=[])
        self._fingerprint(deferred, report, cancelled)
        pending = [item for item in deferred if item.research and item.detail is None]
        waited, open_breakers = 0.0, []
        if pending and not cancelled():
            waited, closed = self._wait_for_breakers(cancelled)
            if not closed:
                open_breakers = _open_breakers()
                detail = (
                    "cancelled while waiting for the providers"
                    if cancelled()
                    else "the shared circuit breaker of "
                    + (", ".join(open_breakers) or "a provider")
                    + f" was still open after {waited:.0f} s"
                )
                for item in pending:
                    item.detail = detail
                pending = []
        if pending and not cancelled():
            self._research(pending, items, report, progress=progress, is_cancelled=is_cancelled)
        report.settle()
        return report.document(
            waited=waited,
            cancelled=cancelled(),
            open_breakers=open_breakers,
        )

    def _classify(self, selected: Sequence[Any], items: Sequence[Any]) -> list[_Deferred]:
        found: list[_Deferred] = []
        for index, outcome in enumerate(items):
            if not isinstance(outcome, Mapping):
                continue
            reason = deferral_reason(outcome)
            refresh = needs_fingerprint_refresh(outcome)
            if reason is None and not refresh:
                continue
            path = Path(selected[index].path)
            inventory_id = getattr(selected[index], "id", None)
            if reason == STALE_FINGERPRINT and isinstance(inventory_id, int):
                with self._service.session_factory() as session:
                    if not _has_research_run(session, inventory_id):
                        reason = MISSING_FINGERPRINT
            found.append(
                _Deferred(
                    index=index,
                    path=path,
                    reason=reason,
                    refresh=refresh,
                    first=_first_outcome(outcome, reason or FINGERPRINT_REFRESH),
                )
            )
        return found

    # -- fingerprints ---------------------------------------------------------------------------

    def _fingerprint(
        self, deferred: list[_Deferred], report: _Report, cancelled: Callable[[], bool]
    ) -> None:
        wanted = [item for item in deferred if item.reason in _FINGERPRINT_REASONS or item.refresh]
        if not wanted:
            return
        adapter = _fingerprint_adapter(self._settings)
        for item in wanted:
            if cancelled():
                item.detail = item.detail or "cancelled before its fingerprint"
                continue
            if item.reason in _FINGERPRINT_REASONS:
                self._fingerprint_stale(item, adapter, report)
            else:
                self._refresh(item, adapter, report)

    def _fingerprint_stale(
        self, item: _Deferred, adapter: FingerprintAdapter, report: _Report
    ) -> None:
        try:
            record = FingerprintService(self._service.session_factory, adapter).fingerprint_file(
                item.path
            )
        except (OSError, ValueError, LookupError) as error:
            item.detail = f"the fingerprint could not be generated: {error}"
            return
        if getattr(record, "current_fingerprint_id", None) is None:
            reason = getattr(record, "unresolved_reason", None) or getattr(
                record, "error_message", None
            )
            item.detail = "the fingerprint could not be generated" + (
                f": {reason}" if reason else ""
            )
            return
        report.fingerprinted.append(str(item.path))

    def _refresh(self, item: _Deferred, adapter: FingerprintAdapter, report: _Report) -> None:
        with self._service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(item.path)
        if record is None:
            item.detail = "the file is no longer in the Library"
            return
        availability = adapter.availability()
        if not availability.available:
            item.detail = f"no fresh fingerprint: {availability.reason}"
            return
        try:
            fresh = adapter.fingerprint(item.path)
        except Exception as error:  # fpcalc failures: the stored fingerprint stays
            item.detail = f"no fresh fingerprint: {type(error).__name__}: {error}"[:_SUMMARY_LIMIT]
            return
        if record.current_fingerprint_id is not None and _same_fingerprint(record, fresh):
            with self._service.session_factory() as session:
                IdentificationWorkRepository(session).confirm_current_fingerprint(
                    inventory_record_id=record.id,
                    fingerprint_id=record.current_fingerprint_id,
                    expected_size_bytes=record.size_bytes,
                    expected_modified_time_ns=record.modified_time_ns,
                    confirmed_at=_now(),
                )
                session.commit()
            report.fingerprint_unchanged.append(str(item.path))
            if item.reason is None:
                # The research stands: only a different fingerprint is researched again.
                item.research = False
            return
        persisted = FingerprintService(
            self._service.session_factory, _PrecomputedAdapter(adapter, item.path, fresh)
        ).fingerprint_file(item.path)
        if getattr(persisted, "current_fingerprint_id", None) is None:
            item.detail = "the fresh fingerprint could not be saved" + (
                f": {persisted.unresolved_reason}" if persisted.unresolved_reason else ""
            )
            return
        report.fingerprinted.append(str(item.path))

    # -- the wait -------------------------------------------------------------------------------

    def _wait_for_breakers(self, cancelled: Callable[[], bool]) -> tuple[float, bool]:
        """Wait until the research providers' shared breakers are closed, at most
        ``deep_research_completion_wait_seconds``; returns (seconds waited, closed)."""

        budget = float(self._settings.deep_research_completion_wait_seconds)
        started = _monotonic()
        while True:
            remaining = _cooldown_remaining()
            waited = max(0.0, _monotonic() - started)
            if remaining <= 0:
                return waited, True
            if cancelled():
                return waited, False
            left = budget - waited
            if left <= 0:
                return waited, False
            _sleep(min(remaining, left, _WAIT_STEP_SECONDS))

    # -- the second research --------------------------------------------------------------------

    def _research(
        self,
        pending: list[_Deferred],
        items: list[Any],
        report: _Report,
        *,
        progress: Callable[[int, Path, Any], None] | None,
        is_cancelled: Callable[[], bool] | None,
    ) -> None:
        records: list[Any] = []
        researched: list[_Deferred] = []
        with self._service.session_factory() as session:
            repository = InventoryRepository(session)
            for item in pending:
                record = repository.get_by_path(item.path)
                if record is None:
                    item.detail = "the file is no longer in the Library"
                    continue
                records.append(record)
                researched.append(item)
        if not records:
            return

        def forward(index: int, path: Path, outcome: Any) -> None:
            if progress is not None:
                progress(researched[index].index, path, _replaced(outcome, researched[index]))

        outcomes = self._service._deep_research_in_lanes(
            records,
            self._settings,
            progress=forward if progress is not None else None,
            is_cancelled=is_cancelled,
        )
        for item, outcome in zip(researched, outcomes, strict=True):
            if not isinstance(outcome, Mapping):
                item.detail = "cancelled before it was researched again"
                continue
            replaced = _replaced(outcome, item)
            items[item.index] = replaced
            report.retried.append(item)
            new_reason = deferral_reason(replaced) or (
                FINGERPRINT_REFRESH
                if needs_fingerprint_refresh(replaced) and item.refresh
                else None
            )
            if new_reason is None:
                report.completed.append(str(item.path))
            else:
                item.detail = f"deferred again ({new_reason})"
                item.reason = new_reason


def _replaced(outcome: Any, item: _Deferred) -> Any:
    if not isinstance(outcome, Mapping):
        return outcome
    return {**outcome, "deferred_first": dict(item.first)}


class _Report:
    """What the completion pass did, as the result's ``completion`` block."""

    def __init__(self, deferred: list[_Deferred]) -> None:
        self.deferred = deferred
        self.fingerprinted: list[str] = []
        self.fingerprint_unchanged: list[str] = []
        self.completed: list[str] = []
        self.retried: list[_Deferred] = []

    def stop_all(self, detail: str) -> None:
        for item in self.deferred:
            item.detail = item.detail or detail

    def settle(self) -> None:
        for item in self.deferred:
            if item.research and item.detail is None and item not in self.retried:
                item.detail = "not researched again"

    def document(
        self, *, waited: float, cancelled: bool, open_breakers: list[str]
    ) -> dict[str, Any]:
        completed = set(self.completed)
        retried = {id(item) for item in self.retried}
        still = [
            {
                "path": str(item.path),
                "reason": item.reason or FINGERPRINT_REFRESH,
                "first_reason": item.first["reason"],
                "retried": id(item) in retried,
                "detail": item.detail,
            }
            for item in self.deferred
            if item.research and str(item.path) not in completed
        ]
        by_reason = dict.fromkeys(DEFERRAL_REASONS, 0)
        for item in self.deferred:
            by_reason[str(item.first["reason"])] += 1
        return {
            "deferred": [
                {"path": str(item.path), "reason": item.first["reason"]} for item in self.deferred
            ],
            "completed_after_deferral": list(self.completed),
            "still_deferred": still,
            "fingerprinted": list(self.fingerprinted),
            "fingerprint_unchanged": list(self.fingerprint_unchanged),
            "waited_seconds": round(waited, 3),
            "open_breakers": list(open_breakers),
            "cancelled": bool(cancelled),
            "counts": {
                "deferred": len(self.deferred),
                "retried": len(self.retried),
                "completed_after_deferral": len(self.completed),
                "still_deferred": len(still),
                "fingerprinted": len(self.fingerprinted),
                "fingerprint_unchanged": len(self.fingerprint_unchanged),
                "by_reason": by_reason,
            },
        }


# -- library.deep_research.deferred ------------------------------------------------------------


def _run_reason(
    status: str,
    disposition: str | None,
    summary: str,
    refresh_confirmed: bool,
    kind: str | None,
) -> str | None:
    """The transient reason a saved Deep Research run is incomplete for, else ``None``."""

    if status == "failed" and disposition == "failed_retryable":
        return BUDGET_TIMEOUT
    if kind is not None:
        if status == "failed" and disposition == "failed_terminal" and kind == NETWORK_FAILURE:
            return NETWORK_FAILURE
        if status == "completed":
            if kind in (PROVIDER_UNAVAILABLE, "provider_unavailable_refresh"):
                return PROVIDER_UNAVAILABLE
            if kind == FINGERPRINT_REFRESH and not refresh_confirmed:
                return FINGERPRINT_REFRESH
        return None
    # Legacy rows have no kind. Never reinterpret the text of a classified answer.
    if status == "failed" and disposition == "failed_terminal" and _is_network_failure(summary):
        return NETWORK_FAILURE
    if status == "completed" and any(phrase in summary for phrase in _PROVIDER_UNAVAILABLE_PHRASES):
        return PROVIDER_UNAVAILABLE
    if status == "completed" and FINGERPRINT_REFRESH_NOTE in summary and not refresh_confirmed:
        return FINGERPRINT_REFRESH
    return None


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _later(first: datetime | None, second: datetime | None) -> bool:
    """Whether ``first`` is later than ``second`` (naive values are UTC)."""

    if first is None or second is None:
        return False
    one = first if first.tzinfo is not None else first.replace(tzinfo=UTC)
    two = second if second.tzinfo is not None else second.replace(tzinfo=UTC)
    return one > two


def deferred_fingerprint_paths(
    session_factory: Any, is_cancelled: Callable[[], bool] | None
) -> list[Path]:
    """Only stale fingerprints from the unfiltered deferred audit.

    Never-researched files are listed only for an explicitly named audit. The
    latest run's details do not matter here, only whether such a run exists.
    """
    inventory = InventoryRecordModel
    run = IdentificationRunModel
    researched = (
        select(run.inventory_record_id)
        .where(
            run.inventory_record_id == inventory.id,
            run.resolver_version.not_in(_NOT_DEEP_RESEARCH),
        )
        .exists()
    )
    query = select(inventory.path).where(
        inventory.current_fingerprint_id.is_(None),
        inventory.status.not_in(_GONE_STATUSES),
        inventory.review_state != "approved",
        researched,
    )
    found: list[Path] = []
    with session_factory() as session:
        for part in session.scalars(query.execution_options(yield_per=500)).partitions(500):
            if is_cancelled is not None and is_cancelled():
                return []
            found.extend(map(Path, part))
    return found


def deferred_research_audit(
    session_factory: Any,
    *,
    paths: Sequence[Path] | None = None,
    limit: int = 500,
    offset: int = 0,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """``library.deep_research.deferred`` (0.7.94 part B, A1; read-only).

    The Library rows (not gone, not approved by a reviewer) whose current Deep Research run is
    incomplete for a transient reason: ``provider_unavailable`` (completed without a candidate,
    deferred provider jobs left queued), ``budget_timeout`` (a per-track safety limit),
    ``network_failure`` (an IncompleteRead or another network error stopped it) or
    ``fingerprint_refresh`` (A8: the stored fingerprint disagrees with the AcoustID match and was
    not confirmed since); and the rows whose fingerprint went stale after Deep Research
    researched them (``stale_fingerprint``: no current fingerprint, the latest run kept). Named
    ``paths`` also list their rows without any fingerprint (``missing_fingerprint``). Each item
    has its path, reason, run id, finished_at, status, disposition, resolver version and summary;
    ``next_step`` names ``library.deep_research`` with the page's paths (at most 256).
    """

    if not 1 <= limit <= _MAXIMUM_AUDIT_PAGE or offset < 0:
        raise ValueError(f"limit is 1-{_MAXIMUM_AUDIT_PAGE} and offset is 0 or more.")
    stop = is_cancelled or (lambda: False)
    wanted = None if paths is None else {str(Path(path)).casefold() for path in paths}
    found: dict[int, dict[str, Any]] = {}
    inventory = InventoryRecordModel
    run = IdentificationRunModel
    with session_factory() as session:
        library = library_files(session, intake=True) if paths is None else []
        current = session.execute(
            select(
                inventory.id,
                inventory.path,
                inventory.size_bytes,
                inventory.modified_time_ns,
                inventory.current_fingerprint_id,
                inventory.fingerprinted_at,
                run.id,
                run.status,
                run.final_disposition,
                run.summary,
                run.resolver_version,
                run.completed_at,
                run.fingerprint_id,
                run.source_size_bytes,
                run.source_modified_time_ns,
                run.summary_kind,
            )
            .join(run, run.id == inventory.current_identification_run_id)
            .where(
                inventory.status.not_in(_GONE_STATUSES),
                inventory.review_state != "approved",
                run.resolver_version.not_in(_NOT_DEEP_RESEARCH),
                run.status.in_(("completed", "failed")),
                *library,
            )
        ).all()
        for position, row in enumerate(current, start=1):
            if stop():
                break
            if progress is not None and position % 1000 == 0:
                progress(position, len(current), "research runs read")
            if wanted is not None and str(row[1]).casefold() not in wanted:
                continue
            if (row[12], row[13], row[14]) != (row[4], row[2], row[3]):
                continue  # the run is not the current source's
            summary = str(row[9] or "")
            reason = _run_reason(
                str(row[7]),
                row[8],
                summary,
                refresh_confirmed=_later(row[5], row[11]),
                kind=row[15],
            )
            if reason is None:
                continue
            found[int(row[0])] = _audit_item(
                path=str(row[1]),
                reason=reason,
                run_id=str(row[6]),
                finished_at=row[11],
                status=str(row[7]),
                disposition=row[8],
                resolver=str(row[10]),
                summary=summary,
            )
        latest_run = (
            select(run.id)
            .where(
                run.inventory_record_id == inventory.id,
                run.resolver_version.not_in(_NOT_DEEP_RESEARCH),
            )
            .order_by(run.created_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        stale = session.execute(
            select(inventory.id, inventory.path, latest_run.label("run_id")).where(
                inventory.current_fingerprint_id.is_(None),
                inventory.status.not_in(_GONE_STATUSES),
                inventory.review_state != "approved",
                *library,
            )
        ).all()
        runs_by_id: dict[str, Any] = {}
        run_ids = [str(row[2]) for row in stale if row[2] is not None]
        for start in range(0, len(run_ids), 500):
            if stop():
                break
            for model in session.scalars(
                select(run).where(run.id.in_(run_ids[start : start + 500]))
            ):
                runs_by_id[model.id] = model
        for row in stale:
            if stop():
                break
            path = str(row[1])
            if wanted is not None and path.casefold() not in wanted:
                continue
            model = runs_by_id.get(str(row[2])) if row[2] is not None else None
            if model is None and wanted is None:
                continue  # never researched: only named paths list a missing fingerprint
            found[int(row[0])] = _audit_item(
                path=path,
                reason=STALE_FINGERPRINT if model is not None else MISSING_FINGERPRINT,
                run_id=None if model is None else str(model.id),
                finished_at=None if model is None else model.completed_at,
                status=None if model is None else str(model.status),
                disposition=None if model is None else model.final_disposition,
                resolver=None if model is None else str(model.resolver_version),
                summary=None if model is None else str(model.summary or ""),
            )
    items = sorted(found.values(), key=lambda item: str(item["path"]).casefold())
    counts = dict.fromkeys(DEFERRAL_REASONS, 0)
    for item in items:
        counts[str(item["reason"])] += 1
    page = items[offset : offset + limit]
    return {
        "items": page,
        "count": len(items),
        "counts": counts,
        "truncated": offset + limit < len(items),
        "cancelled": stop(),
        "next_step": (
            {
                "operation": "library.deep_research",
                "arguments": {"paths": [item["path"] for item in page]},
                "note": (
                    "Run Deep Research for these files. The "
                    "completion pass fingerprints stale files first."
                ),
            }
            if page
            else None
        ),
        "media_changed": False,
    }


def _audit_item(
    *,
    path: str,
    reason: str,
    run_id: str | None,
    finished_at: datetime | None,
    status: str | None,
    disposition: str | None,
    resolver: str | None,
    summary: str | None,
) -> dict[str, Any]:
    return {
        "path": path,
        "reason": reason,
        "run_id": run_id,
        "finished_at": _iso(finished_at),
        "status": status,
        "disposition": disposition,
        "resolver_version": resolver,
        "summary": (summary or "")[:_SUMMARY_LIMIT] or None,
    }
