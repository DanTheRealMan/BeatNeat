"""Settings > Library and scanning: the defaults for adding folders and scanning."""

from beatneat.domain.library import LIBRARY_RECENT_CHANGES_MAX_DAYS
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors


class LibraryScanDefaultsSettingsGroup(ScalarSettingsEditors):
    rows = (
        ScalarSettingRow(
            "default_recursive",
            "Default recursion",
            "defaultRecursiveCheckBox",
            "",
            "switch",
            text="Include subfolders for newly added roots",
        ),
        ScalarSettingRow(
            "scan_hidden_folders",
            "Scan hidden folders",
            "scanHiddenFoldersCheckBox",
            "Scan hidden folders",
            "switch",
            text="Enter folders starting with a dot",
        ),
        ScalarSettingRow(
            "scan_batch_size",
            "Database batch size",
            "scanBatchSizeSpinBox",
            "",
            "number",
            minimum=1,
            maximum=10_000,
        ),
        ScalarSettingRow(
            "library_recent_changes_days",
            "Recently changed window",
            "libraryRecentChangesDaysSpinBox",
            "",
            "number",
            minimum=1,
            maximum=LIBRARY_RECENT_CHANGES_MAX_DAYS,
        ),
        ScalarSettingRow(
            "library_recent_changes_include_outside",
            "Changes made outside BeatNeat",
            "libraryRecentChangesIncludeOutsideCheckBox",
            "",
            "switch",
            text="Include in Recently changed",
        ),
        ScalarSettingRow(
            "library_track_details_open",
            "Track details pane",
            "libraryTrackDetailsOpenCheckBox",
            "",
            "switch",
            text="Open Track details when Library opens",
        ),
        ScalarSettingRow(
            "library_track_cover_thumbnails",
            "Track cover thumbnails",
            "libraryTrackCoverThumbnailsCheckBox",
            "",
            "switch",
            text="Show the Cover column when Library opens",
        ),
        # 0.8.61: what a plain click on a chart's mark does in Analytics.
        ScalarSettingRow(
            "analytics_chart_click",
            "Clicking a chart",
            "analyticsChartClickComboBox",
            "What a click on a bar, slice or point of an Analytics chart does",
            "choice",
            (
                ("Opens its tracks in Library · Recommended", "open"),
                ("Selects it (open the selection with Enter)", "select"),
            ),
            terms=("analytics", "chart", "click", "select", "multi-select", "ctrl", "library"),
        ),
        # Genres over time (unreleased): how its charts count.
        ScalarSettingRow(
            "genres_over_time_year",
            "Genre charts' year",
            "genreHistoryYearComboBox",
            "Which year the Genres over time charts start with",
            "choice",
            (
                ("Original release year · Recommended", "original"),
                ("Year tag", "release"),
                ("Date added to the Library", "added"),
            ),
            terms=("genres", "genre", "over time", "year", "release", "added", "decade"),
        ),
        ScalarSettingRow(
            "genres_over_time_counting",
            "Tracks with several genres",
            "genreHistoryCountingComboBox",
            "How the Genres over time charts count a track with several genres",
            "choice",
            (
                ("A share of each genre · Recommended", "split"),
                ("In full under each genre", "full"),
            ),
            terms=("genres", "genre", "several", "multiple", "split", "share", "count"),
        ),
        ScalarSettingRow(
            "genres_over_time_other",
            "Genres outside the families",
            "genreHistoryOtherComboBox",
            "When the Genres over time charts count a genre outside the families as Other",
            "choice",
            (
                ("Only when the track has no other genre · Recommended", "when_alone"),
                ("Always, beside its other genres", "always"),
            ),
            terms=("genres", "genre", "other", "family", "families", "holiday", "classical"),
        ),
        ScalarSettingRow(
            "genres_over_time_artist_names",
            "Artist names in genre charts",
            "genreHistoryArtistNamesComboBox",
            "How Genres over time finds an artist's tracks",
            "choice",
            (
                ("Spellings that differ only slightly together · Recommended", "variants"),
                ("The exact name only", "exact"),
            ),
            terms=("genres", "artist", "band", "spelling", "variants", "names"),
        ),
        ScalarSettingRow(
            "genres_over_time_plays",
            "Plays from several programs",
            "genreHistoryPlaysComboBox",
            "How the genre charts combine plays from Plex, JRiver and Kodi",
            "choice",
            (
                ("Add them up · Recommended", "sum"),
                ("The highest count", "highest"),
                ("Each program beside the total", "per_source"),
            ),
            terms=("genres", "plays", "plex", "jriver", "kodi", "played", "count"),
        ),
        ScalarSettingRow(
            "genres_over_time_plays_account",
            "Whose Plex plays",
            "genreHistoryPlaysAccountLineEdit",
            "Whose Plex plays the genre charts count: empty for everyone, or one account's name",
            "text",
            text="Everyone in your Plex Home",
            text_limit=200,
            terms=("genres", "plays", "plex", "account", "home", "user", "whose", "listener"),
        ),
        # 0.8.64: how often Read all plays again runs on its
        # own, early in the morning.
        ScalarSettingRow(
            "plex_plays_read_all_again",
            "Read all Plex plays again",
            "plexPlaysReadAllAgainComboBox",
            "How often Plex's whole play history is read again early in the morning, so plays "
            "deleted in Plex stop counting",
            "choice",
            (
                ("Only when I choose", "manual"),
                ("Every week", "weekly"),
                ("Every month · Recommended", "monthly"),
            ),
            terms=(
                "plex",
                "plays",
                "history",
                "deleted",
                "read again",
                "re-read",
                "week",
                "month",
                "night",
            ),
        ),
    )
