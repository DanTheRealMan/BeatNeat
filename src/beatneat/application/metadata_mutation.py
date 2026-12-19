"""Transactional managed-ID3 writes and optional standardized-path promotion."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import shutil
import stat as stat_module
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from beatneat import platform_paths
from beatneat.application import navidrome_moves, phase_timing
from beatneat.application.apply_failure_text import (
    APPROVAL_CHANGED,
    DESTINATION_EXISTS,
    LINK_IN_PATH,
    PATH_HOLD,
    PATH_TOO_LONG,
    RECOVERY_REQUIRED,
    SOURCE_CHANGED,
    SOURCE_MISSING,
    VERIFICATION,
    left_copy_note,
)
from beatneat.application.failure_detail import FAILURE_KEY, failure_detail, os_error_text
from beatneat.application.failure_detail import describe as describe_failure
from beatneat.application.media_fields_set import FIELDS_SET_KEY, fields_set_by
from beatneat.application.media_fields_set import document as fields_document
from beatneat.application.mutation_plan import (
    ManifestArtwork,
    MutationAuthorization,
    MutationManifest,
    PathIdentity,
    SourceIdentity,
    bind_mutation_companions,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    require_backup_outside_library,
    serialize_mutation_manifest,
    undo_safety_paths,
    undo_staging_path,
)
from beatneat.application.over_long_paths import KeptPathRefused
from beatneat.application.path_readiness import (
    manifest_path_violations,
    path_violation_message,
    settings_max_path,
)
from beatneat.application.removal_settling import (
    DELETE_PENDING,
    SOURCE_REMOVAL_KEY,
    settle_removal,
)
from beatneat.audio.id3_writer import (
    EmbeddedArtwork,
    ID3WriteError,
    ManagedID3Values,
    stage_id3_copy,
)
from beatneat.audio.tag_preservation import TagSnapshot
from beatneat.db.file_transaction_repository import (
    TAG_BEFORE_STATE_KEY,
    FileEventType,
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.domain.cleared_fields import TAG_FIELDS
from beatneat.domain.naming import NamingError, numbered_fitting_name, with_visible_filename
from beatneat.domain.path_limits import (
    PathLimitViolation,
    bounded_marked_name,
    bounded_operation_name,
)
from beatneat.domain.release_identity import ReleaseIdentityPlan
from beatneat.filesystem import path_identity
from beatneat.logging import diagnostic_event

if TYPE_CHECKING:
    from beatneat.application.artwork_mutation import ArtworkMutationReceipt
    from beatneat.application.companion_files import ConfirmedCompanionMoves
    from beatneat.application.media_server_settings import NavidromeConnection
    from beatneat.application.playlist_file_updates import PlaylistProblem


class MetadataMutationError(RuntimeError):
    """Raised when a tag/path transaction cannot proceed without ambiguity.

    ``detail`` (0.7.60) describes a failed write's cause when one is known: the step, the
    exception kind and the first operating-system error (``application/failure_detail``).

    ``kind`` and ``reason`` (0.8.62) say why in plain words: the refusal's kind
    (``application/apply_failure_text``: ``source_changed``, ``approval_changed``...) and, when
    the refusal knows more than its kind, its own clause ("its approval writes no genre, but
    this Apply would write "BadMusic""). Activity, Recent jobs and the Apply banner show them.
    """

    detail: dict[str, object] | None = None
    kind: str | None = None
    reason: str | None = None

    def __init__(self, *args: object, kind: str | None = None, reason: str | None = None) -> None:
        super().__init__(*args)
        if kind is not None:
            self.kind = kind
        if reason is not None:
            self.reason = reason


class ChangedUndoTarget(MetadataMutationError):
    """The file differs from the last tag write. A later cover may explain it."""


def written_paths(manifest: MutationManifest) -> tuple[Path, ...]:
    """Every path an Apply or Undo of this change touches, for the check of waiting changes."""

    return (
        manifest.source.path,
        manifest.target_path,
        manifest.staging_path,
        manifest.backup_path,
        *(path for move in manifest.companions for path in (move.source.path, move.target_path)),
        *(edit.path for edit in manifest.playlist_edits),
    )


class PathLimitError(MetadataMutationError):
    """A write refused before its intent: a path it would create is too long (0.7.60).

    Nothing was recorded or written. ``violations`` names each path (``domain/path_limits``).
    """

    kind = PATH_TOO_LONG

    def __init__(self, message: str, violations: tuple[PathLimitViolation, ...]) -> None:
        super().__init__(message)
        self.violations = violations
        self.detail = {
            "error_kind": "PathLimitError",
            "step": "check_paths",
            "path_limits": [item.document() for item in violations],
        }


# 0.7.38: a promoted file is flushed and read back again after a brief access denial. Plex
# reacts to the share's change notification by opening the new file at once; reopening it for
# writing (the durability flush) then fails with a sharing violation for a moment.
_POST_PROMOTION_ACCESS_RETRY_DELAYS = (0.05, 0.10, 0.20, 0.40, 0.80)


def _retry_access_denied[T](operation: Callable[[], T]) -> T:
    """Run one step on a just-promoted file, retrying a bounded number of access denials."""

    for delay in _POST_PROMOTION_ACCESS_RETRY_DELAYS:
        try:
            return operation()
        except PermissionError:
            time.sleep(delay)
    return operation()


@dataclass(frozen=True, slots=True)
class CollisionSafeMutationManifest:
    """Exact Apply manifest plus a standardized destination skipped for safety.

    ``release_identity`` (0.7.50) is the plan of the file's MusicBrainz identifiers the
    manifest's ``managed_values.musicbrainz`` carries (current, written and why), for previews.
    ``value_convergence`` (0.7.97, part A): how the write's spelling convergence
    changed an approved value (the album artist: approved, written, rule), for previews.
    ``numbered_for`` (0.7.97 part A, ruling dh): the occupied standardized destination
    a numbered name ("Artist - Title (2).mp3") was written instead of.
    ``renamed_to_fit`` (0.8.x, unreleased; setting ``over_long_paths``): the write renames the
    file only because its current path is too long to keep (``WriteTarget.fit_document``).
    """

    manifest: MutationManifest
    skipped_occupied_destination: Path | None = None
    release_identity: ReleaseIdentityPlan | None = None
    value_convergence: Mapping[str, Any] | None = None
    numbered_for: Path | None = None
    renamed_to_fit: Mapping[str, Any] | None = None
    path_change_hold: str | None = None
    playlist_problems: tuple[PlaylistProblem, ...] = ()
    # 0.8.64: the playlist review's plain notes (no confirmation), such as Kodi's.
    playlist_notes: tuple[PlaylistProblem, ...] = ()
    review_date_reapproval: bool = False
    # 0.8.67: where the file moves once Navidrome has read its new tags (``tags_before_move``).
    moves_after_navidrome: Path | None = None


def tags_before_move(
    planned: CollisionSafeMutationManifest, connection: NavidromeConnection
) -> CollisionSafeMutationManifest:
    """Write the tags where the file is, when Navidrome knows it. It loses a song's plays when the
    tags and the place both change between two of its scans, so the move follows its next scan
    (``automation/move_after_tags``). Without Navidrome nothing changes here."""

    if not connection.enabled:
        return planned
    from beatneat.application.media_server_settings import navidrome_reads_first

    manifest = planned.manifest
    if (
        not manifest.requires_source_removal
        # Rename only… never numbers files. A path too long to keep can't stay.
        or planned.numbered_for is not None
        or planned.renamed_to_fit is not None
        or not navidrome_reads_first(connection, manifest.source.path)
    ):
        return planned
    place = manifest.source.path.relative_to(manifest.library_root)
    try:
        kept = build_mutation_manifest(
            decision_id=manifest.decision_id,
            source=manifest.source,
            managed_values=manifest.managed_values,
            library_root=manifest.library_root,
            target_relative_path=PureWindowsPath(*place.parts),
            backup_root=manifest.backup_path.parent.parent,
            artwork=manifest.artwork,
        )
    except ValueError:
        return planned
    return replace(planned, manifest=kept, moves_after_navidrome=manifest.target_path)


def build_collision_safe_mutation_manifest(
    *,
    decision_id: str,
    source: SourceIdentity,
    managed_values: ManagedID3Values,
    library_root: Path,
    target_relative_path: PureWindowsPath,
    backup_root: Path,
    artwork: ManifestArtwork | None = None,
    numbered_name: Callable[[Path], bool] | None = None,
    carry_companions: bool = False,
    allow_folder_companions: bool = False,
    copy_shared_album_images: bool = False,
    confirmed_companions: ConfirmedCompanionMoves | None = None,
    cue_sheet_hold: str | None = None,
    intake_folders: Sequence[str],
) -> CollisionSafeMutationManifest:
    """Keep tag Apply available when a requested rename would overwrite another file.

    0.7.97 part A (ruling dh): when ``numbered_name(occupant)`` says the file
    holding the standardized name is another recording (``tranche_filename_collisions`` =
    ``report_duplicates``) or a distinct track of the same album with the same title
    (``title_repeat_suffix`` = ``numbered``), the write takes the first free numbered name in
    the same folder ("Artist - Title (2).mp3", up to 99) instead of keeping its current name;
    ``numbered_for`` names the occupied destination. A copy of the same audio keeps its current
    name as before (the duplicates lane decides it)."""

    from beatneat.application.companion_files import (
        CompanionFileError,
        CompanionReviewRequired,
        album_copy_deferred,
        apply_companion_moves,
        apply_path_hold,
        matching_companion_plan,
        path_present,
    )
    from beatneat.audio.wavpack_media import wavpack_path_change_refusal

    requested = build_mutation_manifest(
        decision_id=decision_id,
        source=source,
        managed_values=managed_values,
        library_root=library_root,
        target_relative_path=target_relative_path,
        backup_root=backup_root,
        artwork=artwork,
    )
    if library_root.anchor.casefold() != backup_root.anchor.casefold():
        # Compare alternate spellings at preview time. Journal decoding and the manifest ID
        # depend only on the actual spellings recorded in the manifest.
        roots = path_identity.mapped_drive_roots()
        require_backup_outside_library(
            path_identity.mapped_share_spelling(library_root, roots),
            path_identity.mapped_share_spelling(backup_root, roots),
        )
    wavpack_hold = (
        wavpack_path_change_refusal(source.path, requested.target_path)
        if str(source.path) != str(requested.target_path)
        else None
    )
    hold = cue_sheet_hold or wavpack_hold or apply_path_hold(source.path, requested.target_path)
    if (
        hold is not None
        and cue_sheet_hold is None
        and wavpack_hold is None
        and carry_companions
        and requested.requires_source_removal
        and not path_present(requested.target_path)
    ):
        try:
            companions, retains_album_companions = apply_companion_moves(
                source.path,
                requested.target_path,
                allow_folder_companions=allow_folder_companions,
                intake_folders=intake_folders,
                copy_values=managed_values
                if copy_shared_album_images
                and not album_copy_deferred(
                    (confirmed_companions or {}).get(str(requested.target_path), ())
                )
                else None,
            )
            confirmed_plan = matching_companion_plan(
                requested.target_path,
                companions,
                confirmed_companions or {},
                retains_album_companions=retains_album_companions,
            )
            if companions or retains_album_companions:
                if confirmed_companions is not None and confirmed_plan is None:
                    # Full Auto must keep the approval available for a fresh preview.
                    # Even an in-place tag write would consume it.
                    raise CompanionReviewRequired(requested.target_path, companions)
                return CollisionSafeMutationManifest(
                    manifest=bind_mutation_companions(
                        requested,
                        companions=companions,
                        retains_album_companions=retains_album_companions,
                        folder_departures=(
                            () if confirmed_plan is None else confirmed_plan.folder_departures
                        ),
                    )
                )
        except (CompanionFileError, ValueError) as exc:
            hold = str(exc)
    if hold is not None:
        try:
            retained = build_mutation_manifest(
                decision_id=decision_id,
                source=source,
                managed_values=managed_values,
                library_root=library_root,
                target_relative_path=PureWindowsPath(*source.path.relative_to(library_root).parts),
                backup_root=backup_root,
                artwork=artwork,
            )
        except ValueError as exc:
            raise KeptPathRefused("companion_path_hold", hold) from exc
        return CollisionSafeMutationManifest(manifest=retained, path_change_hold=hold)
    if not requested.requires_source_removal or not requested.target_path.exists():
        return CollisionSafeMutationManifest(manifest=requested)
    if numbered_name is not None and numbered_name(requested.target_path):
        relative = PureWindowsPath(target_relative_path)
        stem, suffix = PureWindowsPath(relative.name).stem, PureWindowsPath(relative.name).suffix
        for number in range(2, 100):
            candidate = build_mutation_manifest(
                decision_id=decision_id,
                source=source,
                managed_values=managed_values,
                library_root=library_root,
                target_relative_path=relative.with_name(f"{stem} ({number}){suffix}"),
                backup_root=backup_root,
                artwork=artwork,
            )
            if wavpack_path_change_refusal(source.path, candidate.target_path) is not None:
                continue
            if not candidate.requires_source_removal or not candidate.target_path.exists():
                return CollisionSafeMutationManifest(
                    manifest=candidate, numbered_for=requested.target_path
                )
    # The fallback keeps the file where it is, never under a hidden name (0.7.27): a current
    # ".38 Special - Hold On Loosely.mp3" keeps its visible spelling ("<U+2024>38 Special ...").
    current_relative = with_visible_filename(
        PureWindowsPath(*source.path.relative_to(library_root).parts)
    )
    try:
        fallback = build_mutation_manifest(
            decision_id=decision_id,
            source=source,
            managed_values=managed_values,
            library_root=library_root,
            target_relative_path=current_relative,
            backup_root=backup_root,
            artwork=artwork,
        )
    except ValueError:
        # 0.8.x (unreleased): the current path cannot be kept (too long to write), so the
        # requested name is taken numbered instead ("Name (2).mp3"), shortened to fit.
        numbered = _numbered_free_manifest(
            decision_id=decision_id,
            source=source,
            managed_values=managed_values,
            library_root=library_root,
            target_relative_path=PureWindowsPath(target_relative_path),
            backup_root=backup_root,
            artwork=artwork,
        )
        if numbered is None:
            raise ValueError(
                "The file's current path is too long to keep, and its new name and every "
                "numbered name up to '(99)' are taken; rename one of them first."
            ) from None
        return CollisionSafeMutationManifest(manifest=numbered, numbered_for=requested.target_path)
    if fallback.requires_source_removal and fallback.target_path.exists():
        raise ValueError(
            "The standardized destination and the visible spelling of this hidden file's "
            "current name are both occupied; rename one of them first."
        )
    return CollisionSafeMutationManifest(
        manifest=fallback,
        skipped_occupied_destination=requested.target_path,
    )


def _numbered_free_manifest(
    *,
    decision_id: str,
    source: SourceIdentity,
    managed_values: ManagedID3Values,
    library_root: Path,
    target_relative_path: PureWindowsPath,
    backup_root: Path,
    artwork: ManifestArtwork | None,
) -> MutationManifest | None:
    """The first numbered name (2-99) of ``target_relative_path`` that no file holds."""

    for number in range(2, 100):
        try:
            relative = numbered_fitting_name(target_relative_path, number)
        except NamingError:
            return None
        candidate = build_mutation_manifest(
            decision_id=decision_id,
            source=source,
            managed_values=managed_values,
            library_root=library_root,
            target_relative_path=relative,
            backup_root=backup_root,
            artwork=artwork,
        )
        if not candidate.requires_source_removal or not candidate.target_path.exists():
            return candidate
    return None


@dataclass(frozen=True, slots=True)
class MetadataMutationReceipt:
    operation_id: str
    manifest: MutationManifest
    authorization: MutationAuthorization
    source_path: Path
    target_path: Path
    backup_path: Path
    before: SourceIdentity
    after: SourceIdentity
    committed_at: datetime


@dataclass(frozen=True, slots=True)
class MetadataUndoReceipt:
    operation_id: str
    parent_receipt: MetadataMutationReceipt
    filesystem_committed_at: datetime


# The decisions whose Apply is being written in this process. Writing is held by one process,
# so an open journal entry of a decision listed here is a live write, never a broken one.
_WRITING: Final[set[str]] = set()
_WRITING_LOCK: Final = Lock()


@contextlib.contextmanager
def _writing_decision(decision_id: str) -> Iterator[None]:
    """One Apply at a time for one decision. A second one is refused before it reads or writes."""

    with _WRITING_LOCK:
        if decision_id in _WRITING:
            raise MetadataMutationError(
                "This confirmation was already used. Its Apply is being written now.",
                kind=APPROVAL_CHANGED,
                reason="the same Apply is already being written",
            )
        _WRITING.add(decision_id)
    try:
        yield
    finally:
        with _WRITING_LOCK:
            _WRITING.discard(decision_id)


class MetadataMutationExecutor:
    """Execute one immutable manifest with backup, atomic promotion, and Undo."""

    def __init__(self, *, event_store: FileTransactionEventStore) -> None:
        self._event_store = event_store

    def _guard_rename_paths(self, manifest: MutationManifest) -> None:
        from beatneat.application.filename_playlist_recovery import guard_rename_paths

        guard_rename_paths(
            self._event_store.session_factory, written_paths(manifest), MetadataMutationError
        )

    @phase_timing.timed("transaction", label="file transaction", counter="transactions")
    def apply(
        self,
        *,
        manifest: MutationManifest,
        authorization: MutationAuthorization,
        operation_id: str | None = None,
        artwork: EmbeddedArtwork | None = None,
        on_step: Callable[[str], None] | None = None,
        completed_folder_operations: Mapping[Path, str] | None = None,
    ) -> MetadataMutationReceipt:
        """Apply one manifest, once at a time for its decision (``_apply``)."""

        with _writing_decision(manifest.decision_id):
            return self._apply(
                manifest=manifest,
                authorization=authorization,
                operation_id=operation_id,
                artwork=artwork,
                on_step=on_step,
                completed_folder_operations=completed_folder_operations,
            )

    def _apply(
        self,
        *,
        manifest: MutationManifest,
        authorization: MutationAuthorization,
        operation_id: str | None,
        artwork: EmbeddedArtwork | None,
        on_step: Callable[[str], None] | None,
        completed_folder_operations: Mapping[Path, str] | None,
    ) -> MetadataMutationReceipt:
        """Apply one manifest; ``artwork`` must be exactly the cover a schema 5 manifest binds.

        A manifest that carries a reviewed cover (0.7.17) writes the managed tags and that cover
        in the same staged rewrite: one intent, one backup, one staged copy, one promotion.
        ``on_step`` (0.8.20) hears each step's name as it starts ("record_intent",
        "create_verified_backup", ...), for a progress line; it never changes the transaction
        (an error it raises is ignored).
        """

        def at(name: str) -> str:
            if on_step is not None:
                with contextlib.suppress(Exception):
                    on_step(name)
            return name

        if authorization.manifest_id != manifest.manifest_id:
            raise MetadataMutationError(
                "Execution authorization does not match the reviewed manifest."
            )
        _require_exact_artwork(manifest, authorization, artwork)
        self._guard_rename_paths(manifest)
        previous = self._event_store.latest_blocking_apply_for_decision(manifest.decision_id)
        if previous is not None and previous.event_type == "RECOVERY_REQUIRED":
            # Older builds treated timestamp-only normalization by Windows/SMB as
            # ambiguous. Re-evaluate the original checkpoint using byte identity;
            # no retry is allowed unless the stale recovery record closes safely.
            from beatneat.application.file_recovery import (
                retry_required_file_transaction,
            )

            retry_required_file_transaction(self._event_store, previous.operation_id)
            previous = self._event_store.latest_blocking_apply_for_decision(manifest.decision_id)
        if previous is not None:
            if previous.event_type not in {
                "FILESYSTEM_COMMITTED",
                "PROJECTION_INTENT",
                "PROJECTION_UPDATED",
                "COMMITTED",
            }:
                raise MetadataMutationError(
                    "A previous Apply for this proposal still requires transaction recovery. "
                    "Restart BeatNeat to run recovery, then review Activity." + left_copy_note(),
                    kind=RECOVERY_REQUIRED,
                )
            # A new writer must never run its post-commit work (especially backup release)
            # against another writer's receipt. An exact retry can still finish projection.
            if operation_id is not None and previous.operation_id != operation_id:
                raise MetadataMutationError(
                    "This approval was already used. Refresh Review before applying again.",
                    kind=APPROVAL_CHANGED,
                    reason="it was applied before",
                )
            try:
                prior_receipt = receipt_from_event(previous)
            except MetadataMutationError as exc:
                raise MetadataMutationError(
                    "This proposal was applied previously, but its committed target or backup "
                    "has since changed. Refresh and approve a new proposal before applying again.",
                    kind=APPROVAL_CHANGED,
                    reason="it was applied before, and the file it wrote has changed since",
                ) from exc
            if (
                prior_receipt.authorization.review_candidate_id != authorization.review_candidate_id
                or prior_receipt.manifest.managed_values != manifest.managed_values
                or prior_receipt.manifest.artwork != manifest.artwork
                or prior_receipt.manifest.companions != manifest.companions
                or prior_receipt.manifest.retains_album_companions
                != manifest.retains_album_companions
                or prior_receipt.manifest.folder_departures != manifest.folder_departures
                or prior_receipt.manifest.playlist_edits != manifest.playlist_edits
                or prior_receipt.manifest.playlist_departures != manifest.playlist_departures
                or prior_receipt.manifest.playlist_bulk_undo != manifest.playlist_bulk_undo
                or prior_receipt.target_path != _target_path(manifest)
            ):
                raise MetadataMutationError(
                    "This approval already authorized a different committed Apply. Refresh and "
                    "approve the current proposal before applying it.",
                    kind=APPROVAL_CHANGED,
                    reason="its approval was already used by a different Apply",
                )
            # The filesystem write already committed. Returning its durable receipt is
            # idempotent and lets every caller finish or resume inventory projection.
            return prior_receipt
        # Keep the exact absolute path that the user reviewed and that the durable
        # decision authorized.  Resolving it again can rewrite a valid Windows/SMB
        # alias and sever the link to the inventory row even though the same file is
        # still present.  Reparse components are refused independently below.
        source = manifest.source.path
        for path in (
            source,
            manifest.library_root,
            manifest.target_path,
            manifest.backup_path,
            manifest.staging_path,
        ):
            _assert_no_reparse_components(path)
        _assert_regular_file(source)
        target = _target_path(manifest)
        from beatneat.application.apply_companions import (
            compensate_companion_moves,
            move_apply_companions,
            prepare_companion_backups,
            require_apply_companion_plan,
            require_companion_layout,
            require_folder_departures,
        )
        from beatneat.application.companion_files import apply_path_hold
        from beatneat.application.filename_rename import CompletedMove
        from beatneat.application.intake_inbox import saved_intake_folders
        from beatneat.application.playlist_file_transactions import (
            PLAYLIST_SWAP_EVIDENCE,
            PlaylistSwap,
            discard_prepared_playlist_swaps,
            playlist_swaps_document,
            prepare_review_playlist_swaps,
            publish_playlist_swap,
            require_playlist_publication,
            settle_review_playlist_swaps,
        )
        from beatneat.application.playlist_file_updates import require_playlist_roots
        from beatneat.audio.wavpack_media import wavpack_path_change_refusal

        def require_companion_safe_path() -> None:
            if str(source) != str(target):
                refusal = wavpack_path_change_refusal(source, target)
                if refusal is not None:
                    raise MetadataMutationError(refusal, kind=PATH_HOLD)
            if manifest.has_companion_scope:
                intake_folders = (
                    saved_intake_folders(self._event_store.session_factory)
                    if any(move.shared_folder for move in manifest.companions)
                    else ()
                )
                require_apply_companion_plan(manifest, intake_folders=intake_folders)
                return
            hold = apply_path_hold(source, target)
            if hold is not None:
                raise MetadataMutationError(hold, kind=PATH_HOLD)

        def require_departed_owners() -> None:
            departures = tuple(
                dict.fromkeys((*manifest.folder_departures, *manifest.playlist_departures))
            )
            if departures:
                require_folder_departures(
                    departures,
                    completed=completed_folder_operations or {},
                    file_events=self._event_store,
                )

        require_companion_safe_path()
        require_departed_owners()
        require_playlist_roots(
            manifest.playlist_edits,
            self._event_store.session_factory,
            require_resolved_removals=True,
        )
        moved = target != source
        if moved and not authorization.source_removal_authorized:
            raise MetadataMutationError(
                "A standardized move requires explicit source-removal authorization."
            )
        if moved and target.exists():
            raise MetadataMutationError(
                "The standardized destination already exists.", kind=DESTINATION_EXISTS
            )
        # 0.7.60: a write a path of which a file system (or Windows without long paths) would
        # refuse is refused here, before any intent, backup or staged copy.
        _require_paths_within_limits(manifest, self._event_store)

        source_descriptor = _open_stable_source_handle(source)
        try:
            before = _identity_from_open_handle(source, source_descriptor)
            if before != manifest.source:
                raise MetadataMutationError(
                    "The source changed after authorization; Apply was refused.",
                    kind=SOURCE_CHANGED,
                )
        except Exception:
            os.close(source_descriptor)
            raise
        operation_id = operation_id or uuid4().hex
        _validate_requested_operation_id(operation_id)
        backup = manifest.backup_path
        staged = manifest.staging_path
        promoted = False
        promotion_intended = False
        source_removed = False
        intent_recorded = False
        terminal = False
        after: SourceIdentity | None = None
        companions_moved: list[CompletedMove] = []
        playlist_swaps: tuple[PlaylistSwap, ...] = ()
        playlists_started = False
        payload: dict[str, object] = {}
        # 0.7.60: the step that is running, for the failure detail the journal records.
        step = at("record_intent")
        try:
            intent_payload = _intent_payload(
                manifest=manifest,
                authorization=authorization,
                source=source,
                target=target,
                backup=backup,
                staged=staged,
                before=before,
            )
            try:
                self._event_store.require_apply_authority(intent_payload)
            except ValueError as exc:
                # 0.8.62: which part of the approval differs, in plain words (production: "its
                # approval writes no genre, but this Apply would write "BadMusic"").
                problem = getattr(exc, "problem", None)
                raise MetadataMutationError(
                    "File Apply requires the exact immutable Review execution snapshot"
                    + (f": {problem}." if problem else "."),
                    kind=APPROVAL_CHANGED,
                    reason=(
                        f"its change no longer matches its approval ({problem})"
                        if problem
                        else None
                    ),
                ) from exc
            payload = intent_payload
            with navidrome_moves.move_intent(
                self._event_store.session_factory,
                (target,) if moved else (),
                error=MetadataMutationError,
            ):
                self._record(operation_id, "file_apply", "INTENT_RECORDED", intent_payload)
            intent_recorded = True
            step = at("create_verified_backup")
            _create_or_reuse_verified_backup(
                source=source,
                source_descriptor=source_descriptor,
                backup=backup,
                expected_source=before,
            )
            if manifest.companions:
                step = at("create_verified_companion_backups")
                prepare_companion_backups(manifest)
            if manifest.playlist_edits:
                step = at("prepare_playlist_updates")
                playlist_swaps = prepare_review_playlist_swaps(manifest, operation_id, undo=False)
            step = at("create_target_folder")
            target.parent.mkdir(parents=True, exist_ok=True)
            # 0.7.54: the source's tags, compactly, for the journal (the backup holds exactly
            # the source's bytes), so a loss stays recoverable under database-history backups.
            snapshot, before_state = self._tag_before_state(
                backup,
                source.suffix,
                early_fields=frozenset(
                    TAG_FIELDS[name] for name in manifest.managed_values.cleared
                ),
            )
            # 0.7.57: the staged copy's preservation check compares with that same snapshot of
            # the verified backup instead of reading its tags once more.
            step = at("write_staged_copy")
            if artwork is None:
                stage_id3_copy(backup, staged, manifest.managed_values, source_snapshot=snapshot)
            else:
                stage_id3_copy(
                    backup,
                    staged,
                    manifest.managed_values,
                    artwork=artwork,
                    source_snapshot=snapshot,
                )
            step = at("verify_staged_copy")
            _fsync_file(staged)
            after = replace(_identity(staged), path=target)
            step = at("record_prepared")
            payload = _payload(
                manifest=manifest,
                authorization=authorization,
                source=source,
                target=target,
                backup=backup,
                staged=staged,
                before=before,
                after=after,
            )
            if playlist_swaps:
                payload["after"] = {
                    **_identity_payload(after),
                    PLAYLIST_SWAP_EVIDENCE: playlist_swaps_document(playlist_swaps, operation_id),
                }
            self._record(
                operation_id,
                "file_apply",
                "PREPARED",
                _with_tag_before_state(payload, before_state),
            )

            if _identity_from_open_handle(source, source_descriptor) != before:
                self._record(operation_id, "file_apply", "ABORTED", payload)
                terminal = True
                # 0.8.65 (ASF3, L1): its own staged copy does not stay beside the song.
                set_aside_refused_stage(staged, after, manifest, operation_id)
                raise MetadataMutationError(
                    "The source changed after staging; promotion was refused.",
                    kind=SOURCE_CHANGED,
                )
            if moved and target.exists():
                self._record(operation_id, "file_apply", "ABORTED", payload)
                terminal = True
                set_aside_refused_stage(staged, after, manifest, operation_id)
                raise MetadataMutationError(
                    "The standardized destination appeared before promotion.",
                    kind=DESTINATION_EXISTS,
                )
            self._record(operation_id, "file_apply", "PROMOTION_INTENT", payload)
            promotion_intended = True
            step = at("promote_staged_copy")
            require_companion_safe_path()
            if moved:
                _promote_without_replace(staged, target)
            else:
                os.close(source_descriptor)
                source_descriptor = -1
                _replace_current_path_with_retry(
                    staged=staged,
                    target=target,
                    expected_source=before,
                    expected_staged=after,
                )
            promoted = True
            step = at("verify_promoted_copy")
            # 0.7.38: a scanner that opened the new file without write sharing makes the flush
            # (which reopens it for writing) fail for a moment; both steps retry briefly.
            _retry_access_denied(lambda: _fsync_file(target))
            # Publishing can preserve every byte while an SMB server normalizes the
            # destination mtime. The cryptographic content identity is the safety
            # boundary here; the manifest already binds the exact target pathname.
            if not _same_content(_retry_access_denied(lambda: _identity(target)), after):
                raise MetadataMutationError(
                    "The promoted destination failed exact verification.", kind=VERIFICATION
                )
            if moved:
                self._record(operation_id, "file_apply", "TARGET_PROMOTED", payload)
                if _identity_from_open_handle(source, source_descriptor) != before:
                    raise MetadataMutationError(
                        "The source changed before authorized removal; recovery is required.",
                        kind=SOURCE_CHANGED,
                    )
                self._record(operation_id, "file_apply", "SOURCE_REMOVAL_INTENT", payload)
                _assert_no_reparse_components(source)
                step = at("remove_source")
                require_companion_safe_path()
                if manifest.companions:
                    step = at("move_companions")
                    require_departed_owners()
                    move_apply_companions(
                        manifest,
                        reverse=False,
                        operation_id=operation_id,
                        completed=companions_moved,
                    )
                    require_departed_owners()
                    step = at("remove_source")
                if playlist_swaps:
                    step = at("update_playlist_files")
                    require_playlist_roots(
                        manifest.playlist_edits, self._event_store.session_factory
                    )
                    require_departed_owners()
                    playlists_started = True
                    for swap in playlist_swaps:
                        publish_playlist_swap(swap, operation_id)
                    step = at("remove_source")
                if _identity_from_open_handle(source, source_descriptor) != before:
                    raise MetadataMutationError(
                        "The source changed after removal intent; recovery is required.",
                        kind=SOURCE_CHANGED,
                    )
                approved_stat = (
                    os.fstat(source_descriptor)
                    if manifest.has_companion_scope or playlist_swaps
                    else None
                )
                os.close(source_descriptor)
                source_descriptor = -1
                if approved_stat is None:
                    source.unlink()
                else:
                    from beatneat.application.filename_rename import _remove_verified_source

                    _remove_verified_source(
                        source,
                        PathIdentity(
                            source, before.size_bytes, before.modified_time_ns, before.sha256_hex
                        ),
                        approved_stat,
                        operation_id=operation_id,
                    )
                    source_removed = True
                    require_companion_layout(manifest, at_target=True)
                source_removed = True
                # 0.8.65: a delete the storage is still settling is not a failure. A NAS keeps
                # the old name listed while another program has the file open; the look is
                # repeated for about five seconds, and a name that stays listed but can no
                # longer be opened is recorded as removed, with a note.
                removal = settle_removal(source)
                if removal == "present":
                    raise MetadataMutationError("The authorized source removal did not complete.")
                if removal == "delete_pending":
                    payload[SOURCE_REMOVAL_KEY] = DELETE_PENDING
                for swap in playlist_swaps:
                    require_playlist_publication(swap)
            step = at("record_completion")
            committed_at = datetime.now(UTC)
            payload["filesystem_committed_at"] = committed_at.isoformat()
            self._record(
                operation_id,
                "file_apply",
                "FILESYSTEM_COMMITTED",
                payload,
                occurred_at=committed_at,
            )
            terminal = True
            if not moved and apply_path_hold(source, target) is None:
                # A standardized name that differs only in letter case (0.7.11). It runs after
                # the durable commit and never changes the event payload (0.7.13): a failure only
                # leaves the committed file under its previous letter case.
                with contextlib.suppress(OSError):
                    _apply_case_only_rename(target)
            return MetadataMutationReceipt(
                operation_id=operation_id,
                manifest=manifest,
                authorization=authorization,
                source_path=source,
                target_path=target,
                backup_path=backup,
                before=before,
                after=after,
                committed_at=committed_at,
            )
        except Exception as exc:
            # 0.7.60: what failed, where, and which of the write's paths the system refused.
            failure = failure_detail(
                exc,
                paths={
                    "source": source,
                    "target": target,
                    "staged_copy": staged,
                    "backup": backup,
                    "backup_folder": backup.parent,
                    "target_folder": target.parent,
                },
                step=step,
            )
            if intent_recorded and not terminal:
                try:
                    self._record(
                        operation_id,
                        "file_apply",
                        "RECOVERY_INTENT",
                        {**payload, FAILURE_KEY: failure},
                    )
                except ValueError as intent_exc:
                    intent_error = MetadataMutationError(
                        "Apply failed before durable compensation intent; "
                        "recovery artifacts were preserved."
                    )
                    intent_error.detail = failure
                    raise intent_error from intent_exc
                if (
                    isinstance(exc, OSError)
                    and promotion_intended
                    and not moved
                    and after is not None
                ):
                    # 0.7.38: when a filesystem step fails once the promotion may have run, an
                    # in-place file that already holds exactly the approved bytes, with the exact
                    # original in the backup, is committed (rolled forward), not rolled back:
                    # replacing it again fails for the same reason the step did, which once left
                    # an Apply RECOVERY_REQUIRED. A failed byte
                    # verification is never rolled forward.
                    rolled_forward = self._roll_forward_in_place(
                        operation_id=operation_id,
                        manifest=manifest,
                        authorization=authorization,
                        source=source,
                        target=target,
                        backup=backup,
                        before=before,
                        after=after,
                    )
                    if rolled_forward is not None:
                        return rolled_forward
                # 0.7.60: the operation's own staged copy goes, and one that cannot be removed
                # never hides the failure. Example: removing a staged name the NAS had refused
                # raised a second OSError here, which skipped the rollback and its record and
                # left the Apply at RECOVERY_INTENT with only "OSError" to explain it.
                if not _remove_operation_stage(staged):
                    failure["staged_copy_left"] = str(staged)
                outcome_payload: dict[str, object] = {
                    **_payload(
                        manifest=manifest,
                        authorization=authorization,
                        source=source,
                        target=target,
                        backup=backup,
                        staged=staged,
                        before=before,
                        after=after or replace(before, path=target),
                    ),
                    FAILURE_KEY: failure,
                }
                if manifest.playlist_edits:
                    # Preserve the journal's exact prepared after evidence, if present.
                    outcome_payload = {**payload, FAILURE_KEY: failure}
                companions_restored = compensate_companion_moves(
                    companions_moved, operation_id=operation_id, failure=exc
                )
                playlists_restored = not playlists_started or settle_review_playlist_swaps(
                    playlist_swaps, operation_id, commit=False
                )
                rollback_notes: list[str] = []
                if (
                    companions_restored
                    and playlists_restored
                    and _rollback_apply(
                        source=source,
                        target=target,
                        backup=backup,
                        before=before,
                        after=after,
                        moved=moved,
                        promoted=promoted,
                        source_removed=source_removed,
                        companion_operation_id=(
                            operation_id if manifest.has_companion_scope or playlist_swaps else None
                        ),
                        notes=rollback_notes,
                    )
                ):
                    try:
                        self._record(
                            operation_id, "file_apply", "RECOVERED_NOT_PROMOTED", outcome_payload
                        )
                        discard_prepared_playlist_swaps(playlist_swaps, operation_id)
                    except ValueError:
                        self._record(
                            operation_id, "file_apply", "RECOVERY_REQUIRED", outcome_payload
                        )
                else:
                    if rollback_notes:
                        # 0.8.65 review: why the rollback left things as they are.
                        failure["reason"] = rollback_notes[0]
                    self._record(operation_id, "file_apply", "RECOVERY_REQUIRED", outcome_payload)
            error = _apply_error(exc, failure)
            if error is exc:
                raise
            raise error from exc
        finally:
            if source_descriptor >= 0:
                os.close(source_descriptor)
            if terminal:
                discard_prepared_playlist_swaps(playlist_swaps, operation_id)

    def _require_single_undo(self, receipt: MetadataMutationReceipt) -> None:
        if receipt.manifest.playlist_bulk_undo:
            raise MetadataMutationError("Use the whole Bulk Apply Undo for its shared playlists.")
        self._guard_rename_paths(receipt.manifest)
        values = receipt.manifest.managed_values
        if values.lyrics is not None or values.tag_patch is not None:
            from sqlalchemy import select

            from beatneat.db.review_execution_repository import grouped_metadata_decision

            with self._event_store.session_factory() as session:
                grouped_write = session.scalar(
                    select(grouped_metadata_decision(receipt.manifest.decision_id))
                )
            if grouped_write:
                kind = "lyrics" if values.lyrics is not None else "tag edit"
                raise MetadataMutationError(f"Use the whole {kind} batch's Undo for this track.")

    def require_before_cover_undo(
        self,
        receipt: MetadataMutationReceipt,
        cover: ArtworkMutationReceipt | None,
        *,
        grouped: bool,
    ) -> None:
        """Prove the chain before removing any saved cover. Undo rechecks the restored file."""
        from beatneat.application.companion_creation import CompanionCreationService
        from beatneat.application.playlist_file_updates import require_playlist_roots

        if not grouped:
            self._require_single_undo(receipt)
        if any(
            head.event_type not in {"ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"}
            for head in self._event_store.undo_heads(receipt.operation_id)
        ):
            raise MetadataMutationError(
                f'Nothing was undone. "{receipt.target_path.name}" already has an Undo.'
            )
        if cover is None:
            _require_undo_target(receipt)
        elif (
            cover.source_path != receipt.target_path
            or cover.before.size_bytes != receipt.after.size_bytes
            or cover.before.sha256 != receipt.after.sha256_hex
        ):
            raise MetadataMutationError(
                f'Nothing was undone. The cover backup for "{receipt.target_path.name}" '
                "does not match the file after Apply."
            )
        _require_undo_backup(receipt)
        self._require_restore_paths(receipt, {})
        if receipt.manifest.managed_values.lyrics is not None:
            CompanionCreationService(self._event_store.session_factory).require_parent_undo_layout(
                receipt.operation_id
            )
        require_playlist_roots(
            receipt.manifest.playlist_edits,
            self._event_store.session_factory,
            require_resolved_removals=True,
        )

    def undo(
        self,
        receipt: MetadataMutationReceipt,
        *,
        operation_id: str | None = None,
        grouped: bool = False,
    ) -> MetadataUndoReceipt:
        if not grouped:
            self._require_single_undo(receipt)
        values = receipt.manifest.managed_values
        if values.lyrics is None and values.tag_patch is None:
            return self._undo(receipt, operation_id=operation_id)

        operation_id = operation_id or uuid4().hex
        _validate_requested_operation_id(operation_id)
        receipt = self._durable_undo_receipt(receipt)
        if values.lyrics is None:
            return self._undo(receipt, operation_id=operation_id)

        from beatneat.application.companion_creation import CompanionCreationService
        from beatneat.application.companion_files import CompanionFileError

        companions = CompanionCreationService(self._event_store.session_factory)
        try:
            prepared = companions.prepare_parent_undo(receipt.operation_id, operation_id)
        except CompanionFileError as exc:
            raise MetadataMutationError(str(exc)) from exc
        try:
            undone = self._undo(receipt, operation_id=operation_id)
        except Exception:
            companions.finish_parent_undo(prepared)
            raise
        companions.finish_parent_undo(prepared)
        return undone

    def _durable_undo_receipt(self, receipt: MetadataMutationReceipt) -> MetadataMutationReceipt:
        parent_events = self._event_store.load_transaction(receipt.operation_id)
        if (
            not parent_events
            or parent_events[-1].transaction_kind != "file_apply"
            or parent_events[-1].event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}
        ):
            raise MetadataMutationError("Undo requires a durable committed Apply parent.")
        durable_receipt = receipt_from_event(parent_events[-1])
        if _receipt_identity(durable_receipt) != _receipt_identity(receipt):
            raise MetadataMutationError(
                "Undo receipt does not match the durable committed Apply evidence."
            )
        return durable_receipt

    @staticmethod
    def require_undo_layout(receipt: MetadataMutationReceipt) -> None:
        """Check the current files, destinations and backups without recording intent."""
        MetadataMutationExecutor.check_undo_preview(receipt, {})

    @staticmethod
    def check_undo_preview(
        receipt: MetadataMutationReceipt,
        restored: Mapping[Path, tuple[int, str] | None],
    ) -> None:
        """Compare a row's older songs to the bytes its newer offered Undos will restore.

        A missing key means read the actual file. None means a newer Undo vacates
        this path. The transaction itself always calls require_undo_layout and
        checks the actual files, including all playlist files, again.
        """
        target = receipt.target_path
        # A preceding transaction-layer Undo (for example artwork followed by
        # metadata) and some SMB servers can normalize the timestamp or file
        # identity while restoring the exact committed bytes.  Content is the
        # durable safety boundary here; path/reparse checks are still enforced
        # by ``_identity`` and every later copy is hash-verified.
        if target in restored:
            matches = restored[target] == (receipt.after.size_bytes, receipt.after.sha256_hex)
        else:
            matches = target.is_file() and _same_content(_identity(target), receipt.after)
        if not matches:
            raise ChangedUndoTarget("The song was changed after Review wrote it.")
        backup = platform_paths.managed_path(receipt.backup_path)
        if not backup.is_file() or not _same_content(_identity(backup), receipt.before):
            raise MetadataMutationError("The backup of this song has changed.")
        MetadataMutationExecutor._require_restore_paths(receipt, restored)

    @staticmethod
    def _require_restore_paths(
        receipt: MetadataMutationReceipt,
        restored: Mapping[Path, tuple[int, str] | None],
    ) -> None:
        from beatneat.application.apply_companions import (
            require_companion_layout,
            require_planned_companions,
        )
        from beatneat.application.companion_files import CompanionFileError
        from beatneat.application.playlist_file_transactions import (
            playlist_backup,
            require_playlist_backup,
            require_written_playlist,
        )

        source, target = receipt.source_path, receipt.target_path
        if source != target and (
            restored[source] is not None if source in restored else source.exists()
        ):
            raise MetadataMutationError(
                "Undo refused because the original source path is occupied."
            )
        companions = receipt.manifest.companions
        if target in restored or any(move.target_path in restored for move in companions):
            require_planned_companions(receipt.manifest, restored)
        else:
            require_companion_layout(
                receipt.manifest, at_target=True, allow_restored_predecessors=True
            )
        backups = platform_paths.managed_path(receipt.backup_path).parent
        try:
            for edit in receipt.manifest.playlist_edits:
                if edit.path not in restored:
                    require_written_playlist(edit)
                elif restored[edit.path] != (edit.updated_size, edit.updated_sha256):
                    raise CompanionFileError("An updated playlist has changed.")
                require_playlist_backup(edit, playlist_backup(backups, edit))
        except CompanionFileError as exc:
            raise MetadataMutationError(str(exc)) from exc

    def _undo(
        self,
        receipt: MetadataMutationReceipt,
        *,
        operation_id: str | None = None,
    ) -> MetadataUndoReceipt:
        receipt = self._durable_undo_receipt(receipt)
        from beatneat.application.apply_companions import (
            compensate_companion_moves,
            move_apply_companions,
            require_companion_layout,
        )
        from beatneat.application.filename_rename import CompletedMove
        from beatneat.application.playlist_file_transactions import (
            PLAYLIST_SWAP_EVIDENCE,
            PlaylistSwap,
            discard_prepared_playlist_swaps,
            playlist_swaps_document,
            prepare_review_playlist_swaps,
            publish_playlist_swap,
            require_playlist_publication,
            settle_review_playlist_swaps,
        )
        from beatneat.application.playlist_file_updates import require_playlist_roots

        require_playlist_roots(
            receipt.manifest.playlist_edits,
            self._event_store.session_factory,
            require_resolved_removals=True,
        )
        self.require_undo_layout(receipt)
        source = receipt.source_path
        target = receipt.target_path
        moved = source != target
        operation_id = operation_id or uuid4().hex
        _validate_requested_operation_id(operation_id)
        suffix = source.suffix
        # 0.7.60: bounded (``mutation_plan.undo_staging_path``): the original name plus 44
        # characters could exceed a file system's name limit.
        staged = undo_staging_path(source, operation_id, suffix)
        # The database derives both names from the immutable Apply. Only the
        # filesystem uses the active location, including for the new safety copy.
        recorded_safety = _select_undo_safety(receipt, operation_id, suffix)
        safety = platform_paths.managed_path(recorded_safety)
        backup = platform_paths.managed_path(receipt.backup_path)
        if safety.parent != backup.parent:
            raise MetadataMutationError("Undo cannot verify the location of its safety copy.")
        intent_payload = _intent_payload(
            manifest=receipt.manifest,
            authorization=receipt.authorization,
            source=source,
            target=target,
            backup=receipt.backup_path,
            staged=staged,
            before=receipt.after,
        )
        intent_payload["undo_safety"] = str(recorded_safety)
        if receipt.manifest.playlist_edits:
            parent = self._event_store.load_transaction(receipt.operation_id)[-1]
            # The database binds Undo's starting evidence to Apply's complete after checkpoint.
            intent_payload["before"] = parent.payload["after"]
        with navidrome_moves.move_intent(
            self._event_store.session_factory,
            (source,) if moved else (),
            error=MetadataMutationError,
        ):
            self._record(
                operation_id,
                "file_undo",
                "INTENT_RECORDED",
                intent_payload,
                parent_operation_id=receipt.operation_id,
            )
        payload: dict[str, object] = intent_payload
        terminal = False
        companions_moved: list[CompletedMove] = []
        playlist_swaps: tuple[PlaylistSwap, ...] = ()
        playlists_started = False
        # 0.8.65: the step that is running, for the failure detail the journal records.
        step = "create_safety_copy"
        staged_copy: os.stat_result | None = None
        # 0.8.65 (ASF3, M1): set when Undo refuses because the file changed after its check.
        refused = False
        try:
            source.parent.mkdir(parents=True, exist_ok=True)
            # The file's id, size and time around the safety copy: unchanged, the copy's hash
            # proves what the file holds without reading it again before the replace.
            checked = _optional_stat_key(target)
            try:
                _durable_copy(target, safety)
            except FileExistsError as exc:
                if not _matches_copy(safety, receipt.after):
                    raise _occupied_copy(safety) from exc
                # A pre-existing copy says nothing about the current target.
                checked = None
                if not _matches_copy(target, receipt.after):
                    raise MetadataMutationError(
                        "Undo refused because the committed target has changed."
                    ) from exc
            if not _same_content(_identity(safety), receipt.after):
                raise MetadataMutationError("Undo safety copy failed exact verification.")
            if checked is not None and _optional_stat_key(target) != checked:
                checked = None
            step = "stage_original_copy"
            try:
                staged_copy = _durable_copy(backup, staged)
            except FileExistsError as exc:
                raise _occupied_copy(staged) from exc
            if receipt.manifest.playlist_edits:
                step = "prepare_playlist_updates"
                playlist_swaps = prepare_review_playlist_swaps(
                    receipt.manifest, operation_id, undo=True
                )
            step = "record_prepared"
            payload = _payload(
                manifest=receipt.manifest,
                authorization=receipt.authorization,
                source=source,
                target=target,
                backup=receipt.backup_path,
                staged=staged,
                before=receipt.after,
                after=receipt.before,
            )
            payload["undo_safety"] = str(recorded_safety)
            if playlist_swaps:
                payload["before"] = intent_payload["before"]
                payload["after"] = {
                    **_identity_payload(receipt.before),
                    PLAYLIST_SWAP_EVIDENCE: playlist_swaps_document(playlist_swaps, operation_id),
                }
            self._record(
                operation_id,
                "file_undo",
                "PREPARED",
                payload,
                parent_operation_id=receipt.operation_id,
            )
            if not moved:
                # 0.8.65 (ASF3, M1): as Apply looks at its file before its promotion, Undo in
                # place looks again before it replaces anything. Another program may have saved
                # the file since the safety copy (one whole-file copy and two journal entries
                # ago on a share); its save is kept, never replaced.
                step = "check_file_unchanged"
                holds, checked = _holds_checked(source, checked, receipt.after)
                if not holds:
                    self._record(
                        operation_id,
                        "file_undo",
                        "ABORTED",
                        payload,
                        parent_operation_id=receipt.operation_id,
                    )
                    refused = terminal = True
                    discard_prepared_playlist_swaps(playlist_swaps, operation_id)
                    if staged_copy is not None and not _discard_own_copy(
                        staged, staged_copy, receipt.before
                    ):
                        diagnostic_event("undo_refused_stage_left", staged=str(staged))
                    raise MetadataMutationError(
                        f"Undo was refused: {source.name} changed after Undo started (another "
                        "program saved it), so it was left as it is.",
                        kind=SOURCE_CHANGED,
                        reason="the file changed after Undo started",
                    )
            self._record(
                operation_id,
                "file_undo",
                "PROMOTION_INTENT",
                payload,
                parent_operation_id=receipt.operation_id,
            )
            step = "restore_original"
            if (
                staged_copy is not None and not os.path.samestat(staged.lstat(), staged_copy)
            ) or not _matches_copy(staged, receipt.before):
                raise MetadataMutationError(f'Undo stopped because the copy at "{staged}" changed.')
            if moved:
                _promote_without_replace(staged, source)
            else:
                _replace_restored_path_with_retry(
                    staged=staged,
                    target=source,
                    expected_current=receipt.after,
                    expected_staged=receipt.before,
                    checked=checked,
                )
            # 0.8.65: as Apply's promotion (0.7.38), the flush and the read-back retry a
            # brief sharing violation: a scanner opens the restored file at once.
            step = "verify_restored_original"
            _retry_access_denied(lambda: _fsync_file(source))
            if not _same_content(_retry_access_denied(lambda: _identity(source)), receipt.before):
                raise MetadataMutationError("Undo restoration failed exact verification.")
            if moved:
                self._record(
                    operation_id,
                    "file_undo",
                    "TARGET_PROMOTED",
                    payload,
                    parent_operation_id=receipt.operation_id,
                )
                if not _same_content(_identity(target), receipt.after):
                    raise MetadataMutationError(
                        "Undo refused to remove a changed committed target."
                    )
                self._record(
                    operation_id,
                    "file_undo",
                    "SOURCE_REMOVAL_INTENT",
                    payload,
                    parent_operation_id=receipt.operation_id,
                )
                step = "remove_written_copy"
                if playlist_swaps:
                    require_playlist_roots(
                        receipt.manifest.playlist_edits, self._event_store.session_factory
                    )
                    playlists_started = True
                    for swap in playlist_swaps:
                        publish_playlist_swap(swap, operation_id)
                if receipt.manifest.companions:
                    move_apply_companions(
                        receipt.manifest,
                        reverse=True,
                        operation_id=operation_id,
                        completed=companions_moved,
                    )
                _retire_after_restore(receipt, operation_id=operation_id)
                if receipt.manifest.companions:
                    require_companion_layout(
                        receipt.manifest, at_target=False, allow_restored_predecessors=True
                    )
                for swap in playlist_swaps:
                    require_playlist_publication(swap)
            step = "record_completion"
            self._record(
                operation_id,
                "file_undo",
                "FILESYSTEM_COMMITTED",
                payload,
                parent_operation_id=receipt.operation_id,
            )
            terminal = True
            discard_prepared_playlist_swaps(playlist_swaps, operation_id)
            return MetadataUndoReceipt(
                operation_id=operation_id,
                parent_receipt=receipt,
                filesystem_committed_at=datetime.now(UTC),
            )
        except Exception as exc:
            if refused:
                # 0.8.65 (ASF3, M1): refused and closed (ABORTED); nothing to roll back.
                raise
            # 0.8.65: what failed, where, and which of the Undo's paths the system refused,
            # as an Apply records it (0.7.60). Example (production, 2026-12-06): a file's
            # put-back stopped half a second in and its journal kept no reason at all.
            failure = failure_detail(
                exc,
                paths={
                    "source": source,
                    "target": target,
                    "staged_copy": staged,
                    "backup": receipt.backup_path,
                    "undo_safety": recorded_safety,
                },
                step=step,
            )
            try:
                self._record(
                    operation_id,
                    "file_undo",
                    "RECOVERY_INTENT",
                    {**payload, FAILURE_KEY: failure},
                    parent_operation_id=receipt.operation_id,
                )
            except ValueError as intent_exc:
                intent_error = MetadataMutationError(
                    "Undo failed before durable compensation intent; "
                    "recovery artifacts were preserved."
                )
                intent_error.detail = failure
                raise intent_error from intent_exc
            # 0.7.27: the operation-owned staged copy goes, as Apply's and artwork Undo's do. A
            # failed Undo left ".<name>.<operation>.undo-stage.mp3" beside the restored file
            # (RECOVERED_NOT_PROMOTED): a hidden copy of the
            # backup that Plex never shows and a Library scan inventories as a track. A copy that
            # still cannot be removed is named in the error. The outcome stays the file's: a
            # RECOVERY_REQUIRED Undo would block every later Undo of the Apply for a harmless copy.
            stage_left = staged_copy is not None and not _discard_own_copy(
                staged, staged_copy, receipt.before
            )
            if stage_left:
                failure["staged_copy_left"] = str(staged)
            outcome_payload: dict[str, object] = {**payload, FAILURE_KEY: failure}
            companions_restored = compensate_companion_moves(
                companions_moved, operation_id=operation_id, failure=exc
            )
            playlists_restored = not playlists_started or settle_review_playlist_swaps(
                playlist_swaps, operation_id, commit=False
            )
            rollback_notes: list[str] = []
            if (
                companions_restored
                and playlists_restored
                and _rollback_undo(
                    source=source,
                    target=target,
                    safety=safety,
                    before=receipt.after,
                    after=receipt.before,
                    moved=moved,
                    companion_operation_id=(
                        operation_id if receipt.manifest.companions or playlist_swaps else None
                    ),
                    notes=rollback_notes,
                )
            ):
                try:
                    self._record(
                        operation_id,
                        "file_undo",
                        "RECOVERED_NOT_PROMOTED",
                        outcome_payload,
                        parent_operation_id=receipt.operation_id,
                    )
                    terminal = True
                    discard_prepared_playlist_swaps(playlist_swaps, operation_id)
                except (OSError, ValueError):
                    terminal = False
            if not terminal:
                if rollback_notes:
                    failure["reason"] = rollback_notes[0]
                self._record(
                    operation_id,
                    "file_undo",
                    "RECOVERY_REQUIRED",
                    outcome_payload,
                    parent_operation_id=receipt.operation_id,
                )
            # 0.8.65: the error carries the same detail and the plain reason, so a batch that
            # was putting this file back can say why it could not.
            reason = failure.get("reason")
            plain_reason = reason if isinstance(reason, str) and reason else None
            if stage_left:
                stage_error = MetadataMutationError(
                    f"Managed metadata/path Undo failed ({exc}), and its staged copy "
                    f'"{staged}" could not be removed. '
                    + _left_copy_advice(staged, staged_copy, receipt.before),
                    reason=plain_reason,
                )
                stage_error.detail = failure
                raise stage_error from exc
            if isinstance(exc, MetadataMutationError):
                if exc.detail is None:
                    exc.detail = failure
                raise
            undo_error = MetadataMutationError(
                _undo_failure_message(exc, source, failure), reason=plain_reason
            )
            undo_error.detail = failure
            raise undo_error from exc

    def _roll_forward_in_place(
        self,
        *,
        operation_id: str,
        manifest: MutationManifest,
        authorization: MutationAuthorization,
        source: Path,
        target: Path,
        backup: Path,
        before: SourceIdentity,
        after: SourceIdentity,
    ) -> MetadataMutationReceipt | None:
        """Commit a failed in-place Apply whose file already holds exactly its bytes (0.7.38).

        Returns ``None`` when the bytes do not prove the write (the caller then compensates as
        before). A failure to record the commit is raised: the head stays ``RECOVERY_INTENT``,
        which startup recovery classifies as committed from the same bytes, and rolling the
        verified write back would replace it once more.
        """

        from beatneat.application.file_recovery import roll_forward_file_apply

        try:
            rolled = roll_forward_file_apply(self._event_store, operation_id)
        except Exception as exc:
            raise MetadataMutationError(
                "The approved bytes are in place, but BeatNeat could not record the "
                "committed Apply. Restart BeatNeat to finish transaction recovery."
            ) from exc
        if rolled is None:
            return None
        with contextlib.suppress(OSError):
            _apply_case_only_rename(target)
        return MetadataMutationReceipt(
            operation_id=operation_id,
            manifest=manifest,
            authorization=authorization,
            source_path=source,
            target_path=target,
            backup_path=backup,
            before=before,
            after=after,
            committed_at=rolled.committed_at,
        )

    def latest_undoable_receipt(
        self, *, include_linked_moves: bool = False
    ) -> MetadataMutationReceipt | None:
        event = self._event_store.latest_undoable_apply()
        if event is None:
            return None
        try:
            return receipt_from_event(event)
        except MetadataMutationError as exc:
            if include_linked_moves and exc.kind == "undo_target_unavailable":
                from beatneat.application.rename_after_apply import can_restore_moved_apply

                receipt = receipt_from_event(event, verify_current_files=False)
                if can_restore_moved_apply(
                    self._event_store.session_factory, event.operation_id, [receipt]
                ):
                    return receipt
            if exc.kind in {"undo_target_unavailable", "undo_backup_unavailable"}:
                return None
            raise

    def _tag_before_state(
        self, source: Path, suffix: str, *, early_fields: frozenset[str] = frozenset()
    ) -> tuple[TagSnapshot | None, dict[str, object] | None]:
        """The source's tags for the PREPARED event (0.7.54), when the setting allows it.

        ``journal_tag_before_state`` (default on) is read from the saved settings; a failure to
        read them, or the tags, records nothing (the staged write still runs its own checks).
        Returns the snapshot too (0.7.57), which the staged write's preservation check reuses.
        """

        if not journal_tag_before_state_enabled(self._event_store):
            return None, None
        from beatneat.audio import tag_preservation

        try:
            snapshot = tag_preservation.capture(source, suffix)
        except Exception:
            return None, None
        try:
            return snapshot, tag_preservation.before_state_document(
                snapshot, early_fields=early_fields
            )
        except Exception:
            return snapshot, None

    def _record(
        self,
        operation_id: str,
        kind: str,
        event_type: FileEventType,
        payload: dict[str, object],
        *,
        parent_operation_id: str | None = None,
        occurred_at: datetime | None = None,
    ) -> FileTransactionEvent:
        return self._event_store.append(
            operation_id=operation_id,
            transaction_kind=kind,  # type: ignore[arg-type]
            event_type=event_type,
            payload=payload,
            parent_operation_id=parent_operation_id,
            occurred_at=occurred_at,
        )


def journal_tag_before_state_enabled(event_store: FileTransactionEventStore) -> bool:
    """Whether Applies record the source's tags in their journal (setting, default on)."""

    try:
        return bool(event_store.load_settings().journal_tag_before_state)
    except Exception:
        return True


# The PREPARED payload (manifest, identities and the before-state) stays well inside the
# journal's 65,536-character bound.
_MAXIMUM_PREPARED_PAYLOAD_CHARACTERS = 60_000


def _with_tag_before_state(
    payload: dict[str, object], state: dict[str, object] | None
) -> dict[str, object]:
    """``payload`` with the journal's before-state, trimmed to the payload bound (0.7.54)."""

    if state is None:
        return payload
    items = list(cast(list[object], state.get("items", [])))
    omitted = int(cast(int, state.get("omitted", 0)))
    while True:
        candidate_state = {**state, "items": items, "omitted": omitted}
        candidate = {**payload, TAG_BEFORE_STATE_KEY: candidate_state}
        size = len(json.dumps(candidate, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
        if size <= _MAXIMUM_PREPARED_PAYLOAD_CHARACTERS:
            return candidate
        if not items:
            return payload
        cut = max(1, len(items) // 4)
        items = items[:-cut]
        omitted += cut


def _undo_failure_message(exc: BaseException, path: Path, failure: dict[str, object]) -> str:
    """An Undo that failed safely, with why in words a person understands (0.8.65, ASF3 L3).

    Example: "Undo failed safely: A Song.mp3 could not be written, because another program
    has it open or it is read-only. Close that program or make the file writable, then try
    Undo again." Before, a held file gave the raw "[Errno 13] Permission denied" and a
    read-only one no reason at all.
    """

    if isinstance(exc, PermissionError):
        return (
            f"Undo failed safely: {path.name} could not be written, because another program "
            "has it open or it is read-only. Close that program or make the file writable, "
            "then try Undo again."
        )
    if isinstance(exc, OSError):
        explained = describe_failure(failure) or "The file system refused a step."
        return (
            f"Undo failed safely. {explained} Check that the library and recovery folders are "
            "reachable and writable, then try Undo again."
        )
    return "Undo failed safely."


def _apply_error(exc: BaseException, failure: dict[str, object]) -> MetadataMutationError:
    """The error an Apply raises for ``exc``, carrying ``failure`` as its ``detail`` (0.7.60)."""

    if isinstance(exc, MetadataMutationError):
        if exc.detail is None:
            exc.detail = failure
        return exc
    explained = describe_failure(failure)
    if isinstance(exc, ID3WriteError):
        message = f"Managed ID3 staging failed safely: {exc}"
        if explained is not None and explained not in message:
            message += f" {explained}"
    elif isinstance(exc, PermissionError):
        message = (
            "Apply could not access the source, backup, staging, or destination file. "
            "Close any program using the MP3 and verify that the library and recovery "
            "locations are writable."
        )
        if explained is not None:
            message += f" {explained}"
    elif isinstance(exc, OSError):
        message = "A filesystem operation failed safely before Apply could be completed. " + (
            explained
            or "Verify that the library and recovery locations are available, writable, "
            "and have sufficient free space."
        )
    else:
        message = "Managed metadata/path Apply failed safely."
    error = MetadataMutationError(message)
    error.detail = failure
    return error


def _require_paths_within_limits(
    manifest: MutationManifest, event_store: FileTransactionEventStore
) -> None:
    """Refuse, before any intent, a manifest a path of whose write would be invalid (0.7.60).

    The setting ``path_length_limit`` chooses the full-path limit (``auto``: this process's
    long-path support); a failure to read the settings checks the strictest automatic limit.
    """

    try:
        settings = event_store.load_settings()
    except Exception:
        settings = None
    violations = manifest_path_violations(manifest, max_path=settings_max_path(settings))
    if violations:
        raise PathLimitError(path_violation_message(violations), violations)


def _validate_requested_operation_id(value: str) -> None:
    if len(value) != 32 or any(character not in "0123456789abcdef" for character in value):
        raise MetadataMutationError("Requested operation identity is invalid.")


def _require_exact_artwork(
    manifest: MutationManifest,
    authorization: MutationAuthorization,
    artwork: EmbeddedArtwork | None,
) -> None:
    """Refuse before any durable intent unless the cover is exactly the one the manifest binds."""

    binding = manifest.artwork
    if binding is None and artwork is None:
        return
    if (
        binding is None
        or artwork is None
        or not binding.matches(artwork)
        or binding.provenance.context_id != authorization.review_candidate_id
        or manifest.source.path.suffix.casefold() != ".mp3"
    ):
        raise MetadataMutationError(
            "The cover does not exactly match the reviewed single-rewrite manifest; Apply was "
            "refused before any file changed."
        )


def receipt_from_event(
    event: FileTransactionEvent, *, verify_current_files: bool = True
) -> MetadataMutationReceipt:
    payload = event.payload
    manifest_document = payload.get("manifest_document")
    if not isinstance(manifest_document, str):
        raise MetadataMutationError("Committed file transaction has no valid manifest.")
    manifest = deserialize_mutation_manifest(manifest_document)
    before = _identity_document(payload.get("before"))
    after = _identity_document(payload.get("after"))
    receipt = MetadataMutationReceipt(
        operation_id=event.operation_id,
        manifest=manifest,
        authorization=_authorization_from_payload(manifest, payload),
        source_path=_path(payload.get("source")),
        target_path=_path(payload.get("target")),
        backup_path=_path(payload.get("backup")),
        before=before,
        after=after,
        committed_at=_filesystem_committed_at(payload, fallback=event.occurred_at),
    )
    if verify_current_files:
        # SMB servers and Windows filters may normalize timestamps after an
        # atomic publish. Exact bytes, not mtime metadata, are the transaction
        # and Undo safety boundary.
        _require_undo_target(receipt)
        _require_undo_backup(receipt)
    return receipt


def _require_undo_target(receipt: MetadataMutationReceipt) -> None:
    target_exists = receipt.target_path.is_file()
    if not target_exists or not _same_content(_identity(receipt.target_path), receipt.after):
        reason = "it changed since Apply" if target_exists else "the file is gone"
        raise MetadataMutationError(
            f'Nothing was undone for "{receipt.target_path}" because {reason}.',
            kind="undo_target_unavailable",
        )


def _require_undo_backup(receipt: MetadataMutationReceipt) -> None:
    backup = platform_paths.managed_path(receipt.backup_path)
    backup_exists = backup.is_file()
    if not backup_exists or not _same_content(_identity(backup), receipt.before):
        reason = "its backup changed since Apply" if backup_exists else "its backup is gone"
        raise MetadataMutationError(
            f'Nothing was undone for "{receipt.target_path}" because {reason}.',
            kind="undo_backup_unavailable",
        )


def _receipt_identity(receipt: MetadataMutationReceipt) -> tuple[object, ...]:
    return (
        receipt.operation_id,
        receipt.manifest,
        receipt.authorization,
        receipt.source_path,
        receipt.target_path,
        receipt.backup_path,
        receipt.before,
        receipt.after,
    )


def _filesystem_committed_at(payload: dict[str, object], *, fallback: datetime) -> datetime:
    value = payload.get("filesystem_committed_at")
    if value is None:
        return fallback
    if not isinstance(value, str):
        raise MetadataMutationError("Filesystem commit timestamp is invalid.")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise MetadataMutationError("Filesystem commit timestamp is invalid.") from exc
    if parsed.tzinfo is None:
        raise MetadataMutationError("Filesystem commit timestamp must be timezone-aware.")
    return parsed.astimezone(UTC)


def _apply_case_only_rename(target: Path) -> bool:
    """Give an in-place write its standardized name when only the letter case differs.

    Windows paths compare case-insensitively, so a case-only rename ("In Da Club" to "In da
    Club") is not a move, and replacing a file keeps the existing directory entry's name on
    NTFS and SMB. The verified file is renamed through a unique staging name (0.7.11); any
    failure restores the original name. Returns whether the name changed.
    """

    try:
        actual = next(
            (
                entry
                for entry in os.listdir(target.parent)
                if entry.casefold() == target.name.casefold()
            ),
            None,
        )
    except OSError:
        return False
    if actual is None or actual == target.name:
        return False
    current = target.parent / actual
    from beatneat.audio.wavpack_media import wavpack_path_change_refusal

    if wavpack_path_change_refusal(current, target) is not None:
        return False
    staging = target.parent / f".{uuid4().hex}.case-rename{target.suffix}"
    os.rename(current, staging)
    try:
        os.rename(staging, target)
    except Exception:
        os.rename(staging, current)
        raise
    return True


def _target_path(manifest: MutationManifest) -> Path:
    root = manifest.library_root
    target = manifest.target_path
    if not target.is_relative_to(root):
        raise MetadataMutationError("The standardized destination escaped the library root.")
    return target


def _intent_payload(
    *,
    manifest: MutationManifest,
    authorization: MutationAuthorization,
    source: Path,
    target: Path,
    backup: Path,
    staged: Path,
    before: SourceIdentity,
) -> dict[str, object]:
    return {
        "manifest_document": serialize_mutation_manifest(manifest),
        "review_candidate_id": authorization.review_candidate_id,
        "apply_authorized": authorization.apply_authorized,
        "source_removal_authorized": authorization.source_removal_authorized,
        "source": str(source),
        "target": str(target),
        "backup": str(backup),
        "staged": str(staged),
        "before": _identity_payload(before),
    }


def _payload(
    *,
    manifest: MutationManifest,
    authorization: MutationAuthorization,
    source: Path,
    target: Path,
    backup: Path,
    staged: Path,
    before: SourceIdentity,
    after: SourceIdentity,
) -> dict[str, object]:
    return {
        "manifest_document": serialize_mutation_manifest(manifest),
        "review_candidate_id": authorization.review_candidate_id,
        "apply_authorized": authorization.apply_authorized,
        "source_removal_authorized": authorization.source_removal_authorized,
        "source": str(source),
        "target": str(target),
        "backup": str(backup),
        "staged": str(staged),
        "before": _identity_payload(before),
        "after": _identity_payload(after),
        # 0.8.64 (bus 0120, 0121): the tag fields this write sets (an Undo: puts back), at
        # commit time, for the media servers that read the file again
        # (application/media_fields_set).
        FIELDS_SET_KEY: fields_document(fields_set_by(manifest.managed_values)),
    }


def _authorization_from_payload(
    manifest: MutationManifest, payload: dict[str, object]
) -> MutationAuthorization:
    apply_authorized = payload.get("apply_authorized")
    source_removal_authorized = payload.get("source_removal_authorized")
    candidate_id = payload.get("review_candidate_id")
    if (
        not isinstance(apply_authorized, bool)
        or not isinstance(source_removal_authorized, bool)
        or not isinstance(candidate_id, str)
    ):
        raise MetadataMutationError("Committed file transaction authorization is invalid.")
    try:
        return MutationAuthorization(
            manifest_id=manifest.manifest_id,
            apply_authorized=apply_authorized,
            source_removal_authorized=source_removal_authorized,
            review_candidate_id=candidate_id,
        )
    except ValueError as exc:
        raise MetadataMutationError("Committed file transaction authorization is invalid.") from exc


def _rollback_apply(
    *,
    source: Path,
    target: Path,
    backup: Path,
    before: SourceIdentity,
    after: SourceIdentity | None,
    moved: bool,
    promoted: bool,
    source_removed: bool,
    companion_operation_id: str | None = None,
    notes: list[str] | None = None,
) -> bool:
    # 0.8.65: every check here compares a file's path, size and SHA-256, never its
    # modification time. A NAS rounds a new file's time to the whole second, so the promoted
    # copy and the original put back from the backup never matched the recorded time, and a
    # rollback whose every byte was right closed "recovery required" (production, 2026-12-06).
    try:
        if not promoted or after is None:
            return _holds(source, before)
        if moved:
            if not _holds(target, after):
                return False
            if source_removed:
                if _another_file_at(source, before):
                    # 0.8.65 review: another file has the old name now (a program saved one
                    # there after the original was removed). It is never replaced: it is left as
                    # it is, the original stays in its backup, and the Apply needs recovery.
                    if notes is not None:
                        notes.append(OLD_NAME_TAKEN)
                    return False
                if not _restore_from_backup(
                    source=source,
                    backup=backup,
                    before=before,
                    no_replace=companion_operation_id is not None,
                    notes=notes,
                ):
                    return False
            elif not _holds(source, before):
                return False
            if companion_operation_id is None:
                target.unlink()
            else:
                _retire_restored_audio(target, after, operation_id=companion_operation_id)
            return _holds(source, before) and not target.exists()
        if not _holds(source, after):
            return False
        if not _restore_from_backup(source=source, backup=backup, before=before, notes=notes):
            return False
        return _holds(source, before)
    except (MetadataMutationError, OSError):
        return False


# Why a rollback left the old name as it is (0.8.65 review).
OLD_NAME_TAKEN: Final = (
    "another file has the old name now; it was left as it is, and the original is kept in its "
    "backup"
)


COPY_NAME_TAKEN: Final = (
    "another file has the name BeatNeat uses to put the original back; it was left as it is, "
    "and the original is kept in its backup"
)


def _another_file_at(source: Path, before: SourceIdentity) -> bool:
    """Whether a file other than the original is at ``source`` (a pending delete of the
    original is not one: it finishes by itself)."""

    from beatneat.application.removal_settling import name_state

    return name_state(source) == "present" and not _holds(source, before)


def _holds(path: Path, expected: SourceIdentity) -> bool:
    """Whether ``path`` is a regular file with exactly ``expected``'s path, size and SHA-256.

    0.8.65: the modification time is not part of the answer (see ``_rollback_apply``); the
    rest of Apply and Undo already compares bytes (``_same_content``).
    """

    return path.is_file() and _same_file(_identity(path), expected)


def _same_file(observed: SourceIdentity | None, expected: SourceIdentity) -> bool:
    return (
        observed is not None
        and observed.path == expected.path
        and _same_content(observed, expected)
    )


def _restore_from_backup(
    *,
    source: Path,
    backup: Path,
    before: SourceIdentity,
    no_replace: bool = False,
    notes: list[str] | None = None,
) -> bool:
    """Put the exact original back through the hidden rollback copy (0.7.38).

    The backup is verified first: restoring from a changed backup would replace the file with
    unknown bytes. When the final rename fails (for example Plex held the file open without
    delete sharing) the copy, which holds exactly the backup's bytes, is removed rather than
    left hidden beside the file. 0.8.67: a copy that an earlier put-back left is used when its
    bytes are the original's. Any other file at that name stays, and ``notes`` says so.
    """

    if not backup.is_file() or not _same_content(_identity(backup), before):
        return False
    from beatneat.application.file_recovery import rollback_copy_path

    restore = rollback_copy_path(source)
    published = None
    try:
        published = _copy_or_leftover(backup, restore, before)
        if published is None:
            if notes is not None:
                notes.append(COPY_NAME_TAKEN)
            return False
        if no_replace:
            from beatneat.application.filename_rename import _publish_without_replace

            _publish_without_replace(restore, source)
        else:
            _retry_access_denied(lambda: os.replace(restore, source))
    except (MetadataMutationError, OSError):
        if published is not None:
            _discard_own_copy(restore, published, before)
        return False
    return True


def _rollback_undo(
    *,
    source: Path,
    target: Path,
    safety: Path,
    before: SourceIdentity,
    after: SourceIdentity,
    moved: bool,
    companion_operation_id: str | None = None,
    notes: list[str] | None = None,
) -> bool:
    """Restore the exact pre-Undo state without overwriting ambiguous bytes."""

    # 0.8.65: path, size and SHA-256 only, never modification times (``_rollback_apply``).
    try:
        if not moved:
            current = _identity(source) if source.is_file() else None
            if _same_file(current, before):
                return True
            if (
                not _same_file(current, after)
                or not safety.is_file()
                or not _same_content(_identity(safety), before)
            ):
                return False
            restore = source.parent / bounded_marked_name(
                name=source.name, marker="undo-rollback", parent=source.parent
            )
            if _copy_or_leftover(safety, restore, before) is None:
                if notes is not None:
                    notes.append(COPY_NAME_TAKEN)
                return False
            _retry_access_denied(lambda: os.replace(restore, source))
            _retry_access_denied(lambda: _fsync_file(source))
            return _holds(source, before)

        source_identity = _identity(source) if source.is_file() else None
        target_identity = _identity(target) if target.is_file() else None
        if source_identity is None and _same_file(target_identity, before):
            return True
        if not _same_file(source_identity, after):
            return False
        if target_identity is None:
            if not safety.is_file() or not _same_content(_identity(safety), before):
                return False
            if companion_operation_id is None:
                _durable_copy(safety, target)
            else:
                from beatneat.application.filename_rename import _publish_without_replace

                stage = undo_staging_path(target, companion_operation_id, target.suffix)
                if _copy_or_leftover(safety, stage, before) is None:
                    if notes is not None:
                        notes.append(COPY_NAME_TAKEN)
                    return False
                _publish_without_replace(stage, target)
            _retry_access_denied(lambda: _fsync_file(target))
            target_identity = _identity(target)
        if not _same_file(target_identity, before):
            return False
        if companion_operation_id is None:
            source.unlink()
        else:
            _retire_restored_audio(source, after, operation_id=companion_operation_id)
        return not source.exists() and _holds(target, before)
    except (MetadataMutationError, OSError):
        return False


def _retire_after_restore(receipt: MetadataMutationReceipt, *, operation_id: str) -> None:
    """Hold the verified original while retiring only the exact applied file."""
    from beatneat.application.filesystem_safety import open_denying_changes

    source = receipt.source_path
    _assert_no_reparse_components(source)
    descriptor = open_denying_changes(source)
    try:
        if not _same_content(_identity_from_open_handle(source, descriptor), receipt.before):
            raise MetadataMutationError(f'Undo stopped because "{source.name}" changed.')
        _retire_restored_audio(receipt.target_path, receipt.after, operation_id=operation_id)
    finally:
        os.close(descriptor)


def _retire_restored_audio(path: Path, expected: SourceIdentity, *, operation_id: str) -> None:
    from beatneat.application.filename_rename import FilenameRenameError, _remove_verified_source

    approved_stat = path.lstat()
    current = capture_file_identity(path)
    if (current.size_bytes, current.sha256_hex) != (expected.size_bytes, expected.sha256_hex):
        raise MetadataMutationError("Recovery refused a changed audio file.")
    try:
        _remove_verified_source(path, current, approved_stat, operation_id=operation_id)
    except FilenameRenameError as exc:
        raise MetadataMutationError(str(exc)) from exc


def _remove_operation_stage(staged: Path) -> bool:
    """Remove one operation-owned staged copy; True when it is gone (0.7.27).

    The name carries the operation ID, so no other file can have it. A brief sharing violation
    (SMB, a scanner reading the new file) is retried, as the in-place promotion is.
    """

    for delay in (0.05, 0.10, 0.20, None):
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            if delay is not None:
                time.sleep(delay)
                continue
        try:
            return not staged.exists()
        except OSError:
            return False
    return False


def set_aside_refused_stage(
    staged: Path, after: SourceIdentity | None, manifest: MutationManifest, operation_id: str
) -> bool:
    """Move a refused Apply's own staged copy out of the song's folder (0.8.65, ASF3 L1).

    Only the copy at the manifest's exact staged name that holds exactly the written bytes
    (size and SHA-256) is moved, into ``<backup root>/interrupted-stage/<operation id>/`` with
    a receipt (``application/interrupted_stage``): never deleted outright. True when it is
    gone from beside the song; False leaves it (example: the share stopped answering), and the
    next start looks again (``file_recovery.set_aside_refused_stages``).
    """

    from beatneat.application.filesystem_safety import remove_verified_file_by_handle
    from beatneat.application.interrupted_stage import set_aside_interrupted_stage

    try:
        if after is None or staged != manifest.staging_path or not staged.is_file():
            return not staged.exists()
        if not _same_content(_identity(staged), after):
            return False
    except (OSError, MetadataMutationError):
        return False
    disposal = set_aside_interrupted_stage(
        staged=staged,
        backup_root=manifest.backup_path.parent.parent,
        operation_id=operation_id,
        manifest_id=manifest.manifest_id,
        source=manifest.source.path,
        reason="staged_copy_of_refused_apply",
        remove=remove_verified_file_by_handle,
    )
    if disposal is None:
        diagnostic_event("refused_apply_stage_left", staged=str(staged))
        return False
    return True


def _promote_without_replace(staged: Path, target: Path) -> None:
    """Atomically publish a moved target without replacing a concurrent file."""

    try:
        os.link(staged, target)
    except FileExistsError as exc:
        raise MetadataMutationError(
            "The standardized destination appeared before atomic promotion."
        ) from exc
    except OSError as exc:
        # 0.8.65 (ASF3, L3): in plain words. The new name is created as a second name of the
        # written copy, so no other file there can be replaced; a share that went away refuses
        # it as one that cannot do it.
        raise MetadataMutationError(
            f"The new name {target.name} could not be created"
            + (f" ({exc.strerror})" if exc.strerror else "")
            + "; the file keeps its old name, unchanged."
        ) from exc
    try:
        staged.unlink()
    except OSError:
        # The hard link already published the approved inode atomically.  Never
        # unlink the mutable target pathname as compensation: another process
        # could replace it between an ownership check and deletion.  Leaving
        # the operation-owned staging hard link is safe and recovery can remove
        # it later under durable cleanup intent.
        return


def _replace_current_path_with_retry(
    *,
    staged: Path,
    target: Path,
    expected_source: SourceIdentity,
    expected_staged: SourceIdentity,
) -> None:
    """Retry brief Windows sharing violations without weakening identity checks."""

    delays = (0.05, 0.10, 0.20, 0.40)
    for delay in delays:
        try:
            os.replace(staged, target)
            return
        except PermissionError:
            try:
                source_is_current = _identity(target) == expected_source
                staged_is_current = _same_content(_identity(staged), expected_staged)
            except (OSError, MetadataMutationError):
                raise MetadataMutationError(
                    "The source or staged copy could not be revalidated after a sharing violation."
                ) from None
            if not source_is_current or not staged_is_current:
                raise MetadataMutationError(
                    "The source or staged copy changed while promotion was waiting for access."
                ) from None
            time.sleep(delay)
    os.replace(staged, target)


def _replace_restored_path_with_retry(
    *,
    staged: Path,
    target: Path,
    expected_current: SourceIdentity,
    expected_staged: SourceIdentity,
    checked: _StatKey | None = None,
) -> None:
    """Undo's replace in place, retried through a brief sharing violation (0.8.65).

    After each wait, right before the next replace, both files are read again: the file must
    still hold exactly the bytes Undo started from, and the staged copy exactly the original's.
    The program that held the file may have saved it during the wait, so a look taken before
    the wait proves nothing. Bytes, not times: the written file's time may have been rounded
    by the share since the Apply recorded it.

    0.8.65 (ASF3, M1): right before the first replace, too, the file must still hold those
    bytes. ``checked`` is the file's id, size and time when they were last proven: unchanged,
    the proof stands without another read; changed, the file is read again.
    """

    holds, _checked = _holds_checked(target, checked, expected_current)
    if not holds:
        raise MetadataMutationError(
            f"{target.name} changed after Undo looked at it (another program saved it); it "
            "was not replaced."
        )
    for delay in (0.05, 0.10, 0.20, 0.40, None):
        try:
            os.replace(staged, target)
            return
        except PermissionError:
            if delay is None:
                raise
        time.sleep(delay)
        try:
            current_is_unchanged = _same_content(_identity(target), expected_current)
            staged_is_unchanged = _same_content(_identity(staged), expected_staged)
        except (OSError, MetadataMutationError):
            raise MetadataMutationError(
                "The file or its staged original could not be read again after a sharing violation."
            ) from None
        if not current_is_unchanged or not staged_is_unchanged:
            raise MetadataMutationError(
                "The file or its staged original changed while Undo was waiting for access."
            ) from None


# 0.8.65 (ASF3, M1): a file's volume, file id, size and modification time.
type _StatKey = tuple[int, int, int, int]


def _optional_stat_key(path: Path) -> _StatKey | None:
    try:
        metadata = os.stat(path)
    except OSError:
        return None
    return (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns)


def _holds_checked(
    path: Path, checked: _StatKey | None, expected: SourceIdentity
) -> tuple[bool, _StatKey | None]:
    """Whether ``path`` still holds exactly ``expected``, and the key that proof stands on.

    ``checked`` is the file's id, size and time when its bytes were last proven to be
    ``expected``. While they are unchanged the proof stands without reading the file again;
    otherwise the file is read whole and compared by size and SHA-256 (0.8.65, ASF3 M1).
    """

    if checked is not None and _optional_stat_key(path) == checked:
        return True, checked
    try:
        key = _optional_stat_key(path)
        current = _identity(path)
    except (OSError, MetadataMutationError):
        return False, None
    if not _same_content(current, expected):
        return False, None
    # The read proves the bytes for the id, size and time it saw (``_capture_identity`` refuses
    # a file that changed while it was read).
    trusted = (
        key
        if key is not None
        and (key[2], key[3]) == (current.size_bytes, current.modified_time_ns)
        and _optional_stat_key(path) == key
        else None
    )
    return True, trusted


def _identity(path: Path) -> SourceIdentity:
    return _capture_identity(path, SourceIdentity)


def _capture_identity[T: PathIdentity](path: Path, identity_type: type[T]) -> T:
    canonical = path.absolute()
    _assert_no_reparse_components(canonical)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(canonical, flags)
    digest = hashlib.sha256()
    try:
        before = os.fstat(descriptor)
        if not stat_module.S_ISREG(before.st_mode) or not os.path.samestat(
            canonical.lstat(), before
        ):
            raise MetadataMutationError(
                "Transaction identity could not bind a regular file handle."
            )
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        after = os.fstat(descriptor)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ) or not os.path.samestat(canonical.lstat(), after):
            raise MetadataMutationError("Transaction file changed while its identity was captured.")
    finally:
        os.close(descriptor)
    return identity_type(
        path=canonical,
        size_bytes=after.st_size,
        modified_time_ns=after.st_mtime_ns,
        sha256_hex=digest.hexdigest(),
    )


def _assert_no_reparse_components(path: Path) -> None:
    """Refuse a path any existing component of which is a symbolic link or reparse point.

    0.7.57: one ``lstat`` per component. The check asked ``exists()`` and ``is_symlink()``
    first, then ``lstat()``: up to three round trips per component on a share, run for five
    paths at the start of every Apply and again before every identity read (about 140
    attribute queries per file of a bulk write). ``lstat`` alone answers both questions: a
    component that is absent (the errors ``exists()`` treats as absent) is skipped as before,
    and a symbolic link, dangling or not, is refused as before.
    """

    candidate = path if path.is_absolute() else path.absolute()
    for component in (candidate, *candidate.parents):
        try:
            metadata = component.lstat()
        except OSError as exc:
            if _absent(exc):
                continue
            raise
        attributes = getattr(metadata, "st_file_attributes", 0)
        reparse_flag = getattr(stat_module, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if stat_module.S_ISLNK(metadata.st_mode) or attributes & reparse_flag:
            raise MetadataMutationError(
                "Managed file mutation refuses symbolic-link or reparse-point components.",
                kind=LINK_IN_PATH,
            )


# The errors ``Path.exists()`` reports as "absent" rather than raising (pathlib, Python 3.12):
# no such file, not a directory, bad descriptor, symlink loop; on Windows also "not ready",
# "invalid name" and "cannot access the file" (21, 123, 1921).
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
_ABSENT_WINERRORS = frozenset({21, 123, 1921})
if os.name != "nt":
    # A POSIX file system answers a name over its limit with "name too long": no such
    # component can exist, so the path-limit check (0.7.60) refuses the write with its reason.
    _ABSENT_ERRNOS = _ABSENT_ERRNOS | {errno.ENAMETOOLONG}


def _absent(exc: OSError) -> bool:
    return (
        getattr(exc, "errno", None) in _ABSENT_ERRNOS
        or getattr(exc, "winerror", None) in _ABSENT_WINERRORS
    )


def _copy_from_stable_handle(
    source: Path, destination: Path, *, created: Callable[[os.stat_result], None] | None = None
) -> None:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(source, flags)
    try:
        before = os.fstat(descriptor)
        if not stat_module.S_ISREG(before.st_mode) or not os.path.samestat(source.lstat(), before):
            raise MetadataMutationError("Copy source could not be bound to a regular file handle.")
        with (
            os.fdopen(descriptor, "rb", closefd=False) as input_stream,
            destination.open("xb") as output_stream,
        ):
            if created is not None:
                created(os.fstat(output_stream.fileno()))
            shutil.copyfileobj(input_stream, output_stream, length=1024 * 1024)
            output_stream.flush()
            os.fsync(output_stream.fileno())
            copied = os.fstat(output_stream.fileno())
        if not os.path.samestat(copied, destination.lstat()):
            raise MetadataMutationError("The copy changed before its timestamp was set.")
        # 0.8.65: a scanner that opens the new copy at once makes these two steps (each
        # reopens it) fail for a moment; both retry briefly, as promotion does (0.7.38).
        _retry_access_denied(
            lambda: os.utime(destination, ns=(before.st_atime_ns, before.st_mtime_ns))
        )
        _retry_access_denied(lambda: _fsync_file(destination))
        after = os.fstat(descriptor)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ) or not os.path.samestat(source.lstat(), after):
            raise MetadataMutationError("Copy source changed while the verified handle was read.")
    finally:
        os.close(descriptor)


def _open_stable_source_handle(source: Path) -> int:
    _assert_no_reparse_components(source)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(source, flags)
        opened = os.fstat(descriptor)
        if not stat_module.S_ISREG(opened.st_mode) or not os.path.samestat(source.lstat(), opened):
            raise MetadataMutationError("Metadata source is not bound to a stable handle.")
        return descriptor
    except Exception:
        if "descriptor" in locals():
            os.close(descriptor)
        raise


def _identity_from_open_handle(source: Path, descriptor: int) -> SourceIdentity:
    return _path_identity_from_open_handle(source, descriptor, SourceIdentity)


def _path_identity_from_open_handle[T: PathIdentity](
    source: Path, descriptor: int, identity_type: type[T]
) -> T:
    before = os.fstat(descriptor)
    if not stat_module.S_ISREG(before.st_mode) or not os.path.samestat(source.lstat(), before):
        raise MetadataMutationError("Metadata source handle is no longer bound to its path.")
    os.lseek(descriptor, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    with os.fdopen(descriptor, "rb", closefd=False) as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    after = os.fstat(descriptor)
    if (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    ) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ) or not os.path.samestat(source.lstat(), after):
        raise MetadataMutationError("Metadata source changed while its handle was verified.")
    return identity_type(
        path=source,
        size_bytes=after.st_size,
        modified_time_ns=after.st_mtime_ns,
        sha256_hex=digest.hexdigest(),
    )


def _copy_from_open_handle(source: Path, descriptor: int, destination: Path) -> None:
    before = os.fstat(descriptor)
    os.lseek(descriptor, 0, os.SEEK_SET)
    with (
        os.fdopen(descriptor, "rb", closefd=False) as input_stream,
        destination.open("xb") as output_stream,
    ):
        shutil.copyfileobj(input_stream, output_stream, length=1024 * 1024)
        output_stream.flush()
        os.fsync(output_stream.fileno())
    # 0.8.65: retried through a brief sharing violation (``_copy_from_stable_handle``).
    _retry_access_denied(lambda: os.utime(destination, ns=(before.st_atime_ns, before.st_mtime_ns)))
    _retry_access_denied(lambda: _fsync_file(destination))
    after = os.fstat(descriptor)
    if (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
    ) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ) or not os.path.samestat(source.lstat(), after):
        raise MetadataMutationError("Metadata source changed while its backup was staged.")


def _create_or_reuse_verified_backup(
    *,
    source: Path,
    source_descriptor: int,
    backup: Path,
    expected_source: SourceIdentity,
) -> None:
    """Create a backup or reuse only an exact immutable retry artifact.

    A failed, fully compensated attempt intentionally retains its verified backup. Because the
    immutable manifest resolves to the same deterministic slot on retry, refusing the directory
    unconditionally makes the proposal permanently unapplyable. Reuse is safe only when the slot
    contains exactly the expected backup and no other entry.
    """

    try:
        backup.parent.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        _assert_no_reparse_components(backup.parent)
        if not backup.parent.is_dir():
            raise MetadataMutationError(
                "The existing backup slot is not a regular directory; Apply was refused."
            ) from None
        entries = tuple(backup.parent.iterdir())
        if not entries:
            _copy_from_open_handle(source, source_descriptor, backup)
        elif entries != (backup,) or not backup.is_file():
            raise MetadataMutationError(
                "The existing backup slot contains unexpected recovery artifacts; Apply was "
                "refused without changing the MP3."
            ) from None
        elif not _same_content(_identity(backup), expected_source):
            raise MetadataMutationError(
                "The existing backup does not match the exact reviewed source; Apply was refused."
            ) from None
    else:
        _copy_from_open_handle(source, source_descriptor, backup)
    if not _same_content(_identity(backup), expected_source):
        raise MetadataMutationError("The exact source backup failed verification.")


def checked_source_status(path: Path) -> os.stat_result:
    """0.7.94 (part A, F4): the checks ``capture_source_identity`` makes before it reads (a
    regular file, no link or reparse point on the way) and the file's status, without hashing:
    a caller pairs it with a SHA-256 remembered for exactly this size and modification time."""

    canonical = path.absolute()
    _assert_regular_file(canonical)
    _assert_no_reparse_components(canonical)
    return canonical.lstat()


def capture_source_identity(path: Path) -> SourceIdentity:
    """Capture the exact regular-file identity used for an immutable mutation manifest."""

    canonical = path.absolute()
    _assert_regular_file(canonical)
    return _identity(canonical)


def capture_file_identity(path: Path) -> PathIdentity:
    """Read the same stable regular-file evidence without requiring an audio suffix."""

    canonical = path.absolute()
    _assert_regular_file(canonical)
    return _capture_identity(canonical, PathIdentity)


def _same_content(left: PathIdentity, right: PathIdentity) -> bool:
    return left.size_bytes == right.size_bytes and left.sha256_hex == right.sha256_hex


def _occupied_copy(path: Path) -> MetadataMutationError:
    return MetadataMutationError(
        f'Undo stopped because another file occupies "{path}". It was left there. Try Undo again.'
    )


def _matches_copy(path: Path, expected: SourceIdentity) -> bool:
    # A hidden rollback file has no audio extension.
    return path.is_file() and _same_content(_capture_identity(path, PathIdentity), expected)


def _select_undo_safety(receipt: MetadataMutationReceipt, operation_id: str, suffix: str) -> Path:
    for recorded in undo_safety_paths(receipt.backup_path, operation_id, suffix):
        path = platform_paths.managed_path(recorded)
        _assert_no_reparse_components(path)
        if not path.exists() or _matches_copy(path, receipt.after):
            return recorded
    raise _occupied_copy(path)


def _discard_own_copy(
    path: Path, created: os.stat_result, expected: SourceIdentity | None = None
) -> bool:
    """Remove the copy we made, never a successor at its name. True when ours is gone.

    A scanner or a share can hold a new file for a moment. A refused removal is tried three more
    times, as in 0.7.27.
    """
    from beatneat.application.file_recovery import _descriptor_matches
    from beatneat.application.filesystem_safety import remove_verified_file_by_handle

    replaced = False

    def still_ours(fd: int) -> bool:
        nonlocal replaced
        replaced = not (
            os.path.samestat(os.fstat(fd), created)
            and (expected is None or _descriptor_matches(fd, expected))
        )
        return not replaced

    for delay in (0.05, 0.10, 0.20, None):
        try:
            if not created.st_ino or not os.path.samestat(path.lstat(), created):
                return False
            if os.name == "nt":
                if remove_verified_file_by_handle(path, still_ours):
                    return True
                if replaced:
                    return False
            elif expected is not None and not _matches_copy(path, expected):
                return False
            else:
                path.unlink()
                return True
        except FileNotFoundError:
            return True
        except MetadataMutationError:
            return False
        except OSError:
            pass
        if delay is not None:
            time.sleep(delay)
    return False


def _left_copy_advice(path: Path, created: os.stat_result | None, expected: SourceIdentity) -> str:
    """What to do with a staged copy that stayed. Only our own exact copy is safe to delete."""

    try:
        if (
            created is not None
            and os.path.samestat(path.lstat(), created)
            and _matches_copy(path, expected)
        ):
            return "It is an operation copy of the backup and can be deleted."
    except (MetadataMutationError, OSError):
        pass
    return "Check that file before you delete it."


def _publish_copy(temporary: Path, destination: Path, created: os.stat_result) -> None:
    if not os.path.samestat(temporary.lstat(), created):
        raise MetadataMutationError("The staged copy changed before publication.")
    if os.name == "nt":
        # Windows rename refuses an occupied name, including on shares without hard links.
        os.rename(temporary, destination)
    else:
        # A second name, or the claimed name where the file system has no hard links (FAT, some
        # shares). Neither replaces a file.
        from beatneat.application.database_maintenance import publish_new_file

        publish_new_file(temporary, destination)


def _durable_copy(source: Path, destination: Path) -> os.stat_result:
    _assert_no_reparse_components(source)
    _assert_no_reparse_components(destination)
    if os.path.lexists(destination):
        raise FileExistsError(f'The copy destination "{destination}" is occupied.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    # 0.7.60: bounded like every derived name; ".{name}.{uuid}.tmp" of an Undo's staged copy
    # added 83 characters to the original name.
    temporary = destination.with_name(
        bounded_operation_name(
            stem=destination.name, token=uuid4().hex, marker="tmp", parent=destination.parent
        )
    )
    created: os.stat_result | None = None

    def remember(opened: os.stat_result) -> None:
        nonlocal created
        created = opened

    try:
        _copy_from_stable_handle(source, temporary, created=remember)
        if created is None:
            raise MetadataMutationError("The staged copy has no file identity.")
        # 0.8.65: the rename into place and the flush that reopens the copy retry a brief
        # sharing violation. Example (production, 2026-12-06): a file's put-back stopped
        # here half a second in, with no retry, and its batch closed needing recovery.
        publish = created
        _retry_access_denied(lambda: _publish_copy(temporary, destination, publish))
        _retry_access_denied(lambda: _fsync_file(destination))
        found = destination.lstat()
        if not os.path.samestat(publish, found):
            # Some shares give a renamed file another file ID (docs/data-safety.md, 0.7.39).
            # The bytes decide whether this is still our copy. Callers get its new identity.
            original, published = (
                _retry_access_denied(partial(_capture_identity, path, PathIdentity))
                for path in (source, destination)
            )
            if not _same_content(published, original):
                raise MetadataMutationError("The published copy was replaced.")
            found = destination.lstat()
        return found
    finally:
        if created is not None:
            _discard_own_copy(temporary, created)


def _copy_or_leftover(
    source: Path, destination: Path, expected: SourceIdentity
) -> os.stat_result | None:
    """Copy to a fixed name, or use what an interrupted rollback left there with exact bytes.

    ``None``: another file has that name. It stays as it is (0.8.67).
    """

    published = None
    with contextlib.suppress(FileExistsError):
        published = _durable_copy(source, destination)
    if not _matches_copy(destination, expected):
        return None
    return published or destination.lstat()


def _fsync_file(path: Path) -> None:
    with path.open("r+b") as stream:
        os.fsync(stream.fileno())


def _assert_regular_file(path: Path) -> None:
    try:
        metadata = path.lstat()
    except FileNotFoundError as exc:
        raise MetadataMutationError(
            f"The reviewed transaction source is no longer available at {path}. "
            "Rescan the Library before approving and applying current proposals.",
            kind=SOURCE_MISSING,
        ) from exc
    except OSError as exc:
        # 0.7.93: the system's error ([WinError 1231] The network
        # location cannot be reached) is named, so a tranche job tells an outage from damage.
        raise MetadataMutationError(
            "The reviewed transaction source could not be accessed "
            f"({os_error_text(exc)}). Reconnect its storage location, then rescan the Library "
            "before applying."
        ) from exc
    if stat_module.S_ISLNK(metadata.st_mode):
        raise MetadataMutationError("Transaction paths must be regular files, not symbolic links.")
    if not stat_module.S_ISREG(metadata.st_mode):
        raise MetadataMutationError("The reviewed transaction source is not a regular file.")


def _identity_document(value: object) -> SourceIdentity:
    if not isinstance(value, dict):
        raise MetadataMutationError("Transaction identity is invalid.")
    try:
        return SourceIdentity(
            path=_path(value["path"]),
            size_bytes=int(value["size_bytes"]),
            modified_time_ns=int(value["modified_time_ns"]),
            sha256_hex=str(value["sha256_hex"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise MetadataMutationError("Transaction identity is invalid.") from exc


def _identity_payload(identity: SourceIdentity) -> dict[str, object]:
    return {
        "path": str(identity.path),
        "size_bytes": identity.size_bytes,
        "modified_time_ns": identity.modified_time_ns,
        "sha256_hex": identity.sha256_hex,
    }


def _path(value: object) -> Path:
    if not isinstance(value, str) or not value:
        raise MetadataMutationError("Transaction path is invalid.")
    return Path(value)
