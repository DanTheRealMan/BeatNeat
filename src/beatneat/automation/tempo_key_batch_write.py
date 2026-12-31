"""Bind one confirmation to the exact selected BPM and key tag changes."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol
from uuid import uuid4

from beatneat.application import run_capacity
from beatneat.application.batch_reads import ordered_reads
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import MutationManifest, deserialize_mutation_manifest
from beatneat.application.path_readiness import settings_backup_root
from beatneat.application.recovery_capacity import RecoveryCapacityError
from beatneat.application.tempo_key_comparison import with_usual_tempo
from beatneat.automation.tag_batch_writes import TEMPO_KEY, TagBatch, undone
from beatneat.automation.tempo_key_operations import TempoKeyOperations
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.file_transaction_repository import FileTransactionEventStore
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.operation_run_repository import OperationRunRepository
from beatneat.db.repositories import ProviderCacheRepository
from beatneat.db.tempo_key_batch_repository import TempoKeyBatchRepository

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

TEMPO_KEY_BATCH_PREVIEW: Final = "library.tempo_key.batch.preview"
TEMPO_KEY_BATCH_EXECUTE: Final = TEMPO_KEY.execute
TEMPO_KEY_BATCH_UNDO: Final = TEMPO_KEY.undo
_FORMAT: Final = re.compile(r"[a-f0-9]{64}")
_PREVIEW_LIFETIME: Final = timedelta(minutes=20)
_COMMITTED: Final = frozenset({"COMMITTED", "RECOVERED_COMMITTED"})


class _Controls(Protocol):
    run_id: str
    segment: int
    resumed_from: str | None

    def should_stop(self) -> bool: ...

    def position_progress(self, done: int, total: int, current: str = "") -> None: ...


def _confirmation(provider: str, payload: Mapping[str, Any]) -> str:
    """Only the run that owns the plan can change. Every decision stays in preview order."""
    bound = {key: value for key, value in payload.items() if key not in {"run_id", "first_run_id"}}
    digest = sha256(provider.encode())
    for part in json.JSONEncoder(sort_keys=True, separators=(",", ":")).iterencode(bound):
        digest.update(part.encode())
    return digest.hexdigest()


class TempoKeyBatchWrite:
    """One preview, one confirmation and one resumable write for many measured tracks."""

    _batch: TagBatch = TEMPO_KEY
    _operation: str = TEMPO_KEY.execute
    _plans: str = TEMPO_KEY.plans
    _label: str = "BPM and key"

    def __init__(self, service: AutomationService) -> None:
        self.service = service
        self.sessions = service.session_factory
        self.tags = self._writer(service)
        self._stale = (
            f"This {self._label} batch preview expired or was already used. Preview it again."
        )

    @staticmethod
    def _writer(service: AutomationService) -> TempoKeyOperations:
        return TempoKeyOperations(service)

    def _require_measurement(self, run_id: str | None, settings: UserSettings) -> None:
        """Refuse a run whose suggestions this writer cannot use (none here: the suggestion of
        each track says whether it is one)."""

    def _suggestion(self, raw: str) -> dict[str, Any]:
        return with_usual_tempo(json.loads(raw))

    def _suggestions(
        self, run_id: str | None, keys: Sequence[str], settings: UserSettings
    ) -> Mapping[str, dict[str, Any]]:
        """What the measurement suggests for the songs with these normalized paths."""

        if run_id is None:
            raise ValueError(f"Choose a {self._label} measurement run.")
        saved = TempoKeyBatchRepository(self.sessions).selected_suggestions(run_id, keys)
        return {key: self._suggestion(raw) for key, raw in saved.items()}

    def preview(
        self,
        run_id: str | None,
        paths: Sequence[Path],
        *,
        progress: Callable[[int, int, str], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError(f"The Library writer must be ready to preview {self._label} changes.")
        if not paths:
            raise ValueError("Choose at least one measured track.")
        if any(not path.is_absolute() or ".." in path.parts for path in paths):
            raise ValueError("Choose exact absolute paths from the measurement.")
        keys = [normalize_path(path) for path in paths]
        if len(keys) != len(set(keys)):
            raise ValueError("Choose each measured track only once.")
        settings = self.service._settings()
        self._require_measurement(run_id, settings)
        saved = self._suggestions(run_id, keys, settings)
        items: list[dict[str, Any]] = []
        plans: list[dict[str, Any]] = []

        def plan(at: int) -> tuple[MutationManifest, dict[str, Any]] | str:
            """One song's exact change, or why it gets none."""

            document = saved.get(keys[at])
            if document is None:
                return self._unmeasured(run_id, paths[at])
            try:
                return self.tags.preview_measured_track(Path(document["path"]), document, settings)
            except (OSError, ValueError, MetadataMutationError) as error:
                return self._refused(paths[at], error)

        # Each song is read whole: several at once, as the other tag writers plan. The write
        # itself takes one song after the other.
        planned = ordered_reads(
            plan, range(len(paths)), thread_name_prefix="measured-tags", stop=is_cancelled
        )
        for done, (path, key) in enumerate(zip(paths, keys, strict=True)):
            if progress is not None:
                progress(done, len(paths), str(path))
            outcome = None if is_cancelled is not None and is_cancelled() else next(planned, None)
            if outcome is None:
                planned.close()
                return {
                    "status": "cancelled",
                    "confirmation_id": None,
                    "items": [],
                    "ready_count": 0,
                    "total": len(paths),
                    "recovery_capacity": None,
                }
            if isinstance(outcome, str):
                items.append(_blocked(path, outcome))
                continue
            manifest, payload = outcome
            items.append(
                {
                    "path": str(manifest.source.path),
                    "status": "ready",
                    "current": payload["current"],
                    "proposed": saved[key]["tag_comparison"]["proposed"],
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
        if progress is not None:
            progress(len(paths), len(paths), "")
        confirmation = None
        capacity = None
        room = None
        if plans:
            backup = settings_backup_root(settings)
            if backup is None:
                raise ValueError(
                    f"Choose a recovery folder in Settings before writing {self._label}."
                )
            capacity = self.service._recovery_capacity(
                backup,
                planned_file_count=len(plans),
                planned_bytes=sum(item["size_bytes"] for item in plans),
                reserve=False,
            )
            room = run_capacity.proposal(backup, capacity)
            frozen = {
                "nonce": uuid4().hex,
                "items": plans,
                "total": len(paths),
                "backup": str(backup),
                "preview": _confirmation(self._plans, {"items": items}),
            }
            if room:
                frozen["room"] = room
            confirmation = _confirmation(self._plans, frozen)
            now = datetime.now(UTC)
            with self.sessions.begin() as session:
                ProviderCacheRepository(session).upsert(
                    provider=self._plans,
                    key=confirmation,
                    payload=frozen,
                    retrieved_at=now,
                    expires_at=now + _PREVIEW_LIFETIME,
                )
        return {
            **run_capacity.confirmation_fields(confirmation, room),
            "items": items,
            "ready_count": len(plans),
            "total": len(paths),
            "recovery_capacity": asdict(capacity) if capacity is not None else None,
        }

    def _unmeasured(self, run_id: str | None, path: Path) -> str:
        """Why a song without a suggestion document can't be written."""

        return "This track has no result in the selected run."

    def _refused(self, path: Path, error: Exception) -> str:
        """Why a measured song can't be written."""

        return str(error)

    def arguments_for_submit(self, confirmation: str) -> dict[str, object]:
        self._load(confirmation)
        return {"confirmation_id": confirmation}

    def _load(
        self, confirmation: str, *, run_id: str | None = None, resumed_from: str | None = None
    ) -> dict[str, Any]:
        """The confirmed plan. A run claims it for good: only that run, or the Continue of it after
        an interruption (``resumed_from``), can still read it."""

        if _FORMAT.fullmatch(confirmation) is None:
            raise ValueError(self._stale)
        retention = self.service._settings().operation_run_retention_days if run_id else 0
        with self.sessions.begin() as session:
            if run_id is not None:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            cache = ProviderCacheRepository(session)
            record = cache.get(provider=self._plans, key=confirmation)
            if record is None:
                raise ValueError(self._stale)
            payload = dict(record.payload)
            if _confirmation(self._plans, payload) != confirmation:
                raise ValueError(self._stale)
            owner = payload.get("run_id")
            if owner is not None and (
                run_id is None
                or (
                    owner != run_id
                    and not self._handed_on(session, str(owner), resumed_from, confirmation)
                )
            ):
                raise ValueError(self._stale)
            if run_id is not None and owner != run_id:
                # The run that Activity shows and Undo names, also when another one goes on.
                payload.setdefault("first_run_id", owner or run_id)
                payload["run_id"] = run_id
                now = datetime.now(UTC)
                cache.upsert(
                    provider=self._plans,
                    key=confirmation,
                    payload=payload,
                    retrieved_at=now,
                    expires_at=now + timedelta(days=retention),
                )
            return payload

    def _handed_on(
        self, session: Session, owner: str, resumed_from: str | None, confirmation: str
    ) -> bool:
        """Whether this run continues ``owner``: at once, or through Continues that ended before
        they claimed the plan. A run is continued once, so only one run can say so."""

        runs = OperationRunRepository(session.connection())
        seen: set[str] = set()
        while resumed_from is not None and resumed_from not in seen:
            if resumed_from == owner:
                return True
            seen.add(resumed_from)
            run = runs.get(resumed_from)
            if (
                run is None
                or run.operation != self._operation
                or run.arguments.get("confirmation_id") != confirmation
            ):
                return False
            previous = (run.progress or {}).get("resumed_from")
            resumed_from = previous if isinstance(previous, str) else None
        return False

    def execute(self, confirmation: str, controls: _Controls) -> dict[str, Any]:
        if not self.service.derived_writes_allowed():
            raise ValueError(f"The Library writer must be ready to apply {self._label} changes.")
        plan = self._load(confirmation, run_id=controls.run_id, resumed_from=controls.resumed_from)
        settings = self.service._settings()
        backup = settings_backup_root(settings)
        if backup is None or str(backup) != plan["backup"]:
            raise ValueError(
                f"The recovery folder changed. Preview the {self._label} changes again."
            )
        items = plan["items"]
        journal = FileTransactionEventStore(self.sessions)
        continuing = controls.segment > 1 or controls.resumed_from is not None
        previous = self._already_written(items, journal) if continuing else {}
        pending = [item for item in items if item["decision_id"] not in previous]
        # A write is part of its run at once: Activity shows one row and one Undo for all of it.
        runs = BulkWriteRuns(self.sessions)
        batch_run = str(plan.get("first_run_id") or plan["run_id"])
        no_room = ""  # why the recovery folder keeps the rest waiting
        if pending:
            try:
                with run_capacity.allowed_for_run(plan.get("room")):
                    self.service._require_recovery_capacity(
                        self.service._recovery_capacity(
                            backup,
                            planned_file_count=len(pending),
                            reserve=False,
                            planned_bytes=sum(item["size_bytes"] for item in pending),
                        )
                    )
            except (RecoveryCapacityError, ValueError) as error:
                if isinstance(error, ValueError) and not continuing:
                    raise
                no_room = str(error)
        results: list[dict[str, Any]] = []
        written = 0
        controls.position_progress(0, len(items))
        for item in items:
            if controls.should_stop():
                break
            path = Path(item["path"])
            outcome = previous.get(item["decision_id"])
            if outcome is None and no_room:
                continue  # it waits; a song written before is still listed
            if outcome is None:
                try:
                    with run_capacity.allowed_for_run(plan.get("room")):
                        outcome = self.tags._execute_claimed_track(path, item["payload"])
                except RecoveryCapacityError as error:  # before anything of this song changed
                    no_room = str(error)
                    continue
                except (OSError, ValueError, MetadataMutationError) as error:
                    outcome = _blocked(path, str(error))
                    # 0.9.9: a write that broke off may have changed the file.
                    last = journal.latest_blocking_apply_for_decision(item["decision_id"])
                    if last is not None and last.event_type == "RECOVERY_REQUIRED":
                        outcome["recovery_required"] = True
                else:
                    runs.record_files(
                        run_id=batch_run,
                        provider=self._batch.provider,
                        operations=[outcome["operation_id"]],
                    )
            written += outcome["status"] == "written"
            results.append(outcome)
            controls.position_progress(len(results), len(items), str(path))
        waits = {
            "status": "paused",
            "paused": True,
            "stop_reason": "fill_storage",
            "message": f"{no_room.rstrip('. ')}. Check the recovery folder and its free space, "
            "then choose Continue.",
        }
        return {
            "items": results,
            "total": len(items),
            "completed_count": len(results),
            "written_count": written,
            "left_out_count": int(plan["total"]) - len(items) + len(results) - written,
            "stopped": len(results) < len(items),
            **(waits if no_room else {}),
        }

    def _already_written(
        self, items: Sequence[dict[str, Any]], journal: FileTransactionEventStore
    ) -> dict[str, dict[str, Any]]:
        """What this confirmation wrote before. A change that was undone while the write waited
        stays undone."""

        receipts: dict[str, dict[str, Any]] = {}
        for item in items:
            decision = item["decision_id"]
            event = journal.latest_blocking_apply_for_decision(decision)
            if event is None or event.event_type not in _COMMITTED:
                continue
            if undone(journal, event.operation_id):
                receipts[decision] = _blocked(
                    Path(item["path"]),
                    f"The {self._label} change was undone. Preview it again to write it.",
                )
                continue
            manifest = deserialize_mutation_manifest(item["payload"]["manifest"])
            tags = manifest.managed_values.musical_tags
            if tags is None:
                raise ValueError(self._stale)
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
