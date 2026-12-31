"""Durable, bounded coordination for explicitly authorized multi-file Apply and Undo."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from beatneat.application.album_handover import handover_order
from beatneat.application.apply_companions import (
    plan_shared_album_companions,
    require_apply_companion_plan,
)
from beatneat.application.apply_failure_text import (
    APPROVAL_CHANGED,
    CHANGE_WAITING,
    PATH_TOO_LONG,
    bulk_failure_message,
    bulk_stopped_message,
    failure_kind,
    failure_reason,
    member_name,
    next_step,
    put_back_failure_sentence,
    refused_members_message,
)
from beatneat.application.batch_settlement import settle_members
from beatneat.application.companion_creation import (
    CompanionCreationPlan,
    CompanionCreationService,
    check_unoccupied,
)
from beatneat.application.companion_files import (
    CompanionFileError,
    album_copy_moves,
    folder_paths,
    is_audio_name,
)
from beatneat.application.failure_detail import detail_of, failure_detail
from beatneat.application.folder_image_owners import plan_folder_images
from beatneat.application.folder_rest_plan import (
    FolderRest,
    StayingFiles,
    album_folder,
    bind_last_song,
    exported_text_staying,
)
from beatneat.application.intake_inbox import is_manual_lane, saved_intake_folders
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    MetadataMutationReceipt,
    MetadataUndoReceipt,
    PathLimitError,
    receipt_from_event,
    written_paths,
)
from beatneat.application.mutation_plan import (
    CompanionFolderDeparture,
    CompanionMove,
    MatchingPicture,
    MutationAuthorization,
    MutationManifest,
    bind_mutation_companions,
    bind_mutation_playlists,
    build_mutation_manifest,
)
from beatneat.application.path_readiness import (
    manifest_path_violations,
    path_violation_message,
    settings_max_path,
)
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    PlaylistProblem,
    library_search,
    plan_playlist_review,
    require_playlist_original,
    require_playlist_roots,
)
from beatneat.application.playlists_left import PlaylistLeft, playlists_left_sentences
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileEventType,
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.repositories import RootRepository
from beatneat.db.review_state_checkpoint import ReviewStateCheckpoint
from beatneat.db.review_state_checkpoint import capture as capture_review_state
from beatneat.db.review_state_checkpoint import restore as restore_review_state
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.path_limits import PathLimitViolation
from beatneat.domain.scope import ScanRoot

if TYPE_CHECKING:
    from beatneat.application.album_name_parts import AlbumYear
    from beatneat.application.playlist_index import PlaylistSearch


class BulkApplyStopRequested(RuntimeError):
    """The desktop or server asked to stop before the next member."""


class BulkMetadataMutationError(RuntimeError):
    """A batch could not finish while preserving its all-or-compensated contract.

    0.7.48: an Apply failure names what a caller needs to isolate it. ``failed_member_index`` and
    ``failed_member_operation_id`` name the member whose own Apply raised (``None`` when the batch
    stopped elsewhere: projection, journaling, progress), ``completed_members`` how many members
    had committed before it, and ``compensated`` whether every one of them was restored from its
    verified backup (``False``: recovery is required; ``None``: the error is a refusal before any
    file was touched). ``operation_id`` is the batch's ``bulk_file_apply`` transaction.

    0.7.60: ``detail`` is the failed member's failure detail (``application/failure_detail``),
    and ``refused_member_indexes`` every member a refusal before the batch started names (a path
    the write would create is too long: ``PathLimitError``), so a caller leaves all of them out
    at once.

    0.8.62: the message says it in plain words (``application/apply_failure_text``): which file
    of how many (``failed_member_name``, its path inside the library), why (``reason``), what
    happened to the files already written and what to do (``next_step``). ``refusal_kind`` is
    the kind of a refusal before the batch started (``path_too_long``, ``approval_changed``: a
    member's change no longer matches its approval, ``change_waiting``: an interrupted change of
    the member is not settled yet, 0.8.67) and ``refused_member_reasons`` each refused
    member's reason. ``approvals_to_renew`` names the files put back whose approvals could not be
    kept (``db/review_state_checkpoint``): they need approving again.

    0.8.65: ``stopped`` is set when the batch ran with ``when_stopped="keep_written"`` and
    stopped at one file: the files already written stayed written (``StoppedBatch.kept``) and
    only the problem file was set aside (``StoppedBatch.set_aside``, with its reason).
    ``compensated`` is then ``False`` (nothing was put back), so a caller that does not know
    ``stopped`` treats the batch as one whose files stay as they are.

    0.9.9: ``not_put_back`` are the indexes of the files that a batch which could not be
    compensated had already written and did not restore. They are changed files.
    """

    def __init__(
        self,
        message: str,
        *,
        operation_id: str | None = None,
        failed_member_index: int | None = None,
        failed_member_operation_id: str | None = None,
        completed_members: int = 0,
        compensated: bool | None = None,
        detail: dict[str, object] | None = None,
        refused_member_indexes: tuple[int, ...] = (),
        failed_member_name: str | None = None,
        reason: str | None = None,
        next_step: str | None = None,
        refusal_kind: str | None = None,
        refused_member_reasons: Mapping[int, str] | None = None,
        approvals_to_renew: tuple[str, ...] = (),
        stopped: StoppedBatch | None = None,
        not_put_back: tuple[int, ...] = (),
    ) -> None:
        super().__init__(message)
        self.operation_id = operation_id
        self.failed_member_index = failed_member_index
        self.failed_member_operation_id = failed_member_operation_id
        self.completed_members = completed_members
        self.compensated = compensated
        self.detail = detail
        self.refused_member_indexes = refused_member_indexes
        self.failed_member_name = failed_member_name
        self.reason = reason
        self.next_step = next_step
        self.refusal_kind = refusal_kind
        self.refused_member_reasons = dict(refused_member_reasons or {})
        self.approvals_to_renew = approvals_to_renew
        self.stopped = stopped
        self.not_put_back = not_put_back


# 0.8.65: what a stopped batch does with the files it already wrote. ``put_back`` restores
# every one of them from its verified backup (the contract every batch had before);
# ``keep_written`` leaves them written and sets only the problem file aside.
WhenStopped = Literal["put_back", "keep_written"]
# The state of the file a stopped batch set aside:
# ``unchanged``: nothing was written for it; its approval stays and it can be applied again.
# ``written``: its file was written (it is also among ``StoppedBatch.kept``), but a later step
#   of the batch failed (Library and Review catch up at the next start or with Activity's
#   Reconcile inventory).
# ``needs_recovery``: its write stopped part-way and could not be classified; Activity lists it
#   and a restart or Reconcile inventory settles it. Nothing of it may be assumed.
SetAsideState = Literal["unchanged", "written", "needs_recovery"]


@dataclass(frozen=True, slots=True)
class SetAsideMember:
    """The one file a stopped batch could not finish (0.8.65).

    ``index`` is its position in the plan (0-based), ``name`` its path inside the library
    (``apply_failure_text.member_name``), ``source_path`` where it was before the batch and
    ``target_path`` where its write puts it. ``operation_id`` is its own ``file_apply``
    transaction (it may have recorded nothing when the write was refused before its intent).
    ``reason`` says why in plain words and ``detail`` is its failure detail
    (``application/failure_detail``) when one is known.
    """

    index: int
    name: str
    source_path: Path
    target_path: Path
    operation_id: str
    reason: str
    state: SetAsideState
    detail: Mapping[str, object] | None = None

    def document(self) -> dict[str, object]:
        """The JSON form the batch journal keeps (``stopped.set_aside``)."""

        document: dict[str, object] = {
            "member_index": self.index,
            "member_operation_id": self.operation_id,
            "name": self.name,
            "source": str(self.source_path),
            "target": str(self.target_path),
            "reason": self.reason,
            "state": self.state,
        }
        return document


@dataclass(frozen=True, slots=True)
class StoppedBatch:
    """A batch that stopped at one file and kept what it had written (0.8.65).

    ``operation_id`` is the batch's ``bulk_file_apply`` transaction. ``kept`` holds the
    receipt of every file that was written and stays written, in plan order: each receipt's
    ``source_path`` is the file's old path, ``target_path`` its new one (equal for a write in
    place), ``operation_id`` its own committed ``file_apply`` (the file has its own Undo).
    ``set_aside`` is the problem file. ``not_started`` holds the plan positions (0-based) of
    the files after it, which were never started: their approvals stay.
    """

    operation_id: str
    kept: tuple[MetadataMutationReceipt, ...]
    set_aside: SetAsideMember
    not_started: tuple[int, ...] = ()

    @property
    def kept_moves(self) -> tuple[tuple[Path, Path], ...]:
        """(old path, new path) of every kept file whose path changed."""

        return tuple(
            (receipt.source_path, receipt.target_path)
            for receipt in self.kept
            if str(receipt.source_path) != str(receipt.target_path)
        )

    def document(self) -> dict[str, object]:
        """The JSON form for a result document or an activity row."""

        return {
            "operation_id": self.operation_id,
            "kept": [
                {
                    "operation_id": receipt.operation_id,
                    "source": str(receipt.source_path),
                    "target": str(receipt.target_path),
                }
                for receipt in self.kept
            ],
            "set_aside": self.set_aside.document(),
            "not_started": list(self.not_started),
        }


@dataclass(frozen=True, slots=True)
class BulkMutationMember:
    manifest: MutationManifest
    review_candidate_id: str
    # 0.8.67: where the file moves once Navidrome has read its new tags. Not part of this write.
    moves_after_navidrome: Path | None = None
    # 0.9.2: for the preview. Its new folder holds a year that not all songs of the album carry.
    album_year: AlbumYear | None = field(default=None, compare=False)
    # 0.9.2: what moves along after this song, the last of its album, and what stays.
    moving_along: tuple[FolderRest, ...] = ()
    staying_files: tuple[StayingFiles, ...] = ()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.manifest, MutationManifest)
            or not isinstance(self.review_candidate_id, str)
            or not self.review_candidate_id.strip()
            or len(self.review_candidate_id) > 200
        ):
            raise ValueError("Bulk mutation member is invalid.")


def bind_bulk_album_companions(
    members: Sequence[BulkMutationMember],
    session_factory: SessionFactory,
    *,
    copy_shared_album_images: bool = False,
    intake_folders: Sequence[str],
    path_holds: Sequence[tuple[Path, str]] = (),
    blocked_roles: Mapping[Path, str] | None = None,
    image_notes: list[str] | None = None,
) -> tuple[list[BulkMutationMember], dict[Path, str]]:
    """Bind shared images, then settle departures and arrivals before binding playlists."""

    final = list(members)
    held = dict(path_holds)
    roles = dict(blocked_roles or {})
    folders: dict[Path, list[int]] = {}
    for index, member in enumerate(members):
        manifest = member.manifest
        source_folder = manifest.source.path.parent
        if manifest.requires_source_removal and manifest.target_path.parent != source_folder:
            folders.setdefault(source_folder, []).append(index)
    for folder, indexes in folders.items():
        manifests = [members[index].manifest for index in indexes]
        if not any(manifest.retains_album_companions for manifest in manifests):
            continue
        try:
            paths = folder_paths(folder)
            moving = {manifest.source.path: manifest.managed_values for manifest in manifests}
            destinations = {manifest.target_path.parent for manifest in manifests}
            whole_folder = {path for path in paths if is_audio_name(path)} == moving.keys()
            if not whole_folder and (
                not copy_shared_album_images
                or len(destinations) != 1
                or is_manual_lane(folder, intake_folders)
            ):
                continue
            last = manifests[-1]
            owners: tuple[CompanionFolderDeparture, ...] = ()
            pictures: list[MatchingPicture] = []
            if whole_folder:
                owners = tuple(
                    CompanionFolderDeparture(manifest.source, manifest.target_path)
                    for manifest in manifests
                )
                images = plan_shared_album_companions(
                    owners,
                    session_factory,
                    intake_folders=intake_folders,
                    matching_pictures=pictures,
                )
                if not images and not pictures:
                    raise CompanionFileError("The folder images changed while planning Bulk Apply.")
            else:
                destination = next(iter(destinations))
                images = album_copy_moves(paths, folder_paths(destination), destination, moving)
                if not images:
                    continue
            final[indexes[-1]] = replace(
                members[indexes[-1]],
                manifest=bind_mutation_companions(
                    last,
                    companions=last.companions + images,
                    matching_pictures=tuple(pictures),
                    retains_album_companions=not owners,
                    folder_departures=owners[:-1],
                ),
            )
        except (CompanionFileError, OSError, ValueError) as exc:
            for manifest in manifests:
                held[manifest.source.path] = str(exc)
                if isinstance(exc, CompanionFileError) and exc.conflict:
                    roles[manifest.source.path] = exc.conflict.role
    # The preview writes the approved tags even for a file that keeps its old name.
    # Compare those tags on arrival, not the ones about to be replaced.
    current = [member.manifest for member in final]
    image_holds, notes = plan_folder_images(
        {item.source.path: item.target_path for item in current},
        (image for item in current for image in item.companions),
        held,
        blocked_roles=roles,
        values={item.source.path: item.managed_values for item in current},
    )
    held.update(image_holds)
    if image_notes is not None:
        image_notes.extend(notes)
        image_notes.extend(
            picture.note
            for item in current
            if item.source.path not in held
            for picture in item.matching_pictures
        )
    for index, manifest in enumerate(current):
        source = manifest.source.path
        if source in held and manifest.requires_source_removal:
            final[index] = replace(
                members[index],
                manifest=build_mutation_manifest(
                    decision_id=manifest.decision_id,
                    source=manifest.source,
                    managed_values=manifest.managed_values,
                    library_root=manifest.library_root,
                    target_relative_path=PureWindowsPath(
                        *source.relative_to(manifest.library_root).parts
                    ),
                    backup_root=manifest.backup_path.parent.parent,
                    artwork=manifest.artwork,
                ),
            )
    # This is the reviewed order, before any playlist or additional folder files
    # are attached to their album's last departure. Never drop a duplicate selection.
    order = handover_order(
        {member.manifest.source.path: member.manifest.target_path for member in final},
        (image for member in final for image in member.manifest.companions),
    )
    positions = {path: index for index, path in enumerate(order)}
    final.sort(key=lambda member: positions[member.manifest.source.path])
    _bind_what_moves_along(final, session_factory)
    return final, held


def _bind_what_moves_along(
    members: list[BulkMutationMember], session_factory: SessionFactory
) -> None:
    """Give the last song of every album that leaves its folder the other files there."""

    with session_factory() as session:
        settings = UserSettingsRepository(session).load()
    albums: dict[Path, list[int]] = {}
    single: list[int] = []
    for index, member in enumerate(members):
        if (
            settings.move_folder_rest
            and member.manifest.source.path.parent != member.manifest.target_path.parent
        ):
            albums.setdefault(album_folder(member.manifest.source.path), []).append(index)
        else:
            single.append(index)
    notes = exported_text_staying([members[i].manifest for i in single], session_factory)
    if notes:
        by_path = {note.folder / note.names[0]: note for note in notes}
        for index in single:
            member = members[index]
            if note := by_path.get(member.manifest.source.path.with_suffix(".txt")):
                members[index] = replace(member, staying_files=(*member.staying_files, note))
    for indexes in albums.values():
        *earlier, last = (members[index].manifest for index in indexes)
        bound = bind_last_song(last, session_factory, settings, earlier=earlier)
        members[indexes[-1]] = replace(
            members[indexes[-1]],
            manifest=bound.manifest,
            moving_along=bound.moving_along,
            staying_files=bound.staying_files,
        )


def bind_bulk_playlist_updates(
    members: Sequence[BulkMutationMember],
    session_factory: SessionFactory,
    *,
    enabled: bool,
    cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
    search: PlaylistSearch | None = None,
    notes: list[PlaylistProblem] | None = None,
) -> tuple[list[BulkMutationMember], tuple[PlaylistProblem, ...]]:
    """Each playlist changes once, in the last member whose exact move it references (0.8.61:
    the search stops on ``cancelled`` and reports its folders to ``progress``; it uses the
    playlist index, ``search`` or the saved settings' choice). 0.8.64: the review's plain
    notes are added to ``notes`` when it is given. 0.9.10: in a part of a longer Apply, only the
    changes of its own songs (``apply_parts``)."""
    from beatneat.application.apply_parts import part_playlists, too_many_lines

    moving = {
        member.manifest.source.path: index
        for index, member in enumerate(members)
        if member.manifest.requires_source_removal
    }
    if not enabled or not moving:
        return list(members), ()
    with session_factory() as session:
        roots = RootRepository(session).list_roots()
    try:
        changed_paths: dict[Path, Path | None] = {
            source: members[index].manifest.target_path for source, index in moving.items()
        }
        review = plan_playlist_review(
            (ScanRoot(root.path, root.recursive) for root in roots if root.available),
            changed_paths,
            cancelled=cancelled,
            progress=progress,
            search=search or library_search(session_factory),
        )
    except CompanionFileError as exc:
        raise MetadataMutationError(str(exc)) from exc
    review = part_playlists(review, [member.manifest for member in members], session_factory)
    if notes is not None:
        notes.extend(review.notes)
    indexes = {_path_key(source): index for source, index in moving.items()}
    by_member: dict[int, list[PlaylistEdit]] = {}
    dependencies: dict[int, set[int]] = {}
    grouped: set[int] = set()
    for edit in review.edits:
        owners = {indexes[edit.source_key(entry) or ""] for entry in edit.entries}
        final = max(owners)
        by_member.setdefault(final, []).append(edit)
        if len(owners) > 1:
            grouped.update(owners)
            dependencies.setdefault(final, set()).update(owners - {final})
    try:
        updated = [
            replace(
                member,
                manifest=bind_mutation_playlists(
                    member.manifest,
                    tuple(by_member.get(index, ())),
                    departures=tuple(
                        CompanionFolderDeparture(
                            members[prior].manifest.source, members[prior].manifest.target_path
                        )
                        for prior in sorted(dependencies.get(index, ()))
                    ),
                    bulk_undo=index in grouped,
                ),
            )
            for index, member in enumerate(members)
        ]
    except ValueError as error:
        full = too_many_lines(review, [member.manifest for member in members], session_factory)
        raise full or error from error
    return updated, review.problems


@dataclass(frozen=True, slots=True)
class BulkMutationPlan:
    """Immutable, collision-free set of exact per-file manifests."""

    plan_id: str
    members: tuple[BulkMutationMember, ...]

    @classmethod
    def build(cls, members: Sequence[BulkMutationMember]) -> BulkMutationPlan:
        values = tuple(members)
        if not 2 <= len(values) <= 256:
            raise ValueError("Bulk Apply requires 2-256 reviewed files.")
        manifest_ids = tuple(member.manifest.manifest_id for member in values)
        decision_ids = tuple(member.manifest.decision_id for member in values)
        source_keys = tuple(_path_key(member.manifest.source.path) for member in values)
        target_keys = tuple(_path_key(member.manifest.target_path) for member in values)
        if (
            len(set(manifest_ids)) != len(values)
            or len(set(decision_ids)) != len(values)
            or len(set(source_keys)) != len(values)
            or len(set(target_keys)) != len(values)
        ):
            raise ValueError(
                "Bulk Apply members must have distinct decisions, sources, and targets."
            )
        sources = set(source_keys)
        for source_key, target_key in zip(source_keys, target_keys, strict=True):
            if target_key != source_key and target_key in sources:
                raise ValueError(
                    "Bulk Apply cannot move one file onto another selected source path."
                )
        occupied = sources | set(target_keys)
        prior_departures: set[CompanionFolderDeparture] = set()
        audio_by_stem: dict[str, int] = {}
        for member in values:
            stem = _path_key(member.manifest.target_path.with_suffix(""))
            audio_by_stem[stem] = audio_by_stem.get(stem, 0) + 1
        companion_roles: set[tuple[str, str]] = set()
        playlist_group: set[Path] = set()
        playlist_undo_required: set[Path] = set()
        for member in values:
            if not set(member.manifest.folder_departures).issubset(prior_departures):
                raise ValueError(
                    "Bulk Apply's shared folder assets require earlier reviewed moves."
                )
            if not set(member.manifest.playlist_departures).issubset(prior_departures):
                raise ValueError("Bulk Apply playlist edits require earlier reviewed moves.")
            if member.manifest.playlist_departures:
                playlist_group.add(member.manifest.source.path)
                playlist_group.update(
                    move.source.path for move in member.manifest.playlist_departures
                )
            if member.manifest.playlist_bulk_undo:
                playlist_undo_required.add(member.manifest.source.path)
            prior_departures.add(
                CompanionFolderDeparture(member.manifest.source, member.manifest.target_path)
            )
            for move in member.manifest.companions:
                old, new = _path_key(move.source.path), _path_key(move.target_path)
                role = (_path_key(move.target_path.parent), move.target_path.stem.casefold())
                if (
                    old in occupied
                    or new in occupied
                    or (move.shared_folder and role in companion_roles)
                    or (
                        not move.shared_folder
                        and audio_by_stem[_path_key(move.target_path.with_suffix(""))] != 1
                    )
                ):
                    raise ValueError("Bulk Apply companion paths or audio ownership overlap.")
                occupied.update((old, new))
                if move.shared_folder:
                    companion_roles.add(role)
            for edit in member.manifest.playlist_edits:
                key = _path_key(edit.path)
                if key in occupied:
                    raise ValueError("Bulk Apply changed a playlist more than once.")
                occupied.add(key)
        if playlist_group != playlist_undo_required:
            raise ValueError("Bulk Apply playlist Undo is missing a reviewed track.")
        plan_id = _calculate_plan_id(values)
        return cls(plan_id=plan_id, members=values)

    def __post_init__(self) -> None:
        if self.plan_id != _calculate_plan_id(self.members):
            raise ValueError("Bulk mutation plan identity is invalid.")

    @property
    def companions(self) -> tuple[CompanionMove, ...]:
        return tuple(move for member in self.members for move in member.manifest.companions)

    @property
    def moves_files_along(self) -> bool:
        return any(member.manifest.takes_files_along for member in self.members)

    @property
    def playlist_edits(self) -> tuple[PlaylistEdit, ...]:
        return tuple(edit for member in self.members for edit in member.manifest.playlist_edits)

    @property
    def backup_count(self) -> int:
        return sum(member.manifest.backup_count for member in self.members)

    @property
    def backup_bytes(self) -> int:
        return sum(member.manifest.backup_bytes for member in self.members)


@dataclass(frozen=True, slots=True)
class BulkMutationAuthorization:
    """One explicit confirmation bound to the complete immutable batch."""

    plan_id: str
    apply_authorized: bool
    manifest_ids: tuple[str, ...]
    source_removal_manifest_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            not _is_digest(self.plan_id)
            or self.apply_authorized is not True
            or not 2 <= len(self.manifest_ids) <= 256
            or len(set(self.manifest_ids)) != len(self.manifest_ids)
            or any(not _is_digest(value) for value in self.manifest_ids)
            or len(set(self.source_removal_manifest_ids)) != len(self.source_removal_manifest_ids)
            or not set(self.source_removal_manifest_ids).issubset(self.manifest_ids)
        ):
            raise ValueError("Bulk mutation authorization is invalid.")


@dataclass(frozen=True, slots=True)
class BulkMetadataMutationReceipt:
    operation_id: str
    plan: BulkMutationPlan
    authorization: BulkMutationAuthorization
    member_receipts: tuple[MetadataMutationReceipt, ...]


@dataclass(frozen=True, slots=True)
class BulkMetadataUndoReceipt:
    operation_id: str
    parent_receipt: BulkMetadataMutationReceipt
    member_receipts: tuple[MetadataUndoReceipt, ...]

    @property
    def playlists_left(self) -> tuple[PlaylistLeft, ...]:
        """0.9.10: the playlists that something else changed since. They stay as they are."""

        left = {
            each.path: each for undone in self.member_receipts for each in undone.playlists_left
        }
        return tuple(left.values())


class BulkMetadataMutationExecutor:
    """Apply a batch or compensate every completed member in reverse order."""

    def __init__(
        self,
        *,
        event_store: BulkFileTransactionEventStore,
        file_event_store: FileTransactionEventStore,
        project: Callable[[str], object],
        progress: Callable[[int, int, str], None] | None = None,
    ) -> None:
        self._event_store = event_store
        self._file_event_store = file_event_store
        self._project = project
        self._progress = progress

    def apply(
        self,
        *,
        plan: BulkMutationPlan,
        authorization: BulkMutationAuthorization,
        lyrics_companions: Mapping[str, tuple[CompanionCreationPlan, bytes]] | None = None,
        album_review: bool = False,
        when_stopped: WhenStopped = "put_back",
        stop_requested: Callable[[], bool] | None = None,
        operation_id: str | None = None,
    ) -> BulkMetadataMutationReceipt:
        """Write every member, or stop at the first one that cannot be finished.

        ``when_stopped`` (0.8.65) says what a stopped batch does with the files it already
        wrote. ``put_back`` (the default, and every batch's contract before): each is restored
        from its verified backup, in reverse order, and the error's ``compensated`` says
        whether all of them were. ``keep_written`` (Bulk Apply):
        they stay written, only the problem file is set aside, and the error carries
        ``stopped`` (``StoppedBatch``): the kept receipts, the set-aside file with its reason,
        and the positions never started.
        """

        if when_stopped not in ("put_back", "keep_written"):
            raise ValueError("A batch's when_stopped is put_back or keep_written.")
        self._require_authorization(plan, authorization)
        # 0.7.60: every member's paths first, before the batch records anything: one member a
        # path of which is too long no longer rolls back the members written before it.
        self._require_paths_within_limits(plan)
        # 0.8.62: and every member's durable Review authority: one whose change no longer
        # matches its approval stopped a production batch at its third file of 32 (after two
        # were written and put back); now the batch is refused first, naming every such file.
        self._require_review_authority(plan, authorization)
        # 0.8.67: and whether an interrupted change of one of its files is still waiting.
        self._require_no_waiting_change([member.manifest for member in plan.members])
        intake_folders = (
            saved_intake_folders(self._file_event_store.session_factory)
            if any(
                move.shared_folder for member in plan.members for move in member.manifest.companions
            )
            else ()
        )
        for member in plan.members:
            if member.manifest.has_companion_scope:
                require_apply_companion_plan(
                    member.manifest, intake_folders=intake_folders, before_predecessors=True
                )
        require_playlist_roots(
            plan.playlist_edits,
            self._file_event_store.session_factory,
            require_resolved_removals=True,
        )
        try:
            for edit in plan.playlist_edits:
                require_playlist_original(edit)
        except CompanionFileError as exc:
            raise BulkMetadataMutationError(str(exc)) from exc
        companion_plans = lyrics_companions or {}
        self._require_lyrics_companions(plan, companion_plans)
        run_part = operation_id is not None
        operation_id = operation_id or uuid4().hex
        member_operation_ids = tuple(uuid4().hex for _member in plan.members)
        base = _base_payload(plan, member_operation_ids=member_operation_ids)
        if run_part:
            from beatneat.db.review_runs import remember_reviews

            base["review_checkpoint"] = remember_reviews(
                self._file_event_store.session_factory,
                operation_id,
                [item.manifest.source.path for item in plan.members],
            )
        if album_review:
            base["album_review"] = True
        base["apply_authorized"] = True
        base["source_removal_manifest_ids"] = list(authorization.source_removal_manifest_ids)
        self._record(operation_id, "INTENT_RECORDED", base)
        executor = MetadataMutationExecutor(event_store=self._file_event_store)
        companions = CompanionCreationService(self._file_event_store.session_factory)
        receipts: list[MetadataMutationReceipt] = []
        completed_folder_operations: dict[Path, str] = {}
        # The member whose own Apply is running (0.7.48: named by the error when it raises).
        applying: int | None = None
        # 0.8.62: the member the batch is at (its Apply, projection or journal step), for the
        # plain message, and each member's Review state before its write, put back if the batch
        # is compensated (``db/review_state_checkpoint``).
        position = 0
        checkpoints: dict[int, ReviewStateCheckpoint | Literal[False] | None] = {}
        try:
            for index, member in enumerate(plan.members):
                position = index
                if stop_requested is not None and stop_requested():
                    raise BulkApplyStopRequested("Stopped before writing this file.")
                checkpoints[index] = self._review_checkpoint(member.manifest.source.path)
                per_file_authorization = MutationAuthorization(
                    manifest_id=member.manifest.manifest_id,
                    apply_authorized=True,
                    source_removal_authorized=(
                        member.manifest.manifest_id in authorization.source_removal_manifest_ids
                    ),
                    review_candidate_id=member.review_candidate_id,
                )
                applying = index
                member_id = member_operation_ids[index]
                creation = companion_plans.get(member.manifest.manifest_id)
                companion = (
                    None
                    if creation is None
                    else companions.publish(
                        creation[0],
                        data=creation[1],
                        owner=member.manifest.source,
                        parent_operation_id=member_id,
                    )
                )
                try:
                    if companion is not None:
                        companions.verify_published(companion)
                    try:
                        receipt = executor.apply(
                            manifest=member.manifest,
                            authorization=per_file_authorization,
                            operation_id=member_id,
                            completed_folder_operations=completed_folder_operations,
                        )
                    except Exception:
                        # 0.8.65: a file whose Apply raised although its write
                        # is provably finished is treated as written, and the batch goes on.
                        finished = (
                            self._provably_finished(member_id)
                            if when_stopped == "keep_written"
                            else None
                        )
                        if finished is None:
                            raise
                        receipt = finished
                    receipts.append(receipt)
                finally:
                    if companion is not None:
                        companions.finish(companion)
                if companion is not None:
                    companions.require_committed(companion.operation_id)
                applying = None
                self._project(receipt.operation_id)
                self._record(
                    operation_id,
                    "MEMBER_COMMITTED",
                    {
                        **base,
                        "member_index": index,
                        "member_operation_id": receipt.operation_id,
                    },
                )
                completed_folder_operations[receipt.source_path] = receipt.operation_id
                if self._progress is not None:
                    self._progress(index + 1, len(plan.members), str(receipt.target_path))
        except Exception as exc:
            if (
                when_stopped == "keep_written"
                and not companion_plans
                and all(self._has_its_own_undo(receipt) for receipt in receipts)
            ):
                self._stop_keeping_written(
                    operation_id,
                    base,
                    receipts,
                    exc,
                    plan=plan,
                    position=position,
                    failed_member_index=applying,
                    member_operation_ids=member_operation_ids,
                )
            self._compensate_apply(
                operation_id,
                base,
                receipts,
                executor,
                exc,
                plan=plan,
                position=position,
                checkpoints=checkpoints,
                failed_member_index=applying,
                failed_member_operation_id=(
                    None if applying is None else member_operation_ids[applying]
                ),
                failed_companion_scope=(
                    applying is not None
                    and (
                        plan.members[applying].manifest.has_companion_scope
                        or bool(plan.members[applying].manifest.playlist_edits)
                        or plan.members[applying].manifest.managed_values.lyrics is not None
                    )
                ),
                failed_lyrics_companion=(
                    applying is not None
                    and plan.members[applying].manifest.manifest_id in companion_plans
                ),
            )
        self._record(operation_id, "COMMITTED", base)
        return BulkMetadataMutationReceipt(
            operation_id=operation_id,
            plan=plan,
            authorization=authorization,
            member_receipts=tuple(receipts),
        )

    def _provably_finished(self, member_operation_id: str) -> MetadataMutationReceipt | None:
        """The receipt of a member whose Apply raised although its write is finished (0.8.65).

        Only when its own journal stopped at a recovery state and its files prove the write
        (``file_recovery.roll_forward_file_apply``): the new file holds exactly the approved
        bytes, a renamed file's original is gone, and the backup holds exactly the original.
        The write is then recorded as committed, as start-up recovery would record it. Any
        doubt returns None, and the batch stops at this file.
        """

        from beatneat.application.file_recovery import roll_forward_file_apply

        try:
            events = self._file_event_store.load_transaction(member_operation_id)
            if not events or events[-1].event_type not in {"RECOVERY_INTENT", "RECOVERY_REQUIRED"}:
                return None
            if roll_forward_file_apply(self._file_event_store, member_operation_id) is None:
                return None
            return receipt_from_event(
                self._file_event_store.load_transaction(member_operation_id)[-1]
            )
        except Exception:
            return None

    def _has_its_own_undo(self, receipt: MetadataMutationReceipt) -> bool:
        """Whether a written file can be undone by itself (0.8.65).

        A stopped batch has no whole-batch Undo, so a file is kept only when its own Undo
        works: not when its playlist-file update is shared with other files of the batch, and
        not when it belongs to a lyrics or tag-edit batch that is undone as a whole.
        """

        from sqlalchemy import select

        from beatneat.db.review_execution_repository import grouped_metadata_decision

        manifest = receipt.manifest
        if manifest.playlist_bulk_undo:
            return False
        values = manifest.managed_values
        if values.lyrics is None and values.tag_patch is None:
            return True
        try:
            with self._file_event_store.session_factory() as session:
                return not session.scalar(select(grouped_metadata_decision(manifest.decision_id)))
        except Exception:
            return False

    def _stop_keeping_written(
        self,
        operation_id: str,
        base: dict[str, object],
        receipts: list[MetadataMutationReceipt],
        cause: Exception,
        *,
        plan: BulkMutationPlan,
        position: int,
        failed_member_index: int | None,
        member_operation_ids: Sequence[str],
    ) -> None:
        """Close a batch that stopped at one file, keeping the files already written (0.8.65).

        The files already written stay written; only the problem
        file is set aside and listed, with the reason. Nothing is put back. The batch is
        closed at once when the problem file is settled (nothing was written for it);
        otherwise it waits for that file's own recovery (start-up or Reconcile inventory).
        Always raises ``BulkMetadataMutationError`` with ``stopped``.
        """

        at = failed_member_index if failed_member_index is not None else position
        member = plan.members[at]
        manifest = member.manifest
        member_operation_id = member_operation_ids[at]
        state = self._set_aside_state(
            member_operation_id,
            written=failed_member_index is None and at < len(receipts),
        )
        detail = detail_of(cause)
        reason = failure_reason(
            cause,
            paths=(
                manifest.source.path,
                manifest.target_path,
                manifest.backup_path,
                manifest.staging_path,
            ),
        )
        step = next_step(cause)
        name = member_name(manifest)
        set_aside = SetAsideMember(
            index=at,
            name=name,
            source_path=manifest.source.path,
            target_path=manifest.target_path,
            operation_id=member_operation_id,
            reason=reason,
            state=state,
            detail=detail,
        )
        stopped = StoppedBatch(
            operation_id=operation_id,
            kept=tuple(receipts),
            set_aside=set_aside,
            not_started=tuple(range(at + 1, len(plan.members))),
        )
        message = bulk_stopped_message(
            position=at + 1,
            total=len(plan.members),
            name=name,
            reason=reason,
            kept=len(receipts),
            state=state,
            step=step,
        )
        payload: dict[str, object] = {
            **base,
            "completed_members": len(receipts),
            "error_kind": type(cause).__name__,
            "failed_member_index": at,
            "failed_member_position": at + 1,
            "failed_member_name": name,
            "error_reason": reason,
            "error_message": message,
            "stopped": {
                "mode": "keep_written",
                "set_aside": set_aside.document(),
                "kept_member_count": len(receipts),
                "not_started_member_count": len(stopped.not_started),
            },
        }
        if detail is not None:
            payload["error_detail"] = detail
        try:
            settlement = settle_members(member_operation_ids, self._file_event_store)
        except Exception:
            settlement = None
        if settlement is not None:
            # Every file is settled: the batch is closed now and needs no attention.
            payload.update(settlement.fields())
        self._record(operation_id, "RECOVERY_REQUIRED", payload)
        raise BulkMetadataMutationError(
            message,
            operation_id=operation_id,
            failed_member_index=at,
            failed_member_operation_id=member_operation_id,
            completed_members=len(receipts),
            compensated=False,
            detail=detail,
            failed_member_name=name,
            reason=reason,
            next_step=step,
            stopped=stopped,
        ) from cause

    def _set_aside_state(self, member_operation_id: str, *, written: bool) -> SetAsideState:
        """What became of the file a stopped batch set aside, from its own journal."""

        if written:
            return "written"
        try:
            events = self._file_event_store.load_transaction(member_operation_id)
        except Exception:
            return "needs_recovery"
        if not events or events[-1].event_type in {
            "ABORTED",
            "ROLLED_BACK",
            "RECOVERED_NOT_PROMOTED",
        }:
            return "unchanged"
        return "needs_recovery"

    def _compensate_apply(
        self,
        operation_id: str,
        base: dict[str, object],
        receipts: list[MetadataMutationReceipt],
        executor: MetadataMutationExecutor,
        cause: Exception,
        *,
        plan: BulkMutationPlan | None = None,
        position: int | None = None,
        checkpoints: Mapping[int, ReviewStateCheckpoint | Literal[False] | None] | None = None,
        failed_member_index: int | None = None,
        failed_member_operation_id: str | None = None,
        failed_companion_scope: bool = False,
        failed_lyrics_companion: bool = False,
    ) -> None:
        compensation_operation_ids = tuple(uuid4().hex for _receipt in receipts)
        compensation_base = {
            **base,
            "compensation_operation_ids": list(compensation_operation_ids),
        }
        # 0.7.60: what the failed member met (errno, the system's message, which path), not
        # only the exception's class: an earlier record said "OSError" and nothing else.
        detail = detail_of(cause)
        failure_fields: dict[str, object] = {"error_kind": type(cause).__name__}
        if detail is not None:
            failure_fields["error_detail"] = detail
        if failed_member_index is not None:
            failure_fields["failed_member_index"] = failed_member_index
        # 0.8.62: the file (its path inside the library) and the reason, in plain words, kept
        # on every compensation event: the message the batch's error, Activity and the Apply
        # banner show. A member is named by index when the batch has no plan to name it from.
        at = failed_member_index if failed_member_index is not None else position
        count = base.get("member_count")
        total = len(plan.members) if plan is not None else count if isinstance(count, int) else 1
        manifest = (
            plan.members[at].manifest
            if plan is not None and at is not None and 0 <= at < len(plan.members)
            else None
        )
        name = member_name(manifest) if manifest is not None else None
        if at is not None:
            failure_fields["failed_member_position"] = at + 1
        if name is not None:
            failure_fields["failed_member_name"] = name
        # 0.8.64: the file's own paths, so a reason that starts with its name keeps it as it is.
        reason = failure_reason(
            cause,
            paths=()
            if manifest is None
            else (
                manifest.source.path,
                manifest.target_path,
                manifest.backup_path,
                manifest.staging_path,
            ),
        )
        letter_repair = plan is not None and all(
            member.manifest.managed_values.letter_run_id is not None for member in plan.members
        )
        step = (
            "After fixing the problem, open Fix garbled letters and check the changes again."
            if letter_repair
            else next_step(cause)
        )
        failure_fields["error_reason"] = reason

        # 0.8.62: the files put back whose approvals could not be kept (approve them again).
        renew: list[str] = []
        # 0.8.65: the file that could not be put back, its Undo and the reason. Before, the
        # error was swallowed here and the batch closed "recovery required" with no word of
        # which put-back failed or why (production, 2026-12-06).
        put_back_failure: dict[str, object] | None = None
        stay: dict[Path, PlaylistLeft] = {}  # 0.9.10: playlists that something else changed

        def plain(compensated: bool) -> str:
            return bulk_failure_message(
                position=(at or 0) + 1,
                total=total,
                name=name or f"file {(at or 0) + 1}",
                reason=reason,
                completed=len(receipts),
                compensated=compensated,
                step=step,
                recorded_after_write=failed_member_index is None
                and at is not None
                and at < len(receipts),
                approvals_to_renew=tuple(reversed(renew)),
                letter_repair=letter_repair,
                put_back_failure=None
                if put_back_failure is None
                else (
                    cast(int, put_back_failure["member_position"]),
                    str(put_back_failure["member_name"]),
                    str(put_back_failure["error_reason"]),
                ),
            )

        self._record(
            operation_id,
            "COMPENSATION_INTENT",
            {
                **compensation_base,
                "completed_members": len(receipts),
                **failure_fields,
                "error_message": plain(True),
            },
        )
        failed_events = (
            self._file_event_store.load_transaction(failed_member_operation_id)
            if failed_companion_scope and failed_member_operation_id is not None
            else ()
        )
        # Settle this member's files and any linked companions before compensating the batch.
        compensation_failed = bool(
            failed_events and failed_events[-1].event_type == "RECOVERY_REQUIRED"
        )
        companions = CompanionCreationService(self._file_event_store.session_factory)
        if failed_lyrics_companion and failed_member_operation_id is not None:
            try:
                companions.require_parent_undo_layout(failed_member_operation_id)
            except CompanionFileError:
                compensation_failed = True
        written = set(range(len(receipts)))  # 0.9.9: without those that were put back
        for index, receipt in reversed(tuple(enumerate(receipts))):
            if compensation_failed:
                break
            try:
                undo_receipt = executor.undo(
                    receipt, operation_id=compensation_operation_ids[index], grouped=True
                )
                if receipt.manifest.managed_values.lyrics is not None:
                    companions.require_parent_undone(receipt.operation_id)
                self._project(undo_receipt.operation_id)
                stay.update({each.path: each for each in undo_receipt.playlists_left})
                # 0.8.62: the restored file keeps its approval (its Review state before the
                # write), so the batch can be applied again; otherwise it is named.
                approval_kept = self._restore_review_checkpoint(
                    (checkpoints or {}).get(index, False)
                )
                if not approval_kept:
                    renew.append(member_name(receipt.manifest))
                self._record(
                    operation_id,
                    "MEMBER_ROLLED_BACK",
                    {
                        **compensation_base,
                        "member_index": index,
                        "member_operation_id": receipt.operation_id,
                        "undo_operation_id": undo_receipt.operation_id,
                        "approval_kept": approval_kept,
                    },
                )
                written.discard(index)
            except Exception as undo_exc:
                compensation_failed = True
                put_back_failure = _put_back_failure(
                    undo_exc,
                    index=index,
                    receipt=receipt,
                    undo_operation_id=compensation_operation_ids[index],
                )
                break
        terminal: BulkFileEventType = "RECOVERY_REQUIRED" if compensation_failed else "ROLLED_BACK"
        message = (
            f"{plain(not compensation_failed)} {playlists_left_sentences(stay.values())}".strip()
        )
        self._record(
            operation_id,
            terminal,
            {
                **compensation_base,
                "completed_members": len(receipts),
                **failure_fields,
                "error_message": message,
                **({"approvals_to_renew": list(reversed(renew))} if renew else {}),
                **({"put_back_failure": put_back_failure} if put_back_failure else {}),
            },
        )
        raise BulkMetadataMutationError(
            message,
            operation_id=operation_id,
            failed_member_index=failed_member_index,
            failed_member_operation_id=failed_member_operation_id,
            completed_members=len(receipts),
            compensated=not compensation_failed,
            detail=detail,
            failed_member_name=name,
            reason=reason,
            next_step=step,
            approvals_to_renew=tuple(reversed(renew)),
            not_put_back=tuple(sorted(written)),
        ) from cause

    def _review_checkpoint(self, path: Path) -> ReviewStateCheckpoint | Literal[False] | None:
        """A member's Review state before its write (None: the file has no inventory record,
        so there is nothing to keep; False: it could not be read)."""

        try:
            return capture_review_state(self._file_event_store.session_factory, path)
        except Exception:
            return False

    def _restore_review_checkpoint(
        self, checkpoint: ReviewStateCheckpoint | Literal[False] | None
    ) -> bool:
        """Put a compensated member's Review state back; whether its approval was kept."""

        if checkpoint is None:
            return True
        if checkpoint is False:
            return False
        try:
            return restore_review_state(self._file_event_store.session_factory, checkpoint)
        except Exception:
            return False

    @staticmethod
    def _require_lyrics_companions(
        plan: BulkMutationPlan, creations: Mapping[str, tuple[CompanionCreationPlan, bytes]]
    ) -> None:
        members = {member.manifest.manifest_id: member.manifest for member in plan.members}
        for manifest_id, (creation, data) in creations.items():
            manifest = members.get(manifest_id)
            if (
                manifest is None
                or manifest.managed_values.lyrics is None
                or manifest.source.path != manifest.target_path
                or manifest.companions
                or creation.kind != "lyrics"
                or creation.owner != manifest.source.path
                or creation.library_root != manifest.library_root
                or creation.backup_root != manifest.backup_path.parent.parent
                or creation.authority != manifest_id
                or (len(data), hashlib.sha256(data).hexdigest())
                != (creation.size_bytes, creation.sha256)
            ):
                raise BulkMetadataMutationError("A lyrics file differs from the reviewed batch.")
            check_unoccupied(creation)

    def _require_paths_within_limits(self, plan: BulkMutationPlan) -> None:
        """Refuse the batch, before it starts, when a member's path would be invalid (0.7.60).

        Raises ``BulkMetadataMutationError`` (``compensated`` ``None``: nothing was touched)
        naming every such member in ``refused_member_indexes``.
        """

        try:
            settings = self._file_event_store.load_settings()
        except Exception:
            settings = None
        max_path = settings_max_path(settings)
        refused: list[tuple[int, tuple[PathLimitViolation, ...]]] = []
        for index, member in enumerate(plan.members):
            violations = manifest_path_violations(member.manifest, max_path=max_path)
            if violations:
                refused.append((index, violations))
        if not refused:
            return
        first_index, first = refused[0]
        cause = PathLimitError(path_violation_message(first), first)
        # 0.8.62: each refused file's own reason (which path, how long) and the advice.
        reasons = {
            index: "a path this write would create is too long for the file system ("
            + "; ".join(item.summary() for item in violations[:4])
            + ")"
            for index, violations in refused
        }
        advice = path_violation_message(first).rsplit("Nothing was written. ", 1)[-1]
        raise BulkMetadataMutationError(
            refused_members_message(
                [
                    (index, member_name(plan.members[index].manifest), reasons[index])
                    for index, _violations in refused
                ],
                total=len(plan.members),
                step=advice,
            ),
            failed_member_index=first_index,
            compensated=None,
            detail=cause.detail,
            refused_member_indexes=tuple(index for index, _violations in refused),
            failed_member_name=member_name(plan.members[first_index].manifest),
            reason=failure_reason(cause),
            next_step=next_step(cause),
            refusal_kind=PATH_TOO_LONG,
            refused_member_reasons=reasons,
        ) from cause

    def _require_review_authority(
        self, plan: BulkMutationPlan, authorization: BulkMutationAuthorization
    ) -> None:
        """Refuse the batch, before it starts, when a member's write would lack its exact
        durable Review authority (0.8.62).

        Each member's Apply is held to the same rule at its first journal event
        (``FileTransactionEventStore.require_apply_authority``); asking first means a refused
        member no longer stops the batch after others were written and put back. Raises
        ``BulkMetadataMutationError`` (``compensated`` None: nothing was touched) naming every
        such member and its reason.
        """

        try:
            problems = self._file_event_store.review_authority_problems(
                [
                    (
                        member.manifest,
                        member.review_candidate_id,
                        member.manifest.manifest_id in authorization.source_removal_manifest_ids,
                    )
                    for member in plan.members
                ]
            )
        except Exception:
            # The question is a convenience: each member's Apply still asks it exactly.
            return
        if not problems:
            return
        refused = sorted(problems)
        reasons = {
            index: f"its change no longer matches its approval ({problems[index]})"
            for index in refused
        }
        first = refused[0]
        cause = MetadataMutationError(
            f"File Apply lacks the exact immutable Review execution snapshot: {problems[first]}.",
            kind=APPROVAL_CHANGED,
            reason=reasons[first],
        )
        raise BulkMetadataMutationError(
            refused_members_message(
                [
                    (index, member_name(plan.members[index].manifest), reasons[index])
                    for index in refused
                ],
                total=len(plan.members),
                step=next_step(cause),
            ),
            failed_member_index=first,
            compensated=None,
            detail=failure_detail(cause, step="check_authority"),
            refused_member_indexes=tuple(refused),
            failed_member_name=member_name(plan.members[first].manifest),
            reason=reasons[first],
            next_step=next_step(cause),
            refusal_kind=failure_kind(cause),
            refused_member_reasons=reasons,
        ) from cause

    def _require_no_waiting_change(self, manifests: Sequence[MutationManifest]) -> None:
        """Refuse the batch, before it starts, when an interrupted change of one of its files is
        still waiting (0.8.67).

        Each file's own write asks the same question. Asking first means that one waiting song
        no longer stops the batch after others were written. Raises
        ``BulkMetadataMutationError`` (``compensated`` None) naming every such file.
        """

        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        factory = self._file_event_store.session_factory

        def waiting(chosen: Sequence[MutationManifest]) -> MetadataMutationError | None:
            paths = [path for manifest in chosen for path in written_paths(manifest)]
            try:
                guard_rename_paths(factory, paths, MetadataMutationError)
            except MetadataMutationError as exc:
                return exc
            return None

        if waiting(manifests) is None:
            return
        causes = {
            index: cause
            for index, manifest in enumerate(manifests)
            if (cause := waiting([manifest])) is not None
        }
        if not causes:
            return  # settled in the meantime
        first = min(causes)
        cause = causes[first]
        cause.kind = CHANGE_WAITING
        reason = failure_reason(cause)
        raise BulkMetadataMutationError(
            refused_members_message(
                [(index, member_name(manifests[index]), reason) for index in sorted(causes)],
                total=len(manifests),
                step=next_step(cause),
            ),
            failed_member_index=first,
            compensated=None,
            detail=failure_detail(cause, step="check_waiting_changes"),
            refused_member_indexes=tuple(sorted(causes)),
            failed_member_name=member_name(manifests[first]),
            reason=reason,
            next_step=next_step(cause),
            refusal_kind=CHANGE_WAITING,
            refused_member_reasons=dict.fromkeys(sorted(causes), reason),
        ) from cause

    def require_confirmed_batch(
        self, receipt: BulkMetadataMutationReceipt, *, verify_current_files: bool = True
    ) -> BulkMetadataMutationReceipt:
        """Check the confirmed plan and ordered members before undoing a linked write."""
        durable = self._receipt_from_parent(
            receipt.operation_id, verify_current_files=verify_current_files
        )
        if _receipt_identity(durable) != _receipt_identity(receipt):
            raise BulkMetadataMutationError(
                "Bulk Undo receipt does not match the durable committed batch."
            )
        return durable

    def undo(self, receipt: BulkMetadataMutationReceipt) -> BulkMetadataUndoReceipt:
        self.require_confirmed_batch(receipt)
        companions = CompanionCreationService(self._file_event_store.session_factory)
        for member in receipt.member_receipts:
            if member.manifest.managed_values.lyrics is not None:
                companions.require_parent_undo_layout(member.operation_id)
        require_playlist_roots(
            receipt.plan.playlist_edits,
            self._file_event_store.session_factory,
            require_resolved_removals=True,
        )
        for member in receipt.member_receipts:
            if member.manifest.playlist_edits or member.manifest.playlist_bulk_undo:
                MetadataMutationExecutor.require_undo_layout(
                    member, shared_lines=self._file_event_store.shared_playlist_lines
                )
        # 0.8.67: before the first song is put back, as Apply asks before it writes one.
        self._require_no_waiting_change([item.manifest for item in receipt.member_receipts])
        operation_id = uuid4().hex
        member_operation_ids = tuple(
            member_receipt.operation_id for member_receipt in receipt.member_receipts
        )
        undo_operation_ids = tuple(uuid4().hex for _member in receipt.member_receipts)
        base = {
            **_base_payload(receipt.plan, member_operation_ids=member_operation_ids),
            "undo_operation_ids": list(undo_operation_ids),
        }
        self._record(
            operation_id,
            "INTENT_RECORDED",
            base,
            kind="bulk_file_undo",
            parent_operation_id=receipt.operation_id,
        )
        executor = MetadataMutationExecutor(event_store=self._file_event_store)
        undo_receipts: list[MetadataUndoReceipt] = []
        try:
            for index in range(len(receipt.member_receipts) - 1, -1, -1):
                undo_receipt = executor.undo(
                    receipt.member_receipts[index],
                    operation_id=undo_operation_ids[index],
                    grouped=True,
                )
                if receipt.member_receipts[index].manifest.managed_values.lyrics is not None:
                    companions.require_parent_undone(receipt.member_receipts[index].operation_id)
                self._project(undo_receipt.operation_id)
                undo_receipts.append(undo_receipt)
                self._record(
                    operation_id,
                    "MEMBER_UNDONE",
                    {
                        **base,
                        "member_index": index,
                        "member_operation_id": receipt.member_receipts[index].operation_id,
                        "undo_operation_id": undo_receipt.operation_id,
                    },
                    kind="bulk_file_undo",
                    parent_operation_id=receipt.operation_id,
                )
                if self._progress is not None:
                    self._progress(
                        len(undo_receipts),
                        len(receipt.member_receipts),
                        str(undo_receipt.parent_receipt.source_path),
                    )
        except Exception as exc:
            # 0.8.65: which file could not be put back, its Undo and the reason (the member
            # the loop was at: members are undone from the last one back).
            at = len(receipt.member_receipts) - 1 - len(undo_receipts)
            failure = _put_back_failure(
                exc,
                index=at,
                receipt=receipt.member_receipts[at],
                undo_operation_id=undo_operation_ids[at],
            )
            message = (
                "Bulk Undo stopped; completed restores remain safe and recovery evidence "
                "was preserved. "
                + put_back_failure_sentence(
                    at + 1,
                    str(failure["member_name"]),
                    str(failure["error_reason"]),
                    total=len(receipt.member_receipts),
                )
            )
            self._record(
                operation_id,
                "RECOVERY_REQUIRED",
                {
                    **base,
                    "completed_members": len(undo_receipts),
                    "error_kind": type(exc).__name__,
                    "error_message": message,
                    "put_back_failure": failure,
                },
                kind="bulk_file_undo",
                parent_operation_id=receipt.operation_id,
            )
            raise BulkMetadataMutationError(
                message,
                operation_id=operation_id,
                compensated=False,
                failed_member_index=at,
                failed_member_name=str(failure["member_name"]),
                reason=str(failure["error_reason"]),
                detail=detail_of(exc),
            ) from exc
        self._record(
            operation_id,
            "COMMITTED",
            {
                **base,
            },
            kind="bulk_file_undo",
            parent_operation_id=receipt.operation_id,
        )
        return BulkMetadataUndoReceipt(
            operation_id=operation_id,
            parent_receipt=receipt,
            member_receipts=tuple(undo_receipts),
        )

    def latest_undoable_receipt(
        self, *, include_linked_moves: bool = False
    ) -> BulkMetadataMutationReceipt | None:
        event = self._event_store.latest_undoable_apply()
        if event is None:
            return None
        try:
            return self._receipt_from_event(event)
        except MetadataMutationError as exc:
            if include_linked_moves and exc.kind == "undo_target_unavailable":
                from beatneat.application.rename_after_apply import can_restore_moved_apply

                receipt = self._receipt_from_event(event, verify_current_files=False)
                if can_restore_moved_apply(
                    self._event_store.session_factory, event.operation_id, receipt.member_receipts
                ):
                    return receipt
            if exc.kind == "undo_backup_unavailable":
                from beatneat.application.review_tag_history import can_go_back

                receipt = self._receipt_from_event(event, verify_current_files=False)
                if can_go_back(self._event_store.session_factory, receipt.member_receipts):
                    return receipt
            raise

    def receipt_for_operation(
        self, operation_id: str, *, verify_current_files: bool = True
    ) -> BulkMetadataMutationReceipt:
        """Rebuild one exact committed batch receipt from durable member evidence."""

        return self._receipt_from_parent(operation_id, verify_current_files=verify_current_files)

    def _receipt_from_parent(
        self, operation_id: str, *, verify_current_files: bool = True
    ) -> BulkMetadataMutationReceipt:
        events = self._event_store.load_transaction(operation_id)
        if not events or events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
            raise BulkMetadataMutationError(
                "Nothing was undone. Activity has no completed Bulk Apply for this batch."
            )
        return self._receipt_from_event(events[-1], verify_current_files=verify_current_files)

    def _receipt_from_event(
        self,
        event: BulkFileTransactionEvent,
        *,
        verify_current_files: bool = True,
    ) -> BulkMetadataMutationReceipt:
        operation_ids = event.payload.get("member_operation_ids")
        if not isinstance(operation_ids, list) or not 2 <= len(operation_ids) <= 256:
            raise BulkMetadataMutationError("Committed batch member evidence is invalid.")
        receipts: list[MetadataMutationReceipt] = []
        for operation_id in operation_ids:
            if not isinstance(operation_id, str):
                raise BulkMetadataMutationError("Committed batch member identity is invalid.")
            file_events = self._file_event_store.load_transaction(operation_id)
            if not file_events or file_events[-1].event_type not in {
                "COMMITTED",
                "RECOVERED_COMMITTED",
            }:
                raise BulkMetadataMutationError("Committed batch member is not durable.")
            receipts.append(
                receipt_from_event(file_events[-1], verify_current_files=verify_current_files)
            )
        members = tuple(
            BulkMutationMember(value.manifest, value.authorization.review_candidate_id)
            for value in receipts
        )
        plan = BulkMutationPlan.build(members)
        if plan.plan_id != event.payload.get("plan_id"):
            raise BulkMetadataMutationError("Committed batch plan identity is invalid.")
        removal_ids = tuple(
            member.manifest.manifest_id
            for member in members
            if member.manifest.requires_source_removal
        )
        return BulkMetadataMutationReceipt(
            operation_id=event.operation_id,
            plan=plan,
            authorization=BulkMutationAuthorization(
                plan_id=plan.plan_id,
                apply_authorized=True,
                manifest_ids=tuple(member.manifest.manifest_id for member in members),
                source_removal_manifest_ids=removal_ids,
            ),
            member_receipts=tuple(receipts),
        )

    @staticmethod
    def _require_authorization(
        plan: BulkMutationPlan, authorization: BulkMutationAuthorization
    ) -> None:
        manifest_ids = tuple(member.manifest.manifest_id for member in plan.members)
        required_removals = tuple(
            member.manifest.manifest_id
            for member in plan.members
            if member.manifest.requires_source_removal
        )
        if (
            authorization.plan_id != plan.plan_id
            or authorization.manifest_ids != manifest_ids
            or authorization.source_removal_manifest_ids != required_removals
        ):
            raise BulkMetadataMutationError(
                "Bulk execution authorization does not match the complete reviewed batch."
            )

    def _record(
        self,
        operation_id: str,
        event_type: BulkFileEventType,
        payload: dict[str, object],
        *,
        kind: Literal["bulk_file_apply", "bulk_file_undo"] = "bulk_file_apply",
        parent_operation_id: str | None = None,
    ) -> BulkFileTransactionEvent:
        return self._event_store.append(
            operation_id=operation_id,
            transaction_kind=kind,
            event_type=event_type,
            payload=payload,
            parent_operation_id=parent_operation_id,
        )


def _put_back_failure(
    exc: Exception, *, index: int, receipt: MetadataMutationReceipt, undo_operation_id: str
) -> dict[str, object]:
    """What the batch journal keeps about a file that could not be put back (0.8.65): the
    file (position, name, its Apply), its Undo's operation id and the reason."""

    failure: dict[str, object] = {
        "member_index": index,
        "member_position": index + 1,
        "member_name": member_name(receipt.manifest),
        "member_operation_id": receipt.operation_id,
        "undo_operation_id": undo_operation_id,
        "error_kind": type(exc).__name__,
        "error_reason": failure_reason(
            exc,
            paths=(
                receipt.source_path,
                receipt.target_path,
                receipt.backup_path,
                receipt.manifest.staging_path,
            ),
        ),
    }
    detail = detail_of(exc)
    if detail is not None:
        failure["error_detail"] = detail
    return failure


def _base_payload(
    plan: BulkMutationPlan, *, member_operation_ids: Sequence[str]
) -> dict[str, object]:
    if len(member_operation_ids) != len(plan.members):
        raise ValueError("Bulk member operation identity count does not match the plan.")
    return {
        "plan_id": plan.plan_id,
        "manifest_ids": [member.manifest.manifest_id for member in plan.members],
        "member_operation_ids": list(member_operation_ids),
        "member_count": len(plan.members),
    }


def _calculate_plan_id(members: Sequence[BulkMutationMember]) -> str:
    payload = [
        {
            "manifest_id": member.manifest.manifest_id,
            "candidate_id": member.review_candidate_id,
            "source_removal": member.manifest.requires_source_removal,
        }
        for member in members
    ]
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def _receipt_identity(receipt: BulkMetadataMutationReceipt) -> tuple[object, ...]:
    return (
        receipt.operation_id,
        receipt.plan.plan_id,
        tuple(value.operation_id for value in receipt.member_receipts),
    )


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _is_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )
