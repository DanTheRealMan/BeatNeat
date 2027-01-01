"""Covers saved by an approval in Review (0.8.65).

Before 0.8.65 the desktop's Approve kept the chosen cover in the window's memory only: a restart,
a reload or a Bulk Apply lost it, and an approved row whose tags needed no change read "Up to
date". Approve now saves the choice with the approval:

* the picture's bytes go to the reviewed-cover store (``application/reviewed_cover_store``), named
  by their SHA-256, whatever the Full Auto setting for that store says: an approval needs them;
* a ``cover`` reviewer decision (``db/reviewer_decision_repository``) names the picture (its source
  address and SHA-256), the approved proposal (``approved_with``) and what the reviewer saw
  (``picture``: size, dimensions, source), in the approval's own database transaction.

Every Apply of that proposal embeds the saved cover through the artwork transaction (verified
backup, journal, Undo); the write then settles the decision (``settle_embedded``), so it no longer
waits. Undoing the approval revokes it (``IdentificationReviewRepository.withdraw_approval``).

0.8.65 verification: a saved cover is **owed** (its tags were applied, its picture not yet) only
while the file is that Apply's result: once the newest Apply of the approval is undone, the cover
stays saved for the song and nothing writes it (``covers_waiting_after_apply``): an undone Apply
has no next Apply, so only a new approval that chooses the cover uses it
(``kept_after_undo_sentence``, the one text every place says). Whether an Apply's confirmation
listed it, and whether a late picture may still be saved, is kept by
``application/saved_cover_marks``.

Nothing here writes a media file or asks a provider.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Final, cast

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from beatneat.application.artwork_mutation import ArtworkMutationError, ArtworkProvenance
from beatneat.application.backup_policy import requires_review_backup
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationReceipt,
    receipt_from_event,
)
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.reviewed_cover_store import ReviewedCoverStore
from beatneat.application.saved_cover_marks import (
    late_picture_allowed,
    record_kept_current,
    record_saved,
    release,
    seal_of,
    unseal,
)
from beatneat.application.saved_cover_marks import (
    seal as seal_cover,
)
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.file_transaction_repository import _event as journal_event
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.models import (
    FileTransactionEventModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
)
from beatneat.db.reviewer_decision_repository import (
    APPROVED_WITH_KEY,
    PICTURE_KEY,
    ReviewerDecision,
    ReviewerDecisionRepository,
    approved_cover_candidate,
)
from beatneat.db.undone_applies import newest_apply
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.artwork_policy import REVIEWER_FILE_PROVIDER
from beatneat.providers.coverartarchive import CoverArtImage
from beatneat.providers.reviewer_artwork import file_url_path


@dataclass(frozen=True, slots=True)
class SavedCover:
    """One cover an approval saved, as its decision records it. ``size_bytes`` and
    ``modified_time_ns``: the file as the Library last recorded it (after an Apply, as the
    Apply left it), which the write checks first (0.8.65 review)."""

    decision_id: str
    inventory_record_id: int
    path: Path
    candidate_id: str
    sha256: str
    picture: Mapping[str, Any]
    size_bytes: int | None = None
    modified_time_ns: int | None = None
    # The Apply that applied its tags (0.8.65 verification: when owed, the newest committed Apply
    # of its approval; a cover the desktop confirmed at an Apply's click names that Apply from
    # the click on, so the two are the same Apply once it has committed). ``sealed``: that
    # Apply's confirmation listed this picture (the server's seal, or the desktop's
    # confirmation at that Apply's click); only then may a start-up catch-up write it.
    # ``sealed_file`` (0.8.65 second verification): the file exactly as that Apply left it (its
    # journal's result), the only file a sealed cover is written into.
    apply_operation_id: str | None = None
    sealed: bool = False
    sealed_file: SourceIdentity | None = None
    # An explicit Apply carries its backup choice even if the cover waits for a later start.
    # A missing choice on a sealed cover predates this field and keeps the backup.
    backup_retained: bool | None = None
    # When the cover was saved: a cover write before it was another choice's.
    saved_at: datetime | None = None

    @property
    def backup_promised(self) -> bool:
        """A later manual confirmation may increase protection but cannot withdraw it."""
        return self.backup_retained is True or (self.sealed and self.backup_retained is None)

    @property
    def byte_count(self) -> int | None:
        value = self.picture.get("bytes")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def image(self) -> CoverArtImage:
        """The picture as a cover candidate's image, for Review's cover gallery."""

        picture = self.picture
        types = tuple(str(item) for item in picture.get("types") or ("Front",))
        return CoverArtImage(
            image_id=int(picture.get("image_id") or 0),
            image_url=str(picture.get("image_url") or ""),
            thumbnail_urls=(),
            types=types,
            front=bool(picture.get("front", True)),
            back=bool(picture.get("back", False)),
            approved=bool(picture.get("approved", True)),
            comment=None,
            provider_key=str(picture.get("provider_key") or "coverartarchive"),  # type: ignore[arg-type]
            provider_name=str(picture.get("provider_name") or "Saved cover"),
            provider_url=_text_or_none(picture.get("provider_url")),
        )

    def provenance(self) -> ArtworkProvenance:
        """The saved picture's source identity, bound to the approved proposal."""

        picture = self.picture
        image_url = str(picture.get("image_url") or "")
        return ArtworkProvenance(
            provider_key=str(picture.get("provider_key") or ""),
            provider_name=str(picture.get("provider_name") or ""),
            candidate_id=str(picture.get("image_id") or "0"),
            context_id=self.candidate_id,
            release_id=self.candidate_id,
            selection_reason="manual",
            expected_url=image_url,
            final_url=str(picture.get("final_url") or image_url),
            payload_sha256=self.sha256,
            provider_url=_text_or_none(picture.get("provider_url")),
        )


def cover_document(image: CoverArtImage, payload: ArtworkImageBytes) -> dict[str, Any]:
    """The durable form of a chosen cover (what every cover decision's ``cover`` holds): a
    provider's picture by its address and SHA-256, a reviewer's own image file by its path."""

    digest = hashlib.sha256(payload.data).hexdigest()
    if image.provider_key == REVIEWER_FILE_PROVIDER:
        return {"image_path": str(file_url_path(image.image_url)), "sha256": digest}
    return {"image_url": image.image_url, "sha256": digest, "provider_key": image.provider_key}


def picture_document(image: CoverArtImage, payload: ArtworkImageBytes) -> dict[str, Any]:
    """What the reviewer saw and where it came from: enough to show the cover again, state its
    size and write it without asking its source a second time."""

    return {
        "bytes": len(payload.data),
        "width": payload.width,
        "height": payload.height,
        "content_type": payload.content_type,
        "image_id": image.image_id,
        "image_url": image.image_url,
        "final_url": payload.final_url or payload.url,
        "provider_key": image.provider_key,
        "provider_name": image.provider_name,
        "provider_url": image.provider_url,
        "types": list(image.types),
        "front": image.front,
        "back": image.back,
        "approved": image.approved,
    }


CHOSEN_COVER_NOT_KEPT: Final = (
    "The chosen cover's picture is not kept on this computer. Choose the cover again."
)


def chosen_cover_document(image: CoverArtImage, payload: ArtworkImageBytes) -> dict[str, Any]:
    """The chosen cover as a desktop that doesn't hold writing sends it with its approval
    (0.8.65 review): what the reviewer saw (``picture_document``) and the SHA-256 of the
    picture it kept in the reviewed-cover store (``keep_picture``) beside the database."""

    return {**picture_document(image, payload), "sha256": hashlib.sha256(payload.data).hexdigest()}


def chosen_cover_from_store(
    store: ReviewedCoverStore, cover: Mapping[str, Any]
) -> tuple[CoverArtImage, ArtworkImageBytes]:
    """The cover a ``chosen_cover_document`` names, with its picture from the store. Refused
    (ValueError) when the store has no exact copy of those bytes, or the document is not one."""

    digest = str(cover.get("sha256") or "").lower()
    stored = store.for_pin(digest)
    if stored is None or stored.sha256 != digest:
        raise ValueError(CHOSEN_COVER_NOT_KEPT)
    image_url = str(cover.get("image_url") or stored.image.url)
    try:
        types = cover.get("types") or ()
        image = CoverArtImage(
            image_id=int(cover.get("image_id") or 0),
            image_url=image_url,
            thumbnail_urls=(),
            types=tuple(str(kind) for kind in types),
            front=bool(cover.get("front", True)),
            back=bool(cover.get("back", False)),
            approved=bool(cover.get("approved", False)),
            comment=None,
            provider_key=cast(Any, str(cover.get("provider_key") or "coverartarchive")),
            provider_name=str(cover.get("provider_name") or ""),
            provider_url=_text_or_none(cover.get("provider_url")),
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("The chosen cover is not a cover document.") from exc
    payload = ArtworkImageBytes(
        url=image_url,
        content_type=stored.image.content_type,
        data=stored.image.data,
        width=stored.image.width,
        height=stored.image.height,
        final_url=str(cover.get("final_url") or image_url),
    )
    return image, payload


def keep_picture(
    store: ReviewedCoverStore, image: CoverArtImage, payload: ArtworkImageBytes
) -> str:
    """Keep the chosen picture's bytes in the reviewed-cover store; returns their SHA-256.

    Called before the approval's transaction: the store is content-addressed, so a picture kept
    for an approval that then fails is harmless."""

    digest = hashlib.sha256(payload.data).hexdigest()
    store.put(
        payload,
        pins=(digest,),
        provider_key=image.provider_key,
        source_url=image.image_url,
    )
    return digest


def save_approved_cover(
    session: Session,
    *,
    path: Path,
    candidate_id: str,
    image: CoverArtImage,
    payload: ArtworkImageBytes,
    apply_operation_id: str | None = None,
    backup_retained: bool | None = None,
) -> str:
    """Record the cover chosen with the approval of ``candidate_id`` in ``session`` (the
    approval's transaction). Returns the decision's id."""

    inventory = _inventory(session, path)
    if inventory is None:
        raise ValueError("The approved track is no longer in the Library.")
    decision = ReviewerDecisionRepository(session).record_approved_cover(
        inventory,
        candidate_id=candidate_id,
        cover=cover_document(image, payload),
        picture=picture_document(image, payload),
        apply_operation_id=apply_operation_id,
        backup_retained=backup_retained,
    )
    # The approval now has its picture: no other late picture is accepted for it.
    record_saved(session, candidate_id)
    return decision.id


@dataclass(frozen=True, slots=True)
class SavedAfterApproval:
    """A cover saved after its approval (``save_cover_after_approval``)."""

    decision_id: str
    # Its tags were applied meanwhile: the cover is owed now.
    applied: bool


def save_cover_after_approval(
    session: Session,
    *,
    path: Path,
    candidate_id: str,
    image: CoverArtImage,
    payload: ArtworkImageBytes,
) -> SavedAfterApproval | None:
    """Record the cover chosen with the approval of ``candidate_id`` once its picture arrived
    after the approval (0.8.65 review: the tags are approved at once). Only while that approval
    stands and nothing it said rules the picture out (0.8.65 verification,
    ``saved_cover_marks.late_picture_allowed``): for a proposal already applied, only the
    picture the approval recorded as pending. None otherwise (the approval was undone, replaced,
    approved again keeping the current cover or with another cover); nothing is recorded then.
    A track applied meanwhile has its cover owed, and only a person's confirmation (Write them
    now) writes it."""

    inventory = _inventory(session, path)
    candidate = session.get(IdentificationCandidateModel, candidate_id)
    if (
        inventory is None
        or candidate is None
        or candidate.inventory_record_id != inventory.id
        or candidate.status not in {"selected", "applied"}
        or not late_picture_allowed(
            session,
            candidate_id=candidate_id,
            image_url=image.image_url,
            applied=candidate.status == "applied",
        )
    ):
        return None
    decision_id = save_approved_cover(
        session, path=path, candidate_id=candidate_id, image=image, payload=payload
    )
    return SavedAfterApproval(decision_id, applied=candidate.status == "applied")


def save_confirmed_apply_cover(
    session: Session,
    store: ReviewedCoverStore,
    *,
    path: Path,
    candidate_id: str,
    payload: ArtworkImageBytes,
    provenance: ArtworkProvenance,
    operation_id: str,
    backup_retained: bool = True,
) -> None:
    """Save the explicit cover choice before its tag transaction can commit."""
    if hashlib.sha256(payload.data).hexdigest() != provenance.payload_sha256:
        raise ArtworkMutationError("The chosen picture changed. Choose the cover again.")
    image = CoverArtImage(
        image_id=int(provenance.candidate_id),
        image_url=provenance.expected_url,
        thumbnail_urls=(),
        types=("Front",),
        front=True,
        back=False,
        approved=True,
        comment=None,
        provider_key=provenance.provider_key,  # type: ignore[arg-type]
        provider_name=provenance.provider_name,
        provider_url=provenance.provider_url,
    )
    keep_picture(store, image, payload)
    save_approved_cover(
        session,
        path=path,
        candidate_id=candidate_id,
        image=image,
        payload=payload,
        apply_operation_id=operation_id,
        backup_retained=backup_retained,
    )


def confirmed_cover_source(
    store: FileTransactionEventStore, saved: SavedCover
) -> SourceIdentity | None:
    """The exact committed target still owed this explicitly confirmed cover."""
    if saved.apply_operation_id is None:
        return None
    events = store.load_transaction(saved.apply_operation_id)
    if not events or (
        events[-1].transaction_kind != "file_apply"
        or events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
    ):
        return None
    if any(
        event.event_type not in {"ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
        for event in store.undo_heads(saved.apply_operation_id)
    ):
        return None
    receipt = receipt_from_event(events[-1], verify_current_files=False)
    if (
        receipt.authorization.review_candidate_id != saved.candidate_id
        or receipt.target_path != saved.path
    ):
        return None
    return receipt.after


def keep_cover_after_failed_apply(session: Session, *, path: Path, operation_id: str) -> bool:
    """Keep the selected picture when its own tag operation stopped before committing."""
    inventory = _inventory(session, path)
    if inventory is None:
        return False
    repository = ReviewerDecisionRepository(session)
    decision = repository.approved_cover(int(inventory.id))
    if (
        decision is None
        or decision.document[APPROVED_WITH_KEY].get("apply_operation_id") != operation_id
    ):
        return False
    saved = _saved(decision, inventory)
    if saved is None:
        return False
    document = {
        **decision.document,
        APPROVED_WITH_KEY: {"candidate_id": saved.candidate_id},
    }
    repository.record(
        inventory,
        kind="cover",
        note="The tag Apply did not commit. The chosen cover stays saved.",
        document=document,
    )
    return True


def withdraw_saved_cover(
    session: Session, path: Path, *, message: str, candidate_id: str | None = None
) -> bool:
    """Withdraw the cover an earlier approval of the track saved (the reviewer approved again
    keeping the current cover). ``candidate_id``: that approval's proposal, whose pending
    picture is no longer waited for either (0.8.65 verification)."""

    if candidate_id is not None:
        record_kept_current(session, candidate_id)
        unseal(session, candidate_id)
    inventory = _inventory(session, path)
    if inventory is None:
        return False
    return (
        ReviewerDecisionRepository(session).withdraw_approved_cover(
            int(inventory.id), message=message
        )
        is not None
    )


def saved_cover_for(
    session: Session, path: Path, *, candidate_id: str | None = None
) -> SavedCover | None:
    """The cover an approval saved for the track at ``path`` that still waits for Apply
    (``candidate_id``: only the one saved with that proposal)."""

    inventory = _inventory(session, path)
    if inventory is None:
        return None
    repository = ReviewerDecisionRepository(session)
    decision = repository.approved_cover(int(inventory.id), candidate_id=candidate_id)
    if decision is None or repository.evaluate(decision, inventory).state == "stale":
        return None
    return _saved(decision, inventory)


def keep_stopped_cover_promises(
    session_factory: sessionmaker[Session],
    receipts: Sequence[MetadataMutationReceipt],
    decision_ids: Sequence[str],
    backup_retained: bool,
) -> None:
    """A stopped batch authorizes no more writes. Carry the promise for each kept receipt
    to Activity without ever creating a seal, including for an older reader."""
    if not receipts or not decision_ids:
        return
    operations = {item.operation_id for item in receipts}
    wanted = set(decision_ids)
    try:
        with session_factory.begin() as session:
            for saved in covers_waiting_after_apply(
                session, [item.target_path for item in receipts]
            ):
                operation = saved.apply_operation_id
                if (
                    operation is None
                    or operation not in operations
                    or saved.decision_id not in wanted
                ):
                    continue
                release(
                    session,
                    candidate_id=saved.candidate_id,
                    operation_id=operation,
                    decision_id=saved.decision_id,
                    backup_retained=backup_retained or saved.backup_promised,
                )
    except Exception:  # nosec B110 - no automatic write, preserve the batch's own stop
        return


def seal_confirmed_covers(
    session_factory: sessionmaker[Session],
    paths: Sequence[Path],
    decision_ids: Sequence[str],
    confirmation_id: str,
    backup_retained: bool,
) -> None:
    """Remember only the confirmed pictures of committed files for automatic catch-up.

    The exact file identity is read from the tag transaction journal at write time.
    If sealing fails the cover stays owed for a fresh confirmation in Activity.
    """
    if not decision_ids:
        return
    wanted = set(decision_ids)
    try:
        with session_factory.begin() as session:
            for saved in covers_waiting_after_apply(
                session, [path.expanduser().absolute() for path in paths]
            ):
                if saved.decision_id in wanted and saved.apply_operation_id is not None:
                    seal_cover(
                        session,
                        candidate_id=saved.candidate_id,
                        sha256=saved.sha256,
                        confirmation_id=confirmation_id,
                        operation_id=saved.apply_operation_id,
                        backup_retained=backup_retained or saved.backup_promised,
                    )
    except Exception:  # nosec B110 - no automatic permission on failure
        return


def covers_waiting_after_apply(session: Session, paths: Iterable[Path]) -> list[SavedCover]:
    """The saved covers of the tracks at ``paths`` whose approved tags a write has applied and
    whose cover no write has embedded yet: what an Apply still owes those files.

    Bounded by the number of paths (an Apply's files, old and new names): each is read by its
    indexed path and record."""

    from beatneat.application.saved_cover_marks import released, withdrawals, withdrawn_with

    waiting: dict[int, SavedCover] = {}
    repository = ReviewerDecisionRepository(session)
    withdrawn = withdrawals(session)
    let_go = released(session)
    for path in paths:
        inventory = _inventory(session, path)
        if inventory is None or int(inventory.id) in waiting:
            continue
        decision = repository.approved_cover(int(inventory.id))
        saved_with = None if decision is None else approved_cover_candidate(decision)
        if decision is None or saved_with is None:
            continue
        candidate = session.get(IdentificationCandidateModel, saved_with)
        if candidate is None or candidate.status != "applied":
            continue
        if repository.evaluate(decision, inventory).state == "stale":
            continue
        # 0.8.65 verification: owed only while the file is that Apply's result. Once the newest
        # Apply of the approval is undone (or none is found), nothing writes the cover.
        applied = newest_apply(session, saved_with)
        if applied is None or applied[1]:
            continue
        # 0.8.65 second verification: Keep this cover ticked at that Apply's click: withdrawn
        # with it, never owed (even before the withdrawal is carried out).
        if withdrawn_with(withdrawn, str(decision.id), applied[0]):
            continue
        saved = _saved(decision, inventory)
        if saved is None:
            continue
        seal = seal_of(session, saved_with)
        # Sealed: the server's seal of that Apply, or the desktop's confirmation at that very
        # Apply's click (it named the Apply it started). Either way the file it is written into
        # is exactly the one that Apply left, from its journal.
        manual = let_go.get(saved_with, {})
        released_here = manual.get("operation_id") == applied[0]
        confirmed_at_click = saved.apply_operation_id == applied[0] and not released_here
        sealed_by_server = (
            not released_here
            and seal is not None
            and seal.sha256 == saved.sha256
            and seal.operation_id == applied[0]
        )
        sealed = confirmed_at_click or sealed_by_server
        retained = None
        if sealed_by_server and seal is not None:
            retained = seal.backup_retained
        elif confirmed_at_click:
            retained = saved.backup_retained is not False
        elif released_here and manual.get("decision_id") == saved.decision_id:
            retained = manual.get("backup_retained") is not False
        # Tag Undo first puts back the cover. Protect that intermediate file for
        # this exact Apply, even after a stop, a failed seal or an Activity retry.
        # The receipt only strengthens retention. It never authorizes a cover.
        receipt = _applied_receipt(session, applied[0], saved)
        if receipt is not None and requires_review_backup(receipt.manifest):
            retained = True
        waiting[int(inventory.id)] = replace(
            saved,
            apply_operation_id=applied[0],
            sealed=sealed,
            backup_retained=retained,
            sealed_file=receipt.after if sealed and receipt is not None else None,
        )
    return list(waiting.values())


def _applied_receipt(
    session: Session, operation_id: str, saved: SavedCover
) -> MetadataMutationReceipt | None:
    """0.8.65 second verification: the file exactly as the committed Apply ``operation_id``
    left it (its journal's result), when that Apply wrote this cover's proposal to the track's
    file; else None. One indexed read (that operation's newest event)."""

    model = session.scalars(
        select(FileTransactionEventModel)
        .where(FileTransactionEventModel.operation_id == operation_id)
        .order_by(FileTransactionEventModel.event_index.desc())
        .limit(1)
    ).first()
    if (
        model is None
        or model.transaction_kind != "file_apply"
        or model.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
    ):
        return None
    try:
        receipt = receipt_from_event(journal_event(model), verify_current_files=False)
    except (MetadataMutationError, ValueError):
        return None
    if (
        receipt.authorization.review_candidate_id != saved.candidate_id
        or receipt.target_path != saved.path
    ):
        return None
    return receipt


def kept_after_undo(session: Session, paths: Iterable[Path]) -> int:
    """How many tracks at ``paths`` have a saved cover that no write embedded and whose Apply was
    undone: it stays saved and nothing writes it."""

    kept: set[int] = set()
    for path in paths:
        saved = saved_cover_for(session, path)
        applied = None if saved is None else newest_apply(session, saved.candidate_id)
        if saved is not None and applied is not None and applied[1]:
            kept.add(saved.inventory_record_id)
    return len(kept)


def kept_after_undo_sentence(count: int = 1) -> str:
    """What is true of a saved cover once its Apply is undone (the row, Activity, the Undo's
    result, the guide and the changelog say the same)."""

    if count == 1:
        return (
            "The cover stays saved for this song, but nothing writes it. It is used only if you "
            "choose it in a new approval."
        )
    return (
        f"{count:,} covers stay saved for their songs, but nothing writes them. Each is used only "
        "if you choose it in a new approval."
    )


def owed_saved_cover_paths(session: Session) -> tuple[Path, ...]:
    """The tracks whose saved cover still waits although a write applied their approved tags:
    what a window that closed first, or a job that held the covers, left owed (0.8.65 review).

    One statement over the saved covers still waiting (a few: each one is settled once
    embedded), then each one's proposal and record by key. ``covers_waiting_after_apply`` then
    decides on each path as for an Apply's files."""

    owed: list[Path] = []
    for record_id, candidate_id in (
        ReviewerDecisionRepository(session).approved_cover_candidates(None).items()
    ):
        candidate = session.get(IdentificationCandidateModel, candidate_id)
        if (
            candidate is None
            or candidate.status != "applied"
            or candidate.inventory_record_id != record_id
        ):
            continue
        inventory = session.get(InventoryRecordModel, record_id)
        if inventory is not None and inventory.status != "unavailable":
            owed.append(Path(inventory.path))
    return tuple(sorted(owed))


def stored_payload(store: ReviewedCoverStore, saved: SavedCover) -> ArtworkImageBytes | None:
    """The saved picture's bytes from the reviewed-cover store (checked against their SHA-256
    and validated as an image again by the store), or None when they are gone."""

    stored = store.for_pin(saved.sha256)
    if stored is None or stored.sha256 != saved.sha256:
        return None
    picture = saved.picture
    image_url = str(picture.get("image_url") or stored.image.url)
    return ArtworkImageBytes(
        url=image_url,
        content_type=stored.image.content_type,
        data=stored.image.data,
        width=stored.image.width,
        height=stored.image.height,
        final_url=str(picture.get("final_url") or image_url),
    )


def settle_embedded(
    session: Session,
    *,
    path: Path,
    sha256: str,
    operation_id: str,
    apply_operation_id: str | None = None,
    decision_id: str | None = None,
) -> bool:
    """A write embedded the picture ``sha256`` in the track at ``path``: its saved cover, when it
    is that picture, no longer waits for Apply. ``apply_operation_id``: the Apply whose saved
    cover it was (that Apply's Undo puts the cover back first). ``decision_id``: only that saved
    cover. Returns whether a decision was settled."""

    inventory = _inventory(session, path)
    if inventory is None:
        return False
    repository = ReviewerDecisionRepository(session)
    decision = repository.approved_cover(int(inventory.id))
    if (
        decision is None
        or _sha256(decision) != sha256
        or (decision_id is not None and decision.id != decision_id)
    ):
        return False
    saved_with = approved_cover_candidate(decision)
    repository.settle_approved_cover(
        inventory, decision, operation_id=operation_id, apply_operation_id=apply_operation_id
    )
    if saved_with is not None:
        unseal(session, saved_with)
    return True


def _inventory(session: Session, path: Path) -> InventoryRecordModel | None:
    resolved = resolve_inventory_path(session, Path(path).absolute())
    if resolved is None:
        return None
    inventory = session.get(InventoryRecordModel, resolved.inventory_record_id)
    if inventory is None or inventory.status == "unavailable":
        return None
    return inventory


def _sha256(decision: ReviewerDecision) -> str | None:
    cover = decision.document.get("cover")
    value = cover.get("sha256") if isinstance(cover, dict) else None
    return value.lower() if isinstance(value, str) else None


def _saved(decision: ReviewerDecision, inventory: InventoryRecordModel) -> SavedCover | None:
    saved_with = approved_cover_candidate(decision)
    digest = _sha256(decision)
    picture = decision.document.get(PICTURE_KEY)
    if saved_with is None or digest is None or not isinstance(picture, dict):
        return None
    return SavedCover(
        decision_id=decision.id,
        inventory_record_id=int(inventory.id),
        path=Path(inventory.path),
        candidate_id=saved_with,
        sha256=digest,
        picture=picture,
        size_bytes=inventory.size_bytes,
        modified_time_ns=inventory.modified_time_ns,
        apply_operation_id=_text_or_none(
            decision.document[APPROVED_WITH_KEY].get("apply_operation_id")
        ),
        backup_retained=(
            decision.document[APPROVED_WITH_KEY].get("backup_retained") is not False
            if decision.document[APPROVED_WITH_KEY].get("apply_operation_id")
            else None
        ),
        saved_at=decision.decided_at,
    )


def _text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


__all__ = [
    "CHOSEN_COVER_NOT_KEPT",
    "SavedAfterApproval",
    "SavedCover",
    "chosen_cover_document",
    "chosen_cover_from_store",
    "confirmed_cover_source",
    "cover_document",
    "covers_waiting_after_apply",
    "keep_cover_after_failed_apply",
    "keep_picture",
    "kept_after_undo",
    "kept_after_undo_sentence",
    "owed_saved_cover_paths",
    "picture_document",
    "save_approved_cover",
    "save_confirmed_apply_cover",
    "save_cover_after_approval",
    "saved_cover_for",
    "settle_embedded",
    "stored_payload",
    "withdraw_saved_cover",
]
