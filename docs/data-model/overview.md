# Overview

**[Data model and data dictionary](../data-model.md)** · Next: [Conventions](conventions.md)

This page says where BeatNeat keeps its data and how a track's data moves through the app, from
the first scan to a verified write, an Undo or a removal. The table pages name the exact tables
and columns; this page explains how they fit together.

> [!IMPORTANT]
> Your music files are the only copy of your music. BeatNeat keeps facts about them in its own
> database and changes a file only through a journaled, verified write that has a backup and an
> Undo. It never stores your audio in the database.

## Contents

- [Where data lives](#where-data-lives)
- [The life of a track's data](#the-life-of-a-tracks-data)
- [Removals and the re-audit](#removals-and-the-re-audit)
- [How long data is kept](#how-long-data-is-kept)
- [See also](#see-also)

## Where data lives

| Place | What it holds | Read more |
|---|---|---|
| **The application database** | One SQLite file, `inventory.sqlite3`, in the application data folder: the inventory, fingerprints, research, proposals and decisions, every journal, the settings, the long jobs and the writer lease. | [The data areas](../data-model.md#the-data-areas) |
| **Files beside the database** | Small state files (when the last update check ran, a staged restore), audit reports, saved write plans, the reviewed-cover store and the chosen SQLite library. | [Data outside the database](outside-the-database.md) |
| **The credential store** | Provider keys, the Plex token, the GitHub token, the Assistant's keys and the automation API's tokens. Settings keep only a reference such as `keyring:mp3-cleaner/acoustid`. | [Credentials](outside-the-database.md#the-credential-store) |
| **The cache folder** | Data that can be rebuilt: the Plex path cache, staged exports and the temporary files of playback. | [Caches](outside-the-database.md#caches) |
| **The log folder** | The redacted diagnostic log, the local crash report and the responsiveness log. | [Logs](outside-the-database.md#logs-and-reports) |
| **The backup folder** | The verified backup of each write and every file moved to managed recovery. You choose it in **Settings > Backups and recovery > Backups and Undo > Backup directory**. | [Backups and recovery](outside-the-database.md#backups-and-the-recovery-folder) |
| **Your music folders** | The music files, and the companion files BeatNeat creates on request: timed lyrics, folder images, artist posters and NFO files for Plex. Each creation is journaled. | [Data safety](../data-safety.md#media-files) |
| **The Plex server** | Changes BeatNeat asks Plex to make, such as a merged album or a playlist entry. Each one is journaled in the database too. | [Plex and playlists](plex-and-playlists.md) |

The application data folder is a per-user folder: under `%LOCALAPPDATA%` on Windows, and the
platform's usual user data folder elsewhere ([Privacy](../privacy.md#local-data) gives the exact
path). Back it up and protect it as private data, because it holds the paths of your music files.

## The life of a track's data

A track's data passes through the same steps whether you work in the app, from a script or through
the automation API. Each step writes its own tables and reads the ones before it.

```mermaid
flowchart LR
  S["Scan<br/>inventory_records"] --> F["Fingerprint<br/>fingerprints"]
  F --> I["Identify and research<br/>identification_runs"]
  I --> P["Proposal<br/>identification_candidates"]
  P --> D["Decision in Review<br/>review_decisions"]
  D --> X["Approved snapshot<br/>review_execution_snapshots"]
  X --> A["Apply with a backup<br/>file_transaction_events"]
  A --> U["Undo<br/>a new journal operation"]
  A -.->|"a crash"| R["Startup recovery<br/>finishes or rolls back"]
```

1. **Scan.** A scan walks the folders in `scan_roots` and keeps one row per audio file in
   `inventory_records`: its path, size, modification time, tags and audio facts. Files it cannot
   read go to `unsupported_media_files`. A row follows its file through renames
   (`inventory_path_history`).
2. **Fingerprint.** `fpcalc` computes an acoustic fingerprint, stored once in `fingerprints` and
   named by the track's row.
3. **Identify and research.** Each research pass is an `identification_runs` row. Its lookups go
   through the provider queue and cache (`provider_lookup_jobs`, `provider_cache_entries`), and its
   answers become ranked `identification_candidates` with their `candidate_evidence`.
4. **Propose.** The best candidate becomes the track's proposal in Review, with the confidence and
   the reasons that the Why panel shows. Nothing is written yet.
5. **Decide.** Approving a proposal, or keeping the track as is with a reason, records an
   immutable row in `review_decisions`; skipping records nothing. A reviewer decision (`reviewer_decisions`) can pin a choice that survives
   new research. Full Auto records the same kind of decision for what the evidence proves.
6. **Freeze the plan.** Before a write, the exact values, paths and companion files are frozen in
   `review_execution_snapshots` (and `artwork_execution_snapshots` for a cover). The write may do
   only what the snapshot says.
7. **Apply.** The write records its intent in a journal, makes and verifies a backup and a staged
   copy, promotes the file, updates the inventory and commits. Each step is a row in
   `file_transaction_events` (or the cover, rename, repair and conversion journals).
8. **Undo or recover.** Undo is a new operation in the same journal that names the Apply as its
   parent and restores the verified backup. After a crash, startup recovery reads the last event
   of every unfinished operation and completes it, rolls it back or asks for you.

Plex and playlists follow the same pattern: a preview, a confirmation, and a journal of every
change made on the server ([Plex and playlists](plex-and-playlists.md)).

## Removals and the re-audit

A removal never deletes a file. A duplicate copy, an unreadable file or a file you remove from the
Library goes to the Windows Recycle Bin or to managed recovery in the backup folder, and every
removal and restore is an operation in `duplicate_recovery_events`.

- **Before a removal,** the ranking reads the audio-quality profiles (`audio_quality_profiles`) and
  the remembered checks (`file_check_memory`), and a pair you marked as not duplicates stays apart
  (`duplicate_exclusions`).
- **With a removal,** the kept copy receives the removed copy's Plex ratings and plays
  (`duplicate_user_data_events`) and its playlist entries (`plex_playlist_carry_events`,
  `removal_playlist_checkpoints`).
- **After a removal,** the re-audit judges past removals again with today's rules. Where a removed
  copy was better, it proposes a swap (`duplicate_swap_proposals`) that you approve before
  anything moves.

## How long data is kept

| Data | Kept | Removed by |
|---|---|---|
| The journals of every write, removal and Plex change | For good: guard triggers refuse any change or removal | Nothing. Clearing backups removes backup files, never journal rows. |
| Review decisions, reviewer decisions and approved snapshots | For good | Nothing |
| The inventory | For good; a file that is gone stays as an `unavailable` row with its history | Nothing |
| Research runs, provider results and attempts | Until they are superseded and older than the age you choose | Database retention, which an administrator runs from the automation interface after a preview |
| The provider cache | 30 days by default (**Cache retention**), 180 days for MusicBrainz lookups by a fixed identifier | Expiry, and database retention |
| Operation runs and their items | 30 days after they finish, by default | **Run retention** in **Settings > Automation > Batches and runs** |
| Statistics snapshots | 90 days, then one a day for two years, then one a week, by default | **Statistics history** in **Settings > Library and scanning > Folders and scanning** |
| Previews and confirmations | Minutes to an hour | Expiry, or use of the confirmation |
| Backups of writes | Until you clear them; never automatically | **Clear all backups** or the retention preview, in **Settings > Backups and recovery** |

Each table's **Kept** row on its page gives the exact rule. Retention never removes research that
a decision, an approved snapshot or a journal entry still names.

## See also

- [Conventions](conventions.md): the patterns the tables share.
- [How data is used](how-data-is-used.md): the tables each feature writes and reads.
- [Data safety](../data-safety.md): the write transaction, backups and recovery in full.
- [Privacy and safety](privacy-and-safety.md): what is never stored and what leaves the computer.

---

**[Data model and data dictionary](../data-model.md)** · Next: [Conventions](conventions.md)
