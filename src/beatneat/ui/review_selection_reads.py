"""What the selected Review row needs from the database and the file, read in one go (0.8.33).

Selecting a Review row read, on the GUI thread, the row's candidates, the shown candidate's
dossier, structured why and approval, the library roots (for the target path), the file's tags
and its embedded cover over the network share, and the selected tracks' reviewer decisions:
3-4 s per click on production, 28 s when the genre counts were read again.
:func:`read_review_selection` reads all of it for one row; the desktop application calls it on a
worker
(``ReviewSelectionController``, a generation drops a superseded row's result) and tests and
embedders on the GUI thread. Nothing here writes, and no widget is touched: the cover is decoded
into a ``QImage``, which a worker may make.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from mutagen import MutagenError
from PySide6.QtCore import QSize, Qt

from beatneat.application.ai_evidence import TrackAiEvidence, evidence_for_path
from beatneat.application.why_builder import parsed_record
from beatneat.audio.id3_reader import ID3Metadata
from beatneat.audio.media import inspect_media, read_media_embedded_front_cover
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.recognition_repository import RecognitionRepository
from beatneat.db.repositories import RootRepository
from beatneat.db.review_repository import IdentificationReviewRepository, review_candidate_keys
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository
from beatneat.db.undone_applies import newest_apply
from beatneat.ui.image_decode import decode_image
from beatneat.ui.review_records import (
    CurrentCoverRead,
    ReviewCandidateDetails,
    ReviewRowIdentity,
    ReviewSelectionLoad,
)
from beatneat.ui.review_selection_facts import SelectedReviewPaths

# Leave room for the frame on both thumbnail labels.
COVER_TILE_SIZE = 120
COVER_PREVIEW_SIZE = QSize(COVER_TILE_SIZE - 8, COVER_TILE_SIZE - 8)
# Reviewer decisions of at most this many selected tracks are listed (the panel's bound).
DECISION_TRACKS = 256

type DecisionReader = Callable[[Sequence[Path]], Mapping[str, Any]]


def read_candidate_details(
    repository: IdentificationReviewRepository,
    path: Path,
    candidate_id: str,
    *,
    confidence_threshold: int = 95,
    calibrated_meters: bool = False,
) -> ReviewCandidateDetails:
    """The dossier, structured why and approval of one candidate of the row at ``path``."""

    dossier = repository.get_dossier(candidate_id)
    why = (
        repository.why_document(
            candidate_id,
            confidence_threshold=confidence_threshold,
            calibrated_meters=calibrated_meters,
        )
        if dossier is not None
        else None
    )
    try:
        approval = repository.get_approved_decision(path, candidate_id)
    except ValueError:
        # 0.8.14: the file moved between reading its candidates and reading its approval (a
        # write committed in between, as a standardized move does). Nothing is shown until the
        # queue is read again, as the 0.7.91 guard does for candidates.
        return ReviewCandidateDetails(candidate_id, None, None, None, stale=True)
    return ReviewCandidateDetails(candidate_id, dossier, why, approval)


def read_current_tags(path: Path) -> ID3Metadata | None:
    """The file's current tags, or None when it cannot be read (Review then shows the row's)."""

    try:
        return inspect_media(path).metadata
    except (MutagenError, OSError, ValueError):
        return None


def current_tags_or_row(tags: ID3Metadata | None, current_genre: str | None) -> ID3Metadata:
    """The tags Review keeps for the selection: the file's, or the row's genre alone."""

    if tags is not None:
        return tags
    return ID3Metadata(
        title=None,
        artists=(),
        album_artist=None,
        album=None,
        track_number=None,
        track_total=None,
        disc_number=None,
        disc_total=None,
        genre=current_genre,
    )


def read_current_cover(path: Path) -> CurrentCoverRead:
    """The file's embedded front cover, decoded and scaled for the preview."""

    try:
        artwork = read_media_embedded_front_cover(path)
    except (MutagenError, OSError, ValueError) as exc:
        return CurrentCoverRead(error=str(exc))
    if artwork is None:
        return CurrentCoverRead()
    # 0.8.65: decoded without the interpreter lock in Qt's image locks (ui/image_decode).
    image = decode_image(artwork.data)
    if image.isNull():
        return CurrentCoverRead(artwork=artwork)
    scaled = image.scaled(
        COVER_PREVIEW_SIZE,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return CurrentCoverRead(artwork=artwork, image=image, scaled=scaled)


def read_ai_evidence(
    session_factory: SessionFactory, path: str, cover: CurrentCoverRead
) -> TrackAiEvidence | None:
    """0.8.37 part AI: the track's stored AI research report and the reading of the cover
    just read (the database only; nothing is sent). None when it cannot be read."""

    picture = cover.artwork.data if cover.artwork is not None else None
    try:
        evidence = evidence_for_path(session_factory, path, picture)
    except Exception:  # a display read; Review keeps working without it
        return None
    return None if evidence.empty else evidence


def read_available_roots(session_factory: SessionFactory) -> tuple[Path, ...]:
    """The available library roots, absolute (the target path is placed under one)."""

    with session_factory() as session:
        return tuple(
            root.path.absolute() for root in RootRepository(session).list_roots() if root.available
        )


def read_review_selection(
    session_factory: SessionFactory,
    *,
    generation: int,
    path: str,
    candidate_id: str | None = None,
    waiting_rows: frozenset[ReviewRowIdentity] = frozenset(),
    decision_paths: Sequence[Path] = (),
    read_decisions: DecisionReader | None = None,
    confidence_threshold: int = 95,
    calibrated_meters: bool = False,
    settings: UserSettings | None = None,
) -> ReviewSelectionLoad:
    """Everything the proposal pane shows for the row at ``path`` (see the module).

    Recheck the list even for an explicit pick. An alternative belongs only to
    the proposal that headed the list when the reviewer picked it."""

    file_path = Path(path)
    details: ReviewCandidateDetails | None = None
    with session_factory() as session:
        repository = IdentificationReviewRepository(session, settings=settings)
        try:
            read_candidates = tuple(repository.list_current_candidates(file_path, limit=256))
        except ValueError:
            # Another window may have moved or restored the file.
            read_candidates = ()
        if len(read_candidates) > 1:
            # The queue excludes rejected releases when choosing its proposal.
            # The raw candidate list can still have one ahead of that proposal.
            rejected = (
                ReviewerDecisionRepository(session)
                .track(read_candidates[0].inventory_record_id)
                .rejected_release_ids
            )
            read_candidates = tuple(
                value
                for value in read_candidates
                if (value.provider_release_id or "").lower() not in rejected
            )
        # A higher-scoring alternative need not qualify as the queue proposal.
        # Read only the live key (a full row can count the library's genres).
        # The controller compares that first choice with the clicked row.
        changed = False
        if read_candidates:
            keys = review_candidate_keys((read_candidates[0].inventory_record_id,))
            # Two runless proposals can both have rank one. Neither can authorize a click.
            current = session.execute(keys.where(InventoryRecordModel.path == path).limit(2)).all()
            if len(current) != 1:
                changed = True
            else:
                _, winner, _ = current[0]
                read_candidates = tuple(sorted(read_candidates, key=lambda c: c.id != winner))
                changed = read_candidates[0].id != winner
        shown = candidate_id or (read_candidates[0].id if read_candidates else None)
        if shown is not None and not any(c.id == shown for c in read_candidates):
            changed = True
        # Only a waiting multi-row click needs the other proposals. Check them
        # in bounded batches on the reader, before any decision can start.
        if len(waiting_rows) > 1:
            ids = tuple(record for record, _, _ in waiting_rows)
            if len(set(ids)) != len(ids):
                changed = True
            for start in range(0, len(ids), 256):
                if changed:
                    break
                batch = ids[start : start + 256]
                # Ask for one extra key: a duplicate winner for a later song can
                # otherwise hide below a page limited to the number of songs.
                rows = session.execute(
                    review_candidate_keys(batch)
                    .add_columns(InventoryRecordModel.path)
                    .limit(len(batch) + 1)
                ).all()
                if len(rows) != len(batch) or any(
                    (record, current_path, choice) not in waiting_rows
                    for record, choice, _, current_path in rows
                ):
                    changed = True
        if shown is not None and not changed:
            details = read_candidate_details(
                repository,
                file_path,
                shown,
                confidence_threshold=confidence_threshold,
                calibrated_meters=calibrated_meters,
            )
        applied_operation = None
        matched_tags = None
        if details and details.dossier and details.dossier.candidate.status == "applied":
            applied_id = details.candidate_id
            latest = newest_apply(session, applied_id)
            if latest and not latest[1]:
                applied_operation = latest[0]
                saved = session.get(IdentificationCandidateModel, applied_id)
                if saved and saved.why_json and (record := parsed_record(saved.why_json)):
                    matched_tags = record[1]
        roots = tuple(
            root.path.absolute() for root in RootRepository(session).list_roots() if root.available
        )
        recognition_evidence = (
            RecognitionRepository(session).evidence_for_path(file_path)
            if details is not None and details.dossier is not None
            else None
        )
        album_artist_keeps = (
            repository.preview_album_artist_keeps(file_path, details.candidate_id)
            if details is not None and details.dossier is not None
            else {}
        )
        artist_spelling = (
            repository.preview_artist_spelling(file_path, details.candidate_id)
            if details is not None and details.dossier is not None
            else None
        )
    tags: ID3Metadata | None = None
    cover = CurrentCoverRead()
    ai_evidence: TrackAiEvidence | None = None
    if details is not None and details.dossier is not None:
        tags = read_current_tags(file_path)
        cover = read_current_cover(file_path)
        ai_evidence = read_ai_evidence(session_factory, path, cover)
    decisions: Mapping[str, Any] | None = None
    decisions_error: str | None = None
    wanted = tuple(decision_paths[:DECISION_TRACKS])
    if wanted and read_decisions is not None:
        try:
            decisions = read_decisions(wanted)
        except Exception as exc:  # a display read; Review keeps working without it
            decisions_error = str(exc)
    return ReviewSelectionLoad(
        generation=generation,
        matched_tags=matched_tags,
        applied_operation=applied_operation,
        path=path,
        candidates=read_candidates,
        selection_changed=changed,
        details=details,
        current_tags=tags,
        roots=roots,
        cover=cover,
        # 0.8.62: kept as given (a selection's paths, made on the GUI thread when read).
        decision_paths=(
            decision_paths
            if isinstance(decision_paths, SelectedReviewPaths)
            else tuple(decision_paths)
        ),
        decisions=decisions,
        decisions_error=decisions_error,
        ai_evidence=ai_evidence,
        recognition_evidence=recognition_evidence,
        album_artist_keeps=album_artist_keeps,
        artist_spelling=artist_spelling,
    )


__all__ = [
    "COVER_PREVIEW_SIZE",
    "DECISION_TRACKS",
    "DecisionReader",
    "current_tags_or_row",
    "read_ai_evidence",
    "read_available_roots",
    "read_candidate_details",
    "read_current_cover",
    "read_current_tags",
    "read_review_selection",
]
