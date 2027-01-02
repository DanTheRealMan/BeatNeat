"""Portable settings profile privacy and validation tests."""

import json
import os
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import settings_profile
from beatneat.application.settings_profile import (
    _MAXIMUM_PROFILE_BYTES,
    PROFILE_SCHEMA,
    V0772B_PROFILE_FIELDS,
    V0779B_PROFILE_FIELDS,
    V0780_MACHINE_LOCAL_FIELDS,
    V0782A_PROFILE_FIELDS,
    V0782B_PROFILE_FIELDS,
    V0783_PROFILE_FIELDS,
    V0784_PROFILE_FIELDS,
    V0785_PROFILE_FIELDS,
    V0786_PROFILE_FIELDS,
    V0787_PROFILE_FIELDS,
    V0788A_PROFILE_FIELDS,
    V0788B_PROFILE_FIELDS,
    V0789_PROFILE_FIELDS,
    V0790A_PROFILE_FIELDS,
    V0790B_PROFILE_FIELDS,
    V0791_PROFILE_FIELDS,
    V0792_PROFILE_FIELDS,
    V0793_PROFILE_FIELDS,
    V0794A_PROFILE_FIELDS,
    V0794B_PROFILE_FIELDS,
    V0795_PROFILE_FIELDS,
    V0796A_PROFILE_FIELDS,
    V0796B_PROFILE_FIELDS,
    V0796C_PROFILE_FIELDS,
    SettingsProfileError,
    SettingsProfileService,
)
from beatneat.config import UserSettings

_V10_ARTWORK_FIELDS = {
    "artwork_release_group_enabled",
    "artwork_local_sources_enabled",
    "artwork_plex_source_enabled",
    "fanarttv_enabled",
    "theaudiodb_enabled",
    "lastfm_enabled",
    "brave_image_search_enabled",
    "allow_web_artwork_in_full_auto",
    "artwork_max_parallel_sources",
}


def _downgrade_before_v10(document: dict[str, object]) -> None:
    settings = document["settings"]
    assert isinstance(settings, dict)
    for field in _V10_ARTWORK_FIELDS:
        settings.pop(field)
    settings.pop("backup_strategy")
    settings.pop("plex_empty_field_policy")
    settings.pop("full_auto_moderate_evidence")
    settings.pop("album_change_track_numbers")
    settings.pop("discogs_search_enabled")
    settings.pop("truncated_frame_handling")
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")


_V0769_PORTABLE = (
    "plex_scan_end_on_activity",
    "plex_scan_parent_min_siblings",
    "plex_scan_parent_max_subfolders",
    "musicbrainz_requests_per_second",
    "deezer_requests_per_second",
    "itunes_requests_per_second",
    "acoustid_requests_per_second",
    "musicbrainz_fixed_id_cache_days",
)
# 0.7.70 part A (profiles v34): the durable reviewer decisions (0.7.71 retired the fourth,
# reviewer_decision_stale_holds: see _V0771A_PORTABLE and RETIRED_STALE_HOLDS_FIELD).
_V0770A_PORTABLE = (
    "reviewer_decisions_in_full_auto",
    "reviewer_decision_covers_in_full_auto",
    "reviewer_decisions_close_research",
)
# 0.7.70 part B (profiles v35; part A takes v34).
_V0770B_PORTABLE = (
    "full_auto_cover_only_without_candidate",
    "full_auto_quarantine_compilation_folder_art",
    "plex_second_poster_recheck",
    "artwork_linked_discogs_for_singles",
    "artwork_discogs_single_search",
)
# 0.7.71 part A (profiles v36): the logic decisions made selectable;
# reviewer_decision_stale_route replaced 0.7.70's reviewer_decision_stale_holds.
_V0771A_PORTABLE = (
    "artwork_discogs_single_requests",
    "artwork_discogs_single_eps",
    "artwork_discogs_single_offer_reissues",
    "artwork_discogs_single_offer_undated",
    "artwork_discogs_single_year_window",
    "artwork_discogs_single_countries",
    "full_auto_store_graphic_cover",
    "reviewer_decision_stale_route",
    "reviewer_decision_pending_attention",
    "full_auto_keep_live_remix_sources",
    "full_auto_album_folder_min_tracks",
    "plex_merge_sync_album_splits",
)
# 0.7.72 part A (profiles v37): the scheduled update checks.
_V0772A_PORTABLE = ("update_check_schedule", "update_check_releases")
# 0.7.72 part B (profiles v38): whether an album change that keeps the previous album's cover
# because of the store-graphic setting is flagged.
_V0772B_PORTABLE = ("full_auto_store_graphic_album_change",)
RETIRED_STALE_HOLDS_FIELD = "reviewer_decision_stale_holds"
# 0.7.73 (profiles v39; v37 and v38 are 0.7.72's): the album-choice rules' settings.
_V0773_PORTABLE = (
    "album_choice_single_later_album",
    "album_choice_much_later_album_years",
    "album_choice_va_original_later_album",
    "album_choice_bonus_track_album",
    "album_choice_late_edition_years",
    "album_choice_duet_album",
    "album_choice_hits_collection_debut",
    "album_choice_hits_collection_album",
    "album_choice_b_side_before_soundtrack",
    "album_choice_lead_single_before_soundtrack",
    "album_choice_artist_soundtrack",
    "album_choice_composer_soundtrack_artist",
    "album_choice_archival_score",
    "album_choice_archival_score_years",
    "album_choice_several_name_soundtrack_artist",
    "album_choice_mixed_credit_soundtrack",
    "album_choice_edit_album",
    "full_auto_single_only_automatic_last_year",
)
# 0.7.77 (profiles v40): rules (j)-(o) and review fixes.
_V0777_PORTABLE = (
    "album_choice_single_before_hits_collection",
    "album_choice_collection_new_recording",
    "album_choice_film_composer_soundtrack_artist",
    "album_choice_artist_credited_compilation",
    "album_choice_single_title_clash",
    "album_choice_ep_later_album",
    "album_choice_flagged_release_rank",
    "album_choice_other_act_recording",
    "full_auto_proposal_without_release",
    "written_twin_checks",
    "album_artist_featured_credit",
    "full_auto_album_artist_variant",
    "full_auto_identity_mismatch",
)
# 0.7.78 part A (profiles v41): the research lane beside writes and the run retention.
_V0778A_PORTABLE = ("research_lane_concurrent", "operation_run_retention_days")
# 0.7.79 part A (profiles v43): the accuracy engine.
_V0779A_PORTABLE = (
    "album_choice_earliest_release",
    "album_choice_earliest_release_lookups",
    "album_choice_earliest_release_lead",
    "album_choice_negative_marker_routing",
    "album_choice_version_identity",
    "album_choice_version_tolerance_seconds",
    "album_choice_fingerprint_identity",
)
# 0.7.79 part B (profiles v44): the Discogs release proof and the credit model.
_V0779B_PORTABLE = (
    "discogs_release_proof",
    "discogs_release_proof_last_year",
    "discogs_release_proof_78s_any_year",
    "discogs_release_proof_full_auto",
    "discogs_release_proof_requests",
    "discogs_release_proof_length_tolerance_seconds",
    "discogs_release_proof_albums",
    "discogs_release_proof_alternatives",
    "discogs_release_proof_cover",
    "credit_model_composer_artist",
    "credit_model_classical_artist",
    "credit_model_composer_field",
    "credit_model_full_auto",
    "credit_model_work_lookups",
    "credit_model_length_tolerance_seconds",
    "credit_model_composer_names",
)
# 0.7.82 part A (profiles v45): the tranche jobs.
_V0782A_PORTABLE = ("tranche_pilot_size", "tranche_gate_max_failures")
# 0.7.82 part B (profiles v46; v45 is part A's): the Plex check and tool-planned batches.
_V0782B_PORTABLE = (
    "plex_check_artwork",
    "plex_check_follow_renames",
    "plex_check_va_originals_correct",
    "plex_check_misfile_similarity",
    "plex_check_album_siblings",
    "plex_check_resync_batch_size",
    "plex_check_resync_pause_seconds",
    "plex_check_resync_max_paths",
    "plex_check_resync_not_in_plex",
    "plex_check_resync_verify",
    "full_auto_batch_size",
    "duplicates_batch_max_groups",
    "duplicates_batch_max_files",
    "recovery_restore_batch_size",
    "recovery_restore_whole_albums",
    "recovery_restore_plex_sync",
    "batch_skip_standing_refusals",
    "batch_refusal_memory_days",
    "batch_failure_policy",
)
# 0.7.83 (profiles v47): the reviewed-cover minimum size, Discogs full-size covers and the
# held-row re-review's Full Auto holds.
_V0783_PORTABLE = (
    "reviewed_cover_min_pixels",
    "reviewed_cover_discogs_full_size",
    "full_auto_fingerprint_disagrees_release",
    "full_auto_unreliable_header_duration",
    "full_auto_placeholder_title",
)
# 0.7.84 (profiles v48): rules (p)-(z).
_V0784_PORTABLE = (
    "album_choice_edition_only_release",
    "album_choice_same_day_single_soundtrack",
    "album_choice_single_much_later_album",
    "album_choice_band_credit",
    "album_choice_duet_without_primary_album",
    "album_choice_longer_take",
    "album_choice_collection_remix",
    "album_choice_promo_release",
    "album_choice_split_soundtrack",
    "album_choice_repackage_release",
)
# 0.7.85 (profiles v49): duplicate copies per format class, Discogs pins checked as the
# reviewer downloaded them.
_V0785_PORTABLE = (
    "duplicate_copies_acoustic_match",
    "duplicate_copies_keep_per_format_class",
    "plex_various_artists_after_sync",
    "reviewed_cover_discogs_same_url",
)
# 0.7.86 (profiles v50): representative covers and the preferred cover size.
_V0786_PORTABLE = (
    "reviewed_cover_below_minimum",
    "representative_cover_kinds",
    "representative_cover_generated",
    "representative_cover_license",
    "full_auto_representative_covers",
)
# 0.7.87 (profiles v51): oversized duplicates components, the candidate artwork's Discogs
# sources and the A-side search, library.fingerprint.missing.
_V0787_PORTABLE = (
    "duplicates_batch_oversized",
    "duplicates_batch_split_groups",
    "artwork_candidate_discogs_sources",
    "artwork_a_side_album_search",
    "fingerprint_skip_folders",
    "fingerprint_run_chunk_size",
    "fingerprint_run_workers",
)
# 0.7.88 part A (profiles v52): the recovery limit proposed from the recovery volume.
_V0788A_PORTABLE = (
    "recovery_limit_proposal_share_percent",
    "recovery_limit_sizing",
    "library_rescan_after_rule_change",
    "library_coverage_check_days",
)
# 0.7.90 part A (profiles v54): rules (aa)-(an), the Various
# Artists split-repair scope and the duplicate re-audit's churn skips.
_V0790A_PORTABLE = (
    "album_choice_debut_best_of_album",
    "album_choice_name_tag_artist_conflict",
    "album_choice_duet_credit_order",
    "album_choice_regional_title",
    "album_choice_retitled_reissue",
    "album_choice_charity_ensemble",
    "album_choice_charity_ensemble_names",
    "album_choice_va_soundtrack_lead_act",
    "album_choice_duet_credited_artist_album",
    "album_choice_va_original_album_edition",
    "album_choice_date_source_order",
    "album_choice_unordered_single_soundtrack",
    "album_choice_concept_album",
    "artist_name_preferred_spellings",
    "artwork_original_country_front",
    "plex_various_artists_split_repair_scope",
    "plex_various_artists_convention_albums",
    "duplicate_reaudit_skip_tie_break_swaps",
    "duplicate_reaudit_skip_truncated_frame_only",
    # Rules (ao)-(aw).
    "album_choice_same_day_duet_albums",
    "album_choice_solo_single_band_tag",
    "album_choice_uncontradicted_precise_date",
    "album_choice_library_fingerprint_identity",
    "album_choice_regional_twin_title",
    "reviewed_cover_replace_on",
)
# 0.7.89 (profiles v53): who owns a Various Artists album in Plex, the playlist target of a
# removed duplicate.
_V0789_PORTABLE = (
    "plex_various_artists_tag_authority",
    "duplicate_copies_playlist_target",
)
# 0.7.90 part B (profiles v54): generated cover text, the research share of the provider rate
# limiters, a tagger's identity the file's names contradict, approved credits' spelling.
_V0790B_PORTABLE = (
    "representative_generated_cover_text",
    "provider_rate_research_share",
    "research_embedded_identity_conflict",
    "approved_credit_spelling",
)
# 0.7.91 (profiles v55): rules (ay)-(bn) (second set) and review
# findings.
_V0791_PORTABLE = (
    "album_choice_unordered_single_hits_collection",
    "album_choice_later_main_edition_date",
    "album_choice_machine_renamed_file_name",
    "album_choice_instrumental_file_name",
    "album_choice_credited_name",
    "album_choice_showcase_group_album",
    "album_choice_debut_edition_country",
    "album_choice_new_mix_rerelease",
    "album_choice_va_library_copy_evidence",
    "album_choice_unordered_single_compilation",
    "album_choice_debut_singles_collection",
    "album_choice_album_before_single",
    "album_choice_reissue_only_catalog_date",
    "album_artist_accompaniment_credit",
    "approved_copy_contradictions",
    "album_choice_library_fingerprint_holds",
    "album_choice_track_position_edition",
    "approved_album_spelling",
    # Review findings.
    "album_title_source",
    "album_choice_tag_year_original",
    # Rules (bo)-(bt) (third set).
    "album_choice_title_song_soundtrack",
    "album_choice_soundtrack_edit_single",
    "album_choice_studio_cast_album",
    "album_choice_edit_b_side_parent",
    "album_choice_long_version",
    "album_choice_classical_va_copy",
)
# 0.7.92 (profiles v56): rules (bu)-(by) (fourth set) and review
# findings.
_V0792_PORTABLE = (
    "album_choice_near_match_mix",
    "album_choice_themes_collection",
    "album_artist_split_single",
    "album_choice_hits_bonus_disc",
    "album_choice_soundtrack_rerecording",
    "duration_mismatch_hold",
    # Finding 7: resuming runs after a restart.
    "operation_runs_resume_after_restart",
    # Finding 5: re-encoded and unavailable reviewed covers.
    "reviewed_cover_reencoded_pin",
    "reviewed_cover_caa_rendition_fallback",
)
# 0.7.93 (profiles v57): storage outages.
_V0793_PORTABLE = (
    "source_outage_wait_seconds",
    "operation_runs_resume_after_outage",
)
# 0.7.94 part A (profiles v58): the group-processing throughput and robustness settings.
_V0794A_PORTABLE = (
    "tranche_gate_counts",
    "tranche_pilot_auto_continue",
    "tranche_plex_outage",
    "tranche_post_write_audits",
    "tranche_retry_round",
    "full_auto_plex_tail",
    "full_auto_preview_identity_reuse",
    "reviewed_cover_caa_large_original",
    "cover_retry_verification",
)
# 0.7.94 part B (profiles v58): rules (bz)-(cf) and A1, A2, A7, A8, A9
# and the contradictions audit's second fix.
_V0794B_PORTABLE = (
    "album_choice_demo_album",
    "album_choice_score_cue_soundtrack",
    "album_choice_bbc_session_soundtrack",
    "album_choice_remix_album",
    "album_choice_radio_edit_collection",
    "album_choice_foreign_edition_album",
    "album_choice_bonus_disc_b_side",
    "album_choice_twin_decision_lead",
    "album_choice_twin_precise_date",
    "album_artist_joint_track_credit",
    "album_choice_track_position_ambiguous",
    "identity_fingerprint_conflict",
    "fingerprint_alignment_max_seconds",
    "deep_research_complete_deferred",
    "deep_research_completion_wait_seconds",
    "deep_research_outage_wait_seconds",
    "musicbrainz_503_backoff",
    "breaker_failure_threshold",
    "breaker_max_cooldown_seconds",
    "approved_contradictions_spelling",
    "approved_contradictions_va_authority",
    "spelling_splits_authority",
    "artwork_discogs_various_artists_master",
)
# 0.7.95 (profiles v59): rules (cg) and (ch), the rule-conflict
# detector and the SQLite update policy.
_V0795_PORTABLE = (
    "artist_name_release_billing",
    "album_choice_edition_recording",
    "album_choice_radio_edit_recording",
    "album_artist_joint_album",
    "album_write_original_frames",
    "representative_cover_tie_in",
    "rule_conflict_updates",
    "rule_conflict_evidence",
    "sqlite_auto_update",
)
# 0.7.96 (profiles v60) part A: rules (cv)-(dg) (ninth set), the
# contradictions audit's release facts and aligned identity, remasters in duplicate quality.
_V0796A_PORTABLE = (
    "album_choice_length_fingerprint_identity",
    "album_choice_long_version_lp",
    "album_choice_near_match_remix_title",
    "album_choice_independent_debut",
    "album_choice_reissue_soundtrack_song",
    "album_choice_remaster_outtake_date",
    "album_title_original_edition",
    "album_choice_implausible_musicbrainz_date",
    "album_choice_same_month_composer_soundtrack",
    "approved_contradictions_evidence",
    "approved_contradictions_identity",
    "approved_copy_album_rips",
    "approved_longer_copy_no_fingerprint",
    "approved_regional_twins",
    "duplicate_copies_quality_remaster",
    "album_artist_various_on_artist_album",
)
# 0.7.96 part B (profiles v60): rules (cn)-(cu) (non-music content),
# clearing fields in values rows, short clips' fingerprints, representative-cover keywords and
# same-name acts, Plex regrouping after tag writes.
_V0796B_PORTABLE = (
    "content_class_detection",
    "content_grouping_shape",
    "content_grouping_min_clips",
    "content_grouping_date",
    "content_comedy_genre",
    "content_unidentified_artist",
    "content_no_artist_credit",
    "content_personal_recordings",
    "content_clip_credit",
    "reviewer_values_clear",
    "fingerprint_short_clip_containment",
    "fingerprint_too_short",
    "representative_cover_keyword_overrides",
    "representative_cover_same_name_acts",
    "plex_regroup_after_write",
    "plex_regroup_missing_album",
    "plex_regroup_scope",
    "plex_regroup_ignored_tags",
    "plex_post_scan_sweep",
    "stale_frames_rewrite_consolidate",
)
# 0.7.96 (profiles v60) part C: the group-processing analysis's Tier 3 and the per-track Plex
# time of small tranches.
_V0796C_PORTABLE = (
    "tranche_plex_rechecks",
    "plex_recheck_delay_seconds",
    "plex_artist_wait",
    "plex_retry_kept_differences",
    "plex_poster_upload",
    "full_auto_reviewed_cover_resolution",
    "research_skip_known_holds",
    "artwork_discover_cooldown",
    "research_lane_conflict",
    "processing_lanes_deep_research",
)
# 0.7.96 (profiles v60): the three parts' settings, which v59 profiles (0.7.95) predate.
_V0796_PORTABLE = (*_V0796A_PORTABLE, *_V0796B_PORTABLE, *_V0796C_PORTABLE)
# 0.7.97 (profiles v61) part A: the write path and accuracy, which v60 profiles (0.7.96) predate.
_V0797A_PORTABLE = (
    "manual_value_convergence",
    "album_artist_convergence_scope",
    "album_artist_convergence_spelling",
    "frames_only_backup",
    "title_repeat_suffix",
    "tranche_source_checks",
    "fingerprint_decode_fallback",
    "tranche_damaged_source_report",
    "write_display_only_spelling",
    "tranche_filename_collisions",
    "approval_conflict_seconds",
    "album_date_film_premiere",
    "fingerprint_window_compare",
    "stereo_rerecording_signal",
    "stereo_era_first_year",
)
# 0.7.97 part B (profiles v61): the regroup settle, mixed duplicate-album groups, MPEG Layer II
# under .mp3 (ruling dj) and its bitrate, Plex agent matches of same-named acts.
_V0797B_PORTABLE = (
    "plex_regroup_verify_attempts",
    "plex_regroup_verify_delay_seconds",
    "plex_album_consolidation_mixed_groups",
    "mp2_in_mp3_container",
    "mp2_conversion_bitrate",
    "plex_agent_mismatch_detection",
    "plex_agent_mismatch_fix",
    "plex_agent_mismatch_min_files",
)
# 0.7.97 (profiles v61): both parts' settings, which v60 profiles (0.7.96) predate.
_V0797_PORTABLE = (*_V0797A_PORTABLE, *_V0797B_PORTABLE)
# 0.7.98 (profiles v62) part A: a removed duplicate's user data, which v61 profiles (0.7.97)
# predate.
_V0798A_PORTABLE = (
    "duplicate_copies_carry_user_data",
    "duplicate_copies_user_data_target",
    "duplicate_copies_user_data_rating",
    "duplicate_copies_user_data_play_counts",
    "duplicate_copies_user_data_tags",
    "duplicate_copies_user_data_file_frames",
)
# 0.7.98 part B (profiles v62): review findings.
_V0798B_PORTABLE = (
    "plex_agent_match_reviewer_override",
    "plex_agent_match_identity_check",
    "plex_agent_match_file_ids",
    "scan_unsupported_audio",
    "zero_length_audio_report",
    "damaged_source_container",
    "library_manifest_decoded_md5",
    "library_manifest_scope",
    "duplicates_plex_outage",
    "duplicate_copies_numbered_titles",
    "replacement_copy_search",
    "plex_database_backup_check",
    "plex_database_backup_max_age_days",
    "plex_outage_alert_minutes",
    "plex_health_check_minutes",
)
# 0.7.98 (profiles v62): both parts' settings, which v61 profiles (0.7.97) predate.
_V0798_PORTABLE = (*_V0798A_PORTABLE, *_V0798B_PORTABLE)
# 0.7.99 (profiles v63): review findings, which v62 profiles (0.7.98) predate.
_V0799_PORTABLE = (
    "plex_agent_match_same_name_acts",
    "plex_agent_match_catalog_titles",
    "album_frames_without_date",
    "musicbrainz_mirror_fallback",
    "musicbrainz_mirror_wait_seconds",
    "musicbrainz_mirror_health_check_minutes",
    "musicbrainz_mirror_alert_minutes",
    "plex_check_joint_credit_ids",
    "joint_credit_ids_lookups",
    "duplicate_user_data_backup_cache",
    "duplicate_user_data_restore_plan",
    "duplicate_user_data_live_lookup",
    "duplicate_user_data_read_workers",
)
# 0.8.0 (unreleased; profiles v64): the findings after the 0.7.99 deploy, which v63 profiles
# (0.7.99) predate.
_V0800_PORTABLE = (
    "plex_check_credited_names",
    "duplicates_audit_album_scope",
    "duplicates_standing_refusal_members",
    "duplicates_transient_refusals",
    "duplicates_receipt_user_data",
    "duplicates_report_stale_percent",
    "plex_agent_match_split_offer",
)
# 0.8.1 (unreleased; profiles v65): review findings, which v64
# profiles (0.8.0) predate.
_V0801_PORTABLE = (
    "plex_check_unfetchable_poster",
    "plex_check_poster_size",
    "plex_poster_upload_max_pixels",
    "plex_poster_upload_jpeg_quality",
    "plex_poster_audit_workers",
    "plex_poster_repair_cover_choice",
    "plex_poster_misidentified_check",
    "plex_regroup_shared_containers",
    "plex_database_backup_fallback",
    "plex_database_backup_log_hours",
    "riff_wrapped_mp3_repair",
    "joint_credit_non_act_tails",
    "joint_credit_single_artist_check",
)
# 0.8.4 (profiles v66, one version for the parts of 0.8.4): the desktop's Row height (part A),
# Windows notifications for long jobs (part B) and the library statistics snapshots' retention
# (part C), which v65 profiles (0.8.1 to 0.8.3) predate.
_V0804A_PORTABLE = ("table_row_height_mode",)
_V0804B_PORTABLE = ("windows_notifications",)
_V0804C_PORTABLE = ("library_statistics_retention",)
_V0804_PORTABLE = (*_V0804A_PORTABLE, *_V0804B_PORTABLE, *_V0804C_PORTABLE)
# 0.8.5 (v67): the Review refresh's evidence drawer.
_V08XR_PORTABLE = ("review_evidence_drawer",)
# 0.8.7 (v68): the Assistant side panel: its switch, provider, Claude model and privacy level,
# which v67 profiles (0.8.5 and 0.8.6) predate; its endpoint and model are machine-local.
_V08XI_PORTABLE = (
    "assistant_enabled",
    "assistant_provider",
    "assistant_claude_model",
    "assistant_privacy",
)
_V08XI_MACHINE_LOCAL = ("assistant_endpoint_url", "assistant_model")
# Mixed covers and banners (0.8.17): the cache-space banner's thresholds are this computer's;
# profiles of 0.8.16 and older never recorded them.
_V08XK_MACHINE_LOCAL = ("cache_space_warning_percent", "cache_space_danger_percent")
# Restarting a drained server on close (0.8.20): whether a desktop starts the API server it drained
# again when it closes is this computer's; profiles of 0.8.19 and older never recorded it.
_V08XO_MACHINE_LOCAL = ("restart_drained_server_on_close",)
# Junk genres and restoring real genres (0.8.21): the genre repair's mirror folders are this
# computer's paths; profiles of 0.8.20 and older never recorded them.
_V08XP2_MACHINE_LOCAL = ("genre_restore_mirror_roots",)
# A responsive desktop (0.8.33): the responsiveness monitor and its threshold are this
# computer's diagnostic; profiles of 0.8.32 and older never recorded them.
_V0833B_MACHINE_LOCAL = ("responsiveness_monitor_enabled", "responsiveness_monitor_threshold_ms")
# 0.8.35 (part QD): the worker processes and the share's read lanes are machine-local.
_V0835D_MACHINE_LOCAL = ("worker_processes", "nas_read_lanes")
_V0837AI_MACHINE_LOCAL = (
    "ai_research_report_ollama_model",
    "ai_cover_reading_ollama_model",
    "ai_evidence_ollama_url",
)
# 0.8.37 (part RP): the Full decode check's workers and share pause.
_V0837RP_MACHINE_LOCAL = ("decode_verify_workers", "decode_verify_share_pause_ms")
# Library integrity audits (0.8.37 part QX): the comparison's mirror folders, machine-local,
# which the preserved lists of 0.8.35 and 0.8.36 profiles lack.
_V0837QX_MACHINE_LOCAL = ("backup_compare_mirror_roots",)
# One v82 for the 0.8.37 parts: the machine-local settings a v81 profile (0.8.36) never recorded.
_V0838CXA_MACHINE_LOCAL = (
    "ai_research_report_model",
    "ai_cover_reading_model",
    "ai_evidence_lm_studio_url",
    "assistant_send_full_folder_paths",
    "ai_evidence_custom_input_price_usd",
    "ai_evidence_custom_output_price_usd",
    "ai_evidence_custom_free",
)

_V0837_MACHINE_LOCAL = (*_V0837AI_MACHINE_LOCAL, *_V0837RP_MACHINE_LOCAL, *_V0837QX_MACHINE_LOCAL)
# The Settings refresh (part S; profiles v69): the starting profile and the Always show
# advanced switch, which v68 profiles (0.8.7 to 0.8.10) and older predate.
_V08XS_PORTABLE = ("settings_starting_profile", "settings_show_advanced")
# The Albums view (part AV; profiles v70): its Small cover threshold and its live-show
# detection, which v69 profiles (0.8.11 and 0.8.12) predate.
_V08XAV_PORTABLE = ("albums_small_cover_min_pixels", "albums_live_show_detection")
# The cover facts (part AF; profiles v70): the Read cover facts job's parallel reads and the
# scan's recording, which v69 profiles (0.8.11 and 0.8.12) and older predate.
_V08XAF_PORTABLE = ("cover_facts_read_workers", "cover_facts_at_scan")
# Speed and cover freshness (0.8.15; profiles v71): whether a write's stale cover facts are read
# again after it, which v70 profiles (0.8.14) and older predate.
_V08XP_PORTABLE = ("cover_facts_at_write",)
# Mixed covers and banners (0.8.17; profiles v72): the album's main cover rule and whether
# compilation albums are left out of Mixed covers, which v71 profiles (0.8.15, 0.8.16) predate.
_V08XK_PORTABLE = ("mixed_covers_main_cover", "mixed_covers_compilations")
# Cover ties (0.8.19; profiles v73): whether a tied Mixed covers album is offered for the
# user's pick, which v72 profiles (0.8.17) predate.
_V08XL_PORTABLE = ("mixed_covers_ties",)
# Junk genres and restoring real genres (0.8.21; profiles v74): the genre rules and the genre
# repair's sources and scope, which v73 profiles (0.8.19, 0.8.20) predate.
_V08XP2_PORTABLE = (
    "junk_genres",
    "genre_spelling",
    "genre_values",
    "genre_descriptors",
    "genre_descriptor_values",
    "genre_content_labels",
    "genre_merges",
    "genre_restore_sources",
    "genre_repair_scope",
)
# Paths too long to write (0.8.x, unreleased; profiles v75): whether a write renames a file whose
# path is too long to keep, which v74 profiles (0.8.21 to 0.8.23) predate.
_V08XT_PORTABLE = ("over_long_paths",)
# Identification fixes (0.8.x unreleased, part F; profiles v75, one schema with paths too long to
# write): a fingerprint-confirmed edit's parent album and the MusicBrainz mirror's busy retries and
# browse time limit, which v74 profiles (0.8.21 to 0.8.23) predate.
_V08XF_PORTABLE = (
    "album_choice_fingerprint_edit",
    "musicbrainz_mirror_busy_retries",
    "musicbrainz_browse_time_limit_seconds",
)
# Plex ratings and plays follow renamed files (0.8.x, unreleased; profiles v76): whether a
# renamed file's Plex user data follows it, which v75 profiles (0.8.24) predate.
_V08XRC_PORTABLE = ("plex_rename_user_data_carry",)
# Values that match their approval (0.8.x, unreleased; profiles v77): the kept album's follow-up
# and the renaming of files named as another format, which v76 profiles (0.8.25, 0.8.26) predate.
_V08XC_PORTABLE = ("kept_release_follow_up", "content_mismatch_files")
# Lossless audio repairs (0.8.x, unreleased, part D; profiles v77): what Full Auto does
# with a wrong duration header, which v76 profiles (0.8.25, 0.8.26) predate.
_V08XD_PORTABLE = ("duration_header_handling",)
# Fingerprint failures, unreadable files and personal names (0.8.x, unreleased, part Y;
# profiles v78): when a name's personal words count and whether an older fingerprint engine's
# failures are retried, which v77 profiles (0.8.27, 0.8.28) predate.
_V08XY_PORTABLE = (
    "content_personal_name_words",
    "fingerprint_retry_outdated_failures",
    "plex_merge_split_albums_after_writes",
)
# Review hover card and recovery cleanup (0.8.x, unreleased, part H; profiles v79): what hovering
# a Review row shows, which v78 profiles (0.8.29) predate.
_V08XH_PORTABLE = ("review_row_hover",)
# Smaller database (0.8.x, unreleased, part Z; profiles v80): how the database stores its large
# documents, which v79 profiles (0.8.30) predate.
_V08XZ_PORTABLE = ("database_compression",)
# Accuracy on hard tracks (0.8.36 part AC; profiles v81): hard-track evidence, which v80
# profiles predate.
_V08XAC_PORTABLE = (
    "research_hard_track_threshold",
    "research_confidence_routing",
    "research_catalog_identity_evidence",
    "research_catalog_first_edition_date",
    "research_album_sequence_evidence",
    "research_live_music_archive",
    "research_backup_tags",
    "research_fingerprint_release_evidence",
    "research_lyrics_evidence",
)
# Known limitations (0.8.36 part LM; profiles v81): how a file stores several genres, which v80
# profiles (0.8.31 to 0.8.35) predate.
_V0836LM_PORTABLE = ("genre_multi_value_format",)
# Accuracy round 2 (0.8.37 part AC2; profiles v82): which v81 profiles (0.8.36) predate.
_V0837AC2_PORTABLE = (
    "research_fingerprint_leads",
    "research_tag_match_rerun",
    "research_repeat_failure_backoff",
)
# Duplicate ranking and the re-audit of past removals (0.8.36 part DQ; profiles v81): how a
# repairable finding ranks, the proof a duplicate needs and how the re-audit's swaps are approved,
# which v80 profiles (0.8.31 to 0.8.35) predate.
_V0836DQ_PORTABLE = (
    "duplicate_copies_repairable_defects",
    "duplicate_copies_repair_bitrate_steps",
    "duplicate_copies_repair_over_transcode",
    "duplicate_copies_repair_kept_copies",
    "duplicate_copies_recording_proof",
    "duplicate_copies_other_mix",
    "duplicate_reaudit_execute",
)
_V0837AI_PORTABLE = (
    "ai_research_report_provider",
    "ai_research_report_claude_model",
    "ai_research_report_sends",
    "ai_research_report_searches_per_track",
    "ai_research_report_track_budget_usd",
    "ai_research_report_run_budget_usd",
    "ai_research_report_monthly_budget_usd",
    "ai_cover_reading_provider",
    "ai_cover_reading_claude_model",
    "ai_cover_reading_image_budget_usd",
    "ai_cover_reading_run_budget_usd",
    "ai_cover_reading_monthly_budget_usd",
    "ai_evidence_in_research",
    "ai_evidence_tracks",
)
# Limitations (0.8.37 part LA; profiles v82): punctuation research adds, hidden folders and the
# Plex scan of the folders moved files left, which v81 profiles (0.8.36) predate.
_V0837LA_PORTABLE = ("research_punctuation", "hidden_folders", "plex_rescan_former_folders")
# Field write policies and the Full decode check (0.8.37 part RP; profiles v82): which v81
# profiles (0.8.36) and older predate.
_V0837RP_PORTABLE = (
    "field_policy_title",
    "field_policy_artist",
    "field_policy_album",
    "field_policy_date",
    "field_policy_genre",
    "field_policy_composer",
    "field_policy_producer",
    "field_policy_publisher",
    "field_policy_reviewer_values",
    "decode_verify_sensitivity",
    "decode_verify_damaged_files",
)
# Library integrity audits (0.8.37 part QX; profiles v82): genres an older write lost, the
# scheduled Library manifest check and the comparison with backup copies, which v81 profiles
# (0.8.36) predate.
_V0837QX_PORTABLE = (
    "genre_loss_restore",
    "library_manifest_check_schedule",
    "library_manifest_check_day",
    "library_manifest_check_time",
    "library_manifest_check_missed",
    "library_manifest_check_depth",
    "backup_compare_depth",
)
# Desktop clarity (0.8.37 part LE; profiles v82): when Review reads its whole queue again after
# changes, which v81 profiles (0.8.36) predate.
_V0837LE_PORTABLE = ("review_queue_reread_seconds",)
# One v82 for the 0.8.37 parts: a v81 profile (0.8.36) names none of their settings.
_V0837_PORTABLE = (
    *_V0837AC2_PORTABLE,
    *_V0837AI_PORTABLE,
    *_V0837LA_PORTABLE,
    *_V0837RP_PORTABLE,
    *_V0837QX_PORTABLE,
    *_V0837LE_PORTABLE,
)
# 0.7.88 part B (profiles v52): the detailed duplicate-quality model and the audio-quality
# analysis.
_V0788B_PORTABLE = (
    "duplicate_copies_quality_model",
    "duplicate_copies_quality_factors",
    "duplicate_copies_quality_bitrate_band_percent",
    "duplicate_copies_quality_vbr_preference",
    "duplicate_copies_quality_vbr_credit_percent",
    "duplicate_copies_quality_codec_equivalence",
    "duplicate_copies_transcode_sensitivity",
    "duplicate_copies_quality_clipping_per_minute",
    "duplicate_copies_quality_quiet_margin_lu",
    "duplicate_copies_quality_dr_margin_db",
    "duplicate_copies_analysis_enabled",
    "duplicate_copies_analysis_seconds",
    "duplicate_copies_analysis_on_preview",
    "duplicate_copies_analysis_preview_max_files",
    "duplicate_copies_analysis_skip_folders",
)
# 0.7.69 part B (profiles v33).
_V0769B_PORTABLE = (
    "artwork_edition_ranking",
    "full_auto_reviewed_cover_store",
    "full_auto_reviewed_cover_retry",
    "full_auto_verify_va_originals",
    "full_auto_hold_compilation_albums",
    "full_auto_single_album_proof",
)
_V0768_PORTABLE = (
    "plex_artist_merge_multi_match_spelling",
    "duplicate_copies_carry_skip_compilations",
)
_V0766_PORTABLE = (
    "duplicate_copies_keep_whole_albums",
    "duplicate_copies_whole_album_min_tracks",
    "duplicate_copies_rank_sync_backups_last",
)
_V0765_PORTABLE = (
    "artwork_include_linked_discogs",
    "plex_artist_merge_agent_match_canonical",
    "full_auto_reviewed_cover_on_held_tracks",
)
_V0763_PORTABLE = (
    "plex_artist_merge_require_canonical_tags",
    "duplicate_copies_prefer_fitting_folders",
)
_V0762_PORTABLE = (
    "plex_artist_repair_lock_titles",
    "plex_artist_repair_unmatch_contradicting",
    "plex_artist_repair_refile_tracks",
    "plex_artist_repair_joint_credits",
)
_V0761_PORTABLE = (
    "duplicate_copies_quality_order",
    "duplicate_copies_duration_tolerance_seconds",
    "duplicate_copies_required_proof",
    "duplicate_copies_carry_metadata",
    "duplicate_copies_max_hashed_gb",
    "duplicate_copies_album_scope",
)
_V0761_MACHINE_LOCAL = ("duplicate_copies_location_priority",)
# 0.7.72 part C: the GitHub token's reference; every earlier export lacks it.
_V0772C_MACHINE_LOCAL = ("github_credential_ref",)
# 0.7.78 part B: the MusicBrainz mirror; every earlier export lacks it.
_V0778B_MACHINE_LOCAL = ("musicbrainz_mirror_url", "musicbrainz_mirror_requests_per_second")
# 0.7.80: the read-only desktop's take-over times (machine-local, the schema stays v44).
_V0780_MACHINE_LOCAL = ("desktop_takeover_idle_seconds", "desktop_takeover_wait_minutes")
# 0.7.93 (F1): the recovery usage checks time this computer's recovery volume.
_V0793_MACHINE_LOCAL = (
    "recovery_usage_check",
    "recovery_usage_refresh_minutes",
    "recovery_usage_headroom_percent",
)
# 0.7.95: the SQLite library this computer runs on (machine-local, no schema change for it).
_V0795_MACHINE_LOCAL = ("sqlite_library",)
# 0.7.96 part B: local speech recognition (machine-local).
_V0796B_MACHINE_LOCAL = ("content_speech_recognition", "content_speech_model")
# 0.7.97 part B: the speech add-on's device, compute type, threads and download (machine-local).
_V0797B_MACHINE_LOCAL = (
    "content_speech_device",
    "content_speech_compute_type",
    "content_speech_cpu_threads",
    "content_speech_model_download",
)
# 0.7.98 part B: Plex's database folder (machine-local).
_V0798B_MACHINE_LOCAL = ("plex_database_folder",)
_V0760_PORTABLE = ("filename_max_characters", "filename_max_utf8_bytes", "path_length_limit")
_V0759_PORTABLE = (
    "artist_unify_plex_sync_all_fields",
    "plex_scan_progress_wait_seconds",
    "plex_scan_wait_max_seconds",
)
_V0758_PORTABLE = ("plex_read_retry_attempts", "plex_read_retry_seconds")
_V0757_PORTABLE = ("comment_frames_restore_trailer",)
_V0756_PORTABLE = ("credits_restore_genres", "credits_restore_id3v1_comment")
_V0755_PORTABLE = (
    "rehearse_tag_writes",
    "isolate_failure_class",
    "approve_values_without_research",
)
_V0753_PORTABLE = (
    "journal_tag_before_state",
    "automation_token_file_enabled",
    "automation_playback_token_enabled",
    "automation_client_retry_seconds",
    *_V0755_PORTABLE,
    *_V0756_PORTABLE,
    *_V0757_PORTABLE,
    *_V0758_PORTABLE,
    *_V0759_PORTABLE,
    *_V0760_PORTABLE,
    *_V0761_PORTABLE,
    *_V0762_PORTABLE,
    *_V0763_PORTABLE,
    *_V0765_PORTABLE,
    *_V0766_PORTABLE,
    *_V0768_PORTABLE,
    *_V0769_PORTABLE,
    *_V0769B_PORTABLE,
    *_V0770A_PORTABLE,
    *_V0770B_PORTABLE,
    *_V0771A_PORTABLE,
    *_V0772A_PORTABLE,
    *_V0772B_PORTABLE,
    *_V0773_PORTABLE,
    *_V0777_PORTABLE,
    *_V0778A_PORTABLE,
    *_V0779A_PORTABLE,
    *_V0779B_PORTABLE,
    *_V0782A_PORTABLE,
    *_V0782B_PORTABLE,
    *_V0783_PORTABLE,
    *_V0784_PORTABLE,
    *_V0785_PORTABLE,
    *_V0786_PORTABLE,
    *_V0787_PORTABLE,
    *_V0788A_PORTABLE,
    *_V0788B_PORTABLE,
    *_V0789_PORTABLE,
    *_V0790A_PORTABLE,
    *_V0790B_PORTABLE,
    *_V0791_PORTABLE,
    *_V0792_PORTABLE,
    *_V0793_PORTABLE,
    *_V0794A_PORTABLE,
    *_V0794B_PORTABLE,
    *_V0795_PORTABLE,
    *_V0796_PORTABLE,
    *_V0797_PORTABLE,
    *_V0798_PORTABLE,
    *_V0799_PORTABLE,
    *_V0800_PORTABLE,
    *_V0801_PORTABLE,
    *_V0804_PORTABLE,
    *_V08XR_PORTABLE,
    *_V08XI_PORTABLE,
    *_V08XS_PORTABLE,
    *_V08XAV_PORTABLE,
    *_V08XAF_PORTABLE,
    *_V08XP_PORTABLE,
    *_V08XK_PORTABLE,
    *_V08XL_PORTABLE,
    *_V08XP2_PORTABLE,
    *_V08XT_PORTABLE,
    *_V08XF_PORTABLE,
    *_V08XRC_PORTABLE,
    *_V08XC_PORTABLE,
    *_V08XD_PORTABLE,
    *_V08XY_PORTABLE,
    *_V08XH_PORTABLE,
    *_V08XZ_PORTABLE,
    *_V08XAC_PORTABLE,
    *_V0836LM_PORTABLE,
    *_V0836DQ_PORTABLE,
    *_V0837_PORTABLE,
)
_V0753_MACHINE_LOCAL = (
    "automation_token_file",
    "automation_playback_token_file",
    *_V0761_MACHINE_LOCAL,
    *_V0772C_MACHINE_LOCAL,
    *_V0778B_MACHINE_LOCAL,
    *_V0780_MACHINE_LOCAL,
    *_V0793_MACHINE_LOCAL,
    *_V0795_MACHINE_LOCAL,
    *_V0796B_MACHINE_LOCAL,
    *_V0797B_MACHINE_LOCAL,
    *_V0798B_MACHINE_LOCAL,
    *_V08XI_MACHINE_LOCAL,
    *_V08XK_MACHINE_LOCAL,
    *_V08XO_MACHINE_LOCAL,
    *_V08XP2_MACHINE_LOCAL,
    *_V0833B_MACHINE_LOCAL,
    *_V0835D_MACHINE_LOCAL,
    *_V0837_MACHINE_LOCAL,
    *_V0838CXA_MACHINE_LOCAL,
    *settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS,
)


def _as_exported_before_v83(document: dict[str, object], version: int) -> None:
    settings = document["settings"]
    assert isinstance(settings, dict)
    for field in (
        settings_profile.V0838_PROFILE_FIELDS
        | settings_profile.V0839_PROFILE_FIELDS
        | settings_profile.V0840_PROFILE_FIELDS
        | settings_profile.V0841CXQ_PROFILE_FIELDS
        | settings_profile.V0842CXY_PROFILE_FIELDS
        | settings_profile.V0843_PROFILE_FIELDS
        | settings_profile.V0844_PROFILE_FIELDS
        | settings_profile.V0845LV_PROFILE_FIELDS
        | settings_profile.V0846TP_PROFILE_FIELDS
        | settings_profile.V0846DW_PROFILE_FIELDS
        | settings_profile.V0847GT_PROFILE_FIELDS
        | settings_profile.V0849TK_PROFILE_FIELDS
        | settings_profile.V0850PN_PROFILE_FIELDS
        | settings_profile.V0851SS_PROFILE_FIELDS
        | settings_profile.V0852_HOME_PROFILE_FIELDS
        | settings_profile.V0852_TOOLS_PROFILE_FIELDS
        | settings_profile.V0853_PROFILE_FIELDS
        | settings_profile.V0854_PROFILE_FIELDS
        | settings_profile.V0856_PROFILE_FIELDS
        | settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        settings.pop(field, None)
    if version >= 52:
        settings["duplicate_copies_analysis_workers"] = 3
    preserved = document["preserved_on_import"]
    assert isinstance(preserved, list)
    document["preserved_on_import"] = [
        field
        for field in preserved
        if field
        not in (
            settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS
            | settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
            | settings_profile.V0839_MACHINE_LOCAL_FIELDS
            | settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
            | settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
            | settings_profile.MOOD_MACHINE_LOCAL_FIELDS
            | settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
            | settings_profile.V0854_MACHINE_LOCAL_FIELDS
        )
    ]


def _as_exported_before_v0753(document: dict[str, object]) -> None:
    """A current export as 0.7.53 and earlier wrote it: without the 0.7.54 settings."""

    settings = document["settings"]
    assert isinstance(settings, dict)
    for field in _V0753_PORTABLE:
        settings.pop(field, None)
    preserved = document["preserved_on_import"]
    assert isinstance(preserved, list)
    document["preserved_on_import"] = [
        field for field in preserved if field not in _V0753_MACHINE_LOCAL
    ]


def test_profile_export_excludes_credentials_and_machine_paths(tmp_path) -> None:  # type: ignore[no-untyped-def]
    settings = UserSettings(
        default_library_location=r"\\server\music",
        fingerprint_executable=r"C:\Tools\fpcalc.exe",
        acoustid_credential_ref="keyring:beatneat/acoustid",
        fanarttv_credential_ref="keyring:beatneat/fanarttv",
        brave_search_credential_ref="keyring:beatneat/brave",
        discogs_search_enabled=True,
        discogs_credential_ref="keyring:beatneat/discogs",
        backup_directory=r"D:\Backups",
        theme="light",
        font_size="large",
        online_lookup_enabled=True,
    )
    target = tmp_path / "portable-settings.json"

    receipt = SettingsProfileService().export(settings, target)
    document = json.loads(target.read_text(encoding="utf-8"))

    assert receipt.setting_count == len(document["settings"])
    assert document["schema"] == PROFILE_SCHEMA
    encoded = target.read_text(encoding="utf-8")
    assert "keyring:" not in encoded
    assert "default_library_location" not in document["settings"]
    # The backup folder's path (JSON escapes its backslash); 0.8.59's generic Library container
    # folders name a "Backups" folder by name only.
    assert "backup_directory" not in document["settings"]
    assert "D:\\\\Backups" not in encoded
    assert "fingerprint_executable" not in document["settings"]
    assert "fanarttv_credential_ref" not in document["settings"]
    assert "brave_search_credential_ref" not in document["settings"]
    assert "discogs_credential_ref" not in document["settings"]
    assert document["settings"]["discogs_search_enabled"] is True
    assert document["settings"]["font_size"] == "large"
    assert document["settings"]["backup_strategy"] == "full_file"


def test_v10_profile_preserves_new_backup_strategy(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v10"
    _as_exported_before_v83(document, 10)
    settings = document["settings"]
    assert isinstance(settings, dict)
    settings.pop("backup_strategy")
    settings.pop("plex_empty_field_policy")
    settings.pop("full_auto_moderate_evidence")
    settings.pop("album_change_track_numbers")
    settings.pop("discogs_search_enabled")
    settings.pop("truncated_frame_handling")
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target, UserSettings(backup_strategy="database_history")
    )

    assert preview.settings.backup_strategy == "database_history"


def test_v11_profile_preserves_new_plex_empty_field_policy(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v11"
    _as_exported_before_v83(document, 11)
    settings = document["settings"]
    assert isinstance(settings, dict)
    settings.pop("plex_empty_field_policy")
    settings.pop("full_auto_moderate_evidence")
    settings.pop("album_change_track_numbers")
    settings.pop("discogs_search_enabled")
    settings.pop("truncated_frame_handling")
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target, UserSettings(plex_empty_field_policy="review_plex")
    )

    assert preview.settings.plex_empty_field_policy == "review_plex"


def test_v12_profile_preserves_new_moderate_evidence_policy(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["settings"]["full_auto_moderate_evidence"] == "apply_confident_fields"
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v12"
    _as_exported_before_v83(document, 12)
    settings = document["settings"]
    assert isinstance(settings, dict)
    settings.pop("full_auto_moderate_evidence")
    settings.pop("album_change_track_numbers")
    settings.pop("discogs_search_enabled")
    settings.pop("truncated_frame_handling")
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target, UserSettings(full_auto_moderate_evidence="hold_track")
    )

    assert preview.settings.full_auto_moderate_evidence == "hold_track"


def test_profile_import_previews_changes_and_preserves_local_values(tmp_path) -> None:  # type: ignore[no-untyped-def]
    current = UserSettings(
        default_library_location=r"\\server\music",
        fingerprint_executable="custom-fpcalc",
        acoustid_credential_ref="keyring:beatneat/acoustid",
        backup_directory=r"D:\Backups",
    )
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light", scan_batch_size=750), target)

    preview = SettingsProfileService().preview_import(target, current)

    assert preview.settings.theme == "light"
    assert preview.settings.scan_batch_size == 750
    assert preview.settings.default_library_location == current.default_library_location
    assert preview.settings.fingerprint_executable == current.fingerprint_executable
    assert preview.settings.acoustid_credential_ref == current.acoustid_credential_ref
    assert preview.settings.backup_directory == current.backup_directory
    assert {change.field for change in preview.changes} >= {"theme", "scan_batch_size"}


def test_v7_profile_preserves_new_full_auto_safety_preferences(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _downgrade_before_v10(document)
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v7"
    _as_exported_before_v83(document, 7)
    document["settings"].pop("plex_sync_mode")
    document["settings"].pop("plex_refresh_metadata")
    document["settings"].pop("full_auto_processing_enabled")
    document["settings"].pop("confirm_full_auto_processing")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target,
        UserSettings(
            full_auto_processing_enabled=True,
            confirm_full_auto_processing=False,
        ),
    )

    assert preview.settings.full_auto_processing_enabled
    assert not preview.settings.confirm_full_auto_processing


def test_v2_profile_preserves_new_immediate_apply_preference(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _downgrade_before_v10(document)
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v2"
    _as_exported_before_v83(document, 2)
    document["settings"].pop("plex_sync_mode")
    document["settings"].pop("plex_refresh_metadata")
    document["settings"].pop("full_auto_processing_enabled")
    document["settings"].pop("confirm_full_auto_processing")
    document["settings"].pop("apply_changes_immediately")
    document["settings"].pop("recovery_limit_mode")
    document["settings"].pop("recovery_max_file_count")
    document["settings"].pop("recovery_max_bytes")
    document["settings"].pop("featured_artist_policy")
    document["settings"].pop("recovery_min_free_percent")
    document["settings"].pop("featured_artist_join_style")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target,
        UserSettings(apply_changes_immediately=True),
    )

    assert preview.settings.theme == "light"
    assert preview.settings.apply_changes_immediately


def test_v3_profile_preserves_new_recovery_capacity_preferences(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _downgrade_before_v10(document)
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v3"
    _as_exported_before_v83(document, 3)
    document["settings"].pop("plex_sync_mode")
    document["settings"].pop("plex_refresh_metadata")
    document["settings"].pop("full_auto_processing_enabled")
    document["settings"].pop("confirm_full_auto_processing")
    document["settings"].pop("recovery_limit_mode")
    document["settings"].pop("recovery_max_file_count")
    document["settings"].pop("recovery_max_bytes")
    document["settings"].pop("featured_artist_policy")
    document["settings"].pop("recovery_min_free_percent")
    document["settings"].pop("featured_artist_join_style")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target,
        UserSettings(
            recovery_limit_mode="file_count",
            recovery_max_file_count=321,
            recovery_max_bytes=456,
        ),
    )

    assert preview.settings.theme == "light"
    assert preview.settings.recovery_limit_mode == "file_count"
    assert preview.settings.recovery_max_file_count == 321
    assert preview.settings.recovery_max_bytes == 456


def test_v4_profile_preserves_new_featured_artist_policy(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _downgrade_before_v10(document)
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v4"
    _as_exported_before_v83(document, 4)
    document["settings"].pop("plex_sync_mode")
    document["settings"].pop("plex_refresh_metadata")
    document["settings"].pop("full_auto_processing_enabled")
    document["settings"].pop("confirm_full_auto_processing")
    document["settings"].pop("featured_artist_policy")
    document["settings"].pop("recovery_min_free_percent")
    document["settings"].pop("featured_artist_join_style")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target,
        UserSettings(featured_artist_policy="include_featured"),
    )

    assert preview.settings.theme == "light"
    assert preview.settings.featured_artist_policy == "include_featured"


def test_v5_profile_preserves_new_low_disk_warning_threshold(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _downgrade_before_v10(document)
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v5"
    _as_exported_before_v83(document, 5)
    document["settings"].pop("plex_sync_mode")
    document["settings"].pop("plex_refresh_metadata")
    document["settings"].pop("full_auto_processing_enabled")
    document["settings"].pop("confirm_full_auto_processing")
    document["settings"].pop("recovery_min_free_percent")
    document["settings"].pop("featured_artist_join_style")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target,
        UserSettings(recovery_min_free_percent=9),
    )

    assert preview.settings.theme == "light"
    assert preview.settings.recovery_min_free_percent == 9


def test_v6_profile_preserves_new_featured_artist_format(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _downgrade_before_v10(document)
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v6"
    _as_exported_before_v83(document, 6)
    document["settings"].pop("plex_sync_mode")
    document["settings"].pop("plex_refresh_metadata")
    document["settings"].pop("full_auto_processing_enabled")
    document["settings"].pop("confirm_full_auto_processing")
    document["settings"].pop("featured_artist_join_style")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target,
        UserSettings(featured_artist_join_style="featuring"),
    )

    assert preview.settings.theme == "light"
    assert preview.settings.featured_artist_join_style == "featuring"


def test_published_profile_keeps_the_local_installer_download_retention() -> None:
    service = SettingsProfileService()
    document = service.portable_document(UserSettings())
    assert document["schema"] == PROFILE_SCHEMA
    assert "installer_download_retention_days" not in document["settings"]
    assert "installer_download_retention_days" not in document["preserved_on_import"]
    local = UserSettings(installer_download_retention_days=42)
    result = service.preview_document(document, local)
    assert result.settings.installer_download_retention_days == 42
    assert "installer_download_retention_days" in result.preserved_local_fields


def test_profile_import_rejects_unknown_or_sensitive_fields(tmp_path) -> None:  # type: ignore[no-untyped-def]
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["settings"]["acoustid_credential_ref"] = "keyring:stolen/reference"
    target.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_profile_import_rejects_duplicate_json_keys(tmp_path) -> None:  # type: ignore[no-untyped-def]
    target = tmp_path / "portable-settings.json"
    target.write_text('{"schema":"a","schema":"b"}', encoding="utf-8")

    with pytest.raises(SettingsProfileError, match="not valid"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_profile_import_rejects_malformed_application_version(tmp_path) -> None:  # type: ignore[no-untyped-def]
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["application_version"] = {"unexpected": "object"}
    target.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(SettingsProfileError, match="application version"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_profile_export_validates_destination_and_replace_policy(tmp_path: Path) -> None:
    service = SettingsProfileService()
    with pytest.raises(SettingsProfileError, match=r"\.json"):
        service.export(UserSettings(), tmp_path / "profile.txt")
    with pytest.raises(SettingsProfileError, match="directory"):
        service.export(UserSettings(), tmp_path / "missing" / "profile.json")

    target = tmp_path / "profile.json"
    target.write_text("occupied", encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="already exists"):
        service.export(UserSettings(), target)

    receipt = service.export(UserSettings(theme="light"), target, replace_existing=True)
    assert receipt.target == target.absolute()
    assert json.loads(target.read_text(encoding="utf-8"))["settings"]["theme"] == "light"


@pytest.mark.parametrize("failure", [FileExistsError("race"), OSError("link unsupported")])
def test_profile_export_fails_closed_when_atomic_promotion_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: OSError,
) -> None:
    target = tmp_path / "profile.json"

    def fail_link(_source: Path, _target: Path) -> None:
        raise failure

    monkeypatch.setattr(os, "link", fail_link)
    message = "occupied concurrently" if isinstance(failure, FileExistsError) else "promote"
    with pytest.raises(SettingsProfileError, match=message):
        SettingsProfileService().export(UserSettings(), target)
    assert not target.exists()
    assert not tuple(tmp_path.glob(".*.tmp"))


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"", "invalid size"),
        (b"{" + b"x" * _MAXIMUM_PROFILE_BYTES, "invalid size"),
        (b"\xff", "UTF-8 JSON"),
        (b"[]", "document shape"),
        (b'{"schema":"wrong"}', "document shape"),
    ],
    ids=("empty", "oversized", "invalid-utf8", "wrong-root", "wrong-shape"),
)
def test_profile_import_rejects_bounded_or_malformed_documents(
    tmp_path: Path, payload: bytes, message: str
) -> None:
    target = tmp_path / "profile.json"
    target.write_bytes(payload)
    with pytest.raises(SettingsProfileError, match=message):
        SettingsProfileService().preview_import(target, UserSettings())


def test_profile_import_validates_schema_policy_and_setting_values(tmp_path: Path) -> None:
    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    service.export(UserSettings(), target)
    original = json.loads(target.read_text(encoding="utf-8"))

    cases = (
        ({**original, "schema": "future-schema"}, "schema is unsupported"),
        (
            {**original, "schema": "mp3-cleaner-settings-profile-v999"},
            "newer BeatNeat.*Nothing was changed.*update BeatNeat",
        ),
        ({**original, "application_version": "x" * 33}, "application version"),
        ({**original, "settings": []}, "field set"),
        (
            {**original, "settings": {**original["settings"], "unknown": True}},
            "field set",
        ),
        ({**original, "preserved_on_import": []}, "preservation policy"),
        (
            {**original, "settings": {**original["settings"], "theme": "ultraviolet"}},
            "invalid values",
        ),
    )
    for document, message in cases:
        target.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(SettingsProfileError, match=message):
            service.preview_import(target, UserSettings())


def test_profile_import_requires_json_regular_file(tmp_path: Path) -> None:
    service = SettingsProfileService()
    with pytest.raises(SettingsProfileError, match=r"\.json"):
        service.preview_import(tmp_path / "profile.txt", UserSettings())
    with pytest.raises(SettingsProfileError, match="unavailable"):
        service.preview_import(tmp_path / "missing.json", UserSettings())


def test_v13_profile_preserves_new_album_change_track_numbers(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["settings"]["album_change_track_numbers"] == "release_or_clear"
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v13"
    _as_exported_before_v83(document, 13)
    settings = document["settings"]
    assert isinstance(settings, dict)
    settings.pop("album_change_track_numbers")
    settings.pop("discogs_search_enabled")
    settings.pop("truncated_frame_handling")
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target, UserSettings(album_change_track_numbers="keep")
    )

    assert preview.settings.album_change_track_numbers == "keep"


def test_v14_profile_preserves_the_truncated_frame_handling(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v14"
    _as_exported_before_v83(document, 14)
    settings = document["settings"]
    assert isinstance(settings, dict)
    settings.pop("truncated_frame_handling")
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")

    preview = SettingsProfileService().preview_import(
        target, UserSettings(truncated_frame_handling="skip")
    )

    assert preview.settings.truncated_frame_handling == "skip"


def test_v15_profile_keeps_the_lossless_conversion_settings_and_ffmpeg_path(
    tmp_path: Path,
) -> None:
    """A v15 profile (0.7.40) has no conversion settings and no ffmpeg path to preserve."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v15"
    _as_exported_before_v83(document, 15)
    settings = document["settings"]
    assert isinstance(settings, dict)
    settings.pop("lossless_conversion_enabled")
    settings.pop("lossless_conversion_replace_originals")
    settings.pop("flac_compression_level")
    settings.pop("plex_playlist_carry")
    settings.pop("artist_name_canonical_source")
    document["preserved_on_import"] = [
        field for field in document["preserved_on_import"] if field != "ffmpeg_executable"
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(
        lossless_conversion_enabled=False,
        lossless_conversion_replace_originals=False,
        flac_compression_level=3,
        ffmpeg_executable=r"D:\Tools\ffmpeg.exe",
    )

    preview = SettingsProfileService().preview_import(target, current)

    assert preview.settings.theme == "light"
    assert preview.settings.lossless_conversion_enabled is False
    assert preview.settings.lossless_conversion_replace_originals is False
    assert preview.settings.flac_compression_level == 3
    assert preview.settings.ffmpeg_executable == r"D:\Tools\ffmpeg.exe"


def test_v16_profile_carries_conversion_settings_but_never_the_ffmpeg_path(
    tmp_path: Path,
) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            lossless_conversion_replace_originals=False,
            flac_compression_level=5,
            ffmpeg_executable=r"C:\Private\ffmpeg.exe",
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    # Written as the v16 profile 0.7.42-0.7.44 exported.
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v16"
    _as_exported_before_v83(document, 16)
    document["settings"].pop("plex_playlist_carry")
    document["settings"].pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")
    assert "ffmpeg_executable" not in document["settings"]
    assert "ffmpeg_executable" in document["preserved_on_import"]
    assert "Private" not in target.read_text(encoding="utf-8")
    # A v16 profile must name its own preservation list exactly.
    stale = dict(document)
    stale["preserved_on_import"] = [
        field for field in document["preserved_on_import"] if field != "ffmpeg_executable"
    ]
    stale_target = tmp_path / "stale.json"
    stale_target.write_text(json.dumps(stale), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="preservation"):
        SettingsProfileService().preview_import(stale_target, UserSettings())

    preview = SettingsProfileService().preview_import(
        target, UserSettings(ffmpeg_executable=r"D:\Tools\ffmpeg\bin\ffmpeg.exe")
    )

    assert preview.settings.lossless_conversion_replace_originals is False
    assert preview.settings.flac_compression_level == 5
    assert preview.settings.lossless_conversion_enabled is True
    assert preview.settings.ffmpeg_executable == r"D:\Tools\ffmpeg\bin\ffmpeg.exe"


def test_v18_profile_carries_the_artist_name_canonical_source_and_older_ones_keep_it(
    tmp_path: Path,
) -> None:
    """0.7.46: ``artist_name_canonical_source`` is portable (v18); v17 (0.7.45) and v16
    profiles predate it and keep the current value."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(artist_name_canonical_source="musicbrainz", plex_playlist_carry=False),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["artist_name_canonical_source"] == "musicbrainz"

    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.artist_name_canonical_source == "musicbrainz"

    # Written as the v17 profile 0.7.45 exported: the playlist switch, no spelling source.
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v17"
    _as_exported_before_v83(document, 17)
    document["settings"].pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")
    preview = SettingsProfileService().preview_import(
        target, UserSettings(artist_name_canonical_source="musicbrainz")
    )
    assert preview.settings.artist_name_canonical_source == "musicbrainz"
    assert preview.settings.plex_playlist_carry is False
    assert UserSettings().artist_name_canonical_source == "plex"

    # A v17 profile naming the 0.7.46 field is refused, as is a v16 one.
    document["settings"]["artist_name_canonical_source"] = "plex"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())

    _as_exported_before_v0753(document)

    document["schema"] = "mp3-cleaner-settings-profile-v16"
    _as_exported_before_v83(document, 16)
    document["settings"].pop("artist_name_canonical_source")
    document["settings"].pop("plex_playlist_carry")
    target.write_text(json.dumps(document), encoding="utf-8")
    older = SettingsProfileService().preview_import(
        target, UserSettings(artist_name_canonical_source="musicbrainz")
    )
    assert older.settings.artist_name_canonical_source == "musicbrainz"


def test_v17_profile_carries_the_plex_playlist_carry_setting(tmp_path: Path) -> None:
    """0.7.45: the playlist carry switch is portable; a v16 profile keeps the current value."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(plex_playlist_carry=False), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_playlist_carry"] is False

    preview = SettingsProfileService().preview_import(target, UserSettings())
    assert preview.settings.plex_playlist_carry is False

    # Written as the v17 profile 0.7.45 exported.
    _as_exported_before_v0753(document)
    document["schema"] = "mp3-cleaner-settings-profile-v17"
    _as_exported_before_v83(document, 17)
    document["settings"].pop("artist_name_canonical_source")
    target.write_text(json.dumps(document), encoding="utf-8")
    v17 = SettingsProfileService().preview_import(target, UserSettings())
    assert v17.settings.plex_playlist_carry is False

    _as_exported_before_v0753(document)

    document["schema"] = "mp3-cleaner-settings-profile-v16"
    _as_exported_before_v83(document, 16)
    document["settings"].pop("plex_playlist_carry")
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(target, UserSettings(plex_playlist_carry=False))
    assert kept.settings.plex_playlist_carry is False
    assert UserSettings().plex_playlist_carry is True


def test_v19_profile_predates_the_v0755_settings_and_keeps_their_current_values(
    tmp_path: Path,
) -> None:
    """0.7.55: the tag-write rehearsal, the failure-class isolation and approving reviewer
    values without research are portable (v20); a v19 profile (0.7.54) keeps the current
    values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            rehearse_tag_writes=False,
            isolate_failure_class=False,
            approve_values_without_research=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    for field in _V0755_PORTABLE:
        assert document["settings"][field] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.rehearse_tag_writes is False
    assert imported.settings.isolate_failure_class is False
    assert imported.settings.approve_values_without_research is False

    document["schema"] = "mp3-cleaner-settings-profile-v19"
    _as_exported_before_v83(document, 19)
    for field in (
        *_V0755_PORTABLE,
        *_V0756_PORTABLE,
        *_V0757_PORTABLE,
        *_V0758_PORTABLE,
        *_V0759_PORTABLE,
        *_V0760_PORTABLE,
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(target, UserSettings(rehearse_tag_writes=False))
    assert kept.settings.rehearse_tag_writes is False
    assert kept.settings.isolate_failure_class is True
    assert kept.settings.approve_values_without_research is True
    assert UserSettings().rehearse_tag_writes is True

    document["settings"]["rehearse_tag_writes"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v20_profile_predates_the_v0756_settings_and_keeps_their_current_values(
    tmp_path: Path,
) -> None:
    """0.7.56: restoring joined genres and ID3v1 comments in a credits repair is portable
    (v21); a v20 profile (0.7.55) keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(credits_restore_genres=False, credits_restore_id3v1_comment=False), target
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    for field in _V0756_PORTABLE:
        assert document["settings"][field] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.credits_restore_genres is False
    assert imported.settings.credits_restore_id3v1_comment is False

    document["schema"] = "mp3-cleaner-settings-profile-v20"
    _as_exported_before_v83(document, 20)
    for field in (
        *_V0756_PORTABLE,
        *_V0757_PORTABLE,
        *_V0758_PORTABLE,
        *_V0759_PORTABLE,
        *_V0760_PORTABLE,
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(credits_restore_genres=False)
    )
    assert kept.settings.credits_restore_genres is False
    assert kept.settings.credits_restore_id3v1_comment is True
    assert UserSettings().credits_restore_genres is True

    document["settings"]["credits_restore_genres"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v21_profile_predates_the_v0757_setting_and_keeps_its_current_value(
    tmp_path: Path,
) -> None:
    """0.7.57: restoring the trailer comment when a copied comment frame is removed is
    portable (v22); a v21 profile (0.7.56) keeps the current value and may not name it."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(comment_frames_restore_trailer=False), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["comment_frames_restore_trailer"] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.comment_frames_restore_trailer is False

    document["schema"] = "mp3-cleaner-settings-profile-v21"
    _as_exported_before_v83(document, 21)
    for field in (
        *_V0757_PORTABLE,
        *_V0758_PORTABLE,
        *_V0759_PORTABLE,
        *_V0760_PORTABLE,
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(comment_frames_restore_trailer=False)
    )
    assert kept.settings.comment_frames_restore_trailer is False
    assert UserSettings().comment_frames_restore_trailer is True

    document["settings"]["comment_frames_restore_trailer"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v22_profile_predates_the_v0758_plex_read_retry_and_keeps_its_current_values(
    tmp_path: Path,
) -> None:
    """0.7.58: the Plex read retry (attempts, window) is portable (v23); a v22 profile (0.7.57)
    keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(plex_read_retry_attempts=2, plex_read_retry_seconds=30), target
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_read_retry_attempts"] == 2
    assert document["settings"]["plex_read_retry_seconds"] == 30
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.plex_read_retry_attempts == 2
    assert imported.settings.plex_read_retry_seconds == 30

    document["schema"] = "mp3-cleaner-settings-profile-v22"
    _as_exported_before_v83(document, 22)
    for field in (
        *_V0758_PORTABLE,
        *_V0759_PORTABLE,
        *_V0760_PORTABLE,
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(plex_read_retry_attempts=1, plex_read_retry_seconds=0)
    )
    assert (kept.settings.plex_read_retry_attempts, kept.settings.plex_read_retry_seconds) == (
        1,
        0,
    )
    defaults = UserSettings()
    assert (defaults.plex_read_retry_attempts, defaults.plex_read_retry_seconds) == (4, 120)

    document["settings"]["plex_read_retry_attempts"] = 4
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v23_profile_predates_the_v0759_settings_and_keeps_their_current_values(
    tmp_path: Path,
) -> None:
    """0.7.59: artist_unify_plex_sync_all_fields and the extended scan wait are portable (v24);
    a v23 profile (0.7.58) keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            artist_unify_plex_sync_all_fields=False,
            plex_scan_progress_wait_seconds=0,
            plex_scan_wait_max_seconds=600,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["artist_unify_plex_sync_all_fields"] is False
    assert document["settings"]["plex_scan_progress_wait_seconds"] == 0
    assert document["settings"]["plex_scan_wait_max_seconds"] == 600
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.artist_unify_plex_sync_all_fields is False
    assert imported.settings.plex_scan_progress_wait_seconds == 0
    assert imported.settings.plex_scan_wait_max_seconds == 600

    document["schema"] = "mp3-cleaner-settings-profile-v23"
    _as_exported_before_v83(document, 23)
    for field in (
        *_V0759_PORTABLE,
        *_V0760_PORTABLE,
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target,
        UserSettings(artist_unify_plex_sync_all_fields=False, plex_scan_progress_wait_seconds=30),
    )
    assert kept.settings.artist_unify_plex_sync_all_fields is False
    assert kept.settings.plex_scan_progress_wait_seconds == 30
    defaults = UserSettings()
    assert defaults.artist_unify_plex_sync_all_fields is True
    assert (defaults.plex_scan_progress_wait_seconds, defaults.plex_scan_wait_max_seconds) == (
        120,
        1800,
    )

    document["settings"]["artist_unify_plex_sync_all_fields"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v24_profile_predates_the_v0760_settings_and_keeps_their_current_values(
    tmp_path: Path,
) -> None:
    """0.7.60: the renderer's file-name limits and the path-length policy are portable (v25);
    a v24 profile (0.7.59) keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            filename_max_characters=120,
            filename_max_utf8_bytes=200,
            path_length_limit="windows_max_path",
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["filename_max_characters"] == 120
    assert document["settings"]["filename_max_utf8_bytes"] == 200
    assert document["settings"]["path_length_limit"] == "windows_max_path"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.filename_max_characters == 120
    assert imported.settings.path_length_limit == "windows_max_path"

    document["schema"] = "mp3-cleaner-settings-profile-v24"
    _as_exported_before_v83(document, 24)
    for field in (
        *_V0760_PORTABLE,
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(filename_max_characters=90, path_length_limit="long_paths")
    )
    assert kept.settings.filename_max_characters == 90
    assert kept.settings.path_length_limit == "long_paths"
    defaults = UserSettings()
    assert (
        defaults.filename_max_characters,
        defaults.filename_max_utf8_bytes,
        defaults.path_length_limit,
    ) == (180, 255, "auto")

    document["settings"]["path_length_limit"] = "auto"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v25_profile_predates_the_v0761_settings_and_the_location_priority_stays_local(
    tmp_path: Path,
) -> None:
    """0.7.61: the duplicate-copies settings are portable (v26), except the location priority,
    which names this library's folders and is preserved on import like every machine path; a
    v25 profile (0.7.60) keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            duplicate_copies_location_priority=[r"D:\Music\Best", "*"],
            duplicate_copies_quality_order="lossless_integrity_bitrate",
            duplicate_copies_duration_tolerance_seconds=1.0,
            duplicate_copies_required_proof="identical_audio",
            duplicate_copies_carry_metadata=False,
            duplicate_copies_max_hashed_gb=20,
            duplicate_copies_album_scope="any_album",
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert "duplicate_copies_location_priority" not in document["settings"]
    assert "duplicate_copies_location_priority" in document["preserved_on_import"]
    assert "Best" not in target.read_text(encoding="utf-8")
    assert document["settings"]["duplicate_copies_required_proof"] == "identical_audio"
    local = UserSettings(duplicate_copies_location_priority=[r"M:\Music", "*"])
    imported = SettingsProfileService().preview_import(target, local)
    assert imported.settings.duplicate_copies_location_priority == [r"M:\Music", "*"]
    assert imported.settings.duplicate_copies_album_scope == "any_album"
    assert imported.settings.duplicate_copies_carry_metadata is False

    document["schema"] = "mp3-cleaner-settings-profile-v25"
    _as_exported_before_v83(document, 25)
    for field in (
        *_V0761_PORTABLE,
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field
        not in (
            *_V0761_MACHINE_LOCAL,
            *_V0772C_MACHINE_LOCAL,
            *_V0778B_MACHINE_LOCAL,
            *_V0780_MACHINE_LOCAL,
            *_V0793_MACHINE_LOCAL,
            *_V0795_MACHINE_LOCAL,
            *_V0796B_MACHINE_LOCAL,
            *_V0797B_MACHINE_LOCAL,
            *_V0798B_MACHINE_LOCAL,
            *_V08XI_MACHINE_LOCAL,
            *_V08XK_MACHINE_LOCAL,
            *_V08XO_MACHINE_LOCAL,
            *_V08XP2_MACHINE_LOCAL,
            *_V0833B_MACHINE_LOCAL,
            *_V0835D_MACHINE_LOCAL,
            *_V0837_MACHINE_LOCAL,
            *_V0838CXA_MACHINE_LOCAL,
        )
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(duplicate_copies_required_proof="fingerprint")
    )
    assert kept.settings.duplicate_copies_required_proof == "fingerprint"
    defaults = UserSettings()
    assert (
        defaults.duplicate_copies_location_priority,
        defaults.duplicate_copies_quality_order,
        defaults.duplicate_copies_duration_tolerance_seconds,
        defaults.duplicate_copies_required_proof,
        defaults.duplicate_copies_carry_metadata,
        defaults.duplicate_copies_max_hashed_gb,
        defaults.duplicate_copies_album_scope,
    ) == (
        ["*"],
        "lossless_bitrate_integrity",
        2.0,
        "recording",
        True,
        1000,
        "same_album",
    )

    document["settings"]["duplicate_copies_album_scope"] = "same_album"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v26_profile_predates_the_v0762_plex_artist_repair_settings(tmp_path: Path) -> None:
    """0.7.62: the Plex artist repair settings are portable (v27); a v26 profile (0.7.61)
    keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            plex_artist_repair_lock_titles=False,
            plex_artist_repair_unmatch_contradicting=False,
            plex_artist_repair_refile_tracks=False,
            plex_artist_repair_joint_credits="refile",
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_artist_repair_joint_credits"] == "refile"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.plex_artist_repair_lock_titles is False
    assert imported.settings.plex_artist_repair_unmatch_contradicting is False
    assert imported.settings.plex_artist_repair_refile_tracks is False
    assert imported.settings.plex_artist_repair_joint_credits == "refile"

    document["schema"] = "mp3-cleaner-settings-profile-v26"
    _as_exported_before_v83(document, 26)
    for field in (
        *_V0762_PORTABLE,
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(plex_artist_repair_unmatch_contradicting=False)
    )
    assert kept.settings.plex_artist_repair_unmatch_contradicting is False
    defaults = UserSettings()
    assert (
        defaults.plex_artist_repair_lock_titles,
        defaults.plex_artist_repair_unmatch_contradicting,
        defaults.plex_artist_repair_refile_tracks,
        defaults.plex_artist_repair_joint_credits,
    ) == (True, True, True, "leave")

    document["settings"]["plex_artist_repair_lock_titles"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v27_profile_predates_the_v0763_settings(tmp_path: Path) -> None:
    """0.7.63: the Plex artist merge and duplicate-copies folder settings are portable (v28); a
    v27 profile (0.7.62) keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            plex_artist_merge_require_canonical_tags=False,
            duplicate_copies_prefer_fitting_folders=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_artist_merge_require_canonical_tags"] is False
    assert document["settings"]["duplicate_copies_prefer_fitting_folders"] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.plex_artist_merge_require_canonical_tags is False
    assert imported.settings.duplicate_copies_prefer_fitting_folders is False

    document["schema"] = "mp3-cleaner-settings-profile-v27"
    _as_exported_before_v83(document, 27)
    for field in (
        *_V0763_PORTABLE,
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(plex_artist_merge_require_canonical_tags=False)
    )
    assert kept.settings.plex_artist_merge_require_canonical_tags is False
    assert kept.settings.duplicate_copies_prefer_fitting_folders is True
    defaults = UserSettings()
    assert defaults.plex_artist_merge_require_canonical_tags is True
    assert defaults.duplicate_copies_prefer_fitting_folders is True

    document["settings"]["plex_artist_merge_require_canonical_tags"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v28_profile_predates_the_v0765_settings(tmp_path: Path) -> None:
    """0.7.65: the linked-Discogs artwork default and the Plex artist merge's agent-matched
    canonical spelling are portable (v29); a v28 profile (0.7.63-0.7.64) keeps the current values
    and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            artwork_include_linked_discogs=True,
            plex_artist_merge_agent_match_canonical=False,
            full_auto_reviewed_cover_on_held_tracks=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["artwork_include_linked_discogs"] is True
    assert document["settings"]["plex_artist_merge_agent_match_canonical"] is False
    assert document["settings"]["full_auto_reviewed_cover_on_held_tracks"] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.artwork_include_linked_discogs is True
    assert imported.settings.plex_artist_merge_agent_match_canonical is False

    document["schema"] = "mp3-cleaner-settings-profile-v28"
    _as_exported_before_v83(document, 28)
    for field in (
        *_V0765_PORTABLE,
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(artwork_include_linked_discogs=True)
    )
    assert kept.settings.artwork_include_linked_discogs is True
    assert kept.settings.plex_artist_merge_agent_match_canonical is True
    assert kept.settings.full_auto_reviewed_cover_on_held_tracks is True
    defaults = UserSettings()
    assert defaults.artwork_include_linked_discogs is False
    assert defaults.plex_artist_merge_agent_match_canonical is True
    assert defaults.full_auto_reviewed_cover_on_held_tracks is True

    document["settings"]["artwork_include_linked_discogs"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v29_profile_predates_the_v0766_settings(tmp_path: Path) -> None:
    """0.7.66: the duplicate-copies whole-album rule, its minimum track count and the sync-backup
    folder rank are portable (v30 and later); a v29 profile (0.7.65) keeps the current values and
    may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            duplicate_copies_keep_whole_albums=False,
            duplicate_copies_whole_album_min_tracks=6,
            duplicate_copies_rank_sync_backups_last=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["duplicate_copies_keep_whole_albums"] is False
    assert document["settings"]["duplicate_copies_whole_album_min_tracks"] == 6
    assert document["settings"]["duplicate_copies_rank_sync_backups_last"] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.duplicate_copies_keep_whole_albums is False
    assert imported.settings.duplicate_copies_whole_album_min_tracks == 6
    assert imported.settings.duplicate_copies_rank_sync_backups_last is False

    document["schema"] = "mp3-cleaner-settings-profile-v29"
    _as_exported_before_v83(document, 29)
    for field in (
        *_V0766_PORTABLE,
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(duplicate_copies_whole_album_min_tracks=8)
    )
    assert kept.settings.duplicate_copies_whole_album_min_tracks == 8
    assert kept.settings.duplicate_copies_keep_whole_albums is True
    assert kept.settings.duplicate_copies_rank_sync_backups_last is True
    defaults = UserSettings()
    assert defaults.duplicate_copies_keep_whole_albums is True
    assert defaults.duplicate_copies_whole_album_min_tracks == 4
    assert defaults.duplicate_copies_rank_sync_backups_last is True

    document["settings"]["duplicate_copies_keep_whole_albums"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("value", [1, 100])
def test_the_whole_album_minimum_is_validated(value: int) -> None:
    with pytest.raises(ValueError):
        UserSettings(duplicate_copies_whole_album_min_tracks=value)


def test_v30_profile_predates_the_v0768_settings(tmp_path: Path) -> None:
    """0.7.68: the Plex artist merge's spelling for two or more agent matches and the duplicate
    carry's compilation hold are portable (v31); a v30 profile (0.7.66-0.7.67) keeps the current
    values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            plex_artist_merge_multi_match_spelling="most_tracks",
            duplicate_copies_carry_skip_compilations=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_artist_merge_multi_match_spelling"] == "most_tracks"
    assert document["settings"]["duplicate_copies_carry_skip_compilations"] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.plex_artist_merge_multi_match_spelling == "most_tracks"
    assert imported.settings.duplicate_copies_carry_skip_compilations is False

    document["schema"] = "mp3-cleaner-settings-profile-v30"
    _as_exported_before_v83(document, 30)
    for field in (
        *_V0768_PORTABLE,
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(plex_artist_merge_multi_match_spelling="review")
    )
    assert kept.settings.plex_artist_merge_multi_match_spelling == "review"
    assert kept.settings.duplicate_copies_carry_skip_compilations is True
    defaults = UserSettings()
    assert defaults.plex_artist_merge_multi_match_spelling == "musicbrainz"
    assert defaults.duplicate_copies_carry_skip_compilations is True

    document["settings"]["duplicate_copies_carry_skip_compilations"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("value", ["most_spellings", "", "MusicBrainz"])
def test_the_multi_match_spelling_is_validated(value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(plex_artist_merge_multi_match_spelling=value)  # type: ignore[arg-type]


def test_v31_profile_predates_the_v0769_settings(tmp_path: Path) -> None:
    """0.7.69 (part A): the Plex scan-activity end and parent-folder scans, the per-provider
    rates and the MusicBrainz fixed-id retention are portable (since v32); a v31 profile (0.7.68)
    keeps the current values and may not name them (nor part B's v33 settings)."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            plex_scan_end_on_activity=False,
            plex_scan_parent_min_siblings=0,
            plex_scan_parent_max_subfolders=80,
            musicbrainz_requests_per_second=0.5,
            deezer_requests_per_second=1.0,
            itunes_requests_per_second=1.0,
            acoustid_requests_per_second=2.0,
            musicbrainz_fixed_id_cache_days=365,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["plex_scan_parent_max_subfolders"] == 80
    assert document["settings"]["musicbrainz_fixed_id_cache_days"] == 365
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.plex_scan_end_on_activity is False
    assert imported.settings.acoustid_requests_per_second == 2.0

    document["schema"] = "mp3-cleaner-settings-profile-v31"
    _as_exported_before_v83(document, 31)
    for field in (
        *_V0769_PORTABLE,
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(deezer_requests_per_second=0.5)
    )
    assert kept.settings.deezer_requests_per_second == 0.5
    assert kept.settings.musicbrainz_fixed_id_cache_days == 180
    assert kept.settings.plex_scan_end_on_activity is True

    document["settings"]["plex_scan_end_on_activity"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("schema", ["v32", "v31"])
def test_v32_profile_predates_the_v0769b_settings(tmp_path: Path, schema: str) -> None:
    """0.7.69 (part B): the edition-aware cover ranking, the reviewed-cover store and retry, the
    Various Artists originals' verification and the compilation and single-as-album guards are
    portable (v33); a v32 (or v31) profile keeps the current values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            artwork_edition_ranking=False,
            full_auto_reviewed_cover_store=False,
            full_auto_reviewed_cover_retry=False,
            full_auto_verify_va_originals=False,
            full_auto_hold_compilation_albums=False,
            full_auto_single_album_proof=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    for field in _V0769B_PORTABLE:
        assert document["settings"][field] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert all(getattr(imported.settings, field) is False for field in _V0769B_PORTABLE)

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    # A v31 profile (0.7.68) predates part A's v32 settings as well.
    for field in (
        *_V0769B_PORTABLE,
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
        *(_V0769_PORTABLE if schema == "v31" else ()),
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(full_auto_reviewed_cover_retry=False)
    )
    assert kept.settings.full_auto_reviewed_cover_retry is False
    assert kept.settings.full_auto_hold_compilation_albums is True
    defaults = UserSettings()
    assert all(getattr(defaults, field) is True for field in _V0769B_PORTABLE)

    document["settings"]["full_auto_single_album_proof"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("schema", ["v33", "v32", "v31"])
def test_v33_profile_predates_the_v0770a_settings(tmp_path: Path, schema: str) -> None:
    """0.7.70 (part A): the durable reviewer decisions' settings are portable (since v34); a v33
    (or older) profile keeps the current values and may not name them (nor part B's v35
    settings)."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            reviewer_decisions_in_full_auto=False,
            reviewer_decision_covers_in_full_auto=False,
            reviewer_decisions_close_research=False,
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    for field in _V0770A_PORTABLE:
        assert document["settings"][field] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert all(getattr(imported.settings, field) is False for field in _V0770A_PORTABLE)

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    older = {
        "v33": (),
        "v32": _V0769B_PORTABLE,
        "v31": (*_V0769B_PORTABLE, *_V0769_PORTABLE),
    }[schema]
    for field in (
        *_V0770A_PORTABLE,
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
        *older,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(reviewer_decision_covers_in_full_auto=False)
    )
    assert kept.settings.reviewer_decision_covers_in_full_auto is False
    assert kept.settings.reviewer_decisions_in_full_auto is True
    defaults = UserSettings()
    assert all(getattr(defaults, field) is True for field in _V0770A_PORTABLE)

    document["settings"]["reviewer_decisions_close_research"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("schema", ["v34", "v33"])
def test_v34_profile_predates_the_v0770b_settings(tmp_path: Path, schema: str) -> None:
    """0.7.70 (part B): the candidate-free cover-only writes, the compilation-sleeve folder art
    moved to managed recovery, the second delayed poster check and the Discogs rules for singles
    are portable (v35); a v34 profile (part A's schema) or a v33 one (0.7.69) keeps the current
    values and may not name them."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(**{field: False for field in _V0770B_PORTABLE}),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    for field in _V0770B_PORTABLE:
        assert document["settings"][field] is False
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert all(getattr(imported.settings, field) is False for field in _V0770B_PORTABLE)

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    # A v33 profile (0.7.69) predates part A's v34 settings as well; a v34 one names 0.7.70's
    # reviewer_decision_stale_holds, which 0.7.71 retired.
    for field in (
        *_V0770B_PORTABLE,
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
        *(_V0770A_PORTABLE if schema == "v33" else ()),
    ):
        document["settings"].pop(field)
    if schema == "v34":
        document["settings"][RETIRED_STALE_HOLDS_FIELD] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(plex_second_poster_recheck=False)
    )
    assert kept.settings.plex_second_poster_recheck is False
    assert kept.settings.artwork_linked_discogs_for_singles is True
    defaults = UserSettings()
    assert all(getattr(defaults, field) is True for field in _V0770B_PORTABLE)

    document["settings"]["artwork_discogs_single_search"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("schema", ["v35", "v34"])
def test_v35_profile_predates_the_v0771a_settings(tmp_path: Path, schema: str) -> None:
    """0.7.71 (part A): the settings that made logic decisions selectable are portable (v36); a
    v35 profile (0.7.70) or a v34 one keeps their current values and may not name them, and it
    names 0.7.70's reviewer_decision_stale_holds instead of reviewer_decision_stale_route."""

    chosen = {
        "artwork_discogs_single_requests": 5,
        "artwork_discogs_single_eps": "never",
        "artwork_discogs_single_offer_reissues": True,
        "artwork_discogs_single_offer_undated": False,
        "artwork_discogs_single_year_window": 0,
        "artwork_discogs_single_countries": "UK, Ireland",
        "full_auto_store_graphic_cover": "hold",
        "reviewer_decision_stale_route": "ordinary_attention",
        "reviewer_decision_pending_attention": True,
        "full_auto_keep_live_remix_sources": False,
        "full_auto_album_folder_min_tracks": 5,
        "plex_merge_sync_album_splits": False,
    }
    assert set(chosen) == set(_V0771A_PORTABLE)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0771A_PORTABLE} == chosen
    assert RETIRED_STALE_HOLDS_FIELD not in document["settings"]
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    older = _V0770B_PORTABLE if schema == "v34" else ()
    for field in (
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
        *older,
    ):
        document["settings"].pop(field)
    document["settings"][RETIRED_STALE_HOLDS_FIELD] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(full_auto_store_graphic_cover="embed", artwork_discogs_single_requests=2)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.full_auto_store_graphic_cover == "embed"
    assert kept.settings.artwork_discogs_single_requests == 2
    assert kept.settings.reviewer_decision_stale_route == "ordinary"
    assert not any(change.field in _V0771A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0771A_PORTABLE} == {
        "artwork_discogs_single_requests": 3,
        "artwork_discogs_single_eps": "after_singles",
        "artwork_discogs_single_offer_reissues": False,
        "artwork_discogs_single_offer_undated": True,
        "artwork_discogs_single_year_window": 2,
        "artwork_discogs_single_countries": "US, UK",
        "full_auto_store_graphic_cover": "keep_current",
        "reviewer_decision_stale_route": "ordinary",
        "reviewer_decision_pending_attention": False,
        "full_auto_keep_live_remix_sources": True,
        "full_auto_album_folder_min_tracks": 3,
        "plex_merge_sync_album_splits": True,
    }

    # A v35 profile may not name a 0.7.71 setting, nor leave out the retired field.
    document["settings"]["full_auto_store_graphic_cover"] = "hold"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())
    document["settings"].pop("full_auto_store_graphic_cover")
    document["settings"].pop(RETIRED_STALE_HOLDS_FIELD)
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v40_profile_predates_the_research_lane_and_run_retention(tmp_path: Path) -> None:
    """0.7.78 part A: the research lane and the run retention are portable (v41); a v40 profile
    (0.7.77) keeps their current values and may not name them."""

    chosen = {"research_lane_concurrent": False, "operation_run_retention_days": 90}
    assert set(chosen) == set(_V0778A_PORTABLE)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0778A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v40"
    _as_exported_before_v83(document, 40)
    # A v40 profile also predates 0.7.79's fields (v43, v44).
    for field in (
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(research_lane_concurrent=False, operation_run_retention_days=7)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.research_lane_concurrent is False
    assert kept.settings.operation_run_retention_days == 7
    assert not any(change.field in _V0778A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert defaults.research_lane_concurrent is True
    assert defaults.operation_run_retention_days == 30

    document["settings"]["research_lane_concurrent"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v39_profile_predates_the_release_rules(tmp_path: Path) -> None:
    """0.7.77: the release rules' settings are portable (v40); a v39 profile (0.7.73-0.7.76) keeps
    their current values and may not name them."""

    chosen = {
        "album_choice_single_before_hits_collection": "hits_collection",
        "album_choice_collection_new_recording": "review",
        "album_choice_film_composer_soundtrack_artist": "various_artists",
        "album_choice_artist_credited_compilation": "various_artists",
        "album_choice_single_title_clash": "exact_title",
        "album_choice_ep_later_album": "full_albums_only",
        "album_choice_flagged_release_rank": "research_order",
        "album_choice_other_act_recording": "as_ranked",
        "full_auto_proposal_without_release": "identity_fields",
        "written_twin_checks": "as_written",
        "album_artist_featured_credit": "as_credited",
        "full_auto_album_artist_variant": "write",
        "full_auto_identity_mismatch": "write_confident_fields",
    }
    assert set(chosen) == set(_V0777_PORTABLE)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0777_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v39"
    _as_exported_before_v83(document, 39)
    for field in (
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(
        written_twin_checks="as_written", album_choice_ep_later_album="full_albums_only"
    )
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.written_twin_checks == "as_written"
    assert kept.settings.album_choice_ep_later_album == "full_albums_only"
    assert not any(change.field in _V0777_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0777_PORTABLE} == {
        "album_choice_single_before_hits_collection": "single",
        "album_choice_collection_new_recording": "collection",
        "album_choice_film_composer_soundtrack_artist": "composer",
        "album_choice_artist_credited_compilation": "artist_album",
        "album_choice_single_title_clash": "single_suffix",
        "album_choice_ep_later_album": "ep_counts",
        "album_choice_flagged_release_rank": "below_original",
        "album_choice_other_act_recording": "review_only",
        "full_auto_proposal_without_release": "review",
        "written_twin_checks": "todays_rules",
        "album_artist_featured_credit": "primary_artist",
        "full_auto_album_artist_variant": "review",
        "full_auto_identity_mismatch": "review",
    }

    document["settings"]["written_twin_checks"] = "todays_rules"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_import(target, UserSettings())


def test_the_take_over_times_stay_on_this_computer(tmp_path: Path) -> None:
    """0.7.80: the read-only desktop's take-over times are machine-local: never exported, kept on
    import, refused in a profile; a profile written before 0.7.80 (its preservation list without
    them) imports and keeps them."""

    assert set(_V0780_MACHINE_LOCAL) == set(V0780_MACHINE_LOCAL_FIELDS)
    local = {"desktop_takeover_idle_seconds": 300, "desktop_takeover_wait_minutes": 15}
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(theme="light", **local), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert not set(local).intersection(document["settings"])
    assert set(local) <= set(document["preserved_on_import"])

    current = UserSettings(desktop_takeover_idle_seconds=60, desktop_takeover_wait_minutes=30)
    preview = SettingsProfileService().preview_import(target, current)
    assert preview.settings.theme == "light"
    assert (
        preview.settings.desktop_takeover_idle_seconds,
        preview.settings.desktop_takeover_wait_minutes,
    ) == (
        60,
        30,
    )
    assert set(local) <= set(preview.preserved_local_fields)

    # As 0.7.78 and 0.7.79 recorded the list, then as 0.7.72 part C to 0.7.77 did (also without
    # 0.7.78 part B's MusicBrainz mirror settings).
    for left_out in (
        {
            *local,
            *_V0793_MACHINE_LOCAL,
            *_V0795_MACHINE_LOCAL,
            *_V0796B_MACHINE_LOCAL,
            *_V0797B_MACHINE_LOCAL,
            *_V0798B_MACHINE_LOCAL,
            *_V08XI_MACHINE_LOCAL,
            *_V08XK_MACHINE_LOCAL,
            *_V08XO_MACHINE_LOCAL,
            *_V08XP2_MACHINE_LOCAL,
            *_V0833B_MACHINE_LOCAL,
            *_V0835D_MACHINE_LOCAL,
            *_V0837_MACHINE_LOCAL,
            *_V0838CXA_MACHINE_LOCAL,
            *settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS,
            *settings_profile.V0839_MACHINE_LOCAL_FIELDS,
        },
        {
            *local,
            *_V0778B_MACHINE_LOCAL,
            *_V0793_MACHINE_LOCAL,
            *_V0795_MACHINE_LOCAL,
            *_V0796B_MACHINE_LOCAL,
            *_V0797B_MACHINE_LOCAL,
            *_V0798B_MACHINE_LOCAL,
            *_V08XI_MACHINE_LOCAL,
            *_V08XK_MACHINE_LOCAL,
            *_V08XO_MACHINE_LOCAL,
            *_V08XP2_MACHINE_LOCAL,
            *_V0833B_MACHINE_LOCAL,
            *_V0835D_MACHINE_LOCAL,
            *_V0837_MACHINE_LOCAL,
            *_V0838CXA_MACHINE_LOCAL,
            *settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS,
            *settings_profile.V0839_MACHINE_LOCAL_FIELDS,
            *settings_profile.V0844CV_MACHINE_LOCAL_FIELDS,
        },
    ):
        document["preserved_on_import"] = [
            field
            for field in document["preserved_on_import"]
            if field not in left_out | settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
            and field not in settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
            and field not in settings_profile.MOOD_MACHINE_LOCAL_FIELDS
            and field not in settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
            and field not in settings_profile.V0854_MACHINE_LOCAL_FIELDS
        ]
        target.write_text(json.dumps(document), encoding="utf-8")
        kept = SettingsProfileService().preview_import(target, current)
        assert kept.settings.desktop_takeover_wait_minutes == 30
        assert not any(change.field in local for change in kept.changes)

    smuggled = {**document, "settings": {**document["settings"], **local}}
    target.write_text(json.dumps(smuggled), encoding="utf-8")
    with pytest.raises(SettingsProfileError):
        SettingsProfileService().preview_import(target, current)


def test_v59_profile_predates_the_v0796a_settings(tmp_path: Path) -> None:
    """0.7.96 part A: a v59 profile (0.7.95) lacks the rulings (cv)-(dg), the contradictions
    audit's release facts and aligned identity and the remaster quality evidence; importing it
    keeps the current values."""

    chosen = {
        "album_choice_length_fingerprint_identity": "tags_and_folder",
        "album_choice_long_version_lp": "twelve_inch",
        "album_choice_near_match_remix_title": "not_remix",
        "album_choice_independent_debut": "major_label_album",
        "album_choice_reissue_soundtrack_song": "reissue_album",
        "album_choice_remaster_outtake_date": "edition_date",
        "album_title_original_edition": "chosen_release",
        "album_choice_implausible_musicbrainz_date": "musicbrainz",
        "album_choice_same_month_composer_soundtrack": "review",
        "approved_contradictions_evidence": "tags",
        "approved_contradictions_identity": "linked",
        "approved_copy_album_rips": "rewrite",
        "approved_longer_copy_no_fingerprint": "hold",
        "approved_regional_twins": "keep_written",
        "duplicate_copies_quality_remaster": "off",
        "album_artist_various_on_artist_album": "keep_current",
    }
    assert set(chosen) == set(_V0796A_PORTABLE) == set(V0796A_PROFILE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0796A_PORTABLE} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v59"
    _as_exported_before_v83(document, 59)
    # A v59 profile lacks every v60 setting (the three parts of 0.7.96).
    for field in (
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0796A_PORTABLE} == chosen
    assert not any(change.field in _V0796A_PORTABLE for change in kept.changes)

    document["settings"]["approved_regional_twins"] = "keep_written"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("desktop_takeover_wait_minutes", 0),
        ("desktop_takeover_wait_minutes", 1441),
        ("desktop_takeover_idle_seconds", 9),
        ("desktop_takeover_idle_seconds", 901),
    ],
)
def test_the_take_over_times_are_validated(field: str, value: int) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({field: value})
    UserSettings.model_validate({field: value + (1 if value < 100 else -1)})


@pytest.mark.parametrize("schema", ["v38", "v37", "v36"])
def test_v38_profile_predates_the_album_choice_settings(tmp_path: Path, schema: str) -> None:
    """0.7.73: the album-choice rules' settings are portable (v39); a v38 profile (0.7.72), a
    v37 or a v36 one keeps their current values and may not name them."""

    chosen = {
        "album_choice_single_later_album": "original_single",
        "album_choice_much_later_album_years": 8,
        "album_choice_va_original_later_album": "keep_va_original",
        "album_choice_bonus_track_album": "review",
        "album_choice_late_edition_years": 3,
        "album_choice_duet_album": "earliest_album",
        "album_choice_hits_collection_debut": "single",
        "album_choice_hits_collection_album": "artist_album",
        "album_choice_b_side_before_soundtrack": "soundtrack",
        "album_choice_lead_single_before_soundtrack": "soundtrack",
        "album_choice_artist_soundtrack": "soundtrack",
        "album_choice_composer_soundtrack_artist": "release_credit",
        "album_choice_archival_score": "artist_album",
        "album_choice_archival_score_years": 25,
        "album_choice_several_name_soundtrack_artist": "joint_credit",
        "album_choice_mixed_credit_soundtrack": "various_artists",
        "album_choice_edit_album": "exact_version",
        "full_auto_single_only_automatic_last_year": 1970,
    }
    assert set(chosen) == set(_V0773_PORTABLE)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0773_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    older = {
        "v38": (),
        "v37": _V0772B_PORTABLE,
        "v36": (*_V0772B_PORTABLE, *_V0772A_PORTABLE),
    }[schema]
    for field in (
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
        *older,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(
        album_choice_duet_album="earliest_album", full_auto_single_only_automatic_last_year=1960
    )
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.album_choice_duet_album == "earliest_album"
    assert kept.settings.full_auto_single_only_automatic_last_year == 1960
    assert not any(change.field in _V0773_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0773_PORTABLE} == {
        "album_choice_single_later_album": "later_album",
        "album_choice_much_later_album_years": 5,
        "album_choice_va_original_later_album": "first_artist_album",
        "album_choice_bonus_track_album": "not_counted",
        "album_choice_late_edition_years": 1,
        "album_choice_duet_album": "primary_artist",
        "album_choice_hits_collection_debut": "hits_collection",
        "album_choice_hits_collection_album": "not_artist_album",
        "album_choice_b_side_before_soundtrack": "artist_single",
        "album_choice_lead_single_before_soundtrack": "artist_single",
        "album_choice_artist_soundtrack": "artist_album",
        "album_choice_composer_soundtrack_artist": "various_artists",
        "album_choice_archival_score": "keep_original_soundtrack",
        "album_choice_archival_score_years": 10,
        "album_choice_several_name_soundtrack_artist": "various_artists",
        "album_choice_mixed_credit_soundtrack": "lead_artist_album",
        "album_choice_edit_album": "parent_album",
        "full_auto_single_only_automatic_last_year": 1966,
    }

    # An older profile may not name a 0.7.73 setting.
    document["settings"]["album_choice_duet_album"] = "primary_artist"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("schema", ["v36", "v35"])
def test_v36_profile_predates_the_v0772a_settings(tmp_path: Path, schema: str) -> None:
    """0.7.72 (part A): the scheduled update checks' settings are portable (v37); a v36 profile
    (0.7.71) or an older one keeps their current values and may not name them."""

    chosen = {"update_check_schedule": "weekly", "update_check_releases": "final"}
    assert set(chosen) == set(_V0772A_PORTABLE)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0772A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen
    assert {change.field for change in imported.changes} == set(chosen)

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    for field in (
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    if schema == "v35":
        for field in _V0771A_PORTABLE:
            document["settings"].pop(field)
        document["settings"][RETIRED_STALE_HOLDS_FIELD] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(update_check_schedule="on_request")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.update_check_schedule == "on_request"
    assert kept.settings.update_check_releases == "prerelease"
    assert not any(change.field in _V0772A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert (defaults.update_check_schedule, defaults.update_check_releases) == (
        "daily",
        "prerelease",
    )

    # An older profile may not name a 0.7.72 setting.
    document["settings"]["update_check_schedule"] = "weekly"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("value", ["hourly", "", "Daily", None])
def test_the_update_check_settings_are_validated(tmp_path: Path, value: object) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["settings"]["update_check_schedule"] = value
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="invalid values"):
        SettingsProfileService().preview_import(target, UserSettings())
    document["settings"]["update_check_schedule"] = "daily"
    document["settings"]["update_check_releases"] = value if value != "" else "beta"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="invalid values"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize(
    ("retired", "current", "expected"),
    [
        # true is what every 0.7.70 profile stored by default: the current value is kept.
        (True, "ordinary", "ordinary"),
        (True, "hold", "hold"),
        # false chose the ordinary route.
        (False, "hold", "ordinary"),
        (False, "ordinary_attention", "ordinary"),
    ],
)
def test_a_v35_profiles_stale_holds_is_mapped_explicitly(
    tmp_path: Path, retired: bool, current: str, expected: str
) -> None:
    """0.7.71: stale decisions no longer hold by default; a 0.7.70 profile's
    reviewer_decision_stale_holds is read as above and never imported as a hold."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["schema"] = "mp3-cleaner-settings-profile-v35"
    _as_exported_before_v83(document, 35)
    for field in (
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["settings"][RETIRED_STALE_HOLDS_FIELD] = retired
    target.write_text(json.dumps(document), encoding="utf-8")

    imported = SettingsProfileService().preview_import(
        target,
        UserSettings(reviewer_decision_stale_route=current),  # type: ignore[arg-type]
    )

    assert imported.settings.reviewer_decision_stale_route == expected


def test_the_retired_stale_holds_field_is_refused_where_it_does_not_belong(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    # A v39 (or v38, v37, v36) profile never names it.
    document["settings"][RETIRED_STALE_HOLDS_FIELD] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())
    # A v35 profile's must be a boolean.
    document["schema"] = "mp3-cleaner-settings-profile-v35"
    _as_exported_before_v83(document, 35)
    for field in (
        *_V0771A_PORTABLE,
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["settings"][RETIRED_STALE_HOLDS_FIELD] = "no"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="invalid values"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("schema", ["v37", "v36", "v35"])
def test_v37_profile_predates_the_v0772b_setting(tmp_path: Path, schema: str) -> None:
    """0.7.72 (part B): whether an album change that keeps its previous album's cover because of
    the store-graphic setting is flagged is portable (v38, schema v38 since 0.7.72); a v37
    profile (part A's schema), a v36 profile (0.7.71) or an older one keeps the current value
    and may not name it."""

    assert set(_V0772B_PORTABLE) == set(V0772B_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(
            full_auto_store_graphic_album_change="report",
            full_auto_store_graphic_cover="hold_cover",
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert document["settings"]["full_auto_store_graphic_album_change"] == "report"
    assert document["settings"]["full_auto_store_graphic_cover"] == "hold_cover"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.full_auto_store_graphic_album_change == "report"
    assert imported.settings.full_auto_store_graphic_cover == "hold_cover"

    document["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    _as_exported_before_v83(document, int(schema[1:]))
    for field in (
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    if schema in {"v36", "v35"}:
        for field in _V0772A_PORTABLE:
            document["settings"].pop(field)
    if schema == "v35":
        for field in _V0771A_PORTABLE:
            document["settings"].pop(field)
        document["settings"][RETIRED_STALE_HOLDS_FIELD] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(
        target, UserSettings(full_auto_store_graphic_album_change="report")
    )
    assert kept.settings.full_auto_store_graphic_album_change == "report"
    assert not any(change.field in _V0772B_PORTABLE for change in kept.changes)
    assert UserSettings().full_auto_store_graphic_album_change == "flag"

    # An older profile may not name the 0.7.72 setting.
    document["settings"]["full_auto_store_graphic_album_change"] = "flag"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_a_v36_profiles_store_graphic_hold_is_the_whole_track_hold(tmp_path: Path) -> None:
    """0.7.72 ("Hold should hold the whole track"): a 0.7.71 profile
    that stores "hold" is imported as "hold", which now holds the whole track; 0.7.71's
    cover-only hold is "hold_cover", which a v36 profile cannot name."""

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(full_auto_store_graphic_cover="hold"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    document["schema"] = "mp3-cleaner-settings-profile-v36"
    _as_exported_before_v83(document, 36)
    for field in (
        *_V0772A_PORTABLE,
        *_V0772B_PORTABLE,
        *_V0773_PORTABLE,
        *_V0777_PORTABLE,
        *_V0778A_PORTABLE,
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")

    imported = SettingsProfileService().preview_import(target, UserSettings())

    assert imported.settings.full_auto_store_graphic_cover == "hold"
    assert any(
        change.field == "full_auto_store_graphic_cover" and change.imported_value == "hold"
        for change in imported.changes
    )


def test_v41_profile_predates_the_accuracy_engine(tmp_path: Path) -> None:
    """0.7.79 part A: the accuracy engine's settings are portable (v43; v44 is 0.7.79 part B's, v42
    is unused); a v41 profile (0.7.78) keeps their current values and may not name them."""

    chosen = {
        "album_choice_earliest_release": "research_order",
        "album_choice_earliest_release_lookups": 0,
        "album_choice_earliest_release_lead": "normal_gates",
        "album_choice_negative_marker_routing": "including_date_marks",
        "album_choice_version_identity": "research_order",
        "album_choice_version_tolerance_seconds": 5,
        "album_choice_fingerprint_identity": "file_name_vetoes",
    }
    assert set(chosen) == set(_V0779A_PORTABLE)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0779A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v41"
    _as_exported_before_v83(document, 41)
    for field in (
        *_V0779A_PORTABLE,
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(album_choice_earliest_release_lookups=2)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.album_choice_earliest_release_lookups == 2
    assert not any(change.field in _V0779A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0779A_PORTABLE} == {
        "album_choice_earliest_release": "earliest_qualifying",
        "album_choice_earliest_release_lookups": 4,
        "album_choice_earliest_release_lead": "review",
        "album_choice_negative_marker_routing": "earliest_clean",
        "album_choice_version_identity": "own_recording",
        "album_choice_version_tolerance_seconds": 12,
        "album_choice_fingerprint_identity": "over_file_name",
    }

    document["settings"]["album_choice_version_identity"] = "research_order"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v43_profile_predates_the_accuracy_evidence(tmp_path: Path) -> None:
    """0.7.79 part B: the Discogs release proof's and the credit model's settings are portable
    (v44); a v43 profile (0.7.79 part A) keeps their current values and may not name them."""

    chosen: dict[str, object] = {
        "discogs_release_proof": "corroborate_only",
        "discogs_release_proof_last_year": 1969,
        "discogs_release_proof_78s_any_year": False,
        "discogs_release_proof_full_auto": "automatic",
        "discogs_release_proof_requests": 4,
        "discogs_release_proof_length_tolerance_seconds": 6,
        "discogs_release_proof_albums": "any_tracklist",
        "discogs_release_proof_alternatives": 2,
        "discogs_release_proof_cover": "off",
        "credit_model_composer_artist": "report_only",
        "credit_model_classical_artist": "composer",
        "credit_model_composer_field": "keep_current",
        "credit_model_full_auto": "automatic",
        "credit_model_work_lookups": "fetch",
        "credit_model_length_tolerance_seconds": 5,
        "credit_model_composer_names": "Leroy Anderson",
    }
    assert set(chosen) == set(_V0779B_PORTABLE) == set(V0779B_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0779B_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v43"
    _as_exported_before_v83(document, 43)
    for field in (
        *_V0779B_PORTABLE,
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(credit_model_classical_artist="composer_performer")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.credit_model_classical_artist == "composer_performer"
    assert not any(change.field in _V0779B_PORTABLE for change in kept.changes)
    # A v43 profile that names them is refused.
    document["settings"]["discogs_release_proof"] = "off"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v44_profile_predates_the_tranche_settings(tmp_path: Path) -> None:
    """0.7.82 part A: the tranche jobs' pilot size and gate threshold are portable
    (v45; part B's v46 holds them too); a v44 profile (0.7.79 part B, 0.7.80) keeps their
    current values and may not name them."""

    chosen: dict[str, object] = {"tranche_pilot_size": 12, "tranche_gate_max_failures": 2}
    assert set(chosen) == set(_V0782A_PORTABLE) == set(V0782A_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0782A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v44"
    _as_exported_before_v83(document, 44)
    for field in (
        *_V0782A_PORTABLE,
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(tranche_pilot_size=7)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.tranche_pilot_size == 7
    assert not any(change.field in _V0782A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0782A_PORTABLE} == {
        "tranche_pilot_size": 40,
        "tranche_gate_max_failures": 0,
    }
    # A v44 profile that names them is refused.
    document["settings"]["tranche_pilot_size"] = 5
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v45_profile_predates_the_plex_check_and_planned_batches(tmp_path: Path) -> None:
    """0.7.82 part B: the Plex check's and the planned batches' settings are portable (v46; v45
    is part A's); a v45 profile (0.7.82 part A) and older keep their current values and may not name
    them."""

    chosen: dict[str, object] = {
        "plex_check_artwork": False,
        "plex_check_follow_renames": False,
        "plex_check_va_originals_correct": False,
        "plex_check_misfile_similarity": 75,
        "plex_check_album_siblings": True,
        "plex_check_resync_batch_size": 64,
        "plex_check_resync_pause_seconds": 5,
        "plex_check_resync_max_paths": 1_000,
        "plex_check_resync_not_in_plex": False,
        "plex_check_resync_verify": False,
        "full_auto_batch_size": 200,
        "duplicates_batch_max_groups": 100,
        "duplicates_batch_max_files": 500,
        "recovery_restore_batch_size": 50,
        "recovery_restore_whole_albums": False,
        "recovery_restore_plex_sync": False,
        "batch_skip_standing_refusals": False,
        "batch_refusal_memory_days": 7,
        "batch_failure_policy": "continue",
    }
    assert set(chosen) == set(_V0782B_PORTABLE) == set(V0782B_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0782B_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v45"
    _as_exported_before_v83(document, 45)
    for field in (
        *_V0782B_PORTABLE,
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(full_auto_batch_size=64)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.full_auto_batch_size == 64
    assert not any(change.field in _V0782B_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0782B_PORTABLE} == {
        "plex_check_artwork": True,
        "plex_check_follow_renames": True,
        "plex_check_va_originals_correct": True,
        "plex_check_misfile_similarity": 60,
        "plex_check_album_siblings": False,
        "plex_check_resync_batch_size": 256,
        "plex_check_resync_pause_seconds": 30,
        "plex_check_resync_max_paths": 5_000,
        "plex_check_resync_not_in_plex": True,
        "plex_check_resync_verify": True,
        "full_auto_batch_size": 128,
        "duplicates_batch_max_groups": 256,
        "duplicates_batch_max_files": 1_024,
        "recovery_restore_batch_size": 256,
        "recovery_restore_whole_albums": True,
        "recovery_restore_plex_sync": True,
        "batch_skip_standing_refusals": True,
        "batch_refusal_memory_days": 30,
        "batch_failure_policy": "stop",
    }
    # A v45 profile that names them is refused.
    document["settings"]["full_auto_batch_size"] = 32
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v46_profile_predates_the_reviewed_cover_minimum_and_the_rereview_holds(
    tmp_path: Path,
) -> None:
    """0.7.83: the reviewed-cover minimum size, Discogs full-size covers and the held-row
    re-review's Full Auto holds are portable (v47); a v46 profile (0.7.82) and older keep their
    current values and may not name them."""

    chosen: dict[str, object] = {
        "reviewed_cover_min_pixels": 500,
        "reviewed_cover_discogs_full_size": False,
        "full_auto_fingerprint_disagrees_release": "allow",
        "full_auto_unreliable_header_duration": "decoded",
        "full_auto_placeholder_title": "allow",
    }
    assert set(chosen) == set(_V0783_PORTABLE) == set(V0783_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0783_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v46"
    _as_exported_before_v83(document, 46)
    for field in (
        *_V0783_PORTABLE,
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(reviewed_cover_min_pixels=0)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.reviewed_cover_min_pixels == 0
    assert not any(change.field in _V0783_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0783_PORTABLE} == {
        "reviewed_cover_min_pixels": 300,
        "reviewed_cover_discogs_full_size": True,
        "full_auto_fingerprint_disagrees_release": "review",
        "full_auto_unreliable_header_duration": "review",
        "full_auto_placeholder_title": "review",
    }
    # A v46 profile that names them is refused.
    document["settings"]["reviewed_cover_min_pixels"] = 150
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v47_profile_predates_the_curation_rules(tmp_path: Path) -> None:
    """0.7.84: rules (p)-(z) are portable (v48); a v47 profile
    (0.7.83) and older keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "album_choice_edition_only_release": "review",
        "album_choice_same_day_single_soundtrack": "soundtrack",
        "album_choice_single_much_later_album": "later_album",
        "album_choice_band_credit": "singer_name",
        "album_choice_duet_without_primary_album": "duet_single",
        "album_choice_longer_take": "song_album",
        "album_choice_collection_remix": "original_album",
        "album_choice_promo_release": "any_official",
        "album_choice_split_soundtrack": "various_artists",
        "album_choice_repackage_release": "album",
    }
    assert set(chosen) == set(_V0784_PORTABLE) == set(V0784_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0784_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v47"
    _as_exported_before_v83(document, 47)
    for field in (
        *_V0784_PORTABLE,
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(album_choice_band_credit="off")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.album_choice_band_credit == "off"
    assert not any(change.field in _V0784_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0784_PORTABLE} == {
        "album_choice_edition_only_release": "edition",
        "album_choice_same_day_single_soundtrack": "artist_single",
        "album_choice_single_much_later_album": "keep_single",
        "album_choice_band_credit": "band",
        "album_choice_duet_without_primary_album": "second_artist_album",
        "album_choice_longer_take": "own_first_release",
        "album_choice_collection_remix": "collection",
        "album_choice_promo_release": "commercial_only",
        "album_choice_split_soundtrack": "singer_and_composer",
        "album_choice_repackage_release": "compilation",
    }
    # A v47 profile that names them is refused.
    document["settings"]["album_choice_longer_take"] = "song_album"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v48_profile_predates_the_v0785_settings(tmp_path: Path) -> None:
    """0.7.85: duplicate copies per format class and Discogs pins checked as the reviewer
    downloaded them are portable (v49, and v50 since 0.7.86); a v48 profile (0.7.84) and older
    keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "duplicate_copies_acoustic_match": "stored",
        "duplicate_copies_keep_per_format_class": "single_best",
        "plex_various_artists_after_sync": False,
        "reviewed_cover_discogs_same_url": False,
    }
    assert set(chosen) == set(_V0785_PORTABLE) == set(V0785_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0785_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v48"
    _as_exported_before_v83(document, 48)
    for field in (
        *_V0785_PORTABLE,
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(reviewed_cover_discogs_same_url=False)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.reviewed_cover_discogs_same_url is False
    assert not any(change.field in _V0785_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0785_PORTABLE} == {
        "duplicate_copies_acoustic_match": "measure",
        "duplicate_copies_keep_per_format_class": "per_format_class",
        "plex_various_artists_after_sync": True,
        "reviewed_cover_discogs_same_url": True,
    }
    # A v48 profile that names them is refused.
    document["settings"]["reviewed_cover_discogs_same_url"] = True
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v49_profile_predates_the_representative_covers(tmp_path: Path) -> None:
    """0.7.86: representative covers and the preferred cover size are portable (v50); a v49
    profile (0.7.85) and older keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "reviewed_cover_below_minimum": "refuse",
        "representative_cover_kinds": ["keyword_image", "artist_album"],
        "representative_cover_generated": False,
        "representative_cover_license": "public_domain",
        "full_auto_representative_covers": "never",
    }
    assert set(chosen) == set(_V0786_PORTABLE) == set(V0786_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0786_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v49"
    _as_exported_before_v83(document, 49)
    for field in (
        *_V0786_PORTABLE,
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(full_auto_representative_covers="automatic_when_none")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.full_auto_representative_covers == "automatic_when_none"
    assert not any(change.field in _V0786_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0786_PORTABLE} == {
        "reviewed_cover_below_minimum": "allow_when_no_larger",
        "representative_cover_kinds": ["artist_album", "artist_photo", "keyword_image"],
        "representative_cover_generated": True,
        "representative_cover_license": "free",
        "full_auto_representative_covers": "pins_only",
    }
    # A v49 profile that names them is refused.
    document["settings"]["representative_cover_generated"] = False
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v50_profile_predates_the_v0787_settings(tmp_path: Path) -> None:
    """0.7.87: oversized duplicates components split along whole albums, the Discogs sources
    of a candidate's artwork discovery and the A-side search, and library.fingerprint.missing
    are portable (v51); a v50 profile (0.7.86) and older keep their current values and may not
    name them."""

    chosen: dict[str, object] = {
        "duplicates_batch_oversized": "refuse",
        "duplicates_batch_split_groups": "plan_parts",
        "artwork_candidate_discogs_sources": "always",
        "artwork_a_side_album_search": False,
        "fingerprint_skip_folders": ["Audio Books", "Podcasts"],
        "fingerprint_run_chunk_size": 512,
        "fingerprint_run_workers": 6,
    }
    assert set(chosen) == set(_V0787_PORTABLE) == set(V0787_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0787_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v50"
    _as_exported_before_v83(document, 50)
    for field in (
        *_V0787_PORTABLE,
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(duplicates_batch_split_groups="plan_parts")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.duplicates_batch_split_groups == "plan_parts"
    assert not any(change.field in _V0787_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0787_PORTABLE} == {
        "duplicates_batch_oversized": "split_by_album",
        "duplicates_batch_split_groups": "refuse",
        "artwork_candidate_discogs_sources": "review_discovery",
        "artwork_a_side_album_search": True,
        "fingerprint_skip_folders": [],
        "fingerprint_run_chunk_size": 256,
        # 0.8.36: fpcalc on a network share peaked at 8 processes.
        "fingerprint_run_workers": 8,
    }
    # A v50 profile that names them is refused.
    document["settings"]["fingerprint_run_workers"] = 2
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v51_profile_predates_the_v0788a_settings(tmp_path: Path) -> None:
    """0.7.88 part A: the proposal's share of free space, the recovery limit sizing, the rescan
    after a scan-rule change and the coverage check are portable (v52); a v51 profile (0.7.87)
    and older keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "recovery_limit_proposal_share_percent": 30,
        "recovery_limit_sizing": "follow_proposal",
        "library_rescan_after_rule_change": "automatic",
        "library_coverage_check_days": 30,
    }
    assert set(chosen) == set(_V0788A_PORTABLE) == set(V0788A_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0788A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v51"
    _as_exported_before_v83(document, 51)
    # v52 holds both parts of 0.7.88; a v51 profile names neither.
    for field in (
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(recovery_limit_sizing="follow_proposal")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.recovery_limit_sizing == "follow_proposal"
    assert not any(change.field in _V0788A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0788A_PORTABLE} == {
        "recovery_limit_proposal_share_percent": 50,
        "recovery_limit_sizing": "manual",
        "library_rescan_after_rule_change": "propose",
        "library_coverage_check_days": 0,
    }
    # A v51 profile that names them is refused.
    document["settings"]["recovery_limit_sizing"] = "manual"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize("share", [0, 91, 100])
def test_the_proposal_share_never_reaches_all_the_free_space(share: int) -> None:
    with pytest.raises(ValueError):
        UserSettings(recovery_limit_proposal_share_percent=share)


def test_v51_profile_predates_the_v0788b_settings(tmp_path: Path) -> None:
    """0.7.88 part B: the detailed duplicate-quality model, its factors and thresholds and the
    audio-quality analysis are portable (v52); a v51 profile (0.7.87) and older keep their
    current values and may not name them."""

    chosen: dict[str, object] = {
        "duplicate_copies_quality_model": "basic",
        "duplicate_copies_quality_factors": ["bitrate", "integrity"],
        "duplicate_copies_quality_bitrate_band_percent": 15,
        "duplicate_copies_quality_vbr_preference": "tie_only",
        "duplicate_copies_quality_vbr_credit_percent": 10,
        "duplicate_copies_quality_codec_equivalence": {
            "mp3": 100,
            "mp2": 70,
            "aac": 140,
            "vorbis": 130,
            "opus": 160,
            "wma": 90,
        },
        "duplicate_copies_transcode_sensitivity": "conservative",
        "duplicate_copies_quality_clipping_per_minute": 100.0,
        "duplicate_copies_quality_quiet_margin_lu": 8.0,
        "duplicate_copies_quality_dr_margin_db": 2.0,
        "duplicate_copies_analysis_enabled": False,
        "duplicate_copies_analysis_seconds": 90,
        "duplicate_copies_analysis_workers": 5,
        "duplicate_copies_analysis_on_preview": "decode",
        "duplicate_copies_analysis_preview_max_files": 64,
        "duplicate_copies_analysis_skip_folders": ["Audio Books"],
    }
    historical = set(_V0788B_PORTABLE) | settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
    assert set(chosen) == historical == set(V0788B_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    portable = {
        key: value for key, value in chosen.items() if key != "duplicate_copies_analysis_workers"
    }
    assert {field: document["settings"][field] for field in portable} == portable
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in portable} == portable
    assert imported.settings.duplicate_copies_analysis_workers == 3

    document["schema"] = "mp3-cleaner-settings-profile-v51"
    _as_exported_before_v83(document, 51)
    # v52 holds both parts of 0.7.88; a v51 profile names neither.
    for field in (
        *_V0788A_PORTABLE,
        *_V0788B_PORTABLE,
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(duplicate_copies_quality_model="basic")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.duplicate_copies_quality_model == "basic"
    assert not any(change.field in _V0788B_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert defaults.duplicate_copies_quality_model == "detailed"
    assert defaults.duplicate_copies_quality_factors == [
        "integrity",
        "completeness",
        "authenticity",
        "resolution",
        "bitrate",
        "encoding",
        "level",
        "fingerprint",
    ]
    assert defaults.duplicate_copies_quality_vbr_preference == "comparable"
    assert defaults.duplicate_copies_quality_vbr_credit_percent == 25
    assert defaults.duplicate_copies_transcode_sensitivity == "balanced"
    assert defaults.duplicate_copies_analysis_on_preview == "headers"
    # A v51 profile that names them is refused.
    document["settings"]["duplicate_copies_analysis_workers"] = 2
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v52_profile_predates_the_v0789_settings(tmp_path: Path) -> None:
    """0.7.89: who owns a Various Artists album in Plex and the playlist target of a removed
    duplicate are portable (v53); a v52 profile (0.7.88) and older keep their current values and
    may not name them."""

    chosen: dict[str, object] = {
        "plex_various_artists_tag_authority": "allow_track_artist",
        "duplicate_copies_playlist_target": "lossy",
    }
    assert set(chosen) == set(_V0789_PORTABLE) == set(V0789_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0789_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v52"
    _as_exported_before_v83(document, 52)
    for field in (
        *_V0789_PORTABLE,
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(duplicate_copies_playlist_target="same_class")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.duplicate_copies_playlist_target == "same_class"
    assert kept.settings.plex_various_artists_tag_authority == "enforce"
    assert not any(change.field in _V0789_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0789_PORTABLE} == {
        "plex_various_artists_tag_authority": "enforce",
        "duplicate_copies_playlist_target": "lossless",
    }
    # A v52 profile that names them is refused.
    document["settings"]["duplicate_copies_playlist_target"] = "lossy"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v53_profile_predates_the_v0790b_settings(tmp_path: Path) -> None:
    """0.7.90 (part B): what a generated text cover shows, the research share of the provider
    rate limiters, a tagger's identity the file's names contradict and the approved credits'
    spelling are portable (v54); a v53 profile (0.7.89) and older keep their current values and
    may not name them."""

    chosen: dict[str, object] = {
        "representative_generated_cover_text": "artist_only",
        "provider_rate_research_share": 80,
        "research_embedded_identity_conflict": "off",
        "approved_credit_spelling": "as_researched",
    }
    assert set(chosen) == set(_V0790B_PORTABLE) == set(V0790B_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0790B_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v53"
    _as_exported_before_v83(document, 53)
    # v54 holds both parts of 0.7.90; a v53 profile names neither.
    for field in (
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(provider_rate_research_share=30)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.provider_rate_research_share == 30
    assert kept.settings.approved_credit_spelling == "library"
    assert not any(change.field in _V0790B_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0790B_PORTABLE} == {
        "representative_generated_cover_text": "album_and_artist",
        "provider_rate_research_share": 50,
        "research_embedded_identity_conflict": "review",
        "approved_credit_spelling": "library",
    }
    # A v53 profile that names them is refused.
    document["settings"]["approved_credit_spelling"] = "as_researched"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("representative_generated_cover_text", "title_only"),
        ("provider_rate_research_share", 5),
        ("provider_rate_research_share", 95),
        ("research_embedded_identity_conflict", "hold"),
        ("approved_credit_spelling", "plex"),
    ],
)
def test_the_v0790b_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("plex_various_artists_tag_authority", "track_artist"),
        ("duplicate_copies_playlist_target", "smallest"),
    ],
)
def test_the_v0789_settings_refuse_unknown_values(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})  # type: ignore[arg-type]


def test_v53_profile_predates_the_v0790a_settings(tmp_path: Path) -> None:
    """0.7.90 (part A): rules (aa)-(an), the Various Artists split-repair scope and
    the duplicate re-audit's churn skips are portable (v54); a v53 profile (0.7.89) and older
    keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "album_choice_debut_best_of_album": "compilation",
        "album_choice_name_tag_artist_conflict": "tags",
        "album_choice_duet_credit_order": "tag_order",
        "album_choice_regional_title": "rewrite_original",
        "album_choice_retitled_reissue": "original_title",
        "album_choice_charity_ensemble": "ensemble",
        "album_choice_charity_ensemble_names": "Northern Lights",
        "album_choice_va_soundtrack_lead_act": "various_artists",
        "album_choice_duet_credited_artist_album": "second_artist_only",
        "album_choice_va_original_album_edition": "original_editions_only",
        "album_choice_date_source_order": "catalog_consensus",
        "album_choice_unordered_single_soundtrack": "review",
        "album_choice_concept_album": "not_counted",
        "artist_name_preferred_spellings": "",
        "artwork_original_country_front": "any_country",
        "plex_various_artists_split_repair_scope": "all",
        "plex_various_artists_convention_albums": "Comedy",
        "duplicate_reaudit_skip_tie_break_swaps": False,
        "duplicate_reaudit_skip_truncated_frame_only": False,
        "album_choice_same_day_duet_albums": "review",
        "album_choice_solo_single_band_tag": "band_tag",
        "album_choice_uncontradicted_precise_date": "first_source_precision",
        "album_choice_library_fingerprint_identity": "ignore",
        "album_choice_regional_twin_title": "never",
        "reviewed_cover_replace_on": "also_small_or_foreign",
    }
    assert set(chosen) == set(_V0790A_PORTABLE) == set(V0790A_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0790A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v53"
    _as_exported_before_v83(document, 53)
    # v54 holds both parts of 0.7.90; a v53 profile names neither.
    for field in (
        *_V0790A_PORTABLE,
        *_V0790B_PORTABLE,
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(album_choice_concept_album="release_credit")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.album_choice_concept_album == "release_credit"
    assert kept.settings.plex_various_artists_split_repair_scope == "decided_only"
    assert not any(change.field in _V0790A_PORTABLE for change in kept.changes)
    # A v53 profile that names them is refused.
    document["settings"]["album_choice_concept_album"] = "not_counted"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("album_choice_debut_best_of_album", "debut"),
        ("album_choice_name_tag_artist_conflict", "file_name"),
        ("album_choice_retitled_reissue", "newest_title"),
        ("album_choice_date_source_order", "musicbrainz, allmusic"),
        ("artist_name_preferred_spellings", "98 Degrees"),
        ("plex_various_artists_split_repair_scope", "some"),
        ("artwork_original_country_front", "us_first"),
    ],
)
def test_the_v0790a_settings_refuse_unknown_values(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})  # type: ignore[arg-type]


def test_v54_profile_predates_the_v0791_settings(tmp_path: Path) -> None:
    """0.7.91: rules (ay)-(bn) (second set) and review
    findings are portable (v55); a v54 profile (0.7.90) and older keep their current values and
    may not name them."""

    chosen: dict[str, object] = {
        "album_choice_unordered_single_hits_collection": "hits_collection",
        "album_choice_later_main_edition_date": "edition_date",
        "album_choice_machine_renamed_file_name": "file_name",
        "album_choice_instrumental_file_name": "tags",
        "album_choice_credited_name": "performer",
        "album_choice_showcase_group_album": "various_artists",
        "album_choice_debut_edition_country": "review",
        "album_choice_new_mix_rerelease": "original_date",
        "album_choice_va_library_copy_evidence": "keep_with_copy",
        "album_choice_unordered_single_compilation": "compilation",
        "album_choice_debut_singles_collection": "collection",
        "album_choice_album_before_single": "single",
        "album_choice_reissue_only_catalog_date": "catalog_date",
        "album_artist_accompaniment_credit": "as_credited",
        "approved_copy_contradictions": "report_only",
        "album_choice_library_fingerprint_holds": "report",
        "album_choice_track_position_edition": "proposed_release",
        "approved_album_spelling": "as_researched",
        "album_title_source": "release_group_title",
        "album_choice_tag_year_original": "research_order",
        "album_choice_title_song_soundtrack": "composer",
        "album_choice_soundtrack_edit_single": "soundtrack",
        "album_choice_studio_cast_album": "release_credit",
        "album_choice_edit_b_side_parent": "soundtrack",
        "album_choice_long_version": "research_order",
        "album_choice_classical_va_copy": "keep_with_copy",
    }
    assert set(chosen) == set(_V0791_PORTABLE) == set(V0791_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0791_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v54"
    _as_exported_before_v83(document, 54)
    for field in (
        *_V0791_PORTABLE,
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(album_choice_album_before_single="review")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.album_choice_album_before_single == "review"
    assert kept.settings.approved_album_spelling == "library_majority"
    assert not any(change.field in _V0791_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0791_PORTABLE} == {
        "album_choice_unordered_single_hits_collection": "single",
        "album_choice_later_main_edition_date": "original_album_date",
        "album_choice_machine_renamed_file_name": "tags_and_folder",
        "album_choice_instrumental_file_name": "hold_for_listen",
        "album_choice_credited_name": "credited_name",
        "album_choice_showcase_group_album": "group_album",
        "album_choice_debut_edition_country": "original_country",
        "album_choice_new_mix_rerelease": "own_date",
        "album_choice_va_library_copy_evidence": "research_artist_original",
        "album_choice_unordered_single_compilation": "single",
        "album_choice_debut_singles_collection": "artist_album",
        "album_choice_album_before_single": "album",
        "album_choice_reissue_only_catalog_date": "original_lp_year",
        "album_artist_accompaniment_credit": "plain_name",
        "approved_copy_contradictions": "rewrite_follow_up",
        "album_choice_library_fingerprint_holds": "settle",
        "album_choice_track_position_edition": "original_edition",
        "approved_album_spelling": "library_majority",
        "album_title_source": "release_title",
        "album_choice_tag_year_original": "original_first",
        "album_choice_title_song_soundtrack": "various_artists",
        "album_choice_soundtrack_edit_single": "single",
        "album_choice_studio_cast_album": "various_artists",
        "album_choice_edit_b_side_parent": "b_side_single",
        "album_choice_long_version": "first_release",
        "album_choice_classical_va_copy": "hold_until_original",
    }
    # A v54 profile that names them is refused.
    document["settings"]["approved_album_spelling"] = "as_researched"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v55_profile_predates_the_v0792_settings(tmp_path: Path) -> None:
    """0.7.92: rules (bu)-(by) (fourth set) and review
    findings are portable (v56); a v55 profile (0.7.91) and older keep their current values and
    may not name them."""

    chosen: dict[str, object] = {
        "album_choice_near_match_mix": "own_release",
        "album_choice_themes_collection": "compilation",
        "album_artist_split_single": "a_side_act",
        "album_choice_hits_bonus_disc": "research_order",
        "album_choice_soundtrack_rerecording": "soundtrack",
        "duration_mismatch_hold": "decoded_length",
        "operation_runs_resume_after_restart": "manual",
        "reviewed_cover_reencoded_pin": "exact_bytes",
        "reviewed_cover_caa_rendition_fallback": "pinned_url_only",
    }
    assert set(chosen) == set(_V0792_PORTABLE) == set(V0792_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0792_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v55"
    _as_exported_before_v83(document, 55)
    for field in (
        *_V0792_PORTABLE,
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(album_artist_split_single="various_artists")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.album_artist_split_single == "various_artists"
    assert kept.settings.duration_mismatch_hold == "hold_for_listen"
    assert not any(change.field in _V0792_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0792_PORTABLE} == {
        "album_choice_near_match_mix": "closest_album",
        "album_choice_themes_collection": "album",
        "album_artist_split_single": "track_act",
        "album_choice_hits_bonus_disc": "bonus_disc_edition",
        "album_choice_soundtrack_rerecording": "by_recording",
        "duration_mismatch_hold": "hold_for_listen",
        "operation_runs_resume_after_restart": "automatic",
        "reviewed_cover_reencoded_pin": "perceptual_match",
        "reviewed_cover_caa_rendition_fallback": "other_renditions",
    }
    # A v55 profile that names them is refused.
    document["settings"]["duration_mismatch_hold"] = "decoded_length"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v56_profile_predates_the_v0793_settings(tmp_path: Path) -> None:
    """0.7.93: the storage-outage settings are portable (v57); a v56 profile (0.7.92) and older
    keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "source_outage_wait_seconds": 600,
        "operation_runs_resume_after_outage": "manual",
    }
    assert set(chosen) == set(_V0793_PORTABLE) == set(V0793_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0793_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v56"
    _as_exported_before_v83(document, 56)
    for field in (
        *_V0793_PORTABLE,
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(source_outage_wait_seconds=30)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.source_outage_wait_seconds == 30
    assert kept.settings.operation_runs_resume_after_outage == "automatic"
    assert not any(change.field in _V0793_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0793_PORTABLE} == {
        "source_outage_wait_seconds": 120,
        "operation_runs_resume_after_outage": "automatic",
    }
    # A v56 profile that names them is refused.
    document["settings"]["source_outage_wait_seconds"] = 60
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


def test_v57_profile_predates_the_v0794_part_a_settings(tmp_path: Path) -> None:
    """0.7.94 (part A): the group-processing settings are portable (v58); a v57 profile
    (0.7.93) and older keep their current values and may not name them."""

    chosen: dict[str, object] = {
        "tranche_gate_counts": "all_problems",
        "tranche_pilot_auto_continue": "when_clean",
        "tranche_plex_outage": "fail",
        "tranche_post_write_audits": "off",
        "tranche_retry_round": "off",
        "full_auto_plex_tail": "blocking",
        "full_auto_preview_identity_reuse": "rehash",
        "reviewed_cover_caa_large_original": "drop",
        "cover_retry_verification": "off",
    }
    assert set(chosen) == set(_V0794A_PORTABLE) == set(V0794A_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0794A_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v57"
    _as_exported_before_v83(document, 57)
    for field in (
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(full_auto_plex_tail="blocking")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.full_auto_plex_tail == "blocking"
    assert kept.settings.tranche_gate_counts == "write_failures"
    assert not any(change.field in _V0794A_PORTABLE for change in kept.changes)
    defaults = UserSettings()
    assert {field: getattr(defaults, field) for field in _V0794A_PORTABLE} == {
        "tranche_gate_counts": "write_failures",
        "tranche_pilot_auto_continue": "never",
        "tranche_plex_outage": "pause_and_resume",
        "tranche_post_write_audits": "report",
        "tranche_retry_round": "once",
        "full_auto_plex_tail": "overlap_next_batch",
        "full_auto_preview_identity_reuse": "size_mtime_memo",
        "reviewed_cover_caa_large_original": "pinned_rendition",
        "cover_retry_verification": "perceptual_check",
    }
    # A v57 profile that names them is refused.
    document["settings"]["tranche_retry_round"] = "off"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tranche_gate_counts", "attention"),
        ("tranche_pilot_auto_continue", "always"),
        ("tranche_plex_outage", "wait"),
        ("tranche_post_write_audits", "rewrite"),
        ("tranche_retry_round", "twice"),
        ("full_auto_plex_tail", "parallel"),
        ("full_auto_preview_identity_reuse", "never"),
        ("reviewed_cover_caa_large_original", "original"),
        ("cover_retry_verification", "sha256"),
    ],
)
def test_the_v0794_part_a_settings_refuse_unknown_values(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})  # type: ignore[arg-type]


def test_v57_profile_predates_the_v0794b_settings(tmp_path: Path) -> None:
    """0.7.94 part B: the rulings (bz)-(cf), A1, A2, A7-A9 and the contradictions audit's settings
    are portable (v58); a v57 profile (0.7.93) and older keep their current values and may not
    name them."""

    chosen: dict[str, object] = {
        "album_choice_demo_album": "always_album",
        "album_choice_score_cue_soundtrack": "score_album",
        "album_choice_bbc_session_soundtrack": "soundtrack",
        "album_choice_remix_album": "single",
        "album_choice_radio_edit_collection": "single",
        "album_choice_foreign_edition_album": "keep_va_original",
        "album_choice_bonus_disc_b_side": "b_sides_collection",
        "album_choice_twin_decision_lead": "offer_only",
        "album_choice_twin_precise_date": "off",
        "album_artist_joint_track_credit": "track_credit",
        "album_choice_track_position_ambiguous": "first_edition",
        "identity_fingerprint_conflict": "tags",
        "fingerprint_alignment_max_seconds": 30,
        "deep_research_complete_deferred": "off",
        "deep_research_completion_wait_seconds": 120,
        "deep_research_outage_wait_seconds": 60,
        "musicbrainz_503_backoff": "breaker",
        "breaker_failure_threshold": 4,
        "breaker_max_cooldown_seconds": 900,
        "approved_contradictions_spelling": "library_majority",
        "approved_contradictions_va_authority": "dated_original",
        "spelling_splits_authority": "plex_spelling",
        "artwork_discogs_various_artists_master": "another_act",
    }
    assert set(chosen) == set(_V0794B_PORTABLE) == set(V0794B_PROFILE_FIELDS)
    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0794B_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in chosen} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v57"
    _as_exported_before_v83(document, 57)
    for field in (
        *_V0794A_PORTABLE,
        *_V0794B_PORTABLE,
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(breaker_failure_threshold=5)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.breaker_failure_threshold == 5
    assert kept.settings.album_choice_demo_album == "album_unless_replaced"
    assert not any(change.field in _V0794B_PORTABLE for change in kept.changes)
    # A v57 profile that names them is refused.
    document["settings"]["album_choice_remix_album"] = "single"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("album_choice_unordered_single_hits_collection", "collection"),
        ("album_choice_later_main_edition_date", "latest"),
        ("album_choice_machine_renamed_file_name", "fingerprint"),
        ("album_choice_instrumental_file_name", "instrumental"),
        ("album_choice_credited_name", "alias"),
        ("album_choice_debut_edition_country", "us_first"),
        ("album_choice_library_fingerprint_holds", "always"),
        ("album_artist_accompaniment_credit", "orchestra"),
        ("approved_copy_contradictions", "rewrite_now"),
        ("approved_album_spelling", "plex"),
    ],
)
def test_the_v0791_settings_refuse_unknown_values(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})  # type: ignore[arg-type]


def test_the_recovery_usage_settings_are_machine_local(tmp_path: Path) -> None:
    """0.7.93 (F1): the recovery usage checks time this computer's recovery volume: never
    exported, kept on import; a profile of 0.7.80-0.7.92 (its preserved list without them) still
    imports."""

    from beatneat.application.settings_profile import V0793_MACHINE_LOCAL_FIELDS

    target = tmp_path / "portable-settings.json"
    SettingsProfileService().export(
        UserSettings(recovery_usage_check="walk_every_check", recovery_usage_refresh_minutes=60),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert not V0793_MACHINE_LOCAL_FIELDS & set(document["settings"])
    assert set(document["preserved_on_import"]) >= V0793_MACHINE_LOCAL_FIELDS
    current = UserSettings(recovery_usage_headroom_percent=30)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.recovery_usage_headroom_percent == 30
    # 0.7.95: those profiles lack the SQLite library too.
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - V0793_MACHINE_LOCAL_FIELDS
        - set(_V0795_MACHINE_LOCAL)
        - set(_V0796B_MACHINE_LOCAL)
        - set(_V0797B_MACHINE_LOCAL)
        - set(_V0798B_MACHINE_LOCAL)
        - set(_V08XI_MACHINE_LOCAL)
        - set(_V08XK_MACHINE_LOCAL)
        - set(_V08XO_MACHINE_LOCAL)
        - set(_V08XP2_MACHINE_LOCAL)
        - set(_V0833B_MACHINE_LOCAL)
        - set(_V0835D_MACHINE_LOCAL)
        - set(_V0837_MACHINE_LOCAL)
        - set(_V0838CXA_MACHINE_LOCAL)
        - settings_profile.V0838CXB_MACHINE_LOCAL_FIELDS
        - settings_profile.V0839_MACHINE_LOCAL_FIELDS
        - settings_profile.V0844CV_MACHINE_LOCAL_FIELDS
        - settings_profile.V0848MS_MACHINE_LOCAL_FIELDS
        - settings_profile.MOOD_MACHINE_LOCAL_FIELDS
        - settings_profile.LOCAL_REMOVAL_MACHINE_LOCAL_FIELDS
        - settings_profile.V0854_MACHINE_LOCAL_FIELDS
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    assert SettingsProfileService().preview_import(target, current).settings is not None


def test_v58_profile_predates_the_v0795_settings(tmp_path: Path) -> None:
    """0.7.95: a v58 profile (0.7.94) lacks the rulings (cg) and (ch), the rule-conflict and the
    SQLite update settings; importing it keeps the current values. The SQLite library is
    machine-local (never exported, preserved on import)."""

    chosen = {
        "artist_name_release_billing": "plex_name",
        "album_choice_edition_recording": "ruled_edition",
        "album_choice_radio_edit_recording": "collection_any_take",
        "album_artist_joint_album": "track_act",
        "album_write_original_frames": "preserve",
        "representative_cover_tie_in": "nearest_first",
        "rule_conflict_updates": "warn_only",
        "rule_conflict_evidence": "off",
        "sqlite_auto_update": "notify",
    }
    assert set(chosen) == set(_V0795_PORTABLE) == set(V0795_PROFILE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen, sqlite_library="python"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0795_PORTABLE} == chosen
    assert "sqlite_library" not in document["settings"]
    assert "sqlite_library" in document["preserved_on_import"]

    document["schema"] = "mp3-cleaner-settings-profile-v58"
    _as_exported_before_v83(document, 58)
    for field in (
        *_V0795_PORTABLE,
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field not in _V0795_MACHINE_LOCAL
        and field not in _V0796B_MACHINE_LOCAL
        and field not in _V0797B_MACHINE_LOCAL
        and field not in _V0798B_MACHINE_LOCAL
        and field not in _V08XI_MACHINE_LOCAL
        and field not in _V08XK_MACHINE_LOCAL
        and field not in _V08XO_MACHINE_LOCAL
        and field not in _V08XP2_MACHINE_LOCAL
        and field not in _V0833B_MACHINE_LOCAL
        and field not in _V0835D_MACHINE_LOCAL
        and field not in _V0837_MACHINE_LOCAL
        and field not in _V0838CXA_MACHINE_LOCAL
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen, sqlite_library="python")
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0795_PORTABLE} == chosen
    assert kept.settings.sqlite_library == "python"
    assert not any(change.field in _V0795_PORTABLE for change in kept.changes)

    document["settings"]["artist_name_release_billing"] = "plex_name"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_v59_profile_predates_the_v0796c_settings(tmp_path: Path) -> None:
    """0.7.96 part C: a v59 profile (0.7.95) lacks the settings of the Plex tail (where a
    tranche's delayed re-checks run, their delay, the Artist wait, kept differences, the poster
    upload), reviewed covers from the store, the hold memory, the discovery cooldown, the
    research lane conflict and the Deep Research lanes; importing it keeps the current values."""

    chosen: dict[str, Any] = {
        "tranche_plex_rechecks": "per_batch",
        "plex_recheck_delay_seconds": 30,
        "plex_artist_wait": "flag",
        "plex_retry_kept_differences": "every_pass",
        "plex_poster_upload": "per_track",
        "full_auto_reviewed_cover_resolution": "discover_first",
        "research_skip_known_holds": "research_again",
        "artwork_discover_cooldown": "wait",
        "research_lane_conflict": "refuse",
        "processing_lanes_deep_research": 12,
    }
    assert set(chosen) == set(_V0796C_PORTABLE) == set(V0796C_PROFILE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0796C_PORTABLE} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v59"
    _as_exported_before_v83(document, 59)
    # A v59 profile lacks every v60 setting (the three parts of 0.7.96).
    for field in (
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0796C_PORTABLE} == chosen
    assert not any(change.field in _V0796C_PORTABLE for change in kept.changes)

    document["settings"]["plex_poster_upload"] = "per_track"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_v59_profile_predates_the_v0796b_settings(tmp_path: Path) -> None:
    """0.7.96 part B: a v59 profile (0.7.95) lacks the rulings (cn)-(cu), clearing fields,
    short clips, representative-cover keywords and same-name acts, Plex regrouping, the
    post-scan sweep and the stale-frames consolidation; importing it keeps the current values."""

    chosen: dict[str, Any] = {
        "content_class_detection": "names_only",
        "content_grouping_shape": "shared_albums",
        "content_grouping_min_clips": 5,
        "content_grouping_date": "no_date",
        "content_comedy_genre": "comedy_performance",
        "content_unidentified_artist": "various_artists",
        "content_no_artist_credit": "no_artist",
        "content_personal_recordings": "hold",
        "content_clip_credit": "performer",
        "reviewer_values_clear": "refuse",
        "fingerprint_short_clip_containment": "off",
        "fingerprint_too_short": "failed",
        "representative_cover_keyword_overrides": UserSettings(
            representative_cover_keyword_overrides="The Simpsons = cartoon family"
        ).representative_cover_keyword_overrides,
        "representative_cover_same_name_acts": "first_match",
        "plex_regroup_after_write": "report",
        "plex_regroup_missing_album": "report",
        "plex_regroup_scope": "tags_agree",
        "plex_regroup_ignored_tags": "report",
        "plex_post_scan_sweep": "report",
        "stale_frames_rewrite_consolidate": "confirm",
    }
    assert set(chosen) == set(_V0796B_PORTABLE) == set(V0796B_PROFILE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0796B_PORTABLE} == chosen
    # The speech settings are machine-local: never in the portable settings.
    assert not set(_V0796B_MACHINE_LOCAL) & set(document["settings"])

    document["schema"] = "mp3-cleaner-settings-profile-v59"
    _as_exported_before_v83(document, 59)
    for field in (
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0796B_PORTABLE} == chosen
    assert not any(change.field in _V0796B_PORTABLE for change in kept.changes)

    document["settings"]["plex_post_scan_sweep"] = "report"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_one_v60_profile_schema_holds_every_v0796_setting(tmp_path: Path) -> None:
    """The 0.7.96 merge: parts A, B and C each bumped the profile schema to v60; the release has
    one v60 holding the three parts' settings, and v59 profiles predate all of them."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V60_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v60"
    assert settings_profile._V59_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v59"
    parts = (V0796A_PROFILE_FIELDS, V0796B_PROFILE_FIELDS, V0796C_PROFILE_FIELDS)
    # Disjoint sets, each its part's test tuple.
    assert sum(len(part) for part in parts) == len(set().union(*parts)) == 46
    assert set(_V0796_PORTABLE) == set().union(*parts)
    assert len(_V0796_PORTABLE) == len(set(_V0796_PORTABLE))
    # A v59 profile's fields: the current portable fields without any of the three sets.
    assert set(settings_profile._V59_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0796_PORTABLE
    ) - set(_V0797_PORTABLE) - set(_V0798_PORTABLE) - set(_V0799_PORTABLE) - set(
        _V0800_PORTABLE
    ) - set(_V0801_PORTABLE) - set(_V0804_PORTABLE) - set(_V08XR_PORTABLE) - set(
        _V08XI_PORTABLE
    ) - set(_V08XS_PORTABLE) - set(_V08XAV_PORTABLE) - set(_V08XAF_PORTABLE)
    assert not set(settings_profile._V59_PORTABLE_FIELDS) & set().union(*parts)
    # The machine-local speech settings are in no profile's portable fields.
    assert not set(_V0796B_MACHINE_LOCAL) & set(settings_profile._PORTABLE_FIELDS)

    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert set(_V0796_PORTABLE) <= set(document["settings"])
    document["schema"] = "mp3-cleaner-settings-profile-v59"
    _as_exported_before_v83(document, 59)
    for field in (
        *_V0796_PORTABLE,
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    SettingsProfileService().preview_import(target, UserSettings())
    # A v59 profile naming any one part's setting is refused.
    for part in parts:
        field = sorted(part)[0]
        smuggled = {
            **document,
            "settings": {**document["settings"], field: getattr(UserSettings(), field)},
        }
        target.write_text(json.dumps(smuggled), encoding="utf-8")
        with pytest.raises(SettingsProfileError, match="field set"):
            SettingsProfileService().preview_import(target, UserSettings())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tranche_plex_rechecks", "plex"),
        ("plex_recheck_delay_seconds", 14),
        ("plex_recheck_delay_seconds", 121),
        ("plex_artist_wait", "activity"),
        ("full_auto_reviewed_cover_resolution", "store"),
        ("plex_retry_kept_differences", "once"),
        ("plex_poster_upload", "album"),
        ("research_skip_known_holds", "skip"),
        ("artwork_discover_cooldown", "retry"),
        ("research_lane_conflict", "skip"),
        ("processing_lanes_deep_research", 0),
        ("processing_lanes_deep_research", 17),
    ],
)
def test_the_v0796c_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("artist_name_release_billing", "plex"),
        ("album_choice_edition_recording", "edition"),
        ("album_choice_radio_edit_recording", "collection"),
        ("album_artist_joint_album", "joint"),
        ("album_write_original_frames", "align_all"),
        ("representative_cover_tie_in", "avoid"),
        ("rule_conflict_updates", "refuse"),
        ("rule_conflict_evidence", "silent"),
        ("sqlite_auto_update", "daily"),
        ("sqlite_library", "system"),
    ],
)
def test_the_v0795_settings_refuse_unknown_values(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


def test_v60_profile_predates_the_v0797a_settings(tmp_path: Path) -> None:
    """0.7.97 part A: profiles v61 carry the write path's settings; a v60 profile (0.7.96) keeps
    the current values and may not name them."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(_V0797A_PORTABLE) == set(settings_profile.V0797A_PROFILE_FIELDS)
    # One v61 for both parts: a v60 profile's fields lack part B's settings too.
    assert set(settings_profile._V60_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0797_PORTABLE
    ) - set(_V0798_PORTABLE) - set(_V0799_PORTABLE) - set(_V0800_PORTABLE) - set(
        _V0801_PORTABLE
    ) - set(_V0804_PORTABLE) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(
        _V08XS_PORTABLE
    ) - set(_V08XAV_PORTABLE) - set(_V08XAF_PORTABLE)
    chosen = {
        "manual_value_convergence": "record_substitution",
        "album_artist_convergence_scope": "album_title",
        "album_artist_convergence_spelling": "library_majority",
        "frames_only_backup": "backup_strategy",
        "title_repeat_suffix": "off",
        "tranche_source_checks": "refuse",
        "fingerprint_decode_fallback": "raw_only",
        "tranche_damaged_source_report": "list_only",
        "write_display_only_spelling": "never",
        "tranche_filename_collisions": "attention_only",
        "approval_conflict_seconds": 12,
        "album_date_film_premiere": "allow",
        "fingerprint_window_compare": "off",
        "stereo_rerecording_signal": "report",
        "stereo_era_first_year": 1962,
    }
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)  # type: ignore[arg-type]
    document = json.loads(target.read_text(encoding="utf-8"))
    assert {field: document["settings"][field] for field in _V0797A_PORTABLE} == chosen

    document["schema"] = "mp3-cleaner-settings-profile-v60"
    _as_exported_before_v83(document, 60)
    for field in (
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)  # type: ignore[arg-type]
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0797A_PORTABLE} == chosen

    document["settings"]["title_repeat_suffix"] = "numbered"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_v60_profile_predates_the_v0797b_settings(tmp_path: Path) -> None:
    """0.7.97 part B: a v60 profile (0.7.96) lacks the regroup settle, mixed duplicate-album
    groups, MPEG Layer II under .mp3 and Plex agent matches; importing it keeps the current
    values. The speech add-on's settings are machine-local (never exported, preserved)."""

    chosen: dict[str, Any] = {
        "plex_regroup_verify_attempts": 2,
        "plex_regroup_verify_delay_seconds": 5,
        "plex_album_consolidation_mixed_groups": "whole_group",
        "mp2_in_mp3_container": "rename_to_mp2",
        "mp2_conversion_bitrate": "vbr_v0",
        "plex_agent_mismatch_detection": "off",
        "plex_agent_mismatch_fix": "unmatch",
        "plex_agent_mismatch_min_files": 4,
    }
    local: dict[str, Any] = {
        "content_speech_device": "cuda",
        "content_speech_compute_type": "float16",
        "content_speech_cpu_threads": 8,
        "content_speech_model_download": "allow",
    }
    assert set(chosen) == set(_V0797B_PORTABLE) == set(settings_profile.V0797B_PROFILE_FIELDS)
    assert set(local) == set(_V0797B_MACHINE_LOCAL)
    assert set(local) == settings_profile.V0797B_MACHINE_LOCAL_FIELDS
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen, **local), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0797B_PORTABLE} == chosen
    assert not set(local) & set(document["settings"])
    assert set(local) <= set(document["preserved_on_import"])

    # As 0.7.96 wrote it: v60, without these settings (nor part A's), the machine-local list
    # without the speech add-on's settings.
    document["schema"] = "mp3-cleaner-settings-profile-v60"
    _as_exported_before_v83(document, 60)
    for field in (
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - set(_V0797B_MACHINE_LOCAL)
        - set(_V0798B_MACHINE_LOCAL)
        - set(_V08XI_MACHINE_LOCAL)
        - set(_V08XK_MACHINE_LOCAL)
        - set(_V08XO_MACHINE_LOCAL)
        - set(_V08XP2_MACHINE_LOCAL)
        - set(_V0833B_MACHINE_LOCAL)
        - set(_V0835D_MACHINE_LOCAL)
        - set(_V0837_MACHINE_LOCAL)
        - set(_V0838CXA_MACHINE_LOCAL)
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen, **local)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0797B_PORTABLE} == chosen
    assert {field: getattr(kept.settings, field) for field in local} == local
    assert not any(change.field in _V0797B_PORTABLE for change in kept.changes)

    document["settings"]["mp2_in_mp3_container"] = "report"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_one_v61_profile_schema_holds_every_v0797_setting(tmp_path: Path) -> None:
    """The 0.7.97 merge: parts A and B each bumped the profile schema to v61; the release has one
    v61 holding both parts' settings, v60 profiles predate all of them, and the speech add-on's
    settings stay machine-local."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V60_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v60"
    parts = (settings_profile.V0797A_PROFILE_FIELDS, settings_profile.V0797B_PROFILE_FIELDS)
    # Disjoint sets, each its part's test tuple (15 + 8).
    assert sum(len(part) for part in parts) == len(set().union(*parts)) == 23
    assert set(_V0797_PORTABLE) == set().union(*parts)
    assert len(_V0797_PORTABLE) == len(set(_V0797_PORTABLE))
    # A v60 profile's fields: the current portable fields without either set.
    assert set(settings_profile._V60_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0797_PORTABLE
    ) - set(_V0798_PORTABLE) - set(_V0799_PORTABLE) - set(_V0800_PORTABLE) - set(
        _V0801_PORTABLE
    ) - set(_V0804_PORTABLE) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(
        _V08XS_PORTABLE
    ) - set(_V08XAV_PORTABLE) - set(_V08XAF_PORTABLE)
    assert not set(settings_profile._V60_PORTABLE_FIELDS) & set().union(*parts)
    # v59 derives from v60 (the 0.7.96 sets on top).
    assert set(settings_profile._V59_PORTABLE_FIELDS) == set(
        settings_profile._V60_PORTABLE_FIELDS
    ) - set(_V0796_PORTABLE)
    # The speech add-on's settings (4) are machine-local, in no part's set, never portable.
    assert set(_V0797B_MACHINE_LOCAL) == settings_profile.V0797B_MACHINE_LOCAL_FIELDS
    assert len(settings_profile.V0797B_MACHINE_LOCAL_FIELDS) == 4
    assert not settings_profile.V0797B_MACHINE_LOCAL_FIELDS & set().union(*parts)
    assert not set(_V0797B_MACHINE_LOCAL) & set(settings_profile._PORTABLE_FIELDS)

    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert set(_V0797_PORTABLE) <= set(document["settings"])
    assert set(_V0797B_MACHINE_LOCAL) <= set(document["preserved_on_import"])
    document["schema"] = "mp3-cleaner-settings-profile-v60"
    _as_exported_before_v83(document, 60)
    for field in (
        *_V0797_PORTABLE,
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - set(_V0797B_MACHINE_LOCAL)
        - set(_V0798B_MACHINE_LOCAL)
        - set(_V08XI_MACHINE_LOCAL)
        - set(_V08XK_MACHINE_LOCAL)
        - set(_V08XO_MACHINE_LOCAL)
        - set(_V08XP2_MACHINE_LOCAL)
        - set(_V0833B_MACHINE_LOCAL)
        - set(_V0835D_MACHINE_LOCAL)
        - set(_V0837_MACHINE_LOCAL)
        - set(_V0838CXA_MACHINE_LOCAL)
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    SettingsProfileService().preview_import(target, UserSettings())
    # A v60 profile naming any one part's setting is refused.
    for part in parts:
        field = sorted(part)[0]
        smuggled = {
            **document,
            "settings": {**document["settings"], field: getattr(UserSettings(), field)},
        }
        target.write_text(json.dumps(smuggled), encoding="utf-8")
        with pytest.raises(SettingsProfileError, match="field set"):
            SettingsProfileService().preview_import(target, UserSettings())


def test_v61_profile_predates_the_v0798a_settings(tmp_path: Path) -> None:
    """0.7.98 part A: profiles v62 carry the duplicate user-data carry's settings; a v61 profile
    (0.7.97) keeps the current values and may not name them."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V61_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v61"
    assert set(_V0798A_PORTABLE) == set(settings_profile.V0798A_PROFILE_FIELDS)
    # One v62 for both parts of 0.7.98: a v61 profile names neither part's settings.
    assert set(settings_profile._V61_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0798_PORTABLE
    ) - set(_V0799_PORTABLE) - set(_V0800_PORTABLE) - set(_V0801_PORTABLE) - set(
        _V0804_PORTABLE
    ) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(_V08XS_PORTABLE) - set(
        _V08XAV_PORTABLE
    ) - set(_V08XAF_PORTABLE)
    # v60 derives from v61 (the 0.7.97 sets on top).
    assert set(settings_profile._V60_PORTABLE_FIELDS) == set(
        settings_profile._V61_PORTABLE_FIELDS
    ) - set(_V0797_PORTABLE)
    chosen: dict[str, Any] = {
        "duplicate_copies_carry_user_data": "carry_best_effort",
        "duplicate_copies_user_data_target": "same_class",
        "duplicate_copies_user_data_rating": "prefer_highest",
        "duplicate_copies_user_data_play_counts": "highest",
        "duplicate_copies_user_data_tags": "collections_labels",
        "duplicate_copies_user_data_file_frames": "same_format_only",
    }
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert {field: document["settings"][field] for field in _V0798A_PORTABLE} == chosen

    # A v61 profile (0.7.97) has neither part's 0.7.98 settings.
    document["schema"] = "mp3-cleaner-settings-profile-v61"
    _as_exported_before_v83(document, 61)
    for field in (
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0798A_PORTABLE} == chosen
    assert not any(change.field in _V0798A_PORTABLE for change in kept.changes)

    document["settings"]["duplicate_copies_carry_user_data"] = "off"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("duplicate_copies_carry_user_data", "carry"),
        ("duplicate_copies_user_data_target", "lossless"),
        ("duplicate_copies_user_data_rating", "prefer_lowest"),
        ("duplicate_copies_user_data_play_counts", "sum"),
        ("duplicate_copies_user_data_tags", "labels"),
        ("duplicate_copies_user_data_file_frames", "fmps"),
    ],
)
def test_the_v0798a_settings_refuse_unknown_values(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


def test_v61_profile_predates_the_v0798b_settings(tmp_path: Path) -> None:
    """0.7.98 part B: profiles v62 carry review findings; a v61 profile (0.7.97)
    lacks them and keeps the current values on import; Plex's database folder is machine-local
    (never exported, preserved; a v61 profile's preserved list lacks it)."""

    chosen: dict[str, Any] = {
        "plex_agent_match_reviewer_override": "mismatch_only",
        "plex_agent_match_identity_check": "off",
        "plex_agent_match_file_ids": "flag_only",
        "scan_unsupported_audio": "skip",
        "zero_length_audio_report": "on_audit",
        "damaged_source_container": "off",
        "library_manifest_decoded_md5": "off",
        "library_manifest_scope": "audio_only",
        "duplicates_plex_outage": "refuse",
        "duplicate_copies_numbered_titles": "copy_marker",
        "replacement_copy_search": "library_only",
        "plex_database_backup_check": "off",
        "plex_database_backup_max_age_days": 12,
        "plex_outage_alert_minutes": 90,
        "plex_health_check_minutes": 0,
    }
    local = {"plex_database_folder": "P:/Plex Media Server/Plug-in Support/Databases"}
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert set(chosen) == set(_V0798B_PORTABLE) == set(settings_profile.V0798B_PROFILE_FIELDS)
    assert set(local) == set(_V0798B_MACHINE_LOCAL) == settings_profile.V0798B_MACHINE_LOCAL_FIELDS
    # One v62 for both parts of 0.7.98: a v61 profile names neither part's settings.
    assert set(settings_profile._V61_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0798_PORTABLE
    ) - set(_V0799_PORTABLE) - set(_V0800_PORTABLE) - set(_V0801_PORTABLE) - set(
        _V0804_PORTABLE
    ) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(_V08XS_PORTABLE) - set(
        _V08XAV_PORTABLE
    ) - set(_V08XAF_PORTABLE)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen, **local), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert {field: document["settings"][field] for field in _V0798B_PORTABLE} == chosen
    assert "plex_database_folder" not in document["settings"]
    assert "plex_database_folder" in document["preserved_on_import"]

    # As 0.7.97 wrote it: v61, without these settings (nor part A's), the preserved list without
    # the folder.
    document["schema"] = "mp3-cleaner-settings-profile-v61"
    _as_exported_before_v83(document, 61)
    for field in (
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - set(_V0798B_MACHINE_LOCAL)
        - set(_V08XI_MACHINE_LOCAL)
        - set(_V08XK_MACHINE_LOCAL)
        - set(_V08XO_MACHINE_LOCAL)
        - set(_V08XP2_MACHINE_LOCAL)
        - set(_V0833B_MACHINE_LOCAL)
        - set(_V0835D_MACHINE_LOCAL)
        - set(_V0837_MACHINE_LOCAL)
        - set(_V0838CXA_MACHINE_LOCAL)
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen, **local)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0798B_PORTABLE} == chosen
    assert kept.settings.plex_database_folder == local["plex_database_folder"]
    assert not any(change.field in _V0798B_PORTABLE for change in kept.changes)

    document["settings"]["duplicates_plex_outage"] = "refuse"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_one_v62_profile_schema_holds_every_v0798_setting(tmp_path: Path) -> None:
    """The 0.7.98 merge: parts A and B each bumped the profile schema to v62; the release has one
    v62 holding both parts' settings, v61 profiles predate all of them, and Plex's database
    folder stays machine-local."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V61_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v61"
    parts = (settings_profile.V0798A_PROFILE_FIELDS, settings_profile.V0798B_PROFILE_FIELDS)
    # Disjoint sets, each its part's test tuple (6 + 15).
    assert sum(len(part) for part in parts) == len(set().union(*parts)) == 21
    assert set(_V0798_PORTABLE) == set().union(*parts)
    assert len(_V0798_PORTABLE) == len(set(_V0798_PORTABLE))
    # A v61 profile's fields: the current portable fields without either set.
    assert set(settings_profile._V61_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0798_PORTABLE
    ) - set(_V0799_PORTABLE) - set(_V0800_PORTABLE) - set(_V0801_PORTABLE) - set(
        _V0804_PORTABLE
    ) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(_V08XS_PORTABLE) - set(
        _V08XAV_PORTABLE
    ) - set(_V08XAF_PORTABLE)
    assert not set(settings_profile._V61_PORTABLE_FIELDS) & set().union(*parts)
    # v60 derives from v61 (the 0.7.97 sets on top).
    assert set(settings_profile._V60_PORTABLE_FIELDS) == set(
        settings_profile._V61_PORTABLE_FIELDS
    ) - set(_V0797_PORTABLE)
    # Plex's database folder is machine-local, in no part's set, never portable.
    assert set(_V0798B_MACHINE_LOCAL) == settings_profile.V0798B_MACHINE_LOCAL_FIELDS
    assert not settings_profile.V0798B_MACHINE_LOCAL_FIELDS & set().union(*parts)
    assert not set(_V0798B_MACHINE_LOCAL) & set(settings_profile._PORTABLE_FIELDS)

    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert set(_V0798_PORTABLE) <= set(document["settings"])
    assert set(_V0798B_MACHINE_LOCAL) <= set(document["preserved_on_import"])
    document["schema"] = "mp3-cleaner-settings-profile-v61"
    _as_exported_before_v83(document, 61)
    for field in (
        *_V0798_PORTABLE,
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - set(_V0798B_MACHINE_LOCAL)
        - set(_V08XI_MACHINE_LOCAL)
        - set(_V08XK_MACHINE_LOCAL)
        - set(_V08XO_MACHINE_LOCAL)
        - set(_V08XP2_MACHINE_LOCAL)
        - set(_V0833B_MACHINE_LOCAL)
        - set(_V0835D_MACHINE_LOCAL)
        - set(_V0837_MACHINE_LOCAL)
        - set(_V0838CXA_MACHINE_LOCAL)
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    SettingsProfileService().preview_import(target, UserSettings())
    # A v61 profile naming any one part's setting is refused.
    for part in parts:
        field = sorted(part)[0]
        smuggled = {
            **document,
            "settings": {**document["settings"], field: getattr(UserSettings(), field)},
        }
        target.write_text(json.dumps(smuggled), encoding="utf-8")
        with pytest.raises(SettingsProfileError, match="field set"):
            SettingsProfileService().preview_import(target, UserSettings())


def test_v62_profile_predates_the_v0799_settings(tmp_path: Path) -> None:
    """0.7.99 (unreleased): profiles v63 carry review findings; a v62 profile
    (0.7.98) lacks them and keeps the current values on import, and may not name them."""

    chosen: dict[str, Any] = {
        "plex_agent_match_same_name_acts": "rewrite_all",
        "plex_agent_match_catalog_titles": "off",
        "album_frames_without_date": "skip",
        "musicbrainz_mirror_fallback": "wait",
        "musicbrainz_mirror_wait_seconds": 120,
        "musicbrainz_mirror_health_check_minutes": 0,
        "musicbrainz_mirror_alert_minutes": 45,
        "plex_check_joint_credit_ids": "diagnose_only",
        "joint_credit_ids_lookups": "cached_only",
        "duplicate_user_data_backup_cache": "off",
        "duplicate_user_data_restore_plan": "replan",
        "duplicate_user_data_live_lookup": "paths",
        "duplicate_user_data_read_workers": 2,
    }
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V62_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v62"
    assert set(chosen) == set(_V0799_PORTABLE) == set(settings_profile.V0799_PROFILE_FIELDS)
    assert len(_V0799_PORTABLE) == len(set(_V0799_PORTABLE)) == 13
    assert set(settings_profile._V62_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0799_PORTABLE
    ) - set(_V0800_PORTABLE) - set(_V0801_PORTABLE) - set(_V0804_PORTABLE) - set(
        _V08XR_PORTABLE
    ) - set(_V08XI_PORTABLE) - set(_V08XS_PORTABLE) - set(_V08XAV_PORTABLE) - set(_V08XAF_PORTABLE)
    # v61 derives from v62 (the 0.7.98 sets on top); no 0.7.99 setting is machine-local.
    assert set(settings_profile._V61_PORTABLE_FIELDS) == set(
        settings_profile._V62_PORTABLE_FIELDS
    ) - set(_V0798_PORTABLE)
    assert not set(_V0799_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert {field: document["settings"][field] for field in _V0799_PORTABLE} == chosen

    # As 0.7.98 wrote it: v62, without these settings (nor 0.8.0's or 0.8.1's).
    document["schema"] = "mp3-cleaner-settings-profile-v62"
    _as_exported_before_v83(document, 62)
    for field in (
        *_V0799_PORTABLE,
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0799_PORTABLE} == chosen
    assert not any(change.field in _V0799_PORTABLE for change in kept.changes)

    document["settings"]["album_frames_without_date"] = "skip"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("plex_agent_match_same_name_acts", "keep"),
        ("plex_agent_match_catalog_titles", "on"),
        ("album_frames_without_date", "clear"),
        ("musicbrainz_mirror_fallback", "public"),
        ("musicbrainz_mirror_wait_seconds", 5),
        ("musicbrainz_mirror_health_check_minutes", 121),
        ("musicbrainz_mirror_alert_minutes", 0),
        ("plex_check_joint_credit_ids", "offer"),
        ("joint_credit_ids_lookups", "lookup"),
        ("duplicate_user_data_backup_cache", "process"),
        ("duplicate_user_data_restore_plan", "reuse"),
        ("duplicate_user_data_live_lookup", "keys"),
        ("duplicate_user_data_read_workers", 0),
    ],
)
def test_the_v0799_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


def test_v63_profile_predates_the_v0800_settings(tmp_path: Path) -> None:
    """0.8.0 (unreleased): profiles v64 carry the findings after the 0.7.99 deploy; a v63
    profile (0.7.99) lacks them and keeps the current values on import, and may not name them."""

    chosen: dict[str, Any] = {
        "plex_check_credited_names": "report",
        "duplicates_audit_album_scope": "copies",
        "duplicates_standing_refusal_members": "named_only",
        "duplicates_transient_refusals": "keep",
        "duplicates_receipt_user_data": "ids_only",
        "duplicates_report_stale_percent": 80,
        "plex_agent_match_split_offer": "off",
    }
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V63_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v63"
    assert set(chosen) == set(_V0800_PORTABLE) == set(settings_profile.V0800_PROFILE_FIELDS)
    assert len(_V0800_PORTABLE) == len(set(_V0800_PORTABLE)) == 7
    assert set(settings_profile._V63_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0800_PORTABLE
    ) - set(_V0801_PORTABLE) - set(_V0804_PORTABLE) - set(_V08XR_PORTABLE) - set(
        _V08XI_PORTABLE
    ) - set(_V08XS_PORTABLE) - set(_V08XAV_PORTABLE) - set(_V08XAF_PORTABLE)
    # v63 derives from v64 (the 0.8.0 set on top).
    assert set(settings_profile._V63_PORTABLE_FIELDS) == set(
        settings_profile._V64_PORTABLE_FIELDS
    ) - set(_V0800_PORTABLE)
    # v62 derives from v63 (the 0.7.99 set on top); no 0.8.0 setting is machine-local.
    assert set(settings_profile._V62_PORTABLE_FIELDS) == set(
        settings_profile._V63_PORTABLE_FIELDS
    ) - set(_V0799_PORTABLE)
    assert not set(_V0800_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert {field: document["settings"][field] for field in _V0800_PORTABLE} == chosen

    # As 0.7.99 wrote it: v63, without these settings (nor 0.8.1's).
    document["schema"] = "mp3-cleaner-settings-profile-v63"
    _as_exported_before_v83(document, 63)
    for field in (
        *_V0800_PORTABLE,
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0800_PORTABLE} == chosen
    assert not any(change.field in _V0800_PORTABLE for change in kept.changes)

    document["settings"]["plex_check_credited_names"] = "accept"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("plex_check_credited_names", "accepted"),
        ("duplicates_audit_album_scope", "same_album"),
        ("duplicates_standing_refusal_members", "all"),
        ("duplicates_transient_refusals", "expire"),
        ("duplicates_receipt_user_data", "full"),
        ("duplicates_report_stale_percent", 101),
        ("duplicates_report_stale_percent", -1),
        ("plex_agent_match_split_offer", "on"),
    ],
)
def test_the_v0800_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


def test_v64_profile_predates_the_v0801_settings(tmp_path: Path) -> None:
    """0.8.1 (unreleased): profiles v65 carry review findings; a
    v64 profile (0.8.0) lacks them and keeps the current values on import, and may not name
    them."""

    chosen: dict[str, Any] = {
        "plex_check_unfetchable_poster": "presence_only",
        "plex_check_poster_size": "ignore",
        "plex_poster_upload_max_pixels": 2400,
        "plex_poster_upload_jpeg_quality": 82,
        "plex_poster_audit_workers": 2,
        "plex_poster_repair_cover_choice": "plurality",
        "plex_poster_misidentified_check": "placeholders_only",
        "plex_regroup_shared_containers": "refuse",
        "plex_database_backup_fallback": "off",
        "plex_database_backup_log_hours": 48,
        "riff_wrapped_mp3_repair": "off",
        "joint_credit_non_act_tails": "split",
        "joint_credit_single_artist_check": "off",
    }
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V64_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v64"
    assert set(chosen) == set(_V0801_PORTABLE) == set(settings_profile.V0801_PROFILE_FIELDS)
    assert len(_V0801_PORTABLE) == len(set(_V0801_PORTABLE)) == 13
    assert set(settings_profile._V64_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0801_PORTABLE
    ) - set(_V0804_PORTABLE) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(
        _V08XS_PORTABLE
    ) - set(_V08XAV_PORTABLE) - set(_V08XAF_PORTABLE)
    # v64 derives from v65 (the 0.8.1 set on top).
    assert set(settings_profile._V64_PORTABLE_FIELDS) == set(
        settings_profile._V65_PORTABLE_FIELDS
    ) - set(_V0801_PORTABLE)
    # v63 derives from v64 (the 0.8.0 set on top); no 0.8.1 setting is machine-local.
    assert set(settings_profile._V63_PORTABLE_FIELDS) == set(
        settings_profile._V64_PORTABLE_FIELDS
    ) - set(_V0800_PORTABLE)
    assert not set(_V0801_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert set(_V0801_PORTABLE) <= set(settings_profile._PORTABLE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert {field: document["settings"][field] for field in _V0801_PORTABLE} == chosen
    assert not set(_V0801_PORTABLE) & set(document["preserved_on_import"])
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert {field: getattr(imported.settings, field) for field in _V0801_PORTABLE} == chosen

    # As 0.8.0 wrote it: v64, without these settings (nor 0.8.4's).
    document["schema"] = "mp3-cleaner-settings-profile-v64"
    _as_exported_before_v83(document, 64)
    for field in (
        *_V0801_PORTABLE,
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert {field: getattr(kept.settings, field) for field in _V0801_PORTABLE} == chosen
    assert not any(change.field in _V0801_PORTABLE for change in kept.changes)

    document["settings"]["riff_wrapped_mp3_repair"] = "offer"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_v65_profile_predates_the_row_height_setting(tmp_path: Path) -> None:
    """0.8.4 part A: profiles v66 carry the desktop's Row height; a v65 profile (0.8.1 to 0.8.3)
    lacks it and keeps the current value on import, and may not name it."""

    assert settings_profile._V66_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v66"
    assert settings_profile._V65_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v65"
    assert set(_V0804A_PORTABLE) == set(settings_profile.V0804A_PROFILE_FIELDS)
    assert set(settings_profile._V65_PORTABLE_FIELDS) == set(
        settings_profile._V66_PORTABLE_FIELDS
    ) - set(_V0804_PORTABLE) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE)
    assert not set(_V0804A_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    # The theme and the Text size were portable before; Follow Windows travels like the others.
    assert {"theme", "font_size"} <= set(settings_profile._V65_PORTABLE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(
        UserSettings(table_row_height_mode="spacious", theme="system"), target
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["table_row_height_mode"] == "spacious"
    assert document["settings"]["theme"] == "system"
    assert "table_row_height_mode" not in document["preserved_on_import"]
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.table_row_height_mode == "spacious"

    # As 0.8.3 wrote it: v65, without the Row height.
    document["schema"] = "mp3-cleaner-settings-profile-v65"
    _as_exported_before_v83(document, 65)
    for field in (
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(table_row_height_mode="compact")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.table_row_height_mode == "compact"
    assert not any(change.field == "table_row_height_mode" for change in kept.changes)

    document["settings"]["table_row_height_mode"] = "standard"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("plex_check_unfetchable_poster", "missing"),
        ("plex_check_poster_size", "smaller"),
        ("plex_poster_upload_max_pixels", 599),
        ("plex_poster_upload_max_pixels", 8193),
        ("plex_poster_upload_jpeg_quality", 49),
        ("plex_poster_upload_jpeg_quality", 101),
        ("plex_poster_audit_workers", 0),
        ("plex_poster_audit_workers", 17),
        ("plex_poster_repair_cover_choice", "majority"),
        ("plex_poster_misidentified_check", "folder"),
        ("plex_regroup_shared_containers", "move"),
        ("plex_database_backup_fallback", "logs"),
        ("plex_database_backup_log_hours", 0),
        ("plex_database_backup_log_hours", 169),
        ("riff_wrapped_mp3_repair", "remux"),
        ("joint_credit_non_act_tails", "acts"),
        ("joint_credit_single_artist_check", "search"),
    ],
)
def test_the_v0801_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(**{field: value})


def test_v65_profile_predates_the_v0804b_settings(tmp_path: Path) -> None:
    """0.8.4 (unreleased, part B): profiles v66 carry Windows notifications for long jobs; a v65
    profile (0.8.1 to 0.8.3) lacks it and keeps the current value on import, and may not name
    it."""

    chosen: dict[str, Any] = {"windows_notifications": "off"}
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V65_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v65"
    assert set(chosen) == set(_V0804B_PORTABLE) == set(settings_profile.V0804B_PROFILE_FIELDS)
    assert set(settings_profile._V65_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0804_PORTABLE
    ) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(_V08XS_PORTABLE) - set(
        _V08XAV_PORTABLE
    ) - set(_V08XAF_PORTABLE)
    # v64 derives from v65 (the 0.8.1 set on top); the setting is not machine-local.
    assert set(settings_profile._V64_PORTABLE_FIELDS) == set(
        settings_profile._V65_PORTABLE_FIELDS
    ) - set(_V0801_PORTABLE)
    assert not set(_V0804B_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().windows_notifications == "long_jobs"
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["windows_notifications"] == "off"
    assert "windows_notifications" not in document["preserved_on_import"]
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.windows_notifications == "off"

    # As 0.8.3 wrote it: v65, without the setting.
    document["schema"] = "mp3-cleaner-settings-profile-v65"
    _as_exported_before_v83(document, 65)
    for field in (
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(**chosen)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.windows_notifications == "off"
    assert not any(change.field == "windows_notifications" for change in kept.changes)

    document["settings"]["windows_notifications"] = "long_jobs"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize("value", ["on", "always", True, ""])
def test_the_windows_notifications_setting_refuses_unknown_values(value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(windows_notifications=value)  # type: ignore[arg-type]


def test_v65_profile_predates_the_v0804c_setting(tmp_path: Path) -> None:
    """0.8.4 (unreleased, part C): profiles v66 carry the library statistics snapshots'
    retention; a v65 profile (0.8.1 to 0.8.3) lacks it and keeps the current value on import,
    and may not name it."""

    chosen: dict[str, Any] = {"library_statistics_retention": "keep_all"}
    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V65_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v65"
    assert set(chosen) == set(_V0804C_PORTABLE) == set(settings_profile.V0804C_PROFILE_FIELDS)
    assert set(settings_profile._V65_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V0804_PORTABLE
    ) - set(_V08XR_PORTABLE) - set(_V08XI_PORTABLE) - set(_V08XS_PORTABLE) - set(
        _V08XAV_PORTABLE
    ) - set(_V08XAF_PORTABLE)
    # v64 derives from v65 (the 0.8.1 set on top); the setting is portable.
    assert set(settings_profile._V64_PORTABLE_FIELDS) == set(
        settings_profile._V65_PORTABLE_FIELDS
    ) - set(_V0801_PORTABLE)
    assert not set(_V0804C_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert set(_V0804C_PORTABLE) <= set(settings_profile._PORTABLE_FIELDS)
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(**chosen), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert {field: document["settings"][field] for field in _V0804C_PORTABLE} == chosen
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.library_statistics_retention == "keep_all"

    # As 0.8.1 to 0.8.3 wrote it: v65, without the setting.
    document["schema"] = "mp3-cleaner-settings-profile-v65"
    _as_exported_before_v83(document, 65)
    for field in (
        *_V0804_PORTABLE,
        *_V08XR_PORTABLE,
        *_V08XI_PORTABLE,
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(library_statistics_retention="compact")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.library_statistics_retention == "compact"
    assert not any(change.field == "library_statistics_retention" for change in kept.changes)

    document["settings"]["library_statistics_retention"] = "standard"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize("value", ["forever", "daily", "", None, 90])
def test_the_v0804c_setting_refuses_unknown_values(value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings(library_statistics_retention=value)


def test_one_v66_carries_the_three_portable_settings_of_0804() -> None:
    """0.8.4's parts A, B and C each added a portable setting; they shared one schema, v66."""

    assert settings_profile._V66_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v66"
    fields = settings_profile.V0804_PROFILE_FIELDS
    assert set(fields) == {
        "table_row_height_mode",
        "windows_notifications",
        "library_statistics_retention",
    }
    assert settings_profile.V0804_PROFILE_FIELDS == (
        settings_profile.V0804A_PROFILE_FIELDS
        | settings_profile.V0804B_PROFILE_FIELDS
        | settings_profile.V0804C_PROFILE_FIELDS
    )
    assert set(_V0804_PORTABLE) == set(settings_profile.V0804_PROFILE_FIELDS)
    assert set(settings_profile._V65_PORTABLE_FIELDS) == set(
        settings_profile._V66_PORTABLE_FIELDS
    ) - set(settings_profile.V0804_PROFILE_FIELDS)
    assert not settings_profile.V0804_PROFILE_FIELDS & settings_profile._MACHINE_LOCAL_FIELDS


def test_v68_profile_predates_the_settings_workspace_settings(tmp_path: Path) -> None:
    """0.8.11: profiles v69 carry the starting profile and Always show
    advanced; a v68 profile (0.8.7 to 0.8.10, with the Assistant's settings) lacks them, keeps
    the current values on import and may not name them; v67 and v66 profiles still import."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V69_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v69"
    assert settings_profile._V68_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v68"
    assert settings_profile._V67_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v67"
    assert set(_V08XS_PORTABLE) == set(settings_profile.V08XS_PROFILE_FIELDS)
    assert set(settings_profile._V68_PORTABLE_FIELDS) == set(
        settings_profile._V69_PORTABLE_FIELDS
    ) - set(_V08XS_PORTABLE)
    # v67 derives from v68 (the Assistant's set on top), v66 from v67 (Review's set on top);
    # neither of the two settings is machine-local.
    assert set(settings_profile._V67_PORTABLE_FIELDS) == set(
        settings_profile._V68_PORTABLE_FIELDS
    ) - set(_V08XI_PORTABLE)
    assert set(settings_profile._V66_PORTABLE_FIELDS) == set(
        settings_profile._V67_PORTABLE_FIELDS
    ) - set(_V08XR_PORTABLE)
    assert not set(_V08XS_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().settings_starting_profile == "recommended"
    assert UserSettings().settings_show_advanced is False
    target = tmp_path / "profile.json"
    SettingsProfileService().export(
        UserSettings(
            settings_starting_profile="careful",
            settings_show_advanced=True,
            assistant_provider="claude",
        ),
        target,
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["settings_starting_profile"] == "careful"
    assert document["settings"]["settings_show_advanced"] is True
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.settings_starting_profile == "careful"
    assert imported.settings.settings_show_advanced is True

    # As 0.8.7 to 0.8.10 wrote it: v68, with the Assistant's settings and without these two
    # As 0.8.7 to 0.8.10 wrote it: v68, with the Assistant's settings and without these two
    # (nor the Albums view's and the cover facts' settings, v70).
    document["schema"] = "mp3-cleaner-settings-profile-v68"
    _as_exported_before_v83(document, 68)
    for field in (
        *_V08XS_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XAF_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(settings_starting_profile="tags_only", settings_show_advanced=True)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.settings_starting_profile == "tags_only"
    assert kept.settings.settings_show_advanced is True
    assert kept.settings.assistant_provider == "claude"
    assert not any(change.field in _V08XS_PORTABLE for change in kept.changes)

    document["settings"]["settings_starting_profile"] = "recommended"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)

    # A v67 profile (0.8.5, 0.8.6) lacks the Assistant's settings and its machine-local names.
    document["schema"] = "mp3-cleaner-settings-profile-v67"
    _as_exported_before_v83(document, 67)
    document["settings"].pop("settings_starting_profile")
    for field in _V08XI_PORTABLE:
        document["settings"].pop(field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - set(_V08XI_MACHINE_LOCAL)
        - set(_V08XK_MACHINE_LOCAL)
        - set(_V08XO_MACHINE_LOCAL)
        - set(_V08XP2_MACHINE_LOCAL)
        - set(_V0833B_MACHINE_LOCAL)
        - set(_V0835D_MACHINE_LOCAL)
        - set(_V0837_MACHINE_LOCAL)
        - set(_V0838CXA_MACHINE_LOCAL)
    )
    target.write_text(json.dumps(document), encoding="utf-8")
    assert SettingsProfileService().preview_import(target, current).settings == current

    # A v66 profile (0.8.4) lacks Review's set too.
    document["schema"] = "mp3-cleaner-settings-profile-v66"
    _as_exported_before_v83(document, 66)
    document["settings"].pop("review_evidence_drawer")
    target.write_text(json.dumps(document), encoding="utf-8")
    assert SettingsProfileService().preview_import(target, current).settings == current


@pytest.mark.parametrize(
    ("field", "value"),
    [("settings_starting_profile", "custom"), ("settings_show_advanced", "yes")],
)
def test_the_settings_workspace_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({field: value})


def test_v69_profile_predates_the_cover_facts_settings(tmp_path: Path) -> None:
    """The cover facts (0.8.14): profiles v70 carry the Read cover facts job's parallel reads
    and whether a scan records cover facts; a v69 profile (0.8.11, 0.8.12) lacks them, keeps
    the current values on import and may not name them; v68 profiles still import."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V69_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v69"
    assert set(_V08XAF_PORTABLE) == set(settings_profile.V08XAF_PROFILE_FIELDS)
    assert set(settings_profile._V69_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XP_PORTABLE) - set(_V08XK_PORTABLE) - set(_V08XL_PORTABLE) - set(
        _V08XP2_PORTABLE
    ) - set(_V08XT_PORTABLE) - set(_V08XF_PORTABLE) - set(_V08XRC_PORTABLE) - set(
        _V08XC_PORTABLE
    ) - set(_V08XD_PORTABLE) - set(_V08XY_PORTABLE) - set(_V08XH_PORTABLE) - set(
        _V08XZ_PORTABLE
    ) - set(_V08XAC_PORTABLE) - set(_V0836DQ_PORTABLE) - set(_V0837_PORTABLE) - set(
        _V08XAF_PORTABLE
    ) - set(_V08XAV_PORTABLE)
    assert not set(_V08XAF_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().cover_facts_read_workers == 2
    assert UserSettings().cover_facts_at_scan == "record"
    target = tmp_path / "profile.json"
    SettingsProfileService().export(
        UserSettings(cover_facts_read_workers=4, cover_facts_at_scan="off"), target
    )
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["cover_facts_read_workers"] == 4
    assert document["settings"]["cover_facts_at_scan"] == "off"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.cover_facts_read_workers == 4
    assert imported.settings.cover_facts_at_scan == "off"

    # As 0.8.11 to 0.8.13 wrote it: v69, without the two (nor the Albums view's two).
    document["schema"] = "mp3-cleaner-settings-profile-v69"
    _as_exported_before_v83(document, 69)
    for field in (
        *_V08XAF_PORTABLE,
        *_V08XAV_PORTABLE,
        *_V08XP_PORTABLE,
        *_V08XK_PORTABLE,
        *_V08XL_PORTABLE,
        *_V08XP2_PORTABLE,
        *_V08XT_PORTABLE,
        *_V08XF_PORTABLE,
        *_V08XRC_PORTABLE,
        *_V08XC_PORTABLE,
        *_V08XD_PORTABLE,
        *_V08XY_PORTABLE,
        *_V08XH_PORTABLE,
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(cover_facts_read_workers=3, cover_facts_at_scan="off")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.cover_facts_read_workers == 3
    assert kept.settings.cover_facts_at_scan == "off"
    assert not any(change.field in _V08XAF_PORTABLE for change in kept.changes)
    document["settings"]["cover_facts_read_workers"] = 1
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)

    # A v68 profile (0.8.7 to 0.8.10) lacks the Settings workspace's two as well.
    document["schema"] = "mp3-cleaner-settings-profile-v68"
    _as_exported_before_v83(document, 68)
    document["settings"].pop("cover_facts_read_workers")
    for field in _V08XS_PORTABLE:
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.cover_facts_at_scan == "off"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("cover_facts_read_workers", 0),
        ("cover_facts_read_workers", 5),
        ("cover_facts_at_scan", "sometimes"),
    ],
)
def test_the_cover_facts_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({field: value})


def test_v78_profile_predates_the_review_hover_setting(tmp_path: Path) -> None:
    """Review hover card (0.8.x, unreleased, part H): profiles v79 carry what hovering a Review
    row shows; a v78 profile (0.8.29) lacks it, keeps the current value on import and may not
    name it."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V78_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v78"
    assert set(_V08XH_PORTABLE) == set(settings_profile.V08XH_PROFILE_FIELDS)
    assert set(settings_profile._V78_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XH_PORTABLE) - set(_V08XZ_PORTABLE)
    assert not set(_V08XH_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().review_row_hover == "card"
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(review_row_hover="off"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["review_row_hover"] == "off"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.review_row_hover == "off"

    # As 0.8.29 wrote it: v78, without it (nor v80's setting).
    document["schema"] = "mp3-cleaner-settings-profile-v78"
    _as_exported_before_v83(document, 78)
    document["settings"].pop("review_row_hover")
    for field in (
        *_V08XZ_PORTABLE,
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(review_row_hover="short_text")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.review_row_hover == "short_text"
    assert not any(change.field == "review_row_hover" for change in kept.changes)
    document["settings"]["review_row_hover"] = "card"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize("value", ["tooltip", "", None])
def test_the_review_hover_setting_refuses_unknown_values(value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({"review_row_hover": value})


def test_v79_profile_predates_the_database_compression_setting(tmp_path: Path) -> None:
    """Smaller database (0.8.x, unreleased, part Z): profiles v80 carry how the database stores
    its large documents; a v79 profile (0.8.30) lacks it, keeps the current value on import and
    may not name it."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V79_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v79"
    assert set(_V08XZ_PORTABLE) == set(settings_profile.V08XZ_PROFILE_FIELDS)
    assert set(settings_profile._V79_PORTABLE_FIELDS) == set(
        settings_profile._V80_PORTABLE_FIELDS
    ) - set(_V08XZ_PORTABLE)
    assert not set(_V08XZ_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().database_compression == "on"
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(database_compression="off"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["database_compression"] == "off"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.database_compression == "off"

    # As 0.8.30 wrote it: v79, without it (nor v81's settings).
    document["schema"] = "mp3-cleaner-settings-profile-v79"
    _as_exported_before_v83(document, 79)
    document["settings"].pop("database_compression")
    for field in (
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(database_compression="off")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.database_compression == "off"
    assert not any(change.field == "database_compression" for change in kept.changes)
    document["settings"]["database_compression"] = "on"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize("value", ["zlib", "", None, True])
def test_the_database_compression_setting_refuses_unknown_values(value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({"database_compression": value})


def test_v80_profile_predates_the_hard_track_settings(tmp_path: Path) -> None:
    """Accuracy on hard tracks (0.8.36 part AC): profiles v81 carry the hard-track evidence
    settings; a v80 profile lacks them, keeps the current values on import and may not name
    them."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V80_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v80"
    assert set(_V08XAC_PORTABLE) == set(settings_profile.V08XAC_PROFILE_FIELDS)
    # One v81 for parts AC, LM and DQ: a v80 profile names none of their settings.
    assert set(settings_profile._V80_PORTABLE_FIELDS) == set(
        settings_profile._V82_PORTABLE_FIELDS
    ) - set(_V08XAC_PORTABLE) - set(_V0836LM_PORTABLE) - set(_V0836DQ_PORTABLE) - set(
        _V0837_PORTABLE
    )
    assert not set(_V08XAC_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    defaults = UserSettings()
    assert defaults.research_catalog_identity_evidence == "off"
    assert defaults.research_live_music_archive == "off"
    assert defaults.research_lyrics_evidence == "off"
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(research_live_music_archive="on"), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["research_live_music_archive"] == "on"

    # As 0.8.35 wrote it: v80, without them (nor the other v81 settings).
    document["schema"] = "mp3-cleaner-settings-profile-v80"
    _as_exported_before_v83(document, 80)
    for field in (
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(research_backup_tags="on")
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.research_backup_tags == "on"
    assert not any(change.field in _V08XAC_PORTABLE for change in kept.changes)
    document["settings"]["research_backup_tags"] = "off"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


def test_v80_profile_predates_the_duplicate_ranking_settings(tmp_path: Path) -> None:
    """Duplicate ranking and the re-audit of past removals (0.8.36 part DQ): profiles v81 carry
    how a repairable finding ranks, the proof a duplicate needs and how the re-audit's swaps are
    approved; a v80 profile (0.8.31 to 0.8.35) lacks them, keeps the current values on import
    and may not name them."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V80_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v80"
    assert set(_V0836DQ_PORTABLE) == set(settings_profile.V0836DQ_PROFILE_FIELDS)
    # One v81 for parts AC, LM and DQ: a v80 profile names none of their settings.
    assert set(settings_profile._V80_PORTABLE_FIELDS) == set(
        settings_profile._V82_PORTABLE_FIELDS
    ) - set(_V08XAC_PORTABLE) - set(_V0836LM_PORTABLE) - set(_V0836DQ_PORTABLE) - set(
        _V0837_PORTABLE
    )
    assert not set(_V0836DQ_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    defaults = UserSettings()
    assert defaults.duplicate_copies_repairable_defects == "repair_better_copy"
    assert defaults.duplicate_copies_repair_bitrate_steps == 1
    assert defaults.duplicate_copies_recording_proof == "fingerprints_agree"
    assert defaults.duplicate_reaudit_execute == "approved_proposals"
    chosen = UserSettings(
        duplicate_copies_repairable_defects="prefer_no_repair",
        duplicate_copies_repair_bitrate_steps=3,
        duplicate_copies_repair_over_transcode=False,
        duplicate_copies_repair_kept_copies="leave",
        duplicate_copies_recording_proof="recording_id",
        duplicate_copies_other_mix="same_recording",
        duplicate_reaudit_execute="confirmed_page",
    )
    target = tmp_path / "profile.json"
    SettingsProfileService().export(chosen, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["duplicate_copies_repair_bitrate_steps"] == 3
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.duplicate_copies_recording_proof == "recording_id"

    # As 0.8.35 wrote it: v80, without them (nor the other v81 settings).
    document["schema"] = "mp3-cleaner-settings-profile-v80"
    _as_exported_before_v83(document, 80)
    for field in (
        *_V08XAC_PORTABLE,
        *_V0836LM_PORTABLE,
        *_V0836DQ_PORTABLE,
        *_V0837_PORTABLE,
    ):
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(target, chosen)
    assert kept.settings.duplicate_copies_repair_bitrate_steps == 3
    assert kept.settings.duplicate_reaudit_execute == "confirmed_page"
    assert not any(change.field in _V0836DQ_PORTABLE for change in kept.changes)
    document["settings"]["duplicate_reaudit_execute"] = "approved_proposals"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, chosen)


def test_v81_profile_predates_the_review_reread_setting(tmp_path: Path) -> None:
    """Desktop clarity (0.8.37 part LE): profiles v82 carry when Review reads its whole queue
    again after changes; a v81 profile (0.8.36) lacks it, keeps the current value on import and
    may not name it."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V81_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v81"
    assert set(_V0837LE_PORTABLE) == set(settings_profile.V0837LE_PROFILE_FIELDS)
    assert set(settings_profile._V81_PORTABLE_FIELDS) == set(
        settings_profile._V82_PORTABLE_FIELDS
    ) - set(_V0837_PORTABLE)
    assert not set(_V0837LE_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    assert UserSettings().review_queue_reread_seconds == 30
    target = tmp_path / "profile.json"
    SettingsProfileService().export(UserSettings(review_queue_reread_seconds=120), target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["review_queue_reread_seconds"] == 120
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.review_queue_reread_seconds == 120

    # As 0.8.36 wrote it: v81, without it (nor the other 0.8.37 settings).
    document["schema"] = "mp3-cleaner-settings-profile-v81"
    _as_exported_before_v83(document, 81)
    for field in _V0837_PORTABLE:
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    current = UserSettings(review_queue_reread_seconds=45)
    kept = SettingsProfileService().preview_import(target, current)
    assert kept.settings.review_queue_reread_seconds == 45
    assert not any(change.field in _V0837LE_PORTABLE for change in kept.changes)
    document["settings"]["review_queue_reread_seconds"] = 60
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, current)


@pytest.mark.parametrize("value", [4, 601, -1, "30", 1.5, True])
def test_the_review_reread_setting_refuses_out_of_range_values(value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({"review_queue_reread_seconds": value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("duplicate_copies_repairable_defects", "always"),
        ("duplicate_copies_repair_bitrate_steps", 7),
        ("duplicate_copies_repair_bitrate_steps", -1),
        ("duplicate_copies_repair_kept_copies", "later"),
        ("duplicate_copies_recording_proof", "musicbrainz"),
        ("duplicate_copies_other_mix", ""),
        ("duplicate_reaudit_execute", "auto"),
    ],
)
def test_the_duplicate_ranking_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({field: value})


def test_the_plex_repeat_choice_travels_from_v103() -> None:
    field = "plex_playlist_repeat_keep"
    assert field in settings_profile.V0860_PLEX_PLAYLIST_REPEAT_PROFILE_FIELDS
    assert field in settings_profile.V0860_PROFILE_FIELDS
    assert field in settings_profile._PORTABLE_FIELDS
    assert field not in settings_profile._V102_PORTABLE_FIELDS
    assert field not in settings_profile._V82_PORTABLE_FIELDS


def test_v82_and_v83_imports_preserve_both_tracks_machine_settings(tmp_path: Path) -> None:
    target = tmp_path / "portable-settings.json"
    service = SettingsProfileService()
    service.export(
        UserSettings(
            theme="light",
            ai_research_report_provider="openai",
            ai_cover_reading_provider="lm_studio",
            ai_research_report_model="model-a",
            ai_cover_reading_model="model-b",
            ai_evidence_lm_studio_url="http://localhost:1234/v1",
            research_confidence_threshold_percent=90,
            scan_hidden_folders=True,
            plex_check_leading_album_article=False,
            review_why_pane_start="last",
            duplicate_copies_analysis_workers=12,
        ),
        target,
    )
    current = UserSettings(
        ai_research_report_model="model-c",
        ai_cover_reading_model="model-d",
        ai_evidence_lm_studio_url="http://localhost:4321/v1",
        duplicate_copies_analysis_workers=24,
    )
    both_tracks_local = settings_profile.V0838CXA_MACHINE_LOCAL_FIELDS | {
        "duplicate_copies_analysis_workers"
    }
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert both_tracks_local <= set(document["preserved_on_import"])
    assert both_tracks_local.isdisjoint(document["settings"])
    combined = service.preview_import(target, current)
    assert combined.settings.theme == "light"
    assert combined.settings.ai_research_report_provider == "openai"
    assert combined.settings.ai_cover_reading_provider == "lm_studio"
    assert combined.settings.research_confidence_threshold_percent == 90
    assert combined.settings.scan_hidden_folders is True
    assert combined.settings.plex_check_leading_album_article is False
    assert combined.settings.review_why_pane_start == "last"

    document["schema"] = "mp3-cleaner-settings-profile-v82"
    _as_exported_before_v83(document, 82)
    document["settings"]["ai_research_report_provider"] = "claude"
    document["settings"]["ai_cover_reading_provider"] = "ollama"
    document["settings"]["duplicate_copies_analysis_workers"] = 7
    target.write_text(json.dumps(document), encoding="utf-8")
    legacy = service.preview_import(target, current)
    assert legacy.settings.theme == "light"
    assert legacy.settings.ai_research_report_provider == "claude"
    assert legacy.settings.ai_cover_reading_provider == "ollama"
    assert legacy.settings.research_confidence_threshold_percent == 95
    assert legacy.settings.scan_hidden_folders is False
    assert legacy.settings.plex_check_leading_album_article is True
    assert legacy.settings.review_why_pane_start == "collapsed"
    for preview in (combined, legacy):
        assert both_tracks_local <= set(preview.preserved_local_fields)
        for field in both_tracks_local:
            assert getattr(preview.settings, field) == getattr(current, field)


def test_v81_profile_predates_the_limitation_settings(tmp_path: Path) -> None:
    """Limitations (0.8.37 part LA): profiles v82 carry how research's typographic marks are
    written, whether a write moves files out of hidden folders and whether Plex scans the folders
    moved files left; a v81 profile (0.8.36) lacks them, keeps the current values on import and
    may not name them."""

    assert PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v119"
    assert settings_profile._V81_PROFILE_SCHEMA == "mp3-cleaner-settings-profile-v81"
    assert set(_V0837LA_PORTABLE) == set(settings_profile.V0837LA_PROFILE_FIELDS)
    assert set(settings_profile._V81_PORTABLE_FIELDS) == set(
        settings_profile._V82_PORTABLE_FIELDS
    ) - set(_V0837_PORTABLE)
    assert not set(_V0837LA_PORTABLE) & settings_profile._MACHINE_LOCAL_FIELDS
    defaults = UserSettings()
    assert defaults.research_punctuation == "plain"
    assert defaults.hidden_folders == "keep"
    assert defaults.plex_rescan_former_folders is True
    chosen = UserSettings(
        research_punctuation="research_marks",
        hidden_folders="make_visible",
        plex_rescan_former_folders=False,
    )
    target = tmp_path / "profile.json"
    SettingsProfileService().export(chosen, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"]["hidden_folders"] == "make_visible"
    imported = SettingsProfileService().preview_import(target, UserSettings())
    assert imported.settings.research_punctuation == "research_marks"
    assert imported.settings.plex_rescan_former_folders is False

    # As 0.8.36 wrote it: v81, without them.
    document["schema"] = "mp3-cleaner-settings-profile-v81"
    _as_exported_before_v83(document, 81)
    for field in _V0837_PORTABLE:
        document["settings"].pop(field)
    target.write_text(json.dumps(document), encoding="utf-8")
    kept = SettingsProfileService().preview_import(target, chosen)
    assert kept.settings.hidden_folders == "make_visible"
    assert kept.settings.plex_rescan_former_folders is False
    assert not any(change.field in _V0837LA_PORTABLE for change in kept.changes)
    document["settings"]["hidden_folders"] = "keep"
    target.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SettingsProfileError, match="field set"):
        SettingsProfileService().preview_import(target, chosen)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("research_punctuation", "typographic"),
        ("hidden_folders", "rename"),
    ],
)
def test_the_limitation_settings_refuse_unknown_values(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        UserSettings.model_validate({field: value})


def test_artist_image_permission_is_local_and_v98_imports() -> None:
    service = SettingsProfileService()
    field = "artwork_allow_artist_images_without_licence"
    current = UserSettings(artwork_allow_artist_images_without_licence=True)
    document = service.portable_document(UserSettings())
    assert field in document["preserved_on_import"]
    assert field not in document["settings"]
    document["schema"] = "mp3-cleaner-settings-profile-v98"
    document["settings"].pop("review_album_mode")
    document["settings"].pop("library_checkup_deep_schedule")
    for accuracy_field in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(accuracy_field)
    document["preserved_on_import"] = sorted(
        set(document["preserved_on_import"])
        - settings_profile.V0854_MACHINE_LOCAL_FIELDS
        - settings_profile.MOOD_REVIEW_MACHINE_LOCAL_FIELDS
    )
    imported = service.preview_document(document, current).settings
    assert imported.artwork_allow_artist_images_without_licence is True


def test_home_approval_pace_is_local_and_keeps_the_profile_format() -> None:
    service = SettingsProfileService()
    assert UserSettings().home_show_approval_pace is True
    current = UserSettings(home_show_approval_pace=False)
    document = service.portable_document(current)
    assert document["preserved_on_import"] == sorted(settings_profile._PROFILE_MACHINE_LOCAL_FIELDS)
    assert "home_show_approval_pace" not in document["settings"]
    preview = service.preview_document(document, current)
    assert preview.settings.home_show_approval_pace is False
    assert "home_show_approval_pace" in preview.preserved_local_fields


def test_name_overwrite_travels_with_v102_and_a_v101_profile_keeps_it() -> None:
    service = SettingsProfileService()
    field = "tag_names_allow_overwrite"
    assert field in settings_profile.V0859_TAG_NAMES_PROFILE_FIELDS
    assert field in settings_profile.V0859_PROFILE_FIELDS
    document = service.portable_document(UserSettings(tag_names_allow_overwrite=True))
    assert document["schema"] == PROFILE_SCHEMA
    assert document["settings"][field] is True
    assert field not in document["preserved_on_import"]
    imported = service.preview_document(document, UserSettings())
    assert imported.settings.tag_names_allow_overwrite is True
    # A v101 profile (0.8.58) predates it: this computer's choice stays.
    document["schema"] = "mp3-cleaner-settings-profile-v101"
    for name in (
        settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(name)
    current = UserSettings(tag_names_allow_overwrite=True)
    kept = service.preview_document(document, current)
    assert kept.settings.tag_names_allow_overwrite is True
    assert field not in {change.field for change in kept.changes}


def test_mood_settings_are_machine_local_and_previous_exports_still_open(tmp_path: Path) -> None:
    service = SettingsProfileService()
    target = tmp_path / "profile.json"
    mood_fields = settings_profile.MOOD_MACHINE_LOCAL_FIELDS
    current = UserSettings(mood_analysis_enabled=True, mood_model_directory="local-model")
    service.export(current, target)
    document = json.loads(target.read_text(encoding="utf-8"))
    assert mood_fields.isdisjoint(document["settings"])
    assert mood_fields.issubset(document["preserved_on_import"])

    document["preserved_on_import"] = [
        field
        for field in document["preserved_on_import"]
        if field
        not in mood_fields
        | {"local_removal_destination"}
        | settings_profile.V0854_MACHINE_LOCAL_FIELDS
    ]
    target.write_text(json.dumps(document), encoding="utf-8")
    imported = service.preview_import(target, current).settings
    assert imported.mood_analysis_enabled
    assert imported.mood_model_directory == "local-model"


def test_v101_keeps_mood_queue_choice_when_importing_a_v100_profile() -> None:
    service = SettingsProfileService()
    key = "mood_review_low_confidence"
    current = UserSettings(mood_review_low_confidence=True)
    document = service.portable_document(UserSettings())
    assert document["schema"] == "mp3-cleaner-settings-profile-v119"
    assert key not in document["settings"]
    assert key in document["preserved_on_import"]

    document["schema"] = "mp3-cleaner-settings-profile-v100"
    document["preserved_on_import"] = sorted(set(document["preserved_on_import"]) - {key})
    # A v100 profile predates the accuracy report's settings too (v101's portable fields).
    for field in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    preview = service.preview_document(document, current)
    assert preview.settings.mood_review_low_confidence is True
    assert key in preview.preserved_local_fields

    legacy_fields = set(document["preserved_on_import"])
    document["preserved_on_import"] = sorted(
        legacy_fields | settings_profile._V101_LOCAL_DISPLAY_FIELDS
    )
    assert service.preview_document(document, current).settings.mood_review_low_confidence

    document["preserved_on_import"] = sorted(legacy_fields | {key})
    with pytest.raises(SettingsProfileError, match="preserv"):
        service.preview_document(document, current)


def test_v101_ports_mood_range_policy_and_v100_keeps_receiving_value() -> None:
    service = SettingsProfileService()
    key = "mood_playlist_include_low_confidence"
    allowed = UserSettings()
    confirmed_only = UserSettings(mood_playlist_include_low_confidence=False)
    document = service.portable_document(confirmed_only)
    assert allowed.mood_playlist_include_low_confidence
    assert document["settings"][key] is False
    assert not service.preview_document(
        document, allowed
    ).settings.mood_playlist_include_low_confidence

    document["schema"] = "mp3-cleaner-settings-profile-v100"
    # A v100 profile predates every field v101 adds.
    for field in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    document["preserved_on_import"].remove("mood_review_low_confidence")
    assert service.preview_document(document, allowed).settings.mood_playlist_include_low_confidence
    assert not service.preview_document(
        document, confirmed_only
    ).settings.mood_playlist_include_low_confidence

    document["settings"][key] = False
    with pytest.raises(SettingsProfileError, match="portable settings field set"):
        service.preview_document(document, allowed)


def test_v0859_reaudit_backup_copies_setting_is_portable_and_older_profiles_predate_it() -> None:
    field = "duplicate_reaudit_use_backup_copies"
    assert {field} == settings_profile.V0859_REAUDIT_MIRRORS_PROFILE_FIELDS
    assert field in settings_profile._PORTABLE_FIELDS
    assert field not in settings_profile._V101_PORTABLE_FIELDS
    assert field not in settings_profile._V100_PORTABLE_FIELDS
    assert field not in settings_profile._V82_PORTABLE_FIELDS
    document = SettingsProfileService().portable_document(
        UserSettings(duplicate_reaudit_use_backup_copies="exact_only")
    )
    assert document["settings"][field] == "exact_only"


def test_v0859_older_profiles_keep_the_backup_copies_choice_on_import() -> None:
    """A profile older than the choice (the field missing) keeps this computer's choice: the
    import never resets it to the default."""

    service = SettingsProfileService()
    field = "duplicate_reaudit_use_backup_copies"
    # A real 0.8.58 profile (v101) and a 0.8.57 one (v100); both predate every v102 field.
    v101 = service.portable_document(UserSettings())
    v101["schema"] = "mp3-cleaner-settings-profile-v101"
    for name in (
        settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        v101["settings"].pop(name)
    v100 = service.portable_document(UserSettings())
    v100["schema"] = "mp3-cleaner-settings-profile-v100"
    v100["preserved_on_import"].remove("mood_review_low_confidence")
    for name in (
        settings_profile.V0858_PROFILE_FIELDS
        | settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        v100["settings"].pop(name)
    for document in (v101, v100):
        assert field not in document["settings"]
        for choice in ("off", "exact_only", "exact_and_originals"):
            current = UserSettings(duplicate_reaudit_use_backup_copies=choice)
            preview = service.preview_document(document, current)
            assert preview.settings.duplicate_reaudit_use_backup_copies == choice
            assert field not in {change.field for change in preview.changes}
    # A profile that names the choice sets it.
    named = service.portable_document(UserSettings(duplicate_reaudit_use_backup_copies="off"))
    imported = service.preview_document(named, UserSettings())
    assert imported.settings.duplicate_reaudit_use_backup_copies == "off"
    assert field in {change.field for change in imported.changes}


def test_v0859_the_backup_copies_choice_reads_the_unreleased_on_off() -> None:
    """The choice replaced an unreleased on/off of the same name during the 0.8.59 build."""

    assert UserSettings().duplicate_reaudit_use_backup_copies == "exact_and_originals"
    on = UserSettings.model_validate({"duplicate_reaudit_use_backup_copies": True})
    assert on.duplicate_reaudit_use_backup_copies == "exact_and_originals"
    off = UserSettings.model_validate({"duplicate_reaudit_use_backup_copies": False})
    assert off.duplicate_reaudit_use_backup_copies == "off"
    with pytest.raises(ValueError):
        UserSettings.model_validate({"duplicate_reaudit_use_backup_copies": "everything"})


@pytest.mark.parametrize("schema", ["v100", "v101"])
def test_a_profile_without_the_thresholds_keeps_the_receiving_settings(schema: str) -> None:
    profiles = SettingsProfileService()
    legacy = profiles.portable_document(UserSettings())
    legacy["schema"] = f"mp3-cleaner-settings-profile-{schema}"
    # Both predate every v102 field (the thresholds among them).
    for field in (
        settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        legacy["settings"].pop(field)
    if schema == "v100":
        for field in settings_profile.V0858_PROFILE_FIELDS:
            legacy["settings"].pop(field)
        legacy["preserved_on_import"].remove("mood_review_low_confidence")
        legacy["preserved_on_import"] = sorted(
            [
                *legacy["preserved_on_import"],
                "home_show_approval_pace",
                "duplicate_copies_compact_threshold",
                "review_k_key",
                "review_start_state",
            ]
        )
    local_pace = {
        "review_pace_min_decisions": 60,
        "review_pace_min_bulk_actions": 15,
        "review_pace_break_seconds": 150,
        "review_pace_window_days": 45,
    }
    active = UserSettings(
        review_album_agreement="all_tracks",
        accuracy_report_min_decisions=45,
        confidence_refit_min_examples=700,
        **local_pace,
    )
    imported = profiles.preview_document(legacy, active)
    assert imported.settings == active
    assert imported.changes == ()
    assert local_pace.keys() <= set(imported.preserved_local_fields)
    assert not local_pace.keys() & profiles.portable_document(active)["settings"].keys()


def test_v102_exports_custom_tag_names_and_v101_does_not_reset_them(tmp_path: Path) -> None:
    service = SettingsProfileService()
    saved = UserSettings(tag_editor_custom_fields=["ShelfCode", "Buyer Notes"])
    destination = tmp_path / "profile.json"
    service.export(UserSettings(tag_editor_custom_fields=["Different Field"]), destination)

    document = json.loads(destination.read_text(encoding="utf-8"))
    assert document["schema"] == settings_profile.PROFILE_SCHEMA
    assert document["settings"]["tag_editor_custom_fields"] == ["Different Field"]
    imported = service.preview_import(destination, saved)
    assert imported.settings.tag_editor_custom_fields == ["Different Field"]
    # A v101 profile (0.8.58) predates the list: the receiving computer keeps its own.
    document["schema"] = "mp3-cleaner-settings-profile-v101"
    for field in (
        settings_profile.V0859_PROFILE_FIELDS
        | settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    destination.write_text(json.dumps(document), encoding="utf-8")
    preview = service.preview_import(destination, saved)
    assert preview.settings.tag_editor_custom_fields == saved.tag_editor_custom_fields
    assert "tag_editor_custom_fields" not in {change.field for change in preview.changes}


def test_v103_carries_the_library_window_and_keeps_its_view_local() -> None:
    """0.8.60: Library's recent-changes settings travel from v103 (a v102 profile keeps
    this computer's); the details pane and cover thumbnails stay on this computer."""

    service = SettingsProfileService()
    window_key = "library_recent_changes_days"
    display = {"library_track_details_open", "library_track_cover_thumbnails"}
    donor = UserSettings(library_recent_changes_days=14)
    current = UserSettings(
        library_recent_changes_days=7,
        library_recent_changes_include_outside=True,
        library_track_details_open=False,
        library_track_cover_thumbnails=False,
    )
    document = service.portable_document(donor)
    assert document["schema"] == settings_profile.PROFILE_SCHEMA
    assert document["settings"][window_key] == 14
    assert document["settings"]["library_recent_changes_include_outside"] is False
    assert display.isdisjoint(document["preserved_on_import"])
    assert display.isdisjoint(document["settings"])
    assert display <= settings_profile._LOCAL_DISPLAY_FIELDS
    imported = service.preview_document(document, current).settings
    assert imported.library_recent_changes_days == 14
    assert imported.library_recent_changes_include_outside is False
    assert imported.library_track_details_open is False
    assert imported.library_track_cover_thumbnails is False
    # A v102 profile (0.8.59) predates them: this computer keeps its own.
    document["schema"] = "mp3-cleaner-settings-profile-v102"
    for field in (
        settings_profile.V0860_PROFILE_FIELDS
        | settings_profile.V0861_PROFILE_FIELDS
        | settings_profile.V0862_PROFILE_FIELDS
        | settings_profile.V0863_PROFILE_FIELDS
        | settings_profile.V0864_PROFILE_FIELDS
        | settings_profile.V0865_PLEX_FOLLOWUP_PROFILE_FIELDS
        | settings_profile.V0910_PROFILE_FIELDS
        | settings_profile.V0920_PROFILE_FIELDS
        | settings_profile.V0940_PROFILE_FIELDS
        | settings_profile.V0950_PROFILE_FIELDS
        | settings_profile.V0960_PROFILE_FIELDS
        | settings_profile.V0980_PROFILE_FIELDS
        | settings_profile.V0990_PROFILE_FIELDS
        | settings_profile.V09100_PROFILE_FIELDS
        | settings_profile.V0911_PROFILE_FIELDS
        | settings_profile.V0913_PROFILE_FIELDS
    ):
        document["settings"].pop(field)
    older = service.preview_document(document, current).settings
    assert older.library_recent_changes_days == 7
    assert older.library_recent_changes_include_outside is True


@pytest.mark.parametrize(
    ("current", "incoming"), [(False, True), (True, True), (True, False), (False, False)]
)
def test_import_cannot_accept_lastfm_terms(current: bool, incoming: bool) -> None:
    profiles = SettingsProfileService()
    source = UserSettings(lastfm_enabled=incoming, tag_names_allow_overwrite=True)
    doc = profiles.portable_document(source)
    active = UserSettings(lastfm_enabled=current, tag_names_allow_overwrite=False)
    preview = profiles.preview_document(doc, active)
    assert preview.settings.lastfm_enabled is (current and incoming)
    assert preview.settings.tag_names_allow_overwrite
    assert ("lastfm_enabled" in {change.field for change in preview.changes}) == (
        current and not incoming
    )
    if incoming and not current:
        assert len(preview.warnings) == 1
        assert "Last.fm covers were left off" in preview.warnings[0]
        assert "desktop Settings" in preview.warnings[0]
    else:
        assert not preview.warnings
