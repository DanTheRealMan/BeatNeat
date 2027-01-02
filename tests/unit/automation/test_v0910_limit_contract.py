"""A new input ceiling must be reviewed even when the operation has no scale test."""

import ast
import re
from pathlib import Path

import beatneat

# These are per-request boundaries. The outstanding whole-selection refusals are
# identified separately from pages, transactions and fixed-size comparisons.
_BOUNDARIES = {
    "A single transaction must fit its preview, verification and Undo": """
        Paths TruncatedFrameRepair LosslessConversionPreview
        FilenameRenamePreview LibraryDeletePreview UnreadableRecyclePreview
        ContentMismatchRenamePreview Mp2InMp3Preview RiffWrappedMp3Preview
        AudioRepairPreview PlexAgentFileIdsPreview JointCreditIdsPreview
        ArtistNameUnifyPreview ReleaseIdRepairPreview CreditsRepairPreview
        CommentFramesRepairPreview LoudnessPreview ApprovalDivergenceReopenPreview
        StaleFramesRewritePreview CoverOnlyPreview ApprovedContradictionsRewritePreview
        SpellingSplitsRewritePreview PlexRegroupPreview PlexRegroupExecute
        DuplicateCopiesRemovePreview PlannedBatch
    """,
    "One admitted part of a run or one comparison": """
        DuplicateExclusionsRemember DuplicateWaveforms
        ProviderRetryRun
    """,
    "Existing server-specific limits, including Sync to Plex in a separate change": """
        PlexCompare PlexMisfiled PlexCheck PlexCheckResyncPreview PlexCheckResync
        PlexFollowUpPaths PlexTrackLinks
    """,
    "Remaining direct requests needing a paged result or an exact frozen scope": """
        ReviewerDecisionList ReviewerDecisionReconcile PathsResolve SourceRecoveryReview
        UnreadableList LoudnessAudit
        CoverUpgradesList CoverUpgradesCheck JointCreditIdsAudit CoverRetriesPreview
    """,
}


def test_new_http_selection_caps_need_a_reason():
    source = Path(beatneat.__file__).parent / "automation" / "api.py"
    allowed = {name + "Request" for group in _BOUNDARIES.values() for name in group.split()}
    allowed.add("PlannedBatch")
    unexpected = []
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if not isinstance(node, ast.ClassDef) or node.name in allowed:
            continue
        for field in node.body:
            if not isinstance(field, ast.AnnAssign) or not isinstance(field.target, ast.Name):
                continue
            if field.target.id not in {"paths", "batches", "tracks", "songs", "selected_paths"}:
                continue
            if any(
                isinstance(part, ast.keyword) and part.arg == "max_length"
                for part in ast.walk(field)
            ):
                unexpected.append((node.name, field.target.id))
    assert not unexpected


def test_new_total_path_constants_need_a_reason():
    root = Path(beatneat.__file__).parent
    # These modules contain individual write and diagnostic bounds, not a
    # precedent for limiting new runs. Existing refusals are in the audit.
    # The name is part of each exception: another ceiling in the same file fails too.
    known = {
        # Transactions, atomic comparisons and partitions of a larger job.
        "MAX_ALBUM_TRACKS": "album_review plex_poster_operations",
        "_MAX_ALBUM_TRACKS": "plex_integration audio_leveling_operations",
        "MAX_BATCH_TRACKS": "plugin_host",
        "MAX_RENAME_PATHS": "content_mismatch_operations",
        "MAX_CHECK_PATHS": "plex_check_operations",
        "MAX_APPLY_TRACKS": "tool_adapters_folder_art",
        "MAX_PATHS": (
            "audio_repair_operations loudness_operations mp2_in_mp3_operations "
            "plex_regroup_operations riff_wrapped_mp3_operations "
            "stale_frames_operations unreadable_operations"
        ),
        # Diagnostic sample, evidence budget or visible details.
        "MAX_CHECKED_PATHS": "recovery_check",
        "_MAX_FOLDER_TRACKS": "hard_track_runtime",
        "MAX_SHOWN_TRACKS": "albums_controller track_menu_controller",
        # Outstanding scope limits, including work owned by other lanes.
        "MAX_COMPARED_TRACKS": "folder_art",
        "_MAX_TRACKS": "plex_integration plex_nfo_planning cover_only_runs",
        # A trial compares at most 24 selected songs. Sound bounds explicit choices
        # and Undo receipts. Plex stops if artist membership grows beyond its budget.
        "MAX_TRACKS": "browser_review/apply_preview plex_sync_form rule_trial",
        "MAX_SONGS": "album_overview",  # Comparing selected songs side by side.
        "MAX_SOUND_SONGS": "sound_requests",
        "MAX_ALBUM_SONGS": "split_album_requests",  # A cue sheet can number 99 songs, like a CD.
        "MAX_SCOPE_TRACKS": "plex_artist_scope",
        "MAX_FOLLOWUP_PATHS": "plex_followup_operations",
        "MAX_RESEARCH_PATHS": "plex_poster_operations",
        "MAX_SWEEP_TRACKS": "plex_scan_sweep_operations",
        "MAX_PENDING_PATHS": "plex_followup_repository",
    }
    ceiling = re.compile(
        r"^(_?MAX_(?!PARALLEL_)(?:[A-Z_]+_)?(?:PATHS|TRACKS|SONGS))\b.*?=\s*\d", re.M
    )
    unexpected = []
    for area in ("application", "automation", "db", "ui", "domain"):
        for path in (root / area).rglob("*.py"):
            if "migrations" in path.parts:
                continue
            rel = path.relative_to(root / area).with_suffix("").as_posix()
            for name in ceiling.findall(path.read_text(encoding="utf-8")):
                if rel not in known.get(name, "").split():
                    unexpected.append((str(path.relative_to(root)), name))
    assert not unexpected


# Count occurrences too: adding another cut under an already known name must fail.
# A recorded exception can be a known defect. See docs/developer/library-limits.md.
_ALLOWED_CUTS = {
    # Crossing this threshold switches to reading the whole library.
    ("application/artist_name_slice.py", "MAX_SLICE_FILES"): 1,
    # Explicit Sound choices or receipts, and the artist membership check above.
    ("domain/sound_requests.py", "MAX_SOUND_SONGS"): 1,
    ("application/plex_artist_scope.py", "MAX_SCOPE_TRACKS"): 1,
    # Display, detail pages, samples or diagnostic context
    ("application/activity_feed.py", "MEMBER_FACT_LIMIT"): 1,
    ("application/activity_feed.py", "[:CHANGE_TRACK_LIMIT]"): 4,
    ("application/activity_feed.py", "[:_NAMED_SONGS]"): 2,
    ("application/assistant_tools.py", "[:MAXIMUM_CONTEXT_TRACKS]"): 1,
    ("application/playlist_nightly_copies.py", "[:SONGS_NAMED]"): 1,
    ("application/recovery_attention.py", "[:_FILES_NAMED]"): 1,
    ("application/recovery_check.py", "[:MAX_CHECKED_PATHS]"): 1,
    ("automation/sidecar_settlement_operations.py", "[:16384]"): 1,
    ("domain/various_artists_splits.py", "[:SAMPLE_PATHS]"): 1,
    ("ui/albums_controller.py", "[:DETAIL_TRACK_LINES]"): 1,
    ("ui/charts.py", "[:DESCRIBED_ROWS]"): 2,
    ("ui/genres_names_board.py", "[:LOOSE_ROWS]"): 1,
    ("ui/genres_page.py", "[:SAMPLE_ROWS]"): 1,
    ("ui/home_activity.py", "[:KID_ROWS]"): 1,
    ("ui/home_workspace.py", "[:CHANGE_ROWS_READ]"): 2,
    ("ui/look_alikes_model.py", "[:_TIP_FILES]"): 1,
    ("ui/review_page.py", "[:REVIEWER_DECISION_TRACKS]"): 1,
    ("ui/review_selection_reads.py", "[:DECISION_TRACKS]"): 1,
    ("ui/tool_adapters_duplicates.py", "[:PLAYLIST_ROWS]"): 1,
    ("ui/track_menu_controller.py", "[:MAX_SHOWN_TRACKS]"): 1,
    # Existing incomplete walks or selections, still open in the audit
    ("application/backup_retention.py", "_MAX_FILE_COUNT"): 1,
    ("application/duplicate_copies.py", "[:MAX_CLUSTER_MEMBERS]"): 2,
    ("application/library_albums.py", "[:MAXIMUM_PATHS_PER_ALBUM]"): 1,
    ("application/original_names.py", "[:_MAXIMUM_FILES]"): 1,
    ("application/recovery_copy_search.py", "MAX_FILES"): 1,
    ("application/recovery_limit.py", "MAX_PROPOSED_FILE_COUNT"): 1,
    ("providers/media_server_kodi.py", "_MAX_SONGS_PER_READ"): 1,
    ("ui/backup_compare_tool.py", "MAX_ROWS"): 1,
    # A page, scheduling threshold, ordering weight or cache, with more work possible
    ("application/batch_planning.py", "MAX_REMEMBERED_REFUSALS"): 1,
    ("application/kodi_follow_up.py", "NEAR_ROWS"): 1,
    ("application/library_analytics.py", "SPAN_ROWS"): 1,
    ("application/stale_inventory.py", "_MAXIMUM_RESCAN_FILES"): 1,
    ("application/worker_reads.py", "MINIMUM_ROWS"): 1,
    ("automation/checkup_operations.py", "_WALK_PATHS"): 1,
    ("db/folded_text.py", "_REMEMBERED_NAMES"): 1,
    ("db/review_release_projection.py", "[:_RECORDINGS_PER_CHECK]"): 1,
    ("ui/look_alikes_controller.py", "_SELECTION_ORDER"): 1,
    ("ui/review_queue_controller.py", "_ASYNC_SORT_ROWS"): 1,
    ("ui/tools_checkup.py", "MANY_TRACKS"): 1,
    # Provider request, lookup budget, reply size or single release evidence
    ("application/deep_research_service.py", "[:_MAXIMUM_SIBLING_RECORDING_LEADS]"): 1,
    ("application/identification_service.py", "[:OFFICIAL_DATE_READS_PER_RECORDING]"): 1,
    ("application/kodi_library.py", "[:_COVER_FILES_LIMIT]"): 1,
    ("application/media_server_refresh.py", "_MEDIA_UPDATE_BODY_TARGET"): 1,
    ("providers/discogs_release.py", "[:_MAX_TRACKS]"): 1,
    ("providers/internet_archive.py", "[:_MAX_TRACKS]"): 1,
    ("providers/musicbrainz.py", "[:_MAXIMUM_EDITION_TRACKS]"): 1,
    ("providers/musicbrainz_artist_profile.py", "[:_BROWSE_LIMIT]"): 1,
    ("providers/musicbrainz_track_credits.py", "[:_MAX_TRACKS]"): 1,
    # Existing bounded transactions or exact comparisons, orchestration still open
    ("application/folder_rest_plan.py", "[:MAX_FILES]"): 1,
    ("application/hard_track_runtime.py", "[:_MAX_FOLDER_TRACKS]"): 1,
    ("application/lossless_conversion.py", "MAXIMUM_CANDIDATES"): 1,
    ("automation/batched_operations.py", "MAX_RESTORE_OPERATIONS"): 1,
    ("automation/batched_operations.py", "[:MAX_LISTED_VIDEO_FILES]"): 1,
    ("automation/folder_art_operations.py", "[:_SLEEVE_CHECK_TRACK_LIMIT]"): 1,
    ("automation/integrity_operations.py", "MAX_RESTORE_IDS"): 1,
    ("automation/integrity_operations.py", "[:MAX_RESTORE_IDS]"): 1,
    ("automation/joint_credit_ids.py", "[:MAX_FILES]"): 1,
    ("automation/riff_wrapped_mp3_operations.py", "[:MAX_PATHS]"): 1,
    ("automation/unreadable_operations.py", "[:MAX_PATHS]"): 1,
    ("config.py", "TAG_EDITOR_BATCH_SIZE_MAX"): 1,
    ("ui/duplicates_controller.py", "[:MAX_WAVEFORM_FILES]"): 1,
    ("ui/reviewer_decisions.py", "[:MAXIMUM_TRACKS]"): 2,
    ("ui/tag_editor_dialog.py", "[:MAX_TAG_BATCH]"): 1,
    # Separate Plex work, including existing cache sizes, pages and outstanding cuts
    ("application/plex_backup_logs.py", "[:_MAX_RECORD_CHARS]"): 2,
    ("application/plex_backup_logs.py", "[:_MAX_FILES_PER_RUN]"): 1,
    ("application/plex_followup.py", "[:MAX_PENDING_PATHS]"): 3,
    ("application/plex_integration.py", "_MAX_TRACKS"): 1,
    ("application/plex_integration.py", "_MAX_ALBUM_TRACKS"): 1,
    ("application/plex_integration.py", "_MAX_ARTIST_MEMBERSHIP"): 1,
    ("automation/plex_agent_mismatch_operations.py", "[:MAX_LISTED_FILES]"): 5,
    ("automation/plex_check_operations.py", "MAX_CHECK_PATHS"): 1,
    ("automation/plex_check_operations.py", "[:MAX_FOLDER_FILES]"): 1,
    ("automation/plex_poster_operations.py", "[:MAX_ALBUM_TRACKS]"): 2,
    ("automation/plex_poster_operations.py", "[:MAX_RESEARCH_PATHS]"): 4,
    ("automation/plex_removed_folders.py", "[:REPORTED_PATHS]"): 1,
    ("automation/plex_scan_sweep_operations.py", "MAX_SWEEP_TRACKS"): 1,
    ("automation/service.py", "[:100_000]"): 3,
    ("automation/service.py", "[:20_000]"): 2,
    ("automation/service.py", "[:_PLEX_RENAMED_REVERIFY_MAX_TRACKS]"): 1,
    ("automation/service.py", ".limit(100_001)"): 1,
    ("db/plex_followup_repository.py", "MAX_PENDING_PATHS"): 1,
    ("ui/plex_artists_tool.py", "[:CONFIRMATION_ROWS]"): 1,
    ("ui/plex_sync_controller.py", "[:MAX_PENDING_PATHS]"): 9,
    ("ui/plex_sync_controller.py", "[:ATTENTION_ACTIVITY_ROWS]"): 1,
    ("ui/plex_sync_form.py", "MAX_TRACKS"): 1,
    # Plugin report or one text document
    ("domain/plugin_outputs.py", "MAX_REPORT_ROWS"): 1,
    ("domain/track_list.py", "MAX_TRACK_LIST_TEXT"): 1,
}


_CUT = re.compile(
    r"\[\s*:\s*(?:\d[\d_]*|[A-Z_][A-Z_0-9]*)\s*\]"
    r"|\bLIMIT\s+\d[\d_]*\b|\.limit\(\s*\d[\d_]*\s*\)"
    r"|^_?[A-Z_]+(?:\s*:\s*Final(?:\[int\])?)?\s*=\s*\d[\d_]*\b",
    re.M | re.ASCII,
)


def _cuts(source):
    for match in _CUT.finditer(source):
        cut = match.group().strip()
        numbers = re.findall(r"\b\d(?:_?\d)*\b", cut)
        if "=" in cut:
            name = cut.split(":")[0].split("=")[0].strip()
            if not re.search(
                r"TRACK|SONG|CANDIDATE|FILE|PATH|SELECTION|MEMBER|ROW|RESTORE|CHOICE|SCOPE|REQUEST|RESULT|BATCH|TARGET|PROPOSAL|RECORD",
                name,
            ):
                continue
            if re.search(r"FILETIME|BYTES|MILLI|CHAR|DAYS|SECONDS|LENGTH|_MS|PIXEL|_KB", name):
                continue
            if int(numbers[-1]) >= 10000:
                yield name
        elif (numbers and int(numbers[-1]) >= 10000) or re.search(
            r"TRACK|SONG|FILE|PATH|SELECTION|MEMBER|ROW|RESTORE|CHOICE|SCOPE|BATCH|TARGET|PROPOSAL|RECORD",
            cut,
        ):
            yield "".join(cut.split())


def test_detects_sql_slices_and_differently_named_ceilings():
    assert list(_cuts("name[:MP4_MOST]\npaths[:MAX_MP4_PATHS]")) == ["[:MAX_MP4_PATHS]"]
    assert list(
        _cuts(
            "SONG_CEILING = 300_000\ntracks[:100000]\n"
            "SELECT id LIMIT 200000\nq.limit(500_000)\na[:MAX_FILES]"
        )
    ) == ["SONG_CEILING", "[:100000]", "LIMIT200000", ".limit(500_000)", "[:MAX_FILES]"]


def test_new_large_cuts_need_a_reason():
    from collections import Counter

    root = Path(beatneat.__file__).parent
    actual = Counter(
        (path.relative_to(root).as_posix(), cut)
        for path in root.rglob("*.py")
        if "migrations" not in path.parts
        for cut in _cuts(path.read_text(encoding="utf-8"))
    )
    assert not actual - Counter(_ALLOWED_CUTS)
