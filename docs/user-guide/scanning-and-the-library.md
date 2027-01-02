# Scanning and the library

**[User guide](../user-guide.md)** · Previous: [The desktop app](the-desktop-app.md) · Next: [Fingerprinting](fingerprinting.md)

Scan your music folders to see your tracks and albums in the Library. A scan reads each
file's tags and technical details without changing the file.

The app saves this list on your computer in an SQLite database. It uses the list later
to identify recordings by sound, research releases, show suggestions in Review and
apply changes you approve.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/library-midnight.png">
  <img src="../images/library-daylight.png" alt="The Library Tracks view with pipeline counts, saved views, track filters, the selected row and its details." width="900">
</picture>

<sub>The Library, with the pipeline steps above the tracks (a synthetic library).</sub>

## Add folders and scan

If a folder is unavailable when the scan starts, check the drive and the folder, then
scan again. Library and Activity show the warning even if another folder was readable.
While Home updates the totals, it shows dashes. In Analytics, **Quality > Health** shows how many
tracks have fingerprints so you can tell how much of the library the copy counts cover.

Turn on **Scan hidden folders** in Settings > Library and scanning > Folders and scanning to include subfolders whose names
start with a dot. It starts off. Discovery continues to skip hidden files and staging copies.

The Library header has the **Tracks / Albums** switch, the pipeline counts and **Scan now**.
Under **Folders**, choose a folder to see its songs. **All folders** brings the other
folders back. Search and the other filters still apply. The menu beside the chosen folder
lets you hide its subfolders while browsing. Browsing leaves the scan list alone.

1. Open **Add** and choose **Add a folder…** for a folder the Library keeps, or **Add
   files…** for single files in this session. **Include subfolders of new folders** decides
   whether a new folder's subfolders are read.
2. Press **Scan now** to read every folder on the scan list. No music files change.
3. To scan a subset, open **Manage scan list** from **Add** or the chosen folder's menu.
   Check the folders and files you want. The header checkbox selects them all.
   **Scan now** then reads **Scan 2 folders now** for two folders.
   **Remove from scan list** takes the checked items off the list without changing any files.

A folder scan counts the files it reads, then checks for missing tracks. If playlist
checks are on, it also checks folders for playlists. Each step has its own count.
The activity strip shows time left once there is enough information to estimate it.
When you change a filter, **Reading…** means the dimmed rows still belong to the previous view.

Choose **All tracks**, **Needs attention**, **Ready to review**, **Recently changed**,
**No cover** or **Lossless** under Views. Each count says what the view lists together with
the search and the filters that are on.
Library search, artist counts for genre repair, album cover matching and lyrics lookup
recognize different ways of writing the same letters, such as Straße and STRASSE.
Accents still matter. File locations keep their own matching rules.

The first page in **All tracks** can show its total while the other view counts load. Search and
the filter row narrow the chosen view. **Clear** returns to All tracks.

**Needs attention** shows missing tags or covers, audited damage, similar audio and missing tracks
from a single-disc album when the saved track positions agree. In a folder where the same album
title has different credited artists, Library leaves completeness unknown. The **Needs** column
shows whole labels and counts any that do not fit. Double-click the cell to see the available
fixes. Close **Details** or use the horizontal scrollbar when the columns need more space.

The counts read **N scanned › N fingerprinted › N identified › N to review**. Each count is a
button: scanned, fingerprinted and identified clear the filters and list those tracks in the
Library; to review opens Review with the proposals to decide. **Cancel scan** shows beside Scan
now while a scan runs.

**Not fingerprinted** on Home opens the same list in Library. It includes songs that have
yet to start, songs waiting their turn and songs being fingerprinted now. Songs that failed,
are blocked or are too short to fingerprint are outside this count.

## Trust tags by folder

If you have already checked the tags and covers in a folder, open **Settings > Library and
scanning > Folders and scanning > Your music folders > Trust tags by folder**. Enter one full folder path per line and
save. You can enter up to 64 paths. The list starts empty and stays on this computer.

For example, enter `D:\Music\Checked` on one line and `!D:\Music\Checked\Incoming` on
the next. The first folder and its subfolders use the tags and covers in the files. The
exclamation mark restores normal research inside Incoming. The nearest folder wins, in any
order. Adding an Inbox folder leaves these choices alone.

- **Library** marks the Folder column. **Deep Research** starts its text search with the
  song's own title and artist when both are available.
- **Review** keeps the current fields selected. Check differences and blanks, then untick
  **Keep** for any value you want to change. Choose a different cover for the song if needed.
  Saved song choices and field locks still apply. Approve All and Full Auto leave undecided
  changes for you.
- [**Sync to Plex**](plex.md#sync-modes-and-blank-values) marks the songs and shows differences.
  Check the proposed changes before confirming. Empty fields never clear Plex values.

Remove a line and save to undo that preference. Changing this list does not edit any songs.

## Inbox

Open **Review > Other lists > Inbox** to see new songs by folder and answer any questions.

Choose **Settings > Inbox** and [add a folder](review-and-apply.md#inbox-folders). The folders
stay on this computer. All folders start in **Prepare only**. New folders start with a check
every 15 minutes. Existing folders keep their schedule. A file normally waits until it has
stayed the same size and kept the same date for five minutes.

The window or server holding permission to write checks each folder. Without your
permission, BeatNeat prepares proposals for **Review > Inbox** and leaves files alone.
Allow only the steps you want for that folder. If the sound cannot be compared or
a copy cannot be filed safely, the song waits for you. A name alone cannot prove two
songs are the same. When a comparison offers no preview, both files stay in place.

Undo returns the songs to the Inbox and takes their entries out of the playlist.
If BeatNeat cannot tell which repeated entry it added, it names the song and leaves
those entries alone. A song you took back stays out of the next check.
For a separate Full Auto run, enable **Full Auto by hand may include Inbox folders**
and confirm that run.

## Audio origin audit

Open **Audio origin audit** in **Analytics > Quality > Health** and choose **Measure audio**. The audit
uses ffmpeg to measure the available Library files. You can pause and continue from the
current snapshots it has saved, or cancel. The Health chart shows the verdicts and the share of measured
files judged genuine lossless.

Each result shows a verdict, confidence band, measured cutoff when available and the evidence.
Sharp cutoffs may point to a lossy source or an earlier sample rate. A file with high claimed
sample depth and fewer bits in use can show padded bit depth. Soft cutoffs and weak signals can
leave the origin uncertain. A spectrogram from the results or a file's context menu shows up
to the first 90 seconds. Select **Show flagged files** and copy a results page as CSV.

**Duplicate quality from audio origin** starts off. Turn it on if you want the detailed
duplicate quality model to use current audit measurements with a supported verdict. Duplicate
removal still uses its own proof, preview and confirmation.

## Playback loudness tags

For folder, album or Library scope and methods that can change audio gain, open
[Audio leveling](tools.md#audio-leveling). **Loudness tags** audits the current tags on
the tracks selected in Library.

ReplayGain tells compatible players how much to adjust playback volume. Track gain levels
individual songs. Album gain keeps the volume differences between tracks on the same album.
BeatNeat measures the audio locally with FFmpeg. With loudness writes enabled, a Full decode
check in the same app session can supply recent measurements for the same file bytes. Plexamp
uses its own loudness analysis.

ReplayGain writes support MP3, MP2, M4A/MP4, FLAC, Ogg Vorbis, Ogg Opus, APE and WMA. For
`.opus` files, the write preserves the Opus output gain and existing R128 comments.

1. Select up to 256 tracks in **Library**. Open **Tools > Files and sound > Sound workshop > Level the volume > Tags only**.
2. Choose **Audit tags** to find missing gain or peak, conflicting album values and changes
   to album membership. Audit is available with loudness writes disabled.
3. To prepare a write, enable **Allow loudness tag writes** in
   **Settings > Audio and formats > Playback loudness** and return to **Preview changes**.
4. Review the current and proposed values and confirm **Write tags**. The operation keeps each
   file in place, verifies the audio payload and retains each full-file backup. Use **Undo last
   write** or the Undo receipt in Activity to restore the affected track or album.

The default is **Only where missing** with a reference of −18 LUFS and true peak. Existing
track values are kept. For a new album gain, select every track in the album's folder and
its disc folders, such as **Disc 1** and **Disc 2**. The tracks need distinct, complete
positions. When an album's membership changes, rescan it and use **Recompute** with the new
selection. BeatNeat can identify that change for the album tags it wrote.

[Playback loudness settings](settings.md#audio-and-formats) · [Automation recipe](../automation.md#audit-and-write-loudness-tags)

## What "identified" means

A track is **identified** when one recording identity is accepted for it:

- research found exactly one matching recording (waiting for you in Review, or already matching
  the tags), or
- you, or Full Auto, approved a candidate or your own values in Review, or
- BeatNeat wrote such an approval to the file (Review Apply, Bulk Apply, Full Auto).

It stays identified after a write: writing the approved tags, renaming the file, moving it into an
album folder, writing a cover or undoing a write do not change which recording it is.
**Ambiguous** means research left several candidates for you to choose from; **unresolved** means
research found nothing acceptable, or you kept the track as it is. A track changed outside BeatNeat (a rescan finds other bytes) is identified again from scratch. Processing a written track
again still researches it.

Older versions of BeatNeat reset the track to "not identified" on every write, so on a library
they wrote, the header, the State filter, Analytics and the Albums view under-count identified
tracks. The automation operation `library.identification.repair.preview` shows what durable evidence
(your Review decisions, research results, reviewer decisions) says about the tracks reset that way,
with counts by reason and the tracks it cannot classify; `library.identification.repair.execute`
with the preview's confirmation sets those states. It changes the database only, never a file,
records the run in Activity, and running it twice changes nothing. A track with no such evidence
stays "ready to identify": it was fingerprinted but never researched.

A rescan detects new, changed and missing files. Unchanged evidence is kept; a changed file's
identity is reset for the later pipeline steps that need it.

- **The scope is a snapshot.** It is taken before the scan starts, so changing the UI afterwards
  cannot broaden the running job. Folder roots and their recursion flags persist; explicit files
  are session-only and never broaden into a folder walk.
- **Progress and time remaining.** For folders, BeatNeat shows how many files it has read
  while it counts the music files in the background. The total is approximate because the
  folders can change. Selecting individual files gives an immediate total. Once BeatNeat
  knows the total, it estimates the time left from files finished during this scan.
- **Pause and continue.** Closing the window during a scan also asks it to pause after the
  current batch. Open Activity and choose **Continue scan** to scan the saved folders again.
  The count includes earlier reads, so a file checked twice can count twice.
- **Re-inspection after an update.** When an update widens what a scan reads, tracks with an older
  inventory snapshot are inspected again even when their size and modification time did not
  change, so existing Composer, Producer or Publisher tags are never presented as new proposals.
- **Counted MP3 lengths.** Many variable-bit-rate MP3s have no header that states their length, so
  players estimate it from the first frame and can be minutes off (a 3:40 song shown as 5:33). A
  scan counts such a file's frames: research, Review and Full Auto use the counted length, and
  Review's duration note names both values when the header's estimate differs. Research runs
  again only for files whose length changed.

## What a scan reads

Discovery and Mutagen audio inspection run outside the UI thread. They index `.mp3`, `.m4a`,
audio `.mp4`, `.flac`, `.ogg` (Vorbis), `.ape`, `.mp2` and `.wma` files (see
[Supported formats](#supported-formats)), and read file facts, existing tags and technical
metadata.

- AAC and ALAC stay in their MP4 container; an approved metadata or artwork Apply never transcodes
  any format. Raw AAC/ADTS is not a writable container and is reported as an inspection error.
- Unavailable roots and per-file errors are saved without stopping the rest of the scan.
  Cancelling stops safely after the current file.
- The Inventory count is the number of supported audio files under the saved Scan Scope roots.
  File Explorer's count of all files can also include WAV and SHN files, images, databases,
  archives and other unsupported items. Every supported format appears as a normal Inventory row;
  unsupported formats are never reported as scanned audio.
- An extension is no proof of a valid container. A zero-filled or damaged file is reported as
  holding no recoverable audio of its format, and fingerprinting does not launch `fpcalc` for it
  until a known-good source replaces it.

## Browse and select tracks

The inventory is paged from the database and sorted globally, so startup never loads a large
library into memory.

- **Loading.** The track table shows **Loading tracks** while the first page is read.
- **Suggestions.** Press **/** in Tracks or Review and type part of a name. Matches show
  artist, album, title or file and a count. Use the arrow keys to highlight a match,
  **Enter** to use it or **Esc** to close the list. You can keep typing your own search.
  **Esc** also clears the text of a search or filter field, on every page. Press it again to
  close the dialog or go back.
  For **Genre**, typing “rock” can show both Rock and Classic Rock. Choose Rock to see
  only tracks tagged with that genre. A large Library can take a few seconds to offer
  suggestions the first time.
- **Editing tags.** In Edit tags and Review, you can choose an existing spelling or type
  a new one. In fields that accept several names, separate them with semicolons. Choosing
  a suggestion changes only the name at the cursor. Review the changes before writing.
  When choosing a release or a source song, type to narrow the list. Check the path or
  release details before choosing. In Paste a track list, use the line number to tell
  repeated titles apart. **No line** leaves that song unpaired.
- **Write a cover.** With no Library selection, search by title, artist, album or path.
  Check the full path before choosing. This fills in one file and leaves the check to you.
- **Filters.** **Search tracks** searches the title, artist, album, file name and folder across
  the whole database, not only the loaded rows. Letter case doesn't matter: "strasse" finds
  "Straße" too. **State** offers closed views: waiting in Review,
  not fingerprinted, fingerprinted, ready to identify, identified, unresolved, failed, and the
  integrity and damaged-source views. **Format** keeps one file format (MP3, FLAC, M4A and MP4,
  Ogg Vorbis, APE, WMA or MP2). Choose **Quality** or enter an exact **Genre**
  or **Year**. **Plex** finds the tracks Plex lists, the ones you rated, or the ones anyone in
  your Plex Home played. It uses BeatNeat's daily read of your Plex library, matched by path,
  so a file keeps its plays when its tags change. Filters combine, keep the global SQL sort and
  paging, show filtered and total counts ("12 of 340 tracks"), and never modify files. The
  **Needs** filter sits under **Views**. **Clear** resets the filters. An Analytics drill-down shows as
  "From Analytics: …" with its own Clear; a drill-down of several chart marks, or one with the
  Analytics filters, shows each part as a chip you can remove on its own. The
  tracks are read in the background: the list on screen stays until the new one arrives, and
  typing in the filter box reads once you pause (a quarter of a second).
- **No size ceiling.** Scrolling fetches further 500-row pages in the background. While more
  tracks exist than are listed, the status below the table says so ("The first 1,000 listed ·
  scroll down for more"). The scroll bar reaches the last listed track. Shift+End extends
  the selection to the last column of the current row. Ctrl+A or the header Select All
  control selects every track of the current filter, listed or not. The tracks are
  read in the background ("Preparing selection of … filtered tracks…"), then the listed rows show
  selected, tracks listed later join the selection, and the selection bar and the actions count
  every one ("146,369 selected"). Clear, Escape, a click on a track or unticking the header while
  it is read stops it, and the selection stays as you left it. Click a box or Ctrl+click a
  track to leave it out or put it back. Shift+click another box to tick or untick the range
  between the two, including both ends. Clicking the track itself starts a new selection.
  After a tool writes changes, **Back** keeps the songs you selected on every page
  if they still appear at the same paths. New songs stay unchecked. If BeatNeat
  cannot check the whole selection, it clears the ticks and asks you to select again.
  Review reads its complete queue in bounded pages too, including queues of tens of thousands of
  proposals, and large decision selections are committed in restart-safe chunks of 500 records.
- **Columns.** The table starts with a selection checkbox and cover column, followed by
  **Title, Artist, Album, Year, Length, Quality, State and Needs**.
  - Small covers are loaded from the thumbnail cache or read from indexed files in the
    background. The table can scroll while covers load.
  - **Length** reads in minutes and seconds. **Quality** names the format and shows its recorded
    bit rate or lossless status when known. **Needs** shows issues found in the index, such as
    **No cover**, **No genre**, **No title** or **Damaged**. **Sounds like N others** counts
    other current tracks in the Library with the same saved Chromaprint fingerprint.
    **Missing from album** appears when consistent single-disc tags identify missing positions.
  - Double-click a Needs cell or use **Fix…** in Track details to open the existing review or
    preview for that exact track. The fingerprint chip opens its group in Fingerprint look-alikes,
    and the missing-positions chip reveals the track's album. Hover a chip for the indexed
    finding behind it.
  - In Library and Review, type in **Find a column** to narrow the list. A checked column
    marked **hidden for space** comes back when the window is wide enough. Clear its
    checkmark to keep it hidden. Hover a value or a Needs badge for help beside its row.
  - Click a data header to sort. The arrow shows the direction. Only the text in the
    sorted column turns bold. Drag a column edge to resize it. The text columns share the
    width available beside **Details** and show their whole value on hover.
  - A column you drag keeps your width (remembered with the layout) and the others make room;
    **Fit columns to the window** in the column menu gives your widths back to the fit. A
    horizontal scroll bar appears only when even those minimum widths do not fit.
  - Use **Columns** or right-click a column title to show **Folder**, **File**, **Path** and the
    pipeline columns. Adding a column keeps the ones you can already see. Scroll sideways
    when they no longer fit. **Folder** is relative to the library folder and shows the full path on hover.
  - Review's queue, the Albums list, Activity's journal tables and the look-alike groups
    fit their width the same way.
- **Track details.** **Details** toggles the panel beside the table. The cover, song,
  artist and album come first, followed by pending changes and issues. Use **Copy path**
  for the full address or **Show full path** to read it under the file name and folder.
  **Play**, **Show in Review**, **Research album** and **Edit tags** are on the selection
  bar below the table. **All details** opens the remaining facts. The panel includes pending
  proposal values, whether Plex lists the file, your Plex rating and its Plex plays (everyone in
  your Plex Home; point at the number for whose they are) from the daily Plex read, and the last
  verified change in the Recently changed window. **Show in Activity** opens its history and
  **Undo last change…** uses the same verified Undo as the track menu when available. Each
  name sits on the first line of its value however the value wraps, and a long path wraps at its
  folders; right-click a value for **Copy**, **Copy the whole value** and **Select all** (a copy
  is the value itself, without the hidden break marks).
- **Several songs.** Select two or more tracks to compare their tags, states, length and size.
  Open **What they share** in a short window. **Left out** tells you how many songs can open
  in Review and when you need a smaller selection to edit tags. **Change the limit** opens
  **Maximum tracks per tag edit**. Edit shared fields together. Set titles and individual
  track numbers one song at a time. **Number them** can number up to 256 songs.
  Scroll **Songs** to see the selection in table order. The list reads 100 songs at a time.
  You can keep working while the totals arrive or choose **Try again** if a read fails.
- **In a narrow window** the list keeps room for the names. The details pane gives up width
  first and closes when there is none left; it comes back in a wider window. A width you set by
  hand is remembered.
- **Track view preferences.** In **Settings > Library and scanning**, choose whether the
  **Track details pane** and **Cover** column start open. **Recently changed** shows verified
  BeatNeat changes from the last 30 days by default, newest first. Adjust the window in
  the same settings section. Turn on **Changes made outside BeatNeat** to include file
  changes that a later scan confirms against an earlier snapshot. Their date is when the scan
  observed the change. The table and Track details mark them **Changed outside BeatNeat**.
- **Selection.** Use the row checkbox to add or clear one track. Click another cell to select
  just that row or Shift-click a second row to select a range. The header checkbox selects or
  clears every track of the current filter.
- **Keyboard.** `/` focuses the track search. Up and Down move the selection, Shift+Down extends
  it and Ctrl+A selects every track in the filter, including later pages. Space ticks or unticks
  a focused box. Elsewhere on the row, Space plays or stops the track. Enter opens its details
  and F2 opens Edit tags for the selection.
- **Actions.** The bar below the table acts on the selected tracks: it says how many are selected,
  then **Identify**, **Research album** (research the selected tracks and their album; the ranked
  album and cover evidence waits in Review), **Edit tags**, **Play**, **Show in Review** (for a
  track whose State is Ready or Approved), **More** and, at the right, **Remove N from Library…** and
  **Clear**. When space is tight, the bar keeps **Identify** and, for songs waiting in
  Review, **Show in Review**. Other buttons move to the top of **More**. Open a submenu
  to see the actions in each group.

  | Group | Actions |
  |---|---|
  | Find and identify | Fingerprint, Process to approval, Full Auto Process, Approve all proposals |
  | Check and repair files | Check audio integrity, Repair truncated frames…, Repair duration header…, Repair FLAC…, Repair MP4 containers… (opens it in Tools), Take audio from a backup copy…, Convert WAV and SHN to FLAC…, Files named as another format…, Write a cover…, About integrity checks |
  | Plex | Sync with Plex, Sync Plex folder, Plex setup (while it is due), Plex artist items…, Duplicate albums in Plex…, Folder artwork… |
  | Tags and names | Edit tags…, Fill missing disc titles, sort names, artist lists and conductors, Paste a track list…, Copy album details…, Artist name spellings…, Release IDs…, Credits…, Copied comments…, Open Duplicates |
  | Library | Export?, Import tags from CSV? |

  Artist name spellings, Release IDs, Credits, Copied comments, Plex artist items and
  Duplicate albums in Plex open in [Tools](tools.md).
  **Open Duplicates** opens patterns and Past removals. Its **More** menu has the broken albums
  report and playlist repair. **Import tags from CSV** opens the column mapping dialog.

- **Double-click** a row in Library or Review to play that exact current file in the Windows
  default audio player.
- **Right-click** a track (or press `Shift+F10` or the Menu key) for every action above that acts
  on the selected tracks. **Open in Tool** lists tools for those songs. You can also open the
  containing folder, Show in Albums, Copy the path, Rename N files… (exactly the Library's
  selection) and Show in Activity. See [Right-click menus](the-desktop-app.md#right-click-menus).

The pipeline columns (shown from the column menu, and always in the track details) are
deliberately independent:

| Column | Meaning |
|---|---|
| **Metadata** | Whether tags and technical facts were read. `Read` never means fingerprinted or identified. |
| **Fingerprint** | The local Chromaprint stage. |
| **Provider lookup** | The online or cache lookup stage. |
| **Identification** | The outcome of the candidate evaluation. |
| **Confidence** | The conservative recording confidence; an em dash when there is none. |
| **Review** | Whether a sourced proposal is ready or has a decision. |
| **Candidates** | The number of saved candidates. |
| **Album Art** | Whether embedded art is present, an identified album still needs artwork, or a current image has an update proposed for Review. |

<a id="albums"></a>

## Albums: covers at a glance

**Albums** in Library's header (**Tracks | Albums**) shows the library as albums, to find the
covers that need attention and fix them. A cover is written only by **Write a cover**, Review or
**Use the album's main cover** (below), after the one confirmation, and files leave the library
only through the Recycle Bin's confirmation. Your choices (Tracks or Albums, grid or list, the tile
size, the filter, the sort and the one-track choice) are remembered.

- **Cover status.** In a narrow window the four cover filters share a searchable menu.
  Each shows the same count as its button. **More filters** still holds the separate
  action to read cover facts.
- **What an album is.** The tracks that share an album title and an album artist (the track
  artist when there is no album-artist tag), compared without case and with spacing folded: the
  same albums **Write a cover**'s "This album's files" writes. A title with its own disc number,
  such as "Hits (Disc 2)", stays an album of its own. Tracks without an album tag stay in Tracks;
  the count line says how many.
- **Album cards and tracks.** Cards show art, title, year, cover issues and how many tracks
  are waiting in Review. A known edition or consistent single-disc number tags supply a
  count such as **6 of 8 tracks**. Select a card to see its tracks beneath the grid.
- **Filters.** The view opens on **Needs attention**: albums with no cover, some tracks missing
  one, or a cover to check (and, once the cover facts are read, mixed or small covers). The chips
  are **Needs attention**, **No cover**, **Some songs lack covers** and **All**, each with its count.
  **More filters** holds **Check cover** (a stand-in cover written when no original was found, or
  a cover chosen in Review still waiting to be written), **Small cover**, **Mixed covers** and
  **Not identified**. Small cover and Mixed covers need the cover facts (each track's picture size
  and fingerprint, read once in the background); until then they are listed disabled, and **Read
  cover facts…** starts the read.
- **Sort** by album artist (the default), album, year, tracks, genre, cover state, tracks missing
  a cover, recently added or tracks waiting in Review; the arrow beside it switches between
  ascending and descending. The whole library is sorted, not just what is on screen.
- **One-track albums** are shown with the song's title on the tile ("1 track: Song"); **Hide
  one-track albums** leaves them out and **Group as Singles** gathers them in one Singles tile
  that opens them (**Back to albums** returns).
- **Grid or list.** The grid shows covers. Use **Size** to make them Small, Medium or Large.
  Click the box on a cover to add or remove just that album. Shift+click another box to change
  a range of albums.
  The list shows Cover, Album, Album artist, Year, Tracks and Cover state; right-click a column
  title for Genre, Formats, Added, Tracks without a cover and Waiting in Review. Click a column
  title to sort by it. Right-click an album (or the tracks in its details panel) for the selection
  bar's and the details panel's actions, which act on the albums' tracks, plus Open the album's
  folder and Copy the track paths (see [Right-click menus](the-desktop-app.md#right-click-menus)).
- **Speed.** Albums reads the library once and keeps what it read while nothing changes (a
  scan, a write, an Undo, a decision in Review or new cover facts make it read again), so
  switching filters, sorts and pages, opening Albums after Home, and the automation's album
  list answer at once. On a library of about 22,000 albums and 148,000 tracks the first read
  takes about a second and a half; later ones are immediate until something changes.
- **The badge.** Each album shows at most one: **Applied** (a cover written in this session),
  **Approved** (a cover chosen in Review, not written yet), **No cover**, **Check cover**,
  **Mixed covers**, **Small cover**, **Some missing**, or **Ready** (a proposal waits in Review).
  Help's state legend lists them under Album covers.
- **Details** shows the selected album: its cover (double-click for the full size), where the
  cover comes from, its size, whether the tracks agree, the tracks waiting in Review, one plain
  sentence saying why the album is flagged, and the actions. A live show's cover is the show's
  poster if one exists, otherwise the act's closest album cover. The optional **Look for show
  posters** setting adds licensed Commons posters to **Find a Representative Image**. A poster's
  shape is never flagged, and the sentence says so.
- **Actions.** **Choose a cover…** opens Write a cover with the selected albums' tracks audited.
  Choose a cover for each album before previewing. **Find a stand-in image…** opens the cover
  picker for stand-in search. **Research album**, **Identify**, **Show
  tracks** (Tracks, limited to the albums' tracks, named "From Albums: …"; Clear filters shows
  every track), **Show in Review**, **Sync with Plex**, **Folder artwork…** and **Play the first
  track** use the Library's own flows. With albums selected, **Move N files to the Recycle Bin…**
  moves their files after the same confirmation as in Tracks. Check the full selection before confirming.
- **Add to MusicBrainz…** (the details panel's More menu). It helps add an album research found
  no MusicBrainz release for, filled in from the album's reviewed tags and measured track
  lengths:
  - It's offered only once research has looked for every track and found nothing. Otherwise the
    menu item is unavailable and its tooltip says why: identify the album first (research may
    find it on MusicBrainz), or open its release if MusicBrainz already has it.
  - A local page opens in your browser first and shows exactly what will be sent. Press
    **Continue to MusicBrainz** to open the website's Add Release form.
  - On the website, check the release, sign in with your own MusicBrainz account and submit it.
    BeatNeat never asks for your MusicBrainz password and sends nothing until you press the
    button.
  - The release is seeded as an official album: change the type and status for a single, an EP,
    a live recording or a bootleg. Add the barcode and catalog number if the release has them,
    and change the medium format from Digital Media for a CD or vinyl.
  - Once MusicBrainz has the release, Identify finds it like any other.
  - Each album's page is kept in the cache folder's `musicbrainz-add-release` folder, written
    over each time. You can empty that folder at any time.
- **Keys.** Arrows move between albums, Space adds the focused album to the selection (or takes
  it out), Shift+arrows extend it, Ctrl+A selects every album shown, Enter shows the details, Esc
  clears the selection and then closes the details.
- **Settings > Covers and art > Albums view.** **Albums view: small cover** (300 px by default) decides
  when an album's cover is small; **Albums view: live shows** decides how a live show is told
  (genre Live Performance by default, or a date and venue in the title, either, or off); the two
  **Mixed covers** settings below.

### Album completeness

In **Library > Albums**, switch to the list to see **Completeness**, such as **12 of 14**. The
number counts distinct positions on the chosen MusicBrainz edition. **More filters > Incomplete**
shows albums with at least one missing position. Open **Details** for missing disc and track
numbers with titles, extra tracks and the number of folders. **Copy completeness as CSV** copies
the selected album's results.

The edition check uses a fresh tracklist already saved by research for the exact edition chosen
in Review or applied. Without a usable edition, the list and grid show the track count from
the songs’ own tags when available. This count alone cannot verify an edition. Details shows
**Unknown** for a missing, expired or unusable tracklist or conflicting choices. The check runs
in the background and makes no network calls.
Track folders can include an album's intentional disc folders.

### Mixed covers: use the album's main cover

The small pictures in Albums group copies of the same cover at different sizes. To see
which songs have each picture from the command line, use
`beatneat automation call artwork.album_covers` with the album key from `library.albums.list`. The result lists songs
whose covers you kept. A song that has not been checked is listed separately from a song
with no cover. Reading the list changes nothing.

An album is **Mixed covers** when its tracks carry more than one picture. Most often one song is
tagged with its original album while its file still carries a compilation's, a soundtrack's or an
iPod backup's picture. For such an album the details panel offers **Use the album's main cover on
N tracks…** (the amber button: it leads to a write), and the selection bar offers **Use the
album's main cover…** for all selected albums. BeatNeat writes in parts of up to 500 tracks.

- **The main cover** is the picture most of the album's tracks carry (re-encoded or resized
  copies count as one picture). BeatNeat writes the largest copy that the album's own files
  hold, read from that file: nothing is searched online. A stand-in cover never counts as the
  main cover. **Mixed covers: main cover** can take the picture of the folder that holds most of
  the album instead.
- **The odd tracks** are the album's tracks that carry another picture, none, or one that does
  not read. A track that carries a smaller copy of the main cover is not odd: a cover is replaced
  only when it is wrong or missing, never merely because it is small.
- **When the most common pictures tie** (as many tracks carry one picture as another), there is
  no clear main cover and BeatNeat never picks one for you. The details panel offers **Choose
  the album's main cover…**, and the write confirmation shows the tied pictures side by side,
  large, each with its size, how many tracks carry it and from which folders. Nothing is
  preselected: choose **Use this cover** under one, and the album's tracks that do not carry it
  appear below, checked as usual; choose another to see its tracks instead. An album you leave
  unpicked is skipped (the confirmation says so, and so does the completion message). A stand-in
  never counts toward a tie. **Mixed covers: ties** can leave tied albums alone instead.
- **Left out:** an album whose main cover is smaller than **Albums view: small cover** (the panel
  offers **Find a better cover…** instead); and a compilation (album artist Various Artists, or
  most of its tracks carrying the compilation flag), because each of its tracks may keep its own
  original cover. **Mixed covers: compilation albums** includes compilations; while it leaves them alone
  (the default) they are not counted as Mixed covers at all.
- **You look at every cover first.** The one write confirmation shows each album's main cover
  large, with its size ("1,200 × 1,200 px"), how many tracks carry it and the file it comes
  from, and each eligible track with its current cover and a checkbox. Tracks with a saved
  cover or a decision to keep the current cover are left out. A stand-in starts unchecked.
  Check it only if the album's cover is right for it. The button counts what is
  checked. In a long list, use the page number to move between pages. Your ticks stay
  as you move.
- **The write** is the same cover write as Write a cover: each file is backed up and verified
  first, the tags and file names stay as they are, a track that changed since the preview is
  refused, and Activity lists the write as one row. With either setting, the completion
  message offers **Undo** to restore the original files. **Database history only** saves the old
  covers before releasing the copies. The backup choice shown in the confirmation
  holds even if you change the setting later. BeatNeat reads the written tracks again to
  update the Mixed covers count.

| Setting | Key | Default |
|---|---|---|
| Mixed covers: main cover | `mixed_covers_main_cover` | The picture most tracks carry |
| Mixed covers: compilation albums | `mixed_covers_compilations` | Leave them alone |
| Mixed covers: ties | `mixed_covers_ties` | Let me pick in the pre-review |

Automation clients read the same albums, states, filters and sorts with `library.albums.list`,
and plan, preview and write the main covers with `library.albums.mixed_covers.plan`, `.preview`
and `.execute`; a tied album is `needs_choice` with its `candidates`, and `.preview` takes the
picked picture in `choices`.

<a id="play-a-track"></a>

## Play a track

Select one track in Library and choose **Play** to hear it in the built-in player; **Stop** ends
it, and the status bar shows the position and length. In Duplicates, each copy has its own
**Play**: playing another copy stops the first, so you compare copies one at a time.

- MP3, M4A, FLAC, Ogg Vorbis, WMA and MP2 play directly. An APE file is first decoded by ffmpeg
  (the one set in **Settings > Audio and formats > Formats and conversion** for FLAC conversion) into a temporary file in BeatNeat's own temporary folder, which is deleted when playback stops.
- Only a current regular audio file inside your library folders plays. Playing never changes a
  file, the database or Plex.
- If the built-in player cannot run on this PC (no audio device), the file opens in the Windows
  default player instead. Double-clicking a file name always opens the Windows default player.

AI assistants and other automation clients can use
[`library.play`](../automation/playback-and-track-links.md#libraryplay) with a BeatNeat track ID,
a path or a Plex rating key. Save the ID to play the same song after Rename. If you give an old
path that is now missing, BeatNeat can tell you the verified current path. To play it in one
request, set `follow_renames` to `true`. If another song uses that name, give the ID instead.

`plex.track.links` returns links that open a track in Plex. A web page hosted
by an AI assistant cannot play files from this PC or reach a local server by itself: it shows the
Plex links, asks the assistant to play a track, or, in a desktop assistant app, calls the
playback-only MCP server (see [Automation](../automation.md)).

## Delete files

Select the songs in Library and choose **Remove N files…**, or in Review choose
**More > Remove files…**, for a recoverable removal. The confirmation gives the exact count,
size and destination of the selected files. If Plex is enabled, BeatNeat asks it to rescan the
affected folders after removal. If Plex rejects a folder scan, BeatNeat can request a scan of
the entire music library.

- Files go to the recovery folder by default. Choose a recovery folder in setup or before the
  first removal. **Where removed local files go** in Backups and recovery > Backups and Undo can use the Windows
  Recycle Bin for local files. Mapped drives and UNC shares always use the recovery folder.
- When a local playlist refers to a selected track, Preview lists the affected entries. If the
  selection would go to the Windows Recycle Bin, choose **Use the recovery folder for this removal**
  for Undo of the tracks and playlists together, or **Leave these playlists unchanged** to keep
  their existing entries and use Windows to restore the tracks.
- If a playlist cannot be checked or updated, open **More** in the removal confirmation for its
  path and reason. Select **Leave these playlists unchanged** to keep it and continue with the
  reviewed removal and other playlist edits.
- A library folder the playlist search couldn't look in is listed for information only. The
  removal and the other playlist edits go ahead without a choice.
- The preview lists matching lyrics or images that would lose their last track. A folder image
  can be included when all audio files in its single-album folder are selected. Companion files
  get verified backups before they move to their previewed destinations.
  Companions stay in place if their ownership changes or a verified backup cannot be made.
- Removed files disappear from the current Library and Review views and the next visible track is
  selected, without a second acknowledgement. Every outcome is recorded in Activity,
  and a partial failure still opens an alert you can act on.
- The move shows "X of Y files done · N %". **Pause** stops after the current file. The files
  left are kept on disk, so the removal stays paused when you close BeatNeat.
- **Continue** checks the files left again and asks you to confirm them before it moves them.
  Declining keeps the removal paused. **Cancel…** asks first and forgets the files left; the
  files moved stay recoverable.
- To restore files from the recovery folder, open **Activity** and choose **Undo…** on the
  removal. BeatNeat checks each copy against the fingerprint (SHA-256) recorded at removal,
  asks once, copies the files back to their folders and verifies them. It also restores
  companions from their verified backups. Use Windows to restore files from the Recycle Bin.

<a id="fill-missing-disc-titles-and-sort-names"></a>
<a id="fill-missing-disc-titles-sort-names-and-artist-lists"></a>

## Fill missing disc titles, sort names, artist lists and conductors

For songs you have already finished, choose which empty fields to fill. In Settings, turn on
**Fill missing disc titles**, **Fill missing sort names**,
[Save each song artist separately](review-and-apply.md#save-each-song-artist-separately)
[Fill missing conductor](review-and-apply.md#fill-missing-conductor)
or [Fill missing orchestra and soloists](review-and-apply.md#fill-missing-orchestra-and-soloists).
You can use any combination. They all start off. Manual Apply can use them all.
Full Auto skips the conductor, the orchestra and the soloists. The Tag editor can stay off.

1. In Library, open **More > Tags and names > Fill missing disc titles, sort names, artist lists and conductors**
   or right-click the selected songs.
   Choose **Selected songs** or **Whole library**. With nothing selected you can still check
   the whole Library. For conductors, orchestras and soloists, tick **Only songs I approved
   myself** to leave out Full Auto approvals. This starts off and leaves the other fields alone.
   To get missing conductor credits, choose **Research conductors**. The same lookup brings
   the orchestra and the soloists. The count uses
   saved approvals, including songs you approved in Review but have yet to apply.
   Check the number of recordings and confirm the MusicBrainz lookup. BeatNeat tries
   your mirror first if you set one up. **Stop** keeps the answers already saved.
   Choose **Research conductors** again to count what remains. This step changes no tags.
   You can confirm the latest count once within an hour. If MusicBrainz no longer has
   a recording, check the song’s identification in Review. BeatNeat skips that recording
   while the answer is saved.
2. Choose **Preview**. BeatNeat uses the saved research for the last approval you applied
   for that album. It skips approvals you undid and makes no new lookup. On a large Library,
   **Stop** finishes the current portion. After a stop or an interruption, reopen the window
   and choose **Continue** to pick up the same selection. The count includes songs saved
   just before an interruption. A song waiting for an approved Apply stays out of Fill.
   That Apply can add the missing fields. Fill keeps current proposals and fingerprints.
3. Read **Changes**. Only empty fields can be filled. A disc title comes from a named disc
   of a multi-disc release. An artist or album artist can get a sort name when its artist ID
   matches. **Separate artists** needs a collaboration. The artist IDs must already be in
   the file in credit order. Fill never changes those IDs. Check **Left out** and **Unchanged**
   for the other songs. If a song needs research first, research it again before trying
   another preview.
   - **Conductors.** Check the counts for your approvals and Full Auto’s. For a song
     Full Auto finished, the fingerprint must identify that exact recording or the song’s
     original album, disc and track, saved before Full Auto changed it, must match that
     recording on the approved release. For this second check, the original release
     year or release ID must match too. Conflicting MusicBrainz IDs rule it out.
     A missing disc number works only for a single-disc release. Check uncertain
     matches in Review. A work title alone can point to another performance.
     Fill checks saved approvals and recording credits before opening songs. If either is
     missing, the conductor needs research. Fill can still check other fields you chose.
     The counts for existing and conflicting tags cover only songs Fill could check.
   - **No linked work.** These songs are included in the proposed conductors. Some may
     be songs with an orchestra. Check them before you confirm.
   - **Orchestras and soloists.** They follow the conductor’s rules, with their own counts.
     A soloist is shown with the instrument or voice, such as Ana Vale (violin). Only
     classical recordings get soloists. MP3 files with ID3v2.3 tags get none. They count
     as unsupported.
4. Check the backup message. With full backups, it estimates how much space the originals
   need and on which drive. With **Database history only**, BeatNeat saves the old tags for Undo.
   Database history needs room for one temporary original at a time. To keep originals,
   change **Settings > Backups and recovery** and preview again. If only part of the selection
   fits, choose **Recovery limits** to see the setting or confirm the songs that fit now.
   After the write, **New preview for the rest** checks the remaining songs.
5. Choose **Fill empty fields** and confirm once for all the proposed changes. You can pause
   and continue the write too. **Left out** names songs that are busy, read-only or have
   changed. Close the other program or check the file, then choose **New preview for these
   songs**. When a drive goes offline or fills up, reconnect it or make space before choosing
   **Continue**. BeatNeat checks the recovery folder before it tries the next song. If the
   message asks for recovery, finish it first.

With either setting, use **Undo** on the single entry in Activity for this fill. BeatNeat restores
the available originals. It names songs it skipped because another program had them open
or because the song or its backup changed or went missing. Close the other program and
try Undo again. Restoring a song clears any Review approvals you gave it after Fill.
You can cancel between songs. **Partly undone** shows how many files are back.
Choose **Undo** again to try the remaining songs. Once all originals are back, Activity
no longer offers Undo.

## Edit tags

Choose a recovery folder in Settings before editing tags. BeatNeat uses it for the
verified copies that let you undo a change.

Select tracks in Library, then choose **Tags and names > Edit tags** or **Edit tags** from
the track context menu. If the editor is off, choose **Yes** to turn it on and keep working
with those tracks. **No** leaves your selection in Library. You can also change **Tag editor**
in **Settings > Tags and names > Tag editor**. The Writes section also links there.

Press **F2** to open the same form. One song shows its current tags. With several songs,
**Different values** means they disagree. Leave that field alone to keep each song's value.
**Song** groups the title, artist and genres. **Release** groups the album, album artist,
release date and track and disc numbers. **Credits** shows the composer and a read-only comment.
The count at the bottom shows how many different tags you changed. Resetting a field
removes it from the count unless a queued action still uses it.
For **Release date**, enter a year, a year and month, or a full date, such as
2009, 2009-03 or 2009-03-21.
BeatNeat checks that the file keeps the exact date. Some players and servers show only
the year. Separate multiple artists, composers or genres
with a semicolon. Comments are for reading only. If a date or number is wrong, a message
beside the field explains what to enter. It disappears when you correct the value.

Tab between fields. **Reset** puts one field back. Empty a field to remove its value, or
choose **Remove** beside different values. For 2 to 256 songs, sort the list first and choose
**Number them** to assign track numbers in that order. The total stays as it was unless you
edit it too.

Choose **Write to …** or press **Ctrl+Enter**. Check the songs, old values and new values,
then confirm once. The message in Library offers **Undo**, also available in Activity.
**Esc** asks before discarding changes. If a file has changed or is unavailable, check
the drive and scan again. Choose a recovery folder in Settings before writing.

Open **More ways** for **Set value**, **Clear** and other actions. Choose **Add action**
for each change, in the order you want them applied after your form edits. The text boxes
clear when the action joins the queue. Replace uses literal text. Case changes
offer upper, lower and title case. Templates use closed field names, such as `{artist} - {title}`.
Split and Join use a separator you enter and work on multi-value fields such as genre.

If a field policy prevents an edit, the editor shows which track and why. The
default limit is 50 selected tracks. In Settings, **Maximum tracks per tag edit** offers 100,
256, 500, 1,000 and **Unlimited**, or narrow the selection.

If Navidrome hasn't read a move yet, **Wait** gives it up to two minutes after you
confirm. If any move is still unread, the whole edit waits. To edit the other songs,
choose **Leave this song out** or **Leave these … out** and review the smaller preview.
**Write now…** opens a fresh preview. Writing before Navidrome reads a move loses
the song's plays and can cost it ratings and playlist entries. You must tick the warning
before confirming that choice.

### Custom text fields

Add the names you want to edit under **Custom fields BeatNeat can write** in Settings.
The list starts empty. Separate names with commas. **Edit tags** offers **Set value** and
**Clear** for those fields. **Inspect more tags** shows the existing custom text for the
selected tracks, including fields outside the writable list.
Track details and Saved Views mark values that exceed the indexed limit as **Too long to show**.
Open **Inspect more tags** to read the stored values directly.
To fill missing values for tracks already in Library, choose **Index custom tags** in the
Tracks column menu. Follow its percentage, time left, Pause, Continue and Cancel in the
activity strip. The job reads stored tags and updates the Library index. Ordinary scans
index custom text when they already need to read a new or changed file.

Names are matched without regard to letter case. Tag fields reserved for BeatNeat and
non-text native values stay protected. A custom field uses the file format's native text
storage in ID3, Vorbis comments, MP4 or APEv2. Each write uses the normal preview, verified
backup and Undo.

### Tags from names

Choose **More ways > Tags from names** to use names alone. The editor suggests a pattern
from the selected file names. **01 Title** reads the track number and title in
`01 Early Light.flac`. **Artist - Title** reads
`River Band - Early Light.mp3` as the artist `River Band` and title `Early Light`.
For numbered tracks in album folders, choose the preset that reads the album artist from
the folder above the album, the album from the file's folder and the track number and title
from the file name.

Name patterns fill standard tag fields. Choose **Custom** to insert fields from the editor's
list and type the literal text between them. The file name pattern leaves off the extension.
In the optional folder pattern, use `/` between folders. For example, `{albumartist}/{album}`
uses the two nearest parents below the configured Library root. A file with only one of
those parents is left out.

The live sample shows each matched value and its source. **Preview changes** checks the
whole selection and shows the exact changes and files left out. A name that fits in more
than one way is left out. Use **Apply changes** to confirm the reviewed batch.

Patterns fill empty tags by default. **Settings > Backups and recovery > Writes > Advanced >
Tags from names** allows replacements when field write policies allow. If you change it,
preview the edit again. Apply backs up the files and one Undo restores the batch.

### Large edits

An edit of more than 256 tracks runs in chunks of 256:

- The preview runs as a job. It shows a percentage and the time left, with **Pause**,
  **Continue** and **Cancel**. Continue reuses saved chunks in the overall percentage. The new
  estimate appears once the preview has measured its pace on newly planned tracks.
- Form edits take you straight to the question, with totals and a sample of changes.
  For actions or names, choose **Preview changes** and page through the result.
  **Rows per page** remembers how many tracks to
  show. Switch to **Left out** to see each refused track and its reason, or to **Unchanged**.
- For that paged preview, **Apply changes** asks for one confirmation for the whole edit.
  The write runs as a job too,
  with the same controls. Each chunk is checked again and backed up just before it is written.
- A track that changed since the preview is left out with its reason. The others go ahead.
- Activity shows the edit as one row. **Undo** checks each chunk, newest first.
  If a song or its backup has changed or is missing, Undo leaves that whole chunk alone
  and restores the other chunks. **Partly undone** means some files are back.
  Choose **Undo** again to retry only what is left.

The window stays responsive even with 300,000 tracks selected: the selection is listed and
sent by a background task, and the preview is shown a page at a time.

Apply backs up each changed file and keeps it at its current path.
The editor supports MP3, MP2, FLAC, Ogg Vorbis, Opus, M4A/MP4,
WMA, AIFF, WAV, WavPack, Monkey's Audio, Musepack, DSF and DSDIFF. Tags available to edit
depend on the file format (see [what each format can hold](#what-each-format-can-hold)).

MusicBrainz identity, ReplayGain and R128, cover art, and ratings and play counts have their
own review workflows. The editor shows these fields for reference and links to Research,
Audio leveling, Write a cover and Duplicates.

## Albums that no database knows

Bootlegs, private pressings and rare releases are often missing from MusicBrainz and the other
sources. Two Library actions tag them by hand. Both are in **More > Tags and names** and in the
track context menu, next to **Edit tags**. They use the tag editor's preview, backup and Undo,
so **Tag editor** must be on and the selection limit of **Maximum tracks per tag edit** applies
(at most 256 songs).

### Paste a track list

1. Select the songs of one album (or one disc) in Library.
2. Choose **Paste a track list…** and paste the list, one track per line.
3. Check the table. It shows which line goes with each song, how it was paired and both lengths.
4. Fill in the album details you want on every paired song. Leave a box empty to keep its value.
5. Choose **Preview changes**, then check every old and new value and choose **Write tags**.

Lines can look like `1. Title`, `01 - Artist - Title 3:45`, `Title (4:02)` or `A1 Title`.
Numbers, artists and lengths are optional. A disc and track can be written `1-03`, `d1t03` or,
when every number of the list has three digits, `103`. Headings such as `Tracklist` and
`Side A` are skipped; `Disc 2` or `CD 2` puts the lines below it on disc 2. A four-digit
number such as `1999` looks like a year, not a track number: it stays in the title. A list is
read as **Artist - Title** when every line has a spaced dash, the parts after the dashes differ
(`Opening - Live` on every line stays a title) and no part before a dash is only a number.
Tick or clear **Lines start with the artist** to change that.

Each song gets at most one line. BeatNeat pairs them in this order:

- your own choice in the **Line** column (the newest choice of a line wins);
- a title that equals the song's title or file name;
- the song's track number, when the line gives a number;
- a number in its file name, such as `03 …`, `Track 03` or `d1t03`;
- its length, within two seconds;
- path order, when as many songs as lines are left.

A pair is made only when one song and one line agree, and never across discs. A song's disc
is its disc number, else a `CD 2` or `Disc 2` folder, else a `2-03` or `d2t03` file name.

A song on disc 2 or later is paired by number only with a line that names its disc, such as
`2-03` or a line under a `Disc 2` heading. A list numbered 1 to 20 for the whole album would
otherwise give disc 2's first song disc 1's first line. Such a song is still paired by title,
file name, length or path order. If none fits, it says **no line: the list names no disc**:
choose its line, or add a `Disc 2` line above that disc's tracks.

Two songs with the same file name show their folder too. A song whose length differs from its
line by more than five seconds says **differs**: check it. Choose **No line: leave as it is**
for a song that is not on the list. Untick **Title**, **Track number**, **Number of tracks**,
**Disc** or **Track artist** to keep those fields. The number of tracks is the highest track
number on each disc. A disc typed in the album details wins over the list's.

### Why is this album split?
<!-- help:library.why-split -->

Right-click a song in **Library** or use **More → Tags and names → Why is this album split?**
You can also open **More** in the album details in **Albums**, or type the album title
without the artist. Choose **Compare songs**.

BeatNeat finds the songs by their saved album title and reads the tags again from the files.
It changes nothing and contacts no player. **Cancel** stops the reading. If a drive is off or
a file cannot be read, the page says so and uses the values of the last scan.
If a song has moved to another album or lists several titles, editions or release IDs, check
its tags. Until the comparison is complete, BeatNeat leaves out advice on joining the songs
and cannot rule out a split.

For each player that splits the album, the page shows in this order:

1. The reason, for example "because these songs are in another folder and name another album
   artist".
2. The songs and their values beside those of the others.
3. What would make one album, such as the same folder or the same album artist. Move folders
   yourself.

A player is named only for a difference that splits albums there. BeatNeat's rules come from a
test with 195 made-up albums on Plex 1.43.6, Navidrome 0.65.0, Jellyfin 12.4.0 and
Kodi 22.0 RC2, each with its usual settings. Plex was also tested with
**Prefer local metadata**. Other versions and settings can differ.

| Player | What makes one album |
|---|---|
| Plex | The songs of one folder. For matching artists and titles in different folders, BeatNeat checks whether the first song of the next folder repeats a disc and song number. |
| Plex with **Prefer local metadata** | The first album artist and exact album title matter even in one folder. A repeated number can separate groups. Two missing numbers can also count as a match. |
| Navidrome | The same MusicBrainz release ID. Without one: the same album artists, title and edition. Folders don't matter. |
| Jellyfin | The folder. Folders named "CD 1" and "CD 2" belong together. |
| Kodi | The same release ID. Without one: the same title and artists. |

If nothing explains a split, the page lists the differences that split nowhere, such as the year
or the file format. Then check the match in your player. The last saved Plex groups, when
available, describe an earlier comparison.

Different editions, discs and copies can be right, and two artists can have albums with the same
title. Keep those as they are. A title shared by more than 256 songs stops the comparison.

When most songs of a folder agree, **Review tag change…** can open **Edit tags** for just the
few that don't, with the common album artist or album title filled in. BeatNeat suggests this only
if it joins the folder's songs in at least one of these players. Conflicting dates, disc numbers,
editions, release IDs or repeated song numbers stop a suggestion. BeatNeat keeps the words and
numbers in a title. It leaves several album artists alone and checks the song's own artist before
suggesting a different name for an existing credit. Check the preview before confirming once.
BeatNeat verifies the backup. Use **Activity → Undo** to put the songs back.

### Copy album details

1. Select the song whose album details are right and the songs that need them.
2. Choose **Copy album details…** and pick that song under **Copy from**.
3. Tick the fields to copy: album, album artist, year or date, genre, label, disc, number of
   discs, number of tracks and the cover. Each box shows the song's current value.
4. Choose **Preview changes**, check every old and new value, then choose **Copy details**.

A field that is empty on the song you copy from is skipped. It never clears a value on the
other songs. **Disc** starts unticked, because the discs of one album differ.

The cover is the front picture of the song you copy from. The preview shows each song's current
picture size and the size written, after the reduction to the largest cover size. A song that
already has that picture is left as it is. A cover needs **Embed approved edition-correct
artwork** in **Settings > Covers and art > Writing covers** and follows the cover field
policy. The preview refuses a song the write would refuse: a format without covers (WebM), a
picture that cannot be decoded, or a song whose last frame needs a repair first.

The tags are written first, with one Undo in Activity. Each cover write has its own Undo there.
To undo the whole copy, undo the cover writes first and then the tags: the tag Undo refuses
files whose cover changed after it. If a cover is not written, the window says how many tags
and covers were written and why; each write keeps its Undo.

AI apps and scripts use `library.tags.track_list.preview` and
`library.tags.album_details.preview` (see
[tag and name operations](../automation/tags-names-and-identifiers.md#albums-that-no-database-knows)).

## Export a report or playlist

Open **Saved views…** from the Tracks or Albums header to name the current filters. Add, remove
or move columns to choose the order of the preview and CSV. The preview pages through the rows
matching the saved filters today. Select **Use filters** to reopen them in Library, or
**Export CSV…** to save the ordered report to a new file. Saving a view keeps a preference in
this Library database. Temporary file scopes and Analytics drill-downs must be cleared before
saving a Tracks view. Plex ratings, plays and playlists will appear in a later version.
When the app is in read-only mode, the local automation server can save and remove preferences.

The app or server saving changes also tracks progress for the CSV export. The export shows the
percentage and estimated time left. **Pause** holds it at the end of a page, and **Continue**
starts at the next page. **Cancel…** ends it there and discards its progress. You can close the
dialog and follow the export in the activity strip. The CSV appears at its destination when the job
finishes. If a library or custom text index change affects the selected rows, their order or their
values, the export stops and shows where it kept the finished portion.

In a Tracks view, type a stored field name and choose **Add custom** to add a read-only custom
text column. Preview and CSV use the current indexed values, including names outside the
writable list. Choose **Index custom tags** from the Tracks column menu to read existing
files. A scan that reads changed files or a verified tag edit refreshes those files' values.
Track details shows the indexed custom text for the selected track.

Scripts can manage the same preferences and exports through the
[saved view operations](../automation/library.md#saved-views-and-ordered-reports).

**Export** writes the complete, currently filtered inventory as a CSV report, a JSON report or an
M3U8 playlist. It streams the inventory in bounded database pages and never modifies a media file.

| Path option | What the export contains |
|---|---|
| **Filenames only** (default) | File names only: the privacy-preserving choice. |
| **Relative paths** | Paths relative to an explicit library root; records outside it fall back to the file name. |
| **Absolute paths** | Full local or UNC paths. Use it only for a trusted destination. |

The output is promoted only after it is fully written and flushed. An existing file is replaced
only after the save dialog's overwrite confirmation.

## Import tags from CSV

1. Open **Import tags from CSV** from **Library > More** or the track context menu. Choose a
   comma-separated CSV with a header.
   To start with a BeatNeat report, choose **Absolute paths** when you export. Keep the
   report's `path` column while editing the tag columns you want to update.
2. Choose the file's text encoding and select **Read columns**. UTF-8 works with or without the
   Excel byte-order mark. The other choices are Windows-1252 and UTF-16 with a byte-order mark.
3. Match a column by **Exact absolute path** or **Track ID**. A track ID is the numeric inventory
   ID from this Library. Choose each source column and the tag you want it to change, then select
   **Add mapping**. In **Settings**, **Blank cells** defaults to keeping the
   current tag. Choose **Clear mapped tags** when a blank means you want to remove that value.
4. Select **Preview changes**. It shows each affected track and field with the current and
   proposed values, plus reasons for refused rows. Invalid, unavailable and duplicate matches
   are refused. Field write policies can also refuse a change. Confirm only when the remaining
   changes are the ones you want.
5. Every import ends with a **summary**: how many rows were imported, unchanged, skipped and
   refused. Each problem row is listed with its spreadsheet row number, the column and the
   reason, so you can find it in the spreadsheet. Choose **Save summary** to keep it as a CSV
   report or a text log. Activity records the import with the same summary.

| Count | What it means |
|---|---|
| Imported | The row's changes were written. |
| Unchanged | The row matched a track, but had nothing to change. |
| Skipped | The row is not a usable track row: a malformed row, a value that is not an absolute path or track ID, no matching track, an unavailable track, or a second row naming the same track. |
| Refused | The row matched a track, but its change was refused: a value too long for its tag, a field policy, a tag the file format cannot hold, a file that changed, or a write that did not finish. |

If Navidrome hasn't read a move, the [tag editor's choices](#edit-tags) apply here too,
except that the importer keeps every row in the CSV you supplied. To leave waiting songs
out, cancel, save a smaller CSV and preview that file.

Each CSV can contain up to 256 data rows and 4 MiB. The mapping list includes custom
fields that Settings allows. An unlisted custom mapping in an automation request is shown
on its problem row in the import summary.
Apply keeps a verified backup of every changed track and records one Undo in Activity. The
operation changes the mapped tags in place. See
[the automation contract](../automation/tags-names-and-identifiers.md#import-tags-from-csv).

<a id="supported-formats"></a>

## Supported formats

BeatNeat scans, audits and fingerprints its native formats with `fpcalc`. Each is
researched, reviewed, written (tags and cover), renamed with its own extension, checked for
duplicates, processed by Full Auto, synchronized to Plex and undone by the same verified
transaction: a backup first, then a staged copy whose managed tags are read back and whose audio
is compared with the source's (a digest of the audio bytes or packets with every tag excluded),
then promotion.

> [!IMPORTANT]
> A write never changes an audio byte. A file whose container cannot be verified is refused before
> anything changes.

| Format | Extensions | Tags written | Cover | Integrity structure check |
|---|---|---|---|---|
| MP3 | `.mp3` | ID3v2.3 (v2.4 kept when needed) | APIC front cover (JPEG, PNG, WebP) | ID3 bounds, MPEG Layer III frame runs, truncated final frame (repairable), first-frame bit rate |
| M4A / audio MP4 | `.m4a`, `.mp4` | MP4 atoms | `covr` (JPEG, PNG) | Box structure, truncated box, video tracks |
| FLAC | `.flac` | Vorbis comments | PICTURE block, front cover (JPEG, PNG) | Metadata chain and STREAMINFO, first-frame CRC-8, a final frame whose CRC-16 ends the file at the declared sample count |
| Ogg Vorbis | `.ogg` | Vorbis comments | METADATA_BLOCK_PICTURE (JPEG, PNG) | Page CRCs, Vorbis header packets, a complete last page marked end-of-stream |
| Ogg Opus | `.opus` | OpusTags | METADATA_BLOCK_PICTURE (JPEG, PNG) | Page CRCs, Opus headers and complete final page |
| Monkey's Audio | `.ape` | APEv2 | `Cover Art (Front)` item (JPEG, PNG) | Descriptor, header and seek table; declared frame data fits before the tag |
| MP2 | `.mp2` | ID3v2 | APIC front cover (JPEG, PNG) | ID3 bounds, MPEG Layer II or III frame runs |
| WMA | `.wma` | ASF attributes | WM/Picture, front cover (JPEG, PNG) | Header objects, an audio stream, the Data Object's size and packet count; video and DRM noted |
| AIFF | `.aif`, `.aiff`, `.aifc` | Embedded ID3v2 | APIC front cover (JPEG, PNG) | Chunk bounds and declared sample count. AIFF-C requires linear PCM. |
| WavPack | `.wv` | APEv2 | Front cover (JPEG, PNG) | Block bounds and sample counts. Hybrid tags and covers can be written at the current path. Moves and removal are held to keep any `.wvc` correction beside the audio. |
| Musepack | `.mpc`, `.mp+` | APEv2 | Front cover (JPEG, PNG) | SV8 packet bounds and end marker. SV7 tag and cover writes require a verified end of the audio. |
| DSF (DSD) | `.dsf` | Trailing ID3v2 | APIC front cover (JPEG, PNG) | Channel blocks, sample count and ID3 tag location. |
| WAV | `.wav`, `.wave` | ID3v2 chunk, and the RIFF INFO list | APIC front cover (JPEG, PNG) | Chunk bounds and complete linear PCM frames. |
| DSDIFF (DSD) | `.dff` | ID3v2 chunk | APIC front cover (JPEG, PNG) | Chunk bounds, format version, sound properties and complete DSD channel bytes. DST-compressed files are read only. |
| Matroska audio | `.mka`, audio-only `.mkv` | Matroska tags: an album tag (level 50) and a track tag (level 30) | A `cover.jpg` or `cover.png` attachment (JPEG, PNG) | EBML header, every top-level element's bounds, the metadata elements' CRC-32, an audio track (a video track is noted), the SeekHead and Cues positions. A file with a video track is read only. |
| WebM audio | `.webm` | Matroska tags, as above | None: WebM has no attachments | As Matroska. |

- An `.mp2` may hold MPEG Layer II or Layer III audio; an `.mp3` must hold Layer III.
- SHN is not inventoried; convert it to FLAC first (see
  [Convert WAV and SHN files to FLAC](review-and-apply.md#convert-wav-and-shn-files-to-flac)).
  For WAV files (`.wav` and `.wave`), **WAV files in Full Auto and processing**
  (`wav_processing`) decides: *Convert to FLAC first* (default) converts them while
  `lossless_conversion_enabled` is on, *Tag in place* researches them and writes the WAV itself. The tag editor, the spreadsheet import and
  Write a cover write a WAV in place either way.
- Matroska and WebM audio (`.mka`, `.mkv`, `.webm`) are written by BeatNeat's own Matroska
  writer; see [what Matroska and WebM can hold](#matroska-and-webm). An `.mkv` or `.webm` file
  with a video track is listed and read, and never written.
- A cover other than JPEG or PNG is converted before it is embedded into a format other than MP3.
- Writing the tags and the cover in one rewrite is MP3-only; the other formats get the cover in a
  transaction of its own first.
- `system.media_formats` lists the same table for automation clients.

<details>
<summary>The tag names each format's managed fields map to</summary>

| Format | Managed fields |
|---|---|
| Vorbis comments (FLAC, Ogg) | TITLE, ARTIST, ALBUMARTIST, ALBUM, TRACKNUMBER/TRACKTOTAL, DISCNUMBER/DISCTOTAL, DATE, GENRE, COMPOSER, PRODUCER, LABEL |
| APEv2 | Title, Artist, Album Artist, Album, Track and Disc ("n/N"), Year, Genre, Composer, Producer, Label |
| WMA | Title, Author, WM/AlbumArtist, WM/AlbumTitle, WM/TrackNumber (with TotalTracks), WM/PartOfSet ("n/N"), WM/Year, WM/Genre, WM/Composer, WM/Producer, WM/Publisher |
| MP2, AIFF, DSF, DSDIFF | The MP3 ID3 frames |
| WAV | The MP3 ID3 frames in the ID3 chunk. The RIFF INFO list gets the same title (INAM), artist (IART), album (IPRD), date (ICRD), genre (IGNR) and track (ITRK, or IPRT when the file uses it) |
| Matroska, WebM | Track tag (level 30): TITLE, ARTIST, PART_NUMBER, GENRE, COMPOSER, PRODUCER, PUBLISHER. Album tag (level 50): TITLE (the album), ARTIST (the album artist), TOTAL_PARTS (the track total), DATE_RELEASED, and PART_NUMBER (the disc) while FFmpeg names are off. Edition tag (level 60): TOTAL_PARTS (the disc total). With FFmpeg names on, the album tag also holds ALBUM, ALBUM_ARTIST, DATE and DISC ("1/2"). A file in FFmpeg's layout keeps FFmpeg's names (see below). The segment title (Info Title) follows the title when the file has one |

Aliases a file already carries for the same field (Picard's TOTALTRACKS and TOTALDISCS, "ALBUM
ARTIST", YEAR, ORGANIZATION, AlbumArtist, Publisher, WMA's zero-based WM/Track, ffmpeg's lower-case
"title") are kept in step with the new value. Every other tag (MusicBrainz identifiers, ReplayGain,
comments, lyrics, ratings) is left as it is.

</details>

<a id="what-each-format-can-hold"></a>

### What each format can hold

- **WAV.** A WAV has two places for tags, and BeatNeat writes both so that every player reads
  the same tags:
  - The ID3 chunk holds every field, the cover and the identifiers.
  - The RIFF INFO list holds plain texts only: a title, an artist, an album, a date, a genre and
    a track. It has no album artist, disc, composer, cover or identifiers. Windows and many
    players read only the INFO list.
  - Reading takes the ID3 chunk's value, and the INFO list's when the ID3 chunk lacks that
    field. A write gives the INFO list the new value of each field it changes (the changes its
    preview lists) and removes an INFO value it clears. An INFO text whose field the write
    leaves as it is stays as it is, and every other INFO entry (software, comment, copyright,
    engineer) and every other chunk is kept byte for byte.
  - **WAV: also write RIFF INFO** (`wav_riff_info_tags`, default on) decides whether a write
    touches the INFO list at all. Off writes the ID3 chunk only and keeps the INFO list byte
    for byte; a write that would clear a field the INFO list still holds is then refused at
    its preview.
  - **RIFF INFO text** (`wav_riff_info_text`) decides how the texts are stored.
    *Windows-compatible* (default) stores Windows-1252, which File Explorer reads, and UTF-8
    only for a text with characters Windows-1252 cannot hold. *UTF-8* stores every text in
    UTF-8, which older Windows tools show wrongly (Café as CafÃ©).
  - A WAV whose INFO list is damaged or repeated is read, and its writes are refused. An INFO
    list over 256 KB is not read at all, and writes are refused too. Only linear integer PCM
    is written. Both `.wav` and `.wave` names are WAV files.
- **DSDIFF.** DSDIFF has no tag chunk of its own beyond an edited-master artist and title. BeatNeat reads and writes an ID3 chunk, as other taggers do, and keeps the edited-master chunk
  and comments byte for byte. DST-compressed files are read; their tags and covers stay as they
  are, as do those of a file that keeps a tag in a chunk named `id3 ` (lower case), which BeatNeat does not read. Chromaprint's own decoder does not open DSDIFF, so its fingerprint
  comes from the ffmpeg decode (`fingerprint_decode_fallback`).
- **Other writes.** Lyrics, ReplayGain, classical work and movement, and BPM or key writes stay
  refused for WAV and DSDIFF; their tag and cover writes are the ones above.

<a id="matroska-and-webm"></a>

#### Matroska and WebM

BeatNeat reads and writes `.mka`, audio-only `.mkv` and `.webm` files with its own Matroska
writer. Each write has the same preview, verified backup, read-back and Undo as every other
format.

**Where the tags go.** Matroska names tags by the level they describe:

- The album tag (level 50) holds the album as TITLE, the album artist as ARTIST, the track total
  as TOTAL_PARTS and the date as DATE_RELEASED.
- The track tag (level 30) holds the title, artist and track number (TITLE, ARTIST, PART_NUMBER),
  the genre, composer, producer and publisher.
- The disc total is TOTAL_PARTS at level 60.
- BeatNeat writes the level as a number (TargetTypeValue) and never a TargetType label such as
  "ALBUM": FFmpeg reads the names of a labelled tag as "ALBUM/TITLE". While FFmpeg names are on,
  a tag BeatNeat writes into loses such a label; its level stays.

**What FFmpeg-based players read.** FFmpeg (and so Jellyfin, Emby, mpv and ffprobe) reads every
name without its level, and the last one wins. BeatNeat stores the album tag first, so they
read the track's title and artist. They find no album, album artist, date or disc in the
Matroska names, and they read every PART_NUMBER as the track number.

- **Matroska: also write FFmpeg names** (`matroska_ffmpeg_names`, default on) adds ALBUM,
  ALBUM_ARTIST, DATE and DISC ("1/2") to the album tag and writes the disc number as DISC only.
  A file that already has a level-50 PART_NUMBER keeps it in step.
- Off writes the Matroska names only: the disc number as level-50 PART_NUMBER. A write then
  removes the FFmpeg names of the fields it writes.
- Players built on TagLib (Kid3, Kodi) read the disc number from level-50 PART_NUMBER and the
  date from DATE_RECORDED. BeatNeat reads DATE_RECORDED and keeps it in step when a file has
  it, and reads a track total stored at level 30 as TagLib writes it.

**Plex.** Plex Media Server 1.43.5 (checked with its Plex Music scanner, both its default agent
and its local-only one) reads the FFmpeg names:

- With FFmpeg names on, Plex shows every field as written: the title, the track artist, the album
  artist (Various Artists included), the album, the track and disc numbers, the year and the genre.
  A year-only date shows as 1 January of that year, as Plex stores a year.
- With them off, Plex shows no album and no year, takes the track artist as the album artist, and
  misnumbers the tracks and discs. Keep the setting on for Plex.
- Plex doesn't add `.webm` files to a music library at all; it skips the extension. The same file
  renamed to `.mka` (WebM is a kind of Matroska) is added with every tag. **Matroska: rename
  audio-only WebM and MKV to .mka** proposes that rename ([below](#webm-and-mkv-names-media-servers-skip)).
- Plex's older Plex Music Scanner (the legacy scanner) reads no Matroska tags.

<a id="webm-and-mkv-names-media-servers-skip"></a>
**`.webm` and `.mkv` names media servers skip.** Plex, Jellyfin, Emby and Navidrome were checked
with test files: none of them adds a `.webm` file or an audio-only `.mkv` file to a music
library, and each adds the same file named `.mka` with every tag. Lidarr takes no Matroska file
at all, under any name.

- **Settings > Audio and formats > Formats and conversion > Matroska: rename audio-only WebM and
  MKV to .mka** (`matroska_rename_to_mka`, off by default) proposes the `.mka` name for each
  `.webm` and `.mkv` file whose every track is audio, in the same folder with the same name
  (`01 Low Tide.webm` becomes `01 Low Tide.mka`).
- The setting covers only `.webm` and `.mkv` names. A Matroska file named `.mp3` (or another
  format's name) is a misnamed container: it is renamed to `.mka` by **Files named as another
  format**, whatever the `.mka` setting says, and only when every track is audio. A Matroska
  video under any name keeps its name.
- The proposals are listed by **Tools > Files and sound > Files named as another format** (and
  `library.content_mismatch.audit`, where their `kind` is `mka_name`), with the reason. The check
  shows "X of Y files done" with the time left; **Pause** holds it and **Continue** reads on from
  the next file, and **Cancel** starts it over next time. Tick the
  files and choose **Rename…**: it shows every old and new name and asks once. The rename keeps a
  verified backup, and **Undo** puts the old names back. No byte of the file changes; a renamed WebM file is still WebM
  inside, so it still takes no cover.
- Local M3U and M3U8 playlists follow the new names while **Update matching M3U and M3U8
  entries** is on (Settings > Library and scanning, the default): the preview shows each playlist
  line that changes, each playlist is backed up first, and **Undo** puts it back. A playlist that
  may name the file but cannot be read safely (an M3U8 file that is not UTF-8, for example) holds
  the rename until it is fixed or moved, or the setting is off. The same holds for every rename
  of this tool, such as an `.mp3` file that holds AAC renamed to `.m4a`.
- Never proposed: a file with a video track or a subtitle track (any track that is not audio), a
  file whose tracks cannot be read, and a file whose `.mka` name is taken by a file in the folder
  (in any letter case on Windows), by another Library track, or by another proposed rename
  (`Song.webm` and `Song.mkv` in one folder both want `Song.mka`, so neither is proposed).
- A media server may treat the renamed file as a new item. In Plex its playlist entries follow
  it, and its stars, plays, collections and labels are given to the new item once Plex indexes
  it ([Ratings and plays when files move](plex.md#ratings-and-plays-when-files-move)); Jellyfin,
  Emby and Navidrome are told the old and new paths.
- Keep the setting off when a web browser or a web player plays your files directly from the
  folder: browsers play `.webm` files, not `.mka` files.
- While Plex, Jellyfin, Emby or Navidrome is enabled, its connection in Settings says that it
  skips these names, and the Library shows how many `.webm` and `.mkv` files it skips while the
  setting is off.

**A file tagged by FFmpeg keeps its layout.** FFmpeg writes one tag without a level holding
ARTIST, ALBUM, ALBUM_ARTIST, PART_NUMBER ("3/10"), DISC and DATE, and puts the title in the
segment title. BeatNeat recognizes such a file and writes it the same way, so a write never
changes what another field means.

**Covers.** A cover is an attachment named `cover.jpg` or `cover.png`, with its MIME type,
stored first among the attachments.

- A cover write replaces the attachments named cover.jpg, cover.jpeg or cover.png (any letter
  case) and keeps their FileUID.
- Every other attachment is kept: `small_cover.jpg`, `cover_land.jpg`, fonts and other files.
  A small or landscape cover is not updated to the new picture.
- WebM has no attachments, so a WebM file never gets a cover; a cover write is refused at once.

**Free space and the file's layout.** A write that fits the file's free space (Void padding) is
written there, and no other byte moves. A write that does not fit rebuilds the file's layout:
the elements after it move, and the SeekHead and Cues positions are recalculated. The re-layout
leaves 4 KB of padding after the tags for the next write. The audio clusters are copied
unchanged either way. A Cluster that also stores its own position (older mkvmerge files do, for
error recovery) gets the new position, or, when it no longer fits the space it has, a Void of
the same size; its CRC-32 is recalculated.

**Never written.**

- A file with a video track, an encrypted track, several Tags or Attachments elements, or data
  after its Segment.
- A file whose index (SeekHead or Cues) points at the wrong place, or whose metadata fails its
  CRC-32 check.
- A managed tag that holds binary data or text that is not valid UTF-8.
- A file with an element longer than its EBML header allows.
- Lyrics, ReplayGain, classical work and movement, BPM or key, ratings and custom text fields.

**Music videos.** An `.mkv` or `.webm` file with a video track is listed in the Library and read,
and never written. It takes no part in Duplicates: it is never grouped with an audio copy of
the same song, so it is never offered for removal. That holds even when **Files with a video track
in Duplicates** is Include, which brings back only MP4 and WMA music videos.

**Kept as they are.** Tags aimed at one track, edition, chapter or attachment; tags in another
language (TagDefault off); chapters; the other tracks; and every tag name BeatNeat does not
manage.

**Several values.** A write from Review or Full Auto stores several genres joined with ";"
under the Plex form of **Several genres in a file**, because FFmpeg reads only the last of
several GENRE tags; the Separate form stores one GENRE tag per genre. The tag editor stores each
value it is given (artists, genres) as a tag of its own, and FFmpeg-based players show the last.

## The integrity check

**Check audio integrity** in Library reads parts of each selected file and combines MPEG
frame continuity, ID3 boundary, parser, duration, bit rate, sample rate, channel and
fingerprint-duration checks. It never writes or uploads audio.

**Pause, Continue and Cancel.** Pause ends the audit after the current file. The files it left
are kept on disk, so a Pause, or closing BeatNeat while the audit runs, survives a restart:

- the audit shows paused, for example "3 of 5 files done";
- **Continue** audits exactly the files left (a file no longer in the Library is skipped);
- **Check audio integrity** asks first: **Continue from 3 of 5 files** or **Start over**;
- **Cancel…** forgets the files left. The results already recorded stay.

| Result | Meaning |
|---|---|
| **Not checked** | Scan has inventoried the file, but no integrity check has run. |
| **Pass** | No finding. |
| **Attention** | Advisory: a finding that should be reviewed. It is not a repair or deletion instruction. |
| **Fail** | A structural failure. The Integrity column reads **Damaged (manual review)** or **Repairable (lossless repair)** (a cut-short last frame or a wrong duration header). |
| **Checked by an older version: check again** | An older version of the integrity check read the file, and today's check judges some files differently, so the saved result is not trusted. It is never counted as damage. [Integrity check](tools.md#integrity-check) in Tools makes it current. |

- A result persists only while the file's exact size and modification time stay current; a changed
  file resets it.
- Hover the Integrity cell for the timestamp and a colour-independent explanation, or select one row
  to see its stored summary beside **Check audio integrity**.
- The **Integrity attention** and **Integrity failed** pipeline filters list the findings.
  **Damaged sources (manual review)** shows only the genuinely damaged files, and **Repairable
  (final frame or header)** only those whose failures are a truncated final frame or a wrong
  duration header (see [Review and apply](review-and-apply.md) for damaged sources).
- **Checked by an older version** lists the files whose saved result came from an older audit.
  These filters and the **Damaged** need count them apart from today's damage.
- An MP4/M4A audit names a truncated container ("its media-data box declares 9,692,164 bytes but
  only 3,521,104 are present (36%)") and a video track ("Not an audio-only file: an MP4 video track
  (H.264) was found", Attention).
- **A first frame with another bit rate.** Attention also names a first MPEG frame whose bit rate
  differs from the average of the frames after it. The audio plays normally, but the duration read from the file header is wrong, so research compares the
  decoded length.
  - When that explains a difference between the header and fingerprint durations, the difference is
    Attention rather than Fail, and Full Auto does not ask for a known-good source. A difference it
    does not explain still fails the audit.
  - Such a file is not also reported as a low bit rate because of its first frame: the low-bit-rate
    note uses the average of the frames after it.
- **A file much longer than its header says.** A file whose decoded audio runs much longer than its
  header's length (4:19 against 17:15) is damaged or several recordings joined. With **Settings > Identification and research > Recording identity > Damaged or joined file (length mismatch)** (`duration_mismatch_hold`, default *Hold it
  for a listen*), research marks it, Full Auto holds the whole track for a listen, Review's reason
  says "Duration mismatch (damaged or concatenated)" and the integrity check reports
  a length mismatch. *Compare the decoded length* only compares the decoded length instead.
- **Damaged (manual review).** A file whose audit found damage a tag write cannot fix (a truncated
  MP4 download, no MPEG audio header, an unreadable bit rate or length) is a *damaged source*.
  **Review > Damaged sources** lists it, with or without a research proposal, and says in plain
  language what is wrong (see [Damaged sources (manual review)](review-and-apply.md#damaged-sources-manual-review)).
- **Checked by an older version: check again.** Older audits called some intact files damaged:
  MPEG Layer II audio under an .mp3 name had "no MPEG audio header", and an M4A whose container
  still counted a removed video track was "truncated". Today's audit reads both correctly.
  - A result from an older audit is shown with these words instead of Damaged or Pass. Hover the
    cell for what the older audit said.
  - Tools that write treat such a file as not checked. Before they decide, they check up to 64
    of the files the older audit called damaged again, read-only and without saving. A file they
    could not check is left out with a request to check it again.
  - **Check again** on Home, or [Integrity check](tools.md#integrity-check) in Tools, audits
    them again and saves today's result. Nothing in the files changes.

- **Audio BeatNeat can't read.** A file whose audio cannot be read is
  never rated Pass. The audit reports, as damage, a copy-protected file ("Copy-protected (DRM) —
  BeatNeat cannot read it. Use another copy or rip the disc again.": a WMA with Windows Media
  DRM, a protected MP4 or `.m4p`), a file with no audio behind its tags (text, a program, a
  database or unknown data), and, once a fingerprint attempt found it, audio that is all zeros
  ("The audio is all zeros: nothing to play.") or mostly undecodable (under half of its length
  decodes). Library's track details show the same words in an **Unreadable audio** row; see
  [Unreadable files](#unreadable-files).

> [!IMPORTANT]
> BeatNeat never writes a damaged source automatically, and it never writes a file whose
> content does not match its extension until you rename it and scan it again.

## Unreadable files

The removal confirmation lists lyrics and images that will enter recovery with the audio.
Use the removal run in Activity to restore verified companion backups.

Home's Library quality says how many files BeatNeat can't read; **Show files** opens the
**Unreadable files** list. If a file's current fingerprint succeeded, Home and this list leave it
out. While some files were never fingerprinted, or could not be read at the last scan or by the
fingerprint, **Readable files** says how many (**2 not checked**) in place of "No unreadable files
found". Home and the list also count current decoder failures when the scan could not inspect the
file, the file is empty, or the decoder found no audio stream. A short decode can fail on a
file that still plays. Other decoder, read and tag errors stay in the measurement results.
Repair or replace a file and scan it again to clear findings tied to its former size or
modification time. Removal requires separate fingerprint evidence.
Select damaged files and choose **Repair files** to check the selected files that have a
supported repair. You see what can be fixed before you confirm anything. An empty file
has no audio to repair. Restore a backup or get the song again.
Fingerprinting and Full decode check report how many files they skipped because the scan
could not inspect them. Full decode check, Read cover facts and the tag read of Plex playlists also
count the files the last scan could not reach, because their drive or folder did not answer.

Each fingerprint finding says:

| Column | What it says |
|---|---|
| **File** | The file's name (its path and the whole account in the tooltip). |
| **Why it can't be read** | Copy-protected (DRM), All zeros, Not audio, Mostly unreadable or Damaged audio frames. |
| **Readable copy** | Another file of the same song (the same artist and title) with a fingerprint, the closest length first; "(not confirmed)" when the file's name names another song than its tags (a file named "Your Artist - Song A" but tagged "Song B" never counts the Song B copy as its copy). |
| **Backup** | After **Check backups**: whether a copy in your mirror folders (**Genre repair: mirror folders**) decodes better. |
| **State** | Has a readable copy, No readable copy, Name and tags disagree, or A backup decodes better. |

- **Check backups** compares each file with its copies in the mirror folders, as **Take audio from
  a backup copy** does (it decodes them, so it is slower).
- **Remove…** (the red-outline remove button) removes the selected files that have a readable copy
  (all of them when none is selected), after a preview and confirmation. Each file uses its previewed
  destination, normally the recovery folder. Its Plex rating, plays,
  collections and labels go to its readable copy (the duplicate removal's
  [user-data carry](duplicates.md#a-removed-duplicates-user-data) settings), and its Plex playlist entries point at the copy. A file
  whose backup decodes better, whose name and tags disagree, or that changed since the check is
  left out and the confirmation says why. **Restore** in Activity (or
  `library.recovery.restore`) brings the files back and undoes the carries.
  When a local M3U or M3U8 playlist lists a removed file, the preview shows the entry. When
  the file goes to the recovery folder, its entry leaves the playlist. A restore brings both back. If a file would use the Windows
  Recycle Bin, the same choices as [Remove files](#delete-files) apply.
- **Replace from backup…** takes the selected files' audio from the backup copy that decodes
  better, under their own tags ([Repairing damaged audio losslessly](#repairing-damaged-audio-losslessly)).
  It compares the copies first, and **Cancel** ends that after the current file. During the
  replacement **Cancel…** asks first, and ends after the current file too.

The removal shows "X of Y files done · N %" with **Pause**, **Continue** and **Cancel…**:

- **Pause** stops after the current file. The files left are kept on disk, so the removal
  stays paused when you close the list or BeatNeat. Home and the activity strip show it.
- **Continue** opens the list, checks the files left again and asks you to confirm them.
  Declining keeps the removal paused.
- **Cancel…** asks first, stops after the current file and forgets the files left. The files
  removed stay in recovery, with **Restore**.

The same list is `library.unreadable.list`, and the removal
`library.unreadable.recycle.preview` / `.execute`, in the [automation guide](../automation.md).

## Repairing a truncated final frame

A **Fail** with the finding *truncated final frame* means the last MPEG frame of the file was cut
short, usually by an interrupted copy or download or an old rip. That partial frame is at most about
26 ms that no decoder can play.

1. Select the rows in Library and choose **Repair truncated frames…**.
2. The preview and confirmation state the number of repairable files and whether each repair can be
   undone.
3. BeatNeat writes a verified backup, trims only that partial frame (never more than 8,192
   bytes), keeps every complete frame, the tags and any APEv2 or ID3v1 trailer byte for byte,
   verifies the result and re-audits the file. Each repair keeps a receipt.
4. **Pause** and **Cancel** work during the check and the repair, including when the
   server does the work. Let the current check or file finish. Cancelling keeps any repairs
   already made.

> [!IMPORTANT]
> A repair that trims a frame keeps the whole original for Undo with either backup setting.

**Full Auto and truncated frames.** **Settings > Backups and recovery > Writes > Truncated final MP3 frame**
(`truncated_frame_handling`) decides what Full Auto does with such a file:

| Choice | Effect |
|---|---|
| **Repair, then write** (default, recommended) | Before Full Auto writes the file, it trims only the partial frame in its own verified transaction, then re-audits the file. Only a file Full Auto actually writes is repaired, immediately before its write; a track Full Auto sends to Review, settles as verified or kept as is, leaves unresolved or finds unchanged keeps its exact bytes. |
| **Write tags without repairing** | Leaves the audio untouched when the truncated frame is the file's only failure. |
| **Skip the file** | Refuses the source; the track is reported as **Source Recovery Required**. |

**Review's Apply and truncated frames.** When you apply an approved change to such a file,
**Settings > Backups and recovery > Writes > When an approved file is damaged** decides: by
default the confirmation lists the trim as its own step, the trim runs first with its own Undo, and
the tags follow once the file passes its audit again. See
[Damaged files at Apply](review-and-apply.md#damaged-files-at-apply).

## Repairing damaged audio losslessly

Three repairs in **Library > Check and repair files** (also in the More menu and the right-click
menu) fix files without losing a sample. Each starts with a preview that reads or decodes the
selected files (1-256), shows one confirmation listing what it will change and what it leaves out,
and then repairs file by file. The original of every repaired file moves to the recovery folder
(`<recovery folder>\audio-repair-recovery\`), and **Activity** lists each repair with **Undo**,
which puts the original back.

A read-only desktop can preview and run these repairs through the verified local automation
writer. The preview lists the selected files and the desktop follows the confirmed run's
progress. Activity sends the selected repair's Undo receipt through the verified writer.
If the writer changes during confirmation, open the preview or Undo again.

**Repair duration header…** is for an MP3 that plays its whole song but shows players, Plex and
BeatNeat a wrong playing time (or none). It also detects stray bytes after the ID3 tag and
incorrect Xing/Info or VBRI counts, VBRI seek entries, and MPEG frame checksums in complete streams.

| What was wrong | Example |
|---|---|
| A file whose bit rate changes but that has no header saying how many frames it holds, so players guess its length | "Bus Rider" showed 2:07 or 2:37 and plays 2:57 |
| A first frame the encoder reserved for that header and never filled, read as a 32 kb/s file | "Lola (live)" showed 22:36 and plays 5:39 |
| A header with no frame count | "Satellite" showed no playing time |
| A header with no byte count | "Never Met A Dog" showed no bit rate |
| Bytes that are not audio between the tags and the audio | "Hard to Say" showed 11 kHz and 15:59 for 3:58 |

The repair writes the counted frame and byte totals. If the length tag (TLEN) will change,
the confirmation shows its old and new values in milliseconds.
For VBRI it normally updates the counts and seek table in the original header frame and keeps
the encoder's delay and quality values.

The manual preview can offer three more repairs. Each needs your confirmation.

| What the preview shows | What the repair does |
|---|---|
| A VBRI seek table that cannot be rebuilt in place | Replace the header with Xing for a variable bit rate or Info for a constant bit rate. The old VBRI delay and quality fields go with it. |
| A cut-short or invalid first frame, or one with another sample rate or MPEG layer | Show its size and duration. Remove it only if the decoder skips it and all the remaining frames are intact. |
| Zero bytes between frames | Show each gap's position, byte count and estimated time at the nearby bit rates. Remove the zero bytes and, if needed, correct the header in the same repair. |
| More than 4,096 zero bytes before the first frame | Show how many bytes would go. Choose the file yourself after listening. Shorter runs of up to 4,096 bytes count as padding. |

Zeros can mean part of a song was lost. A header added after a gap can count those zeros
as part of the file. That count cannot tell you what was there before. A length tag alone
cannot prove the zeros are padding either. In either case the file starts unchecked.

If the length tag says the song was longer by more than two frames, BeatNeat refuses to
remove a first frame or a gap. The preview estimates how much may be missing and says where
when it can. Replace that file with a complete copy. A header repair that keeps all the
music can go ahead. It keeps the longer tag and shows both the tag's length and what plays.
If replacing VBRI would leave that tag as the only clue to the loss, the file starts unchecked.

When you see **May be missing audio**, listen first. To include an unchecked file, select
it in **Tools > Files and sound > [Repair files](tools.md#repair-files)** and tick it there. Removing
zero bytes cannot restore a missing part of a song. On Windows, removing a gap lets
Media Foundation play the next frame that it would otherwise skip.

An ordinary header repair keeps padding and tags after the last frame. It can also keep
stray bytes between frames or a live recording's first frames that depend on earlier audio.
Gap removal needs stricter checks. Extra data after the last frame or a recording that
needs sound from before its start can prevent it.
**Activity** keeps the repair locations and offers Undo. No repair here re-encodes the music.

A frame checksum checks the header and decoding information for that MPEG frame. The manual
preview lists how many checksums it can correct. The repair requires a clean source decode,
changes just the two checksum bytes of each affected audio frame, and enables checksum
verification for the staged decode. Every repair must produce identical decoded audio.
The file stays in place if proof fails, frame boundaries are incomplete for the chosen repair, or
the header claims enough extra or missing audio to suggest a cut or joined recording.

The integrity check can call an ordinary playing-time error **Repairable**. Review's Apply
repairs that header first, as its own confirmed step, under **When an approved file
is damaged** (see [Damaged files at Apply](review-and-apply.md#damaged-files-at-apply)).
**Settings > Backups and recovery > Writes > Wrong duration header** decides what Full Auto does with it:

| Choice | Effect |
|---|---|
| **Repair, then write** (default, recommended) | Just before Full Auto writes the file, it repairs the header (after trimming a cut-short last frame, if there is one), then writes. A track Full Auto does not write keeps its exact bytes. |
| **Write tags without repairing** | Writes the tags around the untouched audio; players keep showing the wrong length. |
| **Skip the file** | Leaves the file for you; it is reported as **Source Recovery Required**. |

Frame checksum corrections, VBRI replacement, first-frame removal and gap removal require
manual confirmation in **Repair duration header…**. Full Auto, Apply and duplicate cleanup
leave those repairs for you. They can still add a missing header while keeping a gap in place.
The desktop allows up to 15 minutes for the server to preview a batch. You cannot cancel
this preview once it starts. Choose a smaller batch if other work needs to run soon.
If you close the window while Library is checking a duration header, a FLAC repair or a
backup copy, the check can finish in the background. No confirmation opens and the file
stays as it was. Open a fresh preview when you return.

**Repair FLAC…** is for a FLAC file whose frames don't verify. The preview decodes it and says how
many samples, if any, the decoder already drops, and whether the audio still matches the file's own
checksum. When the only problem is a padding block the tags
forgot (the five John Coltrane "A Love Supreme.

In Concert" tracks), the repair joins it to the tags: one flag changes, nothing is re-encoded and no
sample is lost. Otherwise the file is encoded again with the same sample rate, bit depth and
channels, its Vorbis comments and pictures kept, and the new file must decode to the same samples.
Full Auto never does this. Review's Apply runs it first for a FLAC file you approved, as its own
confirmed step, only when no sample is lost and the audio matches the checksum stored in the file
(**When an approved file is damaged**).

A FLAC file stores a checksum of its audio. When the audio doesn't match it, or the file has none,
the preview says that some of the audio may already be damaged. Listen to the file or compare it
with a backup before you repair it: the new file gets a fitting checksum, so the damage would no
longer show. The original stays in the backup, and Undo brings it back.

A FLAC file can play in full while some of its audio is damaged. When the audio doesn't match the
checksum in the file, or the file has none, BeatNeat also checks each piece of the audio by itself.
If a piece is damaged, the file is left as it is and the preview says to use a complete copy.

A FLAC file can play in full while some of its audio is damaged. When the audio doesn't match the
checksum in the file, or the file has none, BeatNeat also checks each piece of the audio by itself.
If a piece is damaged, the file is left as it is and the preview says to use a complete copy.

A FLAC file can play in full while some of its audio is damaged. When the audio doesn't match the
checksum in the file, or the file has none, BeatNeat also checks each piece of the audio by itself.
If a piece is damaged, the file is left as it is and the preview says to use a complete copy.

**Take audio from a backup copy…** is for a file a backup copy holds better. It looks in the folders
**Settings > Tags and names > Genres > Genre repair: mirror folders** names (machine-local), at the same
place or, failing that, for a file of the same title in the same folder. A copy is used only when it
is proven to be the same recording: it holds the same encoded audio as the undamaged parts of your
file, or their audio fingerprints match. A copy that ends more than a second sooner is left alone,
and so is one that can't be compared. It must also decode with fewer errors.

The file keeps its own tags and cover and gets the copy's audio; the backup copy is only read. Full
Auto never does this.

The question before it lists, for each file, the copy's path and what proves that it is the same
recording. Beside each other it shows how far your file and the copy play, their decoder errors and,
for a FLAC file, whether the audio fits the stored checksum (**MD5 checks** or **MD5 fails**).

> [!TIP]
> "American Woman" and "Laughing" (Guess Who, Device Copies) decode to the same audio as their
> backup copies; their two errors come from a cut-short last frame. **Repair truncated frames…**
> fixes them as well as **Take audio from a backup copy…** does.

## Files whose content does not match their name

- **A file that is not what its name says.** `library.content_mismatch.audit` (MCP
  `library_content_mismatch_audit`, `POST /v1/library/content-mismatch/audit`, or `automation
  call`) lists the Library files whose bytes are another format than their extension (for example
  an MP4/AAC file named `.mp3`), each with the extension its content needs (`.m4a`). A scan already
  reads such a file's own tags and length, and the integrity check marks it *Attention*, not
  damaged.
- **Rename it to its own extension.** **Tools > Files and sound > Files named as
  another format** lists such files and renames each to its content's extension in the same folder
  (`27 Don't Cry Joni.mp3` becomes `27 Don't Cry Joni.m4a`), never over another file: a verified
  backup first, the rename journaled, and **Undo** puts the old name back. Its Plex playlist
  entries, stars, plays, collections and labels follow it to its new Plex item, and it is scanned
  again as its real format, so its tags can be written from then on.
  **Settings > Audio and formats > Formats and conversion > Files named as another format** (`content_mismatch_files`):
  - *Rename to its content's extension* (default, recommended): the tool renames them, a write that
    refuses such a file names the tool, and Full Auto renames such a file when it meets it (its tags
    are written on Full Auto's next pass).
  - *Leave it as it is*: nothing renames them.
  - Through the interfaces: `library.content_mismatch.rename.preview`, `.execute` and `.undo` (HTTP
    `POST /v1/library/content-mismatch/rename/preview`, `/execute`, `/undo`; MCP
    `library_content_mismatch_rename_preview`, `_execute`, `_undo`; or `automation call`).
  - MPEG Layer II audio is not renamed: it is converted (below). Content no Library format reads
    under its own extension (WAV, raw AAC) is not renamed either.
  - A name another file holds, in any letter case on Windows, a name another Library track holds
    and a name two files would take are never proposed.
- **Audio-only `.webm` and `.mkv` files.** With **Matroska: rename audio-only WebM and MKV to
  .mka** on, the same tool and operations also propose the `.mka` name media servers add for
  each `.webm` and `.mkv` file whose every track is audio (kind `mka_name`); see
  [`.webm` and `.mkv` names media servers skip](#webm-and-mkv-names-media-servers-skip).
- **MPEG Layer II in a `.mp3` file.** The MP3 writer refuses such a file. **Settings > Audio and formats > Formats and conversion > MPEG Layer II under .mp3** (`mp2_in_mp3_container`) decides what happens:
  - *Convert to a real MP3* (default): the file becomes a real MP3 with its tags and cover, the
    original is kept in the recovery folder and the conversion can be undone. A file that cannot be
    converted is renamed to `.mp2`.
  - Or the file is only reported.
  - **MP2 conversion bitrate** (`mp2_conversion_bitrate`): CBR 320 kbps (default, never below the
    source's), the source's bit rate, or LAME V0.
  - `library.content_mismatch.audit` lists these files; `library.mp2_in_mp3.preview`, `.execute`
    and `.undo` convert them and undo a conversion.
- **A `.mp3` that really holds a RIFF WAVE file.** **Damaged sources: real container**
  (`damaged_source_container`, default *Read the container*) makes the damaged-sources list say so.
  When the RIFF/WAVE container holds MPEG audio, **Damaged sources: RIFF-wrapped MP3s**
  (`riff_wrapped_mp3_repair`, default *Offer the lossless remux*) offers to repair it without
  re-encoding: `library.riff_wrapped_mp3.candidates` lists such files,
  `library.riff_wrapped_mp3.preview` and `.execute` copy the MPEG frames byte for byte into a plain
  MP3 that keeps the tags, verify it, and keep the original in the recovery folder, and
  `library.riff_wrapped_mp3.undo` brings the original back when the path is free. If another file
  arrives during repair, it keeps its place and the verified original is available in recovery.
  *Off* only lists the file.

## Audio files the library does not read

- **Unsupported audio files** (`scan_unsupported_audio`, default *List them*): a scan lists the
  audio files BeatNeat does not read, such as Shorten `.shn`, Matroska audio `.mka` or disc
  images `.iso`, and the empty ones as lost audio (`library.unsupported_audio.list`).
- **Zero-length audio** (`zero_length_audio_report`, default *When a scan sees it*): an empty file
  of any extension is a damaged source as soon as a scan sees it.

## Files missing from the Library

A format the app learns to read is only found by a scan of the folders that hold it. Every
completed scan therefore remembers which scan rules it used for each root it walked whole. When an
update changes those rules (for example, adds a format), **Home**'s Configuration and health lists
the roots as a need until they are scanned again. The Library page does not repeat it.

- **Scan library roots** scans exactly the roots that need it (a normal read-only scan).
- When a coverage check is due, **Check coverage** walks the library roots in the background,
  without opening an audio file. It shows how many supported files are missing from the Library,
  by extension and by folder with examples, and which Library rows' files are gone. **Scan These
  Folders** then scans exactly the folders that hold them.
- The same check and its progress are under **Settings > Library and scanning > Folders and
  scanning > Library coverage**.
- While it walks, the check shows "Counting… X files so far" (it can't know the number of
  folders before it has walked them) with **Pause**, **Continue** and **Cancel…**.
- **Pause** stops after the folder being listed. The folders still to list and the counts so far
  are kept on disk, also when you close BeatNeat. **Continue** lists only the folders left and
  gives the same result as a check that never paused. Changing the library roots starts it over.
- **Cancel…** asks first and forgets the check's progress. The check changes nothing.

| Setting | Choices |
|---|---|
| **Settings > Library and scanning > Folders and scanning > Rescan after a rule change** | *Propose the rescan* (default: the notice) or *Rescan automatically when idle* (the scan also starts by itself when nothing else runs and the window may write). |
| **Coverage check** | Off by default. Proposes a check once the last whole scan of a root is that many days old. |

Automation clients use `library.coverage.audit` and read `library_coverage` in `system.status`.

## When the music folder moved

Your music is on a new drive, the drive letter changed, or the folder has another name? Then every
song looks missing at the old place and new at the other one. Show BeatNeat the new place first,
before you scan it. Your reviews, choices, measurements and history then stay with the songs.

**No music file is changed.** BeatNeat only changes its own database.

1. Open **Settings > Library and scanning > Folders and scanning > Music folder moved** and press
   **Folder moved…**. When a library folder is without its songs, Home shows it under
   **Needs you**, and **Show** opens the same window.
2. **The folder was here** names the old folder. You can also type a folder inside it.
3. **It is here now** names the new one. BeatNeat looks for a few songs by name and size on the
   connected drives and proposes the place where it finds them.
4. Press **Compare**. BeatNeat reads every song once and shows how many are the same, different,
   missing or new. A large library takes hours. **Pause** and **Cancel** keep what was compared,
   and you can use BeatNeat meanwhile.
5. Read what changes in BeatNeat, how long it takes, and how many earlier changes lose their Undo.
   Then press **Take over**. This is the one confirmation.

If the old folder still has songs, BeatNeat stops. If its drive is disconnected, connect it
again. Only you can say the folder is gone for good. A connected AI app cannot do that for you.

BeatNeat first saves and checks a copy of the library database beside the database. The window says
where the copy goes, how big it is and how much space is free. BeatNeat never removes the copy by
itself. See
[The copies BeatNeat made of its database](activity-undo-and-recovery.md#the-copies-beatneat-made-of-its-database).

Then BeatNeat changes everything in one step. If the computer stops at that moment, either nothing
changed or everything did. The window shows the step, how much is done and the time left. The rest
of BeatNeat waits until this is done, a few minutes for a large library. A script or another program
that wants to change something meanwhile hears how long to wait. **Cancel** ends it with nothing
changed.

### What counts as the same song

- **The same file:** its contents are what BeatNeat knew.
- **The same sound and tags:** for a song whose contents BeatNeat never saved.
- Letter case and the way an accent is stored may differ, as they do between disks. A missing
  accent is another name.

Songs that differ, are missing or could not be read stay at the old place in BeatNeat, and the
window names them. So does a song that already has other choices at the new place.

### When BeatNeat doesn't take over

- **The drive may only be disconnected.** Connect it. If the old folder is really gone, tick **The
  old folder is gone for good**.
- **The old folder still has the songs.** This is a copy, not a move. Remove or rename the old
  folder, then compare again.
- **A folder at the new place can't be read.** Songs could be missing without a word.
- **Another job is running, waiting or paused.** Let it finish or cancel it.

### What follows and what doesn't

| What | After the takeover |
|---|---|
| Reviews, approvals, identities, measurements, history | Stay with each song. |
| Saved AudD answers and Sound workshop readings | BeatNeat can use them again when it has checked that the file contents match. |
| Library folders and settings that name the folder | Change with it. The window names the folders. |
| Songs that BeatNeat removed | Can be restored. They come back at the new place. Their lines in playlists don't come back. |
| Changes from before the move | Can't be undone any more. The window says how many before you confirm, and [Activity](activity-undo-and-recovery.md) says it on each of them. The recovery folder keeps the earlier versions of the songs. |
| Playlists that name the old folder | Open **Playlists to catch up** afterwards. |
| Previews and plans that are open | Have to be made again. |
| Plex, Jellyfin, Emby, Navidrome, Kodi, JRiver and Lidarr | Know the folder by their own name. The window says where to change it. BeatNeat changes nothing there. |
| Notes that plugins keep | Stay as they are. |

**Undo the takeover** in the same window gives the songs their old place back, and the earlier
changes their Undo. It works as long as BeatNeat has not changed these songs since. After another
takeover, undo that one first. No second copy of the database is made while the first one is there.

Automation clients use `library.moved_folder.find`, `.compare` and `.takeover.preview`. See
[A music folder that moved](../automation/library.md#a-music-folder-that-moved).

## The Library's statistics history

BeatNeat keeps a history of your library's statistics, so that the charts on Home and in
[Analytics](the-desktop-app.md#analytics) can show how the Library changes over time: how many tracks, albums and artists it
holds, its size and playing time, its file formats, bit rates, song lengths, genres and decades,
how much of it is identified, has covers or waits in Review, the duplicates still outstanding, and
how many changes were applied.

- **When.** The first time BeatNeat runs each day, after a scan finishes, after you apply a
  batch of changes (once they have been quiet for five minutes), and when an automation client
  asks. Only the window or server that writes the database records one; a read-only window and
  Safe Mode record none. Recording one takes well under a second and changes no music file.
- **Local only.** The history stays in the app's database on this computer. It holds counts (by
  format, genre name or year), no file path, title or artist, and is never sent anywhere.
- **How long.** **Settings > Library and scanning > Folders and scanning > Statistics history** keeps every snapshot for 90 days,
  then one a day for two years, then one a week (*Standard*, the default). *Compact* keeps 30 days
  and then one a day for a year; *Keep every snapshot* removes none.

Home's **Library quality** and Analytics' over-time charts show this history; automation clients
read it with `library.statistics.snapshots.list` and `library.statistics.trend` (see
[automation.md](../automation/library.md#library-statistics)).

**See also:** [How it works: the pipeline](../business-logic.md#overview) · [What BeatNeat reads](../data-safety.md#what-beatneat-reads) · [Library operations](../automation/library.md)

**[User guide](../user-guide.md)** · Previous: [The desktop app](the-desktop-app.md) · Next: [Fingerprinting](fingerprinting.md)
