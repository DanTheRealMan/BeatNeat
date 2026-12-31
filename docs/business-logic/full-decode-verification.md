# Full-decode verification

**[How BeatNeat works](../business-logic.md) > [Naming, artwork, duplicates and Plex](../business-logic.md#naming-artwork-duplicates-and-plex)** · Full-decode verification

The integrity audit checks a file's structure and reads a bounded part of it. Damage inside the
audio frames shows only when every frame is decoded: bit errors, dropouts, or a FLAC whose samples
no longer match its MD5 signature. The Full decode check (Tools > Audio files, or
`library.decode_verify.audit`) decodes each file from its first frame to its last.

## What it measures

- Decoder errors (with checksum checks) and how many a minute, by kind (a checksum mismatch, a
  missing header, an invalid backstep, and others). See [Checksums the encoder left
  empty](#checksums-the-encoder-left-empty).
- Warnings, by kind. Every warning is an overread: a frame's last Huffman part is a few bits
  short, as some encoders write it. They are counted apart; their number never makes damage.
- For a FLAC with an MD5 signature: whether the decoded samples match it.
- Dropouts, and runs of exact digital silence of 10 ms to 1.5 s inside the music.
- The decoded length against the length in the file's header. The check reads it from the
  file each time. It can use a WavPack sample count even if the first block ends early, or
  the duration in a complete Matroska or WebM header when the music ends early. With no
  stated length, as in a live recording, this comparison gives no finding.
- For an MP3: whether its frames follow one another (the stream check, below).

## Plays with glitches

An MP3 frame may keep part of its audio data in the space earlier frames left free (the bit
reservoir). When frames are lost from the middle of a file, the frame after the gap still points
back for its data, but those bytes now belong to another frame. No decoder reports it: the music
just jumps forward.

The stream check walks every frame and counts these **breaks**: a frame whose audio data starts
two bytes or more before the previous frame's ended. A damaged frame can cause one too, so the
finding says "missing or damaged".

Where the frames carry checksums and most are right, a frame whose checksum is wrong is known to
be damaged. Neither it nor the frame after it counts as a break: its decoder errors count instead.

- 3 or more breaks, at least one every 2 minutes: the finding **Plays with glitches**, with where
  the music jumps ("0:02, 0:04, 0:04 and 127 more").
- It is information under every sensitivity: worth a look, never damage. Nothing is held or
  removed for it.
- A frame whose data starts later than it could is no break. Some encoders leave padding there.
- A file cut at the start, a padded tag area, a garbled Xing or LAME header and one join of two
  files stay below the threshold.

### Why warnings are not damage

Measured on the Library on 2026-11-29:

- A song that skipped audibly had every frame of its
  intact copy byte for byte, except 5,430 frames (142 s) missing in 351 places.
- Its warning rate (12.2 a second) was its intact copy's (12.3 a second). The warnings were spread
  evenly, not at the gaps.
- 130 of its 351 gaps break the reservoir; the intact copy has none.
- In a sample of 118 Library files, 7 with 12 to 27 warnings a second could be compared with a
  second copy that has none. Each played the same as its copy from start to end.
- In files with few warnings, some sit at damaged frames. So neither many nor few warnings tell
  an intact file from a damaged one.
- The stream check found one more damaged file in the sample (a Kinks song 47 s short of its
  other copies, 34 breaks); it had less than one warning a second.

## Which files are checked again

Each result records the check's version. Earlier results stay current. The next check reads
just the files that need another measurement.

- An MP3 whose earlier result logged at least one warning is due again. Those are the old
  encoders' files, where both damaged files of the sample were (about 7,000 of 113,000 MP3s).
- An MP3 with checksum mismatches that was measured before the checksum study is due again (324
  files, all but 20 of them among the 7,000).
- A Verified WavPack, Matroska or WebM file is due again if an earlier check could read
  neither its codec nor its length. After a completed check, a missing length alone does
  not make it due again.
- "Not verified yet" and "Not verified since a date" take them; "Every file again" takes all.
- A run's result counts rechecks for glitches, checksums and headers.
- Every other earlier MP3 result keeps its decode result, but its glitch check was never done. It
  counts as "decoded, not fully checked for glitches", not as verified, until it is checked again.
  On the Library that is about 106,000 MP3s after the run above. "Every file again" checks them,
  and so does [the glitch check alone](#the-glitch-check-alone), without decoding them.

**What this leaves out.** Warnings find only some of the files with glitches. An MP3 can lose a few
frames without causing one warning (made in a test: three short cuts, three breaks, no warning and
no error). Such a file keeps its earlier result until it changes or you check every file again.
Both damaged files found so far had warnings.

## The glitch check alone

"Quick glitch check for MP3s" does the glitch check for the earlier MP3 results
without decoding them again. It walks each file's frames, as the full check does after its decode.

- It takes an MP3 whose current result is a decode to the end with no failure and no stream check.
  On the Library that is about 112,700 files.
- It records what the walk found beside the decode result. The decode's verdict, findings and date
  stay as they were saved.
- It judges no file again, and counting the files it would take writes nothing.
- A decode with findings judged under another sensitivity than the chosen one waits for the next
  Verify, which judges it again; the glitch check alone takes it after. The window says how many
  wait. A result with nothing found is the same under every sensitivity, so it is taken.
- A Verify that judges a file again while it is walked: the walk is saved beside that newer
  verdict. Continue goes back for a file it left waiting, once a Verify has judged it, however
  many there are.
- A walk is saved only while the Library still has the walked bytes: a file scanned again or
  gone from the Library while it was walked gets nothing.
- It can add only Plays with glitches or "checked for glitches only in part". It never makes a
  file damaged. It does not study checksums, so the decode's error count stays as it was.
- An MP3 with checksum mismatches from before the checksum study is left to the full check, which
  reads its checksums again (about 340 files).
- A file that is not there, can't be read, or changed since the scan or while it was read gets
  nothing. A later check takes it.
- An MP3 whose header finding changed since its decode (the integrity audit found its header
  length wrong since, or no longer) gets nothing: its verdict was judged with the old finding.
  It waits for the full check, which decodes it again and judges it with the Library's.
- The name before the open, the open file and the name after the read must be one file: the same
  device, file id, size and time, and a plain file (no link). A file put at the name for a moment,
  even one of the same size and time, gives nothing.
- A file walked whole is verified when its decode found nothing. One walked in part stays "decoded,
  not fully checked for glitches", as a newer result does. That was 26 of 610 Library files.

How it runs:

- It only reads. Nothing is held or removed for what it finds, and no file is changed.
- A change to a file it is reading starts at once. Only with `research_lane_concurrent` off (on
  by default) do the two take turns, for at most one chunk of 64 files.
- It reads 2 files at once by default ("Read at once", 1 to 8), never more than the share's read
  lanes (`nas_read_lanes`).
- Pause, Continue and Cancel work as in the full check. Results are stored every 8 files, and a
  file counts as done once its result is stored, or once a full check walked it meanwhile. A
  file left waiting, or not stored because the sensitivity kept changing, counts once, when it
  is stored later. A walk not stored because a newer decode without a glitch check came first
  counts for nothing: Continue walks the file again. So does a walk of bytes that changed while
  they were walked, once a check of the new bytes was stored first ("changed while it was
  checked").
- A file it could not read, or that changed or left the Library meanwhile, is read again by
  Continue, in up to 3 runs. Then it counts as done, and the next run takes it. While such files
  are left, the run ends paused, not completed, so Continue is there to try them again.
- When the network share can't be reached, it pauses and keeps what it checked. That is so
  also when the share goes after a file was read: that file gets nothing. The files the outage
  left unread are not counted as done. Continue reads them first, in the window and on the
  server, and a run in the background goes on by itself when the share answers again. After
  Continue, the progress and the result count the files done before the pause too. The count of
  files stays the first one, and the time left counts the time worked before the pause. Only
  files it checked itself count as done: not one another check took meanwhile, nor one that
  now waits for a Verify.
- 8 unreadable files in a row on a share that answers pause it too, for Continue only. Continue
  reads them again (each in up to 3 runs, as above).
- The weekly deep check-up (`library_checkup_deep_schedule`) runs it after the full check's own
  files, under one count and one progress. An MP3 both take is counted once. If its decode
  fails, it is walked besides, without taking another file's turn, also when the decode used
  the whole count. One the decode did not reach waits for the next check-up.
- An MP3 whose decode failed counts as done only once it is walked, in the progress too. When
  the share drops, the count stays at what was done.
- Its count includes the MP3s waiting for a Verify: its full check judges them again first, even
  when no file is due for a decode, and then walks them.
- It counts a file once its result is stored. The stage is not complete while files it took are
  left unsaved. It says why and how many results it saved, and the next check-up goes on with
  them:
  - files changed since the Library scanned them (it says to scan the Library again);
  - walks that wait because the sensitivity changed while it ran;
  - files not there, not readable, or changed or gone from the Library while they were read;
  - files that kept a result another check saved while they were read, and walks not stored
    because another check came first;
  - decodes that were not completed, unless the walk that follows saved that same file;
  - files it counted that another run checked before it reached them ("already checked by
    another run").

  It names only what it saved, never other files' results. The check-up's Continue runs such a
  stage again; it reuses only the stages that completed.
- When the Library changed since the check-up counted (files added, removed or changed), the
  stage counts again before it runs, and says so. A new file never fills the old count, and a
  file saved again after a rescan counts once.
- It also counts again when a file it counted became due again (a new finding about its
  header, for example). It is complete only if nothing changed while it ran and nothing is
  due at its end; otherwise Continue counts it again.
- When the library changed, the check-up pauses so Continue is offered. If it changes three
  times in a row, the stage completes with a note that the library kept changing and which
  files were not read.
- A stage that completed is not run again in the same check-up. A file added after that waits
  for the next check-up.

**How long it takes.** Measured on 610 Library files read from the 1 Gbit share, 400 of them
by the pass itself: it reads about 94 % of each file. The share sets the pace, not the PC:

- 2 at once (the default): about 83 MB/s, 66 to 74 seconds per 1,000 MP3s. The 112,700 MP3s
  (650 GB) take about 2¼ hours.
- 4 at once: about 88 MB/s, about 2 hours, with the share's link nearly full.
- 1 at a time: about 65 MB/s, about 2¾ hours.

## A check that fails is no result

A decode that was not completed says nothing about the audio. That is so when ffmpeg is missing,
cannot start, crashes, stops midway or runs out of time, and when the file cannot be read to its
end. ffmpeg ends normally after a read error, so its messages are read too.

- It is not stored. The file stays to be checked, or keeps its earlier result and stays due. This
  holds in every run, "Every file again" too.
- The run counts these files and names them with the reason. They are not "Damaged" or "Can't be
  decoded", and nothing is held for them.
- A file that is not there, or that changes while it is read, has no result either. The run says
  how many. An earlier result stays. Continue checks it again, in up to 3 runs; then it counts as
  done, and the next run takes it.
- Earlier releases stored "Not checked" for a file without a result when ffmpeg was missing. Such a
  row is no result: every run takes the file, and it counts nowhere.
- Continue goes on after the last file the run tried. A file whose decode failed is not tried
  again in another's place; the next run takes it.
- Pause and Cancel take effect between files.

**What makes "Can't be decoded".** Without any audio, ffmpeg must say why in a line about the file:
it cannot open it, finds no audio stream, has no decoder for it, its decoder refuses it, or it ends
before one frame. A file that opened and was decoded to its end without audio counts too, also when
ffmpeg gave up because most of it failed. This result usually replaces an earlier one.

- In a targeted recheck, only Verified can change to "Can't be decoded". Both decodes
  must run to an end and agree on the same readable file. The size and modification time
  must match the Library before and after each decode. If any of these checks fails, the
  earlier result stays, the file stays due and the check gives the reason.

- A message about the output, the encoder or a filter is none, and neither is "Conversion failed!"
  on its own. A full disk says that of a good file.
- Both lists hold the words ffmpeg uses today and those of older versions. A read error in other
  words is not recognized. One in words it uses for damage reads as damage.
- A Matroska file cut off inside its header reads as a read error, so it stays to be checked.

## What the stream check covers

- The file is read a piece at a time, so a long file needs no more memory than a short one.
- A file over 1 GB, or with more than 4 million frames (about 29 hours), is "too large to check".
  A check that takes more than 2 minutes is stopped. Neither says anything about glitches. One
  read from a share that hangs cannot be interrupted.
- A file made of several kinds of MP3 stream is walked whole, each kind on its own.
- Nothing is concluded from a frame whose description cannot be right, from bytes that are no
  frame, or from data before the place where the walk took up the stream.
- The check was whole only when nothing was left out. Tags, zero padding, a last frame cut short
  and up to 512 stray bytes at the ends are no gap. Otherwise the result says "checked for
  glitches only in part".
- Such a file is not counted as verified: its decode found nothing, and its glitch check is not
  complete. The window counts these files apart, and says for how many MP3 files the glitch check
  is complete. An MP3 result from before the stream check is one of them. Other formats have no
  stream check, so their results count as verified.
- The note changes no verdict.

## Checksums the encoder left empty

A frame can carry a checksum over its header and side information. Some encoders switch it on and
leave every checksum 0x0000. The decoder then reports a mismatch in every frame, but it plays the
frame the same whatever the checksum says.

- At least 10 frames with a checksum, at least 95 % of them empty where another value would be
  right, and no frame left out of the walk: the decoder's mismatch messages do not count as
  errors. A stray tag without any frame header in it leaves no frame out.
- Instead, each frame whose checksum is there and wrong counts as one error, as the stream check
  itself finds it. Every other kind of decoder error counts too.
- **What is ignored:** the empty checksums. A frame damaged under an empty checksum shows only if
  it causes another error or a break, as in a file without checksums.
- Below that share, or when a frame was left out, every mismatch counts.
- Measured on 2026-11-29: 18 of the 18 sampled files with a mismatch in every frame had every
  checksum empty. No tag names their encoder.

## Verdicts

`decode_verify_sensitivity` judges each file:

| Verdict | Meaning |
|---|---|
| Verified | Nothing found |
| Worth a look | Something to check that is not damage on its own (a few errors, a dropout) |
| Damaged | The audio is not intact: replace it from a backup |
| Can't be decoded | ffmpeg decoded no audio at all |

- A FLAC MD5 mismatch and a file that cannot be decoded are damage under every sensitivity.
- A FLAC whose stored MD5 signature matches, and that decodes to its full length, is whole under
  every sensitivity (0.9.10). The decoder also stumbles over bytes after the audio, such as an old
  ID3 tag, so its errors are only a note beside the verdict. Runs of digital silence are then part
  of the recording: worth a look, never damage. A missing or empty signature proves nothing. The
  update corrects saved results once, without reading a file.
- Standard marks damage for 3 or more errors at 1 or more a minute, 3 or more silence runs, or
  audio more than 5 seconds and at least 2 % short.
- The finding gives the gap in seconds when more than 1 second is missing. Strict marks any
  such gap as damage. Lenient requires more than 30 seconds and at least 5 % missing. A
  smaller gap that gets a finding is worth a look.
- A decode shorter than the header is only worth a look when the integrity audit found the
  header's length wrong (Repair duration header fixes it).
- A changed sensitivity judges the stored measurements again without decoding. The window shows
  the new verdicts at once, judged for the list only; reading writes nothing. The next Verify
  saves them, and only then do Home, Review and the holds follow.
- A saved verdict is always judged under the sensitivity chosen when it is saved. Each save
  reads the chosen sensitivity in its own transaction, under the database's write lock, so a
  setting can't change in between:
  - A Verify that started under another sensitivity saves nothing more of its own. It goes on
    under the chosen one and says so (its result names the sensitivity it saved under).
  - A decode's result is judged again under the chosen sensitivity before it is saved. The
    decode is kept, unless the setting changes again and again (it gives up after 5 tries, and
    after Cancel or Pause after one; the file stays to be checked).
  - The glitch check alone saves only beside verdicts of the chosen sensitivity, or with nothing
    found.
  - So two checks that overlap under different sensitivities can't save a verdict of rules no
    longer chosen, or clear a hold the chosen rules keep, whichever saves last.
- A decode's result is saved against what its check saw of the file just before it read it: the
  file's Library row and its saved result. No clock decides which check is newer.
  - The Library row must still be the one it saw. A file scanned again or gone from the Library
    meanwhile gets nothing ("superseded"). The header finding it is judged with is that row's.
  - A file a run chose from the Library is saved only while it is still there. A file named in
    Verify that is not in the Library is still checked. One that joins the Library while it is
    read is saved only when that row's header finding is the one it was judged with; else it
    gets nothing, and the next Verify judges it with the row.
  - The Library must have the bytes it measured. A file touched or retagged since the scan gets
    nothing, and Verify says to scan it again (it names the scan, ready to run as given).
  - A saved result that did not change since the read began is replaced.
  - A result of the same bytes saved meanwhile means two reads overlapped. Each is first joined
    with what the other learned (a whole glitch check, the study of its checksums), then judged.
    The more cautious verdict stays (damaged, then worth a look, then verified), so a healthy
    result never clears damage or its hold. A read that could not check the stream never erases
    a checksum study the other completed, and damage found apart from the checksums stays.
  - A file named twice in one Verify, however its path is spelled, is checked once. Given twice
    in one save, it is settled against the first, as that one was joined.
- Verify answers with the result it saved, including what an overlapping read added.
- A run's totals and its list of damaged files count what it saved, not what it judged first.
- A result is saved judged again only while it is exactly the result that was read. The glitch
  check alone may have added to it meanwhile: then its decode part is judged again and the
  glitch finding is kept. Any other change, such as a full check's new result or a verdict
  saved under another sensitivity, is kept as it is; the next run judges it.
- Each listed file names the sensitivity of its verdict, and the one it was saved under.

## Results are remembered

Each result is kept by file identity (`decode_verifications`). A re-run decodes only new and changed
files. "Not verified since" takes the older results too. The run has Pause, Continue and Cancel, a
percentage of the counted files and the time left. Continuing a paused run keeps its original
scope. Its limit is per part: each Continue checks up to that many more files ("Continue checks
up to N more files"). It chooses again from the stored results, so a file the pause left
unsaved is checked again. It leaves out the files the run counted, the files whose decode
failed and the files tried 3 times (the next run takes those). No clock decides:

- Each result names the runs that counted its bytes. A later save of the same bytes (a named
  Verify, another run, the glitch check alone) keeps them, so it never takes a paused run's count
  away. Past 4 names only finished runs give way; a run that is paused or can go on keeps its
  name (16 at most). A file a run counts because a more cautious or newer result came first is
  named for it too.
- A file counts for the run only while the Library has the bytes it counted. If its bytes
  change during a pause, Continue checks the new bytes. It looks at the file on disk first, so
  this holds before a rescan too, in every mode; a file it cannot find is read and reported as
  usual. Pause and Cancel stop that look within a quarter second. A file that does not answer
  within 10 seconds pauses the run: Continue when the share answers.
- The glitch check alone looks at its own saved walks the same way. A walk whose file changed
  since is walked again, needs a scan, and no longer counts in the run's totals. The window says
  to scan. After a scan, such an MP3 is named as needing a Full decode check first.
- If the look on disk is still stuck on another check, the file is simply read again instead.
  Only this run's own file not answering pauses it. Until it is read again it is not counted as
  checked: when the limit, a Cancel or a failed read comes first, the window says how many files
  are still to do.
- A wrong-length header finding counts only while today's integrity audit stands behind it. An
  older audit's finding never softens a damaged decode. A result judged with an outdated header
  finding is measured again by the next check or Verify, and the results list marks it.
- A file checked again this way counts once in the run's totals ("Verified N files"), by its
  newest result. The window shows the run's totals, in this PC's runs and the server's alike.
- A run that ends with files that need a scan says so.
- Only a run of an earlier release, or one cut off before it saved anything, has no key. Its
  Continue leaves out the results stored since it began, as before, and counts those for the
  run that goes on.

- A file counts as done once its result is stored, once its decode failed, or once a newer
  result of it came first. A decode Cancel cut short is not counted, nor a file left unsaved for
  a cause of its own (until its third try).
- What the run counted, and the files it left out or tries again, only spare work. A file
  counted before a pause may be read once more; that costs time, not correctness. "Every file
  again" keeps its count too, so its Continue does not start again from the top.
- A run stopped at its limit, with files left past it, still says how to Continue.
- A run that leaves files to try again ends paused, with Continue, and says how many (and to
  scan the Library first for those that changed since it was scanned). It tracks the tries of
  10,000 files at most, and never drops one for a new file: at that limit it pauses, and
  Continue settles those files first.
- The run's position is saved with each batch of results, in the same transaction as the names
  it adds. A run cut off by a crash or a restart goes on from what it saved, leaving out every
  file it counted before, also one it counted without a result of its own.
- The tries it carries are only those of files it can still choose. A file made current
  meanwhile, or out of scope, frees its slot.

"Verified" counts the files decoded to their end and checked whole, above the page's cards, after
a run and on Home. A run counts what it stored, not what it went through.

- A file that can't be decoded is not among them. It is counted on its own ("328 can't be decoded"),
  also in Analytics. It has a result, so "Not verified yet" does not take it again until it
  changes; "Every file again" does.
- A damaged file was decoded to its end, so it is among them, and is also counted on its own.
- An MP3 whose stream was not checked whole is not among them, also one measured before the stream
  check. It is counted as "decoded, not fully checked for glitches", also in Analytics.
- Analytics' bars are the verdicts: its Verified are the files with nothing found.
- Before 0.8.64 the figure was every file with a stored result about its current bytes: also one
  that can't be decoded, one "checked" without ffmpeg, and every MP3 (no glitch check existed).
- The Check button has a number only for "Every file again": the other choices also take changed
  files and files due to be checked again, which the summary does not count.

## Where the findings go

- Review > Damaged sources lists the damaged files, each line starting "Full decode:".
- A file that plays with glitches: Review's reason ends with where the music jumps; the Library's
  State filter "Plays with glitches" shows them; Home counts them apart from the failures; the
  Full decode check page lists them. It is never held and never a damaged source.
- Under `decode_verify_damaged_files` = Hold (default) Approve All skips them and Full Auto leaves
  them, like the other damaged sources.
- Home's health: "12 files failed the full decode check" with Show files. When none did, All good
  says so with the window's numbers ("1,000 of 1,200 files verified"). It needs a current file that
  was decoded to its end and checked whole.
- Analytics > Health: the "Full decode check" figure.
- The Unreadable files list names the files that cannot be decoded.
- Replace from backup takes a cleaner copy from the mirror folders. For a FLAC with an MD5
  mismatch, a copy whose samples match its own signature counts as cleaner. The comparison, the
  replacement and the Undo each stop between two files, also on the automation server.

## Pacing

- `decode_verify_workers` (machine-local): files decoded at once, each in a worker process.
- `decode_verify_share_pause_ms` (machine-local): a pause after each file read from a network
  share.
- The glitch check alone reads 2 files at once unless the run says otherwise, at most
  `nas_read_lanes`.

The check reads the media and stores the results in the application database. FFmpeg decodes to a
pipe. A file that changes while it is read is not recorded.
