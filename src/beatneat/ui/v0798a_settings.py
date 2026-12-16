"""Settings rows for a removed duplicate's user data, which follows it to the kept copy.

Settings > Library, below the duplicate-copies rows: whether a removal carries each removed copy's
Plex user data and file rating frames (``duplicate_copies_carry_user_data``), which retained copy
receives them (``duplicate_copies_user_data_target``) and how ratings, play counts, Plex tags and
file frames merge (``duplicate_copies_user_data_rating``, ``_play_counts``, ``_tags``,
``_file_frames``).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0798a.py``).
"""

from __future__ import annotations

from typing import Final

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "duplicate_copies_carry_user_data",
        "Duplicate copies: user data",
        "duplicateCopiesCarryUserDataComboBox",
        "Whether a removal carries the removed copy's ratings, plays and tags to the kept copy",
        (
            ("Carry it, or refuse the group · Recommended", "carry_or_refuse"),
            ("Carry what can be carried", "carry_best_effort"),
            ("Do not carry user data", "off"),
        ),
        terms=("stars", "rating", "play count", "collection", "label", "user data"),
    ),
    _Row(
        "duplicate_copies_user_data_target",
        "Duplicate copies: user data target",
        "duplicateCopiesUserDataTargetComboBox",
        "Which retained copy receives a removed copy's user data",
        (
            ("The copy the playlist entries go to · Recommended", "playlist_target"),
            ("The copy it was removed for", "same_class"),
        ),
        terms=("user data", "retained copy", "playlist target"),
    ),
    _Row(
        "duplicate_copies_user_data_rating",
        "Duplicate copies: ratings",
        "duplicateCopiesUserDataRatingComboBox",
        "Which rating the kept copy ends with when the removed copy was rated",
        (
            ("Keep the kept copy's rating · Recommended", "prefer_kept"),
            ("The higher rating", "prefer_highest"),
            ("The removed copy's rating", "prefer_removed"),
        ),
        terms=("stars", "rating", "userRating", "POPM"),
    ),
    _Row(
        "duplicate_copies_user_data_play_counts",
        "Duplicate copies: play counts",
        "duplicateCopiesUserDataPlayCountsComboBox",
        "How the removed copy's play count merges into the kept copy's",
        (
            ("Add the plays of both copies · Recommended", "add"),
            ("The larger count", "highest"),
            ("Off", "off"),
        ),
        terms=("plays", "play count", "scrobble", "PCNT", "viewCount"),
    ),
    _Row(
        "duplicate_copies_user_data_tags",
        "Duplicate copies: Plex tags",
        "duplicateCopiesUserDataTagsComboBox",
        "Which Plex collections, labels, moods and genres the kept copy receives",
        (
            ("Collections, labels and user-edited moods and genres · Recommended", "user_added"),
            ("Collections and labels only", "collections_labels"),
            ("Every collection, label, mood and genre", "all"),
            ("Off", "off"),
        ),
        terms=("collection", "label", "mood", "genre", "tags"),
    ),
    _Row(
        "duplicate_copies_user_data_file_frames",
        "Duplicate copies: rating frames",
        "duplicateCopiesUserDataFileFramesComboBox",
        "Whether the file rating and play-count frames are carried to the kept copy",
        (
            ("Same format by player; others as FMPS · Recommended", "same_or_fmps"),
            ("Same format only", "same_format_only"),
            ("Off", "off"),
        ),
        terms=("POPM", "PCNT", "FMPS", "rating frame", "Windows Media Player", "MediaMonkey"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in LIBRARY_ROWS}


class PartA0798SettingsGroup(_ComboRows):
    """Build, load and read the duplicate user-data rows of the Library settings form."""

    rows = LIBRARY_ROWS


__all__ = ["LIBRARY_ROWS", "ROW_LABELS", "PartA0798SettingsGroup"]
