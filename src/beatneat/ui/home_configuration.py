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

from collections.abc import Mapping, Sequence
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
from beatneat.messages import viewing_draft
from beatneat.ui import messages_moved_folder as moved_words
from beatneat.ui import messages_writer_access as access
from beatneat.ui import review_messages as msg
from beatneat.ui.acoustid_link_dialog import CONNECT_ACTION, CONNECT_NOTICE
from beatneat.ui.charts import format_bytes
from beatneat.ui.home_dashboard import StatusRow, freshness
from beatneat.ui.journal_time import short_time_text
from beatneat.ui.library_coverage_notice import coverage_check_need, rescan_need

# Home's destinations of the coverage needs' Fix buttons (``ui/shell_wiring.py``).
RESCAN_DESTINATION = "library_rescan"
COVERAGE_CHECK_DESTINATION = "library_coverage_check"
# 0.9.13: opens the window Music folder moved; the folder follows the colon.
MOVED_FOLDER_DESTINATION = "library_moved_folder:"

_LIBRARY = "Library & storage"
_IDENTIFICATION = "Identification"
_MEDIA = "Media servers"
_COMPUTER = "This computer"


def _plural(count: int, word: str) -> str:
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def _short_date(moment: datetime, now: datetime) -> str:
    """A local date: "24 Nov", with the year when it is not this year ("24 Nov 2025")."""

    day = moment.astimezone().date()
    if viewing_draft():
        return msg.HOME_DATE(date=day)
    text = f"{day.day} {day:%b}"
    return text if day.year == now.astimezone().year else f"{text} {day.year}"


def _since(moment: datetime | None, now: datetime) -> str:
    """When an outage began, in local time: "since 9:12 AM" today (the user's short time
    format), "since 24 Nov" before."""

    if moment is None:
        return ""
    local = moment.astimezone()
    if local.date() == now.astimezone().date():
        return msg.HOME_SINCE(when=short_time_text(moment))
    return msg.HOME_SINCE(when=_short_date(moment, now))


def configuration_rows(
    configuration: HomeConfiguration,
    runtime: HomeRuntime | None,
    providers: HomeProviderHealth | None,
    *,
    read_only: bool,
    recovery_configured: bool,
    plex_updates_waiting: int = 0,
    backup_phase: str = "",
    stopped_here: bool = False,
    now: datetime | None = None,
) -> tuple[StatusRow, ...]:
    """Home's rows. ``stopped_here``: this window took writing over and so stopped the server; it
    starts it again itself, and that is no trouble to report (0.9.13)."""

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
                refusal or msg.HOME_READ_ONLY_DETAIL() if read_only else msg.HOME_WRITE_DETAIL(),
                msg.HOME_READONLY() if read_only else msg.HOME_WRITE_READY(),
                "attention" if read_only else "ok",
                checked,
                "writer",
                need=msg.HOME_READONLY_NEED() if read_only else "",
                why=refusal or msg.HOME_READONLY_WHY() if read_only else "",
                action=msg.HOME_ACTIVITY_OPEN() if read_only else "",
                group=_COMPUTER,
                icon="pencil",
            )
        )
        detail = msg.HOME_START_HTTP()
        if api:
            detail = msg.HOME_SERVING()
            if runtime.server_version:
                detail += f" · v{runtime.server_version}"
            if runtime.server_started_at:
                detail += " · " + msg.HOME_STARTED(
                    age=freshness(runtime.server_started_at, now=now).lower()
                )
        stopped = runtime.api_seen and not api and not stopped_here
        if stopped_here and not api:
            detail = access.WRITER_ACCESS_DETAIL(give=access.WRITER_ACCESS_GIVE())
        rows.append(
            StatusRow(
                "Server",
                msg.HOME_WAS_SERVING() if stopped else detail,
                msg.HOME_RUNNING()
                if api
                else msg.HOME_OFFLINE()
                if stopped
                else msg.HOME_INACTIVE(),
                "ok" if api else "attention" if stopped else "neutral",
                checked,
                "server",
                need=msg.HOME_STOPPED() if stopped else "",
                why=msg.HOME_STOPPED_TIP() if stopped else "",
                action=msg.HOME_SHOW_RUNS() if stopped else "",
                failing=stopped,
                group=_COMPUTER,
                icon="terminal",
                off=not api and not stopped,
                informational=not api and not stopped,
            )
        )
    if providers is not None:
        mirror = providers.musicbrainz
        if mirror.using_public_fallback or mirror.state == "unavailable":
            rows.append(
                StatusRow(
                    "MusicBrainz",
                    msg.HOME_MIRROR_FALLBACK()
                    if mirror.using_public_fallback
                    else msg.HOME_NO_MIRROR_ANSWER(),
                    msg.HOME_FALLBACK() if mirror.using_public_fallback else msg.HOME_UNAVAILABLE(),
                    "attention",
                    mirror.checked_at,
                    "mirror",
                    need=msg.HOME_MIRROR_DOWN(),
                    why=msg.HOME_MIRROR_UNTIL()
                    if mirror.using_public_fallback
                    else msg.HOME_MIRROR_FAILED(),
                    due=_since(mirror.since, now),
                    due_at=mirror.since,
                    action=msg.HOME_CHECK_MIRROR(),
                    failing=True,
                    group=_IDENTIFICATION,
                    icon="servers",
                )
            )
        else:
            detail, state, off = {
                "off": (msg.HOME_NO_MIRROR(), msg.HOME_PUBLIC(), False),
                "ok": (msg.HOME_ANSWERED_MIRROR(), msg.HOME_ANSWERING(), False),
            }.get(mirror.state, (msg.HOME_WAIT_CHECK(), msg.HOME_NOT_CHECKED(), True))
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
                    informational=mirror.state == "off",
                )
            )
    _media_rows(rows, providers, plex_updates_waiting, now)
    _library_rows(rows, configuration, recovery_configured, now, backup_phase=backup_phase)
    _identification_rows(rows, configuration, now)
    rows.append(
        StatusRow(
            "Settings profile",
            f"{configuration.settings_profile} · "
            + msg.HOME_CHANGED(n=configuration.settings_changes),
            msg.HOME_CHANGED(n=configuration.settings_changes),
            destination="profile",
            informational=runtime is not None and providers is not None,
            group=_COMPUTER,
            icon="sliders",
        )
    )
    version = configuration.newer_version
    rows.append(
        StatusRow(
            "Application updates",
            msg.HOME_VERSION_AVAILABLE(version=__version__, next=version)
            if version
            else msg.HOME_VERSION_LATEST(version=__version__)
            if configuration.update_checked_at
            else msg.HOME_VERSION(version=__version__),
            msg.HOME_UPDATE_AVAILABLE()
            if version
            else msg.HOME_UP_TO_DATE()
            if configuration.update_checked_at
            else msg.HOME_NOT_CHECKED(),
            "attention" if version else "ok" if configuration.update_checked_at else "neutral",
            configuration.update_checked_at,
            "updates",
            need=msg.HOME_NEW_VERSION(version=version) if version else "",
            why=msg.HOME_YOUR_VERSION(version=__version__) if version else "",
            action=msg.HOME_OPEN_UPDATES() if version else "",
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
    waiting = msg.HOME_WAITING_UPDATE(n=plex_updates_waiting) if plex_updates_waiting else ""
    if plex.state == "unavailable":
        rows.append(
            StatusRow(
                "Plex",
                msg.HOME_SERVER_NO_ANSWER() + (f" · {waiting}" if plex_updates_waiting else ""),
                msg.HOME_UNAVAILABLE(),
                "attention",
                plex.checked_at,
                "plex",
                need=msg.HOME_PLEX_DOWN(),
                why=msg.HOME_LAST_FAILED()
                + (
                    " " + msg.HOME_WAITING_SEND(n=plex_updates_waiting)
                    if plex_updates_waiting
                    else ""
                ),
                due=_since(plex.since, now),
                due_at=plex.since,
                action=msg.HOME_CHECK_CONNECTION(),
                failing=True,
                group=_MEDIA,
                icon="plex",
            )
        )
    elif plex.state == "ok":
        rows.append(
            StatusRow(
                "Plex",
                msg.HOME_ANSWER(),
                msg.HOME_ANSWERING(),
                "ok",
                plex.checked_at,
                "plex",
                group=_MEDIA,
                icon="plex",
                tag=waiting,
            )
        )
    else:
        rows.append(
            StatusRow(
                "Plex",
                msg.HOME_NO_SERVER() if plex.state == "off" else msg.HOME_NO_CHECK(),
                msg.HOME_OFF() if plex.state == "off" else msg.HOME_NOT_CHECKED(),
                destination="plex",
                group=_MEDIA,
                icon="plex",
                off=True,
                informational=plex.state == "off",
            )
        )
    if not providers.other_servers:
        rows.append(
            StatusRow(
                "Other media servers",
                msg.HOME_NO_ENABLED(),
                msg.HOME_OFF(),
                destination="media_servers",
                informational=True,
                group=_MEDIA,
                icon="tv",
                off=True,
            )
        )
    result_words = {
        "unknown": (msg.HOME_CONFIGURED, msg.HOME_NO_REFRESH, "neutral"),
        "accepted": (msg.HOME_REFRESH_SENT, msg.HOME_ACCEPTED, "ok"),
        "clear": (msg.HOME_CLEAR, msg.HOME_NO_SHARED, "ok"),
        "ok": (msg.HOME_CLEAR, msg.HOME_NO_SHARED, "ok"),
        "warning": (msg.HOME_CHECK_SETTINGS, msg.HOME_LIDARR, "attention"),
        "failed": (msg.HOME_UNAVAILABLE, msg.HOME_REFRESH_FAILED, "attention"),
        "unavailable": (msg.HOME_UNAVAILABLE, msg.HOME_NO_RESPONSE, "attention"),
        "partial": (msg.HOME_PARTIAL, msg.HOME_PARTIAL_DETAIL, "attention"),
        "unmapped": (msg.HOME_UNMAPPED, msg.HOME_UNMAPPED_DETAIL, "neutral"),
        "deferred": (msg.HOME_DEFERRED, msg.HOME_SCAN_ACTIVE, "neutral"),
        "credential_missing": (msg.HOME_NEEDS_SETUP, msg.HOME_STORE_CREDENTIAL, "attention"),
        "not_configured": (msg.HOME_NEEDS_SETUP, msg.HOME_COMPLETE_CONNECTION, "attention"),
        # 0.8.63 (JRiver Media Center).
        "waiting": (msg.HOME_WAITING_STATE, msg.HOME_WAITING_CHANGES, "attention"),
        "not_answering": (msg.HOME_NOT_ANSWERING, msg.HOME_PROGRAM_DOWN, "attention"),
        "version_not_tested": (
            msg.HOME_UNTESTED,
            msg.HOME_UNTESTED_DETAIL,
            "attention",
        ),
        "too_old": (msg.HOME_NEEDS_UPDATE, msg.HOME_TOUCHES_FILES, "attention"),
        "tag_settings": (
            msg.HOME_CHECK_SETTINGS,
            msg.HOME_MANAGED_TAGS,
            "attention",
        ),
        "certificate_changed": (msg.HOME_CERTIFICATE, msg.HOME_REVIEW_CERTIFICATE, "attention"),
        "credential_rejected": (msg.HOME_NEEDS_SETUP, msg.HOME_REFUSED, "attention"),
        # 0.8.63 (Kodi).
        "startup_scan": (
            msg.HOME_CHECK_SETTINGS,
            msg.HOME_STARTUP_SCAN,
            "attention",
        ),
        "shared_library": (
            msg.HOME_CLEAR,
            msg.HOME_SHARED_KODI,
            "ok",
        ),
        # 0.8.64 (JRiver phase 2): a warning, not a failure.
        "history_not_carried": (
            msg.HOME_NO_HISTORY_TRANSFER,
            msg.HOME_HISTORY_DETAIL,
            "attention",
        ),
    }
    # 0.8.67: nothing is sent to Navidrome by hand. It reads what changed with its next scan.
    navidrome_words = {
        "ok": (msg.HOME_UP_TO_DATE, msg.HOME_ALL_READ, "ok"),
        "waiting": (msg.HOME_WAITING_STATE, msg.HOME_NOT_READ_YET, "neutral"),
        "scan_problem": (
            msg.HOME_SCAN_PROBLEM,
            msg.HOME_SCAN_PROBLEM_DETAIL,
            "attention",
        ),
        "failed": (msg.HOME_NOT_READ, msg.HOME_SCAN_NOW, "attention"),
    }
    server_needs = {
        "warning": (msg.HOME_LIDARR_CHECK, msg.HOME_CHECK_OPEN),
        "failed": (msg.HOME_REFRESH_FAILURE, msg.HOME_CHECK_CONNECTION),
        "unavailable": (msg.HOME_LABEL_DOWN, msg.HOME_CHECK_CONNECTION),
        "partial": (msg.HOME_NOT_SENT, msg.HOME_CHECK_CONNECTION),
        "credential_missing": (msg.HOME_FINISH_SETUP, msg.HOME_FINISH_SETUP_ACTION),
        "not_configured": (msg.HOME_FINISH_SETUP, msg.HOME_FINISH_SETUP_ACTION),
        "waiting": (msg.HOME_LABEL_WAITING, msg.HOME_SEND),
        "not_answering": (msg.HOME_LABEL_DOWN, msg.HOME_CHECK_CONNECTION),
        "version_not_tested": (
            msg.HOME_UNTESTED_DETAIL,
            msg.HOME_TEST,
        ),
        "too_old": (msg.HOME_UPDATE_LABEL, msg.HOME_TEST),
        "tag_settings": (msg.HOME_CHECK_TAGS, msg.HOME_CHECK_OPEN),
        "certificate_changed": (msg.HOME_CERT_CHANGED, msg.HOME_TEST),
        "credential_rejected": (msg.HOME_FINISH_SETUP, msg.HOME_FINISH_SETUP_ACTION),
        "startup_scan": (msg.HOME_TURN_OFF, msg.HOME_CHECK_OPEN),
        "history_not_carried": (
            msg.HOME_REMOVED_HISTORY,
            msg.HOME_REVIEW_OPEN,
        ),
        "scan_problem": (msg.HOME_LAST_SCAN_PROBLEM, msg.HOME_CHECK_CONNECTION),
    }
    for server in providers.other_servers:
        words_of = result_words | navidrome_words if server.label == "Navidrome" else result_words
        state_msg, detail_msg, tone = words_of.get(server.state, words_of["unknown"])
        need_msg, action_msg = server_needs.get(server.state, (None, None))
        words = {
            "label": server.label,
            "detail": server.detail or msg.HOME_THIS_VERSION(),
            "waiting": msg.HOME_CHANGE_COUNT(n=server.waiting),
        }
        state = state_msg()
        detail = detail_msg(**{key: words[key] for key in detail_msg.fields})
        need = need_msg(**{key: words[key] for key in need_msg.fields}) if need_msg else ""
        action = action_msg() if action_msg else ""
        if server.label == "Kodi" and server.state == "too_old":
            detail = msg.HOME_KODI()
        if server.label in {"JRiver", "Kodi"} and server.state in {"clear", "ok"}:
            detail = msg.HOME_NOTHING()
        if server.state == "unknown" and server.detail == "no_local_changes":
            from beatneat.ui import messages_home

            detail = messages_home.NONE_WAITING()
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
                else server.label.casefold()
                if server.label in {"Jellyfin", "Emby", "Navidrome", "JRiver", "Kodi", "Lidarr"}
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
            msg.HOME_SIZE_MISSING() if size is None else format_bytes(size),
            msg.HOME_AVAILABLE() if size is not None else msg.HOME_UNAVAILABLE(),
            "ok" if size is not None else "attention",
            configuration.checked_at,
            "database",
            need="" if size is not None else msg.HOME_DB_MISSING(),
            why="" if size is not None else msg.HOME_DB_WHY(),
            action="" if size is not None else msg.HOME_SHOW_DB(),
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
                msg.HOME_IN_PROGRESS(),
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
                msg.HOME_NO_BACKUP(),
                msg.HOME_NO_RECORD(),
                "attention",
                configuration.checked_at,
                "backups",
                need=msg.HOME_BACKUP_NEEDED(),
                why=msg.HOME_BACKUP_WHY(),
                action=msg.HOME_BACKUP_CREATE(),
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
                msg.HOME_MADE(amount=format_bytes(backup.size_bytes), age=msg.HOME_DAYS_AGO(n=age)),
                msg.HOME_OVERDUE(),
                "attention",
                configuration.checked_at,
                "backups",
                need=msg.HOME_BACKUP_OVERDUE(),
                why=msg.HOME_BACKUP_LATE(
                    amount=format_bytes(backup.size_bytes),
                    age=msg.HOME_DAYS_AGO(n=age),
                    interval=msg.HOME_DAYS(n=interval),
                ),
                due=msg.HOME_AGE(n=age),
                due_note=msg.HOME_DUE_SINCE(when=_short_date(due_at, now)),
                due_at=due_at,
                action=msg.HOME_BACKUP_CREATE(),
                group=_LIBRARY,
                icon="shield",
            )
        )
    else:
        made = freshness(backup.completed_at, now=now).lower()
        rows.append(
            StatusRow(
                "Database backup",
                msg.HOME_MADE(amount=format_bytes(backup.size_bytes), age=made),
                msg.HOME_VERIFIED(),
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
                msg.HOME_CHOOSE_RECOVERY(),
                msg.HOME_NOT_SETUP(),
                destination="recovery",
                group=_LIBRARY,
                icon="recovery",
                off=True,
            )
        )
    else:
        usage = configuration.recovery_bytes
        detail = (
            msg.HOME_WAIT_MEASURE() if usage is None else msg.HOME_USED(amount=format_bytes(usage))
        )
        if configuration.recovery_limit_bytes is not None:
            detail += " · " + msg.HOME_LIMIT(
                amount=format_bytes(configuration.recovery_limit_bytes)
            )
        percent = configuration.recovery_percent
        near = configuration.recovery_near_limit
        rows.append(
            StatusRow(
                "Recovery folder",
                detail,
                msg.HOME_NOT_CHECKED()
                if percent is None
                else msg.HOME_LIMIT_PERCENT(percent=round(percent)),
                "attention" if near else "ok" if percent is not None else "neutral",
                configuration.recovery_checked_at,
                "recovery",
                need=msg.HOME_NEAR_LIMIT() if near else "",
                why=msg.HOME_NEAR_DETAIL(percent=round(percent), detail=detail)
                if near and percent is not None
                else "",
                action=msg.HOME_CHECK_SPACE() if near else "",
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
    space = [
        (msg.HOME_FREE_LIBRARY if label == "Library" else msg.HOME_FREE_DATA)(percent=free)
        if viewing_draft()
        else f"{label} {free:g}% free"
        for label, free in shares
    ]
    # 0.8.59: a drive below the cache space warning is a need.
    warning = configuration.space_warning_percent
    low = [(label, free) for label, free in shares if free < warning]
    if low:
        drives = " and ".join(
            f"the {'library' if label == 'Library' else 'data folder'}'s drive has {free:g}%"
            for label, free in low
        )
        affected = " · ".join(
            detail for detail, (_, free) in zip(space, shares, strict=True) if free < warning
        )
        rows.append(
            StatusRow(
                "Disk space",
                " · ".join(space),
                msg.HOME_LOW(),
                "attention",
                configuration.checked_at,
                "disk_space",
                need=msg.HOME_SPACE_LOW(),
                why=msg.HOME_SPACE_WARNING(
                    drives=affected if viewing_draft() else drives[:1].upper() + drives[1:],
                    warning=warning,
                ),
                action=msg.HOME_SPACE_SETTINGS(),
                group=_LIBRARY,
                icon="gauge",
            )
        )
        return
    rows.append(
        StatusRow(
            "Disk space",
            " · ".join(space) or msg.HOME_NO_MEASURE(),
            msg.HOME_MEASURED_STATE() if space else msg.HOME_NOT_CHECKED(),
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
    needs_setup = missing or outdated
    if version:
        text = f"Chromaprint {version}"
    elif missing:
        text = msg.HOME_NO_FPCALC()
    else:
        text = msg.HOME_NO_VERSION()
    need = why = ""
    if missing:
        state, need = msg.HOME_UNAVAILABLE(), msg.HOME_INSTALL_FPCALC()
        why = msg.HOME_MISSING_FPCALC()
    elif outdated:
        state, need = msg.HOME_UPDATE_FPCALC(), msg.HOME_UPDATE_FINGERPRINTS()
        why = msg.HOME_VERSION_NEEDED(version=str(version))
    else:
        state = msg.HOME_WRITE_READY() if version else msg.HOME_NOT_CHECKED()
    rows.append(
        StatusRow(
            "Fingerprints",
            text,
            state,
            "attention" if needs_setup else "ok" if version else "neutral",
            configuration.checked_at,
            # A missing or old fpcalc opens its program setting; the key has its own row.
            "acoustid",
            need=need,
            why=why,
            action=msg.HOME_CHOOSE_FPCALC() if needs_setup else "",
            group=_IDENTIFICATION,
            icon="waveform",
            off=not needs_setup and not version,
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
                msg.HOME_KEY_SAVED(),
                msg.HOME_SAVED(),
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
                msg.HOME_SOUND_ID(),
                (msg.HOME_DAYS(n=days) if viewing_draft() else f"{days:,} days")
                if ahead
                else msg.HOME_KEY_REQUIRED(),
                "attention",
                configuration.checked_at,
                "acoustid_connect",
                need=msg.HOME_ADD_KEY(),
                why=msg.HOME_CONNECT_NOTE() if viewing_draft() else CONNECT_NOTICE,
                due=msg.HOME_DAYS_LEFT(n=days) if ahead else msg.HOME_KEY_REQUIRED(),
                due_note=msg.HOME_DEADLINE(
                    when=msg.HOME_DATE(date=deadline)
                    if viewing_draft()
                    else f"{deadline.day} {deadline:%b} {deadline.year}"
                )
                if ahead
                else "",
                due_at=datetime.combine(deadline, time.min).astimezone() if ahead else None,
                action=msg.HOME_CONNECT() if viewing_draft() else CONNECT_ACTION,
                group=_IDENTIFICATION,
                icon="key",
            )
        else:
            row = StatusRow(
                "AcoustID user API key",
                msg.HOME_SOUND_ID(),
                msg.HOME_UNSET(),
                checked_at=configuration.checked_at,
                destination="acoustid_key",
                group=_IDENTIFICATION,
                icon="key",
            )
        rows.append(row)
    rows.append(
        StatusRow(
            "Assistant",
            msg.HOME_NOT_CONFIGURED()
            if configuration.assistant_label == "Not configured"
            else configuration.assistant_label,
            msg.HOME_OFF()
            if configuration.assistant_label == "Not configured"
            else msg.HOME_CONFIGURED(),
            destination="assistant",
            group=_IDENTIFICATION,
            icon="sparkle",
            off=configuration.assistant_label == "Not configured",
            informational=True,
        )
    )


def moved_folder_rows(folders: Sequence[Mapping[str, Any]]) -> tuple[StatusRow, ...]:
    """A library folder without its songs (0.9.13). A drive that may only be disconnected is
    named when its songs were found at another place, not each time it is off."""

    rows = []
    for folder in folders:
        places = folder["places"]
        if folder["may_be_disconnected"] and not places:
            continue
        path = str(folder["folder"])
        rows.append(
            StatusRow(
                moved_words.MOVED_HOME_ROW(),
                path,
                moved_words.MOVED_HOME_STATE(),
                "attention",
                destination=MOVED_FOLDER_DESTINATION + path,
                need=moved_words.MOVED_HOME_NEED(folder=path),
                why=moved_words.MOVED_HOME_MOVED(place=places[0]["folder"])
                if places
                else moved_words.MOVED_HOME_GONE(),
                action=moved_words.MOVED_HOME_ACTION(),
                group=_LIBRARY,
                icon="search",
            )
        )
    return tuple(rows)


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
                msg.HOME_RESCAN(),
                "attention",
                destination=RESCAN_DESTINATION,
                need=need,
                why=why,
                # Its age: since the last whole scan, when every root has one on record.
                due=msg.HOME_AGE(n=age) if oldest is not None else "",
                due_note=f"last whole scan {_short_date(oldest, now)}" if oldest else "",
                due_at=oldest,
                action=msg.HOME_SCAN_ROOTS(),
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
                f"Last whole scan {_short_date(oldest, now)}"
                if oldest
                else msg.HOME_NO_WHOLE_SCAN(),
                msg.HOME_DUE(),
                "attention",
                destination=COVERAGE_CHECK_DESTINATION,
                need=need,
                why=why,
                due=msg.HOME_AGE(n=age) if oldest is not None else "",
                due_at=oldest,
                action=msg.HOME_CHECK_COVERAGE(),
                group=_LIBRARY,
                icon="search",
            )
        )
    return tuple(rows)


def run_eta(seconds: float | None) -> str:
    return "" if seconds is None else f" · {eta_text(seconds)}"
