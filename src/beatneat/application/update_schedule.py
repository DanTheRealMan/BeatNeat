"""Scheduled update checks (0.7.72): when a check is due, the shared state, the server scheduler.

Update checks run when necessary or on a schedule, not just when clicked. Setting
``update_check_schedule`` decides when BeatNeat checks on its
own: ``on_request`` (0.7.71: only the explicit click, ``beatneat update-check`` and
``system.update_check``), ``startup`` (once at each start of the desktop or the API server),
``daily`` (the default: at start when the last completed check is older than 24 hours, then
every 24 hours while running) or ``weekly`` (the same with seven days).

**State.** The last attempt, the last completed check and its result, and the consecutive
failures are kept per release channel (``update_check_releases``) in one small JSON file in the
application's data folder (``update-check-state.json``), written atomically (a temporary file in
the same folder, then ``os.replace``). Every process of the user shares it, so a check the
desktop completed is not repeated by the API server (or after a restart), and no database
write (and so no writer lease) is needed. A missing, oversized or unreadable file means "never
checked" and is replaced by the next write; a result whose links are not the project's exact
release-page and installer forms is dropped on load (never trusted from disk). A process
keeps what it recorded in memory as well, so a failed write can never make it check again at
once.

**When.** :func:`plan_next_check` gives the next due time: the last completed check plus the
interval; never checked, at start; ``startup``, at this start unless a check completed since.
A failed check is retried after a bounded backoff (15 minutes, doubling per consecutive
failure, at most 6 hours) and never before the regular due time; a process never starts two
scheduled checks within a minute. Safe Mode (desktop) and a draining server start none; the
desktop also waits while a job or a maintenance action runs (retry in 5 minutes).

**Privacy.** The BeatNeat release check contacts only GitHub's API (``api.github.com``)
and never downloads or installs a BeatNeat release. SQLite has a separate check on the same
schedule. A source installation can update SQLite automatically. Neither check sends library
data or depends on Network privacy (``online_lookup_enabled``).

**GitHub token (part C).** With ``github_credential_ref`` set, every check sends the token behind
it to ``api.github.com`` (``update_check.resolve_github_token``); a recorded result says whether
it was sent (``authenticated``), never the token. A completed check whose ``authenticated``
differs from the current configuration (a token was added or removed) no longer counts, so the
next scheduled decision checks at once (``token_changed``).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Literal, Protocol, cast
from uuid import uuid4

from beatneat import __version__
from beatneat.application.update_check import (
    INSTALLER_URL_PREFIX,
    NEWER_RELEASE_STATUSES,
    RELEASE_CHANNELS,
    RELEASE_PAGE_PREFIX,
    UPDATE_CHECK_ERROR_KINDS,
    UPDATE_STATUSES,
    UpdateCheckError,
    UpdateCheckResult,
    UpdateReleaseChannel,
    parse_release_version,
)
from beatneat.db.saved_settings import read_saved_settings_document
from beatneat.providers.http import (
    ProviderHttpError,
    ProviderResponseError,
    provider_http_error_summary,
)

type UpdateCheckSchedule = Literal["on_request", "startup", "daily", "weekly"]
type UpdateCheckTrigger = Literal["scheduled", "manual"]

UPDATE_CHECK_SCHEDULES: Final[tuple[UpdateCheckSchedule, ...]] = (
    "on_request",
    "startup",
    "daily",
    "weekly",
)
SCHEDULE_INTERVALS: Final[Mapping[str, timedelta]] = {
    "daily": timedelta(hours=24),
    "weekly": timedelta(days=7),
}
# A failed check is retried after 15 minutes, doubling per consecutive failure, at most 6 hours.
RETRY_FIRST: Final = timedelta(minutes=15)
RETRY_MAXIMUM: Final = timedelta(hours=6)
# The desktop waits this long while a job or a maintenance action runs; a draining server too.
BUSY_RETRY: Final = timedelta(minutes=5)
# One process never starts two scheduled checks closer together than this.
MINIMUM_GAP: Final = timedelta(minutes=1)
# The server scheduler re-reads the settings at least this often while nothing is due.
IDLE_RECHECK: Final = timedelta(minutes=15)
STATE_FILE_NAME: Final = "update-check-state.json"
STATE_FORMAT: Final = "mp3-cleaner-update-check-state-v1"
MAXIMUM_STATE_BYTES: Final = 65_536
_MAXIMUM_TEXT: Final = 1_000
_MAXIMUM_FAILURES: Final = 1_000_000
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
NETWORK_NOTE: Final = (
    "The BeatNeat version check contacts only GitHub's API (api.github.com). An optional GitHub "
    "token is sent only to api.github.com. BeatNeat announces new versions without downloading "
    "them. SQLite has a separate check on the same schedule. A source installation can update "
    "SQLite automatically. Neither check sends library data. Use Update checks "
    "(not Network privacy) to change the schedule for both."
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def retry_delay(failures: int) -> timedelta:
    """The wait after ``failures`` consecutive failed checks: 15 min doubling, at most 6 h."""

    if failures < 1:
        return timedelta(0)
    return min(RETRY_FIRST * (1 << min(failures - 1, 16)), RETRY_MAXIMUM)


def failure_kind(error: BaseException) -> str:
    """A short, body-free description of a failed check (never a URL, header or message).

    0.7.72 part C: an :class:`UpdateCheckError` (a refused token, a rate limit, a token that
    cannot be read) gives its fixed sentence and ``[kind]``; it never contains the token.
    """

    if isinstance(error, UpdateCheckError):
        return f"{error} [{error.kind}]"
    if isinstance(error, ProviderHttpError):
        return provider_http_error_summary("GitHub", "update check", error)
    if isinstance(error, ProviderResponseError):
        return "GitHub update check returned an invalid response [response]"
    if isinstance(error, ValueError):
        return "GitHub update check returned an invalid release version or document [response]"
    if isinstance(error, OSError):
        return "GitHub update check failed with a network or file error [network]"
    return f"GitHub update check failed [{type(error).__name__}]"


def failure_cause(failure: str | None) -> str | None:
    """The sentence of a failure the user can act on (part C: a refused token, a rate limit, a
    token that cannot be read), without its ``[kind]``; None for any other failure."""

    if not failure:
        return None
    text, separator, tail = failure.rpartition(" [")
    if not separator or not tail.endswith("]") or tail[:-1] not in UPDATE_CHECK_ERROR_KINDS:
        return None
    return text


# --- state -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChannelRecord:
    """What is known about one release channel's checks."""

    attempted_at: datetime | None = None
    # The last completed check (whatever it found) and how it was started.
    checked_at: datetime | None = None
    trigger: str | None = None
    result: UpdateCheckResult | None = None
    # Consecutive failures since the last completed check, the last one and its kind.
    failures: int = 0
    failed_at: datetime | None = None
    failure: str | None = None


@dataclass(frozen=True, slots=True)
class UpdateCheckState:
    channels: Mapping[str, ChannelRecord] = field(default_factory=dict)
    # "missing" (no file yet), "unreadable" (replaced at the next write) or None.
    problem: str | None = None

    def record(self, channel: str) -> ChannelRecord:
        return self.channels.get(channel, ChannelRecord())


class UpdateCheckStateStore:
    """The shared state file; ``path`` None keeps the state in memory only (tests, no folder)."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._memory: dict[str, ChannelRecord] = {}
        self.last_write_error: str | None = None

    def load(self) -> UpdateCheckState:
        with self._lock:
            return self._load_locked()

    def record_success(
        self,
        channel: UpdateReleaseChannel,
        result: UpdateCheckResult,
        *,
        at: datetime,
        trigger: UpdateCheckTrigger,
    ) -> UpdateCheckState:
        """A completed check (whatever it found): failures reset."""

        record = ChannelRecord(
            attempted_at=at, checked_at=at, trigger=trigger, result=result, failures=0
        )
        return self._store(channel, lambda _previous: record)

    def record_failure(
        self, channel: UpdateReleaseChannel, failure: str, *, at: datetime
    ) -> UpdateCheckState:
        """A failed check: the last completed check and its result stay."""

        def updated(previous: ChannelRecord) -> ChannelRecord:
            return replace(
                previous,
                attempted_at=at,
                failures=min(previous.failures + 1, _MAXIMUM_FAILURES),
                failed_at=at,
                failure=failure[:_MAXIMUM_TEXT],
            )

        return self._store(channel, updated)

    def _store(
        self, channel: str, update: Callable[[ChannelRecord], ChannelRecord]
    ) -> UpdateCheckState:
        with self._lock:
            state = self._load_locked()
            record = update(state.record(channel))
            channels = {**state.channels, channel: record}
            self._memory[channel] = record
            if self.path is not None:
                try:
                    _atomic_write(self.path, _state_document(channels))
                except OSError as exc:
                    self.last_write_error = type(exc).__name__
                else:
                    self.last_write_error = None
            return UpdateCheckState(channels=channels)

    def _load_locked(self) -> UpdateCheckState:
        stored, problem = ({}, "missing") if self.path is None else _read_state(self.path)
        channels = dict(stored)
        for channel, record in self._memory.items():
            channels[channel] = _newer(channels.get(channel), record)
        if self.path is None:
            problem = None if channels else "missing"
        return UpdateCheckState(channels=channels, problem=problem)


def _newer(stored: ChannelRecord | None, remembered: ChannelRecord) -> ChannelRecord:
    """The later of two records of one channel (another process may have written since)."""

    if stored is None:
        return remembered
    stored_at = stored.attempted_at or datetime.min.replace(tzinfo=UTC)
    remembered_at = remembered.attempted_at or datetime.min.replace(tzinfo=UTC)
    return stored if stored_at >= remembered_at else remembered


def _atomic_write(path: Path, document: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    encoded = payload.encode("utf-8")
    if len(encoded) > MAXIMUM_STATE_BYTES:
        raise OSError("The update check state exceeded its size limit.")
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def _state_document(channels: Mapping[str, ChannelRecord]) -> dict[str, object]:
    return {
        "format": STATE_FORMAT,
        "written_by": __version__,
        "channels": {
            channel: _record_document(record) for channel, record in sorted(channels.items())
        },
    }


def _record_document(record: ChannelRecord) -> dict[str, object]:
    return {
        "attempted_at": _iso(record.attempted_at),
        "checked_at": _iso(record.checked_at),
        "trigger": record.trigger,
        "result": None if record.result is None else result_document(record.result),
        "failures": record.failures,
        "failed_at": _iso(record.failed_at),
        "failure": record.failure,
    }


def result_document(result: UpdateCheckResult) -> dict[str, object]:
    return {
        "status": result.status,
        "current_version": result.current_version,
        "latest_version": result.latest_version,
        "release_url": result.release_url,
        "installer_url": result.installer_url,
        "installer_sha256": result.installer_sha256,
        "attested": result.attested,
        "summary": result.summary,
        "prerelease": result.prerelease,
        "channel": result.channel,
        "authenticated": result.authenticated,
    }


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _read_state(path: Path) -> tuple[dict[str, ChannelRecord], str | None]:
    try:
        if path.is_symlink():
            return {}, "unreadable"
        size = path.stat().st_size
    except FileNotFoundError:
        return {}, "missing"
    except OSError:
        return {}, "unreadable"
    if not 1 <= size <= MAXIMUM_STATE_BYTES:
        return {}, "unreadable"
    try:
        document = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}, "unreadable"
    if not isinstance(document, dict) or document.get("format") != STATE_FORMAT:
        return {}, "unreadable"
    channels = document.get("channels")
    if not isinstance(channels, dict):
        return {}, "unreadable"
    records: dict[str, ChannelRecord] = {}
    problem: str | None = None
    for channel, value in channels.items():
        if channel not in RELEASE_CHANNELS or not isinstance(value, dict):
            problem = "unreadable"
            continue
        record, valid = _parse_record(value)
        records[channel] = record
        if not valid:
            problem = "unreadable"
    return records, problem


def _parse_record(value: Mapping[str, object]) -> tuple[ChannelRecord, bool]:
    valid = True
    times: dict[str, datetime | None] = {}
    for name in ("attempted_at", "checked_at", "failed_at"):
        parsed = _parse_time(value.get(name))
        if parsed is False:
            valid = False
            parsed = None
        times[name] = parsed
    trigger = value.get("trigger")
    if trigger not in {None, "scheduled", "manual"}:
        valid = False
        trigger = None
    failures = value.get("failures")
    if (
        isinstance(failures, bool)
        or not isinstance(failures, int)
        or not 0 <= failures <= _MAXIMUM_FAILURES
    ):
        valid = False
        failures = 0
    failure = value.get("failure")
    if failure is not None and (not isinstance(failure, str) or len(failure) > _MAXIMUM_TEXT):
        valid = False
        failure = None
    result = None
    raw = value.get("result")
    if raw is not None:
        result = parse_result_document(raw)
        if result is None:
            valid = False
    checked_at = times["checked_at"] if result is not None else None
    return (
        ChannelRecord(
            attempted_at=times["attempted_at"],
            checked_at=checked_at,
            trigger=trigger if checked_at is not None else None,
            result=result,
            failures=failures,
            failed_at=times["failed_at"],
            failure=failure,
        ),
        valid,
    )


def _parse_time(value: object) -> datetime | Literal[False] | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 64:
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    if parsed.tzinfo is None:
        return False
    return parsed.astimezone(UTC)


def parse_result_document(value: object) -> UpdateCheckResult | None:
    """A stored result, or None when any field is not what a check could have produced.

    Links are re-checked against the project's exact release-page and installer forms, so a
    state file edited by hand can never make the desktop open another page.
    """

    if not isinstance(value, dict):
        return None
    status = value.get("status")
    current = value.get("current_version")
    latest = value.get("latest_version")
    release_url = value.get("release_url")
    installer_url = value.get("installer_url")
    installer_sha256 = value.get("installer_sha256")
    attested = value.get("attested")
    summary = value.get("summary")
    prerelease = value.get("prerelease")
    channel = value.get("channel")
    # 0.7.72 part C; a result part A recorded has no such field (an anonymous check).
    authenticated = value.get("authenticated", False)
    if (
        status not in UPDATE_STATUSES
        or not isinstance(current, str)
        or not _is_version(current)
        or (latest is not None and (not isinstance(latest, str) or not _is_version(latest)))
        or not isinstance(attested, bool)
        or not isinstance(prerelease, bool)
        or not isinstance(authenticated, bool)
        or not isinstance(summary, str)
        or len(summary) > _MAXIMUM_TEXT
        or channel not in RELEASE_CHANNELS
    ):
        return None
    tags = () if latest is None else (f"v{latest}", str(latest))
    if release_url is not None and release_url not in {RELEASE_PAGE_PREFIX + tag for tag in tags}:
        return None
    if status in NEWER_RELEASE_STATUSES and release_url is None:
        return None
    if installer_url is not None or installer_sha256 is not None or attested:
        expected = {f"{INSTALLER_URL_PREFIX}{tag}/beatneat-{latest}-setup.exe" for tag in tags}
        if (
            status != "update_available"
            or installer_url not in expected
            or not isinstance(installer_sha256, str)
            or _SHA256_HEX.fullmatch(installer_sha256) is None
            or attested is not True
        ):
            return None
    elif status == "update_available":
        return None
    return UpdateCheckResult(
        status=cast(str, status),
        current_version=current,
        latest_version=latest,
        release_url=cast(str | None, release_url),
        installer_url=cast(str | None, installer_url),
        installer_sha256=installer_sha256,
        attested=attested,
        summary=summary,
        prerelease=prerelease,
        channel=cast(str, channel),
        authenticated=authenticated,
    )


def _is_version(value: str) -> bool:
    try:
        parse_release_version(value)
    except ValueError:
        return False
    return True


def newer_than_running(result: UpdateCheckResult | None, running: str = __version__) -> bool:
    """Whether ``result`` names a release newer than the running version (after an upgrade,
    an older "update available" is no longer news)."""

    if result is None or result.status not in NEWER_RELEASE_STATUSES:
        return False
    if result.latest_version is None:
        return False
    try:
        return parse_release_version(result.latest_version) > parse_release_version(running)
    except ValueError:
        return False


# --- when ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UpdateCheckPlan:
    """When the next scheduled check is due (``None``: none is) and why."""

    due_at: datetime | None
    # on_request, never_checked, interval, retry_after_failure, startup, startup_done,
    # at_next_start, token_changed (0.7.72 part C)
    reason: str


def plan_next_check(
    schedule: str,
    channel: str,
    state: UpdateCheckState,
    *,
    started_at: datetime | None,
    now: datetime,
    authenticated: bool | None = None,
) -> UpdateCheckPlan:
    """The next scheduled check of ``channel`` under ``schedule`` (pure; tested with a fake
    clock). ``started_at`` is when this process's scheduler started (None: no scheduler here).
    Times recorded in the future (a clock set back) count as now.

    ``authenticated`` (0.7.72 part C): whether a GitHub token is configured now (None: not
    considered). A completed check made the other way (a token added or removed since) does not
    count, so a check is due at once (``token_changed``); the failure backoff still applies."""

    if schedule not in SCHEDULE_INTERVALS and schedule != "startup":
        return UpdateCheckPlan(None, "on_request")
    record = state.record(channel)
    stale = (
        authenticated is not None
        and record.result is not None
        and record.result.authenticated != authenticated
    )
    checked = None if stale else _not_after(record.checked_at, now)
    failed = _not_after(record.failed_at, now) if record.failures > 0 else None
    if failed is not None and checked is not None and failed < checked:
        failed = None
    retry_at = None if failed is None else failed + retry_delay(record.failures)
    if schedule == "startup":
        if started_at is None:
            return UpdateCheckPlan(None, "at_next_start")
        if checked is not None and checked >= started_at:
            return UpdateCheckPlan(None, "startup_done")
        if retry_at is not None and failed is not None and failed >= started_at:
            return UpdateCheckPlan(retry_at, "retry_after_failure")
        return UpdateCheckPlan(started_at, "startup")
    interval = SCHEDULE_INTERVALS[schedule]
    if checked is None:
        due, reason = (started_at or now), ("token_changed" if stale else "never_checked")
    else:
        due, reason = checked + interval, "interval"
    if retry_at is not None and retry_at > due:
        return UpdateCheckPlan(retry_at, "retry_after_failure")
    return UpdateCheckPlan(due, reason)


def _not_after(value: datetime | None, now: datetime) -> datetime | None:
    return None if value is None else min(value, now)


# --- the read-only status (system.update_status, the desktop's Maintenance text) -------------


def update_status_document(
    *,
    schedule: str,
    channel: str,
    state: UpdateCheckState,
    now: datetime,
    scheduler: Mapping[str, Any] | None,
    running_version: str = __version__,
    authenticated: bool = False,
) -> dict[str, Any]:
    """The last result, the last and next check times and the schedule; no network.

    ``authenticated`` (0.7.72 part C): whether a GitHub token is configured for the checks
    (``github_credential_ref`` is set); the document says only that, never the token or its
    reference, and ``last_result.authenticated`` says whether the last check sent it."""

    record = state.record(channel)
    started_at = None
    if scheduler is not None and scheduler.get("running"):
        started_raw = scheduler.get("started_at")
        started_parsed = _parse_time(started_raw) if isinstance(started_raw, str) else None
        started_at = started_parsed if isinstance(started_parsed, datetime) else None
    plan = plan_next_check(
        schedule,
        channel,
        state,
        started_at=started_at,
        now=now,
        authenticated=authenticated,
    )
    result = record.result
    newer = newer_than_running(result, running_version)
    return {
        "schedule": schedule,
        "releases": channel,
        "authenticated": authenticated,
        "current_version": running_version,
        "scheduler": dict(scheduler)
        if scheduler is not None
        else {"running": False, "where": None, "started_at": None},
        "last_check_at": _iso(record.checked_at),
        "last_check_trigger": record.trigger,
        "last_attempt_at": _iso(record.attempted_at),
        "last_result": None if result is None else result_document(result),
        "update_available": bool(newer and result is not None and result.installer_url),
        "newer_release": (
            {
                "version": result.latest_version,
                "prerelease": result.prerelease,
                "release_url": result.release_url,
                "installer_offered": result.installer_url is not None,
            }
            if newer and result is not None
            else None
        ),
        "last_failure": (
            {
                "at": _iso(record.failed_at),
                "kind": record.failure,
                "cause": failure_cause(record.failure),
                "consecutive_failures": record.failures,
            }
            if record.failures > 0
            else None
        ),
        "next_check_at": _iso(plan.due_at),
        "next_check_reason": plan.reason,
        "state": "ok" if state.problem is None else state.problem,
        "network": NETWORK_NOTE,
    }


def _saved_settings_document(database_path: Path) -> dict[str, Any] | None:
    """The saved settings document, read through a read-only SQLite connection (the
    terminal's ``update-check`` opens no writer and runs no migration); None when the
    database or the settings are absent or unreadable. 0.8.64: read by ``db/saved_settings``,
    which the start-up window uses before the program has loaded."""

    return read_saved_settings_document(database_path)


def saved_settings_document(database_path: Path) -> dict[str, Any] | None:
    """The saved settings document (read-only; 0.7.95: the SQLite update settings use it)."""

    return _saved_settings_document(database_path)


def saved_update_settings(
    database_path: Path,
) -> tuple[UpdateCheckSchedule, UpdateReleaseChannel]:
    """The saved schedule and channel (read-only); defaults when the database or the settings
    are absent or unreadable."""

    schedule: UpdateCheckSchedule = "daily"
    channel: UpdateReleaseChannel = "prerelease"
    document = _saved_settings_document(database_path)
    if document is not None:
        saved_schedule = document.get("update_check_schedule")
        saved_channel = document.get("update_check_releases")
        if saved_schedule in UPDATE_CHECK_SCHEDULES:
            schedule = cast(UpdateCheckSchedule, saved_schedule)
        if saved_channel in RELEASE_CHANNELS:
            channel = cast(UpdateReleaseChannel, saved_channel)
    return schedule, channel


def saved_github_credential_ref(database_path: Path) -> str | None:
    """The saved ``github_credential_ref`` (0.7.72 part C; read-only): a ``keyring:`` reference
    or None. Only the reference is read here; the token is resolved when a check runs."""

    document = _saved_settings_document(database_path)
    value = None if document is None else document.get("github_credential_ref")
    if not isinstance(value, str) or not value.startswith("keyring:") or len(value) > 1024:
        return None
    return value


# --- the API server's scheduler --------------------------------------------------------------


class UpdateChecker(Protocol):
    def check(self, *, is_cancelled: Callable[[], bool] | None = None) -> UpdateCheckResult: ...


class UpdateCheckScheduler:
    """Run due checks on a daemon thread (the API server); never touches the database writer.

    ``read_settings`` returns ``(schedule, channel)`` (re-read before every decision, so a
    ``settings.update`` applies at the next wake; :meth:`wake` makes that immediate).
    ``paused`` (a draining server) defers a due check by :data:`BUSY_RETRY`. :meth:`stop` asks
    a running check to cancel and joins the thread (bounded).
    """

    def __init__(
        self,
        *,
        store: UpdateCheckStateStore,
        read_settings: Callable[[], tuple[str, str]],
        checker_factory: Callable[[UpdateReleaseChannel], UpdateChecker],
        paused: Callable[[], bool] = lambda: False,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        report: Callable[[str], None] | None = None,
        where: str = "api_server",
        first_delay_seconds: float = 0.0,
        token_configured: Callable[[], bool] | None = None,
    ) -> None:
        self._store = store
        # 0.7.72 part C: whether a GitHub token is configured now (a change makes a check due).
        self._token_configured = token_configured
        self._read_settings = read_settings
        self._checker_factory = checker_factory
        self._paused = paused
        self._now = now
        self._monotonic = monotonic
        self._report = report
        self.where = where
        # The first decision waits this long after start (the server's startup recovery and
        # first requests come first; a short-lived server never checks).
        self._first_delay = max(0.0, float(first_delay_seconds))
        self.started_at: datetime | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._last_attempt: float | None = None
        self._last_plan: UpdateCheckPlan | None = None
        self._last_outcome: str | None = None
        self.checks_run = 0

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop.is_set()

    def start(self) -> None:
        if self._thread is not None:
            return
        self.started_at = self._now()
        self._thread = threading.Thread(
            target=self._loop, name="mp3-cleaner-update-check", daemon=True
        )
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> bool:
        """Stop the loop (a running check is asked to cancel); True once the thread ended."""

        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    def wake(self) -> None:
        """Re-read the settings and the state now (after ``settings.update``)."""

        self._wake.set()

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "where": self.where,
            "started_at": _iso(self.started_at),
            "checks_run": self.checks_run,
            "last_outcome": self._last_outcome,
        }

    def _loop(self) -> None:
        if self._first_delay > 0:
            self._wake.wait(self._first_delay)
            self._wake.clear()
        while not self._stop.is_set():
            try:
                delay = self.step()
            except Exception as exc:  # never let the thread die silently; try again later
                self._last_outcome = f"scheduler error [{type(exc).__name__}]"
                delay = BUSY_RETRY.total_seconds()
            self._wake.wait(max(0.5, delay))
            self._wake.clear()

    def step(self) -> float:
        """Decide once: run the due check or return the seconds until the next decision."""

        if self._stop.is_set():
            return 0.0
        try:
            schedule, channel = self._read_settings()
        except Exception:
            self._last_outcome = "settings unreadable; trying again in 5 minutes"
            return BUSY_RETRY.total_seconds()
        if channel not in RELEASE_CHANNELS:
            return IDLE_RECHECK.total_seconds()
        now = self._now()
        try:
            authenticated = None if self._token_configured is None else self._token_configured()
        except Exception:
            authenticated = None
        plan = plan_next_check(
            schedule,
            channel,
            self._store.load(),
            started_at=self.started_at,
            now=now,
            authenticated=authenticated,
        )
        self._last_plan = plan
        if plan.due_at is None:
            return IDLE_RECHECK.total_seconds()
        remaining = (plan.due_at - now).total_seconds()
        if remaining > 0:
            return min(remaining, IDLE_RECHECK.total_seconds())
        if self._paused():
            self._last_outcome = "deferred while the server drains"
            return BUSY_RETRY.total_seconds()
        if self._last_attempt is not None:
            since = self._monotonic() - self._last_attempt
            if since < MINIMUM_GAP.total_seconds():
                return MINIMUM_GAP.total_seconds() - since
        self._last_attempt = self._monotonic()
        self.checks_run += 1
        typed_channel: UpdateReleaseChannel = channel
        try:
            result = self._checker_factory(typed_channel).check(is_cancelled=self._stop.is_set)
        except Exception as exc:
            if self._stop.is_set():
                return 0.0
            kind = failure_kind(exc)
            state = self._store.record_failure(typed_channel, kind, at=self._now())
            failures = state.record(typed_channel).failures
            self._last_outcome = f"failed: {kind}"
            self._say(
                f"scheduled update check failed ({kind}); retrying in "
                f"{int(retry_delay(failures).total_seconds() // 60)} minutes"
            )
            return 0.0
        self._store.record_success(typed_channel, result, at=self._now(), trigger="scheduled")
        self._last_outcome = result.status
        if newer_than_running(result):
            self._say(f"scheduled update check: {result.summary}")
        return 0.0

    def _say(self, message: str) -> None:
        if self._report is not None:
            with contextlib.suppress(Exception):
                self._report(message)


__all__ = [
    "BUSY_RETRY",
    "IDLE_RECHECK",
    "MINIMUM_GAP",
    "NETWORK_NOTE",
    "RETRY_FIRST",
    "RETRY_MAXIMUM",
    "SCHEDULE_INTERVALS",
    "STATE_FILE_NAME",
    "UPDATE_CHECK_SCHEDULES",
    "ChannelRecord",
    "UpdateCheckPlan",
    "UpdateCheckSchedule",
    "UpdateCheckScheduler",
    "UpdateCheckState",
    "UpdateCheckStateStore",
    "failure_cause",
    "failure_kind",
    "newer_than_running",
    "parse_result_document",
    "plan_next_check",
    "result_document",
    "retry_delay",
    "saved_github_credential_ref",
    "saved_settings_document",
    "saved_update_settings",
    "update_status_document",
    "utc_now",
]
