"""Exact tag-edit previews and atomic actions shared by the editor and CSV import."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application import move_warnings
from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.field_policies import junk_check, policies_of, refusal_message
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.library_boundaries import containing_mutation_root
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    MetadataMutationExecutor,
    capture_source_identity,
    checked_source_status,
)
from beatneat.application.mutation_plan import (
    MutationAuthorization,
    MutationManifest,
    bind_wav_riff_info,
    build_mutation_manifest,
    deserialize_mutation_manifest,
    serialize_mutation_manifest,
)
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.application.write_readiness import (
    apply_write_refusal,
    manifest_path_refusal,
)
from beatneat.audio.id3_writer import ID3WriteError, ManagedID3Values
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.tag_editor import read_custom_tags, read_editable_tags, validate_tag_patch
from beatneat.audio.user_frames import read_user_frames
from beatneat.automation.move_after_tags import unread_move_preview
from beatneat.config import UserSettings
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import (
    InventoryRecord,
    InventoryRepository,
    ProviderCacheRepository,
    RootRecord,
    RootRepository,
)
from beatneat.db.review_execution_repository import ReviewExecutionSnapshotRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.field_policies import Evidence, decide
from beatneat.domain.identification import TAG_EDITOR_WRITE_PROVIDER
from beatneat.domain.tag_editor import (
    MAX_ACTIONS,
    TagAction,
    TagChange,
    TagField,
    TagPatch,
    TagValue,
    custom_tag_name,
    plan_tag_changes,
)
from beatneat.domain.tag_names import (
    DEFAULT_FILE_PATTERN,
    MAX_NAME_PATTERN,
    NameMatch,
    TagNameNoMatch,
    TagNamePattern,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

TAG_INSPECT: Final = "library.tags.inspect"
TAG_PREVIEW: Final = "library.tags.preview"
TAG_NAMES_PREVIEW: Final = "library.tags.names.preview"
TAG_APPLY: Final = "library.tags.apply"
MAX_TAG_BATCH: Final = 256
_PREVIEWS: Final = "tag-editor-previews"
_EXPIRES: Final = timedelta(minutes=20)
_STALE: Final = "Open a new tag preview before applying changes."
_EMPTY_VALUES = ManagedID3Values(None, None, None, None, None, None, None, None, None, None)

type PreviewSource = Literal["editor", "import", "names"]


class TagEditRefusal(ValueError):
    """A track's edit is refused; ``fields`` names the tags the reason is about (when known)."""

    def __init__(self, message: str, *, fields: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.fields = tuple(fields)


def refusal_row(row: dict[str, object], error: BaseException) -> dict[str, object]:
    """A refused track's row: its reason and, when the reason is about tags, their names."""

    fields = getattr(error, "fields", ())
    return {**row, "reason": str(error), **({"fields": list(fields)} if fields else {})}


class TagTrackReference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    path: str = Field(min_length=1, max_length=32767, strict=True)


class TagInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tracks: tuple[TagTrackReference, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)


class TagEditTrack(TagTrackReference):
    actions: tuple[TagAction, ...] = Field(min_length=1, max_length=MAX_ACTIONS)


class TagBatchRequest(BaseModel):
    navidrome_write_now: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", frozen=True)

    tracks: tuple[TagEditTrack, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)


class TagNamePatterns(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    file_pattern: str = Field(
        default=DEFAULT_FILE_PATTERN, min_length=1, max_length=MAX_NAME_PATTERN
    )
    folder_pattern: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_PATTERN)

    def compile(self) -> TagNamePattern:
        return TagNamePattern.compile(self.file_pattern, self.folder_pattern)


class TagNamesPreviewRequest(TagNamePatterns):
    navidrome_write_now: bool = Field(default=False, strict=True)
    tracks: tuple[TagTrackReference, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)
    match_only: bool = Field(default=False, strict=True)


class TagApplyRequest(BaseModel):
    navidrome_write_now: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmation_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class _SavedTrack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    manifest: str
    names_root: str | None = None


class _SavedPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    origin: PreviewSource
    nonce: str = Field(pattern=r"^[a-f0-9]{32}$")
    selection_count: int = Field(strict=True, ge=1, le=MAX_TAG_BATCH)
    tracks: tuple[_SavedTrack, ...] = Field(min_length=1, max_length=MAX_TAG_BATCH)
    names_overwrite: bool | None = Field(default=None, strict=True)
    accepted_unread_moves: tuple[str, ...] | None = None

    def confirmation_id(self) -> str:
        return hashlib.sha256(self.model_dump_json(exclude_none=True).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _Write:
    inventory_id: int
    manifest: MutationManifest
    names_root: Path | None = None

    @property
    def authorization(self) -> MutationAuthorization:
        return MutationAuthorization(
            self.manifest.manifest_id,
            True,
            False,
            f"{TAG_EDITOR_WRITE_PROVIDER}:{self.manifest.decision_id}",
        )


class TagEditorOperations:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory

    def inspect_tracks(self, tracks: Sequence[TagTrackReference]) -> dict[str, Any]:
        """Read dedicated workflow tags for exact selected Library paths."""
        ids = [track.inventory_id for track in tracks]
        if not 1 <= len(ids) <= MAX_TAG_BATCH or len(ids) != len(set(ids)):
            raise ValueError("Choose between 1 and 256 distinct Library tracks.")
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids(ids)
            roots = RootRepository(session).list_roots()
        settings = self.service._settings()
        items: list[dict[str, object]] = []
        refusals: list[dict[str, object]] = []
        for track in tracks:
            row = {"inventory_id": track.inventory_id, "path": track.path}
            try:
                record = _require_record(records.get(track.inventory_id), track.path)
                if containing_mutation_root(record.path, roots, settings) is None:
                    raise ValueError("The track is outside the available Library folders.")
                source = checked_source_status(record.path)
                if (source.st_size, source.st_mtime_ns) != (
                    record.size_bytes,
                    record.modified_time_ns,
                ):
                    raise ValueError("The track changed since scanning.")
                musicbrainz = read_musicbrainz_identifiers(record.path)
                loudness = read_loudness_tags(record.path, include_r128=True)
                user_data = read_user_frames(record.path)
                custom_fields = read_custom_tags(record.path)
                current = checked_source_status(record.path)
                if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != (
                    source.st_dev,
                    source.st_ino,
                    source.st_size,
                    source.st_mtime_ns,
                ):
                    raise ValueError("The track changed while reading its tags.")
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
                refusals.append({**row, "reason": str(exc)})
                continue
            items.append(
                {
                    **row,
                    "musicbrainz": {} if musicbrainz is None else musicbrainz.document(),
                    "loudness": {name: list(values) for name, values in loudness.items()},
                    "artwork_count": record.artwork_count,
                    "custom_fields": {name: list(values) for name, values in custom_fields.items()},
                    "ratings_and_plays": []
                    if user_data is None
                    else [
                        {"rating": frame.rating, "play_count": frame.play_count}
                        for frame in user_data.frames
                    ],
                }
            )
        return {"items": items, "refusals": refusals}

    def preview_tracks(
        self,
        tracks: Sequence[TagEditTrack],
        *,
        source: PreviewSource,
        navidrome_write_now: bool = False,
    ) -> dict[str, Any]:
        return self._preview(tracks, source=source, navidrome_write_now=navidrome_write_now)

    def preview_names(self, request: TagNamesPreviewRequest) -> dict[str, Any]:
        return self._preview(
            request.tracks,
            source="names",
            pattern=request.compile(),
            match_only=request.match_only,
            navidrome_write_now=request.navidrome_write_now,
        )

    def _preview(
        self,
        tracks: Sequence[TagTrackReference],
        *,
        source: PreviewSource,
        pattern: TagNamePattern | None = None,
        navidrome_write_now: bool = False,
        match_only: bool = False,
    ) -> dict[str, Any]:
        settings = self._settings(source, len(tracks))
        ids = [track.inventory_id for track in tracks]
        if len(set(ids)) != len(ids):
            raise ValueError("Choose each track only once before previewing edits.")
        with self.sessions() as session:
            records = InventoryRepository(session).get_by_ids(ids)
            roots = RootRepository(session).list_roots()
        writes: list[_Write] = []
        items: list[dict[str, object]] = []
        refused: list[dict[str, object]] = []
        unchanged: list[dict[str, object]] = []
        unmatched: list[dict[str, object]] = []
        for track in tracks:
            row: dict[str, object] = {"inventory_id": track.inventory_id, "path": track.path}
            try:
                record = _require_record(records.get(track.inventory_id), track.path)
                if match_only and pattern is not None:
                    items.append(
                        {
                            **row,
                            **pattern.match(record.path, _name_root(record.path, roots)).document(),
                        }
                    )
                    continue
                actions = track.actions if isinstance(track, TagEditTrack) else ()
                write, changes, matched = self._prepare(
                    record, pattern if pattern is not None else actions, roots, settings
                )
                if matched is not None:
                    row.update(matched.document())
            except TagNameNoMatch as exc:
                unmatched.append(refusal_row(row, exc))
                continue
            except (OSError, ValueError, ID3WriteError, MetadataMutationError) as exc:
                refused.append(refusal_row(row, exc))
                continue
            if write is None:
                unchanged.append(row)
                continue
            writes.append(write)
            items.append(
                {
                    **row,
                    "backup_path": str(write.manifest.backup_path),
                    "changes": [change.document() for change in changes],
                }
            )

        preview = {
            "selection_count": len(tracks),
            "write_count": len(writes),
            "items": items,
            "refusals": refused,
            "unchanged": unchanged,
            **({"unmatched": unmatched} if pattern is not None else {}),
        }
        if match_only:
            return {"status": "matched", **preview}
        if refused and (source == "editor" or not writes):
            return {"status": "refused", **preview}
        if not writes:
            return {"status": "no_changes", **preview}
        capacity = self._capacity(writes, settings, reserve=False)  # 0.8.64: a preview
        paths = [write.manifest.source.path for write in writes]
        unread = self.service.unread_navidrome_tag_changes([w.manifest for w in writes])
        if not isinstance(navidrome_write_now, bool) or (navidrome_write_now and not unread):
            raise ValueError("Preview again without Write now.")
        preview.update(unread_move_preview(unread, len(paths), navidrome_write_now))
        preview.update(
            move_warnings.preview_tags(
                move_warnings.emby(settings), move_warnings.edited_songs(items)
            )
        )
        saved = _SavedPreview(
            accepted_unread_moves=tuple(sorted(map(str, unread))) if navidrome_write_now else None,
            origin=source,
            nonce=uuid4().hex,
            selection_count=len(tracks),
            tracks=tuple(
                _SavedTrack(
                    inventory_id=write.inventory_id,
                    manifest=serialize_mutation_manifest(write.manifest),
                    names_root=str(write.names_root) if write.names_root is not None else None,
                )
                for write in writes
            ),
            names_overwrite=settings.tag_names_allow_overwrite if pattern is not None else None,
        )
        now = datetime.now(UTC)
        expires = now + _EXPIRES
        token = saved.confirmation_id()
        with self.sessions.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider=_PREVIEWS,
                key=token,
                payload=saved.model_dump(mode="json", exclude_none=True),
                retrieved_at=now,
                expires_at=expires,
            )
        return {
            "status": "ready",
            **preview,
            "confirmation_id": token,
            "expires_at": expires.isoformat(),
            "recovery_capacity": capacity,
        }

    def execute(
        self,
        confirmation_id: str,
        *,
        source: PreviewSource | None = None,
        navidrome_write_now: bool = False,
    ) -> dict[str, Any]:
        if re.fullmatch(r"[a-f0-9]{64}", confirmation_id) is None:
            raise ValueError(_STALE)
        with self.sessions() as session:
            evidence = ProviderCacheRepository(session).get(provider=_PREVIEWS, key=confirmation_id)
            if evidence is None or evidence.expires_at is None:
                raise ValueError(_STALE)
            try:
                saved = _SavedPreview.model_validate(evidence.payload)
                if (
                    saved.confirmation_id() != confirmation_id
                    or (saved.accepted_unread_moves is not None) is not navidrome_write_now
                    or (source is not None and saved.origin != source)
                    or len(saved.tracks) > saved.selection_count
                    or (saved.origin == "names") != (saved.names_overwrite is not None)
                    or any(
                        (saved.origin == "names") != (track.names_root is not None)
                        for track in saved.tracks
                    )
                ):
                    raise ValueError(_STALE)
                writes = tuple(
                    _Write(
                        track.inventory_id,
                        deserialize_mutation_manifest(track.manifest),
                        Path(track.names_root) if track.names_root is not None else None,
                    )
                    for track in saved.tracks
                )
            except (ValidationError, ValueError) as exc:
                raise ValueError(_STALE) from exc
            if _already_confirmed(session, writes):
                raise ValueError("This preview was already confirmed. " + _STALE)
            records = InventoryRepository(session).get_by_ids(
                [write.inventory_id for write in writes]
            )
            roots = RootRepository(session).list_roots()
        if saved.origin != "import":
            return self._apply_saved(saved, writes, records, roots, evidence.expires_at)
        # 0.8.58: a spreadsheet import ends here; its summary says what imported and what did
        # not, and Activity records it, whether the write finished or not.
        from beatneat.automation.tag_import import finish_import

        try:
            result = self._apply_saved(saved, writes, records, roots, evidence.expires_at)
        except Exception as exc:
            finish_import(self.sessions, confirmation_id, written=False, reason=str(exc))
            raise
        summary = finish_import(self.sessions, confirmation_id, written=True)
        if summary is not None:
            result["import_summary"] = summary
            result["activity_operation_id"] = summary.get("activity_operation_id")
        return result

    def _apply_saved(
        self,
        saved: _SavedPreview,
        writes: tuple[_Write, ...],
        records: Mapping[int, InventoryRecord],
        roots: Sequence[RootRecord],
        expires_at: datetime,
    ) -> dict[str, Any]:
        settings = self._settings(saved.origin, saved.selection_count)
        _require_name_overwrite(saved.names_overwrite, settings)
        for write in writes:
            manifest = write.manifest
            record = _require_record(records.get(write.inventory_id), str(manifest.source.path))
            _require_context(manifest, record, roots, settings, names_root=write.names_root)
            checked_source_status(record.path)
            patch = manifest.managed_values.tag_patch
            if patch is None:
                raise ValueError(_STALE)
            current = _read_patch_tags(record.path, patch)
            _require_current_source(manifest, record)
            _require_write_ready(manifest, current, patch, settings)
        paths = self.service.unread_navidrome_tag_changes([w.manifest for w in writes])
        accepted = saved.accepted_unread_moves
        if accepted is not None and tuple(sorted(map(str, paths))) != accepted:
            raise ValueError(_STALE)
        self.service.require_moves_read_by_navidrome(paths, write_now=accepted is not None)
        self._capacity(writes, settings)
        if len(writes) == 1:
            write = writes[0]
            self._bind(writes, settings, expires_at)
            receipt = MetadataMutationExecutor(
                event_store=FileTransactionEventStore(self.sessions)
            ).apply(manifest=write.manifest, authorization=write.authorization)
            FileProjectionService(session_factory=self.sessions).project(receipt.operation_id)
            return _result(receipt.operation_id, [receipt.backup_path], "review.undo")
        plan = BulkMutationPlan.build(
            [
                BulkMutationMember(write.manifest, write.authorization.review_candidate_id)
                for write in writes
            ]
        )
        self._bind(writes, settings, expires_at)
        bulk_receipt = BulkMetadataMutationExecutor(
            event_store=BulkFileTransactionEventStore(self.sessions),
            file_event_store=FileTransactionEventStore(self.sessions),
            project=FileProjectionService(session_factory=self.sessions).project,
        ).apply(
            plan=plan,
            authorization=BulkMutationAuthorization(
                plan_id=plan.plan_id,
                apply_authorized=True,
                manifest_ids=tuple(write.manifest.manifest_id for write in writes),
                source_removal_manifest_ids=(),
            ),
        )
        return _result(
            bulk_receipt.operation_id,
            [row.backup_path for row in bulk_receipt.member_receipts],
            "review.bulk_undo",
        )

    def _prepare(
        self,
        record: InventoryRecord,
        edit: Sequence[TagAction] | TagNamePattern,
        roots: Sequence[RootRecord],
        settings: UserSettings,
    ) -> tuple[_Write | None, tuple[TagChange, ...], NameMatch | None]:
        root = _root(record, roots, settings)
        matched = (
            edit.match(record.path, _name_root(record.path, roots))
            if isinstance(edit, TagNamePattern)
            else None
        )
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder in Settings before editing tags.")
        identity = capture_source_identity(record.path)
        if (identity.size_bytes, identity.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("The track changed since scanning. Rescan it before editing tags.")
        actions: Sequence[TagAction]
        if matched is not None:
            # Names fill standard fields only (domain.tag_names), never a custom one.
            current = read_editable_tags(record.path)
            actions = matched.actions(current, overwrite=settings.tag_names_allow_overwrite)
            if not actions:
                return None, (), matched
        else:
            actions = cast(Sequence[TagAction], edit)
        custom = tuple(action.field for action in actions if custom_tag_name(action.field))
        _require_custom_allowed(settings, custom)
        if matched is None:
            current = read_editable_tags(record.path, custom_fields=custom)
        for action in actions:
            if custom_tag_name(action.field) is None and action.field not in current:
                name = action.field.replace("_", " ").capitalize()
                raise TagEditRefusal(
                    f"{name} is unavailable for this file format.", fields=(action.field,)
                )
        changes = plan_tag_changes(current, actions)
        if not changes:
            return None, (), matched
        patch = _patch_for_changes(changes, current)
        manifest = build_mutation_manifest(
            decision_id=str(uuid4()),
            source=identity,
            managed_values=bind_wav_riff_info(
                replace(
                    _EMPTY_VALUES,
                    title=_journal_label(record.title, "Untitled track"),
                    artist=_journal_label(record.artist, "Unknown artist"),
                    tag_patch=patch,
                ),
                record.path,
                settings,
            ),
            library_root=root,
            target_relative_path=PureWindowsPath(*record.path.relative_to(root).parts),
            backup_root=backup,
        )
        _require_write_ready(manifest, current, patch, settings)
        _require_current_source(manifest, record)
        return (
            _Write(record.id, manifest, matched.root if matched is not None else None),
            changes,
            matched,
        )

    def _settings(self, source: PreviewSource, count: int) -> UserSettings:
        if not self.service.derived_writes_allowed():
            raise ValueError("Tag editing needs the Library writer to save its preview or apply.")
        settings = self.service._settings()
        if source != "import" and not settings.tag_editor_enabled:
            raise ValueError("The tag editor is off. Enable Tag editor in Settings.")
        limit = settings.tag_editor_batch_size if source != "import" else MAX_TAG_BATCH
        if count < 1:
            raise ValueError("Choose at least one track to edit.")
        if limit is not None and count > limit:
            raise ValueError(f"Narrow the selection to between 1 and {limit:,} tracks.")
        return settings

    def _capacity(
        self, writes: Sequence[_Write], settings: UserSettings, *, reserve: bool = True
    ) -> dict[str, Any]:
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder in Settings before editing tags.")
        capacity = self.service._recovery_capacity(
            backup,
            planned_file_count=len(writes),
            planned_bytes=sum(write.manifest.source.size_bytes for write in writes),
            reserve=reserve,
        )
        self.service._require_recovery_capacity(capacity)
        return asdict(capacity)

    def _bind(
        self,
        writes: Sequence[_Write],
        settings: UserSettings,
        expires_at: datetime,
    ) -> None:
        with self.sessions.begin() as session:
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            if expires_at.astimezone(UTC) <= datetime.now(UTC):
                raise ValueError(_STALE)
            if UserSettingsRepository(session).load() != settings:
                raise ValueError("Settings changed after the tag preview. " + _STALE)
            if _already_confirmed(session, writes):
                raise ValueError("This preview was already confirmed. " + _STALE)
            records = InventoryRepository(session).get_by_ids(
                [write.inventory_id for write in writes]
            )
            roots = RootRepository(session).list_roots()
            batch = str(uuid4()) if len(writes) > 1 else writes[0].manifest.decision_id
            for write in writes:
                manifest = write.manifest
                record = _require_record(records.get(write.inventory_id), str(manifest.source.path))
                _require_context(manifest, record, roots, settings, names_root=write.names_root)
                session.add(
                    ReviewDecisionModel(
                        id=manifest.decision_id,
                        batch_id=batch,
                        inventory_record_id=record.id,
                        candidate_id=write.authorization.review_candidate_id,
                        path=str(manifest.source.path),
                        decision="approved",
                        provider=TAG_EDITOR_WRITE_PROVIDER,
                        provider_recording_id=manifest.manifest_id,
                        proposed_title=manifest.managed_values.title,
                        proposed_artist=manifest.managed_values.artist,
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


def _already_confirmed(session: Session, writes: Sequence[_Write]) -> bool:
    return (
        session.scalar(
            select(ReviewDecisionModel.id)
            .where(ReviewDecisionModel.id.in_([write.manifest.decision_id for write in writes]))
            .limit(1)
        )
        is not None
    )


def _journal_label(label: str | None, fallback: str) -> str:
    return (label or "").strip()[:4096].strip() or fallback


def _result(operation_id: str, backups: Sequence[Path], undo_operation: str) -> dict[str, Any]:
    return {
        "status": "written",
        "written": len(backups),
        "operation_id": operation_id,
        "backup_paths": [str(path) for path in backups],
        "undo_operation": undo_operation,
    }


def _patch_for_changes(changes: Sequence[TagChange], current: dict[str, TagValue]) -> TagPatch:
    values = {change.field: change.after for change in changes}
    positions: tuple[tuple[TagField, TagField], ...] = (
        ("track_number", "track_total"),
        ("disc_number", "disc_total"),
    )
    for number, total in positions:
        if number in values or total in values:
            values.setdefault(number, current[number])
            values.setdefault(total, current[total])
    return TagPatch.from_mapping(values)


def _require_record(record: InventoryRecord | None, path: str) -> InventoryRecord:
    if record is None or record.status in {"unavailable", "error"} or str(record.path) != path:
        raise ValueError("Choose an available scanned track with its exact Library ID and path.")
    return record


def _root(record: InventoryRecord, roots: Sequence[RootRecord], settings: UserSettings) -> Path:
    root = containing_mutation_root(record.path, roots, settings)
    if root is None:
        raise ValueError("The track is outside the available Library folders.")
    return root


def _name_root(path: Path, roots: Sequence[RootRecord]) -> Path:
    """Folder patterns use the nearest saved Library scan root."""

    available = (root.path.absolute() for root in roots if root.available)
    containing = (root for root in available if path.is_relative_to(root))
    root = max(containing, key=lambda folder: len(folder.parts), default=None)
    if root is None:
        raise TagNameNoMatch("The track is outside the available Library folders.")
    return root


def _require_name_overwrite(expected: bool | None, settings: UserSettings) -> None:
    if expected is None:
        return
    if not settings.tag_editor_enabled:
        raise ValueError("The tag editor is off. Enable it and open a new tag preview.")
    if settings.tag_names_allow_overwrite != expected:
        raise ValueError("The overwrite setting changed after the tag preview. " + _STALE)


def _require_context(
    manifest: MutationManifest,
    record: InventoryRecord,
    roots: Sequence[RootRecord],
    settings: UserSettings,
    *,
    names_root: Path | None = None,
) -> None:
    if names_root is not None:
        try:
            current_names_root = _name_root(record.path, roots)
        except TagNameNoMatch:
            current_names_root = None
        if current_names_root != names_root:
            raise ValueError("The file's Library root changed. " + _STALE)
    if (
        containing_mutation_root(record.path, roots, settings) != manifest.library_root
        or settings_backup_root(settings) != manifest.backup_path.parent.parent
        or (record.size_bytes, record.modified_time_ns)
        != (
            manifest.source.size_bytes,
            manifest.source.modified_time_ns,
        )
    ):
        raise ValueError("The file or its Library or recovery location changed. " + _STALE)


def _require_current_source(manifest: MutationManifest, record: InventoryRecord) -> None:
    if capture_source_identity(record.path) != manifest.source:
        raise ValueError("The file changed while preparing or confirming its edit. " + _STALE)


def _read_patch_tags(path: Path, patch: TagPatch) -> dict[str, TagValue]:
    custom = tuple(field for field, _values in patch.fields if custom_tag_name(field))
    return read_editable_tags(path, custom_fields=custom)


def _require_custom_allowed(settings: UserSettings, fields: Sequence[str]) -> None:
    allowed = {name.casefold() for name in settings.tag_editor_custom_fields}
    for field in fields:
        name = custom_tag_name(field)
        if name is not None and name.casefold() not in allowed:
            raise TagEditRefusal(
                f"The custom field {name} is not listed in Custom fields BeatNeat can write.",
                fields=(field,),
            )


def _require_write_ready(
    manifest: MutationManifest,
    current: dict[str, TagValue],
    patch: TagPatch,
    settings: UserSettings,
) -> None:
    validate_tag_patch(patch)
    _require_custom_allowed(settings, tuple(field for field, _values in patch.fields))
    before = {
        field: "; ".join(values) or None
        for field, values in current.items()
        if custom_tag_name(field) is None
    }
    after: dict[str, str | None] = {
        field: _policy_text(current.get(field, ()), values)
        for field, values in patch.fields
        if custom_tag_name(field) is None
    }
    decision = decide(
        policies_of(settings),
        before,
        after,
        Evidence(recording_score=1.0, release_score=1.0),
        differs=lambda old, new: old != new,
        is_junk_genre=junk_check(settings),
        companions=False,
    )
    if decision.kept or decision.hold:
        raise TagEditRefusal(
            refusal_message(decision), fields=tuple(item.name for item in decision.kept)
        )
    special = {"bpm": settings.field_policy_bpm, "initial_key": settings.field_policy_initial_key}
    for field, values in patch.fields:
        if field in special and values != current.get(field, ()):
            policy = special[field]
            if policy == "never_change" or (
                policy == "fill_if_empty" and (before[field] or "").strip()
            ):
                raise TagEditRefusal(
                    f"{field.replace('_', ' ').capitalize()} is kept by your field policy.",
                    fields=(field,),
                )
    refusal = manifest_path_refusal(manifest, max_path=settings_max_path(settings))
    if refusal is None:
        refusal = apply_write_refusal(
            manifest.source.path,
            manifest.managed_values,
            content_mismatch_files=settings.content_mismatch_files,
        )
    if refusal:
        raise ValueError(refusal.message)


def _policy_text(before: TagValue, after: TagValue) -> str | None:
    old = "; ".join(before)
    new = "; ".join(after)
    return json.dumps(after) if before != after and old == new else (new or None)
