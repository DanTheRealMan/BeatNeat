# Duplicates

**[Data safety](../data-safety.md)** · Previous: [Artwork](artwork.md) · Next: [Plex](plex.md)

## Finding copies of one recording

Find out which files may be copies of the same recording before deciding what to keep.
The check leaves your music and saved decisions alone. If you request a report, it creates
a new file under `<data>/reports/`.

The check (`library.duplicates.audit`) starts with the library list, audio fingerprints,
possible matches, change history and Review decisions. It opens music files for two reasons.

- **Compare the audio.** It reads whole files only when the format family, bit rate and
  duration make identical audio possible. For an MP3, another file must have exactly the
  same number of audio bytes. The limit per check is `duplicate_copies_max_hashed_gb`.
- **Check the copy you plan to keep.** If that copy has never been checked, the app looks
  for structural damage within a fixed limit. It keeps this result in memory only.

A later audit in the same process reuses such an in-memory verdict only for a
file provably unchanged since it was read: the same inventory record (path, id, size, modification
time, fingerprint duration) and the same size, modification time, file id and volume from one
`lstat`, as the check saw before and after its read; a verdict of a share that did not answer is
never kept. Every copy says how fresh its verdict is (`integrity_checked`: `checked_now`,
`reused_unchanged`, `stored_audit` or `not_checked`, with when an earlier audit read the file or
the Library's audit stored the verdict). A page of
the audit compares only the whole-album context clusters its album clusters are decided with (the
others cannot change a page's group). The removal never relies on the audit's reads: preview and
execute re-plan the named files, check each kept copy's integrity again when they plan (never
reusing a remembered verdict) and revalidate every file's size and modification time.

Nothing is grouped without proof: an identical file, an identical audio payload, the same stored
fingerprint, or the same reviewed MusicBrainz recording with title, artist and duration agreeing.
Other versions, longer or shorter cuts and two positions of one album are never grouped. Numbered
titles of one album or show (`duplicate_copies_numbered_titles` =
`distinct_performances`, the default) are kept apart unless their audio is identical.

The audit's album scope (`kept_by_album_scope`) only changes what `library.duplicates.audit`
reports; the removal plans its own groups.

## Removing copies

A removal never deletes. `library.duplicates.remove.execute` re-plans the named files and refuses
unless the confirmation matches exactly (every group's kept and removed copies by path, size,
modification time and the digests the proof read, the carry values, the settings), then:

1. writes carried tags only through the unchanged metadata transaction (one approved
   transaction-only `duplicate-copies` decision per kept copy, intent, verified backup, staged copy,
   verification, no-replacement promotion, projection, isolation of a failing file, Undo per the
   backup strategy); a group whose carry was not written keeps every copy;
2. removes the other copies only through `library.delete` (its own preview and confirmation, size
   and modification-time revalidation per file, verified managed recovery in
   `<backup_directory>/library-delete-recovery/` by default and the Windows Recycle Bin for
   local files when explicitly selected, the recovery
   capacity limits), each journaled in `duplicate_recovery_events` (`library_delete`) with the run,
   group, kept copy and carry operation in its details;
3. carries each removed copy's static Plex playlist entries to its kept copy; a group whose removed
   copy is in a playlist the carry cannot follow (carry off, playlists unreadable, kept copy outside
   the Plex mapping) is refused before anything changes;
4. synchronizes the kept copies with Plex (best effort; a Plex failure leaves the removals).

A damaged kept copy, a file changed since the scan, a proof weaker than
`duplicate_copies_required_proof` and, by default, copies on different albums refuse their group.
`library.duplicates.restore` restores a run's managed-recovery copies with the verified restore of
`duplicates.restore` (never over an occupied path) and undoes its carries from their verified
backups. The journal shapes and transaction kinds are the existing ones.

A recovery copy that is gone keeps no other one back. A restore changes a playlist file only when it
is exactly as BeatNeat's own changes left it. Otherwise the playlist stays untouched, the songs come
back, and the result names the playlist and the reason.

A playlist that can't be opened at that moment is not left alone: its lines would be lost for good.
The whole restore refuses, changes nothing and names the playlist. It works once the playlist can be
opened.

## Which copy is kept

Each of these rules changes only which proven copy is kept, and every removal still goes through the
removal path above.

- **Folder fit** (`duplicate_copies_prefer_fitting_folders`, on by default): within one location,
  the copy in a folder that fits its tags is kept. It reads the inventory rows of the copies'
  folders (the audit's loaded rows, or one read-only query per folder for a removal preview) and
  nothing else, and it is bound into the confirmation (`prefer_fitting_folders`). Every refusal, the
  carry, the removal through `library.delete` and the restore are unchanged.
- **Retain full albums** (`duplicate_copies_keep_whole_albums`, on by default) removes less, never
  more. A copy in a whole album is never removed for a loose copy, and a losing whole album is
  removed only when every one of its files has a proven copy in a kept album, as a whole: a preview
  that names only part of it, or in which one of its groups is refused, removes none of it
  (`album_split_selection`, `album_removal_blocked`). The kept copies, each removed copy's successor
  and every album decision are bound into the confirmation; any change refuses the execute. Each
  journal event names the copy the file was removed for and the album decision, so a removal stays
  explainable and restorable.
- `library.duplicates.albums.audit` only reads the journal and the inventory (it writes nothing but
  an optional report under the app's data folder). It reports an album a run removed whole for a
  kept whole album as `removed_whole`, apart from real breaks, and suggests a restore only for a
  still-broken album; the removed copies stay restorable either way. It judges each track by its
  latest removal: an earlier removal of a file removed again is flagged `superseded` and is never
  offered for restore (the latest removal is).
- **Compilation albums are not carried** (`duplicate_copies_carry_skip_compilations`, on by
  default): the metadata carry writes less, never more. A removed copy's reviewed compilation album
  (Various Artists, a known compilation release type, a recognized DJ, promo or compilation series)
  is not written to the kept copy; the kept copy's bytes stay as they are and the removal goes ahead
  without the carry. The hold is bound into the confirmation and journaled per removed copy
  (`duplicate_carry_held`). Determining the release type reads only stored data (the write's
  journaled MusicBrainz values, the stored recording result of the approved release); nothing is
  fetched.
- **Files made from a lossy file** (0.9.9): a FLAC file made from an MP3 file counts as the MP3, so
  it never takes a real lossless copy's place. Only BeatNeat's own conversion journal says so; a
  measured cutoff is a hint.
- **What waits for you** (0.9.9): a lossless copy never goes for a lossy one without your choice. A
  group whose kept copy may come from a lossy file, or wins only by a bit depth or sample rate that
  nothing measured proves, removes nothing until you choose the copy to keep or analyse the audio.
  The same holds for two lossy copies when BeatNeat made one of them and only a measured cutoff
  speaks for the one with the lower known bit rate.
  Fingerprint look-alikes suggests nothing in such a group, and the automatic plan of the API leaves
  out the same copies. The check reads the conversion
  journal and the inventory. It opens a file only for its header: a FLAC file that may be one of
  these, or an `.m4a`, `.wma` or `.wv` file whose codec was never measured. It writes nothing. A file
  whose header can't be read counts as unproven.
- **The detailed quality model** changes only which proven copy of a format class is kept. The
  confirmation binds every copy's identity, the album decisions and the settings, including the
  quality and analysis settings. A preview never stores a profile; the execute ranks with the same
  profiles (a process memo), and a changed decision changes the confirmation, so the execute refuses
  it. The removal journal's details add the model, the kept copy's quality summary and why the copy
  lost.
- **Known damage** (0.9.10). A copy known to be whole never goes for one known to be damaged without
  your own choice. With the *Detailed* model, an analysed, whole copy never goes for one that nobody
  analysed either. Every interface holds such a group (`kept_copy_flawed`,
  `kept_copy_unmeasured`). What was measured of one copy counts, whether or not the others were
  measured.
- **The copy you choose** (`keep` of `library.duplicates.remove.preview` and `.execute`;
  Duplicates' **Keep a different copy**) replaces the ranked kept copy of its own
  format class in one group. With one copy per format class the other class's kept copy stays kept
  (a choice in a class that kept nothing is kept in addition); with `single_best` the chosen copy is
  the one copy kept. The copies of its class are removed in its favour through the same removal
  path: the
  chosen copy's integrity is checked (a damaged copy refuses `kept_copy_damaged`), the reviewed tags
  carry, the user-data carry and the playlist successors are planned for it, and the choice, the
  kept and removed copies and their carries are bound into the confirmation (a ranked plan's
  confirmation never authorizes a chosen copy, nor the other way round). A group the whole-album
  rule decided keeps its albums together and refuses a chosen copy (`keep_choice_whole_album`).
  Each removal journal event records who chose the kept copy (`duplicate_kept_by`: `ranking` or
  `you`); the restore is unchanged.

## Removed copies' user data

A removed duplicate's user data is never lost by the removal (`duplicate_copies_carry_user_data`,
default `carry_or_refuse`):

- Before a copy is removed, what it holds (its Plex rating, plays, last-played and skip times,
  collections, labels, moods and genres, and its file rating and play-count frames) is recorded in
  its removal journal (`duplicate_user_data`) and carried to a retained copy. Under
  `carry_or_refuse` a group whose user data cannot be carried keeps its copies. The removed copy
  itself still goes to the Recycle Bin or verified managed recovery, never a permanent deletion.
- The carry is journaled before it changes anything (`STARTED` with what each removed copy and the
  retained copy held, in `duplicate_user_data_events`), read back (`CARRIED`, `PARTIAL`, `FAILED`),
  and undone with the removal's restore (`library.duplicates.restore`, `library.recovery.restore`):
  the rating back, the play count set back (`/:/unscrobble`, then one scrobble per play the copy had
  of its own; plays made since are kept), and the added tags removed with the field's lock as it
  was. A carry that fails during a removal is undone at once.
- The Undo of a restore (`library.recovery.restore.undo`) carries the same data again, journaled
  the same way, before the song goes back to recovery. If a later step fails while the song is
  still at its path, what was given is taken back. Once the song has left, the kept copy keeps it.
- Plex has no setter for a play count or a last-played time, so a carried or undone play count is
  reached by scrobbles, and the last-played time becomes that moment's (the journal keeps the
  original times).
- Several carries are undone in the reverse order of the journal, never by their time: two can
  begin at the same moment. Undone in the wrong order, the older rating would stay in Plex. The
  Undo of renames, Plex playlist repairs and JRiver playlist repairs does the same.
- Rating frames are written only through the metadata transaction (verified backup, staged copy,
  verification, journal) with a managed field (`user_frames`): the preservation check manages
  exactly the planned frame identities and keeps every other frame byte for byte; the APEv2 writer
  refuses such a plan. A frames-only write keeps its verified backup under `frames_only_backup` =
  `retain`, so its Undo restores the file's bytes.
- The removed copies' rating frames are read from managed recovery (read-only), and Plex database
  backups are only read (see [Plex database backups, logs and
  health](plex.md#plex-database-backups-logs-and-health)).
- The user-data restore writes the file as the inventory spells it, never a removal journal's older
  spelling (a case-only rename would otherwise rename the file back).
- The restore's execute still checks every target when it reuses the preview's plan
  (`duplicate_user_data_restore_plan` = `reuse_preview`, the default): the confirmation id, the
  backups' identities, the settings and the removal and carry journals' high-water marks must be
  those of the preview; every target's current Plex rating, plays and tags must still be what the
  plan saw (`target_changed_since_preview` otherwise, and nothing is carried to it); and a frames
  write still checks its file's size and modification time.
- Receipts and the journal filter are read-only additions: `user_data_carry` is built from the
  carries' journaled outcomes, and `duplicates_run_id` reads the removal journal's run ids.

## Playlists of removed copies

- A removed duplicate's playlist entries go to a copy the removal kept (never a removed or a foreign
  file). The choice is bound into the removal's confirmation and journaled with every kept copy; the
  carry's own guards are unchanged (no second copy, the position kept, smart playlists untouched).
- The past-removal playlist repair edits only static Plex playlist entries that point to a copy a
  journaled, unrestored duplicates removal took away and whose file is gone. It is previewed and
  confirmation-gated (each change bound), refuses any change since the preview, never adds a second
  copy of an item, serializes with the playlist carry and re-reads each playlist after an edit. Each
  edit is journaled before Plex is asked (`plex_playlist_repair_events`) and undone by
  `plex.playlists.duplicate_removals.repair.undo`.

## Audio-quality analysis

The analysis only reads:

- `library.audio_quality.analyze` and `.missing` read each file's header (a few kilobytes) and, with
  decoding on, let ffmpeg decode it to 16-bit PCM on a pipe into memory (at most 256 MiB a file; a
  longer file is decoded in windows). ffmpeg writes no file except, for a FLAC's MD5 check, a
  one-line digest in a temporary file that is removed.
- Nothing is written next to a media file, no tag or timestamp changes, and a removed copy in
  managed recovery is analysed where it sits, read-only.
- The file's size, modification time and file id are read before and after the read; a file that
  changed while it was read is not stored, so a write promoted over the file in the meantime is
  never cached as the new file's profile.
- The run writes only `audio_quality_profiles`, keyed by path, size, modification time and analysis
  version, so a changed file is analysed again.
- Each chunk is admitted to the research lane by its exact paths, beside writes of other files.

## Re-auditing past removals

- `library.duplicates.reaudit.preview` only reads (the journal, the inventory, the profiles and the
  recovery copies' identities).
- `library.duplicates.reaudit.execute` needs the preview's confirmation (a changed plan refuses). It
  then restores each winning copy with the verified `duplicates.restore` (SHA-256 against its
  receipt, never over an occupied path, its original modification time kept), copies its profile to
  its original path, fingerprints it again (when fpcalc is available), and only then hands the
  restored and the kept copies to `library.duplicates.remove.preview` and `.execute`, which decide
  again with every removal rule. A group that removal refuses keeps both copies, so a re-audit
  leaves a song with two copies rather than none.
- Its removals are journaled under the re-audit's `run_id` and are restorable with
  `library.duplicates.restore`. Recycle Bin removals, changed or missing recovery copies and kept
  copies that changed are listed and never touched.
- The re-audit's skips only leave groups as they are: a `tie_break_only` group
  (`duplicate_reaudit_skip_tie_break_swaps`) or a `truncated_frame_only` group
  (`duplicate_reaudit_skip_truncated_frame_only`) is never restored or removed, and a changed skip
  setting is bound into the confirmation. The execute's `needs_research` list is read-only advice;
  nothing is researched or written by it.

## Duplicates while Plex is unavailable

- A paused duplicates run removes nothing, and a removal still carries every playlist entry.
- A group refused `playlists_unreadable` or `user_data_unreadable` while Plex does not answer
  removes nothing, is never remembered as a standing refusal, and pauses the batch preview.
- Expiring a transient standing refusal only lets its group be planned again, with every check of a
  removal preview (the playlists read, the user-data read, the album rules).

**[Data safety](../data-safety.md)** · Previous: [Artwork](artwork.md) · Next: [Plex](plex.md)
