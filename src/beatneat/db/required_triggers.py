"""The triggers a fully migrated database must have (0.8.14).

Part of the schema's safety lives in triggers: the append-only journals' insert, update and delete
guards, the history guards of research and Review, and derived-data triggers such as
``trg_cover_facts_stale_identity`` (migration 0083; 0084 marks the row stale instead of deleting
it), which keeps every cover facts row's ``stale_at`` true to its inventory record's size and
modification time, and the change-generation triggers of migration 0084 (``trg_generation_<table>_
<insert|update|delete>``), which tell the Albums and Duplicates caches what changed. A
migration that rebuilds a table (copy, drop, rename: the way SQLite changes a ``CHECK``) drops
the table's triggers with it, silently; it must create them again.

:data:`REQUIRED_TRIGGERS` names every trigger the packaged head creates, by table.
``tests/unit/db/test_v08xaf_required_triggers.py`` builds a fully migrated database and fails
when a trigger named here is missing (a rebuild that forgot one) and when the head has a trigger
this table does not name (a new trigger: add it here, with the table it guards). In particular,
**rebuilding ``inventory_records`` must recreate ``trg_cover_facts_stale_identity``** (and
``protect_inventory_identification_history``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

_GUARD_TRIGGERS: Final[Mapping[str, frozenset[str]]] = {
    "acoustid_contribution_previews": frozenset(
        {
            "acoustid_contribution_preview_insert_guard",
            "acoustid_contribution_preview_update_guard",
            "acoustid_contribution_preview_delete_guard",
        }
    ),
    "acoustid_submission_events": frozenset(
        {
            "acoustid_submission_insert_guard",
            "acoustid_submission_update_guard",
            "acoustid_submission_delete_guard",
        }
    ),
    "album_cover_file_events": frozenset(
        {
            "album_cover_file_events_delete_guard",
            "album_cover_file_events_insert_guard",
            "album_cover_file_events_update_guard",
            "album_cover_group_intent_guard",
        }
    ),
    "album_cover_group_members": frozenset(
        {
            "album_cover_group_members_insert_guard",
            "album_cover_group_members_update_guard",
            "album_cover_group_members_delete_guard",
        }
    ),
    "album_cover_group_events": frozenset(
        {
            "album_cover_group_events_insert_guard",
            "album_cover_group_events_update_guard",
            "album_cover_group_events_delete_guard",
        }
    ),
    # 0.8.63 (migration 0161): the approvals put back after a failed Apply.
    "approval_restore_events": frozenset(
        {
            "approval_restore_events_delete_guard",
            "approval_restore_events_insert_guard",
            "approval_restore_events_update_guard",
        }
    ),
    "artist_image_events": frozenset(
        {
            "artist_image_events_delete_guard",
            "artist_image_events_insert_guard",
            "artist_image_events_sequence_guard",
            "artist_image_events_update_guard",
        }
    ),
    **{
        table: frozenset(f"{table}_{event}_guard" for event in ("insert", "delete", "update"))
        for table in (
            "rename_batches",
            "rename_batch_albums",
            "rename_batch_claims",
        )
    },
    "rename_batch_receipts": frozenset(
        {
            "rename_batch_receipts_insert_guard",
            "rename_batch_receipts_update_guard",
            "rename_batch_receipts_delete_guard",
            "rename_batch_receipts_move_guard",
        }
    ),
    "lyric_export_events": frozenset(
        {
            "lyric_export_events_insert_guard",
            "lyric_export_events_update_guard",
            "lyric_export_events_delete_guard",
        }
    ),
    "album_move_plans": frozenset(
        {
            "album_move_plans_insert_guard",
            "album_move_plans_update_guard",
            "album_move_plans_delete_guard",
        }
    ),
    "album_move_events": frozenset(
        {
            "album_move_events_insert_guard",
            "album_move_events_update_guard",
            "album_move_events_delete_guard",
        }
    ),
    "folder_rest_events": frozenset(
        {
            "folder_rest_events_insert_guard",
            "folder_rest_events_update_guard",
            "folder_rest_events_delete_guard",
        }
    ),
    "playlist_file_events": frozenset(
        {
            "playlist_file_events_delete_guard",
            "playlist_file_events_insert_guard",
            "playlist_file_events_update_guard",
        }
    ),
    "artist_name_events": frozenset(
        {
            "artist_name_events_delete_guard",
            "artist_name_events_insert_guard",
            "artist_name_events_update_guard",
        }
    ),
    "artwork_authorizations": frozenset(
        {"artwork_authorization_delete_guard", "artwork_authorization_update_guard"}
    ),
    "artwork_execution_snapshots": frozenset(
        {
            "artwork_execution_snapshot_delete_guard",
            "artwork_execution_snapshot_insert_guard",
            "artwork_execution_snapshot_update_guard",
        }
    ),
    "artwork_transaction_events": frozenset(
        {
            "artwork_event_execution_snapshot_guard",
            "artwork_event_provider_policy_guard",
            "artwork_transaction_event_delete_guard",
            "artwork_transaction_event_insert_guard",
            "artwork_transaction_event_update_guard",
            "pending_artwork_track",
            # 0.8.x (unreleased; part Z, migration 0091): compressed payloads.
            "trg_artwork_apply_unique_decision_stored",
            "trg_artwork_event_stored_payload",
            # 0.8.36 (part JX, migration 0096): every event carries its lookup columns.
            "trg_artwork_event_lookup_columns",
        }
    ),
    "audio_repair_receipts": frozenset({"trg_trim_scan_insert", "trg_trim_scan_update"}),
    "bulk_file_transaction_events": frozenset(
        {
            "bulk_file_transaction_events_delete_guard",
            "bulk_file_transaction_events_insert_guard",
            "bulk_file_transaction_events_update_guard",
            "pending_bulk_track",
        }
    ),
    "plex_nfo_events": frozenset(
        {
            "plex_nfo_events_insert_guard",
            "plex_nfo_events_sequence_guard",
            "plex_nfo_events_update_guard",
            "plex_nfo_events_delete_guard",
        }
    ),
    "candidate_evidence": frozenset({"protect_candidate_evidence_history"}),
    "companion_creation_events": frozenset(
        {
            "companion_creation_events_insert_guard",
            "companion_creation_events_update_guard",
            "companion_creation_events_delete_guard",
        }
    ),
    "cover_companion_copy_authorizations": frozenset(
        {
            "cover_companion_copy_authorizations_insert_guard",
            "cover_companion_copy_authorizations_update_guard",
            "cover_companion_copy_authorizations_delete_guard",
        }
    ),
    # 0.9.11 (migration 0204): the playlists that stay as another program saved them.
    "playlist_versions_kept": frozenset(
        {
            "playlist_versions_kept_delete_guard",
            "playlist_versions_kept_insert_guard",
            "playlist_versions_kept_update_guard",
        }
    ),
    # 0.9.10 (migration 0202): "Use this file from now on" and its Undo.
    "file_comparison_decisions": frozenset(
        {
            "file_comparison_decisions_delete_guard",
            "file_comparison_decisions_insert_guard",
            "file_comparison_decisions_update_guard",
        }
    ),
    "file_comparison_undos": frozenset(
        {
            "file_comparison_undos_delete_guard",
            "file_comparison_undos_insert_guard",
            "file_comparison_undos_update_guard",
        }
    ),
    "duplicate_recovery_events": frozenset(
        {
            "duplicate_recovery_events_delete_guard",
            "duplicate_recovery_events_insert_guard",
            "duplicate_recovery_events_update_guard",
            "removal_playlist_event_insert_guard",
        }
    ),
    "removal_playlist_checkpoints": frozenset(
        {
            "removal_playlist_checkpoint_delete_guard",
            "removal_playlist_checkpoint_insert_guard",
            "removal_playlist_checkpoint_update_guard",
        }
    ),
    "duplicate_user_data_events": frozenset(
        {
            "duplicate_user_data_events_delete_guard",
            "duplicate_user_data_events_insert_guard",
            "duplicate_user_data_events_update_guard",
        }
    ),
    # 0.8.x (unreleased, migration 0088): the rename user-data carry journal.
    "rename_user_data_events": frozenset(
        {
            "rename_user_data_events_delete_guard",
            "rename_user_data_events_insert_guard",
            "rename_user_data_events_update_guard",
        }
    ),
    # 0.8.x (unreleased, part D, migration 0089): the lossless audio repair journal.
    "audio_repair_events": frozenset(
        {
            "audio_repair_events_delete_guard",
            "audio_repair_events_insert_guard",
            "audio_repair_events_update_guard",
        }
    ),
    "file_transaction_events": frozenset(
        {
            "file_transaction_events_delete_guard",
            "file_transaction_events_insert_guard",
            "file_transaction_events_review_cleared_guard",
            "file_transaction_events_review_date_guard",
            "file_transaction_events_review_lyrics_guard",
            "file_transaction_events_review_supplemental_guard",
            "file_transaction_events_update_guard",
            "pending_file_track",
            "file_undo_parent_payload_guard",
            "trg_file_apply_single_live_decision",
            "trg_file_event_execution_snapshot_insert",
            # 0.8.x (unreleased; part Z, migration 0091): compressed payloads. 0.8.36 (part JX,
            # migration 0096): every event carries its lookup columns, and the decision rule of
            # 0091's trg_file_apply_single_live_decision_stored is the single-live trigger's.
            "trg_file_event_lookup_columns",
            "trg_file_event_stored_payload",
            # 0.8.36 (part LM, migration 0094): the CHECK's application test, moved here.
            "trg_file_event_payload_valid",
        }
    ),
    "filename_recovery_events": frozenset(
        {
            "filename_recovery_delete_guard",
            "filename_recovery_insert_guard",
            "filename_recovery_resolution_guard",
            "filename_recovery_update_guard",
        }
    ),
    "filename_rename_events": frozenset(
        {
            "filename_rename_events_delete_guard",
            "filename_rename_events_update_guard",
            "pending_rename_track",
            "filename_playlist_rename_event_insert_guard",
        }
    ),
    "filename_playlist_checkpoints": frozenset(
        {
            "filename_playlist_checkpoint_delete_guard",
            "filename_playlist_checkpoint_insert_guard",
            "filename_playlist_checkpoint_update_guard",
        }
    ),
    "fingerprints": frozenset({"protect_fingerprint_history"}),
    "lossless_conversion_playlist_checkpoints": frozenset(
        {
            "lossless_conversion_playlist_checkpoint_delete_guard",
            "lossless_conversion_playlist_checkpoint_insert_guard",
            "lossless_conversion_playlist_checkpoint_update_guard",
        }
    ),
    "format_conversion_events": frozenset(
        {
            "format_conversion_events_delete_guard",
            "format_conversion_events_insert_guard",
            "format_conversion_events_update_guard",
            "format_conversion_playlist_event_insert_guard",
        }
    ),
    "format_conversion_playlist_checkpoints": frozenset(
        {
            "format_conversion_playlist_checkpoint_delete_guard",
            "format_conversion_playlist_checkpoint_insert_guard",
            "format_conversion_playlist_checkpoint_update_guard",
        }
    ),
    "format_conversion_plans": frozenset({"format_conversion_plan_claim_guard"}),
    "audio_leveling_album_batches": frozenset(
        {
            "audio_leveling_album_batch_insert_guard",
            "audio_leveling_album_batch_update_guard",
            "audio_leveling_album_batch_delete_guard",
        }
    ),
    "audio_leveling_plans": frozenset({"audio_leveling_plan_write_guard"}),
    "full_auto_album_moves": frozenset(
        {
            "full_auto_album_move_members_guard",
            "full_auto_album_moves_delete_guard",
            "full_auto_album_moves_update_guard",
        }
    ),
    "full_auto_album_undo_claims": frozenset(
        {
            "full_auto_album_undo_claim_parent_guard",
            "full_auto_album_undo_claims_delete_guard",
            "full_auto_album_undo_claims_update_guard",
        }
    ),
    "identification_candidates": frozenset(
        {
            "protect_identification_candidate_history",
            "trg_review_release_projection_candidate_insert",
            "trg_review_release_projection_candidate_update",
            "trg_review_release_projection_candidate_delete",
        }
    ),
    "identification_runs": frozenset({"protect_identification_run_history"}),
    "inventory_path_history": frozenset(
        {"inventory_path_history_delete_guard", "inventory_path_history_update_guard"}
    ),
    # trg_cover_facts_stale_identity (0083, part AF) keeps every cover facts row current;
    # trg_inventory_fingerprint_shared_reset (0091, part Z) clears a stale stored-once flag.
    "inventory_custom_tag_values": frozenset(
        {
            "trg_saved_view_custom_insert",
            "trg_saved_view_custom_update",
            "trg_saved_view_custom_delete",
        }
    ),
    "inventory_records": frozenset(
        {
            "protect_inventory_identification_history",
            "trg_cover_facts_stale_identity",
            "trg_inventory_fingerprint_shared_reset",
            "trg_inventory_mood_invalidate",
            # 0.8.64 (migration 0170): a changed file's measurements are no longer current.
            "trg_inventory_measurement_invalidate",
            "trg_inventory_decoder_invalidate",
            "trg_review_release_projection_current_run",
        }
    ),
    "lossless_conversion_events": frozenset(
        {
            "lossless_conversion_events_delete_guard",
            "lossless_conversion_events_insert_guard",
            "lossless_conversion_events_update_guard",
            "lossless_conversion_playlist_event_insert_guard",
        }
    ),
    "mp2_container_events": frozenset(
        {
            "mp2_container_events_delete_guard",
            "mp2_container_events_insert_guard",
            "mp2_container_events_update_guard",
        }
    ),
    "mutation_journal": frozenset(
        {
            "mutation_journal_delete_guard",
            "mutation_journal_insert_guard",
            "mutation_journal_update_guard",
        }
    ),
    "music_folder_moves": frozenset(
        {"music_folder_moves_delete_guard", "music_folder_moves_update_guard"}
    ),
    "music_folder_move_songs": frozenset(
        f"music_folder_move_songs_{action}_guard" for action in ("insert", "update", "delete")
    ),
    "operation_run_items": frozenset(
        {
            "operation_run_items_delete_guard",
            "operation_run_items_insert_guard",
            "operation_run_items_update_guard",
        }
    ),
    "operation_runs": frozenset(
        {
            "operation_runs_delete_guard",
            "operation_runs_insert_guard",
            "operation_runs_update_guard",
        }
    ),
    **{
        table: frozenset(f"{table}_{action}_guard" for action in ("insert", "update", "delete"))
        for table in (
            "plex_field_locks",
            "plex_field_lock_checks",
            "playlist_additions",
            "playlist_addition_targets",
            "playlist_addition_songs",
            "playlist_addition_results",
        )
    },
    "plex_agent_match_events": frozenset(
        {
            "plex_agent_match_events_delete_guard",
            "plex_agent_match_events_insert_guard",
            "plex_agent_match_events_update_guard",
        }
    ),
    "plex_album_merge_events": frozenset(
        {
            "plex_album_merge_events_delete_guard",
            "plex_album_merge_events_insert_guard",
            "plex_album_merge_events_update_guard",
        }
    ),
    "plex_artist_repair_events": frozenset(
        {
            "plex_artist_repair_events_delete_guard",
            "plex_artist_repair_events_insert_guard",
            "plex_artist_repair_events_update_guard",
        }
    ),
    "plex_playlist_carry_events": frozenset(
        {
            "plex_playlist_carry_events_delete_guard",
            "plex_playlist_carry_events_insert_guard",
            "plex_playlist_carry_events_update_guard",
        }
    ),
    # 0.8.63 (migration 0150): the media server follow-up journal.
    "media_server_follow_up_events": frozenset(
        {
            "media_server_follow_up_events_insert_guard",
            "media_server_follow_up_events_update_guard",
            "media_server_follow_up_events_delete_guard",
        }
    ),
    # 0.8.64 (migration 0161): JRiver playlists' journaled orders.
    "media_server_playlist_snapshots": frozenset(
        {
            "media_server_playlist_snapshots_update_guard",
            "media_server_playlist_snapshots_delete_guard",
        }
    ),
    "plex_playlist_repeat_events": frozenset(
        {
            "plex_playlist_repeat_events_insert_guard",
            "plex_playlist_repeat_events_update_guard",
            "plex_playlist_repeat_events_delete_guard",
        }
    ),
    "plex_playlist_recipe_events": frozenset(
        {
            "plex_playlist_recipe_events_insert_guard",
            "plex_playlist_recipe_events_update_guard",
            "plex_playlist_recipe_events_delete_guard",
        }
    ),
    "plex_playlist_repair_events": frozenset(
        {
            "plex_playlist_repair_events_delete_guard",
            "plex_playlist_repair_events_insert_guard",
            "plex_playlist_repair_events_update_guard",
        }
    ),
    "plex_poster_repair_events": frozenset(
        {
            "plex_poster_repair_events_delete_guard",
            "plex_poster_repair_events_insert_guard",
            "plex_poster_repair_events_update_guard",
        }
    ),
    "plex_regroup_events": frozenset(
        {
            "plex_regroup_events_delete_guard",
            "plex_regroup_events_insert_guard",
            "plex_regroup_events_update_guard",
        }
    ),
    "plex_various_artists_split_events": frozenset(
        {
            "plex_various_artists_split_events_delete_guard",
            "plex_various_artists_split_events_insert_guard",
            "plex_various_artists_split_events_update_guard",
        }
    ),
    # 0.8.62 (plugins that propose, migration 0140): the plugin journal and the origins of
    # plugin proposals are append-only, and a plugin confirmation is used once.
    "plugin_candidate_origins": frozenset(
        {"trg_plugin_origin_no_delete", "trg_plugin_origin_no_update"}
    ),
    "plugin_confirmations": frozenset({"trg_plugin_confirmation_single_use"}),
    "plugin_journal": frozenset({"trg_plugin_journal_no_delete", "trg_plugin_journal_no_update"}),
    # 0.8.62 (phase 5 part 2, T0994): a dispatched plugin run's batch receipts are written once.
    "plugin_run_batches": frozenset(
        {"trg_plugin_run_batch_no_delete", "trg_plugin_run_batch_no_update"}
    ),
    "provider_lookup_attempts": frozenset({"protect_provider_lookup_attempt_history"}),
    "provider_lookup_jobs": frozenset({"protect_provider_lookup_history"}),
    "provider_results": frozenset(
        {
            "protect_provider_result_history",
            "trg_review_release_projection_update",
        }
    ),
    "research_retention_log": frozenset(
        {
            "research_retention_log_delete_guard",
            "research_retention_log_insert_guard",
            "research_retention_log_update_guard",
        }
    ),
    "review_decision_clears": frozenset(
        {
            "review_decision_clears_delete_guard",
            "review_decision_clears_insert_guard",
            "review_decision_clears_update_guard",
        }
    ),
    "review_decisions": frozenset(
        {
            "review_decisions_choices_guard",
            "review_decisions_delete_guard",
            "review_decisions_insert_date_guard",
            "review_decisions_insert_supplemental_guard",
            "review_decisions_lyrics_guard",
            "review_decisions_release_keeps_guard",
            "review_decisions_update_guard",
        }
    ),
    "review_execution_snapshots": frozenset(
        {
            "review_execution_snapshots_release_keeps_guard",
            "review_execution_snapshots_tag_editor_guard",
            "trg_review_execution_snapshot_delete",
            "trg_review_execution_snapshot_insert",
            "trg_review_execution_snapshot_update",
        }
    ),
    "reviewer_decision_events": frozenset(
        {
            "reviewer_decision_events_delete_guard",
            "reviewer_decision_events_insert_guard",
            "reviewer_decision_events_update_guard",
        }
    ),
    "reviewer_decisions": frozenset(
        {"reviewer_decisions_delete_guard", "reviewer_decisions_update_guard"}
    ),
    "standing_permissions": frozenset(
        {
            "standing_permissions_delete_guard",
            "standing_permissions_insert_guard",
            "standing_permissions_update_guard",
        }
    ),
    "riff_mp3_repair_events": frozenset(
        {
            "riff_mp3_repair_events_delete_guard",
            "riff_mp3_repair_events_insert_guard",
            "riff_mp3_repair_events_update_guard",
        }
    ),
    "tranche_job_items": frozenset(
        {"tranche_job_items_delete_guard", "tranche_job_items_update_guard"}
    ),
    "track_mood_observations": frozenset(
        {"trg_track_mood_source_insert", "trg_track_mood_source_update"}
    ),
    # 0.8.64 (migration 0170): a measurement is written only for the bytes it measured.
    "track_measurements": frozenset(
        {"trg_track_measurement_source_insert", "trg_track_measurement_source_update"}
    ),
    "measurement_decoder_evidence": frozenset(
        {"trg_decoder_source_insert", "trg_decoder_source_update"}
    ),
    "browser_apply_consents": frozenset(
        {
            "trg_browser_apply_consent_insert",
            "trg_browser_apply_consent_update",
            "trg_browser_apply_consent_delete",
        }
    ),
    "track_recognition_attempts": frozenset(
        {
            "trg_recognition_attempt_no_delete",
            "trg_recognition_attempt_no_update",
            "trg_recognition_attempt_reserve",
        }
    ),
    "track_recognition_results": frozenset(
        {
            "trg_recognition_result_no_delete",
            "trg_recognition_result_no_update",
            "trg_recognition_result_record",
        }
    ),
    "tranche_jobs": frozenset({"tranche_jobs_delete_guard", "tranche_jobs_update_guard"}),
    "pending_file_recovery": frozenset(
        {
            "pending_known_family",
            "pending_not_marked",
            "pending_no_update",
            "pending_rename_insert",
            "pending_rename_delete",
            "pending_file_insert",
            "pending_file_delete",
            "pending_artwork_insert",
            "pending_artwork_delete",
            "pending_bulk_insert",
            "pending_bulk_delete",
        }
    ),
    "waiting_change_marks": frozenset(
        {
            "waiting_change_mark_close",
            "waiting_change_mark_delete_guard",
            "waiting_change_mark_insert_guard",
            "waiting_change_mark_reopen",
            "waiting_change_mark_update_guard",
        }
    ),
    "workflow_activity_events": frozenset(
        {"workflow_activity_events_delete_guard", "workflow_activity_events_update_guard"}
    ),
}


# 0.8.15 (migration 0084): the tables whose every insert, update and delete bumps a
# change generation (``data_generations``), each with three triggers.
GENERATION_TABLES: Final = (
    "app_settings",
    "artwork_transaction_events",
    "audio_quality_profiles",
    "cover_facts",
    "identification_candidates",
    "inventory_path_history",
    "inventory_records",
    "provider_results",
    "review_decisions",
    "reviewer_decision_events",
    "reviewer_decisions",
    "scan_roots",
    # 0.8.64 (migration 0170): the ``measurements`` counter (each track's current measurement).
    "track_measurements",
)


def _with_generation_triggers(
    guards: Mapping[str, frozenset[str]],
) -> dict[str, frozenset[str]]:
    merged = {table: frozenset(names) for table, names in guards.items()}
    for table in GENERATION_TABLES:
        merged[table] = merged.get(table, frozenset()) | frozenset(
            f"trg_generation_{table}_{event}" for event in ("insert", "update", "delete")
        )
    return merged


def _with_checkup_triggers(triggers: dict[str, frozenset[str]]) -> dict[str, frozenset[str]]:
    for table, events in (
        ("inventory_records", ("insert", "update", "delete")),
        ("cover_facts", ("insert", "update", "delete")),
        ("scan_roots", ("insert", "update", "delete")),
        ("fingerprints", ("update", "delete")),
    ):
        triggers[table] = triggers.get(table, frozenset()) | frozenset(
            f"trg_checkup_{table}_{event}" for event in events
        )
    triggers["inventory_records"] |= frozenset(
        f"trg_checkup_files_{event}" for event in ("insert", "update", "delete")
    )
    return triggers


def _with_recovery_triggers(triggers: dict[str, frozenset[str]]) -> dict[str, frozenset[str]]:
    pending = set(triggers["pending_file_recovery"])
    for family, table in (
        ("album_cover", "album_cover_file_events"),
        ("artist_image", "artist_image_events"),
        ("plex_nfo", "plex_nfo_events"),
        ("sidecar_settlement", "reviewed_sidecar_settlement_events"),
    ):
        pending.update({f"pending_{family}_insert", f"pending_{family}_delete"})
        triggers[table] = triggers.get(table, frozenset()) | frozenset({f"pending_{family}_track"})
    triggers["pending_file_recovery"] = frozenset(pending)
    for prefix, table in (
        ("filename_recovery", "filename_recovery_events"),
        ("sidecar_settlement", "reviewed_sidecar_settlement_events"),
    ):
        triggers[table] = triggers.get(table, frozenset()) | frozenset(
            f"{prefix}_{action}_guard" for action in ("insert", "update", "delete")
        )
    return triggers


REQUIRED_TRIGGERS: Final[Mapping[str, frozenset[str]]] = _with_recovery_triggers(
    _with_checkup_triggers(_with_generation_triggers(_GUARD_TRIGGERS))
)


def required_trigger_names() -> frozenset[str]:
    """Every required trigger, whatever its table."""

    return frozenset(name for names in REQUIRED_TRIGGERS.values() for name in names)


__all__ = ["GENERATION_TABLES", "REQUIRED_TRIGGERS", "required_trigger_names"]
