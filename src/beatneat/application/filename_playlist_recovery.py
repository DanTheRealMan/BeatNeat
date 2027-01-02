"""Settle playlist changes using immutable filename publication checkpoints."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from functools import partial
from pathlib import Path

from beatneat import platform_paths
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filename_rename import (
    FilenameRenameError,
    FilenameRenamePlan,
    _backup_paths,
    _deserialize_plan,
    _matches,
    recovery_places,
)
from beatneat.application.kept_playlists import settle_or_keep, without_saved_elsewhere
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _open_stable_source_handle,
    _path_identity_from_open_handle,
)
from beatneat.application.mutation_plan import CompanionMove, PathIdentity
from beatneat.application.path_readiness import (
    PlannedPath,
    settings_max_path,
    write_path_violations,
)
from beatneat.application.playlist_file_transactions import (
    PlaylistSwaps,
    Songs,
    confirm_undo_playlists,
    current_playlist,
    discard_prepared_playlist_swaps,
    discard_unrecorded_stages,
    leave_changed_playlists,
    playlist_backup,
    playlist_before_is_intact,
    playlist_stage,
    playlist_swaps_document,
    playlist_swaps_from_evidence,
    prepare_playlist_swaps,
    publish_playlist_swap,
    publish_undo_playlists,
    require_own_lines_stage,
    require_playlist_backup,
    require_playlist_publication,
    require_shared_undo_stage,
    undo_leaves_playlist,
    unrecorded_playlist_stages,
)
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    require_playlist_original,
    require_playlist_roots,
)
from beatneat.application.playlists_left import PlaylistLeft
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.audio.media import inspect_media
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.filename_rename_repository import FilenameRenameEvent, FilenameRenameEventStore
from beatneat.db.playlist_versions import KeptPlaylist, record_kept_playlists
from beatneat.db.recovery_resolution_fields import PLAYLIST_SAVED_ELSEWHERE
from beatneat.db.repositories import InventoryRepository

_FILE_ERRORS = (CompanionFileError, FilenameRenameError, MetadataMutationError, OSError, ValueError)


def require_filename_playlist_paths(plan: FilenameRenamePlan, settings: UserSettings) -> None:
    if not plan.playlist_edits:
        return
    operation_id = "0" * 32
    recovery = _recovery_path(plan, operation_id)
    paths = [
        item
        for edit in plan.playlist_edits
        for item in (
            PlannedPath("playlist_file", edit.path, strict_name=False),
            PlannedPath("playlist_backup", playlist_backup(recovery, edit)),
            *(
                PlannedPath("playlist_stage", playlist_stage(edit, operation_id, marker))
                for marker in ("next", "prior")
            ),
        )
    ]
    if write_path_violations(paths, max_path=settings_max_path(settings)):
        raise FilenameRenameError("A filename playlist recovery or staging path is too long.")


def _require_playlist_roots(plan: FilenameRenamePlan, factory: SessionFactory) -> None:
    inbox = None if plan.inbox is None else plan.inbox.folder
    require_playlist_roots(plan.playlist_edits, factory, inbox=inbox)


def returning_songs(plan: FilenameRenamePlan) -> Songs:
    """What an Undo of this Rename takes back: each file that goes, and the one that returns."""

    return {member.target_path: member.source.path for member in plan.members}


def prepare_filename_playlists(
    plan: FilenameRenamePlan,
    intent: FilenameRenameEvent,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
) -> PlaylistSwaps:
    _require_playlist_roots(plan, factory)
    operation_id = intent.operation_id
    owner = intent.parent_operation_id or operation_id
    undo = intent.transaction_kind == "filename_undo"
    swaps = prepare_playlist_swaps(
        plan.playlist_edits,
        {member.source.path: member.target_path for member in plan.members},
        _recovery_path(plan, owner),
        operation_id,
        undo=undo,
        # 0.9.8: the other albums' lines in a playlist this Rename shares with them.
        shared_lines=partial(store.shared_playlist_lines, owner),
        songs=returning_songs(plan),
    )
    try:
        store.append_playlist_checkpoint(
            intent, "PREPARED", playlist_swaps_document(swaps, operation_id)
        )
    except Exception:
        discard_prepared_playlist_swaps(swaps, operation_id)
        raise
    return swaps


def publish_filename_playlists(
    plan: FilenameRenamePlan,
    checkpoint: FilenameRenameEvent,
    swaps: PlaylistSwaps,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
) -> PlaylistSwaps:
    """Returns them as they ended: an Undo leaves one that something else saved since (0.9.10)."""

    _require_playlist_roots(plan, factory)
    _require_backups(plan, checkpoint)
    left = _omitted_lyrics(store, checkpoint)
    undo = checkpoint.transaction_kind == "filename_undo"
    destinations = _destination_evidence(plan, undo=undo, left=left)
    store.append_playlist_checkpoint(checkpoint, "READY", destinations)
    if undo:
        return confirm_undo_playlists(publish_undo_playlists(swaps, checkpoint.operation_id))
    for swap in swaps:
        publish_playlist_swap(swap, checkpoint.operation_id)
    for swap in swaps:
        require_playlist_publication(swap)
    return swaps


def commit_filename_playlists(
    plan: FilenameRenamePlan,
    checkpoint: FilenameRenameEvent,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
    *,
    preflight: list[dict[str, object]] | None = None,
    playlists_left: tuple[PlaylistLeft, ...] = (),
) -> None:
    """Commit the parent receipt and its inventory projection in one database transaction, with
    the playlists that an Undo left as they are."""
    from beatneat.application.filename_recovery import incoming_snapshot

    undo = checkpoint.transaction_kind == "filename_undo"
    if store.playlist_checkpoint(checkpoint.operation_id, "READY") != _destination_evidence(
        plan, undo=undo, left=_omitted_lyrics(store, checkpoint)
    ):
        raise FilenameRenameError("A filename destination changed before its receipt was recorded.")
    if preflight is None:
        preflight = store.recovery_evidence(checkpoint.operation_id).get(-1, [])
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        for index, member in enumerate(plan.members):
            source, target = member.source.path, member.target_path
            if undo:
                source, target = target, source
            current = target.stat()
            inventory.relocate_filename_only(
                source_path=source,
                target_path=target,
                size_bytes=current.st_size,
                modified_time_ns=current.st_mtime_ns,
                previous=incoming_snapshot(preflight, index, member.source),
                inspect_changed=inspect_media,
            )
        from beatneat.application.lyric_export_rename import record_transfers

        record_transfers(
            session,
            plan.companion_moves,
            checkpoint.operation_id,
            parent_id=checkpoint.parent_operation_id,
            preflight=preflight,
        )
        if playlists_left:
            # The journal's own payload is the Rename's, word for word.
            store.record_playlists_left(checkpoint, playlists_left, session=session)
        store.append_in_session(
            session,
            operation_id=checkpoint.operation_id,
            parent_operation_id=checkpoint.parent_operation_id,
            transaction_kind=checkpoint.transaction_kind,
            event_type="COMMITTED",
            # Keep the intent's exact fields, including the Apply this rename follows.
            payload=_intent_payload(checkpoint),
        )


def guard_rename_paths(
    factory: SessionFactory, paths: Iterable[Path], refusal: type[Exception] = ValueError
) -> None:
    """All writers share the path guard for deferred operations."""
    from beatneat.application.pending_file_recovery import guard_file_paths

    guard_file_paths(factory, paths, refusal)


def guard_rename_plan(factory: SessionFactory, plan: FilenameRenamePlan) -> None:
    guard_rename_paths(
        factory,
        (
            *(p for move in plan.moves for p in (move.source.path, move.target_path)),
            *(edit.path for edit in plan.playlist_edits),
        ),
        FilenameRenameError,
    )


def recover_interrupted_filename_playlists(
    factory: SessionFactory,
    *,
    deferred_only: bool = False,
    only: str | None = None,
    deadline: float | None = None,
) -> int:
    from beatneat.application.filename_recovery import (
        close_superseded_renames,
        failure_report,
        recover_filename_move,
    )
    from beatneat.application.volume_reachability import volume_roots

    store = FilenameRenameEventStore(factory)
    events = store.list_incomplete(deferred_only=deferred_only)
    if only is not None:
        events = tuple(event for event in events if event.operation_id == only)
    for checkpoint in events:
        evidence = store.recovery_evidence(checkpoint.operation_id)
        if -2 in evidence:
            _record_outcome(checkpoint, store, recovery_required=True)
            continue
        try:
            plan = _deserialize_plan(str(checkpoint.payload.get("plan_document")))
            paths, folders = recovery_places(plan)
            if availability.accessible(paths, folders=folders, deadline=deadline):
                try:
                    with availability.checking_files(paths, folders=folders, deadline=deadline):
                        try:
                            if plan.playlist_edits:
                                _recover_filename_playlists(checkpoint, store, factory)
                            else:
                                recover_filename_move(plan, checkpoint, store, factory)
                        except _FILE_ERRORS as error:
                            if not availability.unavailable(error):
                                availability.before_judgement()
                            raise
                    continue
                except Exception as error:
                    if not availability.unavailable(error):
                        raise
            # The shared index is bound to this exact open journal head. A crash
            # before the supplementary evidence is safe to retry from that head.
            availability.defer(
                factory, "rename", checkpoint.operation_id, checkpoint.sequence, paths
            )
            if -3 not in evidence:
                try:
                    store.record_recovery(
                        checkpoint, -3, [{"volume": str(root)} for root in volume_roots(paths)]
                    )
                except Exception as error:  # the library is still locked
                    if not availability.unavailable(error):
                        raise
        except _FILE_ERRORS as exc:
            store.record_recovery(checkpoint, -2, failure_report(checkpoint, store, str(exc)))
            _record_outcome(checkpoint, store, recovery_required=True)
    if only is None and not deferred_only:
        close_superseded_renames(factory)
        close_renames_with_saved_playlists(factory)
    return len(events)


def _recover_filename_playlists(
    checkpoint: FilenameRenameEvent, store: FilenameRenameEventStore, factory: SessionFactory
) -> None:
    plan = _deserialize_plan(str(checkpoint.payload["plan_document"]))
    operation_id = checkpoint.operation_id
    undo = checkpoint.transaction_kind == "filename_undo"
    _require_playlist_roots(plan, factory)
    prepared = store.playlist_checkpoint(operation_id, "PREPARED")
    ready = store.playlist_checkpoint(operation_id, "READY")
    owner = checkpoint.parent_operation_id or operation_id
    if prepared is None:
        unproven = "Nothing proves where an unfinished playlist copy comes from."
        kept = _saved_before_publication(plan, checkpoint, store)
        if not _discard_unrecorded(plan, checkpoint, store):
            raise FilenameRenameError(unproven)
        record_kept_playlists(factory, operation_id, kept)
        _record_outcome(checkpoint, store, recovery_required=False)
        return
    swaps = playlist_swaps_from_evidence(
        plan.playlist_edits, prepared, undo=undo, operation_id=operation_id, own_lines=True
    )
    _require_backups(plan, checkpoint)
    left = leave_changed_playlists(swaps) if undo else None
    ours = without_saved_elsewhere(swaps) if left is None else left
    if ready is None:
        if not all(playlist_before_is_intact(swap) for swap in ours):
            raise FilenameRenameError("A playlist changed before the rename's publication intent.")
        from beatneat.application.filename_recovery import recover_filename_move

        kept = _kept(plan, checkpoint, [swap.edit for swap in swaps if swap not in ours])
        record_kept_playlists(factory, operation_id, kept)
        recover_filename_move(plan, checkpoint, store, factory, playlist_pending=True)
    else:
        if ready != _destination_evidence(plan, undo=undo, left=_omitted_lyrics(store, checkpoint)):
            raise FilenameRenameError("A renamed file has changed. Its playlist recovery paused.")
        if undo:
            # 0.9.8: an Undo that puts back only its own lines checks its staged bytes first.
            for swap in ours:
                require_shared_undo_stage(swap)
                require_own_lines_stage(
                    swap,
                    returning_songs(plan),
                    _recovery_path(plan, owner),
                    partial(store.shared_playlist_lines, owner),
                )
        if not settle_or_keep(
            factory,
            swaps if left is None else left,
            operation_id,
            backups=_recovery_path(plan, checkpoint.parent_operation_id or operation_id),
            commit=True,
        ):
            raise FilenameRenameError("A playlist changed during filename recovery.")
        commit_filename_playlists(
            plan,
            checkpoint,
            store,
            factory,
            playlists_left=() if left is None else left.named,
        )
    discard_prepared_playlist_swaps(swaps, operation_id)


def _kept(
    plan: FilenameRenamePlan, checkpoint: FilenameRenameEvent, edits: Iterable[PlaylistEdit]
) -> list[KeptPlaylist]:
    """0.9.11: playlists that stay as another program saved them, with the Rename's own copies."""

    owner = checkpoint.parent_operation_id or checkpoint.operation_id
    copies = ((edit, playlist_backup(_recovery_path(plan, owner), edit)) for edit in edits)
    return [KeptPlaylist(edit.path, copy if path_present(copy) else None) for edit, copy in copies]


def _saved_before_publication(
    plan: FilenameRenamePlan, checkpoint: FilenameRenameEvent, store: FilenameRenameEventStore
) -> list[KeptPlaylist]:
    """0.9.11: a Rename (or its Undo) that ended this early changed no playlist. So one that isn't
    as it was then has been saved by another program, and stays. One that can't be read or whose
    backup isn't proven raises, and so does one that is gone, except for an Undo (0.9.10)."""

    owner = checkpoint.parent_operation_id or checkpoint.operation_id
    undo = checkpoint.transaction_kind == "filename_undo"
    saved = []
    for edit in plan.playlist_edits:
        backup = playlist_backup(_recovery_path(plan, owner), edit)
        if undo:
            require_playlist_backup(edit, backup)
            # 0.9.8: other albums' lines may have changed since; this Undo changed nothing.
            others = partial(store.shared_playlist_lines, owner, edit)
            stays = undo_leaves_playlist(edit, backup, others, returning_songs(plan))
            if stays is not None and stays.code == "playlist_changed":
                saved.append(edit)
            continue
        try:
            require_playlist_original(edit)
        except CompanionFileError as error:
            availability.check_read(error)
            if current_playlist(edit.path) is None:
                raise
            saved.append(edit)
    return _kept(plan, checkpoint, saved)


def close_renames_with_saved_playlists(factory: SessionFactory) -> int:
    """0.9.11: end the Renames (and Undos) that an earlier start left open because another program
    had saved one of their playlists. Their songs all have their new names, or go back to the old
    ones. The other playlists follow them, and the saved one stays. Anything else that isn't proven
    keeps the entry as it is."""

    store = FilenameRenameEventStore(factory)
    closed = 0
    for stopped in store.stopped(limit=1000):
        if stopped.marked_resolved:
            continue
        try:
            plan = _deserialize_plan(str(stopped.event.payload.get("plan_document")))
        except _FILE_ERRORS:
            continue
        if not plan.playlist_edits:
            continue
        paths, folders = recovery_places(plan)
        if not availability.accessible(paths, folders=folders):
            continue
        try:
            with availability.checking_files(paths, folders=folders):
                closed += _close_with_saved_playlist(plan, stopped.event, store, factory)
        except (*_FILE_ERRORS, availability.RecoveryUnavailable):
            continue
    return closed


def _close_with_saved_playlist(
    plan: FilenameRenamePlan,
    stopped: FilenameRenameEvent,
    store: FilenameRenameEventStore,
    factory: SessionFactory,
) -> bool:
    from beatneat.application.filename_recovery import settle_stopped_songs, stopped_songs
    from beatneat.application.lyric_export_rename import record_transfers

    # What the journal said last before the stop: the checkpoints belong to it.
    checkpoint = store.load_transaction(stopped.operation_id)[-2]
    operation_id, undo = stopped.operation_id, stopped.transaction_kind == "filename_undo"
    recovery = _recovery_path(plan, stopped.parent_operation_id or operation_id)
    _require_playlist_roots(plan, factory)
    prepared = store.playlist_checkpoint(operation_id, "PREPARED")
    if prepared is None:
        kept = _saved_before_publication(plan, checkpoint, store)
        if not kept or not _discard_unrecorded(plan, checkpoint, store):
            return False
        record_kept_playlists(factory, operation_id, kept)
        store.decide(stopped, {"resolution": PLAYLIST_SAVED_ELSEWHERE})
        return True
    swaps = playlist_swaps_from_evidence(
        plan.playlist_edits, prepared, undo=undo, operation_id=operation_id
    )
    ours = without_saved_elsewhere(swaps)
    if len(ours) == len(swaps):
        return False
    _require_backups(plan, checkpoint)
    songs = stopped_songs(plan, stopped, store, factory)
    moved = bool(songs) and all(state == "moved" for _, state in songs)
    published = store.playlist_checkpoint(operation_id, "READY") is not None
    for swap in ours:
        if moved and undo:
            require_shared_undo_stage(swap)
        elif not published and not playlist_before_is_intact(swap):
            return False
    settle_stopped_songs(plan, stopped, songs, store, factory)
    if not settle_or_keep(factory, swaps, operation_id, backups=recovery, commit=moved):
        return False
    with factory.begin() as session:
        if moved:
            record_transfers(
                session,
                plan.companion_moves,
                operation_id,
                parent_id=stopped.parent_operation_id,
                preflight=store.recovery_evidence(operation_id).get(-1, []),
            )
        store.decide(stopped, {"resolution": PLAYLIST_SAVED_ELSEWHERE}, session=session)
    discard_prepared_playlist_swaps(swaps, operation_id)
    return True


def _discard_unrecorded(
    plan: FilenameRenamePlan, checkpoint: FilenameRenameEvent, store: FilenameRenameEventStore
) -> bool:
    """End a Rename that had only begun to prepare its playlists: every file has its first name,
    and the copies it left go once each is proven."""

    if checkpoint.event_type != "INTENT_RECORDED":
        return False
    copies = _unrecorded_copies(plan, checkpoint, store)
    undo = checkpoint.transaction_kind == "filename_undo"
    _destination_evidence(plan, undo=not undo, left=_omitted_lyrics(store, checkpoint))
    return discard_unrecorded_stages(copies, checkpoint.operation_id)


def _unrecorded_copies(
    plan: FilenameRenamePlan, checkpoint: FilenameRenameEvent, store: FilenameRenameEventStore
) -> tuple[NfoFileSnapshot, ...]:
    """0.9.9: the playlist copies this Rename (or its Undo) had prepared when the program ended
    before it recorded them; no song had moved yet. All are proven before the first one goes.
    Any other file at such a name raises and stays."""

    operation_id = checkpoint.operation_id
    owner = checkpoint.parent_operation_id or operation_id
    recovery = _recovery_path(plan, owner)
    changes: dict[Path, Path | None] = {
        member.source.path: member.target_path for member in plan.members
    }
    return tuple(
        copy
        for edit in plan.playlist_edits
        for copy in unrecorded_playlist_stages(
            edit,
            operation_id,
            playlist_backup(recovery, edit),
            changes,
            undo=checkpoint.transaction_kind == "filename_undo",
            others=partial(store.shared_playlist_lines, owner, edit),
        )
    )


def _omitted_lyrics(
    store: FilenameRenameEventStore, checkpoint: FilenameRenameEvent
) -> frozenset[str]:
    if not checkpoint.parent_operation_id:
        return frozenset()
    return frozenset(
        value
        for item in store.recovery_evidence(checkpoint.operation_id).get(-1, [])
        if isinstance(value := item.get("left_export") or item.get("undone_export"), str)
    )


def _destination_evidence(
    plan: FilenameRenamePlan, *, undo: bool, left: frozenset[str] = frozenset()
) -> dict[str, object]:
    from beatneat.application.lyric_export_rename import ExportMove

    destinations: list[dict[str, object] | None] = []
    for move in plan.moves:
        if isinstance(move, ExportMove) and move.export_id in left:
            destinations.append({"left_export": move.export_id})
            continue
        original, changed = move.source.path, move.target_path
        if isinstance(move, CompanionMove) and move.copy and undo:
            if path_present(changed):
                raise FilenameRenameError("A copied album image still occupies its destination.")
            destinations.append(None)
            continue
        present, vacant = (original, changed) if undo else (changed, original)
        if not (isinstance(move, CompanionMove) and move.copy) and path_present(vacant):
            raise FilenameRenameError(
                "The other filename is still occupied during playlist recovery."
            )
        snapshot = _capture_destination(present, move.source)
        destinations.append(snapshot.document())
    return {"destinations": destinations}


def longest_checkpoint(plan: FilenameRenamePlan) -> int:
    """How long the longest checkpoint of this Rename and of its Undo can get. The numbers that a
    drive gives its files are counted with the most digits they can have."""

    def most(path: Path, size: int, digest: str) -> dict[str, object]:
        identity = PathIdentity(path, size, 2**63 - 1, digest)
        return NfoFileSnapshot(identity, 2**64 - 1, 2**128 - 1).document()

    if not plan.playlist_edits:
        return 0
    operation_id = "0" * 32
    files = []
    for edit in plan.playlist_edits:
        size = max(edit.original.identity.size_bytes, edit.updated_size)
        places = (
            ("before", edit.path),
            ("staged", playlist_stage(edit, operation_id, "next")),
            ("rollback", playlist_stage(edit, operation_id, "prior")),
        )
        files.append({name: most(path, size, edit.updated_sha256) for name, path in places})
    documents: list[dict[str, object]] = [{"operation_id": operation_id, "files": files}]
    documents.extend(
        {
            "destinations": [
                most(
                    move.source.path if undo else move.target_path,
                    move.source.size_bytes,
                    # A whole-library preview has no song digest yet. Budget the
                    # same 64 characters as the verified copy will require.
                    move.source.sha256_hex or "0" * 64,
                )
                for move in plan.moves
            ]
        }
        for undo in (False, True)
    )
    return max(
        len(json.dumps(document, ensure_ascii=False, separators=(",", ":")))
        for document in documents
    )


def _capture_destination(path: Path, expected: PathIdentity) -> NfoFileSnapshot:
    descriptor = _open_stable_source_handle(path)
    try:
        identity = _path_identity_from_open_handle(path, descriptor, PathIdentity)
        opened = descriptor.info
        if (identity.size_bytes, identity.sha256_hex) != (
            expected.size_bytes,
            expected.sha256_hex,
        ) or opened.st_ino <= 0:
            raise FilenameRenameError("The exact filename destination could not be verified.")
        return NfoFileSnapshot(identity, opened.st_dev, opened.st_ino)
    finally:
        os.close(descriptor)


def _require_backups(plan: FilenameRenamePlan, checkpoint: FilenameRenameEvent) -> None:
    owner = checkpoint.parent_operation_id or checkpoint.operation_id
    original, companions = _backup_paths(plan, owner)
    if any(
        not _matches(platform_paths.managed_path(backup), move.source)
        for backup, move in zip((*original, *companions), plan.moves, strict=True)
    ):
        raise FilenameRenameError("An exact filename backup could not be verified.")
    for edit in plan.playlist_edits:
        require_playlist_backup(edit, playlist_backup(_recovery_path(plan, owner), edit))


def _recovery_path(plan: FilenameRenamePlan, operation_id: str) -> Path:
    return platform_paths.managed_path(plan.backup_root / "filename-renames" / operation_id)


def _intent_payload(checkpoint: FilenameRenameEvent) -> dict[str, object]:
    return {key: value for key, value in checkpoint.payload.items() if key != "member_index"}


def _record_outcome(
    checkpoint: FilenameRenameEvent, store: FilenameRenameEventStore, *, recovery_required: bool
) -> None:
    store.append(
        operation_id=checkpoint.operation_id,
        parent_operation_id=checkpoint.parent_operation_id,
        transaction_kind=checkpoint.transaction_kind,
        event_type="RECOVERY_REQUIRED" if recovery_required else "ROLLED_BACK",
        payload=_intent_payload(checkpoint),
    )
