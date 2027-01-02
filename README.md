# BeatNeat

<!-- release-notice:begin -->
<!-- release-notice:end -->

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="src/beatneat/assets/beatneat-lockup-dark.svg">
  <img src="src/beatneat/assets/beatneat-lockup-light.svg" width="360" alt="BeatNeat">
</picture>

**Keep the beat. Lose the mess.**

BeatNeat listens to every song in your music library, works out where each recording was first
released, and fixes the tags, covers, file names and duplicates. You see the evidence before
anything changes. BeatNeat verifies a backup before changing file contents. When renaming
your whole library, you choose whether to keep a copy of every song that moves. Use the
desktop app, or just ask your AI agent.

[New in 0.9.13](CHANGELOG.md#0913-2027-01-02) · Add an Inbox folder for new music, compare covers
in Review and keep the copies you want. Reconnect a moved music folder or split an album into songs.

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE.md)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-0078D6.svg)](#status-and-versions)
[![MCP server](https://img.shields.io/badge/AI_agents-MCP_server-7C8CF8.svg)](#run-it-from-your-ai-agent)
[![Latest release](https://img.shields.io/github/v/release/DanTheRealMan/beatneat?include_prereleases&sort=semver&label=release)](https://github.com/DanTheRealMan/beatneat/releases)

[Install on Windows](#install) ·
[Run it from your AI agent](#run-it-from-your-ai-agent) ·
[Plex and other players](#deep-plex-integration-and-your-other-players) ·
[Analytics](#analytics-that-act) ·
[Features](#features) ·
[How it compares](#how-it-compares) ·
[Screenshots](#screenshots) ·
[Get help](SUPPORT.md) ·
[User guide](docs/user-guide.md) ·
[Documentation](docs/README.md) ·
[Changelog](CHANGELOG.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-midnight.png">
  <img src="docs/images/review-daylight.png" alt="The Review queue beside the selected song, its recording and release confidence, and the current tags, proposed changes, Keep choices and Apply controls." width="900">
</picture>

<sub>Review, with a synthetic library of invented artists. Every picture on this page follows your
GitHub theme: Midnight when it is dark, Daylight when it is light.</sub>

## Why BeatNeat

Big collections get messy: tracks ripped from compilations and samplers, wrong albums and years,
five spellings of one artist, missing covers, file names that disagree with their tags, and the
same song in three folders. BeatNeat cleans that up, carefully, and it is built from the ground
up to work with AI.

- **New music.** Add an [Inbox folder](docs/user-guide/review-and-apply.md#inbox-folders) in
  Settings. It starts in **Prepare only**. You can give each folder permission to tag new songs,
  compare copies, file songs and add them to a playlist. Uncertain songs wait in Review.
  In Activity you can undo a song or a whole run.
- 🤖 **It's AI-forward.** The MCP server, command line and local HTTP API share a catalog of
  688 operations. Connect Claude, Codex or ChatGPT and look after your library from a chat.
  [See how](#run-it-from-your-ai-agent).
- 🧠 **AI inside, on your terms.** The built-in Assistant answers questions about your library with
  Claude, an OpenAI-compatible service or a local Ollama model, and only ever proposes. Optional
  add-ons measure each song's mood and transcribe untitled spoken clips on your own computer.
  The Assistant sends nothing until you pick a provider and confirm what it may send.
- 🎧 **It listens.** Songs are identified by their audio with Chromaprint, AcoustID and
  MusicBrainz, not guessed from tags. Run your own MusicBrainz mirror if you like.
- 📀 **It finds the original album.** Deep Research follows each recording back through
  MusicBrainz, Wikidata, Discogs, Apple's catalog and Deezer to the album it first came out on.
  When it can't prove the original, it says so instead of guessing.
- 🔍 **It shows its work.** Current and proposed values side by side, with their sources and
  separate recording and release confidence. Keep any value, approve a song as it is, or let the
  opt-in **Full Auto** write only what the evidence proves.
- 🛡️ **It protects your songs.** Changes to file contents use a journal and a verified backup.
  By default the originals are kept, so you can undo it, even after a restart. Tag values
  BeatNeat doesn't manage stay exactly as they were.
  Removed files go to a recovery folder or the Recycle Bin, never straight to deletion.
- 👯 **It handles duplicates properly.** Copies are matched by their audio and ranked by measured
  quality. Albums stay whole, and playlists, ratings and play counts move to the copy you keep.
- 📺 **It keeps your media server in step.** Plex, Jellyfin, Emby, Navidrome, Kodi and JRiver
  Media Center. [Compare what each connection can do](#media-servers).
- 🎚️ **It reads almost anything.** MP3, M4A (AAC and ALAC), FLAC, Ogg Vorbis, Opus, APE, MP2, WMA,
  AIFF, WAV, WavPack, Musepack, DSF, DSDIFF, Matroska and WebM audio, with lossless WAV and SHN
  to FLAC conversion.
- 📊 **It shows you your collection.** Thirteen views in Analytics including Genre explorer, and
  every chart opens exactly the tracks it counts, ready for a playlist or a fix.
- ⚖️ **Your rules, explained.** Which album a song belongs on, who the album artist is and how
  compilations are filed are settings. All 884 settings come with a plain explanation, and the
  rules come with a real example.

[See every feature](#features) or [how BeatNeat compares](#how-it-compares).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme-how-it-works-midnight.png">
  <img src="docs/images/readme-how-it-works-daylight.png" alt="From a messy folder to a verified library in seven steps: Scan reads tags and never changes a file; Listen takes a Chromaprint fingerprint; Identify names the recording with AcoustID and MusicBrainz; Research finds the album it first came out on; Review is where you compare and approve; Apply backs up, writes, verifies and journals; Undo reverses a change, even after a restart." width="900">
</picture>

<a id="run-it-from-your-ai-agent"></a>

## 🤖 Run it from your AI agent

BeatNeat is built to be driven by AI. Connect Claude, Codex, ChatGPT or any MCP app and look
after your whole library from a chat: scans, research, fixes, Plex sync, reports and Undo. You
never have to open the window, and the app and your agent share one library and one history.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme-ai-agent-midnight.png">
  <img src="docs/images/readme-ai-agent-daylight.png" alt="A chat asks the AI agent to find songs that are in the library more than once and keep only the best copy without breaking up albums. BeatNeat reads the library without changing anything, shows the plan with a confirmation ID and waits for a yes, writes safely with a backup, staged copy, verification and journal, and can undo the whole run." width="900">
</picture>

**Connect in one step.** Open **Settings > AI providers > AI apps** and tick your app: Claude
Code, the Claude app, Codex and the ChatGPT app, Grok Build or Antigravity. No key is needed.
Any other MCP client can start `beatneat automation mcp`.

**Then ask in plain words**, for example:

- *"Which albums in my library have no cover?"*
- *"Why is this song on a compilation? Move compilation tracks to their original albums."*
- *"Make Plex match my files."*
- *"Give me a health report for the whole library."*
- *"Undo yesterday's batch."*

**Safe by design.**

- Reading is free: audits, reports and plans never change a file.
- You decide whether a connected app can confirm a preview. Only you can grant Inbox permission
  in the desktop app. A connected app can start a check under that permission or withdraw it.
- Writes go through the same backup, verification, journal and Undo as the desktop app.
- Long jobs run on BeatNeat's local server, so you can pause, continue or cancel them from any
  interface.

**No MCP? Script it.** The command line and a local HTTP API with OpenAPI documentation reach the
same operations, with the same previews:

```powershell
beatneat automation call library.pipeline.summary
beatneat automation call library.duplicates.audit
```

[Using BeatNeat with AI: examples by goal](docs/ai-and-cli-examples.md) ·
[Automation reference](docs/automation.md)

Prefer to stay in the app? The built-in **Assistant** answers questions about your library with
Claude, an OpenAI-compatible service or a local Ollama model. It only reads and proposes, and
nothing it prepares runs until you click.

<a id="deep-plex-integration-and-your-other-players"></a>

## 📺 Deep Plex integration, and your other players

Most taggers stop at the file. BeatNeat follows each change into your media server, so a fix on
disk doesn't cost you playlists, ratings or play history there.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme-media-servers-midnight.png">
  <img src="docs/images/readme-media-servers-daylight.png" alt="Deep Plex integration: tags and posters synced to the exact file and checked, playlist entries carried across renames and conversions, ratings and play counts moved to the kept copy, artist spellings unified, Various Artists and split albums merged, and broken posters replaced, without ever writing Plex's database. Navidrome, Kodi, JRiver Media Center, Jellyfin and Emby each get their own connection." width="900">
</picture>

- **Plex**, the deepest connection:
  - Tags and posters are synced to the exact file and checked afterwards.
  - Static playlist entries are carried across renames, conversions and duplicate removals.
  - Turn a local [M3U or M3U8 file into a new Plex playlist](docs/user-guide/plex.md#make-a-plex-playlist-from-an-m3u-file).
    Preview each song and every skipped line before you create it.
  - Ratings and play counts move to the copy you keep.
  - Artist spellings are unified, and artists Plex's agent mismatched are repaired.
  - Various Artists compilations and split albums are merged into one album.
  - Broken, missing or tiny posters are found and replaced, shown for review first.
  - Manual sync is the default. BeatNeat never writes Plex's database or its library-wide
    agent settings.
- **Navidrome:** when Apply changes tags and moves a song, a scan in between keeps plays, ratings
  and playlist entries.
- **Kodi:** changed folders are scanned and covers refreshed, and ratings, plays and last-played
  times follow moved songs.
- **JRiver Media Center:** library entries follow moved files, and tags refresh.
- **Jellyfin and Emby:** told about changes to mapped files. Previews warn before a change could
  cost playlist entries, play counts or favourites, and Full Auto leaves those songs for Review.

[Plex guide](docs/user-guide/plex.md) · [Other media servers](docs/user-guide/media-servers.md) ·
[What each connection can do](#media-servers)

<a id="analytics-that-act"></a>

## 📊 Analytics that act

See your whole collection from every side, then act on exactly what a chart shows. Analytics never
changes a file: it shows you where to look.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/analytics-midnight.png">
  <img src="docs/images/analytics-daylight.png" alt="The Analytics overview: headline numbers for tracks, albums, artists, size and playing time, with charts of tracks by decade, albums by genre, song lengths, files by format, artists by first decade and changes per month." width="900">
</picture>

- **Thirteen views of your library** fit under five tabs. Open **Collection** for growth and
  storage, formats, lengths, years, genres, artists and albums. **Quality** has Health and
  Accuracy. **Genre explorer** sits beside it, between Quality and **Changes and services**.
  **Overview** brings the main charts together.
- **Filters** show how many tracks match. Charts and numbers that ignore them say
  **Whole library**. Accuracy pauses the filters and keeps your choices.
- **The Genre explorer** shows how your genres rose and fell over the years, how genre names roll up
  into ten families, how an artist's genres changed album by album, mood and tempo, and what you
  own against what you actually play in Plex, JRiver Media Center or Kodi.
- **Every chart opens exactly its tracks.** Click a bar, a stream or a headline number, or select
  several marks and choose **Show N tracks**: Library lists exactly those songs, with the filters
  you set.
- **Then act on the selection.** Make a Plex playlist from it, rename the files, write covers, level
  the loudness or measure tempo and key. You see a preview before a file changes.
- **The same figures for your agent:** `analytics.metrics`, `analytics.tracks` and the
  `analytics.genres.*` operations, so you can ask *"How has my library's mix of genres changed
  since the 90s?"*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/genre-explorer-midnight.png">
  <img src="docs/images/genre-explorer-daylight.png" alt="The Genre explorer's Over time view: streams for the ten genre families across the years, each family with its own colour and pattern, two marks selected and a Show tracks button in the selection panel." width="900">
</picture>

## How it compares

There are excellent taggers already. BeatNeat is built for a different job: cleaning up a big,
messy library from start to finish, safely, with or without an AI agent.

| | BeatNeat | MusicBrainz Picard | beets | Mp3tag | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| Identifies songs by their audio | ✓ | ✓ | ✓ | ✗ | ✓ | ◐ |
| Finds each track's original album, not the compilation | ✓ | ◐ | ✗ | ✗ | ◐ | ? |
| Duplicates matched by their audio | ✓ | ✗ | ◐ | ✗ | ✓ | ✓ |
| Playlists, ratings and plays move to the copy you keep | ✓ | ✗ | ? | ✗ | ? | ◐ |
| Undo of tag changes | ✓ | ✗ | ✗ | ✓ | ✓ | ◐ |
| Undo of renames and moves | ✓ | ✗ | ✗ | ✓ | ✓ | ? |
| Plex integration | ✓ | ✗ | ◐ | ✗ | ◐ | ✗ |
| Server playlists, ratings and plays kept across moves | ✓ | ✗ | ✗ | ✗ | ? | ✗ |
| MCP server for AI agents | ✓ | ✗ | ✗ | ✗ | ? | ✓ |
| Built-in AI assistant | ✓ | ✗ | ◐ | ✗ | ? | ✓ |
| Library statistics and charts | ✓ | ✗ | ✓ | ? | ◐ | ✓ |
| Genres over time | ✓ | ✗ | ? | ? | ? | ◐ |
| Charts that open exactly the tracks they count | ✓ | ✗ | ? | ? | ? | ? |
| What you own against what you play, by genre | ✓ | ✗ | ? | ? | ? | ◐ |
| Free | ✓ | ✓ | ✓ | ◐ | ◐ | ◐ |
| Open source | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ |
| macOS | ◐ | ✓ | ✓ | ✓ | ✓ | ◐ |
| Linux | ◐ | ✓ | ✓ | ✗ | ✓ | ◐ |

<sub>✓ built in, in a free or a paid edition · ◐ partial, or an add-on · ✗ not available · ? not found
in its documentation. Every mark comes from the tool's own documentation, last refreshed on 31 December
2026. The [full comparison](docs/competitor-parity.md) covers about 50 tools, feature by feature.</sub>

## Screenshots

<table>
<tr>
<td colspan="2"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/home-midnight.png"><img src="docs/images/home-daylight.png" alt="Home for a library of 4,488 tracks: headline cards for identified, covers, fingerprints, lossless and changes written, library quality with formats and changes per week, configuration and health with everything working, your decisions from 148 to review to 868 written, and recent activity."></picture><br><b>Home.</b> Your library at a glance: what needs you, what changed and where to go next.</td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/library-midnight.png"><img src="docs/images/library-daylight.png" alt="The Library Tracks view with pipeline counts, saved views, track filters, the selected row and its details."></picture><br><b>Library.</b> Every song with its state, health and details.</td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/albums-midnight.png"><img src="docs/images/albums-daylight.png" alt="The Library's Albums view: a grid of colourful album covers with each album's title, artist, year and how many of its tracks you have, and album actions above the grid."></picture><br><b>Albums.</b> Your collection as covers, album by album.</td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/duplicates-midnight.png"><img src="docs/images/duplicates-daylight.png" alt="The Duplicates workspace after Compare copies. The groups and their copies are on the left, the small group's cards are stacked in the middle, and the right side says why each copy stays or goes."></picture><br><b>Duplicates.</b> Proven copies, ranked by measured quality.</td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/apply-changes-midnight.png"><img src="docs/images/apply-changes-daylight.png" alt="Apply Changes shows an excluded file, 36 files with 101 changes, two charts, the albums most affected and the confirmation button."></picture><br><b>Apply.</b> One confirmation, with every change counted first.</td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/album-picture-undo-midnight.png"><img src="docs/images/album-picture-undo-daylight.png" alt="Undo 2 pictures lists Harbor Lines and Low Tide for the recovery folder. The warning above the table says the Autumn Lights cover changed after the save."></picture><br><b>Undo.</b> Covers, tags and names come back, checked.</td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/help-panel-midnight.png"><img src="docs/images/help-panel-daylight.png" alt="Review with the Help panel open on the right: the answer in one sentence, three things to know, Review's keys and the Do next cards."></picture><br><b>Help.</b> Plain answers beside the page you are on.</td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/settings-midnight.png"><img src="docs/images/settings-daylight.png" alt="Settings on Albums and releases: the album-choice rules with a plain description of every choice, and the details panel for the original-album policy with what it decides, each choice's effect, the default and an example."></picture><br><b>Settings.</b> Every rule explained, with a real example.</td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/guide-midnight.png"><img src="docs/images/guide-daylight.png" alt="The full guide inside the app on How it works: the three guarantees and the processing pipeline from scan to Undo, with each stage's settings linked."></picture><br><b>The full guide.</b> How every decision is made, in the app.</td>
</tr>
</table>

## Contents

- [How it works](#how-it-works)
- [Features](#features)
- [Getting started](#getting-started)
- [Interfaces](#interfaces)
- [Safety and privacy](#safety-and-privacy)
- [Configuration and credentials](#configuration-and-credentials)
- [Documentation](#documentation)
- [Development](#development)
- [Status and versions](#status-and-versions)
- [Contributing](#contributing)
- [License](#license)

## How it works

1. **Scan** library folders (local, a mapped drive or a UNC/SMB share) into a local SQLite
   inventory. Scanning reads tags and technical facts and never changes a file.
2. **Audit and fingerprint** each file: a bounded structural integrity check, then a Chromaprint
   fingerprint computed locally by `fpcalc`.
3. **Identify and research**: AcoustID and MusicBrainz name the recording, and Deep Research works
   out its original album and date from MusicBrainz release chronology and structured catalogs,
   recording every piece of evidence it used.
4. **Review** the proposals beside the current values, the evidence and the confidence. Approving
   records a decision; it writes nothing.
5. **Write** the approved changes, or let the opt-in Full Auto write what the evidence proves,
   through a verified, backed-up and journaled transaction. Open Activity to undo a run with either
   backup setting.
6. **Update a connected media server** (optional) so it sees your changes.

Every decision rule is explained, with diagrams and the setting that governs it, in
[How BeatNeat works](docs/business-logic.md)
and in the app's full guide (**Help**, `F1`, then **Open the full guide**).

## Features

### 🎵 Library and audio health

- Inventory of MP3, M4A and audio-only MP4 (AAC, ALAC), FLAC, Ogg Vorbis, Ogg Opus, APE, MP2, WMA,
  AIFF, WAV, WavPack, Musepack, DSF, DSDIFF, and Matroska and WebM audio (`.mka`, `.mkv`,
  `.webm`), with database paging, sorting and filtering across
  the whole library.
- A read-only audio-integrity check per format, reported as Pass, Attention or Fail.
- Repairs that keep the audio intact: a truncated final MP3 frame, a wrong MP3 duration header
  (the decoded audio proven identical), a FLAC whose frames don't verify, audio taken from a
  cleaner backup copy under the file's own tags, MPEG Layer II under an `.mp3` name, and MP3 audio
  wrapped in a RIFF/WAVE container.
- Lossless WAV and SHN to FLAC conversion, proven sample-identical before the original is retired.
- Built-in playback, CSV and JSON inventory reports, and M3U8 playlist export.
- Analytics: your library in charts (formats and quality, lengths, years, genres, artists and
  albums, tag health, changes, Plex and providers), each bar opening its tracks, and the library's
  health on Home.

<details>
<summary>More about the library and audio health</summary>

- **Formats.** The library audits, fingerprints and researches supported formats. Verified tag and
  cover writes preserve the audio payload. Hybrid WavPack tags and
  covers can be written at the current path, with any correction file left beside the audio.
  Musepack SV7 writes require a verified audio boundary. A rescan skips unchanged files and resets
  changed files for the later pipeline steps. Scan lists WAV, SHN and other unsupported audio, and flags empty
  files as lost audio. See [supported formats](docs/user-guide/scanning-and-the-library.md#supported-formats).
- **Integrity check.** MPEG frame continuity, ID3 and APEv2 boundaries, parser, duration and
  fingerprint-duration checks, and a first frame whose bit rate makes the header's duration wrong;
  plus a bounded structure check per container (FLAC frame CRCs and sample count, Ogg page CRCs, the
  APE header and seek table, the WMA Data Object, a truncated MP4 media-data box). A file whose
  decoded audio runs far longer than its header says (damaged, or several recordings joined) is
  held for a listen.
- **Truncated final frame.** Old rips often end with a partial last MPEG frame (at most about 26 ms
  that no decoder can play), which the audit reports as Fail. Under **Settings > Backups and recovery >
  Truncated final MP3 frame**, *Repair, then write* (the default) trims only that partial frame in
  its own verified transaction before Full Auto writes the file, keeping every complete frame, the
  tags and any ID3v1 or APEv2 trailer, then re-audits it. *Write tags without repairing* and *Skip
  the file* are the alternatives. **Library > Repair Frames** offers the same repair for selected
  files, and Undo is available while full-file backups are kept.
- **Lossless repairs.** **Repair duration header…** corrects an MP3's playing-time header, VBRI
  seek table or MPEG frame checksums. Manual repair can also replace a damaged VBRI header,
  drop an unplayed first frame or remove zero bytes before or between frames. The preview warns
  about missing audio and leaves uncertain files unchecked. The repair must produce identical
  decoded audio.
  **Settings > Backups and recovery > Wrong duration header** controls the header repair before Full
  Auto writes such a file. **Repair FLAC…** joins a forgotten padding block to a FLAC's tags or encodes
  it again with the same rate, depth and channels. **Take audio from a backup copy…** gives a file
  the audio of a copy in the mirror folders that decodes with fewer errors. Each keeps the original
  in the recovery folder, and Activity offers Undo.
- **WAV and SHN to FLAC.** The preview lists the tags and front cover that will carry over,
  differences between WAV ID3 and INFO values, and fields that stay in the original. The preset
  and Full Auto verify the new FLAC's decoded audio and tags before replacing anything. By
  default the original goes to the recovery folder for Undo. Companion files stay in place.
  You can also set Full Auto to tag WAV files in place.
- **Files that are not what their name says.** MPEG Layer II audio under an `.mp3` name is
  converted to a real MP3 (or renamed to `.mp2`), journaled and undoable. An MP3 wrapped in a
  RIFF/WAVE container is remuxed into a plain MP3 without re-encoding, the original kept in the
  recovery folder. `library.content_mismatch.audit` lists files whose content is another format
  than their extension (an MP4 named `.mp3`) with the name the content needs.
- **Damaged sources.** A file whose damage a tag write cannot fix (a truncated download, no MPEG
  audio header, an unreadable bit rate or length) is listed in **Review > Damaged Sources** in
  plain language, with its real container and ranked replacement copies, and is never written
  automatically.
- **Unreadable files.** A file whose audio cannot be read (copy-protected, all zeros, not audio or
  mostly undecodable) is never rated Pass. Home counts them, and the **Unreadable files** list
  names each one's readable copy or a backup copy that decodes better. **Remove…** sends the files
  that have a readable copy to the Recycle Bin (never deleted), carrying their Plex ratings, plays
  and playlist entries to that copy, and **Replace from backup…** takes the better audio under the
  file's own tags.
- **Coverage.** **Check Coverage…** (`library.coverage.audit`) lists the supported files missing
  from the Library, and when an update teaches the app a new format the Library page asks for a
  rescan of the roots that need it.
- **[Files that changed by themselves](docs/user-guide/tools.md#files-that-changed-by-themselves).**
  Remember your files once and compare them later, even if the size and date stayed the same.
  The check keeps your music untouched and lists sound-only differences separately.
- **Library manifest.** `library.manifest.export` records each file's size, SHA-256 and, for
  lossless files, the MD5 of its decoded audio, so you can check a backup copy later.
- **Playback.** **Play** and **Stop** in Library and Duplicates play the selected track in a
  built-in player (Qt Multimedia; APE is decoded by ffmpeg to a temporary file), one track at a
  time. [`library.play`](docs/automation/playback-and-track-links.md#libraryplay) accepts a
  BeatNeat track ID, a library path or a Plex rating key. The ID still works after Rename.
  Use the built-in player with an optional 1-600 s preview or the Windows registered player.
  `plex.track.links` returns links that open tracks in Plex Web, never with the token.
- **Analytics.** Filter the charts by folder, genre and year. See files by
  format, bit and sample rates, the lossless share, song lengths, tracks and albums by decade and
  year, the share of albums by genre and of artists by decade, complete albums and compilations,
  missing tags, covers and identification, duplicates and storage by folder, how the library and
  its health changed (from the statistics history), the changes applied per month and week, Plex
  syncs and repairs, and provider lookups. Every bar opens exactly its tracks in Library, every
  chart has a table and exports to CSV or PNG, and nothing in Analytics writes. Home shows the
  identified, covered and fingerprinted shares with their weekly change, the formats and the
  changes per week. Automation clients read the same figures with `analytics.metrics`.
- **A responsive window with a large library.** The window opens at once and loads Review, the Undo
  history, backup usage and the cache statistics in the background, and saving settings does not
  freeze it.
- **Database care.** The largest records (change journals, provider results and cache,
  fingerprints) are stored compressed, losslessly, and each fingerprint once; **Make the database
  smaller…** converts older records and writes a verified, compacted copy (on a copy of a 21 GB
  database: 45 % smaller, every value read back unchanged). Also a dry-run-first prune of
  superseded research and expired cache entries, a compacted copy with `VACUUM INTO`, compact bulk
  journal events, and backups, compacted copies and restores that work on network shares and
  mapped drives. BeatNeat runs on a bundled, current SQLite (pysqlite3) with Python's own as the
  fallback, watches SQLite's releases and installs a verified newer one for the next start.

</details>

### 🔎 Identification and research

- AcoustID identifies a recording from its Chromaprint fingerprint and duration. The request uses
  the AcoustID application API key and your AcoustID user API key. Your audio stays on your
  computer.
- MusicBrainz recording, release, release-group, credit and chronology evidence, with an optional
  self-hosted mirror that lifts musicbrainz.org's one request per second.
- Deep Research for tracks the fingerprint does not settle, using file names, tags, durations and
  version labels as cues.
- Original-album catalogs: Wikidata, Apple's public catalog, Deezer and, with a personal token,
  Discogs.

<details>
<summary>More about identification and research</summary>

- **Deep Research.** Explicit `Artist - Title` file names and tags become search cues, the local
  duration is compared with each candidate recording, and version labels (radio edit, remix, live,
  extended mix, remaster) are recognized. The compared length is the decoded one when the file
  header's disagrees (an MP3 whose header only estimates its length has its frames counted), and
  Review names each material duration anomaly (edit, extended, medley, truncated or an unreliable
  header) in its reason and in the `duration_*` queue fields.
- **The file's own version.** Research also reads the song's other MusicBrainz recordings and
  keeps the file's own version by its fingerprint and length, so a live take, remix or
  re-recording does not take the original's album. Approved copies with the same fingerprint lend
  their decision and precise date, short fingerprint windows tell another mix, another recording
  and an edit apart, and a file whose fingerprint names another act or sounds like another
  recording waits for a listen.
- **Catalog proof.** A Discogs master's own tracklist can confirm that the song (the exact track
  and duration) is on the original album, and Discogs is asked only when it can still add proof. A
  pre-1965 single, LP or 78 that MusicBrainz lacks is proposed from Discogs release data (its
  sides, date, label and catalog number, with its own cover). A file whose artist tag names the
  song's composer gets the performer the fingerprint's recording credits, with the composer moved
  to the composer field. Both wait for Review unless you let Full Auto write them.
- **Outages.** Every provider has its own rate, the shared circuit breakers wait out an outage
  instead of hammering a service, and Deep Research completes the rows an outage deferred
  (`library.deep_research.deferred`). When a MusicBrainz mirror is down, lookups ask
  musicbrainz.org at its own rate by default.
- **Non-music content.** Comedy clips, sound bites, commercials, station carts, TV themes, test
  tones, sound-effects CDs and personal recordings are recognized and grouped by rules you can
  change: a show with three or more clips gets its own "Source – Clips" album, film clips are
  credited to the film, and personal recordings stay private and out of research. Clips under 3 s
  are "too short to fingerprint", and clips under 30 s match the longer copy that contains them.
  Speech recognition of untitled clips is an optional add-on (`uv sync --frozen --extra speech`,
  enabled per computer).
- **Research beside writes.** Long runs research the next group of tracks while the current group
  is written, never on the same file, sharing the provider limits fairly with artwork discovery.

</details>

### 📀 Album choice and curation rules

- Release rules that prefer a song's original album over later compilations, deluxe editions,
  live albums and re-recordings.
- Dozens of curation rules, each a setting in **Settings > Albums and releases** with a plain
  explanation and a real example.
- A rule-conflict detector, impact previews for a changed rule, and read-only audits of earlier
  decisions.

<details>
<summary>More about the album choice and curation rules</summary>

- **Release rules.**
  - *Parent album for edits*: single and radio edits take their parent album; a file from a remix
    album more than 10 % longer than the album recording is marked as an extended mix.
  - *Singles policy*: a song no artist album carries is tagged with its single and the single's
    release date; a single later collected on an artist album takes that album.
  - *Various Artists originals*: a soundtrack or multi-artist compilation is proposed as the
    original only when no artist album carries the recording and it provably precedes every other
    release of the act's song; such proposals stay in Review.
  - Guards for bonus tracks added on later editions, remakes, catalog date conflicts and file name
    versus tag disagreement.
- **Curation rules you choose.** Examples of the defaults: a song only on a deluxe edition takes
  that edition; a single and a soundtrack of the same day give the single; an artist's own
  soundtrack is their album (Magnolia for Aimee Mann) while composer and several-name soundtracks
  stay Various Artists; a band's release is credited to the band; a longer take keeps its own first
  release; a remix takes the hits collection it debuted on; promotional pressings never count; an
  EP or budget LP of earlier releases is a compilation; album titles are written as printed on the
  original edition; and a charity ensemble stays Various Artists. Each rule's explanation in the
  app names every choice and its effect.
- **Consistent dates and titles.** A proposal's album title is its release's own title; a
  MusicBrainz "YYYY-01-01" placeholder date is the year; the year 1970 is a real date (only
  1970-01-01 is a placeholder); "making of" and commentary tracks are never proposed.
- **Rules without a winner are refused.** `settings.conflicts` shows the precedence of every
  decision and each pair of rules that can disagree, and Save refuses a change no precedence can
  resolve. `library.ruling_impact.preview` lists the Library rows a changed rule would affect.
- **Your decisions stand.** A reviewer's keep, hold, values, chosen release, rejected release or
  cover is recorded per track (`review.decisions.record`, `review.keep`) and survives new research
  and renames (`library.paths.resolve` follows a former path). A chosen release becomes the
  approval on whatever research is current, a kept or written track is not sent back to Review, a
  rejected release is never proposed or approved automatically, and a decision that no longer fits
  is reported as stale.
- **Audits of earlier decisions.** `library.approved_contradictions.audit` finds approved copies
  of a recording that a later decision shows on the wrong album, edition or spelling, with a
  confirmed rewrite. `library.spelling_splits.audit`, `library.track_totals.audit`,
  `library.title_repeats.audit`, `library.approved_placeholders.audit` and
  `library.stale_frames.audit` list other inconsistencies for review.

See the [album choice rules](docs/album-choice-rules.md)
and the [settings in detail](docs/business-logic.md#settings-in-detail).

</details>

### ✅ Review and Full Auto

- Review shows current and proposed values, their sources and separate recording and release
  confidence; any field can be set to **Keep current**. **Why this proposal** explains each
  proposal in plain words (two meters, the verdict, what to check before approving, the deciding
  rule), and resting the pointer on a row shows its gist in a hover card.
- **Process to Approval** audits, fingerprints, identifies, researches and finds artwork for a
  selection, with pause, stop-after-current and restart-safe resume.
- **Full Auto Process** (off by default) writes by evidence tier and leaves everything it cannot
  prove in Review.
- [Fill missing conductor](docs/user-guide/review-and-apply.md#fill-missing-conductor)
  lets you preview the conductor of the exact recording you approved.
  Manual Apply and Fill can add the name to an empty field. Full Auto leaves it alone.
- Large runs are planned in batches that never split an album, and a reviewed plan can run on the
  automation server as one resumable job.

<details>
<summary>More about Review and Full Auto</summary>

- **Evidence tiers.** With **Full Auto Process** enabled in **Settings > Library and scanning**, strong
  evidence is written without a manual approval. For moderate evidence, *Write confident fields;
  keep uncertain ones* (the default) writes only the proven fields (for example the album but not a
  disputed date); *Hold the whole track for Review* is the alternative. Everything else stays in
  Review. The **Auto Processing Studio** shows each decision and offers Pause, Rewind, Undo
  Selected, Continue and Stop After Current.
- **What Full Auto leaves for you.** A file whose header length disagrees with its audio, a
  placeholder title such as "Track01", a catalog album the file's fingerprint disputes, a file name
  that names another act and song, a proposal without an album or date, another act or version, a
  featured or related act as album artist, and a chart or promo compilation as an album. Each is a
  setting.
- **Album changes.** When an album changes, track and disc numbers follow the new release
  (configurable). An album change whose cover could not be fetched says which approved values were
  not written.
- **Twins.** A byte-identical copy of a file whose reviewed metadata was written follows that twin:
  research proposes exactly the values (and Full Auto the cover) written to it without asking the
  providers again, unless that would move a live, remix or edit copy onto the studio album.
- **Names and credits.** Full Auto follows the featured-artist policy, writes filename-safe
  look-alike punctuation left by older taggers (a one-dot leader for `.`, a ratio sign for `:`) with
  the real character, and reports a standardized name another file already holds, saying whether it
  is a byte-identical copy or the same audio; neither file is touched.
- **Plans, batches and tranche jobs.** `library.full_auto.plan` tells, for each track, what Full
  Auto would do (its evidence tier, route, the fields it writes and keeps, the hold reason, the
  candidate and the cover) without writing anything. Full Auto, the duplicates removal and the
  managed-recovery restore take any number of files and plan their own batches
  (`library.full_auto.batches.*`, `library.duplicates.remove.batches.*`,
  `library.recovery.restore.*`): an album is never split, items refused for the same reason last
  time are skipped, and one failing file never fails its batch. A reviewed decisions document runs
  as one resumable job on the server (`library.tranche.execute`): a pilot is written and checked
  first, a gate stops the job when it fails, the rest is written in batches, Plex is checked,
  deferred items are finished, every file the decisions did not write is hash-checked, and one
  receipt says where the time went. A Plex or storage outage pauses the job instead of failing it.
- **Bulk Apply and Undo** for approved tracks, with one confirmation across batches.

</details>

### 🛡️ Safe writes, backups and Undo

- Before changing a file's contents, BeatNeat rechecks the exact source, records its intent,
  verifies a backup and stages the change. It checks the final bytes and never moves a file
  onto an occupied name.
- **Rename whole library…** has a separate copy choice. If you move a song without a copy,
  Undo needs the unchanged song at its new path. The preview shows which albums need copies.
- Every tag value, frame, picture and audio byte a write does not manage is compared with the
  source; any loss refuses the write.
- Interrupted transactions are recovered at the next start; nothing is deleted permanently.

<details>
<summary>More about safe writes, backups and Undo</summary>

- Choose a **Backup strategy** in **Settings > Backups and recovery**. **Full file backup**
  (the default) keeps the originals for Undo. **Database history** saves the old tags and
  covers. BeatNeat keeps the whole original for audio changes and whenever it cannot
  rebuild the file exactly.
  Activity checks the current file and its saved copy or tags before restoring it.
- **Recovery limits.** The recovery folder's limits (3,000 files and 5 GiB by default) and a
  low-disk warning are checked before every write, and backups are never pruned automatically:
  **Free recovery space…** previews and removes the backups of older changes a page at a time, by
  default only those Undo no longer needs. Settings > Backups and recovery proposes a limit from the
  free space on the recovery volume (never all of it, always keeping the low-disk reserve), warns
  before you save a larger one and can follow the proposal by itself. A refused write says what it
  needed, and a planned run says before it starts which batches the limit would refuse.
- **Interruptions.** A write that another program (such as Plex) interrupts by opening the new file
  is finished when the file already holds exactly the approved bytes and the backup holds the
  original, at once or at the next start. A file that changed since it was scanned is scanned again
  before research. Cover writes are verified by their bytes too.
- **Safe Mode.** `--safe-mode` launches a session with online lookup, automatic processing and
  media writes disabled.
- **Application database.** `database-backup` creates and verifies a backup, and
  `database-restore` stages a verified restore for the next start of the desktop or an automation
  server.

See [Data safety](docs/data-safety.md).

</details>

### 🖼️ Artwork

- Covers from the Cover Art Archive (the exact release and its album group), Apple, Deezer, exact
  MusicBrainz-linked Discogs releases, covers already in the folder or on sibling tracks, and
  optionally the matched Plex item.
- Optional sources with your own keys: fanart.tv, TheAudioDB and Brave Image Search
  (manual review only by default).
- Last.fm covers are off by default. [Last.fm's API terms](https://www.last.fm/api/tos)
  prohibit using its images. Only desktop Settings can turn this option on, after a
  warning. You need your own key and an active Last.fm Pro account for personal,
  non-commercial use.
- Only front covers are recommended, ranked by cross-provider agreement, the album's own edition
  and size.
- Library's **Albums** view shows the library as albums (a cover grid or a list) and opens on the
  ones that need attention: no cover, some tracks missing one, small or mixed covers. **Use the
  album's main cover** gives the odd tracks the picture most of the album carries.

<details>
<summary>More about artwork</summary>

- **Validation.** Images are HTTPS-only, host-allowlisted, size- and decode-bounded, and
  validated before preview or embedding. A reviewed download that does not match its SHA-256 is
  fetched once more past the image cache, and a cover already embedded byte for byte is not
  written again.
- **Reviewed covers.** Automation clients can pre-review artwork in bulk (`artwork.discover_many`)
  and pass the choices to Full Auto; one approved cover can be shared across an album. A reviewed
  choice also replaces a wrong cover on a file whose album is already right, a reviewer's cover
  wins over a catalog's own cover, and a choice Full Auto does not embed is reported with its
  reason. A cover that cannot be fetched does not hold up the album: the album is written and the
  cover retried on its own (`artwork.cover_retries.*`).
- **Covers without a candidate.** A reviewed cover can be written to a track without a Review
  candidate (`artwork.cover_only.*`, **Library > Cover Only**, **Review > Write Cover Only…**),
  and Full Auto writes a held track's reviewed cover as a cover-only write, its tags untouched.
- **Singles and old releases.** Singles, EPs and pre-1970 releases reach Discogs (their linked
  releases and the single's 7-inch and 78 rpm releases), and a store graphic does not replace a
  single's cover by default.
- **A cover for a release that has none.** For a private CD or a mixtape whose cover exists
  nowhere, **Find a Representative Image** offers images that stand in for it: the act's own album
  closest in time, a photo of the act, a free-licensed Wikimedia image of what the title names, or
  a clean generated text cover. Each is marked representative, written only after you pick it, and
  recorded so a later check can replace it when an original turns up.
- **Size.** The largest version of a picture is always preferred; a cover smaller than the
  preferred minimum is written only when nothing larger exists.
- **Folder artwork.** Plex shows a folder's `Folder.jpg` (and Windows Media Player's `AlbumArt`
  images) as the poster of every album in that folder. **Tools > Covers, names and genres > Folder artwork**
  audits folders read-only, moves the images of mixed-album folders to verified recovery after a
  preview (except single-album folders and Inbox folders). Undo restores them. The tool gives
  each album its embedded cover in Plex.

</details>

### 👯 Duplicates

- **Library > Duplicates** keeps the best copy of each recording and groups files only with proof
  that they are the same recording.
- The audio of each copy is measured, and the best lossless and the best lossy copy are kept.
- BeatNeat can carry Plex playlist entries, ratings, play counts and collections to the kept
  copy. You can restore removed files.

<details>
<summary>More about duplicates</summary>

- **Proof.** Copies are grouped by identical audio, the same fingerprint, matching fingerprints
  (two rips of one recording at other bit rates or in other formats), or the same reviewed
  recording. Other versions (live, remix, radio edit, remaster) and two tracks of one album stay
  apart, and numbered titles of one album or show ("Saint Stephen (2)") are other performances.
- **Measured quality.** Each copy's audio is analysed once with ffmpeg and cached: decoder errors,
  missing audio and dropouts, a FLAC made from an MP3 or an MP3 whose audio stops far below its
  label, real bit depth and stereo, the bit rate with VBR ahead of CBR, the encoder preset,
  clipping, a quiet rip and dynamic range. Each removed copy says exactly why it lost.
- **Whole albums.** A copy in a whole album is never removed for a loose copy; of two whole copies
  of an album the better one is kept whole and the other removed whole, never in part. **Broken
  Albums** (`library.duplicates.albums.audit`) lists albums earlier removals broke, with each
  copy's restore operation.
- **What follows the kept copy.** Reviewed tags (except from compilation albums), Plex playlist
  entries (to the best retained lossless copy by default), the Plex rating, plays, collections,
  labels and user-edited moods and genres, and the stars and play counts players wrote into the
  file. A group whose user data cannot be carried is not removed, and the receipts say per group
  what was carried. User data earlier removals lost can be restored from a Plex database backup
  (`library.duplicates.user_data.*`).
- **Re-audit.** Copies removed under the basic ranking can be re-audited where they wait in the
  recovery folder (`library.duplicates.reaudit`): one that now wins is restored and the other copy
  removed in its favour.
- **Removal.** Copies go to the Windows Recycle Bin, or, on a network share, to a byte-verified
  recovery copy; never permanently deleted. While Plex does not answer, the duplicates pass says
  "Plex unavailable" and waits.
- **The Duplicates workspace** shows fingerprint groups with an advisory keep score, optional
  byte-for-byte verification and playback, for decisions you make file by file.

</details>

### 🏷️ Naming

- Standardized renaming from approved tags with nine ready-made patterns, including **`Artist - Title`** and
  the default `Album Artist/Album/Disc-Track - Title`, plus a closed-field custom template.
- Every file keeps its own extension, and a rename that changes only letter case is applied too.
- Featured-artist policy: primary artist only (the default) or a standardized `feat.`, `featuring`
  or `ft.` credit.

<details>
<summary>More about naming</summary>

- **Presets.** `Album Artist/Album/Disc-Track - Title` (the default), `Artist/Album/Disc-Track -
  Title` and `Album Artist/Album/Title` reorganize from the library root; `Artist - Title`,
  `Title - Artist` and `Disc-Track - Artist - Title` rename in place. Three more add the album's
  year. Your own pattern can also hold the genre, the first letter of the artist, the track and the
  disc. In folders you can add the approved edition with `{edition}` and the English
  release type with `{release_type}`. Both leave the album title in the tags unchanged.
- **One album, one folder.** All songs of an album get the same year, and an album that has a folder
  keeps it until you rename all its songs.
- **Long values.** A value too long for a Windows path never blocks a write: the file or folder
  name is shortened at a word break, and the tag keeps the full text.
- **Taken names.** When another file already holds the standardized name, the track keeps its
  name and the result names the other file; nothing is overwritten.
- **Rename only.** Apply a saved naming pattern to selected songs or
  [the whole library](docs/user-guide/review-and-apply.md#renaming-files-and-the-naming-patterns)
  without changing any tags. Preview the paths and space needed before confirming.
  A whole-library Rename gives each completed album its own Undo.

</details>

### Media servers

Connections are optional. [Set up folder mappings](docs/user-guide/media-servers.md) so
BeatNeat knows which changes each server should see. File Undo cannot guarantee that a
server will restore its own history.

| Server | What BeatNeat can do | What to watch for |
|---|---|---|
| [Plex](docs/user-guide/plex.md) | Sync tags and posters, check the result and carry static playlist entries across moves. | Manual sync is the default. BeatNeat leaves Plex's database and library-wide agent settings alone. |
| [Navidrome](docs/user-guide/media-servers.md#connect-navidrome) | Request a scan after writes. When Apply changes tags and moves a song, a scan between the two helps preserve plays, ratings and playlist entries. | If the scan cannot finish, let the move wait. Moving anyway risks losing plays. |
| [Kodi](docs/user-guide/media-servers.md#kodi) | Scan changed folders, refresh covers and carry ratings, plays and last-played times to moved songs. | Changes can wait for your approval. Automatic updates require a verified Kodi version and interface. |
| [JRiver Media Center](docs/user-guide/media-servers.md#jriver-media-center) | Point an entry at a moved file and refresh tags. | Field changes require a verified build. Removed files are reported only. |
| [Jellyfin](docs/user-guide/media-servers.md#map-a-folder-for-jellyfin) | Notify the server of changes to mapped files. | Moving or renaming songs can drop them from playlists. Changing key tags in the same step can also cost play counts and favourites. |
| [Emby](docs/user-guide/media-servers.md#what-the-servers-refresh) | Notify the server of changes to mapped files. | The same playlist risk applies. Changing key tags can cost play counts and favourites even without a move. |

For Jellyfin and Emby, the key tags are title, album, album artist, track number and disc
number. The server decides what to scan. BeatNeat cannot yet repair lost playlist entries
or play history on either server.

### 📺 Plex

- Optional and off by default: set the server, library, token and the Windows-to-server path
  mapping in **Settings > Plex and media servers > Connection**, then run **Test & Discover**.
- Exact physical-path matching, per-track Title, Artist, Album and Date updates, poster uploads and
  targeted folder scans, each verified afterwards. Manual sync is the default; automatic sync after
  a write is opt-in.
- BeatNeat never writes Plex's database or changes its library-wide agent settings.

<details>
<summary>More about Plex</summary>

- **Checking what Plex shows.** `plex.check` finds written files in Plex by their exact path (also
  after a rename gave them a new Plex item), compares their tags, album and poster, and says which
  are synchronized, different, missing, misfiled under another artist or split across album
  containers. `plex.check.resync.*` re-synchronizes the differing ones in paced batches,
  `plex.misfiled.audit` checks any artist, and `plex.check.folder` diagnoses a folder Plex never
  adds back.
- **Albums.** **Tools > Plex and players > Duplicate albums** merges one album Plex shows several times under an
  artist, through Plex's merge command, with a journal and verification (there is no automatic Undo,
  and media files never change). A compilation tagged Various Artists is filed under Various Artists
  by every sync instead of once per track artist, and `plex.various_artists_splits` repairs earlier
  splits. Plex's several Various Artists items merge into one. One-track album containers Plex keeps
  after a tag write are merged into the album the tags name (journaled and undoable).
- **Artists.** **Tools > Covers, names and genres > Artist names** unifies the spellings of one artist
  ("AC/DC" and a look-alike, "Blink‐182" and "blink‐182"), choosing your pick, then your
  preferred spellings, then your alphabet when enabled, then Plex's
  matched artist, else MusicBrainz's, else the spelling most files use; aliases and typos go to a
  review list. Your local playlists follow when files get new names. **Tools > Plex and players > Plex artist
  items** repairs artist items Plex's online agent renamed or filled with another act's songs, and
  merges duplicate items. An artist matched to another act of the same name is found from its files'
  MusicBrainz ids and fixed, and a joint credit whose ids name one member is offered a preview of
  the id rewrite.
- **Playlists.** Plex makes a new item whenever a file's path changes, and drops the old item's
  playlist entries at its next scan. Before a rename, a conversion or a duplicate removal, BeatNeat records the file's static playlist entries and puts each one back on the new item
  (`plex.playlists.carry.*`); `plex.playlists.snapshot` saves every playlist to a report, and
  `plex.playlists.duplicate_removals` repairs the entries earlier removals left behind.
- **Posters.** A poster that no longer loads, is missing or is much smaller than the files' cover
  is not synchronized: the re-sync uploads the file's cover and fetches it back to check it, and
  `plex.posters.audit` and `plex.posters.repair.*` find and fix every broken album poster with the
  cover most of its tracks embed, shown for review first.
- **Waiting for Plex.** After a batch writes, the wait for Plex ends when Plex's activity list
  shows its scan finished, and sibling folders are scanned through their parent once. Long Plex
  outages and failed Plex database backups are reported in the status.

</details>

### 🤖 Automation: CLI, HTTP API and MCP

- Every catalog operation (`automation capabilities`) is available from the terminal, an
  authenticated loopback HTTP API with OpenAPI documentation, and an MCP server for AI assistants.
  All three call the same application services as the desktop.
- Media changes are preview-then-execute: the execute call must pass the exact confirmation id the
  preview returned.
- Long jobs run on the server, keep their progress per track, and can be paused, cancelled and
  resumed.
- **[Using BeatNeat with AI](docs/ai-and-cli-examples.md)**: connect Claude Code, the Claude app
  or any MCP client, 27 real-world examples by goal (what you say, the operations it calls, what you
  get) and ten command-line recipes.

<details>
<summary>More about automation</summary>

- **Writer lease.** The HTTP API and MCP servers take a database writer lease when they start and
  renew it every 20 seconds; a second server started while it is held runs read-only and reports the
  holder. The desktop app takes it too: opened beside a writing server it is read-only until the
  lease is free. **Take over writing…** in the window drains a local API server (by default once it
  has been idle for 2 minutes) and then takes the lease, and **Let the server continue** cancels
  that drain. [Terminal calls](docs/automation/servers-clients-and-runs.md#terminal-calls)
  take the lease for changes or send them to the verified local API server that holds it.
  When the desktop takes writing, you can browse while it checks interrupted changes.
  Home names the current check. Changes wait until the checks finish. If recovery fails,
  the window stays read-only and explains how to try again.
- **Restarts.** A server recovers interrupted writes whenever it takes the writer lease and
  refuses writes until then (HTTP 503 with the reason). `beatneat automation drain` stops new
  writes, lets the work in flight finish and exits the server; `--stop-runs` pauses long jobs at
  their next safe boundary, and the restarted server resumes them.
- **Operation runs.** `beatneat automation runs submit` runs an operation in the background on
  the server, which keeps its progress and result, so closing the terminal or a client crash loses
  nothing.
- **Playback-only MCP server.** `beatneat automation mcp --playback-only` offers only
  `library_play`, `library_play_stop`, `library_play_status` and `plex_track_links`, never takes
  the writer lease, runs no migrations or recovery and opens the database read-only, so it can run
  beside the API server.

See [Automation](docs/automation.md).

</details>

## Getting started

### Install

1. Open [BeatNeat Releases](https://github.com/DanTheRealMan/beatneat/releases). Under
   **Assets**, download `beatneat-<version>-setup.exe` for 64-bit Windows. The version
   number appears in the file name. If a release lists only source archives, it has no
   Windows installer.
2. Check the download came from that page and open the setup file. Windows SmartScreen
   may say **Windows protected your PC**. Choose **More info**, check the file name
   and compare the SHA-256 checksum if provided. The unsigned installer can show
   **Unknown publisher**. If the download checks out and you trust it, choose **Run anyway**.
   If you are unsure, choose **Don't run**.
3. Follow the setup prompts and open **BeatNeat** from the Start menu. Try
   [your first scan](#first-run) with a small, backed-up folder.

**Upgrading an existing installation?** Read the [upgrade steps](docs/beatneat-upgrade.md) before
starting. Use one installation method at a time because both share the same library data.
[How to check a download](docs/code-signing-policy.md).

### Requirements

| Requirement | Notes |
|---|---|
| Windows setup | Includes the desktop app, command line and Python runtime. No separate Python or uv installation is needed. |
| Identification by sound | On Windows, **Get Chromaprint** asks before downloading and verifying `fpcalc`. **Choose fpcalc…** locates an existing copy. You can [scan without it](docs/user-guide/fingerprinting.md). |
| Audio conversions and quality checks | On Windows, choose **Get FFmpeg** in **Settings > Audio and formats** or see [external programs](docs/user-guide.md#install-with-the-guided-installer). |
| Online identification | Requires internet access and your permission. [Connect a free AcoustID account](docs/user-guide/providers-and-accounts.md#acoustid) for fingerprint matches. Builds without an application key also need [your own application](https://acoustid.org/new-application). MusicBrainz, Wikidata, Apple, Deezer and the Cover Art Archive need no account. |
| Optional | A [media server](#media-servers), a Discogs personal access token, fanart.tv, TheAudioDB or Brave Search API keys. |

### Install from source

Developers and Linux or macOS users can use the **guided installer** from a clone or
source archive. It uses [uv](https://docs.astral.sh/uv/) and Python 3.12.

```powershell
git clone https://github.com/DanTheRealMan/beatneat.git
cd beatneat
.\install.ps1
```

Or double-click `install.cmd`. On Linux and macOS run `./install.sh`. Setup finds `uv` and
Python 3.12 and asks if either needs to be installed. The window walks you through **Your music**,
**Programs**, **Extras** and **Review and install**. Use `--text` for the terminal version.

Programs can use copies of FFmpeg and Chromaprint `fpcalc` you already have, the system package
manager, or a verified archive where supported. Review your choices before installing. Setup
shows its checklist and time estimate and rolls back its changes if a step fails or you stop it.
Your music and recovery folder contents stay as they are.

On install and update, setup prepares Python bytecode in the staged app folder before activating
that version. The desktop shortcut opens the active copy, so it can reuse the prepared bytecode.

Afterwards **BeatNeat setup** (Start Menu) or `beatneat-setup` (the install folder's `bin`)
changes setup choices, updates, repairs, rolls back and uninstalls. An uninstall keeps your data
unless you choose otherwise. `--yes` and `--answers FILE`
run it without questions. See the
[user guide](docs/user-guide.md#install-with-the-guided-installer).

For CLI, HTTP or stdio MCP without a desktop, see [Headless Docker](docs/user-guide/docker-headless.md).

**By hand (developers).** Run from source:

```powershell
uv sync --frozen
uv run beatneat
```

Add `--extra speech` for the speech add-on. `python -m beatneat` also starts the app. On first
start BeatNeat creates its versioned application data, cache and log directories (through
`platformdirs`, never beside your music) and upgrades its SQLite database to the current schema.

> [!NOTE]
> Guided installations on Windows use `%LOCALAPPDATA%\Programs\beatneat-app`.
> See [upgrading and going back](docs/beatneat-upgrade.md).

### First run

1. Choose **Get started**, then **Add folder**. Pick a small music folder and choose **Next**.
2. For sound matches, choose **Get Chromaprint** and confirm **Download** if needed.
   Turn on **Allow online lookups**. If prompted, [register an application](https://acoustid.org/new-application)
   and enter its key. Builds marked **Built in** in Settings skip registration.
3. Choose **Connect account…** and approve in your browser. AcoustID needs a free account
   to look up fingerprints. For an offline scan, skip steps 2 and 3.
4. Choose **Review setup**, **Scan the music folders now** and **Finish**. Select a song,
   choose **More > Process to approval (1)** and check its match in **Review**.

> [!TIP]
> Try BeatNeat on a backed-up copy of your library first. The
> [user guide's quick start](docs/user-guide.md#quick-start)
> walks through each step, and `F1` in the app opens the help for the current workspace.

## Interfaces

| Interface | Start it | Use it for |
|---|---|---|
| Desktop app | `uv run beatneat` | Scanning, Review, Full Auto, duplicates, Plex and settings, with in-app documentation (`F1`). |
| CLI | `uv run beatneat automation call OPERATION --input-file args.json` | Scripts and one-off operations; `automation capabilities --json` lists every operation and its safety class. |
| HTTP API | `uv run beatneat automation api --port 8765` | A loopback API with OpenAPI documentation. The bearer token comes from `--token`, else `BEATNEAT_API_TOKEN`, else a stable token kept in the OS credential store. |
| MCP server | `uv run beatneat automation mcp --transport stdio` | AI assistants; `--transport streamable-http` serves loopback HTTP instead. |

All four call the same application services. The
[Automation guide](docs/automation.md)
documents every operation, its arguments, the client setup and examples, and
[Using BeatNeat with AI](docs/ai-and-cli-examples.md) shows what to ask an AI
assistant for each goal and gives command-line recipes.

<details>
<summary>Command-line reference</summary>

| Command | Purpose |
|---|---|
| `uv run beatneat --version` | Print the version. |
| `uv run beatneat --safe-mode` | Launch with online lookup, automatic processing and media writes disabled. |
| `uv run beatneat doctor` / `integrity-check` | Read-only health checks of the application database. |
| `uv run beatneat database-backup --output FILE` | Create and verify a database backup. |
| `uv run beatneat database-restore --input FILE --confirm-restart` | Stage a verified restore for the next start. |
| `uv run beatneat smb-check --root "\\nas\music" [--timeout 30]` | Read-only reliability probe of a network share. |
| `uv run beatneat update-check [--releases prerelease\|final] [--status]` | Check GitHub for a newer release now (an installer is offered only when it is verified and attested); `--status` shows the scheduled checks' last result and next check without contacting GitHub. |
| `uv run beatneat seed-uat --root DIR [--format flac]` / `launch-uat --root DIR` | An isolated synthetic sandbox for writable testing (source format `mp3`, `flac`, `ogg`, `ape`, `mp2` or `wma`). |
| `uv run beatneat automation capabilities --json` | List every automation operation and its safety class. |
| `uv run beatneat automation call OPERATION --input-file args.json` | Invoke any operation. |
| `uv run beatneat automation status [--json] [--integrity]` | Sanitized health; `--integrity` also runs SQLite's quick check. |
| `uv run beatneat automation api --port 8765 [--foreign-key-check]` | The loopback HTTP API. |
| `uv run beatneat automation mcp --transport stdio` | The MCP server for AI clients. |
| `uv run beatneat automation drain [--wait 3600] [--no-exit] [--cancel] [--stop-runs]` | Drain the running API server for a restart: refuse new writes, let those in flight finish, then exit. |
| `uv run beatneat automation runs submit` / `get` / `list` / `pause` / `resume` / `cancel` / `wait` | Run and follow long operations on the server. |
| `uv run beatneat automation restore-apply` | Apply a scheduled database restore (and a scheduled compaction) now, while nothing holds the writer lease. |

</details>

## Safety and privacy

> [!IMPORTANT]
> Scanning, inspection, auditing, fingerprinting, research, Review decisions, duplicate analysis
> and viewing Activity leave media files alone. Writing a song requires a verified backup and
> a durable record. You confirm the preview yourself or give an Inbox folder permission in
> advance for specific steps on new songs. A whole-library Rename records
> moves even when you choose to move songs without copies. Removed songs go to the
> recovery folder or the Recycle Bin.

> [!NOTE]
> Online lookups are opt-in and rate-limited. AcoustID receives a fingerprint, a duration and
> both authentication keys. Catalogs receive bounded title, artist or identifier queries.
> Provider caches keep normalized fields. Local paths stay on your computer during identification.
> The optional AudD pilot sends a short excerpt only after you play and approve it.
> [Review an AudD excerpt](docs/user-guide/identification-and-research.md#review-a-paid-recognition-excerpt).

> [!NOTE]
> The check for a new BeatNeat version contacts only GitHub's API (`api.github.com`). A new version is
> never downloaded or installed automatically. A second check asks `pypi.org` and `sqlite.org` for a
> newer SQLite, the database engine that BeatNeat uses. If you installed BeatNeat from source, it keeps
> that engine current by itself, unless you change **SQLite updates**. No check sends library data.
> By default both run once a day; **Settings > Updates and diagnostics > Updates > Update checks > Only
> when I check** turns the schedule off. [What is sent](docs/privacy.md#update-checks)

> [!WARNING]
> The application database holds absolute file paths and an immutable transaction journal. Treat the
> application data folder as private. On Windows that is normally under
> `%LOCALAPPDATA%\DanTheRealMan\BeatNeat`. Never attach it, logs or real music files to an
> issue.

See [Data safety](docs/data-safety.md),
[Privacy](docs/privacy.md) and the
[security policy](SECURITY.md).

## Configuration and credentials

Settings are validated, stored in the application database and edited in the Settings workspace.
Nothing is saved until you press **Save**.

- **Fifteen categories** cover Library and scanning, Inbox, Identification and research, Albums and
  releases, Tags and names, Covers and art, Duplicates, Audio and formats, Plex and media servers,
  AI providers, Automation, Plugins, Backups and recovery, Appearance, and Updates and diagnostics.
  Each shows its essential settings first and the rest under **Advanced**.
- **Every setting explains itself.** The round **i** button beside its name (or `Shift+F1` on the
  setting) opens what it decides, every choice and its effect, the default and why, and the
  settings it works with. The Settings search finds a setting by those words too
  ([Settings in detail](docs/business-logic.md#settings-in-detail)).
- **Portable settings profiles** can be exported and imported; they never contain credentials or
  machine-local paths.

Credentials are never stored in settings. Settings hold only an OS-keyring **reference**, such as
`keyring:beatneat/acoustid`, `keyring:beatneat/discogs`, `keyring:beatneat/plex` or
`keyring:beatneat/github`, and the secret itself lives in Windows Credential Manager. Use the
**Store Key Securely…** and **Store Token…** buttons in Settings, or a terminal:

```powershell
uv run keyring set beatneat acoustid
uv run keyring set beatneat acoustid-user
```

The GitHub token for update checks is optional: GitHub answers anonymous checks for a public
repository. If you store one, use a fine-grained personal access token that can only read
(public repositories, or DanTheRealMan/beatneat alone, with *Contents: Read-only* and
*Metadata: Read-only*), through **Settings > Updates and diagnostics > GitHub token > Store
Token…**; it is sent to `api.github.com` only.

> [!CAUTION]
> Never commit a local `.env`, and never paste keys into issues, logs or automation JSON.

## Documentation

| Topic | Document |
|---|---|
| Every page, by audience | [Documentation index](docs/README.md) |
| Using the app | [User guide](docs/user-guide.md) |
| The words the app uses | [Glossary](docs/glossary.md) |
| How it decides | [How it works: business logic](docs/business-logic.md), [album choice rules](docs/album-choice-rules.md) |
| CLI, HTTP API and MCP | [Automation](docs/automation.md) |
| AI assistants and command-line recipes | [Using BeatNeat with AI](docs/ai-and-cli-examples.md) |
| Providers and hosting MusicBrainz | [Providers](docs/providers.md) |
| Metadata, release and naming policy | [Metadata policy](docs/metadata-policy.md) |
| Writes, backups, recovery and Undo | [Data safety](docs/data-safety.md) |
| Local data and credentials | [Privacy](docs/privacy.md) |
| Reporting vulnerabilities | [Security policy](SECURITY.md) |
| Developers and AI assistants | [Developer guide](docs/developer-guide.md), [AGENTS.md](AGENTS.md) |
| Writing the documentation | [Documentation style guide](docs/developer/documentation-style.md) |
| Architecture | [Architecture](docs/architecture.md) |
| Subsystem internals, by topic | [Developer reference](docs/developer-reference.md) |
| Development setup | [Development](docs/development.md) |
| Tests, CI, packaging and release | [Testing, CI and release](docs/testing-ci-release.md) |
| Capabilities, limitations and roadmap | [Project status](docs/project-status.md) |
| Desktop design and interaction rules | [UI design](docs/ui/README.md) |
| Feature comparison | [Competitor parity](docs/competitor-parity.md) |
| Plugins (not implemented) | [Plugins](docs/plugins.md) |
| Version history | [Changelog](CHANGELOG.md) |

## Development

```powershell
uv sync --frozen
# A focused test while iterating
uv run pytest -q -p no:cacheprovider tests/unit/test_cli.py
# Everything except the slow scale proofs (tests/performance)
uv run pytest -q -p no:cacheprovider -m "not performance"
# Parallel unit and integration feedback, then the exhaustive sharded matrix
uv run --extra plugins python scripts/run_test_matrix.py --tier fast
uv run --extra plugins python scripts/run_test_matrix.py --tier full --jobs 2
# The full suite with branch coverage and the coverage gate
uv run pytest -q -p no:cacheprovider --cov=beatneat --cov-branch --cov-report=json:coverage.json
uv run python scripts/verify_coverage.py coverage.json
# Static checks
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
```

The coverage gate requires at least 85.0 % statements, 67.0 % branches and 81.5 % combined. Tests
use synthetic media and offline provider doubles, so no credentials or network access are needed.
CI runs the suite in 19 groups on public repositories and 12 on private repositories.
The remaining checks include Ruff, mypy, dependency and Bandit security scans,
and release-artifact verification. See
[Testing, CI and release](docs/testing-ci-release.md)
and the [developer guide](docs/developer-guide.md).

## Status and versions

The Windows desktop has been tested by hand. Linux and macOS have automated checks only.
Nobody has tried the desktop app by hand on either system yet. The automated macOS desktop
check has passed on GitHub's Mac runners for several releases.
See [platform support and limits](docs/automation.md#platform-support-and-limits)
and [available downloads](https://github.com/DanTheRealMan/beatneat/releases).

- [CHANGELOG.md](CHANGELOG.md): the
  version history.
- [Project status](docs/project-status.md):
  the current capabilities, known limitations and roadmap.

## Contributing

For questions and bug reports, see [Get help](SUPPORT.md). Please follow the
[code of conduct](CODE_OF_CONDUCT.md). Contributions are welcome. Read
[CONTRIBUTING.md](CONTRIBUTING.md)
first: every functional change keeps the desktop, CLI, HTTP API, MCP server and documentation in
step, and is test-driven. Report security problems privately as described in
[SECURITY.md](SECURITY.md), not in a
public issue.

## License

GPL-3.0-or-later; see [LICENSE.md](LICENSE.md).

Copyright (C) 2026 DanTheRealMan. BeatNeat is free software: you can redistribute it and/or
modify it under the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version. It is
distributed WITHOUT ANY WARRANTY; see the GNU General Public License for details.

Third-party components and their licenses are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
`fpcalc` (Chromaprint) and ffmpeg are installed separately and are not distributed with BeatNeat.
