# Maintenance, settings and updates

**[Automation](../automation.md)** · Previous: [Playback and track links](playback-and-track-links.md) · Next: [Operation reference](../automation.md#operation-reference)

Settings and their rules, the cache, backups and the database, the bundled SQLite and update checks.

## Test a stored credential

- HTTP `POST /v1/settings/credentials/test` with `{"provider":"discogs"}`
- MCP `settings_credentials_test(provider="discogs")`
- CLI `beatneat automation call settings.credentials.test --input '{"provider":"discogs"}'`

Use the provider identifier only. The service uses the host's saved settings and its
system credential store. The result contains a `provider`, a `status` and a plain
`message`. Checks use the provider's rate limit. A Navidrome check verifies support, key
ownership and scan permission, then reads the scanner state. Other providers send at most one
request.

A test follows the network rule of the feature that uses the key. Identification and
recognition keys follow Network privacy. Media servers follow their Enabled switch.
AI keys follow the Assistant's switch or an AI evidence feature that uses the
provider. Plex and GitHub follow no switch. A blocked test returns
`network_disabled` with the reason and sends nothing. AudD uses the read-only prepaid
balance route. See [Test a stored key](../user-guide/providers-and-accounts.md#test-a-stored-key).

## Logic decisions as settings

Logic decisions are selectable settings where possible: for example, by default a pre-1970
single's store graphic does not replace the current cover, and a stale reviewer decision does not
hold its track. Business rules, the audit of every rule and its setting or reason:
[logic decisions and their settings](../business-logic.md#logic-decisions-0771),
[the single search](../business-logic/artwork-and-covers.md#single-search-0771). Every setting is read and written with
`settings.get` / `settings.update` (HTTP `GET`/`PATCH /v1/settings`, MCP `settings_get` /
`settings_update`, `automation call settings.get|settings.update`).

The portable setting `external_edit_response` takes `skip` (default), `rescan` or `ask`.
For example, send `{"changes":{"external_edit_response":"rescan"}}` to `settings.update`.
When a tool reports an external edit, the refused item keeps its reason. With `rescan` its
`external_edit` includes `requires_preview` and the observed `differences`, or `unread`
if the comparison failed. With `ask`, callers get the request without a second read.
Leave that file out until the person requests another preview. No response approves a file.

Use the same setting from the CLI, HTTP API and MCP. Inspect each item even when the run
finished. Full Auto includes skipped songs in its items. Rename, artwork and independent
tag-only Bulk Apply can return `refused` rows with `reason` set to `source_changed`.
Conversion, Sound and Library removal keep their per-file failures. Undo can report a
comparison against the file BeatNeat wrote. Keep any recovery message alongside it.
Use the original service session for preview and execution. If the service cannot prove
the remaining choices or the files share an operation, preview the group again.

| Setting | Values (default first) | Where it shows |
|---|---|---|
| `full_auto_store_graphic_cover` | `keep_current`, `never_embed`, `embed`, `hold` | `library.full_auto.execute` items `artwork_store_graphic` (`kept_current`, `not_embedded`, `embedded`, `held`), `artwork_store_graphic_provider`; event `artwork_store_graphic`; result `store_graphic_cover_counts`; `held` also sets `requires_attention` and `artwork_retry_required`. The preview binds a value other than `keep_current` in `preview.settings` |
| `reviewer_decision_stale_route` | `ordinary`, `ordinary_attention`, `hold` | Items' `reviewer_decision.stale_route`, `stale_reason`, `message` (and a warning) for a stale decision that did not hold; result `reviewer_decision_stale_not_held_count`; `hold` keeps the outcome `reviewer_decision_stale` |
| `reviewer_decision_pending_attention` | off, on | `reviewer_decision_pending` items' `requires_attention` |
| `full_auto_keep_live_remix_sources` | on, off | Off: no `kept_source_version` outcome; the track stays in Review |
| `full_auto_album_folder_min_tracks` | 3 (2-20) | When a held track of an album folder is `verified_as_is` |
| `plex_merge_sync_album_splits` | on, off | Off: `plex.sync.preview` binds `merge_album_splits: false`; the sync's `album_split_repair` reports each split `merge_disabled` and the exact cohorts are skipped (`album_consolidation_skipped_items`) |
| `artwork_discogs_single_requests` | 3 (1-6) | How many Discogs searches an artwork discovery of a single may make |
| `artwork_discogs_single_eps` | `after_singles`, `with_singles`, `never` | The order of the Discogs single releases a discovery offers |
| `artwork_discogs_single_offer_reissues` | off, on | Reissues among them (with a known year) |
| `artwork_discogs_single_offer_undated` | on, off | Undated releases among them (only when nothing dated is found) |
| `artwork_discogs_single_year_window` | 2 (0-10) | Later pressings left out |
| `artwork_discogs_single_countries` | `US, UK` (at most 8 Discogs names) | The countries ranked first after the release's own |

**Retired setting.** `reviewer_decision_stale_holds` is retired in favour of
`reviewer_decision_stale_route`: a saved settings document that carries it is read with the
default `ordinary` and the next save drops the field; `settings.update` with it is refused (HTTP 400
or a tool error naming `reviewer_decision_stale_route`); in an older settings profile `false`
imports as `ordinary` and `true` keeps the current value.

## Try rules

Use `beatneat automation call settings.try_rules --input-file trial.json`,
`POST /v1/settings/try-rules` or MCP `settings_try_rules` with the same arguments.
For example, put the following in `trial.json`, using two Library record IDs.

```json
{"record_ids": [12, 17], "changes": {"original_album_policy": "earliest_release"}}
```

Pass 1 to 24 distinct positive IDs and an optional object of draft settings. The response lists
`tracks` in request order. Each side (`saved` and `draft`) gives the album, artist, cover size
check, file name and local Plex group with the deciding rules. For a single proven group,
`keepers` lists the winning IDs and factors under both sets of rules. A missing track stays in
the list and prevents ranking a partial group. Null means unknown.

[Try rules](../user-guide/settings.md#try-rules) uses saved evidence only. It never starts an
audio check, contacts a provider, saves the draft or prepares a file operation.

## Rule conflicts

**Rule conflicts.** The settings must not be able to configure rules that contradict each other.
`settings.conflicts` (read-only; HTTP `POST /v1/settings/conflicts` with an optional `changes`
object, MCP `settings_conflicts`, terminal `beatneat automation call settings.conflicts
--input-file changes.json`) returns:

- `precedence` (per decision: `release`, `album_artist`, `artist_spelling`, `date`; tiers with
  their `name`, `rules` and `reason`, earlier wins);
- `conflicts` (`id`, `kind`: `precedence` / `inert` / `unresolvable`, `decision`, `rules` with each
  rule's `rule`, `setting` and `value`, `winner`, `precedence`, `resolution`, `example`);
- `counts`, `unresolvable`, `update_policy`, `decision_evidence` and `summary`;
- with `changes`, also `change` (`refused`, `introduced`, `policy`).

Rules are named as Settings shows them: a conflict rule's `rule` and the `winner` are rule names,
and a tier's `rules` list rule names (an entry that is not a named rule, such as "override" or
"Catalog genre", stays as its text). The `precedence`, `resolution`, `example`, tier `reason` and
`summary` texts name rules the same way.

**Refused changes.** `settings.update` refuses (HTTP 400, terminal exit 2, MCP tool error) a change
that introduces an unresolvable conflict while `rule_conflict_updates` is `refuse_unresolvable`; a
conflict stored before the change is not held against it. `settings.profile.preview_import` adds
`rule_conflicts` (what the profile would introduce) and `settings.profile.apply_import` refuses such
a profile the same way. The conflicts in `rule_conflicts` (`settings.update` and
`settings.profile.preview_import`) have the shape of `settings.conflicts`' `conflicts`, rules by
name.

**A confirmed import.** The `confirmation_id` of `settings.profile.preview_import` holds for the
saved settings it was made with. Once they changed, `settings.profile.apply_import` refuses it and
changes nothing: preview the file again. An import and a named profile take effect at once, like
`settings.update`.

**Evidence of a conflict.** Research proposals two rules disagreed on carry evidence `kind`
`rule_conflict` (source "BeatNeat rules", weight 0, the rules and the winner) and the
informational mark `two rules disagreed; the precedence decided (rule_conflict) v1`
(`rule_conflict_evidence` = `record`); the spelling audits' items carry `rule_conflict` (`kind`,
`rules`, `winner`, `summary`). Both name the rules: the evidence reads "Rules A, B and C
disagreed; C won by precedence: …" with each rule's name, and the item's `rules` and `winner` are
rule names. Evidence stored by earlier versions keeps its text; the desktop shows rule names for
both.

## Database maintenance on shares and headless restore

**Network paths.** `Path.resolve` turns a mapped drive (`M:`) into its UNC path, and
`Path.as_uri` of a UNC path names the server as the URI's authority (`file://nas/music/...`),
which SQLite refuses; a read-only check of a database on a share would then fail (a compaction to a
share would write a sound copy, report "The compacted copy failed its integrity or schema check"
and delete it, and a restore or backup validation from a share would fail the same way). Every
SQLite URI therefore keeps the server in the path (`file:////nas/music/...`) and encodes `#`, `?`
and `%` in folder names; validation keeps a mapped drive letter as it is.

**Compaction targets.** A missing target folder is created with its parents (the result's
`created_folders`; removed again when the copy fails); the free-space check measures the nearest
existing folder. On a filesystem without hard links the app tries a rename that refuses an
occupied name. Where that is unavailable it creates a new file exclusively, writes through that
handle and verifies the bytes. If another file takes the name, the app leaves it in place.

**A scheduled restore on a headless server.** `maintenance.database.restore` stages a verified copy
that replaces the database "at the next start": the desktop, `automation api` and `automation mcp`
(not `--client` or `--playback-only`) apply it before they open the database, only while no other
live process holds the writer lease:

| Start finds | What happens | Reported |
|---|---|---|
| No restore scheduled | Nothing | `database_restore.startup.status` `none` |
| A restore, no other live writer | After merging its write-ahead log, BeatNeat saves the current database as `inventory-before-restore-<time>.sqlite3` in the data folder. It rechecks the current database before replacing it with the staged copy. | `applied`, `rescue_backup`, `restored_sha256`; stderr |
| A restore, another live process holds the writer lease (a desktop, another server) | Nothing is replaced; the restore stays scheduled | `postponed`, `holder`; stderr |
| A staged copy that no longer validates | The current database is kept | `failed`, `error`; stderr |

If the write-ahead log cannot be merged, the restore stops. BeatNeat reports damage only when
SQLite returns `SQLITE_CORRUPT` or `SQLITE_NOTADB`, including their extended codes. Other errors
can mean that the file is open elsewhere or cannot be written.

`system.activity` and `GET /v1/status/busy` report `database_restore`: `scheduled` (the plan file
now: `sha256`, `schema_revision`, where it `applies`) and `startup` (above; `null` in a process
that is not a server start). `automation call` and `automation status` never apply a restore.

With nothing running (after `automation drain`), the terminal applies it:

```powershell
uv run beatneat automation restore-apply --json
```

**A scheduled compaction** (0.8.36: `maintenance.database.compact` with `at_next_start`, or the
desktop's Make the database smaller…) is applied at the same starts, after a scheduled restore, but
only while no other connection of any process has the database open (SQLite's exclusive lock; a
desktop beside the server counts):

| Start finds | What happens | Reported |
|---|---|---|
| A compaction, nothing else has the file open | `VACUUM INTO` beside the database while nothing can write, the copy checked (`quick_check`, the schema revision, every table's row count), the current file renamed `inventory-before-compaction-<time>.sqlite3` (kept unchanged) and the copy renamed into its place | `database_restore.startup.compaction.status` `applied`, `receipt` (`before_bytes`, `after_bytes`, `kept_as`, `rows`, `seconds` …); stderr |
| Another process has the file open, or holds the writer lease, or the drive lacks one copy's space | Nothing is written; it stays scheduled | `postponed`, `holder` or `error` |
| A copy that fails its check | The copy is removed, the database kept, the plan dropped | `failed`, `error` |

`database_restore.compaction` reports the plan (`expected_bytes`, `required_free_bytes`, where it
`applies`); `maintenance.database.compact` with `cancel_scheduled` removes it.

## Making the database smaller (compressed storage)

The database's largest records are stored compressed, losslessly, and each fingerprint once
(setting `database_compression`, `on` by default): the file and artwork change
journals, provider results, the provider cache, fingerprints and the review and artwork execution
snapshots. Every value reads back byte for byte as it was written, so every result of every
operation is unchanged. Two operations convert the rows stored before (generic: MCP
`operation_call`, `POST /v1/operations/<operation>`, `automation call <operation>`):

| Operation | What it does |
|---|---|
| `maintenance.database.compress.preview` | Read-only. Per table (`tables[]`: `name` (what `tables` takes), `table`, `column`, `label`, `rows`, `sampled_rows`, `already_converted_share`, `convertible_share`, `stored_bytes`, `expected_bytes`, `expected_saving_bytes`), the database file (`database.file_bytes`, `used_bytes`, `freelist_count` …), `expected_saving_bytes`, `expected_file_bytes_after_compact`, `estimated_seconds` and the `confirmation_id`. Arguments: `tables` (target names; default all), `sample_rows` (20-5,000, default 2,000), `chunk_rows` (50-5,000, default 500). |
| `maintenance.database.compress.execute` | Converts in chunks of `chunk_rows`; each value is compressed, decoded and compared in memory, written only where the row still holds exactly that text, and read back and compared before the chunk commits. Arguments: `confirmation_id`, `tables`, `chunk_rows`. Result: per table `rows_examined`, `rows_converted`, `rows_kept`, `rows_changed_meanwhile`, `bytes_before`, `bytes_after`, `bytes_saved`; `cancelled`, `status`. Refused while `database_compression` is `off`. |

Submitted with `operations.runs.submit`, the execute reports `progress` against every row of the
chosen tables and stops between chunks for `operations.runs.pause`, `operations.runs.cancel`
and a drain; `operations.runs.resume` runs it again, and converted rows are skipped. It is in no
lane: a media write waits at most one chunk's transaction. The file keeps its size until a
compacted copy replaces it, at the next start (0.8.36):

```powershell
# 1. A verified backup first (the conversion is lossless, but back up before any large change).
uv run beatneat automation call maintenance.database.backup '{"destination": "D:\Backups\inventory.sqlite3"}'
# 2. Preview, then submit the conversion as a run with the preview's confirmation_id.
uv run beatneat automation call maintenance.database.compress.preview '{}'
uv run beatneat automation call operations.runs.submit '{"operation": "maintenance.database.compress.execute", "arguments": {"confirmation_id": "<id>"}}'
# 3. Schedule the compaction, then restart with nothing else open (drain, stop the desktop).
uv run beatneat automation call maintenance.database.compact '{"at_next_start": true}'
uv run beatneat automation drain
uv run beatneat automation restore-apply --json   # or start the server: it applies it first
```

The start writes the copy while nothing can write, so it holds everything written up to the
restart, and the database's drive needs room for one smaller copy (the previous file is renamed,
not copied). Until 0.8.36 step 3 wrote the copy while the server ran (`destination`) and scheduled
it as a restore: what was written after the copy was lost at the swap, and the start first made a
full rescue copy of the larger file. A copy elsewhere (`destination`) still works for an archive.

Tools that read the database directly: since migration 0094 (0.8.36) no CHECK constraint, index or
view calls an application function (the file journal's application test runs in its insert
trigger), so `PRAGMA quick_check`, `integrity_check`, `VACUUM INTO` and the sqlite3 tool work
without BeatNeat on a read-write connection, which evaluates every CHECK constraint (a
read-only connection, like `beatneat integrity-check`'s, checks the pages and b-trees and skips
the CHECKs). Writing a journal row needs the application's functions, which its triggers call
(`beatneat.db.engine.register_sqlite_validation_functions`). To read
a compressed value's text, register `mp3_cleaner_document` on the connection
(`beatneat.db.compressed_text.register_sql_function(connection)`) and read a journal payload as
`COALESCE(payload_document, mp3_cleaner_document(payload_compressed))`, any other compressed column
as `mp3_cleaner_document(<column>)`, and a file's fingerprint with
`compressed_text.inventory_fingerprint_sql()`.

## Scheduled update checks

Update checks run on a schedule, not only when asked. The rules are in [How BeatNeat works:
update checks](../business-logic/operations-providers-and-performance.md#update-checks-0772).

**Settings** (`settings.get` / `settings.update`):

| Setting | Default | Choices |
|---|---|---|
| `update_check_schedule` | `daily` | `on_request` (only explicit checks), `startup` (once per start), `daily` (at start when the last completed check is older than 24 hours, then every 24 hours), `weekly` |
| `update_check_releases` | `prerelease` | `prerelease` (the newest non-draft release by version; a pre-release is announced only), `final` (GitHub's `/releases/latest`) |

**Who checks.** The desktop and the automation API server (`beatneat automation api`) schedule
checks while they run. The server's scheduler is a daemon thread: its first decision waits 30
seconds after start, it re-reads the settings at least every 15 minutes (a `settings.update` of
either setting wakes it at once), it checks nothing while the server drains (`system.drain`), it
never takes or holds the database writer lease, and it is stopped before the server exits. It
prints one line on stderr when a check finds a newer release or fails. The MCP server and the
terminal do not schedule; they read the shared state.

**State.** One record per release channel in `update-check-state.json` in the application's data
folder (the folder of the database), written atomically and shared by every process of the user:
a check any process completed (scheduled or explicit) counts, so a restart does not check again.
A failed check is retried after 15 minutes, doubling per consecutive failure to at most six
hours, never before its regular time.

**`system.update_status`** (read-only, no network; HTTP `GET /v1/system/update-status`, MCP
`system_update_status`, terminal `beatneat update-check --status`) returns `schedule`,
`releases`, `current_version`, `scheduler` (`running`, `where`, `started_at`, `checks_run`,
`last_outcome`; `running: false` in a process that does not schedule), `last_check_at`,
`last_check_trigger` (`scheduled` or `manual`), `last_attempt_at`, `last_result` (the
`system.update_check` document), `update_available` (a verified installer for a version newer than
the running one), `newer_release` (`version`, `prerelease`, `release_url`, `installer_offered`;
`null` when nothing newer than the running version is known), `last_failure` (`at`, `kind`,
`consecutive_failures`, `cause`: the sentence of a token or rate-limit failure), `next_check_at` and
`next_check_reason` (`interval`, `never_checked`, `retry_after_failure`, `startup`, `startup_done`,
`at_next_start`, `on_request`, `token_changed`), `state` (`ok`, `missing`, `unreadable`), `network`
(the privacy note) and `authenticated`.

**`system.update_check`** results add `prerelease` (whether the newest release is a GitHub
pre-release) and `channel`; the status is `current`, `no_release`, `update_available` (a verified
installer: `installer_url`, `installer_sha256`, `attested`), `prerelease_available` (a newer
pre-release, `release_url` only) or `untrusted` (a newer release whose page or installer could not
be verified: no link), and `authenticated` (whether the GitHub token was sent).

**Privacy.** An update check contacts only GitHub's API (`api.github.com`) and sends no library
data (its User-Agent names the application version; it sends the GitHub token when one is
configured). Network privacy (`online_lookup_enabled`), the consent for music-provider lookups,
does not govern it; `update_check_schedule: on_request` stops the scheduled checks. Nothing is
ever downloaded or installed.

<a id="update-check-github-token"></a>

### The GitHub token

While the repository is private, GitHub answers an anonymous `/releases` and `/releases/latest`
with 404, so without a token every check reports "No release is visible on GitHub: the repository is
private (or no release is published yet); add a GitHub token …" (status `no_release`).

| | |
|---|---|
| Setting | `github_credential_ref` (machine-local, default `null`): a keyring reference such as `keyring:beatneat/github`; never the token. `settings.update` accepts `keyring:` references and `null` (400 otherwise) and refuses `github_token`. Not in settings profiles. |
| Token to create | On GitHub, Settings > Developer settings > Personal access tokens > Fine-grained tokens: resource owner DanTheRealMan; repository access: only DanTheRealMan/beatneat; repository permissions: Contents: Read-only and Metadata: Read-only; nothing else. |
| Storing it | Desktop: Settings > Updates and diagnostics > Updates > GitHub token > Store Token…, then Save settings. Terminal: `uv run keyring set beatneat github`, then `beatneat automation call settings.update --input '{"changes": {"github_credential_ref": "keyring:beatneat/github"}}'`. |
| Removing it | Desktop: Remove Token (after a confirmation), then Save settings. Terminal: `uv run keyring del mp3-cleaner github` (the entry of 0.9.0 and earlier, if there is one), `uv run keyring del beatneat github`, and `settings.update` with `"github_credential_ref": null`. Revoking it on GitHub ends its use at once. |
| What is sent | `Authorization: Bearer <token>` on the requests whose URL is exactly `https://api.github.com/...` (the release list or `/releases/latest`, and the attestation lookup); never to another host; never on a redirect (the transport refuses redirects; the client accepts an answer only from the URL it asked). |
| Who uses it | Every check, through one resolver path read when the check runs: the desktop's scheduled and explicit checks, the API server's scheduler, `system.update_check` (any interface) and `beatneat update-check`. Storing or removing it (and saving) makes a scheduled check due (`next_check_reason` `token_changed`); a `settings.update` of the reference wakes the server's scheduler. |
| Answers | Token and 404: the token does not grant access to the repository (or no release is published). Token and an empty list: "No published release is available yet (checked with the GitHub token)." |
| Failures (named, retried with the backoff; a configured token is never replaced by an anonymous check) | `token_refused` (HTTP 401/403 with the token: "The GitHub token was refused …; replace it"), `rate_limited` (429, or a 403 with `X-RateLimit-Remaining: 0` or `Retry-After`), `credential_unavailable` (the credential store cannot be read), `credential_missing` (nothing stored for the reference), `token_invalid` (the stored value is not a GitHub token), `unavailable` (0.8.34: no network, a GitHub outage, a redirect the check never follows because the repository moved or is not public yet, or another HTTP error: "GitHub answered HTTP 503: GitHub is unavailable for now; the check is tried again later."). HTTP: 502 (`token_refused`, `rate_limited`) or 503 (the others) with `{"detail": {"error": "update_check_<kind>", "message": "<cause>"}}`; terminal: exit 2 and `update check: unavailable: <cause> [<kind>]`; MCP: the tool fails with the same `status`, `error` and `message` in its text (0.8.34) and `system_update_status` carries `last_failure.cause`; desktop: "Update check unavailable · <cause>". |
| Never | The token is never shown, logged, stored in settings, profiles, the update-check state, diagnostics or crash reports, or returned by an interface: results say `authenticated`, `system.update_status` says `authenticated`. |

## The bundled SQLite

**The bundled SQLite.** `system.sqlite_status` (HTTP `GET /v1/system/sqlite-status`, MCP
`system_sqlite_status`, terminal `beatneat update-check --sqlite --status`) returns:

- `running` (`sqlite_version`, `library`, `module`, `package`, `package_version`,
  `package_location`, `python_sqlite_version`, `fallback_reason`, `self_test`);
- `library` (the full activation document: `requested`, `requested_source`, `saved_choice`,
  `pending_restart`, `staged`, `rollbacks`, `minimum_sqlite_version`);
- `latest_sqlite`, `latest_package`, `installable_package`, `sqlite_newer_than_running`,
  `package_update_available`, `staged_for_next_start` and `restart_needed`;
- `auto_update`, `schedule`, `install_kind` (`source` / `packaged`) and `scheduler`;
- `last_check_at`, `last_check_trigger`, `last_attempt_at` and `last_failure`;
- `last_update` (`version`, `outcome`: `staged`, `deferred_writes`, `notify_only`, `packaged`,
  `self_test_failed`, `integrity_failed`, `network_failed`, `install_failed`; `at`, `detail`);
- `next_check_at`, `next_check_reason`, `state`, `notice` and `network`.

`system.sqlite_update_check` (generic only; terminal `beatneat update-check --sqlite`) checks now
and returns `result`, `stage` and `status`; from the terminal an update is staged only while no
process holds the writer lease. `system.status`, `system.capabilities` and `system.update_status`
add `sqlite`. The API server runs the SQLite monitor beside the update scheduler
(`update_check_schedule`; a draining server checks nothing; staging waits while a write runs).

Named profile operations use the same non-secret preferences as portable export.
`settings.profile.named.save` takes a snapshot of the current saved preferences under a unique
name. `settings.profile.named.list` lists profiles, the active baseline and settings that differ.
Supply a name to compare a different profile. Machine-local settings compare with their defaults.
`settings.profile.named.preview_load` shows the preferences a load would change. Pass its
confirmation ID to `settings.profile.named.load` to save the exact change and use the named profile
as the baseline. The preview is refused if preferences or the active baseline change before Apply.

**[Automation](../automation.md)** · Previous: [Playback and track links](playback-and-track-links.md) · Next: [Operation reference](../automation.md#operation-reference)
