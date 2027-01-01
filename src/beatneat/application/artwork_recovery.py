"""Idempotent startup classification for interrupted artwork transactions.

0.7.55 extends the 0.7.51 rules for metadata Applies interrupted at their intent to artwork
(cover) Applies. Example: four cover Applies of one album cohort stopped after
``INTENT_RECORDED`` and were closed ``RECOVERY_REQUIRED`` by a later recovery, as a cover
intent with a staged copy, or one whose file a later write moved, had no rule. Now:

* **not promoted** (``_intent_outcome``): the file holds exactly the recorded before bytes, the
  backup holds them too or nothing, and the operation's own incomplete copy, if any, is moved into
  ``<backup root>/interrupted-stage/<operation id>/`` with a receipt (never deleted): its staged
  copy when not larger than the source (``not_larger_than_source``; a larger one, a cover write
  that may have finished, stays for attention), or a partial backup (a strict prefix of the
  source's bytes). Applied at the first classification and, for a record already closed
  ``RECOVERY_REQUIRED``, by ``recheck_intent_stage_artwork_apply`` (``RECOVERY_CLEANUP_INTENT``,
  the evidence read again, ``RECOVERED_NOT_PROMOTED``; migration 0057's transition).
* **superseded** (``find_superseding_cover_write``): a never-promoted cover Apply (one
  ``INTENT_RECORDED`` and only recovery events), when a later committed, not undone write
  (metadata, cover or truncated-frame repair) started from exactly its recorded before bytes on
  its source path after its intent (paths compared as one file whether the journal spells it by
  its mapped drive or its UNC path: cover writes journal the UNC path). Its own staged copy, if
  one is left and not larger than the source, is set aside first. Closed append-only with
  ``recovery_resolution`` ``superseded`` (``supersede_never_promoted_cover_apply``).

Startup recovery and History > Reconcile inventory apply both, read-only first. No migration.

0.7.56: a cover **Undo** interrupted at its intent (``_assess_cover_undo_intent``) by the same
exact-source-identity rule. The Undo copies the file to its safety copy
(``<Apply backup folder>/undo-<operation id>/``), then the Apply's retained backup to its staged
copy ``.<name>.<operation id>.undo.stage``, and records ``PREPARED`` only once both are verified
and ``PROMOTION_INTENT`` before it renames anything. So when the file still holds exactly the
Undo's recorded before bytes (the Apply's after bytes), it was not undone; the Undo's own
incomplete copy is set aside with a receipt (never deleted): its staged copy when the safety copy
is exact and the staged copy is a prefix of (or equal to) the Apply's retained backup, which
holds exactly the Apply's before bytes (``undo_stage_prefix_of_backup``), or a partial safety
copy (a strict prefix of the file, ``partial_undo_safety_prefix_of_file``). The Undo closes
``RECOVERED_NOT_PROMOTED``, so the Apply can be undone again. Anything else (a changed file, a
staged copy that is not a prefix of the backup, a changed backup) stays for attention. Applied at
the first classification of the interrupted Undo. An older unresolved Undo can now be checked
again from its working checkpoint. That recheck only appends proof and leaves all files in place.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from beatneat import platform_paths
from beatneat.application import recovery_availability as availability
from beatneat.application.artwork_mutation import (
    ArtworkMutationError,
    FileIdentity,
    _assert_no_reparse_components,
    _identity,
    _retry_access_denied,
    _same_content,
    _same_version,
)
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.interrupted_stage import (
    InterruptedStageDisposal,
    recorded_disposal,
    set_aside_interrupted_stage,
)
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.superseded_after_promotion import (
    supersede_cover_apply_after_promotion,
)
from beatneat.audio.media import is_supported_media_path
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
    EventType,
)
from beatneat.db.repositories import normalize_path
from beatneat.filesystem.path_identity import path_key as file_path_key
from beatneat.media_reads import read_slot

StagedCopyOutcome = Literal["absent", "removed", "kept"]

# 0.7.39: the checkpoint after which an artwork Apply may already have published its staged
# bytes, and the recovery events that can follow it.
_PROMOTION_CHECKPOINTS = frozenset({"PROMOTION_INTENT"})
_RECOVERY_EVENTS = frozenset({"RECOVERY_REQUIRED", "RECOVERY_CLEANUP_INTENT"})


@dataclass(frozen=True, slots=True)
class ArtworkRecoverySummary:
    """Bounded startup recovery outcome for user-visible reporting."""

    examined: int = 0
    recovered_committed: int = 0
    recovered_not_promoted: int = 0
    recovery_required: int = 0
    # 0.7.39: recovery-required Applies recorded as committed from their exact bytes.
    rolled_forward: int = 0
    # 0.7.55: recovery-required cover Applies interrupted at their intent that their files now
    # prove not promoted, the incomplete copies set aside, and those closed as superseded.
    rechecked_not_promoted: int = 0
    interrupted_stages_set_aside: int = 0
    superseded: int = 0


@dataclass(frozen=True, slots=True)
class ArtworkRollForward:
    """One artwork Apply recorded as committed because its exact bytes prove it (0.7.39)."""

    operation_id: str
    source: Path
    committed_at: datetime
    staged_copy_outcome: StagedCopyOutcome


def artwork_recovery_paths(event: ArtworkTransactionEvent) -> tuple[Path, Path, Path]:
    """Get names from the journal without touching a possibly unavailable share."""
    return (
        _absolute_path(event.payload.get("source_path")),
        _absolute_path(event.payload.get("backup_path")),
        _absolute_path(event.payload.get("staged_path")),
    )


def settle_open_artwork(
    event: ArtworkTransactionEvent,
    event_store: ArtworkTransactionEventStore,
    *,
    deadline: float | None = None,
) -> tuple[EventType, bool] | None:
    """Settle one open cover operation, or bind the wait to its latest cleanup intent."""
    try:
        paths = artwork_recovery_paths(event)
    except ValueError:
        return _recover_open_artwork(event, event_store)
    # A song's folder may have another name by now. Only the drive says whether to wait.
    if availability.accessible(paths, deadline=deadline):
        try:
            with availability.checking_files(paths, deadline=deadline):
                return _recover_open_artwork(event, event_store)
        except Exception as error:
            if not availability.unavailable(error):
                raise
    head = event_store.list_events(event.operation_id)[-1]
    if head.sequence == event.sequence or head.event_type == "RECOVERY_CLEANUP_INTENT":
        availability.defer(
            event_store.session_factory, "artwork", event.operation_id, head.sequence, paths
        )
    return None


def _recover_open_artwork(
    event: ArtworkTransactionEvent, event_store: ArtworkTransactionEventStore
) -> tuple[EventType, bool]:
    if event.event_type == "INTENT_RECORDED":
        # 0.7.55: an intent-only operation, its own incomplete copy set aside; 0.7.56: a
        # cover Undo's staged copy too, checked against its committed Apply's backup.
        parent = (
            event_store.committed_apply(event.parent_operation_id)
            if event.transaction_kind == "artwork_undo" and event.parent_operation_id
            else None
        )
        intent_outcome, disposal = _intent_outcome(event, parent)
        if intent_outcome == "RECOVERY_REQUIRED":
            availability.before_judgement()
        payload = dict(event.payload)
        if disposal is not None:
            payload[INTERRUPTED_STAGE_KEY] = disposal.document()
        event_store.append(
            operation_id=event.operation_id,
            parent_operation_id=event.parent_operation_id,
            transaction_kind=event.transaction_kind,
            event_type=intent_outcome,
            payload=payload,
            occurred_at=datetime.now(UTC),
        )
        return intent_outcome, disposal is not None
    outcome, cleanup = _classify(event)
    if cleanup is not None and event.event_type not in {
        "CLEANUP_INTENT",
        "RECOVERY_CLEANUP_INTENT",
    }:
        event_store.append(
            operation_id=event.operation_id,
            parent_operation_id=event.parent_operation_id,
            transaction_kind=event.transaction_kind,
            event_type="RECOVERY_CLEANUP_INTENT",
            payload=event.payload,
            occurred_at=datetime.now(UTC),
        )
    if cleanup is not None and not _remove_verified_stage(cleanup[0], cleanup[1]):
        outcome = "RECOVERY_REQUIRED"
    if outcome == "RECOVERY_REQUIRED":
        availability.before_judgement()
    event_store.append(
        operation_id=event.operation_id,
        parent_operation_id=event.parent_operation_id,
        transaction_kind=event.transaction_kind,
        event_type=outcome,
        payload=event.payload,
        occurred_at=datetime.now(UTC),
    )
    return outcome, False


def recover_artwork_transactions(
    event_store: ArtworkTransactionEventStore,
    *,
    memo: RecoveryMemo | None = None,
) -> ArtworkRecoverySummary:
    """Classify interrupted operations without ever guessing or overwriting ambiguity.

    Source bytes are compared by content (size and SHA-256), as Undo does: an SMB promotion can
    give the file another file ID and modification time while it holds exactly the staged bytes.
    Since 0.7.39 a recovery-required Apply whose file holds exactly its after bytes and whose
    backup exactly its before bytes is rolled forward too (``roll_forward_artwork_apply``); every
    other recovery-required Apply is left as it is, without a new event.

    0.7.69: with ``memo`` (startup recovery) a recovery-required Apply that an earlier start
    judged and left as it was is skipped while its journal and files are unchanged
    (``application/recovery_memo``); the ones judged now are remembered.
    """

    examined = committed = not_promoted = required = stages = 0
    for event in event_store.list_incomplete():
        if event.event_type in {
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
        }:
            continue
        examined += 1
        decision = settle_open_artwork(event, event_store)
        if decision is None:
            continue
        outcome, disposed = decision
        stages += disposed
        if outcome == "FILESYSTEM_COMMITTED":
            committed += 1
        elif outcome == "RECOVERED_NOT_PROMOTED":
            not_promoted += 1
        else:
            required += 1
    rolled_forward = rechecked = superseded = 0
    for attention in event_store.list_attention(limit=1000):
        if (
            attention.event_type != "RECOVERY_REQUIRED"
            or attention.payload.get("recovery_resolution") is not None
        ):
            continue
        operation_id = attention.operation_id
        if memo is not None and memo.unchanged(
            "artwork", operation_id, memo.fingerprint(event_store.list_events(operation_id))
        ):
            continue
        if attention.transaction_kind == "artwork_undo":
            try:
                proven = _recheck_cover_undo(event_store, attention)
            except availability.RecoveryUnavailable:
                # An inaccessible file says nothing about the outcome. Never remember that.
                continue
            committed += proven == "FILESYSTEM_COMMITTED"
            rechecked += proven == "RECOVERED_NOT_PROMOTED"
            if proven is None and memo is not None:
                memo.remember(
                    "artwork", operation_id, memo.fingerprint(event_store.list_events(operation_id))
                )
            continue
        if roll_forward_artwork_apply(event_store, operation_id) is not None:
            rolled_forward += 1
            continue
        recheck = recheck_intent_stage_artwork_apply(event_store, operation_id)
        if recheck is not None:
            stages += recheck.interrupted_stage is not None
            if recheck.outcome == "RECOVERED_NOT_PROMOTED":
                rechecked += 1
                continue
        if supersede_never_promoted_cover_apply(event_store, operation_id) is not None:
            superseded += 1
            continue
        # 0.8.61: a cover Apply past its intent (a rollback started, too) that a later
        # committed write of its file superseded.
        if supersede_cover_apply_after_promotion(event_store, operation_id) is not None:
            superseded += 1
            continue
        if memo is not None:
            # Judged and left as it was: fingerprinted as it is now, events appended included.
            memo.remember(
                "artwork", operation_id, memo.fingerprint(event_store.list_events(operation_id))
            )
    return ArtworkRecoverySummary(
        examined=examined,
        recovered_committed=committed,
        recovered_not_promoted=not_promoted,
        recovery_required=required,
        rolled_forward=rolled_forward,
        rechecked_not_promoted=rechecked,
        interrupted_stages_set_aside=stages,
        superseded=superseded,
    )


def _recheck_cover_undo(
    store: ArtworkTransactionEventStore, head: ArtworkTransactionEvent
) -> EventType | None:
    """Record an exact, already observable outcome. Never clean up old files or redo Undo.

    ``None``: the files were read and prove nothing. ``RecoveryUnavailable``: they could not be
    read now.
    """
    history = store.list_events(head.operation_id)
    checkpoint = next(
        (entry for entry in reversed(history) if entry.event_type not in _RECOVERY_EVENTS), None
    )
    if (
        checkpoint is None
        or checkpoint.event_type not in {"INTENT_RECORDED", "PREPARED", "PROMOTION_INTENT"}
        or checkpoint.payload != head.payload
        or history[-1].sequence != head.sequence
        or not head.parent_operation_id
    ):
        return None
    parent = store.committed_apply(head.parent_operation_id)
    if parent is None:
        return None
    try:
        paths = artwork_recovery_paths(checkpoint)
        if not availability.accessible(paths):
            raise availability.RecoveryUnavailable
        with availability.checking_files(paths):
            outcome = _cover_undo_evidence(checkpoint, parent)
            if outcome is None or _cover_undo_evidence(checkpoint, parent) != outcome:
                availability.before_judgement()
                return None
    except (ArtworkMutationError, OSError, TypeError, ValueError) as error:
        if availability.unavailable(error) or not availability.accessible(paths, again=True):
            raise availability.RecoveryUnavailable from error
        return None
    # No file work between events. A stop cannot expose a cleanup intent on its own.
    with store.session_factory.begin() as session:
        for offset, phase in enumerate(("RECOVERY_CLEANUP_INTENT", outcome), start=1):
            row = store.append_in_session(
                session,
                operation_id=head.operation_id,
                transaction_kind="artwork_undo",
                parent_operation_id=head.parent_operation_id,
                event_type=phase,
                payload=head.payload,
            )
            if row.event_index != head.event_index + offset:
                raise ValueError("The cover Undo changed during recovery.")
    return outcome


def _cover_undo_evidence(
    checkpoint: ArtworkTransactionEvent, parent: ArtworkTransactionEvent
) -> EventType | None:
    source, safety, staged = _validated_paths(checkpoint)
    original, original_bytes = _undo_parent_backup(checkpoint, parent, source, safety)
    if not _same_content(_identity(original), original_bytes):
        return None
    if checkpoint.event_type == "INTENT_RECORDED":
        evidence = _assess_cover_intent(checkpoint, parent)
        if evidence is not None and evidence.copy is None:
            return "RECOVERED_NOT_PROMOTED"
        return None
    _, _, _, before, after = _validated_payload(checkpoint)
    if (
        not _same_content(after, original_bytes)
        or _same_content(before, after)
        or not _same_content(_identity(safety), before)
        or (_present(staged) and not _same_content(_identity(staged), after))
    ):
        return None
    current = _identity(source)
    if _same_content(current, before):
        return "RECOVERED_NOT_PROMOTED"
    if checkpoint.event_type == "PROMOTION_INTENT" and _same_content(current, after):
        return "FILESYSTEM_COMMITTED"
    return None


# -- 0.7.55: cover Applies interrupted at their intent --------------------------------------------

INTERRUPTED_STAGE_KEY = "interrupted_stage"
MAX_SUPERSEDING_CHAIN = 32


@dataclass(frozen=True, slots=True)
class CoverIntentEvidence:
    """What an intent-only cover Apply's files prove, read-only (0.7.55).

    ``copy`` is the operation's own incomplete copy recovery would set aside (its staged copy or
    a partial backup), ``reason`` why, ``kind`` which; all ``None`` when there is none.
    """

    copy: Path | None = None
    reason: str | None = None
    kind: str | None = None


@dataclass(frozen=True, slots=True)
class CoverIntentRecheck:
    """One recovery-required cover Apply interrupted at its intent, re-evaluated (0.7.55)."""

    operation_id: str
    outcome: EventType
    interrupted_stage: InterruptedStageDisposal | None


@dataclass(frozen=True, slots=True)
class SupersedingCoverWrite:
    """The later committed write that supersedes a never-promoted cover Apply (0.7.55).

    ``staged_copy`` is the Apply's own staged copy still left (not larger than the source), set
    aside before the record is closed; ``None`` when there is none.
    """

    operation_id: str
    superseded_by: str
    superseded_by_kind: str
    staged_copy: Path | None = None


def _present(path: Path) -> bool:
    """Do not mistake a denied stat or a disconnected share for absence."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _assess_cover_intent(
    event: ArtworkTransactionEvent, parent: ArtworkTransactionEvent | None = None
) -> CoverIntentEvidence | None:
    """``CoverIntentEvidence`` when an intent-only cover operation provably published nothing.

    ``parent`` is an Undo's committed Apply (0.7.56): its retained backup is what the Undo's
    staged copy copies.
    """

    source, backup, staged, before = _validated_intent_payload(event)
    if event.transaction_kind == "artwork_undo":
        return _assess_cover_undo_intent(event, parent, source, backup, staged, before)
    if not _same_content(_identity(source), before):
        return None
    staged_present = _present(staged)
    if _present(backup) and not _same_content(_identity(backup), before):
        if staged_present or not _is_partial_copy(backup, of=source, size=before.size_bytes):
            return None
        return CoverIntentEvidence(backup, "partial_backup_prefix_of_source", "partial_backup")
    if not staged_present:
        return CoverIntentEvidence()
    if normalize_path(staged) in {normalize_path(source), normalize_path(backup)}:
        return None
    if not _regular_file(staged) or staged.stat().st_size > before.size_bytes:
        # A larger staged copy may be a cover write that finished; it stays for attention.
        return None
    return CoverIntentEvidence(staged, "not_larger_than_source", "staged_copy")


def _assess_cover_undo_intent(
    event: ArtworkTransactionEvent,
    parent: ArtworkTransactionEvent | None,
    source: Path,
    safety: Path,
    staged: Path,
    before: FileIdentity,
) -> CoverIntentEvidence | None:
    """An intent-only cover Undo that provably restored nothing (0.7.56, read-only).

    ``safety`` is the Undo's safety copy of the file (its payload's backup path), ``before``
    the Apply's after bytes the file must still hold. The Undo writes the safety copy first and
    its staged copy (of the Apply's backup) only after the safety copy verified.
    """

    if not _same_content(_identity(source), before):
        return None
    staged_present = _present(staged)
    safety_present = _present(safety)
    safety_exact = safety_present and _same_content(_identity(safety), before)
    if safety_present and not safety_exact:
        if staged_present or not _is_partial_copy(safety, of=source, size=before.size_bytes):
            return None
        return CoverIntentEvidence(
            safety, "partial_undo_safety_prefix_of_file", "partial_undo_safety"
        )
    if not staged_present:
        return CoverIntentEvidence()
    if not safety_exact or parent is None:
        return None  # a staged copy is only ever written after a verified safety copy
    parent_backup, parent_before = _undo_parent_backup(event, parent, source, safety)
    own = {normalize_path(path) for path in (source, safety, parent_backup)}
    if normalize_path(staged) in own or not _regular_file(staged):
        return None
    if not _same_content(_identity(parent_backup), parent_before):
        return None  # the retained backup changed: the staged copy cannot be identified
    if not _is_partial_copy(staged, of=parent_backup, size=parent_before.size_bytes, strict=False):
        return None
    return CoverIntentEvidence(staged, "undo_stage_prefix_of_backup", "staged_copy")


def _undo_parent_backup(
    event: ArtworkTransactionEvent,
    parent: ArtworkTransactionEvent,
    source: Path,
    safety: Path,
) -> tuple[Path, FileIdentity]:
    """The Undo's committed Apply's retained backup and before identity, cross-checked."""

    if (
        parent.transaction_kind != "artwork_apply"
        or parent.operation_id != event.parent_operation_id
        or parent.payload.get("after") != event.payload.get("before")
    ):
        raise ValueError("The cover Undo's parent Apply does not match its intent.")
    recorded = _absolute_path(event.payload.get("backup_path"))
    recorded_parent = _absolute_path(parent.payload.get("backup_path"))
    if normalize_path(recorded.parent.parent) != normalize_path(recorded_parent.parent):
        raise ValueError("The cover Undo's paths do not belong to its parent Apply.")
    parent_source, parent_backup, _parent_staged, parent_before, _after = _validated_payload(parent)
    if normalize_path(parent_source) != normalize_path(source) or normalize_path(
        safety.parent.parent
    ) != normalize_path(parent_backup.parent):
        raise ValueError("The cover Undo's paths do not belong to its parent Apply.")
    return parent_backup, parent_before


def _intent_outcome(
    event: ArtworkTransactionEvent,
    parent: ArtworkTransactionEvent | None = None,
) -> tuple[EventType, InterruptedStageDisposal | None]:
    """Classify an intent-only cover checkpoint, setting aside its own incomplete copy."""

    try:
        evidence = _assess_cover_intent(event, parent)
        if evidence is None:
            return "RECOVERY_REQUIRED", None
        source, backup, _staged, before = _validated_intent_payload(event)
        # An Undo's safety copy lives in ``<backup root>/<Apply id>/undo-<id>/`` (0.7.56).
        backup_root = (
            backup.parent.parent.parent
            if event.transaction_kind == "artwork_undo"
            else backup.parent.parent
        )
        if evidence.copy is None:
            return "RECOVERED_NOT_PROMOTED", recorded_disposal(backup_root, event.operation_id)
        disposal = set_aside_interrupted_stage(
            staged=evidence.copy,
            backup_root=backup_root,
            operation_id=event.operation_id,
            manifest_id=str(event.payload.get("review_decision_id") or event.operation_id),
            source=source,
            reason=str(evidence.reason),
            remove=remove_verified_file_by_handle,
            kind=str(evidence.kind),
        )
        if disposal is None:
            return "RECOVERY_REQUIRED", None
        # The file is read again: nothing may have changed it while the copy was moved.
        if not _same_content(_identity(source), before):
            return "RECOVERY_REQUIRED", disposal
        return "RECOVERED_NOT_PROMOTED", disposal
    except (ArtworkMutationError, OSError, TypeError, ValueError) as error:
        availability.check_read(error)
        return "RECOVERY_REQUIRED", None


def _intent_checkpoint(
    events: Sequence[ArtworkTransactionEvent],
) -> ArtworkTransactionEvent | None:
    """The ``INTENT_RECORDED`` of an unresolved recovery-required cover Apply, else None."""

    if not events:
        return None
    latest = events[-1]
    if (
        latest.transaction_kind != "artwork_apply"
        or latest.event_type != "RECOVERY_REQUIRED"
        or latest.payload.get("recovery_resolution") is not None
    ):
        return None
    checkpoint = next(
        (event for event in reversed(events) if event.event_type not in _RECOVERY_EVENTS),
        None,
    )
    if checkpoint is None or checkpoint.event_type != "INTENT_RECORDED":
        return None
    return checkpoint


def cover_intent_not_promoted(
    events: Sequence[ArtworkTransactionEvent],
) -> CoverIntentEvidence | None:
    """Whether a recovery-required cover Apply interrupted at its intent is provably not
    promoted (0.7.55, read-only); ``None`` when it is not provable."""

    checkpoint = _intent_checkpoint(events)
    if checkpoint is None:
        return None
    try:
        return _assess_cover_intent(checkpoint)
    except (ArtworkMutationError, OSError, TypeError, ValueError):
        return None


def recheck_intent_stage_artwork_apply(
    event_store: ArtworkTransactionEventStore, operation_id: str
) -> CoverIntentRecheck | None:
    """Re-evaluate a recovery-required cover Apply interrupted at its intent (0.7.55).

    Only when ``cover_intent_not_promoted`` proves it, read-only, first: then
    ``RECOVERY_CLEANUP_INTENT``, the classification again (which sets aside the operation's own
    incomplete copy) and ``RECOVERED_NOT_PROMOTED`` with the disposal in its payload, or
    ``RECOVERY_REQUIRED`` as it was when anything changed in between. Appends nothing when it
    is not provable. The decision's cover may then be applied again.
    """

    events = event_store.list_events(operation_id)
    if cover_intent_not_promoted(events) is None:
        return None
    checkpoint = _intent_checkpoint(events)
    if checkpoint is None:
        return None
    latest = events[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_CLEANUP_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    outcome, disposal = _intent_outcome(checkpoint)
    payload = dict(checkpoint.payload if outcome == "RECOVERED_NOT_PROMOTED" else latest.payload)
    if outcome != "RECOVERED_NOT_PROMOTED":
        outcome = "RECOVERY_REQUIRED"
    if disposal is not None:
        payload[INTERRUPTED_STAGE_KEY] = disposal.document()
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type=outcome,
        payload=payload,
        occurred_at=datetime.now(UTC),
    )
    return CoverIntentRecheck(operation_id, outcome, disposal)


def find_superseding_cover_write(
    event_store: ArtworkTransactionEventStore, events: Sequence[ArtworkTransactionEvent]
) -> SupersedingCoverWrite | None:
    """The proof that a never-promoted cover Apply was superseded (0.7.55, read-only).

    The Apply's journal is one ``INTENT_RECORDED`` followed only by recovery events (the
    executor records ``PROMOTION_INTENT`` before it renames anything, so it never published a
    byte), its staged copy does not exist or is its own incomplete copy (a regular file not
    larger than the source), and a later committed, not undone write (metadata, cover or
    truncated-frame repair) started from exactly its recorded before bytes on its source path
    (``filesystem.path_identity.path_key``), its own intent after this Apply's intent.
    """

    if not events:
        return None
    latest = events[-1]
    intent = events[0]
    if (
        latest.transaction_kind != "artwork_apply"
        or latest.event_type != "RECOVERY_REQUIRED"
        or latest.payload.get("recovery_resolution") is not None
        or intent.event_type != "INTENT_RECORDED"
        or any(event.event_type not in {"INTENT_RECORDED", *_RECOVERY_EVENTS} for event in events)
        or sum(event.event_type == "INTENT_RECORDED" for event in events) != 1
    ):
        return None
    try:
        source, backup, staged, before = _validated_intent_payload(intent)
        staged_copy: Path | None = None
        if _present(staged):
            if (
                normalize_path(staged) in {normalize_path(source), normalize_path(backup)}
                or not _regular_file(staged)
                or staged.stat().st_size > before.size_bytes
            ):
                return None
            staged_copy = staged
        path_key = file_path_key(source)
        candidates = [
            write
            for write in event_store.committed_writes_from(before.size_bytes, before.sha256)
            if write.operation_id != intent.operation_id
            and write.occurred_at > intent.occurred_at
            and write.before.path
            and file_path_key(Path(write.before.path)) == path_key
        ]
        for write in sorted(candidates, key=lambda item: (item.occurred_at, item.order)):
            kind = "metadata" if write.kind == "metadata" else "artwork"
            started = event_store.first_event_time(kind, write.operation_id)
            if started is not None and started > intent.occurred_at:
                return SupersedingCoverWrite(
                    operation_id=intent.operation_id,
                    superseded_by=write.operation_id,
                    superseded_by_kind=str(write.kind),
                    staged_copy=staged_copy,
                )
    except (ArtworkMutationError, OSError, TypeError, ValueError):
        return None
    return None


def supersede_never_promoted_cover_apply(
    event_store: ArtworkTransactionEventStore, operation_id: str
) -> SupersedingCoverWrite | None:
    """Close a never-promoted cover Apply as superseded when its journal proves it (0.7.55).

    Appends ``RECOVERY_CLEANUP_INTENT``, reads the evidence again, sets aside the Apply's own
    staged copy if one is left (``interrupted_stage``), and appends ``RECOVERY_REQUIRED`` with
    ``recovery_resolution`` ``superseded``, ``superseded_by_operation_id`` and
    ``superseded_by_kind`` (or, the evidence changed in between or the copy could not be set
    aside, ``RECOVERY_REQUIRED`` as it was). Writes no media; the backup stays where it is.
    """

    events = event_store.list_events(operation_id)
    evidence = find_superseding_cover_write(event_store, events)
    if evidence is None:
        return None
    latest = events[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_CLEANUP_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    again = find_superseding_cover_write(event_store, events)
    payload: dict[str, object] = dict(latest.payload)
    disposal: InterruptedStageDisposal | None = None
    if again == evidence and evidence.staged_copy is not None:
        source, backup, _staged, _before = _validated_intent_payload(events[0])
        disposal = set_aside_interrupted_stage(
            staged=evidence.staged_copy,
            backup_root=backup.parent.parent,
            operation_id=operation_id,
            manifest_id=str(events[0].payload.get("review_decision_id") or operation_id),
            source=source,
            reason="superseded_never_promoted",
            remove=remove_verified_file_by_handle,
            kind="staged_copy",
        )
        if disposal is None:
            again = None
        else:
            payload[INTERRUPTED_STAGE_KEY] = disposal.document()
    if again == evidence:
        payload.update(
            recovery_resolution="superseded",
            superseded_by_operation_id=evidence.superseded_by,
            superseded_by_kind=evidence.superseded_by_kind,
        )
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=payload,
        occurred_at=datetime.now(UTC),
    )
    return evidence if again == evidence else None


def _regular_file(path: Path) -> bool:
    import stat as stat_module

    try:
        _assert_no_reparse_components(path)
        metadata = path.lstat()
    except (ArtworkMutationError, OSError) as error:
        availability.check_read(error)
        return False
    attributes = getattr(metadata, "st_file_attributes", 0)
    return stat_module.S_ISREG(metadata.st_mode) and not attributes & getattr(
        stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
    )


@read_slot()
def _is_partial_copy(copy: Path, *, of: Path, size: int, strict: bool = True) -> bool:
    """Whether ``copy`` is a strict prefix of ``of``'s bytes: an interrupted copy (0.7.55).

    ``strict=False`` (0.7.56) also accepts the whole of ``of``: a copy that completed.
    """

    if not _regular_file(copy):
        return False
    try:
        copy_size = copy.stat().st_size
        if copy_size > size or (strict and copy_size == size):
            return False
        with copy.open("rb") as left, of.open("rb") as right:
            remaining = copy_size
            while remaining > 0:
                chunk = left.read(min(1024 * 1024, remaining))
                if not chunk or right.read(len(chunk)) != chunk:
                    return False
                remaining -= len(chunk)
            return not left.read(1)
    except OSError as error:
        availability.check_read(error)
        return False


def artwork_apply_write_is_complete(events: Sequence[ArtworkTransactionEvent]) -> bool:
    """Whether a recovery-required artwork Apply's write is provably complete (0.7.39, read-only).

    True only for an ``artwork_apply`` whose latest event is ``RECOVERY_REQUIRED`` without the
    append-only "superseded" resolution, whose last operative checkpoint is ``PROMOTION_INTENT``,
    and whose files show the finished write by content: the file holds exactly the recorded after
    bytes (size and SHA-256; its file ID and time may differ, as after an SMB promotion), the
    transaction backup exactly the before bytes, and any staged copy left over exactly the after
    bytes. Bytes that match neither side, a missing file or backup, a changed backup or an unknown
    staged copy are never rolled forward.
    """

    checkpoint = _roll_forward_checkpoint(events)
    return checkpoint is not None and _artwork_write_is_complete(checkpoint)


def roll_forward_artwork_apply(
    event_store: ArtworkTransactionEventStore, operation_id: str
) -> ArtworkRollForward | None:
    """Record a recovery-required artwork Apply as committed when its bytes prove it (0.7.39).

    Example: four cover Applies closed ``RECOVERY_REQUIRED`` within half a
    second of ``PROMOTION_INTENT`` although each file holds exactly the staged bytes and each
    backup exactly the original: the promoted file on the share had another file ID and time
    than the staged copy, and the executor compared the whole identity. This records
    ``RECOVERY_CLEANUP_INTENT`` (the transition migration 0057 allows), reads the evidence again
    under that durable intent, and appends ``FILESYSTEM_COMMITTED`` with the promotion's payload,
    so the usual projection finishes Library and Undo stays available; when the evidence changed
    in between it appends ``RECOVERY_REQUIRED`` again. It never writes media: it only removes the
    operation's own staged copy while that holds exactly the after bytes. Returns ``None``,
    appending nothing, when the write is not provable (``artwork_apply_write_is_complete``).
    """

    events = event_store.list_events(operation_id)
    checkpoint = _roll_forward_checkpoint(events)
    if checkpoint is None or not _artwork_write_is_complete(checkpoint):
        return None
    latest = events[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_CLEANUP_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    # The evidence is read again under the durable intent; a change in between closes the
    # recheck as it found it.
    if not _artwork_write_is_complete(checkpoint):
        event_store.append(
            operation_id=latest.operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type="RECOVERY_REQUIRED",
            payload=latest.payload,
            occurred_at=datetime.now(UTC),
        )
        return None
    source, _backup, staged, _before, after = _validated_payload(checkpoint)
    staged_outcome = _dispose_staged_copy(staged, after)
    committed_at = datetime.now(UTC)
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="FILESYSTEM_COMMITTED",
        payload=checkpoint.payload,
        occurred_at=committed_at,
    )
    return ArtworkRollForward(
        operation_id=operation_id,
        source=source,
        committed_at=committed_at,
        staged_copy_outcome=staged_outcome,
    )


def _roll_forward_checkpoint(
    events: Sequence[ArtworkTransactionEvent],
) -> ArtworkTransactionEvent | None:
    if not events:
        return None
    latest = events[-1]
    if (
        latest.transaction_kind != "artwork_apply"
        or latest.event_type != "RECOVERY_REQUIRED"
        or latest.payload.get("recovery_resolution") is not None
    ):
        return None
    checkpoint = next(
        (event for event in reversed(events) if event.event_type not in _RECOVERY_EVENTS),
        None,
    )
    if checkpoint is None or checkpoint.event_type not in _PROMOTION_CHECKPOINTS:
        return None
    return checkpoint


def _artwork_write_is_complete(event: ArtworkTransactionEvent) -> bool:
    try:
        source, backup, staged, before, after = _validated_payload(event)
        staged_present = _present(staged)
        # Sizes first: an old head whose file was written again is refused without hashing.
        if (
            not _size_matches(source, after)
            or not _size_matches(backup, before)
            or (staged_present and not _size_matches(staged, after))
        ):
            return False
        if not _same_content(_retry_access_denied(lambda: _identity(source)), after):
            return False
        if not _same_content(_identity(backup), before):
            return False
        return not staged_present or _same_content(_identity(staged), after)
    except (ArtworkMutationError, OSError, TypeError, ValueError):
        return False


def _size_matches(path: Path, expected: FileIdentity) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_size == expected.size_bytes


def _dispose_staged_copy(staged: Path, after: FileIdentity) -> StagedCopyOutcome:
    """Remove the operation's own staged copy only while it holds exactly the after bytes."""

    try:
        if not staged.exists() and not staged.is_symlink():
            return "absent"
        if not remove_verified_file_by_handle(
            staged,
            lambda descriptor: _same_content(FileIdentity.from_descriptor(descriptor), after),
        ):
            return "kept"
        return "kept" if staged.exists() else "removed"
    except (ArtworkMutationError, OSError):
        return "kept"


def _classify(
    event: ArtworkTransactionEvent,
) -> tuple[EventType, tuple[Path, FileIdentity] | None]:
    """Classify one interrupted operation by the content of its files (0.7.39).

    The file and backup are compared by size and SHA-256 only: an SMB promotion or a later
    timestamp normalization can give the file another file ID and time while it holds exactly
    the bytes recorded (seen on SMB shares). Only an operation that may have promoted
    (``PROMOTION_INTENT``, ``RECOVERY_CLEANUP_INTENT``) is committed from its after bytes; one
    whose file holds its before bytes was not promoted.
    """

    try:
        if event.event_type == "INTENT_RECORDED":
            return _intent_outcome(event)[0], None
        source, backup, staged, before, after = _validated_payload(event)
        backup_identity = _identity(backup)
        if not _same_content(backup_identity, before):
            return "RECOVERY_REQUIRED", None
        promotion_possible = event.event_type in {"PROMOTION_INTENT", "RECOVERY_CLEANUP_INTENT"}
        source_identity = _identity(source)
        if promotion_possible and _same_content(source_identity, after):
            cleanup = (staged, after) if _present(staged) else None
            return "FILESYSTEM_COMMITTED", cleanup
        # A rollback in progress is never "not promoted" (only ROLLED_BACK may follow it).
        if event.event_type != "ROLLBACK_INTENT" and _same_content(source_identity, before):
            cleanup = (staged, after) if _present(staged) else None
            return "RECOVERED_NOT_PROMOTED", cleanup
        return "RECOVERY_REQUIRED", None
    except (ArtworkMutationError, OSError, TypeError, ValueError) as error:
        availability.check_read(error)
        return "RECOVERY_REQUIRED", None


def _validated_intent_payload(
    event: ArtworkTransactionEvent,
) -> tuple[Path, Path, Path, FileIdentity]:
    source, backup, staged = _validated_paths(event)
    if event.payload.get("after") is not None:
        raise ValueError("Artwork intent cannot claim a staged identity.")
    return source, backup, staged, _file_identity(event.payload.get("before"))


def _validated_payload(
    event: ArtworkTransactionEvent,
) -> tuple[Path, Path, Path, FileIdentity, FileIdentity]:
    source, backup, staged = _validated_paths(event)
    payload = event.payload
    return (
        source,
        backup,
        staged,
        _file_identity(payload.get("before")),
        _file_identity(payload.get("after")),
    )


def recorded_copies(
    event: ArtworkTransactionEvent, store: ArtworkTransactionEventStore
) -> list[tuple[Path, str]]:
    """Show the recorded stage, the backup and, on Undo, its own safety copy."""
    source, backup, staged = _recorded_paths(event)
    copies = [(staged, "Staged copy")]
    if event.transaction_kind == "artwork_undo":
        copies.append((backup, "Copy saved before Undo"))
        parent = (
            store.committed_apply(event.parent_operation_id) if event.parent_operation_id else None
        )
        if parent is not None:
            parent_source, original, _ = _recorded_paths(parent)
            if parent_source == source and original.parent == backup.parent.parent:
                copies.append((original, "Original backup"))
    else:
        copies.append((backup, "Original backup"))
    return copies


def _recorded_paths(event: ArtworkTransactionEvent) -> tuple[Path, Path, Path]:
    payload = event.payload
    if payload.get("schema_version") != 2:
        raise ValueError("Unsupported artwork transaction payload schema.")
    source, backup, staged = artwork_recovery_paths(event)
    if not is_supported_media_path(source):
        raise ValueError("Artwork recovery source is not a supported audio path.")
    if staged.parent != source.parent or event.operation_id not in staged.name:
        raise ValueError("Artwork recovery stage path is outside its operation boundary.")
    if not staged.name.endswith(".stage"):
        raise ValueError("Artwork recovery stage path does not have the expected suffix.")
    if backup.parent.name not in {event.operation_id, f"undo-{event.operation_id}"}:
        raise ValueError("Artwork recovery backup path is outside its operation boundary.")
    return source, platform_paths.managed_path(backup), staged


def _validated_paths(event: ArtworkTransactionEvent) -> tuple[Path, Path, Path]:
    source, backup, staged = _recorded_paths(event)
    _assert_no_reparse_components(source)
    _assert_no_reparse_components(backup)
    _assert_no_reparse_components(staged)
    return source, backup, staged


def _absolute_path(value: object) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Artwork recovery path is invalid.")
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("Artwork recovery paths must be absolute.")
    return path


def _file_identity(value: object) -> FileIdentity:
    if not isinstance(value, dict) or set(value) != {
        "size_bytes",
        "modified_time_ns",
        "sha256",
        "device_id",
        "file_id",
    }:
        raise ValueError("Artwork recovery identity is malformed.")
    sha256 = value["sha256"]
    numbers = (
        value["size_bytes"],
        value["modified_time_ns"],
        value["device_id"],
        value["file_id"],
    )
    if (
        not isinstance(sha256, str)
        or len(sha256) != 64
        or any(character not in "0123456789abcdef" for character in sha256)
        or any(not isinstance(number, int) or number < 0 for number in numbers)
    ):
        raise ValueError("Artwork recovery identity values are invalid.")
    return FileIdentity(
        size_bytes=cast(int, value["size_bytes"]),
        modified_time_ns=cast(int, value["modified_time_ns"]),
        sha256=sha256,
        device_id=cast(int, value["device_id"]),
        file_id=cast(int, value["file_id"]),
    )


def _remove_verified_stage(staged: Path, expected: FileIdentity) -> bool:
    try:
        if not _same_version(_identity(staged), expected):
            return False
        return remove_verified_file_by_handle(
            staged,
            lambda descriptor: _same_version(FileIdentity.from_descriptor(descriptor), expected),
        )
    except (ArtworkMutationError, OSError) as error:
        availability.check_read(error)
        return False
