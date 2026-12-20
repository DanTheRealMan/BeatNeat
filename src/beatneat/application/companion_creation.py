"""Journal exact companion creation beside an authorized media transaction."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

from beatneat import platform_paths
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import (
    CompanionFileError,
    folder_paths,
    path_present,
    same_stem_media,
)
from beatneat.application.filename_rename import (
    FilenameRenameError,
    _publish_without_replace,
    _remove_verified_source,
    _verified_copy,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_file_identity,
    capture_source_identity,
)
from beatneat.application.mutation_plan import PathIdentity, SourceIdentity
from beatneat.application.pending_file_recovery import guard_file_paths
from beatneat.audio.media import is_supported_media_path
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.companion_creation_repository import (
    CompanionCreationEvent,
    CompanionCreationEventStore,
    CompanionEventType,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.domain.folder_art import PLEX_IMAGE_SUFFIXES
from beatneat.domain.lyrics import MAX_LYRIC_CHARACTERS, timed_lyric_text
from beatneat.domain.path_limits import bounded_operation_name

type CompanionKind = Literal["lyrics", "cover_front", "cover_back", "cover_disc"]

_MAX_IMAGE_BYTES = 25_000_000
_COMMITTED = frozenset({"FILESYSTEM_COMMITTED", "COMMITTED", "RECOVERED_COMMITTED"})
_UNWRITTEN = frozenset({None, "ABORTED", "ROLLED_BACK", "RECOVERED_NOT_PROMOTED"})
_CHECK_ERRORS = (
    OSError,
    CompanionFileError,
    FilenameRenameError,
    MetadataMutationError,
    ValueError,
)


@dataclass(frozen=True, slots=True)
class CompanionCreationPlan:
    kind: CompanionKind
    owner: Path
    target: Path
    library_root: Path
    backup_root: Path
    authority: str
    size_bytes: int
    sha256: str

    def __post_init__(self) -> None:
        if (
            any(
                not path.is_absolute() or ".." in path.parts
                for path in (self.owner, self.target, self.library_root, self.backup_root)
            )
            or not is_supported_media_path(self.owner)
            or not self.owner.is_relative_to(self.library_root)
            or self.owner.parent != self.target.parent
            or self.backup_root.is_relative_to(self.library_root)
            or self.library_root.is_relative_to(self.backup_root)
            or not re.fullmatch(r"[0-9a-f]{64}", self.sha256)
            or type(self.size_bytes) is not int
        ):
            raise CompanionFileError("The companion creation plan is incomplete.")
        if self.kind == "lyrics":
            if (
                re.fullmatch(r"[0-9a-f]{64}", self.authority)
                and 1 <= self.size_bytes <= MAX_LYRIC_CHARACTERS * 4
                and self.target == self.owner.with_suffix(".lrc")
            ):
                return
        elif (
            self.kind in {"cover_front", "cover_back", "cover_disc"}
            and re.fullmatch(r"[0-9a-f-]{36}", self.authority)
            and 1 <= self.size_bytes <= _MAX_IMAGE_BYTES
            and self.target.suffix.casefold() in {".jpg", ".jpeg", ".png"}
            and (
                (self.kind == "cover_front" and self.target.stem in {"Folder", "cover"})
                or (self.kind == "cover_back" and self.target.stem == "back")
                or (
                    self.kind == "cover_disc"
                    and re.fullmatch(r"disc(?:[1-9][0-9]{0,2})?", self.target.stem)
                )
            )
        ):
            return
        raise CompanionFileError("The companion file name or review authority is invalid.")

    @property
    def plan_id(self) -> str:
        return hashlib.sha256(_json(self._fields()).encode()).hexdigest()

    def serialize(self) -> str:
        return _json({**self._fields(), "plan_id": self.plan_id})

    def _fields(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "owner": str(self.owner),
            "target": str(self.target),
            "library_root": str(self.library_root),
            "backup_root": str(self.backup_root),
            "authority": self.authority,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }


def check_unoccupied(plan: CompanionCreationPlan) -> None:
    """Check the exact target and any other supported image with that role name."""

    if path_present(plan.target):
        raise CompanionFileError(f"A companion file already exists at {plan.target.name}.")
    _check_companion_neighbors(plan)


def _check_companion_neighbors(plan: CompanionCreationPlan) -> None:
    siblings = folder_paths(plan.target.parent)
    if plan.kind == "lyrics":
        if same_stem_media(siblings, plan.owner):
            raise CompanionFileError("Another audio file uses the same lyrics file name.")
        return
    variant = next(
        (
            path
            for path in siblings
            if path.name != plan.target.name
            and path.stem.casefold() == plan.target.stem.casefold()
            and path.suffix.casefold() in PLEX_IMAGE_SUFFIXES
        ),
        None,
    )
    if variant is not None:
        raise CompanionFileError(f"A companion file already exists at {variant.name}.")


def lyrics_creation_plan(
    *, owner: Path, library_root: Path, backup_root: Path, authority: str, text: str
) -> CompanionCreationPlan:
    if timed_lyric_text(text) is None:
        raise CompanionFileError("The reviewed lyrics have invalid time stamps.")
    data = text.encode()
    return CompanionCreationPlan(
        "lyrics",
        owner,
        owner.with_suffix(".lrc"),
        library_root,
        backup_root,
        authority,
        len(data),
        hashlib.sha256(data).hexdigest(),
    )


class CompanionCreationService:
    def __init__(self, session_factory: SessionFactory) -> None:
        self.store = CompanionCreationEventStore(session_factory)
        self._file_events = FileTransactionEventStore(session_factory)
        self._artwork_events = ArtworkTransactionEventStore(session_factory)

    def publish(
        self,
        plan: CompanionCreationPlan,
        *,
        data: bytes,
        owner: SourceIdentity,
        parent_operation_id: str,
    ) -> CompanionCreationEvent:
        if (len(data), hashlib.sha256(data).hexdigest()) != (plan.size_bytes, plan.sha256):
            raise CompanionFileError("The companion bytes differ from their reviewed preview.")
        if owner.path != plan.owner or capture_source_identity(plan.owner) != owner:
            raise CompanionFileError("The track changed since the companion preview.")
        guard_file_paths(self.store.session_factory, (plan.target,), CompanionFileError)
        check_unoccupied(plan)
        operation_id = uuid4().hex
        event = self.store.append(
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            event_type="INTENT_RECORDED",
            plan_document=plan.serialize(),
        )
        staged = _stage_path(plan, operation_id)
        try:
            _assert_no_reparse_components(staged)
            with staged.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            _, attributes = _verified_stat(staged, plan)
            proof: dict[str, object] = {"device": attributes.st_dev, "inode": attributes.st_ino}
            event = self._next(event, "PREPARED", proof)
            check_unoccupied(plan)
            if capture_source_identity(plan.owner) != owner:
                raise CompanionFileError("The reviewed track changed before the companion write.")
            _publish_without_replace(staged, plan.target)
            _verified_stat(plan.target, plan, proof)
            _check_companion_neighbors(plan)
            return self._next(event, "PUBLISHED", proof)
        except _CHECK_ERRORS as exc:
            self._settle_publish(event)
            if isinstance(exc, CompanionFileError):
                raise
            if path_present(plan.target):
                raise CompanionFileError(
                    "A companion file already exists at the destination."
                ) from exc
            raise CompanionFileError("The reviewed companion could not be created safely.") from exc

    def finish(self, event: CompanionCreationEvent) -> None:
        self._settle_publish(event)

    def verify_published(self, event: CompanionCreationEvent) -> None:
        plan = _plan(event)
        _verified_stat(plan.target, plan, event.details)
        _check_companion_neighbors(plan)

    def require_committed(self, operation_id: str) -> None:
        if self.store.load(operation_id)[-1].event_type != "COMMITTED":
            raise CompanionFileError("The companion needs recovery before the batch can commit.")

    def recover_parent(self, parent_operation_id: str) -> None:
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        for event in latest.values():
            if event.event_type == "UNDO_INTENT":
                self._settle_undo(event)
            elif event.event_type in {"INTENT_RECORDED", "PREPARED", "PUBLISHED"}:
                self._settle_publish(event)

    def require_parent_committed(self, parent_operation_id: str) -> None:
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        for event in latest.values():
            if event.event_type != "COMMITTED":
                raise CompanionFileError("A companion still needs recovery after Apply.")
            _verified_stat(_plan(event).target, _plan(event), self._published_proof(event))

    def require_parent_undo_layout(self, parent_operation_id: str) -> None:
        """Verify every created companion before a batch changes any of its files."""
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        for event in latest.values():
            if event.event_type in {"COMMITTED", "UNDO_ABORTED"}:
                _verified_stat(_plan(event).target, _plan(event), self._published_proof(event))
            elif event.event_type not in {"ABORTED", "UNDONE"}:
                raise CompanionFileError("Resolve the companion's recovery before Undo.")

    def require_parent_undone(self, parent_operation_id: str) -> None:
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        if any(event.event_type not in {"ABORTED", "UNDONE"} for event in latest.values()):
            raise CompanionFileError("A companion still needs recovery after Undo.")

    def undo_paths(self, parent_operation_id: str) -> tuple[Path, ...]:
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        return tuple(
            _plan(event).target
            for event in latest.values()
            if event.event_type in {"PREPARED", "PUBLISHED", "COMMITTED", "UNDO_ABORTED"}
        )

    def prepare_parent_undo(
        self, parent_operation_id: str, undo_operation_id: str
    ) -> tuple[CompanionCreationEvent, ...]:
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        for event in latest.values():
            if event.event_type in {"INTENT_RECORDED", "PREPARED", "PUBLISHED"}:
                self._settle_publish(event)
        latest = {event.operation_id: event for event in self.store.for_parent(parent_operation_id)}
        if any(
            event.event_type in {"RECOVERY_REQUIRED", "UNDO_INTENT"} for event in latest.values()
        ):
            raise CompanionFileError("Resolve the companion's recovery before Undo.")
        active = tuple(
            event for event in latest.values() if event.event_type in {"COMMITTED", "UNDO_ABORTED"}
        )
        for event in active:
            _verified_stat(_plan(event).target, _plan(event), self._published_proof(event))
        prepared: list[CompanionCreationEvent] = []
        try:
            for event in active:
                undo = self._next(event, "UNDO_INTENT", {"parent_undo": undo_operation_id})
                prepared.append(undo)
                self._backup_target(undo, undo_operation_id)
        except _CHECK_ERRORS:
            for undo in prepared:
                self._next(undo, "UNDO_ABORTED")
            raise
        return tuple(prepared)

    def finish_parent_undo(self, items: tuple[CompanionCreationEvent, ...]) -> None:
        for event in items:
            self._settle_undo(event)

    def recover_pending(self) -> int:
        pending = self.store.pending()
        for event in pending:
            if not availability.drives_answer(event.plan_document, event.details):
                continue  # 0.8.67: judged when every drive it names is there
            if event.event_type == "UNDO_INTENT":
                self._settle_undo(event)
            else:
                self._settle_publish(event)
        return len(pending)

    def _settle_publish(self, event: CompanionCreationEvent) -> None:
        plan = _plan(event)
        staged = _stage_path(plan, event.operation_id)
        if event.event_type == "INTENT_RECORDED":
            self._next(event, "ABORTED")
            return
        try:
            if event.event_type == "PREPARED":
                if not _owns_path(plan.target, event.details):
                    if _owns_path(staged, event.details):
                        identity, status = _verified_stat(staged, plan, event.details)
                        _remove_verified_source(
                            staged, identity, status, operation_id=event.operation_id
                        )
                    self._next(event, "ABORTED")
                    return
                event = self._next(event, "PUBLISHED", event.details)
            parent = self._parent_phase(plan, event.parent_operation_id)
            if parent in _COMMITTED:
                _verified_stat(plan.target, plan, event.details)
                self._next(event, "COMMITTED")
            elif parent in _UNWRITTEN:
                backup = self._backup_target(event, event.operation_id)
                self._retire_target(event, backup)
                self._next(event, "ABORTED")
        except _CHECK_ERRORS:
            self._next(event, "RECOVERY_REQUIRED")

    def _settle_undo(self, event: CompanionCreationEvent) -> None:
        plan = _plan(event)
        undo = event.details.get("parent_undo")
        if not isinstance(undo, str) or re.fullmatch(r"[0-9a-f]{32}", undo) is None:
            self._next(event, "RECOVERY_REQUIRED")
            return
        phase = self._parent_phase(plan, undo)
        if phase in _COMMITTED:
            try:
                backup = _recovery_path(plan, event.operation_id, undo)
                _verified_stat(backup, plan)
                if path_present(plan.target):
                    self._retire_target(event, backup)
                self._next(event, "UNDONE")
            except _CHECK_ERRORS:
                self._next(event, "RECOVERY_REQUIRED")
        elif phase in _UNWRITTEN:
            self._next(event, "UNDO_ABORTED")

    def _backup_target(self, event: CompanionCreationEvent, token: str) -> Path:
        plan = _plan(event)
        identity, _ = _verified_stat(plan.target, plan, self._published_proof(event))
        backup = _recovery_path(plan, event.operation_id, token)
        if not path_present(backup):
            _verified_copy(plan.target, backup, identity)
        _verified_stat(backup, plan)
        return backup

    def _retire_target(self, event: CompanionCreationEvent, backup: Path) -> None:
        plan = _plan(event)
        _verified_stat(backup, plan)
        identity, status = _verified_stat(plan.target, plan, self._published_proof(event))
        _remove_verified_source(plan.target, identity, status, operation_id=event.operation_id)

    def _published_proof(self, event: CompanionCreationEvent) -> dict[str, object]:
        return next(
            item.details
            for item in self.store.load(event.operation_id)
            if item.event_type == "PUBLISHED"
        )

    def _parent_phase(self, plan: CompanionCreationPlan, operation_id: str) -> str | None:
        if plan.kind == "lyrics":
            events = self._file_events.load_transaction(operation_id)
            return events[-1].event_type if events else None
        artwork = self._artwork_events.list_events(operation_id)
        return artwork[-1].event_type if artwork else None

    def _next(
        self,
        event: CompanionCreationEvent,
        phase: CompanionEventType,
        details: dict[str, object] | None = None,
    ) -> CompanionCreationEvent:
        return self.store.append(
            operation_id=event.operation_id,
            parent_operation_id=event.parent_operation_id,
            event_type=phase,
            plan_document=event.plan_document,
            details=details,
        )


def _stage_path(plan: CompanionCreationPlan, operation_id: str) -> Path:
    return plan.target.parent / bounded_operation_name(
        stem=plan.target.stem,
        token=operation_id,
        marker="companion-stage",
        suffix=plan.target.suffix,
        parent=plan.target.parent,
    )


def _recovery_path(plan: CompanionCreationPlan, operation_id: str, token: str) -> Path:
    return platform_paths.managed_path(
        plan.backup_root / "companion-creation" / operation_id / token
    )


def _owns_path(path: Path, proof: dict[str, object]) -> bool:
    if not path_present(path):
        return False
    stat = path.lstat()
    return (stat.st_dev, stat.st_ino) == (proof.get("device"), proof.get("inode"))


def _verified_stat(
    path: Path, plan: CompanionCreationPlan, proof: dict[str, object] | None = None
) -> tuple[PathIdentity, os.stat_result]:
    try:
        before = path.lstat()
        identity = capture_file_identity(path)
        after = path.lstat()
        if (
            not os.path.samestat(before, after)
            or (identity.size_bytes, identity.sha256_hex) != (plan.size_bytes, plan.sha256)
            or (
                proof is not None
                and (after.st_dev, after.st_ino) != (proof.get("device"), proof.get("inode"))
            )
        ):
            raise CompanionFileError("The original companion or its verified evidence changed.")
        return identity, after
    except (OSError, MetadataMutationError, ValueError) as exc:
        raise CompanionFileError("The companion's verified bytes are unavailable.") from exc


def _plan(event: CompanionCreationEvent) -> CompanionCreationPlan:
    payload = json.loads(event.plan_document)
    plan = CompanionCreationPlan(
        cast(CompanionKind, payload["kind"]),
        Path(payload["owner"]),
        Path(payload["target"]),
        Path(payload["library_root"]),
        Path(payload["backup_root"]),
        payload["authority"],
        payload["size_bytes"],
        payload["sha256"],
    )
    if plan.serialize() != event.plan_document:
        raise CompanionFileError("Stored companion creation proof is invalid.")
    return plan


def _json(value: dict[str, object]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
