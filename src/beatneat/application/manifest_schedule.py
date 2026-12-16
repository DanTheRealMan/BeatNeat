"""When the Library manifest check runs on its own (0.8.37 part QX).

Run the incremental manifest check on a configurable schedule, weekly by default.

* ``library_manifest_check_schedule``: ``weekly`` (the default), ``daily`` or ``off``;
* ``library_manifest_check_day``: the day of a weekly check (``sunday`` by default);
* ``library_manifest_check_time``: the local time it starts (``03:00`` by default);
* ``library_manifest_check_missed``: a scheduled time the computer missed (the server was not
  running then) runs at the first scheduled time of day after startup (``next_clock``, the
  default), waits for the next regular slot (``next_time``), or runs soon after startup
  (``after_start``).

**Who runs it.** The API server (``beatneat automation api``) runs a :class:`ManifestCheckMonitor`
beside its update checks: once a minute it decides, and a due check is submitted as an operation
run of ``library.manifest.check`` (transport ``schedule``), so it has Pause, Stop and Continue,
its progress against the counted files and an estimated time left like every run. A draining
server defers it; a check already running is never started twice.

**State.** The scheduled time last handled (run, or skipped as missed), the run it started and
the outcome are kept in ``manifest-check-state.json`` in the data folder, written atomically, so a
restart never runs the same scheduled check twice. A scheduled time is due from that time until
two hours after it (``GRACE``); later it counts as missed.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

STATE_FILE_NAME: Final = "manifest-check-state.json"
STATE_FORMAT: Final = "mp3-cleaner-manifest-check-state-v1"
MAXIMUM_STATE_BYTES: Final = 65_536
DAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SCHEDULES: Final = ("weekly", "daily", "off")
GRACE: Final = timedelta(hours=2)
# A missed check under after_start waits this long after the server starts.
START_DELAY: Final = timedelta(minutes=10)
POLL_SECONDS: Final = 60.0


@dataclass(frozen=True, slots=True)
class ScheduleSettings:
    schedule: str = "weekly"
    day: str = "sunday"
    time: str = "03:00"
    missed: str = "next_clock"

    @classmethod
    def of(cls, settings: Any) -> ScheduleSettings:
        return cls(
            schedule=str(getattr(settings, "library_manifest_check_schedule", "weekly")),
            day=str(getattr(settings, "library_manifest_check_day", "sunday")),
            time=str(getattr(settings, "library_manifest_check_time", "03:00")),
            missed=str(getattr(settings, "library_manifest_check_missed", "next_clock")),
        )

    def clock(self) -> tuple[int, int]:
        hour, _, minute = self.time.partition(":")
        return max(0, min(23, int(hour))), max(0, min(59, int(minute)))


def latest_moment(settings: ScheduleSettings, now: datetime) -> datetime | None:
    """The newest scheduled time at or before ``now`` (local, ``now``'s time zone)."""

    if settings.schedule not in {"weekly", "daily", "hourly"}:
        return None
    hour, minute = settings.clock()
    if settings.schedule == "hourly":
        moment = now.replace(minute=minute, second=0, microsecond=0)
        return moment if moment <= now else moment - timedelta(hours=1)
    moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if settings.schedule == "daily":
        return moment if moment <= now else moment - timedelta(days=1)
    wanted = DAYS.index(settings.day) if settings.day in DAYS else 6
    moment -= timedelta(days=(moment.weekday() - wanted) % 7)
    return moment if moment <= now else moment - timedelta(days=7)


def next_moment(settings: ScheduleSettings, now: datetime) -> datetime | None:
    """The first scheduled time after ``now``."""

    latest = latest_moment(settings, now)
    if latest is None:
        return None
    if settings.schedule == "hourly":
        return latest + timedelta(hours=1)
    return latest + timedelta(days=1 if settings.schedule == "daily" else 7)


@dataclass(frozen=True, slots=True)
class Decision:
    """One decision: whether a check is due, which scheduled time it is for, and why."""

    due: bool
    scheduled_for: datetime | None
    next_at: datetime | None
    reason: str
    skip: bool = False


def decide(
    settings: ScheduleSettings,
    last_handled: datetime | None,
    now: datetime,
    *,
    started_at: datetime | None = None,
) -> Decision:
    """Whether a scheduled check is due now (see the module)."""

    latest = latest_moment(settings, now)
    following = next_moment(settings, now)
    if latest is None:
        return Decision(False, None, None, "off")
    # A handled slot identifies a local date and time even if the UTC offset has since changed.
    if last_handled is not None and last_handled.replace(tzinfo=None) >= latest.replace(
        tzinfo=None
    ):
        return Decision(False, None, following, "waiting")
    restart = None if started_at is None else started_at.replace(tzinfo=now.tzinfo)
    if (
        settings.missed == "next_clock"
        and restart is not None
        and last_handled is not None
        and latest < restart
    ):
        catchup = next_moment(
            replace(settings, schedule="hourly" if settings.schedule == "hourly" else "daily"),
            restart,
        )
        if catchup is not None and now < catchup:
            return Decision(False, latest, catchup, "waiting_for_time_of_day")
        return Decision(True, latest, following, "missed_at_time_of_day")
    late = now - latest
    if last_handled is None and late > GRACE:
        # Never handled: the newest time is the baseline (a new install never starts a check
        # at once, unless missed checks run after the start).
        if settings.missed == "after_start":
            return _after_start(latest, following, now, started_at)
        return Decision(False, latest, following, "baseline", skip=True)
    if late <= GRACE:
        return Decision(True, latest, following, "scheduled")
    if settings.missed == "after_start":
        return _after_start(latest, following, now, started_at)
    return Decision(False, latest, following, "missed", skip=True)


def _after_start(
    latest: datetime, following: datetime | None, now: datetime, started_at: datetime | None
) -> Decision:
    if started_at is not None and now - started_at < START_DELAY:
        return Decision(False, None, started_at + START_DELAY, "after_start_delay")
    return Decision(True, latest, following, "missed_after_start")


class ManifestCheckStateStore:
    """The schedule's small state file (atomic writes; a broken file means "never")."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        with self._lock:
            try:
                if self.path.stat().st_size > MAXIMUM_STATE_BYTES:
                    return {}
                document = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        if not isinstance(document, dict) or document.get("format") != STATE_FORMAT:
            return {}
        return document

    def last_handled(self) -> datetime | None:
        value = self.load().get("last_handled")
        if not isinstance(value, str):
            return None
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None

    def record(self, **values: Any) -> dict[str, Any]:
        with self._lock:
            document: dict[str, Any] = {}
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("format") == STATE_FORMAT:
                    document = loaded
            except (OSError, ValueError):
                document = {}
            document.update(
                {key: _jsonable(value) for key, value in values.items()}, format=STATE_FORMAT
            )
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staging = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            staging.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
            os.replace(staging, self.path)
            return document


def _jsonable(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


def status_document(
    settings: ScheduleSettings,
    store: ManifestCheckStateStore,
    now: datetime,
    *,
    started_at: datetime | None = None,
) -> dict[str, Any]:
    """The schedule as the operation and the desktop show it."""

    state = store.load()
    decision = decide(settings, store.last_handled(), now, started_at=started_at)
    following = decision.next_at
    return {
        "schedule": settings.schedule,
        "day": settings.day,
        "time": settings.time,
        "missed": settings.missed,
        "next_check_at": None if following is None else following.isoformat(),
        "last_handled": state.get("last_handled"),
        "last_run_id": state.get("last_run_id"),
        "last_outcome": state.get("last_outcome"),
        "runs_in": "the API server (beatneat automation api)",
    }


class ManifestCheckMonitor:
    """Decide once a minute on a daemon thread (the API server) and submit due checks.

    ``submit`` starts the run and returns its id (None: not started, for example a check is
    already running); ``paused`` (a draining server) defers a due check."""

    def __init__(
        self,
        *,
        read_settings: Callable[[], ScheduleSettings],
        store: ManifestCheckStateStore,
        submit: Callable[[datetime], str | None],
        decide_slot: Callable[..., Decision] = decide,
        label: str = "Library manifest check",
        thread_name: str = "mp3-cleaner-manifest-check",
        paused: Callable[[], bool] = lambda: False,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        poll_seconds: float = POLL_SECONDS,
        first_delay_seconds: float = 0.0,
        report: Callable[[str], None] | None = None,
    ) -> None:
        self._read_settings = read_settings
        self._store = store
        self._submit = submit
        self._decide_slot = decide_slot
        self._label = label
        self._thread_name = thread_name
        self._paused = paused
        self._now = now
        self._poll = max(1.0, float(poll_seconds))
        self._first_delay = max(0.0, float(first_delay_seconds))
        self._report = report
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.started_at: datetime | None = None
        self.last_decision: Decision | None = None
        self.checks_started = 0

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        if self._thread is not None:
            return
        self.started_at = self._now()
        self._thread = threading.Thread(target=self._loop, name=self._thread_name, daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> bool:
        self._stop.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    def step(self) -> Decision | None:
        """Decide once (and submit a due check)."""

        if self._stop.is_set():
            return None
        try:
            settings = self._read_settings()
        except Exception:
            return None
        now = self._now()
        if self.started_at is None:
            self.started_at = now
        decision = self._decide_slot(
            settings, self._store.last_handled(), now, started_at=self.started_at
        )
        self.last_decision = decision
        if decision.skip and decision.scheduled_for is not None:
            self._store.record(
                last_handled=decision.scheduled_for, last_outcome=decision.reason, last_run_id=None
            )
            return decision
        if not decision.due or decision.scheduled_for is None:
            return decision
        if self._paused():
            return Decision(False, decision.scheduled_for, decision.next_at, "deferred_draining")
        try:
            run_id = self._submit(decision.scheduled_for)
        except Exception as error:
            self._say(f"scheduled {self._label} not started [{type(error).__name__}]")
            return Decision(False, decision.scheduled_for, decision.next_at, "submit_failed")
        if run_id is None:
            return Decision(False, decision.scheduled_for, decision.next_at, "busy")
        self.checks_started += 1
        self._store.record(
            last_handled=decision.scheduled_for,
            last_outcome="started",
            last_run_id=run_id,
            last_started_at=now,
        )
        self._say(f"scheduled {self._label} started (run {run_id[:8]})")
        return decision

    def status(self) -> dict[str, Any]:
        decision = self.last_decision
        return {
            "running": self.running,
            "checks_started": self.checks_started,
            "last_decision": None if decision is None else decision.reason,
        }

    def _loop(self) -> None:
        if self._first_delay > 0 and self._stop.wait(self._first_delay):
            return
        while not self._stop.is_set():
            with contextlib.suppress(Exception):  # never let the thread die silently
                self.step()
            if self._stop.wait(self._poll):
                return

    def _say(self, message: str) -> None:
        if self._report is not None:
            with contextlib.suppress(Exception):
                self._report(message)


def describe(settings: Mapping[str, Any] | Any) -> str:
    """The schedule in words ("Weekly on Sunday at 03:00", "Off")."""

    values = ScheduleSettings.of(settings)
    if values.schedule == "off":
        return "Off"
    if values.schedule == "daily":
        return f"Daily at {values.time}"
    return f"Weekly on {values.day.capitalize()} at {values.time}"


__all__ = [
    "DAYS",
    "GRACE",
    "POLL_SECONDS",
    "SCHEDULES",
    "START_DELAY",
    "STATE_FILE_NAME",
    "Decision",
    "ManifestCheckMonitor",
    "ManifestCheckStateStore",
    "ScheduleSettings",
    "decide",
    "describe",
    "latest_moment",
    "next_moment",
    "status_document",
]
