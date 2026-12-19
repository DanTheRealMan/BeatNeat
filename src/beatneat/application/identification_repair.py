"""Repair the identification state of records a write reset (0.8.13, part X).

``library.identification.repair.preview`` / ``.execute``. Until part X every write reset a file's
``identification_state`` to ``not_started`` (``db.identification_carry`` explains the state and
the fix); the records written before the fix still read "not identified". This repair derives
each such record's state from durable evidence, in the database only:

* the record's latest identifying Review decision (``review_decisions``, immutable; the
  transaction-only providers such as release-identity repairs and artist-name unifications are
  no identification): ``approved`` makes it ``identified``, ``kept_unresolved`` ``unresolved``;
* its newest completed research run (``identification_runs``): one candidate waiting for Review,
  or a provider match of the current tags, or reviewer-supplied values make it ``identified``;
  several candidates ``ambiguous``; no acceptable candidate ``unresolved``;
* its newest reviewer decision that closed research (``reviewer_decision_events`` ``closed``):
  ``written`` makes it ``identified``, ``kept`` ``unresolved``.

The newest of the three decides, and only when it is bound to the file's current audio: the
research behind it ran on the record's current Chromaprint fingerprint (a reviewer decision
records its fingerprint digest). Reviewer-supplied values approved for a track that was never
fingerprinted stand on a source-bound anchor and count as they are (``reviewer_values``).
Everything else is reported, never changed: no evidence at all (``no_evidence``), evidence but no
current fingerprint to bind it to (``not_fingerprinted``: fingerprint first, then preview
again), evidence made on other audio (``audio_changed``) and evidence whose audio cannot be
compared (``audio_unverified``).

Only available records whose state is ``not_started`` with no current research run and no
candidates are examined. The preview is read-only and returns a confirmation id bound to the
exact changes; the execute plans again inside one write transaction, refuses any difference,
changes only rows still in the planned state (so a second execute changes nothing), and journals
the run in Activity (``workflow_activity_events``, kind ``research``). Media is never read or
written. A repaired record counts as identified in the Library header, Analytics and the Albums
view; Library processing still researches it again when asked, exactly as before.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

import sqlalchemy as sa
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
    WorkflowActivityEventModel,
)
from beatneat.db.reviewer_decision_repository import (
    reviewer_decision_events,
    reviewer_decisions,
)
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER, TRANSACTION_ONLY_PROVIDERS

type RepairState = Literal["identified", "ambiguous", "unresolved"]

# Reasons a record's state is derived, by the state they give (stable codes for every interface).
REPAIR_REASONS: Final[Mapping[str, RepairState]] = {
    "approved_manual": "identified",
    "approved_full_auto": "identified",
    "reviewer_values": "identified",
    "research_one_candidate": "identified",
    "research_matched_tags": "identified",
    "research_reviewer_values": "identified",
    "reviewer_decision_written": "identified",
    "research_several_candidates": "ambiguous",
    "kept_unresolved": "unresolved",
    "research_no_candidate": "unresolved",
    "reviewer_decision_kept": "unresolved",
}
# Why a record cannot be classified (it keeps ``not_started``).
UNCLASSIFIED_REASONS: Final[tuple[str, ...]] = (
    "no_evidence",
    "not_fingerprinted",
    "audio_changed",
    "audio_unverified",
)
MAX_PREVIEW_ITEMS: Final = 500
MAX_REPAIR_PATHS: Final = 100_000
_CHUNK: Final = 500
_CHROMAPRINT: Final = "chromaprint"
_MANUAL_ANCHOR: Final = "manual"
_UNAVAILABLE_ANCHOR: Final = "unavailable"


class IdentificationRepairError(ValueError):
    """A repair request that cannot be honoured (refused before anything changes)."""


@dataclass(frozen=True, slots=True)
class RecordFacts:
    """What the repair knows of one examined record."""

    record_id: int
    path: str
    fingerprint_state: str
    current_fingerprint_id: int | None
    current_fingerprint_algorithm: str | None = None
    current_fingerprint_digest: str | None = None


@dataclass(frozen=True, slots=True)
class Evidence:
    """One durable identification fact about a record, with the audio it stands on."""

    kind: Literal["decision", "run", "closure"]
    at: datetime
    outcome: str
    fingerprint_id: int | None = None
    fingerprint_algorithm: str | None = None
    fingerprint_digest: str | None = None
    candidate_count: int = 0
    reviewer_values: bool = False


@dataclass(frozen=True, slots=True)
class Classification:
    record_id: int
    path: str
    reason: str
    state: RepairState | None
    evidence_at: datetime | None
    current_fingerprint_id: int | None


@dataclass(frozen=True, slots=True)
class RepairPlan:
    examined: int
    classified: tuple[Classification, ...]
    unclassified: tuple[Classification, ...]

    def changes(self, reasons: frozenset[str] | None) -> tuple[Classification, ...]:
        return tuple(item for item in self.classified if reasons is None or item.reason in reasons)


def classify(facts: RecordFacts, evidence: Sequence[Evidence]) -> Classification:
    """The state the newest bound evidence gives ``facts``' record, or why there is none."""

    def result(reason: str, at: datetime | None) -> Classification:
        return Classification(
            record_id=facts.record_id,
            path=facts.path,
            reason=reason,
            state=REPAIR_REASONS.get(reason),
            evidence_at=at,
            current_fingerprint_id=facts.current_fingerprint_id,
        )

    if not evidence:
        return result("no_evidence", None)
    order = {"run": 0, "decision": 1, "closure": 2}
    newest = max(evidence, key=lambda item: (item.at, order[item.kind]))
    reason = _reason(newest)
    if newest.reviewer_values and newest.fingerprint_algorithm == _MANUAL_ANCHOR:
        # Reviewer-supplied values approved for a track never fingerprinted: the reviewer named
        # the recording; no audio fingerprint exists to compare (0.7.55's manual anchor).
        return result("reviewer_values", newest.at)
    binding = _binding(facts, newest)
    if binding is not None:
        return result(binding, newest.at)
    return result(reason, newest.at)


def _reason(item: Evidence) -> str:
    if item.kind == "decision":
        if item.outcome == "kept_unresolved":
            return "kept_unresolved"
        return "approved_full_auto" if item.outcome == "approved:full_auto" else "approved_manual"
    if item.kind == "closure":
        return "reviewer_decision_kept" if item.outcome == "kept" else "reviewer_decision_written"
    if item.outcome == "current_metadata":
        return "research_matched_tags"
    if item.outcome == "manual_values":
        return "research_reviewer_values"
    if item.outcome == "review_required" and item.candidate_count == 1:
        return "research_one_candidate"
    if item.outcome == "review_required" and item.candidate_count > 1:
        return "research_several_candidates"
    return "research_no_candidate"


def _binding(facts: RecordFacts, item: Evidence) -> str | None:
    """None when ``item`` stands on the record's current audio, else the unclassified reason."""

    if item.kind == "closure":
        if item.fingerprint_digest is None or item.fingerprint_algorithm is None:
            return "audio_unverified"
        if facts.current_fingerprint_digest is None:
            return "not_fingerprinted"
        same = (
            item.fingerprint_algorithm == facts.current_fingerprint_algorithm
            and item.fingerprint_digest == facts.current_fingerprint_digest
        )
        return None if same else "audio_changed"
    if item.fingerprint_algorithm == _CHROMAPRINT:
        if facts.fingerprint_state != "ready" or facts.current_fingerprint_id is None:
            return "not_fingerprinted"
        return None if item.fingerprint_id == facts.current_fingerprint_id else "audio_changed"
    if item.fingerprint_algorithm == _UNAVAILABLE_ANCHOR and facts.fingerprint_state in {
        "failed",
        "too_short",
    }:
        # Researched from the tags because fpcalc could not decode the file, and it still
        # cannot: the same undecodable audio, as far as anything can tell.
        return None
    return "audio_unverified"


class IdentificationRepairService:
    """Preview and execute the identification repair over one database."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    # -- read -----------------------------------------------------------------------------

    def plan(self, session: Session, *, paths: Sequence[Path] | None = None) -> RepairPlan:
        """Classify every examined record (read-only, inside the caller's session)."""

        facts = _examined_records(session, paths)
        if not facts:
            return RepairPlan(examined=0, classified=(), unclassified=())
        evidence = _evidence(session, facts)
        classified: list[Classification] = []
        unclassified: list[Classification] = []
        for record_id in sorted(facts):
            outcome = classify(facts[record_id], evidence.get(record_id, ()))
            (classified if outcome.state is not None else unclassified).append(outcome)
        return RepairPlan(
            examined=len(facts), classified=tuple(classified), unclassified=tuple(unclassified)
        )

    def preview(
        self,
        *,
        paths: Sequence[Path] | None = None,
        reasons: Sequence[str] | None = None,
        item_limit: int = 50,
    ) -> dict[str, Any]:
        if isinstance(item_limit, bool) or not 0 <= item_limit <= MAX_PREVIEW_ITEMS:
            raise IdentificationRepairError(f"item_limit is 0-{MAX_PREVIEW_ITEMS}.")
        wanted = _reasons(reasons)
        started = time.perf_counter()
        with self._session_factory() as session:
            plan = self.plan(session, paths=paths)
        changes = plan.changes(wanted)
        document = _summary(plan, changes, paths=paths, reasons=wanted)
        confirmation_id = _digest(changes, paths=paths, reasons=wanted)
        document.update(
            items=[_item(change) for change in changes[:item_limit]],
            unclassified_items=[_item(item) for item in plan.unclassified[:item_limit]],
            preview_id=confirmation_id,
            confirmation_id=confirmation_id,
            elapsed_seconds=round(time.perf_counter() - started, 3),
            next_step=(
                (
                    "Confirm the identification repair with the same files and reasons to set "
                    "these states."
                )
                if changes
                else "Nothing to repair."
            ),
        )
        return document

    # -- write ----------------------------------------------------------------------------

    def execute(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path] | None = None,
        reasons: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(confirmation_id, str) or len(confirmation_id) != 64:
            raise IdentificationRepairError("confirmation_id must be a preview's 64-digit id.")
        wanted = _reasons(reasons)
        started = time.perf_counter()
        operation_id = uuid.uuid4().hex
        changed = 0
        with self._session_factory.begin() as session:
            plan = self.plan(session, paths=paths)
            changes = plan.changes(wanted)
            if _digest(changes, paths=paths, reasons=wanted) != confirmation_id:
                raise IdentificationRepairError(
                    "The identification repair changed since its preview (records were "
                    "researched, written or fingerprinted meanwhile); preview again."
                )
            now = datetime.now(UTC)
            for change in changes:
                result = session.execute(
                    update(InventoryRecordModel)
                    .where(
                        InventoryRecordModel.id == change.record_id,
                        InventoryRecordModel.status != "unavailable",
                        InventoryRecordModel.identification_state == "not_started",
                        InventoryRecordModel.current_identification_run_id.is_(None),
                        InventoryRecordModel.candidate_count == 0,
                        _same_fingerprint(change.current_fingerprint_id),
                    )
                    .values(
                        identification_state=change.state,
                        identified_at=(
                            change.evidence_at if change.state == "identified" else None
                        ),
                        pipeline_updated_at=now,
                    )
                    .execution_options(synchronize_session=False)
                )
                changed += int(getattr(result, "rowcount", 0) or 0)
            summary = _summary(plan, changes, paths=paths, reasons=wanted)
            message = (
                f"Identification repair set {changed:,} track(s) from durable evidence "
                f"(identified {summary['by_state']['identified']:,}, ambiguous "
                f"{summary['by_state']['ambiguous']:,}, unresolved "
                f"{summary['by_state']['unresolved']:,}); {summary['unclassified']:,} left as "
                "they were. Database only; no file was read or written."
            )
            # Journaled in the same transaction as the changes (Activity, kind research).
            scope = f"{plan.examined:,} Library track(s)"
            for index, (event_type, text) in enumerate(
                (
                    ("STARTED", "Identification repair started from a confirmed preview."),
                    ("COMPLETED", message),
                )
            ):
                session.add(
                    WorkflowActivityEventModel(
                        operation_id=operation_id,
                        event_index=index,
                        operation_kind="research",
                        event_type=event_type,
                        source_path=scope,
                        message=text,
                        occurred_at=now,
                    )
                )
        summary.update(
            changed=changed,
            operation_id=operation_id,
            confirmation_id=confirmation_id,
            elapsed_seconds=round(time.perf_counter() - started, 3),
            journal=message,
        )
        return summary


# -- the reads -----------------------------------------------------------------------------


def _examined_records(session: Session, paths: Sequence[Path] | None) -> dict[int, RecordFacts]:
    model = InventoryRecordModel
    base = select(
        model.id, model.path, model.fingerprint_state, model.current_fingerprint_id
    ).where(
        model.status != "unavailable",
        model.identification_state == "not_started",
        model.current_identification_run_id.is_(None),
        model.candidate_count == 0,
    )
    rows: list[Any] = []
    if paths is None:
        rows = list(session.execute(base))
    else:
        keys = sorted({normalize_path(Path(path)) for path in paths})
        if not keys or len(keys) > MAX_REPAIR_PATHS:
            raise IdentificationRepairError(f"paths names 1-{MAX_REPAIR_PATHS:,} files.")
        for chunk in _chunks(keys):
            rows.extend(session.execute(base.where(model.normalized_path.in_(chunk))))
    facts = {
        int(record_id): RecordFacts(
            record_id=int(record_id),
            path=str(path),
            fingerprint_state=str(state),
            current_fingerprint_id=None if fingerprint_id is None else int(fingerprint_id),
        )
        for record_id, path, state, fingerprint_id in rows
    }
    fingerprint_ids = sorted(
        {item.current_fingerprint_id for item in facts.values() if item.current_fingerprint_id}
    )
    fingerprints: dict[int, tuple[str, str]] = {}
    for id_chunk in _chunks(fingerprint_ids):
        for fingerprint_id, algorithm, digest in session.execute(
            select(
                FingerprintModel.id, FingerprintModel.algorithm, FingerprintModel.fingerprint_digest
            ).where(FingerprintModel.id.in_(id_chunk))
        ):
            fingerprints[int(fingerprint_id)] = (str(algorithm), str(digest))
    for record_id, item in list(facts.items()):
        known = fingerprints.get(item.current_fingerprint_id or -1)
        if known is not None:
            facts[record_id] = RecordFacts(
                record_id=item.record_id,
                path=item.path,
                fingerprint_state=item.fingerprint_state,
                current_fingerprint_id=item.current_fingerprint_id,
                current_fingerprint_algorithm=known[0],
                current_fingerprint_digest=known[1],
            )
    return facts


def _evidence(session: Session, facts: Mapping[int, RecordFacts]) -> dict[int, list[Evidence]]:
    """The newest identifying decision, completed run and closure of each examined record."""

    examined = set(facts)
    found: dict[int, list[Evidence]] = {}
    # The latest identifying Review decision of each record (one pass over the decisions).
    decision = ReviewDecisionModel
    latest: dict[int, tuple[int, str, str, str, str, datetime]] = {}
    for record_id, sequence, kind, origin, candidate_id, provider, decided_at in session.execute(
        select(
            decision.inventory_record_id,
            decision.sequence,
            decision.decision,
            decision.origin,
            decision.candidate_id,
            decision.provider,
            decision.decided_at,
        ).where(decision.provider.not_in(sorted(TRANSACTION_ONLY_PROVIDERS)))
    ):
        record = int(record_id)
        if record in examined and int(sequence) > latest.get(record, (-1,))[0]:
            latest[record] = (
                int(sequence),
                str(kind),
                str(origin),
                str(candidate_id),
                str(provider),
                _utc(decided_at),
            )
    candidates = sorted({item[3] for item in latest.values()})
    candidate_audio: dict[str, tuple[int | None, str | None]] = {}
    candidate = IdentificationCandidateModel
    run = IdentificationRunModel
    for chunk in _chunks(candidates):
        for candidate_id, fingerprint_id, algorithm in session.execute(
            select(candidate.id, run.fingerprint_id, FingerprintModel.algorithm)
            .select_from(candidate)
            .outerjoin(run, run.id == candidate.identification_run_id)
            .outerjoin(FingerprintModel, FingerprintModel.id == run.fingerprint_id)
            .where(candidate.id.in_(chunk))
        ):
            candidate_audio[str(candidate_id)] = (
                None if fingerprint_id is None else int(fingerprint_id),
                None if algorithm is None else str(algorithm),
            )
    for record, (_sequence, kind, origin, candidate_id, provider, decided_at) in latest.items():
        audio_id, audio_algorithm = candidate_audio.get(candidate_id, (None, None))
        found.setdefault(record, []).append(
            Evidence(
                kind="decision",
                at=decided_at,
                outcome="kept_unresolved" if kind == "kept_unresolved" else f"approved:{origin}",
                fingerprint_id=audio_id,
                fingerprint_algorithm=audio_algorithm,
                reviewer_values=provider == MANUAL_VALUES_PROVIDER,
            )
        )
    # The newest completed research run of each record (one pass over the completed runs).
    newest: dict[int, tuple[datetime, str, str, int, str]] = {}
    for record_id, run_id, disposition, fingerprint_id, algorithm, created_at in session.execute(
        select(
            run.inventory_record_id,
            run.id,
            run.final_disposition,
            run.fingerprint_id,
            FingerprintModel.algorithm,
            run.created_at,
        )
        .join(FingerprintModel, FingerprintModel.id == run.fingerprint_id)
        .where(run.status == "completed")
    ):
        record = int(record_id)
        at = _utc(created_at)
        if record in examined and (record not in newest or (at, str(run_id)) > newest[record][:2]):
            newest[record] = (
                at,
                str(run_id),
                str(disposition or ""),
                int(fingerprint_id),
                str(algorithm),
            )
    review_runs = sorted(
        run_id
        for _at, run_id, disposition, _f, _a in newest.values()
        if disposition == "review_required"
    )
    counts: Counter[str] = Counter()
    for chunk in _chunks(review_runs):
        for candidate_run, total in session.execute(
            select(candidate.identification_run_id, sa.func.count())
            .where(candidate.identification_run_id.in_(chunk))
            .group_by(candidate.identification_run_id)
        ):
            counts[str(candidate_run)] = int(total)
    for record, (at, run_id, disposition, fingerprint_id, algorithm) in newest.items():
        found.setdefault(record, []).append(
            Evidence(
                kind="run",
                at=at,
                outcome=disposition,
                fingerprint_id=fingerprint_id,
                fingerprint_algorithm=algorithm,
                candidate_count=counts.get(run_id, 0),
                reviewer_values=disposition == "manual_values",
            )
        )
    # The newest reviewer decision that closed research of each record.
    events = reviewer_decision_events.c
    decisions = reviewer_decisions.c
    closures: dict[int, Evidence] = {}
    for record_id, reason, occurred_at, algorithm, digest in session.execute(
        select(
            decisions.inventory_record_id,
            events.reason,
            events.occurred_at,
            decisions.fingerprint_algorithm,
            decisions.fingerprint_digest,
        )
        .select_from(
            reviewer_decision_events.join(reviewer_decisions, decisions.id == events.decision_id)
        )
        .where(events.event == "closed", events.reason.in_(("kept", "written")))
    ):
        record = int(record_id)
        at = _utc(occurred_at)
        if record in examined and (record not in closures or at > closures[record].at):
            closures[record] = Evidence(
                kind="closure",
                at=at,
                outcome=str(reason),
                fingerprint_algorithm=None if algorithm is None else str(algorithm),
                fingerprint_digest=None if digest is None else str(digest),
            )
    for record, closure in closures.items():
        found.setdefault(record, []).append(closure)
    return found


# -- helpers -------------------------------------------------------------------------------


def _same_fingerprint(fingerprint_id: int | None) -> sa.ColumnElement[bool]:
    column = InventoryRecordModel.current_fingerprint_id
    return column.is_(None) if fingerprint_id is None else column == fingerprint_id


def _reasons(reasons: Sequence[str] | None) -> frozenset[str] | None:
    if reasons is None:
        return None
    wanted = frozenset(str(reason) for reason in reasons)
    unknown = sorted(wanted - set(REPAIR_REASONS))
    if unknown or not wanted:
        raise IdentificationRepairError(
            "reasons names 1 or more of: "
            + ", ".join(REPAIR_REASONS)
            + (f" (unknown: {', '.join(unknown)})" if unknown else "")
        )
    return wanted


def _summary(
    plan: RepairPlan,
    changes: Sequence[Classification],
    *,
    paths: Sequence[Path] | None,
    reasons: frozenset[str] | None,
) -> dict[str, Any]:
    by_reason = Counter(change.reason for change in changes)
    by_state = Counter(str(change.state) for change in changes)
    unclassified = Counter(item.reason for item in plan.unclassified)
    excluded = Counter(
        item.reason
        for item in plan.classified
        if reasons is not None and item.reason not in reasons
    )
    return {
        "scope": "library" if paths is None else "paths",
        "examined": plan.examined,
        "changes": len(changes),
        "by_state": {
            state: by_state.get(state, 0) for state in ("identified", "ambiguous", "unresolved")
        },
        "by_reason": {reason: by_reason[reason] for reason in REPAIR_REASONS if by_reason[reason]},
        "excluded_by_reason": dict(sorted(excluded.items())),
        "unclassified": len(plan.unclassified),
        "unclassified_by_reason": {
            reason: unclassified[reason] for reason in UNCLASSIFIED_REASONS if unclassified[reason]
        },
        "reasons": None if reasons is None else sorted(reasons),
        "media_changed": False,
    }


def _item(item: Classification) -> dict[str, Any]:
    return {
        "path": item.path,
        "inventory_record_id": item.record_id,
        "from": "not_started",
        "to": item.state,
        "reason": item.reason,
        "evidence_at": None if item.evidence_at is None else item.evidence_at.isoformat(),
    }


def _digest(
    changes: Iterable[Classification],
    *,
    paths: Sequence[Path] | None,
    reasons: frozenset[str] | None,
) -> str:
    document = {
        "operation": "library.identification.repair",
        "scope": None if paths is None else sorted({normalize_path(Path(p)) for p in paths}),
        "reasons": None if reasons is None else sorted(reasons),
        "changes": [
            [change.record_id, change.current_fingerprint_id, change.state, change.reason]
            for change in changes
        ],
    }
    return hashlib.sha256(
        json.dumps(document, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _chunks[T](values: Sequence[T]) -> Iterable[list[T]]:
    for start in range(0, len(values), _CHUNK):
        yield list(values[start : start + _CHUNK])


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


__all__ = [
    "REPAIR_REASONS",
    "UNCLASSIFIED_REASONS",
    "Classification",
    "Evidence",
    "IdentificationRepairError",
    "IdentificationRepairService",
    "RecordFacts",
    "classify",
]
