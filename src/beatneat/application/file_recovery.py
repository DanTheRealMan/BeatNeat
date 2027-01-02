"""Idempotent startup classification for managed-tag and standardized-path transactions."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Sequence
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Literal

from beatneat import platform_paths
from beatneat.application import exact_files
from beatneat.application import recovery_availability as availability
from beatneat.application.apply_companions import (
    recover_companion_layout,
    require_companion_layout,
)
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.failure_detail import FAILURE_KEY
from beatneat.application.filename_rename import FilenameRenameError, _remove_verified_source
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.interrupted_stage import (
    InspectedCopy,
    InterruptedStageDisposal,
    recorded_disposal,
    set_aside_interrupted_stage,
)
from beatneat.application.kept_playlists import (
    settle_or_keep,
    take_undo_back,
    without_saved_elsewhere,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    _identity,
    _open_stable_source_handle,
    _path_identity_from_open_handle,
    _retry_access_denied,
    _same_content,
)
from beatneat.application.mutation_plan import (
    MutationManifest,
    PathIdentity,
    SourceIdentity,
    deserialize_mutation_manifest,
    rollback_copy_path,
    rollback_copy_paths,
    undo_safety_paths,
    undo_staging_paths,
)
from beatneat.application.playlist_file_transactions import (
    PLAYLIST_SWAP_EVIDENCE,
    PlaylistSwaps,
    discard_prepared_playlist_swaps,
    discard_unrecorded_stages,
    leave_changed_playlists,
    manifest_songs,
    playlist_backup,
    playlist_before_is_intact,
    playlist_changes,
    playlist_stage,
    playlist_swaps_from_evidence,
    playlist_was_never_published,
    require_own_lines_stage,
    require_playlist_backup,
    require_playlist_publication,
    require_shared_undo_stage,
    unrecorded_playlist_stages,
)
from beatneat.application.playlist_file_updates import require_playlist_roots
from beatneat.application.playlists_left import PLAYLISTS_LEFT
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.application.recovery_availability import check_read
from beatneat.application.recovery_memo import RecoveryMemo
from beatneat.application.superseded_after_promotion import (
    supersede_file_apply_after_promotion,
)
from beatneat.application.superseded_apply import supersede_never_promoted_apply
from beatneat.db.file_transaction_repository import (
    INTERRUPTED_STAGE_KEY,
    FileEventType,
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.repositories import normalize_path
from beatneat.logging import diagnostic_event
from beatneat.media_reads import read_slot

__all__ = [
    "FileRecoveryFailure",
    "FileRecoverySummary",
    "FileRollForward",
    "IntentRecheck",
    "IntentStageEvidence",
    "dispose_rollback_copy",
    "file_apply_write_is_complete",
    "intent_stage_not_promoted",
    "left_undo_stage",
    "recheck_intent_stage_apply",
    "recheck_stopped_apply",
    "recover_file_transactions",
    "retry_required_file_transaction",
    "roll_forward_file_apply",
    "rollback_copy_path",
    "rollback_copy_paths",
    "set_aside_refused_stages",
    "stopped_apply_not_promoted",
]

RollbackCopyOutcome = Literal["absent", "removed", "kept"]

# The checkpoints after which an Apply may already have published its staged bytes (0.7.38).
_PROMOTION_CHECKPOINTS = frozenset({"PROMOTION_INTENT", "TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"})
_RECOVERY_EVENTS = frozenset({"RECOVERY_INTENT", "RECOVERY_REQUIRED"})
_RECOVERY_PAYLOAD_KEYS = frozenset(
    {
        "filesystem_committed_at",
        "recovery_resolution",
        "superseded_by_current_inventory",
        "superseded_by_recovery_operation_id",
        "superseded_by_file_operation_id",
        "superseded_by_chain",
        INTERRUPTED_STAGE_KEY,
        # 0.7.60: a failed Apply's failure detail never becomes part of a committed record.
        FAILURE_KEY,
    }
)


@dataclass(frozen=True, slots=True)
class FileRecoverySummary:
    """Bounded startup recovery outcome for user-visible reporting."""

    examined: int = 0
    recovered_committed: int = 0
    recovered_not_promoted: int = 0
    recovery_required: int = 0
    # 0.7.38: recovery-required Applies recorded as committed from their exact bytes, and the
    # hidden ".<name>.rollback" copies among them that could not be removed and were kept.
    rolled_forward: int = 0
    rollback_copies_kept: int = 0
    # 0.7.51: recovery-required Applies interrupted at their intent that the files now prove
    # not promoted, staged copies of interrupted Applies moved into the managed recovery folder
    # (at their first classification or on such a recheck), and recovery-required Applies closed
    # as superseded by a later committed write of the same file.
    rechecked_not_promoted: int = 0
    interrupted_stages_set_aside: int = 0
    superseded: int = 0
    # 0.8.65 (ASF3, H1): transactions this start could not close, each by its file's name. One
    # of them never stops the others; each stays listed in Activity and is judged again at the
    # next start.
    failed: tuple[FileRecoveryFailure, ...] = ()


@dataclass(frozen=True, slots=True)
class FileRecoveryFailure:
    """One file transaction start-up recovery could not close (0.8.65, ASF3 H1)."""

    operation_id: str
    name: str
    reason: str


@dataclass(frozen=True, slots=True)
class IntentRecheck:
    """One recovery-required intent-stage Apply re-evaluated from its files (0.7.51)."""

    operation_id: str
    outcome: FileEventType
    interrupted_stage: InterruptedStageDisposal | None


@dataclass(frozen=True, slots=True)
class FileRollForward:
    """One Apply recorded as committed because its exact bytes prove the write (0.7.38)."""

    operation_id: str
    target: Path
    committed_at: datetime
    rollback_copy: Path
    rollback_copy_outcome: RollbackCopyOutcome


def recover_file_transactions(
    event_store: FileTransactionEventStore, *, memo: RecoveryMemo | None = None
) -> FileRecoverySummary:
    """Classify interrupted file transactions without guessing or overwriting bytes.

    Since 0.7.38 it also rolls forward an Apply already closed as recovery-required whose
    destination holds exactly its written bytes and whose backup holds exactly the original
    (``roll_forward_file_apply``). Since 0.7.51 an Apply interrupted at its intent sets aside its
    own incomplete staged copy instead of staying recovery-required (``_classify_intent``), and
    every recovery-required Apply is re-evaluated: one interrupted at its intent whose files now
    prove it not promoted is closed so (``recheck_intent_stage_apply``), and one that never
    promoted and a later committed write of the same file superseded is closed as superseded
    (``superseded_apply.supersede_never_promoted_apply``). Every other recovery-required Apply is
    left as it is, without a new event.

    0.7.69: with ``memo`` (startup recovery) a recovery-required Apply or Undo that an earlier
    start judged and left as it was is skipped while its journal and files are unchanged
    (``application/recovery_memo``); the ones judged now are remembered.
    """

    examined = committed = not_promoted = required = stages = 0
    failures: list[FileRecoveryFailure] = []
    from beatneat.application.bulk_undo_recovery import in_open_undo

    for event in event_store.list_incomplete():
        # Intent-only members may still be settled individually. A failed
        # inspection must leave the group a retryable checkpoint.
        grouped = in_open_undo(event, event_store)
        if grouped and event.event_type != "INTENT_RECORDED":
            continue
        if event.event_type in {
            "FILESYSTEM_COMMITTED",
            "PROJECTION_INTENT",
            "PROJECTION_UPDATED",
        }:
            try:
                _clear_playlist_stages(event, event_store)
            except Exception as error:  # one transaction never stops the others (0.8.65)
                failures.append(_failure(event, error))
            continue
        examined += 1
        try:
            decision = settle_open_file(event, event_store, keep_open=grouped)
            if decision is None:
                continue
            outcome, disposal = decision
        except Exception as error:  # one transaction never stops the others (0.8.65)
            failures.append(_failure(event, error))
            required += 1
            continue
        stages += disposal is not None
        if outcome == "RECOVERED_COMMITTED":
            committed += 1
        elif outcome == "RECOVERED_NOT_PROMOTED":
            not_promoted += 1
        else:
            required += 1
    rolled_forward = copies_kept = rechecked = superseded = 0
    failed_ids = {failure.operation_id for failure in failures}
    for event in event_store.list_attention(limit=1000):
        if (
            event.event_type != "RECOVERY_REQUIRED"
            or event.transaction_kind not in {"file_apply", "file_undo"}
            or event.payload.get("recovery_resolution") is not None
            or event.operation_id in failed_ids
        ):
            continue
        operation_id = event.operation_id
        try:
            if memo is not None and memo.unchanged(
                "file", operation_id, memo.fingerprint(event_store.load_transaction(operation_id))
            ):
                continue
            judged = _recheck_required(event, event_store)
        except availability.RecoveryUnavailable:
            # An inaccessible file says nothing about the outcome. Never cache that answer.
            continue
        except Exception as error:  # one transaction never stops the others (0.8.65)
            failures.append(_failure(event, error))
            continue
        stages += judged.stage_set_aside
        if judged.kind == "rolled_forward":
            rolled_forward += 1
            copies_kept += judged.copy_kept
        elif judged.kind == "not_promoted":
            rechecked += 1
        elif judged.kind == "superseded":
            superseded += 1
        else:
            _remember(memo, event_store, operation_id)
    # 0.8.65 (ASF3, L1): staged copies refused Applies of 0.8.64 left beside their songs.
    try:
        stages += set_aside_refused_stages(event_store, memo=memo)
    except Exception as error:  # statistics of a sweep, never a failed start
        diagnostic_event("refused_stage_sweep_failed", reason=f"{type(error).__name__}"[:300])
    for undo in event_store.stopped_undos():
        availability.stop_if_asked()
        try:
            if (stage := left_undo_stage(undo)) is not None:
                _retire_undo_stage(event_store, undo, stage)
        except Exception as error:  # a held or changed copy stays visible in Recovery
            diagnostic_event(
                "undo_stage_kept", operation_id=undo.operation_id, reason=type(error).__name__
            )
    for failure in failures:
        diagnostic_event(
            "file_recovery_transaction_failed",
            operation_id=failure.operation_id,
            name=failure.name,
            reason=failure.reason,
        )
    return FileRecoverySummary(
        examined=examined,
        recovered_committed=committed,
        recovered_not_promoted=not_promoted,
        recovery_required=required,
        rolled_forward=rolled_forward,
        rollback_copies_kept=copies_kept,
        rechecked_not_promoted=rechecked,
        interrupted_stages_set_aside=stages,
        superseded=superseded,
        failed=tuple(failures),
    )


def left_undo_stage(event: FileTransactionEvent) -> Path | None:
    """Inspect only the exact name recorded by the Undo. Never glob."""
    if event.transaction_kind != "file_undo":
        return None
    source = _absolute_path(event.payload.get("source"))
    staged = _absolute_path(event.payload.get("staged"))
    if staged not in undo_staging_paths(source, event.operation_id, source.suffix):
        return None
    try:
        return staged if path_present(staged) else None
    except OSError:
        return staged  # An inaccessible name isn't proof the copy went away.


def _retire_undo_stage(
    store: FileTransactionEventStore, head: FileTransactionEvent, staged: Path
) -> None:
    """A later successful Undo can leave the older failed attempt's copy behind."""
    events = store.load_transaction(head.operation_id)
    prepared = next((event for event in events if event.event_type == "PREPARED"), None)
    if not prepared or not head.parent_operation_id or events[-1] != head:
        return  # The name alone may have been occupied before the attempt.
    source, target, backup, recorded, _, original, _ = _validated_payload(prepared)
    parent = store.load_transaction(head.parent_operation_id)
    if (
        recorded != staged
        or prepared.parent_operation_id != head.parent_operation_id
        or not parent
        or parent[-1].transaction_kind != "file_apply"
        or parent[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
        or parent[-1].payload.get("manifest_document") != prepared.payload.get("manifest_document")
        or parent[-1].payload.get("after") != prepared.payload.get("before")
        or staged in (source, target, backup)
        or not _regular_file(staged)
    ):
        return
    approved = staged.lstat()
    if approved.st_nlink != 1:
        return
    data = exact_files.named_content(staged)
    # The song may be back at the old name, or still at the Apply destination.
    # A digest from the journal alone cannot replace the last surviving copy.
    for path in dict.fromkeys((source, target, backup)):
        if path == backup and data != exact_files.content(original):
            continue
        if not _regular_file(path):
            continue
        with exact_files.hold(path) as kept:
            if kept.data != data:
                continue
            exact_files.retire(
                staged,
                data,
                approved=approved,
                require_object=True,
                protect_streams=True,
                keep=kept,
                last_original=True,
            )
            return


def recovery_paths(event: FileTransactionEvent) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Use the immutable plan and the operation's own named stages for the guard."""
    manifest = deserialize_mutation_manifest(str(event.payload["manifest_document"]))
    names, roots = manifest_recovery_paths(manifest, event.operation_id)
    paths = list(names)
    for name in ("staged", "undo_safety"):
        if event.payload.get(name) is not None:
            paths.append(_absolute_path(event.payload[name]))
    return tuple(paths), roots


def manifest_recovery_paths(
    manifest: MutationManifest, operation_id: str
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Also protect unstarted group members whose manifests live in Review."""
    paths = [
        manifest.source.path,
        manifest.target_path,
        manifest.backup_path,
        manifest.staging_path,
    ]
    for companion in manifest.companions:
        paths.extend((companion.source.path, companion.target_path))
    roots = [manifest.library_root]
    for edit in manifest.playlist_edits:
        paths.extend((edit.path, playlist_backup(manifest.backup_path.parent, edit)))
        paths.extend(playlist_stage(edit, operation_id, marker) for marker in ("prior", "next"))
        roots.append(edit.library_root)
    return tuple(paths), tuple(roots)


def settle_open_file(
    event: FileTransactionEvent,
    event_store: FileTransactionEventStore,
    *,
    deadline: float | None = None,
    keep_open: bool = False,
) -> tuple[FileEventType, InterruptedStageDisposal | None] | None:
    """An offline check may leave a recovery intent, never a terminal judgement."""
    try:
        paths, roots = recovery_paths(event)
    except (KeyError, TypeError, ValueError):
        # Malformed receipts are still classified by the existing validation path.
        return _recover_incomplete(event, event_store)
    if availability.accessible(paths, folders=roots, deadline=deadline):
        try:
            with availability.checking_files(paths, folders=roots, deadline=deadline):
                return _recover_incomplete(event, event_store, keep_open=keep_open)
        except Exception as error:
            if not keep_open and not availability.unavailable(error):
                raise
    head = event_store.load_transaction(event.operation_id)[-1]
    if head.sequence == event.sequence or head.event_type == "RECOVERY_INTENT":
        availability.defer(
            event_store.session_factory, "file", event.operation_id, head.sequence, paths
        )
    return None


def _recover_incomplete(
    event: FileTransactionEvent,
    event_store: FileTransactionEventStore,
    *,
    keep_open: bool = False,
    prior_disposal: InterruptedStageDisposal | None = None,
) -> tuple[FileEventType, InterruptedStageDisposal | None]:
    """Classify one interrupted transaction from its last operative checkpoint and record it.

    0.8.65 (ASF3, H1): a transaction whose latest event is ``RECOVERY_INTENT`` is classified
    from its last checkpoint that is not a recovery event. Before, the event just before the
    intent was used, which after an interrupted re-evaluation is a ``RECOVERY_REQUIRED`` (a
    recovery event, never a checkpoint of the write).
    """

    disposal: InterruptedStageDisposal | None = None
    if event.event_type == "RECOVERY_INTENT":
        transaction = event_store.load_transaction(event.operation_id)
        checkpoint = _operative_checkpoint(transaction)
        if checkpoint is None:
            outcome: FileEventType = "RECOVERY_REQUIRED"
            recovery_source = event
        else:
            recovery_source = checkpoint
            outcome, disposal = _classify_with_stage(recovery_source, event_store)
    else:
        recovery_source = event
        event_store.append(
            operation_id=event.operation_id,
            parent_operation_id=event.parent_operation_id,
            transaction_kind=event.transaction_kind,
            event_type="RECOVERY_INTENT",
            payload=event.payload,
            occurred_at=datetime.now(UTC),
        )
        outcome, disposal = _classify_with_stage(recovery_source, event_store)
    if (
        outcome != "RECOVERY_REQUIRED"
        and recovery_source.transaction_kind == "file_undo"
        and not _remove_undo_safety(recovery_source)
    ):
        outcome = "RECOVERY_REQUIRED"
    if outcome == "RECOVERY_REQUIRED":
        availability.before_judgement()
        if keep_open:
            raise MetadataMutationError("Check the interrupted song before continuing Undo.")
    stored_outcome: FileEventType = (
        "FILESYSTEM_COMMITTED" if outcome == "RECOVERED_COMMITTED" else outcome
    )
    stored_payload = dict(event.payload)
    if stored_outcome == "FILESYSTEM_COMMITTED":
        stored_payload["filesystem_committed_at"] = datetime.now(UTC).isoformat()
        stored_payload.pop(FAILURE_KEY, None)
        stored_payload.update(undo_playlists_left(recovery_source))
    disposal = disposal or prior_disposal
    if disposal is not None:
        stored_payload[INTERRUPTED_STAGE_KEY] = disposal.document()
    event_store.append(
        operation_id=event.operation_id,
        parent_operation_id=event.parent_operation_id,
        transaction_kind=event.transaction_kind,
        event_type=stored_outcome,
        payload=stored_payload,
        occurred_at=datetime.now(UTC),
    )
    if outcome != "RECOVERY_REQUIRED":
        _clear_playlist_stages(recovery_source, event_store)
    return outcome, disposal


@dataclass(frozen=True, slots=True)
class _Judged:
    """What re-judging one recovery-required transaction at start-up did (0.8.65)."""

    kind: Literal["rolled_forward", "not_promoted", "superseded", "left"]
    stage_set_aside: bool = False
    copy_kept: bool = False


def _recheck_required(
    event: FileTransactionEvent, event_store: FileTransactionEventStore
) -> _Judged:
    """Judge a recovery-required Apply or Undo again, or say that its files can't be used now.

    ``RecoveryUnavailable`` (0.8.67): a copy of it is in use. If a step was already recorded, the
    change waits with its own Try again now. Nothing is remembered about it, so the next start
    looks again, and a group it belongs to waits too.
    """

    try:
        paths, roots = recovery_paths(event)
    except (KeyError, TypeError, ValueError):
        return _recheck_files(event, event_store)
    try:
        with availability.checking_files(paths, folders=roots):
            return _recheck_files(event, event_store)
    except Exception as error:
        if not availability.unavailable(error):
            raise
        head = event_store.load_transaction(event.operation_id)[-1]
        if head.event_type == "RECOVERY_INTENT":
            availability.defer(
                event_store.session_factory, "file", event.operation_id, head.sequence, paths
            )
        raise availability.RecoveryUnavailable from error


def _recheck_files(event: FileTransactionEvent, event_store: FileTransactionEventStore) -> _Judged:
    """Re-judge one recovery-required Apply or Undo from its files (0.7.38 to 0.8.65)."""

    operation_id = event.operation_id
    settled = _recheck_saved_playlist(event_store, operation_id)
    if settled is not None:
        return _Judged("rolled_forward" if settled == "FILESYSTEM_COMMITTED" else "not_promoted")
    if event.transaction_kind == "file_undo":
        outcome = _recheck_prepared_undo(event_store, event)
        if outcome is not None:
            return _Judged(
                "rolled_forward" if outcome == "FILESYSTEM_COMMITTED" else "not_promoted"
            )
        # 0.7.55: an Undo interrupted at its intent (its own staged or safety copy set
        # aside); roll-forward and supersession are Apply rules.
        undo_recheck = recheck_intent_stage_apply(event_store, operation_id)
        if undo_recheck is not None and undo_recheck.outcome == "RECOVERED_NOT_PROMOTED":
            return _Judged("not_promoted", undo_recheck.interrupted_stage is not None)
        set_aside = undo_recheck is not None and undo_recheck.interrupted_stage is not None
        return _Judged("left", set_aside)
    result = roll_forward_file_apply(event_store, operation_id)
    if result is not None:
        return _Judged("rolled_forward", copy_kept=result.rollback_copy_outcome == "kept")
    set_aside = False
    recheck = recheck_intent_stage_apply(event_store, operation_id)
    if recheck is not None:
        set_aside = recheck.interrupted_stage is not None
        if recheck.outcome == "RECOVERED_NOT_PROMOTED":
            return _Judged("not_promoted", set_aside)
    # 0.8.65 (ASF3): an Apply that stopped after its intent (its staged copy written, or a move
    # promoted) and could not roll back then, because its files did not answer: once they
    # prove that nothing of it stays in the file, it is closed as not promoted.
    if recheck_stopped_apply(event_store, operation_id) == "RECOVERED_NOT_PROMOTED":
        return _Judged("not_promoted", set_aside)
    if supersede_never_promoted_apply(event_store, operation_id) is not None:
        return _Judged("superseded", set_aside)
    # 0.8.61: an Apply past its intent that a later committed write of its file superseded.
    if supersede_file_apply_after_promotion(event_store, operation_id) is not None:
        return _Judged("superseded", set_aside)
    return _Judged("left", set_aside)


def _recheck_saved_playlist(
    event_store: FileTransactionEventStore, operation_id: str
) -> FileEventType | None:
    """0.9.11: end a change that an earlier start left open because another program had saved its
    playlist. Read-only until every copy and the song prove one side; the rest is what a start does
    after the program ended. None: that wasn't it, or something isn't proven."""

    events = event_store.load_transaction(operation_id)
    checkpoint = _operative_checkpoint(events)
    if (
        checkpoint is None
        or checkpoint.event_type not in _PROMOTION_CHECKPOINTS | {"PREPARED"}
        or events[-1].event_type != "RECOVERY_REQUIRED"
    ):
        return None
    try:
        source, target, backup, _, before, after, manifest = _validated_payload(checkpoint)
        if source == target or not manifest.playlist_edits:
            return None
        swaps = _playlist_checkpoint(checkpoint, manifest)
        if len(without_saved_elsewhere(swaps)) == len(swaps):
            return None
        for swap in swaps:
            require_playlist_backup(swap.edit, playlist_backup(backup.parent, swap.edit))
        applying = checkpoint.transaction_kind == "file_apply"
        base, destination = (source, target) if applying else (target, source)
        found = _optional_identity(base)
        if not _matches_identity(found, before) and (
            found is not None or not _matches_identity(_optional_identity(destination), after)
        ):
            return None
    except (CompanionFileError, MetadataMutationError, OSError, TypeError, ValueError) as error:
        check_read(error)
        return None
    outcome = retry_required_file_transaction(event_store, operation_id)
    return None if outcome == "RECOVERY_REQUIRED" else outcome


def _recheck_prepared_undo(
    store: FileTransactionEventStore, head: FileTransactionEvent
) -> FileEventType | None:
    """Prove the outcome of a previously blocked Undo without repeating any file step."""
    events = store.load_transaction(head.operation_id)
    checkpoint = _operative_checkpoint(events)
    if (
        checkpoint is None
        or checkpoint.event_type not in _PROMOTION_CHECKPOINTS | {"PREPARED"}
        or events[-1].sequence != head.sequence
        or not head.parent_operation_id
    ):
        return None
    parent = store.load_transaction(head.parent_operation_id)
    if (
        not parent
        or parent[-1].transaction_kind != "file_apply"
        or parent[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
        or parent[-1].payload.get("manifest_document")
        != checkpoint.payload.get("manifest_document")
        or parent[-1].payload.get("after") != checkpoint.payload.get("before")
    ):
        return None
    try:
        paths, folders = recovery_paths(checkpoint)
        if not availability.accessible(paths, folders=folders):
            raise availability.RecoveryUnavailable
        with availability.checking_files():
            outcome = _undo_evidence(checkpoint, store)
            if outcome is None or _undo_evidence(checkpoint, store) != outcome:
                return None
    except (
        CompanionFileError,
        FilenameRenameError,
        MetadataMutationError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        if availability.unavailable(error):
            raise availability.RecoveryUnavailable from error
        return None
    # SQLite-only resolution. Keep both events together so a stop cannot turn this
    # read-only recheck into an open operation that might clean up a file next start.
    payload = dict(checkpoint.payload)
    if outcome == "FILESYSTEM_COMMITTED":
        payload["filesystem_committed_at"] = datetime.now(UTC).isoformat()
        payload.update(undo_playlists_left(checkpoint))
    with store.session_factory.begin() as session:
        intent = store.append_in_session(
            session,
            operation_id=head.operation_id,
            transaction_kind="file_undo",
            parent_operation_id=head.parent_operation_id,
            event_type="RECOVERY_INTENT",
            payload=head.payload,
        )
        if intent.event_index != head.event_index + 1:
            raise ValueError("The tag Undo changed during recovery.")
        store.append_in_session(
            session,
            operation_id=head.operation_id,
            transaction_kind="file_undo",
            parent_operation_id=head.parent_operation_id,
            event_type=outcome,
            payload=payload,
        )
    return outcome


def _undo_evidence(
    event: FileTransactionEvent, store: FileTransactionEventStore
) -> FileEventType | None:
    source, target, backup, staged, before, after, manifest = _validated_payload(event)
    safety = _undo_safety_path(event, backup, before)
    for path in (source, target, backup, staged):
        _assert_no_reparse_components(path)
    if safety is None or not _same_content(_identity(safety), before):
        return None
    if not _same_content(_identity(backup), after):
        return None
    if path_present(staged) and not _same_content(_identity(staged), after):
        return None
    if source == target:
        if _same_content(before, after):
            return None
        current = _identity(source)
        if event.event_type == "PROMOTION_INTENT" and _matches_identity(current, after):
            return "FILESYSTEM_COMMITTED"
        if event.event_type in {"PREPARED", "PROMOTION_INTENT"} and _matches_identity(
            current, before
        ):
            return "RECOVERED_NOT_PROMOTED"
        return None
    require_playlist_roots(manifest.playlist_edits, store.session_factory)
    swaps = leave_changed_playlists(_playlist_checkpoint(event, manifest))
    for swap in swaps:
        require_playlist_backup(swap.edit, playlist_backup(backup.parent, swap.edit))
    if event.event_type == "SOURCE_REMOVAL_INTENT" and not path_present(target):
        if not _matches_identity(_identity(source), after):
            return None
        require_companion_layout(manifest, at_target=False, allow_restored_predecessors=True)
        for swap in swaps:
            require_playlist_publication(swap)
        return "FILESYSTEM_COMMITTED"
    if (
        event.event_type in {"PREPARED", "PROMOTION_INTENT"}
        and not path_present(source)
        and _matches_identity(_identity(target), before)
        and all(playlist_before_is_intact(swap) for swap in swaps)
    ):
        require_companion_layout(manifest, at_target=True)
        return "RECOVERED_NOT_PROMOTED"
    return None


def _failure(event: FileTransactionEvent, error: BaseException) -> FileRecoveryFailure:
    """The file a transaction this start could not close is about, and why (0.8.65)."""

    value = event.payload.get("source") or event.payload.get("target")
    name = Path(value).name if isinstance(value, str) and value else event.operation_id
    return FileRecoveryFailure(
        operation_id=event.operation_id,
        name=name,
        reason=f"{type(error).__name__}: {error}"[:300],
    )


def _operative_checkpoint(
    events: Sequence[FileTransactionEvent],
) -> FileTransactionEvent | None:
    """The latest event of a transaction that is a checkpoint of the write itself."""

    return next(
        (event for event in reversed(events) if event.event_type not in _RECOVERY_EVENTS), None
    )


def _remember(
    memo: RecoveryMemo | None, event_store: FileTransactionEventStore, operation_id: str
) -> None:
    """0.7.69: an entry judged now and left as it was, fingerprinted as it is now."""

    if memo is not None:
        memo.remember(
            "file", operation_id, memo.fingerprint(event_store.load_transaction(operation_id))
        )


@dataclass(frozen=True, slots=True)
class IntentStageEvidence:
    """A recovery-required Apply interrupted at its intent that its files prove not promoted.

    ``staged_copy`` is the operation's own incomplete staged copy recovery would set aside, or
    ``None`` when there is none (0.7.51).
    """

    staged_copy: Path | None


def intent_stage_not_promoted(
    events: Sequence[FileTransactionEvent], event_store: FileTransactionEventStore | None = None
) -> IntentStageEvidence | None:
    """Whether a recovery-required Apply interrupted at its intent is provably not promoted.

    Read-only (0.7.51). ``None`` when it is not provable: not an unresolved ``file_apply`` whose
    latest event is ``RECOVERY_REQUIRED``, a checkpoint past ``INTENT_RECORDED``, or files that do
    not prove it (``_assess_intent``: the source holds exactly the recorded bytes, a moved
    Apply's target does not exist, the backup holds exactly the source's bytes or nothing, and a
    staged copy is absent or provably the operation's own incomplete copy).
    """

    checkpoint = _intent_checkpoint(events)
    if checkpoint is None:
        return None
    try:
        assessment = _assess_intent(checkpoint, event_store)
    except (OSError, TypeError, ValueError, MetadataMutationError):
        return None
    if not assessment.not_promoted:
        return None
    return IntentStageEvidence(staged_copy=assessment.staged)


def recheck_intent_stage_apply(
    event_store: FileTransactionEventStore, operation_id: str
) -> IntentRecheck | None:
    """Re-evaluate a recovery-required Apply interrupted at its intent (0.7.51).

    Only when ``intent_stage_not_promoted`` proves it, read-only, first: then ``RECOVERY_INTENT``,
    the classification again (which sets aside the operation's own staged copy) and its outcome,
    ``RECOVERED_NOT_PROMOTED`` with the disposal in its payload, or ``RECOVERY_REQUIRED`` as it
    was when anything changed in between. Returns ``None``, appending nothing, when it is not
    provable. The decision of a ``RECOVERED_NOT_PROMOTED`` Apply may be applied again.
    """

    events = event_store.load_transaction(operation_id)
    if intent_stage_not_promoted(events, event_store) is None:
        return None
    latest = events[-1]
    checkpoint = _intent_checkpoint(events)
    if checkpoint is None:
        return None
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    outcome, disposal = _classify_with_stage(checkpoint, event_store)
    if (
        outcome == "RECOVERED_NOT_PROMOTED"
        and checkpoint.transaction_kind == "file_undo"
        and not _remove_undo_safety(checkpoint)
    ):
        outcome = "RECOVERY_REQUIRED"
    if outcome == "RECOVERED_NOT_PROMOTED":
        payload = {
            key: value
            for key, value in checkpoint.payload.items()
            if key not in _RECOVERY_PAYLOAD_KEYS
        }
        # 0.8.65 (ASF3, H1): the transaction's identity stays as recorded. An Apply whose
        # rollback could not read its file (a share outage at the backup) recorded an ``after``
        # with its RECOVERY_REQUIRED, and the journal refuses any later event without that same
        # ``after`` ("file transaction identity changed"): the intent's payload has none.
        if "after" in latest.payload:
            payload["after"] = latest.payload["after"]
    else:
        outcome = "RECOVERY_REQUIRED"
        payload = dict(latest.payload)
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
    return IntentRecheck(operation_id=operation_id, outcome=outcome, interrupted_stage=disposal)


# 0.8.65 (ASF3): the checkpoints of an Apply that wrote its staged copy, or promoted a move, and
# then stopped while its files did not answer, so that it could not roll back.
_STOPPED_CHECKPOINTS = frozenset({"PREPARED", "PROMOTION_INTENT", "TARGET_PROMOTED"})


def stopped_apply_not_promoted(events: Sequence[FileTransactionEvent]) -> bool:
    """Whether a recovery-required Apply that stopped after its intent left nothing in its file.

    Read-only (0.8.65, ASF3). True only for an unresolved ``file_apply`` whose latest event is
    ``RECOVERY_REQUIRED`` and whose last operative checkpoint is ``PREPARED``,
    ``PROMOTION_INTENT`` or ``TARGET_PROMOTED``, without companions or playlist updates, when
    its files prove it: the file holds exactly its recorded original bytes, the backup the same
    bytes, a move's new name is absent or holds exactly the written bytes, and the staged copy
    is absent or holds exactly the written bytes. Example: the share stopped answering between
    the staged copy and the promotion; once it answers again, the song is exactly as it was and
    only the staged copy is left.
    """

    if not events:
        return False
    latest = events[-1]
    checkpoint = _operative_checkpoint(events)
    if (
        latest.transaction_kind != "file_apply"
        or latest.event_type != "RECOVERY_REQUIRED"
        or latest.payload.get("recovery_resolution") is not None
        or checkpoint is None
        or checkpoint.event_type not in _STOPPED_CHECKPOINTS
    ):
        return False
    try:
        source, target, backup, staged, before, after, manifest = _validated_payload(checkpoint)
        if manifest.has_companion_scope or manifest.playlist_edits:
            return False
        if _optional_size(backup) != before.size_bytes or not _same_content(
            _identity(backup), before
        ):
            return False
        if _optional_size(source) != before.size_bytes or not _matches_identity(
            _optional_identity(source), before
        ):
            return False
        if (
            target != source
            and path_present(target)
            and (
                checkpoint.event_type == "PREPARED"
                or not _matches_identity(_optional_identity(target), after)
            )
        ):
            return False
        if path_present(staged) and (
            not staged.is_file() or not _same_content(_identity(staged), after)
        ):
            return False
    except (OSError, TypeError, ValueError, MetadataMutationError):
        return False
    return True


def recheck_stopped_apply(
    event_store: FileTransactionEventStore, operation_id: str
) -> FileEventType | None:
    """Close a stopped Apply that ``stopped_apply_not_promoted`` proves left nothing (0.8.65).

    Read-only first, then ``RECOVERY_INTENT``. Its own staged copy (exactly the written bytes,
    at the manifest's staged name) goes into the recovery folder, never deleted outright
    (``set_aside_interrupted_stage``), and the Apply is classified from its checkpoint again:
    a move's written copy at the new name, exactly the written bytes, is removed as an
    interrupted move's is, and the Apply is recorded ``RECOVERED_NOT_PROMOTED``. Anything that
    changed in between leaves it ``RECOVERY_REQUIRED``. Returns ``None``, appending nothing,
    when it is not proven.
    """

    events = event_store.load_transaction(operation_id)
    if not stopped_apply_not_promoted(events):
        return None
    latest = events[-1]
    checkpoint = _operative_checkpoint(events)
    if checkpoint is None:
        return None
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    source, target, backup, staged, before, after, manifest = _validated_payload(checkpoint)
    disposal: InterruptedStageDisposal | None = None
    outcome: FileEventType = "RECOVERY_REQUIRED"
    staged_present = path_present(staged)
    if staged_present:
        disposal = _set_aside_own_stage(
            staged, after, manifest, backup, checkpoint.operation_id, "staged_copy_of_stopped_apply"
        )
    if disposal is not None or not staged_present:
        outcome = _classify(checkpoint, event_store)
    if outcome == "RECOVERED_COMMITTED":  # the file changed in between: never guessed
        outcome = "RECOVERY_REQUIRED"
    if outcome == "RECOVERED_NOT_PROMOTED" and source == target:
        # A hidden ".<name>.rollback" copy an earlier rollback left (0.7.37) goes when it holds
        # exactly the original, which the verified backup keeps too.
        dispose_rollback_copy(source, before)
    payload = dict(latest.payload)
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
    return outcome


def _set_aside_own_stage(
    staged: Path,
    after: SourceIdentity,
    manifest: MutationManifest,
    backup: Path,
    operation_id: str,
    reason: str,
) -> InterruptedStageDisposal | None:
    """Move an Apply's own complete staged copy into the recovery folder (0.8.65, ASF3 L1).

    Only the file at the manifest's staged name holding exactly the written bytes moves.
    """

    try:
        if (
            staged != manifest.staging_path
            or not staged.is_file()
            or not _same_content(_identity(staged), after)
        ):
            return None
    except (OSError, MetadataMutationError):
        return None
    return set_aside_interrupted_stage(
        staged=staged,
        backup_root=backup.parent.parent,
        operation_id=operation_id,
        manifest_id=manifest.manifest_id,
        source=manifest.source.path,
        reason=reason,
        remove=remove_verified_file_by_handle,
    )


def set_aside_refused_stages(
    event_store: FileTransactionEventStore, *, memo: RecoveryMemo | None = None
) -> int:
    """Move the staged copies refused Applies left beside their songs (0.8.65, ASF3 L1).

    Before 0.8.65 an Apply refused after its staged copy (the file changed after staging, or a
    move's new name appeared) closed ``ABORTED`` and left the copy, a whole audio file with the
    new tags under a hidden name, where nothing listed or removed it. Each ``ABORTED`` Apply
    whose ``PREPARED`` checkpoint names a staged copy that still holds exactly the written
    bytes has it moved into the recovery folder, never deleted outright. Through the journal's
    event type index (``ix_file_event_type_sequence``); with ``memo`` (start-up) an Apply
    looked at once is not looked at again while its entry lasts. Returns how many moved.
    """

    moved = 0
    for operation_id in event_store.aborted_apply_ids(limit=1000):
        if memo is not None and memo.unchanged("refused-stage", operation_id, "looked"):
            continue
        try:
            events = event_store.load_transaction(operation_id)
            prepared = next(
                (event for event in reversed(events) if event.event_type == "PREPARED"), None
            )
            left = False
            if prepared is not None and events[-1].event_type == "ABORTED":
                _source, _target, backup, staged, _before, after, manifest = _validated_payload(
                    prepared
                )
                if path_present(staged):
                    disposal = _set_aside_own_stage(
                        staged,
                        after,
                        manifest,
                        backup,
                        operation_id,
                        "staged_copy_of_refused_apply",
                    )
                    moved += disposal is not None
                    left = disposal is None and path_present(staged)
        except Exception as error:  # one transaction never stops the others (0.8.65)
            diagnostic_event(
                "refused_stage_not_set_aside",
                operation_id=operation_id,
                reason=f"{type(error).__name__}: {error}"[:300],
            )
            continue
        if memo is not None and not left:
            memo.remember("refused-stage", operation_id, "looked")
    return moved


def _intent_checkpoint(events: Sequence[FileTransactionEvent]) -> FileTransactionEvent | None:
    """The ``INTENT_RECORDED`` checkpoint of an unresolved recovery-required Apply, else None."""

    if not events:
        return None
    latest = events[-1]
    if (
        latest.transaction_kind not in {"file_apply", "file_undo"}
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


def file_apply_write_is_complete(events: Sequence[FileTransactionEvent]) -> bool:
    """Whether a recovery-blocked Apply's write is provably complete (read-only, 0.7.38).

    True only for a ``file_apply`` whose latest event is ``RECOVERY_REQUIRED`` (not an
    append-only "superseded" resolution) or ``RECOVERY_INTENT``, whose last operative checkpoint
    is a promotion (``PROMOTION_INTENT``, ``TARGET_PROMOTED`` or ``SOURCE_REMOVAL_INTENT``), and
    whose files show the finished write: the destination holds exactly the recorded after bytes
    (size and SHA-256), the transaction backup holds exactly the before bytes, a moved Apply's
    original path is gone, and any staged copy left over holds exactly the after bytes. Bytes
    that match neither side, a missing destination or a missing or changed backup are never
    rolled forward.
    """

    checkpoint = _roll_forward_checkpoint(events)
    return checkpoint is not None and _apply_write_is_complete(checkpoint)


def roll_forward_file_apply(
    event_store: FileTransactionEventStore, operation_id: str
) -> FileRollForward | None:
    """Record a recovery-blocked Apply as committed when its exact bytes prove it (0.7.38).

    Example (Full Auto on a NAS): the in-place
    promotion succeeded, reopening the new file for the durability flush hit a sharing violation
    (Plex was reading it), and the rollback that followed could not replace the file either. The
    transaction closed ``RECOVERY_REQUIRED`` although the file held exactly the approved bytes,
    and nothing ever looked at it again. This records ``RECOVERY_INTENT`` (for a
    ``RECOVERY_REQUIRED`` head) and ``FILESYSTEM_COMMITTED`` with the promotion checkpoint's
    payload, so the usual projection finishes Library and Review and Undo stays available. It
    never writes media: it only removes the operation's own staged copy and its hidden
    ``.<name>.rollback`` copy, each only while it holds exactly the bytes the verified backup or
    the destination also holds. Returns ``None``, appending nothing, when the write is not
    provable (``file_apply_write_is_complete``).
    """

    events = event_store.load_transaction(operation_id)
    checkpoint = _roll_forward_checkpoint(events)
    if checkpoint is None or not _apply_write_is_complete(checkpoint):
        return None
    latest = events[-1]
    if latest.event_type == "RECOVERY_REQUIRED":
        event_store.append(
            operation_id=latest.operation_id,
            parent_operation_id=latest.parent_operation_id,
            transaction_kind=latest.transaction_kind,
            event_type="RECOVERY_INTENT",
            payload=latest.payload,
            occurred_at=datetime.now(UTC),
        )
        # The evidence is read again under the durable intent; a change in between closes the
        # recheck as it found it.
        if not _apply_write_is_complete(checkpoint):
            event_store.append(
                operation_id=latest.operation_id,
                parent_operation_id=latest.parent_operation_id,
                transaction_kind=latest.transaction_kind,
                event_type="RECOVERY_REQUIRED",
                payload=latest.payload,
                occurred_at=datetime.now(UTC),
            )
            return None
    source, target, _backup, staged, before, after, _manifest = _validated_payload(checkpoint)
    if staged.exists():
        # A moved promotion publishes by hard link; a staging link it could not unlink is a
        # second name of the destination's bytes.
        _remove_verified_copy(staged, after)
    rollback_copy = rollback_copy_path(source)
    rollback_outcome = dispose_rollback_copy(source, before)
    committed_at = datetime.now(UTC)
    payload = {
        key: value for key, value in checkpoint.payload.items() if key not in _RECOVERY_PAYLOAD_KEYS
    }
    payload["filesystem_committed_at"] = committed_at.isoformat()
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="FILESYSTEM_COMMITTED",
        payload=payload,
        occurred_at=committed_at,
    )
    return FileRollForward(
        operation_id=operation_id,
        target=target,
        committed_at=committed_at,
        rollback_copy=rollback_copy,
        rollback_copy_outcome=rollback_outcome,
    )


def dispose_rollback_copy(source: Path, before: SourceIdentity) -> RollbackCopyOutcome:
    """Remove the hidden rollback copy beside ``source`` only when it is exactly ``before``.

    An Apply rollback copies the verified backup to ``.<name>.rollback`` and renames it over the
    file; when that rename fails the copy stays behind, hidden on the NAS and from Plex and
    skipped by scans (0.7.29). Its bytes are exactly the original the transaction's verified
    backup in the recovery folder also holds, so it is removed the way the transaction services
    remove their own staged copies: through the opened, re-verified file handle, never by path.
    A copy with any other bytes (an older operation's, or unknown) is kept and reported. Every
    caller has just verified that the transaction backup holds exactly ``before``. Since 0.7.60
    both names a rollback copy may have are looked at (``rollback_copy_paths``).
    """

    outcomes = [_dispose_rollback_copy_at(copy, before) for copy in rollback_copy_paths(source)]
    if "kept" in outcomes:
        return "kept"
    return "removed" if "removed" in outcomes else "absent"


def _dispose_rollback_copy_at(copy: Path, before: SourceIdentity) -> RollbackCopyOutcome:
    try:
        if not copy.exists() and not copy.is_symlink():
            return "absent"
        if (
            copy.is_symlink()
            or not copy.is_file()
            or copy.stat().st_size != before.size_bytes
            or _content_digest(copy) != (before.size_bytes, before.sha256_hex)
            or not remove_verified_file_by_handle(
                copy, lambda descriptor: _descriptor_matches(descriptor, before)
            )
        ):
            return "kept"
        return "kept" if copy.exists() else "removed"
    except (MetadataMutationError, OSError, ValueError):
        return "kept"


@read_slot()
def _content_digest(path: Path) -> tuple[int, str]:
    """Size and SHA-256 of a regular file that has no media suffix (the rollback copy)."""

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        before = os.fstat(descriptor)
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        after = os.fstat(descriptor)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise OSError("The file changed while it was read.")
        return after.st_size, digest.hexdigest()
    finally:
        os.close(descriptor)


def _roll_forward_checkpoint(
    events: Sequence[FileTransactionEvent],
) -> FileTransactionEvent | None:
    if not events:
        return None
    latest = events[-1]
    if (
        latest.transaction_kind != "file_apply"
        or latest.event_type not in _RECOVERY_EVENTS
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


def _apply_write_is_complete(event: FileTransactionEvent) -> bool:
    try:
        if event.transaction_kind != "file_apply":
            return False
        source, target, backup, staged, before, after, manifest = _validated_payload(event)
        if source != target and (
            event.payload.get("source_removal_authorized") is not True
            or source.exists()
            or source.is_symlink()
        ):
            return False
        staged_present = staged.exists()
        # Sizes first: an old head whose file was written again is refused without hashing.
        if (
            not _size_matches(target, after)
            or not _size_matches(backup, before)
            or (staged_present and not _size_matches(staged, after))
        ):
            return False
        target_identity = _retry_access_denied(lambda: _identity(target))
        if not _matches_identity(target_identity, after):
            return False
        if not _same_content(_identity(backup), before):
            return False
        require_companion_layout(manifest, at_target=True)
        for swap in _playlist_checkpoint(event, manifest):
            require_playlist_backup(swap.edit, playlist_backup(backup.parent, swap.edit))
            require_playlist_publication(swap)
        return not staged_present or _same_content(_identity(staged), after)
    except (CompanionFileError, MetadataMutationError, OSError, TypeError, ValueError):
        return False


def _size_matches(path: Path, expected: SourceIdentity) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_size == expected.size_bytes


def _remove_verified_copy(path: Path, expected: SourceIdentity) -> bool:
    try:
        return _remove_verified_stage(path, expected) and not path.exists()
    except (availability.RecoveryUnavailable, MetadataMutationError, OSError, ValueError):
        return False


def retry_required_file_transaction(
    event_store: FileTransactionEventStore, operation_id: str
) -> FileEventType:
    """Re-evaluate one legacy recovery block from its last operative checkpoint."""

    transaction = event_store.load_transaction(operation_id)
    if not transaction or transaction[-1].event_type != "RECOVERY_REQUIRED":
        raise ValueError("File transaction is not waiting for recovery re-evaluation.")
    recovery_source = next(
        (
            event
            for event in reversed(transaction)
            if event.event_type not in {"RECOVERY_INTENT", "RECOVERY_REQUIRED"}
        ),
        None,
    )
    if recovery_source is None:
        raise ValueError("File transaction has no operative recovery checkpoint.")
    latest = transaction[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type="RECOVERY_INTENT",
        payload=latest.payload,
        occurred_at=datetime.now(UTC),
    )
    outcome, disposal = _classify_with_stage(recovery_source, event_store)
    if (
        outcome != "RECOVERY_REQUIRED"
        and recovery_source.transaction_kind == "file_undo"
        and not _remove_undo_safety(recovery_source)
    ):
        outcome = "RECOVERY_REQUIRED"
    stored_outcome: FileEventType = (
        "FILESYSTEM_COMMITTED" if outcome == "RECOVERED_COMMITTED" else outcome
    )
    payload = dict(latest.payload)
    if stored_outcome == "FILESYSTEM_COMMITTED":
        payload["filesystem_committed_at"] = datetime.now(UTC).isoformat()
        payload.pop(FAILURE_KEY, None)
        payload.update(undo_playlists_left(recovery_source))
    if disposal is not None:
        # 0.7.51: the Apply's own incomplete staged copy was set aside on this recheck.
        payload[INTERRUPTED_STAGE_KEY] = disposal.document()
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=latest.parent_operation_id,
        transaction_kind=latest.transaction_kind,
        event_type=stored_outcome,
        payload=payload,
        occurred_at=datetime.now(UTC),
    )
    if outcome != "RECOVERY_REQUIRED":
        _clear_playlist_stages(recovery_source, event_store)
    return stored_outcome


def _classify_with_stage(
    event: FileTransactionEvent,
    event_store: FileTransactionEventStore,
) -> tuple[FileEventType, InterruptedStageDisposal | None]:
    """Classify a checkpoint; an intent-only one may set aside its staged copy (0.7.51)."""

    if event.event_type == "INTENT_RECORDED":
        try:
            return _classify_intent(event, event_store)
        except (OSError, TypeError, ValueError, MetadataMutationError) as error:
            check_read(error)
            return "RECOVERY_REQUIRED", None
    return _classify(event, event_store), None


def _classify(event: FileTransactionEvent, event_store: FileTransactionEventStore) -> FileEventType:
    try:
        if event.event_type == "INTENT_RECORDED":
            return _classify_intent(event, event_store)[0]
        source, target, backup, staged, before, after, manifest = _validated_payload(event)
        expected_backup = before if event.transaction_kind == "file_apply" else after
        applying = event.transaction_kind == "file_apply"
        if not backup.is_file() or not _same_content(_identity(backup), expected_backup):
            return "RECOVERY_REQUIRED"
        if source == target:
            return _classify_same_path(event, source, staged, before, after)
        require_playlist_roots(manifest.playlist_edits, event_store.session_factory)
        playlist_swaps = _playlist_checkpoint(event, manifest)
        for swap in playlist_swaps:
            require_playlist_backup(swap.edit, playlist_backup(backup.parent, swap.edit))
        base, destination = (
            (source, target) if event.transaction_kind == "file_apply" else (target, source)
        )
        base_identity = _optional_identity(base)
        destination_identity = _optional_identity(destination)
        if (
            (
                event.event_type == "SOURCE_REMOVAL_INTENT"
                or (
                    event.transaction_kind == "file_apply"
                    and event.payload.get("source_removal_authorized") is True
                    and event.event_type in {"PROMOTION_INTENT", "TARGET_PROMOTED"}
                )
            )
            and base_identity is None
            and _matches_identity(destination_identity, after)
        ):
            require_companion_layout(
                manifest, at_target=applying, allow_restored_predecessors=not applying
            )
            if not applying:
                # 0.9.10: what something else saved since stays as it is.
                playlist_swaps = leave_changed_playlists(playlist_swaps)
                # 0.9.9: an Undo that puts back only its own lines checks its staged bytes first.
                for swap in playlist_swaps:
                    require_shared_undo_stage(swap)
                    require_own_lines_stage(
                        swap,
                        manifest_songs(manifest),
                        backup.parent,
                        partial(
                            event_store.shared_playlist_lines,
                            event.parent_operation_id or event.operation_id,
                        ),
                    )
            if not settle_or_keep(
                event_store.session_factory,
                playlist_swaps,
                event.operation_id,
                backups=backup.parent,
                commit=True,
            ):
                return "RECOVERY_REQUIRED"
            return _committed(event, source, before)
        if _matches_identity(base_identity, before) and (
            _matches_identity(destination_identity, after)
            or (
                # 0.8.67: an earlier recovery took the second copy away and ended before it
                # could record that. The steps before it are repeated; each finds its work done.
                destination_identity is None
                and event.event_type in {"TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"}
            )
        ):
            if event.event_type == "SOURCE_REMOVAL_INTENT":
                sessions, change = event_store.session_factory, event.operation_id
                if not (
                    settle_or_keep(
                        sessions, playlist_swaps, change, backups=backup.parent, commit=False
                    )
                    if applying
                    else take_undo_back(sessions, playlist_swaps, change, backups=backup.parent)
                ):
                    return "RECOVERY_REQUIRED"
                if not recover_companion_layout(
                    manifest,
                    at_target=not applying,
                    operation_id=event.operation_id,
                    allow_restored_predecessors=not applying,
                ):
                    return "RECOVERY_REQUIRED"
            else:
                if not all(playlist_was_never_published(swap) for swap in playlist_swaps):
                    return "RECOVERY_REQUIRED"
                require_companion_layout(
                    manifest, at_target=not applying, allow_restored_predecessors=not applying
                )
            if destination_identity is None:
                pass
            elif (
                os.name != "nt"
                and applying
                and (manifest.has_companion_scope or playlist_swaps)
                and event.event_type == "SOURCE_REMOVAL_INTENT"
            ):
                _retire_recovered_destination(destination, after, operation_id=event.operation_id)
            elif not _remove_verified_stage(destination, after):
                return "RECOVERY_REQUIRED"
            if path_present(destination):
                return "RECOVERY_REQUIRED"
            if staged.exists() and not _remove_verified_stage(staged, after):
                return "RECOVERY_REQUIRED"
            return "RECOVERED_NOT_PROMOTED"
        if (
            event.event_type in {"PREPARED", "PROMOTION_INTENT"}
            and _matches_identity(base_identity, before)
            and destination_identity is None
        ):
            if not all(playlist_was_never_published(swap) for swap in playlist_swaps):
                return "RECOVERY_REQUIRED"
            require_companion_layout(
                manifest, at_target=not applying, allow_restored_predecessors=not applying
            )
            if staged.exists() and not _remove_verified_stage(staged, after):
                return "RECOVERY_REQUIRED"
            return "RECOVERED_NOT_PROMOTED"
        return "RECOVERY_REQUIRED"
    except (
        CompanionFileError,
        FilenameRenameError,
        MetadataMutationError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        check_read(error)
        return "RECOVERY_REQUIRED"


@dataclass(frozen=True, slots=True)
class _IntentAssessment:
    """What an intent-only checkpoint proves, read-only (0.7.51).

    ``not_promoted`` holds when the source still holds exactly the recorded bytes, a moved
    Apply's target does not exist, the backup holds exactly the source's bytes or does not exist,
    and the staged copy is absent or (an Apply only) provably the operation's own incomplete copy:
    then ``stage_reason`` says why it may be set aside.
    """

    not_promoted: bool
    manifest: MutationManifest | None = None
    staged: Path | None = None
    stage_reason: str | None = None
    # 0.7.55: which of the operation's own incomplete copies ``staged`` is: its staged copy (an
    # Apply's or an Undo's), an Apply's partial backup, or an Undo's partial safety copy.
    artifact_kind: str = "staged_copy"
    inspected: InspectedCopy | None = None
    # 0.9.9: the playlist copies it had prepared and not recorded (the playlists are untouched).
    playlist_stages: tuple[NfoFileSnapshot, ...] = ()


def _classify_intent(
    event: FileTransactionEvent,
    event_store: FileTransactionEventStore,
) -> tuple[FileEventType, InterruptedStageDisposal | None]:
    """Classify an intent-only checkpoint, setting aside a proven incomplete staged copy.

    Before 0.7.51 any staged copy left at intent stage made the Apply ``RECOVERY_REQUIRED``
    forever. Now an Apply's staged copy that ``_intent_stage_reason`` proves to be the operation's
    own copy is moved into the managed recovery folder (``interrupted_stage``), never deleted,
    and the Apply is ``RECOVERED_NOT_PROMOTED``; the disposal is returned for the journal.

    0.7.55 (the 0.7.51 limits): the same holds for an Undo's own incomplete staged copy (a copy
    of some or all of the Apply's backup bytes), an Apply's partial backup (a strict prefix of the
    source's bytes, the copy interrupted; it would also block every retry of the decision, whose
    manifest reuses the backup slot) and an Undo's partial safety copy (a strict prefix of the
    file it was copying). One such copy per operation; any other evidence stays for attention.
    """

    assessment = _assess_intent(event, event_store)
    if not assessment.not_promoted or assessment.manifest is None:
        return "RECOVERY_REQUIRED", None
    manifest = assessment.manifest
    if not discard_unrecorded_stages(assessment.playlist_stages, event.operation_id):
        return "RECOVERY_REQUIRED", None
    backup_root = platform_paths.managed_path(manifest.backup_path).parent.parent
    if assessment.staged is not None and assessment.stage_reason is not None:
        disposal = set_aside_interrupted_stage(
            staged=assessment.staged,
            backup_root=backup_root,
            operation_id=event.operation_id,
            manifest_id=manifest.manifest_id,
            source=manifest.source.path,
            reason=assessment.stage_reason,
            remove=remove_verified_file_by_handle,
            kind=assessment.artifact_kind,
            inspected=assessment.inspected,
        )
        if disposal is None:
            return "RECOVERY_REQUIRED", None
        # The file the operation started from is read again: nothing may have changed it while
        # the copy was moved (an Apply's source, an Undo's restored target).
        base, expected = _intent_base(event, manifest)
        if not _matches_identity(_optional_identity(base), expected):
            return "RECOVERY_REQUIRED", disposal
        if event.transaction_kind == "file_undo":  # its first name, when it got its own by a link
            _remove_begun_undo_copy(event, manifest)
        return "RECOVERED_NOT_PROMOTED", disposal
    if event.transaction_kind == "file_undo":
        _remove_begun_undo_copy(event, manifest)
    return "RECOVERED_NOT_PROMOTED", recorded_disposal(backup_root, event.operation_id)


def _remove_begun_undo_copy(event: FileTransactionEvent, manifest: MutationManifest) -> None:
    """Remove what an Undo had begun to copy beside the song when the program ended (0.8.67).

    Before publication ``_durable_copy`` writes ``.<staged name>.<token>.tmp``. A mount without
    links or exclusive moves may also have a partial copy at the staged name, checked separately.
    The temporary copy has the operation's id in the staged name. It is
    removed only under exactly that name and while it holds nothing but the start of the original,
    which the backup keeps. The caller has proved that the song is whole.
    """

    staged = _absolute_path(event.payload.get("staged"))
    original = platform_paths.managed_path(manifest.backup_path)

    @read_slot()
    def begun(descriptor: int) -> bool:
        os.lseek(descriptor, 0, os.SEEK_SET)
        with os.fdopen(descriptor, "rb", closefd=False) as copy, original.open("rb") as whole:
            while chunk := copy.read(1024 * 1024):
                if whole.read(len(chunk)) != chunk:
                    return False
        return True

    name = re.compile(re.escape(f".{staged.name}.") + r"[0-9a-f]{32}\.tmp")
    with suppress(OSError):  # it is hidden and harmless; the song's own recovery goes on
        for found in [entry.name for entry in os.scandir(staged.parent)]:
            if name.fullmatch(found):
                remove_verified_file_by_handle(staged.with_name(found), begun)


def _intent_base(
    event: FileTransactionEvent, manifest: MutationManifest
) -> tuple[Path, SourceIdentity]:
    """The file an intent-only operation started from and its recorded bytes."""

    if event.transaction_kind == "file_apply":
        return manifest.source.path, manifest.source
    before = _source_identity(event.payload.get("before"))
    return before.path, before


def _intent_paths(
    event: FileTransactionEvent,
) -> tuple[MutationManifest, SourceIdentity, Path, Path, Path]:
    """Validate the initial paths, including before a stage has been prepared."""
    payload = event.payload
    manifest_document = payload.get("manifest_document")
    if not isinstance(manifest_document, str):
        raise ValueError("File recovery manifest is missing.")
    manifest = deserialize_mutation_manifest(manifest_document)
    source = _absolute_path(payload.get("source"))
    target = _absolute_path(payload.get("target"))
    backup = _absolute_path(payload.get("backup"))
    staged = _absolute_path(payload.get("staged"))
    before = _source_identity(payload.get("before"))
    if source != manifest.source.path or target != manifest.target_path:
        raise ValueError("File recovery paths do not match the immutable manifest.")
    if backup != manifest.backup_path:
        raise ValueError("File recovery backup does not match the immutable manifest.")
    if event.transaction_kind == "file_apply":
        if before != manifest.source or staged != manifest.staging_path:
            raise ValueError("File Apply intent does not match the immutable manifest.")
        base = source
        destination = target
    else:
        if (
            before.path != target
            or staged.parent != source.parent
            or event.operation_id not in staged.name
        ):
            raise ValueError("File Undo intent is outside its operation boundary.")
        base = target
        destination = source
    return manifest, before, staged, base, destination


def recorded_copies(event: FileTransactionEvent) -> list[tuple[Path, str]]:
    """Locations to display only. An intent cannot prove which copies still exist."""
    manifest, before, staged, _, _ = _intent_paths(event)
    copies = [(platform_paths.managed_path(manifest.backup_path), "Original backup")]
    if event.transaction_kind == "file_undo":
        safety = _undo_safety_path(event, manifest.backup_path, before)
        if safety is not None:
            copies.append((safety, "Copy saved before Undo"))
    copies.append((staged, "Staged copy"))
    return copies


def _assess_intent(
    event: FileTransactionEvent, event_store: FileTransactionEventStore | None = None
) -> _IntentAssessment:
    """Read-only evidence of an intent-only checkpoint (``_IntentAssessment``).

    0.9.9: also the playlist copies the operation had prepared. Before, any such copy left the
    song waiting for a person, and with it every song its group had already moved: their lines
    in the playlist named files that were gone."""

    assessment = _assess_song_intent(event)
    manifest = assessment.manifest
    if manifest is None or not assessment.not_promoted:
        return assessment
    recovery = platform_paths.managed_path(manifest.backup_path).parent
    changes = playlist_changes(manifest)
    try:
        stages = [
            stage
            for edit in manifest.playlist_edits
            for stage in unrecorded_playlist_stages(
                edit,
                event.operation_id,
                playlist_backup(recovery, edit),
                changes,
                undo=event.transaction_kind == "file_undo",
                others=partial(event_store.shared_playlist_lines, event.parent_operation_id, edit)
                if event_store is not None and event.parent_operation_id
                else lambda **_: (),
            )
        ]
    except (CompanionFileError, MetadataMutationError, OSError, ValueError) as error:
        check_read(error)
        return _IntentAssessment(not_promoted=False)
    return replace(assessment, playlist_stages=tuple(stages))


def _assess_song_intent(event: FileTransactionEvent) -> _IntentAssessment:
    """What an intent-only checkpoint's song and its copies prove."""

    manifest, before, staged, base, destination = _intent_paths(event)
    backup = manifest.backup_path
    refused = _IntentAssessment(not_promoted=False)
    # Sizes first: a file written again since is refused without hashing.
    base_size = _optional_size(base)
    if base_size != before.size_bytes or not _matches_identity(_optional_identity(base), before):
        return refused
    if destination != base and (destination.exists() or destination.is_symlink()):
        return refused
    staged_present = staged.exists() or staged.is_symlink()
    recorded_backup = backup
    backup = platform_paths.managed_path(recorded_backup)
    if backup.exists() or backup.is_symlink():
        exact_backup = _optional_size(backup) == manifest.source.size_bytes and _same_content(
            _identity(backup), manifest.source
        )
        if not exact_backup:
            # 0.7.55: an Apply interrupted while it copied the source into its backup.
            if event.transaction_kind != "file_apply" or staged_present:
                return refused
            prefix = _inspect_copy(backup, of=base, size=before.size_bytes)
            if prefix is None:
                return refused
            return _IntentAssessment(
                not_promoted=True,
                manifest=manifest,
                staged=backup,
                stage_reason="partial_backup_prefix_of_source",
                artifact_kind="partial_backup",
                inspected=prefix,
            )
    if event.transaction_kind == "file_undo":
        safety = _undo_safety_path(event, recorded_backup, before)
        if safety is not None and (safety.exists() or safety.is_symlink()):
            exact_safety = _optional_size(safety) == before.size_bytes and _same_content(
                _identity(safety), before
            )
            if not exact_safety:
                # 0.7.55: an Undo interrupted while it copied the file into its safety copy.
                if staged_present:
                    return refused
                prefix = _inspect_copy(safety, of=base, size=before.size_bytes)
                if prefix is None:
                    return refused
                return _IntentAssessment(
                    not_promoted=True,
                    manifest=manifest,
                    staged=safety,
                    stage_reason="partial_undo_safety_prefix_of_file",
                    artifact_kind="partial_undo_safety",
                    inspected=prefix,
                )
    if not staged_present:
        return _IntentAssessment(not_promoted=True, manifest=manifest)
    inspected = None
    if event.transaction_kind == "file_apply":
        reason = _intent_stage_reason(staged, manifest)
    else:
        reason = _undo_stage_reason(staged, event, manifest)
        if reason is not None:
            inspected = _inspect_copy(staged, of=backup, size=manifest.source.size_bytes, full=True)
            if inspected is None:
                return refused
    if reason is None:
        return refused
    return _IntentAssessment(
        not_promoted=True,
        manifest=manifest,
        staged=staged,
        stage_reason=reason,
        inspected=inspected,
    )


def _regular_file(path: Path) -> bool:
    """A regular file that is no link or reparse point (and has none in its path)."""

    try:
        _assert_no_reparse_components(path)
        metadata = path.lstat()
    except (MetadataMutationError, OSError) as error:
        check_read(error)
        return False
    attributes = getattr(metadata, "st_file_attributes", 0)
    return stat.S_ISREG(metadata.st_mode) and not attributes & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
    )


def _is_partial_copy(copy: Path, *, of: Path, size: int) -> bool:
    """Whether ``copy`` is a strict prefix of ``of``'s bytes: an interrupted copy (0.7.55).

    A regular file shorter than ``size`` (the recorded size of ``of``) whose every byte equals
    the start of ``of``. Read-only; reads at most the copy's length of both files.
    """

    return _inspect_copy(copy, of=of, size=size) is not None


@read_slot()
def _inspect_copy(copy: Path, *, of: Path, size: int, full: bool = False) -> InspectedCopy | None:
    """Bind a prefix (also a complete Undo stage when requested) to the inspected file."""
    if not _regular_file(copy) or not _regular_file(of):
        return None
    try:
        with copy.open("rb") as left, of.open("rb") as right:
            held = exact_files.Opened(left.fileno())
            opened = held.info
            if (
                not held.at(copy)
                or opened.st_size > size
                or (opened.st_size == size and not full)
                or os.fstat(right.fileno()).st_size != size
            ):
                return None
            remaining = opened.st_size
            digest = hashlib.sha256()
            while remaining > 0:
                chunk = left.read(min(1024 * 1024, remaining))
                if not chunk or right.read(len(chunk)) != chunk:
                    return None
                digest.update(chunk)
                remaining -= len(chunk)
            if left.read(1) or os.fstat(left.fileno()).st_mtime_ns != opened.st_mtime_ns:
                return None
            return InspectedCopy(opened, digest.hexdigest())
    except OSError as error:
        check_read(error)
        return None


def _undo_safety_path(
    event: FileTransactionEvent, backup: Path, before: SourceIdentity
) -> Path | None:
    """An Undo's safety copy, exactly where its operation names it, or None."""

    value = event.payload.get("undo_safety")
    if value is None:
        return None
    safety = _absolute_path(value)
    expected = undo_safety_paths(backup, event.operation_id, before.path.suffix)
    if value not in tuple(str(path) for path in expected):
        raise ValueError("File Undo safety copy is outside its operation boundary.")
    return platform_paths.managed_path(safety)


def _undo_stage_reason(
    staged: Path, event: FileTransactionEvent, manifest: MutationManifest
) -> str | None:
    """Why a staged copy left at an Undo's intent is the Undo's own incomplete copy (0.7.55).

    The Undo copies the Apply's verified backup to
    ``.<name stem>.<operation id>.undo-stage<suffix>`` beside the original path and records
    ``PREPARED`` only after the copy verifies; a copy at
    exactly that path must be a regular file no larger than the backup, distinct from the
    source, target and backup paths. The caller also compares every byte with the backup.
    """

    source = _absolute_path(event.payload.get("source"))
    # 0.7.60: the bounded name, or the pre-0.7.60 one an earlier release's Undo used.
    expected = undo_staging_paths(source, event.operation_id, source.suffix)
    if staged not in expected or normalize_path(staged) in {
        normalize_path(manifest.source.path),
        normalize_path(manifest.target_path),
        normalize_path(manifest.backup_path),
        normalize_path(platform_paths.managed_path(manifest.backup_path)),
    }:
        return None
    if not _regular_file(staged):
        return None
    size = _optional_size(staged)
    if size is None or size > manifest.source.size_bytes:
        return None
    return "not_larger_than_backup"


def _intent_stage_reason(staged: Path, manifest: MutationManifest) -> str | None:
    """Why a staged copy left at intent stage is the operation's own incomplete copy, or None.

    The copy must be exactly the staging path of the immutable manifest (its own invariants put
    it in the target's folder, named ``.<target stem>.<manifest id>.stage<suffix>``, the stem
    shortened since 0.7.60 when the name would exceed a file-system limit), a regular
    file that is no link or reparse point and none of the source, target or backup paths. It is
    incomplete when it is not larger than the source it copies (``not_larger_than_source``: the
    copy step writes the source's bytes in order, and the Apply never recorded a result) or when
    it is not a complete verified result (``not_a_verified_result``: its audio payload is not the
    source's or the managed values do not read back). A larger copy that verifies completely is
    a finished write that lost its checkpoint, and stays for attention.

    0.9.9: not for an Apply that changes playlist lines (``finished_but_not_recorded``). The
    other songs of its group wait for this one, and until they go back, or it is written, the
    playlist's lines for them are wrong.
    """

    try:
        name = staged.name
        if (
            staged != manifest.staging_path
            or staged.parent != manifest.target_path.parent
            or not name.startswith(".")
            or manifest.manifest_id not in name
            or not name.endswith(f".stage{manifest.target_path.suffix}")
            or normalize_path(staged)
            in {
                normalize_path(manifest.source.path),
                normalize_path(manifest.target_path),
                normalize_path(manifest.backup_path),
                normalize_path(platform_paths.managed_path(manifest.backup_path)),
            }
        ):
            return None
        _assert_no_reparse_components(staged)
        metadata = staged.lstat()
        attributes = getattr(metadata, "st_file_attributes", 0)
        if not stat.S_ISREG(metadata.st_mode) or attributes & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
        ):
            return None
        if manifest.managed_values.inbox is not None and metadata.st_size:
            # An Inbox write can fit entirely in existing padding. Its title and artist
            # are labels, so the release verifier below cannot prove this copy incomplete.
            # Without a PREPARED digest leave it and the original for inspection.
            return None
        if metadata.st_size <= manifest.source.size_bytes:
            return "not_larger_than_source"
        if not _staged_copy_verifies(staged, manifest):
            return "not_a_verified_result"
        if manifest.playlist_edits or manifest.playlist_bulk_undo:
            return "finished_but_not_recorded"
    except (MetadataMutationError, OSError, ValueError) as error:
        check_read(error)
        return None
    return None


def _staged_copy_verifies(staged: Path, manifest: MutationManifest) -> bool:
    """Whether a staged copy holds the source's audio payload and the managed values (read-only)."""

    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.audio.media import inspect_media, media_audio_payload_digest
    from beatneat.audio.tag_support import require_managed_values

    try:
        if media_audio_payload_digest(staged) != media_audio_payload_digest(manifest.source.path):
            return False
        inspected = inspect_media(staged)
        if inspected.status == "error":
            return False
        require_managed_values(inspected.metadata, manifest.managed_values, "recovery")
    except (ID3WriteError, OSError, ValueError, TypeError, RuntimeError) as error:
        check_read(error)
        return False
    return True


def _optional_size(path: Path) -> int | None:
    try:
        metadata = path.lstat()
    except OSError as error:
        check_read(error)
        return None
    return metadata.st_size if stat.S_ISREG(metadata.st_mode) else None


def _classify_same_path(
    event: FileTransactionEvent,
    source: Path,
    staged: Path,
    before: SourceIdentity,
    after: SourceIdentity,
) -> FileEventType:
    current = _optional_identity(source)
    if event.event_type == "PROMOTION_INTENT" and _matches_identity(current, after):
        if staged.exists() and not _remove_verified_stage(staged, after):
            return "RECOVERY_REQUIRED"
        return _committed(event, source, before)
    if event.event_type in {"PREPARED", "PROMOTION_INTENT"} and _matches_identity(current, before):
        if staged.exists() and not _remove_verified_stage(staged, after):
            return "RECOVERY_REQUIRED"
        return "RECOVERED_NOT_PROMOTED"
    return "RECOVERY_REQUIRED"


def _committed(event: FileTransactionEvent, source: Path, before: SourceIdentity) -> FileEventType:
    """A committed Apply also loses its rollback copy of the original bytes (0.7.38)."""

    if event.transaction_kind == "file_apply":
        dispose_rollback_copy(source, before)
    return "RECOVERED_COMMITTED"


def _optional_identity(path: Path) -> SourceIdentity | None:
    return _identity(path) if path.is_file() else None


def _matches_identity(observed: SourceIdentity | None, expected: SourceIdentity) -> bool:
    return (
        observed is not None
        and observed.path == expected.path
        and _same_content(observed, expected)
    )


def _validated_payload(
    event: FileTransactionEvent,
) -> tuple[Path, Path, Path, Path, SourceIdentity, SourceIdentity, MutationManifest]:
    payload = event.payload
    manifest_document = payload.get("manifest_document")
    if not isinstance(manifest_document, str):
        raise ValueError("File recovery manifest is missing.")
    manifest = deserialize_mutation_manifest(manifest_document)
    source = _absolute_path(payload.get("source"))
    target = _absolute_path(payload.get("target"))
    backup = _absolute_path(payload.get("backup"))
    staged = _absolute_path(payload.get("staged"))
    before = _source_identity(payload.get("before"))
    after = _source_identity(payload.get("after"))
    if source != manifest.source.path or target != manifest.target_path:
        raise ValueError("File recovery paths do not match the immutable manifest.")
    if backup != manifest.backup_path:
        raise ValueError("File recovery backup does not match the immutable manifest.")
    if event.transaction_kind == "file_apply":
        identities_match = before == manifest.source and after.path == target
        stage_matches = staged == manifest.staging_path
    else:
        identities_match = before.path == target and after == manifest.source
        stage_matches = staged.parent == source.parent and event.operation_id in staged.name
    if (
        not identities_match
        or not stage_matches
        or staged.suffix.casefold() != source.suffix.casefold()
    ):
        raise ValueError("File recovery paths are outside the operation boundary.")
    return source, target, platform_paths.managed_path(backup), staged, before, after, manifest


def _absolute_path(value: object) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("File recovery path is invalid.")
    path = Path(value)
    # ``resolve()`` rewrites mapped SMB drives to UNC paths after a source name has been
    # retired, making an otherwise immutable legacy M:\\ receipt appear non-canonical.
    # ``absolute()`` still rejects relative and dot-segment paths without changing the stable
    # drive representation captured by the transaction.
    if not path.is_absolute() or path.absolute() != path:
        raise ValueError("File recovery path must be canonical and absolute.")
    return path


def _source_identity(value: object) -> SourceIdentity:
    if not isinstance(value, dict) or (set(value) - {PLAYLIST_SWAP_EVIDENCE}) != {
        "path",
        "size_bytes",
        "modified_time_ns",
        "sha256_hex",
    }:
        raise ValueError("File recovery identity is malformed.")
    path = _absolute_path(value["path"])
    size = value["size_bytes"]
    modified = value["modified_time_ns"]
    digest = value["sha256_hex"]
    if (
        not isinstance(size, int)
        or isinstance(size, bool)
        or size < 0
        or not isinstance(modified, int)
        or isinstance(modified, bool)
        or modified < 0
        or not isinstance(digest, str)
    ):
        raise ValueError("File recovery identity values are invalid.")
    return SourceIdentity(
        path=path,
        size_bytes=size,
        modified_time_ns=modified,
        sha256_hex=digest,
    )


def undo_playlists_left(event: FileTransactionEvent) -> dict[str, object]:
    """0.9.10: for the last entry of an Undo that is finished: the playlists that something else
    saved, before it or while it stood still. They stay as they are."""

    if event.transaction_kind != "file_undo":
        return {}
    manifest = deserialize_mutation_manifest(str(event.payload["manifest_document"]))
    left = leave_changed_playlists(_playlist_checkpoint(event, manifest)).named
    return {PLAYLISTS_LEFT: [each.record() for each in left]} if left else {}


def _playlist_checkpoint(event: FileTransactionEvent, manifest: MutationManifest) -> PlaylistSwaps:
    if not manifest.playlist_edits:
        return PlaylistSwaps()
    after = event.payload.get("after")
    if not isinstance(after, dict):
        raise ValueError("A prepared playlist operation requires its exact after proof.")
    return playlist_swaps_from_evidence(
        manifest.playlist_edits,
        after.get(PLAYLIST_SWAP_EVIDENCE),
        undo=event.transaction_kind == "file_undo",
        operation_id=event.operation_id,
        own_lines=True,
    )


def _clear_playlist_stages(
    event: FileTransactionEvent, event_store: FileTransactionEventStore
) -> None:
    try:
        manifest = deserialize_mutation_manifest(str(event.payload["manifest_document"]))
        if manifest.playlist_edits and "after" in event.payload:
            require_playlist_roots(manifest.playlist_edits, event_store.session_factory)
            discard_prepared_playlist_swaps(
                _playlist_checkpoint(event, manifest), event.operation_id
            )
    except (KeyError, MetadataMutationError, OSError, ValueError) as error:
        check_read(error)
        # Ambiguous stages stay available for recovery review.
        return


def _retire_recovered_destination(
    path: Path, expected: SourceIdentity, *, operation_id: str
) -> None:
    """Retire the exact published audio after restoring a companion Apply on POSIX."""
    with ExitStack() as opened:
        descriptor = _open_stable_source_handle(path)
        opened.callback(os.close, descriptor)
        approved_stat = os.fstat(descriptor)
        current = _path_identity_from_open_handle(path, descriptor, PathIdentity)
        if (current.size_bytes, current.sha256_hex) != (expected.size_bytes, expected.sha256_hex):
            raise MetadataMutationError("Recovery refused a changed Apply destination.")
        _remove_verified_source(
            path, current, approved_stat, operation_id=operation_id, release=opened.close
        )


def _remove_verified_stage(staged: Path, expected: SourceIdentity) -> bool:
    try:
        if not staged.is_file() or not _same_content(_identity(staged), expected):
            return False
        return remove_verified_file_by_handle(
            staged, lambda descriptor: _descriptor_matches(descriptor, expected)
        )
    except OSError as error:
        check_read(error)
        return False


def _descriptor_matches(descriptor: int, expected: PathIdentity) -> bool:
    from beatneat.application.exact_files import content, descriptor_content

    return descriptor_content(descriptor) == content(expected)


def _remove_undo_safety(event: FileTransactionEvent) -> bool:
    try:
        value = event.payload.get("undo_safety")
        if value is None:
            return True
        backup = _absolute_path(event.payload.get("backup"))
        before = _source_identity(event.payload.get("before"))
        safety = _undo_safety_path(event, backup, before)
        if safety is None:
            return False
        safety = platform_paths.managed_path(safety)
        if not safety.exists():
            return True
        if not safety.is_file() or not _same_content(_identity(safety), before):
            return False
        return _remove_verified_stage(safety, before)
    except (OSError, TypeError, ValueError) as error:
        check_read(error)
        return False
