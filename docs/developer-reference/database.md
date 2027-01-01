# Database, migrations and retention

**[Developer reference](../developer-reference.md)** · Previous: [Desktop UI](desktop-ui.md) · Next: [Providers and network](providers-and-network.md)

SQLite through SQLAlchemy and Alembic, with append-only journals guarded by triggers, a bundled
SQLite library, a writer lease and sanctioned retention. Every table and column, its relationships
and the features that write and read it are in the [data model and data
dictionary](../data-model.md), generated from the schema by `scripts/data_dictionary.py`.

**Migrations under a live writer (0.8.37, part LA).** `engine.upgrade_database_to_head` reads the
stored revision first. When an upgrade is due and `writer_lease.live_other_holder` names another
live process (`live_holder_record` without this process), `_refuse_upgrade_under_live_writer`
raises `writer_lease.MigrationRefusedError` (the holder, `stored` and `head`) before anything is
written. `ui/app.launch_app` shows it (`show_migration_refused`, exit 1) and `cli._run_automation`
prints it (exit 2); `sqlite_library.file_of_database` parses the engine URL.

**Counting the library.** A count never spells its own scope. `db/inventory_scope.library_files`
gives the conditions and `library_filter` the same as an inventory filter; `db/left_out_files`
counts the files that no check can open. `tests/unit/test_v0910_one_library.py` adds files that are
not in the library and asks every read-only operation, Home, Tools and the check-up again: an answer
that changes has a scope of its own. An operation that may differ is named there with its reason.

A run, a plan, a vote and a group use the same scope: `library_files`, or `library_sql` in a
statement in plain SQL. `intake=True` adds the intake folders, for what BeatNeat prepares by itself
and for votes. `companion_filter` tells which files may join a song in one album or one cover.
Files and folders that a person names need no scope. `tests/unit/test_v0910_one_library_runs.py`
lists what each run takes; `PLANS` in the test above compares their plans.

**Comparing names.** `lower` in SQLite knows only A to Z. Use `db/folded_text`: `name_key` for an
album or artist key, `contains_text` for a search and `folded_name` for the same in Python.

**Interrupted file operations.** Revision `0181_pending_file_recovery` indexes an open
journal head by family and operation. A nonempty volume marks a deferred check of that
specific event. Advancing the journal removes the old entries. The index supplies candidates
only. The writer reloads the receipt and verifies the files before settling a Rename, tag
change, Bulk Apply, cover change or reviewed sidecar, including Undo. The index excludes remote
artist uploads. A failed drive probe, a transient read error
or a locked library keeps the operation open. `application/recovery_availability` gives each drive
five seconds, once per recovery run, and looks again directly before a final "recovery required".
A drive whose top folder may not be listed counts as there; its files decide (`refusal=True`).
Before another write it gives a drive 0.1 seconds and remembers for 30 seconds that it was away.
Missing files on an answering drive still go through the usual evidence checks.

The 0181 upgrade changes no existing table or row, so it skips the foreign key check of the
whole database.

The 0181 downgrade protects changes waiting for a drive, the recovery records of an
interrupted Rename, a person's mark on a waiting change or a
stopped Rename, and the list in Activity that says where a recovery put extra copies. Nothing
empties that list, so such a library goes back only by restoring the backup from before the update.
A library from before 0181 has no waiting changes.

**Marks.** A waiting change that a person marks as resolved keeps its journal as it is. The mark is
a row of `waiting_change_marks`; a trigger takes the change out of `pending_file_recovery` in the
same statement. The database requires the exact waiting volumes, each once. It refuses even a
closing journal event while the mark stands. Undo restores the same entries at the same event,
with the recovery steps recorded before the mark. Decisions about a *stopped* Rename (marked as
resolved, or superseded by a later finished change) are rows of `filename_recovery_events` from
position -4 down.

An open batch protects each song and its restores. The file journal links every Undo to its
parent Apply, including a restore started during rollback or retried under a new operation ID.
Mark the batch before marking a song. Undo of the batch mark also reopens its marked file changes.
Marks in other journals stay in place.

Home's **Try again now** and `history.file_recovery.retry` use the same writer-only path.
The operation ID must select exactly one waiting entry. A retry cannot claim a live write.
The path guard retries a waiting change only when a new write touches one of its paths.
At the end of startup, `remember_unsettled_changes` records the IDs of operations still open
and any file checks that failed individually. The writer checks those IDs against the current
journals before changing a matching file. This keeps an interrupted change with no deferred
volume from being overwritten. A completed retry, a later proven resolution or a person's
mark releases the path. If the startup index read failed, the guard checks all open heads.
This includes local folder files. They use their own recovery and settlement journals,
so a song or batch resolution cannot retire them.
It refuses paths belonging to a waiting group before attempting any individual check.
For Bulk Undo a committed file and its matching `MEMBER_UNDONE` release that member's
paths. The same paths can still belong to another unfinished member. Marking a waiting
Bulk Undo pauses its open file restores in the same transaction. A retry with a new
operation ID still belongs to its original Apply parent.
Only startup and an explicit retry can continue that group. For older terminal Bulk Undo
entries, the repository and SQLite require each committed Undo to name its original
member before recording completion. Another committed Undo of the same member counts in place of a
recorded one that never began or that closed without writing. An incomplete terminal entry never
resumes file work.

**Navidrome scan positions.** Revisions 0180 and 0184 add a zero to the starting
positions and any existing covered positions of every connection, including disabled
ones. Empty-journal downgrades remove only the corresponding key. Scan verification
uses the event sequence at the snapshot boundary. An album image write or Undo and
a sidecar restoration or Undo carry the target of the original plan. Keeping a file
changes no bytes and creates no pending scan.

**Local file conflicts.** Revision `0184_reviewed_sidecar_settlement` keeps each original
`RECOVERY_REQUIRED` receipt intact. The sidecar settlement journal binds one choice to the
family, operation, sequence and target of that receipt. The insert guards on the four journals
reject replacement through an existing row ID or operation step, including SQLite
`INSERT OR REPLACE` with recursive triggers off. The local families are Plex NFOs, artist
folder images and Kodi album cover files. Plex uploads use a different protocol.

The latest preview binds both the present file or its absence and the verified original backup
or its absence. Missing evidence for a required backup never proves that the folder was empty.
`KEPT` records the verified current state and frees the target. A restore records intent before
preparing any files, retains the displaced bytes, publishes without replacement and verifies
the result before `SETTLED`. Only then can an ordinary write use this target again. Undo verifies
the target, retained bytes and lack of a newer write. The 0181 projection follows interrupted
restore and Undo steps as `sidecar_settlement`. A read failure leaves the step open. A fresh
conflict returns to Activity for another choice.

After a verified data-folder move, `active_backup_path` resolves the backup root through
`platform_paths.managed_path`. The journal keeps each original path. Settlement validates
that path against the parent before using the current location to check the file's identity
and bytes. Activity, space limits, recovery probes and Undo use the same current location.
The sidecar and its temporary files stay in the music folder.

During a write or Undo, a failed exclusive create at a staging name proves that another
writer owns that file. The receipt records its path in `kept_stage`. A restart
without this evidence still checks an interrupted stage against the planned bytes.

Downgrading through 0184 requires the settlement journal to be empty, including previews.
The migration reinstalls the earlier guards on downgrade and leaves the three older journals
intact in both directions.

<details>
<summary><strong>The frame trim's pending receipt and the kept-original reason</strong></summary>

Migration `0165_repair_receipt_pending` (0.8.64, above `0161_approval_restore_events`) changes two
things.

**`audio_repair_receipts`** gets four columns and an index:

| Column | Meaning |
| --- | --- |
| `state` (`TEXT NOT NULL DEFAULT 'done'`, a CHECK of four values) | Where the repair is (below) |
| `projection_pending` (0 or 1) | The Library row has not followed the file yet |
| `before_modified_time_ns` | The file's modification time before the trim |
| `after_modified_time_ns` | Its modification time before the last Undo began |

`uq_audio_repair_receipts_open` allows one open receipt (`pending` or `undo_pending`) per path.

**The states:**

- `pending`: written by `AutomationService._trim_final_frame` through the trim's `before_changes`
  hook, before the backup, the staged copy or the swap. It names the backup (`backup_path`), both
  SHA-256 values and the trimmed bytes.
- `done`: finished after the swap (`AudioRepairRepository.finish`). Every receipt written before
  0165 reads as `done`.
- `rolled_back`: settled without the trim (`roll_back`). `undone_at` is set too, so the readers
  that skip undone receipts skip it. Its backup is kept only when the file at the name is not
  proven to be the original.
- `undo_pending`: an Undo's swap began (`begin_undo`). `finish_undo` makes it `done` with
  `undone_at`; `cancel_undo` makes it `done` again, the repair still in effect.

**Settling a trim** (`truncated_frame_repair.resolve_pending_trim`, through
`application/frame_trim_receipts.settle_receipt`), from the receipt's own evidence:

- the repaired bytes at the name: finished. When the journal has another finished repair with the
  same bytes before and after (`swap_owner`), and this trim's private folder does not hold the
  original it moved aside, the swap is the other one's: rolled back;
- the original at the name: rolled back (the trim's staged copy and a duplicate in the private
  folder are deleted);
- the name free, with the file the swap moved aside in `.{operation}.frame-retired`: it goes back,
  never over a file, and the receipt is rolled back;
- the name free and that folder empty: the file was moved or removed since, so start-up leaves it
  (unresolved). Undo (`put_back_from_copies`) puts the original there, from the verified backup,
  else rebuilt from the staged copy and the trimmed bytes, proven by `before_sha256`;
- another file at the name: unresolved, with what the swap moved aside left where it is. With
  nothing moved aside, the bytes prove neither outcome, so nothing is recorded, except for a swap
  the running process saw refused (`swap_refused`): rolled back, its backup kept;
- the folder can't be reached (a NAS that is off): unresolved.

**Settling an Undo** (`resolve_pending_undo`) follows the same rules on its own names
(`.{operation}-undo.frame-retired` and `.{operation}-undo.frame-restore`). The original at the name
is undone. The repaired bytes there, or put back there, mean the repair is in effect again.

**One intent per file:**

- `active_intent(path)` lets one trim, Undo or settling of a file run at a time in the process,
  whichever way its folder is spelled. Another is refused (`SourceBusyError`, "still running"), and
  start-up recovery skips it.
- A trim or an Undo first settles every other open receipt of its file, and does what it owes.
  One that can't be settled refuses the new one.

**The projection.** Settling sets `projection_pending` in the same transaction. `complete_receipt`
does what is owed and then clears it, so a stop at any step is retried at the next start:

1. **The bytes are proven** (`proven_identity`): read through one open file whose identity
   (device, file number, size, time, a regular file and not a reparse point) is the name's before
   the open and after the close, as the audit compares its open file. A file put at the name
   before the open or after the read is not proven. Windows refuses to replace a file while it is
   open. The proof (`ProvenFile`) is the size and time the Library knows, and the device and file
   number. Another file can have the same size and time, so every later step that relies on the
   proof first checks that the name still holds that very file (`still_proven`).
2. **The Library row** takes the file's size and time, keeping its evidence and identification
   runs, only when it still has a size and time the receipt recorded, before the repair or before
   its Undo. Then the file is audited again. The name is checked before the row changes, before
   the audit and after it. The audit is told the proven file's device and file number
   (`expected_files`): another file at the name is not read, and nothing is saved for it.
   A file with no row (not scanned, outside the Library folders, another spelling of its name),
   or whose row knows another snapshot (a touched file; a folder no scan visits any more), is
   audited in memory the same way, told the proven file. Nothing is saved, and the row is left
   to the scan. The scan stores `path.stat()`'s size and time, and the proof compares `lstat()`
   with the open handle's: on local NTFS and on an SMB share they agree (the same size, time to
   the 100 ns, device and file number), so no tolerance is needed.
   `_project` says what happened:
   - `judged`: the audit judged the file (and, with a row that knows it, was recorded). Only a
     positive answer counts: `AudioIntegrityResult.fully_judged`, set only when every read the
     audit needed finished. That is the bounded samples, and the parser's tag and technical reads
     (`InspectionResult.reads_complete`: the readers note each I/O error they swallow in
     `audio/read_failures`). A file that is no audio is still a verdict;
   - `audit_pending`: anything else. Nothing was recorded (the storage did not answer, or it was
     another file), or a read failed, here or in the parser;
   - `changed`: the name no longer holds the proven file.
3. **The moved-aside original goes.** A trim with a receipt keeps the original its swap moved
   aside in `.{operation}.frame-retired` until the receipt is finished, so a stop just after the
   swap still has this receipt's own proof that it took the name: settling a finished trim keeps
   it too. `release_moved_aside` deletes it now, only after `judged`, when the file at the name
   rebuilds it (the repaired file with the trimmed bytes, or after an Undo the original) and is
   held while it goes. The backup never stands in for that file: a receipt without the trimmed
   bytes keeps the moved-aside original.
   - A missing original is done. Another file at its name is left, and the debt closes.
   - Its bytes are read through one open file, and each attempt to delete it first checks that
     the name still holds that very file. Another file put there meanwhile is left.
   - A look at the name or a deletion that fails now raises (a sharing violation after short
     retries), and keeps the debt.
   - Its folder goes too when it is empty. A folder that still holds another program's file, or
     can't be removed now, stays; it does not keep the debt.
4. **The backup** that **Backup strategy** does not keep is released, only after `judged`, and
   only while the name still holds the proven file. A backup the policy refuses to delete
   (`BackupPolicyError`) stays on purpose.

**The last full copy.** With *Database history only*, the backup or the moved-aside original can
be the last full copy of the original: after it, the original is the repaired file plus the
trimmed bytes. So every release runs inside `held_proof`: the copy it relies on is proven again
through an open handle that, on Windows, no other program can get past to write, rename, replace
or delete it, until the copy is gone. Where files can't be held (`files_can_be_held`: not
Windows), no full copy goes: both stay, and the debt closes. If the stream can't be built, the
handle is closed at once, so the file is never left held.

**A step that waits is shown.** `owed_cleanups` lists the settled repairs that still owe their
step. The desktop's notice in Needs you (`ui/repair_cleanup_controller`) says why, that both
copies are kept, and offers **Try again now** (`retry_frame_trim_cleanups`) and **Keep both
copies** (`keep_copies`: the debt closes and both copies stay). Keep reads the file first,
before its database transaction: when the name holds the file the receipt proves
(`proven_identity`) and the row knows that very snapshot, a failed saved check goes back to not
checked (`forget_failed_audio_integrity_if_current`), so the next audit reads it again. A clean or
judged check, or one of a file written since, stays. While another program holds the file
without sharing it (Python's open reports that as "permission denied"; `filesystem_safety
.file_in_use` asks the system for the sharing or lock violation), Keep tries the proof four times
over about 1.5 s, then raises `FileInUseError` and changes nothing; the service turns it into a
plain refusal, and the notice is read again. Access denied for good, or another read error, is
no busy file: Keep goes ahead and the failed check stays. Activity's row says "cleanup waiting", and
the Library's repair and Activity's Undo say so too. The desktop reads the list again after the
start and after every step that may start or end a cleanup: a frame repair, its Undo, a Full Auto
run, and an Apply that planned a final frame repair, done or put back (`check_repair_cleanups`).

**No copy goes without a judged audit.** Steps 3 and 4 run only after `judged`. The debt stays,
with both copies, on `audit_pending` and `changed`, when the bytes at the name are not
the receipt's (written again, replaced, gone), when the proven file is no longer at the name
before a release, on any error (the database is busy, the file or a copy can't be looked at, read
or deleted now) and when the folder can't be reached. The result says so
(`projection_pending`).

Who settles it:

- start-up recovery, the desktop (`ui/app.run_startup_recovery`) and the servers
  (`transaction_recovery.recover_media_transactions`, `frame_trims_resolved` and
  `frame_trims_unresolved` in the summary): `recover_pending_frame_trims`;
- `audio.repair.undo` (`undo_truncated_frame_repair`): settles first, then undoes a repair in
  effect; an unresolved one refuses with the reason;
- a trim or an Undo refused in the middle of its swap, at once.

Readers of finished repairs read `state = 'done'` only: the repair chain, the tranche checks,
recent file changes, written twins, media server receipts and the tool states. Activity shows an
open receipt with its Undo, and a rolled-back one as stopped. Library history counts every
receipt but a rolled-back one.

**`ORIGINAL_RECOVERED` after itself** in `audio_repair_events`, `mp2_container_events` and
`riff_mp3_repair_events` (`media_repair_journal.KEPT_IN_RECOVERY`). A repair that stopped and cannot
be settled yet journals why (`MediaRepairs._stays_open`): the message in plain words, `problem`, and
the same files Undo reads. Until 0.9.0 the details also had `kept_in_recovery` and `rollback`. The
three insert guards are made again with the new transition; nothing else in them changes.

- **A retry completes:** a column is added only when missing; the index and each guard are dropped
  if present and made again.
- **Downgrade:** `refuse_downgrade` refuses while a receipt is open or owes its projection (checked
  before the downgrade's first step). Rolled-back receipts are deleted, the index and the columns
  are dropped, and the guards get their former transitions back.
- `tests/unit/db/test_repair_receipt_pending_migration.py` checks the round trip, the CHECKs, the
  index, the three guards against the specs, the refusals and the retry. The older revisions'
  tests check their guards against the specs without the new transition (`as_before_0165`).
- Tests of the receipts: `tests/unit/automation/test_v0864_frame_trim_pending_receipt.py` and
  `tests/unit/automation/test_v0864_repair_receipt_ownership.py`.

</details>

<details>
<summary><strong>The Genres over time indexes and the database's identity</strong></summary>

Migration `0160_genre_history_index` adds two indexes and one settings row:

- `ix_inventory_genre_history` on `inventory_records` (`status`, `normalized_path`, `filename`,
  `year`, `date`, `discovered_at`, `artist`, `album_artist`, `album`, `genre`, `genres`);
- `ix_candidates_applied_original` on `identification_candidates` (`status`,
  `inventory_record_id`, `original_release_date`).

They cover Genres over time's two reads (`application/genre_history/cube.read_statement` and
`original_statement`).

- SQLite answers both reads from the indexes alone, covering index scans, and never walks the
  tables' pages.
- Size: about 45 MB and 15 MB on a 150,000-track library, against about 650 MB of track pages and
  the matches' scattered rows.
- The first figure on a fresh production copy out of the operating system's cache: 112.6 s
  without them, 7.1 to 32.8 s with them (three fresh copies, depending on the other work on the
  disk). What remains is the tracks index's 11,700 pages, read 4 KB at a time.
- Upgrading builds them once: 5 to 7.5 minutes on that copy when it is not cached, most of it
  the matches' index (+63 MB to the file).
- Writes pay for it only when one of these columns changes.
- **A retry completes.** Until 0.9.9 each `CREATE INDEX` was committed on its own. When the
  second failed, the first stayed while the database was still at 0150. So each index is made
  only when it is missing: one of the same name and definition (table, columns, neither unique
  nor partial) is kept, and one of the same name and another definition is dropped and made again.
- **`database-identity-v1`** in `app_settings`: `{"version": 1, "id": <random>}`, made once.
  - Genres over time keeps its remembered reads (in memory and in the cache folder) under it, the
    file's own identity (volume, file number, creation time) and the change generations.
  - So another database at the same path, even one copied over the file in place, is read
    again.
  - Copies of a database keep the identifier, and their change generations tell them apart.
  - The downgrade removes the row.
- `tests/unit/db/test_genre_history_index_migration.py` checks:
  - the round trip and the query plans;
  - a retry after the second index failed;
  - an index of the same name and other columns;
  - the identity row.
- It follows 0.8.63's `0150_media_server_follow_up` (it was built on 0.8.62's
  `0136_browser_apply_consent`; its number stayed 0160).

</details>

<details>
<summary><strong>AI evidence tables</strong></summary>

0.8.37 part AI (migration `0099_ai_evidence`; `db/ai_evidence_repository.AiEvidenceStore`, raw
SQL, no ORM model). Evidence only: no write authority reads them.

- **`ai_research_reports`.** One answer per (`track_key`, `provider`, `model`, `prompt_version`)
  (`uq_ai_research_reports_identity`): the track key is `domain/ai_evidence.track_key` (the tag
  values, the length to the second and, when sent, the file and folder names). `dossier` is the
  exact text sent; `document` the parsed report (JSON); `status` `answered`, `unreadable`,
  `refused` or `failed` (asked again by the next run); `inventory_record_id` the asking track
  (`SET NULL`, index `ix_ai_research_reports_inventory`).
- **`ai_cover_readings`.** One reading per (`image_sha256`, `provider`, `model`, `prompt_version`).
- **`ai_evidence_spend`.** One row per request sent (paid or local): tokens, web searches,
  `cost_microusd` and the UTC `month` (`ix_ai_evidence_spend_month`), for the monthly and run
  budgets. Rows are only ever added. The optional `ai_evidence_monthly_ceiling_usd`
  also counts AudD reservations for the same UTC month (`reserved_at`), excluding only
  confirmed uncharged results. The writer holds `paid_budget.PAID_REQUEST` during the
  AI budget check, request and spend commit, or the AudD check and reservation. AudD
  still checks its independent cumulative limit in the database. No profile can raise
  or remove this computer's combined limit.
- Plain CHECK constraints only (statuses, providers, lengths, `json_valid`, non-negative counts).
  The downgrade drops the three tables (answers can be asked again).

</details>

## Recognition attempt receipts

`track_recognition_attempts` reserves a paid recognition attempt before dispatch. The caller
must verify the source and clip SHA-256 digests and commit the receipt before sending a request.
The receipt holds the source path, byte size and modification time, both digests, the provider
identifier, quoted cost and overall cap as integers in millionths of USD, the quote's source and
date, the terms version and the reservation time. SQLite checks the inventory path, size and
modification time when accepting the reservation. An AudD reservation must fit the overall cap
alongside all other charged and uncertain attempts.

The inventory ID and original discovery time identify the track. A later scan of the same row
cannot reserve again, even with a different source or provider. Inventory removal preserves the
receipt. If SQLite reuses the ID with a new discovery time, the new row is a separate track.
A reservation consumes the attempt through restarts and inconclusive outcomes.
`track_recognition_results` holds one outcome for that reservation. AudD's confirmed uncharged
outcomes free the money for a different track. Update, delete, replacement and recording a result
without an attempt are refused. Downgrade is allowed when no receipts exist.

<details>
<summary><strong>Compressed stored documents and fingerprints stored once</strong></summary>

`db/compressed_text` stores a value over 512 bytes of UTF-8 as a BLOB
(`MCZ` + zlib) and decodes it on read; `COMPRESSED_COLUMNS` names the columns,
`CompressedText` is their `TypeDecorator` and `mp3_cleaner_document` the SQL function (registered
by `register_sqlite_validation_functions` and by an `Engine` connect hook for every SQLite engine
of the process). `database_compression` (applied by `UserSettingsRepository.load`/`save` through
`set_compression_enabled`) decides whether new writes compress; reads never depend on it.

- **Journals** (`file_transaction_events`, `artwork_transaction_events`): models map
  `payload_text` (column `payload_document`), `payload_compressed` and the lookup columns
  (`manifest_decision_id` or `review_decision_id`, `before_size_bytes`, `before_sha256`); the
  hybrid `payload_document` stores (compressed when that applies, with the lookup fields) and
  reads either form, and its SQL expression is `COALESCE(payload_document,
  mp3_cleaner_document(payload_compressed))` (`journal_document_sql` for raw SQL). Since 0.8.36
  (migration `0096_journal_lookup_columns`, part JX) every event carries its lookup columns (the
  migration filled the older ones; `trg_file_event_lookup_columns` and
  `trg_artwork_event_lookup_columns` refuse an event whose columns are not its payload's fields),
  and every lookup reads only the columns, through their partial indexes named with `INDEXED BY`:
  `activity_repository.apply_events_of_decisions`,
  `FileTransactionEventStore.latest_blocking_apply_for_decision`, `WrittenTwinRepository`,
  `duplicate_copies._REVIEWED_WRITES`, and the triggers `trg_file_apply_single_live_decision` and
  `trg_artwork_apply_unique_decision_stored`. The JSON expression indexes of 0056 and 0064 are
  dropped (they indexed NULL for every compressed payload); `uq_artwork_apply_review_decision`
  stays as a unique constraint.
- **Migration 0091** loosens the journals' CHECK (`payload_document IS NULL OR (<the old payload
  test>)`) and drops `NOT NULL` with `PRAGMA writable_schema` (each known table text matched whole,
  `schema_version` + 1, `table_info` and table `integrity_check` before the commit; any other text
  aborts unchanged). Triggers reading payloads are rewritten by a reversible text edit; the
  append-only guards gain `WHEN NOT (<the byte-identical move>)`; new triggers
  `trg_file_event_stored_payload`, `trg_artwork_event_stored_payload`,
  `trg_file_apply_single_live_decision_stored`, `trg_artwork_apply_unique_decision_stored`,
  `trg_inventory_fingerprint_shared_reset`; new indexes `ix_file_event_apply_decision_id`,
  `ix_file_event_committed_apply_before`, `ix_artwork_event_committed_apply_before`,
  `uq_artwork_apply_review_decision_id`. The downgrade decompresses the other tables first (one
  `UPDATE` each through its own `mp3_cleaner_0091_inflate`, then a count of BLOBs left) and
  restores the original texts byte for byte; 0.8.36 (part LM) rebuilds each journal once
  (`_rebuild_journal`: create under `_0091_downgrade_<table>` with the original text, copy with
  the payloads decoded, drop, rename, indexes and triggers again in their order, verified) instead
  of four `DROP COLUMN` rewrites. Test: `tests/integration/test_v0836lm_compressed_downgrade.py`.
- **Migration 0094** (0.8.36, part LM; number in `NUMBER`, found by name in its tests): the file
  journal's CHECK loses `mp3_cleaner_file_payload_valid(...) = 1 AND ` (writable_schema edit,
  `table_xinfo` / `index_list` / `foreign_key_list` unchanged) and the AFTER INSERT trigger
  `trg_file_event_payload_valid` runs the test; no CHECK, index or view calls an application
  function afterwards. The downgrade proves every row against the restored CHECK with
  `quick_check`. Head assertions in tests read `tests/migration_head.HEAD_REVISION`.
- **Migration 0097** (0.8.37, part SC; number in `NUMBER`, found by name in its tests): the
  partial index `ix_candidate_evidence_reopen` on `candidate_evidence (candidate_id) WHERE kind =
  'va_library_copy_reopen'`. `library.approved_contradictions.audit`'s reopen flags
  (`REOPEN_FLAGS_SQL`) name it with `INDEXED BY` (before: every proposed candidate's evidence was
  walked, about a minute on production's copy). No row changes; the downgrade drops it.
- **Fingerprints once**: `InventoryRecordModel.fingerprint` is a hybrid over `fingerprint_stored`
  (column `fingerprint`), `fingerprint_shared` and `shared_fingerprint_payload` (a column property
  loaded with the row); raw SQL uses `inventory_fingerprint_sql` /
  `inventory_has_fingerprint_sql`. `IdentificationWorkRepository.attach_fingerprint` stores once
  when compression is on and the fingerprint row holds the same text.
- **Conversion**: `application/database_compression.DatabaseCompressionService` (`TARGETS`, one
  chunk per write transaction, compare-and-swap UPDATEs, read-back verification).
- **Access audit**: `tests/unit/db/test_v08xz_document_access.py` scans every SQL string of `src/`
  for a raw read of a compressed column.

</details>

<details>
<summary><strong>Written-twin lookup indexes</strong></summary>

Migration `0056_written_twin_lookup_indexes` adds the partial expression indexes
`ix_file_event_committed_apply_source`, `ix_file_event_undo_parent`,
`ix_artwork_event_committed_apply_source`, `ix_artwork_event_undo_parent` and
`ix_audio_repair_receipts_before`. SQLAlchemy does not reflect expression indexes, so `models.py`
does not declare them. `WrittenTwinRepository` SQL uses literal kinds so SQLite can prove these
partial indexes. Since 0.8.36 (migration 0096) the two `_source` expression indexes are gone and
the lookups read the column indexes `ix_file_event_committed_apply_before` and
`ix_artwork_event_committed_apply_before` (0091) by name: with production's statistics SQLite had
chosen the event-type index and read every committed cover change (about 130 ms a lookup).

</details>

<details>
<summary><strong>Artwork event guard recheck</strong></summary>

Migration `0057_artwork_recovery_roll_forward` adds `RECOVERY_REQUIRED` -> `RECOVERY_CLEANUP_INTENT`
for an unresolved apply to `artwork_transaction_event_insert_guard` by rewriting the trigger text,
as `0037_recheck_file_recovery` does for the file recovery guard.

</details>

<details>
<summary><strong>Lossless conversion journal</strong></summary>

Migration `0058_lossless_conversion_events` creates the append-only lossless conversion journal;
its trigger enforces the transitions listed in `TRANSITIONS`.
`diagnostics._SUPPORTED_SCHEMA_REVISIONS` lists the revision.

</details>

<details>
<summary><strong>Damaged-source SQL filter</strong></summary>

`db.repositories.damaged_source_expression()` is SQL `json_each` over the stored findings, guarded
by `json_valid` / `json_type`, object rows only (`_fail_finding_exists(in_=, not_in=)`).

</details>

<details>
<summary><strong>Append-only journals</strong></summary>

Each feature journal is an append-only table with insert, update and delete guard triggers
(`<table>_insert_guard`, `<table>_update_guard`, `<table>_delete_guard`); the repository's
`TRANSITIONS` must agree with the trigger.

- `plex_album_merge_events` (`0061_plex_album_merge_events`, `db/plex_album_merge_repository.py`).
- `plex_playlist_carry_events` (`0062_plex_playlist_carry_events`,
  `db/plex_playlist_carry_repository.py`).
- `artist_name_events` beside `artist_name_authority` (`0063_artist_name_authority`,
  `db/artist_name_repository.py`).
- `plex_artist_repair_events` (`0065_plex_artist_repair_events`,
  `db/plex_artist_repair_repository.py`).

</details>

<details>
<summary><strong>The duplicate recovery journal</strong></summary>

`duplicate_recovery_events` holds library deletions and restores of duplicates and of folder
artwork. Migration `0059_duplicate_recovery_event_shape` makes the table's CHECK require
`$.message` and `$.source_path` with `COALESCE`, as `0058_lossless_conversion_events` does for its
table. Migration `0060_duplicate_recovery_lookup_indexes` adds
`ix_duplicate_recovery_event_kind_source` on `(transaction_kind, event_type,
json_extract(payload_document, '$.source_path'))` and `ix_duplicate_recovery_event_batch` on
`json_extract(payload_document, '$.details.batch_operation_id')`.

`DuplicateRecoveryEventStore` reads by operation (`load_operation`), by source path
(`completed_for_source`: the exact spelling through the index, then a folded comparison of the path
column) and by batch (`completed_for_batch`); `payload_path` keeps the JSON path a literal so
SQLite uses the expression index. `restore_duplicate`,
`recovery_attention._managed_duplicate_resolution` and `FolderArtJournal` use them;
`list_recent(artifact=...)` separates folder-art events for History.

</details>

<details>
<summary><strong>The Apply decision index</strong></summary>

`0064_file_apply_decision_index` added `ix_file_event_apply_decision` on
`json_extract(json_extract(payload_document, '$.manifest_document'), '$.decision_id') WHERE
transaction_kind = 'file_apply'`, the expression of trigger `trg_file_apply_single_live_decision`
and of `FileTransactionEventStore.latest_blocking_apply_for_decision`. Since 0.8.31 every payload
is compressed, so that index held NULL for every event; with statistics gathered after the
compression SQLite scanned the journal for each Apply's decision checks (an accepted intent took
8.5 s on production's copy). Migration `0096_journal_lookup_columns` (0.8.36, part JX) drops it:
the trigger and the lookup compare the decision column (`manifest_decision_id`, index
`ix_file_event_apply_decision_id`, named with `INDEXED BY` so no statistics can plan a scan), and
`trg_file_event_lookup_columns` keeps that column equal to the payload's decision on every event.
`tests/integration/test_v0757_apply_decision_index.py` proves the head's lookup and trigger use
the column index; `tests/unit/db/test_v0836jx_journal_lookup_columns_migration.py` proves the
rule unchanged on existing rows and the plans under production's statistics.

</details>

<details>
<summary><strong>Recovery payload keys</strong></summary>

`validate_file_transaction_payload` (which the database check calls) accepts the recovery keys
`interrupted_stage` (`INTERRUPTED_STAGE_KEY`), `superseded_by_file_operation_id` and
`superseded_by_chain` (`_validate_recovery_fields`), the journaled `tag_before_state`
(`TAG_BEFORE_STATE_KEY`) and the `failure` document (`failure_detail.validate_failure_document`).

</details>

<details>
<summary><strong>Portable trigger SQL and the minimum SQLite</strong></summary>

`0067_operation_runs.update_guard_sql` builds `operation_runs_update_guard` with one literal RAISE
message per illegal transition: an expression as RAISE's message needs a newer SQLite than the
minimum. `0075_portable_guards_indexes` drops and recreates the trigger with that SQL, so older
databases converge on it; the guard's decisions are unchanged, and the downgrade keeps the portable
form. The minimum is `db/sqlite_library.MINIMUM_SQLITE_VERSION` (3.37.2), re-exported as
`db/engine.MINIMUM_SQLITE_VERSION`; `db/engine.SQLITE_FUNCTION_FALLBACKS` registers fallbacks for
functions a library lacks (`octet_length` below 3.43).

</details>

<details>
<summary><strong>Required triggers and table rebuilds</strong></summary>

`db/required_triggers.REQUIRED_TRIGGERS` names every trigger of the packaged head, by the table it
sits on (110 at `0083_cover_facts`): the append-only journals' guards, the research and Review
history guards and derived-data triggers. SQLite changes a `CHECK` by rebuilding the table (copy,
drop, rename), and dropping a table drops its triggers silently, so a migration that rebuilds a
table must create every trigger the list names for it again.
`tests/unit/db/test_v08xaf_required_triggers.py` builds a fully migrated database and fails on a
missing trigger, on a trigger the list does not name (add a new one with its table) and on a
trigger on another table; each migration's round-trip test asserts its own triggers after the
re-upgrade.

- **Rebuilding `inventory_records` must recreate `trg_cover_facts_stale_identity`** (migration
  `0083_cover_facts`: `AFTER UPDATE OF size_bytes, modified_time_ns`, firing only when one of them
  changes, it deletes the record's `cover_facts` row) and `protect_inventory_identification_history`.
  Without the cover facts trigger a changed file would keep facts of its old bytes: the summary
  reads `cover_facts` alone because every stored row is current.

</details>

<details>
<summary><strong>Per-track scan indexes and the refusal memory</strong></summary>

`0075_portable_guards_indexes` also adds indexes for lookups that ran per written track:

- `ix_candidates_applied_release_group`: `identification_candidates(release_group_id)` for applied
  candidates (the album spelling by release group);
- `ix_inventory_artist_lower`: `inventory_records(lower(artist))` (`count_artist_spellings`);
- `ix_review_decisions_record_sequence`: `review_decisions(inventory_record_id, sequence)`
  (`get_latest_decision`);
- `ix_artwork_snapshots_source_path`: `artwork_execution_snapshots(source_path)`;
- `ix_provider_aliases_alias`: `provider_artist_aliases(provider, normalized_alias,
  provider_artist_id)` (the reverse alias lookup).

It moves the batch refusal memory from the app-settings document `batch-refusal-memory-v1` into
the `batch_refusal_memory` table (one row per operation and item; the upgrade copies every entry
exactly: code, identity, message, detail, first and last seen, count; the downgrade writes the rows
back). `BatchRefusalMemoryModel` and `batch_planning.RefusalMemory` work on the table.

</details>

<details>
<summary><strong>Query-planner statistics</strong></summary>

`service.optimize_database(reason=)` refreshes SQLite's statistics, bounded: without
`sqlite_stat1` a bounded `ANALYZE` (`PRAGMA analysis_limit`) gathers them; afterwards
`PRAGMA optimize` re-analyses only the tables that changed enough. It runs at the API server's
start (`start_database_optimize`, a daemon thread) and after each tranche job; a failure (a busy or
read-only database) is reported, never raised, and kept in `system.activity`.

0.8.36 (part JX): `PRAGMA optimize` does not notice a migration that changes the keys an index
holds without changing the row count (0091 added the journals' lookup columns, analysed while every
value was still NULL; the compression then filled them), so a revision that changes a table's
indexes or their keys names the table in `ANALYZE_AFTER` (0096 names the two journals). After the
upgrade `db/engine.refresh_statistics` runs a bounded `ANALYZE <table>` for each
(`ANALYSIS_LIMIT`, the same sample as above), only when the database keeps statistics: a database
without `sqlite_stat1` is left to the first-start `ANALYZE` above, which a partial set would
suppress. A failure is logged, never raised. A compaction (`VACUUM INTO`) needs no refresh: it
copies the statistics with unchanged rows. The time-sensitive journal lookups also name their
index (`INDEXED BY`), so their plans do not depend on statistics at all.

Tests: `tests/unit/db/test_v0794_*.py`.

</details>

<details>
<summary><strong>Migrations at startup</strong></summary>

- `db/engine.upgrade_database_to_head(engine, url, *, foreign_key_check=False)` returns whether a
  migration ran; `_migration_pending` compares the stored heads with the script heads, so an
  up-to-date database skips Alembic. The Alembic environment skips its own foreign-key check when
  `config.attributes["foreign_key_check"] == "caller"`.
- **One transaction for each revision (0.9.10).** `migrations/env.py` begins it with
  `BEGIN IMMEDIATE`, and Alembic commits it after the stamp. So a program that is stopped leaves
  whole revisions, and the next start goes on after the last one. Another program's write
  transaction is waited for before the first change. A new library, and a run inside the
  caller's own transaction, is one transaction as a whole. Python's SQLite module opens a
  transaction only before a data change, so up to 0.9.9 each `CREATE` was committed at once.
- **Libraries that 0.9.9 or earlier left in the middle.** When a revision meets something that is
  already there, `db/interrupted_upgrade.Leftovers` runs the packaged chain in memory and compares
  what the revision makes with what is there. Equal parts whose tables are empty are dropped, in
  the transaction that makes them again. A row, another definition, somebody else's index on such
  a table or a column that is already there raises `InterruptedUpgradeError`, and all of it stays.
  Its sentence names the newest `inventory-before-upgrade-*.sqlite3` beside the library that has
  nothing of what is in doubt. A normal upgrade never runs this.
- A revision may set `FOREIGN_KEY_CHECK_AFTER = False` if it preserves foreign-key relationships
  or checks the affected keys itself. Revision 0102 checks the rebuilt research report table
  within its savepoint. Revision 0134 appends path-history rows using existing inventory IDs.
  `_pending_revisions_need_foreign_key_check` skips the post-migration
  check when every pending revision sets it and the database is at one revision. A new database,
  several heads or an unknown stored revision are checked; `foreign_key_check=True` always checks.
- 0.8.36 (part JX): a revision module may set `ANALYZE_AFTER` (the tables whose index statistics
  it makes stale; 0096 names the two journals). `_pending_revisions_analyze_tables` collects them
  before the upgrade and `refresh_statistics` analyses them, bounded, after it (see the
  query-planner statistics above).

</details>

<details>
<summary><strong>Startup query forms</strong></summary>

- Whole-queue and startup reads use set-based forms that return the same answers as the
  straightforward ones (pinned in `tests/unit/db/test_v0774_startup_queries.py` and
  `tests/unit/automation/test_v0774_review_queue_reads.py`):
  - `IdentificationReviewRepository.list_full_queue` (`db/review_repository.py`) serves every
    whole-queue caller. Its read-only workers select just the columns needed for Review and
    project them directly. A projection exists for each exact recording and release compared
    by a current run's candidates. Changing the source payload or identity invalidates its
    projections in the same transaction. Deletion and replacement remove them through the
    foreign key. The queue finds the recording identity through a covering index and uses the
    projection for the exact release and current rules without reading the source payload.
    A missing or outdated projection uses the original recording. The writer can refill it
    after confirming the source digest. After startup, the background check compares up to
    2,048 source results and repairs changed, missing or outdated projections in that slice.
    Its local checkpoint advances after commit and resets for a different database file or
    rules version. A replaced run discards its old projections. Apply still reads its own
    evidence. SQLite maintains the spelling indexes as inventory records change;
  - `latest_undoable_apply` of the file, cover and bulk stores goes through
    `db/undo_eligibility.latest_undoable_sequence` (over five columns); Activity, Home and
    `history.recent_changes` ask `HomeOverviewRepository.undo_targets`, the same rule walked from
    the newest event back (`newest_undoable_sequence`, checked against an Undo found by its
    parent; `tests/unit/db/test_v08x_activity_reads.py` pins both to the same answer);
  - `list_attention` selects file, cover and batch event sequences by the types that can need
    attention. It intersects them with the latest sequence per operation using the covering
    indexes and reads the journal rows of those remaining heads. Bulk and cover `list_recent`
    read sequences first.
  - duplicate counts first find shared fingerprints using the inventory fingerprint index.
    Inventory metadata and video verdicts are read for possible groups, then the existing
    eligibility rules determine which groups count. An incremental Library check-up limits
    this first index read to the changed fingerprint ID ranges before counting groups.
  - `ProviderCacheRepository.summary` measures with `length(CAST(x AS BLOB))`, portable to older
    SQLite.

</details>

<details>
<summary><strong>Append-only repair journals</strong></summary>

- **Lossless audio repairs**:
  - `audio/mpeg_header_repair.py` reads an MP3's layout (`read_layout`: tags, bytes before the first
    frame, the VBR frame and whether decoders skip it, every complete audio frame, a TLEN frame),
    what Mutagen takes from it (`reader_view`), what is wrong (`diagnose`: problems and refusals)
    and builds the repaired bytes (`rebuild`: a new Xing/Info frame with frames, bytes and a seek
    table, inserted in front of a kept first frame, replacing a skipped VBR frame, or patching a
    gapless one in place; TLEN set by a raw patch that keeps the tag's size when its padding
    allows); `verify_rebuild` checks the bytes.
  - `audio/decoded_audio.decode_audio` decodes a file once (error-tolerant, no `-xerror`), hashes
    the PCM (SHA-256 and MD5) and counts ffmpeg's error lines.
  - `audio/flac_rebuild.py`: `inspect_flac_source` (layout, first valid frame, STREAMINFO, decode,
    dropped samples, the forgotten PADDING blocks and the method), `repair_flac_metadata` (moves
    the *last* flag) and `rebuild_flac` (one ffmpeg run encodes and hashes; `carry_flac_metadata`
    gives the new file the source's blocks). 0.9.9: `frames_pass` proves the audio of a file that
    decodes cleanly, by its MD5 or else by each frame's checksum (one more decode, only without a
    fitting MD5).
  - `audio/backup_audio.py`: `copy_candidates` (the mirror folders of `genre_restore_mirror_roots`
    through `domain/genre_restore.mirror_paths`, then a same-title file), `build_replacement` (the
    Library file's tags around the copy's audio).
  - `automation/audio_repair_operations.AudioRepairOperations`: the three previews and executes,
    `undo`, `journal`, `register` (projection that keeps evidence: size and time, technical facts,
    fingerprint, identification runs moved, audit) and `repair_duration_header_before_write`
    (Full Auto). Every repair goes through `repair_one`: `STARTED`, staged and verified (`STAGED`),
    the original to `audio-repair-recovery` (`ORIGINAL_RECOVERED`), promoted (`REPAIRED`), journaled
    in `audio_repair_events` (`db/media_repair_journal.AUDIO_REPAIR_SPEC`, migration
    `0089_audio_repair_journal`). 0.8.63: `STAGED` carries `recovery_path` (`<id>/<name>`, the
    repair id as the folder) and `recovery_sha256`; `_move_to_managed_recovery` gets
    `expected_sha256` and an intent check, and promotion is `_publish_without_replace`.
    `automation/recovery_transaction` holds the shared steps, also used by the MP2 conversion and
    the RIFF remux: `reinstate` (Undo, a failed promotion's rollback) stages the proven recovery
    copy before moving the file at the name, and `resume_staged` lets `undo` finish a `STAGED`
    head.
  - `application/audio_integrity.py` (v8): `_mpeg_header_problem` turns a wrong header into the
    repairable `duration_header_wrong` finding (`domain/source_damage.REPAIRABLE_FINDING_CODES`) and
    leaves out the findings it caused; `audit_version_current` re-audits an older audit whose
    stored lengths or findings show such a header.
  - Full Auto: `_full_auto_repairs_before_write` runs the truncated-frame trim then
    `_full_auto_repair_duration_header_before_write` at each write site; the source-health gate
    accepts a file whose fail findings are only repairable ones, each by its setting. 0.8.37 (part
    LA): `_execute_confirmed_artwork_plan` runs the truncated-frame trim (not the header rewrite)
    before every cover write (`_artwork_plan_after_source_repairs`, rebinding each file with
    `_artwork_plan_after_source_repair`; a failed trim raises `_SourceRepairRefused`).
  - The truncated-frame repair's receipt (`audio_repair_receipts`, migration
    `0100_frame_repair_trimmed_bytes`) keeps `removed_offset` and `removed_data` (at most 8,192
    bytes); `truncated_frame_repair.undo_truncated_frame_repair` rebuilds the original from them
    (both SHA-256 values checked) and falls back to the kept backup; `AudioRepairReceipt.undoable`
    says which receipts can be undone. The downgrade refuses while a not-undone receipt depends on
    its bytes.
  - Desktop: `ui/audio_tools_controller.py` (job `lossless_repair`) and `ui/lossless_repair_flow.py`
    (the confirmation and outcome words); Activity rows from `activity_feed._lossless_repair_entries`.
    `db/trim_runs.py` reads the newest 200 trims by run and only each song's newest event; a trim of
    several songs is one row (`_trim_run_entry`), kept in the process until its run has a new event.
- `db/plex_repair_journal.py` (`RepairJournal`, `JournalEntry`, `NewJournalEvent`,
  `validate_hex_id`, `PLEX_POSTER_REPAIR_SPEC`) and `db/media_repair_journal.py`
  (`RIFF_MP3_REPAIR_SPEC`) describe each journal's events and transitions; migration
  `0081_poster_riff_repairs` creates the tables with insert guards that agree with the specs.
  - `plex_poster_repair_events`: `STARTED` -> `REPAIRED`, `UNVERIFIED` or `FAILED`; `REPAIRED` /
    `UNVERIFIED` -> `UNDONE` or `UNDO_FAILED` (retryable).
  - `riff_mp3_repair_events`: `STARTED` -> `STAGED` -> `ORIGINAL_RECOVERED` -> `REPAIRED`, or
    `FAILED`; `REPAIRED` / an interrupted `ORIGINAL_RECOVERED` -> `UNDONE` or `UNDO_FAILED`
    (retryable).
- Both tables refuse update and delete; plain SQL only (SQLite 3.37.2 is the portability floor).
- 0.9.9: order entries by `JournalEntry.sequence` (first event) or `last_sequence` (newest event),
  never by `started_at` or `updated_at`: the clock of Windows moves in steps of 16 ms, so two entries
  can begin at the same time. Test: `tests/unit/automation/test_v099y_undo_order.py`.

</details>

<details>
<summary><strong>SQLite file URIs</strong></summary>

- `db/sqlite_uri.sqlite_file_uri` builds the URI of every read-only `sqlite3.connect(...,
  uri=True)` (diagnostics, the writer-lease probe, retention facts, the update schedule's
  settings read, the playback server): a UNC path keeps the server in the path
  (`file:////server/share/...`, empty authority), a drive path is `file:///D:/...`, and anything
  outside the unreserved set is percent-encoded. `Path.as_uri()` names the server as the
  authority, which SQLite refuses.
- `_diagnostic_database_uri` does not resolve the path, so a mapped drive stays a drive letter in
  the URI.
- Test: `tests/unit/application/test_v0783_network_database_paths.py` (uses `\\localhost\C$` when
  Windows offers it).

</details>

<details>
<summary><strong>Publishing a new file</strong></summary>

- `application/database_maintenance.publish_new_file` uses `os.link`, then a rename that refuses
  an occupied name (Windows `os.rename`, Linux `renameat2` or macOS `renamex_np`). On mounts
  without either operation it opens a new file exclusively, writes and flushes through the same
  handle, and compares size and SHA-256 with the staged file. It checks the file identity before
  removing a partial copy after an error. `create_backup` and `DatabaseRetentionService.compact`
  also claim their temporary file exclusively and check its identity before publication
  and cleanup. Compaction
  creates a missing target folder (`_nearest_existing_folder`, `_create_folders`,
  `_remove_created_folders`).

</details>

<details>
<summary><strong>Restore at startup</strong></summary>

- `application/startup_restore.apply_pending_restore_at_startup`: the desktop (`ui/app.py`) and
  the automation servers (`cli._apply_startup_restore` before `AutomationService.open` for `api`
  and `mcp`) apply a pending restore unless `live_holder` names another live process.
- `service.startup_restore` keeps the outcome; `AutomationService.database_restore_document`
  reports it with the plan file (`system_activity`'s `database_restore`).
- `cli._run_restore_apply` is `automation restore-apply` (no engine, no migration).
- Test: `tests/unit/automation/test_v0783_headless_restore.py`.
- 0.8.36 (part LM): `application/database_compaction.DatabaseCompactionService` schedules
  (`pending-database-compaction.json`), cancels and applies the start-time compaction; the same
  start applies it after a restore (`startup_restore._apply_compaction`, the outcome's
  `compaction`: `StartupCompactionOutcome`). The apply holds a connection in `locking_mode=EXCLUSIVE`
  (refused while any other connection is open), merges the WAL, counts every table, `VACUUM INTO`
  a temporary file beside the database, checks it (read-only `quick_check`, revision, counts) and
  renames: database -> `inventory-before-compaction-<time>.sqlite3`, copy -> database (undone on a
  failed rename, or when the kept file turns out open). `DatabaseCompactionError.retry_later`
  keeps the plan. Callers: `ui/database_size` (Make the database smaller...),
  `AutomationService.schedule_database_compaction` (`maintenance.database.compact`
  `at_next_start` / `cancel_scheduled`), `pending_compaction_document` in `system.activity`.
  Test: `tests/unit/application/test_v0836lm_database_compaction.py`.

</details>

<details>
<summary><strong>Rehearsal engines</strong></summary>

- `db/rehearsal.py` `rehearse(engine, *, immediate=False)` opens a separate engine to the same
  file (NullPool, the pysqlite SAVEPOINT recipe, the validation functions and pragmas).
- `RehearsalAwareSessionFactory` (`create_session_factory`) routes a session to the context's
  rehearsal of its engine with `join_transaction_mode="create_savepoint"`.
- `refuse_writes_outside_rehearsal` (installed by `create_database`) refuses a write on the
  application engine from a rehearsing context.

</details>

<details>
<summary><strong>Foreign-key child indexes</strong></summary>

- Every foreign key needs an index whose leading columns are the child columns: without one, an
  `ON DELETE SET NULL` action scans the whole child table for each deleted parent row (for
  example, each expired `provider_cache_entries` row deleted scanned every
  `provider_lookup_jobs` row through `cache_entry_id`).
- Migration `0070_foreign_key_child_indexes` (`INDEXES`: `ix_provider_lookup_jobs_cache_entry`,
  `ix_provider_results_lookup_job`), mirrored in `db/models.py` (`ProviderLookupJobModel`,
  `ProviderResultModel`).
- `tests/integration/test_v0781_foreign_key_indexes.py` checks every foreign key of a migrated
  database (`PRAGMA foreign_key_list`; a full index whose leading columns are the child columns,
  and a `SEARCH` plan for the child lookup) and of the models.

</details>

<details>
<summary><strong>Database retention</strong></summary>

- `application/database_retention.py` `DatabaseRetentionService`: `preview` (optionally on a
  read-only connection), `save_plan` / `load_plan` under `<data>/database-retention`, `execute`,
  `compact`. Keep rules `WHOLE_RUN_REASONS` and `ROW_REASONS`; the module docstring names the
  reader each one protects.
- Migration `0069_research_retention_log` (see the migration list); `ResearchRetentionLogModel`.
- Operations in `automation/service.py`: `preview_database_prune`, `prune_database(progress=)`,
  `compact_database`; generic-only in `automation/interface_map.py`.
- The cache phase: batches continue after the last removed id; `execute(progress=)` takes
  `(done, total, phase)` (`PHASE_RESEARCH`, then `PHASE_CACHE`), called at each phase's start and
  after each transaction. Run spec `maintenance.database.prune` (`progress` hooks).
- Tests: `tests/integration/test_v0778_database_retention.py`,
  `tests/integration/test_v0781_cache_prune.py` (counts SQLite virtual-machine instructions per
  removed entry with `set_progress_handler`, which also counts the foreign-key action's
  sub-program: about 60 with the index, about 7 per job without; the phases and the run),
  `tests/performance/test_cache_prune_scale.py` (50,000 jobs, 20,000 entries, bound 60 s).

</details>

<details>
<summary><strong>Library statistics snapshots</strong></summary>

The history the Home charts and the Analytics workspace read.

- **Table.** `library_statistics_snapshots` (migration `0082_library_statistics_snapshots`): `id`,
  `taken_at` (UTC, fixed-width `YYYY-MM-DDTHH:MM:SS.ffffff+00:00`, so text order is time order),
  `local_date` and `utc_offset_minutes` of the taking process, `trigger_kind` (`daily`,
  `after_scan`, `after_apply`, `manual`), `schema_version`, the scalar columns `track_count`,
  `album_count`, `artist_count`, `total_bytes`, `total_duration_seconds`, `compute_milliseconds`,
  and `payload_document` (a JSON object of at most 256 KiB whose `$.schema_version` must equal
  the column). Indexes on `taken_at`, `(trigger_kind, taken_at)` and `(local_date, taken_at)`. Not
  a journal: retention deletes rows. The downgrade refuses while the table holds rows (it would
  discard the statistics history, as 0081 refuses for its journals) and drops it only when empty.
- **Payload** (schema version 1): `metrics` (the groups of
  `application/library_statistics.METRIC_GROUPS`: `formats` {counts, bytes, duration_seconds},
  `bitrate_bands` and `lengths` (every band always present, in `BITRATE_BANDS` / `LENGTH_BANDS`
  order), `identification`, `covers`, `genres` (top `TOP_GENRES` = 50, `*_other`, `*_none`,
  `distinct`), `years`, `decades`, `proposals` {review_states, pipeline}, `duplicates`
  {basis `same_fingerprint`, groups, extra_copies}, `integrity`, `tag_status`,
  `unsupported_audio`, and the scalars), `changes` (since `previous_id`, by `CHANGE_KINDS`; null
  for the first snapshot and when `marks_reset`), `totals` (cumulative), `marks` (each journal's
  `MAX(sequence)`: `file_transaction_events`, `artwork_transaction_events`,
  `filename_rename_events`, `duplicate_recovery_events`; `last_completed_scan_at`).
- **Adding a metric.** Add a key under `metrics` in `compute_metrics` (or `_metrics_of`) and raise
  `SCHEMA_VERSION`; older snapshots answer null for it. A series is one `json_extract` over the
  `taken_at` index: `LibraryStatisticsRepository.page(metric_paths=...)` selects
  `$.metrics.<path>` in SQL (paths validated by `valid_metric_path`), so no payload is parsed.
- **Computing.** `compute_metrics(session, now=)` builds the Library filter
  (`library_filter`: `db.repositories._inventory_filter_expression` of the saved roots,
  `include_unavailable=False`), copies the Library's rows with their folded keys (artist, album
  owner + title, genre, year from `year` or `date`, extension) once into the connection's
  temporary table `library_statistics_rows`, groups it, and reuses
  `InventoryRepository.pipeline_summary`. `LibraryStatisticsService.take` reads the figures, marks
  and previous snapshot in one read transaction (`_begin_read`: an explicit deferred `BEGIN`),
  then inserts and thins in a separate short write transaction (a read transaction cannot take
  the write lock once another writer committed). One snapshot at a time per process (a lock).
- **Changes.** `count_changes(session, previous_marks, marks)`: committed (`COMMITTED`,
  `RECOVERED_COMMITTED`) `file_apply` events (`tags`; with a `TARGET_PROMOTED` event of the same
  operation, `moves_renames`; with `$.manifest_document` `$.artwork`, `covers`), committed
  `artwork_apply` (`covers`), `MEMBER_COMMITTED` of committed `filename_apply` operations
  (`moves_renames`), `COMPLETED` `duplicate_remove` / `library_delete` (`removals`) and
  `duplicate_restore` (`restores`), and committed undos of the three (`undos`), each within its
  journal's sequence interval. A mark lower than the previous one (`marks_moved_back`) resets the
  interval.
- **Retention.** `retention_plan(rows, choice, now=)` (pure; `RETENTION_POLICIES`): newer than
  `keep_all_days` stays; older rows are grouped by local day up to `daily_days`, then by the ISO
  week of their local date, and the last of each group stays. Applied after each take, in its
  write transaction; setting `library_statistics_retention`.
- **Triggers.** `LibraryStatisticsMonitor(service, can_write=, busy=)`: `step()` (one look; tests
  call it with a fake clock) takes `daily` when no snapshot has today's `local_date`, `after_scan`
  when `last_completed_scan_at` passed the latest snapshot's, and `after_apply` once the journal
  marks are unchanged for `DEBOUNCE_SECONDS` (300) and `busy()` is false; `start()` runs it every
  `POLL_SECONDS` (60) after `START_DELAY_SECONDS` (30) on a daemon thread, `notify()` looks at
  once (`AutomationService.scan` calls it). A refused or failed take is reported once and retried
  at the next look. Wiring: `AutomationService.start_library_statistics_monitor` (`can_write` =
  `_writes_accepted_for_runs`, `busy` = `activity.writes_in_flight() > 0`), started by
  `cli._start_library_statistics` for `automation api` and `automation mcp` after the writer lease
  and stopped in their `finally` and in `close()`; the desktop's `ui/app.start_library_statistics`
  (`can_write` = `DesktopWriter.state == "ready"`, none in Safe Mode).
- **Operations.** `automation/library_statistics_operations.LibraryStatisticsOperations`
  (`list_snapshots`, `get_snapshot`, `take_snapshot`, `trend`) behind
  `AutomationService.list_library_statistics`, `get_library_statistics`,
  `take_library_statistics`, `library_statistics_trend`; the take's
  `_admit_library_statistics_write` asks the writer readiness (no lease, recovering, draining), or
  in a process without a lease refuses while `db/writer_lease.live_holder` names another process.
- **Tests.** `tests/unit/db/test_v0804c_library_statistics_migration.py` (real chain),
  `tests/unit/application/test_v0804c_library_statistics.py` (metrics of
  `tests/unit/application/library_statistics_support.FIXTURE`, changes, retention, the monitor,
  lease gating), `tests/unit/automation/test_v0804c_library_statistics_interfaces.py` (HTTP, MCP,
  terminal, a real Apply, Undo and removal), `tests/ui/test_v0804c_statistics_settings.py`,
  `tests/performance/test_library_statistics_scale.py` (18,000 tracks, bound 2 s; about 0.4 s).

</details>

<details>
<summary><strong>Compact bulk journal events</strong></summary>

- Migration `0068_compact_bulk_file_events` rebuilds `bulk_file_transaction_events` (two-form
  check, rewritten identity guard, byte-exact re-encoding).
- `db/bulk_file_transaction_repository.py` writes compact later events (`compact_payload`) and
  expands them on every read (`expand_payload`, `_intents_of`).
- Test: `tests/integration/test_v0778_bulk_journal_compaction.py`.

</details>

<details>
<summary><strong>Plex repair journals</strong></summary>

- `db/plex_repair_journal.py` `RepairJournal` over `VA_SPLIT_SPEC`
  (`plex_various_artists_split_events`) and `PLAYLIST_REPAIR_SPEC` (`plex_playlist_repair_events`).
  Migration `0074_plex_repair_journals` adds both tables with insert, update and delete guard
  triggers, which must agree with the specs.
- Test: `tests/unit/db/test_v0789_plex_repair_journals.py`.

</details>

<details>
<summary><strong>The bundled SQLite library</strong></summary>

- `db/sqlite_library.py` is the one entry point for a DB-API module (`dbapi()`, `connect(...)`,
  `error_types()`, `integrity_error_types()`). `db/engine.create_database` activates the library
  for the database's folder before the first connection and passes `module=` to SQLAlchemy;
  Alembic's env, the rehearsal, backup / restore / retention, diagnostics, the writer lease and
  the playback server use it.
- Never `import sqlite3` for a connection in new code; use `sqlite_library.connect` (tests too;
  `integrity_error_types()` for `pytest.raises`). Setting `sqlite_library` is machine-local.

</details>

<details>
<summary><strong>SQLite package updates</strong></summary>

- `application/sqlite_updates.py`: feed parsing, `SqliteReleaseChecker`, the state store,
  `stage_update` (download from `files.pythonhosted.org`, size and SHA-256 checks,
  `_extract_wheel`, a subprocess self-test), `SqliteUpdates`, `SqliteUpdateMonitor` (the API
  server). Setting `sqlite_auto_update`. Release step: `scripts/check_sqlite_package.py`.

</details>

<details>
<summary><strong>Migration chain rules</strong></summary>

- Keep one linear chain even when revision numbers have gaps. The archive verifier counts the
  actual migration files in Git.
- Migration `0180_album_cover_file_events` adds an independent append-only journal for album
  pictures. A build before 0.8.67 needs a downgrade to its own schema. The downgrade across
  this revision is possible only while the journal is empty. Even a preview holds evidence.
  Undo adds events and leaves the journal in place.
- New migrations use plain SQL only (SQLite 3.37.2 is the portability floor).
  `application/diagnostics.py` names the current migrations.
- `tests/conftest.py` runs each migration's own test on the real chain (for example
  `test_v0798a_user_data_carry_migration.py`, `test_v0798b_unsupported_media_migration.py`,
  `test_v0797b_mp2_agent_match_migration.py`). A migration's test upgrades from its actual
  `down_revision` (the unsupported-media test from `0079_duplicate_user_data_carries`).

</details>

<details>
<summary><strong>Rebuilding a table to change a CHECK constraint</strong></summary>

- SQLite cannot change a CHECK constraint in place. `0076_tranche_item_verification` reads the
  table's indexes and triggers from `sqlite_master`, creates `tranche_job_items_rebuild` with every
  column, the primary key, both foreign keys and the item check, copies every row, drops the old
  table, renames the new one and recreates the indexes and the update and delete guards from their
  stored SQL (the same pattern as `0068_compact_bulk_file_events`).
- `tranche_operations._step_pilot_verify` records a pilot item whose decision the file already
  carries as `verification = 'already_as_decided'`.

</details>

<details>
<summary><strong>Repair journals</strong></summary>

- Journal specs and their tables: `db/plex_repair_journal.USER_DATA_CARRY_SPEC`
  (`duplicate_user_data_events`), `RENAME_USER_DATA_SPEC` (`rename_user_data_events`: renamed
  files' Plex user data; `RepairJournal.head_entries` lists its open entries),
  `REGROUP_SPEC` (`plex_regroup_events`),
  `PLEX_AGENT_MATCH_SPEC` (`plex_agent_match_events`);
  `db/media_repair_journal.MP2_CONTAINER_SPEC` (`mp2_container_events`). Each table's insert and
  transition guards agree with its spec; `duplicate_user_data_events` is append-only (update and
  delete refused).

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Desktop UI](desktop-ui.md) · Next: [Providers and network](providers-and-network.md)
