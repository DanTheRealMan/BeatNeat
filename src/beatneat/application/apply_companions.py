"""Exact companion moves under the existing Apply and Undo journal intents."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from beatneat import platform_paths
from beatneat.application.companion_files import (
    TRACK_COMPANION_SUFFIXES,
    CompanionFileError,
    album_companion_moves,
    apply_companion_moves,
    folder_paths,
    intake_cover_only,
    is_album_companion,
    is_audio_name,
    path_present,
    require_album_copy_destination,
    require_album_destination_roles,
    require_matching_pictures,
    require_published_album_identity,
    same_stem_media,
)
from beatneat.application.filename_rename import (
    CompletedMove,
    FilenameRenameError,
    FilenameRenameService,
    _matches,
    _publish_album_copy,
    _requires_recovery,
    _retire_album_copy,
    _reverse_move,
    _same_bytes,
    _verified_copy,
    rename_stage,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    capture_file_identity,
    receipt_from_event,
)
from beatneat.application.move_folders import MoveFolders
from beatneat.application.mutation_plan import (
    CompanionFolderDeparture,
    CompanionMove,
    MatchingPicture,
    MutationManifest,
    PathIdentity,
)
from beatneat.audio.media import is_staging_media_name
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.folder_art import album_artist_key, album_title_key


def plan_shared_album_companions(
    owners: Sequence[CompanionFolderDeparture],
    session_factory: SessionFactory,
    *,
    intake_folders: Sequence[str],
    allow_intake_album: bool = False,
    matching_pictures: list[MatchingPicture] | None = None,
) -> tuple[CompanionMove, ...]:
    """Bind shared images only when the entire known album goes to one exact directory."""

    if not owners:
        return ()
    source = owners[0].source.path.parent
    destination = owners[0].target_path.parent
    known_paths = {owner.source.path for owner in owners}
    siblings = folder_paths(source)
    if (
        source == destination
        or (
            is_manual_lane(source, intake_folders)
            and not (allow_intake_album and intake_cover_only(siblings))
        )
        or len(known_paths) != len(owners)
        or len({owner.target_path for owner in owners}) != len(owners)
        or {path for path in siblings if is_audio_name(path)} != known_paths
        or any(
            owner.source.path.parent != source or str(owner.target_path.parent) != str(destination)
            for owner in owners
        )
    ):
        raise CompanionFileError("All audio in the album folder must move to one destination.")
    with session_factory() as session:
        inventory = InventoryRepository(session)
        rows = [row for path in known_paths if (row := inventory.get_by_path(path)) is not None]
        albums = {
            (album_artist_key(row.album_artist, row.artist), album_title_key(row.album))
            for row in rows
        }
    if len(rows) != len(known_paths) or len(albums) != 1 or not all(next(iter(albums))):
        raise CompanionFileError("The shared companion files need one proven album folder.")
    return album_companion_moves(
        siblings, folder_paths(destination), destination, matching_pictures=matching_pictures
    )


def require_apply_companion_plan(
    manifest: MutationManifest,
    *,
    intake_folders: Sequence[str],
    before_predecessors: bool = False,
    allow_intake_album: bool = False,
) -> None:
    """Compare exact source identities, ownership and vacant destinations with Review."""

    try:
        pictures: list[MatchingPicture] = []
        current, retains_album_companions = apply_companion_moves(
            manifest.source.path,
            manifest.target_path,
            intake_folders=intake_folders,
            allow_intake_album=allow_intake_album,
            matching_pictures=pictures,
            allow_folder_companions=bool(manifest.matching_pictures)
            or any(move.shared_folder and not move.copy for move in manifest.companions),
            copy_values=manifest.managed_values
            if any(move.copy for move in manifest.companions)
            else None,
            predecessor_paths=(
                {departure.source.path for departure in manifest.folder_departures}
                if before_predecessors
                else ()
            ),
        )
    except CompanionFileError as exc:
        raise MetadataMutationError(str(exc)) from exc
    if (
        current != manifest.companions
        or tuple(pictures) != manifest.matching_pictures
        or retains_album_companions != manifest.retains_album_companions
    ):
        raise MetadataMutationError("Companion files changed after Apply was reviewed.")


def require_folder_departures(
    departures: Sequence[CompanionFolderDeparture],
    *,
    completed: Mapping[Path, str],
    file_events: FileTransactionEventStore,
) -> None:
    """Prove every earlier audio owner reached its reviewed destination by a committed write."""

    filename = FilenameRenameService(file_events.session_factory)
    for departure in departures:
        operation_id = completed.get(departure.source.path)
        if operation_id is None or path_present(departure.source.path):
            raise MetadataMutationError("A reviewed audio owner has not left the original folder.")
        events = file_events.load_transaction(operation_id)
        if events:
            event = events[-1]
            if event.transaction_kind != "file_apply" or event.event_type not in {
                "COMMITTED",
                "RECOVERED_COMMITTED",
            }:
                raise MetadataMutationError("An earlier audio move did not commit.")
            receipt = receipt_from_event(event, verify_current_files=False)
            if (
                receipt.before == departure.source
                and str(receipt.target_path) == str(departure.target_path)
                and _matches(receipt.target_path, receipt.after)
            ):
                continue
        else:
            try:
                receipt_plan = filename.committed_receipt(operation_id).plan
            except FilenameRenameError as exc:
                raise MetadataMutationError("An earlier audio move did not commit.") from exc
            if any(
                move.source == departure.source
                and str(move.target_path) == str(departure.target_path)
                and _matches(move.target_path, move.source)
                for move in receipt_plan.members
            ):
                continue
        raise MetadataMutationError("An earlier audio owner does not match its reviewed move.")


def require_original_album_owners(
    returning: Path,
    siblings: Sequence[Path],
    restored: Sequence[CompanionFolderDeparture] = (),
) -> None:
    """Only the returning track and exact earlier Undos may occupy the old album folder."""

    known = {owner.source.path: owner.source for owner in restored}
    for path in siblings:
        if path == returning or not is_audio_name(path):
            continue
        # 0.9.10: the work copy that a stopped Undo left beside the song is no other song. Taken
        # for one, it kept the start from recovering the Undo, and each later Undo was refused.
        if is_staging_media_name(path.name):
            continue
        original = known.get(path)
        if original is None or not _matches(path, original):
            raise MetadataMutationError("A shared image's audio ownership has changed.")


def prepare_companion_backups(manifest: MutationManifest) -> None:
    for move in manifest.companions:
        backup = manifest.companion_backup(move)
        if not path_present(backup):
            _verified_copy(move.source.path, backup, move.source)
        if not _matches(backup, move.source):
            raise MetadataMutationError("A companion backup failed exact verification.")


def move_apply_companions(
    manifest: MutationManifest,
    *,
    reverse: bool,
    operation_id: str,
    completed: list[CompletedMove],
) -> None:
    """Run only the bound moves once the parent records source-removal intent."""

    require_companion_layout(manifest, at_target=reverse, allow_restored_predecessors=reverse)
    moves = reversed(manifest.companions) if reverse else manifest.companions
    backup_root = manifest.backup_path.parent.parent
    if reverse:
        backup_root = platform_paths.managed_path(backup_root)
    copies = tuple(move for move in manifest.companions if move.copy)
    published: list[Path] = []
    if copies and not reverse:
        require_published_album_identity(
            manifest.source.path.parent,
            manifest.target_path.parent,
            departing=(manifest.source.path,),
        )
    folders = MoveFolders([manifest.library_root])
    for move in moves:
        if move.copy:
            if reverse:
                completed.append(_retire_album_copy(move, backup_root, operation_id, folders))
            else:
                require_album_copy_destination(move.target_path.parent, published=published)
                completed.append(_publish_album_copy(move, backup_root, operation_id))
                published.append(move.target_path)
            continue
        planned = _reverse_move(move) if reverse else move
        FilenameRenameService._move_member(planned, operation_id=operation_id, folders=folders)
        completed.append(planned)
    if copies and not reverse:
        require_album_copy_destination(manifest.target_path.parent, published=published)
        require_published_album_identity(
            manifest.source.path.parent,
            manifest.target_path.parent,
            departing=(manifest.source.path,),
        )
    require_companion_layout(manifest, at_target=not reverse, allow_restored_predecessors=reverse)


def require_companion_layout(
    manifest: MutationManifest,
    *,
    at_target: bool,
    allow_restored_predecessors: bool = False,
    restored_name: Path | None = None,
) -> None:
    """Each exact companion is on the expected side, its other name is vacant, and Undo exists."""

    try:
        # Undo has no claim on these two pictures. They may have changed since Apply.
        if at_target and not allow_restored_predecessors and manifest.matching_pictures:
            require_matching_pictures(manifest.matching_pictures)
        if not manifest.companions:
            if (manifest.retains_album_companions or manifest.matching_pictures) and at_target:
                _require_no_new_source_companions(manifest, undo=allow_restored_predecessors)
            return
        _require_ownership(
            manifest,
            allow_restored_predecessors=allow_restored_predecessors,
            restored_name=None if at_target else restored_name,
        )
        for move in manifest.companions:
            expected, vacant = (
                (move.target_path, move.source.path)
                if at_target
                else (
                    move.source.path,
                    move.target_path,
                )
            )
            # A committed original can be edited independently of the created image.
            occupied = not (move.copy and at_target) and path_present(vacant)
            require_exact = not (move.copy and not at_target and allow_restored_predecessors)
            if occupied or (require_exact and not _matches(expected, move.source)):
                raise MetadataMutationError(
                    "A companion path is occupied or its exact contents have changed."
                )
            if not _matches(
                platform_paths.managed_path(manifest.companion_backup(move)), move.source
            ):
                raise MetadataMutationError("A verified companion backup has changed.")
        require_album_destination_roles(manifest.companions, manifest.target_path.parent)
        if at_target:
            _require_no_new_source_companions(manifest, undo=allow_restored_predecessors)
            _require_no_unbound_target_companions(manifest)
    except CompanionFileError as exc:
        raise MetadataMutationError(str(exc)) from exc


def require_planned_companions(
    manifest: MutationManifest, restored: Mapping[Path, tuple[int, str] | None]
) -> None:
    """The companions of a song that newer Undos of the same row put back here first.

    ``restored`` is what those Undos leave: a file's size and content, or None for a place they
    vacate; a path it does not name is read. Who shares the folder cannot be told before they
    ran. The Undo itself asks that with ``require_companion_layout``, before it writes anything.
    """

    try:
        for move in manifest.companions:
            expected, vacant = move.target_path, move.source.path
            holds = (
                restored[expected] == (move.source.size_bytes, move.source.sha256_hex)
                if expected in restored
                else _matches(expected, move.source)
            )
            occupied = not move.copy and (
                restored[vacant] is not None if vacant in restored else path_present(vacant)
            )
            if occupied or not holds:
                raise MetadataMutationError(
                    "A companion path is occupied or its exact contents have changed."
                )
            if not _matches(manifest.companion_backup(move), move.source):
                raise MetadataMutationError("A verified companion backup has changed.")
    except CompanionFileError as exc:
        raise MetadataMutationError(str(exc)) from exc


def compensate_companion_moves(
    completed: Sequence[CompletedMove],
    *,
    operation_id: str,
    library_root: Path,
    failure: Exception,
) -> bool:
    """Reverse this invocation's proven moves. Preserve both sides of an ambiguous effect."""

    return FilenameRenameService._restore_moves(
        reversed(completed), operation_id=operation_id, folders=MoveFolders([library_root])
    ) and not _requires_recovery(failure)


def _clear_own_copy(copy: Path, expected: PathIdentity, *, intact: Path) -> None:
    """0.9.10: remove the hidden copy that the program was making of a companion when it ended.

    Only a whole copy or the exact beginning of one goes, and only beside the ``intact`` file."""

    from beatneat.application import exact_files
    from beatneat.application.file_recovery import _is_partial_copy

    if not path_present(copy):
        return
    found = capture_file_identity(copy)
    if _same_bytes(found, expected) or _is_partial_copy(copy, of=intact, size=expected.size_bytes):
        exact_files.retire_after_restore(intact, expected, copy, found)


def recover_companion_layout(
    manifest: MutationManifest,
    *,
    at_target: bool,
    operation_id: str,
    allow_restored_predecessors: bool = False,
    finish_undo: bool = False,
) -> bool:
    """Recover an unambiguous sidecar layout under the parent's durable recovery intent."""

    if not manifest.companions:
        return True
    try:
        _require_ownership(manifest, allow_restored_predecessors=allow_restored_predecessors)
        if at_target:
            require_album_destination_roles(manifest.companions, manifest.target_path.parent)
        pending: list[CompanionMove] = []
        for move in manifest.companions:
            if not _matches(
                platform_paths.managed_path(manifest.companion_backup(move)), move.source
            ):
                return False
            original = path_present(move.source.path)
            destination = path_present(move.target_path)
            if move.copy:
                # Without a committed checkpoint, both names may also mean an external
                # file occupied the destination. Preserve ambiguous artifacts for recovery.
                if destination != at_target or not _matches(
                    move.target_path if at_target else move.source.path, move.source
                ):
                    return False
                continue
            if finish_undo and not at_target and destination:
                from beatneat.application.exact_files import retire_after_restore

                # The private copy precedes publication. Afterwards both visible
                # names may survive until removal. Each needs its own exact check.
                stage = rename_stage(move.source.path, operation_id)
                if path_present(stage):
                    if original:
                        return False
                    retire_after_restore(move.target_path, move.source, stage, move.source)
                elif original:
                    retire_after_restore(
                        move.source.path, move.source, move.target_path, move.source
                    )
                    continue
            if original == destination:
                return False
            occupied = move.source.path if original else move.target_path
            if not _matches(occupied, move.source):
                return False
            for name in (move.target_path, move.source.path):
                _clear_own_copy(rename_stage(name, operation_id), move.source, intact=occupied)
            if at_target == original:
                pending.append(move if at_target else _reverse_move(move))
        folders = MoveFolders([manifest.library_root])
        for move in pending:
            FilenameRenameService._move_member(move, operation_id=operation_id, folders=folders)
        require_companion_layout(
            manifest, at_target=at_target, allow_restored_predecessors=allow_restored_predecessors
        )
    except (CompanionFileError, FilenameRenameError, MetadataMutationError, OSError, ValueError):
        return False
    return True


def _require_ownership(
    manifest: MutationManifest,
    *,
    allow_restored_predecessors: bool,
    restored_name: Path | None = None,
) -> None:
    source, target = manifest.source.path, manifest.target_path
    source_siblings = folder_paths(source.parent)
    target_siblings = (
        source_siblings if source.parent == target.parent else folder_paths(target.parent)
    )
    if any(not move.shared_folder for move in manifest.companions) and (
        same_stem_media(source_siblings, source) or same_stem_media(target_siblings, target)
    ):
        raise MetadataMutationError("A companion file's audio ownership has changed.")
    if any(move.shared_folder and not move.copy for move in manifest.companions):
        require_original_album_owners(
            restored_name or source,
            source_siblings,
            manifest.folder_departures if allow_restored_predecessors else (),
        )


def _require_no_new_source_companions(manifest: MutationManifest, *, undo: bool) -> None:
    """An added matching sidecar or folder image must trigger a fresh Review."""

    source, target = manifest.source.path, manifest.target_path
    siblings = folder_paths(source.parent)
    folder_at_risk = source.parent != target.parent and not any(
        path != source and is_audio_name(path) for path in siblings
    )
    for path in siblings:
        if (
            path.with_suffix("") == source.with_suffix("")
            and path.suffix.casefold() in TRACK_COMPANION_SUFFIXES
            and not is_album_companion(path)
        ) or (folder_at_risk and is_album_companion(path)):
            from beatneat.application.bulk_undo_recovery import returning_album

            if any(picture.source.path == path for picture in manifest.matching_pictures):
                continue
            if is_album_companion(path) and any(
                move.shared_folder
                and not move.copy
                and move.source.path == path
                and not path_present(move.target_path)
                and _matches(path, move.source)
                and _matches(platform_paths.managed_path(owner.companion_backup(move)), move.source)
                for owner in returning_album.get()
                for move in owner.companions
            ):
                continue
            reason = "The original folder gained a companion during Apply."
            if undo and manifest.retains_album_companions and is_album_companion(path):
                reason += " Undo the later Rename first."
            raise MetadataMutationError(reason)


def _require_no_unbound_target_companions(manifest: MutationManifest) -> None:
    target = manifest.target_path
    bound = {move.target_path for move in manifest.companions}
    if any(
        path not in bound
        and path.with_suffix("") == target.with_suffix("")
        and path.suffix.casefold() in TRACK_COMPANION_SUFFIXES
        and not is_album_companion(path)
        for path in folder_paths(target.parent)
    ):
        raise MetadataMutationError("The destination gained a companion outside the manifest.")
