"""Read the small persisted facts behind Home and system status."""

from __future__ import annotations

import json
import os
import shutil
import socket
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session, sessionmaker

from beatneat import __version__, platform_paths
from beatneat.application import manifest_schedule, sqlite_updates, update_schedule
from beatneat.application.database_maintenance import (
    DatabaseBackupRecord,
    latest_database_backup,
)
from beatneat.application.intake_inbox import decide_intake, intake_schedule
from beatneat.application.media_server_health import MediaServerHealth, read_media_server_health
from beatneat.application.recovery_capacity import recovery_usage_state
from beatneat.application.settings_presets import changed_from_profile, preset
from beatneat.config import UserSettings
from beatneat.db.duplicate_swap_repository import SwapProposalStore
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.operation_run_repository import OperationRunRepository, RunCard
from beatneat.db.writer_lease import LeaseHolder, _process_exists, live_holder_record
from beatneat.domain.identification import INBOX_WRITE_PROVIDER

_API_WRITER: Final = "automation API server"
_MAX_STATUS_BYTES: Final = 96 * 1024
_ACOUSTID_DEADLINE: Final = date(2027, 1, 1)
_INTAKE_STATE_FILE: Final = "intake-check-state.json"
_SERVER_STATE_FILE: Final = "home-api-server.json"
WEEKS: Final = 8
# 0.8.59: Home lists an interrupted run (its program ended) this long, with Continue, by
# default (``home_interrupted_run_days``).
INTERRUPTED_DAYS: Final = timedelta(days=14)


@dataclass(frozen=True, slots=True)
class ScheduledCheck:
    """One scheduled check Home lists under Later (0.8.59 adds the words beside its time).

    ``cadence`` is how often it runs ("Daily", "Weekly", "On the 1st"), ``note`` what it does
    in a few words ("reads only", "file hashes"), and ``runs_on`` where: ``server`` (the
    automation server's schedule, which waits while it is not running), ``this_computer`` (the
    desktop's own check) or ``writer`` (whichever holds the database writer).
    """

    label: str
    at: datetime
    destination: str
    cadence: str = ""
    note: str = ""
    runs_on: str = "server"


@dataclass(frozen=True, slots=True)
class DecisionWeek:
    monday: date
    approved: int
    kept: int


@dataclass(frozen=True, slots=True)
class HomeRuntime:
    checked_at: datetime
    writer: str | None
    writer_process_id: int | None
    server_version: str | None
    server_started_at: datetime | None
    runs: tuple[RunCard, ...]
    scheduled: tuple[ScheduledCheck, ...]
    api_seen: bool = False
    # 0.8.59: the runs that completed today (local time), newest first, any transport.
    done_today: tuple[RunCard, ...] = ()
    library_location_notice: str = ""


@dataclass(frozen=True, slots=True)
class HomeConfiguration:
    checked_at: datetime
    database_bytes: int | None
    last_backup: DatabaseBackupRecord | None
    backup_overdue: bool
    data_free_percent: float | None
    library_free_percent: float | None
    settings_profile: str
    settings_changes: int
    assistant_label: str
    recovery_bytes: int | None
    recovery_limit_bytes: int | None
    recovery_percent: float | None
    recovery_near_limit: bool
    recovery_checked_at: datetime | None
    acoustid_key_configured: bool | None
    acoustid_days_left: int | None
    acoustid_warning: bool
    fpcalc_version: str | None
    fpcalc_outdated: bool
    fpcalc_available: bool | None
    newer_version: str | None
    update_checked_at: datetime | None
    # 0.8.59: how many days Home lets the last verified backup age before it asks for a new one
    # (``home_backup_warning_days``); Home's Configuration and health says it in the backup need.
    backup_warning_days: int = 7
    # 0.8.59: the free share under which a drive's space needs the
    # user (the existing ``cache_space_warning_percent``, Cache volume: warn below), and whether
    # the library's or the data folder's drive is below it.
    space_warning_percent: int = 15
    space_low: bool = False


@dataclass(frozen=True, slots=True)
class ProviderHealth:
    state: str
    checked_at: datetime | None = None
    using_public_fallback: bool = False
    # 0.8.59: since when the saved checks have not been answered (an unavailable provider).
    since: datetime | None = None


@dataclass(frozen=True, slots=True)
class HomeProviderHealth:
    musicbrainz: ProviderHealth
    plex: ProviderHealth
    other_servers: tuple[MediaServerHealth, ...]


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _small_document(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        with path.open("rb") as stream:
            raw = stream.read(_MAX_STATUS_BYTES + 1)
        if len(raw) <= _MAX_STATUS_BYTES:
            document = json.loads(raw)
            if isinstance(document, dict):
                return document
    except (OSError, ValueError):
        pass
    return {}


def record_home_api_server(data_dir: Path, *, started_at: datetime | None = None) -> None:
    """Remember this server locally even when the user has disabled token file publication."""

    temporary = data_dir / f".home-api-server-{uuid4().hex}.tmp"
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(
                {
                    "pid": os.getpid(),
                    "host": socket.gethostname(),
                    "started_at": (started_at or datetime.now(UTC)).isoformat(),
                    "application_version": __version__,
                    "blocked_old_name": bool(platform_paths.library_location_notice()),
                },
                stream,
            )
        os.replace(temporary, data_dir / _SERVER_STATE_FILE)
    except OSError:
        pass
    finally:
        with suppress(OSError):
            temporary.unlink(missing_ok=True)


def _server_document(
    settings: UserSettings, holder: LeaseHolder | None, recorded: dict[str, Any]
) -> dict[str, Any]:
    """Use the published version only when it names this database's live local server."""

    if (
        holder is None
        or holder.kind != _API_WRITER
        or holder.process_id is None
        or holder.host.casefold() != socket.gethostname().casefold()
    ):
        return {}
    if recorded.get("pid") == holder.process_id and recorded.get("host") == socket.gethostname():
        return recorded
    from beatneat.automation.access import CONNECTION_SCHEMA, connection_file_path

    document = _small_document(connection_file_path(settings))
    if document.get("schema") != CONNECTION_SCHEMA or document.get("pid") != holder.process_id:
        return {}
    return document


def read_schedule(settings: UserSettings, database: Path) -> tuple[ScheduledCheck, ...]:
    """Read Home's next starts without loading run cards or counting tracks."""

    now = datetime.now(UTC)
    holder = live_holder_record(database, now=now)
    recorded = _small_document(database.parent / _SERVER_STATE_FILE)
    server = _server_document(settings, holder, recorded)
    return _scheduled(settings, database.parent, now, timestamp(server.get("started_at")))


def _scheduled(
    settings: UserSettings,
    data_dir: Path,
    now: datetime,
    server_started: datetime | None,
    session_factory: sessionmaker[Session] | None = None,
) -> tuple[ScheduledCheck, ...]:
    local = now.astimezone()
    manifest_file = manifest_schedule.ManifestCheckStateStore(
        data_dir / manifest_schedule.STATE_FILE_NAME
    )
    manifest = manifest_schedule.decide(
        manifest_schedule.ScheduleSettings.of(settings),
        manifest_file.last_handled(),
        local,
        started_at=None if server_started is None else server_started.astimezone(),
    )
    intake_file = manifest_schedule.ManifestCheckStateStore(data_dir / _INTAKE_STATE_FILE)
    starting = None if server_started is None else server_started.astimezone()
    intake = decide_intake(
        intake_schedule(settings), intake_file.last_handled(), local, started_at=starting
    )
    updates = update_schedule.UpdateCheckStateStore(data_dir / update_schedule.STATE_FILE_NAME)
    update = update_schedule.plan_next_check(
        settings.update_check_schedule,
        settings.update_check_releases,
        updates.load(),
        started_at=server_started,
        now=now,
        authenticated=bool(settings.github_credential_ref),
    )
    sqlite = sqlite_updates.SqliteUpdateStateStore(data_dir / sqlite_updates.STATE_FILE_NAME)
    sqlite_update = sqlite_updates.plan_next_sqlite_check(
        settings.update_check_schedule,
        settings.sqlite_auto_update,
        sqlite.load(),
        started_at=server_started,
        now=now,
    )
    folders = len(settings.intake_folders)
    updates_cadence = _CADENCES.get(settings.update_check_schedule, "")
    headings: list[tuple[str, datetime | None, str, str, str, str]] = [
        (
            "Library manifest check",
            manifest.scheduled_for if manifest.due else manifest.next_at,
            "manifest",
            _CADENCES.get(settings.library_manifest_check_schedule, ""),
            "file hashes",
            "server",
        ),
        (
            "Intake check",
            intake.scheduled_for if intake.due else intake.next_at,
            "intake_settings",
            _CADENCES.get(settings.intake_check_schedule, ""),
            f"{folders:,} intake folder{'s' if folders != 1 else ''}",
            "server",
        ),
        (
            "Application update check",
            update.due_at,
            "updates",
            updates_cadence,
            "",
            "this_computer",
        ),
        (
            "SQLite update check",
            sqlite_update.due_at,
            "sqlite_update",
            updates_cadence,
            "",
            "this_computer",
        ),
        _deep_checkup(settings, data_dir, local),
        _accuracy_report(settings, data_dir, local, starting),
        _overnight_measure(settings, local, session_factory),
        *_player_checks(settings, data_dir, local, starting),
    ]
    return tuple(
        sorted(
            (
                ScheduledCheck(label, max(at, now), destination, cadence, note, runs_on)
                for label, at, destination, cadence, note, runs_on in headings
                if at is not None
            ),
            key=lambda check: check.at,
        )
    )


_CADENCES: Final = {"daily": "Daily", "weekly": "Weekly", "hourly": "Hourly"}


def _player_checks(
    settings: UserSettings, data_dir: Path, local: datetime, starting: datetime | None
) -> list[tuple[str, datetime | None, str, str, str, str]]:
    from beatneat.automation import jriver_operations as players

    checks = []
    for title, key, clock, filename in (
        (
            "JRiver and Kodi history copies",
            "player_history",
            players.history_copy_schedule,
            players.HISTORY_STATE_FILE,
        ),
        (
            "JRiver and Kodi retries",
            "player_retry",
            players.retry_schedule,
            players.RETRY_STATE_FILE,
        ),
    ):
        schedule = clock(settings)
        if schedule.schedule == "off":
            continue
        store = manifest_schedule.ManifestCheckStateStore(data_dir / filename)
        decision = manifest_schedule.decide(
            schedule, store.last_handled(), local, started_at=starting
        )
        at = decision.scheduled_for if decision.due else decision.next_at
        checks.append((title, at, key, _CADENCES[schedule.schedule], "", "server"))
    return checks


def _deep_checkup(
    settings: UserSettings, data_dir: Path, local: datetime
) -> tuple[str, datetime | None, str, str, str, str]:
    """0.8.59: the weekly deep check-up (``library_checkup_deep_schedule``): Sundays at the
    chosen hour, on whichever holds the database writer; it only reads."""

    from beatneat.automation.checkup_operations import STATE_FILE_NAME, deep_schedule

    schedule = deep_schedule(settings)
    at: datetime | None = None
    if schedule.schedule != "off":
        store = manifest_schedule.ManifestCheckStateStore(data_dir / STATE_FILE_NAME)
        decision = manifest_schedule.decide(schedule, store.last_handled(), local)
        at = decision.scheduled_for if decision.due else decision.next_at
    return ("Deep check-up", at, "deep_checkup", "Weekly", "reads only", "writer")


def _overnight_measure(
    settings: UserSettings, local: datetime, session_factory: sessionmaker[Session] | None
) -> tuple[str, datetime | None, str, str, str, str]:
    """0.8.64: the overnight measurement of mood, tempo and key (``overnight_measure``): the
    next window (now, inside one) and how much of the Library is measured, on whichever holds
    the database writer; it only reads files."""

    from beatneat.application.overnight_measure_home import DESTINATION, overnight_check

    check = overnight_check(session_factory, settings, local)
    return (check.label, check.at, DESTINATION, check.cadence, check.note, "writer")


def _accuracy_report(
    settings: UserSettings, data_dir: Path, local: datetime, started: datetime | None
) -> tuple[str, datetime | None, str, str, str, str]:
    """0.8.59: the monthly accuracy report (``accuracy_report_schedule``) on the automation
    server, the chosen day of each month."""

    from beatneat.application import accuracy_report

    schedule = accuracy_report.report_schedule(settings)
    at: datetime | None = None
    if schedule.schedule == "monthly":
        store = manifest_schedule.ManifestCheckStateStore(
            data_dir / accuracy_report.STATE_FILE_NAME
        )
        decision = accuracy_report.decide_monthly(
            schedule, store.last_handled(), local, started_at=started
        )
        at = decision.scheduled_for if decision.due else decision.next_at
    cadence = f"On the {accuracy_report.ordinal(accuracy_report.month_day(schedule))}"
    return ("Monthly accuracy report", at, "accuracy_report", cadence, "", "server")


def _named(card: RunCard, *, release_fill: bool = False) -> RunCard:
    """A run card with its plain name and unit, and what Pause, Continue and Cancel can do now
    (the server's own rules: ``automation.runs.OperationRunManager._controls``)."""

    from beatneat.application.run_names import run_kind

    kind = run_kind(card.operation, release_fill=release_fill)
    can_pause = can_cancel = can_continue = needs_preview = False
    try:
        from beatneat.automation.runs import RUN_SPECS
    except ImportError:  # pragma: no cover - the run surface ships with the application
        spec = None
    else:
        spec = RUN_SPECS.get(card.operation)
    if spec is not None:
        status = card.status
        active = status in {"queued", "running"}
        can_pause = status == "queued" or (status == "running" and spec.stop == "between_items")
        can_continue = status in {"paused", "interrupted"} and spec.resume is not None
        if status == "failed":
            can_continue = card.can_continue and spec.resume is not None
        if status == "interrupted" and card.operation in _NO_CONTINUE_AFTER_INTERRUPTION:
            can_continue = False
        if card.transport == "browser_review":
            # 0.8.62: a browser Apply continues only in its browser Review session, under its
            # original consent; anything else is previewed again in desktop Review.
            can_continue = False
        # 0.8.61: Cancel ends the run and discards its progress: a queued or paused run at once,
        # a running one between items, an interrupted one that could continue.
        can_cancel = (
            (active and (status == "queued" or spec.stop == "between_items"))
            or status == "paused"
            or (
                status == "interrupted"
                and (spec.resume is not None or card.transport == "browser_review")
            )
        )
        needs_preview = can_continue and str(spec.resume).endswith("_new_confirmation")
    elif card.transport == "browser_review" and card.status == "interrupted":
        # 0.8.62: a single-track browser Apply has no run spec; interrupted, it can be cancelled
        # so it never continues under its consent (the server's own rule).
        can_cancel = True
    return replace(
        card,
        name=kind.done_title if card.status == "completed" else kind.name,
        unit=kind.unit,
        writes=kind.writes,
        can_pause=can_pause and card.control is None,
        can_cancel=can_cancel and card.control != "cancel",
        # Deprecated (0.8.61): Stop is Pause now.
        can_stop=can_pause and card.control is None,
        can_continue=can_continue,
        continue_needs_preview=needs_preview,
    )


def _overnight_runs(data_dir: Path) -> frozenset[str]:
    """0.8.64 review (T1013d): the runs the overnight measurement follows (its state file)."""

    from beatneat.application.overnight_measure import (
        STATE_FILE_NAME,
        OvernightStateStore,
        tracked_runs,
    )

    return frozenset(tracked_runs(OvernightStateStore(data_dir / STATE_FILE_NAME).load()).values())


def _waits_for_you(card: RunCard, tracked: frozenset[str]) -> RunCard:
    """T1013d: an overnight run the user paused waits for their Continue, at any
    window; Home says so beside it."""

    from beatneat.application.overnight_measure import USER_PAUSE, USER_PAUSE_NOTE

    if card.run_id not in tracked:
        return card
    paused = card.status == "paused" and card.stop_reason == USER_PAUSE
    kept = card.status == "interrupted" and card.pause_origin == "user"
    return replace(card, note=USER_PAUSE_NOTE) if paused or kept else card


# Runs the server refuses to continue once interrupted (``OperationRunService.resume``).
_NO_CONTINUE_AFTER_INTERRUPTION: Final = frozenset(
    {"library.leveling.execute", "artwork.cover_only_batch.execute"}
)


def _local_midnight(now: datetime) -> str:
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC).isoformat()


def read_home_runtime(
    session_factory: sessionmaker[Session],
    settings: UserSettings,
    database: Path,
    *,
    now: datetime | None = None,
) -> HomeRuntime:
    now = now or datetime.now(UTC)
    holder = live_holder_record(database, now=now)
    recorded = _small_document(database.parent / _SERVER_STATE_FILE)
    server = _server_document(settings, holder, recorded)
    started_at = timestamp(server.get("started_at"))
    version = server.get("application_version")
    tracked = _overnight_runs(database.parent)
    with session_factory() as session:
        repository = OperationRunRepository(session.connection())
        runs = repository.home_run_cards(
            interrupted_since=(
                now - timedelta(days=settings.home_interrupted_run_days)
            ).isoformat(),
            process_exists=_process_exists,
            host=socket.gethostname(),
        )
        failed_nights = (
            repository.home_failed_nights(tracked)
            if settings.overnight_measure == "nightly"
            else ()
        )
        done_today = repository.home_done_today(_local_midnight(now))
        fills = repository.home_release_fills((*runs, *done_today))

    def named(card: RunCard) -> RunCard:
        return _named(card, release_fill=card.run_id in fills)

    return HomeRuntime(
        checked_at=now,
        writer=None if holder is None else holder.kind,
        writer_process_id=None if holder is None else holder.process_id,
        server_version=version if isinstance(version, str) else None,
        server_started_at=started_at,
        runs=tuple(
            _waits_for_you(card, tracked)
            for card in map(named, (*runs, *failed_nights))
            # An interrupted run is listed while Continue can pick it up.
            if card.status != "interrupted" or card.can_continue
        ),
        scheduled=_scheduled(settings, database.parent, now, started_at, session_factory),
        api_seen=timestamp(recorded.get("started_at")) is not None,
        library_location_notice=platform_paths.library_location_notice(
            reported_by_server=server is recorded and server.get("blocked_old_name") is True,
        ),
        done_today=tuple(named(card) for card in done_today),
    )


def _free_percent(path: Path) -> float | None:
    try:
        disk = shutil.disk_usage(path)
    except (OSError, ValueError):
        return None
    return round(disk.free / disk.total * 100, 1) if disk.total else None


def _recovery_facts(
    settings: UserSettings, now: datetime
) -> tuple[int | None, int | None, float | None, datetime | None]:
    if not settings.backup_directory:
        return None, None, None, None
    state = next(iter(recovery_usage_state(Path(settings.backup_directory))), {})
    usage = state.get("total_bytes")
    files = state.get("file_count")
    age = state.get("age_seconds")
    reserved_bytes = state.get("reserved_bytes")
    reserved_files = state.get("reserved_files")
    checked_at = now - timedelta(seconds=age) if isinstance(age, int | float) else None
    limit = None
    shares: list[float] = []
    if settings.recovery_limit_mode in {"both", "disk_space"}:
        limit = settings.recovery_max_bytes
        if type(usage) is int:
            shares.append(
                (usage + (reserved_bytes if type(reserved_bytes) is int else 0)) / limit * 100
            )
    if settings.recovery_limit_mode in {"both", "file_count"} and type(files) is int:
        shares.append(
            (files + (reserved_files if type(reserved_files) is int else 0))
            / settings.recovery_max_file_count
            * 100
        )
    return usage if type(usage) is int else None, limit, max(shares, default=None), checked_at


def fingerprint_health(settings: UserSettings) -> tuple[bool | None, dict[str, Any] | None]:
    """Read readiness from the same helpers used by the fingerprint settings and status."""

    from beatneat.audio import fingerprint
    from beatneat.providers import acoustid

    version_probe = getattr(fingerprint, "FPCALC_VERSION", None)
    key_probe = getattr(acoustid, "acoustid_user_key_status", None)
    key = None if key_probe is None else key_probe()["state"] == "set"
    fpcalc = (
        None
        if version_probe is None
        else dict(version_probe.status(settings.fingerprint_executable))
    )
    return key, fpcalc


def read_home_configuration(
    settings: UserSettings,
    database: Path,
    *,
    roots: tuple[Path, ...] = (),
    acoustid_key_configured: bool | None = None,
    fpcalc: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> HomeConfiguration:
    now = now or datetime.now(UTC)
    backup = latest_database_backup(database.parent)
    size: int | None = None
    with suppress(OSError):
        size = database.stat().st_size
    root_free = [share for root in roots if (share := _free_percent(root)) is not None]
    data_free = _free_percent(database.parent)
    library_free = min(root_free, default=None)
    profile = preset(settings.settings_starting_profile)
    usage, limit, share, recovery_at = _recovery_facts(settings, now)
    update_store = update_schedule.UpdateCheckStateStore(
        database.parent / update_schedule.STATE_FILE_NAME
    )
    update = update_store.load().record(settings.update_check_releases)
    days = (_ACOUSTID_DEADLINE - now.astimezone().date()).days
    lookups = settings.online_lookup_enabled and settings.acoustid_enabled
    version = (fpcalc or {}).get("version")
    parsed = _version_tuple(version)
    outdated = parsed is not None and parsed < tuple(
        map(int, settings.home_fpcalc_minimum_version.split("."))
    )
    return HomeConfiguration(
        checked_at=now,
        database_bytes=size,
        last_backup=backup,
        backup_overdue=backup is not None
        and now - backup.completed_at > timedelta(days=settings.home_backup_warning_days),
        data_free_percent=data_free,
        library_free_percent=library_free,
        settings_profile=profile.label,
        settings_changes=len(changed_from_profile(settings)),
        assistant_label=_assistant_label(settings),
        recovery_bytes=usage,
        recovery_limit_bytes=limit,
        recovery_percent=None if share is None else round(share, 1),
        recovery_near_limit=share is not None and share >= settings.home_recovery_warning_percent,
        recovery_checked_at=recovery_at,
        acoustid_key_configured=acoustid_key_configured,
        acoustid_days_left=days if lookups and acoustid_key_configured is not None else None,
        acoustid_warning=lookups
        and acoustid_key_configured is False
        and days <= settings.home_acoustid_warning_days,
        fpcalc_version=version if parsed is not None else None,
        fpcalc_outdated=outdated,
        fpcalc_available=(fpcalc or {}).get("available"),
        newer_version=update.result.latest_version
        if update.result and update_schedule.newer_than_running(update.result)
        else None,
        update_checked_at=update.checked_at,
        backup_warning_days=settings.home_backup_warning_days,
        space_warning_percent=settings.cache_space_warning_percent,
        space_low=any(
            free is not None and free < settings.cache_space_warning_percent
            for free in (data_free, library_free)
        ),
    )


def read_home_provider_health(
    settings: UserSettings, data_dir: Path, *, session_factory: sessionmaker[Session] | None = None
) -> HomeProviderHealth:
    """Report saved provider outcomes. Opening Home makes no requests to providers."""

    def saved(file: str, success: str, *, enabled: bool, fallback: bool = False) -> ProviderHealth:
        if not enabled:
            return ProviderHealth("off")
        document = _small_document(data_dir / file)
        if unavailable := timestamp(document.get("unavailable_since")):
            return ProviderHealth(
                "unavailable",
                timestamp(document.get("last_failure_at")) or unavailable,
                fallback,
                since=unavailable,
            )
        if answered := timestamp(document.get(success)):
            return ProviderHealth("ok", answered)
        return ProviderHealth("unknown")

    servers = read_media_server_health(settings, data_dir)
    if session_factory is not None:
        from beatneat.application.home_files import current_waiting

        servers = current_waiting(session_factory, settings, servers)
    return HomeProviderHealth(
        musicbrainz=saved(
            "musicbrainz-mirror-health.json",
            "last_success_at",
            enabled=bool(settings.musicbrainz_mirror_url),
            fallback=settings.musicbrainz_mirror_fallback == "public_rate_limited",
        ),
        plex=saved("plex-health.json", "last_ok_at", enabled=settings.plex_enabled),
        other_servers=servers,
    )


def recent_decision_weeks(session: Session, *, now: datetime) -> tuple[DecisionWeek, ...]:
    """Manual decisions by UTC Monday. Group in SQLite, and fill empty weeks in Python."""

    current = now.astimezone(UTC).date()
    latest = current - timedelta(days=current.weekday())
    first = latest - timedelta(weeks=WEEKS - 1)
    decision = ReviewDecisionModel
    monday = func.date(decision.decided_at, "weekday 0", "-6 days")
    query = (
        select(monday, decision.decision, func.count())
        .where(
            decision.decided_at >= datetime.combine(first, time.min, tzinfo=UTC),
            decision.decided_at <= now.astimezone(UTC),
            decision.origin == "manual",
            decision.provider != INBOX_WRITE_PROVIDER,
        )
        .group_by(monday, decision.decision)
    )
    counts = {(day, state): int(count) for day, state, count in session.execute(query)}
    return tuple(
        DecisionWeek(
            week,
            counts.get((week.isoformat(), "approved"), 0),
            counts.get((week.isoformat(), "kept_unresolved"), 0),
        )
        for index in range(WEEKS)
        for week in (first + timedelta(weeks=index),)
    )


def oldest_proposal(session: Session) -> datetime | None:
    record, candidate = InventoryRecordModel, IdentificationCandidateModel
    found = session.scalar(
        select(func.min(candidate.retrieved_at))
        .join(record, record.id == candidate.inventory_record_id)
        .where(
            and_(
                record.review_state == "required",
                record.status != "unavailable",
                candidate.status == "proposed",
                candidate.identification_run_id.is_not_distinct_from(
                    record.current_identification_run_id
                ),
            ),
        )
    )
    if found is None:
        return None
    return found if isinstance(found, datetime) and found.tzinfo else timestamp(str(found))


def past_removals_to_review(session_factory: sessionmaker[Session]) -> int:
    return sum(SwapProposalStore(session_factory).counts().get("proposed", {}).values())


def _assistant_label(settings: UserSettings) -> str:
    names = {
        "none": "Not configured",
        "claude": "Claude",
        "openai": "OpenAI",
        "openai_compatible": "OpenAI-compatible",
        "xai": "xAI",
        "gemini": "Gemini",
        "ollama": "Ollama",
        "lm_studio": "LM Studio",
    }
    label = names.get(settings.assistant_provider, "Configured provider")
    model = (
        settings.assistant_claude_model
        if settings.assistant_provider == "claude"
        else settings.assistant_model
    )
    return label if settings.assistant_provider == "none" or not model else f"{label} · {model}"


def _version_tuple(value: object) -> tuple[int, ...] | None:
    if not isinstance(value, str):
        return None
    pieces = value.split(".")
    if len(pieces) == 3 and all(
        piece.isascii() and piece.isdigit() and len(piece) <= 4 for piece in pieces
    ):
        return tuple(map(int, pieces))
    return None
