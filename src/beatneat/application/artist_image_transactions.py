"""Review, publish and undo an artist-folder image without changing any audio files."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from beatneat.application.artist_image_discovery import MAX_ARTIST_IMAGE_BYTES
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.intake_inbox import saved_intake_folders
from beatneat.application.media_server_settings import local_path_for_server, map_network_path
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    SourceIdentity,
    _identity_from_document,
    _path_identity_document,
    _require_bool,
    _require_int,
    _require_text,
)
from beatneat.application.plex_nfo_planning import (
    NfoFileSnapshot,
    _folder_audio,
    read_sidecar_file,
    reviewed_sidecar_scope,
)
from beatneat.application.plex_nfo_transactions import ReviewedSidecarTransactions
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import ArtistImageEventModel
from beatneat.db.plex_nfo_repository import PlexNfoEventStore
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.folder_art import PLEX_IMAGE_SUFFIXES
from beatneat.domain.placeholder_tags import album_folder
from beatneat.providers.artist_images import ArtistImage
from beatneat.providers.artwork import _image_type_from_signature, validate_artwork_bytes
from beatneat.providers.http import ProviderResponseError

_POSTER_NAMES: Final = frozenset(
    {
        "artist",
        "artist-cover",
        "artist-default",
        "artist-folder",
        "artist-poster",
        "cover",
        "default",
        "folder",
        "poster",
    }
)
_FOLDER_IMAGE_TYPES: Final = {"image/jpeg": ".jpg", "image/png": ".png"}
_PREVIEW_AGAIN = "Preview this artist image again to confirm the current files."


def kodi_artist_mapping(settings: UserSettings, source: Path) -> str | None:
    """Bind the local artist picture to enabled devices that map back to this folder."""
    target = Path(album_folder(source)).parent / "artist.jpg"
    matches = []
    for device in settings.media_server_kodi:
        if not device.enabled:
            continue
        mapped = map_network_path(str(target), device.mappings)
        if mapped is None:
            continue
        local = local_path_for_server(mapped, device.mappings)
        if local is not None and Path(local) == target:
            matches.append((device.name, mapped))
    if not matches:
        return None
    return hashlib.sha256(json.dumps(sorted(matches)).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ArtistFolderPlan:
    owner: SourceIdentity
    owner_count: int
    owners_sha256: str
    target: Path
    library_root: Path
    backup_root: Path
    image: ArtistImage
    mime_type: str
    size_bytes: int
    sha256: str
    existing: NfoFileSnapshot | None
    personal_use_confirmed: bool = False
    kodi_mapping_sha256: str | None = None

    def __post_init__(self) -> None:
        folder = Path(album_folder(self.owner.path)).parent
        suffix = _FOLDER_IMAGE_TYPES.get(self.mime_type)
        if (
            suffix is None
            or self.target.parent != folder
            or self.target.name not in {f"artist-poster{suffix}", f"artist{suffix}"}
            or (
                self.kodi_mapping_sha256 is not None
                and (
                    self.target.name != "artist.jpg"
                    or not re.fullmatch(r"[0-9a-f]{64}", self.kodi_mapping_sha256)
                )
            )
            or folder == self.library_root
            or not folder.is_relative_to(self.library_root)
            or self.library_root.is_relative_to(self.backup_root)
            or self.backup_root.is_relative_to(self.library_root)
            or not 1 <= self.owner_count <= 512
            or not re.fullmatch(r"[0-9a-f]{64}", self.owners_sha256)
            or not re.fullmatch(r"[0-9a-f]{64}", self.sha256)
            or not 1 <= self.size_bytes <= MAX_ARTIST_IMAGE_BYTES
            or any(
                not path.is_absolute() or ".." in path.parts
                for path in (self.owner.path, self.library_root, self.backup_root)
            )
            or (
                self.existing is not None
                and (
                    self.existing.identity.path != self.target
                    or not 0 <= self.existing.identity.size_bytes <= MAX_ARTIST_IMAGE_BYTES
                )
            )
        ):
            raise ValueError("The artist image plan does not match its exact folder and file.")

    @property
    def destination(self) -> str:
        if self.kodi_mapping_sha256 is not None:
            return "kodi"
        return "navidrome" if self.target.stem == "artist" else "folder"

    @property
    def target_key(self) -> str:
        return "folder:" + normalize_path(self.target.parent)

    @property
    def stage_prefix(self) -> str:
        return "artist-image"

    def current_target(self) -> NfoFileSnapshot | None:
        return _current_artist_image(self.target, kodi=self.destination == "kodi")

    def backup_path(self, operation_id: str, name: str) -> Path:
        return self.backup_root / "artist-images" / operation_id / f"{name}{self.target.suffix}"

    def document(self) -> dict[str, object]:
        return {
            "version": 1,
            "kind": "folder",
            "owner": _path_identity_document(self.owner),
            "owner_count": self.owner_count,
            "owners_sha256": self.owners_sha256,
            "target": str(self.target),
            "target_key": self.target_key,
            "library_root": str(self.library_root),
            "backup_root": str(self.backup_root),
            "image": self.image.document(),
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "existing": None if self.existing is None else self.existing.document(),
            "personal_use_confirmed": self.personal_use_confirmed,
            **(
                {"kodi_mapping_sha256": self.kodi_mapping_sha256}
                if self.kodi_mapping_sha256 is not None
                else {}
            ),
        }

    def serialize(self) -> str:
        return _plan_json(self.document())

    @classmethod
    def deserialize(cls, document: str) -> ArtistFolderPlan:
        try:
            if not 2 <= len(document) <= 65_536:
                raise ValueError("The artist image plan is too large.")
            fields = json.loads(document)
            image = fields["image"]
            image.pop("selection_id")
            existing = fields["existing"]
            plan = cls(
                owner=_identity_from_document(fields["owner"], SourceIdentity),
                owner_count=_require_int(fields["owner_count"]),
                owners_sha256=_require_text(fields["owners_sha256"]),
                target=Path(_require_text(fields["target"])),
                library_root=Path(_require_text(fields["library_root"])),
                backup_root=Path(_require_text(fields["backup_root"])),
                image=ArtistImage(**image),
                mime_type=_require_text(fields["mime_type"]),
                size_bytes=_require_int(fields["size_bytes"]),
                sha256=_require_text(fields["sha256"]),
                existing=None if existing is None else NfoFileSnapshot.from_document(existing),
                personal_use_confirmed=_require_bool(fields["personal_use_confirmed"]),
                kodi_mapping_sha256=(
                    _require_text(fields["kodi_mapping_sha256"])
                    if "kodi_mapping_sha256" in fields
                    else None
                ),
            )
            if plan.serialize() != document:
                raise ValueError("The artist image plan changed.")
            return plan
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            raise CompanionFileError("Stored artist image preview evidence is invalid.") from exc


def _plan_json(document: dict[str, object]) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def artist_image_store(factory: SessionFactory) -> PlexNfoEventStore:
    return PlexNfoEventStore(factory, model=ArtistImageEventModel, label="artist image")


class ArtistFolderImageTransactions(ReviewedSidecarTransactions[ArtistFolderPlan]):
    def __init__(self, factory: SessionFactory) -> None:
        super().__init__(
            artist_image_store(factory),
            deserialize=ArtistFolderPlan.deserialize,
            require_current=self._require_folder_current,
            preview_again=_PREVIEW_AGAIN,
            label="artist image",
            accepts_event=lambda event: event.target_key.startswith("folder:"),
        )
        self._factory = factory

    def _require_folder_current(self, plan: ArtistFolderPlan) -> None:
        if plan.kodi_mapping_sha256 is not None:
            with self._factory() as session:
                settings = UserSettingsRepository(session).load()
            if kodi_artist_mapping(settings, plan.owner.path) != plan.kodi_mapping_sha256:
                raise CompanionFileError("The Kodi mapping changed. Preview the picture again.")
        fresh = _refresh_folder_plan(self._factory, plan)
        if fresh != plan:
            raise CompanionFileError(_PREVIEW_AGAIN)


def plan_artist_folder_image(
    factory: SessionFactory,
    path: Path,
    library_root: Path,
    backup_root: Path,
    image: ArtistImage,
    data: bytes,
    *,
    personal_use_confirmed: bool = False,
    navidrome: bool = False,
    kodi_mapping_sha256: str | None = None,
) -> ArtistFolderPlan:
    mime = artist_image_mime(data)
    suffix = _FOLDER_IMAGE_TYPES.get(mime)
    if suffix is None:
        raise CompanionFileError("Artist-folder images must be JPEG or PNG.")
    kodi = kodi_mapping_sha256 is not None
    if kodi and mime != "image/jpeg":
        raise CompanionFileError("Choose a JPEG for Kodi's artist.jpg.")
    stem = "artist" if navidrome or kodi else "artist-poster"
    owner, count, digest, target, existing = _folder_evidence(
        factory, path, library_root, backup_root, image.artist_id, f"{stem}{suffix}", kodi=kodi
    )
    return ArtistFolderPlan(
        owner,
        count,
        digest,
        target,
        library_root,
        backup_root,
        image,
        mime,
        len(data),
        hashlib.sha256(data).hexdigest(),
        existing,
        personal_use_confirmed,
        kodi_mapping_sha256,
    )


def artist_image_mime(data: bytes) -> str:
    inferred_mime = _image_type_from_signature(data)
    if inferred_mime is None or not 1 <= len(data) <= MAX_ARTIST_IMAGE_BYTES:
        raise CompanionFileError("The artist image must be a JPEG, PNG, or WebP under 10 MB.")
    try:
        return validate_artwork_bytes(url="", data=data, content_type=inferred_mime).content_type
    except ProviderResponseError as exc:
        raise CompanionFileError("The artist image could not be decoded safely.") from exc


def _refresh_folder_plan(factory: SessionFactory, plan: ArtistFolderPlan) -> ArtistFolderPlan:
    owner, count, digest, target, existing = _folder_evidence(
        factory,
        plan.owner.path,
        plan.library_root,
        plan.backup_root,
        plan.image.artist_id,
        plan.target.name,
        kodi=plan.destination == "kodi",
    )
    return replace(
        plan, owner=owner, owner_count=count, owners_sha256=digest, target=target, existing=existing
    )


def _folder_evidence(
    factory: SessionFactory,
    path: Path,
    library_root: Path,
    backup_root: Path,
    artist_id: str,
    filename: str,
    *,
    kodi: bool,
) -> tuple[SourceIdentity, int, str, Path, NfoFileSnapshot | None]:
    intake_folders = saved_intake_folders(factory)
    owner, paths, digest, folder, _payload = reviewed_sidecar_scope(
        factory,
        path,
        library_root,
        backup_root,
        "artist",
        required_artist_id=artist_id,
        intake_folders=intake_folders,
    )
    target = folder / filename
    try:
        existing = _current_artist_image(target, kodi=kodi)
        if (
            capture_source_identity(path) != owner
            or _folder_audio(folder, "artist", intake_folders) != paths
        ):
            raise CompanionFileError("The artist folder changed while preparing its image.")
    except (MetadataMutationError, OSError, ValueError) as exc:
        raise CompanionFileError(str(exc)) from exc
    return owner, len(paths), digest, target, existing


def _current_artist_image(target: Path, *, kodi: bool) -> NfoFileSnapshot | None:
    _assert_no_reparse_components(target.parent)
    with os.scandir(target.parent) as entries:
        for index, entry in enumerate(entries, 1):
            if index > 4096:
                raise CompanionFileError("The artist folder is too large to verify at once.")
            path = Path(entry.name)
            if kodi and entry.name.casefold() in {"artist-poster.jpg", "artist-poster.png"}:
                _assert_no_reparse_components(Path(entry.path))
                if not stat.S_ISREG(entry.stat(follow_symlinks=False).st_mode):
                    raise CompanionFileError("The existing artist poster is not a regular file.")
                continue
            if (
                path.name != target.name
                and (
                    path.stem.casefold() in _POSTER_NAMES
                    or (kodi and path.stem.casefold() == "thumb")
                )
                and path.suffix.casefold() in PLEX_IMAGE_SUFFIXES
            ):
                raise CompanionFileError(
                    f"A different artist poster already exists at {path.name}. Move the extra "
                    f"picture to a safe folder and check the name {target.name}."
                )
    try:
        return read_sidecar_file(target, maximum_bytes=MAX_ARTIST_IMAGE_BYTES)[0]
    except FileNotFoundError:
        return None
