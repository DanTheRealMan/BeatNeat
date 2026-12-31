# Competitor parity

This page compares BeatNeat with the music-library tools people use beside it or instead of it:
taggers such as MusicBrainz Picard, beets and Mp3tag, players with library tools such as foobar2000,
MediaMonkey and MusicBee, commercial fixers such as SongKong and Helium, and the media servers, DJ
analysers, duplicate finders and quality tools around them.

BeatNeat finds out what each song is, shows every change before it writes, and keeps a verified
backup, so that a change can be undone. It would rather leave a song alone than guess.

> [!NOTE]
> This is a snapshot from 24 December 2026. BeatNeat's own entries describe 0.9.10.
> [Versions checked](#versions-checked) gives the date for each other tool.

The comparison was first made on 21 November 2026. This time the releases and main pages of every
tool in the feature table were read again, then those of the tools most like BeatNeat. A mark that is
not named under [Corrections](#corrections-in-this-refresh) keeps its earlier source. Claims about
other tools come from their own pages, listed under [Sources](#sources-for-the-refresh).

## Contents

- [What changed since 16 December](#what-changed-since-16-december)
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

## What changed since 16 December

| | 16 December | 24 December |
|---|:-:|:-:|
| Leads | 11 | 11 |
| Matching areas | 27 | 30 |
| Gaps | 12 | 14 |

- **Leads:** the same 11. Two grew: audio verification can now trim songs (0.9.1) and find files
  that changed by themselves (0.9.3). For duplicates and Undo, Codetta has come closer.
- **Matching areas:** three joined, all from 0.9.6 and 0.9.8: track lists and copied album details,
  artist names in your own alphabet, and conductor, orchestra and soloists.
- **Gaps:** two joined and none closed. Splitting an album kept as one file is new here: Codetta and
  Helium do it, BeatNeat plans to. Functions in naming patterns were listed only under
  [Not planned](#not-planned) before, but other tools do more there, so they count as a gap.
- **Feature table:** of its 77 rows, BeatNeat has a full mark in 65, a partial mark in 9 and none in
  3. In 14 of the 65 no compared tool has a full mark. In 10 rows a compared tool has a full
  mark where BeatNeat has not. On 16 December it was 63, 9 and 2 of 74 rows; the three new rows are
  the cue sheets, the price and the source code.

**BeatNeat, version by version**

- **0.9.1:** trims silence, and pieces of other songs on radio recordings, without encoding an MP3
  again. Repairs survive an interruption at any moment.
- **0.9.2:** the year, genre, first letter, track and disc in file and folder names. Scans, logs,
  cue sheets and playlists move along with their album.
- **0.9.3:** a new Plex playlist from an M3U file, and a check for files that changed by themselves.
- **0.9.4:** missing disc titles and sort names, repair of garbled letters, and lyrics copied to and
  from `.lrc` and `.txt` files.
- **0.9.5:** each song artist saved as a separate value, off at first.
- **0.9.6:** the whole library renamed from one preview, with Undo by album, and missing conductors.
- **0.9.7:** the reason when Plex wasn't updated for a song, and what to do about it.
- **0.9.8:** orchestra and soloists, artist names in your own alphabet, pasted track lists and copied
  album details.
- **0.9.9:** one list of tools and a new page for each, which shows every change before one
  confirmation and names the files it couldn't read. Artist names updates local and Kodi playlists,
  and a FLAC made from a lossy file no longer counts as lossless in Duplicates.
- **0.9.10** adds selection across Library pages, comparison with Plex in parts and Undo
  for a whole Apply with either backup setting.

## What BeatNeat does

The status labels say what is built today; planned functions are never shown as operational.

| Status | Meaning |
|---|---|
| Implemented | Available and covered by tests. |
| Implemented safely / transactionally | Available, with a verified backup, recovery and Undo where files change. |
| Implemented, opt-in | Available, off by default. |
| Planned | On the [roadmap](#on-the-roadmap), with no date; not released. |
| Prohibited | Deliberately never done. |

**Library, formats and platforms**

| Capability | Status | Notes |
|---|---|---|
| Folders and selected files | Implemented | The list of files is fixed when a scan starts. Hidden folders can be scanned, off by default. |
| A searchable library | Implemented | Paging, filters, sorting, saved views, custom text fields and CSV exports that pause and continue. Lists remember their columns. Plex ratings, plays and playlists are not columns yet. |
| Library and Albums views | Implemented | Counted views such as Needs attention and No cover, filter chips, covers, album cards and keyboard shortcuts. |
| Formats | Implemented | Verified tag and cover writes for MP3 and MP2, M4A and audio-only MP4, FLAC, Ogg Vorbis, Opus, Monkey's Audio, WavPack, Musepack, AIFF, DSF, DSDIFF, WAV, WMA, and Matroska and WebM audio. Raw AAC and SHN are not tagged; SHN converts to FLAC. |
| Platforms | Implemented; Linux and macOS with automated checks only | Windows is tested by hand. A Docker image without a window runs on x86-64 Linux. GitHub builds the unsigned Windows installer, with a build record for each file. [Platform support and limits](automation.md#platform-support-and-limits) |
| Guided installer | Implemented | A setup with pictures or in the terminal, which can also get FFmpeg and Chromaprint and connect a free AcoustID account. |
| Updates | Implemented | The program tells you about a new version and never installs it by itself. |
| Scale | Implemented | Measured on an invented library of 300,000 tracks. |
| Analytics | Implemented | Charts that open exactly the tracks they count. The Genre explorer shows genres over time, how they connect, and what you own against what you play. |

**Identification and research**

| Capability | Status | Notes |
|---|---|---|
| Identification by sound | Implemented | Chromaprint, AcoustID and MusicBrainz, or your own MusicBrainz mirror. Lookups use your own AcoustID key, which a link in the browser can fetch. |
| Original-album research | Implemented | Deep Research follows a recording through MusicBrainz, Wikidata, Apple and optional Discogs catalogs to the album it first came out on. What can't be proven stays open. |
| Exact source edition | Implemented, opt-in | Barcodes, catalog numbers, release IDs, disc IDs (also from cue sheets and rip logs) and Discogs links prove the edition. |
| MusicBrainz round trip | Implemented | On request, matched tracks are compared with MusicBrainz's current data. Missing albums of an artist can be listed, and an unknown album opens MusicBrainz's form with its fields filled in. |
| Contributing to AcoustID | Implemented, opt-in | Approved, strong links only, with a preview of exactly what is sent. |
| Measured confidence | Implemented | Song, album and date have their own confidence, checked against a threshold you set. A monthly report shows how often confident proposals were right. |
| Further evidence | Implemented, opt-in | Wikidata, Last.fm tags, a paid AudD recognition of one short excerpt, speech recognition on your own computer, and AI research and cover reading that count as evidence only. |

**Review, rules and automation**

| Capability | Status | Notes |
|---|---|---|
| Review | Implemented | Keep, Now and Proposed side by side for each field, down to capitals and look-alike characters. A song can be approved as it is, alone or many at once. |
| Review in a browser | Implemented, opt-in | On this computer only. Applying from the browser has its own setting and is confirmed in BeatNeat. |
| Rules and field policies | Implemented | Each rule for albums, releases and credits is a setting with an example. Each field can be locked, filled only when empty, or changed only on strong evidence. |
| Tag editor and imports | Implemented, opt-in | Set, clear, replace, split, join and change case for many songs, tags from file names, and CSV import. Each batch has one Undo. |
| Track lists and album details | Implemented (0.9.8) | For an album no database knows, paste a track list or copy the details from one song to others. |
| Artist names in your own alphabet | Implemented, opt-in (0.9.8) | The artist's main MusicBrainz name in your language, for every song of that artist. Your own spellings come first. |
| Naming patterns | Implemented | Keep-current, six Windows-safe naming presets, three more ready-made patterns and your own pattern of fixed parts, such as the year, genre, edition and disc. No functions. |
| Rename the whole library | Implemented (0.9.6) | One preview for every saved folder, one confirmation, and Undo by album. |
| Companion files | Implemented transactionally | Lyrics, pictures, scans, logs, cue sheets and playlists follow their song or album. Local M3U and M3U8 files are updated, with Undo. |
| Unattended processing | Implemented, opt-in | Full Auto writes only what the evidence proves and leaves the rest for Review. An inbox scans chosen folders on a schedule. |
| History and Undo | Implemented | Activity shows what each write replaced and can undo a song, an album or a batch, also after a restart. Since 0.9.9 it also lists changes in Kodi, JRiver and Plex playlists. |
| Tools | Implemented; one list and new pages in 0.9.9 | Each tool checks, shows every change and asks once. It names the files it couldn't read, and says all is right only when it read everything. |
| Automation and AI | Implemented | A command line, a local HTTP API and an MCP server share 616 operations, with a preview and a confirmation for each write. A connected AI app may only look and prepare changes until you allow more. |
| Assistant in the app | Implemented, opt-in | Answers questions about the library with the model you choose, and prepares changes that only the window can confirm. |
| Plugins | Implemented, opt-in | Reviewed plugins run in a sandbox and propose into Review. They never write. See [Plugins](plugins.md). |

**Covers, lyrics, loudness and tags**

| Capability | Status | Notes |
|---|---|---|
| Finding covers | Implemented safely | Cover Art Archive, Apple, Deezer, linked Discogs, local folders and optional Plex, fanart.tv, TheAudioDB, Last.fm and Brave Image Search, with size and agreement checks. |
| Writing covers | Implemented transactionally | Into the song and as a folder picture. A larger cover is kept. |
| Artist pictures | Implemented | Photos with source, licence and credit, for the artist's folder, Kodi, Navidrome or the Plex poster. |
| Lyrics | Implemented, opt-in | LRCLIB lyrics for a song, an album or the library, and copies to and from `.lrc` and `.txt` files. |
| Loudness | Implemented, opt-in | ReplayGain 2.0 and R128 tags, lossless gain for MP3 and AAC, or new encoding, at -18, -14, -16 or -23 LUFS. |
| Tempo, key and mood | Implemented, opt-in | Measured on your own computer, also overnight. A result that isn't sure is shown as unknown. |
| Genres | Implemented | Several genres for each song, a genre tree from MusicBrainz, and Discogs and Last.fm as evidence. |
| Classical music | Implemented, opt-in | Work and movement, conductor (0.9.6), orchestra and soloists with their instrument (0.9.8). Which players show them is not checked yet. |

**Audio, duplicates and media servers**

| Capability | Status | Notes |
|---|---|---|
| Audio checks | Implemented | A full decode finds damage and MP3s that play with glitches. An origin check finds lossless files made from lossy ones, with a spectrogram. A comparison finds files that changed by themselves (0.9.3). |
| Repairs | Implemented transactionally | Broken frames, wrong durations, stray bytes and wrong headers, each proven by decoding, with Undo. |
| Trimming | Implemented transactionally (0.9.1) | Long silence, and pieces of the previous or next song. You see and hear each cut. An MP3 is never encoded again. |
| Conversion | Implemented transactionally | FLAC, ALAC, WAV, AIFF, MP3, AAC, Opus and Ogg Vorbis, each result checked by decoding. |
| Duplicates | Implemented safely | Copies are matched by sound and ranked by measured quality; albums stay whole. Playlists, ratings and plays move to the kept copy in Plex, JRiver and Kodi. In 0.9.9 a lossless copy never goes for a lossy one without your choice. |
| Missing songs and albums | Implemented | Missing tracks and discs of an edition, and missing albums of an artist. Read-only. |
| Plex | Implemented, opt-in | Tags and posters by exact path, with a check. Repairs and merges of artists and split albums. Playlists from rules or an M3U file, and playlist places, ratings and plays that follow a moved file. Never writes Plex's database. |
| Jellyfin, Emby and Navidrome | Implemented, opt-in; more planned | A refresh after each write. Navidrome reads new tags before a song moves, which helps it keep plays and ratings. For Jellyfin and Emby a preview warns before a change could cost playlist places, plays or favourites. |
| JRiver Media Center and Kodi | Implemented, opt-in | Ratings, plays and playlists follow a rename, a move and a removed duplicate, with Undo. Changes are sent on request by default. |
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

Helium's column covers two programs, Helium 18 and the new Helium Light. A mark is partial where
only one of them has the feature. In BeatNeat's column, "planned" says what is on the roadmap; the
mark stands for what works today.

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
| Watch folders, automatic import | ✓ | ✗ | ✓ | ✗ | ✓ | ✓ | ◐ |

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
- **Media servers:** BeatNeat's mark for Jellyfin, Emby and Navidrome is partial, because playlists
  and plays don't follow moves there yet. Navidrome itself recognises a moved file, but its
  documentation says that this can fail when the tags change in the same step.
- **JRiver and Kodi:** partial, because changes are sent on request by default and only checked
  builds get them with each Apply. beets' kodiupdate plugin only asks Kodi to update its library.
- **Browser:** partial, because Review in a browser answers this computer only. SongKong's web
  interface has the same functions as its window.
- **Plugins and own sources:** partial, because BeatNeat's plugins must be reviewed and can only
  propose.
- **Watched folders:** BeatNeat's inbox looks on a schedule, and writes only after an approval or
  through Full Auto's rules.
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

## Other tools at a glance

Tools outside the feature table that overlap with part of BeatNeat.

| Tool | What it is | Notes |
|---|---|---|
| Codetta | Free web app for a home server that cleans up a library and plays it | New since 18 November 2026. Edits tags, matches on MusicBrainz, names files with more than 80 functions, splits albums with a cue sheet and works on a phone. When a better copy replaces an album, favourites, ratings, plays and playlists in Codetta's own player move to it. Plex gets a scan request only. |
| wrtag | Free command-line tagger with a web page | Matches albums on MusicBrainz by tags and file names, and files them. Identification by sound was not found in its documentation. Its sync command retags without asking, and its documentation warns about that. |
| bliss | Commercial library organizer with a web page | Keeps applying your rules for covers, genres and file names as music arrives. |
| JRiver Media Center | Player and library manager for Windows, macOS and Linux | BeatNeat tells it where a file went, so an entry keeps its history. |
| Kodi | Free media center | Its scanner gives a moved file a new song with no history. BeatNeat carries the history across. Kodi 22 is still a release candidate. |
| Jellyfin, Emby and Navidrome | Media servers that BeatNeat refreshes after a write | No tool was found that carries plays across moves in Jellyfin or Emby. |
| Lidarr | Watches artists, downloads their releases and retags them | Downloading is out of scope here. BeatNeat warns when Lidarr can retag the same files. |
| Plex and Plexamp | The media server and its music player | Plex matches albums by the tags inside the files, helped by a fingerprint of the sound. BeatNeat fixes the files that Plex reads. |
| Roon | Music player and library manager | 2.76 shows booklets from Qobuz and your own PDF files. Roon can delete files for good. |
| MediaMonkey | Windows and Android player and library manager | Playlists from rules and an Android app. The 2027 beta adds a Duplicate Manager. Its help says that tag changes can't be undone. |
| MusicBee | Windows player and library manager | Playlists from rules, custom tags and lyrics. MBXHub, an add-on by someone else, lets AI apps control it. |
| Kid3 | Tag editor for desktop systems and Android | Matroska and WebM tags, and editing of raw tag frames. |
| puddletag | Free tag editor for Linux, similar to Mp3tag | 3.0.0 came out on 24 December 2026, on Qt 6. It drops the duplicate finder. |
| TagScanner | Windows tag editor and renamer | Tags from file and folder names, playlists, and export to HTML, XML or CSV. |
| Jaikoz | JThink's tagger, sister to SongKong | Regular expressions in Find and Replace, and a Bandcamp matcher. |
| Yate and Meta | macOS taggers | Yate shows a preview of renames; Meta has a genre editor. |
| OneTagger | Free tagger for DJs | Beatport, Traxsource, Bandcamp and Spotify sources and Shazam. No release since 2023. |
| Mixed In Key, beaTunes and Lexicon | DJ analysers and a DJ library manager | Key, tempo and energy, cue points and playlists. Lexicon supports 14 languages. |
| Music Center and Graffiti Tagger | Two small free library cleaners, both with few users so far | Music Center (Windows) identifies songs by sound, previews changes, has Undo and speaks three languages. Graffiti Tagger is a web app that puts extra copies in a holding folder. |

## Where BeatNeat leads

Each lead names the closest competitor, so the claim can be checked. There are 11 leads, the same
as on 16 December.

- **Write safety and Undo.** Before each write BeatNeat checks the file again and verifies a backup.
  It never overwrites another file, checks the result, and can undo it after a restart. This covers
  tags, names, covers, playlists, conversions, repairs and trims. SongKong's lasting Undo is the
  closest; Codetta also keeps its Undo across restarts, for its last 1,000 changes.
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
- **Automation.** 616 operations through the command line, a local HTTP API and an MCP server, each
  write with a preview and a confirmation. Helium's MCP server and assistant are the closest.
  MBXHub does it for MusicBee, as an add-on.
- **Audio checks, repairs and trims.** BeatNeat decodes every file in full and finds lossless files
  made from lossy ones. Repairs, and trims of silence and radio leftovers (0.9.1), are proven by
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

BeatNeat does what the leading tools do here, with its own preview, backup and Undo. There are 30
areas; the last three are new since 16 December.

| Area | In BeatNeat | Comparable tools |
|---|---|---|
| Formats | All common lossy and lossless formats, with Matroska and WebM | Picard, beets, Mp3tag, Kid3, SongKong, Jaikoz |
| Loudness | ReplayGain 2.0 and R128 tags, lossless MP3 and AAC gain, leveling | rsgain, foobar2000, beets, MediaMonkey, mp3rgain |
| Lyrics | LRCLIB, plain or synced, and copies to and from `.lrc` and `.txt` files (0.9.4) | beets, foobar2000, MusicBee, MediaMonkey, Codetta |
| Tempo and key | Measured on your computer, also overnight | beets, Helium, beaTunes, Mixed In Key, Lexicon |
| Mood and energy | Energy, feel and four moods, confirmed in the Mood tool | SongKong (mood), Mixed In Key, Helium (Temperature) |
| Conversion | Eight formats, checked by decoding | foobar2000, dBpoweramp, beets, MediaMonkey, Helium |
| Companion files | Lyrics and pictures, and since 0.9.2 scans, logs, cue sheets and playlists | Picard, beets, foobar2000, Helium, Codetta |
| Local playlist files | M3U and M3U8 files follow moves and removals; a Plex playlist from such a file (0.9.3); artist spellings update them too (0.9.9) | beets (playlist plugin) |
| Genres | A genre tree, Discogs styles and Last.fm tags | beets (lastgenre), SongKong, Meta |
| Album completeness | Missing tracks, discs and albums | SongKong, Jaikoz, Yate, beets, Roon, Codetta |
| MusicBrainz round trip | Compares matched tracks again, on request, and opens the form for an unknown album | beets, Picard, SongKong, Codetta (compares by itself about once a month) |
| AcoustID contributions | Approved strong links | Picard, beets, Jaikoz, SongKong |
| Commercial recognition | A paid AudD recognition, off at first | OneTagger (Shazam); Picard and foobar2000 add-ons |
| Other media servers | Refreshes for Jellyfin, Emby and Navidrome, and a warning before history is lost | beets, Lidarr, Codetta |
| JRiver Media Center and Kodi | Both keep ratings, plays and playlists | beets (Kodi, a library update only) |
| A browser interface | Review, decisions and jobs, on this computer | SongKong, bliss, Lidarr, beets-flask, Tagr, wrtag |
| Plugins and own sources | Reviewed plugins in a sandbox that only propose | Picard, beets, foobar2000, Navidrome, Lidarr |
| Batch tag editing | Actions for any number of songs, and repair of garbled letters (0.9.4) | Mp3tag, Picard, foobar2000, Kid3, puddletag, TagScanner, SongKong, Codetta |
| Custom tag fields | Custom text fields, and each song artist as its own value (0.9.5) | Mp3tag, Picard, Helium |
| Tags from file and folder names | A preview that fills empty fields | Mp3tag, Picard, TagScanner, Helium Light, Codetta |
| Tag import | CSV by path or track ID | Mp3tag, Kid3 |
| Saved views | Saved Tracks views and CSV exports | MediaMonkey, MusicBee, foobar2000 |
| Listening statistics | Plex, JRiver and Kodi plays by genre and year | Helium (Premium), Codetta |
| Album at a time | Album mode in Review with one Undo | Picard, beets, Codetta |
| Rule-based playlists | Plex playlists from rules, also by tempo, key and mood; a random order that stays (0.9.9) | MediaMonkey, MusicBee, Navidrome, Mixed In Key, Lexicon, Codetta |
| Artist pictures | Licensed photos for the folder, Plex, Kodi or Navidrome | SongKong, Emby, Jellyfin, Lidarr, Yate, MediaMonkey |
| Platforms | Windows by hand; Linux, macOS and Docker with automated checks | Picard, beets, Kid3, SongKong |
| Track lists and album details | Paste a track list, or copy an album's details to other songs (0.9.8) | Mp3tag, Codetta |
| Artist names in your own alphabet | The MusicBrainz name in your language, for every song of an artist (0.9.8) | Picard, beets, Codetta |
| Conductor, orchestra and soloists | From the approved recording's credits (0.9.6, 0.9.8) | Picard, SongKong |

## Where BeatNeat trails

There are 14 gaps: eight are [on the roadmap](#on-the-roadmap), two are partly closed and four are
not planned. On 16 December there were 12.

| Gap | Who does it | Status |
|---|---|---|
| Playlists and plays that follow moves in Jellyfin and Emby | Not found in any tool; Navidrome recognises moved files itself | On the roadmap, for Jellyfin first. Today a preview warns before such a loss, and Full Auto leaves those songs for Review |
| Albums kept as one file, split by their cue sheet | Helium, Helium Light, Codetta | On the roadmap. New in this list |
| A browser view from a phone or another computer | Codetta, SongKong, Lidarr, Helium (Streamer), beets' web plugin | On the roadmap: off by default, on the home network only |
| Booklet pages | Picard, Mp3tag, SongKong; Roon 2.76 shows booklets | On the roadmap |
| Patterns in Replace (regular expressions) | Mp3tag, Jaikoz, Codetta | On the roadmap; Replace uses plain text today |
| A lyrics service at your own address | beets 2.15 | On the roadmap |
| Other languages | Mp3tag (34 on Windows), SongKong (20), Lexicon (14), Picard, Helium, Meta, Codetta (Spanish) | On the roadmap: German, French and Spanish first, each after native speakers have checked it |
| Signed installers and app stores | Picard, Mp3tag | On the roadmap. Today the Windows installer is unsigned, with checksums and build records. See the draft [code signing policy](code-signing-policy.md) |
| Kodi updated after every change, without asking | beets (kodiupdate) | Partly closed: possible with each Apply on the checked Kodi 22 release candidate. On request stays the default |
| Rule-based playlists outside Plex | Navidrome, MediaMonkey, MusicBee, Codetta | Partly closed: a saved recipe writes an `.m3u` file for Navidrome. A Playlists page is planned |
| Functions and conditions in naming patterns | Picard, beets, Mp3tag, SongKong, Codetta (more than 80) | Not planned. BeatNeat's patterns use fixed parts, with the year, genre, edition and more since 0.9.2. New in this list |
| Store catalogs (Tidal, Bandcamp) | SongKong and Jaikoz (Bandcamp), beets (Tidal), OneTagger, Lexicon, Mp3tag web sources | Not planned: their terms rule them out |
| Editing raw tag frames | Kid3, puddletag, Mp3tag | Not planned; frames that BeatNeat doesn't manage stay as they are |
| Mobile apps | foobar2000, MediaMonkey, Kid3 | Not planned |

Playing music is not counted, because BeatNeat plays a song only to check it. Codetta, Roon,
MusicBee, MediaMonkey, foobar2000 and Helium are players too.

## Recent competitor changes

What changed between 16 and 24 December 2026. Marks moved only where
[Corrections](#corrections-in-this-refresh) says so.

**Taggers and library cleaners**

- **Codetta** went from 0.22.0 to 0.25.1 in six days. It understands nearly all of Picard's script
  functions, keeps favourites the same in Navidrome, lists every change with Undo, and moves
  favourites, plays and playlist places when a better copy replaces an album.
- **Helium Light 1.0.1** (17 December) adds a converter, a splitter for albums with a cue sheet,
  playlists from rules and watched library folders.
- **puddletag 3.0.0** (24 December) is its first full release since July 2025.
- **Mp3tag 3.37.2** for Windows (20 December) and **1.15.3** for Mac (21 December) are fixes.
- **Picard, beets, SongKong, Jaikoz, wrtag and OneTagger** have no newer release.

**Players and media servers**

- **Roon 2.76** (14 December) brings its booklet viewer to everyone.
- **Navidrome 0.66.0** (22 December) closes nine security holes, signs in through plugins and imports
  playlist files faster. It warns that Deezer may close its public service in January 2027.
  BeatNeat uses Deezer too, as one of several sources.
- **Plexamp 4.75** (16 December) adds pins and lyrics that follow word by word; 5.0 is in beta.
- **foobar2000 2.26.5** (22 December) and **MusicBee 3.7.9849** (19 December) are new. The
  **MediaMonkey 2027** and **Emby 4.11** betas continue.
- **Plex Media Server, Jellyfin, Lidarr and Kodi** have no newer release.

**Services**

- **MusicBrainz** moved its search upgrade again, from 15 December 2026 to 19 January 2027.
- **AcoustID** still asks for each user's own key from 1 January 2027. BeatNeat already uses it.

## Corrections in this refresh

These marks changed because a source was found, not because the tool changed:

- **beets:** exact editions, disc and back pictures, tags from file names, and duplicates by sound
  are now partial. They were "not found" before.
- **Picard** fills tags from file names. **Mp3tag** can undo renames and moves. **SongKong** can add an
  album to MusicBrainz, also in its free edition. All three are now full marks.
- **Helium:** choosing the copy to keep is now a full mark. Seven more marks went from "not found" to
  partial, most of them from Helium Light: tags from file names, watched folders, a filter for
  missing covers, lyrics, ReplayGain, removals to the Recycle Bin, and its own playlists that follow
  a removed copy.

Three other things were wrong or out of date:

- **The README's table** marked Helium's MCP server and assistant as partial, because they need its
  paid edition. This page gave full marks. Both now give full marks, as for its paid statistics.
- **SongKong 12.11.1** came out on 7 December, not on 8 December.
- **The table** had no rows for price and open source, which the README shows. It has them now.

Still valid from earlier refreshes: Helium's Temperature is a scale of energy, and a mood analysis was
not found in its documentation. beaTunes analyses color and segments, not mood.

## On the roadmap

This section follows the [roadmap in project status](project-status.md#the-roadmap-at-a-glance) as of
26 December 2026. Nothing here is released, and nothing has a date.

**Planned, in this order**

1. A check of how players show **conductors, orchestras and soloists**.
2. **Sound workshop:** one page to convert songs and work on their sound.
3. **Playlists:** one page to put your playlists in order.
4. **Jellyfin, then Emby:** playlists and plays that follow moves, and a music folder that has moved.
5. **Albums in one file,** split by their cue sheet, albums from a Discogs link, star ratings between
   Plex and your files, and plays from Last.fm and ListenBrainz.
6. **Audiobooks and podcasts,** and playlists of songs that sound alike.

**Approved, with no place in the order yet**

- Booklet pages from the Cover Art Archive.
- Patterns in the tag editor's Replace, with the same exact preview.
- Your own address for the lyrics service.
- Review in a browser from another device at home, off by default.
- German, French and Spanish, after native speakers have checked them.
- A signed Windows installer.

A new source or kind of write starts off, and every write keeps its preview, backup and Undo.

## Not planned

These features conflict with a safety rule or a deliberate limit. Project status lists the rules under
[Deferred or prohibited without redesign](project-status.md#deferred-or-prohibited-without-redesign).

| Feature | Who has it | Why not |
|---|---|---|
| Automatic deletion of duplicates, or links in place of copies | dupeGuru, Duplicate Cleaner, Czkawka | A removal stays confirmed and recoverable. Links would break Plex's playlists and plays. |
| Sending whole songs for recognition | none of the main tools | Only a short excerpt may be sent, if you allow it. |
| Writing from a watched folder without rules | MediaMonkey, bliss, SongKong, Codetta | BeatNeat's inbox writes only after an approval or through Full Auto. |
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
| BeatNeat | 0.9.10 (2026-12-26) | – | Large selections and Undo for a whole Apply |
| MusicBrainz Picard | 3.0.6 (2026-12-01) | 24 December | No newer release; 31 plugins in the registry |
| beets | 2.15.0 (2026-12-06) | 24 December | No newer release |
| Mp3tag | Windows 3.37.2 (2026-12-20); Mac 1.15.3 (2026-12-21) | 24 December | Fixes |
| SongKong | 12.11.1 (2026-12-07) | 24 December | No newer release |
| Helium | 18.2 (2026-09-26, update 2026-10-10); Helium Light 1.0.1 (2026-12-17) | 24 December | Light adds a converter and a splitter |
| foobar2000 | 2.26.5 (2026-12-22) | 24 December | Fixes |
| Codetta | 0.25.1 (2026-12-24) | 24 December | First release on 18 November 2026; marked beta |
| wrtag | 0.34.0 (2026-08-26) | 24 December | New on this page |
| bliss | not found on its site | 24 December | Site and blog read |
| Jaikoz | 12.7 (2026-12-02) | 24 December | No newer release |
| puddletag | 3.0.0 (2026-12-24) | 24 December | Moves to Qt 6 |
| OneTagger | 1.7.0 (2023-08-03) | 24 December | No newer release |
| MusicBee | 3.7.9849 (2026-12-19) | 24 December, downloads page only | What changed was not found |
| MediaMonkey | 2024.2.2; 2027 beta 3542 | 24 December | 2027 is not final |
| Roon | 2.76.1 build 1736 (2026-12-18) | 24 December | Booklet viewer since 2.76 |
| JRiver Media Center | MC 36, Windows 36.0.51 | 24 December, download page only | No dates are published |
| Plex Media Server | 1.43.6.11212 (2026-12-01) | 24 December | No newer release |
| Plexamp | 4.75.1 (2026-12-18); 5.0.1 beta 6 (2026-12-24) | 24 December | A final 5.0 was not found |
| Jellyfin | 12.4 (2026-10-26) | 24 December | No newer release |
| Emby | 4.10.3.0 (2026-12-04); beta 4.11.0.28 (2026-12-23) | 24 December | The betas edit many items at once |
| Navidrome | 0.66.0 (2026-12-22) | 24 December | Security fixes |
| Lidarr | 3.1.6.5079 (2026-10-26); pre-release 4.0.0.5292 (2026-12-09) | 24 December | No newer release |
| Kodi | 21.3 (2025-10-31); 22 release candidate 2 (2026-11-10) | 24 December | No newer release |
| Lexicon | 1.12.12 (2026-12-21) | 24 December | Its local API can scan the watched folder |
| mp3rgain | 3.20.2 (2026-12-22) | 24 December | 12 languages |
| Tagr | 1.22.2 (2026-12-23) | 24 December | – |
| beets-flask | 2.0.0 (2026-11-15) | 24 December | No newer release |
| rsgain, Chromaprint | 3.8 (2026-09-02); 1.6.2 (2026-10-15) | 24 December | No newer release |
| dupeGuru, Czkawka | 4.3.1 (2022-07-09); 12.0.2 (2026-09-09) | 24 December | No newer release |
| Music Center, Graffiti Tagger | version not read; 0.3.0 (2026-12-17) | 24 December | New on this page |
| Kid3 | 3.10.2 (2026-10-08) | 16 December | Older date kept |
| TagScanner | 6.1.21 (2026-05-20) | 6 December | Older date kept |
| Yate, Meta | 10.2; 2.7 (2026-12-05) | 6 December | Older date kept |
| dBpoweramp, Audirvana | R2026-10-19; Studio 3.4.4 (2026-12-04) | 6 December | Older date kept |
| Mixed In Key, beaTunes | 12; 6.0.3 (2026-11-03) | 6 December | Older date kept |
| Spectro | 1.7.2 (2026-11-19) | 6 December | Older date kept |

**Not checked:** TuneUp's site did not answer on 24 December. Synthseek, Plex Linter, Duplicate
Cleaner, CUETools and Fakin' The Funk keep what the November refreshes found.

## Sources for the refresh

Read on 24 December 2026:

- **Picard:** [releases](https://github.com/metabrainz/picard/releases); [plugin registry](https://raw.githubusercontent.com/metabrainz/picard-plugins-registry/main/plugins.toml); documentation source for [tags from file names](https://github.com/metabrainz/picard-docs/blob/master/usage/tags_from_file_names.rst), [translated artist names](https://github.com/metabrainz/picard-docs/blob/master/config/options_metadata.rst) and [tag mapping](https://github.com/metabrainz/picard-docs/blob/master/appendices/tag_mapping.rst)
- **beets:** [changelog](https://beets.readthedocs.io/en/latest/changelog.html); [plugins, with the community's](https://beets.readthedocs.io/en/stable/plugins/index.html); [duplicates](https://beets.readthedocs.io/en/stable/plugins/duplicates.html); [fromfilename](https://beets.readthedocs.io/en/stable/plugins/fromfilename.html); [configuration](https://beets.readthedocs.io/en/stable/reference/config.html)
- **Mp3tag:** [Windows changelog](https://www.mp3tag.de/en/changelog.html); [Mac changelog](https://mp3tag.app/changelog); [Edit menu](https://docs.mp3tag.de/menus/edit/)
- **SongKong and Jaikoz:** [news](https://www.jthink.net/songkong/en/news.jsp); [Undo](https://www.jthink.net/songkong/en/undo.jsp); [duplicates](https://www.jthink.net/songkong/en/duplicates.jsp); [reports](https://www.jthink.net/songkong/en/reporting.jsp); [web interface](https://www.jthink.net/songkong/en/remote.jsp); [classical](https://www.jthink.net/songkong/en/classical.jsp); [editions](https://www.jthink.net/songkong/en/buy.jsp); [Jaikoz](https://www.jthink.net/jaikoz/)
- **Helium:** [features](https://www.imploded.com/helium/features); [Helium Light](https://www.imploded.com/helium-light); [blog](https://implodedsoftware.wordpress.com/); help on [duplicates](https://imploded.freshdesk.com/support/solutions/articles/9000132770-finding-duplicate-files), [duplicates in Light](https://imploded.freshdesk.com/support/solutions/articles/9000305052-find-duplicates) and the [tag editor](https://imploded.freshdesk.com/support/solutions/articles/9000158669-tag-editor)
- **Codetta:** [features](https://github.com/gavndev/codetta/blob/main/docs/features.md); [changelog](https://github.com/gavndev/codetta/blob/main/CHANGELOG.md); [media servers](https://github.com/gavndev/codetta/blob/main/docs/media-servers.md)
- **Other taggers:** [wrtag](https://github.com/sentriz/wrtag); [bliss](https://www.blisshq.com/); [puddletag releases](https://github.com/puddletag/puddletag/releases); [OneTagger releases](https://github.com/Marekkon5/onetagger/releases); [Tagr](https://github.com/suitux/tagr); [beets-flask](https://github.com/pSpitzner/beets-flask); [Music Center](https://github.com/MysticFist-Tools/music-center); [Graffiti Tagger](https://github.com/graffiti-tagger/graffiti)
- **Players:** [foobar2000 changelog](https://www.foobar2000.org/changelog); [MusicBee downloads](https://getmusicbee.com/downloads/); [MBXHub](https://mbxhub.com/downloads/examples/mcp.html); [MediaMonkey beta forum](https://www.mediamonkey.com/forum/viewforum.php?f=30); [Roon 2.76](https://community.roonlabs.com/t/328673) and [2.76.1](https://community.roonlabs.com/t/328841); [JRiver downloads](https://www.jriver.com/download.html)
- **Media servers:** [Plex](https://forums.plex.tv/t/plex-media-server/30447.rss) and [how it matches music](https://support.plex.tv/articles/200265296-adding-music-media-from-folders/); [Plexamp](https://forums.plex.tv/t/plexamp-release-notes/221280.rss); [Jellyfin](https://github.com/jellyfin/jellyfin/releases); [Emby](https://github.com/MediaBrowser/Emby.Releases/releases); [Navidrome](https://github.com/navidrome/navidrome/releases); [Lidarr](https://github.com/Lidarr/Lidarr/releases); [Kodi](https://github.com/xbmc/xbmc/releases)
- **Audio and DJ tools:** [mp3rgain](https://github.com/M-Igashi/mp3rgain/releases); [rsgain](https://github.com/complexlogic/rsgain/releases); [Chromaprint](https://github.com/acoustid/chromaprint/releases); [Lexicon](https://discuss.lexicondj.com/t/lexicon-changelog/64.rss); [dupeGuru](https://github.com/arsenetar/dupeguru/releases); [Czkawka](https://github.com/qarmin/czkawka/releases)
- **Services:** [AcoustID web service](https://acoustid.org/webservice); [MetaBrainz blog](https://blog.metabrainz.org/)

Read on 6 or 16 December 2026:

- [Kid3](https://kid3.kde.org); [TagScanner](https://www.xdlab.ru/en/); [Yate](https://2manyrobots.com/Updates/YateMain/YateRelNotes.html); [Meta](https://www.nightbirdsevolve.com/meta/releasenotes); [dBpoweramp](https://versions.dbpoweramp.com/?appid=2); [Audirvana](https://community.audirvana.com/c/audirvana-news/release-notes/25); [Mixed In Key](https://mixedinkey.com/learn-more/); [beaTunes](https://www.beatunes.com/en/index.html); [Spectro](https://getspectro.app/changelog)
- [MediaMonkey: editing tracks](https://www.mediamonkey.com/wiki/WebHelp:Editing_Track_Properties/5.0); [Navidrome: moved files](https://www.navidrome.org/docs/usage/configuration/persistent-ids/); [beets: kodiupdate](https://beets.readthedocs.io/en/stable/plugins/kodiupdate.html); [Helium: genres by year](https://imploded.freshdesk.com/support/solutions/articles/9000275507-genre-relations)
- [SongKong: mood and tempo](https://jthink.net/songkong/en/bpm.jsp); [Synthseek](https://github.com/arukaraz/synthseek); [Plex Linter](https://github.com/karloskalcium/plex_linter)

## Related documentation

- [Documentation index](README.md)
- [Project status and roadmap](project-status.md)
- [User guide](user-guide.md)
- [Data safety](data-safety.md)
- [Plugins](plugins.md)
