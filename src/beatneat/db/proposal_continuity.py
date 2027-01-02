"""Carry the current proposal, never execution authority, through a source change."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, update
from sqlalchemy.orm import Session

from beatneat.db.models import IdentificationCandidateModel as Candidate
from beatneat.db.models import (
    IdentificationRunModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.models import InventoryRecordModel as Song
from beatneat.db.models import ReviewDecisionModel as Decision
from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS
from beatneat.domain.pipeline import (
    LOOKING_UP,
    RECORDING_CHECK_REASONS,
    ReviewState,
    confidence_band_for,
    release_confidence_band_for,
)

if TYPE_CHECKING:
    from beatneat.db.repositories import InventoryRecord

RESEARCH_CHANGED = (
    "The new result no longer matches your approval. Check the proposal and approve it again."
)
NOW_CHANGED = "The values under Now changed. Check the proposal and approve it again."
PRIOR_REVIEW = "review_before_write"
_VALUES = "review.values_changed"
_RESEARCH = "review.research_changed"
_NOTICES = {_VALUES: NOW_CHANGED, _RESEARCH: RESEARCH_CHANGED}


def _cause(reason: str | None) -> str | None:
    """One reader for the two explanations stored before the reason codes."""
    if reason == NOW_CHANGED:
        return _VALUES
    if reason == RESEARCH_CHANGED:
        return _RESEARCH
    return reason


def review_notice(reason: str | None) -> str | None:
    if reason == LOOKING_UP:
        return LOOKING_UP
    return _NOTICES.get(_cause(reason) or "")


NOW_FIELDS = (
    "title",
    "artist",
    "album",
    "album_artist",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
)


def now_differs(song: Song | InventoryRecord, fields: Mapping[str, Any]) -> bool:
    return any(getattr(song, key) != fields[key] for key in NOW_FIELDS if key in fields)


def approval_affected(session: Session, song: Song, fields: Mapping[str, Any]) -> bool:
    """An independent edit can fill an optional field that Review never proposed.

    Keep the full comparison for outside changes. Here the transaction verified the
    other fields. An explicit Keep or Clear is a decision even for an empty value.
    """
    changed = {key for key in NOW_FIELDS if key in fields and getattr(song, key) != fields[key]}
    if not changed:
        return False
    # A release can derive its album artist and positions from the approved recording.
    if changed - {"album", "date", "genre", "composer", "producer", "publisher"}:
        return True
    from beatneat.db.review_repository import IdentificationReviewRepository

    decision = _latest(session, song)
    if not decision or not decision.candidate_id or decision.decision != "approved":
        return True
    review = IdentificationReviewRepository(session)
    approved = review.get_approved_decision(Path(song.path), decision.candidate_id)
    if approved is None or approved.id != decision.id:
        return True
    protected = set(approved.keep_current_text_fields or ()) | set(
        review.decision_clears(approved.id)
    )
    return any(
        key in protected or getattr(approved, f"proposed_{key}") is not None for key in changed
    )


def has_live_proposal(session: Session, song: Song) -> bool:
    """A measurement cannot decide a proposal. Ignore stale counters without a candidate."""
    if song.review_state == ReviewState.NOT_READY.value:
        return False
    return (
        session.scalar(
            select(Candidate.id)
            .where(
                Candidate.inventory_record_id == song.id,
                Candidate.identification_run_id == song.current_identification_run_id,
                Candidate.status != "applied",
            )
            .limit(1)
        )
        is not None
    )


def _latest(session: Session, song: Song) -> Decision | None:
    return session.scalar(_latest_decisions([song.id]))


def _latest_decisions(ids: Sequence[int]) -> Select[Decision]:
    newest = (
        select(func.max(Decision.sequence))
        .where(
            Decision.inventory_record_id.in_(ids),
            Decision.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
        )
        .group_by(Decision.inventory_record_id)
    )
    return select(Decision).where(Decision.sequence.in_(newest))


def current_candidate() -> ColumnElement[bool]:
    """An Apply survives our edits and later research until a scan sees an outside change."""
    return and_(
        Candidate.inventory_record_id == Song.id,
        or_(
            and_(Candidate.status == "applied", Song.outside_change_observed_at_ns.is_(None)),
            and_(
                Candidate.status != "applied",
                Candidate.identification_run_id == Song.current_identification_run_id,
                or_(
                    Song.unresolved_reason.is_(None),
                    Song.unresolved_reason.not_in(RECORDING_CHECK_REASONS),
                ),
            ),
        ),
    )


def kept_filenames(session: Session, paths: Mapping[int, Path]) -> set[int]:
    """A tool leaving a path alone is not a choice about the name of that file."""
    from beatneat.db.moved_places import earlier_places
    from beatneat.db.undone_applies import undone_candidates

    kept: set[int] = set()
    ids = list(paths)
    for start in range(0, len(ids), 500):
        choices = (
            _latest_decisions(ids[start : start + 500])
            .join(Song, Decision.inventory_record_id == Song.id)
            .join(Candidate, Decision.candidate_id == Candidate.id)
            .where(
                Decision.origin == "manual",
                Decision.decision == "approved",
                Decision.keep_current_filename.is_(True),
                current_candidate(),
            )
            .with_only_columns(
                Candidate.id,
                Song.id,
                Song.path,
                Decision.path,
                Candidate.status,
                Song.review_state,
                maintain_column_froms=True,
            )
        )
        applied: dict[str, int] = {}
        found = session.execute(choices).all()
        # 0.9.13: also at the place that the song had before its folder moved.
        earlier = earlier_places(session, {key: path for _candidate, key, path, *_rest in found})
        for candidate, key, path, decided_at, status, state in found:
            if path != str(paths[key]) or decided_at not in earlier[key]:
                continue
            if status == "selected" and state == "approved":
                kept.add(key)
            elif status == "applied":
                applied[candidate] = key
        undone = undone_candidates(session, list(applied))
        kept.update(key for candidate, key in applied.items() if candidate not in undone)
    return kept


def reopen(session: Session, song: Song) -> dict[str, object]:
    """Return just enough to undo this transition if it still belongs to this write."""
    selected = session.scalar(
        select(Candidate).where(
            Candidate.inventory_record_id == song.id,
            Candidate.identification_run_id == song.current_identification_run_id,
            Candidate.status == "selected",
        )
    )
    decision = _latest(session, song)
    before: dict[str, object] = {}
    if selected is not None:
        selected.status = "proposed"
        if decision and decision.candidate_id == selected.id and decision.decision == "approved":
            before = {
                "record": song.id,
                "decision": decision.id,
                "reason": song.unresolved_reason,
                "cause": _VALUES,
                "run": song.current_identification_run_id,
            }
    song.review_state = ReviewState.REQUIRED.value
    if song.unresolved_reason not in RECORDING_CHECK_REASONS:
        song.unresolved_reason = _VALUES
    return before


def restore_approval(session: Session, song: Song, before: object) -> bool:
    """An exact Undo may reverse our own reopening. Never supersede a later choice."""
    if (
        not isinstance(before, Mapping)
        or song.id != before.get("record")
        or song.review_state != ReviewState.REQUIRED.value
        or song.unresolved_reason is None
        or song.unresolved_reason in RECORDING_CHECK_REASONS
        or before.get("reason") in RECORDING_CHECK_REASONS
        or before.get("run", song.current_identification_run_id)
        != song.current_identification_run_id
        or before.get("cause", _cause(song.unresolved_reason)) != _VALUES
    ):
        return False
    decision = _latest(session, song)
    if not decision or decision.id != before.get("decision") or decision.decision != "approved":
        return False
    candidate = session.get(Candidate, decision.candidate_id)
    if (
        candidate is None
        or candidate.inventory_record_id != song.id
        or candidate.identification_run_id != song.current_identification_run_id
        or candidate.status != "proposed"
    ):
        return False
    candidate.status = "selected"
    song.review_state = ReviewState.APPROVED.value
    song.unresolved_reason = before.get("reason")
    return True


def select_again(session: Session, song: Song, run: str | None = None) -> bool:
    """A scan or a repair opened this approval, and the change was BeatNeat's own. The proposal is
    one of ``run`` (the song's current research otherwise). False when a newer decision than the
    approval is there."""
    decision = _latest(session, song)
    if decision is None:
        return True
    if decision.decision != "approved":
        return False
    candidate = session.get(Candidate, decision.candidate_id)
    if (
        candidate is not None
        and candidate.inventory_record_id == song.id
        and candidate.identification_run_id == (run or song.current_identification_run_id)
        and candidate.status == "proposed"
    ):
        candidate.status = "selected"
    return True


def proposals_leaving(session: Session, paths: Sequence[str]) -> dict[str, str]:
    """Bind the actual queue entries of the copies named for removal, in indexed batches."""
    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.review_repository import review_candidate_keys

    keys = {normalize_path(Path(path)): path for path in paths}
    wanted = list(keys)
    proposals: dict[str, str] = {}
    for start in range(0, len(wanted), 400):
        rows = session.execute(
            select(Song.id, Song.normalized_path).where(
                Song.normalized_path.in_(wanted[start : start + 400]),
                Song.review_state.in_(("required", "approved")),
            )
        )
        records = {record: keys[key] for record, key in rows}
        if records:
            for record, candidate, status in session.execute(review_candidate_keys(tuple(records))):
                proposals[records[record]] = f"{candidate}:{status}"
    return proposals


def move_current_run(
    session: Session, song: Song, size: int, modified: int, *, recording_only: bool = False
) -> bool:
    """Move only a completed run for this exact input, never a historical match."""
    if song.current_identification_run_id is None:
        return True
    run = session.get(IdentificationRunModel, song.current_identification_run_id)
    if (
        run is not None
        and run.status == "completed"
        and run.inventory_record_id == song.id
        # An encode can detach a proposal from its old fingerprint. Keep that
        # research anchor unchanged. Reuse and rechecks still require a match.
        and (recording_only or run.fingerprint_id == song.current_fingerprint_id)
        and (run.source_size_bytes, run.source_modified_time_ns)
        == (song.size_bytes, song.modified_time_ns)
    ):
        run.source_size_bytes = size
        run.source_modified_time_ns = modified
        return True
    return False


@dataclass(frozen=True)
class PendingApproval:
    decision: str
    candidate: str
    run: str
    source: tuple[object, ...]
    count: int
    recording_check: str | None


def _source(song: Song) -> tuple[object, ...]:
    return (
        song.path,
        song.size_bytes,
        song.modified_time_ns,
        song.current_fingerprint_id,
        *(getattr(song, key) for key in NOW_FIELDS),
    )


def pending_approval(session: Session, record: InventoryRecord) -> PendingApproval | None:
    """Capture only a live selection under the same writer lock as the new run."""
    if record.review_state != ReviewState.APPROVED:
        return None
    song = session.scalar(
        update(Song)
        .where(Song.id == record.id, Song.review_state == ReviewState.APPROVED.value)
        .values(review_state=Song.review_state)
        .returning(Song)
        .execution_options(populate_existing=True)
    )
    if song is None or not song.current_identification_run_id:
        return None
    decision = _latest(session, song)
    if not decision or decision.decision != "approved":
        return None
    old = session.get(Candidate, decision.candidate_id)
    if (
        old is None
        or old.status != "selected"
        or old.inventory_record_id != song.id
        or old.identification_run_id != song.current_identification_run_id
    ):
        return None
    return PendingApproval(
        decision.id,
        old.id,
        song.current_identification_run_id,
        _source(song),
        song.candidate_count,
        song.unresolved_reason if song.unresolved_reason in RECORDING_CHECK_REASONS else None,
    )


_PROPOSAL_FIELDS = (
    "provider",
    "provider_recording_id",
    "provider_release_id",
    "release_group_id",
    "edition",
    "title",
    "artist",
    "album",
    "release_date",
    "original_release_date",
    "genre",
    "composer",
    "producer",
    "publisher",
    "album_artist",
    "release_track_number",
    "release_track_total",
    "release_disc_number",
    "release_disc_total",
)


def finish_recheck(session: Session, record_id: int, run_id: str, before: PendingApproval) -> None:
    """Keep the original selection itself, never copy an approval onto another candidate."""
    song = session.get(Song, record_id)
    if (
        song is None
        or song.current_identification_run_id != run_id
        or song.review_state != ReviewState.REQUIRED.value
        or song.unresolved_reason in RECORDING_CHECK_REASONS
    ):
        return
    if before.recording_check:
        song.unresolved_reason = before.recording_check
        return
    old = session.get(Candidate, before.candidate)
    prior = session.get(IdentificationRunModel, before.run)
    lead = session.scalar(
        select(Candidate).where(
            Candidate.inventory_record_id == record_id,
            Candidate.identification_run_id == run_id,
            Candidate.rank == 1,
            Candidate.status == "proposed",
        )
    )
    decision = _latest(session, song)
    if (
        not decision
        or decision.id != before.decision
        or decision.candidate_id != before.candidate
        or decision.origin != "manual"
        or decision.decision != "approved"
        or not prior
        or prior.status != "completed"
        or prior.inventory_record_id != record_id
        or (prior.source_size_bytes, prior.source_modified_time_ns, prior.fingerprint_id)
        != (song.size_bytes, song.modified_time_ns, song.current_fingerprint_id)
        or before.source != _source(song)
        or not old
        or old.status != "selected"
        or old.identification_run_id != before.run
        or old.inventory_record_id != record_id
        or not lead
        or any(getattr(old, name) != getattr(lead, name) for name in _PROPOSAL_FIELDS)
        or session.scalar(
            select(ReviewExecutionSnapshotModel.manifest_id)
            .where(ReviewExecutionSnapshotModel.decision_id == before.decision)
            .limit(1)
        )
        is not None
    ):
        song.unresolved_reason = _RESEARCH
        return
    # The new run and its evidence remain available for audit. Only the old run has
    # the selected candidate, the exact field choices and the unconsumed decision.
    song.current_identification_run_id = before.run
    song.candidate_count = before.count
    song.review_state = ReviewState.APPROVED.value
    song.identification_state = "identified"
    song.confidence_score = old.recording_confidence_score
    song.recording_confidence_band = confidence_band_for(old.recording_confidence_score).value
    song.release_confidence_score = old.release_confidence_score
    song.release_confidence_band = release_confidence_band_for(old.release_confidence_score).value
    song.unresolved_reason = None
