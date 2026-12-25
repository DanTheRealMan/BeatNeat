"""Connect a delayed rename to the exact Apply and optional cover it follows."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from beatneat.application.artwork_mutation import (
    ArtworkMutationError,
    ArtworkMutationExecutor,
    ArtworkMutationReceipt,
    receipt_from_committed_event,
)
from beatneat.application.companion_creation import CompanionCreationService
from beatneat.application.companion_files import CompanionFileError, ConfirmedCompanionMoves
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenamePlan,
    FilenameRenameReceipt,
    FilenameRenameService,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    receipt_from_event,
)
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.saved_cover_writes import cover_written_with
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import FilenameRenameEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.reviewer_decision_repository import EMBEDDED_BY_KEY


def _linked_cover(
    factory: SessionFactory, apply: MetadataMutationReceipt, current: Path
) -> ArtworkMutationReceipt | None:
    """Only the cover written by this Apply can supersede its tag bytes."""
    with factory() as session:
        written = cover_written_with(session, apply.operation_id, current)
    if written is None:
        return None
    evidence = written[1].document[EMBEDDED_BY_KEY]
    if not isinstance(evidence, dict):
        raise MetadataMutationError("Check the saved cover in Activity.")
    operation = str(evidence["operation_id"])
    store = ArtworkTransactionEventStore(factory)
    committed = store.committed_apply(operation)
    if committed is None:
        raise MetadataMutationError("Check the saved cover in Activity.")
    heads = store.undo_heads(operation)
    if any(head in {"COMMITTED", "RECOVERED_COMMITTED"} for head in heads):
        return None
    if any(head not in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"} for head in heads):
        raise MetadataMutationError("Check the cover Undo in Activity.")
    cover = receipt_from_committed_event(committed, verify_current_files=False)
    if cover.source_path != apply.target_path or (cover.before.size_bytes, cover.before.sha256) != (
        apply.after.size_bytes,
        apply.after.sha256_hex,
    ):
        raise MetadataMutationError("The saved cover does not follow this Apply.")
    return cover


def _require_live_apply(factory: SessionFactory, apply: MetadataMutationReceipt) -> None:
    store = FileTransactionEventStore(factory)
    if any(
        head.event_type not in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
        for head in store.undo_heads(apply.operation_id)
    ):
        raise MetadataMutationError("Check the existing Undo for this Apply in Activity.")


def _applied_files(
    factory: SessionFactory, operation_id: str
) -> dict[Path, MetadataMutationReceipt]:
    """Resolve either a single Apply or the exact members committed by a batch."""
    files = FileTransactionEventStore(factory)
    batches = BulkFileTransactionEventStore(factory)
    batch = batches.load_transaction(operation_id)
    committed = {"COMMITTED", "RECOVERED_COMMITTED"}
    if batch:
        if batch[-1].transaction_kind != "bulk_file_apply" or batch[-1].event_type not in committed:
            raise FilenameRenameError("The batch is no longer ready to move.")
        batches.require_undo_available(operation_id)
        ids = batch[-1].payload.get("member_operation_ids")
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise FilenameRenameError("The batch has no verified list of songs.")
    else:
        ids = [operation_id]
    result = {}
    for item in ids:
        events = files.load_transaction(item)
        if (
            not events
            or events[-1].transaction_kind != "file_apply"
            or events[-1].event_type not in committed
        ):
            raise FilenameRenameError("The song has no completed Apply.")
        apply = receipt_from_event(events[-1], verify_current_files=False)
        result[apply.target_path] = apply
    return result


def require_authorized_companions(
    plan: FilenameRenamePlan, confirmed: Mapping[str, ConfirmedCompanionMoves]
) -> None:
    """Full Auto previews companion movements. Other delayed moves authorize audio only."""
    if plan.playlist_edits:
        raise FilenameRenameError(
            "Use Review > More > Rename only… to review the playlist changes first."
        )
    changed, pictures = changed_companions(plan, confirmed)
    if changed:
        raise FilenameRenameError(
            "Use Review > More > Rename only… to review the companion files first."
        )
    if pictures:
        raise FilenameRenameError(
            "Use Review > More > Rename only… to review the album pictures first."
        )


def changed_companions(
    plan: FilenameRenamePlan, confirmed: Mapping[str, ConfirmedCompanionMoves]
) -> tuple[set[Path], bool]:
    """Find tracks needing a new preview, and changes shared by a whole album."""
    changed = set()
    # An album's shared pictures can belong to a different member of the same group at
    # rename time. Compare the complete set of exact shared moves across that group.
    shared: list[dict[str, object]] = []
    places = {m.source.path: m.target_path for m in plan.members}
    for member in plan.members:
        choices = confirmed.get(normalize_path(member.source.path), {}).get(
            str(member.target_path), ()
        )
        tracks = tuple(move.document() for move in member.companions if not move.shared_folder)
        matching = [
            choice
            for choice in choices
            if tuple(move for move in choice.companions if not move.get("shared_folder")) == tracks
        ]
        if (choices or tracks) and not matching:
            changed.add(member.source.path)
        for choice in matching:
            if all(
                places.get(item.source.path) == item.target_path
                for item in choice.folder_departures
            ):
                shared.extend(move for move in choice.companions if move.get("shared_folder"))
                shared.extend(picture.document() for picture in choice.matching_pictures)
    actual = [move.document() for move in plan.companion_moves if move.shared_folder]
    actual.extend(
        picture.document() for member in plan.members for picture in member.matching_pictures
    )
    return changed, any(move not in shared for move in actual) or any(
        move not in actual for move in shared
    )


def require_delayed_sources(
    factory: SessionFactory,
    plan: FilenameRenamePlan,
    applied: Mapping[Path, str],
    filename_only: Mapping[Path, SourceIdentity],
) -> None:
    """Bind the fresh rename plan to the committed bytes, including a linked saved cover."""
    receipts: dict[str, dict[Path, MetadataMutationReceipt]] = {}
    for member in plan.members:
        path = member.source.path
        operation = applied.get(path)
        if operation is None:
            # A Full Auto filename-only member has no tag transaction.
            original = filename_only.get(path)
            if original is None or original.path != path:
                raise FilenameRenameError("The original file could not be verified.")
            expected = original.size_bytes, original.sha256_hex
        else:
            if operation not in receipts:
                receipts[operation] = _applied_files(factory, operation)
            apply = receipts[operation].get(path)
            if apply is None:
                raise FilenameRenameError("This song was not part of the confirmed Apply.")
            _require_live_apply(factory, apply)
            cover = _linked_cover(factory, apply, path)
            expected = (
                (cover.after.size_bytes, cover.after.sha256)
                if cover is not None
                else (apply.after.size_bytes, apply.after.sha256_hex)
            )
        if expected != (member.source.size_bytes, member.source.sha256_hex):
            raise FilenameRenameError("The file changed before it could be moved.")


def linked_undo_moves(
    factory: SessionFactory,
    operation_id: str,
    applies: Sequence[MetadataMutationReceipt],
) -> list[FilenameRenameReceipt]:
    """Only a committed rename explicitly linked to this Apply can explain a missing file."""
    events = FileTransactionEventStore(factory).load_transaction(applies[0].operation_id)
    if not events:
        raise MetadataMutationError("No committed Apply was found for this song.")
    renames = FilenameRenameEventStore(factory).that_followed(
        {operation_id, *(apply.operation_id for apply in applies)}, events[-1].occurred_at
    )
    service = FilenameRenameService(factory)
    written = {normalize_path(apply.target_path) for apply in applies}
    pending = [service.committed_receipt(rename) for rename in renames]
    for receipt in pending:
        members = receipt.plan.members
        others = [m for m in members if normalize_path(m.source.path) not in written]
        if others:
            raise ValueError(
                f"Nothing was undone. {len(others):,} other "
                f"{'file' if len(others) == 1 else 'files'} moved together with "
                f"{'these' if len(applies) > 1 else 'this one'} after Navidrome had read the "
                "new tags. Undo that rename in Activity first, then undo this change."
            )
    return pending


def can_restore_moved_apply(
    factory: SessionFactory,
    operation_id: str,
    applies: Sequence[MetadataMutationReceipt],
) -> bool:
    """Desktop restart can offer Undo only after checking the entire chain, as execution does."""
    try:
        pending = linked_undo_moves(factory, operation_id, applies)
        if len(applies) > 1:
            BulkFileTransactionEventStore(factory).require_undo_available(operation_id)
        # The rename Undo can already have committed when the second scan stopped.
        # Only the exact cover linked to this Apply can then explain different bytes.
        has_cover = require_delayed_undo(factory, applies, pending)
    except (
        FilenameRenameError,
        MetadataMutationError,
        ArtworkMutationError,
        CompanionFileError,
        OSError,
        ValueError,
    ):
        return False
    return bool(pending) or has_cover


def require_delayed_undo(
    factory: SessionFactory,
    applies: Sequence[MetadataMutationReceipt],
    renames: Sequence[FilenameRenameReceipt],
) -> bool:
    """Verify every file before the first move and report whether a cover still needs Undo."""
    has_cover = False
    restored: dict[Path, tuple[int, str] | None] = {}
    current: dict[Path, Path] = {}
    for rename in renames:
        FilenameRenameService(factory).require_undo_layout(rename)
        for member in rename.plan.members:
            current[member.source.path] = member.target_path
            restored[member.source.path] = (member.source.size_bytes, member.source.sha256_hex)
    for apply in applies:
        _require_live_apply(factory, apply)
        path = apply.target_path
        cover = _linked_cover(factory, apply, current.get(path, path))
        if cover is not None:
            has_cover = True
            if path in restored:
                if restored[path] != (cover.after.size_bytes, cover.after.sha256):
                    raise MetadataMutationError("The renamed file no longer matches its cover.")
            else:
                ArtworkMutationExecutor.require_undo_source(cover)
                CompanionCreationService(factory).require_parent_undo_layout(cover.operation_id)
            try:
                ArtworkMutationExecutor.require_undo_backup(cover)
            except (ArtworkMutationError, OSError) as exc:
                raise MetadataMutationError(
                    "Nothing was undone. Check the saved cover backup in Activity."
                ) from exc
            restored[path] = (cover.before.size_bytes, cover.before.sha256)
        MetadataMutationExecutor.check_undo_preview(
            apply,
            restored,
            shared_lines=FileTransactionEventStore(factory).shared_playlist_lines,
        )
    return has_cover
