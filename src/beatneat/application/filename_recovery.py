"""Settle interrupted filename moves under the writer lease, using only recorded paths."""

from __future__ import annotations

import errno
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Final

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from beatneat.application import exact_files
from beatneat.application import recovery_availability as availability
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenamePlan,
    FilenameRenameService,
    _album_copy_recovery,
    _backup_paths,
    _deserialize_plan,
    _event_payload,
    _path_key,
    _publish_without_replace,
    _remove_verified_source,
    plan_folders,
    recovery_places,
    rename_stage,
)
from beatneat.application.lyric_export_rename import (
    ExportMove,
    move_exported_lyrics,
    record_transfers,
    retired_exports,
)
from beatneat.application.media_fields_set import FIELDS_SET_KEY
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
)
from beatneat.application.move_folders import MoveFolders
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.audio.media import inspect_media
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.filename_rename_repository import (
    FilenameRenameEvent,
    FilenameRenameEventStore,
    StoppedRename,
)
from beatneat.db.pending_file_recovery import keeps_recovery_records
from beatneat.db.recovery_resolution_fields import SUPERSEDED
from beatneat.db.repositories import InventoryRepository
from beatneat.db.written_twin_repository import ByteEvent
from beatneat.filesystem.path_identity import path_key

type Evidence = dict[str, object]


@dataclass(frozen=True)
class _Move:
    index: int
    old: Path
    new: Path
    stage: Path
    backup: Path
    expected: PathIdentity
    copy: bool
    held: Path
    export: ExportMove | None = None

    @property
    def case_only(self) -> bool:
        return _path_key(self.old) == _path_key(self.new)


def _moves(plan: FilenameRenamePlan, event: FilenameRenameEvent) -> list[_Move]:
    undo = event.transaction_kind == "filename_undo"
    owner = event.parent_operation_id or event.operation_id
    audio, companions = _backup_paths(plan, owner)
    held = plan.backup_root / "filename-renames" / event.operation_id / "interrupted"
    moves = []
    for index, (item, backup) in enumerate(zip(plan.moves, (*audio, *companions), strict=True)):
        old, new = item.source.path, item.target_path
        copy = isinstance(item, CompanionMove) and item.copy
        if undo:
            old, new = new, old
            if isinstance(item, CompanionMove) and item.copy:
                new = _album_copy_recovery(item, plan.backup_root, event.operation_id)
                copy = False
        stage = rename_stage(new, event.operation_id, album_copy=copy)
        export = (item.reverse() if undo else item) if isinstance(item, ExportMove) else None
        moves.append(
            _Move(index, old, new, stage, backup, item.source, copy, held / backup.name, export)
        )
    return moves


def _at(path: Path, *, exact_case: bool = False) -> os.stat_result | None:
    _assert_no_reparse_components(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if exact_case and path.name not in os.listdir(path.parent):
        return None
    return info


def record_filename_preflight(
    plan: FilenameRenamePlan,
    event: FilenameRenameEvent,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
    *,
    left: frozenset[str] = frozenset(),
) -> list[Evidence]:
    """Record absence before the first copy, including each companion and staging name."""
    items: list[Evidence] = []
    with factory() as session:
        inventory = InventoryRepository(session)
        gone = retired_exports(session, plan.companion_moves, event.parent_operation_id)
        for move in _moves(plan, event):
            if move.export and move.export.export_id in gone:
                items.append(
                    {"index": move.index, "vacant": True, "undone_export": move.export.export_id}
                )
                continue
            if event.parent_operation_id and move.export and move.export.export_id in left:
                items.append({"index": move.index, "left_export": move.export.export_id})
                continue
            source = _at(move.old, exact_case=move.case_only)
            if source is None or _at(move.new, exact_case=move.case_only) is not None:
                raise FilenameRenameError(f"Filename locations changed before moving {move.old}.")
            if _at(move.stage) is not None:
                raise FilenameRenameError(
                    f"The name {move.stage}, which this Rename needs, is taken."
                )
            proof: Evidence = {
                "index": move.index,
                "device": source.st_dev,
                "inode": source.st_ino,
                "mtime": source.st_mtime_ns,
                "vacant": True,
            }
            if move.index < len(plan.members):
                record = inventory.get_by_path(move.old)
                if record is None:
                    raise FilenameRenameError(f"Unknown Library path: {move.old}")
                proof.update(record=record.id, status=record.status)
            items.append(proof)
    try:
        store.record_recovery(event, -1, items)
    except OperationalError:
        # A library from before 0181 has no place for it. Its Renames work as they did then.
        if keeps_recovery_records(factory):
            raise
    return items


def incoming_snapshot(
    preflight: list[Evidence], index: int, expected: PathIdentity
) -> tuple[int, int]:
    """Undo reuses the original Rename plan, but it observes its own incoming file time."""
    if preflight:
        if index >= len(preflight) or preflight[index].get("index") != index:
            raise FilenameRenameError("The record of the original files is incomplete.")
        stamp = preflight[index].get("mtime")
        if isinstance(stamp, int):
            return expected.size_bytes, stamp
    # Older journal entries have only the original plan.
    return expected.size_bytes, expected.modified_time_ns


def _verified(path: Path, expected: PathIdentity) -> PathIdentity:
    observed = capture_file_identity(path)
    if (observed.size_bytes, observed.sha256_hex) != (expected.size_bytes, expected.sha256_hex):
        raise FilenameRenameError(f"{path} is not the recorded file. Its contents differ.")
    return observed


def _order(plan: FilenameRenamePlan, undo: bool) -> list[int]:
    """Reverse the writer's actual publication order, including the shared pictures."""
    result: list[int] = []
    pictures: list[int] = []
    next_index = len(plan.members)
    for index, member in enumerate(plan.members):
        result.append(index)
        for item in member.companions:
            (pictures if item.shared_folder and not undo else result).append(next_index)
            next_index += 1
    return result if undo else list(reversed(result + pictures))


def _validate_chain(
    plan: FilenameRenamePlan, event: FilenameRenameEvent, store: FilenameRenameEventStore
) -> int:
    owner = event.parent_operation_id or event.operation_id
    expected = _event_payload(
        plan, *_backup_paths(plan, owner), fields_set=FIELDS_SET_KEY in event.payload
    )
    rows = store.load_transaction(event.operation_id)
    undo = event.transaction_kind == "filename_undo"
    if not rows or rows[-1] != event or len(rows) > len(plan.members) + 1:
        raise FilenameRenameError("The Rename journal changed during recovery.")
    if undo != bool(event.parent_operation_id):
        raise FilenameRenameError("The Undo has no verified parent.")
    if undo:
        parent = store.load_transaction(owner)
        if (
            not parent
            or parent[-1].transaction_kind != "filename_apply"
            or (parent[-1].event_type != "COMMITTED" or parent[-1].payload != expected)
        ):
            raise FilenameRenameError("The Rename parent does not match the Undo.")
    for index, row in enumerate(rows):
        payload = expected.copy()
        kind = "INTENT_RECORDED"
        if index:
            payload["member_index"] = len(plan.members) - index if undo else index - 1
            kind = "MEMBER_RESTORED" if undo else "MEMBER_COMMITTED"
        if (
            row.event_index != index + 1
            or row.event_type != kind
            or row.payload != payload
            or row.transaction_kind != event.transaction_kind
            or row.parent_operation_id != event.parent_operation_id
        ):
            raise FilenameRenameError("The Rename events do not describe one ordered plan.")
    for member in plan.members:
        root = member.library_root
        # 0.9.13: a song that leaves an Inbox folder comes from below that folder.
        old_root = root if plan.inbox is None else plan.inbox.folder
        if (
            not root.is_absolute()
            or not plan.backup_root.is_absolute()
            or plan.backup_root.is_relative_to(root)
            or not member.source.path.is_relative_to(old_root)
            or not member.target_path.is_relative_to(root)
            or any(".." in p.parts for p in (root, member.target_path, plan.backup_root))
        ):
            raise FilenameRenameError("The Rename plan leaves its confirmed folders.")
    return len(rows) - 1


def _observation(move: _Move, preflight: Evidence | None) -> str:
    old = _at(move.old, exact_case=move.case_only)
    new = _at(move.new, exact_case=move.case_only)
    stage = _at(move.stage)
    if old is not None:
        # A song that the writer put back itself is a new file with the same bytes. When it stopped
        # before the new name was gone, both names hold them. The new name was free before the
        # Rename, so the copy there is the extra one. It is kept in the recovery folder.
        _verified(move.old, move.expected)
        if preflight and stage is not None and not _same_object(preflight, _object(old)):
            raise FilenameRenameError(f"The file at {move.old} was replaced during the Rename.")
    if new is not None:
        _verified(move.new, move.expected)
    if new is None and stage is None and old is not None:
        return "original"
    _verified(move.backup, move.expected)
    if stage is not None:
        if new is not None:
            raise FilenameRenameError(f"{move.new} is there, and an unfinished copy of it too.")
        if old is None and move.case_only:
            _verified(move.stage, move.expected)
            return "case"
        if old is not None and preflight:
            return "stage"
        raise FilenameRenameError(f"Nothing proves where the copy at {move.stage} comes from.")
    if new is not None and (old is None) != move.copy:
        return "moved"
    if old is not None and new is not None and preflight and preflight.get("vacant") is True:
        return "extra"
    if old is None and new is None:
        raise FilenameRenameError(f"The song is missing at {move.old} and at {move.new}.")
    raise FilenameRenameError(
        f"Check both {move.old} and {move.new}. Nothing proves which to keep."
    )


def _object(info: os.stat_result) -> Evidence:
    return {"device": info.st_dev, "inode": info.st_ino, "mtime": info.st_mtime_ns}


def _same_object(recorded: Evidence, current: Evidence) -> bool:
    """Compare recorded steps or files. The callers have compared the bytes.

    Linux can number its drives anew at a restart, so the number alone decides nothing there.
    """
    names = [name for name in current if name != "device" or os.name == "nt"]
    return all(recorded.get(name) == current[name] for name in names)


def _stage_identity(path: Path, move: _Move, *, of: Path | None = None) -> PathIdentity:
    """An unfinished copy can be set aside only as a proven prefix of the intact file."""
    from beatneat.application.file_recovery import _is_partial_copy

    original = of or move.old
    current = capture_file_identity(path)
    if current.size_bytes < move.expected.size_bytes:
        if not _is_partial_copy(path, of=original, size=move.expected.size_bytes):
            raise FilenameRenameError(f"The unfinished copy at {path} differs from {original}.")
        return current
    return _verified(path, move.expected)


def failure_report(
    event: FilenameRenameEvent, store: FilenameRenameEventStore, reason: str
) -> list[Evidence]:
    """Save what each location held at the time. Displaying the notice never reopens it."""
    report: list[Evidence] = [{"reason": reason[:2000]}]
    try:
        plan = _deserialize_plan(str(event.payload.get("plan_document")))
        _validate_chain(plan, event, store)
    except (FilenameRenameError, ValueError, KeyError, TypeError):
        return report
    for move in _moves(plan, event):
        row: Evidence = {"index": move.index}
        for role in ("old", "new", "backup", "stage", "held"):
            path = getattr(move, role)
            try:
                if _at(path, exact_case=move.case_only and role in ("old", "new")) is None:
                    row[role] = "absent"
                else:
                    current = capture_file_identity(path)
                    row[role] = (
                        "same bytes"
                        if (current.size_bytes, current.sha256_hex)
                        == (move.expected.size_bytes, move.expected.sha256_hex)
                        else "different bytes"
                    )
            except (OSError, MetadataMutationError, ValueError):
                row[role] = "could not be checked"
        report.append(row)
    return report


def _action_paths(move: _Move, action: str) -> tuple[Path, Path]:
    if action == "case" and move.case_only:
        return move.stage, move.old
    if action == "stage":
        return move.stage, move.held
    if action == "extra" or (action == "moved" and move.copy):
        return move.new, move.held
    if action == "moved":
        return move.new, move.old
    raise FilenameRenameError("The recovery plan has an unknown move.")


def _return_file(move: _Move, action: str, operation_id: str, folders: MoveFolders) -> None:
    source, target = _action_paths(move, action)
    current = _verified(source, move.expected)
    _assert_no_reparse_components(target)
    folders.make(target.parent)
    if move.export is not None:
        if action != "moved":
            raise FilenameRenameError(f"Check the exported lyrics at {source}.")
        move_exported_lyrics(move.export.reverse())
        return
    # An earlier recovery may have stopped in the middle of its copy to another drive.
    unfinished = rename_stage(target, operation_id)
    if not move.case_only and _at(unfinished) is not None:
        partial = _stage_identity(unfinished, move, of=source)
        _remove_verified_source(unfinished, partial, unfinished.lstat(), operation_id=operation_id)
    if not move.case_only and _at(target) is not None:
        # The copy had finished. Only the file it came from is left.
        with exact_files.hold(target, move.expected) as published:
            _remove_verified_source(
                source, current, source.lstat(), operation_id=operation_id, keep=published
            )
    elif move.case_only and action == "moved":
        FilenameRenameService._move_member(
            CompanionMove(current, target), operation_id=operation_id, folders=folders
        )
    else:
        try:
            _publish_without_replace(source, target, expected=current)
        except OSError as exc:
            if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
                raise
            FilenameRenameService._move_member(
                CompanionMove(current, target),
                operation_id=operation_id,
                folders=folders,
            )
    _verified(target, move.expected)
    if _at(source, exact_case=move.case_only) is not None:
        raise FilenameRenameError(f"The previous name is still present at {source}.")


def _reconcile(
    plan: FilenameRenamePlan,
    event: FilenameRenameEvent,
    moves: list[_Move],
    preflight: list[Evidence],
    store: FilenameRenameEventStore,
    factory: SessionFactory,
    completed: int,
    *,
    commit: bool,
    copies: list[Evidence],
) -> None:
    undo = event.transaction_kind == "filename_undo"
    payload = {k: v for k, v in event.payload.items() if k != "member_index"}
    with factory.begin() as session:
        _reconcile_library(session, plan, moves, preflight, commit=commit)
        if commit:
            for index in range(completed, len(plan.members)):
                store.append_in_session(
                    session,
                    operation_id=event.operation_id,
                    transaction_kind=event.transaction_kind,
                    parent_operation_id=event.parent_operation_id,
                    event_type="MEMBER_RESTORED" if undo else "MEMBER_COMMITTED",
                    payload={
                        **payload,
                        "member_index": len(plan.members) - index - 1 if undo else index,
                    },
                )
        elif copies:
            store.record_recovery(event, -2, copies, session=session)
        if commit:
            record_transfers(
                session,
                plan.companion_moves,
                event.operation_id,
                parent_id=event.parent_operation_id,
                preflight=preflight,
            )
        store.append_in_session(
            session,
            operation_id=event.operation_id,
            transaction_kind=event.transaction_kind,
            parent_operation_id=event.parent_operation_id,
            event_type="COMMITTED" if commit else "ROLLED_BACK",
            payload=payload,
        )


def _reconcile_library(
    session: Session,
    plan: FilenameRenamePlan,
    moves: list[_Move],
    preflight: list[Evidence],
    *,
    commit: bool,
) -> None:
    """The Library has every song where the Rename left it."""

    inventory = InventoryRepository(session)
    for index, move in enumerate(moves[: len(plan.members)]):
        wanted, other = (move.new, move.old) if commit else (move.old, move.new)
        current = _verified(wanted, move.expected)
        if _at(other, exact_case=move.case_only) is not None:
            raise FilenameRenameError(f"A file appeared at {other} during recovery.")
        record = inventory.get_by_path(move.old)
        original_id: object
        status: object
        if not preflight:
            # Earlier versions had no record id. No file is moved in this branch.
            if not commit:
                continue
            record = record or inventory.get_by_path(move.new)
            if record is None:
                raise FilenameRenameError("The original Library record is missing.")
            original_id, status = record.id, record.status
        else:
            original_id, status = preflight[index].get("record"), preflight[index].get("status")
        if not isinstance(original_id, int) or not isinstance(status, str):
            raise FilenameRenameError("The record of the original Library entries is invalid.")
        if (
            not commit
            and record
            and record.id == original_id
            and record.status == status
            and record.modified_time_ns == current.modified_time_ns
            and inventory.get_by_path(other) is None
        ):
            continue
        inventory.recover_filename_location(
            inspect_changed=inspect_media,
            source_path=other,
            target_path=wanted,
            original_id=original_id,
            original_status=status,
            size_bytes=current.size_bytes,
            modified_time_ns=current.modified_time_ns,
            previous=incoming_snapshot(preflight, index, move.expected),
        )


def recover_filename_move(
    plan: FilenameRenamePlan,
    event: FilenameRenameEvent,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
    *,
    playlist_pending: bool = False,
) -> None:
    """Validate the entire group before touching a file, then replay only a recorded reversal."""
    completed = _validate_chain(plan, event, store)
    folders = plan_folders(factory, plan)
    moves = _moves(plan, event)
    evidence = store.recovery_evidence(event.operation_id)
    preflight = evidence.get(-1, [])
    if preflight and (
        len(preflight) != len(moves)
        or any(
            item.get("index") != i or (item.get("vacant") is not True and "left_export" not in item)
            for i, item in enumerate(preflight)
        )
    ):
        raise FilenameRenameError("The record of the original files is incomplete.")
    order = _order(plan, event.transaction_kind == "filename_undo")
    resume = evidence.get(0)
    seen: list[str] = []
    pending: list[tuple[int, _Move, str, Evidence]] = []
    copies: list[Evidence] = []
    recorded = {
        item.get("index"): (position, item) for position, item in enumerate(resume or [], 1)
    }
    if resume is not None and (
        len(recorded) != len(resume) or [i for i in order if i in recorded] != list(recorded)
    ):
        raise FilenameRenameError("The order of the recovery plan changed.")
    with factory() as session:
        gone = retired_exports(session, plan.companion_moves, event.parent_operation_id)
    for index in order:
        move = moves[index]
        proof = preflight[index] if preflight else None
        if proof and "left_export" in proof:
            if (
                not event.parent_operation_id
                or not move.export
                or proof != {"index": index, "left_export": move.export.export_id}
                or move.export.export_id in gone
            ):
                raise FilenameRenameError("The record of the lyrics left behind changed.")
            continue
        if move.export and move.export.export_id in gone:
            if proof and proof.get("undone_export") != move.export.export_id:
                raise FilenameRenameError(f"Check the exported lyrics at {move.old}.")
            continue
        prior = recorded.get(index)
        if prior and prior[0] in evidence:
            position, item = prior
            kind = str(item["action"])
            path, dest = _action_paths(move, kind)
            if dest == move.held:
                copies.append({"source": str(move.old), "target": str(path), "held": str(dest)})
            if _at(dest, exact_case=move.case_only) is not None:
                if kind == "stage":
                    held = _stage_identity(dest, move)
                    if (held.size_bytes, held.sha256_hex) != (item.get("size"), item.get("sha256")):
                        raise FilenameRenameError(
                            f"The copy in the recovery folder changed: {dest}"
                        )
                else:
                    held = _verified(dest, move.expected)
                if dest == move.held:
                    _verified(move.old, move.expected)
                if _at(path, exact_case=move.case_only) is None:
                    seen.append("original")
                else:
                    seen.append(kind)
                    pending.append((position, replace(move, expected=held), kind, item))
                continue
        state = _observation(move, proof)
        seen.append(state)
        if state == "original":
            if prior:
                raise FilenameRenameError(f"{move.old} changed between two tries of the recovery.")
            continue
        path, dest = _action_paths(move, state)
        action: Evidence = {"index": index, "action": state, **_object(path.lstat())}
        if state == "stage":
            partial = _stage_identity(path, move)
            action.update(size=partial.size_bytes, sha256=partial.sha256_hex)
            move = replace(move, expected=partial)
        if resume is not None and (prior is None or not _same_object(prior[1], action)):
            raise FilenameRenameError(f"{path} changed between two tries of the recovery.")
        if _at(dest, exact_case=move.case_only) is not None:
            raise FilenameRenameError(f"Another file occupies the recovery destination {dest}.")
        if dest == move.held and (not prior or prior[0] not in evidence):
            copies.append({"source": str(move.old), "target": str(path), "held": str(dest)})
        pending.append((prior[0] if prior else len(pending) + 1, move, state, action))

    commit = (
        bool(seen)
        and all(state == "moved" for state in seen)
        and (resume is None and not playlist_pending)
    )
    if not commit and pending:
        for member in moves:
            _verified(member.backup, member.expected)
        if not preflight and any(kind != "case" for _, _, kind, _ in pending):
            raise FilenameRenameError("An older version did not record where the songs were.")
        if resume is None:
            store.record_recovery(event, 0, [item for _, _, _, item in pending])
        for position, move, state, item in pending:
            availability.stop_if_asked()
            if position not in evidence:
                store.record_recovery(event, position, [item])
            source, _ = _action_paths(move, state)
            if not _same_object(item, _object(source.lstat())):
                raise FilenameRenameError(f"The file changed before rollback at {source}.")
            _return_file(move, state, event.operation_id, folders)
    elif commit:
        for move in moves:
            _discard_unfinished_return(move, event.operation_id)
    _reconcile(
        plan, event, moves, preflight, store, factory, completed, commit=commit, copies=copies
    )


def stopped_songs(
    plan: FilenameRenamePlan,
    stopped: FilenameRenameEvent,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
) -> list[tuple[_Move, str]]:
    """0.9.11: where each file of a Rename that an earlier start left open is now: "original",
    "moved" or "case" (between two spellings of its name). Raises for anything else, and when a
    file can't go back without a place in the recovery folder. Nothing is changed."""

    moves = _moves(plan, stopped)
    preflight = store.recovery_evidence(stopped.operation_id).get(-1, [])
    if len(preflight) != len(moves) or any(
        item.get("index") != index for index, item in enumerate(preflight)
    ):
        raise FilenameRenameError("The record of the original files is incomplete.")
    with factory() as session:
        gone = retired_exports(session, plan.companion_moves, stopped.parent_operation_id)
    found = []
    for index in _order(plan, stopped.transaction_kind == "filename_undo"):
        move, proof = moves[index], preflight[index]
        if "left_export" in proof or (move.export and move.export.export_id in gone):
            continue
        state = _observation(move, proof)
        if state not in {"original", "moved", "case"}:
            raise FilenameRenameError(f"Check both {move.old} and {move.new}.")
        found.append((move, state))
    if any(state != "moved" for _, state in found):
        for move, state in found:
            if state == "original":
                continue
            path, dest = _action_paths(move, state)
            if dest == move.held or _at(dest, exact_case=move.case_only) is not None:
                raise FilenameRenameError(f"Check both {path} and {dest}.")
    return found


def settle_stopped_songs(
    plan: FilenameRenamePlan,
    stopped: FilenameRenameEvent,
    songs: list[tuple[_Move, str]],
    store: FilenameRenameEventStore,
    factory: SessionFactory,
) -> None:
    """Put back the files a stopped Rename had already renamed, unless it had renamed them all.
    Each step stands alone, so one that is interrupted goes on at the next start."""

    moved = all(state == "moved" for _, state in songs)
    folders = plan_folders(factory, plan)
    for move, state in songs:
        availability.stop_if_asked()
        if state != "original" and not moved:
            _return_file(move, state, stopped.operation_id, folders)
    preflight = store.recovery_evidence(stopped.operation_id).get(-1, [])
    try:
        with factory.begin() as session:
            _reconcile_library(session, plan, _moves(plan, stopped), preflight, commit=moved)
    except (FilenameRenameError, ValueError) as error:
        # Its records changed since the stop, as after a scan. The files are right, and the next
        # scan reads them.
        availability.check_read(error)


def _discard_unfinished_return(move: _Move, operation_id: str) -> None:
    """Remove the copy that a put-back had begun for a Rename that is finished now."""
    unfinished = rename_stage(move.old, operation_id)
    if move.case_only or move.copy or _at(unfinished) is None:
        return
    partial = _stage_identity(unfinished, move, of=move.new)
    _remove_verified_source(unfinished, partial, unfinished.lstat(), operation_id=operation_id)


MAX_LATER_RENAMES: Final = 5_000
type _Bytes = tuple[int, str]


def close_superseded_renames(factory: SessionFactory) -> int:
    """Close the stopped Renames whose every file a later finished change has taken over.

    Tags and covers have had this rule since 0.7.43 and 0.7.55. A later finished Rename of a file,
    or a later tag or cover change of a song, read exactly the same bytes under the old or the new
    name. So that file was whole, and nothing of the stopped Rename is left to decide for it. A
    second copy that is still there keeps the entry open. No file is moved or written.

    "Later" counts from the last step before the stop. An older version left the Rename open and
    let its songs be renamed again. The stop itself is recorded only at the first start of 0.8.67.
    """
    store = FilenameRenameEventStore(factory)
    waiting: list[tuple[StoppedRename, list[_Move], FilenameRenamePlan]] = []
    for stopped in store.stopped(limit=1000):
        if stopped.marked_resolved:
            continue
        try:
            plan = _deserialize_plan(str(stopped.event.payload.get("plan_document")))
        except FilenameRenameError:
            continue
        if not plan.playlist_edits:
            waiting.append((stopped, _moves(plan, stopped.event), plan))
    if not waiting:
        return 0
    wanted: dict[_Bytes, list[tuple[int, int, frozenset[str]]]] = {}
    for number, (_, moves, _) in enumerate(waiting):
        for move in moves:
            names = frozenset(path_key(path) for path in (move.old, move.new))
            identity = (move.expected.size_bytes, move.expected.sha256_hex)
            wanted.setdefault(identity, []).append((number, move.index, names))
    later: list[dict[int, tuple[str, str]]] = [{} for _ in waiting]
    oldest = min(stopped.last_step for stopped, _, _ in waiting)
    for position, operation_id, members in store.finished_after(oldest, limit=MAX_LATER_RENAMES):
        for item in (
            entry for member in members for entry in (member, *member.get("companions", ()))
        ):
            source = item["source"]
            for number, index, names in wanted.get(
                (source["size_bytes"], source["sha256_hex"]), ()
            ):
                if position > waiting[number][0].last_step:
                    for path in (source["path"], item["target_path"]):
                        if (name := path_key(path)) in names:
                            later[number].setdefault(index, (operation_id, name))
    closed = 0
    writes = FileTransactionEventStore(factory)
    for (stopped, moves, plan), found in zip(waiting, later, strict=True):
        for move in moves[: len(plan.members)]:
            if move.index not in found:
                identity = (move.expected.size_bytes, move.expected.sha256_hex)
                write = _later_write(
                    writes.committed_writes_from(*identity), stopped.last_step_at, move
                )
                if write is None:
                    break
                found[move.index] = write
        if len(found) == len(moves) and _no_second_copy(
            plan, moves, {index: name for index, (_, name) in found.items()}
        ):
            by = sorted({operation_id for operation_id, _ in found.values()})
            store.decide(stopped.event, {"resolution": SUPERSEDED, "superseded_by": by})
            closed += 1
    return closed


def _later_write(
    writes: tuple[ByteEvent, ...], since: datetime, move: _Move
) -> tuple[str, str] | None:
    """The later write that read this song, and the name it found it under."""
    names = {path_key(path) for path in (move.old, move.new)}
    return next(
        (
            (write.operation_id, path_key(write.before.path))
            for write in writes
            if write.occurred_at > since
            and write.before.path
            and path_key(write.before.path) in names
        ),
        None,
    )


def _no_second_copy(plan: FilenameRenamePlan, moves: list[_Move], taken: dict[int, str]) -> bool:
    """Whether nothing is left beside the files that the later changes took."""

    def left(move: _Move) -> bool:
        old = _at(move.old, exact_case=move.case_only)
        new = _at(move.new, exact_case=move.case_only)
        other = new if path_key(move.old) == taken[move.index] else old
        return (old is not None and new is not None) or (
            not move.case_only and other is not None and other.st_size == move.expected.size_bytes
        )

    paths, folders = recovery_places(plan)
    try:
        # A drive that is away would look as if no copy were there.
        return availability.accessible(paths, folders=folders) and all(
            _at(move.stage) is None and (move.copy or not left(move)) for move in moves
        )
    except (OSError, MetadataMutationError):
        return False
