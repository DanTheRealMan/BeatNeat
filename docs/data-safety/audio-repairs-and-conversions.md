# Audio repairs and conversions

**[Data safety](../data-safety.md)** · Previous: [Repairs of earlier writes](repairs-of-earlier-writes.md) · Next: [Artwork](artwork.md)

## Truncated final MP3 frame

If an MP3 cuts off at the end, the app can trim the incomplete part so you can save your
changes. MP3s store sound in short blocks called frames. The repair removes only an
unfinished last frame. This is the only operation that changes the audio bytes in an
MPEG frame.

Choose **Repair Frames** in the Library and confirm the repair. Full Auto can also do this.
For automation, preview with `audio.repair_truncated_frames.preview` and confirm before
`audio.repair_truncated_frames.execute`.

In **Settings > Backups and recovery > Writes**, **Truncated final MP3 frame**
(`truncated_frame_handling`) defaults to *Repair, then write*. Since 0.8.61, manual Apply
can also trim an approved file first. **When an approved file is damaged** defaults to
*Repair it first, then apply*. Choose *Skip* to leave that file out. Since 0.8.63 the repair
checks that the bytes it opens match the ones you confirmed.

- It removes only a partial final MPEG Layer III frame whose header declares more bytes than the
  file holds: at most one frame, about 26 ms that cannot be decoded. Every complete frame, the tags
  and any ID3v1/APEv2 trailer stay byte for byte.
- It reads the file, locates a final MPEG frame that at least two confirmed frames precede and whose
  header claims bytes past the end, and refuses anything larger than 8,192 bytes.
- It is its own verified transaction: it writes and verifies a backup, writes and verifies a staged
  copy without the partial frame (any APEv2 or ID3v1 trailer is kept), checks that the source size
  and modified time are unchanged (the source must still be the exact bytes that were read), and
  swaps the copy in. The file is re-audited and a receipt is recorded.
- The swap (0.8.63) never replaces whatever is at the name. The file there moves aside into a
  private hidden folder beside it (`.{operation}.frame-retired`), with bounded retries, and its
  SHA-256 must be the bytes that were read. Only then does the trimmed copy take the free name,
  never over a file, and it is verified. A file that arrived after the last check goes back to its
  name and the repair is refused. Undo's restore swaps the same way: the current file must still
  be the repair result.
- The receipt comes first (0.8.64). It is recorded as *pending* before the backup, the staged copy
  or the swap, with both SHA-256 values, the trimmed bytes and the backup's place, and finished
  after the swap. A stop in the middle (a crash, a power cut) leaves it pending. The next start
  (Recover interrupted work) or Undo settles it from that record alone:
  - the trimmed file is at the name: the repair is finished, and Undo works as usual;
  - the original is at the name: nothing changed, and the receipt is closed;
  - the name is free and the private folder holds the original: it goes back, never over a file;
    nothing changed;
  - the name is free and the private folder is empty: the file was moved or removed since, so the
    start puts nothing there. Undo puts the original back from its verified backup;
  - another file holds the name, the file there is neither version, or the folder can't be
    reached: nothing moves. The receipt stays pending, and Activity offers its Undo. The original
    stays where it is, in the private folder or the backup, and Undo puts it back once the name
    is free.
- An Undo's own swap is recorded the same way. After a stop in the middle, the original at the name
  means the Undo is finished. Otherwise the repaired file goes back to its name, the repair is in
  effect, and the Undo can be asked again.
- One repair or Undo of a file runs at a time. Another one asked meanwhile changes nothing. An
  earlier one that isn't finished is settled first, or the new one is refused.
- The Library row follows the file only with proof: the bytes at the name are the receipt's, read
  from the very file that has the name, and the row still knows the file the receipt recorded. A
  replaced file never gets the old file's evidence; the next scan reads it.
- Every later step checks again that the name still holds that very file, not only one of the
  same size and time. Otherwise the step waits, and both copies of the original stay.
- The original the swap moved aside stays in the hidden folder until the repair is recorded as
  finished. It is the repair's own proof that its swap took the name. It goes only when it can be
  deleted: one that is open in another program stays, and is tried again. After an Undo it goes
  once the original at the name is verified.
- **No copy of the original goes until an audit judged the file at the name.** Only an audit that
  read everything it needed counts: a read that failed anywhere keeps both copies. The audit is
  told which file was proven.
- A file the Library has no row for (not scanned yet, or outside the Library folders) is audited
  the same way, in memory, and nothing is saved for it. So is a file whose row still knows an
  earlier time (a touched file, or one in a folder no scan visits any more); the next scan
  updates its row.
- A file written again or replaced after the repair keeps both copies, and its cleanup waits.
- The last full copy of the original goes only while the copy it relies on is proven and held:
  on Windows, no other program can change it until that copy is gone.
- On other systems a file can't be held, so no full copy goes: the backup stays in the recovery
  folder (its retention limit tidies it later), and the original stays in the hidden folder
  beside the file. That costs disk space, on purpose.
- A cleanup that waits is shown: a notice in Needs you says the repaired file could not be
  checked (it could not be read, or it changed after the repair) and that both copies are kept.
  **Try again now** tries at once; **Keep both copies** stops the retries and deletes nothing.
  It also clears a failed check of the repaired file, so the next audit reads it again: only
  while the name holds the file the repair proved, and the Library knows that very file. A clean
  check, or one of a file written since, stays. The file is read before the database is written.
  While another program holds the file without sharing it, Keep tries a few times, about a
  second and a half in all, then refuses in plain words and changes nothing: the cleanup still
  waits, and the notice stays.
- The notice is read again after the start, a repair, its Undo, a Full Auto run, and an Apply
  that repaired a final frame (or put that repair back), so it goes once nothing waits.
- On a NAS share, a Windows hold binds the other SMB clients, but it may not stop a program
  running on the NAS itself.
- A stop before any of these steps is made up for at the next start, and so is a step that failed
  for a moment (a busy file, a share that did not answer).
- Undo: the receipt keeps the backup path only with the *Full file backup* strategy, and
  `audio.repair.undo` then restores the original after checking that the current bytes equal the
  repair result and the backup equals the original. With *Database history only* the backup is
  released and the repair cannot be undone. The backup is kept with full-file backups and released
  with database-history backups. The file is re-audited after the repair and after an Undo.

In Full Auto the repair is part of the write, not of the preflight:

- Its source-health gate only checks, read-only, that the frame can be trimmed, so a track Full Auto
  holds, settles, leaves unresolved or unchanged keeps its exact bytes, size and modified time.
- It runs only after Full Auto has decided to write that exact file (single rewrite, cover embed,
  metadata Apply or filename-only rename), after the write's own preview and recovery-capacity
  check, and immediately before the write.
- The write is then bound to the verified repaired bytes: a confirmed cover plan moves from the
  repair's *before* hash to its *after* hash only when both match, and a metadata or rename preview
  is rebuilt.
- If the trim fails, the file is unchanged and the track stops as Source Recovery Required without a
  write. If the write fails after a successful trim, the trim stays committed with its receipt,
  exactly like a **Repair Frames** repair: undo it with `audio.repair.undo` under *Full file
  backup*; under *Database history only* it is permanent.
- After a committed write, the Full Auto item Undo restores the repaired file, and
  `audio.repair.undo` then restores the original bytes.
- A saved finding from an older version of the integrity audit is never enough to trim. Full
  Auto, its source-health gate and Write a cover check the file again first (read-only, in
  memory) and decide on today's result. A file they cannot check again is left as it is and
  says so: "Checked by an older version: check again".

## WAV and SHN to FLAC

BeatNeat never tags or inventories WAV and SHN files. A conversion (Library > Convert to FLAC,
`library.convert_lossless.execute`, or Full Auto with **Settings > Audio and formats > Formats and conversion > Lossless conversion**
on, `lossless_conversion_enabled`) is its own journaled transaction (`lossless_conversion_events`,
append-only, with a transition trigger):

1. The preview binds every source's size and modified time, its target name and the settings;
   execution refuses any difference. A taken `.flac` name is reported and never overwritten, and no
   numbered name is invented.
2. A durable intent is recorded before anything is written. ffmpeg (an argument list, never a shell;
   `-n`, so it cannot overwrite) decodes the source once and encodes a hidden, operation-unique
   staging FLAC beside the target while the decoded samples are hashed.
3. The staging FLAC is promoted only when it decodes to exactly the same samples (MD5 and length),
   its STREAMINFO MD5, sample rate, channels, bit depth and sample count match, the expected tags
   are present and the source is unchanged. A source that does not decode is reported as damaged;
   any failed check discards the staging copy. In both cases the original is untouched.
4. Promotion renames without replacing (Windows `MoveFileEx` without replace; elsewhere a hard link)
   and re-verifies the SHA-256 at the final name.
5. With **Converted originals** on (`lossless_conversion_replace_originals`, the default), the
   original moves to `<backup folder>/lossless-conversion-recovery/<id>/` through the same verified
   managed recovery as Library Delete (byte-verified copy first, then removal), whether the file is
   local or on a share. It is never deleted permanently; a refused move keeps it.
6. Undo needs the FLAC to still have its converted SHA-256 and the original's path to be free; it
   restores the original (verified) and moves the FLAC to recovery.
7. Startup recovery finishes an interrupted conversion from the journal and the files without
   guessing: a staging copy is removed, a promotion or a recovery move that happened is recorded, an
   interrupted Undo becomes retryable; anything else stays for attention.

Sidecar files (.txt, .md5, .ffp, .cue ...) are reported and never touched. ffmpeg runs locally; no
audio leaves the machine.

## MPEG Layer II under an .mp3 name

The MP2-in-MP3 rule (`mp2_in_mp3_container`, default `convert_to_mp3`) handles MPEG
Layer II audio under an `.mp3` name through `library.mp2_in_mp3.execute`. The conversion never
overwrites or deletes a file:

- The Layer III copy is encoded under a hidden staging name and verified (Layer III frames, a clean
  decode, the length within 50 ms, the same ID3v2 frames) before anything changes.
- The source is checked unchanged (size and SHA-256 bound by the preview's confirmation). The
  original moves to `<backup folder>/mp2-conversion-recovery/<id>/` as a byte-verified copy before
  the source is removed; the copy takes the name and is verified by SHA-256; a failure after the
  move restores the original (journaled `FAILED`).
- 0.8.63: this conversion shares the lossless repairs' transaction (see below). `STAGED`
  journals the exact recovery path and the confirmed SHA-256 before the original leaves its name,
  and the move must find exactly those bytes. The MP3 takes the free name never over a file, on
  every platform; a POSIX folder without hard links is refused before the original moves.
- Each step is journaled (`STARTED`, `STAGED`, `ORIGINAL_RECOVERED`, `CONVERTED`) in
  `mp2_container_events`, so an interrupted conversion is listed (`interrupted`) and its original is
  still in recovery. Undo finishes a conversion interrupted at `STAGED` from the named copy.
- Undo first checks the original's recovery copy and copies it beside the file, verified, so a
  missing or changed copy changes nothing. Only then does the MP3 move to recovery, and the
  original takes the free name; if it cannot, the MP3 is put back. It refuses when the MP3
  changed since (a later tag write must be undone first). An Undo that fails for an interrupted
  `ORIGINAL_RECOVERED` conversion is reported and the entry stays as it is, retryable.
- The rename fallback (`rename_to_mp2`) is the existing filename-only transaction: verified backup,
  journal, Undo and playlist carry.
- The recovery capacity check runs before the first file.

## MPEG audio in a RIFF container

The RIFF-wrapped MP3 remux (`library.riff_wrapped_mp3.execute`) writes media for a file whose MPEG
audio sits in a RIFF/WAVE container under an `.mp3` name:

- Its preview's confirmation id binds each file's size, time, SHA-256 and layout.
- A staged plain MP3 is written beside the file. Its MPEG frames are the source's byte for byte (no
  re-encode) and its tags are the source's, and it is verified (no RIFF left, the same frames, frame
  count and duration, a clean ffmpeg decode, the same tags) before anything else changes.
- The original goes to managed recovery (byte-verified copy, then the source removed; never
  deleted). The copy takes the name only when it is free and is verified by SHA-256; any later
  failure restores the original.
- 0.8.63: the remux shares the lossless repairs' transaction (see below). `STAGED` journals
  the exact recovery path and the confirmed SHA-256 before the original moves, and the move must
  find exactly those bytes; a POSIX folder without hard links is refused before the original
  moves.
- Each step is journaled in `riff_mp3_repair_events`. Undo first checks the original's recovery
  copy and copies it beside the file, verified, so a missing or changed copy changes nothing; then
  the remuxed MP3 (unchanged since, by SHA-256) moves to recovery and the original takes the free
  name, verified. A failed promotion is rolled back the same way, and Undo finishes a remux
  interrupted at `STAGED`.

## Lossless audio repairs

The duration header repair (`audio.repair_duration_header.execute`), the FLAC repair
(`audio.rebuild_flac.execute`) and the audio taken from a backup copy
(`audio.replace_from_backup.execute`) write media:

- Each preview's confirmation id binds each file's size, time, SHA-256 and planned change (and the
  settings it depends on: `duration_header_handling`, `flac_compression_level`, the mirror folders);
  any change refuses the execute.
- The repaired file is staged beside the original under a hidden name and verified before anything
  else changes:
  - **duration header**: the audio bytes after the new header are the source's byte for byte; both
    files are decoded and the PCM must be identical (SHA-256) with no more decode errors; the tag
    preservation invariant holds with only TLEN managed; a reader takes the frames' length, a bit
    rate and the stream's sample rate. A header that describes a longer or shorter stream than the
    file holds, or whose gapless tag would change the decoded length, is never rewritten.
  - **FLAC metadata-block repair**: only the *last* flags move (at most two bytes change), the
    frames are byte for byte, the file decodes to the same PCM with no error and passes the
    structure audit, and the tags are preserved.
  - **FLAC re-encode**: the new STREAMINFO gives the decoded total and MD5, the file decodes to the
    same PCM with no error and passes the structure audit, every Vorbis comment (order and vendor),
    picture, application and cue sheet block is carried (only the seek table is new). Samples the
    decoder already dropped are reported in the preview, never invented.
  - **audio from a backup copy**: the copy must be the same recording (decoded lengths within 1 s or
    matching fingerprints) and decode with fewer errors; the new file keeps every tag of the
    Library file (empty write scope) and decodes to the copy's PCM. The copy is only read.
- The original goes to managed recovery (`<backup folder>/audio-repair-recovery/<id>/<name>`:
  byte-verified copy, then the source removed; never deleted), whatever `backup_strategy` says. The
  repaired file takes the name only when it is free and is verified by SHA-256; any later failure
  restores the original.
- 0.8.63: the `STAGED` step journals that exact recovery path and the confirmed SHA-256 before
  the original leaves its name. The recovery copy, and the file removed from the name, must both
  match it: a file replaced after the last check (even with the same size and time) is left where
  it is. The repaired file takes the free name never over a file on every platform (a plain POSIX
  rename would replace a file that arrived there). On POSIX that takes a hard link, so a folder
  whose file system has none is refused before the original moves; the frame trim checks the
  same before its swap.
- Each step is journaled in `audio_repair_events`. Undo first checks the original's recovery copy
  (SHA-256) and copies it beside the file, verified, so a missing or changed copy changes nothing.
  Only then does the repaired file (unchanged since, by SHA-256) move to recovery; the original
  takes the free name and is verified, and if it cannot, the repaired file is put back. A failed
  promotion is rolled back the same way. Activity offers Undo per repair.
- A repair interrupted at `STAGED` is finished by Undo from the journal: when the named recovery
  copy holds the original it is journaled `ORIGINAL_RECOVERED` and undone; when there is no such
  copy and the original is still at its name, it is journaled `FAILED` (nothing changed).
- `FAILED` always means nothing changed: the original never left its name or was put back. When
  the original is in recovery and cannot go back because another file took its name (during the
  move or at the promotion), the entry stays at `ORIGINAL_RECOVERED`. The result is
  `ORIGINAL_RECOVERED` too (`kept_in_recovery_count`), and Undo puts the original back once the
  name is free. The same holds for the MP2 conversion and the RIFF remux.
- Undo picks the rollback copy's place before the repaired file moves. When another file takes
  the name during that move, the repaired file goes back if the name is free, or the error and the
  `UNDO_FAILED` event name where it is (`rollback_path`).
- The inventory row keeps its record, evidence and decisions: the identification runs bound to the
  old size and time move to the new ones (as after a truncated-frame repair), and only the technical
  facts and fingerprint are read again.
- Full Auto repairs a header only under `duration_header_handling = repair`, only for a file it
  writes and immediately before that write, through the same verified repair; the write is then
  bound to the repaired bytes. FLAC repairs and backup-copy audio are never automatic.
- Like the trim, a wrong header found by an older version of the integrity audit is checked
  again first; a file that cannot be checked again is left as it is, with the reason.

## Another container under an MP3 name

The scan and the integrity audit read such a file with its real container's reader (read-only), and
the audit reports `extension_content_mismatch` (attention, never a damaged source). The ID3 writer
still refuses it, because an extension is never write authority, and names the rename that makes it
writable. `library.content_mismatch.audit` only reads the first bytes of each file and renames
nothing.

`library.content_mismatch.rename.execute` (`content_mismatch_files` = `rename`, the default) changes
only the extension, in the same folder, through the filename-only transaction every rename uses: the
preview binds each file's size, time and SHA-256; a verified backup copy first; a staged,
byte-verified move; the journal `filename_rename_events` (naming template `content-extension:v1`)
and the inventory's path history; one file failing rolls the batch back. It never renames over an
existing file or a name a current record holds, never renames MPEG Layer II audio (the MP2-in-MP3
rule converts it) or a content no Library format reads, and refuses everything under `leave`. Undo
(`library.content_mismatch.rename.undo`) is `library.rename.undo` with the same checks (the renamed
file and its former name unchanged since).

The Plex playlist and user-data carries ride on its scope as on every rename. Full Auto's automatic
rename of such a file is the same transaction; it never writes the file's tags in the batch that
renamed it.

## Damaged, empty and unsupported files

- Damaged sources are judged on the audio, not on a header field: a rate a header leaves 0 is
  derived from the audio's own samples or bytes, so an intact fragmented M4A or an MP3 with a 0 Xing
  byte count is not refused as damaged. A file without any audio data still fails `bitrate_missing`.
- A file whose decoded audio runs far longer than its header (`duration_mismatch`) is held on every
  Full Auto route; nothing is trimmed, split or deleted. The audit only reads.
- Lost and unsupported audio is only read by the scan: a 0-byte file gets a `zero_length` integrity
  audit (a stored record, `zero_length_audio_report`), and an unsupported audio file is listed in
  the derived `unsupported_media_files` index (path, extension, size, modification time, what at
  most 4 KiB of the file holds, present or gone). No file is changed, moved, converted or deleted;
  an empty file stays where it is until you restore it.
- Replacement copies in the recovery folder and the shares' recycle bins are only read (a name index
  and a header read per candidate) and reported with how to bring one back; nothing is copied,
  restored or emptied.

## The Library manifest

`library.manifest.export` reads every file (SHA-256; ffmpeg decodes lossless files to a pipe for
their MD5) and writes only the manifest: exclusively (never over an existing file, with a `.partial`
file of its own while unfinished) and never inside a Library root. `library.manifest.verify` only
reads.

**[Data safety](../data-safety.md)** · Previous: [Repairs of earlier writes](repairs-of-earlier-writes.md) · Next: [Artwork](artwork.md)
