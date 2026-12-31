"""Audit and recoverable quarantine of folder-level album art in mixed-album folders (0.7.43).

``FolderArtAuditService`` is read-only: it lists the folder-level images Plex or Windows Media
Player treat as album art (``domain/folder_art.py``), counts the albums of the folder's tracks
(inventory first, the file's own tags for tracks the inventory does not hold current) and
classifies the folder as single-album or mixed-album.

``FolderArtQuarantine`` moves one previewed image out of a mixed-album folder the way Library
Delete removes a file (``application/duplicate_recycle.py``): a network file is copied to verified
managed recovery (SHA-256 receipt) and only then removed; a local file goes to the Windows Recycle
Bin. Hidden, system and read-only attributes are recorded and restored by Undo.

``FolderArtJournal`` records every quarantine and restore in the append-only
``duplicate_recovery_events`` journal (kind ``library_delete`` and ``duplicate_restore``,
``details.artifact == "folder_art"``), one operation per folder (at most
``MAX_FILES_PER_OPERATION`` images each). STARTED carries the plan, so an interrupted operation is
still visible with the planned recovery path of every image.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field, replace
from itertools import batched
from pathlib import Path
from typing import Any, Final, Literal, cast
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.application import exact_files
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    RemovalDestination,
    _copy_verified,
    _stable_identity,
    is_network_path,
    restore_staging,
)
from beatneat.application.home_overview import plural
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.restored_file import release_recovery_copy, shown_notices
from beatneat.audio.media import inspect_media, is_library_media_path
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.models import DuplicateRecoveryEventModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.domain.folder_art import (
    FolderAlbum,
    FolderArtKind,
    FolderClassification,
    classify_folder,
    folder_art_kind,
    summarize_albums,
)


def send2trash(path: object) -> None:
    """Move ``path`` to the Recycle Bin (0.8.64: the library loads on the first use, not at the
    desktop's start)."""

    from send2trash import send2trash as recycle  # type: ignore[import-untyped]

    recycle(path)


FOLDER_ART_ARTIFACT: Final = "folder_art"
FOLDER_ART_RECOVERY_NAMESPACE: Final = "folder-art-recovery"
MAX_FILES_PER_OPERATION: Final = 24
MAX_IMAGE_BYTES: Final = 25_000_000
# 0.9.9: Folder artwork compares no covers in a folder with more tracks.
MAX_COMPARED_TRACKS: Final = 256
_INVENTORY_CHUNK: Final = 400
_FILE_ATTRIBUTE_READONLY: Final = 0x1
_FILE_ATTRIBUTE_HIDDEN: Final = 0x2
_FILE_ATTRIBUTE_SYSTEM: Final = 0x4
_FILE_ATTRIBUTE_ARCHIVE: Final = 0x20
_FILE_ATTRIBUTE_REPARSE_POINT: Final = 0x400
_FILE_ATTRIBUTE_NOT_CONTENT_INDEXED: Final = 0x2000
_RESTORABLE_ATTRIBUTES: Final = (
    _FILE_ATTRIBUTE_READONLY
    | _FILE_ATTRIBUTE_HIDDEN
    | _FILE_ATTRIBUTE_SYSTEM
    | _FILE_ATTRIBUTE_ARCHIVE
    | _FILE_ATTRIBUTE_NOT_CONTENT_INDEXED
)

# 0.9.10: the window finds its own words by this sentence (``ui/change_undo.images_back``).
_PLACE_TAKEN: Final = "A file is still at this place, so nothing is restored over it."

ImageFingerprint = Callable[[bytes], str | None]
TagInspector = Callable[[Path], Any]


class FolderArtError(RuntimeError):
    """A folder-art quarantine or restore could not be proven safe."""


class NoLibraryRootError(ValueError):
    """A whole-library folder-art audit found no available library root to walk. ``away`` (0.9.9):
    the saved library folders that can't be reached; none when no library folder is saved."""

    def __init__(self, message: str, away: Sequence[Path] = ()) -> None:
        super().__init__(message)
        self.away = tuple(away)


@dataclass(frozen=True, slots=True)
class FolderArtFile:
    """One folder-level image Plex or Windows Media Player shows as album art."""

    path: Path
    name: str
    kind: FolderArtKind
    size_bytes: int
    modified_time_ns: int
    file_attributes: int = 0

    @property
    def hidden(self) -> bool:
        return bool(self.file_attributes & _FILE_ATTRIBUTE_HIDDEN)

    @property
    def system(self) -> bool:
        return bool(self.file_attributes & _FILE_ATTRIBUTE_SYSTEM)

    @property
    def readonly(self) -> bool:
        return bool(self.file_attributes & _FILE_ATTRIBUTE_READONLY)

    def document(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "name": self.name,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "file_attributes": self.file_attributes,
            "hidden": self.hidden,
            "system": self.system,
            "readonly": self.readonly,
        }


@dataclass(frozen=True, slots=True)
class FolderListing:
    """One directory read: its folder art, library audio files and subfolders."""

    folder: Path
    art_files: tuple[FolderArtFile, ...]
    audio_files: tuple[tuple[Path, int, int], ...]
    subfolders: tuple[Path, ...] = ()
    error: str | None = None


@dataclass(frozen=True, slots=True)
class FolderArtFolder:
    """The audit of one folder that holds folder-level art."""

    folder: Path
    classification: FolderClassification
    manual_lane: bool
    eligible_for_quarantine: bool
    skip_reason: str | None
    art_files: tuple[FolderArtFile, ...]
    audio_track_count: int
    inventoried_track_count: int
    tag_fallback_track_count: int
    unread_track_count: int
    album_count: int
    album_title_count: int
    albums_without_embedded_cover: int
    tracks_without_embedded_cover: int
    untitled_track_count: int
    albums: tuple[FolderAlbum, ...]

    def document(self, *, include_albums: bool = True) -> dict[str, object]:
        value: dict[str, object] = {
            "folder": str(self.folder),
            "classification": self.classification,
            "manual_lane": self.manual_lane,
            "eligible_for_quarantine": self.eligible_for_quarantine,
            "skip_reason": self.skip_reason,
            "art_files": [item.document() for item in self.art_files],
            "art_file_count": len(self.art_files),
            "art_bytes": sum(item.size_bytes for item in self.art_files),
            "audio_track_count": self.audio_track_count,
            "inventoried_track_count": self.inventoried_track_count,
            "tag_fallback_track_count": self.tag_fallback_track_count,
            "unread_track_count": self.unread_track_count,
            "album_count": self.album_count,
            "album_title_count": self.album_title_count,
            "albums_without_embedded_cover": self.albums_without_embedded_cover,
            "tracks_without_embedded_cover": self.tracks_without_embedded_cover,
            "untitled_track_count": self.untitled_track_count,
        }
        if include_albums:
            value["albums"] = [
                {
                    "album_artist": album.album_artist,
                    "album": album.album,
                    "track_count": album.track_count,
                    "embedded_cover_track_count": album.embedded_cover_track_count,
                    "without_embedded_cover": album.without_embedded_cover,
                }
                for album in self.albums
            ]
        return value


@dataclass(frozen=True, slots=True)
class FolderArtAudit:
    """Folders with folder art found by one audit, in folder order."""

    folders: tuple[FolderArtFolder, ...]
    folders_scanned: int
    folders_without_art: tuple[Path, ...]
    errors: tuple[tuple[Path, str], ...]
    truncated: bool
    elapsed_seconds: float
    # 0.9.9: the folders a ``truncated`` walk knew of and did not get to.
    folders_not_scanned: int = 0


# 0.9.9: what the folder's listing and tags say of its cover. "compare": only its covers can tell.
type FolderFinding = Literal[
    "shared",
    "compare",
    "nothing",
    "not_repairable",
    "by_hand",
    "no_single_album",
    "too_many",
    "unreadable",
    "unreachable",
]
# These are no answer: the covers of such a folder were not compared.
UNREAD_FINDINGS: Final[frozenset[FolderFinding]] = frozenset(
    {"by_hand", "no_single_album", "too_many", "unreadable", "unreachable"}
)


def folder_finding(facts: Mapping[str, Any]) -> FolderFinding:
    """The one rule for a folder's item (``FolderArtFolder.document``), for the page of Folder
    artwork and for the deep check of the Library check-up (0.9.9)."""

    if failed := facts.get("unread"):
        return "unreachable" if failed == "unreachable" else "unreadable"
    if facts["classification"] == "no_audio":
        return "nothing"
    if facts.get("eligible_for_quarantine"):
        return "shared"
    several = facts["classification"] == "mixed_album" or int(facts["album_count"]) > 1
    if several and not facts.get("art_files"):
        # No image is shared (any more). An album without a cover of its own still has none.
        return "not_repairable" if facts.get("albums_without_embedded_cover") else "nothing"
    if facts["manual_lane"]:
        return "by_hand"
    if several:
        return "not_repairable"
    if int(facts.get("audio_track_count", 0)) > MAX_COMPARED_TRACKS:
        return "too_many"
    if facts["unread_track_count"]:
        return "unreadable"
    if facts["album_count"] != 1 or facts["untitled_track_count"]:
        return "no_single_album"
    return "compare"


def unread_folder(folder: Path, message: str, *, away: bool = False) -> dict[str, object]:
    """The item of a folder that could not be listed: no facts, and why (0.9.9)."""

    empty = FolderArtFolder(
        folder=folder,
        classification="no_audio",
        manual_lane=False,
        eligible_for_quarantine=False,
        skip_reason="unreadable",
        art_files=(),
        audio_track_count=0,
        inventoried_track_count=0,
        tag_fallback_track_count=0,
        unread_track_count=0,
        album_count=0,
        album_title_count=0,
        albums_without_embedded_cover=0,
        tracks_without_embedded_cover=0,
        untitled_track_count=0,
        albums=(),
    )
    reason = "unreachable" if away else "unreadable"
    return {**empty.document(), "unread": reason, "unread_message": message}


def _skip_reason(classification: FolderClassification, manual_lane: bool) -> str | None:
    if manual_lane:
        return "manual_lane"
    if classification == "mixed_album":
        return None
    return {
        "single_album": "single_album_folder",
        "no_album_tags": "no_album_tags",
        "no_audio": "no_audio_tracks",
    }[classification]


class FolderArtAuditService:
    """Find folder-level album art and classify its folder without changing anything."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        inspect: TagInspector | None = None,
        max_tag_reads_per_folder: int = 256,
        workers: int = 8,
        intake_folders: Sequence[str | Path],
    ) -> None:
        self._session_factory = session_factory
        self._inspect = inspect or (lambda path: inspect_media(path))
        self._max_tag_reads = max(0, max_tag_reads_per_folder)
        self._workers = max(1, min(int(workers), 16))
        self._intake_folders = tuple(intake_folders)

    # -- reading one folder -------------------------------------------------------------------

    def list_folder(self, folder: Path) -> FolderListing:
        """Read one directory (never following links); errors are returned, not raised."""

        art: list[FolderArtFile] = []
        audio: list[tuple[Path, int, int]] = []
        subfolders: list[Path] = []
        refused = ""
        try:
            with os.scandir(folder) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_symlink() or entry.is_junction():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.name.startswith("."):
                                subfolders.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        kind = folder_art_kind(entry.name)
                        if kind is None and not is_library_media_path(entry.name):
                            continue
                        identity = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        refused = refused or exc.strerror or type(exc).__name__
                        continue
                    attributes = int(getattr(identity, "st_file_attributes", 0) or 0)
                    if attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if kind is not None:
                        art.append(
                            FolderArtFile(
                                path=Path(entry.path),
                                name=entry.name,
                                kind=kind,
                                size_bytes=identity.st_size,
                                modified_time_ns=identity.st_mtime_ns,
                                file_attributes=attributes,
                            )
                        )
                    else:
                        audio.append((Path(entry.path), identity.st_size, identity.st_mtime_ns))
        except OSError as exc:
            return FolderListing(
                folder=folder,
                art_files=(),
                audio_files=(),
                error=exc.strerror or type(exc).__name__,
            )
        art.sort(key=lambda item: item.name.casefold())
        audio.sort(key=lambda item: item[0].name.casefold())
        subfolders.sort(key=lambda item: item.name.casefold())
        return FolderListing(
            folder=folder,
            art_files=tuple(art),
            audio_files=tuple(audio),
            subfolders=tuple(subfolders),
            # 0.9.9: a folder whose files are all refused is not an empty one.
            error=None if art or audio else refused or None,
        )

    def analyze(
        self, listing: FolderListing, *, excluded_roots: Sequence[Path] = ()
    ) -> FolderArtFolder:
        """Count the albums of a listed folder's tracks and classify the folder."""

        current = self._inventory_tags(listing.audio_files)
        tracks: list[tuple[str | None, str | None, str | None, bool]] = []
        fallback = 0
        unread = 0
        for path, _size, _mtime in listing.audio_files:
            tags = current.get(normalize_path(path))
            if tags is None:
                if fallback >= self._max_tag_reads:
                    unread += 1
                    continue
                fallback += 1
                tags = self._file_tags(path)
                if tags is None:
                    unread += 1
                    continue
            tracks.append(tags)
        albums, untitled = summarize_albums(tracks)
        classification = classify_folder(
            audio_track_count=len(listing.audio_files),
            album_title_keys=(album.title_key for album in albums),
        )
        manual_lane = is_manual_lane(listing.folder, self._intake_folders) or (
            bool(excluded_roots) and is_manual_lane(listing.folder, excluded_roots)
        )
        reason = _skip_reason(classification, manual_lane)
        if reason is None and not listing.art_files:
            reason = "no_folder_art"
        return FolderArtFolder(
            folder=listing.folder,
            classification=classification,
            manual_lane=manual_lane,
            eligible_for_quarantine=reason is None,
            skip_reason=reason,
            art_files=listing.art_files,
            audio_track_count=len(listing.audio_files),
            inventoried_track_count=len(listing.audio_files) - fallback - unread,
            tag_fallback_track_count=fallback,
            unread_track_count=unread,
            album_count=len(albums),
            album_title_count=len({album.title_key for album in albums}),
            albums_without_embedded_cover=sum(album.without_embedded_cover for album in albums),
            tracks_without_embedded_cover=sum(not track[3] for track in tracks),
            untitled_track_count=untitled,
            albums=albums,
        )

    def analyze_folder(
        self, folder: Path, *, excluded_roots: Sequence[Path] = ()
    ) -> FolderArtFolder | None:
        """Analyze one folder; ``None`` when it holds no folder art (or cannot be read)."""

        listing = self.list_folder(folder)
        if listing.error is not None or not listing.art_files:
            return None
        return self.analyze(listing, excluded_roots=excluded_roots)

    # -- audits ---------------------------------------------------------------------------------

    def audit_folders(
        self,
        folders: Iterable[Path],
        *,
        excluded_roots: Sequence[Path] = (),
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> FolderArtAudit:
        """Audit exactly these folders (not their subfolders)."""

        started = time.monotonic()
        ordered = list(dict.fromkeys(_absolute(folder) for folder in folders))
        results: list[FolderArtFolder] = []
        without_art: list[Path] = []
        errors: list[tuple[Path, str]] = []

        def one(folder: Path) -> tuple[FolderListing, FolderArtFolder | None]:
            listing = self.list_folder(folder)
            if listing.error is not None or not listing.art_files:
                return listing, None
            return listing, self.analyze(listing, excluded_roots=excluded_roots)

        with ThreadPoolExecutor(
            max_workers=min(self._workers, max(1, len(ordered))),
            thread_name_prefix="folder-art-audit",
        ) as executor:
            for index, (listing, analysis) in enumerate(
                (result for part in batched(ordered, 256) for result in executor.map(one, part)),
                start=1,
            ):
                if listing.error is not None:
                    errors.append((listing.folder, listing.error))
                elif analysis is None:
                    without_art.append(listing.folder)
                else:
                    results.append(analysis)
                if progress is not None:
                    progress(index, len(ordered), str(listing.folder))
        return FolderArtAudit(
            folders=tuple(results),
            folders_scanned=len(ordered),
            folders_without_art=tuple(without_art),
            errors=tuple(errors),
            truncated=False,
            elapsed_seconds=round(time.monotonic() - started, 3),
        )

    def audit_roots(
        self,
        roots: Iterable[Path],
        *,
        excluded_roots: Sequence[Path] = (),
        max_folders: int | None = None,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> FolderArtAudit:
        """Walk roots recursively (no links, no dot-folders) and audit folders with art."""

        started = time.monotonic()
        frontier = _outermost(_absolute(root) for root in roots)
        seen: set[str] = set()
        results: list[FolderArtFolder] = []
        errors: list[tuple[Path, str]] = []
        scanned = not_scanned = 0
        truncated = False

        def one(folder: Path) -> tuple[FolderListing, FolderArtFolder | None]:
            listing = self.list_folder(folder)
            if listing.error is not None or not listing.art_files:
                return listing, None
            return listing, self.analyze(listing, excluded_roots=excluded_roots)

        with ThreadPoolExecutor(
            max_workers=self._workers, thread_name_prefix="folder-art-walk"
        ) as executor:
            while frontier and not truncated:
                batch: list[Path] = []
                for place, folder in enumerate(frontier):
                    key = os.path.normcase(str(folder))
                    if key in seen:
                        continue
                    seen.add(key)
                    if max_folders is not None and scanned + len(batch) >= max_folders:
                        truncated = True
                        not_scanned = len(frontier) - place
                        break
                    batch.append(folder)
                next_frontier: list[Path] = []
                for listing, analysis in (
                    result for part in batched(batch, 256) for result in executor.map(one, part)
                ):
                    scanned += 1
                    if listing.error is not None:
                        errors.append((listing.folder, listing.error))
                    elif analysis is not None:
                        results.append(analysis)
                    next_frontier.extend(listing.subfolders)
                    if progress is not None and (scanned % 50 == 0 or scanned == 1):
                        progress(scanned, None, str(listing.folder))
                frontier = next_frontier
        if truncated:
            not_scanned += len(frontier)
        results.sort(key=lambda item: os.path.normcase(str(item.folder)))
        if progress is not None:
            progress(scanned, scanned, "")
        return FolderArtAudit(
            folders=tuple(results),
            folders_scanned=scanned,
            folders_without_art=(),
            errors=tuple(errors),
            truncated=truncated,
            elapsed_seconds=round(time.monotonic() - started, 3),
            folders_not_scanned=not_scanned,
        )

    # -- tags --------------------------------------------------------------------------------

    def _inventory_tags(
        self, audio_files: Sequence[tuple[Path, int, int]]
    ) -> dict[str, tuple[str | None, str | None, str | None, bool]]:
        """Inventory tags of audio files whose inventory row is current (same size and mtime)."""

        identities = {normalize_path(path): (size, mtime) for path, size, mtime in audio_files}
        keys = list(identities)
        found: dict[str, tuple[str | None, str | None, str | None, bool]] = {}
        if not keys:
            return found
        with self._session_factory() as session:
            for start in range(0, len(keys), _INVENTORY_CHUNK):
                chunk = keys[start : start + _INVENTORY_CHUNK]
                rows = session.execute(
                    select(
                        InventoryRecordModel.normalized_path,
                        InventoryRecordModel.size_bytes,
                        InventoryRecordModel.modified_time_ns,
                        InventoryRecordModel.album_artist,
                        InventoryRecordModel.artist,
                        InventoryRecordModel.album,
                        InventoryRecordModel.artwork_count,
                    ).where(
                        InventoryRecordModel.normalized_path.in_(chunk),
                        # 0.9.9: a track the scan could not read is not one without an album.
                        InventoryRecordModel.status.not_in(("unavailable", "error")),
                    )
                ).all()
                for row in rows:
                    if identities.get(row.normalized_path) != (
                        row.size_bytes,
                        row.modified_time_ns,
                    ):
                        continue
                    found[row.normalized_path] = (
                        row.album_artist,
                        row.artist,
                        row.album,
                        bool(row.artwork_count),
                    )
        return found

    def _file_tags(self, path: Path) -> tuple[str | None, str | None, str | None, bool] | None:
        try:
            result = self._inspect(path)
            metadata = result.metadata
        except Exception:  # an unreadable file only leaves its album unknown
            return None
        if getattr(result, "status", "") == "error" and not getattr(metadata, "album", None):
            return None
        artists = getattr(metadata, "artists", ()) or ()
        return (
            getattr(metadata, "album_artist", None),
            "; ".join(str(artist) for artist in artists) or None,
            getattr(metadata, "album", None),
            bool(getattr(metadata, "artwork_count", 0)),
        )


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


def _outermost(roots: Iterable[Path]) -> list[Path]:
    """Drop a root that sits inside another root."""

    ordered = sorted(
        {os.path.normcase(str(root)): root for root in roots}.values(),
        key=lambda root: (len(root.parts), os.path.normcase(str(root))),
    )
    kept: list[Path] = []
    for root in ordered:
        key = os.path.normcase(str(root)).rstrip("\\/") + os.sep
        if any(
            key.startswith(os.path.normcase(str(outer)).rstrip("\\/") + os.sep) for outer in kept
        ):
            continue
        kept.append(root)
    return kept


# -- quarantine ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class QuarantineMember:
    """One previewed folder image bound by its exact identity."""

    folder: Path
    path: Path
    name: str
    kind: FolderArtKind
    size_bytes: int
    modified_time_ns: int
    file_attributes: int

    def recovery_path(self, root: Path, batch_id: str, operation_id: str, index: int) -> Path:
        """The same exact name for the preview and the verified move."""
        return (
            root
            / FOLDER_ART_RECOVERY_NAMESPACE
            / batch_id
            / operation_id
            / f"{index:03d}"
            / self.path.name
        )

    def document(self) -> dict[str, object]:
        return {
            "folder": str(self.folder),
            "path": str(self.path),
            "name": self.name,
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "modified_time_ns": self.modified_time_ns,
            "file_attributes": self.file_attributes,
        }

    @classmethod
    def from_art(cls, folder: Path, art: FolderArtFile) -> QuarantineMember:
        return cls(
            folder=folder,
            path=art.path,
            name=art.name,
            kind=art.kind,
            size_bytes=art.size_bytes,
            modified_time_ns=art.modified_time_ns,
            file_attributes=art.file_attributes,
        )


class FolderArtQuarantine:
    """Move previewed folder images to recoverable storage and restore them exactly."""

    def __init__(
        self,
        *,
        fingerprint: ImageFingerprint | None = None,
        network_path: Callable[[Path], bool] | None = None,
        recycle: Callable[[str], None] | None = None,
    ) -> None:
        self._fingerprint = fingerprint
        self._network_path = network_path or is_network_path
        self._recycle = recycle or send2trash

    def is_network(self, path: Path) -> bool:
        return self._network_path(path)

    def quarantine(
        self,
        member: QuarantineMember,
        *,
        recovery_directory: Path | None,
        batch_id: str,
        operation_id: str,
        index: int,
        managed_recovery: bool = False,
        expected_destination: RemovalDestination | None = None,
    ) -> dict[str, object]:
        """Move one unchanged image; returns its receipt. Raises ``FolderArtError``.

        ``managed_recovery`` (0.7.70, an automatic move): a local image goes to verified managed
        recovery too, never the Recycle Bin, so ``library.folder_art.restore`` can undo it.
        """

        source = member.path
        if folder_art_kind(source.name) is None or is_library_media_path(source.name):
            raise FolderArtError("Only a folder-art image can be quarantined.")
        try:
            _assert_no_reparse_components(source.parent)
        except (MetadataMutationError, OSError) as exc:
            raise FolderArtError("The image folder must be available without links.") from exc
        try:
            identity = source.lstat()
        except OSError as exc:
            raise FolderArtError("The image is no longer available.") from exc
        attributes = int(getattr(identity, "st_file_attributes", 0) or 0)
        if (
            stat.S_ISLNK(identity.st_mode)
            or not stat.S_ISREG(identity.st_mode)
            or attributes & _FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise FolderArtError("Only a regular image file can be quarantined.")
        if (identity.st_size, identity.st_mtime_ns) != (
            member.size_bytes,
            member.modified_time_ns,
        ):
            raise FolderArtError("The image changed after the preview; audit the folder again.")
        data = _read_bounded(source)
        sha256 = hashlib.sha256(data).hexdigest() if data is not None else _sha256_path(source)
        image_fingerprint = (
            self._fingerprint(data) if data is not None and self._fingerprint else None
        )
        receipt: dict[str, object] = {
            **member.document(),
            "file_attributes": attributes,
            "sha256": sha256,
            "image_fingerprint": image_fingerprint,
        }
        network = self._network_path(source)
        if expected_destination == "windows_recycle_bin" and network:
            raise FolderArtError("The image destination changed. Preview the removal again.")
        if managed_recovery or network or expected_destination == "managed_recovery":
            if recovery_directory is None:
                raise FolderArtError(
                    "Managed recovery requires a configured backup folder for recoverable "
                    "quarantine; the image was not changed."
                )
            recovery_path = member.recovery_path(recovery_directory, batch_id, operation_id, index)
            _move_to_recovery(
                source, recovery_path, member=member, expected_sha256=sha256, approved=identity
            )
            receipt.update(destination="managed_recovery", recovery_path=str(recovery_path))
            return receipt
        try:
            exact_files.recycle(
                source, self._recycle, expected=(member.size_bytes, sha256), approved=identity
            )
        except exact_files.Changed as exc:
            raise FolderArtError(str(exc)) from exc
        except OSError as exc:
            raise FolderArtError(
                f'Windows could not move "{source}" safely. Check the folder and the Recycle Bin.'
            ) from exc
        receipt.update(destination="windows_recycle_bin", recovery_path=None)
        return receipt

    @staticmethod
    def restore(receipt: dict[str, Any], *, operation_id: str | None = None) -> dict[str, object]:
        """Restore one managed-recovery image to its exact path and attributes.

        ``operation_id``: the journaled restore, for the name of its hidden copy."""

        if receipt.get("destination") != "managed_recovery":
            raise FolderArtError(
                "This image went to the Windows Recycle Bin; restore it from there."
            )
        target = Path(str(receipt.get("path", "")))
        recovery_value = receipt.get("recovery_path")
        expected = receipt.get("sha256")
        size = receipt.get("size_bytes")
        if (
            not isinstance(recovery_value, str)
            or not isinstance(expected, str)
            or not isinstance(size, int)
            or not target.name
        ):
            raise FolderArtError("The quarantine receipt is incomplete.")
        from beatneat.platform_paths import managed_path

        recovery = managed_path(Path(recovery_value))
        if target.exists():
            raise FolderArtError(_PLACE_TAKEN)
        try:
            recovered = _stable_identity(recovery)
        except (OSError, DuplicateRecycleError) as exc:
            raise FolderArtError("The recovery copy is missing or unreadable.") from exc
        if recovered[0] != size or recovered[2] != expected:
            raise FolderArtError("The recovery copy no longer matches its verified receipt.")
        if not target.parent.is_dir():
            raise FolderArtError("The original folder no longer exists.")
        staging = restore_staging(target, operation_id or uuid4().hex)
        created = None
        proof = size, expected
        try:
            _copy_verified(recovery, staging)
            created = staging.lstat()
            if target.exists():
                raise FolderArtError(_PLACE_TAKEN)
            attributes = receipt.get("file_attributes")
            exact_files.move(
                staging,
                target,
                proof,
                approved=created,
                picture_attributes=attributes & _RESTORABLE_ATTRIBUTES
                if isinstance(attributes, int)
                else 0,
            )
            restored = _stable_identity(target)
            if restored[0] != size or restored[2] != expected:
                raise FolderArtError("The restored image failed exact verification.")
        except Exception as exc:
            if created is not None:
                with suppress(OSError):
                    exact_files.retire(staging, proof, approved=created)
            if isinstance(exc, FolderArtError):
                raise
            raise FolderArtError(
                "The image could not be restored; its verified recovery copy was kept."
            ) from exc
        notice = release_recovery_copy(target, proof, recovery)
        for directory in (recovery.parent, recovery.parent.parent, recovery.parent.parent.parent):
            with suppress(OSError):
                directory.rmdir()
        return {
            "path": str(target),
            "size_bytes": size,
            "sha256": expected,
            **({} if notice is None else {"notice": notice}),
        }


def _read_bounded(path: Path) -> bytes | None:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_IMAGE_BYTES + 1)
    except OSError as exc:
        raise FolderArtError("The image could not be read.") from exc
    return None if len(data) > MAX_IMAGE_BYTES else data


def _sha256_path(path: Path) -> str:
    try:
        return _stable_identity(path)[2]
    except (OSError, DuplicateRecycleError) as exc:
        raise FolderArtError("The image could not be read.") from exc


def _move_to_recovery(
    source: Path,
    recovery_path: Path,
    *,
    member: QuarantineMember,
    expected_sha256: str,
    approved: os.stat_result,
) -> None:
    proof = member.size_bytes, expected_sha256
    if os.name == "nt":
        # Reject a reader that denies DELETE before making recovery copies.
        # Retirement still reopens and verifies the files after the copy.
        from beatneat.application.filesystem_safety import open_for_change

        try:
            fd = open_for_change(source, delete=True, share_delete=False)
            os.close(fd)
        except PermissionError as error:
            raise FolderArtError(f'Close the program using "{source}" and try again.') from error
        except OSError as error:
            raise FolderArtError(f'Check "{source}". The picture could not be opened.') from error
    try:
        _assert_no_reparse_components(recovery_path.parent)
        recovery_path.parent.mkdir(parents=True, exist_ok=False)
        _assert_no_reparse_components(recovery_path.parent)
    except MetadataMutationError as exc:
        raise FolderArtError("The image folder must be available without links.") from exc
    try:
        digest = _copy_verified(source, recovery_path)
        if digest != expected_sha256:
            raise FolderArtError("The image changed while its recovery copy was made.")
        with exact_files.hold(recovery_path, proof) as recovery:
            exact_files.retire(
                source,
                proof,
                approved=approved,
                modified=member.modified_time_ns,
                keep=recovery,
                readonly_picture=bool(
                    getattr(approved, "st_file_attributes", 0) & _FILE_ATTRIBUTE_READONLY
                ),
            )
        if source.exists():
            raise FolderArtError(
                "Removal from the network folder was not confirmed; the recovery copy was kept."
            )
    except (DuplicateRecycleError, FolderArtError, OSError) as exc:
        # A new file at the old name says nothing about whether the original survived.
        raise FolderArtError(
            f'Check "{source}" and the recovery folder at "{recovery_path.parent}". '
            "The image move could not be confirmed."
        ) from exc


# -- journal -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class QuarantineOperation:
    """One completed folder quarantine operation and its file receipts."""

    operation_id: str
    batch_operation_id: str
    folder: Path
    receipts: tuple[dict[str, Any], ...]
    restored_paths: frozenset[str] = field(default_factory=frozenset)

    def remaining(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            receipt
            for receipt in self.receipts
            if os.path.normcase(str(receipt.get("path", ""))) not in self.restored_paths
        )


class FolderArtJournal:
    """Folder-art operations in the append-only recoverable-removal journal."""

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory
        self._store = DuplicateRecoveryEventStore(session_factory)

    def quarantine_started(
        self,
        *,
        operation_id: str,
        batch_id: str,
        folder: Path,
        planned: Sequence[QuarantineMember],
        recovery_root: str | None,
        origin: str | None = None,
    ) -> None:
        details: dict[str, object] = {
            "artifact": FOLDER_ART_ARTIFACT,
            "batch_operation_id": batch_id,
            "folder": str(folder),
            "recovery_root": recovery_root,
            "planned": [member.document() for member in planned],
        }
        if origin is not None:
            # 0.7.70: who moved it ("full_auto_compilation_sleeve"); absent for a confirmed
            # library.folder_art.quarantine.
            details["origin"] = origin
        self._store.append(
            operation_id=operation_id,
            transaction_kind="library_delete",
            event_type="STARTED",
            source_path=folder,
            message=(
                f"Folder artwork quarantine started: {plural(len(planned), 'folder image')} of a "
                "mixed-album folder"
                + (" (a compilation's sleeve, moved by Full Auto)." if origin else ".")
            ),
            details=details,
        )

    def quarantine_finished(
        self,
        *,
        operation_id: str,
        batch_id: str,
        folder: Path,
        receipts: Sequence[dict[str, object]],
        failed: Sequence[dict[str, object]],
    ) -> None:
        event_type: Literal["COMPLETED", "FAILED"] = "COMPLETED" if receipts else "FAILED"
        managed = sum(receipt.get("destination") == "managed_recovery" for receipt in receipts)
        message = (
            f"Folder artwork quarantined: {plural(len(receipts), 'image')} moved "
            f"({managed} to verified managed recovery, {len(receipts) - managed} to the "
            f"Recycle Bin); {len(failed)} failed."
            if receipts
            else f"Folder artwork quarantine failed for {plural(len(failed), 'image')}; "
            "nothing moved."
        )
        self._store.append(
            operation_id=operation_id,
            transaction_kind="library_delete",
            event_type=event_type,
            source_path=folder,
            message=message,
            details={
                "artifact": FOLDER_ART_ARTIFACT,
                "batch_operation_id": batch_id,
                "folder": str(folder),
                "receipts": list(receipts),
                "failed": list(failed),
            },
        )

    def restore_started(self, *, restore_id: str, parent: QuarantineOperation) -> None:
        self._store.append(
            operation_id=restore_id,
            transaction_kind="duplicate_restore",
            event_type="STARTED",
            source_path=parent.folder,
            message="Folder artwork restore from managed recovery started.",
            details={
                "artifact": FOLDER_ART_ARTIFACT,
                "parent_operation_id": parent.operation_id,
                "batch_operation_id": parent.batch_operation_id,
            },
        )

    def restore_finished(
        self,
        *,
        restore_id: str,
        parent: QuarantineOperation,
        restored: Sequence[str],
        blocked: Sequence[dict[str, str]],
        notices: Sequence[str] = (),
    ) -> None:
        event_type: Literal["COMPLETED", "FAILED"] = "COMPLETED" if restored else "FAILED"
        self._store.append(
            operation_id=restore_id,
            transaction_kind="duplicate_restore",
            event_type=event_type,
            source_path=parent.folder,
            message=(
                " ".join(
                    (
                        f"Folder artwork restored: {plural(len(restored), 'image')} verified; "
                        f"{len(blocked)} not restored.",
                        *shown_notices(notices),
                    )
                )
                if restored
                else " ".join(
                    (
                        f"Folder artwork restore refused for {plural(len(blocked), 'image')}.",
                        *shown_notices(notices),
                    )
                )
            ),
            details={
                "artifact": FOLDER_ART_ARTIFACT,
                "parent_operation_id": parent.operation_id,
                "batch_operation_id": parent.batch_operation_id,
                "restored_paths": list(restored),
                "blocked": list(blocked),
                # The removal's own entry lists the place of every copy. This one has a size limit.
                **({"notices": shown_notices(notices)} if notices else {}),
            },
        )

    def operations(self, operation_id: str) -> tuple[QuarantineOperation, ...]:
        """Completed quarantine operations of one folder operation or one batch.

        Both lookups are indexed (the operation id, and the batch id since migration 0060), so
        an old quarantine is found however many newer events exist.
        """

        events = [
            *self._store.load_operation(operation_id),
            *self._store.completed_for_batch(operation_id),
        ]
        return self._with_restores(events)

    def image_restores(self, batch_ids: Iterable[str]) -> dict[str, list[tuple[str, str]]]:
        """Recovery and original paths for the images each batch can still bring back."""

        removed: list[QuarantineOperation] = []
        back: dict[str, set[str]] = {}
        for event in self._store.completed_for_batches(batch_ids):
            details = event.payload.get("details")
            if not isinstance(details, dict) or details.get("artifact") != FOLDER_ART_ARTIFACT:
                continue
            if event.transaction_kind == "duplicate_restore":
                back.setdefault(str(details.get("parent_operation_id")), set()).update(
                    os.path.normcase(str(path)) for path in details.get("restored_paths") or ()
                )
            elif (operation := _operation_from_details(event.operation_id, details)) is not None:
                removed.append(operation)
        left: dict[str, list[tuple[str, str]]] = {}
        for operation in removed:
            images = replace(
                operation, restored_paths=frozenset(back.get(operation.operation_id, ()))
            ).remaining()
            left.setdefault(operation.batch_operation_id, []).extend(
                (str(receipt["recovery_path"]), str(receipt["path"]))
                for receipt in images
                if receipt.get("destination") == "managed_recovery"
                and receipt.get("recovery_path")
                and receipt.get("path")
            )
        return left

    def latest_restorable_batch(self) -> str | None:
        """Locate the last confirmed batch if it still has managed recovery images."""

        event = self._store.latest_confirmed_folder_quarantine()
        if event is None:
            return None
        operations = self._with_restores((event,))
        if not operations:
            return None
        batch_id = operations[0].batch_operation_id
        if any(
            receipt.get("destination") == "managed_recovery"
            for operation in self.operations(batch_id)
            for receipt in operation.remaining()
        ):
            return batch_id
        return None

    def quarantined_in_folder(self, folder: Path) -> tuple[QuarantineOperation, ...]:
        """Every completed quarantine operation of one folder (restored files marked).

        Indexed by the folder (the events' source path, migration 0060).
        """

        return self._with_restores(
            self._store.completed_for_source(transaction_kind="library_delete", source_path=folder)
        )

    def _with_restores(
        self, events: Sequence[DuplicateRecoveryEvent]
    ) -> tuple[QuarantineOperation, ...]:
        seen: set[int] = set()
        parents: list[QuarantineOperation] = []
        for event in sorted(events, key=lambda item: item.sequence):
            if (
                event.sequence in seen
                or event.transaction_kind != "library_delete"
                or event.event_type != "COMPLETED"
            ):
                continue
            seen.add(event.sequence)
            details = event.payload.get("details")
            if not isinstance(details, dict) or details.get("artifact") != FOLDER_ART_ARTIFACT:
                continue
            operation = _operation_from_details(event.operation_id, details)
            if operation is not None:
                parents.append(operation)
        if not parents:
            return ()
        with self._session_factory() as session:
            restored = self._restored_paths(session, [parent.operation_id for parent in parents])
        return tuple(
            QuarantineOperation(
                operation_id=parent.operation_id,
                batch_operation_id=parent.batch_operation_id,
                folder=parent.folder,
                receipts=parent.receipts,
                restored_paths=restored.get(parent.operation_id, frozenset()),
            )
            for parent in parents
        )

    @staticmethod
    def _restored_paths(session: Session, parent_ids: Sequence[str]) -> dict[str, frozenset[str]]:
        if not parent_ids:
            return {}
        parent = func.json_extract(
            DuplicateRecoveryEventModel.payload_document, "$.details.parent_operation_id"
        )
        artifact = func.json_extract(
            DuplicateRecoveryEventModel.payload_document, "$.details.artifact"
        )
        rows = session.scalars(
            select(DuplicateRecoveryEventModel).where(
                DuplicateRecoveryEventModel.transaction_kind == "duplicate_restore",
                DuplicateRecoveryEventModel.event_type == "COMPLETED",
                artifact == FOLDER_ART_ARTIFACT,
                parent.in_(list(parent_ids)),
            )
        ).all()
        restored: dict[str, set[str]] = {}
        for row in rows:
            payload = json.loads(row.payload_document)
            details = payload.get("details") if isinstance(payload, dict) else None
            if not isinstance(details, dict):
                continue
            parent_id = details.get("parent_operation_id")
            paths = details.get("restored_paths")
            if not isinstance(parent_id, str) or not isinstance(paths, list):
                continue
            restored.setdefault(parent_id, set()).update(
                os.path.normcase(str(path)) for path in paths if isinstance(path, str)
            )
        return {key: frozenset(value) for key, value in restored.items()}


def _operation_from_details(
    operation_id: str, details: dict[str, Any]
) -> QuarantineOperation | None:
    receipts = details.get("receipts")
    batch = details.get("batch_operation_id")
    folder = details.get("folder")
    if not isinstance(receipts, list) or not isinstance(batch, str) or not isinstance(folder, str):
        return None
    return QuarantineOperation(
        operation_id=operation_id,
        batch_operation_id=batch,
        folder=Path(folder),
        receipts=tuple(
            cast(dict[str, Any], receipt) for receipt in receipts if isinstance(receipt, dict)
        ),
    )
