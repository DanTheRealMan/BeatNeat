"""Preview one track's lyrics and apply the confirmed tag-only manifest."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from sqlalchemy import select

from beatneat.application.companion_creation import (
    CompanionCreationPlan,
    CompanionCreationService,
    check_unoccupied,
    lyrics_creation_plan,
)
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    keep_artist_list_version,
    serialize_mutation_manifest,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.provider_runtime import (
    TransactionalProviderCache,
    create_lrclib_gateway,
)
from beatneat.application.review_tag_history import finish_tag_writes
from beatneat.application.write_readiness import (
    damaged_source_refusal,
    manifest_path_refusal,
    record_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.media import inspect_media
from beatneat.audio.tag_preservation import capture, require_empty_lyrics
from beatneat.config import UserSettings
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository, RootRepository
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import LYRICS_WRITE_PROVIDER
from beatneat.domain.lyrics import LYRICS_TAG_SUFFIXES
from beatneat.providers.http import ProviderHttpError

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.providers.lrclib import LrclibGateway

_PREVIEWS: Final = "lrclib-tag-preview"
_PREVIEW_LIFETIME = timedelta(minutes=20)
_STALE: Final = "Preview lyrics again to get an exact confirmation for this file."


@dataclass(frozen=True, slots=True)
class LyricsPreparation:
    manifest: MutationManifest
    inventory_id: int
    record_id: int
    duration_seconds: float
    provider_duration_seconds: float | None
    synced_lyrics: str | None

    def sidecar_plan(self, settings: UserSettings) -> CompanionCreationPlan | None:
        return _sidecar_plan(self.manifest, settings, self.synced_lyrics)

    def payload(self) -> dict[str, Any]:
        return {
            "manifest": serialize_mutation_manifest(self.manifest),
            "inventory_id": self.inventory_id,
            "record_id": self.record_id,
            "duration_seconds": self.duration_seconds,
            "provider_duration_seconds": self.provider_duration_seconds,
            "synced_lyrics": self.synced_lyrics,
        }

    def document(self, plan: CompanionCreationPlan | None) -> dict[str, Any]:
        values = self.manifest.managed_values
        return {
            "path": str(self.manifest.source.path),
            "backup_path": str(self.manifest.backup_path),
            "source_url": f"https://lrclib.net/tracks/{self.record_id}",
            "record_id": self.record_id,
            "title": values.title,
            "artist": values.artist,
            "album": values.album,
            "duration_seconds": self.duration_seconds,
            "provider_duration_seconds": self.provider_duration_seconds,
            "lyrics": values.lyrics,
            "sidecar": (
                None
                if plan is None
                else {
                    "path": str(plan.target),
                    "sha256": plan.sha256,
                    "size_bytes": plan.size_bytes,
                    "synced_lyrics": self.synced_lyrics,
                }
            ),
        }


@dataclass(frozen=True, slots=True)
class LyricsWrite:
    manifest: MutationManifest
    inventory_id: int
    record_id: int
    sidecar: CompanionCreationPlan | None
    synced_lyrics: str | None

    @property
    def authorization(self) -> MutationAuthorization:
        return MutationAuthorization(
            self.manifest.manifest_id,
            True,
            False,
            f"{LYRICS_WRITE_PROVIDER}:{self.manifest.decision_id}",
        )


def _confirmation(
    manifest_id: str,
    record_id: int,
    inventory_id: int,
    expires: datetime,
    *,
    sidecar: CompanionCreationPlan | None,
    write_lrc: bool,
    strategy: str,
) -> str:
    identity = f"{manifest_id}:{record_id}:{inventory_id}:{expires.isoformat()}"
    if strategy == "database_history":
        identity += ":history"
    if write_lrc:
        identity += f":{sidecar.plan_id if sidecar else 'no-synced-lyrics'}"
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


def _sidecar_plan(
    manifest: MutationManifest, settings: UserSettings, synced: str | None
) -> CompanionCreationPlan | None:
    if not settings.lyrics_write_lrc or synced is None:
        return None
    try:
        plan = lyrics_creation_plan(
            owner=manifest.source.path,
            library_root=manifest.library_root,
            backup_root=manifest.backup_path.parent.parent,
            authority=manifest.manifest_id,
            text=synced,
        )
        check_unoccupied(plan)
    except CompanionFileError as exc:
        raise ValueError(str(exc)) from exc
    return plan


class LyricsOperations:
    """Keep the provider lookup separate from durable approval and media execution."""

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.cache = TransactionalProviderCache(service.session_factory)

    def _settings(self) -> UserSettings:
        settings = self.service._settings()
        if settings.lyrics_lookup == "off":
            raise ValueError("Lyrics lookup is off. Enable Lyrics lookup in Settings.")
        return settings

    def _context(self, path: Path, settings: UserSettings) -> tuple[InventoryRecord, Path, Path]:
        with self.service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
            roots = RootRepository(session).list_roots()
        if record is None or record.status == "unavailable":
            raise ValueError("Select an available track that has been scanned into the library.")
        root = containing_mutation_root(record.path, roots, settings)
        if root is None:
            raise ValueError("The track is outside the available library folders.")
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder in Settings before adding lyrics.")
        if record.path.suffix.casefold() not in LYRICS_TAG_SUFFIXES:
            raise ValueError("Lyrics lookup supports MP3, MP2, FLAC, Ogg Vorbis and M4A/MP4 audio.")
        return record, root, backup

    def preview(self, path: Path) -> dict[str, Any]:
        settings = self.lookup_settings()
        gateway = self.gateway(settings)
        try:
            prepared = self.prepare(path, settings, gateway)
        except ProviderHttpError as error:
            raise ValueError(
                "LRCLIB could not complete the lyrics lookup. Try again later."
            ) from error
        if prepared is None:
            return {"status": "no_match", "path": str(path.expanduser().absolute())}
        manifest = prepared.manifest
        plan = prepared.sidecar_plan(settings)
        capacity = self.service._recovery_capacity(
            manifest.backup_path.parent.parent,
            planned_file_count=1 if plan is None else 2,
            planned_bytes=manifest.source.size_bytes + (0 if plan is None else plan.size_bytes),
            reserve=False,
        )
        self.service._require_recovery_capacity(capacity)
        now = datetime.now(UTC)
        expires = now + _PREVIEW_LIFETIME
        confirmation_id = _confirmation(
            manifest.manifest_id,
            prepared.record_id,
            prepared.inventory_id,
            expires,
            sidecar=plan,
            write_lrc=settings.lyrics_write_lrc,
            strategy=settings.backup_strategy,
        )
        self.cache.upsert(
            provider=_PREVIEWS,
            key=confirmation_id,
            payload=prepared.payload() | {"write_lrc": settings.lyrics_write_lrc},
            retrieved_at=now,
            expires_at=expires,
        )
        return {
            "status": "ready",
            "confirmation_id": confirmation_id,
            "expires_at": expires.isoformat(),
            "recovery_capacity": asdict(capacity),
            **prepared.document(plan),
        }

    def lookup_settings(self) -> UserSettings:
        settings = self._settings()
        if not settings.online_lookup_enabled:
            raise ValueError("Enable online provider lookups in Settings to look up lyrics.")
        return settings

    def gateway(self, settings: UserSettings) -> LrclibGateway:
        return create_lrclib_gateway(self.service.session_factory, settings)

    def prepare(
        self,
        path: Path,
        settings: UserSettings,
        gateway: LrclibGateway,
        *,
        should_stop: Callable[[], bool] | None = None,
        expected_inventory: tuple[int, int, int] | None = None,
    ) -> LyricsPreparation | None:
        record, root, backup = self._context(path.expanduser().absolute(), settings)
        if expected_inventory is not None and expected_inventory != (
            record.id,
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("The track changed before the lyrics lookup.")
        source = capture_source_identity(record.path)
        if (source.size_bytes, source.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError(
                "The track changed since scanning. Rescan it before looking up lyrics."
            )
        try:
            require_empty_lyrics(capture(source.path))
        except ID3WriteError as error:
            raise ValueError(str(error)) from error
        # 0.8.63: an outdated saved verdict is judged again in memory (record_integrity).
        integrity_state, integrity_findings = record_integrity(record)
        refusal = write_refusal(
            source.path,
            integrity_state=integrity_state,
            integrity_findings=integrity_findings,
            content_mismatch_files=settings.content_mismatch_files,
        )
        if refusal is not None:
            raise ValueError(refusal.message)
        inspection = inspect_media(source.path)
        tags = inspection.metadata
        artist = "; ".join(tags.artists)
        duration = inspection.technical.duration_seconds
        if (
            inspection.status == "error"
            or not tags.title
            or not artist
            or not tags.album
            or duration is None
        ):
            raise ValueError("The file needs a readable artist, title, album and duration.")
        match = gateway.lyrics_for_tags(
            title=tags.title,
            artist=artist,
            album=tags.album,
            duration_seconds=duration,
            is_cancelled=should_stop,
        )
        if match is None:
            return None
        if capture_source_identity(source.path) != source:
            raise ValueError("The file changed during the lookup. " + _STALE)
        values = ManagedID3Values(
            title=tags.title,
            artist=artist,
            album_artist=None,
            album=tags.album,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            date=None,
            genre=None,
            lyrics=match.lyrics,
            keep_artist_list_version=keep_artist_list_version(source.path, settings),
        )
        manifest = build_mutation_manifest(
            decision_id=str(uuid4()),
            source=source,
            managed_values=values,
            library_root=root,
            target_relative_path=PureWindowsPath(*source.path.relative_to(root).parts),
            backup_root=backup,
        )
        if (
            path_refusal := manifest_path_refusal(manifest, max_path=settings_max_path(settings))
        ) is not None:
            raise ValueError(path_refusal.message)
        return LyricsPreparation(
            manifest,
            record.id,
            match.record_id,
            duration,
            match.duration_seconds,
            match.synced_lyrics if settings.lyrics_write_lrc else None,
        )

    def execute(self, path: Path, confirmation_id: str) -> dict[str, Any]:
        settings = self.write_settings()
        if re.fullmatch(r"[a-f0-9]{64}", confirmation_id) is None:
            raise ValueError(_STALE)
        preview = self.cache.get(provider=_PREVIEWS, key=confirmation_id, now=datetime.now(UTC))
        if preview is None:
            raise ValueError(_STALE)
        if (
            preview.expires_at is None
            or preview.payload.get("write_lrc", False) is not settings.lyrics_write_lrc
        ):
            raise ValueError(_STALE)
        write = self.validate_write(preview.payload, settings, path=path)
        manifest, plan = write.manifest, write.sidecar
        if (
            _confirmation(
                manifest.manifest_id,
                write.record_id,
                write.inventory_id,
                preview.expires_at,
                sidecar=plan,
                write_lrc=settings.lyrics_write_lrc,
                strategy=settings.backup_strategy,
            )
            != confirmation_id
        ):
            raise ValueError(_STALE)
        self.service._require_recovery_capacity(
            self.service._recovery_capacity(
                manifest.backup_path.parent.parent,
                planned_file_count=1 if plan is None else 2,
                planned_bytes=manifest.source.size_bytes + (0 if plan is None else plan.size_bytes),
            )
        )
        self.bind_writes([write], batch_id=manifest.decision_id)
        return self.write_single(write, history=settings.backup_strategy == "database_history")

    def write_settings(self) -> UserSettings:
        return self._settings()

    def validate_write(
        self, payload: dict[str, Any], settings: UserSettings, *, path: Path | None = None
    ) -> LyricsWrite:
        raw = payload.get("manifest")
        provider_id = payload.get("record_id")
        inventory_id = payload.get("inventory_id")
        synced = payload.get("synced_lyrics")
        if (
            not isinstance(raw, str)
            or type(provider_id) is not int
            or not 1 <= provider_id <= 2**63 - 1
            or type(inventory_id) is not int
            or (synced is not None and not isinstance(synced, str))
        ):
            raise ValueError(_STALE)
        manifest = deserialize_mutation_manifest(raw)
        values = manifest.managed_values
        source_path = manifest.source.path if path is None else path.expanduser().absolute()
        record, root, backup = self._context(source_path, settings)
        plan = _sidecar_plan(manifest, settings, synced)
        if (
            manifest.source.path != record.path
            or manifest.target_path != record.path
            or manifest.library_root != root
            or manifest.backup_path.parent.parent != backup
            or inventory_id != record.id
            or not values.title
            or not values.artist
            or values.lyrics is None
            or values.keep_artist_list_version != keep_artist_list_version(record.path, settings)
        ):
            raise ValueError(_STALE)
        if capture_source_identity(record.path) != manifest.source:
            raise ValueError("The file changed since the lyrics preview. " + _STALE)
        refusal = damaged_source_refusal(
            *record_integrity(record), path=record.path
        ) or manifest_path_refusal(manifest, max_path=settings_max_path(settings))
        if refusal is not None:
            raise ValueError(refusal.message)
        return LyricsWrite(manifest, inventory_id, provider_id, plan, synced)

    def bind_writes(self, writes: Sequence[LyricsWrite], *, batch_id: str) -> None:
        with self.service.session_factory.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            decisions = [write.manifest.decision_id for write in writes]
            if (
                session.scalar(
                    select(ReviewDecisionModel.id)
                    .where(ReviewDecisionModel.id.in_(decisions))
                    .limit(1)
                )
                is not None
            ):
                raise ValueError("This lyrics preview was already confirmed. " + _STALE)
            settings = UserSettingsRepository(session).load()
            for write in writes:
                manifest, values = write.manifest, write.manifest.managed_values
                if values.keep_artist_list_version != keep_artist_list_version(
                    manifest.source.path, settings
                ):
                    raise ValueError(_STALE)
                session.add(
                    ReviewDecisionModel(
                        id=manifest.decision_id,
                        batch_id=batch_id,
                        inventory_record_id=write.inventory_id,
                        candidate_id=write.authorization.review_candidate_id,
                        path=str(manifest.source.path),
                        decision="approved",
                        provider=LYRICS_WRITE_PROVIDER,
                        provider_recording_id=str(write.record_id),
                        proposed_title=values.title,
                        proposed_artist=values.artist,
                        proposed_album=values.album,
                        proposed_lyrics=values.lyrics,
                        keep_current_filename=True,
                        confidence_score=1.0,
                        decided_at=datetime.now(UTC),
                        origin="manual",
                    )
                )
            session.flush()
            repository = ReviewExecutionSnapshotRepository(session)
            for write in writes:
                repository.bind(write.manifest, write.authorization)

    def write_single(self, write: LyricsWrite, *, history: bool = False) -> dict[str, Any]:
        manifest, plan, synced = write.manifest, write.sidecar, write.synced_lyrics
        event_store = FileTransactionEventStore(self.service.session_factory)
        operation_id = uuid4().hex
        companion_service = CompanionCreationService(self.service.session_factory)
        companion = None
        if plan is not None and synced is not None:
            try:
                companion = companion_service.publish(
                    plan,
                    data=synced.encode(),
                    owner=manifest.source,
                    parent_operation_id=operation_id,
                )
            except CompanionFileError as exc:
                raise ValueError(str(exc)) from exc
        try:
            receipt = MetadataMutationExecutor(event_store=event_store).apply(
                manifest=manifest, authorization=write.authorization, operation_id=operation_id
            )
            FileProjectionService(session_factory=self.service.session_factory).project(
                receipt.operation_id
            )
        except Exception:
            if companion is not None:
                companion_service.finish(companion)
            raise
        if companion is None:
            finish_tag_writes(self.service.session_factory, [receipt], history=history)
        sidecar = None
        if companion is not None and plan is not None:
            companion_service.finish(companion)
            latest = companion_service.store.load(companion.operation_id)[-1]
            sidecar = {
                "operation_id": companion.operation_id,
                "path": str(plan.target),
                "status": ("created" if latest.event_type == "COMMITTED" else "recovery_required"),
            }
        return {
            "status": "written",
            "path": str(receipt.target_path),
            "operation_id": receipt.operation_id,
            "backup_path": str(receipt.backup_path),
            "sidecar": sidecar,
        }
