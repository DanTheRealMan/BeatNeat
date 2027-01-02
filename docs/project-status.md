# Project status

This page covers BeatNeat 0.9.13,
[known limitations](project-status/known-limitations.md) and the work still planned.
For installation, see the [quick start](user-guide.md#quick-start). For updates, see
[Upgrading BeatNeat](beatneat-upgrade.md). For earlier versions, see the
[changelog](../CHANGELOG.md).

**What comes next?** See [the roadmap at a glance](#the-roadmap-at-a-glance).

Back to the [documentation index](README.md).

## Contents

- [Overview and status at a glance](#overview-and-status-at-a-glance)
  - [Changes in 0.9.13](#changes-in-0913)
  - [Changes in 0.9.12](#changes-in-0912)
  - [Changes in 0.9.11](#changes-in-0911)
  - [Changes in 0.9.10](#changes-in-0910)
  - [Changes in 0.9.9](#changes-in-099)
  - [Changes in 0.9.8](#changes-in-098)
  - [Changes in 0.9.7](#changes-in-097)
  - [Changes in 0.9.6](#changes-in-096)
  - [Changes in 0.9.5](#changes-in-095)
  - [Changes in 0.9.4](#changes-in-094)
  - [Changes in 0.9.3](#changes-in-093)
  - [Changes in 0.9.2](#changes-in-092)
  - [Changes in 0.9.1](#changes-in-091)
  - [Changes in 0.9.0](#changes-in-090)
  - [Changes in 0.8.69](#changes-in-0869)
  - [Changes in 0.8.68](#changes-in-0868)
  - [Changes in 0.8.67](#changes-in-0867)
- [Current capabilities](#current-capabilities)
  - [Guided installer](user-guide.md#install-with-the-guided-installer)
  - [Mood analysis and Review](user-guide/tools.md#mood)
  - [Files that changed by themselves](user-guide/tools.md#files-that-changed-by-themselves)
  - [Library and scanning](project-status/library-and-scanning.md)
  - [Formats, conversions and repairs](project-status/formats-conversions-and-repairs.md)
  - [Playback loudness and ReplayGain](user-guide/scanning-and-the-library.md#playback-loudness-tags)
  - [Identification](project-status/identification.md)
  - [Deep Research and the release engine](project-status/deep-research.md)
  - [Review and History](project-status/review-and-history.md)
  - [Full Auto, tranches and operation runs](project-status/full-auto-and-runs.md)
  - [The write path and recovery](project-status/the-write-path-and-recovery.md)
  - [Artwork](project-status/artwork.md)
  - [Duplicates](project-status/duplicates.md)
  - [Plex](project-status/plex.md)
  - [Navidrome, Kodi and other media servers](user-guide/media-servers.md)
  - [Library audits](project-status/library-audits.md)
  - [Settings, curation rules and profiles](project-status/settings-and-rules.md)
  - [Automation interfaces](project-status/automation-interfaces.md)
  - [Desktop](project-status/desktop.md)
  - [Database](project-status/database.md)
  - [Providers](project-status/providers.md)
  - [Packaging and CI](project-status/packaging-and-ci.md)
- [Security and transaction behavior](#security-and-transaction-behavior)
- [Known limitations and caveats](project-status/known-limitations.md)
- [Roadmap and backlog](#roadmap-and-backlog)
  - [The roadmap at a glance](#the-roadmap-at-a-glance)
  - [Approved and scheduled](#approved-and-scheduled)
    - [What comes next](#what-comes-next), in five steps
    - [Also approved](#also-approved)
    - [German, French and Spanish](#german-french-and-spanish)
  - [Deferred or prohibited without redesign](#deferred-or-prohibited-without-redesign)
  - [Released milestones](#released-milestones)
  - [Proposed and decided](#proposed-and-decided)
  - [Engineering backlog](#engineering-backlog)
- [Version history](#version-history)

## Overview and status at a glance

| Item | Current state |
|---|---|
| Latest release | [Available downloads](https://github.com/DanTheRealMan/beatneat/releases) |
| Current development version | `0.9.13` |
| Previous tag | `v0.9.11` |
| Platform | Windows desktop tested by hand. Linux and macOS have automated checks only. Python wheel and sdist distribution. |
| Windows installer | The per-user build is unsigned. Get Chromaprint during first run or in Settings. |
| Guided installer | [Review the installation](user-guide.md#install-with-the-guided-installer), choose external programs and AI apps, and manage add-ons, repairs, updates and rollback. |
| Python | 3.12 or newer. CI uses 3.12.10. |
| Schema head | `0213_duplicate_entries` (177 Alembic revisions) |
| Settings-profile schema | `mp3-cleaner-settings-profile-v119` |
| Deep Research resolver | `42-identification-fixes` |
| Integrity audit version | `media-structural-v9` |
| Automation operations | 688 catalog operations. HTTP, MCP and the terminal share the service and enforce each operation's access rules. Eligible jobs support operation runs. |
| SQLite | Minimum 3.37.2; the bundled pysqlite3 0.6.2 (SQLite 3.54.1) is the default library, Python's own `sqlite3` the self-tested fallback |
| Version history | [`CHANGELOG.md`](../CHANGELOG.md) |

| Scope | Areas |
|---|---|
| Core workflows | Scan, fingerprint, identify, research, review and apply changes. Check History, recover interrupted work, export results and share settings profiles. |
| Read-only views | Home's library health, Albums, Analytics, the Review hover card and Why this proposal |
| [Choosing covers](user-guide/review-and-apply.md#write-a-cover) | Albums and Write a cover use one chooser for album pictures, online results, saved covers, files and web addresses. Kept songs require individual selection. |
| [Help and the full guide](user-guide/the-desktop-app.md) | Grouped links to settings with saved values. Identifying details show only Set or Not set. |
| Audio origin audit | Measures signs of lossy origin, upsampling and sample-depth padding. Analytics reports current results. The detailed duplicate ranking uses audit evidence only when enabled. |
| Opt-in, write-capable | Full Auto (off by default, marked as a write action), tranche jobs, planned Full Auto and duplicates batches, duplicate removal (always recoverable), conversions and repairs, Free recovery space and Make the database smaller (each previewed and confirmed), Plex integration (fail-closed until configured) |
| Opt-in Assistant | Choose a local or cloud model. The [Assistant](user-guide/the-assistant.md#preview-file-changes) can offer Deep Research and preview approved tags, a saved cover, genre repair or approved duplicate swaps. You confirm writes in the desktop. |
| Opt-in Inbox | The writer checks each folder on its own schedule. Without permission it prepares proposals for Review. Only the desktop can grant permission or confirm the songs above the daily limit. Home links to waiting folders and Activity groups arrivals by run. |
| Opt-in Review in a browser | The automation API server serves Review to a browser on this computer, on its own loopback port: the queue, filters, Proposal, Why, decisions (Approve, Keep as is, Skip, Undo decision, up to 50 together) and the jobs, with one-time sign-in and no API token in the browser. Apply in the browser uses a separate opt-in setting and presents a fresh confirmation. |
| Opt-in Gemini research in Review | A one-time browser view for the selected proposal shows the grounded answer, sources and Google Search Suggestions. Only numeric usage is kept. |
| Experimental or limited | The Windows installer (unsigned), the speech-recognition add-on, representative and generated covers (reviewed pins only by default), the self-hosted MusicBrainz mirror, the Plex log fallback for database-backup health (inferred patterns), the playback bridge, Linux and macOS (tests run on Linux CI; the application is validated only on Windows) |
| Opt-in plugins | [Reviewed plugins](plugins.md) run in a sandbox and can offer proposals in Review. They cannot write media. |
| Not available | Scripts (planned), telemetry, cloud accounts |

**Library · Prepare** counts scanned, fingerprinted and identified tracks and those
ready for Review. **Review · Decide & Apply** shows how many decisions you have made.
Approval saves your choice. Apply shows what will change and asks for confirmation.

```mermaid
flowchart LR
  subgraph prepare["Library · Prepare"]
    scan["Scan"] --> fingerprint["Fingerprint"] --> identify["Identify"]
  end
  subgraph decide["Review · Decide & Apply"]
    review["Review"] --> apply["Apply"] --> applied["Applied"]
  end
  identify --> review
  identify -. "unresolved or risky" .-> deep["Deep Research"]
  deep --> review
  fullauto["Full Auto (opt-in)"] -. "approves proven proposals" .-> apply
  applied --> plex["Plex sync and check"]
  applied --> history["History and Undo"]
```

> [!IMPORTANT]
> A change to file contents takes and checks a backup first. **Full file backup** keeps the
> original for Undo. **Database history only** can release it after a verified write,
> keeping the old tags and covers to rebuild the exact file for Undo. Audio changes
> keep the whole original. A whole-library Rename
> has a separate copy choice. Undo of a move without a copy needs the unchanged song.
> See [backup retention and cleanup](user-guide/activity-undo-and-recovery.md#backup-retention-and-cleanup).

### Changes in 0.9.13

- **[Inbox folders](user-guide/review-and-apply.md#inbox-folders)** start in **Prepare only**.
  With permission for that folder, BeatNeat can tag and file new arrivals, set copies aside
  in recovery and add songs to a playlist. A comparison without an available preview stays
  read-only. Activity offers a preview of Undo for a song or a whole run. It names playlist
  entries at risk when a song leaves the library and identifies incomplete checks.
- [Tools](user-guide/tools.md#the-tool-list) groups the earlier 32 entries into 14 tools.
  The left menu groups pages in boxes. [Genre explorer](user-guide/genre-explorer.md)
  has its own tab beside Quality in Analytics.
- [Split an album](user-guide/tools.md#split-albums-into-songs) into songs using its cue
  sheet, see why a player lists an album twice or [reconnect a moved music folder](user-guide/scanning-and-the-library.md#when-the-music-folder-moved).
- [Before updating](../CHANGELOG.md#before-updating-and-known-limitations), check the
  [changes for scripts](changelog/interface-changes.md#0913). `library.intake.run` returns
  a run record with `run_id`, `status` and `result`.

- The guide follows the left menu and groups tool topics by task. Help shows the route,
  what can change and where to look for Undo. Earlier tool names remain searchable.

- Home and Review count proposals that still need a decision. Home shows remaining work,
  groups routine sends separately and lists the lossless and write counts by their charts.
- Full Auto reports writes, holds and failures in one result. Messages have space above
  the activity strip and the recorded run has its own Activity and Undo links.

- **Album cover choices in Review.** See the covers groups songs by picture for Library
  albums of up to 256 songs. The chooser saves standing decisions without approving tags
  or adding files to Apply. Existing decisions stay out unless you include a kept song.

In Library, folder browsing is independent of scan checkboxes. Track details show
the song before its path. Edit tags groups Song, Release and Credits and accepts the
full release date.

The directory lists 884 settings. Settings profile v119 adds the main menu choice
and seven shared Inbox choices. Folder paths and permissions stay local.
Compare can confirm one pair or keep all matches. When the new song needs the
same file name, BeatNeat checks the old copy in recovery before using the name.
The automation service can
[add songs to a playlist](user-guide/plex.md#the-playlists-page).
`0210_inbox` keeps arrivals and permissions. `0212_playlist_additions` keeps playlist receipts.
The schema has 177 revisions. `0209_moved_music_folders` records folder moves.
`0213_duplicate_entries` keeps each decision about duplicate copies together, including after a
folder move and its Undo. The automation catalog has 688 operations.

- Sound workshop, Research and Duplicates have direct links to their separate tasks.
  Switching tasks keeps each form and reuses counts while the library stays the same.
  After a scan the desktop can [read remaining covers](user-guide/tools.md#read-cover-facts)
  when idle. A paused read waits for Continue.

- [Tools](user-guide/tools.md#the-tool-list) opens with four groups. **Show findings** opens a
  card above them. **Need you** and Home count the same results. Older names still work in search.

### Changes in 0.9.12

- [Worker processes](user-guide/tools.md#worker-processes-and-the-network-shares-reads) close
  after five idle minutes. Hidden search fields release their suggestion lists, and cover
  caches limit both the number and the size of the pictures they keep.
- A playlist can also fill a playlist [in JRiver](user-guide/plex.md#a-playlist-as-a-file-or-in-another-program).
  BeatNeat can [renew a copy every night](user-guide/plex.md#renew-a-copy-every-night) in Kodi,
  Navidrome and JRiver, once you choose it for that copy.
- [Format conversion](user-guide/review-and-apply.md#format-conversion) and the Sound workshop keep
  chapter marks, and a cut moves them with the music. A song whose marks can't be read isn't cut.
- [Repair files](user-guide/tools.md#repair-files) finds songs that are hidden from Windows Explorer,
  also on a network drive, and shows them again, with Undo.
- A saved setting that this version can't read no longer stops the start. The next start also
  settles what a stopped change left in [hidden folders](user-guide/activity-undo-and-recovery.md#interrupted-writes).
- After a stopped write that renamed a song, its proposal and later decision follow the song.
- A refused Undo names each song that stops it and why. Undo of Convert lossless brings the
  original back also when another program renamed or deleted the FLAC.
- Names with accents or ß count as one name in every spelling, and a tempo rule can count half
  and double tempo too.

Three migrations bring the schema to `0206_plex_field_locks` (173 revisions).

### Changes in 0.9.11

- Once you agree to close BeatNeat, waiting changes in Sound workshop, Playlists and
  Settings stay on hold. Write confirmations and automatic Plex sync also wait.
- A scan checks for unfinished updates to the library records for tags and covers first.
  BeatNeat checks the file against its saved record before counting the change as its own.
  If a save is still in progress, the save checks the song again and updates its library
  record. A scan still records different bytes as an outside change.
  The scan checks all matching pending entries in batches, checks for cancellation
  between songs and logs recovery errors so the scan can continue.
- [Planned runs](user-guide/full-auto.md) can stop on the first failed file, skip isolated
  failures or pause after a chosen number across batches. Existing batch choices stay in place.

- Plex repeat removal and Navidrome file recipes accept more than 500 entries. JRiver
  playlist repair saves long plans in parts and verifies the full order for Undo.
- [Playlists](user-guide/plex.md#the-playlists-page) is one page for playlists in Plex and for
  playlist files. It removes repeats, shuffles and keeps songs by one artist apart, with a picture
  of the order before and after, and Undo. History can restore a file replaced by an export.
  For long Plex playlists, an interrupted Undo remembers which repeats were missing when it began.
- A playlist goes [into a file](user-guide/plex.md#a-playlist-as-a-file-or-in-another-program)
  (M3U8, M3U, PLS, XSPF or CSV) or to Kodi and Navidrome.
- [Sound workshop](user-guide/tools.md#sound-workshop) changes how songs sound, or saves them in
  another format, in steps that you choose. It checks each song first, and it has recipes and Undo.
- [Format conversion](user-guide/review-and-apply.md#format-conversion) takes chapters, with
  their pictures, and more tags along to every format that can hold them. A cut moves the chapters.
- A playlist that another program saved meanwhile no longer keeps a change open for good.
- Arrange reads long playlists in pages. PLS and XSPF files with local paths can be saved
  in a new order as M3U8. The originals stay unchanged.
- Undo protects a later playlist order from an earlier rename. For a restored copy in Plex,
  Undo leaves tags alone if taking them back would also remove the copy's own tags.
- Quiet mode checks for glitches without waiting on its own read. Sound workshop checks backup
  space before confirmation and can verify peaks between samples when limiting the volume.
- Home and Playlists show unfinished Plex changes. Exports and copies name
  unavailable files before the person chooses whether to keep their paths.
- [Prepare and show me](user-guide/plex.md#sync-modes-and-blank-values) compares songs
  BeatNeat changed and waits for approval in Sync to Plex, including after a restart.
- Six [Settings overviews](user-guide/settings.md#how-settings-work) connect album, Plex,
  playlist, schedule, privacy and pause choices to their original controls.
- [Try rules](user-guide/settings.md#try-rules) compares saved and draft choices on up to 24
  selected songs, including which copies would rank first in one duplicate group.
- Pinned settings and the profile comparison open the original editors. Writes links to backup,
  cleanup and content choices and previews the safety settings of a profile.
- [Trust tags by folder](user-guide/scanning-and-the-library.md#trust-tags-by-folder) keeps
  folder rules on this computer. Extra tracks suggested for a cover start unticked.
- Database history supports Undo for tag and cover edits across tools. Frame repairs keep
  the original file.
- **Open in Tool** offers 25 tools for selected songs. **Files that changed by themselves**
  keeps the selection through Continue and export. **Compare with backup copies** checks
  the matching names directly. Start a full comparison to investigate moves or preview a restore.
- Full Auto protects previously reviewed tags by default. If recovery space runs out,
  it can pause, preview cleanup or check a second folder before using it.

Three migrations bring the schema to `0206_plex_field_locks` (173 revisions).

Compare workloads previews Quiet, Balanced and Fast alongside the current limits.
Preview a batch compares six tools using recorded times when available. Conversion,
Audio leveling and Mood offer a separate first group of 50 before Apply. Fingerprints
and Full decode keep their selected scope.
Diagnostics log size is adjustable. A read-only preview leaves out names, paths and settings.
The paid service comparison includes an optional shared monthly limit. AudD keeps
its cumulative limit and still asks for each excerpt.
The Tools directory has six groups. Review filters fold independently. Library and Review
offer keyboard suggestions, and a playlist can use a second sort field. The nine manual tool
defaults cover the Plex comparison, research follow-up, folder depth, four repair checks,
listening time and new playlist order.
There are 653 operations and 875 settings. Settings profile v118 adds Sound workshop choices,
the diagnostic file size, cover scope and selection, the reason to replace a cover, write
confirmations, what Full Auto does with reviewed tags and what to do when recovery copies
no longer fit. Only a preview naming the checked second folder can use it.
It also carries the failed-file limit for planned runs and how to handle outside edits.
The shared spending limit and second recovery folder stay on this computer.

### Changes in 0.9.10

- **Open in Tool** carries selected songs from Library into Full decode check.
  The check reports each song separately and lists any files it could not check.

- [Kodi Clean](user-guide/media-servers.md#kodis-clean) waits when an old name matches
  a move in BeatNeat's history or a similar filename in the same folder.

- Select songs across Library pages. Apply checks the selection once. Activity can undo the
  whole run, including approved covers, with either backup setting. If a file changed,
  check the listed files and retry the parts that still need Undo.
- Sync to Plex counts verified matches. After restoring duplicates, check Activity for
  playlist entries or play counts still waiting for Plex.
- Ten audio tools have a redesigned page.
  [Repair files](user-guide/tools.md#repair-files) and
  [Integrity check](user-guide/tools.md#integrity-check) take the place of six older ones.
  Integrity check names the matching repairs and opens those songs in Repair files.
  Songs with a broken MP3 ending wait for your choice.
- [Mood](user-guide/tools.md#mood) shows your songs as a list or on a map, and fills empty mood tags
  for many songs with one Undo. The list and map count the same suggestions.
- [BPM and key](user-guide/tools.md#tempo-and-initial-key-estimates) leaves the key blank when its only reading
  lasts less than ten seconds.
- [Format conversion](user-guide/review-and-apply.md#format-conversion) says in one sentence what it
  will do, and names what each file loses. It checks the new audio against each speaker of
  the original. [Audio leveling](user-guide/tools.md#audio-leveling) checks peaks between
  samples through the end of each song and measures the finished audio again.
- [Compare with backup copies](user-guide/tools.md#compare-with-backup-copies) answers first whether
  music is missing. A restore from the recovery folder has
  [its own Undo](user-guide/tools.md#undo-a-restore).
- [Duplicates](user-guide/duplicates.md#the-duplicates-workspace) says for each copy why it stays or
  goes, and shows what decided.
- A whole copy no longer goes by itself for a damaged one, or for one that nobody analysed.
- Your own pick of an artist's name comes first everywhere.
- [Folder artwork and tag repairs](user-guide/tools.md) take the full selection in one
  question. The tool can undo the completed parts together with full file backups.
  Mixed covers keeps ticks across pages. Repair truncated frames can pause and cancel
  when a server does the work.

Three migrations bring the schema to `0203_proven_flac_decodes` (170 revisions).
There are 630 operations and 848 settings. Settings profile v117 adds
[Ask Deezer](user-guide/providers-and-accounts.md), on by default, and
[Sounds](user-guide/the-desktop-app.md#windows-notifications), set to alert only when needed.

### Changes in 0.9.9

- [Tools](user-guide/tools.md#the-tool-list) is one list with what needs you first. Most tools have
  [a new page](user-guide/tools.md#the-new-tool-page): check, tick what you want, and confirm once
  with every change in view.
- Checks name the files they couldn't read. A tool, Home and the
  [Library check-up](user-guide/tools.md#library-check-up) say that all is right only after a check
  of the whole library.
- [Artist names](user-guide/plex.md#one-spelling-per-artist) updates your local playlists, and
  Kodi's, when it renames or moves songs. Undo puts the former lines back.
- [Media servers](user-guide/media-servers.md#the-media-servers-tool) brings all servers, Kodi and
  JRiver into one tool. [Sync to Plex](user-guide/tools.md#sync-to-plex) shows each value before and
  after, and you choose the tracks. Activity lists each change in these programs.
- [Duplicates](user-guide/duplicates.md#files-made-from-a-lossy-file) counts a FLAC that BeatNeat
  made from a lossy file as that file. A lossless copy never goes for a lossy one without your choice.
- A conversion or leveling that a lost drive or a full disk stops
  [is settled](user-guide/activity-undo-and-recovery.md#interrupted-writes) by the next start or by
  Undo, or names the copy to look for.

One migration brings the schema to `0201_conversion_settled_later` (168 revisions).
There are 616 operations and 846 settings. Settings profile v116 adds
[Change older MP3 tags for the list](user-guide/review-and-apply.md#change-older-mp3-tags-for-the-list),
off by default.

### Changes in 0.9.8

- [Fill missing orchestra and soloists](user-guide/review-and-apply.md#fill-missing-orchestra-and-soloists)
  adds them from the approved recording's MusicBrainz credits. Both start off. Soloists
  come with their instrument or voice and only on classical recordings.
- [Artist names in your own alphabet](user-guide/review-and-apply.md#artist-names-in-your-own-alphabet),
  off at first, writes an artist's main MusicBrainz name in your language. Your own
  spellings come first, and Undo restores the originals.
- For albums no database knows, [paste a track list](user-guide/scanning-and-the-library.md#paste-a-track-list)
  or [copy album details](user-guide/scanning-and-the-library.md#copy-album-details) to other
  songs. Every pair and value shows in a preview first.
- [Rename whole library](user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
  moves albums that share a playlist. Each album changes only its own lines, and so does
  its Undo.
- Tools open in a read-only window and [ask at the click](user-guide/automation-server.md#when-an-action-needs-writing)
  that writes. Sync to Plex compares only your selection.

Three migrations bring the schema to `0199_cover_facts_matroska_reread` (167 revisions).
There are 616 operations and 845 settings. Settings profile v115 adds the orchestra,
soloist and alphabet choices.

### Changes in 0.9.7

- When Plex wasn't updated for a song, the banner [says why](user-guide/plex.md#when-a-file-still-needs-you)
  and offers only steps that can work. For an artist Plex keeps, choose Open in Review
  or **Keep Plex's artist**, which you can undo.
- In a read-only window, a click that needs writing says which program writes and
  [asks to switch](user-guide/automation-server.md#when-an-action-needs-writing). Then the
  action continues with what you clicked. You can also give writing back to the server.
- [Rule-based playlists](user-guide/plex.md#rule-based-plex-playlists) read BPM, key and
  mood tags in the background, once, at low priority. Preview works before Save.
- The last count of the recovery folder is kept, so the first preview after a restart
  no longer waits for it. Undo moves back a cover that a Rename moved.

No migration: the schema stays at `0197_decode_generation` (165 revisions).
There are 612 operations and 840 settings. Settings profile v113 is unchanged.

### Changes in 0.9.6

- [Rename whole library…](user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
  previews every saved Library folder. Check the paths and copy choices, then confirm
  once. You can pause or cancel between albums and undo a finished album in Activity.
  Without a copy, Undo needs the unchanged file at its new name.
- In [Recovery attention](user-guide/activity-undo-and-recovery.md#recovery-attention),
  check each file of a stopped album move or Undo. **Leave these files as they are**
  permanently closes that entry without changing any files.
- [Fill missing conductor](user-guide/review-and-apply.md#fill-missing-conductor)
  can add one name from the approved recording’s MusicBrainz credits. Existing names
  stay in place. Confirm any research separately, then preview the tag changes.
- Newer checks and saved startup choices survive a clock change. If you approved a filter
  in [Files that changed by themselves](user-guide/tools.md#files-that-changed-by-themselves)
  before updating, preview it again and confirm the count. Completed work stays saved.

Five migrations bring the database to `0197_decode_generation` (165 revisions).
There are 609 operations and 840 settings. Settings profile v113 adds
`fill_missing_conductor`, off by default. Older profiles keep your local choice.

### Changes in 0.9.5

- [Save each song artist separately](user-guide/review-and-apply.md#save-each-song-artist-separately)
  adds a list for players that read individual names. The usual Artist tag stays readable.
  The setting starts off. You can [fill missing lists](user-guide/scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
  from saved research.
- [Full Auto](user-guide/full-auto.md#how-full-auto-chooses-an-album-folder) explains
  which songs agree on the folder name and which need Review. Use Rename to update
  the year or edition of a folder already holding the album.
- Check [how the cover moves](user-guide/full-auto.md#moving-other-files-with-an-album)
  before confirming an album move. If another cover blocks it, Full Auto can still
  write tags in place.

Settings profiles use v112. An older profile keeps your local artist list setting.
The database version stays the same.

### Changes in 0.9.4

- [Fill missing disc titles and sort names](user-guide/scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
  uses saved release details. [Apply](user-guide/review-and-apply.md#what-apply-writes)
  also shows which old values would go when an artist, album or disc changes.
- [Repair garbled letters](user-guide/review-and-apply.md#fix-garbled-letters) in Review.
  Choose each field after checking its suggested spelling.
- [Copy local lyrics](user-guide/review-and-apply.md#copy-local-lyrics) between one song
  and a matching `.lrc` or `.txt` file. If you edit a BeatNeat export after a Rename,
  Undo returns the song and leaves your edited file in place.
- [Include the edition or release type](user-guide/review-and-apply.md#your-own-pattern)
  in an album folder name. Give two editions different album titles to keep them apart.
- An empty file comparison offers to add a music folder. Playlists links to Plex setup.
  BeatNeat checks for a newer library before it opens the database for writing.

The four new tag settings start off. Settings profiles use v111. The database gains
one migration for lyric exports. To return to 0.9.3, keep the verified database backup
from before the update. See [Going back](beatneat-upgrade.md#going-back).

### Changes in 0.9.3

- If you deleted a Plex playlist by hand after a change stopped halfway, you can now close
  that change and work on other playlists again.
- [Make a new Plex playlist from an M3U or M3U8 file](user-guide/plex.md#make-a-plex-playlist-from-an-m3u-file).
  Preview the order and the songs Plex could not match before you confirm.
- [Check for files that changed by themselves](user-guide/tools.md#files-that-changed-by-themselves).
  A comparison can find a change even when the size and date stayed the same.
- Rename and Undo show the old and new names side by side. Long paths and notes have more room.

### Changes in 0.9.2

- **[More parts for file and folder names](user-guide/review-and-apply.md#one-album-one-folder):** the album's year, the genre, the
  artist's first letter, and the track or disc number alone. All songs of an album stay in one folder.
- **[An album's other files move along](user-guide/review-and-apply.md#scans-logs-and-playlists):** scans,
  logs, cue sheets and playlists follow the album, only from a folder that is clearly its own.
- **Safer restores and Undo.** On a drive that can't prove which file has a name, BeatNeat keeps the last
  original and says where it is.
- **Removing a date, genre, track or disc number** in Review really removes it, always asks first and
  keeps the original.
- **Play from the Claude app.** BeatNeat has its own entry there.
- **Plex** shows BeatNeat under its own name, and BeatNeat stays within the request limit that Plex has
  announced.
- **The beta label is gone.** Linux and macOS still have automated checks only.

### Changes in 0.9.1

- **[Trim song starts and ends](user-guide/tools.md#trim-song-starts-and-ends)** finds long silence, and
  pieces of another song on radio recordings. You see and hear each cut, and every trim has Undo.
- **[Safer repairs](data-safety/audio-repairs-and-conversions.md#one-repair-from-start-to-undo).** A crash,
  a lost network drive or a second program no longer leaves a song in the recovery folder only.
- **MP3 stream repairs** handle damaged VBRI headers, broken first frames and gaps of zero bytes.
- **Genre explorer.** Mood & tempo, Owned & played, the key wheel and the fingerprints show the analysis of
  what you select.
- **Full Auto** leaves a song for Review when moving it could break a cue sheet, or when files beside it
  changed since the preview.

<details>
<summary>Changes in 0.9.0 and in 0.8.69 to 0.8.67</summary>

### Changes in 0.9.0

- **First public release, marked beta.** The source, the [guide website](testing-ci-release.md#release-process)
  and the unsigned Windows installer are public on GitHub.
- **Related settings in Help** show each setting's current value and open its control.
  Private values such as server addresses show only **Set** or **Not set**.
- **Update checks** find 0.9.0 with either choice of **Update releases**, because it is a
  final GitHub release.

### Changes in 0.8.69

- [Review warns about changes in Jellyfin and Emby](user-guide/media-servers.md#before-a-song-moves-or-its-tags-change).
  Full Auto leaves affected songs for you by default.
- [Connect your AcoustID account](user-guide/providers-and-accounts.md#acoustid) during
  setup, in Settings or from the terminal. The HTTP API and MCP also support browser approval.
  The application key resource starts empty. Builds that include a valid key can skip
  registration. A stored application reference takes precedence.
- [Get Chromaprint](user-guide/fingerprinting.md#install-fpcalc) during first run or in Settings
  on Windows. **Get FFmpeg** in Settings offers the same checks for the optional audio tool.
  The desktop checks the download and tries the tool before offering to save its path.
- The [status panel](user-guide/automation-server.md#see-what-is-running) shows
  waiting work and offers controls for the current job. Health and logs shows
  disk space, backups, startup checks and recent diagnostic summaries.
- [Check earlier failures](user-guide/activity-undo-and-recovery.md#check-earlier-failures)
  in Activity to see which files match the recorded evidence. The check leaves
  your music and the original records alone.
- Check your commands and setting names before upgrading. Windows setup can repair a
  missing Installed apps entry.

### Changes in 0.8.68

- The optional [status icon](user-guide/automation-server.md#see-what-is-running)
  shows the local server and the job in progress. You can wait for the job to finish
  or pause it at a safe point before stopping the server.
- The desktop, installers and commands use the BeatNeat name. The upgrade guide explains
  how to update from 0.8.67 and change older commands. Windows setup checks for running
  programs before updating.
- Preview new Kodi album pictures for one device together. Activity lets you
  [undo the group or one picture](user-guide/activity-undo-and-recovery.md#undo-album-pictures).
  If Kodi ignores `FOLDER.JPG`, BeatNeat can save a new `cover.jpg` beside it
  when that name is free. [Replacing an existing picture](user-guide/media-servers.md#save-a-shared-album-cover)
  such as `thumb.jpg` requires a separate comparison.
- Apply and Undo use an existing index to check file history. See the
  [Navidrome timings](changelog/0.8.60-0.8.69.md#apply-and-undo-with-navidrome).
- If a reader process fails twice, one helper checks the unfinished groups in
  order and divides only the ones that fail. Completed results stay available.
- Duplicates updates the comparison after removal or Undo. Tools counts tracks
  with missing covers separately from albums with small covers.

### Changes in 0.8.67

- **Updating and moving.** An update leaves the library where it is. The desktop can
  later offer to move one library's data on the same drive. **Move back** returns the
  same library with later changes. Going back to an older program requires a backup from
  before the update.
- **Saved plays.** BeatNeat checks a copy of earlier Plex plays and keeps the original
  in the old cache. Both moves and **Back up first** include the
  [saved plays](user-guide/genre-explorer.md#moving-or-backing-up-the-plays).
- **Review.** A read-only desktop can use the verified local automation server for
  [Approve all, Apply, Bulk Apply and Undo](user-guide/review-and-apply.md#deciding-and-applying).
  Activity keeps the result if you close the window. A queued job keeps the backup
  protection you confirmed.
- **Activity.** Search older file changes by recorded names, including both sides of
  a title edit. The matching song and file name appear beside the group count.
  Undo still covers the row. Follow the links between a partial restore and its removal.
  Open a removal to see the original and kept paths. New duplicate
  removals also record the song, artist and album. The search table fills in memory
  and is rebuilt when the database opens again.
- **Recovery.** Browse while BeatNeat checks interrupted changes. **Home** lists
  [changes waiting for a drive](user-guide/activity-undo-and-recovery.md#when-a-drive-is-unavailable).
  **Activity** lets you undo a group of writes or
  [settle a conflict](user-guide/activity-undo-and-recovery.md#settle-a-folder-file)
  involving a local album cover, artist picture or Plex NFO file.
- **Plex playlists.** [Create a new playlist from an M3U or M3U8 file](user-guide/plex.md#make-a-plex-playlist-from-an-m3u-file)
  with up to 100,000 distinct songs. Review every skipped line, confirm once and undo
  the new playlist. If you added songs, Undo leaves them in the playlist. Keep an unfinished
  playlist from a file or a recipe by confirming closure in Change history.
- **Navidrome.** On mapped folders, Apply can let Navidrome
  [read new tags before moving a song](user-guide/media-servers.md#new-tags-first-then-the-move)
  to help preserve plays and ratings. If the song moved first, you can
  [leave it out of a tag edit](user-guide/media-servers.md#editing-a-song-you-just-moved)
  until Navidrome reads the move. Use a [saved playlist recipe](user-guide/plex.md#rule-based-plex-playlists)
  to write a local M3U file and undo the change.
- **Kodi.** Preview a [shared album cover](user-guide/media-servers.md#save-a-shared-album-cover)
  or [repair a saved playlist](user-guide/media-servers.md#repair-saved-kodi-playlists)
  using verified path history. Both work on local files while Kodi is offline.
  Scan the album folder for a new picture or refresh a picture you replaced.
- **Analytics.** [Genre explorer](user-guide/genre-explorer.md) compares artists by
  shared styles, maps mood against tempo and shows musical keys by tempo. **Owned &
  played** compares your collection with listening by period and release year.
  The figures count even genre names too long to open in Library.
- **Measurements.** [BPM and key](user-guide/tools.md#tempo-and-initial-key-estimates)
  compares several parts of a song when its length allows. Home distinguishes readings
  still to do from songs the overnight job couldn't measure.
- **AI.** [First-run setup](user-guide/the-desktop-app.md#first-run-setup) offers an
  optional Assistant test. A separate [AI apps choice](ai-and-cli-examples.md#what-a-connected-app-may-do)
  controls whether connected apps can apply changes. New libraries start with this off.
  An existing connection or earlier MCP job in a library already in use keeps access on.

</details>

## Current capabilities

Each topic lists what the software does now. Setting defaults are given in parentheses or after `=`;
"machine-local" settings are never exported in settings profiles. The [business logic
reference](business-logic.md) explains every setting in detail,
[album-choice-rules.md](album-choice-rules.md) every release rule with examples, and
[automation.md](automation.md) every operation's arguments.

- [Trust tags by folder](user-guide/scanning-and-the-library.md#trust-tags-by-folder)
  starts empty. The nearest local rule gives tags and embedded covers priority in research,
  Review, Full Auto and Sync to Plex. [Inbox permission](user-guide/scanning-and-the-library.md#inbox) is separate.
- [Fix garbled letters](user-guide/review-and-apply.md#fix-garbled-letters) finds songs whose
  saved MusicBrainz spellings prove a repair. It starts off. Review up to 256 songs with a
  choice for each field, a separate confirmation and one Undo. It checks text saved as
  UTF-8 and read with the wrong alphabet. The song stays in Review.
- [Mood analysis and Review](user-guide/tools.md#mood) measures independent Energy and Valence,
  estimates four broad mood labels, and lets reviewers confirm indexed bands for Plex recipes.
- [Files that changed by themselves](user-guide/tools.md#files-that-changed-by-themselves)
  reads files on request, remembers them for next time and distinguishes whole-file differences,
  sound changes, saves and files it could not compare. Unreadable or shortened sound needs a
  separate decision. A busy database pauses a check after retries so you can continue later.
- [Library and scanning](project-status/library-and-scanning.md)
- [Formats, conversions and repairs](project-status/formats-conversions-and-repairs.md)
  includes manual MP3 repairs for damaged VBRI headers, an unplayed first frame and zero
  bytes between frames. The preview warns when audio may be missing.
- [Playback loudness audit and ReplayGain writes](user-guide/scanning-and-the-library.md#playback-loudness-tags)
- [Identification](project-status/identification.md)
- [Deep Research and the release engine](project-status/deep-research.md)
- [Review and History](project-status/review-and-history.md)
- [Disc titles](user-guide/review-and-apply.md#what-apply-writes) are off by default.
  Apply can fill a missing title from the exact approved multidisc release. Full Auto
  includes it only when already writing other tag changes. Only research you start
  can refresh an older page for the top proposal. If the release is missing from
  the reply, the saved list stays. Changing albums or discs can clear the old
  disc title. Activity lists changes when the original tags were recorded.
- [Sort names](user-guide/review-and-apply.md#what-apply-writes) are optional. Each role
  needs one matching artist ID and main name on the approved release. A change of
  artist can clear that artist's old sort name. Review shows replacements, removals
  and skipped fields.
- [Save each song artist separately](user-guide/review-and-apply.md#save-each-song-artist-separately)
  stores an ordered list beside the usual Artist tag on collaborations. Apply and Full Auto
  can replace or remove an exact earlier list and keep the original for Undo. A personal
  list stays in place. Fill needs matching artist IDs in the file.
- [Fill missing conductor](user-guide/review-and-apply.md#fill-missing-conductor)
  adds one confirmed recording credit in manual Apply or Fill. Full Auto skips the field.
  Research conductors counts distinct approved recordings in the selected scope and
  looks up missing credits only after confirmation. Only the latest count can be used,
  once within an hour. A fresh count skips cached answers, including retired recordings.
  For automatic approvals, Fill checks the fingerprint or the song’s original position
  and edition. Player search support remains unverified.
- [Fill missing orchestra and soloists](user-guide/review-and-apply.md#fill-missing-orchestra-and-soloists)
  follow the conductor's rules. Soloists come with their instrument or voice
  ("Ana Vale (violin)") and only on classical recordings. ID3v2.3 MP3s get no soloists.
  Research conductors looks up all three credits.
- [Artist names in your own alphabet](user-guide/review-and-apply.md#artist-names-in-your-own-alphabet)
  starts off. **Look up names in your alphabet…** counts, then asks MusicBrainz after you
  confirm. Artist names converts every spelling of an artist at once and moves the files
  when names follow a pattern, approvals convert only the proposal's own artist, and Full
  Auto only values it writes anyway. A name that another artist may use stays. Turning it
  off offers back the songs BeatNeat changed, also after a Rename moved them. The lines of
  local M3U and M3U8 playlists that name the moved songs change with them.
- [Why is this album split?](user-guide/scanning-and-the-library.md#why-is-this-album-split)
  reads up to 256 songs again and names the players that split the album, with the reason. The
  rules use recorded examples from Plex, Kodi, Jellyfin and Navidrome. An incomplete comparison
  offers no edits. The comparison does not model Emby, Windows players or BeatNeat's Albums view.
- [Paste a track list](user-guide/scanning-and-the-library.md#paste-a-track-list) pairs
  lines with the selected songs of one album by title, number, file name, length or order,
  never across discs. [Copy album details](user-guide/scanning-and-the-library.md#copy-album-details)
  copies album fields and the cover from one song and never clears a field.
- [Fill missing disc titles, sort names, artist lists and recording credits](user-guide/scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
  uses saved research for selected songs or a whole library. All six settings start off.
  Preview the changes and backup choice before confirming. With full backups, one Undo
  restores available originals and lists changes or missing backups. Fill can continue after
  a storage pause and preview the rest of a selection when a recovery limit is reached.
- [Edition and release type in folder names](user-guide/review-and-apply.md#your-own-pattern)
  use the approved MusicBrainz release. Two versions can share a folder. The pattern leaves album
  titles in the tags unchanged.
- [Rename whole library](user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
  leaves tags and audio alone. The preview shows which albums need copies, including
  moves of more than 1,024 files. You can request copies for all moving songs.
  Albums with more than 256 songs stay in place. The last album to leave a shared
  folder can take its cover. Albums that share a playlist move one at a time, each
  changing only its own lines; an album that more than 64 playlists name stays.
  Undo of one album puts back only its lines. Selected Rename keeps copies.
- [Full Auto, tranches and operation runs](project-status/full-auto-and-runs.md)
- [The write path and recovery](project-status/the-write-path-and-recovery.md)
- [Artwork](project-status/artwork.md)
- [Duplicates](project-status/duplicates.md)
- [Plex](project-status/plex.md)
- [Navidrome, Kodi and other media servers](user-guide/media-servers.md)
- [Library audits](project-status/library-audits.md)
- [Settings, curation rules and profiles](project-status/settings-and-rules.md)
- [Automation interfaces](project-status/automation-interfaces.md)
- [Desktop](project-status/desktop.md)
- [Database](project-status/database.md)
- [Providers](project-status/providers.md)
- [Packaging and CI](project-status/packaging-and-ci.md)

## Security and transaction behavior

The detailed contract is in [data-safety.md](data-safety.md) and [providers.md](providers.md). The
implemented properties:

- Media changes require a confirmed transaction. For new arrivals the desktop can record
  permission in advance for specific steps in one Inbox folder. The writer checks that
  permission again before writing. Backups, verification, recovery and Undo still apply.
- Review approval is not execution authority.
- The Writes preference for outside edits covers independent changes in Review, Full Auto,
  Rename, artwork, format conversion, Sound, Library removal, genre repair and audio repairs.
  A later edit can also be compared when Undo refuses a Review song, rename, cover,
  conversion or Sound write. Tag-only Bulk Apply can continue with one remaining song
  in a selection of up to 256. Shared effects, larger parts and missing preview evidence
  can still stop a group without individual comparisons.
- Independent tag and cover edits keep waiting proposals, decisions and sound measurements.
  An edit to an approved field reopens the approval. A scan compares changed Review songs
  locally when it can and leaves an unchecked recording for another lookup.
- Execution authority is exact, current, parent-bound and single-use.
- Durable intent precedes every fallible or irreversible filesystem effect.
- Backup, staged and promoted bytes and source and path identities are verified.
- Promotion never overwrites an occupied path. **Taken file names** can skip the rename,
  preview a number, compare recordings first or ask in the confirmation. Full Auto leaves
  Ask for manual review. Approved tags can still change at a safe current path.
- Rename and Review Apply warn when a cover may belong to a different album. Bulk Apply
  moves songs out with their shared images before the next album comes in. It leaves
  folder swaps involving a shared image to Rename. Rename Undo warns about new songs
  or a cover in another format and returns the original cover if its name is free.
  Before recovering a copied cover or moving a cover back, the preview names up to
  three songs on the album that would stay behind without one. For a copy it reports
  the original folder only when the picture there still matches. Path history alone
  cannot establish ownership.
- Windows moves and removals check the open file. In-place tag and picture writes check
  both files, then replace the song in one step. [A competing save](data-safety.md#when-another-program-saves-the-file)
  can still race the replacement or a Recycle Bin call.
- Projection and recovery are idempotent and journaled, and ambiguous states fail closed.
- Older failures can be checked again for tags, covers and groups of tag changes.
  After the server is ready it counts older conversion, companion file and removal
  failures from the journal. [Activity checks files on request](user-guide/activity-undo-and-recovery.md#check-earlier-failures).
  The original change, date, outcome and file appear beside the current finding.
  Cancel keeps the results already shown. The check cannot authorize a retry.
- A database backup includes committed changes in SQLite's write-ahead log (WAL).
  It does not include the separate Plex plays file.
- SQLite triggers reject malformed raw-SQL event children and any mutation of append-only history.
- Network body, header, DNS, retry, redirect and time limits are finite and fail closed.
- DNS-classified public addresses are pinned to the connection while hostname, TLS and SNI
  validation remain.
- Cancellation keeps ownership of bounded helper work and closes late responses.
- Credentials are resolved from the OS keyring and recursively excluded from caches and logs;
  automation tokens live in Windows Credential Manager and user-only files.
- Removals default to verified managed recovery, with batch Undo from History. Windows Recycle
  Bin is an optional local destination. Shares always use managed recovery.

## Roadmap and backlog

What works now, what comes next and what comes later. Only released versions have a date. The order
of the rest can change, and one step can take several versions.

[GitHub Issues](https://github.com/DanTheRealMan/beatneat/issues) is the place for questions,
problems and wishes. An item moves to [current capabilities](#current-capabilities) only with code,
tests and documentation.

### The roadmap at a glance

- **0.9.13.** [Inbox folders, album covers, moved folders and kept copies](#changes-in-0913).
- **0.9.12.** [Copies of playlists that renew themselves, and chapter marks that stay](#changes-in-0912).
- **0.9.11.** [Playlists, the Sound workshop and your own safety choices](#changes-in-0911).
- **0.9.10.** [Large libraries, Sync to Plex and Undo for a whole run](#changes-in-0910).
- **0.9.9.** [New tool pages, one list of tools, and local playlists that follow artist names](#changes-in-099).
- **0.9.8.** [Classical credits, artist names in your alphabet, track lists and shared playlists in Rename](#changes-in-098).
- **0.9.7.** [Plex says why, writing from a read-only window and background tag reads](#changes-in-097).
- **0.9.6.** [Rename the whole library and fill missing conductors](#changes-in-096).
- **0.9.5.** [Separate song artists and album folder previews](#changes-in-095).
- **0.9.4.** [Four additions for tags and two parts for album folder names](#changes-in-094).
  The file comparison and Playlists pages also offer help getting started.
- [Step one](#step-one-file-check-and-tags) is complete, and so is most of
  [step two](#step-two-artists-classical-music-and-names).
- **Next, in this order**
  - [Audiobooks and podcasts](#step-five-audiobooks-podcasts-and-similar-songs): a shelf in the
    Library first, then a chapter editor.
  - Combine more related tools on shared pages while keeping earlier results and Undo available.
  - Play a selection or a whole playlist in the player you choose.
  - Functions and conditions in naming patterns, and then scripts, with a builder and an editor. A
    script is tried out without writing, and it runs only after you approve exactly that version.
  - [Step three](#step-three-jellyfin-emby-navidrome-and-moved-folders): Jellyfin, Emby and Navidrome.
  - [Step four](#step-four-albums-in-one-file-discogs-ratings-and-plays): Discogs links, star ratings
    and plays.
  - [Step five](#step-five-audiobooks-podcasts-and-similar-songs): playlists of songs that sound alike.
- **Approved, with no place in the order yet:** [smaller additions](#also-approved), and
  [German, French and Spanish](#german-french-and-spanish).

### Approved and scheduled

#### What comes next

These five steps were approved in December 2026, after a count of what people ask for on the public
request boards of Plex, Jellyfin, Navidrome, Lidarr, Roon and others.

For every item, today's behavior stays the default. A new kind of write is opt-in, with a preview, a
backup and Undo. A new online source starts off, and its terms are read first.

#### Step one: file check and tags

Step one is complete. You can [check files for changes](user-guide/tools.md#files-that-changed-by-themselves),
[fill missing tags](#changes-in-094) and [choose which details to include in album folder names](user-guide/review-and-apply.md#your-own-pattern).

The file check can also compare some older M4A files without a file type box (`ftyp`).
It needs a single AAC-LC track with complete sample and timing tables. Other layouts
still get a whole-file check. This does not make these files writable.

#### Step two: artists, classical music and names

[Separate song artists](user-guide/review-and-apply.md#save-each-song-artist-separately)
are available for collaborations in 0.9.5. In [0.9.6](#changes-in-096), you can fill
missing conductors and rename the whole library. [0.9.8](#changes-in-098) adds the
orchestra and soloists, artist names in your own alphabet, and track lists and album
details for albums that no database knows. The following work remains.

- **Classical credits in players.** Check how Plex, Jellyfin, Emby, Navidrome and Kodi show
  conductors, orchestras and soloists, and whether you can search by them.

#### Step three: Jellyfin, Emby, Navidrome and moved folders

- **Jellyfin, then Emby:** playlists and plays that follow a move. Today a preview warns before such a
  loss.
- **Navidrome:** the plays of a removed duplicate go to the copy that stays.
- **A music folder that has moved.** BeatNeat recognises it and keeps its reviews and history.

#### Step four: albums in one file, Discogs, ratings and plays

- **Albums in one file:** [split into songs by their cue sheet](user-guide/tools.md#split-albums-into-songs),
  with a preview and Undo.
- **An album from a Discogs link,** if Discogs' terms allow it.
- **Star ratings** between Plex and your files, in both directions.
- **Plays from Last.fm and ListenBrainz** in **Owned & played**.

#### Step five: audiobooks, podcasts and similar songs

- **Audiobooks and podcasts, first part:** a shelf in the Library with books and podcasts, their
  chapters and episodes in order. BeatNeat places what is certain and asks about the rest; a setting
  changes this. Details and covers come from sources that you turn on. When no cover is found,
  BeatNeat suggests one it made and marks it as made.
- **Second part:** mark the chapters of one long file by hand, and join or split files when you ask.
- **Playlists of songs that sound alike,** worked out on your own computer. A test on part of a
  library comes first.

#### Also approved

These have no place in the order yet:

- **Booklet pages** from the Cover Art Archive.
- **Patterns in the tag editor's Replace** (regular expressions), with the same exact preview.
- **Your own address for the lyrics service.**
- **Review in a browser from another device at home:** off by default, on the home network only, over an
  encrypted connection, and with a code that the computer shows. Its design comes first.
- **Code signing:** a request for a free certificate for the Windows installer.

Three older ideas stay on the list:

- Put raw AAC (ADTS) files into M4A without encoding them again, with its own confirmation.
- Read the text on covers.
- Saved collections and more reports, beyond the saved views and custom columns of 0.8.59.

#### German, French and Spanish

- All three translations still await approval. BeatNeat 0.9.13 offers English only.
  The new texts of 0.9.13 have drafts too.
  Developers can try them in the [language trial](developer/language-trial.md).
  The [offline guide preview](developer/guide-website.md#review-a-language) shows which Help
  sections have a current draft and which still appear in English.
- A language comes out when native speakers have checked the program's texts and the important part of
  the Help: setup, first steps, Review, Undo and recovery, privacy, and the glossary. That part has
  about 43,000 words.
- The other Help pages follow. Until then they stay in English, and a line at the top says so in your
  language.

### Deferred or prohibited without redesign

BeatNeat won't do these unless they are designed anew:

- writing from a watched folder without a permission that a person gave for that folder;
- automatic duplicate deletion (removal stays confirmed and recoverable);
- arbitrary Python/eval-based templates or action scripts (the planned scripts use a small language of
  their own and run only after you approve exactly that version);
- provider or plugin bypass of Review and transaction authority;
- implicit whole-library destructive scope;
- full-song upload or undisclosed paid recognition;
- unsafe or private-network HTTP destinations, except a server whose address you enter yourself, or
  ambient proxy re-resolution;
- silent backup pruning;
- telemetry, cloud accounts or remote control. The one exception planned is Review from another device
  on your [home network](#also-approved).

### Released milestones

The [changelog](../CHANGELOG.md) lists all changes.

#### 0.9.12

1 January 2027.
[Changes in 0.9.12](#changes-in-0912) and [upgrade details](../CHANGELOG.md#0912-2027-01-01).

#### 0.9.11

1 January 2027.
[Changes in 0.9.11](#changes-in-0911) and [upgrade details](../CHANGELOG.md#0911-2027-01-01).

#### 0.9.10

31 December 2026.
[Changes in 0.9.10](#changes-in-0910) and [upgrade details](../CHANGELOG.md#0910-2026-12-31).

#### 0.9.9

25 December 2026.
[Changes in 0.9.9](#changes-in-099) and [upgrade details](../CHANGELOG.md#099-2026-12-25).

#### 0.9.8

24 December 2026.
[Changes in 0.9.8](#changes-in-098) and [upgrade details](../CHANGELOG.md#098-2026-12-24).

#### 0.9.7

23 December 2026.
[Changes in 0.9.7](#changes-in-097) and [upgrade details](../CHANGELOG.md#097-2026-12-23).

#### 0.9.6

21 December 2026.
[Changes in 0.9.6](#changes-in-096) and [upgrade details](../CHANGELOG.md#096-2026-12-21).

#### 0.9.5

21 December 2026.
[Changes in 0.9.5](#changes-in-095) and [upgrade details](../CHANGELOG.md#095-2026-12-21).

#### 0.9.4

20 December 2026.
[Changes in 0.9.4](#changes-in-094) and [upgrade details](../CHANGELOG.md#094-2026-12-20).

#### 0.9.3

20 December 2026.
[Download and release notes](https://github.com/DanTheRealMan/beatneat/releases/tag/v0.9.3)

See the [changes in 0.9.3](#changes-in-093).

#### 0.9.2

Published on 19 December 2026.
[Download and release notes](https://github.com/DanTheRealMan/beatneat/releases/tag/v0.9.2)

- The year and more parts in folder and file names, with one folder for each album.
- Scans, logs, cue sheets and playlists that move along with their album.
- Safer restores, Undo and repairs, and removals of single fields that really happen.
- The entry in the Claude app.

See the [changes in 0.9.2](#changes-in-092).

#### 0.9.1 beta

Published on 19 December 2026.
[Download and release notes](https://github.com/DanTheRealMan/beatneat/releases/tag/v0.9.1)

- Trimming of silence, and of other songs at the edges of radio recordings.
- Repairs that survive an interruption at any moment, and further MP3 stream repairs.
- The finished Genre explorer.

See the [changes in 0.9.1](#changes-in-091).

#### 0.9.0 beta

The first public release, on 16 December 2026. Help lists related settings with their values. GitHub
builds the unsigned Windows installer, publishes the guide website and records how each file was
built. See the [changes in 0.9.0](#changes-in-090).

<details>
<summary>Earlier versions: 0.8.37 to 0.8.69, oldest first</summary>

These releases include work from the November 2026 [competitor comparison](competitor-parity.md).

**0.8.37**

- **Field write policies.** Per managed field: propose changes (today's behavior), fill only if
  empty, change only on strong evidence, or never change; Review, approvals, Full Auto, tranches
  and the automation operations all honor them, and the rule-conflict detector covers them.
- **Full-decode verification audit.** A read-only, resumable job that decodes every file (FLAC
  checksums, decoder errors, dropouts, decoded length against the header) and feeds Damaged sources,
  Unreadable files, Home and Analytics; a re-run decodes only changed files.

**0.8.39**

- **Intake inbox, review only.** New files in chosen intake folders are scanned, fingerprinted and
  researched into Review on a schedule, and compared with the copies already in the library;
  nothing is written until an approval. Full Auto on inbox items is a setting, off by default.
- **Lossy-origin and fake hi-res audit.** Library-wide verdicts (genuine lossless, probably lossy
  origin, upsampled, padded bit depth, uncertain) with the measured cut-off, and a spectrogram on
  demand.
- **Album completeness.** Which albums lack tracks or discs of their chosen release, from the cached
  tracklists; an Incomplete filter and a "12 of 14" column in the Albums view.

**0.8.40**

- **Loudness tags.** A read-only audit of ReplayGain and an opt-in, undoable write for measured
  track and album gain and peak.
- **Reviewed lyrics.** Opt-in LRCLIB lookup and a confirmed, undoable write to an empty lyrics tag.
- **Contributing to AcoustID.** Opt-in submissions of approved, strong fingerprint links with your
  own AcoustID user API key; the preview lists exactly what is sent.
- **Cover search and originals.** Choose the Apple storefront. An optional check requires a
  verified full-size Folder image before embedding a smaller cover.
- **Assistant Apply previews.** The Assistant prepares a tag-only preview for an approved track.
  The desktop confirmation shows the exact changes before writing.
- **Exact-edition matching.** Barcodes, catalog numbers, existing release IDs and disc IDs can
  corroborate edition evidence in Review.
- **Classical work and movement tags.** Confirmed manual Apply can write the work, movement name
  and movement number from cached MusicBrainz recording evidence when the option is enabled.
- **Ogg Opus.** Scan, fingerprint, decode and write verified tags and covers for `.opus` files.
- **More MP3 stream repairs.** Repair duration header handles stray bytes after ID3 and Xing/Info
  count mismatches in complete streams. The confirmed repair verifies identical decoded audio
  and supports Undo.

**0.8.41**

- **More Assistant previews.** Named-file genre repairs, reviewed covers and approved duplicate
  swaps open exact confirmation dialogs from the Assistant.
- **More audio formats.** Inventory, fingerprinting and full decode for AIFF, WavPack, Musepack
  and DSF, with verified tag and cover writes for self-contained WavPack and Musepack SV8.
- **Journaled companion files.** Rename previews matching lyrics and album images and carries
  them with the audio. Reviewed lyrics and cover writes can create optional companion files.
- **Whole albums.** Scans, logs, cue sheets and playlists follow an album that gets a new folder, and the
  empty old folder goes (`move_folder_rest`).
- **Stopped Bulk Apply.** Completed changes keep their individual receipts and reach Plex and the
  other configured media servers. Activity shows whether the problem file still needs recovery.
- **Companion files in Apply and removal recovery.** Single and Bulk Apply and confirmed
  Full Auto previews can carry exact companion files. Duplicate and Unreadable removals
  include eligible companions in recoverable removal.

**0.8.42**

- **Exact source editions from CD rips and Discogs.** Deep Research can corroborate the source
  pressing using a disc ID derived from a complete CUE sheet or rip log, or an embedded Discogs
  release link with authenticated lookup enabled.
- **MP3 stream repairs.** Repair duration header can correct counts and seek entries in verified
  VBRI headers. Manual repair also offers to correct frame checksums. Both require matching
  decoded audio and keep a verified backup for Undo.
- **Hybrid WavPack and Musepack SV7.** Confirmed tag and cover writes keep hybrid WavPack at its
  current path with any correction file beside it. Musepack SV7 writes verify the full audio
  boundary first. Both preserve the encoded audio and support Undo.
- **Confidence refit tooling.** The evaluator compares the current model with a refit on held-out
  proposals and supports exact-edition keys, eligible cited reports and lyrics. The shipped model
  stays in use pending a refit on reviewer decisions.
- [**Full Auto album move Undo.**](user-guide/full-auto.md#full-auto-process) Opt in to verify and
  restore a completed, confirmed whole-album move with one confirmation.

**0.8.43**

- **Review at scale.** After a write, the longest window pause on the 300,000-track benchmark
  fell from about 1.2 seconds to 35–43 milliseconds. Row order and state were preserved.
- **Smoother table drags.** Drag times fell by 25–48% in measured Library and Review window-edge
  drags, with the same table appearance.
- **Shared album image copies.** Rename, Apply, Bulk Apply and Full Auto can preview and copy
  shared images when part of an album moves to another folder for the same album. Copies are
  enabled by default, preserve existing images and support Undo.
- **Deterministic tests.** Timing-sensitive checks now use timer, worker and journal milestones.
  The Linux guide-height test measures the opened section.

**0.8.44**

- **Format conversion.** A tool converts tracks between FLAC, ALAC, WAV, AIFF, MP3, AAC, Opus and
  Ogg Vorbis. Output goes beside the original by default, to a mirror tree, in place of the
  original with Undo, or as an export. Every output is verified by decoding.
- **Review proposal pane.** Keep, Now and Proposed sit side by side. Warnings and changes
  stay visible when unchanged tags are folded. A proposed cover brings both pictures to the top.
- **Safer artwork windows.** Folder artwork and Write a cover fixes, including skipping
  identical covers and keeping a larger existing cover unless chosen otherwise.

**0.8.45**

- **Audio leveling.** The [leveling tool](user-guide/tools.md#audio-leveling) uses loudness tags by
  default and offers verified MP3 frame gain and opt-in lossy re-encoding. AAC frame gain is
  unavailable because its decode proof is missing. Targets are -18 LUFS (the default,
  ReplayGain 2.0), -14, -16 and -23 LUFS.

**0.8.46**

- **Tool pages, stage 3.** [Tools stage 3](user-guide/tools.md) brings Folder artwork, Write a cover,
  Genres, fingerprint look-alikes and Research onto tool pages. Artwork previews name each file
  that will be written and keep a receipt for Undo. Help documentation uses the available width
  and prepares its new layout off the GUI thread.

**0.8.47**

- **Genre tree and Discogs styles.** Genre repairs prefer the specific genre using a bundled
  MusicBrainz CC0 genre hierarchy. Review shows Discogs styles as evidence, with an explicit,
  previewed offer to add the matching MusicBrainz genre.

**0.8.48**

- **Other media servers.** [BeatNeat](user-guide/media-servers.md) requests refreshes for
  Jellyfin, Emby and Navidrome after verified writes and warns when Lidarr can retag shared files.

**0.8.49**

- **BPM and key.** Local BPM and opening key estimates with resumable measurement and verified tag
  writes.
- **Initial Mood pilot.** Added experimental CLAP mood measurement and exact writes to empty tags.

**0.8.50**

- **Plex NFO sidecars.** [BeatNeat](user-guide/plex.md#plex-music-sidecars) previews
  and writes artist and album NFO files with verified recovery and Undo.

**0.8.51**

- **Portability.** Compatibility, installation and feature parity across Windows, Linux, macOS and
  Docker.

**0.8.52**

- **Tools and Home redesigns.** Tools opens on a Library check-up that ranks what each tool found,
  with every tool on one five-step page. Home is a dashboard of library figures, quality,
  configuration and health, running and scheduled jobs, and recent activity.
- **AcoustID user API keys.** Lookups use your own key before the 1 January 2027 change, and system
  status reports the Chromaprint version.
- **Also:** lyrics for an album or the library; mood from a local model as an experimental,
  off-by-default add-on; optional add-ons in the guided installer; local duplicate removals to the
  recovery folder with one Undo; plain names in Settings; clean rounded corners.

**0.8.53**

- **Tag editing.** [Edit tags](user-guide/scanning-and-the-library.md#edit-tags) for selected
  Library tracks, or import them from a spreadsheet, as one previewed batch with one Undo. Both
  are off until you turn them on.
- **Duplicates and Settings redesigns.** Duplicates opens on patterns, with saved comparisons,
  waveforms and Step through. Settings has a category rail, a details pane and named profiles.
- **Also:** the guided installer checks that a rolled-back first install removed its new database.

**0.8.54**

- **Album mode in Review.** [Review an album](user-guide/review-and-apply.md#review-an-album)'s
  proposals together, approve the agreeing tracks as one batch with one Undo, and leave the
  disagreeing ones for individual Review.
- **Repeated tracks in Plex playlists.** The [repeat tool](user-guide/plex.md#repeated-tracks-in-plex-playlists)
  reports song names and positions for repeated occurrences, with exact Plex IDs in the details.
  Opt in before the supervised scratch check and confirmed removal. Removal and Undo require
  separately approved scratch playlist verification on the current Plex server version.
- **Plex playlists from saved rules.** [Create or refresh](user-guide/plex.md#rule-based-plex-playlists)
  a playlist from a genre branch, key, mood, decade, BPM range or recently fixed tracks, with an
  exact before-and-after order and Undo.
- **Artist images.** A [gallery](user-guide/review-and-apply.md#artist-images) of licensed photos
  for matched artists, saved to the artist folder or set as the Plex poster.

**0.8.55**

- **Artist images without a stated licence.** They can be saved with no extra check.
  A setting keeps them discovery-only.

**0.8.56**

- **Desktop tools on the automation server.** A read-only desktop runs Plex Sync, Check again
  and the tool pages' Apply and Undo on the automation server that holds the writer lease.

**0.8.57**

- **Tools check-up as designed.** A ranked grid of findings (option C), with every tool in
  search and a collapsed list.
- **Also:** complete right-click menus that work in a read-only window, Settings text that
  wraps, Recent activity under Your decisions, and the fixes from the design-choice audit.

**0.8.58**

- **Mood as a normal add-on.** Energy and Valence measured locally, confirmation in Review, and
  bands or numeric ranges in playlist rules.
- **Review redesigned.** A filters rail with counts, the Proposal and Why cards, a floating bulk
  bar, and A, K, S, P keys.
- **Also:** the guided installer, a monthly accuracy report with a confirmed refit, Settings in
  two resizable columns, unlimited tag editor batches, Open the full guide from every Help page,
  and the design-audit fixes.

**0.8.59**

- **Home redesigned.** Library quality, Configuration and health, Your decisions, Recent activity,
  and Running and next put what needs you first; every job has Pause, Continue and Cancel.
- **The Help card, answer first.** Each page starts with its answer, with grouped search and a
  drag edge.
- **Tags and views.** Custom text tag fields,
  [tags from file and folder names](user-guide/scanning-and-the-library.md#tags-from-names),
  saved Tracks views with resumable CSV exports, and Plex playlist order by key and energy.
- **Also:** the re-audit of past removals with your backup copies and originals, Intake folders
  that decide the hand-managed folders, handing writing to the automation server, a Settings
  names column fitted to the descriptions, and the design-audit fixes.

**0.8.60**

- **The Library redesigned.** [Counted views](user-guide/scanning-and-the-library.md#browse-and-select-tracks),
  filter chips, covers, a details pane, album cards and Recently changed.
- **Playlists.** Local playlist files follow confirmed moves and removals, and
  [repeated tracks](user-guide/plex.md#repeated-tracks-in-plex-playlists) come out of Plex
  playlists, opt-in and supervised.
- **Evidence.** Wikidata release evidence in Review (in place of store catalogs, whose terms rule
  them out), Last.fm tags for personal use, show posters for live recordings, and an AudD paid
  recognition pilot, off by default. Only registered sources count as evidence.
- **Also:** the last tool windows on the Tools page, Settings groups, setup downloads that pause
  and continue, Review, Full Auto and repairs on the verified automation writer, and layouts
  that change after a resize, which fixes a crash.

**0.8.61**

- **Long jobs.** [Start, Pause, Continue and Cancel](user-guide/the-desktop-app.md#long-jobs-start-pause-continue-and-cancel)
  for every long job, with no Stop and never Restart, and one progress line with the time left.
- **A MusicBrainz round trip.** Matched tracks checked against MusicBrainz's current data, the
  missing albums of an artist, and an unknown album added to MusicBrainz from its reviewed tags.
- **Formats and files.** Verified tags for WAV and DSDIFF, lossless AAC gain for leveling, files
  with a video track left out of Duplicates, and damaged approved files repaired before Apply.
- **Also:** Duplicates comparisons that continue where they paused, a playlist index that finds
  a moving file's playlists in seconds, checks before an Apply that show progress and can be
  cancelled, interrupted changes you can check and resolve, Back and Forward, Documentation in
  the menu, a Test button beside every stored key, and a quicker start-up and resize.

**0.8.62**

- **Review in a browser on this computer.** Read Review and, if you choose, decide it in a web
  browser, with the automation server's jobs and their Pause, Continue and Cancel; Apply from
  browser Review sits behind its own setting that starts off, with a fresh check in BeatNeat,
  an exact preview and a separate confirmation.
- **Plugins that propose but never write.** Reviewed plugins in a sandbox of their own, whose
  proposals wait in Review and are never approved automatically.
- **Matroska and WebM tags** with BeatNeat's own writer, and the .mka name media servers
  import.
- **Also:** a Pause that survives closing the window or a restart for every long job, quicker
  Review opens and selections over thousands of rows, a stopped Apply that names the file and
  why, a one-row Home header with Needs you in every title row and a short corner message for a
  new failure, and Settings groups that show their first controls at once.

**0.8.63**

- **JRiver Media Center keeps up with moves** (phase 1): built and tested against a fake Media
  Network server, then checked on the laptop's real MC 34.0.71, which is the one build cleared
  for field changes (one field per change). BeatNeat never asks JRiver to re-read a folder.
- **Kodi keeps up with moves** (phase 1): the same journal, tested against a fake Kodi server.
  Both send on request by default; JRiver's With each Apply works on the cleared build, and
  Kodi's waits for its own real-install check.
- **The Genre explorer** in Analytics: how the library's genres changed over the years, how
  artists moved between ten families, and what you own against what you play.
- **Safer Apply and repairs.** Convert MPEG Layer II files first if you choose, repairs whose
  Undo checks the original before anything moves, the recovery folder counted faster and kept
  within its limit, and Bulk Apply checked again just before each write.
- **Also:** approvals a failed Apply marked as used can be given back, verdicts of an older
  integrity audit are shown apart and can be checked again, and files Apply wrongly called
  damaged are recognised.

**0.8.64**

- **Playlists checked in the background.** The playlist index checks the whole library in the
  background (or before each Apply, once at start-up, or only after scans and when asked), so a
  move or rename Apply checks only the moving songs' folders. A folder the search can't look in
  no longer holds an Apply, and a playlist it missed is offered later to catch up.
- **The Genre explorer** zooms into a range of years, fills the window's height, says why a
  greyed-out choice can't be used, and counts your Plex plays again: everyone in your Plex Home
  or one account, by the year each play happened, with Read all plays again every month by
  default.
- **Overnight measurement** of mood, tempo and key, a few hours each night, until the whole
  Library is measured.
- **The Full decode check** finds MP3s that play with glitches, and can check them for glitches
  alone, without a decode.
- **Duplicates removes a copy and JRiver and Kodi follow:** the kept copy gets its ratings,
  plays and JRiver playlist places, and gets them back if you restore it. Kodi's playlist files
  follow changes (Kodi phase 2), and Kodi 22's Check and Clean check its music sources.
- **Also:** a startup screen that appears at once with every step and Cancel, Duplicates' panes
  that fill the height, Review ready right after a scan, settings changed elsewhere kept when
  the desktop takes over writing, and repairs that check an outdated audio finding again first.

**0.8.65**

- **Review shows every difference** between the file and the proposal, down to an apostrophe or a
  capital letter, keeps what you choose to keep, and proposes the most accurate date the evidence
  supports. A song can be approved as it is, alone or many at once.
- **The Apply window starts with a summary** of what will change, and lists every change with a
  search. When a Bulk Apply stops, the finished files stay written and can be undone together.
- **The cover you choose is the cover that is written,** with its approval, its place in the
  confirmation and its Undo.
- **Plex follows every Apply.** Updates scan the changed folders first, wait for Plex after an
  outage and continue after a restart. Plex playlists can be built from Library and Review, also
  while the server holds writing.
- **Maintenance you can follow.** Backups and restores show their progress, and a restore that
  can't finish leaves the database whole.
- **Measuring goes on past damaged files,** and **Unreadable files** lists only files that can't
  be played.
- **Also:** tables that remember their layout, Duplicates with the ranking beside the copies,
  blocked actions that say what they wait for, and a crash after a narrow Settings window fixed.

**0.8.66**

- **The app is called BeatNeat,** with its own icon and artwork: the desktop, the browser Review
  page, the commands, both setups and the guides.
- **Your library stays in its folder.** If an older program made a second one, the desktop asks
  which library to open and leaves the other as it is. A library on a drive that isn't connected
  is named, and never replaced by a new, empty one.
- **Desktop and server of different versions** can read together, but only matching versions write.
- **Safer packages:** certifi, urllib3, msgpack and Mako are newer. None of their known
  weaknesses could be reached through the app.

#### 0.8.67

The [changes in 0.8.67](#changes-in-0867) include server-backed Review, recovery when a
drive returns, AI app setup and the optional library folder move. The player tools can
write a playlist file for Navidrome, save a shared cover and repair saved Kodi playlists.

Home and Tools check shared fingerprints when counting duplicate groups. Recovery reads
the latest steps of file, cover and batch changes before it loads the records it needs.
Analytics uses two new indexes to count provider requests and cached answers.

#### 0.8.68

The [changes in 0.8.68](#changes-in-0868) include server controls, grouped picture
Undo, faster file history checks and updates to the desktop and installers.

#### 0.8.69

- **Server controls.** The [status panel](user-guide/automation-server.md#see-what-is-running)
  shows local work, the safe stop choice, the selected MusicBrainz copy, updates and
  database backup information. It offers Pause, Continue and Cancel for an eligible
  local job and opens backup settings. **Health and logs** shows the latest checks
  and can test access to saved music folders on request. **Logs** shows recent local
  diagnostic summaries with filters and a copy button. You can preview a report for
  help and save a new local text file.
- **Earlier names.** Setup removes its verified old commands. BeatNeat checks old
  settings before startup and offers to review earlier AI commands.
  MCP clients use the current resource addresses.
- **Media servers.** [Previews warn about playlist entries, play counts and favourites](user-guide/media-servers.md#before-a-song-moves-or-its-tags-change)
  in mapped Jellyfin and Emby folders. Full Auto leaves affected songs for Review by default.
- **Distribution.** A [manual GitHub build](testing-ci-release.md#building-setup-files-on-github)
  for the unsigned Windows installer and guided setup archive, and a
  [code signing policy](code-signing-policy.md).
- **Windows setup.** In-place repair can [restore a missing Installed apps
  entry](beatneat-upgrade.md#missing-from-installed-apps) after an upgrade when
  setup verifies the original program folder and its shortcuts.

</details>

### Proposed and decided

The [competitor comparison](competitor-parity.md#where-beatneat-trails) led to
the following implemented features. See [earlier milestones](#released-milestones)
for when each became available.

| Area | What you can do |
|---|---|
| Library | Define [custom text fields](user-guide/scanning-and-the-library.md#custom-text-fields), save views and export selected columns. |
| MusicBrainz | [Recheck matched tracks](user-guide/tools.md#check-matched-tracks-against-musicbrainz), [find missing albums](user-guide/tools.md#missing-albums) or open an Add Release form with reviewed album details. |
| Last.fm | [Covers](user-guide/providers-and-accounts.md#lastfm-covers) default to off and require desktop confirmation to turn on. [Genre evidence](user-guide/tools.md#lastfm-genre-evidence) stays off pending approval of its attribution. |
| Playlists | Keep local playlists in step with confirmed moves and removals. Order [Plex playlists](user-guide/plex.md#rule-based-plex-playlists) by key, energy and tempo. |
| Formats | Review [tag support and limits](user-guide/scanning-and-the-library.md#supported-formats) for WAV, DSDIFF, Matroska and WebM audio. |

### Engineering backlog

Work under the surface, for contributors.

<details>
<summary>Validation, distribution, workflow depth and architecture</summary>

#### P0: validation and defect capture

- Native file checks: when Linux runners are available, test atomic exchange on supported Linux and
  macOS volumes. Compare the displaced file's device, inode, size and times with the held file and
  rehash on a difference. Include interrupted exchanges and count full reads of a song.
- Confirm the artwork commit-and-projection recovery on a controlled writable SMB test file: the
  case where the media write commits but the inventory projection fails.
- Run and record manual confirmation wording, keyboard, focus and screen-reader checks with the
  synthetic sandbox before each release. Automated seed-to-UI tests already cover Keep current
  Apply/Undo, rename and move Apply/Undo, artwork embed and Undo, restart-safe Undo and occupied
  destinations.
- Extend the synthetic seed and executable UAT matrix whenever a writable-workflow defect is found;
  never replace its service-driven Review proposal with raw SQL authority.
- Continue read-only library UAT for navigation, pagination, filtering, fingerprint and provider
  truthfulness, accessibility and provider failure and cancellation handling.
- Run `smb-check` against controlled writable and read-only test shares and record normal, latency,
  reconnect, unavailable, long-path, case-collision and changing-identity cases.
- Convert every UAT defect into a minimal regression test and a GitHub Issue before implementation.
- Re-run approved live-provider checks against current terms and quotas without storing raw payloads
  or keys.

#### P1: distribution, operations and maintainability

- Code-sign and qualify the per-user Windows installer on a clean VM without Python: first install,
  same-version repair, upgrade, uninstall and the retained-user-data policy; verify the checksum,
  SBOM, provenance, attestation, signature and update-check eligibility for the same bytes. `fpcalc`
  stays separately installed.
- Evaluate independently installable add-ons for the frozen Windows distribution. The guided
  uv installer currently provides the optional packages.
- Prototype a durable exact-evidence reuse key (audio fingerprint, duration and variant constraints,
  provider request identity, provenance version) so research is reused across sequential duplicate
  and backup copies; cached evidence must never cross conflicting versions or relax automatic
  confidence gates.
- Drain the durable provider-retry queue in a separately bounded healthy-circuit lane and report
  cohort yield without replaying completed media writes.
- Read the backup and staged copy once per write and verify from memory, bound to the staged copy's
  SHA-256.
- Continue behavior-preserving decomposition: move individual Settings tab constructors behind the
  extracted `SettingsWorkspace` shell, keeping object names, accessibility, worker ownership,
  color-independent state, 24 x 24 targets and the bounded Bulk Apply/Undo and Research boundaries;
  split `tests/ui/test_main_window.py`.
- Reduce window pauses during large reads. Library, History and Activity read on workers
  that still share the interpreter with the window.
- Keep coverage, security checks, isolated wheel tests and verification of the exact
  build intact when tuning parallel CI jobs.
- Lower the recovery folder's stored figures after a restore or Undo out of it. Today they
  overstate the folder (which is safe) until the next count.
- Measure the first background read of BPM, key and mood tags on a network share.
- A covering index for Library state counts remains an option. Weigh the cost of storing
  it and updating it on every state change against the benefit for the header and pages.
- Large duplicate comparisons can still require many integrity checks, full-file
  hashes and fingerprints across a share. Reuse [verified checks of unchanged
  files](project-status/duplicates.md) without relaxing the checks before removal.

#### P2: workflow depth

- Let an exported `.txt` follow an Apply that moves the song, with a verified path and Undo.
  Today the text stays behind unless the other album files move too.
- Allow Rename Undo to leave an edited `.lrc` supplied by the user in place. Today the
  original content must be restored first. BeatNeat's own exports have a separate journal.
- Refresh the list of songs after an interrupted Rename if someone edited a companion
  before BeatNeat restarted. Today you may need to scan again to find those songs.

- Extend multi-file Apply/Undo field-pilot evidence and richer album-level review and cohort
  workflows on the existing Keep current snapshots, without broadening authority.
- Expand provider adapters only behind capability, terms, quota, provenance and privacy manifests,
  with the Wikidata adapter as the reference boundary; give Deep Research explicit visible query
  budgets and artwork-thumbnail persistence.
- Make recording decisions in chunks under one session; persist artwork discovery outcomes; add an
  adaptive provider-recovery probe and a dedicated stability check for optional fields (date, genre,
  credits).
- Run staged local, USB and SMB media pilots.
- Include interrupted Plex album merges, artist merges and artist-name unifications in startup
  recovery and History > Recovery attention.

- Back up a playlist that many albums of a whole-library Rename share once per Rename.
  Today each album backs up the whole playlist.
- A playlist that moves with one album's folder holds the other albums it names in a
  whole-library Rename.
- For a whole-library Rename, consider skipping an optional shared image copy and explaining
  why when the folders would hold different albums.
- Show the recovery folder count a preview waits for in browser Review, as the window does.
- Keep Review's Gemini research visible in a read-only window and ask to switch to writing,
  as other controls do. Today it is hidden.
- Run a menu entry again by itself once the switch to writing it asked for ends. Today you
  choose it again.
- Make `plex.sync.execute` say when only files that need you remain. Today it says
  "accepted".
- Keep the reasons of more than 2,000 Plex notes across a restart. Today the extra files show
  a general reason.
- Paste a track list: a song on disc 2 or later paired by title with a line of a
  continuous whole-album list gets that line's number (shown in the preview).
- Convert the separate song artists list to your alphabet too. Today only the Artist and
  Album Artist tags change.
- Check an approval's alphabet pair against a fresh lookup. Today it uses the last saved
  one.
- Add choir credits to the classical credits. Today choirs, bands and other groups are left
  out of the soloists.
- In the BPM, key and mood pilot, **Check visible** checks 100 rows, while the pilot needs
  more than 1,000 checked rows.
- Put copying folder artwork to other folders behind a setting.
- Remove hidden `.part` copies that a power cut just after a commit leaves behind.
- Update the playlist lines of songs that BeatNeat 0.9.8 or earlier moved in a group that was only
  settled later. Today the old lines stay.
- Let a whole-library Rename pass an `.m3u` that doesn't state its encoding when nothing is
  wrong with it. Today it can refuse.
- Run Library's repair and Replace previews, the Undo preview of a stopped Bulk Apply, and the
  preview and write of saved covers as jobs on the background server. Today each is one long
  request.
- Genres: keep the other findings current after a repair. Today the repaired groups wait for a
  new check.
- Compare with backup copies and the manifest check: recognize songs that were converted since.
- Review's own album cover write names only the first file that failed. Name them all.
- Make a repeated quick Library check-up quicker. Today it takes about half a second for 190,000
  tracks, in the background.
- Give catalog texts to the 45 older setting names and to credit roles such as engineer or
  arranger, so that a translation can show them.
- Use the name recovery folder for Activity's Folder Artwork Quarantine entries.
- Repair `scripts/run_plex_album_consolidation.py --execute`: the merge it calls has new
  arguments.
- A cue sheet follows the new file names of its songs. Today it moves along with its album unchanged,
  and the preview says when it names songs that get new file names.

#### P3: optional future architecture

- Perceptual artwork analysis and additional governed providers.

#### Backlog maintenance rules

- GitHub Issues is the active assignment and discussion system; this page is the architectural
  status summary.
- Move an item to implemented only with code, tests and documentation.
- Add newly accepted work to one priority with explicit safety and verification criteria.
- Remove obsolete work rather than leaving contradictory status in several documents.
- Re-check provider terms, dependency support, Python and Windows support and security assumptions
  before each release.

</details>

## Version history

The [changelog](../CHANGELOG.md) records additions, fixes and upgrade details by version.
See the [release history](https://github.com/DanTheRealMan/beatneat/releases) for available builds.

<details>
<summary>Rejected release identities (kept to prevent reuse of audit evidence)</summary>

These trees must never be tagged or published as the v0.2.0 final candidate:

| Tree | Reason it was rejected |
|---|---|
| `21fcc714ac519e68e54862762c60619dea56820b` | Provider cancellation and resource defects and a destructive staged-cleanup race |
| `4cad8cc166e93e738860deb61f0c196ee9c73426` | The Graphify corpus omitted the package manifest and source node |
| `9d0e38ffef60b75f732d1869167bff96637718d7` | Raw-SQL child events could consume parent Undo authority, parent derivation was incomplete, and recovery cleanup could remove a concurrent replacement |

The initially published commit `7cdbe0ce1b97bbf41dadaa80549bc59f52617f07` (tree
`e4c6903340620f5a352f5c6fe9445bbb578a1b9c`) is superseded. Commit
`414487eeff04cf8d9e06c2e43ed6b97709bd2d49` (tree `7c5c3159ca098b48b97c762d400589bd9e379d9c`)
remediated cancellation ownership, network bounds, CI pinning and pointer-target findings and is the
`v0.2.0` release.

Audit and test output is valid only for the exact tree it inspected. A timed-out, killed,
output-less, failed, safety-filtered or obsolete-tree process is not release evidence.

</details>

## See also

- [User guide](user-guide.md): every capability above, step by step in the app.
- [CHANGELOG](../CHANGELOG.md): what changed in each version, with its measurements.
- [Testing, CI and release](testing-ci-release.md): the gates a capability passes before it is
  listed here.
