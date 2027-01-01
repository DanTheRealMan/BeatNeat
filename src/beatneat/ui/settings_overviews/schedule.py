"""Home's next starts and the background checks without a fixed start time."""

from beatneat.application.home_status import ScheduledCheck
from beatneat.application.manifest_schedule import DAYS
from beatneat.application.overnight_measure import OvernightSettings
from beatneat.application.overnight_measure_home import DESTINATION
from beatneat.config import UserSettings
from beatneat.messages import display_date, display_locale, display_time
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui import review_messages as home
from beatneat.ui.settings_overviews.row import Row, state

_JOBS = {
    "intake_settings": (msg.INTAKE, "intake_check_schedule", msg.SERVER),
    "deep_checkup": (msg.DEEP, "library_checkup_deep_schedule", msg.WRITER),
    DESTINATION: (msg.OVERNIGHT, "overnight_measure", msg.WRITER),
    "manifest": (msg.MANIFEST, "library_manifest_check_schedule", msg.SERVER),
    "accuracy_report": (msg.OVERVIEW_ACCURACY, "accuracy_report_schedule", msg.SERVER),
    "updates": (msg.UPDATES, "update_check_schedule", msg.EITHER),
    "sqlite_update": (msg.SQLITE, "update_check_schedule", msg.EITHER),
    "player_history": (msg.PLAYER_HISTORY, "media_server_history_copy", msg.SERVER),
    "player_retry": (msg.PLAYER_RETRY, "jriver_update_mode", msg.SERVER),
}
_WHERE = {"server": msg.SERVER, "this_computer": msg.DESKTOP, "writer": msg.WRITER}
_CADENCE = {
    item.text: item for item in (home.HOME_DAILY, home.HOME_WEEKLY_CADENCE, home.HOME_HOURLY)
}


def rows(s: UserSettings, checks: tuple[ScheduledCheck, ...] | None = None) -> tuple[Row, ...]:
    due = {c.destination: c for c in checks or () if c.destination in _JOBS}
    result = [Row("", msg.TIMING())] if checks is not None else []
    # A scheduled Home row already accounts for the availability of the mood add-on.
    window = OvernightSettings.of(s, mood_available=True)
    for key in dict.fromkeys((*due, *_JOBS)):
        title, field, where = _JOBS[key]
        check = due.get(key)
        if checks is None:
            result.append(Row(field, title()))
            continue
        if check is None:
            result.append(Row(field, " · ".join((title(), where(), msg.NONE_DUE()))))
            continue
        at = check.at.astimezone()
        location = where if key in ("updates", "sqlite_update") else _WHERE[check.runs_on]
        parts = [title(), location(), display_date(at.date()), display_time(at)]
        if check.cadence in _CADENCE:
            parts.append(_CADENCE[check.cadence]())
        others = [
            _JOBS[k][0]()
            for k, c in due.items()
            if k != key
            and c.at.replace(second=0, microsecond=0) == check.at.replace(second=0, microsecond=0)
        ]
        if others:
            parts.append(msg.TOGETHER(jobs=", ".join(others)))
        if key != DESTINATION and DESTINATION in due and window.window_containing(at) is not None:
            parts.append(msg.DURING())
        result.append(Row(field, " · ".join(parts)))
    result.extend(
        (
            Row("intake_check_time", msg.AT_TIME(job=msg.INTAKE(), time=s.intake_check_time), True),
            Row(
                "library_manifest_check_day",
                msg.WEEKDAY(
                    day=display_locale().dayName(DAYS.index(s.library_manifest_check_day) + 1)
                ),
                True,
            ),
            Row(
                "library_manifest_check_time",
                msg.AT_TIME(job=msg.MANIFEST(), time=s.library_manifest_check_time),
                True,
            ),
            Row("accuracy_report_day", msg.MONTH_DAY(day=str(s.accuracy_report_day)), True),
            Row(
                "accuracy_report_time",
                msg.AT_TIME(job=msg.OVERVIEW_ACCURACY(), time=s.accuracy_report_time),
                True,
            ),
            Row(
                "overnight_measure_start",
                msg.WINDOW(start=s.overnight_measure_start, end=s.overnight_measure_end),
                True,
            ),
            Row("overnight_measure_end", msg.END_TIME(time=s.overnight_measure_end), True),
        )
    )
    if checks is None:
        return (
            Row("", msg.OVERVIEW_UNAVAILABLE()),
            *result,
            *(r for r in _background(s) if r.field),
        )
    return (*result, *_background(s))


def _background(s: UserSettings) -> tuple[Row, ...]:
    plex = s.plex_enabled
    again = {"manual": msg.OFF, "weekly": home.HOME_WEEKLY_CADENCE, "monthly": msg.MONTHLY}
    return (
        Row("kodi_update_mode", msg.RETRY_KODI(), True),
        Row("", msg.CHECKS()),
        Row(
            "plex_plays_read_all_again",
            msg.PLAY_CHECK(
                state=state(plex),
                cadence=again[s.plex_plays_read_all_again]() if plex else msg.OFF(),
            ),
        ),
        Row(
            "plex_nightly_followup",
            msg.NIGHT_CHECK(
                start=s.overnight_measure_start,
                end=s.overnight_measure_end,
                state=state(plex and s.plex_nightly_followup and s.plex_sync_mode == "automatic"),
            ),
        ),
        Row(
            "",
            msg.COPIES_CHECK(start=s.overnight_measure_start, end=s.overnight_measure_end),
        ),
        Row(
            "plex_post_scan_sweep", msg.SWEEP(state=state(plex and s.plex_post_scan_sweep != "off"))
        ),
        Row(
            "playlist_index_check_mode",
            msg.INDEX_CHECK(state=state(s.playlist_index_check_mode == "background")),
        ),
        Row("sound_new_songs", msg.SCHEDULE_SOUND_CHECK(state=state(s.sound_new_songs != "no"))),
        Row("", msg.TAG_CHECK()),
        Row("", msg.STATS_CHECK()),
        Row("library_checkup", msg.IDLE_CHECK(state=state(s.library_checkup == "idle_changes"))),
        Row(
            "library_rescan_after_rule_change",
            msg.RULE_CHECK(state=state(s.library_rescan_after_rule_change == "automatic")),
            True,
        ),
        Row(
            "media_server_navidrome",
            msg.SCAN_CHECK(state=state(s.media_server_navidrome.enabled)),
            True,
        ),
        Row("plex_enabled", msg.RESTORED_CHECK(state=state(plex)), True),
        Row("operation_run_retention_days", msg.SCHEDULE_RUN_CHECK(), True),
        Row(
            "operation_runs_resume_after_outage",
            msg.STORAGE_CHECK(state=state(s.operation_runs_resume_after_outage == "automatic")),
            True,
        ),
        Row("cache_space_warning_percent", msg.CACHE_CHECK(), True),
    )
