# Desktop

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Automation interfaces](automation-interfaces.md) · Next: [Database](database.md)

| Capability | Current behavior |
|---|---|
| [BeatNeat status](../user-guide/automation-server.md#see-what-is-running) | The panel shows progress and waiting work. Pause, Continue and Cancel apply to the displayed job. Stop applies to the server. Open backups goes to Settings. Right-click opens the system menu. Desktops without a tray use a window. The icon and server have separate sign-in choices. |
| Attention notices | Home's Configuration and health collects general cache, credential, crash, recovery and startup database notices. Library (Tracks and Albums) and Review show writer restrictions and work feedback. |
| Shell | PySide6 desktop with a 56 px top bar (app icon, name, version and writer chips, theme, Assistant and Help), a rail of nine workspaces on `Ctrl+1` to `Ctrl+9` (Home, Library, Review, Duplicates, Tools, Activity, Analytics, Settings, Documentation; Research hidden; Help and links also open Documentation) with count chips only when nonzero, and a 400 px Help side panel (`F1`, `?`) that pushes the workspace aside |
| List layouts | Desktop lists remember column order, width, sort and rows per page. Library Tracks and the Review queue scroll. Paged lists use shared controls, with Last available after the result count is known. |
| Home | Read-only startup dashboard with the library's size, latest statistics and seven-day changes, decision queues, library quality, configuration and health, a wide decision chart, live and scheduled jobs, and five recent changes whose rows open in Activity. Settings controls section order, visibility, refresh and warnings. Reads run in the background. |
| Albums view | Library's Tracks | Albums switch: the library as albums (22,269 on one large library), a cover grid or a sortable list (remembered), Small/Medium/Large tiles, the chips Needs attention (default), No cover, Some missing, All and More filters (Check cover, Small cover and Mixed covers from the cover facts, Not identified), every sort both ways, one-track albums shown, hidden or grouped as Singles; one badge per album, a details panel with a plain Why sentence, Choose a cover through Write a cover (the album's files), and Move N files to the Recycle Bin through the remove confirmation; covers read off the GUI thread into a disk and memory cache; Home's albums line; Use the album's main cover on N tracks… for a Mixed covers album (the album's largest main picture from its own files, pre-reviewed in the one write confirmation with a checkbox per odd track, written through the existing cover write; compilations left out by default; a tie of pictures is never broken automatically (the confirmation shows the tied pictures side by side for the user to pick; setting `mixed_covers_ties`); `library.albums.list` lists the same albums, states, filters and sorts and `library.albums.mixed_covers.*` plans, previews (with `choices` for ties) and writes the main covers |
| Activity | One row per thing done, newest first under Today, Yesterday and dates, times local, grouped by transaction, batch, run and decision group (one Apply is one row); filters (Everything, File changes, Decisions, Duplicates, Plex, Tools, Scans) and search; a row's tracks and its journal steps on demand; amber Undo through the existing Undo paths and the structured confirmation, Revoke of approvals not applied, Resume scan; interrupted changes first with the existing recovery choices; the former History tabs and drawer table as **All journal entries** (`history.activity`, `history.activity.detail`) |
| Tools | One list holds every tool, with what it changes and what is known; Ctrl+K finds and opens a tool. Library check-up is a page of its own: it ranks saved findings by count, can refresh changed ranges while idle, and reports progress. Most tools have the new tool page: Scope, Check, Review, Apply and Done, with one confirmation that shows every change. Format conversion, Trim song starts and ends, Integrity check and Files that changed by themselves have a page of their own. |
| Analytics | A workspace before Settings (`Ctrl+7`) with a filter row (folders, genres, years), eleven tabs (Overview, Collection, Formats & quality, Lengths, Time, Genres, Artists & albums, Health, Changes, Plex, Providers) and 46 figures as stat tiles and QPainter charts from the `chart_*` tokens (bars, columns, stacked, line, area, segmented) with table views, tooltips, keyboard access and CSV/PNG export; each tab reads off the GUI thread (one read of the tracks per tab: about 1 to 2 s for 190,000 tracks); every bar opens exactly its tracks in Library (a named chip with Clear), Activity (at a journal's newest row) or a workspace; read-only, and on every interface as `analytics.metrics`, `analytics.catalog` and `analytics.tracks` |
| Completion messages | A finished Apply, Bulk Apply, Full Auto run, cover embed, rename, scan, fingerprinting, duplicate removal, restore or Undo reports bottom-right above the Activity strip (8 s, paused on hover or focus, at most three, announced, keyboard reachable) with View and, after a write, Undo; a job of at least 30 s that finishes while the window is not active also sends a Windows notification (`windows_notifications`); a new failure in the Needs you list while the window runs shows a short red message in the same corner (6 s, Open at that failure, Dismiss, several joined as "3 new failures"; none for warnings and notices, while the list is open or for what was there at start) |
| Writer lease | A read-only desktop can run supported tools on the local automation API writer and can take over writing for the other tools; a desktop that writes can hand writing to a read-only local automation API server (and takes it back, saying so, when the server does not take it within 30 s) |
| Background work | Startup loads, Review reloads, Activity and its journal (its sorts and pages too), Duplicates' fingerprint look-alikes, the rejected-key banner's check, Albums' classification, tool audits and Safety dry runs run off the GUI thread; building a page reads nothing on it; Activity builds a row's tracks when it is first expanded and its rows a few at a time; the restart-safe Undo walks each journal from its newest event |
| Worker processes | Per-item Python work runs in worker processes (`application/parallel_work`): the content-class audit's classification and a scan's tag reads, with the scan's stats read ahead in lanes; `worker_processes` (Automatic: physical cores minus two, bounded by free memory) and `nas_read_lanes` (8), both machine-local; results in the serial order, writes through the one writer; the desktop's heavy background reads (the album index, the Albums facts, Home's long-paths check, the Library spelling caches) run whole in a worker process (`worker_reads.read_in_worker`) so they do not take turns with the window on the interpreter lock; the automation servers keep a 1 ms timer resolution and switch interval so `/health` answers in milliseconds beside Python-heavy operations |
| Responsiveness monitor | Off by default (`responsiveness_monitor_enabled`, machine-local): each time the window does not answer for longer than `responsiveness_monitor_threshold_ms` (200 ms) one line with the GUI thread's sampled code locations goes to `responsiveness.jsonl` in the log folder |
| Themes and accessibility | Midnight and Daylight themes from one design-token map, and Follow Windows (the default of a new installation) switching between them with Windows; bundled open-licensed fonts with Windows fallbacks; Text size scales every type style and Row height every table row; WCAG AA contrast checked in both themes; amber only on controls that change files; keyboard navigation, screen-reader names, reduced motion, high DPI, colour-independent states with word and glyph, 24 x 24 px targets |
| Update checks | Scheduled update checks (`update_check_schedule` = `daily`) on the pre-release channel by default, never auto-installing |
| Playback | Library Play/Stop and Duplicates Play Selected File/Stop through the built-in player |
| Documentation | Help side panel (`F1`, `?`, the Help button) on the focused control's or workspace's topic with keys, links, search and setting explanations; the full guide with walkthrough and deep links; hover help for every control |
| Guidance | A guided tour (data in `ui/tour_steps.py`: the rail, Home and its decision queues, Library, the Albums switch and its filters, Review's Approve, apply bar and confirmation (inert examples), the completion messages with an inert example message, the Tools list and a tool's five steps, Undo in Activity (an inert example row) and Activity's filters, Analytics, Settings, Help and the Assistant) that resumes where it stopped; a six-step first-run setup without a command line that opens by itself until it was finished or closed once in a new library (0.8.67: with the Assistant's step and after the installer made the database) |
| Crash recovery | Per-process stale-session markers, a bounded privacy-filtered report and session-only Safe Mode |
| Assistant | A side panel (the top bar's Assistant button, `Ctrl+Shift+A`; it shares the right side with Help) where an AI model the user chose answers questions about the Library: Claude (Sonnet 5.5 by default, Opus 5.5, Haiku 5.5) through the Anthropic Messages API, any OpenAI-compatible endpoint, or Ollama. The model can read, prepare previews for approved tags, named-file genre repairs, one saved Review cover or approved duplicate swaps, and offer Deep Research of exact tracks (at most 250) for normal Review proposals, which starts only on the user's click (Start Deep Research or Not now). The user confirms the exact preview in the window. The user chooses a provider and confirms what to send. Tag values are the default, file and folder names are optional, and full folder paths require a separate opt-in and confirmation. Keys stay in the Windows Credential Manager. The panel shows errors, Stop and the chat's tokens, and keeps the chat in memory for the window's session. |

<details>
<summary>Desktop: finer rules</summary>

- **Writer lease.** The desktop is a lease holder (kind `desktop app`): a free lease is taken at
  start, startup recovery runs under it (`ui/app.run_startup_recovery`) and the lease is held until
  the window closes; a server started meanwhile is read-only and takes the lease about 20 s after
  the desktop closes. With another live holder the window opens read-only (startup notice, title "—
  Read-only", top-bar chip), skips startup recovery and the recovery-attention check and refuses
  every change before it writes (`WriterLeaseUnavailableError`). A read-only window takes the lease
  only on demand (the next change, at most every 10 s; its heartbeat only renews), then recovers in
  its own thread refusing changes (`WriterRecoveringError`); a failed recovery keeps it read-only
  (`DesktopRecoveryFailedError`), so an idle window never takes the lease while a server restarts.
  Desktop writes that do not start in the database (truncated-frame repair, backup pruning, Clear
  All) ask `DesktopWriter.check_change` first; a scheduled database restore is postponed while
  `writer_lease.live_holder` names a live holder.
- **Running on the automation server.** Check again, Plex Sync and shared tool writes use the
  local API writer's published user-only connection. The desktop and server verify the same
  live lease for every request. A tool returns to a fresh preview if the writer changes.
- **Take over writing…** (read-only chip menu, startup notice).
  - It drains the automation API server holding the lease after a confirmation naming it (a
    running batch finishes first; the server stays stopped), then takes the lease with recovery;
    only the holder's own process is drained (connection file `pid`, busy document
    `process.pid`).
- **A click that needs writing asks** (0.9.7): while the window is read-only, an action that
  needs writing says why at the click (which program writes) and asks "Switch this window to
  writing?"; Yes runs Take over writing and then the action again, No changes nothing. Fingerprint
  look-alikes, Read cover facts, Loudness tags, the MusicBrainz check and Research open
  read-only; only their write buttons ask.
- **Tools in a read-only window** (0.9.8): the shared tool page, the Plex tools, the audio
  tools (leveling, trim, BPM and key, mood, conversion), Genres and Write a cover open
  read-only and ask at each click that writes, then run that click (`write_blocker`,
  `write_blocked`). Steps that only read run on the read service and don't ask.
- **What a check covers** (0.9.9): a saved check keeps how many files it could not read and
  whether it covered the whole library. The Tools list, Home and the Library check-up say that
  all is right only for a complete one, and count files that were never checked.
- **Large selections** (0.9.10). Select all counts songs as it goes. Identify prepares the
  file list in the background. Home counts the approvals that Review can apply.
- **Room for the names** (0.9.10). Library's list keeps a least width for Title, Artist and
  Album; the details pane gives way first. Library and Review fit a window 1080 px wide without
  Help. File lists of the tools show a file's name and its folder, with the whole path on hover.
- **Give writing back** (0.9.7, the **Writing here** chip menu and Settings' **Who writes** row,
  after Take over writing): starts the drained server again as the close does, waits until it
  answers and hands writing to it. The close starts that server on a background thread and says
  so at once.
- **Hand writing to the server…** (the **Writing here** chip menu, Settings' **Who writes** row).
  - Offered while this window writes and a read-only automation API server on this computer
    answers; it waits for the window's own work (or cancels), lets go of the lease, asks the
    server to take it (`system.take_writing`) and checks that the server's process holds it.
  - The idle check reads `GET /v1/status/busy` (fail closed), names what runs and what finished
    recently and asks for the drain only after the idle time without any operation (status every
    5 s, at most 30 minutes, then `not_idle`); "Drain now" asks at once; a non-modal dialog shows
    the wait with Drain now and Stop.
  - A failed take-over (no connection file or token, unreachable server, refused token, timeout,
    stopped wait, another process first) leaves the window read-only with the reason; another
    desktop, the MCP server and a remote holder have no drain route.
  - "Let the server continue" in the "Still read-only" notice repeats the identity checks and
    sends `DrainClient.cancel()` (answers: cancelled, not draining, or HTTP 400 "already
    exiting").
  - Settings (machine-local): `desktop_takeover_idle_seconds` (120, 10-900) and
    `desktop_takeover_wait_minutes` (60, 1-1,440), Settings > Automation > Automation access.
- **Startup.** The window opens first (`MainWindow(defer_startup_work=True)`): the Review queue,
  restart-safe Undo history, backup usage, cache statistics and recovery-attention inspection load
  in background tasks; Review fills 1,000 rows per event-loop turn, never redraws unchanged rows and
  its search filters loaded rows; Undo stays unavailable until its history arrives (a receipt
  recorded meanwhile wins).
- **Background reloads.** An action's Review refresh is read off the GUI thread
  (`_reload_review_queue` with `then=` / `after_write=`); its follow-up runs only while the
  selection is unchanged, a read older than the change is ignored, decisions and writes are held
  until post-change rows show, and a few changed rows are patched in place; the whole queue is read
  again once changes pause (`review_queue_reread_seconds`, 30 s by default). History's tables load
  off the GUI thread, also the cover, rename and operations tables an action reloads (0.8.37); Settings > Backups and recovery dry runs (Review eligible backups, Clear All preview) and a
  confirmed prune run on a background runner with the confirmation on the GUI thread; every write
  still walks the recovery folder in its worker. `ui/service_task.TaskRunner` runs one background
  service call at a time and delivers generation-checked outcomes after the worker's thread ended.
- **Worker lifetime.** Every desktop job calls `ui/thread_lifetime.release_worker(thread, *workers)`
  before dropping a worker (quit, a bounded GIL-released wait until the thread's finish phase; a
  thread that does not end in time keeps its workers parked; a deleted window keeps the workers of
  threads it detaches; an AST test guards the rule); workers start with
  `ui.thread_lifetime.start_worker` (no `QThread`-to-worker connection, which removed a GIL/Qt-lock
  deadlock). A main-window event filter (`DestructionGuard`) handles deferred deletion: it cancels
  jobs, waits up to 5 s for every child thread, detaches threads still running and keeps deletion in
  C++ without the GIL; queued single-shot callbacks pass a context object so a deleted widget
  cancels them. A same-row Review refresh does not cancel an active artwork search.
- **Layout and tables.** Library and Review use draggable split workspaces with collapse/restore;
  Review defaults to an equal queue/Evidence split; the Evidence inspector shows the current
  embedded cover beside candidate metadata. Shared tables provide 56 px minimum columns, persisted
  widths and sort direction, visible sort affordances, database-side global sorting for Library,
  recent jobs, duplicate candidates and every History feed, and smooth horizontal overflow.
  Actionable track lists select their first row on load; a plain click selects one row, Shift-click
  an inclusive range, Up/Down moves the active row; a header checkbox selects or clears all loaded
  rows (Library's: every row of the filter, 0.8.34); track rows have no checkboxes, while Scan Scope keeps inclusion checkboxes (first-click
  response, drag-resizable, sortable; with no checked rows Scan uses the complete visible scope).
  Library hover help reports the full value of the cell under the pointer; Library has a sortable
  **Album Art** column; the Applied stage filters Review to applied rows sorted to the top.
- **States and colour.** Library rows use semantic tones (indigo queued or running, green success,
  grey attention, red failed); successfully fingerprinted files read **Completed**; tones paint
  every column once, stay visible while selected and override alternating rows in both themes. Amber
  is reserved for the controls and summaries that change files (write buttons, Undo, the Apply
  stage, write confirmations); state badges use four tones with solid or outline emphasis and a
  glyph; changed values share the indigo pending and outlined approved treatment. Rules are named
  by their Settings labels, never their internal codes. Help's **What each state badge means**
  explains every badge and tone, generated from the state map. Dark-mode scroll tracks have
  stronger contrast. The mouse's back and forward buttons and `Alt+Left` / `Alt+Right` walk the
  visit history.
- **Inventory heading.** Fingerprint, Identify and Identify Album Art precede **Process to Approval
  (n)**; opt-in **Full Auto Process (n)** is marked as a write action; the redundant Library-level
  Approve All and Deep Research buttons are gone; Library's **Research selected** opens detailed
  per-track evidence with a handoff to the persisted Review proposal.
  - Review decides fast and applies in batches (0.8.58: the option D workbench): the state
    segment and progress line, the filters rail with live counts, the proposal list, the Proposal
    and Why cards, **Approve** (its menu: Approve and apply now, Edit proposal values), **Keep as
    is**, **Skip** and **More** (the selection's writes, Research again, the rechecks, cohort
    analysis, Undo, Activity), the floating bulk bar for several rows, the amber apply bar for the
    approved changes, one structured write confirmation and the evidence drawer on demand.
  - Review's keys: `A` approve, `K` keep as is, `S` skip, `P` and `J` the previous and next
    proposal, `U`, `E`, `C`, `/` and `Ctrl+Enter`; **The K key in Review** (`review_k_key`) can put
    `K` back on the previous proposal.
  - Approve & Apply persists approvals without a whole-queue rebuild, locks the strongest
    validated artwork, returns to Review after the metadata projection and advances to the next
    item without flashing row zero; sorted Review refreshes are atomic across model, selection,
    detail and scroll.
  - Review keeps provider actions on one row with **Find cover art** after Discogs; the candidate
    picker comes first, then the folder and a Current/Proposed filename pair with **Keep
    current**.
- **Settings.** Fourteen categories (Library and scanning, Identification and research, Albums and releases, Tags and names, Covers and art, Duplicates, Audio and formats, Plex and media servers, AI providers, Automation, Plugins, Backups and recovery, Appearance, and Updates and diagnostics) in a category rail, each showing its essentials first and folding the rest under Advanced (one layout table,
  `ui/settings_layout.py`; Always show advanced is sticky); starting profiles (Recommended, Careful,
  Hands-off, Tags only) with "Changed from profile" marks and Reset; a save bar that lists every
  unsaved change old → new with Discard and Save, and asks before leaving with unsaved changes;
  ten naming rows, ten parts for an own pattern and immutable Required rules; a persisted default local or UNC library
  location; accessible numeric controls; a structured always-on
  safety-policy panel with enforced-state badges; directory pickers; secure AcoustID and GitHub
  token storage through the keyring; the guided first-run setup (Open setup guide).
- **Help, tour and first run.** `F1` (application-wide) and `?` (window, outside text
  fields) open Help on the focused control's topic (`help_topics.CONTROL_TOPICS`), a Settings
  control's explanation, else the workspace's (`WORKSPACE_TOPICS`); topics are the documentation
  sections with short intros; an open panel follows the workspace until the user picks a page;
  its keys list `Ctrl+1` to `Ctrl+9` in the rail's order. The tour's sixteen stops include Home, its
  next step and the completion messages, where an example message shows with View and Undo
  disabled and connected to nothing until the stop ends. The tour rings each stop's target,
  reveals its workspace, tab and scroll position, skips a missing or hidden target and stores its
  progress in `app_settings` `ui-guided-tour-v1` (status, stop, Don't show again); a stopped tour
  is offered at start. The first-run setup saves through the
  validated settings path, stores secrets in the keyring and remembers roots; it scans only when
  asked and never writes media. Tests fail when a tour target or a Help widget name is missing.
- **Update checks** (`update_check_schedule`: `on_request`, `startup`, `daily` (default), `weekly`).
  - The desktop (a background `TaskRunner`; a job, maintenance action or Safe Mode defers a due
    check 5 minutes; quiet failures; an activity-strip notice) and the API server (daemon thread,
    first decision 30 s after start, nothing while draining, never the writer lease) share
    `update-check-state.json` in the data folder: one record per release channel (last attempt,
    last completed check and result, consecutive failures), atomic writes, invalid records dropped.
  - A failed check backs off from 15 minutes, doubling up to 6 hours; one process never starts two
    scheduled checks within a minute; the MCP server and the terminal never schedule checks.
  - Release channel `update_check_releases`: `prerelease` (default; GitHub's
    `/releases?per_page=20`, bounded at 1.5 MB, newest non-draft release by version; a newer
    pre-release is notify-only, `prerelease_available`) or `final` (`/releases/latest`).
    Both channels check installer attestations against the BeatNeat repository ID.
  - An installer is offered only when immutable, final, digest-bound, attested and exactly named;
    nothing installs automatically.
  - Network privacy (`online_lookup_enabled`, off) governs only music-provider lookups, not Plex
    and not the update check, which contacts only GitHub's API and sends no library data.
  - A check GitHub cannot answer (no network, an outage, a redirect while the repository is not
    public yet, another HTTP error) is reported as unavailable with its cause on every interface
    (HTTP 503 `update_check_unavailable`), never as an internal error.
- **GitHub token** (optional; machine-local `github_credential_ref`, a keyring reference, default
  none).
  - Settings > Updates and diagnostics > Updates > GitHub token: Store Token… (hidden input, Windows Credential
    Manager), Remove Token (after confirmation) and a status row naming the token to create
    (fine-grained, read-only).
  - The reference form is `keyring:<service>/<name>` (a reference without a name is refused); a
    pasted token is refused with a pointer to Store Token…; a stored value is accepted only if it
    matches `[A-Za-z0-9_]{20,255}` (else `token_invalid`).
  - Every check resolves the token through one path and sends `Authorization: Bearer` only to
    `https://api.github.com/...` (release list, `/releases/latest`, attestation lookup); the
    transport refuses every redirect and accepts an answer only from the URL it asked (responses
    bounded at 256 KB, 1.5 MB and 512 KB).
  - Failures name their cause (`token_refused` for 401/403, `rate_limited` for 429 or a 403 with
    `X-RateLimit-Remaining: 0` or `Retry-After`, `credential_unavailable`, `credential_missing`,
    `token_invalid`) in the status line, CLI, `system.update_status` `last_failure.cause` and HTTP
    502 (GitHub) or 503 (local credential); a configured token is never replaced by an anonymous
    check; results carry `authenticated`; storing or removing the token makes a scheduled check
    due (`token_changed`).
- **Motion and diagnostics.** `reduced_motion` stops Qt's style animations and menu, popup, tooltip
  and tool-box effects at start and on Save (Motion status row); with it off, menus and tooltips
  follow Windows' animation settings. `diagnostics_enabled` writes the desktop's start and close,
  every workflow activity History records and the names of settings a Save changed to the redacted
  `beatneat.jsonl`.
- **Platform integration.** Windows `fpcalc` children use `CREATE_NO_WINDOW`; the process has a
  stable Windows application identity, and taskbar and window use the packaged icon; a custom
  seven-icon SVG family follows the title icon. Safe Mode applies session-only network, processing
  and write restrictions without overwriting preferences.
- **Progress.** Fingerprint, identification and multi-file Apply/Undo progress uses a moving-average
  ETA once a completed-unit sample exists; bulk time remaining is seeded from the robust median of
  comparable completed operations and blended with live completions; elapsed work on the active item
  counts down between completion boundaries.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Automation interfaces](automation-interfaces.md) · Next: [Database](database.md)
