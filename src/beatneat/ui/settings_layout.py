"""Where each setting sits in the Settings workspace: one table.

The Settings workspace shows 15 categories in a fixed order (``SETTINGS_GROUPS``).
Each section shows the essentials then folds its other settings. The "Always show advanced"
switch keeps the folds open.

``SETTINGS_SPLIT`` is the one place that decides where a setting goes, and the workspace
(``ui/settings_workspace.py``) reads nothing else. Each line is a setting key, its section within
the ``[group]`` above it, and ``E`` (essential: shown first) or ``A`` (advanced: folded). The
order of the lines is the order of the rows within a section. To move a setting, move or edit
its line; ``tests/unit/test_settings_layout.py`` fails when a setting has no line, a line names
an unknown setting, group or section, or a key appears twice. The split can be reviewed in a
document generated from this table (``split_review_markdown``).

A line whose key starts with ``@`` places a Settings row that holds no setting (a status line, a
note, a group of buttons): by its control's object name, or by ``<legacy tab>:<row label>`` when
the control has none. A row without a setting that the table does not name follows the setting
row above it in the form that built it (the row below it when it is the form's first row).

``settings_starting_profile`` and ``settings_show_advanced`` have no line: the workspace's profile
card and its header hold them (``WORKSPACE_FIELDS``).

0.8.60: within a section, rows sit in sub-groups (``SUBGROUPS_TABLE``, below the split): framed
panels with a title, a one-line description and a kind icon. Every line belongs to one.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from beatneat.providers.acoustid_keys import ACOUSTID_APPLICATION_KEY_DESCRIPTION

Tier = Literal["essential", "advanced"]
ESSENTIAL: Final[Tier] = "essential"
ADVANCED: Final[Tier] = "advanced"


@dataclass(frozen=True, slots=True)
class SettingsSection:
    """One section of a group: a heading over its rows (essentials and advanced alike)."""

    key: str
    label: str


@dataclass(frozen=True, slots=True)
class SettingsGroup:
    """One task group of the Settings workspace: an entry of its section index."""

    key: str
    label: str
    description: str
    sections: tuple[SettingsSection, ...]
    icon: str
    # What the Advanced fold counts: "Advanced · 34 rules" or "Advanced · 12 settings".
    advanced_noun: tuple[str, str] = ("setting", "settings")

    def section(self, key: str) -> SettingsSection:
        for section in self.sections:
            if section.key == key:
                return section
        raise KeyError(f"{self.key} has no section {key!r}")


@dataclass(frozen=True, slots=True)
class SettingPlacement:
    """Where one setting (or one ``@`` row) sits: its group, section and tier."""

    key: str
    group: str
    section: str
    tier: Tier
    # The line's position in the table: the row order within a section.
    position: int

    @property
    def essential(self) -> bool:
        return self.tier == ESSENTIAL


def _sections(*pairs: tuple[str, str]) -> tuple[SettingsSection, ...]:
    return tuple(SettingsSection(key, label) for key, label in pairs)


SETTINGS_GROUPS: Final[tuple[SettingsGroup, ...]] = (
    SettingsGroup(
        "library",
        "Library and scanning",
        "Your music folders, scanning, disk space and cache.",
        _sections(
            ("scanning", "Folders and scanning"),
            ("analytics", "Analytics"),
            ("space", "Disk space and cache"),
        ),
        "settings-library",
    ),
    SettingsGroup(
        "inbox",
        "Inbox",
        "Folders for new music, and what BeatNeat does with it.",
        _sections(("intake", "Inbox folders")),
        "kind-download",
    ),
    SettingsGroup(
        "identification",
        "Identification and research",
        "How songs are recognised and which online services can help.",
        _sections(
            ("sources", "Online sources"),
            ("fingerprints", "Fingerprints"),
            ("research", "Research"),
            ("identity", "Recording identity"),
            ("review", "Review"),
            ("rates", "Request rates and outages"),
            ("mirror", "MusicBrainz mirror"),
            ("content", "Non-music content"),
        ),
        "settings-identify",
    ),
    SettingsGroup(
        "albums",
        "Albums and releases",
        "Which release becomes each song's album.",
        _sections(
            ("album_choice", "Album choice"),
            ("singles", "Singles, edits and versions"),
            ("soundtracks", "Soundtracks"),
            ("compilations", "Compilations and collections"),
            ("editions", "Editions and dates"),
            ("discogs", "Discogs proof"),
            ("approved", "Approved copies and twins"),
            ("full_auto", "Full Auto album writes"),
            ("conflicts", "Rule conflicts"),
        ),
        "settings-albums",
        advanced_noun=("rule", "rules"),
    ),
    SettingsGroup(
        "names",
        "Tags and names",
        "What can change in tags, file and folder names, credits and genres.",
        _sections(
            ("policies", "Field write policies"),
            ("tag_editor", "Tag editor"),
            ("files", "File and folder names"),
            ("artists", "Artist names"),
            ("featured", "Featured artists and album artists"),
            ("joint", "Joint and band credits"),
            ("composers", "Composers and classical"),
            ("values", "Values you enter"),
            ("genres", "Genres"),
        ),
        "settings-tags",
    ),
    SettingsGroup(
        "covers",
        "Covers and art",
        "Where covers come from and when they can be written into a file.",
        _sections(
            ("embedding", "Writing covers"),
            ("cover_checks", "Cover checks"),
            ("sources", "Cover sources"),
            ("discogs", "Discogs singles"),
            ("editions", "Cover editions"),
            ("reviewed", "Covers chosen in Review"),
            ("representative", "Representative covers"),
            ("albums_view", "Albums view"),
        ),
        "settings-covers",
    ),
    SettingsGroup(
        "duplicates",
        "Duplicates",
        "How copies are compared, which copy is kept and what moves to it.",
        _sections(
            ("duplicates", "Comparing and ranking copies"),
            ("quality", "Audio quality"),
            ("user_data", "Ratings, plays and playlists"),
        ),
        "settings-dups",
    ),
    SettingsGroup(
        "audio",
        "Audio and formats",
        "Conversion, the Sound workshop, playback loudness, song starts and ends, and damaged or "
        "unsupported files.",
        _sections(
            ("formats", "Formats and conversion"),
            ("analysis", "Analysis"),
            ("sound", "Sound workshop"),
            ("loudness", "Playback loudness"),
            ("trim", "Song starts and ends"),
            ("damaged", "Damaged and unsupported files"),
        ),
        "settings-audio",
    ),
    SettingsGroup(
        "plex",
        "Plex and media servers",
        "Connections to Plex and other media servers, and what a sync changes there.",
        _sections(
            ("connection", "Connection"),
            ("sync", "Sync"),
            ("playlist_defaults", "Playlist defaults"),
            ("media_servers", "Other media servers"),
            ("check", "Plex check"),
            ("regroup", "Albums and scans"),
            ("artists", "Artists and agent matches"),
            ("posters", "Posters"),
            ("health", "Health and database backups"),
            ("waits", "Waits and retries"),
        ),
        "settings-plex",
    ),
    SettingsGroup(
        "ai",
        "AI providers",
        "The Assistant, the AI apps that may use BeatNeat, and AI evidence.",
        _sections(
            ("assistant", "Assistant"), ("ai_apps", "AI apps"), ("ai_evidence", "AI evidence")
        ),
        "settings-ai",
    ),
    SettingsGroup(
        "automation",
        "Automation",
        "Full Auto, batches and runs, and access for the API, MCP and command line.",
        _sections(
            ("full_auto", "Full Auto"),
            ("batches", "Batches and runs"),
            ("automation", "Automation access"),
        ),
        "settings-auto",
    ),
    # 0.8.62 (plugins that propose): plugins get their own group.
    SettingsGroup(
        "plugins",
        "Plugins",
        "Whether reviewed plugins may run, their limits and the plugins on this computer.",
        _sections(
            ("plugins", "Plugins"),
            ("limits", "Limits"),
            ("installed", "Installed plugins"),
        ),
        "settings-plugins",
    ),
    SettingsGroup(
        "safety",
        "Backups and recovery",
        "Backups, Undo, recovery space and the checks around every write.",
        _sections(
            ("backups", "Backups and Undo"),
            ("limits", "Recovery space"),
            ("writes", "Writes"),
            ("compare_music", "Compare music backups"),
            ("restores", "Restores"),
            ("database", "Database size"),
        ),
        "settings-safety",
    ),
    SettingsGroup(
        "appearance",
        "Appearance",
        "How the window looks, what shows on Home and which notifications appear.",
        _sections(
            ("appearance", "Appearance"),
            ("home", "Home"),
            ("notifications", "Notifications"),
        ),
        "settings-look",
    ),
    SettingsGroup(
        "updates",
        "Updates and diagnostics",
        "New versions, the SQLite engine and the responsiveness monitor.",
        _sections(
            ("updates", "Updates"),
            ("diagnostics", "Diagnostics and maintenance"),
        ),
        "settings-updates",
    ),
)
GROUP_KEYS: Final[tuple[str, ...]] = tuple(group.key for group in SETTINGS_GROUPS)
GROUPS_BY_KEY: Final[Mapping[str, SettingsGroup]] = {group.key: group for group in SETTINGS_GROUPS}

# Existing table lines keep their section IDs. These sections belong to another category
# in the rail; future table lines can use the new categories directly.
_SECTION_CATEGORY: Final[Mapping[tuple[str, str], str]] = {
    ("library", "full_auto"): "automation",
    ("library", "batches"): "automation",
    ("library", "analysis"): "audio",
    ("library", "formats"): "audio",
    ("library", "sound"): "audio",
    ("library", "loudness"): "audio",
    ("library", "trim"): "audio",
    ("library", "damaged"): "audio",
    ("library", "duplicates"): "duplicates",
    ("library", "quality"): "duplicates",
    ("library", "user_data"): "duplicates",
    ("identification", "assistant"): "ai",
    ("identification", "ai_apps"): "ai",
    ("identification", "ai_evidence"): "ai",
    ("safety", "automation"): "automation",
    ("appearance", "updates"): "updates",
    ("appearance", "diagnostics"): "updates",
}
_SPACE_ROWS: Final[frozenset[str]] = frozenset(
    {
        "@cacheSpaceStatusLabel",
        "@diskFreePercentIndicator",
        "cache_ttl_days",
        "cache_space_warning_percent",
        "cache_space_danger_percent",
    }
)

# The settings the workspace's profile card and header hold (no form row, no line).
WORKSPACE_FIELDS: Final[frozenset[str]] = frozenset(
    {"settings_starting_profile", "settings_show_advanced"}
)

# Accepted from older settings and profiles, with no active control.
# Settings without a form row that are documented all the same, and why they have none.
_WITHOUT_ROW: Final[Mapping[str, str]] = {
    "mood_analysis_enabled": "compatibility",
    "sound_enhanced_may_replace": "not in Settings yet",
}
LEGACY_FIELDS: Final = frozenset(_WITHOUT_ROW)

# One line per setting: key, section, E (essential) or A (advanced). See the module docstring.
SETTINGS_SPLIT: Final = """
[library]
@environmentCard                                 scanning      E
default_library_location                         scanning      E
default_recursive                                scanning      E
scan_hidden_folders                              scanning      A
library_container_folders                        scanning      A
trusted_tag_folders                              scanning      E
scan_batch_size                                  scanning      A
library_rescan_after_rule_change                 scanning      A
library_coverage_check_days                      scanning      A
library_statistics_retention                     scanning      A
@workloadPreview                                 scanning      E
worker_processes                                 scanning      A
nas_read_lanes                                   scanning      A
library_track_details_open                       scanning      E
library_recent_changes_days                      scanning      A
library_recent_changes_include_outside           scanning      A
library_track_cover_thumbnails                   scanning      A
analytics_chart_click                            analytics     A
genres_over_time_year                            analytics     A
genres_over_time_counting                        analytics     A
genres_over_time_other                           analytics     A
genres_over_time_artist_names                    analytics     A
genres_over_time_plays                           analytics     A
genres_over_time_plays_account                   analytics     A
plex_plays_read_all_again                        analytics     A
full_auto_processing_enabled                     full_auto     E
confirm_full_auto_processing                     full_auto     E
full_auto_reviewed_metadata                      full_auto     E
full_auto_moderate_evidence                      full_auto     E
kept_release_follow_up                           full_auto     E
full_auto_album_move_undo                        full_auto     E
full_auto_media_server_history                     full_auto     E
full_auto_cue_sheets                               full_auto     E
full_auto_batch_size                             full_auto     A
full_auto_plex_tail                              full_auto     A
full_auto_preview_identity_reuse                 full_auto     A
reviewer_decisions_in_full_auto                  full_auto     A
reviewer_decision_pending_attention              full_auto     A
reviewer_decision_covers_in_full_auto            full_auto     A
reviewer_decision_stale_route                    full_auto     A
reviewer_decisions_close_research                full_auto     A
lossless_conversion_enabled                      formats       E
lossless_conversion_replace_originals            formats       E
ffmpeg_executable                                formats       E
mood_review_low_confidence                       analysis      E
mood_playlist_include_low_confidence             analysis      E
mood_model_directory                             analysis      E
overnight_measure                                analysis      E
overnight_measure_start                          analysis      E
overnight_measure_end                            analysis      E
overnight_measure_tempo_key                      analysis      E
overnight_measure_mood                           analysis      E
flac_compression_level                           formats       A
conversion_workers                               formats       A
conversion_location                              formats       A
conversion_export_by_album                       formats       A
conversion_cover_max_dimension                   formats       A
wav_processing                                   formats       A
wav_riff_info_tags                               formats       A
wav_riff_info_text                               formats       A
matroska_ffmpeg_names                            formats       A
matroska_rename_to_mka                           formats       A
mp2_in_mp3_container                             formats       A
mp2_conversion_bitrate                           formats       A
content_mismatch_files                           formats       A
scan_unsupported_audio                           damaged       A
zero_length_audio_report                         damaged       A
damaged_source_container                         damaged       A
riff_wrapped_mp3_repair                          damaged       A
replacement_copy_search                          damaged       A
decode_verify_sensitivity                        damaged       A
decode_verify_damaged_files                      damaged       A
loudness_tags_enabled                            loudness      E
loudness_tags_album                              loudness      E
loudness_tags_write_mode                         loudness      E
audio_leveling_method                            loudness      E
audio_leveling_mode                              loudness      E
audio_leveling_target_lufs                       loudness      E
audio_leveling_missing_only                      loudness      E
loudness_tags_reference_lufs                     loudness      A
loudness_tags_true_peak                          loudness      A
audio_leveling_allow_lossy_reencode              loudness      A
audio_leveling_physical_both                     loudness      A
audio_leveling_aac_gain                          loudness      A
sound_lossy_source_bits                          sound         E
sound_new_songs                                  sound         A
sound_new_songs_recipe                           sound         A
sound_new_songs_folder                           sound         A
audio_trim_silence_seconds                       trim          E
audio_trim_keep_seconds                          trim          E
audio_trim_silence_level_db                      trim          A
decode_verify_workers                            damaged       A
decode_verify_share_pause_ms                     damaged       A
library_manifest_decoded_md5                     damaged       A
library_manifest_scope                           damaged       A
library_manifest_check_schedule                  damaged       A
library_manifest_check_day                       damaged       A
library_manifest_check_time                      damaged       A
library_manifest_check_missed                    damaged       A
library_manifest_check_depth                     damaged       A
tool_check_final_frames                          damaged       E
tool_check_duration_header                       damaged       E
tool_check_flac_rebuild                          damaged       E
tool_check_mp4_container                         damaged       E
tool_check_hidden_songs                          damaged       E
tool_trim_seconds                                trim          E
duplicate_copies_compare_after_scan              duplicates    E
duplicate_copies_remember_exclusions            duplicates    E
@duplicateExclusionsOpen                       duplicates    E
duplicate_copies_video_tracks                    duplicates    E
duplicate_copies_sound_workshop                  duplicates    E
duplicate_copies_collect_steps                   duplicates    E
duplicate_copies_pattern_pilot_groups            duplicates    E
duplicate_copies_compact_threshold               duplicates    E
duplicate_copies_required_proof                  duplicates    E
duplicate_copies_keep_per_format_class           duplicates    E
duplicate_copies_album_scope                     duplicates    E
duplicate_copies_keep_whole_albums               duplicates    E
duplicate_copies_location_priority               duplicates    E
duplicate_reaudit_confirm_review                 duplicates    E
duplicate_copies_offer_album_override            duplicates    A
duplicate_copies_prefer_fitting_folders          duplicates    A
duplicate_copies_rank_sync_backups_last          duplicates    A
duplicate_copies_whole_album_min_tracks          duplicates    A
duplicate_copies_duration_tolerance_seconds      duplicates    A
duplicate_copies_acoustic_match                  duplicates    A
duplicate_copies_recording_proof                 duplicates    A
duplicate_copies_other_mix                       duplicates    A
duplicate_copies_numbered_titles                 duplicates    A
duplicate_copies_carry_metadata                  duplicates    A
duplicate_copies_carry_skip_compilations         duplicates    A
duplicate_copies_max_hashed_gb                   duplicates    A
duplicate_reaudit_skip_tie_break_swaps           duplicates    A
duplicate_reaudit_skip_truncated_frame_only      duplicates    A
duplicate_reaudit_execute                        duplicates    A
duplicate_reaudit_use_backup_copies              duplicates    A
duplicates_audit_album_scope                     duplicates    A
duplicates_plex_outage                           duplicates    A
duplicate_copies_quality_order                   quality       A
duplicate_copies_quality_model                   quality       A
duplicate_copies_quality_factors                 quality       A
duplicate_copies_quality_bitrate_band_percent    quality       A
duplicate_copies_quality_vbr_preference          quality       A
duplicate_copies_quality_vbr_credit_percent      quality       A
duplicate_copies_quality_codec_equivalence       quality       A
duplicate_copies_transcode_sensitivity           quality       A
lossy_origin_duplicate_ranking                   quality       A
duplicate_copies_quality_clipping_per_minute     quality       A
duplicate_copies_quality_quiet_margin_lu         quality       A
duplicate_copies_quality_dr_margin_db            quality       A
duplicate_copies_quality_remaster                quality       A
duplicate_copies_repairable_defects              quality       A
duplicate_copies_repair_bitrate_steps            quality       A
duplicate_copies_repair_over_transcode           quality       A
duplicate_copies_repair_kept_copies              quality       A
duplicate_copies_analysis_enabled                quality       A
duplicate_copies_analysis_seconds                quality       A
duplicate_copies_analysis_workers                quality       A
duplicate_copies_analysis_on_preview             quality       A
duplicate_copies_analysis_preview_max_files      quality       A
duplicate_copies_analysis_skip_folders           quality       A
duplicate_copies_carry_user_data                 user_data     E
duplicate_copies_playlist_target                 user_data     A
duplicate_copies_user_data_target                user_data     A
duplicate_copies_user_data_rating                user_data     A
duplicate_copies_user_data_play_counts           user_data     A
duplicate_copies_user_data_tags                  user_data     A
duplicate_copies_user_data_file_frames           user_data     A
duplicate_user_data_backup_cache                 user_data     A
duplicate_user_data_restore_plan                 user_data     A
duplicate_user_data_live_lookup                  user_data     A
duplicate_user_data_read_workers                 user_data     A
duplicates_receipt_user_data                     user_data     A
tools_write_pilot_first                          batches       E
@batchPreview                                    batches       E
duplicates_batch_max_groups                      batches       A
duplicates_batch_max_files                       batches       A
duplicates_batch_oversized                       batches       A
duplicates_batch_split_groups                    batches       A
batch_skip_standing_refusals                     batches       A
duplicates_standing_refusal_members              batches       A
batch_refusal_memory_days                        batches       A
duplicates_transient_refusals                    batches       A
duplicates_report_stale_percent                  batches       A
batch_failure_policy                             batches       A
batch_failure_limit                              batches       A
operation_run_retention_days                     batches       A
operation_runs_resume_after_restart              batches       A
source_outage_wait_seconds                       batches       A
operation_runs_resume_after_outage               batches       A
tranche_pilot_size                               batches       A
tranche_gate_max_failures                        batches       A
tranche_gate_counts                              batches       A
tranche_pilot_auto_continue                      batches       A
tranche_plex_outage                              batches       A
tranche_post_write_audits                        batches       A
tranche_retry_round                              batches       A
tranche_plex_rechecks                            batches       A
tranche_source_checks                            batches       A
tranche_damaged_source_report                    batches       A
[inbox]
intake_folders                                   intake        E
intake_playlist                                  intake        E
intake_playlist_programs                         intake        E
intake_playlist_folder                           intake        E
intake_check_schedule                            intake        E
intake_check_time                                intake        A
intake_full_auto                                 intake        A
intake_run_songs                                 intake        A
intake_daily_limit                               intake        A
intake_settle_minutes                            intake        A
intake_source_retry_days                         intake        A
intake_playlist_wait_hours                       intake        A
intake_remove_empty                              intake        A
intake_pause_full_screen                         intake        A
[identification]
tool_deep_after research E
review_album_mode                                review        E
review_album_agreement                          review        A
review_evidence_drawer                           review        A
review_why_pane_start                            review        A
review_row_hover                                 review        A
review_start_state                               review        A
review_k_key                                     review        A
review_queue_reread_seconds                      review        A
fingerprint_executable                           fingerprints  E
@chromaprintStatusLabel                          fingerprints  E
automatic_fingerprinting                         fingerprints  E
fingerprint_skip_folders                         fingerprints  A
fingerprint_run_chunk_size                       fingerprints  A
fingerprint_run_workers                          fingerprints  A
fingerprint_short_clip_containment               fingerprints  A
fingerprint_too_short                            fingerprints  A
fingerprint_decode_fallback                      fingerprints  A
fingerprint_retry_outdated_failures              fingerprints  A
fingerprint_window_compare                       fingerprints  A
fingerprint_alignment_max_seconds                fingerprints  A
online_lookup_enabled                            sources       E
@providerPrivacyNote                             sources       E
acoustid_enabled                                 sources       E
acoustid_credential_ref                          sources       E
@acoustidUserKeyRow                               sources       E
acoustid_contributions_enabled                  sources       A
musicbrainz_enabled                              sources       E
wikidata_release_corroboration_enabled           sources       E
discogs_search_enabled                           sources       E
discogs_credential_ref                           sources       E
deezer_enabled                                   sources       E
@providers:Documentation                         sources       E
cache_ttl_days                                   research      E
@cacheSpaceStatusLabel                           research      E
@diskFreePercentIndicator                        research      E
cache_space_warning_percent                      research      A
cache_space_danger_percent                       research      A
musicbrainz_fixed_id_cache_days                  research      A
processing_lanes_deep_research                   research      A
research_skip_known_holds                        research      A
deep_research_complete_deferred                  research      A
deep_research_completion_wait_seconds            research      A
deep_research_outage_wait_seconds                research      A
research_repeat_failure_backoff                  research      A
research_lane_concurrent                         research      A
research_lane_conflict                           research      A
research_hard_track_threshold                    research      A
research_confidence_routing                      research      A
research_confidence_threshold_percent            research      A
accuracy_report_schedule                         research      A
accuracy_report_day                              research      A
accuracy_report_time                             research      A
accuracy_report_window_days                      research      A
accuracy_report_min_decisions                    research      A
confidence_refit_min_examples                    research      A
accuracy_report_refit_rule                       research      A
commercial_recognition                          research      A
commercial_recognition_invoice_microunits        research      A
commercial_recognition_spending_limit_microunits research      A
research_catalog_identity_evidence               research      A
research_catalog_first_edition_date              research      A
research_album_sequence_evidence                 research      A
research_exact_edition                           research      A
research_live_music_archive                      research      A
research_backup_tags                             research      A
research_fingerprint_release_evidence            research      A
research_lyrics_evidence                         research      A
lyrics_lookup                                    research      A
lyrics_write_lrc                                 research      A
local_lyrics_enabled                             research      A
research_fingerprint_leads                       research      A
research_tag_match_rerun                         research      A
musicbrainz_recheck_age                          research      A
missing_albums_types                             research      A
missing_albums_official_only                     research      A
missing_albums_title_match                       research      A
album_choice_version_identity                    identity      A
album_choice_version_tolerance_seconds           identity      A
album_choice_fingerprint_identity                identity      A
album_choice_length_fingerprint_identity         identity      A
album_choice_library_fingerprint_identity        identity      A
album_choice_name_tag_artist_conflict            identity      A
album_choice_machine_renamed_file_name           identity      A
album_choice_instrumental_file_name              identity      A
album_choice_other_act_recording                 identity      A
research_embedded_identity_conflict              identity      A
identity_fingerprint_conflict                    identity      A
duration_mismatch_hold                           identity      A
full_auto_fingerprint_disagrees_release          identity      A
full_auto_unreliable_header_duration             identity      A
full_auto_placeholder_title                      identity      A
full_auto_identity_mismatch                      identity      A
stereo_rerecording_signal                        identity      A
stereo_era_first_year                            identity      A
provider_requests_per_second                     rates         A
musicbrainz_requests_per_second                  rates         A
deezer_requests_per_second                       rates         A
itunes_requests_per_second                       rates         A
acoustid_requests_per_second                     rates         A
provider_rate_research_share                     rates         A
musicbrainz_503_backoff                          rates         A
breaker_failure_threshold                        rates         A
breaker_max_cooldown_seconds                     rates         A
musicbrainz_mirror_url                           mirror        A
musicbrainz_mirror_fallback                      mirror        A
musicbrainz_mirror_wait_seconds                  mirror        A
musicbrainz_mirror_health_check_minutes          mirror        A
musicbrainz_mirror_alert_minutes                 mirror        A
musicbrainz_mirror_busy_retries                  mirror        A
musicbrainz_browse_time_limit_seconds            mirror        A
musicbrainz_mirror_requests_per_second           mirror        A
content_class_detection                          content       A
content_grouping_shape                           content       A
content_grouping_min_clips                       content       A
content_grouping_date                            content       A
content_comedy_genre                             content       A
content_unidentified_artist                      content       A
content_no_artist_credit                         content       A
content_clip_credit                              content       A
content_personal_recordings                      content       A
content_personal_name_words                      content       A
content_speech_recognition                       content       A
content_speech_model                             content       A
content_speech_device                            content       A
content_speech_cpu_threads                       content       A
content_speech_compute_type                      content       A
content_speech_model_download                    content       A
assistant_enabled                                assistant     E
assistant_provider                               assistant     E
assistant_privacy                                assistant     E
assistant_send_full_folder_paths                  assistant     A
assistant_claude_model                           assistant     A
assistant_model                                  assistant     A
assistant_endpoint_url                           assistant     A
@aiAppsPanel                                     ai_apps       E
@paidServiceBudgets                              ai_evidence   E
ai_evidence_monthly_ceiling_usd                  ai_evidence   E
ai_research_report_provider                      ai_evidence   E
ai_research_report_sends                         ai_evidence   E
ai_research_report_monthly_budget_usd            ai_evidence   E
ai_cover_reading_provider                        ai_evidence   E
ai_cover_reading_monthly_budget_usd              ai_evidence   E
ai_research_report_model                         ai_evidence   A
ai_research_report_claude_model                  ai_evidence   A
ai_research_report_ollama_model                  ai_evidence   A
ai_research_report_searches_per_track            ai_evidence   A
ai_research_report_track_budget_usd              ai_evidence   A
ai_research_report_run_budget_usd                ai_evidence   A
ai_cover_reading_model                            ai_evidence   A
ai_cover_reading_claude_model                    ai_evidence   A
ai_cover_reading_ollama_model                    ai_evidence   A
ai_cover_reading_image_budget_usd                ai_evidence   A
ai_cover_reading_run_budget_usd                  ai_evidence   A
ai_evidence_ollama_url                           ai_evidence   A
ai_evidence_lm_studio_url                        ai_evidence   A
ai_evidence_custom_input_price_usd               ai_evidence   A
ai_evidence_custom_output_price_usd              ai_evidence   A
ai_evidence_custom_free                          ai_evidence   A
ai_evidence_in_research                          ai_evidence   A
ai_evidence_tracks                               ai_evidence   A
[albums]
original_album_policy                            album_choice  E
album_title_source                               album_choice  E
album_change_track_numbers                       album_choice  E
album_choice_earliest_release                    album_choice  A
album_choice_earliest_release_lookups            album_choice  A
album_choice_earliest_release_lead               album_choice  A
album_choice_negative_marker_routing             album_choice  A
album_choice_flagged_release_rank                album_choice  A
album_choice_promo_release                       album_choice  A
album_choice_bonus_track_album                   album_choice  A
album_choice_duet_album                          album_choice  A
album_choice_duet_without_primary_album          album_choice  A
album_choice_duet_credited_artist_album          album_choice  A
album_choice_same_day_duet_albums                album_choice  A
album_choice_duet_credit_order                   album_choice  A
album_choice_band_credit                         album_choice  A
album_choice_showcase_group_album                album_choice  A
album_choice_independent_debut                   album_choice  A
album_choice_demo_album                          album_choice  A
title_repeat_suffix                              album_choice  A
album_choice_single_later_album                  singles       E
album_choice_much_later_album_years              singles       A
album_choice_single_much_later_album             singles       A
album_choice_ep_later_album                      singles       A
album_choice_single_title_clash                  singles       A
album_choice_album_before_single                 singles       A
full_auto_single_only_automatic_last_year        singles       A
full_auto_single_album_proof                     singles       A
album_choice_edit_album                          singles       A
album_choice_fingerprint_edit                    singles       A
album_choice_longer_take                         singles       A
album_choice_long_version                        singles       A
album_choice_long_version_lp                     singles       A
album_choice_radio_edit_recording                singles       A
album_choice_radio_edit_collection               singles       A
album_choice_new_mix_rerelease                   singles       A
album_choice_remix_album                         singles       A
album_choice_collection_remix                    singles       A
album_choice_near_match_remix_title              singles       A
album_choice_bonus_disc_b_side                   singles       A
album_choice_va_original_later_album             soundtracks   E
album_choice_artist_soundtrack                   soundtracks   A
album_choice_composer_soundtrack_artist          soundtracks   A
album_choice_film_composer_soundtrack_artist     soundtracks   A
album_choice_several_name_soundtrack_artist      soundtracks   A
album_choice_mixed_credit_soundtrack             soundtracks   A
album_choice_split_soundtrack                    soundtracks   A
album_choice_va_soundtrack_lead_act              soundtracks   A
album_choice_title_song_soundtrack               soundtracks   A
album_choice_studio_cast_album                   soundtracks   A
album_choice_concept_album                       soundtracks   A
album_choice_archival_score                      soundtracks   A
album_choice_archival_score_years                soundtracks   A
album_choice_b_side_before_soundtrack            soundtracks   A
album_choice_lead_single_before_soundtrack       soundtracks   A
album_choice_same_day_single_soundtrack          soundtracks   A
album_choice_unordered_single_soundtrack         soundtracks   A
album_choice_same_month_composer_soundtrack      soundtracks   A
album_choice_soundtrack_edit_single              soundtracks   A
album_choice_edit_b_side_parent                  soundtracks   A
album_choice_near_match_mix                      soundtracks   A
album_choice_soundtrack_rerecording              soundtracks   A
album_choice_score_cue_soundtrack                soundtracks   A
album_choice_bbc_session_soundtrack              soundtracks   A
album_choice_reissue_soundtrack_song             soundtracks   A
album_choice_va_original_album_edition           soundtracks   A
album_choice_hits_collection_album               compilations  E
full_auto_hold_compilation_albums                compilations  E
album_choice_hits_collection_debut               compilations  A
album_choice_single_before_hits_collection       compilations  A
album_choice_unordered_single_hits_collection    compilations  A
album_choice_unordered_single_compilation        compilations  A
album_choice_collection_new_recording            compilations  A
album_choice_hits_bonus_disc                     compilations  A
album_choice_artist_credited_compilation         compilations  A
album_choice_repackage_release                   compilations  A
album_choice_debut_best_of_album                 compilations  A
album_choice_debut_singles_collection            compilations  A
album_choice_themes_collection                   compilations  A
album_choice_charity_ensemble                    compilations  A
album_choice_charity_ensemble_names              compilations  A
album_choice_classical_va_copy                   compilations  A
album_choice_va_library_copy_evidence            compilations  A
full_auto_verify_va_originals                    compilations  A
album_choice_date_source_order                   editions      E
album_choice_late_edition_years                  editions      A
album_choice_edition_only_release                editions      A
album_choice_foreign_edition_album               editions      A
album_choice_edition_recording                   editions      A
album_choice_regional_title                      editions      A
album_choice_retitled_reissue                    editions      A
album_title_original_edition                     editions      A
album_choice_debut_edition_country               editions      A
album_choice_uncontradicted_precise_date         editions      A
album_choice_implausible_musicbrainz_date        editions      A
album_choice_later_main_edition_date             editions      A
album_choice_reissue_only_catalog_date           editions      A
album_choice_remaster_outtake_date               editions      A
album_choice_tag_year_original                   editions      A
album_date_film_premiere                         editions      A
album_choice_track_position_edition              editions      A
album_choice_track_position_ambiguous            editions      A
fill_missing_disc_titles                         editions      A
album_write_original_frames                      editions      A
album_frames_without_date                        editions      A
discogs_release_proof                            discogs       A
discogs_release_proof_last_year                  discogs       A
discogs_release_proof_78s_any_year               discogs       A
discogs_release_proof_full_auto                  discogs       A
discogs_release_proof_requests                   discogs       A
discogs_release_proof_length_tolerance_seconds   discogs       A
discogs_release_proof_albums                     discogs       A
discogs_release_proof_alternatives               discogs       A
discogs_release_proof_cover                      discogs       A
approved_album_spelling                          approved      A
approved_copy_contradictions                     approved      A
approved_contradictions_spelling                 approved      A
approved_contradictions_va_authority             approved      A
approved_contradictions_evidence                 approved      A
approved_contradictions_identity                 approved      A
approved_copy_album_rips                         approved      A
approved_longer_copy_no_fingerprint              approved      A
approved_regional_twins                          approved      A
album_choice_twin_decision_lead                  approved      A
album_choice_twin_precise_date                   approved      A
album_choice_regional_twin_title                 approved      A
album_choice_library_fingerprint_holds           approved      A
written_twin_checks                              approved      A
full_auto_proposal_without_release               full_auto     A
full_auto_album_artist_variant                   full_auto     A
full_auto_keep_live_remix_sources                full_auto     A
full_auto_album_folder_min_tracks                full_auto     A
rule_conflict_updates                            conflicts     A
rule_conflict_evidence                           conflicts     A
[names]
field_policy_title                               policies      E
field_policy_artist                              policies      E
field_policy_album                               policies      E
field_policy_date                                policies      E
field_policy_genre                               policies      E
field_policy_composer                            policies      A
field_policy_producer                            policies      A
field_policy_publisher                           policies      A
field_policy_cover                               policies      A
field_policy_bpm                                 policies      A
field_policy_initial_key                         policies      A
field_policy_reviewer_values                     policies      A
path_update_mode                                 files         E
@namingPresetList                                files         E
naming_template                                  files         E
@namingPatternPreview                            files         E
@namingPartsPicker                               files         E
include_disc_when_single                         files         E
@namingWritePolicyNote                           files         E
@renameWholeLibraryButton                        files         E
copy_shared_album_images                         files         E
move_folder_rest                                 files         E
playlist_files_follow_changes                    files         E
playlist_index_enabled                           files         A
playlist_index_full_listing_days                 files         A
playlist_index_check_mode                        files         A
@playlistCheckNowRow                             files         A
filename_max_characters                          files         A
filename_max_utf8_bytes                          files         A
path_length_limit                                files         A
over_long_paths                                  files         A
hidden_folders                                   files         A
tranche_filename_collisions                      files         A
artist_name_canonical_source                     artists       E
approved_credit_spelling                         artists       E
fill_missing_sort_names                          artists       A
fill_missing_song_artists                        artists       A
song_artists_id3v24                              artists       A
artist_names_alphabet                            artists       A
artist_names_alphabet_languages                  artists       A
artist_names_alphabet_scripts                    artists       A
artist_name_preferred_spellings                  artists       A
artist_name_release_billing                      artists       A
write_display_only_spelling                      artists       A
spelling_splits_authority                        artists       A
research_punctuation                             artists       A
album_artist_convergence_scope                   artists       A
album_artist_convergence_spelling                artists       A
tag_editor_enabled                               tag_editor    E
tag_editor_batch_size                            tag_editor    A
tag_editor_custom_fields                         tag_editor    A
featured_artist_policy                           featured      E
featured_artist_join_style                       featured      E
album_artist_featured_credit                     featured      E
album_artist_accompaniment_credit                featured      A
album_artist_joint_track_credit                  featured      A
album_artist_joint_album                         featured      A
album_artist_split_single                        featured      A
album_artist_various_on_artist_album             featured      A
album_choice_credited_name                       joint         A
album_choice_solo_single_band_tag                joint         A
joint_credit_non_act_tails                       joint         A
joint_credit_single_artist_check                 joint         A
joint_credit_ids_lookups                         joint         A
credit_model_composer_artist                     composers     A
credit_model_classical_artist                    composers     A
credit_model_composer_field                      composers     A
credit_model_full_auto                           composers     A
credit_model_work_lookups                        composers     A
classical_work_tags                              composers     A
fill_missing_conductor                           composers     A
fill_missing_orchestra                           composers     A
fill_missing_soloists                            composers     A
credit_model_length_tolerance_seconds            composers     A
credit_model_composer_names                      composers     A
manual_value_convergence                         values        A
reviewer_values_clear                            values        A
approve_values_without_research                  values        A
review_garbled_letters                           values        A
tag_import_blank_cells                           values        A
junk_genres                                      genres        A
genre_spelling                                   genres        A
genre_values                                     genres        A
genre_multi_value_format                         genres        A
genre_hierarchy                                  genres        A
genre_discogs_styles                             genres        A
genre_discogs_style_proposals                    genres        A
genre_descriptors                                genres        A
genre_descriptor_values                          genres        A
genre_content_labels                             genres        A
genre_lastfm_tags                                genres        A
genre_merges                                     genres        A
genre_restore_sources                            genres        A
genre_repair_scope                               genres        A
genre_restore_mirror_roots                       genres        A
genre_loss_restore                               genres        A
[covers]
tool_folder_depth embedding E
embed_artwork                                    embedding     E
confirm_artwork_replacement                      embedding     E
artwork_scope                                    embedding     E
artwork_selection                                embedding     E
artwork_replacement                              embedding     A
artwork_max_dimension                            embedding     E
artwork_preserve_capped_originals                 embedding     E
cover_write_skip_identical                        embedding     E
cover_write_keep_larger_existing                  embedding     E
artwork_folder_image_format                        embedding     A
folder_art_find_album_folders_outside_audit        embedding     A
artwork_save_back_cover                          embedding     A
artwork_save_disc_images                         embedding     A
allow_web_artwork_in_full_auto                   embedding     A
reviewed_cover_replace_on                        embedding     A
artwork_release_group_enabled                    sources       E
artwork_storefront_country                       sources       E
artwork_local_sources_enabled                    sources       E
artwork_plex_source_enabled                      sources       E
artwork_allow_artist_images_without_licence      sources       E
fanarttv_enabled                                 sources       E
fanarttv_credential_ref                          sources       E
theaudiodb_enabled                               sources       E
theaudiodb_credential_ref                        sources       E
lastfm_enabled                                   sources       E
lastfm_credential_ref                            sources       E
brave_image_search_enabled                       sources       E
brave_search_credential_ref                      sources       E
artwork_include_linked_discogs                   sources       A
artwork_candidate_discogs_sources                sources       A
artwork_max_parallel_sources                     sources       A
artwork_discover_cooldown                        sources       A
artwork_linked_discogs_for_singles               discogs       A
artwork_discogs_single_search                    discogs       A
artwork_a_side_album_search                      discogs       A
artwork_discogs_various_artists_master           discogs       A
artwork_discogs_single_requests                  discogs       A
artwork_discogs_single_eps                       discogs       A
artwork_discogs_single_offer_reissues            discogs       A
artwork_discogs_single_offer_undated             discogs       A
artwork_discogs_single_year_window               discogs       A
artwork_discogs_single_countries                 discogs       A
full_auto_store_graphic_cover                    discogs       A
full_auto_store_graphic_album_change             discogs       A
artwork_edition_ranking                          editions      A
artwork_original_country_front                   editions      A
full_auto_reviewed_cover_on_held_tracks          reviewed      A
full_auto_cover_only_without_candidate           reviewed      A
full_auto_quarantine_compilation_folder_art      reviewed      A
full_auto_reviewed_cover_store                   reviewed      A
full_auto_reviewed_cover_retry                   reviewed      A
full_auto_reviewed_cover_resolution              reviewed      A
reviewed_cover_min_pixels                        reviewed      A
reviewed_cover_below_minimum                     reviewed      A
reviewed_cover_discogs_full_size                 reviewed      A
reviewed_cover_discogs_same_url                  reviewed      A
reviewed_cover_reencoded_pin                     reviewed      A
reviewed_cover_caa_rendition_fallback            reviewed      A
reviewed_cover_caa_large_original                reviewed      A
cover_retry_verification                         reviewed      A
representative_cover_kinds                       representative A
representative_cover_generated                   representative A
artwork_show_posters_enabled                     representative A
representative_generated_cover_text              representative A
representative_cover_license                     representative A
full_auto_representative_covers                  representative A
representative_cover_tie_in                      representative A
representative_cover_keyword_overrides           representative A
representative_cover_same_name_acts              representative A
cover_facts_at_scan                              cover_checks  A
cover_facts_at_write                             cover_checks  A
cover_facts_read_workers                         cover_checks  A
albums_small_cover_min_pixels                    albums_view   E
albums_live_show_detection                       albums_view   A
mixed_covers_main_cover                          albums_view   A
mixed_covers_compilations                        albums_view   A
mixed_covers_ties                                albums_view   A
[plex]
tool_playlist_order playlist_defaults E
plex_enabled                                     connection    E
plex_sync_mode                                   sync          E
plex_server_url                                  connection    E
plex_credential_ref                              connection    E
plex_library_key                                 connection    E
@plexConnectionStatus                            connection    E
plex_windows_root                                connection    E
plex_server_root                                 connection    E
@integrations:Documentation                      connection    E
tool_sync_compare                                sync          E
plex_refresh_metadata                            sync          E
plex_empty_field_policy                          sync          E
@plexMetadataPolicyStatus                        sync          E
plex_playlist_carry                              sync          E
plex_rename_user_data_carry                      sync          E
plex_music_nfo_enabled                           sync          E
plex_playlist_refresh_existing                   sync          A
plex_playlist_repeat_write_enabled                sync          E
plex_playlist_repeat_keep                         sync          E
media_server_jellyfin                           media_servers E
media_server_emby                               media_servers E
media_server_navidrome                          media_servers E
media_server_lidarr                             media_servers E
media_server_jriver                             media_servers E
media_server_kodi                               media_servers E
media_server_trusted_certificates               media_servers E
jriver_update_mode                              media_servers E
jriver_moved_files                              media_servers E
jriver_history_to_carry                         media_servers E
jriver_old_entries                              media_servers E
jriver_own_fields                               media_servers A
kodi_update_mode                                media_servers E
kodi_carry_history                              media_servers E
kodi_clean                                      media_servers E
kodi_scan_old_folders                           media_servers A
kodi_rating_field                               media_servers A
kodi_refresh_covers                             media_servers A
media_server_history_copy                       media_servers A
media_server_request_pace                       media_servers A
plex_rescan_former_folders                       sync          A
plex_poster_upload                               sync          A
plex_retry_kept_differences                      sync          A
artist_unify_plex_sync_all_fields                sync          A
plex_merge_sync_album_splits                     sync          A
plex_various_artists_after_sync                  sync          A
plex_second_poster_recheck                       sync          A
plex_recheck_delay_seconds                       sync          A
plex_artist_wait                                 sync          A
plex_check_artwork                               check         A
plex_check_leading_album_article                 check         A
plex_check_follow_renames                        check         A
plex_check_va_originals_correct                  check         A
plex_check_misfile_similarity                    check         A
plex_check_album_siblings                        check         A
plex_check_joint_credit_ids                      check         A
plex_check_credited_names                        check         A
plex_check_unfetchable_poster                    check         A
plex_check_poster_size                           check         A
plex_check_resync_batch_size                     check         A
plex_check_resync_pause_seconds                  check         A
plex_check_resync_max_paths                      check         A
plex_check_resync_not_in_plex                    check         A
plex_check_resync_verify                         check         A
plex_various_artists_tag_authority               check         A
plex_various_artists_split_repair_scope          check         A
plex_various_artists_convention_albums           check         A
plex_regroup_after_write                         regroup       A
plex_regroup_missing_album                       regroup       A
plex_regroup_scope                               regroup       A
plex_regroup_ignored_tags                        regroup       A
plex_regroup_shared_containers                   regroup       A
plex_regroup_verify_attempts                     regroup       A
plex_regroup_verify_delay_seconds                regroup       A
stale_frames_rewrite_consolidate                 regroup       A
plex_post_scan_sweep                             regroup       A
plex_album_consolidation_mixed_groups            regroup       A
plex_merge_split_albums_after_writes             regroup       A
plex_scan_parent_min_siblings                    regroup       A
plex_scan_parent_max_subfolders                  regroup       A
plex_artist_repair_lock_titles                   artists       A
plex_artist_repair_unmatch_contradicting         artists       A
plex_artist_repair_refile_tracks                 artists       A
plex_artist_repair_joint_credits                 artists       A
plex_artist_merge_require_canonical_tags         artists       A
plex_artist_merge_agent_match_canonical          artists       A
plex_artist_merge_multi_match_spelling           artists       A
plex_agent_mismatch_detection                    artists       A
plex_agent_mismatch_fix                          artists       A
plex_agent_mismatch_min_files                    artists       A
plex_agent_match_reviewer_override               artists       A
plex_agent_match_identity_check                  artists       A
plex_agent_match_file_ids                        artists       A
plex_agent_match_same_name_acts                  artists       A
plex_agent_match_catalog_titles                  artists       A
plex_agent_match_split_offer                     artists       A
plex_poster_upload_max_pixels                    posters       A
plex_poster_upload_jpeg_quality                  posters       A
plex_poster_audit_workers                        posters       A
plex_poster_misidentified_check                  posters       A
plex_poster_repair_cover_choice                  posters       A
plex_database_folder                             health        A
plex_database_backup_check                       health        A
plex_database_backup_max_age_days                health        A
plex_database_backup_fallback                    health        A
plex_database_backup_log_hours                   health        A
plex_outage_alert_minutes                        health        A
plex_health_check_minutes                        health        A
plex_read_retry_attempts                         waits         A
plex_read_retry_seconds                          waits         A
plex_nightly_followup                            waits         A
plex_scan_progress_wait_seconds                  waits         A
plex_scan_wait_max_seconds                       waits         A
plex_scan_end_on_activity                        waits         A
[safety]
backup_compare_mirror_roots compare_music E
backup_compare_depth compare_music E
backup_strategy                                  backups       E
backup_directory                                 backups       E
backup_retention_days                            backups       E
local_removal_destination                        backups       E
frames_only_backup                               backups       A
journal_tag_before_state                         backups       A
recovery_limit_mode                              limits        E
recovery_max_file_count                          limits        E
recovery_max_bytes                               limits        E
recovery_min_free_percent                        limits        E
full_auto_recovery_response                      limits        E
secondary_recovery_directory                     limits        A
@recoveryLimitStatus                             limits        E
recovery_limit_sizing                            limits        A
recovery_limit_proposal_share_percent            limits        A
recovery_usage_check                             limits        A
recovery_usage_refresh_minutes                   limits        A
recovery_usage_headroom_percent                  limits        A
write_confirmation_policy                        writes        E
apply_changes_immediately                        writes        E
apply_checks_stall_minutes                       writes        A
@libraryWritePolicyNote                          writes        E
@requiredSafetyPolicies                          writes        E
external_edit_response                           writes        E
approved_damage_handling                         writes        E
approved_layer_ii_handling                       writes        A
truncated_frame_handling                         writes        A
duration_header_handling                         writes        A
tag_names_allow_overwrite                         writes        A
rehearse_tag_writes                              writes        A
isolate_failure_class                            writes        A
credits_restore_genres                           writes        A
credits_restore_id3v1_comment                    writes        A
comment_frames_restore_trailer                   writes        A
approval_conflict_seconds                        writes        A
recovery_restore_batch_size                      restores      A
recovery_restore_whole_albums                    restores      A
recovery_restore_plex_sync                       restores      A
@databaseSizeActions                             database      E
@databaseCopiesActions                           database      E
database_compression                             database      A
automation_token_file_enabled                    automation    A
automation_token_file                            automation    A
automation_playback_token_enabled                automation    A
automation_playback_token_file                   automation    A
@claudeExtensionActions                          automation    A
automation_client_retry_seconds                  automation    A
desktop_takeover_idle_seconds                    automation    A
desktop_takeover_wait_minutes                    automation    A
restart_drained_server_on_close                  automation    A
@writerHandoverActions                           automation    A
browser_review_mode                              automation    E
browser_review_port                              automation    A
browser_review_session_hours                     automation    A
browser_review_idle_minutes                      automation    A
browser_review_job_controls                      automation    A
browser_review_single_key_shortcuts              automation    A
browser_review_cover_thumbnails                  automation    A
browser_review_full_paths                        automation    A
browser_review_apply_enabled                     automation    A
browser_review_apply_verification                automation    A
browser_review_apply_preview_minutes             automation    A
browser_review_apply_verified_minutes            automation    A
server_job_on_window_close                       automation    A
[plugins]
plugins_allowed                                  plugins       E
plugin_automation_installs                       plugins       E
plugin_evidence_in_deep_research                 plugins       A
@pluginsIsolationNote                            plugins       E
plugins_developer_mode                           plugins       A
plugin_folder                                    plugins       A
plugin_proposals_per_run                         limits        E
plugin_proposals_per_day                         limits        E
plugin_batch_time_limit_seconds                  limits        A
plugin_memory_limit_mb                           limits        A
plugin_cpu_limit_percent                         limits        A
@pluginsInstalledNote                            installed     E
@pluginsInstalledList                            installed     E
plugin_removal_proposals                         installed     E
@pluginSandboxRemoval                            installed     A
@pluginReviewerSigning                           installed     A
[appearance]
theme                                            appearance    E
font_size                                        appearance    E
table_row_height_mode                            appearance    E
documentation_width                              appearance    E
reduced_motion                                   appearance    E
duration_display                                 appearance    E
startup_screen                                   appearance    E
library_checkup                                  appearance    E
library_checkup_deep_schedule                    appearance    E
main_menu_form                                   appearance    E
duplicates_menu_visibility                       appearance    E
navigation_history_scope                         appearance    E
home_sections                                    home          E
home_show_approval_pace                          home          E
review_pace_min_decisions                        home          A
review_pace_min_bulk_actions                     home          A
review_pace_break_seconds                        home          A
review_pace_window_days                          home          A
home_interrupted_run_days                        home          A
home_system_refresh_seconds                      home          A
home_provider_refresh_minutes                     home          A
home_recovery_warning_percent                    home          A
home_backup_warning_days                         home          A
home_acoustid_warning_days                       home          A
home_fpcalc_minimum_version                      home          A
windows_notifications                            notifications E
notification_sounds                              notifications E
update_check_schedule                            updates       E
@recoveryMaintenanceGroup                        diagnostics   E
update_check_releases                            updates       A
github_credential_ref                            updates       A
installer_download_retention_days                updates       A
sqlite_library                                   updates       A
sqlite_auto_update                               updates       A
diagnostics_enabled                              diagnostics   A
diagnostics_file_kib                             diagnostics   A
@diagnosticsPreview                              diagnostics   A
responsiveness_monitor_enabled                   diagnostics   A
responsiveness_monitor_threshold_ms              diagnostics   A
"""

_TIERS: Final[Mapping[str, Tier]] = {"E": ESSENTIAL, "A": ADVANCED}


def _parse(text: str) -> dict[str, SettingPlacement]:
    placements: dict[str, SettingPlacement] = {}
    group: SettingsGroup | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            key = line[1:-1].strip()
            if key not in GROUPS_BY_KEY:
                raise ValueError(f"SETTINGS_SPLIT line {number}: unknown group {key!r}")
            group = GROUPS_BY_KEY[key]
            continue
        parts = line.split()
        if group is None or len(parts) != 3 or parts[2] not in _TIERS:
            raise ValueError(f"SETTINGS_SPLIT line {number}: expected 'key section E|A'")
        key, section, tier = parts
        category = _SECTION_CATEGORY.get((group.key, section), group.key)
        GROUPS_BY_KEY[category].section(section)
        if key in placements:
            raise ValueError(f"SETTINGS_SPLIT line {number}: {key} is placed twice")
        placements[key] = SettingPlacement(key, group.key, section, _TIERS[tier], number)
    return placements


# Every line of the table, by key ("@..." rows included).
_SOURCE_PLACEMENTS: Final[Mapping[str, SettingPlacement]] = _parse(SETTINGS_SPLIT)


def _category_place(item: SettingPlacement) -> SettingPlacement:
    group = _SECTION_CATEGORY.get((item.group, item.section), item.group)
    section = item.section
    if item.key in _SPACE_ROWS:
        group, section = "library", "space"
    return SettingPlacement(item.key, group, section, item.tier, item.position)


PLACEMENTS: Final[Mapping[str, SettingPlacement]] = {
    key: _category_place(item) for key, item in _SOURCE_PLACEMENTS.items()
}


# -- Sub-groups (0.8.60): framed panels inside a section card -----------------------------------
#
# Each section's rows are gathered into sub-groups: a framed panel with a tinted edge, a kind
# icon, a title and a one-line description. ``SUBGROUPS_TABLE`` lists them per section, as
# Settings shows the section (``[group section]``): each sub-group is a ``key | icon | title``
# line, its description on a ``:`` line, then the table keys of its rows in display order. Every
# line of ``SETTINGS_SPLIT`` belongs to exactly one sub-group of its own section, and the rows of
# a sub-group are consecutive in the table within each tier (essential and advanced), so a panel
# is never split; ``tests/unit/test_settings_layout.py`` checks both. A sub-group's tint is the
# chart hue of its place in the section (chart-1, 2, 3, then again); its icon is the bundled
# ``kind-<icon>.svg``.

SUBGROUP_TINTS: Final = 3
# Between the group, section and sub-group of a row's path (a search result names all three).
PATH_SEPARATOR: Final = " \N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK} "


@dataclass(frozen=True, slots=True)
class SettingsSubgroup:
    """One framed panel of a section: its title, one-line description and kind icon."""

    key: str
    group: str
    section: str
    title: str
    line: str
    icon: str
    # The chart hue of its edge and soft fill: 1, 2 or 3.
    tint: int
    members: tuple[str, ...]

    @property
    def icon_name(self) -> str:
        """The bundled icon's name (``assets/icons/<name>.svg``)."""

        return f"kind-{self.icon}"


SUBGROUPS_TABLE: Final = """
[library scanning]
environment | monitor | This computer
    : The tools and folders this computer has.
    @environmentCard
folders | folder | Your music folders
    : Where folder pickers start and what a new folder includes.
    default_library_location default_recursive scan_hidden_folders library_container_folders
    trusted_tag_folders
scans | sync | Scans and checks
    : What a scan records and how often coverage is checked.
    scan_batch_size library_rescan_after_rule_change library_coverage_check_days
    library_statistics_retention
load | cpu | Work at once
    : How many files and processes run together.
    @workloadPreview worker_processes nas_read_lanes
view | list | Library view
    : The details pane, recent changes and covers in the track list.
    library_track_details_open library_recent_changes_days
    library_recent_changes_include_outside library_track_cover_thumbnails
[library analytics]
charts | list | Chart clicks
    : Choose what happens when you click a chart.
    analytics_chart_click
genres | layers | Genres over time
    : Which year the genre charts start with, how they count tracks, and Plex's plays.
    genres_over_time_year genres_over_time_counting genres_over_time_other
    genres_over_time_artist_names genres_over_time_plays genres_over_time_plays_account
    plex_plays_read_all_again
[library space]
cache | archive | Saved answers
    : How long online answers are reused.
    cache_ttl_days
space | gauge | Free space
    : The cache volume's free space and its warnings.
    @cacheSpaceStatusLabel @diskFreePercentIndicator cache_space_warning_percent
    cache_space_danger_percent
[inbox intake]
intake | download | New music
    : Folders checked for new files, and when.
    intake_folders intake_check_schedule intake_check_time intake_full_auto
    intake_playlist intake_playlist_programs intake_playlist_folder
    intake_run_songs intake_daily_limit intake_settle_minutes
    intake_source_retry_days intake_playlist_wait_hours
    intake_remove_empty intake_pause_full_screen
[identification sources]
permission | lock | Permission to go online
    : One switch for every music service.
    online_lookup_enabled @providerPrivacyNote
acoustid | fingerprint | AcoustID fingerprint lookup
    : Recognises a song from its sound.
    acoustid_enabled acoustid_credential_ref @acoustidUserKeyRow acoustid_contributions_enabled
catalogs | disc | Catalogs
    : Releases, dates and tracklists to match against.
    musicbrainz_enabled wikidata_release_corroboration_enabled discogs_search_enabled
    discogs_credential_ref deezer_enabled
guide | info | Read more
    : The online sources in the full guide.
    @providers:Documentation
[identification fingerprints]
tool | monitor | The fingerprint tool
    : Chromaprint's fpcalc, on this computer.
    fingerprint_executable @chromaprintStatusLabel
after_scan | clock | After each scan
    : Fingerprints new files without being asked.
    automatic_fingerprinting
missing_run | list | Missing-fingerprints run
    : Which files a run fingerprints, and how many at once.
    fingerprint_skip_folders fingerprint_run_chunk_size fingerprint_run_workers
short_clips | ruler | Short clips
    : Clips too short for an ordinary comparison.
    fingerprint_short_clip_containment fingerprint_too_short
comparing | sliders | Comparing fingerprints
    : Decoding again, retries and the comparison window.
    fingerprint_decode_fallback fingerprint_retry_outdated_failures fingerprint_window_compare
    fingerprint_alignment_max_seconds
[identification research]
saved | archive | Saved lookups
    : How long MusicBrainz id answers are kept.
    musicbrainz_fixed_id_cache_days
lanes | clock | Lanes and waits
    : How many lanes research runs and how long it waits.
    tool_deep_after
    processing_lanes_deep_research research_skip_known_holds deep_research_complete_deferred
    deep_research_completion_wait_seconds deep_research_outage_wait_seconds
    research_repeat_failure_backoff research_lane_concurrent research_lane_conflict
confidence | sliders | Confidence
    : What counts as sure enough.
    research_hard_track_threshold research_confidence_routing research_confidence_threshold_percent
accuracy | calendar | Accuracy report
    : A monthly check of the confident proposals.
    accuracy_report_schedule accuracy_report_day accuracy_report_time accuracy_report_window_days
    accuracy_report_min_decisions confidence_refit_min_examples accuracy_report_refit_rule
evidence | search | Extra evidence
    : More sources for hard tracks, each off until you turn it on.
    commercial_recognition commercial_recognition_invoice_microunits
    commercial_recognition_spending_limit_microunits
    research_catalog_identity_evidence research_catalog_first_edition_date
    research_album_sequence_evidence research_exact_edition research_live_music_archive
    research_backup_tags research_fingerprint_release_evidence research_lyrics_evidence
lyrics | mic | Lyrics
    : Missing lyrics, confirmed in Review.
    lyrics_lookup lyrics_write_lrc local_lyrics_enabled
matches | fingerprint | Fingerprint matches
    : Which matches research opens, and when again.
    research_fingerprint_leads research_tag_match_rerun
recheck | sync | MusicBrainz re-check
    : How old a match must be before it is checked again.
    musicbrainz_recheck_age
missing | disc | Missing albums
    : Which releases the Missing albums report lists.
    missing_albums_types missing_albums_official_only missing_albums_title_match
[identification identity]
version | disc | Versions and performances
    : When two takes count as one recording.
    album_choice_version_identity album_choice_version_tolerance_seconds
fingerprint | fingerprint | Fingerprints against names and tags
    : Which evidence wins when they disagree.
    album_choice_fingerprint_identity album_choice_length_fingerprint_identity
    album_choice_library_fingerprint_identity
names | file | File names and tags
    : When a file's name and its tags tell different stories.
    album_choice_name_tag_artist_conflict album_choice_machine_renamed_file_name
    album_choice_instrumental_file_name album_choice_other_act_recording
    research_embedded_identity_conflict identity_fingerprint_conflict
damaged | alert | Damaged or joined files
    : A length that does not match the audio.
    duration_mismatch_hold
full_auto | bolt | What Full Auto leaves for Review
    : Doubtful identities Full Auto never writes alone.
    full_auto_fingerprint_disagrees_release full_auto_unreliable_header_duration
    full_auto_placeholder_title full_auto_identity_mismatch
stereo | wave | Stereo re-recordings
    : Later stereo versions of older songs.
    stereo_rerecording_signal stereo_era_first_year
[identification review]
album | disc | Album mode
    : Review a folder's album as one decision, and how many tracks must agree.
    review_album_mode review_album_agreement
view | eye | What Review shows
    : Evidence, the Why pane, hover cards and the first state.
    review_evidence_drawer review_why_pane_start review_row_hover review_start_state
keys | keyboard | Keys and refresh
    : The K key and how often the queue is read again.
    review_k_key review_queue_reread_seconds
[identification rates]
rates | gauge | Requests per second
    : How fast each service is asked.
    provider_requests_per_second musicbrainz_requests_per_second
    deezer_requests_per_second itunes_requests_per_second acoustid_requests_per_second
    provider_rate_research_share
outages | alert | Busy and failing services
    : Slowing down, and pausing a service that keeps failing.
    musicbrainz_503_backoff breaker_failure_threshold breaker_max_cooldown_seconds
[identification mirror]
address | server | Your mirror
    : Where it is, and what happens when it is down.
    musicbrainz_mirror_url musicbrainz_mirror_fallback musicbrainz_mirror_wait_seconds
health | pulse | Health and alerts
    : How often it is checked and when you hear of an outage.
    musicbrainz_mirror_health_check_minutes musicbrainz_mirror_alert_minutes
    musicbrainz_mirror_busy_retries
pace | gauge | Pace
    : Its request rate and the browse time limit.
    musicbrainz_browse_time_limit_seconds musicbrainz_mirror_requests_per_second
[identification content]
detect | search | Recognising non-music
    : Comedy, sound bites and other clips.
    content_class_detection
grouping | layers | Grouping clips
    : Albums for a source's clips, and their dates.
    content_grouping_shape content_grouping_min_clips content_grouping_date
credits | people | Credits and genre
    : Who a clip is credited to, and the comedy genre.
    content_comedy_genre content_unidentified_artist content_no_artist_credit content_clip_credit
personal | lock | Personal recordings
    : Home recordings, kept private.
    content_personal_recordings content_personal_name_words
speech | mic | Speech recognition
    : The optional speech add-on, on this computer.
    content_speech_recognition content_speech_model content_speech_device
    content_speech_cpu_threads content_speech_compute_type content_speech_model_download
[ai assistant]
assistant | chat | The Assistant
    : Whether it is offered, who answers and what it may send.
    assistant_enabled assistant_provider assistant_privacy
paths | folder | Folder paths
    : Whether whole folder paths may be sent.
    assistant_send_full_folder_paths
model | sparkle | Model and address
    : The model and the address the chosen provider needs.
    assistant_claude_model assistant_model assistant_endpoint_url
[ai ai_apps]
apps | link | AI apps on this computer
    : The apps that may look at your library, and whether they may apply changes.
    @aiAppsPanel
[ai ai_evidence]
reports | search | Research reports
    : Who writes reports on hard tracks, what they send and cost.
    @paidServiceBudgets ai_evidence_monthly_ceiling_usd
    ai_research_report_provider ai_research_report_sends ai_research_report_monthly_budget_usd
covers | image | Cover reading
    : Who reads hard tracks' covers, and what it may cost.
    ai_cover_reading_provider ai_cover_reading_monthly_budget_usd
report_models | search | Report models and caps
    : Models, searches and spending caps of research reports.
    ai_research_report_model ai_research_report_claude_model ai_research_report_ollama_model
    ai_research_report_searches_per_track ai_research_report_track_budget_usd
    ai_research_report_run_budget_usd
cover_models | image | Cover reading models and caps
    : Models and spending caps of cover reading.
    ai_cover_reading_model ai_cover_reading_claude_model ai_cover_reading_ollama_model
    ai_cover_reading_image_budget_usd ai_cover_reading_run_budget_usd
local | monitor | Local and custom models
    : Addresses and prices of models you run yourself.
    ai_evidence_ollama_url ai_evidence_lm_studio_url ai_evidence_custom_input_price_usd
    ai_evidence_custom_output_price_usd ai_evidence_custom_free
in_research | sparkle | AI answers in research
    : Which tracks are asked about, and how answers count.
    ai_evidence_in_research ai_evidence_tracks
[albums album_choice]
main | disc | The main rule
    : Which album a song is filed under, its title and track numbers.
    original_album_policy album_title_source album_change_track_numbers
earliest | calendar | The earliest release
    : How research finds and ranks the first release.
    album_choice_earliest_release album_choice_earliest_release_lookups
    album_choice_earliest_release_lead album_choice_negative_marker_routing
    album_choice_flagged_release_rank album_choice_promo_release album_choice_bonus_track_album
duets | people | Duets and band credits
    : Songs credited to two singers, or to a band and its singer.
    album_choice_duet_album album_choice_duet_without_primary_album
    album_choice_duet_credited_artist_album album_choice_same_day_duet_albums
    album_choice_duet_credit_order album_choice_band_credit
special | layers | Showcases, debuts and demos
    : Albums that are not an act's ordinary album.
    album_choice_showcase_group_album album_choice_independent_debut album_choice_demo_album
titles | tag | Repeated titles
    : Songs whose title repeats on one album.
    title_repeat_suffix
[albums singles]
single | disc | Singles
    : A single that later appeared on an album.
    album_choice_single_later_album
later | calendar | Later albums and EPs
    : When an album or EP came after the single.
    album_choice_much_later_album_years album_choice_single_much_later_album
    album_choice_ep_later_album album_choice_single_title_clash album_choice_album_before_single
full_auto | bolt | Singles in Full Auto
    : When Full Auto may write a single as the album.
    full_auto_single_only_automatic_last_year full_auto_single_album_proof
edits | ruler | Edits, takes and long versions
    : Shorter edits and longer takes of a song.
    album_choice_edit_album album_choice_fingerprint_edit album_choice_longer_take
    album_choice_long_version album_choice_long_version_lp album_choice_radio_edit_recording
    album_choice_radio_edit_collection
remixes | sync | Remixes and new mixes
    : Re-releases with a new mix, remix albums and B-sides.
    album_choice_new_mix_rerelease album_choice_remix_album album_choice_collection_remix
    album_choice_near_match_remix_title album_choice_bonus_disc_b_side
[albums soundtracks]
original | film | Soundtrack originals
    : Songs first released on a soundtrack or compilation.
    album_choice_va_original_later_album
credits | people | Who a soundtrack is credited to
    : Artists, composers and Various Artists.
    album_choice_artist_soundtrack album_choice_composer_soundtrack_artist
    album_choice_film_composer_soundtrack_artist album_choice_several_name_soundtrack_artist
    album_choice_mixed_credit_soundtrack album_choice_split_soundtrack
    album_choice_va_soundtrack_lead_act album_choice_title_song_soundtrack
    album_choice_studio_cast_album album_choice_concept_album
scores | film | Archival scores
    : Score albums released long after the film.
    album_choice_archival_score album_choice_archival_score_years
singles | disc | Singles and soundtracks
    : Which comes first when a single and its soundtrack meet.
    album_choice_b_side_before_soundtrack album_choice_lead_single_before_soundtrack
    album_choice_same_day_single_soundtrack album_choice_unordered_single_soundtrack
    album_choice_same_month_composer_soundtrack album_choice_soundtrack_edit_single
    album_choice_edit_b_side_parent
mixes | sync | Mixes, re-recordings and reissues
    : Versions that differ from the album's.
    album_choice_near_match_mix album_choice_soundtrack_rerecording
    album_choice_score_cue_soundtrack album_choice_bbc_session_soundtrack
    album_choice_reissue_soundtrack_song album_choice_va_original_album_edition
[albums compilations]
hits | layers | Hits collections
    : Whether a collection can be a song's album.
    album_choice_hits_collection_album
full_auto | bolt | Compilations in Full Auto
    : Chart and promo compilations kept out of writes.
    full_auto_hold_compilation_albums
order | calendar | Singles and hits collections
    : Which comes first.
    album_choice_hits_collection_debut album_choice_single_before_hits_collection
    album_choice_unordered_single_hits_collection album_choice_unordered_single_compilation
    album_choice_collection_new_recording album_choice_hits_bonus_disc
credited | people | Credited collections
    : Compilations credited to an act, repackages and debut collections.
    album_choice_artist_credited_compilation album_choice_repackage_release
    album_choice_debut_best_of_album album_choice_debut_singles_collection
    album_choice_themes_collection
charity | people | Charity ensembles
    : All-star recordings for a cause.
    album_choice_charity_ensemble album_choice_charity_ensemble_names
copies | copies | Copies on Various Artists albums
    : Classical excerpts and approved copies.
    album_choice_classical_va_copy album_choice_va_library_copy_evidence
    full_auto_verify_va_originals
[albums editions]
dates | calendar | Release dates
    : Which source decides an album's date.
    album_choice_date_source_order
editions | layers | Editions
    : Later, foreign and ruled editions.
    album_choice_late_edition_years album_choice_edition_only_release
    album_choice_foreign_edition_album album_choice_edition_recording
titles | tag | Titles
    : Regional titles, retitled reissues and the original edition's title.
    album_choice_regional_title album_choice_retitled_reissue album_title_original_edition
special_dates | calendar | Dates in special cases
    : Precise, doubtful and reissue dates.
    album_choice_debut_edition_country album_choice_uncontradicted_precise_date
    album_choice_implausible_musicbrainz_date album_choice_later_main_edition_date
    album_choice_reissue_only_catalog_date album_choice_remaster_outtake_date
    album_choice_tag_year_original album_date_film_premiere
positions | list | Track positions and frames
    : Track numbers, disc titles and compilation frames on album writes.
    album_choice_track_position_edition album_choice_track_position_ambiguous
    fill_missing_disc_titles album_write_original_frames album_frames_without_date
[albums discogs]
proof | disc | Discogs release proof
    : Discogs as proof of early releases.
    discogs_release_proof discogs_release_proof_last_year discogs_release_proof_78s_any_year
    discogs_release_proof_full_auto
lookups | search | Lookups and matching
    : Lookups per track, length tolerance, LPs and alternatives.
    discogs_release_proof_requests discogs_release_proof_length_tolerance_seconds
    discogs_release_proof_albums discogs_release_proof_alternatives
cover | image | The proposal's cover
    : The cover a Discogs proposal brings.
    discogs_release_proof_cover
[albums approved]
spelling | tag | Approved spelling
    : The spelling approved albums are written in.
    approved_album_spelling
contradictions | alert | Contradicted approvals
    : Copies a later decision contradicts, and what the audit trusts.
    approved_copy_contradictions approved_contradictions_spelling
    approved_contradictions_va_authority approved_contradictions_evidence
    approved_contradictions_identity
rips | disc | Album and tape rips
    : Approved copies inside album rips, and longer tape rips.
    approved_copy_album_rips approved_longer_copy_no_fingerprint
twins | copies | Twins
    : Regional twins and byte-identical copies.
    approved_regional_twins album_choice_twin_decision_lead album_choice_twin_precise_date
    album_choice_regional_twin_title album_choice_library_fingerprint_holds written_twin_checks
[albums full_auto]
writes | bolt | When Full Auto leaves an album
    : Album decisions Full Auto keeps for Review.
    full_auto_proposal_without_release full_auto_album_artist_variant
    full_auto_keep_live_remix_sources full_auto_album_folder_min_tracks
[albums conflicts]
conflicts | alert | Rules that disagree
    : What happens when two rules give different answers.
    rule_conflict_updates rule_conflict_evidence
[names policies]
main | pencil | Main tags
    : One policy per tag.
    field_policy_title field_policy_artist field_policy_album field_policy_date field_policy_genre
more | tag | More fields
    : Credits, publisher and cover.
    field_policy_composer field_policy_producer field_policy_publisher field_policy_cover
measured | wave | Measured by audio analysis
    : Tempo and key.
    field_policy_bpm field_policy_initial_key
typed | pencil | Values you type
    : Whether the policies apply to your own values too.
    field_policy_reviewer_values
[names tag_editor]
editor | pencil | Tag editor
    : Editing tags by hand.
    tag_editor_enabled tag_editor_batch_size tag_editor_custom_fields
[names files]
naming | file | How files are named
    : The pattern every write follows.
    path_update_mode @namingPresetList naming_template @namingPatternPreview @namingPartsPicker
    include_disc_when_single @namingWritePolicyNote @renameWholeLibraryButton
moves | folder | When tracks move
    : What goes along: album images, the other files of an album, and playlist entries.
    copy_shared_album_images move_folder_rest playlist_files_follow_changes
    playlist_index_enabled playlist_index_full_listing_days playlist_index_check_mode
    @playlistCheckNowRow
lengths | ruler | Name and path lengths
    : The longest file name and full path, and what happens past them.
    filename_max_characters filename_max_utf8_bytes path_length_limit over_long_paths
folders | folder | Hidden folders and taken names
    : Folders hidden by a dot, and names already taken.
    hidden_folders tranche_filename_collisions
[names artists]
spelling | people | Artist spelling
    : Where an artist's one spelling comes from.
    artist_name_canonical_source approved_credit_spelling fill_missing_sort_names
    fill_missing_song_artists song_artists_id3v24 artist_names_alphabet
    artist_names_alphabet_languages artist_names_alphabet_scripts
special | tag | Spellings in special cases
    : Preferred spellings, billing and display-only names.
    artist_name_preferred_spellings artist_name_release_billing write_display_only_spelling
    spelling_splits_authority research_punctuation
album_artist | people | Album artist convergence
    : Making one album's album artists agree.
    album_artist_convergence_scope album_artist_convergence_spelling
[names featured]
featured | people | Featured guests
    : "Primary feat. Guest" credits.
    featured_artist_policy featured_artist_join_style album_artist_featured_credit
album_artist | people | Album artist rules
    : Album artists of special credits.
    album_artist_accompaniment_credit album_artist_joint_track_credit album_artist_joint_album
    album_artist_split_single album_artist_various_on_artist_album
[names joint]
credited | people | Credited names
    : Credited names, soloists and bands.
    album_choice_credited_name album_choice_solo_single_band_tag
joint | people | Joint credits
    : Splitting joint credits and checking their members.
    joint_credit_non_act_tails joint_credit_single_artist_check joint_credit_ids_lookups
[names composers]
artist | people | Composer or performer
    : Whom the artist field names on classical and composer credits.
    credit_model_composer_artist credit_model_classical_artist credit_model_composer_field
    credit_model_full_auto
works | search | Works and matching
    : Work lookups, work tags, conductors, orchestras, soloists and more composers.
    credit_model_work_lookups classical_work_tags fill_missing_conductor
    fill_missing_orchestra fill_missing_soloists
    credit_model_length_tolerance_seconds credit_model_composer_names
[names values]
typed | pencil | Values you type
    : How typed values are written, cleared and approved.
    manual_value_convergence reviewer_values_clear approve_values_without_research
letters | search | Garbled letters
    : Check the spelling against saved research.
    review_garbled_letters
imports | list | Imports
    : Blank cells in tag imports.
    tag_import_blank_cells
[names genres]
junk | alert | Junk genres and spelling
    : Genres to remove, and one spelling per genre.
    junk_genres genre_spelling
values | tag | Several genres
    : How many genres a track gets, their format and order.
    genre_values genre_multi_value_format genre_hierarchy
discogs | disc | Discogs styles and descriptors
    : Styles offered as genres, and descriptor words.
    genre_discogs_styles genre_discogs_style_proposals genre_descriptors genre_descriptor_values
    genre_content_labels
lastfm | tag | Last.fm tags
    : Last.fm genre evidence is off pending written approval.
    genre_lastfm_tags
merges | sync | Merges
    : One genre in place of another.
    genre_merges
repair | shield | Genre repair
    : Restoring genres an older write lost.
    genre_restore_sources genre_repair_scope genre_restore_mirror_roots genre_loss_restore
[covers embedding]
embedding | image | Writing covers into files
    : The one switch, and the prompt before a cover is replaced.
    embed_artwork confirm_artwork_replacement artwork_scope artwork_selection
size | ruler | Cover size
    : The largest cover written, and the full-size original.
    artwork_max_dimension artwork_preserve_capped_originals
replace | copies | When a cover is replaced
    : Identical and larger covers.
    cover_write_skip_identical cover_write_keep_larger_existing artwork_replacement
folder | folder | Folder images
    : Their format, and which album folders get one.
    tool_folder_depth artwork_folder_image_format folder_art_find_album_folders_outside_audit
extra | image | Back covers and disc images
    : Extra image files beside the music.
    artwork_save_back_cover artwork_save_disc_images
full_auto | bolt | Full Auto and kept rows
    : Web covers in Full Auto, and replacing a kept row's cover.
    allow_web_artwork_in_full_auto reviewed_cover_replace_on
[covers sources]
main | disc | Cover Art Archive and stores
    : The main sources; no key needed.
    artwork_release_group_enabled artwork_storefront_country
local | folder | Your own copies
    : Folder images, other tracks and Plex.
    artwork_local_sources_enabled artwork_plex_source_enabled
keyed | key | Sources that need your key
    : Fanart.tv, TheAudioDB, Last.fm and Brave.
    artwork_allow_artist_images_without_licence fanarttv_enabled fanarttv_credential_ref
    theaudiodb_enabled theaudiodb_credential_ref lastfm_enabled lastfm_credential_ref
    brave_image_search_enabled brave_search_credential_ref
discogs | disc | Discogs covers
    : Linked releases and Discogs candidates.
    artwork_include_linked_discogs artwork_candidate_discogs_sources
pace | gauge | Pace
    : Sources asked at once, and searches during a cooldown.
    artwork_max_parallel_sources artwork_discover_cooldown
[covers discogs]
singles | disc | Discogs single search
    : Finding a single's own sleeve on Discogs.
    artwork_linked_discogs_for_singles artwork_discogs_single_search artwork_a_side_album_search
    artwork_discogs_various_artists_master artwork_discogs_single_requests
offers | list | What the search offers
    : EPs, reissues, undated releases, years and countries.
    artwork_discogs_single_eps artwork_discogs_single_offer_reissues
    artwork_discogs_single_offer_undated artwork_discogs_single_year_window
    artwork_discogs_single_countries
store | image | Store graphics of old singles
    : Covers that are a store's graphic, not a sleeve.
    full_auto_store_graphic_cover full_auto_store_graphic_album_change
[covers editions]
editions | layers | Which edition's cover
    : Ranking editions, and the original country's front.
    artwork_edition_ranking artwork_original_country_front
[covers reviewed]
full_auto | bolt | Full Auto and held tracks
    : Covers Full Auto writes for reviewed and held tracks.
    full_auto_reviewed_cover_on_held_tracks full_auto_cover_only_without_candidate
    full_auto_quarantine_compilation_folder_art
stored | archive | Storing and retrying
    : Keeping the reviewed bytes, retries and resolution.
    full_auto_reviewed_cover_store full_auto_reviewed_cover_retry
    full_auto_reviewed_cover_resolution
size | ruler | Preferred size
    : The preferred minimum, and what happens below it.
    reviewed_cover_min_pixels reviewed_cover_below_minimum
downloads | download | Downloads
    : Discogs full size, re-encoded images and Cover Art Archive renditions.
    reviewed_cover_discogs_full_size reviewed_cover_discogs_same_url reviewed_cover_reencoded_pin
    reviewed_cover_caa_rendition_fallback reviewed_cover_caa_large_original
    cover_retry_verification
[covers representative]
kinds | image | What counts
    : Kinds, show posters, generated text covers and their text.
    representative_cover_kinds representative_cover_generated artwork_show_posters_enabled
    representative_generated_cover_text
licences | shield | Licences and Full Auto
    : Free licences, and whether Full Auto may use them.
    representative_cover_license full_auto_representative_covers
matching | search | Matching the act
    : Tie-ins, keywords and same-name acts.
    representative_cover_tie_in representative_cover_keyword_overrides
    representative_cover_same_name_acts
[covers cover_checks]
facts | list | Cover facts
    : Choose when to check embedded covers and how many files to read at once.
    cover_facts_at_scan cover_facts_at_write cover_facts_read_workers
[covers albums_view]
small | ruler | Small covers
    : Which albums the Albums view calls Small cover.
    albums_small_cover_min_pixels
live | disc | Live shows
    : How live albums are recognised.
    albums_live_show_detection
mixed | copies | Mixed covers
    : Albums whose tracks carry different covers.
    mixed_covers_main_cover mixed_covers_compilations mixed_covers_ties
[duplicates duplicates]
finding | search | Finding copies
    : When copies are compared, pairs you keep apart, music videos and your own copies.
    duplicate_copies_compare_after_scan duplicate_copies_remember_exclusions
    @duplicateExclusionsOpen duplicate_copies_video_tracks duplicate_copies_sound_workshop
deciding | list | Deciding
    : Stepping through decisions, pilots and the copy table.
    duplicate_copies_collect_steps duplicate_copies_pattern_pilot_groups
    duplicate_copies_compact_threshold
which | check | Which copy stays
    : Proof, formats, albums and folders.
    duplicate_copies_required_proof duplicate_copies_keep_per_format_class
    duplicate_copies_album_scope duplicate_copies_keep_whole_albums
    duplicate_copies_location_priority
past | sync | Past removals
    : Reviewing removals again.
    duplicate_reaudit_confirm_review
albums | folder | Albums and folders
    : Copies on other albums, fitting folders and whole albums.
    duplicate_copies_offer_album_override duplicate_copies_prefer_fitting_folders
    duplicate_copies_rank_sync_backups_last duplicate_copies_whole_album_min_tracks
matching | fingerprint | Matching recordings
    : Length tolerance, fingerprints, mixes and numbered titles.
    duplicate_copies_duration_tolerance_seconds duplicate_copies_acoustic_match
    duplicate_copies_recording_proof duplicate_copies_other_mix duplicate_copies_numbered_titles
carry | copies | Tags carried to the kept copy
    : Reviewed tags and compilation albums.
    duplicate_copies_carry_metadata duplicate_copies_carry_skip_compilations
audits | shield | Audits and re-audits
    : Audio read per audit, re-audit swaps and Plex outages.
    duplicate_copies_max_hashed_gb duplicate_reaudit_skip_tie_break_swaps
    duplicate_reaudit_skip_truncated_frame_only duplicate_reaudit_execute
    duplicate_reaudit_use_backup_copies duplicates_audit_album_scope duplicates_plex_outage
[duplicates quality]
model | sliders | Quality model
    : The order, the model and its factors.
    duplicate_copies_quality_order duplicate_copies_quality_model duplicate_copies_quality_factors
bitrate | wave | Bit rate and codecs
    : Ties, VBR and codec equivalence.
    duplicate_copies_quality_bitrate_band_percent duplicate_copies_quality_vbr_preference
    duplicate_copies_quality_vbr_credit_percent duplicate_copies_quality_codec_equivalence
measured | gauge | Measured quality
    : Transcodes, audio origin, clipping, loudness, dynamic range and remasters.
    duplicate_copies_transcode_sensitivity lossy_origin_duplicate_ranking
    duplicate_copies_quality_clipping_per_minute duplicate_copies_quality_quiet_margin_lu
    duplicate_copies_quality_dr_margin_db duplicate_copies_quality_remaster
repair | shield | Repairs
    : Repairable findings, and repairing kept copies.
    duplicate_copies_repairable_defects duplicate_copies_repair_bitrate_steps
    duplicate_copies_repair_over_transcode duplicate_copies_repair_kept_copies
analysis | wave | Audio analysis
    : Decoding the audio to measure it.
    duplicate_copies_analysis_enabled duplicate_copies_analysis_seconds
    duplicate_copies_analysis_workers duplicate_copies_analysis_on_preview
    duplicate_copies_analysis_preview_max_files duplicate_copies_analysis_skip_folders
[duplicates user_data]
carry | star | Ratings, plays and playlists
    : Whether a removed copy's ratings and plays survive.
    duplicate_copies_carry_user_data
targets | copies | Where they go
    : The copy that gets the playlist entries and user data.
    duplicate_copies_playlist_target duplicate_copies_user_data_target
merge | star | How they merge
    : Ratings, play counts, Plex tags and rating frames.
    duplicate_copies_user_data_rating duplicate_copies_user_data_play_counts
    duplicate_copies_user_data_tags duplicate_copies_user_data_file_frames
restore | archive | Restoring user data
    : Backup reads, plans, Plex lookups and receipts.
    duplicate_user_data_backup_cache duplicate_user_data_restore_plan
    duplicate_user_data_live_lookup duplicate_user_data_read_workers duplicates_receipt_user_data
[audio formats]
lossless | wave | Lossless conversion
    : WAV and SHN files become FLAC.
    lossless_conversion_enabled lossless_conversion_replace_originals
ffmpeg | monitor | The ffmpeg tool
    : Conversions and playback need ffmpeg, on this computer.
    ffmpeg_executable
flac | wave | FLAC files
    : Compression of the converted files.
    flac_compression_level
conversions | sync | Conversions
    : Workers, where converted files go and their covers.
    conversion_workers conversion_location conversion_export_by_album
    conversion_cover_max_dimension
wav | tag | WAV files
    : Converted or tagged in place, and their RIFF INFO text.
    wav_processing wav_riff_info_tags wav_riff_info_text
matroska | tag | Matroska and WebM files
    : Tag names for FFmpeg-based players, and the .mka name media servers add.
    matroska_ffmpeg_names matroska_rename_to_mka
mismatched | alert | Files named as another format
    : MPEG Layer II under .mp3, and other mismatched files.
    mp2_in_mp3_container mp2_conversion_bitrate content_mismatch_files
[audio analysis]
mood | sparkle | Mood
    : Mood review and playlists, with the optional mood add-on.
    mood_review_low_confidence mood_playlist_include_low_confidence mood_model_directory
overnight | sparkle | Measure overnight
    : Mood, tempo and key measured in a nightly window; tags change only after your review.
    overnight_measure overnight_measure_start overnight_measure_end
    overnight_measure_tempo_key overnight_measure_mood
[audio sound]
lossy | wave | Songs from lossy files
    : A FLAC made from an MP3 holds no more than the MP3.
    sound_lossy_source_bits
new_songs | sliders | New songs
    : A saved recipe on songs that are new in your Library.
    sound_new_songs sound_new_songs_recipe sound_new_songs_folder
[audio loudness]
tags | tag | Loudness tags
    : Tags that tell players how loud a track is.
    loudness_tags_enabled loudness_tags_album loudness_tags_write_mode
leveling | wave | Audio leveling
    : What Audio leveling changes.
    audio_leveling_method audio_leveling_mode audio_leveling_target_lufs
    audio_leveling_missing_only
measure | sliders | How loudness is measured
    : Reference loudness and true peak.
    loudness_tags_reference_lufs loudness_tags_true_peak
audio | alert | Changing the audio
    : Lossy re-encoding, Both with audio gain, and AAC files.
    audio_leveling_allow_lossy_reencode audio_leveling_physical_both audio_leveling_aac_gain
[audio trim]
silence | wave | Silence at the start and end
    : What Trim song starts and ends reports, and what a cut leaves.
    tool_trim_seconds audio_trim_silence_seconds audio_trim_keep_seconds
noise | sliders | Background noise
    : How quiet a stretch must be.
    audio_trim_silence_level_db
[audio damaged]
unsupported | alert | Unsupported and empty files
    : Files that cannot be read as audio.
    scan_unsupported_audio zero_length_audio_report
sources | shield | Damaged sources
    : Real containers, RIFF wrappers and replacement copies.
    tool_check_final_frames tool_check_duration_header
    tool_check_flac_rebuild tool_check_mp4_container tool_check_hidden_songs
    damaged_source_container riff_wrapped_mp3_repair replacement_copy_search
decode | wave | Full decode check
    : How strictly a full decode judges, and its pace.
    decode_verify_sensitivity decode_verify_damaged_files decode_verify_workers
    decode_verify_share_pause_ms
manifest | list | Library manifest
    : A record of every file, checked on a schedule.
    library_manifest_decoded_md5 library_manifest_scope library_manifest_check_schedule
    library_manifest_check_day library_manifest_check_time library_manifest_check_missed
    library_manifest_check_depth
[safety compare_music]
backups | archive | Compare music backups
    : Mirror folders, and how copies are matched.
    backup_compare_mirror_roots backup_compare_depth
[plex connection]
plex | server | Plex integration
    : Your server, its token and the music library. Sync waits for a passed Test & Discover.
    plex_enabled plex_server_url plex_credential_ref plex_library_key @plexConnectionStatus
mapping | columns | Path mapping
    : This computer's music folder and the server's.
    plex_windows_root plex_server_root
guide | info | Read more
    : Plex in the full guide.
    @integrations:Documentation
[plex playlist_defaults]
order | list | Playlist defaults
    : New playlist order.
    tool_playlist_order
[plex sync]
when | clock | When Plex is updated
    : After every write, or when you ask.
    plex_sync_mode
changes | sync | What a sync changes in Plex
    : Direct, locked edits or a folder scan.
    tool_sync_compare plex_refresh_metadata plex_empty_field_policy @plexMetadataPolicyStatus
moves | swap | What moves with a renamed file
    : Playlists, stars and plays follow the file.
    plex_playlist_carry plex_rename_user_data_carry
agent | file | Files for Plex's music agent
    : Local artist and album sidecar files.
    plex_music_nfo_enabled
playlists | list | Playlists made in Plex
    : A recipe refreshing a playlist you made in Plex, and repeated tracks in a playlist.
    plex_playlist_refresh_existing plex_playlist_repeat_write_enabled plex_playlist_repeat_keep
after | sync | After a sync
    : Scans, posters, repairs and Various Artists items.
    plex_rescan_former_folders plex_poster_upload plex_retry_kept_differences
    artist_unify_plex_sync_all_fields plex_merge_sync_album_splits plex_various_artists_after_sync
rechecks | clock | Re-checks and waits
    : Posters checked twice, the re-check delay and artist waits.
    plex_second_poster_recheck plex_recheck_delay_seconds plex_artist_wait
[plex media_servers]
servers | server | Other media servers
    : Jellyfin, Emby, Navidrome, Lidarr, JRiver Media Center and Kodi.
    media_server_jellyfin media_server_emby media_server_navidrome media_server_lidarr
    media_server_jriver media_server_kodi media_server_trusted_certificates
jriver | swap | What JRiver gets
    : When JRiver's changes are sent, what a moved or removed copy's entry gives and keeps.
    jriver_update_mode jriver_moved_files jriver_history_to_carry jriver_own_fields
    jriver_old_entries
kodi | swap | What Kodi gets
    : When Kodi's changes are sent, its scans, ratings, Clean and cached covers.
    kodi_update_mode kodi_carry_history kodi_clean kodi_scan_old_folders kodi_rating_field
    kodi_refresh_covers
history | clock | Copies and pace
    : The copy of ratings and plays, and how fast requests go.
    media_server_history_copy media_server_request_pace
[plex check]
compares | check | What the check compares
    : Covers, articles, renames and splits.
    plex_check_artwork plex_check_leading_album_article plex_check_follow_renames
    plex_check_va_originals_correct plex_check_misfile_similarity plex_check_album_siblings
credits | people | Credits
    : Joint credits' ids and credited names.
    plex_check_joint_credit_ids plex_check_credited_names
posters | image | Posters
    : Unfetchable posters and poster size.
    plex_check_unfetchable_poster plex_check_poster_size
resync | sync | Re-sync
    : Batch size, pauses and limits of a re-sync.
    plex_check_resync_batch_size plex_check_resync_pause_seconds plex_check_resync_max_paths
    plex_check_resync_not_in_plex plex_check_resync_verify
various | layers | Various Artists albums
    : Who owns them in Plex, and convention albums.
    plex_various_artists_tag_authority plex_various_artists_split_repair_scope
    plex_various_artists_convention_albums
[plex regroup]
regroup | layers | Regrouping after writes
    : Albums Plex splits or misfiles after a write.
    plex_regroup_after_write plex_regroup_missing_album plex_regroup_scope
    plex_regroup_ignored_tags plex_regroup_shared_containers
verify | check | Verification
    : The checks after a regroup.
    plex_regroup_verify_attempts plex_regroup_verify_delay_seconds
sweeps | sync | Sweeps and merges
    : Stale frames, post-scan sweeps and split albums.
    stale_frames_rewrite_consolidate plex_post_scan_sweep plex_album_consolidation_mixed_groups
    plex_merge_split_albums_after_writes
scans | folder | Folder scans
    : Scanning a shared parent folder.
    plex_scan_parent_min_siblings plex_scan_parent_max_subfolders
[plex artists]
repair | people | Artist repair
    : Locked titles, wrong matches and other acts' tracks.
    plex_artist_repair_lock_titles plex_artist_repair_unmatch_contradicting
    plex_artist_repair_refile_tracks plex_artist_repair_joint_credits
merge | copies | Artist merge
    : Merging artist entries, and their spelling.
    plex_artist_merge_require_canonical_tags plex_artist_merge_agent_match_canonical
    plex_artist_merge_multi_match_spelling
mismatch | alert | Agent mismatches
    : Same-named acts matched to the wrong entry.
    plex_agent_mismatch_detection plex_agent_mismatch_fix plex_agent_mismatch_min_files
matches | search | Agent matches
    : Your choices, identity checks, file ids and splits.
    plex_agent_match_reviewer_override plex_agent_match_identity_check plex_agent_match_file_ids
    plex_agent_match_same_name_acts plex_agent_match_catalog_titles plex_agent_match_split_offer
[plex posters]
copies | image | Poster copies
    : Size and quality of the posters sent to Plex.
    plex_poster_upload_max_pixels plex_poster_upload_jpeg_quality
audit | search | Poster audit and repair
    : Fetches, misidentified albums and the cover choice.
    plex_poster_audit_workers plex_poster_misidentified_check
    plex_poster_repair_cover_choice
[plex health]
backups | database | Plex database backups
    : Where they are, and how old they may be.
    plex_database_folder plex_database_backup_check plex_database_backup_max_age_days
    plex_database_backup_fallback plex_database_backup_log_hours
health | pulse | Health checks and alerts
    : How often Plex is checked, and when you hear of an outage.
    plex_outage_alert_minutes plex_health_check_minutes
[plex waits]
busy | clock | A busy server
    : Attempts and the retry window.
    plex_read_retry_attempts plex_read_retry_seconds
indexing | clock | While Plex indexes
    : How long to wait for a scan.
    plex_nightly_followup
    plex_scan_progress_wait_seconds plex_scan_wait_max_seconds plex_scan_end_on_activity
[automation full_auto]
process | bolt | Full Auto Process
    : The one switch that lets BeatNeat approve and write alone.
    full_auto_processing_enabled confirm_full_auto_processing full_auto_reviewed_metadata
    full_auto_moderate_evidence
    kept_release_follow_up full_auto_album_move_undo full_auto_media_server_history
    full_auto_cue_sheets
batches | layers | Batches
    : Batch size, the Plex tail and preview reads.
    full_auto_batch_size full_auto_plex_tail full_auto_preview_identity_reuse
decisions | check | Reviewer decisions
    : Your Review decisions, in Full Auto.
    reviewer_decisions_in_full_auto reviewer_decision_pending_attention
    reviewer_decision_covers_in_full_auto reviewer_decision_stale_route
research | search | Research after a decision
    : Whether a decision ends the track's research.
    reviewer_decisions_close_research
[automation batches]
preview | list | Large batches
    : Compare the first 50 with the rest. The automation pilot writes and checks files.
    tools_write_pilot_first @batchPreview
duplicates | copies | Duplicates batches
    : The size of a duplicates batch, and groups that do not fit.
    duplicates_batch_max_groups duplicates_batch_max_files duplicates_batch_oversized
    duplicates_batch_split_groups
refusals | alert | Refusals
    : Standing and outage refusals, and how long they are remembered.
    batch_skip_standing_refusals duplicates_standing_refusal_members batch_refusal_memory_days
    duplicates_transient_refusals duplicates_report_stale_percent
runs | play | Runs
    : Failed batches, run history and resuming paused runs.
    batch_failure_policy batch_failure_limit operation_run_retention_days
    operation_runs_resume_after_restart
    source_outage_wait_seconds operation_runs_resume_after_outage
tranches | shield | Tranches
    : Pilots, gates, retries and checks of a tranche job.
    tranche_pilot_size tranche_gate_max_failures tranche_gate_counts tranche_pilot_auto_continue
    tranche_plex_outage tranche_post_write_audits tranche_retry_round tranche_plex_rechecks
    tranche_source_checks tranche_damaged_source_report
[automation automation]
token | key | API token file
    : The connection file automation clients read.
    automation_token_file_enabled automation_token_file
playback | play | Playback token
    : A token that allows playback only.
    automation_playback_token_enabled automation_playback_token_file
    @claudeExtensionActions
bridge | sync | Bridge retries
    : How long a client keeps retrying.
    automation_client_retry_seconds
takeover | monitor | Taking over writing
    : Idle time, the exit wait, and what happens on close.
    desktop_takeover_idle_seconds desktop_takeover_wait_minutes restart_drained_server_on_close
    @writerHandoverActions
browser | globe | Review in a browser
    : Review on this computer's browser: what it may do and for how long.
    browser_review_mode browser_review_port browser_review_session_hours
    browser_review_idle_minutes browser_review_job_controls
    browser_review_single_key_shortcuts browser_review_cover_thumbnails
    browser_review_full_paths browser_review_apply_enabled
    browser_review_apply_verification browser_review_apply_preview_minutes
    browser_review_apply_verified_minutes
closing | server | Closing during a server job
    : Keep a server job running, or pause it, when you close the window.
    server_job_on_window_close
[plugins plugins]
running | shield | Running plugins
    : Whether reviewed plugins may run, and whether automation may install them.
    plugins_allowed plugin_automation_installs plugin_evidence_in_deep_research
    @pluginsIsolationNote
development | pencil | Plugins in development
    : Unsigned plugins you write yourself, and where plugins are kept.
    plugins_developer_mode plugin_folder
[plugins limits]
proposals | list | Proposals
    : How many proposals one plugin may send into Review.
    plugin_proposals_per_run plugin_proposals_per_day
resources | gauge | Time, memory and processors
    : What one batch of a plugin may use.
    plugin_batch_time_limit_seconds plugin_memory_limit_mb plugin_cpu_limit_percent
[plugins installed]
installed | layers | Installed plugins
    : The plugins on this computer, and what removing one does.
    @pluginsInstalledNote @pluginsInstalledList plugin_removal_proposals
sandbox | shield | Remove plugin sandbox
    : Remove every plugin's sandbox profile and the runtime folder.
    @pluginSandboxRemoval
signing | key | Reviewer signing
    : For the designated reviewer: the reviewer key and the reviewed list it signs.
    @pluginReviewerSigning
[safety backups]
backups | archive | Backups for Undo
    : What every write keeps, where, and for how long.
    backup_strategy backup_directory backup_retention_days
removed | folder | Removed files
    : Where removed files go.
    local_removal_destination
history | list | Small writes and tag history
    : Backups of frames-only writes, and the tag history.
    frames_only_backup journal_tag_before_state
[safety limits]
limit | gauge | Recovery limit
    : How much recovery space writes may use.
    recovery_limit_mode recovery_max_file_count recovery_max_bytes recovery_min_free_percent
    full_auto_recovery_response secondary_recovery_directory
    @recoveryLimitStatus
sizing | sliders | Sizing
    : Your own limits, or the proposal.
    recovery_limit_sizing recovery_limit_proposal_share_percent
usage | pulse | Usage checks
    : How recovery usage is measured.
    recovery_usage_check recovery_usage_refresh_minutes recovery_usage_headroom_percent
[safety writes]
apply | check | Apply
    : Whether Apply asks, and the checks every write passes.
    write_confirmation_policy apply_changes_immediately apply_checks_stall_minutes
    @libraryWritePolicyNote
    @requiredSafetyPolicies external_edit_response
repairs | shield | Repairs before a write
    : Damaged and MPEG Layer II files at Apply, truncated final frames and wrong headers.
    approved_damage_handling approved_layer_ii_handling truncated_frame_handling
    duration_header_handling
editing | pencil | Tag edits
    : Tags from names, rehearsals and refused writes.
    tag_names_allow_overwrite rehearse_tag_writes
    isolate_failure_class
restore | archive | Restoring old values
    : Joined genres, ID3v1 comments and copied comments.
    credits_restore_genres credits_restore_id3v1_comment comment_frames_restore_trailer
conflicts | alert | Two approvals at once
    : Approvals of one file seconds apart.
    approval_conflict_seconds
[safety restores]
restores | archive | Bulk restores
    : Batch size, whole albums and the Plex re-sync.
    recovery_restore_batch_size recovery_restore_whole_albums recovery_restore_plex_sync
[safety database]
size | database | Database size
    : How big it is, and making it smaller without loss.
    @databaseSizeActions @databaseCopiesActions
compression | database | Compression
    : How the largest records are stored.
    database_compression
[appearance appearance]
look | contrast | Look
    : Theme, Text size, rows and motion.
    theme font_size table_row_height_mode documentation_width reduced_motion duration_display
start | home | Start and check-ups
    : The startup screen and the Library check-up.
    startup_screen library_checkup library_checkup_deep_schedule
menus | list | Menus and tools
    : The main menu's form, and when it shows Duplicates.
    main_menu_form duplicates_menu_visibility
navigation | swap | Back and Forward
    : What the top bar's Back and Forward step through.
    navigation_history_scope
[appearance home]
sections | home | Home sections
    : Which sections Home shows, the approval pace and interrupted runs.
    home_sections home_show_approval_pace review_pace_min_decisions review_pace_min_bulk_actions
    review_pace_break_seconds review_pace_window_days home_interrupted_run_days
refresh | clock | Refresh times
    : How often Home's figures refresh.
    home_system_refresh_seconds home_provider_refresh_minutes
warnings | alert | Warning points
    : When Home warns about recovery space, backups, AcoustID and fpcalc.
    home_recovery_warning_percent home_backup_warning_days home_acoustid_warning_days
    home_fpcalc_minimum_version
[appearance notifications]
notifications | bell | Windows notifications
    : When a long job finishes in the background.
    windows_notifications notification_sounds
[updates updates]
checks | download | Update checks
    : When BeatNeat looks for a new release.
    update_check_schedule
releases | list | Releases and token
    : Pre-releases, and the GitHub token.
    update_check_releases github_credential_ref
setup | archive | Setup downloads
    : How long setup keeps the saved part of a stopped download.
    installer_download_retention_days
sqlite | database | SQLite
    : The database engine and its updates.
    sqlite_library sqlite_auto_update
[updates diagnostics]
maintenance | shield | Maintenance
    : Profiles, database backups and the update check.
    @recoveryMaintenanceGroup
log | file | Diagnostics log
    : The redacted local log.
    diagnostics_enabled diagnostics_file_kib @diagnosticsPreview
monitor | pulse | Responsiveness monitor
    : Logging the window's stalls.
    responsiveness_monitor_enabled responsiveness_monitor_threshold_ms
"""


def _parse_subgroups(text: str) -> dict[tuple[str, str], tuple[SettingsSubgroup, ...]]:
    found: dict[tuple[str, str], list[SettingsSubgroup]] = {}
    place: tuple[str, str] | None = None
    pending: list[list[str]] = []

    def close() -> None:
        if place is None:
            return
        for key, icon, title, line, *members in pending:
            index = len(found.setdefault(place, []))
            found[place].append(
                SettingsSubgroup(
                    key,
                    place[0],
                    place[1],
                    title,
                    line,
                    icon,
                    index % SUBGROUP_TINTS + 1,
                    tuple(members),
                )
            )
        pending.clear()

    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            close()
            group, section = line[1:-1].split()
            GROUPS_BY_KEY[group].section(section)
            place = (group, section)
            continue
        if place is None:
            raise ValueError(f"SUBGROUPS_TABLE line {number}: no [group section] above it")
        if raw.startswith(" "):
            if not pending:
                raise ValueError(f"SUBGROUPS_TABLE line {number}: no sub-group above it")
            if line.startswith(":"):
                pending[-1][3] = line[1:].strip()
            else:
                pending[-1].extend(line.split())
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or not all(parts):
            raise ValueError(f"SUBGROUPS_TABLE line {number}: expected 'key | icon | title'")
        pending.append([parts[0], parts[1], parts[2], ""])
    close()
    return {place: tuple(groups) for place, groups in found.items()}


SUBGROUPS: Final[Mapping[tuple[str, str], tuple[SettingsSubgroup, ...]]] = _parse_subgroups(
    SUBGROUPS_TABLE
)
_SUBGROUP_OF: Final[Mapping[str, SettingsSubgroup]] = {
    member: subgroup
    for groups in SUBGROUPS.values()
    for subgroup in groups
    for member in subgroup.members
}


def subgroup_of(key: str) -> SettingsSubgroup | None:
    """The sub-group of a table line (a setting or an ``@`` row); None for a line the table
    does not list yet."""

    found = _SUBGROUP_OF.get(key)
    item = PLACEMENTS.get(key)
    if found is None or item is None or (found.group, found.section) != (item.group, item.section):
        return None
    return found


def section_subgroups(group: str, section: str) -> tuple[SettingsSubgroup, ...]:
    """A section's sub-groups in display order."""

    return SUBGROUPS.get((group, section), ())


def former_location(key: str) -> str:
    """Earlier words for search only. Links still use the original control name."""
    if key.startswith("backup_compare_"):
        return "Audio and formats Damaged and unsupported files Compare with backup copies"
    if key.startswith("tag_editor_"):
        return "Backups and recovery Writes Tag edits"
    if key == "tools_write_pilot_first":
        return "Appearance Menus and tools Write a pilot first"
    if key == "library_container_folders":
        return "Plex and media servers Posters Poster audit and repair bucket"
    if key == "deezer_enabled":
        return "Request rates and outages Requests per second"
    if key in {"cover_facts_at_scan", "cover_facts_read_workers"}:
        return "Library and scanning Folders and scanning Scans and checks Work at once"
    if key == "cover_facts_at_write":
        return "Albums view"
    item = PLACEMENTS.get(key)
    if item and item.section == "analytics":
        return "Folders and scanning Library view"
    if item and item.section == "analysis":
        return "Formats and conversion"
    return ""


def subgroup_path(key: str) -> str:
    """Where a setting's row is, by name: the group, the section and the sub-group, joined by
    ``PATH_SEPARATOR`` ("Identification and research", "Online sources", "AcoustID fingerprint
    lookup"); the group and section alone for a line without a sub-group."""

    item = PLACEMENTS.get(key)
    if item is None:
        return ""
    group = GROUPS_BY_KEY[item.group]
    parts = [group.label, group.section(item.section).label]
    subgroup = subgroup_of(key)
    if subgroup is not None:
        parts.append(subgroup.title)
    return PATH_SEPARATOR.join(parts)


# A setting the table does not list yet (a part that has not added its line) still shows, folded:
# the Assistant's settings in AI providers, any other one in the category
# of the tab whose form builds it. The layout test still fails until the line is added.
_LEGACY_TAB_SECTIONS: Final[Mapping[str, tuple[str, str]]] = {
    "library": ("library", "scanning"),
    "fingerprinting": ("identification", "fingerprints"),
    "providers": ("identification", "sources"),
    "naming": ("albums", "album_choice"),
    "artwork": ("covers", "sources"),
    "integrations": ("plex", "sync"),
    "safety": ("safety", "writes"),
    "appearance_diagnostics": ("appearance", "appearance"),
}
_UNLISTED_POSITION: Final = 1_000_000


def placement(key: str, legacy_tab: str = "") -> SettingPlacement:
    """Where ``key`` sits: its table line, else the fallback above (advanced)."""

    found = PLACEMENTS.get(key)
    if found is not None:
        return found
    if key.startswith("assistant_"):
        group, section = "ai", "assistant"
    else:
        group, section = _LEGACY_TAB_SECTIONS.get(legacy_tab, ("library", "scanning"))
    return SettingPlacement(key, group, section, ADVANCED, _UNLISTED_POSITION)


# The workspace's own settings, documented with Appearance.
_WORKSPACE_PLACEMENTS: Final[Mapping[str, SettingPlacement]] = {
    field: SettingPlacement(field, "appearance", "appearance", ESSENTIAL, 0)
    for field in sorted(WORKSPACE_FIELDS)
}
_WORKSPACE_LOCATIONS: Final[Mapping[str, str]] = {
    "settings_starting_profile": "Settings → Profile (the card above the groups)",
    "settings_show_advanced": "Settings → Always show advanced (beside the search)",
}


def reference_placement(field: str, legacy_tab: str = "") -> SettingPlacement:
    """Where a setting is documented, including fields without a form row."""

    if field in LEGACY_FIELDS:
        section = "formats" if field == "mood_analysis_enabled" else "sound"
        group = _SECTION_CATEGORY["library", section]
        return SettingPlacement(field, group, section, ADVANCED, _UNLISTED_POSITION)
    return _WORKSPACE_PLACEMENTS.get(field) or placement(field, legacy_tab)


def setting_location(field: str, label: str, legacy_tab: str = "") -> str:
    """Where a person finds the setting: "Settings → Albums and releases → Album choice →
    Advanced → Duet"."""

    if field in _WORKSPACE_LOCATIONS:
        return _WORKSPACE_LOCATIONS[field]
    if field in LEGACY_FIELDS:
        return f"{label} ({_WITHOUT_ROW[field]})"
    item = placement(field, legacy_tab)
    group = GROUPS_BY_KEY[item.group]
    parts = ["Settings", group.label, group.section(item.section).label]
    if not item.essential:
        parts.append("Advanced")
    parts.append(label)
    return " → ".join(parts)


def row_key(object_name: str, legacy_tab: str, label: str) -> str:
    """The ``@`` key of a row without a setting: its control's object name, else
    ``<legacy tab>:<label>`` (the shared ``documentationLinkButton`` name counts as none)."""

    if object_name and object_name != "documentationLinkButton":
        return f"@{object_name}"
    return f"@{legacy_tab}:{label.replace('&', '').strip()}"


def setting_placements() -> tuple[SettingPlacement, ...]:
    """The lines that place a setting (no ``@`` rows), in table order."""

    return tuple(item for item in PLACEMENTS.values() if not item.key.startswith("@"))


def group_settings(group: str, tier: Tier | None = None) -> tuple[SettingPlacement, ...]:
    """One group's settings in table order, optionally of one tier only."""

    return tuple(
        item
        for item in setting_placements()
        if item.group == group and (tier is None or item.tier == tier)
    )


# -- Why each setting sits where it does (the review document) ----------------------------------

# A section's reason for its essential (E) or advanced (A) settings, unless REASONS names one.
SECTION_REASONS: Final[Mapping[tuple[str, str, str], str]] = {
    ("inbox", "intake", "E"): "Where new music arrives and when to check it.",
    ("inbox", "intake", "A"): "When to check and whether to include new songs in Full Auto.",
    ("library", "scanning", "E"): "Where music is found; set once when you start.",
    ("library", "scanning", "A"): "Tuning for scans and coverage checks; defaults fit most.",
    ("library", "full_auto", "E"): "Decides whether and how BeatNeat writes on its own.",
    (
        "library",
        "full_auto",
        "A",
    ): "Full Auto batches and reviewer decisions; matter once it is on.",
    ("library", "analytics", "A"): "How charts count songs, show plays and respond to clicks.",
    ("names", "tag_editor", "E"): "Whether to edit tags by hand from the Library.",
    ("names", "tag_editor", "A"): "Limits on the size and fields of a tag edit.",
    ("library", "analysis", "E"): "Review mood and choose when to measure songs.",
    ("library", "formats", "E"): "Decides whether file formats change.",
    ("library", "formats", "A"): "Conversion details; the defaults are lossless or standard.",
    ("library", "damaged", "A"): "How damaged and unsupported files are reported.",
    ("library", "loudness", "E"): "Choose playback loudness and what Audio leveling changes.",
    ("library", "sound", "E"): "How exact a lossless file made from a lossy song is.",
    ("library", "sound", "A"): "Only for a saved recipe that runs on new songs.",
    ("library", "trim", "E"): "What Trim song starts and ends reports and what a cut leaves.",
    ("library", "trim", "A"): "Only for recordings with audible background noise.",
    ("library", "loudness", "A"): "Measurement choices and how Audio leveling can change audio.",
    ("library", "duplicates", "E"): "Decides which copy of a song is kept.",
    ("library", "duplicates", "A"): "Fine-tuning of duplicate matching and ranking.",
    ("library", "quality", "A"): "The audio-quality model's thresholds, for comparing rips.",
    ("library", "user_data", "E"): "Decides whether a removed copy's ratings and plays survive.",
    ("library", "user_data", "A"): "How ratings, plays and tags merge; the defaults carry all.",
    ("library", "batches", "A"): "Batch sizes, refusals and tranche gates of long runs.",
    ("identification", "fingerprints", "E"): "Identification starts with a fingerprint.",
    ("identification", "fingerprints", "A"): "Fingerprint runs and short or damaged clips.",
    ("identification", "sources", "E"): "Your consent and the sources that are asked.",
    ("identification", "research", "E"): "Trades fresh answers against speed.",
    ("identification", "research", "A"): "Research lanes, waits and caches.",
    ("identification", "identity", "A"): "Doubtful identities; the defaults hold them for Review.",
    ("identification", "review", "E"): "Choose whether to review and apply albums together.",
    ("identification", "review", "A"): "How Review shows evidence and refreshes the queue.",
    ("identification", "rates", "A"): "Request rates and outages; defaults respect each limit.",
    ("identification", "mirror", "A"): "Only for a self-hosted MusicBrainz mirror.",
    ("identification", "content", "A"): "Comedy, sound bites and other clips; speech add-on.",
    (
        "identification",
        "assistant",
        "E",
    ): "Whether the Assistant is offered, who answers, what it sends.",
    ("identification", "assistant", "A"): "The model and the address a chosen provider needs.",
    (
        "identification",
        "ai_evidence",
        "E",
    ): "Who writes AI evidence for hard tracks, what it sends and costs; both off.",
    ("identification", "ai_apps", "E"): "Which AI apps may use BeatNeat, and what they may do.",
    ("identification", "ai_evidence", "A"): "Models, caps per item and run, and Ollama's address.",
    ("albums", "album_choice", "E"): "Decides the album of nearly every song.",
    ("albums", "album_choice", "A"): "A specific album-choice case; the default follows history.",
    ("albums", "singles", "E"): "The most common case of all.",
    ("albums", "singles", "A"): "A specific case of singles, edits, remixes or long versions.",
    ("albums", "soundtracks", "E"): "Common in most libraries.",
    ("albums", "soundtracks", "A"): "A specific soundtrack case.",
    ("albums", "compilations", "E"): "Keeps compilations from becoming songs' albums.",
    ("albums", "compilations", "A"): "A specific compilation or collection case.",
    ("albums", "editions", "E"): "Decides every album's date.",
    ("albums", "editions", "A"): "Editions, regional titles and dates in special cases.",
    ("albums", "discogs", "A"): "Discogs as proof of early releases (needs Discogs).",
    ("albums", "approved", "A"): "How earlier approvals and twins meet today's rules.",
    ("albums", "full_auto", "A"): "When Full Auto leaves an album decision for Review.",
    ("albums", "conflicts", "A"): "What happens when two rules disagree.",
    ("names", "files", "E"): "Decides every file and folder name.",
    ("names", "files", "A"): "Length limits and taken names.",
    ("names", "artists", "E"): "Decides how artists are spelled.",
    ("names", "artists", "A"): "Spellings in special cases.",
    ("names", "featured", "E"): "Visible in every player's artist list.",
    ("names", "featured", "A"): "Album artists of special credits.",
    ("names", "joint", "A"): "Joint and band credits in special cases.",
    ("names", "composers", "A"): "Composer and classical credits, for classical collections.",
    ("names", "values", "A"): "How values you type yourself are written.",
    ("names", "genres", "A"): "Junk genres, one spelling per genre, merges and the genre repair.",
    (
        "names",
        "policies",
        "E",
    ): "Which fields a proposal may change: your standing Keep current per field.",
    (
        "names",
        "policies",
        "A",
    ): "The policies of the credit fields, and the values you type yourself.",
    ("covers", "embedding", "E"): "Decides whether and how covers are written.",
    ("covers", "embedding", "A"): "When a cover may replace another.",
    ("covers", "sources", "E"): "The sources a cover search asks; some need your key.",
    ("covers", "sources", "A"): "More sources and how many are asked at once.",
    ("covers", "discogs", "A"): "Discogs searches for singles' and old releases' covers.",
    ("covers", "editions", "A"): "Which edition's cover an album gets.",
    ("covers", "reviewed", "A"): "Covers you chose in Review: sizes, retries and checks.",
    ("covers", "representative", "A"): "Images for releases without an original cover.",
    ("covers", "albums_view", "E"): "Decides which albums the Albums view calls Small cover.",
    ("covers", "albums_view", "A"): "Live shows in the Albums view; your genre decides by default.",
    ("plex", "connection", "E"): "Needed to reach Plex at all; set once per computer.",
    ("plex", "sync", "E"): "Decides what a sync changes in Plex.",
    ("plex", "media_servers", "E"): "Connect a server and set which library folders it covers.",
    ("plex", "sync", "A"): "Sync details: posters, re-checks and waits.",
    ("plex", "check", "A"): "What the Plex check compares and repairs.",
    ("plex", "regroup", "A"): "How Plex's album containers are regrouped after writes and scans.",
    ("plex", "artists", "A"): "Plex artist repairs and agent matches.",
    ("plex", "posters", "A"): "Poster copies and audits.",
    ("plex", "health", "A"): "Plex health checks and its database backups.",
    ("plex", "waits", "A"): "How long to wait for a busy Plex.",
    ("safety", "backups", "E"): "Decides what Undo can restore and where backups go.",
    ("safety", "backups", "A"): "Backups of frames-only writes and the tag history.",
    ("safety", "limits", "E"): "How much recovery space writes may use before they stop.",
    ("safety", "limits", "A"): "How the recovery space is measured and proposed.",
    ("safety", "writes", "E"): "Whether Apply asks; every safety check runs either way.",
    ("safety", "writes", "A"): "Write rehearsal and repair details; writes stay verified.",
    ("safety", "restores", "A"): "Bulk restore batches.",
    ("safety", "database", "E"): "How big the database is, and making it smaller without loss.",
    ("safety", "database", "A"): "How the database stores its largest records.",
    ("safety", "automation", "A"): "The background server's tokens and take-over waits.",
    ("plugins", "plugins", "E"): "Whether plugins may run at all, and who may install them.",
    ("plugins", "plugins", "A"): "Plugin evidence in research, developer mode and the folder.",
    ("plugins", "limits", "E"): "How many proposals a plugin may send; the defaults are cautious.",
    ("plugins", "limits", "A"): "The time and memory one batch may use.",
    ("plugins", "installed", "E"): "The plugins on this computer and what removing one does.",
    ("appearance", "appearance", "E"): "How the window looks; changed often.",
    ("appearance", "home", "E"): "Choose which sections Home shows, and in what order.",
    ("appearance", "home", "A"): "Dashboard refresh times and warning points.",
    ("appearance", "notifications", "E"): "Whether long jobs notify you in the background.",
    ("appearance", "updates", "E"): "When BeatNeat looks for a new release.",
    ("appearance", "updates", "A"): "Release channel, GitHub token and the SQLite library.",
    ("appearance", "diagnostics", "E"): "Profiles, database backups and the update check.",
    ("appearance", "diagnostics", "A"): "The redacted local log, on by default.",
}

# Settings whose reason differs from their section's.
REASONS: Final[Mapping[str, str]] = {
    "default_library_location": "Where every folder picker starts; set once per computer.",
    "default_recursive": "Whether a new music folder includes its subfolders.",
    "full_auto_processing_enabled": "The one switch that lets BeatNeat approve and write alone.",
    "confirm_full_auto_processing": "Whether Continue asks about songs left after a pause.",
    "full_auto_album_move_undo": "Offer one Undo for a completed whole-album move.",
    "full_auto_media_server_history": "Protect playlists and play history on connected servers.",
    "full_auto_cue_sheets": "Protect cue sheets when Full Auto moves or renames songs.",
    "full_auto_moderate_evidence": "What Full Auto does with moderately sure matches.",
    "kept_release_follow_up": "Sends an album Full Auto kept back to Review.",
    "content_mismatch_files": "Renames files whose content is another format.",
    "matroska_rename_to_mka": "Proposes .mka names for audio-only WebM and MKV files.",
    "content_personal_name_words": "When words like family mark a personal recording.",
    "fingerprint_retry_outdated_failures": "Retries fingerprints an older version failed.",
    "plex_merge_split_albums_after_writes": "Merges a folder's album Plex split after a write.",
    "commercial_recognition": "Offers one paid AudD lookup after approval of a short excerpt.",
    "commercial_recognition_invoice_microunits": "Use the amount per lookup from your invoice.",
    "commercial_recognition_spending_limit_microunits": "Limit total paid and uncertain lookups.",
    "research_hard_track_threshold": "Which proposals gather the extra evidence below.",
    "research_confidence_routing": "Score or evidence confidence for Review and Full Auto.",
    "accuracy_report_schedule": "A monthly read-only report of the confidence's accuracy.",
    "accuracy_report_day": "The day of each month the accuracy report runs.",
    "accuracy_report_time": "The local time the monthly accuracy report runs.",
    "accuracy_report_window_days": "The days of decisions the accuracy report measures.",
    "accuracy_report_refit_rule": "When the report suggests a refit you approve.",
    "research_catalog_identity_evidence": "Apple's song search as evidence; off by default.",
    "research_catalog_first_edition_date": "A store's first-edition year, for Review.",
    "research_album_sequence_evidence": "Folder track lengths against releases.",
    "research_exact_edition": "Check edition tags and complete CD rips against catalogs.",
    "research_live_music_archive": "Live shows looked up by date; off by default.",
    "research_backup_tags": "A backup copy's tags as evidence; read only.",
    "research_fingerprint_release_evidence": "Albums of every fingerprint match.",
    "research_lyrics_evidence": "Sung words against lyrics; costs CPU time.",
    "lyrics_lookup": "Optional online lookup and a separately confirmed tag write.",
    "lyrics_write_lrc": "Also save reviewed synced lyrics to an .lrc file.",
    "local_lyrics_enabled": "Copy lyrics between a song and a file beside it, offline.",
    "tag_import_blank_cells": "Choose what blank cells do to mapped tags in CSV imports.",
    "research_fingerprint_leads": "Every fingerprint match's albums reach the album rules.",
    "research_tag_match_rerun": "Tag-confirming matches researched when album rules change.",
    "research_repeat_failure_backoff": "A track failing the same way waits for a change.",
    "lossless_conversion_enabled": "Whether WAV and SHN files become FLAC.",
    "lossless_conversion_replace_originals": "What happens to an original after its conversion.",
    "ffmpeg_executable": "Conversions and playback need ffmpeg; set once per computer.",
    "duplicate_copies_required_proof": "How sure a duplicate must be before a copy can go.",
    "duplicate_copies_keep_per_format_class": "Whether a lossless and a lossy copy are both kept.",
    "duplicate_copies_album_scope": "Whether removals stay within one album.",
    "duplicate_copies_keep_whole_albums": "Keeps complete albums together.",
    "duplicate_copies_location_priority": "Which of your folders wins between equal copies.",
    "duplicate_copies_video_tracks": "Whether music videos can be grouped or removed as copies.",
    "duplicate_copies_sound_workshop": "Whether copies you made yourself count as duplicates.",
    "fingerprint_executable": "Fingerprints need fpcalc; set once per computer.",
    "automatic_fingerprinting": "Whether new files are fingerprinted after each scan.",
    "online_lookup_enabled": "Your consent for any provider lookup; nothing is asked without it.",
    "acoustid_enabled": "Fingerprint lookups need the application and user API keys.",
    "acoustid_credential_ref": ACOUSTID_APPLICATION_KEY_DESCRIPTION,
    "acoustid_contributions_enabled": "Let Review offer a separately confirmed contribution.",
    "musicbrainz_enabled": "The main source of identification and research.",
    "wikidata_release_corroboration_enabled": "Linked release evidence you can ask for in Review.",
    "discogs_search_enabled": "Discogs adds catalog evidence when you have a token.",
    "deezer_enabled": "A free source of covers and artist pictures; no account needed.",
    "discogs_credential_ref": "The keyring reference of the Discogs token.",
    "cache_ttl_days": "How long provider answers are reused.",
    "assistant_enabled": "Whether the window offers the Assistant at all.",
    "assistant_provider": "Who answers; nothing is sent until one is chosen.",
    "assistant_privacy": "What the Assistant may send: your consent, like Network privacy.",
    "assistant_send_full_folder_paths": "Include the drive or share and every parent folder.",
    "assistant_claude_model": "The default Claude model suits most questions.",
    "assistant_model": "Only for an OpenAI-compatible endpoint or Ollama; per computer.",
    "assistant_endpoint_url": "Only for an OpenAI-compatible endpoint or Ollama; per computer.",
    "ai_evidence_monthly_ceiling_usd": (
        "Zero blocks paid requests. A limit never gives permission to send anything."
    ),
    "ai_research_report_provider": "Who writes research reports on hard tracks; off by default.",
    "ai_cover_reading_provider": "Who reads hard tracks' covers; off by default.",
    "ai_research_report_sends": "What a report may send: your consent, like Network privacy.",
    "ai_research_report_monthly_budget_usd": "The most reports may cost in a month.",
    "ai_cover_reading_monthly_budget_usd": "The most cover readings may cost in a month.",
    "ai_research_report_ollama_model": "Only for Ollama; per computer.",
    "ai_cover_reading_ollama_model": "Only for Ollama; per computer.",
    "ai_evidence_ollama_url": "Only for an Ollama server elsewhere; per computer.",
    "original_album_policy": "The main rule: which album a song is filed under.",
    "album_title_source": "Where a proposal's album title comes from.",
    "album_change_track_numbers": "Track numbers when a song moves to another album.",
    "album_choice_single_later_album": "A single that later appeared on an album.",
    "album_choice_va_original_later_album": "Songs first released on a soundtrack or compilation.",
    "album_choice_hits_collection_album": "Whether a hits collection can be a song's album.",
    "full_auto_hold_compilation_albums": "Keeps chart and promo compilations out of writes.",
    "album_choice_date_source_order": "Which source decides an album's date.",
    "title_repeat_suffix": "Numbering repeated titles is the safe default (as in the wireframe).",
    "album_choice_duet_credit_order": "Billing order of joint credits (as in the wireframe).",
    "path_update_mode": "Whether files are renamed and moved, or only their tags change.",
    "copy_shared_album_images": "Copy album images when some tracks move to a same-album folder.",
    "move_folder_rest": "Keep scans, logs and playlists with an album that gets a new folder.",
    "playlist_files_follow_changes": "Keep local playlists linked to tracks after a reviewed move.",
    "playlist_index_enabled": "Find those playlists quickly: check only the folders that changed.",
    "playlist_index_full_listing_days": "How often the playlist search lists every folder anyway.",
    "playlist_index_check_mode": "When every folder is checked for new playlists.",
    "naming_template": "The pattern every file and folder name follows.",
    "include_disc_when_single": "Whether single-disc albums show a disc number.",
    "artist_name_canonical_source": "Where an artist's one spelling comes from.",
    "approved_credit_spelling": "Which spelling approved artist names are written in.",
    "fill_missing_sort_names": "Fill empty artist sort names from the approved release.",
    "fill_missing_song_artists": "Save each artist on a collaboration in a separate list.",
    "song_artists_id3v24": "Move an ID3v2.3 tag to ID3v2.4 when it gets that list.",
    "artist_names_alphabet": "Write names from other alphabets in yours, from MusicBrainz.",
    "artist_names_alphabet_languages": "Language codes, your first choice first.",
    "artist_names_alphabet_scripts": "Names in these alphabets never change.",
    "featured_artist_policy": "Whether featured guests stay in the Artist tag.",
    "featured_artist_join_style": "How a featured guest is written (feat., ft.).",
    "album_artist_featured_credit": "Whether the album artist names featured guests.",
    "credit_model_classical_artist": "Matters for classical collections only.",
    "fill_missing_conductor": "Use a confirmed conductor only when the field is empty.",
    "fill_missing_orchestra": "Use a confirmed orchestra only when the field is empty.",
    "fill_missing_soloists": "Use a classical recording's soloists only when the field is empty.",
    "embed_artwork": "The one switch that allows any cover to be written into files.",
    "confirm_artwork_replacement": "Whether replacing an existing cover asks first.",
    "artwork_max_dimension": "The largest cover written into a file.",
    "artwork_release_group_enabled": "The main cover source (Cover Art Archive).",
    "artwork_local_sources_enabled": "Folder images and the album's other tracks.",
    "artwork_plex_source_enabled": "The cover Plex already shows.",
    "allow_web_artwork_in_full_auto": "Web covers stay manual unless you chose one.",
    "reviewed_cover_min_pixels": "The 300 px preferred minimum suits most players.",
    "plex_enabled": "Turns the Plex connection on or off.",
    "plex_music_nfo_enabled": "Offers a reviewed export of local artist and album NFO files.",
    "plex_server_url": "Where your Plex Media Server is.",
    "plex_credential_ref": "The keyring reference of your Plex token.",
    "plex_library_key": "Which Plex music library is compared and synced.",
    "plex_windows_root": "This computer's side of the path mapping.",
    "plex_server_root": "The Plex host's side of the path mapping.",
    "plex_sync_mode": "Compare first, update Plex automatically or start a sync yourself.",
    "plex_refresh_metadata": "Whether a sync updates and locks fields and covers in Plex.",
    "plex_empty_field_policy": "What Plex keeps when a file's field is blank.",
    "plex_playlist_carry": "Keeps playlist entries when files are renamed or replaced.",
    "plex_playlist_refresh_existing": "Allows a confirmed recipe to refresh a Plex-made playlist.",
    "plex_playlist_repeat_write_enabled": "Allows a scratch restoration check and repeat removal.",
    "plex_playlist_repeat_keep": "Chooses which occurrence to keep when a Plex track repeats.",
    "plex_rename_user_data_carry": "Gives renamed files their Plex stars, plays and tags.",
    "plex_rescan_former_folders": "Plex drops a moved file's old item at once.",
    "jriver_update_mode": "On request until the real-install check passes.",
    "jriver_moved_files": "Pointing keeps every JRiver field and playlist place.",
    "jriver_history_to_carry": "Your own fields go only into empty ones, never tag fields.",
    "jriver_own_fields": "Names of fields you made in JRiver, one per line.",
    "jriver_old_entries": "Waits until your JRiver build is verified; no file is touched.",
    "media_server_history_copy": "Keeps history safe when an entry is already gone.",
    "media_server_request_pace": "Lower it if playback stutters while BeatNeat works.",
    "media_server_trusted_certificates": "Only for an HTTPS address with its own certificate.",
    "kodi_update_mode": "On request until the real-install check passes.",
    "kodi_carry_history": "Kodi forgets a moved file's history otherwise.",
    "kodi_clean": "Clean runs only from Tools, after its preview.",
    "kodi_scan_old_folders": "The old song goes from Kodi at once.",
    "kodi_rating_field": "Your own rating is Kodi's user rating.",
    "kodi_refresh_covers": "Kodi never rechecks a cached cover on its own.",
    "research_punctuation": "Plain hyphens and apostrophes in titles and albums.",
    "hidden_folders": "Moves files out of folders hidden by a leading dot.",
    "approval_conflict_seconds": "Flags two quick approvals of one file; rarely changed.",
    "backup_strategy": "Whether every write keeps a full backup for Undo.",
    "backup_directory": "Where backups and recovery copies go; set once per computer.",
    "backup_retention_days": "How old a backup must be before cleanup offers it.",
    "installer_download_retention_days": "How long setup keeps saved model downloads.",
    "browser_review_mode": "Read or decide Review in a browser on this computer.",
    "browser_review_port": "The local port browser Review listens on.",
    "browser_review_session_hours": "How long a browser stays signed in.",
    "browser_review_idle_minutes": "How long an unused browser stays signed in.",
    "browser_review_job_controls": "Pause, Stop and Continue jobs from a browser.",
    "browser_review_single_key_shortcuts": "A, K, S, P, J and U in browser Review.",
    "browser_review_cover_thumbnails": "Small covers read from the files themselves.",
    "browser_review_full_paths": "Whole paths instead of names in the Library.",
    "browser_review_apply_enabled": "Apply approved files from this computer's browser.",
    "browser_review_apply_verification": "How BeatNeat verifies a browser Apply.",
    "browser_review_apply_preview_minutes": "How long the exact Apply preview stays open.",
    "browser_review_apply_verified_minutes": "How long verification remains valid.",
    "apply_changes_immediately": "Whether Apply asks; every safety check runs either way.",
    "theme": "Midnight, Daylight or Follow Windows.",
    "startup_screen": "Show the startup checklist always, when startup is slow, or never.",
    "library_checkup": "Refresh saved Library check-up findings when idle or on request.",
    "library_checkup_deep_schedule": "Schedule read-only audits through the background server.",
    "main_menu_form": "Keep the main menu wide or narrow, or let it fit the window.",
    "duplicates_menu_visibility": "Choose when Duplicates shows in the workspace menu.",
    "tools_write_pilot_first": "Offer a separate pilot for large BPM and key writes.",
    "navigation_history_scope": "Every place you open, or one step per workspace.",
    "font_size": "The Text size of every screen.",
    "documentation_width": "The width of paragraphs in the full guide.",
    "table_row_height_mode": "How tall table rows are.",
    "reduced_motion": "Stills busy indicators and sliding menus.",
    "duration_display": "How lengths are written in tables.",
    "review_evidence_drawer": "A view preference of Review; its drawer's own box saves it too.",
    "review_why_pane_start": "Start with Why collapsed, expanded, or as you last left it.",
    "review_row_hover": "A view preference of Review; the card shows by default.",
    "review_k_key": "Keep as is by default; or K moves to the previous proposal, as before.",
    "review_start_state": "Open Review on To decide, or on every state.",
    "review_album_mode": "Review and apply one folder's album proposals with one Undo.",
    "review_queue_reread_seconds": "How often Review reads its whole queue during busy work.",
    "musicbrainz_mirror_url": "Only for a self-hosted mirror.",
    "scan_batch_size": "A performance setting; the default suits most databases.",
    "library_statistics_retention": "The statistics history keeps itself tidy by default.",
    "cover_facts_at_scan": "Scans record cover facts by default; only scan speed changes.",
    "cover_facts_read_workers": "A load setting for the network share; the default suits most.",
    "decode_verify_workers": "A load setting for this computer and its share; 8 suits most.",
    "decode_verify_share_pause_ms": "Pacing for a busy network share; 0 reads at full speed.",
    "decode_verify_sensitivity": "How strictly the Full decode check judges; Standard suits most.",
    "decode_verify_damaged_files": "Whether decode damage holds automatic writes, as by default.",
    "worker_processes": "A performance setting for this computer; Automatic suits most.",
    "nas_read_lanes": "A load setting for the network share; the default suits most.",
    "cover_facts_at_write": "Writes read cover facts again by default; it only reads tags.",
    "rule_conflict_updates": "Refusing rules without a winner protects every save.",
    "update_check_releases": "Pre-releases are included by default.",
}


def reason(key: str) -> str:
    """Why ``key`` sits where it does: its own reason, else its section's."""

    if key.startswith(("tool_", "backup_compare_")):
        return "Sets the starting choices for a manual check or preview."
    found = REASONS.get(key)
    if found is not None:
        return found
    item = _SOURCE_PLACEMENTS.get(key) or placement(key)
    tier = "E" if item.essential else "A"
    return SECTION_REASONS.get((item.group, item.section, tier), "")


def split_review_markdown(
    labels: Mapping[str, str],
    presets: tuple[tuple[str, str, str, Mapping[str, str]], ...] = (),
) -> str:
    """The review document: a table per group (label, key, essential or advanced,
    reason), then the starting profiles. ``labels`` names each setting as Settings shows it;
    ``presets`` lists each profile's key, name, summary and its values that differ from today's
    defaults (already written as text)."""

    lines = [
        "# Settings: the essential/advanced split and the starting profiles",
        "",
        "Generated from `src/beatneat/ui/settings_layout.py` (`SETTINGS_SPLIT`, one line per "
        "setting) and `src/beatneat/application/settings_presets.py` (`SETTINGS_PRESETS`). "
        "To change the split, edit a setting's line: its section and E (essential) or A "
        "(advanced). Nothing else decides where a setting shows.",
        "",
    ]
    total = len(setting_placements())
    essentials = sum(1 for item in setting_placements() if item.essential)
    lines.append(
        f"{total} settings: {essentials} essential, {total - essentials} advanced. "
        "Essentials show first in each group; advanced settings fold under "
        '"Advanced · N settings" (Albums and releases: "N rules") unless *Always show '
        "advanced* is on."
    )
    lines.append("")
    lines.append("| Group | Essential | Advanced |")
    lines.append("|---|---:|---:|")
    for group in SETTINGS_GROUPS:
        lines.append(
            f"| {group.label} | {len(group_settings(group.key, ESSENTIAL))} | "
            f"{len(group_settings(group.key, ADVANCED))} |"
        )
    lines.append("")
    for group in SETTINGS_GROUPS:
        lines.append(f"## {group.label}")
        lines.append("")
        lines.append(group.description)
        lines.append("")
        for tier in (ESSENTIAL, ADVANCED):
            for section in group.sections:
                items = [
                    item for item in group_settings(group.key, tier) if item.section == section.key
                ]
                if not items:
                    continue
                heading = section.label if tier == ESSENTIAL else f"{section.label} (advanced)"
                lines.append(f"### {heading}")
                lines.append("")
                lines.append("| Setting | Key | Split | Reason |")
                lines.append("|---|---|---|---|")
                for item in items:
                    label = labels.get(item.key, item.key).replace("|", "\\|")
                    lines.append(f"| {label} | `{item.key}` | {tier} | {reason(item.key)} |")
                lines.append("")
    if presets:
        lines.append("## Starting profiles")
        lines.append("")
        lines.append(
            "A profile is a set of values for the portable settings (machine paths, keyring "
            "references and the speech add-on's machine settings are never part of one). "
            "Settings shows the chosen profile, counts the settings changed from it and marks "
            'each one "Changed from profile" with a Reset. Choosing another profile sets its '
            "values as unsaved changes that the save bar lists before Save."
        )
        lines.append("")
        for key, name, summary, values in presets:
            lines.append(f"### {name} (`{key}`)")
            lines.append("")
            lines.append(summary)
            lines.append("")
            if not values:
                lines.append("Today's defaults: no values differ.")
            else:
                lines.append("| Setting | Key | Value |")
                lines.append("|---|---|---|")
                for field, text in values.items():
                    label = labels.get(field, field).replace("|", "\\|")
                    lines.append(f"| {label} | `{field}` | {text} |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "ADVANCED",
    "ESSENTIAL",
    "GROUPS_BY_KEY",
    "GROUP_KEYS",
    "LEGACY_FIELDS",
    "PLACEMENTS",
    "REASONS",
    "SECTION_REASONS",
    "SETTINGS_GROUPS",
    "SETTINGS_SPLIT",
    "SUBGROUPS",
    "WORKSPACE_FIELDS",
    "SettingPlacement",
    "SettingsGroup",
    "SettingsSection",
    "SettingsSubgroup",
    "Tier",
    "group_settings",
    "placement",
    "reason",
    "reference_placement",
    "row_key",
    "section_subgroups",
    "setting_location",
    "setting_placements",
    "split_review_markdown",
    "subgroup_of",
    "subgroup_path",
]
