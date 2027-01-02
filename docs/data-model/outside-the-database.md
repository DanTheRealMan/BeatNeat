# Data outside the database

**[Data model and data dictionary](../data-model.md)** · Previous: [How data is used](how-data-is-used.md) · Next: [Privacy and safety](privacy-and-safety.md)

Most of BeatNeat's data is in its database, but some is kept as files: small state files beside
the database, caches, logs, reports, backups and the recovery folder. Keys and tokens are in the
operating system's credential store. This page lists each place and what it holds.

## Contents

- [The settings](#the-settings)
- [The credential store](#the-credential-store)
- [The data folder](#the-data-folder)
- [Caches](#caches)
- [Logs and reports](#logs-and-reports)
- [Backups and the recovery folder](#backups-and-the-recovery-folder)
- [Files in your music folders](#files-in-your-music-folders)
- [See also](#see-also)

## The settings

The settings are not a separate file. They are one validated JSON document in the database's
`app_settings` table (the row `user-settings-v1`), beside the named profiles, the saved views and
the interface's remembered state ([`app_settings`](runs-settings-and-leases.md#app_settings) lists
every row).

- **Machine-local settings,** such as the backup directory and the folders of this computer, stay
  on it: a settings profile never carries them.
- **A settings profile** is a JSON file you export and import yourself. It holds no key, token or
  credential reference.
- **Environment variables** starting with `BEATNEAT_` can override a few start-up values, such
  as the database location, for servers and tests.

## The credential store

Keys and tokens are kept in the operating system's credential store: Windows Credential Manager on
Windows, and the platform's keyring elsewhere. BeatNeat stores each under the service `beatneat`
and a name such as `acoustid`, `discogs`, `plex`, `github`, `assistant-claude` or
`automation-api-token`.

BeatNeat 0.9.0 and earlier used the service `mp3-cleaner`. Those entries are copied when first
needed and stay for going back. A reference with the former name in saved settings means the same
key ([Where your keys are kept](../user-guide/providers-and-accounts.md#where-your-keys-are-kept)).

> [!IMPORTANT]
> The database, the settings, the logs and every export hold only a reference to a key, of the form
> `keyring:beatneat/<name>`, never the key itself. A key is read only when the request that
> needs it is sent, and it is never shown, logged or returned by an interface.

The automation API also publishes its current access tokens in files only your user account can
read, so local clients can find the server. Those files are written only when that protection can
be set and verified ([Privacy](../privacy.md#credentials) has the details).

## The data folder

The application data folder holds the database and the files that belong with it.

| File or folder | What it holds |
|---|---|
| `inventory.sqlite3` | The application database. `inventory.sqlite3-wal` and `-shm` are SQLite's working files while it is open. |
| `sqlite-library.json` and `sqlite-library/` | Which SQLite library to use, and a verified newer copy staged for the next start. |
| `reviewed-covers/` | The bytes of covers you reviewed, named by their SHA-256, so a cover you approved can be written even if its source stops answering. Bounded in size; the oldest go first. |
| `reports/` | Audit and repair reports, each a new file that never replaces another. |
| `manifests/` | Library manifests you export: each file's size and SHA-256, for checking a backup. |
| `inventory.sqlite3-permissions.json` | The numbers of the permissions that count now, so that Inbox folders may work by themselves. A backup of the database doesn't hold it, a restore removes it, and a copy of it doesn't count. After a restore, in a copied data folder or without this file, BeatNeat asks again. |
| `database-retention/` | Saved database-retention plans, between their preview and their execution. |
| `credentials.lock` | An empty file. BeatNeat's programs take turns with it when they change a saved key. |
| State files (`*.json`) | Small records of when something last ran or what is pending: the update check, SQLite updates, the accuracy report, the intake and manifest checks, the deep check-up, the overnight measurement of mood, tempo and key, Plex and mirror health, a scheduled database restore or compaction, and a server restart. |

> [!NOTE]
> A database backup made with **Create database backup…** is a separate, verified copy of the
> database that you place yourself. A restore is staged and applied at the next start, keeping a
> rescue copy of the current database ([Data safety](../data-safety.md#backup-and-restore)).

## Caches

The cache folder holds data that can always be rebuilt, so removing it loses only time.

- **The Plex path cache:** mapped Plex paths and rating keys for up to 30 days, with no token and
  no Plex metadata. Changing the Plex settings clears it.
- **Staged exports:** a saved view's export while it is written, before it is moved where you chose.
- **Playback:** temporary files for listening to a track or an excerpt.
- **The recovery memo:** which interrupted operations startup recovery already judged, so a
  start does not judge them again while nothing changed.
- **Start-up timings and the duplicates pattern snapshot,** used to measure and speed up later
  runs.

The provider cache is not here: it is the database's `provider_cache_entries` table.

## Logs and reports

| File | What it holds |
|---|---|
| `beatneat.jsonl` | The diagnostic log, when diagnostics are on: activity and the names of changed settings, with secret-looking fields redacted. |
| `crash-report.json` | One bounded local report of the last unhandled error: the version, the error type and the code locations, without messages, values or full paths. Never uploaded. |
| `responsiveness.jsonl` | Moments when the window was slow to respond, for diagnosing performance. |

**Settings > Updates and diagnostics > Diagnostics and maintenance** can export or clear the crash
report.

## Backups and the recovery folder

You choose one folder for both, in **Settings > Backups and recovery > Backups and Undo > Backup
directory**. Choose a folder outside your library.

- **Backups.** Every write first copies the original file here and verifies the copy, one folder
  per operation. Under the default **Backup strategy**, *Full file backup*, the copy is kept so
  the write can be undone; it is removed only when you clear backups.
- **Managed recovery.** Files BeatNeat removes (duplicate copies, unreadable files, replaced
  originals, quarantined folder images) are moved here, verified byte for byte, in folders such as
  `duplicate-recovery`, `filename-renames` and `lossless-conversion-recovery`. **Where removed
  local files go** can send local files to the Windows Recycle Bin instead.
- **Interrupted writes.** A staged copy that a crash left behind is kept in `interrupted-stage`
  until you decide what to do with it.

The journals in the database record which backup belongs to which write, so Undo and startup
recovery always know the exact file and its SHA-256.

## Files in your music folders

BeatNeat writes into your music folders only through a confirmed, journaled write:

- the music files themselves (tags, a new name or folder, a repair or a conversion);
- companion files on request: timed lyrics (`.lrc`), folder images (`Folder.jpg`), artist
  posters and NFO files that Plex reads;
- playlist files (`.m3u`, `.m3u8`) whose entries follow a renamed, replaced or removed file.

It never stores its own state in a music folder.

## See also

- [Overview](overview.md): where each kind of data lives.
- [Privacy](../privacy.md): the local data and the credentials, in full.
- [Data safety](../data-safety.md#backups-the-recovery-limit-and-undo): backups, the recovery limit
  and Undo.
- [Activity, Undo and recovery](../user-guide/activity-undo-and-recovery.md): the same from the
  app's side.

---

**[Data model and data dictionary](../data-model.md)** · Previous: [How data is used](how-data-is-used.md) · Next: [Privacy and safety](privacy-and-safety.md)
