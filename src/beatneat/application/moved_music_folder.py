"""Compare one possible move of a whole music folder, without opening a file or a database.

Equal contents alone do not distinguish a move from a copy. Require a completed scan's
positive evidence of absence for every old record, and no other record in either tree.
The pairs are evidence for review, never permission to change paths or apply a decision.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path, PurePath, PureWindowsPath
from unicodedata import normalize

from sqlalchemy import inspect

from beatneat.application.library_manifest import ManifestEntry
from beatneat.application.media_server_settings import absolute_media_server_path
from beatneat.audio.media import is_hidden_or_staging_name, is_library_media_path
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.left_out_files import GONE, LeftOut
from beatneat.db.models import InventoryRecordModel
from beatneat.domain.naming import windows_segment_is_safe
from beatneat.filesystem.path_identity import DriveRoots


@dataclass(frozen=True, slots=True)
class FolderSnapshot:
    """A single music root, its manifest entries and the export's independent summary."""

    root: str
    entries: tuple[ManifestEntry, ...]
    files: int
    complete: bool
    error_count: int
    reused_entries: int


@dataclass(frozen=True, slots=True)
class FolderRecord:
    """A record from either tree. The reason is from LeftOut.reason, not the raw status."""

    inventory_record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    reason: str | None


@dataclass(frozen=True, slots=True)
class TrackMatch:
    """The original record and both spellings and byte identities of its track."""

    inventory_record_id: int
    before: ManifestEntry
    after: ManifestEntry


_REQUIRED_COLUMNS = frozenset(
    {"id", "path", "normalized_path", "size_bytes", "modified_time_ns", "status", "error_message"}
)


def folder_records(
    rows: Iterable[InventoryRecordModel], *, left_out: LeftOut
) -> tuple[FolderRecord, ...]:
    """Take absent records from a supplied inventory of both trees, or none on any doubt.

    Only use loaded columns: never fetch more rows or refresh expired facts. A retired row
    keeps its old display path and message but no longer holds that inventory key. Even a
    missing-file message needs a saved folder that answered and covered this path.
    """

    records: list[FolderRecord] = []
    for row in rows:
        if not _REQUIRED_COLUMNS.issubset(inspect(row).dict):
            return ()
        if not Path(row.path).is_absolute():
            return ()
        key = normalize_path(row.path)
        if (
            row.normalized_path != key
            or not any(folder.holds(key) for folder in left_out.folders.reached)
            or left_out.reason(row.path, row.status, row.error_message) != GONE
        ):
            return ()
        records.append(FolderRecord(row.id, row.path, row.size_bytes, row.modified_time_ns, GONE))
    return tuple(records)


def compare_moved_folder(
    before: FolderSnapshot,
    after: FolderSnapshot,
    *,
    inventory: tuple[FolderRecord, ...],
    scope_complete: bool,
    drive_roots: DriveRoots,
) -> tuple[TrackMatch, ...]:
    """Match by exact relative path and full file bytes, or return no pairs at all.

    The caller supplies the complete inventory of both roots, including unavailable rows,
    and known drive mappings. Set scope_complete only for exhaustive, link-free observations
    with freshly hashed files, including the original files when the old snapshot was made.
    A manifest summary alone cannot say this: its walk may skip inaccessible directories.
    """

    if scope_complete is not True or not inventory:
        return ()
    old = absolute_media_server_path(before.root)
    new = absolute_media_server_path(after.root)
    if old is None or new is None or type(old) is not type(new):
        return ()
    left, right = _root_key(old, drive_roots), _root_key(new, drive_roots)
    if left is None or right is None:
        return ()
    shared = min(len(left), len(right))
    if left[:shared] == right[:shared]:
        return ()

    originals, targets = _entries(before, old), _entries(after, new)
    if len(originals) != len(inventory) or originals.keys() != targets.keys():
        return ()
    windows = isinstance(old, PureWindowsPath)
    by_path: dict[str, FolderRecord] = {}
    seen: set[int] = set()
    for record in inventory:
        if (
            not _integers(record.inventory_record_id, record.size_bytes, record.modified_time_ns)
            or not 1 <= record.inventory_record_id <= 2**63 - 1
            or record.inventory_record_id in seen
            or record.reason != GONE
        ):
            return ()
        seen.add(record.inventory_record_id)
        path = record.path.replace("\\", "/") if windows else record.path
        by_path[path] = record

    matches: list[TrackMatch] = []
    for relative in sorted(originals):
        source, target = originals[relative], targets[relative]
        original = by_path.get((old / relative).as_posix())
        if (
            original is None
            or original.size_bytes != source.size
            or original.modified_time_ns != source.mtime_ns
            or source.size != target.size
            or source.sha256 != target.sha256
        ):
            return ()
        matches.append(TrackMatch(original.inventory_record_id, source, target))
    return tuple(matches)


def _integers(*values: int) -> bool:
    """True and 1.0 both compare equal to 1 but neither is an inventory ID or byte count."""

    return all(type(value) is int for value in values)


def _root_key(root: PurePath, drive_roots: DriveRoots) -> tuple[str, ...] | None:
    """Compare a mapped drive by its backing share, also when two drives map to it."""

    if isinstance(root, PureWindowsPath):
        shares: set[PureWindowsPath] = set()
        for share, drive in drive_roots:
            if PureWindowsPath(drive) != PureWindowsPath(root.anchor):
                continue
            mapped = absolute_media_server_path(share)
            if not isinstance(mapped, PureWindowsPath) or not mapped.drive.startswith("\\\\"):
                return None
            shares.add(mapped)
        if len(shares) > 1:
            return None
        if shares:
            root = shares.pop().joinpath(*root.parts[1:])
    return tuple(normalize("NFC", part).casefold() for part in root.parts)


def _entries(snapshot: FolderSnapshot, root: PurePath) -> dict[str, ManifestEntry]:
    if (
        snapshot.complete is not True
        or not _integers(snapshot.files, snapshot.error_count, snapshot.reused_entries)
        or snapshot.files != len(snapshot.entries)
        or snapshot.error_count != 0
        or snapshot.reused_entries != 0
    ):
        return {}
    entries: dict[str, ManifestEntry] = {}
    keys: set[str] = set()
    for entry in snapshot.entries:
        parts = entry.relative.split("/")
        key = normalize("NFC", entry.relative).casefold()
        if (
            entry.root != snapshot.root
            or key in keys
            or not _integers(entry.size, entry.mtime_ns)
            or entry.size <= 0
            or not isinstance(entry.sha256, str)
            or not re.fullmatch("[0-9a-fA-F]{64}", entry.sha256)
            or not is_library_media_path(parts[-1])
            or absolute_media_server_path(str(root / entry.relative)) is None
            or any(
                is_hidden_or_staging_name(part)
                or not windows_segment_is_safe(part, file_name=False)
                or (not isinstance(root, PureWindowsPath) and PureWindowsPath(part).is_reserved())
                for part in parts
            )
        ):
            return {}
        keys.add(key)
        entries[entry.relative] = entry
    # Sort with the boundary included: every file is immediately before its first
    # descendant, even when another name shares a prefix (one.flac, one.flac.bak).
    ordered = sorted(key + "/" for key in keys)
    if any(child.startswith(parent) for parent, child in pairwise(ordered)):
        return {}
    return entries
