"""Check matched tracks against MusicBrainz: which tracks, what changed, and the proposals (0.8.61).

A track is *matched to MusicBrainz* when its newest approval (a transaction-only decision such
as a tag edit or a genre repair is no approval of the track) names a candidate that was applied
and that carries a MusicBrainz recording ID. The match counts from that approval, or from its
last check when that is newer (``musicbrainz_recheck_age``; ``every_match`` checks them all).

For each matched track the job reads the recording from MusicBrainz as it is today
(``provider_runtime.create_musicbrainz_recheck_gateway``) and compares it with MusicBrainz's own
data of before and with the file's current tags (``domain/musicbrainz_recheck.compare``). The
data of before (:func:`read_match`) is, in this order:

* what the track's last check recorded (``last_check``): MusicBrainz's values then, except where
  a difference with the file is still open;
* the recording data research stored with the match's own run (``match_run``; a re-check
  proposal's run stores the recording it read, so an applied re-check proposal has it too);
* the newest recording data research stored for that recording no later than the approval
  (``earlier_research``; database retention keeps only the newest row of each recording).

Never a candidate's values: they are research's display values or a reviewer's own. A track with
none of these gets ``no_match_data``: nothing is proposed, and its check records MusicBrainz's
values now as the next check's data of before. Both sides pass through research's value rules
(:func:`projected`: the album title rule and the featured-artist policy of the current settings).

A difference becomes a normal Review proposal (:func:`propose`), exactly as an
approval-divergence reopen does:

* a new completed identification run (resolver ``musicbrainz-recheck-v1``) on the file's current
  bytes and fingerprint (a source-bound anchor when the file has none), holding the recording
  data the check read (a ``musicbrainz`` ``recording`` result);
* one proposed candidate with the matched recording and release, the file's current values and
  only the changed fields replaced, the matched candidate's scores and evidence, and one evidence
  row per changed field (kind ``musicbrainz_recheck``) naming the old and the new value; its
  sentence ends with :data:`RECHECK_MARKER`, which Review's Why area names in plain words;
* the file's Review state becomes ``required``.

Nothing here writes a file: the proposal waits in Review like any other, and Apply's own
preview, confirmation, backup and Undo apply to it. Every compared track's check is stamped
(:func:`stamp_checked`, a provider-cache entry that no cache prune removes): when, the data of
before for the next check, and the values already offered, so a proposal that waits or was
rejected is not offered again; only a new change of MusicBrainz is.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import Select, literal, or_, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql import func

from beatneat.application.identification_service import (
    _recording_payload as recording_document,
)
from beatneat.application.release_policy import original_album_display_title
from beatneat.application.why_builder import WhyCandidate, WhyContext, WhyEvidence, why_record
from beatneat.db.models import (
    CandidateEvidenceModel,
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderCacheEntryModel,
    ProviderResultModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.review_repository import REVIEW_RELEASE_CONFIDENCE_FLOOR
from beatneat.domain.artist_credit import artist_credit_for_policy
from beatneat.domain.identification import (
    MANUAL_VALUES_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
)
from beatneat.domain.musicbrainz_recheck import (
    FIELDS,
    RECHECK_MARKER,
    RECHECK_PROVIDER,
    RECHECK_REASON,
    CurrentTags,
    FieldChange,
    MusicBrainzFacts,
    spaced,
)
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.domain.release_identity import canonical_uuid
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

if TYPE_CHECKING:
    from beatneat.config import UserSettings

RECHECK_RUN_VERSION: Final = "musicbrainz-recheck-v1"
RECHECK_DISPOSITION: Final = "musicbrainz_changed"
RECHECK_EVIDENCE_KIND: Final = "musicbrainz_recheck"
# Review's queue shows a proposal from this release confidence (``review_repository``).
REVIEW_FLOOR: Final = REVIEW_RELEASE_CONFIDENCE_FLOOR
_ANCHOR_ALGORITHM: Final = "manual"
_UNAVAILABLE: Final = frozenset({"unavailable", "error"})
_WAITING: Final = frozenset({ReviewState.REQUIRED.value, ReviewState.APPROVED.value})
_RECORDING_URL: Final = "https://musicbrainz.org/recording/{}"


def _match_key(candidate_id: str) -> str:
    return f"match:{candidate_id}"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _matched_records(cutoff: datetime | None) -> Select[int]:
    """The ids of every record whose newest approval is an applied MusicBrainz match (made, or
    last checked, no later than ``cutoff`` when given)."""

    newest = (
        select(
            ReviewDecisionModel.inventory_record_id.label("record_id"),
            func.max(ReviewDecisionModel.sequence).label("sequence"),
        )
        .where(
            ReviewDecisionModel.decision == "approved",
            ReviewDecisionModel.provider.not_in(sorted(TRANSACTION_ONLY_PROVIDERS)),
        )
        .group_by(ReviewDecisionModel.inventory_record_id)
        .subquery("recheck_newest_approval")
    )
    decision = aliased(ReviewDecisionModel, name="recheck_decision")
    candidate = aliased(IdentificationCandidateModel, name="recheck_candidate")
    query = (
        select(decision.inventory_record_id)
        .join(newest, newest.c.sequence == decision.sequence)
        .join(candidate, candidate.id == decision.candidate_id)
        .where(
            candidate.status == "applied",
            candidate.inventory_record_id == decision.inventory_record_id,
            func.length(candidate.provider_recording_id) == 36,
        )
    )
    if cutoff is not None:
        checked = (
            select(ProviderCacheEntryModel.retrieved_at)
            .where(
                ProviderCacheEntryModel.provider == RECHECK_PROVIDER,
                ProviderCacheEntryModel.cache_key == literal("match:") + candidate.id,
            )
            .correlate(candidate)
            .scalar_subquery()
        )
        query = query.where(
            decision.decided_at <= cutoff, or_(checked.is_(None), checked <= cutoff)
        )
    return query


def matched_in(scope: Select[int]) -> Select[int]:
    """The scope's records that are matched to MusicBrainz (see the module)."""

    return scope.where(InventoryRecordModel.id.in_(_matched_records(None)))


def due_in(scope: Select[int], cutoff: datetime | None) -> Select[int]:
    """The scope's matched records whose match is old enough to check (all with no cutoff)."""

    return scope.where(InventoryRecordModel.id.in_(_matched_records(cutoff)))


@dataclass(frozen=True, slots=True)
class MatchedTrack:
    """One matched track as it is now: the file's record, its match and MusicBrainz before."""

    inventory_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    record_status: str
    review_state: str
    research_running: bool
    current: CurrentTags
    decision_id: str
    decided_at: datetime
    last_checked: datetime | None
    candidate_id: str
    recording_id: str
    release_id: str | None
    release_confidence: float | None
    # MusicBrainz's own data of before (None: none is stored; ``then_source`` says where from).
    then: MusicBrainzFacts | None
    then_source: str | None
    # The values a check offered before for each field (a proposal waiting or rejected).
    offered: Mapping[str, str] = field(default_factory=dict)
    # The fields the reviewer's own decision supplied: never proposed over.
    own_fields: frozenset[str] = frozenset()
    pending_run_id: str | None = None

    @property
    def matched_at(self) -> datetime:
        """When the match was made or last checked, whichever is newer."""

        if self.last_checked is not None and self.last_checked > self.decided_at:
            return self.last_checked
        return self.decided_at

    def due(self, cutoff: datetime | None) -> bool:
        return cutoff is None or self.matched_at <= cutoff


def _current_tags(record: InventoryRecordModel) -> CurrentTags:
    date = record.date or (str(record.year) if record.year else None)
    return CurrentTags(title=record.title, artist=record.artist, album=record.album, date=date)


def _loads(payload: object) -> dict[str, Any] | None:
    if not isinstance(payload, str):
        return None
    try:
        document = json.loads(payload)
    except ValueError:
        return None
    return document if isinstance(document, dict) else None


def _stored_recording(
    session: Session, run_id: str | None, recording_id: str, decided_at: datetime
) -> tuple[dict[str, Any] | None, str | None]:
    """The MusicBrainz recording data research stored for the match: its own run's, else the
    newest of that recording stored no later than the approval (see the module)."""

    base = select(ProviderResultModel.payload).where(
        ProviderResultModel.provider == "musicbrainz",
        ProviderResultModel.result_kind == "recording",
        ProviderResultModel.external_id == recording_id,
    )
    if run_id:
        own = _loads(
            session.scalar(base.where(ProviderResultModel.identification_run_id == run_id).limit(1))
        )
        if own is not None:
            return own, "match_run"
    earlier = _loads(
        session.scalar(
            base.where(ProviderResultModel.retrieved_at <= decided_at)
            .order_by(ProviderResultModel.retrieved_at.desc())
            .limit(1)
        )
    )
    return (earlier, "earlier_research") if earlier is not None else (None, None)


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def facts_from_payload(payload: Mapping[str, Any], release_id: str | None) -> MusicBrainzFacts:
    """MusicBrainz's facts from a stored recording document (``_recording_payload``)."""

    release: Mapping[str, Any] | None = None
    for item in payload.get("releases") or ():
        if isinstance(item, Mapping) and canonical_uuid(item.get("release_id")) == release_id:
            release = item
            break
    return MusicBrainzFacts(
        title=_text(payload.get("title")),
        artist=_text(payload.get("artist_credit")),
        release_title=None if release is None else _text(release.get("title")),
        release_group_title=None if release is None else _text(release.get("release_group_title")),
        release_date=None if release is None else _text(release.get("date")),
        first_release_date=(
            None if release is None else _text(release.get("release_group_first_release_date"))
        ),
        release_listed=release is not None,
    )


def facts_from_recording(
    recording: MusicBrainzRecording, release_id: str | None
) -> MusicBrainzFacts:
    """MusicBrainz's facts from today's recording lookup."""

    release = next(
        (item for item in recording.releases if canonical_uuid(item.release_id) == release_id),
        None,
    )
    return MusicBrainzFacts(
        title=recording.title,
        artist=recording.artist_credit,
        release_title=None if release is None else release.title,
        release_group_title=None if release is None else release.release_group_title,
        release_date=None if release is None else release.date,
        first_release_date=None if release is None else release.release_group_first_release_date,
        release_listed=release is not None,
    )


def projected(facts: MusicBrainzFacts, settings: UserSettings) -> MusicBrainzFacts:
    """``facts`` with the values research's rules make of them: the album title rule
    (``album_title_source``: a trailing edition qualifier removed) and the featured-artist
    policy (``featured_artist_policy``, ``featured_artist_join_style``)."""

    album = None
    if facts.release_title or facts.release_group_title:
        album = original_album_display_title(
            MusicBrainzRelease(
                release_id="",
                title=facts.release_title or facts.release_group_title or "",
                date=facts.release_date,
                country=None,
                status=None,
                release_group_id=None,
                release_group_title=facts.release_group_title,
                release_group_first_release_date=facts.first_release_date,
                secondary_types=(),
            ),
            source=settings.album_title_source,
        )
    artist = (
        artist_credit_for_policy(
            facts.artist, settings.featured_artist_policy, settings.featured_artist_join_style
        )
        if facts.artist
        else None
    )
    return replace(facts, album_display=album or None, artist_display=artist or None)


def _newest_approval(session: Session, inventory_id: int) -> ReviewDecisionModel | None:
    return session.scalar(
        select(ReviewDecisionModel)
        .where(
            ReviewDecisionModel.inventory_record_id == inventory_id,
            ReviewDecisionModel.decision == "approved",
            ReviewDecisionModel.provider.not_in(sorted(TRANSACTION_ONLY_PROVIDERS)),
        )
        .order_by(ReviewDecisionModel.sequence.desc())
        .limit(1)
    )


def own_fields(
    decision: ReviewDecisionModel, candidate: IdentificationCandidateModel
) -> frozenset[str]:
    """The fields the reviewer supplied in the approval (0.8.61): every field of a reviewer's
    own values (``manual-values``), else each field the approval wrote other than the
    candidate's (a value typed in Review, a kept value; a date the approval only shortened is
    the candidate's)."""

    if MANUAL_VALUES_PROVIDER in {candidate.provider, decision.provider}:
        return frozenset(FIELDS)
    written = {
        "title": (decision.proposed_title, candidate.title),
        "artist": (decision.proposed_artist, candidate.artist),
        "album": (decision.proposed_album, candidate.album),
    }
    own = {
        name
        for name, (approved, proposed) in written.items()
        if approved is not None and spaced(approved) != spaced(proposed)
    }
    date = (decision.proposed_date or "").strip()
    proposed_date = (candidate.original_release_date or candidate.release_date or "").strip()
    if date and not proposed_date.startswith(date):
        own.add("date")
    return frozenset(own)


def read_match(session: Session, inventory_id: int) -> MatchedTrack | None:
    """The record's current MusicBrainz match, or None when it has none now."""

    record = session.get(InventoryRecordModel, inventory_id)
    if record is None:
        return None
    decision = _newest_approval(session, inventory_id)
    if decision is None:
        return None
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    if (
        candidate is None
        or candidate.status != "applied"
        or candidate.inventory_record_id != (inventory_id)
    ):
        return None
    recording_id = canonical_uuid(candidate.provider_recording_id)
    if recording_id is None:
        return None
    release_id = canonical_uuid(candidate.provider_release_id)
    decided_at = _utc(decision.decided_at)
    if decided_at is None:
        return None
    checked = ProviderCacheRepository(session).get(
        provider=RECHECK_PROVIDER, key=_match_key(candidate.id)
    )
    stamp = {} if checked is None else dict(checked.payload)
    stored = stamp.get("baseline")
    then = MusicBrainzFacts.from_raw(stored) if isinstance(stored, Mapping) else None
    source = "last_check" if then is not None else None
    if then is None:
        payload, source = _stored_recording(
            session, candidate.identification_run_id, recording_id, decided_at
        )
        then = None if payload is None else facts_from_payload(payload, release_id)
    offered = stamp.get("offered")
    running = False
    if record.current_identification_run_id is not None:
        run = session.get(IdentificationRunModel, record.current_identification_run_id)
        running = run is not None and run.status in {"queued", "running"}
    return MatchedTrack(
        inventory_id=record.id,
        path=record.path,
        size_bytes=int(record.size_bytes),
        modified_time_ns=int(record.modified_time_ns),
        record_status=record.status,
        review_state=record.review_state,
        pending_run_id=record.current_identification_run_id,
        research_running=running,
        current=_current_tags(record),
        decision_id=decision.id,
        decided_at=decided_at,
        last_checked=None if checked is None else _utc(checked.retrieved_at),
        candidate_id=candidate.id,
        recording_id=recording_id,
        release_id=release_id,
        release_confidence=candidate.release_confidence_score,
        then=then,
        then_source=source,
        offered=(
            {str(name): str(value) for name, value in offered.items() if isinstance(value, str)}
            if isinstance(offered, Mapping)
            else {}
        ),
        own_fields=own_fields(decision, candidate),
    )


def waiting_reason(track: MatchedTrack) -> str | None:
    """Why a matched track is not checked now (None: it can be)."""

    if track.record_status in _UNAVAILABLE:
        return "unavailable"
    if track.review_state in _WAITING:
        return "in_review"
    if track.research_running:
        return "research_running"
    return None


def stamp_checked(
    session: Session,
    candidate_id: str,
    outcome: str,
    now: datetime,
    *,
    baseline: MusicBrainzFacts,
    offered: Mapping[str, str],
) -> None:
    """Remember the match's check: when (the age counts from it), MusicBrainz's data the next
    check compares with, and the values offered for each field so far."""

    ProviderCacheRepository(session).upsert(
        provider=RECHECK_PROVIDER,
        key=_match_key(candidate_id),
        payload={"outcome": outcome, "baseline": baseline.raw(), "offered": dict(offered)},
        retrieved_at=now,
        expires_at=None,
    )


def _store_recording(
    session: Session, run_id: str, recording: MusicBrainzRecording, now: datetime
) -> None:
    """The recording the check read, as the proposal's run's own MusicBrainz data (retrieved
    at the check: never the data of before of an approval older than it)."""

    session.add(
        ProviderResultModel(
            id=str(uuid.uuid4()),
            identification_run_id=run_id,
            provider_lookup_job_id=None,
            provider="musicbrainz",
            result_kind="recording",
            external_id=recording.recording_id,
            payload=json.dumps(recording_document(recording), sort_keys=True),
            from_cache=False,
            retrieved_at=now,
        )
    )


def _anchor(session: Session, record: InventoryRecordModel, now: datetime) -> int:
    """A source-bound fingerprint anchor for a file without a fingerprint (as the reopen's)."""

    payload = (
        f"{_ANCHOR_ALGORITHM}:v1:{record.id}:{record.size_bytes}:{record.modified_time_ns}\n"
        "No fingerprint: a proposal from a check of the track's MusicBrainz match."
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
            algorithm=_ANCHOR_ALGORITHM,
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
            FingerprintModel.algorithm == _ANCHOR_ALGORITHM,
            FingerprintModel.algorithm_version == "1",
            FingerprintModel.duration_ms == duration_ms,
            FingerprintModel.fingerprint_digest == digest,
        )
    )
    if found is None:
        raise RuntimeError("The fingerprint anchor was not retained.")
    return int(found)


def _proposal_problem(
    session: Session, track: MatchedTrack
) -> tuple[str, InventoryRecordModel | None, IdentificationCandidateModel | None]:
    """Why the proposal cannot be stored now ('' when it can), with the record and candidate."""

    record = session.get(InventoryRecordModel, track.inventory_id)
    if record is None or record.status in _UNAVAILABLE:
        return "unavailable", None, None
    if (int(record.size_bytes), int(record.modified_time_ns)) != (
        track.size_bytes,
        track.modified_time_ns,
    ) or _current_tags(record) != track.current:
        return "changed_since_read", None, None
    if record.review_state in _WAITING:
        return "in_review", None, None
    newest = _newest_approval(session, track.inventory_id)
    source = session.get(IdentificationCandidateModel, track.candidate_id)
    if newest is None or newest.id != track.decision_id or source is None:
        return "matched_again", None, None
    if source.status != "applied":
        return "matched_again", None, None
    if (source.release_confidence_score or 0.0) < REVIEW_FLOOR:
        return "below_review_floor", None, None
    return "", record, source


def propose(
    session: Session,
    track: MatchedTrack,
    found: Sequence[FieldChange],
    *,
    now: datetime,
    operation_run_id: str,
    recording: MusicBrainzRecording | None = None,
) -> dict[str, Any]:
    """Store one Review proposal of MusicBrainz's changes (see the module); inside the caller's
    transaction. The result's ``outcome`` is ``proposed`` or the reason nothing was stored.
    ``recording`` (what the check read) is stored as the proposal's run's MusicBrainz data."""

    problem, record, source = _proposal_problem(session, track)
    if record is None or source is None:
        return {"outcome": problem}
    by_field = {change.field: change for change in found}
    title = by_field["title"].proposed if "title" in by_field else record.title or source.title
    artist = by_field["artist"].proposed if "artist" in by_field else record.artist or source.artist
    album = by_field["album"].proposed if "album" in by_field else record.album
    date = by_field["date"].proposed if "date" in by_field else track.current.date
    fields = ", ".join(change.field for change in found)
    fingerprint_id = record.current_fingerprint_id or _anchor(session, record, now)
    run = IdentificationRunModel(
        id=str(uuid.uuid4()),
        inventory_record_id=record.id,
        fingerprint_id=fingerprint_id,
        source_size_bytes=record.size_bytes,
        source_modified_time_ns=record.modified_time_ns,
        resolver_version=RECHECK_RUN_VERSION,
        scoring_policy_version=RECHECK_RUN_VERSION,
        status="completed",
        final_disposition=RECHECK_DISPOSITION,
        summary=(
            f"Check matched tracks against MusicBrainz: {fields} changed on MusicBrainz since "
            f"the match of {track.decided_at.date().isoformat()} (approval {track.decision_id}, "
            f"candidate {source.id}; operation run {operation_run_id})."
        )[:1000],
        created_at=now,
        started_at=now,
        completed_at=now,
    )
    session.add(run)
    session.flush()
    if recording is not None:
        _store_recording(session, run.id, recording, now)
    summary = f"{source.query_summary.rstrip()} {RECHECK_MARKER}."
    url = _RECORDING_URL.format(track.recording_id)
    copy = IdentificationCandidateModel(
        id=str(uuid.uuid4()),
        inventory_record_id=record.id,
        identification_run_id=run.id,
        provider=source.provider,
        provider_recording_id=source.provider_recording_id,
        provider_release_id=source.provider_release_id,
        title=title,
        artist=artist,
        album=album,
        release_group_id=source.release_group_id,
        release_date=date,
        original_release_date=date,
        edition=source.edition,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
        release_track_number=record.track_number,
        release_track_total=record.track_total,
        release_disc_number=record.disc_number,
        release_disc_total=record.disc_total,
        album_artist=record.album_artist,
        source_url=url,
        confidence_score=source.confidence_score,
        recording_confidence_score=source.recording_confidence_score,
        recording_confidence_band=source.recording_confidence_band,
        release_confidence_score=source.release_confidence_score,
        release_confidence_band=source.release_confidence_band,
        rank=1,
        status="proposed",
        query_summary=summary,
        retrieved_at=now,
    )
    evidence = list(
        session.scalars(
            select(CandidateEvidenceModel)
            .where(CandidateEvidenceModel.candidate_id == source.id)
            .order_by(CandidateEvidenceModel.id)
        ).all()
    )
    changed_rows = [
        WhyEvidence("musicbrainz", RECHECK_EVIDENCE_KIND, True, change.sentence())
        for change in found
    ]
    copy.why_json = why_record(
        WhyCandidate(
            provider=copy.provider,
            query_summary=summary,
            title=copy.title,
            artist=copy.artist,
            album=copy.album,
            album_artist=copy.album_artist,
            date=date,
            track_number=copy.release_track_number,
            track_total=copy.release_track_total,
            disc_number=copy.release_disc_number,
            disc_total=copy.release_disc_total,
            confidence=copy.confidence_score,
            recording_confidence=copy.recording_confidence_score,
            release_confidence=copy.release_confidence_score,
            retrieved_on=now.date(),
            evidence=(
                *(
                    WhyEvidence(row.source, row.kind, bool(row.supports), row.summary)
                    for row in evidence
                ),
                *changed_rows,
            ),
        ),
        WhyContext(
            path=record.path,
            title=record.title,
            artist=record.artist,
            album=record.album,
            album_artist=record.album_artist,
            date=track.current.date,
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
    for change in found:
        session.add(
            CandidateEvidenceModel(
                candidate_id=copy.id,
                source="musicbrainz",
                kind=RECHECK_EVIDENCE_KIND,
                supports=True,
                weight=1.0,
                summary=change.sentence(),
                source_url=url,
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
    record.unresolved_reason = RECHECK_REASON
    if record.identified_at is None:
        record.identified_at = now
    record.pipeline_updated_at = now
    session.flush()
    return {
        "outcome": "proposed",
        "identification_run_id": run.id,
        "candidate_id": copy.id,
        "matched_candidate_id": source.id,
    }


__all__ = [
    "RECHECK_DISPOSITION",
    "RECHECK_EVIDENCE_KIND",
    "RECHECK_PROVIDER",
    "RECHECK_RUN_VERSION",
    "REVIEW_FLOOR",
    "MatchedTrack",
    "due_in",
    "facts_from_payload",
    "facts_from_recording",
    "matched_in",
    "propose",
    "read_match",
    "stamp_checked",
    "waiting_reason",
]
