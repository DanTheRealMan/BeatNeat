"""Find missing lyrics in bounded batches and write each exact reviewed group."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Select, func, or_, select

from beatneat.application.bulk_metadata_mutation import (
    BulkMetadataMutationExecutor,
    BulkMutationAuthorization,
    BulkMutationMember,
    BulkMutationPlan,
)
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.lookup_consent import pause_reason
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.review_tag_history import finish_tag_writes
from beatneat.automation.lyrics_operations import (
    LyricsOperations,
    LyricsPreparation,
    LyricsWrite,
)
from beatneat.db.bulk_file_transaction_repository import BulkFileTransactionEventStore
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.folded_text import folded_text, text_key
from beatneat.db.inventory_scope import normalize_path, scope_expressions
from beatneat.db.models import InventoryRecordModel
from beatneat.db.operation_run_repository import OperationRunRepository, retry_when_busy
from beatneat.db.repositories import ProviderCacheRepository, RootRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.lyrics import LYRICS_TAG_SUFFIXES
from beatneat.domain.scope import ScanRoot
from beatneat.providers.http import ProviderHttpError

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings
    from beatneat.providers.lrclib import LrclibGateway

LYRICS_LOOKUP: Final = "library.lyrics.batch.lookup"
LYRICS_PROVIDER_UNAVAILABLE: Final = "lyrics_provider_unavailable"
_BATCH_SIZE: Final = 16
_INVENTORY_PAGE: Final = 64
_CHECKPOINTS: Final = "lrclib-batch-checkpoints"
_BATCHES: Final = "lrclib-batch-evidence"
_PREVIEWS: Final = "lrclib-batch-preview"
_PREVIEW_LIFETIME: Final = timedelta(minutes=20)
_STALE: Final = "Open a new lyrics batch preview before confirming these writes."


class LyricsBatchScope(BaseModel):
    """Either one exact album and album artist, or the available Library."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    album: str | None = Field(None, min_length=1, max_length=1024)
    album_artist: str | None = Field(None, min_length=1, max_length=1024)
    library: bool = False

    @model_validator(mode="after")
    def check_selection(self) -> LyricsBatchScope:
        if self.library:
            if self.album is None and self.album_artist is None:
                return self
        elif self.album is not None and self.album_artist is not None:
            return self
        raise ValueError("Choose an album with its album artist, or the entire Library.")


class LyricsBatchTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    batch: int = Field(ge=1, strict=True)


class LyricsBatchConfirmation(LyricsBatchTarget):
    confirmation_id: str = Field(pattern=r"^[a-f0-9]{64}$")


class LyricsLookupControls(Protocol):
    arguments: dict[str, Any]

    def should_stop(self) -> bool: ...
    def position_progress(self, done: int, total: int, current: str = "") -> None: ...


class _Checkpoint(BaseModel):
    """The high-water mark, next inventory position and one short unsealed batch."""

    ceiling: int
    total: int
    cursor: int = 0
    examined: int = 0
    skipped: int = 0
    no_match: int = 0
    matched: int = 0
    batch_count: int = 0
    finished: bool = False
    pending: list[dict[str, Any]] = Field(default_factory=list, max_length=_BATCH_SIZE)

    def summary(self) -> dict[str, Any]:
        return self.model_dump(exclude={"ceiling", "cursor", "pending", "finished"})


class LyricsBatchOperations:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.lyrics = LyricsOperations(service)

    def arguments_for_lookup(self, scope: LyricsBatchScope) -> dict[str, Any]:
        settings = self._lookup_settings()
        with self.sessions() as session:
            roots = tuple(root for root in RootRepository(session).list_roots() if root.available)
        lookup_id = uuid4().hex
        query = _scope_query(scope, tuple(ScanRoot(root.path, root.recursive) for root in roots))
        self._create_checkpoint(
            lookup_id, query, timedelta(days=settings.operation_run_retention_days)
        )
        return {
            "scope": scope.model_dump(mode="json"),
            "_scan_roots": [
                {"id": root.id, "path": str(root.path), "recursive": root.recursive}
                for root in roots
            ],
            "_lookup_id": lookup_id,
            "_write_lrc": settings.lyrics_write_lrc,
            "_backup_directory": settings.backup_directory,
        }

    def lookup(self, scope: LyricsBatchScope, controls: LyricsLookupControls) -> dict[str, Any]:
        settings = self._lookup_settings(controls.arguments)
        lookup_id = _lookup_id(controls.arguments)
        query = _scope_query(scope, self._roots(controls.arguments))
        retention = timedelta(days=settings.operation_run_retention_days)
        with self.sessions() as session:
            saved = ProviderCacheRepository(session).get(provider=_CHECKPOINTS, key=lookup_id)
        if saved is None:
            raise ValueError(
                "The lyrics lookup checkpoint expired or was cleared. Start a new lookup."
            )
        state = _Checkpoint.model_validate(saved.payload)
        gateway = self.lyrics.gateway(settings)
        should_stop = controls.should_stop
        controls.position_progress(state.examined, state.total)
        while not state.finished and not controls.should_stop():
            settings = self._lookup_settings(controls.arguments)
            with self.sessions() as session:
                tracks = session.execute(
                    query.where(
                        InventoryRecordModel.id > state.cursor,
                        InventoryRecordModel.id <= state.ceiling,
                    )
                    .order_by(InventoryRecordModel.id)
                    .limit(_INVENTORY_PAGE)
                ).all()
            if not tracks:
                completed = state.model_copy(update={"finished": True})
                state = self._save_checkpoint(lookup_id, state, completed, retention)
                continue
            for inventory_id, raw_path, size, modified in tracks:
                if controls.should_stop():
                    break
                path = Path(raw_path)
                try:
                    item, skipped = self._lookup_track(
                        path, settings, gateway, should_stop, (inventory_id, size, modified)
                    )
                except ProviderHttpError as error:
                    if controls.should_stop():
                        break
                    return {
                        **state.summary(),
                        "paused": True,
                        "stop_reason": (
                            pause_reason(error)
                            if error.failure_kind == "not_sent"
                            else LYRICS_PROVIDER_UNAVAILABLE
                        ),
                    }
                pending = state.pending if item is None else [*state.pending, item.payload()]
                updated = state.model_copy(
                    update={
                        "cursor": inventory_id,
                        "examined": state.examined + 1,
                        "matched": state.matched + int(item is not None),
                        "skipped": state.skipped + int(skipped),
                        "no_match": state.no_match + int(item is None and not skipped),
                        "pending": pending,
                    }
                )
                state = self._save_checkpoint(lookup_id, state, updated, retention)
                controls.position_progress(
                    state.examined, max(state.examined, state.total), raw_path
                )
                if state.cursor != inventory_id:
                    # An interrupted run may have two successors. Reload the new cursor before
                    # selecting the next page, rather than replacing an already sealed batch.
                    break
        return {**state.summary(), "stopped": not state.finished}

    def preview(self, target: LyricsBatchTarget) -> dict[str, Any]:
        run_id, batch = target.run_id, target.batch
        settings, payloads, writes = self._review(run_id, batch)
        capacity = self._capacity(writes, reserve=False)  # 0.8.64: a preview reserves nothing
        now = datetime.now(UTC)
        expires = now + _PREVIEW_LIFETIME
        confirmation_id = _confirmation(
            run_id, batch, expires, settings.lyrics_write_lrc, writes, settings.backup_strategy
        )
        self.lyrics.cache.upsert(
            provider=_PREVIEWS,
            key=confirmation_id,
            payload={"run_id": run_id, "batch": batch},
            retrieved_at=now,
            expires_at=expires,
        )
        items = [
            LyricsPreparation(
                write.manifest,
                write.inventory_id,
                write.record_id,
                payload["duration_seconds"],
                payload["provider_duration_seconds"],
                write.synced_lyrics,
            ).document(write.sidecar)
            for payload, write in zip(payloads, writes, strict=True)
        ]
        return {
            "status": "ready",
            "run_id": run_id,
            "batch": batch,
            "items": items,
            "confirmation_id": confirmation_id,
            "expires_at": expires.isoformat(),
            "recovery_capacity": capacity,
        }

    def execute(self, run_id: str, batch: int, confirmation_id: str) -> dict[str, Any]:
        if re.fullmatch(r"[a-f0-9]{64}", confirmation_id) is None:
            raise ValueError(_STALE)
        preview = self.lyrics.cache.get(
            provider=_PREVIEWS, key=confirmation_id, now=datetime.now(UTC)
        )
        if (
            preview is None
            or preview.expires_at is None
            or preview.payload != {"run_id": run_id, "batch": batch}
        ):
            raise ValueError(_STALE)
        settings, _, writes = self._review(run_id, batch)
        if (
            _confirmation(
                run_id,
                batch,
                preview.expires_at,
                settings.lyrics_write_lrc,
                writes,
                settings.backup_strategy,
            )
            != confirmation_id
        ):
            raise ValueError(_STALE)
        self._capacity(writes)
        if len(writes) == 1:
            self.lyrics.bind_writes(writes, batch_id=writes[0].manifest.decision_id)
            result = self.lyrics.write_single(
                writes[0], history=settings.backup_strategy == "database_history"
            )
            sidecar = result["sidecar"]
            return {
                **result,
                "status": "recovery_required"
                if sidecar and sidecar["status"] != "created"
                else "written",
                "written": 1,
                "undo_operation": "review.undo",
            }
        plan = BulkMutationPlan.build(
            [
                BulkMutationMember(write.manifest, write.authorization.review_candidate_id)
                for write in writes
            ]
        )
        creations = {
            write.manifest.manifest_id: (write.sidecar, write.synced_lyrics.encode())
            for write in writes
            if write.sidecar is not None and write.synced_lyrics is not None
        }
        self.lyrics.bind_writes(writes, batch_id=str(uuid4()))
        receipt = BulkMetadataMutationExecutor(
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
            lyrics_companions=creations,
        )
        if not creations:
            finish_tag_writes(
                self.sessions,
                receipt.member_receipts,
                history=settings.backup_strategy == "database_history",
            )
        return {
            "status": "written",
            "operation_id": receipt.operation_id,
            "written": len(writes),
            "undo_operation": "review.bulk_undo",
            "backup_paths": [str(member.backup_path) for member in receipt.member_receipts],
            "sidecar_paths": [str(plan.target) for plan, _ in creations.values()],
        }

    def _roots(self, arguments: dict[str, Any]) -> tuple[ScanRoot, ...]:
        original = arguments.get("_scan_roots")
        if not isinstance(original, list):
            raise ValueError("The lyrics lookup needs its original Library folders.")
        with self.sessions() as session:
            return tuple(
                ScanRoot(root.path, root.recursive)
                for root in RootRepository(session).list_roots()
                if root.available
                and {"id": root.id, "path": str(root.path), "recursive": root.recursive} in original
            )

    def _lookup_settings(self, arguments: dict[str, Any] | None = None) -> UserSettings:
        if not self.service.derived_writes_allowed():
            raise ValueError("Lyrics lookup needs the Library writer to save its checkpoint.")
        settings = self.lyrics.lookup_settings()
        if settings_backup_root(settings) is None:
            raise ValueError("Choose a recovery folder in Settings before looking up batch lyrics.")
        if arguments is not None and (
            arguments.get("_write_lrc") is not settings.lyrics_write_lrc
            or arguments.get("_backup_directory") != settings.backup_directory
        ):
            raise ValueError("The synced lyrics or recovery setting changed. Start a new lookup.")
        return settings

    def _lookup_track(
        self,
        path: Path,
        settings: UserSettings,
        gateway: LrclibGateway,
        should_stop: Callable[[], bool],
        expected_inventory: tuple[int, int, int],
    ) -> tuple[LyricsPreparation | None, bool]:
        try:
            prepared = self.lyrics.prepare(
                path,
                settings,
                gateway,
                should_stop=should_stop,
                expected_inventory=expected_inventory,
            )
            if prepared is not None:
                prepared.sidecar_plan(settings)
            return prepared, False
        except (MetadataMutationError, OSError, ValueError):
            return None, True

    def _create_checkpoint(
        self, lookup_id: str, query: Select[int, str, int, int], retention: timedelta
    ) -> None:
        def create() -> None:
            with self.sessions.begin() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                row = query.subquery()
                total, ceiling = session.execute(select(func.count(), func.max(row.c.id))).one()
                state = _Checkpoint(total=total, ceiling=ceiling or 0)
                ProviderCacheRepository(session).upsert(
                    provider=_CHECKPOINTS,
                    key=lookup_id,
                    payload=state.model_dump(),
                    expires_at=datetime.now(UTC) + retention,
                )

        retry_when_busy(create)

    def _save_checkpoint(
        self, lookup_id: str, prior: _Checkpoint, state: _Checkpoint, retention: timedelta
    ) -> _Checkpoint:
        def save() -> _Checkpoint:
            with self.sessions.begin() as session:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                cache = ProviderCacheRepository(session)
                cached = cache.get(provider=_CHECKPOINTS, key=lookup_id)
                if cached is None:
                    raise ValueError("The lyrics lookup checkpoint expired. Start a new lookup.")
                current = _Checkpoint.model_validate(cached.payload)
                if current != prior:
                    return current
                expires = datetime.now(UTC) + retention
                updated = state
                if state.pending and (state.finished or len(state.pending) == _BATCH_SIZE):
                    batch = state.batch_count + 1
                    cache.upsert(
                        provider=_BATCHES,
                        key=f"{lookup_id}:{batch}",
                        payload={"items": state.pending},
                        expires_at=expires,
                    )
                    updated = state.model_copy(update={"batch_count": batch, "pending": []})
                cache.upsert(
                    provider=_CHECKPOINTS,
                    key=lookup_id,
                    payload=updated.model_dump(),
                    expires_at=expires,
                )
                return updated

        return retry_when_busy(save)

    def _review(
        self, run_id: str, batch: int
    ) -> tuple[UserSettings, list[dict[str, Any]], list[LyricsWrite]]:
        if re.fullmatch(r"[a-f0-9]{32}", run_id) is None or type(batch) is not int or batch < 1:
            raise ValueError("Supply the lyrics run ID and a positive batch number.")
        if not self.service.derived_writes_allowed():
            raise ValueError(
                "The Library writer must be available to preview or write batch lyrics."
            )
        settings = self.lyrics.write_settings()
        with self.sessions() as session:
            run = OperationRunRepository(session.connection()).get(run_id)
            if run is None or run.operation != LYRICS_LOOKUP:
                raise ValueError("No lyrics lookup exists for this operation run.")
            if run.arguments.get("_write_lrc") is not settings.lyrics_write_lrc:
                raise ValueError("The synced lyrics setting changed. Start a new lookup.")
            lookup_id = _lookup_id(run.arguments)
            found = ProviderCacheRepository(session).get(
                provider=_BATCHES, key=f"{lookup_id}:{batch}"
            )
        payloads = None if found is None else found.payload.get("items")
        if (
            not isinstance(payloads, list)
            or not 1 <= len(payloads) <= _BATCH_SIZE
            or any(not isinstance(item, dict) for item in payloads)
        ):
            raise ValueError("This lyrics batch is not ready or has expired.")
        return settings, payloads, [self.lyrics.validate_write(item, settings) for item in payloads]

    def _capacity(self, writes: list[LyricsWrite], *, reserve: bool = True) -> dict[str, Any]:
        sidecars = [write.sidecar for write in writes if write.sidecar is not None]
        targets = {normalize_path(plan.target) for plan in sidecars}
        if len(targets) != len(sidecars):
            raise ValueError("Two tracks would create the same synced lyrics file.")
        capacity = self.service._recovery_capacity(
            writes[0].manifest.backup_path.parent.parent,
            planned_file_count=len(writes) + len(sidecars),
            planned_bytes=sum(write.manifest.source.size_bytes for write in writes)
            + sum(plan.size_bytes for plan in sidecars),
            reserve=reserve,
        )
        self.service._require_recovery_capacity(capacity)
        return asdict(capacity)


def _scope_query(
    scope: LyricsBatchScope, roots: tuple[ScanRoot, ...]
) -> Select[int, str, int, int]:
    model = InventoryRecordModel
    query = select(model.id, model.path, model.size_bytes, model.modified_time_ns).where(
        *scope_expressions(
            InventoryFilter(scope_roots=roots, scope_required=True, include_unavailable=False)
        ),
        or_(*(func.lower(model.filename).endswith(suffix) for suffix in LYRICS_TAG_SUFFIXES)),
    )
    if scope.album is not None and scope.album_artist is not None:
        query = query.where(
            text_key(model.album) == folded_text(scope.album),
            text_key(func.coalesce(func.nullif(model.album_artist, ""), model.artist))
            == folded_text(scope.album_artist),
        )
    return query


def _lookup_id(arguments: dict[str, Any]) -> str:
    value = arguments.get("_lookup_id")
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{32}", value) is None:
        raise ValueError("The lyrics lookup needs a valid saved checkpoint.")
    return value


def _confirmation(
    run_id: str,
    batch: int,
    expires: datetime,
    write_lrc: bool,
    writes: list[LyricsWrite],
    strategy: str,
) -> str:
    identities = [
        (
            write.manifest.manifest_id,
            write.inventory_id,
            write.record_id,
            None if write.sidecar is None else write.sidecar.plan_id,
        )
        for write in writes
    ]
    return hashlib.sha256(
        json.dumps([run_id, batch, expires.isoformat(), write_lrc, identities, strategy]).encode()
    ).hexdigest()
