# Competitor parity

This page compares BeatNeat with the music-library tools people use beside it or instead of it:
taggers such as MusicBrainz Picard, beets and Mp3tag, players with library tools such as foobar2000,
MediaMonkey and MusicBee, commercial fixers such as SongKong and Helium, and the media servers, DJ
analysers, duplicate finders and quality tools around them.

BeatNeat combines a read-only discovery and review workbench with explicitly authorized,
backup-first transactional Apply and Undo. It favors bounded, explainable identification and safety
gates over nominal checkbox parity.

> [!NOTE]
> The comparison is a snapshot from 6 December 2026, refreshed on 16 December for the
> 0.9.0 public release. BeatNeat's own entries are current as of 0.9.0. Competitor rows
> checked again that day say 16 December under [Versions checked](#versions-checked).
> Plans in the tables follow the [roadmap](#on-the-roadmap) as of 19 December 2026.

The comparison was first made on 21 November 2026, and the 24 November refresh covered 63 tools.
The 26 November refresh re-checked 31 tools against their own sites and release notes and added
seven more. The 28 and 29 November updates brought BeatNeat's own entries to 0.8.62 and added
JRiver Media Center and Kodi.

The 6 December update brought BeatNeat's own entries to 0.8.64, added the releases then planned
from 0.8.65 to 0.8.70, and re-checked 33 tools and four small projects against their own sites
and release notes.

The 16 December update brings BeatNeat's own entries to 0.9.0 and re-checks 17 tools' releases.
There was no 0.8.70: 0.9.0, the first public release, followed 0.8.69.

Competitor entries are as of 6 December 2026, or 16 December where
[Versions checked](#versions-checked) says so, unless a row says "not re-checked".
[Sources for the refresh](#sources-for-the-refresh) lists the pages read. Planned work is on the
[roadmap](project-status.md#roadmap-and-backlog).

## Contents

- [What changed since 6 December](#what-changed-since-6-december)
- [What BeatNeat does](#what-beatneat-does)
- [Feature table](#feature-table)
- [Other tools at a glance](#other-tools-at-a-glance)
- [Where BeatNeat leads](#where-beatneat-leads)
- [Where BeatNeat matches](#where-beatneat-matches)
- [Where BeatNeat trails](#where-beatneat-trails)
- [Recent competitor changes](#recent-competitor-changes)
- [Corrections in this refresh](#corrections-in-this-refresh)
- [On the roadmap](#on-the-roadmap)
- [Not planned](#not-planned)
- [Versions checked](#versions-checked)
- [Sources for the refresh](#sources-for-the-refresh)

## What changed since 6 December

Updated on 16 December 2026. Six versions shipped after 0.8.64:

- **0.8.65:** Review shows every difference, down to capitals, punctuation, spacing and
  look-alike characters, and can approve a song as it is. The Apply confirmation opens with a
  summary and a searchable list of every change, and a stopped Bulk Apply keeps the files it
  finished. The cover chosen in Review is written with its approval. Plex updates scan the changed
  folders first and retry overnight, Plex playlists open from Library and Review, and Duplicates
  shows the ranking beside the copies.
- **0.8.66:** the app became BeatNeat.
- **0.8.67:** Home names a change stopped by a missing drive or a busy file and lets you try
  again. Navidrome reads a song's new tags before the song moves, and a saved playlist recipe can
  write an `.m3u` file for it. Kodi gets reviewed album pictures and repairs of saved playlists.
  The Genre explorer compares what you own with plays over all time or the last twelve months.
- **0.8.68:** an icon beside the clock shows the local server's job. With Navidrome on, applying
  changes to 50 songs took 4.7 s instead of 96 s.
- **0.8.69:** previews count the songs that could lose playlist entries, play counts or
  favourites in Jellyfin or Emby, and Full Auto leaves them for Review by default. **Connect
  account…** gets the AcoustID key by approving a link in a browser.
- **0.9.0:** the first public release, marked beta. The source, the guide website and the
  unsigned Windows installer are public on GitHub, and GitHub builds the installer with a build
  record for each file.

What moved:

- **Marks:** none changed in BeatNeat's column. The new work deepens rows that already had their
  mark, such as Review, Plex, Navidrome and Kodi. The two Analytics rows added on 16 December
  (below) give BeatNeat full marks for features from 0.8.61 and 0.8.63.
- **Leads, matches and gaps:** no item moved. Two gaps narrowed: rule-based playlists outside
  Plex (a playlist file for Navidrome, 0.8.67) and history across moves in Jellyfin and Emby (a
  warning before the loss, 0.8.69).
- **The plans of 6 December:** the Review, Apply, Duplicates, Plex and list-layout changes
  planned for 0.8.65 shipped in 0.8.65. Kodi's changes are still sent on request by default; no
  release changed that.
- **The five proposals of 6 December:** three shipped. Navidrome signs in with a player key
  instead of a password (0.8.67), and the AcoustID key comes from an approved link (0.8.69). To
  let Navidrome keep a song's history, Apply writes the new tags and waits for Navidrome to read
  them before the move (0.8.67), the reverse of the proposed order. A custom LRCLIB address and
  patterns in Replace are approved and on the roadmap.
- **The five proposals of 28 November:** history that follows moves in Jellyfin and Emby comes
  after 0.9.0. Playlists from saved rules outside Plex shipped in part, as a playlist file for
  Navidrome (0.8.67), and listening statistics in part (0.8.63, 0.8.64). Booklet pages and browser
  Review from another device are approved and on the roadmap.

The tallies now:

| | 6 December | 16 December |
|---|:-:|:-:|
| Leads | 11 | 11 |
| Matching areas | 27 | 27 |
| Gaps | 12 | 12 |

The 12 gaps on 16 December: 3 on the roadmap after 0.9.0, 2 partly closed, 2 proposed on
28 November, 2 proposed on 6 December, 1 not used, 1 not proposed and 1 not planned.

On 16 December two Analytics rows joined the feature table: charts that open exactly the tracks
they count (0.8.61), and what you own against what you play, by genre (0.8.63). In its 74 rows,
BeatNeat has a full mark in 63, a partial mark in 9 and no mark in 2; on 6 December it had 61, 9
and 2 of 72. In 14 of the 63 rows no compared tool has a full mark, and in 9 rows a compared tool
has a full mark where BeatNeat's is partial or absent.

Competitors: two Helium marks moved on 16 December, tag Undo and macOS, both now partial.
[Recent competitor changes](#recent-competitor-changes) lists them and the new versions.

## What BeatNeat does

The status labels say what is built today; planned functions are never shown as operational.

| Status | Meaning |
|---|---|
| Implemented | Available and covered by tests. |
| Implemented safely / transactionally | Available, with the stated safety gates. |
| Implemented, opt-in | Available, off by default. |
| Planned after 0.9.0 | On the roadmap after the 0.9.0 public release, with no version yet; not released. |
| Deferred | Not built; see the notes. |
| Prohibited | Deliberately never done. |

**Library, formats and platforms**

| Capability | Status | Notes |
|---|---|---|
| Recursive folders and selected-file scope | Implemented | The scope is captured immutably when a scan starts. Hidden folders can be scanned, off by default. |
| Tag inspection and a searchable library | Implemented; lists remember their layout (0.8.65) | Database-backed paging, filtering and sorting across the whole library. Inspection also shows stored custom text fields (0.8.59). Since 0.8.65 desktop lists remember their column order, widths, sort and rows per page across restarts, and the lists that page share First, Back, Next and Last with 25, 50, 100 or 250 rows. |
| Library redesign | Implemented (0.8.60) | Counted views (Needs attention, Ready to review, Recently changed, No cover, Lossless), filter chips, covers, a details pane, album cards in Albums and keyboard shortcuts. |
| Saved views | Implemented (0.8.59) | Saved Tracks views with their sort order, and CSV exports that pause and continue. Plex ratings, plays and playlists are not columns yet. |
| Formats | Implemented; Matroska and WebM since 0.8.62 | Verified tag and cover writes for MP3 and MP2 (ID3), M4A and audio-only MP4 (AAC, ALAC), FLAC, Ogg Vorbis, Ogg Opus, Monkey's Audio, WavPack (including hybrid), Musepack SV7 and SV8, AIFF and AIFF-C, DSF, DSDIFF and PCM WAV (ID3 chunk and RIFF INFO, 0.8.61) and WMA. Raw AAC/ADTS and SHN are not tagged; SHN converts to FLAC. 0.8.62 adds Matroska and WebM audio with BeatNeat's own tag writer, and an opt-in `.mka` name for audio-only WebM and MKV files, which Plex, Jellyfin, Emby and Navidrome skip. |
| Platforms | Implemented (0.8.51); Windows installer built on GitHub (0.9.0) | Guided installers cover Windows, Linux and macOS. Windows has desktop validation and Linux has CI coverage. GitHub's Mac runners have passed the automated checks for several releases. Testing the desktop by hand on macOS is still pending. The Linux x86-64 Docker image passed an isolated CLI, loopback HTTP and stdio MCP smoke. Since 0.9.0 GitHub Actions builds the unsigned Windows installer and the guided setup archive from the tagged source, each with a GitHub build record. [Platform support and limits](automation.md#platform-support-and-limits) |
| Guided installer | Implemented (redesign 0.8.58) | A graphical setup (Your music, Programs, Extras, Review and install, then Installing and Done) whose Programs step takes FFmpeg and Chromaprint from a package manager, a verified archive or your own copy, and a redesigned text setup. Model downloads pause and continue (0.8.60). Windows setup checks for running programs before it replaces files (0.8.68). On Windows, first-run setup can get Chromaprint and connect a free AcoustID account (0.8.69). |
| Startup and updates | Implemented | The desktop shows startup steps, measured progress and available timing estimates. Since 0.8.64 the startup screen appears at once and has Cancel. It waits outside the library during a reserved update. The desktop, CLI, HTTP server and MCP check installed package identity and stop taking new work when code changes. Update checks only notify you; both choices of **Update releases** find 0.9.0, a final GitHub release. |
| Scale | Implemented | Measured at 146,000 tracks and on a 300,000-track synthetic library; Review stays responsive after a write at 300,000 tracks. 0.8.62's browser Review shows its first 50 rows in 137 ms (p95, warm) on the same library. The Genre explorer's first figure takes about 1.5 s on a 150,000-track library (0.8.63). Review opens and shows the whole queue of a 150,000-track library in 2.32 s, a median (0.8.65). With Navidrome on, applying changes to 50 songs on a 300,000-song server takes 4.7 s (0.8.68). |
| Analytics | Implemented (Genre explorer 0.8.63) | Analytics charts of the library that open exactly the tracks they count (0.8.61). The Genre explorer (0.8.63) shows genres over time: streams and shares by year, a decade grid, lifecycle lines, decade-to-decade flows, a family tree, a genre network, one or two artists album by album, mood by tempo, and what you own against what you play. 0.8.64 adds a range of years and Plex plays by the year they were played. 0.8.67 adds one row of folder, genre and year filters that stays with you across tabs, plays over all time or the last twelve months, original release years, musical keys by tempo, and artists compared by shared styles. |

**Identification and research**

| Capability | Status | Notes |
|---|---|---|
| Chromaprint identification | Implemented | Algorithm 2 only; the source identity is revalidated. On Windows, BeatNeat can get Chromaprint during first run or in Settings, checking the download and trying the tool first (0.8.69). |
| AcoustID and MusicBrainz evidence | Implemented | Bounded requests, normalized caches and human Review; an optional self-hosted MusicBrainz mirror. Lookups use your own AcoustID user API key ahead of the 1 January 2027 change (0.8.52), and a Test button checks each stored key (0.8.61). Since 0.8.69 **Connect account…** gets the key by approving a link in a browser, in setup, in Settings or from the terminal. |
| MusicBrainz round trip | Implemented (0.8.61) | An on-request check compares matched tracks with MusicBrainz's current data and puts the differences into Review. A read-only report lists an artist's albums the library lacks, with a CSV export. For an album research found no release for, MusicBrainz's Add Release form opens filled in from the reviewed tags, to finish on the website. |
| Contributing to AcoustID | Implemented, opt-in | Approved, strong fingerprint links, with a preview of exactly what is sent and your own AcoustID user API key. |
| Exact source edition | Implemented, opt-in | Barcodes, catalog numbers, release IDs and disc IDs (also from complete CUE sheets and rip logs) and Discogs release links corroborate the edition. |
| Original-album research | Implemented | Deep Research uses MusicBrainz chronology plus Wikidata, Apple and optional Discogs catalogs, with explicit parent-album, single and Various Artists policies; unproven results stay unresolved. |
| More evidence for hard tracks | Implemented, opt-in (0.8.60) | Wikidata release evidence in Review (public-domain facts, informational only). Last.fm community tags as genre evidence, for personal use and off until Last.fm approves the attribution. An AudD paid recognition pilot, off by default: one approved excerpt of up to 10 seconds per track, within a spending limit. |
| Calibrated confidence | Implemented | Song, album and date confidence per field, with a confidence threshold setting (80-99 %, default 95 %) used everywhere in Review and Full Auto. |
| Accuracy report and refit | Implemented (0.8.58) | A monthly, read-only report of how often confident proposals were right, by field and by evidence kind, with 95 % intervals. A refit of the confidence model is applied only after you confirm it, with Undo. |
| AI research and cover reading | Implemented, opt-in | A cited research report and cover reading as evidence only, with Claude, OpenAI, Grok, Gemini, a custom OpenAI-compatible endpoint, Ollama or LM Studio. Only provider-returned sources count, under per-feature cost limits. |
| Speech recognition of untitled clips | Implemented, opt-in | A local speech add-on. |

**Review, rules and automation**

| Capability | Status | Notes |
|---|---|---|
| Library-curation rules | Implemented | Album-choice, release, credit and compilation rules are settings, each with an explanation and a real example; a rule-conflict detector refuses settings without a winner. |
| Field write policies | Implemented | Per field: propose changes, fill only if empty, change only on strong evidence, or never change. Approvals, Full Auto and every interface honor them. |
| Review | Implemented (workbench 0.8.58; exact differences, Approve as is and the Apply summary 0.8.65) | Keep, Now and Proposed side by side per field, a filters rail with live counts, the Proposal and Why cards, a floating bar for several rows, "Approve the N that agree", Album mode (0.8.54) and one amber Apply bar. Since 0.8.65 Review shows changes in capitalization, punctuation, spacing and Unicode, look-alike characters included, and **Keep** saves the exact value. A song can be approved as it is, alone or many at once, and a cover chosen in Review is saved with its approval. Dates use the most precise evidence that agrees. The Apply confirmation opens with the effects of the write and a searchable list of every change. |
| Review in a browser | Implemented, opt-in (0.8.62) | Off by default. Read and decide Review in a browser on this computer, and control the server's jobs. Apply from the browser has its own setting: an exact preview of up to 256 approved tracks, a check in BeatNeat (Windows Hello by default) and a separate amber confirmation. The page answers only this computer's loopback addresses and never receives the API token. It can approve a song as it is (0.8.65), and its Apply preview lists each song's repairs before you confirm (0.8.67). |
| Tag editor and spreadsheet import | Implemented, opt-in (0.8.53) | Declarative batch actions (set, clear, replace text, change case, closed-field templates, split and join) and CSV import matched by exact path or track ID, each as one previewed batch with one Undo. Unlimited batches and an import summary (0.8.58); custom text fields and tags from file and folder names (0.8.59). |
| Track lists and album details | Implemented (0.9.8) | For an album no database knows: paste a track list and its lines pair with the selected songs by title, number, file name, length or order, never across discs, with every pair in the preview; or copy the album details and the cover from one song to others without clearing a field. Both have Undo. |
| Artist names in your own alphabet | Implemented, opt-in (0.9.8) | The artist's main MusicBrainz name in your language ("Tikhiy Lis" for "Тихий Лис"), looked up after you confirm and written to every song of that artist with a preview and Undo. Your own spellings come first. |
| Long jobs | Implemented (0.8.61); a restart-safe Pause for every job since 0.8.62 | Every long job has Start, Pause, Continue and Cancel, with one progress line and the time left. Pause keeps the work and Cancel asks first. 0.8.62 keeps a paused job's place across a restart for every job, the window's own jobs included. An optional icon beside the clock shows the local server's current job and its progress (0.8.68); its panel offers Pause, Continue and Cancel for an eligible job and shows health and logs (0.8.69). |
| Unattended processing | Implemented, opt-in | Full Auto writes strong evidence and only the confident fields of moderate evidence, with Pause, Continue, Cancel and Undo per item or per album move; large runs never split an album. Since 0.8.69 it leaves songs that could lose history in Jellyfin or Emby for Review by default. |
| Intake inbox | Implemented, opt-in | Chosen folders are scanned and researched into Review on a schedule and compared with the copies already in the library. Full Auto on inbox items is a separate setting, off by default. |
| Naming templates and target preview | Implemented | Keep-current plus six Windows-safe naming presets and a closed-field custom template; Apply needs explicit approval. |
| Companion files | Implemented transactionally | Lyrics files and back, disc and full-size cover images follow renames, moves, Apply and Full Auto, and go to recovery with a removal. Scans, logs and playlists follow a whole album (0.9.2). [Full Auto](user-guide/full-auto.md) asks again for new companion destinations and keeps paths that cue sheets need. Local M3U and M3U8 playlist files follow confirmed moves and removals, with Undo (0.8.60). Since 0.8.64 the playlists are checked in the background, so a move or rename checks only the moving songs' folders, and a playlist it missed is offered later to catch up. |
| Decision and transaction history | Implemented; a stopped Bulk Apply keeps its written files (0.8.65) | Immutable Review snapshots plus append-only journals; Activity shows what each write replaced. Interrupted changes can be checked and resolved from the notice (0.8.61). Since 0.8.65 a stopped Bulk Apply keeps the files already written and names the blocked file and the reason, and Activity can undo everything the batch wrote. Since 0.8.67 Home names a change stopped by a disconnected drive or a busy file and offers **Try again now**, and Activity can undo a group of Review changes or one song. Since 0.8.69 Activity can compare an earlier failed conversion, companion change or removal with the files you have now. |
| Home and Tools | Implemented | Home's cards put what needs you first (0.8.59); Tools opens on a ranked Library check-up with an optional weekly deep check-up. Back and Forward work on every screen (0.8.61). 0.8.62 makes Home's header more compact and adds a Needs you control to each page's title bar. Help lists the settings related to each page with their current values, and the guide is published as a website with search (0.9.0). |
| Scripting and AI automation | Implemented | CLI, authenticated loopback HTTP API and MCP server over the same services (549 operations in 0.8.64, 558 in 0.8.65, 574 in 0.8.67, 578 in 0.8.68 and 581 since 0.8.69), with preview and confirmation IDs for every write. A read-only window runs its writes on the automation server that holds the writer lease. Since 0.8.67 connected AI apps can look and prepare changes, and letting them apply changes is a separate choice, off for new libraries. Free-form action scripting is not provided. |
| AI assistant in the app | Implemented, opt-in | Answers questions about the library with the model you choose. It prepares exact previews of tag, genre, cover and duplicate-swap changes; only the window confirms them. File names only by default. Since 0.8.67 the guide offers to set it up once after a new installation, finds Ollama or LM Studio on this computer or takes a cloud key, and tests the connection. |
| Plugins | Implemented, opt-in (0.8.62) | Only plugins on the signed reviewed list install, each permission is ticked by you, and each plugin runs sealed in WebAssembly inside the system's sandbox. A plugin's check, source or report runs with the same Pause, Continue and Cancel as every long job. Plugins propose into Review and never write, and their proposals are never approved automatically. Your own unsigned plugins install in developer mode. See [Plugins](plugins.md). |

**Covers, lyrics, loudness and tags**

| Capability | Status | Notes |
|---|---|---|
| Cover artwork discovery | Implemented safely | Cover Art Archive, Apple (with a storefront setting), Deezer, linked Discogs, local folders and optional Plex, fanart.tv, TheAudioDB, Last.fm and Brave Image Search, with validated previews and cross-provider agreement. Licensed show posters for live recordings, opt-in (0.8.60). |
| Artwork embedding and folder images | Implemented transactionally | Write a cover and Folder artwork tool pages; identical covers are skipped and larger covers kept; an optional size cap with a verified full-size folder image. Since 0.8.65 the cover chosen in Review is embedded by a confirmed Apply, named in its preview and covered by its Undo. Since 0.8.67 an MP3 without tags can receive its first cover. |
| Artist images | Implemented (0.8.54) | A gallery of photos for exactly matched artists with source, licence and credit, saved to the artist folder or set as the Plex artist poster, with Undo. Since 0.8.67 a picture can also be saved in the artist's folder for Kodi or Navidrome. |
| Lyrics | Implemented, opt-in | Reviewed LRCLIB lyrics fill empty lyrics tags per track, or for an album or the library in batches (0.8.52); synced lyrics can also be saved as `.lrc` files. |
| Loudness and leveling | Implemented, opt-in | ReplayGain 2.0 and R128 tags by default, verified lossless gain for MP3 and, since 0.8.61, AAC-LC in M4A and MP4 files, or opt-in re-encoding, for tracks, albums, folder trees or the library at -18, -14, -16 or -23 LUFS. |
| BPM and key | Implemented, opt-in | Local, offline measurement in resumable batches; writes fill empty tags by default. Since 0.8.64 the whole library can be measured overnight, a few hours each night. Since 0.8.67 longer songs use up to three samples, results show how many agree, and an earlier estimate that can't be confirmed is never suggested for writing. |
| Mood | Implemented, opt-in (0.8.58) | Energy and Valence measured locally (CLAP and Essentia models), each with an Unknown state below an 80 % confidence bar, four broad mood labels, and each axis confirmed in Review. The held-out replay matched 134 of 142 Energy and 49 of 59 mood suggestions. Measured overnight with tempo and key since 0.8.64. |
| Genres | Implemented | Genre repair with several genres per file, a bundled MusicBrainz genre tree that prefers the specific genre, Discogs styles as evidence or, with a setting, as genre proposals (0.8.58), and Last.fm tags as evidence (0.8.60). Since 0.8.65 Review offers the file's current genres as chips to keep beside the proposal. |
| Classical work and movement | Implemented, opt-in | Work, movement name and number from cached MusicBrainz relationships. |
| Orchestra and soloist credits | Implemented, opt-in (0.9.8) | From the approved recording's MusicBrainz credits, beside the conductor (0.9.6). Soloists come with their instrument or voice and only on classical recordings (ID3v2.4 `TMCL`, Vorbis `PERFORMER`). Which players show them is not yet checked. |

**Audio, duplicates and media servers**

| Capability | Status | Notes |
|---|---|---|
| Audio integrity audits | Implemented | A full-decode check (FLAC checksums, decoder errors, decoded length) and an audio-origin audit (lossy origin, upsampling, padded bit depth) with a spectrogram on demand. Both are read-only and resumable. Since 0.8.64 the full-decode check also finds MP3s that play with glitches because frames are missing or damaged, and can run that check alone, without a decode. Since 0.8.65 measuring goes on past damaged files, and **Unreadable files** lists only files that can't be played. |
| Repairs | Implemented transactionally | Truncated final frames, duration headers (Xing, Info and VBRI), stray bytes after ID3, RIFF-wrapped MP3 and MPEG Layer II under an `.mp3` name, each proven by decoding. Manual repair can also correct checksums, replace a malformed VBRI header, remove an unplayed first frame or clear zero bytes before or between intact frames. The preview locates damage and warns of missing audio. Each repair has its own Undo. |
| Format conversion | Implemented transactionally | FLAC, ALAC, WAV, AIFF, MP3, AAC, Opus and Ogg Vorbis; beside the original by default, a mirror tree, Replace with Undo, or export only; every output verified by decoding. Since 0.8.67 the preview says whether the original stays or goes to the recovery folder, and WAV and SHN to FLAC previews list the tags and front cover the FLAC will get. |
| Duplicate evidence and cleanup | Implemented safely; redesigned page (0.8.65) | Groups copies only with proof, ranks them by measured audio quality, keeps whole albums together and carries playlist entries, ratings and play counts to the kept copy in Plex and, since 0.8.64, in JRiver and Kodi. Files with a video track stay out (0.8.61), and comparisons continue where they paused. Removal is confirmed and recoverable, never permanent. Since 0.8.65 groups and copies stay on the left and the ranking on the right, **Decides** marks the ranking fact on its compare card, and the page remembers its layout. Since 0.8.67 removing a whole album counts every file in the button and the confirmation. |
| Album completeness | Implemented | Missing tracks and discs of the chosen edition, from cached tracklists, and missing albums of an artist (0.8.61); read-only. |
| Plex | Implemented, opt-in; background updates and playlists from Library and Review (0.8.65) | Exact-path metadata and poster updates with verification, artist repair and merge, Various Artists regrouping, playlist entries that follow moved files, playlists from saved rules (0.8.54) ordered by key and energy (0.8.59), supervised removal of repeated tracks inside playlists (0.8.60), and opt-in artist and album NFO files with a check of what Plex shows; never writes Plex's database. Since 0.8.65 automatic updates scan the changed folders first and then find the updated items, while Apply, Bulk Apply and Approve all stay available. Unfinished updates retry overnight (on by default), and ratings, plays and playlist places a stopped batch dropped are recovered at the next start. Plex playlists open from Library and Review, from the selected tracks or the current filter, also while the server holds writing. |
| Jellyfin, Emby and Navidrome | Implemented, opt-in; more planned after 0.9.0 | Scoped refreshes after verified writes; a read-only warning when Lidarr can retag the same files. Each connection notes that it skips `.webm` and audio-only `.mkv` names (0.8.62). Navidrome (0.8.67): Apply writes the new tags, lets Navidrome read them and then moves the file, which helps keep plays, ratings and playlist places; a player key can replace the stored password; a saved playlist recipe can write an `.m3u` file for it; and approved album covers (opt-in) and artist pictures can be saved in its folders. With Navidrome on, Apply and Undo of 50 songs take under 5 seconds (0.8.68). Jellyfin and Emby (0.8.69): previews count the songs that could lose playlist entries, play counts or favourites, and Full Auto leaves them for Review by default. On the roadmap: playlists and plays that follow moves, in Jellyfin first and then Emby. |
| JRiver Media Center and Kodi | Implemented, opt-in (0.8.63, 0.8.64; Kodi pictures and playlist repairs 0.8.67) | After a rename, move or rewrite the program follows the file and keeps its rating, plays and last played, in the same Apply preview and Undo (0.8.63). When Duplicates removes a copy, the kept copy gets its ratings and plays and its places in JRiver's playlists, and Kodi's own playlist files follow renames, moves and removals (0.8.64). A Test, a read-only Check, a daily read-only copy of ratings and plays, and Kodi's Clean only on request with a preview. Never a tag field, never a file deletion. Changes are sent on request by default. JRiver's field changes need a checked build (MC 34.0.71 today), and Kodi's sending with each Apply is available on the verified Kodi 22.0 releasecandidate build (JSON-RPC 13.2000.0). Since 0.8.67 Kodi gets reviewed album pictures in its folders and repairs of saved playlists from verified path history, both with Undo and also while Kodi is offline; a group of new album pictures has one Undo since 0.8.68. |
| Tag writing, rename and move | Implemented transactionally | Manifest-bound authorization, verified backup and staging, no-replacement promotion, source revalidation, recovery, history and restart-safe Undo; every value a write does not manage is preserved. |
| Permanent or unconfirmed duplicate deletion | Prohibited | Evidence never grants source-removal authority; removal is confirmed and recoverable only. |

## Feature table

The closest tools for a large, Plex-served library, by area. Every mark has a source in the tool's
own documentation; a **?** means no current official source was found, not that the tool lacks it.

| Mark | Meaning |
|---|---|
| ✓ | Built in, or an official or widely used plugin, component or web source |
| ◐ | Partial: limited, read-only, a third-party add-on, or some formats only |
| ✗ | Confirmed absent, or deliberately excluded |
| ? | Not verified |
| – | Not applicable |

In the BeatNeat column, a note in brackets such as "more planned" says what is planned. The mark
itself stands until that work is released.

**Identification and metadata sources**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Acoustic fingerprint (AcoustID / Chromaprint) | ✓ | ✓ | ✓ | ✗ | ◐ | ✓ | ◐ |
| Lookup by tags against an online database | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Unattended whole-library identification | ✓ | ✓ | ✓ | ✗ | ? | ✓ | ✓ |
| Exact edition from barcode, catalog number or disc ID | ✓ | ◐ | ? | ✓ | ◐ | ? | ✓ |
| Contributing fingerprints to AcoustID | ✓ | ✓ | ✓ | ✗ | ? | ✓ | ? |
| Self-hosted metadata mirror | ✓ | ✓ | ✓ | ◐ | ◐ | ? | ? |
| Speech recognition of untitled clips | ✓ | ? | ✗ | ✗ | ✗ | ? | ✗ |
| MusicBrainz | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Discogs | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Apple Music / iTunes | ✓ | ✗ | ◐ | ✓ | ? | ? | ◐ |
| Submitting a new release to MusicBrainz | ✓ | ✓ | ◐ | ? | ? | ? | ? |
| User-defined sources (scripts, plugins) | ◐ | ✓ | ✓ | ✓ | ✓ | ? | ✓ |

**Tags, formats and album choice**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| FLAC / Ogg Vorbis / Opus | ✓ | ✓ | ✓ | ✓ | ? | ✓ | ✓ |
| MP4 / M4A | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| APE / WavPack / Musepack | ✓ | ✓ | ✓ | ✓ | ? | ✓ | ✓ |
| WAV / AIFF tags | ✓ | ✓ | ✓ | ✓ | ? | ◐ | ◐ |
| DSF / DFF | ✓ | ✓ | ✓ | ✓ | ◐ | ? | ◐ |
| Custom and multi-value fields | ◐ | ✓ | ◐ | ✓ | ? | ? | ✓ |
| Tags from file and folder names | ✓ | ? | ? | ✓ | ? | ? | ? |
| Prefers the original album over a compilation | ✓ | ◐ | ✗ | ✗ | ✗ | ◐ | ? |
| Preferred-release rules | ✓ | ✓ | ✓ | ✗ | ? | ✓ | ? |
| Original release date | ✓ | ✓ | ✓ | ◐ | ? | ? | ? |
| Genre canonicalisation or tree | ✓ | ◐ | ✓ | ? | ? | ✓ | ◐ |

**Covers, lyrics, loudness and audio quality**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Covers from online sources | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Cover size and quality checks, upgrades | ✓ | ◐ | ◐ | ◐ | ? | ◐ | ? |
| Back, booklet and artist images | ◐ | ✓ | ? | ✓ | ◐ | ✓ | ◐ |
| Missing or inconsistent cover report | ✓ | ? | ◐ | ? | ? | ◐ | ? |
| Lyrics | ✓ | ◐ | ✓ | ✓ | ✓ | ? | ? |
| ReplayGain (track and album) | ✓ | ✓ | ✓ | ✗ | ✓ | ? | ? |
| Lossless MP3 gain change | ✓ | ✗ | ? | ✗ | ✓ | ? | ? |
| BPM and key | ✓ | ◐ | ✓ | ✗ | ◐ | ◐ | ✓ |
| Mood or energy | ✓ | ✗ | ◐ | ✗ | ? | ✓ | ◐ |
| Fake-lossless and transcode detection | ✓ | ✗ | ✗ | ✗ | ? | ? | ? |
| Spectrogram view | ✓ | ✗ | ✗ | ✗ | ? | ? | ✓ |
| Full decode and corruption check | ✓ | ✗ | ✓ | ✗ | ✓ | ? | ✓ |
| MP3 structural repair | ✓ | ✗ | ✗ | ✗ | ◐ | ? | ✓ |
| Format conversion | ✓ | ✗ | ✓ | ✗ | ✓ | ? | ✓ |

**Duplicates, renaming and editing**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Duplicates by audio content | ✓ | ✗ | ? | ✗ | ◐ | ✓ | ✓ |
| Keeper chosen by quality rules | ✓ | ✗ | ✓ | ✗ | ✗ | ✓ | ? |
| Ratings, plays and playlists carried to the kept copy | ✓ | ✗ | ? | ✗ | ✗ | ? | ? |
| Preview, then recycle or quarantine (never delete) | ✓ | ✗ | ◐ | ✗ | ? | ✓ | ◐ |
| Missing tracks of an album | ✓ | ◐ | ✓ | ? | ? | ✓ | ? |
| Missing albums of an artist | ✓ | ? | ✓ | ? | ? | ? | ? |
| Rename from tags by template | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Logic or scripting in templates | ✗ | ✓ | ✓ | ✓ | ? | ✓ | ? |
| Companion files follow a move | ✓ | ✓ | ✓ | ◐ | ✓ | ? | ✓ |
| Playlist files follow a move | ✓ | ? | ✓ | ? | ? | ? | ? |
| Batch tag editing | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Watch folders, automatic import | ✓ | ✗ | ✓ | ✗ | ✓ | ✓ | ? |

**Review, safety, media servers and automation**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Undo of tag writes | ✓ | ✗ | ✗ | ✓ | ? | ✓ | ◐ |
| Undo of renames and moves | ✓ | ✗ | ✗ | ? | ? | ✓ | ? |
| History that survives a restart | ✓ | ? | ◐ | ? | ? | ✓ | ? |
| Removals recoverable, never permanent | ✓ | – | ✗ | ? | ? | ◐ | ? |
| Explains why a change is proposed | ✓ | ◐ | ◐ | ✗ | ✗ | ◐ | ◐ |
| Calibrated confidence with a threshold | ✓ | ◐ | ◐ | ✗ | ✗ | ? | ? |
| Plex | ✓ | ✗ | ◐ | ✗ | ✗ | ◐ | ✗ |
| Jellyfin, Emby and Navidrome | ◐ (more planned after 0.9.0) | ✗ | ◐ | ✗ | ✗ | ? | ✗ |
| JRiver Media Center and Kodi | ◐ | ✗ | ◐ | ✗ | ✗ | ? | ✗ |
| Server user data carried across file moves | ✓ | ✗ | ✗ | ✗ | ✗ | ? | ✗ |
| HTTP API | ✓ | ◐ | ✓ | ✗ | ✓ | ? | ✓ |
| MCP server for AI agents | ✓ | ✗ | ✗ | ✗ | ✗ | ? | ✓ |
| In-app AI assistant | ✓ | ✗ | ◐ | ✗ | ✗ | ? | ✓ |
| Plugins | ◐ | ✓ | ✓ | ◐ | ✓ | ? | ✓ |

**Platforms and scale**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Windows | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| macOS | ◐ (automated checks passed, manual testing pending) | ✓ | ✓ | ✓ | ✓ | ✓ | ◐ |
| Linux | ◐ (CI coverage) | ✓ | ✓ | ✗ | ◐ | ✓ | ◐ |
| Docker or headless server | ✓ (local smoke) | ✗ | ✓ | ✗ | ✗ | ✓ | ◐ |
| Browser interface | ◐ | ✗ | ◐ | ✗ | ◐ | ✓ | ◐ |
| Several languages | ✗ | ✓ | ✗ | ✓ | ? | ✓ | ✓ |
| Library statistics and charts | ✓ | ✗ | ✓ | ? | ? | ◐ | ✓ |
| Genres over time | ✓ | ✗ | ? | ? | ? | ? | ◐ |
| Charts that open exactly the tracks they count | ✓ | ✗ | ? | ? | ? | ? | ? |
| What you own against what you play, by genre | ✓ | ✗ | ? | ? | ? | ? | ◐ |
| Documented use at 100,000+ tracks | ✓ | ? | ◐ | ? | ◐ | ✓ | ? |

Notes:

- The Linux and macOS entries cover their guided installers and state the available validation.
  The x86-64 Docker image has a headless runtime with managed recovery and a null credential store
  by default. [Headless Docker](user-guide/docker-headless.md)
- BeatNeat's Jellyfin, Emby and Navidrome mark is partial: it refreshes the written items, as
  beets' plugins do, while Plex gets the full integration. Navidrome reads new tags before a
  move, takes a player key and gets playlist files and pictures (0.8.67), and previews warn before
  a change could cost history in Jellyfin or Emby (0.8.69). Carrying playlists and plays across
  moves in Jellyfin, then Emby, comes after 0.9.0, and the mark is reviewed as it ships.
- Navidrome reconnects a moved or renamed file to its ratings and plays itself, through its
  Persistent IDs. Its documentation says this can fail when a file is moved and retagged in the
  same operation (Navidrome documentation, read 6 December 2026).
- BeatNeat's JRiver and Kodi mark is partial. Both follow moves and keep ratings and plays
  since 0.8.63, and do the same for a removed duplicate since 0.8.64. Kodi gets album pictures and
  playlist repairs since 0.8.67. Changes are sent on request by default. Kodi 22.0
  releasecandidate with JSON-RPC 13.2000.0 supports With each Apply.
- beets' kodiupdate plugin only asks Kodi to update its library after a beets change, and beets
  has no JRiver plugin (beets plugin index, read 6 December 2026).
- The browser mark is partial (0.8.62): Review, decisions, job controls and, behind its own
  setting, Apply, on this computer only. SongKong's web interface is its main interface, and beets'
  web plugin is experimental.
- The plugin marks are partial (0.8.62). Reviewed plugins install, run in a sandbox and propose
  into Review; they never write. A plugin source adds evidence to Deep Research. Only plugins on
  the reviewed list that ships with BeatNeat install, or your own in developer mode.
- The watch-folder mark is the intake inbox: it scans on a schedule and writes only after an
  approval or, when enabled, through Full Auto's rules.
- BeatNeat's playlist-file mark covers M3U and M3U8 files in the library folders, which follow
  confirmed moves and removals since 0.8.60, as beets' playlist plugin does with its `auto` option.
  Kodi's own playlist files follow them since 0.8.64, and saved Kodi playlists can be repaired
  since 0.8.67.
- BeatNeat's custom-field mark is partial: custom text fields can be set or cleared since
  0.8.59, and stored custom text is shown, but frames a write does not manage are not edited.
- BeatNeat's cover mark is partial: back, disc and artist images are handled, booklet pages are
  not. Artist pictures can also go to Kodi's and Navidrome's artist folders since 0.8.67.
- Mood is a normal add-on since 0.8.58. Helium's mark is partial: its Temperature is a 1-10 energy
  scale, and mood analysis was not found in its release posts or on its features page.
- The genres-over-time mark is the Genre explorer (0.8.63). Helium's mark is partial: its Insights
  (Premium) show the top artists, labels and years for one genre, or the top artists, genres and
  labels for one year. They compare no years and show no links between genres (Helium help, read
  6 December 2026).
- Picard submits a cluster to MusicBrainz's Add Release form, which you finish on the website;
  BeatNeat's Add to MusicBrainz works the same way. beets' mbsubmit prints a track list for
  MusicBrainz's track parser.
- Picard 3's plugin registry had 31 plugins on 6 December, including ReplayGain 2.0 (with rsgain),
  and no lyrics, Discogs, BPM or mood plugins; those marks rely on Picard 2 plugins.
- Helium's MCP server is a Premium feature with access tokens, local connections only and every
  write approved in Helium's window; its AI assistant (Premium) uses Claude Code, OpenAI Codex or an
  Anthropic, OpenAI or Gemini key.
- Picard and beets are the broadest general-purpose taggers; Mp3tag and foobar2000 are built around
  manual and scripted editing; SongKong and Helium are the closest to BeatNeat's automatic fixing.

## Other tools at a glance

Tools outside the feature table that overlap with part of BeatNeat.

| Tool | What it is | Notes |
|---|---|---|
| JRiver Media Center | Player and library manager for Windows, macOS and Linux; MC 36 is current | Its Media Network web service can be told a file's new location, so an entry keeps its history. BeatNeat has connected to it since 0.8.63; its field changes are checked on MC 34.0.71. |
| Kodi | Free media center for Android, Linux, macOS, iOS, tvOS and Windows | Its scanner gives a moved file a new song with no history, and its Clean removes songs whose files it can't find. BeatNeat has carried the history across since 0.8.63. Kodi 22 was still a release candidate on 6 December 2026. |
| Jellyfin, Emby and Navidrome | Media servers that BeatNeat refreshes after a write | Navidrome reconnects a moved file to its ratings and plays itself, unless the file is moved and retagged in one step. No tool was found that carries ratings or plays across moves for Jellyfin, Emby or Kodi (searched 6 December 2026). Since 0.8.69 BeatNeat's previews warn before such a loss in Jellyfin or Emby; carrying the history comes after 0.9.0, for Jellyfin first. |
| MediaMonkey | Windows and Android player and library manager; 2027 in public beta | AutoPlaylists from search rules, an Android app. The 2027 beta adds a Duplicate Manager that compares audio signatures or fingerprints when it has them. Its help says tag changes can't be undone. |
| MusicBee | Windows player and library manager | Auto Playlists, custom and virtual tags, lyrics for the playing track (per its community wiki). |
| Kid3 | Tag editor for desktop systems and Android | Matroska and WebM tags (since 3.10), raw frame editing. |
| TagScanner | Windows tag editor and renamer | Tags from file and folder names, one-click playlists, export to HTML, XML or CSV. |
| puddletag | Linux tag editor similar to Mp3tag | Manual editing with actions and tag sources. 3.0.0b1 (4 December 2026) is its first pre-release since 2.5.0 in July 2025; it moves to Qt 6 and removes its duplicate finder. |
| Jaikoz | JThink's tagger, sister to SongKong | 12.7 (2 December 2026) adds regular expressions in Find and Replace, four more formats and a Bandcamp matcher. |
| Lidarr | Artist monitor and downloader with retagging | Monitors artists and downloads releases, which is out of scope here. |
| Plex and Plexamp | The media server and its music player | Sonically similar tracks, Sonic Adventure and Guest DJ (Plex Pass). Plexamp's 4.75 betas show Genre, Style, Mood and Decade Radio as grids. BeatNeat fixes the files and metadata Plex reads. |
| Roon | Music player and library manager | 2.76, in early access since 3 December 2026, adds a booklet viewer and a list of albums whose files are gone. Roon can delete permanently. |
| Mixed In Key 12 | Key, BPM and energy analyser for DJs | Energy Level 1-10, automatic cue points, and in 12 Pro a Dynamic Playlist by key and energy. |
| beaTunes 6 | BPM, key and colour analyser with inspections | Colour and segment analysis, tag inspections; a subscription since 6.0. |
| Lexicon | DJ library manager | DJ software sync, 14 languages, Linux since 1.12. 1.12.5 (3 December 2026) builds in OpenKeyScan as its key analysis. |
| OneTagger | DJ-focused tagger | Beatport, Traxsource, Bandcamp and Spotify sources, Shazam identification; no release since 2023. |
| Yate and Meta | macOS taggers | Yate 10.2 previews renames as renames or moves; Meta 2.7 (5 December 2026) adds a Genres editor and full dates in the Year tag. |

## Where BeatNeat leads

Each lead names the closest competitor, so the claim can be checked. There are 11 leads, as on
6 December, when genres over time joined them.

- **Write safety and Undo.** Every tag, path, cover, sidecar, companion, playlist-file,
  conversion, leveling and repair write revalidates the source, verifies a backup, journals its
  intent, never replaces an occupied path, verifies the result and can be undone after a restart.
  A stopped Bulk Apply keeps the files it finished, and Activity can undo them together (0.8.65).
  SongKong's selective undo (12.7) is the closest. Mp3tag undoes the last operations;
  MediaMonkey's help says tag changes can't be undone.
- **Never deletes.** Removal goes to BeatNeat's managed recovery folder by default (local
  drives since 0.8.52, shares always) or, for local files you choose, to the Windows Recycle Bin,
  with no permanent fallback. Lidarr and Roon can delete permanently.
- **Original-album research and exact editions.** Deep Research works out, per track, the album a
  recording first appeared on, and can prove the source pressing from barcodes, catalog numbers,
  disc IDs and rip logs. Picard, beets and SongKong prefer release types, earlier dates or
  countries; none researches per track.
- **Calibrated, explained proposals.** Each field carries a calibrated confidence against a
  threshold you set, and Why this proposal names the deciding rule. Full Auto writes only the
  confident fields, and a monthly report measures the accuracy with error bars (0.8.58). Picard
  shows a similarity score and beets a percentage; neither is calibrated or measured.
- **Curation rules and field policies.** Every rule is a setting with an explanation and a real
  example, guarded by a rule-conflict detector and an impact preview, and each field can be locked
  or filled only if empty. SongKong and bliss have match options; none detects conflicts.
- **Duplicates.** Groups need proof, versions stay apart, music videos stay out, copies are ranked
  by measured quality and whole albums stay whole. Playlists, ratings and plays move to the kept
  copy in Plex and, since 0.8.64, in JRiver and Kodi. Lexicon (for DJ libraries) is the closest.
  beets 2.14 upgrades by bitrate, Helium's free finder has "Keep recommended", mp3rgain 3.17
  hashes identical encodes and MediaMonkey's 2027 beta compares audio signatures; none is
  documented to carry media-server data.
- **Media servers.** For Plex: verified exact-path sync of tags and posters, artist repair and
  merge, Various Artists consolidation, split-album merges, user data carried across renames and
  removals, playlists from saved rules ordered by key and energy, and NFO sidecars checked against
  what Plex shows. For JRiver Media Center and Kodi (0.8.63, 0.8.64): ratings, plays and last
  played follow renames, moves and removed duplicates, with a preview and Undo. Navidrome reads
  new tags before a song moves, which helps keep its plays (0.8.67), and for Jellyfin and Emby
  previews count the songs whose history a change could cost (0.8.69). Plex Linter is
  read-only, and other tools, beets' plugins included, only trigger a rescan.
- **Automation and AI.** 581 operations in 0.9.0 through the CLI, an authenticated HTTP API and
  an MCP server, each media change with a preview and its confirmation ID, and AI from seven kinds
  of provider, cloud or local; connected AI apps apply changes only if you allow it (0.8.67).
  Every long job has the same Start, Pause, Continue and Cancel on every interface. Helium's MCP
  server and AI assistant (both Premium) are the closest; Synthseek's MCP server automates
  downloading rather than cleanup.
- **Audio verification.** A library-wide full-decode check that also finds MP3s that play with
  glitches (0.8.64), an audio-origin audit with spectrograms, MP3 repairs, conversions and lossless
  MP3 and AAC gain, each proven by decoding. foobar2000 and beets verify decodes; Spectro and
  Fakin' The Funk detect fakes; none repairs with Undo.
- **Analytics and genres over time.** Thirteen Analytics tabs, from formats and quality to
  health, changes, Plex and an accuracy report. The Genre explorer (0.8.63, extended in 0.8.64
  and 0.8.67) shows how the library's genres rose, fell and connected: streams by year,
  decade-to-decade flows, a family tree, a genre network, one or two artists album by album, and
  what you own against what you play. Every mark opens exactly its tracks in Library, where the
  selection can become a Plex playlist or get a confirmed change with Undo. Helium's Insights
  (Premium) are the closest; they show one genre or one year at a time.
- **Scale, non-music content and accessibility.** Measured runs at 146,000 and 300,000 tracks;
  comedy clips, sound bites and test tones grouped by rules; documented screen-reader, keyboard and
  contrast support.

## Where BeatNeat matches

These were gaps on 21, 26 or 28 November and now match the leading tools, with BeatNeat's
preview, backup and Undo added. There are 27 areas, as on 6 December. The last four to join, on
6 December, were a browser interface, plugins and user-defined sources, JRiver Media Center and
Kodi, and listening statistics. 0.8.65 to 0.9.0 added to seven rows; each addition names its
version.

| Area | Now in BeatNeat | Comparable tools |
|---|---|---|
| Formats | Opus, AIFF, WavPack, Musepack and DSF writes (0.8.40-0.8.42); WAV and DSDIFF (0.8.61); Matroska and WebM (0.8.62) | Picard, beets, Mp3tag, Kid3, SongKong 12.11, Jaikoz 12.7 |
| Loudness | ReplayGain 2.0 and R128 tags, lossless MP3 gain, leveling (0.8.40, 0.8.45); lossless AAC gain (0.8.61) | rsgain, foobar2000, beets, MediaMonkey, mp3rgain, AACGain |
| Lyrics | LRCLIB lyrics and synced `.lrc` files, per track or in batches (0.8.40, 0.8.52) | beets, foobar2000, MusicBee, MediaMonkey |
| BPM and key | Local measurement and managed fields (0.8.49); the whole library measured overnight (0.8.64); up to three samples for a longer song (0.8.67) | beets, Helium, beaTunes, Mixed In Key, Lexicon |
| Mood and energy | Energy, Valence and four mood labels with an Unknown state, confirmed in Review (0.8.58) | SongKong (mood), Mixed In Key (Energy Level), Helium (Temperature) |
| Conversion | Eight targets, verified by decoding (0.8.44) | foobar2000, dBpoweramp, beets, MediaMonkey |
| Companion files | Lyrics and images follow moves and removals (0.8.41) | Picard, beets, foobar2000, Helium |
| Local playlist files | M3U and M3U8 files follow confirmed moves and removals (0.8.60); checked in the background, and Kodi's playlist files too (0.8.64) | beets (playlist plugin) |
| Genres | A genre tree and Discogs styles (0.8.47); styles as genre proposals (0.8.58); Last.fm tags as evidence (0.8.60) | beets (lastgenre), SongKong, Meta |
| Album completeness | Missing tracks and discs (0.8.39); missing albums of an artist (0.8.61) | SongKong, Jaikoz, Yate, beets (missing), Roon |
| MusicBrainz round trip | Re-check matched tracks as Review proposals, and add an unknown album through the Add Release form (0.8.61) | beets (mbsync, mbsubmit), Picard (Submit cluster as release) |
| AcoustID contributions | Approved strong links (0.8.40) | Picard, beets, Jaikoz, SongKong |
| Commercial recognition | An AudD pilot, off by default: one approved excerpt per track within a spending limit (0.8.60) | OneTagger (Shazam); Picard and foobar2000 add-ons |
| Other media servers | Jellyfin, Emby and Navidrome refreshes (0.8.48); Navidrome reads new tags before a move and takes a player key (0.8.67); warnings before history is lost in Jellyfin or Emby (0.8.69) | beets' plugins, Lidarr |
| JRiver Media Center and Kodi | Both follow renames and moves and keep ratings and plays (0.8.63); the same for removed duplicates, with playlists (0.8.64); Kodi album pictures and playlist repairs (0.8.67) | beets (kodiupdate, a library update only) |
| A browser interface | Review, decisions, job controls and, behind its own setting, Apply, in a browser on this computer; off by default (0.8.62) | SongKong, bliss, Lidarr, beets-flask, Tagr |
| Plugins and user-defined sources | Reviewed plugins that run in a sandbox and propose into Review; a plugin source adds evidence to Deep Research (0.8.62) | Picard 3 (31 plugins), beets, foobar2000, Navidrome (WebAssembly plugins), Lidarr |
| Batch tag editing | Tag editor with declarative actions (0.8.53); unlimited batches (0.8.58) | Mp3tag, Picard, foobar2000, Kid3, puddletag, TagScanner, Helium, Meta |
| Custom tag fields | Custom text fields in the tag editor and CSV import (0.8.59) | Mp3tag, Picard, Helium |
| Tags from file and folder names | A tag editor action with an exact preview that fills empty fields by default (0.8.59) | Mp3tag, TagScanner |
| Tag import | CSV import by exact path or track ID (0.8.53); an import summary and log (0.8.58) | Mp3tag, Kid3 |
| Saved views | Saved Tracks views with resumable CSV exports (0.8.59) | MediaMonkey, MusicBee, foobar2000 |
| Listening statistics | Plex, JRiver and Kodi plays by genre against what you own, and Plex plays by the year played (0.8.63, 0.8.64); plays over all time or the last twelve months (0.8.67). Plays are not Library columns yet | Helium (statistics about playing history, Premium) |
| Album at a time | Album mode in Review with one Undo (0.8.54) | Picard, beets |
| Rule-based playlists | Plex playlists from saved rules (0.8.54); mood bands (0.8.58); order by key and energy (0.8.59); from a Library or Review selection or filter (0.8.65); an `.m3u` file for Navidrome from a saved recipe (0.8.67) | MediaMonkey AutoPlaylists, MusicBee Auto Playlists, Navidrome smart playlists, Mixed In Key 12 Pro, Lexicon |
| Artist images | Licensed artist photos to the folder or the Plex poster (0.8.54); to Kodi's or Navidrome's artist folder (0.8.67) | Emby, Jellyfin, Lidarr, Yate, MediaMonkey |
| Platforms | Windows desktop validation, Linux CI, guided macOS install with automated checks, and headless Docker local smoke; the Windows installer built on GitHub with build records (0.9.0) | Picard, beets, Kid3, SongKong |

## Where BeatNeat trails

There are 12 gaps, as on 6 December. Seven are [on the roadmap](#on-the-roadmap), two are partly
closed and three are not planned. Proposals that were built are listed in
[project status](project-status.md#proposed-and-decided).

| Gap | Who does it | Status |
|---|---|---|
| Kodi updated after every change, without asking | beets (kodiupdate) | Partly closed: **With each Apply** sends the changes after every verified write on the checked Kodi 22.0 release candidate (JSON-RPC 13.2000.0). On request stays the default, and other Kodi builds wait for their own real-install check. 0.8.65 to 0.9.0 did not change this, and the roadmap has no further step |
| Ratings and plays that follow moves in Jellyfin, Emby and Navidrome | Navidrome itself (Persistent IDs); no other tool found | For Navidrome, Apply writes the new tags and lets Navidrome read them before the move, which helps keep plays, ratings and playlist places (0.8.67). Since 0.8.69 a preview warns before a change could cost playlist entries, play counts or favourites in Jellyfin or Emby, and Full Auto leaves those songs for Review. Carrying them across moves is on the roadmap, for Jellyfin first and then Emby |
| Rule-based playlists outside Plex | Navidrome (smart playlists), MediaMonkey, MusicBee | Partly closed: a saved playlist recipe writes an `.m3u` file for Navidrome, with Undo (0.8.67). Playlists from saved rules inside Jellyfin and Emby have no version; project status lists further Jellyfin, then Emby, work |
| A browser view from another device | SongKong, Lidarr, beets' web plugin | On the roadmap: off by default, and on the home network only |
| Booklet pages | Picard, Mp3tag, SongKong; Roon 2.76 (early access) adds a booklet viewer | On the roadmap |
| Patterns in batch Replace (regular expressions) | Mp3tag, Jaikoz 12.7 | On the roadmap; BeatNeat's Replace uses literal text today |
| A lyrics source at your own address | beets 2.15 (a custom LRCLIB address) | On the roadmap |
| Other languages | Mp3tag (34 on Windows, 16 on Mac), SongKong (20), Lexicon (14), Picard, Helium, Meta | On the roadmap: German, French and Spanish come first, each after native speakers have checked it |
| Store catalogs (Tidal, Bandcamp) | SongKong and Jaikoz 12.7 (Bandcamp), beets (Tidal), OneTagger, Lexicon, Mp3tag web sources | Not used: their terms rule them out. Wikidata release evidence in Review took their place (0.8.60) |
| Raw frame editing | Kid3, puddletag, Mp3tag | Not proposed; frames a write does not manage are kept as they are |
| Signed installers and app stores | Picard (Microsoft Store), Mp3tag (Microsoft Store, Mac App Store) | On the roadmap: the Windows installer is unsigned, with checksums and GitHub build records since 0.9.0. The project has applied for a free code-signing certificate; see the draft [code signing policy](code-signing-policy.md) |
| Mobile apps | foobar2000, MediaMonkey, Kid3 | Not planned |

Closed between 28 November and 6 December, and now under
[Where BeatNeat matches](#where-beatneat-matches): a browser interface, plugins and user-defined
sources, Matroska and WebM tags (all 0.8.62), Kodi library updates (0.8.63, sent on request) and
listening statistics (0.8.63 and 0.8.64). No gap closed between 6 and 16 December.

## Recent competitor changes

What changed between 6 and 16 December 2026, read on 16 December. Two marks moved, both for
Helium: tag Undo and macOS are now partial, from Helium Light.

- **Helium Light** (12 December) is a new, free app for Windows and Linux (paid on macOS 14 with
  Apple silicon). Edit > Undo writes the previous tags and cover back to the files, and it finds
  duplicate copies. Helium's MCP server and AI assistant remain Premium features of Helium 18.
- **SongKong 12.11.1** makes Delete Duplicates follow the profile's preferred criteria and format.
- **Mp3tag 3.37.1**, **foobar2000 2.26.4**, **Lexicon 1.12.10** and the **MediaMonkey 2027** and
  **Emby 4.11** betas bring fixes and smaller features that move no mark.
- Picard, beets, MusicBee, Jaikoz, Kid3, puddletag, Plex Media Server, Jellyfin and Navidrome
  have no newer release.

What changed between 27 November and 6 December 2026, read on 6 December. No change moved a mark
in the feature table.

**Services**

- **AcoustID** still requires each user's own key for lookups from 1 January 2027. Its web service
  now documents a link flow: the application shows a link and a short code, and the user approves
  it on acoustid.org instead of copying a key. BeatNeat has used the user API key since 0.8.52.
- **MusicBrainz** moved its search upgrade from 30 November to 15 December 2026. It changes four
  details of search results and adds a genre search. Owners of a mirror must change its search
  configuration and index the database again.
- **MusicBrainz Server** (3 December) exposes collection descriptions through its API. No schema
  change.

**Taggers**

- **Picard 3.0.6** (1 December) is a maintenance release. The plugin registry still has 31
  plugins.
- **beets 2.15.0** (6 December) adds a custom LRCLIB address for lyrics, a `subsonicupdate`
  command, and a smart-playlist option for paths relative to the library. It has no new
  media-server plugin, and its web plugin is still experimental.
- **Mp3tag 3.37.1** betas 3 to 5 followed (1 to 5 December); beta 3 fixes a possible corruption
  of Matroska files when writing tags. Mp3tag for Mac 1.15.2 (6 December) manages filter
  expressions and named favourites.
- **Jaikoz 12.7** (2 December) adds regular expressions in Find and Replace, Monkey's Audio, Opus,
  WavPack and Musepack, a Bandcamp matcher and new filters.
- **puddletag 3.0.0b1** (4 December) is a pre-release on Qt 6. Delete becomes Move to Trash, and
  its duplicate finder and two sources are removed.
- **Meta 2.7** (5 December) adds full dates in the Year tag and a Genres editor.
- **SongKong 12.11, Kid3 3.10.2, TagScanner 6.1.21, Yate 10.2 and OneTagger 1.7.0** have no newer
  release.

**Players and library managers**

- **foobar2000 2.26.4** preview builds (30 November to 3 December) are fixes, one of them for a
  bug that could corrupt Matroska files when writing tags.
- **MediaMonkey 2027** is still a beta (builds 3532 and 3534, 28 November and 5 December). Its
  issue tracker lists a Duplicate Manager in the 2027 beta that compares audio signatures or
  fingerprints when it has them. Whether it carries play history is not confirmed.
- **Roon 2.76** entered early access on 3 December with a booklet viewer, date filters and a list
  of albums whose files are gone. The released version is still 2.75.1.
- **Audirvana Studio 3.4.4 and Origin 3.1.4** (4 December) are maintenance releases.
- **MusicBee 3.7.9796, JRiver MC 36, Helium 18.2 and dBpoweramp** have no newer release.

**Media servers**

- **Plex Media Server 1.43.6.11212** became the public version on 1 December. Plexamp's
  4.75.0 betas (30 November to 5 December) show Genre, Style, Mood and Decade Radio as grids.
- **Emby 4.10.3.0** (4 December) adds a sidebar for lyrics and the play queue; 4.11 betas
  continue.
- **Navidrome 0.65.0** (29 November) adds API-key sign-in for players (an OpenSubsonic
  extension), Persistent ID settings for each library, and local play counts when outside
  scrobbling is off.
- **Jellyfin 12.4, Kodi 21.3 and Lidarr 3.1.6** have no newer release. Kodi 22 is still at its
  second release candidate.

**DJ and audio tools**

- **Lexicon 1.12.5 to 1.12.8** (3 to 5 December) rework the cue generator, build in OpenKeyScan as
  the key analysis and add BPM and custom tags to its CSV import.
- **mp3rgain 3.18.0** (30 November) adds two languages to its window. Mixed In Key 12,
  beaTunes 6.0.3, rsgain 3.8, Spectro 1.7.2 and Chromaprint 1.6.2 have no newer release.

**Not re-checked on 6 December**

- **Plexamp's released version:** its release feed showed only betas.
- **JRiver's and MusicBee's forums** and **Kodi's blog and wiki** refused the request. JRiver's
  and MusicBee's download pages and Kodi's release list and news feed were read instead.
- **Picard's ticket for the AcoustID user key:** its ticket tracker refused the request.
- **Tools outside [Versions checked](#versions-checked),** such as bliss, dupeGuru, Czkawka,
  CUETools and Fakin' The Funk.

**Still valid from 26 and 28 November**

- MediaMonkey 2027 has been a public beta since 8 November.
- Jellyfin moved from 10.x to 12.x version numbers in 12.0. beaTunes 6 is a subscription.
- Navidrome has smart playlists and WebAssembly plugins.
- beets' kodiupdate, plexupdate, embyupdate and subsonicupdate plugins only notify their server
  after a change.
- Helium's statistics about playing history and its genre, year and country Insights are Premium
  features.

## Corrections in this refresh

Made on 16 December:

- **Kodi updated after every change** was shown as planned for 0.8.65, or 0.8.67. No release
  changed when Kodi's changes are sent: **With each Apply** works on the checked Kodi 22.0 release
  candidate, as it did on 6 December, and On request stays the default.
- **0.8.67 to 0.8.70** were given as the versions for more Jellyfin, Emby and Navidrome work.
  Navidrome's part shipped in 0.8.67 and 0.8.68, and the Jellyfin and Emby warnings in 0.8.69.
  There was no 0.8.70, and carrying history in Jellyfin, then Emby, comes after 0.9.0.

Made on 6 December:

- **Plugins run since 0.8.62.** The 29 November page said that starting a plugin comes in a later
  phase, and showed the plugin marks as absent. Reviewed plugins install, run in the sandbox and
  propose into Review in 0.8.62, so both marks are now partial.
- **JRiver Media Center and Kodi** were still shown as planned for 0.8.63. They shipped in 0.8.63,
  and the carry for removed duplicates and the playlists followed in 0.8.64.
- **Genres over time** was shown as "planned, next". It shipped in 0.8.63 as the Genre explorer.
- **Helium's MCP server** was called a preview. No Helium page read on 6 December uses that word;
  the features page lists it under Premium.
- **Emby's 4.11 betas** were dated 23 and 25 November. Emby's release list shows a beta on
  25 November and none on 23 November.
- **Jaikoz** was described as having no release since April 2026. 12.7 followed on 2 December.
- **The AcoustID link flow** was described as being worked on. It is now documented.

From the earlier refreshes, still valid:

- **The Library redesign** shipped in 0.8.60, not 0.8.58.
- **Lossless AAC-LC gain** shipped in 0.8.61, proven by decoding.
- **Saved views** shipped in 0.8.59 as saved Tracks views; Plex ratings, plays and playlists are
  not columns yet.
- **SongKong 12.11** does not list raw AAC in its announcement; an issue-list entry only mentions
  it.
- **Helium** has no verified mood analysis; its Temperature is an energy scale.
- **beaTunes** analyses colour and segments; mood analysis is not verified.
- **foobar2000's** ReplayGain algorithm tag arrived in 2.26, not 2.26.3, which only fixed bugs.
- **Mp3tag's** 34 languages (counted on its download page) are the Windows version's; the Mac
  version lists 16.

## On the roadmap

This section follows the [roadmap in project status](project-status.md#the-roadmap-at-a-glance)
as of 24 December 2026. The comparison above keeps its dates and scores. What shipped from 0.8.65 to
0.9.0 is under [What changed since 6 December](#what-changed-since-6-december).

**Changes in 0.9.8**

[Fill missing orchestra and soloists](user-guide/review-and-apply.md#fill-missing-orchestra-and-soloists)
adds them from the approved recording's MusicBrainz credits, with soloists only on classical
recordings. [Artist names in your own alphabet](user-guide/review-and-apply.md#artist-names-in-your-own-alphabet)
writes an artist's main MusicBrainz name in your language. For albums no database knows,
[paste a track list](user-guide/scanning-and-the-library.md#paste-a-track-list) or
[copy album details](user-guide/scanning-and-the-library.md#copy-album-details). All start off
or work only on the songs you choose, with a preview and Undo.

**Changes in 0.9.7**

When Plex wasn't updated for a song, BeatNeat [says why](user-guide/plex.md#when-a-file-still-needs-you)
and offers only steps that can work, such as **Keep Plex's artist** with Undo.
[Rule-based playlists](user-guide/plex.md#rule-based-plex-playlists) read BPM, key and
mood tags in the background, and Preview works before Save.

**Changes in 0.9.6**

[Rename whole library…](user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
shows every saved folder in one preview. Confirm once and undo by album. If you move
files without copies, Undo needs the unchanged files at their new names.
[Fill missing conductor](user-guide/review-and-apply.md#fill-missing-conductor)
can add one conductor from the approved recording’s saved MusicBrainz credits.
The setting starts off. Full Auto leaves the conductor alone.

**Changes in 0.9.5**

[Save each song artist separately](user-guide/review-and-apply.md#save-each-song-artist-separately)
adds an ordered list for players that read it. The setting starts off.
[Full Auto](user-guide/full-auto.md#how-full-auto-chooses-an-album-folder) shows
which songs agree on a folder name and when a cover needs attention.

**Changes in 0.9.4**

These changes complete [step one](project-status.md#step-one-file-check-and-tags).

- [Fill missing disc titles and artist sort names](user-guide/scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
  from saved research and [repair garbled letters](user-guide/review-and-apply.md#fix-garbled-letters) in Review.
- [Copy local lyrics](user-guide/review-and-apply.md#copy-local-lyrics) to a UTF-8
  `.lrc` or `.txt` file and fill an empty lyrics tag from a matching file.
- Add the edition and release type to album folder names. Albums with the same album artist
  and title still share one folder.

**Shipped in 0.9.3**

- Create a new Plex playlist from an M3U or M3U8 file, with a preview and Undo.
- Compare files with an earlier record, even when their size and date are unchanged.

**Shipped in 0.9.2**

- **File and folder names:** the year and more parts than 0.9.1's five, with one folder per album.
- **An album's other files:** scans, logs, cue sheets and playlists move along with the album.

**Shipped in 0.9.1**

- **Silence and other songs at the edges:** [Trim song starts and ends](user-guide/tools.md#trim-song-starts-and-ends)
  finds long silence, and pieces of the previous or next song on radio recordings. Each cut is
  confirmed, has Undo and never encodes an MP3 again.

**Planned, in this order**

Project status has the [whole list in five steps](project-status.md#what-comes-next). These items
touch features compared on this page:

1. Check how players show **conductors, orchestras and soloists**.
2. **Jellyfin, then Emby:** playlists and plays that follow moves. Today a preview warns before such a
   loss, and Full Auto leaves those songs for Review (0.8.69).
3. **Albums in one file:** split them into songs by their cue sheet.
4. **Songs that sound alike:** playlists of them, worked out on your own computer.

**Approved, with no place in the order yet**

- **Booklet pages** from the Cover Art Archive.
- **Browser Review from another device at home,** off by default.
- **Your own address for the lyrics service.**
- **Patterns in the tag editor's Replace** (regular expressions), with the same exact preview.
- The **German, French and Spanish** drafts still await approval. Each comes out
  after native speakers have checked the program's texts and the important part of the Help.
- **Code signing:** a request for a free code-signing certificate, as the draft
  [code signing policy](code-signing-policy.md) describes, and a check of the signed Windows
  installer on a clean computer without Python.

**Older ideas that stay on the list, with no version**

- A separately confirmed, lossless remux of raw AAC (ADTS) into M4A.
- More providers, each behind its capability, terms, quota, provenance and privacy manifest, with
  the Wikidata adapter as the model.
- Optional OCR and perceptual artwork analysis.
- Saved collections and broader reporting, beyond the saved views and custom columns of 0.8.59.

Three proposals of 6 December have shipped: the AcoustID key from an approved link (0.8.69),
a Navidrome player key in place of the password (0.8.67), and Navidrome's history kept by reading
new tags before a move, the reverse of the proposed order (0.8.67).

Every item keeps today's behavior by default: a new source or network use starts off, a new kind of
write is opt-in, and every write keeps its preview, backup and Undo.

## Not planned

These features conflict with a safety rule or a deliberate scope limit. Project status lists the
rules under
[Deferred or prohibited without redesign](project-status.md#deferred-or-prohibited-without-redesign).

| Feature | Who has it | Why not |
|---|---|---|
| Automatic duplicate deletion, or links in place of copies | dupeGuru, Duplicate Cleaner, Czkawka | Removal stays confirmed and recoverable; links would break Plex identity and the user-data carry. |
| Full-song upload for recognition | none of the main tools | A recognition service may receive a short clip only, opt-in and disclosed. |
| Writes from a watched folder outside Full Auto's rules | MediaMonkey, bliss, SongKong | The intake inbox writes only after an approval or, when enabled, through Full Auto. |
| Free-form scripting in templates and actions | Picard, Mp3tag, beets | Arbitrary scripted templates are prohibited; declarative batch actions cover the safe part. |
| Continuous retagging from MusicBrainz | Lidarr | Written files are not revisited automatically; the MusicBrainz check runs on request and every change is reviewed. |
| Writing Plex's database | none | BeatNeat never writes Plex's database, and JRiver and Kodi get only their own web services' calls. |
| Spotify metadata | beets, OneTagger, Lexicon | Spotify's API blocks key endpoints for new apps; any store source goes through the provider manifests. |
| Downloading music | Lidarr, Synthseek | Acquisition is out of scope. |
| CD ripping and AccurateRip | dBpoweramp, CUETools | Out of scope; disc IDs from rip logs are used as evidence. |
| Cloud backups, remote control, telemetry | Lexicon, SongKong | Telemetry, cloud accounts and remote control are prohibited. Browser Review answers this computer only; the one exception planned is another device on your home network. |
| Editing another program's own album and artist details, or reading its backups | Jellyfin's and Emby's own editors | BeatNeat fixes the tags those programs read; grouping repairs stay Plex-only because the others group by tags. |

## Versions checked

Read from each tool's own site or release notes. **Checked** gives the date of the last read;
"no newer release" means the source showed nothing after the version named.

| Tool | Version (date) | Checked | Note |
|---|---|---|---|
| BeatNeat | 0.9.8 (2026-12-24) | – | Windows desktop tested by hand. Linux and macOS have automated checks only. |
| MusicBrainz Picard | 3.0.6 (2026-12-01) | 16 December | A maintenance release; 31 plugins in the registry; no 3.1 pre-release |
| beets | 2.15.0 (2026-12-06) | 16 December | A custom LRCLIB address and a `subsonicupdate` command; no new media-server plugin |
| Mp3tag | Windows 3.37.1 (2026-12-14); Mac 1.15.2 (2026-12-06) | 16 December | The 3.37.1 beta became the release: fixes only |
| Kid3 | 3.10.2 (2026-10-08) | 16 December | No newer release; Matroska and WebM since 3.10.0 |
| puddletag | 2.5.0 (2025-07-27), pre-release 3.0.0b1 (2026-12-04) | 16 December | The pre-release moves to Qt 6 and removes the duplicate finder |
| TagScanner | 6.1.21 (2026-05-20) | 6 December | No newer release |
| foobar2000 | 2.26.4 (2026-12-14) | 16 December | xHE-AAC decoding and WebDAV; the third-party JS Panel component added an MCP server for panel scripts in 1.14.0 (2026-12-08) |
| MediaMonkey | 2024.2.2; 2027 beta 2027.0.0.3536 (2026-12-12) | 16 December | 2027 is not final; the beta's changes are listed only in its bug tracker |
| MusicBee | 3.7.9796 (2026-10-29) | 16 December, downloads page only | No newer release; its forum refused the request |
| JRiver Media Center | MC 36: Windows 36.0.51, Mac 36.0.54 | 6 December, download page only | No dates are published; its release-notes boards refused the request |
| Kodi | Omega 21.3 (2025-10-31); Piers 22 RC2 (2026-11-10) | 6 December | Kodi 22 is not final; release list and news feed read |
| Yate | 10.2 | 6 December | No newer release; no dates are published |
| Meta | 2.7 (2026-12-05) | 6 December | A Genres editor and full dates in the Year tag |
| dBpoweramp | R2026-10-19 | 6 December | No newer release |
| Audirvana | Studio 3.4.4, Origin 3.1.4 (2026-12-04) | 6 December, release posts only | The list of release notes refused the request, so a later post can't be ruled out |
| Roon | 2.75.1 (2026-11-24); early access 2.76 build 1730 (2026-12-03) | 6 December | Early access adds a booklet viewer |
| SongKong | 12.11.1 (2026-12-08) | 16 December | Delete Duplicates follows the preferred criteria and audio format of the chosen profile |
| Jaikoz | 12.7 (2026-12-02) | 16 December | Regular expressions in Find and Replace, four more formats, a Bandcamp matcher |
| Helium | 18.2 (2026-09-26, update 2026-10-10); Helium Light (2026-12-12) | 16 December | Light is a new app for Windows, macOS 14 and Linux with tag Undo and a duplicate finder |
| Lexicon | 1.12.10 (2026-12-11) | 16 December | Fixes to playlist import and network recycle-bin deletes |
| Mixed In Key | 12 and 12 Pro | 6 December | No release date is published |
| beaTunes | 6.0.3 (2026-11-03) | 6 December | No newer release |
| OneTagger | 1.7.0 (2023-08-03) | 6 December | No newer release |
| Plex Media Server | 1.43.6.11212 (public 2026-12-01) | 16 December | The 23 November beta, now for everyone |
| Plexamp | beta 4.75.0-beta.14 (2026-12-05) | 6 December, betas only | Released version not re-checked; it was 4.50.20 (2026-10-24) on 26 November |
| Jellyfin | 12.4 (2026-10-26) | 16 December | No newer release |
| Emby | 4.10.3.0 (2026-12-04), beta 4.11.0.26 (2026-12-15) | 16 December | The betas add bulk metadata editing |
| Navidrome | 0.65.0 (2026-11-29) | 16 December | API-key sign-in and Persistent ID settings for each library |
| Lidarr | 3.1.6.5079 (2026-10-26), pre-release 4.0.0.5292 (2026-12-09) | 16 December | The pre-release moves to .NET 10 and PostgreSQL 15 |
| mp3rgain | 3.18.0 (2026-11-30) | 6 December | Audio-only hash since 3.17.0 |
| rsgain | 3.8 (2026-09-02) | 6 December | No newer release |
| Spectro | 1.7.2 (2026-11-19) | 6 December | No newer release |
| Chromaprint | 1.6.2 (2026-10-15) | 6 December | No newer release |

Four small projects were read on 6 December too: beets-flask 2.0.0 (2026-11-15), Tagr 1.19.1
(2026-11-29), Synthseek (no releases) and Plex Linter (no releases).

## Sources for the refresh

- 6 December update, services: [AcoustID web service](https://acoustid.org/webservice) and its [link flow issue](https://github.com/acoustid/acoustid-server/issues/297); [MetaBrainz blog](https://blog.metabrainz.org/)
- 6 December update, taggers: [Picard 3.0.6](https://github.com/metabrainz/picard/releases/tag/release-3.0.6); [beets releases](https://github.com/beetbox/beets/releases); [Mp3tag development builds](https://community.mp3tag.de/t/mp3tag-development-build-status/455) and [actions](https://docs.mp3tag.de/actions/); [Jaikoz news](https://www.jthink.net/jaikoz/jsp/news/start.jsp); [puddletag releases](https://github.com/puddletag/puddletag/releases)
- 6 December update, players: [MediaMonkey's Duplicate Manager issue](https://www.ventismedia.com/mantis/view.php?id=19087); [Roon early access notes](https://community.roonlabs.com/c/early-access/software-release-notes/129); [Audirvana Studio 3.4.4](https://community.audirvana.com/t/release-note-audirvana-studio-3-4-4/47565); [Helium's AI assistant options](https://imploded.freshdesk.com/support/solutions/articles/9000295360-options-ai-assistant)
- 6 December update, media servers: [Navidrome 0.65.0](https://github.com/navidrome/navidrome/releases/tag/v0.65.0), [Persistent IDs](https://www.navidrome.org/docs/usage/configuration/persistent-ids/) and [missing files](https://www.navidrome.org/docs/usage/library/missing-files/); [Kodi news feed](https://kodi.tv/rss.xml)
- 28 November update: beets [plugin index](https://beets.readthedocs.io/en/stable/plugins/index.html) and [kodiupdate](https://beets.readthedocs.io/en/stable/plugins/kodiupdate.html); Helium [features](https://www.imploded.com/helium/features), [Genre Relations](https://imploded.freshdesk.com/support/solutions/articles/9000275507-genre-relations) and [Year Relations](https://imploded.freshdesk.com/support/solutions/articles/9000275508-year-relations)
- JRiver and Kodi, read on 27 November: [JRiver download page](https://www.jriver.com/download.html); [Kodi releases](https://github.com/xbmc/xbmc/releases)
- AcoustID maintainer [lookup key announcement](https://community.metabrainz.org/t/applications-will-need-a-user-api-key-for-lookups-from-january-1-2027/816065) and [Chromaprint releases](https://github.com/acoustid/chromaprint/releases)
- MetaBrainz: [State of MetaBrainz 2026](https://blog.metabrainz.org/2026/11/20/state-of-metabrainz-2026/); [Picard releases](https://github.com/metabrainz/picard/releases); [Picard downloads](https://picard.musicbrainz.org/downloads/); [Picard plugin registry](https://raw.githubusercontent.com/metabrainz/picard-plugins-registry/main/plugins.toml); [Submitting a cluster as a release](https://picard-docs.musicbrainz.org/en/v3.0/usage/submit_cluster_as_release.html)
- beets: [changelog](https://beets.readthedocs.io/en/stable/changelog.html); plugins [missing](https://beets.readthedocs.io/en/stable/plugins/missing.html), [playlist](https://beets.readthedocs.io/en/stable/plugins/playlist.html), [mbsync](https://beets.readthedocs.io/en/stable/plugins/mbsync.html), [mbsubmit](https://beets.readthedocs.io/en/stable/plugins/mbsubmit.html) and [lastgenre](https://beets.readthedocs.io/en/stable/plugins/lastgenre.html)
- Mp3tag: [Windows changelog](https://www.mp3tag.de/en/changelog.html); [Mac changelog](https://mp3tag.app/changelog); [Mac App Store listing](https://apps.apple.com/us/app/mp3tag/id1532597159); [Import tags from file names](https://www.docs.mp3tag.de/converters/import-tags-from-filenames); [Edit menu](https://docs.mp3tag.de/menus/edit/)
- [Kid3](https://kid3.kde.org); [puddletag releases](https://github.com/keithgg/puddletag/releases); [TagScanner](https://www.xdlab.ru/en/)
- foobar2000: [changelog](https://www.foobar2000.org/changelog); [2.26.4 preview](https://www.foobar2000.org/changelog-2.26.4-preview)
- MediaMonkey: [download](https://www.mediamonkey.com/download/); [beta forum](https://www.mediamonkey.com/forum/viewforum.php?f=30); [editing track properties](https://www.mediamonkey.com/wiki/WebHelp:Editing_Track_Properties/5.0)
- [MusicBee downloads](https://getmusicbee.com/downloads/); [Yate release notes](https://2manyrobots.com/Updates/YateMain/YateRelNotes.html); [Meta release notes](https://www.nightbirdsevolve.com/meta/releasenotes); [dBpoweramp versions](https://versions.dbpoweramp.com/?appid=2)
- [Audirvana release notes](https://community.audirvana.com/c/audirvana-news/release-notes/25); [Roon release notes](https://community.roonlabs.com/c/roon/software-release-notes/18); [Roon 2.75](https://community.roonlabs.com/t/roon-2-75-and-arc-1-87-are-live/327592)
- JThink: [SongKong news](https://www.jthink.net/songkong/en/news.jsp); [SongKong 12.11](https://community.jthink.net/t/songkong-12-11-pinkerton-released-19th-november-2026/14405); [SongKong mood and BPM](https://jthink.net/songkong/en/bpm.jsp); [Jaikoz](https://www.jthink.net/jaikoz/)
- Helium: [18.2](https://implodedsoftware.wordpress.com/2026/09/26/helium-18-2-officially-released/); [AI support](https://implodedsoftware.wordpress.com/2026/10/10/new-versions-with-integrated-ai-support-more/)
- [Lexicon changelog](https://discuss.lexicondj.com/t/lexicon-changelog/64.rss); [Mixed In Key](https://mixedinkey.com/learn-more/); [Mixed In Key 12 Pro](https://mixedinkey.com/pro-upgrade-12/); [beaTunes](https://www.beatunes.com/en/index.html); [OneTagger releases](https://github.com/Marekkon5/onetagger/releases)
- Plex: [server releases](https://forums.plex.tv/t/plex-media-server/30447.rss); [Plexamp releases](https://forums.plex.tv/t/plexamp-release-notes/221280.rss); [Plexamp](https://www.plex.tv/plexamp/)
- [Jellyfin releases](https://github.com/jellyfin/jellyfin/releases); [Emby releases](https://github.com/MediaBrowser/Emby.Releases/releases); [Navidrome releases](https://github.com/navidrome/navidrome/releases); [Navidrome plugins](https://www.navidrome.org/docs/usage/features/plugins/); [Lidarr releases](https://github.com/Lidarr/Lidarr/releases)
- [mp3rgain releases](https://github.com/M-Igashi/mp3rgain/releases); [rsgain releases](https://github.com/complexlogic/rsgain/releases); [Spectro changelog](https://getspectro.app/changelog)
- From the 24 November refresh: [beets-flask](https://github.com/pSpitzner/beets-flask); [Tagr](https://github.com/suitux/tagr); [Synthseek](https://github.com/arukaraz/synthseek); [Plex Linter](https://github.com/karloskalcium/plex_linter); [Plex NFO support](https://support.plex.tv/articles/using-nfo-metadata-files-with-plex/)

## Related documentation

- [Documentation index](README.md)
- [Project status and roadmap](project-status.md)
- [User guide](user-guide.md)
- [Data safety](data-safety.md)
- [Plugins](plugins.md)
