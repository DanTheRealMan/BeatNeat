"""Will every path a planned write creates be valid? (0.7.60, read-only)

Example: a bulk artist-name unification renamed a DJ-mix track to a valid
176-character, 190-byte name, but the staged copy the write creates beside it was 262 bytes
long, more than the NAS allows. The staged write failed with ``OSError`` after 24 files of the
batch were written, the batch rolled back, and isolation wrote the rest again without the file.

``domain/path_limits`` now bounds every derived name, so a derived copy is valid wherever the
file's own folder is. This module is the check a planner runs before it binds a file into a
confirmation, and the executors run again before they record an intent: every path the write
(and its rollback and Undo) can create, against the name limits and, where the platform needs
it, the full-path limit (``filesystem/long_paths``, setting ``path_length_limit``). A file that
fails it is refused before the batch starts (``write_readiness`` reason ``not_writable_path``),
never mid-batch.

The paths, by role: the ``target`` (a new name must fit both name limits; a name the file
already has, only the UTF-16 one), every ``target_folder`` the write would create, the
``staged_copy``, the ``backup_folder`` and ``backup`` in the recovery root (the backup keeps the
source's name: only the UTF-16 limit applies when the recovery root is on the source's drive),
the hidden ``rollback_copy`` and its temporary copy, and the Undo's ``undo_staged_copy``,
``undo_safety_copy`` and ``undo_rollback_copy`` with their temporary copies. Tokens are
placeholders of the real length: whether a bounded name fits depends on a token's length, never
on its value.

Two copies are not checked, because their failure is already safe and refusing the write for
them would only block it: the case-only rename's staging copy (a failure leaves the committed
file under its previous letter case) and the copy startup recovery sets aside for an Apply
interrupted at its intent (``interrupted_stage``; a failure leaves the Apply recovery-required
and the staged copy where it is). In a read-only check of a real library with the 259-character
limit, nearly every file the check would refuse was refused only for the set-aside copy.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePath

from beatneat.application.mutation_plan import (
    MutationManifest,
    rollback_copy_path,
    staging_name,
    undo_staging_path,
)
from beatneat.config import UserSettings
from beatneat.domain.naming import FilenameLimits
from beatneat.domain.path_limits import (
    PathLimitViolation,
    bounded_marked_name,
    bounded_operation_name,
    path_limit_violations,
)
from beatneat.filesystem.long_paths import effective_max_path

_MANIFEST_TOKEN = "0" * 64
_OPERATION_TOKEN = "0" * 32


@dataclass(frozen=True, slots=True)
class PlannedPath:
    """One path a write may create, and how strictly its name is checked."""

    role: str
    path: Path
    strict_name: bool = True
    directory: bool = False


def settings_max_path(settings: UserSettings | None) -> int | None:
    """The full-path limit for ``settings`` (``path_length_limit``), ``None`` for none."""

    policy = "auto" if settings is None else getattr(settings, "path_length_limit", "auto")
    return effective_max_path(policy)


def settings_backup_root(settings: UserSettings) -> Path | None:
    """The recovery root a write of ``settings`` backs up into (``None``: none chosen)."""

    if not settings.backup_directory:
        return None
    return Path(settings.backup_directory).expanduser().resolve(strict=False)


def filename_limits(settings: UserSettings, library_root: PurePath | None = None) -> FilenameLimits:
    """The renderer's limits for ``settings``, beside ``library_root`` when it is given."""

    limits = FilenameLimits(
        filename_characters=settings.filename_max_characters,
        filename_utf8_bytes=settings.filename_max_utf8_bytes,
    )
    if library_root is None:
        return limits
    return limits.for_library_root(library_root, settings_max_path(settings))


def planned_write_paths(
    *,
    source: Path,
    target: Path,
    staging: Path,
    backup: Path,
    exists: Callable[[Path], bool] = Path.exists,
) -> tuple[PlannedPath, ...]:
    """Every path one metadata write (its rollback and its Undo) may create (see the module)."""

    suffix = source.suffix
    rollback = rollback_copy_path(source)
    undo_stage = undo_staging_path(source, _OPERATION_TOKEN, suffix)
    undo_safety = backup.parent / f"{_OPERATION_TOKEN}.undo-safety{suffix}"
    undo_rollback = source.parent / bounded_marked_name(
        name=source.name, marker="undo-rollback", parent=source.parent
    )
    paths: list[PlannedPath] = [
        PlannedPath("target", target, strict_name=target.name != source.name),
        *(
            PlannedPath("target_folder", folder, directory=True)
            for folder in _new_folders(target.parent, exists)
        ),
        PlannedPath("staged_copy", staging),
        PlannedPath("backup_folder", backup.parent, directory=True),
        PlannedPath("backup", backup, strict_name=not _same_drive(source, backup)),
        PlannedPath("rollback_copy", rollback),
        PlannedPath("rollback_copy_temporary", _temporary(rollback)),
        PlannedPath("undo_staged_copy", undo_stage),
        PlannedPath("undo_staged_copy_temporary", _temporary(undo_stage)),
        PlannedPath("undo_safety_copy", undo_safety),
        PlannedPath("undo_safety_copy_temporary", _temporary(undo_safety)),
        PlannedPath("undo_rollback_copy", undo_rollback),
        PlannedPath("undo_rollback_copy_temporary", _temporary(undo_rollback)),
    ]
    return tuple(paths)


def write_path_violations(
    paths: Iterable[PlannedPath], *, max_path: int | None
) -> tuple[PathLimitViolation, ...]:
    """The limit violations of ``paths`` (empty when every one can be created)."""

    found: list[PathLimitViolation] = []
    for planned in paths:
        found.extend(
            path_limit_violations(
                planned.path,
                role=planned.role,
                max_path=max_path,
                strict_name=planned.strict_name,
                directory=planned.directory,
            )
        )
    return tuple(found)


def manifest_path_violations(
    manifest: MutationManifest,
    *,
    max_path: int | None,
    exists: Callable[[Path], bool] = Path.exists,
) -> tuple[PathLimitViolation, ...]:
    """The violations of every path ``manifest``'s write may create (its own staged name)."""

    paths = list(
        planned_write_paths(
            source=manifest.source.path,
            target=manifest.target_path,
            staging=manifest.staging_path,
            backup=manifest.backup_path,
            exists=exists,
        )
    )
    if manifest.companions:
        paths.append(
            PlannedPath(
                "companion_backup_folder",
                manifest.backup_path.parent / "companions",
                directory=True,
            )
        )
    for move in manifest.companions:
        paths.extend(
            (
                PlannedPath("companion_target", move.target_path),
                PlannedPath("companion_backup", manifest.companion_backup(move)),
                *(
                    PlannedPath(
                        "companion_stage",
                        path.parent
                        / bounded_operation_name(
                            stem=path.stem,
                            token=_OPERATION_TOKEN,
                            marker="rename-stage",
                            suffix=path.suffix,
                            parent=path.parent,
                        ),
                    )
                    for path in (move.source.path, move.target_path)
                ),
            )
        )
    if manifest.playlist_edits:
        from beatneat.application.playlist_file_transactions import (
            playlist_backup,
            playlist_stage,
        )

        for edit in manifest.playlist_edits:
            paths.extend(
                (
                    PlannedPath("playlist_file", edit.path, strict_name=False),
                    PlannedPath(
                        "playlist_backup", playlist_backup(manifest.backup_path.parent, edit)
                    ),
                    *(
                        PlannedPath(
                            "playlist_stage", playlist_stage(edit, _OPERATION_TOKEN, marker)
                        )
                        for marker in ("next", "prior")
                    ),
                )
            )
    return write_path_violations(paths, max_path=max_path)


def planned_path_violations(
    *,
    source: Path,
    target: Path,
    backup_root: Path,
    max_path: int | None,
    exists: Callable[[Path], bool] = Path.exists,
) -> tuple[PathLimitViolation, ...]:
    """The violations of a write planned before its manifest exists (placeholder tokens)."""

    return write_path_violations(
        planned_write_paths(
            source=source,
            target=target,
            staging=target.parent / staging_name(target, _MANIFEST_TOKEN),
            backup=backup_root / _MANIFEST_TOKEN / source.name,
            exists=exists,
        ),
        max_path=max_path,
    )


def path_violation_message(violations: tuple[PathLimitViolation, ...]) -> str:
    """One actionable sentence naming what is too long."""

    named = "; ".join(item.summary() for item in violations[:4])
    more = f"; and {len(violations) - 4} more" if len(violations) > 4 else ""
    target_named = any(item.role in {"target", "target_folder"} for item in violations)
    advice = (
        "Shorten the title or artist (or the naming template), or choose Keep current filename."
        if target_named
        else "Move the file to a shorter folder, or use a shorter recovery folder."
    )
    return (
        f"A path this write would create is too long for the file system: {named}{more}. "
        f"Nothing was written. {advice}"
    )


def _new_folders(folder: Path, exists: Callable[[Path], bool]) -> list[Path]:
    """The folders (nearest the root first) that do not exist yet and a write would create."""

    missing: list[Path] = []
    current = folder
    while current != current.parent and not exists(current):
        missing.append(current)
        current = current.parent
    return list(reversed(missing))


def _temporary(path: Path) -> Path:
    """The temporary copy ``metadata_mutation._durable_copy`` writes before ``path``."""

    return path.parent / bounded_operation_name(
        stem=path.name, token=_OPERATION_TOKEN, marker="tmp", parent=path.parent
    )


def _same_drive(left: Path, right: Path) -> bool:
    return left.drive.casefold() == right.drive.casefold() and bool(left.drive)


__all__ = [
    "PlannedPath",
    "filename_limits",
    "manifest_path_violations",
    "path_violation_message",
    "planned_path_violations",
    "planned_write_paths",
    "settings_backup_root",
    "settings_max_path",
    "write_path_violations",
]
