"""``review.approval_divergence.*``: approvals that wrote other values than their candidate
(0.8.x, unreleased; part C).

The classification is ``application/approval_divergence.py``'s (see there for the example
and the classes). This module reads the Library and changes the database:

* :meth:`ApprovalDivergenceOperations.audit` (``review.approval_divergence.audit``, read-only):
  every current Library file's newest approval of a research candidate (transaction-only
  decisions such as a genre repair are no approval of the file) whose written title, artist,
  album, album artist or date differs from its candidate's, while the file still carries the
  written album. A file whose album since became the candidate's is counted ``resolved_since``,
  one that carries a third album ``changed_since``; neither is listed. Each listed file has the
  written and the candidate's values, the fields that differ and their class; counts per class,
  origin, provider and month. Manual approvals (``owner_values``) are counted only, never listed:
  they are exempt from every album recheck.
* :meth:`preview_reopen` / :meth:`execute_reopen` (``review.approval_divergence.reopen.*``):
  ``genuine`` rows (``include_unclear`` adds ``unclear`` ones) go back to Review as proposals of
  their candidate's values, never written. Each reopened file gets a new completed
  identification run (resolver ``approval-divergence-v1``) on its current bytes and fingerprint,
  holding a copy of the candidate (values, scores, research sentence and evidence) whose
  sentence ends with the reason in plain words, shown in Review's Why area ("An earlier automatic
  approval wrote the file's old compilation album instead of this proposal."); the file's Review
  state becomes ``required``. What the file's record held before is journaled on the copy as an
  evidence row (kind ``approval_divergence_reopen``) bound to the run id.
* :meth:`undo_reopen` (``review.approval_divergence.reopen.undo``): each reopened file still
  waiting in Review with that proposal gets its record back as it was (its run, Review and
  identification state); the copy becomes a rejected candidate. A file decided since is left
  as it is and reported.
* :meth:`follow_up` (``kept_release_follow_up`` = ``review``, the default): after Full Auto's
  identity-only writes, the ``genuine`` ones among them are reopened at once.

Nothing here writes a file; research history is never deleted (the database's history guards).
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from beatneat.application.approval_divergence import (
    CLASSES,
    REASONS,
    REOPEN_COMPILATION_MARKER,
    REOPEN_COMPILATION_REASON,
    REOPEN_KEPT_ALBUM_MARKER,
    REOPEN_KEPT_ALBUM_REASON,
    Classification,
    Values,
    classify,
    folded,
    policy_from,
)
from beatneat.application.why_builder import WhyCandidate, WhyContext, WhyEvidence, why_record
from beatneat.db.models import (
    CandidateEvidenceModel,
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
)
from beatneat.db.repositories import normalize_path
from beatneat.domain.identification import KEPT_RELEASE_PROVIDER, TRANSACTION_ONLY_PROVIDERS
from beatneat.domain.pipeline import IdentificationState, ReviewState

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

AUDIT_OPERATION: Final = "review.approval_divergence.audit"
PREVIEW_OPERATION: Final = "review.approval_divergence.reopen.preview"
EXECUTE_OPERATION: Final = "review.approval_divergence.reopen.execute"
UNDO_OPERATION: Final = "review.approval_divergence.reopen.undo"
REOPEN_RUN_VERSION: Final = "approval-divergence-v1"
REOPEN_DISPOSITION: Final = "reopened_for_review"
REOPEN_UNDONE_DISPOSITION: Final = "reopen_undone"
REOPEN_EVIDENCE_KIND: Final = "approval_divergence_reopen"
MAX_LIMIT: Final = 5_000
MAX_REOPEN: Final = 500
# Review's queue shows a proposal from this release confidence (``review_repository``), or one
# with an evidence row of these kinds.
_REVIEW_FLOOR: Final = 0.44
_GOVERNED_EVIDENCE: Final = frozenset(
    {"original_album_web_search", "compilation_only_fallback", "filename_only_identity"}
)
_MANUAL_ANCHOR_ALGORITHM: Final = "manual"
_UNAVAILABLE: Final = ("unavailable", "error")


@dataclass(frozen=True, slots=True)
class _Row:
    record_id: int
    path: str
    record_status: str
    review_state: str
    size_bytes: int
    modified_time_ns: int
    current_album: str | None
    current_album_artist: str | None
    decision_id: str
    decided_at: str
    origin: str
    decision_provider: str
    keep_current_filename: bool
    candidate_id: str
    candidate_provider: str
    candidate_status: str
    written: Values
    candidate: Values
    candidate_summary: str


_ROWS_SQL: Final = """
    WITH newest AS (
        SELECT inventory_record_id AS record_id, max(sequence) AS sequence
        FROM review_decisions
        WHERE decision = 'approved' AND provider NOT IN ({excluded})
        GROUP BY inventory_record_id
    )
    SELECT i.id, i.path, i.status, i.review_state, i.size_bytes, i.modified_time_ns,
           i.album, i.album_artist,
           d.id, d.decided_at, d.origin, d.provider, d.keep_current_filename,
           d.proposed_title, d.proposed_artist, d.proposed_album, d.proposed_date,
           c.id, c.provider, c.status, c.title, c.artist, c.album, c.album_artist,
           coalesce(c.original_release_date, c.release_date), c.query_summary
    FROM newest AS n
    JOIN review_decisions AS d ON d.sequence = n.sequence
    JOIN identification_candidates AS c ON c.id = d.candidate_id
    JOIN inventory_records AS i ON i.id = d.inventory_record_id
    WHERE i.status NOT IN ('unavailable', 'error'){scope}
"""
_PATH_CHUNK: Final = 400


def _rows(session: Session, normalized_paths: Sequence[str] | None = None) -> list[_Row]:
    """The newest approval of every current file (or of the named normalized paths)."""

    excluded = ", ".join(f"'{provider}'" for provider in sorted(TRANSACTION_ONLY_PROVIDERS))
    if normalized_paths is None:
        rows = list(
            session.execute(text(_ROWS_SQL.format(excluded=excluded, scope=""))).all()  # nosec B608
        )
    else:
        rows = []
        keys = list(dict.fromkeys(normalized_paths))
        for start in range(0, len(keys), _PATH_CHUNK):
            chunk = keys[start : start + _PATH_CHUNK]
            names = ", ".join(f":p{index}" for index in range(len(chunk)))
            statement = text(
                _ROWS_SQL.format(  # nosec B608 - fixed SQL; values are bound
                    excluded=excluded,
                    scope=f" AND i.normalized_path IN ({names})",
                )
            )
            rows.extend(
                session.execute(
                    statement, {f"p{index}": key for index, key in enumerate(chunk)}
                ).all()
            )
    found: list[_Row] = []
    for row in rows:
        found.append(
            _Row(
                record_id=int(row[0]),
                path=str(row[1]),
                record_status=str(row[2]),
                review_state=str(row[3]),
                size_bytes=int(row[4] or 0),
                modified_time_ns=int(row[5] or 0),
                current_album=row[6],
                current_album_artist=row[7],
                decision_id=str(row[8]),
                decided_at=str(row[9]),
                origin=str(row[10]),
                decision_provider=str(row[11]),
                keep_current_filename=bool(row[12]),
                written=Values(
                    title=row[13],
                    artist=row[14],
                    album=row[15],
                    album_artist=row[7],
                    date=row[16],
                ),
                candidate_id=str(row[17]),
                candidate_provider=str(row[18]),
                candidate_status=str(row[19]),
                candidate=Values(
                    title=row[20],
                    artist=row[21],
                    album=row[22],
                    album_artist=row[23],
                    date=row[24],
                ),
                candidate_summary=str(row[25] or ""),
            )
        )
    return found


def _currency(row: _Row) -> str:
    """Whether the file still carries the written album: ``current``, ``resolved_since`` (its
    album is the candidate's now) or ``changed_since`` (a third album)."""

    if folded(row.current_album) == folded(row.written.album):
        return "current"
    if row.candidate.album and folded(row.current_album) == folded(row.candidate.album):
        return "resolved_since"
    return "changed_since"


def _item(row: _Row, result: Classification) -> dict[str, Any]:
    return {
        "path": row.path,
        "record_id": row.record_id,
        "class": result.divergence_class,
        "reason": result.reason,
        "reason_text": result.reason_text,
        "fields": dict(result.fields),
        "written": row.written.document(),
        "candidate": row.candidate.document(),
        "written_role": result.written_role,
        "candidate_role": result.candidate_role,
        "decision_id": row.decision_id,
        "decided_at": row.decided_at,
        "origin": row.origin,
        "decision_provider": row.decision_provider,
        "kept_release": row.decision_provider == KEPT_RELEASE_PROVIDER,
        "keep_current_filename": row.keep_current_filename,
        "candidate_id": row.candidate_id,
        "candidate_provider": row.candidate_provider,
        "candidate_status": row.candidate_status,
        "review_state": row.review_state,
    }


class ApprovalDivergenceOperations:
    """``review.approval_divergence.*`` over one service (see the module)."""

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- the audit ------------------------------------------------------------------------------

    def _classified(
        self, paths: Sequence[Path] | None = None
    ) -> tuple[list[tuple[_Row, Classification]], Counter[str], int]:
        """Every current approval that diverges, classified; the counts of the rows left out
        (``resolved_since``, ``changed_since``) and of named paths that are no current file."""

        settings = self._service._settings()
        policy = policy_from(settings)
        wanted = None if paths is None else [normalize_path(Path(path)) for path in paths]
        with self._service.session_factory() as session:
            rows = _rows(session, wanted)
            unknown = 0
            if wanted is not None:
                keys = list(dict.fromkeys(wanted))
                unknown = len(keys)
                for start in range(0, len(keys), _PATH_CHUNK):
                    part = keys[start : start + _PATH_CHUNK]
                    matched = session.scalars(
                        select(InventoryRecordModel.normalized_path).where(
                            InventoryRecordModel.normalized_path.in_(part),
                            InventoryRecordModel.status.not_in(_UNAVAILABLE),
                        )
                    )
                    unknown -= sum(1 for _ in matched)
        left_out: Counter[str] = Counter()
        found: list[tuple[_Row, Classification]] = []
        for row in rows:
            result = classify(
                origin=row.origin,
                decision_provider=row.decision_provider,
                candidate_provider=row.candidate_provider,
                written=row.written,
                candidate=row.candidate,
                candidate_summary=row.candidate_summary,
                policy=policy,
            )
            if result is None:
                continue
            currency = _currency(row)
            if currency != "current":
                left_out[currency] += 1
                continue
            found.append((row, result))
        found.sort(key=lambda pair: (CLASSES.index(pair[1].divergence_class), pair[0].decided_at))
        return found, left_out, unknown

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        classes: Sequence[str] | None = None,
        limit: int = 200,
        offset: int = 0,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``review.approval_divergence.audit`` (read-only; see the module)."""

        del is_cancelled  # one database read: nothing to stop between
        if paths is not None and not paths:
            raise ValueError("Choose at least one file.")
        if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_LIMIT:
            raise ValueError(f"limit is 1-{MAX_LIMIT:,}.")
        if isinstance(offset, bool) or int(offset) < 0:
            raise ValueError("offset is 0 or more.")
        wanted = _classes(classes)
        if progress is not None:
            progress(0, 1, "Reading the approvals.")
        found, left_out, unknown = self._classified(paths)
        counts = Counter(result.divergence_class for _row, result in found)
        listed_pairs = [
            pair
            for pair in found
            if pair[1].divergence_class in wanted and pair[1].divergence_class != "owner_values"
        ]
        page = listed_pairs[int(offset) : int(offset) + int(limit)]
        items = [_item(row, result) for row, result in page]
        if progress is not None:
            progress(1, 1, f"{len(found):,} approvals wrote other values than their candidate.")
        owners = [row for row, result in found if result.divergence_class == "owner_values"]
        return {
            "read_only": True,
            "status": "completed",
            "scope": "paths" if paths is not None else "library",
            "counts": {
                **{name: counts.get(name, 0) for name in CLASSES},
                "total": len(found),
                "resolved_since": left_out.get("resolved_since", 0),
                "changed_since": left_out.get("changed_since", 0),
                "not_current_inventory": unknown,
                "kept_release": sum(
                    row.decision_provider == KEPT_RELEASE_PROVIDER for row, _result in found
                ),
                "by_origin": dict(Counter(row.origin for row, _result in found)),
                "by_provider": dict(
                    Counter(row.candidate_provider for row, _result in found).most_common(10)
                ),
                "by_month": dict(sorted(Counter(row.decided_at[:7] for row, _r in found).items())),
                "by_reason": dict(Counter(result.reason for _row, result in found).most_common()),
                "owner_values_by_provider": dict(
                    Counter(row.decision_provider for row in owners).most_common(10)
                ),
            },
            "classes": {name: REASONS_BY_CLASS[name] for name in CLASSES},
            "items": items,
            "count": len(items),
            "offset": int(offset),
            "limit": int(limit),
            "listed_total": len(listed_pairs),
            "truncated": int(offset) + int(limit) < len(listed_pairs),
            "next_offset": (
                int(offset) + int(limit) if int(offset) + int(limit) < len(listed_pairs) else None
            ),
            "paths": [item["path"] for item in items],
            "guidance": (
                f"genuine rows go back to Review as proposals of their candidate's values "
                f"with {PREVIEW_OPERATION} and {EXECUTE_OPERATION} (never written; "
                f"{UNDO_OPERATION} reverses it). Manual approvals are the reviewer's own "
                f"values and are counted only."
            ),
        }

    # -- the reopen -----------------------------------------------------------------------------

    def _reopen_items(
        self,
        *,
        paths: Sequence[Path] | None,
        include_unclear: bool,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        allowed = {"genuine", "unclear"} if include_unclear else {"genuine"}
        found, _left_out, _unknown = self._classified(paths)
        ready: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        with self._service.session_factory() as session:
            for row, result in found:
                if result.divergence_class not in allowed:
                    if paths is not None:
                        refused.append(
                            {
                                "path": row.path,
                                "reason": f"class_{result.divergence_class}",
                                "message": result.reason_text,
                            }
                        )
                    continue
                item = _item(row, result)
                problem = _reopen_problem(session, row)
                if problem is not None:
                    refused.append({"path": row.path, "reason": problem[0], "message": problem[1]})
                    continue
                item["reopen_reason"] = _reopen_reason(result)
                ready.append(item)
        return ready, refused

    def preview_reopen(
        self, *, paths: Sequence[Path] | None = None, include_unclear: bool = False
    ) -> dict[str, Any]:
        """``review.approval_divergence.reopen.preview`` (read-only)."""

        if paths is not None and not 1 <= len(paths) <= MAX_REOPEN:
            raise ValueError(f"paths names 1-{MAX_REOPEN} files.")
        ready, refused = self._reopen_items(paths=paths, include_unclear=include_unclear)
        if paths is None and len(ready) > MAX_REOPEN:
            ready = ready[:MAX_REOPEN]
        return {
            "files": ready,
            "file_count": len(ready),
            "refused": refused,
            "refused_count": len(refused),
            "include_unclear": include_unclear,
            "confirmation_id": _confirmation(ready, include_unclear) if ready else None,
            "executable": bool(ready),
            "media_changed": False,
            "summary": (
                f"{len(ready):,} file(s) would go back to Review as proposals of their "
                "candidate's values; no file is written."
            ),
        }

    def execute_reopen(
        self,
        *,
        confirmation_id: str,
        paths: Sequence[Path] | None = None,
        include_unclear: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """``review.approval_divergence.reopen.execute``: the preview's files back to Review."""

        current = self.preview_reopen(paths=paths, include_unclear=include_unclear)
        if not current["executable"] or current["confirmation_id"] != confirmation_id:
            raise ValueError("The confirmation does not match the current reopen preview.")
        run_id = uuid.uuid4().hex
        results = self._reopen(
            current["files"], run_id=run_id, is_cancelled=is_cancelled, progress=progress
        )
        reopened = [result for result in results if result["state"] == "reopened"]
        return {
            "run_id": run_id,
            "results": results,
            "file_count": len(reopened),
            "failed_count": sum(result["state"] == "failed" for result in results),
            "not_started_count": sum(result["state"] == "not_started" for result in results),
            "refused": current["refused"],
            "media_changed": False,
            "undo": {
                "available": bool(reopened),
                "operation": UNDO_OPERATION,
                "operation_id": run_id,
                "arguments": {"run_id": run_id},
            },
        }

    def _reopen(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        run_id: str,
        is_cancelled: Callable[[], bool] | None = None,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        self._fingerprint_first(items)
        for number, item in enumerate(items, start=1):
            if is_cancelled is not None and is_cancelled():
                results.append({"path": item["path"], "state": "not_started", "cancelled": True})
                continue
            if progress is not None:
                progress(number - 1, len(items), Path(str(item["path"])).name)
            try:
                with self._service.session_factory.begin() as session:
                    reopened = _reopen_one(session, item, run_id=run_id)
            except (ValueError, RuntimeError) as error:
                results.append({"path": item["path"], "state": "failed", "error": str(error)})
                continue
            results.append({"path": item["path"], "state": "reopened", **reopened})
        if progress is not None:
            progress(len(items), len(items), "done")
        return results

    def _fingerprint_first(self, items: Sequence[Mapping[str, Any]]) -> None:
        """A reopened proposal stands on the file's fingerprint: a file a write left without
        one is fingerprinted first when Chromaprint can (a later fingerprint would reset its
        Review state); otherwise its proposal stands on a source-bound anchor."""

        with self._service.session_factory() as session:
            missing = [
                str(item["path"])
                for item in items
                if (record := session.get(InventoryRecordModel, int(item["record_id"]))) is not None
                and record.current_fingerprint_id is None
            ]
        for start in range(0, len(missing), 256):
            chunk = [Path(path) for path in missing[start : start + 256]]
            with suppress(Exception):  # never blocking: the anchor stands in
                self._service.fingerprint(chunk)

    def undo_reopen(self, *, run_id: str) -> dict[str, Any]:
        """``review.approval_divergence.reopen.undo`` (see the module)."""

        if not run_id or len(run_id) != 32 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("run_id is a reopen run's 32-character id.")
        results: list[dict[str, Any]] = []
        with self._service.session_factory.begin() as session:
            entries = session.execute(
                select(CandidateEvidenceModel.candidate_id, CandidateEvidenceModel.summary).where(
                    CandidateEvidenceModel.kind == REOPEN_EVIDENCE_KIND,
                    CandidateEvidenceModel.summary.contains(f'"run_id":"{run_id}"'),
                )
            ).all()
            if not entries:
                raise ValueError("No such reopen run.")
            for candidate_id, summary in entries:
                results.append(_undo_one(session, str(candidate_id), json.loads(summary)))
        restored = [result for result in results if result["state"] == "restored"]
        return {
            "run_id": run_id,
            "results": results,
            "restored_count": len(restored),
            "left_count": len(results) - len(restored),
            "media_changed": False,
        }

    # -- Full Auto's follow-up ------------------------------------------------------------------

    def follow_up(self, paths: Sequence[Path]) -> dict[str, Any] | None:
        """``kept_release_follow_up`` = ``review``: reopen the ``genuine`` ones among files whose
        newest approval is a ``kept-release`` decision (Full Auto's identity-only writes).
        Returns None when the setting is ``audit_only`` or nothing was named."""

        if not paths or self._service._settings().kept_release_follow_up != "review":
            return None
        try:
            found, _left_out, _unknown = self._classified(paths)
        except Exception as error:  # never blocking Full Auto
            return {"status": "failed", "error": str(error)[:300]}
        kept = [
            (row, result) for row, result in found if row.decision_provider == KEPT_RELEASE_PROVIDER
        ]
        classes = Counter(result.divergence_class for _row, result in kept)
        ready: list[dict[str, Any]] = []
        refused: list[dict[str, Any]] = []
        with self._service.session_factory() as session:
            for row, result in kept:
                if result.divergence_class != "genuine":
                    continue
                problem = _reopen_problem(session, row)
                if problem is not None:
                    refused.append({"path": row.path, "reason": problem[0]})
                    continue
                item = _item(row, result)
                item["reopen_reason"] = _reopen_reason(result)
                ready.append(item)
        run_id = uuid.uuid4().hex
        results = self._reopen(ready, run_id=run_id) if ready else []
        reopened = [result["path"] for result in results if result["state"] == "reopened"]
        return {
            "status": "completed",
            "setting": "review",
            "kept_release_count": len(kept),
            "classes": dict(classes),
            "reopened_count": len(reopened),
            "reopened_paths": reopened,
            "refused": refused,
            "failed": [result for result in results if result["state"] == "failed"],
            "undo": (
                {"operation": UNDO_OPERATION, "arguments": {"run_id": run_id}} if reopened else None
            ),
        }


REASONS_BY_CLASS: Final[Mapping[str, str]] = {
    "genuine": (
        "The file carries another album than its candidate and the rules choose the candidate; "
        "it can go back to Review."
    ),
    "legitimate": "The written values are right by the current rules.",
    "punctuation_only": "Only punctuation, capitals or look-alike characters differ.",
    "unclear": "The rules cannot order the two albums without a person.",
    "owner_values": REASONS["owner_values"],
}


def _classes(classes: Sequence[str] | None) -> set[str]:
    if classes is None:
        return set(CLASSES)
    unknown = sorted(set(classes) - set(CLASSES))
    if unknown:
        raise ValueError(f"Unknown class: {unknown[0]} (choose from {', '.join(CLASSES)}).")
    return set(classes)


def _reopen_reason(result: Classification) -> str:
    return (
        REOPEN_COMPILATION_REASON
        if result.written_role in {"compilation", "va_original"}
        else REOPEN_KEPT_ALBUM_REASON
    )


def _reopen_problem(session: Session, row: _Row) -> tuple[str, str] | None:
    """Why one file cannot go back to Review now, or None."""

    record = session.get(InventoryRecordModel, row.record_id)
    if record is None or record.status in _UNAVAILABLE:
        return "unavailable", "The file is not available; rescan it first."
    if record.review_state in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value}:
        return (
            "in_review",
            "The file already waits in Review or for its Apply; decide it there.",
        )
    if record.current_identification_run_id is not None:
        run = session.get(IdentificationRunModel, record.current_identification_run_id)
        if run is not None and run.status in {"queued", "running"}:
            return "research_running", "Research for this file is running; try after it."
    candidate = session.get(IdentificationCandidateModel, row.candidate_id)
    if candidate is None:
        return "candidate_missing", "The candidate is no longer stored."
    if (candidate.release_confidence_score or 0.0) < _REVIEW_FLOOR and not session.scalar(
        select(CandidateEvidenceModel.id)
        .where(
            CandidateEvidenceModel.candidate_id == candidate.id,
            CandidateEvidenceModel.kind.in_(sorted(_GOVERNED_EVIDENCE)),
        )
        .limit(1)
    ):
        return (
            "below_review_floor",
            "The candidate's release confidence is below what Review shows; research the file "
            "again instead.",
        )
    return None


def _before(record: InventoryRecordModel) -> dict[str, Any]:
    identified = record.identified_at
    return {
        "current_identification_run_id": record.current_identification_run_id,
        "current_fingerprint_id": record.current_fingerprint_id,
        "identification_state": record.identification_state,
        "review_state": record.review_state,
        "unresolved_reason": record.unresolved_reason,
        "candidate_count": int(record.candidate_count or 0),
        "confidence_score": record.confidence_score,
        "recording_confidence_band": record.recording_confidence_band,
        "release_confidence_score": record.release_confidence_score,
        "release_confidence_band": record.release_confidence_band,
        "identified_at": None if identified is None else identified.isoformat(),
        "size_bytes": record.size_bytes,
        "modified_time_ns": record.modified_time_ns,
    }


def _anchor(session: Session, record: InventoryRecordModel, now: datetime) -> int:
    """A source-bound fingerprint anchor for a file without a fingerprint (the manual-values
    run's, ``review_repository.begin_manual_values_run``)."""

    payload = (
        f"{_MANUAL_ANCHOR_ALGORITHM}:v1:{record.id}:{record.size_bytes}:"
        f"{record.modified_time_ns}\nNo fingerprint: a proposal reopened for Review after an "
        "approval that kept other values."
    )
    duration = record.duration_seconds
    duration_ms = (
        round(duration * 1000)
        if isinstance(duration, int | float)
        and not isinstance(duration, bool)
        and math.isfinite(duration)
        and duration > 0
        else 0
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    session.execute(
        sqlite_insert(FingerprintModel)
        .values(
            algorithm=_MANUAL_ANCHOR_ALGORITHM,
            algorithm_version="1",
            duration_ms=duration_ms,
            fingerprint_payload=payload,
            fingerprint_digest=digest,
            generated_at=now,
        )
        .on_conflict_do_nothing(
            index_elements=(
                FingerprintModel.algorithm,
                FingerprintModel.algorithm_version,
                FingerprintModel.duration_ms,
                FingerprintModel.fingerprint_digest,
            )
        )
    )
    found = session.scalar(
        select(FingerprintModel.id).where(
            FingerprintModel.algorithm == _MANUAL_ANCHOR_ALGORITHM,
            FingerprintModel.algorithm_version == "1",
            FingerprintModel.duration_ms == duration_ms,
            FingerprintModel.fingerprint_digest == digest,
        )
    )
    if found is None:
        raise RuntimeError("The fingerprint anchor was not retained.")
    return int(found)


def _reopen_one(session: Session, item: Mapping[str, Any], *, run_id: str) -> dict[str, Any]:
    """One file back to Review (see the module); inside the caller's transaction."""

    record = session.get(InventoryRecordModel, int(item["record_id"]))
    source = session.get(IdentificationCandidateModel, str(item["candidate_id"]))
    if record is None or source is None:
        raise ValueError("The file or its candidate is no longer stored.")
    if record.review_state in {ReviewState.REQUIRED.value, ReviewState.APPROVED.value}:
        raise ValueError("The file waits in Review already.")
    if folded(record.album) != folded(item["written"]["album"]):
        raise ValueError("The file's album changed after the preview.")
    now = datetime.now(UTC)
    before = _before(record)
    fingerprint_id = record.current_fingerprint_id
    if fingerprint_id is None:
        fingerprint_id = _anchor(session, record, now)
        record.current_fingerprint_id = fingerprint_id
    reason = str(item.get("reopen_reason") or REOPEN_KEPT_ALBUM_REASON)
    marker = (
        REOPEN_COMPILATION_MARKER
        if reason == REOPEN_COMPILATION_REASON
        else REOPEN_KEPT_ALBUM_MARKER
    )
    run = IdentificationRunModel(
        id=str(uuid.uuid4()),
        inventory_record_id=record.id,
        fingerprint_id=fingerprint_id,
        source_size_bytes=record.size_bytes,
        source_modified_time_ns=record.modified_time_ns,
        resolver_version=REOPEN_RUN_VERSION,
        scoring_policy_version=REOPEN_RUN_VERSION,
        status="completed",
        final_disposition=REOPEN_DISPOSITION,
        summary=(
            f"Proposal reopened for Review: {reason} The approval "
            f"{item['decision_id']} named candidate {source.id}; reopen run {run_id}."
        )[:1000],
        created_at=now,
        started_at=now,
        completed_at=now,
    )
    session.add(run)
    session.flush()
    summary = f"{source.query_summary.rstrip()} {marker}."
    copy = IdentificationCandidateModel(
        id=str(uuid.uuid4()),
        inventory_record_id=record.id,
        identification_run_id=run.id,
        provider=source.provider,
        provider_recording_id=source.provider_recording_id,
        provider_release_id=source.provider_release_id,
        title=source.title,
        artist=source.artist,
        album=source.album,
        release_group_id=source.release_group_id,
        release_date=source.release_date,
        original_release_date=source.original_release_date,
        edition=source.edition,
        genre=source.genre,
        composer=source.composer,
        producer=source.producer,
        publisher=source.publisher,
        release_track_number=source.release_track_number,
        release_track_total=source.release_track_total,
        release_disc_number=source.release_disc_number,
        release_disc_total=source.release_disc_total,
        album_artist=source.album_artist,
        source_url=source.source_url,
        confidence_score=source.confidence_score,
        recording_confidence_score=source.recording_confidence_score,
        recording_confidence_band=source.recording_confidence_band,
        release_confidence_score=source.release_confidence_score,
        release_confidence_band=source.release_confidence_band,
        rank=1,
        status="proposed",
        query_summary=summary,
        retrieved_at=source.retrieved_at,
    )
    evidence = list(
        session.scalars(
            select(CandidateEvidenceModel)
            .where(CandidateEvidenceModel.candidate_id == source.id)
            .order_by(CandidateEvidenceModel.id)
        ).all()
    )
    copy.why_json = why_record(
        WhyCandidate(
            provider=copy.provider,
            query_summary=summary,
            title=copy.title,
            artist=copy.artist,
            album=copy.album,
            album_artist=copy.album_artist,
            date=copy.original_release_date or copy.release_date,
            genre=copy.genre,
            edition=copy.edition,
            track_number=copy.release_track_number,
            track_total=copy.release_track_total,
            disc_number=copy.release_disc_number,
            disc_total=copy.release_disc_total,
            confidence=copy.confidence_score,
            recording_confidence=copy.recording_confidence_score,
            release_confidence=copy.release_confidence_score,
            retrieved_on=None,
            evidence=tuple(
                WhyEvidence(row.source, row.kind, bool(row.supports), row.summary)
                for row in evidence
            ),
        ),
        WhyContext(
            path=record.path,
            title=record.title,
            artist=record.artist,
            album=record.album,
            album_artist=record.album_artist,
            date=record.date,
            genre=record.genre,
        ),
    )
    session.add(copy)
    session.flush()
    for row in evidence:
        session.add(
            CandidateEvidenceModel(
                candidate_id=copy.id,
                source=row.source,
                kind=row.kind,
                supports=row.supports,
                weight=row.weight,
                summary=row.summary,
                source_url=row.source_url,
                retrieved_at=row.retrieved_at,
            )
        )
    session.add(
        CandidateEvidenceModel(
            candidate_id=copy.id,
            source="mp3-cleaner",
            kind=REOPEN_EVIDENCE_KIND,
            supports=True,
            weight=0.0,
            summary=json.dumps(
                {
                    "run_id": run_id,
                    "identification_run_id": run.id,
                    "decision_id": item["decision_id"],
                    "source_candidate_id": source.id,
                    "class": item["class"],
                    "reason": reason,
                    "before": before,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            source_url=None,
            retrieved_at=now,
        )
    )
    record.current_identification_run_id = run.id
    record.identification_state = IdentificationState.IDENTIFIED.value
    record.review_state = ReviewState.REQUIRED.value
    record.candidate_count = 1
    record.confidence_score = copy.recording_confidence_score
    record.recording_confidence_band = copy.recording_confidence_band or "unmatched"
    record.release_confidence_score = copy.release_confidence_score
    record.release_confidence_band = copy.release_confidence_band or "unmatched"
    record.unresolved_reason = reason
    if record.identified_at is None:
        record.identified_at = now
    record.pipeline_updated_at = now
    session.flush()
    return {
        "identification_run_id": run.id,
        "candidate_id": copy.id,
        "source_candidate_id": source.id,
        "decision_id": item["decision_id"],
        "reason": reason,
    }


def _undo_one(session: Session, candidate_id: str, entry: Mapping[str, Any]) -> dict[str, Any]:
    copy = session.get(IdentificationCandidateModel, candidate_id)
    record = None if copy is None else session.get(InventoryRecordModel, copy.inventory_record_id)
    path = None if record is None else record.path
    if copy is None or record is None:
        return {"candidate_id": candidate_id, "state": "left", "reason": "missing"}
    if (
        record.current_identification_run_id != entry.get("identification_run_id")
        or record.review_state != ReviewState.REQUIRED.value
        or copy.status != "proposed"
    ):
        return {
            "path": path,
            "candidate_id": candidate_id,
            "state": "left",
            "reason": "decided_since",
            "message": "The proposal was decided or researched again since; it stays.",
        }
    before = dict(entry.get("before") or {})
    if (
        before.get("size_bytes") != record.size_bytes
        or before.get("modified_time_ns") != record.modified_time_ns
    ):
        return {
            "path": path,
            "candidate_id": candidate_id,
            "state": "left",
            "reason": "file_changed",
        }
    copy.status = "rejected"
    run = session.get(IdentificationRunModel, entry.get("identification_run_id"))
    if run is not None:
        run.final_disposition = REOPEN_UNDONE_DISPOSITION
    record.current_identification_run_id = before.get("current_identification_run_id")
    record.current_fingerprint_id = before.get("current_fingerprint_id")
    record.identification_state = str(
        before.get("identification_state") or IdentificationState.IDENTIFIED.value
    )
    record.review_state = str(before.get("review_state") or ReviewState.NOT_READY.value)
    record.unresolved_reason = before.get("unresolved_reason")
    record.candidate_count = int(before.get("candidate_count") or 0)
    record.confidence_score = before.get("confidence_score")
    record.recording_confidence_band = str(before.get("recording_confidence_band") or "unmatched")
    record.release_confidence_score = before.get("release_confidence_score")
    record.release_confidence_band = str(before.get("release_confidence_band") or "unmatched")
    identified = before.get("identified_at")
    record.identified_at = None if not identified else datetime.fromisoformat(str(identified))
    record.pipeline_updated_at = datetime.now(UTC)
    session.flush()
    return {"path": path, "candidate_id": candidate_id, "state": "restored"}


def _confirmation(items: Sequence[Mapping[str, Any]], include_unclear: bool) -> str:
    bound = [
        {
            "record_id": item["record_id"],
            "decision_id": item["decision_id"],
            "candidate_id": item["candidate_id"],
            "album": item["written"]["album"],
            "class": item["class"],
        }
        for item in items
    ]
    payload = json.dumps({"include_unclear": include_unclear, "items": bound}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


__all__ = [
    "AUDIT_OPERATION",
    "EXECUTE_OPERATION",
    "PREVIEW_OPERATION",
    "REOPEN_COMPILATION_MARKER",
    "REOPEN_COMPILATION_REASON",
    "REOPEN_EVIDENCE_KIND",
    "REOPEN_KEPT_ALBUM_MARKER",
    "REOPEN_KEPT_ALBUM_REASON",
    "UNDO_OPERATION",
    "ApprovalDivergenceOperations",
]
