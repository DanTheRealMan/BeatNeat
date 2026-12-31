"""Exact, read-only Review approval previews and confirmed atomic approval batches."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from beatneat.application.metadata_mutation import capture_source_identity
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.review_warnings import approval_warnings
from beatneat.application.source_revision import (
    Revision,
    SourceChangedError,
    source_revision,
)
from beatneat.audio.id3_reader import InspectionResult
from beatneat.audio.media import inspect_media
from beatneat.automation.standing_decision_contract import standing_candidate_digest
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionRecord,
    ReviewDecisionTarget,
    ReviewDecisionValues,
    decision_clears_for,
)
from beatneat.domain.identification import CandidateRecord
from beatneat.domain.pipeline import ReviewState

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService


class ApprovalBatchTrack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Path
    candidate_id: str = Field(min_length=1, max_length=128)
    needs_approval: StrictBool
    lock_filename: StrictBool = False
    lock_title: StrictBool = False
    lock_artist: StrictBool = False
    lock_album: StrictBool = False
    lock_date: StrictBool = False
    lock_genre: StrictBool = False
    lock_composer: StrictBool = False
    lock_producer: StrictBool = False
    lock_publisher: StrictBool = False
    lock_album_artist: StrictBool = False
    lock_track: StrictBool = False
    lock_disc: StrictBool = False
    keep_genres: list[str] | None = Field(default=None, max_length=64)
    date_choice: str | None = Field(default=None, min_length=1, max_length=64)

    def approval_options(self) -> dict[str, Any]:
        return self.model_dump(exclude={"path", "candidate_id", "needs_approval"})


class ApprovalBatchPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selections: list[ApprovalBatchTrack] = Field(min_length=1)


class ApprovalBatchRecord(ApprovalBatchPreview):
    confirmation_id: str = Field(pattern=r"^[0-9a-f]{64}$")


_APPROVED_FIELDS = (
    "title",
    "artist",
    "album",
    "date",
    "genre",
    "composer",
    "producer",
    "publisher",
)


def _recorded_values(approval: ReviewDecisionRecord) -> dict[str, object]:
    return {
        **{field: getattr(approval, f"proposed_{field}") for field in _APPROVED_FIELDS},
        **approval.kept_release_values,
        "keep_current_filename": approval.keep_current_filename,
    }


@dataclass(frozen=True, slots=True)
class _SourceRead:
    identity: SourceIdentity
    media: InspectionResult
    revision: Revision


def _file_revision(path: Path) -> Revision:
    try:
        return source_revision(path)
    except SourceChangedError as error:
        raise ValueError("A selected track changed. Preview approval again.") from error


@dataclass(frozen=True, slots=True)
class _SelectedProposal:
    path: Path
    selection: ApprovalBatchTrack
    inventory_id: int
    candidate: CandidateRecord


def _selected_proposals(
    session: Session,
    repository: IdentificationReviewRepository,
    selections: Sequence[ApprovalBatchTrack],
) -> tuple[_SelectedProposal, ...]:
    paths = tuple(selection.path.expanduser().absolute() for selection in selections)
    if len({normalize_path(path) for path in paths}) != len(paths):
        raise ValueError("Select each track at most once.")
    inventory = InventoryRepository(session)
    proposals = []
    for selection, path in zip(selections, paths, strict=True):
        record = inventory.get_by_path(path)
        state = ReviewState.REQUIRED if selection.needs_approval else ReviewState.APPROVED
        if record is None or record.review_state != state.value:
            raise ValueError("The selected Review state changed. Review the current proposal.")
        candidate = next(
            (
                each
                for each in repository.list_current_candidates(path, limit=256)
                if each.id == selection.candidate_id
            ),
            None,
        )
        if candidate is None:
            raise ValueError("The selected Review proposal changed. Review it again.")
        if len(selections) > 1 and selection.needs_approval:
            item = repository.get_queue_item(path)
            if (
                item is None
                or item.top_candidate_id != candidate.id
                or approval_warnings(item)
                or item.apply_undone
            ):
                raise ValueError("Review this track on its own before approving it.")
        proposals.append(_SelectedProposal(path, selection, record.id, candidate))
    return tuple(proposals)


def _read_sources(proposals: Sequence[_SelectedProposal]) -> tuple[_SourceRead, ...]:
    sources = []
    for proposal in proposals:
        path = proposal.path
        revision = _file_revision(path)
        identity = capture_source_identity(path)
        media = inspect_media(path)
        if (
            media.status == "error"
            or capture_source_identity(path) != identity
            or _file_revision(path) != revision
        ):
            raise ValueError("A selected track could not be read unchanged. Review it again.")
        sources.append(_SourceRead(identity, media, revision))
    return tuple(sources)


def _require_current_sources(sources: Sequence[_SourceRead]) -> None:
    if any(_file_revision(source.identity.path) != source.revision for source in sources):
        raise ValueError("A selected track changed. Preview approval again.")


@dataclass(frozen=True, slots=True)
class _ApprovalItem:
    values: ReviewDecisionValues | None
    current: dict[str, object]
    proposed: dict[str, object]
    snapshot: dict[str, Any]


class ReviewApprovalBatch:
    def __init__(self, service: AutomationService) -> None:
        self._service = service

    def preview(self, request: ApprovalBatchPreview) -> dict[str, Any]:
        with (
            self._service.session_factory() as session,
            self._service._batch_settings(session=session) as settings,
        ):
            repository = IdentificationReviewRepository(session, settings=settings)
            proposals = _selected_proposals(session, repository, request.selections)
            sources = _read_sources(proposals)
            items = self._items(repository, proposals, sources)
        preview_id = self._confirmation(request.selections, items)
        return {
            "preview_id": preview_id,
            "confirmation_id": preview_id,
            "items": [
                {
                    "path": str(source.identity.path),
                    "candidate_id": selection.candidate_id,
                    "needs_approval": selection.needs_approval,
                    "current": item.current,
                    "approved": item.proposed,
                    "cleared": item.snapshot["cleared"],
                }
                for item, selection, source in zip(items, request.selections, sources, strict=True)
            ],
            "media_changed": False,
        }

    def record(self, request: ApprovalBatchRecord) -> dict[str, Any]:
        if not any(selection.needs_approval for selection in request.selections):
            raise ValueError("Select at least one pending Review proposal to approve.")
        with self._service.session_factory() as session:
            repository = IdentificationReviewRepository(session)
            proposals = _selected_proposals(session, repository, request.selections)
        # Read only registered sources and leave hashing and tag inspection outside the writer.
        sources = _read_sources(proposals)
        decisions = []
        with self._service.session_factory.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            _require_current_sources(sources)
            with self._service._batch_settings(session=session) as settings:
                repository = IdentificationReviewRepository(session, settings=settings)
                proposals = _selected_proposals(session, repository, request.selections)
                items = self._items(repository, proposals, sources)
            if request.confirmation_id != self._confirmation(request.selections, items):
                raise ValueError("The reviewed proposal or file changed. Preview approval again.")
            targets = tuple(
                ReviewDecisionTarget(source.identity.path, selection.candidate_id)
                for selection, source in zip(request.selections, sources, strict=True)
            )
            pending = {
                target: item.values
                for target, item in zip(targets, items, strict=True)
                if item.values is not None
            }
            # Recheck the one whole confirmation above, then keep the repository's
            # bounded decisions and SQLite membership tests in this same transaction.
            pending_targets = tuple(pending)
            for start in range(0, len(pending_targets), 500):
                batch = pending_targets[start : start + 500]
                repository.approve_candidates(
                    batch, values_by_candidate={t.candidate_id: pending[t] for t in batch}
                )
            approvals = {}
            clears = {}
            for start in range(0, len(targets), 500):
                saved = repository.get_approved_decisions(targets[start : start + 500])
                approvals.update(saved)
                clears.update(decision_clears_for(session, [a.id for a in saved.values()]))
            for item, selection, source in zip(items, request.selections, sources, strict=True):
                identity = source.identity
                recorded = approvals.get(selection.candidate_id)
                if (
                    recorded is None
                    or (
                        not selection.needs_approval and recorded.id != item.snapshot["approval_id"]
                    )
                    or _recorded_values(recorded) != item.proposed
                    or clears.get(recorded.id, ()) != item.snapshot["cleared"]
                ):
                    raise ValueError("The reviewed approval or file changed. Preview it again.")
                decisions.append(
                    {
                        "path": str(identity.path),
                        "candidate_id": selection.candidate_id,
                        "approval_id": recorded.id,
                        "size_bytes": identity.size_bytes,
                        "modified_time_ns": identity.modified_time_ns,
                        "sha256": identity.sha256_hex,
                    }
                )
            _require_current_sources(sources)
        return {"approvals": decisions, "media_changed": False}

    def _items(
        self,
        repository: IdentificationReviewRepository,
        proposals: Sequence[_SelectedProposal],
        sources: Sequence[_SourceRead],
    ) -> list[_ApprovalItem]:
        items = []
        genres = None
        for proposal, source in zip(proposals, sources, strict=True):
            identity, media = source.identity, source.media
            path, selection, candidate = proposal.path, proposal.selection, proposal.candidate
            approval = None
            values: ReviewDecisionValues | None = None
            cleared: tuple[str, ...] = ()
            if selection.needs_approval:
                if genres is None:
                    genres = self._service._genre_policy()
                if not candidate.album and not selection.lock_album:
                    # Review shows the track's current album when research supplies no album.
                    selection = selection.model_copy(update={"lock_album": True})
                values = self._service._preview_exact_approval_values(
                    path, media, candidate, selection, genres=genres
                )
                proposed = _recorded_values(
                    repository.preview_approval(path, selection.candidate_id, values)
                )
            else:
                if selection.date_choice is not None:
                    raise ValueError("Choose the date when approving the proposal.")
                approval = repository.get_approved_decision(path, selection.candidate_id)
                if approval is None:
                    raise ValueError(
                        "The selected approval is no longer current. Review the track again."
                    )
                proposed = _recorded_values(approval)
                cleared = repository.decision_clears(approval.id)
            current = {
                field: getattr(media.metadata, field)
                for field in (
                    *(field for field in _APPROVED_FIELDS if field != "artist"),
                    "album_artist",
                    "track_number",
                    "track_total",
                    "disc_number",
                    "disc_total",
                )
            }
            current["artist"] = "; ".join(media.metadata.artists) or None
            current["genre"] = "; ".join(media.metadata.genres) or media.metadata.genre
            items.append(
                _ApprovalItem(
                    values,
                    current,
                    proposed,
                    {
                        "path": str(path),
                        "size": identity.size_bytes,
                        "mtime": identity.modified_time_ns,
                        "sha256": identity.sha256_hex,
                        "inventory_id": proposal.inventory_id,
                        "candidate_sha256": standing_candidate_digest(candidate),
                        "approval_id": approval.id if approval else None,
                        "values": proposed,
                        "cleared": cleared,
                    },
                ),
            )
        return items

    @staticmethod
    def _confirmation(
        selections: Sequence[ApprovalBatchTrack], items: Sequence[_ApprovalItem]
    ) -> str:
        # Same canonical array as before, without a second copy of the entire plan.
        digest = hashlib.sha256(b"exact Review approval:[")
        for index, (request, item) in enumerate(zip(selections, items, strict=True)):
            if index:
                digest.update(b",")
            digest.update(
                json.dumps(
                    [request.model_dump(mode="json"), item.snapshot],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode()
            )
        digest.update(b"]")
        return digest.hexdigest()
