"""Every place BeatNeat keeps a file or folder path, and what a moved music folder does to it.

``application/moved_folder_takeover`` takes a music folder over at its new place. It changes only
the library database, so each table and setting that may hold a path needs one decision:

* **moves**: it says where a song or folder *is*, so it is rewritten to the new place;
* **history**: it says where something *was*. Journals stay as they were written, many of them are
  sealed by digests and guards. What reads them asks ``db/moved_places`` for the place of today;
* **again**: a preview, a refusal or a finding that BeatNeat makes again at the new place;
* **elsewhere**: a path of another program, of a plugin or of BeatNeat's own files. The person is
  told what to change there.

``tests/unit/db/test_path_decisions.py`` reads the current database and the settings and fails for
every text column, setting or saved row without a decision. Add yours in the list below.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final, Literal, get_args

type PathDecision = Literal["moves", "history", "again", "elsewhere", "none"]

# table: decision(columns) ... A column with a path has a decision, all other text is ``none``.
_TABLES: Final = """
accuracy_reports: history(document) none(id created_at model)
acoustid_contribution_previews: none(confirmation_id plan_digest payload_digest decision_id
    recording_id)
acoustid_submission_events: none(confirmation_id event)
ai_cover_readings: none(image_sha256 provider model prompt_version status document error run_id
    created_at)
ai_evidence_spend: none(feature provider model run_id month recorded_at)
ai_research_reports: none(track_key provider model prompt_version status dossier document error
    run_id created_at)
album_cover_file_events: history(target_key plan_document details_document) none(operation_id
    phase)
album_cover_group_events: none(confirmation_id group_id phase)
album_cover_group_members: history(target_key) none(confirmation_id operation_id)
album_move_events: history(details) none(operation_id phase)
album_move_plans: history(album_key plan_document) none(operation_id kind parent_operation_id
    run_id plan_digest)
alembic_version: none(version_num)
app_settings: moves(value) none(key)
approval_restore_events: history(source_path payload_document) none(restore_id event_type
    run_id)
artist_image_events: history(target_key plan_document details_document) none(operation_id phase)
artist_name_authority: none(spelling_key canonical_name source musicbrainz_artist_id plex_guid
    note operation_id)
artist_name_events: history(payload_document) none(operation_id operation_kind event_type
    subject)
artwork_authorizations: history(source_path) none(id candidate_id)
artwork_execution_snapshots: history(source_path snapshot_document) none(decision_id
    candidate_id)
artwork_transaction_events: history(payload_document payload_compressed) none(operation_id
    parent_operation_id transaction_kind event_type review_decision_id before_sha256)
audio_leveling_album_batches: none(album_id run_id operation_ids state)
audio_leveling_measurements: history(source_path) none(run_id measurement_document)
audio_leveling_plans: again(plan_document) none(confirmation_id claimed_run)
audio_quality_profiles: moves(path normalized_path) none(analysis_version status
    profile_document analysed_at)
audio_repair_events: history(source_path payload_document) none(repair_id event_type run_id)
audio_repair_receipts: history(path backup_path) none(operation_id repair_kind before_sha256
    after_sha256 created_at undone_at removed_data state)
audio_trim_findings: moves(path normalized_path copy_path copy_normalized_path)
    none(start_reason end_reason confidence offer audio_identity evidence_document state
    found_at state_changed_at)
audio_trim_scans: moves(normalized_path) none(state edges_document exact_document scanned_at)
batch_refusal_memory: again(item detail_document) none(operation code identity message
    first_seen last_seen)
browser_apply_consents: history(records_json) none(run_id origin identity settings_sha256
    plan_sha256 dispatched_at continued_by)
bulk_file_transaction_events: history(payload_document) none(operation_id parent_operation_id
    transaction_kind event_type)
bulk_write_runs: none(run_id chunk_operation_id provider created_at)
candidate_evidence: none(candidate_id source kind summary source_url)
companion_creation_events: history(plan_document details_document) none(operation_id
    parent_operation_id event_type)
cover_companion_copy_authorizations: history(parent_source plan_document) none(id
    parent_decision_id parent_operation_id)
cover_facts: none(status mime_type sha256 fingerprint source read_at stale_at)
data_generations: none(name)
decode_verifications: moves(path normalized_path) none(verify_version status rules
    measurement_document findings_document verified_at)
duplicate_exclusions: moves(first_key second_key first_path second_path) none(id entry_id
    first_sha256 second_sha256 remembered_at)
duplicate_recovery_events: history(payload_document) none(operation_id transaction_kind
    event_type)
duplicate_swap_proposals: again(document) none(proposal_key verdict state authority_digest
    proposed_at decided_at applied_at apply_run_id note)
duplicate_user_data_events: history(target_path payload_document) none(carry_id event_type
    run_id)
evidence_confidence_models: none(id name status based_on previous_id document metrics created_at
    applied_at operation_id undone_at)
file_check_memory: moves(normalized_path) none(check_kind result checked_at)
file_comparison_decisions: history(path) none(run_id sha256 earlier_sha256 earlier_source
    earlier_audio_sha256 earlier_outcome)
file_comparison_retries: none(run_id cause)
file_comparison_undos: none(undo_id)
file_comparisons: moves(path_key) none(sha256 source audio_sha256 outcome last_problem
    observed_sha256)
file_transaction_events: history(payload_document payload_compressed) none(operation_id
    parent_operation_id transaction_kind event_type manifest_decision_id before_sha256)
filename_playlist_checkpoints: history(evidence_document) none(operation_id phase)
filename_recovery_events: history(evidence_document) none(operation_id phase)
filename_rename_events: history(payload_document) none(operation_id parent_operation_id
    transaction_kind event_type)
fingerprints: none(algorithm algorithm_version fingerprint_payload fingerprint_digest)
folder_rest_events: history(plan_document details_document) none(operation_id
    parent_operation_id phase)
format_conversion_events: history(source_path payload_document) none(conversion_id event_type
    run_id)
format_conversion_plans: again(plan_document) none(confirmation_id claimed_run)
format_conversion_playlist_checkpoints: history(evidence_document) none(conversion_id phase)
full_auto_album_moves: history(moves) none(group_id run_id confirmation_id)
full_auto_album_undo_claims: none(group_id operation_run_id)
identification_candidates: history(why_json) none(id provider provider_recording_id
    provider_release_id title artist album release_group_id release_date original_release_date
    edition source_url status query_summary identification_run_id recording_confidence_band
    release_confidence_band genre composer producer publisher album_artist
    evidence_confidence_json)
identification_runs: none(id resolver_version scoring_policy_version status final_disposition
    summary settled_values_json summary_kind)
inbox_arrivals: moves(path_key path library_path) none(step state reason run_id)
inbox_folders: moves(path_key path own asked)
standing_permissions: history(choices) none(owner_kind owner_key action confirmation_id reason)
playlist_additions: history(playlist plan) none(operation_id undo_of program digest run_id)
playlist_addition_targets: history(identity playlist_id) none(operation_id)
playlist_addition_songs: history(item_id) none(operation_id entry_id)
playlist_addition_results: history(playlist_id outcome) none(operation_id)
intake_entries: moves(normalized_path library_path) none(verdict)
inventory_custom_tag_values: moves(normalized_path) none(document)
inventory_path_history: history(path normalized_path) none(reason operation_id)
inventory_records: moves(path normalized_path) none(filename status error_message title artist
    album_artist album date genre metadata_state fingerprint_state fingerprint
    identification_state review_state unresolved_reason provider_lookup_state
    current_identification_run_id recording_confidence_band release_confidence_band
    audio_integrity_state audio_integrity_summary audio_integrity_findings
    audio_integrity_version composer producer publisher fingerprint_failure_kind genres
    playlist_musical_key playlist_moods)
library_checkup_changed_files:
library_checkup_file_clock: none(changed_at checked_at)
library_checkup_generations: none(tool)
library_checkup_ranges: none(tool)
library_statistics_snapshots: history(payload_document) none(taken_at local_date trigger_kind)
lossless_conversion_events: history(source_path payload_document) none(operation_id event_type)
lossless_conversion_playlist_checkpoints: history(evidence_document) none(operation_id phase)
lossy_origin_results: moves(normalized_path) none(analysis_version sensitivity verdict
    confidence evidence profile_document)
lyric_export_events: history(owner_path library_root backup_root stage_path target_path)
    none(operation_id phase owner_hash digest device inode rename_id)
measurement_decoder_evidence: none(kind windows_json failure_kind)
media_server_follow_up_events: history(payload_document) none(follow_up_id event_type run_id
    server_scope)
media_server_history_copies: none(copy_id server server_scope status library_identity)
media_server_history_entries: moves(path_key local_path) elsewhere(server_path) none(copy_id
    entry_key)
media_server_playlist_snapshots: elsewhere(keys_document) none(snapshot_id follow_up_id
    server_scope playlist_name keys_sha256)
mp2_container_events: history(source_path payload_document) none(conversion_id event_type
    run_id)
music_folder_move_songs: history(old_path old_key new_path new_key before_document) none(sha256
    outcome proof reason)
music_folder_moves: history(old_root new_root old_key new_key document) none(move_id state
    created_at compared_at taken_at undone_at)
mutation_journal: history(manifest_document) none(manifest_id decision_id status
    cancellation_reason)
navidrome_scan_state: none(server_scope starting_positions covered_positions proof_kind problem)
operation_run_items: history(item detail_document) none(run_id state stage outcome updated_at)
operation_runs: history(arguments_document progress_document result_document error_document
    segments_document) none(run_id operation lane status transport control owner stop_reason
    submitted_at started_at finished_at updated_at pause_origin)
pending_file_recovery: elsewhere(volume) none(family operation_id)
playlist_file_events: history(target_key plan_document details_document) none(operation_id
    phase)
playlist_versions_kept: history(path backup_path) none(operation_id)
plex_agent_match_events: history(payload_document) none(fix_id event_type run_id
    artist_rating_key)
plex_album_merge_events: history(payload_document) none(operation_id event_type group_id)
plex_artist_repair_events: history(payload_document) none(operation_id event_type
    artist_rating_key)
plex_field_lock_checks: none(phase value)
plex_field_locks: none(operation_id owner server library kind item identity field before_value
    wanted_value)
plex_m3u_previews: again(report_document) none(source_key preview_id)
plex_nfo_events: history(target_key plan_document details_document) none(operation_id phase)
plex_playlist_carry_events: history(source_path successor_path payload_document) none(carry_id
    event_type playlist_key)
plex_playlist_previews: none(recipe_id confirmation_id)
plex_playlist_recipe_events: history(payload_document) none(edit_id event_type run_id
    server_scope)
plex_playlist_recipes: none(recipe_id name name_key recipe_document)
plex_playlist_repair_events: history(payload_document) none(edit_id event_type run_id
    playlist_key)
plex_playlist_repeat_confirmations: none(kind server_scope playlist_key confirmation_id)
plex_playlist_repeat_events: history(payload_document) none(edit_id event_type run_id
    server_scope)
plex_poster_repair_events: history(payload_document) none(repair_id event_type run_id
    album_rating_key)
plex_regroup_events: history(payload_document) none(regroup_id event_type run_id album_key)
plex_various_artists_split_events: history(path payload_document) none(repair_id event_type
    run_id)
plugin_candidate_origins: none(candidate_id plugin_id plugin_version package_sha256 run_id
    contribution fields_json)
plugin_confirmations: none(confirmation_id plugin_id operation binding_sha256)
plugin_evidence: none(plugin_id plugin_version package_sha256 run_id contribution field summary
    source_url)
plugin_journal: history(details_json) none(plugin_id plugin_version event origin
    confirmation_id)
plugin_run_batches: history(receipt_json) none(run_id plugin_id)
plugin_store: elsewhere(value_json) none(plugin_id key)
plugins: elsewhere(install_path manifest_json grants_json) none(id name version origin state
    state_reason approval package_sha256 author_key_id limits_json reviewed_json files_sha256)
provider_artist_aliases: none(provider provider_artist_id normalized_alias alias)
provider_cache_entries: moves(cache_key) again(payload) none(provider)
provider_lookup_attempts: none(id identification_run_id provider_lookup_job_id status error)
provider_lookup_jobs: none(id provider lookup_kind lookup_key request_summary status lease_owner
    last_error)
provider_results: none(id identification_run_id provider_lookup_job_id provider result_kind
    external_id payload)
removal_playlist_checkpoints: history(evidence_document) none(operation_id)
rename_batch_albums: again(document) none(preview_id)
rename_batch_claims: none(preview_id confirmation run_id)
rename_batch_receipts: none(preview_id operation_id route reason reviewed_plan_id
    execution_plan_id)
rename_batches: again(normal copies header) none(preview_id)
rename_user_data_events: history(source_path payload_document) none(carry_id event_type run_id)
research_retention_log: none(run_id action plan_id)
review_decision_clears: none(decision_id fields_document)
review_decisions: history(path) none(id batch_id candidate_id decision reason provider
    provider_recording_id provider_release_id proposed_title proposed_artist proposed_album
    proposed_date proposed_genre proposed_composer proposed_producer proposed_publisher origin
    proposed_lyrics kept_release_values_json review_choices_json)
review_execution_snapshots: history(source_path manifest_document) none(manifest_id decision_id
    candidate_id)
review_release_projections: none(provider_result_id release_id payload_digest document)
review_spelling_rules: none(rules_stamp)
reviewed_sidecar_settlement_events: history(target_key plan_document details_document)
    none(operation_id family parent_operation_id phase)
reviewer_decision_events: history(details) none(decision_id event reason message)
reviewer_decisions: history(path document) none(id kind release_id recording_id note
    fingerprint_algorithm fingerprint_digest supersedes_id)
riff_mp3_repair_events: history(source_path payload_document) none(repair_id event_type run_id)
saved_view_custom_generation:
scan_jobs: history(scope_snapshot) none(id status last_error)
scan_roots: moves(path normalized_path) none(last_error)
tempo_key_batch_tracks: history(path normalized_path) none(run_id outcome measurement_document)
tempo_key_batches: none(run_id)
track_measurements: none(kind outcome initial_key run_id measured_at retained_initial_key)
track_mood_observations: none(sha256 review_id profile energy_band valence_band mood
    confirmed_energy confirmed_valence)
track_recognition_attempts: history(source_path) none(source_sha256 clip_sha256 provider
    currency terms_version quote_source quote_date)
track_recognition_results: none(state title artist)
tranche_job_items: history(path current_path decision_document detail_document) none(tranche_id
    decision state outcome verification unwritten_check frozen_sha256 updated_at)
tranche_jobs: history(settings_document steps_document receipt_document error_document)
    none(tranche_id name status step document_sha256 stop_reason created_at updated_at
    finished_at)
unsupported_media_files: moves(path normalized_path) none(suffix content status first_seen_at
    last_seen_at scan_job_id)
waiting_change_marks: history(evidence_document) none(family operation_id phase)
workflow_activity_events: history(source_path message) none(operation_id operation_kind
    event_type)
writer_leases: none(holder kind acquired_at heartbeat_at)
"""

_GROUP = re.compile(r"(\w+)\(([^)]*)\)")


def _read(text: str) -> dict[str, dict[str, PathDecision]]:
    tables: dict[str, dict[str, PathDecision]] = {}
    for line in re.sub(r"\n +", " ", text.strip()).splitlines():
        table, _, groups = line.partition(":")
        columns: dict[str, PathDecision] = {}
        for decision, names in _GROUP.findall(groups):
            if decision not in get_args(PathDecision.__value__):
                raise ValueError(f"Unknown decision {decision} for {table}.")
            columns.update(dict.fromkeys(names.split(), decision))
        if table in tables:
            raise ValueError(f"{table} has two lines.")
        tables[table] = columns
    return tables


TABLE_PATHS: Final[Mapping[str, Mapping[str, PathDecision]]] = _read(_TABLES)

# The settings (``config.UserSettings``) that name a file or folder on this computer. Each one
# below the moved folder follows it, also inside a list. ``elsewhere``: the other program's own
# name of a folder, which only the person can know.
SETTING_PATHS: Final[Mapping[str, PathDecision]] = {
    **dict.fromkeys(
        (
            "default_library_location",
            "fingerprint_skip_folders",
            "backup_directory",
            "secondary_recovery_directory",
            "duplicate_copies_location_priority",
            "duplicate_copies_analysis_skip_folders",
            "trusted_tag_folders",
            "intake_folders",
            "intake_playlist_folder",
            "backup_compare_mirror_roots",
            "genre_restore_mirror_roots",
            "sound_new_songs_folder",
            "plex_windows_root",
            "media_server_jellyfin.mappings.local_root",
            "media_server_emby.mappings.local_root",
            "media_server_navidrome.mappings.local_root",
            "media_server_lidarr.mappings.local_root",
            "media_server_jriver.mappings.local_root",
            "media_server_kodi.mappings.local_root",
        ),
        "moves",
    ),
    **dict.fromkeys(
        (
            # Programs, keys and other files that are no part of a music folder.
            "fingerprint_executable",
            "ffmpeg_executable",
            "automation_token_file",
            "automation_playback_token_file",
            "plex_database_folder",
            "mood_model_directory",
            "plugin_folder",
            # The same folders as another program names them.
            "plex_server_root",
            "media_server_jellyfin.mappings.server_root",
            "media_server_emby.mappings.server_root",
            "media_server_navidrome.mappings.server_folder",
            "media_server_lidarr.mappings.server_root",
            "media_server_jriver.mappings.server_root",
            "media_server_kodi.mappings.server_root",
            "media_server_kodi.playlist_folder",
        ),
        "elsewhere",
    ),
}
# The other settings that hold text. None is a path.
_WITHOUT_PATHS: Final = """
    accuracy_report_time acoustid_credential_ref ai_cover_reading_model
    ai_cover_reading_ollama_model ai_evidence_lm_studio_url ai_evidence_ollama_url
    ai_research_report_model ai_research_report_ollama_model
    album_choice_charity_ensemble_names album_choice_date_source_order
    artist_name_preferred_spellings artist_names_alphabet_languages
    artist_names_alphabet_scripts artwork_discogs_single_countries
    artwork_storefront_country assistant_endpoint_url assistant_model
    brave_search_credential_ref content_speech_model credit_model_composer_names
    discogs_credential_ref duplicate_copies_quality_codec_equivalence
    duplicate_copies_quality_factors fanarttv_credential_ref genre_content_labels
    genre_descriptor_values genre_merges genres_over_time_plays_account
    media_server_lidarr.playlist_user_id media_server_jellyfin.playlist_user_id
    media_server_emby.playlist_user_id
    github_credential_ref home_fpcalc_minimum_version intake_check_time intake_playlist
    intake_playlist_programs jriver_own_fields junk_genres lastfm_credential_ref
    library_checkup_deep_schedule
    library_container_folders library_manifest_check_time media_server_emby.url
    media_server_jellyfin.url media_server_jriver.url media_server_kodi.name
    media_server_kodi.url media_server_kodi.username media_server_lidarr.url
    media_server_navidrome.url media_server_navidrome.username
    media_server_trusted_certificates.approved_at media_server_trusted_certificates.names
    media_server_trusted_certificates.not_after media_server_trusted_certificates.not_before
    media_server_trusted_certificates.sha256 media_server_trusted_certificates.subject
    media_server_trusted_certificates.url musicbrainz_mirror_url naming_template
    overnight_measure_end overnight_measure_start plex_credential_ref plex_library_key
    plex_server_url plex_various_artists_convention_albums
    representative_cover_keyword_overrides representative_cover_kinds sound_new_songs_recipe
    tag_editor_custom_fields theaudiodb_credential_ref
"""
SETTINGS_WITHOUT_PATHS: Final = frozenset(_WITHOUT_PATHS.split())

# The rows of ``app_settings`` by the start of their key.
SAVED_ROW_PATHS: Final[Mapping[str, PathDecision]] = {
    **dict.fromkeys(
        (
            "user-settings-v1",
            "named-profile-v1:",
            "saved-view-v1:",
            "library-scan-coverage-v1",
            "library-processing-checkpoint-v1",
            "reviewed-cover-retries-v1",
            "plex-followup-",
            "plex-attention-",
            "plex-prepare-v1",
            "sound-new-songs-state",
        ),
        "moves",
    ),
    **dict.fromkeys(
        (
            "review.run.",
            "review.tags.",
            # A tick remembers the journal's copy, never permission to renew at a new path.
            "playlist-copies",
            "playlist-catch-up-receipts-v1",
            "kodi_playlist_swap:",
        ),
        "history",
    ),
    **dict.fromkeys(
        ("library-checkup-v1-", "ui-tool-audits-v1", "sound-copies-look", "ui-list:"), "again"
    ),
    # Keys include the folder or song. Only live paths follow a move. Receipts,
    # recovery files and the identity of another program's playlist stay put.
    "inbox.song.": "moves",
    "inbox.clock.": "moves",
    "inbox.playlist.": "elsewhere",
    "recovery_usage:": "elsewhere",
}
# The modules that keep a row there. A new one belongs in this list after a look at its row.
_MODULES: Final = """
    application/ai_app_access.py application/album_rules_version.py
    application/backup_retention.py application/data_move_start.py
    application/interrupted_restores.py application/kodi_playlist_recovery.py
    application/lookup_consent.py application/named_settings_profiles.py
    application/playlist_catch_up.py application/playlist_copy_state.py
    application/recovery_ledger.py
    application/review_tag_history.py application/saved_cover_marks.py
    application/server_checks.py application/sound_estimate.py application/sound_recipes.py
    automation/inbox_answer.py automation/inbox_run.py automation/playback_server.py
    automation/plex_scan_sweep_operations.py
    automation/sound_copies_update.py automation/sound_new_songs.py
    db/album_move_confirmations.py db/artist_alphabet.py db/conductor_research.py
    db/format_conversion_repository.py db/full_auto_runs.py db/inbox_repository.py
    db/library_checkup_repository.py
    db/library_coverage_repository.py db/library_processing_checkpoint_repository.py
    db/new_song_repository.py db/plex_followup_repository.py db/plex_preparation.py
    db/recording_notice.py db/review_runs.py db/reviewed_cover_retry_repository.py
    db/saved_view_repository.py db/settings_repository.py db/ui_state_repository.py
    ui/list_layout_store.py
"""
SAVED_ROW_MODULES: Final = frozenset(_MODULES.split())


def saved_row_decision(key: str) -> PathDecision:
    """What happens to one row of ``app_settings``."""

    return next(
        (decision for start, decision in SAVED_ROW_PATHS.items() if key.startswith(start)), "none"
    )


__all__ = [
    "SAVED_ROW_MODULES",
    "SAVED_ROW_PATHS",
    "SETTINGS_WITHOUT_PATHS",
    "SETTING_PATHS",
    "TABLE_PATHS",
    "PathDecision",
    "saved_row_decision",
]
