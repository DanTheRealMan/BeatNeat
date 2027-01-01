# Servers, clients and runs

**[Automation](../automation.md)** · Previous: [Safety model](safety-model.md) · Next: [Common recipes](../automation.md#common-recipes)

An API or MCP server is a long-running process that holds the database writer lease, runs startup
recovery, accepts several clients at once and runs long operations as durable operation runs. This
section explains readiness, drains and deploys, the research and write lanes, and the runs.

## Local server controls

Run these commands from the same installation and account as the API server. They use a
private Windows pipe or a local socket. They work before the HTTP listener is ready. Leave
out `--port` for the default, 8765. Use `--json` on the first four commands for scripts.

| Command | Effect |
|---|---|
| `beatneat status --json` | Read the current startup step, writer and work counters from memory. Use `beatneat automation status` for the library health report. |
| `beatneat start` | Start the windowless local API server if its address is free. |
| `beatneat stop` | Stop accepting changes, then let current work finish. Add `--pause` to pause jobs at a safe point. |
| `beatneat restart --pause` | Pause work and restart a server managed by the icon or a verified sign-in entry. Omit `--pause` to wait for jobs. Leave the command running until the new process starts. |
| `beatneat tray --port 8765` | Open BeatNeat status. Add `--start-server` to start the server if needed. |

The server rechecks the local peer, installation, process start and current work before
acting. A missing response gives no permission to start a replacement. If the server
started in a terminal, use the original command to restart it. For a scheduled server,
use Task Scheduler. A listener from another account or installation gets no commands.

The icon subscribes to startup, update, stop and activity changes. The server sends only
its generation and the new sequence number to the verified subscriber. The icon checks
the sender and requests a fresh snapshot. It also checks once a minute while idle and
every two seconds while showing the menu or following work. An open status panel
checks once a second. Failed reads back off to a minute. Reads never overlap or
repeat a command.

Opening the panel and choosing **Check again** ask the verified server for
the last database backup time, database file size and free space on its volume.
The reply also carries the disk warning level. The check compares free space with
`cache_space_warning_percent` (hint), `recovery_min_free_percent` (attention)
and the database backup size estimate (attention). This display does not change
write checks. Ordinary status polls reuse the result for the same instance
without querying the database. A server change clears it.

The [Health window](../user-guide/automation-server.md#see-what-is-running) requests
these details and the startup results from the same verified instance. The private
read accepts a yes or no choice for checking the recovery and saved music folders.
Drives used by several folders share a role number in the reply. The server keeps
filesystem identifiers private. Only **Check now**
requests this check. The caller cannot supply a path. The reply contains counts,
sizes, thresholds and timestamps. No folder names or log text cross the channel.
One worker has a second to collect the results. A slow disk call can finish later.
Until that worker exits, another request cannot start a second check.

The desktop-only **Logs** tab has a separate reader. When the tab opens,
`application/tray_logs.py` reads up to 64 KiB from the end of each file listed by
`diagnostic_log_files` (up to four parts each under the current and former names).
It rejects linked or replaced files and shows up to 500 summaries using fixed labels
and local times. A job can select a known name from `application/run_names.py`.
Unknown job labels never appear. `ui/tray_logs.py` drops replies to a hidden tab.
Following stops when the tab closes. Neither the logging settings nor the rotation
policy changes.

**Make a report** uses that snapshot before filtering and the latest health reply.
It makes no new requests. The desktop includes only fixed labels, versions, times,
numeric facts, known exception types and small integer error numbers. It never
serializes a settings document or the original log fields. The preview is the
complete UTF-8 text. A worker verifies the staged file and uses `publish_new_file`
to refuse a name already in use.

The panel can pause, continue or cancel the single job it shows. It uses the same
run manager as Home. Cancel asks first. The server checks the signed-in account,
installation, process, run and segment again. A click for an earlier segment cannot
affect a later one. The panel cannot supply operation names, overrides or new
confirmations. A dropped reply never leads to an automatic second attempt.

These local controls manage a process on this computer. The HTTP and MCP interfaces
provide the shared library operations, including activity, drain and cancellation. They
cannot use the local controls to launch another program.

## Multi-client access and tokens

A running server serves several clients at once: a dashboard that plays tracks, an AI client and
a script. They must always be able to tell a busy server from a stopped one, find the server and
its token without an operator's help, and use a token that can do no more than they need. Liveness
and status therefore never copy or check the database, the tokens are published to user-only
files, and a playback-only token exists beside the full-access one.

**Liveness and readiness.** Answered on the server's event loop, without the database writer, a
worker thread or any lock a write holds:

| Route | Token | Answer |
|---|---|---|
| `GET /health` | none | `{"status": "alive", "application_version", "pid", "started_at", "uptime_seconds"}` |
| `GET /v1/status/busy` (= `/v1/system/activity`, operation `system.activity`, MCP `system_activity`) | full or playback | `busy`, `writing`, `in_flight`, `writes_in_flight`, `operations` (`operation`, `effect`, `writes`, `transport`, `started_at`, `elapsed_seconds`), `last_finished`, `writer_lease` (`held`, `kind`, `other_holder`), `ready` (`playback`, `read_only`, `writes`), `worker_threads` (`busy`, `capacity`), `process`, `concurrency` |
| `GET /v1/system/status` (operation `system.status`) | full or playback | `status`, `schema_revision`, `integrity` (`not_checked` or the last result), `integrity_checked_at`, `integrity_check` (`idle`/`running`), `busy`, `process`, `provider_credentials` (keys a provider rejected, see [Rejected provider keys](library.md#rejected-provider-keys)); `?integrity_check=true` runs SQLite's `quick_check` now on a worker thread (read-only, on the live database; one at a time) |

```json
{"busy": true, "writing": true, "in_flight": 1, "writes_in_flight": 1,
 "operations": [{"operation": "library.full_auto.execute", "effect": "writes media and database",
   "writes": true, "transport": "http", "started_at": "2026-01-01T19:02:11+00:00",
   "elapsed_seconds": 812.4}],
 "writer_lease": {"present": true, "held": true, "kind": "automation API server"},
 "ready": {"playback": true, "read_only": true, "writes": true},
 "worker_threads": {"busy": 3, "capacity": 40}}
```

Every HTTP request, MCP tool call and `automation call` registers its operation in the process's
activity registry (`automation/activity.py`); probes do not register themselves.

**Concurrency guarantees during a Full Auto, Apply or repair batch** (tested with a fake write that
holds the database writer while more requests than the server has worker threads are blocked):

| Operation | Behaviour |
|---|---|
| `/health`, `/v1/status/busy`, `/v1/system/status` | answer at once, even with every worker thread busy |
| `library.play` / `.stop` / `.pause` / `.resume` / `.status`, `plex.track.links` | answer at once while a worker thread is free (the player is its own engine; the inventory is read only) |
| read-only queries (inventory, Review, History, audits) | run beside the write (SQLite WAL readers never wait for the writer) |
| a second write | waits for the database (60 s busy timeout); refused by the exact source identity checks when it touches a file another write changed; Full Auto serializes its own writes |
| a write of another BeatNeat process | refused while this server holds the writer lease (the desktop app's too; it opens read-only) |

**Tokens and their files.** At start, `automation api` resolves its full-access token: `--token`,
else `BEATNEAT_API_TOKEN`, else a stable token generated once and kept in Windows Credential
Manager (`keyring`, service `beatneat`, user `automation-api-token`; a token of 0.9.0 and earlier,
under `mp3-cleaner`, is copied there). With
`automation_playback_token_enabled` (default on) it also issues a playback-only token
(`BEATNEAT_API_PLAYBACK_TOKEN`, else stored as `automation-api-playback-token`). Then it
publishes, unless `automation_token_file_enabled` is off:

The default Windows folder is `%LOCALAPPDATA%\DanTheRealMan\BeatNeat` for a new library
or `%LOCALAPPDATA%\DanTheRealMan\MP3 Cleaner` for an existing one. Use the path shown in
**Settings > Automation > Automation access** for the files and bridge examples below.

| File | Content |
|---|---|
| `automation-api-token.txt` (`automation_token_file`) | the full-access token |
| `automation-api-playback-token.txt` (`automation_playback_token_file`) | the playback-only token |
| `automation-api.json` (beside the playback token file, else the API token file) | `url`, `host`, `port`, `pid`, `started_at`, `application_version`, `token_file`, `playback_token_file`, `client_retry_seconds`, `health`, `busy`, and `restart`: how the server was started (`schema` `mp3-cleaner-server-restart-v1`, `command`: the interpreter and its exact arguments, `cwd`, `log_file`: the file its output is redirected to or null, `token_environment`: the names of the token variables it read), for a desktop that drains it (no token) |

Each file is created with a protected DACL holding one entry, full control for the current user's
SID (`D:P(A;;FA;;;S-1-5-21-...)`; mode 0600 elsewhere), filled, renamed into place and read back;
if the permission cannot be set or verified, the file is not written and the server says so on
stderr (it still serves). The server prints where each token came from and which files it
published, never a token. A credential store that cannot be used leaves an ephemeral token for that
run (said so).

**Scopes.** The playback token may call `POST /v1/library/play`, `/play/stop`, `/play/pause`,
`/play/resume`, `GET /v1/library/play/status`, `POST /v1/plex/track-links`, the three probes, and
`POST /v1/operations/{operation}` for `library.play*`, `plex.track.links`, `system.status` and
`system.activity`; anything else answers `403 {"detail": {"error": "token_scope_refused", "scope":
"playback", ...}}`. Scopes are a table in `automation/access.py` (`SCOPE_OPERATIONS`,
`SCOPE_ROUTES`); a further scope is one more entry.

**Stopping an MCP server.** Press Ctrl+C in the terminal running `beatneat automation mcp`.
The server can stop even if the connected app still has the input pipe open. BeatNeat
stops accepting changes and gives work already in progress time to reach a safe stopping point.

**A playback client of the running instance.** `beatneat automation mcp --client` serves the
playback tools over stdio by forwarding them to the running API server with the published playback
token: `library_play`, `library_play_stop`, `library_play_pause`, `library_play_resume`,
`library_play_status`, `plex_track_links` and `beatneat_readiness` (`GET /v1/status/busy`). It
never opens the database and starts no server. A call retries (connection refused, timeout,
502/503/504) for the retry window (`client_retry_seconds` from the connection file, the setting
`automation_client_retry_seconds`, default 45 s; `--retry-seconds` overrides), re-reading the
connection file each time (the port may change), and re-reads the token file once on a 401. It is
distinct from `--playback-only`, which starts its own process with its own player.

Because a process run from the virtual environment holds its `beatneat.exe` open (which blocks a
deploy into that environment), the same bridge is a standard-library file that can be copied out:

```powershell
beatneat automation playback-bridge --install
$bridge = "$env:LOCALAPPDATA\DanTheRealMan\BeatNeat\bridge\beatneat_playback_bridge.py"
claude mcp add --scope user beatneat-playback -- "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" $bridge
```

The bridge speaks the MCP `initialize` handshake (protocol revisions 2024-11-05 to 2025-11-25);
`beatneat automation mcp --client` runs the same bridge. BeatNeat reports its own version there.

### The extension for the Claude app

`BeatNeat.mcpb` adds the playback client to the Claude app, which then shows BeatNeat's name, version
and icon.

1. Save it: **Settings > Automation > Automation access > Play from the Claude app**, or
   `beatneat automation claude-extension --output <file>`.
2. Double-click the file and choose **Install** in the Claude app. Or drag it onto the app's
   **Settings > Extensions** page.
3. If the Claude app's `claude_desktop_config.json` has an earlier entry for the same bridge, remove
   the entry and restart the app. Otherwise every tool is there twice.

| Question | Answer |
|---|---|
| What does it start? | With a BeatNeat that setup installed: `beatneat.exe automation mcp --client`. Otherwise the standard-library bridge in the package, with the Python that BeatNeat's environment was made from. |
| Is a token in the file? | No. The bridge reads the playback-only token file at each call. |
| Can another computer use it? | No. It names the program on this computer by its full path. Save one there. |
| What after a BeatNeat update? | It keeps working while the program or the Python it starts stays in its place. Save and install it again to show the new version. |
| Can setup update BeatNeat meanwhile? | Quit the Claude app first, also beside the clock: the extension keeps the installed program open. |

The package follows the [MCPB manifest](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)
0.3. The same BeatNeat version on the same computer gives the same bytes. Only you can read the file.

**For a page** the server is `host:BeatNeat`. Claude puts the local server's name after `host:`, with
every character other than a letter, a digit, `_` and `-` replaced by `_`. The manifest has the same
spelling in `name` and `display_name`. A call without `player` uses BeatNeat's own player;
send `player: "default_app"` for the Windows player.

**By hand.** The bridge's `command` and `args` also work in `claude_desktop_config.json`
(`"command": "<python.exe>", "args": ["<...>\beatneat_playback_bridge.py"]`). The Claude app then shows
the entry's key as its name, and a page calls `host:` plus that key, such as
`host:beatneat-playback` for [the playback-only server](playback-and-track-links.md#playback-only-mcp-server).
BeatNeat does not edit any Claude configuration for playback.

## Terminal calls

`beatneat automation call` reads the library in the terminal process. For an operation that
changes the database or files, it takes the writer lease for the call. If the local API server
already holds writing for this library, the command sends the operation to that server once.
This works whether you started the server yourself or the desktop started it for you.

The terminal checks the private connection file, uses the same access lookup as
`automation runs` and verifies the server's process, version, readiness and current writer lease.
The request names that same lease. A server on a different computer or database cannot take
the call. If the desktop or another program holds writing, or the server cannot be verified,
the command names the holder and exits with code 2. Wait for the holder to finish, close it
or check the API server's published connection.

- **Files.** The terminal reads `--input-file` and `--csv-file` and writes `--csv-output`.
  These paths can be relative to the terminal's folder. Use absolute paths inside the JSON
  when sending work to the server, including paths inside lists and nested operations.
- **Previews.** Use the confirmation returned by the preview. BeatNeat checks saved
  confirmations again, including those made before the server started. Three read-only
  previews keep their plans in memory and go to the server while it holds writing.
  They are `review.approve_all.preview`, `artwork.embed.preview` and
  `artwork.cover_only.preview`. If the writer changed, run the preview again and review it
  before confirming. An expired Approve all preview still returns
  `{"status": "preview_expired"}` with exit code 0. A refused cover write exits with code 2.
- **Results.** The terminal announces forwarding on stderr. Scripts still get the operation's
  JSON on stdout. The command returns when the server has finished. If you stop it with Ctrl+C,
  the server goes on with the change. If the connection breaks, the change may have run. In
  both cases the command exits with code 2 and never repeats the request. Check **Activity**
  before trying again.
  For longer jobs, use [operation runs](#operation-runs) to follow progress.

## Writer readiness, drain and restart

**While the server is starting or stopped.** A local connection can loop back to the client
itself if the system assigns it the server's port. The desktop, setup, playback bridge and
terminal check both ends of the socket before sending a request. Setup keeps waiting for a
valid health check. The bridge can retry a readiness check within its retry window. An invalid
HTTP status line cannot confirm a drain and does not cause the bridge to repeat a playback
command. The status icon uses a separate local channel.

**Recovery whenever the lease is taken.** The API and MCP servers take the database writer lease
when they start and run startup recovery once they hold it. A server started while the previous
process still holds the lease (for example restarted before the old process had exited) takes the
lease later, from its heartbeat or a write's retry, and recovers then: recovery runs at start before
the server answers, else in its own thread as soon as the lease is taken. While recovery runs,
writes are refused, so a write never meets an unrecovered database.

If a local writer misses 90 seconds of heartbeats, the waiting server checks its process number
and start time. While that program lives, the server stays read-only. `system.activity` gives
the program, process number and last response in `writer_lease.other_holder`. Wait for the
writer to respond or close it to free writing. BeatNeat never ends it for you.

**Refusals instead of a 500.** A write this server cannot run now is refused before it starts
(the catalog effect `writes media`, `writes database` or `writes media and database`), and a write
statement that still reaches the database is refused by the lease's guard:

| Code | When | HTTP | Retry-After |
|---|---|---|---|
| `writer_lease_unavailable` | another BeatNeat process holds the writer lease (this server is read-only) | 503 | 20 |
| `writer_recovering` | startup recovery is running or a local writer has stopped answering | 503 | 10 |
| `writer_draining` | this server is draining for a restart (`system.drain`) | 503 | 30 |
| `installation_changed` | the running process detected a change to its installed package | 503 | 20 |

The HTTP body is `{"detail": {"error": "<code>", "message": "...", "retry_after_seconds": N,
"writer": {...}}}`. MCP reports the server's message. A [terminal call](#terminal-calls) that
cannot take the lease or reach its verified local API writer exits with code 2.
Writer-lease and drain refusals apply to writes. An installation change also stops new reads,
status calls, playback and previews while the process exits for restart.

**Readiness.** `system.activity` (HTTP `GET /v1/status/busy` and `GET /v1/system/activity`, MCP
`system_activity`) adds `writer`:

```json
{"ready": {"playback": true, "read_only": true, "writes": false},
 "writer": {"state": "recovering", "writes_accepted": false, "lease_held": true,
            "lease_acquisitions": 1,
            "recovery": {"state": "running", "runs": 1, "late": true,
                         "started_at": "2026-01-01T20:01:05+00:00", "finished_at": null,
                         "seconds": 12.4, "error": null, "summary": null},
            "drain": null}}
```

`state` is `read_only` (another process holds the lease), `recovering`, `ready`, `draining` or
`drained`; `ready.writes` is true only while new writes are accepted. `recovery.summary` is what
the last recovery did (`transactions`: the counts the server prints at start, including
`judgments_remembered`; `interrupted_jobs_released`). `writer` is `null` for a one-shot status
query. The desktop holds the lease too while its window is
open, if it was free at start: a server then reports `read_only` with the holder `desktop app`.

**Drain and restart for a deploy.** `system.drain` (HTTP `POST /v1/system/drain`, MCP
`system_drain`, generic `automation call system.drain`) stops accepting new write operations at
once, waits until no write operation is in flight (each finishes at its own boundary: a Full Auto
batch, a duplicates removal or an artist-name unification batch ends as it would and returns its
result to its client), then with `exit_when_drained` (default `true`) shuts the server down
gracefully, releasing the writer lease. Arguments: `exit_when_drained` (boolean, default `true`),
`wait_seconds` (0-86400, default 0: answer at once; otherwise wait that long for the drain) and
`reason` (a note, up to 500 characters). While draining, `writer.drain` reports `requested_at`,
`reason`, `exit_when_drained`, `writes_in_flight`, `drained`, `drained_at` and `exiting`.
`system.drain.cancel` (HTTP `POST /v1/system/drain/cancel`, MCP `system_drain_cancel`) accepts
writes again unless the server has started exiting. The MCP server ends its process once drained
(after releasing the lease and closing the database); the API server stops gracefully.

The writer places a restart reservation in the application data folder before it drains. The
reservation survives its exit. A desktop started in that interval waits before opening the
database. The replacement server verifies the current installation, takes the writer lease and
finishes startup recovery before clearing the reservation. A successful cancellation clears the
reservation while the original server still holds the lease. If the replacement cannot verify
the installation or finish recovery, the reservation keeps the desktop waiting.

The terminal drives a deploy with one command, without opening the database:

```powershell
uv run beatneat automation drain --reason "deploy" --wait 3600
# drain: exited   (exit status 0) -> update, then start the new server
uv run beatneat automation api
```

`automation drain` posts the drain, prints what is still in flight while it waits, and returns once
the server's process has exited (`drain: exited`, status 0). `--no-exit` keeps the server running
once drained (`drain: drained`; writes stay refused until `automation drain --cancel`); `--wait`
(default 3600 s; 0 returns at once) bounds the wait (status 1 when not drained in time: new writes
stay refused, run it again to keep waiting); status 2 when the server cannot be reached or refuses.
It finds the server and the full-access token like other local clients: `--url` and `--token`, else
`BEATNEAT_API_TOKEN`, the published connection file (`automation-api.json`, `--connection-file`)
and its token file, else the OS credential store; the token is never printed. A driver loop that
gets 503 `writer_draining` should stop instead of retrying (no STOP file needed). With operation
runs in flight (a tranche job's rest), drain with `--stop-runs`: each run pauses at its next safe
boundary and the restarted API server resumes it ([deploying while runs are in
flight](#deploying-while-runs-are-in-flight)).

**From the desktop.** A desktop window that opened read-only because this server holds the writer
lease offers **Take over writing…** (its Read-only chip and its read-only banner). After a
confirmation that names the server and says that a running batch finishes first and that the server
stays stopped while the window writes (and that the window starts it again when it closes:
`restart_drained_server_on_close`, `restart` by default, or `leave`), the window does what
`automation drain` does, on a background thread: it finds the server through the published
connection file and token, `POST /v1/system/drain` with `exit_when_drained: true` and the reason
`desktop app: Take over writing`, and polls `GET /v1/status/busy` until the process has exited, for
at most `desktop_takeover_wait_minutes` (60 by default; 1-1440); then it takes the lease itself
(startup recovery first). It drains only the server the lease names: the connection file's `pid` and
the busy document's `process.pid` must both be the holder's process, else nothing is asked.
The authenticated drain response includes `writer.restart_reservation` when that request created
the reservation. An already-open desktop uses that response and the exact holder identity to
complete its confirmed takeover. Status and later drain responses omit the reservation ID.

A server that does not answer, a refused token or a drain not finished in time leave the window
read-only. The desktop never cancels a drain on its own: after a drain not finished in time or a
stopped wait, its "Still read-only" notice offers **Let the server continue (cancel the drain)**,
which repeats the same identity checks (`busy` only) and then sends `POST /v1/system/drain/cancel`
(`system.drain.cancel`, as `automation drain --cancel` does) and shows the answer: `cancelled:
true`, `cancelled: false` (not draining), or a refusal. Once the server starts exiting, both
the dedicated and generic HTTP routes return 400 with `X-BeatNeat-Error: writer_exiting` and the
usual `detail` text. The desktop goes by the header alone, never by the text. It stays
read-only until the next change can take the lease after exit. Other refusals show a warning.
The desktop never drains the MCP server or another desktop window.

Once drained the server stays stopped while the desktop writes. When the window that drained it
closes it starts the server again (`automation/server_restart.py`): the connection file's `restart`
block (read before the drain) is started detached, from its `cwd`, with its output appended to
`log_file` after a "restarted by the BeatNeat desktop" line, and the drained full-access token in
`BEATNEAT_API_TOKEN` (never on the command line); the new server runs read-only until the desktop
releases the lease (about 20 s) and then takes it with its own startup recovery.

Nothing is started while the drained process still runs (a cancelled drain), while another process
holds the lease, or with `restart_drained_server_on_close` `leave`. A failed start is recorded in
`server-restart-failed.json` beside the database and shown as a banner at the next desktop start; a
server without a `restart` block (an older version) is named at the close with how to start it
(`automation api`).

**Handing writing to the server (0.8.59).** The other way round, a desktop window that writes while
this server runs read-only beside it offers **Hand writing to the server…** (its **Writing here**
chip and Settings > Automation > Automation access). It finds the server like the
server-backed tools do: the user-only connection file and token file, a loopback address, a live
`pid`, and a `GET /v1/status/busy` answered by that process with `writer.state` `read_only`. Then:

1. it waits until nothing runs or is queued in the window (or the user cancels; nothing changes);
2. it starts no new change, lets go of the lease, and posts `POST /v1/system/take-writing`
   (`system.take_writing`, `wait_seconds` 5);
3. it reads the lease row without writing until the server's process holds it, for at most 30 s;
4. it stays read-only beside the server, and its server-backed tools go through it.

When the server has not taken the lease within 30 s (no answer, a refusal, an older server without
the route), the window takes the lease back (startup recovery first) and says so; when another
process took it first, the window names it. A read-only server would also take a freed lease by its
heartbeat within about 20 s.

`system.take_writing` (also `beatneat automation take-writing`, which finds the server like
`automation drain`) makes a read-only server the writer at once when no other process holds a live
lease; `wait_seconds` (0-60, `--wait`) keeps trying meanwhile. It answers `taken`, the `writer`
state (`recovering` while its startup recovery runs) and a `message`; when not taken it names the
`other_writer` (`kind`, `on_this_computer`). It never takes a live lease and is refused while the
server drains. `automation take-writing` exits 0 when the server writes, 1 when another process
still does, and 2 when the server cannot be reached or refuses.

**The desktop waits for idle.** Before its confirmation the desktop reads `GET /v1/status/busy` once
and names the `operations` in flight and `last_finished`. With the default choice it then reads the
same route every 5 s and posts `system.drain` only once `operations` is empty and
`last_finished.finished_at` (any operation, reads included; `process.started_at` when none has
finished) is at least `desktop_takeover_idle_seconds` old (120 s by default; 10-900 s); after 30
minutes (fixed) without such a pause it asks nothing and stays read-only. A read-only desktop cannot
save settings and uses the values it loaded at its start; `settings.update` through this server
changes them for the next desktop.

Background work is never waited for. Its entry in `operations` has `background: true` (today the
background read of BPM, key and mood tags, `_scheduled_by` `playlist_tag_catch_up`), and its end
is not `last_finished`. Every drain (and Stop or Restart in the status menu) pauses it at its
next chunk, and the next writer's look continues it. Only a run the schedule submitted is
background work; a request's own `_scheduled_by` is dropped.

"Drain now" skips the wait. The probe routes (`/health`, `/v1/status/busy`, `/v1/system/activity`,
`/v1/system/status`) are not registered as work, so polling them (the desktop's or another client's)
never counts as activity.

An [operation run](#operation-runs) is in `operations` while it runs, so the wait waits for it; a
paused run is not in flight, and reading runs is a probe too. The desktop's drain does not pass
`stop_runs`: after **Drain now** a running run finishes before the server exits (within
`desktop_takeover_wait_minutes`, else the window stays read-only); `automation drain --stop-runs`
pauses the runs instead.

**Fast starts.** A whole-database `PRAGMA foreign_key_check` is slow on a large database (about
half a minute on a 12 GB one), so it runs only after a migration was applied, or when asked:
`automation api --foreign-key-check` / `automation mcp --foreign-key-check` (read-only; a violation
refuses to start). Startup recovery remembers the recovery-required entries it already judged and
left as they were (cache folder `recovery-judgments-v1.json`) and skips them while their journal and
files are unchanged; see [How BeatNeat works](../business-logic/safety-gates.md#startup-recovery-memo-0769).

<a id="deploying-with-runs-0792"></a>
## Deploying while runs are in flight

**Why.** A tranche job's "rest" (the tracks after the pilot's gate) can run for many hours, and a
deploy should not wait for it. `system.drain` counts an operation run like a synchronous write, so
a drain without `stop_runs` waits until the run has finished (by design). With `stop_runs` the job
stops between two tracks of a Full Auto batch (Full Auto looks at the stop before and after each
track), between two recorded reviewer decisions and between two checked files; a drain keeps an
operator's pending pause as the operator's; and the restarted API server resumes the runs the
drain paused on its own (setting `operation_runs_resume_after_restart`, default `automatic`), so an
unattended deploy never leaves the rest paused.

**The sequence.**

```powershell
# 1. What runs now (optional): the tranche job, its step and position.
uv run beatneat automation runs list --status active
# 2. Drain: new writes are refused at once, every run stops at its next safe boundary
#    (paused, stop_reason drain), and the server exits once nothing is in flight.
uv run beatneat automation drain --stop-runs --reason "deploy" --wait 3600
# drain: exited   (exit status 0)
# 3. Deploy (update the installed copy), then start the new server.
uv run beatneat automation api
# 4. The server takes the writer lease, runs startup recovery, accepts writes and then
#    resumes the drained runs; check them:
uv run beatneat automation runs list --status active
uv run beatneat automation runs wait <run_id> --wait 60
```

HTTP: `POST /v1/system/drain` with `{"stop_runs": true, "exit_when_drained": true, "reason":
"deploy"}`; MCP `system_drain` with `stop_runs`. The drain's `stopped_runs` names the runs asked
to stop; `--wait` only has to cover the work in flight up to the next boundary (for a tranche job:
the track Full Auto is writing, its research included, and the batch's own Plex pass), not the
rest.

**What to check after the start.**

- The server's stderr: `operation runs: resumed 1 run(s) a drain paused before the restart:
  <run_id> (library.tranche.execute)`, and `left N run(s) a drain paused for
  operations.runs.resume` for the ones it did not resume.
- `GET /v1/status/busy` (`system.activity`): `runs.restart_resume` is `{at, policy, resumed:
  [{run_id, operation, status}], left_paused: [{run_id, operation, reason}]}` (`reason`:
  `needs_confirmation` with the `preview` to make, `manual`, `refused` with the `message`,
  `writes_not_accepted`, `scheduled` with the `schedule` that continues it in its own window,
  such as `overnight_measure`, or `playlist_tag_catch_up` for the background read of BPM, key
  and mood tags, which its next look continues); `null` until the server has looked.
- `operations.runs.get <run_id>`: `status` `running` (or `queued` while its lane waits),
  `segment` 2, `segments[0]` with `stop_reason` `drain` and `resumed_after_restart: true`; at the
  end `completed` with both segments.
- `library.tranche.get <tranche_id>`: the step it continued in, `counts.state` (the tracks
  written before the drain stay `written` with their receipts; the others go from `recorded` to
  `written` or `not_written`), and the receipt once completed.

**Where a tranche job stops.**

| Step | Stops | Left for the resume |
|---|---|---|
| `freeze` | between files | the files not frozen yet |
| `pilot_record`, `record` | between items | the items still `pending` (an item's decisions are recorded with its state) |
| `pilot_write`, `write` | between the batch previews of the plan; between the tracks of a Full Auto batch and between batches | the tracks not reached stay `recorded` and are planned again; a written track keeps `written` and its receipt |
| `pilot_verify`, `gate` | run to their end (reads, seconds) | — |
| `plex` | between chunks and inside the Plex check and the paced re-sync | the step runs again over every written track |
| `finish` | before the cover retries | the retries (album changes already written again are marked) |
| `unwritten` | between files | the files not compared yet |

Other runs stop where their `controls.stops` says (`between_items`: between tracks, files, groups
or batches); a run that cannot stop between items (the duplicates removal, the repairs, a Plex
artist merge) finishes first and the drain waits for it.

**Guaranteed.**

- *Nothing written twice.* A resumed job plans and writes only the items still `recorded`; a track
  written before the drain keeps its state, its receipt (`detail.full_auto`: the metadata, file
  name and artwork operation ids), one write attempt and its bytes, and the transaction journal
  holds one committed file transaction for it. A track that a process ending without a drain may
  have written is told apart by its frozen hash (`written_by_an_earlier_attempt`).
- *Nothing skipped.* The `plex` step (the Plex check of every written file and, with automatic
  Plex sync, the paced re-sync), `finish`, `unwritten` and the receipt run after the resume over
  every item, the ones written before the drain included; after a drain during the pilot's writes,
  `pilot_verify` and the gate see every pilot item. Full Auto's own Plex pass of the batch the
  drain stopped may be cut short; the `plex` step covers those tracks.
- *Lanes as at submit.* The resume keeps the run's arguments, so its lane scope (a tranche job's
  item paths): research on the job's files waits for it (`lane_conflict`), research on other files
  runs beside it, and the write lane holds it once. Research already on its files when the server
  starts makes the resumed run wait `queued` until it ends ([research
  lane](#the-research-lane-beside-writes)).
- *Once.* A resume claims the paused run in the database: an operator's `operations.runs.resume`
  at the same moment is refused ("no longer paused") and changes nothing; another look (another
  startup recovery) finds nothing left to resume.
- *Never while the server cannot write.* The server looks only once it accepts writes (lease held,
  startup recovery finished, not draining: `ready.writes`); a server that starts read-only (the
  desktop holds the lease) looks when it has taken the lease and recovered.

**Not resumed on its own.** A run an operator paused (`operations.runs.pause`, also when asked
before the drain), a cancelled run, an interrupted one (a process that ended without a drain: a
crash, a kill, a power cut; the next start reports it `interrupted`, and `operations.runs.resume`
starts it as a new run with `resumed_from`, the tranche job continuing where it stopped), a run
whose resume needs a new preview (Full Auto, `plex.sync.execute`, the duplicate removals, the
recovery restore and its Undo: preview the paths left and `automation runs resume <run_id> --input-file
resume.json` with its `confirmation_id`), runs on the MCP server (a stdio MCP server lives only as
long as its client; resume them there yourself), and every run when
`operation_runs_resume_after_restart` is `manual` (then step 4 is `automation runs resume
<run_id>` for each run `left_paused` names). The desktop's **Take over writing…** drains without
`stop_runs`, as before.

**Starting without resuming.** With no server running, a one-shot `automation call` changes the
setting or ends the run before the start: `uv run beatneat automation call settings.update
--input-file manual.json` with `{"changes": {"operation_runs_resume_after_restart": "manual"}}`,
or `automation call operations.runs.cancel` with `{"run_id": "<run_id>"}` (a paused run is
cancelled at once; what it wrote stays written). A tranche job whose run was cancelled is
continued later with `library.tranche.execute` and its `tranche_id`. The paused segment's record
says `resumed_after_restart`, `system.activity` `runs.restart_resume` says what the server resumed,
`operations.runs.resume` refuses a run another resume took, and `system.drain` keeps an operator's
pending pause.

<a id="operation-runs-0778"></a>
## Operation runs

**Why.** Every direct automation call is synchronous: a client waits for the result, sometimes
for more than an hour, and only that client holds it. A closed pipe or a killed client would lose
the receipt of a write that had committed (it could only be rebuilt from the journal). A **run** is
the asynchronous form of any catalog operation, kept by the server; direct calls stay as they
are.

**Submit.** `operations.runs.submit` takes `operation` and its own `arguments`:

```powershell
uv run beatneat automation runs submit library.full_auto.execute --input-file execute.json --wait 7200
```

HTTP `POST /v1/operations/runs/submit` with `{"operation": "library.process", "arguments": {"paths":
["..."]}}`, MCP `operations_runs_submit`, or `automation call operations.runs.submit --input
'{"operation": "library.roots.list"}'`. The operation is admitted exactly as its direct call would
be: the write gate refuses it while the server is read-only, recovering or draining (HTTP 503 with
`Retry-After`; nothing is stored), and an execute still needs its preview's confirmation. The answer
comes at once: `run_id` (32 hex characters), `status` `running`, or `queued` while the operation's
lane is busy ([research lane](#the-research-lane-beside-writes)); `waiting_for` in `progress` says
what it waits for.

The operation runs on a thread of the server and does exactly what the synchronous call does; only
where its result goes differs. In a one-shot process (`automation call` without a server) there is
no thread that outlives the call, so the run runs to its end before the call returns
(`progress.foreground`) and is kept like any other.

**Follow.** `operations.runs.get` (`GET /v1/operations/runs/{run_id}`, MCP `operations_runs_get`)
returns:

- `status`: `queued`, `running`, `paused`, then `completed`, `failed`, `refused`, `cancelled` or
  `interrupted`; `control` (a requested `pause`, `cancel` or `drain` not yet reached) and
  `pause_origin` (0.8.64: who asked that Pause: `user`, the overnight measurement's
  `schedule_window` or `schedule_disabled`, `closing`, or `drain`); `stop_reason` (`paused`,
  `drain`, `closing`, `schedule_window`, `schedule_disabled`, `cancelled`, `process_ended`,
  `refused`, `writer_lease_lost`; `paused` is the user's Pause, `closing` a run its closing
  desktop window paused, the two `schedule_` reasons the overnight measurement's own pauses,
  `writer_lease_lost` (0.8.64) an interrupted measurement segment the writer lease stopped (its
  program lost the lease while it ran or just before it started), written once that program
  holds the lease again, so its last work was not saved); `paused_at` (when a paused run
  paused). A Pause asked before the run stops replaces a weaker one: the user's over the
  schedule's, either over a drain or a closing window (Cancel wins over all), so a Pause another
  client stored before a drain or a closing window keeps its asker. A user's Pause of a run the
  schedule already paused makes that pause the user's (`outcome` `paused_by_you`, `stop_reason`
  `paused`). An interrupted run whose program ended before it reached the user's Pause keeps
  `pause_origin` `user`. A run whose program ended shows `interrupted`, also when another program
  has its process number now;
- `refused` (0.8.61): the operation refused the run before it did any work, and nothing changed.
  The refusal is in `error` (`error` `refused`, `http_status` 400, the `message`). A refusal after
  the work began stays `failed`. `operations.runs.list` takes `status` `refused`, and `failed` no
  longer lists refused runs;
- `progress`: `items_total` and the items `pending`, `running`, `completed`, `failed`, `skipped`,
  `percent`, `position`, `stage`, `message`, `current_items`, `events`, `elapsed_seconds`,
  `waiting_for` (0.8.64: `reason` `reads_finishing` with `count` and `message` while a
  measurement waits for reads still finishing), `writer` (0.8.64: the writer lease the segment
  runs under, its holder; empty without one), `resumed_from`;
- `items` (a page: `items_offset`, `items_limit` 0-1,000, default 100): each item (the run's paths,
  or Plex rating keys) with `state`, `stage`, `outcome` and `detail`. For Full Auto the detail is
  the track's receipt (`metadata_operation_id`, `filename_operation_id`, `artwork_operation_ids`,
  `target_path`, `requires_attention`), recorded as each track finishes, so a run the server could
  not finish still shows what each finished track wrote;
- `result`: the operation's own result (its receipt, unchanged), or `error` (`type`, `message`,
  `http_status` the call would have had, `detail`); `segments`: each earlier segment of a resumed
  run with its own result;
- `controls`: what the run can do now (`pause`, `resume`, `continue`, `cancel`, `stops`,
  `resume_needs`); `labels`, the words every UI uses for them (`pause` **Pause**, `resume`
  **Continue**, `cancel` **Cancel**; the API names stay), and `note`, why a run that cannot stop
  between items pauses or is cancelled only before it starts. `continue` mirrors `resume`.
  `cancel` is true for a queued run, a running one at a supported cancellation point, a paused
  one and an interrupted one that could continue. For a playlist recipe run, `controls.stops` is
  `before_write` and `cancel` becomes false when preparation ends and the write begins.
- `progress` also names `done`, `total` and `percent` of the **whole scope** (the operation's own
  position when it reports one, else its items) and `eta_seconds`: what is left / the measured
  rate (active elapsed / fraction done x fraction left), smoothed, once about 3% of the scope or 20
  items are done (null before, while paused or counting, and after the run ends). A paused run's
  segment ends, so its paused time is never counted.
- `progress.unit_name` is the plain unit (files, tracks, albums), `progress.line` the line every
  surface shows ("524 of 845 files done · 62% · about 8 min left"; "Counting… 12 files so far";
  "Estimating…" in place of the time left at first), and `progress.estimating` is true while the
  time left is not known yet.

  Fill previews and writes, tag Undo and garbled letter repairs use `songs` for
  `progress.unit_name`. The Fill writer shares `library.tags.batch.apply` with ordinary
  tag edits. Only a verified Fill preview supplies the display flag for its run name.

  `progress.unit` says what `done` counts (`position`, the operation's own count, or `items`), and
  each segment record carries `active_seconds`, `run_active_seconds` (every segment's so far) and
  `progress` (`done`, `total`, `unit` when it ended).

  **Resumed runs.** A resumed segment estimates over the whole run: (the earlier segments' active
  seconds + its own) / the fraction of the whole scope done x the fraction left. Its `done` never
  falls below the earlier segments' (the same total: the operation goes over its finished work
  again) or follows them (another total: the operation counts only the work left). Measuring only
  the resumed segment's own pace would show, for example, about 2 h for a genre repair's 80,000
  files that take about 11 h. Segments recorded by older versions keep the own-pace rule.

  What a segment builds on is set at its first count, not before the operation has counted anything
  (otherwise a resumed run would start at 0 done without the earlier time and divide its own minutes
  by the whole run's done fraction: 14 s for 28,000 files left, climbing a second every second). A
  first segment recorded by an older version takes its active time from its own `started_at` and
  `finished_at` (a segment runs without a pause inside it; a later record's `started_at` is the
  run's start, so only the first is safe).

  **When the earlier time is unknown.** When the earlier time is still unknown, the segment
  estimates from its own pace (elapsed in this segment / its own done x what is left) and shows no
  estimate until three steps (a batch each for a batched writer) have completed. Every estimate is
  at least what is left / the fastest pace seen between two completed steps of this segment (the
  time before its first step, a start-up or a pass over finished work, is never a pace).

`wait_seconds` (0-300) waits for the status to change, so a client long-polls instead of sleeping;
`automation runs wait <run_id>` prints the progress to stderr until the run stops (exit status 0
when it completed). `operations.runs.list` (`GET /v1/operations/runs`) lists runs newest first
(`status`: one or several, comma-separated, or `active`; `operation`; `limit` 1-500; `offset`).
Reading a run is a probe: it never registers as work, so polling never makes the server look busy
(`/v1/status/busy`, the desktop's take-over idle check).

**Durable.** The run, its items and its result are in the database (migration
`0067_operation_runs`), written by a flusher thread in short transactions (at most twice a second,
retried while SQLite is busy; never from the operation's own threads, which may hold a write
transaction), and the end of a run is stored before it leaves the activity registry, so a drain's
exit never loses it. A client that disconnects changes nothing; after a server restart the run is
read back as it was. A run a stopped process left `queued` or `running` is reported `interrupted`
(a reader on the same computer sees at once that the process is gone; the next server records it
during its startup recovery), and a finished run never changes (the database refuses it), so an
interrupted run is never reported as a success later. What its finished items wrote is in their
receipts and in the transaction journal as always.

**Pause, continue, cancel.** Every UI names `operations.runs.pause` **Pause**,
`operations.runs.resume` **Continue** and `operations.runs.cancel` **Cancel** (0.8.61: no Stop,
never "Resume" or "Restart"); a run's `controls.labels` gives these words, and this guide names
the operations by their API names.

- **Pause** holds the run at its next safe boundary and keeps its progress. The segment ends
  `paused`: its thread and its write lane let go, so a paused run never blocks other writes, and
  its saved position stays for Continue, after a restart too.
- **Continue** picks the run up where it paused. It never renews a confirmation: a run whose
  preview binds it says so (`controls.resume_needs`) and needs a new preview's
  `confirmation_id`.
- **Cancel** ends the run `cancelled` at its next safe boundary (a queued or paused run at once)
  and discards its progress and saved position, so the next submit begins fresh. What it already
  wrote stays written, with its Undo. Before 0.8.61, `cancel` was the UI's Stop and kept a
  Continue for some operations; to keep a run's progress, pause it.
- An **interrupted** run never changes, so its Cancel is a short `cancelled` record that
  continues it (`resumed_from`): the run is then no longer offered for Continue. Home finds
  the continued runs among all its interrupted cards in one read of the later runs.
- An interrupted run is **continued once**. A second Continue answers with the run that
  continues it (`outcome` `already_continued`) and starts nothing. Continue after its Cancel,
  Cancel after its Continue and a second Cancel are refused. The database decides which
  request came first, also between two clients or two servers.
- **Cancel wins over Pause.** A Cancel from another client while a Pause is still pending ends
  the run `cancelled` and discards its saved position. A Pause never replaces a pending Cancel
  (`outcome` `already_cancelling`).
- `operations.runs.stop` is a **deprecated alias of pause**, kept for older clients
  (`POST /v1/operations/runs/{run_id}/stop`, MCP `operations_runs_stop`, and `automation runs
  stop`, which says it pauses). `automation runs continue` is the same command as `resume`.

A run asked to pause or cancel ends `paused` or `cancelled`, never `completed`, when its operation
saw the request (its `is_cancelled` answered True) or its result says `cancelled` or `stopped`;
one asked after its operation's last check finishes `completed` as it did.

Every Pause, Cancel and Continue answer is the run's document with `outcome` and a plain
`message`: `requested` (at the next safe boundary), `cancelled`, `continued`,
`already_cancelling` or `already_continued`. A request that reaches the run after its last item,
while it finishes, says `already_completed` (`already_finished` when it ended another way). A run
that had finished before refuses the request.

**Where a run stops.** `operations.runs.pause` and `operations.runs.cancel` end a running run's
segment at its next safe boundary, between tracks, for the operations that can stop there:

- `library.full_auto.execute`, `library.process`, `library.deep_research`, `library.identify` and
  `plex.sync.execute`;
- `duplicates.auto_deduplicate.execute`, between groups;
- every operation whose `controls.stops` is `between_items`, among them `library.tranche.execute`
  between two tracks of its Full Auto batch
  ([where a tranche job stops](#deploying-while-runs-are-in-flight)), a Plex artist merge between
  artists, the database prune between its batches, `plex.regroup.execute`, the mixed-covers plan and
  write between albums and `library.delete.execute` between files.

**Plex playlist recipe runs.** Before issuing a preview, executing it, undoing a playlist
change or deleting a saved recipe, the server allows Cancel while it prepares the change. Once
the run starts writing, it records the result and any Undo in the usual way. A client can
continue following the same run after reconnecting. The read-only desktop uses the verified
writer for submission and status reads. After losing a submission response, it matches the
new run's operation and exact arguments. When the confirmed playlist change is already recorded
as edited, its receipt also identifies the result and its Undo.

**Long desktop requests.** Bounded exact previews and approval preparation can take longer
than the default request timeout. Review approval and Apply, Full Auto, filename rename,
Delete and restore, and stopped batch and Full Auto album Undo previews have a 15-minute
budget for these requests. The same budget covers Plex repeat checks and edits that read the
playlist order, the Duplicates removal preview in Tools, the previews of Plex album merges, artist
merges and artist repairs, the Undo of artist repairs, and the confirmed saved-cover writes
initiated from Activity.

**Operations that stop only before they start.** Every other operation stops only before it starts
(its `controls.stops` is `at_end`, and `controls.note` says why): the Various Artists consolidation
(one Plex merge request, finished in seconds), the merge of duplicate Plex albums and the repair of
Plex artist items (each item is written and checked in turn), the rename of files named as another
format (`library.content_mismatch.rename.execute`) and every operation without stopping points of
its own (a one-file Apply, a settings change). Once such a run has started, Pause and Cancel are
refused and the run finishes on its own.

**Writes in chunks.** The duplicates removal, the repairs, the joint-credit and agent-mismatch ids
and the artist-name unification write in chunks of 64 files, each its own transaction with its own
receipt, and stop between chunks. Their Undo reverses every chunk of the run, newest first, and
stops at the first refusal.

A queued or paused run is cancelled at once. Pause of a running Full Auto run holds it after
the active track. Cancel on the paused Full Auto run ends it as `cancelled`, closes its remaining
execution authority and keeps its results and Undo receipts. Pass the observed `paused_segment`
to `operations.runs.cancel` to end only that paused segment. On HTTP, send it as a query
parameter to `POST /v1/operations/runs/{run_id}/cancel`. On the terminal, use `automation runs
cancel RUN_ID --paused-segment SEGMENT`.

A paused run keeps its unfinished items and is not in flight. `operations.runs.resume` runs them
as the run's next segment (`library.process`: all its
paths again, its finished work is reused). Full Auto and `plex.sync.execute` bind their preview to
the exact paths, so a resume names the `confirmation_id` of a new preview of the paths left
(`arguments: {"confirmation_id": "..."}`; `operations.runs.get` lists them; a resume never reuses a
stored confirmation by itself).

An interrupted run is resumed as a new run (`progress.resumed_from`), with the items it had not
finished. Cancel and pause are accepted while the server drains; resume is admitted like submit.

**The drain.** A run's operation counts in `system.drain` like a synchronous write: by default the
drain waits for it to finish. `stop_runs: true` (`automation drain --stop-runs`) stops every run of
either lane at its next safe boundary as `paused` with `stop_reason` `drain`, and a run waiting
`queued` pauses too; after the restart, `operations.runs.resume` continues them. A run that cannot
stop between items finishes first. The restarted API server resumes the runs a drain paused on its
own once it accepts writes, when they need no new preview (`operation_runs_resume_after_restart`;
[deploying while runs are in flight](#deploying-while-runs-are-in-flight)); an operator's pause
asked before the drain stays theirs.

**Retention.** A finished run is kept for `operation_run_retention_days` (default 30 days) after it
finished; the servers delete older ones when they start and every hour. A paused run is kept until
it is resumed or cancelled. Only the run's own record goes; what it wrote keeps its transactions,
journal, backups and Undo.

<a id="research-lane-0778"></a>
## The research lane beside writes

**Why.** Library-scale work researches and writes many groups; researching group N+1 only after
group N is written wastes about a third of the time, but research must never read a file a write is
changing. Inside one Full Auto batch the tool researches the next wave beside its writes, with the
same rate limiters and transactions; the lanes do the same across operations.

**Lanes.** Every operation the transports run is registered in the activity registry; research
(`library.process`, `library.deep_research`, `library.identify`, `library.fingerprint`,
`library.provider_retries.run_due`) is the **research lane**, every operation that writes media is
the **write lane**, everything else is in no lane and is never held back. Each laned operation names
its files: `paths`, `path`, a selection's paths, the successors of a removal, or the folders of a
folder-wide operation; an operation whose files its arguments do not name (an Undo by operation id,
`duplicates.auto_deduplicate.execute`, an album-cohort `artwork.embed.execute`, a
`library.provider_retries.run_due` without `paths`) counts as every file. With
`research_lane_concurrent` on (the default), a research operation and a write run at the same time
when their files are disjoint; one that names a file the other lane is working on is refused before
it starts (HTTP 409 `lane_conflict`, `Retry-After` 30, `detail.conflicts`, `detail.lanes`; MCP: a
tool error with `status` 409; `automation call`: the message), and a run waits `queued` until the
other operation ends.

Off, the lanes take turns (`lane_busy`). Several research operations still run at once and two
writes are still kept apart by exact source identity, as before.

The check runs under the registry's lock with the write gate, so a research call and a write never
both start on one file. Both lanes share the process-wide provider rate limiters (MusicBrainz one
request per second for both together) and the database's short write transactions with the 60 s busy
timeout.

**Seeing both lanes.** `system.activity` / `GET /v1/status/busy` report (`busy`, `writing`,
`in_flight`, `writes_in_flight`, `operations`, `last_finished`, `writer`) and add `lanes`:
`research_lane_concurrent`, `concurrent_now`, and per lane `busy`, `operations` (activity ids),
`runs` (run ids) and `unbounded`; each operation adds `lane`, `scope_paths` and, for a run,
`run_id`; `runs` counts this process's queued, running and paused runs.

**Stopping both lanes.** A drain refuses new operations of both lanes at once (research writes the
database, so it is a write to the drain) and waits for those in flight; `stop_runs` stops both
lanes' runs at their next safe boundary ([operation runs](#operation-runs)).

**Measured effect.** `scripts/benchmark_research_lane.py` (synthetic provider, real database,
writer lease, run manager, lanes and shared limiter) runs six groups of 24 tracks, researched and
written, three ways, with realistic per-track shapes (research: 12 MusicBrainz requests at 1/s; a
write: 1.2 s preparation, 3.1 s apply, 4.9 s Plex) scaled down 25 times.

| Schedule | Writes' own provider requests | Wall time | Saving |
|---|---|---|---|
| Research a group, then write it | 1 per track | 129.3 s | - |
| Research of group N+1 beside the writes of group N | 1 per track | 94.8 s | 26.6 % (ideal 37.9 %) |
| The same, `research_lane_concurrent` off | 1 per track | 129.4 s | 0 % (the research run waits `queued`) |
| Research a group, then write it | none (cache-warm) | 126.2 s | - |
| Research of group N+1 beside the writes of group N | none (cache-warm) | 79.6 s | 37.0 % (ideal 37.2 %) |

Research is not slowed by the writes (1.00-1.08); the writes are, by the shared MusicBrainz limit,
when each written track still asks MusicBrainz (1.42 with one request per track, 1.05 without).
For a long library run whose research and writes take similar time, the measured overlap
efficiency (0.70-0.99) saves about a quarter to a third of the wall time: the most when the written
tracks were researched just before (their lookups cached), less when every written track makes one
more MusicBrainz request.

<a id="production-fixes-0793"></a>
## Storage outages and transient refusals

A volume that stops answering, or a transient storage error, must never fail an item, call a source
damaged or be remembered as a standing refusal. The behavior by area:

| Area | Behavior |
|---|---|
| `library.approved_placeholders.audit`, matching, `library.approved_contradictions.audit` | Only the full epoch date `1970-01-01` (also as a timestamp) and the zero dates are placeholders. The year `1970` and the month `1970-01` are real dates, so approved copies of 1970 songs keep their dates as evidence |
| `library.approved_contradictions.audit` and `.rewrite.preview` | The decision follows the album-choice rules, not the copy decided last (otherwise an artist-album copy could move onto a later Various Artists hits compilation, such as a funk classic onto a genre sampler). A copy on a hits, budget or reissue compilation never decides (a Various Artists original may); a copy on an artist album or single is never proposed onto a compilation; the first artist album wins (singles and Various Artists originals per `album_choice_single_later_album`, `album_choice_single_much_later_album`, `album_choice_album_before_single`, `album_choice_va_original_later_album`); an edition takes the earliest year under the default date rules. Item fields: `decided_by_path`, `role` (`artist_album`, `single`, `va_original`, `compilation`), `authority` (`first_artist_album`, `only_album` ...), `needs_review`, and for a conflict the rules cannot order `review_reason` (`conflicting_decisions`, `artist_album_to_compilation`, `edition_conflict`), `candidates` (each `path`, `album`, `album_artist`, `date`, `role`, `decided_at`) and `proposed` null; `decided_by.role`; result `needs_review_count`, `needs_review_counts`, `proposed_count`. Spelling-only differences (`album_spelling`, `album_artist_spelling`) resolve to the Library's majority spelling of the album (the album artist: the artist-name authority's canonical spelling, else the majority), never a minority one: the deciding copy is listed when it carries the minority spelling (`basis` `library_spelling`), and a tie proposes nothing (the release's title and the name authority, see [the second fix](tags-names-and-identifiers.md#spelling-authority-of-the-contradictions-audit-and-spelling-splits)) |
| `library.tranche.execute` (and operation runs) | A transient storage error (Windows network errors such as `[WinError 1231]`, 53, 59, 64, 67, 121; "temporarily unavailable"), a Full Auto refusal storage could explain (`source_recovery_required`, a transaction source missing or inaccessible) or a volume that does not answer never fails an item or calls its source damaged: the job checks the volumes (the file's drive or share root, and the recovery folder's) four times with backoff over `source_outage_wait_seconds` (default 120), reads the affected files again (a rescan of rows a read failure marked, a new integrity audit of rows it failed) and retries them (`storage_rechecks` in the item detail; a refusal storage could explain is retried once while the volume answered all along); when the volumes stay silent it pauses at the item boundary: the job's `status` `paused`, `stop_reason` `source_unreachable`, the items not finished `recorded`; the result adds `paused` true, `stop_reason`, `unreachable` (`roots`, `since`, `step`, `error`, `paths`) and `outages` (each wait). The freeze and unwritten checks wait the same way instead of calling a file missing; the record step records again |
| `operations.runs.*` | An operation that pauses itself is stored `paused` with its `stop_reason` (`source_unreachable`). A background server checks such runs every 30 seconds and resumes each once every volume root in its result answers and it accepts writes (`operation_runs_resume_after_outage` `automatic`, the default; `manual` leaves them for `operations.runs.resume`); the paused segment's record says `resumed_after_outage`. `system.activity` `runs.outage_resume`: `at`, `policy`, `resumed` (run, operation, status, roots) and `waiting` (run, operation, `reason` `unreachable` / `manual` / `writes_not_accepted` / `needs_confirmation` / `refused`, roots) |
| `library.tranche.preview` / `.execute` | Argument `retry_refused` (default false): the job's Full Auto batches are planned with the standing refusals taken in again (bound into the preview's `confirmation_id` and kept with the job, so a resume by `tranche_id` keeps it); a retry after a storage re-check always takes them in. The preview adds `standing_refusals` (`index`, `path`, `code`, `message`, `last_seen`), `standing_refusal_count`, `retry_refused` |
| Planned batches (`library.full_auto.batches.*`, tranche jobs) | A refusal whose message names a transient storage error or a recovery location that could not be inspected, whose volume does not answer, or whose source failed only an earlier unreadable read (a scan's network error, an integrity finding `unavailable` / `read_failed`) is never remembered as a standing refusal |
| `library.scan`, `library.integrity_audit`, Full Auto | A file whose volume does not answer (a transient network error, a missing file on a silent volume) keeps its inventory row: the scan records no read error and the integrity audit no failure (the batch result's `unreachable_results`; finding code `unreachable` never stored). Full Auto's preflight reads again (rescan, integrity audit) a row an unreadable moment left `error` with a network error, or failed only for an unreadable read, when its file answers now (event `unreachable_reads_rechecked`) |
| Recovery capacity (every write) | The recovery folder's walk skips an entry or folder another writer removes meanwhile (also a pending delete), retries network errors, raises a transient `RecoveryCapacityError` ("the location is temporarily unavailable ([WinError ...])") when they persist, walks one root once at a time (concurrent checks take its figures) and, when a re-walk fails for no fact about the folder, uses the last walk (at most 15 minutes old) plus what was reserved since |
| Recovery capacity checks | `recovery_usage_check` `background_refresh` (default): a check answers from the last walk of the recovery folder plus every backup allowed since it began; once the figures are older than `recovery_usage_refresh_minutes` (15) a background walk refreshes them (one per folder at a time) and a check is answered from the old figures only while the write stays `recovery_usage_headroom_percent` (10) below every limit the mode enforces. The folder is walked first (the write waits) without figures, near a limit, past the hard maximum age (four refresh intervals, at least 60 minutes) and before every refusal. The figures' age counts from the walk's end. `walk_when_stale`: walk again when the figures are older than 120 s; `walk_every_check`: no reuse. `system.activity` `recovery_usage`: `check`, `refresh_minutes`, `headroom_percent`, `folders` (each `root`, `file_count`, `total_bytes`, `age_seconds`, `walk_seconds`, `reserved_files`, `reserved_bytes`, `walk_in_flight`, `counted_so_far` (0.8.63: a walk in flight's `folders` and `files`), `stored` (0.9.7: figures read from the database at a start, not counted again yet), `other_programs` (0.9.7: the backup room the other BeatNeat programs hold since the count, included in `reserved_files` and `reserved_bytes`), `waiting_checks` and `status` (0.9.7: the checks waiting for a count now, and "Counting the recovery folder: 12,400 files so far"), `last_background_walk` with `ok`, `seconds`, `ago_seconds`, figures or `error`, and for a stopped walk `stopped` and `status`, "Counting stopped: …") and `start_up_count` (0.8.63: the API server's own count of the folder 15 s after it starts, in a child process at low priority, stopped by a drain, a deploy or the shutdown: `state` `waiting`, `counting`, `done`, `stopped`, `skipped` or `failed`, and `status` in plain words). The three settings are machine-local. Since 0.9.7 the figures are kept in the database across restarts (each count and every allowed write's room, stored before the write starts); after a start they answer only within the headroom while the start-up count counts the folder again, and a preview (it writes nothing) answers from the figures as the window's checks do, waiting for that count only near a limit |
| `library.tranche.execute` (the `plex` step), the Plex re-sync engine | The re-sync of the files that differ passes each row's allowed fields: a preserved release publishes only `title` and `artist` (and `date` when dated from its original release), a held row's cover-only write only `artwork`, a normal row everything, as Full Auto's own Plex sync does; the engine groups paths by identical field sets (result `field_scopes`; each batch names its `fields`). Item receipts keep `date_reason` |
| `settings.get` / `settings.update` | `source_outage_wait_seconds` (0-1,800, default 120), `operation_runs_resume_after_outage` (`automatic` · `manual`), and (machine-local) `recovery_usage_check`, `recovery_usage_refresh_minutes`, `recovery_usage_headroom_percent` |
| `library.spelling_splits.audit` (read-only) | See [spelling splits](tags-names-and-identifiers.md#spelling-splits-between-written-files-and-plex) |
| `library.spelling_splits.rewrite.preview` / `.execute` | See [spelling splits](tags-names-and-identifiers.md#spelling-splits-between-written-files-and-plex) |

## Review in a browser

Review in a browser serves Review to a browser on the computer that runs the automation API
server. It is off until Settings > Automation > Automation access > Review in a browser
chooses **View only** or **Allow Review decisions**; the server reads it when it starts.

- **Listener.** Its own port (8767 by default), on `127.0.0.1` and, where available, `[::1]`
  (an IPv6-only socket), bound exclusively, in the API server's process and event loop. It
  starts and stops with the API server: a drain or a restart ends it too. A port another
  program holds leaves the API server running without Review and says so on stderr.
- **Checks before any route.** The exact `Host` of the socket that took the request (never
  `localhost` or a name), the exact `Origin`, Fetch Metadata, no CORS or preflight, and a
  bounded JSON body with a length on every POST. Every answer, errors included, carries a
  strict Content Security Policy (`default-src 'none'`, `frame-ancestors 'none'`), `nosniff`,
  `no-referrer` and `no-store`.
- **Sign-in.** The desktop's **Open Review in a browser** and
  `beatneat automation review-browser open` ask the API server's native-only broker for a
  one-time code that lives 60 seconds and opens the page with it in the address fragment. The
  page exchanges it, with a short-lived bootstrap nonce, for an `HttpOnly`, `SameSite=Strict`
  session cookie on `/review` and a per-tab proof sent in a header. The browser never receives
  the API token.
- **Sessions** last up to Browser session length (12 hours) and end after Browser idle limit
  (2 hours) without use; Sign out, `review-browser sign-out`, a restart, a mode change and a
  changed API token end them. Each page shows only what its session may do.
- **Authority while the server runs.** Every saved change of the mode, and every save that turns
  Control jobs from browser Review off, raises an authorization revision stored with the
  settings; the server binds each launch and session to the revision it read, so a session
  left unused while the mode was lower cannot sign in when the earlier mode returns. A
  full-access token from the credential store is read again at most every 2 seconds while
  requests or an update stream arrive, and at once (in the same read as the settings, never
  in place of it) on every launch, sign-in and write: a different one ends every browser
  session and launch (a token from `--token` or the environment is fixed for the server's
  life). A credential store that cannot be read keeps the last token known.
- **A changed token needs a restart.** The API server, and so its native broker, accepts only
  the token it started with. After the configured token changes, every launch is refused
  with "The API token changed while the automation server runs, so every browser session
  ended. Restart the automation server to use the new token, then open Review in a browser
  again.", the server logs that warning once, and `GET /v1/review-browser/status` says
  `restart_needed` true. After the restart, Review opens again with the new token.
- **Queued writes.** A decision, bulk decision or job control that waits behind another write is
  checked again (session, permission, revision, token) when the single writer takes it; one
  whose authority ended meanwhile answers 401 and never starts. One that has started finishes
  or stops at its own safe point.
- **Cookies.** A refusal never expires the session cookie: a browser shares it among its tabs,
  so an older tab's refused request (401 `replaced` or `proof`) leaves the newer tab signed in.
  Sign out expires it.
- **Decisions** go through the shared service: `review.approve`, `review.reject` (Keep as is),
  `review.unapprove` (Undo decision) with the row's `precondition`, and for up to 50 selected
  rows `review.approvals.batch.preview`/`.record` and `review.reject.batch`. Skip is the tab's
  own list.
- **Apply** is off by default. A launch from the verified desktop writer client may grant
  browser Apply to one tab. The launch verifier is kept in the desktop and matched to the
  pending challenge. Browser preview and final confirmation also require the session cookie,
  tab proof and exact origin. The API server checks the saved policy revision and credential
  generation again at admission, and binds the preview and one-use confirmation to its current
  writer acquisition. Settings changes, writer handover or drain invalidate unused authority.
  The shared writer persists an admitted run before dispatch. A repeated confirmation can
  recover that run's reference. A separate durable consent records the ordered selection and
  policy. It can be spent once, either when the shared writer crosses its dispatch boundary or
  when a reviewer explicitly continues an interrupted, undispatched job. Continue re-previews
  the original scope before claiming it and requires the original applied changes to match
  exactly. The browser sees a private projection of the same single or bulk Apply manifests
  used by the standard `review.apply` operations. This handshake is a
  transport exception. The generic and typed HTTP routes, MCP and CLI keep their established
  Apply contract.
- **Reads** run in two worker processes of their own on read-only connections with a 2-second
  busy timeout (for a large library), so the server's own work never stalls a page. A request
  that cannot get its data in time answers 503 `busy` with "try again"; every answer carries a
  `Server-Timing` header (queue wait, run, SQL, Python, busy workers). Past 64 requests in
  flight or 64 open connections the listener itself answers the same 503 `busy` JSON
  (`"action": "retry"`) with the same security headers and closes the connection. A decision made in any
  window changes the Review revision (the change generations) within a second.
- **Jobs** come from `operations.runs.list`, shown as "X of Y <items> done · N%" with the time
  left from `eta_seconds`. With Control jobs from browser Review on, the browser can Pause
  (`operations.runs.pause`: the run keeps its progress and can be continued) and Continue
  (`operations.runs.resume`) every job that offers those controls. The browser's own `stop`
  action is a deprecated alias of Pause. Continue sends no arguments, so a run that needs a new
  confirmation is continued from the desktop.

### Native routes and transport exceptions

The API server adds three routes for the desktop and the terminal; they run no catalog
operation and have no MCP tool (an MCP server is another process, with no browser sessions):

| Route | What it does |
|---|---|
| `POST /v1/review-browser/launch` | A one-time launch (`family`: `ipv4`, the default, or `ipv6`); refuses an `Origin`, a `Cookie`, a `Referer`, Fetch Metadata, a `Host` other than the socket's literal loopback address, and the playback token |
| `GET /v1/review-browser/status` | Whether it is on, its origins, how many sessions are open, and `restart_needed` (the API token changed: restart before opening Review) |
| `POST /v1/review-browser/sign-out` | Sign out every browser session and end every unused launch |

`system.capabilities` lists the browser's own exchange, its update stream and these routes as
`transport_exceptions`, declared in `automation/interface_map.py`. `GET /v1/status/busy`
includes `browser_review` (its origins and counts) while it listens.

### The terminal

`beatneat automation review-browser open` opens Review in the default browser (`--ipv6` uses
`[::1]`); `status` and `sign-out` report and end sessions. Each takes `--url`, `--token`,
`--connection-file` and `--json`, finds the server like `automation drain`, and never prints the
sign-in code or the token. Exit status 0 done, 2 the server could not be reached or refused.

## Typed tools, routes and the generic call

Every operation is reachable through MCP `operation_call`, `POST /v1/operations/{operation}` and
`beatneat automation call`. A few have no typed MCP tool and/or no dedicated HTTP route, by
design; `system.capabilities` lists them as `generic_only_operations` (`name`, `missing`,
`reason`), and a parity test fails when an operation lacks a surface without being listed in
`automation/interface_map.py`. The list with each reason is part of the
[operation reference](../automation.md#generic-only-operations).

## Desktop-only settings navigation

The realtime Settings topic finder is an intentional desktop-only navigation interaction, reported
as `settings.search_navigation` by `system.capabilities`. MCP, API, and CLI callers use the shared
`settings.get` operation and structured capability catalog directly; they do not own the Qt tab
selection or keyboard focus that a desktop search result changes. Each setting's informational
(F1 on the setting in Settings, or the round i button beside its name where the informational adds
more than the row shows) is reported as `settings.details_info`; its text is generated from the
same source as [Settings in detail](../business-logic.md#settings-in-detail).

**[Automation](../automation.md)** · Previous: [Safety model](safety-model.md) · Next: [Common recipes](../automation.md#common-recipes)
