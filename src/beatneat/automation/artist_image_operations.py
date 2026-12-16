"""Shared artist image Gallery and confirmed write operations."""

from __future__ import annotations

import base64
import re
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageOps

from beatneat import platform_paths
from beatneat.application.artist_image_attribution import with_artist_attribution
from beatneat.application.artist_image_discovery import (
    MAX_ARTIST_IMAGE_BYTES,
    ArtistImageDiscovery,
    build_artist_image_discovery,
)
from beatneat.application.artist_image_transactions import (
    ArtistFolderImageTransactions,
    ArtistFolderPlan,
    artist_image_mime,
    artist_image_store,
    kodi_artist_mapping,
    plan_artist_folder_image,
)
from beatneat.application.artist_plex_posters import ArtistPlexPlan, ArtistPlexPosterTransactions
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.library_boundaries import (
    available_mutation_roots,
    containing_mutation_root,
)
from beatneat.application.media_server_settings import map_navidrome_path
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
    capture_source_identity,
)
from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.config import UserSettings
from beatneat.db.plex_nfo_repository import PREVIEW_SECONDS, PlexNfoEvent
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.placeholder_tags import album_folder
from beatneat.domain.various_artists import MUSICBRAINZ_VARIOUS_ARTISTS_ID
from beatneat.providers.artist_images import ArtistImage
from beatneat.providers.http import ProviderHttpError, ProviderResponseError

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type _WritePlan = ArtistFolderPlan | ArtistPlexPlan

_REFUSALS = (
    CompanionFileError,
    MetadataMutationError,
    OSError,
    PlexIntegrationError,
    ProviderHttpError,
    ProviderResponseError,
)


class ArtistImageOperations:
    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._factory = service.session_factory
        self._folder = ArtistFolderImageTransactions(self._factory)
        self._plex = ArtistPlexPosterTransactions(self._factory)
        self._store = artist_image_store(self._factory)

    def discover(self, path: Path, *, include_wikimedia: bool) -> dict[str, Any]:
        settings = self._service._settings()
        try:
            owner, artist_id, _ = self._source(path, settings)
            result = self._discovery(settings, include_wikimedia).discover(artist_id)
        except _REFUSALS as exc:
            raise ValueError(str(exc)) from exc
        return {
            "status": "incomplete" if result.unavailable_sources else "ready",
            "artist": {
                "id": result.artist.artist_id,
                "name": result.artist.name,
                "url": f"https://musicbrainz.org/artist/{result.artist.artist_id}",
            },
            "images": [
                _image_document(image, settings, result.original_dimensions.get(image.selection_id))
                for image in result.images
            ],
            "unavailable_sources": list(result.unavailable_sources),
            "included_wikimedia": include_wikimedia,
            "plex_available": bool(settings.plex_enabled and settings.plex_library_key),
            "navidrome_available": _mapped_navidrome_artist(settings, owner.path),
            "kodi_available": kodi_artist_mapping(settings, owner.path) is not None,
        }

    def thumbnail(
        self, path: Path, selection_id: str, *, include_wikimedia: bool
    ) -> dict[str, Any]:
        settings = self._service._settings()
        try:
            _, artist_id, _ = self._source(path, settings)
            discovery = self._discovery(settings, include_wikimedia)
            selected = _select(discovery, artist_id, selection_id)
            image = discovery.image(selected, thumbnail=True)
        except _REFUSALS as exc:
            raise ValueError(str(exc)) from exc
        return {
            "selection_id": selected.selection_id,
            "mime_type": image.content_type,
            "width": image.width,
            "height": image.height,
            "data_base64": base64.b64encode(image.data).decode("ascii"),
        }

    def preview(
        self,
        path: Path,
        selection_id: str,
        *,
        destination: str,
        include_wikimedia: bool,
        replace_existing: bool,
        personal_use_confirmed: bool,
    ) -> dict[str, Any]:
        settings = self._service._settings()
        try:
            if destination not in {"folder", "navidrome", "kodi", "plex"}:
                raise ValueError("Choose the artist folder, Navidrome, Kodi or Plex.")
            owner, artist_id, root = self._source(path, settings)
            navidrome = destination == "navidrome"
            if navidrome and not _mapped_navidrome_artist(settings, owner.path):
                raise ValueError("Enable Navidrome and map this artist folder in Settings.")
            kodi_mapping = None
            if destination == "kodi":
                kodi_mapping = kodi_artist_mapping(settings, owner.path)
                if kodi_mapping is None:
                    raise ValueError("Enable Kodi and map this artist folder in Settings.")
            backup = self._backup_root(settings)
            discovery = self._discovery(settings, include_wikimedia)
            selected = _select(discovery, artist_id, selection_id)
            personal_use_confirmed = _standing_permission(
                selected, settings, personal_use_confirmed
            )
            _require_licence(selected, settings, personal_use_confirmed)
            data = with_artist_attribution(
                discovery.image(selected, thumbnail=False).data, selected
            )
            preview_image = _preview_image(data)
            max_path = settings_max_path(settings)
            plan: _WritePlan
            if destination in {"folder", "navidrome", "kodi"}:
                plan = plan_artist_folder_image(
                    self._factory,
                    owner.path,
                    root,
                    backup,
                    selected,
                    data,
                    personal_use_confirmed=personal_use_confirmed,
                    navidrome=navidrome,
                    kodi_mapping_sha256=kodi_mapping,
                )
                if plan.owner != owner:
                    raise CompanionFileError("The scanned track changed while preparing its image.")
                current_preview = _current_folder_preview(plan)
                self._require_space(plan, reserve=False)
                event = self._folder.preview(
                    plan, replace_existing=replace_existing, max_path=max_path
                )
            else:
                client, library_key, rating_key = self._plex_target(owner.path)
                plan, current_data = self._plex.plan(
                    client,
                    library_key,
                    rating_key,
                    backup,
                    selected,
                    data,
                    source=owner,
                    personal_use_confirmed=personal_use_confirmed,
                )
                if capture_source_identity(owner.path) != owner:
                    raise CompanionFileError("The scanned track changed while preparing its image.")
                current_preview = _preview_image(current_data)
                self._require_space(plan, reserve=False)
                event = self._plex.preview(plan, max_path=max_path)
        except _REFUSALS as exc:
            raise ValueError(str(exc)) from exc
        return {
            "status": "ready",
            "confirmation_id": event.operation_id,
            "expires_at": datetime.fromtimestamp(
                event.occurred_at + PREVIEW_SECONDS, UTC
            ).isoformat(),
            "preview_png_base64": preview_image,
            "current_preview_png_base64": current_preview,
            **_summary(plan),
        }

    def execute(self, confirmation_id: str) -> dict[str, Any]:
        settings = self._service._settings()
        events = self._store.transaction(confirmation_id)
        if len(events) != 1 or events[0].phase != "PREVIEWED":
            raise ValueError("Preview this artist image again to get a current confirmation.")
        try:
            plan = _plan(events[0])
            _require_licence(plan.image, settings, plan.personal_use_confirmed)
            if self._backup_root(settings) != plan.backup_root:
                raise CompanionFileError("The recovery folder changed after this preview.")
            source = plan.owner if isinstance(plan, ArtistFolderPlan) else plan.source
            if source is None:
                raise CompanionFileError("The artist image preview has no scanned track identity.")
            owner, artist_id, root = self._source(source.path, settings)
            if owner != source or artist_id != plan.image.artist_id:
                raise CompanionFileError("The scanned artist changed after this preview.")
            discovery = self._discovery(settings, plan.image.provider == "wikimedia")
            image = _select(discovery, artist_id, plan.image.selection_id)
            data = with_artist_attribution(discovery.image(image, thumbnail=False).data, image)
            self._require_space(plan)
            max_path = settings_max_path(settings)
            if isinstance(plan, ArtistFolderPlan):
                if root != plan.library_root:
                    raise CompanionFileError("The selected artist folder left its library root.")
                if plan.destination == "navidrome" and not _mapped_navidrome_artist(
                    settings, owner.path
                ):
                    raise CompanionFileError("The artist folder is no longer mapped to Navidrome.")
                event = self._folder.execute(plan, confirmation_id, data=data, max_path=max_path)
            else:
                client, library_key, rating_key = self._plex_target(source.path)
                if (library_key, rating_key) != (plan.library_key, plan.rating_key):
                    raise CompanionFileError(
                        "The exact Plex artist mapping changed after this preview."
                    )
                if capture_source_identity(source.path) != source:
                    raise CompanionFileError("The scanned track changed after this preview.")
                event = self._plex.execute(client, plan, confirmation_id, data, max_path=max_path)
        except _REFUSALS as exc:
            raise ValueError(str(exc)) from exc
        return _receipt(plan, event)

    def undo(self, operation_id: str) -> dict[str, Any]:
        events = self._store.transaction(operation_id)
        if not events or events[-1].phase not in {"COMMITTED", "UNDO_ABORTED"}:
            raise ValueError("Select a committed artist image receipt to Undo.")
        settings = self._service._settings()
        try:
            plan = _plan(events[-1])
            self._require_space(plan, undo=True)
            max_path = settings_max_path(settings)
            if isinstance(plan, ArtistFolderPlan):
                event = self._folder.undo(operation_id, max_path=max_path)
            else:
                live_settings, client, _ = self._service._configured_plex()
                if live_settings.plex_library_key != plan.library_key:
                    raise CompanionFileError(
                        "The configured Plex music library differs from this receipt."
                    )
                event = self._plex.undo(client, operation_id, max_path=max_path)
        except _REFUSALS as exc:
            raise ValueError(str(exc)) from exc
        if event.phase != "UNDONE":
            raise ValueError(
                "Artist image Undo could not be verified. Review the receipt in Activity."
            )
        return _receipt(plan, event)

    def _source(self, path: Path, settings: UserSettings) -> tuple[SourceIdentity, str, Path]:
        with self._factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            roots = RootRepository(session).list_roots()
        if record is None or record.status in {"error", "pending", "unavailable"}:
            raise ValueError("Select an available scanned track for the artist images.")
        root = containing_mutation_root(record.path, roots, settings)
        if root is None:
            raise ValueError("Select a track inside an available library folder.")
        _assert_no_reparse_components(record.path)
        before = capture_source_identity(record.path)
        if (before.size_bytes, before.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("The selected track changed. Rescan it before finding artist images.")
        identities = read_musicbrainz_identifiers(record.path)
        artist_ids = () if identities is None else identities.album_artist_ids
        if len(artist_ids) != 1 or artist_ids[0] == MUSICBRAINZ_VARIOUS_ARTISTS_ID:
            raise ValueError("The scanned track needs one exact MusicBrainz album artist ID.")
        if capture_source_identity(record.path) != before:
            raise ValueError("The selected track changed while its artist ID was read.")
        return before, artist_ids[0], root

    def _backup_root(self, settings: UserSettings) -> Path:
        with self._factory() as session:
            roots = RootRepository(session).list_roots()
        backup = settings_backup_root(settings)
        if backup is None or any(
            backup.is_relative_to(root) or root.is_relative_to(backup)
            for root in available_mutation_roots(roots, settings)
        ):
            raise ValueError("Choose a recovery folder outside your library in Settings.")
        _assert_no_reparse_components(backup)
        return backup

    def _discovery(self, settings: UserSettings, include_wikimedia: bool) -> ArtistImageDiscovery:
        return build_artist_image_discovery(
            self._factory, settings, include_wikimedia=include_wikimedia
        )

    def _plex_target(self, source: Path) -> tuple[PlexClient, str, str]:
        settings, client, mapper = self._service._configured_plex()
        section = settings.plex_library_key
        if section is None:
            raise ValueError("Choose the mapped Plex music library first.")
        plex_path = mapper.to_plex(source)
        tracks = client.list_tracks_for_paths(
            section, path_titles={plex_path: None}, allow_catalog_fallback=False
        )
        matching = [
            track.artist_rating_key
            for track in tracks
            if track.match_strategy == "exact_path" and track.artist_rating_key
        ]
        if len(matching) != 1 or matching[0] is None:
            raise ValueError("Plex needs one exact path match for the selected track.")
        return client, section, matching[0]

    def _require_space(self, plan: _WritePlan, *, undo: bool = False, reserve: bool = True) -> None:
        if isinstance(plan, ArtistFolderPlan):
            original = 0 if plan.existing is None else plan.existing.identity.size_bytes
            bytes_needed = plan.size_bytes + (0 if undo else original)
            count = 1 if undo or plan.existing is None else 2
        else:
            bytes_needed = (
                MAX_PLEX_UNDO_BACKUP if undo else plan.size_bytes + plan.existing.size_bytes
            )
            count = 1 if undo else 2
        capacity = self._service._recovery_capacity(
            platform_paths.managed_path(plan.backup_root)
            if isinstance(plan, ArtistFolderPlan)
            else plan.backup_root,
            planned_file_count=count,
            planned_bytes=bytes_needed,
            reserve=reserve,
        )
        self._service._require_recovery_capacity(capacity)


MAX_PLEX_UNDO_BACKUP = 10_000_000


def _mapped_navidrome_artist(settings: UserSettings, source: Path) -> bool:
    connection = settings.media_server_navidrome
    target = Path(album_folder(source)).parent / "artist.jpg"
    return connection.enabled and map_navidrome_path(str(target), connection.mappings) is not None


def _select(discovery: ArtistImageDiscovery, artist_id: str, selection_id: str) -> ArtistImage:
    if not re.fullmatch(r"[0-9a-f]{64}", selection_id):
        raise ValueError("Choose an image from the artist gallery.")
    return discovery.discover(artist_id).select(selection_id)


def _preview_image(data: bytes) -> str:
    with Image.open(BytesIO(data)) as decoded, BytesIO() as output:
        preview = ImageOps.exif_transpose(decoded)
        preview.thumbnail((440, 440))
        preview.convert("RGBA").save(output, format="PNG")
        return base64.b64encode(output.getvalue()).decode("ascii")


def _current_folder_preview(plan: ArtistFolderPlan) -> str | None:
    if plan.existing is None:
        return None
    current, data = read_sidecar_file(plan.target, maximum_bytes=MAX_ARTIST_IMAGE_BYTES)
    if current != plan.existing:
        raise CompanionFileError("The current artist image changed while preparing the preview.")
    try:
        artist_image_mime(data)
    except CompanionFileError:
        # An older file may be safe to keep for Undo even when its picture cannot be rendered.
        return None
    return _preview_image(data)


def _require_licence(
    image: ArtistImage, settings: UserSettings, personal_use_confirmed: bool
) -> None:
    if image.license_restricted:
        raise ValueError(
            f"The licence supplied by {image.provider_name} restricts saving this image."
        )
    if image.has_stated_license:
        return
    if not settings.artwork_allow_artist_images_without_licence:
        raise ValueError(f"{image.provider_name} has no stated reuse licence for this image.")
    if not personal_use_confirmed:
        raise ValueError(
            f"Confirm personal use of this {image.provider_name} image in your own library."
        )


def _standing_permission(image: ArtistImage, settings: UserSettings, confirmed: bool) -> bool:
    """No per-image check for an image without a stated licence.

    With ``artwork_allow_artist_images_without_licence`` on, the setting itself is the standing
    personal-use permission, recorded in the plan as ``personal_use_confirmed`` (the 0119 event
    shape requires it for such images). An explicit ``True`` from an older client is kept.
    """

    if confirmed or image.license_restricted or image.has_stated_license:
        return confirmed
    return settings.artwork_allow_artist_images_without_licence


def _image_document(
    image: ArtistImage,
    settings: UserSettings,
    original_dimensions: tuple[int, int] | None = None,
) -> dict[str, Any]:
    document = {
        **image.document(),
        "provider_name": image.provider_name,
        "license_label": image.license_label,
        "save_allowed": (
            not image.license_restricted
            and (image.has_stated_license or settings.artwork_allow_artist_images_without_licence)
        ),
        # Kept for clients of 0.8.54; no image needs a separate confirmation since 0.8.55.
        "requires_personal_use_confirmation": False,
    }
    if original_dimensions is not None:
        document["original_width"], document["original_height"] = original_dimensions
    return document


def _plan(event: PlexNfoEvent) -> _WritePlan:
    if event.target_key.startswith("folder:"):
        return ArtistFolderPlan.deserialize(event.plan_document)
    if event.target_key.startswith("plex:"):
        return ArtistPlexPlan.deserialize(event.plan_document)
    raise ValueError("The artist image receipt names an unsupported destination.")


def _summary(plan: _WritePlan) -> dict[str, Any]:
    doc = plan.document()
    target = (
        str(plan.target)
        if isinstance(plan, ArtistFolderPlan)
        else f"{plan.title} • Plex artist {plan.rating_key} • Library {plan.library_key}"
    )
    return {
        "target": target,
        "destination": plan.destination if isinstance(plan, ArtistFolderPlan) else doc["kind"],
        "action": "create" if plan.existing is None else "replace",
        "existing": doc["existing"],
        "source": {
            **plan.image.document(),
            "provider_name": plan.image.provider_name,
            "license_label": plan.image.license_label,
        },
        "personal_use_confirmed": plan.personal_use_confirmed,
        "size_bytes": plan.size_bytes,
        "sha256": plan.sha256,
    }


def _receipt(plan: _WritePlan, event: PlexNfoEvent) -> dict[str, Any]:
    return {
        "status": event.phase.lower(),
        "operation_id": event.operation_id,
        **_summary(plan),
        "undo": (
            {"operation": "artwork.artist_images.undo", "operation_id": event.operation_id}
            if event.phase in {"COMMITTED", "UNDO_ABORTED"}
            else None
        ),
    }
