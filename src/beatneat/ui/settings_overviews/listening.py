"""Playlist paths and server history need not follow the same copy."""

from beatneat.config import UserSettings
from beatneat.ui import messages_settings_overviews as msg
from beatneat.ui.settings_overviews.row import Row, state


def rows(s: UserSettings) -> tuple[Row, ...]:
    target = {"lossless": msg.LOSSLESS, "lossy": msg.LOSSY, "same_class": msg.SAME_CLASS}[
        s.duplicate_copies_playlist_target
    ]
    history = {
        "carry_or_refuse": msg.OVERVIEW_REQUIRED,
        "carry_best_effort": msg.BEST_EFFORT,
        "off": msg.NO_HISTORY,
    }[s.duplicate_copies_carry_user_data]
    enabled = s.duplicate_copies_carry_user_data != "off"
    rating = {"prefer_kept": msg.KEPT, "prefer_removed": msg.REMOVED, "prefer_highest": msg.HIGHER}[
        s.duplicate_copies_user_data_rating
    ]
    plays = {"add": msg.OVERVIEW_ADD, "highest": msg.HIGHER, "off": msg.OFF}[
        s.duplicate_copies_user_data_play_counts
    ]
    frames = {"same_or_fmps": msg.CONVERT_TAGS, "same_format_only": msg.SAME_TAGS, "off": msg.OFF}[
        s.duplicate_copies_user_data_file_frames
    ]
    destination = (
        msg.HISTORY_TARGET
        if s.duplicate_copies_user_data_target == "playlist_target"
        else msg.HISTORY_CLASS
    )
    return (
        Row(
            "playlist_files_follow_changes",
            msg.LOCAL_YES() if s.playlist_files_follow_changes else msg.LOCAL_NO(),
        ),
        Row("plex_enabled", msg.PLEX_STATE(state=state(True)) if s.plex_enabled else msg.NO_PLEX()),
        Row("plex_playlist_carry", msg.CARRY() if s.plex_playlist_carry else msg.NO_CARRY()),
        Row(
            "plex_rename_user_data_carry",
            msg.RENAME() if s.plex_rename_user_data_carry == "carry" else msg.NO_RENAME(),
        ),
        Row("duplicate_copies_playlist_target", msg.PLAYLIST_TARGET(action=target())),
        Row("duplicate_copies_carry_user_data", history()),
        Row(
            "duplicate_copies_user_data_rating",
            msg.RATING(action=rating() if enabled else msg.OFF()),
        ),
        Row(
            "duplicate_copies_user_data_play_counts",
            msg.PLAYS(action=plays() if enabled else msg.OFF()),
        ),
        Row(
            "duplicate_copies_user_data_file_frames",
            msg.FRAMES(action=frames() if enabled else msg.OFF()),
            True,
        ),
        Row(
            "duplicate_copies_user_data_target",
            destination() if enabled else msg.INACTIVE_TARGET(),
            True,
        ),
    )
