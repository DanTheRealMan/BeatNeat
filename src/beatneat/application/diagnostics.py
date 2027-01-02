"""Read-only diagnostics for application-owned durable state."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from beatneat.application.library_version import NewerLibraryError
from beatneat.db import sqlite_library
from beatneat.db.sqlite_uri import sqlite_file_uri

DatabaseDiagnosticStatus = Literal["not_initialized", "ok", "failed"]
_SUPPORTED_SCHEMA_REVISIONS = frozenset(
    {
        "0001_phase_1_foundation",
        "0002_identification_pipeline",
        "0003_user_settings",
        "0004_review_dossiers",
        "0005_backfill_metadata_state",
        "0006_normalized_identification",
        "0007_provider_results",
        "0008_provider_lookup_attempts",
        "0009_history_delete_guards",
        "0010_legacy_fingerprint_integrity",
        "0011_leaf_history_guards",
        "0012_no_id3_metadata_backfill",
        "0013_history_anchor_guards",
        "0014_chromaprint_algorithm_2",
        "0015_normalized_provider_caches",
        "0016_mutation_journal",
        "0017_review_decision_history",
        "0018_artwork_transaction_events",
        "0019_file_transaction_events",
        "0020_file_projection_and_event_guards",
        "0021_artwork_event_guards",
        "0022_review_execution_snapshots",
        "0023_single_use_review_authority",
        "0024_artwork_execution_snapshots",
        "0025_audio_integrity_audits",
        "0026_bulk_file_transactions",
        "0027_artwork_only_authority",
        "0028_duplicate_recovery_events",
        "0029_workflow_activity_events",
        "0030_workflow_activity_transitions",
        "0031_artwork_event_schema_compatibility",
        "0032_original_album_date_authority",
        "0033_researched_credit_metadata",
        "0034_filename_rename_transactions",
        "0035_retryable_review_execution_snapshots",
        "0036_retryable_file_apply",
        "0037_recheck_file_recovery",
        "0038_repeatable_review_approval",
        "0039_plex_workflow_history",
        "0040_inventory_researched_credits",
        "0041_full_auto_workflow_history",
        "0042_library_delete_history",
        "0043_settled_recovery_resolution",
        "0044_review_filename_choice",
        "0045_backup_clear_workflow_history",
        "0046_provider_retry_fingerprint_queue",
        "0047_provider_artist_alias_graph",
        "0048_backfill_provider_artist_aliases",
        "0049_review_decision_origin",
        "0050_identification_fingerprint_reuse_index",
        "0051_provider_retry_inventory_join_index",
        "0052_candidate_release_positions",
        "0053_writer_lease",
        "0054_audio_repair_receipts",
        "0055_transaction_event_time_indexes",
        "0056_written_twin_lookup_indexes",
        "0057_artwork_recovery_roll_forward",
        "0058_lossless_conversion_events",
        "0059_duplicate_recovery_event_shape",
        "0060_duplicate_recovery_lookup_indexes",
        "0061_plex_album_merge_events",
        "0062_plex_playlist_carry_events",
        "0063_artist_name_authority",
        "0064_file_apply_decision_index",
        "0065_plex_artist_repair_events",
        "0066_reviewer_decisions",
        "0067_operation_runs",
        "0068_compact_bulk_file_events",
        "0069_research_retention_log",
        "0070_foreign_key_child_indexes",
        # 0.7.82 part A.
        "0071_tranche_jobs",
        # 0.7.85.
        "0072_inventory_header_duration",
        "0073_audio_quality_profiles",
        # 0.7.89.
        "0074_plex_repair_journals",
        # 0.7.94 (part A).
        "0075_portable_guards_indexes",
        # 0.7.95: a tranche pilot item may pass as already_as_decided.
        "0076_tranche_item_verification",
        # 0.7.96 part B: cleared fields, the Plex regroup journal, short clips.
        "0077_cleared_fields_regroup",
        # 0.7.97 part B: the MP2 conversion and Plex agent-match journals.
        "0078_mp2_conversions_agent_matches",
        # 0.7.98 part A: the duplicate user-data carry journal.
        "0079_duplicate_user_data_carries",
        # 0.7.98 part B: the unsupported audio files a scan lists (built on 0078,
        # re-chained onto part A's 0079 at the merge).
        "0080_unsupported_media_files",
        # 0.8.1: the Plex poster repair and RIFF-wrapped MP3 repair journals.
        "0081_poster_riff_repairs",
        # 0.8.4 part C: the library statistics snapshots.
        "0082_library_statistics_snapshots",
        # 0.8.14: the cover facts (the Albums view's Small cover and Mixed covers).
        "0083_cover_facts",
        # 0.8.15: change generations, stale cover facts, remembered file checks.
        "0084_change_generations",
        # 0.8.23: the chunks of a bulk tool's run (one action, one Undo).
        "0085_bulk_write_runs",
        # 0.8.x (unreleased): a tool run that left files out, in workflow History.
        "0086_tool_run_workflow_history",
        # 0.8.25 (part W): the structured "why" of a research candidate.
        "0087_candidate_why",
        # 0.8.25: the rename user-data carry journal (Plex ratings and plays follow renamed
        # files).
        "0088_rename_user_data_carries",
        # 0.8.x (unreleased, part D): the lossless audio repair journal.
        "0089_audio_repair_journal",
        # 0.8.x (unreleased, part Y): the fingerprint engine and why a file is unreadable.
        "0090_fingerprint_failures",
        # 0.8.x (unreleased, part Z): compressed stored documents, fingerprints stored once.
        "0091_compressed_documents",
        # 0.8.35 (part QB): an older database gets the schema a new one has.
        "0092_schema_converge",
        # 0.8.36 (part LM): every genre of a track in the inventory.
        "0093_inventory_genres",
        # 0.8.36 (part LM): every CHECK constraint in plain SQL.
        "0094_plain_sql_checks",
        # 0.8.36 (part DQ): the reviewed list of the duplicates re-audit's swap proposals.
        "0095_duplicate_swap_proposals",
        # 0.8.36 (part JX): the journals' lookups read their plain columns.
        "0096_journal_lookup_columns",
        # 0.8.37 (part SC): an index of the evidence that reopens an approved copy.
        "0097_evidence_reopen_index",
        # 0.8.37 (part AC2): a candidate's evidence confidence.
        "0098_candidate_evidence_confidence",
        # 0.8.37 (part AI): AI research reports, cover readings and their spend.
        "0099_ai_evidence",
        # 0.8.37 (part LA): a truncated-frame repair keeps the bytes it trimmed (always undoable).
        "0100_frame_repair_trimmed_bytes",
        # 0.8.37 (part RP): the full-decode verification's results.
        "0101_decode_verifications",
        "0102_ai_provider_choices",
        "0103_intake_inbox",
        "0104_lossy_origin",
        "0105_reviewed_lyrics",
        "0106_acoustid_contribution",
        "0107_companion_creation",
        "0108_full_auto_album_undo",
        "0109_review_release_keeps",
        "0110_format_conversion",
        "0111_audio_leveling",
        "0112_cover_companion_copies",
        "0113_tempo_key_batches",
        "0114_plex_music_nfo",
        "0115_checkup_ranges",
        "0116_tag_editor_authority",
        "0117_duplicate_exclusions",
        "0118_plex_playlist_recipes",
        "0119_artist_image_transactions",
        "0120_checkup_file_changes",
        "0121_mood_axes",
        "0122_accuracy_reports",
        "0127_custom_tag_values",
        "0129_saved_view_indexes",
        "0130_library_outside_changes",
        "0131_playlist_file_checkpoints",
        "0132_plex_playlist_repeats",
        "0133_recognition_attempts",
        "0134_filename_rename_history",
        # 0.8.61: the remembered video-track checks of Duplicates.
        "0135_video_track_checks",
        # 0.8.62: the one-use consent records of browser Apply.
        "0136_browser_apply_consent",
        # 0.8.62: covering indexes for the Review queue read.
        "0137_review_queue_indexes",
        # 0.8.62 (provisional number): plugins that propose.
        "0140_plugins",
        # 0.8.63 (above 0140): the media server follow-up journal and history copy.
        "0150_media_server_follow_up",
        # 0.8.63 (above 0150): the Genre explorer's covering indexes of its reads.
        "0160_genre_history_index",
        # 0.8.63 (above 0160): the journal of approvals put back after a failed Apply.
        "0161_approval_restore_events",
        # 0.8.64 (above 0161): the frame trim's pending receipt, the kept-original reason.
        "0165_repair_receipt_pending",
        # 0.8.64 (above 0165): each track's current mood, tempo and key measurement.
        "0170_track_measurements",
        # 0.8.64 (above 0170): JRiver playlists' journaled orders.
        "0171_media_server_playlist_snapshots",
        # 0.8.64 (above 0171): who asked a run's Pause.
        "0172_operation_run_pause_origin",
        "0173_review_choice_snapshots",
        "0174_review_spelling_index",
        "0175_unreadable_outcome_index",
        "0176_review_release_projection",
        "0177_measurement_vote",
        "0178_navidrome_follow_up",
        "0179_playlist_file_events",
        "0180_album_cover_file_events",
        "0181_pending_file_recovery",
        "0182_ai_app_access",
        "0183_measurement_decoder_evidence",
        "0184_reviewed_sidecar_settlement",
        "0185_provider_read_indexes",
        "0186_album_cover_groups",
        "0187_usual_tempo",
        "0188_audio_trim_findings",
        "0189_folder_rest_events",
        "0190_m3u_previews",
        "0191_file_comparisons",
        "0192_lyric_exports",
        "0193_rename_batches",
        "0194_move_journal",
        "0195_rename_move_receipts",
        "0196_navidrome_album_moves",
        "0197_decode_generation",
        "0198_research_summary_kind",
        "0199_cover_facts_matroska_reread",
        "0201_conversion_settled_later",
        "0202_file_comparison_decisions",
        "0203_proven_flac_decodes",
        "0204_playlist_versions_kept",
        "0205_long_playlist_files",
        "0206_plex_field_locks",
        "0209_moved_music_folders",
        "0210_inbox",
        "0212_playlist_additions",
        "0213_duplicate_entries",
    }
)


def newer_library(rows: list[tuple[str]]) -> NewerLibraryError | None:
    """Recognize a later numbered Alembic revision, never a broken or ambiguous stamp."""
    if len(rows) != 1 or not isinstance(revision := rows[0][0], str):
        return None
    if revision in _SUPPORTED_SCHEMA_REVISIONS:
        return None
    match = re.fullmatch(r"([0-9]{4})_[A-Za-z0-9][A-Za-z0-9_]{0,122}", revision)
    if match is None:
        return None
    stored = int(match[1])
    packaged = int(max(_SUPPORTED_SCHEMA_REVISIONS)[:4])
    return NewerLibraryError(stored, packaged) if stored > packaged else None


@dataclass(frozen=True, slots=True)
class DatabaseDiagnostics:
    """Sanitized database health information safe for display and support output."""

    status: DatabaseDiagnosticStatus
    schema_revision: str | None = None
    missing_database_triggers: tuple[str, ...] = ()
    newer_library: bool = False

    @property
    def healthy(self) -> bool:
        """Return whether the database is absent or passes its integrity check."""
        return self.status != "failed"


def inspect_application_database(
    database_path: Path, *, cancelled: Callable[[], bool] | None = None
) -> DatabaseDiagnostics:
    """Inspect an existing SQLite database without creating or migrating application state.

    ``cancelled`` (0.9.13) is asked while SQLite reads the file. True ends the check, and its
    status is ``failed`` then."""
    if not database_path.is_file():
        return DatabaseDiagnostics(status="not_initialized")

    try:
        with (
            _diagnostic_database_uri(database_path) as database_uri,
            closing(
                sqlite_library.connect(
                    database_uri,
                    uri=True,
                    timeout=1.0,
                    library_folder=database_path.parent,
                )
            ) as connection,
        ):
            if cancelled is not None:
                ended = cancelled
                connection.set_progress_handler(lambda: int(ended()), 10_000)
            integrity_rows = connection.execute("PRAGMA quick_check").fetchall()
            if integrity_rows != [("ok",)]:
                return DatabaseDiagnostics(status="failed")
            try:
                revision_rows = connection.execute(
                    "SELECT version_num FROM alembic_version"
                ).fetchall()
                triggers = _diagnostic_trigger_findings(connection, revision_rows)
            except sqlite_library.database_error_types():
                return DatabaseDiagnostics(status="failed")
    except sqlite_library.database_error_types(OSError):
        return DatabaseDiagnostics(status="failed")

    if len(revision_rows) != 1 or not isinstance(revision_rows[0][0], str):
        return DatabaseDiagnostics(status="failed")
    revision = revision_rows[0][0]
    if (
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", revision) is None
        or revision not in _SUPPORTED_SCHEMA_REVISIONS
    ):
        return DatabaseDiagnostics(
            status="failed", newer_library=newer_library(revision_rows) is not None
        )
    return DatabaseDiagnostics(
        status="ok", schema_revision=revision, missing_database_triggers=triggers
    )


def _diagnostic_trigger_findings(
    connection: Any,
    revision_rows: list[tuple[str]],
) -> tuple[str, ...]:
    from importlib import resources

    from alembic.script import ScriptDirectory

    from beatneat.db.trigger_health import TRIGGER_QUERY, missing_triggers

    # Older installed schemas legitimately have fewer triggers than the packaged head.
    head = ScriptDirectory(str(resources.files("beatneat.db.migrations"))).get_current_head()
    if revision_rows != [(head,)]:
        return ()
    return tuple(sorted(missing_triggers(connection.execute(TRIGGER_QUERY))))


@contextmanager
def _diagnostic_database_uri(database_path: Path) -> Iterator[str]:
    """Yield a sidecar-safe URI that includes committed live-WAL state.

    0.7.83: the path is made absolute without ``resolve()``, which on Windows turns a mapped
    network drive into its UNC path; either form now gives a URI SQLite opens
    (``db/sqlite_uri.py``).
    """
    resolved = Path(os.path.abspath(database_path))
    wal_path = resolved.with_name(resolved.name + "-wal")
    if not wal_path.is_file() or wal_path.stat().st_size == 0:
        yield sqlite_file_uri(resolved, mode="ro", immutable="1")
        return

    for _attempt in range(3):
        try:
            before = (_file_identity(resolved), _file_identity(wal_path))
            with tempfile.TemporaryDirectory(prefix="beatneat-diagnostics-") as directory:
                snapshot_path = Path(directory) / resolved.name
                shutil.copyfile(resolved, snapshot_path)
                shutil.copyfile(wal_path, snapshot_path.with_name(snapshot_path.name + "-wal"))
                after = (_file_identity(resolved), _file_identity(wal_path))
                if before != after:
                    continue
                yield sqlite_file_uri(snapshot_path, mode="ro")
                return
        except OSError:
            continue
    raise OSError("Database changed while creating a diagnostic snapshot.")


def _file_identity(path: Path) -> tuple[int, int, int, int]:
    identity = path.stat()
    return (
        identity.st_dev,
        identity.st_ino,
        identity.st_size,
        identity.st_mtime_ns,
    )


def read_schema_revision(database_path: Path) -> tuple[str, str | None]:
    """``("ready", revision)`` from a read-only connection to a live database (0.7.54).

    Never copies the database and never waits for a writer: in WAL mode a reader sees the last
    committed state at once. ``("not_initialized", None)`` when there is no database file, and
    ``("failed", None)`` when the revision is unreadable or unsupported.
    """

    if not database_path.is_file():
        return "not_initialized", None
    uri = sqlite_file_uri(os.path.abspath(database_path), mode="ro")
    try:
        with closing(sqlite_library.connect(uri, uri=True, timeout=1.0)) as connection:
            connection.execute("PRAGMA query_only = ON")
            rows = connection.execute("SELECT version_num FROM alembic_version").fetchall()
    except sqlite_library.database_error_types(OSError):
        return "failed", None
    if len(rows) != 1 or not isinstance(rows[0][0], str):
        return "failed", None
    revision = rows[0][0]
    if revision not in _SUPPORTED_SCHEMA_REVISIONS:
        return "failed", None
    return "ready", revision


def live_database_quick_check(database_path: Path) -> str:
    """``PRAGMA quick_check`` on a live database through a read-only connection (0.7.54).

    ``"ok"``, ``"failed"`` or ``"not_initialized"``. Unlike ``inspect_application_database``
    (used by ``doctor``, which may run while no process holds the database and therefore reads
    a snapshot copy so it creates no sidecar files), this is for a server that holds the
    database open itself: no copy is made.
    """

    return _live_database_integrity_check(database_path, full=False)


def live_database_full_check(database_path: Path) -> str:
    """Run SQLite's full integrity check on the live database through a reader."""
    return _live_database_integrity_check(database_path, full=True)


def _live_database_integrity_check(database_path: Path, *, full: bool) -> str:
    if not database_path.is_file():
        return "not_initialized"
    uri = sqlite_file_uri(os.path.abspath(database_path), mode="ro")
    try:
        with closing(sqlite_library.connect(uri, uri=True, timeout=5.0)) as connection:
            connection.execute("PRAGMA query_only = ON")
            if full:
                from beatneat.db.engine import register_sqlite_validation_functions

                register_sqlite_validation_functions(connection)
                rows = connection.execute("PRAGMA integrity_check").fetchall()
            else:
                rows = connection.execute("PRAGMA quick_check").fetchall()
    except sqlite_library.database_error_types(OSError):
        return "failed"
    return "ok" if rows == [("ok",)] else "failed"
