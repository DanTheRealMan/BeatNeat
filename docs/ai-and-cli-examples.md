# 🤖 Using BeatNeat with AI: examples and command-line recipes

**Ask for it in plain words. BeatNeat does the careful part.**

Connect an AI assistant such as Claude to BeatNeat and run your music library by describing what
you want: *"find my duplicates"*, *"why is this song on a compilation?"*, *"make Plex match my
files"*. The assistant chooses from more than 300 operations, shows you every change before it
happens, and reports back in plain language. This page shows what to ask for each goal, which of
BeatNeat's operations the assistant calls for it and what you get, and then the same work as
command-line recipes you can script.

Back to the [documentation index](README.md). Every operation, its arguments and its safety class
are in [Automation](automation.md). The desktop app carries the same examples: press `F1`, search
for *AI*, and open **Using BeatNeat with AI** in the full guide.

## Contents

- [How it works](#how-it-works)
- [Three promises](#three-promises)
- [🔌 Connect an assistant](#connect-an-assistant)
  - [What a connected app may do](#what-a-connected-app-may-do)
- [What to ask, goal by goal](#what-to-ask-goal-by-goal):
  [🧹 Clean](#clean) · [🔎 Identify & update](#identify) · [🔄 Sync with Plex](#plex) ·
  [✨ Improve](#improve) · [🩺 Check & report](#check) · [🛡️ Protect & undo](#protect)
- [💡 More things to ask](#more-things-to-ask)
- [💻 Command line](#command-line)
- [Good habits for assistants](#good-habits-for-assistants)

<a id="how-it-works"></a>

## How it works

Ask the assistant to show you a preview before it confirms any changes. Check
[what the app may do](#what-a-connected-app-may-do) before giving it write access.

```mermaid
flowchart LR
  ask["🙋 You ask<br/>in plain words"] --> read["🟢 The assistant reads<br/>audits, reports and plans"]
  read --> preview["🟠 Preview<br/>every change listed,<br/>with a confirmation id"]
  preview --> approve{"✅ Change confirmed?"}
  approve -- "yes" --> write["✍️ BeatNeat writes<br/>backup, staged copy,<br/>verification, journal"]
  approve -- "no" --> nothing["Nothing changes"]
  write --> undo["↩️ Check Activity<br/>for Undo options"]
```

| Layer | What it is |
|---|---|
| 🤖 Your AI assistant | Claude Desktop, Claude Code or any other MCP client |
| 🔌 MCP server or HTTP API | `beatneat automation mcp` on this computer; the HTTP API takes a token |
| 🎛️ BeatNeat | Research, proposals, previews, the journal and Undo |
| 🎵 Your music and Plex | Files on a disk or a NAS, and your Plex server |

<a id="three-promises"></a>

## Three promises

| | Promise | What it means |
|---|---|---|
| 👀 | **Inspect your library** | Reads and audits leave your music files alone. |
| ✅ | **Control write access** | A connected app can prepare a preview with write access off. If you give the app write access, it can confirm changes itself. |
| ↩️ | **Check the backup choice** | Keep **Full file backup** to undo an Apply in [Activity](user-guide/activity-undo-and-recovery.md#activity). **Database history only** gives up file Undo. |

<a id="connect-an-assistant"></a>

## 🔌 Connect an assistant

Open **Settings > AI providers > AI apps** and tick the app. Setup shows the same list on its
**AI apps** page. No key is needed.

An app that starts the removed command cannot connect. The desktop offers
**Review earlier commands…** once after the update. Either page also offers
the review while an earlier full-server command remains. Check the proposed change and choose **Change command now**.
This changes the command immediately, even if you cancel setup. The server keeps its
name, options and permissions. Restart your AI app to use the new command. See the
[upgrade guide](beatneat-upgrade.md#commands-and-ai-apps) for personal scripts and
playback connections.

| App | Afterwards |
|---|---|
| Claude Code | Start a new session in it |
| Claude app | Quit it completely, also beside the clock, then open it again |
| Codex and the ChatGPT app | Restart the one you use |
| Grok Build (called Cursor until November 2026) | Restart it |
| Antigravity | Restart it |

- The list shows the apps found on this computer. **Look again** finds one you have just installed.
- Clear the tick to remove the connection. BeatNeat changes only its own entry in an app's settings.
- **Can't be connected now** means BeatNeat couldn't read the app's settings or verify which
  program an entry starts. It leaves that file alone. Check the entry in the app before trying again.
- Follow the by-hand instructions below if the drive can't safely exchange files or BeatNeat
  can't keep the file's owner, group and permissions on Linux or macOS.
- BeatNeat checks again for a save through the app's open file before removing the old copy.
  If BeatNeat can't check or restore a save, the message gives the path to the recovery copy.
  Close the app and compare the two files before making another change.
- What an app reads here, such as titles and file names, goes to that app's AI service.

To try it, ask the app: *"Which albums in my BeatNeat library have no cover?"*

<a id="connect-by-hand"></a>

### Connect one by hand

You can also connect a copy that you run from the source code or an app outside the list.
`D:\Apps\BeatNeat` stands for the folder BeatNeat is in (a clone of this repository with
`uv sync --frozen` run in it).

**Claude Code.**

One command registers BeatNeat's MCP server for every project. Claude then sees its tools in each
session.

```powershell
claude mcp add --scope user beatneat -- uv --directory D:\Apps\BeatNeat run beatneat automation mcp
```

**Claude app.** Add the server to its configuration file, `claude_desktop_config.json`, and restart
the app. Stdio keeps everything on this computer.

```json
{
  "mcpServers": {
    "beatneat": {
      "command": "uv",
      "args": ["--directory", "D:\\Apps\\BeatNeat", "run",
               "beatneat", "automation", "mcp"]
    }
  }
}
```

<a id="what-a-connected-app-may-do"></a>

### What a connected app may do

A connected app can scan, research, measure and show previews. In a new library
you apply the changes in BeatNeat.

Check **Settings > AI providers > AI apps**. If **Let them apply changes too**
is on, a connected app can confirm its own preview. This setting applies to all
connected apps.

- The choice takes effect on the next request. After you turn it off, waiting
  runs won't start and paused runs won't resume automatically.
- A run that is working at that moment goes on to its end. To stop it, open it in **Activity** and
  choose **Pause** or **Cancel**: BeatNeat then finishes the song it is writing and stops.
- Write access starts off in a new library. On upgrade, an existing connection
  or an earlier request through MCP keeps it on until you change it. Connecting
  an app in setup leaves the permission alone unless you choose what the app may do.
- While it is off, an app also can't approve or reject a proposal, change a setting, write a file or
  ask a paid AI service for a report. Of the background runs, it controls only its own.
- No app can turn it on. The choice isn't part of the settings an app can change, of a settings
  profile or of an import.

BeatNeat can't see whether the app asked **you** before it confirmed a change. That depends on the
app. An app that may run programs on this computer also has other ways to reach your files, as any
program you start has.

### Any other MCP client

- **Stdio** (preferred): start the same command with the same arguments,
  `uv --directory D:\Apps\BeatNeat run beatneat automation mcp`.
- **Streamable HTTP on loopback**: run
  `beatneat automation mcp --transport streamable-http --host 127.0.0.1 --port 8766` and point
  the client at it.

> [!IMPORTANT]
> **One writer at a time.** The MCP server your assistant starts takes BeatNeat's database
> writer lease. While the desktop app or an automation API server already holds it, the assistant
> can read everything, but its changes are refused until that one stops; the MCP server then takes
> over and runs its startup recovery first. Close the desktop app before you ask for changes, or
> send long jobs to the API server as runs ([recipe](#run-long-jobs-on-the-server-and-follow-them)).

### Without MCP: the command line and the HTTP API

Scripts and programs that don't speak MCP reach the same operations, with the same arguments and
the same previews, through `beatneat automation call` and the local HTTP API
(`beatneat automation api`). See [💻 Command line](#command-line).

> [!CAUTION]
> Never paste a token, a password or a provider key into a prompt. The assistant never needs one:
> MCP over stdio uses no token, and BeatNeat keeps provider keys in Windows Credential Manager.

<a id="what-to-ask-goal-by-goal"></a>

## What to ask, goal by goal

Each example shows what you say to the assistant, what happens (the operations it calls, in order)
and what you get. The marks before each step:

| Mark | Meaning |
|---|---|
| 🟢 | **Looks only**: never changes a file, Plex or a setting. |
| 🟠 | **Changes something**: files, Plex, settings or the server, always after a preview or your yes. |
| 🔵 | **Goes to Review**: records proposals or decisions; nothing is written until you apply. |

> [!TIP]
> Try the examples on a practice library first:
> `beatneat seed-uat --root D:\Sandbox\mp3-cleaner-uat-practice` builds one with a synthetic
> song, and your real library is never touched ([recipe](#try-it-on-a-practice-library)).

<a id="clean"></a>

## 🧹 Clean

Remove clutter safely: duplicate copies, junk genres, messy names and files hiding in the wrong
format.

### Remove duplicate copies, keeping the best audio

```text
Find songs I have more than once and keep only the best copy of each. Don't break up any
albums.
```

**What happens**

1. 🟢 Finds proven copies (the same audio, not just the same name) and the copy each group keeps:
   `library.duplicates.audit`
2. 🟠 Plans album-aware batches and shows which copy stays and why (lossless first, then the
   effective bit rate): `library.duplicates.remove.batches.preview`
3. 🟠 After you say yes, moves the other copies to the Recycle Bin or managed recovery:
   `library.duplicates.remove.batches.execute`

**What you get**

- The best copy of each song stays; by default the best lossless and the best lossy copy both stay,
  and whole albums stay together.
- Playlist entries, Plex stars and play counts move to the copy that stays.
- ↩️ Undo: `library.duplicates.restore` with the run's id.

### Fix junk genres across the whole library

```text
Some of my songs have the genre “Other” or “Unknown”. Put the real genres back.
```

**What happens**

1. 🟢 Sorts every genre value into real, junk, misspelled and the rest: `library.genres.classify`
2. 🟢 Finds each file's genre in MusicBrainz, its earliest backup or your backup copies:
   `library.genres.repair.plan`
3. 🟠 Shows the counts per source with examples: `library.genres.repair.preview`
4. 🟠 Writes in batches as a run you can pause, and refreshes each batch in Plex:
   `library.genres.repair.execute`

**What you get**

- Only the genre changes; every other value stays the file's own.
- Damaged or changed files are left out and listed with the reason.
- ↩️ Undo: `library.genres.repair.undo` for any batch.

### Give every file a clean name

```text
Rename my files to “Artist - Title” and fix any names too long for Windows.
```

**What happens**

1. 🟢🟠 Reads your naming template, and changes it only if you agree: `settings.get` then
   `settings.update`
2. 🟢 Lists the paths a write could not keep (too long, unsafe characters): `library.paths.check`
3. 🟠 Plans each new name and skips names another file already has: `library.rename.preview`
4. 🟠 Renames them; playlist entries, Plex stars and plays follow each file: `library.rename.execute`

**What you get**

- Readable names everywhere; over-long names are shortened at a word break.
- Tags and audio stay as they are: only the names change.
- ↩️ Undo: `library.rename.undo`.

### Find files that are another format than their name says

```text
Are any of my “MP3s” really something else? Give them the right extension.
```

**What happens**

1. 🟢 Reads the first bytes of every file: `library.content_mismatch.audit`
2. 🟠 Renames AAC, FLAC, Ogg, WMA or APE audio to the extension it needs, never over another file:
   `library.content_mismatch.rename.preview` then `library.content_mismatch.rename.execute`
3. 🟠 Converts MPEG Layer II audio under an .mp3 name to a real MP3: `library.mp2_in_mp3.preview`
   then `library.mp2_in_mp3.execute`

**What you get**

- Every file named for what it really holds, so every writer can tag it.
- Plex stars, plays and playlist entries follow the renamed files.
- ↩️ Undo: `library.content_mismatch.rename.undo` or `library.mp2_in_mp3.undo`.

<a id="identify"></a>

## 🔎 Identify & update

Turn unknown files into correctly tagged songs, by audio fingerprint, MusicBrainz, Discogs and deep
research of the original album.

### Process a folder of new music

```text
I dropped some songs in my Incoming folder. Identify them and put the confident ones
through.
```

**What happens**

1. 🟢 Scans the folder: `library.scan`
2. 🟢 Checks the audio, fingerprints, identifies, researches the original album and finds covers:
   `library.process`
3. 🟠 Plans what strong evidence allows and holds the rest (Full Auto must be on in Settings):
   `library.full_auto.preview`
4. 🟠 Writes the confident ones as a run and leaves the rest in Review: `library.full_auto.execute`

**What you get**

- Tagged, named and filed songs, with Plex refreshed.
- Anything uncertain waits in Review with its evidence.
- ↩️ Undo: `library.full_auto.item_undo.preview` then `library.full_auto.item_undo.execute` for one
  song.

### Ask why a proposal is what it is

```text
Why does BeatNeat want to put “Your Song” on the 1976 album and not on my
greatest-hits CD?
```

**What happens**

1. 🟢 Reads the structured reasons in order of precedence (song, album, date): `review.why.get`
2. 🟢 Opens the full evidence when you want the details: `review.dossier.get`

**What you get**

- A plain answer: which rule decided, what it beat and which checks passed.

### Move compilation tracks to their original albums

```text
Find songs that only sit on Various Artists compilations and propose the album they
first came out on.
```

**What happens**

1. 🔵 Researches the proposals again under your album-choice rules: `review.original_albums.recheck`
2. 🟢 Lists what waits for your decision: `review.queue.list`
3. 🔵 Records your choice, or values you type yourself: `review.approve` or `review.approve_values`
4. 🟠 Writes the approved files after one preview: `review.apply.bulk_preview` then
   `review.apply.bulk_execute`

**What you get**

- Albums under the right artist in Plex, not under “Various Artists”.
- ↩️ Undo: `review.bulk_undo`.

### Catch approvals that wrote the wrong album

```text
Did an earlier approval write a compilation album instead of the album it approved? Send
those back to me.
```

**What happens**

1. 🟢 Compares each file's newest approval with what was written, and sorts the differences
   (punctuation only, right by your rules, or genuine): `review.approval_divergence.audit`
2. 🔵 Sends the genuine ones back to Review as proposals of the approved album, with the reason in
   Why this proposal: `review.approval_divergence.reopen.preview` then
   `review.approval_divergence.reopen.execute`

**What you get**

- Nothing is written to a file: you decide again in Review.
- Values you typed yourself are never touched.
- ↩️ Undo: `review.approval_divergence.reopen.undo`.

### Change a rule safely

```text
If a song came out as a single and reached an album only years later, keep it as the
single. Change that, if it doesn't clash with my other rules.
```

**What happens**

1. 🟢 Shows the setting that decides it (Single later on an album) and what each choice means:
   `settings.get`
2. 🟢 Checks the change against your other rules before saving it: `settings.conflicts`
3. 🟠 Saves it only after you agree: `settings.update`

**What you get**

- Your rules stay consistent, and every later proposal follows the new choice.

<a id="plex"></a>

## 🔄 Sync with Plex

Keep Plex showing exactly what your files say, and keep your stars, plays and playlists when files
change.

### Make Plex match the files

```text
Plex shows old album names for some of my songs. Fix whatever doesn't match.
```

**What happens**

1. 🟢 Compares each file's tags with what Plex shows: `plex.check`
2. 🟠 Plans a paced re-sync of only the different ones: `plex.check.resync.preview`
3. 🟠 Updates Plex batch by batch, then checks again: `plex.check.resync.execute`

**What you get**

- Plex and your files agree. Your media files are never touched by this.

### Find songs filed under the wrong artist

```text
Some songs show up under an artist they have nothing to do with. Find and fix them.
```

**What happens**

1. 🟢 Lists the tracks Plex files under an artist their tags don't name: `plex.misfiled.audit`
2. 🟠 Re-syncs those tracks so Plex reads their tags again: `plex.check.resync.preview` then
   `plex.check.resync.execute`
3. 🟢 Finds Various Artists albums Plex split under their track artists:
   `plex.various_artists_splits.audit`
4. 🟠 Joins them again, whole folder by whole folder: `plex.various_artists_splits.repair.preview`
   then `plex.various_artists_splits.repair.execute`

**What you get**

- Each album appears once, under the right artist.

### Keep ratings and plays after renames

```text
I renamed a lot of files last month. Did my star ratings survive?
```

**What happens**

1. 🟢 Lists the renamed files and whether their Plex data came along: `plex.renames.user_data.list`
2. 🟠 Carries stars, plays, collections and labels to the new Plex items:
   `plex.renames.user_data.carry.preview` then `plex.renames.user_data.carry.execute`

**What you get**

- Your listening history stays with your music.
- ↩️ Undo: `plex.renames.user_data.undo`.

### Protect your playlists

```text
Before the clean-up, save my playlists so nothing gets lost.
```

**What happens**

1. 🟢 Saves every playlist's entries to a report file: `plex.playlists.snapshot`
2. 🟢 Later, finds entries that still point to a removed copy:
   `plex.playlists.duplicate_removals.audit`
3. 🟠 Puts the kept copies in their place: `plex.playlists.duplicate_removals.repair.preview` then
   `plex.playlists.duplicate_removals.repair.execute`

**What you get**

- Playlists come through every clean-up complete and in their order.
- ↩️ Undo: `plex.playlists.duplicate_removals.repair.undo`.

<a id="improve"></a>

## ✨ Improve

Make good files better: sharper covers, lossless formats, repaired audio and consistent artist
names.

### Upgrade small or mismatched covers

```text
Which albums have tiny covers, or different covers on different tracks? Fix them.
```

**What happens**

1. 🟢 Lists the files whose cover is a stand-in or smaller than your preferred size, which a later
   run may replace: `artwork.cover_upgrades.list`
2. 🟢 Finds albums whose tracks carry different covers, and the picture most of them carry:
   `library.albums.mixed_covers.plan`
3. 🟠 Shows the chosen cover for your approval, then writes it to the odd tracks:
   `library.albums.mixed_covers.preview` then `library.albums.mixed_covers.execute`
4. 🟢 Checks that Plex shows a poster for every album: `plex.posters.audit`

**What you get**

- One correct cover per album, in your files and in Plex.
- ↩️ Undo: `artwork.undo`.

### Convert old WAV and SHN rips to FLAC

```text
Turn my WAV files into FLAC so they can be tagged.
```

**What happens**

1. 🟢 Lists WAV and SHN files and the FLAC name each would get: `library.convert_lossless.candidates`
2. 🟠 Checks the audio and the names: `library.convert_lossless.preview`
3. 🟠 Converts losslessly and verifies the audio is identical: `library.convert_lossless.execute`

**What you get**

- Smaller, taggable files with the very same sound.
- ↩️ Undo: `library.convert_lossless.undo`.

### Repair MP3s with a cut-off ending

```text
Some songs end with a click. Can you fix those?
```

**What happens**

1. 🟠 Finds files whose last MPEG frame is cut short: `audio.repair_truncated_frames.preview`
2. 🟠 Trims only that broken frame and audits the file again: `audio.repair_truncated_frames.execute`

**What you get**

- Clean endings. The rest of the audio is unchanged.
- ↩️ Undo: `audio.repair.undo`.

### Repair damaged audio without losing quality

```text
Some songs show the wrong length, and a few FLACs won't play cleanly. Repair what can be
repaired without losing quality.
```

**What happens**

1. 🟢 Lists the damaged files and what is wrong with each: `review.damaged_sources.list`
2. 🟠 Gives an MP3 with a wrong length header a correct one; the audio stays the same, bit for bit:
   `audio.repair_duration_header.preview` then `audio.repair_duration_header.execute`
3. 🟠 Rebuilds a FLAC whose frames don't verify, with the same rate, depth and channels:
   `audio.rebuild_flac.preview` then `audio.rebuild_flac.execute`
4. 🟠 Takes the audio from a backup copy that decodes cleaner, keeping your tags (from the mirror
   folders your settings name): `audio.replace_from_backup.preview` then
   `audio.replace_from_backup.execute`

**What you get**

- Files that play and report their real length, with every tag and cover kept.
- Each original waits in managed recovery; the repair journal lists every change.
- ↩️ Undo: `audio.lossless_repairs.undo` (the journal: `audio.lossless_repairs.journal`).

### Use one spelling per artist

```text
I have “Example Band”, “The Example Band” and “Example Band, The”. Make them one artist.
```

**What happens**

1. 🟢 Groups every spelling into artists and picks each one's canonical spelling:
   `library.artist_names.audit`
2. 🟠 Plans the rewrite of the artist and album-artist tags: `library.artist_names.unify.preview`
3. 🟠 Rewrites the tags and merges the emptied Plex artists into one:
   `library.artist_names.unify.execute`
4. 🟢 Afterwards, checks that no file differs from Plex only by spelling:
   `library.spelling_splits.audit`

**What you get**

- One artist page in Plex instead of three.
- ↩️ Undo: `library.artist_names.unify.undo` (Plex artist merges stay).

<a id="check"></a>

## 🩺 Check & report

Ask questions about your library and get answers with numbers. Nothing here changes a file.

### A health report for the whole library

```text
How healthy is my library? Give me a one-page report.
```

**What happens**

1. 🟢 Server, database and provider health: `system.status`
2. 🟢 How many files are identified, waiting or unresolved: `library.pipeline.summary`
3. 🟢 Files on disk the library hasn't scanned yet, and rows whose files are gone:
   `library.coverage.audit`
4. 🟢 Library figures and their trend over time: `analytics.metrics` and `library.statistics.trend`

**What you get**

- A short report with the numbers and the next best step.

### Find damaged files

```text
Which of my files are damaged, and what's wrong with each?
```

**What happens**

1. 🟢 Audits each file's audio structure: `library.integrity_audit`
2. 🟢 Lists damaged sources with the reason and what to do: `review.damaged_sources.list`

**What you get**

- A clear list: repairable, replace from a backup, or find a new source.

### Find files BeatNeat can't read and remove the ones I have another copy of

```text
Find the files BeatNeat can't read, tell me why, and remove the ones I have another copy of.
```

**What happens**

1. 🟠 Retries the files whose fingerprint failed on an older version first:
   `library.fingerprint.missing` with `retry_outdated`
2. 🟢 Lists the files it still can't read, why (copy-protected, all zeros, not audio, mostly
   unreadable), each one's readable copy and whether a backup decodes better:
   `library.unreadable.list` with `check_backups`
3. 🟠 Removes the files that have a readable copy, carrying their Plex ratings, plays and playlist
   entries to it: `library.unreadable.recycle.preview` then `library.unreadable.recycle.execute`
4. 🟠 Takes the audio of the others from a backup copy that decodes better:
   `audio.replace_from_backup.preview` then `audio.replace_from_backup.execute`

**What you get**

- Only files you can play are left, and nothing you rated or put in a playlist is lost.
- A file whose name names another song than its tags is never removed for the tagged song's copy.
- ↩️ Undo: `library.recovery.restore.preview` then `library.recovery.restore.execute` with the
  removal's `run_id`.

### See what changed, and when

```text
What did BeatNeat change last night?
```

**What happens**

1. 🟢 Recent changes, one row per batch: `history.recent_changes`
2. 🟢 Each row's tracks and the verified steps of its journal: `history.activity` and
   `history.activity.detail`

**What you get**

- A plain account of every change, ready to keep or undo.

### Check credits and approved values

```text
Did any approved song end up with an empty or placeholder album, or a date like
1970-01-01? Did an earlier write drop any credits?
```

**What happens**

1. 🟢 Finds approved values that look like placeholders: `library.approved_placeholders.audit`
2. 🟢 Finds approved copies that the same recording's chosen copy contradicts:
   `library.approved_contradictions.audit`
3. 🟢 Finds credits an earlier write dropped or merged: `library.credits.audit`

**What you get**

- A shortlist of values worth a second look.

<a id="protect"></a>

## 🛡️ Protect & undo

Back up before big jobs, pause safely for updates, and bring back anything you change your mind
about.

### Back up before a big job

```text
Back up the database before we start the genre clean-up.
```

**What happens**

1. 🟠 Writes a verified copy of the database while everything keeps running:
   `maintenance.database.backup`
2. 🟢 Checks the recovery folder has room for the job's file backups: `maintenance.backups.status`

**What you get**

- A restore point with a name and a date.

### Undo yesterday's batch

```text
I don't like what yesterday's Full Auto run did to my holiday albums. Put them back.
```

**What happens**

1. 🟢 Finds the run and the files it wrote: `history.activity` and `history.activity.detail`
2. 🟠 Restores each file from its verified backups: `library.full_auto.item_undo.preview` then
   `library.full_auto.item_undo.execute`

**What you get**

- The files exactly as they were; the rest of the batch stays as it is.

### Pause everything for an update

```text
I'm installing the new version. Stop safely and pick up where you left off afterwards.
```

**What happens**

1. 🟢 Checks what is running: `system.activity` and `operations.runs.list`
2. 🟠 Pauses the runs at their next safe point, refuses new writes and stops the server once nothing
   is in flight (with `stop_runs`): `system.drain`
3. 🟠 After the update, continues the paused runs (a restarted API server does that by itself):
   `operations.runs.resume`

**What you get**

- No half-written files, and no lost progress.

### Bring back a removed file

```text
I need the copy of “Your Song” you removed last week.
```

**What happens**

1. 🟢 Finds the run that removed it: `history.activity`
2. 🟠 Restores it to its folder, never over another file: `library.recovery.restore.preview` then
   `library.recovery.restore.execute`

**What you get**

- The file is back exactly as it was, and Plex lists it again.

<a id="more-things-to-ask"></a>

## 💡 More things to ask

| Ask | The operation that answers |
|---|---|
| "Play the copy you plan to keep." | `library.play` |
| "Export my library to a spreadsheet." | `library.export` |
| "Find tracks still numbered like the compilation they came from." | `library.track_totals.audit` |
| "Do any of my settings contradict each other?" | `settings.conflicts` |
| "Is my NAS share fast enough for a big batch?" | `maintenance.smb_check` |

<a id="command-line"></a>

## 💻 Command line

Everything the assistant can do, you can script too. Each operation has the same name in the
command line (CLI), the HTTP API and MCP, where its tool name has underscores for the dots
(`library_scan`). The recipes write `beatneat`; from the folder BeatNeat is in, put `uv run`
in front (`uv run beatneat doctor`), or activate its virtual environment first.

> [!NOTE]
> Windows PowerShell 5.1 takes the double quotes out of JSON typed on the command line, so the
> recipes put JSON in a file and pass `--input-file`. Save such a file as UTF-8 without a
> byte-order mark: an editor's default, or `[IO.File]::WriteAllText` as below.

| Recipe | What it shows |
|---|---|
| [Check health](#check-health) | `doctor` and the server's status |
| [Find the right operation](#find-the-right-operation) | The catalog, filtered |
| [Read anything](#read-anything) | One-shot reads |
| [Preview, then change](#preview-then-change) | A write with its confirmation identifier |
| [Run long jobs on the server and follow them](#run-long-jobs-on-the-server-and-follow-them) | Operation runs |
| [A nightly report](#a-nightly-report) | A scheduled, read-only script |
| [Back up, update, resume](#back-up-update-resume) | A safe upgrade while runs are in progress |
| [Check a network share](#check-a-network-share) | A NAS probe |
| [Try it on a practice library](#try-it-on-a-practice-library) | A synthetic sandbox |
| [Use the HTTP API from any language](#use-the-http-api-from-any-language) | The same operations over HTTP |

### Check health

A quick look before any batch. `doctor` never changes anything.

```powershell
beatneat doctor
beatneat automation status --json
beatneat automation status --integrity   # also SQLite's quick check
```

### Find the right operation

List every operation with its safety class, then filter by name.

```powershell
beatneat automation capabilities --json |
  ConvertFrom-Json | ForEach-Object operations |
  Where-Object name -like 'plex.*' | Format-Table name, mutates_media, summary
```

### Read anything

Reads work even while the server is busy writing. `inventory-list.json` (the same as
[docs/examples/inventory-list.json](examples/inventory-list.json)):

```json
{"limit": 5}
```

```powershell
beatneat automation call library.pipeline.summary
beatneat automation call plex.misfiled.audit
beatneat automation call library.inventory.list --input-file inventory-list.json
```

### Preview, then change

A write takes the confirmation identifier its preview returned. The execute goes to the running
server as a run; with no server or desktop app running, `automation call library.rename.execute`
does the same.

```powershell
# rename.json: {"paths": ["D:\\Music\\Incoming\\track01.mp3"]}
$in = Get-Content rename.json -Raw -Encoding UTF8 | ConvertFrom-Json
$p  = beatneat automation call library.rename.preview --input-file rename.json |
        ConvertFrom-Json
$p.changes | Format-Table source, target     # look first
$execute = @{ paths = $in.paths; confirmation_id = $p.confirmation_id } | ConvertTo-Json
[IO.File]::WriteAllText("$PWD\execute.json", $execute)   # UTF-8, no byte-order mark
beatneat automation runs submit library.rename.execute --input-file execute.json
```

> [!TIP]
> `beatneat automation call library.rename.undo --input-file undo.json` with
> `{"operation_id": "..."}` from the execute's result puts the old names back.

### Run long jobs on the server and follow them

Runs live on the API server, survive restarts, and pause or stop at safe points. Close the terminal
whenever you like and check back later. `fingerprint.json`:

```json
{"skip_folders": ["Audio Books"]}
```

```powershell
# fingerprint every file that was never fingerprinted, leaving out audio books
beatneat automation runs submit library.fingerprint.missing --input-file fingerprint.json
beatneat automation runs list                # newest first
beatneat automation runs wait <run id>       # progress on stderr until it ends
beatneat automation runs pause <run id>      # or: resume, cancel
```

### A nightly report

Save it as `nightly-report.ps1` and schedule it with Task Scheduler. It only reads.

```powershell
$day = Get-Date -Format yyyy-MM-dd
$out = "D:\Reports\beatneat-$day"
New-Item -ItemType Directory -Force $out | Out-Null
beatneat automation status --json > "$out\status.json"
beatneat automation call library.coverage.audit > "$out\coverage.json"
beatneat automation call history.recent_changes > "$out\changes.json"
```

### Back up, update, resume

The safe way to install a new version while runs are in progress.

```powershell
beatneat automation drain --stop-runs     # runs pause, the server exits
beatneat database-backup --output D:\Backups\beatneat.sqlite3
# ...install the new version...
beatneat automation api                   # the paused runs continue
```

### Check a network share

Measure a NAS folder before pointing a big batch at it. It creates no files.

```powershell
beatneat smb-check --root \\nas\music --timeout 30
```

### Try it on a practice library

A sandbox with a synthetic song and a ready proposal; your real library is never touched. The folder
must not exist yet, and its name starts with `mp3-cleaner-uat-`.

```powershell
beatneat seed-uat   --root D:\Sandbox\mp3-cleaner-uat-practice
beatneat launch-uat --root D:\Sandbox\mp3-cleaner-uat-practice
```

### Use the HTTP API from any language

The same operations over a local, token-protected API; its interactive documentation is at
`http://127.0.0.1:8765/docs`. If your library still uses its
[old folder](beatneat-upgrade.md#what-stays-where-it-is), replace `BeatNeat` in the path
with that folder name.

```powershell
$token = Get-Content "$env:LOCALAPPDATA\DanTheRealMan\BeatNeat\automation-api-token.txt"
Invoke-RestMethod -Method Post `
  http://127.0.0.1:8765/v1/operations/library.pipeline.summary `
  -Headers @{ Authorization = "Bearer $token" } `
  -ContentType application/json -Body '{"arguments": {}}'
```

The same call from a POSIX shell such as Git Bash:

```bash
token=$(cat "$LOCALAPPDATA/DanTheRealMan/BeatNeat/automation-api-token.txt")
curl -s -X POST http://127.0.0.1:8765/v1/operations/library.pipeline.summary \
  -H "Authorization: Bearer $token" -H "Content-Type: application/json" \
  -d '{"arguments": {}}'
```

<a id="good-habits-for-assistants"></a>

## Good habits for assistants

BeatNeat's MCP server tells assistants the same:

- **Read first.** Start with `system_capabilities` and `system_status`, and prefer read-only tools.
- **Show every preview.** Present its effects and its exact confirmation identifier before an
  execute.
- **Never invent or reuse a confirmation identifier.** A stale one is refused.
- **Send long work as a run**, so a closed client loses nothing.

## See also

- [Automation](automation.md): every operation, its arguments, its safety class and its routes.
- [Working with the automation server](user-guide/automation-server.md): the
  desktop app beside a running server, the writer lease and drains.
- [The Assistant](user-guide/the-assistant.md): ask about your library inside the desktop app.
- [Data safety](data-safety.md): the verified write transaction, backups, Undo and recovery.

---

[Back to the documentation index](README.md)
