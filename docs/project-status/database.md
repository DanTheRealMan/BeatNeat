# Database

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Desktop](desktop.md) · Next: [Providers](providers.md)

| Capability | Current behavior |
|---|---|
| Library check-up | Derived counts and dirty ID ranges are transactional with the inventory and fingerprints. Downgrading discards these counts. |
| Schema | SQLite with 167 Alembic revisions to `0199_cover_facts_matroska_reread` and plain SQL CHECK constraints. Database triggers guard append-only History and the custom-column export generation. |
| SQLite library | The bundled pysqlite3 is the single SQLite library, with Python's own as a self-tested fallback (`sqlite_library`, `system.sqlite_status`, `system.sqlite_update_check`) |
| Writer lease | One writer at a time, including a one-shot terminal change. A local writer keeps its place through sleep. |
| Backup and restore | `maintenance.database.backup`, `.preview_restore` and `.restore` with verified, staged, atomic promotion |
| Retention | `maintenance.database.preview_prune` / `.prune` thin superseded research runs and expired cache |
| Compaction | `maintenance.database.compact` writes a verified `VACUUM INTO` copy, or (`at_next_start`) schedules the compaction the next start applies while nothing else has the file open: copy, check, swap, previous file kept |
| Compressed storage | The large stored documents (change journals, provider results and cache, fingerprints, execution snapshots) are stored compressed losslessly and each fingerprint once (`database_compression`, on by default); `maintenance.database.compress.preview` / `.execute` convert older rows in verified, stoppable chunks; the desktop's Make the database smaller… compresses and schedules the compaction for the next start |
| Statistics history | The writer keeps snapshots of the Library's statistics (daily, after a scan, after applied changes, on request) for the Home charts and Analytics: `library.statistics.snapshots.list`, `.get`, `.take` and `library.statistics.trend`; retention `library_statistics_retention` |
| Network paths | Read-only URIs work for network and mapped-drive database paths |

<details>
<summary>Database: finer rules</summary>

- **Upgrading from 0.8.66.** Nine revisions add measurement votes and decoder
  evidence, Navidrome follow-up, journals for playlist files and album covers, waiting
  changes and folder file conflicts, the AI app access choice and two provider indexes.
  The settings profile stays at version 108. Keep a [verified backup from before the
  update](../beatneat-upgrade.md#going-back) to use the earlier program again.
- **Review evidence.** The queue uses a compact copy of release information. A change
  to the source invalidates that copy. Each start checks a limited set of copies in
  the background, continuing where the last check ended.
- **Trigger checks.** On opening the database, BeatNeat checks for required triggers.
  When a trigger that keeps Review's release information current is missing, the writer
  restores it and clears the derived rows in one transaction. If the database is busy,
  maintenance retries. Review reads the original recording documents in the meantime.
  System status and the doctor command list missing triggers.
- **Spelling indexes.** Desktop and server writers check these after startup. Changes to
  the inventory, an upgrade or a restore make the full check due again. It also runs
  at least weekly. The desktop lets Review load first. The check yields to foreground
  work and refreshes the queue after a repair.
- **Earlier migrations.** Selected revisions include
  - `0063_artist_name_authority`
  - `0064_file_apply_decision_index` (index `ix_file_event_apply_decision`, partial on
    `transaction_kind = 'file_apply'`, used by `latest_blocking_apply_for_decision` and the
    trigger `trg_file_apply_single_live_decision`: one approved decision authorizes one Apply)
  - `0065_plex_artist_repair_events`
  - `0066_reviewer_decisions`
  - `0067_operation_runs`
  - `0068_compact_bulk_file_events` (a bulk Apply/Undo event's repeated intent lists stored as
    `"same_as_intent"`; reads restore them; upgrade re-encodes only byte-exact events; downgrade
    restores every byte)
  - `0069_research_retention_log`
  - `0070_foreign_key_child_indexes` (`provider_lookup_jobs(cache_entry_id)`,
    `provider_results(provider_lookup_job_id)`)
  - `0071_tranche_jobs`
  - `0072_inventory_header_duration`
  - `0073_audio_quality_profiles`
  - `0074_plex_repair_journals` (VA split and playlist repair journals)
  - `0075_portable_guards_indexes` (portable trigger messages, indexes, the `batch_refusal_memory`
    table)
  - `0076_tranche_item_verification` (pilot items may pass `already_as_decided`)
  - `0077_cleared_fields_regroup`
  - `0078_mp2_conversions_agent_matches`
  - `0079_duplicate_user_data_carries`
  - `0080_unsupported_media_files`
  - `0081_poster_riff_repairs`
  - `0082_library_statistics_snapshots` (the library statistics snapshots)
  - `0083_cover_facts` (each track's embedded picture facts for the Albums view)

  Earlier revisions include `0050_identification_fingerprint_reuse_index`,
  `0051_provider_retry_inventory_join_index` (`inventory_records(current_fingerprint_id, id)`),
  `0052_candidate_release_positions`, `0053_writer_lease`, `0054_audio_repair_receipts`,
  `0055_transaction_event_time_indexes`, `0056_written_twin_lookup_indexes`,
  `0057_artwork_recovery_roll_forward`, `0058_lossless_conversion_events`,
  `0059_duplicate_recovery_event_shape`, `0060_duplicate_recovery_lookup_indexes`,
  `0061_plex_album_merge_events` and `0062_plex_playlist_carry_events`;
  [development.md](../development.md) lists the whole chain.
- **Portability.** The floor is SQLite 3.37.2: triggers raise literal messages, a static portability
  scan guards new SQL, and an `octet_length` fallback exists; CI prints its SQLite version. Every
  foreign key's child columns lead an index (a schema-wide test holds it), so deleting a cache entry
  never scans every lookup job. The guard `protect_provider_lookup_history` allows deleting a
  provider lookup job only when no attempt or result names it.
- **Bundled SQLite.** A release monitor and a staged, verified, reversible update
  (`sqlite_auto_update`: `automatic`, `notify`, `off`); `scripts/check_sqlite_package.py` checks the
  bundled package.
- **Writer lease** (renewed every 20 s). A second server runs read-only and names the holder.
  It waits for a local writer to let go or exit, even after a long sleep. Remote and older
  leases expire after 90 seconds. Server startup recovery never runs while the
  server is read-only, and a recovery error never stops the server. A due schema upgrade is
  refused while another live process holds the lease (0.8.37, `MigrationRefusedError`): the
  desktop says so and exits, the terminal and the servers print it and exit 2, and nothing is
  changed.
- **Faster starts.** An up-to-date database opens without the migration chain and without the
  whole-database `PRAGMA foreign_key_check` (run once after a migration, or with
  `--foreign-key-check`). Startup recovery remembers recovery-required entries judged and left as
  they were (`recovery-judgments-v1.json`, keyed by the rules, the journal and the files' `lstat`)
  and skips them while unchanged, re-judging at least every 7 days; it never resolves anything by
  memo.
- **Network database paths.** Every read-only SQLite URI is built by `db/sqlite_uri.sqlite_file_uri`
  (`file:////server/share/...`), because SQLite rejects a `file://server/...` authority; compaction
  creates a missing target folder and publishes its copy without hard links where the file system
  has none.
- **Backup and restore.** A backup captures committed SQLite/WAL state and verifies integrity,
  supported schema, byte size and SHA-256. A restore is copied and staged while live, then
  revalidated before the next database open with an automatic committed rescue backup and atomic
  promotion. The automation servers apply a scheduled restore at start when they hold the writer
  lease (postponed and reported in `database_restore` and on stderr while another process holds it);
  `automation restore-apply` applies it with nothing running. A scheduled compaction (0.8.36) is
  applied at the same starts, after a restore, while no other connection has the file open.
- **Retention.** `maintenance.database.preview_prune` (read-only) selects superseded research runs
  older than `older_than_days` (30) plus expired provider cache and saves the exact plan;
  `maintenance.database.prune` removes or thins the plan's still-eligible runs, re-checking every
  rule per transaction, with an append-only log; it reports the research runs handled, then the
  expired cache entries removed, after each transaction. Decisions, journals, reviewer decisions,
  receipts and path history are never touched. Submitted through `operations.runs.submit` it answers
  at once, and `operations.runs.get` / `automation runs wait` show its position.
- **Compaction.** A free-space check (used pages plus 5 % and 256 MiB) precedes the verified
  `VACUUM INTO` copy.
- **Throughput.** Indexes for per-track scans, single-flight caches and refreshed query-planner
  statistics (`system.activity` `database_statistics`; a bounded refresh of the tables a migration
  names in `ANALYZE_AFTER` after it runs). The file and cover journals are searched by their plain
  lookup columns (the Review decision, the source's size and SHA-256), each through its index named
  with `INDEXED BY`, so an Apply's decision checks take about 1 ms whatever the statistics say
  (migration 0096). The whole Review queue loads in one query
  (`list_full_queue`, also used by Approve All, rechecks, the server and cover cohorts);
  restart-safe Undo is decided over five columns (`db/undo_eligibility`); recovery-attention queries
  are grouped; recent lists are sequence-first; provider-cache statistics are counted in SQL. A
  300,000-record SQLite/UI paging and global-sort proof plus one-million-entry discovery and
  10,000-member duplicate-group bounds are part of the performance tests. SQLite fingerprint,
  provider-cache and artist-alias writes use atomic conflict handling; commits stay serialized.
- **Triggers.** SQLite triggers reject malformed raw-SQL event children and any mutation of
  append-only history.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Desktop](desktop.md) · Next: [Providers](providers.md)
