"""Presentation of Home's bounded operational facts.

0.8.59 (Configuration and health, needs first then grouped): each row says which group lists it
and its icon, and a row that needs the user says so as a sentence (``need``), why (``why``), its
age or deadline (``due``) and the words of its Fix button (``action``). Failing checks (a server
or mirror that does not answer) are marked apart from needs that wait on the user. The AcoustID
key is its own row, so Fingerprints says only whether Chromaprint is ready.

Two more situations need attention. One is a missing database backup
(with **Create backup…**). The other is a drive below the cache space warning
(``cache_space_warning_percent``, Cache volume: warn below). Times are in the user's Windows
short time format, like the rest of Home.

0.8.60 (Configuration and health is the one place for what needs
attention): the library roots that need a rescan, and a coverage check that is due, are needs
here too (``coverage_rows``), worded as the Library page's notice words them.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from typing import Any

from beatneat import __version__
from beatneat.application.home_status import (
    HomeConfiguration,
    HomeProviderHealth,
    HomeRuntime,
    timestamp,
)
from beatneat.application.job_progress import eta_text
from beatneat.application.upgrade_reservation import API_SERVER_KIND
from beatneat.automation.desktop_versions import version_refusal
from beatneat.ui.acoustid_link_dialog import CONNECT_ACTION, CONNECT_NOTICE
from beatneat.ui.charts import format_bytes
from beatneat.ui.home_dashboard import StatusRow, freshness
from beatneat.ui.journal_time import short_time_text
from beatneat.ui.library_coverage_notice import coverage_check_need, rescan_need

# Home's destinations of the coverage needs' Fix buttons (``ui/shell_wiring.py``).
RESCAN_DESTINATION = "library_rescan"
COVERAGE_CHECK_DESTINATION = "library_coverage_check"

_LIBRARY = "Library & storage"
_IDENTIFICATION = "Identification"
_MEDIA = "Media servers"
_COMPUTER = "This computer"


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _short_date(moment: datetime, now: datetime) -> str:
    """A local date: "24 Nov", with the year when it is not this year ("24 Nov 2025")."""

    day = moment.astimezone().date()
    text = f"{day.day} {day:%b}"
    return text if day.year == now.astimezone().year else f"{text} {day.year}"


def _since(moment: datetime | None, now: datetime) -> str:
    """When an outage began, in local time: "since 9:12 AM" today (the user's short time
    format), "since 24 Nov" before."""

    if moment is None:
        return ""
    local = moment.astimezone()
    if local.date() == now.astimezone().date():
        return f"since {short_time_text(moment)}"
    return f"since {_short_date(moment, now)}"


def configuration_rows(
    configuration: HomeConfiguration,
    runtime: HomeRuntime | None,
    providers: HomeProviderHealth | None,
    *,
    read_only: bool,
    recovery_configured: bool,
    plex_updates_waiting: int = 0,
    backup_phase: str = "",
    now: datetime | None = None,
) -> tuple[StatusRow, ...]:
    rows: list[StatusRow] = []
    now = now or datetime.now(UTC)
    if runtime is not None:
        checked = runtime.checked_at
        api = runtime.writer == API_SERVER_KIND
        # Home replaces the writer banner with this row. Retain the same version
        # advice when the runtime check identified the server holding the lease.
        refusal = (
            version_refusal(runtime.server_version)
            if read_only and api and runtime.server_version
            else ""
        )
        rows.append(
            StatusRow(
                "Writing",
                refusal or "This window can read while another writer holds the library."
                if read_only
                else "This window can apply confirmed changes",
                "Read-only" if read_only else "Ready",
                "attention" if read_only else "ok",
                checked,
                "writer",
                need="This window is read-only" if read_only else "",
                why=refusal
                or "It can read while another writer holds the library, but it cannot record "
                "decisions or apply changes."
                if read_only
                else "",
                action="Open Activity…" if read_only else "",
                group=_COMPUTER,
                icon="pencil",
            )
        )
        detail = "Start it when you need HTTP automation"
        if api:
            detail = "Serving automation"
            if runtime.server_version:
                detail += f" · v{runtime.server_version}"
            if runtime.server_started_at:
                detail += f" · started {freshness(runtime.server_started_at, now=now).lower()}"
        stopped = runtime.api_seen and not api
        rows.append(
            StatusRow(
                "Server",
                "It served automation earlier and is not running now" if stopped else detail,
                "Running" if api else "Offline" if stopped else "Not active",
                "ok" if api else "attention" if stopped else "neutral",
                checked,
                "server",
                need="The automation server stopped" if stopped else "",
                why="It served automation earlier and is not running now. Start it again when "
                "you need HTTP automation."
                if stopped
                else "",
                action="Show server runs…" if stopped else "",
                failing=stopped,
                group=_COMPUTER,
                icon="terminal",
                off=not api and not stopped,
            )
        )
    if providers is not None:
        mirror = providers.musicbrainz
        if mirror.using_public_fallback or mirror.state == "unavailable":
            rows.append(
                StatusRow(
                    "MusicBrainz",
                    "The mirror did not answer. Lookups use musicbrainz.org at its public rate."
                    if mirror.using_public_fallback
                    else "The mirror did not answer",
                    "On fallback" if mirror.using_public_fallback else "Unavailable",
                    "attention",
                    mirror.checked_at,
                    "mirror",
                    need="The MusicBrainz mirror is not answering",
                    why="Lookups use musicbrainz.org at its public rate until it answers again."
                    if mirror.using_public_fallback
                    else "Your mirror did not answer its saved health checks.",
                    due=_since(mirror.since, now),
                    due_at=mirror.since,
                    action="Check mirror…",
                    failing=True,
                    group=_IDENTIFICATION,
                    icon="servers",
                )
            )
        else:
            detail, state, off = {
                "off": ("No mirror; lookups use musicbrainz.org", "Public service", False),
                "ok": ("Your mirror answered", "Answering", False),
            }.get(mirror.state, ("Waiting for a saved health check", "Not checked", True))
            rows.append(
                StatusRow(
                    "MusicBrainz",
                    detail,
                    state,
                    "ok" if mirror.state == "ok" else "neutral",
                    mirror.checked_at,
                    "mirror",
                    group=_IDENTIFICATION,
                    icon="servers",
                    off=off,
                )
            )
    _media_rows(rows, providers, plex_updates_waiting, now)
    _library_rows(rows, configuration, recovery_configured, now, backup_phase=backup_phase)
    _identification_rows(rows, configuration, now)
    rows.append(
        StatusRow(
            "Settings profile",
            f"{configuration.settings_profile} · {configuration.settings_changes:,} changed",
            f"{configuration.settings_changes:,} changed",
            destination="profile",
            group=_COMPUTER,
            icon="sliders",
        )
    )
    version = configuration.newer_version
    rows.append(
        StatusRow(
            "Application updates",
            f"Running v{__version__}, v{version} available"
            if version
            else f"Running v{__version__}, the latest"
            if configuration.update_checked_at
            else f"Running v{__version__}",
            "Update available"
            if version
            else "Up to date"
            if configuration.update_checked_at
            else "Not checked",
            "attention" if version else "ok" if configuration.update_checked_at else "neutral",
            configuration.update_checked_at,
            "updates",
            need=f"Version {version} is available" if version else "",
            why=f"You are running v{__version__}." if version else "",
            action="Open updates…" if version else "",
            group=_COMPUTER,
            icon="download",
            off=not version and not configuration.update_checked_at,
        )
    )
    return tuple(rows)


def _media_rows(
    rows: list[StatusRow],
    providers: HomeProviderHealth | None,
    plex_updates_waiting: int,
    now: datetime,
) -> None:
    if providers is None:
        return
    plex = providers.plex
    waiting = _plural(plex_updates_waiting, "update") if plex_updates_waiting else ""
    if plex.state == "unavailable":
        rows.append(
            StatusRow(
                "Plex",
                "The server did not answer." + (f" · {waiting} waiting" if waiting else ""),
                "Unavailable",
                "attention",
                plex.checked_at,
                "plex",
                need="Plex is not answering",
                why="The server did not answer its last saved check."
                + (
                    f" {waiting} {'is' if plex_updates_waiting == 1 else 'are'} waiting to be sent."
                    if waiting
                    else ""
                ),
                due=_since(plex.since, now),
                due_at=plex.since,
                action="Check connection…",
                failing=True,
                group=_MEDIA,
                icon="plex",
            )
        )
    elif plex.state == "ok":
        rows.append(
            StatusRow(
                "Plex",
                "Answered its last saved check",
                "Answering",
                "ok",
                plex.checked_at,
                "plex",
                group=_MEDIA,
                icon="plex",
                tag=f"{waiting} waiting" if waiting else "",
            )
        )
    else:
        rows.append(
            StatusRow(
                "Plex",
                "No server configured" if plex.state == "off" else "No saved health check",
                "Off" if plex.state == "off" else "Not checked",
                destination="plex",
                group=_MEDIA,
                icon="plex",
                off=True,
            )
        )
    if not providers.other_servers:
        rows.append(
            StatusRow(
                "Other media servers",
                "No server enabled",
                "Off",
                destination="media_servers",
                group=_MEDIA,
                icon="tv",
                off=True,
            )
        )
    result_words = {
        "unknown": ("Configured", "No refresh result recorded", "neutral"),
        "accepted": ("Refresh sent", "Server accepted the request", "ok"),
        "clear": ("Clear", "No shared folders found", "ok"),
        "ok": ("Clear", "No shared folders found", "ok"),
        "warning": ("Check settings", "Lidarr can retag shared files", "attention"),
        "failed": ("Unavailable", "The last refresh failed", "attention"),
        "unavailable": ("Unavailable", "The server did not answer", "attention"),
        "partial": ("Partial", "Some changes did not reach the server", "attention"),
        "unmapped": ("Unmapped", "No library files matched a server mapping", "neutral"),
        "deferred": ("Deferred", "A scan was already running", "neutral"),
        "credential_missing": ("Needs setup", "Store a credential in Settings", "attention"),
        "not_configured": ("Needs setup", "Complete the connection in Settings", "attention"),
        # 0.8.63 (JRiver Media Center).
        "waiting": ("Waiting", "{waiting} waiting to be sent", "attention"),
        "not_answering": ("Not answering", "The program did not answer", "attention"),
        "version_not_tested": (
            "Version not tested",
            "{label} {detail} has not been tested with BeatNeat yet",
            "attention",
        ),
        "too_old": ("Update needed", "This build cannot leave files untouched", "attention"),
        "tag_settings": (
            "Check settings",
            "{label} saves managed fields in file tags",
            "attention",
        ),
        "certificate_changed": ("Certificate changed", "Review the new certificate", "attention"),
        "credential_rejected": ("Needs setup", "The password was refused", "attention"),
        # 0.8.63 (Kodi).
        "startup_scan": (
            "Check settings",
            "{label}'s Update library on startup is on",
            "attention",
        ),
        "shared_library": (
            "Clear",
            "Shares its library with another Kodi; written through the first device",
            "ok",
        ),
        # 0.8.64 (JRiver phase 2): a warning, not a failure.
        "history_not_carried": (
            "History not carried",
            "Ratings and plays not carried for {detail}",
            "attention",
        ),
    }
    # 0.8.67: nothing is sent to Navidrome by hand. It reads what changed with its next scan.
    navidrome_words = {
        "ok": ("Up to date", "Every change was read", "ok"),
        "waiting": ("Waiting", "{waiting} not read yet", "neutral"),
        "scan_problem": (
            "Scan problem",
            "Its last scan had a problem. Check that it reaches every library folder",
            "attention",
        ),
        "failed": ("Not read", "Scan now in Settings to try again", "attention"),
    }
    server_needs = {
        "warning": ("Check {label}'s settings: Lidarr can retag shared files", "Check settings…"),
        "failed": ("{label}'s last refresh failed", "Check connection…"),
        "unavailable": ("{label} is not answering", "Check connection…"),
        "partial": ("Some changes did not reach {label}", "Check connection…"),
        "credential_missing": ("Finish setting up {label}", "Finish setup…"),
        "not_configured": ("Finish setting up {label}", "Finish setup…"),
        "waiting": ("{label}: {waiting} waiting", "Send…"),
        "not_answering": ("{label} is not answering", "Check connection…"),
        "version_not_tested": (
            "{label} {detail} has not been tested with BeatNeat yet",
            "Test…",
        ),
        "too_old": ("Update {label} to its newest build", "Test…"),
        "tag_settings": ("Check {label}'s tag settings", "Check settings…"),
        "certificate_changed": ("{label}'s certificate changed", "Test…"),
        "credential_rejected": ("Finish setting up {label}", "Finish setup…"),
        "startup_scan": ("Turn off {label}'s Update library on startup", "Check settings…"),
        "history_not_carried": (
            "{label}: ratings and plays of removed copies not carried ({detail})",
            "Review…",
        ),
        "scan_problem": ("{label}'s last scan had a problem", "Check connection…"),
    }
    for server in providers.other_servers:
        words_of = result_words | navidrome_words if server.label == "Navidrome" else result_words
        state, detail, tone = words_of.get(server.state, words_of["unknown"])
        need, action = server_needs.get(server.state, ("", ""))
        words = {
            "label": server.label,
            "detail": server.detail or "this version",
            "waiting": _plural(server.waiting, "change"),
        }
        detail, need = detail.format(**words), need.format(**words)
        if server.label == "Kodi" and server.state == "too_old":
            detail = "Kodi 18 or older is only read"
        if server.label in {"JRiver", "Kodi"} and server.state in {"clear", "ok"}:
            detail = "Nothing waiting"
        attention = tone == "attention"
        rows.append(
            StatusRow(
                server.label,
                detail,
                state,
                "ok" if tone == "ok" else "attention" if attention else "neutral",
                server.checked_at,
                # 0.8.63 (T1002): JRiver's and Kodi's waiting changes open their own preview.
                f"{server.label.casefold()}_waiting"
                if server.label in {"JRiver", "Kodi"} and server.state == "waiting"
                else "media_servers",
                need=need if attention else "",
                why=f"{detail}." if attention else "",
                action=action if attention else "",
                failing=server.state
                in {
                    "failed",
                    "unavailable",
                    "partial",
                    "not_answering",
                    "certificate_changed",
                    "scan_problem",
                },
                group=_MEDIA,
                icon="tv",
            )
        )


def _library_rows(
    rows: list[StatusRow],
    configuration: HomeConfiguration,
    recovery_configured: bool,
    now: datetime,
    *,
    backup_phase: str = "",
) -> None:
    size = configuration.database_bytes
    rows.append(
        StatusRow(
            "Database",
            "Size unavailable" if size is None else format_bytes(size),
            "Available" if size is not None else "Unavailable",
            "ok" if size is not None else "attention",
            configuration.checked_at,
            "database",
            need="" if size is not None else "The database could not be measured",
            why="" if size is not None else "Home could not read the database file's size.",
            action="" if size is not None else "Show database…",
            failing=size is None,
            group=_LIBRARY,
            icon="database",
        )
    )
    backup = configuration.last_backup
    if backup_phase:
        rows.append(
            StatusRow(
                "Database backup",
                backup_phase,
                "In progress",
                "neutral",
                destination="backups",
                group=_LIBRARY,
                icon="shield",
            )
        )
    elif backup is None:
        # 0.8.59: no backup on record is a need.
        rows.append(
            StatusRow(
                "Database backup",
                "No verified backup has been recorded here",
                "No record",
                "attention",
                configuration.checked_at,
                "backups",
                need="No database backup on record",
                why="Home has no record of a verified backup of the library database. A backup "
                "puts the database back as it was if the file is ever damaged or lost.",
                action="Create backup…",
                group=_LIBRARY,
                icon="shield",
            )
        )
    elif configuration.backup_overdue:
        age = max(1, (now - backup.completed_at).days)
        interval = configuration.backup_warning_days
        due_at = backup.completed_at + timedelta(days=interval)
        rows.append(
            StatusRow(
                "Database backup",
                f"{format_bytes(backup.size_bytes)} · made {_plural(age, 'day')} ago",
                "Overdue",
                "attention",
                configuration.checked_at,
                "backups",
                need="Database backup is overdue",
                why=f"The last verified backup ({format_bytes(backup.size_bytes)}) finished "
                f"{_plural(age, 'day')} ago. Home asks for one every {_plural(interval, 'day')}.",
                due=f"{_plural(age, 'day')} old",
                due_note=f"due since {_short_date(due_at, now)}",
                due_at=due_at,
                action="Create backup…",
                group=_LIBRARY,
                icon="shield",
            )
        )
    else:
        made = freshness(backup.completed_at, now=now).lower()
        rows.append(
            StatusRow(
                "Database backup",
                f"{format_bytes(backup.size_bytes)} · made {made}",
                "Verified",
                "ok",
                configuration.checked_at,
                "backups",
                group=_LIBRARY,
                icon="shield",
            )
        )
    if not recovery_configured:
        rows.append(
            StatusRow(
                "Recovery folder",
                "Choose where BeatNeat keeps backups for Undo",
                "Not set up",
                destination="recovery",
                group=_LIBRARY,
                icon="recovery",
                off=True,
            )
        )
    else:
        usage = configuration.recovery_bytes
        detail = "Waiting for a measurement" if usage is None else f"{format_bytes(usage)} used"
        if configuration.recovery_limit_bytes is not None:
            detail += f" · {format_bytes(configuration.recovery_limit_bytes)} limit"
        percent = configuration.recovery_percent
        near = configuration.recovery_near_limit
        rows.append(
            StatusRow(
                "Recovery folder",
                detail,
                "Not checked" if percent is None else f"{percent:.0f}% of limit",
                "attention" if near else "ok" if percent is not None else "neutral",
                configuration.recovery_checked_at,
                "recovery",
                need="The recovery folder is near its limit" if near else "",
                why=f"{percent:.0f}% of its limit is in use ({detail})."
                if near and percent is not None
                else "",
                action="Check space…" if near else "",
                group=_LIBRARY,
                icon="recovery",
                off=percent is None,
                share=percent,
            )
        )
    shares = [
        (label, free)
        for label, free in (
            ("Library", configuration.library_free_percent),
            ("Data", configuration.data_free_percent),
        )
        if free is not None
    ]
    space = [f"{label} {free:g}% free" for label, free in shares]
    # 0.8.59: a drive below the cache space warning is a need.
    warning = configuration.space_warning_percent
    low = [(label, free) for label, free in shares if free < warning]
    if low:
        drives = " and ".join(
            f"the {'library' if label == 'Library' else 'data folder'}'s drive has {free:g}%"
            for label, free in low
        )
        rows.append(
            StatusRow(
                "Disk space",
                " · ".join(space),
                "Low",
                "attention",
                configuration.checked_at,
                "disk_space",
                need="Disk space is low",
                why=f"{drives[:1].upper()}{drives[1:]} free. Home asks below {warning:g}% "
                "(Cache volume: warn below); writes need room for their backups.",
                action="Space settings…",
                group=_LIBRARY,
                icon="gauge",
            )
        )
        return
    rows.append(
        StatusRow(
            "Disk space",
            " · ".join(space) or "Measurements unavailable",
            "Measured" if space else "Not checked",
            "ok" if space else "neutral",
            checked_at=configuration.checked_at if space else None,
            destination="database",
            group=_LIBRARY,
            icon="gauge",
            off=not space,
        )
    )


def _identification_rows(
    rows: list[StatusRow], configuration: HomeConfiguration, now: datetime
) -> None:
    version = configuration.fpcalc_version
    missing = configuration.fpcalc_available is False
    outdated = configuration.fpcalc_outdated
    if version:
        text = f"Chromaprint {version}"
    elif missing:
        text = "Chromaprint executable unavailable"
    else:
        text = "Chromaprint version unavailable"
    need = why = ""
    if missing:
        state, need = "Unavailable", "Install fpcalc to fingerprint tracks"
        why = "BeatNeat could not find Chromaprint's fpcalc program, so tracks cannot be "
        why += "fingerprinted."
    elif outdated:
        state, need = "Update fpcalc", "Update fpcalc to fingerprint tracks"
        why = f"Fingerprints need a newer Chromaprint than {version}."
    else:
        state = "Ready" if version else "Not checked"
    rows.append(
        StatusRow(
            "Fingerprints",
            text,
            state,
            "attention" if need else "ok" if version else "neutral",
            configuration.checked_at,
            # A missing or old fpcalc opens its program setting; the key has its own row.
            "acoustid",
            need=need,
            why=why,
            action="Choose fpcalc…" if need else "",
            group=_IDENTIFICATION,
            icon="waveform",
            off=not need and not version,
        )
    )
    key = configuration.acoustid_key_configured
    if key is True or (key is False and configuration.acoustid_days_left is not None):
        days = configuration.acoustid_days_left or 0
        deadline = now.astimezone().date() + timedelta(days=days)
        warning = configuration.acoustid_warning and not key
        if key:
            row = StatusRow(
                "AcoustID user API key",
                "Your user API key is saved",
                "Saved",
                "ok",
                configuration.checked_at,
                "acoustid_key",
                group=_IDENTIFICATION,
                icon="key",
            )
        elif warning:
            ahead = days > 0
            row = StatusRow(
                "AcoustID user API key",
                "Needed for sound identification",
                f"{days:,} days" if ahead else "Key required",
                "attention",
                configuration.checked_at,
                "acoustid_connect",
                need="Add your AcoustID user API key",
                why=CONNECT_NOTICE,
                due=f"{_plural(days, 'day')} left" if ahead else "Key required",
                due_note=f"due {deadline.day} {deadline:%b} {deadline.year}" if ahead else "",
                due_at=datetime.combine(deadline, time.min).astimezone() if ahead else None,
                action=CONNECT_ACTION,
                group=_IDENTIFICATION,
                icon="key",
            )
        else:
            row = StatusRow(
                "AcoustID user API key",
                "Needed for sound identification",
                "Not set",
                checked_at=configuration.checked_at,
                destination="acoustid_key",
                group=_IDENTIFICATION,
                icon="key",
            )
        rows.append(row)
    rows.append(
        StatusRow(
            "Assistant",
            configuration.assistant_label,
            "Off" if configuration.assistant_label == "Not configured" else "Configured",
            destination="assistant",
            group=_IDENTIFICATION,
            icon="sparkle",
            off=configuration.assistant_label == "Not configured",
        )
    )


def coverage_rows(
    status: Mapping[str, Any] | None, *, now: datetime | None = None
) -> tuple[StatusRow, ...]:
    """The library coverage needs (the Library page's coverage notice, 0.8.60): the roots that
    need a rescan, with Scan library roots, and a coverage check that is due, with Check
    coverage. Nothing before the first read or when nothing is needed."""

    if status is None:
        return ()
    now = now or datetime.now(UTC)
    rows: list[StatusRow] = []
    roots = [item for item in status.get("roots") or [] if isinstance(item, Mapping)]
    rescan = rescan_need(status)
    if rescan is not None:
        need, why = rescan
        pending = [item for item in roots if not item.get("covered")]
        scans = [timestamp(item.get("last_whole_scan")) for item in pending]
        known = [moment for moment in scans if moment is not None]
        oldest = min(known) if known and len(known) == len(scans) else None
        to_scan = [item for item in status.get("roots_to_scan") or [] if isinstance(item, Mapping)]
        detail = (
            str(to_scan[0].get("path") or "")
            if len(to_scan) == 1
            else _plural(len(to_scan), "root")
        )
        age = max(1, (now - oldest).days) if oldest is not None else 0
        rows.append(
            StatusRow(
                "Library scan",
                detail,
                "Rescan needed",
                "attention",
                destination=RESCAN_DESTINATION,
                need=need,
                why=why,
                # Its age: since the last whole scan, when every root has one on record.
                due=f"{_plural(age, 'day')} old" if oldest is not None else "",
                due_note=f"last whole scan {_short_date(oldest, now)}" if oldest else "",
                due_at=oldest,
                action="Scan library roots",
                group=_LIBRARY,
                icon="search",
            )
        )
    check = coverage_check_need(status)
    if check is not None:
        need, why = check
        details = status.get("coverage_check")
        oldest = (
            timestamp(details.get("oldest_whole_scan")) if isinstance(details, Mapping) else None
        )
        age = max(1, (now - oldest).days) if oldest is not None else 0
        rows.append(
            StatusRow(
                "Library coverage",
                f"Last whole scan {_short_date(oldest, now)}" if oldest else "No whole scan",
                "Check due",
                "attention",
                destination=COVERAGE_CHECK_DESTINATION,
                need=need,
                why=why,
                due=f"{_plural(age, 'day')} old" if oldest is not None else "",
                due_at=oldest,
                action="Check coverage",
                group=_LIBRARY,
                icon="search",
            )
        )
    return tuple(rows)


def run_eta(seconds: float | None) -> str:
    return "" if seconds is None else f" · {eta_text(seconds)}"
