# Scanning, inventory and paths

**[Developer reference](../developer-reference.md)** · Next: [Audio formats, conversions and repairs](audio-formats-conversions-and-repairs.md)

Discovery walks explicit roots and selections iteratively (`filesystem/discovery.py`),
`application/scan_service.py` inspects tags and audio facts, and `inventory_records` holds the
current projection that every paged view reads. Paths are compared by path keys, never resolved.

<details>
<summary><strong>Hidden and staging files</strong></summary>

A name that starts with "." is hidden on a Linux NAS shared over SMB and from Plex, and every
staging or temporary copy BeatNeat writes beside media starts with "." too. Such files never
join the Library.

- `audio.media.is_hidden_or_staging_name(name)` (a leading "." or a match of
  `_STAGING_MEDIA_NAME`) and `is_library_media_path` decide what discovery yields.
  `is_supported_media_path` does not apply this rule; the transaction services keep using it.
- `InventoryRepository.reconcile_completed_scan_scope` retires inventory rows of such files with
  the reason `HIDDEN_OR_STAGING_FILE_REASON`.
- The `include_unavailable=False` inventory filter and `list_pending_fingerprint_paths` skip a
  hidden file name.
- `LibraryProcessingService.process` skips such paths before `_process_selected` and reports them
  as `skipped_hidden_or_staging`.

</details>

<details>
<summary><strong>Stale inventory rows</strong></summary>

Library processing and Full Auto rescan a row that does not describe its file any more before
using it. `application/stale_inventory.py`:

- `inventory_row_is_stale(record)`: the path is a present regular file whose size or mtime differs
  from the row, and the row is not `unavailable`.
- `recovery_holds(session_factory)`: the normalized affected paths of recovery-attention items that
  are not plain ambiguous `RECOVERY_REQUIRED`. Such paths are not rescanned.
- `refresh_stale_inventory`: a selected-files `ScanService` scan of the stale rows not held.
- `LibraryProcessingService.process` reads the records once, refreshes them and passes them to
  `_process_selected(records=...)`; results `stale_inventory_rescanned` and
  `stale_inventory_held_for_recovery`.
- `execute_full_auto` refreshes before the source-health preflight (event
  `stale_inventory_rescanned`, plus result counts).
- `_full_auto_source_health_outcome` returns `_stale_source_health_outcome` (statuses
  `inventory_stale`, `transaction_recovery_pending`) for a stale row with health signals;
  `source_recovery_review` maps them to the actions `rescan_source` and
  `resolve_recovery_attention`.

</details>

<a id="files-no-check-opens"></a>
<details>
<summary><strong>Files no check opens</strong></summary>

A check of the Library opens the files the last scan could read. `db/left_out_files.py` (0.9.9) is
the one rule for the others. The checks on the Tools page, the Tools list, Research
(`application/research_outcomes`), the MusicBrainz check (`automation/musicbrainz_recheck_runs`)
and the tools that listen to songs (`automation/measure_left_out`) count with it.

| Kind | What the scan found | On a page |
|---|---|---|
| `gone` | It could look into the folder, and the file was not there. | A quiet note. Never "not checked", and it takes no all-clear away. |
| `unreachable` | The drive, the share or the folder did not answer. | Not checked. |
| `scan_failed` | The file is there and could not be read. | Not checked. |

A file BeatNeat itself removed, renamed or converted has its own message and is none of them.

**The checks of the sound are an exception.** Integrity check and Repair files also open the files
of `scan_failed`, because these are often the damaged ones (`cover_facts.library_files`). For them
only `unreachable` is "not checked" without a look at the file.

**The tools that listen to songs** (0.9.10: Audio leveling, BPM and key, Mood) take the songs of the
folders that are there, those of `scan_failed` too. `measure_left_out.songs_left_out` counts the
others for their scope:

- `out_of_reach_count` is `unreachable`, and for the whole Library or an album also the songs of a
  saved folder that is away. A scan that was stopped leaves these as they were.
- `gone_count` is `gone`.
- Tempo, key and mood choose their songs once. The numbers of then are in the arguments of the run
  (`LEFT_OUT_ARGUMENT`), so a drive that comes back between Pause and Continue changes nothing.

**The tools that work with saved facts** (0.9.10: Genres, Artist names, Missing albums, Sync to Plex
and Trim song starts and ends) name the same two numbers. `LeftOutFiles.document()` writes them, and
each page shows them before the check and in its result (`tool_left_open.files_left_out`,
`whole_check_tool.away_text`).

- Missing albums counts the files of its artist (`missing_albums.artist_left_out`).
- Sync to Plex names the files of its folders (`plex_sync_coverage.folders_left_out`).

**A new tool.** `tests/unit/automation/test_v099_files_gone.py` goes through the tool catalog. Every
tool has a counter there that agrees with the rule, or a reason why it needs none.

**What the scan writes down.** `InventoryRepository.reconcile_completed_scan_scope` runs at the end
of a completed scan. It looks for each file it did not see (`_absence_reasons`):

- `MISSING_FROM_SCAN_REASON`: the file is not there, and its folder answered. When the folder was
  deleted too, the nearest folder above it has to answer, up to the scanned one.
- `UNREACHABLE_AT_SCAN_REASON`: anything else. A link whose target is away, a folder that may not
  be looked into, and a scanned folder that is away. On Linux and macOS also a scanned folder without
  any entry, because the folder a drive is mounted on stays and is then empty.
- An unreachable file is looked for again by every completed scan. A scan that was stopped changes
  nothing.
- Older versions wrote the first reason for both. Such a row counts as unreachable while its saved
  folder is away (`scan_roots.available`). When that folder answers again, `RootRepository` gives
  the row the second reason, so nothing is called gone before a scan has looked.
- Code that asks whether the scan missed a file accepts both (`ABSENT_AT_SCAN_REASONS`).

**How to count.** No file is opened and no drive is asked: only the inventory, by its index on
`status`, and the saved folders are read.

- `left_out_files(session, folder=, tracks=, where=)` returns `LeftOutFiles(gone, unreachable,
  scan_failed)` for the whole Library, a folder or a list of tracks. `unread` is the last two.
- `left_out_sql(session)` gives the three as conditions, for a query that reads the inventory anyway.
  Use it with `left_out_scope(session)`: the saved folders, without hidden files.
- `LeftOut.of(session)` is for a check that goes through the rows itself. It names the first files.

The results of the operations call the second kind `not_found`, because `unreachable` names the
folders a paused run waits for.

Test: `tests/unit/automation/test_v099_files_gone.py` (real scans; every counter has to agree). Add
a new counter to its table `_COUNTERS`.

</details>

<details>
<summary><strong>Path limits</strong></summary>

`domain/path_limits.py` holds the name and path limits and the bounded-name rules:
`MAX_NAME_UTF8_BYTES`, `MAX_NAME_UTF16_UNITS`, `WINDOWS_MAX_PATH`, `WINDOWS_MAX_DIRECTORY_PATH`;
`bounded_operation_name`, `bounded_marked_name`, `bounded_plain_name`, `legacy_operation_name`,
`operation_name_candidates` and `path_limit_violations` (returns `PathLimitViolation` items).
`legacy_operation_name` is the unbounded form `.{stem}.{token}.{marker}{suffix}`;
`operation_name_candidates` returns the names a derived copy may have: the bounded one, then the
unbounded one when it differs (recovery looks for both). The platform side is
`filesystem/long_paths.py`: `process_long_paths_enabled` and `effective_max_path(policy)`.

The renderer applies explicit file-name limits: `domain/naming.FilenameLimits`
(`DEFAULT_FILENAME_LIMITS`, `for_library_root`) is an argument of `render_relative_mp3_path`,
`render_relative_media_path`, `place_rendered_mp3_path` and
`automation/service.standardized_target_relative(limits=)`. Callers build the limits with
`application/path_readiness.filename_limits(settings, library_root)`. Settings:
`filename_max_characters`, `filename_max_utf8_bytes`, `path_length_limit`
(`ui/path_limit_settings.PathLimitSettingsGroup` on Settings > Tags and names > File and folder names).

**Paths too long to write** (setting `over_long_paths`):

- A current path is validated for its structure only
  (`naming._validate_relative_media_structure`), so `place_rendered_mp3_path` and
  `windows_media_paths_equivalent` accept a path already over the limit.
  `place_rendered_mp3_path(shorten_folders=True)` (`fit_name_in_folders`, `MIN_FITTED_STEM` 24)
  shortens the folders too when the name alone cannot fit.
- `naming.check_kept_path` returns a `KeptPathCheck` (`too_long`, `unsafe_name`, `unsafe_folder`,
  `reason`) judged on safety (`windows_segment_is_safe`), never on the canonical spelling.
  `mutation_plan._validate_target_relative_path` applies the same rule to the parts a manifest
  keeps from its source (new parts stay canonical) and counts the 240 in UTF-16 units.
- `application/over_long_paths.py` holds the rule every write that keeps a path follows:
  - `write_target` (Review, Full Auto, `standardized_target_relative`, the desktop's Review
    Apply);
  - `kept_write_target` (the genre repair, the credits, release-id, comment-frame and Plex file-id
    tools) with `free_fitting_target` (numbered names);
  - `held_path_refusal` (the duplicates removal and user-data restore, which never rename the copy
    they keep);
  - `KeptPathRefused` (one file's refusal, a `ValueError` with a planner `reason`);
  - `fit_summary` / `renamed_to_fit_rows` for previews;
  - the library-wide check (`unwritable_paths`, `classify_current_path`, `RootIndex`,
    `health_paths` cached by the inventory change generation) behind `library.paths.check` and
    Home's paths line.
- `IsolatedMetadataWriter` leaves out a file whose manifest refuses its path (`unsafe_path`), opens
  `fit_move_scope` (the Plex playlist carry) for a keep-path tool's renamed files, and
  `sync_renamed` synchronizes their new paths with Plex.
- `application/tool_run_activity.py` (`record_left_out`, `left_out_tracks`) writes and reads
  Activity's `tool_run` rows (migration `0086_tool_run_workflow_history`).

How planners and executors refuse a path that breaks a limit is in "Path readiness" under [The write
path](the-write-path.md); the
bounded names of staging copies and backups are in "Bounded derived names" under [The write
path](the-write-path.md).

- `scripts/audit_path_limits.py` is a read-only audit of existing paths against the limits
  (`tests/unit/test_audit_path_limits.py`).
- Tests: `tests/unit/domain/test_v0760_path_limits.py`,
  `tests/unit/domain/test_v0760_filename_limits.py`, `tests/ui/test_v0760_path_limit_settings.py`.

</details>

<details>
<summary><strong>Mapped drives and UNC paths</strong></summary>

`filesystem/path_identity.py` (`mapped_drive_roots`, `path_key`) is the shared identity of one file
spelled through a mapped drive letter or through its UNC form (for example `D:\Music\...` mapped
to `\\nas\music\...`). The credits audit and both superseded-write rules (file Apply and cover
Apply) compare paths through `path_key`.

</details>

<details>
<summary><strong>Re-reading derivable bit rates</strong></summary>

`scan_service._bitrate_derivable` selects inventory rows whose stored bit rate the readers'
fallbacks can now derive (see "Derived bit rates" under [Audio formats, conversions and
repairs](audio-formats-conversions-and-repairs.md)); the scan re-reads those rows.

</details>

<details>
<summary><strong>Retired occupants of a path</strong></summary>

- `InventoryRepository._retire_unavailable_occupant` (`db/repositories.py`) frees a path that an
  unavailable record holds and keeps the record. The record moves to a retired key
  (`retired_path_key`: its normalized path plus `RETIRED_PATH_KEY_MARKER` (`"|retired|"`) and its
  id, never a file's path) with its id, path, status, message, history and decisions unchanged,
  and `inventory_path_history` records that it left the path (reason `superseded_row`). It returns
  False and changes nothing for an available record: a path another current file holds is never
  taken.
- Rationale: a duplicate removal keeps the removed file's record (unavailable) as the removal's
  evidence; renaming the kept same-folder copy onto the freed name must not fail on that record.
- `retired_record_for(path)` finds the retired record again (a restore of that removal);
  `restore_retired_record(path=)` puts it back on its path. The rename preview runs the same
  occupant check before it plans a rename onto an occupied path.

</details>

<details>
<summary><strong>Inventory path history</strong></summary>

- `db/inventory_path_history.py` keeps `inventory_path_history` (migration
  `0066_reviewer_decisions`). `InventoryRepository` records the path a record leaves in
  `relocate_discovered_file`, `relocate_filename_only` and `project_artwork_source_identity`
  (`_remember_path_left`). `project_committed_file`'s promoted-target branch records the source's
  path for the target row and `carry`s the source's reviewer decisions to it.
- `resolve_inventory_path` prefers a current available holder of a path, then the newest record
  that left it. Reviewer decisions use it to follow a track to its former and current paths.
- The migration backfills the history from committed `file_transaction_events` (SQL
  `json_extract`; rename chains are followed in Python).

</details>

<details>
<summary><strong>Scan rules and completed-scan coverage</strong></summary>

- `application/library_coverage.py` `ScanRules`: the sorted `SUPPORTED_MEDIA_SUFFIXES` plus
  `DISCOVERY_RULES_VERSION` (2), its `signature`, and `known_since` from `_KNOWN_RULE_SETS`. Each
  rule set is spelled out, so a format added later never matches a scan recorded under an older
  rule set.
- `ScanService._finish_job` calls `record_completed_scan` for a completed scan
  (`db/library_coverage_repository.py`; `app_settings` key `library-scan-coverage-v1`).
- `rescan_status(session, policy=, coverage_check_days=)` works over `canonical_roots` of the
  saved roots: the recorded coverage entries, else the completed scan jobs since `known_since`.
- `AutomationService._library_coverage_summary` is the last rescan status shown in
  `system.status`, refreshed on a thread when older than 60 s (`_COVERAGE_STATUS_SECONDS`), so the
  status never waits for the database.
- `AutomationService._library_rescan_tick` (called from `_refresh_lane_policy` in a server) is the
  automatic rescan after a scan-rule change. It acts only with `library_rescan_after_rule_change`
  `automatic`, in a server that holds the writer lease and accepts writes, when nothing runs (no
  operation, no queued or running run): one `library.scan` run per recursion flag of the roots
  that need it, at most once an hour. Otherwise the status only proposes the rescan.
- Settings `library_rescan_after_rule_change` (`propose` default, `automatic`) and
  `library_coverage_check_days` (0-365, default 0); informationals in
  `ui/setting_details/library_general.py`. The desktop side is under [Desktop UI](desktop-ui.md); the
  coverage audit
  under [Library audits](library-audits.md).

</details>

<details>
<summary><strong>Path selections never resolve</strong></summary>

- A `paths` selection is matched through `filesystem/path_identity.selection_keys` (absolute
  paths keyed by `path_key`), never through `Path.resolve()`: on Windows `resolve()` turns a
  mapped drive's path into its UNC path, which matches no Library path.
- `release_id_audit.load_write_index` keys `by_target` with `path_key`. `stale_frames_operations`,
  `audit_stale_frames`, `audit_track_totals` and `track_totals_audit` never resolve a path.

</details>

<details>
<summary><strong>Unsupported and zero-length audio</strong></summary>

- `audio/unsupported_audio.py` (`UNSUPPORTED_AUDIO`, `sniff_bytes`) names the audio files a scan
  finds but the app does not read (`.shn`, `.tta`, `.tak`, `.iso` disc images, ...). `filesystem/discovery.discover_media_files(on_unsupported=...)` reports them
  while it walks.
- `db/unsupported_media_repository.py` (raw SQL, no ORM model) keeps them in
  `unsupported_media_files`: path, extension, size, modification time, `content` (what the first
  bytes hold; `empty` for a 0-byte file) and `present` / `gone` (whether the last scan of the
  folder still found it). It is a derived index that the next scan refreshes in place (no journal
  history), read by `library.unsupported_audio.list`.
- `ScanService.for_settings` carries `list_unsupported_audio` and `zero_length_at_scan`; the scan
  records `audio_integrity.zero_length_audit_document()`. The finding is `zero_length`
  (`domain/source_damage` keeps `empty_file` for older audits).
- `service._source_container` and the damaged-source items' `lost_audio` describe what a damaged
  source's container still holds.
- Settings: `scan_unsupported_audio`, `zero_length_audio_report`, `damaged_source_container`.

</details>

<details>
<summary><strong>Unreachable volumes</strong></summary>

- `domain/transient_errors.py` (`is_transient_error`, `is_transient_message`) classifies an error
  as a passing storage outage.
- `application/volume_reachability.py`: `volume_root`, `volume_answers` (asked on a helper
  thread), `volume_answers_cached`, `unreachable_failure`, `wait_for_volumes`.
- On Linux, `volume_root_finder()` reads the mount table on the first lookup in a pass.
  Activity, retry lists, inspection errors and Full Auto refusals share that table only
  within the pass. Each sound write group checks space again. Rename shares mount names
  only while preparing its preview and checks the filesystem again on the open file.
  Missing-file checks, outage waits and removals use their own current evidence.
- `scan_service._unreachable_inspection` and `audio_integrity` (`UNREACHABLE_CODE`,
  `unreachable_results`) record an unreachable read as such, not as damage;
  `stale_inventory.recheck_unreachable_reads` re-reads them in Full Auto's preflight.
- `recovery_capacity._walk` retries (`_retrying`), tolerates entries that vanish (`_vanished`) and
  raises a transient `RecoveryCapacityError`; `_measured_recovery_usage` keeps one walk per root in
  flight (`_WALKS_IN_FLIGHT`) and falls back to stale figures (`_stale_fallback`).
- Tranches and operation runs pause and resume around outages (see "Storage outages" under [Full
  Auto, tranches, batches and operation runs](full-auto-and-runs.md)).

</details>

<details>
<summary><strong>A music folder that moved</strong></summary>

A takeover gives the inventory rows of a moved folder their new paths and keeps their IDs. It
never opens a media file for writing.

- **Compare:** `application/moved_folder_compare.py` lists the new place, matches each song by its
  relative name (exact, else letter case and Unicode form when only one file fits) and proves it
  by the remembered SHA-256, else by fingerprint and tags. `moved_folder_listing.look_at_old_place`
  decides whether the old place is really gone. Only `gone` and `empty` say so by themselves.
- **Take over and undo:** `application/moved_folder_takeover.py` copies and verifies the database,
  then changes every table in one transaction (`db/moved_folder_rows.py`) with the saved folders
  and settings (`application/moved_folder_values.py`). With 300,000 made-up songs that transaction
  holds the database for about 45 s, or up to 90 s when the new folder was scanned before. So the
  window blocks the main window for this step.
- **A sign of life in one long transaction:** SQLite's progress handler reports the progress and
  asks for Cancel inside each large statement, from the first look at the Library on. The bar is
  the time itself, reckoned from what the steps take (`application/moved_folder_steps.py`). Meanwhile
  `WriterLease.long_write` (`db/writer_lease.py`) refuses the writes of other threads at once with
  the reason and the seconds left. A run saves its own state after it (`patient_writes`).
- **The copy before it** has the folder, the name and the check of the other database copies
  (`application/database_copies.py`). Undo makes none while that one exists: a process that ends
  in the middle leaves the library as it was
  (`test_moved_folder_takeover.py::test_an_undo_whose_program_really_ends`).
- **Every column and setting with a path** has its decision in `db/path_decisions.py`: it follows,
  is rebuilt, stays as history or belongs to another program.
  `tests/unit/db/test_path_decisions.py` fails for a new one without a decision. So when you add a
  path to the database or the settings, decide there what a moved folder does to it.
- **Journals stay as written.** `db/moved_places.py` tells their readers where a song is today.
  A restore of a removed song goes there (`application/moved_restores.py`). An Undo of a change
  from before the move is refused with the reason, because its manifest is bound to the old path.
  `db/moved_undos.py` counts these changes for the preview and finds them for Activity. A new
  journal with an Undo needs its files there.
- **Looking for the folder:** `application/moved_folder_finder.py` checks a few songs by name and
  size on the connected drives. Home and the window use it.
- **Entry points:** `automation/moved_folder_operations.py`, `ui/moved_folder_dialog.py`.
  `tests/moved_folder_world.py` builds a library for tests that need one.

</details>

**[Developer reference](../developer-reference.md)** · Next: [Audio formats, conversions and repairs](audio-formats-conversions-and-repairs.md)
