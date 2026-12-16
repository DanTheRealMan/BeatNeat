"""Recoverable removal for companion files left by a confirmed Library deletion."""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from beatneat import platform_paths
from beatneat.application import duplicate_recycle
from beatneat.application import recovery_availability as availability
from beatneat.application.companion_files import (
    TRACK_COMPANION_SUFFIXES,
    CompanionFileError,
    folder_paths,
    is_album_companion,
    is_audio_name,
    path_present,
    same_stem_media,
    track_companions,
)
from beatneat.application.filename_rename import (
    FilenameRenameError,
    _publish_without_replace,
    _remove_verified_source,
)
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    _copy_from_stable_handle,
    capture_file_identity,
)
from beatneat.application.mutation_plan import PathIdentity
from beatneat.application.pending_file_recovery import guard_file_paths
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.folder_art import album_artist_key, album_title_key
from beatneat.domain.path_limits import bounded_operation_name


def send2trash(path: object) -> None:
    """Move ``path`` to the Recycle Bin (0.8.64: the library loads on the first use, not at the
    desktop's start)."""

    from send2trash import send2trash as recycle  # type: ignore[import-untyped]

    recycle(path)


@dataclass(frozen=True, slots=True)
class CompanionRemoval:
    identity: PathIdentity
    owners: tuple[Path, ...]
    managed_recovery: bool
    shared_folder: bool = False

    def document(self) -> dict[str, object]:
        return {
            "path": str(self.identity.path),
            "size_bytes": self.identity.size_bytes,
            "modified_time_ns": self.identity.modified_time_ns,
            "sha256": self.identity.sha256_hex,
            "expected_tracks": [str(path) for path in self.owners],
            "shared_folder": self.shared_folder,
            "destination": ("managed_recovery" if self.managed_recovery else "windows_recycle_bin"),
        }


class CompanionOwner(Protocol):
    @property
    def path(self) -> Path | str: ...

    @property
    def album(self) -> str | None: ...

    @property
    def album_artist(self) -> str | None: ...

    @property
    def artist(self) -> str | None: ...


@dataclass(frozen=True, slots=True)
class CompanionRemovalPlan:
    members: tuple[CompanionRemoval, ...]
    backup_root: Path | None
    refusal: str | None = None

    def document(self) -> list[dict[str, object]]:
        return [item.document() for item in self.members]

    def authority(self) -> dict[str, object]:
        if not self.members:
            return {}
        return {
            "companions": self.document(),
            "companion_backup_root": None if self.backup_root is None else str(self.backup_root),
            "companion_ready": self.refusal is None,
        }

    def paths_by_owner(self) -> dict[str, list[str]]:
        paths: dict[str, list[str]] = defaultdict(list)
        for item in self.members:
            for owner in item.owners:
                paths[str(owner)].append(str(item.identity.path))
        return dict(paths)


def companion_removal_plan(
    records: Sequence[CompanionOwner],
    *,
    roots: Sequence[Path],
    backup_root: Path | None,
    local_destination: duplicate_recycle.RemovalDestination = "managed_recovery",
    intake_folders: Sequence[str],
) -> CompanionRemovalPlan:
    members = plan_companion_removals(
        records, roots=roots, local_destination=local_destination, intake_folders=intake_folders
    )
    if members and (
        backup_root is None
        or any(
            backup_root.is_relative_to(root) or root.is_relative_to(backup_root) for root in roots
        )
    ):
        return CompanionRemovalPlan(members, None, "Choose a backup folder outside the Library.")
    return CompanionRemovalPlan(members, backup_root)


def plan_companion_removals(
    records: Sequence[CompanionOwner],
    *,
    roots: Sequence[Path],
    local_destination: duplicate_recycle.RemovalDestination = "managed_recovery",
    intake_folders: Sequence[str],
) -> tuple[CompanionRemoval, ...]:
    """Bind companion files inside available library roots that the selection would orphan."""

    groups: dict[Path, list[CompanionOwner]] = defaultdict(list)
    for record in records:
        path = Path(record.path)
        if any(path.is_relative_to(root) for root in roots):
            groups[path.parent].append(record)
    companions: list[CompanionRemoval] = []
    for folder, group in groups.items():
        siblings = folder_paths(folder)
        managed = duplicate_recycle.removal_destination(folder, local_destination) == (
            "managed_recovery"
        )
        for record in group:
            companions.extend(
                CompanionRemoval(identity, (Path(record.path),), managed)
                for identity in track_companions(Path(record.path), siblings)
            )
        owners = tuple(Path(record.path) for record in group)
        albums = {
            (album_artist_key(record.album_artist, record.artist), album_title_key(record.album))
            for record in group
        }
        if (
            {path for path in siblings if is_audio_name(path)} == set(owners)
            and len(albums) == 1
            and all(next(iter(albums)))
            and not is_manual_lane(folder, intake_folders)
        ):
            companions.extend(
                CompanionRemoval(capture_file_identity(path), owners, managed, shared_folder=True)
                for path in siblings
                if is_album_companion(path)
            )
    return tuple(companions)


def recover_confirmed_companions(
    plan: CompanionRemovalPlan,
    *,
    removed: Collection[Path],
    journal: DuplicateRecoveryEventStore,
    run_id: str,
    duplicate_run_id: str | None = None,
    duplicate_batch_run_id: str | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Recover only companions and owners bound by the outer removal confirmation."""

    completed: list[dict[str, object]] = []
    failed: list[dict[str, object]] = []
    for item in plan.members:
        if not any(owner in removed for owner in item.owners):
            continue
        if plan.backup_root is None or not all(owner in removed for owner in item.owners):
            failed.append(
                {
                    "path": str(item.identity.path),
                    "message": plan.refusal or "The companion's audio could not all be removed.",
                }
            )
            continue
        receipt = recycle_orphan(
            item,
            backup_root=plan.backup_root,
            journal=journal,
            run_id=run_id,
            duplicate_run_id=duplicate_run_id,
            duplicate_batch_run_id=duplicate_batch_run_id,
        )
        if "message" in receipt:
            failed.append(receipt)
        else:
            completed.append(receipt)
    return completed, failed


def recycle_orphan(
    removal: CompanionRemoval,
    *,
    backup_root: Path,
    journal: DuplicateRecoveryEventStore,
    run_id: str,
    duplicate_run_id: str | None = None,
    duplicate_batch_run_id: str | None = None,
) -> dict[str, object]:
    """Record exact intent, copy to verified backup, then ask the OS to recycle the orphan."""

    source = removal.identity.path
    operation_id = uuid4().hex
    backup = _backup_path(backup_root, operation_id)
    stage = _recycle_stage(source, operation_id)
    details = {
        **removal.document(),
        "artifact": "companion_file",
        "backup_path": str(backup),
        "library_delete_run_id": run_id,
    }
    if not removal.managed_recovery:
        details["recycle_stage"] = str(stage)
    if duplicate_run_id is not None:
        details["duplicate_run_id"] = duplicate_run_id
    if duplicate_batch_run_id is not None:
        details["duplicate_batch_run_id"] = duplicate_batch_run_id
    journal.append(
        operation_id=operation_id,
        transaction_kind="library_delete",
        event_type="STARTED",
        source_path=source,
        message="Confirmed companion removal started.",
        details=details,
    )
    try:
        guard_file_paths(journal.session_factory, (source,), CompanionFileError)
        _check_orphan(removal)
        _assert_no_reparse_components(backup)
        backup.parent.mkdir(parents=True, exist_ok=False)
        _copy_from_stable_handle(source, backup)
        proof = capture_file_identity(backup)
        if (proof.size_bytes, proof.sha256_hex) != (
            removal.identity.size_bytes,
            removal.identity.sha256_hex,
        ):
            raise CompanionFileError("The companion backup failed exact verification.")
        approved_stat = source.lstat()
        _check_orphan(removal)
        if removal.managed_recovery:
            _remove_verified_source(
                source, removal.identity, approved_stat, operation_id=operation_id
            )
            if path_present(source):
                raise CompanionFileError("The original companion path is still occupied.")
        else:
            _recycle_verified_source(removal, approved_stat, stage)
    except (
        CompanionFileError,
        FilenameRenameError,
        MetadataMutationError,
        OSError,
        ValueError,
    ) as exc:
        message = str(exc) or "The companion could not be safely recycled."
        journal.append(
            operation_id=operation_id,
            transaction_kind="library_delete",
            event_type="FAILED",
            source_path=source,
            message=message,
            details=details,
        )
        return {"operation_id": operation_id, "path": str(source), "message": message}
    receipt = {
        **details,
        "operation_id": operation_id,
        "recovery_path": str(backup),
        "recovery_sha256": proof.sha256_hex,
    }
    journal.append(
        operation_id=operation_id,
        transaction_kind="library_delete",
        event_type="COMPLETED",
        source_path=source,
        message=(
            "An orphaned companion was moved to verified recovery."
            if removal.managed_recovery
            else "An orphaned companion was backed up and moved to the Recycle Bin."
        ),
        details=receipt,
    )
    return receipt


def _check_orphan(removal: CompanionRemoval) -> None:
    source = removal.identity.path
    _check_owners(removal)
    if (
        not removal.managed_recovery and duplicate_recycle.is_network_path(source)
    ) or capture_file_identity(source) != removal.identity:
        raise CompanionFileError("The companion changed after the removal preview.")


def _check_owners(removal: CompanionRemoval) -> None:
    source = removal.identity.path
    siblings = folder_paths(source.parent)
    if any(path_present(owner) for owner in removal.owners) or (
        any(is_audio_name(path) for path in siblings)
        if removal.shared_folder
        else same_stem_media(siblings, removal.owners[0])
    ):
        raise CompanionFileError("The companion has an audio owner in its folder.")


def _recycle_verified_source(
    removal: CompanionRemoval, approved_stat: os.stat_result, stage: Path
) -> None:
    source = removal.identity.path
    _assert_no_reparse_components(source)
    stage.parent.mkdir(mode=0o700)
    owned_folder = stage.parent.lstat()
    try:
        os.rename(source, stage)
        try:
            if (
                not os.path.samestat(stage.lstat(), approved_stat)
                or replace(capture_file_identity(stage), path=source) != removal.identity
            ):
                raise CompanionFileError("The companion was replaced before recycling.")
            _check_owners(removal)
            if path_present(source):
                raise CompanionFileError("A new file appeared at the original companion path.")
            send2trash(str(stage))
            if path_present(stage):
                raise CompanionFileError("Windows could not confirm the companion was recycled.")
        except Exception:
            if path_present(stage) and not path_present(source):
                with suppress(OSError, MetadataMutationError):
                    _publish_without_replace(stage, source)
            raise
    finally:
        with suppress(OSError):
            if os.path.samestat(stage.parent.lstat(), owned_folder):
                stage.parent.rmdir()


def restore_companion_backup(
    *,
    target: Path,
    backup: Path,
    backup_root: Path,
    operation_id: str,
    restore_id: str,
    size_bytes: int,
    sha256: str,
) -> None:
    """Restore the exact verified copy without replacing an occupied original."""

    if backup != _backup_path(backup_root, operation_id) or path_present(target):
        raise CompanionFileError("The companion backup path or original destination changed.")
    active = platform_paths.managed_path(backup)
    proof = capture_file_identity(active)
    if (proof.size_bytes, proof.sha256_hex) != (size_bytes, sha256):
        raise CompanionFileError("The companion backup does not match its removal receipt.")
    _assert_no_reparse_components(target)
    if not target.parent.is_dir():
        raise CompanionFileError("The companion's original folder no longer exists.")
    staged = target.parent / bounded_operation_name(
        stem=target.stem,
        token=restore_id,
        marker="companion-restore",
        suffix=target.suffix,
        parent=target.parent,
    )
    _copy_from_stable_handle(active, staged)
    ready = capture_file_identity(staged)
    if (ready.size_bytes, ready.sha256_hex) != (size_bytes, sha256):
        raise CompanionFileError("The restored companion failed verification before publishing.")
    _publish_without_replace(staged, target)
    written = capture_file_identity(target)
    if (written.size_bytes, written.sha256_hex) != (size_bytes, sha256):
        raise CompanionFileError(
            "The published companion failed verification. Its backup was kept."
        )


def _backup_path(backup_root: Path, operation_id: str) -> Path:
    return backup_root / "companion-recovery" / operation_id / "original"


def _recycle_stage(source: Path, operation_id: str) -> Path:
    return (
        source.parent
        / bounded_operation_name(
            stem="companion", token=operation_id, marker="recycle", parent=source.parent
        )
        / "original"
    )


def recover_companion_removals(session_factory: SessionFactory) -> int:
    """Classify interrupted removals. Restore any exact local stage to its vacant path."""

    journal = DuplicateRecoveryEventStore(session_factory)
    pending = journal.interrupted_companions()
    if not pending:
        return 0
    with session_factory() as session:
        roots = available_mutation_roots(
            RootRepository(session).list_roots(), UserSettingsRepository(session).load()
        )
    for event in pending:
        recovery = event.payload.get("details")
        if not isinstance(recovery, dict):
            continue
        source_text = event.payload.get("source_path")
        if not isinstance(source_text, str) or not source_text:
            continue
        if not availability.drives_answer(event.payload):
            continue  # 0.8.67: judged when every drive it names is there
        source = Path(source_text)
        try:
            proof = _finish_interrupted_companion(event, source, recovery, roots)
        except (CompanionFileError, MetadataMutationError, OSError, ValueError) as error:
            if availability.unavailable(error) or not availability.drives_answer(
                event.payload, again=True
            ):
                continue
            result = {**recovery, "recovery_attention": True}
            journal.append(
                operation_id=event.operation_id,
                transaction_kind="library_delete",
                event_type="FAILED",
                source_path=source,
                message="Companion removal needs recovery. Its remaining copies were kept.",
                details=result,
            )
        else:
            journal.append(
                operation_id=event.operation_id,
                transaction_kind="library_delete",
                event_type="COMPLETED" if proof is not None else "FAILED",
                source_path=source,
                message=(
                    "Companion removal was interrupted. The verified copy is available to Undo."
                    if proof is not None
                    else "Companion removal was interrupted. The original file is in place."
                ),
                details=recovery if proof is None else {**recovery, **proof},
            )
    return len(pending)


def _finish_interrupted_companion(
    event: DuplicateRecoveryEvent,
    source: Path,
    details: dict[str, object],
    roots: Sequence[Path],
) -> dict[str, object] | None:
    raw_backup = details.get("backup_path")
    destination = details.get("destination")
    if (
        details.get("path") != str(source)
        or not source.is_absolute()
        or ".." in source.parts
        or source.suffix.casefold() not in TRACK_COMPANION_SUFFIXES
        or not any(source.is_relative_to(root) for root in roots)
        or not isinstance(raw_backup, str)
        or destination not in ("windows_recycle_bin", "managed_recovery")
    ):
        raise CompanionFileError("Stored companion removal evidence is invalid.")
    backup = Path(raw_backup)
    if (
        not backup.is_absolute()
        or ".." in backup.parts
        or len(backup.parents) < 3
        or backup != _backup_path(backup.parents[2], event.operation_id)
        or any(backup.is_relative_to(root) for root in roots)
    ):
        raise CompanionFileError("The archived companion backup path is invalid.")
    expected = (details.get("size_bytes"), details.get("sha256"))
    if path_present(source):
        current = capture_file_identity(source)
        if (current.size_bytes, current.sha256_hex) == expected:
            return None
        raise CompanionFileError("The original companion path has a changed file.")
    if destination == "windows_recycle_bin":
        stage = _recycle_stage(source, event.operation_id)
        if details.get("recycle_stage") != str(stage):
            raise CompanionFileError("The recorded companion stage path is invalid.")
        if path_present(stage):
            staged = capture_file_identity(stage)
            if (staged.size_bytes, staged.sha256_hex) != expected:
                raise CompanionFileError("The interrupted companion stage changed.")
            _publish_without_replace(stage, source)
            restored = capture_file_identity(source)
            if (restored.size_bytes, restored.sha256_hex) != expected:
                raise CompanionFileError("The restored companion did not verify.")
            with suppress(OSError):
                stage.parent.rmdir()
            return None
    proof = capture_file_identity(platform_paths.managed_path(backup))
    if (proof.size_bytes, proof.sha256_hex) != expected:
        raise CompanionFileError("The interrupted companion backup changed.")
    return {
        "operation_id": event.operation_id,
        "destination": "managed_recovery",
        "recovery_path": str(backup),
        "recovery_sha256": proof.sha256_hex,
    }
