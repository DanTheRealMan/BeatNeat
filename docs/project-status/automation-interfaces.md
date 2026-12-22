# Automation interfaces

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Settings, curation rules and profiles](settings-and-rules.md) · Next: [Desktop](desktop.md)

| Capability | Current behavior |
|---|---|
| Interfaces | One capability catalog (`system.capabilities`) served by the HTTP API (`automation api`), the MCP server (`automation mcp`), the CLI (`automation call`) and operation runs |
| Platform limits | `system.capabilities` reports the platform's validation level and the runtime conditions or limitations for desktop, playback, credentials, Trash, storage and external tools ([platform support](../automation.md#platform-support-and-limits)) |
| Parity | Generated parity tests keep the catalog, dispatch, MCP tool schemas and HTTP routes equal; operations without a typed tool or route are declared (`generic_only_operations`) |
| Probes | `GET /health`, `GET /v1/status/busy` (`system.activity`) and `GET /v1/system/status` (`system.status`) |
| Writer readiness | Writes the server cannot run now are refused with HTTP 503 and `Retry-After` |
| Drain | `system.drain` and `system.drain.cancel`; `beatneat automation drain` |
| Tokens | A stable API token in Windows Credential Manager, published to user-only files; a playback-only token |
| Playback | `library.play` and its controls play a track with the built-in player or the default app |
| Updates | `system.update_status`, `system.update_check` and `beatneat update-check` |

<details>
<summary>Automation interfaces: finer rules</summary>

- **Catalog.** 609 operations, available through HTTP, MCP and the terminal. The activity
  registry tracks calls, and eligible operations can run as queued jobs. The terminal keeps
  AcoustID approval in one `automation acoustid-link` session. `scripts/operation_reference.py --write`
  generates the argument reference in [automation.md](../automation.md). Typed MCP tools and routes
  exist for `review.undo` and the bulk Apply. MCP reports a tool's refusal (`ValueError`) as a typed
  tool error with status, error and message. State surfaces in `system.activity` (`lanes`, `writer`,
  `ready.writes`, `recovery_usage`, `provider_limiters`, `database_statistics`) and `system.status`
  (`library_coverage`, `database_restore`, MusicBrainz mirror and Plex health, `sqlite_library`).
- **Probes.** `GET /health` is unauthenticated liveness on the event loop, without the database.
  `GET /v1/status/busy` (also `/v1/system/activity`, MCP `system_activity`) reports operations in
  flight, effect, start, elapsed, whether a write runs, the writer lease, readiness and worker
  threads. `GET /v1/system/status` reads the schema revision through a read-only connection;
  `integrity` is the last check, and `integrity_check: true` or `automation status --integrity` runs
  `quick_check` read-only on a worker thread, one at a time. The probes and the authorization
  dependency are asynchronous and need no worker thread, so probes answer at once; playback works
  while workers are free, readers use WAL, and a second write waits within the 60 s busy timeout and
  its identity checks.
- **Writer readiness.** Recovery runs whenever a server takes the writer lease (synchronously at
  start, later in its own thread) and writes are refused while it runs (`write_gate` checked under
  one lock, plus the database guard); a failing recovery does not keep writes refused. A refused
  write answers HTTP 503 with `Retry-After` (20, 10 or 30 s) and `detail.error`
  `writer_lease_unavailable`, `writer_recovering` or `writer_draining`; MCP and the terminal report
  the code.
- **Drain.** `system.drain` (`exit_when_drained` default true, `wait_seconds`, `reason`) and
  `system.drain.cancel` refuse new writes, let writes in flight finish at their boundary, then stop
  the server and release the lease;
  `beatneat automation drain [--no-exit] [--cancel] [--wait S] [--stop-runs]` never opens the
  database and returns once the old process has exited; the catalog effect is "controls the server".
  A drain ends synchronous writes at their operation boundary (a Full Auto batch finishes); runs
  stop at item boundaries with `stop_runs`.
- **Tokens.** `--token` and `BEATNEAT_API_TOKEN` win; otherwise a stable token generated once is
  kept in Windows Credential Manager (keyring service `beatneat`). The server publishes
  `automation-api-token.txt`, `automation-api-playback-token.txt` and `automation-api.json` in the
  per-user app data folder with a user-only DACL, read back before they count (a failure writes
  nothing); tokens are never printed or logged. Settings `automation_token_file_enabled` (on),
  `automation_token_file` (machine-local), `automation_playback_token_enabled` (on),
  `automation_playback_token_file` (machine-local), `automation_client_retry_seconds` (45), under
  Integrations > Automation access. The playback-only token may call only `library.play` and its
  `.stop`, `.pause`, `.resume`, `.status`, plus `plex.track.links`, `system.status` and
  `system.activity` (else 403 `token_scope_refused`; scopes are tables in `automation/access.py`).
- **Clients of the running instance.** `automation mcp --client` or the standard-library bridge
  `automation playback-bridge --install` forward `library_play`, `library_play_stop`,
  `library_play_pause`, `library_play_resume`, `library_play_status`, `plex_track_links` and
  `beatneat_readiness` with the playback token, retry across restarts within
  `automation_client_retry_seconds` re-reading the connection file, re-read the token on a 401 and
  never open the database. The bridge speaks the MCP `initialize` handshake (protocol revisions
  `2024-11-05` to `2025-11-25`).
- **Extension for the Claude app.** `automation claude-extension` and Settings > Automation >
  Automation access save `BeatNeat.mcpb`, the same bridge with BeatNeat's name, version and icon.
- **Playback.**
  - `library.play` (HTTP `POST /v1/library/play`, MCP `library_play`) plays one library track by
    `track_id`, `path` or Plex `rating_key` with `player` `builtin` (default) or `default_app`.
    The built-in player accepts `start_seconds` 0-86,400 and `preview_seconds` 1-600
    (starting about a third in). Only current regular supported files inside the saved
    library roots (scan roots plus the Plex Windows root) can play. Links and linked
    folders are refused. A missing former path reports a verified current path when
    the song is unambiguous. [`follow_renames`](../automation/playback-and-track-links.md#libraryplay)
    opts into playing it in the same call.
  - `library.play.stop`, `.pause`, `.resume` and `.status` report `state` `idle`, `loading`,
    `playing`, `paused`, `stopped`, `finished` or `error`; pausing or resuming with nothing playing
    is HTTP 409; playback is `mutates_media` and `mutates_database` false.
  - The built-in player (`audio/playback.py`, `PlaybackEngine`) uses Qt Multimedia (chosen over
    `ffplay`, which some builds lack and which has no pause or position), one engine per process on
    a worker thread, headless in the servers (it creates the Qt core application when absent and
    deletes Qt objects on the worker at close); APE is decoded by the configured `ffmpeg` to a
    temporary WAV under `<cache>/temp/playback/`, deleted on stop (leftovers after six hours), at
    most the first 15 minutes unless a preview is requested.
  - A playback-only MCP server
    (`beatneat automation mcp --playback-only [--player builtin] [--library-root DIR]`) offers
    exactly `library_play`, `library_play_stop`, `library_play_status` and `plex_track_links`,
    never takes the writer lease, runs no migrations or recovery and opens the database read-only
    (`mode=ro`, `query_only`); its default player is `default_app`.
- **Update checks.** `system.update_status` (read-only, no network; `GET /v1/system/update-status`,
  MCP `system_update_status`, `beatneat update-check --status`); `system.update_check` reads the
  saved channel and records its outcome; `beatneat update-check --releases prerelease|final`;
  `settings.update` validates both settings and refuses `github_token`; a `settings.update` of the
  token reference wakes the server's scheduler, which re-reads settings at least every 15 minutes.
- **UAT sandbox.** Guarded `seed-uat` and `launch-uat` commands create and reopen only a newly
  created synthetic sandbox; the seeder uses the application's own scan, fingerprint, identification
  and Review services with deterministic offline evidence, records exact source identities and
  creates no approval or execution authority.
- **Read-only database commands.** `doctor` and `integrity-check` use an immutable URI when no WAL
  is live, or a temporary read-only snapshot of a stable database/WAL pair.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Settings, curation rules and profiles](settings-and-rules.md) · Next: [Desktop](desktop.md)
