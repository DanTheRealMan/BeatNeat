"""Publish and undo exact Plex sidecars without modifying any audio file."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from beatneat import platform_paths
from beatneat.application import filesystem_safety
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.filename_rename import (
    FilenameRenameError,
    _publish_without_replace,
    _remove_verified_source,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.path_readiness import PlannedPath, write_path_violations
from beatneat.application.plex_nfo_planning import (
    MAX_EXISTING_NFO_BYTES,
    NfoFileSnapshot,
    PlexNfoPlan,
    SidecarReadLimitError,
    plan_plex_nfo,
    read_sidecar_file,
    stream_sidecar,
)
from beatneat.application.sidecar_streams import require_safe_streams
from beatneat.application.streamed_payload import StreamedPayload, payload_identity
from beatneat.application.write_space import (
    UnfinishedCopy,
    drive_full,
    space_status,
    unfinished_copy,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_nfo_repository import PlexNfoEvent, PlexNfoEventStore, PlexNfoPhase
from beatneat.domain.path_limits import bounded_operation_name
from beatneat.filesystem import file_identity

_FILE_ERRORS = (CompanionFileError, FilenameRenameError, MetadataMutationError, OSError, ValueError)


class ReviewedSidecarPlan(Protocol):
    @property
    def target(self) -> Path: ...
    @property
    def backup_root(self) -> Path: ...
    @property
    def existing(self) -> NfoFileSnapshot | None: ...
    @property
    def target_key(self) -> str: ...
    @property
    def stage_prefix(self) -> str: ...

    def current_target(self) -> NfoFileSnapshot | None: ...
    def backup_path(self, operation_id: str, name: str) -> Path: ...
    def document(self) -> dict[str, object]: ...
    def serialize(self) -> str: ...


def active_backup_path(plan: ReviewedSidecarPlan, recorded: Path) -> Path:
    """Use only the admitted backup root. Keep the exact journal name below it.

    Resolve the root as a unit so a link below it cannot send us back to a
    second, old folder. File readers and writers reject linked components.
    """
    return platform_paths.managed_path(plan.backup_root) / recorded.relative_to(plan.backup_root)


def _stage_collision(error: Exception, stage: Path) -> bool:
    """A failed exclusive create proves that this writer never owned the file."""
    return isinstance(error, FileExistsError) and (
        error.filename is None or Path(os.fsdecode(error.filename)) == stage
    )


def _collision_message(stage: Path) -> str:
    return f"A file already exists at {stage}. It was left in place. Check Activity."


def _refusal(error: BaseException, target: Path) -> str | None:
    """0.9.9: why the system refused a change, in words; None when a fresh preview helps.

    A read-only file or folder gives the same plan at every preview, so "preview again" alone
    would never end. The caller has settled the operation: nothing changed."""

    cause: BaseException | None = error
    while cause is not None and not isinstance(cause, OSError):
        cause = cause.__cause__
    if cause is None or isinstance(cause, FileExistsError | FileNotFoundError):
        return None  # the files are other than they were previewed
    where = cause.filename
    folder = Path(os.fsdecode(where)).parent if isinstance(where, str | bytes) else target.parent
    if isinstance(cause, PermissionError):
        return (
            f"{target.name} was not changed. BeatNeat can't write in {folder}: the file or the "
            "folder is read-only, your account may not write there, or another program has the "
            "file open."
        )
    reason = cause.strerror or type(cause).__name__
    return f"{target.name} was not changed. {folder}: {reason}."


class SidecarSpaceError(CompanionFileError):
    """The journal confirmed the write was aborted. Keep its drive and byte counts."""


class ReviewedSidecarTransactions[Plan: ReviewedSidecarPlan]:
    """Publish verified sidecar bytes with one preview and exact backup, recovery and Undo."""

    def __init__(
        self,
        store: PlexNfoEventStore,
        *,
        deserialize: Callable[[str], Plan],
        require_current: Callable[[Plan], None],
        preview_again: str,
        label: str,
        accepts_event: Callable[[PlexNfoEvent], bool] | None = None,
        before_target_change: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self._deserialize = deserialize
        self._require_current = require_current
        self._preview_again = preview_again
        self._label = label
        self._accepts_event = accepts_event
        self._before_target_change = before_target_change

    def preview(
        self, plan: Plan, *, replace_existing: bool, max_path: int | None = None
    ) -> PlexNfoEvent:
        self.validate_preview(plan, replace_existing=replace_existing, max_path=max_path)
        return self.store.preview(plan.target_key, plan.serialize())

    def validate_preview(
        self, plan: Plan, *, replace_existing: bool, max_path: int | None = None
    ) -> None:
        """Check a plan before recording it alone or with the rest of a selection."""
        if plan.existing is not None:
            document = plan.document()
            identity = plan.existing.identity
            if (identity.size_bytes, identity.sha256_hex) == (
                document["size_bytes"],
                document["sha256"],
            ):
                raise CompanionFileError("This sidecar already contains the proposed bytes.")
            if not replace_existing:
                raise CompanionFileError(
                    f"An {self._label} already exists. "
                    "Open a replacement preview to review that file."
                )
            require_safe_streams(plan.target)
        self._require_current(plan)
        _require_paths(plan, "0" * 32, max_path)

    def execute(
        self,
        plan: Plan,
        confirmation_id: str,
        *,
        data: bytes | StreamedPayload,
        max_path: int | None = None,
    ) -> PlexNfoEvent:
        events = self.store.transaction(confirmation_id)
        if (
            len(events) != 1
            or events[0].phase != "PREVIEWED"
            or events[0].plan_document != plan.serialize()
        ):
            raise CompanionFileError(self._preview_again)
        document = plan.document()
        if payload_identity(data) != (
            document["size_bytes"],
            document["sha256"],
        ):
            raise CompanionFileError(self._preview_again)
        self._guard(plan)
        if plan.existing is not None:
            require_safe_streams(plan.target)
        self._require_current(plan)
        _require_paths(plan, confirmation_id, max_path)
        stage_path = _stage_path(plan, confirmation_id, "stage")
        if path_present(stage_path):
            raise CompanionFileError("The sidecar staging name is already occupied.")
        event = self._advance(events[0], "INTENT_RECORDED")
        saving = plan.existing is not None
        creation = _PlaylistStage() if plan.stage_prefix == "playlist-file" else None
        try:
            if plan.existing is not None:
                recorded = _original_backup(plan, event.operation_id)
                _copy_exact(plan.existing, active_backup_path(plan, recorded))
                saving = False
            staged = (
                _write_new(stage_path, data, creation=creation)
                if creation is not None
                else _write_new(stage_path, data)
            )
            event = self._advance(event, "PREPARED", {"stage": staged.document()})
            self._require_current(plan)
            if plan.existing is not None:
                _require_original_backup(plan, event.operation_id)
                if self._before_target_change is not None:
                    self._before_target_change()
                _retire(plan.existing, event.operation_id)
            if self._before_target_change is not None:
                self._before_target_change()
            _publish(plan, staged)
        except _FILE_ERRORS as exc:
            occupied = event.phase == "INTENT_RECORDED" and _stage_collision(exc, stage_path)
            unfinished = None
            if creation is not None and event.phase == "INTENT_RECORDED" and not occupied:
                unfinished = creation.proof(stage_path, data)
            receipt = self._settle(
                event,
                plan,
                events,
                occupied=stage_path if occupied else None,
                unfinished=unfinished,
            )
            if occupied:
                raise CompanionFileError(_collision_message(stage_path)) from exc
            if receipt.phase == "COMMITTED":
                return receipt
            if receipt.phase == "RECOVERY_REQUIRED":
                said = (
                    f"The {self._label} publication needs recovery. Review its receipt.",
                    unfinished_copy(exc),
                )
                raise CompanionFileError(" ".join(filter(None, said))) from exc
            if receipt.phase == "ABORTED" and drive_full(exc):
                if saving and plan.existing is not None:
                    folder = platform_paths.managed_path(plan.backup_root)
                    words = space_status(folder, _content(plan.existing)[0], backup=True, error=exc)
                else:
                    words = space_status(stage_path.parent, payload_identity(data)[0], error=exc)
                raise SidecarSpaceError(words) from exc
            refused = _refusal(exc, plan.target) if receipt.phase == "ABORTED" else None
            raise CompanionFileError(refused or self._preview_again) from exc

        receipt = self._settle(event, plan, events)
        if receipt.phase == "ABORTED":  # another program saved a playlist file over this one
            raise CompanionFileError(self._preview_again)
        if receipt.phase != "COMMITTED":
            raise CompanionFileError(
                f"The {self._label} publication needs recovery. Review its receipt."
            )
        return receipt

    def validate_undo(
        self, events: tuple[PlexNfoEvent, ...], *, max_path: int | None = None
    ) -> tuple[Plan, NfoFileSnapshot, NfoFileSnapshot | None]:
        """Inspect the exact receipt without authorizing any file change."""
        if not events or events[-1].phase not in {"COMMITTED", "UNDO_ABORTED"}:
            raise CompanionFileError(f"Select a committed {self._label} receipt to undo.")
        operation_id = events[-1].operation_id
        plan = self._deserialize(events[-1].plan_document)
        self._guard(plan)
        published = plan.current_target()
        if published is None or not _matches_publication(published, _published(events, plan)):
            raise CompanionFileError(f"The published {self._label} changed after the write.")
        require_safe_streams(plan.target)
        original = _require_original_backup(plan, operation_id)
        _require_paths(plan, operation_id, max_path, undo_index=events[-1].event_index + 1)
        return plan, published, original

    def undo(self, operation_id: str, *, max_path: int | None = None) -> PlexNfoEvent:
        events = self.store.transaction(operation_id)
        plan, published, original = self.validate_undo(events, max_path=max_path)
        event = self._advance(events[-1], "UNDO_INTENT")
        try:
            recorded = _undo_safety_path(plan, event)
            safety = _copy_exact(published, active_backup_path(plan, recorded))
            restore = (
                None
                if original is None
                else _restore_copy(plan, original, _undo_stage_path(plan, event))
            )
            event = self._advance(
                event,
                "UNDO_PREPARED",
                {
                    "safety": _at(safety, recorded).document(),
                    "restore": None if restore is None else restore.document(),
                },
            )
            _require_undo_safety(event, plan, published)
            if plan.current_target() != published:
                raise CompanionFileError(f"The published {self._label} changed before Undo.")
            if self._before_target_change is not None:
                self._before_target_change()
            _retire(published, operation_id)
            if restore is not None:
                if self._before_target_change is not None:
                    self._before_target_change()
                _publish(plan, restore)
        except _FILE_ERRORS as exc:
            stage = _undo_stage_path(plan, event)
            occupied = event.phase == "UNDO_INTENT" and _stage_collision(exc, stage)
            receipt = self._settle(event, plan, events, occupied=stage if occupied else None)
            if occupied:
                raise CompanionFileError(_collision_message(stage)) from exc
            if receipt.phase == "UNDONE":
                return receipt
            if receipt.phase == "RECOVERY_REQUIRED":
                said = (
                    f"{self._label} Undo needs recovery. Review its receipt.",
                    unfinished_copy(exc),
                )
                raise CompanionFileError(" ".join(filter(None, said))) from exc
            stopped = f"{self._label} Undo stopped before the sidecar changed."
            refused = _refusal(exc, plan.target) if receipt.phase == "UNDO_ABORTED" else None
            raise CompanionFileError(
                " ".join(filter(None, (stopped, refused, unfinished_copy(exc))))
            ) from exc

        receipt = self._settle(event, plan, events)
        if receipt.phase == "UNDO_ABORTED":  # another program saved a playlist file over this one
            raise CompanionFileError(f"The published {self._label} changed before Undo.")
        if receipt.phase != "UNDONE":
            raise CompanionFileError(f"{self._label} Undo needs recovery. Review its receipt.")
        return receipt

    def committed_plan(self, operation_id: str) -> Plan:
        """Return retained receipt evidence only while the exact written file is present."""

        events = self.store.transaction(operation_id)
        if not events or events[-1].phase not in {"COMMITTED", "UNDO_ABORTED"}:
            raise CompanionFileError(f"Select a committed {self._label} receipt to check.")
        plan = self._deserialize(events[-1].plan_document)
        if not _matches_publication(plan.current_target(), _published(events, plan)):
            raise CompanionFileError(f"The written {self._label} changed after the write.")
        return plan

    def recover_pending(self) -> int:
        """Reconcile open intents at startup, under the database writer lease."""

        pending = tuple(
            event
            for event in self.store.pending()
            if self._accepts_event is None or self._accepts_event(event)
        )
        for event in pending:
            self.recover_event(event)
        return len(pending)

    def _guard(self, plan: Plan) -> None:
        from beatneat.application.pending_file_recovery import guard_file_paths

        guard_file_paths(self.store.session_factory, (plan.target,), CompanionFileError)

    def recovery_paths(self, event: PlexNfoEvent) -> list[Path]:
        return _recovery_paths(self._deserialize(event.plan_document), event)

    def conflict_plan(self, event: PlexNfoEvent) -> Plan:
        """Bind settlement to the local plan that actually ended in a conflict."""
        if event.phase != "RECOVERY_REQUIRED" or (
            self._accepts_event is not None and not self._accepts_event(event)
        ):
            raise ValueError("Choose an unresolved local sidecar in Activity.")
        plan = self._deserialize(event.plan_document)
        if plan.target_key != event.target_key:
            raise ValueError("The sidecar no longer matches this receipt.")
        return plan

    def _wait(self, event: PlexNfoEvent, plan: Plan) -> PlexNfoEvent:
        family = self.store.recovery_family
        if family is None:
            # Playlist recovery reads its own pending heads on the next start.
            return event
        availability.defer(
            self.store.session_factory,
            family,
            event.operation_id,
            event.sequence,
            _recovery_paths(plan, event),
        )
        return event

    def recover_event(self, event: PlexNfoEvent, *, deadline: float | None = None) -> PlexNfoEvent:
        """An unavailable drive supplies no evidence about the result of a publication."""
        if self._accepts_event is not None and not self._accepts_event(event):
            raise CompanionFileError("This entry is not a local sidecar change.")
        past = self.store.transaction(event.operation_id)
        if (
            not past
            or past[-1] != event
            or event.phase not in {"INTENT_RECORDED", "PREPARED", "UNDO_INTENT", "UNDO_PREPARED"}
        ):
            raise CompanionFileError("This sidecar operation is no longer waiting.")
        try:
            plan = self._deserialize(event.plan_document)
        except CompanionFileError:
            return self._advance(event, "RECOVERY_REQUIRED")
        # A new file can reach PREPARED without creating a backup folder. Only
        # probe a root which the operation must already have used successfully.
        folders = [plan.target.parent]
        if event.phase == "UNDO_PREPARED" or (
            plan.existing is not None and event.phase != "INTENT_RECORDED"
        ):
            folders.append(platform_paths.managed_path(plan.backup_root))
        if not availability.accessible(
            _recovery_paths(plan, event), folders=folders, deadline=deadline
        ):
            return self._wait(event, plan)
        with availability.checking_files():
            return self._settle(event, plan, past)

    def _advance(
        self, event: PlexNfoEvent, phase: PlexNfoPhase, details: dict[str, object] | None = None
    ) -> PlexNfoEvent:
        try:
            return self.store.advance(event, phase, details)
        except ValueError as exc:
            raise CompanionFileError(str(exc)) from exc

    def _settle(
        self,
        event: PlexNfoEvent,
        plan: Plan,
        past: tuple[PlexNfoEvent, ...],
        *,
        occupied: Path | None = None,
        unfinished: NfoFileSnapshot | None = None,
    ) -> PlexNfoEvent:
        details: dict[str, object] = {"kept_stage": str(occupied)} if occupied else {}
        try:
            if event.phase in {"INTENT_RECORDED", "PREPARED"}:
                phase: PlexNfoPhase = _settle_write(event, plan, details)
            elif event.phase in {"UNDO_INTENT", "UNDO_PREPARED"}:
                phase = _settle_undo(event, plan, published=_published(past, plan))
            else:
                raise CompanionFileError("The NFO intent could not be located.")
        except (*_FILE_ERRORS, availability.RecoveryUnavailable) as error:
            # A deferred intent would lose the evidence of a live collision.
            if occupied is None and availability.unavailable(error):
                return self._wait(event, plan)
            phase = "RECOVERY_REQUIRED"
        if phase == "RECOVERY_REQUIRED":
            try:
                phase = self._other_version(event, plan, past, details) or phase
            except availability.RecoveryUnavailable:
                return self._wait(event, plan)
        if phase == "ABORTED" and unfinished is not None:
            details["unfinished_stage"] = unfinished.document()
        return self._advance(event, phase, details)

    def _other_version(
        self,
        event: PlexNfoEvent,
        plan: Plan,
        past: tuple[PlexNfoEvent, ...],
        details: dict[str, object],
    ) -> PlexNfoPhase | None:
        """The end of a change that another program's version of the file made pointless. None: it
        needs a person (all sidecars but playlist files)."""

        return None


class PlexNfoTransactions(ReviewedSidecarTransactions[PlexNfoPlan]):
    """Use the reviewed sidecar transaction for NFOs."""

    def __init__(self, factory: SessionFactory) -> None:
        super().__init__(
            PlexNfoEventStore(factory),
            deserialize=PlexNfoPlan.deserialize,
            require_current=self._require_nfo_current,
            preview_again="Preview this NFO again to confirm the current files.",
            label="NFO",
        )
        self._factory = factory

    def execute(
        self,
        plan: PlexNfoPlan,
        confirmation_id: str,
        *,
        data: bytes | StreamedPayload | None = None,
        max_path: int | None = None,
    ) -> PlexNfoEvent:
        return super().execute(
            plan, confirmation_id, data=plan.payload.to_bytes(), max_path=max_path
        )

    def _require_nfo_current(self, plan: PlexNfoPlan) -> None:
        fresh = plan_plex_nfo(
            self._factory, plan.owner.path, plan.library_root, plan.backup_root, plan.kind
        )
        if fresh != plan:
            raise CompanionFileError(self._preview_again)


def _recovery_paths(plan: ReviewedSidecarPlan, event: PlexNfoEvent) -> list[Path]:
    paths = [plan.target, active_backup_path(plan, _original_backup(plan, event.operation_id))]
    if event.phase in {"UNDO_INTENT", "UNDO_PREPARED"}:
        paths.append(active_backup_path(plan, _undo_safety_path(plan, event)))
        paths.append(_undo_stage_path(plan, event))
    else:
        paths.append(_stage_path(plan, event.operation_id, "stage"))
    return paths


def _settle_write(
    event: PlexNfoEvent, plan: ReviewedSidecarPlan, details: dict[str, object]
) -> Literal["COMMITTED", "ABORTED", "RECOVERY_REQUIRED"]:
    operation_id = event.operation_id
    stage_path = _stage_path(plan, operation_id, "stage")
    if event.phase == "INTENT_RECORDED":
        # No publication was allowed before PREPARED. Never infer ownership from
        # the staging name alone, even when the old sidecar is still intact.
        if plan.current_target() != plan.existing:
            return "RECOVERY_REQUIRED"
        _release_unrecorded_stage(plan, operation_id, details)
        return "ABORTED" if plan.current_target() == plan.existing else "RECOVERY_REQUIRED"

    current = plan.current_target()
    staged = _proof(event, "stage", stage_path)
    if current == _at(staged, plan.target):
        _require_original_backup(plan, operation_id)
        _discard_exact_stage(staged, operation_id)
        return "COMMITTED"
    if current is None and plan.existing is not None:
        original = _require_original_backup(plan, operation_id)
        if original is None:
            return "RECOVERY_REQUIRED"
        # A second interruption can leave all or part of a rollback copy here. There is
        # no journal proof for it. Leave it untouched and stage a fresh verified copy.
        # Each fallback marker fits the same path budget as "rollback".
        for attempt in range(32):
            marker = "rollback" if not attempt else f"retry-{attempt:02d}"
            restore_path = _stage_path(plan, operation_id, marker)
            if not path_present(restore_path):
                break
        else:
            return "RECOVERY_REQUIRED"
        restored = _restore_copy(plan, original, restore_path)
        _publish(plan, restored)
        if plan.current_target() != _at(restored, plan.target):
            return "RECOVERY_REQUIRED"
        _discard_exact_stage(restored, operation_id)
    elif current != plan.existing and (
        current is None or plan.existing is None or _content(current) != _content(plan.existing)
    ):
        return "RECOVERY_REQUIRED"
    if plan.stage_prefix != "playlist-file":
        _discard_exact_stage(staged, operation_id)
    return "ABORTED"


def _release_unrecorded_stage(
    plan: ReviewedSidecarPlan, operation_id: str, details: dict[str, object]
) -> None:
    """Remove a complete copy that the change had made before it recorded it. Any other file at
    that name stays, and the entry names it."""

    # A playlist stage can have another owner even when its bytes match the plan.
    # Its cleanup runs after the terminal event and needs a recorded file ID.
    if plan.stage_prefix == "playlist-file":
        return
    stage_path = _stage_path(plan, operation_id, "stage")
    if "kept_stage" in details or not path_present(stage_path):
        return
    expected = plan.document()
    size = expected["size_bytes"]
    if type(size) is not int or size < 1:
        raise CompanionFileError("Invalid planned sidecar length.")
    try:
        stage = stream_sidecar(stage_path, maximum_bytes=size)
    except SidecarReadLimitError:
        details["kept_stage"] = str(stage_path)
    else:
        if _content(stage) == (size, expected["sha256"]):
            _discard_exact_stage(stage, operation_id)
        else:
            details["kept_stage"] = str(stage_path)


def _matches_publication(current: NfoFileSnapshot | None, published: NfoFileSnapshot) -> bool:
    """Undo of a newer change may have restored these bytes in a different file. Linux can give
    that file the number of the first one, so the number and the time say nothing here.

    Only match the receipt this way. Copy and retire the freshly checked object
    by its exact identity, so another replacement during Undo still stops it.
    """
    return (
        current is not None
        and current.identity.path == published.identity.path
        and _content(current) == _content(published)
    )


def _settle_undo(
    event: PlexNfoEvent, plan: ReviewedSidecarPlan, *, published: NfoFileSnapshot
) -> Literal["UNDONE", "UNDO_ABORTED", "RECOVERY_REQUIRED"]:
    current = plan.current_target()
    restore_path = _undo_stage_path(plan, event)
    if event.phase == "UNDO_INTENT":
        if not _matches_publication(current, published):
            return "RECOVERY_REQUIRED"
        # No retirement until UNDO_PREPARED. Verify both sides of a retry and leave any
        # unproved stage alone. The next Undo has its own event index and staging name.
        _require_original_backup(plan, event.operation_id)
        return "UNDO_ABORTED"

    _require_undo_safety(event, plan, published)
    restore = None if plan.existing is None else _proof(event, "restore", restore_path)
    if _matches_publication(current, published):
        if restore is not None and plan.stage_prefix != "playlist-file":
            _discard_exact_stage(restore, event.operation_id)
        return "UNDO_ABORTED"
    if restore is None:
        return "UNDONE" if current is None else "RECOVERY_REQUIRED"
    if current is None:
        _publish(plan, restore)
        current = plan.current_target()
    if current != _at(restore, plan.target):
        return "RECOVERY_REQUIRED"
    _discard_exact_stage(restore, event.operation_id)
    return "UNDONE"


def _published(events: tuple[PlexNfoEvent, ...], plan: ReviewedSidecarPlan) -> NfoFileSnapshot:
    for event in events:
        if event.phase == "PREPARED":
            stage_path = _stage_path(plan, event.operation_id, "stage")
            return _at(_proof(event, "stage", stage_path), plan.target)
    raise CompanionFileError("The NFO receipt has no published file proof.")


def _proof(event: PlexNfoEvent, key: str, expected_path: Path) -> NfoFileSnapshot:
    proof = NfoFileSnapshot.from_document(event.details.get(key))
    if proof.identity.path != expected_path:
        raise CompanionFileError("The NFO receipt's file proof is incomplete.")
    return proof


def _publish(plan: ReviewedSidecarPlan, staged: NfoFileSnapshot) -> None:
    if plan.current_target() is not None:
        raise CompanionFileError("A sidecar already exists at the destination.")
    if _snapshot(staged) != staged:
        raise CompanionFileError("The staged sidecar changed before publication.")
    _publish_without_replace(staged.identity.path, plan.target)


def _retire(expected: NfoFileSnapshot, operation_id: str) -> None:
    identity = expected.identity
    if _snapshot(expected) != expected:
        raise CompanionFileError("The exact sidecar changed before it could be retired.")
    observed = identity.path.lstat()
    if (observed.st_dev, observed.st_ino) != (expected.device, expected.inode):
        raise CompanionFileError("The exact sidecar changed before it could be retired.")
    _remove_verified_source(
        identity.path, identity, observed, operation_id=operation_id, protect_streams=True
    )


def _discard_exact_stage(staged: NfoFileSnapshot, operation_id: str) -> None:
    if path_present(staged.identity.path):
        _retire(staged, operation_id)


def _restore_copy(
    plan: ReviewedSidecarPlan, source: NfoFileSnapshot, destination: Path
) -> NfoFileSnapshot:
    attributes = plan.document().get("original_attributes", 0)
    if type(attributes) is not int:
        raise CompanionFileError("The original picture attributes are invalid.")
    if attributes:
        return _copy_exact(source, destination, attributes=attributes)
    return _copy_exact(source, destination)


def _copy_exact(
    source: NfoFileSnapshot, destination: Path, *, attributes: int = 0
) -> NfoFileSnapshot:
    # Keep the verified bytes for small sidecars and avoid opening them twice.
    # Larger files are verified again while streaming into the exclusive copy.
    data: bytes | NfoFileSnapshot
    if source.identity.size_bytes <= MAX_EXISTING_NFO_BYTES:
        current, data = _read_exact(source)
    else:
        current, data = _snapshot(source), source
    if current != source:
        raise CompanionFileError("The exact sidecar changed before it could be saved.")
    _assert_no_reparse_components(destination.parent)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if attributes:
        return _write_new(destination, data, attributes=attributes)
    return _write_new(destination, data)


def _snapshot(expected: NfoFileSnapshot) -> NfoFileSnapshot:
    return stream_sidecar(expected.identity.path, maximum_bytes=expected.identity.size_bytes)


def _read_exact(expected: NfoFileSnapshot) -> tuple[NfoFileSnapshot, bytes]:
    return read_sidecar_file(expected.identity.path, maximum_bytes=expected.identity.size_bytes)


def _only_ours(fd: int, path: Path) -> os.stat_result | None:
    """The new file's number where it proves which file this is, or None.

    Another program can take the name away and make a file of its own there. On NTFS and on the
    usual Linux drives that file never has the number of ours. FAT can give it the same one, a
    share gets its numbers from the server, and a Windows folder in a container can make them from
    the name. Every other drive counts as unproven, too.
    """
    try:
        facts = file_identity.handle_facts(fd, path)
        proven = facts.stable_id and not facts.volume.remote
        return os.fstat(fd) if proven and file_identity.supported(facts.volume) else None
    except OSError:
        return None


@contextmanager
def _exclusive_copy(path: Path) -> Iterator[BinaryIO]:
    """A full drive can leave an empty file before there is any content to prove ownership."""
    with path.open("xb") as stream:
        try:
            yield stream
        except OSError as error:
            if not drive_full(error):
                raise
            created = _only_ours(stream.fileno(), path)
            # Windows needs the writer closed first. A failed flush can fail again on close.
            # Elsewhere the open file keeps its number from going to another one.
            if os.name == "nt":
                with suppress(OSError):
                    stream.close()
            if created is not None:
                with suppress(OSError):
                    filesystem_safety.remove_verified_file_by_handle(
                        path,
                        lambda fd: (
                            os.path.samestat(created, os.fstat(fd)) and os.fstat(fd).st_size == 0
                        ),
                    )
            try:
                left = path_present(path)
            except OSError:
                left = True  # the drive no longer answers, so the file may still be there
            if left:
                raise UnfinishedCopy(path, error) from error
            raise


@dataclass
class _PlaylistStage:
    """Keep the exclusive writer's file number even if the write fails before PREPARED."""

    created: os.stat_result | None = None

    def proof(self, path: Path, data: bytes | StreamedPayload) -> NfoFileSnapshot | None:
        if self.created is None:
            return None
        try:
            info = path.lstat()
            if info.st_nlink != 1 or not os.path.samestat(self.created, info):
                return None
            size, digest = payload_identity(data)
            stage = stream_sidecar(path, maximum_bytes=size)
            if (stage.device, stage.inode) != (self.created.st_dev, self.created.st_ino):
                return None
            # A full drive can stop in the middle of a chunk. Check precisely the prefix
            # that reached disk, without loading a large export into memory.
            remaining = stage.identity.size_bytes
            if remaining < size:
                prefix = hashlib.sha256()
                for part in data.chunks() if isinstance(data, StreamedPayload) else (data,):
                    prefix.update(part[:remaining])
                    remaining -= min(len(part), remaining)
                    if not remaining:
                        break
                if remaining:
                    return None
                digest = prefix.hexdigest()
            return stage if stage.identity.sha256_hex == digest else None
        except _FILE_ERRORS:
            return None


def _write_new(
    path: Path,
    data: bytes | StreamedPayload | NfoFileSnapshot,
    *,
    attributes: int = 0,
    creation: _PlaylistStage | None = None,
) -> NfoFileSnapshot:
    _assert_no_reparse_components(path)
    with _exclusive_copy(path) as stream:
        if creation is not None:
            creation.created = _only_ours(stream.fileno(), path)
        if isinstance(data, NfoFileSnapshot):
            expected = _content(data)
            current = stream_sidecar(
                data.identity.path, maximum_bytes=expected[0], consume=stream.write
            )
            if current != data:
                raise CompanionFileError("The exact sidecar changed before it could be saved.")
        else:
            expected = payload_identity(data)
            if isinstance(data, StreamedPayload):
                stream.writelines(data.chunks())
            else:
                stream.write(data)
        stream.flush()
        if attributes:
            from beatneat.application.filesystem_safety import restore_windows_picture_attributes

            restore_windows_picture_attributes(stream.fileno(), attributes)
        os.fsync(stream.fileno())
        written = os.fstat(stream.fileno())
    checked = stream_sidecar(path, maximum_bytes=expected[0])
    if _content(checked) != expected or (checked.device, checked.inode) != (
        written.st_dev,
        written.st_ino,
    ):
        raise CompanionFileError("The saved copy could not be verified.")
    return checked


def _require_original_backup(
    plan: ReviewedSidecarPlan, operation_id: str
) -> NfoFileSnapshot | None:
    if plan.existing is None:
        return None
    try:
        backup = stream_sidecar(
            active_backup_path(plan, _original_backup(plan, operation_id)),
            maximum_bytes=plan.existing.identity.size_bytes,
        )
        if _content(backup) == _content(plan.existing):
            return backup
    except _FILE_ERRORS as exc:
        raise CompanionFileError(
            "The recovery copy of the old file could not be verified."
        ) from exc
    raise CompanionFileError("The recovery copy of the old file could not be verified.")


def _require_undo_safety(
    event: PlexNfoEvent, plan: ReviewedSidecarPlan, published: NfoFileSnapshot
) -> None:
    recorded = _undo_safety_path(plan, event)
    expected = _at(_proof(event, "safety", recorded), active_backup_path(plan, recorded))
    if _snapshot(expected) != expected or _content(expected) != _content(published):
        raise CompanionFileError("The recovery copy for Undo could not be verified.")
    _require_original_backup(plan, event.operation_id)


def _content(snapshot: NfoFileSnapshot) -> tuple[int, str]:
    return snapshot.identity.size_bytes, snapshot.identity.sha256_hex


def _at(snapshot: NfoFileSnapshot, path: Path) -> NfoFileSnapshot:
    return replace(snapshot, identity=replace(snapshot.identity, path=path))


def _stage_path(plan: ReviewedSidecarPlan, operation_id: str, marker: str) -> Path:
    return plan.target.parent / bounded_operation_name(
        stem=plan.target.stem,
        token=operation_id,
        marker=f"{plan.stage_prefix}-{marker}",
        parent=plan.target.parent,
    )


def _original_backup(plan: ReviewedSidecarPlan, operation_id: str) -> Path:
    return plan.backup_path(operation_id, "original")


def _undo_index(event: PlexNfoEvent) -> int:
    return event.event_index - 1 if event.phase == "UNDO_PREPARED" else event.event_index


def _undo_safety_path(plan: ReviewedSidecarPlan, event: PlexNfoEvent) -> Path:
    return plan.backup_path(event.operation_id, f"undo-{_undo_index(event)}")


def _undo_stage_path(plan: ReviewedSidecarPlan, event: PlexNfoEvent) -> Path:
    return _stage_path(plan, event.operation_id, f"restore-{_undo_index(event)}")


def _require_paths(
    plan: ReviewedSidecarPlan, operation_id: str, max_path: int | None, *, undo_index: int = 5
) -> None:
    original = active_backup_path(plan, _original_backup(plan, operation_id))
    fields = (
        PlannedPath("sidecar", plan.target),
        PlannedPath("staging file", _stage_path(plan, operation_id, "stage")),
        PlannedPath("rollback file", _stage_path(plan, operation_id, "rollback")),
        PlannedPath("restore file", _stage_path(plan, operation_id, f"restore-{undo_index}")),
        PlannedPath("recovery folder", original.parent, directory=True),
        PlannedPath("original backup", original),
        PlannedPath(
            "Undo recovery copy",
            active_backup_path(plan, plan.backup_path(operation_id, f"undo-{undo_index}")),
        ),
    )
    if violations := write_path_violations(fields, max_path=max_path):
        raise CompanionFileError(f"The NFO {violations[0].role} exceeds the supported path length.")
