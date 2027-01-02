# The main window map: where is X

`src/beatneat/ui/main_window.py` holds `MainWindow`, the desktop shell. Before the main window
split it was 27,904 lines: about 770 lines of imports, 3,000 lines of module-level workers, models,
widgets and helpers, and a 24,056-line `MainWindow` class. The split moved its groups out in stages,
with no behaviour change: first the biggest, most self-contained groups, then the Review and Library
pages and their groups, the jobs on a shared job base and the shell.

The file is now about 2,500 lines (a 2,100-line class). This page says where each part of the window
lives, what each controller owns and what stays on the window. It is the developer guide's "where is
X" page for the window.

## Contents

- [How a moved group is built](#how-a-moved-group-is-built)
- [Where is X](#where-is-x)
- [Pages built on first open](#pages-built-on-first-open)
- [Still in `main_window.py`](#still-in-main_windowpy)
- [Working on the window](#working-on-the-window)

## How a moved group is built

- **One controller per group**, a `WindowController` (`ui/window_controller.py`, a `QObject`)
  created by `MainWindow.__init__` with the window as its parent, after the window's own state
  and before it builds its pages (`_build_ui`), and held as a window attribute named after its
  module (`window.review_queue_controller`, `window.library_page`, …).
- **It owns its slots and the state only it writes:** the group's methods, the widgets its
  builders create (`window.review_page.review_table`, `window.library_page.inventory_table`) and
  the private attributes only its methods assign. A method another object calls is public on its
  controller (no leading underscore); the rest stay private.
- **It reaches the rest of the window through `self._window`**, typed as `MainWindow` for mypy
  only (`if TYPE_CHECKING:`): no controller imports `main_window` at run time, so there is no
  import cycle, and `mypy --strict` checks every access. Attributes one module reads from another
  are annotated where they are first assigned, or declared on the class when a tuple or a loop
  assigns them (mypy cannot always infer them across the modules of an import cycle). A method
  that uses one controller's attributes many times names it once (`page = self._window.review_page`).
- **Jobs** run on the job base (`ui/window_jobs.py`): a `JobController` owns its `WindowJob`s
  (thread, worker, cancellation, and the progress and ETA bookkeeping: started at, total,
  historical seconds per item) and lists them in `jobs()`. The window asks the controllers:
  deletion cancels and parks their jobs (`MainWindow.controller_jobs`), `closeEvent` refuses to
  close while one with a `closing_status` runs (`MainWindow._refuse_close_for`), and
  `MainWindow.job_thread(key)` answers the shell's activity strip and the window's own checks.
  Every job has the shared **Pause / Continue / Cancel** (0.8.61: no Stop; `JobControls`,
  `pause`, `continue_`, `cancel`, with `on_cancel` and `on_discard`; a Pause that keeps the work
  ends it at a safe point through the internal `stop`, and `ui/job_choices.py` asks before a
  Cancel and, on a paused job's Start, Continue or Start over), its progress against the whole scope
  (`begin`, `advance`, `line`; the model is `application/job_progress.py`) and a `ProgressRelay` for
  workers; `ui/job_controls.py`'s `JobControlBar` shows them in each job's place and the activity
  strip, and `ui/job_inventory.py` lists every job, its controller and what it can do (the shared
  test runs every row). `closeEvent` is one loop over the controllers' jobs.
- **Library selection.** Keyboard menus use the selection or the focused row. Only a mouse
  request can select a different row by position. After a tool writes or undoes a change,
  `LibraryPage.reload_after_tool_write` restores ticks by inventory ID and path as pages load.
  A new selection cancels pending ticks. Home opens decode findings with an explicit empty
  scope so checked songs cannot hide findings.
- **Shared state.** What Review has selected is one object, `window.review_selection`
  (`ReviewSelectionState`, `ui/review_selection_state.py`): the proposal's path, candidate,
  candidates, current tags and links, and the cover chosen for it (candidate, bytes, provenance,
  generation). A block in `MainWindow.__init__` initialises the rest of the state several
  controllers write (the applies waiting for a cover lookup, the bundled cover, the pending embed,
  Clear all backups' bookkeeping).
- **Waiting for Review.** `after_selection_shown` binds a waiting action to every selected
  song's inventory ID and path. A refresh of the same songs keeps the action until the newest
  read shows the proposal. A changed selection or unreadable proposal cancels it with a message.
- **What stays on the window:** the workspaces (`review_workspace`, `library_workspace`,
  `duplicates_workspace` and its `duplicates_controller`, `settings_workspace`, `tools_workspace`,
  the Albums view and its controller, `activity_controller`, the Assistant, the shell's banners:
  `window.banners`, shown in the Needs you list `window.needs_you` opens over
  `window.workspace_column`, 0.8.62), the status line,
  progress bar and the Cancel button every job shares, `_user_settings`, `_session_factory`,
  `_safe_mode`, the restart-safe Undo receipts and the injected service factories. Every job is
  on the job base: the window's old
  `*_thread` / `*_worker` / `*_cancellation` names are `ControllerJobAttribute`s that read and write
  the controller's job (`window._plex_sync_thread` is `plex_sync_controller.sync_job.thread`).
- **Lifetime.** As children of the window the controllers are deleted with it, by Qt, on the GUI
  thread; their `TaskRunner`s and timers are parented to the window too.
  `MainWindow.window_controllers()` lists them; `_shut_down_components` calls each one's
  `shutdown()` when the window closes or is deleted without a close (the cover lookup's,
  scanning's, library processing's and identification's timers stop there), and
  `_adopt_parentless_objects` parents the parentless widgets they hold.
  `tests/ui/test_window_deletion_background_work.py` checks every controller and every controller
  job.
- **The window's public interface stays** as thin delegates (app.py, the shell, the tour and
  tests call them): `save_settings`, `has_unsaved_settings`, `approve_selected_candidate`,
  `keep_selected_unresolved`, `start_identification_selected`, `open_albums`,
  `attach_database_writer`, `report_database_write_refused`, `writer_takeover_route`,
  `show_read_only_notice`, `take_over_writing`, `stop_writer_takeover`, `let_server_continue`,
  `current_workspace`, `show_documentation`, `start_guidance`, `add_scope_root`,
  `add_scope_files`, `choose_folder`, `choose_files`, `remove_selected_root`, `start_scan`. Every
  objectName is unchanged.

## Where is X

### Review

| Window attribute | Module (lines) | What it owns |
|---|---|---|
| `review_page` | `review_page.py` (1,290) | Builds Review in four panels (the queue column, the proposal, the decision row, the tour's examples) and owns its widgets; the queue/proposal split and its remembered position. |
| `review_queue_controller` | `review_queue_controller.py` (1,440) | Reads and prepares large queue refreshes on workers (`review_queue_index` and `review_queue_model`). Publishes the complete view only while it matches the current filter, sort, scope and drawn cells. Keeps decisions held while the visible rows predate a write. Also handles local filtering, the apply bar, Review shortcuts, withdrawing approvals, and continuing at the next proposal after a write or removal. |
| `review_selection_controller` | `review_selection_controller.py` | Reads a row and its alternatives through `review_selection_reads` on a worker. The newest read updates the inspector and controls together. `shows_selection` checks that the inspector belongs to the row. `after_selection_shown` binds a waiting click to all selected rows, the chosen alternative and the draft. `show_review_why` fills the Why area and evidence drawer. |
| `review_fields_controller` | `review_fields_controller.py` (790) | The before/after comparison, the field locks, the target path preview, and the values an approval or Apply writes (`effective_review_values`, …). |
| `reviewer_decisions_controller` | `reviewer_decisions_controller.py` (340) | The selected track's reviewer decisions and Write a cover from Library and Review. |
| `review_approvals_controller` | `review_approvals_controller.py` (870) | Approve (one, several, all), Approve and Apply, Keep unresolved, Approve values. An approval is recorded by its job `approval_job` (key `review_approval`) off the GUI thread in the desktop application. For a mixed local selection, `_CombinedApply` keeps both the original rows and the pending subset. A single pending row waits for its folder preview. If all pending rows are approved as is, only the original write-ready rows continue after the queue refresh. A failed preview, changed selection, partial result or cancellation cannot start that write. Queued combined actions retain existing decisions and exclude as-is songs, even with changed siblings. The verified server requires a separate Approve as is for unchanged tracks. |
| `review_apply_controller` | `review_apply_controller.py` (2,130) | Review's Apply of tags and paths: the manifest, preflight, the structured confirmation, single, batch and queued applies, Undo. Its jobs `preflight_job` (`file_preflight`, can be cancelled) and `mutation_job` (`file_mutation`) are on the job base (the window's `_file_preflight_thread`, `_file_mutation_thread` and their workers are delegating properties); `steps` relays each step to Review's progress line. Large queued groups use `PreparedRun` and the same approval and file check as server batches. Before dispatch, repeat the preview and compare all parts to the confirmed question. A backup-mode change needs a new preview with the same approvals. |
| `artwork_lookup_controller` | `artwork_lookup_controller.py` (1,730) | The cover search for the selected proposal, the gallery, the reviewer's own image, full-resolution views, sharing an approved album cover. The lookup is its job `job` (`cover_art`, Cancel). |
| `artwork_apply_controller` | `artwork_apply_controller.py` (1,260) | Writing the chosen cover: the album cohort, preflight, confirmation, the artwork mutation worker, the bundled cover, Undo. Its jobs `preflight_job` (`artwork_preflight`) and `mutation_job` (`artwork_mutation`). |

### Library, scanning and the jobs

| Window attribute | Module (lines) | What it owns |
|---|---|---|
| `library_page` | `library_page.py` (1,040) | Builds Library and owns its widgets; the filters, pipeline counts, Analytics' drill-downs, the Albums view's hooks (`main_covers=mixed_covers_host(window)`, `ui/mixed_covers_flow.window_host`), Show in Review, Export, the summary line. |
| `library_actions_controller` | `library_actions_controller.py` (960) | Which Library and scope actions are enabled, what is selected (counted once per change; Select all over the filter, 0.8.34), the tables' header checkboxes. |
| `scan_controller` | `scan_controller.py` (580) | The scan scope and roots, read-only scans (job `scan`) and the library coverage check (job `library_coverage`). |
| `playlist_check_controller` | `playlist_check_controller.py` (510) | The check of every library folder for new playlists (job `playlist_check`: Pause, Continue and Cancel), its schedule from Check for new playlists (once start-up has settled, every 6 hours while nothing else runs), Settings' Check for new playlists now and status line, and the Playlists to catch up notice with Preview and Leave unchanged. The check steps aside while another job or an Apply runs. |
| `fingerprint_controller` | `fingerprint_controller.py` (220) | Fingerprint jobs (job `fingerprint`), selection and automatic batches. |
| `identification_controller` | `identification_controller.py` (740) | Identification and Deep Research jobs, Pause, Continue and Cancel, the Research workspace's actions. Its job `job` (key `identification`) is on the job base. |
| `library_processing_controller` | `library_processing_controller.py` (730) | Automated Library processing: batches, stage progress and ETA, the restart checkpoint. Its job `job` (`library_processing`): Pause, Continue from the checkpoint, and Cancel (which clears it). |
| `full_auto_controller` | `full_auto_controller.py` (450) | Full Auto Process (job `full_auto`) and the Undo of one item (job `full_auto_undo`). |
| `audio_tools_controller` | `audio_tools_controller.py` (320) | The integrity audit (job `audio_integrity`), final-frame repair (job `frame_repair`) and the lossless repairs (job `lossless_repair`). |
| `filename_rename_controller` | `filename_rename_controller.py` (450) | Rename selected files and its Undo. Its jobs `preflight_job` (`filename_preflight`) and `mutation_job` (`filename_mutation`). |
| `library_delete_controller` | `library_delete_controller.py` (270) | Move to the Recycle Bin from Library and Review. Its job `job` (`library_delete`: Pause, Continue and Cancel between files). |
| `look_alikes_controller` | `look_alikes_controller.py` (1,450) | Builds Duplicates and runs Fingerprint look-alikes (`page`, a `LookAlikesPage`, made when the tool first opens). Its jobs `exact_job` (`exact_duplicate`) and `dedupe_job` (`auto_deduplicate`: Pause, Continue and Cancel between groups). |
| `plex_sync_controller` | `plex_sync_controller.py` (1,200) | Sync to Plex (manual and automatic) and Settings' Test connection. One `AutomationService` per sync (`_SyncService`, built in the worker; the execute confirms the preview it was given), the automatic sync's timer (`queue_automatic_plex_sync` starts it once no media write or queued Apply runs), the "Plex wasn't updated" banners (each failed file's note from `application/plex_attention`: its reason and only the steps that can work, such as Open in Review and Keep Plex's artist for an artist Plex keeps; Synchronize now compares only the files a new comparison can change), and the Recycle Bin rescan's Synchronize now (job `plex_removal_rescan`). The sync is its job `sync_job` (`plex_sync`: Pause, Continue and Cancel). |
| `tools_wiring` | `tools_wiring.py` (230) | Builds Tools, opens a tool's page, window or action, the tools' windows, the refresh after a tool's write. What each tool opens is in one file for each group: `tools_open_plex.py`, `tools_open_tags.py` and `tools_open_audio.py`. |
| `track_menu_controller` | `track_menu_controller.py` (1,020) | The right-click menu of every track list. `install()` (called by `MainWindow.__init__` right after `_build_ui` and `decorate_action_buttons`) gives it to Library's tracks, Review's queue and its Damaged sources and Decisions tables, the Albums grid, list and details tracks, Duplicates' groups and look-alikes, and Tools' results; hooks give it to each Duplicates copy card (`DuplicateComparison.card_menu_hook`) and Activity row (`ActivityWorkspace.row_menu_hook`) as they are built, and `ToolsWiring` to the tools' full windows (`attach_dialog`, from their `selected_track_paths`). It says what each list's menu holds (`library_menu`, `review_menu`, …), mirroring the lists' own buttons and actions, and why changes are refused (`change_blocker`: read-only, recovering, Safe Mode). |

### Settings, Activity and the shell

| Window attribute | Module (lines) | What it owns |
|---|---|---|
| `settings_controls` | `settings_controls.py` (2,200) | Builds the Settings category controls and owns their editor groups. |
| `settings_form` | `settings_form.py` (1,080) | Loads, reads back, validates and saves the controls; profiles, Discard, Always show advanced. |
| `named_profiles` | `named_profiles_controller.py` | Opens saved profiles, prepares their draft changes and records the chosen profile when settings are saved. |
| `backup_controls` | `backup_controls.py` (820) | The backup retention, usage and recovery capacity rows of Settings > Backups and recovery. Its job `clear_job` (`backup_clear`, 0.8.62): Clear all backups, its preview and its clear, with Pause kept on disk. |
| `maintenance_controller` | `maintenance_controller.py` (910) | Database backup and restore, crash report, updates, SQLite, cache status and its banner (thresholds `cache_space_warning_percent` / `cache_space_danger_percent`, `ui/cache_space_settings.py`), credentials. Its job `job` (`maintenance`). |
| `history_controller` | `history_controller.py` (860) | Activity's journal tables, their reads, paging and actions. |
| `writer_lease_controller` | `writer_lease_controller.py` (680) | The database writer lease, refused changes, Take over writing and Let the server continue. `writer_offer()` chooses the action for the chip, notice, Settings and blocked changes. `check_writer_server()` reads status only. A matching reply allows a separate takeover request with a fresh check and confirmation. It grants no tool connection. The drained server (`drained_server`), started again at close (`begin_close_handback`, on a background thread since 0.9.7, `automation/server_restart.py`) or by Give writing back (`give_writing_back`, 0.9.7), and the banner of a restart that failed (`show_server_restart_failure`). 0.9.7: `ask_to_write` asks at a click that needs writing while read-only (`write_access_question.py`). |
| `navigation_controller` | `navigation_controller.py` (450) | Workspace navigation and history, unsaved-settings questions, Help, the tour's start, the first-run setup, the top bar's theme switch. `on_workspace_changed` builds a page built on first open before the stack shows it (`lazy_pages.ensure`); `install_control_help(root)` also gives a page built later its hover help. |
| `lazy_pages` | `lazy_pages.py` (160) | The pages built when first opened (for a faster start-up) (Duplicates, Tools, Analytics), their placeholders in the workspace stack, `ensure`, `build_all`, `is_built`, `pending`, `page_built`, and `finish(root)`: what the window gives the widgets it builds itself (icons, hover help, the mouse's Back and Forward, row heights). See [Pages built on first open](#pages-built-on-first-open). |
| `job_surface_controller` | `job_surface_controller.py` (570) | The activity strip and notices, the main menu's button and the save of its form (`ui/menu_form_save.py`), the recent jobs table (read off the GUI thread in the desktop application), Resume scan; `strip_jobs` (`ui/activity_strip.py`) names the running desktop jobs and what finished last. |
| `assistant_hooks` | `assistant_hooks.py` (290) | The Assistant panel's host, context, research and Show in Library. |

### Plain modules

| Module | What it holds |
|---|---|
| `window_controller.py` | `WindowController`, the controllers' base: parent, `_window`, `shutdown()`. |
| `window_jobs.py` | `WindowJob` (one job's thread, worker, cancellation, progress) and `JobController`. |
| `review_progress.py` | Review's progress line (`ReviewProgressLine`) and `StepRelay`, which carries a job's steps from its worker to the GUI thread. |
| `activity_strip.py` | `ActivityStripJobs`, the activity strip's line of running jobs and what finished last. |
| `main_menu.py` | `MainMenu`, the menu at the left (`window.main_menu`): its list, the box that says what needs you, and the button. It decides between the wide and the narrow form. `window.navigation`, `navigation_rail` and `navigation_panel` are its parts. |
| `menu_layout.py`, `menu_list.py`, `menu_marks.py`, `menu_notice.py` | The main menu's numbers without a window (`MenuSizes`, `plan_rows`, `narrow_wanted`), its list with the painted boxes, the numbers and signs on the rows, and the words of the box (`menu_notice`, from Needs you's rows). |
| `menu_form_save.py` | `MenuFormSaver` saves the form after a click on the menu's button, here or through the background server. |
| `review_selection_state.py` | `ReviewSelectionState`, the shared Review and cover selection. |
| `review_why_panel.py` | Review's Why this proposal area (`ReviewWhyPanel`, objectName `reviewWhyPanel`): the meters, the verdict, Check before approving, the steps (`WhyStepRow`), the folded Evidence used and Rules checked (`WhySection`), Other notes and the footer; the grip (`WhySplitter`, `WhyGripHandle`). It renders a `domain/why.py` document and never reads the database: `review_selection_controller.show_review_why` gives it the shown candidate's document; `ReviewWorkspace` docks it (`proposal_splitter`, `why_scroll`, `why_split_changed`) and `review_page` restores and saves its sections and grip (`ui-review-why-v1`). |
| `window_text.py` | Durations, sizes, confidences, job ETAs, local times, pipeline stage names, safe error text. |
| `background_workers.py` | `ScanCancellationToken` and the QThread workers of the window's jobs; the factory protocols. |
| `inventory_table_model.py` | `InventoryTableModel`, Library's paged table model, and its row helpers. 0.8.34: in the desktop application (`set_background_reads`) reloads and further pages are read on a worker (a request generation drops superseded results; `when_reloaded` runs a step on the newest rows). |
| `library_track_evidence.py` | The selected track's saved proposal, exact Plex observation and latest verified file change. The page discards superseded reads and offers Undo through the existing verified action. |
| `library_selection.py` | 0.8.34: Select all as a selection of the filter (`FilterSelection`, read by `read_filter_selection` on a worker); `LibraryActionsController` keeps it while every row stays selected. Selection counts and rows come from the selection's ranges (`table_widgets.selected_row_count`, `selected_rows`). |
| `window_widgets.py` | The job progress bar, Review's artwork labels, the confidence chart, form helpers. |
| `desktop_pages.py` | The status panel's **Open backups** action focuses the Settings control after any dialog closes. The guarded desktop entry accepts only `--open-page backups` on its own. `beatneat/desktop_pages.py` forwards that fixed request over a private local channel for the same account, sign-in session and installation. The receiving thread queues a Qt signal. Only the window navigates. |
| `review_items.py` | Review's row predicates, state words, texts and the Apply confirmation's rows. |
| `review_records.py` | The records Review's flows pass along (continuations, preflights, queued applies, the queue's and the selection's loads). |
| `review_queue_index.py` | What a loaded Review queue shows, computed on the read's worker. `ReviewQueueIndex` keeps at most four scope membership lists and four scope counts. |
| `review_proposal_rows.py` | Immutable values for a large Review queue. The desktop builds a proposal record when it reads a row. |
| `review_queue_model.py` | Review's queue table model over the loaded rows (`ReviewQueueModel`): the visible rows' queue indices and cells, the standard model's sort, a read-only `item()` for tests. |
| `review_selection_reads.py` | Everything the selected Review row needs from the database and the file, read in one call (`read_review_selection`; a worker in the desktop application). The picker puts the current queue proposal first using `review_candidate_keys` for the exact song and path. A higher-scoring alternative may lack enough release evidence to lead the queue. |
| `gui_thread_priority.py` | The desktop freezes its start-up objects once and collects the oldest generation after a quiet interval. Young collections continue during large builds (`freeze_start_up_objects`, `long_lived_build`). |
| `track_context_menu.py` | The right-click menu's builder: `TrackGroup` (the eight groups in order), `TrackMenuItem`, `mirror` (an item that is an existing button's or action's `click()`/`trigger()`, with its state), `build_track_menu` (groups, separators, the read-only and one-track rules), `TrackMenuInstaller`/`install_track_menu` (right-click, `Shift+F10`, the Menu key). Qt only; it never reads the database. |

`db/engine.py` has `database_path_of(session_factory)`, which the window and the controllers share.

## Pages built on first open

Parts of the window are built late for a faster start-up. Building every page before the window
showed took about 30 s on a busy machine, most of it Qt polishing widgets under the style sheet
again each time a part already built was placed into its parent. So:

- **The style sheet is applied once the window is built** (`ui/app.build_main_window`, called by
  `launch_app`), before it is shown: each widget is polished once. Screenshots before and after
  the change match pixel for pixel (Midnight and Daylight at 1366, Large at 1024).
- **Duplicates, Tools and Analytics are built when first opened** (`window.lazy_pages`,
  `ui/lazy_pages.py`). Until then the stack holds an empty placeholder at the page's index
  (`lazyDuplicatesPage`, `lazyToolsPage`, `lazyAnalyticsPage`), so a page's index is still its
  `Workspace`, and the page's window attributes (`duplicates_workspace`, `duplicates_controller`,
  `tools_workspace`, `analytics_workspace`, `LAZY_PAGE_ATTRIBUTES`) do not exist: reading one
  raises an `AttributeError` that says the page is built on first open, and
  `getattr(window, "tools_workspace", None)` is `None`. Fingerprint look-alikes needs none of
  Duplicates: `look_alikes_controller.page` is `None` until the tool opens.
  - Opening a page builds it first: `NavigationController.on_workspace_changed` (the rail,
    Ctrl+1 onwards, Back and Forward, Help, a drill-down) calls `lazy_pages.ensure(index)` before
    the stack shows it. Code that needs a page without opening it calls `ensure` (Library > More's
    tools through `ToolsWiring.open_tool`, the tour's "tool-run" example through
    `ToolsWiring.show_sample`).
  - Code that only follows a page checks `lazy_pages.is_built(...)` or keeps its `getattr(...,
    None)`: Analytics' "out of date" after a settings save or a job, Duplicates' Cancel and Safe
    Mode (`look_alikes_controller.refresh_page`), closing and teardown. A page
    built later reads what it shows when it opens, and takes the state it missed (playback, Safe
    Mode).
  - `ensure` gives the page what the window gives its own widgets (`finish`: action icons, hover
    help, the mouse's Back and Forward on its scroll views, the row height at the text size in
    use), installs its track menus and job controls (`TrackMenuController.install` and
    `JobSurfaceController.install_job_bars` install only what is new) and moves it to its old
    place in the Tab order (`ui/focus_order.py`: Qt moves the run; the focus chain is never
    walked from Python). The style sheet in use gives it the current theme and text size.
  - The guided tour builds every lazy page before it lists its stops (`GuidedTour(prepare=...)`,
    `LazyPages.build_all`), so a stop on Tools or Analytics finds its target.
  - 0.8.37: the desktop builds them ahead while it is idle (no read of the window running, no
    drag, menu or dialog), one every 1.5 s from 20 s after the window is built
    (`LazyPages.prebuild_after_start_up`, only with `defer_startup_work`), so a first open only
    lays out and paints. Tests that build `MainWindow` directly see no change.
  - 0.9.10: the modules of Duplicates and Analytics are loaded one in each turn as soon as the
    window shows (`LazyPages.load_ahead`, `LOADED_AHEAD`), because loading them was most of a
    first open. A new module of these pages goes into that list.
- **Settings builds each category when it opens** (`SettingsWorkspace(defer_group_pages=True)`
  in the desktop application). `settings_deferred` stores draft values for its unopened editor
  groups. Opening a category constructs its deferred editors, rehomes its rows and connects them
  to draft tracking. Release rules, accuracy evidence, cover facts and operation-run preferences
  use a separate factory for each category they span. Search uses the reference text and the
  rows' aliases before the controls exist. Loading or comparing a profile works from the draft
  before those editors exist.
- **Help's guide is built as it is read** (`DocumentationWorkspace`), a piece at a time: a
  section's frame (title, summary, paragraphs) and each of its blocks (a table, a list, a
  diagram...). The frame of the page and `section_ids` exist with the window. Opening the guide
  fills the contents and builds the part it opens on and the blocks after it
  (`OPEN_AHEAD_BLOCKS`); scrolling builds the missing piece nearest the view (within a view's
  height above and below it), one per event-loop turn (`_fill_view`, `_piece_needed`), and a piece
  built above what is shown leaves the view where it was (`_insert_keeping_view`). The scroll bar
  covers what is built so far. Opening any part (the contents, a `doc:` link, Help's "Open the full
  guide") builds it at once; `prepare(section_id)` builds it before the page shows. Each piece
  emits `widgets_built` (the window runs `lazy_pages.finish` on it; `section_built` is a section's
  frame) and takes its place in the Tab order. A Show/Hide group of the guide
  (`CollapsibleWidget`, up to 130 long paragraphs in Settings in detail) builds its first
  `FIRST_COUNT` paragraphs when opened and the rest one per turn (`built`, `build_rest`).
  `build_all()` builds the whole guide now.
- **Settings adds a category's info buttons when its rows appear.** The setting reference
  supplies each editor's tooltip and What's This. `install_info_buttons(group=None)` explicitly
  builds every category for callers that need to enumerate all buttons. A row whose informational
  is `row_only` gets its captions (with its default as a chip) and no button
  (`setting_info.row_has_info_button`).
- **Never show a widget before it has a parent:** on a window already shown, a parentless widget
  shown for a moment is a window of its own and takes the main window's focus (the job progress
  line and the write confirmation's labels did; `tests/ui/test_v08xq_faster_startup.py` checks
  that building a part later shows no window).

**Settings widgets used outside their category.** These bindings are created with the desktop:

| Consumer | Widgets it uses |
|---|---|
| Shell construction, guided setup and the top-bar theme action | `NavigationController` fills the Environment card, refreshes the Chromaprint readout after setup and keeps the Settings theme chooser current. Guided setup updates individual provider and Plex fields without overwriting the rest of a Settings draft. |
| Credential-health worker | `WindowBanners` delivers AcoustID, Discogs and Plex rejections and key availability to provider and media-server status rows. The provider enable controls remain in their credential rows. |
| Plex discovery | The connection test reads the connection draft and fills the library picker after a successful test. |
| Update and database checks | `MaintenanceController` shows the remembered GitHub update result, token rejection, SQLite status, database actions and crash report availability. |
| Safe Mode startup | `MainWindow` disables update and SQLite checks, the Plex connection test and Settings profile import. |
| Recovery-space checks | `BackupControls` reads the selected recovery location and limits, then updates the usage and proposal widgets. |

The cache worker keeps its latest formatted result in `MaintenanceController`. Library and
scanning creates the Cache space and Disk free rows when opened and uses that result immediately.
The Home banner continues to use each measurement as it arrives and can open the Disk free row
directly.

The library coverage audit keeps its progress and result in `ScanController`. The Library
notice updates throughout the audit. The Settings editors and Check Coverage row appear with
the latest audit state when Library and scanning opens.

The Settings form initializes the database-size readout alongside its action. The compression
preference appears when Backups and recovery opens. The preset list and its live sanitized path
example appear together when Tags and names opens.

**Tests.** `tests/ui/lazy_pages.py` has the helpers: `open_workspace(window, Workspace.X)` opens
a page as the rail does, `build_page(window, Workspace.X)` builds it without opening it, and
`build_everything(window)` builds every lazy page, the whole guide and every info button (for
tests that walk the whole window: every objectName, every button, the tour's targets). Without
them `findChild` returns `None` for a widget of a part not built yet.
`scripts/measure_startup.py` times the start-up on a UAT sandbox (imports, construction, the
style sheet, the first paint, each page builder and each page's first open).
`--open-help SECTION` opens Help's full guide on a section after the first paint and reports when
the view is complete, the scroll range's changes and the longest pause after the first paint
(the largest gap between a 5 ms timer's firings); `--size WIDTHxHEIGHT` sizes the window. The
guide's placeholders and their estimates are in `ui/documentation_estimates.py`.

## Still in `main_window.py`

About 2,100 lines of class: `__init__` (the window's state, the controllers, the build, the
update and SQLite schedulers), `_build_ui` (the shell's layout, the rail, the workspace column:
the banner area over the workspace stack), `closeEvent`, `_shut_down_components`, `_release_background_threads`,
`_adopt_parentless_objects` and the job questions (`controller_jobs`, `job_thread`,
`_has_active_job`, the shared Cancel action `cancel_scan`, `_set_scanning_state`), Safe Mode, the
startup notices, the cover facts block, the live list refreshes every job uses, the restart-safe
Undo receipts and their restore, workflow activity records and operation warnings, playback, the
Settings and Activity page builders, and the public delegates.

Every job is a controller's `WindowJob`, and `closeEvent` is one loop over them.
`_release_background_threads` still scans the window's few remaining `*_cancellation` /
`*_worker` attributes (the writer take-over's).

### Next steps for the split

1. **The restart-safe Undo receipts** (and their restore) into one object the writes, Home and
   Activity share, like the Review selection.
2. **Playback and the live list refreshes** into small controllers of their own.
3. **Tests** that reach a controller's private state could use its public methods.

## Working on the window

- Add new behaviour to the controller that owns the group (or a new `WindowController`, a
  `JobController` for a job), not to `MainWindow`; give the window a small hook when it has to call
  in.
- A test reaches a moved attribute through its controller (`window.settings_controls.X`), the
  selection through `window.review_selection`, and a job through its controller
  (`window.scan_controller.job.thread`). A test that patches a module-level name patches the
  module that looks it up now (`scan_controller.ScanService`), and a test that stubs a method
  stubs it on the controller that calls it.
- A new controller goes into `_CONTROLLERS`, and a new controller job into `_CONTROLLER_JOBS`, in
  `tests/ui/test_window_deletion_background_work.py`.
- A new heavy page can be built on first open: give the stack `lazy_pages.placeholder(Workspace.X,
  builder)` instead of the page, add its window attributes to `LAZY_PAGE_ATTRIBUTES`, guard the code
  that may run before it is opened, and open it in its tests through `tests/ui/lazy_pages.py`.

## See also

- [Developer guide](../developer-guide.md): the repository map and a first session.
- [Architecture](../architecture.md): the layers and the desktop's place in them.
- [Developer reference: Desktop UI](../developer-reference/desktop-ui.md): the window's subsystems in detail.
