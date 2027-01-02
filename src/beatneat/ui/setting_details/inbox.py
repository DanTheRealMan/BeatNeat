"""Inbox folder settings."""

from beatneat.ui import messages_inbox as m
from beatneat.ui.setting_details.model import SettingDetails, choice, level, off, on

_MACHINE = "Machine-local: never in a settings profile; each computer keeps its own."


DETAILS: dict[str, SettingDetails] = {
    **{
        field: SettingDetails(
            decides=effect,
            options=(
                level(m.INBOX_NONE.text, m.INBOX_LIST_DEFAULT.text),
                level(m.INBOX_PLAYLIST.text, m.INBOX_END_HINT.text),
            ),
            default=m.INBOX_LIST_DEFAULT.text,
            interactions=" ".join(
                (
                    m.INBOX_PLAYLIST_EFFECT.text,
                    m.INBOX_PROGRAM_EFFECT.text,
                    m.INBOX_PLACE_EFFECT.text,
                )
            ),
            when_to_change=m.INBOX_LIST_CHANGE.text,
            example=m.INBOX_LIST_EXAMPLE.text,
            safety=m.INBOX_LIST_SAFE.text,
        )
        for field, effect in (
            ("intake_playlist", m.INBOX_PLAYLIST_ABOUT.text),
            ("intake_playlist_programs", m.INBOX_PROGRAM_ABOUT.text),
            ("intake_playlist_folder", m.INBOX_PLACE_ABOUT.text),
        )
    },
    "intake_pause_full_screen": SettingDetails(
        decides=m.INBOX_INFO_SCREEN_EFFECT.text,
        options=(on(m.INBOX_SCREEN_DEFAULT.text), off(m.INBOX_SCREEN_OFF.text)),
        default=m.INBOX_SCREEN_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_INFO_SCREEN_CHANGE.text,
        safety=m.INBOX_MODE_HINT.text,
        example=m.INBOX_INFO_SCREEN_EXAMPLE.text,
    ),
    "intake_remove_empty": SettingDetails(
        decides=m.INBOX_INFO_EMPTY_EFFECT.text,
        options=(on(m.INBOX_EMPTY_DEFAULT.text), off(m.INBOX_EMPTY_OFF.text)),
        default=m.INBOX_EMPTY_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_INFO_EMPTY_CHANGE.text,
        safety=m.INBOX_MODE_HINT.text,
        example=m.INBOX_INFO_EMPTY_EXAMPLE.text,
    ),
    "intake_playlist_wait_hours": SettingDetails(
        decides=m.INBOX_INFO_PLAYLIST_EFFECT.text,
        options=tuple(
            choice(v, v.capitalize(), m.INBOX_KNOWS_HINT.text) for v in ("6", "24", "72")
        ),
        default=m.INBOX_WAIT_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_INFO_PLAYLIST_CHANGE.text,
        safety=m.INBOX_MODE_HINT.text,
        example=m.INBOX_INFO_PLAYLIST_EXAMPLE.text,
    ),
    "intake_source_retry_days": SettingDetails(
        decides=m.INBOX_INFO_RETRY_EFFECT.text,
        options=tuple(choice(v, v.capitalize(), m.INBOX_RETRY_HINT.text) for v in ("1", "3", "7")),
        default=m.INBOX_RETRY_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_INFO_RETRY_CHANGE.text,
        safety=m.INBOX_MODE_HINT.text,
        example=m.INBOX_INFO_RETRY_EXAMPLE.text,
    ),
    "intake_settle_minutes": SettingDetails(
        decides=m.INBOX_INFO_SETTLE_EFFECT.text,
        options=tuple(
            choice(v, v.capitalize(), m.INBOX_SETTLE_HINT.text) for v in ("2", "5", "10", "30")
        ),
        default=m.INBOX_SETTLE_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_INFO_SETTLE_CHANGE.text,
        safety=m.INBOX_MODE_HINT.text,
        example=m.INBOX_INFO_SETTLE_EXAMPLE.text,
    ),
    "intake_daily_limit": SettingDetails(
        decides=m.INBOX_MANY_HINT.text,
        options=tuple(
            choice(v, v.capitalize(), m.INBOX_MANY_HINT.text)
            for v in ("250", "500", "1000", "5000")
        ),
        default=m.INBOX_DAY_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_MANY_HINT.text,
        safety=m.INBOX_ABOVE_LIMIT.text,
        example=m.INBOX_MANY_HINT.text,
    ),
    "intake_run_songs": SettingDetails(
        decides=m.INBOX_RUN_HINT.text,
        options=tuple(
            choice(v, v.capitalize(), m.INBOX_RUN_HINT.text) for v in ("25", "50", "100", "250")
        ),
        default=m.INBOX_RUN_DEFAULT.text,
        interactions=m.INBOX_ALL_HINT.text,
        when_to_change=m.INBOX_RUN_HINT.text,
        safety=m.INBOX_MODE_HINT.text,
        example=m.INBOX_RUN_HINT.text,
    ),
    "intake_folders": SettingDetails(
        decides="Which folders to check for Review and treat as folders you manage by hand.",
        options=(
            level(
                "Absolute paths",
                "One folder per line, up to 32 folders, including their subfolders.",
            ),
            level("Empty", "No folder is held back for hand management."),
        ),
        default="Empty. " + _MACHINE,
        example="Add your Incoming folder to see new local files in Review > Inbox.",
        interactions=(
            "With an empty list, scheduled intake checks are off and no folder is managed by "
            "hand. Only the listed paths and their subfolders count as intake folders. The check "
            "follows the "
            "hidden-folder setting and skips recently changed files. Folder Artwork also respects "
            "additional exclusions chosen for the audit or quarantine."
        ),
        when_to_change="Add a folder where you put files before reviewing them.",
        safety=(
            "Intake scanning and research leave the files as they are. Folders you manage by hand "
            "keep their shared images during Folder Artwork quarantine, including after "
            "compilation moves, and during Apply, Rename, conversion, and Library Delete. "
            "They are excluded "
            "from Plex NFO and artist image writes and from artist-spelling counts."
        ),
    ),
    "intake_check_schedule": SettingDetails(
        decides=m.INBOX_INFO_SCHEDULE_EFFECT.text,
        options=(
            choice(
                "every_15_minutes", m.INBOX_MINUTES.text.format(n="15"), m.INBOX_SCHEDULE_HINT.text
            ),
            choice(
                "every_30_minutes", m.INBOX_MINUTES.text.format(n="30"), m.INBOX_SCHEDULE_HINT.text
            ),
            choice("every_2_hours", m.INBOX_HOURS.text.format(n="2"), m.INBOX_SCHEDULE_HINT.text),
            choice("every_6_hours", m.INBOX_HOURS.text.format(n="6"), m.INBOX_SCHEDULE_HINT.text),
            choice("every_12_hours", m.INBOX_HOURS.text.format(n="12"), m.INBOX_SCHEDULE_HINT.text),
            choice("daily", "Daily", "At the local time you choose."),
            choice("hourly", "Hourly", m.INBOX_TIME_HOURLY.text),
            choice("at_start", "At server start", "Once each time the server starts."),
            choice("off", "Off", "Only when you submit an intake check."),
        ),
        default=m.INBOX_SCHEDULE_DEFAULT.text,
        example=m.INBOX_TIME_EXAMPLE.text,
        interactions=m.INBOX_TIME_DAILY.text,
        when_to_change=m.INBOX_INFO_SCHEDULE_CHANGE.text,
        safety=m.INBOX_MODE_HINT.text,
    ),
    "intake_check_time": SettingDetails(
        decides=m.INBOX_INFO_TIME_EFFECT.text,
        options=(
            level("00:00-05:59", "Check overnight or in the early morning."),
            level("06:00-23:59", "Check during the day or in the evening."),
        ),
        default="03:00 puts the daily check in the early morning.",
        example=m.INBOX_INFO_TIME_EXAMPLE.text,
        interactions=m.INBOX_TIME_INTERVALS.text,
        when_to_change=m.INBOX_INFO_TIME_CHANGE.text,
        safety=m.INBOX_TIME_MISSED.text,
    ),
    "intake_full_auto": SettingDetails(
        decides="Whether you can include an inbox file in an explicit Full Auto run.",
        options=(
            level("On", "Allow separately previewed and confirmed Full Auto."),
            level("Off", "Keep intake files in the ordinary Review approval workflow."),
        ),
        default="Off gives you time to review an arrival before it can run through Full Auto.",
        example="Leave it off to read proposals and compare copies first.",
        interactions=m.INBOX_MODE_HINT.text,
        when_to_change="Enable it to use the ordinary Full Auto workflow on selected arrivals.",
        safety="Full Auto still needs its confirmation, source checks, backup and Undo.",
    ),
}
