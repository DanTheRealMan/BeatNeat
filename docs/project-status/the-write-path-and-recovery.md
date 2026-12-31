# The write path and recovery

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Full Auto, tranches and operation runs](full-auto-and-runs.md) · Next: [Artwork](artwork.md)

| Capability | Current behavior |
|---|---|
| Apply | Single and bulk Apply (up to 256 per transaction) of approved manifests through staged, verified, journaled transactions with identity-checked Undo; `apply_changes_immediately` (off) lets one desktop click authorize the exact write |
| Naming | Six safe presets plus closed-field templates; filename-only presets rename in place, folder templates reorganize below the library root |
| Local lyrics | `lyric_export_events` records exports, proven moves and Undo. Export requires stable file numbers. Recovery waits for the song folder. Rename takes unchanged exports even with copying off. Undo leaves changed or disputed exports behind. Activity can close an interrupted export without touching files. An import uses the existing metadata transaction. |
| Rename companions | Review exact same-stem lyrics and image moves in Rename. One preview can carry shared folder images when it moves the whole album to one folder. Backups and Undo cover the companions too. |
| Local playlists | Review Apply, Bulk Apply, Rename and direct removal from Library, Duplicates and Unreadable files, format replacement and re-audit swaps list the exact M3U and M3U8 lines they will update in saved Library folders and in each enabled Kodi device's **Playlist folder** (entries in Kodi's path form, through its folder mappings; smart playlists only reported). Managed recovery restores the original audio and playlist bytes. A Windows Recycle Bin removal with affected playlists requires a choice. Planned duplicate batches with affected playlists require a separate removal preview. `playlist_files_follow_changes` is on by default. |
| Rename | `library.rename.preview` / `.execute` / `.undo` apply the saved naming to 1-256 exact paths independently of approval |
| Paths too long to write | A path over 240 characters below the library root is renamed to its standard name shortened to fit by any write that would keep it (`over_long_paths` `shorten`, the default) or skipped with a reason (`skip`); kept names are judged on safety, not the renderer's spelling; one refused file never stops a run (Activity lists it); `library.paths.check` and Home's Shorten names find and rename them |
| Delete | `library.delete.preview` / `.execute` for the selected rows. Verified managed recovery is the default. The Recycle Bin is an optional local destination |
| Delete companions | Explicit Library removal can back up and recycle orphaned lyrics or images. Share companions move to verified managed recovery. Undo restores companions from the exact backup. |
| Tag preservation | Every writer proves that every unmanaged value survives before promotion (`audio/tag_preservation.py`) |
| Write readiness | Bounded read-only checks and rehearsed tag writes refuse a file before any intent, backup or staged copy |
| Release identity | Writes manage MusicBrainz release ids in each container's Picard keys |
| Recovery | Startup recovery and History reconcile roll forward, set aside or supersede interrupted writes; ambiguous states fail closed |
| Recovery capacity | Optional recovery-location limit with a proposed size, batch forecasts and a background usage refresh |
| Backups | Verified backups per backup strategy, measured usage limits, manual retention and an audited Clear All |

<details>
<summary>Transactions, Apply and naming</summary>

- **Transactions.** Durable exact execution snapshots, operation-unique backup and staging, verified
  no-replacement promotion, restart-safe projection and recovery, and identity-checked Undo for
  metadata, path and artwork changes. Deliberately kept per write: the verified backup (per backup
  strategy), the staged copy and its checks, each durable journal event as its own commit before its
  step, a source re-hash before promotion, and the promoted file's hash and projection verification.
- **What was measured comes back with the file** (0.9.10). When an Undo or a restore brings back
  the same bytes, the Library keeps the file's fingerprint, integrity check and quality. Other bytes
  get nothing. A song whose change was undone says **Undone** in Library and Review.
- **Review selections.** Both backup settings work for any selection size. Activity offers
  one Undo. Apply keeps verified copies for songs with approved covers at every batch size.
  History restores other songs from saved tags and unchanged audio.
  Files whose old tags cannot be separated safely keep their copies.
- **Bulk Apply/Undo.** 2-256 exact approved manifests with immutable per-member execution snapshots,
  preassigned durable operation identities, reverse-order compensation, restart recovery and a
  sortable batch History feed; bulk Apply/Undo events store repeated intent lists compactly. The
  primary Apply sends one selection to single-file Apply and 2-256 to the all-or-restored Bulk
  Apply; it stays actionable during automatic artwork discovery, which stops before Apply resumes.
  0.8.65: a batch asked to keep its files (`when_stopped="keep_written"`, for Bulk Apply) stops
  at the file it cannot finish, keeps the files already written and sets only that file aside;
  a stopped batch is closed at the next start or by Reconcile inventory once its files are
  settled, counting files written, put back and not started. 0.9.9: when the batch moved songs and
  stopped before it updated their playlists, the next start puts the songs back, or the batch
  stays in the recovery list with its Undo (always with Plex or Navidrome connected, because only
  the Undo takes the songs' history there along). Everything such a batch wrote can be
  put back in one go (`review.stopped_batch_undo.*`, Activity's **Undo everything this batch
  wrote…**), each file through its own Undo, newest first, with its repairs when asked; a file
  changed since, or without a backup, is refused and listed. Only the files the confirmed
  preview offered are put back, one run at a time, and the run's counts and reasons show on the
  Bulk Apply's row. Activity also offers **Undo…** on a group of separate Review writes. The
  same runner restores the confirmed files newest first, recording each Undo in the file journal.
  A rollback never replaces another file at the old name.
- **Dropped Plex history (0.8.65).** Ratings, plays and playlist places a stopped batch closed as
  "the file did not move" although the file moved are recorded again and carried at the next
  start (`application/dropped_plex_history`, `automation/plex_history_repair`), once per start
  (`repair_once`). An open playlist record waits while the batch of the write that moved its
  file has not ended (`writes_of_running_batches`).
- **Downgrade below 0.8.65.** A build older than 0.8.65 refuses to append to a file write that
  carries `source_removal` (a delete still pending when it was recorded): that write's Library
  update stays pending until 0.8.65 or later runs again. Reading, History and Undo still work.
- **Immediate Apply.** With `apply_changes_immediately` on, the count-aware desktop click is the
  exact write and path authorization without pop-ups; source revalidation, verified backup,
  occupied-target refusal, History and Undo stay enforced, and automation confirmation ids stay
  mandatory. Previews distinguish `none`, `rename` and `move` path changes.
- **Share round trips.** One `lstat` per path component (links, dangling links and reparse points
  refused); the staged write reuses the journal's before-state snapshot for the invariant; previews,
  execute re-plans and identity capture read up to eight files at once in file order
  (`application/batch_reads.ordered_reads`); writes stay one file at a time.
- **Naming.** Windows component sanitization, traversal, absolute and arbitrary-format rejection, a
  live target preview, collision-safe in-place metadata fallback, filename-versus-folder-move
  classification and exact path authorization. Path rendering renders only the template's fields and
  shortens over-long values at a word break in folders and file names only (tags keep the full
  value). A rendered file name is at most `filename_max_characters` (180, 32-255) characters and
  `filename_max_utf8_bytes` (255, 64-255) bytes, each rendered folder within both limits, and the
  relative path within 240 UTF-16 units below the library root (less beside a deep root when
  `path_length_limit` bounds the full path). A locked or Keep Current filename, or any name a file
  already has, is never shortened and is checked against the UTF-16 limit only.
- **Path length** (`path_length_limit`, Settings > Tags and names: `auto`, `windows_max_path`,
  `long_paths`). `auto` applies 259 characters per full path and 247 per new folder only when the
  process lacks Windows long-path support; `windows_max_path` always applies them.
- **Bounded derived names** (`domain/path_limits.bounded_operation_name`). Every name a write
  derives from a file's name (Apply/Undo staged and rollback copies, durable-copy temporaries, cover
  staged, Undo and rollback copies, rename staging copies and numbered backups, conversion staging,
  encode and restore copies, duplicate and folder-art restore copies, export and settings-profile
  temporaries) keeps the `.{stem}.{token}.{marker}{suffix}` form when within 255 UTF-8 bytes, 255
  UTF-16 units and 259 characters beside its folder; otherwise the stem is shortened (trailing
  spaces and dots removed), never the token, marker or extension; a marked copy without an operation
  token (`bounded_marked_name`) carries a 16-hex digest of the full name. A manifest whose staged
  name had to be shortened binds `staging_name: bounded-v1` into its identity; every other manifest
  keeps its id, snapshot and backup slot; a decision that failed with an over-long name gets a new
  manifest. Journal, Undo-parent, Undo-stage recovery and rollback-copy disposal accept both names.
- **Visible names.** Each leading "." of a rendered file or folder component, a locked or Keep
  Current filename, and the occupied-destination fallback is written as U+2024 ONE DOT LEADER
  (`visible_path_component`, `with_visible_filename`) and read back as "."; "." and ".." render as
  "_"; reserved names and " (2)" suffixes are unchanged; a hidden target file name is refused;
  `library.rename.preview` / `.execute` repair hidden names. A kept hidden folder below the library
  root is kept as it is, or (`hidden_folders` = `make_visible`, 0.8.37) written in its visible
  spelling, so the write moves the file out of it. Plex folds paths with NFKC, so a
  renamed U+2024 file matches like the "." spelling without binding to another file's item.
- **Occupied names.** When another file holds the standardized name, the write keeps the file's name
  and reports `filename_collision` (`path`, `compared_with`, `in_library`, `size_bytes`,
  `same_size`, `byte_identical`, `audio_identical`, `fingerprint_identical`) on Apply preview and
  execute, bulk Apply (`filename_collisions`) and Full Auto (`filename_collision_count`, attention);
  the occupant is only read. A rename onto a removed duplicate copy's name works (the removed record
  keeps its evidence under a retired key); refusals are typed 409 `filename_rename_refused`,
  `filename_rename_rolled_back`, `filename_rename_recovery_required`.
- **Case-only renames** run after the in-place write through a temporary staging name, after the
  durable `FILESYSTEM_COMMITTED` event, without touching the payload; a failed rename leaves the
  committed file under its previous case.
- **Rename and Delete.** Rename skips already-matching tracks, withholds occupied or duplicate
  targets without blocking independent changes, creates verified backups, projects the new paths,
  records its own History stream and supports exact Undo. Delete records History and advances the
  selection to the next visible track; `library.delete.execute` `failed` entries carry their
  `operation_id`, and its journal accepts a duplicates removal's context (run, group, kept copy).
- **Values written.** A reviewer's album artist is written even when nothing else changes (an item
  whose write would not carry it needs attention, `reviewer_values_not_written`); a reviewer's own
  value is written as given (`manual_value_convergence`). Album convergence stays within one act and
  follows the spelling order (`album_artist_convergence_scope`,
  `album_artist_convergence_spelling`); previews report `value_convergence`. A featured credit is
  never written as the album artist (`album_artist_featured_credit` = `primary_artist`); a twin
  whose album artist names a guest is left for Review; a soundtrack credited like a multi-artist
  recording ("A & B") is a several-name soundtrack (Various Artists). Full Auto's own rename keeps
  the written file's record.
- **Spelling kept.**
  - A researched title equal to the file's except all-lowercase or missing spaces or punctuation
    is not written (`drops_only_title_styling`; Review says *(research drops its capitals, spaces
    or punctuation)*).
  - A researched artist or album artist equal to the file's credit minus some leading or trailing
    punctuation or look-alike dots keeps the file's spelling (`drops_only_credit_punctuation`).
  - A value that only removes the file's diacritics (combining marks or an ASCII fold of ø ł đ ħ ŧ
    ı ð þ æ œ) keeps the file's spelling (`drops_only_diacritics`).
  - These apply on every route, in approvals and in Review, report `spelling_kept_fields`, keep
    the file's spelling as the proposed value (not a lock) and count as the same album for the
    date checks; title case, typographic apostrophes, added punctuation, added diacritics and
    dropped tagger filler are still written; a proposal that adds one diacritic while dropping
    another is written; `review.approve_values` is exact.
  - Manual approvals write typographic marks research adds (for example MusicBrainz's U+2010
    hyphen) through the shared spelling policy (`with_file_spelling`), while Full Auto's
    title-in-doubt guard keeps the file's ASCII hyphen.
- **Look-alike punctuation.** U+2024, U+2236, U+2044/U+2215, U+2217, U+FF1F, U+01C0 and U+29F5 are
  written as the real character; identity comparisons treat both spellings as one; approvals record
  kept fields with real punctuation and Apply repairs the album artist
  (`lookalike_punctuation_repaired`). Under `featured_artist_policy` = `primary_only` dropping a
  featured guest is the same act for Full Auto's artist gate; a "with" guest stays an accompaniment
  the library keeps.
- **Featured artists.** `featured_artist_policy` defaults to primary-only, or proposes a
  standardized `Primary feat. Secondary`, or removes the featured artist;
  `featured_artist_join_style` selects `feat.`, `featuring` or `ft.`; the raw provider credit stays
  as evidence; Review, single and bulk approvals and the filename fallback all apply the policy.
- **Track and disc numbers** come from the proposed release (`album_change_track_numbers` =
  `release_or_clear`; `release_or_keep`, `keep`). `review.approve_values` accepts numbers without an
  album change and Apply writes them.
- **Album frames.** An album write aligns the original-date frames and clears the compilation flag
  and a Various Artists sort (`album_write_original_frames` = `align`); a dateless album write
  clears the compilation frames (otherwise the `no_album_frame_plan` skip); per-file refusals are
  isolated (`IsolatedMetadataWriter`). Stale frames are listed by `library.stale_frames.audit` and
  rewritten by `library.stale_frames.rewrite.preview` / `.execute` / `.undo` as tranche
  `frames_only` rows (Apply refused on any other change); Full Auto and the Apply preview count
  stale frames as a write; consolidation after the rewrite: `stale_frames_rewrite_consolidate` =
  `after_verify` (`confirm`). Frames-only writes keep their backup (`frames_only_backup`) so
  `review.undo` works right after them.
- **Clearing fields.** Values rows may `clear` date, genre, track or disc, journaled with the
  before-state, backup kept, undoable; a cleared date also removes the original-date frames.
- **Credits** (`audio/credit_values.py`). A composer, producer or publisher set to the value the
  file already reads is left exactly as is; a changed producer replaces only producer entries (other
  role/person pairs keep text and position, the file's role spelling kept), written one entry per
  person; removing a role removes only its entries; v2.3 IPLS stays IPLS, IPLS beside TIPL is kept,
  Latin-1 lists gain Unicode only when needed; the staged copy is verified for every unmanaged pair
  and TMCL.
- **Release identity** (`domain/release_identity.plan_release_identity`). An album change to a
  MusicBrainz release writes its release, release-group, recording (and qualifying artist and
  album-artist) ids, type, status and country and removes the former release's edition ids; an album
  change without one removes release-scoped ids, keeping the recording id and AcoustID; an unchanged
  album keeps them and fills missing ones of the same release. Ids are written in each container's
  Picard keys, read and written symmetrically (a write removes every alias the reader maps),
  verified in the staged copy and restored by Undo; only changing fields are managed;
  `review.apply.*` return `release_identity`, the bulk preview `release_identity_changes`. AcoustID,
  MusicIP and AccurateRip keys, label, original date, media format and script are never touched.
- **Structured Deep Research claims** (Genre, Composer, Producer, Publisher/label) and the original
  album's validated first-release date (TDRC) apply transactionally to standard frames; a missing
  chronology keeps the current date.

</details>

<details>
<summary>Tag fidelity, write readiness and failure detail</summary>

- **Tag preservation invariant** (`audio/tag_preservation.py`). Every writer runs it before
  promotion: single and Bulk Apply, Full Auto, the artist-name unification, the release-id and
  credits repairs, the lossless conversion's tag write, cover embeds and the truncated-frame repair.
  Every unmanaged value (`metadata_scope`, `cover_scope`) must keep its values in order per key,
  apart from documented normalizations; otherwise `TagPreservationError` fails closed (HTTP 409
  `detail.preservation`). The invariant has no strictness setting and no option to accept a loss: a
  value that cannot be preserved is a reason to inspect the file.
- **ID3 fidelity.** ID3v2.3 saves keep several values (MusicBrainz ids keep Picard's "/" form);
  frames are rewritten as stored (RVAD, TRDA, TSIZ, TORY, EQUA, TYER/TDAT/TIME survive);
  multi-valued TCOM/TPUB are kept; an ID3v1 comment is written back; a genre frame from which the
  managed genre is read is kept with every genre, and the rewrite reads the ID3v2 tag without the
  ID3v1 merge. Empty ID3 text frames (only an encoding byte and a BOM) are written back byte for
  byte (`keep_empty_text_frames`). Unparseable frames Mutagen would drop (judged frame by frame) are
  handed back and written verbatim with their header flags (`id3_writer.keep_unparsed_frames`); an
  ID3v2.4 tag holding one is saved as v2.4; a frame of a managed field is replaced; when such a
  frame still cannot be kept the refusal names the frame and its meaning and says to remove it with
  a tag editor.
- **Exact frames** (`id3_writer.exact_frame_refusal`). A frame is planned only when some encoding
  round-trips its values in ID3v2.3 and v2.4 (`exact_frame_round_trips`); the writer keeps the
  frame's encoding when it works, else UTF-16 (`exact_frame_encoding`); unstorable frames stay
  joined (`joined_frame_not_representable`, `joined_frame_not_writable`; at most 64 values, 32,768
  characters per value and 65,536 per frame); refusals raise `ExactValueError(field, reason)`.
  Before every ID3v2.3 save, `store_values_exactly` gives a Latin-1 frame whose empty last value
  would not read back UTF-16. `isolate_failure_class` (on) leaves out every remaining file whose
  plan writes the same field after an `ExactValueError` (`same_failure_class`, `failure_class`,
  `same_class_excluded_count`).
- **Journaled before-state.** Each Apply's PREPARED event carries `tag_before_state` (every value,
  credits and multi-valued keys first; pictures and values over 2,048 characters by SHA-256; at most
  16 KB; shape-validated) unless `journal_tag_before_state` (on) is off.
- **Front covers only.** Cover writes replace only front-cover pictures (type 3 and 0) with the new
  cover first (MP4 `covr` has no type); other pictures are kept. An APIC typed "image/jpg" or
  "image/pjpeg" over JPEG bytes reads, reports and is re-embedded as image/jpeg; a type naming
  another format is refused.
- **Write readiness** (`application/write_readiness.py`, read-only, shared by bulk planners). It
  checks `damaged_source` from the stored audit (no I/O), then the format writer's own preconditions
  (`id3_writer.require_id3_writable` for MP3/MP2, `MediaBackend.require_writable` for the other
  formats), reading at most the tag, 64 KiB-1 MiB of audio and container headers. Reasons:
  `not_writable_codec_mismatch` with `detected` (`aac_adts`, `mp4`, `flac`, `mpeg_layer_2`,
  `zero_filled`, `empty`, `mpeg_audio_after_non_audio_bytes` with `mpeg_frame_offset`),
  `not_writable_structure`, `not_writable_unsupported_format`, `unavailable`, and
  `not_writable_path` (`predicted: true`, `cause: path_too_long`, `path_limits` with `role`, `path`,
  `limit`, `actual`, `maximum`) for every path a write creates. `CodecMismatchError` (an
  `ID3WriteError`) separates another codec from a damaged structure; the tag-only ID3 writer refuses
  MP4 bytes under an `.mp3` name, as the cover writer does. `.mp3`-named MP4 files are read and
  audited as MP4 (`extension_content_mismatch`), refused by writers with the rename to do, and
  listed by `library.content_mismatch.audit`.
- **Where readiness applies.** Previews of the artist-name unification (`refused_by_reason`; refused
  files are never bound and do not count toward the 256 files), the release-id, credits and
  comment-frame repairs, single Apply (`write_refusal`, execute 409 `write_refused`) and Full Auto
  (`write_refused`). The batch writer checks each round's manifests and leaves a path-refused file
  out before the round (`failed_files`, round 0, nothing rolled back); executors refuse it before
  any intent (`PathLimitError`; batch `BulkMetadataMutationError` with `refused_member_indexes`).
- **Rehearsal** (`rehearse_id3_write`). For the credits repair, release-id repair, unification,
  single Apply and Full Auto, each MP3/MP2 tag write is applied, saved, parsed back and checked in
  memory; a file the staged copy would refuse is `not_writable_staging` with `predicted`, `field`
  and `cause`; execute re-plans. `review.apply.preview` adds `writable`/`write_refusal`,
  `review.apply.execute` raises 409 `write_refused` (`detail.write_refusal`) before any intent,
  backup or staged copy, and the desktop Apply refuses at its safety check.
- **Isolation.** A failing file in a batch write is isolated: the bulk transaction restores the
  batch, the file is left out and the rest rewritten, for at most three more rounds that accept a
  file only by the first round's size and SHA-256 (not its modification time, which may change on a
  share); results report `status` `partial`/`failed`, `failed_files` (`not_writable_staging`,
  `filesystem_error`, `source_changed`), `isolated_failures`, `isolation_rounds`, `not_written`
  (`isolation_limit`, `recovery_required`) and `recovery_required`; a failed restore stops
  isolation. The isolated unification journal stays on existing transitions (`STARTED` to `WRITTEN`
  to `COMPLETED`, or `STARTED` to `FAILED`), with one playlist carry scope per round so carry, Plex
  sync, artist merges and Undo cover only written files.
- **Failure detail** (`application/failure_detail`). The deepest OS error in the exception chain
  (never a cleanup's), its `errno`, `errno_name`, `winerror`, bounded `strerror`, the write `step`,
  `path_role` and that path's name and path lengths, recorded in the file journal (`failure` on
  `RECOVERY_INTENT` and outcomes), the bulk journal (`error_detail`, `failed_member_index`), raised
  errors (`detail`), `failed_files[].detail`, `isolated_failures[].detail` and HTTP 409 `failure`.
  File names other than the write's own paths and URL errors are never recorded; a writer's OS error
  is reported as `filesystem_error` with what the file system said. Removing an operation's own
  partial copy never raises (`id3_writer.discard_partial_copy`); a copy that cannot be removed is
  named `staged_copy_left`.
- **Structured errors.** `MetadataMutationError` and `BulkMetadataMutationError` are a structured
  HTTP 409 on every route (`metadata_mutation_failed` / `bulk_metadata_mutation_failed` with
  `message`, `cause`, `recovery_required`, `files_restored`, `failed_member_index`, `operation_id`);
  `BulkMetadataMutationError` also names `failed_member_operation_id`, `completed_members` and
  `compensated` (`True` all restored, `False` recovery required, `None` a refusal);
  `FilenameRenameError` maps to 409; unification refusals answer 400; MCP returns tool errors and
  `automation call` prints to stderr and exits 2.

</details>

<details>
<summary>Recovery, recovery capacity and backups</summary>

- **Roll forward.** Startup recovery and History > Reconcile inventory roll a recovery-required
  Apply forward when its last checkpoint is a promotion, the destination holds the after bytes, the
  backup the before bytes, a moved original is gone and any stage holds the after bytes (*Committed
  write not recorded*); the hidden `.<name>.rollback` copy is removed only while it holds exactly
  the before bytes, other copies are kept and reported. Cover writes, their recovery and projection
  compare files by size and SHA-256, not file id or time; a recovery-required cover Apply whose last
  checkpoint is `PROMOTION_INTENT` and whose files prove the write is rolled forward
  (`RECOVERY_CLEANUP_INTENT`, evidence re-read, `FILESYSTEM_COMMITTED`). An artwork head whose last
  checkpoint is `ROLLBACK_INTENT` is never classified "not promoted"; only `ROLLED_BACK` may follow
  it.
- **Promotion retries.** Apply retries the flush and read-back of a promoted file on access denial
  (0.05, 0.1, 0.2, 0.4, 0.8 s); an `OSError` after an in-place promotion commits when the file holds
  exactly the after bytes and the backup the before bytes (`RECOVERY_INTENT` to
  `FILESYSTEM_COMMITTED`); cover Applies retry and commit the same way; the rollback verifies the
  backup first and removes its own copy when its rename fails.
- **Interrupted, not promoted.**
  - When the source holds the recorded bytes, a moved Apply's target is absent and the backup
    holds the source's bytes or nothing, a staged copy proven to be the operation's own incomplete
    copy is copied into `<recovery folder>/interrupted-stage/<operation>/`, verified, described by
    `receipt.json` and removed through its re-verified handle (never deleted), and the Apply
    closes `RECOVERED_NOT_PROMOTED` with `interrupted_stage`; a larger completely verified copy
    stays for attention; a receipt an interrupted recovery left is recorded the next time.
  - Interrupted cover Applies, an Undo with its own staged or partial safety copy and an Apply
    interrupted while copying its backup (`partial_backup_prefix_of_source`) are resolved the same
    way.
  - An interrupted cover Undo writes its safety copy (`<Apply recovery folder>/undo-<id>/`) and
    `.<name>.<id>.undo.stage`, `PREPARED` after both are verified; when the file still holds the
    Apply's after bytes its own incomplete copy is set aside into `interrupted-stage` with a
    receipt and the Undo closes `RECOVERED_NOT_PROMOTED`, so the cover can be undone again.
  - A failed tag Undo removes its operation-owned `.undo-stage` copy after `RECOVERY_INTENT`
    (retrying a brief sharing violation) and stays `RECOVERED_NOT_PROMOTED`.
- **Interrupted Bulk Undo.** Startup finishes verified restores and continues with other songs
  if one is missing or changed. A busy song can wait while the others finish.
  A listener can keep the files as they are and undo that decision later.
  Until the Library records the restore, a later name needs the same inventory record
  and SHA-256. After that, a listener can edit, rename or delete the song without
  delaying the batch. See [what to check](../user-guide/activity-undo-and-recovery.md#when-a-drive-is-unavailable).
- **Older Undo receipts.** For a tag or cover Undo already marked `RECOVERY_REQUIRED` after
  preparation, startup can now record an outcome from the exact parent, checkpoint, safety
  copy, backup and current files. This check leaves every file in place. A missing drive,
  changed evidence or uncertain result leaves the entry open for attention. Recovery skips
  superseded receipts before loading any paths, including when reading compressed journals.
  An older Bulk Undo marked `RECOVERY_REQUIRED` closes only when each Apply has its own
  committed Undo. An individual Undo can finish a song that the group never restored.
  Activity names the songs restored and those to check. Looking again never starts another restore.
- **Superseded.** An intent-only recovery-required Apply without a staged copy closes as
  `superseded` (`superseded_by_file_operation_id`, `superseded_by_chain`, at most 32 steps) when a
  later committed, not undone metadata write started from its recorded bytes on its path, directly
  or through committed cover writes and truncated-frame repairs; append-only, no media write, the
  backup is left.
- **Where recovery runs.** The desktop opens for browsing before it checks interrupted
  changes. Home shows the current check. Only the recovery worker may write until it finishes.
  The desktop, `automation api` and `automation mcp` run startup recovery
  (interrupted scan jobs, identification runs, artwork, file and bulk transactions) once they hold
  the writer lease, read-only first and idempotently, and report what they released and recovered;
  up to 100 pending artwork projections finish per start; blocked artwork projections look up
  superseding commits by exact path. Mapped-drive and UNC journal paths compare as one file
  (`filesystem/path_identity.path_key`). A verified artwork commit is never reported failed because
  its projection is temporarily unavailable: the UI refreshes the cover, explains that projection
  and Undo are pending, and startup recovery completes the projection. A verified artwork-only
  projection keeps the still-valid fingerprint, candidates, approval and selection, so artwork can
  be embedded first and metadata applied next.
- **Recovery capacity.** Every write measures the recovery folder in its worker before changing
  anything; the low-disk confirmation always measures the disk; the server's reused measurement
  (`usage_cache_seconds` 120) reserves each allowed action and walks again before any refusal. The
  optional limit (Settings > Backups and recovery > Recovery space; off by default; by file count or disk space) is reported by
  previews and rechecked at execution; "Recovery location limit reached" names the need, the limit
  and the proposal.
- **Proposed recovery limit** (`application/recovery_limit.py`, `settings.recovery_limit`). Folder
  usage plus `recovery_limit_proposal_share_percent` (50, at most 90) of the free space beyond the
  `recovery_min_free_percent` reserve, rounded down, never all free space; current usage without
  headroom; no proposal, with the reason, for an unreadable volume. A saved limit above the proposal
  is allowed with a warning (stronger beyond the volume's capacity): the desktop asks, and
  `settings.update` and profile imports return `warnings`; `recovery_limit_sizing` = `manual`
  (`follow_proposal` enforces the proposal at each check).
- **Recovery usage** (machine-local). `recovery_usage_check` = `background_refresh` answers capacity
  checks from the last walk plus backups allowed since, refreshed every
  `recovery_usage_refresh_minutes` (15); near a limit (`recovery_usage_headroom_percent` 10),
  without figures, past the hard maximum age and before a refusal the folder is walked first; age
  counts from the walk's end; `system.activity` reports `recovery_usage`. The walk skips folders
  other writers remove, walks one root at a time, retries network errors and falls back to its last
  figures. Since 0.9.7 the figures are kept in the database across restarts (each count, and every
  allowed write's room before the write starts); after a start they answer only within the headroom
  while the folder is counted again, and a server preview waiting for that count says so.
- **Replacement copies.** `needs_good_copy` also searches managed recovery and the recycle bins
  (QNAP `@Recycle`, Synology `#recycle`, Samba `.recycle` and Windows `$RECYCLE.BIN`, whose renamed
  files are indexed by the name their `$I` record keeps) for a good copy of a damaged source
  (`replacement_copy_search` = `library_recovery_and_recycle`).
- **Backups.**
  - Settings measures backup files, bytes and disk-free percentage, enforces combined limits of
    3,000 files and 5 GiB by default, and warns below a configurable 5 % free-space threshold.
  - Retention is manual-only (`maintenance.backups.preview`, `.prune`): the dry run protects
    recent, nonterminal, recovery-required and Undo-eligible operations (the `undo_copies` scope,
    chosen per run with an explicit `older_than_days`, also takes the Undo copies of older
    committed changes), captures exact identities and sizes, rejects links and reparse points,
    needs a second write confirmation and revalidates the plan before removing exact files the
    operation created and empty operation folders (to the Recycle Bin for a local folder by
    default); large journals count only each operation's latest event.
  - Every plan is a page, oldest first (`limit` up to 10,000 transactions, `remaining` for the
    rest, `frees` for what it removes), and a refused plan is a structured 400
    (`backup_plan_refused` with `reason` and `next_steps`). The desktop's **Free recovery space…**
    previews and confirms one page.
  - A separate Clear All preview (`maintenance.backups.preview_clear`, `.clear`, paged the same
    way) uses the Recycle Bin by default or an explicitly confirmed permanent mode; active,
    recovery-required, indirect and unknown folders stay protected; each accepted clear records
    one immutable Started/terminal `backup_clear` operation; desktop cleanup runs off the UI
    thread with cumulative progress.
  - The backup strategy "Database history only" (`database_history`) keeps no file copy, so Undo
    of repairs and metadata carries is impossible under it.
- **Provider cache.** Retention offers bounded choices plus Unlimited, shows logical cache space and
  free percentage, warns above 90 % disk use and prunes only older designated cache files and
  normalized provider rows after a reduction (`maintenance.cache.preview_prune`, `.prune`); cache
  maintenance cannot reach media, backups, journals or Undo evidence; `settings.update` does not
  prune the cache.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Full Auto, tranches and operation runs](full-auto-and-runs.md) · Next: [Artwork](artwork.md)
