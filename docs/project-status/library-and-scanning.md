# Library and scanning

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Next: [Formats, conversions and repairs](formats-conversions-and-repairs.md)

| Capability | Current behavior |
|---|---|
| Library roots and scope | Reusable folder roots with explicit per-root recursion (`library.roots.add`, `library.roots.list`, `library.roots.remove`) plus explicit session-only file selections that never broaden to parent folders |
| Scanning | `library.scan` runs durable, restart-safe scan jobs (`library.jobs.list`, `library.jobs.resume`) with progress, incremental unchanged-file handling and per-file error isolation |
| Inventory | Database-paged, globally sorted inventory (`library.inventory.list`, `library.inventory.get`, `library.pipeline.summary`) scoped to the current roots and session files; no table truncates |
| Saved views | Named Tracks and Albums filters with an ordered table preview and CSV export. Exports use short data reads and can Pause, Continue and Cancel as operation runs. Review saves filter presets. The same preferences are available through `library.saved_views.*`. |
| Library browsing | Counted track views, indexed Needs, quality and tag filters, cached Plex matching, and a details pane with saved proposals and verified changes |
| Album browsing | Virtual album cards with cached covers, tagged or verified completeness, Review counts and a bounded selected-album track list |
| Formats | Native containers include MP3, M4A/MP4 (AAC and ALAC), FLAC, Ogg Vorbis, Ogg Opus, APE, MP2, WMA, AIFF, PCM WAV, WavPack, Musepack, DSF, DSDIFF, and Matroska and WebM audio (see [formats](formats-conversions-and-repairs.md)) |
| Path history | Every former path of a record is kept (`inventory_path_history`); `library.paths.resolve` maps former paths to current ones and every decision operation accepts a former path |
| Coverage | `library.coverage.audit` lists files a scan missed; a scan-rule change marks roots for a rescan |
| Manifest | `library.manifest.export` and `library.manifest.verify` export and check a Library manifest (`library_manifest_scope`); `library.manifest.check` compares an incremental manifest with the previous check, on the API server's schedule (weekly by default, `library_manifest_check_schedule`) |
| Backup copies | `library.backup_compare.audit` compares the Library with its mirror folders and classifies each missing, changed or emptied audio file; restores go through `library.recovery.restore.preview` (desktop: Tools > Audio files > Compare with backup copies) |
| Export | `library.export` streams the active filter to CSV, JSON or M3U8 with filename-only path privacy by default |
| CSV tag import | Map columns to exact tags by absolute Library path or local track ID. Preview and confirm one verified batch with Undo. |
| Custom text tags | Inspect ID3, Vorbis, MP4 and APEv2 custom text. Existing tracks use a resumable **Index custom tags** job. Scan indexes new or changed tracks, and verified edits and Undo refresh the index. Track details, Saved Views and CSV show indexed values and mark oversized text. Explicit edits and CSV imports use the shared allowlist. |
| Network shares | Mapped drives and UNC paths are first-class; `maintenance.smb_check` (CLI `smb-check`) probes a share read-only |

<details>
<summary>Library and scanning: finer rules</summary>

- **Scope.** Scope snapshots are immutable; overlapping paths are deduplicated, discovery is
  iterative, unavailable roots and per-file errors are reported, and cancellation stops at safe
  boundaries. Large selections stay database-paged, and the header Select All works across the
  complete filtered inventory: 0.8.34 reads the filter's ids, paths and two states in one narrow
  query on a worker and keeps "every row of this filter" as the selection, instead of paging every
  record into the table (6.5 minutes for 146,369 tracks before).
- **Inspection.** Tag and technical inspection is per format with a truthful metadata state.
  Discovery, fingerprinting, Review, playback, naming, artwork, Apply, recovery and Undo keep each
  file's own container extension.
- **Rescans.** A completed rescan reconciles disappeared paths without deleting history (the row
  becomes `unavailable`), and earlier inspection errors are retried rather than counted as
  unchanged. A scan re-reads an unchanged row whose bit rate is missing but whose length is known,
  keeping its identification and Review state. Inventory queries and summary counts cover the saved
  roots and explicit session files only and exclude unavailable historical rows.
- **Recently changed.** The default 30-day view sorts verified BeatNeat journal records by
  time. The optional outside-changes view also shows files whose identity changed between scans,
  dated by when the scan observed the change. First discovery remains a new file.
- **Stale rows.** `library.process` and Full Auto's source-health preflight rescan a row whose file
  has another size or modification time before auditing it, unless a transaction for it still needs
  recovery attention, in which case it is held. Results report `stale_inventory_rescanned` and
  `stale_inventory_held_for_recovery`; statuses `inventory_stale` (next action `rescan_source`) and
  `transaction_recovery_pending` (next action `resolve_recovery_attention`).
- **Hidden and staging files** (`is_hidden_or_staging_name`). Scans skip files, and folders below a
  scan root, whose names start with ".", and files named like the tool's own staging copies
  (`.stage`, `.undo-stage`, `.rename-stage`, `.case-rename`, `.frame-repair`, `.frame-restore`,
  `.rollback`, `.restore`, `.tmp`, also without the dot). A completed rescan retires such a row
  (`unavailable`); listings and automatic fingerprinting skip it; `library.process` reports
  `skipped_hidden_or_staging`. BeatNeat itself writes a leading dot as U+2024 (see
  [naming](the-write-path-and-recovery.md)), so only names made by other programs are affected.
- **Counted MP3 lengths.** A VBR MP3 without a Xing/Info/VBRI header, with a bogus first frame, or
  whose header byte count is off by more than 10 % has its frames counted at inspection.
  `inventory_records.header_duration_seconds` keeps the header estimate, `effective_local_duration`
  prefers the counted length, Review names both (`fingerprint_duration_estimate`), Full Auto's
  header hold skips counted files, and saved research these files affect is researched once more
  (`counted_duration_may_change`).
- **Decoded duration.** Every comparison of a local and a reference length uses the decoded
  (fingerprint) length when it differs from the header's by more than 15 % and 10 s
  (`effective_local_duration`).
- **Derived bit rates.** When a header gives no rate, the readers derive it from the audio and never
  from the file size; a declared average is kept.
  - MP4: from the first `soun` track's sample tables (`stsz`/`stz2`/`stts`, and for fragments
    `trex`/`tfhd`/`trun`), reading headers and tables only within bounds; malformed tables give no
    rate. This also fills a missing MP4 length.
  - MP3: the bytes from the first frame to a trailing APEv2/ID3v1 tag over the length; a VBR stream
    without a Xing/VBRI header reports the first frame's rate (never 0); a free-format MP3 (bitrate
    index 0) is not synced at all and the audit reports parser damage.
  - WMA: the Data Object over the length. FLAC: derived by Mutagen from the bytes after the metadata
    (0 only for an empty stream). Ogg Vorbis with a 0 nominal rate falls back to the size; APE is
    derived from the size.
- **Filenames.** "NN Title - Artist" filenames with a bare track number are ambiguous and produce no
  invented artist.
- **Path history.** Paths are backfilled from committed file transactions, so former paths of
  filename-only renames made before the history existed do not resolve.
- **Moved music folder.** The songs of a library folder on another drive or under another name are
  compared by content (or sound and tags) and keep their row, reviews, measurements and history.
  A disconnected drive is never taken for a move. File changes from before the move can't be undone
  afterwards, because their journals are bound to the old paths; removed songs can be restored.
- **Coverage audit.** A read-only walk lists missing files by folder and extension, gone rows and
  the scan to run. Every completed scan records the scan rules it walked; a rule change marks roots
  for a rescan (Library notice, `system.status` `library_coverage`).
  `library_rescan_after_rule_change` = `propose` (or `automatic`); `library_coverage_check_days` = 0
  (off).
- **Mapped drives.** `paths` selections match album-written files on a mapped drive exactly; mapped
  drives are never resolved to their UNC form. Apply preserves the exact absolute path that was
  reviewed and authorized instead of resolving a Windows/SMB alias to another spelling; reparse
  components are refused independently.
- **Manifest check.** The API server checks the Library on a schedule
  (`library_manifest_check_schedule` weekly, `library_manifest_check_day` Sunday,
  `library_manifest_check_time` 03:00; a missed time waits for the next one under
  `library_manifest_check_missed`). Each check reuses the previous manifest's entries of unchanged
  files and reports emptied files and audio files gone or changed without a recorded move,
  removal or write. The desktop runs a check on request (Compare with backup copies); a desktop
  without the API server has no schedule.
- **Backup copies.** The comparison lists each mirror folder (`backup_compare_mirror_roots`, else
  `genre_restore_mirror_roots`) and the Library, then follows the app's records: moves and writes
  are counted, removals named with their recovery copy, a file the app never saw is gone before
  the first scan, and anything else is unexpected. A folder that does not answer is left out.
- **Export.** The complete active SQL filter streams in bounded pages to UTF-8 CSV/JSON reports or
  M3U8 playlists. Relative and absolute paths are explicit choices; non-replacing promotion is
  atomic and overwriting requires the save dialog's authorization.
- **Share probe.** `smb-check` runs bounded read-only share enumeration, read and identity probes in
  a killable child process; deterministic fault tests cover reconnect, unavailable, case-collision
  and stale-identity outcomes.
- **Scan ETA.** Desktop Scan/Rescan shows a history-seeded, live-recalibrating estimate before the
  first file completes; folder totals stay visibly approximate because discovery can add files,
  while explicit-file totals are exact.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Next: [Formats, conversions and repairs](formats-conversions-and-repairs.md)
