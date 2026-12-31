"""Restart-safe reconciliation for interrupted bounded Bulk Apply and Undo operations."""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from beatneat.application import recovery_availability as availability
from beatneat.application.batch_settlement import settle_stopped_batch, waiting_playlists
from beatneat.application.bulk_metadata_mutation import BulkMetadataMutationExecutor
from beatneat.application.bulk_undo_recovery import (
    require_restored,
    resume_file,
    returning_album,
)
from beatneat.application.companion_creation import CompanionCreationService
from beatneat.application.file_recovery import (
    _recheck_required,
    manifest_recovery_paths,
    recovery_paths,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    _same_content,
    capture_source_identity,
    receipt_from_event,
)
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.application.unwritten_playlists import PlaylistLines
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
    restored_members,
)
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.models import ReviewExecutionSnapshotModel
from beatneat.db.pending_file_recovery import pending_recoveries
from beatneat.db.recovery_resolution_fields import is_closed

_COMMITTED = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})
_PROJECTING = frozenset({"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"})
_NOT_PROMOTED = frozenset({"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
settling_group: ContextVar[str | None] = ContextVar("settling_group", default=None)


@dataclass(frozen=True, slots=True)
class BulkFileRecoverySummary:
    examined: int = 0
    recovered_committed: int = 0
    recovered_rolled_back: int = 0
    recovery_required: int = 0
    # 0.8.65: stopped batches closed now that every one of their files is settled.
    settled: int = 0


def recover_bulk_file_transactions(
    *,
    event_store: BulkFileTransactionEventStore,
    file_event_store: FileTransactionEventStore,
    project: Callable[[str], object],
) -> BulkFileRecoverySummary:
    """Reconcile exact pre-authorized member identities after per-file startup recovery.

    0.8.65: it also closes the batches that stopped earlier ("recovery required") and whose
    every file has been settled since, by the per-file recovery that ran just before or by
    hand. Before, such a batch was final: only its files were looked at again, and it needed
    attention until someone reconciled it in Activity.

    0.9.9: a batch that moved songs and stopped before it updated the playlists that name them
    goes back first, as the recovery of an interrupted batch does (``_put_back_unwritten``).
    """

    examined = committed = rolled_back = required = 0
    for latest in event_store.list_incomplete():
        examined += 1
        outcome = settle_open_bulk(latest, event_store, file_event_store, project)
        if outcome == "committed":
            committed += 1
        elif outcome == "rolled_back":
            rolled_back += 1
        elif outcome == "recovery_required":
            required += 1
    return BulkFileRecoverySummary(
        examined=examined,
        recovered_committed=committed,
        recovered_rolled_back=rolled_back,
        recovery_required=required,
        settled=_settle_stopped_batches(event_store, file_event_store, project),
    )


def _restores(head: BulkFileTransactionEvent) -> tuple[str, ...]:
    if head.transaction_kind == "bulk_file_undo":
        return _operation_ids(head.payload, "undo_operation_ids")
    if "compensation_operation_ids" in head.payload:
        ids = head.payload["compensation_operation_ids"]
        if not isinstance(ids, list) or len(ids) > 256:
            raise ValueError("Invalid group compensation list.")
        return _operation_ids(head.payload, "compensation_operation_ids", expected=len(ids))
    return ()


class _InvalidUndoPlan(ValueError):
    """The journal proves the group cannot authorize this restore."""


def _current_restore(
    files: FileTransactionEventStore, recorded: str, member: str
) -> tuple[str, tuple[FileTransactionEvent, ...]]:
    """The Undo that puts this song back, and its events.

    The group's intent names one Undo per song. When that one closed without writing the song
    (another program held it, or the program ended there), the next one takes its place. So does
    the Undo of a person who put the song back before the group came to it. It needs no extra
    record: the journal allows one live Undo per Apply, so the song's Apply leads to it.
    """
    events = files.load_transaction(recorded)
    if events and (
        events[-1].transaction_kind != "file_undo" or events[-1].parent_operation_id != member
    ):
        raise _InvalidUndoPlan("A group restore belongs to a different file.")
    if events and events[-1].event_type not in _NOT_PROMOTED:
        return recorded, events
    later = next(
        (row for row in files.undo_heads(member) if row.event_type not in _NOT_PROMOTED), None
    )
    if later is None:
        return (uuid4().hex if events else recorded), ()
    return later.operation_id, files.load_transaction(later.operation_id)


def first_song(head: BulkFileTransactionEvent, files: FileTransactionEventStore) -> Path | None:
    """The group's first song, from the journal or Review. No file is touched."""
    members, manifests = head.payload["member_operation_ids"], head.payload["manifest_ids"]
    if not isinstance(members, list) or not isinstance(manifests, list):
        return None
    found = _member_paths(files, members[0], manifests[0])
    return found[0][0] if found else None


def _member_paths(
    files: FileTransactionEventStore, member: str, manifest_id: object
) -> tuple[tuple[Path, ...], tuple[Path, ...]] | None:
    """One member's names, its song first, and its library folders."""
    if events := files.load_transaction(member):
        if events[-1].transaction_kind != "file_apply":
            raise ValueError("Expected an Apply member.")
        return recovery_paths(events[-1])
    # An unstarted Apply has no file receipt yet. Review supplies names only.
    with files.session_factory() as session:
        snapshot = session.get(ReviewExecutionSnapshotModel, manifest_id)
        if snapshot is None:
            return None
        manifest = deserialize_mutation_manifest(snapshot.manifest_document)
        return manifest_recovery_paths(manifest, member)


def bulk_paths(
    head: BulkFileTransactionEvent,
    files: FileTransactionEventStore,
    *,
    unfinished_only: bool = False,
) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
    """Rebuild the protected names without touching any file or starting a group."""
    members = _operation_ids(head.payload, "member_operation_ids")
    restores = _restores(head)
    manifests = head.payload.get("manifest_ids")
    if (
        not isinstance(manifests, list)
        or len(manifests) != len(members)
        or len(restores) > len(members)
    ):
        raise ValueError("Invalid group membership.")
    names: list[Path] = []
    folders: list[Path] = []
    done = set()
    if unfinished_only and head.transaction_kind == "bulk_file_undo":
        done = {
            row.payload.get("undo_operation_id")
            for row in BulkFileTransactionEventStore(files.session_factory).load_transaction(
                head.operation_id
            )
            if row.event_type == "MEMBER_UNDONE"
        }
    for index, member in enumerate(members):
        if done and index < len(restores):
            operation, events = _current_restore(files, restores[index], member)
            if operation in done and events and events[-1].event_type in _COMMITTED:
                continue
        found = _member_paths(files, member, manifests[index])
        if found is None:
            continue
        paths, roots = found
        names.extend(paths)
        folders.extend(roots)
        if index < len(restores):
            _, children = _current_restore(files, restores[index], member)
            if children:
                paths, roots = recovery_paths(children[-1])
                names.extend(paths)
                folders.extend(roots)
    return tuple(dict.fromkeys(names)), tuple(dict.fromkeys(folders))


def settle_open_bulk(
    head: BulkFileTransactionEvent,
    groups: BulkFileTransactionEventStore,
    files: FileTransactionEventStore,
    project: Callable[[str], object],
    *,
    retry: bool = False,
) -> str:
    """Only startup and an explicit retry may resume a group, never another write."""
    history = groups.load_transaction(head.operation_id)
    if (
        not history
        or history[-1] != head
        or head.event_type
        not in {
            "INTENT_RECORDED",
            "MEMBER_COMMITTED",
            "MEMBER_UNDONE",
            "COMPENSATION_INTENT",
            "MEMBER_ROLLED_BACK",
        }
    ):
        raise ValueError("The interrupted group changed. Refresh Home.")
    paths: tuple[Path, ...] = ()
    folders: tuple[Path, ...] = ()
    try:
        keys = ("manifest_ids", "member_operation_ids", "undo_operation_ids")
        if any(history[0].payload.get(key) != head.payload.get(key) for key in keys):
            raise _InvalidUndoPlan("Group members changed after the intent.")
        restores = _restores(head)
        if head.event_type in {"COMPENSATION_INTENT", "MEMBER_ROLLED_BACK"}:
            plan = next(row for row in history if row.event_type == "COMPENSATION_INTENT")
            if (
                plan.payload.get("completed_members") != len(restores)
                or _restores(plan) != restores
            ):
                raise ValueError("Group compensation changed after the intent.")
        if head.transaction_kind == "bulk_file_undo":
            if not head.parent_operation_id:
                raise _InvalidUndoPlan("Missing Bulk Apply parent.")
            parent = groups.load_transaction(head.parent_operation_id)
            if not parent or any(
                row.payload.get(key) != head.payload.get(key)
                for row in (parent[0], parent[-1])
                for key in ("plan_id", "manifest_ids", "member_operation_ids")
            ):
                raise _InvalidUndoPlan("The Bulk Undo members do not match their parent.")
        paths, folders = bulk_paths(head, files)
        if not availability.accessible(paths, folders=folders):
            raise availability.RecoveryUnavailable
        applied = _operation_ids(head.payload, "member_operation_ids")
        members = {
            *applied,
            *(
                _current_restore(files, restore, member)[0]
                for restore, member in zip(restores, applied, strict=False)
            ),
        }
        for item in pending_recoveries(files.session_factory):
            if head.transaction_kind == "bulk_file_undo" and item.operation_id not in applied:
                # An earlier start may already have deferred a member. Its Undo
                # is now resumed by the group under the original plan.
                continue
            if item.family == "file" and item.operation_id in members:
                from beatneat.application.pending_file_recovery import _settle

                if not retry or _settle(files.session_factory, item, None) == "waiting":
                    raise availability.RecoveryUnavailable
        # The Undo loop checks each file before updating the Library.
        for op in members if head.transaction_kind == "bulk_file_apply" else ():
            show = retry
            events = files.load_transaction(op)
            if (
                events
                and events[-1].event_type == "RECOVERY_REQUIRED"
                and not is_closed(events[-1].payload)
            ):
                # A song that can't be looked at now may be settled at a later start. The group
                # waits for it: ended here, its other songs would stay as they are for good.
                _recheck_required(events[-1], files)
                events = files.load_transaction(op)
                show = True
            # The file may already have been restored when the Library read failed.
            # Only retry its own projection, even if the pending file marker advanced.
            if (
                show
                and events
                and events[-1].event_type
                in {"FILESYSTEM_COMMITTED", "PROJECTION_INTENT", "PROJECTION_UPDATED"}
            ):
                project(op)
        token = settling_group.set(head.operation_id)
        try:
            if head.transaction_kind == "bulk_file_apply":
                return _recover_apply(head, groups, files, project)
            result = _recover_undo(head, groups, files, project)
            if result == "recovery_required":
                current = groups.load_transaction(head.operation_id)[-1]
                availability.defer(
                    groups.session_factory, "bulk", head.operation_id, current.sequence, paths
                )
            return result
        finally:
            settling_group.reset(token)
    except Exception as error:
        if paths and (
            availability.unavailable(error)
            or not availability.accessible(paths, folders=folders, again=True)
        ):
            current = groups.load_transaction(head.operation_id)[-1]
            availability.defer(
                groups.session_factory, "bulk", head.operation_id, current.sequence, paths
            )
            return "waiting"
        # A read can fail even before we know which paths to check. Only a
        # contradictory journal justifies permanently stopping the whole Undo.
        if head.transaction_kind == "bulk_file_undo" and not isinstance(error, _InvalidUndoPlan):
            return "recovery_required"
        _mark_required(head, groups)
        return "recovery_required"


def _settle_stopped_batches(
    event_store: BulkFileTransactionEventStore,
    file_event_store: FileTransactionEventStore,
    project: Callable[[str], object],
) -> int:
    """Close stopped Applies with settled files and stopped Undos with every restore proven.

    Only open ones are read further (a closed batch is skipped by its last event alone), so
    the work grows with the batches still waiting, never with the library. A batch that cannot
    be judged is left exactly as it is. The only files written are the songs of a batch whose
    playlists still name their old places (0.9.9): they go back there, unless a connected media
    server may know them by their new names.
    """

    from beatneat.application.stopped_batch_undo import (
        close_interrupted_run,
        is_batch_undo_running,
    )

    settled = 0
    for head in event_store.list_attention(limit=1000):
        if head.event_type != "RECOVERY_REQUIRED" or is_closed(head.payload, batch=True):
            continue
        try:
            if head.transaction_kind == "bulk_file_undo":
                # Closed failures never authorize new restores. The repository and
                # SQLite check the committed restores against their Apply parents.
                _verify_restores(head, file_event_store)
                event_store.append(
                    operation_id=head.operation_id,
                    transaction_kind=head.transaction_kind,
                    parent_operation_id=head.parent_operation_id,
                    event_type="RECOVERED_COMMITTED",
                    payload=head.payload,
                )
                settled += 1
                continue
            _put_back_unwritten(head, event_store, file_event_store, project)
            # A batch Undo that stopped with the program is marked interrupted and counted
            # again (each file's own Undo was recovered first).
            closed = (
                close_interrupted_run(event_store, file_event_store, head)
                if is_batch_undo_running(head.payload)
                else settle_stopped_batch(event_store, file_event_store, head.operation_id)
            )
            if closed is not None:
                settled += 1
        except Exception:  # nosec B112 - one unreadable batch never blocks the others
            continue
    return settled


def _put_back_unwritten(
    head: BulkFileTransactionEvent,
    groups: BulkFileTransactionEventStore,
    files: FileTransactionEventStore,
    project: Callable[[str], object],
) -> None:
    """0.9.9: put back the songs of a stopped Apply whose playlists still name the old places.

    Newest first, each with its own Undo, as the recovery of an interrupted Apply does. Every
    song is compared with what the batch wrote before the first one goes back: when one can't, or
    a playlist names a new place or can't be read, all stay, and the batch keeps its entry. The
    next start looks again, so a start that ends part-way goes on with the songs that are left.

    With Plex or Navidrome connected they stay too. The server may know the songs by their new
    names by now, and only the batch's own Undo takes their plays, ratings and playlist places
    there along. That needs the server's answer, which a start never waits for.
    """
    from beatneat.application.stopped_batch_undo import expect_restored

    waiting = waiting_playlists(head, files)
    if waiting is None or waiting.servers or waiting.lines() is not PlaylistLines.OLD:
        return
    paths, folders = bulk_paths(head, files)
    if not availability.accessible(paths, folders=folders):
        return
    receipts = tuple(reversed(waiting.receipts))
    restored: dict[Path, tuple[int, str] | None] = {}
    for receipt in receipts:
        if MetadataMutationExecutor.check_undo_preview(
            receipt, restored, shared_lines=files.shared_playlist_lines
        ):
            return  # 0.9.10: only the person decides to leave a playlist without its lines
        expect_restored(restored, receipt)
    executor = MetadataMutationExecutor(event_store=files)
    companions = CompanionCreationService(files.session_factory)
    token = settling_group.set(head.operation_id)
    try:
        for receipt in receipts:
            availability.stop_if_asked()
            undone = executor.undo(receipt, operation_id=uuid4().hex, grouped=True)
            project(undone.operation_id)
            if receipt.manifest.managed_values.lyrics is not None:
                companions.recover_parent(receipt.operation_id)
                companions.require_parent_undone(receipt.operation_id)
    finally:
        settling_group.reset(token)


def _recover_apply(
    latest: BulkFileTransactionEvent,
    event_store: BulkFileTransactionEventStore,
    file_event_store: FileTransactionEventStore,
    project: Callable[[str], object],
) -> str:
    operation_ids = _operation_ids(latest.payload, "member_operation_ids")
    companions = CompanionCreationService(file_event_store.session_factory)
    receipts: list[MetadataMutationReceipt] = []
    not_started = False
    restores = _restores(latest)
    for index, operation_id in enumerate(operation_ids):
        events = file_event_store.load_transaction(operation_id)
        if not events:
            companions.recover_parent(operation_id)
            companions.require_parent_undone(operation_id)
            not_started = True
            continue
        terminal = events[-1]
        if terminal.event_type in _COMMITTED:
            if not_started:
                raise ValueError("Bulk Apply committed members are not a contiguous prefix.")
            # Once a compensation committed, the song must hold the original bytes.
            # Requiring the edited bytes here used to strand a partially restored batch.
            child = (
                _current_restore(file_event_store, restores[index], operation_id)[1]
                if index < len(restores)
                else ()
            )
            if child and child[-1].event_type in _COMMITTED:
                receipt = receipt_from_event(terminal, verify_current_files=False)
                if (
                    child[-1].payload.get("manifest_document")
                    != terminal.payload.get("manifest_document")
                    or not _same_content(
                        capture_source_identity(receipt.source_path), receipt.before
                    )
                    or not _same_content(
                        capture_source_identity(receipt.backup_path), receipt.before
                    )
                ):
                    raise ValueError("The restored member no longer matches its receipt.")
                receipts.append(receipt)
            else:
                receipts.append(receipt_from_event(terminal))
        elif terminal.event_type in _NOT_PROMOTED:
            companions.recover_parent(operation_id)
            companions.require_parent_undone(operation_id)
            not_started = True
        else:
            raise ValueError("A Bulk Apply member still requires per-file recovery.")
    if len(receipts) == len(operation_ids) and latest.event_type not in {
        "COMPENSATION_INTENT",
        "MEMBER_ROLLED_BACK",
    }:
        for receipt in receipts:
            if receipt.manifest.managed_values.lyrics is not None:
                companions.recover_parent(receipt.operation_id)
                companions.require_parent_committed(receipt.operation_id)
        _record_missing_apply_members(latest.operation_id, event_store, receipts)
        current = event_store.load_transaction(latest.operation_id)[-1]
        event_store.append(
            operation_id=current.operation_id,
            transaction_kind="bulk_file_apply",
            event_type="RECOVERED_COMMITTED",
            payload=current.payload,
        )
        return "committed"
    _compensate_recovered_apply(
        latest.operation_id, event_store, file_event_store, project, receipts
    )
    return "rolled_back"


def _record_missing_apply_members(
    operation_id: str,
    event_store: BulkFileTransactionEventStore,
    receipts: list[MetadataMutationReceipt],
) -> None:
    transaction = event_store.load_transaction(operation_id)
    recorded = {
        event.payload.get("member_operation_id")
        for event in transaction
        if event.event_type == "MEMBER_COMMITTED"
    }
    for index, receipt in enumerate(receipts):
        if receipt.operation_id in recorded:
            continue
        current = event_store.load_transaction(operation_id)[-1]
        event_store.append(
            operation_id=operation_id,
            transaction_kind="bulk_file_apply",
            event_type="MEMBER_COMMITTED",
            payload={
                **current.payload,
                "member_index": index,
                "member_operation_id": receipt.operation_id,
            },
        )


def _compensate_recovered_apply(
    operation_id: str,
    event_store: BulkFileTransactionEventStore,
    file_event_store: FileTransactionEventStore,
    project: Callable[[str], object],
    receipts: list[MetadataMutationReceipt],
) -> None:
    transaction = event_store.load_transaction(operation_id)
    current = transaction[-1]
    if current.event_type not in {"COMPENSATION_INTENT", "MEMBER_ROLLED_BACK"}:
        compensation_ids = tuple(uuid4().hex for _receipt in receipts)
        payload = {
            **current.payload,
            "compensation_operation_ids": list(compensation_ids),
            "completed_members": len(receipts),
            "error_kind": "InterruptedBulkApply",
        }
        event_store.append(
            operation_id=operation_id,
            transaction_kind="bulk_file_apply",
            event_type="COMPENSATION_INTENT",
            payload=payload,
        )
    else:
        compensation_ids = _operation_ids(
            current.payload, "compensation_operation_ids", expected=len(receipts)
        )
    transaction = event_store.load_transaction(operation_id)
    recorded = {
        event.payload.get("undo_operation_id")
        for event in transaction
        if event.event_type == "MEMBER_ROLLED_BACK"
    }
    executor = MetadataMutationExecutor(event_store=file_event_store)
    companions = CompanionCreationService(file_event_store.session_factory)
    for index in range(len(receipts) - 1, -1, -1):
        availability.stop_if_asked()
        member = receipts[index]
        compensation_id, undo_events = _current_restore(
            file_event_store, compensation_ids[index], member.operation_id
        )
        if undo_events:
            if undo_events[-1].event_type not in _COMMITTED:
                raise ValueError("A batch compensation member requires recovery.")
        else:
            undo_receipt = executor.undo(member, operation_id=compensation_id, grouped=True)
            project(undo_receipt.operation_id)
        if member.manifest.managed_values.lyrics is not None:
            companions.recover_parent(member.operation_id)
            companions.require_parent_undone(member.operation_id)
        if compensation_id in recorded:
            continue
        current = event_store.load_transaction(operation_id)[-1]
        event_store.append(
            operation_id=operation_id,
            transaction_kind="bulk_file_apply",
            event_type="MEMBER_ROLLED_BACK",
            payload={
                **current.payload,
                "member_index": index,
                "member_operation_id": receipts[index].operation_id,
                "undo_operation_id": compensation_id,
            },
        )
    current = event_store.load_transaction(operation_id)[-1]
    from beatneat.db.review_runs import recover_reviews

    recover_reviews(
        file_event_store.session_factory,
        operation_id,
        transaction[0].payload.get("review_checkpoint"),
        len(receipts),
    )
    event_store.append(
        operation_id=operation_id,
        transaction_kind="bulk_file_apply",
        event_type="RECOVERED_ROLLED_BACK" if receipts else "ROLLED_BACK",
        payload=current.payload,
    )


def _verify_restores(group: BulkFileTransactionEvent, files: FileTransactionEventStore) -> None:
    """A committed Undo proves its own restore, even if its owner later moved the song."""
    with files.session_factory() as session:
        if restored_members(session, group) != group.payload["member_count"]:
            raise ValueError("A song still needs its Undo.")


def _recover_undo(
    latest: BulkFileTransactionEvent,
    event_store: BulkFileTransactionEventStore,
    file_event_store: FileTransactionEventStore,
    project: Callable[[str], object],
) -> str:
    parent_id = latest.parent_operation_id
    if parent_id is None:
        raise ValueError("Bulk Undo parent is missing.")
    executor = BulkMetadataMutationExecutor(
        event_store=event_store,
        file_event_store=file_event_store,
        project=project,
    )
    parent = executor.receipt_for_operation(parent_id, verify_current_files=False)
    undo_ids = _operation_ids(
        latest.payload,
        "undo_operation_ids",
        expected=len(parent.member_receipts),
    )
    transaction = event_store.load_transaction(latest.operation_id)
    recorded = {
        event.payload.get("undo_operation_id")
        for event in transaction
        if event.event_type == "MEMBER_UNDONE"
    }
    file_executor = MetadataMutationExecutor(event_store=file_event_store)
    companions = CompanionCreationService(file_event_store.session_factory)
    blocked = busy = False
    for index in range(len(parent.member_receipts) - 1, -1, -1):
        availability.stop_if_asked()
        member = parent.member_receipts[index]
        undo_id, undo_events = _current_restore(
            file_event_store, undo_ids[index], member.operation_id
        )
        # Only a verified owner in this same plan can have returned a shared image
        # before the preceding song. An unrelated picture must still block the move.
        owners = tuple(
            other.manifest
            for other in parent.member_receipts
            if any(dep.source == member.before for dep in other.manifest.folder_departures)
        )
        token = returning_album.set(owners)
        try:
            if undo_events and undo_events[-1].event_type not in _COMMITTED | _PROJECTING:
                with availability.checking_files():
                    resume_file(undo_events, file_event_store, member)
                undo_id, undo_events = _current_restore(
                    file_event_store, undo_ids[index], member.operation_id
                )
            if not undo_events:
                file_executor.undo(member, operation_id=undo_id, grouped=True)
                undo_events = file_event_store.load_transaction(undo_id)
            event = undo_events[-1]
            if event.event_type not in _COMMITTED | _PROJECTING:
                raise ValueError("Check the interrupted Undo.")
            if undo_id in recorded and event.event_type in _COMMITTED:
                continue
            # Projection verifies the original and records PROJECTION_UPDATED with
            # the Library change. From then on the song is the listener's again.
            if event.event_type in {"FILESYSTEM_COMMITTED", "PROJECTION_INTENT"}:
                require_restored(member, event, file_event_store)
                if member.manifest.playlist_edits:
                    from beatneat.application.file_recovery import _clear_playlist_stages

                    _clear_playlist_stages(event, file_event_store)
            if event.event_type in _PROJECTING:
                project(undo_id)
            if member.manifest.managed_values.lyrics is not None:
                companions.recover_parent(member.operation_id)
                companions.require_parent_undone(member.operation_id)
        except Exception as error:
            # One missing or locked song must not strand another. Leave the
            # original group intent open, including the ids of any unstarted songs.
            if not availability.accessible(
                [member.source_path, member.target_path, member.backup_path],
                folders=[member.manifest.library_root],
                again=True,
            ):
                raise availability.RecoveryUnavailable from error
            busy |= availability.unavailable(error)
            blocked = True
            continue
        finally:
            returning_album.reset(token)
        if undo_id in recorded:
            continue
        current = event_store.load_transaction(latest.operation_id)[-1]
        event_store.append(
            operation_id=latest.operation_id,
            parent_operation_id=parent_id,
            transaction_kind="bulk_file_undo",
            event_type="MEMBER_UNDONE",
            payload={
                **current.payload,
                "member_index": index,
                "member_operation_id": member.operation_id,
                "undo_operation_id": undo_id,
            },
        )
    if busy:
        raise availability.RecoveryUnavailable
    if blocked:
        return "recovery_required"
    _verify_restores(latest, file_event_store)
    current = event_store.load_transaction(latest.operation_id)[-1]
    event_store.append(
        operation_id=latest.operation_id,
        parent_operation_id=parent_id,
        transaction_kind="bulk_file_undo",
        event_type="RECOVERED_COMMITTED",
        payload=current.payload,
    )
    return "committed"


def _mark_required(
    latest: BulkFileTransactionEvent, event_store: BulkFileTransactionEventStore
) -> None:
    current = event_store.load_transaction(latest.operation_id)[-1]
    if current.event_type == "RECOVERY_REQUIRED":
        return
    event_store.append(
        operation_id=current.operation_id,
        parent_operation_id=current.parent_operation_id,
        transaction_kind=current.transaction_kind,
        event_type="RECOVERY_REQUIRED",
        payload=current.payload,
    )


def _operation_ids(
    payload: dict[str, object], key: str, *, expected: int | None = None
) -> tuple[str, ...]:
    value = payload.get(key)
    if not isinstance(value, list) or (not value and expected != 0):
        raise ValueError("Bulk member operation identities are missing.")
    operation_ids = tuple(item for item in value if isinstance(item, str))
    expected_count = payload.get("member_count") if expected is None else expected
    if (
        not isinstance(expected_count, int)
        or len(operation_ids) != len(value)
        or len(operation_ids) != expected_count
        or len(set(operation_ids)) != len(operation_ids)
        or any(
            not isinstance(item, str)
            or len(item) != 32
            or any(character not in "0123456789abcdef" for character in item)
            for item in operation_ids
        )
    ):
        raise ValueError("Bulk member operation identities are invalid.")
    return operation_ids
