"""Research leads inherit approved twins' decisions (0.7.94, part B, A2;
``album_choice_twin_decision_lead``, ``album_choice_twin_precise_date``).

In measured reviews more than half of the reviewers' overrides copied an earlier decision or an
approved or written twin ("as decided before", "as its written twin"); many only wrote the
twin's precise date where research had the year. Reviewers rebuilt it batch by batch.

A twin is another Library file whose stored fingerprint matches the file's (a bit error of 0.15
or less, aligned over ``fingerprint_alignment_max_seconds``) and whose metadata BeatNeat wrote
(an applied proposal) or a reviewer kept ("Verified correct as is"); files that are gone are no
twins (0.7.92). Their decision follows the approved-contradictions audit's authority (0.7.93,
``approved_contradiction_operations``): a copy on a compilation never decides, the first artist
album wins, a single or a Various Artists original only by the singles and VA-originals settings.

* ``lead_when_consistent`` (default): research's own lead of the same release group (or album) is
  marked TWIN_DECISION_LEAD_MARKER; when research's lead has no proven recording (no proposal,
  or no AcoustID match of the file's fingerprint naming it) a proposal of the decision (album,
  album artist, date, track and disc, release) leads; otherwise it is offered second,
  TWIN_DECISION_OFFERED_MARKER (Review).
* ``offer_only``: the decision is offered second whenever it names another album.
* Twins whose decisions the rules cannot order mark research's lead TWIN_CONFLICT_MARKER (Review);
  twins on compilations only are reported (``twin_conflict``) and lead nothing.
* With ``album_choice_library_fingerprint_identity = ignore`` (ruling av's alternative) a
  fingerprint match is no identity evidence, so twins decide nothing.
* ``album_choice_twin_precise_date = fill_year_only`` (extends ruling at): a lead of the same
  release dated by the year alone takes the decision's precise date of that year
  (TWIN_PRECISE_DATE_MARKER).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

from beatneat.application.deep_research_service import (
    _as_utc,
    _local_duration,
    _promoted_first,
    _source_path,
    _with_marker,
)
from beatneat.application.library_copies import ApprovedCopy, approved_copies
from beatneat.application.proposal_quality import explicit_filename_identity
from beatneat.application.release_policy import (
    TWIN_CONFLICT_MARKER,
    TWIN_DECISION_LEAD_MARKER,
    TWIN_DECISION_OFFERED_MARKER,
    TWIN_PRECISE_DATE_MARKER,
)
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.identification import CandidateProposal, EvidenceItem

if TYPE_CHECKING:
    from beatneat.application.deep_research_service import DeepResearchService
    from beatneat.db.repositories import InventoryRecord

TWIN_PROVIDER: Final = "library-twin"
_Proposals = tuple[CandidateProposal, ...]
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


def _audit_settings(service: DeepResearchService) -> Any:
    """The album-choice settings the audit's authority reads, from research's policy."""

    policy = service._policy
    return SimpleNamespace(
        album_choice_single_later_album=policy.single_later_album,
        album_choice_much_later_album_years=policy.much_later_album_years,
        album_choice_single_much_later_album=policy.single_much_later_album,
        album_choice_album_before_single=policy.album_before_single,
        album_choice_va_original_later_album=policy.va_original_later_album,
        approved_contradictions_va_authority="proven_original",
    )


def _album_key(album: str | None) -> str:
    return album_title_key(base_album_title(album or ""))


def _year_only(value: str | None) -> bool:
    text = (value or "").strip()
    return len(text) == 4 and text.isdigit()


def _same_release(proposal: CandidateProposal, twin: ApprovedCopy) -> bool:
    if proposal.release_group_id and twin.release_group_id:
        return proposal.release_group_id == twin.release_group_id
    return bool(proposal.album) and _album_key(proposal.album) == _album_key(twin.album)


def _with_precise_date(
    proposal: CandidateProposal, twin: ApprovedCopy, enabled: bool
) -> tuple[CandidateProposal, bool]:
    """``proposal`` with the twin's precise date of the same year when it has the year only."""

    date = twin.date or ""
    original = proposal.original_release_date or proposal.release_date
    if not enabled or not _year_only(original) or len(date) <= 4 or date[:4] != original:
        return proposal, False
    changed = replace(
        proposal,
        original_release_date=date,
        release_date=date if _year_only(proposal.release_date) else proposal.release_date,
        query_summary=_with_marker(proposal.query_summary, TWIN_PRECISE_DATE_MARKER),
    )
    return changed, True


def _twin_proposal(
    twin: ApprovedCopy, marker: str, retrieved_at: datetime, evidence: EvidenceItem
) -> CandidateProposal:
    return CandidateProposal(
        provider=TWIN_PROVIDER,
        provider_recording_id=twin.recording_id,
        provider_release_id=twin.release_id,
        title=twin.title,
        artist=twin.artist,
        album=twin.album,
        release_group_id=twin.release_group_id,
        release_date=twin.date,
        original_release_date=twin.date,
        edition=None,
        source_url=None,
        confidence_score=0.85,
        rank=1,
        query_summary=(
            f'The decision of approved copies with the file\'s fingerprint ("{twin.path}"), '
            f"under the contradictions audit's authority; {marker}. Human review remains "
            "required."
        ),
        retrieved_at=retrieved_at,
        recording_confidence_score=0.85,
        release_confidence_score=0.50,
        evidence=(evidence,),
        album_artist=twin.album_artist,
        release_track_number=twin.track_number,
        release_track_total=twin.track_total,
        release_disc_number=twin.disc_number,
        release_disc_total=twin.disc_total,
    )


def _proven_recording(
    service: DeepResearchService, inventory: InventoryRecord, lead: CandidateProposal
) -> bool:
    """An AcoustID match of the file's current fingerprint names research's leading recording."""

    if not lead.provider_recording_id or inventory.current_fingerprint_id is None:
        return False
    with service._session_factory() as session:
        leads = IdentificationWorkRepository(session).fingerprint_recording_leads(
            inventory_record_id=inventory.id,
            fingerprint_id=inventory.current_fingerprint_id,
            limit=12,
        )
    return lead.provider_recording_id in {recording for recording, _score in leads}


def with_twin_decisions(
    service: DeepResearchService, inventory: InventoryRecord, proposals: _Proposals
) -> tuple[_Proposals, str | None]:
    """The proposals with the approved twins' decision (see the module) and a run note."""

    from beatneat.automation.approved_contradiction_operations import (
        _Copy,
        _roles,
        ruled_album,
    )

    policy = service._policy
    lead_choice = policy.twin_decision_lead
    fill = policy.twin_precise_date == "fill_year_only"
    if lead_choice == "off" and not fill:
        return proposals, None
    # Ruling av's setting: when a fingerprint match with an approved copy is no identity evidence
    # (``album_choice_library_fingerprint_identity=ignore``), approved twins decide nothing.
    if policy.library_fingerprint_identity != "accept":
        return proposals, None
    fingerprint = getattr(inventory, "fingerprint", None)
    if not fingerprint:
        return proposals, None
    file_identity = explicit_filename_identity(_source_path(inventory), preserve_variant=True)
    copies = approved_copies(
        service._session_factory,
        inventory_id=inventory.id,
        title=inventory.title,
        duration_seconds=_local_duration(inventory),
        fingerprint=fingerprint,
        titles=(
            None if file_identity is None else file_identity[1],
            proposals[0].title if proposals else None,
        ),
        alignment_seconds=policy.fingerprint_alignment_seconds,
        containment=policy.short_clip_containment,
    )
    twins = [copy for copy in copies if copy.approved and copy.fingerprint_matches and copy.album]
    if not twins:
        return proposals, None
    component = [
        _Copy(
            inventory_id=index,
            path=twin.path,
            title=twin.title,
            artist=twin.artist,
            album=twin.album,
            album_artist=twin.album_artist,
            date=twin.date,
            duration=twin.duration_seconds,
            fingerprint=None,
            recording_id=twin.recording_id,
            decided_at=_EPOCH,
            kind="written" if twin.summary is not None else "verified",
            summary=twin.summary,
        )
        for index, twin in enumerate(twins)
    ]
    roles = _roles(component)
    now = _as_utc(service._now())
    on_compilations = [
        twins[copy.inventory_id] for copy in component if roles[copy.inventory_id] == "compilation"
    ]
    eligible = [copy for copy in component if roles[copy.inventory_id] != "compilation"]
    conflict_text = (
        "twin_conflict: approved copies with the file's fingerprint on compilations ("
        + ", ".join(f'"{twin.album}"' for twin in on_compilations[:3])
        + ") lead nothing"
        if on_compilations
        else None
    )
    if not eligible:
        return proposals, f"{conflict_text}." if conflict_text else None
    key, why = ruled_album(eligible, roles, _audit_settings(service))
    if key is None:
        albums = ", ".join(sorted({copy.album or "" for copy in eligible})[:3])
        reason = why.replace("_", " ")
        note = (
            "twin_conflict: approved copies with the file's fingerprint were decided on releases "
            f"the album-choice rules cannot order ({albums}; {reason}); Review decides."
        )
        if not proposals:
            return proposals, note
        first = proposals[0]
        marked = replace(
            first, query_summary=_with_marker(first.query_summary, TWIN_CONFLICT_MARKER)
        )
        return (marked, *proposals[1:]), note
    deciding = [copy for copy in eligible if _album_key(copy.album) == key]
    chosen = max(
        deciding, key=lambda copy: (len(copy.date or ""), copy.date or "", -copy.inventory_id)
    )
    twin = twins[chosen.inventory_id]
    evidence = EvidenceItem(
        source="Approved library copy",
        kind="approved_twin_decision",
        supports=True,
        weight=0.8,
        summary=(
            f'The approved copy "{twin.path}" with the file\'s fingerprint was decided as '
            f"{twin.album} ({twin.date or 'undated'})"
            f"{', album artist ' + twin.album_artist if twin.album_artist else ''}; "
            f"{twin.fingerprint_note()} ({why.replace('_', ' ')})."
        )[:500],
        source_url=None,
        retrieved_at=now,
    )
    notes = [conflict_text] if conflict_text else []
    lead = proposals[0] if proposals else None
    if lead is not None and _same_release(lead, twin):
        changed = replace(lead, evidence=(*lead.evidence, evidence))
        if lead_choice != "off":
            changed = replace(
                changed,
                query_summary=_with_marker(changed.query_summary, TWIN_DECISION_LEAD_MARKER),
            )
        changed, dated = _with_precise_date(changed, twin, fill)
        notes.append(
            f'Approved copies with the file\'s fingerprint were decided as "{twin.album}", the '
            "album research leads with"
            + (f"; their date {twin.date} fills research's year." if dated else ".")
        )
        return (changed, *proposals[1:]), " ".join(notes)
    if lead_choice == "off":
        return proposals, " ".join(notes) or None
    leads = lead_choice == "lead_when_consistent" and (
        lead is None or not _proven_recording(service, inventory, lead)
    )
    built = _twin_proposal(
        twin,
        TWIN_DECISION_LEAD_MARKER if leads else TWIN_DECISION_OFFERED_MARKER,
        now,
        evidence,
    )
    if leads:
        notes.append(
            f"Research has no proven recording; the decision of approved copies with the file's "
            f'fingerprint, "{twin.album}", leads.'
        )
        return _promoted_first(built, proposals), " ".join(notes)
    notes.append(
        f'Approved copies with the file\'s fingerprint were decided as "{twin.album}"; research '
        "leads with another release, so the decision is offered for Review."
    )
    ordered = (*proposals[:1], built, *proposals[1:])
    return tuple(replace(item, rank=rank) for rank, item in enumerate(ordered, start=1)), " ".join(
        notes
    )


__all__ = ["TWIN_PROVIDER", "with_twin_decisions"]
