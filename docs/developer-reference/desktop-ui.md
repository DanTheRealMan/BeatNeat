# Desktop UI

**[Developer reference](../developer-reference.md)** · Previous: [Automation service and transports](automation-service.md) · Next: [Database, migrations and retention](database.md)

The PySide6 shell renders paged queries, runs work on background threads and holds the database
writer lease while it writes.

The independent status process builds `ui/tray_panel.py` on first use.
`ui/tray.py` shares menu actions and one worker with the panel and fallback window.
Progress uses the server's in-memory snapshot. Opening or explicitly refreshing
the panel asks `automation/status_channel.py` for a targeted read. The server
returns numeric storage facts outside the snapshot lock. `application/service_control.py`
rechecks the process after the read. A new instance cannot inherit an earlier
answer or a pending stop choice.

On a read the icon offers local protocol 2 in the field previously unused for
stop identity on reads. The first answer includes the protocol, server start
time, an optional job and up to two queued names with known counts. The client
checks each name and unit against the run catalog. A same-version peer without
that offer or answer keeps the original status and stop protocol. Different
versions fail the installation check. The icon suggests how to reopen it after
an update without assuming a missed reply proves a version mismatch. Public
status output omits the private run identity and queue preview.
The panel binds a choice to one run ID, segment and state. It rechecks the
selection after the Cancel dialog. The server verifies the peer and installation,
checks writer admission and uses the existing pause, resume and cancel paths.
A paused segment must still be claimable. A running segment must still be live.
The timer reads cached counts only. The desktop handles **Open backups** separately.

<details>
<summary><strong>The main window split: controllers, shared state and lifetime</strong></summary>

- `ui/main_window.py` was 27,904 lines before the split. Its workers (`ui/background_workers.py`),
  Library's table model (`ui/inventory_table_model.py`), small widgets (`ui/window_widgets.py`),
  Review's predicates and records (`ui/review_items.py`, `ui/review_records.py`) and shared text
  helpers (`ui/window_text.py`) are plain modules now, and fifteen groups of its slots live in
  controllers; [developer/main-window-map.md](../developer/main-window-map.md) lists each one, what it
  owns and what is still in `main_window.py`.
- A controller is a `WindowController` (`ui/window_controller.py`): a `QObject` child of the window,
  created in `MainWindow.__init__` before `_build_ui`, held as `window.<module name>`. It owns the
  group's slots, the widgets its builders create and the attributes only it writes, and reaches the
  rest of the window through `self._window` (typed as `MainWindow` under `TYPE_CHECKING`, so no
  import cycle at run time). Attributes one module reads from another are annotated where they are
  first assigned: mypy cannot always infer them across the modules of an import cycle ("Cannot
  determine type").
- Stays on the window: every job's `*_thread`, `*_worker` and `*_cancellation` (found by name by
  `_release_background_threads`, checked by `closeEvent`, read by the shell's activity strip),
  the Review and cover selection, the restart-safe Undo receipts, the injected service factories,
  the workspaces, and a block of state several controllers write (initialised in `__init__` before
  the controllers are created).
- Lifetime: `MainWindow.window_controllers()` lists the controllers; `_shut_down_components` calls
  each one's `shutdown()` (the cover lookup's, library processing's and identification's timers
  stop there) when the window closes or is deleted without a close; `_adopt_parentless_objects`
  parents the parentless widgets they hold; their `TaskRunner`s and timers are parented to the
  window, so `_release_background_threads` parks the runners' workers.
  `tests/ui/test_window_deletion_background_work.py` checks every controller (`_CONTROLLERS`).
- Tests reach a moved attribute through its controller (`window.settings_controls.X`) and patch a
  module-level name in the module that looks it up now (`artwork_apply_controller.inspect_media`).
  `save_settings`, `has_unsaved_settings`, `approve_selected_candidate`,
  `keep_selected_unresolved` and `start_identification_selected` stay on the window as delegates.
  The worker-release AST guard (`tests/ui/test_v0756_worker_release.py`) also reads the
  controller modules and recognises `self._window.<job>_worker = None`.

</details>

<details>
<summary><strong>Faster start-up: the style sheet once, parts built on first open</strong></summary>

- **Measured** (`scripts/measure_startup.py` on a UAT sandbox, offscreen): about 46 s from the
  process start to the first paint on a busy development machine, of which 30-33 s building the
  window under the style sheet (5-6 s without it). Qt polished each page's widgets again every time
  a part already built was placed into its parent (a scroll area's content, a splitter, the
  workspace stack, the window); Help's guide alone was 10-12 s (31 sections, about 3,700 widgets,
  2,300 rich-text labels, 59,000 style and palette change events) and Settings 3-4 s.
- **The style sheet once:** `ui/app.build_main_window(application, settings, make_window)` builds
  the window, then applies the application style sheet, before the window is shown
  (`launch_app` calls it). Screenshots before and after match pixel for pixel.
- **Parts built on first open:** Duplicates, Tools and Analytics (`ui/lazy_pages.py`,
  `window.lazy_pages`), Help's guide (`DocumentationWorkspace`: built as it is read, a section's
  frame or block at a time, what is opened at once and what scrolling brings near the view one
  piece per event-loop turn, keeping the view in place; its long Show/Hide groups one paragraph
  per turn) and the
  Settings info buttons of a group (`SettingsWorkspace.install_info_buttons`). Home, Library,
  Review, Activity, Research and Settings (every control, described for the search) are built with
  the window. [developer/main-window-map.md](../developer/main-window-map.md#pages-built-on-first-open)
  says how a page is built late, what follows it (icons, hover help, row heights, track menus, job
  controls, the Tab order, the theme) and how code that may run first guards.
- **Guide window resizing.** The column keeps its current width during the drag. A worker uses
  the new prose and structured-block measures to estimate the guide's heights from its immutable
  content. The scroll surface stays in place while a large built guide's visible area is rebuilt
  in small batches. The remaining sections keep their estimates until they are read. The current
  reading position and expanded groups are carried across.
- **Fewer calls into Python while the window is built** (0.8.37). Each call Qt makes into a
  Python method waits for the interpreter lock while another thread runs Python: acceptance
  run6's 7.4 s start-up block. Settings' group pages are placed after start-up, icons are tinted
  once after the style sheet (`action_icons.deferred_tints`), the Back and Forward filter
  watches item views only, the tour watches the window only while it shows, the workspace stack
  never asks hidden pages for a height that follows the width (`window_widgets.WorkspaceStack`),
  and the lazy pages are built ahead after start-up. `tests/ui/test_v0837ux_startup.py` covers
  each.
- **First openings with a large library** (0.9.13). What makes a page slow the first time it is
  opened, and the test that counts it:
  - An event filter on the application calls Python for every event of every widget. The idle
    clean-up in `gui_thread_priority` therefore watches the windows
    (`tests/ui/test_v0913_activity_on_windows.py`).
  - The pages of the moved tools are built ahead while the Tools list is in view and nothing
    waits in it (`build_ahead`, `waiting_groups`). A part never follows directly after another
    stop (`LazyPages._prebuild_turn`). A hidden page is not asked for its height.
  - A background reader that runs in Python holds the interpreter. The search names of Activity
    come in pages of 50 writes, about 5 ms, and the window goes first between two of them
    (`activity_search`, `gui_yield.pause_for_gui`).
  - `ActivityWorkspace` shows its rows in blocks, and an `ActivityRow` makes its details when it
    is opened. A row of the Tools list has only the parts it shows.
  - The pool of worker processes unpacks results in a thread of its own, which never waits for
    the window. A frozen dataclass with slots is unpacked by Python code, so the Review index
    sends plain values both ways (`review_queue_index._ItemsToSend`,
    `tests/ui/test_v0913_review_index_transfer.py`).
  - How long a track took in earlier Full Auto runs (`usual_seconds`) is read in the background
    with the counts (`tests/ui/test_v0913_pace_off_the_window.py`).
- **Closing with a read still running** (0.8.37): `launch_app` releases the window's threads
  after the event loop (`finish_background_threads`), and the CLI ends the process at once while
  a detached read still runs (`end_desktop_process`; TerminateProcess on Windows), so the
  interpreter's teardown never deletes a running `QThread`.
- **Tests** open a lazy part before they look its widgets up: `tests/ui/lazy_pages.py`
  (`open_workspace`, `build_page`, `build_everything`). A lazy page's window attribute read too
  early raises an `AttributeError` that names the helper. `tests/ui/test_v08xq_faster_startup.py`
  opens each part for the first time, walks the tour onto a lazy page, switches the theme with
  parts built and not built, checks that building later shows no window of its own and keeps the
  Tab order of a window built whole, and guards the start-up (60 s, 8,000 widgets: lenient for CI).
- **The Tab order** of a part built later: `ui/focus_order.place_in_tab_order` makes the part a
  compound widget for one `QWidget.setTabOrder` (Qt moves its whole run). Never walk the focus
  chain from Python (`nextInFocusChain`): it leaves PySide wrappers of Qt's internal widgets (a
  table's header) behind after Qt deletes them, and a later widget at the same address is found as
  the wrong object.

</details>

<details>
<summary><strong>The theme switch and Help's guide (0.8.34)</strong></summary>

- **Changing the application style sheet** goes through `ui/appearance.set_application_style_sheet`
  (the top bar's switch, a Settings save of the theme or Text size, Follow Windows, the UI tests'
  restore). Qt replaces a style sheet in place by polishing each styled widget again and walking
  its children again, so a widget is polished once per styled ancestor (a label 13 levels deep
  gets 14 style changes; 300 labels 20 levels deep take 2.2 s against 65 ms at one level). The
  helper clears the sheet first, then sets the new one: Qt then changes the application's style,
  which polishes each widget once. Nothing is painted in between. An unchanged sheet is not
  applied again. `style_sheet_notifier()` says `changing` before and `changed` after.
- **Help's built guide is let go of before a style sheet change** (`DocumentationWorkspace.
  _before_style_sheet_change`): its column is deleted (about 0.1 s for 4,500 widgets; restyling
  them took 12-15 s) and the piece at the top of the view is built again on the next turn under
  the new sheet, at the same place, with the Show/Hide groups that were open. Never keep
  references to the guide's widgets across a theme or Text size change.
- **`RichLabel` renders its rich text for the theme when it is painted** (`paintEvent`), not when
  a palette or style change reaches it; `sync_theme()` renders it now. A label out of view keeps
  its old colours until it is shown; tests paint it (`grab()`) or call `sync_theme()` first.
- **Action icons** use the final palette after Qt's style and palette events. The icon filter
  queues each affected widget once per event-loop turn and reuses an unchanged icon or pixmap.
  A button that changes action style updates its icon as soon as the palette changes.
- **Laying the guide out:** `_settle_layout` lays out only the guide and the widgets that hold it
  (it delivered every pending layout request of the window six times over). The scroll area is
  not resizable: the guide sizes its column itself (`_fit_column`, on the view's resize and layout
  requests) at one width, `_GuideColumn.laid_out_width()`; a resizable scroll area measured it at
  two widths on every layout request and each layout keeps one width's height, so every built
  section was laid out again each time. The column's size hint is its height at that width.
  `FlowLayout` keeps its heights per width and its minimum size until it is invalidated;
  `SettingsLinkButton` keeps its size hint for its font and words; `DiagramWidget` and `CodeText`
  take `hasHeightForWidth` from their size policy (no call into Python). Opening a part fills its
  view at once and builds the screen below it for `OPEN_SECONDS` (0.06 s; 0.35 s for both before),
  a Show/Hide group likewise for `FIRST_SECONDS` (0.06 s; 0.25 s), the rest a batch per turn.
- **Tests:** `tests/ui/test_v0834_theme_switch.py` (one polish per widget, the guide let go of
  and rebuilt in place, paragraphs rendered when painted, a section opened without delivering
  another widget's layout request, the chips' caches, a time budget with the whole guide built).

</details>

<details>
<summary><strong>The theme and Text size switch in turns (0.8.35)</strong></summary>

- **Why:** a new application style sheet makes Qt restyle every widget at once: 1.5-1.6 s for a
  theme and 3.3-3.5 s for a Text size on a production-size window (about 9,500 widgets with the
  pages built). Qt has no way to split that work, and a widget's own style sheet restyles its
  subtree at once too (and, once set, makes every later change of the application sheet restyle
  that subtree once per level).
- **The keyed sheet** (`ui/theme_restyle.keyed_stylesheet`): `build_main_window` sets it once,
  for the window's whole life. First the token sheet of the saved theme and Text size, unchanged;
  then a copy of the other theme's token sheet without its `font-size` declarations, every
  selector's last part asking for `[mp3Theme="light"]` (or `midnight`); then a block per other
  Text size with only the `font-size` declarations, asking for `[mp3Text="large"]` and so on. A
  rule a copy does not need stays as a spacer (`#mp3ThemeSpacer{}`, matched by nothing), so every
  copy keeps the token sheet's rule indexes: Qt weighs a rule by its specificity *and* its index
  (an index beyond 255 outweighs one element of specificity), and only identical offsets keep
  every comparison of the token sheet. Both themes and every Text size share one template
  (`stylesheet_for_theme`); `KeyedSheetError` says when they do not.
- **The keys** are two dynamic properties of every widget, set by the application's style,
  `ThemeKeyStyle` (a `QProxyStyle` of the platform style, installed by
  `appearance.install_window_appearance` before the window is built), in `polish`: Qt's
  style-sheet style calls its base style's `polish` before it matches the rules, so every widget
  polished after a switch, wherever it is (a page built later, a dialog, a pop-up list, a window
  without a parent), gets the keys in use. A key is checked on the widget itself: a rule of a
  theme not shown is dismissed by one comparison (a key on an ancestor, `QMainWindow[...] X`,
  cost 45 % more polish time; the per-widget key costs about 15 %). Until a first switch no
  widget has keys and none is looked at.
- **A switch** (`appearance.apply_window_appearance(window, theme, font_size)`: the top bar, a
  Settings save, Follow Windows) sets the keys in use and starts `WindowRestyler`: the shown
  widgets first (with the hidden widgets among them, not the windows or the pages of a stack it
  does not show), then each hidden page, dialog and pop-up list, each a region that is polished
  depth first and then told its style changed in reverse (children before parents), as Qt
  polishes everything before it sends the style changes: a badge or the rail that measures its
  children then sees their new fonts. `TURN_SECONDS` (0.02 s) per event-loop turn; the window's
  painting is held (`setUpdatesEnabled(False)`) until the shown region is done, at most
  `HOLD_SECONDS` (0.3 s), so the shown change appears at once. A page shown meanwhile goes next
  (`workspace_stack.currentChanged`). Without the keyed sheet (a window not built by
  `build_main_window`: tests) the whole application sheet changes, as before.
- **Help's guide** still lets go of its built column on `changing`; in a switch in turns it is
  taken out of the window at once and deleted a few sections per turn (`_dispose`,
  `DISPOSE_SECONDS`); before a new application sheet, at once, so Qt never restyles it.
- **Badges:** `design_system.reserve_glyph_margin` changes only the glyph's share of a badge's
  left margin; the style sheet adds its padding and border to the margins on first polish, and
  setting the whole margin on a style change threw them away (the glyph was painted over the
  border after any switch).
- **Verified:** captures of every page in both themes and two Text sizes are pixel-identical to a
  window started in that theme and size (offscreen and on the Windows platform with
  `WA_DontShowOnScreen`). Tests: `tests/ui/test_v0835a_theme_switch_in_turns.py`.

</details>

<details>
<summary><strong>Building pages without holding the window (0.8.35)</strong></summary>

- **Make widgets in place.** Under an application style sheet, giving a built part a new parent
  tells every widget in it that its style changed (Qt's `inheritStyle` walks the part), so a part
  built on its own and then placed through three levels pays three times. Create the parent first
  and pass it to the children (`QStackedWidget(self)`, `QScrollArea(stack)`); the lazy pages are
  made children of the
  workspace stack by their builders, so `LazyPages.ensure` moves nothing (Duplicates' build: 185 ms
  to 76 ms on the synthetic library). Fingerprint look-alikes is built when it first opens.
- **Disabled layouts were tried and dropped:** Qt lays out the parent of a widget it shows and
  every ancestor up to the first one without a layout. Disabling the layouts on that chain while
  a batch showed widgets, then laying each out once (outermost first), made a Show/Hide group's
  openings 1-7 s instead of 0.6-0.8 s, and in Help's guide batches an inner layout moved the
  piece the guide keeps at the top of the view after it was put back (the place was lost under
  load). A group's `build_rest` (tests) adds its paragraphs with the body hidden and shows it
  once instead: 60-80 s to about 3 s for 133 paragraphs.
- **A page's cards a turn at a time:** Analytics builds a tab's stat rows at once and its chart
  cards one per turn (`_TabPage.build(progressive=True)` in the desktop application; Qt styles
  and lays out a new card, about 50 ms, in the turn after); a card built after the figures
  arrived takes them. A chart card builds its
  table when it is first shown (`ChartCard.table`), with the window's Row height
  (`charts.TABLE_ROW_HEIGHT_PROPERTY`, set by `apply_display_scale`).
- **Settings** adds a shown group's essential info buttons at once and its Advanced ones a form
  per turn while Advanced is folded, all at once when it is open or opens (`progressive_info`,
  the desktop application; a group's dozens of buttons a form per turn left Covers 0.3 s stalls
  while it was shown open); `install_info_buttons` adds every one now. A theme change keeps the
  measured width of the groups (only a new font measures them again). The Albums view saves its
  choices on a thread of its own (`save_in_background`).
- **Settings overviews** in `ui/settings_overviews/` present saved `UserSettings` from
  `SettingsChangeTracker`. Keep each summary read-only. Link fields through the same incremental
  category builder as search (`settings.search_navigation`). CLI, API and MCP clients use
  `settings.get` and `settings.update` for the existing choices. No overview owns a profile field.
  Privacy uses the outgoing service gates and fixed provider names. Never include credentials,
  addresses or free text. Schedule calls `application.home_status.read_schedule` on a worker
  while expanded. It uses Home's next starts without counting tracks. Only shared start minutes
  and starts inside an overnight window are evidence of a possible overlap.
- **No graphics effect over a page's content:** before Qt draws a widget's graphics effect it
  renders the widget into a pixmap, and before any render of a shown widget (`QWidget.grab` too)
  it delivers the pending move and resize events of the *whole window*: every widget of a hidden
  page that was laid out but never shown has them pending (`WA_PendingMoveEvent`,
  `WA_PendingResizeEvent`), 13,000 events on the production copy. A chart card's loading
  `QGraphicsOpacityEffect` was the 0.3-0.75 s turn of Analytics' first open; the chart cards and
  stat rows now lay a `charts.LoadingVeil` over themselves (the colour behind them at
  1 - opacity: the same pixels as the effect over that colour, within rounding). The Albums
  grid keeps its effect while it reads again: a veil over its `QStackedWidget` ended the test
  process (exit code 127, no traceback) in `test_v0833b_responsive_shell.py` (0.8.36).
- **Pending geometry delivered ahead** (`ui/pending_geometry.py`): 4 s after start-up
  (`MainWindow._PENDING_GEOMETRY_DELAY_MS`, the desktop application) and after each theme or
  Text size restyle, `PendingGeometry` walks the window and sends those pending events itself,
  `TURN_SECONDS` (0.012 s) per turn, each widget before its children as Qt does, so a toast's
  shadow (a `QGraphicsDropShadowEffect`), an export's `grab()` or a page shown later finds
  nothing left to deliver.
- **A drag reflows once it pauses:** a border drag changes a page's width every few
  milliseconds. Activity's rows (`ActivityWorkspace.REFLOW_PAUSE_MS`, 100 ms) follow the first
  change at once, then, while the width keeps changing faster than that apart, the list panel is
  held at a fixed width before the scroll area resizes it, and let go when the drag pauses (one
  wrap at the final width). A single change (maximise, restore) is followed at once as before.
  The same for Help's guide column moved the reader's place when the guide opened (its first
  layouts look like a drag), so it waits for 0.8.36.
- **Tests:** `tests/ui/test_v0835a_page_builds.py`, `tests/ui/test_v0835a_window_drags.py`.

</details>

<details>
<summary><strong>Window pages, the job base and the shared selection</strong></summary>

- Review and Library are pages: `ReviewPage` (`ui/review_page.py`) builds Review in four panels
  (`_build_queue_column`, `_build_proposal_panel`, `_build_decision_row`, `_build_tour_samples`)
  and owns its widgets; `LibraryPage` (`ui/library_page.py`) builds Library and runs its filters,
  drill-downs, Albums hooks, Export and summary line. Their groups are controllers:
  `review_queue_controller`, `review_selection_controller`, `review_fields_controller`,
  `reviewer_decisions_controller`, `library_actions_controller`, `scan_controller`; the shell's are
  `writer_lease_controller`, `navigation_controller`, `job_surface_controller`, `assistant_hooks`
  and `tools_wiring`.
- `ReviewSelectionState` (`ui/review_selection_state.py`, `window.review_selection`) is the one
  shared selection: `review_path`, `candidate_id`, `candidates`, `current_tags`, `links`,
  `cover_art_release_id`, `render_epoch`, `artwork_candidate`, `artwork_payload`,
  `artwork_provenance`, `artwork_generation`.
- The job base (`ui/window_jobs.py`): `WindowJob[W]` (`key`, `closing_status`,
  `disables_cancel_button`, `thread`, `worker`, `cancellation`, `started_at`, `total`,
  `historical_seconds_per_item`; `running()`, `request_cancel()`, `release()`, which releases the
  worker through `thread_lifetime` and forgets the job) and `JobController.jobs()`. On it:
  `scan` and `library_coverage` (`scan_controller`), `fingerprint`, `audio_integrity` and
  `frame_repair` (`audio_tools_controller`), `full_auto` and `full_auto_undo`
  (`full_auto_controller`). `MainWindow.controller_jobs()` lists them; deletion adds their
  tokens and workers to `release_threads_before_destruction`; `closeEvent` asks them through
  `_refuse_close_for(job, event)` at their old places in its order; `MainWindow.job_thread(key)`
  answers for a controller's job or the window's `_<key>_thread`, and the shell's activity strip
  (`shell_wiring._JOBS`) names jobs by key. `tests/ui/test_window_deletion_background_work.py`
  checks the jobs (`_CONTROLLER_JOBS`); the worker-release guard checks `<job>.worker = None`.
- Full Auto, Rename and recoverable Delete use `ui.worker_delivery.JobDelivery` to check
  the worker and thread that started each job. An abandoned preview or a replaced worker
  cannot update the new job. Full Auto records the remaining tracks and enables **Continue**
  before the thread finishes. Never query `sender()` for a queued result. Qt may already
  have deleted the sender, and even one lookup can crash the desktop.
- More public delegates on the window: `open_albums`, the writer lease's
  (`attach_database_writer`, `report_database_write_refused`, `writer_takeover_route`,
  `show_read_only_notice`, `take_over_writing`, `stop_writer_takeover`, `let_server_continue`),
  navigation's (`current_workspace`, `show_documentation`, `start_guidance`) and the scan scope's
  (`add_scope_root`, `add_scope_files`, `choose_folder`, `choose_files`, `remove_selected_root`,
  `start_scan`). A test that stubs one of these must stub the controller's method when the code
  under test calls the controller directly.

</details>

<details>
<summary><strong>Banners and tables that fit</strong></summary>

- `ui/shell_banners.py`: `BannerSpec` (key, tone `neutral` / `info` / `warning` / `danger`, title,
  detail, at most two `BannerAction`s, a dismissal `state` token, object name, icon), `Banner` (a
  `QFrame` with the `shellBanner` and `tone` properties, styled in `ui/shell_styles.py`; its icon
  is painted with `action_icons.paint_state_glyph` or `lock_icon` in the label's text colour) and
  `BannerArea` (a `QScrollArea`, `shellBannerScroll`, holds the stack, at most
  `MAX_HEIGHT_SHARE` (45 %) of the window's height, fitted by a zero-interval timer on the stack's
  layout requests and stopped at `shutdown`; a `Banner` puts its buttons under its words, and one
  under the other, when narrow: `_fit`, measured against the area's view; newest first, three
  shown then **N more**; `show_banner` updates a key in place and
  moves it to the top only when its state token changed; `dismiss` remembers the token, so the
  same token shows nothing; `remove` forgets it; `shutdown` removes all and refuses new ones). No
  timer of its own.
- `ShellWiring.on_workspace_changed` hides the shell stack on Home and omits specs marked
  `health_notice` on Library (Tracks and Albums) and Review. The marked specs cover cache
  space, rejected provider keys, crash reports, startup transaction recovery and the startup
  database notices (`MainWindow.show_startup_health_notice`: a restore or compaction that
  failed or was postponed). The flag
  affects layout, the folded count and announcements. Home reads the same notice records
  and invokes their actions from Configuration and health.
- `ui/needs_you.py` (0.8.62): `NeedsYouHub` places one `NeedsYouButton` in each workspace's
  title row (Home excepted) when the page is built: `follow_stack` scans every page of the
  workspace stack with the window, `MainWindow._place_needs_you` a page built on first open
  (`LazyPages.page_built`), and a followed inner stack (`FOLLOWED_STACKS`: each tool's page,
  Activity's journal) each page it shows. `scan` looks only for a known page's own titles
  (`PAGE_PARTS`; every name in `TITLE_LABELS` for any other root), 0.3 ms for every page.
  `attach` inserts the button after the row's first stretch (else after the last stretched item,
  else at the end; a title alone in a column gets a row) and places it in the Tab order after the
  widget before it, so a page built later has the Tab order of one built with the window. `set_rows` takes Home's Configuration and health rows from
  `ShellWiring._show_home_status` (now run on every page; a banner's row carries `banner=<key>`):
  `summarize` counts them as Home's card does, the level is `failed` / `attention` / `notice` /
  `none`, and announced warnings and failures count as new until the list opens.
  `NeedsYouPanel` (`needsYouPanel`) holds the `BannerArea` (`show_in_list`: every notice, none
  folded, no height cap, the most serious first) and `home_configuration_panel.NeedRow`s for the
  needs that stand for no notice; `destination_requested` goes to
  `ShellWiring._needs_destination`, `home_requested` to `_needs_open_home`. The list closes on
  Esc, an outside click (an application event filter while it is open), the button, a banner's
  `action_started`, a need's button or another page.
- `ui/needs_you_messages.py` (0.8.62): a new failure's message. `NeedsYouHub.failures_appeared`
  carries `FailureItem`s (key `banner:<key>` or `check:<label>\x1f<destination>`, title, whether
  it announced itself): a danger banner when `BannerArea.announced` fires, a banner whose tone
  became danger in place, and a failing check once the checks were first read
  (`set_rows(checks_read=...)`; the shell passes `_home_configuration is not None`, so the first
  read is a baseline). `FailureMessages` (built by `ShellWiring`, armed by
  `ShellWiring.arm_failure_messages`, which the desktop schedules
  `MainWindow._FAILURE_MESSAGES_DELAY_MS` after the window is built) shows one danger `Toast` in
  the `ToastHost` (`CompletionMessage(tone="danger", lifetime_ms=6000, announced_elsewhere=...)`),
  adds later failures to it in place (`ToastHost.update_message`), drops the failures the list no
  longer holds (`NeedsYouHub.failure_items`) and goes when `NeedsYouHub.opened` fires. Open
  calls `open_panel(item=...)`, which focuses that item (`NeedsYouPanel.focus_item`) or, for
  several, the most serious one. No message while the list is open.
- `ui/window_banners.py`: `WindowBanners` owns the window's `BannerArea` (0.8.62: shown in the
  Needs you list, which opens over `MainWindow.workspace_column`, so it spans the workspace only,
  beside the rail and the side panels) and builds the specs:
  - `follow_writer` (the warning tone; called at the end of `_show_database_writer_state`; a lease
    epoch counts each move into read-only or recovery-failed, so a dismissal holds until the lease
    is lost again);
  - `cache_space` (from `MaintenanceController._show_cache_status`; `alert=True`, the desktop's
    start, begins following, and a 10-minute `QTimer` then checks
    `CacheMaintenanceService.disk_free_percent`: one `shutil.disk_usage`, no cache walk;
    `cache_space_thresholds` reads the machine-local `cache_space_warning_percent` (15) and
    `cache_space_danger_percent` (5, never above the warning) and `cache_space_steps` makes the
    steps: the warning, the ladder's 15, 10, 5, 2, 1 % under it and the danger threshold);
  - `problem` (`MainWindow._show_operation_warning`: one banner per title, shown again on every
    occurrence);
  - `notice` (`show_startup_notice`: warnings become banners, the rest `ShellWiring.announce`
    completion messages);
  - `write_refused`, `takeover_notice`, `recovery_attention`, `crash_report`;
  - `coverage_audit` (the default of `MainWindow.ask_coverage_audit`; its **Scan these
    folders** calls `_scan_coverage_next_steps`).

  `shutdown` (from `_shut_down_components`, on close and on deletion without a close) stops the
  timer and removes every banner.
- A refusal that answers the user's own click keeps a non-modal box: `_show_notice_box`.
- `ui/table_fit.py`: `TableFit` (elastic columns with a minimum in characters, compact columns
  with a content sample or a width function of the font, optional weights: without any, a column's
  share is its default width; with some, a column they do not name has a share of 1), the pure
  `fit_widths` (0.9.9: a column's title stays whole wherever there is room for it),
  and `TableFitter` (a child of the header named `tableFitter`; it fits on viewport resize and
  show, font and style changes, a column shown or hidden and the end of a header drag; any resize
  it did not make is the user's and keeps its width; it installs a full-text tooltip filter on
  tables that do not show one themselves, `shows_full_text`). `PersistentTableBehavior(fit=…)`
  creates it, never saves the widths it gives, and saves `user_columns` with the layout
  (`TableLayoutState.user_columns`; a layout saved before infers them: an elastic or compact column
  whose remembered width differs from its default by more than 4 px). `fit_table` fits a table
  without remembered widths (the Albums list, the Research results); `add_fit_action` and
  `install_fit_menu` add **Fit columns to the window**. 0.8.37 (part RD2, V-04): `give_way` (columns
  hidden in order) and `comfort` (characters per elastic column): while the visible columns cannot
  all be comfortable, `TableFitter._give_way` hides the next give-way column (inside `applying`, so
  never saved), and shows only the columns it hid when the room comes back (`given_way`); a
  user-resized or page-hidden column never takes part. Review's queue: `give_way=(7, 5, 3, 1)`,
  `comfort=12`, Confidence compact at its number plus the whole Song match bar. Each pass
  measures the candidate columns once and subtracts the widths of the columns that give way.
- `ui/pipeline_ribbon.py`: since 0.8.58 Review shows no pipeline ribbon (option D replaced it with
  the state segment and the filters rail). The module keeps `PipelineCounts` and
  `next_pipeline_action`, the rule behind a new library's first step on Home
  (`home_workspace.first_step_for`); `PipelineRibbon` itself is no longer placed in any workspace.
- `ui/journal_time.py` (0.8.37, V-13): `journal_time_text` (the Windows short date and time,
  local) and `JournalTimeItem` (a `QStandardItem` that sorts by the moment through `__lt__`; the
  exact moment in its tool tip), for every journal table and Recent jobs.
- The fits: `library_workspace.TRACK_FIT`, `review_workspace.REVIEW_QUEUE_FIT`,
  `albums_view.LIST_FIT`, the `history_workspace` journal fits and `RECENT_JOBS_FIT`,
  `duplicates_workspace.EXACT_GROUPS_FIT` / `GROUPS_FIT` / `MEMBERS_FIT` and
  `design_system.RESEARCH_RESULTS_FIT`.
- Library and Review build each visible text cell's style option from one display value.
  Library keeps the formatted strings for up to 256 painted rows and refreshes them
  when the records, live stages, folder labels or duration format change. Review reuses
  the text prepared with its queue rows. The delegates still use Qt's current style, with
  the usual selection, state badges and confidence bars. The model's other roles remain
  available to selection, sorting, accessibility and tooltips.
- `InventoryTableModel.refresh_records` rereads changed, loaded rows with their Needs badges
  under the current filter. The desktop worker checks the model generation and each row's
  identity before updating the table and inspector in place.
- Library's **Edit tags** prompt uses `SettingsForm.enable_tag_editor` to merge the choice
  with saved settings and keep unrelated edits pending. Both permission and the selected
  ranges are checked again after the prompt. Preview and confirmation still guard each write.
- Tests: `tests/ui/test_v08xu_shell_banners.py`, `tests/ui/test_v08xu_table_fit.py`.
- `PersistentTableBehavior` uses `ui/list_layout_store.py` for local desktop preferences.
  `list-layouts.json` in the application data folder holds one record per list with column IDs,
  order, explicit width overrides, sort and page size. The first read imports the older
  database preferences in one read-only query. Writes merge and atomically replace the local
  file without taking the database writer role. These preferences stay outside settings profiles.
- `PageControls` emits zero-based page requests and a separate rows-per-page change. The
  controller supplies the available total. Tools keep their audit offsets separate from the
  local page of results. A comparison or preview keeps the same operation scope while paging.


</details>

<details>
<summary><strong>Activity: grouping journal events into one row</strong></summary>

- `application/activity_feed.py` (`read_activity`, `read_activity_detail`, `find_entry`) builds
  `ActivityEntry` rows from bounded reads: `HomeOverviewRepository.journal_heads` (at most 1,000
  heads per undoable journal; with `written_values=True` each file head also carries its written
  values, `JournalHead.written`), `db/activity_repository.py` (`file_write_facts` and
  `member_facts` read a write's source, target, decision id and written title, artist and album
  from its terminal event's manifest; `decision_facts`, `recent_decisions`, `pending_approvals`,
  `apply_events_of_decisions`, `events_at`, `bulk_members`, `journal_steps`), the scan jobs, the
  workflow events, the FLAC conversion, final-frame repair, Plex artist repair, Plex album merge
  and artist-name journals.
- Reading follows the disk (a whole-journal read took 32 s on a 13 GB database copy). `_collect`
  reads:
  - the heads (a single-file write's facts come with its head);
  - the intents of the batches committed since the oldest single-file head (a member write that
    recent is its batch's);
  - the decisions and the Applies that used them (`apply_events_of_decisions`: the decision index
    alone; a batch member's is matched to the first batch committed after it);
  - the Undo targets (`HomeOverviewRepository.undo_targets`: from the newest event back,
    `undo_eligibility.newest_undoable_sequence`);
  - the other sources.

  A batch's source (its first member's decision) and its members' facts (moved count, tracks,
  search words) are read only for the batches the page reaches:
  - members' paths alone, `member_paths`, for a page without a search: its moved counts and
    folders;
  - for a search, `member_search` reads every member's paths and parses only the members whose
    payload text holds one of its plain words, `plain_word`, falling back to every member's facts
    for other words;
  - a detail reads the members' facts;
  - payloads are read in place, `_fact_from_payload`: canonical JSON, so the source, target,
    decision and `managed_values` are found and decoded alone, anything else parsed whole;
  - `_select`: an undecided batch row counts as a match, then every batch from the page's oldest
    row on, `2 * BATCH_GAP` earlier, is read and the rows built again.

  A search reads members as far as its matches reach (at most `MEMBER_FACT_LIMIT`).
  `member_facts` reads a batch's members as one range of the journal (its committed events between
  the first and last member's), not one lookup each.

  `find_entry` reads a scan's, tool journal's or workflow outcome's row from its own source, and a
  write's or decision group's from only the sources it depends on (`_PARTS_BY_PREFIX`; Full Auto
  runs and unifications only when the write's source needs them). Queries that name operations
  filter the event type without an index (`_by_operation`), so SQLite walks the operation index,
  not every terminal event per chunk. A committed write's facts never change: `_FACT_CACHE` keeps
  them per database engine for the process (`clear_fact_cache`).
- Grouping: `home_overview.recent_changes(..., source_of=...)` folds single-file writes by kind
  **and source** (the authorizing decision's provider or `full_auto` origin; Home passes no
  `source_of` and folds as before); a batch's members fold into it; `_decision_entries` groups
  consecutive Review decisions (tool and Full Auto decisions are not rows; approvals an Apply used
  within `APPLIED_RIGHT_AFTER` fold into it); `_fold_full_auto_runs` folds a Full Auto run's writes
  into its workflow row; an artist-name unification's write is matched to its journal operation
  through the `WRITTEN` event's `bulk_operation_id` / `file_operation_ids`.
- Undo: `undo_operation` / `undo_operation_id` come from `latest_undo_targets` (Review writes) or
  `TOOL_UNDO_OPERATIONS` (a tool's write). A row whose change has several operations, such as the
  covers of three songs, names them in `undo_parts`. `ui/change_undo.py` has the questions, the
  steps and the answers that Activity shares with the tools' pages. After an Undo in Activity,
  `ToolRunPage.undone_elsewhere` withdraws the page's own offer. The desktop
  (`ui/activity_wiring.ActivityController`)
  routes a Review write's Undo through `ShellWiring.undo_route` (the window's own Undo slot and its
  confirmation) and a tool write's through `confirm_write(tool_undo_spec(...))` and the service
  operation on a `TaskRunner`. When the automation server holds writing, `_on_server` runs each of
  these Undos, and the check before one, as an operation run. `_begin_undo` gives `undo_job` its
  Cancel: between items for `_STEPPED_UNDOS`, else while the run waits. Revoke calls `ReviewQueueController._withdraw_approvals` (the U key's
  repository call); Resume scan `JobSurfaceController.resume_scan_job`; the banner's choices
  `_reconcile_recovery_attention` and `_open_recovery_items_in_review`, and (0.8.61) **Check and
  resolve**, `MainWindow.open_recovery_check`.
- Changes outside the music files (`application/program_activity.read_program_changes`): Kodi's
  Clean and cached pictures, JRiver's playlist repair, Plex playlists, imported M3U files, playlist
  files, playlist repeats, the entries of removed copies, songs added to playlists and given-back
  approvals.
  - Each `ProgramChange` is one row; its source is one of `PROGRAM_SOURCES`, and
    `PROGRAM_UNDO_OPERATIONS` names its Undo. A source without one says "No Undo".
  - The journals are read again only when one has a new event. A follow-up that started
    automatically after a write is no row.
  - `ui/program_words.program_words` gives the shown words, equal to the feed's English ones.
  - Songs added to playlists: `ProgramChange.additions` has one `AddedSongs` for each playlist of a
    click (`run_id`). `ActivityWiring._addition_undo` runs the preview of each playlist, asks once
    (`addition_question`) and then confirms them. The rows read no saved list; only the details do.
  - `ui/program_undo.py` has the question and the answer of each Undo. The tool and Activity use
    the same functions.
  - `tests/ui/test_v099_activity_programs.py` names the journal of every change a tool makes, and
    why a journal or a request has no row. A new writing tool or journal fails it until it is named.
- Check and resolve (`ui/recovery_check_dialog.RecoveryCheckDialog`) runs
  `history.recovery_attention.check`, `.resolve`, `.resolve.undo` and `.reconcile` on a
  `TaskRunner` through `_automation_service_for_window`. Its Mark as resolved has no `kind` (it
  changes no file). The window's recovery banner (`WindowBanners.recovery_attention`, text from
  `ui/recovery_notice.notice_text`) offers it first, so Home's Configuration and health does too;
  the journal's **Check and resolve…** (`checkRecoveryEntriesButton`, or a row's `activated`
  signal) and Activity's `activityInterruptedCheckButton` open it. `HistoryController
  .render_recovery_attention` lists marked entries after the others and calls
  `WindowBanners.refresh_recovery_attention`, which updates an open notice or removes it.
- The window reads an Activity page by offset and page size, with the matching count from the
  bounded Activity feed. It loads batch member paths only for the chosen page. A newer filter,
  search or page supersedes an older read. The page and its row details are read off the GUI
  thread when `defer_startup_work` is on.

  `ActivityRow` builds its chunks, tracks and journal steps when it is first expanded
  (`_show_contents`); `ActivityWorkspace.set_undo_state` updates each built row's action in place
  (`ActivityRow.apply_undo`: the button is replaced only when its kind changes). With
  `incremental` (the window sets it with `defer_startup_work`) `_render` plans the headings and
  rows and `_build_rows` builds them about `RENDER_BUDGET_MS` per event-loop turn, newest first,
  keeping the scroll position until the list is scrolled; `finish_render(key)` builds up to a row
  at once (`focus_operation`). Test: `tests/ui/test_v0833b_responsive_shell_scale.py` (a 200-row
  page of 50 tracks each under a 150 ms event-loop gap).

  `focus_operation` and `open_latest` request the page with the matching row in the feed.
  Every completion message (`ShellWiring.announce`) marks Activity stale.
  `ActivityController.shutdown` (from `closeEvent`) discards reads still running; closing waits
  for a tool write's Undo.
- Cost: `read_activity(..., profile={})` and `find_entry(..., profile={})` fill the dictionary with
  each phase's seconds (`seconds.journal_heads`, `seconds.undo_targets`, `seconds.tool_rows`, ...)
  and what was read (`count.journal_heads`, `count.recent_decisions`, `count.batch_sources`,
  `count.member_facts`, ...).
  `scripts/measure_activity.py` prints them for a database opened `mode=ro&immutable=1` (see
  [testing-ci-release.md](../testing-ci-release.md#measurement-and-benchmark-scripts)).

</details>

<details>
<summary><strong>Tools: the catalog, the badges and the five-step page</strong></summary>

- `ui/tool_catalog.py`: `TOOL_GROUPS` (Plex, Tags and names, Audio files) maps every existing tool
  (`ToolEntry`: key, words, group, `opens` = `run` or `dialog`, Help topic). `ADAPTERS` holds the
  tools on the shared page (`ArtistNamesTool` is in `ui/tool_adapters_tags.py`, `ReleaseIdsTool`
  in `ui/release_ids_tool.py`, `CreditsTool` and `CommentFramesTool`, shown as Copied comments, in
  `ui/earlier_writes_tools.py`, `ContentMismatchTool` in `ui/content_mismatch_tool.py` and
  `RolledBackApprovalsTool` in `ui/rolled_back_approvals_tool.py`). Each
  implements `ui/tool_run.ToolAdapter`: `audit(service, progress, is_cancelled) -> AuditOutcome`,
  `preview(service, rows) -> PreviewOutcome` (its `WriteConfirmationSpec`, built with
  `change_rows`), `apply`, `undo`, `undo_spec` and `choose` (a database-only decision such as an
  artist-name override).
- One file for each group registers its tools (0.9.9): `ui/tools_open_plex.py`,
  `ui/tools_open_tags.py` and `ui/tools_open_audio.py`. `*_TOOLS` are the group's adapters;
  `*_OPENERS` say what every other key opens (functions of `ToolsWiring`, which keeps the pages
  and jobs). A group's new texts are in `ui/messages_tools_<group>.py`.
- `tool_catalog.TOOL_ALIASES` keeps the key of a tool that became part of another
  (`ToolAlias(key, filters)`). `ToolEntry.alias_keys` gives such a key to the search words that
  name one task of a tool: `tools_search.find_tools` puts it in `ToolMatch.opens` when the typed
  words fit one task only, and its line says which words matched. `resolve_tool` is asked wherever
  a key is opened, so a saved check, a check-up card or a menu entry still opens the right tool, at
  its scope. Tests: `tests/ui/test_v099a_tool_seams.py`.
- `ui/tool_run.ToolRunPage` is the one page: `StepIndicator`, the results table (`ToolRow`:
  `needs_choice` rows start unchecked, `selectable=False` rows have no box), Preview, Apply (only
  while the checked rows equal the previewed ones; one `confirm` call), Undo. Every call runs on a
  `TaskRunner`; `writing` keeps the window open (`MainWindow.closeEvent`); `cancel` sets the event
  an audit's `is_cancelled` reads.
- 0.8.36 (part RD): the optional members a tool's window used to keep
  apart, read with `getattr` so an adapter declares only what it has: `filters`
  (`ToolFilter`: a text box or a choice on `toolRunFilters`; the audit receives
  `query=page.query()` when `takes_query`; a `live` filter's `match(row, value)` narrows the
  listed rows at once), `options` (`ToolOption` check boxes on `toolRunOptions`, read by the audit
  and the preview; `adjust_rows(rows, query)` re-derives the rows when one changes, and the
  preview is stale until it runs again with the options in force), `actions` (`ToolAction`: the
  More menu `toolRunMoreMenu`; `run_action(service, key, rows, query) -> ActionOutcome`, a read
  or a database-only decision, never a write; `needs_row` / `applies` enable it per selected
  row), `free_choice` (Use another value… > Type another…, through the page's `ask_text`),
  `has_details` / `details_text(row)` (the **Selected row** tab, `toolRunDetails`) and `pages`
  (`toolRunLoadMoreButton`: an audit whose `more_available` outcome names a `next_offset` reads
  the next page with `offset=` and appends it). `AuditOutcome`, `PreviewOutcome`,
  `ApplyOutcome` and `ActionOutcome` carry `lines` for the **Results** tab (`toolRunLog`); an
  Undo may return an `ActionOutcome`. The results table has an EmptyState
  (`attach_empty_state`). `has_full_tool = False` hides **Open the full tool**: Artist names,
  Release IDs and Credits (0.8.36) and Comment frames, the Plex tools and the duplicate-copies
  tool (0.8.37) carry every option of their retired windows (their words in
  `ui/credit_details.py`, `ui/duplicate_details.py` and `ui/plex_details.py`; the helpers every
  adapter shares in `ui/tool_common.py`); `ToolsWiring.open_tool` fills Artist names' find box
  and Release IDs' folder from Library's selection. Tests:
  `tests/ui/test_v0836rd_tool_pages.py`, `tests/ui/test_v0837rd2_tool_pages.py`.
- 0.9.8 (part F1) adds, all optional: `previews(row)` (the checked rows Preview plans and
  counts), `preview_limit`
  (the most rows a preview plans: the button counts no more and the footer says how many wait),
  `undo_row(outcome) -> (key, name)` (the Undo acts only while that row is selected; Plex
  playlist repeats), `apply_style` ("write", "remove" or a function of `query()`: the Apply
  button of a tool with `apply_kind = "read"` that changes another program, Kodi's Clean and
  JRiver's Repair), `ToolRow.starts_unchecked` (unchecked without "needs your choice") and
  `WriteConfirmationSpec.no_undo` (the reversibility shown in view,
  `writeConfirmationNoUndo`). A live filter no longer makes a preview out of date
  (`_planned_query`), an out-of-date preview keeps Apply in view, off, with its reason, and Undo
  stays in view during a new preview. A choice filter has a caption
  (`toolRunFilterLabel_<key>`); **Clear the filter** resets a live choice and the empty table
  names its words, not its key. Tests: `tests/ui/test_v098f1_tool_page_steps.py`.
  Also: `has_undo = False` drops the Undo step (`step_names(writes=, undo=)`: Compare with backup
  copies, Duplicate albums, two tasks of Media servers); an adapter with `audit_uses_writer`
  gets the `*_KEEPS` notes and empty texts ("keeps what it finds; it changes no file", see
  `ToolRunPage._keeps`); `audit_available = False` shows the description as the empty text;
  a declined confirmation of an adapter with `apply_text` says `TOOL_RUN_CANCELLED`, not "Apply
  cancelled". Tests: `tests/ui/test_v098f1_shared_words.py`.
- 0.9.9: **Media servers** is one entry of the catalog with several adapters. `MediaServersHome`
  (`ui/media_servers_page.py`) is the overview and owns `ServerTabs`; choosing a task opens that
  task's adapter on the same page (`ServerPlaces.show`) and keeps the Kodi device. Each task
  keeps its own `key`, so its recent Undo and the write gate are the ones it had as a tool.
  `TOOL_ALIASES` sends the four old keys to `media_servers` with the filter `task`. Each task is a
  place of its own for Back and Forward (`ServerTask.place`, "tool:media_servers/kodi_covers"), and
  `ToolsWorkspace.restore_place` keeps the result of a task that still shows. A task that
  starts a job counts nothing as changed and leads to Activity (`kodi_library_tool.job_outcome`).
  `ui/server_job_watch.job_end` says how a job ended: green only when the run and its result are
  complete and nothing was refused or failed.
  Tests: `tests/ui/test_v099h_media_servers.py`, `tests/ui/test_v099h_server_fixes.py`,
  `tests/ui/test_v099h_walk.py`.
  - Each task saves its last check under its own `audit_key`. `application/server_checks` reads them:
    a check that an older version saved under `media_servers` or `kodi_library` counts for its own
    task until the next one, and a check is dropped once a run of its write operation was submitted
    after it. `library_checkup.read_checkup_audits` folds them into one `media_servers` record
    (sum, each task by name, the oldest date) for Tools and the check-up.
  - A task that takes all rows or none sets `ServerTask.takes_all`, the reason its button is off.
- 0.9.9: **the redesigned page**, one tool at a time. An adapter with `page_style = "scope"`
  gets it; every other tool keeps the five steps above. One `ToolRunPage` runs both:
  - `ui/tool_page_view.ToolPageView` fills a `ToolShell` (parts: `docs/ui/design-spec.md`, 9.5a).
    `ToolRunPage._show_look` points the page's names (`apply_button`, `steps`, ...) at the shown
    look and moves the one table. The view never reaches a service that writes.
  - The steps are Scope, Check, Review, Apply, Done (`ui/tool_steps.PAGE_*`); a tool that only
    reads ends at Review. `page_message` gives the new words ("Check") for the older ones.
  - **Apply** is `ToolRunPage.apply_checked`: `_write_refused` at the click, then the existing
    `preview()` with a Cancel and locked ticks, then the existing `apply()` with its rechecks and
    its one confirmation. A plan is used once. Cancel, a refusal, a change or a failure drops it.
    The ticks stay. The focus goes from Apply to Cancel, and back when nothing is written.
  - **After each confirmation** (Apply, Undo, a checked Undo, a More action that writes) the page
    looks again whether this window writes. Another program can take that over while the question
    is open. Then nothing is written, and the repeated click asks its question again.
  - **After a write** nothing reads the whole scope again (`ToolRunPage._check_written`,
    `ui/tool_recheck.py`). An adapter's optional `recheck(service, keys, progress, is_cancelled, *,
    query)` returns the rows of these keys as they are now: a key without a row is done and leaves
    the list, a row with a new key is added. Apply passes the rows it took, Undo the same ones,
    `choose` its row, and an action with `ActionOutcome.recheck` the rows it was given.
    - Without `recheck`, or when it is cancelled or fails, the write's own result decides: the rows
      in `ApplyOutcome.written` are done. Without that they all are, if `count` covers them and
      there is no problem. Any other row it took is left out until the next check. Undo puts the
      rows back.
    - The line under the heading keeps the time of the check and says how many changed since.
      `recounted` tells the list of tools the new number without a new time. A check that was
      stopped starts over.
    - A tool whose check needs the writer (`audit_uses_writer`) is never read again by itself.
    - The Undo of an older write, or a change for the whole tool, has no known rows: the page
      says so and offers **Check again**.
  - **Results out of date** (`ToolRunPage.out_of_date`): when the scope or an option is not the one
    that was checked, Apply is off and says why. The checked scope brings it back. An option that
    only Apply reads says `ToolOption(apply_only=True)`; one that `adjust_rows` applies to the list
    counts as current.
  - **A tick belongs to its proposal** (`tool_recheck.same_proposal`): a row keeps it only while
    `needs_choice`, `change`, the cells and the payload are equal, or what an adapter's
    `proposal(row)` answers instead of the payload. Without anything to compare the tick goes. A
    row whose value the person just chose stays ticked.
  - **A list can hold every song** (`ui/tool_list_facts.py`, 0.9.10). The check's worker counts what
    each chip lists and which rows start ticked, and hands that over with the rows.
    After a write, the worker also compares the earlier and returning rows and counts the
    changes with the adapter’s `found_in`. The page uses them only for the same original list.
    - A filter's `match` and an adapter's `undo_kind` and `proposal` look only at the row they get:
      a worker calls them, and the answers are kept as long as the page holds these rows. A changed
      row is a new row in a new tuple (`update_review_rows`).
    - `Ticks` holds what the person ticked; `Listed.ticked` is the one answer to "which are ticked"
      for the table, the bar and Apply.
  - **No tick stays on a row that a write did not do.** What Apply left out, refused, failed or
    could not confirm comes back without its tick. Only an unchanged row that a cancelled or
    paused write never reached keeps it (`ApplyOutcome.not_reached`).
    - `ApplyOutcome.left_out` gives the reasons, `{row key: a sentence}`. The page shows them at
      the tick, in the detail pane and to a screen reader (`ToolRunPage.why_unticked`).
    - After a write that broke off (answer lost, server gone) the page reads the taken rows
      again (`_check_broken_off`). Without `recheck` the list is out of date.
    - A check that fails or is cancelled leaves the list and its ticks as they were.
    - Tests: `tests/ui/test_v099a_tool_page_recheck.py`.
  - **A check that did not end** (stopped, cancelled, failed) says "Not finished" at Review, never
    "Nothing found". A service's "Preview again" reads "Check again" on this page
    (`tool_page_view.check_again_words`). Tests: `tests/ui/test_v099a_tool_page_words.py`.
  - **What a check leaves open** takes every "all is well" away. An adapter counts it in
    `AuditOutcome`:
    - `unread`: items of the scope that got no answer. `read` and `total` count them too, and the
      page takes them off "n read".
    - `unsolved`: items that were checked, are not right, and can't be put right on this page.
      `found` does not count them.
    - `unread_reasons` and `unsolved_reasons`, `{reason: count}`: the reasons of
      `ui/tool_left_open.py`, or the adapter's own with their messages in `reason_words`.
    - With either, the heading, Review and the empty list name the numbers instead of "Nothing
      found". Check and Review get no green mark, and the card after Apply is not green.
    - `open_text(found, checked, words)` lets a tool say it in its own sentence, and
      `review_left(left)` the short line under the step Review.
    - Rows with `unread=True` or `unsolved=True` are counted, and a button lists only them. A row
      that a write left in doubt counts as `unread`.
    - Pause and Continue add the numbers up; `counts_whole` and `continue_replaces` replace them.
      A page of **Load more** never lowers them.
    - The saved check keeps both (`ToolAuditRecord.unread`, `.unsolved`). Only `.clear` may read
      as "OK" in the list of tools and the check-up.
    - Tests: `tests/ui/test_v099a_tool_page_open.py`.
  - **What a check or a write may claim** (`tests/ui/test_v099_honest_a.py`):
    - A stopped check never becomes a whole one. After its found rows are repaired, the heading is
      "Nothing to change so far", and the saved check stays the last whole one.
    - Only a check of all that a tool can check is saved as its result
      (`ToolRunPage.checked_whole`). A folder, a typed name, a choice other than the first, a card
      or a run that ended at its limit covers a part: the page shows its result, and the list of
      tools and the check-up keep the last whole one.
    - An adapter that knows better has `whole_scope(query) -> bool`: True for a card that means the
      whole library, False for a tool that reads chosen tracks.
    - A row that `recheck` does not return is done: only a tool that looked may leave it out. With
      `recheck_names_all = True` the adapter returns every row that it could read, also the right
      ones, and a missing one counts as not checked.
    - A result with `recovery_required` never says "Nothing was written" or "left unchanged".
      `ui/write_results.py` has the texts for every page: `write_problems(result)`, or
      `files_in_doubt(result)` and `failed_unchanged(result)` for a page with its own words.
    - `tests/ui/test_v099_files_in_doubt.py` runs such a result through every tool that writes.
      A new tool fails it until its result is in the table.
    - The plan, the write, More actions and Undo build their texts in the language of the window.
    - `tests/ui/tool_stand_in.py` stands in for each registered tool over made-up results. A new
      tool is in these tests from its first day.
  - **The keyboard** (`ui/focus_order.py`, `tests/ui/test_v099_keyboard.py`):
    - `ToolShell` puts its parts into the Tab order in which they stand on the page
      (`order_focus`), when parts come and go and at every Tab. A page adds nothing for it and
      calls no `setTabOrder` between its parts.
    - It also lets Tab leave every list (`setTabKeyNavigation(False)`): a table of Qt's keeps Tab
      for its cells.
    - Scope cards and chips are one stop, the chosen one (`one_tab_stop`). A pane is a stop only
      while it has something to scroll, and it needs a name (`stop_while_it_scrolls`).
    - The test walks every registered tool and every page of its own, with `tab_stops` of
      `tests/ui/tool_pages.py`. A new page in the frame fails it until a test walks that page.
      It also asks that each control has a name, that Tab reaches each once, that no arrow key
      changes a tick or a decision, and that the focus is on something of use after each step.
    - `ToolFocus` (`ui/tool_focus.py`, 0.9.10) gives the focus to the result of a step that the
      person started, and says the result when the person is elsewhere. A page of its own names
      its part of the work with `reading_results()` and calls `focus_later()` when its state
      changed; `keyboard.say(words)` announces words that already stand on the page.
    - `show_in_view(widget)` scrolls every pane around a control. The arrow keys pass a button by
      with `leave_arrows_to_page`, on a page that reads them itself.
    - Test: `tests/ui/test_v0910k_keyboard_focus.py`.
  - **Leaving while a change is planned** (Back, another tool, another workspace) gives the plan
    up: no confirmation opens elsewhere and nothing is written (`ToolRunPage._leave_plan`; a
    writing More action and a checked Undo too). While a confirmation is open, another tool waits
    (`confirming`, `confirmation_closed`).
  - **Tick all** leaves rows with `needs_choice` alone, unless the adapter sets
    `tick_all_takes_choices = True`. A picture tool's ticks stay valid while a filter hides them:
    the bar and the first line of the confirmation say how many. `PreviewOutcome.planned` names
    the rows of the plan when it left ticked ones out; only those are counted.
  - A tool with a panel of its own shows its content where the list stands with
    `ToolRunPage.set_body(widget)`; None gives the list its place back. `set_touches` says the
    header's chips anew. `update_review_rows` writes only the lines of the rows that are new
    objects, up to `FEW_ROWS`; other changes fill the list again. Tests:
    `tests/ui/test_v099a_tool_page_rows.py`.
    - The table behind such content stays empty: a check, a chip or a decision writes no line that
      nobody sees. `set_body(None)` fills it. Read the results from `visible_rows()` and
      `checked_rows()`, and the selected one from `ToolPicturePanel.show_row`, not from the table.
  - **One tool leaves before the next one opens** (`tests/ui/test_v099_every_tool_after_every_other.py`
    opens every registered tool after every other one):
    - A panel of a tool's own leaves the frame (`ToolShell.set_inspector(None)`) before it is
      deleted, also when the next tool has the older look.
    - A tool that fails while it opens is not open (`ToolRunPage.open_tool`): the next click opens
      it anew.
  - **What the questions say** (`tests/ui/test_v099_question_says_undo.py`,
    `tests/ui/test_v099_undo_question.py`):
    - The page sets `WriteConfirmationSpec.can_undo` when every planned row has an Undo for its
      whole change. A page that builds its own question sets it itself. `no_undo` always wins.
    - The question before an Undo lists the confirmed changes turned round (`tool_recheck.undo_rows`)
      when the write finished all of them and the tool lists nothing itself. Without rows there is
      no list.
  - **A button that is off says why** (`tests/ui/test_v099_off_says_why.py`), in its tooltip and to
    a screen reader (`set_action_blocker`), or it is not there. `OperationRunJob.show_buttons` does
    that for Pause, Continue and Cancel.
  - **Counts** read "1 track" or "3 tracks" (`home_overview.plural`, or a `Message` with a
    `plural`), never "track(s)". `tests/ui/test_v099_counts_read_right.py` reads the sources.
  - A tool that only reads has a bar when it has `actions` or a `free_choice`, with More alone.
  - Optional members of an adapter: `touches` (`tool_header.Touch`: chips, amber or indigo) and
    `server_name`; `subtitle` (one line, else the description); `change_column` (the column that
    paints `ToolRow.change`); `why(row) -> Why` (the detail pane); `scope_text(query)` and
    `coverage(service, query)` (a sentence, read off the window's thread; it only reads);
    `check_text`, `start_text`; `preview_cancellable` (`preview` receives `is_cancelled`);
    `column_widths` (the usual width of the first columns in pixels).
    - `apply_label(count)`, or `apply_label(count, query)` when the scope decides the words.
    - `"undo"` and `"can_undo"` in `touches` say that Activity has the Undo too, also after a
      restart. `tests/ui/test_v099_undo_stays.py` has a line for each such tool: it applies the
      change, opens a new window and presses the Undo of Activity's row. A tool without a line
      fails. `"undo_here"` (the Undo is on the page only) is no tool's since 0.9.9, because such an
      Undo is lost with the next tool.
    - `undo_kind(row)` answers for one row, and `read_undo(service)` for a setting that takes the
      Undo away (`tool_server_service.undo_with_backups` for **Backup strategy**). The header, the
      steps and the hint beside **Undo** follow the listed or the written rows. Tests:
      `tests/ui/test_v099a_tool_page_undo.py`.
    - `undo_kind(row)` is `"some_undo"` when one row changes two things and only one has an Undo.
      Such a row never starts with a tick, and the question before Apply shows the tool's
      `reversibility`, which names the part without an Undo. A tool with `undo_in_plan = True`
      sets `no_undo` and `reversibility` from its plan, which may leave that part out (Artist
      names, when Plex can't merge).
    - `apply_blocker(rows, total)` keeps Apply off with the tool's own reason.
    - `right_column` names the column in which a row with `answer = "right"` has its green check
      mark (0.9.10); without it that is `change_column`.
    - `audit_key`: the key under which the last check is saved, for a tool with several tasks
      (`tool_run.audit_key`).
    - `tick_all = False` hides **Tick all** in a tool that changes one item at a time.
    - `apply_blocker(rows, total)` gives the reason why these ticked rows can't be applied, of
      `total` in the whole result (hidden rows count too); empty or None lets Apply go on. Apply
      is off and the reason stands beside it, also for a screen reader. A read-only window, a
      result out of date and work under way come first.
    - `audit_key` is the key of the saved last check when one tool has several adapters; without
      it that is `key` (`tool_run.audit_key`).
    - `item_heading` names the first column of the confirmation when its rows are no tracks
      ("Artist"). `WriteConfirmationSpec.item_heading` does the same for one confirmation.
  - The result columns share the list's width (`tool_changes.results_fit`): the first one and the
    change column take 220 parts, every other one 110, unless `column_widths` says otherwise. Test
    widths, and take pictures, with a `session_factory` (`tests/ui/tool_pages.open_page`), as in
    the app: only then the table remembers its layout.
  - `ToolFilter.kind` may be `"cards"` (what to check; none is chosen for the person, and Check
    waits) or `"chips"` (always live; the first is chosen). `browse="folder"` adds the folder
    dialog. `ToolRow.left_out` is the reason a row is left out of this Apply.
  - `AuditOutcome.counts` gives each chip its number for the whole result. Without it a complete
    result is counted here and an incomplete one shows no numbers. **Load more** replaces the
    counts. A check that goes on after a stop adds its own, unless `counts_whole=True`. A chip
    that counts more rows than the list holds says so. `found_text(found)` gives the heading of
    the result. `ApplyOutcome.next_step` (`NextStep(text, tool)`) offers the next tool on the
    result card. `NextStep(text, place=review_place("approved"))` shows a view of the window
    instead (a `navigation_history.Place`). It only shows it, as **Back** does.
  - **An answer for everything the person named** (0.9.10). `ToolRow.answer` is `"right"`,
    `"absent"` (not found) or `"other"` (the tool has nothing to do with it). Such a row has no box.
    - `AuditOutcome(named=True)` makes the list start at the chip `ToolFilter.named`, which holds
      all rows. `answers_text(rows, counts)` gives the heading, `Why.steps` the ways on
      (`NextStep(check={...})` fills the filters and checks again).
    - Typed names: `domain/near_names.NearNames` finds similar ones, `ui/absent_names.py` words
      a name that Plex doesn't have, `application/library_artist_tracks.py` looks in the Library.
    - Chosen files and folders: `ui/named_files.py`. `with_all` adds the chip, `folder_answers`
      a line for each file of a folder that the check did not list, `all_listed` marks a list that
      holds them all already, and `folder_is_gone` (it asks the drive) tells a folder that isn't
      there from an empty one. More than `MOST_LISTED` files are listed as the whole Library is.
    - `ToolFilter.skips_empty` is for a tool that is always asked about one name: a check that
      leaves the chosen chip empty ends on the first one with rows.
  - Texts: an adapter gives `words.X.text` of its group's `messages_tools_*` file;
    `ui/tool_texts.py` finds the message by its English words and the page shows its translation.
    A text that is not declared there fails `tests/ui/test_v099a_tool_seams.py`.
  - The example to copy: `ui/release_ids_tool.py` and `tests/ui/test_v099a_release_ids.py`.
  - Results show in pages of 250. A filter hides rows; hidden rows are never applied.
  - No click may hold the window for more than 0.25 seconds, also with 190,000 results
    (`tests/ui/test_v099_long_lists.py`):
    - More than `SORT_AT_ONCE` results are sorted in turns of the event loop (`ui/tool_sort.py`).
      The list stays as it is until the order is ready, and Apply waits with its reason.
    - The order is kept for the next page and the next filter. A new list is sorted again.
    - Another page or another order counts nothing again (`ToolPageView.reordered`).
    - What reads every result uses `map` and `filter` with an `attrgetter`, without a Python step
      for each one.
  - `refresh_write_access` shows the read-only notice when a tool opens and when the window's
    writer changes. It asks nothing; the notice's button and Apply do. It names only what the page
    has: Apply, a check that keeps what it finds (`check_writes`), or both. A page where all works
    read-only shows none.
  - A tool with its own page puts it into a `ToolShell` (`set_body`, `add_scope`, `add_filters`,
    `set_inspector`) and opens it with `ToolsWiring.show_tool_form`, which gives it the window's
    `write_blocker`. When it changes something, `writing=` and `running=` are required: the window
    stays open during a write, and Escape does not leave a running step.
  - Pages of this kind: **Playlists** (`ui/playlists_page.PlaylistsPage`, see
    [Plex](plex.md#the-page)), its Build (`ui/plex_playlists_dialog.PlexPlaylistsDialog`) and
    **Plex music sidecars** (`ui/plex_sidecars_page.PlexSidecarsPage`).
    - Build's live preview runs 650 ms after the last edit in its own `TaskRunner`. It
      reads with this window's service (`ToolServerService._local`), so the server keeps no run of
      it. Only the newest revision of the editor is shown.
    - Every folder the preview asks Plex about costs Plex a pass over all its files. So
      `PlexTrackKeys` keeps the answers while the page is open, a new name starts no preview, more
      than 40 new folders wait for a longer pause, and an edit, leaving the page or closing it ends
      the preview before its next question. What can be confirmed always asks Plex itself.
    - Edits that are not saved are asked about (`_leave_edits`) before another recipe, a new one
      or other tracks replace them.
    - Apply asks once, saves the recipe when it was edited, previews the saved recipe on the
      service that writes, and compares the result with what was confirmed. A difference writes
      nothing (`_start_apply`). The page says apart whether something changed or the server
      did not answer.
    - Its parts: `ui/playlist_rule_rows.py` (rules), `ui/playlist_builder_parts.py` (order,
      destination, warning), `ui/playlist_comparison.py` (now and after in one table),
      `ui/playlist_history.py` and `ui/m3u_playlist_panel.py`.
    - The sidecar page reads `plex.nfo.audit`, whose `existing_xml` is the text of the file that is
      there (None when it is not UTF-8 text or changed). The plan made at the click must match the
      shown path, action, existing file and content before the confirmation opens.
      The plan and the write read every track of the folder, so with the server they are runs
      that count the tracks (`_SIDECAR_RUNS` in `ui/tool_server_service.py`).
    - `ui/segmented_choice.SegmentedChoice` is the row of two or three joined choices.
    - On both pages, a step that ends in a question asks nothing when the page was left meanwhile.
    - Tests: `tests/ui/test_plex_playlists_dialog.py`, `tests/ui/test_plex_playlists_review.py`,
      `tests/ui/test_plex_playlists_requests.py` (counts the requests to Plex) and
      `tests/ui/test_plex_sidecars_page.py`.
  - Its buttons that write start through `shell.on_write(button, action, run, targets)`; any other
    way to a write asks `shell.write_refused(...)` first. The audit in
    `tests/ui/test_v099a_tool_write_gate.py` refuses a page that does neither.
  - The rows of filters and options wrap (`WrappingRowLayout`; a text field takes the width that is
    left on its line). `tests/ui/test_v099a_tool_width.py` opens every tool at the smallest size
    with Large text, and one at 200% scaling.
  - Tests: `tests/ui/test_v099a_tool_parts.py`, `tests/ui/test_v099a_tool_page.py`,
    `tests/ui/test_v099a_tool_page_leaving.py`; `tests/ui/tool_pages.py` drives both looks.
- 0.9.9: **Sync to Plex** (`plex_sync_form.PlexSyncForm`) is a `ToolShell` of its own, because its
  comparison and update run on the window's sync job:
  - `plex_sync_rows.sync_review(result)` turns a comparison into rows (no Qt): what changes, what
    stays and why, and `folders`. `SyncReview.changes_plex` decides the button. `needs_review` lists
    what an update left.
  - "Plex already matches" needs `SyncReview.proven`: nothing `unread`, `away` or `unscanned` (the
    service's `not_compared`) and nothing `kept`. `gone` only counts the folders' files that are no
    longer there: a quiet line (0.9.10). `left_open` gives both numbers as a `LeftOpen`, so
    Check and Review are not marked as done. After an update, `read_back` counts what was not read
    back, and `left_of_comparison` names what the update did not send or ask: "Nothing needs you."
    waits for both.
  - `_page_failure` says what Plex may have after an update that stopped. `_SyncService.ended` tells
    a server that refused from one that was lost.
  - `plex_sync_table.SyncTable` is a model view, so 10,000 rows need no pages. A tick is a track:
    the service always sends every field of a track.
  - A merge of a split album has no Undo, so its tracks (`SyncReview.merging`) never start ticked
    (`starts`). `linked` holds the tracks that are ticked as one (`together`): those of a split album,
    and those that change the cover of one album. Field updates start ticked: they can be changed
    back by changing the tags and syncing again.
  - `_Albums` finds what a sync does to whole albums: the album that a moving track joins
    (`SyncRow.joins`) and the albums that only some tracks leave (`parted`).
  - `PlexSyncController.apply_tool_preview` always compares once more before the question while a
    sync can merge (`_ToolPlan`, phase "plan"): the same scope when every change is ticked, so that
    its folders are scanned; otherwise the ticked tracks, with the albums that they join.
    `_finish_tool_plan` confirms that comparison. `leave_tool_plan` ends a plan when the page is
    hidden.
  - `SyncReview.recheck` compares the new comparison with what was shown (`Recheck`). Tracks whose
    changes are not the ones shown are left out with the reason, and so are files that were not
    listed; the rest is compared once more: a confirmation is bound to its tracks. Tracks that match
    by now go, and the rows that were not ticked stay (`without`). A track that could not be compared
    again (`Recheck.unread`) is left out too, and neither changed nor matches.
  - After an update, `_drop_kept_plex_lists` clears the Plex albums and artists that the window
    keeps for other tools, because the background server may have made the update.
  - `_confirm_and_sync` asks once (`plex_sync_confirm.sync_confirmation`), then checks the setup,
    the writer and the comparison again before the execute.
  - Every ending of a run comes back through `PlexSyncForm.show_result`, `show_comparison` or
    `keep_comparison`. Library's Plex menu opens this page with its scope (`compare_scope`).
  - What the page can't work without stands in its card with `OutcomeCard.show_need` (0.9.10): it
    has no Close, and comes back whenever other words go, so choosing a card never wipes it off.
    `setup_reason` is an incomplete setup: only that turns Compare off.
  - A complete setup that nobody tested (`connection_untested`) is tested by the comparison's own
    worker: `plex_connection_check.check_saved_connection`, two requests that only read. A failed
    comparison makes the same test to say why (`connection_problem`). An update still needs a tested
    connection (`_tool_writer_current`).
  - Tests: `tests/ui/test_v099d_plex_sync.py`, `tests/ui/test_v099_honest_d.py`,
    `tests/ui/test_v0910_sync_connection.py`.
- 0.9.10: **Repair files** (`ui/repair_files_tool.py`) replaced the four audio repairs.
  - One adapter on the redesigned page over `audio.repair_files.*`. `SCOPED_AUDIO_TOOLS` in
    `ui/tools_open_audio.py` gives it Library's selection. The old keys are aliases with the
    filter `repairs`, which ticks that one repair.
  - `RepairFiles.check` reads inventory in batches of 500 and the files in order on workers.
    It issues no confirmation. `application/repair_candidates.py` lists the files. The plan,
    the repairs and Undo pass `progress`, so a background server does each as a run.
  - `Look` is what the check found of one file. Before the question, `preview` compares it with a
    fresh look and leaves out what changed. `_without_changed` does the same when the engine
    refuses the confirmation because a file changed while the question was open.
  - What was not looked at is `AuditOutcome.unread` with its reasons, and "Can't repair" is
    `unsolved`. Files that no chosen repair fits are named before the start (`count_by_fit`)
    and join `unread` when the check ends, so "Nothing to repair here" needs all of them. So do the
    files the last scan could not reach (`count_out_of_reach`; Integrity check has the same count).
  - `_calm` passes on at most one progress report every 0.05 seconds: thousands of quick files
    would keep the window busy with reports.
  - The page names its run before it sends it (`operation_run_id`), as Review does. The journals
    keep that name. So two windows that confirm the same repairs never mix up their results.
  - When an answer is lost, `ToolServerService` looks for the run with that name for a minute. Then
    `automation/repair_files.journaled_repairs` says what that run wrote.
  - The operations that go this way are `desktop_versions.DESKTOP_TOOL_REQUESTS`. A page passes
    `progress` with each. Without it, or with a name for another operation, `ToolServerService`
    raises an error instead of sending a request without the name.
  - Undo tells three things apart: the originals it put back, those that were back already, and
    files that another window repaired again since (`repaired_since`).
  - Tests: `tests/ui/test_v0910p_repair_files.py`, `tests/ui/test_v0910p_repair_honest_end.py`,
    `tests/ui/test_v0910p_own_repairs.py`, `tests/ui/test_v0910p_tool_links.py`.
- 0.9.10: **Integrity check** (`ui/integrity_check_page.py`) replaced the audit of a selection and
  Check files again.
  - It is a `ToolShell` that follows one `library.integrity_recheck.run`. The window keeps the run
    (`ui/integrity_recheck.IntegrityRecheck`), so a check outlives the page and a paused one is
    found after a restart.
  - `automation/integrity_check_results.py` reads the counts, the verdicts before the check and
    the list after it, all off the interface thread.
  - `checked_before` is the start time. Continue skips what was checked since, and the list shows
    what was checked since. The run's `already_checked`, `checked` and `not_checked` add up to the
    files of the scope, and its progress counts the whole check.
  - A file that could not be read gets no saved verdict, so it stays outdated or never checked.
  - `tool_states._integrity_state` says "OK" only when no file of the Library is unchecked.
  - `cover_facts.library_files` is the scope of the tools that look for damage: also the files
    whose inspection failed at the scan.
  - Tests: `tests/ui/test_v0910p_integrity_check.py`, `tests/ui/test_v0910p_honest_end.py`,
    `tests/unit/automation/test_v0910p_integrity_check_run.py`. Both pages with the keyboard alone
    and in a read-only window: `tests/ui/test_v0910p_keyboard_and_read_only.py`.
- 0.9.10: **the measuring workbench** (`ui/measuring_page.MeasuringPage`) is the page of the tools
  that listen to songs: settings left, readings right. Its docstring lists what a tool supplies.
  - `ui/measuring_parts.py` has its parts: which tracks, the table and its rows.
    The table keeps the current column’s sort groups across **Read more**. Replacing
    readings or choosing another column discards them.
  - Counting, reading, planning, writing and Undo run beside the window's thread. Measuring, a long
    plan and the write are operation runs, so Pause, Continue, Cancel and the activity strip work.
  - `readings_changed` is for a choice that only sorts the readings anew. `settings_changed` counts
    the tracks again. While `needs_measuring` returns a reason, **Apply** waits and shows it.
  - A plan covers the ticked rows as they were shown. `plan` returns what changed since in
    `left_out`, and the page shows the count and the reason in the question.
  - After Apply and Undo the page calls `readings_outdated` and reads its lists again.
  - `automation/measured_writes.py` reads from the file journal what a confirmed write did. A run
    that failed, was cancelled or lost its server has no list of it: `settled` adds the files to the
    run before `written` sees it, and `writing_run` finds a write whose start got no answer.
  - The journal also decides about a file that the run did not write. When its change stopped in the
    middle, the item is `in_doubt`: `run_items` leaves it out of what `written` counts, and the page
    names it with its message. A leveling write keeps its Undo in `doubts`. An outcome with
    `new_version_stays` is written: the song is at its place and was changed since.
  - `reached` says how many of the chosen tracks were measured and what was not
    (`tool_left_open.LeftOpen`, own reasons in `reason_words`). Only a whole one says "Nothing
    found". A tool says in `how_far` what became of the tracks it took. One that sorts its readings
    in `read_rows` hands the numbers over in `MeasureRows.extra`.
  - `reached` adds the tracks that the last scan could not reach, from `out_of_reach_count` of the
    run. A run without that number (before 0.9.10) never says "Nothing found". `gone_count` is only
    a quiet line. Before the start both are in `MeasureCount` (`away`, `gone`).
  - `proposal(row)` is what a tick agrees to. When another choice lists something else for the row,
    its tick goes.
  - A measurement finds no fault, so it saves no result and needs no `whole_scope`. The list of
    tools reads its last finished run (`application/tool_states.py`) and says only when that was.
  - `tests/ui/measuring_pages.walk` goes through a page with Tab and names what a screen reader
    can't.
  - `long_lived_build` (`ui/gui_thread_priority.py`) stands around long lists, so that Python's
    garbage collection does not hold the window.
  - `ui/leveling_choices.LevelingChoices` has the method, level and target for any page that levels.
  - `ui/leveling_workbench.py` and `ui/tempo_key_workbench.py` are the first two. Tests use
    `tests/ui/measuring_pages.FakeRuns`.
- 0.9.9: **pages whose results wait in Review**. `ui/review_handoff_card.ReviewHandoffCard` is
  their shared result card (`show_result`, `change_rows`, `open_requested`):
  - `ui/musicbrainz_recheck_page.MusicBrainzRecheckPage`: the check is an `OperationRunJob`, which
    outlives the page. Its numbers come from `library.musicbrainz_recheck.status`
    (`waiting_count`, `changed_fields`, `replaced_recordings`).
    `waiting` of an item says that Review shows it now: "Open N" hands over only those.
    `OperationRunJob.lost_run_id` is the run whose service stopped answering; `attach` finds it.
  - `ui/research_page.ResearchPage` has no run of its own. `IdentificationController` counts the
    tracks off the GUI thread (`set_scope`). The page follows `research_jobs()`, the running one
    first: the controller's job, or one it started elsewhere (the background server's, library
    processing).
  - `ui/research_results.ResearchResults` reads how the tracks stand: the whole list once
    (`refresh`, `set_report`), then only the tracks that finished (`read_finished`,
    `update_tracks`). `ResearchReport` keeps its counts, and a table of more than `LONG_LIST`
    tracks is filled again every `LIST_SECONDS`. Nothing that runs once a second may go through
    the tracks: a list can be a whole library.
  - `application/research_outcomes.py` answers "which tracks can start" (`read_scope`,
    `read_filtered_scope`) and "how does each stand" (`read_report`) in chunks, never track by
    track.
  - A tool that hands over tracks calls `LibraryPage.show_paths_in_review(paths,
    proposals_wait=True)`: tracks Review does not list yet are read again before they are selected.
  - `read_scope` and the run have one rule. Identification refuses a track without a fingerprint, so
    `ready` holds only fingerprinted ones. `tags_only` holds the ones whose audio could not be
    fingerprinted (`has_unavailable_fingerprint_anchor`): deep research works from their tags.
  - `IdentificationWorker` never ends a run because of one track. An error is that track's own
    `failed` outcome (`failed_research_outcome`), and `left_out` tells the page the reason, which
    a record can't hold when no research began. Tests: `tests/ui/test_v099_walk_tools.py`.
  - `ResearchState.WAITING` is a track a running or paused research has not reached. Never show it
    as "couldn't place".
  - Both pages say "all right" only when every track of the choice got an answer. `ResearchScope`
    counts what it leaves out (`gone`, `missing`, `personal`), and apart from them `deleted`: files
    that are no longer there are only named
    ([one rule for files that are gone](scanning-inventory-and-paths.md#files-no-check-opens)).
    `ResearchState.PARTLY` is "nothing
    sure" while a source gave no usable answer. The MusicBrainz check's `library` has
    `unavailable_count` and `unavailable_due_count`, and apart from them `gone_count`. Its
    `gone_since` takes the tracks that were deleted during a check out of what is left open: they
    are not due any more, so no later check could. The numbers go to the step Check through
    `LeftOpen`. Tests: `tests/ui/test_v099_honest_l.py`.
  - Tests: `tests/ui/test_v099l_musicbrainz_check.py`, `tests/ui/test_v099l_research.py`,
    `tests/unit/application/test_v099l_research_outcomes.py`.
- 0.8.37 (part RD2, 6A stage 2) adds: **write actions** (`ToolAction.writes` "write" or
  "remove", `on_checked`: `run_action` returns a `PreviewOutcome`, the page asks its
  `WriteConfirmationSpec` through `confirm`, then `apply_action(service, key, preview, progress)
  -> ApplyOutcome` writes; the menu action is marked with `mark_write_action`, drawn in
  `write-text` or `danger`, after a separator; the page audits again after it when it had
  audited); `apply_kind = "remove"` (the red `kind=remove` Apply button), `apply_text` and
  `undo_text`; `ApplyOutcome.context` (what `undo_spec` names); `row_paths(row)` (a group row's
  files for the track menu); and `ToolRunPage.set_origin(name)` / `ToolsWorkspace.open_tool(...,
  origin=(name, open))` for going back to the original page. The duplicate copies shortcut opens
  **Duplicates**. Its maintenance dialog uses `ui/tool_adapters_duplicates.py` for broken
  album reports and playlist repair previews. An audit whose
  operation cannot stop between files raises `AuditInterrupted` from its progress report and
  returns a cancelled outcome at its own offset, so **Continue** reads the page again.
- `ui/tools_workspace.ToolsWorkspace` holds the list, the check-up's page, the five-step page and the
  tools' own pages. It reads `application/tool_states.read_tool_states` off the GUI thread; an
  audit from Tools is saved with `ToolAuditRepository` (`app_settings` `ui-tool-audits-v1`,
  interface state). `ToolsWiring.open_tool_window` opens a tool's existing window or Library action.
- 0.9.9, the list and the check-up:
  - `ui/tools_list_page.ToolsListPage` is the list; `ListActions` names everything it asks of the
    workspace. `ui/tools_list.py` has its parts.
  - `tools_list.row_facts(key, state)` decides a row's badge, whether the tool needs attention and
    whether it never ran; the filters and `group_badge` use the same answer. It returns no badge
    for a tool without a saved fact.
  - Sync to Plex, the integrity audit and cover facts have a live state beside their saved check. The
    newer of the two is shown: `newer_than_check` on the list, `check_now` on the check-up's page.
  - What may read as "OK" (`tests/ui/test_v099_honest_table.py` asks every tool):
    - `ToolAuditRecord.clear`: nothing found, nothing left open and a check of everything. `unread`,
      `unsolved` and `never` count what is open. `whole` is False for a record that an earlier
      version saved: it says "Check again" when it found nothing.
    - The quick check-up counts saved facts, so `application/unchecked_files.py` counts the files
      without one: `unread` (the scan or the check failed) and `never` (no check looked yet). The
      checks of the sound also open what the scan could not read, so for them such a file is `never`
      until a check looked at it.
    - An update of Sync to Plex is no check of the Library. Only one that failed, and is the newest,
      gives the check-up a finding (`library_checkup_sources._last_plex_sync`).
    - The deep check saves what the tool's page would save: `application/page_check_counts.py` has
      the pages' rules without Qt, and `application/folder_covers.py` compares a folder's covers.
      Change a page's counting there too; `tests/ui/test_v099_honest_checkup.py` compares both.
    - "Nothing needs you", a green group and Home's line need every tool of `covering_tools`, no
      changed file and a library that is not empty (`LibraryCheckup.all_good`,
      `CheckupSummary.clear`).
    - A repair of the tool's own is no "files changed since": `ToolAuditRecord.holds` is the time
      until which the result stands.
  - `row_touches(entry)` says what a tool changes: the page's own declaration (`touches`) first,
    else the table in `tools_list.py`. A new tool without a page needs a line there.
  - `ui/tools_search.py` ranks names before descriptions before other words. A `ToolSearchPhrase` is
    a result of its own that opens the tool with a choice made.
  - The list shows `rolled_back_approvals` only while approvals wait there
    (`ToolsListPage.show_approvals`). `ToolsWorkspace` counts them after each read of the states,
    also a failed one, with the query of the window's notice. When they can't be counted, the tool
    stays in the list.
  - A tool opened from the list while another runs waits: `ToolsWorkspace.pending_tool`; the list
    stays open and names both.
  - The tools opened last are kept in `ui-tools-recent-v1` (`RecentToolsRepository`), only while the
    window writes.
  - `ui/tools_checkup.LibraryCheckup` is the check-up's page. `CheckupJob.start(deep=True)` is the
    deep check a person asked for; `application/deep_check_facts.py` reads its weekly time, its
    last completed run and the check-ups that did not end (`unfinished_checkups`).
  - One deep check at a time: `CheckupJob.start` shows an unfinished one, of this window or of the
    server, instead of starting a second. `follow` does so when Tools reads its states, so Pause and
    Continue are there again after a restart. The ordinary check-up may run beside a paused deep one.
  - `checkup_operations.plan_deep_checkup` counts what the deep check would read, for its question.
    `reading_seconds` gives a time only from a completed run that read enough tracks.
  - `ToolsWorkspace.checks_on_opening(key)` asks the tool's adapter whether opening it starts a
    check: it has `audit` and no scope cards. The words on the button follow from it. A page the
    window opens itself takes the caller's origin for Back (`_open_own_page`).
    With `later=True` (the desktop) the page's widgets are made by `build()` when it opens. What it
    knows (`needs`, `tracks`, `last_checked`, `progress_words()` and the rest) is there before
    that, and the list's panel uses only those.
  - `ToolsCallbacks` gives the page `search_help`, `add_music_folder`, `open_deep_check_setting` and
    `server_writes`; a button whose callback is missing does not show.
  - Tests: `tests/ui/test_v099c_tools_page.py`, `tests/ui/test_v099c_library_checkup.py`,
    `tests/ui/test_v099c_follow_checkup.py`, `tests/unit/test_v099c_tools_search.py`,
    `tests/unit/application/test_v099c_checkup_facts.py`,
    `tests/unit/automation/test_v099c_deep_check_plan.py`.
- Each tool result and saved Library check-up result carries a revision for that save.
  A deep check-up snapshots the tool before counting and checks its revision again under
  the SQLite writer lock. A projection must also yield to an exact audit saved meanwhile.
  A save for an unrelated tool leaves the observed revision intact. Older documents gain
  revisions as their tools are checked again.
- The check-up's `cover_only` count still measures small covers. The inventory read returns
  missing covers and unread tags separately. **Show the N in Library** opens Library's **No cover**
  filter. Conversion badges compare the latest completed operation run with the FLAC preset
  receipt and identify the more recent result.

</details>

<details>
<summary><strong>Analytics: figures, filters and drill-downs</strong></summary>

- **The catalogue** (`application/library_analytics.py`): `METRICS` maps a metric name to a
  `MetricSpec` (title, chart form, unit, source, description, compute function); `TABS` lists
  each tab's metrics in order. A compute function returns a `MetricResult`: `series` (each with an
  optional `drill` and `other` flag), `rows` (`key`, `label`, `values` per series, `drill`,
  `other`, a stat tile's own `unit`, a `detail`), `total` (the whole of a part-to-whole chart),
  `note`, `subtitle` and the card's `drill`. `compute_metrics` runs the named metrics in one read
  transaction (`BEGIN`, then rollback); `compute_tab` a tab's. An empty figure gets a plain note
  (`EMPTY_NOTES`). `LEFT_OUT` lists the figures the stored data cannot answer, with the reason.
- **Sources.** `library` figures are SQL aggregates over the Library's rows (the statistics
  snapshots' scope: `library_statistics.library_filter`) and the filter row; `snapshots` read the
  last snapshot of each local day (`LibraryStatisticsRepository.page` with selected metric paths);
  `journals` count changes by the snapshots' rules (`change_counts(starts=...)`,
  `changes_per_week`, `changes_per_month`; `change_total` counts each change once: `moves` is a
  part of `tags`); `plex` and `providers` read their journals and tables.
- **One read of the tracks.** Each `MetricSpec` names the *parts* it uses
  (`_METRIC_PARTS`); `compute_metrics` gathers the parts of every requested metric and
  `_read_parts` reads them in ONE statement: `analytics_rows` (a CTE of only the needed columns,
  `_PART_COLUMNS`; materialized when more than one branch reads it) and a UNION ALL of branches in
  one row shape (`part`, `k`, `label`, `label2`, `v0`..`v7`). The small-domain keys
  (`_CUBE_KEYS`) share one GROUP BY (at most five keys each; `_cube_parts` takes each key's
  marginal sums and the totals); the album parts share `album_rows`
  (`album_genre_rows_of`/`album_main_genre_from`) and the artist parts `artist_rows` (with the
  decade when `decade_artists` is asked); the rest are a branch each (`_part_select`). A new
  Library figure adds a part (or reuses one) and its compute function reads `ctx.part(name)`.
  `_mapped` sets `PRAGMA mmap_size` for a worker process reading a local database. It ends the
  read transaction and restores the limit on the same connection before returning it to the
  pool. It uses ordinary reads on
  caller-owned connections, including rehearsals. On Linux it checks SQLite's database pathname
  and the process mount table. It uses ordinary reads on SMB, NFS, overlay, FUSE, and when the
  mount type is unknown. [SQLite memory-mapped I/O](https://www.sqlite.org/mmap.html), [Linux mount table](https://www.kernel.org/doc/html/latest/filesystems/proc.html#proc-pid-mountinfo-information-about-mounts)
- **Journals by sequence.** The journals are append-only, so `_boundaries` finds each
  span's first sequence with a binary search over the primary key (one recursive statement per
  journal) and the counts are index-only: commits and move steps from `(event_type, sequence)`
  (`+sequence` keeps SQLite on that index), Undos through the partial Undo index, removals and
  restores from `(transaction_kind, event_type, ...)`. Provider requests use the same search over
  the rowid for each month of their three-month window and are counted by rowid span (their
  `error` text sits before `created_at`).
- **Providers.** One scan of `(provider, status)` counts both the jobs per provider and their
  outcomes. The cache's `(provider)` index counts answers without reading keys or payloads.
  In the same read transaction, the expiry index counts only answers due by the UTC cutoff.
  Subtracting these from the total includes answers with no expiry date in the fresh count.
  A request for freshness alone gets both counts from the expiry index in one scan.
  The upgrade builds both indexes once. On synthetic data with 4 KiB pages they take about
  2.9 MB per 100,000 jobs and 1.9 MB per 100,000 cached answers.
- **Measuring.** `scripts/measure_analytics.py <db>` opens a database read-only (`mode=ro`,
  `query_only`; `--immutable` adds `immutable=1` for a copy), times every metric, tab, Home's
  health and the filter choices with no filter, one folder and one genre (`--tabs-only`: the tabs),
  and prints the plan of every statement over `--plan-threshold`.
  `tests/performance/analytics_scale_library.build_library(path, scale=...)` writes a
  production-shaped database (`PRODUCTION` row counts times `scale`).
- **One expression, both ways** (`db/analytics_expressions.py`). `KEY_EXPRESSIONS` gives each
  per-track dimension its text key (format, bit-rate and length bands, sample rate, channels,
  lossless, decade, year, states, confidence, cover, compilation, first scanned month); genre,
  artist, folder, track and missing-field facets compare their own expressions; album genre,
  artist debut decade and album completeness rank whole albums or artists in a subquery over an
  aliased inventory scoped like the chart (`inventory_scope.scope_expressions`). A chart groups
  by the expression; `facet_expression` compares it with the bar's key, and
  `analytics_slice_expressions` adds that comparison (with the filters) to the Library's inventory
  filter when `InventoryFilter.analytics` is set (`domain/analytics.py`: `AnalyticsFilters`,
  `AnalyticsFacet`, `AnalyticsSlice`). `tests/unit/application/test_v086_library_analytics.py`
  checks every bar of every Library figure against its drill-down under five filter sets
  and checks release, original and added years on a remaster. The album, artist
  and completeness rankings have a second form over precomputed key columns
  (`*_of`) that the one read uses.
- **Genres, spellings and junk**. `genre_of(c, junk_genres)` is a track's
  genre everywhere Analytics reads one (the figures' `genre` column, the Genres filter, the genre,
  album-genre and missing-genre facets, `missing_tags`): trimmed, NULL when empty or a junk genre
  (compared with NOCASE). The junk list comes from the settings (`junk_genres_in(session)`, which
  reads `junk_genres` when the settings have it, else `domain/analytics.DEFAULT_JUNK_GENRES`), and
  a drill-down carries it (`AnalyticsSlice.junk_genres`, set by the desktop from its settings and
  by `analytics.tracks` from the database), so the chart and its tracks agree. Labels: a group
  compared without regard to case is labelled with `most_common_spelling` of its spellings'
  counts (`spelling_key` folds ASCII letters only, as NOCASE does): the `genre` part is read per
  spelling (`genre_tag`) and folded in Python (`_genre_counts`, which also counts the junk
  tracks), Albums by genre relabels its NOCASE groups with the tracks' spellings, the top artists'
  names come from a `top_artists` branch per spelling (`label2` "spelling"), and folders from
  `folder_spelling` (`_folder_groups`).
- **Adding a metric.** Write its compute function (reuse `_keyed` for a per-track dimension, or
  build rows with `library_drill`, `history_drill`, `workspace_drill` or `pipeline_drill`), add a
  `_spec` row to `METRICS`, its parts to `_METRIC_PARTS` (a Library figure) and its name to a tab
  in `TABS`; a new drill-down dimension needs a key
  expression (or a facet branch) in `db/analytics_expressions.py` and its name in
  `domain/analytics.FACET_DIMENSIONS`. The interfaces, the catalog document and the desktop pick it
  up; the agreement test covers it if its unit is `tracks`, `albums`, `artists` or `bytes`.
- **Desktop.** `ui/charts.py` draws a `MetricResult` (`ChartView`, `ChartTable`, `ChartCard`,
  `StatRow`: tiles in balanced columns, all one height, values eliding; `MeterList`; colours from `documentation_rendering.theme_tokens`); `ui/analytics_workspace.py`
  builds a tab's cards on first show, reads with a `TaskRunner` in the desktop application (on the
  GUI thread in tests and embedders: `background`), reads the filter choices on their own after
  the first tab, caches by tab and `AnalyticsFilters.for_library()`, dims the cards while
  reading, shows a banner on failure and emits `drill_requested(drill, filters)`, which
  `LibraryPage.open_analytics_drill` turns into a Library slice, a pipeline filter, a History tab
  or a workspace. `ShellWiring.mark_home_stale` (every completion message) marks Analytics stale
  and `ShellWiring.shutdown` stops its reads. Home's health panel is `ui/home_health.py`, filled
  from `read_home_health` in Home's read.
  A year choice alone leaves Library charts cached. A played range stays out of their
  track queries. A write or a changed track filter invalidates earlier reads, even after
  the user switches back to the same range.
- **Filter choices.** `filter_options` counts folders and finds the year range in one grouping.
  When the tab has already counted genres, it aggregates directly from the inventory without
  materializing track rows.
- **Library quality lines (0.8.59).** `ui/home_quality.py` groups the checks under the charts.
  - Each setter of `HomeHealthPanel` still takes Home's words (`set_paths_line("2 files have
    paths too long to write", checked=True)`). A pure `*_item` function turns them into a
    `QualityItem`: its state, label, count and detail.
  - States: `damaged` and `needs` go to **Needs you**; `ok` and `unknown` go to **All good**;
    `hidden` shows nothing.
  - A `checked` flag says the check ran, so no line means all good. Without it nothing shows,
    as when a check cannot run.
  - `QualityLines` keeps one `QualityRow` and one `QualityChip` per check and reorders them in
    one layout; nothing is read on the GUI thread.
  - **Show N** is remembered across restarts: `HomeWorkspace.quality_details_toggled` reaches
    `ui/home_interface_state.HomeInterfaceStore`, which reads and writes
    `HomeInterfaceStateRepository` (`ui-home-v1`, interface state, not a setting) on a
    `TaskRunner` and hands the read back with `set_quality_details_open`.
- **Configuration and health** (0.8.59) is `ui/home_configuration_panel.py`.
  - `configuration_rows` (`ui/home_configuration.py`) gives each `StatusRow` its `group` and
    `icon`. A need also gets its sentence (`need`), `why`, `due`, `due_note`, `due_at`, Fix
    words (`action`) and `failing`.
  - `ordered_needs` (`ui/home_dashboard.py`) orders the needs: failing first, then by `due_at`.
  - The icons are `ui/home_health_icons.py` and the rules `ui/home_configuration_styles.py`.
  - A need copied from a banner has the destination `banner:<key>`, which
    `ShellWiring._home_destination` runs as the banner's first button; `refresh` rereads Home.

</details>

<details>
<summary><strong>Damaged files list</strong></summary>

- `ui/damaged_sources_panel.py` (`DamagedSourcesPanel`, `DamagedSourceRow`,
  `damaged_source_tooltip`) is the page the filters rail's **Damaged files** opens in
  `reviewQueueTabs`, whose tab bar is hidden since 0.8.58.
- `ReviewQueueController.reload_damaged_sources` runs at the end of `reload_review_queue`.
- `_review_damage_badge` fills the Duration integrity column; `_show_review_damage_banner` the
  Evidence banner `reviewDamagedSourceBanner`.
- `_approve_selected_candidates` skips damaged rows of a multi-row selection (`single` is decided
  before the skip); `_approve_and_apply_selected` stops a multi-row selection that contains one.
- Library's Integrity column uses `SourceDamage.label` for damaged and repairable rows.

</details>

<details>
<summary><strong>Lossless conversion settings</strong></summary>

Settings > Audio and formats > Formats and conversion hosts `ui/lossless_conversion_settings.py`. The Library's **Format
conversion…** button opens Format conversion, whose recipe **WAV and SHN to FLAC** follows these settings and is an operation run
(Pause, Continue after a restart, Cancel). The old Convert to FLAC window, which no menu opened
since 0.8.44, was removed in 0.8.62. Startup recovery in `ui/app.py` includes interrupted
conversions.

</details>

<details>
<summary><strong>Thread lifetime on window destruction</strong></summary>

`ui/thread_lifetime.py` keeps a deleted window from destroying a running `QThread`. `MainWindow`
installs a `DestructionGuard` event filter whose `QEvent.DeferredDelete` handler:

1. asks every `*_cancellation` token to stop;
2. quits the running child threads;
3. waits (`_DESTRUCTION_THREAD_WAIT_MS`, `thread_lifetime.DEFAULT_WAIT_MS` = 5,000 ms in total;
   `QThread.wait` releases the GIL) for every child thread, including one that is finishing (while
   it emits `finished`, `isRunning()` is false and `isFinished()` true, yet `~QThread` waits for
   it);
4. detaches any thread still running (kept in a module set, waited for and deleted on the GUI
   thread when it finishes).

It first calls `MainWindow._shut_down_components` (the same component shutdown as a close: Home's
poll and messages, Tools, Activity, the Assistant, Duplicates, the Albums view, the cover facts
window; once per window), then `_adopt_parentless_objects` (the window's parentless, Python-owned
widgets and models become its children, so Qt deletes them with it), and it parks the worker of
every `TaskRunner` below the window (`findChildren(TaskRunner)`), not only the window's own.

A deleted window's Python wrappers are cyclic garbage, and the collector runs in whichever thread
allocates when its threshold trips: a Qt object that garbage still owned was deleted off the GUI
thread, which crashed the Linux CI in a later test's event processing. Widgets and models are
created with a parent (or given one) even when they belong to no layout.

`tests/ui/test_window_deletion_background_work.py` checks, with the collector off while the window
lives and `gc.DEBUG_SAVEALL` after it is deleted without a close, that no live Qt object owned by
Python is left in its garbage (built, Albums shown, deferred start-up, the Read cover facts tool
open, every workspace visited), and deletes windows during Home's album index read, the Tools
badges' read, the cover facts coverage read and the thumbnail reads.

It must stay an event filter: a Python `event()` override calls the base `event()` with the GIL
held, so the deletion's `~QThread` wait for a finishing thread that needs the GIL never ends.
pytest-qt deletes windows whose close was refused while a job (such as a cover-art lookup) runs;
without the guard the next test aborts (0xC0000409). `tests/ui/test_v0744_window_thread_lifetime.py`
proves both.

</details>

<details>
<summary><strong>Releasing a worker</strong></summary>

A job's worker is a Python-owned `QObject` moved to its `QThread`. It must be deleted there.
`JobDelivery` receives the result on the GUI thread and requests quit after delivery.
`TaskRunner` and Duplicates already identify results by generation and queue quit after the
result. All three use `WorkerLifetime`, a separate receiver owned by the thread object.
Its finish slot runs on the finishing thread and calls the worker's `deleteLater` there.
It reports the original thread to the GUI so an old exit cannot release a newer job.
Even if the window closes early, the finish slot runs. The receiver holds only weak
references to the job, worker and thread.

Before any code on the GUI thread drops its last reference to a worker
(`self._x_worker = None`, `self._task = None`), it must call
`thread_lifetime.release_worker(thread, worker)` (signature `release_worker(thread, *objects,
wait_ms=DEFAULT_WAIT_MS)`): it quits the thread and waits (bounded, the GIL released) until the
finish phase is over, in which a deferred delete left by an event loop that never ran is
processed. Otherwise Shiboken deletes the C++ worker on the GUI thread while the finishing thread
deletes it too (a crash, or a GIL-held hang under load). A thread that does not end in time parks
the worker (`parked_worker_count`) until it does.
`release_threads_before_destruction(..., workers=...)` parks the workers of the threads it
detaches.

`tests/ui/test_v0756_worker_release.py` reproduces the race by delaying the worker thread and
checks with an AST guard that every job in `main_window.py` and the dialogs releases before it
drops.

</details>

<details>
<summary><strong>The retired CreditsDialog family</strong></summary>

Until 0.8.37 `ui/credits_dialog.py` (`CreditsDialog`) was the base of the Credits, Comment
frames, Duplicate copies and Plex artist items windows. The redesign moved all four onto
the five-step tool page (Credits in 0.8.36, the others in 0.8.37 part RD2), and the base
retired with them. Their words are in `ui/duplicate_details.py` and `ui/plex_details.py`; those of
Credits and Copied comments are in `ui/messages_tools_tags.py` since 0.9.9
(`ui/credit_details.py` keeps the words of a refused file). Their adapters are described above.
Library's `duplicateCopiesButton` (`LibraryCallbacks.open_duplicate_copies`) and
`plexArtistsButton` (`LibraryCallbacks.open_plex_artists`) open the page.

Tests: `tests/ui/test_v0757_comment_frames_dialog.py`, `tests/ui/test_v0761_duplicate_copies_dialog.py`,
and `tests/ui/test_v099e_plex_artists.py` drive the page; `tests/ui/test_v099b_earlier_writes.py`
does so for Credits and Copied comments.

</details>

<details>
<summary><strong>Other library dialogs</strong></summary>

Duplicate albums (`ui/album_duplicates_tool.py`) and Plex artist items (`ui/plex_artists_tool.py`)
have the redesigned page.
Folder artwork replaces the table of that page with a sheet of cards (see
[Folder artwork audit, quarantine and journal](artwork.md)). Its pictures are decoded on a worker.
Artist name spellings and Release IDs (Library > More) open their Tools page since 0.8.36
(`tests/ui/test_v0836rd_tool_pages.py`).

</details>

<details>
<summary><strong>Reviewer artwork in the main window</strong></summary>

`ui/main_window.py`: `chooseArtworkFileButton`, `useArtworkUrlButton`,
`_add_reviewer_artwork_file`, `_add_reviewer_artwork_url`, `_adopt_reviewer_artwork`,
`_with_reviewer_artwork` (merged into every discovery result of the same selection;
`_reviewer_artwork_candidates` is cleared by `_invalidate_artwork_selection`),
`_select_reviewer_file_payload`, and the module function
`_require_reviewer_artwork_file_unchanged` in both apply closures. Tests:
`tests/ui/test_v0752_reviewer_artwork_ui.py`.

</details>

<details>
<summary><strong>Desktop playback</strong></summary>

`ui/playback_controller.py` (`DesktopPlaybackController`) runs `play` on a short thread and polls
the engine from a GUI timer.

The samples of the Sound workshop aren't library files, so they have their own methods:
`play_sample`, `move_sample`, `pause_sample` and `sample_state`. They answer at once and in order,
so of three keys pressed quickly the last one is heard. The status bar names the song, not the
sample's file.

</details>

<details>
<summary><strong>Settings rows and search</strong></summary>

- Settings groups: `ui/write_safety_settings.WriteSafetySettingsGroup`,
  `ui/automation_access_settings.py`, `ui/plex_read_retry_settings.PlexReadRetrySettingsGroup`,
  `ui/plex_batch_sync_settings.PlexBatchSyncSettingsGroup`,
  `ui/path_limit_settings.PathLimitSettingsGroup`,
  `ui/duplicate_copies_settings.DuplicateCopiesSettingsGroup`,
  `ui/plex_artist_repair_settings.PlexArtistRepairSettingsGroup`, `ui/throughput_settings.py`.
- `ui/settings_workspace.set_search_terms` gives a control extra Settings search terms; a query
  found as a phrase in an entry's topic, own label or search terms ranks it first.
- Tests: `tests/ui/test_v0755_write_safety_settings.py`, `tests/ui/test_v0765_settings.py`,
  `tests/ui/test_v0794a_settings.py`.

</details>

<details>
<summary><strong>The Settings workspace: groups, starting profiles and the save bar</strong></summary>

- **One table.** `ui/settings_layout.SETTINGS_SPLIT` has a line per setting: key, section, `E` or
  `A` under its `[group]`. `SETTINGS_GROUPS` names the groups and their sections in order.
  `@<objectName>` (or `@<tab>:<label>`) lines place rows without a setting; any other such row
  follows the setting row above it in the form that built it. `placement()` falls back to the
  former tab's group, folded (`assistant_*` keys: AI providers > Assistant), so a
  setting without a line still shows; `tests/unit/test_settings_layout.py` fails until it has one.
  `split_review_markdown()` renders the settings review document (a table per group, then the
  starting profiles).
- **Moving rows.** The `SettingsTabFactories` still build one `QFormLayout` per former tab.
  `ui/settings_rehome.collect_rows` reads every row and the settings its controls hold (by
  `SETTINGS_REFERENCE` control names), `arrange` places them, and `take_row` moves the label and
  field into a section form of the group page (`<group><Section>Settings`, folded:
  `<group><Section>AdvancedSettings`, the fold `<group>AdvancedSettings` under the
  `<group>AdvancedToggle` button). The emptied forms stay as hidden children of the workspace, so
  an object a builder parented to its form lives as long as the window. `SettingReference.group`
  and `setting_details.render.location` name the group ("Settings → Albums and releases → Album choice → Advanced → Duet"); documentation links (`SettingsLink`) keep their former tab key and display the
  group of their control (`documentation_model.register_control_groups`).
- **First open.** `SettingsWorkspace` attaches the category heading before it builds editors.
  The visible category builds one deferred editor source or a short batch of rows per GUI turn.
  Each form is built in its section card. Switching categories suspends construction until that
  category is shown again. Explicit control lookups finish the target group before focusing a
  row. The existing Advanced informationals follow in their own turns.
- **Unsaved changes.** `SettingsForm.settings_from_controls` builds the validated `UserSettings`
  the controls show (Save uses it too; `SettingsInputError` carries the refused field).
  `ui/settings_tracking.SettingsChangeTracker` connects every control of the group forms to a
  150 ms single-shot timer; `refresh()` compares that candidate with the saved settings
  (`PendingChange`, each value written by its control, `settings_marks.value_text`) and with the
  chosen profile, and hands both to `SettingsWorkspace.show_pending` / `show_profile_state`.
  `MainWindow.closeEvent` calls `shutdown()`. Discard and Change profile set the controls with
  `_set_settings_controls`.
- **Leaving.** `NavigationController.on_workspace_changed` asks through `_settings_leave_blocked` (a
  window-modal `QMessageBox` opened with `open()`, answered later; the rail stays on Settings
  meanwhile); a spontaneous close asks with `exec()` (`_confirm_close_with_unsaved_settings`). Safe
  Mode never asks.
- **Profiles.** `application/settings_presets.SETTINGS_PRESETS` (values that differ from the
  defaults), `PROFILE_FIELDS` (portable settings minus credentials, `online_lookup_enabled`,
  `PERSONAL_FIELDS` and the workspace's two settings), `apply_preset` (all profile settings, or
  the given ones for Reset), `changed_from_profile` and `presets_report` (`settings.presets`).
- Tests: `tests/ui/test_v08xs_settings_workspace.py`, `tests/unit/test_settings_layout.py`,
  `tests/unit/application/test_settings_presets.py`,
  `tests/unit/automation/test_v08xs_settings_interfaces.py`.

</details>

<details>
<summary><strong>Deferred startup work</strong></summary>

- The startup screen reads its three choices from `startup-screen.json` before opening
  SQLite. `UserSettingsRepository.save` advances `startup-screen-sequence-v1` in
  `app_settings` in the same transaction as the settings. Only a committed save can
  publish its hint. Each writer holds `startup-screen.lock` while comparing and replacing
  the file. It checks the active database's sequence and choices in one read. The timestamp
  is diagnostic. A repeated sequence cannot displace a newer choice.
- After a restore, the startup worker reconciles the file with the active database even
  when the sequence went back or the backup predates numbered saves. The first settings
  save assigns number one. A malformed counter prevents publication without preventing a
  settings save. If the hint is busy, retries are bounded.
- `MainWindow(defer_startup_work=True)` (only `ui/app.py` passes it; tests keep the synchronous
  start) moves startup reads off the GUI thread:
  - `_reload_review_queue_in_background` (at start, on a visit to Review, and after a save that
    changes `REVIEW_QUEUE_SETTINGS`);
  - `_restore_restart_safe_undo_in_background` (`_load_restart_safe_undo` on a worker; a receipt
    recorded meanwhile wins, by identity against `_undo_restore_baseline`);
  - the cache statistics (`_cache_status_runner`);
  - `inspect_transaction_recovery_in_background` (`ui/app.py` calls it where it formerly inspected
    synchronously before showing the window).
- Each runs on a `ui.service_task.TaskRunner`; results land on the GUI thread; a superseded Review
  load is ignored by `_review_queue_generation`. `_release_background_threads` parks the runners'
  workers too (`TaskRunner.worker`), and `_background_task_cancellation` stops a recovery-folder
  walk at its next folder.
- `InventoryTableModel.batched_reloads` reads the Library's first page once while the window is
  built (`first_read_batched=True`: the model's constructor does not read it as well).
- Building a page reads nothing on the GUI thread: a table's remembered sort order
  (`PersistentTableBehavior(server_sort=...)` calls it from its constructor) goes through the
  owner's background read. Activity's journal (`HistoryController._reload_part`: a sort or a page
  of decisions is a background read of that table; `_HistoryLoad.requests` drops the rows of a read
  that a newer request of the same table superseded, and `stamps` are taken when a table is asked
  for, so a render on the GUI thread since keeps its rows), the recent jobs table
  (`JobSurfaceController.refresh_job_drawer` waits for `_when_constructed`). Tests and embedders
  keep the synchronous reads.
- The rejected-key banner's check (`WindowBanners.check_provider_credentials`) reads on a
  `TaskRunner` and shows its banners on the GUI thread.
- The restart-safe Undo and History's filename Undo state read each journal newest first, a page at
  a time, stopping at the answer (`HomeOverviewRepository.undoable_sequence`, the walk of
  `undo_eligibility.newest_undoable_sequence` with its `consuming_undo_elsewhere` check), not five
  columns of every event; the walk yields the interpreter lock between pages
  (`tests/unit/db/test_v0833b_journal_walk.py`).
- `ui/app.launch_app` sets `sys.setswitchinterval(GUI_SWITCH_INTERVAL_SECONDS)` (1 ms) and asks
  Windows for a 1 ms timer resolution for its process (`request_fine_timer`, `timeBeginPeriod`;
  given back at close): the GUI thread takes the interpreter lock again after each call into Qt,
  and a waiting thread's timed wait is rounded to the timer tick (about 15.6 ms), so with Python's
  5 ms default each hand-over cost a tick while a background thread ran Python (150 rows built
  beside two busy threads: 72 s; now 7 s). An interval under 1 ms made the hand-over immediate
  but slowed a long Python loop on the GUI thread 80-fold, so it is not used. The recovery folder
  walk (`recovery_capacity._walk`) yields between folders, and the Safety measurement's walk joins
  the single-flight walk of its root.
- 0.8.34 (part SB), background work off the interpreter lock:
  - `application/gui_yield`: `ui/gui_thread_priority.track_gui_activity` (called by
    `launch_app`) marks the GUI thread busy from `QAbstractEventDispatcher.awake` until
    `aboutToBlock`; `pause_for_gui()`, asked between rows, waits while it is busy (after each
    3 ms slice, on an event set when the GUI thread goes idle, at most 25 ms at a time; never on
    the GUI thread, never outside the desktop).
    `time.sleep(0)` did not hand the lock over (the worker took it back first). Callers: the
    whole Review queue read (`IdentificationReviewRepository._list_queue`, loaded in
    partitions of `_QUEUE_PARTITION_ROWS` with `yield_per`), the Review index
    (`build_review_queue_index`'s `yield_gil`, now per row), the recovery walk, the credits and
    comment-frame journal reads (`credits_audit.load_write_journal`, `extend_write_journal`) and
    the restart-safe Undo walk. `imports_pause_for_gui()` pauses a background import before each
    module (a meta path entry that finds nothing). Measured with a paint of 2,800 calls into
    Python (11 ms alone): 62 ms beside the index build with `sleep(0)`, 15 ms with the pauses;
    28 ms (p90 70, max 205) beside the queue read, 18 ms (p90 25) with them.
  - 0.8.68, a visit's read behind the page: `pause_for_gui` works a slice before its first pause,
    so a read that the opening of a page starts began while the window drew that page.
    `wait_for_drawing()`, called first on the worker, waits until the window is idle, at most
    `MAX_DRAWING_SECONDS` (0.25 s). `HistoryController` uses it for Activity's journal, which is
    usually folded away, and calls `pause_for_gui` before each of its parts. Use it only for a
    read that the page itself doesn't wait for. The journal's tables keep the rows they show
    when a read finds the same ones (`HistoryController._fill_table` compares what the rows are
    built from, with Windows' time zone and time format).
- 0.8.69, Activity's rows follow changes made elsewhere (`ActivityController.look`): the
  automation server writes to the same database for an AI app or a script. Each visit, and every
  `LOOK_SECONDS` (5 s, or 20 times as long as the last read of the rows took) while the page is
  open, a worker asks `application/activity_changes.newest_numbers`: the newest `sequence` of
  every journal and a short question for each other table behind the rows, 2 ms at 57,000 and at
  300,000 songs. `still_waiting` asks about the approvals the page shows as waiting. Only a
  different answer reads the rows again, and rows that come back the same are not built again.
  New rows are put into the list in place (`ActivityWorkspace._update_rows`): the others keep
  their widgets, the keyboard focus and their place on the screen, and open rows stay open with
  their details read again. From the ninth new row on the list is built anew a few rows at a time,
  as on a visit; the first row in view and the keyboard focus come back as soon as their rows
  are built (`_hold_view`), never by building the rest at once. Nothing is replaced under an open menu or question. A new table behind the rows must be a journal with a running `sequence` or be listed
  in `OTHER_TABLES` (`tests/unit/application/test_v0869_activity_changes.py` asks SQLite which
  tables are read). The look runs on a `TaskRunner(asked=False)`, so it doesn't count as the
  user's activity (`gui_yield.desktop_quiet_for`), which Review's maintenance waits for.
  - 0.8.35 (part QB), the Tools audits: every loop of the artist-name model
    (`application/artist_names`: the library, research and alias reads, `build_model`, the
    summary), the release-ID write index and written files (`release_id_audit`), the comment
    frames' reads (`stale_frames_audit`), `batch_reads.ordered_reads` (each lane, before each
    item) and the credits journal's remaining loops calls `pause_for_gui`.
    `sql_functions_pause()` (a context; `pausing_sql_reads` decorates a read-only reader) makes
    `mp3_cleaner_document` pause too, on that thread only: a statement that decodes every row of
    a journal calls back into Python per row with no loop of ours around it. Writes never pause
    inside it. `sort_pausing(items, key)` computes a sort's keys with a pause each, then sorts
    by them (stable). `ui/gui_thread_priority.long_lived_build()` pauses automatic full garbage
    collections while preparing large results on the desktop, then collects the young generations.
    The desktop freezes its start-up objects once. Across the desktop event loop, it defers
    automatic full collections and lets an idle timer collect the oldest generation once input
    and large builds have been quiet for five seconds. Later allocations stay eligible for
    collection when their results are replaced.
    Large Review queues keep proposal fields and table cells in tuples of values that Python can
    exclude from cyclic collection. The index looks up flags by row position. Review creates
    proposal records for the rows an operation uses, including after a change to a loaded row.
  - The desktop walks recovery folders in a child process
    (`walk_recovery_folders_in_child_process`, the hidden CLI command `recovery-walk-worker`,
    which runs `walk_here` and answers one line of JSON; a cancel kills the child; the child ends
    itself when its input pipe closes, so it never outlives the desktop; a child that cannot
    start or answer is replaced by the walk in process). `measure_recovery_usage` waits for
    a walk of the same root already in flight. The worker returns `_UsageStopped` only for
    `RecoveryUsageCancelled` with a stop reason. A concurrent read error still makes the
    figures unavailable regardless of its wording. `BackupControls._backup_usage_needs_walk`: a
    Settings visit keeps a measurement while the journal mark is unchanged and its walk ended less
    than `recovery_usage_refresh_minutes` ago; `_warm_through_usage_measurement`: a Review visit's
    warm-up joins Settings' measurement instead of a second walk.
  - Desktop startup loads the automation service in the window-creation step, before the
    main window appears. The installer compiles the staged app package on install and update.
    For a source launch without cached bytecode, startup absorbs the cost of compiling the
    service before the window takes input.
  - The Library Tracks table fills its viewport using the current palette. The opaque
    viewport lets Qt copy retained rows in the backing store and paint the exposed strip
    during pixel scrolling.
- 0.8.34 (part SB), page builds within a frame:
  - Tools (`ToolsWorkspace`) builds its groups' headings after its first frame, a group's rows
    when it unfolds (0.9.9), the check-up's page when it opens and its five-step page on first
    use (`run_page` property); `rows`, `groups` and `complete()` (called by
    `LazyPages.build_all`) build what is missing;
    `widgets_built` hands later widgets to `LazyPages.finish` and the track menus.
  - Analytics places a tab's cards once (`ChartGrid.add(relayout=False)` then `relayout()`).
  - Activity places its rows in blocks of `BLOCK_ROWS` and each `ActivityRow` has a fixed height
    fitted to its width (`hasHeightForWidth` False; refitted on a width change or its own layout
    request): a layout pass no longer measures every row's wrapped labels (with 1,000 rows each
    render turn took 150-300 ms).
  - `WrappingCheckBox` keeps its measurements per width until its text, font or style changes;
    `WrappingRowLayout` keeps its heights per width until it is invalidated (the workspace stack
    asks every page, shown or not, for its sizes).
  - Tests: `tests/ui/test_v0834b_background_light.py`,
    `tests/unit/application/test_v0834b_recovery_walk_process.py`.
- Rationale: on a large database the synchronous startup reads delayed the first window by
  minutes, and a settings save froze it.
- Tests: `tests/ui/test_v0774_background_startup.py`, `tests/ui/test_v0833b_responsive_shell.py`.

</details>

<details>
<summary><strong>Review queue loads</strong></summary>

- `_reload_review_queue` is one `list_full_queue` read plus `_show_review_queue`.
  `_review_item_flags` caches each row's (metadata changes, path change) for the row builder and
  `_refresh_summary`, stamped by `_review_flag_inputs` (the `REVIEW_ROW_SETTINGS` values) and the
  roots; a background load computes them on the worker (`_ReviewQueueLoad`).
  `_apply_review_filter` filters the loaded items without a read.
- On a large library's first load, Review can show a small sample from an indexed inventory
  range while the full queue is read. The sample is available for browsing. Counts and Review
  decisions wait for the complete result. A generation check discards an outdated sample.
- Opening Review during the startup read or its background draw uses that pending result.
  The first-visit keyboard hint is saved before an opening read if none has started yet,
  or after the refresh when Review is already loading. Closing the window saves a pending
  hint too. Its settings commit stays out of the opening freshness check.
- While the database stays unchanged, a background refresh can reuse the published queue and
  index. A separate read-only SQLite connection observes commits across the window's pooled
  readers. Local writes bypass reuse and still use the known changed paths for the first refresh.
- The queue selects only the fields it projects. Fingerprint payloads and Why dossiers remain
  available through the selection's separate read. When rows must be read again, equal immutable
  proposals and their index data can be reused. Publishing releases the previous draw's comparison
  data. Cold index builds distribute the complete drawing and path projection for fresh rows
  in bounded worker-process batches. The controller assembles the returned values in queue order.
- Covering indexes for the candidate rank and evidence-kind lookups avoid loading unrelated
  candidate fields and evidence records during selection. The upgrade builds both indexes once.

</details>

<details>
<summary><strong>What a settings save refreshes</strong></summary>

- `_persist_and_activate_settings` refreshes only what a change needs: the style sheet only for
  `theme`/`font_size` (`ui/appearance.py` resolves Follow Windows, and `WindowsThemeFollower`
  re-applies it when Windows changes between light and dark; both through
  `apply_window_appearance`, 0.8.35: the keyed sheet's keys, restyled a turn at a time),
  `_apply_display_scale` only for
  `font_size`/`table_row_height_mode`, a Review read only for
  `REVIEW_QUEUE_SETTINGS` (what `IdentificationReviewRepository.__init__` reads), a redraw for
  `REVIEW_ROW_SETTINGS` (what `_review_item_has_path_change` and the duration column read). A new
  setting that changes what Review shows belongs in one of the two sets.
- It also calls `apply_reduced_motion`, reschedules the update checks on a changed
  `github_credential_ref`, and logs `settings_saved` with the changed field names.

</details>

<details>
<summary><strong>Settings validation highlights</strong></summary>

- `providers.credentials.github_reference_problem` / `looks_like_github_token` are the one rule of
  `UserSettings._validate_github_reference` and Store Token….
- `SettingsForm._refuse_settings_save` maps a `ValidationError`'s fields (`_settings_problems`; input
  values are never included) through `_settings_field_widgets` (plus a group's `field_widgets()`)
  to `settings_workspace.mark_invalid` / `clear_invalid` and `SettingsWorkspace.reveal`.
- Tests: `tests/ui/test_v0774_settings_highlight.py`.

</details>

<details>
<summary><strong>Update checks in the desktop</strong></summary>

- `ui/update_checks.py`: `UpdateCheckSettingsGroup` (the update-check rows of the former `appearance_diagnostics` form, before the
  maintenance group; rows *GitHub token* (`githubCredentialRefEdit`, `storeGithubTokenButton`,
  `removeGithubTokenButton`) and *GitHub token status* (`githubTokenStatusLabel`); its `values()`
  include `github_credential_ref`) and `DesktopUpdateScheduler` (`QTimer` + `TaskRunner`; the check
  and its record run on the worker thread; `completed` / `check_failed` / `deferred` signals;
  `shutdown` cancels and releases the thread through `thread_lifetime`; plans with
  `authenticated=`).
- `MainWindow(update_state_path=, update_checker_factory=)`: only a window given the state path
  schedules (`ui/app.py` passes it). `_update_checker` passes the token source;
  `_run_manual_update_check` records explicit checks and returns `ManualCheckFailure(cause)` for an
  `UpdateCheckError`; `_on_scheduled_update_failed` shows `failure_cause`; `_show_update_result`
  and the `updateNoticeButton` in the activity strip show results. Class constants
  `_UPDATE_CHECK_STARTUP_DELAY_MS` (10 s) and `_UPDATE_CHECK_BUSY_RETRY_MS` (5 min);
  `_update_check_cancellation` is asked by `_release_background_threads`.
- `providers/credentials.delete_keyring_secret` backs the Remove button.
- Tests: `tests/ui/test_v0772a_desktop_update_checks.py`,
  `tests/ui/test_v0772c_desktop_github_token.py`.

</details>

<details>
<summary><strong>Setting info buttons</strong></summary>

- `ui/setting_info.py` `install_setting_info(page, tab, open_details)` finds each reference's
  control by object name and walks up to its `QFormLayout` row. Settings categories use
  `SettingsRowLabel` to lay out the title, info button, profile mark, summary and badges. It is
  made with the row's first info button or profile mark, not at startup.
- 0.8.61: `install_row_captions` (`RowCaptions`) adds a row's description, choice bullets and
  chips, and greys a dependent's name while its editor is disabled, with or without a button.
  `row_has_info_button` gives a row its button unless every setting on it is
  `SettingDetails.row_only`; such a row shows `default_chip_text` as a chip (kind `default`). The
  button's tooltip is "More about *setting*" and its What's This is made when asked. Its height follows the
  column width and font. Header rows reserve room in the label margin for the
  info button.
- Object name `<control>InfoButton` (`info_button_name`), properties `settingInfo` (theme rule,
  skipped by `decorate_action_buttons`) and `settingFields`.
- Columns (0.8.58): `ui/settings_columns.py` and `align_label_column` give a group's forms one
  names column and cap each control's width. By default (0.8.59) the column is as wide as the
  group's widest name or description line (`natural_label_width`, `SettingsRowLabel.natural_width`,
  the profile mark left out) plus `FIT_GAP` (`fitted_share`), within the upper share bound and
  what leaves the controls `control_minimum` (the lower bound is for a dragged divider only). Once the user drags a `ColumnDivider` (one per form, made
  with the form's info buttons) its share is remembered as `ui-settings-columns-v1`; Reset column
  widths stores None, the fitted default. The group's first divider is `install_setting_info`'s `lead`: it takes the
  focus just before the first info button.
- Groups (0.8.60, `ui/settings_subgroups.py`): each section form is a `PanelForm` (one
  `QFormLayout`, as before). A `SubgroupHeading` spanning row starts each sub-group
  (`settings_layout.SUBGROUPS_TABLE`); the form paints each sub-group's panel, the hairlines
  between rows and the connectors of dependents (`settings_row_label.paint_branches`, in the names
  column) from the rows' geometry, measured once per layout pass (`_PanelFormLayout.setGeometry`).
  `GateBinder` greys rows that wait for a setting (`settings_row_traits.GATED_BY`,
  `SUBGROUP_GATES`): `settingsGateUnmet` on the row's texts, `settingsGreyed` and an accessible
  reason on its control; a `DEPENDENT_SETTINGS` editor stays disabled by its form. A dependent's
  indent is its label's left margin (`set_branch_depth`), so the fitted names column counts it.
  `GroupHeader` and `StatusStrip` (at most four `StatusTile` links, in the Tab order after the
  header) open each group page. Painted colours come from `settings_marks.theme_tokens_for`.
- `take_row` deletes the layout items `QFormLayout.takeRow` gives back (never their widgets;
  PySide does not own them): a live old item stays the item the widget invalidates, and the form
  the row moves to keeps a stale height.
- Tab order: each button follows the last Tab-focusable widget of the rows above it
  (`previous_focus`: the previous tab's `last_tab_target`), found with `findChildren`. Never walk
  the focus chain (`previousInFocusChain`) there: PySide then keeps wrappers of Qt-internal widgets
  alive after Qt deletes them, and a later window's widget at a reused address is found as the
  wrong type (symptom: a later test's window loses a tab's labels).
- `describe_control` gives each control What's This help, the summary as a tooltip when it had
  none, and `settingsSearchDetails` (plain text), which `_build_search_entries` keeps as
  `details_text`: a query matched only there ranks after title/keyword matches and its result
  tooltip starts "Found in the setting's details."
- `SettingsWorkspace.show_setting_details` opens `SettingInspector` and moves the existing
  editor into its scroll area for the lifetime of the inspector. The explanation retains its
  keyboard scrolling. Both the inspector and the standalone `SettingDetailsDialog` use
  `SettingScriptNameButton` to copy a setting's automation name on request.
- Documentation blocks: `DocCollapsible` (`documentation_rendering.CollapsibleWidget`, a Show/Hide
  button whose `RichLabel`s are built on first expansion, because laying out every text at
  start-up cost seconds per workspace); `DocumentationWorkspace.open_section` expands the group
  that follows an opened anchor.
- A group holds paragraphs, lists, tables, callouts and code blocks (`CollapsibleBlock`, built by
  `collapsible_block_widget`, estimated by `collapsible_block_lines`), and `style="card"` makes it
  a framed row (`_card_frame`: a `QToolButton` chevron as `toggle`, `title_label`,
  `summary_label`; a click on `_DisclosureHeader` toggles).
- `DocCode` renders as `CodeBlockWidget` (`copy_button`, `text_view`: `CodeText`, a read-only
  `QTextEdit` that wraps at a word boundary or anywhere and reports `heightForWidth` from a
  measuring `QTextDocument`; its wheel events go to the guide's scroll area).
- `render_rich_text` paints `<code tone="read|write|review">` chips (`CODE_TONE_TOKENS`) and puts
  break marks after the dots, slashes and underscores of a code word longer than
  `BREAKABLE_LENGTH`; a `RichLabel` holding them copies its selection without them.
- A section frame that holds a diagram, a code block or cards has a Preferred vertical policy
  (`_section_policy`: Maximum held a section to its size hint, its height at its widest child's
  width, and squeezed its blocks in a narrower column); the others keep Maximum, under which Help
  opens Settings in detail with one scroll-range change.
- Help search ranks a topic first when the query is one of its `SEARCH_KEYWORDS` or whole words
  of its title. Tests: `tests/unit/test_ai_examples_contract.py`,
  `tests/ui/test_v0828x_ai_examples.py`.
- Tests: `tests/ui/test_v0771b_setting_info.py`.

</details>

<details>
<summary><strong>Settings groups by module</strong></summary>

- `ui/logic_settings.py`: `DiscogsSingleSearchSettingsGroup`, `StoreGraphicSettingsGroup`,
  `FullAutoSettleSettingsGroup`, `PlexSplitMergeSettingsGroup`; `SETTING_DETAILS` holds each
  setting's verbose informational, used as the tooltip.
- `ui/reviewer_decision_settings.py` (reviewer decisions), `ui/cover_followup_settings.py`
  (`FullAutoCoverSettingsGroup`, `ArtworkSinglesSettingsGroup`, `PlexPosterRecheckSettingsGroup`),
  `ui/provider_rate_settings.py` (provider rates), `ui/album_choice_settings.py` (album-choice
  rules), `ui/update_checks.py` (update checks), `ui/v0800_settings.py`, `ui/v0801_settings.py`.
- Tests: `tests/ui/test_v0770_settings.py`, `tests/ui/test_v0771a_settings.py`,
  `tests/ui/test_v0800_settings.py`, `tests/ui/test_v0801_settings.py`;
  `tests/unit/automation/test_v0771_logic_settings.py` (UAT sandbox: store graphics, a settings
  document saved with the retired field, stale/pending routes, settling, Plex splits),
  `tests/unit/automation/test_v0771_logic_settings_interfaces.py`,
  `tests/unit/automation/test_v0800_settings_interfaces.py`,
  `tests/unit/automation/test_v0801_settings_interfaces.py`.

</details>

<details>
<summary><strong>Reviewer decisions in Review</strong></summary>

- `ui/reviewer_decisions.py`. `ReviewerDecisionPanel` (object `reviewerDecisionPanel`) is added to
  the Review inspector after `candidatePickerRow` by `_build_review_page`; its menu
  (`reviewerDecisionMenu`, actions `record<Kind>DecisionAction`) is also a submenu of Review's More.
- The window hands it `_review_decision_paths` (refresh), `_review_decision_selection`
  (`DecisionSelection`: each row's `DecisionTrack` with its current values and its selected (one
  row) or top (several rows) candidate as `decision_candidate`, the checked Keep current locks and
  the gallery's `_review_cover_prefill`) and `_review_decision_blocker` (background processing, as
  Approve Values).
- `_refresh_reviewer_decision_panel` runs at the end of `_on_review_selection_changed` and
  `_clear_review_selection` (queue reloads restore the selection with signals blocked, then call
  those). Single-track recording calls `record_reviewer_decision`. For several tracks, the
  panel snapshots the proposed values and active approval identities, then uses one
  `review.decisions.batch.preview` and one confirmed `review.decisions.batch.record` on its
  captured writer. The service rechecks that scope and commits the decisions and candidate
  approvals in one SQLite transaction. `decisions_changed` reloads the inventory and the queue.
- `ReviewerDecisionsView` (`reviewDecisionsPanel`) is the `reviewQueueTabs` page the rail's **Your
  decisions** opens; it loads on first show (`_on_review_queue_tab_changed`), pages `list_reviewer_decisions` by `STATUS_FILTERS`
  segments (stale first), and runs `revoke_reviewer_decision` / `reconcile_reviewer_decisions`;
  `open_track_requested` goes to `_open_decision_track` (Proposals, else
  `_show_path_in_library`).
- Dialogs: `RecordDecisionDialog` (the kind's effect, the tracks and the skipped ones, a
  `CoverSourcePicker` for a cover, the required note), `ValuesDecisionDialog` (an
  `ApproveValuesDialog` subclass), `RevokeDecisionDialog`.
- Tests: `tests/ui/test_v0771c_reviewer_decisions_ui.py` (every kind from Review, refusals, stale
  display, list filters, revoke, reconcile, Open track, former paths, accessibility).

</details>

<details>
<summary><strong>Write a cover</strong></summary>

- `ui/write_cover_page.py` is the adapter. The check reads current thumbnails and prefilled
  decisions on a worker. `found_in` counts albums, because each album gets one cover.
- `ui/write_cover_cards.py` (0.9.9) shows one `AlbumCard` for each album in the place of the
  table. The table stays the owner of ticks and selection and is hidden. 25 cards are built at a
  time (`CARDS_AT_ONCE`).
- `CoverSources` holds the four places a cover comes from, inside the card. One card has them
  open; the others keep what they found. **Stop** uses `TaskRunner.leave_read()`, so a late answer
  is dropped. A source that this window can't use stays visible and says why.
- `CoverSourcePicker` is shared with Reviewer decisions. `compact=True` gives it the form of the
  card: no source list, the found covers first, and the search fields folded.
- Apply plans each album with `preview_cover_only` for the ticked tracks. The page confirms all
  albums together and passes their exact confirmation IDs to `execute_cover_only_batch`. Pause,
  Continue and Cancel work between albums while the originating service holds the plans. Undo uses
  `undo_artwork` for the receipts. `recheck` then reads the written tracks again; an Undo also
  drops the album's chosen cover.
- **Tracks** in Scope (`whole_album`, for a single track) is a filter, not an option: another
  choice puts the results out of date. The boxes below the cards go through `adjust_rows`.
- Tools, Library, Review, Albums and Assistant call
  `reviewer_decisions_controller.open_cover_tool`. For writes,
  `cover_only_write_blocker` checks Safe Mode and background work. Albums records written track
  IDs to update its Applied badges.
- Tests: `tests/ui/test_v099j_write_cover.py` (cards, counts, sources, Stop, keyboard, read-only
  window) and `tests/ui/test_v0771c_cover_only_dialog.py` (real files, confirmation and Undo).

</details>

<details>
<summary><strong>TaskRunner</strong></summary>

- `ui/service_task.py`: `TaskRunner.start(phase, work)` runs `work(progress)` on a `QThread`;
  `succeeded` and `failed` are emitted after `thread_lifetime.release_worker`; `discard()` drops a
  running call's outcome; `worker` exposes the worker for `_release_background_threads`.

</details>

<details>
<summary><strong>Reduced motion</strong></summary>

- `ui/motion.py`: `apply_reduced_motion(reduced)` installs or removes one module-level
  `ReducedMotionFilter` on the application (never looked up among the application's children,
  which would wrap Qt-internal objects) and switches the `UI_EFFECTS`, restoring the values Qt
  first had. `MainWindow.__init__` and `_persist_and_activate_settings` call it;
  `motion_status_text` fills `reducedMotionAvailabilityLabel`.

</details>

<details>
<summary><strong>Diagnostics events</strong></summary>

- `logging.py`: `diagnostic_event(event, **fields)` writes through structlog only when
  `diagnostics_active()` (a `RotatingFileHandler` on the `beatneat` logger; `ui/app.py`
  configures `beatneat.jsonl` in the log folder only with `diagnostics_enabled`, rotating at
  `diagnostics_file_kib` KiB). The Settings preview and `settings.log_preview` reuse the
  bounded `tray_logs.read_logs` reader. `ui/app.py`
  logs `desktop_started` / `desktop_closed`; `_record_workflow_activity` logs
  `workflow_activity` (and `workflow_activity_not_recorded`); `_persist_and_activate_settings`
  logs `settings_saved` with the changed field names.

</details>

<details>
<summary><strong>The responsiveness monitor</strong></summary>

- `ui/responsiveness_monitor.ResponsivenessMonitor(log_dir, threshold_ms=...)`: a `QTimer` on the
  GUI thread notes the time every `HEARTBEAT_MS` (20 ms); a daemon thread looks every `SAMPLE_MS`
  and, while the heartbeat is later than the threshold, samples the GUI thread's stack and the
  other threads' tops (`sys._current_frames`, `code_location`: code locations only). When the stall
  ends it appends a `gui_stall` line (`started_at`, `duration_ms`, `threshold_ms`, `samples`,
  `gui_stacks`, `other_threads`) to `responsiveness.jsonl` in the log folder, rotated at
  `MAX_LOG_BYTES` (2 MiB, one older file). A write that fails is dropped.
- `MainWindow.apply_responsiveness_monitor` starts, stops or re-tunes it from
  `responsiveness_monitor_enabled` / `responsiveness_monitor_threshold_ms` (both machine-local)
  at the end of the window's construction and after a save that changes either; only a window
  with `defer_startup_work` and a diagnostics log path (the desktop application) watches.
  `_shut_down_components` stops it. Settings rows: `ui/responsiveness_settings.py`.
- Tests: `tests/ui/test_v0833b_responsive_shell.py`.

</details>

<details>
<summary><strong>Parallel work: worker processes and read lanes (0.8.35)</strong></summary>

The CLI's desktop commands and `ui.app.launch_app` return quietly in a multiprocessing child.
The guard also covers spawn replay, when Python imports the main script before it exposes the
parent process. Once the worker initializer runs, both process pools wait on their parent's OS
sentinel from a daemon thread so the worker exits if its parent is killed.

- `application/parallel_work.py` is the shared layer. `ordered_map(function, items, processes=N)`
  works per-item Python in the shared `WorkerPool` (`SHARED_POOL`: spawned processes, created on
  first use, kept between operations, below-normal priority through `SetPriorityClass` or `nice`)
  and yields the results in the items' order; an item's exception is raised in its turn. Items go
  in chunks (`chunk_size_for`: about four per worker, at most `MAX_CHUNK`); at most `window`
  chunks are in flight (two per worker by default; work that reads the network share passes
  `window=processes` so no more than that many files are read at once). With one process, fewer
  than `MINIMUM_ITEMS` items or a pool that cannot start, the caller does the work.
- The process limit is a ceiling. The shared, whole-read, genre, browser Review and mood
  pools start processes on demand. Each pool retires after five minutes with no callers and
  no outstanding futures. The timer checks the deadline under the same lock as acquisition,
  then joins the idle processes on its own thread. A new request can start a fresh pool.
  A late result from an earlier pool cannot release a caller in its replacement.
- If a worker exits unexpectedly during submission or delivery, `ordered_map` retires the
  broken pool. It keeps completed chunks, including results waiting for an earlier chunk, and
  retries only unfinished work in a fresh pool once per call. A stop ends the read and a closed
  pool stays closed. If a second worker exits, one private worker takes the pending chunks
  in order. If that worker dies, a new worker tries the two halves of the lost chunk in order,
  splitting again only on failure. New work can use the pool again once the window drains.
  `on_worker_loss` turns a lost private worker into a reader's usual named file failure.
  Without this callback, the error is raised in order. Failure to restart stops the operation
  without attributing a startup problem to a file. The caller never runs suspect work.
  `ParallelStats.fallback` records isolation without including file names.
- Rules for callers: `function` is a module-level function (or a `functools.partial` of one);
  items and results are plain picklable values, preferably tuples (a frozen dataclass pickles
  through Python code per object: the content-class audit's transport of 190,000 records is
  tuples). Workers compute; the caller writes, through the one writer, in its batched
  transactions. A process that starts workers must guard its entry (`if __name__ == "__main__"`):
  every spawned worker imports the parent's main script again as `__mp_main__`;
  `python -m beatneat` and the console scripts are guarded, and the frozen build calls
  `multiprocessing.freeze_support()` in `beatneat/__main__.py`.
- Counts: `worker_processes(settings)` (the `worker_processes` setting, 0 = automatic: physical
  cores minus `RESERVED_CORES`, at most half the free memory at `WORKER_MEMORY_BYTES` each),
  `read_lanes(settings)` (`nas_read_lanes`). In the host, `read_slot` and
  `ordered_map(shared_reads=True)` share that limit with Mood's `submit_read` calls.
  Sound preparation, direct sample and frame reads, audio checks, staging copies and
  recovery checks use the same limit. `media_reads` counts nested inline reads on one
  thread once. Release the slot before
  yielding or waiting for other workers. A submitted chunk holds one lane
  until its future finishes, even after cancellation. Loading or saving settings resizes
  the allowance without dropping active reads. The workload choices in `settings.presets`
  only supply drafts for the five existing fields.
- `ui/batch_preview.py` compares six tools with the draft settings. Read only counts and
  timings on the worker. `db/batch_history.py` pairs desktop fingerprint events and reads
  completed operation progress. Local Full decode keeps the last complete timing in its page.
  A comparison never submits a job. `MeasuringPage` sends only the chosen prefix to the
  normal preview and confirmation. The saved default applies to BPM and key. New choices
  on the other write pages start off. Match Sound plans by kind and check ID regardless
  of JSON key order for both the remaining count and concurrent write exclusion.
  `file_read_processes(settings)` uses the smaller of the
  two. `BEATNEAT_WORKER_PROCESSES_CAP` caps every count (`tests/conftest.py` sets 2).
  Thread lanes for waiting work stay `batch_reads.ordered_reads`.
- Users: `ContentClassAuditor(processes=...)` (`application/content_classes.py`: the names'
  verdicts of every record in workers, then the files finished in order; the measured files'
  audio through a picklable reader), `ScanService(processes=..., read_lanes=...)`
  (`application/scan_service.py`: `_prepared` reads `READ_AHEAD` files' stats in lanes, checks
  them unchanged in order and inspects the changed ones in workers, with their cover facts; the
  loop persists each file in order as before; `for_settings` takes the counts from the settings,
  a bare `ScanService(...)` stays serial).
- Shutdown: `shutdown_worker_pool()` in the automation servers' `finally` (`cli.py`), and at exit
  in every process (`atexit`).
- `application/interpreter_lock.answer_while_working()`: the automation servers' 1 ms switch
  interval and fine timer (as the desktop's `ui/app.launch_app`), with
  `keep_timer_resolution_when_hidden` (Windows 11 ignores a timer request of a process without a
  visible window unless it sets `PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION`).
- Tests: `tests/unit/application/test_v0835d_parallel_work.py`,
  `tests/unit/application/test_v0835d_parallel_content_classes.py`,
  `tests/integration/test_v0835d_parallel_scan.py`,
  `tests/unit/application/test_v0835d_interpreter_lock.py`.

</details>

<details>
<summary><strong>Parallel work, round 2: worker reads and the scan's fast path (0.8.36)</strong></summary>

- `application/worker_reads.py`: `worker_database(session_factory)` / `session_database(session)`
  (the file workers may read; None inside a database rehearsal, for an in-memory database, or
  while the session holds an uncommitted write: workers see only what is committed),
  `read_connection(database)` and `read_engine(database)` (a worker's read-only connection or
  NullPool engine with the application's SQL functions and SQLite library; nothing stays open
  between reads), `key_slices` and `slice_count` (integer key ranges in order, at most
  `ROWS_PER_SLICE` rows each: a slice's result is one pickle the caller unpickles holding its
  interpreter lock), `slice_processes(rows)` (1 below `MINIMUM_ROWS`, else the configured count).
- `parallel_work.configure_worker_processes(setting)` is called by every settings load and save
  (`db/settings_repository._apply_process_settings`); `configured_worker_processes()` is the count
  for reads that run without settings at hand. `ordered_map` never starts workers inside a worker
  process, and a pool shut down under a running read leaves the rest to the caller.
- Users: `credits_audit.load_write_journal`, `release_id_audit.load_write_index` and
  `credits_audit.read_journal_index` (sequence slices of the journals; the caller keeps the
  pause points in its own loops; tag snapshots are attached after every slice is in, so the last
  snapshot of an operation by sequence wins as in one read);
  `IdentificationReviewRepository.list_full_queue(processes=None)` (inventory id ranges, two per
  worker, merged by `(-confidence, inventory id)`; the reading repository's genre policy is
  handed to the workers); `cover_facts_runs.read_targets` (one file per item, a custom reader and
  one-file chunks stay on threads); `audio_quality_runs._Analyser` and
  `QualityProfiles.prefetch` (the shared pool instead of their own pools and threads).
- Scans: `filesystem/discovery.discover_media_entries(scope, listing_lanes=N)` yields
  `(path, listed stat)` (the listing's stat on Windows, `LISTING_HAS_STATS`); `_ListingAhead`
  lists folders in `N` threads in the walk's order (a heap of tree positions, at most
  `LISTING_AHEAD` listings and `LISTING_ENTRIES_WAITING` entries waiting, folders over
  `LISTING_ENTRIES_AHEAD` entries streamed by the walk). `ScanService._prepare_block` reads the
  stored identities of a block in one query (`_stored_identities`), trusts a listing's stat
  older than `LISTED_RECENT_NS`, and stats the rest; progress is written at commits, and a
  commit with nothing written waits `PROGRESS_COMMIT_SECONDS`.
- Tests: `tests/integration/test_v0836rc_scan_fast_path.py`,
  `tests/unit/application/test_v0836rc_journal_workers.py`,
  `tests/integration/test_v0836rc_queue_workers.py`,
  `tests/unit/application/test_v0836rc_parallel_round2.py`,
  `tests/ui/test_v0836rc_window_close_pool.py`.

</details>

<details>
<summary><strong>Scale leftovers in the back end (0.8.37)</strong></summary>

- `worker_reads.read_in_worker(function, session_factory, args, keywords, rows=None)`: one whole
  read (a module-level function of a session factory, returning a picklable result) in a worker
  process of `parallel_work.READ_POOL` (the whole reads' own pool, at most `WHOLE_READ_PROCESSES`
  workers, so a read never waits behind the shared pool's slices; `shutdown_worker_pool` ends
  both), on `worker_session_factory(database)` (a read-only factory made once per worker process
  and database, so per-engine memories persist across the reads it serves). It
  runs in the caller's process for fewer than `MINIMUM_ROWS` `rows`, an in-memory database, a
  rehearsal, inside a worker, with one configured worker, or when the pool is unavailable, shut
  down or broken (`inventory_rows_estimate`: the largest inventory id). Users (U-01):
  `album_index.read_album_index` (`_read_index`), `AlbumReadCache.facts` (`_read_facts`: the
  per-record facts and the index's album facts; the pictures stay in the worker; later indexes
  group from the remembered per-record facts here), `over_long_paths.health_paths`
  (`unwritable_paths`), `credit_spelling.LibrarySpellingCache` and
  `album_spelling.LibraryAlbumSpellingCache` (`read_library_artist_spellings`,
  `read_library_album_spellings`).
- `duplicate_copies._plain_rows` (Compare copies' library read) takes `PLAIN_FETCH_ROWS` rows at a
  time with `pause_for_gui` between (one `fetchall` held the interpreter lock 1.4-2.1 s at 300,000
  tracks).
- 0.8.64: the rest of that read pauses too. `load_rows` makes each `CopyRow` after a pause and
  sorts with `sort_pausing`. `_recording_ids`, `FolderIndex.from_rows` and `VideoTrackIndex`'s
  `candidates`, `prepare` and `leave_out` pause per row. `candidate_clusters` pauses per row, per
  group of two or more and per cluster, and orders the clusters with `sort_pausing`.
  `AlbumIndex` builds its dictionaries a file at a time and passes `pause_for_gui` to
  `domain/duplicate_albums.whole_album_units(pause=...)` (per track and per album; the domain
  stays free of `gui_yield`). On the synthetic 188,753-file library, a stand-in GUI thread
  making 3,000 calls into Python every 120 ms (0.3 ms alone) took 28-30 ms a burst beside the
  read (medians of 3 runs, max 62-131 ms), 1.9-2.1 ms with the pauses (max 8-19 ms). The read's
  own time with an idle window is unchanged (medians of 4 runs: 18.8 s before, 18.6 s after).
- 0.8.64: `gui_yield.release_pausing(*containers)` empties large dicts and lists
  `RELEASE_RUN_ITEMS` (1,024) items at a time with `pause_for_gui` between runs. A function's
  large locals are otherwise freed when it returns, in one stretch of C holding the lock:
  `candidate_clusters`' five indexes, its clusters' lists and union-find arrays (129-171 ms on
  the synthetic library), `load_rows`' driver rows (40-50 ms) and `sort_pausing`'s keyed copies
  (47 ms). Each now frees them this way before returning (1-2 ms left at the return).
- `HomeOverviewRepository._file_heads` takes the newest heads of each event type with their
  payload in a `MATERIALIZED` CTE and reads the fields from it (each compressed payload inflated
  once instead of once per reference).
- Scans: `ScanService._execute_job` keeps each inspected file's row values (`ScannedFile`:
  `_inspected_fields`, the cover facts worked out by `_cover_facts_of`) and records them with
  `InventoryRepository.record_scanned_files` (one query for the batch's rows, the assignments of
  `upsert_discovered_file` and `mark_inspected` through the shared `_discovered` and
  `_apply_inspection`, one flush), at most `SCAN_WRITE_BATCH` files at a time and before every
  commit (`before_commit`), every block's stored-row read (`_prepared(before_block=...)`) and every
  per-file error write.
- `file_checks.FileCheckMemory` keeps the checks to store and stores `STORE_BATCH` at a time in one
  transaction; `flush()` stores the rest (the duplicates audit calls it when its comparisons end);
  `recall` answers a kept check as its stored row would. The desktop's `duplicates_controller`
  runs comparisons inside `long_lived_build`.
- `gui_yield.pause_for_gui` never pauses the GUI thread, a foreground read running or not.
- `tranche_overlap.AfterHashes`: the journals' committed after-hashes read once (worker slices of
  each journal's sequence when large), kept while neither journal's newest sequence moves;
  `changed_by(session, states, hashes=...)`; the freeze keeps one per run.
- `credits_audit.JournalWrite.before_state_text`: the tag snapshot as compact JSON text
  (`_before_state`), parsed by the `before_state` property (`parse_before_state`).
- Migration `0097_evidence_reopen_index`: `REOPEN_FLAGS_SQL` names `ix_candidate_evidence_reopen`
  and makes the evidence the outer loop (`CROSS JOIN`).
- Tests: `tests/unit/application/test_v0837sc_read_in_worker.py`,
  `tests/integration/test_v0837sc_scan_batched_writes.py`,
  `tests/unit/application/test_v0837sc_file_check_batches.py`,
  `tests/unit/automation/test_v0837sc_after_hashes.py`,
  `tests/unit/application/test_v0837sc_journal_snapshots.py`,
  `tests/unit/db/test_v0837sc_evidence_reopen_index_migration.py`,
  `tests/unit/db/test_v0837sc_journal_heads_decode_once.py`,
  `tests/unit/application/test_v0837sc_duplicates_load_chunks.py`,
  `tests/unit/application/test_v0837sc_gui_thread_never_pauses.py`,
  `tests/ui/test_v0837sc_compare_long_lived.py`.

</details>

<details>
<summary><strong>The desktop writer lease</strong></summary>

- The desktop holds a writer lease like the automation servers. Without one, the desktop's
  startup recovery (scan jobs and research runs released with `stale_before` = now;
  `RECOVERY_INTENT` plus a classification on every open cover, file and bulk transaction;
  projections; lossless conversions) would run while an automation server held the lease with
  that work in flight, and a server started beside an open desktop would recover the desktop's
  work.
- `ui/desktop_writer.DesktopWriter` (Qt-free) wraps a `WriterLease(kind="desktop app",
  acquire_in_background=False)` (`ui/app.create_desktop_writer`):
  - The desktop uses `defer_start=True`. `start()` installs the guard and takes a free lease.
    The window can open and browse while the guard refuses writes. After the window appears,
    `start_pending_recovery()` runs `ui/app.run_startup_recovery` on a worker.
    Only that worker uses `lease.exempt()`. Home shows the current check. The window receives
    the result through its writer listener and stays read-only if recovery fails.
  - Cancel before the window appears releases the lease without starting recovery. Closing
    during recovery lets the current step finish, retains the lease until then and leaves
    remaining checks for the next writer.
  - `on_acquired(False)` (the guard's retry took the lease later) marks `recovering` before the
    recovery thread starts, so `admit()` refuses the triggering write too
    (`WriterRecoveringError`); a failed later recovery is `recovery_failed`, and `admit()` raises
    `DesktopRecoveryFailedError` until restart;
  - `state` is `read_only` whenever the lease is not held (also after a lost lease); `refusal()`
    is the user-facing reason; `check_change()` first `acquire()`s a free lease (for changes that
    do not start with a database write); listeners are called from any thread.
- With `WriterLease(acquire_in_background=False)`, the heartbeat renews a held lease or
  refreshes the other holder's status for the read-only chip. Only a change tries to take
  writing, at most every `_RETRY_SECONDS` (10 s). The servers keep the default.
- `writer_lease.live_holder(path)` reads the lease row through `mode=ro` + `query_only` with the
  same staleness and dead-process rules (`None` when there is no readable lease).
  `WriterLease.other_holder_record` carries the holder's kind, pid and id.
- Rule: a new desktop write path that changes a file, Plex or the recovery folder before its first
  database row must call `_change_refused` first (the guard cannot refuse what happens before a
  database write); a journaled one needs nothing.

</details>

<details>
<summary><strong>Launch and the read-only window</strong></summary>

- `launch_app`: a pending restore is applied only when `live_holder` is `None`; the lease is started
  where the recovery used to run; read-only skips `resume_recovered_jobs` and
  `inspect_transaction_recovery_in_background` and shows the read-only banner
  (`desktop_writer.read_only_notice`'s words; `launch_app` prefers `show_read_only_notice`, which
  shows it again if dismissed; it is a banner, not a box, and offers the take-over button).
  `refused_writes_reported(window.report_database_write_refused)` wraps `app.exec()`, so a
  `WriterLeaseUnavailableError` reaching `sys.excepthook` / `threading.excepthook` becomes a
  message, not a crash report; `writer.stop()` runs after the event loop.
- `MainWindow`: `attach_database_writer` (an optional hook, like the startup notices),
  `database_writer_state`, `_show_database_writer_state` (`TopBar.set_writer_state`, chip
  `writerLeaseChip`; `_refresh_window_title`, also used by `set_safe_mode`),
  `_on_database_writer_changed` (queued `_database_writer_changed`; a finished later recovery,
  counted by `recovery_runs`, resumes released work or inspects recovery attention),
  `report_database_write_refused` / `_show_database_write_refused` (one
  `databaseWriteRefusedBanner`, updated by each refusal), `_change_refused` (truncated-frame
  repair, backup prune, Clear All).
- `_persist_and_activate_settings` returns `False` on a refused save; `_change_theme_from_top_bar`
  saves before it applies. A read-only window cannot save settings.
- The audio-tools controller captures the selected paths and verified writer for duration-header
  repair, FLAC repair and audio replacement from a backup. The worker reads the existing
  automation preview and follows the confirmed server run. Activity binds the repair ID and the
  current writer to its separate Undo confirmation. Full decode check and Unreadable files
  use `ToolWriteRoute` to keep backup replacement Preview and Apply on the same verified writer.
  If the holder changes during confirmation, they ask for a fresh preview.
- `TrackMenuController` builds Open in Tool from `TOOL_GROUPS` and the supported keys in
  `ui/selection_tools.py`. Each catalog entry needs a route in `ToolsWiring.open_for_files`
  or an explanation in `EXCEPTIONS`. For a large filtered Library selection, freeze the excluded
  IDs when the menu opens and share the original ordered selection. The chosen action builds
  paths on a worker. Open containing folder checks for one folder there too. A new menu
  supersedes an unfinished request. For Albums, resolve
  the captured albums in the worker and refuse a partial set. A selected check never replaces
  the record of a whole Library check.
- `ui/decode_verify_dialog.DecodeVerifyPage` is Full decode check on the redesigned page
  (`ToolShell`, 0.9.9). `ShellWiring.open_decode_verify` builds it once.
  - For selected songs, count first and run with the same paths in `all` mode. The page
    reads across result pages for these paths and keeps Library coverage separate.
  - It touches `("reads",)` with `check_writes` set: the check stores results and changes no file.
    Check, Replace from backup and Undo go through `on_write`, so a read-only window asks first.
  - `checked_all` decides alone whether a check may be green or say "Nothing found": it ended by
    itself and `_left_states` is empty. A state of `by_status` that function does not know counts as
    not checked, so a new state never reads as an all-clear.
  - Its Undo passes the `repair_id`s of its own last replacement to
    `audio.lossless_repairs.undo`, the operation Activity uses.
  - The comparison, the replacement and the Undo pass `progress` and a `RunToken`, so through the
    server each is a run. Cancel cancels that run (`discard_requested`); a closing window pauses a
    write and cancels a comparison.
  - `ToolWriteRoute.answered` tells a lost server from a failed write (`NoAnswer`). The page then
    names Activity, and reads its list again. After every write `ToolsWiring.after_tool_write`
    refreshes Library, Review, Home and Activity.
  - `_read_findings` reads the damaged files by themselves when the first 1,000 rows are not all.
    For short MP3 decodes the worker checks `IntegrityRecheck.fitting_repairs` before offering a
    repair. The summary includes `duration_seconds` for files in scope. The warning estimates
    20 ms per file plus 1% of playing time. Progress uses measured throughput instead.
  - With each read `_with_undone` reads the journal of its last replacement, so what Activity undid
    is neither offered nor counted again. An Undo result names a repair; its receipt has the path.
- `ui/cover_facts_dialog.every_cover_known` is the same test for Read cover facts, from the
  coverage counts. `db/left_out_files` counts, for every such page, the files no check opens
  ([one rule for files that are gone](scanning-inventory-and-paths.md#files-no-check-opens)).
- `ui/unreadable_files_dialog` sends its comparison and replacement the same way, with a
  `ScanCancellationToken` as the running step's Cancel.
- `ui/lossless_repair_flow` builds the question and the outcome of both, and of the Library's own
  repairs. `not_started` counts the files a Cancel left; `nothing_done` is a Cancel before the first.
- The Full decode check routes findings and the check through the current authenticated local
  writer because findings can update stored verdicts and the check saves results. The page keeps
  the server client and run ID after Pause. Continue and Cancel use that binding. An unavailable writer
  leaves the run in Activity for inspection.
- A sidecar receipt can use the verified writer from Activity or its receipt dialog. Both bind the
  holder before confirmation and pass the same operation ID to the existing sidecar Undo.
- Tools, Library and Review share the Write a cover file-only entry when the verified local API
  holds the writer. Its existing file digest and bound preview protect the confirmed cover and
  receipt Undo.
- The Mood tool uses the same routed service factory as BPM and key. The page keeps the verified
  client from the first task through measurement, run controls, the plan, Apply and Undo. The
  server checks its own mood add-on and analyzer settings.
- Tests: `tests/unit/test_v0775_desktop_writer_lease.py`, `tests/ui/test_v0775_read_only_window.py`;
  `tests/unit/test_app_bootstrap.py` fakes the writer where it fakes the database.

</details>

<details>
<summary><strong>Take over writing</strong></summary>

- `ui/writer_takeover.py` (Qt-free) and `ui/writer_takeover_dialog.py`.
  `takeover_route(DesktopWriter.holder_record)`: only an `automation API server` holder with a
  process id on this host (`LeaseHolder.host`) can be taken over; a desktop, the MCP server,
  another kind or another host get an explanation and nothing is asked.
- Entry points: `MainWindow.take_over_writing` (chip menu `takeOverWritingAction`; the startup
  notice's `readOnlyTakeOverButton` from `show_read_only_notice`).
- `take_over_writing` first runs `check_server` (phase `writer_takeover_check`):
  `ServerCheck(holder, target, activity: ServerActivity, observed_at)` or a fail-closed
  `TakeoverOutcome`. `_confirm_writer_takeover` opens `WriterTakeoverDialog.confirm(self, route,
  check, access)` -> `"wait"`, `"now"` or `None` (Cancel is default and Escape; a check stopped
  meanwhile opens nothing).
- `_writer_takeover_runner` (`TaskRunner`, phase `writer_takeover`) runs
  `take_over_from_server(writer, check, wait_for_idle=…)` with `progress(stage, text)`:
  - `_reach_server` (shared with the drain cancel): the connection file
    (`automation.access.connection_file_path(settings)`) must exist and its `pid` be the
    holder's; `resolve_target`; `DrainClient.busy()`'s `process.pid` must be the holder's;
  - `_wait_until_idle`: the status every `idle_poll_seconds` (5 s), the pid checked each time;
    idle means nothing in flight and the last finished operation (any effect) at least
    `idle_seconds` old (`ServerActivity.idle_seconds`: since `process.started_at` when none
    finished; an unreadable time counts as now); `not_idle` after `idle_cap_seconds` (1800 s);
  - `drain(exit_when_drained=True, reason=DRAIN_REASON)`, `wait(wait_seconds=…)`, then
    `DesktopWriter.check_change()` in the worker, retried for up to 30 s while the exited
    server's row is still its own.
- The `TAKEOVER_STAGES` index travels as the `TaskRunner` progress `done` to
  `WriterTakeoverProgressDialog` (`writerTakeoverProgress`): Drain now ->
  `TakeoverCancellation.request_drain_now`, Stop -> `request_cancel`; Escape and the close button
  do nothing until `finish()`.
- `TakeoverCancellation` (`_writer_takeover_cancellation`: "Stop waiting", `closeEvent`,
  `_release_background_threads`) moves the client's clock past its deadline; the desktop never
  cancels the server's drain on its own.
- `DrainAccess.effects` (`automation.service.capability_effects`) says whether the last operation
  wrote; `DrainAccess.now` is the wall clock compared with the server's timestamps (same
  computer). `MainWindow.writer_takeover_access` (`DrainAccess`) is the injection point.

</details>

<details>
<summary><strong>The extension for the Claude app</strong></summary>

- `ui/claude_extension_settings.py` (Settings' `claudeExtensionActions` row) asks for a file name and
  saves `BeatNeat.mcpb` through `automation/claude_extension.py`. It holds no setting and reads
  nothing of the Claude app. 0.9.2.

</details>

<details>
<summary><strong>Hand writing to the server</strong></summary>

- `ui/writer_handover.py` (Qt-free), `ui/writer_handover_dialog.py` and
  `ui/writer_handover_settings.py` (Settings' `writerHandoverActions` row). 0.8.59.
- `WriterLeaseController.probe_handover_server` (a `TaskRunner`, at attach, on writer changes and
  every 30 s while the window writes) runs `find_waiting_server(settings)`:
  `automation.desktop_server.read_publication` (the checks `DesktopServer.connect` uses), a live
  `pid` that is not this process, and `WaitingServer.status()` answered by that `pid` with
  `writer.state` `read_only`. `handover_server` then makes the chip "Writing here" with
  `handWritingToServerAction`.
- `hand_writing_to_server` (`MainWindow.hand_writing_to_server`): `handover_dialogs.confirm`, then
  `desktop_work_in_progress(window)` (the close's jobs and writes plus queued Review Applies, a
  queued Plex update and a carried cover) and `ask_wait`; `_poll_handover_wait` (500 ms) waits,
  flushes the delayed interface saves, calls `DesktopWriter.begin_handover` (every write refused
  with `DesktopHandingOverError`, `before_acquire` refuses the lease) and checks the work again.
  0.9.7: `_handover_work` also asks the window's own run managers (`local_run_managers()`) to
  pause their background runs (`stop_all_for_drain(background_only=True)`, the BPM, key and
  mood tag read) and waits until none is live, so a chunk is never cut by the release.
- `_handover_runner` (phase `writer_handover`) runs `hand_writing_to_server(writer, server)`:
  `release_for_handover`, `WaitingServer.take_writing(wait_seconds=5)` (no writer binding header),
  `observe_holder` (`WriterLease.observe`, no write) until the server's `pid` holds the lease or
  `HANDOVER_TIMEOUT_SECONDS` (30) pass; then `end_handover`, or `take_back` (recovery first).
  `HandoverOutcome.result`: `handed_over`, `taken_back`, `held_by_other`, `no_writer`; an
  exception becomes `failed_handover` (take back, or say who writes).
- `closeEvent` waits while `handover_running()`; `shutdown` ends a wait that has not let go yet.

</details>

<details>
<summary><strong>Asking at the click while read-only (0.9.7)</strong></summary>

- Owner ruling (21 Dec 2026): a click that needs writing while the window is read-only says why
  and asks "Switch this window to writing?". Never a status line alone.
- A click whose change the background server would make asks too, before anything starts (0.9.13):
  call `writer_lease_controller.server_click(action, retry)` and return when it is true, or use
  `server_click_reason` where a control reads its reason first. "Let the server do it" counts until
  this window writes. `tests/ui/test_v0913_who_makes_the_change.py` lists every way to the server
  that asks nothing, with the reason; a new one fails there.
- `ui/write_access_question.py`: `WriteAccessAsk` (the action, `LeaseHolder`, `WriterOffer`,
  `can_switch`, `continues`, and the server's `details`, `waits`, `running`, `unreadable`),
  `who_writes(holder)` (plain words per holder kind) and `WriteAccessDialogs.ask` (a
  `writeAccessQuestion` `QMessageBox` opened with `open()`, never blocking; it answers `wait`,
  `now` or `None`; tests replace `WriterLeaseController.write_access_dialogs`).
- Nobody writes any more (0.9.9): when no other holder is known, or its process on this computer
  has ended (`DesktopWriter.role_seems_free`), the click asks nothing. `check_change` takes the
  free lease in a worker (phase `_FREE_ROLE`, one try for each click), startup recovery runs
  first, and `_continue_after_takeover` goes on with the action. A holder that lives keeps the
  lease and is named in the box. A notice that is only drawn never tries.
- One box (review point 5). `WriterLeaseController.ask_to_write(action, retry=None)` asks only
  in state `read_only`. For an API server on this computer it first reads the server's status
  (`check_server`, phase `_ASK_CHECK`, as the take-over does), then opens the box:
  - no work in flight (the take-over's idle wait would pass now): Yes and No; Yes is `wait`, so
    the drain starts at once;
  - work in flight: `writeAccessWaitButton` ("Switch when the server is idle") and
    `writeAccessNowButton` ("Switch now: stop the server's running work"), and No;
  - its details are `switch_details` (the route's text, the server's activity lines and, with
    work in flight, `idle_choice_text` naming the box's buttons): the same facts as
    `WriterTakeoverDialog`. No is the default and Escape button, as Cancel is there.
  - Other holders, or a status that cannot be read, get the explanation with OK only.
- The answer runs `_start_take_over_run` (the part of `_confirm_writer_takeover` after its
  confirmation: drain, exit, lease, recovery, all unchanged) after checking that the same
  process still holds the lease. `_continue_after_takeover` runs `retry` once (a `QTimer` of
  0 ms, `_run_pending`) when the take-over ends in `ready`. Every other ending drops it and says
  "<action> did not start" (`_drop_pending_write`, `_say_not_started`).
- Only on what was clicked (review point 1): a `SameClick(run, targets, button)` retry has its
  `targets` (the Review rows, the Library selection, the saved pair, the removal preview) read
  at the click and again in `_run_pending`. A change, or a deleted widget (`GONE`), runs nothing
  and says "click <button> again". A retry that is a dialog's own method is wrapped the same
  way (the dialog must still be open).
- Never silent (review point 4): a click during a take-over joins it (`_join_take_over`: "only
  your last click continues", also in the progress window's `writerTakeoverThen`); a click while
  "Check the server" runs waits in `_asking` and asks once it has answered.
- Clickable while only read-only (review point 6): `ReadOnlyReason` (`ui/action_availability.py`)
  is a `str` that knows its action and how to ask. `read_only_reason_for` returns it from
  `TrackMenuController.change_blocker` and `unrouted_tool_reason`. `set_action_blocker` and
  `item_state(..., asks=True)` keep such a control enabled; `report_blocker`, `ask_at_click`,
  `tool_run`'s write check and the track menu's `ask` hook ask at its click. Activity Undo, the
  Review AcoustID and Wikidata buttons follow it. Any other reason still disables. Such a
  control keeps the read-only reason in its tooltip (Activity's Undo and Bulk Apply Undo, the
  AcoustID entry's tooltip and status tip); Wikidata shows it in its status line.
- Entry points: `change_refused(..., ask=... | retry=...)`, `refuse_review_change(...)`,
  `refuse_unrouted` / `refuse_without_server`, `run_selected_on_server`, the
  `server_change_blocker` click sites, and the helpers that forward `ask`: the Duplicates page's
  `write_refusal` hook (`WriteRefusal`), `review_decision_blocker`, `_assistant_write_blocker`.
- One click, one box (second review): `ask_at_click` and `ask_if_read_only` clear
  `ReadOnlyReason.ask` once asked, and `_ask` ignores a repeat in the same event, so a blocker
  that asks by the action's name and a dialog that then shows the reason ask once. A click while
  the box is open says "<action> did not start: answer the open question first". Dialogs that
  write through this window's own service (Review > Look up lyrics, Library > Lyrics) get
  `ReviewerDecisionsController.local_write_blocker(action)`, which asks at Save.
- Audits in `tests/ui/test_v097_write_access_question.py`, with no allow-list for clicks:
  every call of `change_refused`, `refuse_review_change` or a helper that forwards its own `ask`
  or `retry` (found by walking `src/beatneat/ui`, with the hook and attribute names it is passed
  under) passes `ask` or `retry`; and a function that shows a read-only reason (from
  `change_blocker`, `server_change_blocker`, `unrouted_tool_reason` or a helper returning one)
  also asks, unless nobody clicked there (a timer, a tooltip); a blocker handed to a dialog
  (a lambda or function that reads such a reason) is followed into that class; and `ask=False`
  to a refusal helper appears only where nobody clicked (a queued Apply, a worker's answer).
  A function that shows words saying an action needs the writing role (a literal, or a
  `review_messages` message whose text says so, such as Plex's Keep artist refusal) also asks.
- The five tools that used to refuse to open (`_UNROUTED_TOOLS`, removed) open read-only: the
  look-alikes page asks at Remove and Undo (`ToolShell.on_write`) and once more after the
  confirmation (`LookAlikesController._duplicate_write_refusal`);
  `LoudnessDialog(write_blocked=...)` and `CoverFactsPage(start_blocked=...)` ask before a
  write; the MusicBrainz check and Research (0.9.9) are pages with `check_writes = True`, whose
  start buttons ask through `ToolShell.on_write`.
- 0.9.8 (part F1): the shared five-step page asks for every tool on it. `ToolRunPage(...,
  write_blocker=...)` (from `ToolsWiring._tool_page_write_blocker`, through
  `ToolsWorkspace(tool_write_blocker=...)`) returns `None` while this window writes or the
  automation server writes (the step is routed there), else `unrouted_tool_reason(action)` whose
  `ReadOnlyReason.ask` carries a `SameClick` retry. `ToolRunPage._write_refused(action, run,
  button)` asks at Preview, Apply, Undo, Continue (a paused write), a chosen value and every
  More action that is not `ToolAction.reads_only`; a `reads_only` action (Show my choices, the
  journals, Show Various Artists splits, Show broken albums, all four of Missing albums, Read
  original playlist order) runs on the page's read service. Sync to Plex's
  Compare runs in a read-only window (a comparison only reads); its Apply asks
  (`PlexSyncController.apply_tool_preview`). Audits in
  `tests/ui/test_v098f1_tool_page_writes.py`: every `ToolRunPage` method that reaches the writer
  (`_writer_for` or the write service factory) calls `_write_refused`; every `ToolRunPage` is
  given `write_blocker`; every writing tool of `ADAPTERS` asks at Preview while an AI app's
  helper writes; the `ToolAction(reads_only=True)` sites are an exact list, and `ToolAction`
  refuses `reads_only` with `writes`.
- 0.9.8 (part F1 review): Plex playlists' history placeholder says
  "Choose a playlist change to undo." when it has changes, and with no change of the shown
  recipe it chooses an unfinished change; more than 500 selected tracks open the page on rules
  with `PlexPlaylistsDialog.show_notice` (kept past the first read).

</details>

<details>
<summary><strong>Give writing back and the close (0.9.7)</strong></summary>

- `WriterLeaseController.give_back_offered`: this window writes and `drained_server` (the server a
  take-over drained) is known. The chip shows "Writing here" with `giveWritingBackAction`
  (`TopBar.give_back_requested`); Settings' row shows `giveWritingBackSettingsButton`. When a
  read-only server already answers (`handover_server`), the 0.8.59 action is shown instead.
- `give_writing_back`: `handover_dialogs.confirm_give_back`, `ask_wait` for this window's work,
  then `_give_back_runner` (phase `writer_give_back`): `_start_drained` (the close's start,
  `start_server`, diagnostic event `server_restart`), then `find_waiting_server` every 0.5 s for
  `give_back_answer_seconds` (90). A found server goes to `_begin_handover` (the 0.8.59 wait and
  hand-over). Progress shows in `WriterHandoverProgressDialog` (stages `starting_server`,
  `server_answering`; Cancel stops waiting). Endings are a `writerGiveBackNotice` banner and the
  diagnostic event `writer_give_back`.
- `_give_back_drained` (under `_give_back_lock`) is the drained server the worker has not started
  yet: `shutdown` gives it back to `drained_server`, so the close starts it exactly once. A start
  that fails restores `drained_server`.
- A close during the give-back's start (review point 3): `shutdown` sets `_give_back_closing`;
  the worker records a failed start with `record_failure` (the next start's banner), and
  `wait_for_server_restart` also waits for `_give_back_start_done`. A start that had already
  failed before the close, not yet said, goes back to `drained_server` (the close tries once
  more). A give-back that ends as this window stopped writing says so (`not_writing`).
- Close: `MainWindow.closeEvent` calls `begin_close_handback` once the close is allowed. It shows
  `CLOSING_HANDBACK_TEXT` (repainted at once) and runs `_start_drained` on the thread
  `beatneat-server-restart`. `launch_app` waits for it after `writer.stop` (`wait_for_server_restart`,
  `SERVER_RESTART_WAIT_SECONDS`), so a failed start is still recorded for the next start. Measured
  in the synthetic harness: the GUI thread's close went from 2.03 s (about 2.0 s of it the start's
  early-exit check) to 0.03-0.04 s.

</details>

<details>
<summary><strong>Letting the server continue</strong></summary>

- `TakeoverOutcome.left_draining` names the holder for `timeout` and for a wait stopped after the
  drain (not for a stop before the drain or after the exit). `_on_writer_takeover_finished` then
  gives the "Still read-only" notice the button `writerTakeoverCancelDrainButton`
  (`CANCEL_DRAIN_TEXT`: "Let the server continue (cancel the drain)"; Ok stays default and
  Escape).
- Its click -> `MainWindow.let_server_continue(holder)` -> `_drain_cancel_runner` (`TaskRunner`)
  runs `cancel_server_drain`: `not_read_only` when the window holds the lease now; `wrong_server`
  when `writer.holder_record` names another holder; then `_reach_server` and
  `DrainClient.cancel()`. Answers: `cancelled` / `not_draining` (the response's `cancelled`),
  `exiting` (HTTP 400 with `X-BeatNeat-Error: writer_exiting`; the text alone never counts),
  `refused`, `unreachable`. The result goes to `drainCancelNotice` (`CancelDrainOutcome.title`,
  `.warning`).
- The two runners never overlap: the button asks nothing while a take-over waits (it would strand
  that wait), and Take over writing… asks nothing while a cancel waits for its answer.

</details>

<details>
<summary><strong>Take-over times</strong></summary>

- `desktop_takeover_idle_seconds` (10-900 s, default 120) and `desktop_takeover_wait_minutes`
  (1-1440, default 60) are machine-local (`V0780_MACHINE_LOCAL_FIELDS`). Settings > Automation > Automation access: `desktopTakeoverIdleSecondsSpinBox`, `desktopTakeoverWaitMinutesSpinBox` in
  `AutomationAccessSettingsGroup`.
- `DrainAccess.with_settings(settings)` replaces `idle_seconds` and `wait_seconds` and keeps
  everything else (the transport; `idle_cap_seconds` = `IDLE_CAP_SECONDS`, which stays above the
  largest idle time). `MainWindow.__init__` applies it as soon as `_user_settings` is loaded, and
  `_persist_and_activate_settings` again when either value changed. A read-only window uses the
  values loaded at its start.
- Tests: `tests/unit/test_v0775_writer_takeover.py`,
  `tests/ui/test_v0775_writer_takeover_window.py`. Tests give `DrainClient` a fake `opener`, never
  the live local API server; a test that assigns `writer_takeover_access` after `__init__` keeps
  its own values (`replace` the transport to keep the saved times).

</details>

<details>
<summary><strong>Background Review reloads</strong></summary>

- The reads that follow an action (the Review refresh, an Apply's continuation, a History visit,
  the retention dry run, the Clear All preview) take seconds on a large library, so they run off
  the GUI thread.
- `ReviewQueueController.reload_review_queue(defer_selection_render=, restore_selection=, then=,
  after_write=True)`: without `defer_startup_work` (the test suite's path) it reads and shows at
  once and runs `then()`. With it (the application) the call appends a `_ReviewReloadRequest`
  (its options, `then`, and `_review_selection_snapshot()`: the selected rows' paths and the
  current row's) to `_review_reload_requests` and starts a background read
  (`_request_review_queue_read`).
- `after_write` also bumps `_review_queue_generation` when a read is running (that read may
  predate the change: its result is ignored, and the next read starts when it has ended) and sets
  `_review_rows_predate_write`.
- The first result of the current generation serves every waiting request
  (`_show_requested_review_queue`). Requests whose snapshot still equals the selection are
  current; the rows are shown once with `defer_selection_render = any(...)` and
  `restore_selection = all(...)` over the current requests, then each current request's `then`
  runs in request order. A request whose selection changed meanwhile is skipped: the reviewer's
  row wins.
- `then` must read its state when it runs (the queued-Apply follow-up decides "still following
  the changed row" then, after the earlier continuation, as a synchronous sequence would).
- A failed current read drops the follow-ups and keeps the hold until a read succeeds
  (`_review_queue_read_generation` tells a superseded read's failure apart). A request with
  `after_write=False` (Open in Review from History: nothing changed) joins the read already
  running.

</details>

<details>
<summary><strong>The Review refresh hold</strong></summary>

- `_review_rows_predate_write` is set by an `after_write` request and cleared when a current
  result is shown. While it is set, `_review_refresh_holds()` refuses Approve, Approve & Apply,
  Keep unresolved, Approve values, Apply, Bulk Apply, Review's Delete, the cover embed, and Rename
  of Apply rows (`_REVIEW_REFRESH_HOLD_TEXT`); `_update_review_write_holds` disables their
  controls; the count says "· refreshing…".
- Already confirmed work (a queued Apply, a bundled cover) is not held. Approve All and the
  queue-wide rechecks read the queue themselves.

</details>

<details>
<summary><strong>Review continuations and the patch path</strong></summary>

- `_reload_review_queue_and_continue()` takes `_pending_review_continuation` now and follows it
  with `_continue_review_with(continuation)` when the rows are shown
  (`_continue_review_after_apply` = pop + `_continue_review_with`).
- Approve (`refresh_models=True`) paints the decision and its status now and selects/restores the
  artwork in `then`; Keep unresolved and the stale-action refresh clear the inspector now and in
  `then`; Approve values and Open in Review select in `then`.
  `_approve_selected_candidates(refresh_models=False)` (Approve & Apply) supersedes a read
  already running (it would show the rows as pending).
- Filter changes (`_clear_review_filters`, the pipeline stages, Applied) filter the loaded rows
  (`_show_review_filter_change`); the live refresh during a batch uses
  `_reload_review_queue_in_background` (no hold; one read at a time).
- `_show_review_queue` patch path: when the visible set gained or lost at most
  `max(64, rows // 10)` rows (an Apply that renamed its file, a row leaving the queue), the gone
  rows are removed, the others patched in place, the new rows appended, and the model sorted by
  `UserRole` (the queue index) before the column sort. That gives the rows and order a rebuild
  gives (a rebuild appends in queue order and Qt's sort is stable); otherwise it rebuilds.

</details>

<details>
<summary><strong>Background History reads</strong></summary>

- `_reload_all_history` and `_reload_recovery_attention_history` (in the application): each table
  is a pure read (`_read_recovery_attention`, `_read_operation_events`, `_read_artwork_events`,
  `_read_file_events`, `_read_filename_events`, `_read_bulk_events`, `_read_decision_page`, over a
  `_HistoryRead` captured on the GUI thread) and a render (`_render_*`, each counting
  `_history_renders[part]`).
- `_reload_history_in_background(parts)` reads the asked parts on `_history_runner`
  (`_HistoryLoad`). A part rendered on the GUI thread since the read started (an action's own
  `_reload_file_transaction_history()`, a sort, a page, the startup recovery notice) keeps that
  render; parts asked while a read runs are read after it. The single-table reloads stay
  synchronous.

</details>

<details>
<summary><strong>Settings > Backups and recovery dry runs</strong></summary>

- `_read_backup_plans(session_factory, kind, root, retention_days)` (`preview`, and
  `preview_clear` when nothing expired; or `preview_clear` for Clear All) runs on
  `_backup_plan_runner`. `_present_retention_review` / `_present_clear_all_preview` show the
  status or the confirmation on the GUI thread with the exact plan; a result whose root no longer
  matches the backup directory field (`recovery_root_key`) is not used.
- A confirmed prune (`BackupRetentionService.execute`, which revalidates the plan first) runs on
  the same runner; Clear All's execution stays on the maintenance worker. Both buttons are
  disabled while the runner runs.
- Tests: `tests/ui/test_v0775_background_reloads.py` (Review requests, continuation, the hold,
  stale and failed reads, the patch order, History, Safety); the supersede test asserts the
  background semantics.

</details>

<details>
<summary><strong>Recovery-limit and library-coverage settings</strong></summary>

- `ui/recovery_limit_settings.py` `RecoveryLimitSettingsGroup` (sizing, share, proposal row):
  `show_measurement` from `_show_backup_usage`, `confirm_limits` before
  `_persist_and_activate_settings`, `ask` replaceable in tests. `_recovery_max_bytes_value` keeps
  an exact saved value.
- `ui/library_coverage_settings.py`; `ui/library_coverage_notice.py` (`LibraryCoverageNotice`
  inserted into the Library page's layout, `ask_coverage_audit`); `_library_coverage_runner`
  (status and audit); `_start_scan_scope` (factored out of `start_scan`).

</details>

<details>
<summary><strong>Settings groups of these features</strong></summary>

- Album-choice rule rows: `ui/release_rule_settings.py` (below the album-choice rows),
  `ui/accuracy_engine_settings.py` and `ui/accuracy_evidence_settings.py` (below the release-rule
  rows), `ui/curation_rule_settings.py` (below the accuracy-evidence rows; its informationals are
  Settings's).
- Library: `ui/duplicate_copies_settings.py`, `ui/duplicate_quality_settings.py` (after the
  duplicate copies group), `ui/planned_batch_settings.py` (below the duplicate-copies rows),
  `ui/rereview_settings.py`, the `LibraryCoverageNotice`.
- Integrations: `ui/plex_check_settings.py` (below the album-split row),
  `ui/plex_artist_repair_settings.py`, the take-over spin boxes in
  `AutomationAccessSettingsGroup`, `ui/operation_run_settings.py` (below Automation access).
- Artwork: `ui/representative_cover_settings.py` (below Cover editions).
- Other groups: `ui/candidate_artwork_settings.py`, `ui/fingerprint_run_settings.py`,
  `ui/provider_rate_settings.py`, `ui/recovery_limit_settings.py`,
  `ui/library_coverage_settings.py`, `ui/tranche_settings.py`.
- Tests: `tests/ui/test_v0787_settings.py`, `tests/ui/test_v0788_settings.py`,
  `tests/ui/test_v0789_settings.py`.

</details>

<details>
<summary><strong>Worker threads</strong></summary>

- Start every desktop job with `ui.thread_lifetime.start_worker(thread, worker)`: never
  `thread.started.connect(worker.run)`, never `thread.finished.connect(worker.deleteLater)`
  and never `connect` from a worker thread. Use the separate receiver above for results that
  need to identify a worker. The AST guard in `tests/ui/test_v0795_worker_start.py` checks
  every `ui` module for direct connections from a thread to its worker.

</details>

<details>
<summary><strong>Reading a layout</strong></summary>

- Never call `itemAt(...)` or `itemAtPosition(...)` on a Qt layout. Use `ui/layout_items.py`:
  `layout_widgets`, `layout_entries`, `nested_layouts`, `is_spacer`, `grid_widget`,
  `form_row_widget`.
- Take a widget out of its row (`removeWidget` or `takeAt`) before you delete it, give it another
  parent or place it in another layout.

Why: Qt deletes a layout's item when its widget leaves, and PySide keeps the Python object it made
for that item. A `QThread` made later at the same address is then mistaken for the old item, and the
desktop ends with an access violation. `itemAt` makes such an object, and so does `addLayout` for
every item of a row that was filled first.

`tests/unit/test_v0865_layout_item_readers.py` fails on a direct read in `src`.
`tests/ui/test_v0865_layout_items.py` opens every Settings group and every page, and fails when an
object of a deleted item is left.

</details>

<details>
<summary><strong>Settings rows and informationals</strong></summary>

- Rule rows: `ui/curation_rule_0790_settings.py` (`CurationRule0790SettingsGroup`, after the earlier
  album-choice rule rows of `ui/curation_rule_settings.py`; the preferred spellings below Artist
  name spelling) and `ui/curation_rule_0791_settings.py` (`CurationRule0791SettingsGroup`, after
  them; it also holds the near-match, themes, split-single, bonus-disc and re-recording rows).
- Block rows: `ui/v0796a_settings.py`, `ui/v0796b_settings.py`, `ui/v0796c_settings.py`,
  `ui/v0797a_settings.py` (`WritePath0797aSettingsGroup` on four tabs),
  `ui/duplicate_quality_settings.py`, `ui/recovery_usage_settings.py`,
  `ui/operation_run_settings.py` (outage and restart resumes, runs a drain paused),
  `ui/rereview_settings.py` (duration mismatch, the two cover rows),
  `ui/representative_cover_settings.py` (`representative_generated_cover_text`),
  `ui/provider_rate_settings.py` (`provider_rate_research_share`),
  `ui/accuracy_engine_settings.py` (`research_embedded_identity_conflict`); `main_window` holds
  `approved_credit_spelling` beside the artist-name source.
- Group attributes: `ArtworkEditionSettingsGroup.country`, `PlexCheckSettingsGroup.va_scope` /
  `.va_convention`, `DuplicateCopiesSettingsGroup.reaudit_skip_tie_break` /
  `.reaudit_skip_truncated`.
- Informationals: `ui/setting_details/curation_rules_0790.py`,
  `ui/setting_details/curation_rules_0791.py`, `ui/setting_details/curation_rules_0792.py`,
  `ui/setting_details/production_fixes.py`, `ui/setting_details/production_fixes_0792.py`,
  `ui/setting_details/production_fixes_0793.py`, `ui/setting_details/v0796a.py`,
  `ui/setting_details/v0796b.py`, `ui/setting_details/v0796c.py`, `ui/setting_details/v0797a.py`,
  `ui/setting_details/artwork.py`, `ui/setting_details/plex_check.py`,
  `ui/setting_details/library_duplicates.py`.

</details>

<details>
<summary><strong>Desktop manifest</strong></summary>

- The desktop's `_build_file_manifest` mirrors the service: it reads
  `get_candidate_release_context` for reviewer positions, the decision's clears, the release and
  joint album credits, writes Various Artists for a VA release and records converged values
  (`_converged_approval_values`).

</details>

<details>
<summary><strong>SQLite update monitor</strong></summary>

- `ui/sqlite_updates.DesktopSqliteMonitor` is the desktop's monitor of the bundled SQLite package
  (the API server runs `SqliteUpdateMonitor`).

</details>

<details>
<summary><strong>The Help card (0.8.59)</strong></summary>

- `ui/help_panel.py` (`HelpPanel`) builds one page at a time in one column: a topic, a setting
  (one or two `SettingReference`s of a Settings row), the settings of a topic, or the Legend.
  `ui/help_widgets.py` holds its parts: `tile` (a packaged section or Settings group icon),
  `HelpCard` (a linked topic), `HelpValueRow` (a setting and its value now), `ChoiceCard`,
  `HelpFold` (its body built on first open), `HelpEdge` (the drag edge) and `ResultRow`. Every
  part names itself by `objectName`; `ui/guidance_theme.py` styles them from the v6 tokens.
- `HelpPanel._fit_page` lays out the answer and then the remaining cards at the available
  width before each part paints. Each shortcut and its action share one row, so a longer
  combination only takes space from its own description.
- What a page says first comes from `ui/help_cards.py`:
  - `TOPIC_CARDS`: per topic, the answer in one sentence, three things to know and the line its
    card shows elsewhere, written from the topic's Help intro and guide section. A topic without
    one reads its intro (`topic_card`). `tests/ui/test_v0859_help_card.py` fails when a topic has
    no card or a card holds a script name.
  - `setting_answer`: the informational's "What it decides" up to its first colon or sentence
    end, else the one-line summary.
  - `setting_values`: Now (the window's saved `UserSettings`, lent as `current_settings`), Default
    and Profile (`settings_presets.preset_value` of the chosen starting profile).
  - `plain_prose`: informational text without script names (see its docstring); the names stay
    in the folded **For scripts**.
- Building: `_render` builds the header, the answer and the values at once, and the rest
  (`_rest`) on the next event loop pass; `ensure_built()` finishes it at once (tests call it).
  The "Still unsure?" row is the page's tail: built with the first frame, kept last by `_add`. A
  page asked for while the panel is hidden is built when it shows, so the window builds no page.
  A style change (theme, Text size) builds the page again.
- Search: `help_topics.search_help_groups(query, scope=...)` returns `HelpSearchGroups` (topics,
  settings, keys). The panel runs it on a `TaskRunner` after a 90 ms pause in typing; a result
  for older words is dropped (`search_settled` tells tests when the rows answer the box).
  `page_scope` and `setting_scope` back the **This page** and **Focused** chips; the focused
  control comes from `GuidanceController._set_help_context`. A topic's search text
  (`HelpTopic.search_text`, about 90 ms for all of them) is built on the first search or by the
  warm-up the panel starts off the GUI thread when it first shows, never to show a topic.
- Width: `PANEL_WIDTH` (400) by default, `MIN_WIDTH` 360 to `MAX_WIDTH` 560 by `HelpEdge`, and at
  most the window's width less `WORKSPACE_ROOM` (720): the narrowest window gives Help 360.
  `width_changed` fires when the edge is let go; `GuidanceController.save_width` writes
  `HelpPanelStateRepository` (`ui-help-panel-v1`) on a `TaskRunner`, and the first `shown`
  reads it the same way. Interface state, not a setting.
- The Assistant hand-off: `assistant_requested(about)` → `GuidanceController.ask_assistant_about`
  → `AssistantHooks.ask_about_help`, which opens the Assistant (closing Help through
  `share_side_with`) and starts its question as "About <topic>: ". Help offers it only while
  `AssistantHooks.assistant_available()`.
- `KeyHint`, `HelpLink` and `full_guide_target` keep their 0.8.58 names; Review's hover card, its
  Why panel and the write confirmation import `KeyHint`.

</details>

<details>
<summary><strong>The Assistant side panel</strong></summary>

Read + propose, in five layers:

- `domain/assistant.py`: the settings' closed choices and labels, `endpoint_problem` and
  `model_name_problem` (shared by the settings model and the rows), and the provider-neutral
  conversation (`ChatMessage`, `ToolCall`, `ToolResult`, `ToolSpec`, `ProviderReply`,
  `TokenUsage`, `AssistantError` with a plain message).
- `providers/assistant_clients.py`: `AssistantProvider.send(ProviderRequest)` and three small
  clients over `UrllibTransport` (no SDK): `ClaudeProvider` (Messages API, `anthropic-version`
  2026-10-21, streamed server-sent events parsed after the body ends so a long answer never meets
  the 60-second per-read timeout; every content block, thinking blocks and their signatures
  included, is kept in `native` and sent back unchanged; effort `medium`; top-level
  `cache_control`; `fallbacks: "default"` with beta `server-side-fallback-2026-07-01` for Sonnet
  and Opus), `OpenAICompatibleProvider` (chat completions, streamed, `include_usage`) and
  `OllamaProvider` (`/api/chat`, newline-delimited JSON). The two configurable endpoints are a
  `LocalMirrorOrigin` each. A 180-second deadline is folded into the request's `is_cancelled`;
  nothing retries; HTTP statuses map to `AssistantError` kinds without response bodies or keys.
- `application/assistant_tools.py`: `ASSISTANT_READ_OPERATIONS` (the allow-list),
  `AssistantToolbox.call_operation` (any operation outside the read allow-list raises
  `AssistantRefusal`), the tool table (`TOOL_SPECS`: library search, albums, track details and
  proposals, Review queue, progress, statistics and trend, recent changes, duplicates, settings,
  and `prepare_proposals`), track and album references (`t12`, `a3`) instead of paths, the privacy
  filter (`redacted`) and `bounded_json` (12,000 characters, longest list cut first, with a note).
  `prepare_proposals` only offers: it asks a `ProposalSink` whether Deep Research of at most 250
  exact tracks could start (`ProposalCheck`; the sink has no way to start it) and tells the model
  `OFFERED_NOT_STARTED`; a refusal is returned to the model and nothing is offered.
  `prepare_apply_preview` takes one track reference and calls the existing `review.apply.preview`
  for its selected, approved candidate with the filename locked. The typed window result holds the
  confirmation ID, backup path and approved values. Chat gets the track reference and status.
  The confirmation card uses the regular write dialog and passes the ID to the existing Apply
  executor. Starting a new question or chat expires the previous card.
- The named genre, saved Review cover and approved duplicate swap tools also return a window-only
  preview and give the model a count and status. The genre repair shares the existing planner and
  executor, uses stored evidence and binds the current path. The cover dialog displays the held
  image and rechecks the saved decision before passing the exact confirmation to Cover Only. The
  duplicate dialog shows each restore and recycle effect and executes the exact approved keys.
  The artwork executor retains the backup and refuses any separate source repair for this card.
- `application/assistant_chat.py`: `AssistantChat.ask` (at most `MAXIMUM_ROUNDS` = 8 model calls;
  the seventh round's results ask the model to answer; a last unanswered tool call gets a "not
  run" result so the history stays valid; a failed turn is removed again; `usage` keeps the tokens
  spent) and `SYSTEM_PROMPT` (authority, plain text, Settings labels, no rule codes).
- `application/assistant_setup.py`: `readiness` (the panel's setup steps), the key store
  (`KeyringAssistantKeys` behind `ASSISTANT_KEY_REFERENCES`; `key_store_factory` is replaced by an
  autouse fixture in `tests/conftest.py`, so tests never touch the credential store),
  `build_provider`, `privacy_line`.
- `ui/assistant_panel.py` (the view) and `ui/assistant_controller.py` (`AssistantController`:
  questions on a `TaskRunner`, `AssistantCancellation`, the `_ProposalBridge` that asks the window
  on the GUI thread whether the research could start for a waiting worker, the offer card
  (`assistant_panel.ProposalCard`: Start Deep Research, Not now; states offered, started, finished,
  declined, expired) and `start_offer`, which checks again and starts the research only on the
  click (a newer offer or a new chat expires the current one), `DatabaseConsentStore` over
  `db/ui_state_repository.AssistantPrivacyRepository` (`ui-assistant-privacy-v1`), one side panel
  with Help through an event filter). `MainWindow` lends an `AssistantHost`
  (`_assistant_context`, `_check_assistant_research` and `_start_assistant_research` over one
  `_assistant_research_plan`, `_show_assistant_tracks_in_library` and the other links) and keeps `_assistant_runner` / `_assistant_cancellation` so the thread release
  finds them; `closeEvent` calls `AssistantController.shutdown`.
- `ui/assistant_settings.py`: the Providers tab's Assistant rows and the key row;
  `ui/setting_details/assistant.py`: their informationals.
- `library.albums.list` (`application/library_albums.py`) and the `text` argument of
  `library.inventory.list` are the reads the Assistant added to the catalogue; the chat itself is
  the desktop-only interaction `assistant.chat`.

## Runs that lose an answer

While the background server holds writing, a page starts, continues and stops its runs there. An
answer can get lost while the run goes on and changes files. This window reads the same database, so
it looks there before the page says anything (0.9.10). `ui/tool_server_service.py` is the one place
for it:

| Call | Refused or without an answer |
|---|---|
| `start_run(service, operation, arguments)` | Without an answer only: the newest run since then with the same `confirmation_id`, or with exactly the same arguments when it has none. |
| `continue_run(service, run_id)` | The run, unless it still waits for Continue. For an interrupted run, the run that continues it. |
| `stop_run(service, run_id, "pause")`, `"cancel"` | The run, when it has ended or has already been paused or cancelled. |

- When there is no such run, the error stays and so does what the person chose. Nothing is started a
  second time. A reason never shows the number of a run.
- `service` is this window's `AutomationService`, or `ServerRuns` (and its subclass
  `ToolServerService`) for the server. `ServerRuns.get_operation_run` reads the database while the
  server is away, so the page sees the end.
- `CheckupJob`, `OperationRunJob` and the audio pages use the three calls. So does each new page:
  `tests/ui/test_v0910an_answers.py` reads the source and refuses a call around them. The older pages
  that it lists get the same look from `ToolServerService`.

## Home reads

`ShellWiring` publishes library totals, recent activity, trends, album counts and quality
checks as their background reads finish. A single Home reader keeps these inventory and
journal reads in order. The existing status reader handles the runtime and configuration.
The automatic Review queue preload follows Home's first paint and library read. Opening Review
can start its read immediately.

The desktop prepares Your decisions and Library quality in stages as Home opens, then arranges
their columns. Recent activity keeps its visible row budget and prepares new rows across
event-loop turns. Running and next publishes its runtime ahead of the longer decision and
configuration reads. For visible tag batches, Home checks the stored Boolean Fill marker
by run ID. No argument document leaves SQLite. The marker selects a label and a count
unit only. The writer still requires the confirmed plan. Configuration groups and new
job cards also draw in separate turns.
Home transfers an album index to Albums when Albums can use it, and computes the cover totals
in the worker. Recent activity transfers its Undo information with the rows.

A refresh supersedes queued reads. Changing the trend period queues the latest trend read
without repeating the remaining sections. A hidden Home retains the completed section values
for its next visit. Closing the window discards pending results.

## The Albums view

The shared album index, cover summaries and classifications store scalar tuples. CPython can
exclude these values from cyclic collection. Home counts directly from the index. Albums keeps
the sorted and filtered values and creates a named record when a tile, detail or action reads it.

- `application/album_index.py`: `read_album_index` (one `SELECT` of the Library's tracks, only
  the columns stored before the 3.5 KB fingerprints, grouped in memory with the cyclic
  garbage collector paused on the main thread only (the collector is global: re-enabled from a
  worker, that worker ran the next collection); the album key is `library_albums`' and the
  cover write's),
  `read_album_facts` (the Review and identification counts, Check cover through
  `marked_cover_commits` at its 2,000 maximum, each marker mapped to its album by its
  `inventory_record_id`, and the pending cover retries, Approved, and the
  cover facts' summary through `cover_facts` once any track has facts), `album_states` and
  `BADGE_ORDER` (one badge by precedence), `why_flagged`, `AlbumSelection` (filters, counts and
  sorts in memory; each order, selection, count and one-track count computed once),
  `album_document` (the operation's album).
  `library.albums.list` is a page of `AlbumSelection.select`.
- `application/cover_facts.py` (the cover facts, below): the Albums view reads only
  `cover_facts_coverage` and `summarize_album_covers`; `MainWindow.open_cover_facts_dialog` (Read
  cover facts…) and `MainWindow.cover_facts_changed` (the view reads the facts again) are the
  window's side.
- `ui/albums_view.py` (widgets: `AlbumsView`, `AlbumsModel`, `AlbumTileDelegate`,
  `AlbumsGridView`, `AlbumsTableView`, `AlbumDetailsPanel`), `ui/albums_controller.py` (below),
  `ui/albums_styles.py`, `ui/albums_settings.py` and `ui/setting_details/albums_view.py`. The
  view's choices are `AlbumsViewStateRepository` (`ui-albums-view-v1`).
- `ui/albums_controller.py`:
  - `AlbumsController`: reads on a `TaskRunner`, each read also classifying its result into an
    `AlbumSelection` with the view's first order and counts on the worker (`prepare_selection`,
    `_Prepared`; used when the index, facts, rules and applied keys still match); Home's index
    taken over by `offer_index` (while the view is hidden it is classified on the worker when the
    view is next shown, `_start_classify`); `mark_stale` from `LibraryPage.refresh_summary` (not
    from a track-table filter); `cover_facts_changed`; the actions through `AlbumsHost`.
  - `AlbumThumbnails`: two lanes, a disk cache `album-thumbnails` in the cache folder and 600
    pixmaps in memory.
- The grid fills its width: `AlbumsGridView.fit_grid` (on resize and on a font or style change)
  sets a grid size of the row's width over its columns, the delegate's `sizeHint` makes each item
  its whole cell and the tile is painted centred in it.
- `LibraryWorkspace.install_albums_view` adds the page; `library_view_changed` /
  `library_view_chosen` follow the switch. `closeEvent` calls `AlbumsController.shutdown`.
- MainWindow's path-taking forms the view uses: `_open_research_for_paths`,
  `_open_deep_research_for_paths`, `_show_paths_in_review`, `_show_album_tracks_in_library`,
  `_albums_recycle` (the Tracks button's `_start_recoverable_library_delete`),
  `_open_cover_only_dialog(scope=, stand_in=)`, `_open_folder_art_for`, `open_albums`.
- Tests: `tests/unit/application/test_v08xav_album_index.py`,
  `tests/unit/automation/test_v08xav_albums_interfaces.py`, `tests/ui/test_v08xav_albums_view.py`;
  synthetic albums in `tests/albums_fixtures.py`.

Tests: `tests/unit/providers/test_assistant_clients.py`,
`tests/unit/application/test_assistant_{tools,chat,setup}.py`,
`tests/unit/application/test_v08xi_assistant_profile.py`,
`tests/unit/automation/test_v08xi_assistant_{reads,settings_interfaces}.py` and
`tests/ui/test_v08xi_assistant_panel.py`; every one uses fakes, never a real provider.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Automation service and transports](automation-service.md) · Next: [Database, migrations and retention](database.md)
