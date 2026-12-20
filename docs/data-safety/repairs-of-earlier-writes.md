# Repairs of earlier writes

**[Data safety](../data-safety.md)** · Previous: [What a write preserves](../data-safety.md#what-a-write-preserves) · Next: [Audio repairs and conversions](audio-repairs-and-conversions.md)

If an earlier change lost something, such as an artist credit, you can check what the
app can restore. The check reads the files without changing them. If the app cannot
prove what was there before, it lists the file and leaves it alone.

You confirm the repair before anything is written. The app records each step, verifies
a backup and checks a working copy before putting it in place. If one file fails, the
app handles it separately. Your backup strategy determines whether Undo is available.

## Credits earlier writes dropped

`library.credits.audit` is read-only; `library.credits.repair.*` is confirmed. The audit compares
evidence of a written file's original (journaled tags, a retained backup holding exactly its
recorded bytes, or a byte-identical copy elsewhere in the library) with the file now, and the repair
writes back exactly what was lost through the metadata transaction. Without evidence a file is
reported `unverifiable`.

The repair also restores, with the same exactness (one rule shared by planner and writer, the staged
copy verified): genres an ID3v2.3 save joined with "/" (plain genre names only; the first becomes
the managed genre), joined values up to 32,768 characters, and an emptied ID3v1 comment, written
only into a trailer the file still has (none is added).

## ID3v1 comments copied into the tag

Earlier writes stored the ID3v1 trailer's comment as an ID3v2 frame `COMM:ID3v1 Comment:eng`. Normal
writes leave such frames as they are. They can be removed, and only those proven to be a tool
write's copy (`library.comment_frames.audit`, read-only; `library.comment_frames.repair.*`,
confirmed):

- Proof is evidence of the file before the tool's writes that has no such frame and whose ID3v1
  comment is exactly the frame's value, along writes whose bytes link (nothing else changed the file
  since). The file must still be exactly what the last write produced.
- Journaled tags recorded by earlier versions were read with the trailer merged in (the record does
  not say how), so they prove only a frame's absence.
- The frame is removed only with exactly its planned value and only while the trailer the written
  file keeps holds the same comment, so the comment is never lost. When an old save emptied the
  trailer's comment, the same write first puts the evidence's comment back
  (`comment_frames_restore_trailer`, on by default; off, the frame is kept).
- The preservation check allows exactly that removal (the key and its exact value) and nothing else.
  A frame the file already had, or one no evidence decides, stays.

## Release identifiers

`library.release_ids.audit` only reads: the metadata transaction journal, Review decisions,
candidates, research payloads, inventory rows and the files' tags. A report is a new file under
`<data>/reports/`.

A repair writes media only through the unchanged metadata transaction and its authority:

- Per file it records one approved `release-ids` Review decision with exactly the values the
  manifest writes. Like `artist-names`, this decision is transaction-only: it consumes no research
  candidate and is not a Review decision of the file. Then its execution snapshot and the single or
  bulk executor follow (journal, verified backup, staged copy, verification of every managed value,
  the identifiers and the audio payload, no-replacement promotion, projection, Undo).
- The title, artist, album artist, album, positions, date and genre are written back as the file
  holds them (read again). Composer, producer and publisher are not managed, so their frames stay
  byte for byte. Only the identifiers differ, and the file keeps its path.
- The preview binds every file's path, size, modification time, values and identifiers; the execute
  re-plans and refuses on any difference.
- Write readiness refuses a file its writer would refuse. A file whose write still fails is
  isolated: the batch is restored and written again without it, at most three more rounds, each
  re-verifying every file by size and SHA-256.
- `unverified` files are never repaired without `include_unverified`.
- The Plex check after a repair only reads Plex (`GET`).

## Junk genres and the genre repair

A junk genre (`junk_genres`) is never written: every path that builds a write's values from a file's
or a copy's genre drops it (Review proposals and approvals, reviewers' values, Apply of an approval
recorded before the guard, the duplicates metadata carry, written twins, the artist-name
unification, the release-id, credits and comment-frame repairs, removed copies' user data, Plex file
ids, deep research's consensus). A carry between copies never replaces a copy's real genre with a
junk or missing one. A write whose only change would be dropping a junk genre or respelling a genre
is not a change on its own (frames-only rows still pass their check).

A credits repair whose restored genre list holds a junk genre is refused (`junk_genre`). No rule may
change a value's letters or digits except an ID3 genre code ("(17)" or a bare "17" -> "Rock"), a
junk part, a merge or a list split: a spelling that would is ignored, and the classifier reports
such a value as `refused` (held in the plan, never bound or written).

`library.genres.repair.plan` and `.preview` only read: the database, the journal, mirror copies
and the backup files the journal names (opened read-only, never written, moved or walked), and the
MusicBrainz mirror when `musicbrainz_mirror_url` is set (its answers are cached like research's).
They keep their plan and bound rows as files under `<data>/genre-repair/` (the six newest of each).

`library.genres.repair.execute` writes media only through the metadata transaction:

- Per file one approved `genre-repair` decision (transaction-only, like `release-ids`) with exactly
  the values the manifest writes; every other managed value is the file's own, read again, and only
  the genre differs. Composer, producer and publisher are not managed. The file keeps its path.
- Before each batch every file is read again: one whose size, modification time or genre differs
  from the preview's binding is left alone (`changed_since_preview`, or `already_repaired` when it
  already carries the proposed genre). Write readiness and the in-memory rehearsal refuse a file its
  writer would refuse; a failing file is isolated.
- The verified backup is kept whatever `backup_strategy` says while `frames_only_backup` is
  `retain`, so `library.genres.repair.undo` (or Activity's Undo) restores a batch.
- The recovery folder's capacity is checked before each batch; a batch it cannot hold stops the run
  (`recovery_capacity`). The execute stops only between batches.
- The preview binds the settings the plan depends on; a change refuses the execute. Since 0.8.36 a
  row may bind several genres (`values`, the pre-review's `genre_choices` among the row's own
  genres and its evidence's): they are written as several values in the form
  `genre_multi_value_format` names, verified as a reader reads them back, and the manifest names
  them; a file whose genres differ from the plan's (`current_genres`) is left alone. Undo restores
  the verified backup, so the exact original genre values come back.
- `library.genres.read` writes the database only: each selected file's genre tag is read (never
  the audio, never a write) and `inventory_records.genres` stored, only while the row still has
  the size and modification time the read saw.

## Genres an older write lost

Older versions kept only the first genre when they wrote a FLAC, Ogg, MP4, WMA or APE file. The
genre-loss audit (`library.genres.loss_audit`, read-only) finds such files:

- The before-image is the genres the write's journal recorded (`tag_before_state`, every stored
  value) or, when it recorded none, the backup file the journal names (read, never written;
  `read_backups` false keeps it to the database).
- The file's history follows its renames and moves, and both sides pass the genre rules, so a junk
  genre, a merged name or another spelling is never counted as lost.
- Nothing is written by the audit. The genre repair plans the files (reason `lost`) under
  `genre_loss_restore`, and its preview, verified backup and Undo apply as for every other row; a
  file whose first genre changed since is proposed only under `all`.

## Stale compilation frames

The stale-frames rewrite (`library.stale_frames.rewrite.*`) changes nothing but the compilation-rule
frames described in [Album writes and compilation frames](../data-safety.md#album-writes-and-compilation-frames):

- Each file is checked still stale and unchanged since the preview (size and modification time),
  approved with its own values and its file name locked, and its Apply preview is refused when it
  would change any value, the path or anything but the album-frame plan (`other_change`).
- The write goes through `review.apply` (staged copy, write rehearsal, verification, journal) with
  its backup kept, and the frames are read back. `review.undo` (or
  `library.stale_frames.rewrite.undo` in bulk) restores the backup.
- A write of only these frames keeps its verified backup whatever `backup_strategy` says
  (`frames_only_backup` = `retain`, the default), so `review.undo` of its metadata operation id
  restores the exact bytes; the backup follows the usual retention and the recovery limit. Without
  it, `database_history` would release the backup and the Undo would be refused.
- After the rewrite and its Plex refresh, the same-folder album splits that remain are consolidated
  once `plex.check` confirmed them (`stale_frames_rewrite_consolidate` = `after_verify`, the
  default), and only for same-folder splits of one artist and title; `confirm` lists them for an
  explicit confirmation of `plex.album_duplicates.consolidate` instead.

## Spelling splits and approved contradictions

- `library.approved_contradictions.audit`, `library.approved_placeholders.audit` and
  `library.spelling_splits.audit` are read-only (a live `plex.check` reads Plex, nothing else);
  `library.approved_contradictions.rewrite.preview` is read-only too (stored fingerprints compared
  in memory).
- The contradictions audit never proposes moving a copy from an artist album or single onto a
  compilation, never lets a hits compilation decide and never proposes a minority spelling. What the
  rules cannot decide is listed for review without a proposal, so its rewrite cannot write it. It
  orders decisions by their monotonic sequence, so two approvals within one second cannot swap.
- No audit proposes a look-alike character (for example U+2236 RATIO for a colon); look-alikes are
  normalized to the real character. A spelling without an authority is never proposed.
- `library.spelling_splits.rewrite.execute` and `library.approved_contradictions.rewrite.execute`
  need the preview's `confirmation_id`, re-read the preview (any change refuses) and write each file
  through `review.approve_values` and `review.apply` with the file name and folder kept: verified
  backup, staged copy, verification, journal and Undo per file.
- Credits (`credit_differs`) are never rewritten. A write whose spelling convergence would write
  another value is skipped before anything is written.
- `approved_copy_contradictions` = `report_only` refuses the contradictions rewrite.
- Copies inside complete album rips are never proposed by default (the album-rips rule,
  `approved_copy_album_rips` = `leave_intact`), and a pair of copies counts as one recording only by
  a direct aligned fingerprint match, so a different recording (a live take, a re-recording) is
  never rewritten onto another's album.

## Approvals that wrote other values than their candidate

- An automatic approval that keeps the file's album where its candidate names another is recorded
  as a `kept-release` decision, and Apply leaves the candidate a proposal instead of marking it
  applied; what the write writes is unchanged. Decisions stay immutable: such approvals recorded by
  older versions are found by the audit, never rewritten.
- `review.approval_divergence.audit` and `.reopen.preview` are read-only. `.reopen.execute` writes
  the database only: a new research run with a copy of the candidate, the record's Review state
  `required` and the record's former state journaled on the copy. No file is written; the proposal
  waits for an approval like any other (Full Auto may take it under its usual rules), and manual
  approvals are never reopened. `.reopen.undo` restores a record only while it still waits with
  that proposal, and research history is never deleted (the database's history guards).
- `kept_release_follow_up` = `review` reopens the genuine ones after Full Auto's identity-only
  writes the same way; `audit_only` reopens nothing.

## Joint credits and acts that share a name

- `library.joint_credit_ids.execute` rewrites only the files' "MusicBrainz Album Artist Id" (and
  "MusicBrainz Artist Id" when the track artist is the same joint credit) after its preview and
  confirmation, through the metadata transaction like a release-identity repair: one `release-ids`
  decision per file, journal, verified backup, staged copy, verification of every managed value, and
  Undo with `library.joint_credit_ids.undo`. It is offered, never automatic.
- The agent-match file-id rewrite (`plex.artists.agent_mismatch.file_ids.execute`) rewrites the
  files' MusicBrainz artist ids only after its own preview and confirmation, through the metadata
  transaction (one `release-ids` decision per file, journal, verified backup, staged copy,
  verification of every value and identifier, Undo by `undo.operation_id` or
  `plex.artists.agent_mismatch.file_ids.undo`); every other tag and the file's path stay as they
  are.
- A minority act's correct id is never rewritten. Under `plex_agent_match_same_name_acts` =
  `keep_apart` (the default) the rewrite skips a file whose own MusicBrainz id names another act of
  the same name (`distinct_act_same_name`) or that the evidence cannot decide (`identity_unknown`,
  also whenever MusicBrainz did not answer). Only a reviewer's explicit `include_paths` includes
  such a file, and the confirmation binds that list.
- The `fill_missing_ids` mode (the same-name split a reviewer chooses from `split_offer`) goes
  through the same rewrite, with the mode, the files, their identifiers and `include_paths` bound
  into the confirmation. It writes the majority act's MusicBrainz artist id only into empty
  "MusicBrainz Album Artist Id" / "MusicBrainz Artist Id" fields whose name is that act's, and only
  for files the per-file check finds the majority act fits better (a reviewer's `include_paths`
  aside); a file carrying an id keeps it.

## Artist-name unification

`library.artist_names.audit`, `.unify.preview`, `overrides.list` and `authority.list` only read:
inventory rows, provider results and the alias graph from the database, Plex `GET` requests (the
artist catalog) and, in a preview, the tags of the planned files. A report is a new file under
`<data>/reports/`. Overrides change only the `artist_name_authority` table and append `override`
events.

A unification writes media only through the existing metadata transaction services and their
unchanged authority:

- For each file it records one approved Review decision of provider `artist-names` with exactly the
  values the manifest writes, binds the immutable execution snapshot and runs
  `MetadataMutationExecutor` (one file) or `BulkMetadataMutationExecutor` (2-256 files, all or
  compensated): durable intent, verified backup (or the configured backup strategy), staged copy,
  verification of every managed value and of the audio payload, no-replacement promotion,
  projection, Undo.
- The `file_apply` triggers (`trg_file_event_execution_snapshot_insert`,
  `trg_file_apply_single_live_decision`, the decision guard) enforce it exactly as for a Review
  Apply: a decision authorizes one Apply.
- Only the artist and album-artist values differ from the file's own. Every other managed value is
  the file's, read again at preview and execute, and a value that cannot be written back exactly
  refuses the file.
- The preview binds each file's path, size, modification time, current and written values and
  target; the execute recomputes and refuses the batch on any difference, and the executor refuses a
  source whose bytes changed after its identity was captured.
- The decision selects, rejects and consumes no research candidate and leaves the file's Review
  state unchanged; `get_latest_decision`, the manual-decision protection of Full Auto and the artist
  review clearance skip `artist-names` decisions.
- Every committed move is reported through `AutomationService._artist_unify_move_scope`, which opens
  the [playlist carry](plex.md#playlist-carry) for the renamed files (Plex playlists read before the write,
  the append-only carry journal written; media untouched by it). Undo's own carry scope
  (`review.undo` / `review.bulk_undo`) gives the entries back to the restored files.
- Unify Undo restores the files from their verified backups through the bulk (or single) metadata
  Undo and forgets the spellings the unification recorded.

The Plex steps that follow are described in [Artist items in Plex](plex.md#artist-items-in-plex).
`artist_name_events` is append-only: update and delete triggers refuse, and an insert trigger
enforces the transitions of each kind, which `db/artist_name_repository.TRANSITIONS` mirrors.

**[Data safety](../data-safety.md)** · Previous: [What a write preserves](../data-safety.md#what-a-write-preserves) · Next: [Audio repairs and conversions](audio-repairs-and-conversions.md)
