"""Explain each Plex trigger, including the sync mode needed for scan repairs."""

from beatneat.config import UserSettings
from beatneat.ui import messages_pages
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.settings_overviews.row import Row, state


def rows(s: UserSettings) -> tuple[Row, ...]:
    automatic = s.plex_sync_mode == "automatic"
    batch = {"automatic": msg.MERGE, "ask": msg.ASK, "off": msg.OFF}[
        s.plex_merge_split_albums_after_writes
    ]
    regroup = {"regroup": msg.MOVE, "report": msg.REPORT, "off": msg.OFF}[
        s.plex_regroup_after_write
    ]
    sweep = {
        "automatic": msg.REPAIR if automatic else msg.REPORT,
        "report": msg.REPORT,
        "off": msg.OFF,
    }[s.plex_post_scan_sweep]
    return (
        Row("plex_enabled", msg.PLEX_STATE(state=state(True)) if s.plex_enabled else msg.NO_PLEX()),
        Row(
            "plex_sync_mode",
            messages_pages.CONTENT_PREPARE()
            if s.plex_sync_mode == "prepare"
            else msg.AUTOMATIC()
            if automatic
            else msg.MANUAL(),
        ),
        Row(
            "plex_merge_sync_album_splits",
            msg.SPLIT_SYNC(action=msg.MERGE() if s.plex_merge_sync_album_splits else msg.REPORT()),
        ),
        Row("plex_merge_split_albums_after_writes", msg.SPLIT_BATCH(action=batch())),
        Row("plex_regroup_after_write", msg.REGROUP(action=regroup())),
        Row("plex_post_scan_sweep", msg.OVERVIEW_SCAN(action=sweep())),
        Row(
            "plex_regroup_scope",
            msg.OVERVIEW_SAME() if s.plex_regroup_scope == "same_folder" else msg.ACROSS(),
        ),
        Row("", msg.BLOCKED()),
        Row(
            "stale_frames_rewrite_consolidate",
            msg.REWRITE(
                action=msg.ASK()
                if s.stale_frames_rewrite_consolidate == "confirm"
                else msg.VERIFIED()
            ),
            True,
        ),
    )
