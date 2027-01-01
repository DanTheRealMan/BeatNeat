"""Plan exact playlist edits and verify the durable outcome of recoverable removals."""

from __future__ import annotations

import re
import time
from collections import OrderedDict
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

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
    playlist_changed_elsewhere,
    playlist_swaps_document,
    playlist_swaps_from_evidence,
    prepare_playlist_swaps,
    publish_playlist_swap,
    require_playlist_backup,
    require_playlist_publication,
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
from beatneat.application.playlist_turns import only_our_steps, playlist_turn
from beatneat.application.playlist_versions import keep_version
from beatneat.application.playlists_left import CHANGED_TOO, PLAYLISTS_LEFT, playlists_left_text
from beatneat.application.plex_nfo_planning import NfoFileSnapshot
from beatneat.application.plex_nfo_transactions import _write_new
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
    from beatneat.application.removal_playlist_undo import PlaylistUndo, RemovalPlaylistUndo

# Seconds between the tries to finish a playlist that another program held for a moment.
_FINISH_PAUSES = (0.0, 0.2, 0.5, 1.0)
# 0.9.10: the removals of this process that still wait for a playlist that was in use. The next
# change of that playlist finishes them first, and so does the next start.
_UNFINISHED: set[str] = set()
# 0.9.10: the playlist changes that a removal's preview showed, by its confirmation id.
_SHOWN: OrderedDict[str, tuple[PlaylistEdit, ...]] = OrderedDict()
_SHOWN_PREVIEWS = 64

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


class RemovalPlaylistWaits(CompanionFileError):
    """0.9.10: the song is in recovery, and a playlist that names it is in use."""

    def __init__(self, source: Path, playlists: Iterable[Path]) -> None:
        named = ", ".join(f'"{path}"' for path in playlists)
        super().__init__(
            f'"{source.name}" is in the recovery folder now, but BeatNeat could not finish the '
            f"playlist {named} because it was in use. It does that before the next change of that "
            "playlist, or at its next start."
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
        if retained_audio_digest(self.path) != self.audio_sha256:
            raise CompanionFileError("The retained copy's audio changed after removal preview.")


def retained_audio_digest(path: Path) -> str:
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

    def confirmation(
        self,
        authority: Mapping[str, object],
        digest: Callable[[object], str],
        confirmed: str | None = None,
    ) -> str:
        """The preview's id. 0.9.10: ``confirmed``, the one that a person has agreed to, when
        BeatNeat alone has changed these playlists since and this removal's lines are the same."""

        current = digest({**authority, **self.authority()})
        shown = _SHOWN.get(confirmed) if confirmed is not None and confirmed != current else None
        if confirmed is not None and shown is not None and _same_lines(shown, self.edits):
            earlier = replace(self, edits=shown)
            if digest({**authority, **earlier.authority()}) == confirmed:
                return confirmed
        if self.edits:
            _SHOWN[current] = self.edits
            while len(_SHOWN) > _SHOWN_PREVIEWS:
                _SHOWN.popitem(last=False)
        return current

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


def _same_lines(shown: tuple[PlaylistEdit, ...], now: tuple[PlaylistEdit, ...]) -> bool:
    return len(shown) == len(now) and all(
        (old.path, old.library_root, old.kodi) == (new.path, new.library_root, new.kodi)
        and [(entry.before, entry.after) for entry in old.entries]
        == [(entry.before, entry.after) for entry in new.entries]
        and only_our_steps(old.path, old.original, new.original)
        for old, new in zip(shown, now, strict=True)
    )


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
                    retained_audio_digest(successor_evidence_paths.get(target, target)),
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

    # 0.9.10: in turn, so that a change that is only just being made is not taken for a broken one.
    with playlist_turn(error=CompanionFileError):
        try:
            guard_playlist_paths(factory, paths)
            FormatConversionPlaylistStore(
                factory, RepairJournal(factory, FORMAT_CONVERSION_SPEC)
            ).require_no_pending(paths, exclude=exclude_conversion_id)
        except ValueError as error:
            raise CompanionFileError(str(error)) from error
        store = DuplicateRecoveryEventStore(factory)
        for pending in store.pending_playlist_changes():
            proof = _RemovalProof.from_event(pending)
            if paths.intersection(edit.path for edit in proof.planned) and not (
                pending.operation_id in _UNFINISHED and _settled_now(pending, store, factory)
            ):
                raise CompanionFileError(
                    "A selected playlist needs recovery from an earlier removal."
                )


def pending_playlist_removal(paths: Collection[Path], factory: SessionFactory) -> str | None:
    """0.9.11: the ID of the unfinished removal (or its Undo) that changes one of these
    playlists. Reads only."""

    for pending in DuplicateRecoveryEventStore(factory).pending_playlist_changes():
        if any(edit.path in paths for edit in _RemovalProof.from_event(pending).planned):
            return pending.operation_id
    return None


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

    def affects(self, source: Path) -> bool:
        return self._batch.affects(source)

    def committed(self, swaps: tuple[PlaylistSwap, ...]) -> None:
        self._batch.committed(swaps)

    def snapshots(self) -> dict[Path, NfoFileSnapshot]:
        return self._batch.snapshots()

    def put_back(self, before: Mapping[Path, NfoFileSnapshot]) -> None:
        self._batch.put_back(before)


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
    operation_id: str

    @property
    def playlist_folder(self) -> Path:
        """Where the playlists lie as this operation found them; for an Undo, as it leaves them.
        Those are the removal's own copies, or (0.9.10) ones that the Undo built anew."""

        folder = self.recovery_path.parent
        partial = self.details.get("playlist_undo")
        if self.restore and isinstance(partial, dict) and partial.get("rebuilt") is True:
            return folder / f"undo-{self.operation_id[:8]}"
        return folder

    @property
    def planned(self) -> tuple[PlaylistEdit, ...]:
        """The removal's own changes of its playlists."""

        return _playlists_from_document(self.details["playlist_edits"])

    @property
    def edits(self) -> tuple[PlaylistEdit, ...]:
        """The changes this operation makes, or takes back when it is an Undo."""

        partial = self.details.get("playlist_undo") if self.restore else None
        if partial is None:
            return self.planned
        from beatneat.application.removal_playlist_undo import undo_edits

        return undo_edits(partial)

    def evidence(self, swaps: tuple[PlaylistSwap, ...]) -> dict[str, object]:
        document = playlist_swaps_document(swaps, self.operation_id)
        if self.restore and "playlist_undo" in self.details:
            document["undo"] = self.details["playlist_undo"]
        return document

    def swaps(self, evidence: dict[str, object] | None) -> tuple[PlaylistSwap, ...]:
        """The staged playlists that the database holds as evidence of this operation."""

        if self.restore and "playlist_undo" in self.details:
            from beatneat.application.removal_playlist_undo import undo_swaps

            if evidence is None or evidence.get("undo") != self.details["playlist_undo"]:
                raise ValueError("Invalid playlist journal evidence for this operation.")
            return undo_swaps(self.planned, self.source, evidence, operation_id=self.operation_id)
        return playlist_swaps_from_evidence(
            self.edits, evidence, undo=self.restore, operation_id=self.operation_id
        )

    @property
    def changes(self) -> dict[Path, Path | None]:
        """The removed file and the copy that its playlist lines name (None: they were taken
        out). For an Undo that can be a copy that stayed later."""

        successor = self.successor
        partial = self.details.get("playlist_undo") if self.restore else None
        if isinstance(partial, dict):
            document = partial.get("successor")
            successor = document and PlaylistRemovalSuccessor.from_document(document)
        return {self.source: successor.path if successor else None}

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
            event.operation_id,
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
    swaps: tuple[PlaylistSwap, ...] = prepare_playlist_swaps(
        edits,
        proof.changes,
        proof.playlist_folder,
        event.operation_id,
        undo=proof.restore,
    )
    try:
        if proof.restore:
            swaps = _keep_versions(event, proof, swaps, store, factory)
        store.prepare_playlists(event, proof.evidence(swaps))
    except Exception:
        discard_prepared_playlist_swaps(swaps, event.operation_id)
        raise
    return swaps


def _keep_versions(
    event: DuplicateRecoveryEvent,
    proof: _RemovalProof,
    swaps: tuple[PlaylistSwap, ...],
    store: DuplicateRecoveryEventStore,
    factory: SessionFactory,
) -> tuple[PlaylistSwap, ...]:
    """0.9.10: keep the playlists that another program saved as they are before this restore."""

    undo = proof.details.get("playlist_undo")
    left = undo["left"] if isinstance(undo, dict) else []
    if not (named := {str(each["path"]) for each in left if each["code"] in CHANGED_TOO}):
        return swaps
    planned = _playlists_from_document(proof.details["playlist_edits"])
    removed = {edit.path: edit for edit in planned}
    first = store.load_operation(str(proof.details["parent_operation_id"]))[0]
    return tuple(
        replace(
            swap,
            kept=keep_version(
                factory,
                first.occurred_at,
                swap,
                removed[swap.edit.path].updated_sha256,
                proof.recovery_path.parent,
            ),
        )
        if str(swap.edit.path) in named
        else swap
        for swap in swaps
    )


def publish_removal_playlists(
    event: DuplicateRecoveryEvent, swaps: tuple[PlaylistSwap, ...], factory: SessionFactory
) -> None:
    proof = _RemovalProof.from_event(event)
    require_playlist_roots(proof.edits, factory)
    proof.require_backup()
    proof.require_committed_audio()
    proof.require_successor(factory)
    for swap in swaps:
        require_playlist_backup(swap.edit, playlist_backup(proof.playlist_folder, swap.edit))
        publish_playlist_swap(swap, event.operation_id)
    for swap in swaps:
        require_playlist_publication(swap)


def settle_removal_playlists(
    event: DuplicateRecoveryEvent, store: DuplicateRecoveryEventStore, factory: SessionFactory
) -> tuple[Path, ...] | None:
    """0.9.10: the song has left its folder, but a playlist was changed or in use at that moment.
    Settle it now as the next start would: every other playlist gets its change, and one that
    something else saved stays as it is (the answer). None: the song is in its folder after all.
    """

    last = _settled_now(event, store, factory)
    if last is None:
        _UNFINISHED.add(event.operation_id)
        proof = _RemovalProof.from_event(event)
        raise RemovalPlaylistWaits(proof.source, (edit.path for edit in proof.edits))
    if last.event_type != "COMPLETED":
        return None
    return tuple(map(Path, _left_of(last)))


def _save_rebuilt(event: DuplicateRecoveryEvent, playlists: Mapping[Path, bytes]) -> None:
    """The playlists as this Undo leaves them, saved and verified before anything changes."""

    proof = _RemovalProof.from_event(event)
    for edit in proof.edits:
        target = playlist_backup(proof.playlist_folder, edit)
        _assert_no_reparse_components(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_new(target, playlists[edit.path])
        require_playlist_backup(edit, target)


def _discard_rebuilt(proof: _RemovalProof) -> None:
    """Those copies served this one Undo only."""

    if proof.playlist_folder == proof.recovery_path.parent:
        return
    with suppress(CompanionFileError, OSError):
        for edit in proof.edits:
            copy = playlist_backup(proof.playlist_folder, edit)
            if path_present(copy):
                require_playlist_backup(edit, copy)
                copy.unlink()
        (proof.playlist_folder / "playlists").rmdir()
        proof.playlist_folder.rmdir()


def restore_with_playlists(
    factory: SessionFactory,
    original: DuplicateRecoveryEvent,
    receipt: DuplicateRecycleReceipt,
    playlists: RemovalPlaylistUndo | None = None,
    *,
    context: Mapping[str, object] | None = None,
) -> tuple[str, PlaylistUndo, DuplicateRecycleReceipt]:
    """In turn with the other changes of playlists (0.9.10)."""

    with playlist_turn():
        return _restore_with_playlists(factory, original, receipt, playlists, context=context)


def _restore_with_playlists(
    factory: SessionFactory,
    original: DuplicateRecoveryEvent,
    receipt: DuplicateRecycleReceipt,
    playlists: RemovalPlaylistUndo | None = None,
    *,
    context: Mapping[str, object] | None = None,
) -> tuple[str, PlaylistUndo, DuplicateRecycleReceipt]:
    """Bring the song back, with its lines in the playlists that still are as BeatNeat left
    them. ``playlists``: the plan of a run that undoes several removals (0.9.10). ``context``: the
    run of this restore, for its journal entries; the removal's own details name another run."""

    from beatneat.application.duplicate_recycle import DuplicateRecycleService
    from beatneat.application.removal_playlist_undo import (
        PlaylistUndoWaits,
        PlaylistWait,
        RemovalPlaylistUndo,
    )

    parent = _RemovalProof.from_event(original)
    parent.require_backup()
    parent.require_committed_audio()
    undo = (playlists or RemovalPlaylistUndo(factory)).plan(
        original.operation_id, parent.source, parent.details
    )
    restore_id = uuid4().hex
    store = DuplicateRecoveryEventStore(factory)
    details: dict[str, object] = {
        **parent.details,
        **(context or {}),
        "parent_operation_id": original.operation_id,
    }
    details.pop("managed_removal_intent", None)
    details.pop(PLAYLISTS_LEFT, None)  # that was the removal's end, not this one's
    if not undo.plain:
        details["playlist_undo"] = undo.document()
    event = store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="STARTED",
        source_path=receipt.path,
        message="Confirmed audio and playlist restoration started.",
        details=details,
    )
    swaps: tuple[PlaylistSwap, ...] = ()
    audio_started = audio_back = False
    try:
        if undo.rebuilt is not None:
            _save_rebuilt(event, undo.rebuilt)
        swaps = prepare_removal_playlists(event, store, factory)
        audio_started = True
        restored = DuplicateRecycleService(factory).restore(
            receipt,
            retain_recovery_copy=True,
            operation_id=restore_id,
            evidence=details.get("prior_evidence"),
        )
        audio_back = True
        publish_removal_playlists(event, swaps, factory)
    except Exception as exc:
        if not audio_started or not path_present(receipt.path):
            discard_prepared_playlist_swaps(swaps, restore_id)
            store.append(
                operation_id=restore_id,
                transaction_kind="duplicate_restore",
                event_type="FAILED",
                source_path=receipt.path,
                message=str(exc) or type(exc).__name__,
                details=details,
            )
            _discard_rebuilt(_RemovalProof.from_event(event))
            raise
        # The song is back. Finish the rest now, as the next start does.
        settled = _finished_after_all(event, store, factory)
        if settled is None:
            if availability.unavailable(exc) or (audio_back and _name_was_taken(exc)):
                waits = [PlaylistWait(edit.path, "playlist_unfinished") for edit in undo.edits]
                raise PlaylistUndoWaits(*waits) from exc
            raise
        left, notice = settled
        return restore_id, undo.leaving(left), replace(receipt, notice=notice)
    # Before the last entry: no later start looks for them after it.
    discard_prepared_playlist_swaps(swaps, restore_id)
    store.append(
        operation_id=restore_id,
        transaction_kind="duplicate_restore",
        event_type="COMPLETED",
        source_path=receipt.path,
        message=" ".join(
            filter(
                None,
                (
                    "Restored the verified audio and playlist files."
                    if undo.edits
                    else "Restored the verified audio file.",
                    *(f'"{each["path"]}": {each["message"]}' for each in undo.left_documents()),
                    restored.notice,
                ),
            )
        ),
        details=details,
        # 0.8.64 (bus 0122): the original file back byte for byte: no tag field set.
        fields_set=(),
    )
    _discard_rebuilt(_RemovalProof.from_event(event))
    return restore_id, undo, restored


def _name_was_taken(error: BaseException | None) -> bool:
    """A program that read the retired playlist kept its name for a moment, as a scanner does."""

    while error is not None and not isinstance(error, FileExistsError):
        error = error.__cause__ or error.__context__
    return error is not None


def _finished_after_all(
    event: DuplicateRecoveryEvent, store: DuplicateRecoveryEventStore, factory: SessionFactory
) -> tuple[tuple[str, ...], str] | None:
    """The song is back, but the rest broke off: mostly a playlist was taken for an instant.
    Finish it as the next start would, a few times. What still waits then (None), the next start
    finishes. Otherwise the playlists that something else saved meanwhile, which stay as they are,
    and what the last entry says."""

    last = _settled_now(event, store, factory)
    if last is None or last.event_type != "COMPLETED":
        return None
    return _left_of(last), str(last.payload["message"])


def _settled_now(
    event: DuplicateRecoveryEvent, store: DuplicateRecoveryEventStore, factory: SessionFactory
) -> DuplicateRecoveryEvent | None:
    """What the next start does, a few times. The last entry then; None: it still waits."""

    for pause in _FINISH_PAUSES:
        time.sleep(pause)
        try:
            last = store.load_operation(event.operation_id)[-1]
            if last.event_type == event.event_type:
                _recover_pending_removal(event, store, factory)
                last = store.load_operation(event.operation_id)[-1]
        except SQLAlchemyError:  # a full drive takes no journal entry either
            return None
        if last.event_type in {"COMPLETED", "FAILED"}:
            _UNFINISHED.discard(event.operation_id)
            return last
    return None


def _left_of(last: DuplicateRecoveryEvent) -> tuple[str, ...]:
    details = cast(dict[str, object], last.payload["details"])
    return tuple(map(str, cast(list[object], details.get(PLAYLISTS_LEFT, []))))


def settle_playlist_restore(factory: SessionFactory, operation_id: str) -> str:
    """Finish one restore with playlists that broke off after its song was back. An empty answer:
    there is none, or it still waits."""

    store = DuplicateRecoveryEventStore(factory)
    for event in store.pending_playlist_changes():
        if event.operation_id == operation_id:
            try:
                _recover_pending_removal(event, store, factory)
            except SQLAlchemyError:
                return ""
            last = store.load_operation(operation_id)[-1]
            return str(last.payload["message"]) if last.event_type == "COMPLETED" else ""
    return ""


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
        left: tuple[Path, ...] = ()
        swaps: tuple[PlaylistSwap, ...]
        if not completed:
            proof.require_before_audio()
            if evidence is None:
                _discard_unrecorded_copies(proof, edits, event.operation_id)
                swaps = ()
            else:
                swaps = proof.swaps(evidence)
                left = _changed_elsewhere(swaps)
                if not all(
                    playlist_before_is_intact(swap) for swap in swaps if swap.edit.path not in left
                ):
                    raise CompanionFileError("A playlist changed before the removal finished.")
        else:
            proof.require_committed_audio()
            proof.require_successor(factory)
            swaps = proof.swaps(evidence)
            for edit in edits:
                require_playlist_backup(edit, playlist_backup(proof.playlist_folder, edit))
            # What a person saved since stays as it is.
            left = _changed_elsewhere(swaps)
            ours = tuple(swap for swap in swaps if swap.edit.path not in left)
            if not settle_review_playlist_swaps(ours, event.operation_id, commit=True):
                raise CompanionFileError("Playlist recovery could not prove the current file.")
            _project_recovered_removal(proof, factory)
        # Every playlist is settled, so its prepared copies are done with. They go before the last
        # entry: nothing looks for one afterwards, and it would stay beside the playlist.
        if not discard_prepared_playlist_swaps(swaps, event.operation_id):
            return
        if proof.restore:
            # Also the song's hidden copy: a stop can leave it half written.
            from beatneat.application.duplicate_recycle import restore_staging

            restore_staging(proof.source, event.operation_id).unlink(missing_ok=True)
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
            )
            + (f" {playlists_left_text(left)}" if left else ""),
            details=(
                {**proof.details, PLAYLISTS_LEFT: [str(path) for path in left]}
                if left
                else proof.details
            ),
        )
        _discard_rebuilt(proof)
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
            playlist_backup(proof.playlist_folder, edit),
            proof.changes,
            undo=proof.restore,
        )
    )
    if not discard_unrecorded_stages(copies, operation_id):
        raise CompanionFileError("An unverified removal stage needs attention.")


def _changed_elsewhere(swaps: Iterable[PlaylistSwap]) -> tuple[Path, ...]:
    """0.9.10: the playlists another program saved after the change was interrupted. Its version
    stays, and the verified audio settles without it: waiting for the exact earlier playlist would
    never end, and would block every later change of that playlist."""

    return tuple(swap.edit.path for swap in swaps if playlist_changed_elsewhere(swap))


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
            evidence=proof.details.get("prior_evidence"),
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
