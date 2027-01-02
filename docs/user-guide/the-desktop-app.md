# The desktop app

**[User guide](../user-guide.md)** · Previous: [Quick start](../user-guide.md#quick-start) · Next: [Scanning and the library](scanning-and-the-library.md)

The window has eight workspaces in its main menu, a Help panel with the full guide and a
global activity strip. Completion messages have their own space above the strip, and
the **Needs you** button in each workspace's title row opens what needs your attention. This
section explains how they fit together.

The top bar shows the app icon, the name **BeatNeat**, the version and, while this window may
not write, the writer chip (see [When the window opens read-only](automation-server.md#when-the-window-opens-read-only));
on the right are the theme switch and the **Help** button (see [Help](#help-f1-or-)).

<a id="starting-mp3-cleaner"></a>

## Starting BeatNeat

Choose **Open backups** in the BeatNeat status panel to go to
[**Create Database Backup…**](diagnostics-and-maintenance.md#database-backup-and-restore)
in Settings. If BeatNeat is already open, it brings that window forward. Finish any open
dialog first. Your edits stay in place, and opening the page starts no backup.

BeatNeat can show a small startup screen while it gets ready. It is drawn before the rest
of the program loads, and it keeps answering while the app starts:

- With **Always**, it appears within about half a second of the launch.
- With **Only when startup is slow** (the default), it appears when the start is still running
  half a second after the launch.
- With **Never**, it stays hidden.

Choose one with **Startup screen** in **Settings > Appearance > Appearance**. The screen
appears before the library's database opens, so it follows a copy of that choice (with the
theme and the Text size) kept beside the database:

- Saves from the desktop, browser, automation server and settings imports update the copy.
  The last save wins even when two saves happen at the same time or the clock moves back.
- Once the database is open, the saved setting decides. If it differs from the copy (after a
  restore, say), the screen appears or goes at that moment, and the copy is updated.
- Without a copy, the screen uses the default. That happens on the first start, and once
  on the first start after updating from 0.8.63.

The screen lists each startup step with its status and the time it took:

- loading the program, in parts
- checking the installation
- waiting for a pending update, and restoring the database when a restore is scheduled
- opening the database and applying any updates to it
- loading settings
- checking write access, which says whether the window opens read-only
- recovering interrupted work, in parts
- building the window, page by page
- reading the first data the window needs: the Library's first page of tracks and, when the
  window opens on Home, its library summary

A step this start doesn't need, such as a restore when none is scheduled, shows **Not needed**
as soon as that is known, and isn't counted. A step done in parts shows its count
("3 of 6"), and the line below the list says what that step is doing, with the same count.

The bar at the bottom shows how far the start has got. After the first start, it also shows
the time left, based on how long the last start took. The main window opens once its first
data has arrived, or after 20 seconds at most.

The screen is sized to show every step. Only on a very small screen does the list scroll, a
whole row at a time, keeping the running step in view. On a narrow screen (a small one at
150 % or 200 % scaling), the longest texts end in "…"; hover over one to read it in full. A
screen reader reads them in full.

Database updates count the revisions that have run. Some checks and compaction run inside
SQLite without a total. Those steps show elapsed time. When a similar-sized database has
finished the same step before, the screen can also show how long it usually takes.
Plex and MusicBrainz health, update checks, and background library reads follow their
normal schedule after the desktop starts.

### Cancel the start

Choose **Cancel**, press `Esc` or close the startup screen to stop the start. BeatNeat stops
at the next safe point and leaves nothing half done:

- Before the database opens, it quits at once.
- While it restores the database, makes it smaller or applies database updates, it offers
  **Stop after this step**, because those steps can't stop safely part-way. **Keep starting**
  (or `Esc`) goes back.
- While it checks write access, recovers interrupted work or builds the window, it stops
  between two parts and gives back write access and the database.

The screen says what stays: "nothing has been changed" before any step has changed the
library, and otherwise that the finished steps are kept (a restore, a compaction, database
updates or the recovered work).

When an update is still being installed, the screen says so and waits. **Close** there quits
BeatNeat at once; the update goes on. Once the update has finished, the list shows that
wait as done, with the time it took.

### When a step stops

If a startup step stops, the screen names it and offers Retry and an available log.
When an older process holds the database, close it and then retry. Opening a read-only
window also requires a current database.

## Workspaces

The main menu at the left lists the workspaces in a fixed order, and `Ctrl+1` to `Ctrl+9`
open them in that order. The window opens on **Home**.

| Workspace | Shortcut | What it holds |
|---|---|---|
| **Home** | `Ctrl+1` | Library figures, decision queues, system health, running jobs and recent activity. See [Home](#home). |
| **Library** | `Ctrl+2` | Scan roots, the inventory, fingerprint controls and the explicit pipeline state of every track. |
| **Review** | `Ctrl+3` | Persisted proposals, before and after metadata, evidence, confidence, sources, explicit decisions, selectable artwork, and transactional Apply and Undo. |
| **Duplicates** | `Ctrl+4` | Bounded groups of files that share the same current Chromaprint (algorithm 2) fingerprint evidence, per-file technical facts, optional background full-file SHA-256 verification, explicit playback, and confirmed recoverable removal. |
| **Tools** | `Ctrl+5` | Four groups of tools. Choose **Show findings** to see what needs attention or press **Ctrl+K** to search by an old name. See [Tools](tools.md). |
| **Activity** | `Ctrl+6` | One row per thing you did, newest first, with Undo, Revoke, the interrupted-changes banner and the full journal (**All journal entries**). It replaced History and the Transaction History drawer. See [Activity](activity-undo-and-recovery.md#activity). |
| **Analytics** | `Ctrl+7` | Your library in charts: formats and quality, lengths, years, genres, artists and albums, tag health, changes, Plex and providers; every chart opens its tracks. See [Analytics](#analytics). |
| **Settings** | `Ctrl+8` | Your preferences (Inbox, Library and scanning, Identification and research, Albums and releases, Tags and names, Covers and art, Duplicates, Audio and formats, Plex and media servers, AI providers, Automation, Plugins, Backups and recovery, Appearance, and Updates and diagnostics), essentials first, with starting profiles and a save bar of unsaved changes. |
| **Documentation** | `Ctrl+9` | The full guide, directly below Settings. It opens on its overview the first time, then where you left it. See [Open the full guide](#open-the-full-guide). |

### The main menu

Each group of pages has its own box: first Home, then Library, Review, Duplicates and Tools, then
Activity and Analytics. Settings and Documentation stand at the bottom. The open page is filled
with the accent colour. An outline shows only where the keyboard is.

**Numbers.** A number beside **Review** counts the proposals waiting for a decision. The one beside
**Duplicates** counts the groups of copies it lists, once it has compared them. A number shows only
while there is something to do, and it never moves the page beside the menu.

**What needs you.** While something needs you, a box at the bottom of the menu says it in words, for
example **Database backup failed**, with the age of the last copy. The same box says when this window
is read-only, and who writes. Click it to open
**Configuration and health** on [Home](#home), with a button for each item. The box
shows what the **Needs you** button shows, so both always agree. A click never starts a job.

**Two forms.**

- The **wide** menu has the names beside the pictures, and exact numbers.
- The **narrow** menu has the names below the pictures. A number above 999 shows as **999+**. Point at
  the page for the exact number. A sign on Home says that something needs you, and a ring on Activity
  says that a job runs.

**Collapse menu** at the bottom changes the form, and BeatNeat remembers it. **Settings > Appearance >
Appearance > Main menu** has the same choice: *Fit the window* (the default: narrow in a small
window), *Always wide* or *Always narrow*. When the window is low, the boxes move together first, then
the box about problems becomes one line, and only then does the menu scroll.

**Documentation**, the last page in the menu, opens the full guide. Like every page it works with
the keyboard (the arrow keys, or `Ctrl+9`), names itself to screen readers, and Back and Forward
include it.
[Help](#help-f1-or-) (`F1` or `?`) opens beside every workspace, and its
[Open the full guide](#open-the-full-guide) (always at the bottom of Help, or `Ctrl+F1`) opens the
full guide at its topic: an
overview, an end-to-end walkthrough, deep links to the major functions, detailed function
descriptions, maintenance guidance and **Using BeatNeat with AI** (examples of what to ask an AI
assistant for each goal, the operations it calls, and command-line recipes whose **Copy** button
copies each command exactly). Every book icon, setting link and **Settings in detail** button still
opens it.

Research is not a separate destination either: start it from selected Library or Review tracks.
Environment readiness and **Open setup guide** live in **Settings > Library and scanning > Folders and scanning**.

The search in **Documentation** looks through section text as well as headings.
A match in the text shows the sentence beside its topic.

**Documentation → How it works** explains every decision rule (identification, Deep Research, the
original-release policy, the Full Auto gates, the write transaction, artwork, Plex and provider
limits) with diagrams and the setting that governs each rule; each setting chip there opens the
exact control. The same text is [How BeatNeat works](../business-logic.md) in this repository.

## Navigation

**Back** and **Forward** sit at the top left of the window, before the app's name. They work like
a web browser's:

- **Back** returns to the place you were before, as you left it. **Forward** goes again where Back
  left. Going somewhere new after Back drops the places Forward would have reached.
- Both are grey until there is somewhere to go: Back once you have moved, Forward once you have
  gone back. Each tooltip names where it goes, for example **Back to Settings > Covers and art**.
- `Alt+Left` and `Alt+Right` (`Cmd+[` and `Cmd+]` on a Mac) and the mouse's back and forward
  buttons do the same anywhere in the window. While the focus is in Help, the keys walk Help's own
  pages instead.

**What counts as a place.** Each workspace you open, and each place you open inside one:

| Where | A place | What a return restores |
|---|---|---|
| Library | Tracks or the Albums view | The search and every filter, an Analytics bar's tracks, the tracks another screen asked it to show; the Albums view's filter |
| Review | Its list (proposals, the inbox, kept tracks...) | The state shown (To decide, Approved...) |
| Tools | The tool list or a tool's page | The page as it is now (an audit or a write is never started again) |
| Activity | The feed or a journal tab | The tab |
| Analytics | A tab | The tab |
| Settings | A group | The group |
| Documentation | A part of the guide | The part, opened at its top |

**Settings > Appearance > Appearance > Back and Forward go through** chooses between *Every
place you open* (the default) and *Workspaces only*, where each workspace visit is one step that
keeps the last place you had open in it.

**What Back and Forward never do.** They only show places again: no job, audit or write starts,
no file changes, and no dialog or confirmation opens again. Dialogs are not places. Leaving
Settings with unsaved changes still asks first. The history keeps the last 50 places and starts
again each time BeatNeat opens.

- The six workflow cards form two groups: **Library · Prepare** (Scan, Fingerprint, Identify)
  and **Review · Decide & Apply** (Review proposals, Apply approved changes, Applied). Every
  command uses the same icon family as the main menu; the icon supplements the visible
  label and never replaces it.
- The **Applied** card opens Review with an explicit Applied-only filter. **Review Proposals**,
  **Apply Approved Changes** or **Clear filter** restore the complete proposal queue.

## List layouts and pages

Drag a column heading to move it, drag its edge to resize it, or select the heading to sort the
table. BeatNeat remembers layouts on this computer, including choices made while the
database is read-only. Tag Editor's preview lists, folder mappings for each media server and
Database backups and restores leave the desktop's list layouts in its local application data
folder (`list-layouts.json`). Saved Views previews for tracks and albums each remember their own layout. A saved view can
apply its own layout.
If the desktop cannot read the layout file, it says so once and keeps that file in place.
Layout changes you make during the session can be saved after the file becomes readable.
To reset the saved layouts, close the desktop and move `list-layouts.json` out of its application
data folder before reopening.

In a paged list, use **First**, **Back**, **Next** and **Last**. **Rows per page** gives that list
25, 50, 100 or 250 rows. **Last** becomes available when the last page can be reached. Tools
sort all the results already read. Reviewer decisions sorts the displayed page. Activity keeps
its newest-first order across pages. Library Tracks and the Review proposal queue continue to
scroll.

## Home

Home opens while it reads the library. You can use the navigation and Home's links as its
sections fill in. The library totals and recent activity appear when their own reads finish.
Library quality shows which check it is reading and how many checks have finished.

With a new library, **Running and next** comes first and shows where to begin. Add a folder,
scan it, then choose **Identify** to check the scanned songs by sound and look them up online.
This works on the whole scanned library, even if you highlighted a few tracks in Library. If
online lookup needs setting up, Home opens the identification choices first. Return to Home
after saving them. After your first lookup, the figures move to the top again.

The search changes no files. When suggestions are waiting, choose **Start review** in **Your
decisions**. Compare them, approve the changes you want and choose **Apply**. A song without a
proposal may still need attention. To look up songs you add later, use **Identify more…** in
Review. **Refresh** reads the figures again.

Home's header is one row:

- The title, then the library's status line: tracks, albums, artists, the last scan and the size
  on disk. A long line wraps beside the title.
- On the right: **Last 7 days** and **Last 30 days**, when Home last read its figures ("Updated
  5 min ago"), **Refresh** and **Take the tour**.
- In a narrow window, those controls move under the title.

Home has no **Needs you** button: **Configuration and health** lists every need. The other
workspaces show the button in their title row (see [Needs you and notices](#needs-you-and-notices)).

- **Library figures** shows the number of tracks, how many are identified, how many have
  a cover and how many have fingerprints. Each count shows how many are left. Cover counts
  come from the latest saved statistics. Select a figure to open its Library view or Analytics.
  Find the lossless count beside **Formats** and the number written beside **Changes per week**.
- **Last 7 days** and **Last 30 days** choose the comparison period for library figures and
  the changes-written total. The weekly chart continues to show the last eight weeks.
- **Library quality** shows formats and the last eight weeks of writes. Click a format to see
  its tracks, or a week to open Activity. **Table** gives the figures in a table and **Open
  Analytics** opens every chart. Under the charts, the library's checks come in two groups:
  - **Library issues** lists each check that found something, with its count and its action.
    Unreadable files and files that failed the full decode check come first, in red. Then come
    check-up findings, albums without covers, paths too long to write, older fingerprint failures
    and albums Plex split after writes. **Show files** for the full decode check opens the
    Library's findings even if you have selected just a few songs. The heading shows when
    the statistics were counted.
    With nothing to do, one line says "Nothing below needs you".
  - **All good** folds each check that ran and found nothing into a green chip, such as
    **Fingerprints** or **Full decode check**. Hover over a chip to see what was checked; click it
    to open the same place as its action. **Show** unfolds the chips into rows with their
    details; BeatNeat remembers your choice, also after a restart. The recovery folder sits
    here too, grey until it has been measured.
  - A check that could not run, or does not apply (Plex is off, or retries are off), is not
    shown.
  - **Shorten names** is the only amber action here, because it previews renaming files.
    Nothing changes until you confirm.
- **Configuration and health** puts what needs you first, then the other checks in groups.
  - **N need you** lists each need as a sentence, such as "Database backup is overdue", with
    why, its age or deadline ("9 days old", "36 days left") and one button that opens where you
    fix it, such as **Create backup…** or **Connect account…**. Click the row or its button.
  - A check that fails, such as a server that does not answer, comes first with a solid red
    tile and a cross. Low disk space comes next, then the most urgent deadlines.
  - **Ready to send** lists waiting JRiver and Kodi changes separately. **Send…** opens
    the preview. You can leave them for later.
  - Needs copied from a notice, such as a nearly full cache volume, open what the notice's
    first button opens.
  - The other checks are grouped under **Library & storage**, **Identification**, **Media
    servers** and **This computer**. Each group line counts what works, what is off or for
    information, and what needs you. Each check shows its age, such as "checked 5 min ago", or
    its state.
  - The AcoustID user API key is its own check, so **Fingerprints** says only whether
    Chromaprint is ready. If online lookup and AcoustID fingerprint lookup are both on
    and you have no personal key, **Connect account…** opens
    [AcoustID account approval](providers-and-accounts.md#acoustid).
    The Home warning setting controls how many days before 1 January 2027 this appears.
    From that day the reminder stays without a countdown until you save a key.
  - With no database backup on record, **No database backup on record** is a need, with
    **Create backup…**.
  - When the library's or the data folder's drive has less free space than **Cache volume: warn
    below** (15% by default, Settings > Library and scanning > Disk space and cache), **Disk space
    is low** is a need.
  - When a library root has not been scanned whole since a release changed which files a scan
    finds, such as "1 of 1 library root needs a rescan", that is a need. **Scan library roots**
    scans exactly those roots; a scan reads the files and changes none of them. When a coverage
    check is due (**Coverage check** in Settings), **Check coverage** starts it; while it
    runs, the same button opens its progress in Settings. The Library page does not repeat
    these needs.
  - **Everything is working** appears only when every listed check passed.
  - Narrow windows show every need and the main checks. Use **Show all** for the rest.
  - A narrow card (as at 1920 pixels, with three columns) folds each group to its one line under
    the needs. Click a group's line, or press Enter or Space on it, to open that group; **Show
    all** opens them all. **Settings** opens Settings.
  - Press Tab to move from the header to each need's button and then to each check, and Enter
    or Space to open it.
- The notices from the **Needs you** list are needs here too, such as a nearly full cache volume
  or a change that was refused. Their button opens what the notice's first button opens.
- **Your decisions** shows the path a proposal takes, as three connected stages:
  - **To review**: the proposals waiting for a decision, the oldest one's age, and **Start
    review**. This number also appears beside **Review** in the menu. Approved changes
    have their own count. At 0 it says "All reviewed".
  - **Approved**: the changes ready to write. Approving writes nothing. **Apply N…** opens
    Review's Apply confirmation, which lists every change first. It is disabled, with the reason
    in its tooltip, in Safe Mode or while a write runs.
  - **Written** counts songs with changes from the comparison period still in place.
    Writing the same song twice counts once. Undo both writes and the song drops out.
    If a scan finds that another program changed the file, the earlier write stops
    counting. A later verified write counts again.
    **View in Activity** shows the individual writes and what you can undo.
    For Kodi and JRiver, Home counts files waiting for updates. A write and its Undo
    cancel each other when both are still waiting for the same player. The send preview
    still checks the queued work.
  - Under the path, the time the proposals take at your pace, one at a time and in bulk.
  - **Also waiting for you** lists duplicate groups (with past removals to review under them),
    damaged files, Inbox arrivals and check-up findings. A queue at 0 drops out. With nothing waiting
    at all, the card says "Nothing waiting for you."
  - It also says how many files were checked by an older version of the integrity check,
    counted apart from the damaged files. **Check again** starts the
    [Integrity check](tools.md#integrity-check) of these files.
  - Under 640 px the path turns vertical.
- The footer of **Your decisions** shows your pace, the last eight weeks of decisions as a small
  chart (approved, with kept as is on top), and how often proposals matched past decisions.
  The pace has two figures from the decisions Review already stores. Both leave out breaks over
  two minutes. Turn off **Show approval pace** in Home settings to hide both.
  - **One at a time**, such as "One at a time 6 s each". It is the median time between
    individual manual decisions, leaving out bulk actions. It appears after 50 qualifying
    decisions in the last 30 days.
  - **Bulk**, such as "Bulk 40 s per batch of 25". A bulk action is one Approve or Keep for
    several selected rows. The figure is the median time before each bulk action, and the batch
    size is the usual number of decisions in one. It appears after 10 qualifying bulk actions in
    the last 30 days.
- **Recent activity** sits just below **Your decisions** in the default order. They share a column
  in wide windows and span Home at medium widths. It shows one row per run, newest first, under
  Today, Yesterday and date labels: at least six when available and up to 24 in taller windows.
  - A row names what was done with its count, when, and who did it. Its stripe says what kind of
    change it was: amber changed files, indigo Plex only, grey an Undo or a change undone later,
    red failed or interrupted.
  - The list includes Plex syncs, Audio leveling and Format conversion runs, conversions, and
    changes that failed or were interrupted. Interrupted changes come first; **Check in
    Activity** opens their recovery choices.
  - A run of several changes opens in place to its first changes, each with what its write
    replaced, and a link to all of them.
  - An Audio leveling or Format conversion run lists its files; **Undo single files in
    Activity** opens its row there, where each file has its tool's own Undo. A run with files
    undone since says how many. A trim of several songs is one row too.
  - **Undo…** appears where [Activity](activity-undo-and-recovery.md#activity) offers it, with
    the same confirmation. **View** opens the row in Activity. **All activity** opens the full
    list.
  - The chips **All**, **Writes**, **Removals** and **Undone** narrow the list. Home remembers
    its chip while it is open; Activity keeps its own filter.
- **Running and next** has three lanes side by side: **Now**, **Next** and **Later**.
  - **Now** lists every job that has started and not finished: this window's jobs, the
    automation server's runs, and runs paused or interrupted elsewhere, such as a long run
    paused in a window you closed since.
  - Each job shows its name, where it runs, "Changes files" when it writes, a bar, the
    percentage, the count in its own unit, the time left and the local finish time. A paged run
    gets a tick per page. The current file shows in a small monospace line.
  - When you fill missing disc titles, sort names, artist lists and conductors, Home shows the check
    and the write separately. Both count songs. Home also names a tag edit you undo and a repair of
    garbled letters. **Done today** lists completed runs.
  - Each job has its own **Pause**, **Continue** and **Cancel…**. Pause and Cancel wait for the
    next safe point; Cancel asks first and discards the job's progress. A button that can't act
    now is dimmed, and its tooltip says why.
  - A paused run that can't be cancelled also offers **Dismiss**, which hides it from Home only.
    The run is kept as it is: Activity still lists it, with Continue. BeatNeat remembers what
    you dismissed, also after a restart; a dismissed run that runs again shows again.
  - A run that stopped because its program closed stays listed for 14 days, or as long as
    **Interrupted runs on Home** says (Settings > Appearance > Home, Advanced). It stays on this
    computer and settings profiles don't carry it.
  - Times are in your Windows short time format, like the rest of Home.
  - For this window's jobs, **Continue…** opens the job's page so you can see what remains.
    For a run read from the run list, **Continue** goes on at once, through the same operation
    the automation interfaces use. A run that needs a new preview says so; open it in Activity.
  - With nothing running, Now says so for this computer and the automation server, and names
    the next scheduled check in local time. **Done today** lists the runs that finished
    today.
  - **Next** lists the runs waiting in the server's queue. In a new library it starts with your
    first step: add a folder, scan it, set up online lookup or identify your songs. The step
    also shows if you left **Running and next** out of Home, and goes after your first lookup.
  - **Later** lists the scheduled checks by local time, including the deep check-up and the
    monthly accuracy report. Each says how often it runs and where, and links to its settings.
    Four show at once; the rest are under "N more".
  - Narrow windows stack the lanes. Below 600 pixels each item becomes a dense row, and the
    controls become icon buttons with their names in the tooltip.

In **Settings > Appearance > Home**, choose which sections are visible and move
them up or down. Move **Recent activity** away from **Your decisions** to display it separately.
The Advanced rows control the refresh times and warning points. The writer
and server-run status refresh every 30 seconds by default, and every 2 seconds while a server
run is queued or running. This window's jobs are followed every 0.75 seconds while one runs,
and every 5 seconds otherwise. Saved provider health refreshes every five minutes.

Automation clients can read the same changes with [history.recent_changes](automation-server.md#recent-changes-for-automation-clients).

## Analytics

**Analytics** (`Ctrl+7`) has thirteen views under five tabs. It never changes a file or a tag.
It stores an accuracy report when you ask for one under **Quality > Accuracy**.

Choose a tab, then a page in the row below it. **Overview** opens directly. **Genre explorer**
has its own views, starting with **Over time**. Use the Left and Right arrows within a row.
Press Tab to move to the next row. Each tab remembers the last page you chose until you close
the window. Back and Forward take you to the exact page again.

| Tab | Page | What it shows |
|---|---|---|
| **Overview** | Main charts | Tracks, albums, artists, size, playing time and average length; tracks by decade, albums by genre, song lengths, files by format, artists by first decade and changes per month. |
| **Collection** | **Growth and storage** | The library's size over time, tracks by the month BeatNeat first scanned them, and the space each folder below a root uses. |
| **Collection** | **Formats & quality** | Files and space by format, the share in always-lossless formats (FLAC, APE, WavPack, WAV, AIFF), bit rates, sample rates and channels. |
| **Collection** | **Lengths** | The longest, shortest, average and median track; song lengths; the ten longest tracks. |
| **Collection** | **Time** | Tracks by decade and by release year; albums by decade. |
| **Collection** | **Genres** | Albums by genre (each album once, under its most common genre), tracks by genre, and the tracks and albums with no genre. |
| **Collection** | **Artists & albums** | Artists by the decade of their earliest track and by every decade they have tracks in, the artists with the most tracks, complete albums (every track number up to the track count, on each disc present) and compilations. |
| **Quality** | **Health** | Identification, covers, cover sizes (the embedded cover's shorter side, from the stored cover facts, with how many tracks have their size read), missing tags, recording confidence, fingerprints, the audio check, duplicate copies and the space they use, and how the identified share and the Review backlog changed over time. |
| **Quality** | **Accuracy** | How often the proposals called confident were right in your latest decisions, by field and by kind of evidence, with error bars, and the confident share across past reports. See [The accuracy report](#the-accuracy-report). |
| **Genre explorer** | Over time and six other views | How your genres changed over the years, how genre names become ten families, an artist's genres album by album, mood and tempo, and what you own against what you play; select marks and **Show N tracks** opens exactly those tracks. See [The Genre explorer](genre-explorer.md). |
| **Changes and services** | **Changes** | Changes in the last 30 days, the share undone, files moved to the Recycle Bin and the space freed; changes per month (tag writes, renames, covers, and removals, restores and Undos) and per week; moves and renames. |
| **Changes and services** | **Plex** | Plex syncs per month, and the repairs BeatNeat made in Plex (album merges, artist repairs, regrouped albums, posters, agent matches, Various Artists splits, playlist entries, and ratings and plays carried from removed copies). |
| **Changes and services** | **Providers** | Lookups by provider and their outcomes, requests per month and failed requests by answer (this month and the two before), and the cached answers by provider and how many are still fresh. |

- **Providers.** An answer with no expiry date counts as fresh. To count lookups and cached
  answers, BeatNeat builds two indexes once when it upgrades the database. They use about
  2.9 MB per 100,000 lookups and 1.9 MB per 100,000 answers.
- **Filters.** The row above the tabs scopes every figure computed from your tracks: **Folders**
  (the tracks below the folders you choose), **Genres** (Rock and rock are one genre; **No genre**
  picks the tracks without one) and **Years** (a range leaves out the tracks without a year).
  The number beside the filters tells you how many tracks match. A song with two chosen genres
  counts once. Look for **Whole library** under the title of any chart or number that ignores
  the filters, including the full decode check and daily history. **Accuracy** measures your
  decisions in Review, so the filters turn grey there. Leave Accuracy to use the same choices
  again. **Clear filters** shows everything again.
- **One spelling per name.** Genres, artists and folders whose names differ only in capitals are
  one group, shown with the spelling most of their tracks use: 18,822 "Rock", 45 "rock" and 23
  "ROCK" are one bar named **Rock**. The filter menu lists each genre once in the same spelling.
- **No genre.** Tracks without a genre, and tracks whose genre is a junk value ("BadMusic" and
  the others the **Junk genres** setting names, in **Settings › Tags and names › Genres**), count
  as **No genre** on every tab: the Genres tab's bars and headline numbers, Health's **Missing
  tags**, the **No genre** filter choice and the tracks each of them opens. Every share is of the tracks Library lists, so the
  same tracks show the same percentage everywhere; files whose tags could not be read count as
  having no genre. The **No genre** bar's tooltip and the **Tracks with no genre** number say how
  many of them have a junk genre.
- **Headline numbers.** The numbers at the top of a tab sit in cards of one height. A long name or
  note wraps, a value too long for its card ends in "…" (hover it for the full value), and when the
  cards do not fit side by side they wrap into even lines.
- **Folder and genre counts.** Each folder counts songs from the selected genres and years.
  Each genre counts songs from the selected folders and years. You can choose a name while
  BeatNeat counts. The numbers appear when the count is ready.
- **Every chart opens what it counts.** Click a bar, segment, point or headline number (or press
  `Enter` on it) to open its tracks in **Library**, which lists exactly the tracks the bar counts,
  with the filters you set. Library shows its track list for it, even when it last showed the
  Albums view. A chip above the Library table names them ("From Analytics: Files by format: FLAC ·
  Genre: Rock"). With a year range it also says which year counts, such as
  "1970–1979, release year". Removing a genre or folder keeps that range and its meaning.
  **Clear** or **Clear filters** shows every track again. Changes open
  Activity; duplicates open Duplicates; provider failures open Library's Failures filter.
- **Groups with the same fingerprint** counts matches within the current Analytics view.
  **Open Duplicates** checks the whole library and uses other evidence too. Its group count
  can differ.
- **Albums and artists.** A chart that counts albums or artists (**Albums by decade**, **Albums by
  genre**, **Artists by first decade**, **Artists by decade**, **Complete albums**,
  **Compilations**) opens their tracks, and the count above the Library table says how many albums
  or artists those tracks are: "640 of 9200 tracks · 25 artists". **Artists by first
  decade** puts each artist in the decade of their earliest track, so its **1950s** lists every
  track of those artists, including their later records; **Tracks by decade** lists only the
  tracks released in the 1950s.
- **Release years.** A track's year is its year tag; when that is missing or not a year (0, "57",
  1700, a future year), it is the year in its date tag, read from the start ("1957-06-01") or the
  end ("8/6/1957", "July 27, 1957"). Anything else counts as **Unknown year**. The Library's
  **Year** column shows the same year, so the tracks a decade opens show years of that decade.
- **Several marks at once.** Hold `Ctrl` and click bars, segments or points (`Cmd` on a Mac, where
  `Ctrl`+click is a right-click), or press `Space` on the focused mark, to select them; selected
  marks are outlined and hatched, so they stand out without colour. A bar under the chart says how
  many are selected and offers **Open N selected in Library** and **Clear selection**. `Enter`
  opens them and `Esc` clears them. Right-click a chart, press the `Menu` key or `Shift`+`F10`, or
  press and hold a mark (touch, or a mouse with one button) for its menu: **Select** or
  **Deselect** the mark, **Open N selected in Library**, **Clear selection**.
  - Library lists the tracks of any of the selected marks: the 1950s **or** the 1960s. The marks
    of one chart are one kind (decades, formats, genres), so they always add up.
  - Each selected mark, and each filter of the filter row, becomes a chip above the Library table;
    click a chip (or press `Delete` on it) to remove just that part. **Clear** removes them all.
  - A plain click still opens one mark. **Clicking a chart** (**Settings › Library and scanning**)
    can make a click select the mark instead; a double-click then opens it.
  - In a chart's **Table**, `Ctrl`+click and `Shift`+click select rows along with the chart.
- **Values and tables.** Hover a mark for its exact value and share. `Tab` moves to a chart; the
  arrow keys move between its bars or points and show each value; `Esc` clears the selection, or
  else hides the value. **Table** beside each chart shows its figures as a table.
- **Export.** Each chart's **Export** saves its figures as CSV (UTF-8, readable by Excel) or the
  chart as a PNG image; the **Export** button above the tabs saves the whole tab as one CSV file or
  one PNG image.
- **Over time.** The library's size, the identified share and the Review backlog come from the
  statistics snapshots, one point a day; until there are two days of history these charts say there
  is not enough history yet. The changes per month and week read the transaction journals, which go
  back to your first change.
- **Speed.** Each tab reads its figures when you open it, in the background, and keeps them until a
  change is applied or the filters change. Charts dim while they reload. When you change
  filters, the old figures disappear until the new ones are ready. A
  tab of a 190,000-track library reads in about 1 to 2 seconds (the first time after a restart can
  take longer while Windows reads the database from disk), a filtered one faster. The filter
  menus' choices are read after the first tab, which also counted the genres they list: the
  tabs and the menus count the genres once until the next change.
- **Not shown, and why.** The codec inside a container (formats are counted by file type, so AAC
  and ALAC in an `.m4a` are one bar, and ALAC is not counted as lossless), MusicBrainz ID
  coverage (the Library rows do not keep the IDs written to the tags), studio
  and live albums (no stored fact says which), writes by field (the journals keep the values each
  write set, not which ones changed), Plex plays and ratings per track (Plex keeps them in its own
  database, and Analytics makes no Plex request) and the provider cache hit rate (hits are not
  stored).

Automation clients read the same figures with `analytics.metrics`, the list of metrics with
`analytics.catalog` and a bar's tracks with `analytics.tracks`, which also takes several bars'
facets at once, as a multi-selection opens them (see
[automation.md](../automation/library.md#analytics)).

### Genres over time

**Genres over time** shows how the major genres of your library changed over the years.

- **Ten families:** Rock, Metal, Pop, Electronic, Hip hop, Soul & R&B, Jazz & blues,
  Folk & country, Classical, and Latin & world. Anything else counts as Other.
- **Genres keep their names.** Each genre stays itself below its family (Hard Rock, Grunge), so
  you can look inside a family.
- **Which year.** The original release year by default. You can switch to the year tag or the
  date a track joined the library. Tracks without a year are shown on their own, never dropped.
- **Several genres on one track.** By default the track counts as a share of each, so each year
  adds up. A setting can count it in full under each genre instead.
- **Albums and artists** count once, under the family most of their tracks have.
- **Plays** come from Plex and, when they are connected, JRiver and Kodi. Each figure shows each
  program's plays and the total. A setting decides how they combine.
- **Show tracks.** Every mark opens exactly its tracks in Library, like any Analytics chart.
  Ctrl+click adds more marks.

The settings are in Settings > Library and scanning > Analytics > Genres over time. Automation clients read the
same figures with the `analytics.genres.*` operations
(see [Genres over time](../automation/genres-over-time.md)).

### The accuracy report

The **Accuracy** tab measures the evidence confidence against your own decisions in Review. It
counts how often the proposals it called **confident** were accepted as right, and how often you
kept the tags as they were or corrected them. Full Auto's own approvals do not count.

- **The headline.** The share of confident proposals that were right, its 95 % interval (the
  error bars) and how many decisions it rests on, against the target. The target is the
  confidence threshold, 95 % by default.
- **By field.** Title, artist, album, date and genre. Title and artist take the song's
  confidence; the genre takes the whole proposal's. Covers are not measured: a decision does not
  record whether the proposed cover was kept.
- **By evidence kind.** The fingerprint, MusicBrainz, Discogs, the sung words and the other kinds
  that backed a confident proposal.
- **Too few to judge.** A line below the saved decision minimum draws no conclusion. The default
  minimum is 30 decisions. Change it under **Research > Advanced**.
- **History.** The sparkline shows the confident share of each stored report, oldest first, with
  the target as a dashed line.

The automation server makes a report each month on the chosen day at the chosen time (the 1st
at 04:00 by default), or soon after it starts when it missed that time. **Run report now** makes one at once; it shows its progress with
**Pause**, **Continue** and **Cancel**. In a window without the database writer it runs on the
automation server. The report reads the database and stores one small row; it never reads or
changes a music file.

**Continue goes on where the report stopped.** The report counts your decisions in batches of
500 and saves its counts after each batch.

- **After Pause or an interruption** (the computer or the server stopped), Continue goes on
  after the last batch it counted. Cancel discards that position, so the next report starts
  again. The percentage and the time left carry on from there.
- **One short step starts over:** reading the decisions of the window. The progress line says
  so ("Reading the decisions again… then going on from decision 1,501 of 3,200").
- **The same report.** Continue keeps the window and the settings the report started with.
  Decisions you make after it started are left for the next report.
- **When it counts again from the first decision,** the progress line says why: the confidence
  model changed while the report was stopped (a refit was applied or undone), or the decisions
  in its window did.

**When the model falls behind.** By default this is when even the top of the confident band's
95 % interval is below the target. The report then suggests a refit, here and as a finding in the
[Tools check-up](tools.md#library-check-up). It never refits by itself:

1. **Preview refit…** fits a new model on the decided proposals with known answers. It needs
   500 examples by default. Set the minimum under **Research > Advanced**. The lowest setting
   is 100 so the five validation folds can each use about 20 examples. The preview compares the
   current and new models by field, including how often confident proposals were right, how many
   are called confident, how well each model ranks right above wrong, and its calibration error. The new
   model's measures are held out (each proposal scored by a model fitted without it).
   The preview makes 18 fits and shows its progress with **Pause**, **Continue** and **Cancel**.
   Each fit is saved as it is made. Continue reads your decided proposals again (a short step
   that starts over) and makes only the fits not made yet, so the preview is the same as one
   that never stopped. When your decided proposals changed in between, it fits every model
   again and says so.
2. **Apply refit…** asks you to confirm. Research then uses the new model for new proposals, and
   the stored confidence of the current proposals is worked out again.
3. **Undo refit…** brings back the model from before.

The settings are under **Settings > Identification and research > Research**: **Accuracy
report** (Monthly or Off), **Accuracy report day** (1 to 28; the 1st), **Accuracy report time**
(04:00), **Accuracy report window** (30 days) and **Refit suggestion**.
Automation clients use `library.accuracy_report.run`, `.latest` and `.history`, and
`library.evidence_confidence.refit.preview`, `.execute` and `.undo`.

## Completion messages

The activity strip shows the current job or the latest result. A message above it says what a job
did in the past tense with its count ("Wrote 3 tracks.", "Fingerprinted 3,000 files.") and a detail
line (what was left out, where to look). **View** opens the place that shows the result (Activity
at the write's row, Library for a scan or fingerprinting, Duplicates for a removal). After a write, an
amber **Undo…** reverses it through the usual Undo and its confirmation.

- Messages follow Applies and Bulk Applies, Full Auto, cover embeds, renames, scans, fingerprinting,
  duplicate removals and restores, and every Undo. A duplicate removal shows its message, not a
  dialog.
- A routine message stays eight seconds. Its clock stops while the pointer or keyboard focus
  is inside it. A Full Auto failure stays until you dismiss it.
- On the Full Auto results page the counts already appear above the songs. A failure still
  gets a message there. **Show in Activity** opens the recorded run.
- Screen readers announce each message. `Tab` reaches it, `Ctrl+Shift+M` moves the focus to the
  visible one, and `Esc` dismisses the focused message. `Enter` or `Space` presses its **View** or
  **Undo…**. The focus then returns to where you were, or to the page's list if that button is gone.
- Other problems can also wait as a notice until you deal with them (see
  [Needs you and notices](#needs-you-and-notices)). A new failure also shows a short red message
  above the strip that points at it.

## Needs you and notices

What needs your attention without you having asked waits as a notice, not as a pop-up you must
close first. The window opens and works as usual while a notice waits.

**Where you find them.**

- **Home** lists every notice in **Configuration and health**, with the other needs.
- **Every other workspace** has a **Needs you** button in its title row, the row with the page's
  title. It replaced the banners that used to stack at the top of the pages.

**What the button says.**

- How many need you, such as "3 need you", the same count as Home's card.
- How serious the most serious one is, with an icon and its colour:
  - a cross on solid red: something failed;
  - "!" on a red outline: something needs you;
  - "i" on an indigo outline, such as "1 notice": only notices for your information.
- "· 2 new" counts the warnings and failures that came since you last opened the list.
- In a full title row (Large text in a small window) it shows its icon and the count, or its
  icon alone. Point at it for the whole sentence.
- With nothing at all, the button is hidden.

**The list.** Click the button, or press Enter or Space on it, to open the list under it:

- The notices come first, the most serious first. Each keeps its words, its buttons, **Show
  details** and **Dismiss**.
- Then the checks that need you from Home's **Configuration and health**, each with the button
  that opens where you fix it.
- The focus goes to the most serious one. `Tab` moves round the list.
- `Esc`, a click outside, the button again, another page, or any button that opens something
  closes the list. **Dismiss** keeps it open for the next notice.
- **Open Home** shows Home's **Configuration and health**.

**A new failure.** When something fails while you work, on any page (Home too):

- A short message shows in the bottom-right corner for about six seconds: a cross on red, what
  failed, **Open** and **×**.
- **Open** opens the Needs you list at that failure. The failure stays in the list until you
  deal with it, so nothing is lost when the message goes.
- Failures that come while the message shows join it, such as "3 new failures". Its **Open**
  opens the list.
- New warnings and notices show no message: the button says "· 1 new".
- No message shows while the list is open, or for what was already there when the window
  opened.
- The time stops while the pointer is over it. It never takes the focus: `Ctrl+Shift+M` moves
  the focus to it and `Esc` dismisses it. Screen readers announce each new failure.

**The notices.**

- **Read-only.** When another BeatNeat process holds the database writer lease, a notice with
  a padlock says who is writing. **Show details** gives the process number, holder ID and
  computer. **Check the server** reads the local server’s status. When the server answers,
  **Take over writing…** becomes available. For another window or an AI app’s helper,
  click **Read-only** to see where you can make changes. See
  [When the window opens read-only](automation-server.md#when-the-window-opens-read-only).
  During a takeover the notice shows progress and **Stop waiting for the server**. A change refused
  while the window is read-only ("Not approved · read-only: …") becomes its first line and brings
  it back after a dismissal. The **Read-only** chip in the top bar stays either way.
  When you click something that needs writing, a box also says at once why it is blocked and
  asks **Switch this window to writing?** (see
  [When an action needs writing](automation-server.md#when-an-action-needs-writing)).
- **The cache volume is nearly full.** Below 15 % free space on the drive that holds the cache,
  a notice offers **Open cache settings** (Cache retention) and **Show disk space** (Settings >
  Library and scanning > Disk space and cache). Below 5 % it is a failure. The free space is
  checked again every ten minutes while the window is open. **Cache volume: warn below** and
  **Cache volume: danger below** (Settings > Library and scanning > Disk space and cache,
  advanced) change the two shares; they belong to this computer, so settings profiles do not
  carry them.
- **A provider rejected its key** (AcoustID, Discogs or Plex), with the button to its key.
- **Interrupted changes need attention**, with **Check and resolve** and **Open in Activity**.
- **A crash report from an earlier session**, with **Show crash report**.
- **Problems from work that ran in the background**: a write, a cover embed or a rename that
  failed or was refused, a take-over or hand-over that left the window read-only, Plex
  synchronization that needs attention or did not update Plex (with the file's reason and the
  steps that can work, such as **Synchronize now**, **Open in Review** or **Keep Plex's
  artist**), a database restore or size reduction that needs attention at startup, and the
  findings of a
  coverage check (with **Scan these folders**). Each says what happened and what to do, with up to
  two buttons.

How notices behave:

- Each has an icon and words for its tone, never amber (amber means a control that changes
  files): neutral, indigo for a decision waiting for you, a red edge for a warning (read-only, a
  nearly full cache volume), red for a failure.
- **Dismiss** hides a notice until things change: the read-only notice comes back only if the
  window loses the lease again after holding it, and the cache notice only when free space falls
  past the next step (15, 10, 5, 2 and 1 %, and the two shares you set). A check that finds
  nothing new does not bring it back.
- A notice whose problem has gone (the lease taken, space freed) goes by itself.
- A long explanation shows its first paragraph; **Show details** unfolds the rest.
- Screen readers announce each new notice.
- A question or a refusal that answers your own click (a confirmation, "Select one track", a
  selection Delete cannot take) is still a dialog. Successes are completion messages.

## Windows notifications

When a job that ran at least 30 seconds finishes while the BeatNeat window is not the active
window (it is minimized, or another program is in front), BeatNeat also sends a Windows
notification with the same title and detail as the completion message. Clicking the notification
brings the window forward on the job's result. The notification-area icon that carries it shows
only while a notification waits, and goes away when the window is active again.

To silence alerts, choose **Settings > Appearance > Notifications > Sounds > Off**.
Messages stay visible and music playback stays the same. The default, **Only when something
needs me**, allows an alert when work needs your answer to continue or a job fails after at
least 30 seconds. Questions you open yourself, successful results and server status notices
are silent. A job triggers at most one alert, even when both the window and the tray show a notice.

To turn completion notices off, set **Settings > Appearance > Notifications > Windows notifications**
(`windows_notifications`) to **Off**. Windows' own notification settings and Focus assist still
decide whether Windows shows a notification at all.

## The activity strip

There is no standalone scan queue. The global activity strip stays visible in every workspace and
names the running job. When the size of the job is known, you also see the count,
percentage and an estimate of the time left.

It also names every job the desktop is running and what the first one is doing: Review's approvals
and applies ("Writing tags · Backing up 1 file to the recovery folder…"), cover writes, renames,
moves to the Recycle Bin, Plex syncs, scans and the rest, with "1 more: …" when several run. When
the last one ends, a completion notice can say “Finished 14:02 · Wrote 1 track”. Without
confirmation the strip says “Last activity” and names the job. Open Activity for details.
A paused job with work saved for later keeps **Continue** available.

“This window can make changes” means the startup checks are complete. If another BeatNeat
is making changes, switch to it or wait for it to close. BeatNeat checks interrupted work
before allowing changes here.

Its **Activity** button opens [Activity](activity-undo-and-recovery.md#activity) at the newest row (at the running scan's row
while a scan runs). The table of recent scans and the latest state of each artwork, tag and path,
batch and duplicate-recovery transaction is the **Recent jobs** tab of Activity's **All journal
entries**, with **Continue selected scan** beside it, and every time in it is your local time.

## Long jobs: start, pause, continue and cancel

Long jobs share a progress line and controls. Look in the Library header, the research
and Full Auto panels, Review's cover status, Duplicates, Settings' backup cleanup or
the Tools page. You can also check Home's **Running and next** and the activity strip,
which acts on the first running job.

When a tool, recovery check, cover request or other desktop action has to wait, the control or
status line names the work in progress. If a shortcut reaches the command while it is busy,
the same reason appears in the tool or main window.

| Control | What it does |
|---|---|
| **Start** | The job's own button (**Scan now**, **Audit**, **Fingerprint**…). When the job is paused with its work kept, it asks first: **Continue from N of M** (the default) or **Start over**. |
| **Pause** | Holds the job at its next safe point (after the current file, batch or group). What is done is kept, in memory and on disk. A job that can continue lets go of the database and its workers, so a paused job never blocks other writes. |
| **Continue** | Goes on from where the job paused. It never renews a confirmation: a job that needs a new one says so and sends you to confirm. |
| **Cancel…** | Ends a job at its next safe point. If it has saved progress, cancelling discards it and the next run starts fresh. |

**Cancel** can leave a read-only check or preview right away. If the page says a late reply
will be ignored, you can start again. Stopping an unanswered Assistant question this way
starts a new conversation for your next question.

When Cancel needs confirmation, the question names the job and what it has done ("410 of 1,000 files
done"). **Keep it** is the default answer. For a job that writes files it says plainly that no
more files are written, and that the files already written stay written, with their Undo.

**A paused operation run survives a restart.** A job that runs as an operation run (most tools,
Full Auto on the server, the check-up) keeps its paused state in the database. After you close
BeatNeat or restart the automation server, Home's Running and next and Activity still list it
with **Continue**.

**Closing the window pauses its own jobs.** A job that runs in the window can't go on without it,
so closing pauses it at its next safe point and keeps its progress. A job this window started on
the automation server keeps running there, or pauses, as **When you close the window during a
server job** says ([Closing the window during a server job](automation-server.md#closing-during-a-server-job)).

A change of your files ends after the song it is at. A small window names the change that closing
waits for. If it can't end within 20 seconds, BeatNeat closes all the same. The next start then
repairs the song that was half done.

When a job cannot pause or be cancelled part-way, its button stays off and its tooltip says why. A
tag, cover or rename write is one verified change that Undo reverses. A database backup is one
step.

### Progress and the time left

The line counts the whole job first, in the job's own unit (files, groups, tracks or albums):

- While it counts: "Counting… 12,400 files so far".
- While it runs: "54,321 of 147,907 files done · 37% · about 1 h 20 min left · done around 15:40".
- On the shared tool page, "Working out the time" can appear for the first ten seconds.
  If there is too little information to estimate, the line shows elapsed time.
- While paused: "Paused · 54,321 of 147,907 files done · 37% · 93,586 files left".

Scanning folders, even after a restart, counts files as they are found. A previous scan
cannot tell how many files are there now. A scan of selected files starts with a known count.

Scanning and identification show **Working out the time** until enough files have finished.
When a search has several steps, the time shown is for the current step. A quick fingerprint
check tells you little about how long a lookup will take.

Once several batches have finished, the estimate follows the speed of recent work.
After ten seconds without a completion, the estimate clears. Paused time is left out.
A continued job can use its earlier work to get started. It keeps the count of
finished items while it goes back over them.

If the tool has had no news for 15 seconds, check the last count and item on its
running line or in the bottom strip. The time without news keeps increasing until
an update arrives. This alone cannot tell you whether a service has stopped.
When BeatNeat knows what it is waiting for, it shows the reason and the time spent
waiting. Cancel takes effect at a safe point. A request already sent may need
to finish first.

### What each job can do

| Job | Pause | Cancel | Continue keeps |
|---|---|---|---|
| Scan | at the next saved batch (kept on disk) | after the current batch | yes |
| Fingerprinting, integrity check, research, library processing, the coverage check | before the next file or folder (kept on disk) | after the current one | yes, after a restart too |
| Move to the Recycle Bin, removal in Fingerprint look-alikes, unreadable-file removal, duplicate swaps | before the next file, group or swap (kept on disk) | after the current one; written files stay, with Undo | yes, after a restart too; Continue previews what is left and asks you to confirm again |
| Full Auto | before the next track (kept on disk; on the server, in its paused run) | after the current one; written tracks stay, with Undo | yes, after a restart too; Continue asks you to confirm the tracks left again |
| Genre repair, format conversion, audio leveling, BPM and key, mood, lyrics, large tag edits, saved-view export, the check-up, the accuracy report, the refit preview, the full decode check, Read cover facts, Make the database smaller | at the next file, batch or chunk (operation runs, kept on disk) | yes | yes, after a restart too |
| Plex sync | after the active request | yes | yes; a paused write continues after a new comparison |
| Tools page checks with Pause | after the files being read | yes | **Audit** asks Continue or Start over |
| Artist names, Plex artist items and Plex playlist repeats on the Tools page | no | at the next safe point | start again |
| Give back lost approvals in Review and Media servers in Tools | no | no | start again |
| Clear all backups | before the next set of backups (its preview) or between two transactions' backups (its clear), kept on disk | yes; backups already cleared stay cleared | yes, after a restart too; Continue checks what is left and asks you to confirm it again |
| Review eligible backups (the retention dry run) | before the next set of backups, once the journal is read (kept on disk) | yes; the dry run changes nothing | yes, after a restart too; Continue reads the journal again and checks only the folders left; the prune still asks |
| Byte check, cover lookup, checks before a write (but their playlist search) | no: it can't hold part-way | at the next item | start again; done work is skipped where it is stored |
| Duplicates comparison | after the groups being compared (kept on disk) | at its next group | yes, after a restart too |
| The playlist search before a rename or move Apply | at the next folder (the folders checked are kept) | yes; nothing is written | yes: Continue runs the Apply's checks again |
| Activity's Undo of a trim of several songs, a tag edit or an album's pictures | no (the pictures: before the next one, when this window writes) | after the current song or picture; what was put back stays back | Undo again takes the rest |
| Tag, cover and rename writes, approvals, database backup and restore, final-frame repair, lossless repair, Full Auto undo, duplicate recycle, Duplicates write, Plex removal rescan, Activity's Undo of one change, reviewer reconcile | no: one step (Undo reverses a write) | no; an Undo on the automation server can be cancelled while it waits for its turn | — |

**A paused job of the window survives a restart.** A job that runs in the window keeps the exact
files, groups or folders a Pause left on disk, beside the library's database. At the next start
it shows paused at "N of M done" in the activity strip, and its Start asks **Continue from N of
M** or **Start over**. Cancel removes what it kept.

What a paused job kept is checked before it is offered:

- It belongs to this database file only. A database restored or copied in its place starts
  with nothing paused.
- One that can't be read, or that doesn't match what the job writes, is set aside (moved to a
  `set-aside` folder beside it). The window says which job, and that nothing was changed.
- When BeatNeat can't save where a job paused, the status line and the job's Continue say
  so: it can be continued only until you close the window.
- A job continued and then stopped before it could save its new place is set aside at the next
  start, with a notice, instead of starting again from the old place and doing work twice.

Full Auto keeps its paused work on disk, in this window or, when it runs on the server, in the
server's paused run. Its Continue asks for a new confirmation of the tracks left. A byte check
reads one group's files once: the largest groups measured take under a second from a local disk
and about 2 s over a network. The cover lookup is one album, asked of its providers at once
(under a second with six providers), and the checks before a write must be current when the write
starts, so none of the three is kept for later.

**The bulk tools** (repairing credits or release IDs, unifying artist names, the joint-credit and
agent-mismatch ids, removing duplicate copies) write in chunks of 64 files when they run as an
operation run. Pause and Cancel end them between two chunks. Their Undo reverses every chunk of
the run, newest first. Activity shows such a run as one row; open it to undo a single chunk
(**Undo this chunk…**) of a run that ended part-way.

**Every tool** (Folder artwork, Duplicate albums, Artist names, Release IDs, Format conversion,
reviewer decisions, Duplicates, the Albums view's cover write, Activity's Undo, the backup cleanup
preview) shows the same controls and appears in the activity strip while it works.
A control it cannot offer is off, and its tooltip says why.

The automation server's operation runs follow the same rules: **Pause** (`operations.runs.pause`),
**Continue** (`operations.runs.resume`) and **Cancel** (`operations.runs.cancel`), with the
counts, percentage and `eta_seconds` in each run's progress
([docs/automation.md](../automation.md)). A run continued after an older version recorded no time
measures its own pace and shows its estimate once a few batches have completed. No estimate is
ever shorter than what is left at the fastest pace seen.

## Colours, states and the Legend

Each colour has one meaning, in both themes:

- **Amber** marks only the controls and summaries that change files: Apply, Undo, Restore, Embed,
  the Apply stage and the write confirmation. A screen with no amber cannot change anything on
  disk. Warnings, states and charts are never amber.
- **Indigo** marks the next action, the current place, the selection, keyboard focus and a
  decision waiting for you.
- **Green** means written and verified; **red** means stopped, an error, or a move to the Recycle
  Bin; **grey** is everything at rest.

A state badge always shows its word after a small glyph; a solid badge is settled, an outlined one
pending: ○ Not started, ● Read, ∅ No match, ↻ Retryable and ? Unresolved are grey, and so is
✓ Up to date (solid: identified, and its tags already match, so nothing needs to change); → Ready
(solid) and ✓ Approved (outlined) are indigo, because Approved means you decided and nothing is
written yet; ✓ Applied is green; ↻ Undone (solid: a written change was undone) is grey; ! Blocked (outlined) and ✕ Failed (solid) are red. The read-only
chip in the top bar is grey with a padlock: it states a fact, not a warning.

Library rows are neutral: its **State** column carries each track's badge (a running step shows
its words, such as "Fingerprinting…", in a grey pill). Help's **What each state badge means**
lists every state word with its meaning, generated from the same state map as the badges. Review
rows keep their confidence tones:

| Where | Tone | Meaning |
|---|---|---|
| Review | Green | Confidence of at least 80 %. |
| Review | Grey | Confidence from 55 % through 79 %. |
| Review | Red | Confidence below 55 %. |
| Review | None | No confidence score exists. |

Rules are named by what they do and by their Settings label, never by an internal code: a
rule-conflict line in Review's evidence reads, for example, "Rules “Song only on a foreign
edition”, “Longer take” and “Ruled edition with another recording” disagreed".

The numeric **Confidence** column in Review stays visible and authoritative. Hovering any cell in
the Library or Review track list shows that cell's complete text, including text the column
width truncates; hovering never changes the selection.

## The pipeline steps

The workflow runs **Scan → Fingerprint → Identify → Review proposals → Apply approved changes →
Applied**. Library shows the progress as one line of counts in its header (see [Add folders and
scan](scanning-and-the-library.md#add-folders-and-scan)), and Home shows what waits for you under
**Your decisions**.

- Review (0.8.58) has no band of steps: its title row's state segment (**To decide**,
  **Approved**, **Applied**, **Kept**, **Skipped**) and its progress line ("37 of 214 decided")
  say where you are, **Identify more…** opens the tracks ready to identify, and the amber bar at
  the bottom applies the approved changes (see [Review and apply](review-and-apply.md#the-review-queue)).
- Library's **Applied** count opens Review at the **Applied** state.
- The **To review** count includes only current rows that still need a metadata, filename/path
  or missing-artwork decision. Historical low-level `required` flags and already-current no-op
  candidates do not inflate it.

## Help (F1 or ?)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/help-panel-midnight.png">
  <img src="../images/help-panel-daylight.png" alt="Review with the Help panel open on the right: the answer in one sentence, three things to know, Review's keys and the Do next cards." width="900">
</picture>

<sub>Help beside Review: the answer first, then the page's keys and what to do next.</sub>

Help opens in a panel beside the current workspace and pushes it aside, so it never covers what it
explains. Open Help with:

| How | What opens |
|---|---|
| `F1`, anywhere | The topic of the focused control (for example **Audio integrity check** from **Check audio integrity**), a setting's explanation for a Settings control, else the current workspace's topic. |
| `?`, outside a text field | The same. In a text field `?` types a question mark. |
| **Help** in the top bar | The current workspace's topic; pressed again, it closes Help. |
| The round **i** button beside a setting, then **Open in Help** | That setting's explanation (see [How settings work](settings.md#how-settings-work)). |
| **More about this tool** on a tool's page | The tool's topic. |

Help starts with directions. The explanation, shortcuts and related pages follow.

### A topic

Each topic shows **Where to find it**, **What it changes** and **How to undo it**.
For example, open **Library > More > Find and identify > Full Auto Process**.
If the page only shows information, there is nothing to take back. Check the preview
before confirming a change. Some actions have no Undo.

The answer and three things to know follow the directions. The **Settings** card
stays at the bottom when there are related settings.

Then:

- **Keys on this page** shows each shortcut beside the action it performs. A short window shows
  six shortcuts with **Show all** for the rest. **Keys everywhere** adds `F1`, `Ctrl+F1`, `?`,
  `Esc`, `Ctrl+1` to `Ctrl+9`, `Ctrl+K` (find a tool), and Back and Forward (`Alt+Left` and
  `Alt+Right`; `Cmd+[` and `Cmd+]` on a Mac).
- **Do next** and **Understand**: cards for the related topics, each with one line; a card opens
  its topic in Help.
- **Settings for this page** shows the saved values by group. Choose a row for its explanation,
  then **Go to this setting** to change it. Saving Settings refreshes the values in Help.
  Private details such as folders, server addresses and account names show only **Set** or
  **Not set**.
- **Words used here**: glossary links into the full guide.
- **Still unsure?**: **Ask the Assistant** or **Take the tour**. The Help, overview, Library and
  Settings topics also offer **Set up BeatNeat** (see [First-run setup](#first-run-setup)).

### A setting

A setting's explanation starts with its answer and a box of three values:

| Value | What it says |
|---|---|
| **Now** | The value saved now. |
| **Default** | Today's default. |
| **Profile** | Your starting profile's value ("Same as Recommended"), **This computer only** for a machine-local setting, or **Profiles never set it**. |

**Go to this setting** opens it in Settings. Below the box:

- **Choices**: each choice and its effect. The value now has a filled dot and the word **Now**.
- **When to change it**.
- **Never changes**: what the setting can never weaken.
- **Works with**: the settings it works with, each with its value now.
- Folds for **What it decides**, **Why this default** and the **Example**.
- **For scripts**, folded away: the name scripts, the command line, the HTTP API and MCP use,
  with **Copy name for scripts**. The rest of the page never shows these names.

### Search

**Search** finds topics, settings and keys by their words, with the matched words marked:

- **All**, **Topics**, **Settings** and **Keys** pick a group. **All** shows three of each, with
  a link to the rest.
- **This page** limits the search to the page you are on. **Focused** (after `F1` on a control)
  limits it to that control's topic or setting.
- `Up` and `Down` move through the results; `Enter` opens one. A key opens the topic that lists
  it.

### Moving around

- While Help shows a page it opened for you, it follows the workspace you open. A page you chose
  (a card, a link or a search result) stays until you choose another.
- **Back** and **Forward** (`Alt+Left`, `Alt+Right`) move through the pages you opened.
- **More** holds **Take the tour again**, **Set up BeatNeat**, **What each state badge means**
  (the Legend) and **About BeatNeat** (the version and the license, the GNU General Public
  License, version 3 or later).
- `Esc` (or **Close**) closes Help and returns the focus to the control you were on.
- Help and [the Assistant](the-assistant.md) share the right side of the window: opening one
  closes the other. **Ask the Assistant** opens it in Help's place with the question started as
  "About *topic*: ". Nothing is sent until you press **Send**.

### Help's width

Drag Help's left edge to make it wider or narrower, from 360 to 560 pixels. With the edge
focused, `Left` and `Right` move it; a double-click or `Home` puts it back to 400.

- A narrow window gives the workspace room first: at the narrowest window (1,080 pixels) Help
  is 360 pixels wide.
- The width is remembered on this computer. It is interface state, like the table column
  widths, not a setting: settings profiles do not carry it.
- Help keeps one column, so it fits the narrowest window and the Large text size.

### Open the full guide

**Open the full guide** stays at the bottom of Help under every page, the search included. It
opens the **Documentation** workspace at the matching place:

| What Help shows | Where the full guide opens |
|---|---|
| A topic, or the settings that govern it | The topic's section |
| A setting's explanation | That setting's own entry in **Settings in detail** |
| Search results | The highlighted result: its section, or the setting's own entry |
| Help's own topics (Help and the tour, the state badges) | The start of the guide, **Overview** |

The button's tooltip names the place. `Tab` reaches the button after the page's own links.

`Ctrl+F1` does the same from anywhere in the window. With Help closed, it opens the full guide at
what `F1` would show. In the full guide itself, it leaves the guide where you are.

Figures in the full guide fit the reading column. Choose **Open full size** beside a caption to
inspect the figure in a separate window. Use the **Zoom** menu to pick a percentage or fit the
whole figure in the window. Press `Esc` to return to the guide.

## The guided tour

Setup and Home offer a short tour with up to six stops. It ends on Home. For all the stops,
choose **Take the tour again** in Help.

The full tour points at the main menu, Home, its queues,
Library, Approve in Review, Review's filters rail and bulk bar, Review's apply bar and its
confirmation, the completion messages, Undo in Activity, Analytics, the Settings search, the
Settings groups, the profile card's changes from the profile, the Settings save bar, Help and the
Assistant. Each stop rings its control in
the accent colour and shows "Step n of N", a title and a sentence or two beside it, with
**Back**, **Next** (**Finish** on the last stop) and **Skip tour** (or `Esc`). The tour opens
the workspace or tab that holds each control; nothing is dimmed and the rest of the window
stays usable. A stop whose control is not on screen is skipped.

- At the completion messages, an example message appears in the bottom-right corner ("Example: 3
  changes applied"). Its **View** and **Undo…** are shown but disabled: the example changes and
  undoes nothing, and it disappears when you move to another stop or close the tour.
- At Review's bulk bar, an example bar says "Example: 3 selected". Its buttons are shown but
  disabled, and it goes when the stop ends.

- It starts from the end of the [first-run setup](#first-run-setup), from Help > **Take the tour
  again** and from **Take the tour** at the top of Home.
- It remembers where you stopped. **Take the tour again** then asks **Resume the tour?** with
  **Resume**, **Start over** and **Not now**; the next start of BeatNeat asks the same until the
  tour is finished or you choose **Don't show again** (Help still offers it).
- Its progress is interface state of this installation (stored in the application database, like
  the table column widths), not a setting: settings profiles do not carry it.

## First-run setup

On a new installation a setup of six steps opens by itself at the first start. What you already
answered in the installer is filled in. Every step is optional, explained, and needs no command
line:

1. **Welcome**: what BeatNeat does, and that nothing changes until you approve and apply.
2. **Music folders**: **Add folder** for each folder that holds music, and **Include subfolders**.
   Folders already added are listed; Library manages them.
3. In **Identification**, use **Get Chromaprint** on Windows or **Choose fpcalc…** for an
   [existing copy](fingerprinting.md#install-fpcalc). **Allow online lookups** initially selects
   AcoustID and MusicBrainz on a fresh setup. You can change either choice. If prompted, enter
   an [application key](providers-and-accounts.md#acoustid). Choose **Connect account…** to
   approve fingerprint lookups with your free AcoustID account. Choose **Review setup** to go
   straight to the summary, or **Plex and Assistant…** to visit the optional pages.
4. **Plex** (optional): **Use Plex**, the server address and the Plex token (stored in Windows
   Credential Manager). **Test & Discover** in **Settings > Plex and media servers** then chooses the music
   library and matches its folders.
5. **Assistant** (optional): where the AI of the [Assistant](the-assistant.md) runs.
   - **On this computer**: BeatNeat looks for Ollama and LM Studio on this computer and lists
     their models. BeatNeat checks Ollama's list and each model's details, skipping models that
     run remotely or whose details it can't read. **Look again** refreshes the list.
   - **A cloud service**: choose Claude, OpenAI, Grok or Gemini and paste a key. The step shows
     what may be sent to that service.
   - **Test** asks one fixed question that holds nothing about your music. For a cloud service,
     **Confirm and test** also confirms what may be sent.
   - **Skip this step** changes nothing. You can do it later in **Settings > AI providers**.
6. **Summary** shows the choices to save. Check the suggested **Recovery folder for Undo copies**
   or enter a different folder outside your music. You can leave it blank to choose later.
   Adding a folder selects **Scan the music folders now**. Clear it to scan later.
   **Finish** saves. **Finish and take the tour** also starts the [tour](#the-guided-tour).

Setup never changes a music file. Finishing saves the settings through the same validated path as
the Settings **Save**, stores a key or token in Windows Credential Manager (never in the settings)
and remembers the folders; a scan starts only when you chose it, and scanning only reads.
**Close** discards unfinished choices. Downloaded tools stay on the computer. **Connect account…**
saves online permission and any application key you typed immediately, even if you cancel the
browser step. Approval saves your user key. Only **Finish** saves the folders and tool path.

The guide saves Assistant settings first, then the key, then your privacy choice. If a step
fails, the summary stays open and tells you what was saved. If the privacy choice lasts only for
this session, try saving again once the window has write access.

Help > **Set up BeatNeat** and **Settings > Library and scanning > Folders and scanning > Open setup guide**
open the setup again on an existing installation.

The guide waits for a window with write access outside Safe Mode. It opens by itself only in a
new library and only until you finish or close it once. Closing the guide cancels any running
Assistant test and clears your typed key.

## In-app documentation and hover help

Every user-operable control has concise hover help. Small book icons beside workspace titles, the
pipeline next action and relevant settings open the matching in-app documentation section.

The **Documentation** workspace covers the safety model, Library and scan scope, fingerprinting, the
audio integrity check and truncated-frame repair, providers and cache, Review, Plex, Deep Research,
Apply / artwork / Undo, duplicate evidence, Activity, **How it works: business logic and settings**,
Settings and accessibility, portable profiles, and maintenance.

The **Contents** tree groups sections by chapter and shows the headings of the section you are
reading. Click a chapter to expand it, or use Up and Down to move, Left and Right to close and open
branches, and Enter to jump to an entry. **Search the guide** (Ctrl+F) filters the tree by chapter,
section or heading name, and Enter opens the page whose name fits best. Clearing the search
restores your expanded chapters. Point at any entry to read its full title.

- **Where to go from here** at the end of a section groups related pages and opens glossary
  entries for terms used there. Previous and Next follow the chapter order in Contents.
- **Hide contents** gives the full guide more room. **Documentation width** under **Settings > Appearance > Appearance** controls the prose. Automatic keeps lines to about 90 characters even in a wide window. Comfortable, Wide, and Full window let you choose the measure
  yourself. Tables, code examples and diagrams use the available reading pane.
  The guide keeps your reading position and selected text as it fits the new width.
- **How it works** is the technical section. Its contents entries jump to each topic: pipeline,
  identification and Deep Research, original release policy, Full Auto decisions, write transaction,
  artwork, Plex, providers and rate limits, performance, the complete settings reference, and tuning
  opportunities. Its Markdown companion is [business-logic.md](../business-logic.md).
- **Settings in detail** follows it: every setting's informational, one heading per Settings group
  with a **Show** button over its settings (choosing the group in the Contents tree opens it too). It
  is the same text the round **i** button beside each setting opens.
- The guide opens on the part you asked for with the screen it shows complete and its scroll bar
  at about its full length; what lies further away is built as you scroll near it, before it
  comes into view (a long Settings group the same way), so nothing moves while you read.
- Diagrams and charts follow the Midnight or Daylight theme (and Follow Windows). Double-click one
  (or focus it and press Enter) to enlarge it.
- Under **Where to go from here**, choose a **Settings** row to open that control directly,
  even when it sits inside **Advanced**. The page's own group comes first. Each group lists
  the settings you see first in Settings, then the advanced ones.
- Both the guide and Help show up to five settings in full. For longer lists, you see four
  rows and **Show all**. If there are more than 20 settings, open the groups you need by
  their headings. Groups with just one or two settings stay open. **Show fewer** returns to
  the short list.

The contributor design specification lives under `docs/ui/`; it is not an application page.

## Right-click menus

Right-click a track in any list of tracks, or select it and press `Shift+F10` or the Menu key,
for one menu with every file and track action that list offers for the selection. The lists are
Library's tracks, Review's queue (and its Damaged files and Your decisions lists), the Albums view (its grid, its list and the tracks in its
details panel), Duplicates (the groups and each copy), Fingerprint look-alikes (each copy), a tool's
results in Tools (a file's row, or a duplicate group's copies), and Activity rows that name files. Right-clicking a track outside the selection selects
that track first. Right-clicking inside it keeps the selection. The keyboard menu uses the
selected songs wherever the pointer rests. With no songs selected, it uses the focused row.

Choose **Open in Tool** to see tools grouped as on the Tools page. Hover over it or press
the Right arrow. BeatNeat keeps the songs you selected when you opened the menu. In Albums,
it takes the songs of the selected albums. Check the scope before starting. For example,
**Full decode check** shows **Selected in Library (2)** and **Check 2 files** for two songs.
After a conversion or its Undo, Library keeps your ticks on the same songs as their rows
load again. A new copy starts unticked.
**Plex music sidecars** needs just one song. In Fingerprint look-alikes, copies outside your
selection are there to compare. You can mark only a selected song for removal.

**Files that changed by themselves** keeps your selection when a check pauses.
**Compare with backup copies** checks each selected song at the same name in its backup folders.
No restore starts from that comparison. Start a separate full comparison to preview a restore.

Tools that need a wider search stay outside this menu. **Artist names**, **Missing albums** and
**Duplicate albums** use an artist as a search hint. **Folder artwork** uses a folder as a hint
because albums can share a picture. Check the artist or folder before starting. Review any
proposed changes separately.

In Tracks, common actions such as Play, Identify, Edit tags, Rename and Undo stay on the first
menu. Look under **More** for other shortcuts. With no songs selected in Library or Review,
choose **Plex playlists** on the first menu to use the current filter as playlist rules.
After a restart, you can **Continue** or **Cancel** a paused server job without selecting
any songs. In Library, look under **More**. The job remembers its own songs.
You can also stop playback or show and hide Review's evidence without selecting a song.
These are the kinds of actions you may see across the menus.

| Group | What it holds |
|---|---|
| **Play and show** | Play (one track) or Stop, Open the containing folder (the tracks of one folder), Show in Library or Review, Copy the path |
| **Identify and research** | Identify, Research the album, Deep research, Fingerprint, Process to approval; in Review, Research again, Analyze the album group, Recheck the selected albums and the provider searches |
| **Review and tags** | Approve, Approve and apply now…, Approve with my values…, Keep as is, Undo the decision, Skip, Record a decision, Apply the change…, Full Auto Process, a tool row's other values, the duplicate copy to keep |
| **Covers** | Write a cover…, Find a better cover, Write the chosen cover…; in Albums, Use the album's main cover…, Choose a cover…, Find a stand-in image…, Folder artwork for this album… |
| **Files** | Rename the file… or Rename N files…, Move N files to the Recycle Bin…, Check the bytes match, Remove N copies…, Mark this copy to remove |
| **Plex** | Sync with Plex, Plex playlists, Plex music sidecars |
| **Audio checks** | Check audio integrity, Repair truncated frames…, Repair duration header…, Repair FLAC…, Repair MP4 containers…, Take audio from a backup copy… |
| **Undo** | The Undo Activity offers for the file (Undo the last change to this file… and Undo the last cover change to this file… when the last change was that file's, a row's Undo… or Revoke, Undo managed removal), Show in Activity |

A list offers actions for its selection. To compare whole folders or backup copies, use
Tools. A search for missing albums starts with the artist's name and covers their catalog.
Changes still need the same preview and confirmation as elsewhere in the app.

- **Read-only.** Library and Review can send Plex Sync to the verified local automation writer.
  Library can also send selected fingerprinting, identification, album research, Process to
  approval, and audio integrity checks to that writer. Review can research its selected
  proposals there. Library can use the same writer to edit tags and import tags from CSV.
  The desktop shows live progress for its server runs. Write actions keep
  their exact previews and confirmations. Review can approve one proposal, approve it with
  your values, or keep it unresolved through the same writer. Apply previews the current
  approved proposal or the checked group and sends the confirmed plan to that writer.
  **Undo the decision** can withdraw the exact approval for one track before it is written.
  **Record a decision** can save a standing decision on one track through the server.
  Review can also revoke one of that track's standing decisions.

  The exact receipt can go back through the writer for tag or artwork Undo while its backup
  is still available.
  Library and Review can rename the selected files through the same writer. The rename
  confirmation lists the exact new names, and Undo restores their original paths.
  A recoverable removal uses the same writer for its exact removal preview and confirmation.
  Activity can restore a removal made to the recovery folder through a separate preview.
  Audio leveling and BPM and key can plan the selected Library tracks and run their
  measurements and confirmed changes on the same writer.
  Plex playlists opens Build on the Playlists page, with a new recipe for the selected tracks. The
  playlist's preview,
  confirmed change and Undo use the same writer. Plex music sidecars checks one track's album
  or artist folder and writes its sidecar after one confirmation.
  **Write a cover** can preview, write and undo a selected JPEG or PNG file through the server.
  Take over writing to use a cover choice that was inspected and stored in the desktop.
  Take over writing for several decisions together or for a proposal with a cover chosen
  in this desktop. Other actions that need the desktop writer explain who is writing
  and what you can do. Playing, showing and copying stay available. Safe
  Mode still protects files.
- **No selection.** Library and Review keep their track actions visible with a tooltip to
  select a track. Review also lists its evidence and cover preview commands, including
  **Why this proposal**, **Copy as text**, and **View full resolution**.
- **One track.** An item that acts on one track (Play, Approve with my values…,
  Show in Activity) is disabled while several are selected.
- **Counts.** An item acting on several tracks says how many: "Identify 3 tracks", "Rename 3
  files…", "Move 3 files to the Recycle Bin…".

Outside Library, **Show in Library** lists exactly those tracks in Library, selected, so every
Library action for them is one right-click away; **Clear filters** shows every track again. In the
Albums view, **Show in Library** is the album's **Show tracks**. Library's own **Rename N files…**
renames exactly the Library's selection, even while Review has rows selected. Review's keys show
beside their items (A, U, S, C).

Every menu in the app, these and the **More** menus, the top bar's menus and the tools' menus,
highlights the item under the mouse and the item reached with the arrow keys in the accent colour,
in every theme.

## Theme, text size, row height and motion

Choose a theme in the top bar or in **Settings > Appearance > Appearance**.
The checkboxes in tables and lists follow that theme even when Windows uses another one.
Changing the app theme leaves your Windows settings alone.

| Setting | Default | What it does |
|---|---|---|
| **Theme** (`theme`) | Follow Windows | **Midnight** (dark), **Daylight** (light) or **Follow Windows**: Midnight while Windows is set to dark mode and Daylight while it is set to light mode (Windows Settings > Personalization > Colors > Choose your mode). With Follow Windows, switching Windows between light and dark changes the open window at once. The top bar's theme switch changes and saves the same setting. Follow Windows is the default of a new installation; an installation that saved its settings keeps its theme. Earlier versions offered **System** (the native Windows palette); a saved System choice now follows Windows. |
| **Text size** (`font_size`) | Medium | Five sizes: Small, Medium small, Medium, Medium large and Large (0.9 to 1.2 times the designed sizes). Every text style grows or shrinks with it: titles, headings, body text, labels, captions and file paths, and every table row. Saving a change updates the running application. |
| **Row height** (`table_row_height_mode`) | Standard | **Compact**, **Standard**, **Comfortable** or **Spacious** table and list rows: 24, 28, 32 or 36 pixels at Medium text. The Text size scales the chosen height, rounded up so text never clips, and no row is shorter than 24 pixels. For example, Large text with Spacious rows gives 44-pixel rows. Saving a change resizes every table at once. |
| **Sounds** (`notification_sounds`) | Only when something needs me | Choose **Off** to silence alerts while keeping messages and music. |
| **Windows notifications** (`windows_notifications`) | When a long job finishes in the background | A job of at least 30 seconds that finishes while the window is not active also sends a Windows notification; **Off** sends none. See [Windows notifications](#windows-notifications). |
| **Accessibility > Reduce non-essential motion** (`reduced_motion`) | Off | Takes effect when Settings are saved and at every start. Busy indicators stand still instead of moving, and menus, list popups, tooltips and tool boxes open at once instead of sliding or fading. Progress values and elapsed-time counters still update. The **Motion status** row says which applies. With it off, menus and tooltips follow Windows' own animation settings. |

Each Settings group scrolls, so every row keeps its full height at any window size and at every
Text size and Row height. Opening a setting from search, from a documentation link or from a
refused save opens its group (and its Advanced, when the setting is folded there) and scrolls it
into view, and `Tab` moves from each row's info button to its control and on to the next row.

## Working with a large library

The window stays usable while it reads a large library, because the heavy reads run in the
background:

- **The window opens at once.** The Review queue, the previous session's Undo, **Settings > Backups and recovery > Backups and Undo > Current backup usage**, the cache statistics and the transaction-recovery check load after the
  window is shown. Review says "Loading proposals…" until its rows arrive, and the three Undo
  actions stay unavailable until the previous session's Undo history is restored. A write recorded
  meanwhile keeps its own Undo.
- **Review refreshes in the background after an action.** After an Apply, an approval or a finished
  research batch, Review's count says "· refreshing…" until the refreshed proposals arrive; then
  Apply moves on to the next proposal as usual. If you select another proposal meanwhile, your
  choice is kept. After an Apply, an Undo, an approval or a removal only the changed files' rows
  are read again, so this takes a moment even with hundreds of thousands of proposals; the whole
  queue is read again about half a minute after your last change, without holding anything. After you save a naming,
  path or Duration setting, Review draws its rows again the same way, in the background.
  - Until the refreshed proposals are shown, **Approve**, **Approve and apply now**, **Keep as
    is**, **Approve with my values**, **Apply** (and the apply bar), **Bulk Apply**, **Move to the
    Recycle Bin**, **Embed artwork** and **Rename** of Apply rows wait and say "Review is refreshing after the last change", so nothing is ever decided
    or written from rows older than your last change.
  - A queued Apply, or a cover included in an Apply you confirmed, continues.
- **Visiting Review** reads the queue in the background too, and typing in Review's search box
  filters the loaded rows without reading the database. A filter, the state segment or a
  filter of the rail keeps the
  proposals you selected when they are still listed, and otherwise selects none (it never selects
  the first match for you); so do Library's search and filters. What each row shows (its texts, its state,
  the counts of the state segment, the filters rail, the navigation rail and **Approve All**) is
  worked out with the rows in the
  background, so the rows, a filter and a sort appear at once even with tens of thousands of
  proposals.
- **Selecting a proposal** moves the selection at once and shows its title, artist and place in the
  queue; its candidates, comparison, covers, reviewer decisions and Why this proposal follow as soon
  as they have been read in the background (the file's tags and cover are read from the share
  there). Clicking through rows quickly shows only the row you stopped on. Until the selected
  proposal is shown, **Approve**, **Keep as is**, **Approve with my values**, **Approve and apply
  now** and **Apply** wait; pressing `A` or `C` meanwhile acts once it is shown, and never on a row
  you chose afterwards.
- **The Library summary** (the pipeline counts in Library and on Home) is counted in
  the background and only again after the library or its proposals changed.
- **Activity opens at once** and fills its tables when they have been read (the recovery check reads
  the transaction history and checks each file that needs attention).
- **Backup reviews run in the background.** **Settings > Backups and recovery > Backups and Undo > Review eligible backups…** and
  **Clear all backups…** prepare their dry run in the background ("Reviewing eligible backups in the
  background…"); the confirmation then shows the exact plan, and a confirmed prune runs in the
  background too. Changing the backup directory while a review runs discards it ("review again").
- **Saving settings does not freeze the window.** The application style is applied again only when
  the theme or the text size changed, and Review is read again only when a setting its rows are made
  from changed (the featured-artist policy or join style, or whether reviewer decisions close
  research). Naming, filename-limit and duration settings only redraw the loaded rows.

**[User guide](../user-guide.md)** · Previous: [Quick start](../user-guide.md#quick-start) · Next: [Scanning and the library](scanning-and-the-library.md)
