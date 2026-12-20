"""One reviewed offline transfer between a song and its selected lyrics file."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from beatneat.application.local_lyrics import LyricComparison, plan_lyric_export
from beatneat.application.lyric_exports import LyricExports, export_intent
from beatneat.application.metadata_mutation import capture_source_identity, checked_source_status
from beatneat.application.path_readiness import settings_backup_root, settings_max_path
from beatneat.audio.local_lyrics import local_lyric_tags
from beatneat.automation.tag_editor import (
    TagEditorOperations,
    TagTrackReference,
    _require_record,
    _root,
)
from beatneat.config import UserSettings
from beatneat.db.lyric_exports import LyricExportStore
from beatneat.db.repositories import InventoryRepository, ProviderCacheRepository, RootRepository
from beatneat.domain.local_lyrics import (
    ConfirmLyricsRequest,
    CopyLyricsRequest,
    KeepLyricsRequest,
    LocalLyricsTrack,
    UndoLyricsRequest,
)

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

_SAVED = "local-lyrics-exports"
_STALE = "The song, file or settings changed. Preview the lyrics again."


class _Export(BaseModel):
    """The cache holds the reviewed identity and choice without duplicating the words."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    request: CopyLyricsRequest
    operation_id: str = Field(pattern="^[a-f0-9]{32}$")
    root: str
    backup: str
    size: int
    modified: int
    digest: str
    output: str
    output_digest: str
    expires_at: str

    def confirmation(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()


class LocalLyricsOperations:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.factory = service.session_factory
        self.epoch = service._writer_epoch()

    def _admit(self, *, undo: bool = False) -> UserSettings:
        if (
            self.epoch is None
            or self.epoch != self.service._writer_epoch()
            or not self.service.derived_writes_allowed()
        ):
            raise ValueError("Copying lyrics needs the Library writer. Check Activity.")
        settings = self.service._settings()
        if not undo and not settings.local_lyrics_enabled:
            raise ValueError("Enable local lyrics in Settings to copy lyrics.")
        return settings

    def _capacity(self, backup: Path, size: int, *, reserve: bool) -> dict[str, Any]:
        result = self.service._recovery_capacity(
            backup, planned_file_count=1, planned_bytes=size, reserve=reserve
        )
        self.service._require_recovery_capacity(result)
        return asdict(result)

    def _export(
        self, request: CopyLyricsRequest, settings: UserSettings, operation_id: str, expires_at: str
    ) -> tuple[_Export, LyricComparison] | dict[str, Any]:
        if request.direction != "export" or request.lyric_file is not None:
            raise ValueError("An export always uses the name of the song.")
        with self.factory() as session:
            records = InventoryRepository(session).get_by_ids([request.inventory_id])
            record = _require_record(records.get(request.inventory_id), request.path)
            root = _root(record, RootRepository(session).list_roots(), settings)
        backup = settings_backup_root(settings)
        if backup is None:
            raise ValueError("Choose a recovery folder before copying lyrics.")
        checked_source_status(record.path)
        source = capture_source_identity(record.path)
        if (source.size_bytes, source.modified_time_ns) != (
            record.size_bytes,
            record.modified_time_ns,
        ):
            raise ValueError("The song changed since scanning. Scan it again.")
        tags = local_lyric_tags(source.path)
        if not tags.choices:
            return {
                "status": "refused",
                "reason": tags.reason or "The song has no lyrics to copy.",
                "write_count": 0,
            }
        if len(tags.choices) > 1 and request.number is None:
            if capture_source_identity(record.path) != source:
                raise ValueError(_STALE)
            return {
                "status": "choose",
                "write_count": 0,
                "versions": [
                    {
                        "number": index,
                        "language": choice.language,
                        "description": choice.description,
                        "sample": choice.words.text[:120],
                    }
                    for index, choice in enumerate(tags.choices, 1)
                ],
            }
        plan = plan_lyric_export(source, request.number)
        selected = plan.tags.select(request.number)
        if not plan.ready:
            return {
                "status": "refused",
                "reason": plan.reason,
                "write_count": 0,
                "lyric_file": str(plan.path),
                "lyrics": selected.words.text,
            }
        export_intent(
            plan,
            library_root=root,
            backup_root=backup,
            operation_id=operation_id,
            max_path=settings_max_path(settings),
        )
        reviewed = _Export(
            request=request,
            operation_id=operation_id,
            root=str(root),
            backup=str(backup),
            size=source.size_bytes,
            modified=source.modified_time_ns,
            digest=source.sha256_hex,
            output=str(plan.path),
            output_digest=hashlib.sha256(plan.words.content).hexdigest(),
            expires_at=expires_at,
        )
        return reviewed, plan

    def preview(self, request: CopyLyricsRequest) -> dict[str, Any]:
        settings = self._admit()
        if request.direction == "import":
            if not request.lyric_file or request.number is not None:
                raise ValueError("Choose the exact lyrics file beside the song.")
            track = TagTrackReference(inventory_id=request.inventory_id, path=request.path)
            preview = TagEditorOperations(self.service).preview_lyric_import(
                track, Path(request.lyric_file)
            )
            return {**preview, "direction": "import", "path": request.path}
        now = datetime.now(UTC)
        expires = now + timedelta(minutes=20)
        answer = self._export(request, settings, uuid4().hex, expires.isoformat())
        if isinstance(answer, dict):
            return {**answer, "direction": "export", "path": request.path}
        reviewed, plan = answer
        amount = len(plan.words.content)
        room = self._capacity(Path(reviewed.backup), amount, reserve=False)
        confirmation = reviewed.confirmation()
        with self.factory.begin() as session:
            ProviderCacheRepository(session).upsert(
                provider=_SAVED,
                key=confirmation,
                payload=reviewed.model_dump(mode="json"),
                retrieved_at=now,
                expires_at=expires,
            )
        choice = plan.tags.select(request.number)
        return {
            "status": "ready",
            "direction": "export",
            "path": request.path,
            "write_count": 1,
            "number": request.number or 1,
            "language": choice.language,
            "description": choice.description,
            "lyric_file": str(plan.path),
            "lyrics": plan.words.text,
            "backup_bytes": amount,
            "recovery_capacity": room,
            "confirmation_id": confirmation,
            "expires_at": expires.isoformat(),
        }

    def execute(self, request: ConfirmLyricsRequest) -> dict[str, Any]:
        settings = self._admit()
        token = request.confirmation_id
        if request.direction == "import":
            return TagEditorOperations(self.service).execute(token, source="local_lyrics")
        with self.factory() as session:
            entry = ProviderCacheRepository(session).get(provider=_SAVED, key=token)
            if not entry or not entry.expires_at:
                raise ValueError(_STALE)
            checked = _Export.model_validate(entry.payload)
        if checked.confirmation() != token or datetime.fromisoformat(
            checked.expires_at
        ) <= datetime.now(UTC):
            raise ValueError(_STALE)
        answer = self._export(checked.request, settings, checked.operation_id, checked.expires_at)
        if isinstance(answer, dict) or answer[0] != checked:
            raise ValueError(_STALE)
        plan = answer[1]
        self._capacity(Path(checked.backup), len(plan.words.content), reserve=True)

        def admit() -> None:
            current = self._admit()
            if settings_backup_root(current) != Path(checked.backup) or settings_max_path(
                current
            ) != settings_max_path(settings):
                raise ValueError(_STALE)
            with self.factory() as session:
                rows = InventoryRepository(session).get_by_ids([checked.request.inventory_id])
                record = _require_record(
                    rows.get(checked.request.inventory_id), checked.request.path
                )
                if _root(record, RootRepository(session).list_roots(), current) != Path(
                    checked.root
                ):
                    raise ValueError(_STALE)

        admit()
        event = LyricExports(self.factory, admit=admit).publish(
            plan,
            library_root=Path(checked.root),
            backup_root=Path(checked.backup),
            operation_id=checked.operation_id,
        )
        return {
            "status": "completed",
            "operation_id": event.operation_id,
            "lyric_file": event.target_path,
            "backup_path": str(event.backup),
            "undo_operation": "library.lyrics.local.undo",
        }

    def exports(self, request: LocalLyricsTrack) -> dict[str, Any]:
        """Offer Undo for the last export at each of this song's two possible names."""
        with self.factory() as session:
            records = InventoryRepository(session).get_by_ids([request.inventory_id])
            record = _require_record(records.get(request.inventory_id), request.path)
            root = _root(record, RootRepository(session).list_roots(), self.service._settings())
        history = LyricExports(self.factory)
        return {
            "former_files": history.former_files(request.inventory_id, record.path, root),
            "exports": [
                {"lyric_file": event.target_path, "operation_id": event.operation_id}
                for suffix in (".lrc", ".txt")
                for event in history.store.named(record.path.with_suffix(suffix))[:1]
            ],
        }

    def interrupted(self) -> dict[str, Any]:
        return {
            "entries": [
                {
                    "operation_id": entry.operation_id,
                    "event_index": entry.event_index,
                    "lyric_file": entry.target_path,
                    "stage_path": entry.stage_path,
                }
                for entry in LyricExportStore(self.factory).unresolved()
            ]
        }

    def keep(self, request: KeepLyricsRequest) -> dict[str, Any]:
        if not request.confirm:
            raise ValueError("Confirm keeping this file and closing its entry.")

        def admit() -> None:
            self._admit(undo=True)

        admit()
        event = LyricExports(self.factory, admit=admit).keep(
            request.operation_id, request.event_index
        )
        return {
            "status": "kept",
            "operation_id": event.operation_id,
            "lyric_file": event.target_path,
        }

    def undo(self, request: UndoLyricsRequest) -> dict[str, Any]:
        def admit() -> None:
            self._admit(undo=True)

        admit()
        event = LyricExports(self.factory, admit=admit).undo(request.operation_id)
        return {
            "status": "completed",
            "operation_id": event.operation_id,
            "lyric_file": event.target_path,
        }
