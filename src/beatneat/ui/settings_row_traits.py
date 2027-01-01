"""Display traits for the Settings row and its details pane.

0.8.60: the badges are chips ("This computer only", "Online", "Changes files", "Restart
needed"; amber is the write chip's alone), and a setting that is used only while another one is
on hangs from it (``GATED_BY``: the child, its parent and the parent's state in words, taken from
the informationals' "works with"). ``DEPENDENT_SETTINGS`` stay disabled by their forms as before;
a child known only from its informational is dimmed but stays editable, so a value can be prepared
before its parent is switched on. ``SUBGROUP_GATES`` does the same for a whole sub-group whose
parent sits elsewhere (another section, another tier or another group).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from beatneat.application.settings_profile import _MACHINE_LOCAL_FIELDS

FILE_CHANGE_BADGE = "Changes files"
MACHINE_LOCAL_BADGE = "This computer only"
ONLINE_BADGE = "Online"
RESTART_BADGE = "Restart needed"

ONLINE_SETTINGS = frozenset(
    {
        "online_lookup_enabled",
        "acoustid_enabled",
        "acoustid_contributions_enabled",
        "musicbrainz_enabled",
        "discogs_search_enabled",
        "deezer_enabled",
        "fanarttv_enabled",
        "theaudiodb_enabled",
        "lastfm_enabled",
        "brave_image_search_enabled",
        "artwork_plex_source_enabled",
        "plex_enabled",
        "media_server_jellyfin",
        "media_server_emby",
        "media_server_navidrome",
        "media_server_lidarr",
        "media_server_jriver",
        "media_server_kodi",
        "assistant_provider",
        "assistant_privacy",
        "assistant_send_full_folder_paths",
        "ai_research_report_sends",
        "ai_research_report_provider",
        "ai_cover_reading_provider",
        "update_check_schedule",
        "sqlite_auto_update",
        "github_credential_ref",
    }
)
FILE_CHANGE_SETTINGS = frozenset(
    {
        "full_auto_processing_enabled",
        "embed_artwork",
        "lossless_conversion_enabled",
        "lossless_conversion_replace_originals",
        "wav_processing",
        "wav_riff_info_tags",
        "wav_riff_info_text",
        "matroska_ffmpeg_names",
        "loudness_tags_enabled",
        "audio_leveling_allow_lossy_reencode",
        "plex_music_nfo_enabled",
        "path_update_mode",
        # 0.8.64: a device's Kodi: Playlist folder lets BeatNeat edit Kodi's playlist files.
        "media_server_kodi",
    }
)
RESTART_SETTINGS = frozenset(
    {
        "sqlite_library",
        "automation_token_file_enabled",
        "automation_token_file",
        "automation_playback_token_enabled",
        "automation_playback_token_file",
        "automation_client_retry_seconds",
    }
)

# The form still owns the enabled states and stores the value even while an editor is disabled.
DEPENDENT_SETTINGS = frozenset(
    {
        "naming_template",
        "featured_artist_join_style",
        "confirm_full_auto_processing",
        "full_auto_moderate_evidence",
        "full_auto_reviewed_metadata",
        "full_auto_reviewed_cover_on_held_tracks",
        "lossless_conversion_replace_originals",
        "flac_compression_level",
        "wav_riff_info_text",
        "duplicate_copies_analysis_seconds",
        "duplicate_copies_analysis_workers",
        "duplicate_copies_analysis_on_preview",
        "duplicate_copies_analysis_preview_max_files",
        "duplicate_copies_analysis_skip_folders",
        "automation_token_file",
        "automation_playback_token_file",
        "assistant_claude_model",
        "assistant_model",
        "assistant_endpoint_url",
        "assistant_send_full_folder_paths",
        "ai_research_report_claude_model",
        "ai_research_report_ollama_model",
        "ai_research_report_model",
        "ai_research_report_sends",
        "ai_research_report_searches_per_track",
        "ai_research_report_track_budget_usd",
        "ai_research_report_run_budget_usd",
        "ai_research_report_monthly_budget_usd",
        "ai_cover_reading_claude_model",
        "ai_cover_reading_ollama_model",
        "ai_cover_reading_model",
        "ai_cover_reading_image_budget_usd",
        "ai_cover_reading_run_budget_usd",
        "ai_cover_reading_monthly_budget_usd",
        "ai_evidence_ollama_url",
        "ai_evidence_lm_studio_url",
        "ai_evidence_tracks",
        "ai_evidence_custom_input_price_usd",
        "ai_evidence_custom_output_price_usd",
        "ai_evidence_custom_free",
        "mood_model_directory",
    }
)


@dataclass(frozen=True, slots=True)
class Gate:
    """What a setting (or a sub-group) needs from its parent setting."""

    # The parent setting's key.
    parent: str
    # The parent's state in words: "Used when <parent> is <state>".
    state: str = "on"
    # The stored values of a choice parent that meet the gate (empty: a switch that is on).
    values: tuple[str, ...] = ()
    # The whole condition in words when "<parent> is <state>" does not say it well.
    when: str = ""
    # Or the stored values that do not meet it (a choice list whose other entries all do: the
    # naming presets and Custom template against Keep current path).
    unless: tuple[str, ...] = ()

    def sentence(self, parent_name: str) -> str:
        """ "Used when AcoustID is on." """

        return f"Used when {self.when or f'{parent_name} is {self.state}'}."


_PROVIDER_CHOSEN = ("claude", "ollama", "openai", "xai", "gemini", "lm_studio", "openai_compatible")

# A child row hangs from its parent: the same section, tier and sub-group, right below it (or
# below another child of the same parent). Parents come first.
GATED_BY: Final[Mapping[str, Gate]] = {
    # Identification and research
    "acoustid_credential_ref": Gate("acoustid_enabled"),
    "@acoustidUserKeyRow": Gate("acoustid_enabled"),
    "deep_research_completion_wait_seconds": Gate(
        "deep_research_complete_deferred", "Research them once more", ("retry_once",)
    ),
    "research_lane_conflict": Gate("research_lane_concurrent"),
    "accuracy_report_day": Gate("accuracy_report_schedule", "Monthly", ("monthly",)),
    "accuracy_report_time": Gate("accuracy_report_schedule", "Monthly", ("monthly",)),
    "lyrics_write_lrc": Gate("lyrics_lookup", "Fill empty lyrics in Review", ("fill_empty",)),
    "stereo_era_first_year": Gate(
        "stereo_rerecording_signal",
        values=("hold", "report"),
        when="Stereo re-recordings are checked",
    ),
    "content_grouping_min_clips": Gate(
        "content_grouping_shape", "By the source's clip count", ("by_source_size",)
    ),
    "content_personal_name_words": Gate(
        "content_personal_recordings",
        values=("private_grouping", "hold"),
        when="Personal recordings are detected",
    ),
    "content_speech_model": Gate(
        "content_speech_recognition", "Local faster-whisper", ("local_whisper",)
    ),
    "content_speech_cpu_threads": Gate("content_speech_device", "CPU", ("cpu",)),
    # AI providers
    "ai_research_report_sends": Gate(
        "ai_research_report_provider",
        values=_PROVIDER_CHOSEN,
        when="an AI report provider is chosen",
    ),
    "ai_research_report_monthly_budget_usd": Gate(
        "ai_research_report_provider",
        values=_PROVIDER_CHOSEN,
        when="an AI report provider is chosen",
    ),
    "ai_cover_reading_monthly_budget_usd": Gate(
        "ai_cover_reading_provider",
        values=_PROVIDER_CHOSEN,
        when="a cover reading provider is chosen",
    ),
    # Tags and names
    "@namingPresetList": Gate(
        "path_update_mode", "A naming preset or Custom template", unless=("keep_current",)
    ),
    "naming_template": Gate(
        "path_update_mode", "A naming preset or Custom template", unless=("keep_current",)
    ),
    "@namingPatternPreview": Gate(
        "path_update_mode", "A naming preset or Custom template", unless=("keep_current",)
    ),
    "@namingPartsPicker": Gate(
        "path_update_mode", "A naming preset or Custom template", unless=("keep_current",)
    ),
    "include_disc_when_single": Gate(
        "path_update_mode", "A naming preset or Custom template", unless=("keep_current",)
    ),
    "featured_artist_join_style": Gate(
        "featured_artist_policy", "Include and standardize featured artist", ("include_featured",)
    ),
    # Covers and art
    "confirm_artwork_replacement": Gate("embed_artwork"),
    "full_auto_cover_only_without_candidate": Gate("full_auto_reviewed_cover_on_held_tracks"),
    # Duplicates
    "duplicate_copies_rank_sync_backups_last": Gate("duplicate_copies_prefer_fitting_folders"),
    "duplicate_copies_carry_skip_compilations": Gate("duplicate_copies_carry_metadata"),
    "duplicate_copies_quality_vbr_credit_percent": Gate(
        "duplicate_copies_quality_vbr_preference", "Comparable bit rates", ("comparable",)
    ),
    "duplicate_copies_analysis_seconds": Gate("duplicate_copies_analysis_enabled"),
    "duplicate_copies_analysis_workers": Gate("duplicate_copies_analysis_enabled"),
    "duplicate_copies_analysis_on_preview": Gate("duplicate_copies_analysis_enabled"),
    "duplicate_copies_analysis_preview_max_files": Gate("duplicate_copies_analysis_enabled"),
    "duplicate_copies_analysis_skip_folders": Gate("duplicate_copies_analysis_enabled"),
    # Audio and formats
    "lossless_conversion_replace_originals": Gate("lossless_conversion_enabled"),
    "conversion_export_by_album": Gate("conversion_location", "Export only", ("export_only",)),
    "wav_riff_info_text": Gate("wav_riff_info_tags"),
    "mp2_conversion_bitrate": Gate(
        "mp2_in_mp3_container", "Convert to a real MP3", ("convert_to_mp3",)
    ),
    "library_manifest_check_day": Gate("library_manifest_check_schedule", "Weekly", ("weekly",)),
    # Plex and media servers
    "plex_server_url": Gate("plex_enabled"),
    "plex_credential_ref": Gate("plex_enabled"),
    "plex_library_key": Gate("plex_enabled"),
    "plex_empty_field_policy": Gate(
        "plex_refresh_metadata", when="Reconciliation is on, to clear a field"
    ),
    "plex_check_credited_names": Gate(
        "plex_check_joint_credit_ids",
        values=("diagnose_and_offer", "diagnose_only"),
        when="the joint credits' ids are checked",
    ),
    "plex_various_artists_split_repair_scope": Gate(
        "plex_various_artists_tag_authority", "Keep them under Various Artists", ("enforce",)
    ),
    # Automation
    "confirm_full_auto_processing": Gate("full_auto_processing_enabled"),
    "full_auto_moderate_evidence": Gate("full_auto_processing_enabled"),
    "full_auto_reviewed_metadata": Gate("full_auto_processing_enabled"),
    "kept_release_follow_up": Gate(
        "full_auto_moderate_evidence",
        "Write confident fields; keep uncertain ones",
        ("apply_confident_fields",),
    ),
    "reviewer_decision_pending_attention": Gate("reviewer_decisions_in_full_auto"),
    "reviewer_decision_covers_in_full_auto": Gate("reviewer_decisions_in_full_auto"),
    "duplicates_standing_refusal_members": Gate("batch_skip_standing_refusals"),
    "automation_token_file": Gate("automation_token_file_enabled"),
    "automation_playback_token_file": Gate("automation_playback_token_enabled"),
    # Backups and recovery
    "recovery_max_file_count": Gate(
        "recovery_limit_mode",
        values=("file_count", "both"),
        when="Recovery capacity limit counts files",
    ),
    "recovery_max_bytes": Gate(
        "recovery_limit_mode",
        values=("disk_space", "both"),
        when="Recovery capacity limit measures disk space",
    ),
    "recovery_usage_refresh_minutes": Gate(
        "recovery_usage_check", "Refresh in the background", ("background_refresh",)
    ),
    "recovery_usage_headroom_percent": Gate(
        "recovery_usage_check", "Refresh in the background", ("background_refresh",)
    ),
    # Updates and diagnostics
    "responsiveness_monitor_threshold_ms": Gate("responsiveness_monitor_enabled"),
}

# A whole sub-group (group, section, sub-group) that is used only while a setting elsewhere is
# on: its heading carries a "Uses <parent>" chip, and its rows dim while the parent is off.
SUBGROUP_GATES: Final[Mapping[tuple[str, str, str], Gate]] = {
    ("identification", "sources", "acoustid"): Gate(
        "online_lookup_enabled", when="Network privacy is on: nothing is sent while it is off"
    ),
    ("identification", "sources", "catalogs"): Gate(
        "online_lookup_enabled", when="Network privacy is on: nothing is sent while it is off"
    ),
    ("ai", "assistant", "paths"): Gate(
        "assistant_privacy",
        values=("tags_and_paths",),
        when="Assistant privacy includes file and folder names",
    ),
    ("ai", "assistant", "model"): Gate(
        "assistant_provider",
        values=_PROVIDER_CHOSEN,
        when="an Assistant provider is chosen",
    ),
    ("ai", "ai_evidence", "report_models"): Gate(
        "ai_research_report_provider",
        values=_PROVIDER_CHOSEN,
        when="an AI report provider is chosen",
    ),
    ("ai", "ai_evidence", "cover_models"): Gate(
        "ai_cover_reading_provider",
        values=_PROVIDER_CHOSEN,
        when="a cover reading provider is chosen",
    ),
    ("covers", "sources", "main"): Gate(
        "online_lookup_enabled", when="Network privacy is on: nothing is sent while it is off"
    ),
    ("covers", "sources", "keyed"): Gate(
        "online_lookup_enabled", when="Network privacy is on: nothing is sent while it is off"
    ),
    ("covers", "discogs", "singles"): Gate("discogs_search_enabled"),
    ("covers", "reviewed", "full_auto"): Gate("full_auto_processing_enabled"),
    ("audio", "formats", "flac"): Gate("lossless_conversion_enabled"),
    ("plex", "connection", "mapping"): Gate("plex_enabled"),
    ("plex", "sync", "when"): Gate("plex_enabled"),
    ("plex", "sync", "changes"): Gate("plex_enabled"),
    ("plex", "sync", "moves"): Gate("plex_enabled"),
    ("plex", "sync", "playlists"): Gate("plex_enabled"),
    ("plex", "sync", "after"): Gate("plex_enabled"),
    ("plex", "sync", "rechecks"): Gate("plex_enabled"),
    ("automation", "full_auto", "batches"): Gate("full_auto_processing_enabled"),
    ("automation", "full_auto", "decisions"): Gate("full_auto_processing_enabled"),
    ("safety", "writes", "repairs"): Gate("full_auto_processing_enabled"),
}

# Dependent settings that hang from no single setting row: enabled by a choice of either AI
# provider (the local and custom models' addresses and prices, the tracks AI evidence asks
# about) or by the optional mood add-on being installed. Their own informationals say so.
SELF_EXPLAINED_DEPENDENTS: Final = frozenset(
    {
        "ai_evidence_ollama_url",
        "ai_evidence_lm_studio_url",
        "ai_evidence_custom_input_price_usd",
        "ai_evidence_custom_output_price_usd",
        "ai_evidence_custom_free",
        "ai_evidence_tracks",
        "mood_model_directory",
    }
)


def gate_parents() -> frozenset[str]:
    """Every setting another row or sub-group depends on."""

    return frozenset(gate.parent for gate in (*GATED_BY.values(), *SUBGROUP_GATES.values()))


def setting_badges(fields: Iterable[str]) -> tuple[str, ...]:
    """The chips of a row's settings, in reading order (the write chip is the amber one)."""

    keys = frozenset(fields)
    return tuple(
        label
        for include, label in (
            (bool(keys & _MACHINE_LOCAL_FIELDS), MACHINE_LOCAL_BADGE),
            (bool(keys & ONLINE_SETTINGS), ONLINE_BADGE),
            (bool(keys & FILE_CHANGE_SETTINGS), FILE_CHANGE_BADGE),
            (bool(keys & RESTART_SETTINGS), RESTART_BADGE),
        )
        if include
    )


# 0.8.61: the default of a row whose informational adds nothing beyond it ("Default: 30 s"),
# shown as a chip in place of the row's info button; neutral, like the other facts.
DEFAULT_CHIP_KIND: Final = "default"

# Each chip's kind (its icon and style): only "files" is amber.
CHIP_KINDS: Final[Mapping[str, str]] = {
    MACHINE_LOCAL_BADGE: "local",
    ONLINE_BADGE: "online",
    FILE_CHANGE_BADGE: "files",
    RESTART_BADGE: "restart",
}
CHIP_ICONS: Final[Mapping[str, str]] = {
    "local": "kind-monitor",
    "online": "kind-globe",
    "files": "kind-pencil",
    "restart": "kind-restart",
    "uses": "kind-link",
    DEFAULT_CHIP_KIND: "kind-sliders",
}
