"""On-demand local observations. Never run a general health or recovery operation here.

Those can contact other systems or read files. A saved folder is queried only on
Check now. A single slow filesystem call must not stall the icon's control channel.
"""

from __future__ import annotations

import os
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from shutil import disk_usage
from threading import Event, Lock, Thread
from typing import TYPE_CHECKING

from beatneat.application.tray_health import HealthFacts
from beatneat.providers.acoustid_keys import packaged_application_key_state

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

# The private channel's timeout is three seconds. Preserve time for identity,
# serialization and a busy machine. The same bound applies to all folders together.
_WAIT = 1.0


def _timestamp(value: object) -> int | None:
    if isinstance(value, str):
        with suppress(ValueError, OverflowError, OSError):
            when = datetime.fromisoformat(value)
            if when.tzinfo is not None:
                return int(when.timestamp())
    return None


def _saved(service: AutomationService) -> tuple[HealthFacts, str | None]:
    from beatneat.application.database_maintenance import (
        DatabaseMaintenanceService,
        latest_database_backup,
    )
    from beatneat.db import sqlite_library
    from beatneat.db.settings_repository import UserSettingsRepository

    with service.session_factory() as session:
        settings = UserSettingsRepository(session).read()
    facts = HealthFacts(
        settings.home_backup_warning_days,
        settings.cache_space_warning_percent,
        minimum_percent=settings.recovery_min_free_percent,
        recovery_chosen=int(bool(settings.backup_directory)),
        invalid_acoustid_application=int(packaged_application_key_state() == "invalid"),
    )
    path = service.paths.database_path
    with suppress(OSError):
        facts = replace(facts, database_bytes=path.stat().st_size)
    with suppress(*sqlite_library.error_types(OSError)):
        required = DatabaseMaintenanceService(path, path.parent).backup_source_bytes()
        facts = replace(facts, backup_required=required)
    with suppress(OSError):
        usage = disk_usage(path.parent)
        facts = replace(facts, data_free=usage.free, data_total=usage.total)
    with suppress(OSError, OverflowError, ValueError, RecursionError):
        receipt = latest_database_backup(path.parent)
        if receipt is not None:
            facts = replace(
                facts,
                backup_time=int(receipt.completed_at.timestamp()),
                backup_bytes=receipt.size_bytes,
            )

    if service.writer_readiness is not None:
        recovery = service.writer_readiness.document().get("recovery") or {}
        report = (recovery.get("summary") or {}).get("transactions")
        facts = replace(facts, recovery_time=_timestamp(recovery.get("finished_at")))
        if isinstance(report, dict):
            interrupted = sum(
                report.get(key, 0)
                for key in (
                    "file_recovery_required",
                    "lossless_conversions_recovery_required",
                    "frame_trims_unresolved",
                )
            )
            facts = replace(
                facts,
                interrupted=interrupted,
                step_failures=len(report.get("step_failures", ()))
                + len(report.get("file_failures", ())),
            )
    if service._earlier_failure_count is not None:
        earlier = service._earlier_failure_count.document()
        if earlier.get("state") == "done":
            facts = replace(facts, earlier=earlier["total"])
    if settings.plex_enabled:
        # The existing in-memory tracker only. system_status starts remote checks.
        from beatneat.application.plex_health import TRACKER

        cached = TRACKER.snapshot(alert_minutes=settings.plex_outage_alert_minutes)
        if cached.get("state") == "ok":
            facts = replace(facts, plex_answered=_timestamp(cached.get("last_ok_at")))
        elif cached.get("state") == "unavailable":
            facts = replace(facts, plex_failed=_timestamp(cached.get("last_failure_at")))
    return facts, settings.backup_directory


def _drive(path: Path, drives: dict[int, int], role: int) -> int:
    """Keep filesystem identities local. Only the matching role goes to the icon."""
    with suppress(OSError, ValueError):
        device = path.stat().st_dev
        if device:
            return drives.setdefault(device, role)
    return role


def _first_there(path: Path) -> Path | None:
    """The folder, or the closest one above it: the first change makes the recovery folder."""
    if not Path(path.anchor).exists():
        return None
    return next((part for part in (path, *path.parents) if part.exists()), None)


def _recovery(facts: HealthFacts, directory: str, drives: dict[int, int]) -> HealthFacts:
    try:
        path = Path(directory).expanduser()
        if not path.is_absolute() or ".." in path.parts:
            return facts
        there = _first_there(path)
        if there is None:
            return facts
        usage = disk_usage(there)
        if usage.total:
            return replace(
                facts,
                recovery_free=usage.free,
                recovery_total=usage.total,
                recovery_drive=_drive(there, drives, 2),
            )
    except (OSError, ValueError, RuntimeError):
        pass
    return facts


def _folder(path: Path) -> tuple[int, int] | None:
    """Open one saved directory. No recursion, file contents or write probe."""
    if not path.is_absolute() or ".." in path.parts:
        raise OSError("Invalid folder.")
    with os.scandir(path) as entries:
        next(entries, None)
    try:
        usage = disk_usage(path)
    except OSError:
        return None
    return usage.free, usage.total


def _check(facts: HealthFacts, path: Path, drives: dict[int, int]) -> HealthFacts:
    if (
        facts.folders is None
        or facts.checked is None
        or facts.reached is None
        or not 0 <= facts.reached <= facts.checked < facts.folders
    ):
        raise ValueError("No active folder check.")
    reached = facts.reached
    facts = replace(facts, checked=facts.checked + 1)
    try:
        space = _folder(path)
    except (OSError, ValueError):
        return facts
    facts = replace(facts, reached=reached + 1)
    if space is not None:
        free, total = space
        if total and (
            facts.library_free is None
            or facts.library_total is None
            or free * facts.library_total < facts.library_free * total
        ):
            facts = replace(
                facts,
                library_free=free,
                library_total=total,
                music_drive=_drive(path, drives, 3),
            )
    return facts


def read_health(service: AutomationService, gate: Lock, *, folders: bool) -> HealthFacts | None:
    """One observation at a time. An outstanding OS read can finish after the bound."""
    if not gate.acquire(blocking=False):
        return None
    stop = Event()
    latest: HealthFacts | None = None

    def read() -> None:
        nonlocal latest
        try:
            latest, recovery = _saved(service)
            if folders and not stop.is_set():
                from beatneat.db.repositories import RootRepository

                drives: dict[int, int] = {}
                if latest.data_free is not None:
                    _drive(service.paths.database_path.parent, drives, 1)
                if recovery and not stop.is_set():
                    latest = _recovery(latest, recovery, drives)
                if stop.is_set():
                    return
                with service.session_factory() as session:
                    roots = RootRepository(session).list_roots()
                latest = replace(latest, folders=len(roots), checked=0, reached=0)
                for root in roots:
                    if stop.is_set():
                        break
                    latest = _check(latest, root.path, drives)
        except Exception:
            # Only complete numeric observations may leave the process.
            return
        finally:
            gate.release()

    worker = Thread(target=read, name="status-health", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        gate.release()
        return None
    worker.join(timeout=_WAIT)
    stop.set()
    return latest
