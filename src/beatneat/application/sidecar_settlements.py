"""Finish a conflicted local sidecar by an explicit review of both file states.

A parent receipt identifies a file and its original recovery copy. Only a fresh
settlement preview authorizes a choice. Restoration and its Undo use the same
copy, verification, retirement and no-replacement promotion as a normal sidecar.
"""

from __future__ import annotations

import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from beatneat import platform_paths
from beatneat.application import plex_nfo_transactions as files
from beatneat.application import recovery_availability as availability
from beatneat.application.album_cover_plan import AlbumCoverPlan
from beatneat.application.apply_failure_text import LINK_IN_PATH
from beatneat.application.companion_files import CompanionFileError, path_present
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import _require_int
from beatneat.application.path_readiness import PlannedPath, write_path_violations
from beatneat.application.pending_file_recovery import _SIDECARS, _sidecars, guard_file_paths
from beatneat.application.plex_nfo_planning import (
    NfoFileSnapshot,
    SidecarReadLimitError,
    read_sidecar_file,
)
from beatneat.application.plex_nfo_transactions import ReviewedSidecarPlan
from beatneat.application.sidecar_streams import require_safe_streams
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_nfo_repository import PlexNfoEvent
from beatneat.db.sidecar_settlements import FAMILY, PENDING, Settlement, SettlementStore

_AGAIN = "The sidecar or its recovery copy changed. Check both files in Activity again."
_UNAVAILABLE = "The folder or recovery copy could not be read. Reconnect the drive and try again."
_CHOOSE = "Choose an unresolved local sidecar in Activity."
_CHECK = "This change could not be verified. Check Activity before trying again."
type _File = NfoFileSnapshot | None


def _target(plan: ReviewedSidecarPlan) -> _File:
    if isinstance(plan, AlbumCoverPlan):
        return plan.settlement_target()
    return plan.current_target()


def _reason(error: Exception) -> str:
    if availability.unavailable(error):
        return _UNAVAILABLE
    for cause in (error, error.__cause__):
        if isinstance(cause, MetadataMutationError) and cause.kind == LINK_IN_PATH:
            return (
                "The folder or file is a link. Check the location and use the original folder "
                "and a regular file."
            )
    if isinstance(error, SidecarReadLimitError):
        return "This file is too large to verify. Move it to a safe folder and check again."
    if isinstance(error, CompanionFileError):
        return str(error)
    return _CHECK


def _document(snapshot: _File) -> dict[str, object] | None:
    return snapshot.document() if snapshot is not None else None


def _snapshot(value: object, expected: Path) -> _File:
    if value is None:
        return None
    proof = NfoFileSnapshot.from_document(value)
    if str(proof.identity.path) != str(expected):
        raise ValueError(_AGAIN)
    return proof


def _backup_document(copy: _File, recorded: Path) -> dict[str, object] | None:
    """Journal the parent's literal path even when the verified copy has moved."""
    return None if copy is None else files._at(copy, recorded).document()


def _backup_proof(plan: ReviewedSidecarPlan, value: object, recorded: Path) -> _File:
    # Validate the immutable name before translating just the recovery location.
    proof = _snapshot(value, recorded)
    return None if proof is None else files._at(proof, files.active_backup_path(plan, recorded))


def _require_exact(source: _File) -> None:
    if source is not None and files._read_exact(source)[0] != source:
        raise ValueError(_AGAIN)


def _attributes(current: _File, *, require_writable: bool = False) -> int:
    if current is None:
        return 0
    observed = current.identity.path.lstat()
    if (observed.st_dev, observed.st_ino) != (current.device, current.inode):
        raise ValueError(_AGAIN)
    flags = getattr(observed, "st_file_attributes", 0)
    if require_writable and (
        flags & stat.FILE_ATTRIBUTE_READONLY or not observed.st_mode & stat.S_IWUSR
    ):
        raise ValueError("The existing file is read-only.")
    return flags & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)


def _original(parent: PlexNfoEvent, plan: ReviewedSidecarPlan) -> _File:
    if plan.existing is None:
        return None
    try:
        copy, _ = read_sidecar_file(
            files.active_backup_path(plan, files._original_backup(plan, parent.operation_id)),
            maximum_bytes=plan.existing.identity.size_bytes,
        )
    except (FileNotFoundError, SidecarReadLimitError):
        return None
    return copy if files._content(copy) == files._content(plan.existing) else None


def _stage(plan: ReviewedSidecarPlan, op: str, index: int) -> Path:
    return plan.target.parent / f".{op}.sidecar-{index}"


def _safety(plan: ReviewedSidecarPlan, op: str, index: int) -> Path:
    return plan.backup_path(op, f"saved-{index}")


def settlement_choices(
    family: str, *, current: bool, earlier: bool, can_restore: bool
) -> list[dict[str, str]]:
    """The two sides of the comparison, including a verified absence on either side."""
    noun = "file" if family == "plex_nfo" else "picture"
    if not current:
        keep, restore = "Keep the folder without it", f"Put the earlier {noun} back"
    elif not earlier:
        keep, restore = f"Keep the {noun} in the folder", "Take it out again"
    else:
        keep, restore = "Keep the one in the folder", "Put the earlier one back"
    choices = [{"choice": "keep", "label": keep}]
    if can_restore:
        choices.append({"choice": "restore", "label": restore})
    return choices


@dataclass(frozen=True, slots=True)
class SettlementPreview:
    event: Settlement
    plan: ReviewedSidecarPlan
    current: _File
    earlier: _File

    @property
    def can_restore(self) -> bool:
        if self.plan.existing is not None:
            return self.earlier is not None
        return self.current is not None


@dataclass(frozen=True, slots=True)
class _Change:
    """Derive all writable paths from the parent, operation and step, never caller data."""

    plan: ReviewedSidecarPlan
    operation_id: str
    index: int
    undo: bool
    before: _File
    source: _File
    before_flags: int
    restore_flags: int

    @property
    def stage(self) -> Path:
        return _stage(self.plan, self.operation_id, self.index)

    @property
    def recorded_safety(self) -> Path:
        return _safety(self.plan, self.operation_id, self.index)

    @property
    def safety(self) -> Path:
        return files.active_backup_path(self.plan, self.recorded_safety)

    def paths(self) -> list[Path]:
        paths = [self.plan.target, self.stage, self.safety]
        if self.source is not None:
            paths.append(self.source.identity.path)
        return paths

    def check_before(self) -> None:
        if (
            _target(self.plan) != self.before
            or _attributes(self.before, require_writable=True) != self.before_flags
        ):
            raise ValueError(_AGAIN)
        _require_exact(self.source)

    def prepare(self) -> dict[str, object]:
        safety = None if self.before is None else files._copy_exact(self.before, self.safety)
        stage = (
            None
            if self.source is None
            else files._copy_exact(self.source, self.stage, attributes=self.restore_flags)
        )
        return {"stage": _document(stage), "safety": _backup_document(safety, self.recorded_safety)}

    def check_proofs(self, event: Settlement) -> _File:
        staged = _snapshot(event.details["stage"], self.stage)
        saved = _backup_proof(self.plan, event.details["safety"], self.recorded_safety)
        for copy, original in ((staged, self.source), (saved, self.before)):
            if (copy is None) != (original is None) or (
                copy is not None
                and original is not None
                and files._content(copy) != files._content(original)
            ):
                raise ValueError(_AGAIN)
        _require_exact(saved)
        return staged

    def stopped_stage(self, event: Settlement) -> dict[str, object]:
        """The folder was untouched. Remove only an intact, still reproducible stage."""
        if not path_present(self.stage):
            return {}
        retained: dict[str, object] = {"kept_stage": str(self.stage)}
        if self.source is None:
            return retained
        try:
            stage, _ = read_sidecar_file(self.stage, maximum_bytes=self.source.identity.size_bytes)
            if files._content(stage) != files._content(self.source):
                return retained
            if event.phase in ("PREPARED", "UNDO_PREPARED") and stage != _snapshot(
                event.details["stage"], self.stage
            ):
                return retained
            _require_exact(self.source)
            files._discard_exact_stage(stage, self.operation_id)
        except files._FILE_ERRORS as error:
            if availability.unavailable(error):
                raise
            return retained
        return {}


class SidecarSettlements:
    def __init__(
        self,
        factory: SessionFactory,
        *,
        max_path: int | None = None,
        reserve: Callable[[Path, int], None] | None = None,
    ) -> None:
        self._factory = factory
        self._max_path = max_path
        self._reserve = reserve
        self.store = SettlementStore(factory)

    def _parent(self, family: str, operation_id: str) -> tuple[PlexNfoEvent, ReviewedSidecarPlan]:
        runner = _sidecars(self._factory, family)
        history = runner.store.transaction(operation_id)
        if not history:
            raise ValueError(_CHOOSE)
        parent = history[-1]
        return parent, runner.conflict_plan(parent)

    def parent_plan(self, event: Settlement) -> ReviewedSidecarPlan:
        parent, plan = self._parent(event.family, event.parent_operation_id)
        if parent.sequence != event.parent_sequence or parent.target_key != event.target_key:
            raise ValueError(_CHOOSE)
        return plan

    def preview(self, operation_id: str) -> SettlementPreview:
        matches = [
            family
            for family in _SIDECARS
            if _sidecars(self._factory, family).store.transaction(operation_id)
        ]
        if len(matches) != 1:
            raise ValueError(_CHOOSE)
        family = matches[0]
        try:
            parent, plan = self._parent(family, operation_id)
            _assert_no_reparse_components(platform_paths.managed_path(plan.backup_root))
            current = _target(plan)
            earlier = _original(parent, plan)
            evidence: dict[str, object] = {
                "current": _document(current),
                "earlier": _backup_document(earlier, files._original_backup(plan, operation_id)),
                "attributes": _attributes(current),
            }
            event = self.store.preview(family, parent, evidence)
            return SettlementPreview(event, plan, current, earlier)
        except files._FILE_ERRORS as error:
            raise ValueError(_reason(error)) from error

    def _read_preview(self, event: Settlement, plan: ReviewedSidecarPlan) -> SettlementPreview:
        prior = event.plan
        return SettlementPreview(
            event,
            plan,
            _snapshot(prior["current"], plan.target),
            _backup_proof(
                plan, prior["earlier"], files._original_backup(plan, event.parent_operation_id)
            ),
        )

    def execute(self, confirmation_id: str, choice: str) -> Settlement:
        events = self.store.transaction(confirmation_id)
        if len(events) != 1 or events[0].phase != "PREVIEWED" or choice not in ("keep", "restore"):
            raise ValueError(_CHOOSE)
        event = events[0]
        try:
            parent, plan = self._parent(event.family, event.parent_operation_id)
            if event.parent_sequence != parent.sequence or event.target_key != parent.target_key:
                raise ValueError(_CHOOSE)
            guard_file_paths(self._factory, (plan.target,))
            preview = self._read_preview(event, plan)
            if (
                _original(parent, plan) != preview.earlier
                or _target(plan) != preview.current
                or _attributes(preview.current) != event.plan["attributes"]
            ):
                raise ValueError(_AGAIN)
            if choice == "keep":
                return self.store.advance(event, "KEPT", {"result": _document(preview.current)})
            if not preview.can_restore:
                raise ValueError("There is no verified earlier state to restore.")
            return self._write(event, self._change(events, plan, undo=False, index=2))
        except files._FILE_ERRORS as error:
            if isinstance(error, ValueError):
                raise
            raise ValueError(_reason(error)) from error

    def undo(self, operation_id: str) -> Settlement:
        events = self.store.transaction(operation_id)
        if not events or events[-1].phase not in ("SETTLED", "UNDO_ABORTED"):
            raise ValueError("Choose a completed sidecar restoration to undo.")
        event = events[-1]
        try:
            plan = self.parent_plan(event)
            guard_file_paths(self._factory, (plan.target,))
            change = self._change(events, plan, undo=True, index=event.event_index + 1)
            return self._write(event, change)
        except files._FILE_ERRORS as error:
            if isinstance(error, ValueError):
                raise
            raise ValueError(_reason(error)) from error

    def _change(
        self, events: tuple[Settlement, ...], plan: ReviewedSidecarPlan, *, undo: bool, index: int
    ) -> _Change:
        preview = self._read_preview(events[0], plan)
        op = events[0].operation_id
        before, source = preview.current, preview.earlier
        flags = _require_int(preview.event.plan["attributes"])
        original_flags = _require_int(plan.document().get("original_attributes", 0))
        if undo:
            if len(events) < 4 or events[2].phase != "PREPARED" or events[3].phase != "SETTLED":
                raise ValueError(_CHOOSE)
            before = _snapshot(events[3].details["result"], plan.target)
            source = _backup_proof(plan, events[2].details["safety"], _safety(plan, op, 2))
            flags, original_flags = original_flags, flags
        return _Change(plan, op, index, undo, before, source, flags, original_flags)

    def _write(self, previous: Settlement, change: _Change) -> Settlement:
        change.check_before()
        if change.before is not None:
            require_safe_streams(change.plan.target)
        _assert_no_reparse_components(change.safety)
        fields = (
            PlannedPath("sidecar", change.plan.target),
            PlannedPath("stage", change.stage),
            PlannedPath("recovery copy", change.safety),
            PlannedPath("recovery folder", change.safety.parent, directory=True),
        )
        if errors := write_path_violations(fields, max_path=self._max_path):
            raise ValueError(f"The {errors[0].role} exceeds the supported path length.")
        if path_present(change.stage) or path_present(change.safety):
            raise ValueError("The staging or recovery copy name is occupied. Check Activity.")
        if self._reserve is not None and change.before is not None:
            self._reserve(
                platform_paths.managed_path(change.plan.backup_root),
                change.before.identity.size_bytes,
            )
        intent = self.store.advance(previous, "UNDO_INTENT" if change.undo else "INTENT_RECORDED")
        event = intent
        try:
            evidence = change.prepare()
            event = self.store.advance(
                intent, "UNDO_PREPARED" if change.undo else "PREPARED", evidence
            )
            change.check_before()
            staged = change.check_proofs(event)
            _require_exact(staged)
            if change.before is not None:
                files._retire(change.before, change.operation_id)
            if staged is not None:
                files._publish(change.plan, staged)
        except files._FILE_ERRORS as error:
            if event == intent and files._stage_collision(error, change.stage):
                self._reconcile(event, change, occupied=True)
                raise ValueError(files._collision_message(change.stage)) from error
            if availability.unavailable(error):
                self._defer(event, change)
                raise ValueError(_UNAVAILABLE) from error
            outcome = self._reconcile(event, change)
            if outcome.phase in {"SETTLED", "UNDONE"}:
                return outcome
            raise ValueError(_CHECK) from error
        outcome = self._reconcile(event, change)
        if outcome.phase not in {"SETTLED", "UNDONE"}:
            raise ValueError(_CHECK)
        return outcome

    def _interruption(self, event: Settlement) -> _Change:
        entries = self.store.transaction(event.operation_id)
        if not entries or entries[-1] != event or event.phase not in PENDING:
            raise ValueError("This settlement is no longer waiting.")
        plan = self.parent_plan(event)
        index = event.event_index - int(event.phase in {"PREPARED", "UNDO_PREPARED"})
        return self._change(entries, plan, undo=event.phase.startswith("UNDO_"), index=index)

    def recovery_paths(self, event: Settlement) -> list[Path]:
        return self._interruption(event).paths()

    def recover_pending(self) -> int:
        pending = self.store.pending()
        for event in pending:
            self.recover_event(event)
        return len(pending)

    def _defer(self, event: Settlement, change: _Change) -> Settlement:
        availability.defer(
            self._factory, FAMILY, event.operation_id, event.sequence, change.paths()
        )
        return event

    def recover_event(self, event: Settlement, *, deadline: float | None = None) -> Settlement:
        change = self._interruption(event)
        folders = [change.plan.target.parent]
        if change.source is not None or (
            event.phase in ("PREPARED", "UNDO_PREPARED") and change.before is not None
        ):
            folders.append(platform_paths.managed_path(change.plan.backup_root))
        if not availability.accessible(change.paths(), folders=folders, deadline=deadline):
            return self._defer(event, change)
        with availability.checking_files():
            return self._reconcile(event, change)

    def _reconcile(
        self, event: Settlement, change: _Change, *, occupied: bool = False
    ) -> Settlement:
        """Never retire a folder file at startup. Finish only a proven interrupted promotion."""
        retained: dict[str, object] = {"kept_stage": str(change.stage)} if occupied else {}
        try:
            current = _target(change.plan)
            if event.phase in ("PREPARED", "UNDO_PREPARED"):
                staged = change.check_proofs(event)
                expected = None if staged is None else files._at(staged, change.plan.target)
                if current is None and staged is not None:
                    _require_exact(change.source)
                    files._publish(change.plan, staged)
                    current = _target(change.plan)
                if current == expected and _attributes(current) == change.restore_flags:
                    if staged is not None:
                        files._discard_exact_stage(staged, change.operation_id)
                    return self.store.advance(
                        event,
                        "UNDONE" if change.undo else "SETTLED",
                        {"result": _document(current)},
                    )
            if current == change.before:
                details = retained if occupied else change.stopped_stage(event)
                if _target(change.plan) == change.before:
                    return self.store.advance(
                        event, "UNDO_ABORTED" if change.undo else "RECOVERY_REQUIRED", details
                    )
        except (*files._FILE_ERRORS, availability.RecoveryUnavailable) as error:
            if occupied:
                return self.store.advance(event, "RECOVERY_REQUIRED", retained)
            if availability.unavailable(error) or (
                isinstance(error, FileNotFoundError)
                and not availability.accessible(
                    change.paths(),
                    folders=(
                        change.plan.target.parent,
                        platform_paths.managed_path(change.plan.backup_root),
                    ),
                )
            ):
                return self._defer(event, change)
        return self.store.advance(event, "RECOVERY_REQUIRED", retained)
