# Privacy and safety

**[Data model and data dictionary](../data-model.md)** · Previous: [Data outside the database](outside-the-database.md)

This page says, in terms of the stored data, what BeatNeat never keeps, what it keeps that is
personal, what leaves the computer and how backups and recovery protect it. [Privacy](../privacy.md)
and [Data safety](../data-safety.md) give the full rules; this page points to the tables involved.

## Contents

- [What is never stored](#what-is-never-stored)
- [What is stored that is personal](#what-is-stored-that-is-personal)
- [What leaves the computer](#what-leaves-the-computer)
- [Backups, Undo and recovery](#backups-undo-and-recovery)
- [Protecting the database](#protecting-the-database)
- [See also](#see-also)

## What is never stored

- **Key and token values.** Provider keys, the Plex token, the GitHub token and the Assistant's
  keys are in the operating system's credential store. The database and the settings hold only a
  reference such as `keyring:beatneat/discogs` ([The credential
  store](outside-the-database.md#the-credential-store)).
- **Your audio.** No table holds a track's audio. A fingerprint (`fingerprints`) is a compact
  acoustic summary that cannot be played back. The one exception is small: a truncated-frame
  repair keeps the at most 8,192 bytes it trimmed (`audio_repair_receipts.removed_data`), so its
  Undo can put them back.
- **Pictures in the database.** Cover facts (`cover_facts`) keep a picture's size, type and
  digests, never its bytes. The covers you reviewed are kept as files in the reviewed-cover store.
- **Raw provider answers.** The provider cache and results keep normalized JSON facts, and the
  cache refuses fields that look sensitive.
- **The Assistant's conversation.** It stays in memory until the window closes; only the provider
  and privacy level you confirmed are remembered.

## What is stored that is personal

| Data | Where | Why |
|---|---|---|
| Full paths of your music files | `inventory_records.path`, every journal's paths, `inventory_path_history` | To find the files, and to undo and recover writes exactly. |
| Tag values | `inventory_records`, `review_decisions`, the journal payloads | To show the library, propose changes and record what was written. |
| Plex identifiers | The `plex_*` journals | To undo and check the changes made on the server. |
| The text sent to an AI provider | `ai_research_reports.dossier` | The exact record of what was sent, at most 20,000 characters. |
| What paid services cost | `track_recognition_attempts` (audio recognition), `ai_evidence_spend` (AI requests) | Receipts of the money spent, for the budgets. |

> [!WARNING]
> History is deliberately permanent: the journals and decisions cannot be edited or removed, so the
> paths and tag values in them stay. Treat the database, its backups and its exports as private.

The statistics history (`library_statistics_snapshots`) is the exception among the larger
tables: it holds counts only, never a path, a title or an artist.

## What leaves the computer

The two update checks run daily by default. Music lookups are off by default. This table gives examples
of the records BeatNeat keeps for different services.

| Service | What it receives | Where it is recorded |
|---|---|---|
| AcoustID | A fingerprint, its duration and the two keys | `provider_lookup_jobs`, `provider_lookup_attempts`, `provider_results` |
| MusicBrainz and the other catalogs | Identifiers, or title and artist cues | The same tables, and `provider_cache_entries` |
| Cover sources | Album and artist queries; the chosen image is downloaded | `provider_cache_entries`, the cover journals |
| An AI provider (optional) | A hard track's tags, length and findings, or a cover picture | `ai_research_reports`, `ai_cover_readings`, `ai_evidence_spend` |
| Audio recognition (optional, paid) | One approved excerpt of up to 10 seconds, without tags or a file name | `track_recognition_attempts`, `track_recognition_results` |
| AcoustID contributions (optional) | Approved, strong fingerprint evidence | `acoustid_contribution_previews`, `acoustid_submission_events` |
| Your Plex server | Library and account requests, including scheduled reads of ratings and plays, and sync changes | The `plex_*` journals and a separate listening history cache |
| GitHub | Release requests for update checks, with no library data | A state file in the data folder |

If your MusicBrainz mirror stops responding, lookups go to musicbrainz.org by default.
See [Privacy](../privacy.md#network-behavior) for the controls, the SQLite update check and
the other connections.

## Backups, Undo and recovery

Every write keeps a way back, and the data that makes it possible is split between the database and
the backup folder:

1. **The plan is frozen first.** The approved values and paths are stored in an execution
   snapshot (`review_execution_snapshots`, `artwork_execution_snapshots`) before any byte changes.
2. **The original is copied and verified** into the backup folder before the write.
3. **Every step is journaled** with the paths, sizes and SHA-256 digests before and after.
4. **Undo** checks that the file is still the one written, then restores the verified backup as a
   new journaled operation.
5. **Startup recovery** reads the last event of every unfinished operation after a crash and
   completes it only if the bytes prove it; otherwise the operation waits for you.

Removals follow the same rule: a removed file goes to the Recycle Bin or to managed recovery, never
to permanent deletion, and `duplicate_recovery_events` records how to restore it.

> [!CAUTION]
> **Clear all backups**, and writing under **Database history only**, remove the byte-exact Undo of
> the writes concerned. The journals still record what each write changed.

## Protecting the database

- **One writer at a time.** The writer lease (`writer_leases`) lets only one process change the
  library and the database; another process opens read-only.
- **Verified database backups.** **Create database backup…** in **Settings > Updates and
  diagnostics > Diagnostics and maintenance** copies the committed database and checks it before it
  counts. A restore is staged for the next start and keeps a rescue copy.
- **Upgrades are checked.** A start brings the database to the current version before anything
  reads it, refuses to while another process writes, and checks every foreign key after a
  migration. Each step is complete or not there at all, so the next start goes on after a stop.
- **Diagnostics stay private.** Diagnostic commands open the database read-only and never print its
  path, source paths, cache contents or credentials.

## See also

- [Privacy](../privacy.md): local data, credentials and network behavior in full.
- [Data safety](../data-safety.md): the write transaction, backups and recovery in full.
- [Overview](overview.md): where data lives and how long it is kept.
- [Security policy](../../SECURITY.md): how to report a vulnerability privately.

---

**[Data model and data dictionary](../data-model.md)** · Previous: [Data outside the database](outside-the-database.md)
