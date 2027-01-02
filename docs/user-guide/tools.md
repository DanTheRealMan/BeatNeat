# Tools

**[User guide](../user-guide.md)** · Previous: [Activity, Undo and recovery](activity-undo-and-recovery.md) · Next: [Plex](plex.md)

**Tools** (`Ctrl+5`) groups tools by what you want to do. Every tool
checks first and writes nothing until you apply. Most tools have [the new tool
page](#the-new-tool-page). A few have a page of their own:
[which page each tool has](#which-steps-each-tool-uses).

When a running job holds an action, its tooltip or status message names the job. A read-only
window names the process that holds writing. If the local server has not answered, choose
**Check the server**. When it answers, you can choose
[Take over writing…](automation-server.md#taking-over-writing-from-the-server).
Integrity check, Audio leveling, BPM and key, Mood, Trim and Format conversion save their
readings or plans. In a read-only window their start buttons stay off. If offered, use
**Switch this window to writing** before starting.

## Library check-up

The check-up reads what BeatNeat already knows about your tracks and lists what the tools would
fix. It opens no music file and changes nothing.

Choose **Show findings** above the tools to see the results. Choose **Hide findings** to
close them. The date and song count belong to the last completed library check. A single
tool can have a result even before that first check.

Use **Check again** to check **What changed**, check **Everything**, start a **Deep check**
or **See all checks**. The last choice opens the full check-up page.

### The findings

Damaged or missing music comes first. Home, **Need you** and **Show findings** count the
same results. Two checks that open the same tool share one line. A group of duplicate
copies counts as one group, even if you have more than two copies. Past removals are history.
With six or more results, choose **Show all** to see the ones after the first four.

Open a result to see what you can do. During a check the earlier results stay in place.
Follow the progress above them or on the activity line. A check that missed files cannot
tell you everything is fine.

On the full check-up page, **Review** opens a tool and Back returns to that page.

- **out of date**: files changed after that check, or the tool did its work since. **Check this
  again** opens the tool and checks again. A tool that waits for you before it checks has **Open**
  instead.
- **Check again** as a tool's result: its saved number counted other files, for example because you
  added or removed a folder or changed the junk genres. It is not shown any more.
- **Files changed since this check**: the number of files added, changed or removed since the
  last whole check-up.
- **Suggestion**: the newest accuracy report says the confidence model fell behind. **Preview
  refit** opens the refit preview. Nothing changes until you apply it. The line leaves when a refit
  is applied, or when a later report keeps up with the target. See
  [The accuracy report](the-desktop-app.md#the-accuracy-report).

### Under the list

- **Tracks without a cover**: the button beside them shows them in Library. Select the ones you want
  and choose **Write a cover**. A note counts the tracks whose tags have yet to be read.
- **All clear**: checks that read everything and found nothing.
- **Not every track checked**: checks that found nothing, but some tracks were never checked, such
  as new ones. The button names the tool and the number, and opens the tool.
- **Out of date**: checks that found nothing, but files changed since. Click one to open its tool
  and check again.
- **Not checked here**: tools that measure audio (Audio leveling, BPM and key, Mood), tools without
  a saved check and tools that are turned off.

**Nothing needs you** appears only when every check of the whole library ran, read every track and
found nothing, and no file changed since. Until then the page says **Nothing found so far**, and how
many tools checked the whole library as it is now.

**Small covers** are albums whose artwork measures below the size threshold. The check-up never
decodes audio, but a saved result of **Full decode check** can appear among the findings.

### When it runs

It starts in the background when you first open Tools, and again after scans while the desktop is
idle. To run it only on request, choose **Never automatically** in **Settings > Appearance >
Appearance > Library check-up**.

You can go on working while it runs. The list fills as each check finishes. **Pause**, **Continue**
and **Cancel** are on the page and in Activity.

When this window only reads, the background server runs the check-up while it writes: choose
**Ask the server to check now**. When nothing writes, **Check again** asks whether to switch this
window to writing.

### The deep check

The deep check takes longer: hours, or a day or more when many tracks are on a network drive. It:

- reads cover facts and decodes the tracks that are not verified yet;
- compares the configured backup copies;
- checks written tags, format mismatches, artist names and folder artwork;
- checks Plex artist items and duplicate albums when Plex is set up.

It saves what it finds and changes neither music nor Plex. **Deep check…** asks first. The question
says:

- how many tracks it reads from start to end and how many covers;
- how many recovery folders it compares;
- where it runs: in this window, or on the background server;
- how long the reading takes at the speed of the last deep check, when that is known.

Only one deep check runs at a time. When one runs already, also on the server, the page shows that
one. Continue goes on where Pause stopped it, also after you closed BeatNeat. **Check again** runs
the ordinary check-up while a deep check is paused.

To run it every week, choose **Change in Settings** and pick an hour on Sunday. It is off at first.
The automation server starts it in the two hours after that time. While the desktop holds the
writing, the page says that it is due and **Check now** starts it. After those two hours it waits for
the next Sunday.

### For automation

View the saved overview with `beatneat automation call library.checkup.summary`. Automation clients
can submit `library.checkup.run` as a job and pass `deep: true` for the deep check.

## The tool list

The four groups hold 14 tools. Filters count each tool once, even when several choices
match on separate lines. The shortcut to **Duplicates** opens its own page and does not
add to the count. All four groups start open. Choose a heading to fold or unfold that group.
**Show** also lets you fold all groups, show descriptions or filter by status and impact.
In **Activity**, choose **Repair earlier changes** and then **Restoration settings**
to see how BeatNeat restores genres and comments. Each link takes you to its setting.
BeatNeat remembers open findings and folded groups. A window that only reads remembers
your choices until you close it.

| Group | Tools |
|---|---|
| **Covers, names and genres** | Folder artwork, Write a cover, Artist names, Genres |
| **Files and sound** | [Integrity check](#integrity-check), Full decode check, Files that changed by themselves, [Repair files](#repair-files), Files named as another format, Compare with backup copies, [Sound workshop](#sound-workshop), BPM and key, Mood |
| **Songs and albums** | Research, Missing albums, [Duplicates](duplicates.md), [Split albums into songs](#split-albums-into-songs) |
| **Plex and players** | Sync to Plex, Plex artist items, Duplicate albums, [Playlists](plex.md#the-playlists-page), [Media servers](media-servers.md#the-media-servers-tool) |

Try **Where is my tool?** or search for an earlier name. For example, search for
**Format conversion** or choose **Convert** under Sound workshop. Search for **Build or update**
or **Check Plex repeats** to open that task in Playlists. With Plex off, you can still export
playlist files. Each repair has its own preview and approval.

Click a row to open the tool. The up and down arrow keys go through the list and Enter opens.

In **Review**, open **Other lists** and choose **Give back lost approvals**.
You can also search for it in Tools, even after Undo.

In **Activity**, choose **Repair earlier changes**. The **Release IDs**, **Credits**
and **Copied comments** tabs each keep their own choices. You can still open them
from **Library > More > Tags and names**. Open **Restoration settings** in Activity to
choose what to restore. To work on selected songs, choose them in Library first. Check
the folder name and drive if BeatNeat cannot open the folder you chose.
BeatNeat first checks its earlier writes to find which files to compare. If none of the
selected files has an earlier write, the tool lists up to 200 names without offering a repair.
You can cancel while it reads those records. The **Release IDs** question shows which album the IDs
belong to now and after the repair. Open the details to compare the IDs and other fields.

### Filter the list

Combine an impact, a status and search words. **Clear filters** restores your open groups.
Back returns to your results. **All** counts the tools in the four groups.

- **Need you** shows tools with results to look at, including tools you can find by an older name.
- **Never run** means there is evidence of no run. **No history** means the result is unknown.
- **Read only** tools may record findings in BeatNeat.
- **Recently used**: the last eight tools you opened.

In a narrow window, use **Show** to filter long lists of results and **Task** to
choose a Kodi task. Choosing a task opens its controls without running it.

In **Media servers**, the list beside **Settings for this tool** shows which connections are
on. Pick one to open its settings. For Kodi, **On** means at least one device is enabled.
When you open a Kodi or JRiver task, the link goes straight to that server's settings.

To refresh one set of changes, choose **Refresh** and **One write**. Search the last seven days
of file changes by artist, file or date, or paste the receipt ID from Activity.
**Check** verifies the selected receipt and shows which servers can use it. Folder
browsing keeps its own choice.

In **Plex artist items**, type part of a name or choose one Plex entry from the saved list.
Use the arrow keys and Enter to choose, Esc to dismiss, and a semicolon to start another name.
A comma stays part of the name. Clearing the field selects all artists. Choose **Check**
to read Plex. If the list is empty, a check can fill it. **Duplicate albums** uses the same
picker. It checks your choices against Plex again before comparing albums. When typing
a name there, use the full spelling. Choose a specific entry if several artists share it.

### Find a tool

Press **Ctrl+K** on any page and type a name or a task, such as *bpm* or *loudness tags*. Enter
opens the first result, the arrow keys choose another and Esc clears the search words. When
nothing matches, the page suggests the closest tools and searches Help for your words. Enter opens
the closest tool when there is only one. While a tool is open, choose **Tools** again in
the side menu to return to the list.

### While a tool runs

A line above the list names the tool that runs and how far it is. Its button goes back to the
tool. One tool runs at a time. A tool you open meanwhile opens when the running one finishes; choose
**Don't wait** to stop waiting.

For a change that must cover a whole list, use **Choose the whole list** or **Clear the
choice**. You still see the proposed changes before you confirm. If the tool starts a
server job, wait for the result on the page or look in Activity. The tool checks the
whole list again after the server reports completion. A cancelled update can leave changes
behind. Check again to see what went through.

### What a badge says

| Badge | Meaning |
|---|---|
| **Never run** | No check of everything is saved. The check of a folder, one artist or chosen tracks does not count here. |
| **4 to fix**, **4 to review** | The last check found something. |
| **Fine · 1 week ago** | The last check read everything and found nothing. |
| **2 not checked** | The last check got no answer for two of them, for example because a drive was away. Check again when it is back. |
| **2 never checked** | The check found nothing, but two tracks were never checked, for example because they are new. |
| **Check again** | An earlier version of BeatNeat saved this result without saying whether it covered the whole library. |
| **3 can't be put right here** | They are not right, but this tool can't repair them. Open the tool to see why. |
| **Checked 12/3/2026 · files changed since** | Files changed after the check. Check again. |
| **1 damaged** | A file is damaged. |
| **Last update · 2 h ago** | The last Plex sync, and when. It can have been for a few tracks only. |
| **Last repair**, **Last merge**, **Last conversion**, **Last run** | When the tool ran last. |
| **Select tracks first**, **Select one track first** | Select them in Library, then open the tool. |

A tool without a badge keeps no result to show.

Fold a group to see how many tools need you or have never run.

### Before Plex is set up

The Plex group lists the tools that work without Plex. **Set up Plex** opens its settings; the
other tools appear after that.

### Notes on some tools

When you choose **Selected in Library**, the Scope step in Genres, Read cover facts and
Check matched tracks against MusicBrainz shows how many tracks you selected. The cover
tool reads those tracks again, even if they already have cover facts. MusicBrainz checks
only selected tracks that have a match and meet the age you chose.

**Read cover facts** and **Full decode check** show the scope, read progress and results on
the Tools page. A running cover read or decode continues when you return to Library or Home. Pause, Continue
and Cancel remain available when you reopen the tool. In the Full decode check results, **Replace
from backup…** opens its own exact preview and confirmation for the selected damaged files.

An old name still finds its tool. **Integrity check** and **Check files again** are now
[Integrity check](#integrity-check). **Repair final frames**, **Repair MP3 duration headers**,
**Repair FLAC files** and **Repair MP4 containers** are now [Repair files](#repair-files).

Search for **Loudness tags** to open **Audio leveling** with **Tags only** selected. Search for
**Sync a folder to Plex** to find [**Sync to Plex**](#sync-to-plex). The earlier Library shortcuts
still open their original workflows.

**Playlists** takes out repeats, shuffles a playlist or keeps songs by one artist apart, in Plex and
in playlist files. **Build** on the same page makes a playlist from rules, selected tracks or an M3U
file. See [The Playlists page](plex.md#the-playlists-page).

In Library, right-click one song or one album and choose **Plex music sidecars**.
For an album spread across folders, choose a song in the folder you want.
BeatNeat checks the song's album or artist folder when it opens and shows
each field in the file now and after. A sidecar that is there already is replaced only with its
tick. Undo is available in the tool and Activity. See [Plex music
sidecars](plex.md#plex-music-sidecars).

**Media servers** has a tab per server. **All servers** shows what waits for each one and
refreshes them after recent verified writes, one exact receipt from Activity or the recent
changes inside a folder. **Kodi** saves album covers, repairs playlists, refreshes cached pictures
and cleans the library. **JRiver** repairs the playlist places of removed copies. **Check** sends
nothing, and music files stay as they are. See [The Media servers
tool](media-servers.md#the-media-servers-tool).

In **Duplicates**, choose **Songs that sound alike** to compare fingerprints. **Same song twice**
takes you back to the duplicate groups. **More > Fingerprint look-alikes** still opens the same
page with **Back to Duplicates**.
Choose **Duplicates** in the left menu, or use the Library's **More** menu, to see the groups and patterns.

You can switch between the two parts of **Duplicates** or **Research** without losing your
place. **Convert**, **Level the volume** and **Trim** also keep separate choices in **Sound
workshop**. While BeatNeat counts songs, you can choose what to work on. **Counting…** means
the number is still unknown.

Right-click a result whose row is a file (Release IDs, Credits, Copied comments) to play it, open
its folder, show it in Library or Review or copy its path; a duplicate group's row offers its
copies; a row with other values offers them as "Use “…”" (see [Right-click
menus](the-desktop-app.md#right-click-menus)). Plex artist items list Plex items, not files, so
their rows have no track menu.

For **Format conversion**, **Last run** gives the date of the latest completed run. Open
**Operation runs** to see which files it converted or left out. A more recent FLAC preset
result shows its own status, including a failure or Undo. For **Audio leveling** and **BPM and
key**, **Operation runs** shows how far a run is.

## Genres

**Genres** (Tools > Covers, names and genres) repairs genres that are junk, missing or spelled in more than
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
- **Check** compares every track with these rules. It writes nothing. **Cancel** ends it and shows
  what it read so far.
- **Read every genre** appears when an older version read only the first genre of some tracks. Do
  it first: the check finds more.
- **What the check left out** is counted below the result: tracks that could not be read at the last
  scan or were not there, tracks without a genre when your settings leave them out, and questions that
  MusicBrainz did not answer. "Every genre already follows the rules" appears only when nothing was left out.

### Decide by group

The check shows a card for each kind of fix. A card has the number of tracks, the commonest changes
and where the genres come from. Only kinds that hold a track get a card:

| Card | What it holds |
|---|---|
| **Junk genre** | A placeholder such as Unknown or BadMusic |
| **No genre** | An empty genre |
| **Spelled another way** | A spelling your library uses less often |
| **Two names for one genre** | A name in your **Genre merges** |
| **Several in one value** | Genres joined in one value, such as Rock; Blues |
| **Describes, not a style** | A descriptor (Live Performance, Ballad) or a decade such as 80's |
| **Holiday** | A Holiday whose holiday is clear from the album or title |
| **Lost by an older write** | [Genres an older write lost](#genres-an-older-write-lost) |
| **Left alone** | Tracks no repair writes, with the reasons |

- **Tick** the groups to repair. All are ticked except **Holiday**, because that genre is right for
  most people. **Tick all** changes every tick. When your backup setting keeps no originals, no
  group is ticked for you: such a repair can't be undone.
- The real genre comes from **MusicBrainz** (the identified recording or release), the **earliest
  backup** (the tags of the file's first backup) or a **mirror copy** (Genre repair: mirror
  folders), in the order of **Genre repair: sources**.
- **Genres from** shows and repairs the tracks of one source only. Ticks of the groups it hides stay.
- The bar shows how much space backups need and how much room the drive or the recovery
  folder limit allows, whichever is smaller.
- **Genre rules in Settings** opens **Junk genres** or the rule for ordering genres,
  depending on which check you chose.

### Look at a group

**Look at** lists the tracks of a group in pages. The pane beside them shows the genres now and
after, the source and its evidence.

In a ticked group, clear a track's tick to leave it out of the repair. Check the number
of tracks and the names in the question. After the repair, **Written** marks the songs
that changed and **Current genres** shows what was saved. The Undo question identifies
the batch by time, number of files and the first few songs.

- **Genres this track gets** holds the genres in order. The first is the main genre. The arrows
  move a genre, and the cross leaves it out.
- **Add** offers the other genres found for the track. With **Genres per track: One genre** the
  button is **Use another** and replaces the genre.
- **Undo my choice** goes back to the genres the check found.
- Your choices stay until the next check. The repair takes those in the ticked groups.
- **Groups** (or Escape) goes back to the cards.

### Repair, Pause and Undo

1. **Repair … tracks…** reads the tracks of the ticked groups again.
2. One confirmation shows examples from each source and the backup space. It names every track
   when the repair can't be undone.
3. After you confirm, BeatNeat verifies a backup of each file and writes the genres in batches.

- **Progress.** The line shows the share of the whole repair and the time left: "31,700 of 85,738
  files done · 37% · about 1 h 20 min left · done around 15:40" (time paused does not count). You
  can look at the groups while the repair writes.
- **Pause** waits for the batch being written and keeps the rest. **Continue** goes on with the
  confirmed repair. **Cancel…** asks first, ends after the batch and discards the rest. Finished
  changes stay in place.
- **Undo last batch…** stays on the page, also after a new check. Every batch also has its Undo in
  Activity. With **Database history only**, BeatNeat saves the old tags for Undo unless you
  chose to keep the whole file under **Frames-only write backups**.
- **The next group** needs no new check. Only the groups you repaired wait for one; the others keep
  their ticks and your choices. A repair reads every track again before it asks. After its Undo a
  group is ready again, without a tick.
- **Plex** updates after each batch when enabled. During that wait the page and Activity
  show how long Plex has taken. Once the last group is done, check again to see what remains.
- **Back to Tools** leaves a running repair in the activity strip. Closing BeatNeat pauses it after
  its batch.
- **A window that only reads** can look at the groups and their tracks. **Check** and **Repair**
  ask whether to switch the window to writing.

One file never stops the repair:

- A file that changed since the check is left alone.
- A file whose path is too long to keep is renamed to fit (or, under **Leave it and skip the
  file**, left out). The confirmation lists those files before anything is written.
- A file that can't be written is left out on its own. The result counts these files, and **See
  them in Activity** opens the row that lists each with its reason. **Continue** does not try them
  again unless the file changed since.
- A refusal for the whole run (the recovery folder is full, another program holds writing, Plex is
  down) stops it. **Continue** goes on once it is fixed.
- After a repair that broke off, the page says how many tracks were changed before that. Activity
  lists them with their Undo.

### The order of several genres

Choose **The order of several genres** under **Fix** to find tracks whose narrower genre could come
first, such as Shoegaze before Rock. After you change **Fix**, **Check again**: the result shown is
the one of the earlier choice, and **Repair** waits.

- Set **Genre order** to **More specific genres first** first. Until then **Check** is off and says
  so.
- The check uses MusicBrainz's subgenre relationships and keeps every genre of the track.
- It says how many tracks need **Read every genre** before their order can be checked.
- A repair reads the complete list in each file again and writes the new order in place.

### Genre settings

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

- **Check** finds tracks with fewer genres than their earliest write's journal or backup records.
  They are in the group **Lost by an older write**, with the genres to write back in their old
  order and the date of the write.
- A track that still has the old first genre is proposed. A track whose first genre changed since
  is listed only, because a later write may have changed it on purpose (**Genre repair: genres an
  older write lost**: **Also when the first genre changed since** proposes those too).
- They are repaired like every other group: one confirmation, a verified backup and
  **Undo**. The automation operation `library.genres.loss_audit` lists them on their own.

## The new tool page

Check the results before making a change. The [tool list](#the-tool-list) groups related
choices together. For example, open [Sound workshop](#sound-workshop) for Convert,
Level the volume or Trim.

For [songs that sound alike](duplicates.md#fingerprint-look-alikes), open **Duplicates**.
For a lost approval, open **Review > Other lists**. For a repair to an earlier write,
open **Activity > Repair earlier changes**.

**Apply…** shows the proposed changes and asks for confirmation.

1. **Scope.** Choose what to look at, for example a folder.
2. **Check.** Reads and lists what it finds. The line above the results says when it ran and what
   it read. **Pause**, **Continue** and **Cancel…** stand beside it, on the job bar and on the
   activity strip, where the tool can do that. A paused check keeps what it found.
3. **Review.** The buttons above the table (**To repair 9**, **Already right 200**) show one kind
   of result at a time, each with its count. The table shows what changes. Select a row to see
   why, beside the table. Tick the rows you want.
4. **Apply.** The amber button names the result: **Repair 9 files…**. It first plans exactly the
   ticked rows (**Cancel** ends that and keeps your ticks), then shows every change and asks once.
   Nothing is written before you confirm. When the button is off, the reason is beside it.
   **Can be undone** beside the question's title means that every listed change has an Undo.
5. **Done.** The result, the next step if there is one, and **Undo…**. A Plex merge has no Undo.
   Its question says so, and you confirm that you know. The question before an **Undo…** lists
   what goes back, when the page knows all of it.

For file changes such as repairs, trimming and filling mood or BPM and key tags, the question
names the first five files. Choose **Show all files** to see a longer list with the folders.
Afterwards the names on the result card are the files that changed. A file left out of a
change or an Undo is separate. If the list changes while you are deciding whether to undo
a batch of tags, choose Undo again to check the new list.

- **Amber** marks everything that changes something outside BeatNeat's own records: your files,
  Plex or a media server. Everything else is indigo. The labels beside the tool's name say what it
  changes.
- Repairs to credits, copied comments, release IDs and files named as another format take
  all the files you ticked. Check the complete list and confirm once. If a part stops, check the remaining files again.
  **Undo** on the tool page restores the completed parts together. In Activity, undo each
  part separately, starting with the newest.
- Artist names takes 64 artists. Genres repairs every ticked group in batches.
- After **Apply…** or **Undo…** only what it changed is read again, so the next ones are ready at
  once. The line above the results says how many changed since the check.
- A row that **Apply…** did not change comes back without its tick. Select it to see why. Tick it
  again if you still want it.
- When you stop a check, **Review** says **Not finished**. The rows listed so far stay.
- **What you name is listed.** In the tools that compare names, tags or files, type a name, select
  tracks, or choose a folder with up to 200 songs. The list then starts at **All**, with a line for
  each:
  - what needs something, as usual;
  - what is right, with a green check mark;
  - what BeatNeat can't find, with the reason. The pane beside it offers names that look like the
    one you typed.
- **A folder that isn't there** is named, for example "`D:\Music\Old` isn't there". Check its name,
  and whether its drive is connected.
- **2 not checked** means that BeatNeat got no answer for two of them: a drive was away, or a file
  could not be read. **3 can't be put right here** were checked and are not right, but this tool
  can't repair them. **Show only what is left open** lists them with the reason.
- When a drive or a shared folder was away at the last scan, the page says how many of its songs the
  check can't see, before you start and in the result. No tool calls everything right then. Connect
  the drive, scan, and check again.
- **1 file is no longer there** counts files that you deleted or moved. There is nothing to do for
  them.
- When you choose another folder or option after a check, the results are out of date and
  **Apply…** is off. Choose **Check again**, or go back to what you had checked.
- A ticked row that another button or a filter hides is not applied. Artist names applies it too:
  the number of chosen artists counts all of them.
- In a read-only window a line says who writes now. **Apply…** asks to switch before it plans.
- **With the keyboard:** Tab goes down the page from part to part, through the results to
  **Apply…**. The arrow keys move inside the results, the buttons above them and the scope cards.
  Space ticks a row. After a check the focus is on the results, after Apply and Undo on the
  sentence that says how it ended. When you went elsewhere meanwhile, it stays where you are and a
  screen reader says the result.

**A tool whose results wait in Review** (Research, Check matched tracks against MusicBrainz) has
three of these steps: Scope, Check and Review.

- A card says how many proposals wait in Review and what they change: how many titles, artist
  credits, albums and release dates, each with an example.
- **Open 9 in Review** shows those proposals under **To decide**. Research lists results
  from previous runs separately under **From earlier runs**. You can make missing fingerprints
  before starting. During the cancellation question the next lookup waits for your answer.

### More on every tool page

- **More** beside the buttons holds the tool's other actions. One that writes stands in amber after a
  line. It shows what it will do and asks first.
- **More about this tool** opens its page in Help.
- **In a read-only window** you can still check, and run the actions that only read, such as **Show
  earlier merges**, Missing albums' **Use this artist** and **Export as CSV…**. When the background
  server writes, the changes go through it and nothing asks you to switch.
- **One tool runs at a time.** When you open another one, a line says that it opens as soon as the
  first is done. **Pause** or **Cancel…** ends a check sooner; a write is never cut off. **Back to
  Tools** ends the wait.
- **When nothing is listed,** the page says what it looked at. If a filter hides the rows, **Clear the
  filter** shows them again.
- **No Undo.** Kodi's Clean in **Media servers** can't be undone. Its page says so in red, and its
  confirmation asks you to tick that you know. **Refresh servers** there asks nothing, because it
  changes no file.

### Tools that measure first

If BeatNeat cannot start FFmpeg, choose it under **Settings > Audio and formats > Formats
and conversion**. Keep FFprobe in the same folder as FFmpeg. For a paused measurement,
choose **Continue** after correcting the setting.

[Audio leveling](#audio-leveling) and [BPM and key](#tempo-and-initial-key-estimates) listen to
your songs before they can suggest anything:

- The settings stand on the left, the readings on the right. **Measure** starts, and the list
  fills while it runs. Measuring changes no file.
- The readings are kept. Another choice, for example another target, sorts them anew at once.
  When a choice does need a new measurement, the page says so and **Apply…** waits.
- After measuring, the settings fold into one line. **Change…** opens them again.
- The line above the list says when the songs were measured, and names what was not: "2 could not
  be read · 1 changed since the last scan". **Nothing found** stands there only when every chosen
  song was measured and nothing is left to do.
- **Could not be reached** counts the songs whose drive or folder did not answer at the last scan.
  The page names them before you measure and after. Connect the drive, scan and measure again. Files
  that are no longer there stand in the same line, and there is nothing to do for them.
- Choose other tracks and **Apply…** waits until you measure them, or go back to the tracks in the
  list.
- **Show the last readings** brings back the last finished measurement, also after a restart.
- When Apply ends early, the page asks BeatNeat's record of the write. It shows what was written,
  with **Undo…**, and **View in Activity**. A song that was left out loses its tick and says why.
- A song whose change stopped in the middle is **in doubt**: it counts neither as written nor as
  left out. The page says why, and where its original is when BeatNeat knows it. In Audio leveling
  **Undo…** takes such a song too. For BPM and key, and Mood, look in Activity.
- **Play** in the pane plays the selected track in BeatNeat's own player.
- What was written stands under **Written**. **Undo…** restores all of it or, in the pane, one
  track. Activity can undo it later.

## Which steps each tool uses

| Tool | Its page |
|---|---|
| Release IDs, Artist names, Genres, Plex artist items, Duplicate albums | [The new tool page](#the-new-tool-page). |
| Fingerprint look-alikes | [The new tool page](#the-new-tool-page), with the copies of a group [side by side](duplicates.md#fingerprint-look-alikes). |
| Credits, Copied comments | [The new tool page](#the-new-tool-page), for [what earlier writes changed](review-and-apply.md#credits-and-comment-frames-that-earlier-writes-changed). |
| Files named as another format | [The new tool page](#the-new-tool-page): [a new extension for each file](#files-named-as-another-format). |
| Give back lost approvals | [The new tool page](#the-new-tool-page): [the files a failed Apply put back](#give-back-lost-approvals). Only BeatNeat's records change. |
| Compare with backup copies | [The new tool page](#the-new-tool-page), with [the answer first](#compare-with-backup-copies): what is missing, by album. |
| Folder artwork | [The new tool page](#the-new-tool-page): [compares current and proposed covers](#folder-artwork), previews approved changes and repairs shared Plex posters. |
| Write a cover | [The new tool page](#the-new-tool-page): [reviews each album's cover](review-and-apply.md#cover-only-0771), previews the selected tracks and writes the confirmed batch. |
| Research | [The new tool page](#the-new-tool-page): which tracks, the research, then [what it found](identification-and-research.md#research-selected-tracks) with the way to Review. |
| Missing albums | [The new tool page](#the-new-tool-page), without Apply: the artist and filters, the discography read from MusicBrainz, then [what your library lacks](#missing-albums), with **Export as CSV…**. |
| Sound workshop | [The new tool page](#the-new-tool-page), with [the steps you choose](#sound-workshop) above the songs. |
| BPM and key | [The new tool page](#the-new-tool-page), with the [settings beside the readings](#tools-that-measure-first). |
| Format conversion, Audio leveling | The [Sound workshop](#sound-workshop) with that step chosen. |
| Mood | [The new tool page](#the-new-tool-page), as a [list or a map](#list-or-map). |
| Trim song starts and ends | The [Sound workshop](#sound-workshop) with **Cut silence** chosen: [look, listen to one song after the other, trim](#trim-song-starts-and-ends), with a confirmation and Undo. |
| Split albums into songs | [The new tool page](#the-new-tool-page): [the albums, then the songs of one](#split-albums-into-songs), with a confirmation and Undo. |
| Playlists | [The new tool page](#the-new-tool-page) with [Arrange, Build and History](plex.md#the-playlists-page). |
| Plex music sidecars | [The new tool page](#the-new-tool-page), for the selected track's [folder](plex.md#plex-music-sidecars). |
| Media servers | [The new tool page](#the-new-tool-page) with [a tab per server](media-servers.md#the-media-servers-tool). |
| Sync to Plex | [The new tool page](#the-new-tool-page): [compare, tick the changes, update Plex](#sync-to-plex). |
| Integrity check | One page: [choose the files, check them, see what needs a look](#integrity-check). No file changes. |
| Repair files | [The new tool page](#the-new-tool-page): [four repairs in one check](#repair-files). |
| Files that changed by themselves | [One page](#files-that-changed-by-themselves) with three steps: Scope, Check and Review. A check starts only when you ask. |
| Read cover facts | [The new tool page](#the-new-tool-page), without Apply: how many tracks have [cover facts](#read-cover-facts), one button that reads the rest, then the albums they flag. |
| Check matched tracks against MusicBrainz | [The new tool page](#the-new-tool-page): how old a match must be, [the check](#check-matched-tracks-against-musicbrainz), then the way to Review. |
| Full decode check | Choose [which files](#full-decode-check) to check and review the results. The check reads only. **Replace from backup…** changes files after you confirm and has Undo. |
| Loudness tags | **Open** uses the Library selection in the [ReplayGain audit and tag window](scanning-and-the-library.md#playback-loudness-tags). |

When the desktop is read-only and connected to a verified automation writer, Repair files uses
that writer for its plan, the repairs and Undo. Each is a job on the server, however long it
takes. If the writer changes, choose **Repair** again.

Use Tab to move through the controls, Enter to activate a focused workflow button, and Escape
to return to the tool list or the workspace you opened the tool from.

**Duplicates > More** opens Broken albums, Repair playlists and the shortcut to **Duplicates > Songs that sound alike**. **Back to Duplicates** returns to the copy comparison.
If tracks have no fingerprints yet, select them in Library and choose **Fingerprint selected
files**. Then check again. A check that compared no tracks cannot rule out copies.

## Sync to Plex

Shows in Plex what your files say. Activity can undo verified fields and locks.

1. **Scope.** Choose **Selected tracks** or **All scanned folders**. The card names the folders and
   says how many tracks they hold; there is no limit.
   - The tracks are listed at once, each with its file and "Not compared yet".
   - The page opens on the tracks selected in Library. With none selected, **Selected tracks** leads
     you to Library with **Choose tracks in Library**.
   - **Folders chosen in Library** is there too when you chose only some of your folders there.
   - What you chose last stays chosen until you close BeatNeat.
2. **Check.** **Compare** reads your files and Plex. It changes nothing, so it also runs in a
   read-only window. **Pause**, **Continue** and **Cancel…** work as in the other tools.
   - Up to 2,000 tracks are compared as soon as you choose them. For more, choose **Compare**. The
     page says how long it takes once it has measured a comparison.
   - BeatNeat compares large selections in parts. What a part finds is listed at once. When you
     cancel, the list keeps it: update Plex with it, or choose **Compare the other 12,000 tracks**.
3. **Review.** Every change has a row: the field, the value in your file, in Plex now, and after
   the sync. The buttons above the list show one kind at a time, with its number:
   - **Would change**: what the sync can change.
   - **Matches**: the tracks that Plex already shows as your files say.
   - **Not compared yet** and **Not in Plex yet**, and one button for each field.
4. **Apply.** Every change starts ticked except merging a split album. Untick any change
   you want to skip.
   **Update Plex for 12 tracks…** asks once. A track counts once even if you chose several fields.
   **Pause** stops after the current request. **Continue** compares again.
   - A completed comparison can scan whole folders. If you stopped a
     comparison early, or the background server sends the changes in parts, BeatNeat checks
     each part again before sending it. When Plex scans a folder to find a new song,
     BeatNeat may also check nearby songs. It sends only the changes chosen for this part.
     If the list keeps changing, BeatNeat tries twice more, then skips the changes it
     could not confirm. Compare again to review them.
5. **Done.** The result counts each chosen track once, even with several changes. If Plex
   confirms only some tracks, you see how many out of the number you chose.
   BeatNeat lists which changes it checked in Plex, which it sent but could not
   confirm and which it did not send. **Skipped** marks differences left out of the update,
   even on a song Plex read while scanning the folder. Choose **Compare again** to see the
   current values.

In the list:

- Each tick chooses one change. You can send a title and leave the date in Plex alone.
  BeatNeat checks the unticked differences on those tracks too. If Plex changed one or
  BeatNeat could not check it, the result names the field. Compare again to see the latest values.
- **Cover**: Plex has one cover for an album. The tracks with a cover change for the same album are
  ticked together. Before sending the cover, BeatNeat checks that the song is still on the
  album you chose. If the song moved or Plex cannot confirm the album, compare again.
- **Has another cover**: the files of an album carry several covers. One of them is the album's:
  the one in the folder's cover file (`cover.jpg`), else the one that most files carry, else the
  one that Plex shows. A file with another cover is named here and never sent, so the next
  comparison finds nothing. **Write a cover** and **Open Folder artwork** give the album one cover.
- **Album** and **Album artist**: Plex moves the track to another album. When Plex already shows that
  album, the row says "joins the album Paper Moons already in Plex".
  - Plex makes a new album for each song that moves. BeatNeat then puts the album back together,
    and the result says so. The songs join an album that was already in Plex only when their rows
    say it. If Plex has several albums of that name, the rows name none and the songs stay apart.
  - A song that Plex lists only after you compared is updated, but joins no album. The result says
    when Plex keeps it in an album of its own. Compare again to put it with its album.
  - BeatNeat merges only songs of one date. When the dates differ or are missing, the result says
    so. Give the songs of the album one date, then compare again.
  - Plex needs both values for a move. If Album Artist has to wait, the preview shows that Album
    stays in Plex too. You can still send the other changes on that track.
  - When only some tracks of an album get another album or album artist, Plex shows the album apart.
    The bar and the confirmation warn you.
- **Not in Plex yet**: Plex scans the folder first, then the track is updated.
  Plex may read other songs in that folder again. The question names unticked fields at risk.
  BeatNeat never asks Plex to refresh the whole artist during a reviewed sync.
  - For folders or the whole library, Plex scans every folder only when every change is ticked.
    Otherwise it scans only the folders of new tracks. The confirmation says how many.
- **Split album**: Plex shows one album as several, and the sync merges them (unless
  **Settings > Plex and media servers > Sync > Album containers a sync split** is off).
  - Plex has no Undo for a merge, so these rows never start ticked.
  - You can update the songs and leave the album split. Select the split row to see its tracks.
  - An album also counts as split when only its dates in Plex differ. The sync corrects the dates
    first and can merge the album then.
- **Needs Plex artist items**: Plex shows this artist under a name of its own. A sync can't change
  that, so it is listed once, has no tick and is not waited for. **Open Plex artist items** opens
  the tool that can.
  - For another changed album artist, Plex's online match can still pick a wrong name after the
    update. BeatNeat then takes that match off; the confirmation says so.
- **Kept in Plex**: what the sync leaves alone, for example a value your file does not have. These
  rows have no tick.
- **Not compared yet**: what the comparison got no answer about, each with its reason. These rows have
  no tick either. The headline counts them.
  - The last scan could not read the file, or it was not scanned yet.
  - **File out of reach**: the last scan could not reach it, for example because its drive was away.
    It has a number of its own and never counts as a match.
  - A file of your folders that you deleted or moved has no row. The line under the headline counts it.
  - The cover in the file or the one in Plex could not be read. A cover also waits if Plex
    could not list the other songs needed to choose the album cover.
  - Plex gave no answer about the artist that it lists the track under.
  - The folder needs a scan first, so songs can be missing.

Good to know:

- BeatNeat compares once more before it asks, because Plex may have split an album since and a merge
  has no Undo. **Cancel**, or leaving the page, ends that; nothing is sent and your ticks stay.
  For a small comparison with merges off and every change ticked, it can ask at once.
- What changed since the comparison is left out, in your files or in Plex. The confirmation and
  the result say how many tracks and albums, and why.
- When Plex matches the ticked tracks by now, the page says so and keeps the rows that you did not
  tick.
- The confirmation lists the merges first, each with the album's name. BeatNeat puts an album back
  together that the update itself split. It leaves any other album that Plex splits in the meantime;
  the result lists it as **Still split**.
- When you change the selection in Library, the page lists the new tracks first and compares when
  you click **Compare** again.
- When you choose another scope, the comparison goes, and the tracks of the new one are listed.
- **Plex already matches** appears only when a sync would do nothing at all, every track was
  compared in full and Plex keeps no value of its own.
- After an update, the result counts only the tracks that were read back from Plex. The others are
  listed. **Nothing needs you** waits while a change has no tick, a track was not compared or a
  folder needs a scan first; the result says how many. A file that is gone is only named.
- After **Cancel**, the page lists tracks that already matched separately from the changes
  BeatNeat sent. **Continue** keeps the record of changes sent before a pause.
- A paused or cancelled update can leave an album in pieces. When you continue, BeatNeat checks
  every song in the album, including songs Plex found during the update. If Plex cannot confirm
  a song's album, the result names the song. Choose **Compare again** and tick the split album
  if it appears.
- When an update stops early, Plex may have only some of the changes. Compare again to see what is
  left. When the connection to the server was lost, the server may have gone on: look in Activity
  first.
- A comparison from an earlier day shows its date.
- For folders and the whole library, Plex also scans the folders, but only when every change is
  ticked. When you leave a row unticked, the update sends only the changes you chose. To
  scan the folders while a split album is listed, tick that too, or turn the merges off in Settings.
- When nothing else changes, the button says **Scan 3 folders in Plex…**.
- In **Library > More**, **Sync with Plex** and **Sync Plex folder** open this page and compare at
  once. So does **Sync with Plex** for the albums that you chose in Albums.
- In a read-only window, **Update Plex…** asks whether to switch the window to writing.
- While an automatic update is paused, the page asks whether to continue it or only to compare.
- **Show every step** opens the log of the last run. Activity keeps every run.

## Folder artwork

Open **Tools > Covers, names and genres > Folder artwork**. Type a folder in **Look in**, or leave it empty
to check every library folder. Opened from an album, the tool checks that album's folder at once.

**Check** reads the image in each folder and the covers in its tracks. Nothing is written. A check
you stop keeps what it found, and goes on with the next folder when you start it again.

Each folder is a card with its cover now and the new one. The buttons above the cards show the
folders you still have to decide on, the **Clearly better covers** (every track has the same picture, only
smaller), the ones you chose, kept or skipped, those **Shared by several albums**, and the rest.

**No folder needs a new cover** stands there only when BeatNeat could check every folder. It counts
the ones it could not, and **Show only what is left open** lists them with the reason:

- the folder, one of its tracks or its image could not be read;
- a library folder could not be reached. Connect it, then scan your library;
- you manage the folder by hand, or its tracks don't name one clear album.

Click a card to compare both covers and to see what BeatNeat would write:

- **Use it** (**A**), **Keep** (**N**) and **Skip** (**S**) decide about the folder, and the next
  one opens. **Chosen** keeps the folders you picked. After the last choice, the picture stays
  in view. **Decide again** (**U**) takes a decision back.
- **J** and **K** go to the next and the previous folder. A click on a picture shows it in full size.
- **Other covers** looks up album covers online, finds a stand-in, takes your own image, or offers
  the other pictures found in the folder. **Stop** ends a search at any time.
- When tracks of one album have different covers, BeatNeat shows them all and you pick one.

Under **Clearly better covers**, one button uses the new cover for every folder listed there. That
is a decision like the others: nothing is written until Apply.

Your decisions stay while BeatNeat runs, for folders whose pictures did not change. A folder whose
cover was written or undone starts over, so an Undo never leaves it chosen for the next write.

**Write covers to … tracks…** asks once for all the folders you chose. The boxes below the cards say
whether to save the full-size image in the folder and update the Plex poster. In both Folder
artwork and Write a cover, tick the Plex box to update posters, even with automatic sync on.
Undo cannot restore posters in Plex. BeatNeat writes up to 500 tracks at a time, keeping
each folder together. If it needs to load a picture again, it checks that the files, picture
and backup choice still match your preview. A change stops the write.

**Undo** brings the former covers back and removes the images it created. It is on the page and in
[Activity](activity-undo-and-recovery.md#undo-covers-names-and-plex-artist-items), for as long as
the backups are kept. The posters in Plex stay as they are: choose **Sync with Plex** for these
songs in Library to update them.

Apply reads the covers once more. A folder whose covers or image changed since the check, or can't
be read now, is left out, and the question says which and why. It then waits for a new decision, and
the drawer says why it came back. After **Apply** and **Undo** the written
folders are read again. One that could not be read then stands under **No cover offered** until
you choose **Check again**.

With **Database history only**, BeatNeat saves the old covers for Undo before releasing
the temporary copies.

A cover can also go to the other folders of the same album. BeatNeat offers the folders it checked;
with **Also find the same album's folders outside the audit** on in Settings, it offers exact
matches elsewhere in the library too. You tick each folder that gets a copy.

For [folders that several albums share](plex.md#folder-artwork-in-mixed-album-folders), the tool
moves the shared image to recovery and gives each album in Plex its own poster. A folder you manage
by hand is left as it is.

## Tempo and initial key estimates

Open **Tools > Files and sound > BPM and key**. For selected tracks, start from **Library > More > Check and repair files >
BPM and key** or the track context menu. The tool estimates tempo and musical key locally for
playlists and DJ use. Tracks 45 seconds or longer use three 15-second windows at the start and
near the one-third and two-thirds points. Tracks from 30 seconds use two non-overlapping windows.
Shorter tracks use one, as do tracks whose duration is unknown. With less than ten seconds
from one place, the key says **Too short to tell**. You can still use a tempo estimate.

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
With one track chosen, the page names its last measurement and vote. A source install needs
`uv sync --frozen --extra audio-analysis` and a working FFmpeg in **Settings > Audio and formats > Formats and conversion**.
If the verified local automation server holds the writer lease, it runs the measurement, Apply
and Undo for **BPM and key**. Install the audio-analysis add-on in the server environment to
enable measurement. Without the add-on, **Measure** is off and says which add-on it needs. Saved
readings can still be reviewed and written.

1. **Which tracks**: the Library selection, an album, a folder and its subfolders, or the whole
   Library. The page counts them and says how many can be measured.
2. **Tags to fill**: BPM, Initial key, or both. **When a tag already has a value**: leave it and
   fill empty tags only, or suggest the measured value too. Both start as the field rules in
   Settings say. A tag that Settings protects stays off. These choices never need a new
   measurement.
3. **Measure**. The list fills while it runs, with progress and the time left. **Pause** keeps
   completed results, and **Continue** uses the saved scope. **Cancel…** ends the run. The
   activity strip has the same controls.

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

   Choosing **Measure** on a failed run that can continue asks whether to continue
   or start over. If FFmpeg could not start, choose a working executable in Settings before
   choosing **Continue**. Changed mood model settings or an incomplete checkpoint offer **Start over**
   with the reason.
4. **Review**. The buttons above the table show one kind of result at a time:
   - **Suggested**: at least one tag would be written. The table shows the tag now and after, and
     how many places of the song agree.
   - **Already tagged**: the chosen tags have values, and they stay. A value that only looks
     different counts as the same: "120.00" and 120, or "Dbm" and "C#m".
   - **Left blank**: the places gave no clear answer.
   - **Couldn't measure**: the file could not be read, or it changed after it was measured.
   - **Written** and **Restored**: what this page wrote, and what **Undo** put back.

   Select a row to see each value with its votes. **Play at 1:34** plays a measured place of the
   song, so you can count along.
5. **Apply tags…** Nothing starts ticked. Tick songs, or **Tick all**. The question lists every
   tag with its old and new value, and says how many values are replaced. When you change the
   choices so that a ticked song would get another value, its tick goes. Each file gets a
   verified backup first. A song that changed meanwhile is left out, with the reason.
6. **Undo…** restores everything that one **Apply** wrote, however many songs. It stays there after
   another Apply and after a restart. With several, **Choose what to undo…** lists them by date,
   first song and number. **Activity** has the same Undo.

With more than 1,000 ticked songs, **Preview the first 50 tracks** offers a smaller group.
**Settings > Automation > Batches and runs > Preview the first 50** preselects it for BPM and key.
Conversion, Audio leveling and Mood offer the same choice above Apply, initially off.
Check the first group's result before previewing and confirming the rest. A song restored
with **Undo** must be measured again before you can write it.

**Preview a batch** in the same Settings section compares all four tools with Fingerprints
and Full decode. Trying a group size there leaves your selection and files alone.

Batch measurement and writes support MP3, FLAC, Ogg Vorbis, Ogg Opus and M4A/MP4. To use
automation with one track, call `library.tempo_key.measure` with its exact Library path.
`compare_tags: true` includes its existing tags, allowed suggestions and source SHA-256.
For a scope, use `library.tempo_key.batch.plan`, `.measure` and `.results`.

Use `library.tempo_key.preview` to prepare one exact write. Pass `expected_sha256` to require
the same bytes as an earlier measurement. Call `library.tempo_key.execute` with the latest
confirmation ID within 20 minutes. `review.undo` takes the operation ID from Apply.
`library.tempo_key.batch.writes` lists the last batches, and `library.tempo_key.batch.undo` takes
one of them back by its `run_id`.
For a batch, call `library.tempo_key.batch.preview` with the measurement run ID and the exact
measured paths to change. Optional `tags` and `existing` make the same two choices as the page.
Confirm the returned ID with `library.tempo_key.batch.execute`.
Pause and Cancel take effect between tracks. Continue uses the original plan and keeps earlier
receipts. A track undone in between stays undone. If the recovery folder can't be reached, the
write pauses and says why. The result shows what was written or left out and gives an Undo operation ID for
each written file.
[Automation reference](../automation/reference/processing-and-research-operations.md)

### Fill the BPM and key tags for one track

1. Select the track in **Library**, open **More > BPM and key** and choose **Measure**.
2. The track is listed with its suggestion. In this example, the reading of 123.8 BPM becomes a
   tag of 124 BPM, and the initial key is stored as `Cm` for C minor.
3. Tick the track, choose **Apply tags to 1 track…** and confirm. **Undo 1 change…** restores the
   original tags from the verified copy.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/bpm-key-preview-midnight.png">
  <img src="../images/bpm-key-preview-daylight.png" alt="BPM and key with one suggestion for Soundings: 124 BPM and Cm, and the measured places to play beside the table." width="900">
</picture>

## Mood

Open **Tools > Files and sound > Mood**. BeatNeat measures how each track feels, on your computer. You
can then:

- fill the empty mood tags of many tracks at once, with one question and one Undo;
- confirm energy and feel for playlists, which changes no file.

Every measured track has two readings and a confidence for each:

- **Energy** is **Low** or **High**.
- **Feel** is **Negative** or **Positive**.
- A reading below 80% confidence shows **Unknown**.

A mood tag is **Upbeat**, **Tense**, **Calm** or **Melancholy**. Its suggestion comes from a separate
check with the same 80% bar, so it can differ from what energy and feel say.

### Set up local mood analysis

Choose **Add or remove add-ons**, select **Mood analysis**, and restart BeatNeat. The guided
installer downloads and verifies the pinned models and the CPU runtime. The Windows packaged
app opens the [guided installer instructions](../user-guide.md#install-with-the-guided-installer).
A fresh Mood setup on Windows x64 needs roughly 790 MiB of downloads and 1.3 GiB of disk space.
Setup shows the models' download with its bytes, percentage and time left; stopping setup
leaves no partial file. Confirm that **FFmpeg executable** works in **Settings > Audio and formats > Formats and conversion**. The optional **CLAP
model folder override** under **Audio and formats > Analysis** can point to an existing copy of the pinned checkpoint.

Essentia models come from the Music Technology Group, Universitat Pompeu Fabra. Essentia models:
Creative Commons Attribution-NonCommercial (the model page says BY-NC-SA 4.0; the licence file
names BY-NC-ND 4.0). Downloaded unmodified from upstream; not redistributed by BeatNeat.
[Essentia model page](https://essentia.upf.edu/models.html)
[Essentia licence file](https://essentia.upf.edu/models/LICENSE)

### Measure and review mood

1. Choose the tracks: the Library selection, an album, a folder or the whole Library.
2. Click **Measure**. **Pause** and **Continue** keep what was measured.
3. Look at the results as a list or as a map.
4. Click **Fill … mood tags…**, read the question and confirm it.

**Show every measured track** lists all saved readings, so nothing is measured twice. It works without
the add-on. **Mood measurements** in Review opens the same list, and **Back** returns to Review.

BeatNeat listens to ten seconds from the middle of a track. A track needs a known length of at least
ten seconds. When less than nine seconds can be read, the track stays unmeasured and says why.

#### List or map

**List** and **Energy and feel** show the same readings. Under **Energy and feel**, choose
**Map** or **Table**. BeatNeat remembers which view you used last. Once you pick tracks, the
tracks eligible for filling stay selected when you switch views. For example, picking **Calm**
and switching to **List** keeps just the suggestions you picked. Clearing a pick clears the ticks.

**The list** has a chip for each group:

| Chip | Tracks |
|---|---|
| **Suggested** | The mood tag is empty and a mood is suggested. All start ticked. |
| **To confirm** | Energy or feel is sure, and you have not confirmed it. |
| **Confirmed** | You confirmed energy or feel. |
| **Unknown** | The reading is unsure, or the file could not be read. |
| **Has a tag** | The file has a mood tag. It stays as it is. |

**The map** groups tracks by mood. Each corner counts the same suggestions for empty tags as
the list. A song with a suggestion goes in that corner. For the others, feel runs left to right
and energy runs bottom to top. Pick a corner to see how many songs already have a tag or lack
a sure suggestion. These songs are still available for playlists.

- Filled dots have a sure energy and feel. Hollow dots in the hatched middle are unsure.
- Click a corner to pick its tracks, or drag a box around dots.
- Hold Ctrl and click a dot to add it or take it away.
- With more than 4,000 tracks the map shades small fields and draws a line around those that hold
  any. A stronger shade means more tracks. A dot marks each field that you picked.

**Map | Table** above the map shows the same tracks as a table. It does everything the map does:

- Space picks the selected rows, and Ctrl+A selects all of them.
- Enter plays a track.
- The four mood buttons beside it pick a corner.

On the map itself:

- The arrow keys move from field to field.
- Space starts a box and ends it. Esc drops a box that is started.
- Without a started box Esc leaves the tool, as on every page. **Clear the pick** drops the pick.

Tracks without a reading can't be drawn. The line above the map says how many there are and why. The
table lists them.

The line under the heading says the same for the list and the map: how many tracks were measured, how
many were not and why, and how many got no clear mood. **Nothing found** stands there only when every
track has its answer. A track **could not be reached** when its drive or folder did not answer at the
last scan: connect it, scan and measure again.

#### Fill empty mood tags

- Only an empty mood tag is filled, in MP3, FLAC, Ogg Vorbis, Opus and M4A/MP4 files.
- In the list, every ticked track gets its suggested mood.
- From a corner, only the tracks whose own suggestion is that mood are filled. The others are counted
  and stay as they are.
- From a box, each picked track gets its own suggested mood.
- The preview includes every track you picked unless you chose a smaller trial.
- A track that changed since it was listed is left out. The question names it with the reason.
- BeatNeat keeps a verified backup of each file and writes one file after the other. A fill of 10,000
  tracks takes about half an hour on a local disk, and longer on a network share.

#### Undo a fill

- **Undo** on this page restores a whole fill, however many tracks it has. It takes about as long as
  the fill.
- It stays there after another fill and after a restart. With several fills, **Choose what to
  undo…** lists them by date, first track and number.
- BeatNeat keeps it as long as finished jobs are kept: 30 days, unless you change that in Settings.
- **Cancel** keeps what is restored so far. Undo goes on with the rest.
- A file that changed since stays as it is and is named with the reason. So does a file that can't be
  reached now. **Undo** it again later.
- **Activity** shows a fill as one row with the full count. Its **Undo** takes back the whole fill,
  and its details have an Undo for each track.

#### Confirm energy and feel for playlists

[Playlist rules](plex.md#rule-based-plex-playlists) use the bands you confirm. Confirming changes no file.

- For one track, choose it, click **Play** to listen, choose the bands and click **Confirm for
  playlists**. **Unknown** clears a band.
- For many tracks, pick them on the map. Confirm them as measured, or as one of the four moods.
- **As measured** confirms only what is sure. Unsure tracks stay open until you choose a mood.
- **Undo** beside the result brings the earlier bands back.

**List unsure tracks under To confirm** in **Settings > Audio and formats > Analysis**
adds the tracks the model found uncertain.

#### How often it is right

In a test of 201 tracks that people had rated:

- 59 tracks got a mood, and 49 of them (83%) matched what listeners said.
- Energy matched 134 of 142 suggestions.
- Feel matched 26 of 26 on a smaller set of 87 tracks.

Play a few tracks before you fill many.

#### Use it from scripts

- `library.mood.batch.plan`, `.measure` and `.results` measure a scope.
- `library.mood.readings` reads the saved readings of the whole Library or of one measurement.
- `library.mood.batch.preview` plans the mood tags of exact paths. Confirm the returned ID with
  `library.mood.batch.execute`.
- `library.mood.batch.writes` lists the last writes with what can still be undone.
  `library.mood.batch.undo` takes one of them back by its `run_id`.
- `library.mood.preview` and `.execute` write one tag, and `review.undo` takes it back.
- `review.mood.confirm` saves the bands for playlists. `review.mood.list` and `.get` read them.
- `library.mood.help` returns the test results.

The operations and the tag names call Feel `valence`.

[Automation reference](../automation/reference/processing-and-research-operations.md#op-library-mood-help)
[Review operations](../automation/reference/review-and-apply-operations.md#op-review-mood-list)

## Mood, tempo and key overnight

A first measurement of a large Library takes many hours. BeatNeat can do it a few hours at
a time, at night, and keep going each night until every track is measured.

### Turn it on

1. Open **Settings > Audio and formats > Analysis**.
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
2. Tick the tracks to change.
3. Choose **Apply tags…** and confirm, as in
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

## Sound workshop

Open **Tools > Files and sound > Sound workshop** to change how songs sound or save them in
another format. **Convert**, **Level the volume** and **Trim** open just that step. Each keeps
its own songs. To use several steps on the same songs, choose **Add a step** in the workshop.
BeatNeat checks each song and writes only after you say yes.

### Choose what you want to do

The page starts with goals, such as **Copies for the car**, **Another format** or **Cut silence**.
Each goal is a few steps that you can change. **Build my own** starts empty.

The sentence on top always says what will happen, for example: *Take the album Paper Moons, make
all songs equally loud and save MP3 copies beside the originals.* Below it stand the steps. Click
one to see its settings, or use the arrow keys. **Add a step** adds one, and **Take out this step**
or the Delete key removes it. BeatNeat always puts them in the order that is best for the sound.

| Step | What it does |
|---|---|
| **Cut silence** | Takes long silence away at the start and the end. Silence inside a song stays. Chapter marks move with the music. |
| **Mono or stereo** | Mixes a song down to fewer channels. BeatNeat holds it back if the mix loses most of the sound. |
| **Take away rumble** | Takes away what is below 20 or 35 Hz, such as the rumble of a record player. |
| **Tone** | Less bass, warmer, clearer, or your own curve. Changes at the same frequency and width add up before the song is changed. |
| **Lift quiet parts** | Brings quiet and loud closer together, for a car or a noisy place. |
| **Same loudness** | Makes all songs, or all albums, equally loud. |
| **Peak limit** | Turns only the loudest moments down, so that a louder song doesn't clip. |
| **Save as** | The format, quality, sample rate and bit depth of the new files. |

**Lift quiet parts** needs at least two complete three-second readings that are loud enough to
count. The readings overlap. If there are too few, the range is unknown and the step is left out.

With an older FFmpeg, such as 4.4, **Lift quiet parts** and **Peak limit** have to know which
loudspeakers the channels of a song belong to, when it has more than two. Most songs say so. The
others stay as they are. Before the check, the page says how many songs have more than two channels.

The two channels of a few songs are marked as those behind you or at your sides. A new FLAC or WAV
file marks them the same way. The other formats can't, so there they are ordinary left and right.
The sample to listen to always plays them from the front.

Each step has a mark. **Keeps the sound**: the music stays exactly the same. **Changes the sound**:
it doesn't. **Adds new sound**: the new file holds sound that was never recorded. The same mark
stands beside each song in the list.

### Choose where the result goes

- **Beside the originals**: the originals stay as they are.
- **In another folder**: in the same subfolders as in the Library, or by artist and album.
- **In place of the originals**: BeatNeat backs each original up first.
- **Exported, outside the Library**: copies that the Library doesn't list.

Two steps have a page of their own when they are alone and in place of the originals:

- **Same loudness** writes loudness tags or a gain, with the settings of
  [Audio leveling](#audio-leveling).
- **Cut silence** cuts MP3, FLAC, WAV and AIFF files without saving them anew. You listen to each
  end first. See [Trim song starts and ends](#trim-song-starts-and-ends).

Search for **Format conversion**, **Audio leveling** or **Trim song starts and ends** to open
the workshop at **Convert**, **Level the volume** or **Trim**.

### Check, review and save

1. **Which songs**: the selection of the Library, an album, a folder or the whole Library. When
   there are several kinds of files, such as FLAC and MP3, click a kind to leave it out.
2. **Check** reads the songs and changes no file. **Pause**, **Continue** and **Cancel** work as in
   every tool. After a change of the steps, **Check again** uses what was read before.
3. **Review**. **To save** lists each song with what happens to it and the new file. **Copied as
   they are** need none of the steps. **Held back** and **Can't be done** say why. Select a song to
   see the readings available before and after. If the peak limit keeps the song from reaching
   your loudness target, Review shows the loudness it can reach. For MP3, AAC, Opus and Ogg Vorbis,
   the new levels are estimates until the file is saved. The saved row shows the measured levels
   and any further reduction needed to keep peaks below the limit. File size and bitrate are
   estimates. A song in which your steps change nothing isn't made again.
4. **Save new files…** or **Replace songs…** asks first. The question lists every file, the room
   that is needed, and which songs sound different afterwards. A song that changed since the check
   is left out, with the reason. After **Cancel**, the songs saved so far stay saved, and the others
   stay ticked.
5. **Undo…** takes the new files away, or brings the originals back. Folders that BeatNeat made for
   the new files go too when they are empty. A song that has no Undo is
   never ticked by itself, and the question says so.

**Chapter marks** stay in the new file. When silence is cut, they move with the music, and the song's
note says how many begin or end at the cut, or go with it. A format without chapters, such as WAV,
says so before you save: *The 14 chapter marks can't be kept in this format.*

The page says **Nothing found** only when every song was checked. Songs on a drive that can't be
reached, songs that can't be read and a check that was stopped are always named.

### Listen before you save

Beside the list, or below it in a narrow window, **Listen to 30 seconds** makes a short piece of the
selected song with your steps. Play the original and the new sound, at the same loudness if you like. BeatNeat
matches the part that you hear and tells you if it can't. Switching blends the two sounds for five
milliseconds. **Another part** plays a different passage. **Typical songs** names the songs of this
check where the steps do the most.
BeatNeat makes a piece only when you ask, never changes the song for it, and deletes the pieces when
you close the page.

### Peaks, Opus and bits

- **No new file clips.** BeatNeat measures each song as it will be in the new file: without the
  silence that is cut, and at the new sample rate. Where a peak would clip, the song is made quieter,
  and its row says by how much.
- **Your peak limit holds to the end.** BeatNeat checks peaks at the samples and between them
  at four times the sample rate, both before saving and in the finished file. If it goes
  above the limit, it is made once more, up to 3 dB quieter. If that isn't enough, nothing is
  written, and the song says why.
- **The song ends where the file says it ends.** The extra sound a decoder can add at the end of
  the last packet of an AAC song in an M4A file or an Ogg Vorbis song doesn't count.
- **Rounding** adds a little noise only to samples that fall between the numbers the file can hold.
- **Songs that share a gain get the same change**, so an album keeps its own differences.
- **Opus always plays at 48 kHz.** It has no 44.1 kHz. When you set a lower limit, the row says what
  Opus takes instead.
- **MP3 holds two channels and at most 48 kHz.** A finer song becomes 48 or 44.1 kHz, whichever fits
  its own rate. A 5.1 song needs **Mono or stereo** first, and its row says so.
- **MP3, AAC, Opus and Ogg Vorbis have no bit depth**, so their rows name none. A FLAC file that
  BeatNeat makes has at least 16 bits.

### Save your steps as a recipe

**Recipe > Save these steps as a recipe…** keeps the steps under a name. Your recipes stand under
the goals the next time. **Save into** changes a recipe, and **Delete** removes it. Songs that were
made with it stay as they are. A recipe that can't be read any more stays in the list and says so.
You can still delete it.

## Audio leveling

Writing playback tags, BPM, key, mood or a cover keeps the song’s fingerprint, identification
and sound measurements. Undo keeps them too. Songs waiting in Review stay there. If an edit
changes a value you approved, Review explains why it needs your approval again.

When choosing an album, type part of its title and pick a match. If you change the tracks or
choose a method that needs different measurements, measure again to see the new choices.
After applying changes, open **Written** to check the songs that changed.

Audio leveling, BPM and key, and Mood keep the count on screen while getting the tracks
ready. As tracks are read, the page shows progress and estimates how long the rest will take.

Open **Tools > Files and sound > Sound workshop > Level the volume** to measure tracks and choose how their playback
loudness changes. It is the [Sound workshop](#sound-workshop) with the step **Same loudness**.
If just one row is highlighted in the Library, opening the tool from **Tools** starts with
the whole Library. To work on that song alone, use **Library > More > Check and repair files > Audio leveling…**
or choose **Audio leveling…** from the song's menu.
The tool measures audio locally with FFmpeg. Plex manages its own sonic analysis. Set a recovery
folder in **Settings > Backups and recovery** before previewing changes. When the verified
local automation server holds the writer lease, **Audio leveling** runs there from measurement
through Undo. Search for **Loudness tags** in Tools to open the same workflow with **Tags only**
selected.

1. **Which tracks**: the selected Library tracks, an album, an indexed folder and its subfolders,
   or the entire Library. Keep **Only tracks without
   loudness tags** checked to skip tracks that already carry loudness tags. It also works after
   measuring: the list and Apply follow. You can measure the whole Library, and choose any number
   of tracks for Apply. Use **Show more** to see further results. Keep albums together when using
   album gain.
2. **Method**: one from the table below. **Level by Track** levels each song. **Album** uses one
   gain and keeps the volume differences within the album. **Both** writes track and album
   playback tags. **Target loudness**: **-18 LUFS** (the default, ReplayGain 2.0), **-14**,
   **-16** or **-23 LUFS**. All of them start as Settings says.
3. **Measure** reads the audio and changes no file. **Loudness now** shows how many tracks are in
   each band of 1 LUFS, with a line at the target. **Show as table** gives the same numbers as
   text. **Pause** and **Continue** use the saved run.
4. **Review**. **Ready** lists each track with its loudness, its gain and the true peak after it.
   **Tags instead** are those of them that get tags because their audio can't take the gain.
   **Held** and **Skipped** say why a track is left as it is. **Skipped** names files the chosen
   method cannot use, even if that means every file in your list. Select a row for its details. The
   gain can be lower than the target needs, because true peaks are limited to **-1 dBTP**.
   BeatNeat checks the original samples and the peaks between them through the end of the song.
   It checks which quiet parts count again at the proposed volume. **Both** shows the peaks for
   track and album playback separately. After an audio change the list shows the new file's
   measured peak.

   Another level or target, and a change between **Tags only** and **Lossless gain**, use the same
   readings: the list follows at once. **Re-encode** needs its own measurement. After a
   measurement for **Lossless gain**, which reads only MP3, M4A and MP4 files, switch to
   **Tags only** to see which tracks need a reading. Choose **Measure again** to include them.
5. **Apply leveling…** All ready tracks start ticked. The question says how many tracks get tags
   only, how many a lossless gain and how many are encoded again, then lists every gain. Loudness
   tags that are replaced or removed, new files and lost quality stand first. The tool backs up, stages and verifies each change before publishing
   it. It decodes physical outputs again and holds any output that exceeds the true-peak limit. A
   track whose file or gain changed since it was listed is left out, with the reason.
6. **Undo…** restores the original files and their tags from the verified backups. It checks that
   the result and the backup still match. It covers every Apply on this page, also after another
   measurement. After a restart, undo them in Activity: each Apply is one row there with its full
   count, and its details have an **Undo** for each file.

| Method | What Apply changes |
|---|---|
| **Tags only** (default) | Writes ReplayGain gain and peak tags for a compatible player, and verifies identical decoded audio. For Ogg Opus at **-23 LUFS**, writes native R128 gain comments and preserves the stream's output gain. [Ogg Opus tag definitions](https://www.rfc-editor.org/rfc/rfc7845.html#section-5.2.1) |
| **Lossless gain for MP3 and AAC** | Alters gain in about 1.5 dB steps inside verified MP3 frames and AAC-LC frames in M4A files. The stage is decoded to prove the same audio apart from the uniform gain. HE-AAC and any AAC file that can't be checked exactly get playback tags only. |
| **Re-encode audio** | Applies gain to the samples and verifies the encoded result. Lossless outputs are checked against the exact planned gain-adjusted samples. A lossy re-encode can discard audio detail and needs an explicit opt-in. |

Some re-encodes need a different format and an unoccupied path in the same folder. The
verified backup retains the original. Lossy re-encoding starts off, even for a file whose
format would stay the same.

Album mode needs all tracks in the album's folder and disc subfolders, with complete track and disc
positions. When an album gets no gain, the list names the file that holds it: one that the Library
doesn't know, one without a reading, or two files with the same track number. Scan or correct it
and measure again, or level by track. Linked files and other things that a scan leaves out don't
count. If the tag-only **Both** scope lacks a complete album, the tool can still prepare track
tags and hold the album tags. If a physical album change cannot be verified for every track, the
tool holds the album. If an interruption leaves part of a batch published, recovery verifies
the affected files and restores their originals. After an unexpected interruption of Apply,
review its recovered results and make a fresh measurement and preview.

Physical **Track** and **Album** changes clear old loudness tags that described the original audio.
If the next whole step would overshoot, the list shows how far below the target the song stays.
When you include tracks with old tags, you can clear those tags even at zero steps.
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
  the tool can't check frame by frame get playback tags instead. **Tags instead** lists them, and
  the pane gives the reason, for example *Tags only: HE-AAC (spectral band replication) can't
  take lossless gain.* Other audio in an M4A, such as ALAC, is left unchanged.
- **Albums.** The tracks of an album share one gain. In **Album** and **Both** modes, an album
  with any track that gets tags only gets tags only as a whole, its MP3 tracks too, so it keeps its
  balance.
- **The setting.** Set **AAC files with lossless gain** to **Tags only** to give every AAC file
  playback tags. It applies in every leveling mode, and to the next list. Changing it back to
  **Lossless gain** needs a new measurement.
- **Sound Check.** iTunes Sound Check values (iTunNORM) are not changed, so an Apple player that
  uses Sound Check still applies its old value.

The pane names each file's method, for example **Lossless AAC gain**.

[Playback loudness settings](settings.md#audio-and-formats) · [Automation recipe](../automation.md#level-audios-playback-loudness)

### Level two tracks with playback tags

Set a recovery folder in **Settings > Backups and recovery** first.

1. Select two tracks without loudness tags in **Library** and open **Audio leveling…** from
   **More**.
2. Choose **Tags only**, **Track** and **-18 LUFS**, then **Measure**.
3. Check the gains and the true peaks after them.
4. Choose **Apply leveling to 2 tracks…** and confirm. A player that reads ReplayGain can use the
   new tags during playback. **Undo 2 changes…** brings your original tags back.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/audio-leveling-preview-midnight.png">
  <img src="../images/audio-leveling-preview-daylight.png" alt="Audio leveling with two measured tracks: loudness now, gain and true peak after it, and the details of the selected track." width="900">
</picture>

## Full decode check

Full decode check reads the sound from start to finish. It finds damage inside the song that
Integrity check can miss. The check only reads. The **Changes files** badge refers to
**Replace from backup**, which asks you first and has Undo.

**Choose what to check.** Select songs in Library before opening the tool to see the first card.
The number on **Check** is for the selection. The coverage line still counts the whole Library.
Choose **Back** to return to the same place in Library with your filters and songs still selected.
Open the tool again to use a different selection. If none of the selected songs can be checked,
the button stays off. Look for **Not checked** beside each file to see why.

| Card | What a check takes |
|---|---|
| **Selected in Library** | Check just those songs from start to finish, including songs already verified. |
| **Not verified yet** | New and changed files, plus MP3s an older check should look at again. This is the default without a selection. |
| **Not verified since a date** | Also the files whose last check is older than the date you choose. |
| **Every file again** | The whole Library. A warning appears when the file count and playing time suggest the check could take days. |
| **Quick glitch check for MP3s** | For MP3s with a previous full decode that still need this check. Reads frames only and can only add **Plays with glitches**. |

The line above the cards says how far the Library is verified, and when the last check was. It also
counts the files no check opens: those the last scan did not find because their drive or folder did
not answer, and those it could not read. Files you deleted or moved are only named: **3 files are no
longer there**. They leave nothing to check.

**Run the check:**

- During a check, progress counts files in this run. The Library line shows what was known
  before the check started.
- **Check** starts. **Pause** holds before the next file and keeps every result so far;
  **Continue** goes on. **Cancel…** asks first, then ends the check.
- The line under the bar says how many of the counted files are done and the time left.
- Leaving the page does not stop the check.
- The check saves its results, so a window that only reads asks whether to switch to writing. With
  a [verified automation server](automation-server.md) the check runs there instead.
- Continue keeps the chosen files and skips current results saved since the check began.

**When it ends:**

- **Nothing found** and a green card appear only when every file of the check has a result.
- Otherwise the step **Review** says **2 not checked**, or **Not finished** after a Cancel or an
  error, and the result says why: a file that was not there, changed meanwhile, could not be read,
  or was left out because of the last scan.
- When no file is left to check, the result still counts the files the last scan could not reach or
  could not read. Scan the Library when their folder is back, then check again.

**Look at what it found:**

- For selected songs, look for each song's result or the reason it could not be checked.
  BeatNeat disables **Check** if none can be checked.
- For the Library, the list shows each damaged, undecodable or worth-a-look file with what the decode found: decoder
  errors, a FLAC whose audio does not match its MD5 signature, runs of digital silence, audio cut
  short. A button above the list for each verdict counts its files and shows only those.
- Select a file to see its full path and every finding beside the list, with **Play** and **Show in
  Library**.
- A Library list of more than 1,000 files is shown in part, with every damaged file first (up to 1,000).
- When the audio stops more than a second early, the finding says how many seconds
  are missing. This works even when ffmpeg plays part of a cut-short WavPack, Matroska or
  WebM file and its header still gives the playing time.

**Repair a damaged file.** When an MP3 ends early because its recorded playing time is wrong,
choose **Repair files** to review that correction and any other repair together.
For other damaged MP3 or FLAC files, select the files and choose **Replace from backup…**.

- BeatNeat looks for cleaner copies in your mirror folders, lists every change and asks before it
  writes. The audio comes from the copy; the file keeps its own tags. One step takes up to 256 files.
- The question shows each copy's path and why it is the same recording, how far the file and the copy
  play, their decoder errors and, for FLAC, whether the audio fits its MD5 checksum.
- **Undo** then stands on the page, and in Activity. It asks too, and puts back the original files.
- **Cancel…** ends the comparison, the replacement or the Undo between two files. The page counts the
  files that were not started. A file already replaced keeps its Undo. After a cancelled Undo,
  **Undo** puts back the rest.
- A replacement you undid in Activity is not offered on the page again.
- When the background server stops answering meanwhile, the page says so. Look in Activity for
  what it wrote before you try again.

**More about the results:**

- **Plays with glitches**: an MP3 whose music jumps where frames are missing or damaged, with
  where it jumps (0:02, 0:04 and 127 more). It is information: nothing is held or removed for it. Home counts
  these files, Review's reason says where the music jumps, and the Library's State filter **Plays
  with glitches** shows them. See [Full-decode
  verification](../business-logic/full-decode-verification.md#plays-with-glitches).
- **Not verified yet** also takes, once, each MP3 whose earlier check showed an old
  encoder's warnings (for the glitch check) or checksum mismatches (to see whether the encoder
  left the checksums empty; those no longer count as damage). The result says how many were
  checked again. It does not find every file with glitches: [what it leaves
  out](../business-logic/full-decode-verification.md#which-files-are-checked-again).
- The same choice checks a Verified WavPack, Matroska or WebM file again if the old check
  could not read its header. For any such recheck, **Can't be decoded** replaces **Verified**
  only when two decodes agree and the file still matches its Library size and date.
- **Quick glitch check for MP3s** does only the glitch check, for the MP3s
  checked before it existed. It reads each file's frames and decodes nothing, so it is much faster
  than a full check. Their decode results stay; it can only add Plays with glitches. **Read at
  once** sets how many files it reads together (2). When the network share drops, it pauses and
  keeps what it checked; **Continue** goes on when the share is back. An MP3 whose findings were
  judged under another sensitivity than the chosen one waits for the next full check; the result
  says how many. See [the glitch check
  alone](../business-logic/full-decode-verification.md#the-glitch-check-alone).
- A check that cannot be completed (no ffmpeg, a crash, a read error on the share) is [no
  result](../business-logic/full-decode-verification.md#a-check-that-fails-is-no-result): the file
  keeps its earlier one, or stays to be checked. The result says how many, and how many files
  were not there or changed meanwhile. None of them counts as verified.
- Verified files are decoded to their end and checked whole. The line above the cards counts those
  that were decoded but not fully checked for glitches by themselves, and says for how many MP3
  files the glitch check is complete.
- **A wrong length in the header:** when today's integrity check found that an MP3's header gives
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

<a id="check-files-again"></a>

## Integrity check

Open **Tools > Files and sound > Integrity check** to find files whose structure is damaged. It reads
parts of each file and saves a verdict. Nothing in your files changes. Damage inside the sound
needs the [Full decode check](#full-decode-check). Open it from a damaged result to check
that recording from start to finish. Both checks point to **Repair files** when a repair fits.
Otherwise, compare the damaged file with a backup. The link opens the file for review.
You still need a separate preview and confirmation to change it.

The first line says how much of your library was checked, and how many by an older version. In the
list of tools it says **OK** only when every file was checked. Otherwise you see how many are **not
checked**.

1. **Files to check.** Choose one:

   | Card | What it checks |
   |---|---|
   | **Selected in Library** | The tracks you selected before you opened the tool. |
   | **Checked by an older version** | The files whose verdict is no longer trusted. |
   | **Never checked** | Tracks without a verdict, such as new ones. |
   | **An album or a folder** | A folder with its subfolders. An empty box is the whole library. |

2. **Check.** The button says how many files it reads. **Pause** keeps every verdict so far, also
   after a restart, and **Continue** checks the rest. **Cancel…** asks first. The verdicts it saved
   stay.
3. **Review.** The files that need a look come first, with the verdict before this check beside
   today's. The buttons above the list show one kind at a time: **Needs a look**, **Passes**,
   **Damaged** or **Couldn't check**. Select a file to read what was found.

- **No damage found** appears only when every file of your choice was read. Otherwise the page
  says how many were checked, such as **No damage in the 4 files checked**, and names the rest
  under **Couldn't check**.
- Files that the last scan could not read belong to the check, too. They are often the most
  damaged ones.
- Files whose drive was away at the last scan can't be checked. The page counts them: **3 could not
  be reached**. Connect the drive, scan, then check again. Files you deleted don't count.
- **Repair these files** opens [Repair files](#repair-files) for the songs with a matching
  repair in this result. In the details of one file it opens just that song. Check the plan
  there before you decide. If the check for a repair failed, try again before replacing a song.
- A file that changed since the last scan is not checked, and neither is one that does not answer
  or that left the library. The list says why. Scan its folder first, then check again.
- An answer belongs to the files you checked. When you choose another card, it steps aside; back at
  the first card you see it again.
- The list holds up to 10,000 files, the worst first. The counts cover all of them.
- With a verified automation writer the check runs on the server. It goes on when you close the
  window.
- When the server stops answering, the page says so and looks for the check again. **Activity**
  shows it, too.
- After a restart the list may not know the earlier verdict. It then says **Not known**.

### Files checked by an older version

Older versions judged some files differently from today's check. Two examples: MPEG Layer II audio
under an .mp3 name had "no MPEG audio header", and an M4A whose container still counted a removed
video track was "truncated". Such a verdict reads **Checked by an older version: check again** in
Library and Review, and it never counts as damage.

- **Check again** under Home's **Also waiting for you** opens the tool and starts with these files.
- Full Auto's repairs and Write a cover's trim check such a file again first and decide on today's
  result. A file they cannot check again is left as it is, with the reason.
- Review's Apply also checks such a file again before it plans a repair. One it cannot check
  again is left out as **Check again first**.

The same job is `library.integrity_recheck.run` in the [automation guide](../automation.md). Its
`which` chooses the outdated files (the default), those never checked, or all.

## Files that changed by themselves

Open **Tools > Files and sound > Files that changed by themselves** to check whether a file's contents
changed even though its size and date stayed the same. Opening the page only reads saved records.
Your music stays untouched.

If your library is empty, choose **Add folder** to pick your music folder. Scan it, then come back.

### Check your files

1. **Scope.** The card says how many files have a record and when the latest one was made. Then
   choose:
   - **Which files** lets you choose **Selected in Library**, the entire Library or one saved folder.
     Right-click the songs and choose **Open in Tool** to start with just those files. Continue
     keeps that list even if you select other songs. Results, export and decisions use the same list.
   - **Reading speed** and **Pause after**: see [Speed and pauses](#speed-and-pauses).
2. **Check 2,410 files.** One check does both:
   - It compares a file that has a record with that record.
   - It records a file that has none, for next time: a small SHA-256 value, the size and the date.
     It also remembers the sound separately where the format allows. When only the whole file could
     be recorded, the file's details say so. Earlier records stay in place.
3. **Review.** The line above the list says what the check found and when. The buttons show one
   group at a time, each with its number:

| Button | What it shows |
|---|---|
| **Needs a look** | The file is missing, or its contents or sound differ and no save explains it. |
| **Sound not compared** | The file was saved after its record was made, and the record has no sound to compare with. Damage would not be noticed. |
| **Saved since then** | The file was saved after its record was made and its sound still matches, BeatNeat saved it, or you use it from now on. |
| **Unchanged** | The whole file, or its sound, matches the record. |
| **First record** | The file had no record before. The next check compares it. |
| **Couldn't read** | The file could not be read, changed during the check or could not be compared by sound. Try again when it is available and no one is changing it. |
| **All** | Every checked file, also those an earlier version listed without a record. |

- **Older M4A files.** Some lack a file type header. BeatNeat can still compare the sound
  when it can account for every sample of one AAC-LC track. Otherwise it compares the whole
  file only. A sound check does not mean that BeatNeat can edit the file.
- **The answer is for the folders you chose.** For one folder, the line below it starts with
  **Only** and the folder. Files that were not checked on one day show the first and the last day.
- **No file changed by itself** needs a check of all these folders that ran to its end, and an
  answer for every file. Otherwise the line says what is left, for example
  **2 could not be read** or **The latest check did not end**.
- **3 could not be reached** are files that the last scan could not reach, because their drive or
  folder didn't answer. No check reads them. Connect the drive, scan the Library and check again.
  Files that you deleted or moved are only named: **2 files are no longer there**.
- Select a file to see what was found, what was compared, and when and by what it was recorded.
- **Show in folder** opens the album folder. **Copy path** copies the full path.
- **Save the list…** saves the group you see, every page of it, to a new CSV file. The list
  includes full paths. Choose a new name if a file is already there.
- While a check runs you can still browse the saved results.

An ordinary scan records size and time only. A fingerprint can identify a recording, but it can't
tell you whether every byte is the same.

### Before you decide

**Compare a changed file with a backup copy first.** A difference alone can't tell what caused it.
**Open Compare with backup copies** beside the file opens [that tool](#compare-with-backup-copies).
This page can't repair or replace files.

| Result | What it means |
|---|---|
| Changed by itself | The whole file differs despite the same size and date. A change to tags or artwork can also cause this. |
| The sound differs | The audio portion differs. Sound-only checks cannot detect a tag or cover change. |
| Earlier records disagree | The earlier checks disagree about the same file. BeatNeat keeps them separate. |
| Sound changed on save | The file changed with a save and the sound differs. Check your backup before deciding which version you trust. |
| Sound unreadable | The sound could be read before and can't be read now. Check your backup. |
| Smaller file | The file is smaller. BeatNeat can't separate the sound from the tags. The file might have been cut short. |
| Tags or cover changed | Only the tags or the cover changed. That is normal after a save. BeatNeat can't tell a damaged tag from a changed one. |
| Saved, sound not compared | The file changed with a save, and its record has no sound to compare with. BeatNeat can't tell a normal save from damage. |
| Missing | The file is not at its place. **Open Compare with backup copies** says whether it can come back. |
| The file matches, The sound matches | The file, or only its sound when that is all the earlier record covers, matches. If the whole file matches, BeatNeat updates a changed date. |

A locked file keeps its earlier finding. A later tag save or outside move also keeps that
finding for the same Library entry until you compare the song again. If the sound now matches
the record after a save, the new comparison shows **Tags or cover changed**.
If BeatNeat changes a song during the check, the next check shows its new state.

BeatNeat tries a missing or moved file once more at the end. If another program rewrites
the song while BeatNeat reads it, BeatNeat starts that song over. After three such changes it
reports **Changed while this check ran** and keeps the earlier record. Removed songs count as
**No longer in the Library**. Continue keeps the original folders even if you add others.

### Use the present files from now on

You trust the file as it is now? Then BeatNeat can compare with that version from now on. This
replaces BeatNeat's earlier record, never the music file, and it has an
[Undo](#undo-a-decision-to-use-present-files).

- **One saved file.** Select it and choose **Use this file from now on…**.
- **Every saved file.** Under **Saved since then** or **All**, the bar below the list offers
  **Use 41 saved files from now on…**. It covers all pages of the list, not only the one you see.
- **A file whose sound was not compared.** Listen to it, or compare it with a backup copy first.
  You can accept these one at a time only. The question names what was not compared, and the size
  before and now.
- **A file that needs a look.** Check it against your backup first. Then select it, or several
  with Ctrl or Shift, and choose **Use these files from now on…**. **The earlier record is given
  up. BeatNeat can't tell any more whether this file was damaged before.**

BeatNeat reads each file again first. A file that no longer is the version you saw keeps its
earlier record, and the page says how many did. Files that need a look, and those whose sound was
not compared, are never part of **Use 41 saved files from now on…**.

Pause and Continue work here too. If another check saves a new result while you pause, BeatNeat
skips that song even when the two checks show the same time. If you approved a list before updating
to 0.9.6, confirm the number again. Songs already accepted stay accepted.

<a id="undo-a-decision-to-use-present-files"></a>
**Changed your mind?** BeatNeat keeps the earlier record of each file you accepted:

- **Undo the latest decision…** below the list brings back the earlier records of all its files.
  The line beside it says how many files and when.
- **Undo…** beside an accepted file does the same for the files you select.

Each file then shows the result it had before, and the next check compares it with the earlier
record. Your music stays untouched. A question names the number of files first, and **Pause** and
**Continue** work. You can make the same decision again later.

Some files keep their record. The page names them with the reason:

- the file was saved again since. If you saved it outside BeatNeat, scan it before its Undo;
- a later check or decision has a newer result;
- the file can't be read or left the Library.

If you cancel the Undo, the page says how many files are left. Decisions made before version 0.9.10
have no Undo, because the earlier record was not kept. The details of such a file say so.

### Where the records come from

A Rename in BeatNeat retains the record, including after an Apply. A move outside BeatNeat
may need a new record. BeatNeat recognizes its own Apply, lyrics, cover, leveling, trim, repair,
conversion or Undo only where the
completed change record proves the earlier and present bytes. A conversion to another name needs
a retained record of the original.

**Recorded** shows when a record was made and by what. **This page** means an earlier check here.
**Duplicates** can supply a whole-file or audio-only record. A completed **Manifest check** can
supply a whole-file record. Manifest checks can reuse an earlier value for an unchanged file, so
the manifest date can be later than the original read. The page looks for those manifests when you
start the check.

### Speed and pauses

**Gentle** reads at about 30 MB/s by default, **Normal** at about 100 MB/s, and **As fast as
possible** has no speed limit. Actual speeds depend on the drive. The estimate updates as the
files are read. **Pause after** has no limit unless you set hours for this session. You can leave
the page while a check runs. **Pause** keeps the completed files. After a restart, a time limit or
a drive that stops responding, choose **Continue** to start another session. An unfinished file
starts again from the beginning. If the Library database is busy, BeatNeat tries again before
pausing for **Continue**.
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

**Tools > Files and sound > Sound workshop > Trim** finds songs with:

- a long silence before the music starts or after it ends;
- a piece of the previous or next song, on a recording made from the radio.

You see and hear each place, then trim the songs you mark. Nothing looks or trims by itself, and
Full Auto never trims. It is the [Sound workshop](#sound-workshop) with the step **Cut silence**, in
place of the originals. What counts as silence is set in Settings.

1. **Look.** Under **Which songs**, choose the whole Library, the selection, an album or a folder,
   then **Look for songs to trim**.
   This reads files and changes none. You can listen to what it found while it goes on, pause it and
   go on later. A file that has not changed is not read again.
2. **Listen.** **Start listening** shows one song at a time. The picture shows the sound around the
   cut; what goes is shaded. The table below has the keys.
   - **Play what is removed**, **Play the new start** and **Play the new end** play that part.
   - Drag the line to move the cut, or use the arrow keys on it: Left and Right move it a hundredth
     of a second, with Shift a tenth, and Page Up and Page Down a second.
   - **Put back** returns the line to where it was proposed.
3. **Trim.** **Trim N songs…** lists every cut of the songs you marked, the tags that go with it and
   the songs that can't be trimmed, and asks before anything is written.
   [What a trim changes in a song](#what-a-trim-changes-in-a-song)
4. **Undo.** **Undo N trims…** lists the songs it puts back and asks first; **Undo** in Activity
   does the same. There, **Cancel** ends it after the current song, and **Undo** then takes the
   rest. Trimming them once more shows a new preview first. **Esc** goes back, as
   **Back** does.

**Where to look** leads from a song, or from the results of a trim, back to the first page.

| Button | Key | What it does |
|---|---|---|
| **Mark to trim** | T | Adds the song to the ones to trim and shows the next. Nothing is cut yet. |
| **Keep as is** | N | Takes the song off the list. The next look does not bring it back. |
| **Skip for now** | S | Decides nothing and shows the next song. |
| **Take the mark off** | U | Takes the song out of the ones to trim. |
| **Next** | J | Shows the next song. |
| **Previous** | K | Shows the song before. |
| **Play what is removed** | Space | Plays the part that goes, and stops it again. |

The keys do nothing while you type in a field.

**Mark every Sure song** marks the songs that only lose exact silence. Songs with another copy to
compare are left out. The songs you marked stay marked until you trim them or close BeatNeat, also
when you go to another tool. The preview covers every marked song.

**What you decide while the songs are checked counts.** A song whose mark you took off, or whose cut
you moved, is left out of this trim. The question names it. A moved cut stays marked for the next trim.

**A song that can't be trimmed loses its mark,** so that the ones after it get their turn. The page
names it with the reason, and the table of the trim lists all of them.

**The sound stops when you leave the page.** A song that you started in Library goes on.

**When a trim can't start,** because a song or a setting changed while you were asked, nothing is
trimmed. The page names the song and what changed.

**After a crash, a power cut or an error in the middle:**

- A look goes on from the last folder it finished. It loses at most 30 seconds of reading.
- The page says how many songs were trimmed before a trim stopped, and the error if there was one. **Open
  Activity** shows the trim as one row, with one Undo for all its songs and one for each.
- If **Continue** can't go on yet, the page says why: the songs' folder is away, or no recovery folder is
  set. The trim stays paused and its songs stay marked. Put that right and choose **Continue** again,
  or choose **Cancel**.
- The next start finishes the song that was being trimmed, or puts its original back. While that could
  not be done, such as while its drive is not connected, the page and Activity name the song with the
  same words: the reason, and where its original is in your recovery folder.
- When only the Library could not be updated, such as while another program kept it locked, the page asks
  you to scan the song's folder. The song itself is right.

**How sure** says how far to trust a proposal:

| How sure | What it means |
|---|---|
| **Sure** | Exact silence. |
| **Likely** | Near silence, with faint noise in it. Listen before you trim. |
| **Check it yourself** | Something points to a cut, and only you can tell. |

**Another song at an end is always Check it yourself,** whatever speaks for it. So the songs under
**Sure** only lose silence, also when you mark them all.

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
- Such a file can't be marked. To trim it all the same, tick **Trim this file anyway** first. The
  tick holds until you close BeatNeat or the file changes.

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

**Keep as is** takes a song off the list, also when the file has another name or other tags since.
**Take back** undoes it at once, and the list **Kept as is** has **Bring back** for each of those songs.

**"Nothing to trim" means that every file was checked.** Otherwise the page counts what is open, such
as "48 could not be reached · 2 could not be read", and the steps **Check** and **Review** get no
green mark. A look at some songs only does not take these numbers away. A look at the entire Library
counts anew. Songs left alone on purpose are not counted here.

**To read files again,** for example after a network drive was away:

- When files could not be reached during a look, the page says how many. **Look for songs to trim** reads
  them once they are there again.
- "3 were not there at the last scan", under the cards that choose where to look, counts songs that no
  look can open yet. Connect their drive and scan first.
- **More > Look at this song again** reads the song you see, and its other copies.
- **Couldn't be read last time** takes all of those. It is there only when there are some.
- **Read them again**, below **Selected in Library**, also reads tracks that were read before.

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

## Split albums into songs

An album can be one long FLAC or WAV file. A cue sheet, a small text file beside it or inside the
FLAC, says where each song begins. **Tools > Songs and albums > Split albums into songs** makes one
FLAC file for each song, without any loss.

1. **Look.** **Look for albums** goes through the files of ten minutes and longer in your Library, or
   in one folder. **Choose a file…** opens one file, also a shorter one. In Library, select one long
   file and choose the tool there. Looking changes no file.
2. **Check.** Choose an album. The page shows its songs with number, title, artist, length and new file
   name, and the space they need. Double-click a title, an artist or a file name to change it. Album,
   album artist, year, genre and the folder can be changed above the songs.
3. **Split.** **Split into N songs…** shows every new file and asks once. What you saw is what is
   written. After the split, BeatNeat checks the new songs against the copies it wrote.
   A different file with the same name still gives a warning.
4. **Undo.** **Undo the split** moves the new songs to the recovery folder. If the big file was moved
   away, it comes back first. **Undo** in Activity does the same.

**Where the values come from:**

- Album, year, genre and cover come from the big file, and from the cue sheet where the big file has
  nothing. Where the two disagree, the page shows both.
- Titles and artists come from the cue sheet. A missing title becomes *Song 3*, for example.
  A missing artist falls back to the album's artist. Song numbers can begin at 02 or higher.
- File names follow [your own naming rules](settings.md). Song 0 gets `00 - ` before its title so it
  sorts first. You can change its file name too.
- Lyrics, a rating, loudness values and MusicBrainz numbers belong to the whole file. The songs don't
  get them, and the page names what stays behind.

**If the last song is unusually long,** check whether the list ends too soon. Several songs may
still be together. The note shows both lengths and leaves your choices alone.

**The letters of an old cue sheet** are often not written down. BeatNeat takes the ones that fit the
sheet, the file's name and its tags. When BeatNeat guesses, it asks you to check the letters.
If a name looks wrong, choose others under **Letters**. You can see the changes before you write.

**Sound before song 1** stays at the start of the first song. The preview shows how long it is.
Choose **Make it a song of its own** to save it as song 0, *Before song 1*, for this album only.
The sheet may also mark silence outside the file. BeatNeat adds none.

**If a cue sheet doesn't fit,** the page points to the line and says why. It may name several
different files, contain a data track or run past the end of the file. BeatNeat also stops if a
song would begin between two samples or has a mark that a cut file can't keep.

**How the songs are written:**

- BeatNeat cuts at the exact sample. A pause before a song stays at the end of the song before it, as
  on the disc.
- Before the first song gets its place, all new files are read again. Joined together they must be the
  big file's sound, sample for sample.
- All songs are written, or none. After **Cancel**, a failure or a power cut the big file is as it was.
  BeatNeat clears what was begun at its next start.
- An existing file is never replaced.

**Afterwards:**

- The new songs are in the Library at once, without another scan.
- [Duplicates](duplicates.md) doesn't offer the songs because of the big file, nor the big file because
  of the songs.
- The big file and its cue sheet stay. **Move the big file and its cue sheet to the recovery folder
  afterwards** starts off. With the tick, they go once every song is written and checked. A big file
  that is in a playlist stays, and the page says so.
- A song you changed or a local playlist file uses stays when you undo. If BeatNeat has a record of
  songs in Plex playlists, it warns you how many would lose their places. It doesn't ask Plex.
- If you stop Undo, BeatNeat tells you how many songs still wait. You can choose Undo again.

The tool needs FFmpeg to write FLAC files, and a
[recovery folder](activity-undo-and-recovery.md) for Undo. Set both in Settings.

<a id="repair-mp4-containers"></a>
<a id="all-audio-repairs-in-one-step"></a>

## Repair files

Open **Tools > Files and sound > Repair files**. The first four checks look for audio
damage. **Hidden songs** is off until you choose it.

| Repair | What was wrong | What changes |
|---|---|---|
| **Broken MP3 endings** | The last piece is incomplete. Some programs refuse to write tags. | Only the broken piece goes. Missing music cannot be restored this way. |
| **Wrong MP3 lengths** | Players show the wrong length. | The playing time is corrected. The [details](scanning-and-the-library.md#repairing-damaged-audio-losslessly) list the rarer cases. |
| **FLAC files** | A forgotten padding block, or frames that fail their check. | The padding joins the tags, or the file is encoded again without loss. |
| **Wrong MP4 sizes** | The file still counts a video that was taken out. | Only that size. |
| **Hidden songs** | Windows hides a song from Explorer or a player. | Only the Hidden mark. |

**Finding hidden songs on Windows.** Select songs or choose a folder. Leave the folder box
empty to check all your library folders. Tick **Hidden songs** and start the check. You can
cancel and continue later. BeatNeat checks only songs it knows. A date is the last day on which
BeatNeat changed or renamed this song, as far as its records show. It does not tell you who hid
it.

Tick each song you want to see again. **Tick all** leaves these songs out. A name starting
with a dot or a hidden folder can hide a song on the share itself. Those songs are listed
separately and left alone, as are Windows system files, links, and songs that are only online.
Review the changes and confirm once. BeatNeat clears the mark on the same file. The song itself
isn't touched, so it needs no backup copy. Check again for any audio repairs.

**Undo** here or in **Activity** puts the mark back, also after BeatNeat renamed the song. When the
song's tags or audio changed since, undo that change first.

In Settings, **Check for hidden songs** controls whether the box starts ticked. It never
starts a check on its own. Only Windows uses the Hidden mark on songs.

It works on [the new tool page](#the-new-tool-page):

1. **Scope.** Choose the tracks selected in Library, the files flagged by the
   [integrity check](#integrity-check), or an album or a folder. An empty folder box is the whole
   library. Untick a repair to leave it out. The page says how many files no chosen repair fits,
   and how many could not be reached because their drive was away at the last scan.
2. **Check** only reads. It lists each file once, with every repair it needs.
   If files share a name, the list and the confirmation include enough of the folder to
   tell them apart. Ticking a repair takes it out of the count waiting for your choice.
3. **Review.** **All repairs** is the first of the buttons above the table. **Can't repair** says
   why, for example a copy whose audio is lost. **Not checked** lists the files that could not be
   read. **Nothing to repair here** appears only when every file was checked.
4. **Repair 9 files…** plans all the ticked files, shows every change and asks once. A file that
   changed since the check is left out, and the question names it. If one changes while the
   question is open, only that one is left out, and the result names it.
5. **Undo…** puts the originals back.

**Listen before you tick.** Three kinds of file never start ticked, and **Tick all** leaves them
out:

- a song that may be cut short, including an MP3 whose end needs repair. Look for a complete
  copy first. Repair cannot bring back missing sound.
- an MP3 with two formats in it, such as a short mono piece before a stereo song. After the repair
  players may show only the length of the first part and stop there;
- a FLAC whose audio doesn't match its own checksum, or that has none. Some of it may already be
  damaged, and after the repair nothing shows that any more. Compare it with a backup if you can.

**Needs your choice** counts the files still waiting for your decision. Open it to see
those files. A file you tick there stays visible so you can change your mind. The question
before the repair marks each of these files again.

- Every audio repair keeps the tags, covers and ratings. The new file is checked before it takes the old
  one's place, and the original is kept in the recovery folder.
- A file with two repairs gets both, one after the other. If you cancel in between, the first one
  stays, the result says so, and **Undo** still puts the original back.
- If the background server stops answering during a repair, the page looks at the record of repairs.
  What was repaired has its **Undo…**. For a file whose result is not known, look in **Activity**.
- When another program has a song open at the wrong moment, the song can keep a hidden name for a
  while. The message names it. Don't delete it: **Undo**, or the next start of BeatNeat, gives the
  song its own name back.
- **Library > More > Check and repair files > Repair MP4 containers…** and the track menu open the same page for the
  selected files, with that repair ticked.
- An approved file is repaired at Apply under **When an approved file is damaged: Repair it first**.

Automation does the same with `audio.repair_files.preview`, `.execute` and `.undo`. You accept each
file that may lose audio by itself. The operations for one kind of repair, such as
`audio.repair_mp4_container.preview`, still work.

[Automation reference](../automation/reference/audio-repair-and-conversion-operations.md)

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
- Chapter marks move with the music. The preview says how many begin or end at the cut, or go with
  it.
- The preview lists each of these. Measure the album's loudness again afterwards if you use it.

**When a file is left alone**

| The file has | Why |
|---|---|
| A cue sheet or cue points | Their times would point to the wrong moment. This includes a `.cue` file beside the song that names it, also as `Song.wav` when the song is now `Song.mp3`. |
| Cue points or a beat grid from Serato, Traktor or another DJ program | The same. BeatNeat does not move them. |
| Markers, loops, labels or timers in a WAV or AIFF | The same. |
| Synchronized lyrics, in the tags or an `.lrc` file | The same. They may stay when only the end is cut and every line is still inside. |
| Chapter marks that can't be read | They couldn't move with the music. |
| Damage | Repair or replace it first. A cover with a problem is no damage to the audio: it stays as it is. |
| Tags that cannot be read or changed safely | Nothing in them may be lost without saying so. |
| Changed since the cut was planned | Look for the cut again. |
| A recording that begins in the middle of a stream | An MP3 from a stream recorder can start with frames that need earlier data. The message gives the shortest cut at the start that works. |

**Afterwards**

- The original is in your recovery folder, byte for byte. **Undo** in Activity puts it back.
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
    original's copy in your recovery folder. Each start looks again.
  - A song you renamed, moved or deleted meanwhile stays as you left it.
- A write-protected song is not trimmed. Remove the protection first.

The operations are in the [automation guide](../automation/library.md#trimming-the-start-and-end-of-songs).
[How the change is kept safe](../data-safety/audio-repairs-and-conversions.md#trimming-the-start-and-end-of-a-song)

## Files named as another format

Some files hold AAC (MP4) or another format under an .mp3 name. BeatNeat reads their tags, but
cannot write them. **Tools > Files and sound > Files named as another format** gives each file the
extension of what it holds.

1. **Look in.** Choose a folder, or leave it empty for the whole Library.
2. **Check** reads what every file really holds. **Pause** keeps the place and **Continue** goes
   on with the next file.
3. **Review.** A row shows only what changes, for example **.mp3 → .m4a**, and what the file
   holds. The pane shows the whole name. WAV files ending in .wav or .wave already have the
   right name. **Same new name** means two files would get the same name.
4. **Rename 29 files…** checks each file again, shows the new names and asks once. A file that
   would now get another name than the list shows is left out. The bytes, the tags and the folder
   stay. For matching names, check the folder in the list and the confirmation.
   Plex playlists, stars and plays follow the file when you have set up Plex to carry
   them over. Local playlist files follow the change when their updates are on.
5. **Undo…** gives the files their old names back. It is in Activity too.

**Keep their name** lists the files the tool does not rename. The pane says why:

| Shown | Why the name stays |
|---|---|
| **Name taken** | A file or folder already has the new name. |
| **Same new name** | Two files would get the same name. |
| **Already in Library** | The Library already lists this name. Check that entry. |
| **Name not checked** | BeatNeat could not check the destination folder. |
| **Not only audio** | The file also holds video, subtitles or another track. |
| **Can't be read** | BeatNeat cannot read which tracks the file holds. |
| **Needs converting** | A new name would not help: older MPEG audio ([Layer II](review-and-apply.md#damaged-files-at-apply)) or a format the Library does not read. |

**Can't be read** above the table lists the files the check knows nothing about: another program
holds them open, their drive is away or was away at the last scan, or they start like no format
BeatNeat knows. While there are any, the heading names them and never says that every name is
right. Close the other program or connect the drive, scan, then check again. Files you deleted or
moved are not among them.

- While **Matroska: rename audio-only WebM and MKV to .mka** is on, the check also proposes the
  .mka name for .webm and .mkv files that hold only audio. Media servers skip them under the old
  names.
- While **Files named as another format** in Settings is set to leave the files, the rename is
  refused and says so.

## Compare with backup copies

For a few songs, select them in Library and choose **Open in Tool > Compare with backup copies**.
**Selected in Library** checks only those names at the same relative paths in your backup folders.
A missing or unreadable copy leaves that song unchecked. A difference can be an earlier edit.
This check skips the Library history and manifest. It cannot restore files.
Choose **Every backup copy** and start a new comparison to investigate moves or preview a restore.

**Compare with backup copies** (Tools > Files and sound) answers one question: **is any music missing
since a backup copy was made?** A backup copy is another drive or a share with the same folders as
your library. In Settings, search for **mirror folders**. Under **Compare with backup copies**,
enter the full paths in pairs, one `Library folder=backup folder` per line. The check only
reads your music and the backup copies. Check the recovery folders shown before starting.
Only files with a matching recovery copy that BeatNeat kept can be restored here. When a
restore includes other songs from the same album, the Restore button counts them before you
confirm. The results update for all of them. The album totals include differences from before
BeatNeat first saw the files.

### The answer

Choose **Compare now**. The page then answers first:

- **Nothing is missing.** Every audio file of your backup copies was compared, and its song is in
  the Library: as the file itself, or as the copy that BeatNeat kept of a duplicate.
- **Nothing else is missing.** Some songs of the backup were removed in BeatNeat. They are not in the
  Library any more, so the page says how many there are. **Show the 3** lists them:
  - when each one was deleted, or removed as a file that can't be read;
  - whether it can still come back from the recovery folder, or is only in the backup.
- **Files are missing.** You see them by album, the album with the most missing files first.
  - **Restore** beside an album brings back the files whose copy is still in the recovery folder.
  - **Only in the backup** means BeatNeat cannot restore that file here.
    **Show in folder** opens the backup copy.
- **Gone or different before BeatNeat first saw them.** BeatNeat has no record of what happened to
  these files. Look at them yourself.
- **Something was not compared**, for example **1 folder doesn't answer** or
  **2 could not be read**. The page names each folder, file or link with the reason. A sleeping
  share never makes every file look missing.
- **1 Library folder has no backup copy.** You chose no backup folder for it, so nobody can say
  whether music is missing there. Add one in Settings.
- **Is this the right backup folder?** Almost no file has a place in the Library. A backup folder
  needs the same folders inside as the Library folder it belongs to.

**Nothing is missing** never shows beside one of the others, or after a check that you stopped.
**Show only what is left open** beside the heading lists what was not compared and what was gone
before BeatNeat.

These files count as missing too:

- an empty (0 byte) file;
- a file that changed since BeatNeat last read or wrote it;
- a file whose sound is not the backup copy's when no write by BeatNeat explains that, for example
  a song that lost its end, also when BeatNeat renamed, repaired or converted it later. Its details
  say how much smaller it was than the backup copy;
- a song that is gone while another song has its name now;
- a file that BeatNeat moved, converted or kept instead of a duplicate, when the copy that should
  be there is gone or no longer has its size.

**Repaired and converted songs.** Their sound is no longer the backup copy's, so BeatNeat compares
the original in the recovery folder. When that original is gone and another program changed the song
too, nobody can tell. The song then stands under **Not compared**: listen to it to the end.

**Removed songs.** A removal explains only the song that was removed. When a song was lost first,
and BeatNeat then removed another file of its name, the lost one still counts as missing. The same
goes for a song that you deleted, copied back and lost later.

**Removed duplicates.** The song is there when the copy that was kept is there, and is still what it
was. BeatNeat needs one of two proofs:

- Its records: the file has the size and the date of its last scan or write.
- Its sound: when the records don't fit, BeatNeat listens to the file and to the backup copy. The
  page counts the files meanwhile, and you can stop.

A kept copy without a proof stands under **Not compared**: listen to it to the end. A copy with
another song, or without its end, counts as missing.

**Songs that another program changed.** They can be named although they are there, most of all by
SHA-256: their bytes are not the backup copy's, and BeatNeat has no record of the change.

**By size only.** By default BeatNeat compares sizes, not the contents. A damaged song that kept
its size is not noticed. To read both copies completely, set
**Compare with backup copies: matching** to **By size and SHA-256**. That takes much longer.

**Every kind of audio.** Formats that BeatNeat doesn't read (such as `.m4r` or `.spx`) are compared
too. Recycle bins and other system folders at the top of a drive are not looked into. The page
names them.

**Two backup copies.** A song that is missing from both shows once. Its details name every copy.

### The files

**Show the files** lists each file. The buttons above the list show one kind at a time:

| Button | What it shows |
|---|---|
| **Missing, empty or changed** | No move, removal or change by BeatNeat explains these files. |
| **Not compared** | BeatNeat could not read or check these folders or files, so it can't say whether music is missing. |
| **Removed by BeatNeat** | You deleted them in Library, or BeatNeat moved an unreadable file to the recovery folder. They are not in the Library. |
| **Replaced by a better copy** | Removed as a duplicate. The copy that was kept is in the Library and still has the song. |
| **Gone before BeatNeat saw them** | They were gone or different before BeatNeat first scanned their folder. |

- Unchanged files, and those BeatNeat renamed, moved or wrote, are only counted.
- Select a file to see what happened to it and whether it can come back.
- Tick files and choose **Restore…**. Missing files that can come back are ticked. What BeatNeat
  removed on purpose waits for your choice. One question names every change first.
- The question also names the playlist files that change, and what the kept copy gives back.
- After a restore only the restored files are compared again.
- **A ticked file that is not restored** is named with its reason. It comes back without its tick.
- A file that fails doesn't stop the others of its batch (256 files). BeatNeat then stops before the
  next batch, unless **Failed batch** in Settings says to go on. The files that were not tried stay
  ticked: choose **Restore…** to go on. You can stop a restore between two files.
- **A restore that broke off** after its file was back is finished at once. When that isn't
  possible, for example because the drive is full, it waits in
  [Activity](activity-undo-and-recovery.md#activity): choose **Try again now** there. BeatNeat also
  tries at the next start.
- **Pause** keeps what was found. **Continue** goes on from the first file that is not compared
  yet. When files came or went in the backup copy meanwhile, the comparison starts over.
- **Undo…** after a restore, or **More** > **Undo the latest restore…** later, puts things back as
  they were before it. See [Undo a restore](#undo-a-restore).

### The scheduled Library manifest check

The API server checks the Library against its previous manifest weekly (Sunday at 03:00 by
default). It reports files that became empty and audio files gone or changed without a recorded
move, removal or write, before the next backup copies a loss. Its findings join this list, and the
page says when the last check ran and when the next one is due. Tick **Run a Library manifest check
first** to run one now. A scheduled check is an operation run with **Pause**, **Continue** and
**Cancel**.

### Undo a restore

The Undo of a restore gives back what the restore changed:

- Each restored song goes back to the recovery folder. You can restore it again later.
- Its playlist lines point to the kept copy again.
- The kept copy gets back the rating, plays, tags and Plex details that the restore took from it.

A review comes first: it names the songs that go back, the ones that stay and the playlist
changes. Then one confirmation moves the files. The Undo shows in
[Activity](activity-undo-and-recovery.md#activity).

A song stays in the Library, with the reason, when BeatNeat can't be sure:

- it changed since the restore, even by one byte, or can't be read;
- its restore broke off and still waits in Activity;
- it was removed or restored again later;
- the copy that stayed in the Library is gone, or BeatNeat can't prove that it is the same
  recording from start to end: another version, mono instead of stereo, or a damaged end;
- Plex doesn't answer, so its rating and plays can't be given back;
- another song that shares its rating or tags has to stay.

**Ratings and plays since the restore.** What you gave the restored song in Plex goes to the kept
copy too. A rating you gave the kept copy itself stays, unless
**Duplicate copies: ratings** says otherwise; the review names what is left behind. If it can't go
to the kept copy, the song stays. To undo without it, choose **Carry what can be carried**
in **Duplicate copies: user data**.

**Stop.** The Undo stops between songs, and also while it reads the files. The songs that are left
can be undone later. **Undo the latest restore** runs as a job: follow it or stop it in Activity.

**If BeatNeat can't finish a move**, for example because a playlist is open in another program, the
page names the file and the reason:

- The kept copy keeps its rating and tags, and the songs after that one wait in the Library. The
  page says how many.
- Restart BeatNeat to finish the move. If the background server does the writing, restart the server.
- Then undo the restore again for the songs that waited.
- If your player saved the playlist first, BeatNeat finishes the move and leaves that playlist as it
  is. The review names it, so you can change the song's line yourself.
- If a restart doesn't help, the review says where the song is in the recovery folder.

**No Undo for some restores.** These can't be undone:

- restores made before version 0.9.10, because BeatNeat didn't record which songs belong together;
- a restore made while Plex couldn't be reached, for the songs with a rating, plays or tags in
  Plex. The restore couldn't take them back from the kept copy, so nothing can be given back.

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

**Missing albums** (Tools > Songs and albums) lists the albums MusicBrainz knows for an artist that
your library lacks. It only reads: it never downloads music and never changes a file, a tag or a
Library record.

- **Start it from an artist.** Right-click a track and open **More**, or right-click an album. Choose **Missing
  albums of this artist…**. Check the suggested artist and start the search. On a
  compilation's track it uses the track's artist; a Various Artists album has no such item.
  From Tools, type the artist as your library names it and press Enter.
- **What you get.** The heading counts the missing albums ("5 missing of 14"). The line under it
  names the MusicBrainz artist, how it was found, the filters used, and what each release type lacks.
- **When nothing is missing.** The heading names what was compared: "Nothing missing for Mara Quill
  in what you chose: Albums, EPs · 1990-1999 · Official only".
  - When some release groups could not be compared, it counts the others: "Nothing missing for Mara
    Quill in the 12 release groups compared". The line under it says what was left out: release
    groups without a date while you chose years, or those past the 5,000 one check reads.
  - The list then shows the albums you have, each with a check mark.
  - It also says so when MusicBrainz lists nothing for the artist, or nothing fits the filters.
- **When MusicBrainz doesn't know the name**, the list says so beside it. The pane shows up to three
  artists of your library with a similar name. **Check Mara Quill** checks that one.
- **When a drive was away.** "2 files could not be reached at the last scan" counts files of this
  artist.
  Their albums can be yours and still be listed as missing. Connect the drive, scan, and check again.
- **The buttons above the table.** **Missing**, **In your library** and **Missing and owned** list
  one kind each, with its count. They read nothing again.
- **The selected album.** The pane beside the table says why it is missing, or how your library
  has it. **More > Open on MusicBrainz** opens its page in your browser.
- **Which MusicBrainz artist.** The one your matched files name, else the one MusicBrainz
  artist search whose name is the artist's. When several artists share the name, the results
  list them. Select the right one and choose **Use this artist** beside the result. **More > Choose another
  artist…** lists them again.
- **What "in your library" means.**
  - Your matched files belong to the release group: their applied MusicBrainz match, or the
    approved choice of their current research, names it.
  - Or, for an album of the artist whose files are not matched yet, the release group has the
    same title. Case, accents, punctuation, "&" for "and", a leading "The" and a qualifier such
    as "(Remastered)" are ignored. **Missing albums: count a title match** turns this off.
  - Such an album counts as one release group of its title: the single, the EP or the album as
    its track count suggests (1-3, 4-6 or more tracks), then the one released nearest its year.
    The others of that title stay missing, and the pane beside the table names your album.
  - The artist's albums are the albums whose album artist, or track artist without one, is the
    artist, as the Albums view groups them.
- **Release types.** Interviews, audiobooks, spoken word, demos, DJ-mixes, mixtapes, remixes
  and field recordings are Other. An album MusicBrainz marks Live or Compilation is Live or a
  Compilation (a live EP stays an EP). The rest are Albums, EPs or Singles. The results are
  sorted by release type (the Release type column); sorting by another column changes that.
- **Filters.** Release types, a year range ("1990-1999", "1990-" or "1994") and official releases
  only or all releases. **As in Settings** is the choice made in Settings (below).
- **Check.** The discography is read 100 release groups at a time from the MusicBrainz mirror when
  one is set, else from musicbrainz.org at its rate limit, with the percentage and the time left.
  **Pause** ends it between pages. When MusicBrainz does not answer, the check pauses the same way
  and the line above the results says why.
- **Continue.** It goes on with the same artist and filters. When you change one, the results are
  marked out of date and Continue is off: check again, or set it back. **Cancel…** asks first, then
  ends the check. The pages read are kept in the cache (in memory while this window only reads), so Continue and
  another filter do not download them again. If the discography changed on MusicBrainz since,
  every page is read again, so no album is missed or listed twice.
- **Export.** **More > Export as CSV…** saves the albums listed now as a CSV file: artist, type,
  title, first release date, release group ID and link, whether your library has it and how. It
  reads nothing again.
  - Only a check that read the whole discography is exported. Until one has, Export says so, and a
    stopped check never leaves part of an export.
  - The file is UTF-8 with a byte-order mark, so a spreadsheet shows accented titles.

| Setting (Settings > Identification and research > Research) | Key | Default |
|---|---|---|
| **Missing albums: release types** | `missing_albums_types` | Albums and EPs |
| **Missing albums: official releases only** | `missing_albums_official_only` | On |
| **Missing albums: count a title match** | `missing_albums_title_match` | On |

<a id="approvals-put-back-by-a-failed-apply"></a>
## Give back lost approvals

Before 0.8.62, a Bulk Apply that stopped part-way put every file it had written back from its
verified backup, but left each file's approval marked as used. Review then showed the file as
applied and no longer offered it to write, though its tags were never written.

**Review > Other lists > Give back lost approvals** gives those approvals back. Until 0.9.8 the
tool was named Approvals put back by a failed Apply; the search in Tools still finds that name.

1. **Check** reads BeatNeat's record of its own writes and then each file it finds there.
2. **Review** lists each file whose approved write was put back, with nothing newer about it. The
   row shows the title and artist, what you approved and what happened, for example **Put back,
   file 6 of 23**. Select it for the whole story.
3. **Give back 12 approvals…** asks once. Each file's proposal is selected again, and the file is
   approved and ready to write in Review. No file is written. **Open Approved in Review** on the
   result shows just the restored approvals and brings the list into view.
4. **Undo…** marks the approvals as used again. The give-back is one row in
   [Activity](activity-undo-and-recovery.md#changes-in-other-programs) too, with the same Undo.

The buttons above the table show one kind at a time:

| Button | What it holds |
|---|---|
| **Can be given back** | The file still holds exactly its bytes from before the Apply, and nothing newer was decided about it. |
| **Left out** | Files in doubt. They cannot be ticked, and the pane says why. |
| **No longer in the Library** | Files moved to the recovery folder or gone from disk. |

**Why a file is left out**

- A newer decision exists for it: an approval, your own values, a Keep, a hold, a rejected release
  or any other choice, made by you or an agent, also when the file has no current research.
- It was written, researched, confirmed for Apply, moved or removed again since.
- It changed since its write was put back, or nothing proves that it did not. When Apply had
  repaired the file first and put the repair back too, the bytes from before the repair count, if
  the journals prove both.
- The Apply that wrote it still needs transaction recovery. Use **Check and resolve** first.
- You undid the write yourself with Undo. That was no failed Apply, so its approval stays used.
- Its drive or share can't be reached, another program holds it open, or the last scan did not find
  it. Its approval still waits: the heading counts it as not checked. Connect the drive, close the
  program or scan its folder, then check again.

**Good to know**

- Each file is read again just before its record changes. One that changed since the check, or got
  a newer decision, is left out with its reason.
- An error of one file leaves out that file only. An error that every file would meet (another
  process writes, a busy database) ends the run. **Undo…** is there for what was given back.
- While the window only reads and the automation server writes, approve the files again before you
  apply them through the server: their earlier approval was used by the write that was put back.
- **Undo…** gives each record back exactly what it held, while nothing about the file changed
  since. Otherwise the file stays as it is, with the reason, so a fresh approval is never lost.
  Files whose give-back you undid are still listed, and no longer announced.
- When there are any, Home's Configuration and health shows a one-line notice with **Show the
  files…**, which opens this tool and checks at once. It is information, not a failure.

The HTTP API, MCP and the command line have the same preview, give-back and Undo:
`review.rolled_back_approvals.preview`, `.execute` and `.undo`.

## Check matched tracks against MusicBrainz

MusicBrainz's editors keep correcting titles, artist credits, albums and release dates. Open
**Tools > Songs and albums > Research > Check your matches again** to bring those corrections
to tracks that were matched and written earlier. Choose **Look up songs** to return to Research.
Switching between the two keeps their lists separate.

**Choose how old a match must be.** The page says how many tracks are matched to MusicBrainz, how
many are due, where the requests go (your MusicBrainz mirror, or musicbrainz.org at one request
per second) and about how long it takes.

- **Check** (for example **Matches older than 90 days**) is saved at once, by the background server
  while it writes. It is the same choice as in Settings (below).
- A matched track whose file can't be found is left out, for example because its drive is offline.
  The page says how many there are.
- Files you deleted or moved are only named: **3 files are no longer there**. There is nothing left
  to check, so they never count as not checked.
- When online lookups are off, the page says so and opens Settings.
- When the counts can't be read, the page says why and tries again after 15 seconds.

**Check.** The button names the number: **Check 456 tracks**. It reads each due track's recording
from MusicBrainz as it is today.

- The page says whether the check runs in this window or on the background server.
- **Pause** ends the check before the next track. **Continue** checks the tracks left, with the
  age it was started with.
- **Cancel…** asks first, then ends the check and discards its place. **Start over…**, beside a
  paused check, does both and starts anew, with the age chosen now.
- You can leave the page: the check goes on, and Home lists it with the same controls.
- Closing BeatNeat pauses it first. After a restart, **Continue** on Home or on the page goes on
  with the tracks left.
- If the background server stops during a check, the page says so. **Try again** looks how far
  the check is and offers **Continue**.

**The result.** The Review step counts new proposals from this check. The card says how
many proposals still wait in Review and what they change.
**Open 21 in Review** shows exactly those, including proposals that were already waiting
when the check reached their tracks. Proposals you decided or replaced drop out.
Nothing changes until you approve and apply a proposal
there, with its preview and backup. Undo works with either backup setting.

- **MusicBrainz has nothing new** means that every track that was due was compared and none
  differs. **No new proposals** means that some were not: the check ended before them, their file
  can't be found, or there was no usable answer. The card counts them and gives the reasons. The
  **Check** step then has no green mark and says, for example, **3 not checked**.
- A track with no difference gets no proposal. A field you changed yourself (in Review, even
  only its capitals, or with the tag editor) is never proposed over, and a change you rejected is
  not offered again until MusicBrainz changes it again, also after the cache is pruned.
- A track whose MusicBrainz data of the match is not stored gets no proposal the first time:
  the check records MusicBrainz's data, and the next check compares with it.
- The page counts the recordings MusicBrainz merged or removed. They are never proposed:
  **Research** beside them finds the tracks' current recordings, up to 256 at a time. A track
  leaves this list once it was researched.
- The desktop checks the whole Library. Selected tracks, a folder or an album can be checked
  through the automation interfaces (`library.musicbrainz_recheck.start` with a `scope`).

**Check matched tracks after** (Settings > Identification and research > Research) decides how
old a match must be before it is checked: 90 days by default, or every match. A match counts
from its approval or from its last check.

## Read cover facts

Albums can flag an album whose cover is small, or whose tracks embed different pictures, once it
knows what each track's picture is: its size, its type and a fingerprint of the image (the
**cover facts**). After a scan, BeatNeat reads the missing or changed covers when it is idle.
It waits on battery power or during a full-screen game. If either starts during the automatic
read, the read pauses. Choose **Continue** in Activity when you are ready.

For an immediate read across the library, choose **Tools > Covers, names and genres > Folder
artwork > Read the rest now**. To see the details first, search for **Read cover facts** in
Tools or use the offer in Albums. Activity shows progress, the estimated time left and Stop.

- The card at the top says how far your library is covered: **81% of your tracks have cover
  facts**, with how many tracks are read, how many are still to read, how many changed since they
  were read, how many could not be read, and when the last read was.
- **Read 27,562 tracks** reads every track that has no facts for its current file. Only the
  picture in the file's tags is read, never the audio, and no file changes. BeatNeat skips tracks
  with current facts. After the change to how oversized Matroska pictures are reported, it reads
  Matroska and WebM files whose tag was unreadable once more. Other facts stay current. When every
  track has cover facts, the button is unavailable and says so.
- **Tracks that can't be read.** A track with a tag or a picture that can't be read has no cover
  facts, also when an earlier read met it. It is tried again when its file changes. The page counts
  these tracks, and the files the last scan could not reach or could not read, beside the button.
- While it reads, the page shows the progress and the time left: "4,210 of 27,562 tracks done ·
  15% · about 6 min left". **Pause** and **Cancel…** stand beside it.
- **Pause** ends the read after the tracks being read. What was read is stored, and the read lets
  go of its workers. **Continue** then stands in the place of Pause and reads only the tracks still
  missing.
- A paused read is kept, also after you close BeatNeat. At the next start the activity strip
  and Home offer its **Continue** too.
- **Cancel…** asks first, then ends the read and forgets its place. What was read stays stored,
  so the next start reads only the rest.
- Leaving the page does not stop the read; closing BeatNeat pauses it.
- When the read ends, the page says how many tracks were read. **Show 41 albums with a small
  cover** and **Show 63 albums with mixed covers** clear the previous album search and show only
  the matching albums. **Every track was
  read** and "No album has a small cover or mixed covers" appear only when the cover of every track
  is known.
- **Cover facts in Settings** opens the setting for scans.
- The read runs in this window while it holds the database writer, else on the automation
  server, like the automation interface's read.
- While BeatNeat writes files (an Apply, Full Auto, a removal), the read waits between tracks,
  so the two never compete for your music drive.
- Each read is one row in [Activity](activity-undo-and-recovery.md#activity) under **Scans**: "Reading cover facts finished".
- A scan already reads each new or changed MP3's tags, so it records that file's cover facts too
  (**Settings > Covers and art > Cover checks > Cover facts during scans**); FLAC, M4A and other files wait for
  the next read.
- **After a write.** Every write changes the file it writes (Review, Full Auto, batch writes, the
  tools, conversions, Undo, restores), so its cover facts no longer describe it: they are kept,
  marked as changed, and read again by themselves right after the write, in the background (the
  picture in the tags only, never the audio). Until then Albums leaves those tracks out of Small
  cover and Mixed covers, and the count line says so: "3 tracks changed since their cover facts
  were read". **Settings > Covers and art > Cover checks > Cover facts after writes** (advanced) can leave
  them for **Read cover facts** instead. Only a window that may write reads them (it holds the
  writer lease, outside Safe Mode); a file that cannot be read is tried again after it changes.
- Tracks whose file could not be inspected at all (a damaged, zero-filled file) have no picture to
  read: they are never selected. The page counts them as **could not be read**.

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

Helpers start as work arrives. After five minutes without work they close to free memory.
They start again when needed, including for the background server and the command line.

Choose **Compare workloads** under **Library and scanning > Work at once**. **Own values**
keeps your choices, including any unsaved edits. Compare these limits before saving.

| Choice | Worker processes | Shared reads | Duplicate analysis | Conversion | Full decode |
|---|---|---|---|---|---|
| Quiet | 1 | 1 | 1 | 1 | 1 |
| Balanced | Automatic | 8 | 3 | 8 | 8 |
| Fast | Automatic | 16 | 6 | 12 | 12 |

A choice fills in the five existing controls. Adjust any number under Advanced or discard
the changes. A higher limit can help on a fast disk but may slow down other work.
Quiet lets one background task at a time read a song, even on a local disk. Scans,
playlist searches, duplicate analysis, Full decode, conversion, leveling, trimming,
fingerprints, Mood and BPM and key share the allowance. Each tool keeps its own limit too.
In the terminal, HTTP API and MCP, read `settings.presets` and pass a set from `workload`
as the `changes` of `settings.update`.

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
