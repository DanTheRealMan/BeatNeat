# Duplicates

**[Developer reference](../developer-reference.md)** · Previous: [Remembered reads and their invalidation](remembered-reads.md) · Next: [Plex](plex.md)

Duplicate copies of one recording are proven by fingerprint and audio evidence, ranked by the
duplicate-quality model, removed recoverably in journaled batches, and leave their user data and
playlist entries to the retained copy.

<details>
<summary><strong>Duplicate-copy rules</strong></summary>

`domain/duplicate_copies.py` (pure) decides which copies of one recording are duplicates and
which copy to keep:

- Proof kinds: `PROOF_KINDS`, `PROOF_STRENGTH`, `REQUIRED_PROOF_KINDS`.
- Keys: `title_key`, `loose_title_key`, `artist_key` (over `artist_names.artist_spelling_key` of
  the primary act), `filename_key`.
- `version_words` (labels only, part numbers, live/remix album flags), `copy_marked`,
  `name_standardness`.
- Locations: `validate_location_priority`, `location_rank` (most specific folder; `OTHER_FOLDERS`
  is `*`).
- Ranking: `CopyFacts`, `rank_copies` / `RankedCopy` (`criteria(order, prefer_fitting_folders=)`:
  lossless, bitrate, integrity, location, folder fit, tags, standard_name, path; `decided_by`),
  `kept_because` (names both folders when folder fit decides).
- `group_id`: SHA-256 of the members' normalized paths, `dup-` + 20 hex characters.

Every read of copies uses `db.inventory_scope.library_files`: `load_rows`, `fingerprint_group_ids`,
the folder readers, the recycle check and the intake comparison. A kept copy outside the library
would take the song out of it.

Use `db.inventory_scope.normalize_path` for local file selections and per-file permissions.
In the pure Windows path rules, `domain.duplicate_albums.path_key` uses `ntpath.normcase`
for members, keepers and playlist successors. Text folding can make `Straße.mp3` and
`Strasse.mp3` compare equal and bind a choice to the wrong file.

</details>

<details>
<summary><strong>Folder fit</strong></summary>

`folder_fit` (`FolderFit`, `FolderFitCode`, `FOLDER_FIT_RANK`, `FOLDER_FIT_LABELS`) rates how well
a copy's folder fits its album: `_names_album` recognizes album, artist-and-album, year affixes and
truncated names; `_another_albums_folder` uses `FolderNeighbours`; `neighbour_keys` builds them.
`CopyFacts.folder_fit` carries it; `criteria(order, prefer_fitting_folders=)` puts `folder_fit`
right after `location`.

`application/duplicate_copies.FolderIndex` (`from_rows` for an audit; a lazy read-only query per
folder for a removal preview; thread-safe cache) feeds `DuplicateCopiesAuditor(folders=)`;
`Member.folder_fit` and its document fields report it. `AuditSettings.prefer_fitting_folders` is
bound into the confirmation. Setting `duplicate_copies_prefer_fitting_folders` (desktop row
`duplicateCopiesFittingFoldersCheckBox`).

Sync-tool backup folders: `domain/duplicate_copies.SYNC_BACKUP_FOLDERS` and
`folder_fit(rank_sync_backups_last=)`.

Tests: `tests/unit/domain/test_v0763_duplicate_folder_fit_rules.py`,
`tests/unit/automation/test_v0763_duplicate_folder_fit.py`,
`tests/ui/test_v0763_duplicate_folder_setting.py`.

</details>

<details>
<summary><strong>Duplicate-copy audit</strong></summary>

`application/duplicate_copies.py` (read-only):

- `load_rows`: inventory rows plus the fingerprint digest of a ready Chromaprint v2 fingerprint
  plus the applied candidates' recording ids.
- `candidate_clusters`: union-find over the name, fingerprint, recording, folder-name and audio
  keys; `MAX_AUDIO_BUCKET` (16) and `MAX_AUDIO_CLUSTER` (32) bound the audio key.
- `DuplicateCopiesAuditor`: `audit_cluster` / `audit_cluster_safely`; `_sign` reads payload spans
  and digests within a `HashBudget`; `_edges` (proofs, `keep_separate` reasons, unproven pairs,
  `_album_positions`); `_components` (the weakest proof per group, `inconsistent_group`); `_rank`
  (in-memory structural integrity of a never-audited keeper through
  `FileReader.structural_integrity`); `_plan_carry`; `conclude`.

- **A paused comparison** (0.8.61, `automation/duplicate_compare_checkpoint.py`). A
  `patterns: "compare"` runs as a `CheckpointSession`: the groups go to
  `duplicate-patterns-v1.partial` in the cache folder, and `duplicate-patterns-v1.checkpoint`
  gets a line every `BATCH_GROUPS` (25) groups or `BATCH_SECONDS` (2 s):
  - the groups done, the partial file's length and `Summary.state()`;
  - the held album groups' cluster positions and the files they left over budget;
  - `auditor.take_measurements()` (integrity verdicts, codec answers), the file checks handed
    to `FileCheckMemory.sink`, and `auditor.counters()`.

  Its first line holds the `ComparisonKeys` (database, inventory and identification counters
  with the write journal, audio-quality counter, settings, saved pairs), the app version and
  the comparison's `checkpoint_id`; `cannot_continue` names the first key that differs. The
  desktop's Cancel names what it was asked about, and `ComparisonCheckpoint.control` checks it
  under the control lock:
  - each line names the segment that wrote it (its nonce, `segment_id` in the status); with
    `checkpoint_id` and `groups_done` that is a pause's receipt, and a segment's result gives
    the receipt it wrote, read before it lets go;
  - a Cancel naming a receipt deletes the progress only while the checkpoint still ends with
    that pause (compare and delete); else it answers `continued` (a newer segment of the same
    comparison) or `replaced` (another comparison) and does nothing;
  - a Cancel naming a running segment (the nonce the window gave it) is that segment's own,
    also while it writes its pause (applied as it lets go);
  - a segment takes the lock already naming the comparison it works on (`acquire(plan=...)`),
    and requests combine, Cancel over Pause; one that names nothing (HTTP, MCP) stays so;
  - the window gives each segment its nonce and sends a confirmed Cancel at once, on its own
    worker, naming the segment or the paused comparison's receipt; a paused result waits for
    that answer, and how it settled stays at the front of the status line;
  - 0.8.64 (T1017f): the window keeps a confirmed Cancel first
    (`record_duplicate_cancel_intent`: one file in `duplicate-patterns-v1.intents`, written
    without the control lock) and sends its id (`intent`). `acquire` (also of a stale lock),
    `release`, `control` and a status read (`reconcile`) honour the kept Cancels, oldest first,
    through the same decision (`_decide`); a stale lock's accepted Cancel is honoured too
    (`_reconcile_dead`). One whose files are in use waits, naming the exact pause; a failed or
    unconfirmed one is withdrawn by the window. The worker is bounded (`CONTROL_WATCHDOG_MS`);
    `on_plan` tells the window the comparison its segment works on;
  - 0.8.64 (T1017g): the window writes the Cancel through `ComparisonCheckpoint.record_intent`
    in the cache folder its services reported (`_StoreWriter`; no service is built), sends the
    control only once it is kept (`_KeptCancel.wait_to_send`, bounded by the watchdog), and
    takes it back on its own thread (`take_back`, settled by `cancel_taken_back`); one taken
    back never lands (`still_wanted`) or is withdrawn as it lands. `reconcile` never removes
    the running lock or the control file (`_clear_stale` is `acquire`'s only) and returns
    whether it discarded. Kept Cancels are claimed before they are read, an answer is never
    overwritten, the segment named decides the comparison (`_target`), and a refused discard
    of the segment's own Cancel waits (`cancel_once_free`, or the control file when its file
    can't be written);
  - 0.8.64 (T1017h): `release` unlocks in a `finally`; `_move_aside` and `_unlink_retrying`
    turn any `OSError` into a refusal (`ValueError`), so the Cancel waits. `reconcile` honours
    no kept Cancel while the running file exists at all (`acquire` or `release` does); a
    Cancel confirmed while another waits is chained after it (`_then`);
  - removal is all or nothing (the checkpoint first, put back if the partial file is refused),
    the status checks both files (`incomplete`), and status, control and replay read through
    one reader (`_lines`); a Continue moves a torn tail to `.torn` first. `run_audit(stop=...)` and
  `ordered_reads(stop=...)` start no further cluster once a Pause is asked and hand on those in
  progress. Continue indexes the partial file again (`ComparisonIndex.resume`), restores the
  summary, measurements and counters, replays the held clusters with `_ReplayBudget` and the
  checks in `FileCheckMemory.overlay` (no file read), and compares `clusters[start:]`.
  `duplicate-patterns-v1.running` (a heartbeat every 5 s, stale after 30 s) keeps one comparison
  at a time; `duplicate-patterns-v1.control` carries another process's Pause or Cancel.
- `DuplicateExclusionStore` keeps exact two-file decisions in the database. The auditor checks
  the bytes for possible matches within its hash budget. An unreadable match stays protected.
  A cluster containing both ends stays out of removal plans even if other proof edges connect
  the pair. Remembering or forgetting a pair invalidates the saved comparison generation.

  `FileReader.integrity_check` returns an `IntegrityCheck` (state, findings, `checked_at`,
  `reused`); `library.duplicates.audit` sets `auditor.integrity_memory` to the process's
  `AUDIT_INTEGRITY_MEMORY` (`IntegrityMemory`, `INTEGRITY_MEMORY_LIMIT` 50,000, least recently
  used out), which reuses a verdict only for the same record (path, id, size, mtime, fingerprint
  duration) whose `file_identity` (`lstat`: size, mtime, file id, volume, regular) matches the one
  seen before and after the read; removal plans leave it None. `Member.integrity_checked()` is the
  member document's `integrity_checked`.

  `IntegrityMemory.bind` and `AcousticMemory.bind` tie each memory to the session factory it
  serves: an audit (or, for fingerprints, any auditor) of another inventory database forgets
  everything first; `TagHistory.shared` keeps one state per database URL and factory (a weak
  reference). The key memos are pure functions of their text.
- `TagHistory`: write-journal lineage through `credits_audit.chain_of`, Review-write operations
  by a JSON join of `file_transaction_events` and `review_decisions`, verified-as-is decisions,
  `written_values`. `TagHistory(factory, narrow=True)` (the removal plan, `_plan`)
  reads the journal only for the paths `statuses` asks about: `credits_audit.extend_write_journal`
  over the cached `journal_index`, pinned once per history, and the Review join only for the writes
  read. The chains and statuses equal the whole journal's (`tests/unit/application/
  test_v08xl_narrow_journal.py`); a library report keeps the whole journal. An audit page is
  narrow too, and `TagHistory.prefetch` reads the journal of every row it is about
  to compare (each page and context round, the decided albums' tracks) in a few queries; both
  journals are read without the tag snapshots (`before_states=False` of `load_write_journal` and
  `extend_write_journal`: the same writes and chains, `before_state` None), which only the credits
  and comment repairs use.
  `duplicate_copy_operations.warm_plan_reads` reads the index ahead: Duplicates calls it while it
  compares (`DuplicatesController._warm_plans`, its own worker slot), so the first group's plan
  finds it read.
- `GroupItem.document`, `Summary`, `run_audit` (`ordered_reads` lanes),
  `AuditSettings.from_user_settings`. `FileReader` is the seam tests replace.
- Speed without other outcomes: the pure text keys of
  `domain/duplicate_copies` (`artist_key`, `title_key`, `loose_title_key`, `version_words`,
  `filename_key`, `title_number`) and `domain/duplicate_albums.path_key` / `folder_key` keep their
  recent answers (`functools.lru_cache`, `KEY_MEMORY` 131,072 each); `CopyRow` works out its name,
  suffix and folder key once (fields outside its identity); `AlbumTrack.folder` carries the folder
  key it already has; `AlbumFactsProvider.facts` reads an album's cached quality profiles at once
  (`QualityProfiles.prefetch`). `tests/unit/automation/test_v08xd_duplicates_speed.py` compares
  every page and a plan with a `keep` against the unoptimised steps.
- `id3_writer.mp3_audio_payload_span` is public for `_sign`.

</details>

<details>
<summary><strong>Duplicate-copy removal, carry and restore</strong></summary>

`automation/duplicate_copy_operations.py` (`DuplicateCopyOperations`):

- `audit`: pages or `write_report`.
- `_plan`: a re-audit of exactly the named files (`PlannedGroup`, `_changed_members`), the carry
  plan (`_carry_plan` with `write_refusal` and `containing_mutation_root`; `_carried_values` from
  the journaled manifest through `deserialize_mutation_manifest`) and the playlist check
  (`_check_playlists` through `PlexPlaylistOperations.memberships`).
- `preview`; `execute`: the carry through `IsolatedMetadataWriter` with
  `db/duplicate_copies_repository.record_duplicate_carry_decision` and candidate prefix
  `duplicate-copies:`, then `_remove` through `service.preview_library_delete` /
  `execute_library_delete(successor_paths=, event_details=, expected_destinations=)` in chunks of
  256, then `_synchronize_plex` with `plex_post_write.failure_document`. The plan binds each audio
  path's destination from `duplicate_recycle.removal_destination`. The transaction checks the
  same destination again before moving that file. On the desktop, browsing a group defers the
  recovery capacity assessment. The Remove action obtains a fresh preview on a worker before
  prompting, and execution repeats the assessment before any carry or removal.
- `restore`: `library_delete` `COMPLETED` events found by
  `payload_path("$.details.duplicate_run_id")`, then `service.restore_duplicate` and
  `undo_review_apply` / `undo_bulk_review_apply`.
- `execute_library_delete` takes the internal `event_details`; its `failed` entries carry
  `operation_id`.

Service and interfaces: `audit_duplicate_copies`, `preview_duplicate_copies_removal`,
`execute_duplicate_copies_removal`, `restore_duplicate_copies`; capabilities and `invoke` handlers
`library.duplicates.*`; HTTP `/v1/library/duplicates/...` (`DuplicateCopiesAuditRequest`,
`DuplicateCopiesRemoveRequest`, `DuplicateCopiesRestoreRequest`); MCP `library_duplicates_*`.

Settings: `duplicate_copies_location_priority` (machine-local, validated in `config`),
`duplicate_copies_quality_order`, `duplicate_copies_duration_tolerance_seconds`,
`duplicate_copies_required_proof`, `duplicate_copies_carry_metadata`,
`duplicate_copies_max_hashed_gb`, `duplicate_copies_album_scope`
(`ui/duplicate_copies_settings.DuplicateCopiesSettingsGroup` on Settings > Duplicates > Comparing and ranking copies).

Tests: `tests/unit/domain/test_v0761_duplicate_copies_rules.py`,
`tests/unit/automation/test_v0761_duplicate_copies.py` (every proof, the ranking, versions and
album positions, the carry through the metadata transaction, managed recovery, restore, Plex
playlists with the playlist-carry `FakePlex`, the Plex sync and its retry, every interface),
`tests/ui/test_v0761_duplicate_copies_dialog.py` (the tool's five-step page, 0.8.37),
`tests/unit/application/test_settings_profile.py`.

</details>

<details>
<summary><strong>Whole albums</strong></summary>

`domain/duplicate_albums.py` (pure: `whole_album_units`, `rank_albums`, `best_copies`,
`decide_albums` returning `AlbumDecisions` with unit, group and copy decisions, and their sentences)
and `application/duplicate_albums.py` (`AlbumIndex.from_rows` / `.for_rows`, `AlbumFactsProvider`,
`apply_album_rules`, which re-runs `DuplicateCopiesAuditor.conclude` after `apply_album_decision`
and blocks an album whose group is not removable; `album_context` for an audit page) keep whole
albums together. `needed_context` compares, round by round, only the context clusters holding a file
of an album in the page's album clusters (whole albums joined by the proven groups compared so far:
`group_units`, a union of units); the album rules decide each album cluster on its own, so the
page's groups are decided as with the whole selection.
`duplicate_copy_operations.COMPARE_WHOLE_CONTEXT` (tests) compares the whole selection instead.

- `Member.per_track` keeps the per-track place; `ranked` holds the decision; `GroupItem` has
  `kept_members`, `successor_of`, `album_rule` and `album_units`.
- `DuplicateCopyOperations._plan` extends `group_ids`, then runs `_refuse_partial_albums` after
  every other refusal. `_remove` uses each copy's successor. In Duplicates, the Remove
  button and confirmation use the current preview's `files_removed` count. This includes
  copies on other tracks when the decision removes an entire album.
- Setting `duplicate_copies_keep_whole_albums`, labelled "Retain full albums" (`RETAIN_FULL_ALBUMS`,
  row `RETAIN_FULL_ALBUMS_ROW`).

</details>

<details>
<summary><strong>Broken-albums audit</strong></summary>

`application/duplicate_album_history.py` (`journaled_removals`, `restored_operations`,
`BrokenAlbumsAudit`, `audit_broken_albums`) reviews past removals; the pure `removal_outcome` and
`album_status` decide `removed_whole`, `broken` or `whole_again` (`STATUS_LABELS`).

</details>

<details>
<summary><strong>Duplicate-copy measurement</strong></summary>

`scripts/measure_duplicate_copies.py` is a read-only measurement on a `mode=ro` database: the
report, the collision and Plex-album cross-reference, a pilot set, and `--rerank-report`
(`rerank`). Tests: `tests/unit/test_measure_duplicate_copies.py`,
`tests/unit/test_v0763_measurements.py`.

</details>

<details>
<summary><strong>Library and Duplicates timings</strong></summary>

`scripts/measure_library.py <inventory.sqlite3> [--repeat 3] [--search love] [--only library|
duplicates] [--json out.json]` times, with the window's own repository and audit code, the Library
header's counts (`InventoryRepository.pipeline_counts`), the first page under no filter, each State
and each Format choice (`count_and_page`), one text search, the Title, Year, Length and Format
sorts, the Duplicates page's group read (`library.duplicates.audit` of copies, 200 look-alike
groups) and one group's details (the database part of its removal plan), against the targets (counts
and first pages under 1 s, search and sorts under 1.5 s, the Duplicates first paint under 2 s). It
is strictly read-only: `file:<path>?mode=ro&immutable=1` with `PRAGMA query_only=ON`, no
`AutomationService`, no migration. A process guard refuses every file access off drive C: other than
the database, every program start (fpcalc and ffprobe read media themselves) and every network
connection, so it never reads the music library, a share or Plex; the media reads the Duplicates
audit would make are counted, not timed (its timings are a lower bound).

It prints numbers only. `--phases` times the parts of each Duplicates group read (`PHASE_TARGETS`:
the library read, the clusters, the album and folder indexes, the journal, the compares, the context
selection, the album rules, tag statuses, stored, decoded, compared and measured fingerprints,
fpcalc lookups, integrity checks, profiles, folder fits and documents; calls, wall time summed over
the lanes and thread CPU time; names the measured code lacks are skipped, so one script times the
code before and after a change) and `--outcome-pages 0,200,400` hashes those pages' outcomes
(`page_outcome`: counts and hashes only of the groups, copies, kept copies, `kept_by`, removals,
refusals and reasons, of every item's whole document and of the summary). Tests:
`tests/unit/test_measure_library.py`.

</details>

<details>
<summary><strong>Compilation carries held</strong></summary>

- `domain/duplicate_copies.py`: `compilation_reasons`, `compilation_series`, `is_various_artists`,
  `COMPILATION_SERIES`, `COMPILATION_RELEASE_TYPES`, `COMPILATION_REASON_MESSAGES`.
- `application/duplicate_copies.py`: `AuditSettings.carry_skip_compilations`
  (`duplicate_copies_carry_skip_compilations`, default on); `TagHistory.approval` (`Approval`:
  provider, origin, candidate, release, `explicit`) from the reviewed-operations query;
  `TagHistory.release_types` (the approved release's stored MusicBrainz types:
  `identification_candidates` -> `provider_results` `json_each(payload, '$.releases')`);
  `TagInfo.origin` / `approval_operation_id`. `DuplicateCopiesAuditor._hold_compilation` runs
  after the version check in `_plan_carry`; `GroupItem.album_relation` ignores a held carry;
  `Summary.carry_held_compilation` / `carry_held_reasons`.
- `automation/duplicate_copy_operations.py`: `_carry_held_document`, `PlannedGroup.carry_held`
  (authority `carry_held`), the preview's and result's `carries_held_compilation` /
  `carries_held_compilation_count`, `_remove` details `duplicate_carry_held` /
  `duplicate_carry_held_reasons`.
- Desktop: `group_details_text`, `_previewed`, `_repaired`; Settings
  `DuplicateCopiesSettingsGroup.carry_skip_compilations`.
- Tests: `tests/unit/automation/test_v0768_duplicate_carry_compilations.py`,
  `tests/ui/test_v0768_duplicate_carry_compilations_ui.py`.

</details>

<details>
<summary><strong>The latest removal in the broken-albums audit</strong></summary>

- `application/duplicate_album_history.audit_broken_albums` reads the whole journal and passes the
  selected runs' removals with `journal=` to `BrokenAlbumsAudit.run`, which maps each file to its
  latest removal, adds a later run's latest removal to an album's list, flags `superseded` /
  `superseded_by` / `outside_selected_runs`, and decides `removal_outcome` and the counts from the
  latest removals (`_current`). Desktop `DuplicateCopiesDialog._albums_audited`.
- Tests: `tests/unit/automation/test_v0768_duplicate_album_latest_removal.py`,
  `tests/ui/test_v0768_broken_albums_latest_removal.py`.

</details>

<details>
<summary><strong>Album scope in the audit</strong></summary>

- `library.duplicates.audit` applies `duplicate_copies_album_scope` as the removal does:
  `application/duplicate_copies.apply_album_scope(item, enabled=)` turns a `copies` group whose
  `not_removable` holds `different_albums` into `ALBUM_SCOPE_STATUS` (`"kept_by_album_scope"`),
  with its albums (`GroupItem.albums`) and no `remove_paths`. Removal plans never call it.
  `Summary.kept_by_album_scope_*`; `write_report(album_scope_status=)`.
- Setting `duplicates_audit_album_scope`: `kept_by_album_scope` (default) or `copies` (report such
  groups as copies with `not_removable` `different_albums`).

</details>

<details>
<summary><strong>Standing refusals in a batches preview</strong></summary>

- `automation/batched_operations._standing_duplicate_refusals(rows, retry_refused, expired=)`:
  a remembered group refusal stands while every member is unchanged (same size and modification
  time in the Library).
  - `duplicates_standing_refusal_members`: `all_members` (default) reads members the call did not
    name from the Library database (`load_rows`; no file is read), so a group refused with members
    another plan's album expansion added still stands; `named_only` checks only when every member
    is named.
  - `duplicates_transient_refusals`: `expire_on_read` (default) expires records whose code is in
    `TRANSIENT_DUPLICATE_REFUSALS` (`playlists_unreadable`, `user_data_unreadable`: Plex did not
    answer) as they are read, through `RefusalMemory.record(cleared=)`
    (`application/batch_planning.py`), and lists them in `expired`; `keep` lets them stand until
    their age passes.

</details>

<details>
<summary><strong>Removal receipts</strong></summary>

- `automation/duplicate_receipts.py` (pure documents; reads no Plex, writes nothing):
  - `group_carry_receipt` says per group what was carried to the kept copy (ratings, plays,
    playlists, collections, labels and other Plex tags, file frames) or `NOTHING_TO_CARRY`
    (`"nothing to carry"`), and names the user-data journal's run id; `batch_group_receipt` keeps
    it in the planned run's per-batch groups. Setting `duplicates_receipt_user_data`: `per_group`
    (default) or `ids_only`.
  - `report_stale_document` puts `report_stale` first in a batches preview when most named paths
    are no longer Library files (at least `duplicates_report_stale_percent`, default 50; 0: never),
    with the newest report's age (`latest_report`).
  - `standing_summary` is the one line a batches preview gives the groups it skipped as standing
    refusals.
- `DuplicateCopyOperations._carry_user_data(..., batch_run_id=)` passes `duplicates_run_id` /
  `duplicate_batch_run_id` as journal context; `DuplicateUserDataOperations.removal_run_ids` and
  `journal(duplicates_run_id=)` find a removal's carries.
- Tests: `tests/unit/automation/test_v0800_duplicates_findings.py`.

</details>

<details>
<summary><strong>Format classes</strong></summary>

- `domain/duplicate_copies.py`: `FormatClass`, `format_class(lossless)`, `FORMAT_CLASS_RULES`.
  `rank_copies(per_format_class=)` keeps the best copy of each class (the second kept copy has
  `decided_by="format_class"`) and sets each `RankedCopy.successor` to the kept copy of its own
  class (`Member.successor_path`, the removal's playlist successor).
- WAV and AIFF count as lossless suffixes; WMA Lossless is read (`FileReader.is_wma_lossless`)
  like ALAC.
- Whole albums: `domain/duplicate_albums.decide_albums(per_format_class=, unit_lossless=)`. The
  best album of each class is `kept_best`; an album is removed only for a kept album of its
  class; `_class_group_decision` decides per-track groups (`format_class_kept`);
  `AlbumFactsProvider.lossless(unit)` (majority).
- Setting `duplicate_copies_keep_per_format_class` (`per_format_class` default, `single_best`);
  desktop rows in `ui/duplicate_copies_settings.py`; informationals
  `ui/setting_details/library_duplicates.py`.
- Test: `tests/unit/domain/test_v0785_duplicate_format_classes.py`.

</details>

<details>
<summary><strong>Acoustic matching</strong></summary>

- `domain/chromaprint.py`: `decompress_fingerprint` / `compress_fingerprint` (Chromaprint's base64
  and 3/5-bit packed codec, checked against `fpcalc -raw`), `fingerprint_bit_error_rate` (best
  alignment within ±40 items, at least 240 overlapping). `decompress_packed`
  reads the 3-bit values as the body's octal digits and builds the `PackedFingerprint` (one integer,
  32 bits a sub-fingerprint) by a running XOR in doubling steps, in linear time (the bit reader
  `_bits` was quadratic: about 8 ms a print); `packed_bit_error_rate` is
  `fingerprint_bit_error_rate`'s arithmetic on packed prints (one mask per overlap).
  `tests/unit/domain/test_v08xd_chromaprint_speed.py` keeps the earlier bit-reader code as the
  reference.
- `DuplicateCopiesAuditor._prefetch_stored` reads a cluster's stored
  fingerprints in one query (`FileReader.stored_fingerprints`: those of fingerprinted files that
  look alike to another file); `_acoustic` keeps an `AcousticPrint` (the text's SHA-256, algorithm,
  text, packed print once needed) and `ACOUSTIC_MEMORY` (`AcousticMemory`, 120,000 texts and pairs,
  least recently used out) remembers for the process whether a text decompresses and each ordered
  pair's comparison, so a second comparison of a page neither decompresses nor compares again;
  `FileReader.find_executable` finds fpcalc once per reader (an audit or a plan).
- `DuplicateCopiesAuditor._acoustic` (the stored fingerprint, else
  `FileReader.measured_fingerprint`: fpcalc in memory, cached per audit, at most
  `MAX_MEASURED_FINGERPRINTS` (200,000), then `fingerprint_limit_reached`) and
  `_acoustic_comparison`.
- In `_edges`, a look-alike pair with no other proof, whose agreement is unknown and whose versions
  agree, gets a `matching_fingerprint` edge (bit error rate ≤ 0.15) or a keep-apart
  `fingerprint_differs` edge (≥ `DIFFERENT_RECORDING_BIT_ERROR_RATE`, 0.30).
- `_components` joins the firm proofs first (a disagreeing pair leaves the group unformed), then
  the matching edges in order of bit error rate while `_merge_conflict` finds no disagreeing
  pair; a skipped edge is reported `inconsistent_group`. `acoustic_document()` reports the
  acoustic facts.
- `AuditSettings.keep_per_format_class`, `.acoustic_match` and `.fingerprint_executable` are bound
  into the removal confirmation through the settings document.
- Setting `duplicate_copies_acoustic_match` (`measure` default, `stored`, `off`).
- Test: `tests/unit/automation/test_v0785_duplicate_acoustic_match.py`.

</details>

<details>
<summary><strong>The detailed duplicate-quality model</strong></summary>

- `domain/audio_quality.py` (no I/O): `HeaderFacts`, `DecodedFacts`, `QualityProfile`
  (`document()` / `from_document()`, `PROFILE_STATUSES`, `ANALYSIS_VERSION`), `QualitySettings`
  (built from `UserSettings` by `application/audio_quality.quality_settings`).
- Detectors: `transcode_assessment` (`TRANSCODE_MARGINS_HZ`, `MP3_LOWPASS_HZ`,
  `expected_mp3_lowpass`, `implied_kbps`); `effective_bits` / `_sample_rate` / `_channels`;
  `encoder_tier`; `equivalent_kbps`. `error_score` counts decoder damage (`DAMAGE_CLASSES`) and
  non-conformant frames (`NONCONFORMANT_CLASSES`) in classes.
- `playback_rank` compares damage before class and optional factors in both models.
  A full-length FLAC verified against its stored sample checksum keeps its exception.
  Even one unexplained error ranks below a clean decode. A `repairable` verdict ties with
  `pass` here; `repair_reasons` and the `repair` stage decide about it. `playback_hold` stops an
  unmeasured replacement and a damaged keeper displacing a better copy. A header-only
  result is provisional. Basic reads cached profiles with decoding turned off.
- `CopyQuality` carries the profile and any recorded repair finding codes. `merged_header`
  uses the inventory's bit rate and counted duration.
- `eliminate` compares known values while leaving unknown copies in contention.
  `full_order` repeats the comparison. `pairwise` reports the first
  stage separating two copies as a `Loss` with both descriptions. The model uses
  `quality_stages(settings, group_context(copies))` for each factor. `ordered_stages`
  puts playback first even when the user leaves out the optional integrity factor.
- `domain/duplicate_copies.py`: `CopyFacts` has `quality` (the profile), `duration` and
  `fingerprint_ber`. `rank_copies(..., quality=)` delegates to `rank_copies_detailed` when
  `quality.detailed`: buckets by DRM, playback damage and format class, the quality factors, then
  the tie-breaks of `_tie_stages` (a remaster first when `remaster`, location, folder fit when
  fitting folders are preferred, tags, standard name, path; the path makes the order total).
  `RankedCopy.quality_summary` / `quality_reason`; `detailed_pairwise`, `detailed_best`,
  `detailed_kept_because`; `decided_by` is the factor name (`_quality_decided`).
- Whole albums (`domain/duplicate_albums.py`): `best_copies(..., quality=)`,
  `rank_albums(..., quality=)` -> `rank_albums_detailed` (`ALBUM_SHARE_BAND` 0.25 for the
  per-album shares; `AlbumRanking.decide`), `album_criterion_label`.
- Wiring (`application/duplicate_copies.py`): `AuditSettings.quality` / `.analysis` are in
  `document()`, so the confirmation binds them; `Member.profile` / `.fingerprint_ber` and
  `quality_document()`; `DuplicateCopiesAuditor.profiles` (prefetched per cluster); `_rank`
  computes each copy's fingerprint agreement; `load_rows(include_unavailable=)` loads removed
  copies.
- Receipts (`automation/duplicate_copy_operations.py`): the removal event details carry
  `duplicate_quality_model`, `duplicate_quality_summary` and `duplicate_quality_reason`; the
  execute's result carries `quality_model`, `kept_quality`, `quality_summary`, `quality_reason`.
- Settings (16, `V0788B_PROFILE_FIELDS`): `duplicate_copies_quality_model` (`detailed` default,
  `basic`), `duplicate_copies_quality_factors`, `duplicate_copies_quality_bitrate_band_percent`,
  `duplicate_copies_quality_vbr_preference`, `duplicate_copies_quality_vbr_credit_percent`,
  `duplicate_copies_quality_codec_equivalence`, `duplicate_copies_transcode_sensitivity`,
  `duplicate_copies_quality_clipping_per_minute`, `duplicate_copies_quality_quiet_margin_lu`,
  `duplicate_copies_quality_dr_margin_db`, `duplicate_copies_analysis_enabled`,
  `duplicate_copies_analysis_seconds`, `duplicate_copies_analysis_workers`,
  `duplicate_copies_analysis_on_preview`, `duplicate_copies_analysis_preview_max_files`,
  `duplicate_copies_analysis_skip_folders`.
- Validators in `config.py`: `_validate_quality_factors`, `_validate_codec_equivalence`,
  `_validate_analysis_skip_folders`.
- Desktop `ui/duplicate_quality_settings.py` (`DuplicateQualitySettingsGroup`, Library tab after
  the duplicate copies group); informationals `ui/setting_details/duplicate_quality.py`; reference
  rows in `ui/documentation_business_logic.py`. The Duplicates comparison shows the ranked
  copies, their deciding factors and decoded measurements.
- Tests: `tests/unit/domain/test_v0788b_audio_quality.py` (detectors and ranking on synthetic
  profiles), `tests/unit/automation/test_v0788b_duplicate_quality.py`,
  `tests/ui/test_v0788b_duplicate_quality_settings.py`.

</details>

<details>
<summary><strong>Re-audit of past removals</strong></summary>

- `automation/duplicate_reaudit.py` `DuplicateReaudit`:
  - `_removals`: the completed `library_delete` events with a `duplicate_run_id`, minus restored
    ones;
  - `_items`: an album removed whole is one `album_swap` candidate;
  - `_judge` / `_judge_album` with the recovery copy's facts from its inventory record and its
    profile by its recovery path (`AudioQualityRuns.past_removal_files` measures them);
  - `_plan` -> the `plan_digest` authority;
  - `execute`: restore via `service.restore_duplicate`, `AudioQualityStore.copy` to the original
    path, `_fingerprint`, then `_remove` through `DuplicateCopyOperations` preview/execute with
    `batch_run_id` set to the re-audit's `run_id`.
- Operations `library.duplicates.reaudit.preview` / `.execute` (service
  `preview_duplicates_reaudit`, `execute_duplicates_reaudit`); the execute's run spec resumes
  `all_new_confirmation`.
- Test: `tests/unit/automation/test_v0788b_duplicate_reaudit.py` (temporary recovery stores).

</details>

<details>
<summary><strong>Playlist target of a removed duplicate</strong></summary>

- `domain/duplicate_playlist_target.py`: `choose_playlist_target`, `RetainedCopy`;
  `duplicate_copy_operations.playlist_target` / `retained_copies`.
- `_remove` passes the target as the playlist carry's successor and journals
  `duplicate_playlist_target`, `duplicate_playlist_policy` and `duplicate_retained_paths`;
  `_check_playlists` checks the target's mapping; the removal authority binds `playlist_target`.
- Setting `duplicate_copies_playlist_target` (`lossless` default, `lossy`, `same_class`; Library,
  `ui/duplicate_copies_settings.py`); informationals in `ui/setting_details/library_duplicates.py`.

</details>

<details>
<summary><strong>Playlist repair of removed duplicates</strong></summary>

- `automation/playlist_repair_operations.py` `DuplicatePlaylistRepair`: `removals` (from the
  duplicate recovery journal minus restores), `_captured` (from the carry journal), `_plan`,
  `audit`, `preview`, `execute` / `_edit` under the carry's `_APPLY_LOCK`, `undo` / `_undo_one`,
  `journal`.
- Operations `plex.playlists.duplicate_removals.audit`, `.repair.preview`, `.repair.execute`,
  `.repair.undo`, `.journal`; journal `RepairJournal` over `PLAYLIST_REPAIR_SPEC` (see [Database,
  migrations and retention](database.md)).
- Desktop **Duplicates** opens `DuplicateMaintenanceDialog`. Its preview lists the playlist
  changes before confirmation. The dialog offers Undo when the repair has a receipt.
- Test: `tests/unit/automation/test_v0789_playlist_repair.py` (the playlist-carry `FakePlex`).

</details>

<details>
<summary><strong>Carrying a removed duplicate's user data</strong></summary>

- `automation/duplicate_user_data_operations.py` (`DuplicateUserDataOperations`): `plan_removal`
  runs after `_check_playlists`; the carry runs between the metadata carry write and `_remove`
  (`_carry_user_data`, with undo).
- What is carried: the Plex rating, plays, collections, labels and user-edited moods and genres
  (`domain/plex_user_data.py`: `PlexUserData`, `plan_plex_carry`), and the file rating /
  play-count frames (see "User rating and play-count frames" under [The write
  path](the-write-path.md)).
- The Plex client's user-data calls: `read_user_data`, `rate_item`, `scrobble_item`,
  `unscrobble_item`, `add_item_tags`, `remove_item_tags`, `parse_user_data`.
- Journal `duplicate_user_data_events` (`db/plex_repair_journal.USER_DATA_CARRY_SPEC`): one entry
  per retained copy (`target_path`). `STARTED` (before anything changes, with what each removed
  copy and the target held) -> `CARRIED` (every change read back), `PARTIAL` or `FAILED` (nothing
  changed); `CARRIED` / `PARTIAL` -> `UNDONE` or `UNDO_FAILED` (retryable).
  `library.duplicates.restore`, `library.recovery.restore` and
  `library.duplicates.user_data.restore.undo` undo carries; `batched_operations._undo_user_data`
  does it for the bulk recovery restore. `playlist_repair_operations.Removal.batch_run_id` links a
  removal to its batch.
- A `failed` entry of `library.recovery.restore.execute` has `recovery_required: true` when its
  file is in place all the same (its record or its playlist files broke off). Never say "Nothing
  was written" for it.
- `automation/restore_undo.py` undoes a restore. Each restore event names its run
  (`recovery_restore_run_id`), the Undo of a carry names it too, and the Undo of a tag write has an
  id derived from the run (`carry_undo_id`). The new removal names the restore
  (`duplicate_undo_of_restore`). These are details of existing journal events: no migration.
  - `restore_undo_proof.py` proves the kept copy (`KeptCopyProof`): journaled bytes, then audio,
    then fingerprints of the whole files when the removal recorded no audio (`match_to_the_end`:
    every part of about five seconds must match). `audio_digests` also reads an MP3 without the
    APEv2 and Lyrics3 tags behind its audio.
  - `restore_undo_plex.py` holds the arithmetic of ratings, plays and tags: what the restore took,
    and what a song got since.
  - `restore_undo_run.py` carries out the plan (`UndoRun`). After any failure it reads the files
    and the journal (`undo_moves`) before it takes a gift back. A song that is put back names the
    restore (`restore_undo_put_back`), so the restore stays open for another Undo.
  - `test_v0910_restore_undo_kill_points.py` cuts the power before every commit, file change and
    Plex write.
- Settings: `duplicate_copies_carry_user_data`, `duplicate_copies_user_data_target`,
  `duplicate_copies_user_data_rating`, `duplicate_copies_user_data_play_counts`,
  `duplicate_copies_user_data_tags`, `duplicate_copies_user_data_file_frames`.

</details>

<details>
<summary><strong>Restoring user data that past removals lost</strong></summary>

- `application/plex_backup_user_data.py` reads a Plex database backup through an immutable
  read-only `file:` URI on `sqlite_library.connect`; plain joins only, the FTS tables are never
  touched, and a backup with a non-empty `-wal` is refused.
- `plex_backup_user_data.resolve_backup_path` resolves a bare backup name inside
  `plex_database_folder` and refuses the live database's names;
  `DuplicateUserDataOperations._retro_plan` uses it.
- Operations: `library.duplicates.user_data.audit`, `.journal`, `.restore.preview`,
  `.restore.execute`, `.restore.undo`.

</details>

<details>
<summary><strong>User-data performance</strong></summary>

- `plex_backup_user_data.read_backup_user_data_cached` (four entries);
  `duplicate_user_data_operations`: `_parallel`, `_recovery_frames` and its cache, `_PLAN_CACHE`,
  `_fingerprint`, `_begin` / `_finish` / `_apply_plex_writes`, `_READ_BACK_CHUNK`;
  `PlexClient.read_user_data_with_parts`.
- Settings: `duplicate_user_data_backup_cache`, `duplicate_user_data_live_lookup`,
  `duplicate_user_data_read_workers`, `duplicate_user_data_restore_plan`.
- `scripts/benchmark_user_data_restore.py` measures the restore.

</details>

<details>
<summary><strong>Batches and Plex outages</strong></summary>

- `batched_operations.TRANSIENT_DUPLICATE_REFUSALS` =
  `{playlists_unreadable, user_data_unreadable}`; the batch preview's headline counts both.
- `_plex_unavailable`, `_paused_for_plex`: a batch pauses with stop reason `plex_unreachable` and
  `RunService.resume_unreachable_runs` resumes it. Setting `duplicates_plex_outage`.

</details>

<details>
<summary><strong>Numbered titles</strong></summary>

- `application/duplicate_copies._numbered_apart` (reason `numbered_title`,
  `AuditSettings.numbered_titles`) and `domain/duplicate_copies.title_number` keep numbered
  titles ("Song (2)") apart. Setting `duplicate_copies_numbered_titles`.

</details>

<details>
<summary><strong>Replacement copies outside the Library</strong></summary>

- `application/recovery_copy_search.py` (read-only): `replacement_copy_search` decides where else
  to look for a clean copy of a damaged source: the managed recovery folder and the recycle bins
  of the shares holding it and the Library roots (`library_recovery_and_recycle`, default; QNAP
  `@Recycle`, Synology `#recycle`, `recycle_bin_folders` at every folder level), the recovery
  folder only (`library_and_recovery`) or nowhere (`library_only`). Each folder is walked once
  (bounded by `MAX_FILES` and `MAX_SECONDS`) into a name index kept for `INDEX_SECONDS`; a
  candidate's length is read from its header. A candidate is reported with how to bring it back,
  never copied automatically.
- `replacement_copies.replacement_candidates(recovery_folders=...)` uses it through
  `AutomationService._replacement_search_folders`.

</details>

<details>
<summary><strong>Fingerprint look-alikes</strong></summary>

- `application/duplicate_service.DuplicateAnalysisService` reads the groups (records that share a
  Chromaprint algorithm-2 fingerprint and duration). `group_key(digest, duration_ms)` names a group
  everywhere, so one fingerprint with two lengths is two groups. A read never writes.
- `list_look_alikes(LookAlikeScope(paths, folder))` begins a check: the fingerprint ids by their
  first path, the `LookAlikeCoverage` of the scope (each track counted once, as compared or under
  its `CoverageGap`) and the tracks elsewhere that were not compared.
  `read_look_alikes(ids, keys=, member_limit=)` reads their copies. `fingerprint_coverage(scope)`
  is the coverage alone.
- The check runs in a worker, and so does what costs time per group: the name of a group and the
  comparison with the groups already decided (`same_copies`). The page only takes the finished list.
- `application/look_alikes.py` has no Qt. `LookAlikeCheck.read(progress, stopped)` reads in chunks
  and goes on where it stopped. `look_alike(group, settings)` names the suggested copy, the doubts
  that make a group "check by ear" and what differs.
- `keep_order(members, settings)` is the ranking of the Duplicates workspace
  (`domain/duplicate_copies`) over the facts of the records; `fingerprint_keeper` is its first
  copy. A member's `integrity` counts only for the current `AUDIT_VERSION`.
- `unproven_keeper(keeper, member, settings)` says why no copy goes without a person: its refusal
  code, for the page and for `preview_auto_deduplicate`. It asks the Duplicates rule
  (`domain/duplicate_copies.unproven_replacement`), so a new reason there holds here too. It adds a
  damaged keeper, and a lossless keeper beside a lossy copy when its origin isn't known: one
  fingerprint for both means that it can have been made from the lossy one.
- `sound_marks.own_copies(sounds)` says which files of a group are copies that a person made of
  its song (0.9.11). With `duplicate_copies_sound_workshop` = `leave_alone`, `keep_order` puts them
  last, `LookAlike.own` names them, and `goes_for_suggested` never marks them. The Duplicates audit
  does the same in `DuplicateCopiesAuditor._own_copies` and `_keep_own` (`Member.own_copy_of`);
  `remove_own` holds the ones a person ticked.
- An `.m4a`, `.wma`, `.wv` or `.mka` file doesn't say by its ending whether it is lossless.
  `_read_codecs` asks `duplicate_copies.FileReader.codec_is_lossless`, the reader of Duplicates, for
  each such member whose codec no analysis stored. `DuplicateCandidateMember.codec` is `unread` when
  the header can't be read, and then the origin is unclear (`kept_copy_origin_unclear`).
- `LookAlike.held` is the first such code, and then there is no suggestion.
  `ui/look_alikes_cards.held_words` has the page's words for some codes; every other code shows the
  text that Duplicates has for it (`duplicate_refusals.display_reasons`).
- `LookAlikeCheck.covered(when)` is the `CheckedScope` the page keeps with the groups. Only when it
  is `complete` may the page say "No identical fingerprints". `ui/look_alikes_answer.py` has the
  headline, the note and the step facts; a new way to skip a track is a new `CoverageGap`.
- The controller saves a finished check of every track for the Tools list (`_save_result`), dated to
  its beginning, so a change during the check makes it old.
- The gaps are worded by `ui/tool_left_open.LeftOpen`, as on the shared tool page. Without a
  `complete` check (`LookAlikesPage.whole`) the steps Check and Review stay `partial`, and the
  card after a removal is not green.
- **One removal path.** The page hands its decision to the removal of the Duplicates workspace:
  `AutomationService.preview_duplicate_copies_removal(chosen=...)` and
  `execute_duplicate_copies_removal(chosen=...)`. `chosen` holds `ChosenGroup`s: the digest and
  length, and the size and time of each copy that stays or goes **as the page showed it**. It is
  internal to the desktop; the API and MCP don't take it.
- `DuplicateCopyOperations._chosen_groups` checks `chosen` like any outside input
  (`look_alikes.chosen_problem`): the group is read again, and a changed, missing or added copy, a
  file in two groups or in both lists, or a group without a copy that stays refuses that group.
  Before each move `_StayingCopies` checks that a copy that stays is still on disk.
- A chosen group is removed on its own (`_one_by_one`). A group that fails is reported and the next
  one goes on. `for_one_question` takes whole groups up to `REMOVE_COPIES` (256 copies that go) and
  `REMOVE_FILES` (1,024 files with those that stay).
- `ui/look_alikes_page.py` (`LookAlikesPage`, a `ToolShell`) shows and collects choices. It reads
  and writes nothing itself: `LookAlikesController` answers `check_asked`, `remove_asked`,
  `undo_asked`, `bytes_asked` and `play_asked`. `RunState` is the one running line.
- `ui/look_alikes_model.py` holds the groups and the choices; `GroupRow.remove` is `None` until the
  person decides, so nothing starts marked. `swap()` puts the tool's own groups aside while one
  Library track is shown.
- `ui/look_alikes_cards.py` draws the copies side by side (`GroupView`, `CopyPanel`),
  `ui/look_alikes_keys.py` lists the keys for the page and for Help, `ui/look_alikes_question.py`
  makes the confirmation.
- When the cards open or refresh, `duplicate_plex_refresh.read_copy_facts` reads ratings and plays
  for visible copies with Plex enabled outside Safe Mode. The worker verifies the server,
  settings and file identity. Only the newest request can update the visible group.
- The controller's `library_changed()` marks the check out of date. A paused check starts over
  when something wrote meanwhile (`_CheckRun.writes`).
- `ui/look_alikes_question.py` reads the preview: a damaged copy that stays comes first, then what
  would be lost (`_LOST` maps the notes of the preview to texts), then the groups left out.
- A removal that breaks off is rebuilt from the journal (`LookAlikesController._journaled`), so what
  moved is shown with its Undo.
- **Undo.** Every copy is journaled with `duplicate_batch_run_id`. Home and Activity show one row
  per run, and its Undo is the page's: `LibraryDeleteController.undo_library_removal`. The page
  hears the end of either through `restore_ended`, with a `NotRestored` for each copy that did not
  come back and the playlists that stay as they are. A removal that was paused and continued is two runs, so two rows.
- **The record comes back too.** Taking a file out of the Library resets its fingerprint,
  identification, Review state and integrity result. `RemovalJournal.keep_evidence` writes them into
  the receipt, and every restore gives them back
  (`InventoryRepository.give_back_evidence`) when the file has the same size and time and nothing
  newer was recorded.
- Tests: `tests/unit/application/test_v0910w_look_alikes.py`,
  `tests/integration/test_v0910w_look_alike_reads.py`, `tests/ui/test_v0910w_look_alikes_page.py`,
  `tests/ui/test_v0910w_look_alikes_window.py`, `tests/ui/test_v0910w_look_alikes_undo.py`,
  `tests/ui/test_v0910w_look_alikes_codecs.py`, `tests/unit/automation/test_v0910w_chosen_removal.py`,
  `tests/unit/automation/test_v0910w_partial_undo.py`.
  `tests/ui/test_v0910w_look_alikes_answers.py` has the table of the ways a track can go unchecked. `tests/ui/look_alikes_pages.py` drives the page.

</details>

<details>
<summary><strong>Remaster quality</strong></summary>

- `duplicate_copies_quality_remaster` = `after_measured` (*Duplicate quality: remasters*): a
  remaster wins a measured tie, before the location. `domain/duplicate_copies.criteria(remaster=)`,
  `application/duplicate_copies.AuditSettings.prefer_remasters`; desktop row in
  `ui/duplicate_quality_settings.py`.

</details>

<details>
<summary><strong>The duplicate re-audit's skips</strong></summary>

- `automation/duplicate_reaudit.py`: `SKIPPED` verdicts `tie_break_only` / `truncated_frame_only`;
  `_skip_settings` (truncated only while `truncated_frame_handling` is `repair`),
  `_truncated_frame_decides`. The authority binds the skips only when not the default. The
  execute's `needs_research` lists restored entries not covered by a group's
  `carry_operation_id`.
- Settings `duplicate_reaudit_skip_tie_break_swaps`, `duplicate_reaudit_skip_truncated_frame_only`
  (desktop `DuplicateCopiesSettingsGroup.reaudit_skip_tie_break` / `.reaudit_skip_truncated`).

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Remembered reads and their invalidation](remembered-reads.md) · Next: [Plex](plex.md)
