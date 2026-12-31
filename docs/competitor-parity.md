# Competitor parity

This page compares BeatNeat with the music-library tools people use beside it or instead of it:
taggers such as MusicBrainz Picard, beets and Mp3tag, players with library tools such as foobar2000,
MediaMonkey and MusicBee, commercial fixers such as SongKong and Helium, and the media servers, DJ
analysers, duplicate finders, sound tools and audiobook tools around them.

BeatNeat finds out what each song is, shows every change before it writes, and keeps a verified
backup, so that a change can be undone. It would rather leave a song alone than guess.

> [!NOTE]
> This is the state of 31 December 2026. **Available** means BeatNeat 0.9.10. **In the next version**
> means 0.9.11, which is built and in its last tests, but not released. **Planned** has no date.

Claims about other tools come from their own sites, documentation and release lists, named under
[Sources](#sources). [Versions checked](#versions-checked) gives the date of the last look at each
tool. Where a fact was not found, this page says so.

## Contents

- [At a glance](#at-a-glance)
- [What BeatNeat does](#what-beatneat-does)
- [Feature table](#feature-table)
- [Playlists, sound and audiobooks](#playlists-sound-and-audiobooks)
- [Other tools at a glance](#other-tools-at-a-glance)
- [Where BeatNeat leads](#where-beatneat-leads)
- [Where BeatNeat matches](#where-beatneat-matches)
- [Where BeatNeat trails](#where-beatneat-trails)
- [On the roadmap](#on-the-roadmap)
- [Not planned](#not-planned)
- [Versions checked](#versions-checked)
- [Sources](#sources)

## At a glance

| Leads | Matching areas | Gaps |
|:-:|:-:|:-:|
| 11 | 30 | 18 |

In the [feature table](#feature-table) BeatNeat has a full mark in 65 of 81 rows, a partial mark in
13 and none in 3. In 13 rows another tool in the table has a full mark where BeatNeat has not.

Which tool suits which job:

| You want to | Good choices | Why |
|---|---|---|
| Clean up a large library that Plex serves | BeatNeat, SongKong | BeatNeat shows each change, and playlists, ratings and plays follow. SongKong also keeps a lasting Undo, and runs on Windows, macOS and Linux |
| Tag new albums by hand | Picard, Mp3tag, Kid3 | Picard matches whole albums and knows songs by their sound. Mp3tag and Kid3 are made for editing tags by hand |
| Write your own scripts | beets, Picard, Mp3tag | BeatNeat has settings and fixed parts, not scripts |
| Clean up and listen from a home server, also on a phone | Codetta | A web app that is also the player |
| Clean up and play in one program | Helium, MediaMonkey, MusicBee, JRiver | BeatNeat plays a song only to check it |
| Have new music filed by itself | Codetta, SongKong, beets-flask | They tag new albums and move them to their place. BeatNeat prepares new files for Review; Inbox folders are planned |
| Put playlists in order | Helium, foobar2000, MediaMonkey, JRiver | BeatNeat removes repeats from Plex playlists. The rest comes in the next version |
| Change the sound of many files | dBpoweramp, foobar2000 | BeatNeat converts, levels and trims. More steps come in the next version |
| Edit one recording by hand | Audacity | BeatNeat doesn't edit inside a song |
| Look after audiobooks and podcasts | Audiobookshelf | Planned in BeatNeat |
| Work on a Mac or on Linux | Picard, beets, Kid3, SongKong | BeatNeat is tested by hand on Windows only |

## What BeatNeat does

| Status | Meaning |
|---|---|
| Available | Implemented in 0.9.10 and covered by tests. |
| Available, with Undo | The same, with a verified backup, recovery and Undo where files change. |
| Available, off at first | You turn it on in Settings. |
| In the next version | Built for 0.9.11 and in its last tests; not released. |
| Planned | On the [roadmap](#on-the-roadmap), with no date. |
| Prohibited | Deliberately never done. |

**Library, formats and platforms**

| Capability | Status | Notes |
|---|---|---|
| Folders and selected files | Available | The list of files is fixed when a scan starts. Hidden folders can be scanned, off by default. |
| A searchable library | Available; more in the next version | Filters, sorting, saved views, custom text fields and CSV exports that pause and continue. A selection stays across pages. Next: names from your own collection as you type. Plex ratings, plays and playlists are not columns yet. |
| Library and Albums views | Available | Counted views such as Needs attention and No cover, filter chips, covers, album cards and keyboard shortcuts. |
| Formats | Available | Verified tag and cover writes for MP3 and MP2, M4A and audio-only MP4, FLAC, Ogg Vorbis, Opus, Monkey's Audio, WavPack, Musepack, AIFF, DSF, DSDIFF, WAV, WMA, and Matroska and WebM audio. Raw AAC and SHN are not tagged; SHN converts to FLAC. |
| Platforms | Available; Linux and macOS with automated checks only | Windows is tested by hand. A Docker image without a window runs on x86-64 Linux. GitHub builds the unsigned Windows installer, with a build record for each file. [Platform support and limits](automation.md#platform-support-and-limits) |
| Guided installer | Available | A setup with pictures or in the terminal, which can also get FFmpeg and Chromaprint and connect a free AcoustID account. |
| Updates | Available | The program tells you about a new version and never installs it by itself. |
| Scale | Available | Made for libraries of 300,000 songs, and measured on an invented one of that size. |
| Analytics | Available | Charts that open exactly the tracks they count. The Genre explorer shows genres over time, how they connect, and what you own against what you play. |
| Audiobooks and podcasts | Planned | A shelf in the Library first, a chapter editor later. |

**Identification and research**

| Capability | Status | Notes |
|---|---|---|
| Identification by sound | Available | Chromaprint, AcoustID and MusicBrainz, or your own MusicBrainz mirror. Lookups use your own AcoustID key, which a link in the browser can fetch. |
| Original-album research | Available | Deep Research follows a recording through MusicBrainz, Wikidata, Apple and optional Discogs catalogs to the album it first came out on. What can't be proven stays open. |
| Exact source edition | Available, off at first | Barcodes, catalog numbers, release IDs, disc IDs (also from cue sheets and rip logs) and Discogs links prove the edition. |
| MusicBrainz round trip | Available | On request, matched tracks are compared with MusicBrainz's current data. Missing albums of an artist can be listed, and an unknown album opens MusicBrainz's form with its fields filled in. |
| Contributing to AcoustID | Available, off at first | Approved, strong links only, with a preview of exactly what is sent. |
| Measured confidence | Available | Song, album and date have their own confidence, checked against a threshold you set. A monthly report shows how often confident proposals were right. |
| Further evidence | Available, off at first | Wikidata, Last.fm tags, a paid AudD recognition of one short excerpt, speech recognition on your own computer, and AI research and cover reading that count as evidence only. Next version: one monthly limit for all paid lookups. |

**Review, rules and automation**

| Capability | Status | Notes |
|---|---|---|
| Review | Available | Keep, Now and Proposed side by side for each field, down to capitals and look-alike characters. A song can be approved as it is, alone or many at once. |
| Review in a browser | Available, off at first | On this computer only. Applying from the browser has its own setting and is confirmed in BeatNeat. |
| Rules and field policies | Available; more in the next version | Each rule for albums, releases and credits is a setting with an example. Each field can be locked, filled only when empty, or changed only on strong evidence. Next: try rules on up to 24 songs before you save, and keep the tags of chosen folders. |
| Safety choices | In the next version | You decide what happens when another program changed a file, when recovery space runs out, or when one song of a batch fails. Five core protections always stay on. |
| Tag editor and imports | Available, off at first | Set, clear, replace, split, join and change case for many songs, tags from file names, and CSV import. Each batch has one Undo. |
| Track lists and album details | Available | For an album no database knows, paste a track list or copy the details from one song to others. |
| Artist names in your own alphabet | Available, off at first | The artist's main MusicBrainz name in your language, for every song of that artist. Your own spellings come first. |
| Naming patterns | Available | Keep-current, six Windows-safe naming presets, three more ready-made patterns and your own pattern of fixed parts, such as the year, genre, edition and disc. No functions. |
| Rename the whole library | Available, with Undo | One preview for every saved folder, one confirmation, and Undo by album. |
| Companion files | Available, with Undo | Lyrics, pictures, scans, logs, cue sheets and playlists follow their song or album. Local M3U and M3U8 files are updated. |
| Unattended processing | Available, off at first; more planned | Full Auto writes only what the evidence proves and leaves the rest for Review; you confirm each run. An inbox checks chosen folders on a schedule and prepares new files for Review, without changing them. Planned: Inbox folders that process new songs by themselves. |
| History and Undo | Available; more in the next version | One Undo for a whole Apply, an album or a song, also after a restart. Changes in Kodi, JRiver and Plex playlists are listed too. Next: Undo for a sync to Plex. |
| Tools | Available; more in the next version | One list. Most tools share one page: it checks, shows every change and asks once. Open in Tool takes chosen songs from the Library to a tool. Next: six groups with a search. |
| Command line, API and MCP | Available | A command line, a local HTTP API and an MCP server share more than 600 operations, with a preview and a confirmation for each write. A connected AI app may only look and prepare changes until you allow more. |
| Assistant in the app | Available, off at first | Answers questions about the library with the model you choose, and prepares changes that only the window can confirm. |
| Plugins | Available, off at first | Reviewed plugins run in a sandbox and propose into Review. They never write. See [Plugins](plugins.md). |

**Covers, lyrics, loudness and tags**

| Capability | Status | Notes |
|---|---|---|
| Finding covers | Available | Cover Art Archive, Apple, Deezer, linked Discogs, local folders and optional Plex, fanart.tv, TheAudioDB, Last.fm and Brave Image Search, with size and agreement checks. |
| Writing covers | Available, with Undo | Into the song and as a folder picture. A larger cover is kept. |
| Artist pictures | Available | Photos with source, licence and credit, for the artist's folder, Kodi, Navidrome or the Plex poster. |
| Lyrics | Available, off at first | LRCLIB lyrics for a song, an album or the library, and copies to and from `.lrc` and `.txt` files. |
| Loudness | Available, off at first | ReplayGain 2.0 and R128 tags, lossless gain for MP3 and AAC, or new encoding, at -18, -14, -16 or -23 LUFS. |
| Tempo, key and mood | Available, off at first | Measured on your own computer, also overnight. Mood is shown as a list or a map, and fills empty mood tags of many songs at once. A result that isn't sure is shown as unknown. |
| Genres | Available | Several genres for each song, a genre tree from MusicBrainz, and Discogs and Last.fm as evidence. |
| Classical music | Available, off at first | Work and movement, conductor, orchestra and soloists with their instrument. Which players show them is not checked yet. |

**Audio, playlists, duplicates and media servers**

| Capability | Status | Notes |
|---|---|---|
| Audio checks | Available | One Integrity check, with a full decode when you want it, finds damage and MP3s that play with glitches. An origin check finds lossless files made from lossy ones, with a spectrogram. A comparison finds files that changed by themselves. |
| Repairs | Available, with Undo | One Repair files tool for broken frames, wrong durations, stray bytes and wrong headers. Each repair is proven by decoding. |
| Trimming | Available, with Undo | Long silence, and pieces of the previous or next song. You see and hear each cut. An MP3 is never encoded again. |
| Conversion | Available, with Undo; more in the next version | FLAC, ALAC, WAV, AIFF, MP3, AAC, Opus and Ogg Vorbis, each result checked by decoding. Recipes keep your choices, and the plan names what is lost. Next: chapters, sort names, BPM, key and mood go along. |
| Sound workshop | In the next version | Cut silence, fewer channels, rumble, tone, quiet parts, equal loudness, a peak limit and another format, in one run. You can listen first, and undo the run or single songs. |
| Playlists from rules | Available, with Undo; more in the next version | A Plex playlist, or a file for Navidrome, from genre, decade, tempo, key, mood and other fields. An M3U file becomes a Plex playlist. Next: sorting by several fields. |
| Playlists page | In the next version | Remove repeats, shuffle and spread, for Plex playlists and M3U files, with a picture of now and after. Save as M3U8, M3U, PLS, XSPF or CSV, or copy to Kodi or Navidrome. Today a tool removes repeats from Plex playlists. |
| Duplicates | Available, with Undo | Copies are matched by sound and ranked by measured quality; albums stay whole. Each copy says why it stays or goes. Playlists, ratings and plays move to the kept copy in Plex, JRiver and Kodi. A lossless copy never goes for a lossy one without your choice. |
| Missing songs and albums | Available | Missing tracks and discs of an edition, and missing albums of an artist. Read-only. |
| Plex | Available, off at first; more in the next version | Tags and posters by exact path, with a check. Repairs and merges of artists and split albums. Playlist places, ratings and plays follow a moved file. Never writes Plex's database. Next: Undo for a sync. |
| Jellyfin, Emby and Navidrome | Available, off at first; more planned | A refresh after each write. Navidrome reads new tags before a song moves, which helps it keep plays and ratings. For Jellyfin and Emby a preview warns before a change could cost playlist places, plays or favourites. |
| JRiver Media Center and Kodi | Available, off at first | Ratings, plays and playlists follow a rename, a move and a removed duplicate, with Undo. Kodi's own clean-up has no Undo. Changes are sent on request by default. |
| Permanent or unconfirmed deletion of duplicates | Prohibited | A removed copy goes to a recovery folder or the Recycle Bin, after you confirm it. |

## Feature table

The closest tools for a large library that Plex serves, by area. Every mark has a source in the
tool's own documentation. A **?** means that no official source was found, not that the tool lacks it.

| Mark | Meaning |
|---|---|
| ✓ | Built in, also when only a paid edition has it, or an official or widely used plugin, component or web source |
| ◐ | Partial: limited, read-only, a third-party add-on, or some formats only |
| ✗ | Confirmed absent, or deliberately excluded |
| ? | Not found in its documentation |
| – | Not applicable |

Helium's column covers two programs, Helium 18 and Helium Light. A mark is partial where only one of
them has the feature. In BeatNeat's column the mark stands for 0.9.10. "Next version" and "planned"
say what comes later.

**Identification and metadata sources**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Acoustic fingerprint (AcoustID / Chromaprint) | ✓ | ✓ | ✓ | ✗ | ◐ | ✓ | ◐ |
| Lookup by tags against an online database | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Unattended whole-library identification | ✓ | ✓ | ✓ | ✗ | ? | ✓ | ✓ |
| Exact edition from barcode, catalog number or disc ID | ✓ | ◐ | ◐ | ✓ | ◐ | ? | ✓ |
| Contributing fingerprints to AcoustID | ✓ | ✓ | ✓ | ✗ | ? | ✓ | ? |
| Self-hosted metadata mirror | ✓ | ✓ | ✓ | ◐ | ◐ | ? | ? |
| Speech recognition of untitled clips | ✓ | ? | ✗ | ✗ | ✗ | ? | ✗ |
| MusicBrainz | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Discogs | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Apple Music / iTunes | ✓ | ✗ | ◐ | ✓ | ? | ? | ◐ |
| Submitting a new release to MusicBrainz | ✓ | ✓ | ◐ | ? | ? | ✓ | ? |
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
| Tags from file and folder names | ✓ | ✓ | ◐ | ✓ | ? | ? | ◐ |
| Prefers the original album over a compilation | ✓ | ◐ | ✗ | ✗ | ✗ | ◐ | ? |
| Preferred-release rules | ✓ | ✓ | ✓ | ✗ | ? | ✓ | ? |
| Original release date | ✓ | ✓ | ✓ | ◐ | ? | ? | ? |
| Genre tree or clean-up of genre names | ✓ | ◐ | ✓ | ? | ? | ✓ | ◐ |

**Covers, lyrics, loudness and audio quality**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Covers from online sources | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Cover size and quality checks, upgrades | ✓ | ◐ | ◐ | ◐ | ? | ◐ | ? |
| Back, booklet and artist images | ◐ | ✓ | ◐ | ✓ | ◐ | ✓ | ◐ |
| Missing or inconsistent cover report | ✓ | ? | ◐ | ? | ? | ◐ | ◐ |
| Lyrics | ✓ | ◐ | ✓ | ✓ | ✓ | ? | ◐ |
| ReplayGain (track and album) | ✓ | ✓ | ✓ | ✗ | ✓ | ? | ◐ |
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
| Duplicates by audio content | ✓ | ✗ | ◐ | ✗ | ◐ | ✓ | ✓ |
| Keeper chosen by quality rules | ✓ | ✗ | ✓ | ✗ | ✗ | ✓ | ✓ |
| Ratings, plays and playlists carried to the kept copy | ✓ | ✗ | ? | ✗ | ✗ | ? | ◐ |
| Preview, then recycle or quarantine (never delete) | ✓ | ✗ | ◐ | ✗ | ? | ✓ | ◐ |
| Missing tracks of an album | ✓ | ◐ | ✓ | ? | ? | ✓ | ? |
| Missing albums of an artist | ✓ | ? | ✓ | ? | ? | ? | ? |
| Rename from tags by a pattern | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Functions or scripting in naming patterns | ✗ (not planned) | ✓ | ✓ | ✓ | ? | ✓ | ? |
| Companion files follow a move | ✓ | ✓ | ✓ | ◐ | ✓ | ? | ✓ |
| Playlist files follow a move | ✓ | ? | ✓ | ? | ? | ? | ? |
| Batch tag editing | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| Albums in one file, split by their cue sheet | ✗ (planned) | ? | ? | ? | ? | ? | ✓ |
| Watch folders, automatic import | ◐ (more planned) | ✗ | ✓ | ✗ | ✓ | ✓ | ✓ |

**Playlists and sound**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Playlists from rules | ✓ | ? | ✓ | ? | ✓ | ? | ✓ |
| Playlists put in order: repeats out, shuffle, artists apart | ◐ (more in the next version) | ? | ? | ? | ◐ | ? | ◐ |
| Playlists saved as files | ◐ (more in the next version) | ✓ | ✓ | ✓ | ✓ | ? | ✓ |
| New files with changed sound: silence, tone, loudness, peaks | ◐ (more in the next version) | ? | ? | ? | ✓ | ? | ? |

**Review, safety, media servers and automation**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Undo of tag writes | ✓ | ✗ | ✗ | ✓ | ? | ✓ | ◐ |
| Undo of renames and moves | ✓ | ✗ | ✗ | ✓ | ? | ✓ | ? |
| History that survives a restart | ✓ | ? | ◐ | ? | ? | ✓ | ? |
| Removals recoverable, never permanent | ✓ | – | ✗ | ? | ? | ◐ | ◐ |
| Explains why a change is proposed | ✓ | ◐ | ◐ | ✗ | ✗ | ◐ | ◐ |
| Calibrated confidence with a threshold | ✓ | ◐ | ◐ | ✗ | ✗ | ? | ? |
| Plex | ✓ | ✗ | ◐ | ✗ | ✗ | ◐ | ✗ |
| Jellyfin, Emby and Navidrome | ◐ (more planned) | ✗ | ◐ | ✗ | ✗ | ? | ✗ |
| JRiver Media Center and Kodi | ◐ | ✗ | ◐ | ✗ | ✗ | ? | ✗ |
| Server user data carried across file moves | ✓ | ✗ | ✗ | ✗ | ✗ | ? | ✗ |
| HTTP API | ✓ | ◐ | ✓ | ✗ | ✓ | ? | ✓ |
| MCP server for AI agents | ✓ | ✗ | ✗ | ✗ | ✗ | ? | ✓ |
| In-app AI assistant | ✓ | ✗ | ◐ | ✗ | ✗ | ? | ✓ |
| Plugins | ◐ | ✓ | ✓ | ◐ | ✓ | ? | ✓ |

**Platforms, price and scale**

| Feature | BeatNeat | Picard | beets | Mp3tag | foobar2000 | SongKong | Helium |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| Windows | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| macOS | ◐ (automated checks only) | ✓ | ✓ | ✓ | ✓ | ✓ | ◐ |
| Linux | ◐ (automated checks only) | ✓ | ✓ | ✗ | ◐ | ✓ | ◐ |
| Docker or headless server | ✓ | ✗ | ✓ | ✗ | ✗ | ✓ | ◐ |
| Browser interface | ◐ | ✗ | ◐ | ✗ | ◐ | ✓ | ◐ |
| Several languages | ✗ (planned) | ✓ | ✗ | ✓ | ? | ✓ | ✓ |
| Library statistics and charts | ✓ | ✗ | ✓ | ? | ? | ◐ | ✓ |
| Genres over time | ✓ | ✗ | ? | ? | ? | ? | ◐ |
| Charts that open exactly the tracks they count | ✓ | ✗ | ? | ? | ? | ? | ? |
| What you own against what you play, by genre | ✓ | ✗ | ? | ? | ? | ? | ◐ |
| Documented use at 100,000+ tracks | ✓ | ? | ◐ | ? | ◐ | ✓ | ? |
| Free | ✓ | ✓ | ✓ | ◐ (Windows; the Mac version is paid) | ✓ | ◐ (reports and editing by hand) | ◐ (Premium is paid) |
| Open source | ✓ | ✓ | ✓ | ✗ | ✗ | ✗ | ✗ |

Notes:

- **Platforms:** BeatNeat's Linux and macOS versions pass automated checks and wait for tests by
  hand. The Docker image has no window. [Headless Docker](user-guide/docker-headless.md)
- **Prices seen on 31 December 2026:** SongKong costs £35, £50 or £99 once, and its Lite edition is
  free. Helium's Premium edition costs $39. Helium Light is free on Windows and Linux, and costs
  $17.95 once on a Mac.
- **Media servers:** BeatNeat's mark for Jellyfin, Emby and Navidrome is partial, because playlists
  and plays don't follow moves there yet. Navidrome itself recognises a moved file, but its
  documentation says that this can fail when the tags change in the same step.
- **JRiver and Kodi:** partial, because changes are sent on request by default and only checked
  builds get them with each Apply. beets' kodiupdate plugin only asks Kodi to update its library.
- **Playlists:** BeatNeat's rules fill a playlist in Plex, or a file for Navidrome with up to 500
  songs. No tool in this table was found to keep artists apart in an existing playlist; foobar2000 and
  Helium take repeats out and shuffle. Picard saves playlist files with a plugin.
- **Sound:** BeatNeat trims silence and changes loudness today. foobar2000 can use its sound effects
  while it converts. Helium has an equalizer, but whether it can change files is not
  stated.
- **Browser:** partial, because Review in a browser answers this computer only. SongKong's web
  interface has the same functions as its window.
- **Plugins and own sources:** partial, because BeatNeat's plugins must be reviewed and can only
  propose.
- **Watched folders:** partial, because BeatNeat's inbox looks on a schedule and prepares new files for
  Review, but changes none of them. Full Auto on these files is a separate run that you confirm. Inbox
  folders that do the work by themselves are planned. beets starts when you run it; its web page
  beets-flask watches folders.
- **Custom fields:** partial, because BeatNeat keeps unusual tag frames but can't edit all of them.
- **Pictures:** partial, because booklet pages are not handled yet.
- **beets:** some marks rest on its community plugins, for example for barcodes, disc pictures, AI
  clean-up and playlists in Plex. Its duplicates plugin can compare the decoded sound, so it finds
  exact copies, not other encodings of a song.
- **Picard:** some marks rest on plugins for Picard 2. The registry for Picard 3 has 31 plugins,
  and none for lyrics, Discogs, tempo or mood.
- **Mp3tag:** its Undo also covers renames and moves. No history that survives a restart was found
  in its documentation.
- **SongKong:** its Undo is kept in a database, and works after files were moved or renamed.
- **Helium duplicates:** Helium 18 searches by title and artist, and can then compare the ticked
  copies by their sound. Helium Light searches by names, keeps the best copy by a rule you choose,
  and puts it in its own playlists in place of the removed one.
- **Helium's MCP server and assistant** belong to its paid Premium edition. The server answers this
  computer only, and every write is approved in Helium's window.
- **Who is closest:** Picard and beets are the broadest free taggers. Mp3tag and foobar2000 are
  strongest at editing by hand and with scripts. SongKong and Helium come closest to BeatNeat's
  automatic clean-up.

## Playlists, sound and audiobooks

BeatNeat is adding functions in these three areas. The tables show what works today, what the next
version brings, and what other tools offer now. "Not stated" means that the pages read don't say it.

**Playlists**

| Tool | From rules | Repeats | Order | Files |
|---|---|---|---|---|
| BeatNeat, available | Plex playlists, or a file for Navidrome | Removed from Plex playlists, with Undo | In a playlist from rules: a random order that stays, by key and energy, or by one field | Reads M3U and M3U8 into Plex; writes `.m3u` for Navidrome |
| BeatNeat, next version | Sorted by several fields | Removed from playlist files too | Shuffle, and spread by artist, album, genre, decade or mood; single songs can hold their place; Undo | Writes M3U8, M3U, PLS, XSPF and CSV, and copies for Kodi and Navidrome |
| Helium 18 | Smart playlists, with a limit | Removed | Shuffle, by tempo, or a mix by key | M3U, M3U8, PLS and iTunes; Spotify with Premium |
| foobar2000 | Autoplaylists | Removed | Sorted or random | M3U, M3U8, PLS and its own format |
| MediaMonkey | AutoPlaylists, with limits | Removed when the path is the same | By several fields, or random in an AutoPlaylist | M3U, M3U8, XSPF, ASX and PLS |
| JRiver Media Center | Smartlists | Removed when the file is the same | Reshuffle, or save a sorted order | M3U, HTML, text and its own format |
| Navidrome | Smart playlists | Not stated | By several fields or random, in smart playlists | Reads M3U and its own `.nsp` files; saving is not stated |
| Codetta | Smart playlists, in Navidrome's format | Not stated | By hand | Reads M3U, M3U8 and Spotify's export; saves M3U8 |

No page read for the other tools describes a function that keeps an artist's songs apart in an
existing playlist. None of them was found to change playlists in Plex. beets can make playlists there
with the community plugin beets-plexsync.

**Sound and conversion**

| Tool | Silence and tone | Loudness and peaks | Many files | Good to know |
|---|---|---|---|---|
| BeatNeat, available | Trims silence at the start and end, without encoding an MP3 again | ReplayGain tags, a lossless gain, or new encoding | A whole library, with a backup and Undo | Converts to eight formats; no tone control |
| BeatNeat, next version | Also rumble, tone and fewer channels | Also quiet parts lifted, and a peak limit that is checked between the samples too | The same, and recipes for new songs | 30 seconds to compare before saving. No effects from other makers |
| dBpoweramp | Trims silence; equalizer, high-pass and low-pass | Volume Normalize, compression, ReplayGain; a limiter is not described | Batch conversion | More effects: fades, speed, resampling, and VST or DirectX effects. A 21-day trial; paid after that |
| foobar2000 | Skips silence; equalizer | ReplayGain, Advanced Limiter | Its converter uses the same effects | Free, with more effects as components |
| Audacity | Truncate Silence, equalizers, high-pass | Loudness Normalization, Limiter, Compressor | Macros; its manual advises 500 files at most at a time | Free and open source. Edits inside a recording, which BeatNeat doesn't |

**Audiobooks and podcasts**

BeatNeat has nothing for them yet. A shelf in the Library is planned, and a chapter editor after it.

| Tool | What it does today |
|---|---|
| Audiobookshelf 3.0.1 | A free server for audiobooks and podcasts. It finds details and covers, edits chapters, joins files into one M4B, fetches new podcast episodes and keeps each listener's place. |
| MediaMonkey | Manages audiobooks and podcasts beside music. |
| beets with beets-audible | A community plugin that sorts audiobooks with details from Audible. |
| m4b-tool 0.5.2 | A free command-line tool that joins, splits and adds chapters. |

## Other tools at a glance

Tools outside the feature table that overlap with part of BeatNeat.

| Tool | What it is | Notes |
|---|---|---|
| Codetta | Free web app for a home server that cleans up a library and plays it | Edits tags, matches on MusicBrainz, also by barcode and ISRC, names files with more than 80 functions, splits albums with a cue sheet and works on a phone. When a better copy replaces an album, favourites, ratings, plays and playlists in Codetta's own player move to it. Plex gets a scan request only. |
| wrtag | Free command-line tagger with a web page | Matches albums on MusicBrainz by tags and file names, and files them. Identification by sound was not found in its documentation. Its sync command retags without asking, and its documentation warns about that. |
| bliss | Commercial library organizer with a web page | Keeps applying your rules for covers, genres and file names as music arrives. |
| JRiver Media Center | Player and library manager for Windows, macOS and Linux | BeatNeat tells it where a file went, so an entry keeps its history. |
| Kodi | Free media center | Its scanner gives a moved file a new song with no history. BeatNeat carries the history across. Kodi 22 is a release candidate. |
| Jellyfin, Emby and Navidrome | Media servers that BeatNeat refreshes after a write | No tool was found that carries plays across moves in Jellyfin or Emby. |
| Lidarr | Watches artists, downloads their releases and retags them | Downloading is out of scope here. BeatNeat warns when Lidarr can retag the same files. |
| Plex and Plexamp | The media server and its music player | Plex matches albums by the tags inside the files, helped by a fingerprint of the sound. BeatNeat fixes the files that Plex reads. Test versions of Plexamp 5.1 also play from Navidrome and Jellyfin. |
| Roon | Music player and library manager | Shows booklets from Qobuz and your own PDF files. Roon can delete files for good. |
| MediaMonkey | Windows and Android player and library manager | Playlists from rules, audiobooks and podcasts. MediaMonkey 2027 is in public testing, with a Duplicate Manager. Its help says that tag changes can't be undone. |
| MusicBee | Windows player and library manager | Playlists from rules, custom tags and lyrics. MBXHub, an add-on by someone else, lets AI apps control it. |
| dBpoweramp and Audacity | A converter and an audio editor | See [Playlists, sound and audiobooks](#playlists-sound-and-audiobooks). |
| Audiobookshelf | Free server for audiobooks and podcasts | It sorts and plays them, which BeatNeat doesn't do yet. |
| Kid3 | Tag editor for desktop systems and Android | Matroska and WebM tags, and editing of raw tag frames. |
| puddletag | Free tag editor for Linux, similar to Mp3tag | Version 3 has no duplicate finder. |
| TagScanner | Windows tag editor and renamer | Tags from file and folder names, playlists, and export to HTML, XML or CSV. |
| Jaikoz | JThink's tagger, sister to SongKong | Regular expressions in Find and Replace, and a Bandcamp matcher. |
| Yate and Meta | macOS taggers | Yate shows a preview of renames; Meta has a genre editor. |
| OneTagger | Free tagger for DJs | Beatport, Traxsource, Bandcamp and Spotify sources and Shazam. The newest release is from 2023. |
| Mixed In Key, beaTunes and Lexicon | DJ analysers and a DJ library manager | Key, tempo and energy, cue points and playlists. Lexicon supports 14 languages. |
| Music Center, OpenTagger and Graffiti Tagger | Three small free library cleaners | Music Center and OpenTagger (both Windows) identify songs, show a preview and have Undo. Music Center speaks three languages; OpenTagger speaks Ukrainian and uses its own copy of MusicBrainz's data. Graffiti Tagger is a web app that puts extra copies in a holding folder. |

**Online services that many of these tools share**

- **MusicBrainz** answers about 800 requests a second for all its users together, and refuses the rest
  for a moment. A change of its search is planned for 19 January 2027. BeatNeat can use your own
  mirror instead.
- **AcoustID** asks for each user's own key from 1 January 2027. BeatNeat already uses yours.
- **Deezer** says that it is reviewing access to its public service. Navidrome passes on
  reports that it may close as early as January 2027. BeatNeat uses Deezer as one of several sources.

## Where BeatNeat leads

Each lead names the closest competitor, so the claim can be checked. There are 11 leads.

- **Write safety and Undo.** Before each write BeatNeat checks the file again and verifies a backup.
  It never overwrites another file, checks the result, and can undo it after a restart. One Undo
  covers a whole Apply, with its tags, names and covers. SongKong's lasting Undo is the closest;
  Codetta also keeps its Undo across restarts, for its last 1,000 changes. A sync to Plex gets its
  Undo in the next version.
- **Never deletes.** A removed file goes to a recovery folder or, if you choose, to the Recycle Bin.
  BeatNeat never empties either by itself. Codetta keeps deleted files for 30 days and then erases
  them. Lidarr and Roon can delete for good.
- **Original albums and exact editions.** Deep Research works out, song by song, the album a
  recording first came out on, and can prove the edition from barcodes, disc IDs and rip logs.
  Picard, beets and SongKong prefer kinds of release, earlier dates or countries; Codetta can prefer
  the original year of an album.
- **Measured, explained proposals.** Each field has its own confidence, and Review names the rule
  that decided. A monthly report measures how often confident proposals were right. Picard shows a
  similarity, and beets and Codetta a percentage; no measurement was found for them.
- **Rules and field policies.** Every rule is a setting with an example, and BeatNeat finds rules
  that contradict each other. Each field can be locked or filled only when empty. SongKong and bliss
  have options for matching; a check for contradictions was not found in their documentation.
- **Duplicates.** Copies need proof by sound, are ranked by measured quality, and albums stay whole.
  Playlists, ratings and plays move to the kept copy in Plex, JRiver and Kodi. Codetta, Helium Light
  and Lexicon come closest: they do this inside their own library, not in a media server.
- **Media servers.** For Plex, BeatNeat updates tags and posters by exact path and checks them,
  repairs artists and split albums, and keeps playlist places, ratings and plays when files move.
  JRiver and Kodi keep theirs too. Other tools mostly ask for a scan; the community plugin
  beets-plexsync makes Plex playlists, and Codetta keeps favourites the same in Navidrome.
- **Automation.** More than 600 operations through the command line, a local HTTP API and an MCP
  server, each write with a preview and a confirmation. Helium's MCP server and assistant are the
  closest. MBXHub does it for MusicBee, as an add-on.
- **Audio checks, repairs and trims.** BeatNeat can decode every file in full, and finds lossless
  files made from lossy ones. Repairs, and trims of silence and radio leftovers, are proven by
  decoding and have Undo. foobar2000 and beets check files, and Helium repairs MP3 and FLAC files.
  An Undo of such a repair was not found in their documentation.
- **Genres over time.** The Genre explorer shows how the library's genres rose, fell and connected,
  and what you own against what you play. Every part of a chart opens its songs. Helium's Insights
  (Premium) come closest; they show one genre or one year at a time.
- **Scale, spoken content and accessibility.** Measured on an invented library of 300,000 tracks.
  Comedy, sound bites and test tones have their own rules. Keyboard, screen-reader and contrast
  support is documented. Codetta measured 105,000 invented songs, and SongKong documents use at
  100,000.

## Where BeatNeat matches

BeatNeat does what the leading tools do here, with its own preview. There are 30 areas, all
available today.

| Area | In BeatNeat | Comparable tools |
|---|---|---|
| Formats | All common lossy and lossless formats, with Matroska and WebM | Picard, beets, Mp3tag, Kid3, SongKong, Jaikoz |
| Loudness | ReplayGain 2.0 and R128 tags, lossless MP3 and AAC gain, leveling | rsgain, foobar2000, beets, MediaMonkey, mp3rgain, Codetta (tags) |
| Lyrics | LRCLIB, plain or synced, and copies to and from `.lrc` and `.txt` files | beets, foobar2000, MusicBee, MediaMonkey, Codetta |
| Tempo and key | Measured on your computer, also overnight | beets, Helium, beaTunes, Mixed In Key, Lexicon |
| Mood and energy | Energy, feel and four moods, confirmed in a list or on a map | SongKong (mood), Mixed In Key (energy), Helium (Temperature) |
| Conversion | Eight formats, recipes, checked by decoding | foobar2000, dBpoweramp, beets, MediaMonkey, Helium |
| Companion files | Lyrics, pictures, scans, logs, cue sheets and playlists | Picard, beets, foobar2000, Helium, Codetta |
| Local playlist files | M3U and M3U8 files follow moves, removals and new artist spellings; a Plex playlist from such a file | beets (playlist plugin) |
| Genres | A genre tree, Discogs styles and Last.fm tags | beets (lastgenre), SongKong, Meta |
| Album completeness | Missing tracks, discs and albums | SongKong, Jaikoz, Yate, beets, Roon, Codetta |
| MusicBrainz round trip | Compares matched tracks again, on request, and opens the form for an unknown album | beets, Picard, SongKong, Codetta (compares by itself about once a month) |
| AcoustID contributions | Approved strong links | Picard, beets, Jaikoz, SongKong |
| Commercial recognition | A paid AudD recognition, off at first | OneTagger (Shazam); Picard and foobar2000 add-ons |
| Other media servers | Refreshes for Jellyfin, Emby and Navidrome, and a warning before history is lost | beets, Lidarr, Codetta |
| JRiver Media Center and Kodi | Both keep ratings, plays and playlists | beets (Kodi, a library update only) |
| A browser interface | Review, decisions and jobs, on this computer | SongKong, bliss, Lidarr, beets-flask, Tagr, wrtag |
| Plugins and own sources | Reviewed plugins in a sandbox that only propose | Picard, beets, foobar2000, Navidrome, Lidarr |
| Batch tag editing | Actions for any number of songs, and repair of garbled letters | Mp3tag, Picard, foobar2000, Kid3, puddletag, TagScanner, SongKong, Codetta |
| Custom tag fields | Custom text fields, and each song artist as its own value | Mp3tag, Picard, Helium |
| Tags from file and folder names | A preview that fills empty fields | Mp3tag, Picard, TagScanner, Helium Light, Codetta |
| Tag import | CSV by path or track ID | Mp3tag, Kid3 |
| Saved views | Saved Tracks views and CSV exports | MediaMonkey, MusicBee, foobar2000 |
| Listening statistics | Plex, JRiver and Kodi plays by genre and year | Helium (Premium), Codetta |
| Album at a time | Album mode in Review with one Undo | Picard, beets, Codetta |
| Rule-based playlists | Plex playlists from rules, also by tempo, key and mood; a random order that stays | MediaMonkey, MusicBee, foobar2000, Helium, JRiver, beets, Navidrome, Codetta |
| Artist pictures | Licensed photos for the folder, Plex, Kodi or Navidrome | SongKong, Emby, Jellyfin, Lidarr, Yate, MediaMonkey |
| Platforms | Windows by hand; Linux, macOS and Docker with automated checks | Picard, beets, Kid3, SongKong |
| Track lists and album details | Paste a track list, or copy an album's details to other songs | Mp3tag, Codetta |
| Artist names in your own alphabet | The MusicBrainz name in your language, for every song of an artist | Picard, beets, Codetta |
| Conductor, orchestra and soloists | From the approved recording's credits | Picard, SongKong |

## Where BeatNeat trails

There are 18 gaps. Two close in the next version, ten are [planned](#on-the-roadmap), two are partly
closed and four are not planned.

| Gap | Who does it | Status |
|---|---|---|
| An existing playlist put in order and saved as a file | Helium, foobar2000, MediaMonkey, JRiver, Codetta (by hand) | In the next version: the Playlists page. Today repeats can be removed from Plex playlists |
| Tone, rumble, quiet parts and a peak limit | dBpoweramp, foobar2000, Audacity | In the next version: the Sound workshop. Today BeatNeat trims silence and changes loudness |
| New music cleaned up, checked for copies, put in a playlist and moved to its place by itself | Parts of it: Codetta, SongKong, beets with beets-flask, bliss and MediaMonkey, as described [below](#new-music-by-itself) | Planned for 0.9.13: Inbox folders with a setting for every step. Today the inbox prepares new files on a schedule and changes none |
| Audiobooks and podcasts | Audiobookshelf, MediaMonkey, beets with beets-audible | Planned: a shelf in the Library first, a chapter editor later |
| Playlists and plays that follow moves in Jellyfin and Emby | Not found in any tool; Navidrome recognises moved files itself | Planned, for Jellyfin first. Today a preview warns before such a loss, and Full Auto leaves those songs for Review |
| Albums kept as one file, split by their cue sheet | Helium, Helium Light, Codetta | Planned for 0.9.13, with a preview and Undo |
| A browser view from a phone or another computer | Codetta, SongKong, Lidarr, Helium (Streamer), beets' web plugin | Planned: off by default, on the home network only |
| Booklet pages | Picard, Mp3tag, SongKong; Roon shows booklets | Planned |
| Patterns in Replace (regular expressions) | Mp3tag, Jaikoz, Codetta | Planned. Replace uses plain text today |
| A lyrics service at your own address | beets | Planned |
| Other languages | Mp3tag (34 on Windows), SongKong (20), Lexicon (14), Picard, Helium, Meta, Codetta (Spanish and Arabic) | Planned: German, French and Spanish first, each after native speakers have checked it |
| Signed installers and app stores | Picard, Mp3tag | Planned. Today the Windows installer is unsigned, with checksums and build records. See the draft [code signing policy](code-signing-policy.md) |
| Kodi updated after every change, without asking | beets (kodiupdate) | Partly closed: possible with each Apply on the checked Kodi 22 release candidate. On request stays the default |
| Rule-based playlists outside Plex | Navidrome, MediaMonkey, MusicBee, Codetta | Partly closed: a saved recipe writes an `.m3u` file for Navidrome. In the next version you can save any playlist as a file, or copy it to Kodi |
| Functions and conditions in naming patterns | Picard, beets, Mp3tag, SongKong, Codetta (more than 80) | Not planned. BeatNeat's patterns use fixed parts, with the year, genre, edition and more |
| Store catalogs (Tidal, Bandcamp) | SongKong and Jaikoz (Bandcamp), beets (Tidal), OneTagger, Lexicon, Mp3tag web sources | Not planned: their terms rule them out |
| Editing raw tag frames | Kid3, puddletag, Mp3tag | Not planned. Frames that BeatNeat doesn't manage stay as they are |
| Mobile apps | foobar2000, MediaMonkey, Kid3 | Not planned |

Playing music is not counted, because BeatNeat plays a song only to check it. Codetta, Roon,
MusicBee, MediaMonkey, foobar2000 and Helium are players too.

### New music by itself

What the other tools do when new music arrives, as their own pages describe it:

- **Codetta** matches new albums on MusicBrainz, and can file the sure ones by itself. An album you
  already have waits for your choice, even with automatic filing on.
- **SongKong** fixes new folders with your settings while its task runs, and can rename and move them. It
  doesn't react to single files put into the watched folder. It finds copies by their sound, in a task of
  its own.
- **beets** tags new music, and copies or moves it. beets-flask watches inbox folders and imports the good
  matches. beets finds copies by their names, not by their sound. A setting can skip them, keep both, or
  take the one with the higher bitrate.
- **bliss** applies your rules for covers, genres and file names to new files. It finds copies by their
  sound, and you remove one with a click.
- **MediaMonkey** adds new files from watched folders. Its paid Gold edition can also rename and move them
  by your rules. Its page says that this has no Undo.
- **Helium** adds new and changed files to its library. Its announcement names no other step.

None of these pages describes a step that puts each new song into a playlist you choose. beets can fill
playlist files from rules after its library has changed.

## On the roadmap

This section follows the [roadmap in project status](project-status.md#the-roadmap-at-a-glance) as of
31 December 2026. Nothing here is released, nothing has a date, and the order can change.

**In this order**

1. **0.9.11, in its last tests:** the Playlists page, the Sound workshop, safety choices, a Tools page
   in six groups, names as you type, and Undo for a sync to Plex.
2. **0.9.12:** copies of a playlist for JRiver, copies that renew themselves at night, chapter marks
   that move with the music when silence is cut, and clearer reasons when an Undo can't go on.
3. **0.9.13:** Inbox folders, any songs added to a playlist, albums in one file split by their cue
   sheet, a music folder that has moved, and why a player shows one album twice. BeatNeat will check
   Inbox folders at an interval you set, and process each new song as far as it safely can. Copies,
   playlist, loudness, naming and moving are settings. The rest waits in Review. Off at first.
4. **Audiobooks and podcasts:** a shelf in the Library first, then a chapter editor.
5. **Jellyfin, then Emby:** playlists and plays that follow moves. In Navidrome, the plays of a removed
   duplicate go to the copy that stays.
6. **Discogs, ratings and plays:** an album from a Discogs link, star ratings between Plex and your
   files, and plays from Last.fm and ListenBrainz.
7. **Similar songs:** playlists of songs that sound alike.

**Approved, with no place in the order yet**

- Booklet pages from the Cover Art Archive.
- Patterns in the tag editor's Replace, with the same exact preview.
- Your own address for the lyrics service.
- Review in a browser from another device at home, off by default.
- German, French and Spanish, after native speakers have checked them.
- A signed Windows installer.

A new source or a new kind of write starts off. Each new kind of write has a preview, a backup and
Undo.

## Not planned

These features conflict with a safety rule or a deliberate limit. Project status lists the rules under
[Deferred or prohibited without redesign](project-status.md#deferred-or-prohibited-without-redesign).

| Feature | Who has it | Why not |
|---|---|---|
| Automatic deletion of duplicates, or links in place of copies | dupeGuru, Duplicate Cleaner, Czkawka | A removal stays confirmed and recoverable. Links would break Plex's playlists and plays. |
| Sending whole songs for recognition | none of the main tools | Only a short excerpt may be sent, if you allow it. |
| Scripts in naming patterns and actions | Picard, Mp3tag, beets, Codetta | A pattern of fixed parts can be checked completely before a write. |
| Tags that change again by themselves | Lidarr, bliss | A written file is not changed again without you. The comparison with MusicBrainz runs on request. |
| Writing Plex's database | none | BeatNeat uses only the services that Plex, JRiver and Kodi offer. |
| Spotify's data | beets, OneTagger, Lexicon | Spotify closed the needed parts to new programs. |
| Downloading music | Lidarr, Codetta (through slskd), Synthseek | Out of scope. |
| CD ripping | dBpoweramp, CUETools, Helium | Out of scope. Disc IDs from rip logs are used as evidence. |
| Cloud accounts, remote control, telemetry | Lexicon, SongKong | Prohibited. The one exception planned is Review from another device at home. |

## Versions checked

Read from each tool's own site, release list or changelog. **Checked** is the date of the last look.

| Tool | Version (date) | Checked | Note |
|---|---|---|---|
| BeatNeat | 0.9.10 (2026-12-31) | – | 0.9.11 is in its last tests |
| MusicBrainz Picard | 3.0.6 (2026-12-01) | 31 December | 31 plugins in the registry |
| beets | 2.15.0 (2026-12-06) | 31 December | Free, open source |
| Mp3tag | Windows 3.37.2 (2026-12-21); Mac 1.15.3 (2026-12-21) | 31 December | The Mac version is paid |
| SongKong | 12.11.1 (2026-12-07) | 31 December | £35, £50 or £99 once; Lite is free |
| Helium | 18, updated on 2026-12-25; Helium Light 1.0.1 (2026-12-17), updated on 2026-12-25 | 31 December | Version numbers of the updates are not stated |
| foobar2000 | 2.26.6 (2026-12-31) | 31 December | Freeware |
| Codetta | 0.25.6 (2026-12-29) | 31 December | First release on 18 November 2026; its desktop program is not released yet |
| wrtag | 0.34.0 (2026-08-26) | 31 December | – |
| bliss | not stated on its site | 31 December | Home page read |
| Jaikoz | 12.7 (2026-12-02) | 31 December | – |
| puddletag | 3.0.0 (2026-12-24) | 31 December | Uses Qt 6 |
| OneTagger | 1.7.0 (2023-08-03) | 31 December | – |
| MusicBee | 3.7.9849 (2026-12-19) | 31 December, downloads page only | What changed was not found |
| MediaMonkey | 2024 | 31 December | 2027 is in public testing |
| Roon | 2.76.1 build 1736 (2026-12-18) | 31 December | – |
| JRiver Media Center | MC 36: Windows 36.0.65, macOS 36.0.54 | 31 December | No dates are published |
| Plex Media Server | 1.43.6.11212 (2026-12-01) | 31 December | – |
| Plexamp | 5.0.2 (2026-12-25) | 31 December | 5.1 is in public testing |
| Jellyfin | 12.4 (2026-10-26) | 31 December | – |
| Emby | 4.10.3.0 (2026-12-04) | 31 December | Test version 4.11.0.28 (2026-12-23) |
| Navidrome | 0.66.0 (2026-12-22) | 31 December | – |
| Lidarr | 3.1.6.5079 (2026-10-26) | 31 December | Pre-release 4.0.0.5292 (2026-12-09) |
| Kodi | 21.3 (2025-10-31) | 31 December | 22 release candidate 2 (2026-11-10) |
| Lexicon | 1.12.12 (2026-12-21) | 31 December | – |
| Mixed In Key | 12 | 31 December | One-time purchase |
| dBpoweramp | R2026-12-28 | 31 December | 21-day trial; the price is not stated on the pages read |
| Audacity | 4.0.2 (2026-11-02) | 31 December | Free, open source |
| Audiobookshelf | 3.0.1 (2026-12-22) | 31 December | Free, open source |
| m4b-tool | 0.5.2 (2025-02-13) | 31 December | Free, open source |
| mp3rgain | 3.20.3 (2026-12-30) | 31 December | 12 languages |
| Tagr | 1.23.1 (2026-12-27) | 31 December | – |
| beets-flask | 2.0.0 (2026-11-15) | 31 December | – |
| rsgain, Chromaprint | 3.8 (2026-09-02); 1.6.2 (2026-10-15) | 31 December | – |
| dupeGuru, Czkawka | 4.3.1 (2022-07-09); 12.0.2 (2026-09-09) | 31 December | – |
| Music Center | 1.5 (2026-12-12) | 31 December | – |
| OpenTagger | 0.1.0 (2026-12-28) | 31 December | First release; its author says that it needs tests on more libraries |
| Graffiti Tagger | 0.3.0 (2026-12-17) | 31 December | – |
| Kid3 | 3.10.2 (2026-10-08) | 31 December | – |
| TagScanner | 6.1.21 (2026-05-20) | 31 December | – |
| Yate, Meta | 10.2; 2.7 (2026-12-05) | 31 December | Yate's date is not stated |
| Spectro | 1.8.0 (December 2026) | 31 December | – |
| beaTunes, Audirvana | 6.0.3 (2026-11-03); Studio 3.4.4 (2026-12-04) | 6 December | Older date kept |

**Not checked:** TuneUp's site did not answer on 24 December. Synthseek, Plex Linter, Duplicate
Cleaner, CUETools and Fakin' The Funk keep what was found in November.

## Sources

Read on 31 December 2026:

- **Picard:** [releases](https://github.com/metabrainz/picard/releases); [plugin registry](https://raw.githubusercontent.com/metabrainz/picard-plugins-registry/main/plugins.toml)
- **beets:** [changelog](https://beets.readthedocs.io/en/latest/changelog.html); [plugins, with the community's](https://beets.readthedocs.io/en/stable/plugins/index.html); [smart playlists](https://beets.readthedocs.io/en/stable/plugins/smartplaylist.html); [import](https://beets.readthedocs.io/en/stable/reference/cli.html) and its [settings](https://beets.readthedocs.io/en/stable/reference/config.html); [beets-audible](https://github.com/Neurrone/beets-audible)
- **Mp3tag:** [Windows changelog](https://www.mp3tag.de/en/changelog.html); [Mac changelog](https://mp3tag.app/changelog); [File menu](https://docs.mp3tag.de/menus/file/); [playlist options](https://docs.mp3tag.de/customization/options/playlist/)
- **SongKong and Jaikoz:** [news](https://www.jthink.net/songkong/en/news.jsp); [editions and prices](https://www.jthink.net/songkong/en/buy.jsp); [functions](https://www.jthink.net/songkong/en/features.jsp); [watched folder](https://www.jthink.net/songkong/watchfolder.jsp) and its [tutorial](https://community.jthink.net/t/tutorial-monitor-folder/11700); [Jaikoz](https://www.jthink.net/jaikoz/)
- **Helium:** [features and price](https://www.imploded.com/helium/features); [Helium Light](https://www.imploded.com/helium-light); [updates of 25 December](https://implodedsoftware.wordpress.com/2026/12/25/final-releases-for-2026/); [playlists](https://imploded.freshdesk.com/support/solutions/articles/9000158715-playlists-view)
- **foobar2000:** [home page](https://www.foobar2000.org/); [changelog](https://www.foobar2000.org/changelog); [older changes](https://www.foobar2000.org/changelog-old)
- **Codetta:** [features](https://github.com/gavndev/codetta/blob/main/docs/features.md); [changelog](https://github.com/gavndev/codetta/blob/main/CHANGELOG.md); [media servers](https://github.com/gavndev/codetta/blob/main/docs/media-servers.md); [desktop program](https://github.com/gavndev/codetta/blob/main/docs/desktop.md)
- **Other taggers:** [wrtag](https://github.com/sentriz/wrtag/releases); [bliss](https://www.blisshq.com/) and its [duplicates](https://www.blisshq.com/duplicate-mp3-remover.html); [puddletag](https://github.com/puddletag/puddletag/releases); [OneTagger](https://github.com/Marekkon5/onetagger/releases); [Tagr](https://github.com/suitux/tagr/releases); [beets-flask](https://github.com/metasauce/beets-flask/releases) and its [inboxes](https://beets-flask.readthedocs.io/en/latest/configuration.html); [Music Center](https://github.com/MysticFist-Tools/music-center); [OpenTagger](https://github.com/merzano369/OpenTagger); [Graffiti Tagger](https://github.com/graffiti-tagger/graffiti/releases); [Kid3](https://kid3.kde.org); [TagScanner](https://www.xdlab.ru/en/); [Yate](https://2manyrobots.com/Updates/YateMain/YateRelNotes.html); [Meta](https://www.nightbirdsevolve.com/meta/releasenotes)
- **Players:** [MusicBee downloads](https://getmusicbee.com/downloads/); [MediaMonkey](https://www.mediamonkey.com/) with its [test forum](https://www.mediamonkey.com/forum/viewforum.php?f=30) and help on [playlists](https://www.mediamonkey.com/wiki/WebHelp:Using_Playlists/5.0), [AutoPlaylists](https://www.mediamonkey.com/wiki/WebHelp:Using_AutoPlaylists/5.0), [export](https://www.mediamonkey.com/wiki/WebHelp:Exporting_Playlists/5.0), [watched folders](https://www.mediamonkey.com/wiki/WebHelp:Adding_Existing_Files_to_the_Library) and [Auto-Organize](https://www.mediamonkey.com/wiki/WebHelp:Changing_Filenames/5.0); [Roon 2.76](https://community.roonlabs.com/t/328673) and [2.76.1](https://community.roonlabs.com/t/328841); JRiver's [downloads](https://www.jriver.com/download.html), [playlists](https://wiki.jriver.com/index.php/Playlists) and [export](https://wiki.jriver.com/index.php/Export_Playlists)
- **Media servers:** [Plex](https://forums.plex.tv/t/plex-media-server/30447.rss); [Plexamp](https://forums.plex.tv/t/plexamp-release-notes/221280.rss); [Jellyfin](https://github.com/jellyfin/jellyfin/releases); [Emby](https://github.com/MediaBrowser/Emby.Releases/releases); Navidrome's [release notes](https://github.com/navidrome/navidrome/releases/tag/v0.66.0) and [smart playlists](https://www.navidrome.org/docs/usage/features/smart-playlists/); [Lidarr](https://github.com/Lidarr/Lidarr/releases); [Kodi](https://github.com/xbmc/xbmc/releases)
- **Sound tools:** dBpoweramp's [home page](https://dbpoweramp.com/), [versions](https://versions.dbpoweramp.com/?appid=2) and [effects](https://doc.dbpoweramp.com/dmc/en/dsp.htm); Audacity's [home page](https://www.audacityteam.org/), [macros](https://manual.audacityteam.org/man/macros.html) and [effects](https://manual.audacityteam.org/man/index_of_effects_generators_and_analyzers.html); [mp3rgain](https://github.com/M-Igashi/mp3rgain/releases); [rsgain](https://github.com/complexlogic/rsgain/releases); [Chromaprint](https://github.com/acoustid/chromaprint/releases); [Spectro](https://getspectro.app/changelog)
- **Audiobooks:** [Audiobookshelf](https://github.com/audiobookshelf/audiobookshelf); [m4b-tool](https://github.com/sandreas/m4b-tool)
- **DJ tools and duplicate finders:** [Lexicon](https://discuss.lexicondj.com/t/lexicon-changelog/64.rss); [Mixed In Key](https://mixedinkey.com/learn-more/); [dupeGuru](https://github.com/arsenetar/dupeguru/releases); [Czkawka](https://github.com/qarmin/czkawka/releases)
- **Services:** [AcoustID web service](https://acoustid.org/webservice); [MusicBrainz's limits](https://blog.metabrainz.org/2026/12/29/overloaded-apis-503-responses-and-the-global-rate-limit/); [MetaBrainz blog](https://blog.metabrainz.org/)

Read on 24 December 2026:

- **Picard:** documentation source for [tags from file names](https://github.com/metabrainz/picard-docs/blob/master/usage/tags_from_file_names.rst), [translated artist names](https://github.com/metabrainz/picard-docs/blob/master/config/options_metadata.rst) and [tag mapping](https://github.com/metabrainz/picard-docs/blob/master/appendices/tag_mapping.rst)
- **beets:** [duplicates](https://beets.readthedocs.io/en/stable/plugins/duplicates.html); [fromfilename](https://beets.readthedocs.io/en/stable/plugins/fromfilename.html); [configuration](https://beets.readthedocs.io/en/stable/reference/config.html)
- **Mp3tag:** [Edit menu](https://docs.mp3tag.de/menus/edit/)
- **SongKong:** [Undo](https://www.jthink.net/songkong/en/undo.jsp); [duplicates](https://www.jthink.net/songkong/en/duplicates.jsp); [reports](https://www.jthink.net/songkong/en/reporting.jsp); [web interface](https://www.jthink.net/songkong/en/remote.jsp); [classical](https://www.jthink.net/songkong/en/classical.jsp)
- **Helium:** help on [duplicates](https://imploded.freshdesk.com/support/solutions/articles/9000132770-finding-duplicate-files), [duplicates in Light](https://imploded.freshdesk.com/support/solutions/articles/9000305052-find-duplicates) and the [tag editor](https://imploded.freshdesk.com/support/solutions/articles/9000158669-tag-editor)
- **Others:** [wrtag's documentation](https://github.com/sentriz/wrtag); [MBXHub](https://mbxhub.com/downloads/examples/mcp.html); [how Plex matches music](https://support.plex.tv/articles/200265296-adding-music-media-from-folders/)

Read on 6 or 16 December 2026:

- [Audirvana](https://community.audirvana.com/c/audirvana-news/release-notes/25); [beaTunes](https://www.beatunes.com/en/index.html)
- [MediaMonkey: editing tracks](https://www.mediamonkey.com/wiki/WebHelp:Editing_Track_Properties/5.0); [Navidrome: moved files](https://www.navidrome.org/docs/usage/configuration/persistent-ids/); [beets: kodiupdate](https://beets.readthedocs.io/en/stable/plugins/kodiupdate.html); [Helium: genres by year](https://imploded.freshdesk.com/support/solutions/articles/9000275507-genre-relations)
- [SongKong: mood and tempo](https://jthink.net/songkong/en/bpm.jsp); [Synthseek](https://github.com/arukaraz/synthseek); [Plex Linter](https://github.com/karloskalcium/plex_linter)

## Related documentation

- [Documentation index](README.md)
- [Project status and roadmap](project-status.md)
- [User guide](user-guide.md)
- [Data safety](data-safety.md)
- [Plugins](plugins.md)
