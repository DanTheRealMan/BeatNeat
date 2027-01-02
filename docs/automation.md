# Automation: CLI, HTTP API and MCP

BeatNeat's library work is scriptable through three interfaces: the terminal
(`beatneat automation`), an authenticated loopback HTTP/OpenAPI API and a Model Context
Protocol (MCP) server for AI clients. All three call one shared service, so every operation has the
same arguments, safety checks, previews, confirmations, undo and audit trail on every interface and
in the desktop app. This page is for anyone who automates the library: it starts with quick starts,
then explains the safety model and runs, gives recipes and error handling, and ends with topic
guides and a reference of every operation generated from the code.

Back to the [documentation index](README.md). The rules behind each operation, and the settings that
govern them, are in [How BeatNeat works](business-logic.md); the code structure is in the
[developer guide](developer-guide.md).

> [!TIP]
> New to automation? [Using BeatNeat with AI](ai-and-cli-examples.md) starts with examples:
> connecting Claude Code, the Claude app or another AI app, what to ask it for each goal and which
> operations it calls, and ten command-line recipes.

## Contents

- [Overview](#overview)
- [Quick start](#quick-start): [terminal](#terminal-cli), [HTTP API](#http-api),
  [MCP](#mcp)
- [Authentication and the API token](#authentication-and-the-api-token)
- [Safety model](automation/safety-model.md): previews, confirmations, recovery and undo
- [Servers, clients and runs](automation/servers-clients-and-runs.md): the writer lease, drains, operation runs
- [Common recipes](#common-recipes)
- [Error handling](#error-handling)
- Topic guides: [Library](automation/library.md), [Review and Apply](automation/review-and-apply.md),
  [Full Auto, batches and tranche jobs](automation/full-auto.md),
  [Artwork and covers](automation/artwork-and-covers.md), [Duplicates](automation/duplicates.md),
  [Tags, names and identifiers](automation/tags-names-and-identifiers.md), [Plex](automation/plex.md),
  [Playback and track links](automation/playback-and-track-links.md),
  [Maintenance, settings and updates](automation/maintenance-settings-and-updates.md),
  [Genres over time](automation/genres-over-time.md)
- Reference: [operations](#operation-reference), [terminal](#terminal-reference),
  [HTTP API](#http-api-reference), [MCP](#mcp-reference), [interface parity](#interface-parity),
  [compatibility and version history](#compatibility-and-version-history)

## Overview

Every interface is a thin transport over `AutomationService`, which owns the operation catalog and
delegates to the same application services the desktop app uses. One SQLite database holds the
library inventory, research, decisions and journals; one process at a time holds its writer lease.

```mermaid
flowchart LR
  subgraph clients [Clients]
    desktop["Desktop app"]
    cli["Terminal<br/>beatneat automation"]
    http["HTTP API<br/>automation api"]
    mcp["MCP server<br/>automation mcp"]
  end
  service["AutomationService<br/>operation catalog, previews,<br/>confirmations, runs"]
  app["Application services<br/>scan, research, Review, Apply,<br/>Full Auto, artwork, duplicates, Plex"]
  db[("SQLite database<br/>one writer lease")]
  media[["Media files<br/>verified transactions"]]
  ext(("Providers and Plex"))
  cli --> service
  http --> service
  mcp --> service
  desktop --> app
  service --> app
  app --> db
  app --> media
  app --> ext
```

| Interface | Start it with | Best for | Reaches |
|---|---|---|---|
| Terminal | `beatneat automation call <operation>` | scripts, one-shot calls, local maintenance | one-shot catalog calls and an interactive AcoustID approval command |
| HTTP API | `beatneat automation api` | long-running automation, dashboards, other programs | every operation (`POST /v1/operations/{operation}`) plus typed routes |
| MCP | `beatneat automation mcp` | AI clients (stdio or loopback streamable HTTP) | every operation (`operation_call`) plus typed tools |
| Desktop | `beatneat` | interactive review | the same services, with desktop-only interactions |

Operations are named `<group>.<object>.<action>`, for example `library.scan`,
`review.apply.preview` and `plex.sync.execute`. Each operation in the
[operation reference](#operation-reference) carries:

- an **effect**: `read-only`, `preview` (returns an identifier and changes nothing),
  `writes database`, `writes media`, `writes media and database`, `plays audio (no data change)`,
  `controls the server`, `changes this computer (its sandbox profiles), never your library`
  (Remove plugin sandbox) or `stores an approved key in the system credential store`
  (AcoustID approval)
- whether it uses the **network** (providers, Plex or GitHub);
- the **confirmation** an execute must echo from its preview, if any.

`system.capabilities` (terminal: `beatneat automation capabilities --json`) returns the same
catalog at run time, including the desktop-only interactions and the operations without a typed
MCP tool or HTTP route.

> [!NOTE]
> The HTTP routes, MCP tools and generic calls share the same rules and arguments.
> The terminal keeps AcoustID approval in a single interactive session.

### AcoustID browser approval

Run `beatneat automation acoustid-link` in a terminal. For HTTP or MCP, call
`settings.acoustid.link.start` and ask the person to approve the request on AcoustID.
Wait the returned `poll_after` seconds before passing the `link_id` to
`settings.acoustid.link.poll`. Repeat while the result is `pending`. To stop, call
`settings.acoustid.link.cancel`. Keep the same server process for the whole session.
Approval details stay out of saved operation runs. After approval, the server stores the key
in the system credential store for the account running it. Callers receive the approval page,
code, session ID, timing and status. A connected AI app needs permission to apply changes
for all three steps. [Settings operations](automation/reference/settings-operations.md#op-settings-acoustid-link-start)

### Platform support and limits

Read `platform` in `system.capabilities`, `GET /v1/capabilities` or MCP `system_capabilities`.
`platform.family` and `platform.validation` describe the host operating system and the level of
application validation.

| Family | Validation | Typical credential backends |
| --- | --- | --- |
| `windows` | `desktop_validated` | Windows Credential Manager |
| `linux` | `ci_tested` in the Linux test environment. Manual desktop testing is pending. | Secret Service, KWallet |
| `macos` | `native_validation_pending` for manual desktop use. The [automated macOS checks](testing-ci-release.md#macos-native-smoke) have passed on GitHub's Mac runners. | macOS Keychain |
| `docker` | `container_validated` for the [headless Docker image](user-guide/docker-headless.md) | Null keyring backend in the default image |
| `other` | `unverified` | Depends on the installed keyring backend |

Each entry in `platform.features` has a `status` and a `reason`. A `conditional` feature depends on
the named runtime components, tools, permissions or volume capabilities. An `unavailable` feature
has no implementation for that platform. The current automatic network-share detection for
recoverable removal uses Windows paths. Operations that remove a verified file by its open handle
require Windows. On Linux and macOS, recovery moves a leftover copy into a private folder
and checks the same open file again before removing it. The drive must support private
folders and stable file identities. An operation still checks its specific source,
destination and recovery location before acting. The Docker profile identifies the headless
image and reports its limits. The same operation catalog and transaction checks apply.

The platform listing answers without probing the keyring, desktop, executable paths or media
volumes. `credential_store.typical_backends` lists possible backends for the platform.
[Keyring backends](https://keyring.readthedocs.io/en/stable/#welcome-to-keyring-documentation), [Trash support](https://github.com/arsenetar/send2trash)

## Quick start

### Terminal (CLI)

1. Install the project and its locked dependencies (see the [developer guide](developer-guide.md)):

   ```powershell
   uv sync --frozen
   ```

2. Check health and list the operations:

   ```powershell
   uv run beatneat automation status --json
   uv run beatneat automation capabilities --json
   ```

3. Call a read-only operation with a JSON object:

   ```powershell
   uv run beatneat automation call library.inventory.list --input '{"limit": 5}'
   ```

4. For a write, call its preview, show the effects to the user, then call the execute with the
   identifier the preview returned. On PowerShell, put JSON in a file and pass `--input-file`:

   ```powershell
   uv run beatneat automation call review.apply.preview --input-file preview.json
   uv run beatneat automation call review.apply.execute --input-file execute.json
   ```

> [!IMPORTANT]
> If the local API server holds writing for this library, `automation call` sends changes
> to it. Use absolute paths in the JSON. If the desktop holds writing, wait or close it.
> See [Terminal calls](automation/servers-clients-and-runs.md#terminal-calls) for the
> previews that need the server and what to do after a lost connection.

### HTTP API

1. Start the loopback server. Without `--token` or `BEATNEAT_API_TOKEN` it uses its stable token
   from Windows Credential Manager and publishes it to a file only you can read:

   ```powershell
   uv run beatneat automation api --host 127.0.0.1 --port 8765
   ```

2. Check the folder shown in **Settings > Automation > Automation access**. The example
   uses `%LOCALAPPDATA%\DanTheRealMan\BeatNeat` for a new library. For an existing library,
   the folder may be `%LOCALAPPDATA%\DanTheRealMan\MP3 Cleaner`. Use the path shown on your computer.

   ```powershell
   $token = Get-Content "$env:LOCALAPPDATA\DanTheRealMan\BeatNeat\automation-api-token.txt"
   $headers = @{ Authorization = "Bearer $token" }
   Invoke-RestMethod http://127.0.0.1:8765/health
   Invoke-RestMethod http://127.0.0.1:8765/v1/status/busy -Headers $headers
   ```

3. Call any operation through the generic route, or a typed route:

   ```powershell
   $body = '{"arguments": {"limit": 5}}'
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/v1/operations/library.inventory.list `
     -Headers $headers -ContentType 'application/json' -Body $body
   Invoke-RestMethod "http://127.0.0.1:8765/v1/library/inventory?limit=5" -Headers $headers
   ```

4. Browse the interactive OpenAPI documentation at `http://127.0.0.1:8765/docs`.

### MCP

1. Register the stdio server with your MCP client (stdio is the preferred transport for local
   clients):

   ```json
   {
     "mcpServers": {
       "beatneat": {
         "command": "uv",
         "args": ["--directory", "D:\\Projects\\beatneat", "run", "beatneat", "automation", "mcp"]
       }
     }
   }
   ```

2. Or serve streamable HTTP on loopback:

   ```powershell
   uv run beatneat automation mcp --transport streamable-http --host 127.0.0.1 --port 8766
   ```

3. In the client, call `system_capabilities` and `system_status` first, prefer read-only tools, and
   present every preview's effects and its exact confirmation identifier to the user before an
   execute. `operation_call` reaches every catalog operation, including those without a typed tool.

> [!TIP]
> The server's own instructions tell AI clients the same: read first, never execute a media change
> without its preview, and never invent or reuse a confirmation identifier.

Setup for Claude Code, the Claude app and other AI apps, and examples of what to ask with the
operations each request calls, are in [Using BeatNeat with AI](ai-and-cli-examples.md).

## Authentication and the API token

The HTTP API and the streamable-HTTP MCP endpoint listen on loopback hosts only (`127.0.0.1`, `::1`,
`localhost`); the server refuses other bind addresses. Every `/v1/*` route requires
`Authorization: Bearer <token>`; `/health` needs none.

- **Where the token comes from.** `automation api` takes `--token`, else `BEATNEAT_API_TOKEN`,
  else a stable token generated once and kept in Windows Credential Manager (service `beatneat`,
  user `automation-api-token`). A token has at least eight characters. The token of 0.9.0 and
  earlier (service `mp3-cleaner`) is copied, so your clients keep working.
- **A new token.** Close the desktop and stop the server. Remove `automation-api-token` under
  `mp3-cleaner` and then under `beatneat`, as for
  [any saved key](user-guide/providers-and-accounts.md#where-your-keys-are-kept). The server makes
  a new token when it starts.
- **Where it is published.** Unless `automation_token_file_enabled` is off, the server writes the
  token to `automation-api-token.txt` in the selected application folder (setting
  `automation_token_file`) with a protected DACL that only the signed-in user can read, verified
  after writing; it never prints a token.
- **Playback-only token.** With `automation_playback_token_enabled` (default on) the server also
  issues a token that may only play tracks, build Plex track links and read status and readiness;
  anything else answers `403` with `detail.error` `token_scope_refused`.
- **Standalone playback bridge.** The installed Python script is a client only. It shares the
  reader lock, checks the location of the connection and playback files, and uses a single
  library folder or an explicit saved decision. It never opens SQLite, repairs a library
  marker or decides between ambiguous folders. Start the desktop first in that case.
- **Connection file.** `automation-api.json` names the URL, port, process and token files (no
  token), so clients such as `automation drain`, `automation runs` and `automation mcp --client`
  find the server.

> [!CAUTION]
> Never put credentials in operation JSON, logs, prompts or command history. Provider keys and
> tokens live in the OS keyring; settings hold only keyring references, and no operation returns a
> raw credential. For remote access, put an explicitly administered, authenticated tunnel in front
> of the loopback server instead of exposing it.

Tokens, scopes, file permissions and the playback clients are described in detail in
[multi-client access and tokens](automation/servers-clients-and-runs.md#multi-client-access-and-tokens).

## Common recipes

More recipes, and the same work asked of an AI assistant, are in
[Using BeatNeat with AI](ai-and-cli-examples.md#command-line).

### Check health before a batch

```powershell
uv run beatneat automation status --json
uv run beatneat automation call system.activity
```

`system.activity` (HTTP `GET /v1/status/busy`) answers at once even during a write batch: what runs,
whether writes are accepted (`ready.writes`), the writer lease and the lanes.

### Preview only a profile's write safeguards

Run `beatneat automation call settings.presets`, request `GET /v1/settings/presets`, or
use the `settings_presets` MCP tool. Each profile includes a read-only `write_safety`
list. Each row gives the `setting`, its saved `value` and the proposed `profile_value`.
An empty list means the profile has no extra safeguards to offer.

Review the rows against the current settings. To keep selected changes, pass only those
setting names and proposed values in `changes` to `settings.update`, `PATCH /v1/settings`
or `settings_update`. For example, `{"changes":{"backup_retention_days":90}}` changes the
cleanup waiting period alone. Leave out `settings_starting_profile` to keep the main profile.

### Scan, process and review a few files

1. Add a root and scan it: `library.roots.add`, then `library.scan`.
2. Prepare exact paths for Review: `library.process` (audit, fingerprint, identify, research,
   artwork discovery).
3. Read the proposals: `review.queue.list`, `review.candidates.list`, `review.dossier.get`, and why
   each is as it is: `review.why.get`.
4. Record decisions: `review.approve`, `review.approve_values` or `review.keep`.
5. Write one file: `review.apply.preview`, then `review.apply.execute` with its confirmation.

### Run Full Auto as a run and follow it

```powershell
uv run beatneat automation call library.full_auto.preview --input-file paths.json
uv run beatneat automation runs submit library.full_auto.execute --input-file execute.json
uv run beatneat automation runs wait <run id>
```

The run keeps its items and result in the database; `operations.runs.get` pages its items and
`operations.runs.pause`, `.cancel` and `.resume` control it at safe boundaries.

### Compare files with an earlier record

Use `library.changed_files.preview` to check coverage, the folders available and the likely
reading time. Omit `folder` for the whole Library. To make a first record, put
`{"remember":true,"speed":"gentle","hours":6}` in `remember.json`. Leave out `hours` for no
time limit. For a later comparison use `{}` in `compare.json`.

The preview answers for the chosen folder only:

- `recorded_at` says when the latest record was made. `checked_since` and `checked_at` say when the
  first and the last of these files were checked.
- `check_complete` is false when the latest check of one of these folders was cancelled or has not
  ended.
- `out_of_reach_count` files are in no other number: the last scan could not reach them, and no
  check reads them. Name them. `gone_count` files are no longer there; that is no problem.

Say that no file changed only when all of this is true:

- `check_complete` is true.
- `out_of_reach_count` is 0.
- `groups` has no file under `needs_look`, `sound_not_compared` or `could_not_read`.

The result of a check has both counts too, for the folders it checked.

```powershell
uv run beatneat automation call library.changed_files.preview
uv run beatneat automation runs submit library.changed_files.run --input-file remember.json
```

Follow the run with `operations.runs.get`. Its progress includes file counts, bytes read, speed
and estimated seconds left. Use `operations.runs.pause` and `operations.runs.resume` for Pause
and Continue. Continue is always manual, including after a restart or an unresponsive drive.
If the Library database stays busy after several attempts, the run pauses with
`stop_reason=database_busy`. Continue picks up at the last saved position. Status, list
and search requests do not interrupt the reader.

When ready to compare, submit the same operation with `--input-file compare.json`. For **Needs a
look** (missing files too), call `library.changed_files.results` with `{"outcome":"needs_look"}`. Pass `next` back as
`after` until it is null. Each page has up to 500 rows. To save a list locally, collect every
page with the same folder and filter. **Changed by itself** and **The sound differs** say what
changed. Neither can identify the cause. Compare with a backup copy of this file before you
replace anything.

**Needs a look** includes `sound_lost` when previously readable sound can no longer be
read, and `sound_uncertain` when a file has shrunk and the sound cannot be separated.
For `tags`, only the tags or the cover changed. That is normal after a save. BeatNeat can't
tell a damaged tag from a changed one.

**Sound not compared** (`sound_not_compared`, result code `saved`): the file was saved since its
record, and the record has no sound to compare with. Damage would not be noticed. It is never part
of a whole-filter approval. Before you accept one file, tell the person that its sound was not
compared, and give `recorded_size` and `size`.

A **Saved since then** or **Sound not compared** result can include an `accept` value. Only if you want this version to
become the new record, pass that value to `library.changed_files.run` in the same scope. It reads
just that file and checks the exact saved version again. No operation here writes to your music.

For **Use the present files from now on**, preview the same folder with
`{"use_filter":"saved_since"}` or `{"use_filter":"everything"}`. Show the person the returned
`use_count` and confirm it once. Only after agreement, pass `use_present` as `accept` in a run.
BeatNeat checks the approved versions in portions. Pause and Continue work as for a comparison.
After an interruption, Continue counts the files already accepted by that run.
Pass the agreement back unchanged. A check repeated after the preview has a new generation
even when the displayed time is identical. If a whole-filter approval predates 0.9.6, preview
again and confirm the new count before starting or continuing the work.
A stale or unreadable version cannot replace a reference. A changed sound is a finding even
when the date also changed. A whole-filter agreement always excludes findings and files whose
sound was not compared.
The count `selection_changed` covers versions that no longer match the filter, for example
after another check during a pause. These are separate from `gone`, tracks that left the Library.

To give up an earlier record for a finding, select the exact files and show this warning.
**The earlier record is given up. BeatNeat can't tell any more whether this file was damaged
before.** Only after explicit agreement, pass their individual `accept` values in `selected`
(up to 500) and set `give_up` to `true`. Locked files keep their earlier finding and report
`last_problem`. A finding also follows the same Library id through later tag saves and moves.
After an outside move, `last_problem=moved` requires a fresh check before agreement. A check
retries missing or changed files once at the end.
`changed_during` counts these events and `changed_items` lists up to 100 affected paths.

To undo such a decision, take the `run_id` from `undo` in its result:

1. `library.changed_files.undo.preview` with `{"run_id":"…"}` lists the files that get their
   earlier record back (`count`, `items`) and the ones that stay, with a reason (`refused`).
   For single files pass `{"decisions":[…]}` instead: up to 500 numbers from the `undo` of each
   result. Without either, it takes the newest decision.
2. Show the person the count. After agreement, submit `library.changed_files.undo.execute` as an
   operation run with the `confirmation_id` and the `run_id` from the preview (or the same
   `decisions`). It needs one of the two, also for the newest decision. Pause and Continue work.

Only comparison records change. A file saved again, or a record with a newer result, stays.
A file saved outside BeatNeat needs a scan first (`not_scanned`).
Each decision can be undone once. Decisions made before 0.9.10 have no Undo: their `undo` holds
`decision: null` and a message.

### Drain the server for a deploy

```powershell
uv run beatneat automation drain --stop-runs
```

New writes are refused at once, runs pause at their next safe boundary, and the server exits once
nothing is in flight. Start the new server; it resumes the paused runs (see
[deploying while runs are in flight](automation/servers-clients-and-runs.md#deploying-while-runs-are-in-flight)).

### Remove duplicate copies safely

1. `library.duplicates.audit` lists groups of proven copies and the copy each group keeps.
2. `library.duplicates.remove.batches.preview` plans the removal in album-aware batches.
3. `library.duplicates.remove.batches.execute` removes the other copies recoverably, carrying
   metadata, playlists and Plex user data to the kept copies.
4. `library.duplicates.restore` (with the run id) brings a run back.

### Audit and write loudness tags

1. `library.loudness_tags.audit` reads ReplayGain tags for the requested `paths`, or pages
   through current tracks with `limit` and `offset`. It reports missing or inconsistent
   values and changed membership for albums whose tags this tool wrote.
2. Enable `loudness_tags_enabled` in [Playback loudness settings](user-guide/settings.md#audio-and-formats).
   Call `library.loudness_tags.preview` with 1–256 Library paths to measure and surface
   the exact proposed changes. Include each member of an album to get a shared album value.
3. Present the preview to the user. On approval, call `library.loudness_tags.execute` with
   the same paths and the preview's `confirmation_id`.
4. Each unit returns `file_operation_ids` or a `bulk_operation_id`. Pass the single ID
   to `review.undo` or the bulk ID to `review.bulk_undo`.

For measured progress use `operations.runs.submit`. If a write pauses or stops, preview the
remaining paths before continuing with the new confirmation identifier.

### Level audio's playback loudness

1. Call `library.leveling.plan` with a `request` to count the selected scope. Use exactly one of
   `scope.paths`, `scope.folder`, `scope.album` (with optional `album_artist`) or
   `scope.library: true`. Settings supply any omitted method, mode, target and opt-in choices.
   `out_of_reach_count` songs are in no other number: the last scan could not reach them. Say so,
   and never report the scope as done while there are any.
2. Submit `library.leveling.measure` with the same `request`. Wait for `completed` and use
   that `run_id` as `measurement_run_id` in `library.leveling.preview`. Optional `method`, `mode`
   and `target_lufs` use the same readings for another choice (`reencode` needs its own
   measurement), and `missing_only` leaves out tracks that have loudness tags. Optional `chosen`
   maps each wanted path to the `change` listed for it. A track whose change is another one by then
   is in `left_out`, with the reason.
3. Present the preview to the user. Files the method cannot read appear as skipped rows with
   their paths and reasons, even when no file qualifies. The preview gives each row's status,
   destination, gain, projected true peak and any warning. Each ready row's `gain_method` names
   how that file is leveled: `tags`, `mp3_frame_gain`, `aac_frame_gain` or `reencode`. With
   `method` `mp3` (lossless gain), an AAC file that gets playback tags only has `tags` and a
   reason that starts with "Tags only". The Apply results name the same method per file. With approval, submit
   `library.leveling.execute` using the preview's `confirmation_id`. An expired or already
   consumed confirmation requires a new preview for a new run.
4. To undo a committed file, pass its `operation_id` from the Apply result to
   `library.leveling.undo`.

This request prepares album and track tags while preserving the encoded audio.

```json
{
  "request": {
    "scope": {"album": "Example Album", "album_artist": "Example Artist"},
    "method": "tags",
    "mode": "both",
    "target_lufs": -18
  }
}
```

Measurement and Apply use the usual pause, continue, cancel and progress calls. Continue uses
the existing run and its checkpoints. See [Operation runs](automation/servers-clients-and-runs.md#operation-runs)
and [Audio leveling in Tools](user-guide/tools.md#audio-leveling).

### Change the sound of songs, or their format, in one go

1. Call `library.sound.plan` with a `request`: a `scope` as for a format conversion, and a `chain`
   with the `steps`. BeatNeat always does the steps in the same order, whatever order they come in.
   No song is read. `blocked` says why the chain can't start yet.
   - `pass_on` names the operation of another tool when that tool does the chain, with its
     arguments. This is so for loudness alone and for a cut alone, when the songs are replaced.
   - `out_of_reach_count` and `gone_count` songs are in no other number. Say so, and never report
     the scope as done while there are any.
2. Submit `library.sound.check` with the same `request`. It reads the songs and changes none.
   `readings_from` names an earlier check: only songs that changed since then are read again. An
   unknown recipe or check is refused. For loudness alone the answer's `operation` is
   `library.leveling.measure`: go on with `library.leveling.preview` instead of the steps below.
3. List the songs with `library.sound.rows`, also while the check runs. A row says what is done to
   the song, which steps are left out and why, and what can't go along. Sizes and bitrates of the
   new file are estimates. For the next page, pass `next_after` of the answer as `after`: a song
   that is written in between leaves its status, and with `offset` the next page would skip one.
4. Call `library.sound.preview` with the `check_run_id`. `chosen` maps the wanted paths to the
   `change` listed for each; without it, every song that is ready or copied is taken. The songs of
   an album that keeps its own differences in loudness only go together. A new file with added
   sound takes the place of its original only when `chosen` names that song and the setting
   `sound_enhanced_may_replace` is on.
5. Present the preview to the user, with its `undo` (`all`, `some` or `none`) and the songs in
   `left_out`. It is refused, with the reason, when the originals don't fit in managed recovery or
   the new files on their drive. Copies need no room in managed recovery: their originals stay
   where they are, so BeatNeat keeps no second copy of them.
6. After the user's yes, submit `library.sound.execute` with the `confirmation_id`. Only an item
   with the state `COMMITTED` is done. Every other item has a `message` that says why its song
   stayed as it was. A song that is written is no longer `ready` in the rows of its check.
   `stayed_behind` names the cue sheets that could not go along, each with the reason.
7. `library.sound.undo` puts songs back. With the `run_id` of the write it takes everything the
   write did, as an operation run. With `operation_ids` it takes only those songs. Undo of a copy
   moves the copy into managed recovery and leaves the original alone.

This request makes FLAC files with the same loudness for one album, beside the songs.

```json
{
  "request": {
    "scope": {"album": "Example Album", "album_artist": "Example Artist"},
    "chain": {
      "steps": [{"step": "loudness", "target_lufs": -18}, {"step": "save", "target": "flac"}],
      "place": "beside"
    }
  }
}
```

`library.sound.copies.update` gives the copies that the Sound workshop made the tags and the cover
that their `originals` have now; without `originals` it takes every copy. A copy that somebody
changed stays as it is, and the result says so. A copy that isn't there any more is only counted
(`counts.missing`). BeatNeat runs this by itself when a job that changed files has ended.
`library.sound.undo` with the `run_id` takes the update back, and it isn't made again until the
original changes once more.

`library.sound.recipes.save` keeps a chain under a name. A `request` with the `recipe_id` says
which recipe it came from.

`library.sound.recipes` also answers `new_songs`: the `choice` of the setting "Recipe on new songs",
`since` when it takes new songs, and the `problem` that is in its way, if any. While the setting is
on, the program that writes looks every two minutes for songs that came since then and whose tags
are finished. It checks and writes them by itself, each of them once.

**An album in one long file** becomes its songs in four steps:

1. `library.split_album.find` lists the long FLAC and WAV files with a cue sheet, in the whole Library or in
   one `folder`. `reason` says why a sheet doesn't fit.
2. `library.split_album.preview` with the `path` shows every song. Show the person the titles, the file
   names, `differences` and `left_behind`. Show the last song's `note` if present. For three or more
   songs, it compares the last song with the median of the others when it exceeds both ten minutes
   and three times that median. The note leaves all choices unchanged.
   When `encoding.sure` is false, BeatNeat guessed the letters:
   ask, and send another `encoding` if the names look wrong. Changed values go into `album` and `songs`.
   If `intro_seconds` is positive, offer `separate_intro: true` to save the sound as song 0.
   The default keeps it at the start of the first song. If `gaps` is true, tell the person no silence
   will be added. This choice and the songs are bound to the preview.
   For an existing split, verified songs at their original targets have no name warning.
   A preview with a `split_run_id` and no `confirmation_id` offers Undo only.
3. After the person's yes, submit `library.split_album.execute` with the `confirmation_id`. All songs are
   written, or none.
4. `library.split_album.undo` with the `run_id` moves the songs to the recovery folder and brings the big
   file back if the split moved it. Before asking, use the preview's `plex_playlist_songs` to warn
   how many songs lose places in Plex playlists. A null value means the count is unknown.
   After Cancel, `waiting_count` says how many songs have yet to be tried.

`move_original` moves the big file and its sheet to the recovery folder after the split. Send it only when
the person asked for it.

## Unknown arguments

Every operation refuses what it doesn't know, on every way in. Nothing runs and nothing is
previewed.

- **Names.** A misspelled argument, or a field that an object doesn't have, is an error that names
  it and the nearest known name: `There is no argument "limitt". Did you mean "limit"?`
- **Kinds.** `true` and `false` are the only switches: `"yes"` and `1` are refused. `true` is no
  number, `{}` and `false` are no list, and a path can't be empty.
- **Null** is accepted only where an argument may be null.

All interfaces check the same argument names and kinds.

| Way in | Answer |
|---|---|
| HTTP | Usually 422. Each entry of `detail` has `error`, `argument`, `nearest`, `loc` and `msg`. See below for 400 responses. |
| MCP | A tool error with `status` 422, `error`, `argument`, `nearest`, `message` and `errors` |
| Terminal | The message on stderr, and exit code 2 |

`error` is `unknown_argument` or `wrong_argument_type`. A few arguments hold an object that BeatNeat
gave you, such as a chosen cover, or a plugin's own options. Their fields are not checked here.

For Inbox, playlist additions, moved folders and duplicate copy choices, a missing, blank or
wrongly typed required value returns HTTP 400. Read the sentence in `detail` for the field to
correct. For example, supply `folder` to pause an Inbox and `run_id` to preview Undo. A misspelled
field still returns 422, including a misspelling inside `choices`.

## Error handling

| HTTP status | Meaning | What to do |
|---|---|---|
| 400 | A refusal: a value out of its limits, a stale confirmation identifier, a rule the operation enforces | Read `detail`; preview again for a stale identifier |
| 401 | No or wrong bearer token | Send `Authorization: Bearer <token>` |
| 403 | `token_scope_refused`: the playback-only token called another operation | Use the full-access token |
| 409 | A media write the transaction refused or rolled back: `metadata_mutation_failed`, `bulk_metadata_mutation_failed`, `write_refused` (with `detail.write_refusal`), `filename_rename_refused`, `filename_rename_rolled_back`, `filename_rename_recovery_required`, `detail.preservation`; a cover write, duplicate removal, lossless conversion or folder-art move: `artwork_write_failed`, `duplicate_removal_refused`, `lossless_conversion_refused`, `folder_art_refused`; or `lane_conflict` (a research call and a media write name the same file, `Retry-After` 30) | Read `detail`; the files are as they were unless `recovery_required` says otherwise |
| 422 | A malformed body, an argument the operation doesn't know, or a value of the wrong kind | Read `argument` and `nearest`; see [unknown arguments](#unknown-arguments) |
| 502, 503 | An update check failed with its cause (`update_check_<kind>`; `update_check_unavailable` when GitHub cannot be reached or answers an error) | Fix the token, wait for the rate limit, or let the next scheduled check try again |
| 503 | The server cannot write now: `writer_lease_unavailable` (another process holds the lease, `Retry-After` 20), `writer_recovering` (startup recovery runs, 10), `writer_draining` (a drain, 30) | Retry after `Retry-After`; reads keep working |
| 500 | An unexpected server fault | Report it; the transaction guards keep files consistent |

- **Structured 409 bodies.** A refused or rolled-back media write answers
  `{"detail": {"error": "<code>", "message": "...", ...}}` with `recovery_required` (the transaction
  could not restore every file: run recovery), `files_restored` (every file a batch wrote was
  restored) and `cause` (the per-file reason).
- **Writer readiness.** The 503 body is `{"detail": {"error": "<code>", "message": "...",
  "retry_after_seconds": N, "writer": {...}}}`; reads, status, playback and previews that write
  nothing are never refused.
- **MCP.** A refusal is a typed tool error whose text is "Error executing tool <name>: " followed by
  a JSON object with `status` (as on HTTP), `error` (the code) and `message`.
- **Terminal.** `automation call` prints the result as JSON and exits 0; a refusal prints
  `automation call: <reason>` on stderr and exits 2. Input is limited to 1 MiB and parsed as data,
  never evaluated.
- **Per-file outcomes.** Batch writers report a file they could not write in the result
  (`decision_refused`, `changed_since_preview`, `source_unreadable`, `failed_files`,
  `isolated_failures`) instead of failing the whole batch.

> [!TIP]
> A stale confirmation is the most common refusal: the files or settings changed after the preview.
> Preview again and confirm the new identifier.

## Operation reference

<!-- operation-reference:begin (generated by scripts/operation_reference.py) -->

This reference is generated from the code by `scripts/operation_reference.py` (a parity test keeps it current): the descriptions and flags come from the operation catalog (`system.capabilities` returns the same at run time), the arguments from the dispatch (`AutomationService.invoke`), the MCP tools and HTTP routes from the servers. Each area has a page of its own: a table of its operations, then each operation's details.

- **Effect:** `read-only`, `preview` (returns an identifier and changes nothing), `writes database`, `writes media`, `writes media and database`, `plays audio (no data change)`, `controls the server`, `changes this computer` or `stores an approved key in the system credential store`.
- **Network:** `yes` when the operation contacts a provider, Plex or GitHub.
- **Confirmation:** the identifier an execute call must echo from its preview.
- **Arguments:** the JSON fields `automation call <operation> --input`, `POST /v1/operations/{operation}` (`{"arguments": {...}}`) and MCP `operation_call` accept; *italic* ones are optional. A typed MCP tool or dedicated HTTP route takes the same arguments (path parameters included).

| Area | Operations |
|---|---|
| [System operations](automation/reference/system-operations.md) | 26 |
| [Run operations](automation/reference/run-operations.md) | 7 |
| [Library and inventory operations](automation/reference/library-and-inventory-operations.md) | 84 |
| [Processing and research operations](automation/reference/processing-and-research-operations.md) | 82 |
| [Full Auto and tranche operations](automation/reference/full-auto-and-tranche-operations.md) | 15 |
| [Review and Apply operations](automation/reference/review-and-apply-operations.md) | 95 |
| [History operations](automation/reference/history-operations.md) | 15 |
| [Artwork operations](automation/reference/artwork-operations.md) | 33 |
| [Duplicate operations](automation/reference/duplicate-operations.md) | 33 |
| [Tag and name operations](automation/reference/tag-and-name-operations.md) | 62 |
| [Audio repair and conversion operations](automation/reference/audio-repair-and-conversion-operations.md) | 60 |
| [Playback operations](automation/reference/playback-operations.md) | 6 |
| [Plex operations](automation/reference/plex-operations.md) | 98 |
| [Media server operations](automation/reference/media-server-operations.md) | 33 |
| [Settings operations](automation/reference/settings-operations.md) | 19 |
| [Maintenance operations](automation/reference/maintenance-operations.md) | 20 |

### Desktop-only interactions

`system.capabilities` lists these desktop interactions under `desktop_only_interactions`; they intentionally have no MCP, HTTP or terminal route.

| Interaction | Area | What it does | Why it is desktop-only |
|---|---|---|---|
| `settings.library_data.move` | maintenance | Ask to move the whole library data folder to the new name or move it back. Review both paths and confirm on the next clean desktop start. | Only a person at the desktop can confirm moving this computer's library folder. Review and recycling of an interrupted Back up first copy also require the local desktop selection and the computer's Recycle Bin. The desktop must hold the exclusive startup lock before opening a library. Calling clients use a running server or command that holds a reader lock. |
| `settings.database.restore_copies.recycle` | maintenance | Review and recycle unused restore copies and the copies that BeatNeat made of its database before an update, a restore or a moved music folder. | Recycling local database copies requires the desktop user to confirm the exact files on the server host. |
| `library.duplicates.reaudit.play_samples` | duplicates | Listen to the copy kept then and the copy preferred now for up to five swap proposals. | The active desktop plays short clips through its local player and verifies managed recovery from the saved swap's removal receipt. Calling clients can list and preview the proposals through library.duplicates.reaudit. Recovery audio is available through the desktop player. |
| `settings.media_server_credentials` | media servers | Store or remove a media server credential for its configured address. | The local Settings dialog writes directly to the operating-system credential store. Calling clients configure addresses and folder mappings with settings.update. The operating-system credential stays on the server host. |
| `settings.media_server_certificate_trust` | media servers | Trust a media server's self-signed certificate once, after the connection's Test shows its fingerprint, subject, validity and names. | The owner approves one exact self-signed certificate after the desktop Test shows its fingerprint, subject, validity and names. Calling clients read the certificate through media_servers.jriver.test and can remove a trusted certificate with settings.update. |
| `review.why_pane` | review | Fold or unfold Why this proposal, keeping its divider and showing any confidence figures that fit in the collapsed title. | The fold and divider belong to the desktop workspace. Calling clients get the same structured explanation through review.why.get and can set the desktop's startup preference. |
| `review.gemini_result` | review | Ask Gemini to research the selected track. View the answer, sources and Google Search Suggestions once in the default browser. Only numeric usage is recorded. | Gemini grounded results are available only for the current Review selection. The desktop opens the one-time page after a separate user action. MCP, API and CLI calling clients use the research-report operation for providers that support durable results. |
| `review.recognition.approve_excerpt` | review | Audition and individually approve the exact excerpt, disclosure and prepaid charge. | Sending an excerpt requires completing playback of its exact bytes and granting permission in the desktop dialog. Calling clients can read attributed evidence through review.recognition.get. |
| `settings.lastfm.enable_covers` | settings | Confirm the image terms before turning on Last.fm covers. | Turning on Last.fm covers requires a person to review the image terms in desktop Settings. Calling clients may read the setting, keep it on or switch it off. Profile imports skip any switch from off to on and report it in warnings. |
| `settings.recognition.confirm_spending` | settings | Confirm the AudD pilot choice, per-lookup quote and spending limit before saving. | Saving the AudD pilot choice, per-lookup quote or spending limit requires a desktop Settings confirmation that shows the resulting quote, limit and lookup count. Calling clients can read those settings with settings.get. |
| `settings.search_navigation` | settings | Search Settings topics as the operator types, then open the selected setting's group (and its Advanced fold) and focus it. | Desktop-only because MCP, API, and CLI calling clients already receive structured settings and capability documents and do not own the Qt Settings groups or keyboard focus. |
| `settings.save_bar` | settings | Collect the changes made in Settings as unsaved changes, list each one old value to new, and save or discard them together; leaving Settings with unsaved changes asks first. | Desktop-only because MCP, API, and CLI calling clients change settings directly with settings.update, which validates and saves each call at once; there is no unsaved state between calls. |
| `settings.details_info` | settings | Read a setting's informational (what it decides, every choice and its effect, the default and why, the settings it works with, when to change it, what never changes) with F1 on the setting (in the Help panel), from the round i button beside its name where the explanation adds more than its row shows, as What's This help (Shift+F1), or in Documentation > Settings in detail. | Desktop-only presentation: MCP, API, and CLI calling clients read and change the settings with settings.get and settings.update, and the same informationals, generated from one source, are in docs/business-logic.md (Settings in detail). |
| `help.side_panel` | help | Open Help beside the current workspace with F1, ? or the top-bar Help button: the focused control's topic (a setting's informational for a Settings control), the workspace's keys, related topics, the settings that govern the screen, what each state badge means and the full guide; search finds every topic and setting. | Desktop-only presentation of the window's own controls: MCP, API, and CLI calling clients read the same guide in docs/user-guide.md and the settings with settings.get. |
| `help.guided_tour` | help | Take a guided tour of the main controls (a step anchored to each control, Back, Next and Skip tour); it remembers where it stopped, offers to resume and can stop offering at start (Don't show again). Its progress is per-user interface state. | Desktop-only because the tour points at the window's controls; a calling client has no window and owns no interface state. |
| `assistant.chat` | assistant | Ask an AI model the user chose (Claude, an OpenAI-compatible endpoint or Ollama) about the Library in a side panel. It reads through an allow-list of read-only operations (library.inventory.list with its text search, library.albums.list, library.inventory.get, review.candidates.list, review.queue.list, library.pipeline.summary, library.statistics.snapshots.get, library.statistics.trend, history.recent_changes, duplicates.groups.list, library.duplicates.reaudit.proposals, settings.get). It offers Deep Research and prepares previews of approved tags, named-file genre repairs, saved Review covers and approved duplicate swaps. The window's user starts research and confirms writes. | Desktop-only: calling clients use the underlying reads, research and preview operations directly. The chat, its privacy consent and its preview cards belong to the window. |
| `setup.first_run` | setup | Choose music folders, fpcalc, online identification and optional Plex settings. With a built-in AcoustID application key, choose Connect account… to approve a free account. A saved application key takes precedence. The guide offers a tour and starts a read-only scan only when requested. | Only a person at the Windows desktop can confirm a managed installation of the pinned fpcalc program in first run or Settings, or ffmpeg in Settings. Calling clients cannot install programs. They can save a program path with settings.update, add folders with library.roots.add and request account approval with settings.acoustid.link.start. |
| `library.full_auto.operator_controls` | library | Show each current-to-chosen automatic decision live, pause at safe track boundaries, rewind the queue, undo one completed item, and continue the remaining batch. | Desktop-only because each calling client owns its request lifetime; exact per-item undo is available separately through every automation transport. |
| `library.audio.open_default_player` | library | Open a double-clicked inventory, Review, or duplicate media file in the OS audio player. | Double-clicking is desktop presentation; a calling client plays a validated library file explicitly with library.play (player=default_app opens the registered player, builtin plays in the server process) and never launches anything else. |
| `review.current_artwork.open_viewer` | review | Inspect current or candidate cover art with Fit, 100%, Zoom in, and Zoom out controls. | Desktop-only because an MCP, API, or CLI call must not open a window on the server host. |
| `review.artwork_search.cancel` | review | Cancel the active interactive artwork search; desktop searches also stop automatically after 90 seconds. | Desktop-only because API, MCP, and CLI discovery calls are request-scoped and are cancelled by their calling client rather than a separate global UI control. |
| `plex.sync.cancel` | plex | Cancel the active desktop Plex comparison or synchronization at the next bounded network-request checkpoint. | Desktop-only because API, MCP, and CLI Plex calls are request-scoped and are cancelled by their calling client rather than a separate global UI control. |
| `library.background_task_queue` | library | Snapshot up to eight Process To Approval batches and run the read/research lane beside one disjoint Full Auto write lane. | Desktop-only because calling clients already own independent MCP, API, or CLI request queues and lifetimes; they must coordinate disjoint paths before concurrent calls. |
| `library.process.restart_checkpoint` | library | Persist the exact active Process To Approval path scope and offer Continue (the paths left) after an application restart. | Desktop-only because calling clients own their MCP, API, or CLI request lifetime and can resubmit the same paths; durable per-file results make that resubmission idempotent. |
| `review.selection.atomic_refresh` | review | Refresh sorted Review rows, selection, details, and scroll as one visual transition after Approve or Apply; a serialized Apply retains its click-time next row while the user still follows the changed row, and Apply progress cannot trigger an independent intermediate resort. | Desktop-only because each MCP, API, or CLI calling client receives data and never owns a Qt table selection or viewport. |

### Generic-only operations

These operations have no typed MCP tool or no dedicated HTTP route, for the reason given (`system.capabilities` lists them under `generic_only_operations`). Each is still reachable through MCP `operation_call`, `POST /v1/operations/{operation}` and `automation call`, with its preview and confirmation.

| Operation | Missing | Reason |
|---|---|---|
| [`artwork.discover_many`](automation/reference/artwork-operations.md#op-artwork-discover_many) | HTTP route, MCP tool | a batch of artwork.discover calls (one per file, artwork_discover / POST /v1/artwork/discover); the generic call takes the batch as one items list |
| [`library.export`](automation/reference/library-and-inventory-operations.md#op-library-export) | MCP tool | writes a report file to a path on the server host; MCP clients name that path in an explicit operation_call (HTTP: POST /v1/library/export) |
| [`library.jobs.list`](automation/reference/library-and-inventory-operations.md#op-library-jobs-list) | MCP tool | legacy scan-job history; library_scan reports its own job (HTTP: GET /v1/library/jobs) |
| [`library.jobs.resume`](automation/reference/library-and-inventory-operations.md#op-library-jobs-resume) | MCP tool | resumes an interrupted scan job by id; library_scan rescans the same roots (HTTP: POST /v1/library/jobs/{job_id}/resume) |
| [`library.saved_views.export`](automation/reference/library-and-inventory-operations.md#op-library-saved_views-export) | MCP tool | queues a new CSV on the server host. MCP clients name the path in an explicit operation_call (HTTP POST /v1/library/saved-views/export) |
| [`maintenance.activity.record`](automation/reference/maintenance-operations.md#op-maintenance-activity-record) | HTTP route, MCP tool | a desktop reporting hook that appends a maintenance outcome to the writer's Activity and grants no execution or recovery authority |
| [`maintenance.backups.clear`](automation/reference/maintenance-operations.md#op-maintenance-backups-clear) | HTTP route | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.backups.preview`](automation/reference/maintenance-operations.md#op-maintenance-backups-preview) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.backups.preview_clear`](automation/reference/maintenance-operations.md#op-maintenance-backups-preview_clear) | HTTP route | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.backups.prune`](automation/reference/maintenance-operations.md#op-maintenance-backups-prune) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.backups.status`](automation/reference/maintenance-operations.md#op-maintenance-backups-status) | HTTP route | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.cache.preview_prune`](automation/reference/maintenance-operations.md#op-maintenance-cache-preview_prune) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.cache.prune`](automation/reference/maintenance-operations.md#op-maintenance-cache-prune) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.cache.status`](automation/reference/maintenance-operations.md#op-maintenance-cache-status) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.backup`](automation/reference/maintenance-operations.md#op-maintenance-database-backup) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.compact`](automation/reference/maintenance-operations.md#op-maintenance-database-compact) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.compress.execute`](automation/reference/maintenance-operations.md#op-maintenance-database-compress-execute) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.compress.preview`](automation/reference/maintenance-operations.md#op-maintenance-database-compress-preview) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.preview_prune`](automation/reference/maintenance-operations.md#op-maintenance-database-preview_prune) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.preview_restore`](automation/reference/maintenance-operations.md#op-maintenance-database-preview_restore) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.prune`](automation/reference/maintenance-operations.md#op-maintenance-database-prune) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.database.restore`](automation/reference/maintenance-operations.md#op-maintenance-database-restore) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.interrupted_stage.clear`](automation/reference/maintenance-operations.md#op-maintenance-interrupted_stage-clear) | HTTP route | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.interrupted_stage.preview`](automation/reference/maintenance-operations.md#op-maintenance-interrupted_stage-preview) | HTTP route | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`maintenance.smb_check`](automation/reference/maintenance-operations.md#op-maintenance-smb_check) | HTTP route, MCP tool | host maintenance an operator runs on the server's own folders (the cache, transaction backups and interrupted-stage copies, database backup, restore, retention, compression and compaction, an SMB probe); each call names its operation explicitly and keeps its preview and confirmation |
| [`settings.ai_apps.update`](automation/reference/settings-operations.md#op-settings-ai_apps-update) | HTTP route, MCP tool | BeatNeat's own Settings window stores the owner's choice through the server; a connected AI app can't change what it may do itself |
| [`settings.log_preview`](automation/reference/settings-operations.md#op-settings-log_preview) | HTTP route, MCP tool | reads only fixed summaries from the host log folder through the generic call |
| [`settings.profile.apply_import`](automation/reference/settings-operations.md#op-settings-profile-apply_import) | HTTP route, MCP tool | portable profiles are files on the server host; settings_get / settings_update (GET and PATCH /v1/settings) change settings directly |
| [`settings.profile.export`](automation/reference/settings-operations.md#op-settings-profile-export) | HTTP route, MCP tool | portable profiles are files on the server host; settings_get (GET /v1/settings) reads every setting |
| [`settings.profile.preview_import`](automation/reference/settings-operations.md#op-settings-profile-preview_import) | HTTP route, MCP tool | portable profiles are files on the server host; the preview and its confirmation stay explicit operation calls |
| [`system.sqlite_update_check`](automation/reference/system-operations.md#op-system-sqlite_update_check) | HTTP route, MCP tool | an operator's explicit network check of SQLite's releases that may install the bundled SQLite for the next start; the terminal has beatneat update-check --sqlite |
| [`system.update_check`](automation/reference/system-operations.md#op-system-update_check) | HTTP route, MCP tool | an operator's explicit network check for an attested release; the terminal has beatneat update-check |

<!-- operation-reference:end -->

## Terminal reference

### Commands and options

The commands and their options (`beatneat --help` and `<command> --help` print them too):

| Command | Options | What it does |
|---|---|---|
| `beatneat` | `--version`, `--safe-mode` | Launch the desktop (Safe Mode: no online lookup, automatic processing or media writes) |
| `doctor`, `integrity-check` | | Read-only application health and database integrity |
| `seed-uat`, `launch-uat` | `--root`, `--format` (`mp3`, `flac`, `ogg`, `ape`, `mp2`, `wma`) | Create or launch an isolated synthetic UAT sandbox |
| `database-backup`, `database-restore` | `--output`; `--input`, `--confirm-restart` | Back up the database, or schedule a verified backup for the next launch |
| `smb-check` | `--root`, `--timeout` (seconds, default 30) | Bounded read-only reliability probe of a UNC share |
| `update-check` | `--releases` (`prerelease`, `final`; default: the saved `update_check_releases`), `--status` | Explicit check for a newer release (an installer only when attested); `--status` prints the scheduled checks' state without contacting GitHub; with a saved GitHub token reference (`github_credential_ref`, part C) the token is sent to `api.github.com` only, and a failure prints its cause |
| `plugin check <path>` | `--component <plugin.wasm>`, `--memory-mb` (default 512), `--json` | Check a plugin folder (with its built component) or a `.mp3cplugin` package ([writing a plugin](plugin-authoring.md#check-it)); exit status 0 passed, 1 refused, 2 unreadable |
| `plugin pack <folder>` | `--component`, `--output` | Build a signed `.mp3cplugin` with the author key in this computer's keyring |
| `plugin key create`, `plugin key export` | `--role` (`reviewer`, the default, or `author`), `--output` | Create a signing key in this computer's keyring (never replaced), or print its public half; the private key is never printed or written |
| `plugin sandbox preview`, `plugin sandbox remove` | `preview`: `--json`; `remove`: `--confirm <id>` (the preview's) or `--uninstall` (for an uninstaller: no preview), `--json` | Remove plugin sandbox ([the sandbox](plugins.md#the-sandbox)): every plugin AppContainer profile the app made for this user and the data folder's plugin-host runtime folder; installed plugins stay; exit status 0 removed, 1 something could not be removed, 2 refused |
| `plugin review preview`, `plugin review sign` | `<packages>`, `--author-key <file>` (repeat per author), `--sequence`, `--issued` (YYYY-MM-DD); `preview`: `--json`; `sign`: `--confirm <list SHA-256>`, `--output <folder>` (new or empty) | The project reviewer's signing step ([the reviewer signing step](plugin-authoring.md#the-reviewer-signing-step)): the preview prints each plugin id, version and digest and the list's SHA-256; sign signs only that list and writes `reviewed.json` and `reviewed.json.sig` |
| `automation capabilities` | `--json` | The operation catalog |
| `automation status` | `--json`, `--integrity` (SQLite `quick_check`), `--full-integrity` (SQLite `integrity_check`). Both checks are read-only. | Sanitized health |
| `automation call <operation>` | `--input '<json>'`, `--input-file <file>`, `--csv-file <file>` for a [CSV tag preview](automation/tags-names-and-identifiers.md#import-tags-from-csv), `--csv-output <file>` to save a result's CSV export (its `csv` field, such as the [missing albums](automation/library.md#missing-albums-of-an-artist) report's) | A one-shot catalog operation |
| `automation acoustid-link` | `--no-browser` | Connect AcoustID using a browser approval code. Ctrl+C cancels. |
| `automation api` | `--host`, `--port`, `--token`, `--foreign-key-check` | The authenticated loopback HTTP API |
| `automation mcp` | `--transport`, `--host`, `--port`, `--playback-only`, `--client`, `--retry-seconds`, `--player`, `--library-root`, `--foreign-key-check` | The MCP server |
| `automation playback-bridge` | `--install` | Copy the playback bridge out of the installation |
| `automation claude-extension` | `--output <file>` (default: `BeatNeat.mcpb` in the current folder) | Save the extension that adds playback with BeatNeat to the Claude app ([install it](automation/servers-clients-and-runs.md#the-extension-for-the-claude-app)); exit status 0 saved, 2 not saved |
| `automation restore-apply` | `--json` | Apply the scheduled database restore with no server or desktop running ([headless restore](automation/maintenance-settings-and-updates.md#database-maintenance-on-shares-and-headless-restore)); exit status 0 applied or none scheduled, 1 postponed (another process holds the writer lease), 2 failed (the current database kept). Not an operation: a server holds the database open and applies a scheduled restore at its own start |
| `automation drain` | `--no-exit`, `--cancel`, `--wait`, `--url`, `--token`, `--connection-file`, `--reason`, `--stop-runs`, `--json` | Drain the running API server for a restart ([drain and restart](automation/servers-clients-and-runs.md#writer-readiness-drain-and-restart)); `--stop-runs` stops the operation runs at their next safe boundary (paused; The restarted API server resumes them, [deploying while runs are in flight](automation/servers-clients-and-runs.md#deploying-while-runs-are-in-flight)) |
| `automation review-browser` | `open` (`--ipv6`), `status`, `sign-out`; each takes `--url`, `--token`, `--connection-file`, `--json` | Open Review in a browser on this computer with a one-time sign-in, show whether it is ready, or sign out every browser session ([Review in a browser](automation/servers-clients-and-runs.md#review-in-a-browser)); never prints the sign-in code or the token |
| `automation runs` | `submit <operation>` (`--input`, `--input-file`, `--wait`), `get <run_id>` (`--items-offset`, `--items-limit`, `--wait`), `list` (`--status`, `--operation`, `--limit`, `--offset`), `cancel <run_id>`, `pause <run_id>`, `resume <run_id>` (`--input`, `--input-file`), `wait <run_id>` (`--wait`, default 3600); each takes `--url`, `--token`, `--connection-file` | Operation runs on the running API server, which keeps their results ([operation runs](automation/servers-clients-and-runs.md#operation-runs)); prints the run as JSON; `submit --wait` and `wait` follow it (progress on stderr; exit status 0 completed, 1 otherwise, 2 the server could not be reached or refused) |

Use `automation call` with a JSON object for a one-shot catalog operation.
Calls that change files or the library hold the writer lease until they finish. If another
program holds it, the command names that program and exits with status 2. Wait for it to finish
or use `beatneat automation runs submit` for a supported operation on the running API server.
Read-only calls can continue.
For an AcoustID approval session, run `beatneat automation acoustid-link`.

```powershell
uv run beatneat automation capabilities --json
uv run beatneat automation call library.inventory.list --input-file docs/examples/inventory-list.json
```

For a write, call the preview operation, show its exact effects to the user, and pass the returned
identifier unchanged to execute:

```powershell
uv run beatneat automation call review.apply.preview --input-file preview.json
uv run beatneat automation call review.apply.execute --input-file execute.json
```

Filename-only CLI flow (use absolute inventory paths in the JSON files):

```powershell
uv run beatneat automation call library.rename.preview --input-file rename-preview.json
uv run beatneat automation call library.rename.execute --input-file rename-execute.json
uv run beatneat automation call library.rename.undo --input '{"operation_id":"<operation id>"}'
```

The matching typed MCP tools are `library_rename_preview`, `library_rename_execute`, and
`library_rename_undo`. The matching authenticated HTTP routes are `POST /v1/library/rename/preview`,
`POST /v1/library/rename/execute`, and `POST /v1/library/rename/undo/{operation_id}`. Filename-only
preview uses the same explicit mutation boundaries as metadata Apply: available saved scan roots
plus the available configured Plex Windows library root. A temporarily narrower scan scope therefore
cannot make a valid Plex-mapped Library track ineligible for its saved naming convention.

To [rename the whole library](automation/review-and-apply.md#rename-the-whole-library),
start with `uv run beatneat automation call library.rename.batch.preview`. This uses
all saved folders. Read the finished run and its pages before choosing whether to
keep a copy of every moving song. The page ID cannot start a Rename.

### Passing JSON input

`--input-file` is recommended on PowerShell because Windows native-command quoting can remove JSON
quotation marks. Input is limited to 1 MiB, parsed as data, and never evaluated by BeatNeat.
`--input` remains available in shells that preserve inline JSON correctly.

## HTTP API reference

- **Base URL.** `http://127.0.0.1:8765` by default (`automation api --host --port`); interactive
  OpenAPI documentation at `/docs`.
- **Routes.** `/health` (liveness, no token), `/v1/status/busy` and `/v1/system/activity`
  (readiness), `/v1/capabilities`, the generic `POST /v1/operations/{operation}` with
  `{"arguments": {...}}` for every operation, and typed routes for most operations (listed per
  operation in the [operation reference](#operation-reference)). A typed route takes exactly its
  operation's arguments, path parameters included.
- **Generic route statuses.** 400 for a refusal (a value out of its limits, a stale confirmation
  identifier), 401 without the token, 409 with a structured `detail` when the metadata transaction
  refused or rolled back a media write (on every route), 422 for a malformed body or an
  [unknown argument](#unknown-arguments); a 500 is an
  unexpected server fault. See [error handling](#error-handling).
- **Liveness and readiness** answer on the server's event loop without a database read or a lock a
  write holds, so a client can always tell a busy server from a stopped one.

```json
{"arguments": {"limit": 25}}
```

## MCP reference

- **Transports.** stdio (`automation mcp`, preferred for local clients) and loopback streamable HTTP
  (`automation mcp --transport streamable-http --host 127.0.0.1 --port 8766`).
- **Tools.** Typed tools for most operations (named after the operation, dots as underscores, listed
  per operation in the [operation reference](#operation-reference)), `operation_call` for every
  catalog operation with the same arguments as the terminal and the HTTP generic route, status and
  capability resources and a safe-cleanup prompt. Tool annotations follow the catalog: read-only
  tools are marked read-only and every media-writing tool is marked destructive.
- **Playback servers.** `automation mcp --playback-only` serves only the playback tools without the
  writer lease, migrations or recovery, with a read-only database, beside the API server;
  `automation mcp --client` forwards the playback tools to the running API server with the
  published playback token and never opens the database (see
  [playback and track links](automation/playback-and-track-links.md) and
  [multi-client access and tokens](automation/servers-clients-and-runs.md#multi-client-access-and-tokens)).
- **Behavior.** Clients should call `system_capabilities`, prefer read-only evidence first, present
  preview effects to the user and never invent or reuse confirmation identifiers.
- **Examples.** [Using BeatNeat with AI](ai-and-cli-examples.md): client setup and what to
  ask for each goal, with the tools each request calls.

Provider credentials are set up in the desktop app: store the AcoustID client key with the provider
setup control, enable online lookup, AcoustID and MusicBrainz, and verify `fpcalc` in the
environment checklist. Automation uses the same Settings and OS-keyring references and never returns
raw credentials.

## Interface parity

Every functional change updates the shared operation catalog, the MCP interface, the HTTP/OpenAPI
API, the terminal and this documentation together. All transports delegate to the same application
service and keep identical safety, preview, confirmation, audit, recovery and Undo semantics; parity
tests cover the shared operation and each transport. A surface that intentionally does not apply is
declared with its reason, never omitted silently:

- `desktop_only_interactions` in `system.capabilities` lists desktop actions with no MCP, HTTP or
  terminal route, such as opening a file in the OS audio player or an image window on the server
  host, the artwork viewer's zoom controls, the Review table's atomic refresh and the desktop's
  cancel controls; remote callers read the same evidence or cancel their own requests instead.
- `generic_only_operations` lists operations without a typed MCP tool or HTTP route, with the
  reason; they stay reachable through `operation_call`, `POST /v1/operations/{operation}` and
  `automation call`.

Both lists are part of the [operation reference](#operation-reference). The arguments of every
operation are read from the dispatch by `scripts/operation_reference.py`, which also generates that
reference; the parity tests compare the catalog, the MCP tools' input schemas, the HTTP routes'
parameters and this document with the same data.

## Compatibility and version history

The interface version is `v1`. Operation names and input fields are stable within it; additive
response fields and new operations may appear in any release, so clients should ignore unknown
response fields and read `system.capabilities` at startup.

What changed in each release, including every new operation, argument, result field, setting and
migration, is in the [changelog](../CHANGELOG.md). Since 0.9.8, a page of its own lists the
[changes for scripts, the API and MCP](changelog/interface-changes.md).

## See also

- [Using BeatNeat with AI](ai-and-cli-examples.md): what to ask an assistant, goal by goal, and
  the operations each request calls.
- [Data safety](data-safety.md): the write transaction, backups, Undo and recovery behind every
  execute operation.
- [How it works](business-logic.md): the decision rules and every setting the operations read.
- [Working with the automation server](user-guide/automation-server.md): the
  desktop beside a running server, the writer lease and draining.
