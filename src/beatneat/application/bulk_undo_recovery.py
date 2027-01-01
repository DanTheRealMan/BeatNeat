"""Recover a file Undo only inside the open batch that authorized it."""

from __future__ import annotations

from contextvars import ContextVar
from functools import partial
from pathlib import Path

from sqlalchemy import select

from beatneat import platform_paths
from beatneat.application import file_recovery as recovery
from beatneat.application import recovery_availability as availability
from beatneat.application.apply_companions import (
    move_apply_companions,
    recover_companion_layout,
)
from beatneat.application.exact_files import (
    Opened,
    content,
    matches_name,
    retire_after_restore,
)
from beatneat.application.failure_detail import FAILURE_KEY
from beatneat.application.filesystem_safety import remove_verified_file_by_handle
from beatneat.application.interrupted_stage import (
    InterruptedStageDisposal,
    recorded_disposal,
    set_aside_interrupted_stage,
)
from beatneat.application.kept_playlists import settle_or_keep
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    _assert_no_reparse_components,
    _fsync_file,
    _identity,
    _same_content,
)
from beatneat.application.mutation_plan import (
    MutationManifest,
    SourceIdentity,
    undo_staging_paths,
)
from beatneat.application.playlist_file_transactions import (
    clear_shared_undo_stages,
    confirm_undo_playlists,
    discard_unrecorded_stages,
    leave_changed_playlists,
    manifest_songs,
    playlist_backup,
    playlist_changes,
    playlist_stage,
    playlist_stage_is_intact,
    require_own_lines_stage,
    require_playlist_backup,
    require_shared_undo_stage,
    undo_leaves_playlist,
    unrecorded_playlist_stages,
)
from beatneat.application.playlist_file_updates import require_playlist_roots
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import (
    FileEventType,
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.pending_file_recovery import pending_recoveries

# Earlier album owners may return after the shared image but before its song.
returning_album: ContextVar[tuple[MutationManifest, ...]] = ContextVar(
    "returning_album", default=()
)


def in_open_undo(event: FileTransactionEvent, files: FileTransactionEventStore) -> bool:
    """The per-file pass must not roll back a published restore the batch will finish."""
    if event.transaction_kind != "file_undo":
        return False
    groups = BulkFileTransactionEventStore(files.session_factory)
    for item in pending_recoveries(files.session_factory, include_open=True):
        if item.family == "bulk":
            group = groups.load_transaction(item.operation_id)[-1]
            members = group.payload.get("member_operation_ids")
            if (
                group.transaction_kind == "bulk_file_undo"
                and isinstance(members, list)
                and event.parent_operation_id in members
            ):
                return True
    return False


def _present(path: Path) -> bool:
    """Only a missing name proves absence. A missing network path never does."""
    try:
        path.lstat()
    except FileNotFoundError as error:
        if getattr(error, "winerror", None) not in (None, 2):
            raise availability.RecoveryUnavailable from error
        return False
    return True


def _require(path: Path, expected: SourceIdentity) -> None:
    if not _same_content(_identity(path), expected):
        raise MetadataMutationError(f'Check the contents of "{path}".')


def restored_path(member: MetadataMutationReceipt, files: FileTransactionEventStore) -> Path:
    """A later name can prove a completed restore. It never selects a file to write."""
    source = member.source_path
    if not _present(source):
        with files.session_factory() as session:
            original_id = session.scalar(
                select(ReviewDecisionModel.inventory_record_id).where(
                    ReviewDecisionModel.id == member.manifest.decision_id
                )
            )
            found = resolve_inventory_path(session, source)
            if (
                original_id is None
                or found is None
                or not found.followed
                or found.inventory_record_id != original_id
                or not found.path.is_relative_to(member.manifest.library_root)
                or not _present(found.path)
            ):
                raise MetadataMutationError(f'Put the song back at "{source}".')
            source = found.path
    _require(source, member.before)
    return source


def require_restored(
    member: MetadataMutationReceipt,
    event: FileTransactionEvent,
    files: FileTransactionEventStore,
) -> None:
    if event.parent_operation_id != member.operation_id or event.transaction_kind != "file_undo":
        raise ValueError("This restore belongs to another song.")
    observed = restored_path(member, files)
    if member.source_path != member.target_path:
        _drop_stage_link(event, member, observed)


def _drop_stage_link(
    event: FileTransactionEvent, member: MetadataMutationReceipt, observed: Path
) -> None:
    """Publication can leave two links. A replacement at the stage is never ours."""
    source = member.source_path
    stage = recovery._absolute_path(event.payload["staged"])
    if stage not in undo_staging_paths(source, event.operation_id, source.suffix):
        raise ValueError("Check the prepared copy of this song.")
    _assert_no_reparse_components(stage)
    if not _present(stage):
        return

    def same_link(descriptor: Opened) -> bool:
        # Without a file number the bytes at the song's own name have to show that it is there.
        return recovery._descriptor_matches(descriptor, member.before) and matches_name(
            observed, descriptor.info, content(member.before)
        )

    if not remove_verified_file_by_handle(stage, same_link) or _present(stage):
        raise MetadataMutationError(f'Check the prepared copy at "{stage}".')


def _record(
    files: FileTransactionEventStore,
    event: FileTransactionEvent,
    step: FileEventType,
    added: dict[str, object] | None = None,
) -> FileTransactionEvent:
    return files.append(
        operation_id=event.operation_id,
        transaction_kind="file_undo",
        parent_operation_id=event.parent_operation_id,
        event_type=step,
        payload={**event.payload, **(added or {})},
    )


def _finish_move(
    event: FileTransactionEvent, files: FileTransactionEventStore, member: MetadataMutationReceipt
) -> None:
    """The original has already been published. Never remove it to start over."""
    source, target, backup, stage, before, after, manifest = recovery._validated_payload(event)
    _require(source, after)
    if event.event_type == "PROMOTION_INTENT" and _present(stage) and not stage.samefile(source):
        # The listener returned the original before publication. Preserve the
        # independent prepared copy in recovery and never replace their file.
        _preserve_stage_proof(event, stage, backup, manifest)
    _drop_stage_link(event, member, source)
    if event.event_type == "PROMOTION_INTENT":
        _fsync_file(source)
        _require(source, after)
        event = _record(files, event, "TARGET_PROMOTED")
    require_playlist_roots(manifest.playlist_edits, files.session_factory)
    # 0.9.10: what something else saved since stays as it is, and is named.
    swaps = leave_changed_playlists(recovery._playlist_checkpoint(event, manifest))
    for swap in swaps:
        require_playlist_backup(swap.edit, playlist_backup(backup.parent, swap.edit))
    if _present(target):
        _require(target, before)
    if event.event_type == "TARGET_PROMOTED":
        event = _record(files, event, "SOURCE_REMOVAL_INTENT")
    for swap in swaps:
        # 0.9.9: an Undo that puts back only its own lines checks its staged bytes first.
        require_shared_undo_stage(swap)
        require_own_lines_stage(
            swap,
            manifest_songs(manifest),
            backup.parent,
            partial(files.shared_playlist_lines, member.operation_id),
        )
    # A kill between retiring the old playlist and publishing the new one leaves
    # both exact stages. A missing playlist by itself never authorizes a rewrite.
    if any(
        not _present(swap.edit.path)
        and not (playlist_stage_is_intact(swap.staged) and playlist_stage_is_intact(swap.rollback))
        for swap in swaps
    ) or not settle_or_keep(
        files.session_factory, swaps, event.operation_id, backups=backup.parent, commit=True
    ):
        raise MetadataMutationError("Check the album's playlists.")
    if any(move.copy and _present(move.target_path) for move in manifest.companions):
        move_apply_companions(manifest, reverse=True, operation_id=event.operation_id, completed=[])
    elif not recover_companion_layout(
        manifest,
        at_target=False,
        operation_id=event.operation_id,
        allow_restored_predecessors=True,
        finish_undo=True,
    ):
        raise MetadataMutationError("Check the album's pictures and lyrics.")
    if _present(target):
        retire_after_restore(member.source_path, member.before, member.target_path, member.after)
    if _present(target):
        raise MetadataMutationError(f'Check the remaining copy at "{target}".')
    _require(source, after)
    confirm_undo_playlists(swaps)
    _record(files, event, "FILESYSTEM_COMMITTED", recovery.undo_playlists_left(event))
    recovery._clear_playlist_stages(event, files)


def resume_file(
    events: tuple[FileTransactionEvent, ...],
    files: FileTransactionEventStore,
    member: MetadataMutationReceipt,
) -> None:
    """Finish a published move or close a proven unstarted restore for normal retry."""
    head = events[-1]
    event = recovery._operative_checkpoint(events)
    if event is None or head.event_type == "RECOVERY_REQUIRED":
        raise MetadataMutationError("Check the stopped Undo.")
    parent = files.load_transaction(member.operation_id)[-1]
    if (
        head.parent_operation_id != member.operation_id
        or head.payload.get("manifest_document") != parent.payload.get("manifest_document")
        or head.payload.get("before") != parent.payload.get("after")
    ):
        raise ValueError("The Undo does not match the recorded change.")
    backup = platform_paths.managed_path(member.backup_path)
    _require(backup, member.before)
    proof = None
    if event.event_type == "INTENT_RECORDED" and member.manifest.playlist_edits:
        if head.event_type != "RECOVERY_INTENT":
            head = _record(files, head, "RECOVERY_INTENT")
        _clear_intent_playlists(head, parent, member, files, backup)
    if event.event_type != "INTENT_RECORDED":
        source, target, _, stage, before, after, manifest = recovery._validated_payload(event)
        if stage not in undo_staging_paths(source, head.operation_id, source.suffix):
            raise ValueError("The prepared copy does not belong to this Undo.")
        _assert_no_reparse_components(stage)
        safety = recovery._undo_safety_path(event, member.backup_path, before)
        if safety is None:
            raise ValueError("The Undo has no recorded safety copy.")
        if head.event_type != "RECOVERY_INTENT" or _present(safety):
            _require(safety, before)
        if source != target:
            if event.event_type in {"TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"} or (
                event.event_type == "PROMOTION_INTENT" and _present(source)
            ):
                if event != head:
                    # A normal Undo failed and durably started putting its own
                    # changes back. Finish that rollback before retrying the member.
                    if head.event_type != "RECOVERY_INTENT" or FAILURE_KEY not in head.payload:
                        raise MetadataMutationError("Check the interrupted restore.")
                    if _present(target):
                        _require(target, before)
                    else:
                        _require(source, after)
                    recovery._recover_incomplete(head, files, keep_open=True)
                    return
                _finish_move(event, files, member)
                return
            if event.event_type not in {"PREPARED", "PROMOTION_INTENT"} or _present(source):
                raise MetadataMutationError("Check the original song name.")
            # The stage itself is an audio name in the old album. Retire only its
            # verified bytes before checking who owns the shared pictures. At promotion
            # intent keep a receipt: no stage and no original can also mean a user move.
            if head.event_type != "RECOVERY_INTENT":
                if event.event_type == "PROMOTION_INTENT" and not _present(stage):
                    raise MetadataMutationError(f'Check the restored song at "{source}".')
                head = _record(files, head, "RECOVERY_INTENT")
            if event.event_type == "PROMOTION_INTENT":
                proof = _preserve_stage_proof(event, stage, backup, manifest)
            elif _present(stage) and not recovery._remove_verified_stage(stage, after):
                raise MetadataMutationError(f'Check the prepared copy at "{stage}".')
            _require(target, before)
            if _present(source) or _present(stage):
                raise MetadataMutationError("Check the original song name.")
    recovery._recover_incomplete(head, files, keep_open=True, prior_disposal=proof)


def _clear_intent_playlists(
    head: FileTransactionEvent,
    parent: FileTransactionEvent,
    member: MetadataMutationReceipt,
    files: FileTransactionEventStore,
    backup: Path,
) -> None:
    """The app died before PREPARED. Only retire duplicates of the two verified versions."""
    require_playlist_roots(member.manifest.playlist_edits, files.session_factory)
    for swap in recovery._playlist_checkpoint(parent, member.manifest):
        edit = swap.edit
        saved = playlist_backup(backup.parent, edit)
        require_playlist_backup(edit, saved)
        others = partial(files.shared_playlist_lines, member.operation_id, edit)
        songs = manifest_songs(member.manifest)
        if undo_leaves_playlist(edit, saved, others, songs) is not None:
            # 0.9.10: the playlist itself stays. Only the copies that this Undo made of it go.
            copies = unrecorded_playlist_stages(
                edit,
                head.operation_id,
                saved,
                playlist_changes(member.manifest),
                undo=True,
                others=others,
            )
            if not discard_unrecorded_stages(copies, head.operation_id):
                raise MetadataMutationError("Check the prepared copies of the album's playlists.")
            continue
        if clear_shared_undo_stages(edit, head.operation_id, saved, others, songs):
            continue
        # The playlist holds the applied bytes. A new file object may
        # already have held them when the listener requested this Undo.
        # Only its private duplicates are eligible here, never the playlist.
        for marker, kept, expected in (
            ("next", saved, edit.original.identity),
            ("prior", edit.path, swap.staged.identity),
        ):
            stage = playlist_stage(edit, head.operation_id, marker)
            if _present(stage):
                retire_after_restore(kept, expected, stage, expected)


def _preserve_stage_proof(
    event: FileTransactionEvent, stage: Path, backup: Path, manifest: MutationManifest
) -> InterruptedStageDisposal:
    original = manifest.source
    root = backup.parent.parent
    if _present(stage):
        copy = recovery._inspect_copy(stage, of=backup, size=original.size_bytes, full=True)
        if copy is None or copy.sha256_hex != original.sha256_hex:
            raise MetadataMutationError(f'Check the prepared copy at "{stage}".')
        disposal = set_aside_interrupted_stage(
            staged=stage,
            backup_root=root,
            operation_id=event.operation_id,
            manifest_id=manifest.manifest_id,
            source=original.path,
            reason="verified_undo_stage",
            remove=remove_verified_file_by_handle,
            inspected=copy,
        )
    else:
        disposal = recorded_disposal(root, event.operation_id)
    if (
        disposal is None
        or disposal.staged != str(stage)
        or disposal.size_bytes != original.size_bytes
        or disposal.sha256_hex != original.sha256_hex
        or disposal.reason != "verified_undo_stage"
    ):
        raise MetadataMutationError(f'Check the restored song at "{original.path}".')
    return disposal


def describe_member(
    files: FileTransactionEventStore,
    member: MetadataMutationReceipt,
    event: FileTransactionEvent | None,
    *,
    stopped: bool,
) -> tuple[bool, str]:
    """Report the names actually checked. An old stopped batch grants no new authority."""
    source, target = member.source_path, member.target_path
    if event is not None and event.event_type in {
        "PROJECTION_UPDATED",
        "COMMITTED",
        "RECOVERED_COMMITTED",
    }:
        return True, f'BeatNeat restored "{source}".'
    if not availability.accessible([target]):
        raise availability.RecoveryUnavailable
    backup = platform_paths.managed_path(member.backup_path)
    published = event is not None and event.event_type in {
        "TARGET_PROMOTED",
        "SOURCE_REMOVAL_INTENT",
        "FILESYSTEM_COMMITTED",
        "PROJECTION_INTENT",
    }
    if published:
        try:
            restored = restored_path(member, files)
        except MetadataMutationError:
            pass
        else:
            if event and event.event_type in {"TARGET_PROMOTED", "SOURCE_REMOVAL_INTENT"}:
                others = [move.source.path for move in member.manifest.companions]
                others.extend(edit.path for edit in member.manifest.playlist_edits)
                names = ", ".join(f'"{path}"' for path in (target, *others))
                return False, f'Restored at "{restored}". Check {names} and try again.'
            return True, f'Restored at "{restored}".'
    expected = source if published else target
    # Publication may already have used the stage before the listener moved
    # the original. The applied copy can still be exactly where we expect.
    if (
        event
        and event.event_type == "PROMOTION_INTENT"
        and source != target
        and not _present(recovery._absolute_path(event.payload["staged"]))
    ):
        expected = source
    # Never suggest the pre-Apply backup for the applied name. A missing
    # applied version needs its own exact safety copy, if one was made.
    copies = ""
    if not _present(expected):
        original = (expected == source and source != target) or published
        candidate = backup if original else None
        identity = member.before if original else member.after
        if not original and event is not None:
            candidate = recovery._undo_safety_path(event, member.backup_path, member.after)
        if (
            candidate is not None
            and _present(candidate)
            and _same_content(_identity(candidate), identity)
        ):
            copies = f'Verified copies at "{candidate}". '
    if stopped:
        if event is None:
            try:
                executor = MetadataMutationExecutor(event_store=files)
                executor._require_single_undo(member)
                executor.require_undo_layout(member, shared_lines=files.shared_playlist_lines)
            except (OSError, ValueError, RuntimeError):
                pass
            else:
                return False, f'Check "{target}". Try Undo for this song in Activity.'
        return False, f'{copies}BeatNeat cannot undo "{target}" separately now. Check it in Review.'
    if copies and not _present(expected):
        return False, (
            f'Check "{target}". {copies}Put the song back at "{expected}" and start BeatNeat again.'
        )
    return False, (
        f'{copies}Check "{source}" and "{target}". Keep any different file safe. '
        "Close programs using the song and start BeatNeat again."
    )
