# Diagnostics and maintenance

**[User guide](../user-guide.md)** · Previous: [Plex](plex.md) · Next: [Working with the automation server](automation-server.md)

BeatNeat has read-only health checks you can run without opening the window, local crash reports,
a Safe Mode for isolation, verified database backups, a network-share check and update checks
against GitHub. None of them changes your music files.

## Health checks from the command line

The minimal support CLI inspects application-owned state without launching Qt:

```powershell
uv run beatneat doctor
uv run beatneat integrity-check
```

- Without a live WAL, both commands open the existing inventory database through SQLite's immutable
  read-only mode. With committed live-WAL state, they copy a stable database/WAL pair into a
  temporary directory and open that snapshot read-only.
- They never create source SQLite sidecars, migrate the schema, inspect media or print the database
  path. Malformed schema revisions fail without being echoed.
- `doctor` treats a database that is not yet initialized as a healthy fresh install.
- `integrity-check` returns a nonzero status when the database is missing, corrupt, unreadable,
  unversioned or otherwise fails closed.

| Command | What it does |
|---|---|
| `beatneat doctor` | Inspect application health without changing durable state. |
| `beatneat integrity-check` | Run a read-only integrity check on the application database. |
| `beatneat database-backup --output <file>` | Create and verify a committed application database backup. |
| `beatneat automation status --full-integrity` | Run SQLite's full integrity check on the live database through a read-only connection. |
| `beatneat database-restore --input <file> --confirm-restart` | Validate a backup and schedule it for restoration at the next start. |
| `beatneat automation restore-apply` | Apply a scheduled restore, and a scheduled compaction, now (exit 0: applied or none scheduled; 1: postponed; 2: failed). |
| `beatneat smb-check --root <UNC path> [--timeout <seconds>]` | Read-only reliability probe of a network share (below). |
| `beatneat update-check` | Check for a release at once (below). |
| `beatneat --safe-mode` | Start the window in Safe Mode (below). |

## Crash reports and Safe Mode

An unhandled exception creates one bounded local JSON crash report with the version, the exception
type and basename/function/line traceback frames. Exception messages, local variables, credentials
and full paths are excluded. After an unclean exit, the next launch shows a recovery notice.
**Settings > Updates and diagnostics > Diagnostics and maintenance** can export or clear the local report.

Start with `beatneat --safe-mode` when you need isolation. Safe Mode lasts for the session only
and disables online lookup, automatic processing, saved-settings changes, media and Undo writes,
Recycle Bin actions and backup pruning.

## Diagnostic logging

**Settings > Updates and diagnostics > Diagnostics and maintenance > Diagnostics > Enable redacted diagnostic logging**
(`diagnostics_enabled`, on by default) keeps `beatneat.jsonl` in the application's log folder
(1 MiB by default, with three older files). Under **Advanced > Diagnostics log**,
**Size per log file** sets the rotation point from 256 to 8192 KiB. Older files keep
their size until they rotate out. Choose **Preview log summaries** before sharing.
It shows up to 500 recent summaries without names, paths, keys or setting values.
It sends nothing. Keep the original files private.

The log records the desktop's start and close, every workflow activity
Activity records (operation, event, file and message) and the names of the settings each Save
changed. Secret-looking fields are redacted. Crash reports never include the raw logs.

## Responsiveness monitor

**Settings > Updates and diagnostics > Diagnostics and maintenance > Responsiveness monitor** (`responsiveness_monitor_enabled`,
off by default) helps find out why the window felt slow. While it is on, each time the window does
not answer for longer than **Responsiveness monitor: log stalls over**
(`responsiveness_monitor_threshold_ms`, 200 ms) one line goes to `responsiveness.jsonl` in the same
log folder (2 MiB, with one older file): when it happened, how long it lasted and where the program
was (code locations only, never a file of your library or a value). Both settings belong to this
computer; settings profiles do not carry them. Turn it on while you look into a slow window and off
again afterwards.

## Database backup and restore

The desktop keeps its list layouts in `list-layouts.json` in the local application data folder.
Database backups contain the database. Copy the layout file separately to move the list layouts.

**Settings > Updates and diagnostics > Diagnostics and maintenance** creates a verified
application-database backup and stages a restore. A read-only desktop can create a backup while
the server writes. A backup also remains available if start-up recovery failed and the database
can still be read. Wait for any running start-up recovery to finish before creating it. To
schedule a restore from Settings, take over writing first.

Find **Database backup** in **Settings > Updates and diagnostics > Diagnostics and maintenance**.
It saves BeatNeat’s records. For copies of music files, follow the link to **Backups and recovery**.

- **Back up…** checks space before copying and warns when the destination shares
  the database disk. Activity shows the destination, the amount copied and the estimated time
  left. Each backup reads one committed SQLite snapshot, even when the writer commits more
  changes during the copy. SQLite retains the WAL pages needed by the snapshot until copying
  finishes. **Checking the copy** reports when the integrity check can delay Cancel. Cancel
  discards the partial copy. If BeatNeat cannot save a backup, check the folder and reason
  shown in Settings. Choose a folder you can write to with enough free space for the copy.
- **Database backup failed** stays beside the button with the reason. **View details** opens
  the message for copying. **Try again** lets you choose a destination and confirm a new attempt.
  **Last verified backup** describes a separate successful copy. **Settings saved just now**
  confirms only your settings.
- Home shows the backup in progress and updates its backup record when the verified copy is
  available. A verified backup made here counts wherever you saved it.

- **Restore…** checks free space for the staged copy and for the rescue backup
  it will need at the next launch. Activity shows bytes and the estimated time left during
  checksum and copy work. Cancel removes the partial staging copy. A replacement plan supersedes
  its old staging copy only after the new copy has been verified and the plan saved.
- The app checks for unused restore copies at start-up. **Review unused restore copies…** lists
  them by name and size and asks before moving them to the Recycle Bin. It leaves the scheduled
  restore alone.
- If the server restarts before it records a maintenance outcome, Activity shows the interrupted
  outcome and points to Settings for the result.
- At the next launch, the app revalidates the staged backup. The current state is saved as
  `inventory-before-restore-<UTC>.sqlite3` before the replacement. If another program has the
  database open, or changes it while that copy is made, the current database stays complete and
  the restore stays scheduled for the next launch. BeatNeat keeps that copy. You can remove it in
  [Database size](activity-undo-and-recovery.md#the-copies-beatneat-made-of-its-database).
- A scheduled restore is applied by the desktop at its start, by the automation API or MCP server
  when it starts (before it opens the database), and by `beatneat automation restore-apply` with
  nothing running. Each applies it only while no other BeatNeat process holds the writer lease;
  otherwise it postpones the restore and says so (a server prints it and reports it as
  `database_restore` in its status).
- Backups, compacted copies (`maintenance.database.compact`) and restores may sit on a network share
  or a mapped drive; a compacted copy's missing folder is created.

> [!NOTE]
> Your music files are not part of these backups. They hold the application database only.

## Follow maintenance in Activity

Activity shows running maintenance jobs and their results. A read-only window sends the outcome
to the local automation server when it holds writing. If the writer cannot record a failure, its
notice points to the result in Settings. The diagnostics log records the start and outcome when
redacted logging is on. A finished job shows a corner message, with **Open
folder** for a verified database backup. Windows notifications follow the existing notification
setting and appear for long jobs that finish while the window is in the background.

When another job blocks a maintenance action, Settings names it beside the unavailable control.
The control becomes available again when the blocking job finishes.

## Checking a network share

```powershell
uv run beatneat smb-check --root "\\nas\music"
```

`smb-check` writes a bounded, read-only reliability report. It checks enumeration and reconnection,
readable prefixes, identity changes, case collisions, path length and latency, without creating or
changing share entries. The parent process terminates the worker if an operating-system SMB call
exceeds the timeout.

## Update checks

BeatNeat checks GitHub for a newer release on its own, as
**Settings > Updates and diagnostics > Updates > Update checks** (`update_check_schedule`) says:

| Choice | When it checks |
|---|---|
| **Daily** (default) | At start when the last check is older than 24 hours, then every 24 hours while it runs. |
| **Weekly** | The same with seven days. |
| **At each start** | Once at each start. |
| **Only when I check** | Only when you press **Check now** in **BeatNeat updates** or run `beatneat update-check`. |

- The desktop and the automation API server both schedule checks and share one record of the last
  check (in the application's data folder), so a restart does not check again.
- A scheduled check runs in the background about ten seconds after the window opens. It never blocks
  the window, a running job or a maintenance action; while one runs it waits and tries again in five
  minutes.
- A failed check only changes the status line under the update buttons (no dialog) and is retried
  after 15 minutes, then 30, 60 and so on, at most six hours apart.
- Safe Mode runs no scheduled check. **Check now** in **BeatNeat updates** and `beatneat update-check`
  always check at once.

**Releases to check** (`update_check_releases`) decides what a check reports:

- **Pre-releases too (announced only)**, the default, reports the newest release, pre-releases
  included. For a pre-release, you get a link to the release page only.
- **Final releases only** reports only final releases.

When a check finds a newer release, a notice appears in the activity strip at the bottom of the
window (select it to open the update controls), and **Release page** opens the verified GitHub
page. To install it, follow [Upgrading BeatNeat](../beatneat-upgrade.md).

> [!IMPORTANT]
> BeatNeat never downloads or installs a new version of itself automatically. A newer installer is
> offered only when its GitHub release is final and immutable, the asset has a SHA-256 digest, and GitHub reports
> a build attestation for the BeatNeat repository. The checker and guided installer verify
> the repository ID for each offered download whether GitHub spells the name as `beatneat`
> or `BeatNeat`. This check contacts only GitHub's API (`api.github.com`). It sends
> the application's version and no library data. SQLite has
> [a check of its own](#the-bundled-sqlite-library).
> **Network privacy** (online lookup) governs the music providers, not this check.

## The GitHub token (optional)

Update checks normally need no token: GitHub answers anonymous checks for a public repository. A
token is needed only when GitHub does not show the repository to an anonymous client (for example
while it is private). A check then reports "No release is visible on GitHub …; add a GitHub token".

To create a token on GitHub:

1. Open **Settings > Developer settings > Personal access tokens > Fine-grained tokens** and choose
   **Generate new token**.
2. Choose your own account as the resource owner. For a public repository, **Repository access:
   Public repositories (read-only)** is enough; otherwise choose **Only select repositories** and
   select **DanTheRealMan/beatneat**.
3. **Repository permissions: Contents: Read-only** (**Metadata: Read-only** is added with it), no
   other permission, and an expiry you choose. Such a token can read the repository, its source
   included, and change nothing; BeatNeat reads only the releases.

Then store it in BeatNeat:

1. Open **Settings > Updates and diagnostics > Updates > GitHub token** and press **Change…**.
2. Paste the token into the hidden field, press OK and **Save settings**. Saving a new token makes a
   scheduled check due at once.

How the token is kept and used:

- It is kept in Windows Credential Manager. The setting (`github_credential_ref`, machine-local)
  holds only the reference `keyring:beatneat/github`. The token is never shown, exported in a
  settings profile or logged.
- Every update check (scheduled or **Check now** in **BeatNeat updates**, the API server's and
  `beatneat update-check`) sends it to `api.github.com` only.
- A scripted setup saves a reference of the form `keyring:<service>/<name>`. A value such as
  `keyring:beatneat` is refused because it lacks the name. Enter the token in **Change…**.
- If GitHub refuses the token (expired, revoked or without access to the repository), its rate limit
  is reached, or the token cannot be read, the status line under the update buttons says so (no
  dialog) and the check is tried again later. A refused token shows **Rejected**. Replace it with
  **Change…**.
- **Remove Token** removes it from Windows Credential Manager after a confirmation (then
  **Save settings**); update checks are then anonymous. Revoking the token on GitHub ends its use at
  once.

From a terminal:

```powershell
uv run keyring set beatneat github
uv run beatneat automation call settings.update --input '{"changes": {"github_credential_ref": "keyring:beatneat/github"}}'
```

## The bundled SQLite library

BeatNeat ships a current SQLite library of its own (see [data safety](../data-safety.md) for why).
On **Settings > Updates and diagnostics > Updates**:

- **SQLite library** (`sqlite_library`, this computer only): the bundled current SQLite (default),
  or Python's own. A change applies after a restart.
- **SQLite updates** (`sqlite_auto_update`): *Check and update automatically* (default) checks
  SQLite's releases and installs a verified newer bundled SQLite for the next start; or notify only;
  or never.
- The Maintenance area shows the running SQLite and **Check now** in the **SQLite** row, and the Activity strip
  shows a SQLite notice when an update is ready or available.

**See also:** [Privacy](../privacy.md) · [The application database](../data-safety.md#the-application-database) · [Testing, CI and release](../testing-ci-release.md)

**[User guide](../user-guide.md)** · Previous: [Plex](plex.md) · Next: [Working with the automation server](automation-server.md)
