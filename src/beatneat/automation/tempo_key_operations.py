"""Authorize one exact, tag-only write for measured musical features."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.file_projection import FileProjectionService
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.measurement_revision import MeasurementRevision
from beatneat.application.metadata_mutation import (
    MetadataMutationExecutor,
    capture_source_identity,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    SourceIdentity,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    keep_artist_list_version,
    serialize_mutation_manifest,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.provider_runtime import TransactionalProviderCache
from beatneat.application.review_tag_history import finish_tag_writes
from beatneat.application.source_revision import read_source, source_revision
from beatneat.application.tempo_key_comparison import proposed_musical_tags
from beatneat.application.write_readiness import (
    damaged_source_refusal,
    manifest_path_refusal,
    record_integrity,
    write_refusal,
)
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.musical_tags import musical_tag_write_format, read_musical_tags
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.config import UserSettings
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import (
    InventoryRecord,
    InventoryRepository,
    ProviderCacheRecord,
    ProviderCacheRepository,
    RootRepository,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import MUSICAL_TAGS_PROVIDER, transaction_label
from beatneat.domain.musical_tag_values import MusicalTagValues

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_PREVIEWS: Final = "musical-tag-preview"
_PREVIEW_LIFETIME = timedelta(minutes=20)
_STALE: Final = "Preview BPM and key again to get an exact confirmation for this file."
_SHA256 = re.compile(r"[a-f0-9]{64}")
_MEASUREMENT_CHANGED: Final = "The audio file changed since measurement. Measure it again."


def _require_unconfirmed(session: Session, decision_id: str, label: str, stale: str) -> None:
    if session.scalar(select(ReviewDecisionModel.id).where(ReviewDecisionModel.id == decision_id)):
        raise ValueError(f"This {label} preview was already confirmed. " + stale)


def _confirmation(payload: Mapping[str, object], expiry: datetime) -> str:
    document = json.dumps([payload, expiry.isoformat()], separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(document.encode()).hexdigest()


def _policies(settings: UserSettings) -> list[str]:
    return [settings.field_policy_bpm, settings.field_policy_initial_key]


def _current_tags(path: Path) -> dict[str, list[str]]:
    try:
        return {field: list(values) for field, values in read_musical_tags(path).items()}
    except ID3WriteError as error:
        raise ValueError(str(error)) from error


def _check_inventory_identity(record: InventoryRecord, source: SourceIdentity, label: str) -> None:
    if (source.size_bytes, source.modified_time_ns) != (record.size_bytes, record.modified_time_ns):
        raise ValueError(f"The file changed since scanning. Rescan it before writing {label}.")


class TempoKeyOperations:
    """Keep local estimation separate from confirmed metadata execution."""

    _preview_provider: str = _PREVIEWS
    _label: str = "BPM and key"
    _stale: str = _STALE

    _policies = staticmethod(_policies)
    _current_tags = staticmethod(_current_tags)

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.cache = TransactionalProviderCache(service.session_factory)

    def _context(self, path: Path, settings: UserSettings) -> tuple[InventoryRecord, Path, Path]:
        with self.service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(path.expanduser().absolute())
            roots = RootRepository(session).list_roots()
        if record is None or record.status == "unavailable":
            raise ValueError("Select an available track that has been scanned into the library.")
        root = containing_mutation_root(record.path, roots, settings)
        if root is None:
            raise ValueError("The track is outside the available library folders.")
        if musical_tag_write_format(record.path) is None:
            raise ValueError(
                f"The {self._label} writer supports MP3, FLAC, Ogg Vorbis, Opus and M4A/MP4."
            )
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError(f"Choose a recovery folder in Settings before writing {self._label}.")
        return record, root, backup

    def _measure(
        self, record: InventoryRecord, source: SourceIdentity, settings: UserSettings
    ) -> dict[str, Any]:
        return self.service.measure_tempo_key(
            record.path, compare_tags=True, settings=settings, expected_source=source
        )

    def _preview_source(
        self,
        path: Path,
        settings: UserSettings,
        expected_sha256: str | None,
        *,
        measured: MeasurementRevision | None = None,
    ) -> tuple[InventoryRecord, Path, Path, SourceIdentity]:
        if expected_sha256 is not None and _SHA256.fullmatch(expected_sha256) is None:
            raise ValueError("Use the full SHA-256 from the measured track.")
        record, root, backup = self._context(path, settings)
        if measured is None:
            source = capture_source_identity(record.path)
        else:
            exact = read_source(record.path)
            if exact.revision != measured.revision:
                raise ValueError(_MEASUREMENT_CHANGED)
            source = SourceIdentity(
                exact.path, exact.size_bytes, exact.modified_time_ns, exact.sha256
            )
        if expected_sha256 is not None and source.sha256_hex != expected_sha256:
            raise ValueError(_MEASUREMENT_CHANGED)
        _check_inventory_identity(record, source, self._label)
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
        return record, root, backup, source

    def preview(self, path: Path, *, expected_sha256: str | None = None) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError(f"The Library writer must be ready to preview {self._label} changes.")
        settings = self.service._settings()
        self._policies(settings)
        record, root, backup, source = self._preview_source(path, settings, expected_sha256)
        measured = self._measure(record, source, settings)
        comparison = measured["tag_comparison"]
        response = {
            **measured,
            "current": comparison["current"],
            "proposed": comparison["proposed"],
        }
        now = datetime.now(UTC)
        if not comparison["proposed"]:
            self.cache.upsert(
                provider=self._preview_provider,
                key=str(record.id),
                payload={"inventory_id": record.id},
                retrieved_at=now,
                expires_at=now,
            )
            return response | {"status": "no_changes", "measurement_status": measured["status"]}
        manifest, payload = self._preview_payload(
            record, root, backup, source, comparison, settings
        )
        capacity = self.service._recovery_capacity(
            backup, planned_file_count=1, planned_bytes=source.size_bytes, reserve=False
        )
        self.service._require_recovery_capacity(capacity)
        expiry = now + _PREVIEW_LIFETIME
        self.cache.upsert(
            provider=self._preview_provider,
            key=str(record.id),
            payload=payload,
            retrieved_at=now,
            expires_at=expiry,
        )
        return response | {
            "status": "ready",
            "confirmation_id": _confirmation(payload, expiry),
            "expires_at": expiry.isoformat(),
            "backup_path": str(manifest.backup_path),
            "recovery_capacity": asdict(capacity),
        }

    def _preview_payload(
        self,
        record: InventoryRecord,
        root: Path,
        backup: Path,
        source: SourceIdentity,
        comparison: Mapping[str, Any],
        settings: UserSettings,
    ) -> tuple[MutationManifest, dict[str, Any]]:
        manifest = build_mutation_manifest(
            decision_id=str(uuid4()),
            source=source,
            managed_values=ManagedID3Values(
                title=transaction_label(record.title, source.path.name),
                artist=transaction_label(record.artist, "Uncredited"),
                album_artist=None,
                album=None,
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                date=None,
                genre=None,
                musical_tags=MusicalTagValues.from_document(comparison["proposed"]),
                keep_artist_list_version=keep_artist_list_version(source.path, settings),
            ),
            library_root=root,
            target_relative_path=PureWindowsPath(*source.path.relative_to(root).parts),
            backup_root=backup,
        )
        self._check_paths(manifest, settings)
        return manifest, {
            "manifest": serialize_mutation_manifest(manifest),
            "inventory_id": record.id,
            "policies": self._policies(settings),
            "backup_strategy": settings.backup_strategy,
            "current": comparison["current"],
        }

    def preview_measured_track(
        self, path: Path, measurement: Mapping[str, Any], settings: UserSettings
    ) -> tuple[MutationManifest, dict[str, Any]]:
        """Prepare exactly the stored suggestion when its source and current policy agree."""

        comparison = measurement.get("tag_comparison") or {}
        identity = comparison.get("source_identity") or {}
        digest = identity.get("sha256_hex")
        revision = (
            MeasurementRevision.from_document(comparison["measurement_revision"])
            if "measurement_revision" in comparison
            else None
        )
        if not comparison.get("proposed") or (revision is None and not isinstance(digest, str)):
            raise ValueError("The selected track has no measured tag change.")
        record, root, backup, source = self._preview_source(
            path, settings, digest, measured=revision
        )
        current = _current_tags(record.path)
        if revision is not None and source_revision(record.path) != revision.revision:
            raise ValueError(_MEASUREMENT_CHANGED)
        measure = TempoKeyMeasurement(
            measurement["status"],
            measurement["bpm"],
            measurement["initial_key"],
            measurement["analysed_seconds"],
        )
        proposed = proposed_musical_tags(
            {field: tuple(values) for field, values in current.items()},
            measure,
            bpm_policy=settings.field_policy_bpm,
            key_policy=settings.field_policy_initial_key,
        )
        if current != comparison.get("current") or proposed != comparison["proposed"]:
            raise ValueError("The tags or settings changed after measurement. Measure it again.")
        return self._preview_payload(record, root, backup, source, comparison, settings)

    def _owns_values(self, values: MusicalTagValues) -> bool:
        return values.mood is None

    def execute(self, path: Path, confirmation_id: str) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError(f"The Library writer must be ready to apply {self._label} changes.")
        if _SHA256.fullmatch(confirmation_id) is None:
            raise ValueError(self._stale)
        settings = self.service._settings()
        record, root, backup = self._context(path, settings)
        preview = self.cache.get(provider=self._preview_provider, key=str(record.id))
        if (
            preview is None
            or preview.expires_at is None
            or _confirmation(preview.payload, preview.expires_at) != confirmation_id
        ):
            raise ValueError(self._stale)
        return self._apply_payload(record, root, backup, preview.payload, settings, preview)

    def _execute_claimed_track(self, path: Path, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute one immutable plan held by the caller's claimed batch run."""

        if not self.service.derived_writes_allowed():
            raise ValueError(f"The Library writer must be ready to apply {self._label} changes.")
        settings = self.service._settings()
        record, root, backup = self._context(path, settings)
        return self._apply_payload(record, root, backup, payload, settings, None)

    def _apply_payload(
        self,
        record: InventoryRecord,
        root: Path,
        backup: Path,
        payload: Mapping[str, Any],
        settings: UserSettings,
        preview: ProviderCacheRecord | None,
    ) -> dict[str, Any]:
        if (
            payload.get("inventory_id") != record.id
            or payload.get("policies") != self._policies(settings)
            or payload.get("backup_strategy", "full_file") != settings.backup_strategy
            or not isinstance(raw := payload.get("manifest"), str)
        ):
            raise ValueError(self._stale)
        manifest = deserialize_mutation_manifest(raw)
        if (
            manifest.source.path != record.path
            or manifest.target_path != record.path
            or manifest.library_root != root
            or manifest.backup_path.parent.parent != backup
            or (values := manifest.managed_values.musical_tags) is None
            or manifest.managed_values.keep_artist_list_version
            != keep_artist_list_version(record.path, settings)
            or not self._owns_values(values)
        ):
            raise ValueError(self._stale)
        # Check consumption before comparing the bytes. An interrupted, already approved plan
        # cannot be retried even if its Apply never changed a file.
        with self.service.session_factory() as session:
            _require_unconfirmed(session, manifest.decision_id, self._label, self._stale)
        source = capture_source_identity(record.path)
        if source != manifest.source:
            raise ValueError(
                f"The audio file changed since the {self._label} preview. " + self._stale
            )
        _check_inventory_identity(record, source, self._label)
        if self._current_tags(record.path) != payload.get("current"):
            raise ValueError(self._stale)
        self._check_paths(manifest, settings)
        self.service._require_recovery_capacity(
            self.service._recovery_capacity(
                backup, planned_file_count=1, planned_bytes=source.size_bytes
            )
        )
        authorization = self._approve(record, manifest, payload, settings, preview)
        receipt = MetadataMutationExecutor(
            event_store=FileTransactionEventStore(self.service.session_factory)
        ).apply(manifest=manifest, authorization=authorization)
        FileProjectionService(session_factory=self.service.session_factory).project(
            receipt.operation_id
        )
        finish_tag_writes(
            self.service.session_factory,
            [receipt],
            history=settings.backup_strategy == "database_history",
        )
        return {
            "status": "written",
            "path": str(receipt.target_path),
            "operation_id": receipt.operation_id,
            "backup_path": str(receipt.backup_path),
            "written": values.document(),
        }

    @staticmethod
    def _check_paths(manifest: MutationManifest, settings: UserSettings) -> None:
        refusal = manifest_path_refusal(manifest, max_path=settings_max_path(settings))
        if refusal is not None:
            raise ValueError(refusal.message)

    def _approve(
        self,
        record: InventoryRecord,
        manifest: MutationManifest,
        payload: Mapping[str, Any],
        expected_settings: UserSettings,
        preview: ProviderCacheRecord | None,
    ) -> MutationAuthorization:
        candidate_id = f"{MUSICAL_TAGS_PROVIDER}:{manifest.decision_id}"
        authorization = MutationAuthorization(manifest.manifest_id, True, False, candidate_id)
        with self.service.session_factory.begin() as session:
            # Serializes a competing Preview or confirmation across service processes, too.
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if preview is not None:
                latest = ProviderCacheRepository(session).get(
                    provider=self._preview_provider, key=str(record.id)
                )
                if latest != preview:
                    raise ValueError(self._stale)
            current = InventoryRepository(session).get_by_path(record.path)
            if current is None or current.id != record.id:
                raise ValueError(self._stale)
            settings = UserSettingsRepository(session).load()
            if (
                self._policies(settings) != payload.get("policies")
                or manifest.managed_values.keep_artist_list_version
                != keep_artist_list_version(record.path, settings)
                or settings.backup_directory != expected_settings.backup_directory
                or settings.backup_strategy != expected_settings.backup_strategy
                or settings_max_path(settings) != settings_max_path(expected_settings)
            ):
                raise ValueError(self._stale)
            if current.status == "unavailable":
                raise ValueError(self._stale)
            refusal = damaged_source_refusal(*record_integrity(current), path=current.path)
            if refusal is not None:
                raise ValueError(refusal.message)
            _check_inventory_identity(current, manifest.source, self._label)
            _require_unconfirmed(session, manifest.decision_id, self._label, self._stale)
            values = manifest.managed_values
            session.add(
                ReviewDecisionModel(
                    id=manifest.decision_id,
                    batch_id=manifest.decision_id,
                    inventory_record_id=record.id,
                    candidate_id=candidate_id,
                    path=str(record.path),
                    decision="approved",
                    provider=MUSICAL_TAGS_PROVIDER,
                    provider_recording_id=manifest.manifest_id,
                    proposed_title=values.title,
                    proposed_artist=values.artist,
                    proposed_album=values.album,
                    keep_current_filename=True,
                    confidence_score=1.0,
                    decided_at=datetime.now(UTC),
                    origin="manual",
                )
            )
            session.flush()
            ReviewExecutionSnapshotRepository(session).bind(manifest, authorization)
        return authorization
