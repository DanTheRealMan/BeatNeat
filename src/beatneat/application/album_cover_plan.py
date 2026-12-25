"""Plan a saved Review cover in one mapped album folder without writing to it."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.companion_files import CompanionFileError, folder_paths, is_audio_name
from beatneat.application.cover_companions import _single_album_folders
from beatneat.application.kodi_follow_up import KodiSettings, kodi_devices
from beatneat.application.library_boundaries import available_mutation_roots
from beatneat.application.media_server_settings import (
    absolute_media_server_path,
    local_path_for_server,
    map_network_path,
)
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    SourceIdentity,
    _identity_from_document,
    _path_identity_document,
    _require_int,
    _require_text,
    require_backup_outside_library,
)
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, read_sidecar_file
from beatneat.application.reviewed_cover_store import ReviewedCoverStore
from beatneat.application.saved_covers import SavedCover, saved_cover_for, stored_payload
from beatneat.audio.media import is_supported_media_path
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository
from beatneat.db.reviewer_decision_repository import ReviewerDecisionRepository
from beatneat.db.undone_applies import newest_apply
from beatneat.providers.artwork import validate_artwork_bytes
from beatneat.providers.http import ProviderResponseError

_MAX_BYTES: Final = 25_000_000
_MAX_DOCUMENT: Final = 65_536
# Keep the journal's wider grammar for recovery and Undo of earlier replacements.
_JPEG_NAME: Final = re.compile(r"(?:cover|folder)\.jpe?g", re.ASCII | re.IGNORECASE)
_KODI_NAME: Final = re.compile(r"(?:[Ff]older\.(?:jpg|JPG)|[Cc]over\.(?:jpg|JPG|jpeg|JPEG))")
_IGNORED_NAME: Final = re.compile(
    r"(?:COVER\.(?:jpg|JPG|jpeg|JPEG)|(?:[Ff]older|FOLDER)\.(?:jpeg|JPEG)|front\.jpg)"
)
_DIGEST: Final = re.compile(r"[0-9a-f]{64}")
_JPEG_ONLY: Final = "Only JPEG album covers can be saved here. Other formats are left unchanged."


def _safe_path(path: Path) -> bool:
    return (
        path.is_absolute()
        and ".." not in path.parts
        and absolute_media_server_path(str(path)) is not None
    )


def _ignored_picture(name: str) -> bool:
    """Only offer a second name for a picture known to be ignored by Kodi."""
    if _KODI_NAME.fullmatch(name) or name == "thumb.jpg":
        return False
    if _IGNORED_NAME.fullmatch(name) or name == "FOLDER.JPG":
        return True
    if name.casefold() == "folder.jpg":
        raise CompanionFileError(
            f"Kodi doesn't show {name}. Rename it to folder.jpg in your file manager, "
            "then check again."
        )
    if name.casefold() == "thumb.jpg":
        raise CompanionFileError(
            f"Kodi can use thumb.jpg. BeatNeat won't replace {name} or add a second picture."
        )
    if _JPEG_NAME.fullmatch(name) or name.casefold() == "front.jpg":
        raise CompanionFileError(
            f"BeatNeat can't verify that Kodi shows {name}. "
            "Check the spelling in your file manager."
        )
    return False


def _cover_files(
    folder: Path, *, receipt_name: str | None = None
) -> tuple[Path | None, tuple[str, ...]]:
    """Read exact directory spellings, even when filesystem lookups ignore case."""
    if not _safe_path(folder):
        raise CompanionFileError("Choose an exact album folder.")
    found = None
    ignored: list[str] = []
    names: set[str] = set()
    try:
        _assert_no_reparse_components(folder)
        with os.scandir(folder) as entries:
            for count, entry in enumerate(entries, 1):
                if count > 4096:
                    raise CompanionFileError("The album folder is too large to verify at once.")
                name = entry.name
                folded = name.casefold()
                if not folded.startswith(("folder.", "cover.")) and folded not in {
                    "front.jpg",
                    "thumb.jpg",
                }:
                    continue
                path = Path(entry.path)
                _assert_no_reparse_components(path)
                if not stat.S_ISREG(entry.stat(follow_symlinks=False).st_mode):
                    raise CompanionFileError("The existing cover is not a regular file.")
                if folded in names:
                    raise CompanionFileError(
                        "The album has two picture names that differ only in case. "
                        "Check the folder before saving."
                    )
                names.add(folded)
                if name != receipt_name and _ignored_picture(name):
                    ignored.append(name)
                    continue
                if found is not None:
                    raise CompanionFileError(
                        "The album folder has more than one cover file. Move the extra picture "
                        "to a safe folder and check again."
                    )
                found = path
    except (MetadataMutationError, OSError) as error:
        raise CompanionFileError("The album folder or its cover could not be verified.") from error
    return found, tuple(sorted(ignored))


def album_cover_target(folder: Path) -> Path:
    """Keep a supported spelling, preferring a free folder.jpg for a new picture."""
    found, ignored = _cover_files(folder)
    return found or _free_target(folder, ignored)


def _free_target(folder: Path, ignored: tuple[str, ...]) -> Path:
    occupied = {name.casefold() for name in ignored}
    for name in ("folder.jpg", "cover.jpg"):
        if name not in occupied:
            return folder / name
    raise CompanionFileError(
        "Kodi ignores these pictures, but both folder.jpg and cover.jpg are occupied. "
        "BeatNeat leaves both files untouched."
    )


def _snapshot(target: Path) -> NfoFileSnapshot:
    snapshot, data = read_sidecar_file(target, maximum_bytes=_MAX_BYTES)
    try:
        validate_artwork_bytes(url="", data=data, content_type="image/jpeg")
    except ProviderResponseError as error:
        raise CompanionFileError("The existing cover is not a readable JPEG.") from error
    return snapshot


@dataclass(frozen=True, slots=True)
class _ScannedTrack:
    path: Path
    size_bytes: int
    modified_time_ns: int


@dataclass(frozen=True, slots=True)
class AlbumCoverCheck:
    """Evidence for the read-only list. It has no journal document or write authority."""

    owner: _ScannedTrack | SourceIdentity
    library_root: Path
    backup_root: Path
    album: str
    device: str
    mapping_sha256: str
    decision_id: str
    target: Path
    existing: NfoFileSnapshot | None
    sha256: str
    size_bytes: int
    mime_type: str = "image/jpeg"
    original_attributes: int = 0
    # Display only. These files never become targets, backups or Undo sources.
    ignored_names: tuple[str, ...] = field(default=(), compare=False)

    def __post_init__(self) -> None:
        require_backup_outside_library(self.library_root, self.backup_root)
        if (
            not all(
                _safe_path(path) for path in (self.owner.path, self.library_root, self.backup_root)
            )
            or not self.owner.path.parent.is_relative_to(self.library_root)
            or self.owner.size_bytes < 1
            or str(self.target.parent) != str(self.owner.path.parent)
            or (not _JPEG_NAME.fullmatch(self.target.name) and self.target.name != "thumb.jpg")
            or (self.existing is None and self.target.name not in {"folder.jpg", "cover.jpg"})
            or (self.existing is None and self.original_attributes != 0)
            or _require_int(self.original_attributes)
            & ~(stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)
            or (
                self.existing is not None
                and (
                    str(self.existing.identity.path) != str(self.target)
                    or not 1 <= self.existing.identity.size_bytes <= _MAX_BYTES
                    or self.existing.device < 0
                    or self.existing.inode <= 0
                )
            )
            or not 1 <= len(self.album) <= 1024
            or not 1 <= len(self.device) <= 64
            or any(
                not label.strip() or not label.isprintable() or "://" in label
                for label in (self.album, self.device)
            )
            or str(UUID(self.decision_id)) != self.decision_id
            or not _DIGEST.fullmatch(self.mapping_sha256)
            or not _DIGEST.fullmatch(self.sha256)
            or self.mime_type != "image/jpeg"
            or not 1 <= _require_int(self.size_bytes) <= _MAX_BYTES
        ):
            raise ValueError("The album cover preview does not match its exact folder and file.")


@dataclass(frozen=True, slots=True)
class AlbumCoverPlan(AlbumCoverCheck):
    """Exact inputs for the reviewed sidecar runner. The journal holds no remote addresses."""

    owner: SourceIdentity

    def __post_init__(self) -> None:
        if not isinstance(self.owner, SourceIdentity):
            raise ValueError("Preview the album cover with the exact source file first.")
        AlbumCoverCheck.__post_init__(self)

    @property
    def target_key(self) -> str:
        return "folder:" + normalize_path(self.target.parent)

    @property
    def stage_prefix(self) -> str:
        return "album-cover"

    def current_target(self) -> NfoFileSnapshot | None:
        found = self._target_path()
        return None if found is None else _snapshot(found)

    def matches_scan_mapping(self, view: KodiSettings) -> bool:
        """Rebuild the proof from the current spellings. Only its digest is journaled."""
        if self.device != view.label:
            return False
        found, ignored = _cover_files(self.target.parent)
        return (
            found is not None
            and found.name == self.target.name
            and _mapping_digest(view, self.target, ignored) == self.mapping_sha256
        )

    def settlement_target(self) -> NfoFileSnapshot | None:
        """Preserve damaged bytes during conflict resolution without accepting them as art."""
        found = self._target_path()
        return None if found is None else read_sidecar_file(found, maximum_bytes=_MAX_BYTES)[0]

    def _target_path(self) -> Path | None:
        # After the original is retired, the name is free even when it was a mixed-case
        # Cover.jpeg. A *different* spelling or second cover must still prevent publication.
        found, ignored = _cover_files(self.target.parent, receipt_name=self.target.name)
        if found is None:
            if self.target.name.casefold() in {name.casefold() for name in ignored}:
                raise CompanionFileError("Another picture occupies the reviewed file name.")
            return None
        if found.name != self.target.name:
            raise CompanionFileError(
                f"Another cover appeared in this album folder. Check the name and leave only "
                f"{self.target.name} before trying again."
            )
        return found

    def backup_path(self, operation_id: str, name: str) -> Path:
        return self.backup_root / "album-covers" / operation_id / f"{name}{self.target.suffix}"

    def document(self) -> dict[str, object]:
        return {
            "version": 2
            if self.target.name == "thumb.jpg"
            or (self.existing is None and self.target.name == "cover.jpg")
            else 1,
            "kind": "album_cover",
            "owner": _path_identity_document(self.owner),
            "library_root": str(self.library_root),
            "backup_root": str(self.backup_root),
            "album": self.album,
            "device": self.device,
            "mapping_sha256": self.mapping_sha256,
            "decision_id": self.decision_id,
            "target": str(self.target),
            "target_key": self.target_key,
            "existing": None if self.existing is None else self.existing.document(),
            **(
                {"original_attributes": self.original_attributes}
                if self.original_attributes
                else {}
            ),
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "mime_type": self.mime_type,
        }

    def serialize(self) -> str:
        document = json.dumps(
            self.document(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if len(document) > _MAX_DOCUMENT:
            raise ValueError("The album cover preview is too large.")
        return document

    @classmethod
    def deserialize(cls, document: str) -> AlbumCoverPlan:
        try:
            if not 2 <= len(document) <= _MAX_DOCUMENT:
                raise ValueError
            fields = json.loads(document)
            existing = fields["existing"]
            plan = cls(
                owner=_identity_from_document(fields["owner"], SourceIdentity),
                library_root=Path(_require_text(fields["library_root"])),
                backup_root=Path(_require_text(fields["backup_root"])),
                album=_require_text(fields["album"]),
                device=_require_text(fields["device"]),
                mapping_sha256=_require_text(fields["mapping_sha256"]),
                decision_id=_require_text(fields["decision_id"]),
                target=Path(_require_text(fields["target"])),
                existing=None if existing is None else NfoFileSnapshot.from_document(existing),
                original_attributes=_require_int(fields.get("original_attributes", 0)),
                sha256=_require_text(fields["sha256"]),
                size_bytes=_require_int(fields["size_bytes"]),
                mime_type=_require_text(fields["mime_type"]),
            )
            if plan.serialize() != document:
                raise ValueError
            return plan
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as error:
            raise CompanionFileError("Stored album cover preview evidence is invalid.") from error


def album_cover_device(settings: UserSettings, device: str) -> KodiSettings:
    """Select an enabled device by label. Local files need no playlist or remote session."""
    matches = [
        view
        for view in kodi_devices(settings)
        if view.connection.enabled
        and view.connection.mappings
        and view.label.casefold() == device.strip().casefold()
    ]
    if len(matches) != 1:
        raise ValueError("Choose one enabled Kodi device with mapped folders by its unique name.")
    return matches[0]


def _require_mapped(view: KodiSettings, path: Path) -> None:
    mappings = view.connection.mappings
    mapped = map_network_path(str(path), mappings)
    local = local_path_for_server(mapped, mappings) if mapped else None
    if local is None or Path(local) != path:
        raise ValueError("The album folder must be mapped unambiguously for this device.")


def _mapping_digest(view: KodiSettings, target: Path, ignored_names: tuple[str, ...]) -> str:
    _require_mapped(view, target)
    mappings = view.connection.mappings
    roots = [(mapping.local_root, mapping.server_root) for mapping in mappings]
    # Include names left in place in the preview comparison, without widening the journal.
    proof = json.dumps(
        (view.label, view.connection.url, roots, *ignored_names), separators=(",", ":")
    )
    return hashlib.sha256(proof.encode()).hexdigest()


def _current_cover(session: Session, path: Path) -> SavedCover | None:
    saved = saved_cover_for(session, path)
    if saved is None or str(saved.path) != str(path):
        return None
    applied = newest_apply(session, saved.candidate_id)
    return None if applied is not None and applied[1] else saved


def album_cover_tracks(
    factory: SessionFactory,
    settings: UserSettings,
    device: str,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    outside: set[str] | None = None,
) -> tuple[tuple[Path, str], ...] | None:
    """One current saved picture per mapped folder. Do not open any file during discovery.
    ``outside`` (0.9.9) gets the other folders with a saved picture: the device's mappings don't
    reach them, so nothing is known about their covers."""
    view = album_cover_device(settings, device)
    folders: dict[str, tuple[Path, str]] = {}
    if progress is not None:
        progress(0, 0, "Finding saved covers")
    if is_cancelled is not None and is_cancelled():
        return None
    with factory() as session:
        ids = sorted(ReviewerDecisionRepository(session).approved_cover_candidates())
        for start in range(0, len(ids), 500):
            tracks = session.execute(
                select(InventoryRecordModel.path, InventoryRecordModel.album)
                .where(InventoryRecordModel.id.in_(ids[start : start + 500]))
                .order_by(InventoryRecordModel.id)
            )
            for position, (raw, album) in enumerate(tracks, start + 1):
                if progress is not None and position % 50 == 0:
                    progress(0, 0, f"Finding folders for {position:,} of {len(ids):,} saved covers")
                if is_cancelled is not None and is_cancelled():
                    return None
                path = Path(raw)
                if not _safe_path(path) or not map_network_path(
                    str(path), view.connection.mappings
                ):
                    if outside is not None and _current_cover(session, path) is not None:
                        outside.add(normalize_path(path.parent))
                    continue
                key = normalize_path(path.parent)
                if key not in folders and _current_cover(session, path) is not None:
                    folders[key] = (path, str(album or path.parent.name))
    return tuple(folders[key] for key in sorted(folders))


def _check_other_choices(session: Session, saved: SavedCover) -> None:
    # Query the indexed sibling set in chunks, then read decisions only where a cover is saved.
    siblings = [
        normalize_path(path)
        for path in folder_paths(saved.path.parent)
        if path != saved.path and is_audio_name(path)
    ]
    records = InventoryRecordModel
    repository = ReviewerDecisionRepository(session)
    for start in range(0, len(siblings), 500):
        tracks = dict(
            session.execute(
                select(records.id, records.path).where(
                    records.normalized_path.in_(siblings[start : start + 500])
                )
            ).all()
        )
        for identifier in repository.approved_cover_candidates(tracks):
            other = _current_cover(session, Path(tracks[identifier]))
            if other is not None and other.sha256 != saved.sha256:
                raise CompanionFileError("Tracks in this album have different saved covers.")


def check_album_cover(
    factory: SessionFactory,
    settings: UserSettings,
    store: ReviewedCoverStore,
    device: str,
    path: Path,
) -> tuple[AlbumCoverCheck, bytes]:
    """Use the Library tags only while each file still matches its scanned size and date."""
    view = album_cover_device(settings, device)
    if not _safe_path(path):
        raise ValueError("Choose an exact scanned track.")
    if settings.backup_strategy != "full_file" or not settings.backup_directory:
        raise ValueError("Choose a full-file recovery folder outside the Library.")
    backup = Path(settings.backup_directory).expanduser()
    if not _safe_path(backup):
        raise ValueError("Choose an absolute recovery folder outside the Library.")
    with factory() as session:
        saved = _current_cover(session, path)
        if saved is None:
            raise CompanionFileError("Choose a current saved cover for this track in Review.")
        record = session.get(InventoryRecordModel, saved.inventory_record_id)
        if (
            record is None
            or not record.album
            or record.status in {"error", "pending", "unavailable"}
        ):
            raise CompanionFileError("Rescan the album before saving its cover.")
        album = record.album.strip()
        roots = RootRepository(session).list_roots()
    try:
        _assert_no_reparse_components(backup)
        backup_root = settings_backup_root(settings)
        if backup_root is None or backup_root != backup:
            raise ValueError("The recovery folder changed. Check its path in Settings.")
        for root_path in available_mutation_roots(roots, settings):
            require_backup_outside_library(root_path, backup_root)
        for root in roots:
            if not root.available:
                require_backup_outside_library(root.path.absolute(), backup_root)
        # Check the selected mapping before enumerating the folder. Recheck the
        # actual file spelling as part of the immutable plan.
        _require_mapped(view, path)
        found, ignored = _cover_files(path.parent)
        target = found or _free_target(path.parent, ignored)
        if found is None and target.exists():
            raise CompanionFileError("The picture name is already in use. Check the folder again.")
        digest = _mapping_digest(view, target, ignored)
        if not _JPEG_NAME.fullmatch(target.name) and target.name != "thumb.jpg":
            if target.name.casefold() in {"folder.png", "cover.png"}:
                raise CompanionFileError(f"Kodi doesn't show {target.name}. {_JPEG_ONLY}")
            raise CompanionFileError(_JPEG_ONLY)
        (folder,) = _single_album_folders(factory, (path,), settings)
        require_backup_outside_library(folder.library_root, backup_root)
        with factory() as session:
            _check_other_choices(session, saved)
        payload = stored_payload(store, saved)
        if payload is None or saved.byte_count != len(payload.data):
            raise CompanionFileError("The exact saved cover is missing. Choose it again in Review.")
        if payload.content_type != "image/jpeg":
            raise CompanionFileError(_JPEG_ONLY)
        existing = _snapshot(target) if found is not None else None
        attributes = 0
        if existing is not None:
            observed = target.lstat()
            if (observed.st_dev, observed.st_ino) != (existing.device, existing.inode):
                raise CompanionFileError("The existing picture changed. Check the album again.")
            attributes = getattr(observed, "st_file_attributes", 0)
            if attributes & stat.FILE_ATTRIBUTE_READONLY or not observed.st_mode & stat.S_IWUSR:
                raise CompanionFileError("The existing picture is read-only.")
        # _single_album_folders checks the tags in the inventory with file fallback
        # disabled. Recheck the selected entry after examining the folder and pictures.
        _assert_no_reparse_components(path)
        track = path.lstat()
        if not stat.S_ISREG(track.st_mode) or not is_supported_media_path(path):
            raise CompanionFileError("The selected track is not a supported regular file.")
        owner = _ScannedTrack(path, track.st_size, track.st_mtime_ns)
        if (owner.size_bytes, owner.modified_time_ns) != (saved.size_bytes, saved.modified_time_ns):
            raise CompanionFileError("The selected track changed. Rescan the album.")
    except (MetadataMutationError, OSError) as error:
        raise CompanionFileError(
            "The album files could not be verified. Rescan the folder."
        ) from error
    return AlbumCoverCheck(
        owner=owner,
        library_root=folder.library_root,
        backup_root=backup_root,
        album=album,
        device=view.label,
        mapping_sha256=digest,
        decision_id=saved.decision_id,
        ignored_names=ignored,
        target=target,
        existing=existing,
        original_attributes=attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM),
        sha256=saved.sha256,
        size_bytes=len(payload.data),
    ), payload.data


def plan_album_cover(
    factory: SessionFactory,
    settings: UserSettings,
    store: ReviewedCoverStore,
    device: str,
    path: Path,
) -> tuple[AlbumCoverPlan, bytes]:
    """Recheck the folder and bind the entire track before every preview and write."""
    checked, data = check_album_cover(factory, settings, store, device, path)
    try:
        owner = capture_source_identity(path)
    except (MetadataMutationError, OSError) as error:
        raise CompanionFileError(
            "The album files could not be verified. Rescan the folder."
        ) from error
    if (owner.size_bytes, owner.modified_time_ns) != (
        checked.owner.size_bytes,
        checked.owner.modified_time_ns,
    ):
        raise CompanionFileError("The selected track changed. Rescan the album.")
    return AlbumCoverPlan(
        owner=owner,
        library_root=checked.library_root,
        backup_root=checked.backup_root,
        album=checked.album,
        device=checked.device,
        mapping_sha256=checked.mapping_sha256,
        decision_id=checked.decision_id,
        ignored_names=checked.ignored_names,
        target=checked.target,
        existing=checked.existing,
        original_attributes=checked.original_attributes,
        sha256=checked.sha256,
        size_bytes=checked.size_bytes,
    ), data
