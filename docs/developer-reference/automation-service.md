# Automation service and transports

**[Developer reference](../developer-reference.md)** · Previous: [Settings, curation rules and profiles](settings-and-rules.md) · Next: [Desktop UI](desktop-ui.md)

`automation/service.py` is the one service behind the desktop, the CLI, the HTTP API and the MCP
server. The user-level reference is [`automation.md`](../automation.md).

<details>
<summary><strong>One shared service</strong></summary>

Desktop, the capability catalog, MCP, HTTP/OpenAPI and CLI all call the shared `AutomationService`;
Full Auto, research and release policy have no transport-specific implementation, and the
shared-service capability and transport parity tests cover that behavior.

</details>

<details>
<summary><strong>Operations and listing endpoints</strong></summary>

- `library.written_twins.lookup` (`lookup_written_twins`): fields `value_doubts`,
  `held_for_value_doubts`, `version_changes`, `held_for_version_change`.
- `list_inventory(pipeline=)`, `list_review(damaged_only=)` and
  `list_damaged_sources(limit=, offset=)` (see "Damaged sources in Review").

</details>

<details>
<summary><strong>Recovery on taking the writer lease</strong></summary>

`cli._start_writer_lease` runs `transaction_recovery.recover_interrupted_jobs` and the transaction
recovery, and prints `TransactionRecoverySummary.file_rolled_forward` and
`TransactionRecoverySummary.artwork_rolled_forward`.

The draining writer records its holder and restart reservation in the local data directory
through `application/upgrade_reservation.py`. The writer checks the reservation again inside
the SQLite acquisition transaction. A replacement holds the exact lease through recovery and
installation verification before clearing the same reservation. The bootstrap and desktop
startup see the reservation before restore, migration or recovery.

`installation_stamp.py` publishes the package version, commit when available, and file-list
identity at install or sync. `installation_guard.py` reads the small record at launch and checks
for publication changes at most once per second during ordinary work. The source loader checks
the file metadata before and after Python's normal bytecode lookup, including Alembic's
direct-file imports. Spawned process-pool workers inherit the launch identity. A background
worker caches and periodically checks source file metadata away from the GUI and request loops.

A replacement that observed a reservation also verifies the package bytes. It uses the
installed wheel's RECORD hashes, the installer stamp's exact source digest, or the editable
checkout's complete Git source tree and installed version. A frozen build tracks the executable
that contains its archive.

</details>

<details>
<summary><strong>The playback engine</strong></summary>

`audio/playback.py` holds `PlaybackEngine`: one per process (`shared_engine(temp_root)`),
thread-safe, one track at a time.

- Callers queue commands (`halt`, `start`, `stop`, `pause`, `resume`, `move`, `close`) for a daemon
  worker thread that owns the `PlayerBackend` and pumps it every 50 ms while a track is active.
- `play` stops the current track, prepares the new one (non-native suffixes, such as APE, are
  decoded by `ffmpeg_decode_window` into `<cache>/temp/playback/<pid>-<id>/<uuid>.wav`, cancelled by
  a newer generation), then waits up to 10 s for it to play and raises `PlaybackError` on a load
  error. `resolve_window` places a preview one third in.
- `move` goes on at another place of the file that plays, without loading it again. `by_seconds`
  moves the window that plays as well, so a file that holds a song twice goes on at the same moment
  of the other one. `is_starting` tells whether `status` still shows an earlier file.
- `QtMultimediaBackend` creates a `QCoreApplication` on the worker thread when none exists and
  deletes every Qt object there on `close`. It registers with `atexit` again once the backend has
  imported Qt, because PySide6's own exit handlers, registered at that import, would otherwise run
  first and crash the exit. The automation CLI calls `close_shared_engine()` in its `finally`; the
  desktop connects `aboutToQuit`.
- Tests inject a fake backend, decoder, `which` and duration probe. `audio_file_problem` is the
  shared regular-file check (`MainWindow._open_audio_file` uses it too).

</details>

<details>
<summary><strong>Playback operations and track links</strong></summary>

`automation/playback_operations.py` (`PlaybackOperations` over a `PlaybackHost` of callables:
session factory, settings, Plex, engine, default player, optional library roots, opener):

- validates paths (`validate_library_file`: absolute, no `.`/`..`, inside
  `available_mutation_roots`, a regular supported file, no symbolic link or junction below the
  root);
- accepts one of `track_id` (the inventory record ID), `path` or `rating_key`.
  [Following a rename](../automation/playback-and-track-links.md#libraryplay) uses
  `inventory_path_history` and requires a single track ID and a verified current file.
  Choosing the latest history entry could play a different song. With `follow_renames`
  off, an existing path still plays the file there now.
- resolves rating keys (`list_tracks_by_rating_keys`, `PlexPathMapper.to_windows`, inventory
  spelling first);
- plays (`builtin` through the engine, `default_app` through `os.startfile`);
- builds links (`plex_track_link_urls`; paths through
  `list_tracks_for_paths(..., allow_catalog_fallback=False)`);
- `play_arguments` / `link_arguments` parse generic `invoke` input.

`AutomationService` keeps thin delegates (`play_library_track`, `stop_playback`,
`pause_playback`, `resume_playback`, `playback_status`, `wait_for_playback`, `plex_track_links`)
and does not close the shared engine.

</details>

<details>
<summary><strong>The playback-only server</strong></summary>

`automation/playback_server.py` is the host-safe server: `read_only_database_engine` (`mode=ro`,
`query_only`, `NullPool`), `ReadOnlySessionFactory` (opened on first use), a tolerant
`load_settings`, `PlaybackOnlyService` and `create_playback_mcp_server`; `add_playback_tools`
registers the same tools on the full MCP server (with pause and resume). `cli._run_playback_mcp`
branches before `AutomationService.open()`, so neither the writer lease nor recovery runs.
`automation/playback_bridge.py` must stay standard-library only, because it is copied out of the
installation (`playback-bridge --install`). `automation/bridge_export.py` joins its source files; the
Windows package names each of them in `packaging/windows/beatneat.spec`.

`automation/claude_extension.py` builds `BeatNeat.mcpb` (`package`) and writes it with a user-only
permission (`save`). The frozen program is started with `--client`; elsewhere the package carries the
exported bridge. Its 512-pixel icon comes out of `assets/beatneat.icns`.

Tests: `tests/unit/audio/test_v0747_playback_engine.py`,
`tests/unit/automation/test_v0747_playback_operations.py`,
`tests/unit/automation/test_v0747_playback_interfaces.py`,
`tests/unit/automation/test_v0747_playback_only_server.py`,
`tests/unit/automation/test_claude_extension.py`, `tests/ui/test_claude_extension_settings.py`,
`tests/ui/test_v0747_desktop_playback.py`.

</details>

<details>
<summary><strong>Multi-client access and tokens</strong></summary>

`automation/access.py`: `resolve_api_tokens`, `ApiTokens.scope_of`, `SCOPE_OPERATIONS` /
`SCOPE_ROUTES`, `publish_api_access`, `publish_secret_file` (the Windows DACL through ctypes:
`_windows_write_user_only`, `_windows_dacl_sddl`; with `waits` up to two seconds for a program that
has the old file open), `token_store_factory` and
`default_token_directory`. The CLI resolves tokens and prints the publication
(`_print_publication`); `--client` runs `_run_client_mcp`. Settings
`automation_token_file_enabled`, `automation_token_file`, `automation_playback_token_enabled`,
`automation_playback_token_file`, `automation_client_retry_seconds` (desktop
`ui/automation_access_settings.py`).

</details>

<details>
<summary><strong>Activity tracking and probes</strong></summary>

`automation/activity.py` (`ActivityRegistry` on `AutomationService.activity`, `lease_document`)
tracks clients. The API's async `authorize` dependency checks the scope and tracks activity;
probes (`_PROBE_ROUTES`) are not tracked. The async probes are `/health`, `/v1/status/busy`,
`/v1/system/activity` and `/v1/system/status`; `mcp_server._track_tool_calls` tracks MCP calls;
`system_status` reports `diagnostics.read_schema_revision` and `live_database_quick_check`.

Tests: `tests/unit/automation/test_v0753_multi_client_access.py`.

</details>

<details>
<summary><strong>Write errors over HTTP</strong></summary>

`automation/api.py` registers exception handlers that turn `MetadataMutationError` and
`BulkMetadataMutationError` into a 409 with `media_write_error_detail(exc)` (with `failure`,
`refused_member_indexes`, `detail.preservation`, and `error` `write_refused` plus
`write_refusal` for a `WriteRefusedError`). The artist-name unify routes wrap refusals with
`_refusals_as_400`.

</details>

<details>
<summary><strong>Operation surfaces of the library and Plex tools</strong></summary>

Each tool has a service method, capabilities and `invoke` handlers, HTTP routes and MCP tools:

- Release IDs: `audit_release_ids`, `preview_release_id_repair`, `execute_release_id_repair`,
  `undo_release_id_repair`.
- Credits: `audit_credits`, `preview_credits_repair`, `execute_credits_repair`,
  `undo_credits_repair`.
- Comment frames: `audit_comment_frames`, `preview_comment_frames_repair`,
  `execute_comment_frames_repair`, `undo_comment_frames_repair`.
- Duplicate copies: `library.duplicates.*`, `/v1/library/duplicates/...`, `library_duplicates_*`
  (see [Duplicates](duplicates.md)).
- Plex artists: `plex.artists.*`, `/v1/plex/artists/...`, `plex_artists_*`; merges
  `plex.artists.merge.preview` / `.execute` (see [Plex](plex.md)).
- Artwork embed: `preview_artwork_embed` / `execute_artwork_embed` with `image_path`,
  `image_url`, `sha256`; MCP `artwork_discover` with `include_linked_discogs`.

</details>

<details>
<summary><strong>Update checks: the checker</strong></summary>

- `application/update_check.py`: `ReleaseUpdateChecker(requester, releases=, github_token=)`
  (`releases`: `prerelease` (default) or `final`). `prerelease` reads `RELEASE_LIST_URL` with
  `JsonRequester.request_json_array` (`JsonHttpClient.request_json_array`, the shared retry loop
  `_request_uncoalesced` with a decoder) and picks the newest non-draft strict `x.y.z` tag; a
  newer pre-release is `prerelease_available` (release page only); a newer final release goes
  through `_verified_installer` (immutable, exact asset, digest, attestation). Result fields
  `prerelease`, `channel`, `authenticated`.
- `_no_release(authenticated=, not_visible=)` picks the 404 texts
  (`NOT_VISIBLE_ANONYMOUS_SUMMARY`, `NOT_VISIBLE_AUTHENTICATED_SUMMARY`).
- `system.update_status`: catalog, dispatch, `api.py` `GET /v1/system/update-status`, MCP
  `system_update_status`; CLI `update-check --releases/--status` (`cli._run_update_check`).
- Settings `update_check_schedule` (`on_request`, `startup`, `daily` (default), `weekly`) and
  `update_check_releases`; informationals in `ui/setting_details/appearance.py`.
- Tests: `tests/unit/application/test_v0772a_update_check_releases.py`,
  `tests/unit/automation/test_v0772a_update_status.py`; `test_update_check.py` pins
  `releases="final"`.

</details>

<details>
<summary><strong>Update checks: schedule and state</strong></summary>

- `application/update_schedule.py`:
  - `plan_next_check(schedule, channel, state, started_at=, now=, authenticated=)` is pure and
    returns an `UpdateCheckPlan` (`due_at`, `reason`: `on_request`, `never_checked`, `interval`,
    `retry_after_failure`, `startup`, `startup_done`, `at_next_start`, `token_changed`);
    `retry_delay` is 15 min doubling to 6 h. A completed check made the other way (a token added
    or removed since; `authenticated` differs from the current configuration) does not count, so
    a check is due at once (`token_changed`); the failure backoff still applies. Times recorded
    in the future (a clock set back) count as now.
  - `UpdateCheckStateStore`: `update-check-state.json` in `AppPaths.data_dir`, one
    `ChannelRecord` per channel; atomic writes, a 64 KiB bound, `parse_result_document`
    re-validates links. `result_document` and `parse_result_document` carry `authenticated`
    (a record without it reads as `False`).
  - `application/update_state.py` coordinates the app and SQLite check stores. Each writer
    briefly locks its own sibling file (`update-check-state.lock` or `sqlite-update-state.lock`),
    reads the latest saved document, applies one change and atomically replaces the JSON file.
    The empty lock files stay in the data folder. A failed write keeps the local retry history
    only while its original file and contents remain unchanged. A transient read error prevents
    replacement. Check times still determine when to retry.
  - `failure_kind` gives `"<sentence> [<kind>]"` for an `UpdateCheckError`; `failure_cause`
    extracts the sentence.
  - `update_status_document(authenticated=)` (top-level `authenticated`, `last_failure.cause`);
    `saved_update_settings` and `saved_github_credential_ref` are read-only SQLite reads for the
    terminal.
  - `UpdateCheckScheduler(token_configured=)`: a daemon thread; `step()` is testable with a fake
    clock; `MINIMUM_GAP` (1 min), `first_delay_seconds`, `paused`, `wake`, `stop`.
- Server (`automation/service.py`): `update_status(authenticated=)`, `check_for_update` (saved
  channel, records the result), `start_update_scheduler` / `stop_update_scheduler`
  (`update_check_start_delay_seconds` 30 s; paused while `writer_readiness.draining`); `close()`
  stops it and `update_settings` wakes it. `cli.py` starts it after the writer lease and stops it
  in the drain exit hook and in `finally`.
- Tests: `tests/unit/application/test_v0772a_update_schedule.py`.

</details>

<details>
<summary><strong>Update checks: the GitHub token</strong></summary>

- Why: a private repository answers an anonymous `/releases` with 404. The optional token lives in
  the Windows Credential Manager, like the Discogs token, and is named by `github_credential_ref`.
- `resolve_github_token(reference, resolver)` (default `SecureCredentialResolver`; raises
  `UpdateCheckError` `credential_unavailable`, `credential_missing`, `token_invalid`);
  `github_token_source(reference)` (a `partial`, resolved in `check()` on the checking thread).
  `_request(url, ..., token)` adds `Authorization: Bearer` only when `is_github_api_url(url)`
  (scheme `https`, netloc exactly `api.github.com`). `_refusal` turns a `ProviderHttpError` into
  `UpdateCheckError` `rate_limited` (`error.rate_limited` or 429) or `token_refused` (401/403 with
  a token).
- `AutomationService.check_for_update` and `start_update_scheduler`'s checker factory build
  `ReleaseUpdateChecker(releases=, github_token=github_token_source(
  settings.github_credential_ref))` (the reference is re-read at each check). `update_settings`
  wakes the scheduler on a changed reference and refuses a `github_token` field (secrets never
  travel through settings).
- `api.py`: an `UpdateCheckError` handler (502 for `token_refused`/`rate_limited`, 503 otherwise).
  `cli._run_update_check` reads `saved_github_credential_ref`, prints `github token sent:` and the
  failure's cause.
- Tests (fakes only; see [Tests and CI](tests-and-ci.md)):
  `tests/unit/application/test_v0772c_github_token.py`,
  `tests/unit/automation/test_v0772c_update_token_interfaces.py`; adapted
  `test_v0772a_update_check_releases.py` (the 404 texts), `test_v0772a_update_status.py` and
  `test_main_window.py::test_explicit_update_check_surfaces_only_verified_release_link` (the fakes
  take `github_token`).

</details>

<details>
<summary><strong>Writer readiness and drain</strong></summary>

- `automation/writer_readiness.py`, `db/writer_lease.py`: `WriterLease` calls
  `on_acquired(at_start)` on every transition to held and `admit()` from its guard; `exempt()`
  marks the recovery thread. `WriterReadiness.attach(lease)` wires both; `admit_operation` is the
  `ActivityRegistry.write_gate` (called under the registry lock in `begin`, so a drain counting
  `writes_in_flight()` cannot miss an admitted write).
- Only the recovering thread can use its own acquisition during publication. The playlist
  swap still checks the live database holder. Each independent recovery step runs even if
  an earlier one failed. Cancellation between checks stops the sequence immediately.
  `writer.recovery.summary.transactions.step_failures` names each failed check, kind and
  exception class. The server holds writes that depend on a failed check, including queued
  runs and changes involving several kinds. The desktop keeps its existing write refusal.
  Each acquisition replaces the report. Home also reads it from a connected server.
- Before admitting writes, `remember_unsettled_changes` records open journal heads and failed
  file rechecks for this engine. The guard checks current evidence on each write. A retry,
  a valid resolution or a proven later change can release the path without a restart.
- The errors are `WriterLeaseUnavailableError` subclasses with `code` / `retry_after_seconds`;
  `api.py`'s exception handler turns them into 503 with `Retry-After` and the code, never an
  unhandled 500.
- `cli._start_writer_lease` builds it all and `_run_startup_recovery` runs the recovery (it returns
  the summary for `writer.recovery.summary`). The API server runs `uvicorn.Server` so `exit_hook`
  can set `should_exit`; the MCP server's hook is `_exit_drained_process`.
- `automation/end_writing.py` (0.9.11) ends a server's writing: `begin_to_end` refuses new changes
  and asks the running ones to stop, `finish_writes` waits for them, `end_with_the_role` ends the
  process when one still runs. `automation/stop_signal.py` runs these steps on SIGTERM, which
  uvicorn alone would answer by ending the process. It listens from before the server takes the
  lease until it has given it back.
- An HTTP request counts as running until the thread that does its work ends
  (`ActivityRegistry.on_this_thread`), also when uvicorn has cancelled the request.
- `writing_authority.py` guards the file steps. Put `@changes_files` on a function that replaces,
  moves or removes a file of the library, or its body inside `changing_files()`.
  `AutomationService.close()` stops the drain monitor without cancelling the handover. The
  restart reservation remains for the replacement writer. When the MCP exit hook closes the
  service, the monitor can finish without waiting for its own thread.
  `automation/drain_client.py` is the terminal client.
- A scheduled `BeatNeat Desktop.exe automation api` can start without console streams.
  Both the API and browser Review pass `log_config=None` to Uvicorn when either standard
  output or standard error is missing. With both present they use the default console
  configuration. The API server writes standard output and redirected standard error in
  UTF-8 so the Windows launcher can combine them in one log. Review always disables access logs.

</details>

<details>
<summary><strong>Interface parity and the operation reference</strong></summary>

- `automation/interface_map.py` is the one map of typed MCP tools and dedicated routes to
  operations (`ROUTE_OPERATIONS`, `TOOL_OPERATIONS`, `NON_OPERATION_*`, `GENERIC_ONLY_OPERATIONS`);
  `api._route_operation` and `mcp_server._track_tool_calls` use it.
- `scripts/operation_reference.py` reads the dispatch (`AutomationService.invoke`'s `handlers`)
  with `ast` and generates the argument reference and the catalog tables' Effect, Network and
  Confirmation columns in `docs/automation.md` (`--write`, `--check`).
- A new operation needs a catalog row, a dispatch entry, a typed tool and a route named by the
  convention (or a map entry, or a `GENERIC_ONLY_OPERATIONS` reason), a doc table row, then
  `--write`; `tests/unit/automation/test_v0769_interface_parity.py` names whatever is missing.
- Preview routes have their own request models (`*PreviewRequest`) without the execute's
  confirmation fields.

</details>

<details>
<summary><strong>Typed refusals</strong></summary>

- MCP: `mcp_server._typed_tool_refusals` reports an anticipated refusal as a typed tool error.
  The MCP SDK withholds the text of any exception but its own `ToolError`, so a refusal
  (`ValueError`) or a rolled-back rename (`FilenameRenameError`) becomes a `ToolError` whose text
  is "Error executing tool <name>: " and a JSON object: `status` (409 for a rename refusal, 400 for
  another refusal, as on HTTP), `error` (`filename_rename_refused`, `filename_rename_rolled_back`,
  `filename_rename_recovery_required` or `refused`) and `message`; an `UpdateCheckError` (0.8.34)
  gives its `http_status` and `document()` as on HTTP. Other exceptions stay crashes.
- HTTP: `PATCH /v1/settings` maps refusals to 400 (`_refusals_as_400`); the rename handler answers
  409; `UpdateCheckError` 502/503 (`http_status`, `document()`; since 0.8.34 a failed GitHub
  request that is not a refusal is kind `unavailable`, 503, instead of an unhandled 500); writer
  unavailability 503.

</details>

<details>
<summary><strong>Adding an operation</strong></summary>

- A new operation gets a catalog entry, dispatch, a run spec when it runs long, HTTP models and
  routes calling `service.invoke`, and MCP tools; `automation call` is generic and needs no
  change. MCP's `_present` drops unset optional arguments; an HTTP model may allow a preview's
  extra fields (`PlannedBatch`).
- `automation/interface_map.py`: `ROUTE_OPERATIONS` maps routes to operations; some operations
  are generic-only (`preview_database_prune`, `prune_database`, `compact_database`).
- `automation.service.capability_effects` gives each capability's effect (the desktop's idle
  check uses it).
- CLI: `automation runs`, `automation runs wait`, `automation drain --stop-runs`,
  `automation restore-apply` (see [Database, migrations and
  retention](database.md)).

</details>

<details>
<summary><strong>Operations by feature</strong></summary>

- Audio quality and re-audit: four capabilities (`library.audio_quality.analyze`,
  `library.audio_quality.missing`, `library.duplicates.reaudit.preview`,
  `library.duplicates.reaudit.execute`) with HTTP routes and MCP tools.
- Various Artists splits and playlist repair: nine catalog operations (see [Plex](plex.md) and
  [Duplicates](duplicates.md)),
  dispatch, run specs, HTTP models and routes, MCP tools.
- Library statistics: `library.statistics.snapshots.list`, `.get`, `.take` and
  `library.statistics.trend` (routes `POST /v1/library/statistics/...`, MCP tools
  `library_statistics_*`; see "Library statistics snapshots" under [Database, migrations and
  retention](database.md)).
- Analytics: `analytics.metrics`, `analytics.catalog` and `analytics.tracks`
  (`automation/analytics_operations.py`; routes `POST /v1/analytics/...`, MCP tools
  `analytics_*`; see "Analytics: figures, filters and drill-downs" under [Desktop
  UI](desktop-ui.md)).
- Representative covers: see [Artwork](artwork.md). Operation runs: see [Full Auto, tranches, batches
  and operation runs](full-auto-and-runs.md). Recovery limit:
  `settings.recovery_limit` (see [The write path](the-write-path.md)). Library coverage:
  `library.coverage.audit` (see
  [Library audits](library-audits.md)).

</details>

<details>
<summary><strong>One operation, every interface</strong></summary>

- Each operation is a service method with a RunSpec, a FastAPI route, an MCP tool and a catalog
  row (for example `library.approved_placeholders.audit`, `library.spelling_splits.*`,
  `library.approved_contradictions.*`, `library.content_mismatch.audit`).

</details>

<details>
<summary><strong>Cache-only operations beside writes</strong></summary>

- `automation/lanes.py`: `CACHE_ONLY_OPERATIONS` (`library.audio_quality.analyze`) never conflict
  with the write lane while `research_lane_concurrent` is on (`LanePolicy.admit` skips the pair in
  both directions); the lanes document adds `cache_only_operations`. A tranche job names no paths,
  so its scope is `UNBOUNDED` and it overlaps every research chunk.

</details>

<details>
<summary><strong>Narrowing research around held files</strong></summary>

- `research_lane_conflict` = `skip_conflicting`: `LanePolicy.held_paths` gives the exact files of
  a research entry that a running write holds (all of them beside an unbounded write), or None
  when the entry cannot run on part of its files (another lane, folders named as roots, an
  unbounded scope, or research and writes taking turns).
- `ActivityRegistry._narrowed` / `take_narrowing` (`LaneNarrowing`: the files named, the held
  ones, the skipped paths and the writes holding them) for `NARROWABLE_OPERATIONS`
  (`library.deep_research`, `library.identify`, `library.fingerprint`, `library.process`) over
  `NARROWABLE_TRANSPORTS` (`http`, `mcp`, `cli`); consumed by `identify`, `fingerprint` and
  `process_library`.

</details>

<details>
<summary><strong>Status and activity documents</strong></summary>

- `system.activity` reports `provider_limiters` (`provider_runtime.shared_limiter_statistics()`)
  and `recovery_usage`; `system.status` reports the MusicBrainz mirror's health; `plex_status`
  reports `available` / `health`; `system.sqlite_status` and `system.sqlite_update_check` report
  the bundled SQLite.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Settings, curation rules and profiles](settings-and-rules.md) · Next: [Desktop UI](desktop-ui.md)
