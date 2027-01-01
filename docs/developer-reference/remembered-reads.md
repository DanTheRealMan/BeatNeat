# Remembered reads and their invalidation

**[Developer reference](../developer-reference.md)** · Previous: [Genres: junk genres, the genre rules and the genre repair](genres.md) · Next: [Duplicates](duplicates.md)

<details>
<summary><b>The chunks of a bulk tool's run (migration 0085)</b></summary>

- **Why.** Every long job can be paused, stopped and continued (the job-control rule). A bulk
  tool run with stop hooks writes in chunks of 64 files (`automation/isolated_writes.py`,
  `chunks_of`, `CHUNK_SIZE`), each its own isolating bulk transaction with its own receipt; the
  stop is asked between chunks only.
- **`bulk_write_runs`** (`db/bulk_write_runs.BulkWriteRuns`): one row per written chunk (`run_id`,
  `position`, `chunk_operation_id`: the chunk's bulk or single-file transaction, `provider`,
  `file_count`, `created_at`), recorded right after the chunk commits by the recorder
  `automation/chunked_runs.chunked_write` gives `write_isolating`. Direct, synchronous calls
  record nothing, except an Artist names call whose playlist lines need more than one transaction.
  The Undo of a playlist that several chunks share reads the run's other chunks here.
  **Retention:** the rows are kept like the journals (no pruning; they hold ids
  only).
- **One action, one Undo.** `chunked_runs.undo_run(service, operation_id, undo_chunk)`: given any
  chunk's id, every chunk of its run through the tool's own single-chunk Undo, newest first,
  stopping at the first refusal (`chunks_undone`, `chunks_not_undone`, `refusal`; nothing undone
  raises). Activity folds a run's chunk rows into one (`activity_feed._fold_chunk_runs`), whose
  Undo is the tool's run Undo, and lists each chunk (`ActivityEntry.chunks`, `ActivityChunk`)
  with its own `review.bulk_undo`.
- **Mood, BPM and key (0.9.10).** One Apply is one run here too, with one row per file
  (`FILE_RUNS`). Activity and Home take the count, the times and what is undone from the whole run
  (`fill_groups`), not from the newest journal heads that they read.
- **Remembered counts.** `BulkWriteRuns.fill_groups` counts a run again only after its journal got
  another entry for it. `format_conversion_repository.larger_runs` does the same for Audio leveling
  and Format conversion. Activity and Home break ties between rows by row key. Within a conversion
  run, details and folder counts break ties between start times by journal sequence.
- **Downgrade** drops the table; an older server undoes one chunk at a time.

</details>

<details>
<summary><b>Change generations, the album cache, the Duplicates memory and file checks</b></summary>

- **Change generations** (`db/data_generations`, migration 0084): `read_generations(factory,
  names)` reads `data_generations` (None without the table: nothing is remembered). Triggers bump
  `inventory` (inventory_records, scan_roots, inventory_path_history), `identification`
  (identification_candidates, review_decisions, provider_results), `cover_journal`
  (artwork_transaction_events, reviewer_decisions, reviewer_decision_events, the
  `reviewed-cover-retries-v1` app setting), `cover_facts` and `audio_quality` on every insert,
  update and delete. **Read them before the data** they key: a commit in between leaves newer
  data under older counters (one extra read later), never the reverse. A rolled-back write never
  shows its bumps to another connection; reads inside a rehearsal (whose writes are rolled back)
  are never remembered. Migration 0197 also stores two writer counters in this table.
  `next_generation` advances `decode_full_saves` or `comparison_saves` within the transaction
  that saves that batch. Neither counter participates in the view cache keys.
- **The album cache** (`application/album_index.AlbumReadCache`, `ALBUM_CACHE`): keyed by the
  engine (weakly, one database at a time) and `CACHE_GENERATIONS` (`inventory`, `cover_journal`,
  `cover_facts`). Keeps the Library's index and up to 8 text searches' indexes
  (`read_album_index`), the per-record facts (`RecordFacts`), up to 4 indexes' `AlbumFacts`
  (`read_album_facts`, grouped from the per-record facts by `album_facts_from`) and up to 4
  `AlbumSelection`s (`ALBUM_CACHE.selection`, used by `list_albums`). Concurrent callers of one
  read wait for the first. Rules (settings) key the selection, not the reads.
  `clear_album_caches()` forgets everything (tests, measurements).
- **The Duplicates memory** (`automation/duplicate_audit_memory.AuditMemory`, `AUDIT_MEMORY`): the
  library read (`LibraryLoad`: rows, clusters, album and folder indexes) keyed by
  `LOAD_GENERATIONS` and the grouping settings; each page's result keyed by `PAGE_GENERATIONS`,
  `credits_audit.journal_generation`, the whole settings document and the page's arguments, and
  checked against the identity (`duplicate_copies.file_identity`: size, modification time, file id,
  volume) of every file the comparison read (`FileReader.touch`, the profiles' analyser), taken
  before the read; a page whose files changed while it was compared is not kept. Results are deep
  copies. One database at a time; reports of the whole library are never remembered.
  `forget_audit_pages()` / `clear_audit_memory()` for tests.
- **File checks** (`application/file_checks.FileCheckMemory`, table `file_check_memory`): the audit
  operation gives its `FileReader` one (`checks`); `hash_file`, `payload_digest`,
  `measured_fingerprint` and `integrity_check` (audit mode) recall a row whose identity (`lstat`
  size and modification time; for integrity also the inventory record's) and `CHECK_VERSIONS`
  match, else measure and `remember` when `may_store` (the service's `derived_writes_allowed()`)
  and the file kept its identity during the read. Removal plans build their readers without one.
  `prune_file_checks` forgets rows of paths the inventory no longer holds.
- **Video tracks** (`application/video_tracks.VideoTrackIndex`, kind `video_track` of
  `file_check_memory`, migration 0135): whether a file holds a video track, which Duplicates
  leaves out under Files with a video track in Duplicates = Leave out. Decided once per file
  version, cheapest first: a stored integrity finding that names a video track
  (`VIDEO_FINDING_CODES`), this process's memory (`MEMORY`, by normalized path, size and
  modification time), a remembered row matching the inventory record's size and modification
  time (one query per 500 paths, no `lstat`), else a bounded read of the track list
  (`VIDEO_TRACK_READERS`, by media format; MP4/M4A: `audio_integrity.mp4_video_tracks`; WMA: the
  ASF header walk, `asf_media.read_asf_layout`), eight at
  once with the comparison's progress, remembered when `may_store`. Removal plans and the
  batches preview build theirs with `remember=False` (they read their files again). The SQL
  form `video_track_sql` / `video_track_condition` feeds the look-alikes counts and the Library's
  `video_track` filter (which also lists this process's own finds, for a read-only window).

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Genres: junk genres, the genre rules and the genre repair](genres.md) · Next: [Duplicates](duplicates.md)
