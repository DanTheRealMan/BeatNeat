# Tools

**[User guide](../user-guide.md)** · Previous: [Activity, Undo and recovery](activity-undo-and-recovery.md) · Next: [Plex](plex.md)

**Tools** (`Ctrl+5`) gathers the maintenance tools that used to sit in menus, dialogs and the Plex
buttons of Library, in one workspace. Every tool audits first and writes nothing until you apply.
A tool that changes files uses [five steps](#the-five-steps). A tool that only reads uses
[three](#the-three-steps-of-tools-that-only-read).

When a running job holds an action, its tooltip or status message names the job. A read-only
window names the process that holds writing. If the local server has not answered, choose
**Check the server**. When it answers, you can choose
[Take over writing…](automation-server.md#taking-over-writing-from-the-server).

## Library check-up

**Library check-up** shows the tools that found something, largest counts first. The header
gives the last run's track count and elapsed time, plus files the inventory recorded as added,
changed or removed since that run. **Review** opens the relevant tool. If the inventory changed
after an audit, **Stale** and its date identify the old result. Use **Check now** to refresh it.

**Also found** holds additional findings. The check marks under **All clear** mark saved checks
with no findings. Once the first results appear, tools with no results, disabled tools and
measurements such as Audio leveling, BPM and key and Mood appear under **Not in the check-up**.
Saved full-decode results can appear among findings. The ordinary check-up never decodes audio.

**Small covers** counts albums whose artwork measures below the size threshold.
**Missing covers** counts tracks with no embedded cover. Choose **Show tracks** to open those
tracks in Library, select the ones you want and choose **Write a cover**. A separate note
counts tracks whose tags have yet to be read.

The ordinary check-up reads indexed facts and previous audit outcomes. It starts in the
background on first opening Tools and refreshes after scans when the desktop is idle. It
never opens music, reads backup folders or calls Plex. **Check again** uses the same read-only
checks. In **Settings > Appearance > Appearance > Library check-up** choose **Never
automatically** to run it only on request.

**Scheduled deep check-up** is off by default. Choose a Sunday hour in the same Settings
section to let the automation server read cover facts, decode unverified tracks, compare
configured mirror backups, audit written tags, format mismatches, artist names and folder
artwork, and check configured Plex artist items and duplicate albums. The server saves audit
results without changing media or Plex. Use **Pause**, **Continue** and **Cancel** from
Activity.
Continue retains completed audits, matching mirror checkpoints, stable written-tag pages and
saved per-file cover and decode results.

When the desktop holds the writer lease, **Deep check due** and **Check now** let you start the
scheduled job from Tools. The first scheduled slot is due during its two-hour window. Opening
the desktop after that window waits for the next slot. The slot is marked handled once the job
is accepted, so the automation server can pick up the next scheduled slot if it takes over.

When the newest accuracy report says the confidence model fell behind, the check-up's first
finding is **Confidence model**. It shows how often confident proposals were right, and **Preview
refit** opens the refit preview. Nothing changes until you apply the refit. The finding leaves
when a refit is applied, or when a later report keeps up with the target. See
[The accuracy report](the-desktop-app.md#the-accuracy-report).

The Duplicates link sits under the Library check-up, above **All tools**. Expand **All tools**
to see the full list. **Ctrl+K** searches by name
or what a tool does. The workspace menu shows Duplicates when groups or past removals need
decisions. Set **Show Duplicates in the menu** to **Always** to keep it visible.

View the saved overview with `beatneat automation call library.checkup.summary`.
Automation clients can submit `library.checkup.run` as a job and pass `deep: true`
for the deeper audits.

## The tool list

**All tools** is grouped by purpose. Each tool has its name, one line of what it does, a state badge
and **Open**:

| Group | Tools |
|---|---|
| **Plex** | [Plex playlists](plex.md#rule-based-plex-playlists), [Plex music sidecars](plex.md#plex-music-sidecars), Other media servers, Kodi library, Kodi album covers, Kodi playlists, JRiver playlists. After Plex setup, this group also shows [Sync to Plex](plex.md#connect-to-plex), [Plex artist items](plex.md#plex-artist-items), [Duplicate albums](plex.md#duplicate-albums-under-one-artist) and [Plex playlist repeats](plex.md#repeated-tracks-in-plex-playlists). |
| **Tags and names** | Artist names, Release IDs, Credits, Comment frames, Genres, Research, Missing albums, Approvals put back by a failed Apply, Check matched tracks against MusicBrainz, Folder artwork, Write a cover, Read cover facts. |
| **Audio files** | Fingerprint look-alikes, Integrity audit, Check files again, Files that changed by themselves, Full decode check, Audio leveling, Trim song starts and ends, BPM and key, Mood, Repair final frames, Repair MP3 duration headers, Repair FLAC files, Repair MP4 containers, Format conversion, Files named as another format, Compare with backup copies. |

**Read cover facts** and **Full decode check** show the scope, read progress and results on
the Tools page. The Integrity audit also has three steps and checks up to 256 selected tracks.
A running cover read or decode continues when you return to Library or Home. Pause, Continue
and Cancel remain available when you reopen the tool. In the Full decode check results, **Replace
from backup…** opens its own exact preview and confirmation for the selected damaged files.

Search for **Loudness tags** to open **Audio leveling** with **Tags only** selected. Search for
**Sync a folder to Plex** to find **Sync to Plex**. Choose selected tracks or folders in Scan
Scope, compare with Plex, and review the file and Plex values. **Synchronize Plex…** asks for
confirmation and then verifies the updates. Its last step shows what Plex accepted or still needs
attention. The earlier Library shortcuts still open their original workflows.

Sync to Plex:

- opens on the selected Library tracks. With none selected, **Compare** waits until you select
  tracks; the folders in Scan Scope are a choice of their own.
- compares only the selection its page shows. When you change the Library selection after
  opening it, **Compare** shows the new count first and compares when you click it again.
- also compares in a read-only window. **Synchronize Plex…** then asks whether to switch the
  window to writing.
- also lists what the sync does besides the tag differences: an album Plex shows as several
  (**Split album**, merged unless **Settings > Plex and media servers > Sync > Album containers a
  sync split** is off) and a track Plex lists under another
  artist (**Plex artist**, which the sync checks and repairs when it safely can).
- turns **Synchronize Plex…** off only when the sync would change nothing: no difference, no
  split album, no other Plex artist and no track to add.

**Plex music sidecars** opens on Review when one scanned track is selected. An identical
sidecar is already up to date. For other results, review the fields and destination, then preview
the exact XML before writing. Enable
replacement explicitly when the destination is occupied. Undo is available in the tool and Activity.

**Other media servers** reviews recent verified writes, one exact receipt from Activity, or recent
changes inside a folder. **Mapped recent writes** shows only receipts covered by a server mapping.
Audit and Preview read receipts and saved replies locally. **Refresh servers** sends the reviewed
requests and reports which servers accepted them. Music files stay as they are.

**Duplicates > More > Fingerprint look-alikes** opens the Tools page with **Back to Duplicates**.
Choose **Open Duplicates** in Tools or the Library's **More** menu to see the groups and patterns.

Right-click a result whose row is a file (Release IDs, Credits, Comment frames) to play it, open
its folder, show it in Library or Review or copy its path; a duplicate group's row offers its
copies; a row with other values offers them as "Use “…”" (see [Right-click
menus](the-desktop-app.md#right-click-menus)). Plex artist items list Plex items, not files, so
their rows have no track menu.

A badge says where a tool stands, in the words and colours of the state badges: **Never run**
(neutral), **4 to fix** (indigo: the last audit found something), **OK · 1 week ago** (green),
**1 damaged** (red outline), **In sync · 2 h ago** for the last Plex sync, **Last repair**,
**Last merge** or **Last conversion** and when. A five-step tool's badge follows its last audit
from Tools.

For **Format conversion**, **Last run** gives the date of the latest completed run. Open
**Operation runs** to see which files it converted or left out. A more recent FLAC preset
result shows its own status, including a failure or Undo. **Uses selected tracks** means
you start by selecting tracks in Library. For **Audio leveling** and **BPM and key**, check
**Operation runs** for progress when the badge says **No saved result**.

## Genres

**Genres** (Tools > Tags and names) repairs genres that are junk, missing or spelled in more than
one way, following the genre settings (Settings > Tags and names > Genres).

- **What counts.** A junk genre (Settings > Tags and names > Genres > **Junk genres**: BadMusic,
  Other, Unknown, genre, default, Miscellaneous and similar placeholders, also in brackets as in
  `<Unknown>`, plus garbled text) counts
  as no genre everywhere: Review shows no genre, and no proposal, approval or tool write carries it
  (duplicates, written twins, your own values, artist names, credits, release IDs, deep research,
  Full Auto, tranches). Typing a junk genre as a value is refused. Each genre takes its most common
  spelling ("Rock" for "ROCK" and "rock"), and **Genre merges** gives one name to synonyms ("Rock/Pop"
  and "Pop/Rock" become "Pop Rock", "General Rock" and "Rock Music" become "Rock"); content labels
  such as Sound Effects and Audio Test never change.
- **Audit** reads every track's genre and its sources. The counts say how
  many tracks have a junk genre, no genre, a minority spelling, a merged name, several genres in one
  value, a descriptor (Live Performance, Ballad, ... and decades such as 80's or 1970s) or a Holiday whose holiday is clear from the
  album or title, and where each real genre comes from: **MusicBrainz** (the genre of the
  identified recording or release; the row names the release), the **earliest backup** (the tags
  recorded from the file's first backup) or a **mirror copy** (Genre repair: mirror folders), in the
  order of **Genre repair: sources**. **No source** tracks are left alone. The table lists the file,
  its current and proposed genre, the source and the evidence; **Show** filters it by reason and
  source. The line under the counts says how much space the backups need in the recovery folder.
- **Audit genre order** shows where the track's existing genres could be ordered more specifically.
  Set **Genre order** to **More specific genres first** under **Settings > Tags and names > Genres**
  to run the audit; until then the button is unavailable and says so. It uses MusicBrainz's subgenre relationships and keeps the track's full genre
  list. Tracks whose full list has yet to be read count toward **Read every genre**. Review the
  current order, suggested order and evidence in the table. **Preview** checks the complete list
  in each selected file. **Apply** writes the confirmed order in place and keeps a verified backup
  for Undo.
- **Several genres.** Under **Genres per track: Several genres when they fit** (the default), a
  value naming several genres, a descriptor with its style and a Holiday with its holiday need
  several genre values. Until multi-genre writes are available they are listed as **needs several
  genres** and nothing is written for them; a junk or missing genre still gets its single most
  applicable genre now. **Choose genres…** picks a row's genres yourself: tick them and put them
  in order with **Move up** and **Move down** (or Alt+Up and Alt+Down, or drag them); the first
  is the main genre. Opened again, the pick shows your genres first, in your order. Under **One genre** each of them gets the genre the research evidence
  supports most.
- **Preview** checks the tracks the filters show again and displays the change count and backup
  space. **Apply…** opens one confirmation with examples from each source. Confirming writes the
  genres in batches. BeatNeat verifies a backup of each file first. **Keep the backup for Undo**
  (the default for **Frames-only write backups**) or **Full file backup** keeps those copies.
  While the backups are available, use **Undo last batch…** here or choose a batch in Activity.
  The Undo button stays on the page after a new audit, and shows its progress while it restores.
  Plex synchronization follows the repairs when configured. A file that changed since the
  preview is left alone.
- **One file never stops the repair.** A file whose path is too long to keep is renamed to fit
  (or, under **Leave it and skip the file**, left out), and the confirmation lists those files
  before anything is written. A file refused while it is written (it changed, its path or name
  cannot be written, the write failed) is left out on its own and the repair goes on; the finished
  line counts them and one Activity row ("Genre repair left 2 files out") lists each with its
  reason. **Continue** does not try them again unless the file changed since. A refusal for the
  whole run (the recovery folder is full, another program holds writing, Plex is down) still
  stops it, and **Continue** goes on once it is fixed.
- **Progress.** The line shows the share of the whole repair and the time left: "31,700 of 85,738
  files done · 37% · about 1 h 20 min left · done around 15:40" (time paused does not count).
  **Pause** holds after the batch being written and keeps the rest; **Continue** goes on with the
  confirmed repair. During an audit, **Cancel…** stops the audit and shows what it read so far.
  Changing **Show** on an audit you have only reads it again: in a read-only window it does not
  ask to switch to writing. **Cancel…** asks first, ends after the batch and discards the rest. Finished
  changes stay in place. **Back to Tools** leaves a running repair in the activity strip. Closing
  BeatNeat pauses it after its batch.

| Setting (Settings > Tags and names > Genres) | Key | Default |
|---|---|---|
| **Junk genres** | `junk_genres` | BadMusic, Other, genre, General Unclassifiable, default, Miscellaneous, misc, Unknown, None, Various, rp, (garbled text) |
| **Genre spelling** | `genre_spelling` | The most common spelling |
| **Genres per track** | `genre_values` | Several genres when they fit |
| **Genre order** | `genre_hierarchy` | Keep the current order |
| **Offer genres from Discogs styles** | `genre_discogs_styles` | On |
| **Offer matching Discogs styles as genre proposals** | `genre_discogs_style_proposals` | Off (this computer's; not in profiles) |
| **Last.fm genre evidence** | `genre_lastfm_tags` | Off |
| **Genre descriptors** | `genre_descriptors` | Keep the descriptor and add the style |
| **Genre descriptors: values** | `genre_descriptor_values` | Live Performance, Ballad, Vocal, International, Oldies |
| **Genre content labels** | `genre_content_labels` | Sound Effects, Audio Test, Radio Promos, Science Fiction, Religious/Nature, Anime |
| **Genre merges** | `genre_merges` | The General and Music patterns and the default synonyms (Pop Rock, R&B, Hip-Hop/Rap and others) |
| **Genre repair: sources** | `genre_restore_sources` | MusicBrainz, then the earliest backup, then a mirror copy |
| **Genre repair: files** | `genre_repair_scope` | Junk and missing genres |
| **Genre repair: mirror folders** | `genre_restore_mirror_roots` | Empty (this computer's; not in profiles) |
| **Genre repair: genres an older write lost** | `genre_loss_restore` | When the write kept the first genre |

### Last.fm genre evidence

**Last.fm genre evidence** stays off until Last.fm approves the attribution badge and where it
appears. Saving Settings during the hold preserves your existing choice.
[Last.fm's API terms](https://www.last.fm/api/tos) require your own API key and an active
Last.fm Pro account for small, personal, non-commercial use only. After approval, turn on
**Last.fm genre evidence** and **Online lookups**. Enter your own key under **Settings >
Covers and art > Cover sources**. [Last.fm covers](providers-and-accounts.md#lastfm-covers)
can stay off for genre lookups.
In **Review**, select one track and choose
**Last.fm genre evidence** from its actions. Look up the album or the track artist. Last.fm
receives those names so it can return community tags. BeatNeat checks the tags against the
MusicBrainz genre tree and your genre rules. **Data from Last.fm** links to the artist or
album page in the read-only result. [Powered by AudioScrobbler and Last.fm](https://www.last.fm/).

### Genres an older write lost

Older versions kept only the first genre when they wrote a FLAC, Ogg, MP4, WMA or APE file. A
track tagged Rock and Blues that was written for its title came out with Rock alone.

- **Audit** finds tracks with fewer genres than their earliest write's journal or backup records.
  They are listed with the
  reason **Genres an older write lost**, the genres to write back in their old order, and the
  date of the write.
- A track that still has the old first genre is proposed. A track whose first genre changed since
  is listed only, because a later write may have changed it on purpose (**Genre repair: genres an
  older write lost**: **Also when the first genre changed since** proposes those too).
- They are repaired like every other row: the preview, one confirmation, a verified backup and
  **Undo**. The automation operation `library.genres.loss_audit` lists them on their own.

## The five steps

Artist names, Release IDs, Credits, Comment frames, Plex artist items and Duplicate albums open
in Tools as five steps, with a step indicator that shows where you are:

1. **Audit.** Only reads; nothing is written. A check that keeps what it finds in BeatNeat's
   database (the audio repairs) says so instead; it still changes no file. The line beside it
   says when it ran and what it read. Artist names and Release IDs can be cancelled while they read
   (**Cancel…**); Credits and Comment frames can also be paused (**Pause**, then **Continue**
   goes on at the next file). Plex artist items can also pause, and **Continue** reads the paused
   page again. On a paused audit, **Audit** asks **Continue from N of M** or **Start over**.
   A paused or stopped audit keeps what it found and says so, and
   **Continue** goes on where it ended; **Audit again** starts over (it asks first).

   The job bar and activity strip show the tool's name, its progress against the counted
   scope and its estimated time left. Choose **Pause**, **Continue** or **Cancel…** in either
   place when the tool supports that control. A verified write finishes at its next safe boundary.
2. **Review results.** A table of what the audit found, with **Why this** for each row. Check the
   rows to change. A row that needs your choice (two artists may share a name, an alias or a typo,
   an unverified release) stays unchecked until you decide; **Use another value…** saves which value
   a row uses at once (for Artist names, your spelling), which writes no file, and audits again.
3. **Preview.** Plans exactly the checked rows and writes nothing. A file that changed since the
   audit, or that the write would refuse, is listed as left out. This step remains highlighted
   while you check the preview. The bottom bar puts the next action next to the selection count.
   A tool's preview has a limit (256 files for Release IDs, Credits, Comment frames and Files
   named as another format; 256 items for Plex artist items and Duplicate albums): **Preview**
   then counts only the first ones, and the bottom bar says how many wait for the next preview.
4. **Apply…** becomes available after an exact preview. If the checked rows, filters or options
   change, **Apply…** stays in view, off, and its tooltip says to preview again. Typing in a box
   that only narrows the listed rows changes nothing unless it hides a checked row. The Review
   confirmation shows problems first, then each change
   before and after, how it is done, and the amber button named for the action. The write uses
   the tool's own transaction: a verified backup, a staged and
   verified copy, the journal and Undo.
5. **Undo if needed.** **Undo…** restores the files from their verified backups after the same
   confirmation. It stays in view while you make a new preview. Undo for Plex artist items puts
   back the titles, locks and matches. The change and its Undo also appear in
   [Activity](activity-undo-and-recovery.md#activity).

   Compare with backup copies, Duplicate albums, Media servers and Kodi library show no Undo
   step: a restore, a Plex album merge and a media server change have no Undo of their own. The
   confirmations of a restore and of a Plex merge (Duplicate albums, Plex artist items' merge and
   the Various Artists repair) say so in view, above **How this is done**; Kodi's Clean says so
   in its summary. Other media servers' **Refresh servers** has no confirmation: it sends the
   previewed refresh requests, which change no file.

In a read-only window, where another program writes, the steps that write (**Preview**,
**Apply…**, **Undo…**, **Use another value…** and the **More** actions that save or change
something) say who writes now and ask **Switch this window to writing?**. When the automation
server writes, they run on it without asking. The actions that only read (**Show my choices**,
**Show the journal**, **Show the merge journal**, Missing albums' **Use this artist** and
**Export as CSV…**) run in a read-only window too.

A tool can also have, on the same page:

- **filters** above the results (Artist names: find an artist, the class; Release IDs: the folder
  and the status; Credits and Comment frames: the status; Plex artist items: the class).
  The audit reads them, so they apply when you audit (Enter in a text box audits). The folder
  box of Credits and Comment frames
  and the title box of Plex artist items narrow the listed rows at once instead;
- page controls for results already read. A column heading sorts all loaded results across
  pages. When **Next** reaches the end of the loaded rows, choose **Read more results** if
  another batch is available. When a tool reaches its audit limit, **Last** explains why
  there is no reachable last page;
- **options** above the results (**Include review variants**, **Sync Plex and merge artists**,
  **Include unverified files**). An option changed after a preview turns **Apply…** off until you
  preview again;
- **More** in the footer: the tool's other actions (Artist names: **Remove my choice**, **Show my
  choices**, **Show the journal**, [**Look up names in your
  alphabet…**](review-and-apply.md#artist-names-in-your-own-alphabet)). An action
  that writes is drawn in amber after a line and plans first, then asks with the same
  confirmation before anything changes. Plex
  artist items' **Merge duplicate items…** (it merges the checked duplicate items) and Duplicate
  albums' **Repair Various Artists splits** (a pilot or all). A Plex merge has no automatic Undo,
  and its confirmation says so in view, above **How this is done**;
- the selected row in full beside the results (every spelling and Plex item of an artist,
  or a file's identifiers, credits and evidence), and the **Results** tab, what
  each step read or wrote (every renamed file, merged Plex artist or failed file).

Before the first audit, the empty results table explains what **Audit** in the bottom bar does.
It names only what that tool reads: Plex only for a tool that reads Plex. A repair opened without
files says how to choose them instead.
After an audit, it describes what the audit found and read. If a filter hides all results, use
**Clear the filter** to see them again: a text box is emptied and a list goes back to its first
choice. A list filter has its name beside it.

**More about this tool** opens the tool's Help topic. No tool on the page keeps a window of its
own any more: every option of the retired windows is on the page.

One tool runs at a time. While a tool audits, previews, writes or stops, **Open** on another tool
keeps the running tool on the page with a line that says the other one opens when it is done (and
that **Pause** or **Cancel…** ends an audit sooner; a write is never cut off); the other tool then
opens by itself. **Back to Tools** cancels that wait.

## The three steps of tools that only read

A tool that writes nothing has no preview to check, no change to confirm and nothing to undo.
It uses three steps on the same step indicator, in the same colours and words:

1. **Choose what to check.** Pick the tracks, files or options to read.
2. **Run.** The tool reads. **Pause**, **Continue** and **Cancel…** work as in the five steps,
   and the job bar shows the progress and the time left.
3. **Results.** What the tool found, with the selected row in full. **Run again** reads again.

**Research** (its results become proposals that you decide in Review), **Missing albums**,
**Read cover facts** and **Full decode check** show these three steps. The **Integrity audit**
reads the tracks selected in Library and records the findings, so its page says that it keeps
what it finds (it changes no file). **Pause** keeps the completed
results, and **Continue** checks the rest. With a verified automation writer, progress
and controls update between groups of up to 16 tracks. The Full decode check can offer
**Replace from backup…** for a damaged file. That is a separate repair, with its own preview and
confirmation.

## Which steps each tool uses

| Tool | In Tools |
|---|---|
| Artist names, Release IDs, Credits, Comment frames, Plex artist items, Duplicate albums, Files named as another format, Compare with backup copies | The five steps above. |
| Folder artwork | [Compares current and proposed covers](#folder-artwork), previews approved changes and repairs shared Plex posters. |
| Write a cover | [Reviews each album's cover](review-and-apply.md#cover-only-0771), previews the selected tracks and writes the confirmed batch. |
| Research | The [three steps](#the-three-steps-of-tools-that-only-read): the tracks selected in Library, the research, then each track's proposal and evidence with **Open in Review**. |
| Missing albums | The [three steps](#the-three-steps-of-tools-that-only-read): the artist and filters, the discography read from MusicBrainz, then [what your Library lacks](#missing-albums), with **Export as CSV…**. |
| Approvals put back by a failed Apply | The five steps: [the files a failed Apply put back](#approvals-put-back-by-a-failed-apply), their approvals given back after one confirmation, and Undo. Only the database changes. |
| Audio leveling | A [five-step workflow](#audio-leveling) with separate measurement and Apply runs. |
| Trim song starts and ends | One page: [look, listen, trim](#trim-song-starts-and-ends), with a preview, a confirmation and Undo. |
| Format conversion | A [five-step workflow](review-and-apply.md#format-conversion) that includes the WAV and Shorten preset. |
| Sync to Plex | **Open** shows scope, comparison, review, Apply and verified results. |
| Integrity audit | **Open** shows the captured Library selection, the audit and the results. |
| Repair final frames, Repair MP3 duration headers, Repair FLAC files, Repair MP4 containers | **Open** shows the selected Library tracks. Audit, review the results, preview and confirm the repair. Undo restores the verified original. See [Repair MP4 containers](#repair-mp4-containers). |
| Check files again | **Open** shows [Check files again](#check-files-again) in the three-step read-only workflow. |
| Files that changed by themselves | **Open** shows [earlier records and differences](#files-that-changed-by-themselves). A comparison starts only when you ask. |
| Sync a folder to Plex | Syncs the folders selected in Library's scan scope, else every saved folder. |
| Read cover facts | **Open** shows [Read cover facts](#read-cover-facts) in the three-step read-only workflow. |
| Check matched tracks against MusicBrainz | **Open** opens its window, with the three steps (see [Check matched tracks against MusicBrainz](#check-matched-tracks-against-musicbrainz)). |
| Full decode check | **Open** shows [Full decode check](#full-decode-check) in the three-step read-only workflow. |
| Loudness tags | **Open** uses the Library selection in the [ReplayGain audit and tag window](scanning-and-the-library.md#playback-loudness-tags). |

When the desktop is read-only and connected to a verified automation writer, the three repair
tools use that writer for the preview, confirmed Apply and receipt Undo. If the writer changes,
reopen the tool to prepare a fresh repair preview. Saved repair receipts remain in Activity.
Use Tab to move through the controls, Enter to activate a focused workflow button, and Escape
to return to the tool list or the workspace you opened the tool from.

**Duplicates > More** opens Broken albums, Repair playlists and the shortcut to **Tools > Audio
files > Fingerprint look-alikes**. **Back to Duplicates** returns to the copy comparison.

## Folder artwork

Open **Tools > Tags and names > Folder artwork**. You can enter a folder or leave the folder
field empty to use the saved library roots. Opening the tool from an album audits that album's
folder immediately. The folder list shows its current and proposed covers side by side. Choose
**Use this cover**, **Keep as is**, or **Skip for now**. You can also look up album covers, find
a stand-in, or use your own image. Press **A**, **N**, or **S** for the three decisions and
**J** or **K** to move between folders. When a cover can't be used (too small, or already on
every track), **A** says why.

Your decisions stay while BeatNeat runs: a new audit, or opening the tool again, keeps them
for folders whose pictures did not change. A folder whose cover was written starts over, so an
Undo never leaves it approved for the next write. **Show: Approved** lists only the folders you
approved.

**Preview** lists the track and image paths your choices would change. The option to copy into
other folders applies only to exact matches for the album. With **Also find the same album's
folders outside the audit** enabled in Settings, candidates can include exact matches elsewhere
in the indexed library. Check each folder you want to include. **Write covers…** asks for
confirmation. When some tracks keep no backup, the confirmation says those can't be undone. Pause and Cancel let the current folder finish. Continue takes up the next folder,
and Undo restores the verified original covers and removes newly created images.

The tool also previews quarantine and Plex poster repairs for [mixed-album folders](plex.md#folder-artwork-in-mixed-album-folders).
A folder you manage by hand gets no Plex poster repair.

## Tempo and initial key estimates

Open **Tools > Audio files > BPM and key**. For selected tracks, start from **Library > More >
BPM and key** or the track context menu. The tool estimates tempo and musical key locally for
playlists and DJ use. Tracks 45 seconds or longer use three 15-second windows at the start and
near the one-third and two-thirds points. Tracks from 30 seconds use two non-overlapping windows.
Shorter tracks use one, as do tracks whose duration is unknown.

The results show how many measured windows agree. Tempo estimates within 3 percent support
each other after accounting for half and double time. The estimate uses the octave chosen by
most of the agreeing windows, with the earliest window deciding a tie. A beat can be counted at
half or twice its speed, so a reading under 75 BPM is doubled and one from 165 BPM up is halved.
Most songs then agree with how people count them. A very slow or very fast song can still be named
at twice or half its tempo. A single clear tempo has lower confidence. Key needs a clear majority, with relative majors and minors voting separately.
A place can vote when the decoder returns at least 90% of the samples and reports at most one
error line in 15 seconds. More than three lines across the song rule out a result. Other places
can still vote when one falls short. A note tells you when the decoder skipped a faulty spot.
If a song has a leading ID3 tag and a verified MP3 stream inside a RIFF wrapper, the decoder
can try the MP3 reader after an empty read. The retry starts at the verified audio and skips
any recording in the wrapper's padding. If the audio boundaries are unclear, the tool skips
that retry. This leaves the file untouched.

An earlier BPM or key stays visible as **unconfirmed** if the new vote cannot confirm it.
Filters and smart playlists can use it. The app never suggests writing that earlier value.
A new estimate replaces it. A change to the file's size or date removes it.
Count one track to see its last saved measurement and vote. A source install needs
`uv sync --frozen --extra audio-analysis` and a working FFmpeg in **Settings > Audio and formats > Formats and conversion**.
If the verified local automation server holds the writer lease, it runs measurement,
Preview, Apply and Undo for **BPM and key**. Install the audio-analysis add-on in the server
environment to enable measurement. Without the add-on, **Count tracks** and **Measure tracks**
are unavailable and say which add-on they need.

1. Choose the Library selection, an album, a folder tree, or the entire Library. Select
   **Count tracks** to see how many tracks are in scope and how many have a supported tag format
   and a policy that permits a suggestion. The Library shortcut counts the selection as soon
   as the tool opens. For an exact selection of more than 10,000 tracks, choose a narrower
   selection or use an album, a folder tree or the entire Library.
2. Select **Measure tracks**. The run reports progress and estimated time. **Pause** keeps
   completed results, and **Continue** uses the saved scope. **Cancel…** discards the run's
   progress. Use **Open latest run** to return to the saved run later. These controls and
   progress also appear in the activity strip.

   Tempo, key and mood retry a failed read once unless the decoder found no audio or already
   tried the explicit MP3 reader. The measurement results and Activity give the outcome.
   A file can still play after the decoder reports an error during measurement. A failed decode appears in
   [Unreadable files](scanning-and-the-library.md#unreadable-files) when the file has no
   current fingerprint and the scan could not inspect it, it is empty, or the decoder
   found no audio.
   You can start a new measurement to try the track again, even if it has a fingerprint.

   If the decoder cannot start, the run waits briefly and tries once more. Pause and Cancel
   still work during the wait. If the retry fails or a Library folder disconnects, the run
   keeps its saved progress.

   Restore access and choose **Continue**. After a pause or interruption, the tool checks the
   registered folders again even if the last scan marked them unavailable. If you scanned
   while a drive was away, Continue can save readings for songs that have returned. Scan
   again to see them in the Library. If a song changes during a batch, the tool discards
   the affected reading when it detects the change.

   Choosing **Measure tracks** on a failed run that can continue asks whether to continue
   or start over. If FFmpeg could not start, choose a working executable in Settings before
   choosing **Continue**. Changed mood model settings or an incomplete checkpoint offer **Start over**
   with the reason.
3. Open **Review results**. The Track column shows the file name first and shortens long folders
   in the middle. Select a row to see its full path and details beside the results.
   You can limit the table to tracks with suggested changes. The BPM
   and initial key field policies default to filling empty tags. The strong-evidence policy
   holds changes until the estimator can grade the strength of a result.
4. Check the tracks to change, then preview them together. **Check visible suggestions** checks
   the eligible rows on this page, and your selections carry across pages. To work on one track,
   select it and choose **Preview selected track**.
5. Check the before and after tags. **Apply tags** asks for one confirmation and writes the
   previewed changes. Each file gets a verified backup and staged tag check. A track you select
   in the results can be restored with **Undo tag changes**.

For more than 1,000 checked tracks, **Write the first 50 tracks as a pilot** is offered in
Review. **Write a pilot first** in Settings preselects that choice. The pilot preview covers
the first 50 checked tracks. Once it finishes, **Review remaining tracks** takes you back to
preview and confirm the rest separately.

Batch measurement and writes support MP3, FLAC, Ogg Vorbis, Ogg Opus and M4A/MP4. To use
automation with one track, call `library.tempo_key.measure` with its exact Library path.
`compare_tags: true` includes its existing tags, allowed suggestions and source SHA-256.
For a scope, use `library.tempo_key.batch.plan`, `.measure` and `.results`.

Use `library.tempo_key.preview` to prepare one exact write. Pass `expected_sha256` to require
the same bytes as an earlier measurement. Call `library.tempo_key.execute` with the latest
confirmation ID within 20 minutes. `review.undo` takes the operation ID from Apply.
For a batch, call `library.tempo_key.batch.preview` with the measurement run ID and the exact
measured paths to change. Confirm the returned ID with `library.tempo_key.batch.execute`.
Pause and Cancel take effect between tracks. Continue uses the original plan and keeps earlier
receipts. The result shows what was written or left out and gives an Undo operation ID for
each written file.
[Automation reference](../automation/reference/processing-and-research-operations.md)

### Fill the BPM and key tags for one track

1. Select the track in **Library** and open **More > BPM and key**. Once the tool counts the
   selection, choose **Measure tracks**.
2. Select **Review results** when measurement finishes. Pick your track and select
   **Preview selected track**. In this example, the reading of 123.8 BPM becomes a tag of
   124 BPM, and the initial key is stored as `Cm` for C minor.
3. Check the current and proposed tags. Select **Apply tags…** and confirm if the result
   looks right. **Undo tag changes…** restores the original tags from the verified copy.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/bpm-key-preview-midnight.png">
  <img src="../images/bpm-key-preview-daylight.png" alt="BPM and key preview for Soundings, with blank current tags and proposed tags of 124 BPM and Cm." width="900">
</picture>

## Mood

Open **Tools > Audio files > Mood**. BeatNeat measures the middle ten seconds locally.
A song needs a known length of at least ten seconds. Where possible the decoder asks for an
extra half second and uses the first ten seconds it receives. If it gets nine to ten seconds,
it fills only the missing tail with silence. Less than nine seconds or more than one error
line leaves the mood unmeasured.
Energy and Valence each have a confidence score. Energy uses Low or High and Valence uses
Negative or Positive. An axis shows **Unknown** below 80% confidence. The separate mood
suggestion uses Upbeat, Tense, Calm or Melancholy, with the same confidence bar.

### Set up local mood analysis

Choose **Add or remove add-ons**, select **Mood analysis**, and restart BeatNeat. The guided
installer downloads and verifies the pinned models and the CPU runtime. The Windows packaged
app opens the [guided installer instructions](../user-guide.md#install-with-the-guided-installer).
A fresh Mood setup on Windows x64 needs roughly 790 MiB of downloads and 1.3 GiB of disk space.
Setup shows the models' download with its bytes, percentage and time left; stopping setup
leaves no partial file. Confirm that **FFmpeg executable** works in **Settings > Audio and formats > Formats and conversion**. The optional **CLAP
model folder override** can point to an existing copy of the pinned checkpoint.

Essentia models come from the Music Technology Group, Universitat Pompeu Fabra. Essentia models:
Creative Commons Attribution-NonCommercial (the model page says BY-NC-SA 4.0; the licence file
names BY-NC-ND 4.0). Downloaded unmodified from upstream; not redistributed by BeatNeat.
[Essentia model page](https://essentia.upf.edu/models.html)
[Essentia licence file](https://essentia.upf.edu/models/LICENSE)

### Measure and review mood

Choose selected tracks, an album, a folder tree or the Library. Select **Count tracks**, then
**Measure tracks**. **Pause** and **Continue** use the saved scope and results. **Open
latest run** returns to an interrupted or completed measurement. The track's Energy and Valence
can be measured when its current mood tag already has a value. Audio stays on your computer.

In **Review**, select **Mood measurements**. Sort the current page by its column headings.
Choose a track and select **Play** to listen. The Proposal shows its measured bands and confidence alongside your
confirmed band. Select a band to confirm that axis for playlist recipes. Select **Unknown** to
clear a confirmed band. The measured values remain available and the Why pane identifies the
model and calibrated confidence for each axis.
Turn on **Show the low-confidence mood queue** in **Settings > Audio and formats > Formats and conversion** to show the
**Mood to confirm** filter. It finds tracks that still need a decision on an axis below
the bar.

**Preview mood tag** opens the exact tag preview; its **Back** returns to Review. You can also
choose **Preview selected track** from the measurement results. **Apply tags** fills that exact empty mood field in MP3, FLAC, Ogg
Vorbis, Opus or M4A/MP4. A verified recovery copy backs each write. **Undo tag changes** or the
corresponding History entry restores the original bytes.

**Help** and **Preview** show the held-out results. Mood matched 49 of 59 suggestions on the
201-track test set (83.1% accuracy, 29.4% coverage), Energy matched 134 of 142 suggestions on
that set, and Valence matched 26 of 26 on a smaller set of 87 tracks screened for training
overlap.

Use `library.mood.help` for the evaluation, `library.mood.batch.plan`, `.measure` and `.results` to
measure a scope, and `library.mood.preview` and `.execute` to write one tag. Use `review.mood.list`
and `.get` for observations and `.confirm` to record the chosen playlist bands. Pass the returned
operation ID to `review.undo` after a tag write.
[Automation reference](../automation/reference/processing-and-research-operations.md#op-library-mood-help)
[Review operations](../automation/reference/review-and-apply-operations.md#op-review-mood-list)

## Mood, tempo and key overnight

A first measurement of a large Library takes many hours. BeatNeat can do it a few hours at
a time, at night, and keep going each night until every track is measured.

### Turn it on

1. Open **Settings > Audio and formats > Formats and conversion**.
2. Set **Measure mood, tempo and key overnight** to **Every night**.
3. Choose when the night starts and ends, on the hour or half hour. The default is 02:00 to
   06:30. An end before the start ends the next morning.
4. Choose what to measure: **Measure tempo and key**, **Measure mood**, or both. Mood needs the
   optional mood add-on. Without it, the row says so and only tempo and key are measured.

The nightly option measures tempo and key for supported tracks, including tracks with protected
tags. The BPM and key field policies control which measured values can be proposed as tag changes.

It is off in a new installation. A first pass reads every file over the network share and keeps
the processor busy for hours, so it starts only when you choose it.

The nightly tempo and key pass revisits earlier measurements. Home shows how many tracks
are measured, how many **can't be measured** and why, and how many are left. A complete
attempt can find no audio, too much damage or too little agreement to give a reliable result.
The same rule skips those tracks on later nights. A file or rule change gives them another
try. A measurement you start yourself can always try them again.

### What happens each night

- At the start time, the measurement continues where it paused the night before. If nothing
  is paused, a new one starts with the Library tracks that have no measurement yet.
- If none of the Library folders answers, reconnect the drive and choose **Continue**.
  When some folders answer, the night finishes those and Activity tells you how many songs
  are waiting in the others. The next night picks them up. A list you started yourself
  waits for **Continue** so you can finish the same list.
- A folder that disappears during the measurement gets one more try at the end. A night
  that measured nothing leaves the previous suggestions on Home.
- If a nightly measurement fails, Home’s running list shows the reason. Use **Continue**
  when offered, or **Dismiss** to hide the notice. Turning the schedule off also hides it.
- Tempo and key and mood run side by side. Together they finish about a quarter sooner than one
  after the other.
- At the end time, the measurement pauses after the track it is reading. The next night it
  continues.
- Later nights measure new and changed tracks and retry interrupted reads, including a
  locked file, an unavailable folder or a decoder timeout.
- A night the computer was asleep or BeatNeat was closed is not made up in the day. The next
  night continues.
- Whichever program writes to the database runs it: the desktop app or the automation server.
  If the other one takes over writing during the night, it continues at once.
- If the automation server restarts in the day, the measurement stays paused until the next
  night.
- It reads as many files at once as **Worker processes** and **Network share: files read at
  once** allow. While both run, tempo and key and mood share them, half each. With one file at
  a time, mood waits until tempo and key finish.
- Mood measures several tracks at once, each with its own copy of the models: up to eight, and
  only as many as leave 8 GB of memory free (each copy takes about 1.5 GB).

### Follow it

- **Home** lists it under **Later** with the night's start time and how much is measured, for
  example "Mood, tempo and key · Nightly · 12,400 of 150,274 measured" at 02:00.
- **Activity** lists each night's measurement with **Pause**, **Continue** and **Cancel**.
- A measurement you pause waits for your own **Continue**, even if another program takes
  over writing. If the program closes before the schedule saves the job number, the next
  nightly check finds your Pause in the saved job. If you continue a failed
  measurement and pause it again, the schedule also waits for you. Home and Activity say
  "Paused by you; Continue to let the nightly window carry on". A measurement you continue in the
  day keeps running.
- If you clear **Measure tempo and key** or **Measure mood** during the night, that measurement
  pauses and the other goes on (clear both and both pause). Turn it back on and it continues the
  same night. If you continue it yourself while it is cleared, it keeps running past the end
  time, every night until you turn it back on.

### Review the suggestions

The measurement never changes your files. When a night finishes tempo and key with suggested
BPM or key tags, Home's **Your decisions** says how many are ready to review.

1. Select **Review…** beside "BPM and key suggestions ready to review". **BPM and key** opens
   with that night's suggestions.
2. Check the tracks to change and preview them.
3. Select **Apply tags** and confirm, as in
   [Tempo and initial key estimates](#tempo-and-initial-key-estimates).

The measured values are used without writing any tag:

- The Genre explorer's **Mood & tempo** boards use a track's measured tempo and key when the file
  has no BPM or key tag. A note under the board says how many tracks that is.
- Plex playlist recipes that choose or order tracks by BPM, key or mood use the measured values
  when the file has no tag. A track with a mood tag is chosen by its tag only. The ordered
  preview marks a measured value "(measured)".
- A saved view's **BPM** and **Musical key** columns show the measured value when the file has no
  tag, marked "(measured)" in the preview and in the CSV export.

### How long it takes

Measured on files read from a network share, with the default **Worker processes** and
**Network share: files read at once** (eight files at once):

| Measurement | Tracks an hour |
|---|---:|
| Tempo and key alone | 15,000 to 22,000 |
| Mood alone, eight at once | about 19,700 |
| Both together, sharing the eight | tempo and key about 16,000, mood about 9,900 |

For a Library of 150,000 tracks and the default window (4.5 hours), both run together until
tempo and key finish, after about 9 hours; mood then has the share to itself and finishes about
3 hours later: about 3 nights in all. After that, a night measures only new and changed tracks,
usually in minutes.

- With the default **Fill when empty**, a track that already has both BPM and key tags is not
  read for tempo and key, so that pass can be shorter.
- Each night mood first loads its models: about 10 to 35 seconds, up to two minutes when they
  are read from disk for the first time.
- With less memory free, mood measures fewer tracks at once and takes longer.
- Large lossless files and a busy network share are slower.

## Audio leveling

Open **Tools > Audio files > Audio leveling** to measure tracks and choose how their playback
loudness changes. To start with selected tracks, use **Library > More > Audio leveling…** or
choose **Audio leveling…** from the selection's context menu.
The tool measures audio locally with FFmpeg. Plex manages its own sonic analysis. Set a managed
recovery folder in **Settings > Backups and recovery** before previewing changes. When the verified
local automation server holds the writer lease, **Audio leveling** runs there from measurement
through Undo. Search for **Loudness tags** in Tools to open the same workflow with **Tags only**
selected.

1. **Scope.** Use the selected Library tracks, an album, an indexed folder and its subfolders,
   or the entire Library. A selection can hold up to 10,000 tracks. Keep **Only tracks without
   loudness tags** checked to skip tracks that already carry loudness tags. If the count
   finds more than 20,000 eligible tracks, choose a smaller scope for the measurement run.
2. **Method.** Pick a method from the table below. Choose **Track** to level each song,
   **Album** to use one gain and keep the volume differences within the album, or **Both**
   for track and album playback tags. Choose **-18 LUFS** (the default, ReplayGain 2.0),
   **-14**, **-16** or **-23 LUFS**. Select **Count tracks**. The Library shortcut counts
   selected tracks with the saved settings. Use **Back** to choose a different method.
3. **Measure.** Select **Measure tracks**. This reads audio and records progress without
   changing the files. Measurement and Apply show a percentage and an estimate in the
   tool and the activity strip. **Pause** and **Continue** use the saved run. Apply reaches a
   safe point between tracks or verified album batches. Select
   **Preview changes** when measurement finishes. **Back** keeps the measurement: counting the
   same scope and method again goes on with it, and a different choice starts a new one.
4. **Preview.** Review ready, skipped and blocked files. Select a row to see its details
   beside the table, including the proposed track and album gains, any gain applied to the
   audio itself and the projected true peak. The gain can be lower than
   the amount needed to hit the loudness target because true peaks are limited to **-1 dBTP**.
   Rescan and measure again if the file changed. Check any new destination before confirming.
5. **Apply.** Select **Apply leveling** and confirm the preview. The tool backs up, stages and verifies each
   change before publishing it. It decodes physical outputs again and
   holds any output that exceeds the true-peak limit. For a committed result, select the
   track and use **Undo selected change** to restore the original file and its tags from
   the verified backup. Undo checks that the result and backup still match the transaction.

| Method | What Apply changes |
|---|---|
| **Tags only** (default) | Writes ReplayGain gain and peak tags for a compatible player, and verifies identical decoded audio. For Ogg Opus at **-23 LUFS**, writes native R128 gain comments and preserves the stream's output gain. [Ogg Opus tag definitions](https://www.rfc-editor.org/rfc/rfc7845.html#section-5.2.1) |
| **Lossless gain for MP3 and AAC** | Alters gain in about 1.5 dB steps inside verified MP3 frames and AAC-LC frames in M4A files. The stage is decoded to prove the same audio apart from the uniform gain. HE-AAC and any AAC file that can't be checked exactly get playback tags only. |
| **Re-encode audio** | Applies gain to the samples and verifies the encoded result. Lossless outputs are checked against the exact planned gain-adjusted samples. A lossy re-encode can discard audio detail and needs an explicit opt-in. |

Some re-encodes need a different format and an unoccupied path in the same folder. The
verified backup retains the original. Lossy re-encoding starts off, even for a file whose
format would stay the same.

Album mode needs all tracks in the album's folder and disc subfolders, with complete track and disc
positions. If the tag-only **Both** scope lacks a complete album, the tool can still prepare track
tags and hold the album tags. If a physical album change cannot be verified for every track, the
tool holds the album. If an interruption leaves part of a batch published, recovery verifies
the affected files and restores their originals. After an unexpected interruption of Apply,
review its recovered results and make a fresh measurement and preview.

Physical **Track** and **Album** changes clear old loudness tags that described the original audio.
With **Both**, the default behavior for physical gain is to apply one album gain and then measure
the adjusted audio for new track and album playback tags. For example, a quiet interlude keeps its
place within the physical album, while a compatible player can use the new track tag on shuffle.
**Leveling Both with audio gain** can restrict **Both** to the tag-only method. These defaults and
the lossy re-encoding choice are in **Settings > Audio and formats > Playback loudness**.

**AAC files with lossless gain.** The lossless method treats AAC files (M4A) as follows:

- **AAC-LC** audio in M4A and MP4 files takes the gain in whole steps of about 1.5 dB, as MP3
  does: the step at or below the gain the target needs, within the peak limit. In the audio only
  each frame's global gain changes, so the audio keeps its size. The playback tags change as the
  mode asks: **Both** writes fresh ones, **Track** and **Album** clear old ones. An MP4 with a video
  track is leveled too; only its audio samples change.
- **Checked first.** Measurement checks every AAC frame, which adds about 1.3 seconds to a
  4-minute track. Apply decodes the stage to prove each sample is the original times the gain.
- **Tags only.** HE-AAC, AAC that declares a program reference level, files over 256 MiB and AAC
  the tool can't check frame by frame get playback tags instead. The preview row starts with
  **Tags only** and the reason, for example *Tags only: HE-AAC (spectral band replication) can't
  take lossless gain.* Other audio in an M4A, such as ALAC, is left unchanged.
- **Albums.** The tracks of an album share one gain. In **Album** and **Both** modes, an album
  with any track that gets tags only gets tags only as a whole, its MP3 tracks too, so it keeps its
  balance.
- **The setting.** Set **AAC files with lossless gain** to **Tags only** to give every AAC file
  playback tags. It applies in every leveling mode, and to the next preview. Changing it back to
  **Lossless gain** needs a new measurement.
- **Sound Check.** iTunes Sound Check values (iTunNORM) are not changed, so an Apple player that
  uses Sound Check still applies its old value.

The preview and the results name each file's method, for example **Lossless AAC gain**.

[Playback loudness settings](settings.md#audio-and-formats) · [Automation recipe](../automation.md#level-audios-playback-loudness)

### Level two tracks with playback tags

Set a managed recovery folder in **Settings > Backups and recovery** first.

1. Select two tracks without loudness tags in **Library**. Open **Audio leveling…** from
   **More**, keep **Selected tracks** and select **Next**.
2. Choose **Tags only**, **Track** and **-18 LUFS**. Select **Count tracks**, then
   **Measure tracks**. The tool reads the audio to work out each track's gain.
3. Select **Preview changes**. Check the track gains and projected true peaks. The
   **Applied gain** column is blank because this method writes playback tags.
4. Choose **Apply leveling…** and confirm. A player that reads ReplayGain can use the new
   tags during playback. Select a written track and choose **Undo selected change…** if
   you want its original tags back.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/audio-leveling-preview-midnight.png">
  <img src="../images/audio-leveling-preview-daylight.png" alt="Audio leveling preview with two track gains and their projected true peaks. Both Applied gain cells are blank." width="900">
</picture>

## Full decode check

The Full decode check decodes every file from its first frame to its last, as a player does, to
find damage inside the audio the integrity audit cannot see. Files are only read.

- The window shows the [three steps](#the-three-steps-of-tools-that-only-read): **Which files**
  is what to check, **Verify** runs, and the list is the results.
- **Which files**: the files not verified yet (a run decodes only new and changed files), also
  those not verified since a date, or every file again.
- **Verify** starts; **Pause** holds before the next file and keeps every result so far, and
  **Continue** goes on; **Cancel…** ends the check. The line under the bar says the percentage of
  the counted files and the time left. A window with a [verified automation
  server](automation-server.md) reads findings and runs the check there. Continue keeps the chosen
  scope and skips current results saved since the run began.
- The list shows each damaged, undecodable or worth-a-look file with what the decode found: decoder
  errors, a FLAC whose audio does not match its MD5 signature, runs of digital silence, audio cut
  short. When the audio stops more than a second early, the finding says how many seconds
  are missing. This works even when ffmpeg plays part of a cut-short WavPack, Matroska or
  WebM file and its header still gives the playing time.
- **Plays with glitches**: an MP3 whose music jumps where frames are missing or damaged, with
  where it jumps (0:02, 0:04 and 127 more). It is information: nothing is held or removed for it. Home counts
  these files, Review's reason says where the music jumps, and the Library's State filter **Plays
  with glitches** shows them. See [Full-decode
  verification](../business-logic/full-decode-verification.md#plays-with-glitches).
- **Files not verified yet** also takes, once, each MP3 whose earlier check showed an old
  encoder's warnings (for the glitch check) or checksum mismatches (to see whether the encoder
  left the checksums empty; those no longer count as damage). The result says how many were
  checked again. It does not find every file with glitches: [what it leaves
  out](../business-logic/full-decode-verification.md#which-files-are-checked-again).
- The same choice checks a Verified WavPack, Matroska or WebM file again if the old check
  could not read its header. For any such recheck, **Can't be decoded** replaces **Verified**
  only when two decodes agree and the file still matches its Library size and date.
- **MP3s not checked for glitches yet (no decode)** does only the glitch check, for the MP3s
  checked before it existed. It reads each file's frames and decodes nothing, so it is much faster
  than a full check. Their decode results stay; it can only add Plays with glitches. **Read at
  once** sets how many files it reads together (2). When the network share drops, it pauses and
  keeps what it checked; **Continue** goes on when the share is back. An MP3 whose findings were
  judged under another sensitivity than the chosen one waits for the next **Verify**; the result
  says how many. See [the glitch check
  alone](../business-logic/full-decode-verification.md#the-glitch-check-alone).
- A check that cannot be completed (no ffmpeg, a crash, a read error on the share) is [no
  result](../business-logic/full-decode-verification.md#a-check-that-fails-is-no-result): the file
  keeps its earlier one, or stays to be checked. The result says how many, and how many files
  were not there or changed meanwhile. None of them counts as verified.
- The summary says how many files are verified (decoded to their end and checked whole), how many
  were decoded but not fully checked for glitches, how many can't be decoded, and for how many MP3
  files the glitch check is complete.
- **Replace from backup…** takes a selected damaged MP3 or FLAC's audio from a cleaner copy in your
  mirror folders, under its own tags (asks first).
- **A wrong length in the header:** when today's integrity audit found that an MP3's header gives
  players a wrong playing time, audio that decodes shorter than the header says is only worth a
  look, not damage. A result saved by an older version of the audit does not count for this; the
  decode is judged as for any other file.

Home's Library quality lists the files that failed the full decode check under Needs you, with
**Show files**, and Review > Damaged sources lists them. Settings > Audio and formats > Damaged
and unsupported files holds its four rows; two describe this computer and are not exported with a
settings profile:

| Setting | Key |
|---|---|
| Full decode check: files decoded at once (8) | `decode_verify_workers` |
| Full decode check: pause on a network share (0 ms) | `decode_verify_share_pause_ms` |

The same check is `library.decode_verify.audit` in the [automation
guide](../automation.md).
## Check files again

Older versions of the integrity audit judged some files differently from today's audit. Two
examples: MPEG Layer II audio under an .mp3 name had "no MPEG audio header", and an M4A whose
container still counted a removed video track was "truncated". Such a saved result reads
**Checked by an older version: check again** in Library and Review, and it never counts as
damage.

**Check files again** audits those files again with today's audit:

- **Where to start it:** **Check again** under Home's **Also waiting for you** ("N files were
  checked by an older version"), or Tools > Audio files > Check files again.
- **What changes:** only the saved results. Each file is read with bounded reads, and nothing in
  it changes. A file that changed since the last scan waits for the next scan.
- **The [three steps](#the-three-steps-of-tools-that-only-read):** the count of files to check,
  the check, then the result.
- **Pause, Continue and Cancel…:** Pause keeps every result so far, also after a restart, and
  Continue checks the rest. Cancel… ends it; the results saved so far stay. The start button is
  unavailable while a check is paused (Continue goes on) and when no file needs checking. The line under the
  bar says how many files are done and the time left.

Repairs never wait for this job:

- Full Auto's repairs (a cut-short last MP3 frame, a wrong duration header) and Write a cover's
  trim check such a file again first and decide on today's result. A file they cannot check
  again is left as it is, with the reason.
- Review's Apply also checks such a file again before it plans a repair. One it cannot check
  again is left out as **Check again first**.

The same job is `library.integrity_recheck.run` in the [automation guide](../automation.md).

## Files that changed by themselves

Open **Tools > Audio files > Files that changed by themselves** to check whether a file’s contents
changed even though its size and date stayed the same. Opening the page only reads saved records.
Your music stays untouched.

If your library is empty, choose **Add folder** to pick your music folder in Library.
Scan it, then come back here to see how many files you can check.

1. Choose **Library** or a saved folder. Check the number of files, total size, likely time and how
   many files BeatNeat can already compare. An ordinary scan records size and time. A fingerprint
   can identify a recording but cannot tell you whether every byte is the same.
2. Choose **Remember these files** to record each file’s contents for next time. BeatNeat saves a
   small SHA-256 value, size and date for each file that has no earlier record. It also remembers
   the sound separately where the format allows. When only the whole file could be recorded, the
   details say so. It compares files
   with existing records. When you want to look for changes later, choose **Compare files**.
   That reads the files again and leaves files with no earlier record listed separately.
   **Compare files** becomes available when the page has a reference for at least one file.
3. Start with **Needs a look**. Select a row for the full path, what was compared and when.
   **Show in folder** opens the album folder and **Copy path** copies the full path.
   **Save the list…** saves the current filter, including every page, to a new CSV file.
   The list includes full paths. Choose a new name if a file is already there. While a check
   runs you can browse saved results. When every file matched, select **Everything** to see the
   full list.

**Compare with a backup copy of this file before you replace anything.** A difference alone
cannot tell you what caused it. This page cannot repair or replace files.

| Result | What it means |
|---|---|
| Changed by itself | The whole file differs despite the same size and date. A change to tags or artwork can also cause this. |
| The sound differs | The audio portion differs. Sound-only checks cannot detect a tag or cover change. |
| Earlier records disagree | The earlier checks disagree about the same file. BeatNeat keeps them separate. |
| Sound changed on save | The file changed with a save and the sound differs. Check your backup before deciding which version you trust. |
| Sound unreadable | The sound could be read before and can't be read now. Check your backup. |
| Smaller file | The file is smaller. BeatNeat can't separate the sound from the tags. The file might have been cut short. |
| Tags or cover changed | Only the tags or the cover changed. That is normal after a save. BeatNeat can't tell a damaged tag from a changed one. |
| Saved since then | The file and its size or date changed. Without a separate sound record, BeatNeat cannot tell which part changed. |
| Unchanged | The file, or only its sound when that is all the earlier record covers, matches. If the whole file matches, BeatNeat updates a changed date. |
| Could not be read | The file is missing, could not be read, changed during the check or could not be compared by sound. Try again when the file is available and no one is changing it. |
| Everything | Includes first records and files with no earlier record, as well as all other results. |

A locked file keeps its earlier finding. A later tag save or outside move also keeps that
finding for the same Library entry until you compare the song again. If the sound now matches
the record after a save, the new comparison shows **Tags or cover changed**.
If BeatNeat changes a song during the check, the next check shows its new state.

BeatNeat tries a missing or moved file once more at the end. If another program rewrites
the song while BeatNeat reads it, BeatNeat starts that song over. After three such changes it
reports **Changed while this check ran** and keeps the earlier record. Removed songs count as
**No longer in the Library**. Continue keeps the original folders even if you add others.

For one trusted save, choose **Remember this save…**. To use all ordinary saves in the filter,
choose **Use the present files from now on…** and confirm the number. These choices replace the
earlier record and have no Undo, which the question says; your music stays untouched. This includes all pages.
Pause and Continue work during this check too. Each file is read again. If another check
saves a new result while you pause, BeatNeat skips that song even when the two checks show
the same time. If you approved a filter before updating to 0.9.6, preview it again and confirm
the count. Songs already accepted stay accepted. A changed or unreadable sound,
a smaller file whose sound cannot be checked separately and any other finding need a separate
decision.

If you have checked a finding against your backup and trust the present file, select its row.
Select more rows on this page with Ctrl or Shift if needed. Choose **Use selected files from
now on…**. **The earlier record is given up. BeatNeat can't tell any more whether this file
was damaged before.** A file must still match the version you reviewed.

A Rename in BeatNeat retains the record, including after an Apply. A move outside BeatNeat
may need a new record. BeatNeat recognizes its own Apply, lyrics, cover, leveling, trim, repair,
conversion or Undo only where the
completed change record proves the earlier and present bytes. A conversion to another name needs
a retained record of the original.

**Earlier record** shows where BeatNeat got the comparison and **Recorded on** shows the date.
**This page** means an earlier **Remember these files**. **Duplicates** can supply a whole-file
or audio-only record. A completed **Manifest check** can supply a whole-file record. Manifest
checks can reuse an earlier value for an unchanged file, so the manifest date can be later than
the original read. The page looks for those manifests when you start the check.

**Gentle** reads at about 30 MB/s by default, **Normal** at about 100 MB/s, and **As fast as
possible** has no speed limit. Actual speeds depend on the drive. The estimate updates as the
files are read. **Pause after** has no limit unless you set hours for this session. **Pause** keeps
the completed files. After a restart, a time limit or a drive that stops responding, choose
**Continue** to start another session. An unfinished file starts again from the beginning.
If the Library database is busy, BeatNeat tries again before pausing for **Continue**.
**Cancel…** ends the run and keeps results saved so far.

Looking at progress, lists or search results can continue during the check. For playback in
this app, another disk check or a write, BeatNeat closes the song while it waits. It resumes
at the same place if the drive confirms the file’s identity, size and date. On drives without
file numbers it restarts the song. After three restarts it finishes that song in one go.
If BeatNeat needs to save that song, the check lets go and tries it once more at the end.
Playback in another BeatNeat process is independent. Pause the check yourself if needed.

The [automation guide](../automation.md#compare-files-with-an-earlier-record) covers the same
check, filters, agreement and run controls.

## Trim song starts and ends

**Tools > Audio files > Trim song starts and ends** finds songs with:

- a long silence before the music starts or after it ends;
- a piece of the previous or next song, on a recording made from the radio.

You see and hear each place, then trim the songs you choose. Nothing looks or trims by itself, and
Full Auto never trims.

1. **Look.** Choose **Entire Library** or **Selected tracks** (what is selected in Library), then
   **Look for songs to trim**. This reads files and changes none. The list fills while it runs. You
   can pause it and go on later. A file that has not changed is not read again.
2. **Listen.** Select a song. The picture shows the sound around the cut; what goes is shaded.
   - **Play what is removed**, **Play the new start** and **Play the new end** play that part.
   - Drag the line to move the cut. With the keyboard, Left and Right move it a hundredth of a
     second, with Shift a tenth, and Page Up and Page Down a second.
   - **Put back** returns the line to where it was proposed.
3. **Trim.** **Trim selected…** lists every cut, the tags that go with it and the songs that can't be
   trimmed, and asks before anything is written.
   [What a trim changes in a song](#what-a-trim-changes-in-a-song)
4. **Undo.** **Undo this trim…** lists the songs it puts back and asks first; **Undo** in Activity
   does the same. Trimming them once more shows a new preview first. **Esc** goes back, as
   **Back** does.

**When a trim can't start,** because a song or a setting changed while you were asked, nothing is
trimmed. The page names the song and what changed.

**After a crash, a power cut or an error in the middle:**

- A look goes on from the last folder it finished. It loses at most 30 seconds of reading.
- The page says how many songs were trimmed before a trim stopped, and the error if there was one. **Open
  Activity** shows the trim as one row, with one Undo for all its songs and one for each.
- The next start finishes the song that was being trimmed, or puts its original back. While that could
  not be done, such as while its drive is not connected, the page and Activity name the song with the
  same words: the reason, and where its original is in your backup folder.
- When only the Library could not be updated, such as while another program kept it locked, the page asks
  you to scan the song's folder. The song itself is right.

**How sure** says how far to trust a proposal:

| How sure | What it means |
|---|---|
| **Sure** | Exact silence. |
| **Likely** | Near silence, with faint noise in it. Listen before you trim. |
| **Check it yourself** | Something points to a cut, and only you can tell. |

**Another song at an end is always Check it yourself,** whatever speaks for it. So the songs under **How
sure: Sure** only lose silence, also when you select them all.

**A longer start or ending than another copy has proves nothing:** it can be an album version, or the
other copy can be the damaged one. Often it is not listed at all. That other songs of the folder differ
from their copies in the same way proves nothing either: every song of an album can have an opening of
its own.

**When your library has another copy,** it comes first:

- **Compare first:** BeatNeat can't tell which of the two is complete. Compare them.
- **Compare first, with nothing to cut:** this file starts with something that the other copy does not
  have and ends about as much earlier (or the other way round), at least 5 seconds each. What plays
  there is speech, for example, so nothing is cut. The page says how much was measured, and whether the
  other copy is as long as the recording, and so complete.
- A recording that starts with another song often stops before its own ending. The page says so.
  Trimming can't bring that part back; only the other copy has it.
- **Show both in Library** shows the two files. **Open Duplicates** has the duplicate tools.
- **Trim selected…** leaves such a file out. To trim it all the same, select it and tick **Trim this
  file anyway**. The tick holds until you close BeatNeat or the file changes.

**Where two songs overlap,** the cut goes where the other one can no longer be heard. When that is not
certain, a little of the other song stays rather than a note of this one going. An amber line under the
picture, and the confirmation, show how much of this song's own start or end may go with it.

**That it is another song is a guess.** The page says *maybe another song*, and the reasons say what was
measured.

**Left alone,** even with silence or other sound at an end:

- files as long as their recording, unless an end is silent. When another copy shows that both ends are
  moved, the two are shown as **Compare first**, with nothing to cut;
- other versions of a song: any other label in the title or the file name counts, such as "(Intro)",
  "(Album Version)" or "(Extended Mix)" beside the plain title;
- albums that play on from track to track, and the pause between two movements of one work;
- live recordings, medleys and mixes;
- speech at the start or end, also a presenter's, and an intro of only a beat: both can belong to the
  song. They are never cut, and shown at most as **Compare first**;
- silent tracks, songs whose name says that silence belongs to them, and hidden tracks after a pause.

A click or a faint tone in the silence, such as mains hum or a held note, makes it **Check it
yourself**.

**Dismiss** takes a song off the list. The next look does not bring it back, also when the file has
another name or other tags since. **Show: Dismissed** lists those songs, with **Bring back**.

**To read files again,** for example after a network drive was away:

- When files could not be reached during a look, the page says how many. **Look for songs to trim** reads
  them once they are there again.
- **Look again** reads the songs selected in the list, and their other copies.
- **Look in: Files that could not be read** takes all of those. It is there only when there are some.
- **Read them again**, beside **Selected tracks**, also reads tracks that were read before.

| Setting (**Settings > Audio and formats > Song starts and ends**) | Standard value |
|---|---|
| **Shortest silence to report** | 3 seconds |
| **Silence kept at a cut** | 0.5 seconds |
| **Loudest background noise** | -60 dB |

A changed setting applies at the next look, which then reads no unchanged file again.

Only MP3, FLAC, WAV and AIFF files are looked at. Finding other songs needs the audio analysis add-on;
without it only silence is found, and the page says so.

A file that the last scan could not read is counted and named, and nothing is said about its sound. Repair
it, then scan its folder.

## Repair MP4 containers

Audio taken out of a video download can keep a container size that still counts the video
track the downloader removed. Every audio sample is in the file, but the MP4 writer refuses it,
so its tags cannot be written.

Select the M4A or MP4 files in Library, then open **Repair MP4 containers** from either place:

- Library > More, or the track's right-click menu > **Repair MP4 containers…** (Back returns to
  Library);
- Tools > Audio files > **Repair MP4 containers**.

Both open the same page. It uses the [five steps](#the-five-steps):

1. **Audit** reads each selected file and keeps what it finds; no file changes.
2. **Review results** checks the files the repair can correct and says why the others are left
   out. A copy cut short, whose audio is lost, is never "repaired".
3. **Preview** shows the size each file declares and the size it really holds.
4. **Apply…** asks once, then corrects only that size field. Every sample, tag and cover stays,
   both files must decode to identical audio, and the original goes to managed recovery.
5. **Undo…** puts the original back.

Apply does the same repair first for an approved file under **When an approved file is damaged:
Repair it first**. The repair is `audio.repair_mp4_container.preview` and `.execute` in the
[automation guide](../automation.md).

## What a trim changes in a song

A trim cuts silence, or a piece of another song on a radio recording, off a song's start or end.
BeatNeat never does it by itself: you see what goes, then confirm.

**How exact it is**

| Format | What happens | Where it starts and stops |
|---|---|---|
| MP3 | Whole frames (26 ms each) are removed. The others stay byte for byte; nothing is encoded again. | Exactly at the cut in a player with gapless playback. Other players play up to 0.1 s more at the start and 0.03 s more at the end; the preview says how much. |
| FLAC | The kept part is encoded again without loss. | Exactly at the cut. |
| WAV, AIFF | The sound data is shortened. | Exactly at the cut. |

M4A, Ogg, Opus, WMA and the other formats are not supported yet.

**What stays and what goes**

- All tags and pictures stay, your ratings included.
- Values that describe the whole old song are removed, because they are no longer true:
  - loudness values (ReplayGain), iTunes Sound Check and Windows Media Player's volume values;
  - an AcoustID fingerprint stored in the tags. The AcoustID itself stays.
- A length stored in the tags is set to the new length.
- The preview lists each of these. Measure the album's loudness again afterwards if you use it.

**When a file is left alone**

| The file has | Why |
|---|---|
| Chapters, a cue sheet or cue points | Their times would point to the wrong moment. This includes a `.cue` file beside the song that names it, also as `Song.wav` when the song is now `Song.mp3`. |
| Cue points or a beat grid from Serato, Traktor or another DJ program | The same. BeatNeat does not move them. |
| Markers, loops, labels or timers in a WAV or AIFF | The same. |
| Synchronized lyrics, in the tags or an `.lrc` file | The same. They may stay when only the end is cut and every line is still inside. |
| Damage | Repair or replace it first. A cover with a problem is no damage to the audio: it stays as it is. |
| Tags that cannot be read or changed safely | Nothing in them may be lost without saying so. |
| Changed since the cut was planned | Look for the cut again. |
| A recording that begins in the middle of a stream | An MP3 from a stream recorder can start with frames that need earlier data. The message gives the shortest cut at the start that works. |

**Afterwards**

- The original is in your backup folder, byte for byte. **Undo** in Activity puts it back.
  - If BeatNeat has renamed or moved the song since, the original takes its present name.
  - If the song's tags were changed since, undo that change first.
  - If you moved the song yourself, put it back first. Undo says so, and where the original is.
  - If the song is gone, Undo brings the original back.
- The song keeps its file name and its Library entry. Its length and fingerprint are read again, and
  the duplicate tools compare it by the audio it has now.
- What the song was identified as stays, and so does your approval. The preview says so when
  something in Review goes:
  - A proposal still waiting was made from the old audio. Identifying the song again makes a new one.
  - An approval goes only when the file had changed after it. Approve the song again.
- Undo brings all of that back as it was. An approval you gave after the trim stays.
- Plex keeps its ratings, plays and playlist entries, because the file stays at the same place.
- If BeatNeat stops in the middle, the next start finishes the trim or puts the original back.
  - When it cannot, because the drive is not connected for example, Activity says so and names the
    original's copy in your backup folder. Each start looks again.
  - A song you renamed, moved or deleted meanwhile stays as you left it.
- A write-protected song is not trimmed. Remove the protection first.

The operations are in the [automation guide](../automation/library.md#trimming-the-start-and-end-of-songs).
[How the change is kept safe](../data-safety/audio-repairs-and-conversions.md#trimming-the-start-and-end-of-a-song)

## Compare with backup copies

**Compare with backup copies** (Tools > Audio files) answers one question: is any music missing
from the Library? A backup copy (a mirror folder: another drive or a share with the same folder
layout) holds each file at the same path below its Library root, as it was when the copy was
made. Nothing is written by the audit.

- **Audit** lists every audio file of each mirror folder and looks for it in the Library. Each
  file that is missing, changed or empty (0 bytes) gets a class:
  - **Unexpected**: no move, removal or write the app made explains it, or a duplicate's kept
    copy is gone too. An empty file is always unexpected.
  - **Removed by the app**: Library Delete, or an unreadable file sent to recovery.
  - **A poorer duplicate**: removed as a duplicate, and the copy it kept is in the Library.
  - **Gone before the first scan**: the app never saw the file, or it changed before the app's
    first scan.
- Unchanged files and the app's own renames, moves and writes are only counted (the Results tab).
- **Restore.** A removed file whose managed-recovery copy is still there can come back. Unexpected
  files are ticked; removals the app made on purpose wait for your choice. **Preview** plans the
  restore through the recovery's own restore, and **Apply…** asks once before anything moves.
  There is no Undo step: a restore has no Undo of its own, and the restored files are Library
  files again.
- **Pause** keeps what was found; **Continue** goes on from the first file not yet compared. A
  mirror or Library folder that does not answer is left out and named, so a sleeping share never
  makes every file look missing.
- **The scheduled Library manifest check.** The API server checks the Library against its
  previous manifest weekly (Sunday at 03:00 by default). It reports files that became empty and
  audio files gone or changed without a recorded move, removal or write, before the next backup
  copies a loss. Its findings join this list; tick **Run a Library manifest check first** to run
  one now. A scheduled check is an operation run with **Pause**, **Continue** and **Cancel**.

| Setting (Settings > Audio and formats > Damaged and unsupported files) | Key | Default |
|---|---|---|
| **Compare with backup copies: mirror folders** | `backup_compare_mirror_roots` | Empty: the genre repair's mirror folders (this computer's; not in profiles) |
| **Compare with backup copies: matching** | `backup_compare_depth` | By size |
| **Library manifest check: schedule** | `library_manifest_check_schedule` | Weekly |
| **Library manifest check: day** | `library_manifest_check_day` | Sunday |
| **Library manifest check: time** | `library_manifest_check_time` | 03:00 |
| **Library manifest check: missed checks** | `library_manifest_check_missed` | First configured local time after startup |
| **Library manifest check: what it reads** | `library_manifest_check_depth` | Hashes of new and changed files |

## Missing albums

**Missing albums** (Tools > Tags and names) lists the albums MusicBrainz knows for an artist that
your Library lacks. It only reads: it never downloads music and never changes a file, a tag or a
Library record.

- **Start it from an artist.** Right-click a track or an album in Library and choose **Missing
  albums of this artist…**: the tool opens with the album artist filled in and runs. On a
  compilation's track it uses the track's artist; a Various Artists album has no such item.
  From Tools, type the artist as your Library names it and press Enter.
- **Which MusicBrainz artist.** The one your matched files name, else the one MusicBrainz
  artist search whose name is the artist's. When several artists share the name, the results
  list them: select the right one and choose **More > Use this artist**.
- **What "in your Library" means.**
  - Your matched files belong to the release group: their applied MusicBrainz match, or the
    approved choice of their current research, names it.
  - Or, for an album of the artist whose files are not matched yet, the release group has the
    same title. Case, accents, punctuation, "&" for "and", a leading "The" and a qualifier such
    as "(Remastered)" are ignored. **Missing albums: count a title match** turns this off.
  - Such an album counts as one release group of its title: the single, the EP or the album as
    its track count suggests (1-3, 4-6 or more tracks), then the one released nearest its year.
    The others of that title stay missing, and their Why names your album.
  - The artist's albums are the albums whose album artist, or track artist without one, is the
    artist, as the Albums view groups them.
- **Release types.** Interviews, audiobooks, spoken word, demos, DJ-mixes, mixtapes, remixes
  and field recordings are Other. An album MusicBrainz marks Live or Compilation is Live or a
  Compilation (a live EP stays an EP). The rest are Albums, EPs or Singles. The results are
  sorted by release type (the Release type column); sorting by another column changes that.
- **Filters.** Release types, a year range ("1990-1999", "1990-" or "1994") and official releases
  only or all releases. **Show the albums you have too** lists your release groups as well, with
  how each was matched.
- **Run.** The discography is read 100 release groups at a time from the MusicBrainz mirror when
  one is set, else from musicbrainz.org at its rate limit, with the percentage and the time left.
  **Pause** ends it between pages. When MusicBrainz does not answer, the run pauses the same way
  and the Results tab says why. **Continue** goes on with the filters it started with (when the
  filters shown changed since, the results say so: start a new check to use them), and
  **Cancel…** (it asks first) ends it. The pages read are kept in the cache (in memory while this window only reads), so
  Continue and another filter do not download them again.
- **Export.** **More > Export as CSV…** saves the listed report as a CSV file (artist, type,
  title, first release date, release group ID and link, whether your Library has it and how),
  with the filters of its run and without reading MusicBrainz again. Only a run that read the
  whole discography is exported: until one has, Export says so (before any run, that the check
  must run first), and a stopped run never leaves part of an export. The file is UTF-8
  with a byte-order mark, so a spreadsheet shows accented titles.

| Setting (Settings > Identification and research > Research) | Key | Default |
|---|---|---|
| **Missing albums: release types** | `missing_albums_types` | Albums and EPs |
| **Missing albums: official releases only** | `missing_albums_official_only` | On |
| **Missing albums: count a title match** | `missing_albums_title_match` | On |

## Approvals put back by a failed Apply

Before 0.8.62, a Bulk Apply that stopped part-way put every file it had written back from its
verified backup, but left each file's approval marked as used. Review then showed the file as
applied and no longer offered it to write, though its tags were never written. **Tools > Tags and
names > Approvals put back by a failed Apply** gives those approvals back.

- **What it lists.** Each file whose approved write the journal shows committed and then put
  back by the failed batch, or by transaction recovery, with nothing newer about it. Each row
  shows the file, its artist, what was approved and why it qualifies, for example "A Bulk Apply
  of 23 files wrote it (file 6 of 23), stopped at file 18 and put it back from its verified
  backup".
- **Checked on disk.** The tool reads each file and compares its SHA-256 with the journal's, from
  before the Apply. When Apply had repaired the file first (a final-frame trim, for example) and
  put the repair back too, the bytes from before the repair count, if the journals prove that
  this Apply ran it and undid it. Without that proof the file is left out.
- **Left out, with the reason.** A file in doubt is shown but cannot be ticked:
  - a newer decision exists for it: an approval, your own values, a Keep, a hold, a rejected
    release or any other choice, made by you or an agent, in the window, the browser or through
    automation, also when the file has no current research;
  - it was written, researched, confirmed for Apply, moved or removed again since;
  - the file changed since its write was put back, or nothing proves that it did not;
  - the batch that wrote it still needs transaction recovery (use Check and resolve first);
  - you undid the write yourself with Undo: that was no failed Apply, so its approval stays used.
- **File no longer in the library.** A file removed to managed recovery, or gone from disk, is
  listed apart, with no action.
- **Give back….** One confirmation for the ticked files. Each file's proposal is selected again
  and the file is approved and ready to write in Review, as after any batch that stops now. Only
  the database changes: no file is written. Each file is read again just before its record
  changes: one that changed since the preview, or got a newer decision, is left out with its
  reason. An error of one file leaves out that file only; one that every file would meet (another
  process writes, a busy or failing database) ends the run. **Cancel** in that confirmation says
  **Cancelled** and changes nothing. Undo is there for what was given
  back. Apply the files in Review as usual. While the window is read-only and the automation
  server writes, approve them again before you apply them through the server: their earlier
  approval was used by the write that was put back.
- **Undo….** Marks the approvals as used again and gives each record back exactly what it held,
  while nothing about the file changed since: its record, its proposals, its bytes and its
  decisions. Otherwise the file stays as it is, with the reason, and a fresh approval is never
  lost. Files whose give-back you undid are still listed, and no longer announced.
- **The notice.** When there are any, Home's Configuration and health shows a one-line notice
  with **Show the files…**, which opens this tool. It is information, not a failure.

The HTTP API, MCP and the command line have the same preview, give-back and Undo:
`review.rolled_back_approvals.preview`, `.execute` and `.undo`.

## Check matched tracks against MusicBrainz

MusicBrainz's editors keep correcting titles, artist credits, albums and release dates. Open
**Tools > Tags and names > Check matched tracks against MusicBrainz** to bring those corrections
to tracks that were matched and written earlier.

- The window says how many tracks are matched to MusicBrainz, how many are due, where the
  requests go (your MusicBrainz mirror, or musicbrainz.org at one request per second) and about
  how long the check takes. Its first step is **Ready to check**: the check always reads every
  due track. When the counts can't be read, the window says why and tries again after 15
  seconds.
- **Check matched tracks** reads each due track's recording from MusicBrainz as it is today. The
  line under the bar says whether the check runs in this window or on the background server.
  **Pause** ends the check before the next track; **Continue** checks the tracks left, and
  **Cancel…** (it asks first) ends it and discards its place; while it is paused, **Check
  matched tracks** is unavailable, so cancel first to start over. Closing the window leaves the check running: Home lists it with the same controls, and
  opening the window again shows it. Closing BeatNeat pauses it first; after a restart, Home
  lists the paused check and Continue goes on with the tracks left.
- Each difference goes to Review as a normal proposal. **Open Review** shows them. Nothing
  changes until you approve and apply a proposal there, with its preview and backup.
  Undo needs the backup, which BeatNeat keeps by default.
- A track with no difference gets no proposal. A field you changed yourself (in Review, even
  only its capitals, or with the tag editor) is never proposed over, and a change you rejected is
  not offered again until MusicBrainz changes it again, also after the cache is pruned.
- A track whose MusicBrainz data of the match is not stored gets no proposal the first time:
  the check records MusicBrainz's data, and the next check compares with it.
- A recording MusicBrainz merged or removed is listed in the check, never proposed; research of
  the track finds its current recording.
- The desktop checks the whole Library. Selected tracks, a folder or an album can be checked
  through the automation interfaces (`library.musicbrainz_recheck.start` with a `scope`).

**Check matched tracks after** (Settings > Identification and research > Research) decides how
old a match must be before it is checked: 90 days by default, or every match. A match counts
from its approval or from its last check.

## Read cover facts

Albums can flag an album whose cover is small, or whose tracks embed different pictures, once it
knows what each track's picture is: its size, its type and a fingerprint of the image (the
**cover facts**). **Read cover facts** reads them. Open it from **Tools > Tags and names > Read
cover facts**, or from the offer Albums shows while the facts are missing.

- The page shows the [three steps](#the-three-steps-of-tools-that-only-read) and says how far
  your Library is covered: **Covers read for 120,345 of 147,907 tracks · last read today 22:10**.
- **Read cover facts** (or **Read the remaining 27,562**) reads every track that has no facts for
  its current file. Only the picture in the file's tags is read, never the audio, and no file
  changes. BeatNeat skips tracks with current facts. After the change to how oversized Matroska
  pictures are reported, it reads Matroska and WebM files whose tag was unreadable once
  more. Other facts stay current. When every track has cover facts, the button is
  unavailable and says so.
- The line shows the progress and the time left: "Reading cover facts · 4,210 of 27,562 tracks
  done · 15% · about 6 min left".
- **Pause** ends the read after the tracks being read. What was read is stored, and the read lets
  go of its workers. **Continue** (the same button) reads only the tracks still missing.
- A paused read is kept, also after you close BeatNeat. At the next start the activity strip
  and Home offer its **Continue**. While it is paused, **Read cover facts** is unavailable:
  **Continue** goes on, and **Cancel…** first starts over.
- **Cancel…** asks first, then ends the read and forgets its place. What was read stays stored,
  so the next start reads only the rest.
- Leaving the page does not stop the read; closing BeatNeat pauses it. When the read ends, a
  message says how many tracks were read.
- The read runs in this window while it holds the database writer, else on the automation
  server, like the automation interface's read.
- While BeatNeat writes files (an Apply, Full Auto, a removal), the read waits between tracks,
  so the two never compete for your music drive.
- Each read is one row in [Activity](activity-undo-and-recovery.md#activity) under **Scans**: "Reading cover facts finished".
- A scan already reads each new or changed MP3's tags, so it records that file's cover facts too
  (**Settings > Library and scanning > Folders and scanning > Cover facts during scans**); FLAC, M4A and other files wait for
  the next read.
- **After a write.** Every write changes the file it writes (Review, Full Auto, batch writes, the
  tools, conversions, Undo, restores), so its cover facts no longer describe it: they are kept,
  marked as changed, and read again by themselves right after the write, in the background (the
  picture in the tags only, never the audio). Until then Albums leaves those tracks out of Small
  cover and Mixed covers, and the count line says so: "3 tracks changed since their cover facts
  were read". **Settings > Covers and art > Albums view > Cover facts after writes** (advanced) can leave
  them for **Read cover facts** instead. Only a window that may write reads them (it holds the
  writer lease, outside Safe Mode); a file that cannot be read is tried again after it changes.
- Tracks whose file could not be inspected at all (a damaged, zero-filled file) have no picture to
  read: they are not counted and never selected.

How long it takes: the first read of a large library on a network drive takes roughly an hour for
about 150,000 tracks with two files at once (**Cover facts: files read at once**, 1 to 4), and
much less on a local disk. After that only new and changed tracks are read.

| Setting | Key |
|---|---|
| Cover facts during scans | `cover_facts_at_scan` |
| Cover facts: files read at once | `cover_facts_read_workers` |
| Cover facts after writes | `cover_facts_at_write` |

## Worker processes and the network share's reads

Classifying every track (the content-class audit) and reading the tags of the files a scan finds
use several processor cores: the work runs in worker processes, at below-normal priority, while
the program writes their results itself, in order. On a 146,000-track library the content-class
audit took 17 s instead of 68 s; a first scan of 31,000 new files 142 s instead of 249 s, and a
rescan 13 s instead of 31 s. Both settings describe this computer and are not exported with a
settings profile.

Review also uses workers to load a large queue. If a worker stops unexpectedly, BeatNeat
keeps the finished results and tries the remaining work once with new workers. If another
worker stops, a separate helper checks the unfinished groups. If a group stops the helper,
a new helper checks each half until it finds the file.
If a file stops its own helper, a scan, measurement or audio check lists the file as
unreadable and continues with the others. You can retry the failed file. A task that needs
every result stops and names the file or item. If the helpers cannot restart, try again.

| Setting | Key |
|---|---|
| Worker processes (Automatic: the physical cores minus two) | `worker_processes` |
| Network share: files read at once (8) | `nas_read_lanes` |

**See also:** [Repairs of earlier writes](../data-safety/repairs-of-earlier-writes.md) · [Using BeatNeat with AI](../ai-and-cli-examples.md) · [Automation](../automation.md)

**[User guide](../user-guide.md)** · Previous: [Activity, Undo and recovery](activity-undo-and-recovery.md) · Next: [Plex](plex.md)
