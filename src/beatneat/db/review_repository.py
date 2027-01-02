"""Persistence for explainable, non-mutating identification review."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import heapq
import json
import math
import os
import pickle  # nosec B403
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime
from functools import lru_cache
from operator import attrgetter
from pathlib import Path
from string import ascii_letters
from types import SimpleNamespace
from typing import Any, Final, Literal, cast

from sqlalchemy import (
    Integer,
    Row,
    Select,
    String,
    and_,
    bindparam,
    case,
    delete,
    exists,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, aliased, load_only, sessionmaker
from sqlalchemy.sql.elements import TextClause

from beatneat.application.evidence_confidence import (
    KNOWN_PROPOSAL_PROVIDERS,
    UNSCORED_PROVIDERS,
    EvidenceConfidence,
    FileFacts,
    evidence_confidence,
    proposal_evidence_confidence,
    proposal_facts,
)
from beatneat.application.gui_yield import pause_for_gui
from beatneat.application.marker_names import plain_summary
from beatneat.application.metadata_comparison import (
    describe_difference,
    display_spelling_differs,
    keep_file_display_spelling,
    metadata_change_proposed,
    metadata_values_differ,
    projected_file_spelling,
    repair_lookalike_punctuation,
    review_values_differ,
    with_file_spelling,
    with_plain_punctuation,
)
from beatneat.application.proposal_quality import (
    assess_filename_proposal,
    filename_title_hint,
    title_names_another_segment,
)
from beatneat.application.review_album_artist import (
    ReviewAlbumArtistEvidence,
    ReviewAlbumArtistRules,
)
from beatneat.application.review_release_positions import with_cleared_positions, written_positions
from beatneat.application.review_spellings import (
    ReviewSpellingSnapshot,
    snapshot_review_spellings,
)
from beatneat.application.review_warnings import why_warnings
from beatneat.application.why_builder import (
    WhyCandidate,
    WhyContext,
    WhyEvidence,
    build_why,
    why_from_record,
    why_record,
)
from beatneat.config import UserSettings
from beatneat.db.decode_verify_repository import glitch_phrases_in
from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.identification_repository import (
    MANUAL_FINGERPRINT_ALGORITHM,
    MANUAL_VALUES_RUN_VERSION,
    IdentificationWorkRepository,
)
from beatneat.db.models import (
    CandidateEvidenceModel,
    FingerprintModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
    ReviewExecutionSnapshotModel,
)
from beatneat.db.own_edits import OwnEdits, own_edits
from beatneat.db.proposal_continuity import current_candidate, review_notice
from beatneat.db.rehearsal import active_rehearsal
from beatneat.db.repositories import applied_record_ids, damaged_source_expression, normalize_path
from beatneat.db.review_queue_values import (
    QueueApprovalValues,
    QueueCandidateValues,
    QueueInventoryValues,
)
from beatneat.db.reviewer_decision_repository import (
    ReviewerDecisionRepository,
    active_intent_exists,
    active_reject_exists,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.db.sqlite_mapping import mapped_read
from beatneat.db.undone_applies import latest_applied_id, undo_times
from beatneat.domain.artist_credit import artist_credit_for_policy
from beatneat.domain.artist_names import approval_artist_changed
from beatneat.domain.audit_currency import OUTDATED_STATE, effective_verdict
from beatneat.domain.duration import (
    audit_findings_report_damage,
    duration_anomaly_phrase,
    review_duration_comparison,
)
from beatneat.domain.folder_trust import trusted_folder
from beatneat.domain.genre_policy import GenrePolicy
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.identification import (
    INBOX_WRITE_PROVIDER,
    KEPT_RELEASE_PROVIDER,
    MANUAL_VALUES_NOTE_KIND,
    MANUAL_VALUES_PROVIDER,
    TRANSACTION_ONLY_PROVIDERS,
    WRITTEN_TWIN_PROVIDER,
    CandidateProposal,
    CandidateRecord,
    EvidenceItem,
    ReviewDossier,
    ReviewQueueItem,
    carries_exact_values,
)
from beatneat.domain.metadata import Positions, normalize_position
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.pipeline import (
    RECORDING_CHECK_REASONS,
    IdentificationState,
    ReviewState,
    confidence_band_for,
    release_confidence_band_for,
)
from beatneat.domain.plugin_provider import (
    PLUGIN_NEEDS_REVIEW,
    PLUGIN_ONE_AT_A_TIME,
    PLUGIN_REVIEW_REASON,
    is_plugin_evidence,
    is_plugin_provider,
    plugin_id_of,
    plugin_provider,
)
from beatneat.domain.review_dates import (
    FINER_FILE_DATE_NOTE,
    LEGACY_YEAR_REAPPROVAL,
    RELEASE_DATE_EVIDENCE_KIND,
    default_manual_review_date,
    keep_finer_date,
    legacy_approved_date,
    manual_review_date,
    release_date_evidence_values,
    review_date_choices,
    review_date_evidence_needed,
)
from beatneat.domain.review_release_fields import (
    RELEASE_KEEP_FIELDS,
    KeptReleaseValues,
    keep_approved_positions,
    release_fields_kept,
)
from beatneat.domain.source_damage import classify_source_integrity
from beatneat.domain.unreadable_audio import kind_text
from beatneat.domain.why import WhyDocument

# The inventory reason recorded when research confirms the file's current managed tags.
PROVIDER_MATCHES_CURRENT_TAGS_REASON = (
    "Provider identification matches current managed tags and existing artwork."
)
# 0.7.70: an automatic approval of a candidate whose release a reviewer decision rejected.
REJECTED_RELEASE_MESSAGE = (
    "A reviewer decision rejected this candidate's release; it is never approved automatically."
)
# 0.8.62: why a track left Review when the plugin that proposed its change was removed.
PLUGIN_WITHDRAWN_REASON = (
    "The plugin that proposed a change was removed; its proposal was withdrawn."
)


@dataclass(frozen=True, slots=True)
class PluginCandidateOutcome:
    """What ``add_plugin_candidate`` did: the new candidate's id, or why it added none
    (``approved``, ``unavailable``, ``waiting``, ``no_title``, ``no_artist``)."""

    candidate_id: str | None
    skipped: str | None


@dataclass(frozen=True, slots=True)
class ReviewDecisionTarget:
    """One explicit current Review proposal selected for a persisted decision."""

    path: Path
    candidate_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.path, Path) or not str(self.path):
            raise ValueError("Review decision target requires a path.")
        if not isinstance(self.candidate_id, str) or not self.candidate_id.strip():
            raise ValueError("Review decision target requires a candidate ID.")


@dataclass(frozen=True, slots=True)
class ReviewDecisionRecord:
    """One immutable persisted Review decision snapshot."""

    id: str
    batch_id: str
    inventory_record_id: int
    candidate_id: str
    path: Path
    decision: Literal["approved", "kept_unresolved"]
    reason: str | None
    provider: str
    provider_recording_id: str | None
    provider_release_id: str | None
    proposed_title: str
    proposed_artist: str
    proposed_album: str | None
    confidence_score: float
    decided_at: datetime
    origin: Literal["manual", "full_auto", "inbox"] = "manual"
    proposed_date: str | None = None
    proposed_genre: str | None = None
    proposed_composer: str | None = None
    proposed_producer: str | None = None
    proposed_publisher: str | None = None
    keep_current_filename: bool = False
    kept_release_values: KeptReleaseValues = field(default_factory=KeptReleaseValues)
    # None distinguishes approvals recorded before choices were stored.
    keep_current_text_fields: frozenset[str] | None = None
    date_choice: str | None = None

    def needs_date_reapproval(self, current: str | None, cleared: Sequence[str] = ()) -> bool:
        return (
            self.keep_current_text_fields is None
            and "date" not in cleared
            and legacy_approved_date(current, self.proposed_date) != self.proposed_date
        )


@dataclass(frozen=True, slots=True)
class CandidateReleaseContext:
    """Release-level facts research found for one candidate (0.7.8)."""

    album: str | None
    album_artist: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    # 0.7.77: who supplied the album artist (a reviewer's "manual-values" is written as it stands).
    provider: str | None = None


@dataclass(frozen=True, slots=True)
class ReviewDecisionValues:
    """Exact managed tag values captured when a proposal is approved."""

    title: str
    artist: str
    album: str | None
    date: str | None
    genre: str | None
    composer: str | None
    producer: str | None
    publisher: str | None
    keep_current_filename: bool = False
    keep_current_release_fields: frozenset[str] = frozenset()
    keep_current_text_fields: frozenset[str] = frozenset()
    date_choice: str | None = None

    def __post_init__(self) -> None:
        if not self.title.strip() or not self.artist.strip():
            raise ValueError("Approved Review values require a title and artist.")
        if not self.keep_current_release_fields <= RELEASE_KEEP_FIELDS:
            raise ValueError("Only the current album artist, track or disc can be kept here.")
        if not self.keep_current_text_fields <= {
            "title",
            "artist",
            "album",
            "date",
            "genre",
            "composer",
            "producer",
            "publisher",
        }:
            raise ValueError("Only managed text fields can be kept with these choices.")


@dataclass(frozen=True, slots=True)
class ManualValuesApproval:
    """Reviewer-supplied effective values for one explicit manual approval (0.7.17).

    ``values`` are the exact managed values the decision freezes (supplied fields plus the
    current file values that were kept). The release-level album artist and positions are
    stored on the manual candidate, where Apply reads researched release context.
    """

    values: ReviewDecisionValues
    evidence_note: str
    supplied_fields: tuple[str, ...]
    source_size_bytes: int
    source_modified_time_ns: int
    bind_proposal: bool = False
    album_artist: str | None = None
    track_number: int | None = None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    # 0.7.19: a researched candidate of the same file and current run whose MusicBrainz
    # release, release group and recording the manual candidate keeps, so artwork discovery can
    # still offer that release's Cover Art Archive images. The supplied values still win.
    release_candidate_id: str | None = None
    # 0.7.70: the MusicBrainz release a reviewer decision names when no current candidate of it
    # exists (``release_candidate_id`` wins when both are given).
    release_context: ManualReleaseContext | None = None
    # 0.7.96 part B: the fields the decision clears (``domain/cleared_fields``),
    # stored in ``review_decision_clears`` beside the decision (migration 0077).
    cleared_fields: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ManualReleaseContext:
    """MusicBrainz release identity a manual-values candidate kept from a researched one."""

    candidate_id: str
    provider: str
    provider_release_id: str | None
    release_group_id: str | None
    provider_recording_id: str | None
    edition: str | None


@dataclass(frozen=True, slots=True)
class ReviewHistorySnapshot:
    """Stable append-only sequence boundary for one History paging session."""

    total: int
    max_sequence: int


# 0.8.34 (part SB): the whole queue's rows are loaded this many at a time, so its reader can
# leave the GIL to a busy GUI thread between them (``_list_queue``).
_QUEUE_PARTITION_ROWS = 32
_QUEUE_VALUE_PARTITION_ROWS = 256


@dataclass(frozen=True, slots=True)
class LeadingCandidate:
    """A file's first current proposal, with only the values a list of files shows."""

    title: str
    artist: str
    album: str | None
    confidence_score: float
    provider: str
    status: str


class FieldPolicyHold(ValueError):
    """0.8.37 (part RP): an approval refused because the field write policies keep the date of a
    proposal that moves the track to another album (``domain/field_policies``): the track waits
    for Review instead of a half-written album."""

    def __init__(self, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.path = path


_QUEUE_INVENTORY_COLUMNS = tuple(
    getattr(InventoryRecordModel, name) for name in QueueInventoryValues._fields
)
_QUEUE_CANDIDATE_COLUMNS = tuple(
    getattr(IdentificationCandidateModel, name) for name in QueueCandidateValues._fields
)
_QUEUE_INVENTORY_WIDTH = len(_QUEUE_INVENTORY_COLUMNS)

type _QueueReadRow = (
    Row[InventoryRecordModel, IdentificationCandidateModel, str | None]
    | tuple[QueueInventoryValues, QueueCandidateValues, str | None]
)


@lru_cache(maxsize=16384)
def _project_album_or_credit_spelling(
    current: str | None,
    proposed: str | None,
    *,
    credit: bool = False,
    plain_punctuation: bool = False,
) -> tuple[str | None, str | None]:
    # Titles are nearly all unique. Album and credit pairs repeat across the queue.
    return projected_file_spelling(
        current, proposed, credit=credit, plain_punctuation=plain_punctuation
    )


_queue_review_date_choices = lru_cache(maxsize=8192)(review_date_choices)


def _queue_path_key(path: str, parsed: Path | None = None) -> str:
    """The normalized path used by Review's sparse decode findings."""
    # A drive-rooted Windows path without alternate separators or single-dot components has the
    # same spelling as its Path. Keep using Path's rules for the other supported forms.
    if (
        os.name == "nt"
        and path[1:3] == ":\\"
        and path[0] in ascii_letters
        and "/" not in path
        and "\\\\" not in path
        and "\\.\\" not in path
        and not path.endswith(("\\", "\\."))
    ):
        return normalize_path(path)
    return normalize_path(parsed if parsed is not None else Path(path))


class IdentificationReviewRepository:
    """Store and review proposals without applying them to MP3 metadata."""

    def __init__(self, session: Session, *, settings: UserSettings | None = None) -> None:
        self._session = session
        self._filename_artist_ids: dict[str, str | None] = {}
        if settings is None:
            settings = UserSettingsRepository(session).load()
        self._featured_artist_policy = settings.featured_artist_policy
        self._featured_artist_join_style = settings.featured_artist_join_style
        # 0.7.70: whether a reviewer decision closes research's new proposals.
        self._decisions_close_research = settings.reviewer_decisions_close_research
        # 0.8.21, rulings (dm)/(dn): a junk genre is never carried into a proposal
        # and a carried genre takes its most common spelling. 0.8.33: made when first used
        # (``_genres``): a read that carries no genre (Review's selection) never counts them.
        self._settings = settings
        # 0.8.37 (part LA): research's typographic marks in titles and albums are
        # approved as plain ASCII marks unless the file uses them (research_punctuation).
        self._plain_punctuation = settings.research_punctuation == "plain"
        self._genre_policy: GenrePolicy | None = None
        self._shared_spellings: ReviewSpellingSnapshot | None = None
        # 0.7.55: the minimal manual run the last ``approve_manual_values`` recorded, if any.
        self.manual_run_created: str | None = None
        # 0.7.70: what the last ``replace_candidates`` did with the track's reviewer decision.
        self.reviewer_decision_outcome: str | None = None

    @property
    def _genres(self) -> GenrePolicy:
        """The genre policy of the saved settings, with the library's canonical spellings."""

        if self._genre_policy is None:
            from beatneat.application.genre_policy import genre_policy

            self._genre_policy = genre_policy(self._session, self._settings)
        return self._genre_policy

    @functools.cached_property
    def _queue_written_genre(self) -> Callable[[str | None], str | None]:
        return lru_cache(maxsize=4096)(self._genres.written)

    @functools.cached_property
    def _queue_shown_genre(self) -> Callable[[str | None], str | None]:
        return lru_cache(maxsize=4096)(self._genres.shown)

    def _proposed_artist(self, artist: str) -> str:
        """Project persisted provider credit through the current user preference."""

        return artist_credit_for_policy(
            artist,
            self._featured_artist_policy,
            self._featured_artist_join_style,
        )

    def _candidate_record(
        self, model: IdentificationCandidateModel, date_evidence: tuple[str, ...] = ()
    ) -> CandidateRecord:
        return _candidate_record(
            model,
            # Reviewer-supplied values and a written twin's values (0.7.36) are recorded exactly;
            # the featured-artist display policy projects provider credits, not those.
            artist=(
                model.artist
                if carries_exact_values(model.provider)
                else self._proposed_artist(model.artist)
            ),
            date_evidence=date_evidence,
        )

    def _candidate_date_evidence(self, candidate_ids: Sequence[str]) -> dict[str, tuple[str, ...]]:
        if not candidate_ids:
            return {}
        summaries: dict[str, list[tuple[str, str]]] = {}
        for candidate_id, summary in self._session.execute(
            text("""
                SELECT evidence.candidate_id, evidence.summary
                FROM json_each(:ids) AS wanted
                CROSS JOIN candidate_evidence AS evidence INDEXED BY ix_review_evidence_kind
                  ON evidence.candidate_id = wanted.value AND evidence.kind = :kind
                """),
            {
                "ids": json.dumps(list(dict.fromkeys(candidate_ids))),
                "kind": RELEASE_DATE_EVIDENCE_KIND,
            },
        ):
            summaries.setdefault(candidate_id, []).append((RELEASE_DATE_EVIDENCE_KIND, summary))
        return {
            candidate_id: release_date_evidence_values(items)
            for candidate_id, items in summaries.items()
        }

    def _default_approval_values(
        self,
        inventory: InventoryRecordModel,
        candidate: IdentificationCandidateModel,
        date_evidence: tuple[str, ...] = (),
        *,
        origin: Literal["manual", "full_auto"],
        artist: str | None = None,
    ) -> ReviewDecisionValues:
        """Materialize policy-governed values for bulk and automation approval paths.
        0.9.10: ``artist`` is the spelling Review shows, when it is not research's own.

        A researched title, artist or album that only drops the file's diacritics keeps the
        file's spelling (0.7.25), and so does an artist credit that only drops the file's edge
        punctuation (0.7.26) and a title that only loses the file's capitals, spaces or
        punctuation (0.7.32).
        """

        if candidate.provider == WRITTEN_TWIN_PROVIDER or is_plugin_provider(candidate.provider):
            # 0.7.36: exactly the values written to the byte-identical twin. 0.8.62: a plugin's
            # proposal is its exact values too (its other fields hold the file's own values).
            return ReviewDecisionValues(
                title=candidate.title,
                artist=candidate.artist,
                album=candidate.album or inventory.album,
                date=candidate.original_release_date or candidate.release_date or inventory.date,
                genre=self._genres.carried(candidate.genre, inventory.genre),
                composer=candidate.composer,
                producer=candidate.producer,
                publisher=candidate.publisher,
                keep_current_filename=False,
            )
        plain = self._plain_punctuation
        researched_date = candidate.original_release_date or candidate.release_date
        evidence_dates = (candidate.release_date, *date_evidence)
        date_choice = None
        kept_text = frozenset[str]()
        if carries_exact_values(candidate.provider):
            approved_date = researched_date
        elif origin == "full_auto":
            approved_date = keep_finer_date(inventory.date, researched_date, evidence_dates)
        else:
            compared = manual_review_date(inventory.date, researched_date, evidence_dates)
            approved_date, keep_date = default_manual_review_date(inventory.date, compared)
            date_choice = approved_date if compared.choices else None
            if keep_date:
                kept_text = frozenset({"date"})
        return ReviewDecisionValues(
            title=(
                with_file_spelling(
                    inventory.title, candidate.title, title=True, plain_punctuation=plain
                )
                or candidate.title
            ),
            artist=(
                artist
                or with_file_spelling(
                    inventory.artist, self._proposed_artist(candidate.artist), credit=True
                )
                or candidate.artist
            ),
            album=(
                with_file_spelling(inventory.album, candidate.album, plain_punctuation=plain)
                or inventory.album
            ),
            date=approved_date or inventory.date,
            genre=self._genres.carried(candidate.genre, inventory.genre),
            composer=candidate.composer,
            producer=candidate.producer,
            publisher=candidate.publisher,
            keep_current_filename=False,
            keep_current_text_fields=kept_text,
            date_choice=date_choice,
        )

    def replace_candidates(
        self,
        path: Path,
        proposals: tuple[CandidateProposal, ...],
        *,
        identification_run_id: str | None = None,
        review_required: bool = True,
        identification_note: str | None = None,
    ) -> list[CandidateRecord]:
        """Atomically replace a file's candidate dossier set."""
        clean_note = None
        if identification_note is not None:
            clean_note = " ".join(identification_note.split())
            if not clean_note:
                raise ValueError("Identification note must not be blank.")
            clean_note = clean_note[:500]
        inventory = self._required_inventory(path)
        run_scope = (
            IdentificationCandidateModel.identification_run_id.is_(None)
            if identification_run_id is None
            else IdentificationCandidateModel.identification_run_id == identification_run_id
        )
        existing_ids = self._session.scalars(
            select(IdentificationCandidateModel.id).where(
                IdentificationCandidateModel.inventory_record_id == inventory.id,
                run_scope,
            )
        ).all()
        if existing_ids:
            if identification_run_id is not None:
                raise ValueError("Normalized identification-run dossiers are immutable.")
            self._session.execute(
                delete(CandidateEvidenceModel).where(
                    CandidateEvidenceModel.candidate_id.in_(existing_ids)
                )
            )
            self._session.execute(
                delete(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.id.in_(existing_ids)
                )
            )

        if identification_run_id is None:
            # These proposals belong to no research run. The song's last one would hide them.
            inventory.current_identification_run_id = None
        stored_models: list[IdentificationCandidateModel] = []
        # 0.8.58: the evidence confidence model research uses now (a confirmed refit, else the
        # shipped one), read once for the dossier.
        evidence_model = _active_evidence_model(self._session) if proposals else None
        for proposal in sorted(proposals, key=lambda item: item.rank):
            recording_confidence = (
                proposal.confidence_score
                if proposal.recording_confidence_score is None
                else proposal.recording_confidence_score
            )
            # Independent structured catalogs can prove an original album without supplying a
            # MusicBrainz release ID. Preserve the resolver's explicit release confidence instead
            # of erasing that cross-catalog evidence at the persistence boundary.
            release_confidence = proposal.release_confidence_score
            model = IdentificationCandidateModel(
                id=str(uuid.uuid4()),
                inventory_record_id=inventory.id,
                identification_run_id=identification_run_id,
                provider=proposal.provider,
                provider_recording_id=proposal.provider_recording_id,
                provider_release_id=proposal.provider_release_id,
                title=proposal.title,
                artist=proposal.artist,
                album=proposal.album,
                release_group_id=proposal.release_group_id,
                release_date=proposal.release_date,
                original_release_date=proposal.original_release_date,
                edition=proposal.edition,
                genre=proposal.genre,
                composer=proposal.composer,
                producer=proposal.producer,
                publisher=proposal.publisher,
                release_track_number=proposal.release_track_number,
                release_track_total=proposal.release_track_total,
                release_disc_number=proposal.release_disc_number,
                release_disc_total=proposal.release_disc_total,
                album_artist=proposal.album_artist,
                source_url=proposal.source_url,
                confidence_score=proposal.confidence_score,
                recording_confidence_score=recording_confidence,
                recording_confidence_band=confidence_band_for(recording_confidence).value,
                release_confidence_score=release_confidence,
                release_confidence_band=(
                    release_confidence_band_for(release_confidence).value
                    if release_confidence is not None
                    else "unmatched"
                ),
                rank=proposal.rank,
                status="proposed",
                query_summary=proposal.query_summary,
                retrieved_at=proposal.retrieved_at.astimezone(UTC),
                # 0.8.25 (part W): the structured why, recorded beside the sentence.
                why_json=_recorded_why(proposal, inventory, recording_confidence),
            )
            # 0.8.37 part AC2: the evidence confidence, from the proposal's evidence and the
            # file's tags as they are now (when it is proposed).
            confidence = proposal_evidence_confidence(
                proposal, proposals, inventory, model=evidence_model
            )
            if confidence is not None:
                model.evidence_confidence = round(confidence.overall, 4)
                model.evidence_confidence_json = confidence.json()
            self._session.add(model)
            self._session.flush()
            for evidence in proposal.evidence:
                self._session.add(
                    CandidateEvidenceModel(
                        candidate_id=model.id,
                        source=evidence.source,
                        kind=evidence.kind,
                        supports=evidence.supports,
                        weight=evidence.weight,
                        summary=evidence.summary,
                        source_url=evidence.source_url,
                        retrieved_at=evidence.retrieved_at.astimezone(UTC),
                    )
                )
            stored_models.append(model)

        inventory.candidate_count = len(stored_models)
        inventory.confidence_score = (
            None if not stored_models else max(model.confidence_score for model in stored_models)
        )
        inventory.recording_confidence_band = confidence_band_for(inventory.confidence_score).value
        release_scores = [
            model.release_confidence_score
            for model in stored_models
            if model.release_confidence_score is not None
        ]
        inventory.release_confidence_score = max(release_scores, default=None)
        inventory.release_confidence_band = release_confidence_band_for(
            inventory.release_confidence_score
        ).value
        if stored_models and review_required:
            inventory.identification_state = (
                IdentificationState.IDENTIFIED.value
                if len(stored_models) == 1
                else IdentificationState.AMBIGUOUS.value
            )
            inventory.review_state = ReviewState.REQUIRED.value
            inventory.unresolved_reason = clean_note
        elif stored_models:
            inventory.identification_state = IdentificationState.IDENTIFIED.value
            inventory.review_state = ReviewState.NOT_READY.value
            inventory.unresolved_reason = PROVIDER_MATCHES_CURRENT_TAGS_REASON
            if identification_run_id is not None:
                run = self._session.get(IdentificationRunModel, identification_run_id)
                if run is not None:
                    run.settled_values_json = json.dumps(_compared_inventory_values(inventory))
        else:
            inventory.identification_state = IdentificationState.UNRESOLVED.value
            inventory.review_state = ReviewState.NOT_READY.value
            inventory.unresolved_reason = (
                clean_note or "No provider-backed candidates met the acceptance threshold."
            )
        self._session.flush()
        self.reviewer_decision_outcome = None
        if identification_run_id is not None and stored_models and self._decisions_close_research:
            # 0.7.70: a reviewer's keep, or a written decision the file still carries, closes
            # research's new proposals instead of sending the track back to Review; a decision
            # that no longer fits is recorded stale.
            self.reviewer_decision_outcome = ReviewerDecisionRepository(
                self._session
            ).after_research(inventory, stored_models, identification_run_id=identification_run_id)
            self._session.flush()
        return [self._candidate_record(model) for model in stored_models]

    def count_applied(self) -> int:
        """Count current Review rows whose latest durable candidate was applied."""

        value = self._session.scalar(
            applied_record_ids(self._session)
            .with_only_columns(
                func.count(func.distinct(IdentificationCandidateModel.inventory_record_id))
            )
            .where(
                InventoryRecordModel.review_state == ReviewState.NOT_READY.value,
                InventoryRecordModel.status != "unavailable",
            )
        )
        return int(value or 0)

    def reconcile_current_candidate_review_state(self, path: Path) -> bool:
        """Reopen a stale no-change projection when its current dossier now differs.

        Provider dossiers are immutable evidence. A later tag edit can make a dossier that was
        originally stored as ``not_ready`` actionable without changing the source identity. Only
        a current ``proposed`` candidate is eligible; applied/selected decisions remain governed by
        their immutable approval and Keep Current choices.
        """

        inventory = self._required_inventory(path)
        if inventory.review_state != ReviewState.NOT_READY.value:
            return False
        candidates = self.list_current_candidates(path, limit=1)
        if not candidates or candidates[0].status != "proposed":
            return False
        from beatneat.application.identification_service import research_tag_pairs

        pairs = research_tag_pairs(
            candidates[0], inventory, plain_punctuation=self._plain_punctuation
        )
        changed = tuple(
            (now, proposed) for now, proposed in pairs if review_values_differ(now, proposed)
        )
        if not changed:
            return False
        run_id = inventory.current_identification_run_id
        run = None if run_id is None else self._session.get(IdentificationRunModel, run_id)
        if run is not None:
            if run.settled_values_json is not None:
                try:
                    settled = json.loads(run.settled_values_json)
                except (TypeError, ValueError):
                    settled = None
                if settled == _compared_inventory_values(inventory):
                    return False
            elif (run.source_size_bytes, run.source_modified_time_ns) == (
                inventory.size_bytes,
                inventory.modified_time_ns,
            ):
                return False
        elif not any(metadata_values_differ(now, proposed) for now, proposed in changed):
            # Earlier inventories can have a settled candidate without its source snapshot.
            # A spelling difference alone does not prove that its tags changed after research.
            return False
        inventory.review_state = ReviewState.REQUIRED.value
        inventory.unresolved_reason = (
            "Retained provider evidence differs from the current managed tags and requires a "
            "fresh Review decision."
        )
        self._session.flush()
        return True

    def list_queue(
        self,
        *,
        limit: int,
        offset: int,
        damaged_only: bool = False,
        undecided_only: bool = False,
    ) -> list[ReviewQueueItem]:
        """Return a bounded queue using the best original-album-aware candidate.

        ``damaged_only`` (0.7.40) keeps only rows whose file is a damaged source.
        ``undecided_only`` (0.7.70) leaves out rows an active reviewer decision governs (keep,
        hold, values or candidate; a stale decision is listed, it needs the reviewer).
        """

        return self._list_queue(
            limit=limit,
            offset=offset,
            normalized_path=None,
            damaged_only=damaged_only,
            undecided_only=undecided_only,
        )

    def list_opening_queue(self) -> list[ReviewQueueItem]:
        """Read a small sample for the desktop while a large full queue is loaded.

        Sampling an indexed inventory range avoids sorting or projecting the whole queue
        before showing anything. Small databases and sparse ranges can wait for the full read.
        This sample is never used for counts or batch decisions.
        """

        from beatneat.application.worker_reads import MINIMUM_ROWS

        record_id = InventoryRecordModel.id
        first, last = self._session.execute(
            select(
                select(record_id).order_by(record_id).limit(1).scalar_subquery(),
                select(record_id).order_by(record_id.desc()).limit(1).scalar_subquery(),
            )
        ).one()
        if first is None or last is None or last - first < MINIMUM_ROWS:
            return []
        return self._list_queue(
            limit=128,
            offset=0,
            normalized_path=None,
            id_range=(first, first + 1023),
        )

    def list_full_queue(
        self,
        *,
        damaged_only: bool = False,
        undecided_only: bool = False,
        processes: int | None = None,
        previous_by_record: Mapping[int, ReviewQueueItem] | None = None,
    ) -> list[ReviewQueueItem]:
        """The whole queue in one query, in ``list_queue``'s order (0.7.74).

        Paging the whole queue with ``list_queue(limit=500, offset=...)`` evaluated the full
        projection once per page and skipped the earlier rows each time: a queue of
        about 20,000 rows took 139 s that way and 11 s in one query, for the same rows
        in the same order. Every caller that needs the complete queue uses this.

        0.8.36 (part RC): a library of ``worker_reads.MINIMUM_ROWS`` tracks or more is read in
        ``processes`` worker processes (default: the ``worker_processes`` setting; 1 reads it
        here), by ranges of the inventory id, each on its own read-only connection with this
        repository's settings and genre spellings; the ranges are merged in the queue's order
        (confidence, then inventory id), so the items and their order are the one query's
        (81,000 rows on production: 24-52 s on about one core before). Read here instead while
        this session holds a write it has not committed, during a database rehearsal, or for an
        in-memory database. A desktop refresh can supply the currently displayed immutable
        rows by inventory id. An equal row is shared as soon as it is decoded, so a full
        repeat read never has to hold a second set of unchanged rows.
        """

        if processes != 1:
            parallel = self._list_full_queue_in_workers(
                damaged_only=damaged_only,
                undecided_only=undecided_only,
                processes=processes,
                previous_by_record=previous_by_record,
            )
            if parallel is not None:
                return parallel
        return self._list_queue(
            limit=None,
            offset=0,
            normalized_path=None,
            damaged_only=damaged_only,
            undecided_only=undecided_only,
            previous_by_record=previous_by_record,
        )

    def _list_full_queue_in_workers(
        self,
        *,
        damaged_only: bool,
        undecided_only: bool,
        processes: int | None,
        previous_by_record: Mapping[int, ReviewQueueItem] | None,
    ) -> list[ReviewQueueItem] | None:
        """``list_full_queue`` read by ranges in worker processes; None: read it here."""

        from beatneat.application import worker_reads
        from beatneat.application.parallel_work import ordered_map
        from beatneat.db.trigger_health import release_projections_trusted

        if not release_projections_trusted(self._session.get_bind().engine):
            return None
        database = worker_reads.session_database(self._session)
        if database is None:
            return None
        low, high, rows = self._session.execute(
            select(
                func.min(InventoryRecordModel.id),
                func.max(InventoryRecordModel.id),
                func.count(InventoryRecordModel.id),
            )
        ).one()
        count = worker_reads.slice_processes(int(rows or 0), processes)
        if count <= 1 or low is None or high is None:
            return None
        policy = self._genres  # counted once here; every range uses the same spellings
        spellings = snapshot_review_spellings(self._session, self._settings)
        shared = (
            None if spellings is None else pickle.dumps(spellings, protocol=pickle.HIGHEST_PROTOCOL)
        )
        tasks: list[_QueueRange] = [
            (database, first, last, damaged_only, undecided_only, policy, shared)
            # Two ranges per worker: each range's statement costs about a second whatever
            # its rows. The results travel back in independently decodable chunks.
            for first, last in worker_reads.key_slices(int(low), int(high), count * 2)
        ]
        # Decode each completed range while later ranges still run. The merge waits for the
        # first row of every range, so leaving all decoding to the merge serializes the work.
        ranges = [
            [_unchanged_queue_row(item, previous_by_record) for item in _queue_range_items(buffers)]
            for buffers in ordered_map(
                _queue_range,
                tasks,
                processes=count,
                chunk_size=1,
                minimum_items=2,
                pause=pause_for_gui,
            )
        ]
        items: list[ReviewQueueItem] = []
        for item in heapq.merge(*ranges, key=_queue_order):
            pause_for_gui()
            items.append(item)
        return items

    def get_queue_item(self, path: Path) -> ReviewQueueItem | None:
        """Return the current Review projection for one exact inventory path."""

        items = self._list_queue(
            limit=1,
            offset=0,
            normalized_path=normalize_path(path),
        )
        return items[0] if items else None

    def list_queue_for_inventory(
        self, inventory_record_ids: tuple[int, ...], *, undecided_only: bool = False
    ) -> list[ReviewQueueItem]:
        """Return the same projection for one bounded set of inventory records."""
        if not 1 <= len(inventory_record_ids) <= 256:
            raise ValueError("Album Review accepts 1-256 inventory records.")
        return self._list_queue(
            limit=len(inventory_record_ids),
            offset=0,
            normalized_path=None,
            inventory_record_ids=inventory_record_ids,
            undecided_only=undecided_only,
        )

    def list_queue_page(
        self,
        *,
        limit: int,
        after: tuple[float, int] | None = None,
        state: str = "all",
        record_ids: Sequence[int] | None = None,
        candidate_ids: Sequence[str] | None = None,
    ) -> list[ReviewQueueItem]:
        """One keyset page of the queue in its order (0.8.62, Review in a browser).

        The rows after ``after`` (the last shown row's confidence and inventory record id) in
        ``list_queue``'s order, at most ``limit``; ``state`` keeps one of the queue's branches:
        ``decide`` (waiting for a decision), ``approved`` (approved, not applied), ``applied``
        or ``all``. The same projection as ``list_queue``; never an offset.
        """

        if not 1 <= limit <= 1000:
            raise ValueError("Review pagination is outside the supported bounds.")
        if state not in _QUEUE_BRANCHES:
            raise ValueError("Choose a listed Review state.")
        # The session's own changes are read through the ORM, which writes them first. Without
        # any, the page reads the values alone, as the whole queue does.
        entities = self._holds_changes()
        selected = record_ids is not None
        statement = (
            _queue_page_source(state, selected).limit(limit)
            if entities
            else _queue_page_values(state, selected, limit)
        )
        if candidate_ids is not None:
            statement = statement.where(
                IdentificationCandidateModel.id.in_(
                    select(
                        func.json_each(json.dumps(list(candidate_ids)))
                        .table_valued("value")
                        .c.value
                    )
                )
            )
        if after is not None:
            confidence, record = after
            statement = statement.where(
                or_(
                    IdentificationCandidateModel.confidence_score < confidence,
                    and_(
                        IdentificationCandidateModel.confidence_score == confidence,
                        InventoryRecordModel.id > record,
                    ),
                )
            )
        parameters = (
            {} if record_ids is None else {"page_record_ids": tuple(map(int, record_ids))[:1000]}
        )
        rows: list[_QueueReadRow]
        if entities:
            rows = list(self._session.execute(statement, parameters).all())
        else:
            found = self._session.connection().execute(statement, parameters)
            rows = [_queue_value_row(row) for row in found]
        return self._project_rows(rows, indexed_spellings=True)

    def _holds_changes(self) -> bool:
        """Whether the session has changes it has not written to the database yet."""

        return bool(self._session.new or self._session.dirty or self._session.deleted)

    def queue_keys(self, *, state: str, record_ids: Sequence[int]) -> list[tuple[float, int]]:
        """The queue order keys (the shown candidate's confidence, the record) of the rows of
        ``state`` among ``record_ids`` (at most 1,000), without projecting the rows (0.8.62)."""

        if state not in _QUEUE_BRANCHES:
            raise ValueError("Choose a listed Review state.")
        ids = tuple(int(record) for record in record_ids)[:1000]
        if not ids:
            return []
        statement = _queue_key_source(state, len(ids))
        return [
            (float(score), int(record))
            for score, record in self._session.execute(statement, {"page_record_ids": ids})
        ]

    def _list_queue(
        self,
        *,
        limit: int | None,
        offset: int,
        normalized_path: str | None,
        damaged_only: bool = False,
        undecided_only: bool = False,
        id_range: tuple[int, int] | None = None,
        inventory_record_ids: tuple[int, ...] | None = None,
        previous_by_record: Mapping[int, ReviewQueueItem] | None = None,
    ) -> list[ReviewQueueItem]:
        """Build the shared queue projection with an optional indexed exact-path scope.

        0.7.70: a candidate of a release an active reviewer decision rejected is never the
        proposal a row shows (nor, through the queue, what Full Auto or Approve All approves).

        0.8.65: a worker process reads its range of the queue with the local database file mapped
        (``db/sqlite_mapping``): its statement and evidence then read the cached pages in place
        instead of copying each one (1.8 -> 0.3 s a range with 22 workers, each on a new
        connection). Only a worker does: a page the disk cannot read ends a process that has the
        file mapped, where it otherwise fails one read. A worker may end (the parent then works
        its range unmapped and reports the error); the window and the server may not. Not while
        the session holds a write it has not committed or reads through a caller's own connection
        (a rehearsal), and not for an exact path or a few given rows.
        """

        with self._mapped_read(normalized_path is None and inventory_record_ids is None):
            return self._list_queue_rows(
                limit=limit,
                offset=offset,
                normalized_path=normalized_path,
                damaged_only=damaged_only,
                undecided_only=undecided_only,
                id_range=id_range,
                inventory_record_ids=inventory_record_ids,
                previous_by_record=previous_by_record,
            )

    @contextlib.contextmanager
    def _mapped_read(self, wanted: bool) -> Iterator[None]:
        from beatneat.application.parallel_work import in_worker_process
        from beatneat.application.worker_reads import writes_pending

        if (
            not wanted
            or not in_worker_process()
            or isinstance(self._session.get_bind(), Connection)
            or active_rehearsal() is not None
            or writes_pending(self._session)
        ):
            yield
            return
        with mapped_read(self._session.connection()):
            yield

    def _list_queue_rows(
        self,
        *,
        limit: int | None,
        offset: int,
        normalized_path: str | None,
        damaged_only: bool,
        undecided_only: bool,
        id_range: tuple[int, int] | None,
        inventory_record_ids: tuple[int, ...] | None,
        previous_by_record: Mapping[int, ReviewQueueItem] | None,
    ) -> list[ReviewQueueItem]:
        statement = _queue_statement(
            limit=limit,
            offset=offset,
            normalized_path=normalized_path,
            damaged_only=damaged_only,
            undecided_only=undecided_only,
        )
        parameters: dict[str, object] = {}
        if normalized_path is not None:
            parameters["queue_path"] = normalized_path
        if id_range is not None:
            # 0.8.36 (part RC): one range of a whole-queue read in a worker process.
            statement = _queue_range_statement(damaged_only, undecided_only)
            parameters = {"low_id": id_range[0], "high_id": id_range[1]}
            if limit is not None:
                statement = statement.limit(limit).offset(offset)
        if inventory_record_ids is not None:
            statement = statement.where(
                InventoryRecordModel.id.in_(inventory_record_ids),
                IdentificationCandidateModel.inventory_record_id.in_(inventory_record_ids),
            )
        # A statement made for this read alone (the given rows) isn't kept.
        own = inventory_record_ids is not None or (id_range is not None and limit is not None)
        values_of = _queue_values if own else _kept_queue_values
        if limit is None:
            # 0.8.34 (part SB): the whole queue (81,000 rows on production, 7 s of row loading
            # and 17 s of projection on a desktop worker) is loaded in partitions; between them
            # and between the rows projected below, a busy GUI thread gets the GIL
            # (``application/gui_yield``). The same rows, in the same order.
            rows: list[_QueueReadRow] = []
            if self._holds_changes():
                for partition in self._session.execute(
                    statement, parameters, execution_options={"yield_per": _QUEUE_PARTITION_ROWS}
                ).partitions():
                    rows.extend(partition)
                    pause_for_gui()
            else:
                # The whole-queue reader never edits these summaries. Select their values
                # directly to avoid building and then discarding an ORM identity per row.
                # 0.8.65: on the session's connection, without the ORM's row loading (the same
                # values, about 0.2 s less for the history library's 99,910 rows).
                for partition in (
                    self._session.connection()
                    .execute(
                        values_of(statement),
                        parameters,
                        execution_options={"yield_per": _QUEUE_VALUE_PARTITION_ROWS},
                    )
                    .partitions()
                ):
                    rows.extend(map(_queue_value_row, partition))
                    pause_for_gui()
        elif self._holds_changes():
            rows = list(self._session.execute(statement, parameters).all())
        else:
            found = self._session.connection().execute(values_of(statement), parameters)
            rows = [_queue_value_row(row) for row in found]
        return self._project_rows(
            rows,
            previous_by_record,
            batch_evidence=normalized_path is None,
            indexed_spellings=limit is not None,
            scoped=limit is not None or id_range is not None or damaged_only or undecided_only,
        )

    def _project_rows(
        self,
        rows: Sequence[_QueueReadRow],
        previous_by_record: Mapping[int, ReviewQueueItem] | None = None,
        *,
        batch_evidence: bool = True,
        indexed_spellings: bool = False,
        scoped: bool = True,
    ) -> list[ReviewQueueItem]:
        """The queue items of statement rows, through their latest durable approvals; an equal
        row of ``previous_by_record`` (the desktop's displayed rows, 0.8.61) is shared."""

        # The immutable approval remains the authoritative effective proposal after Apply.
        # Loading it only for currently-approved rows made an applied candidate fall back to
        # its original provider values, even when Keep Current or a later recheck had changed
        # the exact values written to the file. That projected stale metadata back into Review
        # as a fresh-looking difference immediately after a successful transaction.
        approved_candidate_ids = tuple(
            candidate.id
            for inventory, candidate, _duration_summary in rows
            if inventory.review_state == ReviewState.APPROVED.value or candidate.status == "applied"
        )
        latest_approval_by_candidate: dict[str, QueueApprovalValues] = {}
        if approved_candidate_ids:
            # 0.8.33: one statement for every read, the ids passed as its parameter: a list
            # inside a statement built per read formed a reference cycle that kept every id.
            # 0.8.65: the values a row needs, not an ORM entity per approval (0.7 s of a whole
            # queue's 36,600 applied rows).
            for row in self._session.execute(
                _approval_values_of_candidates(),
                {"candidate_ids": json.dumps(approved_candidate_ids)},
            ):
                approval = QueueApprovalValues._make(row)
                latest_approval_by_candidate.setdefault(approval.candidate_id, approval)
        # Whole-queue reads use the sparse verdict index. Pages and worker ranges seek only
        # the files they show, even when the Library has many other findings.
        glitch_ids = [inventory.id for inventory, _, _ in rows] if scoped else None
        glitches = glitch_phrases_in(self._session, inventory_ids=glitch_ids) if rows else {}
        clears = decision_clears_for(
            self._session, tuple(approval.id for approval in latest_approval_by_candidate.values())
        )
        date_evidence = self._candidate_date_evidence(
            [
                candidate.id
                for inventory, candidate, _duration in rows
                if candidate.id not in latest_approval_by_candidate
                and _needs_review_date_evidence(inventory.date, candidate)
            ]
        )
        # 0.8.65: the approved rows whose approval saved a cover that waits for Apply (the same
        # rows the approvals above are read for; one statement).
        saved_covers = (
            ReviewerDecisionRepository(self._session).approved_cover_candidates(
                inventory.id
                for inventory, candidate, _duration_summary in rows
                if inventory.review_state == ReviewState.APPROVED.value
                or candidate.status == "applied"
            )
            if approved_candidate_ids
            else {}
        )
        undone = undo_times(
            self._session,
            [
                str(candidate.id)
                for _inventory, candidate, _d in rows
                if candidate.status == "applied"
            ],
        )
        # A full queue or page shares local evidence. Single-track processing can use its
        # indexed lookups without loading the Library's complete alias index for every file.
        batch_rules: ReviewAlbumArtistRules | None = None
        album_evidence: ReviewAlbumArtistEvidence | None = None
        # Apply's recorded values are returned for settled rows. Only the live proposals
        # consult release evidence and recalculate their Album artist or filename agreement.
        live = [
            (inventory, candidate)
            for inventory, candidate, _ in rows
            if candidate.status != "applied"
        ]
        if live and batch_evidence:
            album_evidence, batch_rules = self._rules_for(live, indexed_spellings=indexed_spellings)
        edited = own_edits(
            self._session,
            [
                song
                for song, candidate, _ in rows
                if candidate.status == "proposed" and song.review_state == "required"
            ],
        )
        items: list[ReviewQueueItem] = []
        for inventory, candidate, duration_summary in rows:
            # 0.8.33: the desktop reads the queue on a worker; its GUI thread takes the GIL
            # between rows instead of waiting up to the switch interval per Python call. 0.8.34
            # (part SB): ``time.sleep(0)`` every 64 rows did not hand the GIL over;
            # ``pause_for_gui`` sleeps while the GUI thread is busy.
            pause_for_gui()
            latest_approval = latest_approval_by_candidate.get(candidate.id)
            item = self._queue_item(
                inventory,
                candidate,
                duration_summary,
                approval=latest_approval,
                edits=edited.get(inventory.id, ()),
                album_artist_rules=batch_rules,
                aliases_match=(
                    self._same_filename_artist
                    if album_evidence is None
                    else album_evidence.same_provider_artist
                ),
                cleared_fields=()
                if latest_approval is None
                else clears.get(latest_approval.id, ()),
                date_evidence=date_evidence.get(candidate.id, ()),
                glitches=glitches,
            )
            saved_cover = saved_covers.get(inventory.id) == candidate.id
            if saved_cover or candidate.id in undone:
                item = replace(
                    item,
                    saved_cover=saved_cover and candidate.id not in undone,
                    apply_undone=candidate.id in undone,
                    undone_at=undone.get(candidate.id),
                    undone_cover_kept=saved_cover and candidate.id in undone,
                )
            items.append(_unchanged_queue_row(item, previous_by_record))
        return items

    def _rules_for(
        self,
        rows: Sequence[
            tuple[
                InventoryRecordModel | QueueInventoryValues,
                IdentificationCandidateModel | QueueCandidateValues,
            ]
        ],
        *,
        indexed_spellings: bool,
        artists_only: bool = False,
    ) -> tuple[ReviewAlbumArtistEvidence, ReviewAlbumArtistRules]:
        """The spelling rules of these waiting rows and the evidence they share: each name is
        looked up once. ``artists_only`` (0.9.10): only what a track artist's spelling needs."""

        names = {
            name
            for inventory, candidate in rows
            for name in (
                inventory.artist,
                inventory.album_artist,
                candidate.artist,
                candidate.album_artist,
            )
            if name
        }
        settings = self._settings
        needs_releases = not artists_only or settings.artist_names_alphabet
        evidence = ReviewAlbumArtistEvidence.read(
            self._session,
            settings,
            [candidate for _, candidate in rows] if needs_releases else (),
            names=names,
        )
        credits: set[str] | None = None
        albums: set[str] | None = None
        if indexed_spellings and len(rows) > 1:
            credits, albums = set(), set()
            if (
                settings.approved_credit_spelling == "library"
                or settings.album_artist_accompaniment_credit == "plain_name"
            ):
                credits = names
            if settings.approved_album_spelling == "library_majority" and not artists_only:
                albums = {
                    value
                    for inventory, candidate in rows
                    for value in (inventory.album, candidate.album)
                    if value
                }
        return evidence, ReviewAlbumArtistRules(
            sessionmaker(bind=self._session.get_bind()),
            lambda: self._settings,
            source_session=self._session,
            queue_evidence=evidence,
            indexed_spellings=indexed_spellings,
            shared_spellings=self._shared_spellings,
            spelling_credits=credits,
            spelling_albums=albums,
        )

    def _queue_item(
        self,
        inventory: InventoryRecordModel | QueueInventoryValues,
        candidate: IdentificationCandidateModel | QueueCandidateValues,
        duration_summary: str | None,
        *,
        approval: QueueApprovalValues | None,
        album_artist_rules: ReviewAlbumArtistRules | None,
        aliases_match: Callable[[str, str], bool],
        date_evidence: tuple[str, ...] = (),
        cleared_fields: tuple[str, ...] = (),
        glitches: dict[str, str],
        edits: OwnEdits = (),
    ) -> ReviewQueueItem:
        """Project one row through its latest durable effective approval values."""

        def spelling_rules() -> ReviewAlbumArtistRules:
            nonlocal album_artist_rules
            if album_artist_rules is None:
                # One reader can be reused inside a transaction that writes the inventory.
                # A fresh adapter uses the current generation and the session's own changes.
                album_artist_rules = ReviewAlbumArtistRules(
                    sessionmaker(bind=self._session.get_bind()),
                    lambda: self._settings,
                    source_session=self._session,
                    indexed_spellings=True,
                )
            return album_artist_rules

        exact = carries_exact_values(candidate.provider)
        proposed_title = candidate.title if approval is None else approval.proposed_title
        proposed_artist = (
            (candidate.artist if exact else self._proposed_artist(candidate.artist))
            if approval is None
            else approval.proposed_artist
        )
        proposed_album = candidate.album if approval is None else approval.proposed_album
        # 0.7.25: Review suggests the file's own spelling of a researched title, artist or album
        # that only drops its diacritics ("Yael Naïm", not "Yael Naim"), and says so. 0.7.26:
        # likewise an artist credit that only drops its edge punctuation (".38 Special"). 0.7.32:
        # likewise a title that only loses capitals, spaces or punctuation ("Exhale (Shoop
        # Shoop)", not "exhale(shoop shoop)").
        spelling_kept: list[tuple[str, str, str]] = []
        # A written twin's values (0.7.36) are shown exactly as they were written to the twin.
        if approval is None and not exact:
            title, title_reason = projected_file_spelling(
                inventory.title,
                proposed_title,
                title=True,
                plain_punctuation=self._plain_punctuation,
            )
            artist, artist_reason = _project_album_or_credit_spelling(
                inventory.artist, proposed_artist, credit=True
            )
            proposed_album, album_reason = _project_album_or_credit_spelling(
                inventory.album, proposed_album, plain_punctuation=self._plain_punctuation
            )
            proposed_title = title or proposed_title
            proposed_artist = artist or proposed_artist
            if title_reason or artist_reason or album_reason:
                spelling_kept = [
                    (field, value, reason)
                    for field, value, reason in (
                        ("title", proposed_title, title_reason),
                        ("artist", proposed_artist, artist_reason),
                        ("album", proposed_album, album_reason),
                    )
                    if value and reason is not None
                ]
        # 0.9.10: the artist in the spelling an approval records (your own pick, the band's
        # preferred spelling, the Library's ...). Research naming the file's own artist is no
        # change by itself: respelling the Library's files is Artist names' work.
        researched_artist = proposed_artist
        if approval is None and not exact and candidate.status != "applied":
            proposed_artist = (
                spelling_rules().approval_artist(inventory, candidate, proposed_artist)
                or proposed_artist
            )
        respelled = proposed_artist != researched_artist
        researched_date = candidate.original_release_date or candidate.release_date
        date_choices: tuple[str, ...] = ()
        automatic_date_conflict = False
        approved_kept_text = None if approval is None else _review_choices(approval)[0]
        if approval is not None:
            proposed_date = (
                legacy_approved_date(inventory.date, approval.proposed_date)
                if approved_kept_text is None
                else approval.proposed_date
            )
            kept_finer_date = proposed_date != approval.proposed_date
        elif exact:
            proposed_date = researched_date
            kept_finer_date = False
        else:
            evidence_dates = (candidate.release_date, *date_evidence)
            compared = manual_review_date(inventory.date, researched_date, evidence_dates)
            proposed_date = compared.proposed
            kept_finer_date = (
                researched_date is not None
                and proposed_date != researched_date
                and proposed_date == inventory.date
            )
            if self._settings.field_policy_date not in {"never_change", "fill_if_empty"}:
                date_choices = compared.choices
                automatic_date_conflict = bool(
                    _queue_review_date_choices(inventory.date, researched_date, evidence_dates)
                )
        needs_date_reapproval = (
            approval is not None
            and candidate.status == "selected"
            and "date" not in cleared_fields
            and kept_finer_date
        )
        # 0.8.21: a junk genre is never proposed (ruling dm).
        genre = candidate.genre if approval is None else approval.proposed_genre
        proposed_genre = self._queue_written_genre(genre) if genre is not None else None
        proposed_composer = candidate.composer if approval is None else approval.proposed_composer
        proposed_producer = candidate.producer if approval is None else approval.proposed_producer
        proposed_publisher = (
            candidate.publisher if approval is None else approval.proposed_publisher
        )
        # 0.8.37 (part RP): the field write policies keep fields of a pending proposal at the
        # file's values (an approval was decided under them when it was made).
        policy_kept: tuple[str, ...] = ()
        policy_hold: str | None = None
        if approval is None and self._field_policies_active():
            decision = self._field_policy_decision(
                inventory,
                candidate,
                {
                    "title": proposed_title,
                    "artist": proposed_artist,
                    "album": proposed_album or inventory.album,
                    "date": proposed_date or inventory.date,
                    "genre": proposed_genre or inventory.genre,
                    "composer": proposed_composer or inventory.composer,
                    "producer": proposed_producer or inventory.producer,
                    "publisher": proposed_publisher or inventory.publisher,
                },
            )
            policy_kept = tuple(sorted(decision.kept_fields))
            policy_hold = decision.hold
            for item in decision.kept:
                if item.name == "title":
                    proposed_title = inventory.title or proposed_title
                elif item.name == "artist":
                    proposed_artist = inventory.artist or proposed_artist
                elif item.name == "album":
                    proposed_album = inventory.album
                elif item.name == "date":
                    proposed_date = inventory.date
                elif item.name == "genre":
                    proposed_genre = inventory.genre
                elif item.name == "composer":
                    proposed_composer = inventory.composer
                elif item.name == "producer":
                    proposed_producer = inventory.producer
                elif item.name == "publisher":
                    proposed_publisher = inventory.publisher
        # 0.8.63: the saved verdict as the app uses it (outdated when today's audit does not
        # stand behind it: never a damaged source).
        integrity = effective_verdict(inventory)
        path: Path | None = None

        def title_names_more() -> bool:
            nonlocal path
            if title_names_another_segment(inventory.title, proposed_title):
                return True
            if path is None:
                path = Path(inventory.path)
            return title_names_another_segment(filename_title_hint(path), proposed_title)

        # 0.7.20: name a material duration anomaly (or an unreliable file header) on the row
        # and in its reason; a duration anomaly lowers recording confidence without saying so.
        duration = review_duration_comparison(
            evidence_summary=duration_summary,
            header_seconds=inventory.duration_seconds,
            decoded_seconds=inventory.fingerprint_duration_seconds,
            title_names_more=title_names_more,
            # 0.8.63: an outdated saved verdict (domain/audit_currency) reports no damage.
            integrity_damage=lambda: (
                integrity[0] != OUTDATED_STATE and _audit_reports_damage(integrity[1])
            ),
            # 0.7.85: the counted length's header estimate, when the frames were counted.
            header_estimate=getattr(inventory, "header_duration_seconds", None),
        )
        duration_phrase = duration_anomaly_phrase(duration)
        damage = classify_source_integrity(*integrity)
        researched = _candidate_release_context(candidate)
        current_positions: Positions = (
            *normalize_position(inventory.track_number, inventory.track_total),
            *normalize_position(inventory.disc_number, inventory.disc_total),
        )
        positions, _verified = written_positions(
            self._settings.album_change_track_numbers,
            album_changed=metadata_values_differ(inventory.album, proposed_album),
            researched=researched,
            current=current_positions,
            keep_unverified=True,
        )
        kept_release: KeptReleaseValues = (
            _kept_release_values(approval) if approval is not None else {}
        )
        own = dict(edits)
        if "track" in own:
            kept_release["track_number"], kept_release["track_total"] = current_positions[:2]
        if "disc" in own:
            kept_release["disc_number"], kept_release["disc_total"] = current_positions[2:]
        if "album_artist" in own:
            kept_release["album_artist"] = inventory.album_artist
        positions = keep_approved_positions(positions, kept_release)
        positions = with_cleared_positions(positions, cleared_fields)
        kept_text = policy_kept if approval is None else (approved_kept_text or ())
        display_spelling_kept: list[str] = []
        keep_spelling = self._settings.write_display_only_spelling == "never"
        if keep_spelling:
            # Research and manual values retain their original spelling as evidence even
            # when the approval stores the permitted file spelling.
            for name, before, after in (
                ("title", inventory.title, proposed_title),
                ("artist", inventory.artist, proposed_artist),
                ("album", inventory.album, proposed_album),
            ):
                original = getattr(candidate, name) if after == before else after
                if name not in kept_text and display_spelling_differs(before, original):
                    display_spelling_kept.append(name)
            if "title" in display_spelling_kept:
                proposed_title = inventory.title or proposed_title
            if "artist" in display_spelling_kept:
                proposed_artist = inventory.artist or proposed_artist
            if "album" in display_spelling_kept:
                proposed_album = inventory.album
        only_respelled = respelled and not review_values_differ(inventory.artist, researched_artist)
        compared_artist = researched_artist if only_respelled else proposed_artist
        other_changes = positions != current_positions or _effective_metadata_changes(
            inventory,
            title=inventory.title or proposed_title if "title" in own else proposed_title,
            artist=inventory.artist or compared_artist if "artist" in own else compared_artist,
            album=inventory.album if "album" in own else proposed_album,
            date=inventory.date if automatic_date_conflict or "date" in own else proposed_date,
            genre=inventory.genre if "genre" in own else proposed_genre,
            composer=inventory.composer if "composer" in own else proposed_composer,
            producer=inventory.producer if "producer" in own else proposed_producer,
            publisher=inventory.publisher if "publisher" in own else proposed_publisher,
            cleared_fields=cleared_fields,
        )
        album_artist = inventory.album_artist
        # When an otherwise unchanged proposal keeps the file's album against research,
        # it also carries the album's existing credit. Otherwise an approval needs the
        # release-credit rules even if its track artist stays the same.
        carried_credit = (
            not other_changes
            and compared_artist == inventory.artist
            and (proposed_album or inventory.album) == inventory.album
            and candidate.album_artist in (None, inventory.album_artist)
            and (
                "album" in kept_text
                or metadata_change_proposed(proposed_album, candidate.album)
                or (approval is None and candidate.provider_release_id is None)
            )
            and "album_artist" not in kept_release
            and 'with album artist "various artists"'
            not in (candidate.query_summary or "").casefold()
        )
        if (
            candidate.status != "applied"
            and (
                approval is not None
                or other_changes
                or candidate.album_artist is not None
                or candidate.provider_release_id is not None
                or 'with album artist "various artists"'
                in (candidate.query_summary or "").casefold()
            )
            and not carried_credit
        ):
            album_artist = spelling_rules().projected_album_artist(
                inventory,
                candidate,
                researched=researched,
                album=proposed_album,
                artist=proposed_artist if other_changes else compared_artist,
                lock_artist="artist" in kept_text,
                lock_album="album" in kept_text,
                kept_release=kept_release,
                allow_fallback=other_changes or approval is not None,
            )
        if keep_spelling and display_spelling_differs(inventory.album_artist, album_artist):
            display_spelling_kept.append("album_artist")
            album_artist = inventory.album_artist
        kept_spelling_note = (
            f"Display-only spelling kept by your settings ({', '.join(display_spelling_kept)})."
            if display_spelling_kept
            else None
        )
        effective_changes = (
            (bool(date_choices) and "date" not in own)
            or other_changes
            or (
                (album_artist is not None or "album_artist" in cleared_fields)
                and review_values_differ(inventory.album_artist, album_artist)
            )
        )
        if only_respelled and not effective_changes:
            proposed_artist = researched_artist
        respelled = proposed_artist != researched_artist and "artist" not in policy_kept
        filename_alias = None
        filename_identity = None
        if approval is None and candidate.status == "proposed" and effective_changes:
            if path is None:
                path = Path(inventory.path)
            assessment = assess_filename_proposal(
                path,
                title=proposed_title,
                # A file is named after the artist research names, not after your spelling.
                artist=researched_artist if respelled else proposed_artist,
                album=proposed_album,
                current_title=inventory.title,
                current_artist=inventory.artist,
                current_album=inventory.album,
                aliases_match=aliases_match,
            )
            filename_alias = assessment.matched_artist_alias
            filename_identity = (
                assessment.state,
                assessment.title_similarity,
                assessment.artist_similarity,
            )
        known_provider = candidate.provider in KNOWN_PROPOSAL_PROVIDERS
        spelling_phrase = file_spelling_kept_phrase(spelling_kept)
        # The queue statement omits the stored normalized path. Reuse the filename's path.
        glitch_phrase = glitches.get(_queue_path_key(inventory.path, path)) if glitches else None
        trust = (
            trusted_folder(path or Path(inventory.path), self._settings.trusted_tag_folders)
            if self._settings.trusted_tag_folders
            else None
        )
        matching = (
            not effective_changes
            and inventory.review_state == ReviewState.REQUIRED.value
            and inventory.unresolved_reason not in RECORDING_CHECK_REASONS
            and not (
                trust
                and not all(
                    (
                        inventory.title,
                        inventory.artist,
                        inventory.album,
                        inventory.album_artist,
                        inventory.date,
                        inventory.artwork_count,
                    )
                )
            )
        )
        return ReviewQueueItem(
            inventory_record_id=inventory.id,
            path=inventory.path,
            current_title=inventory.title,
            current_artist=inventory.artist,
            current_album=inventory.album,
            current_album_artist=inventory.album_artist,
            current_track_number=inventory.track_number,
            current_track_total=inventory.track_total,
            current_disc_number=inventory.disc_number,
            current_disc_total=inventory.disc_total,
            top_candidate_id=candidate.id,
            proposed_title=proposed_title,
            proposed_artist=proposed_artist,
            proposed_album=proposed_album,
            confidence_score=candidate.confidence_score,
            evidence_confidence=candidate.evidence_confidence if known_provider else None,
            evidence_confidence_json=candidate.evidence_confidence_json if known_provider else None,
            candidate_count=inventory.candidate_count,
            review_state=ReviewState.NOT_READY.value if matching else inventory.review_state,
            matching_proposal=matching and candidate.status == "proposed",
            trusted_tag_folder=trust,
            provider=candidate.provider,
            why_warnings=why_warnings(
                candidate.provider,
                candidate.title,
                candidate.artist,
                candidate.album,
                candidate.query_summary,
                inventory.path,
                candidate.why_json,
            ),
            reason=" ".join(
                part
                for part in (
                    review_notice(inventory.unresolved_reason),
                    candidate.query_summary,
                    duration_phrase,
                    spelling_phrase,
                    LEGACY_YEAR_REAPPROVAL
                    if needs_date_reapproval
                    else FINER_FILE_DATE_NOTE
                    if kept_finer_date
                    else None,
                    kept_spelling_note,
                    glitch_phrase,
                )
                if part
            ),
            candidate_status=candidate.status,
            duration_integrity=duration_summary,
            current_date=inventory.date,
            proposed_date=proposed_date,
            proposed_genre=proposed_genre,
            proposed_composer=proposed_composer,
            proposed_producer=proposed_producer,
            proposed_publisher=proposed_publisher,
            # 0.8.21: Review shows a junk genre as no genre (ruling dm).
            current_genre=self._queue_shown_genre(inventory.genre)
            if inventory.genre is not None
            else None,
            current_composer=inventory.composer,
            current_producer=inventory.producer,
            current_publisher=inventory.publisher,
            metadata_inspection_version=inventory.metadata_inspection_version,
            current_artwork_count=inventory.artwork_count,
            effective_change_state=("metadata_changes" if effective_changes else "no_changes"),
            duration_local_seconds=None if duration is None else duration.local_seconds,
            duration_expected_seconds=None if duration is None else duration.expected_seconds,
            duration_delta_percent=None if duration is None else duration.delta_percent,
            duration_kind=None if duration is None else duration.kind,
            duration_header_seconds=None if duration is None else duration.header_seconds,
            damaged_source=damage.damaged,
            damage_summary=damage.summary,
            damage_findings=damage.findings if damage.damaged else (),
            integrity_outdated=damage.classification == "outdated",
            duration_phrase=duration_phrase,
            spelling_phrase=spelling_phrase,
            display_spelling_kept=tuple(display_spelling_kept),
            # 0.8.x (unreleased; part Y): why the audio cannot be read, in plain words.
            unreadable_phrase=(
                kind_text(inventory.fingerprint_failure_kind, inventory.fingerprint_decoded_share)
                or None
                if inventory.fingerprint_state == "failed"
                else None
            ),
            field_policy_kept=policy_kept,
            own_edits=edits,
            field_policy_hold=policy_hold,
            proposed_album_artist=album_artist,
            date_choices=date_choices,
            automatic_date_conflict=automatic_date_conflict,
            proposed_positions=positions,
            filename_artist_alias=filename_alias,
            filename_identity=filename_identity,
            cleared_fields=cleared_fields,
            approval_origin=approval.origin if approval is not None else None,
            needs_date_reapproval=needs_date_reapproval,
            researched_artist=researched_artist if respelled else None,
            recording_check_pending=inventory.unresolved_reason in RECORDING_CHECK_REASONS,
        )

    def _same_filename_artist(self, filename_artist: str, proposed_artist: str) -> bool:
        repository = IdentificationWorkRepository(self._session)
        for name in (filename_artist, proposed_artist):
            if name not in self._filename_artist_ids:
                self._filename_artist_ids[name] = repository.provider_artist_id_for_name(
                    provider="musicbrainz", alias=name
                )
        artist_id = self._filename_artist_ids[filename_artist]
        return artist_id is not None and artist_id == self._filename_artist_ids[proposed_artist]

    def _field_policies_active(self) -> bool:
        """0.8.37 (part RP): some managed field has a policy other than Propose changes."""

        cached = getattr(self, "_policies_active", None)
        if cached is None:
            from beatneat.domain.field_policies import FieldPolicies

            cached = FieldPolicies.from_settings(self._settings).active
            self._policies_active = cached
        return bool(cached)

    def _field_policy_decision(
        self,
        inventory: InventoryRecordModel | QueueInventoryValues,
        candidate: Any,
        proposed: dict[str, str | None],
    ) -> Any:
        """0.8.37 (part RP): the field write policies applied to one proposal of ``inventory``
        (``application/field_policies``)."""

        from beatneat.application.field_policies import decision_for, inventory_values

        return decision_for(self._settings, inventory_values(inventory), proposed, candidate)

    def _with_display_spelling(
        self, inventory: InventoryRecordModel, values: ReviewDecisionValues
    ) -> ReviewDecisionValues:
        """Store the policy's exact write values in immutable Review authority."""
        setting = self._settings.write_display_only_spelling
        if setting != "never":
            return values
        return replace(
            values,
            title=keep_file_display_spelling(inventory.title, values.title, setting)
            or values.title,
            artist=keep_file_display_spelling(inventory.artist, values.artist, setting)
            or values.artist,
            album=keep_file_display_spelling(inventory.album, values.album, setting),
        )

    def _with_field_policies(
        self,
        inventory: InventoryRecordModel,
        candidate: Any,
        values: ReviewDecisionValues,
    ) -> ReviewDecisionValues:
        """0.8.37 (part RP): an approval's values with the fields the field write policies keep
        set back to the file's values. An album change whose date the policies keep is refused
        (``FieldPolicyHold``): the track waits for Review, never a half-written album."""

        if not self._field_policies_active():
            return values
        decision = self._field_policy_decision(
            inventory,
            candidate,
            {
                "title": values.title,
                "artist": values.artist,
                "album": values.album,
                "date": values.date,
                "genre": values.genre,
                "composer": values.composer,
                "producer": values.producer,
                "publisher": values.publisher,
            },
        )
        if decision.hold is not None:
            raise FieldPolicyHold(decision.hold, path=inventory.path)
        from beatneat.domain.field_policies import FieldPolicies

        policies = FieldPolicies.from_settings(self._settings)
        keep_text = values.keep_current_text_fields
        if policies.covers(reviewer=candidate.provider == MANUAL_VALUES_PROVIDER):
            keep_text |= frozenset(
                field
                for field in ("title", "artist", "album")
                if policies.policy(field) == "never_change" or field in decision.kept_fields
            )
        changes: dict[str, Any] = {"keep_current_text_fields": keep_text}
        for item in decision.kept:
            current = getattr(inventory, item.name, None)
            if item.name in {"title", "artist"} and not current:
                continue  # a title and an artist are required; an empty one is filled
            changes[item.name] = current
        return replace(values, **changes)

    def get_candidate_album(self, candidate_id: str) -> str | None:
        """The researched album of one candidate (an approval may have kept the current one)."""

        candidate = self._session.get(IdentificationCandidateModel, candidate_id)
        return None if candidate is None else candidate.album

    def get_candidate_release_context(self, candidate_id: str) -> CandidateReleaseContext | None:
        """The researched album, album artist and release positions of one candidate."""

        candidate = self._session.get(IdentificationCandidateModel, candidate_id)
        if candidate is None:
            return None
        return _candidate_release_context(candidate)

    def preview_artist_spelling(self, path: Path, candidate_id: str) -> str | None:
        """0.9.10: the artist an approval of this waiting candidate records; None: as shown."""
        found = self._pending_card(path, candidate_id)
        if found is None or carries_exact_values(found[1].provider):
            return None
        inventory, candidate, rules = found
        artist = with_file_spelling(
            inventory.artist, self._proposed_artist(candidate.artist), credit=True
        )
        return rules.approval_artist(inventory, candidate, artist)

    def preview_album_artist_keeps(self, path: Path, candidate_id: str) -> dict[str, str | None]:
        """Read the pending card's possible Album artist values without recording a decision."""
        found = self._pending_card(path, candidate_id)
        if found is None:
            return {}
        inventory, candidate, rules = found
        return rules.preview_album_artist_keeps(
            inventory, self._candidate_record(candidate), _candidate_release_context(candidate)
        )

    def _pending_card(
        self, path: Path, candidate_id: str
    ) -> tuple[InventoryRecordModel, IdentificationCandidateModel, ReviewAlbumArtistRules] | None:
        try:
            inventory = self._required_inventory(path)
        except ValueError:
            return None
        candidate = self._session.get(IdentificationCandidateModel, candidate_id)
        if (
            candidate is None
            or candidate.inventory_record_id != inventory.id
            or candidate.identification_run_id != inventory.current_identification_run_id
            or candidate.status == "applied"
        ):
            return None
        return (
            inventory,
            candidate,
            ReviewAlbumArtistRules(
                sessionmaker(bind=self._session.get_bind()),
                lambda: self._settings,
                source_session=self._session,
                indexed_spellings=True,
            ),
        )

    def get_dossier(self, candidate_id: str) -> ReviewDossier | None:
        """Return a candidate and its ordered, sourced evidence trail."""
        candidate = self._session.get(IdentificationCandidateModel, candidate_id)
        if candidate is None:
            return None
        evidence_models = self._session.scalars(
            select(CandidateEvidenceModel)
            .where(CandidateEvidenceModel.candidate_id == candidate_id)
            .order_by(CandidateEvidenceModel.id)
        ).all()
        evidence = tuple(
            EvidenceItem(
                source=model.source,
                kind=model.kind,
                supports=model.supports,
                weight=model.weight,
                summary=model.summary,
                source_url=model.source_url,
                retrieved_at=_as_utc(model.retrieved_at),
            )
            for model in evidence_models
        )
        dates = release_date_evidence_values((item.kind, item.summary) for item in evidence)
        return ReviewDossier(candidate=self._candidate_record(candidate, dates), evidence=evidence)

    def why_documents(
        self,
        candidate_ids: Sequence[str],
        *,
        confidence_threshold: int = 95,
        calibrated_meters: bool = False,
    ) -> dict[str, WhyDocument]:
        """The structured why of each candidate (0.8.25, part W): rendered from the record the
        engine stored beside its sentence (origin "recorded": the file as it was then), or, for a
        candidate proposed before it (or a record that no longer reads), from its sentence
        (origin "mapped": the file as it is now). Both read the candidate's stored evidence."""

        wanted = list(dict.fromkeys(candidate_ids))
        result: dict[str, WhyDocument] = {}
        for start in range(0, len(wanted), 400):
            chunk = wanted[start : start + 400]
            rows = self._session.execute(
                select(IdentificationCandidateModel, InventoryRecordModel)
                .join(
                    InventoryRecordModel,
                    InventoryRecordModel.id == IdentificationCandidateModel.inventory_record_id,
                )
                .where(IdentificationCandidateModel.id.in_(chunk))
            ).all()
            evidence: dict[str, list[WhyEvidence]] = {}
            for model in self._session.scalars(
                select(CandidateEvidenceModel)
                .where(CandidateEvidenceModel.candidate_id.in_(chunk))
                .order_by(CandidateEvidenceModel.id)
            ):
                evidence.setdefault(model.candidate_id, []).append(
                    WhyEvidence(model.source, model.kind, model.supports, model.summary)
                )
            for candidate, inventory in rows:
                shown_evidence = tuple(
                    replace(item, summary=plain_summary(item.summary) or item.summary)
                    for item in evidence.get(candidate.id, ())
                )
                values = _why_candidate(candidate, shown_evidence)
                document = (
                    None if not candidate.why_json else why_from_record(candidate.why_json, values)
                )
                document = document or build_why(values, _why_context(inventory), origin="mapped")
                # 0.8.37 part AC2: the evidence confidence in plain words (worked out from the
                # stored evidence and the file's tags now for a candidate stored before it).
                confidence = _why_confidence(
                    candidate, inventory, evidence.get(candidate.id, ()), confidence_threshold
                )
                if confidence is not None:
                    details = confidence.explanation_details()
                    document = replace(
                        document,
                        confidence=tuple(line.text for line in details),
                        confidence_details=details,
                    )
                    if calibrated_meters:
                        document = _with_calibrated_meters(document, confidence)
                result[candidate.id] = document
        return result

    def why_document(
        self, candidate_id: str, *, confidence_threshold: int = 95, calibrated_meters: bool = False
    ) -> WhyDocument | None:
        """One candidate's structured why (``why_documents``), or None when it is unknown."""

        return self.why_documents(
            [candidate_id],
            confidence_threshold=confidence_threshold,
            calibrated_meters=calibrated_meters,
        ).get(candidate_id)

    def count_decision_history(self) -> int:
        """Count immutable Review decisions without materializing history."""

        return int(self._session.scalar(select(func.count()).select_from(ReviewDecisionModel)) or 0)

    def decision_history_snapshot(self) -> ReviewHistorySnapshot:
        """Capture a stable sequence ceiling without materializing decision rows."""

        total, max_sequence = self._session.execute(
            select(func.count(), func.max(ReviewDecisionModel.sequence))
        ).one()
        return ReviewHistorySnapshot(total=int(total or 0), max_sequence=int(max_sequence or 0))

    def list_current_candidates(self, path: Path, *, limit: int) -> list[CandidateRecord]:
        """Return bounded proposals with legacy runs projected through current album policy."""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 256:
            raise ValueError("Current-candidate limit must be between 1 and 256.")
        inventory = self._required_inventory(path)
        run_scope = (
            IdentificationCandidateModel.identification_run_id.is_(None)
            if inventory.current_identification_run_id is None
            else IdentificationCandidateModel.identification_run_id
            == inventory.current_identification_run_id
        )
        score = IdentificationCandidateModel.confidence_score + case(
            (IdentificationCandidateModel.release_confidence_score >= 0.48, 0.14),
            (IdentificationCandidateModel.release_confidence_score >= 0.44, 0.10),
            else_=0.0,
        )
        if inventory.review_state == ReviewState.REQUIRED.value:
            status_scope = IdentificationCandidateModel.status == "proposed"
            candidate_scope = and_(status_scope, run_scope)
            order = (
                (IdentificationCandidateModel.rank, IdentificationCandidateModel.id)
                if inventory.current_identification_run_id is None
                else (
                    score.desc(),
                    IdentificationCandidateModel.rank,
                    IdentificationCandidateModel.id,
                )
            )
        elif inventory.review_state == ReviewState.APPROVED.value:
            status_scope = IdentificationCandidateModel.status == "selected"
            candidate_scope = and_(status_scope, run_scope)
            order = (IdentificationCandidateModel.rank, IdentificationCandidateModel.id)
        else:
            has_current_candidate = self._session.scalar(
                select(IdentificationCandidateModel.id)
                .where(
                    IdentificationCandidateModel.inventory_record_id == inventory.id,
                    IdentificationCandidateModel.status.in_(("proposed", "selected")),
                    run_scope,
                )
                .limit(1)
            )
            if has_current_candidate is not None:
                candidate_scope = and_(
                    IdentificationCandidateModel.status.in_(("proposed", "selected")),
                    run_scope,
                )
                order = (
                    score.desc(),
                    IdentificationCandidateModel.rank,
                    IdentificationCandidateModel.id,
                )
            else:
                applied_id = self._session.scalar(
                    select(IdentificationCandidateModel.id)
                    .join(InventoryRecordModel, current_candidate())
                    .where(
                        InventoryRecordModel.id == inventory.id,
                        IdentificationCandidateModel.id == latest_applied_id(),
                        InventoryRecordModel.status != "unavailable",
                    )
                )
                candidate_scope = IdentificationCandidateModel.id == applied_id
                order = (
                    score.desc(),
                    IdentificationCandidateModel.rank,
                    IdentificationCandidateModel.id,
                )
        models = self._session.scalars(
            select(IdentificationCandidateModel)
            .where(
                IdentificationCandidateModel.inventory_record_id == inventory.id,
                candidate_scope,
            )
            .order_by(*order)
            .limit(limit)
        ).all()
        date_evidence = self._candidate_date_evidence([model.id for model in models])
        return [self._candidate_record(model, date_evidence.get(model.id, ())) for model in models]

    def leading_candidates(self, inventory_ids: Sequence[int]) -> dict[int, LeadingCandidate]:
        """The first current proposal of many files in one read: for each file the one that
        :meth:`list_current_candidates` lists first (a file without one is left out)."""

        candidate, record = IdentificationCandidateModel, InventoryRecordModel
        wanted = func.json_each(json.dumps(sorted(set(inventory_ids)))).table_valued("value")
        rows = self._session.execute(
            select(
                candidate.inventory_record_id,
                candidate.id,
                candidate.title,
                candidate.artist,
                candidate.album,
                candidate.confidence_score,
                candidate.release_confidence_score,
                candidate.provider,
                candidate.status,
                candidate.rank,
                record.review_state,
                record.current_identification_run_id,
            )
            .join(record, record.id == candidate.inventory_record_id)
            .where(
                candidate.inventory_record_id.in_(select(wanted.c.value)),
                or_(
                    and_(
                        candidate.status == "applied",
                        current_candidate(),
                        candidate.id == latest_applied_id(),
                        record.status != "unavailable",
                    ),
                    and_(
                        candidate.status.in_(("proposed", "selected")),
                        candidate.identification_run_id.is_not_distinct_from(
                            record.current_identification_run_id
                        ),
                    ),
                ),
            )
        ).all()
        by_file: dict[int, list[Any]] = {}
        for row in rows:
            by_file.setdefault(int(row.inventory_record_id), []).append(row)
        found: dict[int, LeadingCandidate] = {}
        for inventory_id, candidates in by_file.items():
            first = _leading_row(candidates)
            if first is None:
                continue
            found[inventory_id] = LeadingCandidate(
                title=first.title,
                artist=first.artist
                if carries_exact_values(first.provider)
                else self._proposed_artist(first.artist),
                album=first.album,
                confidence_score=first.confidence_score,
                provider=first.provider,
                status=first.status,
            )
        return found

    def previous_research_lead(self, path: Path, *, run_id: str) -> CandidateRecord | None:
        """The last completed proposal made for this exact file snapshot."""
        inventory = self._required_inventory(path)
        prior_run = (
            select(IdentificationRunModel.id)
            .where(
                IdentificationRunModel.inventory_record_id == inventory.id,
                IdentificationRunModel.id != run_id,
                IdentificationRunModel.status == "completed",
                IdentificationRunModel.fingerprint_id == inventory.current_fingerprint_id,
                IdentificationRunModel.source_size_bytes == inventory.size_bytes,
                IdentificationRunModel.source_modified_time_ns == inventory.modified_time_ns,
            )
            .order_by(IdentificationRunModel.completed_at.desc(), IdentificationRunModel.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        candidate = self._session.scalar(
            select(IdentificationCandidateModel)
            .where(
                IdentificationCandidateModel.inventory_record_id == inventory.id,
                IdentificationCandidateModel.identification_run_id == prior_run,
            )
            .order_by(IdentificationCandidateModel.rank, IdentificationCandidateModel.id)
            .limit(1)
        )
        return None if candidate is None else self._candidate_record(candidate)

    def list_exact_source_snapshot_candidates(
        self, path: Path, *, limit: int
    ) -> list[CandidateRecord]:
        """Return completed candidates proven against the exact current audio snapshot.

        Deep Research starts a new immutable run. That must not hide stronger AcoustID and
        MusicBrainz evidence captured by an earlier completed run for the same fingerprint,
        byte size, and modified-time identity.
        """

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 256:
            raise ValueError("Exact-snapshot candidate limit must be between 1 and 256.")
        inventory = self._required_inventory(path)
        if inventory.current_fingerprint_id is None:
            return []
        score = func.coalesce(
            IdentificationCandidateModel.recording_confidence_score,
            IdentificationCandidateModel.confidence_score,
        )
        models = self._session.scalars(
            select(IdentificationCandidateModel)
            .join(
                IdentificationRunModel,
                IdentificationRunModel.id == IdentificationCandidateModel.identification_run_id,
            )
            .where(
                IdentificationCandidateModel.inventory_record_id == inventory.id,
                IdentificationRunModel.inventory_record_id == inventory.id,
                IdentificationRunModel.status == "completed",
                IdentificationRunModel.fingerprint_id == inventory.current_fingerprint_id,
                IdentificationRunModel.source_size_bytes == inventory.size_bytes,
                IdentificationRunModel.source_modified_time_ns == inventory.modified_time_ns,
            )
            .order_by(
                score.desc(),
                IdentificationCandidateModel.release_confidence_score.desc(),
                IdentificationCandidateModel.original_release_date,
                IdentificationCandidateModel.release_date,
                IdentificationCandidateModel.retrieved_at.desc(),
                IdentificationCandidateModel.id,
            )
            .limit(limit)
        ).all()
        return [self._candidate_record(model) for model in models]

    def list_fingerprint_cohort_candidates(
        self, path: Path, *, limit: int
    ) -> list[CandidateRecord]:
        """Return reusable candidates from other files with the same audio fingerprint."""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 256:
            raise ValueError("Fingerprint-cohort candidate limit must be between 1 and 256.")
        inventory = self._required_inventory(path)
        if inventory.current_fingerprint_id is None:
            return []
        score = func.coalesce(
            IdentificationCandidateModel.recording_confidence_score,
            IdentificationCandidateModel.confidence_score,
        )
        models = self._session.scalars(
            select(IdentificationCandidateModel)
            .join(
                IdentificationRunModel,
                IdentificationRunModel.id == IdentificationCandidateModel.identification_run_id,
            )
            .where(
                IdentificationCandidateModel.inventory_record_id != inventory.id,
                IdentificationCandidateModel.status.in_(("proposed", "selected", "applied")),
                IdentificationRunModel.status == "completed",
                IdentificationRunModel.fingerprint_id == inventory.current_fingerprint_id,
            )
            .order_by(
                score.desc(),
                IdentificationCandidateModel.release_confidence_score.desc(),
                IdentificationCandidateModel.original_release_date,
                IdentificationCandidateModel.release_date,
                IdentificationCandidateModel.retrieved_at.desc(),
                IdentificationCandidateModel.id,
            )
            .limit(limit)
        ).all()
        return [self._candidate_record(model) for model in models]

    def list_current_genres(
        self,
        *,
        artist: str,
        album: str | None = None,
        limit: int = 256,
    ) -> tuple[str, ...]:
        """Return bounded top-candidate genre evidence for an artist or exact album.

        Only rank-one candidates from each inventory row's current identification run qualify.
        This makes the result useful as contextual consistency evidence without treating legacy
        tags or superseded research as catalog truth.
        """

        clean_artist = " ".join(artist.split())
        clean_album = None if album is None else " ".join(album.split())
        if not clean_artist:
            raise ValueError("Genre context requires a non-blank artist.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("Genre context limit must be between 1 and 1000.")
        conditions = [
            IdentificationCandidateModel.identification_run_id
            == InventoryRecordModel.current_identification_run_id,
            IdentificationCandidateModel.rank == 1,
            IdentificationCandidateModel.status.in_(("proposed", "selected")),
            IdentificationCandidateModel.genre.is_not(None),
            text_key(func.trim(IdentificationCandidateModel.artist)) == folded_text(clean_artist),
        ]
        if clean_album:
            conditions.append(
                text_key(func.trim(IdentificationCandidateModel.album)) == folded_text(clean_album)
            )
        values = self._session.scalars(
            select(IdentificationCandidateModel.genre)
            .join(
                InventoryRecordModel,
                InventoryRecordModel.id == IdentificationCandidateModel.inventory_record_id,
            )
            .where(*conditions)
            .order_by(IdentificationCandidateModel.retrieved_at.desc())
            .limit(limit)
        ).all()
        # 0.8.21, ruling (dm): a junk genre (a carried "BadMusic") is never
        # consensus evidence; deep research title-cased it to "Badmusic" for three files.
        return tuple(
            value
            for value in values
            if value is not None and value.strip() and not self._genres.is_junk(value)
        )

    def decision_clears(self, decision_id: str) -> tuple[str, ...]:
        """0.7.96 part B: the fields a decision clears (empty: none)."""

        return decision_clears(self._session, decision_id)

    def get_approved_decision(self, path: Path, candidate_id: str) -> ReviewDecisionRecord | None:
        """Return the newest durable approval for the current selected candidate."""

        inventory = self._required_inventory(path)
        if inventory.review_state != ReviewState.APPROVED.value:
            return None
        selected = self._session.get(IdentificationCandidateModel, candidate_id)
        if (
            selected is None
            or selected.inventory_record_id != inventory.id
            or selected.status != "selected"
        ):
            return None
        model = self._session.scalar(
            select(ReviewDecisionModel)
            .where(
                ReviewDecisionModel.inventory_record_id == inventory.id,
                ReviewDecisionModel.candidate_id == candidate_id,
                ReviewDecisionModel.decision == "approved",
                # The Inbox notes its own write of the same proposal. That is no approval.
                ReviewDecisionModel.provider != INBOX_WRITE_PROVIDER,
            )
            .order_by(ReviewDecisionModel.sequence.desc())
            .limit(1)
        )
        if model is None:
            return None
        decision = _review_decision_record(model)
        if decision.origin == "full_auto":
            edits = own_edits(self._session, [inventory]).get(inventory.id, ())
            return _protect_automatic_fields(decision, inventory, edits)
        return decision

    def get_approved_decisions(
        self, targets: Sequence[ReviewDecisionTarget]
    ) -> dict[str, ReviewDecisionRecord]:
        """Return the current durable approvals for the exact paths and candidates."""

        if not targets:
            return {}
        wanted = {(normalize_path(target.path), target.candidate_id) for target in targets}
        inventory = InventoryRecordModel
        candidate = IdentificationCandidateModel
        decision = ReviewDecisionModel
        newest = (
            select(decision.sequence)
            .where(
                decision.inventory_record_id == inventory.id,
                decision.candidate_id == candidate.id,
                decision.decision == "approved",
                decision.provider != INBOX_WRITE_PROVIDER,
            )
            .order_by(decision.sequence.desc())
            .limit(1)
            .correlate(inventory, candidate)
            .scalar_subquery()
        )
        rows = self._session.execute(
            select(inventory, decision)
            .select_from(candidate)
            .join(inventory, inventory.id == candidate.inventory_record_id)
            .join(decision, decision.sequence == newest)
            .where(
                candidate.id.in_([target.candidate_id for target in targets]),
                candidate.status == "selected",
                inventory.review_state == ReviewState.APPROVED.value,
            )
        )
        approvals = [
            (song, row) for song, row in rows if (song.normalized_path, row.candidate_id) in wanted
        ]
        edited = own_edits(
            self._session, [song for song, row in approvals if row.origin == "full_auto"]
        )
        return {
            row.candidate_id: _protect_automatic_fields(
                _review_decision_record(row), song, edited.get(song.id, ())
            )
            for song, row in approvals
        }

    def paths_with_applied_marker(self, paths: tuple[Path, ...], marker: str) -> set[str]:
        """Normalized paths whose applied candidate's research summary carries ``marker``."""

        found: set[str] = set()
        normalized = [normalize_path(path) for path in paths]
        for start in range(0, len(normalized), 500):
            chunk = normalized[start : start + 500]
            found.update(
                self._session.scalars(
                    select(InventoryRecordModel.normalized_path)
                    .join(
                        IdentificationCandidateModel,
                        IdentificationCandidateModel.inventory_record_id == InventoryRecordModel.id,
                    )
                    .where(
                        InventoryRecordModel.normalized_path.in_(chunk),
                        IdentificationCandidateModel.status == "applied",
                        IdentificationCandidateModel.query_summary.contains(marker),
                    )
                )
            )
        return found

    def get_latest_decision(self, path: Path) -> ReviewDecisionRecord | None:
        """Return the newest immutable decision for an inventory path, across research runs.

        0.7.46: the ``artist-names`` decision that authorized an artist-name unification write
        is not a Review decision of the file and is skipped.
        """

        inventory = self._required_inventory(path)
        model = self._session.scalar(
            select(ReviewDecisionModel)
            .where(
                ReviewDecisionModel.inventory_record_id == inventory.id,
                ReviewDecisionModel.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
            )
            .order_by(ReviewDecisionModel.sequence.desc())
            .limit(1)
        )
        if model is None:
            return None
        return self._with_manual_value_notes([_review_decision_record(model)])[0]

    def mark_candidate_applied(
        self,
        target: ReviewDecisionTarget,
        *,
        decision_id: str,
        status: Literal["applied", "proposed"] = "applied",
    ) -> None:
        """Consume one durable approval only after its file transaction reconciles.

        ``status`` (0.8.x, unreleased; part C): ``proposed`` for a ``kept-release`` decision,
        whose candidate's album the write did not write."""

        inventory = self._required_inventory(target.path)
        selected = self._session.get(IdentificationCandidateModel, target.candidate_id)
        decision = self._session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)
        )
        if (
            inventory.review_state != ReviewState.APPROVED.value
            or selected is None
            or selected.inventory_record_id != inventory.id
            or selected.status != "selected"
            or decision is None
            or decision.inventory_record_id != inventory.id
            or decision.candidate_id != selected.id
            or decision.decision != "approved"
        ):
            raise ValueError("Apply does not match a current durable approved Review decision.")
        if status == "applied" and inventory.outside_change_observed_at_ns is not None:
            # Approval superseded alternatives in this run only. Retire earlier runs'
            # stale Applies too, or undoing this write would show them again.
            candidate = IdentificationCandidateModel
            self._session.execute(
                update(candidate)
                .where(candidate.inventory_record_id == inventory.id, candidate.status == "applied")
                .values(status="rejected")
            )
            inventory.outside_change_observed_at_ns = None
        selected.status = status
        if status == "applied":
            inventory.outside_change_observed_at_ns = None
        self._session.flush()

    def approval_replaced(self, decision_id: str) -> bool:
        """Whether the same proposal was approved again since, with other values.

        A write that used the first approval says nothing about the second one."""

        decision = ReviewDecisionModel
        used = self._session.scalar(select(decision).where(decision.id == decision_id))
        if used is None:
            return False
        newest = self._session.scalar(
            select(decision)
            .where(
                decision.inventory_record_id == used.inventory_record_id,
                decision.candidate_id == used.candidate_id,
                decision.decision == "approved",
                or_(decision.provider != INBOX_WRITE_PROVIDER, decision.id == used.id),
            )
            .order_by(decision.sequence.desc())
            .limit(1)
        )
        return (
            newest is not None
            and newest.id != used.id
            and self._approved_values(newest) != self._approved_values(used)
        )

    def _approved_values(self, model: ReviewDecisionModel) -> tuple[object, ...]:
        """What an approval asks to write, without when, where and by whom it was given."""

        values = replace(
            _review_decision_record(model),
            id="",
            batch_id="",
            path=Path(),
            decided_at=datetime.min,
            confidence_score=0.0,
            origin="manual",
        )
        return values, model.proposed_lyrics, self.decision_clears(model.id)

    def inbox_proposal(
        self, path: Path, candidate_id: str
    ) -> tuple[
        InventoryRecordModel, list[IdentificationCandidateModel], IdentificationCandidateModel
    ]:
        """Check the exact proposal again at authorization and after the verified write.

        Either nobody decided yet, or the person approved this very proposal and it still waits
        to be written.
        """
        inventory = self._required_inventory(path)
        candidates = self._current_candidates(inventory)
        chosen = next((row for row in candidates if row.id == candidate_id), None)
        selected = [row.id for row in candidates if row.status == "selected"]
        if chosen is None or (inventory.review_state, chosen.status, selected) not in (
            (ReviewState.REQUIRED.value, "proposed", []),
            (ReviewState.APPROVED.value, "selected", [candidate_id]),
        ):
            raise ValueError("Identification proposal is no longer actionable")
        return inventory, candidates, chosen

    def mark_decision_applied(self, path: Path, *, decision_id: str) -> bool:
        """Consume an approval using only its immutable durable decision identity.

        Returns whether a research candidate (or the reviewer's own values) was consumed: the
        Apply wrote an identification (0.8.13, part X: the projection keeps it ``identified``).
        """

        decision = self._session.scalar(
            select(ReviewDecisionModel).where(ReviewDecisionModel.id == decision_id)
        )
        if decision is None or decision.candidate_id is None:
            raise ValueError("Apply decision does not identify an approved candidate.")
        if decision.provider == INBOX_WRITE_PROVIDER:
            if decision.origin != "full_auto" or decision.candidate_id.startswith("inbox:"):
                return False
            inventory, candidates, chosen = self.inbox_proposal(path, decision.candidate_id)
            if decision.inventory_record_id != inventory.id or decision.decision != "approved":
                raise ValueError("Identification proposal is no longer actionable")
            # Select and consume together. A failed staging write cannot leave an approval.
            inventory.review_state = ReviewState.APPROVED.value
            for candidate in candidates:
                if candidate.status == "proposed":
                    candidate.status = "selected" if candidate == chosen else "rejected"
            self.mark_candidate_applied(
                ReviewDecisionTarget(path, chosen.id), decision_id=decision_id
            )
            return True
        if decision.provider in TRANSACTION_ONLY_PROVIDERS and decision.decision == "approved":
            # 0.7.46: an artist-name unification (0.7.50: a release-identity repair) consumes no
            # research candidate; the decision authorizes exactly one file Apply
            # (trg_file_apply_single_live_decision).
            return False
        if decision.provider == KEPT_RELEASE_PROVIDER and decision.decision == "approved":
            # 0.8.x (unreleased; part C): the write kept the file's album; the candidate's
            # album was never written, so the candidate is not consumed: it stays a proposal on
            # record (review.approval_divergence.audit, kept_release_follow_up). The write is
            # still an identification (its title and artist came from research).
            self.mark_candidate_applied(
                ReviewDecisionTarget(path=path, candidate_id=decision.candidate_id),
                decision_id=decision_id,
                status="proposed",
            )
            return True
        self.mark_candidate_applied(
            ReviewDecisionTarget(path=path, candidate_id=decision.candidate_id),
            decision_id=decision_id,
        )
        return True

    def changed_since_approval(self, decisions: Sequence[ReviewDecisionRecord]) -> frozenset[str]:
        """Mark a journal page only when a scan saw a later change to the file.

        New research can also retire a candidate. That alone says nothing about the bytes.
        """
        approved = {row.inventory_record_id for row in decisions if row.decision == "approved"}
        if not approved:
            return frozenset()
        song = InventoryRecordModel
        changes = dict(
            self._session.execute(
                select(song.id, song.outside_change_observed_at_ns).where(
                    song.id.in_(approved), song.outside_change_observed_at_ns.is_not(None)
                )
            )
            .tuples()
            .all()
        )
        return frozenset(
            row.id
            for row in decisions
            if row.decision == "approved"
            and (observed := changes.get(row.inventory_record_id)) is not None
            and observed > row.decided_at.timestamp() * 1_000_000_000
        )

    def list_decision_history(
        self,
        *,
        limit: int,
        offset: int,
        snapshot_max_sequence: int | None = None,
        sort_column: int = 1,
        descending: bool = True,
    ) -> list[ReviewDecisionRecord]:
        """Return a bounded, globally sorted page of immutable decision snapshots."""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("Review history limit must be between 1 and 500.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("Review history offset must be a non-negative integer.")
        if snapshot_max_sequence is not None and (
            isinstance(snapshot_max_sequence, bool)
            or not isinstance(snapshot_max_sequence, int)
            or snapshot_max_sequence < 0
        ):
            raise ValueError("Review history snapshot sequence must be a non-negative integer.")
        proposed_metadata = (
            ReviewDecisionModel.proposed_title
            + ReviewDecisionModel.proposed_artist
            + func.coalesce(ReviewDecisionModel.proposed_album, "")
            + func.coalesce(ReviewDecisionModel.proposed_date, "")
        )
        sort_expressions = (
            ReviewDecisionModel.decision,
            ReviewDecisionModel.decided_at,
            ReviewDecisionModel.path,
            proposed_metadata,
            ReviewDecisionModel.provider,
            ReviewDecisionModel.confidence_score,
            ReviewDecisionModel.batch_id,
        )
        if isinstance(sort_column, bool) or not 0 <= sort_column < len(sort_expressions):
            raise ValueError("Review history sort column is invalid.")
        primary = sort_expressions[sort_column]
        ordered = primary.desc() if descending else primary.asc()
        query = select(ReviewDecisionModel)
        if snapshot_max_sequence is not None:
            query = query.where(ReviewDecisionModel.sequence <= snapshot_max_sequence)
        models = self._session.scalars(
            query.order_by(ordered, ReviewDecisionModel.id).limit(limit).offset(offset)
        ).all()
        return self._with_manual_value_notes([_review_decision_record(model) for model in models])

    def _with_manual_value_notes(
        self, records: list[ReviewDecisionRecord]
    ) -> list[ReviewDecisionRecord]:
        """Project the reviewer's evidence note into manual value approvals (0.7.17).

        The immutable decision row cannot carry a reason for an approval, so the note is stored
        as the manual candidate's evidence and joined here for History and automation callers.
        """

        def manual(record: ReviewDecisionRecord) -> bool:
            return record.decision == "approved" and record.provider == MANUAL_VALUES_PROVIDER

        candidate_ids = {record.candidate_id for record in records if manual(record)}
        if not candidate_ids:
            return records
        notes: dict[str, str] = {}
        for candidate_id, summary in self._session.execute(
            select(CandidateEvidenceModel.candidate_id, CandidateEvidenceModel.summary)
            .where(
                CandidateEvidenceModel.candidate_id.in_(candidate_ids),
                CandidateEvidenceModel.kind == MANUAL_VALUES_NOTE_KIND,
            )
            .order_by(CandidateEvidenceModel.id)
        ):
            notes.setdefault(candidate_id, summary)
        return [
            replace(record, reason=notes[record.candidate_id])
            if manual(record) and record.candidate_id in notes
            else record
            for record in records
        ]

    def accept_recording(self, path: Path) -> str | None:
        """Only an individual approval can accept changed sound in this transaction."""
        from beatneat.application.review_recording import accept_pending_recording

        return accept_pending_recording(self._session, self._settings, path)

    def approve_candidate(self, path: Path, candidate_id: str) -> None:
        """Record user confirmation without changing any current ID3 field."""
        self.approve_candidates((ReviewDecisionTarget(path=path, candidate_id=candidate_id),))

    @staticmethod
    def _keep_edits(
        song: InventoryRecordModel,
        values: ReviewDecisionValues,
        edits: OwnEdits,
        *,
        automatic: bool = False,
        released: frozenset[str] = frozenset(),
    ) -> ReviewDecisionValues:
        fields = frozenset(dict(edits)) - released
        if not fields:
            return values
        release = fields & RELEASE_KEEP_FIELDS
        kept = fields - release
        changes = {name: getattr(song, name) for name in kept}
        if any(not changes[name] for name in kept & {"title", "artist"}):
            raise FieldPolicyHold(
                "Approved Review values require a title and artist.", path=song.path
            )
        return replace(
            values,
            keep_current_text_fields=values.keep_current_text_fields | kept,
            keep_current_release_fields=values.keep_current_release_fields
            | (frozenset() if automatic else release),
            date_choice=None if "date" in kept else values.date_choice,
            **changes,
        )

    def preview_approval(
        self, path: Path, candidate_id: str, values: ReviewDecisionValues
    ) -> ReviewDecisionRecord:
        """Build the decision the approval would record without adding it to the session."""

        [(inventory, _candidates, selected)] = self._prepare_decisions(
            (ReviewDecisionTarget(path, candidate_id),)
        )
        values = self._keep_edits(
            inventory, values, own_edits(self._session, [inventory]).get(inventory.id, ())
        )
        return _review_decision_record(
            _new_review_decision(
                genres=self._genres,
                batch_id="",
                inventory=inventory,
                selected=selected,
                decision="approved",
                reason=None,
                decided_at=datetime.now(UTC),
                origin="manual",
                values=self._with_display_spelling(
                    inventory, self._with_field_policies(inventory, selected, values)
                ),
                plain_punctuation=self._plain_punctuation,
            )
        )

    def approve_candidates(
        self,
        targets: tuple[ReviewDecisionTarget, ...],
        *,
        values_by_candidate: dict[str, ReviewDecisionValues] | None = None,
        origin: Literal["manual", "full_auto"] = "manual",
        reviewer_decision_id: str | None = None,
        kept_release_candidates: frozenset[str] = frozenset(),
        shown_artists: Mapping[str, str] | None = None,
        left_out: list[tuple[Path, str]] | None = None,
        released: frozenset[str] = frozenset(),
    ) -> int:
        """Atomically record a bounded set of approvals after complete preflight.

        0.9.10: an approval without values records the artist as Review shows it. With
        ``shown_artists`` (candidate id -> the artist the person saw), a track whose artist
        would now be written otherwise is not approved: ``left_out`` gets its path and why.

        0.7.70: an automatic approval of a candidate whose release a reviewer decision rejected
        is refused; a manual one retires the reviewer decisions it overrides
        (``ReviewerDecisionRepository.supersede_for_review_decision``), unless it materializes
        ``reviewer_decision_id``.

        0.8.x (unreleased; part C): an automatic approval of a candidate named in
        ``kept_release_candidates`` keeps the file's own album instead of the candidate's; its
        decision is recorded as provider ``kept-release`` (``KEPT_RELEASE_PROVIDER``).
        """

        prepared = self._prepare_decisions(targets)
        if released and (len(targets) != 1 or origin != "manual" or not values_by_candidate):
            raise ValueError("Release-field Keep choices need a manual Review approval.")
        edited = own_edits(self._session, [song for song, _, _ in prepared])
        now = self._artists_shown_now(
            [
                (inventory, selected)
                for inventory, _candidates, selected in prepared
                if selected.id not in (values_by_candidate or {})
            ],
            shown_artists or {},
        )
        kept = []
        for row in prepared:
            inventory, _candidates, selected = row
            seen, artist = (shown_artists or {}).get(selected.id), now.get(selected.id, (None,))[0]
            if seen is None or artist is None or seen == artist:
                kept.append(row)
            elif left_out is not None:
                left_out.append((Path(inventory.path), approval_artist_changed(seen, artist)))
        prepared = kept
        for inventory, _candidates, selected in prepared:
            if (origin == "full_auto" or reviewer_decision_id is not None) and (
                notice := review_notice(inventory.unresolved_reason)
            ):
                raise ValueError(notice)
            self._refuse_rejected_release(inventory, selected, origin=origin)
        # 0.8.62: nothing approves a plugin's proposal automatically, and only a plugin whose
        # approval policy allows it is approved with others.
        self._refuse_plugin_approvals(
            [selected for _inventory, _candidates, selected in prepared],
            origin=origin,
            reviewer_decision_id=reviewer_decision_id,
            together=len(prepared) > 1,
        )
        identified_at = datetime.now(UTC)
        batch_id = str(uuid.uuid4())
        decisions = ReviewerDecisionRepository(self._session)
        date_evidence = self._candidate_date_evidence(
            [
                selected.id
                for inventory, _candidates, selected in prepared
                if selected.id not in (values_by_candidate or {})
                and _needs_review_date_evidence(inventory.date, selected, refine=origin == "manual")
            ]
        )
        for inventory, candidates, selected in prepared:
            if origin == "manual":
                decisions.supersede_for_review_decision(
                    inventory.id,
                    kind="approved",
                    candidate=selected,
                    reviewer_decision_id=reviewer_decision_id,
                )
            values = (values_by_candidate or {}).get(selected.id)
            # 0.8.37 (part RP): every approval keeps the fields the field write policies keep.
            approved_values = self._with_field_policies(
                inventory,
                selected,
                self._default_approval_values(
                    inventory,
                    selected,
                    date_evidence.get(selected.id, ()),
                    origin=origin,
                    artist=now.get(selected.id, (None, None))[1],
                )
                if values is None
                else values,
            )
            approved_values = self._keep_edits(
                inventory,
                approved_values,
                edited.get(inventory.id, ()),
                automatic=origin == "full_auto",
                released=released,
            )
            self._session.add(
                _new_review_decision(
                    genres=self._genres,
                    batch_id=batch_id,
                    inventory=inventory,
                    selected=selected,
                    decision="approved",
                    reason=None,
                    decided_at=identified_at,
                    origin=origin,
                    values=self._with_display_spelling(inventory, approved_values),
                    kept_release=_records_kept_release(origin, selected, kept_release_candidates),
                    plain_punctuation=self._plain_punctuation,
                )
            )
            for candidate in candidates:
                candidate.status = "selected" if candidate.id == selected.id else "rejected"
            inventory.identification_state = IdentificationState.IDENTIFIED.value
            inventory.review_state = ReviewState.APPROVED.value
            inventory.confidence_score = selected.recording_confidence_score
            inventory.recording_confidence_band = confidence_band_for(
                selected.recording_confidence_score
            ).value
            inventory.release_confidence_score = selected.release_confidence_score
            inventory.release_confidence_band = release_confidence_band_for(
                selected.release_confidence_score
            ).value
            # Bulk and automatic approvals carry a pending check into Apply.
            if inventory.unresolved_reason not in RECORDING_CHECK_REASONS:
                inventory.unresolved_reason = None
            inventory.identified_at = identified_at
        self._session.flush()
        return len(prepared)

    def _artists_shown_now(
        self,
        rows: list[tuple[InventoryRecordModel, IdentificationCandidateModel]],
        seen: Mapping[str, str],
    ) -> dict[str, tuple[str, str | None]]:
        """0.9.10: candidate id -> the artist Review shows for these tracks now, and the spelling
        to record when it is not research's own.

        Each artist name is worked out once for all its rows. Where that is the artist the person
        saw (``seen``), nothing changed; only the other rows are read again as Review reads them
        (a field you keep, a spelling that is only for display ...)."""

        rows = [
            (inventory, candidate)
            for inventory, candidate in rows
            if candidate.status != "applied" and not carries_exact_values(candidate.provider)
        ]
        now: dict[str, tuple[str, str | None]] = {}
        known = [row for row in rows if row[1].id in seen]
        if known:
            _evidence, rules = self._rules_for(known, indexed_spellings=True, artists_only=True)
            for inventory, candidate in known:
                researched = (
                    with_file_spelling(
                        inventory.artist, self._proposed_artist(candidate.artist), credit=True
                    )
                    or candidate.artist
                )
                artist = rules.approval_artist(inventory, candidate, researched) or researched
                if artist == seen[candidate.id]:
                    now[candidate.id] = (artist, artist)
        rest = [inventory.id for inventory, candidate in rows if candidate.id not in now]
        for start in range(0, len(rest), 256):
            for item in self.list_queue_for_inventory(tuple(rest[start : start + 256])):
                respelled = item.researched_artist is not None
                now[item.top_candidate_id] = (
                    item.proposed_artist,
                    item.proposed_artist if respelled else None,
                )
        return now

    def renew_approved_candidates(
        self,
        targets: tuple[ReviewDecisionTarget, ...],
        *,
        values_by_candidate: dict[str, ReviewDecisionValues] | None = None,
        origin: Literal["manual", "full_auto"] = "manual",
        reviewer_decision_id: str | None = None,
        reuse_unused: bool = False,
        replace_choices: bool = False,
        explicit_genre_selections: frozenset[str] = frozenset(),
        kept_release_candidates: frozenset[str] = frozenset(),
    ) -> int:
        """Record fresh immutable authority for currently approved candidates.

        0.8.x (unreleased; part C): ``kept_release_candidates`` as for
        :meth:`approve_candidates`; a renewal without new values keeps the previous decision's
        ``kept-release`` record.

        An explicit reapproval sets replace_choices with the submitted Keep marks.
        An explicit genre selection includes choosing none of the proposed genres
        (keep the file's genre). An execution rebuild retains the recorded choices.

        ``reuse_unused`` (0.8.5, the desktop's Apply): an approval that is the track's newest
        decision, was never bound to an execution snapshot and records exactly these values is
        itself the fresh authority, so Approve then Apply records one "Approved" decision, not
        two. Any earlier Apply that used it, any later decision or any changed value still
        records a new one.
        """

        if not isinstance(targets, tuple) or not 1 <= len(targets) <= 500:
            raise ValueError("Review renewal batches require between 1 and 500 targets.")
        normalized_paths = tuple(normalize_path(target.path) for target in targets)
        candidate_ids = tuple(target.candidate_id for target in targets)
        if len(set(normalized_paths)) != len(normalized_paths):
            raise ValueError("Review renewal batches cannot repeat an inventory path.")
        if len(set(candidate_ids)) != len(candidate_ids):
            raise ValueError("Review renewal batches cannot repeat a candidate ID.")
        decided_at = datetime.now(UTC)
        batch_id = str(uuid.uuid4())
        for target in targets:
            inventory = self._required_inventory(target.path)
            if inventory.review_state != ReviewState.APPROVED.value:
                raise ValueError("Review renewal requires a currently approved proposal.")
            candidates = self._current_candidates(inventory)
            selected = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.id == target.candidate_id and candidate.status == "selected"
                ),
                None,
            )
            if selected is None:
                raise ValueError("Approved candidate is no longer current for this file.")
            previous = self._session.scalar(
                select(ReviewDecisionModel)
                .where(
                    ReviewDecisionModel.inventory_record_id == inventory.id,
                    ReviewDecisionModel.candidate_id == selected.id,
                    ReviewDecisionModel.decision == "approved",
                    ReviewDecisionModel.provider != INBOX_WRITE_PROVIDER,
                )
                .order_by(ReviewDecisionModel.sequence.desc())
                .limit(1)
            )
            if previous is None:
                raise ValueError("Approved proposal has no durable decision to renew.")
            self._refuse_rejected_release(inventory, selected, origin=origin)
            self._refuse_plugin_approvals(
                [selected],
                origin=origin,
                reviewer_decision_id=reviewer_decision_id,
                together=False,
            )
            if origin == "manual":
                ReviewerDecisionRepository(self._session).supersede_for_review_decision(
                    inventory.id,
                    kind="approved",
                    candidate=selected,
                    reviewer_decision_id=reviewer_decision_id,
                )
            submitted_values = (values_by_candidate or {}).get(selected.id)
            previous_keeps = _kept_release_values(previous)
            previous_fields, previous_date = _review_choices(previous)
            previous_clears = decision_clears(self._session, previous.id)
            renews_owner_approval = origin == "full_auto" and previous.origin == "manual"
            recorded_origin = "manual" if renews_owner_approval else origin
            values = submitted_values or ReviewDecisionValues(
                title=previous.proposed_title,
                artist=previous.proposed_artist,
                # Approvals created by older builds could omit a managed value
                # when the proposal meant "preserve the current tag". A fresh
                # execution-time approval must materialize that effective value
                # so its immutable decision and Apply manifest are byte-for-byte
                # consistent at the transaction boundary.
                album=previous.proposed_album or inventory.album,
                date=previous.proposed_date or inventory.date,
                genre=self._genres.carried(previous.proposed_genre, inventory.genre),
                composer=previous.proposed_composer,
                producer=previous.proposed_producer,
                publisher=previous.proposed_publisher,
                keep_current_filename=previous.keep_current_filename,
                keep_current_release_fields=release_fields_kept(previous_keeps),
            )
            if renews_owner_approval:
                # Applying fresh automatic policy must not convert the owner's choices into
                # automatic locks or erase the marks and exact date of the approval it renews.
                values = replace(
                    values,
                    keep_current_text_fields=frozenset(),
                    keep_current_release_fields=frozenset(),
                    date_choice=previous_date,
                )
            replaces_choices = replace_choices and not renews_owner_approval
            fresh_automatic = origin == "full_auto" and previous.origin == "full_auto"
            if (
                not (replaces_choices or fresh_automatic)
                and previous_fields is None
                and legacy_approved_date(inventory.date, previous.proposed_date)
                != previous.proposed_date
                and "date" not in previous_clears
            ):
                raise ValueError(LEGACY_YEAR_REAPPROVAL)
            if submitted_values is not None and (replaces_choices or fresh_automatic):
                # Full Auto's new evidence and current policies decide its new values.
                # No new date from an approved row keeps its picked day. Keep on Date
                # explicitly replaces that pick with the date currently in the file.
                if (
                    "date" not in values.keep_current_text_fields
                    and values.date_choice is None
                    and previous_date is not None
                ):
                    values = replace(values, date=previous_date, date_choice=previous_date)
            else:
                fields = previous_fields or frozenset()
                retained = {
                    name: getattr(previous, f"proposed_{name}")
                    for name in fields
                    if name not in values.keep_current_text_fields
                }
                if any(
                    name in {"title", "artist", "album"} and getattr(inventory, name) != value
                    for name, value in retained.items()
                ):
                    raise ValueError("A tag you kept has changed. Review the track again.")
                date_choice = values.date_choice or previous_date
                if date_choice is not None:
                    retained["date"] = date_choice
                values = replace(
                    values,
                    **retained,
                    date_choice=date_choice,
                    keep_current_text_fields=values.keep_current_text_fields | fields,
                    keep_current_filename=values.keep_current_filename
                    or previous.keep_current_filename,
                    keep_current_release_fields=(
                        values.keep_current_release_fields | release_fields_kept(previous_keeps)
                    ),
                )
                current_keeps = _kept_values_for(inventory, values)
                if any(current_keeps.get(key) != value for key, value in previous_keeps.items()):
                    raise ValueError(
                        "The kept album artist or release positions changed. Approve again."
                    )
            kept_release = _records_kept_release(origin, selected, kept_release_candidates) or (
                selected.id not in (values_by_candidate or {})
                and previous.provider == KEPT_RELEASE_PROVIDER
            )
            values = self._with_display_spelling(inventory, values)
            if previous_fields is None and values.date_choice is None:
                values = replace(values, date=legacy_approved_date(inventory.date, values.date))
            if recorded_origin == "full_auto":
                values = self._keep_edits(
                    inventory,
                    values,
                    own_edits(self._session, [inventory]).get(inventory.id, ()),
                    automatic=True,
                )
            # Execution and reapproval can both supply effective values filled from the
            # file or proposal. Only a new, explicit choice supersedes a removal.
            clears = previous_clears
            if clears:
                choices = values.keep_current_text_fields | values.keep_current_release_fields
                if values.date_choice is not None:
                    choices = choices | {"date"}
                if selected.id in explicit_genre_selections:
                    choices = choices | {"genre"}
                if replaces_choices and submitted_values is not None:
                    clears = tuple(name for name in clears if name not in choices)
                for name in clears:
                    if name in choices:
                        raise ValueError(
                            f"The approval cannot both clear and keep or set {name}. "
                            "Review the track again."
                        )
                values = replace(
                    values,
                    date=None if "date" in clears else values.date,
                    genre=None if "genre" in clears else values.genre,
                )
            if (
                reuse_unused
                and previous_clears == clears
                and self._approval_is_unused_and_equal(
                    inventory,
                    previous,
                    values,
                    origin=recorded_origin,
                    kept_release=kept_release,
                    preserve_recorded_values=submitted_values is None,
                )
            ):
                # 0.8.5: the approval the user just made is still fresh authority; a second
                # identical "Approved" row would only repeat it in History.
                continue
            renewed = _new_review_decision(
                genres=self._genres,
                batch_id=batch_id,
                inventory=inventory,
                selected=selected,
                decision="approved",
                reason=None,
                decided_at=decided_at,
                origin=recorded_origin,
                values=values,
                kept_release=kept_release,
                plain_punctuation=self._plain_punctuation,
                preserve_recorded_values=submitted_values is None,
            )
            self._session.add(renewed)
            if clears:
                self._session.flush()
                record_decision_clears(self._session, renewed.id, clears, recorded_at=decided_at)
                if decision_clears(self._session, renewed.id) != clears:
                    raise ValueError(
                        f"Could not record the fields to clear ({', '.join(clears)}). "
                        "Review the track again."
                    )
        self._session.flush()
        return len(targets)

    def _approval_is_unused_and_equal(
        self,
        inventory: InventoryRecordModel,
        previous: ReviewDecisionModel,
        values: ReviewDecisionValues,
        *,
        origin: Literal["manual", "full_auto"],
        kept_release: bool = False,
        preserve_recorded_values: bool = False,
    ) -> bool:
        """Whether ``previous`` can stand as the execution-time authority itself (0.8.5).

        Only when it is the track's newest decision, was made by the same kind of reviewer, no
        execution snapshot was ever bound to it (no earlier Apply, interrupted or not, used it)
        and it records exactly the values a renewal would record.
        """

        latest = self._session.scalar(
            select(ReviewDecisionModel.id)
            .where(ReviewDecisionModel.inventory_record_id == inventory.id)
            .order_by(ReviewDecisionModel.sequence.desc())
            .limit(1)
        )
        if latest != previous.id or previous.origin != origin:
            return False
        if (previous.provider == KEPT_RELEASE_PROVIDER) != kept_release:
            # 0.8.x (unreleased; part C): a kept release is recorded as what it is.
            return False
        bound = self._session.scalar(
            select(ReviewExecutionSnapshotModel.manifest_id)
            .where(ReviewExecutionSnapshotModel.decision_id == previous.id)
            .limit(1)
        )
        if bound is not None:
            return False
        recorded = (
            values if preserve_recorded_values else _with_repaired_kept_text(inventory, values)
        )
        previous_fields, previous_date = _review_choices(previous)
        return (
            previous.proposed_title,
            previous.proposed_artist,
            previous.proposed_album,
            previous.proposed_date,
            previous.proposed_genre,
            previous.proposed_composer,
            previous.proposed_producer,
            previous.proposed_publisher,
            bool(previous.keep_current_filename),
            _kept_release_values(previous),
            (previous_fields or frozenset(), previous_date),
        ) == (
            recorded.title,
            recorded.artist,
            recorded.album,
            recorded.date,
            recorded.genre,
            recorded.composer,
            recorded.producer,
            recorded.publisher,
            bool(recorded.keep_current_filename),
            _kept_values_for(inventory, recorded),
            (recorded.keep_current_text_fields, recorded.date_choice),
        )

    def withdraw_approval(self, path: Path, *, approval_id: str | None = None) -> bool:
        """Undo an approval that has not been applied (0.8.5): the proposal waits again.

        The approval's immutable decision stays in History, but it no longer authorizes Apply,
        which needs the ``approved`` state. Research's candidates are proposed again (a
        reviewer's own values become a rejected candidate, as when a reviewer decision reopens
        the row). Returns False when the track is not approved (nothing to withdraw). Never
        touches a file. If supplied, approval_id must match the active approval in this transaction.
        """

        inventory = self._required_inventory(path)
        if inventory.review_state != ReviewState.APPROVED.value:
            return False
        candidates = self._current_candidates(inventory)
        if approval_id is not None:
            selected = next((row for row in candidates if row.status == "selected"), None)
            approval = None if selected is None else self.get_approved_decision(path, selected.id)
            if approval is None or approval.id != approval_id:
                return False
        _repropose(candidates)
        inventory.review_state = ReviewState.REQUIRED.value
        if inventory.unresolved_reason not in RECORDING_CHECK_REASONS:
            inventory.unresolved_reason = None
        # 0.8.65: the cover the approval saved is withdrawn with it.
        ReviewerDecisionRepository(self._session).withdraw_approved_cover(inventory.id)
        self._session.flush()
        return True

    def approve_manual_values(
        self,
        path: Path,
        approval: ManualValuesApproval,
        *,
        create_run_when_missing: bool = False,
        reviewer_decision_id: str | None = None,
    ) -> tuple[str, ReviewDecisionRecord, ManualReleaseContext | None]:
        """Record reviewer-supplied values as a manual candidate and approve it (0.7.17).

        Research could not offer the right release (a hits album that is the song's first album
        appearance, a 78 single, a soundtrack single), so the reviewer supplies the values. They
        become a durable ``manual-values`` candidate of the track's current identification run,
        selected and approved with ``origin="manual"`` exactly like a manual approval, so Apply,
        Bulk Apply and Full Auto write it through the unchanged transaction path. Returns the new
        candidate ID, the decision (with the evidence note projected as its reason) and the
        release context kept from ``approval.release_candidate_id``, if any (0.7.19).

        0.7.55: with ``create_run_when_missing`` (the setting ``approve_values_without_research``)
        a track that has no identification run gets a minimal manual one first
        (``begin_manual_values_run``); ``manual_run_created`` then names it.
        """

        clean_note = " ".join(approval.evidence_note.split())
        if not clean_note:
            raise ValueError("An evidence note explaining why these values are right is required.")
        if len(clean_note) > 500:
            raise ValueError("The evidence note must be at most 500 characters.")
        if not approval.supplied_fields and not approval.cleared_fields:
            raise ValueError("Supply at least one value to approve.")
        inventory = self._required_inventory(path)
        if inventory.status == "unavailable":
            raise ValueError("The track is unavailable; rescan it before approving values.")
        if (
            inventory.size_bytes != approval.source_size_bytes
            or inventory.modified_time_ns != approval.source_modified_time_ns
        ):
            raise ValueError(
                "The file changed since it was last scanned; rescan it before approving values."
            )
        run_id = inventory.current_identification_run_id
        self.manual_run_created = None
        if run_id is None:
            if not create_run_when_missing:
                raise ValueError(
                    "Identify or research this track first; approved values are bound to its "
                    "current identification run (or turn on Settings > Tags and names > Values "
                    "you enter > Approve values without research)."
                )
            run_id = self.begin_manual_values_run(inventory, evidence_note=clean_note)
            self.manual_run_created = run_id
        run = self._session.get(IdentificationRunModel, run_id)
        if run is None or run.status in {"queued", "running"}:
            raise ValueError(
                "Research for this track is still running; approve values after it finishes."
            )
        release_context = (
            approval.release_context
            if approval.release_candidate_id is None
            else self._manual_release_context(
                inventory, approval.release_candidate_id, bind_proposal=approval.bind_proposal
            )
        )
        now = datetime.now(UTC)
        # 0.8.37 (part RP): a reviewer's values are covered by the field write policies only
        # under field_policy_reviewer_values = apply (a reviewer's value is strong evidence).
        values = self._with_field_policies(
            inventory, SimpleNamespace(provider=MANUAL_VALUES_PROVIDER), approval.values
        )
        manual = IdentificationCandidateModel(
            id=str(uuid.uuid4()),
            inventory_record_id=inventory.id,
            identification_run_id=run_id,
            provider=MANUAL_VALUES_PROVIDER,
            provider_recording_id=(
                None if release_context is None else release_context.provider_recording_id
            ),
            provider_release_id=(
                None if release_context is None else release_context.provider_release_id
            ),
            title=values.title,
            artist=values.artist,
            album=values.album,
            release_group_id=None if release_context is None else release_context.release_group_id,
            release_date=values.date,
            original_release_date=values.date,
            edition=None if release_context is None else release_context.edition,
            genre=values.genre,
            composer=values.composer,
            producer=values.producer,
            publisher=values.publisher,
            release_track_number=approval.track_number,
            release_track_total=approval.track_total,
            release_disc_number=approval.disc_number,
            release_disc_total=approval.disc_total,
            album_artist=approval.album_artist,
            source_url=None,
            confidence_score=1.0,
            recording_confidence_score=1.0,
            recording_confidence_band=confidence_band_for(1.0).value,
            release_confidence_score=1.0,
            release_confidence_band=release_confidence_band_for(1.0).value,
            rank=1,
            status="selected",
            query_summary=(
                "Reviewer-supplied values approved manually "
                f"({', '.join(approval.supplied_fields) or 'none set'}"
                + (
                    f"; cleared: {', '.join(approval.cleared_fields)}"
                    if approval.cleared_fields
                    else ""
                )
                + f"). Evidence: {clean_note}"
                + (
                    ""
                    if release_context is None
                    else " Release context kept from "
                    f"{release_context.provider} candidate {release_context.candidate_id}."
                )
            ),
            retrieved_at=now,
        )
        # 0.8.25 (part W): the record of the reviewer's values' why.
        manual.why_json = why_record(_why_candidate(manual, ()), _why_context(inventory))
        self._session.add(manual)
        self._session.flush()
        self._session.add(
            CandidateEvidenceModel(
                candidate_id=manual.id,
                source="reviewer",
                kind=MANUAL_VALUES_NOTE_KIND,
                supports=True,
                weight=1.0,
                summary=clean_note,
                source_url=None,
                retrieved_at=now,
            )
        )
        current = self._current_candidates(inventory)
        for candidate in current:
            if candidate.id != manual.id and candidate.status in {"proposed", "selected"}:
                candidate.status = "rejected"
        decision = _new_review_decision(
            genres=self._genres,
            batch_id=str(uuid.uuid4()),
            inventory=inventory,
            selected=manual,
            decision="approved",
            reason=None,
            decided_at=now,
            origin="manual",
            values=self._with_display_spelling(inventory, values),
        )
        self._session.add(decision)
        if approval.cleared_fields:
            # 0.7.96 part B: the cleared fields, bound to the decision (the file
            # Apply guard of migration 0077 requires them for a manifest that clears).
            self._session.flush()
            record_decision_clears(
                self._session, decision.id, approval.cleared_fields, recorded_at=now
            )
        ReviewerDecisionRepository(self._session).supersede_for_review_decision(
            inventory.id,
            kind="values",
            candidate=manual,
            reviewer_decision_id=reviewer_decision_id,
        )
        inventory.identification_state = IdentificationState.IDENTIFIED.value
        inventory.review_state = ReviewState.APPROVED.value
        inventory.candidate_count = len(current)
        inventory.confidence_score = manual.recording_confidence_score
        inventory.recording_confidence_band = confidence_band_for(
            manual.recording_confidence_score
        ).value
        inventory.release_confidence_score = manual.release_confidence_score
        inventory.release_confidence_band = release_confidence_band_for(
            manual.release_confidence_score
        ).value
        if inventory.unresolved_reason not in RECORDING_CHECK_REASONS:
            inventory.unresolved_reason = None
        inventory.identified_at = now
        self._session.flush()
        return (
            manual.id,
            replace(_review_decision_record(decision), reason=clean_note),
            release_context,
        )

    def begin_manual_values_run(
        self, inventory: InventoryRecordModel, *, evidence_note: str
    ) -> str:
        """Record a minimal manual identification run for a track never identified (0.7.55).

        ``review.approve_values`` binds the reviewer's values to the track's current
        identification run. For a reviewer who supplies every value (live bootlegs, test tones,
        comedy) a research pass first is wasted work, so a run is recorded that did no research:
        status ``completed``, disposition ``manual_values``, resolver and scoring policy
        ``manual-values-v1``, no provider attempt, the exact source snapshot (size, modification
        time) of the inventory row, and a summary naming the evidence note. It stands on the
        track's current fingerprint row (Chromaprint or the 0.7.18 "unavailable" anchor); a track
        never fingerprinted gets a source-bound ``manual`` anchor row (the inventory's
        fingerprint state is left as it was; Library processing does not fingerprint a track
        whose manual approval closes its research, which would reset the approval). The run is
        part of the same database transaction as the candidate and the decision.
        """

        now = datetime.now(UTC)
        fingerprint_id = inventory.current_fingerprint_id
        if fingerprint_id is None:
            payload = (
                f"{MANUAL_FINGERPRINT_ALGORITHM}:v1:{inventory.id}:{inventory.size_bytes}:"
                f"{inventory.modified_time_ns}\nNo fingerprint: reviewer-supplied values were "
                "approved without identification."
            )
            duration = inventory.duration_seconds
            duration_ms = (
                round(duration * 1000)
                if isinstance(duration, int | float)
                and not isinstance(duration, bool)
                and math.isfinite(duration)
                and duration > 0
                else 0
            )
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            self._session.execute(
                sqlite_insert(FingerprintModel)
                .values(
                    algorithm=MANUAL_FINGERPRINT_ALGORITHM,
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
            fingerprint_id = self._session.scalar(
                select(FingerprintModel.id).where(
                    FingerprintModel.algorithm == MANUAL_FINGERPRINT_ALGORITHM,
                    FingerprintModel.algorithm_version == "1",
                    FingerprintModel.duration_ms == duration_ms,
                    FingerprintModel.fingerprint_digest == digest,
                )
            )
            if fingerprint_id is None:
                raise RuntimeError("The manual fingerprint anchor was not retained.")
            inventory.current_fingerprint_id = fingerprint_id
        run = IdentificationRunModel(
            id=str(uuid.uuid4()),
            inventory_record_id=inventory.id,
            fingerprint_id=fingerprint_id,
            source_size_bytes=inventory.size_bytes,
            source_modified_time_ns=inventory.modified_time_ns,
            resolver_version=MANUAL_VALUES_RUN_VERSION,
            scoring_policy_version=MANUAL_VALUES_RUN_VERSION,
            status="completed",
            final_disposition="manual_values",
            summary=(
                "Minimal manual identification run: review.approve_values recorded "
                "reviewer-supplied values for a track that was never identified; no research "
                f"and no provider request ran. Evidence: {evidence_note}"
            )[:1000],
            created_at=now,
            started_at=now,
            completed_at=now,
        )
        self._session.add(run)
        self._session.flush()
        inventory.current_identification_run_id = run.id
        inventory.pipeline_updated_at = now
        self._session.flush()
        return run.id

    def _manual_release_context(
        self, inventory: InventoryRecordModel, candidate_id: str, *, bind_proposal: bool = False
    ) -> ManualReleaseContext:
        """Validate a same-file, current-run candidate and read its MusicBrainz identity."""

        candidate = next(
            (item for item in self._current_candidates(inventory) if item.id == candidate_id),
            None,
        )
        if candidate is None:
            raise ValueError(
                "The release candidate is not a current researched candidate of this track; "
                "choose a candidate of its current identification run."
            )
        context = ManualReleaseContext(
            candidate_id=candidate.id,
            provider=candidate.provider,
            # Only MusicBrainz identities: an Apple collection binds exact catalog artwork to
            # its own artist and album, which the supplied values may not match.
            provider_release_id=_musicbrainz_id(candidate.provider_release_id),
            release_group_id=_musicbrainz_id(candidate.release_group_id),
            provider_recording_id=_musicbrainz_id(candidate.provider_recording_id),
            edition=candidate.edition,
        )
        if (
            not bind_proposal
            and context.provider_release_id is None
            and context.release_group_id is None
        ):
            raise ValueError(
                "The release candidate has no MusicBrainz release or release group to keep."
            )
        return context

    def keep_unresolved(self, path: Path, candidate_id: str, *, reason: str) -> None:
        """Reject all candidates while preserving the user's explanation."""
        self.keep_unresolved_candidates(
            (ReviewDecisionTarget(path=path, candidate_id=candidate_id),),
            reason=reason,
        )

    def keep_unresolved_candidates(
        self,
        targets: tuple[ReviewDecisionTarget, ...],
        *,
        reason: str,
        origin: Literal["manual", "full_auto"] = "manual",
        reviewer_decision_id: str | None = None,
    ) -> int:
        """Atomically reject a bounded set after validating every current proposal."""

        clean_reason = " ".join(reason.split())
        if not clean_reason:
            raise ValueError("An unresolved reason is required")
        prepared = self._prepare_decisions(targets)
        stored_reason = clean_reason[:500]
        decided_at = datetime.now(UTC)
        batch_id = str(uuid.uuid4())
        for inventory, candidates, selected in prepared:
            if origin == "manual":
                ReviewerDecisionRepository(self._session).supersede_for_review_decision(
                    inventory.id,
                    kind="kept",
                    candidate=None,
                    reviewer_decision_id=reviewer_decision_id,
                )
            self._session.add(
                _new_review_decision(
                    genres=self._genres,
                    batch_id=batch_id,
                    inventory=inventory,
                    selected=selected,
                    decision="kept_unresolved",
                    reason=stored_reason,
                    decided_at=decided_at,
                    origin=origin,
                )
            )
            for candidate in candidates:
                candidate.status = "rejected"
            # 0.8.65: a cover an earlier approval saved does not outlive that approval.
            ReviewerDecisionRepository(self._session).withdraw_approved_cover(
                inventory.id, message="The track was kept unresolved after its approval."
            )
            inventory.identification_state = IdentificationState.UNRESOLVED.value
            inventory.review_state = ReviewState.REJECTED.value
            inventory.confidence_score = None
            inventory.recording_confidence_band = "unmatched"
            inventory.release_confidence_score = None
            inventory.release_confidence_band = "unmatched"
            inventory.unresolved_reason = stored_reason
            inventory.identified_at = None
        self._session.flush()
        return len(prepared)

    def withdraw_keep(self, path: Path, decision_id: str) -> bool:
        """Reopen only the manual rejection shown in Kept. Never restore an approval."""
        song = self._required_inventory(path)
        choice = self.get_latest_decision(path)
        if (
            song.status == "unavailable"
            or song.review_state != ReviewState.REJECTED.value
            or choice is None
            or choice.id != decision_id
            or choice.decision != "kept_unresolved"
            or choice.origin != "manual"
            or choice.path != path
        ):
            return False
        candidates = self._current_candidates(song)
        chosen = next((row for row in candidates if row.id == choice.candidate_id), None)
        if (
            chosen is None
            or chosen.status != "rejected"
            or carries_exact_values(chosen.provider)
            or any(row.status == "selected" for row in candidates)
        ):
            return False
        if song.current_identification_run_id is not None:
            run = self._session.get(IdentificationRunModel, song.current_identification_run_id)
            if run is None or run.status != "completed":
                return False
        _repropose(candidates)
        song.review_state = ReviewState.REQUIRED.value
        song.identification_state = IdentificationState.IDENTIFIED.value
        song.confidence_score = chosen.recording_confidence_score
        song.recording_confidence_band = confidence_band_for(
            chosen.recording_confidence_score
        ).value
        song.release_confidence_score = chosen.release_confidence_score
        song.release_confidence_band = release_confidence_band_for(
            chosen.release_confidence_score
        ).value
        if song.unresolved_reason not in RECORDING_CHECK_REASONS:
            song.unresolved_reason = None
        self._session.flush()
        return True

    def reopen_for_reviewer_decision(self, path: Path) -> bool:
        """Make the current research run's candidates proposable again (0.7.70).

        A reviewer decision governs the track whatever its Review state: research that agreed
        with the tags (``not_ready``), an earlier approval of another candidate (``approved``)
        or a keep-unresolved (``rejected``). Before such a decision becomes the track's approval,
        the current run's selected and rejected candidates are proposed again and the row is
        ``required``; applied candidates and older runs are untouched. Refused while research
        runs. Returns whether the row was reopened.
        """

        inventory = self._required_inventory(path)
        if inventory.status == "unavailable":
            raise ValueError("The track is unavailable; rescan it first.")
        run_id = inventory.current_identification_run_id
        run = None if run_id is None else self._session.get(IdentificationRunModel, run_id)
        if run is None or run.status != "completed":
            raise ValueError("The track's research has not finished; decide after it has.")
        if inventory.review_state == ReviewState.REQUIRED.value:
            return False
        _repropose(self._current_candidates(inventory))
        inventory.review_state = ReviewState.REQUIRED.value
        inventory.identification_state = IdentificationState.IDENTIFIED.value
        if inventory.unresolved_reason not in RECORDING_CHECK_REASONS:
            inventory.unresolved_reason = None
        self._session.flush()
        return True

    def withdraw_approval_of_release(self, path: Path, release_id: str) -> bool:
        """Withdraw a pending approval of ``release_id`` (a reviewer rejected it; 0.7.70).

        The approved candidate's row is reopened for Review (its immutable decision stays in
        History but no longer authorizes Apply, which needs the ``approved`` state). Returns
        whether an approval was withdrawn.
        """

        inventory = self._required_inventory(path)
        if inventory.review_state != ReviewState.APPROVED.value:
            return False
        current = self._current_candidates(inventory)
        if not any(
            candidate.status == "selected"
            and (candidate.provider_release_id or "").lower() == release_id
            for candidate in current
        ):
            return False
        _repropose(current)
        inventory.review_state = ReviewState.REQUIRED.value
        if inventory.unresolved_reason not in RECORDING_CHECK_REASONS:
            inventory.unresolved_reason = (
                "A reviewer rejected the release this track was approved for. "
                "Choose again in Review."
            )
        # 0.8.65: the cover the approval saved is withdrawn with it.
        ReviewerDecisionRepository(self._session).withdraw_approved_cover(inventory.id)
        self._session.flush()
        return True

    def _refuse_rejected_release(
        self,
        inventory: InventoryRecordModel,
        selected: IdentificationCandidateModel,
        *,
        origin: Literal["manual", "full_auto"],
    ) -> None:
        """An automatic approval never takes a release a reviewer rejected (0.7.70)."""

        if origin != "full_auto" or not selected.provider_release_id:
            return
        rejected = ReviewerDecisionRepository(self._session).track(inventory.id)
        if selected.provider_release_id.lower() in rejected.rejected_release_ids:
            raise ValueError(REJECTED_RELEASE_MESSAGE)

    def _refuse_plugin_approvals(
        self,
        selected: Sequence[IdentificationCandidateModel],
        *,
        origin: Literal["manual", "full_auto"],
        reviewer_decision_id: str | None,
        together: bool,
    ) -> None:
        """A plugin's proposal is approved only by a person (0.8.62, plugins that propose).

        Full Auto (and the intake and tranche jobs that run it) and a standing reviewer decision
        never approve one; several at once only when the plugin's approval policy is "Also in
        bulk" and it is not revoked. Approve All and Album mode leave them out before they get
        here; this is the database layer's backstop."""

        plugins = [candidate for candidate in selected if is_plugin_provider(candidate.provider)]
        if not plugins:
            return
        if origin != "manual" or reviewer_decision_id is not None:
            raise ValueError(PLUGIN_NEEDS_REVIEW)
        if not together:
            return
        for candidate in plugins:
            row = self._session.execute(
                text("SELECT approval, state FROM plugins WHERE id = :id"),
                {"id": plugin_id_of(candidate.provider)},
            ).first()
            if row is None or row[0] != "also_in_bulk" or row[1] in {"revoked", "removed"}:
                raise ValueError(PLUGIN_ONE_AT_A_TIME)

    def add_plugin_candidate(
        self,
        path: Path,
        *,
        provider: str,
        summary: str,
        values: Mapping[str, str | int],
        evidence: Sequence[EvidenceItem],
        retrieved_at: datetime,
    ) -> PluginCandidateOutcome:
        """Add one plugin proposal beside the track's research proposals (0.8.62).

        The candidate is an ordinary ``proposed`` candidate of the track's current
        identification run, ranked after every research candidate, with confidence 0 (never
        "ready" or Confident). Fields the plugin does not propose hold the file's own values,
        so approving it changes only what the plugin proposed. One waiting proposal per plugin
        and track; a track whose proposal is already approved, or that has no title or artist
        the proposal could keep, is left alone (the outcome says why)."""

        plugin_id = plugin_id_of(provider)
        if plugin_id is None:
            raise ValueError("Plugin candidates use the reserved plugin provider.")
        inventory = self._required_inventory(path)
        if inventory.review_state == ReviewState.APPROVED.value:
            return PluginCandidateOutcome(None, "approved")
        if inventory.status in {"unavailable", "missing", "error"}:
            return PluginCandidateOutcome(None, "unavailable")
        current = self._current_candidates(inventory)
        if any(
            candidate.provider == plugin_provider(plugin_id) and candidate.status == "proposed"
            for candidate in current
        ):
            return PluginCandidateOutcome(None, "waiting")
        title = values.get("title", inventory.title)
        artist = values.get("artist", inventory.artist)
        if not isinstance(title, str) or not title.strip():
            return PluginCandidateOutcome(None, "no_title")
        if not isinstance(artist, str) or not artist.strip():
            return PluginCandidateOutcome(None, "no_artist")

        def text_value(name: str, fallback: str | None) -> str | None:
            value = values.get(name, fallback)
            return value if isinstance(value, str) and value else fallback

        def number(name: str, fallback: int | None) -> int | None:
            value = values.get(name, fallback)
            return value if isinstance(value, int) and not isinstance(value, bool) else fallback

        date = text_value("date", inventory.date)
        model = IdentificationCandidateModel(
            id=str(uuid.uuid4()),
            inventory_record_id=inventory.id,
            identification_run_id=inventory.current_identification_run_id,
            # The reserved provider, never a registered one: no automatic path takes it.
            provider=plugin_provider(plugin_id),
            provider_recording_id=None,
            provider_release_id=None,
            title=title,
            artist=artist,
            album=text_value("album", inventory.album),
            release_group_id=None,
            release_date=date,
            original_release_date=date,
            edition=None,
            genre=text_value("genre", inventory.genre),
            composer=text_value("composer", inventory.composer),
            producer=text_value("producer", inventory.producer),
            publisher=text_value("publisher", inventory.publisher),
            release_track_number=number("track", inventory.track_number),
            release_track_total=inventory.track_total,
            release_disc_number=number("disc", inventory.disc_number),
            release_disc_total=inventory.disc_total,
            album_artist=text_value("album_artist", inventory.album_artist),
            source_url=None,
            confidence_score=0.0,
            recording_confidence_score=0.0,
            recording_confidence_band=confidence_band_for(0.0).value,
            release_confidence_score=None,
            release_confidence_band="unmatched",
            rank=max((candidate.rank for candidate in current), default=0) + 1,
            status="proposed",
            query_summary=summary,
            retrieved_at=retrieved_at.astimezone(UTC),
            why_json=None,
        )
        self._session.add(model)
        self._session.flush()
        for item in evidence:
            if not is_plugin_evidence(item.kind, item.source):
                raise ValueError("A plugin's evidence carries the plugin kind and source.")
            self._session.add(
                CandidateEvidenceModel(
                    candidate_id=model.id,
                    source=item.source,
                    kind=item.kind,
                    supports=item.supports,
                    weight=item.weight,
                    summary=item.summary,
                    source_url=item.source_url,
                    retrieved_at=item.retrieved_at.astimezone(UTC),
                )
            )
        inventory.candidate_count = len(current) + 1
        if inventory.review_state != ReviewState.REQUIRED.value:
            inventory.review_state = ReviewState.REQUIRED.value
            if inventory.identification_state == IdentificationState.UNRESOLVED.value:
                inventory.identification_state = IdentificationState.IDENTIFIED.value
            inventory.unresolved_reason = PLUGIN_REVIEW_REASON
        self._session.flush()
        return PluginCandidateOutcome(model.id, None)

    def withdraw_plugin_candidates(self, provider: str) -> int:
        """Withdraw the plugin's proposals still waiting in Review (its removal, 0.8.62).

        The candidates stay as history, marked rejected; a track that only waited for the
        plugin's proposal leaves Review. Nothing an approval or Apply recorded changes."""

        if not is_plugin_provider(provider):
            raise ValueError("Only a plugin's proposals are withdrawn.")
        withdrawn = 0
        models = self._session.scalars(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.provider == provider,
                IdentificationCandidateModel.status == "proposed",
            )
        ).all()
        for model in models:
            inventory = self._session.get(InventoryRecordModel, model.inventory_record_id)
            if inventory is None:
                continue
            model.status = "rejected"
            withdrawn += 1
            current = self._current_candidates(inventory)
            remaining = [
                candidate
                for candidate in current
                if candidate.status == "proposed" and candidate.id != model.id
            ]
            if (
                inventory.review_state == ReviewState.REQUIRED.value
                and any(candidate.id == model.id for candidate in current)
                and not remaining
            ):
                inventory.review_state = ReviewState.NOT_READY.value
                inventory.unresolved_reason = PLUGIN_WITHDRAWN_REASON
        self._session.flush()
        return withdrawn

    def _prepare_decisions(
        self, targets: tuple[ReviewDecisionTarget, ...]
    ) -> list[
        tuple[
            InventoryRecordModel,
            list[IdentificationCandidateModel],
            IdentificationCandidateModel,
        ]
    ]:
        if not isinstance(targets, tuple) or not 1 <= len(targets) <= 500:
            raise ValueError("Review decision batches require between 1 and 500 targets.")
        if not all(isinstance(target, ReviewDecisionTarget) for target in targets):
            raise TypeError("Review decision batches require immutable targets.")
        normalized_paths = tuple(normalize_path(target.path) for target in targets)
        candidate_ids = tuple(target.candidate_id for target in targets)
        if len(set(normalized_paths)) != len(normalized_paths):
            raise ValueError("Review decision batches cannot repeat an inventory path.")
        if len(set(candidate_ids)) != len(candidate_ids):
            raise ValueError("Review decision batches cannot repeat a candidate ID.")

        prepared: list[
            tuple[
                InventoryRecordModel,
                list[IdentificationCandidateModel],
                IdentificationCandidateModel,
            ]
        ] = []
        for target in targets:
            inventory = self._required_inventory(target.path)
            self._require_actionable_review(inventory)
            candidates = self._current_candidates(inventory)
            selected = next(
                (candidate for candidate in candidates if candidate.id == target.candidate_id),
                None,
            )
            if selected is None:
                raise ValueError("Candidate does not belong to the selected inventory file")
            prepared.append((inventory, candidates, selected))
        return prepared

    def _required_inventory(self, path: Path) -> InventoryRecordModel:
        model = self._session.scalar(
            select(InventoryRecordModel).where(
                InventoryRecordModel.normalized_path == normalize_path(path)
            )
        )
        if model is None:
            raise ValueError(not_in_library(path))
        return model

    @staticmethod
    def _require_actionable_review(inventory: InventoryRecordModel) -> None:
        if inventory.review_state != ReviewState.REQUIRED.value:
            raise ValueError("Identification proposal is no longer actionable")

    def _current_candidates(
        self, inventory: InventoryRecordModel
    ) -> list[IdentificationCandidateModel]:
        run_scope = (
            IdentificationCandidateModel.identification_run_id.is_(None)
            if inventory.current_identification_run_id is None
            else IdentificationCandidateModel.identification_run_id
            == inventory.current_identification_run_id
        )
        return list(
            self._session.scalars(
                select(IdentificationCandidateModel).where(
                    IdentificationCandidateModel.inventory_record_id == inventory.id,
                    run_scope,
                )
            ).all()
        )


@functools.cache
def _approval_values_of_candidates() -> TextClause:
    """The newest approval of each given candidate (one JSON parameter): the values a queue row
    reads, in ``QueueApprovalValues``'s order. The Inbox's note of its own write is none."""

    return text("""
            SELECT decision.id, decision.candidate_id, decision.proposed_title,
              decision.proposed_artist, decision.proposed_album, decision.proposed_date,
              decision.proposed_genre, decision.proposed_composer, decision.proposed_producer,
              decision.proposed_publisher, decision.origin, decision.review_choices_json,
              decision.kept_release_values_json
            FROM (SELECT DISTINCT value FROM json_each(:candidate_ids)) AS wanted
            CROSS JOIN review_decisions AS decision NOT INDEXED ON decision.sequence = (
                SELECT latest.sequence
                FROM review_decisions AS latest INDEXED BY ix_review_decisions_candidate
                WHERE latest.candidate_id = wanted.value AND latest.decision = 'approved'
                  AND latest.provider != :inbox
                ORDER BY latest.sequence DESC LIMIT 1
            )
            """).bindparams(inbox=INBOX_WRITE_PROVIDER)


def _queue_statement(
    *,
    limit: int | None,
    offset: int,
    normalized_path: str | None,
    damaged_only: bool,
    undecided_only: bool,
) -> Select[InventoryRecordModel, IdentificationCandidateModel, str | None]:
    """The queue projection's statement (see ``IdentificationReviewRepository._list_queue``).

    0.8.33: the whole queue's statement is built once per process (``_whole_queue_statement``):
    its expression objects form reference cycles, about a thousand objects per build, which the
    desktop's collector would otherwise keep with the rows it freezes after each read. 0.8.65: a
    page and one track's read (its path is the parameter ``queue_path``) start from the same
    statement: building it took 7 ms, longer than reading one track."""

    if normalized_path is None and limit is None and offset == 0:
        return _whole_queue_statement(damaged_only, undecided_only)
    return _part_of_queue_statement(
        limit, offset, normalized_path is not None, damaged_only, undecided_only
    )


@functools.lru_cache(maxsize=64)
def _part_of_queue_statement(
    limit: int | None, offset: int, one_path: bool, damaged_only: bool, undecided_only: bool
) -> Select[InventoryRecordModel, IdentificationCandidateModel, str | None]:
    statement = _whole_queue_statement(damaged_only, undecided_only)
    if one_path:
        statement = statement.where(
            InventoryRecordModel.normalized_path == bindparam("queue_path", type_=String())
        )
    return statement.limit(limit).offset(offset)


@functools.lru_cache(maxsize=4)
def _queue_range_statement(
    damaged_only: bool, undecided_only: bool
) -> Select[InventoryRecordModel, IdentificationCandidateModel, str | None]:
    """The whole queue's statement for the inventory ids ``low_id``-``high_id`` (0.8.36, part RC:
    a range of a whole-queue read in a worker process), built once per process."""

    # The candidates' own inventory id is bounded too (the same rows: the join is on it), so
    # SQLite can drive the read from either table's index for the range alone.
    return _whole_queue_statement(damaged_only, undecided_only).where(
        InventoryRecordModel.id.between(bindparam("low_id"), bindparam("high_id")),
        IdentificationCandidateModel.inventory_record_id.between(
            bindparam("low_id"), bindparam("high_id")
        ),
    )


# 0.8.36 (part RC): one range of a whole-queue read: (database file, first and last inventory id,
# damaged_only, undecided_only, the reading repository's genre policy and spelling counts).
type _QueueRange = tuple[str, int, int, bool, bool, GenrePolicy, bytes | None]


_QUEUE_TRANSFER_ROWS: Final = 128
_QUEUE_ITEM_VALUES = attrgetter(*(item.name for item in fields(ReviewQueueItem)))
# The release confidence from which Review's queue shows a research proposal (or one with an
# evidence row of the governed album kinds below).
REVIEW_RELEASE_CONFIDENCE_FLOOR: Final = 0.44


@lru_cache(maxsize=1)
def _worker_review_spellings(encoded: bytes) -> ReviewSpellingSnapshot:
    # Only the parent sends its locally computed counts in the trusted worker pool.
    return cast("ReviewSpellingSnapshot", pickle.loads(encoded))  # nosec B301


def _queue_range(task: _QueueRange) -> tuple[bytes, ...]:
    """In a worker: one range of the whole queue, in the queue's order, projected as
    ``list_full_queue`` projects it (the repository's settings come from the database)."""

    from beatneat.application.worker_reads import worker_session_factory

    database, low, high, damaged_only, undecided_only, policy, shared = task
    factory = worker_session_factory(database)
    # 0.8.65: the range reads the database file mapped (``_list_queue``).
    with factory() as session:
        repository = IdentificationReviewRepository(session)
        repository._genre_policy = policy
        if shared is not None:
            repository._shared_spellings = _worker_review_spellings(shared)
        items = repository._list_queue(
            limit=None,
            offset=0,
            normalized_path=None,
            damaged_only=damaged_only,
            undecided_only=undecided_only,
            id_range=(low, high),
        )

    # A pool receiver unpickles the result without yielding. Send buffers so it does
    # not build thousands of dataclasses while the desktop is waiting for the GIL.
    return tuple(
        pickle.dumps(
            [_QUEUE_ITEM_VALUES(item) for item in items[start : start + _QUEUE_TRANSFER_ROWS]],
            protocol=pickle.HIGHEST_PROTOCOL,
        )
        for start in range(0, len(items), _QUEUE_TRANSFER_ROWS)
    )


def _queue_range_items(buffers: tuple[bytes, ...]) -> Iterator[ReviewQueueItem]:
    for buffer in buffers:
        pause_for_gui()
        # Only _queue_range produces these buffers inside the trusted local worker pool.
        values = pickle.loads(buffer)  # nosec B301
        yield from (ReviewQueueItem(*row) for row in cast("list[tuple[Any, ...]]", values))


def _queue_order(item: ReviewQueueItem) -> tuple[float, int]:
    """The queue's order: confidence (highest first), then inventory id."""

    return (-item.confidence_score, item.inventory_record_id)


def _unchanged_queue_row(
    item: ReviewQueueItem, previous_by_record: Mapping[int, ReviewQueueItem] | None
) -> ReviewQueueItem:
    previous = (
        None if previous_by_record is None else previous_by_record.get(item.inventory_record_id)
    )
    return previous if previous is not None and previous == item else item


@functools.lru_cache(maxsize=4)
def _whole_queue_statement(
    damaged_only: bool, undecided_only: bool
) -> Select[InventoryRecordModel, IdentificationCandidateModel, str | None]:
    return _build_queue_statement(damaged_only=damaged_only, undecided_only=undecided_only)


# 0.8.62 (Review in a browser): the queue's branches a keyset page may keep.
_QUEUE_BRANCHES: Final = frozenset({"decide", "approved", "applied", "all"})


@lru_cache(maxsize=8)
def _queue_page_source(
    state: str, selected_records: bool
) -> Select[InventoryRecordModel, IdentificationCandidateModel, str | None]:
    statement = _build_queue_statement(damaged_only=False, undecided_only=False, state=state)
    if selected_records:
        ids = bindparam("page_record_ids", expanding=True, type_=Integer())
        statement = statement.where(
            InventoryRecordModel.id.in_(ids),
            IdentificationCandidateModel.inventory_record_id.in_(ids),
        )
    return statement


def _queue_values(
    statement: Select[InventoryRecordModel, IdentificationCandidateModel, str | None],
) -> Select[Any]:
    """``statement`` with the columns of ``_queue_value_row`` in place of its two entities."""

    return statement.with_only_columns(
        *_QUEUE_INVENTORY_COLUMNS,
        *_QUEUE_CANDIDATE_COLUMNS,
        statement.selected_columns.duration_integrity,
        maintain_column_froms=True,
    )


_kept_queue_values = lru_cache(maxsize=64)(_queue_values)


def _queue_value_row(
    row: Sequence[Any],
) -> tuple[QueueInventoryValues, QueueCandidateValues, str | None]:
    return (
        QueueInventoryValues._make(row[:_QUEUE_INVENTORY_WIDTH]),
        QueueCandidateValues._make(row[_QUEUE_INVENTORY_WIDTH:-1]),
        row[-1],
    )


# One statement object for each size asked for: SQLAlchemy keeps a statement's cache key with the
# object, and working it out for a new one takes longer than SQLite needs for the page.
@lru_cache(maxsize=64)
def _queue_page_values(state: str, selected_records: bool, limit: int) -> Select[Any]:
    return _queue_values(_queue_page_source(state, selected_records)).limit(limit)


def review_candidate_keys(record_ids: tuple[int, ...]) -> Select[int, str, str]:
    """Use Review's exact candidate choice within the supplied inventory keys."""
    inventory = InventoryRecordModel
    candidate = IdentificationCandidateModel
    return (
        _queue_page_source("all", False)
        .with_only_columns(
            inventory.id.label("record_id"),
            candidate.id.label("candidate_id"),
            candidate.status.label("candidate_status"),
            maintain_column_froms=True,
        )
        .where(inventory.id.in_(record_ids), candidate.inventory_record_id.in_(record_ids))
        .order_by(None)
    )


@lru_cache(maxsize=64)
def _queue_key_source(state: str, limit: int) -> Select[float, int]:
    return (
        _queue_page_source(state, True)
        .with_only_columns(
            IdentificationCandidateModel.confidence_score,
            InventoryRecordModel.id,
            maintain_column_froms=True,
        )
        .limit(limit)
    )


def _build_queue_statement(
    *,
    damaged_only: bool,
    undecided_only: bool,
    state: str = "all",
) -> Select[InventoryRecordModel, IdentificationCandidateModel, str | None]:
    preferred = aliased(IdentificationCandidateModel)
    preferred_score = preferred.confidence_score + case(
        (preferred.release_confidence_score >= 0.48, 0.14),
        (preferred.release_confidence_score >= 0.44, 0.10),
        else_=0.0,
    )
    governed_album_evidence = exists(
        select(CandidateEvidenceModel.id).where(
            CandidateEvidenceModel.candidate_id == preferred.id,
            CandidateEvidenceModel.kind.in_(
                (
                    "original_album_web_search",
                    "compilation_only_fallback",
                    "filename_only_identity",
                )
            ),
        )
    )
    preferred_candidate_id = (
        select(preferred.id)
        .where(
            preferred.inventory_record_id == InventoryRecordModel.id,
            preferred.status == "proposed",
            preferred.identification_run_id == InventoryRecordModel.current_identification_run_id,
            or_(
                preferred.release_confidence_score >= REVIEW_RELEASE_CONFIDENCE_FLOOR,
                governed_album_evidence,
            ),
            or_(
                preferred.provider_release_id.is_(None),
                ~active_reject_exists(preferred.inventory_record_id, preferred.provider_release_id),
            ),
        )
        .order_by(
            preferred_score.desc(),
            preferred.rank,
            preferred.id,
        )
        .limit(1)
        .correlate(InventoryRecordModel)
        .scalar_subquery()
    )
    run_scope = IdentificationCandidateModel.identification_run_id.is_not_distinct_from(
        InventoryRecordModel.current_identification_run_id
    )
    duration_integrity = (
        select(CandidateEvidenceModel.summary)
        .where(
            CandidateEvidenceModel.candidate_id == IdentificationCandidateModel.id,
            CandidateEvidenceModel.kind == "duration_integrity",
        )
        .order_by(CandidateEvidenceModel.id)
        .limit(1)
        .correlate(IdentificationCandidateModel)
        .scalar_subquery()
    )
    branches = (
        (
            "decide",
            and_(
                IdentificationCandidateModel.status == "proposed",
                run_scope,
                InventoryRecordModel.review_state == ReviewState.REQUIRED.value,
                or_(
                    and_(
                        InventoryRecordModel.current_identification_run_id.is_not(None),
                        IdentificationCandidateModel.id == preferred_candidate_id,
                    ),
                    and_(
                        InventoryRecordModel.current_identification_run_id.is_(None),
                        IdentificationCandidateModel.identification_run_id.is_(None),
                        IdentificationCandidateModel.rank == 1,
                    ),
                ),
            ),
        ),
        (
            "approved",
            and_(
                IdentificationCandidateModel.status == "selected",
                run_scope,
                InventoryRecordModel.review_state == ReviewState.APPROVED.value,
            ),
        ),
        (
            "applied",
            and_(
                IdentificationCandidateModel.status == "applied",
                InventoryRecordModel.review_state == ReviewState.NOT_READY.value,
                current_candidate(),
                IdentificationCandidateModel.id == latest_applied_id(),
            ),
        ),
    )
    return (
        select(
            InventoryRecordModel,
            IdentificationCandidateModel,
            duration_integrity.label("duration_integrity"),
        )
        .join(
            IdentificationCandidateModel,
            IdentificationCandidateModel.inventory_record_id == InventoryRecordModel.id,
        )
        # A queue row is a summary. Fetching the full entities selected and inflated every
        # stored fingerprint (including the dependent lookup for shared fingerprints) and Why
        # dossier even though Review only reads those after a track is selected.
        .options(
            load_only(*_QUEUE_INVENTORY_COLUMNS, raiseload=True),
            load_only(*_QUEUE_CANDIDATE_COLUMNS, raiseload=True),
        )
        .where(
            or_(*(branch for name, branch in branches if state in {"all", name})),
            InventoryRecordModel.status != "unavailable",
            *((damaged_source_expression(),) if damaged_only else ()),
            *((~active_intent_exists(InventoryRecordModel.id),) if undecided_only else ()),
        )
        .order_by(
            IdentificationCandidateModel.confidence_score.desc(),
            InventoryRecordModel.id,
        )
        .offset(0)
    )


def _repropose(candidates: list[IdentificationCandidateModel]) -> None:
    """Research's selected and rejected candidates are proposed again (0.7.70).

    A reviewer's own values and a written twin's values are a decision, never a proposal: such a
    candidate stays (or becomes) rejected. Applied candidates are untouched.
    """

    for candidate in candidates:
        if candidate.status not in {"selected", "rejected"}:
            continue
        candidate.status = "rejected" if carries_exact_values(candidate.provider) else "proposed"


def _why_context(inventory: InventoryRecordModel) -> WhyContext:
    """The file as Review compares it: its path and current tags."""

    return WhyContext(
        path=inventory.path,
        title=inventory.title,
        artist=inventory.artist,
        album=inventory.album,
        album_artist=inventory.album_artist,
        date=inventory.date,
        genre=inventory.genre,
    )


def _why_confidence(
    model: IdentificationCandidateModel,
    inventory: InventoryRecordModel,
    evidence: Sequence[WhyEvidence],
    confidence_threshold: int,
) -> EvidenceConfidence | None:
    """Confidence for the Why explanation and meters, from the evidence already read."""

    stored = (
        EvidenceConfidence.from_json(model.evidence_confidence_json)
        if model.provider in KNOWN_PROPOSAL_PROVIDERS
        else None
    )
    if stored is not None:
        return stored.with_threshold(confidence_threshold)
    if model.provider in UNSCORED_PROVIDERS:
        return None
    try:
        computed = evidence_confidence(
            proposal_facts(
                model,
                evidence=evidence,
                file=FileFacts(
                    title=inventory.title,
                    artist=inventory.artist,
                    album=inventory.album,
                    date=inventory.date,
                ),
            )
        )
    except Exception:  # the confidence is advice; the Why is shown without it
        return None
    return computed.with_threshold(confidence_threshold)


def _with_calibrated_meters(document: WhyDocument, confidence: EvidenceConfidence) -> WhyDocument:
    song = round(confidence.shown("song") * 100)
    album = round(confidence.shown("album") * 100)
    return replace(
        document,
        song_match=replace(
            document.song_match,
            percent=song,
            value=f"{song} %",
            word="Confident" if confidence.is_confident("song") else "Needs review",
        ),
        album_choice=replace(
            document.album_choice,
            percent=album,
            value=f"{album} %",
            word="Confident" if confidence.is_confident("album") else "Needs review",
        ),
    )


def _why_candidate(
    model: IdentificationCandidateModel, evidence: tuple[WhyEvidence, ...]
) -> WhyCandidate:
    retrieved = model.retrieved_at
    return WhyCandidate(
        provider=model.provider,
        query_summary=model.query_summary,
        title=model.title,
        artist=model.artist,
        album=model.album,
        album_artist=model.album_artist,
        date=model.original_release_date or model.release_date,
        edition_date=model.release_date,
        genre=model.genre,
        edition=model.edition,
        track_number=model.release_track_number,
        track_total=model.release_track_total,
        disc_number=model.release_disc_number,
        disc_total=model.release_disc_total,
        confidence=model.confidence_score,
        recording_confidence=model.recording_confidence_score,
        release_confidence=model.release_confidence_score,
        retrieved_on=None if retrieved is None else _as_utc(retrieved).date(),
        evidence=evidence,
    )


def _recorded_why(
    proposal: CandidateProposal, inventory: InventoryRecordModel, recording_confidence: float
) -> str:
    """The record the engine stores with a new candidate (``why_record``: ids, facts and the
    file as it is now; rendered as origin "recorded" when read)."""

    candidate = WhyCandidate(
        provider=proposal.provider,
        query_summary=proposal.query_summary,
        title=proposal.title,
        artist=proposal.artist,
        album=proposal.album,
        album_artist=proposal.album_artist,
        date=proposal.original_release_date or proposal.release_date,
        edition_date=proposal.release_date,
        genre=proposal.genre,
        edition=proposal.edition,
        track_number=proposal.release_track_number,
        track_total=proposal.release_track_total,
        disc_number=proposal.release_disc_number,
        disc_total=proposal.release_disc_total,
        confidence=proposal.confidence_score,
        recording_confidence=recording_confidence,
        release_confidence=proposal.release_confidence_score,
        retrieved_on=proposal.retrieved_at.astimezone(UTC).date(),
        evidence=tuple(
            WhyEvidence(item.source, item.kind, item.supports, item.summary)
            for item in proposal.evidence
        ),
    )
    return why_record(candidate, _why_context(inventory))


def _leading_row(candidates: Sequence[Any]) -> Any | None:
    """The candidate :meth:`IdentificationReviewRepository.list_current_candidates` lists first
    among one file's ``candidates`` (those of its current run, and the applied ones)."""

    state = candidates[0].review_state
    current = [row for row in candidates if row.status in {"proposed", "selected"}]
    wanted = {
        ReviewState.REQUIRED.value: "proposed",
        ReviewState.APPROVED.value: "selected",
    }.get(state)
    if wanted is not None:
        current = [row for row in current if row.status == wanted]
    elif not current:
        return candidates[0]  # The query already picked the newest standing Apply.
    by_rank = state == ReviewState.APPROVED.value or (
        wanted is not None and candidates[0].current_identification_run_id is None
    )

    def order(row: Any) -> tuple[Any, ...]:
        if by_rank:
            return (row.rank, row.id)
        release = row.release_confidence_score or 0.0
        bonus = 0.14 if release >= 0.48 else 0.10 if release >= 0.44 else 0.0
        return (-(row.confidence_score + bonus), row.rank, row.id)

    return min(current, key=order, default=None)


def _candidate_record(
    model: IdentificationCandidateModel,
    *,
    artist: str | None = None,
    date_evidence: tuple[str, ...] = (),
) -> CandidateRecord:
    return CandidateRecord(
        id=model.id,
        inventory_record_id=model.inventory_record_id,
        provider=model.provider,
        provider_recording_id=model.provider_recording_id,
        provider_release_id=model.provider_release_id,
        title=model.title,
        artist=model.artist if artist is None else artist,
        album=model.album,
        release_group_id=model.release_group_id,
        release_date=model.release_date,
        original_release_date=model.original_release_date,
        edition=model.edition,
        genre=model.genre,
        composer=model.composer,
        producer=model.producer,
        publisher=model.publisher,
        release_track_number=model.release_track_number,
        release_track_total=model.release_track_total,
        release_disc_number=model.release_disc_number,
        release_disc_total=model.release_disc_total,
        album_artist=model.album_artist,
        source_url=model.source_url,
        confidence_score=model.confidence_score,
        recording_confidence_score=model.recording_confidence_score,
        release_confidence_score=model.release_confidence_score,
        rank=model.rank,
        status=model.status,
        query_summary=model.query_summary,
        retrieved_at=_as_utc(model.retrieved_at),
        evidence_confidence=model.evidence_confidence,
        evidence_confidence_json=model.evidence_confidence_json,
        date_evidence=date_evidence,
    )


def _audit_reports_damage(findings_document: str | None) -> bool:
    """Whether the current audio-integrity audit reported a damage finding (0.7.20)."""

    if not findings_document:
        return False
    try:
        findings = json.loads(findings_document)
    except ValueError:
        return False
    return isinstance(findings, list) and audit_findings_report_damage(
        (str(finding.get("code")), str(finding.get("severity")))
        for finding in findings
        if isinstance(finding, dict)
    )


def _candidate_release_context(
    candidate: IdentificationCandidateModel | QueueCandidateValues,
) -> CandidateReleaseContext:
    return CandidateReleaseContext(
        album=candidate.album,
        album_artist=candidate.album_artist,
        track_number=candidate.release_track_number,
        track_total=candidate.release_track_total,
        disc_number=candidate.release_disc_number,
        disc_total=candidate.release_disc_total,
        provider=candidate.provider,
    )


def _needs_review_date_evidence(
    current: str | None,
    candidate: IdentificationCandidateModel | QueueCandidateValues,
    *,
    refine: bool = True,
) -> bool:
    proposed = candidate.original_release_date or candidate.release_date
    return not carries_exact_values(candidate.provider) and (
        (refine and review_date_evidence_needed(proposed))
        or bool(current and len(current) >= 7 and proposed and current[:4] == proposed[:4])
    )


def _effective_metadata_changes(
    inventory: InventoryRecordModel | QueueInventoryValues,
    *,
    title: str,
    artist: str,
    album: str | None,
    date: str | None,
    genre: str | None,
    composer: str | None,
    producer: str | None,
    publisher: str | None,
    album_artist: str | None = None,
    cleared_fields: tuple[str, ...] = (),
) -> bool:
    """Return whether effective proposal values would change a managed tag.

    0.7.73: ``album_artist`` is an album artist of the proposal's own (a reviewer's values, a
    soundtrack or compilation original); without one the album artist follows the artist.
    """

    if review_values_differ(inventory.title, title):
        return True
    if any(
        (proposed is not None or name in cleared_fields) and review_values_differ(current, proposed)
        for name, current, proposed in (
            ("artist", inventory.artist, artist),
            ("album", inventory.album, album),
            ("album_artist", inventory.album_artist, album_artist),
            ("date", inventory.date, date),
            ("composer", inventory.composer, composer),
            ("producer", inventory.producer, producer),
            ("publisher", inventory.publisher, publisher),
        )
    ):
        return True
    if genre is None and "genre" not in cleared_fields:
        return False
    return review_values_differ(
        "; ".join(split_genre_values((inventory.genre,))),
        None if genre is None else "; ".join(split_genre_values((genre,))),
    )


def _compared_inventory_values(
    inventory: InventoryRecordModel | QueueInventoryValues,
) -> list[str | None]:
    """Keep these in research_tag_pairs order, including the original stored tag spelling."""
    return [
        inventory.title,
        inventory.artist,
        inventory.album,
        inventory.date,
        inventory.genre,
        inventory.composer,
        inventory.producer,
        inventory.publisher,
    ]


def kept_review_text(model: ReviewDecisionModel) -> frozenset[str]:
    """Which text fields did the person choose to keep at the last approval?"""
    return _review_choices(model)[0] or frozenset()


def _review_choices(
    model: ReviewDecisionModel | QueueApprovalValues,
) -> tuple[frozenset[str] | None, str | None]:
    if model.review_choices_json is None or model.origin == "full_auto":
        return None, None
    value = json.loads(model.review_choices_json)
    return frozenset(value["keep"]), value["date"]


def _new_review_decision(
    *,
    batch_id: str,
    inventory: InventoryRecordModel,
    selected: IdentificationCandidateModel,
    decision: Literal["approved", "kept_unresolved"],
    reason: str | None,
    decided_at: datetime,
    origin: Literal["manual", "full_auto"],
    values: ReviewDecisionValues | None = None,
    genres: GenrePolicy | None = None,
    kept_release: bool = False,
    plain_punctuation: bool = False,
    preserve_recorded_values: bool = False,
) -> ReviewDecisionModel:
    if kept_release and (decision != "approved" or values is None):
        raise ValueError("A kept-release decision is an approval with its kept values.")
    if values is not None and values.keep_current_release_fields and origin != "manual":
        raise ValueError("Release-field Keep choices need a manual Review approval.")
    if decision == "approved" and values is not None and not preserve_recorded_values:
        values = _with_repaired_kept_text(inventory, values)
        if plain_punctuation and not carries_exact_values(selected.provider):
            # 0.8.37 (part LA): every route records research's typographic marks in a
            # title or an album as plain ASCII marks unless the file uses them; a reviewer's own
            # values and a written twin's are recorded exactly.
            values = replace(
                values,
                title=(
                    values.title
                    if "title" in values.keep_current_text_fields
                    else with_plain_punctuation(inventory.title, values.title) or values.title
                ),
                album=(
                    values.album
                    if "album" in values.keep_current_text_fields
                    else with_plain_punctuation(inventory.album, values.album)
                ),
            )
    # 0.8.21, ruling (dm): a decision never records a junk genre; with no genre of
    # its own a candidate keeps the file's real genre (never its junk one).
    policy = genres or GenrePolicy()
    genre = (
        policy.carried(selected.genre, inventory.genre)
        if values is None
        else policy.written(values.genre)
    )
    return ReviewDecisionModel(
        id=str(uuid.uuid4()),
        batch_id=batch_id,
        inventory_record_id=inventory.id,
        candidate_id=selected.id,
        path=inventory.path,
        decision=decision,
        reason=reason,
        # 0.8.x (unreleased; part C): an automatic approval that kept the file's album is
        # recorded as what it is (KEPT_RELEASE_PROVIDER), never as the candidate's own values.
        provider=KEPT_RELEASE_PROVIDER if kept_release else selected.provider,
        provider_recording_id=selected.provider_recording_id,
        provider_release_id=selected.provider_release_id,
        proposed_title=selected.title if values is None else values.title,
        proposed_artist=selected.artist if values is None else values.artist,
        proposed_album=(selected.album or inventory.album) if values is None else values.album,
        proposed_date=(
            selected.original_release_date or selected.release_date or inventory.date
            if values is None
            else values.date
        ),
        proposed_genre=genre,
        proposed_composer=selected.composer if values is None else values.composer,
        proposed_producer=selected.producer if values is None else values.producer,
        proposed_publisher=selected.publisher if values is None else values.publisher,
        keep_current_filename=False if values is None else values.keep_current_filename,
        kept_release_values_json=json.dumps(
            {} if values is None else _kept_values_for(inventory, values)
        ),
        review_choices_json=(
            None
            if decision != "approved" or origin == "full_auto" or values is None
            else json.dumps(
                {
                    "keep": sorted(values.keep_current_text_fields),
                    "date": (
                        values.date
                        if "date" in values.keep_current_text_fields
                        or values.date_choice == values.date
                        else None
                    ),
                }
            )
        ),
        confidence_score=selected.confidence_score,
        decided_at=decided_at,
        origin=origin,
    )


def _records_kept_release(
    origin: Literal["manual", "full_auto"],
    selected: IdentificationCandidateModel,
    kept_release_candidates: frozenset[str],
) -> bool:
    """Whether an approval of ``selected`` is recorded as ``kept-release`` (0.8.x, part C): an
    automatic approval the caller named as keeping the file's album. A reviewer's Keep current
    stays the reviewer's own approval; exact values (a reviewer's, a written twin's) are never
    a kept release."""

    return (
        origin == "full_auto"
        and selected.id in kept_release_candidates
        and not carries_exact_values(selected.provider)
    )


# 0.7.25: the Review row's note for fields suggested in the file's own spelling.
FILE_SPELLING_KEPT_PHRASE = "Keeps the file's spelling"


def file_spelling_kept_phrase(kept: list[tuple[str, str, str]]) -> str | None:
    """'Keeps the file's spelling of album "Yael Naïm" (research drops its diacritics).'

    ``kept`` holds (field, the file's value, what research drops: "diacritics",
    "punctuation" or "capitals, spaces or punctuation"). 0.7.26: 'Keeps the file's spelling of
    artist ".38 Special" (research drops its punctuation).' 0.7.32: 'Keeps the file's spelling
    of title "Exhale (Shoop Shoop)" (research drops its capitals, spaces or punctuation).'
    """

    if not kept:
        return None
    named = " and ".join(f'{name} "{value}"' for name, value, _dropped in kept)
    dropped = " and ".join(sorted({dropped for _name, _value, dropped in kept}))
    return f"{FILE_SPELLING_KEPT_PHRASE} of {named} (research drops its {dropped})."


def _kept_values_for(
    inventory: InventoryRecordModel, values: ReviewDecisionValues
) -> KeptReleaseValues:
    fields = values.keep_current_release_fields
    result: KeptReleaseValues = {}
    if "album_artist" in fields:
        result["album_artist"] = inventory.album_artist
    if "track" in fields:
        result["track_number"], result["track_total"] = normalize_position(
            inventory.track_number, inventory.track_total
        )
    if "disc" in fields:
        result["disc_number"], result["disc_total"] = normalize_position(
            inventory.disc_number, inventory.disc_total
        )
    return result


def _kept_release_values(model: ReviewDecisionModel | QueueApprovalValues) -> KeptReleaseValues:
    return cast(KeptReleaseValues, json.loads(model.kept_release_values_json))


def _with_repaired_kept_text(
    inventory: InventoryRecordModel, values: ReviewDecisionValues
) -> ReviewDecisionValues:
    """Carry a spelling correction for an unchanged tag when the owner left it open.

    An explicit Keep choice or field policy retains the exact file value. Supplied changes
    and approvals that would otherwise leave the file alone also retain their exact values.
    """

    writes = any(
        (
            describe_difference(inventory.title, values.title) != "same",
            describe_difference(inventory.artist, values.artist) != "same",
            describe_difference(inventory.album_artist, values.artist) != "same",
            describe_difference(inventory.album, values.album) != "same",
            *(
                bool(approved) and describe_difference(current, approved) != "same"
                for current, approved in (
                    (inventory.date, values.date),
                    (inventory.genre, values.genre),
                    (inventory.composer, values.composer),
                    (inventory.producer, values.producer),
                    (inventory.publisher, values.publisher),
                )
            ),
        )
    )
    if not writes:
        return values

    def repaired(field: str, current: str | None, approved: str | None) -> str | None:
        if approved and approved == current and field not in values.keep_current_text_fields:
            return repair_lookalike_punctuation(approved)
        return approved

    return replace(
        values,
        title=repaired("title", inventory.title, values.title) or values.title,
        artist=repaired("artist", inventory.artist, values.artist) or values.artist,
        album=repaired("album", inventory.album, values.album),
    )


def _protect_automatic_fields(
    decision: ReviewDecisionRecord, song: InventoryRecordModel, edits: OwnEdits
) -> ReviewDecisionRecord:
    """Restrict an automatic plan to the still-current choices in the edit journal.

    Automatic decisions cannot claim a manual release-field approval. Retain these
    values when planning, before binding the normal exact execution snapshot.
    """
    if not edits or decision.origin != "full_auto":
        return decision
    fields = frozenset(dict(edits))
    release: KeptReleaseValues = {}
    if "album_artist" in fields:
        release["album_artist"] = song.album_artist
    if "track" in fields:
        release["track_number"], release["track_total"] = normalize_position(
            song.track_number, song.track_total
        )
    if "disc" in fields:
        release["disc_number"], release["disc_total"] = normalize_position(
            song.disc_number, song.disc_total
        )
    return replace(
        decision, kept_release_values=release, keep_current_text_fields=fields - RELEASE_KEEP_FIELDS
    )


def _review_decision_record(model: ReviewDecisionModel) -> ReviewDecisionRecord:
    decision: Literal["approved", "kept_unresolved"]
    if model.decision == "approved":
        decision = "approved"
    elif model.decision == "kept_unresolved":
        decision = "kept_unresolved"
    else:
        raise ValueError("Persisted Review decision has an unsupported value.")
    origin: Literal["manual", "full_auto", "inbox"]
    # Historical Inbox receipts predate explicit automatic origin. Their provider is definitive.
    origin = (
        "inbox"
        if model.provider == INBOX_WRITE_PROVIDER
        else ("full_auto" if model.origin == "full_auto" else "manual")
    )
    kept_fields, date_choice = _review_choices(model)
    return ReviewDecisionRecord(
        id=model.id,
        batch_id=model.batch_id,
        inventory_record_id=model.inventory_record_id,
        candidate_id=model.candidate_id,
        path=Path(model.path),
        decision=decision,
        reason=model.reason,
        provider=model.provider,
        provider_recording_id=model.provider_recording_id,
        provider_release_id=model.provider_release_id,
        proposed_title=model.proposed_title,
        proposed_artist=model.proposed_artist,
        proposed_album=model.proposed_album,
        confidence_score=model.confidence_score,
        decided_at=_as_utc(model.decided_at),
        origin=origin,
        proposed_date=model.proposed_date,
        proposed_genre=model.proposed_genre,
        proposed_composer=model.proposed_composer,
        proposed_producer=model.proposed_producer,
        proposed_publisher=model.proposed_publisher,
        keep_current_filename=model.keep_current_filename,
        kept_release_values=_kept_release_values(model),
        keep_current_text_fields=kept_fields,
        date_choice=date_choice,
    )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _musicbrainz_id(value: str | None) -> str | None:
    """A canonical MusicBrainz UUID, or ``None`` for any other provider identifier."""

    if not value:
        return None
    try:
        return str(uuid.UUID(value)) if len(value) == 36 else None
    except ValueError:
        return None


# -- 0.7.96 part B: cleared fields (migration 0077) ----------------------------------


def record_decision_clears(
    session: Session, decision_id: str, fields: Sequence[str], *, recorded_at: datetime
) -> None:
    """Bind the fields a values decision clears to it (append-only; the guard of migration 0077
    refuses an unsorted or unknown list)."""

    from beatneat.domain.cleared_fields import clears_document, normalize_clear

    names = normalize_clear(fields)
    if not names:
        return
    session.execute(
        text(
            "INSERT INTO review_decision_clears (decision_id, fields_document, recorded_at) "
            "VALUES (:decision_id, :fields, :recorded_at)"
        ),
        {"decision_id": decision_id, "fields": clears_document(names), "recorded_at": recorded_at},
    )


def decision_clears(session: Session, decision_id: str) -> tuple[str, ...]:
    """The fields a decision clears (empty: none)."""

    from beatneat.domain.cleared_fields import parse_clears_document

    row = session.execute(
        text("SELECT fields_document FROM review_decision_clears WHERE decision_id = :id"),
        {"id": decision_id},
    ).first()
    return () if row is None else parse_clears_document(str(row[0]))


def decision_clears_for(
    session: Session, decision_ids: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    """The cleared fields of several decisions (those that clear any)."""

    from beatneat.domain.cleared_fields import parse_clears_document

    if not decision_ids:
        return {}
    rows = session.execute(
        text(
            "SELECT cleared.decision_id, cleared.fields_document FROM json_each(:ids) AS wanted "
            "CROSS JOIN review_decision_clears AS cleared "
            "INDEXED BY sqlite_autoindex_review_decision_clears_1 "
            "ON cleared.decision_id = wanted.value"
        ),
        {"ids": json.dumps(list(dict.fromkeys(decision_ids)))},
    )
    return {
        str(decision_id): parse_clears_document(str(document)) for decision_id, document in rows
    }


def _active_evidence_model(session: Session) -> Any:
    """The active evidence confidence model (``evidence_confidence_refit.active_model``); the
    shipped one if it cannot be read (the confidence is advice; storing the candidate is not)."""

    from beatneat.application.evidence_confidence_refit import active_model

    try:
        return active_model(session)
    except Exception:
        return None
