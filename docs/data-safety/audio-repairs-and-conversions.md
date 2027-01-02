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
- That needs a lasting file number. Without one, the backup always stays, also with *Database
  history only*. The result and Activity name its place. The copy beside the song goes once the
  backup is verified. Undo makes that backup first if there is none.
- On other systems a file can't be held, so no full copy goes: the backup stays in the recovery
  folder until you delete it, and the original stays in the hidden folder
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
  running on the NAS itself. With lasting file numbers, only a save in the instant of the removal
  goes unnoticed.
- A stop before any of these steps is made up for at the next start, and so is a step that failed
  for a moment (a busy file, a share that did not answer).
- Undo works with both backup settings. The receipt keeps the few bytes that the repair cut off.
  `audio.repair.undo` puts them back and checks that the result is exactly the original. First it
  checks that the file is still the repaired one. A repair from before 0.8.37 kept no such bytes and
  needs its full backup.
- The backup stays with *Full file backup*. With *Database history only* it goes after the check,
  if the drive gives lasting file numbers. Otherwise it stays, and the result says where.
- The file is audited again after the repair and after an Undo.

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
  exactly like a **Repair Frames** repair. You can undo it with `audio.repair.undo`.
- After a committed write, the Full Auto item Undo restores the repaired file, and
  `audio.repair.undo` then restores the original bytes.
- A saved finding from an older version of the integrity check is never enough to trim. Full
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
   original moves to `<recovery folder>/lossless-conversion-recovery/<id>/` through the same verified
   managed recovery as Library Delete (byte-verified copy first, then removal), whether the file is
   local or on a share. It is never deleted permanently; a refused move keeps it.
6. Undo needs the FLAC to still have its converted SHA-256 and the original's path to be free; it
   restores the original (verified) and then moves the FLAC to recovery. Since 0.9.9 the FLAC never
   goes while the original is not back. Undo then says that the FLAC is the only file of the song.
   When more than one file in the recovery folder can be the original, Undo takes none and names
   them.
7. Startup recovery finishes an interrupted conversion from the journal and the files without
   guessing: a staging copy is removed, a promotion or a recovery move that happened is recorded, an
   interrupted Undo becomes retryable; anything else stays for attention.
8. A step that fails while a drive doesn't answer ends nothing (0.9.9). The journal stays at that
   step, and the next start with the drive looks where the files are.

Sidecar files (.txt, .md5, .ffp, .cue ...) are reported and never touched. ffmpeg runs locally; no
audio leaves the machine.

## How a new file is checked against its song

This is about Format conversion and Audio leveling, whenever the sound is encoded again. The Sound
workshop (0.9.11) refuses a song that fails its own checksum already when you check it, with the same
words. How it proves a new file is in
[its own section](../developer-reference/audio-formats-conversions-and-repairs.md#what-proves-a-lossy-file).

- **The song itself comes first** (0.9.10). Nothing is written when it fails a checksum of its own: the
  MD5 of the samples in a FLAC (the checksums of its frames, when it has no MD5), or the checksums of
  the blocks in a WavPack. The result names the file: "The FLAC's audio does not match its own checksum:
  the file is damaged." The song stays, and the others go on.
- MP3, AAC, Opus, Vorbis, ALAC, AIFF and WAV have no such checksum. BeatNeat then claims nothing about
  the song. It still refuses one that FFmpeg can't decode without an error.
- **The new file is decoded from start to end.** A lossless one must have exactly the samples it was
  meant to have. A lossy one must have the right length and a matching fingerprint.
- **Its level is held against the song as it is** (0.9.10), not only against a copy that went through the
  same filter: for every half second and for the whole song, with the gain that was wanted.
    - Silence where the song has sound, a gap, a missing end, noise or a level that is off refuse the
      new file: "The new file has a gap, noise or a wrong level at 1:20." The song stays.
    - The room is 1.5 dB for a lossless file and more for a lossy one, because its encoder changes the
      level a little. An encoder that makes a song much quieter or louder is refused, too.
    - A song of a lossy format is judged by what FFmpeg decodes. If FFmpeg itself reads it wrong each
      time, nothing in the file can tell.

## A conversion that stopped in the middle

This is about Format conversion and Audio leveling (`format_conversion_events`). With **Replace**,
the original moves to the recovery folder before the new file gets its name. A drive that goes away
between the two steps leaves the folder without the song. Since 0.9.9:

- **While the drive is away, nothing is decided.** The conversion stays unfinished. Its row in
  Activity gives the full path of the original in the recovery folder.
- **The next start settles it.** It finishes the conversion if the checked new file is at its place,
  also when the copy of the original is gone. Otherwise it puts the original back from its verified
  copy. Undo does the same at once.
- **A start tries again.** That includes conversions and Undos that 0.9.8 left as "Recovery needed".
- **Another file at the place of the song stays.** BeatNeat never replaces it. The row names that
  file and the copy of the original. Move the file away, and Undo or the next start goes on.
- **If the song was there again and has gone since,** BeatNeat leaves it so. You may have moved it.
  Undo still brings the original back.
- **If the copy of the original is gone or damaged,** the checked new file may be the only whole one.
  BeatNeat then gives it its place and finishes the conversion, and the row says that Undo can't
  bring the original back. It does so only if the recovery folder can be read and has no whole copy,
  and the places of the original and of the new file are both empty.
- **If the recovery folder itself is missing,** nobody knows what is in it. The conversion stays
  open, and the row names the folder. Bring it back, and Undo or the next start goes on.
- **A run whose program ended** is shown as interrupted, not as running. Undo works as soon as the
  drive is back. No other start is needed.

The unfinished files of a conversion go to the recovery folder. If a file that BeatNeat didn't write
is among them, none of them is moved, and the row names it.

Undo first makes a copy of the original beside its place, and only then takes the new file away. On
a full disk the converted song stays where it is. Try Undo again when there is room.

**A copy from the Sound workshop** (0.9.11) never touches its original, so BeatNeat keeps no second
copy of the original for it:

- If the program stops, the next start finishes the copy when its checked file is whole. Otherwise it
  moves what is unfinished to the recovery folder. The original is only read.
- Undo moves the copy to the recovery folder. If the original is gone, Undo refuses: the copy may be
  the last version of the song.
- An enhanced file (one with added sound) takes the place of its original only when the setting allows
  it and you chose that song. The journal refuses it otherwise, whatever asked for it.

**An album split into songs** (0.9.13) is written through the same journal, one entry for each song:

- The big file is only read, and kept open, so that no other program can change it unseen. The songs are
  written beside their places under hidden names.
- **One proof for all of them.** Each new file is decoded again. Joined together they must give the
  checksum of the big file's own samples. A FLAC must also agree with the checksum it carries itself.
  Only then does the first song get its name.
- **All or none.** A failure, Cancel or a song whose place was taken meanwhile takes back the songs that
  already have their names. If the program stops, the next start does it. If every song had its place
  before that, the split counts as finished.
- **The big file goes last.** With the tick, it and its cue sheet move to the recovery folder after all
  songs are written and checked. Right before that, BeatNeat reads every song once more: if one is gone
  or was changed, also while BeatNeat was closed, the big file stays. What can't be moved stays, and the
  page says why. If the program stops between the two, Continue moves the sheet as well.
- Undo works on the whole split. It puts the big file and its cue sheet back first and only then moves
  the songs to the recovery folder. Format conversion's own Undo refuses a single song of a split.
- A song that was changed since, or that a playlist plays, stays. So do all songs while the big file can't
  go back, for example because another file has its place. Undo says what is still in the recovery folder.

What the row says is what BeatNeat finds there at that moment:

- **You changed the song since the conversion** (its tags, for example): Undo changes nothing, and
  the song stays. The row gives the path of the original. Copy it to another name or folder if you
  want it.
- **The new version has another name or folder now.** BeatNeat looks at the files that it renamed
  itself and at those that a scan found since. It names one of them as the new version only when that
  file holds exactly what the conversion wrote. Undo then changes nothing and says where the new
  version and the copy of the original are. Copy the original to another name or folder if you want
  it. If another conversion wrote the same content, a copy may belong to that one, so the row names
  no copy.
- **You deleted the converted song,** or another program renamed it and no scan has found it yet:
  Undo puts the original back. The row says that the new version was not at its place. A new version
  that has another name and that you changed since (its tags, for example) can't be told from another
  song: there, too, the original comes back, and both files stay.
- **The conversion kept the original, and you deleted that original since.** The new version is then
  the last one in the Library, so Undo changes nothing. The row names the copy of the original in the
  recovery folder. Copy it back first, then choose Undo again. An original that BeatNeat renamed since
  counts as there, and so does one with other tags, as long as the copy in the recovery folder is
  whole: the audio has to be the same.
- **The conversion kept the original, and another file is at its place now.** That file stays, and
  Undo changes nothing here either. If you want the original, copy it from the recovery folder to
  another name or folder.
- **A file can't be read,** because another program uses it: the row names that file. The next start
  or Undo looks again and corrects the row.

## MPEG Layer II under an .mp3 name

The MP2-in-MP3 rule (`mp2_in_mp3_container`, default `convert_to_mp3`) handles MPEG
Layer II audio under an `.mp3` name through `library.mp2_in_mp3.execute`. The conversion never
overwrites or deletes a file:

- The Layer III copy is encoded under a hidden staging name and verified (Layer III frames, a clean
  decode, the length within 50 ms, the same level from half second to half second, the same ID3v2
  frames) before anything changes.
- The steps, a stop in the middle and Undo are [the same for every
  repair](#one-repair-from-start-to-undo). They are journaled in `mp2_container_events`, and the
  original stays in `<recovery folder>/mp2-conversion-recovery/<id>/`.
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
- The steps, a stop in the middle and Undo are [the same for every
  repair](#one-repair-from-start-to-undo). They are journaled in `riff_mp3_repair_events`, and the
  original stays in `<recovery folder>/riff-mp3-repair-recovery/<id>/`.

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
    - A FLAC needs no repair only when its audio is proven: it matches the MD5 in the file, or the
      checksum of every frame fits. A clean decode alone proves nothing. A damaged frame refuses
      the file (`damaged_audio_frames`).
    - A file whose audio does not match its own checksum (or that has none) waits for the person's
      choice. The preview names the seconds that no longer decode. The repair runs only when the
      file's path is in `accept_possible_loss`, in the preview and in the execute.
    - A block whose size does not fit its content gets the right size: a stray byte after the
      comments, bytes after a picture, a picture that was cut short. Copied as it is, it would hide
      every tag after it from most programs.
    - Comments or a picture that cannot be read at all refuse the file, in the preview already.
  - **audio from a backup copy**: the copy must be proven to be the same recording (the same
    encoded audio as the undamaged parts, or matching fingerprints), not over a second shorter, and
    decode with fewer errors; the new file keeps every tag of the
    Library file (empty write scope) and decodes to the copy's PCM. The copy is only read.
- The steps, a stop in the middle and Undo are [the same for every
  repair](#one-repair-from-start-to-undo). They are journaled in `audio_repair_events`, and the original
  stays in `<recovery folder>/audio-repair-recovery/<id>/`, whatever `backup_strategy` says.
- The inventory row keeps its record, evidence and decisions: the identification runs bound to the
  old size and time move to the new ones (as after a truncated-frame repair), and only the technical
  facts and fingerprint are read again.
- Full Auto repairs a header only under `duration_header_handling = repair`, only for a file it
  writes and immediately before that write, through the same verified repair; the write is then
  bound to the repaired bytes. FLAC repairs and backup-copy audio are never automatic.
- Like the trim, a wrong header found by an older version of the integrity check is checked
  again first; a file that cannot be checked again is left as it is, with the reason.

## Repair files: several repairs behind one confirmation

`audio.repair_files.execute` runs the trim of a cut-short last frame, the duration header repair, the
FLAC repair and the MP4 size repair from one preview. It has no way of its own to change a file. Each
repair is the one described on this page, with its own checks, backup, receipt and Undo.

The optional **Hidden songs** check on Windows treats a hidden song separately:

- **The date** describes a previous change or rename of the same bytes at the same path. It cannot
  say who hid them. A song without a date can have been changed all the same.
- **The repair** holds the file open, so that nobody can write to it. It compares the file number,
  size, times, access rules and Windows marks with the preview. Then it writes the old marks into
  the journal and removes the Hidden mark through the open file. Every other mark, every time and
  the bytes stay. The file system's own change time moves, as with any change.
- **No backup copy** is made, because no byte of the song changes. The journal has everything that
  Undo needs. So this check also works without a backup folder.
- **What it leaves alone:** a link, a second name of a file (hard link), a System mark, a hidden
  folder, a dot name, a song that a cloud drive keeps only online, and a file that cannot be
  identified. It does not open an online song, because that would download it.
- **After a stop** the next start looks at the song. If the mark is gone, the repair counts as done
  and has its Undo. If the mark is still there, nothing changed.
- **Undo** finds the song by its bytes, also after BeatNeat renamed it, and puts back only the Hidden
  mark. A newer time, access rule or other mark stays. If the
  bytes changed, Undo says so and changes nothing.

- **The order** is the one Apply uses. Only an MP3 can need two repairs. The preview plans the second
  one on a temporary copy that already has the first one. Before it runs, the real file is looked at
  again: it must hold exactly the bytes the first repair left, and the repair must be the confirmed
  one.
- **The confirmation** binds each file's size, time and SHA-256, every planned repair, the backup
  settings, the FLAC compression level, and each song's earlier repair receipts. It works once, also
  after an Undo gave a file its old bytes and time back.
- **Repairs that may lose audio** wait for a choice per song (`accept_possible_loss`). The song's other
  repairs wait with them. They are an MP3 whose gaps may once have been audio, and a FLAC that must be
  encoded again and does not match its own checksum (the MD5 of its audio), or has none.
  - For an MP3, that is also a file that plays pieces of other formats beside the counted ones. All
    of them count, whatever their format: the new header would tell players to stop before them.
  - One changed byte can decode to as many samples as before, but wrong ones. The number of samples
    alone proves nothing.
  - The new file gets a new checksum, so afterwards only the backup still shows the damage.
- **A stop between two repairs** of a song is safe: the first one is finished, the song plays, and the
  Library follows it. The next preview offers what is left.
- **A repair that fails** ends the work on its song. The repairs before it stay and can be undone.
  When the Library could not follow the first repair, the second one waits, so the song's approval and
  research are never tied to other bytes. This also holds for a later run: it lets the Library follow
  the earlier trim first, and refuses the header repair while that does not work.
- **A trim that ends with an error** after the file was replaced is reported as unfinished, with its
  receipt for Undo. It is never reported as not done.
- **Undo** is the list of the receipts. It starts with the newest and uses each repair's own Undo.
  When one cannot go back, the older repairs of that song stay, because their files are not there yet.
  Other songs go on. The older Undo operations take the same receipts.

## Trimming the start and end of a song

`audio.trim.execute` changes which part of the audio a file plays, so it proves more than the other
repairs. It uses their journal, as entries of the kind `edge_trim`, and [the steps of every
repair](#one-repair-from-start-to-undo).

- **Bound to the file.** The cut was planned for a size, a time and a decoded length. The preview
  adds the SHA-256, and its confirmation binds all of them. Any difference refuses the cut.
- **MP3.** Whole frames are removed, and the kept ones are compared byte for byte.
  - A frame can use data that sits in earlier frames. One silent frame at the start carries exactly
    those bytes; the header hides it.
  - A frame also needs the sound just before it. One or two frames before the cut are kept for that,
    and hidden too.
  - Some players play the header frame as if it were music. The first kept frame therefore never
    looks for its data there: its data is in the silent frame, or the cut is refused.
  - The new header holds the frame count, the size, a seek table, the hidden samples at each end and
    the checksums of LAME's format.
- **FLAC** is encoded again from the kept samples. Every metadata block is carried over byte for byte,
  except the seek table, which is made again. **WAV and AIFF** keep every chunk but the sound data
  and the counts that describe it.
- **Removed values** are cut out of the stored FLAC comments and APEv2 items. Their neighbours are not
  read and written again, so text in an old encoding or two names that differ only in case stay.
- **The proof.** The original is decoded from start to end first: it must decode without an error
  and to the planned length. Then the new file is decoded. Its samples must be the original's kept
  samples: the same bits, or for an MP3 within two millionths of full scale, a decoder's own
  rounding.
- **Tags** are compared as for every write. Only the values the preview named may differ, and none of
  those may be left.
After the trim the Library follows the new audio:

- Its length, bit rate and fingerprint are read again, and the audit runs again.
- The row is linked to the new fingerprint. When none can be made it has none, and is fingerprinted
  like a new file. Duplicate removal and identification therefore never use the old audio.
- An approval stays, with the research behind it.
  - That holds also when no fingerprint can be made. The fingerprint then counts as failed, because a
    row that is fingerprinted like a new file loses its approval.
  - It holds also when the program ends right after the Library was changed.
  - Only an approval that was given for an earlier version of the file goes. The preview and the
    result say so.
- Other research stays as history of the old audio and is no longer current; a settled
  identification is kept without it.
- Measured tempo, key and mood belong to the old file and go.

The journal's first entry keeps what the row held. Undo gives it back with the original file: the
fingerprint, the research and the Review state. What a person decided since stays: an approval given
after the trim, and one that was taken back.

Audio taken from a better backup copy is the same recording, so there all research moves to the new
fingerprint, and back with Undo, together with what was decided since. When no fingerprint can be
made, the row has none, as after a trim, and Undo gives back what it held.

## One repair, from start to Undo

This holds for every repair that puts a new file in a song's place: the lossless audio repairs, the
trim, the MPEG Layer II conversion and the RIFF remux.

**The steps.** Nothing is deleted before the last one.

1. The new file is made beside the song under a hidden name, and verified.
2. The original is copied to the recovery folder, and the copy is verified (SHA-256).
3. The original gets a hidden name beside its place.
4. The new file takes the free place, never over another file, and is verified. The hidden original
   then gets a second hidden name (`.replaced.`), which tells a later start that this step was done.
5. The hidden original goes, once its backup copy was read and has the same bytes. The Library reads
   the new file.

**Refused before the first step**, with the reason:

- A write-protected song. BeatNeat never takes a person's write protection away. Remove it, then repair
  the song. The same holds for Undo.
- A song that another repair or Undo in the same program works on now.

Each step is in the journal before the next one depends on it: `STARTED`, `STAGED`,
`ORIGINAL_RECOVERED`, then `REPAIRED` or `CONVERTED`. `STAGED` names every file and its SHA-256.

**Before the song leaves its place**, both repair and Undo check how to give it back. Windows
can rename a file without replacing another one, even while a writer allows renames. On Linux
and macOS BeatNeat tries a hard link beside the staged file first. If that fails the song stays
where it is. Recovery uses the same method to put a file in the free place. Its check of the
bytes also works on drives that change file IDs or give files no ID.

**Right before step 3** the program looks once more. The journal entry must still be its own, it must
still have the writing role, and the backup copy must be there with the right size. A computer that
slept can have lost any of these. Then the song stays.

**A song that changes while BeatNeat works on it** stays the person's. If it changed in the very moment
before step 3, it gets its place back as it is, and the entry ends (`FAILED`, `source_changed`): "The
song changed while BeatNeat worked on it. Nothing was repaired."

**After a stop, or a step that failed,** the files decide. Each start looks at every repair that is not
finished, and so does Undo:

| At the song's place | What BeatNeat does |
|---|---|
| The original | Closes the entry (`FAILED`). Nothing is lost. |
| The new file | Finishes the repair. |
| Nothing, and the hidden original is there under its first name | Puts the original back. Only a stop between steps 3 and 4 looks like this. |
| Nothing, the hidden original is gone, but the new file is still hidden and the journal has `ORIGINAL_RECOVERED` | Puts the original back from the backup copy. |
| Nothing, and neither of these | Writes and removes nothing. Somebody moved or deleted the song. |
| Another file | Touches nothing. If the new file never had the place, the original goes back when that file is gone. |
| The drive or the folder does not answer | Writes nothing. |

- If BeatNeat itself moved the song meanwhile, its path history leads there. The file counts only with
  the original's or the new file's SHA-256.
- After a stop before `ORIGINAL_RECOVERED` was written, an empty place says little: a person can have
  moved the song, too. BeatNeat then looks for the original's bytes in the same folder and among the
  files that the Library found since. Seen there, the entry ends (`FAILED`), and the song stays where
  it is.
- In the last three cases the entry stays open. Its message, also in Activity, gives the reason and the
  place of the backup copy, and the result counts it in `kept_in_recovery_count`. Each start looks
  again. All that the journal says about the entry counts, not only its last event.
- A backup copy is never renamed or removed. One that is not needed does no harm.
- Before the original goes back, the new file gets another hidden name (`.unused.`), and a copy from the
  recovery folder is made as `.copied.` first. So after a stop at any moment of that, a song that a
  person renamed or deleted meanwhile does not come back.
- Hidden files stay as long as the song's place is empty. One that cannot go later, because another
  program holds it open or it is write-protected, does not change the result. Each start tries it once
  more and waits for nobody.
- To see what a file is, a start reads it once. What it has read stays in the journal with the file's
  size, time and number. While these are the same, the next start reads the file again only before it
  acts on it.

**Undo** is the same replacement, the other way round, with the same rules. The repaired file is copied to
the recovery folder too.

- It journals first what it is about to do. The journal has no state of its own for that: it is an
  `UNDO_FAILED` event whose `undo_began` is true. The next start finishes such an Undo.
- **BeatNeat moved the song since, and the file is still the repaired one:** the original takes its present
  name (`restored_path`). The upper and lower case of the name on the disk stays.
- **The file was changed since:** Undo refuses. Undo the later change first.
- **The song went somewhere without BeatNeat,** and its bytes are in the same folder or the Library found
  them since: Undo refuses. Put the song back, then undo again.
- **The song is nowhere to be found:** Undo puts the original back at its old place, from the backup copy. Only
  a person's Undo does that, no start. A copy that was moved to a folder BeatNeat hasn't scanned stays there.
  When an earlier Undo of the same repair had stopped halfway, Undo names the backup copy instead.
- Each refusal names the original's place in the recovery folder and changes nothing. An Undo that ended
  with a reason is not tried again by itself.
- Of several Undos at once, one puts the original back. The others answer `UNDONE` with
  `already_undone`.

**Two programs.** A repair's first event names its program: the computer, the process and its writer
lease. While that program works, no start and no Undo touches the entry.

- On the same computer: while that very process runs.
- On another computer: while its lease is the current one, and for 90 seconds after its last step.

**The Library.** An approval and a fingerprint link come back with the original only when they were given
for it. When the file had changed since its scan, the record gets back what it held, still for the
older file, and the next scan reads the file as a new one.

- When the Library cannot be updated, such as while another program keeps it locked, the files stay as
  they are. The entry stays open with `library_behind`, and Activity says: "The Library could not be
  updated for 1 song: scan its folder."
- The next start updates it. An approval and the fingerprint link end as they do without the lock, also
  when a scan has read the changed file as a new one before.

**One confirmation, one execution.** A confirmation binds each file's newest journal entry, so it does not
work again after the repair or its Undo. An attempt that failed and changed nothing, such as with a
full recovery folder, does not use it up.

**Repairs of BeatNeat 0.9.0 and before** did not keep a hidden original. Their open entries are settled by
the same rules, from the backup copy:

- The journal has `ORIGINAL_RECOVERED` and the new file is still hidden: the original goes back, unless
  its bytes are in the same folder or the Library found them elsewhere since.
- 0.9.0 wrote that neither file got the place because another file had it: the original goes back once
  the place is free.
- The journal ends at `STAGED`, and the original's bytes are nowhere else: it is not known who took the
  song away. The entry stays open and says so. Undo then puts the original back.
- An Undo that stopped in the middle can be asked again. It finishes when the original is ready beside
  the empty place and the repaired file is in the recovery folder.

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
