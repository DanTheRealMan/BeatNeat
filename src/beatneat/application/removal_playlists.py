"""Plan exact playlist edits and verify the durable outcome of recoverable removals."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.duplicate_recycle import RemovalDestination
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
)
from beatneat.application.mutation_plan import (
    _playlists_from_document,
    _require_exact_dict,
    _require_text,
)
from beatneat.application.playlist_file_transactions import (
    PlaylistSwap,
    PlaylistUpdateBatch,
    discard_prepared_playlist_swaps,
    discard_unrecorded_stages,
    playlist_backup,
    playlist_before_is_intact,
    playlist_swaps_document,
    playlist_swaps_from_evidence,
    prepare_playlist_swaps,
    publish_playlist_swap,
    require_playlist_backup,
    require_playlist_publication,
    require_written_playlist,
    settle_review_playlist_swaps,
    unrecorded_playlist_stages,
)
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    PlaylistProblem,
    PlaylistReview,
    library_search,
    plan_playlist_review,
    playlist_exception_preview_fields,
    playlist_recovery_sizes,
    require_playlist_exception_confirmation,
    require_playlist_recovery_root,
    require_playlist_roots,
)
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.media import media_audio_payload_digest
from beatneat.config import UserSettings
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot

if TYPE_CHECKING:
    from beatneat.application.duplicate_recycle import DuplicateRecycleReceipt

type PlaylistRemovalChoice = Literal["use_recovery", "leave_playlists"]
PLAYLIST_REMOVAL_CHOICES: tuple[tuple[PlaylistRemovalChoice, str], ...] = (
    ("use_recovery", "Use the recovery folder for this removal"),
    ("leave_playlists", "Leave these playlists unchanged"),
)


class PlaylistRemovalPreviewRequired(ValueError):
    """The enclosing operation cannot confirm the local playlist scope."""

    def __init__(self) -> None:
        super().__init__(
            "This batch would affect local playlists. In Duplicates, use Remove and "
            "review the exact playlist changes in a separate preview."
        )


def parse_playlist_removal_choice(value: object) -> PlaylistRemovalChoice | None:
    if value is None:
        return None
    if isinstance(value, str) and value in dict(PLAYLIST_REMOVAL_CHOICES):
        return value
    raise ValueError("Choose recovery folder or leave the playlists unchanged.")


@dataclass(frozen=True, slots=True)
class PlaylistRemovalSuccessor:
    path: Path
    library_root: Path
    audio_sha256: str

    def __post_init__(self) -> None:
        if (
            not self.path.is_absolute()
            or not self.library_root.is_absolute()
            or ".." in self.path.parts
            or not self.path.is_relative_to(self.library_root)
            or self.path == self.library_root
            or re.fullmatch(r"[0-9a-f]{64}", self.audio_sha256) is None
        ):
            raise ValueError("The retained playlist copy is outside the reviewed Library folder.")

    def document(self) -> dict[str, str]:
        return {
            "path": str(self.path),
            "library_root": str(self.library_root),
            "audio_sha256": self.audio_sha256,
        }

    @classmethod
    def from_document(cls, value: object) -> PlaylistRemovalSuccessor:
        proof = _require_exact_dict(value, {"path", "library_root", "audio_sha256"})
        return cls(
            Path(_require_text(proof["path"])),
            Path(_require_text(proof["library_root"])),
            _require_text(proof["audio_sha256"]),
        )

    def require_current(self, factory: SessionFactory) -> None:
        with factory() as session:
            saved = RootRepository(session).list_roots()
        if not any(
            root.available
            and root.path.absolute() == self.library_root
            and (root.recursive or self.path.parent == self.library_root)
            for root in saved
        ):
            raise CompanionFileError(
                "The retained playlist copy is outside available Library folders."
            )
        if _retained_audio_digest(self.path) != self.audio_sha256:
            raise CompanionFileError("The retained copy's audio changed after removal preview.")


def _retained_audio_digest(path: Path) -> str:
    try:
        _assert_no_reparse_components(path)
        before = path.stat()
        digest = media_audio_payload_digest(path).hex()
        _assert_no_reparse_components(path)
        after = path.stat()
    except (ID3WriteError, MetadataMutationError, OSError, ValueError) as exc:
        raise CompanionFileError("Could not verify audio in the retained playlist copy.") from exc
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ):
        raise CompanionFileError("The retained copy changed while its audio was being verified.")
    return digest


@dataclass(frozen=True, slots=True)
class PlaylistRemovalPlan:
    destinations: Mapping[str, RemovalDestination]
    edits: tuple[PlaylistEdit, ...]
    recycle_choice: bool
    choice: PlaylistRemovalChoice | None
    successors: Mapping[str, PlaylistRemovalSuccessor]
    problems: tuple[PlaylistProblem, ...] = ()
    # 0.8.64: the playlist review's plain notes (no confirmation), such as Kodi's.
    notes: tuple[PlaylistProblem, ...] = ()

    @property
    def choice_required(self) -> bool:
        return self.recycle_choice and self.choice is None

    @property
    def changes(self) -> tuple[PlaylistEdit, ...]:
        return () if self.choice == "leave_playlists" else self.edits

    def removal_settings(self, settings: UserSettings) -> UserSettings:
        if self.choice == "use_recovery":
            return settings.model_copy(update={"local_removal_destination": "managed_recovery"})
        return settings

    def recovery_sizes(self, sources: Iterable[str]) -> list[int]:
        return playlist_recovery_sizes(self.changes, map(Path, sources))

    def require_recovery_root(self, backup_root: Path | None) -> None:
        require_playlist_recovery_root(self.changes, backup_root)

    def require_ready(self, factory: SessionFactory) -> None:
        try:
            require_no_pending_managed_playlist_edits(self.changes, factory)
            if self.changes:
                for successor in set(self.successors.values()):
                    successor.require_current(factory)
        except CompanionFileError as exc:
            raise ValueError(str(exc)) from exc

    def require_playlist_exceptions(self, scope_id: str, supplied: str | None) -> None:
        # The Recycle Bin's explicit leave choice already covers all local playlists.
        problems = () if self.choice == "leave_playlists" else self.problems
        require_playlist_exception_confirmation(scope_id, problems, supplied)

    def authority(self) -> dict[str, object]:
        if not (self.edits or self.problems):
            return {}
        authority: dict[str, object] = {
            "playlist_edits": [edit.document() for edit in self.edits],
            "playlist_removal_choice": self.choice,
            **(
                {
                    "playlist_successors": {
                        source: proof.document() for source, proof in self.successors.items()
                    }
                }
                if self.successors
                else {}
            ),
        }
        if self.problems:
            authority["playlist_problems"] = [problem.document() for problem in self.problems]
        return authority

    def document(self, scope_id: str | None) -> dict[str, object]:
        exceptions = playlist_exception_preview_fields(scope_id or "", self.problems, self.notes)
        if scope_id is None or self.choice == "leave_playlists":
            exceptions["playlist_exception_confirmation_id"] = None
        return {
            **exceptions,
            "playlist_edits": [edit.document() for edit in self.changes],
            "affected_playlist_paths": sorted({str(edit.path) for edit in self.edits}),
            "playlist_choice_required": self.choice_required,
            "playlist_removal_choice": self.choice,
            "playlist_removal_choices": [
                {"value": value, "label": label}
                for value, label in PLAYLIST_REMOVAL_CHOICES
                if self.recycle_choice
            ],
        }


def preview_playlist_removal(
    factory: SessionFactory,
    destinations: Mapping[str, RemovalDestination],
    *,
    enabled: bool,
    choice: PlaylistRemovalChoice | None,
    successors: Mapping[str, Path] | None = None,
    successor_evidence_paths: Mapping[Path, Path] | None = None,
) -> PlaylistRemovalPlan:
    review, proven = _preview_removal_playlist_edits(
        factory,
        destinations,
        successors or {},
        enabled=enabled,
        successor_evidence_paths=successor_evidence_paths or {},
    )
    edits = review.edits
    owners = {edit.source_key(entry) for edit in edits for entry in edit.entries}
    recycle_choice = any(
        destination == "windows_recycle_bin" and normalize_path(Path(path)) in owners
        for path, destination in destinations.items()
    )
    if choice is not None and (not recycle_choice or choice not in dict(PLAYLIST_REMOVAL_CHOICES)):
        raise ValueError("This removal does not have that playlist choice. Preview it again.")
    if choice == "use_recovery":
        destinations = dict.fromkeys(destinations, "managed_recovery")
    return PlaylistRemovalPlan(
        destinations, edits, recycle_choice, choice, proven, review.problems, review.notes
    )


def _preview_removal_playlist_edits(
    factory: SessionFactory,
    sources: Mapping[str, RemovalDestination],
    successors: Mapping[str, Path],
    *,
    enabled: bool,
    successor_evidence_paths: Mapping[Path, Path],
) -> tuple[PlaylistReview, dict[str, PlaylistRemovalSuccessor]]:
    if not enabled or not sources:
        return PlaylistReview(), {}
    with factory() as session:
        roots = [
            ScanRoot(root.path.absolute(), root.recursive)
            for root in RootRepository(session).list_roots()
            if root.available
        ]
    try:
        review = plan_playlist_review(
            roots,
            {Path(source): successors.get(source) for source in sources},
            search=library_search(factory),
        )
        edited_sources = {edit.source_key(entry) for edit in review.edits for entry in edit.entries}
        source_keys = {normalize_path(Path(source)) for source in sources}
        recorded_successors: dict[Path, PlaylistRemovalSuccessor] = {}
        proven: dict[str, PlaylistRemovalSuccessor] = {}
        for source, target in successors.items():
            source_key = normalize_path(Path(source))
            if source_key not in edited_sources:
                continue
            if normalize_path(target) in source_keys:
                raise CompanionFileError(
                    "A playlist successor cannot also be selected for removal."
                )
            if target not in recorded_successors:
                root = max(
                    (
                        root.path
                        for root in roots
                        if target.is_relative_to(root.path)
                        and (root.recursive or target.parent == root.path)
                    ),
                    default=None,
                    key=lambda path: len(path.parts),
                )
                if root is None:
                    raise CompanionFileError(
                        "The retained playlist copy is outside the saved Library folders."
                    )
                recorded_successors[target] = PlaylistRemovalSuccessor(
                    target,
                    root,
                    _retained_audio_digest(successor_evidence_paths.get(target, target)),
                )
            proven[source_key] = recorded_successors[target]
        return review, proven
    except CompanionFileError as exc:
        raise ValueError(str(exc)) from exc


def require_no_pending_managed_playlist_edits(
    edits: tuple[PlaylistEdit, ...], factory: SessionFactory, *, exclude_conversion_id: str = ""
) -> None:
    if not edits:
        return
    paths = {edit.path for edit in edits}
    from beatneat.application.kodi_playlist_recovery import guard_playlist_paths
    from beatneat.db.format_conversion_repository import (
        FORMAT_CONVERSION_SPEC,
        FormatConversionPlaylistStore,
    )
    from beatneat.db.plex_repair_journal import RepairJournal

    try:
        guard_playlist_paths(factory, paths)
        FormatConversionPlaylistStore(
            factory, RepairJournal(factory, FORMAT_CONVERSION_SPEC)
        ).require_no_pending(paths, exclude=exclude_conversion_id)
    except ValueError as error:
        raise CompanionFileError(str(error)) from error
    for pending in DuplicateRecoveryEventStore(factory).pending_playlist_changes():
        proof = _RemovalProof.from_event(pending)
        if paths.intersection(edit.path for edit in proof.edits):
            raise CompanionFileError("A selected playlist needs recovery from an earlier removal.")


def require_playlist_restore_order(
    entries: Iterable[Mapping[str, object]], factory: SessionFactory
) -> None:
    """Prove every selected playlist's reverse chain before a bulk Undo starts."""
    simulated: dict[Path, tuple[int, str]] = {}
    for entry in entries:
        edits = _playlists_from_document(entry.get("playlist_edits", []))
        if not edits:
            continue
        require_playlist_roots(edits, factory)
        require_no_pending_managed_playlist_edits(edits, factory)
        recovery = entry.get("recovery_path")
        if not isinstance(recovery, str):
            raise CompanionFileError("A confirmed removal is missing its playlist recovery folder.")
        for edit in edits:
            expected = simulated.get(edit.path)
            if expected is None:
                require_written_playlist(edit)
            elif expected != (edit.updated_size, edit.updated_sha256):
                raise CompanionFileError(
                    "Select all linked removals to restore this playlist in order."
                )
            from beatneat.platform_paths import managed_path

            require_playlist_backup(
                edit, managed_path(playlist_backup(Path(recovery).parent, edit))
            )
            simulated[edit.path] = (
                edit.original.identity.size_bytes,
                edit.original.identity.sha256_hex,
            )


class RemovalPlaylistBatch:
    """Advance each exact playlist only after its paired removal commits."""

    def __init__(self, plan: PlaylistRemovalPlan) -> None:
        self.plan = plan
        changes = {
            Path(source): successor.path if successor is not None else None
            for source in plan.destinations
            for successor in (plan.successors.get(normalize_path(Path(source))),)
        }
        self._batch = PlaylistUpdateBatch(plan.changes, changes)

    def member(
        self, source: Path
    ) -> tuple[tuple[PlaylistEdit, ...], PlaylistRemovalSuccessor | None]:
        return self._batch.member(source), self.plan.successors.get(normalize_path(source))

    def committed(self, swaps: tuple[PlaylistSwap, ...]) -> None:
        self._batch.committed(swaps)


@dataclass(frozen=True, slots=True)
class _RemovalProof:
    source: Path
    recovery_path: Path
    size: int
    digest: str
    modified_time_ns: int
    restore: bool
    successor: PlaylistRemovalSuccessor | None
    details: dict[str, object]

    @property
    def edits(self) -> tuple[PlaylistEdit, ...]:
        return _playlists_from_document(self.details["playlist_edits"])

    @property
    def changes(self) -> dict[Path, Path | None]:
        return {self.source: None if self.successor is None else self.successor.path}

    @classmethod
    def from_event(cls, event: DuplicateRecoveryEvent) -> _RemovalProof:
        details = event.payload.get("details")
        source_text = event.payload.get("source_path")
        if not isinstance(details, dict) or not isinstance(source_text, str):
            raise ValueError("The playlist removal intent is invalid.")
        source = Path(source_text)
        recovery_path = Path(details["recovery_path"])
        recovery_root = Path(details["recovery_root"])
        successor = (
            PlaylistRemovalSuccessor.from_document(details["playlist_successor"])
            if "playlist_successor" in details
            else None
        )
        restore = event.transaction_kind == "duplicate_restore"
        owner = details.get("parent_operation_id") if restore else event.operation_id
        namespace = details.get("recovery_namespace")
        if namespace not in {"library-delete-recovery", "duplicate-recovery"}:
            raise ValueError("The playlist removal recovery folder is invalid.")
        if (
            not isinstance(owner, str)
            or len(owner) != 32
            or any(character not in "0123456789abcdef" for character in owner)
            or not source.is_absolute()
            or ".." in source.parts
            or not recovery_root.is_absolute()
            or ".." in recovery_root.parts
            or recovery_path != recovery_root / namespace / owner / source.name
            or source.is_relative_to(recovery_root)
            or (
                successor is not None
                and (successor.path == source or successor.path.is_relative_to(recovery_root))
            )
            or any(
                recovery_root.is_relative_to(edit.library_root)
                or edit.library_root.is_relative_to(recovery_root)
                for edit in _playlists_from_document(details["playlist_edits"])
            )
        ):
            raise ValueError("The recovery copy is outside the exact removal boundary.")
        from beatneat.platform_paths import managed_path

        active_root = managed_path(recovery_root)
        active_copy = managed_path(recovery_path)
        if active_root != recovery_root and (
            active_copy != active_root / namespace / owner / source.name
            or source.is_relative_to(active_root)
            or (successor is not None and successor.path.is_relative_to(active_root))
            or any(
                active_root.is_relative_to(edit.library_root)
                or edit.library_root.is_relative_to(active_root)
                for edit in _playlists_from_document(details["playlist_edits"])
            )
        ):
            raise ValueError("The recovery copy is outside the active removal boundary.")
        return cls(
            source,
            active_copy,
            int(details["size_bytes"]),
            str(details["recovery_sha256"]),
            int(details["modified_time_ns"]),
            restore,
            successor,
            cast(dict[str, object], details),
        )

    def require_successor(self, factory: SessionFactory) -> None:
        if self.successor is not None and not self.restore:
            self.successor.require_current(factory)

    def require_backup(self) -> None:
        captured = capture_file_identity(self.recovery_path)
        if (captured.size_bytes, captured.sha256_hex) != (self.size, self.digest):
            raise CompanionFileError("The verified removal recovery copy has changed.")

    def require_before_audio(self) -> None:
        if self.restore:
            if path_present(self.source):
                raise CompanionFileError("The original audio path is occupied.")
            return
        captured = capture_file_identity(self.source)
        if (captured.size_bytes, captured.modified_time_ns, captured.sha256_hex) != (
            self.size,
            self.modified_time_ns,
            self.digest,
        ):
            raise CompanionFileError("The exact removal source has changed.")

    def require_committed_audio(self) -> None:
        if not self.restore:
            if path_present(self.source):
                raise CompanionFileError("The file has not been moved to recovery.")
            return
        captured = capture_file_identity(self.source)
        if (captured.size_bytes, captured.sha256_hex) != (self.size, self.digest):
            raise CompanionFileError("The restored audio could not be verified.")


def prepare_removal_playlists(
    event: DuplicateRecoveryEvent, store: DuplicateRecoveryEventStore, factory: SessionFactory
) -> tuple[PlaylistSwap, ...]:
    proof = _RemovalProof.from_event(event)
    edits = proof.edits
    require_playlist_roots(edits, factory)
    proof.require_backup()
    proof.require_before_audio()
    proof.require_successor(factory)
    swaps = prepare_playlist_swaps(
        edits,
        proof.changes,
        proof.recovery_path.parent,
        event.operation_id,
        undo=proof.restore,
    )
    try:
        store.prepare_playlists(event, playlist_swaps_document(swaps, event.operation_id))
    except Exception:
        discard_prepared_playlist_swaps(swaps, event.operation_id)
        raise
    return swaps


def publish_removal_playlists(
    event: DuplicateRecoveryEvent, swaps: tuple[PlaylistSwap, ...], factory: SessionFactory
) -> None:
    proof = _RemovalProof.from_event(event)
    require_playlist_roots(proof.edits, factory)
    proof.require_backup()
    proof.require_committed_audio()
    proof.require_successor(factory)
    for swap in swaps:
        require_playlist_backup(swap.edit, playlist_backup(proof.recovery_path.parent, swap.edit))
        publish_playlist_swap(swap, event.operation_id)
    for swap in swaps:
        require_playlist_publication(swap)


def restore_with_playlists(
    factory: SessionFactory,
    original: DuplicateRecoveryEvent,
    receipt: DuplicateRecycleReceipt,
) -> tuple[str, tuple[Path, ...], DuplicateRecycleReceipt]:
    from beatneat.application.duplicate_recycle import DuplicateRecycleService

    parent = _RemovalProof.from_event(original)
    edits = parent.edits
    require_playlist_roots(edits, factory)
    require_no_pending_managed_playlist_edits(edits, factory)
    parent.require_backup()
    parent.require_committed_audio()
    for edit in edits:
        require_written_playlist(edit)
        require_playlist_backup(edit, playlist_backup(parent.recovery_path.parent, edit))
    restore_id = uuid4().hex
    store = DuplicateRecoveryEventStore(factory)
    details = {**parent.details, "parent_operation_id": original.operation_id}
    details.pop("managed_removal_intent", None)
    event = store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="STARTED",
        source_path=receipt.path,
        message="Confirmed audio and playlist restoration started.",
        details=details,
    )
    swaps: tuple[PlaylistSwap, ...] = ()
    audio_started = False
    try:
        swaps = prepare_removal_playlists(event, store, factory)
        audio_started = True
        restored = DuplicateRecycleService(factory).restore(
            receipt, retain_recovery_copy=True, operation_id=restore_id
        )
        publish_removal_playlists(event, swaps, factory)
    except Exception as exc:
        if not audio_started or not path_present(receipt.path):
            store.append(
                operation_id=restore_id,
                transaction_kind="duplicate_restore",
                event_type="FAILED",
                source_path=receipt.path,
                message=str(exc) or type(exc).__name__,
                details=details,
            )
            discard_prepared_playlist_swaps(swaps, restore_id)
        raise
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED",
        source_path=receipt.path,
        message=" ".join(
            filter(None, ("Restored the verified audio and playlist files.", restored.notice))
        ),
        details=details,
        # 0.8.64 (bus 0122): the original file back byte for byte: no tag field set.
        fields_set=(),
    )
    discard_prepared_playlist_swaps(swaps, restore_id)
    return restore_id, tuple(edit.path for edit in edits), restored


def recover_pending_removal_playlists(factory: SessionFactory) -> int:
    store = DuplicateRecoveryEventStore(factory)
    pending = store.pending_playlist_changes()
    for event in pending:
        # 0.8.67: a song on a drive that is away looks removed. Judge it when the drive is there.
        if availability.drives_answer(event.payload):
            _recover_pending_removal(event, store, factory)
    return len(pending)


def _recover_pending_removal(
    event: DuplicateRecoveryEvent, store: DuplicateRecoveryEventStore, factory: SessionFactory
) -> None:
    try:
        proof = _RemovalProof.from_event(event)
        edits = proof.edits
        require_playlist_roots(edits, factory)
        proof.require_backup()
        present = path_present(proof.source)
        completed = present if proof.restore else not present
        evidence = store.playlist_proof(event.operation_id)
        swaps: tuple[PlaylistSwap, ...]
        if not completed:
            proof.require_before_audio()
            if evidence is None:
                _discard_unrecorded_copies(proof, edits, event.operation_id)
                swaps = ()
            else:
                swaps = playlist_swaps_from_evidence(
                    edits, evidence, undo=proof.restore, operation_id=event.operation_id
                )
                if not all(playlist_before_is_intact(swap) for swap in swaps):
                    raise CompanionFileError("A playlist changed before the removal finished.")
        else:
            proof.require_committed_audio()
            proof.require_successor(factory)
            swaps = playlist_swaps_from_evidence(
                edits, evidence, undo=proof.restore, operation_id=event.operation_id
            )
            for edit in edits:
                require_playlist_backup(edit, playlist_backup(proof.recovery_path.parent, edit))
            if not settle_review_playlist_swaps(swaps, event.operation_id, commit=True):
                raise CompanionFileError("Playlist recovery could not prove the current file.")
            _project_recovered_removal(proof, factory)
        store.append(
            operation_id=event.operation_id,
            transaction_kind=event.transaction_kind,
            event_type="COMPLETED" if completed else "FAILED",
            source_path=proof.source,
            message=(
                "The interrupted audio and playlist change was verified."
                + (f' The recovery copy is at "{proof.recovery_path}".' if proof.restore else "")
                if completed
                else "The interrupted audio and playlist change did not complete."
            ),
            details=proof.details,
        )
        discard_prepared_playlist_swaps(swaps, event.operation_id)
    except (CompanionFileError, MetadataMutationError, KeyError, OSError, TypeError, ValueError):
        # Retain the pending exact journal and both verified sides for another recovery pass.
        return


def _discard_unrecorded_copies(
    proof: _RemovalProof, edits: tuple[PlaylistEdit, ...], operation_id: str
) -> None:
    """0.9.9: a removal or restore that ended before it recorded its playlist copies moved no
    audio and changed no playlist. Remove its own copies, all proven before the first one goes;
    any other file at such a name raises and stays."""

    copies = tuple(
        copy
        for edit in edits
        for copy in unrecorded_playlist_stages(
            edit,
            operation_id,
            playlist_backup(proof.recovery_path.parent, edit),
            proof.changes,
            undo=proof.restore,
        )
    )
    if not discard_unrecorded_stages(copies, operation_id):
        raise CompanionFileError("An unverified removal stage needs attention.")


def _project_recovered_removal(proof: _RemovalProof, factory: SessionFactory) -> None:
    if proof.restore:
        from beatneat.application.duplicate_recycle import project_restored_removal

        status = proof.details.get("prior_status")
        error = proof.details.get("prior_error_message")
        project_restored_removal(
            factory,
            proof.source,
            status if isinstance(status, str) else None,
            error if isinstance(error, str) else None,
        )
        return
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        current = inventory.get_by_path(proof.source)
        if current is None or (current.size_bytes, current.modified_time_ns) != (
            proof.size,
            proof.modified_time_ns,
        ):
            raise CompanionFileError("The original inventory record changed.")
        if current.status != "unavailable":
            inventory.mark_source_unavailable(
                path=proof.source, reason="Interrupted removal verified from its recovery copy."
            )
