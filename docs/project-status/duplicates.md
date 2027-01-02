# Duplicates

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Artwork](artwork.md) · Next: [Plex](plex.md)

| Capability | Current behavior |
|---|---|
| Audit | `library.duplicates.audit` (read-only) proves copies by identical file, identical audio, matching fingerprint or the same recording; paged or a JSON Lines report, with counts by deciding pattern |
| Kept copy | One copy per format class by default (the best lossless and the best lossy), chosen by the detailed audio-quality model, location, folder fit, reviewed tags, standard name and path; or the copy the user chooses (`keep` of the removal, the Duplicates workspace's Keep a different copy; 0.8.10), refused for a group the whole-album rule decided |
| Whole albums | Copies in a complete album folder are kept together (`duplicate_copies_keep_whole_albums`, on) |
| Saved pairs | Not duplicates keeps a pair apart across comparisons and removal replans. Each copy matches by Library track and verified audio or by exact path and bytes. Automation can save up to 30 files together. The pairs share one entry in `library.duplicates.exclusions.list` and one Forget action. |
| Extra keeps | The Plan column, selected copy and Remove list share a tick. The desktop repeats `kept_paths` from the preview at execution and checks the selected files again. Batch plans leave edited groups out. |
| Removal | `library.duplicates.remove.preview` / `.execute` (1-256 groups) and planned batches `library.duplicates.remove.batches.preview` / `.execute`. Desktop pattern runs and submitted operation runs pause and stop between batches, then continue the original plan with one Undo. |
| Carries | The kept copy receives a never-reviewed removed copy's reviewed values and the removed copy's Plex user data and playlist entries |
| Restore | `library.duplicates.restore`, `library.recovery.restore.*` and `duplicates.restore` restore removals and undo their carries |
| Re-audit | `library.duplicates.reaudit.preview` / `.execute` re-judge past removals with today's model |
| Albums audit | `library.duplicates.albums.audit` reports the whole albums past removals broke |
| Audio quality | `library.audio_quality.analyze` and `.missing` profile files from headers and ffmpeg-decoded measurements |
| Legacy groups | `duplicates.groups.list`, `duplicates.verify` (SHA-256 of one group, or of two or more named files), `duplicates.recycle.*` and `duplicates.auto_deduplicate.*` (at most 100 groups and 256 moves); in the desktop under Duplicates › More › Fingerprint look-alikes |
| Desktop | Duplicates lists patterns and counts from the last full comparison. Its paged table opens the chosen group's copies side by side, with Keep a different copy, Check the bytes match, Remove N copies… through one confirmation, Undo by run |

<details>
<summary>Duplicates: finer rules</summary>

- **Candidates.** Candidates come from the database: folded primary artist and title within the
  duration tolerance plus 3 s, the same stored Chromaprint fingerprint, the same reviewed
  MusicBrainz recording, one folder's names, or one container family, bit rate, sample rate, channel
  count and duration to the millisecond. Candidate buckets hold at most 16 files and clusters 32;
  larger than 128 is `too_many_candidates`; audit pages compare context clusters (at most 2,000 or
  ten times the page; `album_context_incomplete`). Reads are bounded by
  `duplicate_copies_max_hashed_gb` (1,000 GiB), which applies only to identical-audio proof.
  Duplicate analysis counts unique absolute, case-normalized paths (from the path's text, with no
  file-system lookup), so a repeated legacy row never makes a file its own duplicate.
- **Proofs.** `identical_file` (whole-file SHA-256); `identical_audio` (audio payload digest of one
  container family, tags excluded; read only for files whose durations are within 0.5 s, an MP3 in
  full only when another candidate has exactly its payload length); `same_fingerprint`;
  `matching_fingerprint` (`duplicate_copies_acoustic_match` = `measure`: look-alikes no other proof
  links are compared by Chromaprint fingerprints, stored or computed in memory, at most 200,000 per
  audit, reported in `acoustic`; at most 15 % differing bits proves copies, 30 % or more is
  `fingerprint_differs`); `same_recording` (durations within
  `duplicate_copies_duration_tolerance_seconds` 2, the same version words and channels). Two
  positions of one album are never copies by audio or fingerprint. Numbered titles are kept apart
  (`duplicate_copies_numbered_titles`). Other outcomes `keep_separate`, `unproven`. Removal needs
  `duplicate_copies_required_proof` (`recording`).
- **Format classes** (`duplicate_copies_keep_per_format_class` = `per_format_class`; `single_best`).
  The best lossless and the best lossy copy are kept; each other copy's `successor` is its class's
  kept copy; for whole albums the best album of each class is kept whole. WMA Lossless is lossless.
- **Playback damage** comes before format and preferences in both models. An intact
  decode outranks damaged sound. A fault repairable without touching the sound is no
  damage: `duplicate_copies_repairable_defects` decides about it. A damaged copy
  beside an unmeasured alternative waits for analysis. Whole albums retain the
  existing margin for a single affected track.
- **Basic order** (`duplicate_copies_quality_model` = `basic`). On a tie, lossless, effective bit rate,
  integrity verdict (a never-audited kept copy is audited in memory),
  `duplicate_copies_location_priority` (machine-local; the most specific listed folder), folder fit,
  tags written through Review or verified, standard name (the `naming_template` rendering of the
  copy's own tags), shorter path; `duplicate_copies_quality_order` can put integrity first; each
  copy names the deciding criterion.
- **Detailed model** (`duplicate_copies_quality_model` = `detailed`, the default). DRM first, then
  `duplicate_copies_quality_factors` (integrity, completeness, authenticity, resolution, bitrate,
  encoding, level, fingerprint), each with a tie band, then location and tie-breaks; whole albums
  aggregate their tracks; each removed copy names the losing factor with both values. Settings:
  `duplicate_copies_quality_bitrate_band_percent` 10, `duplicate_copies_quality_vbr_preference` =
  `comparable`, `duplicate_copies_quality_vbr_credit_percent` 25,
  `duplicate_copies_quality_codec_equivalence` (MP3 100, MP2 70, AAC 130, Vorbis 130, Opus 160, WMA
  100), `duplicate_copies_transcode_sensitivity` = `balanced` (transcode signs from the averaged
  spectrum's cutoff), `duplicate_copies_quality_clipping_per_minute` 50,
  `duplicate_copies_quality_quiet_margin_lu` 10, `duplicate_copies_quality_dr_margin_db` 3; a
  remaster wins a measured tie before the location (`duplicate_copies_quality_remaster` =
  `after_measured`).
- **Audio-quality profiles** (`audio_quality_profiles`). Header facts and ffmpeg-decoded
  measurements are cached by path, size and mtime. `library.audio_quality.analyze` checks all selected
  files and is cache-only, so it runs beside media writes (a file replaced while read is not
  stored); `library.audio_quality.missing` is one resumable run in the research lane. Analysis
  settings: `duplicate_copies_analysis_enabled` (on), `duplicate_copies_analysis_seconds` 0 (whole
  file; 1-1,800 means three windows), `duplicate_copies_analysis_workers` 3,
  `duplicate_copies_analysis_on_preview` = `headers`, `duplicate_copies_analysis_preview_max_files`
  32, `duplicate_copies_analysis_skip_folders` (empty). Profiles of removed copies are keyed by
  their recovery path and copied to the original path when a re-audit restores the copy.
- **Whole albums** (`duplicate_copies_keep_whole_albums`, labeled "Retain full albums";
  `duplicate_copies_whole_album_min_tracks` 4, 2-99). Audio files directly in one folder sharing an
  album tag with every track 1..N of each disc form a whole album (a disc folder holding one
  complete disc is a whole album of that disc; the artist is used when no album artist exists). A
  copy in a whole album is never removed for a loose copy (a better loose copy is kept too); of
  whole copies the best-ranked album is kept whole and another removed whole only when every track
  has a proven copy in a kept album. Album ranking: lossless share, mean effective bit rate,
  integrity (worst verdict, then share passing), location priority, folder fit, share of reviewed
  tags, mean name standardness, folder path. Partly overlapping albums are both kept
  (`album_overlap_kept`); an album with a non-removable group is kept whole
  (`album_removal_blocked`); inside the kept album a second copy follows the per-track rule. Off:
  the per-track rule only.
- **Desktop choices.** A pattern leaves out groups with a changed tick or saved keeper and
  their whole albums before counting the pilot. Step through checks the collected plans again.
  Continue refuses a choice that conflicts with the original batches. The window's choices
  do not change the automation commands.
- **Album-aware removal.** `group_ids` naming some of a losing album's groups take its others within
  the named files (`album_extended`); a partly named album is refused `album_split_selection`, so
  callers batch by `album_cluster_id` (the desktop and the planned batches do). Kept copies,
  successors and album decisions are bound into the confirmation; each removed copy goes to its
  successor (playlist successor, Plex sync, journal `duplicate_kept_path`, `duplicate_album_rule`,
  `duplicate_album_decision`, `duplicate_album_unit_id`).
- **Folder fit** (`duplicate_copies_prefer_fitting_folders`, on). Within one location the copy whose
  folder fits its own tags is kept before reviewed tags, standard name and shorter path:
  `artist_album`, `album` (also with a year, or a name truncated by a path limit, keeping at least
  24 letters), `artist`, `neutral`, then `scrambled_ipod_folder` (`F00`-`F99`) and `other_album` (at
  least two other files of that album in the folder); names fold case and typography; `kept_because`
  names both folders; copies show `folder_fit` / `folder_fit_label`. Copies under sync-tool version
  or backup folders (GoodSync `_gsdata_` / `_saved_`, Syncthing `.stversions`, NAS recycle bins and
  snapshots, `$RECYCLE.BIN`, Time Machine) rank last in the folder fit
  (`duplicate_copies_rank_sync_backups_last`, on).
- **Removal.** 1-256 groups and 2-1,024 files; the confirmation binds every copy's path, size,
  mtime, proof digests, the carry and the settings. Removal goes through `library.delete` (Recycle
  Bin locally, verified managed recovery on a share, never permanent) with the kept copy as Plex
  playlist successor, then a best-effort Plex sync. Refusals: proof below the required level, a
  damaged kept copy, a file changed since the scan, a carry the kept copy cannot receive, copies on
  different albums (`duplicate_copies_album_scope` = `same_album`), and a removed copy in a static
  Plex playlist the carry cannot follow. Groups are formed from the files a removal names. Before
  writing, duplicate removals read Plex's newest track so their syncs bind renamed files among
  Plex's new items.
- **Planned batches.** Look-alike clusters plus every track of each whole album they touch, repeated
  until stable; each batch is previewed by `library.duplicates.remove.preview`; the plan digest
  binds `batches` and the settings; the execute journals `duplicate_batch_run_id`. Oversized
  components are split along whole albums (`duplicates_batch_oversized` = `split_by_album`, never
  inside an album or one album's copies); groups spanning batches follow
  `duplicates_batch_split_groups` = `refuse` (held; `plan_parts` lets each batch decide its part);
  reported in `oversized_summary` and `attention`. A batches preview checks a remembered group
  refusal with every member (`duplicates_standing_refusal_members` = `all_members`) and summarizes
  skipped groups (`standing_refusal_summary`). When at least `duplicates_report_stale_percent` (50)
  of the named paths are no Library files, the preview puts `report_stale` first (report age, share
  gone, "run library.duplicates.audit again").
- **Remembered checks.** A page compared before is returned while nothing it read changed (the
  change generations `data_generations`, the journal, the settings and every file it read, by
  size, modification time and file id); the library read is shared while the inventory does not
  change (`automation/duplicate_audit_memory`); the hashes, fingerprints and integrity verdicts a
  comparison measured are stored by file identity in `file_check_memory` by a process that may
  write, so another page sharing a copy, or the first comparison after a restart, reads none of
  those files again. Removal preview and execute never reuse them; a read-only window or Safe Mode
  stores nothing.
- **Files with a video track** (0.8.61,
  `duplicate_copies_video_tracks` = `leave_out`, the default). A file with a video track (an MP4 or
  M4A music video) is never grouped, ranked, kept, removed or swapped: the comparison, removal
  plans, batches, album units, the look-alikes view and the re-audit (verdict `video_track`,
  never actionable) leave it out. Each file version's track list is read once and remembered
  (`file_check_memory`, kind `video_track`); comparisons report `video_tracks` (the count and
  the first files), and Library's State filter With a video track lists them. `include` keeps
  0.8.60's behaviour. Matroska and WebM (0.8.62) plug into the same setting.
- **Audit album scope** (`duplicates_audit_album_scope` = `kept_by_album_scope`). Groups on
  different albums are `kept_by_album_scope` without `remove_paths` and counted apart, so the
  removable count is what a pass removes.
- **Plex outages.** `user_data_unreadable` and `playlists_unreadable` refusals never stand, appear
  in the "Plex unavailable" headline and pause a batches preview (`duplicates_plex_outage` =
  `pause_and_resume`); old transient standing refusals expire when read
  (`duplicates_transient_refusals` = `expire_on_read`).
- **Metadata carry** (`duplicate_copies_carry_metadata`, on). A never-reviewed kept copy first
  receives the removed copy's reviewed values through the metadata transaction (one transaction-only
  `duplicate-copies` decision per file); refused when the carried title names another version or
  write readiness refuses; a group whose carry failed removes nothing. Compilation carries are held
  (`duplicate_copies_carry_skip_compilations`, on) when the removed copy's album artist is Various
  Artists (`various_artists`), its release type is a known compilation (`compilation_release`) or it
  is a recognized DJ, promo or compilation series (`compilation_series`); exception
  `compilation_exception`: carried when the kept copy's own tags are a compilation too and the
  values come from an explicit reviewer approval; otherwise the removal proceeds without the carry
  (`carries_held_compilation`, journal `duplicate_carry_held`, bound into the confirmation); a held
  carry is not the kept copy's album for the album scope (`different_albums`).
- **User-data carry** (`carry_or_refuse`). The Plex rating, plays (scrobbled), collections, labels
  and user-edited moods and genres and the file's rating and play-count frames go to the retained
  copy, journaled in `duplicate_user_data_events` and undone with the removal's restore. Removal
  receipts name each group's carry (`user_data_carry`) and the journal's run id
  (`user_data_journal_run_id`); `library.duplicates.user_data.journal` takes `duplicates_run_id`, a
  removal's or a planned run's id (`duplicates_receipt_user_data` = `per_group`).
- **User-data restore.** `library.duplicates.user_data.audit`, `.restore.preview`,
  `.restore.execute`, `.restore.undo` restore past removals' user data from Plex database backups (a
  bare backup file name is read from `plex_database_folder`, machine-local) in the inventory's
  spelling, with a backup cache (`duplicate_user_data_backup_cache`), keyed Plex reads
  (`duplicate_user_data_live_lookup`), parallel share reads (`duplicate_user_data_read_workers` 8),
  plan reuse and batched read-back.
- **Playlist target** (`duplicate_copies_playlist_target` = `lossless`; `lossy`, `same_class`). It
  chooses the retained copy a removed duplicate's Plex playlist entries go to in every removal path.
  `plex.playlists.duplicate_removals.audit`, `.repair.preview`, `.repair.execute`, `.repair.undo`
  and `.journal` repair past removals (confirmation-gated, journaled per edit, undoable;
  available from **Duplicates > More > Repair playlists**).
- **Re-audit.** Track and whole-album comparisons follow kept copies through later renames and
  removals, including outside a selected run. The re-audit reads removed copies in managed
  recovery. It can restore a winning copy and remove the former winner (`swap`), restore beside a
  whole album (`restore_keep_both`), or swap albums (`album_swap`). Use
  `library.duplicates.restore` to undo. Churn guards
  `duplicate_reaudit_skip_tie_break_swaps` and `duplicate_reaudit_skip_truncated_frame_only` (both
  on) leave swaps decided only by tie-breaks (`tie_break_only`) or a truncated final frame
  (`truncated_frame_only`); the execute lists restored copies whose reviewed metadata was not
  carried under `needs_research`.
- **Broken albums audit.** It reconstructs the folders past removals broke and lists each removal
  with `run_id`, `operation_id` and `kept_kind` (`loose`, `album_same`, `album_other`); outcomes
  `removal_outcome` `removed_whole` or `broken`, status `whole_again`, `removed_whole` or `broken`;
  an album removed whole is never counted broken and `next_action` suggests a restore only for a
  still-broken album. Each position is judged by its latest removal over the whole journal: an
  earlier removal of a file a later removal removed again is `superseded` (`superseded_by`), listed
  but never counted or restorable; a later run's removal is listed `outside_selected_runs`. The
  **Duplicates > More > Broken albums** lists albums removed whole separately. Duplicates shows
  the album rules and decisions in each comparison.
- **Restores.** `duplicates.restore` also restores a Library Delete's managed-recovery copy
  (folder-art quarantines go through `library.folder_art.restore`); a failed restore records a
  FAILED event. A Recycle Bin removal (local library) is restored from the Recycle Bin. Plex's own
  "empty trash" setting decides when removed items disappear from Plex.
- **Fingerprint look-alikes.** The copies that share a fingerprint and a length stand side by side
  with their technical facts, integrity result and identification. They can be played and switched
  at the same place, and decided with keys. Nothing is marked for removal by itself and one copy
  always stays.
  - The suggestion follows the duplicate ranking in Settings. A damaged copy is never suggested. A
    lossless copy beside a lossy one with the same fingerprint gets no suggestion and is never
    "Sure".
  - A removal is the removal of the Duplicates workspace with the person's own choice of copies
    (`chosen`, desktop only). It reads the marked groups again, leaves out what changed, names every
    copy in one question with what would be lost, and passes on playlist lines, ratings and plays.
  - Undo on the page and in Activity is one operation. It restores what can be restored, names each
    copy that did not come back, and gives the records their fingerprint and identification back.
  - "No identical fingerprints" is said only when every track was compared, together with what such
    a check can't find. What was not compared is counted and named.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Artwork](artwork.md) · Next: [Plex](plex.md)
