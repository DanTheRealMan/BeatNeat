"""Plan exact album images without modifying any audio or folder files."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from PIL import Image

from beatneat.application.artwork_mutation import ArtworkMutationAuthorization
from beatneat.application.artwork_service import ArtworkCandidate, ArtworkDiscovery
from beatneat.application.companion_creation import (
    CompanionCreationPlan,
    CompanionCreationService,
    CompanionKind,
    check_unoccupied,
)
from beatneat.application.companion_files import folder_paths, is_audio_name
from beatneat.application.cover_originals import PreservedCover, require_folder_originals
from beatneat.application.folder_art import FolderArtAuditService
from beatneat.application.intake_inbox import is_manual_lane
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.media_server_settings import map_navidrome_path
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.path_readiness import settings_backup_root
from beatneat.config import UserSettings
from beatneat.db.companion_creation_repository import CompanionCreationEvent
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.folder_art import PLEX_IMAGE_SUFFIXES
from beatneat.providers.artwork import ArtworkImageBytes, validate_artwork_bytes
from beatneat.providers.coverartarchive import CoverArtImage, CoverArtRelease

_DISC_NUMBER = re.compile(r"\b(?:disc|disk|cd)\s*([1-9][0-9]{0,2})\b", re.IGNORECASE)
_MAX_BYTES = 25_000_000
_EXTENSION = {"image/jpeg": ".jpg", "image/png": ".png"}
_RELEASE = re.compile(r"https://coverartarchive\.org/release/([0-9a-f-]{36})/?", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class CoverCompanion:
    owner: Path
    library_root: Path
    target: Path
    kind: CompanionKind
    image: ArtworkImageBytes = field(repr=False)
    sha256: str
    transaction_owner: Path | None = None
    folder_image_format: str | None = None

    def plan(self, backup_root: Path, authority: str) -> CompanionCreationPlan:
        return CompanionCreationPlan(
            self.kind,
            self.owner,
            self.target,
            self.library_root,
            backup_root,
            authority,
            len(self.image.data),
            self.sha256,
        )

    def document(self) -> dict[str, object]:
        result: dict[str, object] = {
            "path": str(self.target),
            "track": str(self.owner),
            "kind": self.kind,
            "sha256": self.sha256,
            "size_bytes": len(self.image.data),
            "width": self.image.width,
            "height": self.image.height,
            "source_url": self.image.url,
        }
        if self.transaction_owner is not None:
            result["attached_to_track"] = str(self.transaction_owner)
        return result


@dataclass(frozen=True, slots=True)
class _Folder:
    owner: Path
    library_root: Path
    disc_numbers: frozenset[int]


def selected_archive_release(
    discovery: ArtworkDiscovery | None,
    chosen: CoverArtImage,
    *,
    load: Callable[[str], CoverArtRelease],
) -> CoverArtRelease | None:
    """Use the exact release that owns the selected front image."""

    if chosen.provider_key != "coverartarchive" or not chosen.front:
        return None
    match = _RELEASE.fullmatch(chosen.provider_url or "")
    if match is None:
        return None
    try:
        release_id = str(UUID(match[1]))
    except ValueError:
        return None
    release = None if discovery is None else discovery.release
    if release is None or release.release_id != release_id:
        release = load(release_id)
    if release.release_id != release_id or not any(
        image.image_id == chosen.image_id and image.front for image in release.images
    ):
        return None
    return release


def plan_cover_companions(
    factory: SessionFactory,
    tracks: Sequence[Path],
    *,
    settings: UserSettings,
    backup_root: Path,
    front: ArtworkImageBytes,
    release: CoverArtRelease | None,
    load_image: Callable[[ArtworkDiscovery, ArtworkCandidate], ArtworkImageBytes],
) -> tuple[PreservedCover | None, tuple[CoverCompanion, ...]]:
    keep_original = settings.artwork_preserve_capped_originals and (
        max(front.width, front.height) > settings.artwork_max_dimension
    )
    extras = release is not None and (
        settings.artwork_save_back_cover or settings.artwork_save_disc_images
    )
    navidrome = any(_navidrome_cover(track, settings) for track in tracks)
    if not keep_original and not extras and not navidrome:
        return None, ()
    folders = _single_album_folders(factory, tracks, settings)
    if not folders:
        raise ValueError("Scan the affected folder and verify that it holds one album.")
    existing: list[Path] = []
    companions: list[CoverCompanion] = []
    loaded: dict[int, ArtworkImageBytes] = {}
    folder_front = folder_front_image(front, settings=settings) if keep_original else front
    front_digest = hashlib.sha256(folder_front.data).hexdigest()
    navidrome_front = folder_front
    if navidrome and navidrome_front.content_type not in _EXTENSION:
        navidrome_front = folder_front_image(
            front, settings=settings.model_copy(update={"artwork_folder_image_format": "jpeg"})
        )
    navidrome_digest = hashlib.sha256(navidrome_front.data).hexdigest() if navidrome else ""
    for folder in folders:
        if navidrome and _navidrome_cover(folder.owner, settings):
            if _image_names(folder.owner.parent, "cover"):
                raise ValueError("A cover file already exists in the Navidrome album folder.")
            companions.append(
                _proposal(folder, "cover", "cover_front", navidrome_front, navidrome_digest)
            )
        if keep_original:
            variants = _image_names(folder.owner.parent, "Folder")
            if variants:
                matching = require_folder_originals(
                    factory, (folder.owner,), front_digest, len(folder_front.data)
                )
                if tuple(variants) != matching:
                    raise ValueError("A full-size original has a conflicting Folder image name.")
                existing.extend(matching)
            else:
                companions.append(
                    replace(
                        _proposal(folder, "Folder", "cover_front", folder_front, front_digest),
                        folder_image_format=settings.artwork_folder_image_format,
                    )
                )
        if extras and release is not None:
            for stem, kind, image in _extras(folder, settings, release):
                if _image_names(folder.owner.parent, stem):
                    raise ValueError(f"A companion file already exists for {stem}.")
                if image.image_id not in loaded:
                    candidate = ArtworkCandidate(image, None)
                    bound = ArtworkDiscovery(release=release, candidates=(candidate,))
                    loaded[image.image_id] = load_image(bound, candidate)
                    if sum(len(value.data) for value in loaded.values()) > _MAX_BYTES:
                        raise ValueError("The back and disc images exceed the preview size limit.")
                item = loaded[image.image_id]
                companions.append(
                    _proposal(folder, stem, kind, item, hashlib.sha256(item.data).hexdigest())
                )
    for proposal in companions:
        check_unoccupied(proposal.plan(backup_root, str(UUID(int=0))))
    retained = (
        PreservedCover(front_digest, len(folder_front.data), tuple(existing)) if existing else None
    )
    return retained, tuple(companions)


def _navidrome_cover(path: Path, settings: UserSettings) -> bool:
    connection = settings.media_server_navidrome
    return (
        connection.enabled
        and connection.save_cover_file
        and map_navidrome_path(str(path), connection.mappings) is not None
    )


def folder_front_image(front: ArtworkImageBytes, *, settings: UserSettings) -> ArtworkImageBytes:
    """Prepare the exact full-size Folder image the preview will bind."""

    if settings.artwork_folder_image_format != "jpeg" or front.content_type == "image/jpeg":
        return front
    with Image.open(BytesIO(front.data)) as source, BytesIO() as buffer:
        if "A" in source.getbands() or "transparency" in source.info:
            foreground = source.convert("RGBA")
            image = Image.new("RGB", foreground.size, "white")
            image.paste(foreground, mask=foreground.getchannel("A"))
        else:
            image = source.convert("RGB")
        image.save(buffer, format="JPEG", quality=95, subsampling=0)
        return validate_artwork_bytes(
            url=front.url,
            final_url=front.final_url,
            content_type="image/jpeg",
            data=buffer.getvalue(),
        )


def plan_cover_companion_copies(
    factory: SessionFactory,
    sibling_tracks: Sequence[Path],
    images: Sequence[CoverCompanion],
    *,
    transaction_owner: Path,
    backup_root: Path,
    settings: UserSettings,
) -> tuple[CoverCompanion, ...]:
    """Copy only the previewed companion roles into explicitly reviewed same-album folders."""
    if not settings.copy_shared_album_images:
        raise ValueError("Enable copying shared album images before adding another folder.")
    if not images:
        raise ValueError("There are no new album images to copy into the other folders.")
    unique: dict[str, CoverCompanion] = {}
    for image in images:
        name = image.target.name.casefold()
        previous = unique.setdefault(name, image)
        if previous.sha256 != image.sha256:
            raise ValueError("Different images would use the same companion name.")
    copies = []
    for folder in _single_album_folders(factory, sibling_tracks, settings):
        for image in unique.values():
            if (
                image.kind == "cover_front"
                and image.target.stem == "cover"
                and not _navidrome_cover(folder.owner, settings)
            ):
                continue
            proposal = replace(
                image,
                owner=folder.owner,
                library_root=folder.library_root,
                target=folder.owner.parent / image.target.name,
                transaction_owner=transaction_owner,
            )
            check_unoccupied(proposal.plan(backup_root, str(UUID(int=0))))
            copies.append(proposal)
    return tuple(copies)


def verify_cover_companions(
    factory: SessionFactory,
    tracks: Sequence[Path],
    companions: Sequence[CoverCompanion],
    *,
    settings: UserSettings,
    backup_root: Path,
    backup_retained: bool,
) -> None:
    if not companions:
        return
    if any(
        item.folder_image_format is not None
        and item.folder_image_format != settings.artwork_folder_image_format
        for item in companions
    ):
        raise ValueError("The Folder image format changed after the preview. Preview again.")
    enabled = {
        "cover_front": settings.artwork_preserve_capped_originals,
        "cover_back": settings.artwork_save_back_cover,
        "cover_disc": settings.artwork_save_disc_images,
    }
    # The track backup is required for Undo. Its retention was confirmed with the
    # picture, while the destination and permissions still have to be current.
    if (
        not backup_retained
        or settings_backup_root(settings) != backup_root
        or any(
            not (
                _navidrome_cover(item.target, settings)
                if item.kind == "cover_front" and item.target.stem == "cover"
                else enabled.get(item.kind, False)
            )
            for item in companions
        )
        or (
            not settings.copy_shared_album_images
            and any(item.transaction_owner is not None for item in companions)
        )
    ):
        raise ValueError("The album image settings changed after its preview.")
    folders = {item.owner.parent: item for item in _single_album_folders(factory, tracks, settings)}
    for item in companions:
        folder = folders.get(item.target.parent)
        if folder is None or folder.library_root != item.library_root or item.owner not in tracks:
            raise ValueError("The companion's verified album folder changed after preview.")
        check_unoccupied(item.plan(backup_root, str(UUID(int=0))))


type PublishedCompanions = tuple[tuple[CoverCompanion, CompanionCreationEvent], ...]


def publish_cover_companions(
    factory: SessionFactory,
    companions: Sequence[CoverCompanion],
    *,
    backup_root: Path,
    authorizations: Sequence[tuple[Path, ArtworkMutationAuthorization]],
    source_identities: Sequence[SourceIdentity],
) -> tuple[dict[Path, str], PublishedCompanions]:
    """Publish every reviewed image before the first embedding starts."""

    if not companions:
        return {}, ()
    service = CompanionCreationService(factory)
    published: list[tuple[CoverCompanion, CompanionCreationEvent]] = []
    parents: dict[Path, str] = {}
    authority = {source: item.decision_id for source, item in authorizations}
    sources = {item.path: item for item in source_identities}
    try:
        for item in companions:
            parent_source = item.transaction_owner or item.owner
            parent = parents.setdefault(parent_source, uuid4().hex)
            parent_authority = authority[parent_source]
            plan = item.plan(
                backup_root,
                str(uuid4()) if item.transaction_owner is not None else parent_authority,
            )
            if item.transaction_owner is not None:
                service.store.authorize_cover_copy(
                    authority=plan.authority,
                    parent_decision_id=parent_authority,
                    parent_operation_id=parent,
                    parent_source=str(parent_source),
                    plan_document=plan.serialize(),
                )
            event = service.publish(
                plan,
                data=item.image.data,
                owner=sources[item.owner],
                parent_operation_id=parent,
            )
            published.append((item, event))
        for _item, event in published:
            service.verify_published(event)
    except Exception:
        for _item, event in published:
            service.finish(event)
        raise
    return parents, tuple(published)


def finish_cover_companions(
    factory: SessionFactory, companions: PublishedCompanions
) -> list[dict[str, object]]:
    if not companions:
        return []
    service = CompanionCreationService(factory)
    receipts = []
    for item, event in companions:
        service.finish(event)
        latest = service.store.load(event.operation_id)[-1]
        receipts.append(
            {
                **item.document(),
                "operation_id": event.operation_id,
                "parent_operation_id": event.parent_operation_id,
                "status": {
                    "COMMITTED": "created",
                    "ABORTED": "rolled_back",
                }.get(latest.event_type, "recovery_required"),
            }
        )
    return receipts


def _single_album_folders(
    factory: SessionFactory, tracks: Sequence[Path], settings: UserSettings
) -> tuple[_Folder, ...]:
    auditor = FolderArtAuditService(factory, intake_folders=(), max_tag_reads_per_folder=0)
    folders: dict[Path, list[Path]] = {}
    for track in tracks:
        folders.setdefault(track.parent, []).append(track)
    with factory() as session:
        roots = RootRepository(session).list_roots()
    result = []
    for folder, owners in sorted(folders.items()):
        owner = owners[0]
        root = containing_mutation_root(owner, roots, settings)
        listing = auditor.list_folder(folder)
        album = auditor.analyze(listing)
        actual = {normalize_path(path) for path in folder_paths(folder) if is_audio_name(path)}
        inventoried = {normalize_path(path) for path, _, _ in listing.audio_files}
        if (
            album.album_count > 1
            and not album.unread_track_count
            and not album.untitled_track_count
        ):
            if album.album_count == 2:
                raise ValueError("This folder holds two albums. One picture can't stand for both.")
            raise ValueError(
                f"This folder holds {album.album_count:,} albums. "
                "One picture can't stand for all of them."
            )
        if (
            root is None
            or is_manual_lane(folder, settings.intake_folders)
            or listing.error is not None
            or album.album_count != 1
            or album.unread_track_count
            or album.untitled_track_count
            or actual != inventoried
            or not {normalize_path(path) for path in owners} <= inventoried
        ):
            raise ValueError("Scan the affected folder and verify that it holds one album.")
        with factory() as session:
            inventory = InventoryRepository(session)
            numbers = frozenset(
                record.disc_number
                for path, _, _ in listing.audio_files
                if (record := inventory.get_by_path(path)) is not None
                and record.disc_number is not None
                and record.disc_number > 0
            )
        result.append(_Folder(owner, root, numbers))
    return tuple(result)


def _image_names(folder: Path, stem: str) -> tuple[Path, ...]:
    return tuple(
        path
        for path in folder_paths(folder)
        if path.stem.casefold() == stem.casefold() and path.suffix.casefold() in PLEX_IMAGE_SUFFIXES
    )


def _extras(
    folder: _Folder, settings: UserSettings, release: CoverArtRelease
) -> tuple[tuple[str, CompanionKind, CoverArtImage], ...]:
    approved = tuple(image for image in release.images if image.approved and not image.front)
    results: list[tuple[str, CompanionKind, CoverArtImage]] = []
    if settings.artwork_save_back_cover:
        back = next((image for image in approved if image.back), None)
        if back is not None:
            results.append(("back", "cover_back", back))
    if settings.artwork_save_disc_images:
        media = tuple(image for image in approved if not image.back and "Medium" in image.types)
        numbered: dict[int, list[CoverArtImage]] = {}
        for image in media:
            numbers = set(_DISC_NUMBER.findall(image.comment or ""))
            if len(numbers) == 1:
                numbered.setdefault(int(next(iter(numbers))), []).append(image)
        if len(folder.disc_numbers) > 1:
            for number in sorted(folder.disc_numbers):
                matches = numbered.get(number, ())
                if len(matches) == 1:
                    results.append((f"disc{number}", "cover_disc", matches[0]))
        elif folder.disc_numbers:
            number = next(iter(folder.disc_numbers))
            selected = numbered.get(number, ())
            if len(selected) == 1:
                results.append(("disc", "cover_disc", selected[0]))
            elif number == 1 and len(media) == 1 and not numbered:
                results.append(("disc", "cover_disc", media[0]))
        elif len(media) == 1 and not numbered.keys() - {1}:
            results.append(("disc", "cover_disc", media[0]))
    return tuple(results)


def _proposal(
    folder: _Folder, stem: str, kind: CompanionKind, image: ArtworkImageBytes, digest: str
) -> CoverCompanion:
    extension = _EXTENSION.get(image.content_type)
    if extension is None:
        raise ValueError("Only verified JPEG and PNG images can accompany an album.")
    return CoverCompanion(
        folder.owner,
        folder.library_root,
        folder.owner.parent / f"{stem}{extension}",
        kind,
        image,
        digest,
    )
