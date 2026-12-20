"""Subsets of a stopped Review batch that may safely receive follow-through."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from beatneat.application.backup_policy import (
    BackupPolicyError,
    release_after_write,
    requires_review_backup,
)
from beatneat.application.bulk_metadata_mutation import BulkMutationPlan, StoppedBatch
from beatneat.application.metadata_mutation import MetadataMutationReceipt
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_followup_repository import PlexAwaitingProjection
from beatneat.logging import diagnostic_event


def repair_paths_to_put_back(plan: BulkMutationPlan, stopped: StoppedBatch) -> frozenset[str]:
    """A repair may be undone only for the unchanged file and those the batch never started."""
    paths = [plan.members[index].manifest.source.path for index in stopped.not_started]
    if stopped.set_aside.state == "unchanged":
        paths.append(stopped.set_aside.source_path)
    return frozenset(normalize_path(path) for path in paths)


def projected_kept_receipts(stopped: StoppedBatch) -> Iterable[MetadataMutationReceipt]:
    """The set-aside file can be written before its projection finishes."""
    uncertain = stopped.set_aside.operation_id if stopped.set_aside.state == "written" else None
    return (receipt for receipt in stopped.kept if receipt.operation_id != uncertain)


def pending_plex_projection(stopped: StoppedBatch) -> tuple[PlexAwaitingProjection, ...]:
    if stopped.set_aside.state != "written":
        return ()
    return tuple(
        PlexAwaitingProjection(
            path=receipt.target_path, source=receipt.source_path, operation_id=receipt.operation_id
        )
        for receipt in stopped.kept
        if receipt.operation_id == stopped.set_aside.operation_id
    )


def release_temporary_kept_backups(stopped: StoppedBatch, backup_root: Path) -> list[str]:
    """Database-history-only mode releases backups after projection and never during recovery.

    Returns the text for the person for each one that has to stay.
    """
    notices = []
    for receipt in projected_kept_receipts(stopped):
        if requires_review_backup(receipt.manifest):
            continue
        try:
            if notice := release_after_write(receipt, backup_root):
                notices.append(notice)
        except (OSError, BackupPolicyError) as error:
            diagnostic_event("bulk_apply_backup_retained", error_kind=type(error).__name__)
    return notices
