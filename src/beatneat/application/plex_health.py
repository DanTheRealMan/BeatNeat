"""Plex health: long outages and failed scheduled database backups (0.7.98, part B).

Example: Plex answered "503 Service Unavailable" for more than six hours while the NAS was fine,
and nothing in BeatNeat said so beyond the refusals of the operations that needed it; and
two of Plex's own scheduled database backups in a row were 0-byte "-tmp" files, found only by
hand.

* :class:`PlexAvailabilityTracker` (one per process, :data:`TRACKER`) hears every Plex request's
  outcome from the client (``plex_integration``): an answer (any HTTP answer but 429/502/503/504)
  ends an outage; "not answering" (a timeout, a refused or reset connection, HTTP 429/502/503/504)
  starts one or extends it. Its state is kept in a small file in the app's data folder on every
  change of state, so an outage that outlives a restart keeps its start. :meth:`snapshot` says
  ``ok``, ``unavailable`` (``long_outage`` after ``plex_outage_alert_minutes``) or ``unknown``,
  with the next steps.
* :func:`check_database_backups` lists Plex's ``Databases`` folder (``plex_database_folder``, as
  this computer reaches it) and judges the scheduled backups (``com.plexapp.plugins.library.db-
  YYYY-MM-DD``): ``failing`` when backups after the last good one are empty or left as ``-tmp``,
  ``stale`` when the last good one is older than ``plex_database_backup_max_age_days``, ``none``,
  ``unreachable``, else ``ok``. Read-only: nothing in the folder is opened for writing.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

_BACKUP: Final = re.compile(
    r"^(?:com\.plexapp\.plugins\.)?library(?P<blobs>\.blobs)?\.db-"
    r"(?P<date>\d{4}-\d{2}-\d{2})(?P<tmp>-tmp)?$",
    re.IGNORECASE,
)
_LIVE_DATABASE: Final = "com.plexapp.plugins.library.db"
_MAX_ENTRIES: Final = 10_000
_STATE_FILE: Final = "plex-health.json"


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _parse(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


@dataclass(slots=True)
class _Availability:
    unavailable_since: datetime | None = None
    last_failure_at: datetime | None = None
    last_cause: str | None = None
    last_message: str | None = None
    failures: int = 0
    last_ok_at: datetime | None = None
    last_outage: dict[str, Any] | None = None


class PlexAvailabilityTracker:
    """Whether Plex answers, from the outcomes of the requests this process sent (see the
    module). Thread-safe; cheap on every request (a lock and a few assignments)."""

    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._state = _Availability()
        self._state_path: Path | None = None

    def configure(self, data_dir: Path | None) -> None:
        """Keep the state in ``data_dir`` (and read what an earlier process left there)."""

        path = None if data_dir is None else data_dir / _STATE_FILE
        state = _Availability()
        if path is not None:
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                document = {}
            if isinstance(document, dict):
                state.unavailable_since = _parse(document.get("unavailable_since"))
                state.last_failure_at = _parse(document.get("last_failure_at"))
                state.last_cause = (
                    str(document["last_cause"]) if document.get("last_cause") else None
                )
                state.failures = int(document.get("failures") or 0)
                state.last_ok_at = _parse(document.get("last_ok_at"))
                outage = document.get("last_outage")
                state.last_outage = outage if isinstance(outage, dict) else None
        with self._lock:
            self._state = state
            self._state_path = path

    def reset(self) -> None:
        with self._lock:
            self._state = _Availability()
            self._state_path = None

    def answered(self) -> None:
        """Plex answered a request."""

        now = self._clock()
        with self._lock:
            state = self._state
            changed = state.unavailable_since is not None
            if changed and state.unavailable_since is not None:
                state.last_outage = {
                    "since": _iso(state.unavailable_since),
                    "until": _iso(now),
                    "minutes": round((now - state.unavailable_since).total_seconds() / 60, 1),
                    "last_cause": state.last_cause,
                    "failures": state.failures,
                }
                state.unavailable_since = None
                state.failures = 0
            first = state.last_ok_at is None
            state.last_ok_at = now
        if changed or first:
            self._save()

    def unavailable(self, cause: str, message: str | None = None) -> None:
        """Plex did not answer a request (a timeout, refused connection, HTTP 503 ...)."""

        now = self._clock()
        with self._lock:
            state = self._state
            started = state.unavailable_since is None
            if started:
                state.unavailable_since = now
            state.failures += 1
            state.last_failure_at = now
            state.last_cause = cause
            state.last_message = None if message is None else message[:300]
        if started:
            self._save()

    def _save(self) -> None:
        with self._lock:
            path = self._state_path
            state = self._state
            document = {
                "unavailable_since": _iso(state.unavailable_since),
                "last_failure_at": _iso(state.last_failure_at),
                "last_cause": state.last_cause,
                "failures": state.failures,
                "last_ok_at": _iso(state.last_ok_at),
                "last_outage": state.last_outage,
            }
        if path is None:
            return
        try:
            if not path.parent.is_dir():
                return
            temporary = path.with_name(path.name + ".tmp")
            with self._save_lock:
                temporary.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
                os.replace(temporary, path)
        except OSError:  # health state is advisory; a full disk never fails a Plex request
            return

    def snapshot(self, *, alert_minutes: int, now: datetime | None = None) -> dict[str, Any]:
        """``ok``, ``unavailable`` (``long_outage`` after ``alert_minutes``) or ``unknown``."""

        moment = now or self._clock()
        with self._lock:
            state = _Availability(
                unavailable_since=self._state.unavailable_since,
                last_failure_at=self._state.last_failure_at,
                last_cause=self._state.last_cause,
                last_message=self._state.last_message,
                failures=self._state.failures,
                last_ok_at=self._state.last_ok_at,
                last_outage=None
                if self._state.last_outage is None
                else dict(self._state.last_outage),
            )
        document: dict[str, Any] = {
            "last_ok_at": _iso(state.last_ok_at),
            "last_failure_at": _iso(state.last_failure_at),
            "last_outage": state.last_outage,
            "alert_minutes": alert_minutes,
        }
        if state.unavailable_since is None:
            known = state.last_ok_at is not None
            return {
                **document,
                "state": "ok" if known else "unknown",
                "long_outage": False,
                "message": (
                    "Plex answers."
                    if known
                    else "No Plex request has been answered or refused by this process yet."
                ),
                "next_steps": [],
            }
        minutes = max(0.0, (moment - state.unavailable_since).total_seconds() / 60)
        long_outage = minutes >= alert_minutes
        cause = state.last_cause or "unknown"
        steps = [
            "Check that Plex Media Server runs and has finished starting (a 503 answer means "
            "it is up but not serving: a long database operation, an update migration or a "
            "stuck start).",
            "Look at Plex's own log (Settings > Troubleshooting, or GET /diagnostics/logs once "
            "it answers) and the NAS's resource monitor.",
            "Restart Plex Media Server if it stays unavailable; BeatNeat's tranche and "
            "duplicates runs paused by the outage resume by themselves when it answers.",
        ]
        return {
            **document,
            "state": "unavailable",
            "long_outage": long_outage,
            "unavailable_since": _iso(state.unavailable_since),
            "minutes": round(minutes, 1),
            "failures": state.failures,
            "last_cause": cause,
            "last_message": state.last_message,
            "message": (
                f"Plex has not answered for {minutes:.0f} minutes (since "
                f"{state.unavailable_since:%Y-%m-%d %H:%M} UTC; last: {cause})."
                if long_outage
                else f"Plex is not answering ({cause}) since "
                f"{state.unavailable_since:%Y-%m-%d %H:%M} UTC."
            ),
            "next_steps": steps if long_outage else steps[:1],
        }


TRACKER: Final = PlexAvailabilityTracker()


def observe_answered() -> None:
    TRACKER.answered()


def observe_unavailable(cause: str, message: str | None = None) -> None:
    TRACKER.unavailable(cause, message)


@dataclass(frozen=True, slots=True)
class _Backup:
    name: str
    day: date
    blobs: bool
    tmp: bool
    size: int

    @property
    def good(self) -> bool:
        return not self.tmp and self.size > 0


def check_database_backups(
    folder: Path, *, max_age_days: int, today: date | None = None
) -> dict[str, Any]:
    """Plex's scheduled database backups in ``folder`` (see the module); read-only."""

    day = today or datetime.now(UTC).date()
    try:
        with os.scandir(folder) as iterator:
            entries = []
            for index, entry in enumerate(iterator):
                if index >= _MAX_ENTRIES:
                    break
                entries.append(entry)
            backups: list[_Backup] = []
            live: int | None = None
            for entry in entries:
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if entry.name.casefold() == _LIVE_DATABASE:
                        live = entry.stat(follow_symlinks=False).st_size
                        continue
                    match = _BACKUP.match(entry.name)
                    if match is None:
                        continue
                    backups.append(
                        _Backup(
                            name=entry.name,
                            day=date.fromisoformat(match["date"]),
                            blobs=bool(match["blobs"]),
                            tmp=bool(match["tmp"]),
                            size=entry.stat(follow_symlinks=False).st_size,
                        )
                    )
                except (OSError, ValueError):
                    continue
    except OSError as error:
        return {
            "status": "unreachable",
            "folder": str(folder),
            "message": f"Plex's database folder could not be read: {error}"[:300],
            "next_steps": [
                (
                    "Check the Plex database folder setting. It should point to Plex's "
                    "'Plug-in Support\\Databases' folder as this computer reaches it. Check "
                    "that the NAS answers."
                )
            ],
        }
    library = sorted((item for item in backups if not item.blobs), key=lambda item: item.day)
    good = [item for item in library if item.good]
    newest_good = good[-1] if good else None
    failed = [
        item
        for item in library
        if not item.good and (newest_good is None or item.day > newest_good.day)
    ]
    age = None if newest_good is None else (day - newest_good.day).days
    document: dict[str, Any] = {
        "folder": str(folder),
        "live_database_bytes": live,
        "backups": [
            {
                "name": item.name,
                "date": item.day.isoformat(),
                "bytes": item.size,
                "good": item.good,
                "kind": "blobs" if item.blobs else "library",
            }
            for item in sorted(backups, key=lambda item: (item.day, item.blobs), reverse=True)[:20]
        ],
        "last_good": None if newest_good is None else newest_good.day.isoformat(),
        "last_good_age_days": age,
        "failed_since_last_good": [item.day.isoformat() for item in failed],
        "max_age_days": max_age_days,
    }
    steps: list[str] = []
    if failed:
        listed = " and ".join(item.day.isoformat() for item in failed[-4:])
        status = "failing"
        message = (
            f"Plex's scheduled database backups of {listed} failed (empty or left as '-tmp')"
            + (
                f"; the last good backup is {newest_good.day.isoformat()} ({age} days old)."
                if newest_good is not None and age is not None
                else "; no good backup is left."
            )
        )
        steps = [
            "Check the free space of the volume that holds Plex's data (a backup needs about "
            "the size of the live database) and Plex's log around the backup time (the Butler "
            "task 'Backup database every three days').",
            "Run Plex's database backup again (Settings > Scheduled Tasks) once the cause is "
            "fixed, and confirm a new backup has the live database's size.",
        ]
        if newest_good is not None:
            steps.append(
                f"Copy the {newest_good.day.isoformat()} backup somewhere safe until a new one "
                "succeeds (Plex removes the oldest backups as it makes new ones)."
            )
    elif newest_good is None:
        status = "none"
        message = "Plex's database folder holds no scheduled backup."
        steps = [
            "Turn on Plex's 'Backup database every three days' (Settings > Scheduled Tasks).",
        ]
    elif age is not None and age > max_age_days:
        status = "stale"
        message = (
            f"Plex's newest database backup is {newest_good.day.isoformat()}, {age} days old "
            f"(more than {max_age_days})."
        )
        steps = [
            "Check that Plex's scheduled tasks run (Settings > Scheduled Tasks: the maintenance "
            "window and 'Backup database every three days').",
        ]
    else:
        status = "ok"
        message = (
            f"Plex's newest database backup is {newest_good.day.isoformat()} ({age} day(s) old)."
        )
    return {**document, "status": status, "message": message, "next_steps": steps}


def backup_check_due(last: datetime | None, minutes: int, now: datetime | None = None) -> bool:
    moment = now or datetime.now(UTC)
    return last is None or moment - last >= timedelta(minutes=max(1, minutes))


__all__ = [
    "TRACKER",
    "PlexAvailabilityTracker",
    "backup_check_due",
    "check_database_backups",
    "observe_answered",
    "observe_unavailable",
]
