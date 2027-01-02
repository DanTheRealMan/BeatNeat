"""Exact repairs for the selected Kodi device's saved music playlists."""

from __future__ import annotations

import hashlib
import json
import stat
from dataclasses import dataclass, replace
from datetime import UTC
from itertools import batched
from pathlib import Path
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.kodi_playlists import (
    BLANK_REASON,
    KodiFolderUnavailable,
    KodiPlaylistSource,
    kodi_playlist_sources,
    list_kodi_playlist_folder,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.playlist_catch_up import (
    CatchUpPlan,
    CatchUpResult,
    apply_confirmed_playlist_plan,
)
from beatneat.application.playlist_file_updates import (
    MAX_PLAYLIST_BYTES,
    MAX_PLAYLIST_EDITS,
    PlaylistEdit,
    PlaylistProblem,
    plan_playlist_contents,
)
from beatneat.application.plex_nfo_planning import SidecarReadLimitError, read_sidecar_file
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_path_history import inventory_path_history
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, _utc_epoch_ns
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.playlist_files import PlaylistFormatError, mapped_playlist_entries
from beatneat.domain.scope import ScanRoot

_MAX_BYTES: Final = 32 * 1024 * 1024
_MAX_ENTRIES: Final = 16_000
_MAX_PROBLEMS: Final = 256


@dataclass(frozen=True, slots=True)
class _Move:
    track_id: int
    path: Path
    size: int
    modified_ns: int
    left_ns: int


@dataclass(frozen=True, slots=True)
class _ReusedName:
    """The same name can be stale in one playlist and current in another."""

    left_ns: int
    reason: str


def _in_library(path: Path, roots: tuple[ScanRoot, ...]) -> bool:
    return any(
        path.is_relative_to(root.path) if root.recursive else path.parent == root.path
        for root in roots
    )


def _current_move(
    session: Session, path: Path, roots: tuple[ScanRoot, ...]
) -> tuple[_Move | None, str | _ReusedName]:
    if not _in_library(path, roots):
        return None, f"{path.name} is outside the available library folders."
    try:
        _assert_no_reparse_components(path)
        info = path.lstat()
    except FileNotFoundError:
        info = None
    except (OSError, MetadataMutationError):
        return None, f"The mapped place of {path.name} could not be verified."
    if info is not None and not stat.S_ISREG(info.st_mode):
        return None, f"The mapped place of {path.name} is not a regular file."

    track = InventoryRecordModel
    key = normalize_path(path)
    # A present name may now play another song. Verify both inventory records before
    # naming the earlier song. A playlist line alone cannot prove which was intended.
    present = session.execute(
        select(track.id, track.size_bytes, track.modified_time_ns).where(
            track.normalized_path == key, track.status != "unavailable"
        )
    ).first()
    if info is None and present is not None:
        return None, f"{path.name} is missing at its current inventory location. Rescan its folder."
    if info is not None and (
        present is None or (info.st_size, info.st_mtime_ns) != (present[1], present[2])
    ):
        return None, ""

    replacement, reason = _previous_song(session, path, roots, renamed_only=info is not None)
    if info is None:
        return replacement, reason
    if replacement is None or present is None or replacement.track_id == present[0]:
        return None, ""
    return None, _ReusedName(
        replacement.left_ns,
        f"{path.name} now belongs to another song. The earlier song is now "
        f"{replacement.path.name}. Check which one you want in Kodi.",
    )


def _library_roots(session: Session) -> tuple[ScanRoot, ...]:
    return tuple(
        ScanRoot(row.path.absolute(), row.recursive)
        for row in RootRepository(session).list_roots()
        if row.available
    )


def _verified_target(target: Path, size: int, modified: int) -> bool:
    try:
        _assert_no_reparse_components(target)
        info = target.lstat()
    except (OSError, MetadataMutationError):
        return False
    return stat.S_ISREG(info.st_mode) and (info.st_size, info.st_mtime_ns) == (size, modified)


_MOVE_REASONS = ("apply", "filename_rename", "superseded_row", "folder_moved")


def moved_songs(session: Session, missing: set[str]) -> dict[str, set[str]]:
    """All current matches for Clean. Even an ambiguous move must hold back removal."""
    roots = _library_roots(session)
    if not roots or not missing:
        return {}
    track, history = InventoryRecordModel, inventory_path_history.c
    paths = {normalize_path(Path(path)): path for path in missing}
    found: dict[str, set[str]] = {}
    for batch in batched(paths, 500):
        matches = session.execute(
            select(history.normalized_path, track.path, track.size_bytes, track.modified_time_ns)
            .select_from(
                inventory_path_history.join(track, history.inventory_record_id == track.id)
            )
            .where(
                history.normalized_path.in_(batch),
                history.reason.in_(_MOVE_REASONS),
                track.status != "unavailable",
                track.normalized_path != history.normalized_path,
            )
            .distinct()
        )
        for key, current, size, modified in matches:
            target = Path(current)
            if (
                target.is_absolute()
                and _in_library(target, roots)
                and _verified_target(target, size, modified)
            ):
                found.setdefault(paths[key], set()).add(current)
    return found


def _previous_song(
    session: Session, path: Path, roots: tuple[ScanRoot, ...], *, renamed_only: bool
) -> tuple[_Move | None, str]:
    track = InventoryRecordModel
    key = normalize_path(path)
    reasons = ("apply", "filename_rename", "folder_moved") if renamed_only else _MOVE_REASONS
    history = inventory_path_history.c
    matches = session.execute(
        select(
            track.id,
            track.path,
            track.size_bytes,
            track.modified_time_ns,
            func.max(history.recorded_at),
        )
        .select_from(inventory_path_history.join(track, history.inventory_record_id == track.id))
        .where(
            history.normalized_path == key,
            history.reason.in_(reasons),
            track.status != "unavailable",
            track.normalized_path != key,
        )
        # Repeated departures by one song are still one match. Use its last departure.
        .group_by(track.id, track.path, track.size_bytes, track.modified_time_ns)
        .order_by(track.id)
        .limit(2)
    ).all()
    if len(matches) > 1:
        return None, f"{path.name} has ambiguous moves in inventory history."
    if not matches:
        return None, f"{path.name} is missing and has no proved current location."
    identifier, current, size, modified, left = matches[0]
    target = Path(current)
    if not target.is_absolute() or not _in_library(target, roots):
        return None, f"The current location of {path.name} is outside the library."
    if not _verified_target(target, size, modified):
        return None, f"The current location of {path.name} changed or is outside the library."
    return _Move(identifier, target, size, modified, _utc_epoch_ns(left.replace(tzinfo=UTC))), ""


def preview_kodi_playlist_repair(
    factory: SessionFactory, source: KodiPlaylistSource
) -> CatchUpPlan:
    """Read only the configured folder, and seal edits and the inventory proof shown."""
    if source.folder is None:
        return CatchUpPlan((), (), {}, (PlaylistProblem(None, BLANK_REASON, "folder"),))
    from beatneat.application.kodi_playlist_recovery import pending

    folder = source.folder.absolute()
    waiting = [
        PlaylistProblem(pin.path, pin.reason)
        for pin in pending(factory, waiting_only=False)
        if pin.path.parent == folder
    ]
    held = {problem.path for problem in waiting}
    try:
        listing = list_kodi_playlist_folder(folder)
    except KodiFolderUnavailable as error:
        problem = PlaylistProblem(folder, source.not_checked(error.reason), "folder")
        return CatchUpPlan((), (), {}, (*waiting, problem))

    problems: list[PlaylistProblem] = waiting
    edits: list[PlaylistEdit] = []
    changes: dict[Path, Path] = {}
    edit_changes: list[tuple[tuple[str, str], ...]] = []
    proof: dict[str, tuple[int, str, int, int]] = {}
    inspected: dict[Path, tuple[_Move | None, str | _ReusedName]] = {}
    settled: list[str] = []
    bytes_left, entries_left = _MAX_BYTES, _MAX_ENTRIES
    unlisted = 0
    unread = [str(path) for path in listing.playlists if path in held]

    def report(path: Path, reason: str) -> None:
        nonlocal unlisted
        if len(problems) < _MAX_PROBLEMS:
            problems.append(PlaylistProblem(path, reason))
            return
        unlisted += 1
        if problems[-1].path is not None:
            problems[-1] = PlaylistProblem(None, "More Kodi playlist problems were found.")
            unlisted += 1

    def not_read(path: Path, reason: str) -> None:
        unread.append(str(path))
        report(path, reason)

    for path in listing.smart_playlists:
        not_read(path, "Kodi smart playlists (XSP) are unsupported. Edit their rules in Kodi.")

    with factory() as session:
        roots = _library_roots(session)
        for number, path in enumerate(listing.playlists):
            if path in held:
                continue
            maximum = min(MAX_PLAYLIST_BYTES, bytes_left)
            if maximum <= 0 or entries_left <= 0 or len(edits) >= MAX_PLAYLIST_EDITS:
                report(path, "The Kodi playlist check reached its read or change limit here.")
                unread.extend(str(rest) for rest in listing.playlists[number:] if rest not in held)
                break
            try:
                snapshot, data = read_sidecar_file(path, maximum_bytes=maximum)
            except SidecarReadLimitError as error:
                bytes_left -= error.bytes_read
                not_read(path, "The playlist exceeds the remaining file-read limit.")
                continue
            except (CompanionFileError, MetadataMutationError, OSError):
                bytes_left -= maximum
                not_read(path, "The playlist could not be read and verified.")
                continue
            bytes_left -= len(data)
            try:
                entries = mapped_playlist_entries(path, data, source.form, limit=entries_left)
            except PlaylistFormatError as error:
                not_read(path, str(error))
                continue
            entries_left -= len(entries)
            moves: dict[Path, _Move] = {}
            unresolved = False
            for line, mapped in entries:
                if mapped is None:
                    unresolved = True
                    report(path, f"Line {line} is outside the mapped Kodi folders or unsupported.")
                    continue
                if mapped not in inspected:
                    inspected[mapped] = _current_move(session, mapped, roots)
                match, reason = inspected[mapped]
                if isinstance(reason, _ReusedName):
                    if snapshot.identity.modified_time_ns >= reason.left_ns:
                        continue
                    reason = reason.reason
                if reason:
                    unresolved = True
                    report(path, f"Line {line}. {reason}")
                if match is not None:
                    moves[mapped] = match
            try:
                edit = plan_playlist_contents(
                    folder,
                    snapshot,
                    data,
                    {old: match.path for old, match in moves.items()},
                    form=source.form,
                )
            except PlaylistFormatError as error:
                report(path, str(error))
                continue
            if edit is None:
                if not unresolved:
                    settled.append(str(path))
                continue
            edits.append(edit)
            edits_by_key = {edit.source_key(entry) for entry in edit.entries}
            actual: list[tuple[str, str]] = []
            for old, match in sorted(moves.items()):
                if normalize_path(old) in edits_by_key:
                    before, after = str(old), str(match.path)
                    actual.append((before, after))
                    changes[old] = match.path
                    proof[before] = (match.track_id, after, match.size, match.modified_ns)
            edit_changes.append(tuple(actual))

    plan = CatchUpPlan(
        (),
        tuple(edits),
        changes,
        tuple(problems),
        tuple(settled),
        edit_changes=tuple(edit_changes),
        unread=tuple(unread),
        unlisted_problems=unlisted,
    )
    if not edits:
        return plan
    payload = {
        "operation": "kodi.playlists.repair",
        "edits": [edit.document() for edit in edits],
        "moves": proof,
        "per_playlist": edit_changes,
        "problems": [problem.document() for problem in problems],
    }
    confirmation = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return replace(plan, confirmation_id=confirmation)


def saved_kodi_playlist_source(settings: UserSettings, device: str) -> KodiPlaylistSource:
    """Select one enabled device by the name its configuration shows."""
    sources = [
        source
        for source in kodi_playlist_sources(settings)
        if source.name.casefold() == device.strip().casefold()
    ]
    if len(sources) != 1:
        raise ValueError("Choose one enabled Kodi device with mapped folders by its unique name.")
    return sources[0]


def unread_folder(plan: CatchUpPlan) -> str:
    """Why the playlist folder itself could not be read ("" when it was)."""

    return next((problem.reason for problem in plan.problems if problem.kind == "folder"), "")


def apply_kodi_playlist_repair(
    factory: SessionFactory, device: str, confirmation_id: str
) -> CatchUpResult:
    """Apply the exact Kodi playlist repair using the shared verified backup and Undo."""

    def prepare() -> tuple[UserSettings, CatchUpPlan]:
        with factory() as session:
            settings = UserSettingsRepository(session).load()
        source = saved_kodi_playlist_source(settings, device)
        plan = preview_kodi_playlist_repair(factory, source)
        if not plan.edits and (away := unread_folder(plan)):
            # 0.9.9: a folder that is away is no change of the playlists.
            raise ValueError(f"{away} Nothing was changed.")
        return settings, plan

    return apply_confirmed_playlist_plan(factory, confirmation_id, prepare)
