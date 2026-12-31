"""Review's **Approve as is** (0.8.65): the file is right as it is, and nothing is written.

Before 0.8.65 Approve was disabled on a row that proposed nothing. This left about 170 rows
waiting in one queue. Approve as is records, in one transaction:

* a History approval of the shown proposal whose values are the file's current tags, with the
  file name, album artist and track and disc numbers kept (nothing for an Apply to write);
* a ``keep`` reviewer decision marked ``confirmed`` (``db/reviewer_decision_repository``): it
  holds the confirmed tags and goes stale when any of them changes;
* the confirmed close of the Review row: the track stays identified with its confidence, leaves
  Review and reads Up to date in the Library. A keep recorded by automation closes the row as
  unresolved instead, which is right for "leave this alone" and wrong for "this is correct".

Several selected tracks whose proposals change nothing are approved as they are in one go
(``approve_as_is_if_nothing_changes``): each one in its own
transaction, its Review row read again first, so a track whose proposal changes something by
then is left out and named instead.

Research leaves the track alone while the decision fits (the row's reason starts like a kept
row's, which ``application/library_processing`` already honours), and a later research run that
finds the decision still fitting closes its new proposals the same way. Once a confirmed tag
changes, the decision is stale: research runs again and its proposals return to Review.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.review_facets import changed_field_bits
from beatneat.application.review_queue_paths import review_item_path_change_kind
from beatneat.application.review_warnings import approval_warnings
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionTarget,
    ReviewDecisionValues,
)
from beatneat.db.reviewer_decision_repository import (
    CONFIRMED_AS_IS_NOTE,
    CONFIRMED_KEY,
    ReviewerDecisionRepository,
    close_as_confirmed,
    confirmed_tags,
)
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.review_release_fields import RELEASE_KEEP_FIELDS


def approve_as_is(
    session: Session, *, path: Path, candidate_id: str, check_file: bool = True
) -> str:
    """Record Approve as is for the proposal ``candidate_id`` of the track at ``path``, in
    ``session``'s transaction. Returns the keep decision's id.

    ``check_file``: refuse a file that changed since it was last scanned (its tags as the
    Library knows them are what gets confirmed). Raises ``ValueError`` with a plain sentence
    when the track cannot be approved as it is."""

    inventory = session.scalar(
        select(InventoryRecordModel).where(
            InventoryRecordModel.normalized_path == normalize_path(path)
        )
    )
    if inventory is None or inventory.status == "unavailable":
        raise ValueError("The track is no longer in the Library. Refresh Review.")
    if not (inventory.title or "").strip() or not (inventory.artist or "").strip():
        raise ValueError(
            "The file has no title or no artist in its tags, so it can't be approved as it is."
        )
    if check_file:
        _require_unchanged_since_scan(inventory)
    reviews = IdentificationReviewRepository(session)
    reviews.approve_candidates(
        (ReviewDecisionTarget(path=Path(inventory.path), candidate_id=candidate_id),),
        values_by_candidate={
            candidate_id: ReviewDecisionValues(
                title=str(inventory.title),
                artist=str(inventory.artist),
                album=inventory.album,
                date=inventory.date,
                genre=inventory.genre,
                composer=inventory.composer,
                producer=inventory.producer,
                publisher=inventory.publisher,
                keep_current_filename=True,
                keep_current_release_fields=RELEASE_KEEP_FIELDS,
            )
        },
    )
    decisions = ReviewerDecisionRepository(session)
    decision = decisions.record(
        inventory,
        kind="keep",
        note=CONFIRMED_AS_IS_NOTE,
        document={"kept": confirmed_tags(inventory), CONFIRMED_KEY: True},
    )
    run_id = inventory.current_identification_run_id
    candidates = session.scalars(
        select(IdentificationCandidateModel).where(
            IdentificationCandidateModel.inventory_record_id == inventory.id,
            IdentificationCandidateModel.identification_run_id.is_(None)
            if run_id is None
            else IdentificationCandidateModel.identification_run_id == run_id,
        )
    ).all()
    close_as_confirmed(inventory, candidates, decision)
    decisions.append_event(
        decision.id,
        "closed",
        reason="confirmed",
        message="The track's Review row was closed: approved as it is.",
        details={"identification_run_id": run_id, "candidate_id": candidate_id},
    )
    # The current cover stays too: a cover an earlier approval saved no longer waits.
    decisions.withdraw_approved_cover(
        int(inventory.id), message="The track was approved as it is; its current cover stays."
    )
    session.flush()
    return decision.id


def approve_as_is_if_nothing_changes(
    session: Session,
    *,
    path: Path,
    candidate_id: str,
    settings: UserSettings,
    available_roots: tuple[Path, ...],
) -> str:
    """Approve one of several unchanged tracks as is in
    ``session``'s transaction. Returns the keep decision's id.

    The track's Review row is read again first: it must still wait for a decision on
    ``candidate_id``, and that proposal must change no tag, file name or folder, as Review shows
    it (``settings`` and ``available_roots``: the naming settings and library folders Review
    draws its rows with). Raises ``ValueError`` with a plain sentence otherwise, and for every
    refusal of ``approve_as_is``, so the track is left out and named."""

    item = IdentificationReviewRepository(session, settings=settings).get_queue_item(path)
    if (
        item is None
        or item.decision_state != ReviewState.REQUIRED.value
        or item.top_candidate_id != candidate_id
    ):
        raise ValueError("It no longer waits in Review with the proposal shown. Refresh Review.")
    if warnings := approval_warnings(item):
        raise ValueError(" ".join(warnings))
    if changed_field_bits(item) or (
        review_item_path_change_kind(item, settings=settings, available_roots=available_roots)
        != "none"
    ):
        raise ValueError("Its proposal changes something now. Approve it on its own.")
    return approve_as_is(session, path=path, candidate_id=candidate_id)


def _require_unchanged_since_scan(inventory: InventoryRecordModel) -> None:
    try:
        stat = Path(inventory.path).stat()
    except OSError as exc:
        raise ValueError("The track's file is not available. Rescan it first.") from exc
    if stat.st_size != inventory.size_bytes or stat.st_mtime_ns != inventory.modified_time_ns:
        raise ValueError(
            "The file changed since it was last scanned. Rescan it before approving it as it is."
        )


__all__ = ["approve_as_is", "approve_as_is_if_nothing_changes"]
