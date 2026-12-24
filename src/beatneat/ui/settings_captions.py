"""Settings captions use stable keys. English reference text remains searchable."""

from __future__ import annotations

from typing import TYPE_CHECKING

from beatneat.ui import review_messages as words

if TYPE_CHECKING:
    from beatneat.ui.settings_layout import SettingsGroup, SettingsSection

_GROUPS = {
    "identification": words.SETTINGS_GROUP_IDENTIFICATION,
    "audio": words.SETTINGS_GROUP_AUDIO,
    "ai": words.SETTINGS_GROUP_AI,
    "safety": words.SETTINGS_GROUP_SAFETY,
    "appearance": words.SETTINGS_GROUP_APPEARANCE,
    "updates": words.SETTINGS_GROUP_UPDATES,
    "names": words.LIBRARY_TAGS_GROUP,
}

_SECTIONS = {
    ("identification", "sources"): words.SETTINGS_SECTION_SOURCES,
    ("names", "policies"): words.SETTINGS_SECTION_POLICIES,
    ("audio", "damaged"): words.SETTINGS_SECTION_DAMAGED,
    ("ai", "ai_apps"): words.SETTINGS_SECTION_AI_APPS,
    ("safety", "backups"): words.SETTINGS_SECTION_BACKUPS,
    ("safety", "limits"): words.SETTINGS_SECTION_LIMITS,
    ("safety", "database"): words.SETTINGS_SECTION_DATABASE,
    ("updates", "diagnostics"): words.SETTINGS_SECTION_DIAGNOSTICS,
    ("identification", "review"): words.REVIEW_NAME,
    ("names", "genres"): words.ANALYTICS_GENRES,
    ("appearance", "home"): words.NAV_HOME,
    ("appearance", "appearance"): words.SETTINGS_GROUP_APPEARANCE,
}

_FIELDS = {
    "fill_missing_conductor": words.FILL_CONDUCTOR_FIELD,
    "fill_missing_orchestra": words.FILL_ORCHESTRA_FIELD,
    "fill_missing_soloists": words.FILL_SOLOISTS_FIELD,
    "fill_missing_disc_titles": words.SETTINGS_DISC_TITLES,
    "fill_missing_sort_names": words.FILL_SORT_NAMES_FIELD,
    "fill_missing_song_artists": words.FILL_SONG_ARTISTS_FIELD,
    "local_lyrics_enabled": words.LOCAL_LYRICS_TITLE,
    "backup_strategy": words.SETTINGS_FIELD_BACKUP_STRATEGY,
    "frames_only_backup": words.SETTINGS_FIELD_FRAMES_ONLY_BACKUP,
    "library_manifest_decoded_md5": words.SETTINGS_FIELD_LIBRARY_MANIFEST_DECODED_MD5,
    "library_manifest_scope": words.SETTINGS_FIELD_LIBRARY_MANIFEST_SCOPE,
    "review_why_pane_start": words.SETTINGS_FIELD_REVIEW_WHY_PANE_START,
    "review_album_mode": words.SETTINGS_FIELD_REVIEW_ALBUM_MODE,
    "review_start_state": words.SETTINGS_FIELD_REVIEW_START_STATE,
    "review_row_hover": words.SETTINGS_FIELD_REVIEW_ROW_HOVER,
    "write_display_only_spelling": words.SETTINGS_FIELD_WRITE_DISPLAY_ONLY_SPELLING,
    "home_show_approval_pace": words.SETTINGS_FIELD_HOME_SHOW_APPROVAL_PACE,
    "mood_review_low_confidence": words.SETTINGS_FIELD_MOOD_REVIEW_LOW_CONFIDENCE,
    "mood_model_directory": words.SETTINGS_FIELD_MOOD_MODEL_DIRECTORY,
    "field_policy_cover": words.SETTINGS_FIELD_FIELD_POLICY_COVER,
    "journal_tag_before_state": words.SETTINGS_FIELD_JOURNAL_TAG_BEFORE_STATE,
    "recovery_usage_check": words.SETTINGS_FIELD_RECOVERY_USAGE_CHECK,
    "recovery_usage_refresh_minutes": words.SETTINGS_FIELD_RECOVERY_USAGE_REFRESH_MINUTES,
    "recovery_usage_headroom_percent": words.SETTINGS_FIELD_RECOVERY_USAGE_HEADROOM_PERCENT,
    "online_lookup_enabled": words.SETTINGS_FIELD_ONLINE_LOOKUP_ENABLED,
    "wikidata_release_corroboration_enabled": words.SETTINGS_FIELD_WIKIDATA_EVIDENCE,
    "recovery_limit_mode": words.SETTINGS_FIELD_RECOVERY_LIMIT_MODE,
    "recovery_max_file_count": words.SETTINGS_FIELD_RECOVERY_MAX_FILE_COUNT,
    "recovery_max_bytes": words.SETTINGS_FIELD_RECOVERY_MAX_BYTES,
    "recovery_min_free_percent": words.SETTINGS_FIELD_RECOVERY_MIN_FREE_PERCENT,
    "backup_retention_days": words.SETTINGS_FIELD_BACKUP_RETENTION_DAYS,
}

_CHOICES = {
    ("fill_missing_conductor", "switch"): words.FILL_CONDUCTOR_SWITCH,
    ("fill_missing_conductor", "accessible"): words.FILL_CONDUCTOR_FIELD,
    ("fill_missing_orchestra", "switch"): words.FILL_ORCHESTRA_SWITCH,
    ("fill_missing_orchestra", "accessible"): words.FILL_ORCHESTRA_FIELD,
    ("fill_missing_soloists", "switch"): words.FILL_SOLOISTS_SWITCH,
    ("fill_missing_soloists", "accessible"): words.FILL_SOLOISTS_FIELD,
    ("fill_missing_song_artists", "switch"): words.FILL_SONG_ARTISTS_SWITCH,
    ("fill_missing_song_artists", "accessible"): words.FILL_SONG_ARTISTS_FIELD,
    ("fill_missing_disc_titles", "switch"): words.SETTINGS_FILL_DISC_TITLES,
    ("fill_missing_disc_titles", "accessible"): words.SETTINGS_DISC_TITLES_ACCESS,
    ("backup_strategy", "full_file"): words.SETTINGS_CHOICE_BACKUP_STRATEGY_FULL_FILE,
    ("backup_strategy", "database_history"): words.SETTINGS_CHOICE_BACKUP_STRATEGY_DATABASE_HISTORY,
    ("frames_only_backup", "retain"): words.SETTINGS_CHOICE_FRAMES_ONLY_BACKUP_RETAIN,
    (
        "frames_only_backup",
        "backup_strategy",
    ): words.SETTINGS_CHOICE_FRAMES_ONLY_BACKUP_BACKUP_STRATEGY,
    (
        "library_manifest_decoded_md5",
        "lossless",
    ): words.SETTINGS_CHOICE_LIBRARY_MANIFEST_DECODED_MD5_LOSSLESS,
    ("library_manifest_scope", "all_files"): words.SETTINGS_CHOICE_LIBRARY_MANIFEST_SCOPE_ALL_FILES,
    (
        "library_manifest_scope",
        "audio_only",
    ): words.SETTINGS_CHOICE_LIBRARY_MANIFEST_SCOPE_AUDIO_ONLY,
    (
        "write_display_only_spelling",
        "when_decided",
    ): words.SETTINGS_CHOICE_WRITE_DISPLAY_ONLY_SPELLING_WHEN_DECIDED,
    ("review_why_pane_start", "collapsed"): words.SETTINGS_CHOICE_REVIEW_WHY_PANE_START_COLLAPSED,
    ("review_why_pane_start", "expanded"): words.SETTINGS_CHOICE_REVIEW_WHY_PANE_START_EXPANDED,
    ("review_why_pane_start", "last"): words.SETTINGS_CHOICE_REVIEW_WHY_PANE_START_LAST,
    ("review_start_state", "decide"): words.SETTINGS_CHOICE_REVIEW_START_STATE_DECIDE,
    ("review_start_state", "all"): words.SETTINGS_CHOICE_REVIEW_START_STATE_ALL,
    ("review_album_mode", "on"): words.SETTINGS_CHOICE_REVIEW_ALBUM_MODE_ON,
    ("review_row_hover", "card"): words.SETTINGS_CHOICE_REVIEW_ROW_HOVER_CARD,
    ("review_row_hover", "short_text"): words.SETTINGS_CHOICE_REVIEW_ROW_HOVER_SHORT_TEXT,
    ("review_row_hover", "off"): words.SETTINGS_CHOICE_REVIEW_ROW_HOVER_OFF,
    ("policy", "propose"): words.SETTINGS_CHOICE_POLICY_PROPOSE,
    ("policy", "fill_if_empty"): words.SETTINGS_CHOICE_POLICY_FILL_IF_EMPTY,
    ("policy", "strong_evidence_only"): words.SETTINGS_CHOICE_POLICY_STRONG_EVIDENCE_ONLY,
    ("policy", "never_change"): words.SETTINGS_CHOICE_POLICY_NEVER_CHANGE,
    ("analysis", "propose"): words.SETTINGS_CHOICE_ANALYSIS_PROPOSE,
    ("analysis", "never_change"): words.SETTINGS_CHOICE_POLICY_NEVER_CHANGE,
    ("analysis", "strong_evidence_only"): words.SETTINGS_CHOICE_POLICY_STRONG_EVIDENCE_ONLY,
    ("analysis", "fill_if_empty"): words.SETTINGS_CHOICE_ANALYSIS_FILL_IF_EMPTY,
    (
        "recovery_usage_check",
        "background_refresh",
    ): words.SETTINGS_CHOICE_RECOVERY_USAGE_CHECK_BACKGROUND_REFRESH,
    (
        "recovery_usage_check",
        "walk_when_stale",
    ): words.SETTINGS_CHOICE_RECOVERY_USAGE_CHECK_WALK_WHEN_STALE,
    (
        "recovery_usage_check",
        "walk_every_check",
    ): words.SETTINGS_CHOICE_RECOVERY_USAGE_CHECK_WALK_EVERY_CHECK,
    ("review_album_mode", "off"): words.HOME_OFF,
    ("library_manifest_decoded_md5", "off"): words.HOME_OFF,
    ("write_display_only_spelling", "never"): words.SETUP_NEVER,
}


def group_caption(group: SettingsGroup) -> str:
    message = _GROUPS.get(group.key)
    return message() if message is not None else group.label


def section_caption(group: str, section: SettingsSection) -> str:
    message = _SECTIONS.get((group, section.key))
    return message() if message is not None else section.label


def field_caption(field: str, english: str) -> str:
    message = _FIELDS.get(field)
    return message() if message is not None else english


def choice_caption(field: str, value: str, english: str) -> str:
    message = _CHOICES.get((field, value))
    return message() if message is not None else english
