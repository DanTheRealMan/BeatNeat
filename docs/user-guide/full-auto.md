# Full Auto and batch processing

**[User guide](../user-guide.md)** · Previous: [Review and apply](review-and-apply.md) · Next: [Duplicates](duplicates.md)

Full Auto researches, decides and writes tracks on its own, within the evidence rules and the
settings below; whatever it cannot prove waits in Review, where your own approval is written as it
stands. Large runs are planned in batches that never split an album, and the automation server can
run a reviewed plan as one resumable tranche job. Each setting is explained with its business rule
in [How BeatNeat works](../business-logic.md#settings-reference).

Proposals from unrecognized research sources stay in Review for individual approval.

## Process selected tracks or the whole library

For a bounded unattended evidence pass, select Inventory rows and choose **Process selected (n)**.
The exact selected paths are snapshotted at the start, and only those tracks are audited,
fingerprinted, identified and researched, deep-researched when needed, and checked for
proposal-bound artwork. Artwork catalog results are kept without downloading previews, so Review
can load the covers without repeating research. Clear the Inventory selection to show **Scan &
process all**, a separate command that rescans the configured scope and processes every current
Library source.

- **Progress.** The activity strip shows the track count, the current step and elapsed time.
  It says **Working out the time** until BeatNeat has seen enough completed work in that step.
  The progress bar repeats the estimate. When the step changes or a provider stops responding,
  BeatNeat waits for fresh results before estimating again.
- **Row labels.** As each track enters a stage, its Library row changes in place to
  **Checking…**, **Fingerprinting…**, **Researching…** or **Deep Research…** with the indigo
  running tone, and the saved result replaces the label as soon as the file completes.
- **Refreshes.** Review, Research, Duplicates and Activity refresh in bounded bursts when they are
  the visible list, without clearing the selection, sort direction or scroll position. Rows keep
  their visual order until the job finishes; the final refresh then reapplies the exact database
  filter and sort. Changing or clearing the Library filter while work runs restores every visible
  running stage at once.

## The Library processing controls

When Full Auto finishes, check the track results in **Library**. If a track still needs a
decision, the panel shows **Attention**. A run can finish without applying any changes.
Check the reason beside each track before starting another run.

The controls to the right of **Inventory** and the track count put **Fingerprint**, **Identify**
and **Identify Album Art** before the two combined workflows:

- **Process to Approval (N)** runs the audit, fingerprinting, identification, normal research,
  deeper research when needed, and artwork discovery for the exact selected count, without writing
  any media. Deeper research is automatic, and approval belongs in Review.
- For **Full Auto Process (N)**, select songs in Library and choose **More > Find and identify >
  Full Auto Process**.

Fingerprinting and identification process up to three independent tracks at a time; Deep Research
and the final artwork stage use six lanes, and every request still passes through the shared
per-provider rate limits. Within each track, independent original-album catalogs overlap too.
Restart checkpoints advance only after each contiguous bounded batch, and every media write stays
ordered, which keeps cancellation, recovery and the transaction lineage deterministic.

Proposals made under an older original-album verification policy are rechecked automatically:
saved fast-path compilation albums and later release years are replaced instead of reused. The
proof also rejects a release credited to Various Artists when the provider's release-group record
omits its Compilation label. When the safe song-to-album fallback improves, artwork cache revisions
discard older empty results.

## What Full Auto needs

Select songs in Library and choose **More > Find and identify > Full Auto Process**.
Save any missing settings and return to **Preview selection**. Saving does not start a run.
Check the suggested **Recovery folder** and save your settings. You can also choose this
folder when you first set up BeatNeat. The desktop checks these settings before starting.

1. **Settings > Automation > Full Auto > Full Auto Process** (`full_auto_processing_enabled`).
2. **Settings > Identification and research > Online sources > Network privacy** (online lookup, `online_lookup_enabled`).
3. **Settings > Covers and art > Writing covers > Embedding** (`embed_artwork`).
4. A **Recovery folder** in **Settings > Backups and recovery > Backups and Undo** (`backup_directory`).

Full Auto leaves your backup choice alone. The desktop checks the selection in parts of
up to 256 songs. Before it starts, you see the estimated peak space for temporary copies,
the copies it expects to keep and how many conversions have a separate Undo. Covers found
later and songs that cannot be rebuilt exactly can need more copies. BeatNeat checks the
space before writing. You can raise the folder limits for this run if the drive has room.
Your saved limits stay the same.

In **Settings > Backups and recovery > Recovery space**, open **When recovery space runs out**.
The usual checks keep the offer above. Three other choices keep the limits
you set.

- **Pause until there is room** keeps the unwritten songs in the desktop queue and shows how
  much space you need and how much is free. Choose **Continue** after making room. BeatNeat
  checks the remaining songs again.
- **Open cleanup preview** also opens a list of older backups you can review on this computer.
  Nothing is removed automatically. You can close the preview without making changes.
- **Use the checked second folder** needs an existing **Second recovery folder** under
  **Advanced**. Choose one separate from your library and your usual recovery folder. Full Auto
  shows the second location before you confirm. Keep it available for Undo. If neither folder
  can hold the copies, the songs wait.

Other tools also stop when the copies would exceed your saved limits. Make room and preview
again. If you chose cleanup, review the copies in **Free recovery space**. Only Full Auto
keeps a queue of songs to continue.

Look for the second folder's name in the preview. Rename and Repair files, for example,
can check it and show you a new destination before you confirm. If the preview does not
name it, the tool needs room in the usual folder. This includes the desktop's separate
cover and local Apply previews. A write already in progress never switches folders.
Check Activity for a song that had already changed when the run stopped.

A new desktop run asks once after checking the selection. **Full Auto confirmation**
(`confirm_full_auto_processing`) controls the reminder when continuing a paused batch.
CLI, API and MCP calls always need the preview's confirmation ID.
Use `settings.update` to set `full_auto_recovery_response` to `current`, `pause`, `cleanup` or
`secondary`. Set `secondary_recovery_directory` on the computer doing the work. If
`library.full_auto.preview` reports too little space, you can use `maintenance.backups.preview`
to review older copies. Run the preview again for the unwritten songs after making room.

If a change could lose play history, the question gives the number of songs that will wait
for Review. For a local run without a conversion you can choose **Change anyway for this run**.
It starts off and leaves your saved preference alone.

When a local playlist names a song, Full Auto can write its tags and keep the name and folder.
It keeps the other selected names in that album folder too when they can safely stay in place.
Choosing to keep the file name in Review also keeps the folder together. Writing a cover,
BPM or key leaves the name alone without making that choice for you. Undoing the approval
or its write removes that reason to hold the folder.
If a tag you edited supplies part of the album folder name, Full Auto keeps the names
together to avoid splitting the album. An approved song with no changes counts as unchanged.
Use Review to move the song and update the playlist together.

When Full Auto can determine companion paths from current tags, approvals or saved research, the desktop
shows the exact lyrics and image paths for confirmation. Their verified backups stay available
for Undo.

If a lyrics file or picture appears, changes or needs a different destination during processing,
Full Auto leaves that song for you and continues with the others. The results show the proposed
paths. Select the song again, run Full Auto and confirm the paths in the new preview. If Navidrome
already read new tags before the move was held, those tags keep their own Undo.

When one album takes another's place, Full Auto moves the departing songs and
their cover first. If a different cover occupies the destination, or the source
has both `cover.jpg` and `cover.png`, the departing album waits. Songs that
would move in beside the stranded cover wait too. The preview tells you which
picture is in the way. A picture
beside songs of another album can also prompt a warning without stopping a move.
Check the preview even when adding just one song. If it brings its own
`cover.jpg` and the album already has a different one, Full Auto can update the song’s tags
where it is. The song and both covers stay in place. The plan explains why.

If the last songs follow a cover copied earlier, Full Auto checks that the two
pictures match byte for byte. The songs can move and both pictures stay where
they are. The preview names the picture that stays behind.

A cue sheet (`.cue`) tells a player which files to play. By default, Full Auto keeps the name
and folder of a song listed in a nearby cue sheet, also when the sheet lists it in another audio
format (`Song.wav` for `Song.mp3`). It also keeps the path if it cannot check the sheet. A sheet that names only a single long album file leaves the separate songs free to
move. Tags can still change in place. Full Auto never edits the sheet.

With [Save each song artist separately](review-and-apply.md#save-each-song-artist-separately)
on, Full Auto can update a collaboration’s artist list when it writes other tags. Check
Activity for the names. A personal list stays in place and the song can still go ahead.
With [Change older MP3 tags for the list](review-and-apply.md#change-older-mp3-tags-for-the-list)
on as well, an ID3v2.3 file that gets a list changes to ID3v2.4. Full Auto says so before it
starts and keeps the original of each such file.

Full Auto leaves the conductor, orchestra and soloist fields alone. Afterwards you can [preview missing conductors](scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
for songs where the fingerprint or the position on the release confirms the exact recording.

### How Full Auto chooses an album folder

If your folder pattern includes a year, edition or release type, Full Auto checks
the selected songs with the same album title and album artist together. It compares
only the release details your folders use. Without any of these parts, each song
follows the ordinary naming pattern. An unresolved song can stay behind.
Saved research and approved choices count, including songs whose tags already
match. Songs Full Auto finished earlier still count with the details it wrote.
Missing details do not count. Changing the selection order makes no
difference.

For example, two songs on *Coastlines* point to 1969 and one to 1987. The two
that agree can go ahead. Check the other song in Review. If the evidence is
tied or no choice has more than half the votes, check the disputed songs in Review.
A song that still needs identification keeps its own result.
The plan can also warn when two versions would share a folder. Planning saves
no approvals.

| What you see | What Full Auto does |
|---|---|
| One song is unresolved in the album’s own folder | Keeps the folder and cover in place. Other songs can still get new tags. |
| One song is unresolved in an Inbox folder, Downloads or another unrelated folder | Files the songs it identified and leaves the unresolved song there with its own result. |
| The album already has several folders | Can bring songs together in the folder holding most of them or at one shared destination. It avoids splitting the album further. |
| The album has its own folder outside your [Inbox folders](scanning-and-the-library.md#inbox) | Leaves it there when only the year, edition or release type would change the folder name, even when it updates tags. Check the suggested name and use **Rename** on the whole album to make that change. |

An incoming song can still move when its tags already match. Without research
of its own, a song keeps its path if its tags cannot confirm the year, edition
or release type in another song’s proposed folder. For example, after **Undo**
restores a song’s 1999 date, Full Auto explains why it stays out of *Coastlines
(1987)*. A change of album title or album artist can move an album together.
If you change your naming pattern, check the next plan for the new names.

If research first finds a year, edition or release type during a move, Full Auto
can use it right away when there are no companions. With a cover or lyrics to take
along, the whole album goes to the folder you confirmed. Songs get the new tags
and the result shows where **Rename** can move the album. If the album title or
album artist changes and a companion needs a different destination, run Full Auto
again to confirm the new paths.

### Moving other files with an album

When every track in an album folder is confirmed to go to one directory, the last track to leave
carries the shared folder images. Activity identifies that track. Use the Full Auto entry to undo the run.

With **Full Auto by hand may include Inbox folders** enabled, a cover can follow
a complete album out of an Inbox folder. Check the cover’s destination in the confirmation. If songs
from different albums share that folder, the cover stays there. When all the songs
would otherwise leave, the plan shows which song stays with the cover.

**Scans, logs and playlists** in an album's own folder follow its last track, and the empty folder
goes. In a folder that isn't clearly the album's own they stay. The confirmation lists the files first,
and the result says how many moved. See
[Scans, logs and playlists](review-and-apply.md#scans-logs-and-playlists).

A confirmed partial move can copy the front, back and disc images into one folder for the same
album. **Copy shared album images** in **Settings > Tags and names** controls this and defaults
to on. Undo the track that carried the copies to send them to recovery.

Turn on **Settings > Automation > Full Auto > Full Auto album move Undo** before the Full Auto preview
to record whole-album moves. After processing, select a track in a completed group and choose
**Undo album move** on the Full Auto page. The confirmation lists each track and
companion file going back. Full Auto verifies the original paths and backups before restoring
the group in reverse move order. This also works for confirmed album moves without shared images.
If a file changes during Undo, use Activity to check which tracks were restored and which still
have a per-track Undo.

Automation clients can submit the confirmed Undo as an operation run for progress and estimated
time left. Pause or Cancel waits for the current track. Continue uses the same confirmation and
checks the already restored tracks before starting the next one.

> [!IMPORTANT]
> **Undo Full Auto** works with either backup setting. **Full file backup** keeps every
> verified original. **Database history only** lets BeatNeat rebuild a song from its old tags
> and the unchanged audio. It keeps full copies for covers and changes it cannot restore
> that way. The separate **Undo album move** option needs full backups.

## Full Auto Process

**Full Auto Process (N)** is amber because it can write files, and it is off by default. Enable it
in **Settings > Automation > Full Auto** only when you want automatic best-artwork selection, approval and
verified Apply. If setup is incomplete, start Full Auto to see what is missing and open that setting.

The first line shows how many songs BeatNeat checked and wrote. It also lists songs left
unchanged, left out, failed or never checked. A song can have a saved change and a later
failure. Look under each reason for the songs it affects. **Open in Review** takes you to
the proposals for those songs. When all the tags match, choose **Show all 10 fields** to
compare them. **Details** shows the evidence.
Use **Previous songs** and **Next songs** to browse a long run. If only some songs from an
album moved, check the folder named in the result. Use **Continue** if paused, or **Undo**
to put the moved songs back. Check Activity after an interruption.

Use **Undo** in the closing message, on the Full Auto page or in Activity. Check the list and
confirm once. BeatNeat works backwards through the saved changes, including embedded covers,
tags, names and files moved with the song. If a song changed again, check the explanation
in the result. Other songs can still go back. After a stop or restart, open Activity to
find the run. Earlier versions' individual changes keep their own Undo. A conversion
or a separate run after Continue has its own history.

| Control | Effect |
|---|---|
| **Undo all** | Checks and restores the recorded changes in this run. |
| **Pause** | Takes effect at the next safe per-track boundary. |
| **Go back one song** | Revisits earlier completed decisions without changing a file. |
| **Undo selected** | While paused, restores that item's verified metadata, file name and artwork writes in reverse order. |
| **Undo album move** | After processing, previews the selected track's completed album group and asks once before restoring it. |
| **Continue** | Goes on with the remaining queue: the tracks a **Pause** left. With the confirmation prompt on, it asks you to confirm exactly those tracks again first. |
| **Cancel…** | Asks first. Keeps the completed transactions, with their Undo, leaves unstarted tracks unchanged and discards the rest of the queue. |

**A paused run survives a restart.** When this window runs Full Auto itself:

- A **Pause**, or closing BeatNeat, keeps the tracks left on disk, beside the library's
  database.
- At the next start the studio and the activity strip show the run paused ("2 of 5 tracks
  done"), and the studio's queue lists the tracks left.
- **Full Auto Process** then asks **Continue from N of M** or **Start over**.
- **Continue** shows the confirmation again for exactly the tracks left. Decline it and the run
  stays paused.
- **Cancel…** or **Start over** forgets the tracks left. Written tracks stay, with their Undo.

When Full Auto is running on the verified automation server, **Pause** waits for the active
track to finish. If tracks remain, the server keeps the run and the studio changes from
**Pausing** to **Paused**. You can then choose **Continue** to preview those tracks again
and confirm the changes. **Cancel…** on the paused run ends it and leaves
completed writes and Undo in Activity. Starting a new selection while a server run is paused asks
whether to end the paused run first (Start over).

**A run paused on the server comes back to the studio after a restart:**

- The studio and the activity strip show it paused on the background server ("2 of 5 tracks
  done"), and the queue lists the tracks left. Home's Running and next lists it too.
- **Continue** asks you to confirm the tracks left again (with the confirmation prompt on), then
  goes on with that same run.
- **Cancel…** asks first, then ends the run on the server.
- A run that is no longer paused there (finished, cancelled, continued from Home or another
  window) or a server that no longer holds the writer is forgotten, and the studio says why.

Audit and Export stay available during a run.

- **Naming.** Full Auto applies the saved Track Naming mode and template to every safely completed
  track, even when its tags and artwork already match, unless an API, MCP or CLI caller supplies a
  naming override. A saved **Keep current filename** decision is kept.
- **Identity without the release.** When the recording confidence is strong and the identity
  agrees with the file name (or the existing title and artist), Full Auto may accept those
  identity fields while keeping uncertain album, date, genre, composer, producer and publisher
  values unchanged, even when the release row otherwise asks for manual review. A file-name-only
  or other fallback candidate marked for mandatory human review is never approved automatically.
- **Plex.** With Plex in Automatic mode, every successfully processed track is reconciled with
  Plex, including one that needed no media write. A no-change row says Plex synchronized only
  after that track's final verification succeeds; otherwise it stays **No Changes** with the Plex
  attention shown.

Completed rows end in one of these states; only unexpected exceptions count as failed:

| State | Meaning |
|---|---|
| **Applied** | Written and verified. |
| **No Changes** | Nothing needed writing. |
| **Provider Retry Queued** | A temporary provider outage; one bounded deferred attempt follows while the completed evidence stays saved. |
| **Manual Release Review** | The release needs your decision. |
| **Source Recovery** | The source file needs recovery first. |
| **Recovery Capacity** | Not enough recovery space for the write. |
| **Unresolved After Complete Research** | Complete research found no supported answer. |

<details>
<summary>How Full Auto works through a batch</summary>

- **Preparation.** Full Auto checks known source-recovery conditions before the integrity,
  provider and repair-first Plex work, rechecks a completed preparation window for newly proven
  unreadable files, and caches negative as well as positive backup-history lookups. It prepares up
  to 48 exact tracks at a time, which keeps every provider lane full while reducing the initial and
  slow-tail barrier before ordered decisions can advance.
- **Lanes.** Fingerprint and Identify use three rolling lanes; independent Deep Research and
  artwork use six, under the same provider rate caps. When one lookup finishes, the next queued
  track starts at once instead of waiting for the slowest lookup of a fixed wave. The next window
  is prepared while the current one returns to the original selection order for verified writes.
- **Writes.** Metadata, file name and database commits stay serialized. One album cohort may
  reuse a single validated cover download while up to four independent files do their own guarded
  artwork staging and promotion, which improves provider and disk throughput without simultaneous
  database commits. Artwork preview and confirmed execution use the same immutable downloaded
  bytes after every cohort source identity is revalidated. Partial cohort results list the exact
  artwork-retry paths and never count a failed path as embedded.
- **Failure isolation.** After an unexpected exception in a preparation wave, each exact path gets
  at most one serialized isolation attempt; healthy paths are not fingerprinted and identified
  again through successive sub-cohorts.
- **Plex repair-first lane.** With automatic Plex synchronization on, an exact repair-first lane
  overlaps the read-only preparation. It runs in small chunks, in the same order as the writes and
  at most three at a time, and each track waits only for its own chunk before it is decided, so a
  track is never written while its own repair runs and tracks outside the lane never wait. Tracks
  already converged and unchanged do not repeat the final Plex update; tracks changed after their
  repair still get exact post-Apply verification.
- **Research shortcuts.** Deep Research skips title-only and other relaxed identity searches once
  the artist, title, file name, provider score, duration and an existing credible non-collection
  album all agree strongly, and spends the remaining budget on original-release chronology. Once
  one structured catalog proves an exact, dated, non-collection original album, redundant relaxed
  album cues are skipped while its genre and credit evidence is kept.
- **Artwork.** Unattended embedding requires artwork from the identified original release.
  Contextual artwork already stored in the folder or in Plex stays a manual Review option, and a
  compilation cover cannot win only because its rendition is larger. A folder, sibling or Plex
  cover that is the file's own embedded cover is not offered (after an album change, Plex shows
  the previous album's cover, still in the file, as the new album's poster), nor is a Plex poster
  of another album. The trusted-local shortcut requires a current structured canonical
  original-release candidate that agrees with the tags; agreement of the file name, folder and Plex
  without that release evidence never bypasses research.
- **Estimates.** The progress bar's estimate knows the phase and the outcome mix: it separates the
  remaining preparation from the observed costs of trusted-local, apply, deferred, no-change and
  source-recovery decisions, and accounts for the measured overlap of preparation and writes. The
  proof-batch script (`scripts/run_various_artists_batch.py`) expands each independently confirmed
  chunk estimate to the complete fixed batch and records processing, final verification and
  end-to-end time separately. Full
  Auto's result records the preparation, decision and write, and Plex durations separately.
- **Reuse.** An unchanged, source-bound integrity result of the current audit version is reused
  instead of reading the file again; a size or modification-time change forces a new audit.
  Artwork equivalence fingerprints are computed inside bounded workers instead of keeping decoded
  images for the whole batch, and unchanged local and remote fingerprints are reused. Recent
  command-line and app processes reuse non-secret Plex path identities for 30 days, but always
  refresh the live Plex metadata and revalidate the exact physical path before comparing or
  writing.
- **Plex discovery.** When a rename needs Plex discovery, automatic mode scans only the affected
  source and target folders and makes independent path-stable metadata updates while Plex scans.
  The two lanes report their own progress and are combined only after exact per-track
  verification. Selected-track discovery scans only the parent folders of unmatched tracks instead
  of the whole saved music root; an explicit folder synchronization uses exactly the selected root.
- **Completion.** Temporary provider retries stay in the durable non-blocking queue and never
  replay an already confirmed file transaction. Completion reads only indexed unique-path counts,
  not the detailed retry queue, before it returns control to you.

</details>

## How Full Auto writes partial evidence

- **Moderate evidence** (`full_auto_moderate_evidence`) decides what happens when the evidence
  proves some fields but not others.
  - *Write confident fields; keep uncertain ones* (default) writes, for example, a proven album
    while keeping a disputed date (an album change writes the year a catalog corroborates, or waits
    for Review), or a confirmed title and artist while keeping the whole release.
  - *Hold the whole track for Review* leaves uncertain releases for Review. Full Auto can
    still correct a verified title or artist on the current album.
  - *Skip the song and say why* leaves the song and cover untouched when just some fields
    are certain. The result explains the skip. Missing or conflicting matches still have
    their own reasons. A decision you made in Review comes first.
- **Kept album after an identity-only write** (`kept_release_follow_up`). When
  Full Auto writes only a confirmed title and artist and keeps the whole release, the approval is
  recorded as keeping the file's album, and research's album stays a proposal.
  - *Send its proposal back to Review* (default, recommended): right after the write, a proposal
    whose album the album-choice rules choose over the kept one (the file sits on a compilation, a
    later album, or a single the rules replace) appears in Review, and its **Why this proposal**
    area says why ("An earlier automatic approval wrote the file's old compilation album instead
    of this proposal."). Nothing is written until it is approved.
  - *List it in the audit only*: nothing goes back to Review by itself (see below).
- **Approvals that wrote other values than their proposal.** An older BeatNeat recorded such an
  approval as an approval of research's proposal, and the album never reached Review (for example
  Herman's Hermits "There's a Kind of Hush" on the Various Artists compilation "Heartbreakers, Vol.
  2").
  `review.approval_divergence.audit` (HTTP `POST /v1/review/approval-divergence/audit`, MCP
  `review_approval_divergence_audit`) lists the files whose newest approval wrote other values
  than its proposal, each with both values and a class: *genuine* (the file carries another album
  and the rules choose the proposal), *legitimate* (the written values are right by today's rules,
  such as an original soundtrack), *punctuation only*, *unclear* (a person decides), and manual
  approvals, which are your own values and are only counted.
  `review.approval_divergence.reopen.preview` and `.execute` send the genuine ones back to Review
  as proposals (nothing is written), and `.reopen.undo` takes them out of Review again while they
  wait there.
- **Track numbers on album change** (`album_change_track_numbers`) controls track and disc numbers
  when an approved change moves a track to another album: the new release's numbers, otherwise
  clear them (default); the new release's numbers, otherwise keep the old ones; or always keep them.
- **A single as the album.** Full Auto writes a single as the album only when research proved that
  no album carries the song (**Singles as albums**, `full_auto_single_album_proof`, on), and on its
  own only for singles up to **Single-only song, automatic until**
  (`full_auto_single_only_automatic_last_year`, 1966); later ones wait in Review.

## Tracks Full Auto leaves for Review

Under **Settings > Automation > Full Auto > Previously reviewed tags**, choose what happens
when new research differs from tags you approved in Review and wrote to a song.

- **Protect** keeps your approved tags. This is the default.
- **Suggest only** shows the differences in Full Auto and leaves the proposal in Review.
- **Allow automatic updates** lets a fresh proposal go through the usual checks in your
  next confirmed batch. You can undo the write in Activity.

Keep current, a value you entered, a saved date choice or a standing decision protects
the whole song from this option. An approval waiting to be written still stands. An undone
write needs a new decision. With **Protect** or **Suggest only**, undoing an automatic
update, a tag edit, a cover change or a rename leaves the song for Review. New research
cannot put the change back. The option does not start research or turn on Full Auto.
You can also open it from **Backups and recovery > Writes > Saved choices**.

Each of these is a setting (search Settings for its name), on by default unless noted:

| Setting | Key | What Full Auto does |
|---|---|---|
| **When a change would lose history in Jellyfin or Emby** | `full_auto_media_server_history` | **Ask me in Review** holds possible moves before research and checks Emby tag changes before approval. The summary tells you how many songs wait in Review. [What each server can lose](media-servers.md#before-a-song-moves-or-its-tags-change). |
| **When moving a song could break a cue sheet** | `full_auto_cue_sheets` | **Hold for Review** keeps the song in place. **Move anyway** can leave the player unable to find it. This choice stays on this computer. |
| **Unreliable file header** | `full_auto_unreliable_header_duration` | Leaves for Review a track whose file header claims another length than its audio. |
| **Placeholder titles** | `full_auto_placeholder_title` | Leaves for Review a proposal matched only on a placeholder title such as "Track01". |
| **Catalog album the fingerprint disputes** | `full_auto_fingerprint_disagrees_release` | Does not take its catalog route for a proposal the file's fingerprint does not name; the confident title and artist may still be written. |
| **Damaged or joined file (length mismatch)** | `duration_mismatch_hold` | Holds a file whose decoded audio runs much longer than its header says (see [Scanning and the library](scanning-and-the-library.md)). |
| **Compilation albums** | `full_auto_hold_compilation_albums` | Never writes or keeps a chart, promo or DJ compilation (Promo Only, Now That's What I Call..., Billboard, Top of the Pops, Jukebox Hits, Dance Mix USA, ...) as a track's album on its own, nor leaves such a series' generic sleeve on a track whose album changes; those tracks wait in Review. |
| **Singles as albums** | `full_auto_single_album_proof` | Writes a single as the album only when research proved no album carries the song. |
| **Various Artists originals** | `full_auto_verify_va_originals` | Closes a soundtrack or compilation that was the song's first release as "Verified correct as is" when its tags already name the release, even when they differ only in punctuation look-alikes, quotes, case or "Vol."/"Volume", or by one day in the date. |

A file name of several parts that names neither the proposal's act nor its song (a comedy clip's
name on a file tagged as a soul singer) counts as another act's recording.

**Decisions you can choose.** A track whose reviewer decision no longer fits takes Full Auto's
ordinary route, and the decision is reported as stale. Each setting's tooltip explains what it
decides, every option and the default:

- **Stale decisions** (`reviewer_decision_stale_route`): *Take the ordinary route* (default),
  *Take the ordinary route and flag it*, or *Hold the track*.
- **Pending decisions** (`reviewer_decision_pending_attention`, off): list a decision research has
  not caught up with.
- **Live and remix sources** (`full_auto_keep_live_remix_sources`) and **Album folder size**
  (`full_auto_album_folder_min_tracks`, 3 tracks) decide which held tracks Full Auto closes as they
  are.
- **Settings > Plex and media servers > Sync > Album containers a sync split** (`plex_merge_sync_album_splits`, on)
  decides whether a Plex sync merges the parts of a split album. Full Auto merges an album that Plex
  split inside one folder. It holds an album whose files are in different folders, and Activity names
  it: merge it in **Tools > Plex and players > Duplicate albums**.

## Reviewed covers in Full Auto

Full Auto embeds covers from its fixed catalog allowlist. A cover a reviewer chose wins over its own
choice:

- **Where a reviewed choice comes from.** An automation client passes `artwork_choices` (from an
  artwork pre-review) through the CLI, HTTP API or MCP. The desktop Full Auto action has no artwork
  review step of its own; it takes each track's cover decision (**Settings > Automation > Full Auto > Cover decisions**, `reviewer_decision_covers_in_full_auto`, on) as its artwork choice.
- **Which reviewed covers are embedded.** A cover chosen in an artwork pre-review is embedded when
  the track's own pre-review offered it, even after its previews are no longer held, or when the
  pre-review of another track of the same album in the batch offered it. A cover that none of them,
  a fresh search or its reviewed address offers is not embedded, and the track's warning lists every
  search that was checked.
- **Web covers.** **Settings > Covers and art > Writing covers > Web fallback policy** (`allow_web_artwork_in_full_auto`,
  off by default): with it on, Full Auto also embeds a Brave web-search cover that was chosen for
  the track in an artwork review (or decided for it as a cover decision). It never embeds an
  unreviewed web, local-folder or Plex cover. Manual Review is unaffected.
- **A kept album with a wrong cover.** A cover chosen in `artwork_choices` is embedded even when the
  track keeps its album and already has a cover, so it replaces a wrong cover (such as a
  compilation's sleeve) on a file whose album is already right. Without a choice, Full Auto never
  replaces the cover of a kept album, and `{"keep_current": true}` keeps the cover.
- **No needless write.** A chosen cover that is already the file's cover byte for byte is not
  written again.
- **Albums proved through an Apple collection.** Your chosen cover is embedded also for an album
  Deep Research proved through an Apple collection (an `independent-original-album` proposal), where
  discovery itself offers only that collection's cover.

**Keeping and fetching the reviewed image.**

- **Reviewed covers: keep the bytes** (`full_auto_reviewed_cover_store`, on): Full Auto's preview
  downloads and checks the covers you chose by address and SHA-256 and keeps their bytes in the
  application's data folder, so a later download failure, or a server that serves other bytes,
  still embeds the cover you looked at. When the choice names the viewed image's `perceptual_hash`,
  a fresh download of the same picture is accepted.
- **Reviewed covers: resolution** (`full_auto_reviewed_cover_resolution`, *From the stored copy*):
  a pinned cover is written from the copy the plan already fetched and stored.
- When a chosen cover's download does not match its reviewed SHA-256, it is downloaded once more
  past the image cache; only a match is embedded.
- **Reviewed covers: Cover Art Archive rendition** (`reviewed_cover_caa_rendition_fallback`, *Try
  the image's other renditions*): a pinned Cover Art Archive rendition that fails (HTTP 404 or 500)
  is replaced with the same image's original or another size of the same picture, the reviewed
  thumbnail first. *Only the pinned address* leaves it for a cover retry.
- **Reviewed covers: re-encoded image** (`reviewed_cover_reencoded_pin`, *Accept the same
  picture*): a pinned cover its provider now serves in other bytes is embedded when it is the same
  picture (same size, nearly identical pixels). *Only the reviewed bytes* embeds nothing else.
- **Reviewed covers: Discogs full size** (`reviewed_cover_discogs_full_size`, on): a Discogs
  thumbnail (the 150-pixel `uri150` image) is replaced by the full image of the same Discogs picture
  when an artwork discovery offered it. `artwork.discover` names for every candidate the image to
  pin (`pin_target`, the full-size image) and says when the preview you looked at is only a
  thumbnail (`preview_is_thumbnail`).

**Covers that are too small.** **Reviewed covers: preferred minimum size**
(`reviewed_cover_min_pixels`, 300 pixels on the short side; 0 means no minimum) is measured after
the writer took the largest rendition of the same image. Below it, **Reviewed covers: below the
preferred size** (`reviewed_cover_below_minimum`) decides:

- *Allow it when nothing larger exists* (default): the cover is embedded when no larger acceptable
  front was offered, or when the pin says `allow_small`; it is marked as below the preferred size
  for a later upgrade.
- *Refuse it*: the item says the reviewed cover is too small and needs attention, and the file
  keeps its cover.
- *Always allow it*: the cover is always embedded.

**Held tracks and tracks without a candidate.**

- **Held tracks' covers** (`full_auto_reviewed_cover_on_held_tracks`, on). When Full Auto holds a
  track (your decision stands, it is closed as "Verified correct as is", the provider will be
  retried, ...) and a cover was chosen for it, that cover is embedded on its own, exactly like Embed
  with scope exact: the tags, name and album stay and the track stays held. The summary counts these
  tracks ("2 held tracks got their reviewed cover"). It never happens for a damaged or changed file,
  a file the writer would refuse, a full recovery location, or a track whose release Full Auto kept
  whole.
- **Covers without a candidate** (`full_auto_cover_only_without_candidate`, on). A track whose tags
  are already right, a values row, or a track research found nothing for has no Review candidate,
  so Embed cannot write its cover. `artwork.cover_only.preview` and `.execute` (HTTP API, MCP, the
  terminal, or [Library > More > Check and repair files > Write a cover…](review-and-apply.md#cover-only-0771)) write a reviewed cover to such a track: a
  chosen image file or address, the SHA-256 of a cover Full Auto kept, or an image a search offered.
  Only the cover is written, with a backup and Undo, and the tags never change. Full Auto does the
  same for a held track without a candidate.
- To look at a generated text cover, run `artwork.generated.render` with its `mp3gen:` address and
  an `output_path`.

## When a reviewed cover cannot be embedded

When a chosen cover is not embedded (the track kept its release fields, the image is no longer
offered or changed, the provider is not allowed, the download failed, or the track was held and
**Held tracks' covers** is off or the track is excluded), the track needs attention, its warning
says why, and the summary counts it.

A reviewed cover that cannot be fetched does not hold up the album. Settings > Covers and art > Covers chosen in Review >
**Reviewed covers: retry alone** (`full_auto_reviewed_cover_retry`) decides:

- **On** (default): Full Auto writes the approved album and tags anyway and lists the cover for a
  retry of its own. Run `artwork.cover_retries.preview` and `.execute` later
  to embed it; only the cover is written, with a backup and Undo. **Reviewed covers: verify each
  retry** (`cover_retry_verification`) checks each retried cover.
- **Off**: the album change waits for its cover. Full Auto writes only the confident title and
  artist (or, for an approval you made, nothing at all) and tries the album again on a later pass.
  The track needs attention, the summary says "album change(s) deferred, cover unavailable (not
  written)", and the item lists the approved values that were not written (`proposed.not_written`),
  so an "applied" track never hides a kept compilation album. Your own approval waits in Review; it
  is never closed as "Verified correct as is".

## Store graphics and old covers

**Store graphics of pre-1970 singles** (Settings > Covers and art > Discogs singles, `full_auto_store_graphic_cover`) decides
what happens when the best cover Full Auto finds for a single, an EP or a release before 1970 is a
store's modern graphic rather than the release's sleeve or label:

| Choice | Effect |
|---|---|
| Keep the current cover (default) | The file keeps its current cover; a file without a cover gets the graphic. |
| Never embed the store graphic | The graphic is never written. |
| Embed the store graphic | The graphic is written. |
| Hold the whole track for review | Nothing is written: no tags, no name, no cover, no Plex step (see below). |
| Write the tags, hold the cover for review | The tags are written and only the cover waits. |

With **Hold the whole track for review**, Full Auto decides before it approves the track, so the
track stays in Review unapproved. The Full Auto queue shows it as **Cover Held**; it needs
attention, is listed for an artwork retry and names the values it would have written. Choose a cover
for it (the Review gallery, a cover decision or **Write a cover**) and the next Full Auto pass
writes the track with your cover; or approve and apply it in Review yourself.

Your own approval of a held track is kept. A hold saved by an older version of the setting, or in an
older settings profile, holds the whole track.

**Old cover after an album change** (`full_auto_store_graphic_album_change`). When Full Auto writes
an album change but the file keeps its previous album's cover because of the store-graphic setting
(the current cover kept instead of a store graphic, or the cover held), the track needs attention
and is listed for an artwork retry, like every other album change that keeps an old cover; Plex
would otherwise show the compilation's cover for the single. Flag it (default) or report it in the
warning only. A cover you wrote yourself is never flagged.

**A compilation's sleeve as folder art** (Settings > Covers and art > Covers chosen in Review > **Compilation sleeves as folder
art**, `full_auto_quarantine_compilation_folder_art`, on). When Full Auto moves a folder's tracks
off a compilation to their own albums, the folder's `Folder.jpg` or `AlbumArt` images that show none
of the folder's albums are the compilation's sleeve, which Plex showed as every album's poster. They
are moved to the Recovery folder (**Tools > Covers, names and genres > Folder artwork** restores them) and
the posters are checked again. Full Auto also checks the album posters a second time, one delay
later: **Settings > Plex and media servers > Sync > Check posters twice** (`plex_second_poster_recheck`, on).

## Source recovery review

For a bounded recovery audit that writes nothing, API, MCP and terminal clients can call
`library.source_recovery.review` with up to 1,000 exact inventory paths. The result separates
healthy sources, still-exact application backups, and sources that need an external known-good
copy. It restores nothing automatically.

- A file that changed after it was scanned (for example, retagged by another program) is not
  called unreadable: Process To Approval and Full Auto scan it again first, as **Scan** of that
  file would, and the review reports it as stale. While one of its writes still needs recovery
  attention it is left for Activity instead.
- A readable track that fpcalc cannot fingerprint (an *unavailable* fingerprint row and a failed
  fingerprint) is not set aside as Source Recovery Required when you approved it by hand in
  Review: its manual approval is written like any other, provided nothing else about the source is
  unhealthy. An automatic or Full Auto approval of such a track still stops.

## Rehearsal and failure isolation

- **Settings > Backups and recovery > Writes > Rehearse tag writes** (`rehearse_tag_writes`, on). The previews of Library >
  Credits, Library > More > Tags and names > Release IDs… and Artist Names try each MP3/MP2 tag write in memory first and
  refuse a file whose write would fail, instead of finding out during the write. So do **Apply**
  (the status reads *Apply refused: the write would fail*, with the reason, before you are asked to
  confirm) and **Full Auto** (such a track shows **Write Refused** and nothing of it is written).
- **Settings > Backups and recovery > Writes > Isolate a refused class** (`isolate_failure_class`, on). When one file of a
  confirmed batch is refused because a value cannot be written exactly, every other file with the
  same planned value is left out with it, so the remaining files are still written.
- Confirmed batches (Release IDs, Credits, Artist names, Copied comments) check each file without
  reading the whole transaction history, and their previews read several files at once, so they
  stay fast on a network share. Nothing is checked less.

## Running two batches and the queue

- One **Process To Approval** batch and one **Full Auto Process** batch may run at the same time
  when their snapshotted path sets are disjoint. An overlap is explained and refused before work
  starts.
- The shared Cancel control asks both batches to stop at safe per-track boundaries; completed
  evidence and verified transactions stay saved. Cancel also clears waiting read and research
  batches.
- Scans never run in parallel with them, and neither do two media-writing batches.
- While Process To Approval runs, select another disjoint group and choose **Queue Process To
  Approval (N)**: up to eight exact selections wait in order and start automatically. The compact
  **Active / Queued** indicator keeps the lanes visible without taking table space.

## Large writes in planned batches

Full Auto, the duplicates removal and the managed-recovery restore take any number of files and plan
their own batches:

```mermaid
flowchart LR
  A["Preview the plan"] --> B["Batches, each previewed;<br/>an album never split"]
  B --> C["Execute with the preview's<br/>batches and confirmation"]
  C --> D{"Files changed<br/>since the plan?"}
  D -->|yes| E["That batch is skipped;<br/>the others run"]
  D -->|no| F["Batch written"]
```

1. Preview: **`library.full_auto.batches.preview`**, **`library.duplicates.remove.batches.preview`**
   or **`library.recovery.restore.preview`**.
2. Execute: the matching `.execute` with the preview's batches and confirmation.

- An album is never split between batches, nor the copies of one recording. Each batch is previewed
  when the plan is made, and a batch whose files changed since is skipped while the others run.
- A file refused for the same reason as last time (the writer refuses it, a duplicate group lacks
  proof, a restore's original path is taken) is skipped and listed until it changes;
  `retry_refused` takes it in again.
- A whole duplicates removal or Library Delete run is restored by its run id in one call, an album
  is restored whole when you name one of its copies, and the restored files are re-synchronized with
  Plex.

| Setting (Settings > Automation; the restore rows are in Backups and recovery > Restores) | Key | Default |
|---|---|---|
| **Full Auto batch** | `full_auto_batch_size` | 128 tracks (1-256) |
| **Full Auto Plex tail** | `full_auto_plex_tail` | Write the next batch meanwhile (when the batches share no folder; one tail at a time), or one batch after the other |
| **Duplicates batch groups** | `duplicates_batch_max_groups` | 256 groups |
| **Duplicates batch files** | `duplicates_batch_max_files` | 1,024 files |
| **Duplicates: larger than a batch** | `duplicates_batch_oversized` | Split it along whole albums |
| **Duplicates: groups across batches** | `duplicates_batch_split_groups` | Refuse it and hold its files |
| **Restore batch** | `recovery_restore_batch_size` | 256 files |
| **Restore whole albums** | `recovery_restore_whole_albums` | On |
| **Restore: Plex re-sync** | `recovery_restore_plex_sync` | On |
| **Skip standing refusals** | `batch_skip_standing_refusals` | On |
| **Refusal memory** | `batch_refusal_memory_days` | 30 days |
| **Failed batch** | `batch_failure_policy` | Pause the run after a failed batch |
| **Failed files before a pause** | `batch_failure_limit` | 3, only when you choose a file limit |

In **Settings → Automation → Batches and runs → Advanced**, keep the current batch
choice or select **Stop at the first failed file**, **Skip isolated failures** or
**Pause at the failure limit**. You can also open these settings from **Writes**.
They apply to planned Full Auto, duplicate removal, restore, Plex re-sync and
Various Artists repair. With a file choice, Plex handles one song at a time.

Each file that fails counts once, even across batches. A successful file does
not reset the count. Skipped files failed a check before writing. Files that
BeatNeat never reached are counted separately. Losing permission to write,
running out of space or being unable to verify a backup always stops the work.

Choose **Continue** on a paused run to start a new count. Full Auto leaves finished
songs alone and retries busy songs along with those it had yet to check. It names
files that changed or could not be read. Preview those songs again. If a shared
folder plan or your settings changed, preview the remaining songs again too.
Restore needs a new preview.

## More files than one batch holds

When the files you name for a duplicates plan link so many albums that they cannot go in one batch
(more than 1,024 files or 256 duplicate groups; chart collections kept in two folders, and mixed
folders of loose songs, can link hundreds of albums), the plan splits them along whole albums into
batches of their own instead of leaving them out:

- No album is split, and one album's copies (an album and its backup copy) stay together.
- The preview says so first, in an attention note: how many files and groups were split into how
  many batches.
- A duplicate group whose albums land in different batches is, by default, left alone for this run
  with its files held (their albums are kept whole). **Duplicates: groups across batches** set to
  *Let each batch decide the copies it holds* (or `split_groups: plan_parts` for one plan) lets each
  batch remove the copies it can decide on its own, always in favour of a copy kept in the same
  batch.
- The summary counts the held files and the albums holding one, so you can see what waits.
- **Duplicates: larger than a batch** set to *Leave it out (report it as oversized)* reports such
  files as oversized instead of planning them.

## The recovery limit

Verified backups and the copies a duplicates removal moves to recovery count against the recovery
limit on **Settings > Backups and recovery > Recovery space**: **Recovery capacity limit** (`recovery_limit_mode`, files and disk
space), **Maximum recovery space** (`recovery_max_bytes`, 5 GiB), **Maximum recovery files**
(`recovery_max_file_count`, 3,000) and **Low disk warning** (`recovery_min_free_percent`, 5 %).

**The proposed limit.** **Settings > Backups and recovery > Recovery space > Proposed limit** shows a recovery limit sized to the
volume that holds the backup directory, for example *Proposed: 4,500 GiB (based on 9.1 TiB free on
D:, keeping 5% free)*.

- It is the recovery folder's size plus a share (**Proposal share of free space**,
  `recovery_limit_proposal_share_percent`, 50 % by default, at most 90 %) of the free space beyond
  the **Low disk warning** reserve, rounded down, so it never takes all the free space. On a volume
  with no room beyond the reserve, it is the folder's current size.
- **Use Proposed** puts it into **Maximum recovery space** (and **Maximum recovery files**).
- Saving a larger limit asks first (**Keep This Limit**, **Use Proposed**, **Cancel**), with a
  stronger warning when the volume could not even hold it.
- **Recovery limit sizing** (`recovery_limit_sizing`): *Manual* (default) applies the saved limits;
  *Follow the proposal* makes every write use the proposal of the moment instead of your value.

**Before and during a planned run.**

- The duplicates and Full Auto plans add `recovery_forecast`: each batch's recovery need (the copies
  it moves to recovery, or one backup per Full Auto track) judged in order against the recovery
  limit, and a headline such as *8 batches would exceed the recovery limit (need 74.0 GiB more;
  proposed limit 4,400 GiB)*. Raise the limit (or let it follow the proposal) before you run.
- A write refused at the limit says how much it needed, the limit and the proposed limit.
- If a batch is refused at the limit anyway, the batches after it that no longer fit are reported
  *not attempted* instead of each measuring the recovery folder again. Preview the same files again
  after raising the limit (no `retry_refused` needed).

## Plan a tranche, then run it

The automation server can run a reviewed plan for many tracks as one resumable job:

1. **Plan.** `beatneat automation call library.full_auto.plan` lists for each track what Full
   Auto would do (tier, route, the fields it writes and keeps, the hold reason, the candidate and
   the cover) without writing anything.
2. **Review the plan** and keep the decisions document.
3. **Run it.** `library.tranche.preview`, then `library.tranche.execute`, best as a background job:
   - a pilot first, checked at a gate;
   - then the rest in the planned Full Auto batches (an album is never split; the batch size is
     **Settings > Automation > Full Auto > Full Auto batch**);
   - the Plex check, the deferred items finished, every untouched file hash-checked;
   - one receipt (`library.tranche.get`). Every step's receipt shows where its time went, each
     batch's Plex sub-phases and the waits for provider rate limits.

Each job keeps the setting values it started with. The tranche settings are on **Settings > Automation > Batches and runs**:

| Setting | Key | Default | What it decides |
|---|---|---|---|
| **Tranche pilot** | `tranche_pilot_size` | 40 tracks (0: no pilot and no gate) | How many items the pilot writes and checks first. |
| **Tranche gate failures** | `tranche_gate_max_failures` | 0 (any failure stops) | How many failed pilot tracks the gate allows. |
| **Tranche gate counts** | `tranche_gate_counts` | Only write failures | Which pilot problems count toward the gate (cover attention and outages are listed apart); or every problem. |
| **Tranche pilot after the gate** | `tranche_pilot_auto_continue` | Always pause for the visual check | Whether a passing pilot pauses for your visual check or goes on when it has no attention item. |
| **Tranche Plex outage** | `tranche_plex_outage` | Pause and resume when Plex answers | Plex not answering at the job's Plex step pauses the job until Plex answers; or the step fails. |
| **Tranche post-write audits** | `tranche_post_write_audits` | Report them in the receipt | The Plex step reports spelling splits, contradicting approved copies and placeholders of what the job wrote, with follow-up previews; nothing is written. |
| **Tranche retry round** | `tranche_retry_round` | Retry them once | The finish step plans once more the rows that failed or were refused for a transient reason. |
| **Tranche source checks** | `tranche_source_checks` | Check them during the freeze | Files never integrity-audited or fingerprinted are checked during the job's freeze; or refused at the write. |
| **Damaged sources in the receipt** | `tranche_damaged_source_report` | With replacement copies | The receipt lists each damaged source with its ranked replacement copies and a duplicates preview; or the damaged files only. |
| **Taken file names** | `tranche_filename_collisions` | Keep each tool's usual choice | You can also skip a rename, number the new name, compare duplicates or ask before numbering. With Ask, Full Auto leaves the rename for [Review or Rename](review-and-apply.md#long-names-and-taken-names). |
| **Two approvals seconds apart** | `approval_conflict_seconds` | 5 s | A second approval of one file with other values within this many seconds is flagged as a conflicting approval. |
| **Tranche Plex re-checks** | `tranche_plex_rechecks` | In the job's Plex step | When the delayed Plex re-checks run (see [Plex](plex.md)). |

**See also:** [Full Auto: evidence, routes and gates](../business-logic/safety-gates.md#full-auto-evidence-routes-and-gates) · [Full Auto, batches and runs](../data-safety/full-auto-batches-and-runs.md) · [Using BeatNeat with AI](../ai-and-cli-examples.md)

**[User guide](../user-guide.md)** · Previous: [Review and apply](review-and-apply.md) · Next: [Duplicates](duplicates.md)
