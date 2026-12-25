"""Bind one confirmation to the exact selected BPM and key tag changes."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol
from uuid import uuid4

from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.tempo_key_comparison import with_usual_tempo
from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.tempo_key_batch_repository import TempoKeyBatchRepository

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

TEMPO_KEY_BATCH_PREVIEW: Final = "library.tempo_key.batch.preview"
TEMPO_KEY_BATCH_EXECUTE: Final = "library.tempo_key.batch.execute"
_PLANS: Final = "tempo-key-batch-preview"
_FORMAT: Final = re.compile(r"[a-f0-9]{64}")
_PREVIEW_LIFETIME: Final = timedelta(minutes=20)
_STALE: Final = "This BPM and key batch preview expired or was already used. Preview it again."


class _Controls(Protocol):
    run_id: str
    segment: int

    def should_stop(self) -> bool: ...

    def position_progress(self, done: int, total: int, current: str = "") -> None: ...


class TempoKeyBatchWrite:
    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.tags = TempoKeyOperations(service)

    def preview(self, run_id: str, paths: Sequence[Path]) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError("The Library writer must be ready to preview BPM and key changes.")
        if not 1 <= len(paths) <= MAX_EXPLICIT_SCOPE_TRACKS:
            raise ValueError(f"Choose from 1 to {MAX_EXPLICIT_SCOPE_TRACKS:,} measured tracks.")
        if any(not path.is_absolute() or ".." in path.parts for path in paths):
            raise ValueError("Choose exact absolute paths from the measurement.")
        keys = [normalize_path(path) for path in paths]
        if len(keys) != len(set(keys)):
            raise ValueError("Choose each measured track only once.")
        saved = TempoKeyBatchRepository(self.sessions).selected_suggestions(run_id, keys)
        settings = self.service._settings()
        items: list[dict[str, Any]] = []
        plans: list[dict[str, Any]] = []
        for path, key in zip(paths, keys, strict=True):
            raw = saved.get(key)
            if raw is None:
                items.append(_blocked(path, "This track has no result in the selected run."))
                continue
            document = with_usual_tempo(json.loads(raw))
            try:
                manifest, payload = self.tags.preview_measured_track(
                    Path(document["path"]), document, settings
                )
            except (OSError, ValueError, MetadataMutationError) as error:
                items.append(_blocked(path, str(error)))
                continue
            items.append(
                {
                    "path": str(manifest.source.path),
                    "status": "ready",
                    "current": payload["current"],
                    "proposed": document["tag_comparison"]["proposed"],
                    "backup_path": str(manifest.backup_path),
                }
            )
            plans.append(
                {
                    "path": str(manifest.source.path),
                    "size_bytes": manifest.source.size_bytes,
                    "decision_id": manifest.decision_id,
                    "payload": payload,
                }
            )
        confirmation = None
        capacity = None
        if plans:
            backup = settings_backup_root(settings)
            if backup is None:
                raise ValueError("Choose a recovery folder in Settings before writing BPM or key.")
            capacity = self.service._recovery_capacity(
                backup,
                planned_file_count=len(plans),
                planned_bytes=sum(item["size_bytes"] for item in plans),
                reserve=False,
            )
            self.service._require_recovery_capacity(capacity)
            confirmation = uuid4().hex + uuid4().hex
            now = datetime.now(UTC)
            with self.sessions.begin() as session:
                ProviderCacheRepository(session).upsert(
                    provider=_PLANS,
                    key=confirmation,
                    payload={
                        "items": plans,
                        "total": len(paths),
                        "backup": str(backup),
                    },
                    retrieved_at=now,
                    expires_at=now + _PREVIEW_LIFETIME,
                )
        return {
            "confirmation_id": confirmation,
            "items": items,
            "ready_count": len(plans),
            "total": len(paths),
            "recovery_capacity": asdict(capacity) if capacity is not None else None,
        }

    def arguments_for_submit(self, confirmation: str) -> dict[str, object]:
        self._load(confirmation)
        return {"confirmation_id": confirmation}

    def _load(self, confirmation: str, *, run_id: str | None = None) -> dict[str, Any]:
        if _FORMAT.fullmatch(confirmation) is None:
            raise ValueError(_STALE)
        retention = self.service._settings().operation_run_retention_days if run_id else 0
        with self.sessions.begin() as session:
            if run_id is not None:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            cache = ProviderCacheRepository(session)
            record = cache.get(provider=_PLANS, key=confirmation)
            if record is None:
                raise ValueError(_STALE)
            payload = dict(record.payload)
            owner = payload.get("run_id")
            if owner is not None and owner != run_id:
                raise ValueError(_STALE)
            if owner is None and run_id is not None:
                payload["run_id"] = run_id
                now = datetime.now(UTC)
                cache.upsert(
                    provider=_PLANS,
                    key=confirmation,
                    payload=payload,
                    retrieved_at=now,
                    expires_at=now + timedelta(days=retention),
                )
            return payload

    def execute(self, confirmation: str, controls: _Controls) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError("The Library writer must be ready to apply BPM and key changes.")
        plan = self._load(confirmation, run_id=controls.run_id)
        settings = self.service._settings()
        backup = settings_backup_root(settings)
        if backup is None or str(backup) != plan["backup"]:
            raise ValueError("The recovery folder changed. Preview the BPM and key changes again.")
        items = plan["items"]
        journal = FileTransactionEventStore(self.sessions)
        previous = self._already_written(items, journal) if controls.segment > 1 else {}
        pending = [item for item in items if item["decision_id"] not in previous]
        if pending:
            self.service._require_recovery_capacity(
                self.service._recovery_capacity(
                    backup,
                    planned_file_count=len(pending),
                    planned_bytes=sum(item["size_bytes"] for item in pending),
                )
            )
        results: list[dict[str, Any]] = []
        written = 0
        controls.position_progress(0, len(items))
        for item in items:
            if controls.should_stop():
                break
            path = Path(item["path"])
            outcome = previous.get(item["decision_id"])
            if outcome is None:
                try:
                    outcome = self.tags._execute_claimed_track(path, item["payload"])
                except (OSError, ValueError, MetadataMutationError) as error:
                    outcome = _blocked(path, str(error))
                    # 0.9.9: a write that broke off may have changed the file.
                    last = journal.latest_blocking_apply_for_decision(item["decision_id"])
                    if last is not None and last.event_type == "RECOVERY_REQUIRED":
                        outcome["recovery_required"] = True
            written += outcome["status"] == "written"
            results.append(outcome)
            controls.position_progress(len(results), len(items), str(path))
        return {
            "items": results,
            "total": len(items),
            "completed_count": len(results),
            "written_count": written,
            "left_out_count": int(plan["total"]) - len(items) + len(results) - written,
            "stopped": len(results) < len(items),
        }

    @staticmethod
    def _already_written(
        items: Sequence[dict[str, Any]], journal: FileTransactionEventStore
    ) -> dict[str, dict[str, Any]]:
        receipts: dict[str, dict[str, Any]] = {}
        for item in items:
            decision = item["decision_id"]
            event = journal.latest_blocking_apply_for_decision(decision)
            if event is None or event.event_type not in {"COMMITTED", "RECOVERED_COMMITTED"}:
                continue
            manifest = deserialize_mutation_manifest(item["payload"]["manifest"])
            tags = manifest.managed_values.musical_tags
            if tags is None:
                raise ValueError(_STALE)
            receipts[decision] = {
                "status": "written",
                "path": item["path"],
                "operation_id": event.operation_id,
                "backup_path": str(manifest.backup_path),
                "written": tags.document(),
            }
        return receipts


def _blocked(path: Path, message: str) -> dict[str, Any]:
    return {"path": str(path), "status": "blocked", "message": message}
