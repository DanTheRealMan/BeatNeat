# Library audits

**[Developer reference](../developer-reference.md)** · Previous: [Plex](plex.md) · Next: [Settings, curation rules and profiles](settings-and-rules.md)

Read-only audits report structural damage, credits, release ids, stale frames, track totals,
coverage and contradictions; each repair they offer is a separate previewed operation.

<details>
<summary><strong>Source damage classification</strong></summary>

`domain/source_damage.py`:

- `classify_source_integrity(state, findings_document)` returns `SourceDamage`: `classification`
  (`not_checked`, `pass`, `attention`, `repairable`, `damaged`, `fail`), `findings` in plain
  language, `damaged`, `label`, `summary`.
- A fail finding is damage unless its code is in `NON_DAMAGE_FAIL_CODES`
  (`REPAIRABLE_FINDING_CODES` = `truncated_final_frame`, plus `AUDIT_INCOMPLETE_FINDING_CODES`).
- `plain_finding_text(code, summary)` renders one code with the stored summary's numbers.
- `DAMAGED_SOURCE_GUIDANCE` and `SOURCE_INTEGRITY_LABELS` are the shared wording.
- `InventoryRecord` derives `integrity_class`, `damaged_source`, `damage_summary` and
  `damage_findings` in `__post_init__` (`field(init=False)`, never persisted; `replace()`
  recomputes them).

</details>

<details>
<summary><strong>MP4 structure audit</strong></summary>

`application/audio_integrity.py`:

- `_mp4_layout(handle, file_size)` walks box headers with `_Mp4BoxWalk` (`_MP4_BOX_LIMIT` 2,048,
  `_MP4_TRACK_LIMIT` 64) for `(handler, first sample entry)` per track and the first top-level box
  past the end (`_Mp4Layout.truncated`).
- `_mp4_structure_summary` and `_mp4_video_finding` (`mp4_contains_video`, `MP4_VIDEO_SEVERITY`
  attention, `_MP4_VIDEO_CODECS`).

</details>

<details>
<summary><strong>MP3 structural audit</strong></summary>

The MP3 audit reads a bounded audio-start sample, not a fixed physical prefix.

- ID3v2.2/2.3/2.4 header flags and synchsafe bounds are validated before seeking; a v2.4 footer
  must mirror the header. Protocol references:
  [ID3v2.4 structure](https://id3.org/id3v2.4.0-structure),
  [ID3v2.3 structure](https://id3.org/id3v2.3.0).
- Head/tail windows exclude the skipped tag and reuse overlapping bytes; structural I/O is at most
  1 MiB + 256 KiB + 20 bytes, not counting independent parser I/O.
- Open-handle and post-parser file identity checks reject same-size/mtime replacements.
- A complete bounded APEv2 trailer is validated before it is excluded from the MPEG tail walk:
  exact bounds, optional header/footer agreement, reserved bits, item sizes/counts/keys/UTF-8 and
  no audio overlap. Unknown or excessive tags keep their findings; binary values and locators are
  never interpreted as audio or fetched. The frame walk still fails on truncation before a valid
  tag and keeps independent large-ID3/technical warnings.
- The audit version (`AUDIT_VERSION`; `media-structural-v3` added the APEv2 trailer validation,
  `media-structural-v4` the audio-start sample) invalidates older reuse evidence when it changes;
  the policy-version comparison re-audits old Attention before a trusted-local Plex repair.
- The audit is not a full decoder, a damage verdict, or write/Review authority, and it changes no
  media bytes. No-change candidates keep health Attention; deferred/manual/recovery classification
  precedence is unaffected. Protected source findings need an exact fresh audit and the selection
  and Review gates, never blanket clearance.
- Restored structural eligibility is not original-album proof; exact release proofs still govern
  any repair.

</details>

<details>
<summary><strong>Release-ID audit and repair</strong></summary>

`application/release_id_audit.py` is the read-only audit: `load_write_index` (committed, not
undone `file_apply` events with their decisions and candidates), `written_files` (current
inventory files; lineage through transaction-only writes: `album_write_of`), `read_albums`
(8 lanes), `classify`, `release_title_evidence`, `mark_conflict_groups` and `summarize`.

**The album comes from the file (0.9.9).** `audio/release_identity.read_album_tags` returns the
album, the album artist and the identifiers of one read, as `inspect_media` reads them. The album of
the inventory row (`WrittenFile.album`) only tells whether another program changed the file since
the scan. It is compared three times:

1. `classify`: a file that differs from the row is `changed_since_scan`; one that differs from what
   the album's write wrote (`written_album_artists` holds the later spellings too) is
   `changed_since_write`.
2. `_plan_file`: the plan keeps the tags it read (`RepairPlan.album_tags`).
3. `IsolatedMetadataWriter(still_as_planned=...)`: after the file's checksum was taken and before
   the transaction, which accepts only those bytes.

`automation/release_id_operations.py` (`ReleaseIdOperations`; thin delegates on
`AutomationService`) implements the audit, the repair plan (`RepairPlan`), execute and Undo, and
the Plex check (`_plex_album_groups`). Writes go through `IsolatedMetadataWriter` with
`record_release_ids_decision` and `no_move_scope`. The desktop runs it on the redesigned Tools page
(`ui/release_ids_tool.ReleaseIdsTool`, the example for the other tools; its words in
`ui/messages_tools_tags.py`). `ui/whole_check_tool.WholeCheckTool` holds what it shares with Credits
and Copied comments: the check, the rows that wait for a tick without Undo, and the result with
every file that was not written. After Apply and Undo its `recheck` runs the same audit with
`paths`, for the written files only.

**What a check could not check (0.9.9).** `db/left_out_files.LeftOut` counts the written files the
last scan left out, and names the first 1,000
([one rule for files that are gone](scanning-inventory-and-paths.md#files-no-check-opens)).
`written_files` and `credit_files` fill it from the rows they read anyway. The result's `left_out`
holds `count` and `by_reason`, `gone`, and `files` with `whole`; `written_files_total` stays the
number of files to read. A file whose identity can't be read is `unreadable`, never
`changed_since_write`.

`credits_audit.AuditedFile.changed_status` tells the two kinds of a changed file apart, for Credits
and Copied comments: it compares the file's size and time with the inventory row. Only a file that
is not what the last write produced is asked (`stat`, no read).

On the page `WholeCheckTool._outcome` turns these, the unreadable, the ones changed since the scan
and the unproven files into `AuditOutcome.unread_reasons`, and what a repair can't put right into
`unsolved_reasons`: either takes the all-clear away. Test: `tests/ui/test_v099_honest_b.py` (each
way a file can go unchecked, in each scope) and `tests/unit/automation/test_v099b_left_out.py`.

Three arguments of `audit` are internal to the desktop (0.9.9):

- `is_cancelled`: files are read in chunks of `CHECK_CHUNK` and the page can stop between two of
  them (`credits_operations.read_page`). `next_offset` is then the first file not read.
- `whole`: the whole scope in one call. The write journal is loaded once, `summary` counts the
  scope (`summary_scope` "scope") and `limit` bounds only the files that are already right.
  `undo.available` says whether a repair could be undone (`credits_operations.undo_kept`), as a
  plan's does.
- `known_scope`: the `scope_id` of the check that stopped. `place_in` goes on at `offset` only when
  the list of files is still the same one; else the check starts over, and the result's `offset` is
  0. `progress` counts from the first file of the scope.

Tests: `tests/unit/automation/test_v0750_release_identity.py` (write routes, Undo, audit, repair,
isolation, the Plex merge afterwards), `tests/unit/automation/test_v0750_release_ids_interfaces.py`,
`tests/unit/automation/test_v099_release_ids_in_file.py` (a file retagged by another program),
`tests/ui/test_v099a_release_ids.py`.

</details>

<details>
<summary><strong>Credits audit and repair</strong></summary>

`application/credits_audit.py` is read-only and works with the playback server's read-only engine:

- `load_write_journal`: committed, not undone `file_apply` and `artwork_apply` writes with their
  before/after identities, credit fields and journaled before-states (`_metadata_write` and
  `_cover_write` build each write);
- `journal_index`: each committed write's raw target and source, read in SQL
  (`read_journal_index`) and cached per database until `journal_generation` (both journals' last
  sequence and count) changes; `name_key` finds the candidate writes of a path by its last part;
  `extend_write_journal` adds to a journal every write `chain_of` can reach from some paths (each
  key with all its writes, then their sources' keys), with the same builders and order as
  `load_write_journal`, replacing lists rather than changing them in place;
- `chain_of`: a file's lineage;
- `find_evidence`: the journal, a retained backup, or a byte-identical copy with the
  `audio_window` prefilter;
- `compare_credits`, `joined_frames` / `joined_frame_refusals`, `_classified_joined_frames`,
  `not_repaired_losses`, `audit_file`, `audit_files`, `summarize`;
- genres and ID3v1 comments: `RepairScope`, `id3v1_comment_plan`, `lost_id3v1_comment`,
  `_joined_genre`, `NOT_REPAIRED_REASONS` / `not_repaired_reasons`.

`automation/credits_operations.py` (`CreditsOperations`; `_scope`, `_plan_classes`) mirrors the
release-ID repair: `IsolatedMetadataWriter` with `db/credits_repository.record_credits_decision`
(provider `credits`) and `no_move_scope`. The desktop tool is `CreditsTool` on the redesigned page
(`ui/earlier_writes_tools.py`; its words in `ui/messages_tools_tags.py`).

Three arguments of `audit` are internal to the desktop (0.9.9), here and in
`CommentFrameOperations.audit`; they are not in the HTTP API, MCP or the command line:

- `folder`: only the written files below it. It may be named by its share when the Library knows
  it by a mapped drive's letter (`path_key`).
- `whole` and `known_scope`: the whole scope in one call and where to go on, as for the Release IDs.
  `summary` counts the scope, its `beyond_repair` the files that hold every credit but lost
  something the repair can't write back, and `limit` bounds only the files that are already right.

`inventory_records.size_bytes` has no index, so a call looks up the possible byte-identical copies
once for all its files (`copy_candidates`) and hands them to each part of `audit_files`.

Tests: `tests/unit/automation/test_v0753_credits_repair.py`,
`tests/unit/automation/test_v0755_credits_repair_staging.py`,
`tests/unit/automation/test_v099b_whole_checks.py`,
`tests/unit/automation/test_v099b_check_places.py`, `tests/ui/test_v099b_earlier_writes.py`,
`tests/ui/test_v099b_write_results.py`.

</details>

<details>
<summary><strong>Comment-frames audit and repair</strong></summary>

`application/comment_frames` (`linked_writes`, `evidence_for`, `audit_file`, `FramePlan`; journaled
tags are absence-only evidence: `FrameEvidence.trailer_merged`) finds ID3v2 comment frames an
earlier write copied from the ID3v1 trailer. `db/comment_frames_repository` records the
`comment-frames` decision; `automation/comment_frame_operations` (`CommentFrameOperations`) plans,
executes and undoes the repair. Setting `comment_frames_restore_trailer`. The desktop tool is
`CommentFramesTool`, shown as Copied comments, on the redesigned page
(`ui/earlier_writes_tools.py`). Its check takes `folder` and `whole`, as the credits audit does.

Tests: `tests/unit/automation/test_v0757_comment_frames.py`,
`tests/unit/automation/test_v099b_whole_checks.py`, `tests/ui/test_v099b_earlier_writes.py`.

</details>

<details>
<summary><strong>Artist-name audit and unification</strong></summary>

`automation/artist_name_operations.py` (`ArtistNameOperations`) implements the audit (ten-minute
model cache, pages, JSONL report), overrides, the unify plan, preview and execute (decisions,
execution snapshots, single or bulk executor, projection, authority records, Plex sync, Plex artist
merges with verification), Undo and the journal.

- `audit(whole=True)` (0.9.9) is the desktop's check, not an operation argument: every identity in
  one answer, each with `files_by_spelling` (`ArtistNameModel.files_by_spelling`): the distinct
  files that have a spelling, and how many change if the artist uses it, without and with the
  aliases. The page can so say what a pick changes before it is saved. The numbers equal
  `files_to_change` after the override; the test compares them for every spelling.
- Every move of a unification passes `AutomationService._artist_unify_move_scope`, the one seam: it
  opens `_plex_playlists().scope(moving_sources, operation_kind="artist.unify", moving=...,
  lazy=True)` once per batch, captures right before the write when a file moves, and
  `MoveRecorder.moved` forwards each committed (source, target) pair to the carry.
- Unify Undo goes through the hooked single and bulk Undo.
- `_plan_file` calls `write_refusal` (with the path limits and the rehearsal) before it builds a
  `FilePlan`; `execute` writes through `_write_isolating` (see "Failure isolation" under [The write
  path](the-write-path.md)).
- The Plex side is in "Plex steps of an artist-name unification" under [Plex](plex.md).

Tests: `tests/unit/automation/test_v0746_artist_names.py` (fake Plex),
`tests/unit/automation/test_v0746_artist_name_formats.py` (every format),
`tests/unit/automation/test_v0746_artist_names_interfaces.py`,
`tests/unit/automation/test_v099i_artist_names_check.py`.

**The tool page (0.9.9).** `ui/artist_names_tool.py` is the adapter and `ui/artist_names_panel.py`
its panel (`build_picture_panel`).

- A row's `payload` is an `Artist`: the check's own item, its chip and the picked spelling.
- `ArtistNamesTool.pick` changes the row only. `picks` keeps it through the next check and ends
  with the page. `preview` saves the picks of the artists it plans with `.overrides.set` first,
  because the plan follows the saved choices.
- A row starts unticked when its change has no Undo: a merge in Plex (`Artist.merges`), or no kept
  originals (`full_backups_are_on`).
- `preview` compares the plan with each row (`as_shown`: spelling, files, names, Plex artists). An
  artist that differs is left out and the others are planned again. The question lists every merge.
- Through the background server the plan and the Undo are followed runs
  (`tool_server_service._FOLLOWED_CALLS`). After each Apply and Undo the window drops its own
  ten-minute model.
- The service reads the whole library or nothing, so the tool has no `recheck`. A write names the
  artists it finished (`finished_artists`: every file their row counts is written, and no merge
  failed). Any other artist it took is left out until the next check. `ApplyOutcome.left_out` and
  `not_reached` give its reason for the detail pane.
- What a check left open is in `AuditOutcome`:
  - `unread` counts the files that were not compared, from `sources` (`files_unread`,
    `out_of_reach_count`, `manual_lane_rows_excluded`, `files_with_several_artists`), and 1 when Plex
    gave no answer;
  - `unsolved` counts the artists that nothing here changes, such as one whose name has to stay.
    Different artists that are kept apart are neither.
- An artist whose files agree while Plex lists it more than once has the group `ONLY_PLEX` and is
  among the ready ones. Its plan holds merges and no file, so `_merge_question` names only those.
- `Checked` words the heading: "Every artist has one spelling" needs a check of every file with
  nothing left open. A check of a name or a kind, or of no file, is not saved (`whole_scope`), so
  the Tools page never shows it as the check of the library.
- After the write, a merge that was left out keeps its artist on the list without a tick
  (`unmerged`). Every other cause of the result's status `attention`, such as a Plex sync that
  broke off, is a problem too (`_plex_behind`), so the card is never green.
- One write takes 64 artists, because the service merges the Plex artists of no more
  (`MAX_PLEX_MERGES`).
- `SpellingDelegate` paints the chips and picks on a click. The panel's event filter gives the
  table Left, Right and Space. A pick replaces one row in place (`update_review_rows`): filling
  10,000 rows again takes 2.5 s, one row 0.05 s.

Tests: `tests/ui/test_v099i_artist_names.py`, `tests/ui/test_v099i_honest_end.py`,
`tests/ui/test_artist_alphabet_tool.py`.

</details>

<details>
<summary><strong>Read-only measurement scripts</strong></summary>

- `scripts/audit_path_limits.py` (path limits).
- `scripts/measure_duplicate_copies.py` (see "Duplicate-copy measurement" under
  [Duplicates](duplicates.md)).
- `scripts/measure_plex_artists.py` (see "Plex artist repair" under [Plex](plex.md)).

</details>

<details>
<summary><strong>Library coverage audit</strong></summary>

- `application/library_coverage.audit_library_coverage(factory, roots, ...)`: the inventory under
  the roots in one query and one `os.scandir` walk that pops the seen rows; the remaining rows
  are gone when their folder was listed (or the walk completed and no unreadable folder or
  offline root is above them).
- Service `library_coverage_status` and `library_coverage_audit`; operation and run spec
  `library.coverage.audit` (hooks `items`).
- Tests: `tests/unit/application/test_v0788_library_coverage.py`,
  `tests/unit/automation/test_v0788_library_coverage_interfaces.py`.

</details>

<details>
<summary><strong>The approved-contradictions audit</strong></summary>

- `automation/approved_contradiction_operations.py`: `ApprovedContradictionOperations.audit`
  (`library.approved_contradictions.audit`: song-key groups, union-find by `_same_audio`),
  `preview_rewrite` / `execute_rewrite` (`.rewrite.preview` / `.rewrite.execute`:
  `approve_values(lock_filename=True)`, then `preview_review_apply` / `execute_review_apply` with
  `path_update_mode` `keep_current`). Setting `approved_copy_contradictions` = `rewrite_follow_up`.
- Evidence: `application/contradiction_evidence.py` (`ReleaseFacts`, `ReleaseFactsReader`,
  `group_dates`, `pair_identity`, `FolderAlbums`) feeds `_with_facts`, `_recordings`,
  `_album_keys`, `regional_twin`, `editions_differ` and `_component_items`. The audit reads
  MusicBrainz's stored release facts, never the Library's majority
  (`approved_contradictions_evidence` = `release_facts`); two approved copies are one recording
  only by a direct aligned fingerprint match (`approved_contradictions_identity` =
  `aligned_pair`).
- Authority: `album_role(va_authority=)` uses the existing detectors (`compilation_series`,
  `release_policy.looks_like_compilation_title`, for VA albums `is_hits_compilation_title`;
  research's `VA_ORIGINAL_MARKER` / `HITS_COMPILATION_LEAD_MARKER` in the applied candidate's
  `query_summary`, read as `_Copy.summary`); `ruled_album` (the album-choice settings);
  `_album_date` (the copy whose date decides); `_Spellings` (`LibraryAlbumSpellings`,
  `ArtistNameAuthorityStore`); `ArtistSpellingAuthority`, `ReleaseTitles`; `_review_item`.
  Settings `approved_contradictions_spelling`, `approved_contradictions_va_authority`.
- Values: placeholders count as missing values; a copy with an album decides; a missing decision
  value keeps the copy's own. `_Copy.sequence` / `order` orders same-second approvals.
  `superseded_approvals`, `linked_recording_ids`.
- Album rips stay intact (`approved_copy_album_rips` = `leave_intact`); regional twins: differing
  editions are both kept, one edition under two titles follows the original edition
  (`approved_regional_twins`); a longer tape rip is writeable
  (`approved_longer_copy_no_fingerprint`).
- `write_reviewed_values` is the shared approve-values + Apply write (`expected` refuses a
  convergent write).

</details>

<details>
<summary><strong>Placeholder audit</strong></summary>

- `placeholder_audit` behind `library.approved_placeholders.audit` reports approved values that
  are placeholders (`is_placeholder_date`, `is_placeholder_album`).

</details>

<details>
<summary><strong>Stale album frames and track totals</strong></summary>

- `application/stale_frames_audit.py` (`library.stale_frames.audit`) lists files whose album
  frames are stale (see "Album frames" under [The write path](the-write-path.md)); the rewrite is
  `library.stale_frames.rewrite.*`.
- `application/track_totals_audit.py` (`library.track_totals.audit`).

</details>

<details>
<summary><strong>The library manifest</strong></summary>

- `application/library_manifest.py`: `export_manifest`, `verify_manifest`, `read_manifest`
  (`library.manifest.export` / `.verify`); `decoded_md5` runs ffmpeg `-f md5`. Settings
  `library_manifest_scope`, `library_manifest_decoded_md5`. `export_manifest` takes
  `count_first` (list every file first: progress against the whole scope) and `hash_files`
  (sizes only), and remembers a stop it saw anywhere, so a walk cut short is never written as
  complete.

</details>

<details>
<summary><strong>Library integrity audits</strong></summary>

- `application/library_history.py`: `load_history` reads what the app recorded about Library
  paths in one pass (inventory paths and path history, the journal index of
  `credits_audit.journal_index` for moves and writes, lossless conversions, the repair journals,
  truncated-frame receipts, managed removals and their restores). `LibraryHistory.trails`
  gives one `Trail` for every song that ever had a path: where that song went, whether it is there
  now and which removal took it. It follows the inventory record, so another song that got the name
  later has a trail of its own. `recovery_state` says where a removed copy is. `known` holds each
  path's last recorded size and whether a scan saw it changed outside BeatNeat.
  - `stays` gives the time a song was at each of its paths. The first one starts with its first
    scan, or when the song before it left. `trail_at` gives the song that had a path at one moment;
    `Trail.unsure` says that the records can't tell.
  - `lives` splits an inventory record into the songs it had. A scan gives a file the record of its
    path, also when BeatNeat had removed or converted the song that was there before.
  - `steps` gives everything BeatNeat did to one song's file, the newest first: journaled writes,
    repairs and conversions, each with the size and hash before and after it.
  - `kept_copies` follows a duplicate removal to the copy that was kept, also through further
    removals. `untouched` says whether the records prove that a file is what it was at a moment: a
    scan or a journal step, with the same size and date (or bytes).
- `application/backup_comparison.py`: `list_audio` (folder listings only), `classify`,
  `classify_missing`, `classify_changed` and `compare` (the classes `unexpected`, `not_compared`,
  `removed_by_app`, `poorer_duplicate`, `before_first_scan`; counted `unchanged`, `moved_by_app`,
  `written_by_app`). A pair whose folder does not answer is skipped. `list_audio` collects each
  folder, file and link it could not look into (`Unread`). `unaccounted` checks a written, moved or
  kept file against the last recorded size before it is counted as fine. BeatNeat's own writes must
  also lead back to the backup copy without a gap. Where they don't, the sound decides.
  - A conversion gives a song another sound. Its original in the recovery folder speaks for it.
    Without one the answer is `UNPROVEN_NOTE` (`not_compared`), never a counted file.
  - An explanation is not the song. "There" needs a file that is proven now, so `removed_by_app` is
    never a part of the all-clear, and a removed duplicate is `poorer_duplicate` only with a proven
    kept copy (`_kept_lost`): `untouched`, or else its sound (`_by_sound`). A length proves nothing.
  - A removal explains only the song that was removed (`not_the_one_removed`), and only while no
    scan, rename or write had the song after it.
  - `_Judged` compares the sounds of a few hundred songs side by side. A stopped comparison goes on
    from the first song that was not judged.
  - When several songs had a path, all of them must be accounted for, unless the backup copy's
    SHA-256 or its sound says whose copy it is.
  - `tests/unit/automation/test_v0910_backup_chains.py` compares random chains of changes with a
    model that knows the truth. A new kind of change belongs there too.
- `application/sound_match.py`: `same_sound` compares the sound of two files without their tags, by
  its length from the headers or by its bytes. `same_recording` compares the fingerprints of two
  whole files, whatever their formats, up to the end.
- `application/manifest_check.py`: `run_check` (the incremental manifest, `diff` against the
  previous check, the report, pruning the check's own files) and `latest_report`.
- `application/manifest_schedule.py`: `decide`, `latest_moment`, `next_moment`, the state file
  and `ManifestCheckMonitor`, which the API server starts in
  `AutomationService.start_update_scheduler` and which submits `library.manifest.check` as an
  operation run (transport `schedule`).
- `application/genre_loss.py`: `find_genre_losses` and `judge` over the genre repair's
  `JournalIndex` (now with every before-state genre and the tag system); the genre repair adds
  its rows in `_plan_lost_genres`.
- `automation/integrity_operations.py`: `library.genres.loss_audit`,
  `library.backup_compare.audit` (reports under the data folder's `backup-compare`, a stopped
  comparison kept per mirror set) and `library.manifest.check`. The settings rows are
  `ui/integrity_settings.py`.
  - A stopped comparison keeps a digest of the listed files. When files came or went since, the
    next run starts over: its position would point at other files.
  - A report has one finding to a line (`_finding_lines`) and is still one JSON document. It is
    written and read a finding at a time, so a long one doesn't hold the interpreter lock.
    `report_rows` reads the first findings for the page without the rest.
  - When a rule of the comparison changes, count up `rules` in the digest of a stopped comparison:
    what older rules counted is never gone on with.
  - `backup_compare_again` compares only the files it is given (the desktop's `recheck` after a
    restore or its Undo).
- `ui/backup_compare_tool.py`: the adapter on the redesigned page (0.9.10). Its `BackupFacts` say
  what the last comparison read.
- `ui/backup_compare_answer.py`: `BackupAnswer`, above the page's own table.
  - The all-clear needs `BackupFacts.all_compared`, a finished check, no option changed since, and
    no row that is missing, not compared or from before the first scan. With songs that BeatNeat
    removed it says "Nothing else is missing", is not green and counts them.
  - `ListedAnswer` counts the rows once, inside the check. The page only draws it.
  - An album's **Restore** ticks that album's rows and calls `ToolRunPage.apply_checked`: the
    plan, the confirmation, the write and the Undo are the page's. It never writes by itself.
  - `UndoLeft` lists the files an Undo refused or did not finish, with the reasons.
  - Tests: `tests/ui/test_v0910q_backup_compare.py`. `tests/ui/test_v0910_backup_loss_table.py`
    has every way to lose a song: add a new way there.
- `application/interrupted_restores.py`: `settle_broken_restore` finishes a restore that broke off
  after its file was back, as the next start would. What it can't finish waits
  (`RestoreUnfinishedError`): `waiting_restores` lists it on Home and in Activity. Tests:
  `tests/unit/automation/test_v0910_broken_restores.py`.

</details>

<details>
<summary><strong>Full-decode verification</strong></summary>

- `audio/decode_verify.py`: `verify_file` (one ffmpeg decode to a pipe, measured as it streams
  by `PcmScanner`: 10 ms frame levels for the dropouts, whole zero frames for the zero runs; the
  FLAC MD5 through ffmpeg's `md5` muxer at the file's bit depth), `verify_detached` (a worker
  process of `application/parallel_work`). The runner is `quality_analysis._run` with
  `on_stdout`. The decode reads the duration directly from the file. For an incomplete
  WavPack block, `wavpack_decode_header` uses the sample count and rate. For a truncated
  Matroska segment, `truncated_duration` accepts a complete duration and a single audio
  track near the start. The strict readers for other operations keep their checks.
- `domain/decode_verify.py`: `DecodeMeasurement`, `verdict` (`THRESHOLDS` per sensitivity),
  plain-words `Finding`s.
- `db/decode_verify_repository.py` (`decode_verifications`, migration 0101): keyed by the
  normalized path, current while the Library row's size and modification time are the measured
  ones; `summary_in` (joins the Library), `counts_in` (Analytics, no join), `rejudge`, `prune`,
  `damaged_keys`. `duration_recheck_keys` selects only Verified v1 and v2 decodes missing
  both codec and length for `.wv`, `.mka`, `.mkv` and `.webm`. A v3 measurement settles
  that recheck even when no length is available. Each full save takes its generation from
  `decode_full_saves` in the same transaction. Rejudging the sensitivity must still match the
  generation read at the start, even after pruning and reinsertion. Stream-only updates and
  run credits leave the full decode generation unchanged.
- `automation/decode_verify_runs.py`: `library.decode_verify.check` (cache-only research),
  `.audit` (a run; chunks admitted as `.check`), `.findings`. `application/decode_damage.py`
  feeds Damaged sources, Approve All, Full Auto's source health and Home. During a targeted
  recheck, `_Verifier.kept_reason` requires two matching results for a readable file at
  its Library size and modification time before replacing Verified with Can't be decoded.

</details>

<details>
<summary><strong>Finding songs to trim</strong></summary>

A wrong proposal is worse than a missed one: every rule below leaves a song alone when it is in doubt.

| Module | What it does |
|---|---|
| `domain/audio_trim.py` | `TrimRequest`: the one planned cut the trim tool takes |
| `domain/edge_silence.py` | Silence at an edge from the levels of 10 ms frames: exact zeros, or under the level setting |
| `domain/trim_evidence.py` | Another song at an edge: the evidence, what is held back and why |
| `domain/trim_plan.py` | One proposal per file, from both, and how certain it is |
| `audio/edge_audio.py` | `read_edges` (a seek to each end) and `read_whole` (one decode: the levels, the exact length in samples, both ends) |
| `audio/edge_texture.py` | `EdgeSound`: whether a quiet stretch holds a tone or hum (no add-on needed) |
| `audio/song_edges.py` | Lines a file up with another copy to the sample; how much the sound changes at a place |
| `application/audio_trim_copies.py` | Pairs of copies lined up by their stored fingerprints; reads no file |
| `application/audio_trim_reads.py` | The reads, in worker processes |
| `application/audio_trim_find.py` | The job, a folder at a time |
| `db/audio_trim_repository.py` | `audio_trim_scans` (measurements by size and time) and `audio_trim_findings` (migration 0188) |
| `automation/audio_trim_find_operations.py` | `audio.trim.find`, `.findings`, `.dismiss` |
| `ui/audio_trim_page.py` | The page, on `AudioToolPage` (`ui/audio_tool_page.py`): where to look, one song after the other, the trim |
| `ui/audio_trim_overview.py` | How many songs were found and how sure, and the table of a trim |
| `ui/audio_trim_detail.py` | The song shown, with `trim_waveform.py` for its picture |
| `ui/audio_trim_words.py` | What a run or the trim tool answered, in words |
| `ui/audio_trim_work.py` | The calls (`SongTrimmer`) and the marked cuts (`CutBook`) |

**The keys of the page** (T, N, S, J, K, U and Space) act only while a song is shown, and never while
the focus is in a field.

**A trim is exactly what was asked for** (0.9.10). A confirmation holds for the songs and cuts that were
checked. Right before the question the page compares each request with the marks (`_changed_since`),
leaves out what the person changed meanwhile and checks the others once more. Continue does the same.
A refused, failed or unfinished song loses its mark. Tests: `tests/ui/test_v0910v_trim_answers.py`.

**The sound** of the page ends when the page is hidden. The window tells the page only about songs it
started (`MainWindow._show_playback_status`). Stop also ends a start that is still being checked
(`PlaybackRequest.cancelled`). Tests: `tests/ui/test_v0910v_playback_stop.py`.

**Where the song begins.** The two copies' spectra are lined up at five places, so a copy that runs a
little faster still fits; the waveform then gives the sample. The cut goes where the file's bands hold
no more than the copy explains: from there the other song can no longer be heard. At a hard switch
that is the song's first sample. Levels are the louder channel's and spectra the sum of both, so an
intro in opposite phase is heard. The end is the start of the same song played backwards.

**Hidden files are no songs.** A repair keeps the original and the new file beside a song under a hidden
name for a moment, or until the next start after a stop. Scans leave such names out, and so does
`load_songs`, whatever the Library holds: they are not read, listed, counted or taken for another copy.

**Another song is always Check it yourself.** Two files that differ never tell which one is damaged: an
extended mix, an album version and a copy that lost its first seconds all look alike. Tags don't tell
either: a comment or a label can hold the name of a radio program. So `RecordingVerdict` has no
confidence at all, `plan_trim` gives such a proposal `check`, and the table refuses any other
(`ck_audio_trim_findings_certain`).

Beside another copy it is a question only with one of these; otherwise it is left alone
(`longer_version`):

- **A break and another sound:** a pause between the two songs, and a sound of its own for the other one.
- **The shift** (`recorders_shift`), and two other songs of the folder with about the same one: another
  song at one edge, about as much of the own song missing at the other, both in the middle of sound, and
  a copy that begins and ends naturally.

**What always holds.** Any difference in the title, its labels or the bracketed labels of the file name
makes another version (`same_version`). Speech always holds a cut. Music after two seconds of silence at
the end is a hidden track, whatever else speaks for a recording.

**What is offered** (`TrimOffer`). With another copy the two files are to be compared (`compare`), and
`CutBook` gives no request until the song is chosen. A file as long as its recording is not cut.

**Shown without a cut.** Speech and the right length hold a cut, but they do not hide a file that shows
the shift with at least `SHIFTED_SECONDS` at both ends, the smaller of the two at least two thirds of the
larger. That one is a `compare` on **Check it yourself** with no cut and no request. Its first reason
says what was measured. It calls the copy complete only when that is as long as the recording
(`copy_is_complete`): a copy that lost its first seconds looks the same. Two cases stay unmentioned:

- nothing is missing at the other end, such as beside a spoken intro;
- the file only holds more music, which may be what the other copy lost.

**Sounds in a silence.** A click is short and broadband. A tonal sound is music, however short, and the
silence ends there. A faint tone or hum under the level setting makes the silence **Check it yourself**.

**One odd song is its own result.** `unreadable` is the decoder's finding about the file. Every other
read that goes wrong is `failed`: it is listed (`AudioTrimRepository.not_read`), never used, and tried
again by the next run, and an earlier finding stands. Only a decoder that cannot start is raised. The
finder judges and saves each song by itself when something about it breaks, and names it in `problems`.
A stored finding that cannot be read is an item with a `problem`.

**What a look leaves open** (0.9.10) is its result's `unread`, `{reason: files}`. The page adds up the
looks since the last one at the whole Library (`last_unread`), takes `unreadable` from the stored
measurements, and shows both as a `LeftOpen` (`ui/tool_left_open.py`). `left_alone` and `not_supported`
are not in it. Tests: `tests/ui/test_v0910v_trim_unread.py`.

**Nothing is proposed for a song before its whole album was looked at**, so a pause in the middle never
leaves a cut inside an album that plays on. What was read is kept earlier: at the end of each folder, and
at least every 30 seconds while files are read. A killed run loses no more than that.

**After a trim that did not finish** the page takes nothing from the run, only from the journal
(`unfinished_trims`):

- It counts the songs of the run. The page says so once and opens Activity for Undo. For a run that failed
  or was refused while the page was open, that is at once, with the error.
- It names each trim that a start looks at again (`repair_owners.looked_at_again`), with the words
  Activity has for it (`activity_feed.not_finished`), for as long as it is open. The page does not look
  at the files itself: [the recovery](../data-safety/audio-repairs-and-conversions.md#one-repair-from-start-to-undo)
  does, and writes the reason into the journal.
- A refused run (`refused`) is followed by a new preview of the songs that were agreed to, which names
  the ones that changed.

**A dismissal belongs to the audio** (`audio_identity`, a hash of the decoded samples). It moves with a
file that gets another name or other tags. A finding whose other copy has left the Library is not shown.

**Positions** are counted from exact frame places (`edge_silence.frame_place`): at 22,050 Hz a frame of
10 ms is 220.5 samples.

**Scans.** Raise `SCAN_VERSION` when a measurement changes. The judgement is made again from the
kept measurement on every run, so a changed rule or setting needs no new version.

**Test songs** are made in `tests/trim_songs.py`: sustained chords with a lead voice, crowds, hiss,
crossfades and a station's sound. Add the case a rule must leave alone there before the rule.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Plex](plex.md) · Next: [Settings, curation rules and profiles](settings-and-rules.md)
