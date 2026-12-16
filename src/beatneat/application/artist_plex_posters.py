"""Update one exact Plex artist poster with a verified recovery image and receipt."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from beatneat.application.artist_image_discovery import MAX_ARTIST_IMAGE_BYTES
from beatneat.application.artist_image_transactions import (
    _plan_json,
    artist_image_mime,
    artist_image_store,
)
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.mutation_plan import (
    SourceIdentity,
    _identity_from_document,
    _path_identity_document,
    _require_bool,
    _require_int,
    _require_text,
)
from beatneat.application.path_readiness import PlannedPath, write_path_violations
from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.application.plex_nfo_planning import NfoFileSnapshot, read_sidecar_file
from beatneat.application.plex_nfo_transactions import _write_new
from beatneat.db.engine import SessionFactory
from beatneat.db.plex_nfo_repository import PlexNfoEvent
from beatneat.providers.artist_images import ArtistImage

_DIGEST = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,64}")
_LOCAL_POSTER = re.compile(r"(?:metadata|upload)://posters/[A-Za-z0-9._/-]{1,1024}")
_ERRORS = (OSError, MetadataMutationError, PlexIntegrationError, CompanionFileError, ValueError)
_PREVIEW = "Preview this Plex artist poster again to confirm its current image."


@dataclass(frozen=True, slots=True)
class PosterEvidence:
    thumb: str
    selection_sha256: str
    restore_reference: str | None
    mime_type: str
    size_bytes: int
    sha256: str
    pixel_sha256: str

    def __post_init__(self) -> None:
        if (
            re.fullmatch(r"/library/metadata/[A-Za-z0-9_-]+/thumb(?:/[0-9]+)?", self.thumb) is None
            or not 1 <= self.size_bytes <= MAX_ARTIST_IMAGE_BYTES
            or self.mime_type not in {"image/jpeg", "image/png", "image/webp"}
            or not all(
                _DIGEST.fullmatch(value)
                for value in (self.selection_sha256, self.sha256, self.pixel_sha256)
            )
            or (self.restore_reference is not None and not _local_reference(self.restore_reference))
        ):
            raise ValueError("Invalid Plex artist poster evidence.")

    def document(self) -> dict[str, object]:
        return {
            "thumb": self.thumb,
            "selection_sha256": self.selection_sha256,
            "restore_reference": self.restore_reference,
            "mime_type": self.mime_type,
            "pixel_sha256": self.pixel_sha256,
            "identity": {"size_bytes": self.size_bytes, "sha256_hex": self.sha256},
        }

    @classmethod
    def from_document(cls, document: object) -> PosterEvidence:
        if not isinstance(document, dict) or not isinstance(document.get("identity"), dict):
            raise ValueError("Stored Plex poster evidence is invalid.")
        identity = document["identity"]
        reference = document.get("restore_reference")
        evidence = cls(
            _require_text(document["thumb"]),
            _require_text(document["selection_sha256"]),
            None if reference is None else _require_text(reference),
            _require_text(document["mime_type"]),
            _require_int(identity["size_bytes"]),
            _require_text(identity["sha256_hex"]),
            _require_text(document["pixel_sha256"]),
        )
        if evidence.document() != document:
            raise ValueError("Stored Plex poster evidence changed.")
        return evidence


@dataclass(frozen=True, slots=True)
class ArtistPlexPlan:
    machine_id: str
    library_key: str
    rating_key: str
    title: str
    backup_root: Path
    image: ArtistImage
    mime_type: str
    size_bytes: int
    sha256: str
    pixel_sha256: str
    existing: PosterEvidence
    source: SourceIdentity | None = None
    personal_use_confirmed: bool = False

    def __post_init__(self) -> None:
        if (
            self.machine_id == "unknown"
            or not all(
                _IDENTIFIER.fullmatch(value)
                for value in (self.machine_id, self.rating_key, self.library_key)
            )
            or not self.backup_root.is_absolute()
            or ".." in self.backup_root.parts
            or not 1 <= len(self.title) <= 500
            or not 1 <= self.size_bytes <= MAX_ARTIST_IMAGE_BYTES
            or self.mime_type not in {"image/jpeg", "image/png", "image/webp"}
            or not _DIGEST.fullmatch(self.sha256)
            or not _DIGEST.fullmatch(self.pixel_sha256)
            or not self.existing.thumb.startswith(f"/library/metadata/{self.rating_key}/thumb")
        ):
            raise ValueError("The Plex artist poster plan does not match its exact artist.")

    @property
    def target_key(self) -> str:
        return f"plex:{self.machine_id}:{self.library_key}:{self.rating_key}"

    def backup_path(self, operation_id: str, label: str) -> Path:
        return self.backup_root / "artist-images" / operation_id / f"{label}.img"

    def document(self) -> dict[str, object]:
        return {
            "version": 1,
            "kind": "plex",
            "target": self.target_key,
            "target_key": self.target_key,
            "owner": {
                "machine_id": self.machine_id,
                "library_key": self.library_key,
                "rating_key": self.rating_key,
                "title": self.title,
                "source": None if self.source is None else _path_identity_document(self.source),
            },
            "backup_root": str(self.backup_root),
            "image": self.image.document(),
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "pixel_sha256": self.pixel_sha256,
            "existing": self.existing.document(),
            "personal_use_confirmed": self.personal_use_confirmed,
        }

    def serialize(self) -> str:
        return _plan_json(self.document())

    @classmethod
    def deserialize(cls, document: str) -> ArtistPlexPlan:
        try:
            if not 2 <= len(document) <= 65_536:
                raise ValueError("The Plex artist poster plan is too large.")
            fields = json.loads(document)
            owner = fields["owner"]
            image = fields["image"]
            image.pop("selection_id")
            plan = cls(
                _require_text(owner["machine_id"]),
                _require_text(owner["library_key"]),
                _require_text(owner["rating_key"]),
                _require_text(owner["title"]),
                Path(_require_text(fields["backup_root"])),
                ArtistImage(**image),
                _require_text(fields["mime_type"]),
                _require_int(fields["size_bytes"]),
                _require_text(fields["sha256"]),
                _require_text(fields["pixel_sha256"]),
                PosterEvidence.from_document(fields["existing"]),
                None
                if owner["source"] is None
                else _identity_from_document(owner["source"], SourceIdentity),
                _require_bool(fields["personal_use_confirmed"]),
            )
            if plan.serialize() != document:
                raise ValueError("The Plex artist poster plan changed.")
            return plan
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
            raise CompanionFileError("Stored Plex poster preview evidence is invalid.") from exc


class ArtistPlexPosterTransactions:
    def __init__(self, factory: SessionFactory) -> None:
        self.store = artist_image_store(factory)

    def plan(
        self,
        client: PlexClient,
        library_key: str,
        rating_key: str,
        backup_root: Path,
        image: ArtistImage,
        data: bytes,
        *,
        source: SourceIdentity | None = None,
        personal_use_confirmed: bool = False,
    ) -> tuple[ArtistPlexPlan, bytes]:
        mime_type = artist_image_mime(data)
        machine = client.status().machine_identifier
        title, prior, prior_data = _read_poster(client, library_key, rating_key, image.artist_id)
        plan = ArtistPlexPlan(
            machine,
            library_key,
            rating_key,
            title,
            backup_root,
            image,
            mime_type,
            len(data),
            _sha(data),
            _pixels(data),
            prior,
            source,
            personal_use_confirmed,
        )
        return plan, prior_data

    def preview(self, plan: ArtistPlexPlan, *, max_path: int | None = None) -> PlexNfoEvent:
        if plan.pixel_sha256 == plan.existing.pixel_sha256:
            raise CompanionFileError("Plex already shows this artist image.")
        _require_paths(plan, "0" * 32, max_path)
        return self.store.preview(plan.target_key, plan.serialize())

    def execute(
        self,
        client: PlexClient,
        plan: ArtistPlexPlan,
        confirmation_id: str,
        data: bytes,
        *,
        max_path: int | None = None,
    ) -> PlexNfoEvent:
        events = self.store.transaction(confirmation_id)
        if (
            len(events) != 1
            or events[0].phase != "PREVIEWED"
            or events[0].plan_document != plan.serialize()
            or (len(data), _sha(data)) != (plan.size_bytes, plan.sha256)
        ):
            raise CompanionFileError(_PREVIEW)
        _require_paths(plan, confirmation_id, max_path)
        prior, original = self._current(client, plan)
        if prior != plan.existing:
            raise CompanionFileError(_PREVIEW)
        event = self.store.advance(events[0], "INTENT_RECORDED")
        stage_path = plan.backup_path(event.operation_id, "selected")
        original_path = plan.backup_path(event.operation_id, "original")
        try:
            _assert_no_reparse_components(stage_path.parent)
            stage_path.parent.mkdir(parents=True, exist_ok=False)
            original_copy = _write_new(original_path, original)
            stage = _write_new(stage_path, data)
            event = self.store.advance(
                event, "PREPARED", {"stage": stage.document(), "original": original_copy.document()}
            )
        except _ERRORS:
            self.store.advance(event, "ABORTED")
            raise
        try:
            if self._current(client, plan)[0] != plan.existing:
                return self.store.advance(event, "ABORTED")
            _read_backup(original_path, plan.existing.size_bytes, plan.existing.sha256)
            _read_backup(stage_path, plan.size_bytes, plan.sha256)
            client.set_item_artwork(plan.rating_key, data, plan.mime_type)
        except _ERRORS:
            pass
        return self._settle_write(client, plan, event)

    def undo(
        self, client: PlexClient, operation_id: str, *, max_path: int | None = None
    ) -> PlexNfoEvent:
        events = self.store.transaction(operation_id)
        if not events or not events[-1].target_key.startswith("plex:"):
            raise CompanionFileError("Select a committed Plex artist poster receipt to undo.")
        latest = events[-1]
        plan = ArtistPlexPlan.deserialize(latest.plan_document)
        if latest.phase not in {"COMMITTED", "UNDO_ABORTED"}:
            raise CompanionFileError("Select a committed Plex artist poster receipt to undo.")
        published = next(
            PosterEvidence.from_document(event.details["poster"])
            for event in events
            if event.phase == "COMMITTED"
        )
        current, current_data = self._current(client, plan)
        if current != published:
            raise CompanionFileError("The Plex artist poster changed after the reviewed write.")
        undo_index = latest.event_index + 1
        _require_paths(plan, operation_id, max_path, undo_index=undo_index)
        restore, original = _read_backup(
            plan.backup_path(operation_id, "original"),
            plan.existing.size_bytes,
            plan.existing.sha256,
        )
        safety, _selected = _read_backup(
            plan.backup_path(operation_id, "selected"), plan.size_bytes, plan.sha256
        )
        event = self.store.advance(latest, "UNDO_INTENT")
        try:
            observed = _write_new(
                plan.backup_path(operation_id, f"undo-{undo_index}"), current_data
            )
            event = self.store.advance(
                event,
                "UNDO_PREPARED",
                {
                    "safety": safety.document(),
                    "restore": restore.document(),
                    "observed": observed.document(),
                },
            )
            if self._current(client, plan)[0] != published:
                return self.store.advance(event, "UNDO_ABORTED")
            selectable = plan.existing.restore_reference
            if selectable and any(
                poster.rating_key == selectable
                for poster in client.list_item_posters(plan.rating_key)
            ):
                client.select_item_poster(plan.rating_key, selectable)
            else:
                client.set_item_artwork(plan.rating_key, original, plan.existing.mime_type)
        except _ERRORS:
            if event.phase == "UNDO_INTENT":
                return self.store.advance(event, "UNDO_ABORTED")
        return self._settle_undo(client, plan, event, published)

    def _settle_write(
        self, client: PlexClient, plan: ArtistPlexPlan, event: PlexNfoEvent
    ) -> PlexNfoEvent:
        try:
            current, _data = self._current(client, plan)
            if current == plan.existing:
                return self.store.advance(event, "ABORTED")
            _read_backup(
                plan.backup_path(event.operation_id, "original"),
                plan.existing.size_bytes,
                plan.existing.sha256,
            )
            _read_backup(
                plan.backup_path(event.operation_id, "selected"), plan.size_bytes, plan.sha256
            )
            if (
                current.pixel_sha256 == plan.pixel_sha256
                and current.selection_sha256 != plan.existing.selection_sha256
            ):
                return self.store.advance(event, "COMMITTED", {"poster": current.document()})
        except _ERRORS:
            pass
        return self.store.advance(event, "RECOVERY_REQUIRED")

    def _settle_undo(
        self,
        client: PlexClient,
        plan: ArtistPlexPlan,
        event: PlexNfoEvent,
        published: PosterEvidence,
    ) -> PlexNfoEvent:
        try:
            current, _data = self._current(client, plan)
            if current == published:
                return self.store.advance(event, "UNDO_ABORTED")
            if (current.size_bytes, current.sha256) == (
                plan.existing.size_bytes,
                plan.existing.sha256,
            ):
                return self.store.advance(event, "UNDONE", {"poster": current.document()})
        except _ERRORS:
            pass
        return self.store.advance(event, "RECOVERY_REQUIRED")

    @staticmethod
    def _current(client: PlexClient, plan: ArtistPlexPlan) -> tuple[PosterEvidence, bytes]:
        if client.status().machine_identifier != plan.machine_id:
            raise CompanionFileError("The configured Plex server differs from this receipt.")
        title, current, data = _read_poster(
            client, plan.library_key, plan.rating_key, plan.image.artist_id
        )
        if title != plan.title:
            raise CompanionFileError("The Plex artist title changed after the preview.")
        return current, data


def _read_poster(
    client: PlexClient, library_key: str, rating_key: str, artist_id: str
) -> tuple[str, PosterEvidence, bytes]:
    item = client.artist_poster_item(library_key, rating_key)
    if item.musicbrainz_ids != (artist_id,):
        raise CompanionFileError("Plex must have this exact MusicBrainz artist ID.")
    if not item.title:
        raise CompanionFileError("Plex returned an artist without a title.")
    reference = _selected_reference(client, rating_key)
    data = client.artwork_bytes(item.thumb, maximum_bytes=MAX_ARTIST_IMAGE_BYTES)
    mime = artist_image_mime(data)
    if (
        client.artist_poster_item(library_key, rating_key) != item
        or _selected_reference(client, rating_key) != reference
    ):
        raise CompanionFileError("The Plex artist poster changed while its bytes were read.")
    return (
        item.title,
        PosterEvidence(
            item.thumb,
            _sha(reference.encode()),
            reference if _local_reference(reference) else None,
            mime,
            len(data),
            _sha(data),
            _pixels(data),
        ),
        data,
    )


def _selected_reference(client: PlexClient, rating_key: str) -> str:
    selected = [
        poster.rating_key for poster in client.list_item_posters(rating_key) if poster.selected
    ]
    if len(selected) != 1:
        raise CompanionFileError("Plex must have one selected artist poster to back up for Undo.")
    return selected[0]


def _local_reference(reference: str) -> bool:
    return _LOCAL_POSTER.fullmatch(reference) is not None and ".." not in reference.split("/")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pixels(data: bytes) -> str:
    with Image.open(BytesIO(data)) as image:
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        digest = hashlib.sha256(str(rgba.size).encode())
        digest.update(rgba.tobytes())
        return digest.hexdigest()


def _read_backup(path: Path, size: int, digest: str) -> tuple[NfoFileSnapshot, bytes]:
    try:
        proof, data = read_sidecar_file(path, maximum_bytes=size)
    except (OSError, MetadataMutationError, CompanionFileError) as exc:
        raise CompanionFileError(
            "The Plex artist poster recovery copy could not be verified."
        ) from exc
    if (proof.identity.size_bytes, proof.identity.sha256_hex) != (size, digest):
        raise CompanionFileError("The Plex artist poster recovery copy could not be verified.")
    return proof, data


def _require_paths(
    plan: ArtistPlexPlan, operation_id: str, max_path: int | None, *, undo_index: int = 5
) -> None:
    paths = (
        PlannedPath("original image", plan.backup_path(operation_id, "original")),
        PlannedPath("selected image", plan.backup_path(operation_id, "selected")),
        PlannedPath("Undo safety copy", plan.backup_path(operation_id, f"undo-{undo_index}")),
    )
    if violations := write_path_violations(paths, max_path=max_path):
        raise CompanionFileError(f"The {violations[0].role} exceeds the supported path length.")
