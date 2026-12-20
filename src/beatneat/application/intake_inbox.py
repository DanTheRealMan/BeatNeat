"""Scope and eligibility for the intake inbox."""

from __future__ import annotations

import os
import stat
import time
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Final

from beatneat.application.library_history import path_key
from beatneat.application.manifest_schedule import Decision, ScheduleSettings, decide
from beatneat.application.parallel_work import read_lanes
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import CancellationToken, discover_media_entries

SETTLE_NS: Final = 5 * 60 * 1_000_000_000


@lru_cache(maxsize=64)
def _manual_lane_paths(roots: tuple[str | Path, ...]) -> tuple[Path, ...]:
    return tuple(Path(path_key(str(Path(root)))) for root in roots)


def is_manual_lane(folder: str | Path, roots: Sequence[str | Path]) -> bool:
    """Whether ``folder`` is one of the saved Intake folders (``roots``) or under one: a folder
    managed by hand. With none saved, no folder is held back for hand management."""

    if not roots:
        return False
    # Native Path also gives a UNC share root its trailing separator for drive mapping.
    path = Path(path_key(str(Path(folder))))
    return any(path.is_relative_to(root) for root in _manual_lane_paths(tuple(roots)))


def intake_scope_warning(settings: UserSettings, library_roots: Iterable[Path]) -> str | None:
    roots = settings.intake_folders
    if not roots:
        return None
    paths = tuple(Path(root) for root in roots)
    if any(path.anchor and len(path.parts) == 1 for path in paths):
        return (
            "Intake folders includes a drive root or network share root. "
            "The whole drive or share will be managed by hand."
        )
    plex_root = settings.plex_windows_root if settings.plex_enabled else None
    if (plex_root and is_manual_lane(plex_root, roots)) or any(
        is_manual_lane(root, roots) for root in library_roots
    ):
        return (
            "Intake folders covers a library root. "
            "The whole library under that root will be managed by hand."
        )
    return None


def saved_intake_folders(factory: SessionFactory) -> tuple[str, ...]:
    """Read the saved protection at a write boundary, independently of a batch snapshot."""

    with factory() as session:
        return tuple(UserSettingsRepository(session).load().intake_folders)


def intake_schedule(settings: UserSettings) -> ScheduleSettings:
    """Use the manifest check's missed-slot policy and the inbox's clock."""
    return ScheduleSettings(
        schedule=settings.intake_check_schedule if settings.intake_folders else "off",
        time=settings.intake_check_time,
    )


def decide_intake(
    schedule: ScheduleSettings,
    last_handled: datetime | None,
    now: datetime,
    *,
    started_at: datetime | None = None,
) -> Decision:
    if schedule.schedule != "at_start":
        return decide(schedule, last_handled, now, started_at=started_at)
    start = started_at or now
    due = last_handled is None or last_handled < start
    return Decision(due, start if due else None, None, "startup" if due else "waiting")


@dataclass(frozen=True, slots=True)
class IntakeFile:
    path: Path
    size_bytes: int
    modified_time_ns: int


def settled_file(
    path: Path, now_ns: int, listed: os.stat_result | None = None
) -> IntakeFile | None:
    try:
        facts = path.lstat() if listed is None else listed
    except OSError:
        return None
    if not stat.S_ISREG(facts.st_mode):
        return None
    # A transfer can preserve an old modification time even while it is still writing.
    latest = max(facts.st_mtime_ns, getattr(facts, "st_birthtime_ns", facts.st_ctime_ns))
    if now_ns - latest < SETTLE_NS:
        return None
    return IntakeFile(path, facts.st_size, facts.st_mtime_ns)


def discover_intake_files(
    settings: UserSettings,
    *,
    now_ns: int | None = None,
    cancellation: CancellationToken | None = None,
) -> Iterator[IntakeFile]:
    """Count settled, supported media in the configured inboxes, without inspecting tags."""
    clock = time.time_ns() if now_ns is None else now_ns
    scope = OperationScope(
        roots=tuple(ScanRoot(Path(folder), recursive=True) for folder in settings.intake_folders)
    )
    for path, listed in discover_media_entries(
        scope,
        cancellation_token=cancellation,
        listing_lanes=read_lanes(settings),
        include_hidden_folders=settings.scan_hidden_folders,
        follow_junctions=False,
    ):
        if (found := settled_file(path, clock, listed)) is not None:
            yield found
