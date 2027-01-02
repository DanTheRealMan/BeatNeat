"""Folder-level album art in mixed-album folders for every automation interface (0.7.43).

``library.folder_art.audit`` lists folder-level images (``Folder.jpg``, ``AlbumArtSmall.jpg``,
Windows Media Player ``AlbumArt_{GUID}_Large.jpg`` ...) and classifies their folder; it never
changes anything. ``library.folder_art.quarantine.preview``/``.execute`` move the images of
mixed-album folders to recoverable storage (exact preview, confirmation id, journal, Undo through
``library.folder_art.restore``). ``plex.folder_art.repair.preview``/``.execute`` then give every
Plex album with tracks in those folders its own poster: the cover its tracks embed (uploaded and
verified), or a refresh so Plex drops the removed folder image (albums left without a poster are
reported as needing a cover).

``FolderArtOperations.plex_overrides`` lets ``plex.compare`` report ``folder_art_override`` when a
Plex album poster is a folder image of a mixed-album folder, and ``attention_for_paths`` reports
written or synchronized tracks whose folder lends its folder art to every album in it.
``quarantine_compilation_sleeves`` (0.7.70) moves the folder images of a folder a Full
Auto batch moved off a compilation, when they show no album of the folder, to managed recovery.

The work is here rather than in ``service.py``; the service keeps thin delegating methods.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal, cast
from uuid import uuid4

from beatneat.application.folder_art import (
    FOLDER_ART_RECOVERY_NAMESPACE,
    MAX_FILES_PER_OPERATION,
    UNREAD_FINDINGS,
    FolderArtAudit,
    FolderArtAuditService,
    FolderArtError,
    FolderArtFolder,
    FolderArtJournal,
    FolderArtQuarantine,
    NoLibraryRootError,
    QuarantineMember,
    QuarantineOperation,
    folder_finding,
)
from beatneat.application.home_overview import plural
from beatneat.application.intake_inbox import is_manual_lane, saved_intake_folders
from beatneat.application.interrupted_restores import finish_waiting_restore_of
from beatneat.application.library_boundaries import available_mutation_roots, away_library_roots
from beatneat.application.moved_restores import moved_note
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.application.recovery_reservation import (
    BatchReservation,
    owns_batch_reservation,
)
from beatneat.application.restored_file import restore_notice
from beatneat.audio.id3_writer import EmbeddedArtwork
from beatneat.audio.media import is_library_media_path, read_media_embedded_front_cover
from beatneat.automation.serialization import document
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.cover_facts import hash_distance, matching_hashes
from beatneat.domain.folder_art import (
    compilations_left,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

MAX_AUDIT_ROOTS: Final = 100
MATCH_DISTANCE: Final = 8
_LISTING_CACHE_SECONDS: Final = 600.0
_LISTING_CACHE_LIMIT: Final = 50_000
_FOLDER_IMAGE_CACHE_SECONDS: Final = 30 * 24 * 60 * 60
_ATTENTION_FOLDER_LIMIT: Final = 100
_QUARANTINE_ACTION: Final = "library.folder_art.quarantine.preview"
# 0.7.70: the most tracks of one folder whose embedded covers a compilation-sleeve check reads.
_SLEEVE_CHECK_TRACK_LIMIT: Final = 64
SLEEVE_ORIGIN: Final = "full_auto_compilation_sleeve"
_REPAIR_ACTION: Final = "plex.folder_art.repair.preview"
_ROOT_AWAY: Final = "This library folder can't be reached."

AuditClassification = Literal["all", "mixed_album", "single_album", "eligible"]

# Process-wide cache of analysed folders for plex.compare and the Full Auto/Plex notices:
# (database, folder, intake membership) -> (expiry, folder mtime, analysis or None).
_ANALYSIS_CACHE: dict[tuple[str, str, bool], tuple[float, int, FolderArtFolder | None]] = {}
_ANALYSIS_CACHE_LOCK = Lock()


def invalidate_folder_art_cache(folders: Iterable[Path] | None = None) -> None:
    """Forget cached folder analyses (all of them when ``folders`` is ``None``)."""

    with _ANALYSIS_CACHE_LOCK:
        if folders is None:
            _ANALYSIS_CACHE.clear()
            return
        keys = {os.path.normcase(str(Path(folder).absolute())) for folder in folders}
        for key in [key for key in _ANALYSIS_CACHE if key[1] in keys]:
            _ANALYSIS_CACHE.pop(key, None)


def _service_helpers() -> Any:
    # Imported lazily: service.py imports this module inside its delegating methods.
    from beatneat.automation import service as service_module

    return service_module


def _absolute(path: Path) -> Path:
    return Path(path).expanduser().absolute()


def _folder_of(path: Path) -> Path:
    """The folder a path names: itself, or the one of a file. A folder that is gone stays itself
    (0.9.9: the folder above it answered for it)."""

    if path.is_dir():
        return path
    return path.parent if path.is_file() or is_library_media_path(path.name) else path


def _left_open(audit: FolderArtAudit, errors: int) -> dict[str, int]:
    """What the audit gives no answer for (0.9.9), by the rule of the Folder artwork page.
    ``covers_not_compared``: right as far as the tags say; the page also compares the covers."""

    findings = Counter(
        folder_finding(folder.document(include_albums=False)) for folder in audit.folders
    )
    return {
        "unread": errors
        + audit.folders_not_scanned
        + sum(findings[finding] for finding in UNREAD_FINDINGS),
        "unsolved": findings["not_repairable"],
        "covers_not_compared": findings["compare"],
    }


def _distinct_folders(values: Sequence[Path], *, label: str) -> list[Path]:
    if not values:
        raise ValueError("Choose at least one folder.")
    folders = [_absolute(value) for value in values]
    if len({os.path.normcase(str(folder)) for folder in folders}) != len(folders):
        raise ValueError(f"{label} must be distinct folders.")
    return folders


def _quarantine_id(batch_id: str, folder: Path, index: int) -> str:
    """One journal operation per chunk, fixed before confirmation."""
    chunk = index // MAX_FILES_PER_OPERATION
    return hashlib.sha256(f"{batch_id}:{chunk}:{folder}".encode()).hexdigest()[:32]


def _image_fingerprint(data: bytes) -> str | None:
    return cast(str | None, _service_helpers()._artwork_perceptual_hash(data))


class FolderArtOperations:
    """Folder-art audit, quarantine, restore and Plex follow-through over one service."""

    verify_delays_seconds: ClassVar[tuple[float, ...]] = (3.0, 7.0, 15.0)
    network_path: ClassVar[Callable[[Path], bool] | None] = None
    recycle: ClassVar[Callable[[str], None] | None] = None

    def __init__(self, service: AutomationService) -> None:
        self._service = service

    # -- shared helpers ------------------------------------------------------------------------

    def _auditor(self, *, intake_folders: Sequence[str]) -> FolderArtAuditService:
        return FolderArtAuditService(self._service.session_factory, intake_folders=intake_folders)

    def _quarantine(self) -> FolderArtQuarantine:
        return FolderArtQuarantine(
            fingerprint=_image_fingerprint,
            network_path=type(self).network_path,
            recycle=type(self).recycle,
        )

    def _library_roots(self) -> tuple[list[Path], list[Path]]:
        """The library folders to walk, and the saved ones that can't be reached: since the last
        scan, or already then (0.9.9)."""

        settings = self._service._settings()
        with self._service.session_factory() as session:
            saved = RootRepository(session).list_roots()
        roots = available_mutation_roots(saved, settings)
        there = [root for root in roots if root.is_dir()]
        gone = [root for root in roots if root not in there]
        if there:
            return there, [*gone, *away_library_roots(saved, roots)]
        raise NoLibraryRootError(
            f"Folder-art audit root is not an available folder: {gone[0]}"
            if gone
            else "No available library root is saved; add a scan root or pass roots.",
            away=(*gone, *away_library_roots(saved, roots)),
        )

    def _cache_scope(self) -> str:
        return os.path.normcase(str(self._service.paths.database_path))

    def cached_analysis(
        self, folder: Path, intake_folders: Sequence[str]
    ) -> FolderArtFolder | None:
        """Analysis of one folder (``None`` without folder art), cached while unchanged."""

        folder = _absolute(folder)
        key = (
            self._cache_scope(),
            os.path.normcase(str(folder)),
            is_manual_lane(folder, intake_folders),
        )
        try:
            folder_mtime = folder.stat().st_mtime_ns
        except OSError:
            return None
        now = time.monotonic()
        with _ANALYSIS_CACHE_LOCK:
            cached = _ANALYSIS_CACHE.get(key)
        if cached is not None and cached[0] > now and cached[1] == folder_mtime:
            return cached[2]
        analysis = self._auditor(intake_folders=intake_folders).analyze_folder(folder)
        with _ANALYSIS_CACHE_LOCK:
            if len(_ANALYSIS_CACHE) >= _LISTING_CACHE_LIMIT:
                _ANALYSIS_CACHE.clear()
            _ANALYSIS_CACHE[key] = (now + _LISTING_CACHE_SECONDS, folder_mtime, analysis)
        return analysis

    def _cached_analyses(self, folders: Iterable[Path]) -> dict[str, FolderArtFolder | None]:
        ordered = list(
            {
                os.path.normcase(str(_absolute(folder))): _absolute(folder) for folder in folders
            }.values()
        )
        if not ordered:
            return {}
        intake_folders = tuple(self._service._settings().intake_folders)
        with ThreadPoolExecutor(
            max_workers=min(8, len(ordered)), thread_name_prefix="folder-art-cache"
        ) as executor:
            analyses = list(
                executor.map(lambda folder: self.cached_analysis(folder, intake_folders), ordered)
            )
        return {
            os.path.normcase(str(folder)): analysis
            for folder, analysis in zip(ordered, analyses, strict=True)
        }

    def _folder_image_fingerprints(
        self, art_files: Sequence[Any]
    ) -> dict[str, tuple[str, str, str]]:
        """``path -> (fingerprint, name, kind)`` for folder images, cached by exact identity."""

        helpers = _service_helpers()
        service = self._service
        result: dict[str, tuple[str, str, str]] = {}
        missing: list[tuple[Any, str]] = []
        now = time.time()
        with service._plex_artwork_fingerprint_cache_lock:
            for art in art_files:
                identity = (
                    f"{os.path.normcase(str(art.path))}\0{art.size_bytes}\0{art.modified_time_ns}"
                )
                key = (
                    "folderart:"
                    + hashlib.sha256(identity.encode("utf-8", "surrogatepass")).hexdigest()
                )
                cached = service._plex_artwork_fingerprint_cache.get(key)
                if cached is not None and cached.expires_at > now:
                    if cached.fingerprint is not None:
                        result[str(art.path)] = (cached.fingerprint, art.name, art.kind)
                    continue
                missing.append((art, key))
        if not missing:
            return result

        def read(item: tuple[Any, str]) -> str | None:
            try:
                with Path(item[0].path).open("rb") as handle:
                    data = handle.read(25_000_001)
            except OSError:
                return None
            return None if len(data) > 25_000_000 else _image_fingerprint(data)

        with ThreadPoolExecutor(
            max_workers=min(8, len(missing)), thread_name_prefix="folder-art-image"
        ) as executor:
            fingerprints = list(executor.map(read, missing))
        with service._plex_artwork_fingerprint_cache_lock:
            for (art, key), fingerprint in zip(missing, fingerprints, strict=True):
                service._plex_artwork_fingerprint_cache[key] = (
                    helpers._PlexArtworkFingerprintCacheEntry(
                        expires_at=time.time()
                        + (_FOLDER_IMAGE_CACHE_SECONDS if fingerprint is not None else 15 * 60),
                        fingerprint=fingerprint,
                    )
                )
                if fingerprint is not None:
                    result[str(art.path)] = (fingerprint, art.name, art.kind)
        service._persist_plex_artwork_fingerprint_cache()
        return result

    def _remote_fingerprints(
        self, client: PlexClient, artwork_paths: Iterable[str], *, fresh: bool = False
    ) -> dict[str, str | None]:
        helpers = _service_helpers()
        service = self._service
        ordered = list(dict.fromkeys(artwork_paths))
        result: dict[str, str | None] = {}
        now = time.time()
        if not fresh:
            with service._plex_artwork_fingerprint_cache_lock:
                for path in ordered:
                    cached = service._plex_artwork_fingerprint_cache.get(path)
                    if cached is not None and cached.expires_at > now:
                        result[path] = cached.fingerprint
        missing = [path for path in ordered if path not in result]
        if not missing:
            return result

        def fetch(path: str) -> str | None:
            try:
                return cast(str | None, helpers._plex_artwork_fingerprint(client, path))
            except (PlexIntegrationError, OSError, RuntimeError, ValueError):
                return None

        with ThreadPoolExecutor(
            max_workers=min(8, len(missing)), thread_name_prefix="folder-art-poster"
        ) as executor:
            fetched = list(executor.map(fetch, missing))
        with service._plex_artwork_fingerprint_cache_lock:
            for path, fingerprint in zip(missing, fetched, strict=True):
                result[path] = fingerprint
                service._plex_artwork_fingerprint_cache[path] = (
                    helpers._PlexArtworkFingerprintCacheEntry(
                        expires_at=time.time()
                        + (7 * 24 * 60 * 60 if fingerprint is not None else 15 * 60),
                        fingerprint=fingerprint,
                    )
                )
        service._persist_plex_artwork_fingerprint_cache()
        return result

    def _forget_remote_fingerprints(self, artwork_paths: Iterable[str]) -> None:
        service = self._service
        removed = False
        with service._plex_artwork_fingerprint_cache_lock:
            for path in artwork_paths:
                removed = (
                    service._plex_artwork_fingerprint_cache.pop(path, None) is not None or removed
                )
        if removed:
            service._persist_plex_artwork_fingerprint_cache()

    # -- audit ---------------------------------------------------------------------------------

    def audit(
        self,
        *,
        paths: Sequence[Path] | None = None,
        roots: Sequence[Path] | None = None,
        excluded_roots: Sequence[Path] = (),
        classification: str = "all",
        limit: int | None = 500,
        offset: int = 0,
        progress: Callable[[int, int | None, str], None] | None = None,
    ) -> dict[str, Any]:
        """Read-only audit of exact folders, recursive roots, or the whole library. ``limit``
        None (0.9.9, only inside the program): every folder and every error in one answer."""

        if classification not in {"all", "mixed_album", "single_album", "eligible"}:
            raise ValueError("classification must be all, mixed_album, single_album or eligible.")
        if (limit is not None and not 1 <= limit <= 5_000) or offset < 0:
            raise ValueError("Folder-art audit pagination is outside the supported bounds.")
        if paths and roots:
            raise ValueError("Pass either paths or roots, not both.")
        excluded = [_absolute(root) for root in excluded_roots]
        intake_folders = self._service._settings().intake_folders
        auditor = self._auditor(intake_folders=intake_folders)
        away: list[Path] = []
        if paths:
            folders = list(dict.fromkeys(_folder_of(_absolute(path)) for path in paths))
            audit = auditor.audit_folders(folders, excluded_roots=excluded, progress=progress)
            mode = "paths"
            scope = [str(folder) for folder in dict.fromkeys(folders)]
        else:
            if roots:
                if len(roots) > MAX_AUDIT_ROOTS:
                    raise ValueError(f"A folder-art audit accepts at most {MAX_AUDIT_ROOTS} roots.")
                walk_roots = [_absolute(root) for root in roots]
                mode = "roots"
                missing = [str(root) for root in walk_roots if not root.is_dir()]
                if missing:
                    raise ValueError(
                        f"Folder-art audit root is not an available folder: {missing[0]}"
                    )
            else:
                walk_roots, away = self._library_roots()
                mode = "library"
            audit = auditor.audit_roots(walk_roots, excluded_roots=excluded, progress=progress)
            scope = [str(root) for root in walk_roots]
        selected = [
            folder
            for folder in audit.folders
            if classification == "all"
            or (classification == "eligible" and folder.eligible_for_quarantine)
            or folder.classification == classification
        ]
        mixed = [folder for folder in audit.folders if folder.classification == "mixed_album"]
        eligible = [folder for folder in audit.folders if folder.eligible_for_quarantine]
        by_kind: dict[str, int] = {}
        for folder in eligible:
            for art in folder.art_files:
                by_kind[art.kind] = by_kind.get(art.kind, 0) + 1
        page = selected[offset:] if limit is None else selected[offset : offset + limit]
        # 0.9.9: a library folder that is away was not checked either.
        errors = [
            *(
                {"folder": str(root), "message": _ROOT_AWAY, "reason": "unreachable"}
                for root in away
            ),
            *(
                {"folder": str(folder), "message": message, "reason": "unreadable"}
                for folder, message in audit.errors
            ),
        ]
        return {
            "mode": mode,
            "scope": scope,
            "excluded_roots": [str(root) for root in excluded],
            "classification": classification,
            "items": [folder.document() for folder in page],
            "count": len(page),
            "total": len(selected),
            "offset": offset,
            "limit": limit,
            "summary": {
                "folders_scanned": audit.folders_scanned,
                "folders_with_art": len(audit.folders),
                "mixed_album_folders": len(mixed),
                "single_album_folders": sum(
                    folder.classification == "single_album" for folder in audit.folders
                ),
                "other_folders": sum(
                    folder.classification in {"no_audio", "no_album_tags"}
                    for folder in audit.folders
                ),
                "manual_lane_folders": sum(folder.manual_lane for folder in audit.folders),
                "eligible_folders": len(eligible),
                "eligible_art_files": sum(len(folder.art_files) for folder in eligible),
                "eligible_art_bytes": sum(
                    art.size_bytes for folder in eligible for art in folder.art_files
                ),
                "eligible_art_files_by_kind": dict(sorted(by_kind.items())),
                "mixed_album_tracks": sum(folder.audio_track_count for folder in mixed),
                "mixed_album_albums": sum(folder.album_count for folder in mixed),
                "mixed_albums_without_embedded_cover": sum(
                    folder.albums_without_embedded_cover for folder in mixed
                ),
                "tag_fallback_tracks": sum(
                    folder.tag_fallback_track_count for folder in audit.folders
                ),
            },
            "folders_without_art": [str(folder) for folder in audit.folders_without_art[:1_000]],
            "errors": errors if limit is None else errors[:100],
            "error_count": len(errors),
            "truncated": audit.truncated,
            "folders_not_scanned": audit.folders_not_scanned,
            "left_open": _left_open(audit, len(errors)),
            "elapsed_seconds": audit.elapsed_seconds,
            "read_only": True,
            "next_action": _QUARANTINE_ACTION if eligible else None,
        }

    # -- quarantine ----------------------------------------------------------------------------

    def preview_quarantine(
        self,
        folders: Sequence[Path],
        *,
        excluded_roots: Sequence[Path] = (),
        progress: Callable[[int, int, str], None] | None = None,
        _room: BatchReservation | None = None,
        _nonce: str | None = None,
    ) -> dict[str, Any]:
        selected = _distinct_folders(folders, label="A folder-art quarantine")
        excluded = [_absolute(root) for root in excluded_roots]
        settings = self._service._settings()

        def told(done: int, total: int | None, text: str) -> None:
            if progress is not None:
                progress(done, total or len(selected), text)

        audit = self._auditor(intake_folders=settings.intake_folders).audit_folders(
            selected, excluded_roots=excluded, progress=told
        )
        eligible = [folder for folder in audit.folders if folder.eligible_for_quarantine]
        skipped: list[dict[str, object]] = [
            {
                "folder": str(folder.folder),
                "reason": folder.skip_reason,
                "classification": folder.classification,
                "art_file_count": len(folder.art_files),
            }
            for folder in audit.folders
            if not folder.eligible_for_quarantine
        ]
        skipped.extend(
            {"folder": str(folder), "reason": "no_folder_art"}
            for folder in audit.folders_without_art
        )
        skipped.extend(
            {"folder": str(folder), "reason": "unreadable", "message": message}
            for folder, message in audit.errors
        )
        members = [
            QuarantineMember.from_art(folder.folder, art)
            for folder in eligible
            for art in folder.art_files
        ]
        if not members:
            raise ValueError(
                "There are no eligible mixed-album folders, so nothing would be quarantined. "
                "Folders you manage by hand keep their images."
            )
        quarantine = self._quarantine()
        network = [member for member in members if quarantine.is_network(member.path)]
        managed = members if settings.local_removal_destination == "managed_recovery" else network
        if managed and not settings.backup_directory:
            raise ValueError(
                "Choose a recovery folder in Safety settings before removing these images."
            )
        capacity = (
            self._service._batch_capacity(
                _room,
                Path(cast(str, settings.backup_directory)),
                files=len(managed),
                size=sum(member.size_bytes for member in managed),
            )
            if managed
            else None
        )
        managed_paths = {member.path for member in managed}
        destinations = {
            str(member.path): (
                "managed_recovery" if member.path in managed_paths else "windows_recycle_bin"
            )
            for member in members
        }
        destination_policy = "the recovery folder or the Windows Recycle Bin"
        authority = {
            "operation": "library.folder_art.quarantine",
            "nonce": _nonce or uuid4().hex,
            "members": [member.document() for member in members],
            "excluded_roots": [str(root) for root in excluded],
            "removal_destinations": destinations,
            "recovery_root": settings.backup_directory if managed else None,
        }
        # A preview creates no folders or journal entries. Only a fresh digest of
        # the checked input determines the batch name, never a caller's path.
        digest = _service_helpers()._confirmation_digest
        batch_id = digest(authority)[:32]
        recovery_paths: dict[str, str] = {}
        if managed and settings.backup_directory:
            root = Path(settings.backup_directory)
            indices: Counter[Path] = Counter()
            for member in members:
                index = indices[member.folder]
                indices[member.folder] += 1
                if member.path in managed_paths:
                    operation_id = _quarantine_id(batch_id, member.folder, index)
                    recovery_paths[str(member.path)] = str(
                        member.recovery_path(root, batch_id, operation_id, index)
                    )
        confirmation_id = str(authority["nonce"]) + digest(
            {**authority, "recovery_paths": recovery_paths}
        )
        return {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "batch_operation_id": batch_id,
            "recovery_paths": recovery_paths,
            "folders": [folder.document(include_albums=True) for folder in eligible],
            "folder_count": len(eligible),
            "members": [member.document() for member in members],
            "file_count": len(members),
            "network_file_count": len(network),
            "managed_file_count": len(managed),
            "total_bytes": sum(member.size_bytes for member in members),
            "skipped": skipped,
            "skipped_count": len(skipped),
            "excluded_roots": [str(root) for root in excluded],
            "destination_policy": destination_policy,
            "removal_destinations": destinations,
            "recovery_root": authority["recovery_root"],
            "recovery_capacity": None if capacity is None else document(capacity),
            "audio_files_changed": False,
            "plex_follow_through": {
                "operation": _REPAIR_ACTION,
                "folders": [str(folder.folder) for folder in eligible],
            },
        }

    @owns_batch_reservation
    def execute_quarantine(
        self,
        folders: Sequence[Path],
        *,
        confirmation_id: str,
        excluded_roots: Sequence[Path] = (),
        progress: Callable[[int, int, str], None] | None = None,
        _room: BatchReservation | None = None,
    ) -> dict[str, Any]:
        room = _room or BatchReservation()
        # 0.8.64: this run of the preview is the write's check: it reserves in the room, which
        # keeps only what the copies made use.
        mismatch = "Folder-art quarantine confirmation does not match the current exact preview."
        if not re.fullmatch("[0-9a-f]{96}", confirmation_id):
            raise ValueError(mismatch)
        preview = self.preview_quarantine(
            folders, excluded_roots=excluded_roots, _room=room, _nonce=confirmation_id[:32]
        )
        if confirmation_id != preview["confirmation_id"]:
            raise ValueError(mismatch)
        capacity = preview.get("recovery_capacity")
        if isinstance(capacity, dict) and capacity.get("allowed") is False:
            raise ValueError(f"Recovery location limit reached: {capacity.get('message', '')}")
        settings = self._service._settings()
        recovery_root = preview["recovery_root"]
        if recovery_root is not None and recovery_root != settings.backup_directory:
            raise ValueError("The recovery folder changed. Preview the removal again.")
        recovery_directory = None if recovery_root is None else Path(recovery_root)
        members_by_folder: dict[str, list[QuarantineMember]] = {}
        for raw in cast(list[dict[str, Any]], preview["members"]):
            member = QuarantineMember(
                folder=Path(raw["folder"]),
                path=Path(raw["path"]),
                name=str(raw["name"]),
                kind=raw["kind"],
                size_bytes=int(raw["size_bytes"]),
                modified_time_ns=int(raw["modified_time_ns"]),
                file_attributes=int(raw["file_attributes"]),
            )
            members_by_folder.setdefault(str(member.folder), []).append(member)
        intake_folders = saved_intake_folders(self._service.session_factory)
        if any(is_manual_lane(folder, intake_folders) for folder in members_by_folder):
            raise ValueError("An intake folder changed. Preview the quarantine again.")
        quarantine = self._quarantine()
        journal = FolderArtJournal(self._service.session_factory)
        batch_id = str(preview["batch_operation_id"])
        if journal.operations(batch_id) or (
            recovery_directory is not None
            and os.path.lexists(recovery_directory / FOLDER_ART_RECOVERY_NAMESPACE / batch_id)
        ):
            raise ValueError(mismatch)
        operations: list[dict[str, Any]] = []
        moved = 0
        failed_total = 0
        total = int(preview["file_count"])
        done = 0
        for folder_text, members in members_by_folder.items():
            folder = Path(folder_text)
            for start in range(0, len(members), MAX_FILES_PER_OPERATION):
                chunk = members[start : start + MAX_FILES_PER_OPERATION]
                operation_id = _quarantine_id(batch_id, folder, start)
                journal.quarantine_started(
                    operation_id=operation_id,
                    batch_id=batch_id,
                    folder=folder,
                    planned=chunk,
                    recovery_root=settings.backup_directory,
                )
                receipts: list[dict[str, object]] = []
                failed: list[dict[str, object]] = []
                for index, member in enumerate(chunk, start=start):
                    destination = preview["removal_destinations"][str(member.path)]
                    if destination == "managed_recovery":
                        # Counted before it moves: a move that fails may leave its copy.
                        room.kept(1, member.size_bytes)
                    try:
                        receipts.append(
                            quarantine.quarantine(
                                member,
                                recovery_directory=recovery_directory,
                                batch_id=batch_id,
                                operation_id=operation_id,
                                index=index,
                                expected_destination=destination,
                            )
                        )
                    except (FolderArtError, OSError) as exc:
                        failed.append(
                            {"path": str(member.path), "message": str(exc) or type(exc).__name__}
                        )
                    done += 1
                    if progress is not None:
                        progress(done, total, member.name)
                journal.quarantine_finished(
                    operation_id=operation_id,
                    batch_id=batch_id,
                    folder=folder,
                    receipts=receipts,
                    failed=failed,
                )
                moved += len(receipts)
                failed_total += len(failed)
                operations.append(
                    {
                        "operation_id": operation_id,
                        "folder": folder_text,
                        "moved_count": len(receipts),
                        "failed_count": len(failed),
                        "receipts": receipts,
                        "failed": failed,
                    }
                )
        invalidate_folder_art_cache(Path(folder) for folder in members_by_folder)
        return {
            "batch_operation_id": batch_id,
            "status": "completed" if not failed_total else ("partial" if moved else "failed"),
            "operations": operations,
            "operation_count": len(operations),
            "moved_count": moved,
            "failed_count": failed_total,
            "folders": list(members_by_folder),
            "audio_files_changed": False,
            "undo": {"operation": "library.folder_art.restore", "operation_id": batch_id},
            "plex_follow_through": {
                "operation": _REPAIR_ACTION,
                "folders": list(members_by_folder),
            },
        }

    def restore(
        self, operation_id: str, *, progress: Callable[[int, int, str], None] | None = None
    ) -> dict[str, Any]:
        if len(operation_id) != 32 or any(char not in "0123456789abcdef" for char in operation_id):
            raise ValueError("A folder-art operation ID is 32 lowercase hexadecimal characters.")
        journal = FolderArtJournal(self._service.session_factory)
        for operation in journal.operations(operation_id):
            earlier = finish_waiting_restore_of(
                self._service.session_factory, operation.operation_id
            )
            if earlier.get("outcome") == "waiting":
                raise ValueError(f"An earlier restore still waits. {earlier['detail']}")
        operations = journal.operations(operation_id)
        if not operations:
            raise ValueError("Unknown completed folder-art quarantine operation.")
        results: list[dict[str, Any]] = []
        restored_total = 0
        blocked_total = 0
        recycle_bin: list[str] = []
        for position, operation in enumerate(operations):
            if progress is not None:
                progress(position, len(operations), operation.folder.name)
            remaining = operation.remaining()
            managed = [
                receipt for receipt in remaining if receipt.get("destination") == "managed_recovery"
            ]
            recycle_bin.extend(
                str(receipt.get("path"))
                for receipt in remaining
                if receipt.get("destination") == "windows_recycle_bin"
            )
            if not managed:
                continue
            results.append(self._restore_operation(journal, operation, managed))
            restored_total += int(results[-1]["restored_count"])
            blocked_total += int(results[-1]["blocked_count"])
        invalidate_folder_art_cache(operation.folder for operation in operations)
        if not results and not recycle_bin:
            raise ValueError("Every image of this quarantine operation is already restored.")
        return {
            "operation_id": operation_id,
            "status": "restored"
            if restored_total and not blocked_total
            else (
                "partial" if restored_total else "refused" if blocked_total else "recycle_bin_only"
            ),
            "restores": results,
            "restored_count": restored_total,
            "blocked_count": blocked_total,
            "recycle_bin_paths": recycle_bin,
            "recycle_bin_note": (
                "Local images went to the Windows Recycle Bin; restore them from there."
                if recycle_bin
                else None
            ),
            "plex_follow_through": {
                "note": "Plex picks a restored folder image up on its next scan or refresh.",
                "folders": [str(operation.folder) for operation in operations],
            },
        }

    def _restore_operation(
        self,
        journal: FolderArtJournal,
        operation: QuarantineOperation,
        receipts: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        restore_id = uuid4().hex
        journal.restore_started(restore_id=restore_id, parent=operation)
        restored: list[str] = []
        blocked: list[dict[str, str]] = []
        notices: list[str] = []
        for receipt in receipts:
            try:
                result = FolderArtQuarantine.restore(receipt, operation_id=restore_id)
            except (FolderArtError, OSError) as exc:
                path, message = str(receipt.get("path")), str(exc) or type(exc).__name__
                # 0.9.13: its music folder may be at another place now.
                moved = moved_note(self._service.session_factory, path)
                blocked.append(
                    {"path": path, "message": f"{message} {moved}" if moved else message}
                )
            else:
                restored.append(str(receipt.get("path")))
                notices.extend(restore_notice(result).values())
        journal.restore_finished(
            restore_id=restore_id,
            parent=operation,
            restored=restored,
            blocked=blocked,
            notices=notices,
        )
        return {
            "restore_operation_id": restore_id,
            "parent_operation_id": operation.operation_id,
            "folder": str(operation.folder),
            "restored_paths": restored,
            "restored_count": len(restored),
            "blocked": blocked,
            "blocked_count": len(blocked),
            **({"notices": notices} if notices else {}),
        }

    # -- Plex follow-through -------------------------------------------------------------------

    def _current_tracks(self, audio_files: Sequence[tuple[Path, int, int]]) -> list[Any]:
        identities = {
            normalize_path(path): (path, size, mtime) for path, size, mtime in audio_files
        }
        keys = list(identities)
        rows: list[Any] = []
        with self._service.session_factory() as session:
            for start in range(0, len(keys), 400):
                rows.extend(
                    session.execute(
                        InventoryRecordModel.__table__.select().where(
                            InventoryRecordModel.normalized_path.in_(keys[start : start + 400]),
                            InventoryRecordModel.status != "unavailable",
                        )
                    ).all()
                )
        return [
            row
            for row in rows
            if (identity := identities.get(row.normalized_path)) is not None
            and (identity[1], identity[2]) == (row.size_bytes, row.modified_time_ns)
        ]

    def _plex_repair_plan(
        self,
        folders: Sequence[Path],
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        selected = _distinct_folders(folders, label="A folder-art Plex repair")
        auditor = self._auditor(intake_folders=())
        journal = FolderArtJournal(self._service.session_factory)
        folder_images: dict[str, list[dict[str, Any]]] = {}
        track_folder: dict[str, str] = {}
        track_rows: dict[str, Any] = {}
        skipped: list[dict[str, str]] = []
        for position, folder in enumerate(selected):
            if progress is not None:
                progress(position, len(selected), folder.name)
            key = os.path.normcase(str(folder))
            listing = auditor.list_folder(folder)
            if listing.error is not None:
                skipped.append({"folder": str(folder), "reason": "unreadable"})
                continue
            images: list[dict[str, Any]] = [
                {
                    "path": path,
                    "name": name,
                    "kind": kind,
                    "fingerprint": fingerprint,
                    "state": "in_folder",
                }
                for path, (fingerprint, name, kind) in self._folder_image_fingerprints(
                    listing.art_files
                ).items()
            ]
            for operation in journal.quarantined_in_folder(folder):
                for receipt in operation.remaining():
                    fingerprint = receipt.get("image_fingerprint")
                    if isinstance(fingerprint, str):
                        images.append(
                            {
                                "path": str(receipt.get("path")),
                                "name": str(receipt.get("name")),
                                "kind": str(receipt.get("kind")),
                                "fingerprint": fingerprint,
                                "state": "quarantined",
                            }
                        )
            folder_images[key] = images
            rows = self._current_tracks(listing.audio_files)
            if not rows:
                skipped.append({"folder": str(folder), "reason": "no_current_inventory_tracks"})
            for row in rows:
                track_folder[str(row.path)] = key
                track_rows[str(row.path)] = row
        if not track_rows:
            raise ValueError("No selected folder holds current inventory tracks to repair in Plex.")
        comparison = self._service.compare_plex(
            [Path(path) for path in track_rows], verify_artwork_content=True
        )
        settings, client, _mapper = self._service._configured_plex()
        del settings
        albums: dict[str, dict[str, Any]] = {}
        not_in_plex: list[str] = []
        for item in cast(list[dict[str, Any]], comparison.get("items", [])):
            source = str(item.get("source_path", ""))
            rating_key = item.get("artwork_rating_key")
            if item.get("status") == "not_in_plex" or not isinstance(rating_key, str):
                not_in_plex.append(source)
                continue
            album = albums.setdefault(
                rating_key,
                {
                    "rating_key": rating_key,
                    "tracks": [],
                    "folders": [],
                    "plex_artwork_path": item.get("plex_artwork_path"),
                },
            )
            album["tracks"].append(source)
            folder_key = track_folder.get(source)
            if folder_key is not None and folder_key not in album["folders"]:
                album["folders"].append(folder_key)
            if not album.get("plex_artwork_path") and item.get("plex_artwork_path"):
                album["plex_artwork_path"] = item.get("plex_artwork_path")
        posters = self._remote_fingerprints(
            client,
            [
                str(album["plex_artwork_path"])
                for album in albums.values()
                if isinstance(album.get("plex_artwork_path"), str)
            ],
        )
        planned: list[dict[str, Any]] = []
        for rating_key in sorted(albums, key=lambda key: (len(key), key)):
            album = albums[rating_key]
            rows = [track_rows[path] for path in album["tracks"]]
            images = [
                image for folder in album["folders"] for image in folder_images.get(folder, [])
            ]
            planned.append(self._plan_album(album, rows, images, posters))
        authority = {
            "operation": "plex.folder_art.repair",
            "folders": [str(folder) for folder in selected],
            "albums": [
                {
                    "rating_key": entry["rating_key"],
                    "action": entry["action"],
                    "cover_sha256": (entry.get("cover") or {}).get("sha256"),
                    "tracks": entry["track_identities"],
                }
                for entry in planned
            ],
        }
        confirmation_id = _service_helpers()._confirmation_digest(authority)
        counts: dict[str, int] = {}
        for entry in planned:
            counts[entry["status"]] = counts.get(entry["status"], 0) + 1
        return {
            "confirmation_id": confirmation_id,
            "preview_id": confirmation_id,
            "folders": [str(folder) for folder in selected],
            "albums": planned,
            "album_count": len(planned),
            "upload_count": sum(entry["action"] == "upload_embedded_cover" for entry in planned),
            "refresh_count": sum(entry["action"] == "refresh_album" for entry in planned),
            "needs_cover_count": sum(entry["needs_cover"] for entry in planned),
            "status_counts": dict(sorted(counts.items())),
            "not_in_plex_paths": not_in_plex,
            "skipped": skipped,
            "media_files_changed": False,
        }

    def _plan_album(
        self,
        album: dict[str, Any],
        rows: Sequence[Any],
        images: Sequence[dict[str, Any]],
        posters: dict[str, str | None],
    ) -> dict[str, Any]:
        covers: list[dict[str, Any]] = []
        for row in rows:
            if not row.artwork_count:
                continue
            try:
                artwork = read_media_embedded_front_cover(Path(row.path))
            except Exception:  # an unreadable cover only leaves the album without one
                artwork = None
            if artwork is None:
                continue
            fingerprint = _image_fingerprint(artwork.data)
            if fingerprint is None:
                continue
            covers.append(
                {
                    "source_path": str(row.path),
                    "sha256": hashlib.sha256(artwork.data).hexdigest(),
                    "fingerprint": fingerprint,
                    "byte_count": len(artwork.data),
                    "mime_type": artwork.mime_type,
                    "pixels": _pixel_count(artwork.data),
                }
            )
        consistent = bool(covers) and all(
            matching_hashes(covers[0]["fingerprint"], cover["fingerprint"], distance=MATCH_DISTANCE)
            for cover in covers
        )
        cover = (
            max(covers, key=lambda item: (item["pixels"], item["byte_count"], item["source_path"]))
            if consistent
            else None
        )
        poster_path = album.get("plex_artwork_path")
        poster = posters.get(poster_path) if isinstance(poster_path, str) else None
        matched_image = (
            next(
                (
                    image
                    for image in images
                    if matching_hashes(image["fingerprint"], poster, distance=MATCH_DISTANCE)
                ),
                None,
            )
            if poster is not None
            else None
        )
        if not isinstance(poster_path, str):
            poster_state = "missing"
        elif poster is None:
            poster_state = "unknown"
        elif cover is not None and matching_hashes(
            cover["fingerprint"], poster, distance=MATCH_DISTANCE
        ):
            poster_state = "embedded_cover"
        elif matched_image is not None:
            poster_state = "folder_art"
        else:
            poster_state = "other_image"
        folder_art_present = any(image["state"] == "in_folder" for image in images)
        action = "none"
        if cover is not None:
            if poster_state == "embedded_cover":
                status = "already_correct"
            else:
                action, status = "upload_embedded_cover", "upload_embedded_cover"
        elif poster_state == "folder_art":
            if matched_image is not None and matched_image["state"] == "in_folder":
                status = "folder_art_still_in_folder"
            else:
                action, status = "refresh_album", "refresh_album"
        elif poster_state == "unknown":
            status = "poster_unreadable"
        else:
            status = "inconsistent_embedded_covers" if covers else "needs_cover"
        first = rows[0] if rows else None
        return {
            "rating_key": album["rating_key"],
            "album": getattr(first, "album", None),
            "album_artist": getattr(first, "album_artist", None) or getattr(first, "artist", None),
            "folders": [str(Path(folder)) for folder in album["folders"]],
            "track_paths": [str(row.path) for row in rows],
            "track_count": len(rows),
            "track_identities": sorted(
                [str(row.path), int(row.size_bytes), int(row.modified_time_ns)] for row in rows
            ),
            "embedded_cover_track_count": len(covers),
            "covers_consistent": consistent,
            "cover": None
            if cover is None
            else {key: cover[key] for key in ("source_path", "sha256", "byte_count", "mime_type")},
            "cover_fingerprint": None if cover is None else cover["fingerprint"],
            "plex_artwork_path": poster_path,
            "poster_state": poster_state,
            "poster_matches_folder_image": None if matched_image is None else matched_image["name"],
            "folder_art_still_in_folder": folder_art_present,
            "folder_image_fingerprints": sorted({image["fingerprint"] for image in images}),
            "action": action,
            "status": status,
            "needs_cover": cover is None
            and poster_state in {"missing", "other_image", "folder_art"},
        }

    def preview_plex_repair(
        self,
        folders: Sequence[Path],
        *,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        plan = self._plex_repair_plan(folders, progress)
        for album in plan["albums"]:
            album.pop("folder_image_fingerprints", None)
            album.pop("cover_fingerprint", None)
        return plan

    def execute_plex_repair(
        self,
        folders: Sequence[Path],
        *,
        confirmation_id: str,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        plan = self._plex_repair_plan(folders)
        if confirmation_id != plan["confirmation_id"]:
            raise ValueError("Folder-art Plex repair confirmation does not match the current plan.")
        _settings, client, _mapper = self._service._configured_plex()
        helpers = _service_helpers()
        actionable = [album for album in plan["albums"] if album["action"] != "none"]
        operation_id = uuid4().hex
        activity = WorkflowActivityEventStore(self._service.session_factory)
        scope = plural(len(plan["folders"]), "folder-art folder")
        activity.append(
            operation_kind="plex_sync",
            event_type="STARTED",
            source_path=scope,
            message=(
                "Folder-art poster repair started: "
                f"{plural(plan['upload_count'], 'embedded cover upload')}, "
                f"{plural(plan['refresh_count'], 'album refresh', 'album refreshes')}."
            ),
            operation_id=operation_id,
        )
        outcomes: dict[str, dict[str, Any]] = {}
        try:
            for index, album in enumerate(actionable, start=1):
                key = str(album["rating_key"])
                try:
                    if album["action"] == "upload_embedded_cover":
                        cover = cast(dict[str, Any], album["cover"])
                        artwork = read_media_embedded_front_cover(Path(cover["source_path"]))
                        if (
                            artwork is None
                            or hashlib.sha256(artwork.data).hexdigest() != cover["sha256"]
                        ):
                            raise ValueError("The embedded cover changed after the preview.")
                        upload_settings = self._service._settings()
                        upload = helpers._plex_safe_artwork_for_upload(
                            EmbeddedArtwork(artwork.data, artwork.mime_type),
                            max_pixels=int(upload_settings.plex_poster_upload_max_pixels),
                            quality=int(upload_settings.plex_poster_upload_jpeg_quality),
                        )
                        self._service._run_plex_mutation(
                            client.set_item_artwork, key, upload.data, upload.mime_type
                        )
                        outcomes[key] = {"outcome": "uploaded_unverified"}
                    else:
                        self._service._run_plex_mutation(client.refresh_item, key)
                        outcomes[key] = {"outcome": "refreshed_unverified"}
                except Exception as exc:  # one album's failure never stops the others
                    outcomes[key] = {
                        "outcome": "failed",
                        "message": str(exc) or type(exc).__name__,
                    }
                if progress is not None:
                    progress(index, len(actionable), str(album.get("album") or key))
            self._forget_remote_fingerprints(
                str(album["plex_artwork_path"])
                for album in actionable
                if isinstance(album.get("plex_artwork_path"), str)
            )
            pending = [
                album
                for album in actionable
                if outcomes[album["rating_key"]]["outcome"] != "failed"
            ]
            for delay in type(self).verify_delays_seconds:
                if not pending:
                    break
                if delay > 0:
                    time.sleep(delay)
                pending = [
                    album for album in pending if not self._verify_album(client, album, outcomes)
                ]
            for album in pending:
                state = outcomes[album["rating_key"]]
                if album["action"] == "refresh_album" and state.get("poster_state") == "folder_art":
                    state["outcome"] = "still_folder_art"
        except Exception:
            activity.append(
                operation_kind="plex_sync",
                event_type="FAILED",
                source_path=scope,
                message="Folder-art poster repair failed; media files were unchanged.",
                operation_id=operation_id,
            )
            raise
        results = []
        for album in plan["albums"]:
            state = outcomes.get(album["rating_key"], {"outcome": album["status"]})
            results.append(
                {
                    key: album[key]
                    for key in (
                        "rating_key",
                        "album",
                        "album_artist",
                        "folders",
                        "track_count",
                        "action",
                        "status",
                        "poster_state",
                        "cover",
                    )
                }
                | state
            )
        counts: dict[str, int] = {}
        for result in results:
            counts[str(result["outcome"])] = counts.get(str(result["outcome"]), 0) + 1
        needs_cover = [
            result
            for result in results
            if result["outcome"] in {"needs_cover", "refreshed_no_poster", "refreshed_other_poster"}
            or result["outcome"] == "inconsistent_embedded_covers"
        ]
        activity.append(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=scope,
            message=(
                f"Folder-art poster repair: {plural(counts.get('uploaded_verified', 0), 'cover')} "
                f"uploaded and verified, {counts.get('refreshed_no_poster', 0)} refreshed "
                f"without a poster, {counts.get('still_folder_art', 0)} still show the folder "
                f"image, {plural(len(needs_cover), 'album')} without a cover, "
                f"{counts.get('failed', 0)} failed."
            ),
            operation_id=operation_id,
        )
        return {
            "operation_id": operation_id,
            "status": "attention"
            if any(
                result["outcome"]
                in {"failed", "still_folder_art", "uploaded_unverified", "refreshed_unverified"}
                for result in results
            )
            else "completed",
            "albums": results,
            "album_count": len(results),
            "outcome_counts": dict(sorted(counts.items())),
            "needs_cover": [
                {
                    "rating_key": result["rating_key"],
                    "album": result["album"],
                    "album_artist": result["album_artist"],
                    "folders": result["folders"],
                }
                for result in needs_cover
            ],
            "needs_cover_count": len(needs_cover),
            "media_files_changed": False,
        }

    def _verify_album(
        self, client: PlexClient, album: dict[str, Any], outcomes: dict[str, dict[str, Any]]
    ) -> bool:
        """Read the album's current poster; ``True`` once its outcome is settled."""

        key = str(album["rating_key"])
        state = outcomes[key]
        try:
            tracks = client.list_album_tracks(key)
        except PlexIntegrationError:
            return False
        poster_path = next((track.artwork_path for track in tracks if track.artwork_path), None)
        state["plex_artwork_path"] = poster_path
        poster = (
            self._remote_fingerprints(client, [poster_path], fresh=True).get(poster_path)
            if poster_path is not None
            else None
        )
        folder_prints = cast(list[str], album.get("folder_image_fingerprints") or [])
        on_folder_art = poster is not None and any(
            matching_hashes(poster, value, distance=MATCH_DISTANCE) for value in folder_prints
        )
        if album["action"] == "upload_embedded_cover":
            cover_print = album.get("cover_fingerprint")
            if (
                poster is not None
                and isinstance(cover_print, str)
                and matching_hashes(poster, cover_print, distance=MATCH_DISTANCE)
            ):
                state.update(outcome="uploaded_verified", poster_state="embedded_cover")
                return True
            state["poster_state"] = "folder_art" if on_folder_art else "other_image"
            return False
        if poster_path is None:
            state.update(outcome="refreshed_no_poster", poster_state="missing")
            return True
        if poster is None:
            state["poster_state"] = "unknown"
            return False
        if on_folder_art:
            state["poster_state"] = "folder_art"
            return False
        state.update(outcome="refreshed_other_poster", poster_state="other_image")
        return True

    # -- plex.compare and notices --------------------------------------------------------------

    def plex_overrides(
        self,
        client: PlexClient,
        *,
        records: Sequence[Any],
        mapped: dict[str, str],
        tracks_by_path: dict[str, Any],
        artwork_equivalence: dict[str, bool | None],
    ) -> tuple[dict[str, dict[str, Any]], dict[str, Any], dict[str, Any]]:
        """``folder_art_override`` evidence per source path, the attention summary, timing."""

        started = time.monotonic()
        path_key = _service_helpers()._plex_path_key
        analyses = self._cached_analyses(Path(record.path).parent for record in records)
        mixed = {
            key: analysis
            for key, analysis in analyses.items()
            if analysis is not None
            and analysis.classification == "mixed_album"
            and analysis.art_files
        }
        attention = self._attention(
            mixed, [Path(record.path) for record in records], label="compared"
        )
        overrides: dict[str, dict[str, Any]] = {}
        candidates: list[tuple[Any, Any, FolderArtFolder]] = []
        for record in records:
            analysis = mixed.get(os.path.normcase(str(Path(record.path).parent)))
            if analysis is None:
                continue
            track = tracks_by_path.get(path_key(mapped[str(record.path)]))
            if (
                track is None
                or not track.has_artwork
                or not track.artwork_path
                or artwork_equivalence.get(str(record.path)) is True
            ):
                continue
            candidates.append((record, track, analysis))
        performance: dict[str, Any] = {
            "folders_checked": len(analyses),
            "mixed_folders_with_art": len(mixed),
            "candidate_tracks": len(candidates),
        }
        if candidates:
            images = self._folder_image_fingerprints(
                [
                    art
                    for analysis in {id(c[2]): c[2] for c in candidates}.values()
                    for art in analysis.art_files
                ]
            )
            posters = self._remote_fingerprints(
                client, [str(track.artwork_path) for _record, track, _analysis in candidates]
            )
            for record, track, analysis in candidates:
                poster = posters.get(str(track.artwork_path))
                if poster is None:
                    continue
                match = min(
                    (
                        (hash_distance(poster, images[str(art.path)][0]), art)
                        for art in analysis.art_files
                        if str(art.path) in images
                    ),
                    default=None,
                    key=lambda item: item[0],
                )
                if match is None or match[0] > MATCH_DISTANCE:
                    continue
                overrides[str(record.path)] = {
                    "folder": str(analysis.folder),
                    "image": match[1].name,
                    "image_kind": match[1].kind,
                    "distance": match[0],
                    "manual_lane": analysis.manual_lane,
                    "embedded_cover": bool(record.artwork_count),
                    "folder_album_count": analysis.album_count,
                    "action": None if analysis.manual_lane else _QUARANTINE_ACTION,
                }
        performance["override_count"] = len(overrides)
        performance["elapsed_seconds"] = round(time.monotonic() - started, 3)
        return overrides, attention, performance

    def quarantine_compilation_sleeves(
        self,
        moves: Sequence[tuple[Path, str | None, str | None, str | None]],
        *,
        recovery_directory: Path,
    ) -> dict[str, Any]:
        """Move a compilation's sleeve out of the folders a batch moved off it (0.7.70).

        ``moves`` are the written tracks: (path as written, album before, album artist before,
        album after). A folder qualifies when it is a mixed-album folder outside the manual lane
        with folder art, its tracks were moved off a compilation (``compilations_left``: a
        chart/promo series or a Various Artists album) and no track of it still names that
        compilation. Of its folder images, those whose perceptual hash is within the
        verification distance of no track's embedded front cover (they show no album of the
        folder) are moved to managed recovery (verified copy, journal, ``origin``
        ``full_auto_compilation_sleeve``; ``library.folder_art.restore`` undoes them); an image
        an album of the folder still embeds, or one that cannot be read, stays. Never raises
        for a folder: its failure is reported.
        """

        by_folder: dict[str, tuple[Path, list[tuple[str | None, str | None, str | None]]]] = {}
        for path, before, album_artist, after in moves:
            folder = _absolute(Path(path)).parent
            by_folder.setdefault(os.path.normcase(str(folder)), (folder, []))[1].append(
                (before, album_artist, after)
            )
        invalidate_folder_art_cache(folder for folder, _moves in by_folder.values())
        quarantine = self._quarantine()
        journal = FolderArtJournal(self._service.session_factory)
        batch_id = uuid4().hex
        folders: list[dict[str, Any]] = []
        moved_total = 0
        failed_total = 0
        intake_folders = saved_intake_folders(self._service.session_factory)
        for folder, folder_moves in by_folder.values():
            entry: dict[str, Any] = {"folder": str(folder)}
            folders.append(entry)
            try:
                analysis = self.cached_analysis(folder, intake_folders)
                if (
                    analysis is None
                    or analysis.classification != "mixed_album"
                    or not analysis.eligible_for_quarantine
                ):
                    entry["status"] = "skipped"
                    entry["reason"] = (
                        "no_folder_art"
                        if analysis is None
                        else analysis.skip_reason or "not_mixed_album"
                    )
                    continue
                left = compilations_left(
                    folder_moves, (album.title_key for album in analysis.albums)
                )
                if not left:
                    entry["status"] = "skipped"
                    entry["reason"] = "no_compilation_left"
                    continue
                entry["compilations"] = list(left)
                images = self._folder_image_fingerprints(analysis.art_files)
                covers = self._embedded_cover_fingerprints(folder)
                sleeves = []
                kept: list[dict[str, Any]] = []
                for art in analysis.art_files:
                    fingerprint = images.get(str(art.path))
                    if fingerprint is None:
                        kept.append({"name": art.name, "reason": "unreadable"})
                        continue
                    if any(
                        matching_hashes(fingerprint[0], cover, distance=MATCH_DISTANCE)
                        for cover in covers
                    ):
                        kept.append({"name": art.name, "reason": "an_album_of_the_folder"})
                        continue
                    sleeves.append(art)
                entry["kept"] = kept
                if not sleeves:
                    entry["status"] = "skipped"
                    entry["reason"] = "no_sleeve"
                    continue
                members = [QuarantineMember.from_art(folder, art) for art in sleeves]
                capacity = self._service._recovery_capacity(
                    recovery_directory,
                    planned_file_count=len(members),
                    planned_bytes=sum(member.size_bytes for member in members),
                )
                if not capacity.allowed:
                    entry["status"] = "skipped"
                    entry["reason"] = "recovery_capacity_required"
                    continue
                operation_id = uuid4().hex
                journal.quarantine_started(
                    operation_id=operation_id,
                    batch_id=batch_id,
                    folder=folder,
                    planned=members,
                    recovery_root=str(recovery_directory),
                    origin=SLEEVE_ORIGIN,
                )
                receipts: list[dict[str, object]] = []
                failed: list[dict[str, object]] = []
                for index, member in enumerate(members):
                    try:
                        receipts.append(
                            quarantine.quarantine(
                                member,
                                recovery_directory=recovery_directory,
                                batch_id=batch_id,
                                operation_id=operation_id,
                                index=index,
                                managed_recovery=True,
                            )
                        )
                    except (FolderArtError, OSError) as exc:
                        failed.append(
                            {"path": str(member.path), "message": str(exc) or type(exc).__name__}
                        )
                journal.quarantine_finished(
                    operation_id=operation_id,
                    batch_id=batch_id,
                    folder=folder,
                    receipts=receipts,
                    failed=failed,
                )
                moved_total += len(receipts)
                failed_total += len(failed)
                entry.update(
                    status="moved" if receipts else "failed",
                    operation_id=operation_id,
                    moved=[str(receipt.get("name")) for receipt in receipts],
                    failed=failed,
                )
            except Exception as exc:  # a folder's failure never fails the batch it follows
                failed_total += 1
                entry["status"] = "failed"
                entry["message"] = str(exc) or type(exc).__name__
        invalidate_folder_art_cache(folder for folder, _moves in by_folder.values())
        moved_folders = [entry["folder"] for entry in folders if entry.get("status") == "moved"]
        return {
            "status": (
                "moved"
                if moved_total and not failed_total
                else "partial"
                if moved_total
                else "failed"
                if failed_total
                else "none"
            ),
            "batch_operation_id": batch_id if moved_total else None,
            "moved_count": moved_total,
            "failed_count": failed_total,
            "folder_count": len(moved_folders),
            "folders": folders,
            "moved_folders": moved_folders,
            "undo": (
                {"operation": "library.folder_art.restore", "operation_id": batch_id}
                if moved_total
                else None
            ),
        }

    def _embedded_cover_fingerprints(self, folder: Path) -> list[str]:
        """Perceptual hashes of the embedded front covers of a folder's tracks (bounded)."""

        listing = self._auditor(intake_folders=()).list_folder(folder)
        fingerprints: list[str] = []
        for path, _size, _mtime in listing.audio_files[:_SLEEVE_CHECK_TRACK_LIMIT]:
            try:
                cover = read_media_embedded_front_cover(path)
            except (OSError, RuntimeError, ValueError):
                continue
            if cover is None:
                continue
            fingerprint = _image_fingerprint(cover.data)
            if fingerprint is not None:
                fingerprints.append(fingerprint)
        return fingerprints

    def attention_for_paths(
        self, paths: Sequence[Path], *, label: str = "written"
    ) -> dict[str, Any]:
        """Folders of these tracks that lend their folder art to every album in them."""

        if not paths:
            return self._attention({}, [], label=label)
        try:
            analyses = self._cached_analyses(Path(path).parent for path in paths)
        except Exception as exc:  # a notice never fails the write or sync it follows
            summary = self._attention({}, [], label=label)
            summary["error"] = str(exc) or type(exc).__name__
            return summary
        mixed = {
            key: analysis
            for key, analysis in analyses.items()
            if analysis is not None
            and analysis.classification == "mixed_album"
            and analysis.art_files
        }
        return self._attention(mixed, [Path(path) for path in paths], label=label)

    @staticmethod
    def _attention(
        mixed: dict[str, FolderArtFolder], paths: Sequence[Path], *, label: str
    ) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for path in paths:
            key = os.path.normcase(str(path.parent))
            if key in mixed:
                counts[key] = counts.get(key, 0) + 1
        ordered = sorted(counts, key=lambda key: (-counts[key], key))
        folders = [
            {
                "folder": str(mixed[key].folder),
                "art_files": [art.name for art in mixed[key].art_files],
                "album_count": mixed[key].album_count,
                "track_count": mixed[key].audio_track_count,
                "albums_without_embedded_cover": mixed[key].albums_without_embedded_cover,
                f"{label}_track_count": counts[key],
                "manual_lane": mixed[key].manual_lane,
                "eligible_for_quarantine": mixed[key].eligible_for_quarantine,
            }
            for key in ordered[:_ATTENTION_FOLDER_LIMIT]
        ]
        track_count = sum(counts.values())
        return {
            "folder_count": len(counts),
            "track_count": track_count,
            "folders": folders,
            "folders_truncated": len(counts) > _ATTENTION_FOLDER_LIMIT,
            "action": _QUARANTINE_ACTION if counts else None,
            "message": (
                (
                    f"{plural(track_count, f'{label} track')} "
                    f"{'sits' if track_count == 1 else 'sit'} in "
                    f"{plural(len(counts), 'mixed-album folder')} whose folder artwork Plex shows "
                    "as the poster of every album in the folder; "
                    "preview Library > Folder Artwork to quarantine it."
                )
                if counts
                else None
            ),
        }


def _pixel_count(data: bytes) -> int:
    dimensions = _service_helpers()._bounded_headless_image_dimensions(data)
    return 0 if dimensions is None else int(dimensions[0]) * int(dimensions[1])


__all__ = ["FolderArtOperations", "invalidate_folder_art_cache"]
