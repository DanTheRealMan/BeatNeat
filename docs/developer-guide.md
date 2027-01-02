# Developer guide

This guide is the starting point for anyone who changes BeatNeat's code: external developers,
reviewers and AI coding agents. It explains how the application is put together, where each
concern lives, how data flows from a folder of music files to a verified write, which conventions
keep that flow safe, and how to add an operation, a setting, a rule or a migration. The second half
is a subsystem reference with the technical detail of every mechanism, folded so the page stays
scannable.

> [!IMPORTANT]
> Code, tests, `pyproject.toml`, `uv.lock`, the migrations and `.github/workflows/ci.yml` are the
> source of truth. When this guide and the code disagree, the code wins; fix the guide in the same
> change.

Back to the [documentation index](README.md).

Library folder buttons narrow the display with an indexed path range in
`InventoryFilter.folder`. The scan checkboxes remain the scan controller's selection.
The inspector follows selected records, and Edit tags still sends only changed fields.
The editor counts distinct fields across the form, numbering and queued actions. The
selection bar reserves room for Identify and, when the selection has pending proposals,
Show in Review. Button availability still comes from the Library action controller.

The Library selection inspector uses `db/selection_facts.py` for three successive aggregate
reads on one snapshot. The list in `ui/library_selection_details.py` uses a separate reader
and the table's ordered IDs. Select all passes a filter and exclusions for totals, while
each list read fetches at most 100 indexed records. Changing the selection interrupts the
previous reads and invalidates their replies.

See [large Library selections](developer/library-limits.md) for the limits that still
affect whole folders, the difference between a selection and a page, and scale tests.

The [developer language trial](developer/language-trial.md) explains message extraction,
offline catalogs, checks and the draft safety glossary. It shows how to capture
setup, Home, Library, Activity, navigation, Review details and shared confirmation
controls in both themes. It also covers local date and number formatting and the
column IDs that keep saved layouts usable across languages. Use the same trial to
check Why statements against stored evidence, the Tools and Duplicates workflows,
and Analytics charts and filters. Keep operation IDs, selected values and job
states independent of the translated captions.

Analytics uses a page ID for links, exports and navigation history. The desktop groups the
eleven metric pages by `AnalyticsTab.group`, also returned by `analytics.catalog`. Accuracy
joins Health under Quality. Genre explorer builds its own views on first use. To link to a
page, call `AnalyticsWorkspace.show_tab` with the page ID. It selects both rows before
starting the read and notifying history.

Each Analytics card and headline uses the reader's `MetricResult.filtered` flag, also in
`analytics.metrics`. Keep it in step with `MetricSpec.filtered` in the catalog. The desktop
requests a track count in the same read as the figures, so a track with two selected genres
counts once. Genre explorer reuses that count or requests it on a worker. Changing pages
only disables or enables the controls for Accuracy. It never changes the filter selection.

## Display name and library identity

Use `APP_NAME` for display. Use `platform_paths` for the versioned library and its cache.
Setup and the application share the standard-library selector in `data_folders.py`. The
reader lock spans selection through shutdown. Verify Windows paths on the open files and
an exclusive probe. A saved folder decision applies only to coexisting libraries.

The exported playback client includes the same bounded parser from `file_locations.py`.
For a choice between libraries, the selector opens a live or interrupted WAL read-only,
including committed frames, and defers a pending rollback. A broken parent junction
stops every starter before an empty folder can be created. The automatic marker includes
a reason and a random identifier. With two folders but no history or settings, a real
start records the new folder with the existing `one_settings` form so older clients
can read the default. Pure reads never save a choice. When both folders have settings
and no history, only the desktop asks. A reset names the main choice file, since
removing a later answer alone would restore the automatic choice.
Home checks the alternate library on a worker after
first paint. A request or dismissal belongs to that exact marker. A desktop answers
under the exclusive location lock before taking its lifetime reader lock. The answer is
published without replacement and supersedes only the matching automatic marker.

The optional move uses the desktop-only interaction `settings.library_data.move`.
An open desktop with one old library can arm a one-time question in
`application/data_move_start.py`. A request belongs to the two paths and program
version. Normal starts check file names. Skip the question during guided setup,
upgrades, restores and the first-start guide. Later keeps it off until the user asks
again in Settings. A request alone grants no permission to move.

Before taking its reader lock the desktop can show both paths, known older launchers
and the last complete backup. Only a fresh confirmation lets `application/data_move.py`
repeat the preview under the exclusive lock and rename the closed versioned folder.
Require the same local volume, the current schema, matching library identity, no
pending work or SQLite sidecars, and a rename that cannot replace another entry.
The optional backup uses the database backup service plus reviewed covers and saved
state. The move itself copies nothing and leaves unversioned siblings alone.

Before copying, `application/incomplete_move_backup.py` records the library, parent
and staging directory identities and pairs the note with a marker in the copy.
The review in Settings or the startup window lists verified local copies. Its worker
rechecks the identities, names, sizes and content digests before recycling a selected
folder. A stopped rename can be reviewed again. There is no permanent delete fallback.

On a full drive, the move reports the upper bound for its location notes in bytes.
The file system also needs space for directory entries. Its exact cost varies by
drive. **Back up first** counts the database, saved files and copy marker on the
backup drive. The library drive needs room for small backup records too. If a
write fails, check free space again on the affected drive. After a rename, keep
the actual destination and recovery instructions in the message.

On Linux use an exchange where supported. Otherwise publish the prepared text at the
old name immediately after renaming the folder. Readers can finish the protective
step after an interruption. Only an exact notice and matching moved library allow
Move back. Managed paths translate on read in either direction. Keep every saved path,
including those needed for Undo. The desktop records the result in Activity on arrival
using the same operation ID if interrupted after committing it.

For desktop/server compatibility, keep new operations off `COMPATIBLE_READS` until they are
proved read-only on both versions. Even a query submitted as a run writes a run record.
The version check is additional to authentication and the writer lease.

Run `uv run python scripts/rename_tooling.py check` for remaining legacy spellings.
The check includes tracked filenames, UTF-16 text with a byte-order mark, Python
literal joins and f-strings, and wrapped paragraphs with emphasis or inline markup.
Review these matches by hand. The rewrite command only changes single, literal
display names in editable UTF-8 text.
Document each stable identifier in `scripts/rename_allowlist.toml`. The developer reference says
[which names stay and how saved keys move](developer-reference/providers-and-network.md#saved-keys).

Run `uv run python scripts/build_brand_assets.py --write` to rebuild the packaged artwork,
the guide website's icons and both 1280 × 640 GitHub social previews offline. Use `--check`
to compare them with their sources. Upload either [Midnight](images/beatneat-preview.png) or
[Daylight](images/beatneat-preview-light.png) in the repository settings.

## Contents

- [Quick start for developers](#quick-start-for-developers)
- [Architecture at a glance](#architecture-at-a-glance)
- [Tech stack](#tech-stack)
- [Repository map](#repository-map)
- [Data flow](#data-flow)
- [Runtime data and write availability](#runtime-data-and-write-availability)
- [Conventions](#conventions)
- [Extension points and how-tos](#extension-points-and-how-tos)
- [Database and migration policy](#database-and-migration-policy)
- [Testing pointers](#testing-pointers)
- [Rules that must persist](#rules-that-must-persist)
- [Safe troubleshooting](#safe-troubleshooting)
- [Subsystem reference](#subsystem-reference)
- [Reference tables](#reference-tables)
- [Related documents](#related-documents)

## Quick start for developers

### First session

From a clean clone, in Git Bash or another POSIX-compatible shell:

```bash
git status --short
git branch --show-current
git log -5 --oneline
uv sync --frozen
uv run pytest -q -p no:cacheprovider tests/test_bootstrap.py
uv run beatneat --version
uv run beatneat --help
```

Then:

1. Read [`AGENTS.md`](../AGENTS.md) and the documents relevant to the change.
2. Trace definitions, usages, sibling call paths and existing tests before editing.
3. Check [`project-status.md`](project-status.md) and the open GitHub Issues.
4. Write a failing regression test for every behavior change.
5. Use temporary synthetic media for anything that writes.
6. Run focused tests, then neighboring tests, then the gates in
   [`testing-ci-release.md`](testing-ci-release.md).
7. Regenerate the generated documents your change affects (see
   [Generated documents](#generated-documents)).
8. Inspect the final diff and report what actually ran.

> [!WARNING]
> On a harness that injects Python state, clear `PYTHONPATH`, `PYTHONHOME`, `VIRTUAL_ENV` and
> `PYTEST_DISABLE_PLUGIN_AUTOLOAD`. Otherwise an apparently fresh virtual environment can import
> packages from the host agent.

> [!CAUTION]
> The application database (`inventory.sqlite3`), its History, the logs and the backups hold
> absolute media paths and private library state. Never inspect them, copy them into the repository
> or attach them to an issue without the user's explicit consent. The user-facing diagnosis commands
> in [`user-guide.md`](user-guide.md) read that database on purpose, so they do not belong in an
> onboarding checklist.

### Baseline

| Item | Value | Where it comes from |
|---|---|---|
| Package version | `0.9.13` | `pyproject.toml`, `src/beatneat/__init__.py` |
| Python | `>=3.12`; CI and releases use 3.12.10 | `pyproject.toml`, `.github/workflows/ci.yml` |
| Package manager | uv 0.12.1 with the committed `uv.lock` | `.github/workflows/ci.yml` |
| Schema head | `0213_duplicate_entries` (177 Alembic revisions) | `src/beatneat/db/migrations/versions/` |
| Settings-profile schema | `mp3-cleaner-settings-profile-v119` | `application/settings_profile.PROFILE_SCHEMA` |
| Deep Research resolver | `42-identification-fixes` | `application/deep_research_service.DEEP_RESEARCH_RESOLVER_VERSION` |
| Automation operations | 688 catalog entries | `automation/service._CAPABILITIES` |
| Minimum SQLite | 3.37.2 | `db/sqlite_library.MINIMUM_SQLITE_VERSION` |

Query Git and GitHub for the current commit, tree, CI runs, tags, releases and issues; do not infer
them from this page.

## Architecture at a glance

BeatNeat is a local, signal-first library workbench for MP3, M4A/audio-MP4, FLAC, Ogg Vorbis, Ogg Opus,
APE, MP2, WMA, AIFF, WAV, WavPack, Musepack, DSF, DSDIFF, and Matroska and WebM audio files. A PySide6 desktop shell and three automation
transports (CLI, HTTP API, MCP)
sit on one shared automation service. Below it, application services orchestrate pure domain rules,
SQLite persistence and adapters for audio files, the filesystem and online providers.

```mermaid
flowchart TB
  subgraph clients["Clients"]
    UI["Desktop UI<br/>ui/"]
    CLI["CLI<br/>cli.py"]
    HTTP["HTTP API<br/>automation/api.py"]
    MCP["MCP server<br/>automation/mcp_server.py"]
  end
  SVC["AutomationService<br/>automation/service.py<br/>catalog, invoke, activity, runs"]
  OPS["Operation modules<br/>automation/*_operations.py"]
  APP["Application services<br/>application/"]
  DOM["Domain rules<br/>domain/"]
  DB[("SQLite<br/>db/")]
  AUD["Audio adapters<br/>audio/"]
  FS["Filesystem<br/>filesystem/"]
  PRV["Providers<br/>providers/"]
  UI --> SVC
  UI --> APP
  CLI --> SVC
  HTTP --> SVC
  MCP --> SVC
  SVC --> OPS
  SVC --> APP
  OPS --> APP
  APP --> DOM
  APP --> DB
  APP --> AUD
  APP --> FS
  APP --> PRV
```

### Layer rules

| Layer | Owns | Must not |
|---|---|---|
| `domain/` | Immutable values and policy: scope, naming, identification, release rules, curation rules, duplicate and Plex rules | Import Qt, open a database session or do provider I/O |
| `application/` | Use cases: services, workflow boundaries, cancellation, transactions, recovery, projections | Render widgets or parse transport requests |
| `automation/` | The capability catalog, dispatch (`AutomationService.invoke`), operation modules, activity, operation runs, and the HTTP, MCP and CLI adapters | Duplicate business or safety logic in a transport |
| `db/` | Engine, models, repositories, migrations, triggers, append-only journals, the writer lease | Trust a Python-only check where a trigger must also refuse raw SQL |
| `audio/`, `filesystem/`, `providers/` | External side effects behind validated adapters | Decide policy |
| `ui/` | Paged views, workers, dialogs, settings rows, in-app documentation | Mutate state from a worker thread or treat a disabled button as a safety boundary |

Saved-view validation lives in `domain/saved_views.py`. The application service runs the ordered
projection and CSV export. Its repository stores namespaced preferences in `app_settings` and
checks the previous revision when changing or removing a view. The automation adapter carries
the same view document, IDs and revisions across transports.

### Product model

```text
explicit scope -> discovery -> tag and audio inspection -> Chromaprint fingerprint
-> opt-in provider lookup -> persisted candidates and evidence -> Review decision
-> separate exact execution authorization -> backup, stage, verify, promote
-> projection and commit -> restart-safe recovery or Undo
```

- Scan, inspection, fingerprinting, identification, Review decisions, cohort and duplicate
  analysis, History and diagnostics never write source media.
- Every media write goes through a transaction service: metadata and path Apply (single file or
  bounded bulk), artwork embedding, filename-only renames, conversions, repairs and recoverable
  removals. Each needs current Review context or a bound preview, exact source identity, explicit
  confirmation, durable intent, no-replacement promotion, append-only events, projection,
  and an independently validated Undo. Content changes require a verified backup and staging
  copy. A whole-library Rename can move eligible songs without copying them.
- `application.recovery_capacity.assess_recovery_capacity_for` enforces the saved response
  even for a tool that can only use the usual folder. `automation.tool_recovery` can rebuild
  a whole preview using the checked second folder before confirmation. The preview reports
  `recovery_notice` and binds both paths and the destination directory identity to the
  confirmation. Never switch destinations inside an existing plan or retry a write.
- Uncertainty is a valid outcome. A missing `fpcalc`, credential, network or piece of evidence is
  shown as blocked, retryable, failed, no-match or unresolved, never as success.
- Full Auto's pre-research Plex lane is narrower than its post-research lane: a readable source
  with a specific embedded Artist may repair only the Plex track artist before release research.
  Album Artist, Album, album-parent consolidation and artwork require canonical release authority.
  Local artist/album similarity is not release authority, and an exact song-titled MusicBrainz
  Single/EP search result is chronology evidence only until it is classified as a primary Album
  release group.

## Tech stack

| Area | Technology and role |
|---|---|
| Language and runtime | Python 3.12+, strict mypy (`platform = "win32"`) |
| Desktop UI | PySide6 6.12 (Qt): accessible, high-DPI, reduced-motion-aware shell |
| Media tags | Mutagen 1.48: ID3, MP4 atoms, FLAC/Vorbis comments, APEv2 and ASF, with unrelated-tag preservation and audio-digest verification |
| Fingerprinting | External Chromaprint `fpcalc` 1.6, argument-list subprocess |
| Audio tools | External `ffmpeg`/`ffprobe` for conversions, decoding checks and audio-quality analysis |
| Persistence | SQLite in WAL mode (the bundled `pysqlite3` by default), SQLAlchemy 2.1, Alembic 1.20 |
| Validation and settings | Pydantic 2, pydantic-settings, `SecretStr` boundaries |
| Paths and runtime data | platformdirs: versioned data, cache and log folders |
| Credentials | OS keyring through `keyring`; the database stores opaque `keyring:` references only |
| Logging | structlog with rotating JSON-lines files and recursive redaction |
| Automation | FastAPI and Uvicorn (HTTP API), the `mcp` package (MCP server), argparse (CLI) |
| Providers | AcoustID, MusicBrainz (or a self-hosted mirror), Wikidata, Discogs, Apple and Deezer public catalogs, Cover Art Archive, optional keyed artwork sources, Plex |
| HTTP and security | A purpose-built bounded HTTPS transport: DNS classification, address pinning, TLS/SNI checks, redirect validation |
| Optional add-on | `faster-whisper` speech recognition (`uv sync --frozen --extra speech`) |
| Local file locking | The default install includes `filelock` to guard list layout saves and database restore staging |
| Plugins | wasmtime 51.0.0, the optional `plugins` add-on (`uv sync --frozen --extra plugins`), runs each plugin as a WebAssembly component; `cryptography` 51.0.1 checks their Ed25519 signatures |
| Build | uv lock, sync, run and build; Hatchling 1.33.0 |
| Tests | pytest 9, pytest-xdist, pytest-qt, pytest-timeout, Coverage.py branch mode |
| Static and security checks | Ruff, strict mypy, Bandit, pip-audit |
| Packaging | PyInstaller 6.22 one-folder build and a per-user Inno Setup installer |
| Architecture graph | Graphify, built locally into `graphify-out/` on request (ignored by Git) |
| CI | GitHub Actions on hosted Linux runners or a [configured private pool](testing-ci-release.md#linux-ci-runners), with pinned Python, uv and action revisions |

`uv.lock` is authoritative for exact versions. Do not copy versions from prose into constraints.

## Repository map

```text
.github/workflows/ci.yml        pinned CI with 19 public or 12 private test groups, quality gates and artifact verification
.github/ci-test-durations.json  local and private test timings
.github/ci-public-durations.json  public runner timings for the split groups
AGENTS.md                       entry point for AI coding agents
CONTRIBUTING.md                 contribution workflow
CHANGELOG.md                    version history
docs/                           user, developer, safety, automation, status and UI documents
  ui/                           design target and interaction contract
packaging/windows/              PyInstaller spec, Inno Setup script, version resource
scripts/                        release, CI, generator, benchmark and measurement scripts
src/beatneat/
  __main__.py, cli.py           entry point, desktop launch, diagnostics and automation commands
  config.py                     AppPaths, AppSettings and the validated UserSettings
  logging.py, security.py       structured logging and redaction boundaries
  domain/                       pure rules and values
  application/                  services, transactions, recovery, projections
  automation/                   the shared service, operation modules and transports
  db/                           engine, models, repositories, journals, migrations
  audio/                        format registry, readers and writers, codecs, fpcalc adapter
  filesystem/                   iterative discovery, path identity, long paths
  providers/                    HTTP transport, credentials, caches, metadata and artwork gateways
  ui/                           Qt bootstrap, themes, workspaces, workers, dialogs, settings
  assets/                       icons and theme-aware documentation diagrams
tests/
  unit/                         pure and bounded component tests (mirrors src/ packages)
  integration/                  SQLite, service, recovery and composition tests
  ui/                           pytest-qt workflows and accessibility
  performance/                  scale proofs (marker `performance`)
```

### Package map

<details>
<summary><strong>What lives where, package by package</strong></summary>

| Package | Main modules and what they do |
|---|---|
| `domain/` | `scope`, `analytics` (Analytics filters and drill-down facets), `pipeline`, `identification`, `upload_labels` (video labels in file names), `naming`, `metadata`, `cohort`, `duration`, `album_title`, `artist_credit`, `artist_names`, `genre`; release and album rules (`release_match`, `automatic_album_guards`, `release_identity`); the curation-rule sets; duplicate rules (`duplicate_copies`, `duplicate_albums`, `duplicate_playlist_target`); Plex rules (`plex_artist_merge`, `plex_artist_repair`, `plex_agent_identity`, `plex_album_duplicates`, `plex_playlist_carry`, `plex_user_data`, `various_artists*`); content (`content_class`, `source_damage`, `audit_currency` (whether a saved integrity verdict is today's), `placeholder_tags`, `cover_keywords`, `representative_cover`); `path_limits`, `transient_errors`, `lossless_conversion`; `assistant` (the Assistant's choices and conversation types); `ai_evidence` (the AI research report's and cover reading's prices, budgets, dossier and parsers); `why` (a proposal's structured why and the plain-words guard) |
| `application/` | Scanning (`scan_service`, `stale_inventory`, `library_boundaries`, `volume_reachability`); identification and research (`fingerprint_service`, `identification_service`, `deep_research_service`, `release_policy`, `proposal_quality`, `accuracy_engine`, `discogs_proof`, `credit_model`, `fingerprint_edit_album`: a fingerprint-confirmed edit's parent album; `evidence_confidence`, `evidence_confidence_fit`, `evidence_confidence_model` and `evidence_confidence_refresh`: a proposal's calibrated confidence per field from its independent kinds of evidence; `album_rules_version`: when tag-confirming fingerprint matches are researched again; `research_failure_memory`: research that keeps failing waits; `why_rules` and `why_builder`: one registry of the fragments of a proposal's sentence and the structured why built from it); processing (`library_processing`, `batch_planning`, `hold_memory`, `phase_timing`); writes (`metadata_mutation`, `bulk_metadata_mutation`, `artwork_mutation`, `filename_rename`, `mutation_plan`, `write_readiness`, `path_readiness`, `over_long_paths`: paths too long to write, `tool_run_activity`: Activity's rows of files a run left out); recovery (`transaction_recovery`, `file_recovery`, `artwork_recovery`, `bulk_file_recovery`, `recovery_attention`, `recovery_capacity`, `recovery_usage`); artwork (`artwork_service`, `folder_art`, `representative_artwork`, `reviewed_cover_store`, `cover_renditions`); duplicates (`duplicate_service`, `duplicate_copies`, `duplicate_albums`, `duplicate_recycle`, `exact_duplicate_service`); Plex (`plex_integration`, `plex_check`, `plex_artwork`, `plex_health`, `plex_backup_user_data`, `plex_backup_logs`); conversions and repairs (`lossless_conversion`, `truncated_frame_repair`); audits (`audio_integrity`, `audio_quality`, `credits_audit`, `release_id_audit`, `stale_frames_audit`, `track_totals_audit`, `library_coverage`, `library_manifest`); library integrity (`library_history`, `backup_comparison`, `manifest_check`, `manifest_schedule`, `genre_loss`); statistics (`library_statistics`: the library statistics snapshots; `library_analytics`: the Analytics figures and Home's library health); the Assistant (`assistant_tools`: the read-only allow-list and the propose path, `assistant_chat`, `assistant_setup`); AI evidence (`ai_evidence`: settings, hard-track selection, the dossier and the read side for Review and research; `ai_evidence_runs`: the research report and cover reading runs with their budgets); `library_albums` and `album_index` (the Albums view's index; `cover_facts`, the cover facts' contract); maintenance (`database_maintenance`, `database_retention`, `backup_retention`, `cache_maintenance`, `sqlite_updates`, `update_check`, `update_schedule`); the desktop Home's overview (`home_overview`) and the plain names and units of runs (`run_names`); Activity's rows (`activity_feed`, over `db/activity_repository`) and the Tools badges (`tool_states`); `settings_profile`, `rule_conflicts`, `uat_seed` |
| `automation/` | `service.py` (`AutomationService`, `_CAPABILITIES`, `invoke`), `api.py` (FastAPI app), `mcp_server.py` (typed MCP tools and `operation_call`), `interface_map.py` (route and tool exceptions), `runs.py` and `runs_client.py` (operation runs), `activity.py`, `access.py` (tokens), `lanes.py` (research and write lanes), `writer_readiness.py` and `drain_client.py`, `playback_*` (local playback), and one `*_operations.py` module per feature family (Plex, duplicates, credits, release ids, repairs, tranches, reviewer decisions, audits) |
| `db/` | `engine.py`, `sqlite_library.py` (bundled or Python SQLite), `sqlite_uri.py`, `models.py`, `migrations/`, one repository per aggregate (`*_repository.py`), `media_repair_journal.py` and `plex_repair_journal.py` (declarative append-only journals), `writer_lease.py`, `rehearsal.py`, `undo_eligibility.py` |
| `audio/` | `formats.py` (the format registry), `media.py` (facade and content sniffing), `id3_reader`/`id3_writer`, `mp4_reader`/`mp4_writer`, `flac_media`, `ogg_media`, `ape_media`, `asf_media`, `tag_preservation`, `user_frames`, `album_frames`, `fingerprint` (fpcalc), `lossless_codec` (ffmpeg), `sound_engine` (the Sound workshop), `sound_comparison` (listening), `sound_filters`, `ffmpeg_abilities`, `mp2_conversion`, `riff_mp3`, `mpeg_duration`, `quality_analysis`, `playback`, `synthetic_media` (test fixtures) |
| `filesystem/` | `discovery.py` (iterative scoped discovery), `path_identity.py` (path keys, never `resolve()`), `long_paths.py` |
| `providers/` | `http.py` (bounded transport), `credentials.py`, `credential_health.py` (keys a provider rejected and the pause), `cache.py`, `acoustid`, `musicbrainz` (+ mirror, works, bands, track credits, artist profile), `wikidata`, `discogs*`, `itunes`, `deezer`, `coverartarchive`, `artwork*`, `local_artwork`, `reviewer_artwork`, `generated_cover`, `representative_sources`, `wikimedia`, `catalog_search`, `original_album`, `assistant_clients` (the Assistant's Claude, OpenAI-compatible and Ollama clients), `ai_evidence_clients` (the AI evidence's Claude web-search and vision requests and Ollama's, on the Assistant's layer) |
| `ui/` | `app.py` (bootstrap), `main_window.py` (the shell: builds the workspaces, holds their shared state, runs the jobs; its groups of slots live in `WindowController`s, `window_controller` being the base: the pages `review_page` and `library_page`, `review_queue_controller`, `review_selection_controller`, `review_fields_controller`, `reviewer_decisions_controller`, `review_approvals_controller`, `review_apply_controller`, `artwork_lookup_controller`, `artwork_apply_controller`, `library_actions_controller`, `scan_controller`, `fingerprint_controller`, `identification_controller`, `library_processing_controller`, `full_auto_controller`, `audio_tools_controller`, `filename_rename_controller`, `library_delete_controller`, `look_alikes_controller`, `plex_sync_controller`, `tools_wiring`, `settings_controls`, `settings_form`, `backup_controls`, `maintenance_controller`, `history_controller`, `writer_lease_controller`, `navigation_controller`, `job_surface_controller`, `assistant_hooks`; the jobs on `window_jobs` (`WindowJob`, `JobController`); the shared Review selection in `review_selection_state`; its workers in `background_workers`, Library's model in `inventory_table_model`, small widgets in `window_widgets`, Review's predicates and records in `review_items` and `review_records`, shared text in `window_text`; [developer/main-window-map.md](developer/main-window-map.md) says where each part is), workspaces (`home_workspace` with Running and next in `home_running`, `home_running_styles` and `home_run_controls`, `library_workspace` with `library_theme` and the Albums view (`albums_view`, `albums_controller`, `albums_styles`), `review_workspace`, `duplicates_workspace` with `duplicates_presenter` and `duplicates_controller`, `tools_workspace`, `activity_workspace`, `history_workspace` (Activity's journal), `settings_workspace` with `settings_layout` (the one table of groups, sections and essentials), `settings_rehome`, `settings_marks`, `settings_tracking` and `settings_styles`, `documentation_workspace`, `analytics_workspace`), the charts (`charts`, `home_health`, `analytics_styles`), the Assistant side panel (`assistant_panel`, `assistant_controller`, `assistant_settings`), the shell (`navigation_map`, `shell_wiring`, `toast`, `desktop_notifications`, `shell_styles`), the in-app documentation (`documentation_model`, `documentation_rendering`, `documentation_business_logic`, `documentation_ai_examples`), Help, the tour and the first-run setup (`guidance` wires `help_panel` + `help_topics`, `tour` + `tour_steps`, `first_run`; styles in `guidance_theme`), Review's keys, apply bar and evidence drawer (`review_workspace`, `review_keys`; styles in `review_theme`), Review's Why this proposal area (`review_why_panel`), the one write confirmation (`write_confirmation`; the older `write_dialog` for the dialogs not yet moved to it), settings rows (`*_settings.py`) and their informationals (`setting_details/`), dialogs (`*_dialog.py`), `thread_lifetime`, `service_task`, `desktop_writer` and `writer_takeover*`, `theme` (the design tokens and the generated style sheets), `appearance` (Follow Windows and the size choices), `fonts` (the bundled fonts), `rule_names` (rules named by their setting label), `design_system` (state badges and their table delegate, the top bar), `table_widgets`, `motion` |

</details>

## Data flow

The desktop Review comparison uses the selected candidate and the existing field locks.
`ReviewPage.show_tag_rows` changes the arrangement and visibility of the original controls.
`ReviewSelectionController.guarded_press` checks the displayed selection and draft again
on release, before the usual decision and write checks. The larger cover view uses the
two images already decoded for the proposal.

### From folder to verified write

```mermaid
flowchart LR
  scope["Scope<br/>roots and selections"] --> discovery["Discovery"]
  discovery --> inspect["Inspection<br/>tags, audio facts, integrity"]
  inspect --> fp["Fingerprint<br/>fpcalc"]
  fp --> ident["Identification<br/>AcoustID, MusicBrainz"]
  ident --> research["Deep Research<br/>release engine"]
  research --> review["Review queue"]
  review -->|"approve"| decision["Immutable decision"]
  decision -->|"preview + confirm"| write["Write transaction"]
  write --> projection["Inventory projection"]
  projection --> plex["Plex sync and check"]
  write -. "crash" .-> recovery["Startup recovery"]
  write -. "Undo" .-> undo["Verified Undo"]
```

Full Auto runs the same stages for an exact selection and approves only what the evidence gates
allow. Held tracks stay in Review. Within a Full Auto execution, `db/full_auto_runs.py`
links each child intent to the workflow in the same database transaction. Activity and
`review.bulk_undo` read the existing bulk run index and recheck committed journal events
before delegating to each transaction's Undo. Never infer membership from time or file name.
Tranche jobs and tool-planned batches wrap Full Auto and the
duplicate passes in resumable, journaled runs.

For a verified tag or cover change, including Undo, `InventoryRepository._project_tag_write`
moves the current identification run and sound measurements with the exact file record.
The staging check compares the audio payloads. Audio leveling records their matching digest
in the journal so recovery can distinguish playback tags from a change to the sound. Keep
the original measurement and confirmation snapshots tied to their original files.

### An automation request

```mermaid
sequenceDiagram
  participant C as Client (desktop, CLI, HTTP, MCP)
  participant S as AutomationService
  participant O as Operation module
  participant A as Application service
  participant D as SQLite
  C->>S: invoke(operation, arguments)
  S->>S: catalog check, activity registration, lane and writer-lease checks
  S->>O: handler(arguments)
  O->>A: preview: bind sources and settings into a confirmation id
  A->>D: read
  O-->>C: preview with confirmation_id
  C->>S: invoke(operation.execute, confirmation_id)
  S->>O: execute
  O->>A: revalidate, journal intent, write, verify
  A->>D: append-only events, projection
  O-->>C: receipts, attention, next steps
```

Long operations can run as durable operation runs (`operations.runs.*`): the server keeps their
state, results and pause or resume points, and a client follows them with
`beatneat automation runs`.

The [progress inventory](developer/long-work.md) maps the shared and dedicated
surfaces. Live run documents include `progress.line`, `quiet_seconds`,
`waiting_reason`, `waiting_seconds` and `retry_in_seconds`. The timing fields
are seconds, or null when inapplicable. Polls update display time without adding
worker events. CLI waits poll at most three seconds at a time. API and MCP return
the same document. Read older records without assuming these fields exist.

### Duplicates on the desktop

The saved comparison indexes the `removable` and `kept` subsets before paging. A comparison
from an earlier build can reconstruct the index from its saved groups. The desktop stores
digests of chosen Windows paths in a per-database `.keepers.ini` file. Only paths present in
the current comparison can become keeper arguments. A conflicting removal preview stops.
The preferences grant no write permission.

`ui/duplicate_grid.py` renders the selected copy and, when space permits, a kept copy.
The arrows change the selection. The kept-copy menu changes only the comparison. Neither
grants permission to remove a file. The confirmation cards in `ui/duplicate_approval.py`
summarize the same preview as the complete table under **How this is done**.

`db/duplicate_removal_history.py` groups completed removal entries by run. Before the desktop
offers Undo, a worker in `application/duplicate_history.py` checks each eligible recovery
file against its recorded size and SHA-256. Cancellation discards the page. Undo still
uses Activity's fresh recovery preview and confirmation, including a check that the
original path is free.

### Files that changed by themselves

`automation/changed_files.py` implements the [three comparison operations](automation.md#compare-files-with-an-earlier-record)
and `automation/comparison_undo.py` the Undo of a decision to use present files.
Only an explicit run reads music. Preview counts coverage and outcomes from stored records.
`application/comparison_evidence.py` checks dated Duplicates records against the normalized path,
size, nanosecond modification time and check version. A run also indexes completed local manifest
checks in temporary SQLite storage. Conflicting earlier whole-file digests stay unresolved.
The audio digest covers the media payload and cannot prove equality of tags or artwork.

What the answer covers:

- `preview` returns `check_complete` for its scope: `_complete` goes through the runs of
  `db.checks`, the latest first, until every root of the scope has one. A cancelled run counts as
  the latest check of its folders. The page shows its all-clear only with it.
- `Scope.left_out` counts the files that no check reads (`db/left_out_files.py`), for the preview
  and with the total of a run. The page lists one out of reach as *not checked*.
- The result `saved` (`UNHEARD`) means that nothing compared the sound. It has a group of its own,
  and a whole-filter agreement takes `SAVES` only.
- A finding stays when the file can't be read again. Any other earlier result gives way to
  `missing` or `unreadable`.

`application/comparison_reader.py` paces one reader in chunks of at most 256 KiB. It checks the
opened file and path identity again before reporting a digest. A stall pauses the operation.
`db/file_comparisons.py` pages by inventory ID and commits batches of at most 128 rows after
checking the writer lease, inventory identity and previous record. Revision `0191_file_comparisons`
holds one latest result and its comparison evidence per inventory row. A resumed run starts after
the last checkpoint and reads any unfinished file from the beginning.

Revision `0197_decode_generation` gives each committed comparison batch a generation.
An update must match the generation read before checking the file. A first save requires
an absent row. Rename and Undo advance the generation when they carry a comparison.
An individual agreement covers one generation. A filter records the current generation before
reading the eligible rows and excludes replacement results even after Pause. Older time-based
filter agreements require another preview. Untouched rows start at generation zero.

The comparison and its retry page commit together. The checkpoint records the current page
and last retried id. A successor copies pending pages to its own run id after interruption.
Completing or cancelling a run removes its retry rows and those of its interrupted
predecessors. Deleting a run also removes its retry rows. A bulk agreement saves its position
and counts under its own run ID in the derived cache in the same transaction as each page.
Continue can recover accepted songs even when the run flusher lagged behind. A busy database
gets bounded retries and then pauses the run with `database_busy`.

Revision `0202_file_comparison_decisions` keeps what a decision replaces. The page that saves an
accepted record writes the earlier one to `file_comparison_decisions` in the same transaction,
under the run that made the decision (a Continue after a restart keeps the first run's id).
An Undo needs all of this, checked in the statement that restores the row:

- The row still is that decision's record (`accepted`, digest and date), or a later check found
  the same file, and it has the generation that was read.
- The Library entry has the accepted size and date. The file on disk was checked just before.
  It isn't read whole: the result that comes back names the accepted digest, and the next check
  reads every byte.

It then writes `file_comparison_undos`. Triggers keep both tables append-only, refuse a decision
without its new record and an Undo without the earlier record back, and allow one Undo each.
The confirmation is a digest of the decisions; the ones already undone with it count, so
Continue goes on with the rest.

On Windows each block permits reads, writes and deletion. No file stays open while the reader
waits for playback, disk work or writes. Status, lists and search leave it running. A reopened
file must still match its file number, size and date before reading the next block. The reader
checks again at the end. It compares the handle’s Windows change time when available, or
`st_ctime_ns` on other systems. Three rewrites during a read leave the earlier record intact.
Without file numbers, it restarts on each wait and finishes the file without yielding after
the third restart. An in-place save can still release the pinned reader on that song. The
comparison then tries it once at the end. A final check for a concurrent writer permits deletion.
The reader caches at most four 256 KiB windows to share bytes between the parser and the full
digest. A codec that seeks back beyond those windows can reread a block. The pace includes
these reads. The playback signal belongs to the current BeatNeat process.

A changed date with equal bytes updates the date. The reader stores a sound hash when it can
separate the payload. Ogg Vorbis and Opus compare packets without the comment header. MP3
and MP2 exclude bounded APE tags in their own comparison version. The reader extends the hash
through the APE tag to compare older Duplicates sound records. An invalid M4A header cannot
establish equal sound. Previously
readable sound lost to damage, a different sound, and a smaller file without separable sound
need individual review. A failed read, a later tag save or an outside move of the same track
keeps an earlier finding until a new comparison. A changed save stamp with matching sound can
then resolve the finding. An outside move invalidates agreement until a fresh comparison.
A changed inventory identity rejects only the affected row. Retries use the original folders.

`application/comparison_history.py` indexes completed repair, leveling, conversion and Undo
transitions in temporary SQLite. The indexed Apply and cover lookup also covers lyrics.
When Apply precedes Rename, a unique chain of committed Rename plans must link the written
bytes to the current name in chronological order. Only exact matching before and after records
can carry the comparison forward. A reviewed filter binds
the ordered ordinary saves and a cutoff. Findings need individual agreement values and an
explicit warning. Reopening each selected file verifies the reviewed bytes afresh. Neither a
comparison nor a saved result grants permission to edit a file.

The desktop page is `ui/changed_files_page.py`, a `ToolShell` with its own body. The words, the
list and the pane are in `ui/changed_files_results.py`:

- Its one check runs with `remember` set: it compares what has a record and records the rest.
- `check_writes` is set, because records are saved. The check, each decision, each Undo and
  Continue start through `on_write`, so a read-only window asks first.
- The check, the decisions and the Undo are operation runs (`OperationRunJob`), here or on the
  server. The page attaches to an unfinished one when it opens.
- A decision passes the `accept` values the page showed. A file that changed since keeps its
  record, and the page says how many did.

### A single Inbox write

`application.inbox_write.plan_inbox_writes(songs, library_root=..., backup_root=...)`
builds an ordered tuple of previews for up to 250 different songs. Each `InboxSong` names
a decision, exact source identity and the title and artist for the journal. Pass the selected
fields in a `TagPatch` (including `bpm`, `initial_key` and `mood`), the measured `LoudnessTags`,
any exact loudness names to clear, and the cover bytes and provenance. Opus takes R128 gains
relative to the existing output gain. The caller supplies the finished choices, including the
format settings, after checking locks and Review decisions.

Show each preview's `omitted` names before confirmation. A row with no supported changes
has no manifest. Planning grants no permission. For each confirmed manifest the approved
in-place Review decision uses provider `inbox`, the manifest ID as its recording ID and
the cover's context as its candidate ID when there is a cover. Bind the usual execution
snapshot, pass the preview's manifest and artwork to `MetadataMutationExecutor.apply`,
then project the receipt once. The receipt describes one modified song, including any
cover change. Call `review_tag_history.finish_tag_writes` after projection. Covers and
cleared fields keep the original. Other changes can use database history when the saved
tags and unchanged bytes rebuild the exact original.

The Inbox worker binds each write to its folder permission and run. In the two-value
database origin column it records automatic authority (`full_auto`) with the transaction
provider `inbox`. History reads that combination as `inbox` and displays **Inbox folder**.
It also recognizes older Inbox receipts whose origin defaulted to manual. A folder write
does not replace the person's latest Review decision. A verified write consumes only the
exact current proposal it used. A measurement alone leaves proposals open. A later write
or Undo still counts as a change to the file.

For songs leaving the library, `library.intake.undo.preview` reports `playlist_entries`
by program, playlist and song, with a count of occurrences outside the proposed removals.
Show these and `playlists_unchecked` before confirming. The same preview serves Activity,
MCP, HTTP and the CLI. These readings give no permission to recreate an entry.
Undo keeps the separate Plex user-data capture but queues no playlist transfer through an
Inbox outside the library. A scan and a listener removing an entry can leave identical evidence.
The preview reads static Plex playlists by mapped file path. It resolves all selected paths
once per connected Emby, Jellyfin or JRiver library. The playlist file review checks library
M3Us, configured Inbox playlist folders, mapped Navidrome files and Kodi playlist folders.
Navidrome's server-only lists remain unchecked. If a server cannot answer, Undo can leave
its entries alone. A pending write still has to be settled first.

Activity groups recent Inbox writes in Everything by the operation IDs saved with each
arrival. A run row opens the original journal details and asks for a fresh run preview
before Undo. The playlist writer checks the saved addition and each song's digest at
preview and confirmation. A changed song keeps its entry. A different removal plan
requires another preview.

An automatic Inbox comparison leaves a whole library album intact when a loose copy
belongs to another album. A single confirmed answer may replace a track in that folder
when the merged tags preserve its album, disc and position. Both preview and execution
check the files and count the album again. Keeping only the old copy of a whole delivery
requires a complete matching library album with every incoming fingerprint.

When a replacement needs the same name, the Inbox run saves a unique intent before either
file moves. The managed removal records the intent and
the preview ID for the pair. The rename records the removal ID. For a confirmed answer,
the removal also records the answer digest and checks the successor in the Inbox.
If the move never started, recovery restores the old file so the run can recheck the
answer against both copies. For an automatic replacement, recovery checks the folder
permission and rebuilds the preview with the same files, companions and playlist
changes. If the plan changed, it tries to restore the library copy. It never overwrites
a file that has taken the name. Undo checks the recovery copy before returning the
arrival to its folder and restoring the original.

The worker uses the saved artist list, WAV and Matroska choices. It leaves existing
musical tags alone. If saving stops, check the song and its recovery copy before continuing.

### A loudness tag write

`automation/loudness_operations.py` audits current inventory tracks, binds full source hashes
and exact ReplayGain values, and sends each album as one unit to the existing metadata writer.
The manifest holds a narrow `loudness_tags` value. The staged copy verifies each planned tag,
preservation of unrelated tags and the original audio payload before promotion. Recovery and Undo
use the same file and bulk journals as a metadata Apply.

Full decode verification adds an EBU R128 output to its FFmpeg pass when loudness writes are
enabled. The preview reuses exact-file measurements from a bounded, in-memory cache keyed by
source SHA-256, decoder identity and peak mode. A cache miss decodes the selected file on demand.

### A metadata Apply

**Disc titles.** `application/disc_titles.py` matches an approved release, recording and
explicit final track position to an unexpired MusicBrainz track list. The final album must
match both the approval and the album that research derives from that saved release.
Apply and the finished-song check use the same title source, edition suffix rules and
punctuation policy as research. This also checks manual approvals that kept the release IDs.

With `fill_missing_disc_titles` enabled, an explicit Identify or Deep Research request
can refresh the saved page for the leading multidisc release if it lacks medium title keys.
A stored null title means no title was supplied. The worker marks each selected song with
`manual_research`. Automatic processing, Full Auto and Apply never request this refresh.
If the page size changed, the saved release position selects one page on the current
service. A reply that omits the release leaves the old track list intact.
The finished-song planner checks readability before reporting an existing disc title.
The manifest binds `managed_values.disc_title` to the exact title and release ID or a skip
reason. A change needs confirmation even in immediate mode. Skips add no prompt.
Activity reads old and new labels from the receipt and its recorded tag state.

Activity builds album Undo from committed receipts. For separate Review writes,
`activity_feed._review_albums` binds the parent group, a single written release ID
and the ordered operations. The batch planner reconstructs that scope before preview
and execution. Selected Rename uses the album's own copy receipt. Never derive an
Undo group from current tags, folder names or a list supplied by a client.
`db/activity_search.py` builds a disposable in-memory table per engine in the background.
It advances by journal sequence. Reopening the database rebuilds the table. An older search
hit carries no Undo authority. Linked covers, restores and Plex replies add display details
without extending the operation list used for confirmation.

Activity resolves the display match from a single song on the requested page. A row can
match across several songs without naming one. The shared history response includes
`matched_song` and `related_operations`. Only a restore's recorded parent operation can
identify the original removal. A link opens the page containing the exact operation.
It confers no authority to restore a file.

Activity lists the title for a write with a complete tag before-state. Full Auto only changes
the title during another tag write. Its dry run uses the same planner. The backup estimate
excludes refused files and playlist or media-server holds. A cue sheet restricts moves only.

The staged writer checks saved and opaque fields before adding a title. It reads the native
field again before promotion. ID3v2.3 uses `TXXX:DISCSUBTITLE` and ID3v2.4 uses `TSST`.
Both count as occupied in either version. An MPEG stream with no ID3v2 tag gets the
ordinary new tag version. An APEv2 title on the same stream also counts as occupied.
Both additions and removals keep the existing version. Other writes keep their normal version policy.
Vorbis comments and APEv2 use `DISCSUBTITLE`.
MP4 uses `----:com.apple.iTunes:DISCSUBTITLE`. Other formats and ID3 versions are
unsupported. Ordinary Apply backup, capacity and Undo rules govern the write.

**Separate song artists.** With `fill_missing_song_artists` on,
[the artist list planner](developer-reference/the-write-path.md#separate-song-artists)
compares the complete MusicBrainz recording credit with the final Artist and ordered artist
IDs. It never splits display text to infer artists. The optional `managed_values.song_artists`
records the proposed names or the reason for skipping the list. For a replacement or
removal it also binds the previous names, IDs and approval. Fill needs the matching IDs
already in the file. Full Auto only acts alongside another tag write. With
`song_artists_id3v24` on, the same plan can move an ID3v2.3 tag to ID3v2.4 (`switch_from`).

**Conductor.** With `fill_missing_conductor` on,
[the conductor planner](developer-reference/the-write-path.md#recording-conductor)
checks the approved recording’s saved performance credits and spelling. Manual Apply
and Fill bind `managed_values.conductor` to the confirmation. Full Auto never adds a
conductor. A later Fill needs recording proof for songs Full Auto approved.

**Changing credits or discs.** With the corresponding option on, Apply compares each
artist role with the source tag and its MusicBrainz ID. An unchanged ID needs evidence
from the approved credit. Matching IDs, equivalent spellings
and a sort name already made from the new name's words protect that field. A disc title
belongs to its disc number and album. The folded album title or the release ID can
establish the same album. A different disc number always means a different disc.
The optional `previous` value in each plan binds a single native field to the preview.
The writers check it before the change and verify the replacement or removal afterwards.
Fill has no authority to retire fields. It still requires an empty slot.

Review's desktop and automation planners pass the manifest's source identity to
`application/review_recording.py` before choosing the tags and path. Matching size and
modification time cost no extra file read unless an outside edit still needs checking.
For a changed file `fpcalc` measures decoded time in
chunks and compares the first 120 seconds. A second pass with a different chunk size
checks for a short final piece at an exact boundary, within the original timeout.
For MP3s up to 256 MiB a verified trailing APE tag can be left out of a temporary
local copy so its picture data cannot be mistaken for sound.

An equal fingerprint of fewer than 948 items with a measured length under 120 seconds
covers the whole song. A longer print must also match a saved length within two seconds.
The check accepts the approved fingerprint length, Library duration, header estimate or a
completed decode bound to that observation. A re-encode must meet that length check and
the strict global comparison with at most one second of alignment offset. An inconclusive
check returns `source_changed`. A lock conflict asks the listener to close the other program.
A replacement that preserves both size and time before preview can go undetected.
Matching a prefix and duration cannot prove that the ending is the same.

Recording refusals display the file name while structured rows retain their paths.
Bulk Apply summarizes the first changed song and the number of others. A matching
recording still needs the exact source from the confirmation. A desktop recording
refusal closes the workflow as blocked before the batch records its intent.
The preflight returns its reserved recovery space if the worker cannot start.
If the worker stops at an early check, it returns its own unused space when its
thread finishes. Once the write starts, the writer handles every retained backup
and the ordinary journal and recovery rules apply.

Keep the name on a recording-specific reason even if the summary names a
different track. Missing songs count toward the summary. Full Auto keeps a
bounded, in-memory list of recent source identities to explain a mismatch.
These entries never authorize a write. If the earlier sources are unknown,
the message identifies the current selection without assigning blame.

When refreshing album observations, hold the sources and verify their digests
before taking the SQLite write lock. Recheck size, modification and change times
on the descriptor and name separately, plus stable file numbers where available.
A changing number needs an effective Windows sharing guard or a full comparison
under the lock. Losing a required check rolls back the whole refresh.

Full Auto checks the recording before a cover or combined write. Covers refresh
the Library even after an outside edit. Both a waiting proposal and an approval
keep the earlier fingerprint and record the need to compare in `unresolved_reason`.
Withdrawing an approval, approving a batch or replaying a standing decision
preserves this check. Only a Library
duration preserved exactly through every write can supplement the fingerprint's length.
The new header and decode describe the current file. A successful comparison clears
the reason. Full Auto reports a hold once and retains a measured difference.
When comparison fails, it retries once per song on the next run. A match before
the first approval refreshes the proposal without granting Apply authority.
When the only health signal is a failed fingerprint and there is no saved payload,
that hold explains why the write was refused. Damage, a missing or stale file and
an outstanding recovery still take priority.
Full Auto checks Pause and Stop between comparisons. It emits progress events
separately from completed tracks so Continue keeps unfinished work. A missing
fpcalc raises one setup notice across batches and runs. `db/recording_notice.py`
stores only a digest of the sorted, normalized affected paths in the private
`app_settings` entry `full-auto-fpcalc-notice-v1`. The first delivered refusal
claims the notice. A changed set or a completed run without the missing tool
condition rearms it. The notice never skips a comparison or authorizes a write.

An individual approval calls `accept_recording` inside its transaction. It measures
the file again, using an unavailable fingerprint when necessary. Past research
keeps its own fingerprint. A new individual standing decision binds to the accepted
recording in the same transaction as its approval. The automation result includes
`recording_accepted` and a `message` only when the approval settles the check.
Execution renewals leave a pending check intact.

Rename reopens Review. Before replacing the Library facts, Rename and Undo
compare the incoming size and modification time with the row and preserve the
check just as a cover write does. Recovery uses the same incoming observation.
The destination must match the transaction's size and SHA-256. The Library has
no general digest for an edit that predates the preview and preserves both stamps.
A pending check makes `media_repairs.up_to_date` false.
The usual rescan after a repair or trim ends the approval. Undo of a header repair
or trim can restore the earlier approval and its pending check. Ordinary Layer II
conversion and RIFF remux rescan on Undo and restore no decision. A tag rewrite that
resets identification cannot carry a settled identification from another snapshot.

Independent tag writes pass through `InventoryRepository.project_review_write`.
The transaction-only decision consumes no Review candidate. The projection keeps the
current run on verified input and compares the inspected tags with Review's Now fields.
Full Auto uses the same latest Review decision for a filename choice. It checks the exact
path, manual origin and current selection or still-applied candidate before holding an album.
An active personal edit to a folder component also protects the folder from being split.
The Kept list binds Undo to the displayed manual decision ID and the current rejected
candidate. It reopens the proposal without recreating an approval.
Home counts current Library destinations from `recent_verified_paths`. Its player counts
pair waiting receipts within each device. This read never changes the send queue.
When a change reopens an approval, the journal's prior evidence records its decision ID.
An exact Undo checks the record, latest decision, run and candidate before restoring the
selection. Execution still requires a fresh source check and the usual single-use snapshot.
Removal previews bind the affected queue entries to the confirmation. The shared
operations report `proposals_removed` for planned and completed removals respectively.

For a changed file, `exact_files.hold` verifies the manifest's SHA-256 and keeps the file
open through fingerprinting and inspection. It checks the open file and path again before
recording a match. The original fingerprint remains the baseline so a sequence
of small cuts must still match the approved song.

Single, bulk and album previews never acquire the writing role or write media.
`try_preview_write` tries a zero-wait SQLite write lock only for an admitted
writer. It verifies the live owner under the lock. The planner checks the prior
observation and approval before refreshing the Library's size, time and inspected
fields. Readers do the same planning with a detached row. If a preview leaves
the check pending, execution measures again. The queue and single-song reads
report the stored `recording_check_pending` flag without probing the file.
An album preview defers any match that would change the reviewed size or
modification time, including on a writer. Apply measures again and keeps those
conditional updates in memory until it verifies the exact plan. It reopens only
the affected sources against their confirmed size, modification time and SHA-256
before taking the database lock. Within one transaction it verifies the original
album ID, saves each observation against its exact prior row and decision, and
checks that the same tracks and selections remain. The final write checks the
resulting view again. A second reader or a different preview cannot supply a refresh.

Automation rebuilds the plan at execution. The desktop rechecks confirmed
sources before repairs or staging.
Any new set of members or change to confirmed bytes requires a fresh confirmation.

```mermaid
stateDiagram-v2
  [*] --> INTENT_RECORDED
  INTENT_RECORDED --> PREPARED: backup and staged copy verified
  PREPARED --> PROMOTION_INTENT
  PROMOTION_INTENT --> FILESYSTEM_COMMITTED: in-place promotion
  PROMOTION_INTENT --> TARGET_PROMOTED: renamed target published
  TARGET_PROMOTED --> SOURCE_REMOVAL_INTENT
  SOURCE_REMOVAL_INTENT --> FILESYSTEM_COMMITTED
  FILESYSTEM_COMMITTED --> PROJECTION_INTENT
  PROJECTION_INTENT --> PROJECTION_UPDATED
  PROJECTION_UPDATED --> COMMITTED
  INTENT_RECORDED --> ABORTED
  PREPARED --> ABORTED
  INTENT_RECORDED --> ROLLED_BACK
  PROMOTION_INTENT --> ROLLED_BACK
  TARGET_PROMOTED --> ROLLED_BACK
  SOURCE_REMOVAL_INTENT --> ROLLED_BACK
  RECOVERY_INTENT --> FILESYSTEM_COMMITTED: roll forward
  RECOVERY_INTENT --> RECOVERED_NOT_PROMOTED
  RECOVERY_INTENT --> RECOVERY_REQUIRED
  RECOVERY_REQUIRED --> RECOVERY_INTENT: explicit re-evaluation
  COMMITTED --> [*]
```

The transitions come from `db/file_transaction_repository._ALLOWED`; the SQL triggers of the
file-transaction migrations enforce the same graph against raw SQL. Before the filesystem commit
(`INTENT_RECORDED`, `PREPARED`, `PROMOTION_INTENT`, `TARGET_PROMOTED`, `SOURCE_REMOVAL_INTENT`) a
state may also move to `RECOVERY_INTENT` or `RECOVERY_REQUIRED`; after it (`FILESYSTEM_COMMITTED`,
`PROJECTION_INTENT`, `PROJECTION_UPDATED`) only to `RECOVERY_REQUIRED`. The full transition table is
in [`architecture.md`](architecture.md). Artwork, bulk, rename, conversion and repair journals
follow the same pattern with their own states.

Profile import raises `NewerSettingsProfileError` for a later numbered profile format before
loading any values. The desktop translates the update advice. Other unrecognized formats keep
the general invalid profile error.

The v118 profile keeps `tranche_filename_collisions` in its original location. Read it with
`settings.get` and set it through `settings.update` on the CLI, HTTP API or MCP. The values
`report_duplicates` and `attention_only` preserve the earlier behaviour of each tool.
`application/taken_names.py` handles `skip`, `number`, `compare` and `ask` while planning
song renames. Use one set of reservations per batch and bind the proposed destination in the
normal confirmation. Full Auto can only use an explicit number shown before research. It
cannot answer Ask. A conversion, a companion move and an Undo retain their own path checks.

The Tools header reads saved values from `ui/tool_preferences.py`. Use the current page or
adapter to select controls. Never put connection details in a caption. On return, repeat only
an eligible check with the same scope. `ToolRunPage._keep_ticks` compares the actual proposals.
A changed result needs a new choice. The two local completion models use `ChoiceCompleter`
in `ui/local_choices.py` to distinguish a highlighted row from a committed value.

A scan's outside-change time also keeps older applied proposals out of Review. Independent
edits and their Undo preserve that time while an applied candidate exists. Only reconciliation
of a new approved Review Apply can clear it for that song.

The v118 setting `external_edit_response` controls the response **after** a source is refused.
`application/external_edits.py` compares a held file on the worker. Only descriptive differences
leave the comparison. It never refreshes inventory, issues approval or returns a plan.
The shared metadata writer, genre and audio repairs, Review, Full Auto, Rename, artwork,
format conversion, Sound and Library removal use this helper. Collect notices around the
worker call. A local background run can return the original identity with an Ask refusal.
Only offer comparisons for selected paths. Keep the original refusal and recovery warning.
For Undo, compare against the committed output. A failed backup check alone says nothing
about an outside edit.

Narrow a confirmed group only with evidence from the original preview. Full Auto and
Rename check the original plan with the reviewed identities, then keep only independent
effects. Artwork keeps the chosen cover and its source. Library removal binds the source
digest through the recovery copy or Recycle Bin check. For one part of tag-only Bulk Apply,
`ReviewRuns.unchanged_tags` checks each retained manifest and backup choice again. Starting
the smaller run spends the parent confirmation in the same database transaction. Only the
smaller run can resume or be undone. Missing evidence, a shared effect or a new destination
can still require a new preview for the group.

Sound matches the short headers of saved plans with and without a preview nonce. Both the
list of completed writes and the check for another active writer use the same match.
When preparation pauses, Sound records an interrupted stage separately from a failed
source check. Resume can retry that stage only after checking the original again.

Genre repair binds size, modification time and SHA-256 for each source in the kept preview.
An older preview without those identities must be made again. A continued run leaves a
changed source out even if someone restores its original bytes. A fresh preview after a
refusal has a distinct confirmation ID.

CSV import decodes a bounded upload and looks up exact Library IDs or path keys in
`application/tag_import.py`. `automation/tag_import.py` sends the matched literal actions to
`TagEditorOperations`. The shared editor binds the resulting tag values and source identities
into the verified Apply plan. The raw spreadsheet stays outside the operation-run journal.

## Runtime data and write availability

- `AppPaths.from_platform()` derives versioned data, cache and log folders through platformdirs
  without creating them at import time. The durable database is `<data_dir>/inventory.sqlite3`;
  provider and runtime caches live under `<cache_dir>`; redacted rotating diagnostics go to
  `<log_dir>/beatneat.jsonl`. On Windows these folders live under
  `%LOCALAPPDATA%\DanTheRealMan\BeatNeat` for a fresh library or
  `%LOCALAPPDATA%\DanTheRealMan\MP3 Cleaner` for an existing one.
- SQLite runs in WAL mode. Diagnostics open an immutable read-only URI when no live WAL exists, and
  otherwise copy a stable database/WAL pair into a temporary folder and open that snapshot
  read-only.
- Before enabling WAL, the first connection checks for a single Alembic revision with a
  four-digit number above the packaged head. Only a well-formed later revision gets the
  [Going back](beatneat-upgrade.md#going-back) message. Missing, malformed or ambiguous
  revisions and damaged databases keep their existing checks. Diagnostics still report failure.
- A server that refuses a newer library opens no listener. It leaves only `kind`, `stored`
  and `packaged` (the reason and two schema numbers) in `library-refusal-<port>.json` in
  the user's BeatNeat status cache. The next server start clears it. The status icon and
  browser Review launcher use it only for display, for up to 15 minutes. Missing, stale,
  malformed or mismatched notices leave the usual unavailable message in place.
- `AppPaths.from_base(temp_root)` creates isolated `data`, `cache` and `logs` folders beneath an
  owned temporary root for tests. Manual writable acceptance testing uses the guarded `seed-uat`
  and `launch-uat` commands (see [`testing-ci-release.md`](testing-ci-release.md)), never normal
  platform state.
- Metadata Apply and artwork embedding stay unavailable until **Settings > Backups and recovery** has a backup
  folder outside the library scope. Transaction-backup retention is manual: a protected dry run
  and a second confirmation remove old transaction-owned backups; nothing prunes automatically.
- One process at a time holds the database writer lease (`db/writer_lease.py`). The desktop,
  API and MCP recover interrupted work only after acquiring it. A one-shot `automation call`
  takes and renews it for operations marked `mutates_database` or `mutates_media` in the catalog.
  If the local API server holds it, `automation/call_client.py` sends changes and the three
  [previews held in memory](automation/servers-clients-and-runs.md#terminal-calls) through
  `DesktopServer`. The terminal checks path arguments before dispatch and never retries a POST.
  The desktop can take over writing from a running server. Supported tools can send confirmed work to the verified local API writer
  while the desktop keeps its read-only database connection. See [Desktop UI](developer-reference/desktop-ui.md).
- The local holder id includes the process start time. A delayed heartbeat alone cannot allow
  startup recovery, a schema upgrade or a scheduled restore while that process lives. A different
  start time proves process number reuse. If the start time is unavailable, wait for release or
  process exit. Older rows and leases from another computer still expire after 90 seconds.
  Do not open a shared database for writing on two computers. After a long pause the other
  computer could start recovery during a file change.

## Conventions

For a file confirmation, pass the ready paths to `WriteConfirmationSpec.for_files`.
Use the service receipt for `OutcomeCard.show_files` or the adapter's `result_files`.
The list of checked rows may include files that were refused or never reached.
For a batch of mood or BPM and key tags, `measuring_fills` reads the journal on a worker
before the question and compares the standing paths and operation IDs again before Undo.
Provider presence stores the distinct UTC days a provider refused requests. Old records
without dates cannot establish that a provider is away.

### Code

- Python is typed and formatted with Ruff (line length 100); strict mypy covers `src`.
- Keep rules in `domain`, orchestration in `application`, persistence in `db`, external I/O in
  `providers`, `audio` and `filesystem`, and presentation in `ui`.
- Never use shell interpolation for file paths or provider data; subprocesses take argument lists.
- Background workers never touch widgets directly; stale callbacks are ignored. Start a Qt job with
  `ui.thread_lifetime.start_worker(thread, worker)` and never connect a `QThread`'s signals to its
  worker (see [Desktop UI](developer-reference/desktop-ui.md)).
- Settings search combines rapid edits. Enter uses the latest query and opens an unbuilt
  category in stages. Only focus the requested control if the same search is still active
  when the category finishes loading.
- A cover in a single-song Review confirmation stays bound to that song through a rename
  or a queued Apply. Keep album sharing in the separate cover workflow. Apply and Undo
  still use separate transactions for the cover and the tags.
- In a widget's `paintEvent`, use `with widget_painter(self) as painter` from `ui.widget_paint`.
  Use the viewport as the paint device for a table. The guard ends the painter on early returns
  and drawing errors. It preserves the partial frame and logs only the widget class and exception
  type once per widget and type. A later repaint tries again. Keep non-drawing work outside it.
- Schedule responsive changes to widget visibility, layout or size constraints with an owned
  single-shot timer. Apply the new arrangement against the current width after Qt finishes the
  resize pass, and check the wide arrangement's minimum before using it. When the narrow layout
  is shorter, leave room for a vertical scrollbar before returning to the taller layout.
- Path selections are matched by path keys (`filesystem/path_identity`), never through
  `Path.resolve()`: on Windows `resolve()` turns a mapped drive into its UNC path.
- Decide on an error by its kind, never by words in its message. Raise a subclass (for example
  `EmbeddedPictureRefused`, `LosslessCodecCancelled`, `NoLibraryRootError`), set a field
  (`LibraryProcessingProgress.kind`) or send a header (`X-BeatNeat-Error`). For SQLite errors use
  `db.sqlite_library.sqlite_error_is` with the result code. It falls back to SQLite's exact
  sentence only for an error that carries no code, because BeatNeat does not control that text.
- Short version tags in code comments (`# 0.7.85: ...`) are code history and may stay; user-visible
  strings and documentation describe current behavior without version narratives.

### Safety

- Do not weaken Review, exact source identity, destination nonexistence, durable intent, backup,
  staging, verification, no-replacement promotion, projection, recovery or Undo checks.
- Do not add a media write outside the transaction services. A new kind of write gets its own
  journaled service with preview, confirmation id, verification and Undo.
- History is evidence, not authority. Review decisions and execution snapshots are separate,
  single-use authority.
- Append-only journals and their triggers are part of the safety boundary: repository validation
  and the SQL guard must agree. Read the repository and its trigger together before changing an
  event.
- Never auto-delete duplicates, silently prune transaction backups, auto-apply provider results or
  upload full audio. Removals use verified managed recovery under the recovery folder by default.
  The local destination setting can use the Windows Recycle Bin.
- On Linux and macOS, `application/recovery_retirement.py` moves a file into a private folder and
  checks it there. The caller's check runs before the move and after it, and the second one gets
  the file that goes. Where the drive can't prove by a lasting number that it is the file from
  before, open it again by its new name. After a plain move, and without such a number, its bytes
  also have to equal those from before the move. Each whole read of a song on a share takes many
  seconds, so what the caller's check has just read counts (`Opened.seen`), and only a check that
  read nothing leaves that to the retirement. An earlier reading never counts after the move.
  A file already in a recovery or conversion work folder isn't moved, so it is checked once. Recheck
  the folder's identity and permissions and the surviving copy before removing the held file.
- Provider networking stays HTTPS-only, fail-closed, bounded, redirect-validated, public-address
  classified and address-pinned with hostname/TLS verification, independent of ambient proxies.

### Rules as settings

Library-curation rules are selectable settings with an explanation, not hard-coded choices. Name a
rule by what it does and by its setting key, for example the special-edition rule *B-side first on
a bonus disc* (`album_choice_bonus_disc_b_side`). Each rule has a default, a `SettingDetails`
informational, a desktop row, a profile field and, when it can contradict another rule, an entry
in the rule-conflict detector (`application/rule_conflicts.RULES`).

Documentation and the interfaces (the desktop, the HTTP API, the MCP tools and the terminal) name a
rule by its name and its setting, never by an internal code.

The Settings page and [settings.try_rules](automation/maintenance-settings-and-updates.md#try-rules)
share `application/rule_trial.compare_rules`. Feed both sides the same selected inventory rows.
Use `UserSettingsRepository.read` for the baseline so a trial cannot reconfigure the process.
Use `proposal_release_contexts` for the leading recording. Only eligible albums compete on
the recording’s score and album bonus. Other recordings and fresh lookups are outside the trial.
Each side uses an independent album plan and Rename’s `render_rename_path` with
`filename_limits` for the deepest available saved scan root. Never probe the drive to check
a mapping during a trial. The trial stops before placement and collision checks.
Artist spellings, the small-cover check and the local Plex album key use their ordinary
decision functions. The duplicate auditor runs with
stored fingerprints and profiles. It skips hashing, header reads, integrity measurements and
removal planning. Keep every new source of evidence read-only and cover missing evidence in
`tests/unit/automation/test_try_rules.py`. No trial supplies Review or execution authority.

### Interface parity

Every functional change updates the shared service and catalog, MCP, the HTTP API, the CLI and the
documentation in the same change. Transports validate, serialize, authenticate and delegate; they
never hold business or safety logic. `tests/unit/automation/test_v0769_interface_parity.py`
derives its checks from the code and names whatever is missing. An intentional exception is
declared in `automation/interface_map.py` (`GENERIC_ONLY_OPERATIONS`) or as a
`DesktopOnlyInteraction`, with its reason.

### Generated documents

The desktop guide keeps its original section and heading links. Its chapter order comes
from `documentation_contents.DOCUMENTATION_CHAPTERS`. For a tool that shares a long
chapter, `guide_tasks` gives the task its own short page with a link to the explanation.
Help builds directions at display time from `tool_places`, the tool directory and the
same change and Undo labels the tool uses. Keep a conditional answer when the preview
determines which changes can be undone. Run `test_v0913_help_routes.py` and
`test_v0913_help_walk.py` when editing these pages.

| Generated content | Source | Regenerate | Check |
|---|---|---|---|
| Operation argument reference and catalog columns in `docs/automation.md` | the catalog and the dispatch (`AutomationService.invoke`) | `uv run python scripts/operation_reference.py --write` | `--check` |
| "Settings in detail" block of `docs/business-logic.md` | `ui/setting_details/` | `uv run python scripts/settings_details.py --write` | `--check` |
| Release labels: no "(unreleased)" at or below the package version | `src`, `scripts`, `docs`, `README.md`, `CHANGELOG.md` | `uv run python scripts/release_labels.py --write` | `--check` |
| Graphify corpus (optional, local) | the tracked sources | see [`testing-ci-release.md`](testing-ci-release.md#graphify-workflow) | `scripts/verify_graphify.py` |
| CI shard timings | JUnit files of a CI run | `scripts/ci_test_timings.py` | reviewed by hand |

Never hand-edit a generated block.

## Extension points and how-tos

The Tools directory uses `ui/tool_places.py` to map saved keys to groups and destinations.
`application/tool_findings.py` groups the saved results once per destination. Home and
`ui/tools_findings_card.py` read the same projection. Keep the original key for opening a
specific part. Missing queue counts, incomplete checks and stale results cannot certify a
clean library. The song count comes from the completed check-up clock. View preferences
use `ui-tools-view-v1` on a worker and stay in memory in read-only windows.

Activity hosts the three tabs in `ui/earlier_changes_page.py`. Review hosts the lost
approvals page. Each keeps its own `ToolRunPage`, built on first use. The original tool
keys still identify checks, jobs and navigation history. The album menu resolves the
selected album's tracks before opening the existing single-folder sidecar preview.

`POST /v1/analytics/genres/played-by-year` is an authenticated retirement notice for 0.8.64
callers. It returns 410 and names its replacement, `analytics.genres.owned_played` with
`basis` set to `played`. Terminal and MCP calls report the same replacement.

### Whole-library Rename

The [three operations](automation/review-and-apply.md#rename-the-whole-library) share
the strict request models in `domain/rename_batch_requests.py`. Preview and execution
use the run manager. Paging reads the stored plan. The planner groups the saved
inventory by album. Confirming either copy choice consumes the entire preview.
Keep the paging ID separate from both confirmation IDs. In particular, reject
extra fields before the MCP SDK can discard a caller's selection.

Preview groups the inventory once. A stopped preview starts over with a fresh
inventory. Call `target_name_problems` across the planned destinations in each
saved root before deciding which transaction to use. Hold all albums that spell
the same new folder differently. Keep each album inside its own root.

For a shared cover, plan the final departure against the songs that will remain.
Require earlier departures to succeed before rechecking the last album.

One playlist search covers every moving album. A playlist that names several albums
gives each album its own edit, marked `shared` with the playlist's size and SHA-256
at preview, and only that album's lines. The preview builds one album's version at
a time and keeps only its size and SHA-256. The limit of 64 playlists applies to
each album. Each page keeps its `shared_playlists`: the playlist's size and SHA-256
at preview and the album's own lines. The sealed plan identity (`reviewed_id`)
binds those, not the playlist file itself. Before an album moves, `recheck_album`
reads the playlist again. It puts the lines of earlier albums back to their old
text and requires the preview's bytes. Any other change holds that album. Undo
puts back only the album's own lines. Only the lines of the other albums of the
same sealed preview may differ then; anything else refuses the Undo. Each album
backs up the whole playlist, and its `backup_bytes` count it. See
[the write path](developer-reference/the-write-path.md).

For an eligible move, `capture_member_quick` binds the volume or share, file ID,
link count, size and modification time. An attribute change alone cannot refuse
a moving file. Its change time can save a read during recovery. Keep the change
time for a song that determines the album folder and stays in place. It gets
neither a held read nor a backup. Name that song if it changes before execution.

The approved document has an empty song hash.
The writer checks the identity again while it holds each file, reads it once and
records the hash in the move intent. A fresh open verifies the moved object. The
copy route rechecks the quick observations before it builds a full Rename plan.
Selected-song Rename still requires its usual full plan and backups.

Use the copy transaction for an album with tracked lyric exports, a folder
case change or more than 1,024 move members. This limit counts companions.
The 256-song limit applies to both routes. Undo preview uses `check_undo`.
Execution verifies the files under protection before returning them.

Home and Activity show pending moves and moves needing attention. The committed
move or Undo is the source of both folder paths for Navidrome. Its existing
follower can combine scan requests. Revision `0196_navidrome_album_moves`
starts both scan positions for the new journal at zero, including on disabled
servers, so an earlier scan cannot cover an unverified move.

For an album in `RECOVERY_REQUIRED`, `album_move_recovery` calls `locate` without
reading song bytes. The latest preview replaces the single-use confirmation for
that operation in `app_settings`. Bind it to the plan, last event, issue time and
every location. Claim it under the writer lease, then check the locations again.
The guard passed to `keep` rechecks the lease and the ten-minute limit in the
transaction that appends `KEPT`. This final decision changes no files.

Each album has its own transaction. The intent callback inserts its receipt in the
same database transaction. On the copy route, store the reviewed and full plan
IDs on the receipt. Revision `0193_rename_batches` matches them to the approved
page and the open filename intent, including each song's source and destination.
Keep the filename intent identical to selected Rename so recovery can rebuild it
and playlist Undo can prove its parent.

Revision `0195_rename_move_receipts` checks the exact
move plan, digest and open intent. Continue runs recovery before reading the
journal outcomes and attempting unfinished albums. Never infer authority to move
an album from a progress count. A different choice requires a new preview.

Store a local Cancel for the exact run segment before acknowledging it. Recovery
finishes a stored cancellation and keeps any partial receipts and Undo evidence.
Exclude those runs from the interrupted count and from Continue.

Time left uses the size of changing songs and elapsed time on newly completed
albums in this segment. This effective rate includes verification and transaction
overhead. Earlier segments count toward completion, never toward the new rate.

### Add an automation operation

1. **Catalog.** Add an `AutomationCapability` to `_CAPABILITIES` in `automation/service.py`: the
   name (`area.object.verb`, e.g. `library.riff_wrapped_mp3.preview`), group, summary, the effect
   flags (`mutates_media`, `mutates_database`, `uses_network`, `controls_server`,
   `changes_system`) and the
   `confirmation` kind. Writes come in pairs: a read-only `*.preview` that binds sources and
   settings into a `confirmation_id`, and an `*.execute` that requires it.
2. **Behavior.** Put the logic in an application service or a new `automation/*_operations.py`
   module, with a thin `AutomationService` method that imports it lazily.
3. **Dispatch.** Add the handler to the `handlers` mapping of `AutomationService.invoke`.
4. **Long runs.** Add a `RunSpec` to `RUN_SPECS` in `automation/runs.py` with the hooks,
   stopping points and resume behavior. Register the same operation ID in `RUN_KINDS` in
   `application/run_names.py`. Give it a plain name, a counting unit and an icon. Match
   `writes` to the catalog's `mutates_media`. Run `tests/unit/application/test_v0859_home_runs.py`.
5. **HTTP.** Add a request model and a route in `automation/api.py` that calls `service.invoke`.
   The route path follows the convention `/v1/` + the operation path with `-` for `_`; otherwise
   add it to `interface_map.ROUTE_OPERATIONS`. Preview routes have their own request models
   without the execute's confirmation fields.
6. **MCP.** Add a typed tool in `automation/mcp_server.py` named after the operation (dots as
   underscores); `_present` drops unset optional arguments. `operation_call` reaches every
   operation anyway.
7. **CLI.** `beatneat automation call <operation> '<json>'` is generic and needs no change; add a
   dedicated command only for an interactive need.
8. **Documentation.** Add the catalog row to `docs/automation.md`, then run
   `uv run python scripts/operation_reference.py --write`. This also writes
   `automation/operation_arguments.json`, by which every request is checked: a name or a kind that
   isn't in it is refused. It is read from the route and the tool. For an operation with neither,
   add its arguments to `GENERIC_ONLY` in `scripts/operation_schema.py`.
9. **Tests.** Add behavior tests for the service, then run
   `tests/unit/automation/test_v0769_interface_parity.py` and
   `tests/unit/test_documentation_contract.py`.

> [!TIP]
> `tests/unit/automation/test_v0769_interface_parity.py` lists exactly which surface is missing:
> catalog row, dispatch entry, typed tool, route, map entry or document row.

### Add a setting

1. **Field.** Add the field to `UserSettings` in `config.py` with a closed type (`Literal`, a
   bounded number) and its default. Machine-specific values (paths, device choices, credential
   references) are machine-local.
2. **In-app reference.** Add its row to `ui/documentation_business_logic.py`.
3. **Informational.** Add a `SettingDetails` in the module of its settings group under
   `ui/setting_details/` (every `Literal` value a `choice`; a switch lists `on` then `off`).
   `tests/unit/test_setting_details.py` names any field without one.
4. **Desktop row.** Add the control to the matching `ui/*_settings.py` module (its form builds the
   row), read it in `SettingsForm.settings_from_controls` and set it in `_set_settings_controls`
   (Save, Discard and Change profile use both; `tests/ui/test_v08xs_settings_workspace.py`
   round-trips every profile through them). The row's captions and info button need no code; a
   row whose informational adds only its default gets `row_only=True` in its `SettingDetails`
   (`tests/unit/test_v0861_info_button_rule.py` says when). A setting that
   changes what Review shows belongs in `REVIEW_QUEUE_SETTINGS` or `REVIEW_ROW_SETTINGS`, so a
   save refreshes Review.
5. **Its place in Settings.** Add one line to `SETTINGS_SPLIT` in `ui/settings_layout.py`: the key,
   its section within the group above it and `E` (essential, shown first) or `A` (advanced,
   folded), with a reason in `REASONS` when its section's reason does not fit. The workspace reads
   the table for both early and deferred editors. Keep each deferred form in one category.
   When moving a control, keep its name and profile key, add old search words in
   `former_location` and put links to the editor in `ui/settings_places.py`.
   `ui/settings_lists.py` reuses the tracked differences and the existing Reset action.
   `ui-settings-pins-v1` stores only editor keys as local interface state. Neither shortcut
   adds a profile field or changes the shared settings operations.
   `tests/unit/test_settings_layout.py` fails while a setting has no line. A
   setting of the Assistant (`assistant_*`) shows in AI providers > Assistant until
   its line is added. A preset value (`application/settings_presets.py`) is optional; a setting
   no profile should touch joins `PERSONAL_FIELDS` or is machine-local.
6. **Profiles.** The profile menu in `ui/settings_workspace.py` uses the same starting profile
   control as search and Help. Maintenance actions retain their control names. The recovery
   panel uses the shared background measurement and counts safe candidates separately. A
   count cannot authorize cleanup. The dialog builds its own preview.
   Portable fields form a new settings-profile schema: add a
   `V<version>_PROFILE_FIELDS` set in `application/settings_profile.py`, bump `PROFILE_SCHEMA`, and
   derive the previous schema's `_V<N>_PORTABLE_FIELDS` as the newer portable fields minus that
   set, so older profiles still import. A machine-local field joins `_MACHINE_LOCAL_FIELDS`, with a
   `_PRE_..._MACHINE_LOCAL_FIELDS` list for older profiles' preserved fields (no schema change).
7. **Rules.** A curation rule also gets an entry in `application/rule_conflicts.RULES` when it can
   contradict another rule, and its research effect is stamped into the research version (see
   [Deep Research and the release
   engine](developer-reference/deep-research.md)).
8. **Documents.** Run `uv run python scripts/settings_details.py --write`; describe the setting in
   [`business-logic.md`](business-logic.md) and, for an album-choice rule, in
   [`album-choice-rules.md`](album-choice-rules.md).

### Add a migration

1. Add a new revision after the head under `src/beatneat/db/migrations/versions/`; never edit a
   published migration.
2. Update models, repositories, constraints and triggers together. A new foreign key needs its index
   in the same migration (`tests/integration/test_v0781_foreign_key_indexes.py`). A trigger added,
   renamed or removed changes `db/required_triggers.REQUIRED_TRIGGERS`
   (`tests/unit/db/test_v08xaf_required_triggers.py`).
3. Keep SQL within SQLite 3.37.2 (see [Database and migration
   policy](#database-and-migration-policy)).
4. Cover a fresh install, an upgrade from the previous head with data, a downgrade and a
   re-upgrade. Add the migration test filename to `_REAL_MIGRATION_MODULES` in
   `tests/conftest.py` to exercise the packaged Alembic chain. Run
   `tests/unit/test_database_template_policy.py` to check the list.
   A downgrade that refuses while data would be lost puts its check in a module-level
   `refuse_downgrade(bind)` and calls it first in `downgrade()`. The migrations' `env.py` runs
   every such check of a downgrade before its first step. Each step commits on its own, so a
   refusal found at a later step would leave the database part-way down (0.8.62).
   Each revision runs in one transaction with its stamp (0.9.10). Don't commit, `VACUUM` or change
   `PRAGMA foreign_keys` in a revision: `tests/unit/db/test_interrupted_upgrade.py` finds a change
   outside the transaction.
5. Update `packaged_revision()` in `installer/native_backup.py` and the supported revisions
   in `application/diagnostics.py`. Artifact verification counts the migrations in the tree.
6. Update the schema-head references in this guide, [`architecture.md`](architecture.md),
   [`development.md`](development.md) and [`project-status.md`](project-status.md).

### Add a compressed column

Large stored documents are compressed losslessly by `db/compressed_text`: a value over 512 bytes of
UTF-8 is stored as a BLOB (`MCZ` + format 1 + zlib) and every read returns the exact text. To store
another column that way:

1. **Type.** Give the model column `CompressedText()` (a `TypeDecorator`: compress on write while
   `database_compression` is on, decode on read; a compared value binds as plain text). Add the
   column to `compressed_text.COMPRESSED_COLUMNS` and a `CompressionTarget` to
   `application/database_compression.TARGETS` so the conversion converts its old rows.
2. **SQL.** Every SQL text that reads the content (`json_extract`, `json_each`, `LIKE`, `instr`, a
   comparison, a raw `SELECT` whose result is parsed) wraps the column in `mp3_cleaner_document(...)`
   (`compressed_text.sql_text`, or `stored_document` for SQLAlchemy). The function is registered on
   every connection (`db/engine.register_sqlite_validation_functions`, and every SQLAlchemy engine
   of the process through an `Engine` connect hook). `length()`/`octet_length()` then measure the
   stored bytes. `tests/unit/db/test_v08xz_document_access.py` names any SQL text that reads a
   compressed column without the function.
3. **Schema.** A CHECK constraint, trigger or expression index that reads the content sees the
   BLOB. A trigger may call `mp3_cleaner_document` (triggers only run on writes); a CHECK, an
   index or a view must not call any application function (plain SQLite, `quick_check`,
   `integrity_check` and `VACUUM INTO` must keep working without the application; since 0094 none
   does, and `tests/unit/db/test_v0836lm_plain_sql_checks_migration.py` fails when one does). A JSON CHECK cannot pass a BLOB: store the compressed form beside the text column
   as the journals do (`payload_compressed`, the text column NULL, migration 0091), and copy the
   fields an expression index reads into plain indexed columns. An append-only guard allows the
   one encoding-only UPDATE (see `0091_compressed_documents._guard_condition`).
4. **Tests.** A byte-for-byte round trip, mixed old and new rows, the setting off, each query on
   compressed rows, and the conversion run.

### Add a journaled repair or conversion

Follow an existing family such as `library.riff_wrapped_mp3.*` or `library.mp2_in_mp3.*`:

1. A read-only `candidates` or `audit` operation lists what qualifies.
2. `preview` binds each file's bytes (size, modification time, SHA-256) into a confirmation id.
3. `execute` journals each file in an append-only table declared with a journal spec
   (`db/media_repair_journal.py` or `db/plex_repair_journal.py`): `STARTED`, a verified staged
   copy, the original moved to managed recovery under the recovery folder, the result promoted
   without replacing a file and verified, then rescanned.
4. `undo` restores the original from recovery after checking that the result is unchanged; an
   interrupted entry is undone the same way. Nothing is ever deleted.
5. `journal` lists the entries. Startup recovery resolves interrupted entries.

The format conversion preview is assembled in `application.format_conversion_preview`. It
matches scope rows to exact file identities, proposed destinations, companion copy plans and a
recovery capacity assessment for Replace. Its audio plan records encoder input rate, decoded
rate, effective PCM depth and container depth separately. Both previews use the chapter facts from
`read_conversion_tags`. After any cut, `domain.chapters.preview_chapters` counts stored pictures and
checks the 28-bit ID3 tag size and 32-bit M4A track duration at the output rate. The Sound workshop
uses these counts for the new file size and the drive check. The bitrate describes the audio.
`audio.format_conversion_codec`
builds bounded FFmpeg arguments for an owned stage and its independent PCM reference. An active
lossless cap uses the transformed audio as that reference. Its filters come from
`audio.sound_filters`, which the Sound workshop shares: soxr where this FFmpeg has it, and dither
seeded by the source SHA-256 after a cap or a gain. `audio.format_conversion_verification` checks the actual output
format, PCM shape and complete decode, then exact PCM identity or decoded duration and a matching
Chromaprint fingerprint. A reference that went through the same filter can be wrong in the same way.

The codec also reads the source without any filter (`audio.song_sound`, which refuses one that
fails its own checksum). `audio.channel_proof` compares the finished file with that unfiltered
read at the planned gain. It uses a single delay for the whole file and records signed averages,
power, peaks and sample changes for each speaker. See the
[thresholds and synthetic trials](developer/conversion-sound.md). Preview checks the source
sound and destination permissions without creating a file, then the fingerprint if required.

The shared preview request accepts `convert_matching` (off by default). A matching row counts in
`already_count` and has no write authority. The name-only count cannot establish audio quality.
Conversion workers share identities for new folders and keep them in the verification evidence.
Undo works from the target upwards, checking each identity before removing an empty folder.
Successful scans marked `after_write` remain durable jobs and are filtered before Activity's limit.
The runner must request the whole-track fingerprint and repeat the
probe on input whose bytes are bound to the transaction. `application.format_conversion_transactions`
records intent, stages with bounded workers and serializes publication and Undo. A separate SQLite
plan binds the exact preview to one durable run. In a read-only desktop wizard, the verified
server keeps that plan and owns the run and its Undo. A new wizard selection can connect to
the current writer. The WAV and SHN to FLAC preset remains available.

Audio leveling and BPM and key use the verified tool service from both Tools and Library.
The page retains the service it used to count or open a run. Its measurement, exact preview,
confirmed Apply and receipt Undo stay bound to that writer. Loudness measurements retain
quiet blocks for both gates after gain. A separate fourfold interpolation follows the loudness
measurement, so padding the peak check never adds a loudness block. Frame gain and re-encoding
both require a fresh peak check on the finished audio. Mood uses the desktop writer.

### Add an audio format

A format needs a registry entry in `audio/formats.py`, a backend whose writer verifies the managed
values and whose audio digest excludes every tag, the tag-preservation call in its staging and
artwork writers, plain-language texts for its finding codes in `domain/source_damage.py`, a
synthetic builder in `audio/synthetic_media.py`, and the per-format parametrizations in
`tests/integration/test_v0741_multiformat_file_transaction.py` and
`tests/unit/automation/test_v0741_multiformat_full_auto.py`. See
[Audio formats, conversions and
repairs](developer-reference/audio-formats-conversions-and-repairs.md).

### Change the integrity audit

A change to what the integrity audit reports gets a new `AUDIT_VERSION` in
`domain/audit_currency.py`. Extend `audit_version_current` there to say which saved verdicts the
new audit judges again, and its SQL mirror in `db/audit_currency_sql.py` the same way;
`tests/unit/db/test_v0863_audit_currency_sql.py` compares the two.

- Read a saved verdict through `audit_currency.effective_integrity_state` (or `effective_verdict`):
  a verdict the new audit does not stand behind is `outdated`, never damage.
- A planner's damaged-source rule reads `write_readiness.stored_integrity` (many files) or
  `record_integrity` (one file). Both judge an outdated damage verdict again in memory, read-only.
- A repair's decision reads `write_readiness.repair_verdict`: an outdated failure is judged again
  in memory, and one that cannot be judged stays `outdated`. Full Auto's trim and header rewrite,
  its source-health gate, the cover write's trim and the Write a cover page use it
  (`write_readiness.repair_needed`) and leave such a file out with a plain reason; never repair on
  an outdated finding alone.
- Review's Apply plans from `apply_repairs.stored_damage`, where a finding that could not be judged
  again has the state `outdated` (`plan_unknown`, "Check again first"). `run_repairs` checks a
  confirmed plan's verdict again before its first repair, and a confirmed cover plan decides its
  trims again (`service._cover_trims`): a confirmation binds a file's bytes, not its audit.
- Library Albums opens Write a cover with the selected record IDs. Both use
  `CoverChooser` inside `CoverSources`. The tool passes its audited subset to
  `set_album` using the same `grouped_covers` as `artwork.album_covers`. A selection
  can be smaller than the indexed album. The card checks the donor or discovery on
  a worker, then binds the preview digest. A thumbnail never authorizes a write.
  A kept song needs its own exception for this choice. Check decisions again when
  planning and before submitting each confirmed batch.
- The Write a cover page groups confirmed plans into requests of at most 500 tracks.
  Each request uses the original confirmation identifiers. Only a completed request with
  receipts for all expected tracks can start the next. Keep the receipts from earlier parts
  for Undo even when a later request fails.
- Read only a current finding as a hint (the Full decode check's wrong-header hint uses
  `audit_currency.saved_verdict_current`).
- In Full decode check, keep the exact paths from the Library menu for the whole run,
  including Continue. For selected files, match fresh findings to those paths before
  reporting completion. A missing result cannot authorize a replacement.
- For the changed-files preview, run and results, pass the same nonempty list of absolute
  paths in the paths field through automation call, HTTP or MCP. The folder option is separate.
  The checkpoint and any agreement to accept a group of saves bind the file list. Only the
  selected decisions can be undone from this view.
- The paths field of the backup comparison checks only those names in their matching mirrors.
  Its checkpoint includes the ordered file list and the listing revision. A selected result
  never supplies restore authority or joins a Library manifest. Use the report ID alone to
  page a saved report.
- `library.integrity_recheck.run` audits the outdated verdicts again and saves today's. Its
  `which` can also be `never_checked` or `all`, and `folder` or `paths` narrow it.

### Add a stored credential test

Keep the provider identifier in `domain/credential_test.py`, target selection and Network
privacy in `application/credential_test.py`, and the fixed request and response mapping in
`providers/credential_probe.py`. Reuse the existing OS credential reference and provider
throttle. A test uses the least expensive authenticated read that shows whether the key
works. Build it with the pinned transport, a narrow timeout and response limit, and no
redirect, retry, inference, recognition or write. Map the response to a known status.
Return only a plain message and any explicitly allowed, checked account identity. The
typed and generic transports accept a provider name and delegate to the same operation.

### Add a provider

Providers live behind the bounded transport in `providers/http.py` and receive their cache and
clock by injection. A new provider needs a gateway with strict response validation, a versioned
cache namespace, a per-provider rate limit, terms and quota notes in
[`providers.md`](providers.md), and offline tests with synthetic payloads. It may propose evidence;
it never writes media or bypasses Review. Credentials come from the OS keyring through
`providers/credentials.py` and never reach logs, caches or provider-result payloads.

For AcoustID, `providers/acoustid_keys.py` resolves the application identifier. A configured
keyring reference takes precedence even if the store cannot resolve it. With no reference,
the reader accepts ten ASCII letters or digits and an optional LF or CRLF from
`src/beatneat/assets/acoustid-application.txt`. The repository supplies an empty file.
The release maintainer supplies the identifier for official builds. Anyone building independently
or distributing a fork should [register their own application](https://acoustid.org/new-application).
Keep the identifier out of diagnostics and use synthetic fixtures in tests. The user's key
always stays in the credential store.

First-run **Connect account…** saves only online permission and an optional application
override before opening the same approval dialog used in Settings. Approval stores the user key.
**Finish** commits the remaining choices, including the tool path and the optional read-only
scan request. The Windows tool dialog uses the guided installer's pinned archive checks.
Its files live under `programs` in the data directory and follow the existing uninstall policy.

### Plugins that propose

Plugins are built in phases; this version has the guards, the WebAssembly host, the operating
system's layers, plugin runs, their dispatch on the shared job controls (the desktop's Run…,
`library.plugins.run` and `library.plugins.results`), plugin evidence in Deep Research and the
example plugins. The pieces:

- `domain/plugin_manifest.py` (the manifest, permissions, grants and limits),
  `domain/plugin_package.py` (the package rules and `FILES`), `domain/plugin_proposals.py` (what
  a proposal may carry) and `domain/plugin_provider.py` (the reserved `plugin:<id>` provider,
  `is_plugin_provider` and the origin badge);
- `application/plugin_trust.py` (Ed25519 signatures and the reviewed list; `REVIEWER_KEYS` is
  empty until the first list is signed), `application/plugin_packages.py` (reading and unpacking),
  `application/plugin_service.py` (install, update, grant, enable, disable, remove, each preview
  bound to a stored, single-use `confirmation_id`), `application/plugin_proposals.py` (proposals
  into Review, rate limited and journaled) and `application/plugin_host.py` (one batch:
  admission, views, limits, broker, runtime, sink and journal);
- `application/plugin_wasm.py` (`FrameSession`, the frames in and out; `WasmRuntime`, the
  engine in-process for tests), `application/plugin_broker.py` (what a running plugin may ask
  for) and `application/plugin_frames.py` (the JSON frames, read strictly with Pydantic); the
  world is `src/beatneat/assets/plugins/wit/plugin.wit`;
- `application/plugin_process.py` (`ProcessRuntime`, the default: the plugin-host child, its
  driver and the Linux and macOS launchers) and `application/plugin_sandbox_windows.py` (the
  AppContainer, the job and the runtime folder);
- `plugin_host/` (`engine.py`, `component.py`, `child.py`, `wire.py`, `linux.py`): what the child
  runs, standard library and wasmtime only, so it runs unchanged inside the sandbox;
- `db/plugin_repository.py` and migration `0140_plugins` (`plugins` with its `revision` and
  `files_sha256`, the append-only `plugin_journal` and `plugin_candidate_origins`, the single-use
  `plugin_confirmations`, `plugin_store`, and `plugin_evidence`, each track's newest evidence from
  each plugin's source, replaced by its next batch). The migration is provisional and is changed in
  place while 0.8.62 is built: a development database already at `0140_plugins` from an
  earlier commit of this branch has to be recreated (a new data folder, or delete the test
  database), because Alembic will not apply the revision's later columns and tables to it (or,
  since 0.8.61 was merged, 0.8.61's 0134 and 0135 that now come before it);
- `automation/plugin_operations.py` (`system.plugins.*`, always `origin="automation"`) and
  `automation/plugin_runs.py` (`library.plugins.run`, an operation run with checkpoint hooks, and
  `library.plugins.results`; see **Dispatch** below);
- `application/plugin_evidence.py` (Deep Research's plugin evidence step: the stored evidence of
  enabled plugins' installed versions, labelled, of the plugin kind and source; None while
  Plugins allowed or Plugin evidence in Deep Research is off);
- `ui/plugin_run_dialog.py` (`PluginRunDialog`, the desktop's Run a plugin, and
  `PluginRunWiring`, owned by `ToolsWiring`: the window's one `OperationRunJob` of
  `library.plugins.run`, registered as a tool job, followed again after a restart, and paused on
  close) and `ui/server_job_on_close.py` (the close-window seam, below).
- `ui/plugin_manager.py` (Settings > Plugins > Installed plugins: the installed list,
  `PluginPreviewDialog` for install, update and permissions, which previews again at every tick
  and executes with that preview's confirmation, `PreviewConfirmDialog` for remove, and Remove
  plugin sandbox; every call runs on `BackgroundCalls`, off the GUI thread, on the desktop's own
  `PluginService` with `origin="desktop"`);
- `application/plugin_sandbox_cleanup.py` (Remove plugin sandbox: every registered AppContainer
  profile named `MP3Cleaner.PluginHost` or `MP3Cleaner.PluginHost.<digest>`, matched without
  case because Windows keeps monikers in lower case, and the data folder's `plugins/host`
  runtime folder; the confirmation is the SHA-256 of what the preview listed). The guided
  installer's uninstall (`installer/flows.run_uninstall`, through
  `SystemActions.remove_plugin_sandbox`, before the data folder is recycled) and the Windows
  uninstaller (`[UninstallRun]` running `plugin sandbox remove --uninstall`) use it.
  `tests/conftest.py` replaces `PROFILE_PREFIX` with a namespace nobody creates, so no test can
  remove a profile the app made on the computer running it; tests that need profiles create them
  under `MP3Cleaner.Test.PluginHost.<random>` and delete exactly those;

**The runtime seam.** `application/plugin_runtime.PluginRuntime` (`availability()`,
`open(plugin, limits, services, deadline)`) and its `PluginSession` (`run_batch` and `finish`,
each with the batch's `Deadline`, `rebind`, `close`) are what a runtime implements;
`HostServices.answer(frame)` is the only way out of the plugin. `default_runtime(host_dir)` is
`ProcessRuntime`. `AutomationService.plugin_runtime` and `plugin_trust` are the injection points;
tests use fake runtimes, test-time keys and fake transports.

**One deadline per batch.** `plugin_runtime.Deadline` is a monotonic end. `plugin_host.run_batch`
makes it after the runtime's one-time `prepare` (on Windows the profile and the runtime folder)
and passes it to `open` and `run_batch`: launching and confining the child, compiling the
component (which cannot be interrupted, so a compile that ends past the deadline fails the batch
as a timeout), instantiating it, `initialize`, the call, and every broker request
(`PluginBroker.bind_deadline`: each fetch's timeouts are what is left, and none starts with less
than a second left) spend it. A session never runs past its own batch limit either.
Preparation stays outside it and explicit: `WindowsLauncher.launch` only starts the prepared
child (it never builds, checks or grants the runtime folder itself), and a launch that still ends
past the deadline fails the batch. The child's watchdog fires at the deadline; the grace after it
(`GRACE_SECONDS`) is only for the child's termination to be seen, and nothing the child sends
after the deadline is accepted (`ChildDriver._in_time`: a reply, a request, a result). The
session's reading of the result, the host's reading of the outputs and the commit check the same
deadline (`FrameSession._results`, `BatchAuthority.on_time` and `accept`), and a child's cleanup
(the close frame, the kill and the reader) has one cutoff.

**Admission and authority.** `plugin_host.admit_batch` reads, for every batch, the settings, the
plugin's record (state, version, package, grants, `revision`), its reviewed-list entry (still
listed, same package, component and author key, not revoked) and Developer mode for a plugin in
development. The views, the broker's hosts (`PluginBroker.rebind`), the session's grants
(`PluginSession.rebind`: a fresh instance is told them) and the limits come from that admission.
`plugin_host.BatchAuthority` is that whole admission, checked again at every **safe point**:
before the broker dispatches a request (after its pacing, `PluginBroker.bind_authority`), when the
plugin's answer is in, and inside the writer transaction that keeps what the batch sent (the
sink's `accept`, and a report's or a finish's store commit). A changed grant, switch (Plugins
allowed, Developer mode) or reviewed list takes effect at the next safe point; there the batch
keeps nothing (`PluginBatchFailed` `authority`, journaled). The broker holds the batch's store
writes in an overlay the plugin reads back; they are committed with the proposals (or, for a
report, in their own transaction) by `PluginRepository.store_apply`, which checks the store's
final state once (1,000 keys, 1 MiB, 256 KiB a value), whatever order the writes came in, and
writes nothing when it does not fit: a store another batch filled meanwhile fails the batch
(`store`). They are dropped when the batch fails.

**The WebAssembly host.** The world has one call each way: the host calls `handle(frame)`, the
plugin may call `host(frame)`, each one JSON frame of at most 1 MiB.

- Each session has its own wasmtime engine with epoch interruption; each call runs under an
  epoch deadline of what is left of the batch, moved on by a timer. The call itself runs on a
  worker thread that the engine waits for only until the deadline and `JOIN_GRACE_SECONDS`: a
  plugin blocked inside a WASI function (`wasi:io/poll` on a clock), which the epoch cannot
  reach, is abandoned (a timeout), and its thread's later `host(frame)` calls are refused unseen.
  The full WASI 0.2 linker stays because a Python component imports it; what blocks there is
  bounded this way, and by the child's watchdog.
- **One memory budget.** `plugin_host/component.resources` walks the component's binary before
  compiling (core and component instantiations at any depth; memories and tables a module
  defines, never the ones it imports). `engine.store_budget` sets the store's limits to exactly
  those counts and gives each memory `plugin_memory_limit_mb` divided by the number of memories;
  a component it cannot count gets `MAX_MEMORIES` parts, and one past `MAX_MEMORIES`,
  `MAX_TABLES` or `MAX_INSTANCES` is refused. Each table holds at most `MAX_TABLE_ELEMENTS`.
  Compilation, tables and the host's own allocations are inside the plugin-host process's cap
  (the budget plus `HOST_OVERHEAD_MB`). wasmtime's bindings lift a string before the host can
  measure it, so the 1 MiB frame check follows the lift: a string is bounded by the plugin's
  memory part, the lift happens in the child, under its process cap, and the app reads only
  length-prefixed, bounded messages.
- The WASI 0.2 context is empty: no arguments, environment, folders or sockets; standard input
  is empty.
- The component's SHA-256 must match the reviewed list's before it is compiled.
- A trap, a timeout, the cap or a broken frame raises `PluginBatchFailed` (`timeout`,
  `memory`, `trap`, `protocol` or `start`; `authority` and `store` from the host); the batch's
  tracks are failed, nothing is recorded,
  the journal gets `batch_failed`, and the next batch starts a fresh instance.
- The broker fetches only from hosts declared **and** granted: HTTPS GET through
  `UrllibTransport` (redirects only to those hosts), at most 5 MB of text, 100 a batch, paced,
  stopped after five failures. It also keeps bounded log lines, the plugin's store (at most
  1 MiB, 1,000 keys, 256 KiB a value) and progress. A refused request is journaled
  (`request_refused`) with the host's name only.
- Without the `plugins` add-on, `availability()` says how to install it and every start fails
  closed.

**The plugin-host process.** `ProcessRuntime` runs the engine in a child process
(`plugin_host/child.py`) and keeps the broker, the journal and the database here. They talk over
the child's standard input and output (`plugin_host/wire.py`: a 4-byte length, a kind byte and
the payload, each kind with its own size limit).

- Every control message is read against a strict schema for its operation
  (`wire.FROM_APP_OPERATIONS`, `wire.FROM_CHILD_OPERATIONS`; the `confined` report's `layers` too):
  an unknown operation or entry, a wrong type or an out-of-range value is a protocol failure that
  stops the child.
- The child reads `hello`, confines itself (on Linux) or checks its token and job (Windows) or
  its Seatbelt profile (macOS), and answers `confined`. The launcher's `verify` must accept that
  report, each layer exactly `true`, or the plugin never runs. Only then does
  `ProcessRuntime.availability()` report `enforcement` `verified` (until then `candidate`).
- The reader thread holds the child to the open exchange: one control answer per control
  message; during a call, requests (each waits for its answer), the result or a failure. A
  message nobody asked for, a second request before the answer, or more than
  `MAX_QUEUED_MESSAGES` messages or `MAX_QUEUED_BYTES` waiting, stops the child at once.
- Each exchange has the deadline in the child and the deadline plus a grace here, and a
  watchdog thread that kills the child at that moment on its own, so a write the child no longer
  reads, or a broker answer, cannot hold the app past it. A wait that ends checks the child's
  exit state: a child that died is a `crash` (or `memory` when the system's limit stopped it),
  one still running a `timeout`. After a timeout or a memory failure the child is stopped; the
  next batch starts a fresh one.
- The child's words are never repeated: the app gives its own reason for each failure kind.
- Windows: an AppContainer with no capabilities **per plugin**
  (`plugin_sandbox_windows.plugin_profile`: `MP3Cleaner.PluginHost.<16 hex digits of the id's
  SHA-256>`, created on that plugin's first start), a job (one process, memory, a hard CPU rate
  cap, below-normal priority, no desktop, `KILL_ON_JOB_CLOSE`), `DETACHED_PROCESS`, the two pipes
  as the only inherited handles, child processes refused, and an environment of `SYSTEMROOT`,
  `PROCESSOR_ARCHITECTURE` and the container's own `LOCALAPPDATA`, `TEMP` and `TMP`. The child can
  read only the runtime folder: a copy of Python, the standard library modules the host imports
  (`HOST_MODULES`), wasmtime and `plugin_host` (`HOST_FILES`), one folder for every plugin, each
  plugin's SID granted read and execute (`grant_runtime`). It is rebuilt when Python, wasmtime or
  the host changes; before it is used again `verify_runtime` checks every file against the sizes
  and SHA-256 digests `ready.json` recorded at build time (no file more, `ready.json` alone never
  counts) and `runtime_acl` that no AppContainer or capability SID may change it. A folder that
  fails is renamed aside and built again.
- Linux: `no_new_privs`, `RLIMIT_DATA` (WebAssembly's reservations are not counted), a soft
  `RLIMIT_CPU` the app raises before each call, Landlock by ABI (read-only beneath the program
  and the system libraries) and a seccomp **allow-list** (`linux.ALLOWED_CALLS`, reviewed call by
  call for x86_64 and aarch64; `openat` and `open` without write, create, truncate or append
  flags; `clone` for threads; `kill`, `tgkill` to itself; `prlimit64` to read; `prctl` to name a
  thread or a mapping; everything else `EPERM`), all before any thread starts. The full layer
  needs Landlock ABI 3 (`FULL_LANDLOCK_ABI`, truncation); ABI 1 and 2 give
  `landlock-partial+seccomp` (`os_full` false, `missing` `landlock-truncate`), which
  `require_os_layer` does not accept. The child refuses to start below the ABI it was asked
  for. A `systemd-run --user` scope (`MemoryMax`, `CPUQuota`) and bubblewrap are added where they
  work. Only the Linux CI shards run the filter for real; here it is checked by a BPF
  interpreter.
- macOS: `sandbox-exec` with a deny-by-default profile, a lower priority and a watchdog
  (`MemoryWatchdog`) that kills the child past the memory cap, and kills it at once when it cannot
  read the child's footprint (`MEMORY_UNWATCHED`).
- Where Linux or macOS gives no layer, the child runs without one (WebAssembly alone, with a
  notice in Settings); Windows never does. A reviewed entry's `require_os_layer` refuses
  WebAssembly alone for that plugin. `system.capabilities` reports `isolation`.
- A frozen build (PyInstaller) has no Python to start the child with, so plugins report
  unavailable there until the packaging gives the host a program.

**Layer tests.** `tests/unit/application/test_plugin_process.py` runs the hostile probe
(`tests/plugin_probes/probe_child.py`, TEST ONLY) inside whichever layer the system has: reading
the database or the home folder, writing a file, a loopback socket, starting a process, reaching
the parent, the environment, memory past the cap, a crash and a hang. On Windows it creates
test-only profiles under a namespace of its own (`MP3Cleaner.Test.PluginHost.<random>.<digest>`)
and its runtime folder, and deletes exactly the profiles its launcher made, and the folder, in
teardown even when a test fails; another run is never touched.
`tests/unit/application/test_plugin_layers.py` checks the seccomp allow-list with a BPF
interpreter, Landlock's rights by ABI, the control schemas and the launchers' commands on every
system. `tests/unit/application/test_plugin_hardening.py` covers the deadline, the abandoned
WASI wait, the memory budget, the pipe protocol with fake children, the watchdog, admission and
authority, and the store's overlay.

**Every automatic approval path checks `is_plugin_provider`**: Approve All (the service and the
desktop), Full Auto's routing and its approved selection, Album mode and the repository's
`_refuse_plugin_approvals`, which also refuses standing reviewer decisions and several plugin
proposals at once unless the reviewed list allows bulk approval.
`tests/unit/application/test_plugin_proposal_intake.py` lists the paths.

**Test components.** `tests/plugin_components/*.wat` are hand-written components (one
well-behaved, and hostile ones: an endless loop, a memory hog, one that starts past a small cap,
an undeclared host, malformed and oversized frames, an oversized proposal, a trap mid-batch, a
wait on a WASI clock; and an ordinary one of two memories at the budget).
Their `.wasm` binaries are committed and rebuilt byte for byte with the pinned wasmtime's own
text parser: `uv run --frozen --extra plugins python scripts/plugin_test_components.py --check`
(or `--write`). The tests skip without the add-on; CI installs it.

**Author tool.** `scripts/plugin_author_tools.py` pins componentize-py 0.25.1 by the SHA-256 of
every wheel (`requirements` prints the hashed requirement; `build` runs the exact command). It
is author-side only, never an app dependency. Its components are not reproducible byte for byte,
so the project reviewer builds the reviewed component from the reviewed source and the list names that one.

**The example plugins and the SDK** (phase 4). `examples/plugins` holds three plugins laid out as
templates (`plugin.toml`, `README.md` with What it does, What it sends where and Permissions,
`CHANGELOG.md`, `LICENSE.txt` (MIT), `src/` and `tests/` of synthetic cases): Library Catalogue
Source (a source, album batches, `services.dnb.de`), Capital Letters Check (a check) and Credits
Index (a report). Each is Python on the SDK, `examples/plugins/sdk/beatneat_plugin` (MIT, standard
library only), copied unchanged into its `src/beatneat_plugin`; `src/app.py` is the component's
entry. Their tests run in the unit lane (`scripts/ci_test_plan.py`, pytest `testpaths`). The
components are **built in tests, not committed** (not reproducible):
`scripts/plugin_examples.py --tools <folder> --check` checks the SDK copies, builds each with the
pinned componentize-py and runs the plugin check on it; with `BEATNEAT_PLUGIN_TOOLS` naming
the tools folder, `tests/integration/test_example_plugins.py` runs each built component in
WebAssembly too. Without it the same flow runs each installed package's reviewed source through
the app's own `FrameSession` (`tests/plugin_native.py`, TEST ONLY). The examples ship unsigned.

**Runs, outputs and reports.** `application/plugin_runs.PluginRun` runs one contribution over a
scope: `plan_batches` (50 tracks, or one album for `batch = "album"`, a large album in parts),
one session for the run, each batch admitted afresh and told its context (`run`, `batch`
`{index, count}`, `album` `{tracks, part, parts}`, the typed `options`), then `finish` after the
last batch, a page at a time for a report (`more`). Findings and evidence
(`domain/plugin_outputs.py`, read as strictly as proposals) go to the run's `outputs.jsonl`; a
report the plugin may write is written **by the host** as a CSV (formula cells written as text,
LF lines) and a JSON file, journaled `report_written`. `should_pause` closes the session between
batches and returns a checkpoint (the next batch, the plan's digest, how far `outputs.jsonl`
reached); continuing starts a new session at the next batch. `save_checkpoint` hears the place
before the first batch and after every batch; `plan` runs a frozen plan instead of planning;
`writes_allowed` is asked before each batch and at each batch's commit (`BatchAuthority.accept`
raises `PluginWritesClosed`: the batch keeps nothing and the run returns paused with
`stop_reason` `writer_unavailable`, a self-pause the run framework keeps for Continue).

**Dispatch.** `library.plugins.run` is `RunSpec(hooks="checkpoint", items=None,
stop="between_items", resume="all", resume_after_stop=True)` in the research lane, so Pause,
Continue and Cancel are the run framework's (`operations.runs.*`, with `outcome` and
`message`; `stop` is the deprecated alias of pause) and its progress is the shared line.
`submit_operation_run` checks the plugin, the contribution and the scope
(`PluginRunOperations.arguments_for_submit`) and fixes the run's folder id
(`_plugin_run_id`, kept by Continue and by the new run that continues an interrupted one). The
first segment resolves the scope (the shared `TempoKeyScope` query over the available Library
folders), plans the batches and writes `plan.json` in `<plugin folder>/runs/<folder id>/`;
later segments read it back, so the Library changing meanwhile changes nothing. The runtime and
trust are the service's (`plugin_service(service).runtime`, `plugin_trust`).

**Durable batches (T0994).** `plugin_host.BatchLedger` writes a batch's findings and evidence
to `outputs.jsonl` (flushed) before its commit, and its receipt (`plugin_run_batches`, keyed by
the run and the batch, append-only) inside the commit's transaction, with the batch's journals
(`run_batch(ledger=...)`, the sink's `also`). `PluginRun._resume` moves the saved place past
every receipt after it before the session opens, and cuts lines no receipt covers. The finish
holds its pages' store writes (`finish_page(hold_store=True)`, `PluginBroker.new_page`) and
`plugin_host.commit_finish` keeps them, the journals, the publication (decided with the record
read in that transaction) and the finish receipt together; report files are staged before and
renamed after, and `PluginRun._finished` completes a run whose finish receipt landed. Plans
carry each slot's inventory id (`PlannedBatch.ids`); `run_batch(ids=...)` skips a slot whose
path names another record, and `TrackSnapshot` (id, size, modification time) is checked again
in the sink and the evidence write before anything is kept for a track.

**The writer permit (T0998).** `automation/writer_permit.WriterPermit` is a dispatched run
segment's `writes_allowed`. `admit` (at the segment's start) needs `derived_writes_allowed`, a
held `service.writer_lease` and the `writer_leases` row naming its holder; it keeps that holder,
the claim's `acquired_at` and the lease's `acquired_count`. Calling it (before each batch and
journal) reads the row again. `holds_in(session)`, which `plugin_host` calls inside each
commit's transaction (`BatchAuthority.accept`, the journal transactions), runs an `UPDATE` that
changes nothing and applies only to that row: the driver begins the transaction there, so
SQLite's write lock is held from the check to the commit (a plain read would not bind it). A
row naming another acquisition, or a lock it can't get, raises `PluginWritesClosed`: the batch
keeps nothing and the run pauses as `writer_unavailable` with its place kept. Without a writer
lease the permit uses the cached check alone.

**The close-window seam.** `ui/server_job_on_close.server_job_on_window_close(settings)` returns
what closing the window does to a server job this window follows: `keep_running` (today's
answer, the default of 0.8.62's "When you close the window during a server job") or `pause`.
The 0.8.62 integration wires `UserSettings.server_job_on_window_close` into it in one line.
`PluginRunWiring.shutdown` uses it for a run on the automation server; a run in the window's
own process always pauses durably (`OperationRunJob.pause_for_close`).

**Author tools and the reviewer signing step.** `application/plugin_author.py` is
`beatneat plugin check` (the layout, the manifest, the README, the changelog, the licence, the
package rules, `memory_needs` and a contract run in WebAssembly alone with no network) and
`plugin pack` (a deterministic, signed `.mp3cplugin`). `application/plugin_signing.py` keeps the
reviewer and author keys in the keyring (`KEYRING_SERVICE`), exports public keys only, and signs
a reviewed list only when its SHA-256 is the preview's (`preview_list`, `SigningKeys.sign_list`).
Key creation is serialized across processes (`exclusive`, a lock on `plugin-signing.lock` in the
data folder) and reads the key back; the keyring's own error texts never reach the output
(`KEYRING_UNREADABLE`, `KEYRING_REFUSED`); the list and its signature are written into a private
staging folder, checked as written and published together as a new (or empty) folder
(`publish_pair`);
the desktop has the same in Settings > Plugins > Installed plugins > Reviewer signing
(`ui/plugin_signing_dialog.py`). Tests give `SigningKeys` a fake keyring backend and keys made in
the test; `default_backend` (the real keyring) is patched to fail in them.

**Pins.** `uv.lock` holds every wheel's hash; these are the ones checked here.

- `cryptography==51.0.1` (a direct dependency): sdist
  `1f763c5bcb70bd3edcf94ba085ea576de3e1f8ca77703b7c06838a67762d7483`; `cp311-abi3-win_amd64`
  `4cff43c6fde29acf0466adca952a9be5832e08fc4486d2e2bc500578b15c4854`;
  `cp311-abi3-manylinux_2_34_x86_64`
  `17805e0fa1d90997b0841d4091e7f96b333af9ad5807f6dfee3ea2e630f5ed54`;
  `cp311-abi3-macosx_11_0_arm64`
  `bd30acaa76c9f3a0037cb2a9250558bf207b98b9fc97dc1322654986f8a789c2`. It is imported only when
  a signature is checked and fails closed without it.
- `wasmtime==51.0.0` (the `plugins` extra): sdist
  `36f2c67d8d951b1724d64d7a0f5a6c5464cc404e416e6325dd766d278fecacf9`; `win_amd64`
  `ee0f1c5da515e1b8caaeb755102421a610704777830771d06290fb1e37a9cc49`; `manylinux1_x86_64`
  `cb4a48bae3de3c0ca99a67e05debbe4bfe48bea7f25ac71ee42fb3fd681ef93c`; `macosx_11_0_arm64`
  `ace48412f269c8f29eb9f160b5259c7895720f986f99a8e84a625bba2d457913`; `macosx_10_13_x86_64`
  `caa082345cef1a9d70d493a105f620e3c881b9e9a515b153b1d4a5e5bc14e5aa`.
- componentize-py 0.25.1 (author tool, not in `uv.lock`): `cp39-abi3-win_amd64`
  `c7fd552fb0849858b0c1e8981543ed5dff4b0cc1597a8ea0bc26a495786dc0c6`, and five more in the
  script.

## Database and migration policy

The ordinary desktop CLI can validate an unstaged SQLite library on a temporary database while
the desktop imports. The startup worker still checks update admission before opening the real
database. A staged or unreadable SQLite bootstrap follows the normal admitted activation path.

Desktop startup performs scheduled maintenance, database open and migrations, settings
load and lease acquisition on one worker. The GUI thread builds and shows the window.
The desktop writer then checks interrupted work on a separate thread while the window
can browse. It refuses changes until recovery finishes. Home follows each check.
The shared startup reporter emits states and counts as work finishes, using the
same step names in terminal logs for the applicable steps. The observer carries no
exception messages or file paths, and a slow or closed observer cannot authorize a write.

The native screen uses the saved appearance preference when it is available before the
database is opened for writing. The timing cache contains only step names, measured
durations, and database sizes. Counted migrations get a running estimate from their
completed revisions. A whole SQLite check or compaction shows elapsed time, with a
separately labelled usual duration only when a past measurement used a similar-sized
database.

- Startup upgrades the application database to the packaged head before enabling the writable UI,
  marks abandoned jobs interrupted, recovers incomplete transactions and projects
  filesystem-complete operations.
- Diagnostics never migrate or modify the source database and never create its sidecars.
- History and transaction journals are append-only. File Undo derives target, staging and after
  identity from its committed parent; artwork Undo derives backup, staging and after identity.
  Execution snapshots are exact and single-use.
- Write SQL for SQLite 3.37.2: a `RAISE(...)` message is one string literal, and no syntax or
  built-in newer than 3.37.2 is used. A newer built-in the code needs gets a Python fallback in
  `db/engine.SQLITE_FUNCTION_FALLBACKS`. `tests/unit/db/test_v0794_sqlite_portability.py` scans
  every SQL text and trigger.
- To change a `CHECK` constraint, rebuild the table in a new migration (copy, drop, rename,
  recreate the indexes and every trigger `db/required_triggers.REQUIRED_TRIGGERS` names for it;
  rebuilding `inventory_records` recreates `trg_cover_facts_stale_identity`); the downgrade maps
  new values back.
- Describe every new table and column in `docs/data-model/descriptions/` (its purpose, its
  writers and readers, its retention, each column and a JSON column's main fields), then run
  `uv run python scripts/data_dictionary.py --write`. `tests/unit/test_data_dictionary.py` fails
  on a table or column without a description ([Keeping the dictionary
  current](data-model.md#keeping-the-dictionary-current)).
- Identification treats an explicit `Artist - Title` filename and measured/reference duration as
  strong, independent evidence. Do not restore raw AcoustID confidence as authority over a
  conflicting filename or reduce a material length mismatch to a cosmetic bonus.
  `review.proposal_quality.audit` stays aggregate-only: no paths or identifying tag values in its
  response. Approval enforces the shared album gate; a disabled UI button is not a safety boundary.

### Audio review and diagnostics

Use `ui/audio_problems.py` for audio diagnostics and `ui/messages_tools_audio.py` for the
display text. Keep the original diagnostic in the support log. Integrity check asks
`RepairFiles.fitting_repairs` for read-only advice on its results worker. Pass the matching
paths to Repair files. That tool still builds its own preview and requires confirmation.

Hidden songs is an explicit Repair files choice. Its worker uses Windows directory entries
for the initial check and reads file contents only for matches. Keep it out of Apply and the
Integrity check defaults. The audio repair journal records the
identity before and after the mark change. No backup copy is made. Recovery and Undo dispatch this kind separately
because no audio was staged or replaced. Both bind to the song's bytes and never to the file
number or its times, which change when the song is renamed or restored.

Leveling review keeps summaries between passes. It fetches original loudness histograms
in batches of up to 256 source keys, streaming one song at a time for the exact calculation.
A selected preview still validates the full measurement scope and album membership.
New album membership tags use `BEATNEAT_REPLAYGAIN_ALBUM_MEMBERSHIP`. Read the earlier
`MP3_CLEANER_REPLAYGAIN_ALBUM_MEMBERSHIP` as the same field.

### Selection size and history

The Albums controller passes inventory IDs to a worker and delivers the ordered paths to the
window. Large explicit inventory filters bind a JSON array to SQLite. Cover batches carry the
same selection ID across requests. The artwork journal stores it alongside the transaction
evidence. Home and Activity read earlier matching receipts past the display boundary. Records
without an ID retain time-based grouping.

For a large rename, pass `selected_paths` to `library.rename.batch.preview`. The planner
holds partial albums. Only the confirmation for keeping copies is available. Each album
reuses the existing playlist, identity, backup and Undo checks. Activity uses the preview ID
and the individual copy receipts for a single Undo. New Library removals carry their selection
ID in the recovery journal too.

## Testing pointers

Recognition tests use generated PCM and fake HTTP. The application prepares a bounded
source snapshot, decodes one 16 kHz mono WAV excerpt and requires playback completion and
permission in the local dialog. The dispatcher checks the same source, quote and limit,
verifies Network privacy and the active desktop writer, and commits a receipt before sending
through the fixed pinned HTTPS transport. The final checks run again just before dispatch.
Tests cover overlapping offers, uncertain charges, stale bytes, audio size and duration,
replay, and the separate read-only `review.recognition.get` operation.

`0133_recognition_attempts` guards one reservation per inventory ID and discovery time
and one per exact source SHA-256, indexed across inventory rows.
The receipt holds the cap, dated source of the quote, terms version, source digest and clip
digest. An immutable outcome row keeps only charge state and supported attribution fields.
An attempt with unknown billing counts toward the limit and remains reserved. A refusal
before dispatch records a zero-charge outcome and keeps the attempt. Changing the pilot
switch, invoice quote or total limit requires desktop Settings confirmation. The paid request
path has no purchase, redirect or automatic retry. See
[AudD prepaid recognition](providers.md#audd-prepaid-recognition).


| Need | Where |
|---|---|
| Commands, lanes, coverage gates, CI, Graphify, packaging, release | [`testing-ci-release.md`](testing-ci-release.md) |
| Fast and full local runs, xdist, environment and `AppSettings` | [`development.md`](development.md) |
| Writable-path regression suite | `tests/unit/application/test_metadata_mutation.py`, `test_artwork_mutation.py`, `tests/integration/test_file_transaction_recovery.py`, `test_artwork_recovery.py`, `test_file_projection.py`, `test_artwork_projection.py` |
| Documentation contract (settings, operations, links, anchors, icons, diagrams) | `tests/unit/test_documentation_contract.py` |
| Interface parity and release hygiene | `tests/unit/automation/test_v0769_interface_parity.py` |
| Settings informationals | `tests/unit/test_setting_details.py` |
| The data dictionary: every table and column described, the pages current | `tests/unit/test_data_dictionary.py` |
| Synthetic UAT sandbox | `tests/integration/test_uat_seed.py`, `tests/ui/test_uat_workflow.py` |
| Parts of the window built on first open (Duplicates, Tools, Analytics, Help's guide, Settings' info buttons): open them before looking their widgets up | `tests/ui/lazy_pages.py` (`open_workspace`, `build_page`, `build_everything`); [developer/main-window-map.md](developer/main-window-map.md#pages-built-on-first-open) |
| Start-up time on a UAT sandbox (imports, construction, style sheet, first paint, each page) | `scripts/measure_startup.py`; guard in `tests/ui/test_v08xq_faster_startup.py` |
| Help's full guide opening complete (first paint, view complete, scroll-range changes, longest pause) | `scripts/measure_startup.py --open-help SECTION --size WxH`; guard in `tests/ui/test_v0827u_help_build.py` |

Tests are network-isolated by default, use temporary SQLite databases cloned from a migrated
template, synthetic media and provider doubles, and must never contact a real Plex server or
provider. See the [Tests and CI](developer-reference/tests-and-ci.md) reference below for the test
seams.

## Rules that must persist

- Exact staged Git bytes define a release candidate; tests against an older tree are not evidence
  for a newer tree.
- Published history is repaired with follow-up commits; never amend or force-push it.
- Release gates are separate: tests and coverage, static and security checks, Graphify, artifacts,
  isolated install, push equality, CI, tag and release, UAT.
- Production-library UAT is read-only. Writable UAT uses synthetic fixtures.
- No-overwrite promotion and cleanup preserve concurrent pathname replacements.
- Cancellation retains ownership of DNS, open and read helpers until bounded completion and closes
  late responses; it never abandons live I/O.
- Provider URL validation repeats for every initial, redirect and final destination.
- Row-selection pointer targets are at least 24 x 24 pixels, in addition to keyboard and
  screen-reader access.
- Large provider, bulk-edit, batch-removal, plugin or unattended-automation work needs a design
  proposal and an explicit safety review before implementation.

## Safe troubleshooting

| Symptom | Safe diagnosis and action |
|---|---|
| `fpcalc` blocked or unavailable | Confirm the configured executable in Settings and install official Chromaprint 1.6; never fabricate a fingerprint result. |
| Provider credential blocked | Keep lookup disabled until both AcoustID API keys exist in the OS keyring and the database stores only its `keyring:` reference. Never paste credentials into logs, issues, tests or chat. |
| Provider timeout, retry or failure | Preserve the distinct persisted state; check the opt-in switches, the bounded rate and deadline policy, and the sanitized logs. Never turn a failure into no-match or success. |
| Apply or artwork action disabled | Require a current approved Review context, a selected candidate or cover where applicable, no conflicting job and a recovery folder outside the library. Never bypass the UI with raw SQL. |
| Apply reports "not a verified MPEG Layer III stream" | The bytes are AAC/ADTS, MP2, RIFF-wrapped audio or another codec under an `.mp3` name, or no valid Layer III frame follows the ID3 boundary. Preserve the source and its backup; use the content-mismatch audit and the matching conversion or repair rather than weakening the writer guard. For MPEG Layer II audio, Apply's preview already names the MPEG Layer II conversion (`library.mp2_in_mp3`). |
| An M4A "declares more bytes than the file holds" | When every audio sample is inside the file (audio taken out of a video download), the audit notes a stale container size, not damage; `audio.repair_mp4_container` corrects the size field alone, and Apply runs it first under Repair it first. When samples run past the end, the copy is truncated and stays damaged. |
| Undo refuses after a byte-identical restore | Undo accepts SMB timestamp and file-id normalization when size and SHA-256 still match. Byte drift, occupied paths, links or reparse points, or a changed backup still fail closed. |
| Duplicate removal unavailable | Require a current group and member with an unchanged size and modification time. The volume must support recoverable removal; never add a permanent-delete fallback. |
| `integrity-check` fails | Stop writable work. Preserve the database and its sidecars; do not migrate, repair or inspect private rows without the user's consent. Reproduce only on an owned copy. |
| `RECOVERY_REQUIRED` | Preserve database, source, target, staging and backup bytes; do not overwrite, delete, retry or rename anything until identities and the recovery tests are reviewed. Check `history.recovery_attention` first: a write whose destination holds exactly its after bytes and whose backup holds exactly its before bytes is rolled forward (*Committed write not recorded*); a write stopped at its intent whose source, backup and target prove nothing was published is closed (*Interrupted before promotion*, its incomplete staged copy moved to `<backup>/interrupted-stage/<operation>/`); a write a later committed write replaced is closed (*Superseded by a later write*). |
| Local tests differ from CI | Run `uv sync --all-groups --frozen`, clear inherited Python variables, use Python 3.12.10 and uv 0.12.1 where parity matters, and rerun the focused failing gate. See the Linux CI differences in [`testing-ci-release.md`](testing-ci-release.md#linux-ci-runners). |
| Graphify stale or incomplete | Run the pinned isolated Graphify command, inspect manifest, report and HTML synchronization, and do not treat exit code zero alone as proof. |

## Subsystem reference

The technical detail of every mechanism lives in the companion [developer
reference](developer-reference.md), grouped by subsystem and folded so each page stays readable:

| Subsystem | What it covers |
|---|---|
| [Scanning, inventory and paths](developer-reference/scanning-inventory-and-paths.md) | Discovery walks explicit roots and selections iteratively (`filesystem/discovery.py`), `application/scan_service.py` inspects tags and audio facts, and `inventory_records` holds the current projection that every paged view reads. |
| [Audio formats, conversions and repairs](developer-reference/audio-formats-conversions-and-repairs.md) | The format registry (`audio/formats.py`) maps each extension to a backend with the same contract: a container check before staging, managed values read back and an audio digest that must not change. |
| [Identification and the MusicBrainz mirror](developer-reference/identification.md) | `application/fingerprint_service.py` and `application/identification_service.py` turn a Chromaprint fingerprint into persisted candidates and evidence through AcoustID and MusicBrainz (or a self-hosted mirror). |
| [Deep Research and the release engine](developer-reference/deep-research.md) | `application/deep_research_service.py` searches filename and tag cues, opens recordings and catalogs, and ranks original-release proposals through `application/release_policy.py`, the curation rules and `proposal_quality`. |
| [Review, reviewer decisions and History](developer-reference/review-and-history.md) | Review reads persisted dossiers and records immutable decisions; durable reviewer decisions (`reviewer_decisions`) carry a reviewer's standing choices into later research and Full Auto. |
| [Full Auto, tranches, batches and operation runs](developer-reference/full-auto-and-runs.md) | Full Auto (`AutomationService` preview and execute) approves and writes only what its evidence gates allow. |
| [The write path](developer-reference/the-write-path.md) | `application/metadata_mutation.py`, `bulk_metadata_mutation.py`, `artwork_mutation.py` and `filename_rename.py` execute exact manifests: intent, verified backup and staging, no-replacement promotion, projection, recovery and Undo. |
| [Artwork](developer-reference/artwork.md) | `application/artwork_service.py` discovers, ranks and validates covers from the catalogs, the Cover Art Archive, Discogs, local folders and Plex; reviewed covers, representative covers and folder artwork each have their own rules. |
| [Duplicates](developer-reference/duplicates.md) | Duplicate copies of one recording are proven by fingerprint and audio evidence, ranked by the duplicate-quality model, removed recoverably in journaled batches, and leave their user data and playlist entries to the retained copy. |
| [Plex](developer-reference/plex.md) | `application/plex_integration.py` and the `automation/plex_*` modules compare, synchronize, check, regroup and repair Plex items through Plex's HTTP API, with journals for every repair. |
| [Media server integrations](developer-reference/media-servers.md) | Verified write receipts drive scoped Jellyfin, Emby and Navidrome updates. Lidarr checks use explicit folder mappings. |
| [Library audits](developer-reference/library-audits.md) | Read-only audits report structural damage, credits, release ids, stale frames, track totals, coverage and contradictions; each repair they offer is a separate previewed operation. |
| [Settings, curation rules and profiles](developer-reference/settings-and-rules.md) | `config.UserSettings` holds every setting; `ui/setting_details/` explains each one; `application/settings_profile.py` exports and imports portable profiles; `application/rule_conflicts.py` reports rules that contradict each other. |
| [Automation service and transports](developer-reference/automation-service.md) | `automation/service.py` is the one service behind the desktop, the CLI, the HTTP API and the MCP server. |
| [Desktop UI](developer-reference/desktop-ui.md) | The PySide6 shell renders paged queries, runs work on background threads and holds the database writer lease while it writes. |
| [Database, migrations and retention](developer-reference/database.md) | SQLite through SQLAlchemy and Alembic, with append-only journals guarded by triggers, a bundled SQLite library, a writer lease and sanctioned retention. |
| [Providers and network](developer-reference/providers-and-network.md) | Gateways behind one bounded HTTPS transport, with per-provider rate limits, caches, breakers and outage handling. |
| [Tests and CI](developer-reference/tests-and-ci.md) | Test seams, fakes and structural checks. |

## Reference tables

### Research and resolver versions

Every Deep Research run records its resolver id. When the resolver changes, saved runs of the
previous id stay valid ("settled") unless the new rules could change their result; the
`*_may_change` predicate named in each row decides that, so only the affected tracks are researched
again (`settled_deep_research_resolver_versions`). The current id is
`application/deep_research_service.DEEP_RESEARCH_RESOLVER_VERSION`. Ids are stored data: never
rename one.

<details>
<summary><strong>Resolver ids and the rules each one records</strong></summary>

| Resolver id | Rule it records | A saved run of the previous id is researched again when |
|---|---|---|
| `13-proposal-bound-soundtrack-chronology` | Soundtrack chronology filtering is bound to each proposal (recording id and explicit release id, else group id) before sorting, ranking and truncation; no global soundtrack veto. | — |
| `16-catalog-membership-authority` | Store inclusion and MusicBrainz album-type classification do not stand in for original-edition membership; unproven web-only results are labeled. | — |
| `17-corroborating-catalog-proof` (scoring `deep-v12`) | Keeps the strict two-catalog candidate when surviving MusicBrainz candidates corroborate the exact identity and album and an original-era edition anchors the chronology. | — |
| `18-performer-priority` | Dossiers are ordered by explicit filename, then named tag identity, before primary-Album hints; an early stop requires canonical identity agreement. | — |
| `19-duration-priority` | After filename and named-performer priority, material search-duration conflicts rank behind non-conflicts, before Album hints and score. | — |
| `20-decoded-duration` | Research compares the decoded length when the header duration disagrees with it. | never for other sources (`_DECODED_DURATION_EQUIVALENT_RESOLVER_VERSIONS`) |
| `21-later-album-guards` | Reused proposals follow the original-album policy; a much later album's bonus or later-disc track is held. | `later_album_guards_may_change`: a reused, later-disc or bonus-edition proposal |
| `22-earlier-album-same-song` | Every album proposal yields to the act's earlier album of the same song; an album 8+ years after the song's single is held; a release whose tracklist gives the recording another title is demoted; two-act releases are compilations; Wikidata labels lose Wikipedia disambiguators. | `earlier_album_guards_may_change`: a proposal that collected the single 2+ years later, is dated 1966 or earlier, or names a two-act or disambiguated title |
| `23-standard-edition-bonus` | *song is a bonus track on some first-year editions v1* is set only when the album's standard edition lacks the song; a reused proposal's carried marker is decided again. | `standard_edition_bonus_may_change`: the marker without the *standard-edition bonus policy v1* stamp |
| `24-album-before-single` | An album release that is the recording's earliest release and its group's only link to it, dated 4-12 years before the act's own single, is marked *album dated years before the song's own single v1*, yields to the song's other albums and counts as neither first release nor earlier album. | `album_before_single_may_change`: an act-album proposal without the *album-before-single policy v1* stamp, dated 1966 or earlier or carrying an earlier-album or materially-later marker |
| `25-hits-collection` | An album whose standard tracklist mostly collects the act's earlier recordings is marked *album collects the act's earlier recordings v1*, yields to an earlier release of the song and is refused by every Full Auto album route. | `hits_collection_may_change`: an act-album proposal without the *hits-collection policy v1* stamp, with a saved tracklist of six or more tracks, dated 1966 or earlier or carrying *single later collected on its original album v1* |
| `26-same-year-albums` | Release dates compare at their shared precision (`release_policy.release_date_order`); an album part (title plus subtitle or disc number) moves below the act's same-year album of exactly that title (*album is a part of the act's same-year album v1*). | `same_year_albums_may_change` (run level): a part-shaped leading title, or a year-only, unreduced date beside another same-year album or three or more of its editions |
| `27-official-first-release` | A release group dated clearly earlier than every edition of the recording that is not explicitly non-original is dated by its earliest official release; Deep Research opens same-length sibling recordings. | `official_first_release_may_change`: the leading album proposal lacks the *official first-release policy v1* stamp and its original date is clearly earlier than its edition's |
| `28-tagged-live-album` | When the file's own album is a live release of its act (one cached album search), another album's proposal is marked `LIVE_SOURCE_MARKER` unless the fingerprint names its recording. | `tagged_live_album_may_change(candidate, record)` (needs the source record) |
| `29-album-choice-rules` | The album-choice rules are read from settings (`AlbumChoicePolicy`) and stamped into the scoring policy version (`ac<digest>` for non-default research fields). | `album_choice_rules_may_change`: a proposal saved without the rules' stamp that one of the rules could move (soundtrack or compilation originals and debuts, bonus tracks, the act's singles, hits collections, multi-act credits; a run without proposals only for a soundtrack-like album or a Various Artists album artist) |
| `30-release-rules` | The release rules: single before hits collection, collection new recording, film-composer soundtrack, artist-credited compilation, single title clash, later EP, flagged-release rank, other act's recording. | `release_rules_may_change` |
| `31-accuracy-engine` | The accuracy engine: file version group, earliest release, negative-marker routing, version and fingerprint identity. | `accuracy_engine_may_change` |
| `32-discogs-credit-proof` | The Discogs release proof and the performer/composer credit model. | `evidence_rules_may_change(candidates, record, discogs_answers)` |
| `33-owner-rulings` | The edition-only release, same-day single, single over a much later album, band credit, duet without the primary's album, longer take, collection remix, promo release, split soundtrack and repackage rules. | `curation_rules_may_change` |
| `34-counted-duration` | Research compares the counted MPEG length, not the header's estimate. | `counted_duration_may_change`: the counted length differs from the header estimate by more than 2 s and 2 % |
| `35-owner-rulings-1030` | The debut best-of, name/tag conflict, duet credit order, regional and retitled titles, charity ensemble, Various Artists soundtrack lead act, credited artist album, Various Artists original edition, date source order, unordered single/soundtrack and concept album rules; same-day duets, solo singles tagged as the band, uncontradicted fuller dates, library fingerprint identity and regional twin titles. | `curation_rules_0790_may_change` |
| `36-owner-rulings-1031` | The collection, edition, file-name, credited-name, plain-name, title song, edit, cast album, long version and classical excerpt rules, the release's own album title and tag-year originals. | `curation_rules_0791_may_change` (with `_saved_lead_may_follow_group_37` and `_saved_lead_may_follow_third_set`) |
| `37-owner-rulings-0792` | Near-match mixes, themed albums, split singles, hits bonus discs, soundtrack re-recordings, the hits-compilation guard and duration mismatch. | `curation_rules_0792_may_change` |
| `38-owner-rulings-0794` | Demo albums, score cues, BBC sessions, remix albums, radio edits, foreign editions, special-edition B-sides, twin decisions, release album credits, ambiguous positions and the fingerprint identity check. | `curation_rules_0794_may_change(candidates, record, twin_copies=)` |
| `39-owner-rulings-0795` | Edition recordings, radio-edit recordings, release billing, joint albums, tie-in covers and album frames. | `curation_rules_0795_may_change(candidates)` |
| `40-owner-rulings-0796` | Length-and-fingerprint identity, LP long versions, remix-titled near matches, reissue soundtrack songs, implausible MusicBrainz dates, same-month composer soundtracks, remaster outtakes, printed titles, independent debuts and short-clip containment. | `curation_rules_0796_may_change(candidates, record)` (`_CURATION_RULES_0796_EQUIVALENT_RESOLVER_VERSIONS`) |
| `41-recording-signals-0797` | 15-second window comparison, stereo re-recording signals and film premiere dates. | `recording_signals_0797_may_change` (`_RECORDING_SIGNALS_0797_EQUIVALENT_RESOLVER_VERSIONS`) |
| `42-identification-fixes` | Upload labels such as "(Official Video)" taken off a file name before it is compared, and a lead held for its length or era that a fingerprint-confirmed edit explains. | `identification_fixes_may_change(saved, record)` (`_IDENTIFICATION_FIXES_EQUIVALENT_RESOLVER_VERSIONS`) |
| `written-twin-v1` | The run that carries a written twin's values; its only candidate is `written_twin_proposal(...)`. | not a Deep Research run |
| `manual-values-v1` (`MANUAL_VALUES_RUN_VERSION`) | The completed run `begin_manual_values_run` creates when reviewer values are approved without research. | not a Deep Research run |

Related version strings: `release-rules policy v1` (`RELEASE_RULES_POLICY_MARKER`) and
`accuracy-engine policy v1` are policy markers appended to ranked proposals; the stamps
`ac<digest>` (album choice), `dg<digest>` (Discogs proof) and `cm<digest>` (credit model) are folded
through `AlbumChoicePolicy.evidence_stamp`; `audio-quality-v1`
(`domain/audio_quality.ANALYSIS_VERSION`; bump it to make every cached profile stale),
`media-structural-v6` (`audio_integrity.AUDIT_VERSION`), `CURRENT_METADATA_INSPECTION_VERSION` 4 and
`DISCOVERY_RULES_VERSION` 2 (`ScanRules`).

</details>

### Interrupted Plex playlist changes

All playlist writers use `application/plex_playlist_writer.py`. Each Add needs a successful
reply and an exact read of the old order followed by one distinct new entry ID per requested
song, in order. The writer journals those IDs immediately. Each verified page also supplies
the starting order for the next. Undo of a new playlist keeps unrecorded entries. A missing
receipt, including an older change without IDs, never authorizes a retry by song.
`automation/playlist_settlements.py` uses the same confirmation and order checks as transfers
for interrupted refreshes, duplicate repairs and repeat restoration. Leave needs no Plex
connection. Restore requires a saved order and captures the current order for Undo.

For each entry, `automation/plex_playlist_operations.py` saves the ordered item IDs and song
keys before the change, the target order and the next request in the carry journal.
`domain/plex_playlist_change.py` reserves ID zero until Plex assigns an ID. Only the read
immediately after a successful Add can supply that ID. The journal records it before the
next request or completion. An Add without that record blocks the playlist until a person
chooses, even after a restart or file Undo. For Move and Remove, recovery accepts only
the checkpoint or its exact one-request result.

`plex.playlists.carry.list` returns `recoveries`. Pass one ID in `carry_ids` and `settle`
(`restore`, `leave` or `undo`) to carry preview and execute. A row with `waiting` stands for that
many songs of one playlist, and `leave` closes them all. Confirmation binds the journal
heads and, for writes, the server and current order. Larger snapshots span multiple events
in one transaction. Undo requires the verified restored order and records its own change.
An interrupted update of an existing saved playlist also offers these choices while removing
songs. The recipe's own Keep confirmation remains separate.

### Playlist recipe previews and the BPM, key and mood facts

The optional playlist rule `bpm_variants` matches the original, half or double BPM
within the same bounds. The shared recipe model omits it when false so existing saved
recipes, previews and Undo still compare equal on all interfaces. When the limits match no
song and every tag was read, the preview counts again with `bpm_variants` on and returns
`half_double_tempo_matches` if that finds any. It never changes the rule.

`automation/plex_playlist_recipes.py` previews a saved recipe by `recipe_id` and issues its
one-use confirmation. Given `recipe`, it plans the same report from the unsaved document and
returns `unsaved: true` with no confirmation. With `recipe_id` too, the document is the
editor's unsaved edits of that recipe and is planned under its ID, so a playlist file the recipe
wrote stays its last verified output. Without one, a placeholder ID is used. That path writes no
row: no recipe, no preview and no playlist file event. Apply still needs a saved recipe's own
preview.

Rules on BPM, key or mood read `inventory_records.playlist_audio_ready` and its three columns.

- The scan's inspector (`application/playlist_audio_facts.inspect_with_playlist_tags`) fills
  them for every file it reads.
- WAV, AIFF, MP2 and DSF keep their tags in an ID3 chunk: their TBPM, TKEY and TMOO frames are
  read (never written). For WAV, AIFF, DSF and DFF the scan takes them from the inspection's own
  tag read (`InspectionResult.musical_tag_values`, `audio/embedded_id3_media`), so each file is
  opened once; the tag read uses `audio/tag_preservation.capture`.
- Any other format without a native musical tag reader gets empty facts and is ready, so the
  matcher's measured fallback (`db/genre_history_expressions`) applies to it.
- `automation/playlist_tag_catch_up.py` looks every five minutes in the writer (the desktop's
  `ui/app.start_playlist_tag_catch_up`, the server's `start_update_scheduler`). Like the
  overnight measurement's look, it is admitted under a `WriterPermit`, fenced, and continues a
  run with the segment and stop reason it saw. It marks a run left by a program that ended
  interrupted first (`reconcile_stale_runs`), so it never follows a dead run.
- `automation/plex_playlist_tag_reads.py` reads in chunks. A missing file whose Library folder
  does not answer pauses the run as `source_unreachable`, uncounted. A song it could not read
  is remembered by identity in `playlist-tag-reads.json` (data folder) for a week; the
  background read skips those songs, and the look starts only for songs not tried.
- The background read (`_scheduled_by` `playlist_tag_catch_up`) uses at most two file reads at
  once and waits between chunks while other work runs, at most five minutes per chunk.
  `automation/activity` marks the activity of such a run (never a request's) `background`: no
  other work yields to it, and it does not count for idle time, the playlist check, the nightly
  Plex follow-up, statistics snapshots or Take over writing. Every drain, and Stop in the status
  menu, pauses it at its next chunk.
- The person's **Read BPM, key and mood tags** while it runs switches it to full speed over every
  waiting song (`request_full_speed`). The request is stored with the run (`_full_speed` in its
  arguments), so a click in any process counts; the read checks it between chunks and starts its
  pass and counts over.
- The run is lease-bound (`RunSpec.lease_bound`): each chunk commits under the writer permit its
  segment took, as the measurements do.
- When the tried-songs list is full, the songs of the current read are kept and the look counts
  the waiting songs as read until tries expire.

### A new Plex playlist from a file

`domain/playlist_files.py` decodes M3U and M3U8 and retains source line numbers.
`application/m3u_import.py` checks the file, the Library's current and previous
paths and the complete Plex music section. `automation/m3u_playlists.py` binds that
evidence to the preview, server, library, paths, order, chosen name and omissions.
The [three operations](automation/plex.md#make-a-plex-playlist-from-an-m3u-file)
share one interface on desktop, HTTP, MCP and the terminal.

Keep source paths as strings because Windows path equality ignores case. Match
the literal spelling before equivalent QNAP paths, NFC and unique case-insensitive
matches. Preserve the server's spelling for read-back. A change in the Plex song
count or a repeated ID discards the partial result and restarts the read at most
twice. Items with no file cannot match. Even an untitled playlist reserves its ID.

Revision `0190_m3u_previews` keeps a one-hour preview per source. The recipe preview
store requires a saved recipe. A file import creates no recipe. Execute consumes
the confirmation in the same transaction that starts the existing playlist journal.
For both recipes and file imports, `automation/playlist_recovery.py` exposes the
available actions. A separate one-use keep confirmation in the same preview store
binds the server, change and latest event. Closing the change checks that event
under the write lock and consumes the confirmation without touching Plex.
Undo of a playlist already gone requires a direct HTTP 404 and a complete inventory
without its key on the same server.

The shared `application/static_plex_playlist.py` writer appends up to 250 songs per
request only to a verified new empty playlist. For this import it checks the
count and appended entries after each request, then reads the complete order
once. Existing recipe limits are unchanged. Checkpoints retain the playlist
identity and a digest of ordered entry IDs and song IDs. If an append loses both
its reply and its read-back, Undo accepts the verified order plus only an exact
prefix of the recorded page. It then records every entry ID before deletion.
Correcting a song title, playing it or changing a date does not block Undo.
An interruption without a verified new identity gives no permission to remove
anything. Undo compares all recorded evidence before removing the playlist.

### Plex music sidecars

`application/plex_nfo_planning.py` derives the output from one scanned track and its
physical album or artist folder. It binds an exact anchor path and file hash, the current
folder evidence, destination, recovery boundary and any existing sidecar to the XML digest.
`domain/plex_music_nfo.py` renders a bounded, deterministic UTF-8 document with the artist or
album fields from the Kodi templates. [Plex format guidance](https://forums.plex.tv/t/plex-nfo-agent-forum-preview/936104/530),
[Kodi music templates](https://kodi.wiki/view/NFO_files/Templates)

`application/plex_nfo_transactions.py` consumes the latest unexpired preview through the
append-only `plex_nfo_events` journal. The publisher stages, verifies and promotes without
replacement. For a replacement it first copies and verifies the existing file in recovery,
then retires only the reviewed file object. Undo saves the written copy before retiring it
and restores the original through the same no-replacement promotion. Startup recovery uses
the staged and target file objects and their exact digests. If a concurrent file occupies the
destination, the receipt asks for recovery and retains the evidence.

On Windows the retirement handle denies shared writes throughout verification and deletion.
Reviewed album covers, artist pictures, NFO files and playlists also use
`application/sidecar_streams.py`. Their backups contain the main data stream. Check the
other streams before displacement and again on the handle that will retire the file.
An incomplete inventory on a volume that supports named streams blocks retirement.
Empty streams and `Zone.Identifier` are exempt. File systems without named streams
need no extra copy.

`automation/plex_nfo_check.py` resolves the anchor by exact Plex physical path after the user
refreshes it and reads the item and its applicable external IDs through the bounded Plex
client. It exposes current values; equal values do not establish where Plex got them.
The desktop confirmation shows the reviewed destination and decoded fields. **More** shows the
original XML, and accepting the confirmation submits the same single-use preview ID.

### Adding songs to playlists

Call `playlists.songs.add.preview` with `program` set to `plex`, `emby`, `jellyfin`, `jriver`,
`kodi`, `navidrome` or `file`. Pass the Kodi `device` or the Navidrome or file `folder` as needed.
A file folder is required. With no selection the reply lists `playlists`, each with
`playlist_id`, `name`, `count`, `available` and `reason`. A count can be unknown.

For a selection include ordered absolute `paths` (up to 10,000) and one of `playlist_id`
or `name`. A new name creates a playlist. JRiver requires an existing list.
The reply counts `new`, `already` and `unknown` songs and names the `unknown_paths`.
Repeated paths count once. Give several additions of one click or run the same `run_id`
(32 characters from 0-9 and a-f), and Activity shows them as one row. Only a `ready` reply authorizes a confirmation. Pass its
`confirmation_id` to `playlists.songs.add.execute` after review. Keep the returned
`addition_id` for `playlists.songs.add.undo.preview`. Review `remove`, and `moved_paths` and
`gone_paths` for songs that somebody moved or took out since and that stay as they are. Pass the new
`confirmation_id` to `playlists.songs.add.undo.execute`. A second Undo answers `undone`, and a
playlist that is gone or changed answers `changed`, each with a `message`. Both previews use expiring
single-use confirmations without acquiring the writer lease.

Use the same calls from the dialog and Inbox workers. A `pending` result needs a check at
startup. A `partial` result counts only verified entries. A changed playlist needs a new
preview. Never retry a write on a lost response. If JRiver stopped while putting back the old
order, a new Undo preview gives the number of missing songs in `restore`. Confirmation
appends just those songs after rechecking the remaining order. An Undo without an answer needs no
restart: the next preview allows for it, and the confirmation first records what became of it.
JRiver can still carry out a command it never answered, so there the preview answers `pending` for
30 minutes.

`history.activity` lists each addition or run as one entry, and `history.activity.detail` its songs
and each playlist's own Undo in `undo_items`.

Every change of a Plex playlist goes through `application/plex_playlist_writer`: `append_verified`
checks each page of songs, and `RecordedEntries` only removes entries that the journal holds.

Inbox file playlists need an explicit folder. Use the chosen playlist ID for each program
or keep the ID returned on creation. If a response is lost, the recorded target can
identify the playlist. A matching name alone cannot. Whole-run Undo checks each addition
once, including completed additions while another program is still looking for a song.
A single song cannot undo a shared addition.

The journal in `db/playlist_additions.py`
binds the program, prior order, intended change and verified entry IDs. File changes also
go through `PlaylistFiles` and its own recovery and Undo. The media server settings keep
`playlist_user_id` inside each Jellyfin or Emby connection. Credentials stay in the secret store.

### Running the Inbox

The desktop writer and API server use the same monitor and operation run. The worker
checks each folder clock and skips folders already running. A manual `library.intake.run`
accepts an optional `folder`. It returns a run record with `run_id`, `status` and `result`.
Follow it with `operations.runs.get`. On completion read `result.count`, `result.folders`
and `result.cancelled`. The old `media_changed`, `scope_count` and `verdicts` fields are gone.
Treat a check as a potential media write. Only the desktop can grant permission for a
folder. A script can preview or withdraw it.

`library.intake.folders.update` and `library.intake.permission.preview` report a missing
destination, playlist program or playlist folder in `problem`. The worker checks these choices
before writing. A changed choice lets a waiting song resume using its recorded steps.
The shared playlist name, programs and file folder stay on this computer. Individual
folders override them through `playlist`, `playlist_programs` and `playlist_folder`.

Use `library.intake.status` for the clocks, `library.intake.arrivals.list`
for the per-song run identifiers, and `library.intake.pause` or `.resume` with the folder.
The run identifier on an arrival selects `library.intake.undo.preview`. Pass its
single-use confirmation to `library.intake.undo.execute`. Show `left`, `playlist_left`
and `playlists_left` when present. `playlists_left` names each playlist that another program
changed, so it did not get the lines of a returning library copy back (`path`, `code`,
`message`). Undo rechecks the exact playlist before writing.
A playlist file with other changes gets its own backed-up edit. Repeated entries with
no stable identity stay in the list.

Use the folder's `states` for current counts. Its step counts include earlier checks.
While a check runs, `progress` reports work across its batches. A missing estimate means
there is no estimate yet. With `by_run=true` and no state filter, the arrivals operation
pages up to 12 complete runs at a time. The song's original path selects it for Undo.

The current check reports `filed`, `waits` and `removed` separately from work done.
The desktop strip excludes waiting songs and copies sent to recovery from the filing total.
Both arrival views use the run's saved file tags and question. A comparison path is
display evidence only. It never replaces the original path or the filing destination.
Old runs may lack these details. The window never fills them from a later proposal.

For a waiting comparison call `library.intake.answer.preview` with the original
`song`, `keep` (`new`, `old` or `both`) and `tags` (`old`, `new` or `new_fill_gaps`).
Display `effects`. The first two lines have full paths in `path_hints`.
A ready preview includes `comparison.incoming` and `comparison.library` with
`format`, `bitrate_kbps`, `size_bytes` and `duration_seconds`. `comparison.better`
is `incoming`, `library` or null when there is no clear winner. The desktop reads
the same pair on its media worker when Compare opens. These observations are
for display only and stay outside the confirmation record.
Only a ready preview supplies a `confirmation_id`. Send that alone
to `library.intake.answer.execute` after confirmation. The shared operation is available
through the CLI, HTTP and MCP. It rechecks both file identities, the waiting row,
the destination, whether it must first be freed and the folder rules.
The ten-minute confirmation expires when the
run records the answer. The run stores the choice and source identities with the
song. The removal journal checks the kept file and the verified recovery copy again.
Use `copies_waiting` on the folder status for the count across pages.

The desktop alone can approve the daily limit exception. It checks the same saved
plans, permission, sources, destinations and playlist choices again before starting
one run. This does not renew permission or change the limit.

### Keeping duplicate copies

For `library.duplicates.exclusions.remember`, supply `paths` for one group of 2 to 30
current files. Optional `kept_paths` selects the files to set apart. Without it, all
pairs are saved. Each selected file gets a pair with every other member in one transaction.
A decision owns its pairs, even if another decision overlaps. Pass its returned `id` as
`exclusion_id` to `library.duplicates.exclusions.forget`. Save before refreshing the
comparison. When a saved pair still matches, remove its protected members from consideration
before joining proof edges. The remaining members of each group need direct proof for every
pair. Files that no proof connects to a saved pair are grouped as usual. Whole-album rules
only see the resulting groups.

A choice covers the files it names. Undo of a removal can bring back one it doesn't name, so
save it for the whole group before the removal preview. The window reads the files that go
first (`duplicate_exclusion_evidence`) and saves after the receipt, with those as `gone`.

For `library.duplicates.remove.preview` and `library.duplicates.remove.batches.preview`,
`kept_paths` is a list of up to 30 additional paths per group. The usual winner stays.
Preview names `changed_groups` and `left_out_groups` with reasons. Batches leave edited
groups out and return the exact `remove_paths`. A split batch that cannot cover a whole
edited group needs a separate preview. Repeat the same `kept_paths` on the corresponding
`.execute` call with the confirmation and the original selection or returned batches.
This one-time choice does not change saved exclusions.

### Migrations

A folder takeover follows Inbox folder choices, waiting songs and filed locations.
The transaction keeps receipts and recovery copies at their recorded places. Moving
the Inbox folder ends its standing permission. A new permission requires a fresh preview.
Unreleased databases stamped `0213_duplicate_entries` without the preceding Inbox and
playlist tables are unsupported. Open a copy from 0.9.12 instead.

The schema has 177 additive Alembic revisions, `0001_phase_1_foundation` to
`0213_duplicate_entries`. Gaps in the numbering include 0123 to 0126, 0128, 0138, 0139,
0141 to 0149, 0151 to 0159, 0162 to 0164, 0166 to 0169, 0200, 0207, 0208 and 0211. The revisions
reserved as 0123 to 0126 shipped as 0130 to 0133 in 0.8.60. The plugins kept their number
0140 after 0.8.62's 0136 and 0137. The 0.8.63 media server
journal took 0150 above 0140, the Genre explorer's indexes 0160 above it, and the journal of
approvals given back 0161. The 0.8.64 pending frame-trim receipt took 0165 above 0161, its track
measurements 0170 above 0165, JRiver's playlist orders 0171 above 0170, and who asked a run's
Pause 0172 above 0171. Each revision's docstring describes it. The
[Database, migrations and retention](developer-reference/database.md)
reference has the details
of the journals, guards and indexes.

<details>
<summary><strong>Every migration and what it adds</strong></summary>

| Revision | Purpose |
|---|---|
| `0001_phase_1_foundation` | Create Phase 1 foundation tables. |
| `0002_identification_pipeline` | Add explicit metadata, fingerprint, identification, and review stages. |
| `0003_user_settings` | Create durable non-secret user settings storage. |
| `0004_review_dossiers` | Add explainable identification candidates and evidence. |
| `0005_backfill_metadata_state` | Backfill explicit metadata state from historical inspection facts. |
| `0006_normalized_identification` | Add normalized fingerprint, provider lookup, and identification run storage. |
| `0007_provider_results` | Add immutable normalized provider result records. |
| `0008_provider_lookup_attempts` | Add immutable per-run provider lookup attempts. |
| `0009_history_delete_guards` | Protect normalized identification history from hard deletion. |
| `0010_legacy_fingerprint_integrity` | Normalize legacy fingerprints and enforce current projection references. |
| `0011_leaf_history_guards` | Protect normalized leaf audit rows from direct hard deletion. |
| `0012_no_id3_metadata_backfill` | Correct historical no-ID3 rows to an inspected metadata state. |
| `0013_history_anchor_guards` | Protect normalized fingerprint and identification-run history anchors. |
| `0014_chromaprint_algorithm_2` | Invalidate current projections built from unsupported Chromaprint algorithms. |
| `0015_normalized_provider_caches` | Remove legacy MusicBrainz provider caches that stored raw response envelopes. |
| `0016_mutation_journal` | Add immutable, non-executable mutation planning journal. |
| `0017_review_decision_history` | Add immutable Review decision history snapshots. |
| `0018_artwork_transaction_events` | Add append-only artwork transaction events. |
| `0019_file_transaction_events` | Add append-only managed-tag and standardized-path transaction events. |
| `0020_file_projection_and_event_guards` | Add file projection lifecycle and database-enforced event invariants. |
| `0021_artwork_event_guards` | Enforce artwork event payload, parent, and Undo invariants in SQLite. |
| `0022_review_execution_snapshots` | Bind approved Review decisions to exact executable manifests. |
| `0023_single_use_review_authority` | Consume Review authority once and harden parent-derived Undo. |
| `0024_artwork_execution_snapshots` | Bind artwork Apply to immutable exact Review snapshots. |
| `0025_audio_integrity_audits` | Persist current read-only audio-integrity audit evidence. |
| `0026_bulk_file_transactions` | Add durable bounded multi-file Apply and Undo coordination events. |
| `0027_artwork_only_authority` | Separate artwork consent from metadata proposal approval. |
| `0028_duplicate_recovery_events` | Record every recoverable duplicate-file operation in the activity drawer. |
| `0029_workflow_activity_events` | Record workflow outcomes that occur before a media transaction begins. |
| `0030_workflow_activity_transitions` | Allow one append-only lifecycle to retain start and terminal workflow events. |
| `0031_artwork_event_schema_compatibility` | Repair artwork-event schema drift in previously migrated databases. |
| `0032_original_album_date_authority` | Persist original-album dates as exact Review and Apply authority. |
| `0033_researched_credit_metadata` | Persist sourced genre and credit metadata through Review and Apply. |
| `0034_filename_rename_transactions` | Add append-only filename-only Apply and Undo transactions. |
| `0035_retryable_review_execution_snapshots` | Allow retryable immutable execution snapshots for one Review decision. |
| `0036_retryable_file_apply` | Allow a safely compensated file Apply to be retried. |
| `0037_recheck_file_recovery` | Permit explicit re-evaluation of a blocked file recovery. |
| `0038_repeatable_review_approval` | Allow a current candidate to receive a fresh immutable approval. |
| `0039_plex_workflow_history` | Record selective Plex synchronization in immutable workflow History. |
| `0040_inventory_researched_credits` | Persist researched-credit tags in the current inventory snapshot. |
| `0041_full_auto_workflow_history` | Record Full Auto batches in immutable workflow History. |
| `0042_library_delete_history` | Record recoverable Library deletion in immutable transaction History. |
| `0043_settled_recovery_resolution` | Permit an auditable settled-partial resolution for historical bulk recovery. |
| `0044_review_filename_choice` | Persist the per-proposal Keep current filename choice. |
| `0045_backup_clear_workflow_history` | Record backup clearing in immutable workflow History. |
| `0046_provider_retry_fingerprint_queue` | Index provider retry work by current fingerprint. |
| `0047_provider_artist_alias_graph` | Persist provider-backed artist display aliases. |
| `0048_backfill_provider_artist_aliases` | Backfill provider artist aliases from retained historical evidence. |
| `0049_review_decision_origin` | Record whether a Review approval was manual or created by Full Auto. |
| `0050_identification_fingerprint_reuse_index` | Index completed identification evidence by reusable audio fingerprint. |
| `0051_provider_retry_inventory_join_index` | Index current inventory fingerprints for bounded provider-retry joins. |
| `0052_candidate_release_positions` | Record each proposal's disc/track position on its release. |
| `0053_writer_lease` | Record which process may write the database (writer lease). |
| `0054_audio_repair_receipts` | Record truncated-final-frame repairs (audio repair receipts). |
| `0055_transaction_event_time_indexes` | Index artwork and file transaction events by time for History and recovery. |
| `0056_written_twin_lookup_indexes` | Index committed media writes by the exact bytes they started from (written twins). |
| `0057_artwork_recovery_roll_forward` | Permit a provable recovery-required artwork Apply to be rechecked and rolled forward. |
| `0058_lossless_conversion_events` | Journal lossless WAV/SHN to FLAC conversions. |
| `0059_duplicate_recovery_event_shape` | Require a message and a source path in every recoverable-removal event. |
| `0060_duplicate_recovery_lookup_indexes` | Index recoverable-removal events by source path and folder-art batch. |
| `0061_plex_album_merge_events` | Journal Plex duplicate-album merges. |
| `0062_plex_playlist_carry_events` | Journal the Plex playlist entries carried from a moved file to its successor. |
| `0063_artist_name_authority` | Artist-name authority and its journal. |
| `0064_file_apply_decision_index` | Index file Apply events by the Review decision they consume. |
| `0065_plex_artist_repair_events` | Journal Plex artist-item repairs. |
| `0066_reviewer_decisions` | Durable reviewer decisions and the inventory path history. |
| `0067_operation_runs` | Durable asynchronous operation runs. |
| `0068_compact_bulk_file_events` | Compact bulk journal events: later events name their intent's identity lists. |
| `0069_research_retention_log` | A sanctioned, logged way to remove or thin superseded research. |
| `0070_foreign_key_child_indexes` | Index the child columns of the two foreign keys that had no index. |
| `0071_tranche_jobs` | Resumable tranche jobs. |
| `0072_inventory_header_duration` | The header length of a file whose length was counted from its frames. |
| `0073_audio_quality_profiles` | The cache of audio-quality profiles. |
| `0074_plex_repair_journals` | Journal the Various Artists split repairs and the duplicate-removal playlist repairs. |
| `0075_portable_guards_indexes` | Portable trigger SQL, the per-track scan indexes and the refusal memory table. |
| `0076_tranche_item_verification` | A tranche pilot item may pass as ``already_as_decided``. |
| `0077_cleared_fields_regroup` | Cleared fields, the Plex regroup journal and clips too short to fingerprint. |
| `0078_mp2_conversions_agent_matches` | The MP2-under-.mp3 conversion journal and the Plex agent-match fix journal. |
| `0079_duplicate_user_data_carries` | The duplicate user-data carry journal. |
| `0080_unsupported_media_files` | The audio files a library scan finds but BeatNeat does not read. |
| `0081_poster_riff_repairs` | The Plex poster repair journal and the RIFF-wrapped MP3 repair journal. |
| `0082_library_statistics_snapshots` | The library statistics snapshots (derived statistics for the Home charts and Analytics; retention thins them). The downgrade refuses while the table holds rows and drops it only when it is empty. |
| `0083_cover_facts` | The cover facts: per inventory record, its embedded picture's size, bytes, type, SHA-256 and difference hash; a row is stored only for the record's current size and modification time, and `trg_cover_facts_stale_identity` deletes it when they change (no index on the inventory). Derived data: the downgrade drops both. |

| `0106_acoustid_contribution` | Exact AcoustID contribution previews and append-only submission history. Downgrade requires an empty submission journal. |
| `0107_companion_creation` | Append-only companion creation and Undo evidence. Downgrade requires the journal to be empty. |
| `0108_full_auto_album_undo` | Append-only receipts that bind completed album moves to a Full Auto plan and one-use Undo claims. Downgrade requires the journal to be empty. |
| `0109_review_release_keeps` | Records exact kept album artist, track and disc values on a Review decision. The execution snapshot must preserve them. Downgrade requires the column to contain no choices. |
| `0110_format_conversion` | Append-only format conversion checkpoints and Undo evidence. Downgrade requires an empty journal. |
| `0111_audio_leveling` | Resumable audio leveling measurement checkpoints and one-use write previews. Shared verified media transactions retain Undo evidence. |
| `0112_cover_companion_copies` | Append-only authorization for previewed sibling album images, scoped to an exact path and digest. |
| `0113_tempo_key_batches` | Counted inventory scopes and read-only measurement checkpoints kept with their operation runs. |
| `0114_plex_music_nfo` | Append-only previews, publication and Undo for Plex music sidecars. |
| `0115_checkup_ranges` | Tracks changed inventory and fingerprint ID ranges for the Library check-up. |
| `0116_tag_editor_authority` | Guards the exact approval and execution snapshot for an in-place tag edit. |
| `0117_duplicate_exclusions` | Saves the two exact Library copies a reviewer chose to keep apart. |
| `0118_plex_playlist_recipes` | Stores playlist recipes, single-use previews, append-only Plex change evidence, and current BPM, key and mood facts. |
| `0119_artist_image_transactions` | Records exact artist-image preview, publication and Undo evidence. |
| `0120_checkup_file_changes` | Counts distinct inventory changes since the last completed Library check-up. |
| `0121_mood_axes` | Stores source-bound local mood and independent Energy and Valence confirmations. |
| `0122_accuracy_reports` | Keeps one compact row per accuracy report and the evidence confidence models a confirmed refit made (one active at most), so Undo can restore the previous model. |
| `0127_custom_tag_values` | Keeps bounded custom text for the exact indexed file identity. Saved View reads join it only when a custom column is selected. |
| `0129_saved_view_indexes` | Indexes title, artist and album ordering for Saved Views. An independent generation prevents custom-column exports from mixing results across projection updates. |
| `0130_library_outside_changes` | Stores when a scan observed a change to an already indexed file. |
| `0131_playlist_file_checkpoints` | Binds staged playlist edits to filename, removal and format conversion recovery. |
| `0132_plex_playlist_repeats` | Keeps single-use repeat confirmations separate from append-only server verification and recovery evidence. |
| `0133_recognition_attempts` | Reserves one paid recognition attempt per inventory track and source digest and retains the billing receipt. |
| `0134_filename_rename_history` | Restores missing former paths from committed filename Apply and Undo transactions where the current inventory or later path history identifies the record. Downgrading preserves the recovered history. |
| `0135_video_track_checks` | Lets the remembered file checks hold whether a file has a video track, so Duplicates reads each file version's track list once. |
| `0136_browser_apply_consent` | Binds accepted browser Apply to its exact run and fences dispatch or a one-use continuation. |
| `0137_review_queue_indexes` | Covers Review’s candidate ranking and evidence lookups. |
| `0140_plugins` | Installed plugins (`plugins`), their append-only journal (`plugin_journal`), the origins of plugin proposals in Review (`plugin_candidate_origins`) and each plugin's key-value store (`plugin_store`, at most 1 MiB). Downgrade requires all four to be empty. |
| `0150_media_server_follow_up` | Journals media server follow-ups (exact preview, verified backup, Undo) append-only, and keeps the read-only copy of ratings and plays. |
| `0160_genre_history_index` | Covers Genres over time's reads of the tracks and their original years with two indexes, so neither walks a table's pages. |
| `0161_approval_restore_events` | Journals the approvals given back after a failed Apply (`approval_restore_events`, append-only), so Undo puts back exactly what each record held. A kept entry refuses the downgrade. |
| `0165_repair_receipt_pending` | Writes the frame trim's receipt as pending before its swap and its Undo's, so the next start or Undo can finish it or put the original back; marks the Library follow-up it still owes; allows one open receipt per file; and lets an original kept in recovery journal why. |
| `0170_track_measurements` | Each Library track's current tempo and key, and mood, measurement outcome (`track_measurements`), bound to the file's size and modification time: a trigger refuses a row for another size or date and an inventory change of size, date or path removes the track's rows; the modification time keeps the inventory's signed range. It outlives the operation runs, so the overnight measurement measures only tracks without a current measurement; the upgrade fills it from the earlier batch runs' kept outcomes whose files have not moved or changed (the latest run of each kind; failed reads and decodes are measured again); its triggers move the `measurements` counter of `data_generations`; the Genre explorer and the playlist rules read the measured BPM and key when a file has no tag. |
| `0171_media_server_playlist_snapshots` | Keeps each JRiver static playlist's full ordered key list just before BeatNeat changes it, append-only, so Undo rebuilds the playlist exactly. Downgrading is refused while a snapshot exists. It also adds `media_server_history_copies.library_identity`, the JRiver library a daily copy of ratings and plays was taken in, so a carry never takes history from another library's copy. |
| `0172_operation_run_pause_origin` | Who asked a run's Pause not reached yet (`operation_runs.pause_origin`: the user, or the overnight schedule at its window's end or for a kind turned off), whose paused segment then names it in its stop reason, so the schedule continues only its own pauses. A run whose program ended before it reached the user's Pause keeps `user` when it is marked interrupted. Idempotent: an unreleased build added the column in 0170, so the upgrade adds it only when it is missing and the downgrade drops it only when it is there. |
| `0173_review_choice_snapshots` | Stores the Keep fields and selected date on Review approvals and the compared tags on settled research runs. Older approvals keep their saved values and have no choice marks. Downgrade stops if it would discard a saved choice. |
| `0174_review_spelling_index` | Adds transactional expression indexes for exact, loose and album-title spelling counts. Downgrade drops the indexes. |
| `0175_unreadable_outcome_index` | Indexes failed batch reads for Unreadable files. |
| `0176_review_release_projection` | Saves the release evidence shown in Review and the version of the spelling rules. |
| `0177_measurement_vote` | Adds the measurement rule version and counts of the windows read and agreeing to `track_measurements`. Older rows retain their existing readings. Tempo and key votes outlive the run checkpoints. Downgrade removes the version and counts and retains the measured values. |
| `0178_navidrome_follow_up` | Records which file changes a Navidrome scan covered. |
| `0179_playlist_file_events` | Records writes to playlist files, their backups and Undo. |
| `0180_album_cover_file_events` | Records album picture previews, writes and Undo in an append-only journal. Downgrade requires an empty journal. |
| `0181_pending_file_recovery` | Indexes unfinished file operations by journal, operation and volume. Records immutable Rename preflight, recovery steps and decisions about stopped Renames, and the marks a person puts on waiting changes. Runs in one transaction. Downgrade refuses while a change waits for a drive, an interrupted Rename has recovery records, a person's mark on a waiting change or a stopped Rename counts, or Activity lists extra copies that a recovery kept. Other open changes go down. |
| `0182_ai_app_access` | Preserves permission for previously connected AI apps in an existing library. New connections start without permission to apply changes. Downgrade removes this access choice. |
| `0183_measurement_decoder_evidence` | Stores per-place decoder observations and the rule version in `measurement_decoder_evidence`. A path, size or date change clears them. A complete rejection or abstention pauses unattended retries. The new `retained_bpm` and `retained_initial_key` fields on `track_measurements` hold unconfirmed values separately from votes. Downgrade removes the observations and retained fields. |
| `0184_reviewed_sidecar_settlement` | Records confirmed choices after a local album cover, artist picture or NFO conflict. Updates the three guards without changing existing receipts. Downgrade requires an empty settlement journal. |
| `0185_provider_read_indexes` | Indexes lookup jobs by provider and status and cache entries by provider. Downgrade drops only those indexes. |
| `0186_album_cover_groups` | Records album picture selections, exact child receipts and fresh Undo subsets. The file journal accepts two more JPEG destinations. A group or version 2 receipt prevents downgrade. |
| `0187_usual_tempo` | Puts measured tempos under 75 BPM at double and those from 165 BPM at half, as listeners count them. It measures nothing again. |
| `0188_audio_trim_findings` | Adds `audio_trim_scans`, what the start and end of each file sound like, and `audio_trim_findings`, the cuts proposed from it. Both are derived; a downgrade drops them. |
| `0189_folder_rest_events` | Records the other files of an album, such as scans and logs, that move along when all its songs get one new folder, and their Undo. Append-only. Downgrade requires an empty journal. |
| `0190_m3u_previews` | Stores the latest M3U preview for one hour. A downgrade discards previews and preserves playlist change receipts. |
| `0191_file_comparisons` | One remembered whole file or audio signature and the latest comparison per track. Downgrade requires an empty table. |
| `0192_lyric_exports` | The exact copy of each local lyrics export, its stage, path through Rename, recovery decision and Undo. Downgrade requires an empty journal. |
| `0193_rename_batches` | Sealed whole-library Rename albums, the single copy choice and per-album receipts. Downgrade requires no confirmed runs. |
| `0194_move_journal` | Albums that move to new names without a copy: one immutable plan per move or Undo and its append-only steps. Downgrade requires an empty journal. |
| `0195_rename_move_receipts` | A move receipt requires the approved plan and its open journal intent. Downgrade drops only this guard. |
| `0196_navidrome_album_moves` | Adds an independent album move position to both saved Navidrome scan documents. Downgrade removes that position. |
| `0197_decode_generation` | Adds a generation to full decode results and file comparisons with a counter for each in `data_generations`. Downgrade removes the two columns and their counters while preserving the evidence. |
| `0198_research_summary_kind` | Stores the Deep Research outcome kind separately from the summary. Older runs keep their summaries. Downgrade removes just the kind. |
| `0199_cover_facts_matroska_reread` | Marks stale, once, the cover facts of Matroska and WebM files stored as an unreadable tag, which an older reader could misjudge. Only those files are read again; `facts_version` stays 1. Downgrade changes nothing. |
| `0201_conversion_settled_later` | A later start may settle a conversion or an Undo that an earlier one could not: the journal's guard allows the step from `RECOVERY_REQUIRED` to `STAGED` or `FAILED`, and either held state again with a new sentence. Downgrade puts the former guard back and keeps every event. |
| `0202_file_comparison_decisions` | Keeps the earlier record behind each "Use this file from now on", and each Undo of it, in two append-only tables. Decisions made before it have no Undo. Downgrade requires that no decision is kept. |
| `0203_proven_flac_decodes` | Clears, once, the saved damage of FLAC files whose checksum of all samples is right and whose decoded length is full. The decoder errors stay as a note. No measurement changes and no file is read. Downgrade changes nothing. |
| `0204_playlist_versions_kept` | Lets a change of a playlist file that waits for a person end as rolled back when its closing event says that another program saved the file. Adds the append-only `playlist_versions_kept`: the playlists that a Rename, a tag change or a conversion left as another program saved them. Downgrade requires that none is recorded, and keeps every event. |
| `0205_long_playlist_files` | Raises the playlist file journal's byte bound to 8 MiB. The atomic rebuild preserves event sequences and guards. Downgrade refuses larger originals or results. |
| `0206_plex_field_locks` | Saves each Plex field and lock before sending it, then records what Plex returned. The only new foreign key links two empty tables, so the upgrade needs no library scan. Downgrade refuses a nonempty journal. |
| `0209_moved_music_folders` | Adds `music_folder_moves` and `music_folder_move_songs` for the comparison, takeover and Undo. `inventory_path_history` also takes the reason `folder_moved`. Use `db.moved_places.earlier_places` to check later decisions across a takeover, including when restoring an approval. Downgrade requires that no folder was taken over. |
| `0210_inbox` | Adds what each Inbox folder does differently, the standing permissions with their guards (rows are only added), and the songs that arrive. Folders that exist prepare only and keep the time of their check. Downgrade refuses a library in which a permission was given, or in which a song of an Inbox was filed, removed as a copy or undone. |
| `0212_playlist_additions` | Keeps each confirmed addition or Undo, the playlist before the change and the entries verified afterwards. Downgrade refuses to lose the history. |
| `0213_duplicate_entries` | Groups the pairs saved together and records which copies stay apart. Existing pairs keep their identifiers. Downgrade refuses to split grouped decisions. |

JRiver treats a journal head at an entry backup or an entry outcome as an interrupted send.
Continue reconciles the saved key, mapped file and values with the original backup and intended
result. Cancelling the remaining entries preserves Undo for earlier writes. For JRiver
and Kodi, one transaction removes the unsent entries from the waiting list and records
the receipt. The run manager reports the cancellation only after that transaction commits.

JRiver history-copy checkpoints bind the connection and the ordered file scope. Older
checkpoints and checkpoints from a different scope require a fresh copy. Only completed or
failed copies are eligible for pruning. Read-only connections can run Check and copy history.
Field writes require an exact build approved after testing on a real installation.

</details>

### Settings-profile schema

Exported settings profiles carry every `UserSettings` field except the machine-local ones
(`settings_profile._MACHINE_LOCAL_FIELDS`: paths, devices, credential references and the like). A
new set of portable fields bumps `PROFILE_SCHEMA`; the import accepts every older schema through the
`_V<N>_PROFILE_SCHEMA` / `_V<N>_PORTABLE_FIELDS` chain, each derived from the newer one minus the
fields that version added. Machine-local additions change no schema; older profiles' preserved
fields are kept in `_PRE_..._MACHINE_LOCAL_FIELDS` lists.
`V0869_SERVER_HISTORY_MACHINE_LOCAL_FIELDS` keeps `full_auto_media_server_history`
on this computer. The [server history checks](developer-reference/media-servers.md#history-warnings-before-a-write)
use local folder mappings. This addition leaves profile v108 unchanged.
`V0910_CUE_MACHINE_LOCAL_FIELDS` keeps `full_auto_cue_sheets` local in the same way.
See [Full Auto](automation/full-auto.md#running-a-full-auto-batch) for the confirmation flow.

Version 83 exports `V0838CXB_PROFILE_FIELDS` (the confidence percentage, hidden-folder scanning
and leading album article settings). The duplicate audio analysis worker count is now machine-local.
Versions 52 to 82 can still carry the old worker count. Import keeps this machine's count.

<details>
<summary><strong>Schema versions and the field sets they added</strong></summary>

| Schema | Field set | Fields added |
|---|---|---|
| v16 | `_V16_PORTABLE_FIELDS` | the lossless conversion settings (`lossless_conversion_enabled`, `lossless_conversion_replace_originals`, `flac_compression_level`); machine-local `ffmpeg_executable` (v15 and older keep their own preserved list, `_V15_MACHINE_LOCAL_FIELDS`) |
| v19 | (unnamed) | `journal_tag_before_state`, `automation_token_file_enabled`, `automation_playback_token_enabled`, `automation_client_retry_seconds`; machine-local `automation_token_file`, `automation_playback_token_file` |
| v20 | (unnamed) | `rehearse_tag_writes`, `isolate_failure_class`, `approve_values_without_research` |
| v21 | (unnamed) | `credits_restore_genres`, `credits_restore_id3v1_comment` |
| v22 | (unnamed) | `comment_frames_restore_trailer` |
| v23 | (unnamed) | `plex_read_retry_attempts`, `plex_read_retry_seconds` |
| v24 | (unnamed) | `artist_unify_plex_sync_all_fields`, `plex_scan_progress_wait_seconds`, `plex_scan_wait_max_seconds` |
| v25 | (unnamed) | `filename_max_characters`, `filename_max_utf8_bytes`, `path_length_limit` |
| v26 | (unnamed) | the duplicate-copies settings (`duplicate_copies_quality_order`, `_duration_tolerance_seconds`, `_required_proof`, `_carry_metadata`, `_max_hashed_gb`, `_album_scope`); machine-local `duplicate_copies_location_priority` |
| v27 | (unnamed) | `plex_artist_repair_lock_titles`, `_unmatch_contradicting`, `_refile_tracks`, `_joint_credits` |
| v28 | (unnamed) | `duplicate_copies_prefer_fitting_folders`, `plex_artist_merge_require_canonical_tags` |
| v29 | (unnamed) | `artwork_include_linked_discogs`, `plex_artist_merge_agent_match_canonical`, `full_auto_reviewed_cover_on_held_tracks` |
| v31 | (unnamed) | `plex_artist_merge_multi_match_spelling`, `duplicate_copies_carry_skip_compilations` |
| v32 | (unnamed) | `plex_scan_end_on_activity`, `plex_scan_parent_min_siblings`, `plex_scan_parent_max_subfolders`, the per-provider rates (`musicbrainz_`, `deezer_`, `itunes_`, `acoustid_requests_per_second`), `musicbrainz_fixed_id_cache_days` |
| v34 | (unnamed) | the reviewer-decision settings (`reviewer_decisions_in_full_auto`, `reviewer_decision_covers_in_full_auto`, `reviewer_decisions_close_research`, and the since-retired `reviewer_decision_stale_holds`) |
| v35 | (unnamed) | `full_auto_cover_only_without_candidate`, `full_auto_quarantine_compilation_folder_art`, `plex_second_poster_recheck`, `artwork_linked_discogs_for_singles`, `artwork_discogs_single_search` |
| v36 | `V0771A_PROFILE_FIELDS` (12) | the `artwork_discogs_single_*` policy fields, `full_auto_store_graphic_cover`, `reviewer_decision_stale_route`, `reviewer_decision_pending_attention`, `full_auto_keep_live_remix_sources`, `full_auto_album_folder_min_tracks`, `plex_merge_sync_album_splits`; v34/v35 profiles map the retired field (`_STALE_HOLDS_PROFILE_SCHEMAS`, `_retired_profile_values`) |
| v37 | `V0772A_PROFILE_FIELDS` (2) | `update_check_schedule`, `update_check_releases` |
| v38 | `V0772B_PROFILE_FIELDS` (1) | `full_auto_store_graphic_album_change` |
| v39 | `V0773_PROFILE_FIELDS` (18) | the 17 `album_choice_*` rules and `full_auto_single_only_automatic_last_year` |
| v40 | `V0777_PROFILE_FIELDS` (13) | the release rules |
| v41 | `V0778A_PROFILE_FIELDS` (2) | `research_lane_concurrent`, `operation_run_retention_days` |
| v42 | (unused) | machine-local MusicBrainz mirror settings (`musicbrainz_mirror_url`, `musicbrainz_mirror_requests_per_second`) changed no schema |
| v43 | `V0779A_PROFILE_FIELDS` (7) | the accuracy engine |
| v44 | `V0779B_PROFILE_FIELDS` (16) | the Discogs release proof and the credit model; machine-local `V0780_MACHINE_LOCAL_FIELDS` (`desktop_takeover_idle_seconds`, `desktop_takeover_wait_minutes`) without a schema change |
| v45 | `V0782A_PROFILE_FIELDS` (2) | `tranche_pilot_size`, `tranche_gate_max_failures` |
| v46 | `V0782B_PROFILE_FIELDS` (19) | the Plex check and the planned batches |
| v47 | `V0783_PROFILE_FIELDS` (5) | `reviewed_cover_min_pixels`, `reviewed_cover_discogs_full_size`, `full_auto_fingerprint_disagrees_release`, `full_auto_unreliable_header_duration`, `full_auto_placeholder_title` |
| v48 | `V0784_PROFILE_FIELDS` (10) | the edition, single, band, take and repackage rules |
| v49 | `V0785_PROFILE_FIELDS` (4) | `duplicate_copies_acoustic_match`, `duplicate_copies_keep_per_format_class`, `plex_various_artists_after_sync`, `reviewed_cover_discogs_same_url` |
| v50 | `V0786_PROFILE_FIELDS` (5) | `reviewed_cover_below_minimum`, `representative_cover_kinds`, `representative_cover_generated`, `representative_cover_license`, `full_auto_representative_covers` |
| v51 | `V0787_PROFILE_FIELDS` (7) | `duplicates_batch_oversized`, `duplicates_batch_split_groups`, `artwork_candidate_discogs_sources`, `artwork_a_side_album_search`, `fingerprint_skip_folders`, `fingerprint_run_chunk_size`, `fingerprint_run_workers` |
| v52 | `V0788A_PROFILE_FIELDS` (4) + `V0788B_PROFILE_FIELDS` (16) | the recovery-limit proposal and sizing, `library_rescan_after_rule_change`, `library_coverage_check_days`; the duplicate-quality model and analysis |
| v53 | `V0789_PROFILE_FIELDS` (2) | `plex_various_artists_tag_authority`, `duplicate_copies_playlist_target` |
| v54 | `V0790A_PROFILE_FIELDS` (25) + `V0790B_PROFILE_FIELDS` (4) | curation rules and their research effects |
| v55 | `V0791_PROFILE_FIELDS` (26) | curation rules, approved copies' contradictions, original-edition positions, the Library's album spelling |
| v56 | `V0792_PROFILE_FIELDS` (9) | curation rules and the review-group fixes |
| v57 | `V0793_PROFILE_FIELDS` (2) | the storage-outage wait and resume; machine-local `V0793_MACHINE_LOCAL_FIELDS` (`recovery_usage_check`, `recovery_usage_refresh_minutes`, `recovery_usage_headroom_percent`) |
| v58 | `V0794A_PROFILE_FIELDS` (9) + `V0794B_PROFILE_FIELDS` (23) | tranche gates, Plex outages, post-write audits, the retry round, the Plex tail, preview identity reuse, large Cover Art Archive originals, cover-retry verification; curation rules and research completion |
| v59 | `V0795_PROFILE_FIELDS` (9) | curation rules, the rule-conflict detector, the SQLite update policy; machine-local `sqlite_library` |
| v60 | `V0796A_PROFILE_FIELDS` (16) + `V0796B_PROFILE_FIELDS` (20) + `V0796C_PROFILE_FIELDS` (10) | curation rules, non-music content, cleared fields, Plex regrouping, the Plex tail and stored covers; machine-local `content_speech_recognition`, `content_speech_model` |
| v61 | `V0797A_PROFILE_FIELDS` (15) + `V0797B_PROFILE_FIELDS` (8) | the write path and accuracy; Plex and operations; machine-local speech device, compute type, threads and model download |
| v62 | `V0798A_PROFILE_FIELDS` (6) + `V0798B_PROFILE_FIELDS` (15) | the duplicate user-data carry; agent-match overrides, unsupported audio, the manifest, Plex outages in duplicates, numbered titles, replacement copies, Plex health; machine-local `plex_database_folder` |
| v63 | `V0799_PROFILE_FIELDS` (13) | same-name acts, compilation frames, the MusicBrainz mirror's fallback and health, joint-credit ids, the user-data restore's caches |
| v64 | `V0800_PROFILE_FIELDS` (7) | `plex_check_credited_names`, `duplicates_audit_album_scope`, `duplicates_standing_refusal_members`, `duplicates_transient_refusals`, `duplicates_receipt_user_data`, `duplicates_report_stale_percent`, `plex_agent_match_split_offer` |
| v65 | `V0801_PROFILE_FIELDS` (13) | `plex_check_unfetchable_poster`, `plex_check_poster_size`, `plex_poster_upload_max_pixels`, `plex_poster_upload_jpeg_quality`, `plex_poster_audit_workers`, `plex_poster_repair_cover_choice`, `plex_poster_misidentified_check`, `plex_regroup_shared_containers`, `plex_database_backup_fallback`, `plex_database_backup_log_hours`, `riff_wrapped_mp3_repair`, `joint_credit_non_act_tails`, `joint_credit_single_artist_check` |
| v66 | `V0804_PROFILE_FIELDS` (3) | `table_row_height_mode` (the desktop's Row height), `windows_notifications` (Windows notifications for long jobs), `library_statistics_retention` (the library statistics history) |
| v67 | `V08XR_PROFILE_FIELDS` (1) | `review_evidence_drawer` (whether Review's evidence drawer opens by itself) |
| v68 | `V08XI_PROFILE_FIELDS` (4) | the Assistant: `assistant_enabled`, `assistant_provider`, `assistant_claude_model`, `assistant_privacy`; machine-local `V08XI_MACHINE_LOCAL_FIELDS` (`assistant_endpoint_url`, `assistant_model`) |
| v69 | `V08XS_PROFILE_FIELDS` (2) | `settings_starting_profile` (the starting profile settings start from), `settings_show_advanced` (Settings' Always show advanced) |
| v71 | `V08XP_PROFILE_FIELDS` (1) | the cover facts read again after a write: `cover_facts_at_write` (`record` or `skip`) |
| v72 | `V08XK_PROFILE_FIELDS` (2) | Use the album's main cover: `mixed_covers_main_cover` (`most_tracks` or `album_folder`), `mixed_covers_compilations` (`leave` or `include`); machine-local `V08XK_MACHINE_LOCAL_FIELDS` (`cache_space_warning_percent`, `cache_space_danger_percent`: the cache-space banner's thresholds) |
| v73 | `V08XL_PROFILE_FIELDS` (1) | Cover ties: `mixed_covers_ties` (`ask` or `leave`) |
| v74 | `V08XP2_PROFILE_FIELDS` (9) | the genre rules and the genre repair's sources and scope; machine-local `genre_restore_mirror_roots` |
| v75 | `V08XT_PROFILE_FIELDS` (1) | Paths too long to write: `over_long_paths` (`shorten` or `skip`) |
| v76 | `V08XRC_PROFILE_FIELDS` (1) | Plex ratings and plays follow renamed files: `plex_rename_user_data_carry` (`carry` or `off`) |
| v77 | `V08XC_PROFILE_FIELDS` (2) + `V08XD_PROFILE_FIELDS` (1) | Values that match their approval: `kept_release_follow_up` (`review` or `audit_only`), `content_mismatch_files` (`rename` or `leave`); lossless audio repairs: `duration_header_handling` (`repair`, `write_as_is` or `skip`) |
| v78 | `V08XY_PROFILE_FIELDS` (3) | Fingerprint failures, unreadable files and personal names: `content_personal_name_words` (`untagged_only`, `always` or `off`), `fingerprint_retry_outdated_failures` (`automatic`, `ask` or `off`), `plex_merge_split_albums_after_writes` (`automatic`, `ask` or `off`) |
| v79 | `V08XH_PROFILE_FIELDS` (1) | Review hover card: `review_row_hover` (`card`, `short_text` or `off`) |
| v80 | `V08XZ_PROFILE_FIELDS` (1) | Smaller database: `database_compression` (`on` or `off`) |
| v81 | `V08XAC_PROFILE_FIELDS` (9) + `V0836LM_PROFILE_FIELDS` (1) + `V0836DQ_PROFILE_FIELDS` (7) | Accuracy on hard tracks: `research_hard_track_threshold` (`below_80`, `below_85`, `below_90` or `below_95`), `research_confidence_routing` (`score` or `calibrated`), `research_catalog_identity_evidence` (`off`, `apple` or `apple_deezer`; since 0.8.59 `apple_deezer` imports as `apple`), `research_catalog_first_edition_date` (`off` or `review`), `research_album_sequence_evidence`, `research_live_music_archive`, `research_backup_tags`, `research_fingerprint_release_evidence` (`off` or `on`), `research_lyrics_evidence` (`off` or `lrclib`); several genres in a file: `genre_multi_value_format` (`plex`, `separate` or `semicolon`); duplicate ranking and the re-audit: `duplicate_copies_repairable_defects` (`repair_better_copy` or `prefer_no_repair`), `duplicate_copies_repair_bitrate_steps` (0-6), `duplicate_copies_repair_over_transcode` (on or off), `duplicate_copies_repair_kept_copies` (`repair` or `leave`), `duplicate_copies_recording_proof` (`fingerprints_agree` or `recording_id`), `duplicate_copies_other_mix` (`different_recording` or `same_recording`), `duplicate_reaudit_execute` (`approved_proposals` or `confirmed_page`) |
| v82 | `V0837AC2_PROFILE_FIELDS` (3) | Accuracy round 2: `research_fingerprint_leads` (`all` or `first_three`), `research_tag_match_rerun` (`on_rules_change` or `never`), `research_repeat_failure_backoff` (`until_change` or `every_pass`) |
| v82 | `V0837AI_PROFILE_FIELDS` (14) | AI evidence: `ai_research_report_provider` (`off`, `claude` or `ollama`), `ai_research_report_claude_model`, `ai_research_report_sends` (`tags` or `tags_and_names`), `ai_research_report_searches_per_track` (1-10), `ai_research_report_track_budget_usd`, `ai_research_report_run_budget_usd`, `ai_research_report_monthly_budget_usd`, `ai_cover_reading_provider` (`off`, `ollama` or `claude`), `ai_cover_reading_claude_model`, `ai_cover_reading_image_budget_usd`, `ai_cover_reading_run_budget_usd`, `ai_cover_reading_monthly_budget_usd`, `ai_evidence_in_research` (`on` or `off`), `ai_evidence_tracks` (`in_review` or `in_review_and_unresolved`); machine-local `V0837AI_MACHINE_LOCAL_FIELDS` (`ai_research_report_ollama_model`, `ai_cover_reading_ollama_model`, `ai_evidence_ollama_url`) |
| v82 | `V0837LA_PROFILE_FIELDS` (3) | Limitations: `research_punctuation` (`plain` or `research_marks`), `hidden_folders` (`keep` or `make_visible`), `plex_rescan_former_folders` (on or off) |
| v82 | `V0837RP_PROFILE_FIELDS` (11) | Field write policies: `field_policy_title`, `field_policy_artist`, `field_policy_album`, `field_policy_date`, `field_policy_genre`, `field_policy_composer`, `field_policy_producer`, `field_policy_publisher` (`propose`, `fill_if_empty`, `strong_evidence_only` or `never_change`), `field_policy_reviewer_values` (`exempt` or `apply`); the full-decode check: `decode_verify_sensitivity` (`strict`, `standard` or `lenient`), `decode_verify_damaged_files` (`hold` or `list`); machine-local `decode_verify_workers` and `decode_verify_share_pause_ms` (`V0837RP_MACHINE_LOCAL_FIELDS`) |
| v82 | `V0837QX_PROFILE_FIELDS` (7) | Library integrity audits: `genre_loss_restore` (`collapsed`, `all` or `off`), `library_manifest_check_schedule` (`weekly`, `daily` or `off`), `library_manifest_check_day` (`monday` ... `sunday`), `library_manifest_check_time` (HH:MM), `library_manifest_check_missed` (`next_time` or `after_start`), `library_manifest_check_depth` (`hashes` or `sizes`), `backup_compare_depth` (`sizes` or `hashes`); machine-local `backup_compare_mirror_roots` |
| v82 | `V0837LE_PROFILE_FIELDS` (1) | Desktop clarity: `review_queue_reread_seconds` (5-600 seconds, 30: when Review reads its whole queue again after changes) |
| v83 | `V0838CXA_PROFILE_FIELDS` (0) | `V0838CXA_MACHINE_LOCAL_FIELDS` adds the AI evidence model overrides, LM Studio address, custom endpoint pricing and free mode, and the Assistant's full-path permission. Profiles at v82 still import. |
| v85 | `V0840CXH_PROFILE_FIELDS` (5) | ReplayGain write permission, reference, album measurement, true peak and write mode. |
| v85 | `V0840CXN_PROFILE_FIELDS` (1) | The opt-in exact source edition setting. |
| v84 | `V0839_PROFILE_FIELDS` (4) | Intake schedule, time and Full Auto permission, and the audio origin ranking switch. `V0839CXE_MACHINE_LOCAL_FIELDS` preserves configured intake folders. |
| v85 | `V0840CXK_PROFILE_FIELDS` (2) | The Apple cover storefront country and the full-size Folder image requirement. |
| v85 | `V0840CXI_PROFILE_FIELDS` (1) | `lyrics_lookup` (`off` or `fill_empty`). |
| v85 | `V0840CXJ_PROFILE_FIELDS` (1) | Permission to preview and confirm individual AcoustID contributions. The AcoustID user API key lives in the local credential store. |
| v85 | `V0840CXM_PROFILE_FIELDS` (1) | Classical work tags in a confirmed manual Apply. |
| v86 | `V0841CXQ_PROFILE_FIELDS` (3) | Synced lyrics files and optional back and disc images. |
| v87 | `V0842CXY_PROFILE_FIELDS` (1) | Full Auto album move Undo. |
| v88 | `V0843_PROFILE_FIELDS` (1) | Copy shared album images during same-album partial moves. |
| v89 | `V0844AW_PROFILE_FIELDS`, `V0844CV_PROFILE_FIELDS`, `V0844CV_MACHINE_LOCAL_FIELDS` | Cover write safeguards, conversion destination, export layout and cover cap. Worker count stays on the current computer. |
| v90 | `V0845LV_PROFILE_FIELDS` (6) | Audio leveling method, mode, loudness target, missing-tag filter, lossy opt-in and physical Both setting. |
| v91 | `V0846TP_PROFILE_FIELDS` (3) + `V0846DW_PROFILE_FIELDS` (1) | Cover write policy, folder image format, same-album folder discovery outside an artwork audit, and documentation width. |
| v92 | `V0847GT_PROFILE_FIELDS` (2) | Genre order audit and the Discogs style offer. |
| v93 | `V0848MS_MACHINE_LOCAL_FIELDS` (4) | Jellyfin, Emby, Navidrome and Lidarr connections stay on the current computer. |
| v94 | `V0849TK_PROFILE_FIELDS` (2) | Field write policies for measured BPM and initial key. |
| v95 | `V0850PN_PROFILE_FIELDS` (1) | Opt-in Plex music sidecar export. |
| v96 | `V0851SS_PROFILE_FIELDS` (1) | When the desktop shows startup progress. |
| v97 | `V0852_HOME_PROFILE_FIELDS` and `V0852_TOOLS_PROFILE_FIELDS` | Home layout, check-up and write pilot preferences. |
| v98 | `V0853_TAG_EDITOR_PROFILE_FIELDS` (2) | The tag editor opt-in and its track limit. |
| v98 | `V0853_TAG_IMPORT_PROFILE_FIELDS` (1) | How a CSV import handles blank mapped cells. |
| v99 | `V0854_ALBUM_REVIEW_PROFILE_FIELDS` (1) and `V0854_MACHINE_LOCAL_FIELDS` (2) | Album mode in Review, with local permissions for refreshing existing Plex playlists and saving artist images without a stated licence. |
| v100 | `V0856_CHECKUP_PROFILE_FIELDS` (1) | The optional weekly deep Library check-up. |
| v101 | `V0858_ACCURACY_PROFILE_FIELDS` (5) + `V0858_MOOD_PLAYLIST_PROFILE_FIELDS` (1) + `V0858_DISCOGS_GENRE_PROFILE_FIELDS` (1) + `MOOD_REVIEW_MACHINE_LOCAL_FIELDS` (1, machine-local) | The monthly accuracy report (schedule, run day and time, decision window, refit suggestion); whether numeric mood ranges in playlist rules include low-confidence scores; whether research offers matching Discogs styles as genre proposals |
| v102 | `V0859_PROFILE_FIELDS`, the union of `V0859_EVIDENCE_NAMING_PROFILE_FIELDS` (1), `V0859_REAUDIT_MIRRORS_PROFILE_FIELDS` (1), `V0859_THRESHOLD_PROFILE_FIELDS` (3), `V0859_CUSTOM_TAG_PROFILE_FIELDS` (1) and `V0859_TAG_NAMES_PROFILE_FIELDS` (1), with `V0859_LOCAL_DISPLAY_FIELDS` (5, machine-local display preferences) | Library container folders: `library_container_folders` (comma-separated folder names that never name an artist or an album); whether the re-audit of past removals uses a proven backup copy: `duplicate_reaudit_use_backup_copies`; Review's album agreement and the accuracy report's and the refit's minimum samples: `review_album_agreement`, `accuracy_report_min_decisions`, `confidence_refit_min_examples`; the custom text fields the tag editor may write: `tag_editor_custom_fields`; whether tags from names may replace filled tags: `tag_names_allow_overwrite`. The interrupted-runs window on Home and the four approval-pace settings stay on this computer. A v101 or older profile predates them and keeps the current values. |
| v103 | `V0860_PROFILE_FIELDS`, the union of `V0860_LIBRARY_PROFILE_FIELDS` (2), `V0860_PLAYLIST_FILES_PROFILE_FIELDS` (1), `V0860_PLEX_PLAYLIST_REPEAT_PROFILE_FIELDS` (2), `V0860_WIKIDATA_RELEASE_PROFILE_FIELDS` (1) and `V0860_SHOW_POSTER_PROFILE_FIELDS` (1), with `V0860_LOCAL_DISPLAY_FIELDS` (2, display preferences) and `V0860_MACHINE_LOCAL_FIELDS` (5, machine-local) | Library's recent-changes window and outside changes: `library_recent_changes_days`, `library_recent_changes_include_outside`; whether local playlist files follow confirmed file changes: `playlist_files_follow_changes`; the Plex playlist repeats: `plex_playlist_repeat_keep`, `plex_playlist_repeat_write_enabled`; the Wikidata release evidence: `wikidata_release_corroboration_enabled`; the show posters: `artwork_show_posters_enabled`. The Library details pane and cover thumbnails, setup's saved downloads, the AudD pilot's consent and Last.fm tags stay on this computer. A v102 or older profile predates them and keeps the current values. |
| v104 | `V0861_PROFILE_FIELDS`, the union of `V0861_MISSING_ALBUMS_PROFILE_FIELDS` (3), `V0861_AAC_GAIN_PROFILE_FIELDS` (1), `V0861_FORMAT_TAGS_PROFILE_FIELDS` (3), `V0861_MUSICBRAINZ_RECHECK_PROFILE_FIELDS` (1), `V0861_BACK_FORWARD_PROFILE_FIELDS` (1), `V0861_ANALYTICS_FILTERS_PROFILE_FIELDS` (1), `V0861_VIDEO_DUPLICATES_PROFILE_FIELDS` (1), `V0861_REPAIR_ON_APPLY_PROFILE_FIELDS` (1), `V0861_STUCK_APPLY_PROFILE_FIELDS` (1) and `V0861_PLAYLIST_INDEX_PROFILE_FIELDS` (2); no machine-local field or display preference | The Missing albums report: `missing_albums_types`, `missing_albums_official_only`, `missing_albums_title_match`; what the lossless gain method does to AAC files: `audio_leveling_aac_gain`; WAV tags and processing: `wav_riff_info_tags`, `wav_riff_info_text`, `wav_processing`; how old a MusicBrainz match must be before it is checked again: `musicbrainz_recheck_age`; what Back and Forward step through: `navigation_history_scope`; what a click on an Analytics chart does: `analytics_chart_click`; whether files with a video track take part in Duplicates: `duplicate_copies_video_tracks`; what Apply does with a damaged approved file: `approved_damage_handling`; how long a check before an Apply may go without progress: `apply_checks_stall_minutes`; the playlist index: `playlist_index_enabled`, `playlist_index_full_listing_days`. A v103 or older profile imports without them and the receiving computer keeps its own values. |
| v105 | `V0862_PROFILE_FIELDS`, the union of `V0862_BROWSER_REVIEW_PROFILE_FIELDS` (0), `V0862_JOB_CONTROLS_PROFILE_FIELDS` (1), `V0862_PLUGINS_PROFILE_FIELDS` (4), `V0862_MATROSKA_TAGS_PROFILE_FIELDS` (1) and `V0862_MKA_RENAME_PROFILE_FIELDS` (1); `V0862_MACHINE_LOCAL_FIELDS` (19, machine-local: `V0862_BROWSER_REVIEW_MACHINE_LOCAL_FIELDS` 12 and `V0862_PLUGINS_MACHINE_LOCAL_FIELDS` 7) | What closing the window does to a server job it started or continued: `server_job_on_window_close`; the plugins' proposal limits, removal choice and Deep Research choice: `plugin_proposals_per_run`, `plugin_proposals_per_day`, `plugin_removal_proposals`, `plugin_evidence_in_deep_research`; Matroska and WebM: `matroska_ffmpeg_names`, `matroska_rename_to_mka`. Review in a browser and Apply from browser Review add no portable setting; their twelve settings and whether plugins may run, their folder, developer mode, automation installs and each batch's time, memory and processor share stay on this computer, so a profile never turns the browser or plugins on. A v104 or older profile imports without the 0.8.62 fields and the receiving computer keeps its own values. |
| v106 | `V0863_PROFILE_FIELDS`, the union of `V0863_MEDIA_SERVERS_PROFILE_FIELDS` (10), `V0863_GENRES_PROFILE_FIELDS` (5) and `V0863_LAYER_II_APPLY_PROFILE_FIELDS` (1); `V0863_MEDIA_SERVER_MACHINE_LOCAL_FIELDS` (3, machine-local) | JRiver Media Center's and Kodi's behaviour choices: `jriver_update_mode`, `jriver_moved_files`, `media_server_history_copy`, `media_server_request_pace`, `kodi_update_mode`, `kodi_scan_old_folders`, `kodi_carry_history`, `kodi_rating_field`, `kodi_clean` and `kodi_refresh_covers`; how the Genre explorer counts: `genres_over_time_year`, `genres_over_time_counting`, `genres_over_time_other`, `genres_over_time_artist_names` and `genres_over_time_plays`; whether Apply converts an approved MPEG Layer II file under .mp3 first: `approved_layer_ii_handling`. The JRiver connection (`media_server_jriver`), the Kodi devices (`media_server_kodi`) and the trusted certificates (`media_server_trusted_certificates`) stay on this computer. A v105 or older profile imports without the 0.8.63 fields and the receiving computer keeps its own values. |
| v110 | `V0920_PROFILE_FIELDS` (1) | `move_folder_rest`: an album's other files move along. `naming_template` may hold parts that 0.9.1 does not know, such as `{year}`, so 0.9.1 refuses the profile. A v109 profile lacks the setting. |
| v111 | `V0940_PROFILE_FIELDS` (4) | `fill_missing_disc_titles` and `fill_missing_sort_names` control release fields. `review_garbled_letters` enables letter repairs in Review. `local_lyrics_enabled` allows offline lyric copies. Profiles through v110 preserve all four local choices. |
| v112 | `V0950_PROFILE_FIELDS` (1) | `fill_missing_song_artists` controls separate song credits. Profiles through v111 preserve the local choice. |
| v113 | `V0960_PROFILE_FIELDS` (1) | `fill_missing_conductor` controls the optional conductor field. Profiles through v112 preserve the local choice. |
| v114 | `V0980_CLASSICAL_CREDITS_PROFILE_FIELDS` (2) | `fill_missing_orchestra` and `fill_missing_soloists` control the optional orchestra and soloist fields. Profiles through v113 preserve the local choices. |
| v115 | `V0980_ALPHABET_PROFILE_FIELDS` (3) | `artist_names_alphabet`, `artist_names_alphabet_languages` and `artist_names_alphabet_scripts`: artist names in your own alphabet. Profiles through v114 preserve the local choices. `V0980_PROFILE_FIELDS` joins both 0.9.8 sets. |
| v116 | `V0990_ID3V24_PROFILE_FIELDS` (1) | `song_artists_id3v24` moves an ID3v2.3 tag to ID3v2.4 when it gets the list of separate artists. Profiles through v115 preserve the local choice. `V0990_PROFILE_FIELDS` holds every 0.9.9 field. |
| v117 | `V09100_PROFILE_FIELDS` (2) | `deezer_enabled` and `notification_sounds` control Deezer requests and desktop alerts. Profiles through v116 preserve both local choices. |
| v119 | `V0913_PROFILE_FIELDS` (8) | Main menu form, Inbox limits, retry times, settling time, empty folder and full-screen choices. Earlier profiles preserve local values. |
| v118 | `V0911_PROFILE_FIELDS` (11) | Profiles carry `sound_lossy_source_bits`, `duplicate_copies_sound_workshop`, `diagnostics_file_kib`, `artwork_scope`, `artwork_selection`, `artwork_replacement`, `full_auto_recovery_response`, `full_auto_reviewed_metadata`, `write_confirmation_policy`, `batch_failure_limit` and `external_edit_response`. Profiles through v117 preserve all eleven local choices. |
| v118 | `V0911_SOUND_MACHINE_LOCAL_FIELDS` (4), `V0911_FOLDER_TRUST_MACHINE_LOCAL_FIELDS` (1), `V0911_BUDGET_MACHINE_LOCAL_FIELDS` (1) and `V0911_RECOVERY_MACHINE_LOCAL_FIELDS` (1) | This computer keeps `sound_new_songs`, `sound_new_songs_recipe`, `sound_new_songs_folder`, `sound_enhanced_may_replace`, `trusted_tag_folders`, `ai_evidence_monthly_ceiling_usd` and `secondary_recovery_directory`. |
| v109 | `V0910_PROFILE_FIELDS`, the union of `V0910_AUDIO_TRIM_PROFILE_FIELDS` (3) | What Trim song starts and ends looks for: `audio_trim_silence_seconds`, `audio_trim_keep_seconds` and `audio_trim_silence_level_db`. A v108 or older profile imports without them and the receiving computer keeps its own values. |
| v108 | `V0865_PLEX_FOLLOWUP_PROFILE_FIELDS` (1) | `plex_nightly_followup` controls the overnight Plex check. A v107 profile preserves the receiving computer's setting. |
| v107 | `V0864_PROFILE_FIELDS`, the union of `V0864_OVERNIGHT_MEASURE_PROFILE_FIELDS` (5), `V0864_PLAYLIST_CHECK_PROFILE_FIELDS` (1) `V0864_JRIVER_PROFILE_FIELDS` (3) and `V0864_PLEX_PLAYS_PROFILE_FIELDS` (1); `V0864_PLEX_PLAYS_MACHINE_LOCAL_FIELDS` (1, machine-local) | Measuring mood, tempo and key overnight: `overnight_measure`, `overnight_measure_start`, `overnight_measure_end`, `overnight_measure_tempo_key` and `overnight_measure_mood`; when the playlist index checks the whole library: `playlist_index_check_mode`; what JRiver gets when Duplicates removes a copy: `jriver_history_to_carry`, `jriver_own_fields` and `jriver_old_entries`; how often Plex's whole play history is read again on its own: `plex_plays_read_all_again`. Whose Plex plays count (`genres_over_time_plays_account`) stays on this computer. A v106 or older profile imports without the 0.8.64 fields and the receiving computer keeps its own values. |
| v70 | `V08XAV_PROFILE_FIELDS` (2) + `V08XAF_PROFILE_FIELDS` (2) | the Albums view: `albums_small_cover_min_pixels` (its Small cover threshold), `albums_live_show_detection` (how it tells a live show); the cover facts: `cover_facts_read_workers` (files the Read cover facts job reads at once), `cover_facts_at_scan` (whether a scan records cover facts) |

One v82 holds every 0.8.37 part's settings: `V0837_PROFILE_FIELDS` joins the six parts' sets
and `V0837_MACHINE_LOCAL_FIELDS` their machine-local ones, so a v81 profile names none of them and
its `preserved_on_import` may lack all of them (`_PRE_V0837_MACHINE_LOCAL_FIELDS`).

`github_credential_ref` is machine-local without a schema change; `_PRE_GITHUB_MACHINE_LOCAL_FIELDS`
is accepted as `preserved_on_import` for every schema.

</details>

### Fix garbled letters

`domain/garbled_letters.py` reverses one mistaken reading of UTF-8 and requires a unique
round trip. `application/letter_repair.py` compares the proposed fields with the original
MusicBrainz recording or release facts for the song's current fingerprint and run. Only
the proposal's own release can supply a missing album artist. The title and album follow
`research_punctuation` after proof. A scan can trim the final nonbreaking space of a misread “à”.
Preview and confirmation require it in the actual tag. Rejects,
holds, field policies and Keep choices still apply. This operation makes no provider request.

With `review_garbled_letters` enabled, Review computes `issue:letters` from saved facts on
a worker. A completed count stays visible through concurrent saves. The desktop retries
after a pause and the browser respects its existing 120-second rebuild interval. The
filter restricts every result to proven changes even alongside a second issue.
`review.letters.preview` takes up to 256 songs, each with an inventory ID, path, candidate ID
and optional Keep list. It accepts no replacement text. `review.letters.execute` takes the
confirmation and optional one-based row numbers. Omitting a change narrows the patch while
preserving its source identity and decision ID. Rechecking every original decision in the
same write transaction prevents even disjoint selections from spending a preview twice.
The Tag editor transaction checks evidence and patch before binding the execution snapshots.
It keeps verified originals for `review.undo` or `review.bulk_undo`. The manifest's optional
`letter_run_id` lets projection retain the matching open Review run, research and fingerprint
through the verified repair, recovery and Undo. Ordinary Tag editor writes still invalidate
identification. An older ID3v1 tag stays untouched and the preview discloses it.

When another program holds a song open, the preview or repair names the song. Windows
can return access denied for a shared file during replacement. The message distinguishes
a read-only song and leaves room for a permissions problem when a lock is uncertain.
A batch still reports which changes it put back. The original system error stays in
the transaction details.

The desktop uses the long server preview timeout and a tracked, non-resumable execution
with progress. A changed song returns `letter_repair_changed` and its inventory ID (HTTP 409
on a direct call). The user must confirm the refreshed preview again. Full Auto never
runs this repair.

### Tags from names

`domain/tag_names.py` matches bounded path components with literal text and closed tag fields.
`automation/tag_editor.py` checks the exact inventory reference and nearest saved Library
scan root before matching. Draft matches read indexed paths. Exact previews use the current
file's tags, source identity, field policies and the existing mutation manifest. Both tag batch
paths bind the scan root and overwrite setting and check them again before spending the
confirmation. The writer also checks its own mutation boundary.

### Editing tags from Library

`ui/tag_form.py` compares native tags on a worker in selection order. Mixed and missing values
stay distinct. Only fields the user changes become set or clear actions. The form shows plain
comments for reference because the tag writer reserves them. The existing per-song preview
supports numbering up to 256 songs. Larger edits share one action list and use the paged batch
preview. Library looks up the completed operation in Activity for Undo.

### Explaining split albums

`application/why_split.py` finds the title's songs in the Library scope on a worker, across album
artists. `audio/album_tags.py` then opens each file once, for reading only. So several album artists
stay several, and no scan field is needed. A drive that is off is asked once and named. Saved values
serve only the songs that can't be read (`saved`), and a release ID the Library doesn't keep is no
difference. A file that names another album now is left out (`changed`). The `ambiguous` list
identifies songs with multiple album titles, editions or release IDs. For a partial comparison
(`saved`, `changed` or `ambiguous`), empty `splits` does not establish that the album is intact.
BeatNeat withholds `cures` and the tag suggestion. A literal middle-dot separator in a credit is
quoted so it cannot be mistaken for two separate names.

`domain/player_albums.py` holds one rule per player. Each returns the songs' albums. The rules are
measured: `tests/fixtures/player_albums.json` keeps 195 made-up albums and what Plex (both ways),
Navidrome, Jellyfin and Kodi showed for each, and `test_player_albums.py` compares every one. When
a new server version groups differently, scan the albums again, change the table and then the rule.
`splits` finds the reasons by trying: it makes the songs alike but for some differences, and the
smallest sets that still split are the reasons. The ways to join them are found the same way. When
neither side has a release ID, the comparison never borrows one from a third album.

`library.albums.why_split` takes `title`. Use `POST /v1/library/albums/why-split`,
`library_albums_why_split` in MCP or
`beatneat automation call library.albums.why_split --input '{"title":"Glass Park"}'`.
Each entry of `splits` holds the `songs` apart, those `beside` them, who shows it with how many
`albums` and which `reasons`, and the `cures`. `leave` is `edition`, `disc`, `copies` or `other` (another
album with this title) when the songs may well stay apart. `differences` lists each field with its
groups and whether it `splits`. A non-null `suggestion` holds `tracks` for `library.tags.preview`. It
grants no write permission. For mixed old values, `suggestion.previous` lists them in `tracks`
order. The editor rereads each song and checks its own old value before drafting the change.
It owns confirmation and Undo. The recent Plex catalog supplies only exact paths under the same
configuration (`plex`).

### Albums that no database knows

`domain/track_list.py` reads a pasted track list and pairs its lines with songs without any I/O;
`domain/album_details.py` holds the Copy album details request shapes. `automation/track_list.py`
turns the pairs into `SetTag` actions for the tag editor's preview (source `track_list`), spent by
`library.tags.apply`. Pairs never cross a disc (`song_disc`: the disc number, a `CD 2`
folder or a `2-03` name), the number steps use only numbers the lines give, a song on disc 2
or later pairs by number only with a line that names its disc (`why_unpaired` says so when it
is left), a four-digit number from 1000 up stays in the title, and each disc has its own track
total. `automation/album_details.py` reads the source song's tags and front
picture, previews the tags (source `album_details`), makes each format's cover as the write
does (`_embedded_artwork`, the format check, the cut-short-frame refusal) and binds the
picture, the cover targets and the cover write settings into its own confirmation. Its execute writes the tags through
the tag editor and then the cover through `_execute_confirmed_artwork_plan`, one plan per
container format, with the backup always kept. Both sources refuse the whole preview when one
song is refused (`_WHOLE_SELECTION`). The desktop dialogs are in `ui/album_text_dialogs.py`.

## Related documents

| Need | Document |
|---|---|
| Documentation index | [`README.md`](README.md) |
| Rules for AI coding agents | [`../AGENTS.md`](../AGENTS.md) |
| Contribution workflow | [`../CONTRIBUTING.md`](../CONTRIBUTING.md) |
| Architecture and boundaries | [`architecture.md`](architecture.md) |
| Development setup and local runs | [`development.md`](development.md) |
| Tests, CI, Graphify, packaging and release | [`testing-ci-release.md`](testing-ci-release.md) |
| Current capabilities, limitations and roadmap | [`project-status.md`](project-status.md) |
| Decision rules and every setting | [`business-logic.md`](business-logic.md) |
| Album-choice rules | [`album-choice-rules.md`](album-choice-rules.md) |
| Automation operations (CLI, HTTP, MCP) | [`automation.md`](automation.md) |
| AI assistants and command-line examples | [`ai-and-cli-examples.md`](ai-and-cli-examples.md) |
| Mutation, recovery and Undo contract | [`data-safety.md`](data-safety.md) |
| Provider and network policy | [`providers.md`](providers.md) |
| Metadata and naming policy | [`metadata-policy.md`](metadata-policy.md) |
| Privacy and credentials | [`privacy.md`](privacy.md) |
| User workflows and settings | [`user-guide.md`](user-guide.md) |
| UI design target and interaction rules | [`ui/README.md`](ui/README.md) |
| Version history | [`../CHANGELOG.md`](../CHANGELOG.md) |

### Sound evidence after a tag write

For verified metadata transactions, projection checks the previous inventory snapshot before
carrying the fingerprint and moving the current recording run. Review Apply consumes its approval.
The inventory triggers still invalidate measurements on change. Within the locked projection,
`db/sound_continuity.py` restores measurements of that exact input at the new identity.
An outside change can reuse a versioned audio payload check from Duplicates. Without proof,
an earlier print can remain visible while detached from current comparisons and awaiting the
normal fingerprint queue. The automatic queue follows the user's fingerprinting setting.

For an applied proposal, `current_candidate()` checks whether a scan recorded an outside
change in `outside_change_observed_at_ns`. Restoring a removed file preserves that observation.
A fresh Review Apply supersedes the earlier applied candidates for that song before clearing
the marker, so Undo cannot revive a change that predates the outside edit. The original
decisions and transaction history remain intact. Earlier versions could clear the song’s research
run after a write. Review shows the newest Apply that still stands, once per song. If all
were reversed, Review marks the last one **Undone**. This display rule grants no permission
to write or undo a file.

### Album covers in Review

`ui/review_album_controller.py` follows the selected inventory record through the
Library album index in a worker. Each thumbnail keeps its cover group's song
count even when another picture is unavailable. The song previews keep their
original colours while disabled. The chooser uses the Albums size setting,
so only a known shorter side below the threshold gets the Small label.
The list and its proposal remain mounted while
`ui/review_album_covers.py` shows the shared chooser. The chooser owns search
generations. Leaving an album clears its images, preview and kept-song choices.

`automation/review_album_covers.py` composes existing standing cover decisions.
It checks the complete album and selected paths again under the same database
write lock as the sealed batch and the individual decisions for songs without
proposals. A local album picture needs the reviewed-cover store. The decision
pins a verified JPEG or PNG copy by digest. A standing choice carries no Apply
authority and never creates an approved cover.

### Hand edits in Review

`db/own_edits.py` reads committed Apply events for the songs in the current batch.
It excludes committed Undos and compares each field's latest written value with the
inspected value. Editor patches also supply earlier evidence. Projection records
changed fields for custom Review values, Artist names overrides and user-added
spelling pairs in the existing journal evidence. Built-in spelling rules,
automatic letters and release fills are excluded.

Bulk previews and decisions consult the same evidence. Only the single-song
desktop comparison passes an explicit set of released fields. Automatic plans
preserve matching release fields before the execution snapshot is bound. The
database restriction on recording manual choices remains in effect. The shared
`review.approve_all.preview` result includes `own_edit_count` on all transports.
