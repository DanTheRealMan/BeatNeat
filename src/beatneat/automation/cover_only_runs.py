"""Operation runs for a group of separately previewed album-cover writes."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, Protocol
from uuid import uuid4

from beatneat.db.inventory_scope import normalize_path

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService, _ArtworkPlan

COVER_BATCH_EXECUTE: Final = "artwork.cover_only_batch.execute"
_MAX_TRACKS: Final = 500
_MAX_HELD: Final = 8
_MAX_HELD_BYTES: Final = 48_000_000


class CoverRunControls(Protocol):
    run_id: str

    def should_stop(self) -> bool: ...

    def position_progress(self, done: object, total: object, current: object = None) -> None: ...


@dataclass(slots=True)
class _CoverBatch:
    plans: tuple[_ArtworkPlan, ...]
    synchronize_plex: bool
    size_bytes: int
    run_id: str | None = None
    executing: bool = False
    next_album: int = 0
    done_tracks: int = 0
    receipts: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


class CoverOnlyRuns:
    """Hold exact one-use preview bytes across the safe boundary between albums.

    An operation run records its progress and receipts in SQLite. The immutable artwork plans
    remain in the service that issued them, like a single-cover preview. A process restart
    cannot reconstruct them or replay an interrupted album. Review Activity, then preview
    the remaining tracks to grant fresh authority.
    """

    def __init__(self, service: AutomationService) -> None:
        self._service = service
        self._lock = Lock()
        self._held: dict[str, _CoverBatch] = {}

    def start(
        self,
        albums: object,
        *,
        synchronize_plex: bool,
        transport: str,
    ) -> dict[str, Any]:
        requests = _requests(albums)
        service = self._service
        cache = service._artwork_plan_cache
        bundle_id = uuid4().hex
        with self._lock, service._artwork_plan_cache_lock:
            entries = []
            for path, confirmation in requests:
                entry = cache.get(confirmation)
                if (
                    entry is None
                    or entry.expires_at <= time.monotonic()
                    or not entry.plan.cover_only
                    or entry.plan.source != path
                ):
                    raise ValueError(
                        "An album confirmation does not match its current cover preview."
                    )
                entries.append(entry)
            plans = tuple(entry.plan for entry in entries)
            bytes_held = _check_plans(plans)
            if (
                len(self._held) >= _MAX_HELD
                or bytes_held + sum(item.size_bytes for item in self._held.values())
                > _MAX_HELD_BYTES
            ):
                raise ValueError("Continue the existing cover runs before starting another.")
            self._held[bundle_id] = _CoverBatch(plans, synchronize_plex, bytes_held)
            for _, confirmation in requests:
                del cache[confirmation]

        try:
            run = service.operation_runs.submit(
                COVER_BATCH_EXECUTE,
                {"_cover_bundle_id": bundle_id, "paths": [str(plan.source) for plan in plans]},
                transport=transport,
            )
        except Exception:
            with self._lock, service._artwork_plan_cache_lock:
                reserved = self._held.get(bundle_id)
                if reserved is not None and reserved.run_id is None:
                    del self._held[bundle_id]
                    for (_, confirmation), entry in zip(requests, entries, strict=True):
                        cache.setdefault(confirmation, entry)
            raise
        with self._lock:
            reserved = self._held.get(bundle_id)
            if reserved is not None:
                reserved.run_id = str(run["run_id"])
        return run

    def execute(self, arguments: Mapping[str, Any], controls: CoverRunControls) -> dict[str, Any]:
        bundle_id = arguments.get("_cover_bundle_id")
        if not isinstance(bundle_id, str):
            raise ValueError("This run needs the exact confirmed cover plans.")
        with self._lock:
            bundle = self._held.get(bundle_id)
            if bundle is None or bundle.run_id not in (None, controls.run_id):
                raise ValueError(
                    "The cover plans are no longer held. Check Activity and preview the "
                    "remaining tracks again."
                )
            if bundle.executing:
                raise ValueError("This cover run is already writing its confirmed group.")
            bundle.run_id = controls.run_id
            bundle.executing = True
        count = sum(len(plan.cohort.paths) for plan in bundle.plans)
        controls.position_progress(bundle.done_tracks, count)
        try:
            for plan in bundle.plans[bundle.next_album :]:
                if controls.should_stop():
                    with self._lock:
                        bundle.executing = False
                    return _result(bundle, count, stopped=True)
                self._write_album(bundle, plan)
                bundle.next_album += 1
                bundle.done_tracks += len(plan.cohort.paths)
                controls.position_progress(bundle.done_tracks, count, str(plan.source))
        except Exception:
            with self._lock:
                self._held.pop(bundle_id, None)
            raise
        with self._lock:
            self._held.pop(bundle_id, None)
        return _result(bundle, count, stopped=False)

    def _write_album(self, bundle: _CoverBatch, plan: _ArtworkPlan) -> None:
        try:
            result = self._service._execute_confirmed_artwork_plan(
                plan, synchronize_plex=bundle.synchronize_plex
            )
        except (OSError, ValueError) as exc:
            bundle.problems.append(f"{plan.source.name}: {exc}")
            return
        bundle.receipts.extend(
            {**receipt, "backup_retained": result["backup_retained"]}
            for receipt in result.get("receipts", ())
        )
        bundle.problems.extend(
            f"{Path(path).name} could not be written." for path in result.get("failed_paths", ())
        )
        if note := result.get("warning"):
            bundle.problems.append(str(note))

    def clear(self) -> None:
        with self._lock:
            self._held.clear()

    def holds(self, run_id: str) -> bool:
        with self._lock:
            return any(item.run_id == run_id for item in self._held.values())


def _requests(value: object) -> tuple[tuple[Path, str], ...]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes))
        or not (1 <= len(value) <= _MAX_TRACKS)
    ):
        raise ValueError("Pass between 1 and 500 reviewed albums.")
    requests = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != {"path", "confirmation_id"}:
            raise ValueError("Each reviewed album needs its path and confirmation ID.")
        path, confirmation = item["path"], item["confirmation_id"]
        if (
            not isinstance(path, str)
            or not path
            or not isinstance(confirmation, str)
            or not confirmation
        ):
            raise ValueError("Each reviewed album needs its path and confirmation ID.")
        requests.append((Path(path).expanduser().absolute(), confirmation))
    if len({confirmation for _, confirmation in requests}) != len(requests):
        raise ValueError("Use one current cover preview for each album.")
    return tuple(requests)


def _check_plans(plans: Sequence[_ArtworkPlan]) -> int:
    seen: set[str] = set()
    tracks = 0
    size = 0
    for plan in plans:
        current = {
            normalize_path(path.resolve(strict=False))
            for path in (
                plan.source,
                *plan.cohort.paths,
                *(item.target for item in plan.companion_images),
            )
        }
        if current & seen:
            raise ValueError("The album previews overlap. Review the exact selection again.")
        seen.update(current)
        tracks += len(plan.cohort.paths)
        size += len(plan.artwork.data) + sum(len(item.image.data) for item in plan.companion_images)
    if not 1 <= tracks <= _MAX_TRACKS:
        raise ValueError("Review 500 tracks or fewer for one cover write.")
    return size


def _result(bundle: _CoverBatch, total: int, *, stopped: bool) -> dict[str, Any]:
    # Each album has its own confirmation. A trim can require a backup even when
    # ordinary covers in the same run were confirmed with database history only.
    reversible = [
        str(receipt["operation_id"]) for receipt in bundle.receipts if receipt["backup_retained"]
    ]
    return {
        "written": len(bundle.receipts),
        "receipts": list(bundle.receipts),
        "backup_retained": len(reversible) == len(bundle.receipts),
        "problems": list(bundle.problems),
        "completed_count": bundle.done_tracks,
        "total": total,
        "stopped": stopped,
        "undo": {
            "operation": "artwork.undo",
            "operation_ids": reversible,
        },
    }
