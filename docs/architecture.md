# Architecture

This page explains how BeatNeat is structured and where its safety boundaries sit: the runtime
components and layers, the stages a track passes through, what the database stores and guards,
how every write is journaled and recovered, how the shared automation service admits work, and how
the desktop keeps long jobs off the GUI thread. It is written for contributors and reviewers who
need the reasons behind the code layout. The decision rules that run inside these boundaries
(scoring, release policy, Full Auto gates, the write sequence, provider limits) and the settings
that govern each rule are in [How BeatNeat works: business logic and
settings](business-logic.md). For setup and how-tos, read the [developer
guide](developer-guide.md); for the detail of each mechanism, the [developer
reference](developer-reference.md).

Back to the [documentation index](README.md).

## Contents

- [System overview](#system-overview)
- [Pipeline boundaries](#pipeline-boundaries)
- [Persistence](#persistence)
- [Identification, Deep Research and Review](#identification-deep-research-and-review)
- [Transaction execution and recovery](#transaction-execution-and-recovery)
- [Automation service](#automation-service)
- [Plex synchronization](#plex-synchronization)
- [Configuration and secret handling](#configuration-and-secret-handling)
- [Providers and network policy](#providers-and-network-policy)
- [Update checks](#update-checks)
- [UI and threading](#ui-and-threading)
- [Maintenance boundaries](#maintenance-boundaries)
- [Related documents](#related-documents)

## System overview

BeatNeat is a PySide6 desktop shell and three automation transports (CLI, HTTP API, MCP) over
one shared automation service and a set of service-oriented layers: discovery, fingerprinting,
providers, identification, Review, persistence, and a separately authorized transactional mutation
layer. Reading, researching and proposing never write media; only the transaction services do,
and only with explicit authorization.

```mermaid
flowchart TB
  subgraph clients["Clients"]
    UI["Desktop UI<br/>ui/"]
    CLI["CLI<br/>cli.py"]
    HTTP["HTTP API<br/>automation/api.py"]
    MCP["MCP server<br/>automation/mcp_server.py"]
  end
  subgraph automation["Automation layer: automation/"]
    ACT["Activity registry<br/>write gate and lanes"]
    SVC["AutomationService<br/>catalog and invoke"]
    RUNS["Operation runs<br/>runs.py"]
    OPS["Operation modules<br/>*_operations.py"]
  end
  subgraph services["Application services: application/"]
    READ["Read side<br/>scan, fingerprint, identify,<br/>research, audits, analysis"]
    WRITE["Transaction services<br/>Apply, artwork, rename,<br/>conversions, repairs, removals"]
    REC["Recovery<br/>startup, roll-forward,<br/>recovery attention"]
  end
  DOM["Domain rules<br/>domain/"]
  subgraph persistence["Persistence: db/"]
    PROJ[("Current projections<br/>inventory_records")]
    HIST[("Append-only history,<br/>journals and triggers")]
    LEASE[("Writer lease")]
  end
  subgraph adapters["Adapters"]
    AUD["Audio formats<br/>audio/"]
    FS["Filesystem<br/>filesystem/"]
    PRV["HTTPS transport and<br/>gateways: providers/"]
  end
  CLI --> ACT
  HTTP --> ACT
  MCP --> ACT
  ACT --> SVC
  RUNS --> SVC
  SVC --> RUNS
  SVC --> OPS
  UI --> SVC
  UI --> READ
  UI --> WRITE
  SVC --> READ
  SVC --> WRITE
  OPS --> READ
  OPS --> WRITE
  READ --> DOM
  WRITE --> DOM
  READ --> PROJ
  WRITE --> HIST
  WRITE --> PROJ
  REC --> HIST
  LEASE -. "guards every write" .-> HIST
  READ --> PRV
  READ --> AUD
  WRITE --> AUD
  WRITE --> FS
  READ --> FS
```

| Component | Responsibility | Where it lives |
|---|---|---|
| Clients | The desktop renders paged queries and runs work on background threads. The CLI, HTTP API and MCP server validate, authenticate, serialize and delegate; no transport holds business or safety logic. | `ui/`, `cli.py`, `automation/api.py`, `automation/mcp_server.py` |
| `AutomationService` | One transport-neutral contract with the capability catalog (376 operations), dispatch through `invoke`, previews and confirmation ids. | `automation/service.py` |
| Activity registry and lanes | Registers every transport call, applies the write gate, and admits research and write work by the files each names. | `automation/activity.py`, `automation/lanes.py` |
| Writer readiness | Refuses writes while the process is read-only, recovering or draining; drains a server for a restart. | `automation/writer_readiness.py` |
| Operation runs | The durable asynchronous form of any operation, paused, resumed or cancelled at safe boundaries. | `automation/runs.py` |
| Read-side services | Scanning, inspection, fingerprinting, identification, Deep Research, audits, cohort and duplicate analysis. They never write media. | `application/` |
| Transaction services | Every media write: metadata and path Apply (single and bulk), artwork, filename-only renames, conversions, repairs and recoverable removals. | `application/metadata_mutation.py`, `bulk_metadata_mutation.py`, `artwork_mutation.py`, `filename_rename.py` and the repair families |
| Recovery | Startup recovery, byte-proven roll-forward, and the read-only recovery-attention report. | `application/transaction_recovery.py`, `file_recovery.py`, `artwork_recovery.py`, `bulk_file_recovery.py`, `recovery_attention.py` |
| Domain | Immutable values and policy, free of Qt, sessions and I/O. | `domain/` |
| Persistence | SQLite through SQLAlchemy and Alembic: projections, append-only history and journals, SQL guards, the writer lease. | `db/` |
| Adapters | Audio format backends, link-safe discovery and path identity, the bounded HTTPS transport and the provider gateways. | `audio/`, `filesystem/`, `providers/` |

The rules for what each package owns and must not do are in the developer guide's [Architecture at
a glance](developer-guide.md#architecture-at-a-glance); the end-to-end data flow and the request
sequence are in its [Data flow](developer-guide.md#data-flow) section.

### Processes and the writer

- One process at a time holds the [writer lease](#writer-lease) for a database. The desktop,
  HTTP API, MCP server and one-shot terminal changes all use it.
- A [terminal call](automation/servers-clients-and-runs.md#terminal-calls) can send changes
  to the verified local API writer for that database. The server enforces its usual checks.
- The playback-only MCP server (`beatneat automation mcp --playback-only`) takes no lease, runs
  no migrations or recovery, and opens the database read-only.

## Pipeline boundaries

A track moves through explicit stages. Each stage persists its own outcome, and each later stage
needs its own trigger and, for writes, its own authorization.

```mermaid
flowchart LR
  subgraph readonly["Read-only stages"]
    direction LR
    S1["1 Scope"] --> S2["2 Discovery"] --> S3["3 Inspection"]
    S3 --> S4["4 Fingerprint"] --> S5["5 Provider lookup"]
    S5 --> S6["6 Candidate evaluation"] --> S7["7 Identification projection"]
    S7 --> S8["8 Review"]
  end
  S8 -->|"exact manifest and<br/>explicit authorization"| S9["9 Mutation"]
  S9 -. "interruption" .-> S10["10 Operational recovery"]
  S11["11 Release trust"] -. "attested artifacts and<br/>update discovery" .-> APP
  APP["Installed application"]
```

| # | Stage | Boundary |
|---|---|---|
| 1 | Operation scope | Immutable folders and selected files, with recursion stored per root. |
| 2 | Discovery | Iterative, link-safe discovery of supported audio files without materializing the whole library. Audio files of formats BeatNeat does not read are reported separately. |
| 3 | Metadata inspection | Read-only Mutagen tags and best-effort technical audio facts. |
| 4 | Fingerprinting | Bounded `fpcalc` subprocess execution and validated Chromaprint output. |
| 5 | Provider lookup | Cached, rate-limited AcoustID, MusicBrainz (or a self-hosted mirror), structured Wikidata, Cover Art Archive, Apple artwork and track-catalog, Deezer and Discogs facts. |
| 6 | Candidate evaluation | Conservative evidence scoring; no source mutation. |
| 7 | Identification projection | Current state, confidence and reason for fast UI queries. |
| 8 | Review | Persisted before/after proposals, evidence, sources, confidence and user decisions. |
| 9 | Mutation | Exact manifest plus explicit authorization, verified backup and staging, append-only events, no-replacement promotion, recovery, rollback, History and Undo. Filename-only Library updates use a separate exact preview transaction that preserves every audio byte and tag. |
| 10 | Operational recovery | Local privacy-filtered crash evidence, stale-session markers, Safe Mode, committed-state database backup and restart restore, and durable processing-state recovery (see below). |
| 11 | Release trust | Checksums, CycloneDX SBOM, in-toto/SLSA provenance, GitHub build attestations and explicit attestation-gated [update discovery](#update-checks). |

> [!IMPORTANT]
> No earlier stage implies a later stage. In particular, metadata `Read` does not mean
> fingerprinted, provider-matched, identified, or ready for Review.

Process To Approval checkpoints use a separate versioned operational document in `app_settings`
(`library-processing-checkpoint-v1`). A restart continues from the exact saved completed-unit
boundary over the exact saved path scope and reuses completed projections.

### Inspection, fingerprinting and audits

- **Discovery** walks an explicit directory stack, never follows links, and yields supported audio
  files. Unsupported audio files are recorded on their own (migration
  `0080_unsupported_media_files`).
- **Inspection** reads tags through Mutagen without writing. It also persists the current
  Composer, Producer and Publisher tags (migration `0040_inventory_researched_credits`), so Review,
  desktop, API, MCP and CLI compare proposed researched credits against the same inventory
  snapshot instead of treating every populated credit as a change.
- **Fingerprinting.** `ChromaprintAdapter` runs an explicit executable and argument list with
  AcoustID-compatible algorithm 2, requests JSON, applies a timeout and output validation, and
  supports deterministic injected runners. `FingerprintService` persists a successful fingerprint
  through the normalized repository and updates the current projection atomically. A missing
  `fpcalc` produces a blocked state and reason; it never produces a fake success.
- **Audio-integrity audit.** `AudioIntegrityAuditService` is a bounded read-only worker boundary
  over exact inventory snapshots. It reads at most a 1 MiB prefix and a 256 KiB tail per selected
  file, combines structural frame and ID3 checks with parser and fingerprint-duration evidence,
  discards the audio bytes, and compare-and-swaps only a still-current result into SQLite. The
  Library model exposes a sortable state and color-independent findings.
- **Collection cohort inference** is read-only. It pages through all metadata-readable
  inventory rows into immutable album groups, keyed by normalized album artist plus album
  identity, or by parent directory when the album artist is absent.
  - Shared album artist, totals, date and genre require majority support.
  - Track totals are derived only from a complete unique single-disc `1..N` sequence when every
    explicit total is absent; disc totals require a complete observed `1..N` disc range.
  - Duplicate positions, conflicting totals and out-of-range values remain explicit issues.
  - The service does not persist its proposals or mutate media.

### Synthetic UAT

The developer-only synthetic UAT path composes these same boundaries rather than inserting
database rows directly. `application/uat_seed.py` creates a new isolated `AppPaths.from_base` tree,
scans one generated fixture, injects deterministic fingerprint and provider adapters at the
documented service boundaries, persists a normal Review dossier, and records exact evidence. It
never records approval or execution authority. `launch-uat` validates the completed marker before
it passes the isolated paths to the normal desktop bootstrap.

### Trial copy

A developer-only kit to try the desktop by hand before a release, on Windows. One command builds
it, and builds it anew with another version:

```powershell
uv run --offline python scripts/trial/setup.py --to C:\Temp\BeatNeat-trial --worktree <checkout>
```

- **Contents.** `Start trial.cmd`, `Reset trial.cmd`, `Checklist.html` and a `data` folder: an
  invented library with generated sounds and drawn covers, its database, and made-up Plex, Kodi,
  Jellyfin and JRiver servers on 127.0.0.1. MusicBrainz, AcoustID and covers are answered inside
  the program.
- For a fresh setup in a separate trial folder, add `--empty` to the setup command and open
  `First start.cmd`. Choose the generated Music folder under the trial's home folder. The trial
  preserves its four local servers and checks for updates only on request. A database with no
  paths passes only in this mode with no inventory rows or scan roots. JRiver names below
  `M:\Music` in its own follow-up payloads do not grant access to that drive.
- **Walls.** Every trial process puts them up before it loads anything else
  (`scripts/trial/isolation.py`, through `scripts/trial/child/sitecustomize.py`). It writes only
  in `data`, connects only to the made-up servers and starts only the audio tools. On Windows it
  also runs with low integrity, so Windows refuses other writes too.
- **Proof.** Each start checks the walls first (`scripts/trial/prove.py`) and stops if one line
  fails. `python scripts/trial/start.py --check <folder>` does only that, without a window.
- **Workshop.** The songs in `workshop.py` have the faults that the audio tools look for: damage,
  loudness, silence, copies and backups. Mood needs an add-on that the trial doesn't have, so
  `mood_stand_in.py` makes its values up from tempo and key.
- **A walk without a screen.** `python scripts/trial/walk.py --to <folder> --worktree <checkout>`
  builds a throwaway trial and opens every tool in it: check, question, Apply, Activity and Undo.
  `index.html` in that folder shows a picture of each step with the page's own sentences, and
  first what looks wrong: an error, a check that doesn't end, a button that is off without a
  reason, words that are cut off. `--tools credits,mood` walks only those. Each tab of Media
  servers is a stop of its own: `media_servers.kodi_clean`, or `media_servers` for all of them.
  It also asks for the Undo of a leveling and a conversion after another program changed the file,
  and opens every tool once after every other one. `--keep` undoes nothing and opens every page
  and tool again after each change: none may become unreadable. All tools take about 25 minutes.
  A tool that needs a selection, a field or a choice first gets it in `ERRANDS` of
  `walk_window.py`.
- **New tools.** Give a tool something to find in `demo_music.py`, `workshop.py`,
  `demo_database.py` or the made-up servers, and a section in `checklist.py`.
  `tests/unit/test_trial_kit.py` fails for a tool that the checklist doesn't name.
  `tests/integration/test_trial_copy.py` builds a whole trial, counts what each tool finds, and
  runs the audio tools' changes and Undos.
- **A new copy.** `NEW` in `checklist.py` says what the copy has that the one before had not. The
  checklist begins with it, so write it anew for each copy.

## Persistence

### Database and startup

- SQLite is accessed through SQLAlchemy. File databases enable WAL, a 60-second busy timeout and
  foreign keys, and every connection registers the deterministic validation functions the schema
  guards call.
- Rename, Bulk Apply and Full Auto pass the conflict kind and image role from
  `CompanionFileError.conflict` to the folder planner. An occupied destination and two
  covers of the same role can both block a departure and any arrivals that depend on it.
  The warning text is for display only.
- Filename and metadata transactions include approved shared album image copies in their exact
  plans. They verify the source and backup, stage the image and publish only to a vacant path.
  Undo retires the verified created file into managed recovery. If interrupted publication
  leaves ambiguous paths, recovery preserves the files for inspection.
- Startup runs the packaged Alembic migrations to `0213_duplicate_entries`
  (177 revisions). A process that holds the writer lease then marks stale scan jobs and research runs
  interrupted and recovers incomplete artwork, file, batch and lossless-conversion transactions
  and their projections before the writable main window is built. A desktop that starts read-only
  leaves recovery to the lease holder.
- Recovery-required entries judged at an earlier start are skipped while their journal and files
  are unchanged (`application/recovery_memo.py`).
- The schema combines current projections with normalized, append-only history.

How to add a migration, and the SQL portability rules, are in the developer guide's [Database and
migration policy](developer-guide.md#database-and-migration-policy); every revision is listed in
its [Migrations](developer-guide.md#migrations) table. Every table and column, with the features
that write and read it, is in the [data model and data dictionary](data-model.md).

### Current projection

`inventory_records` provides bounded, paged Library queries across roughly 300,000 potential files.
It stores current metadata and explicit metadata, fingerprint, provider, identification,
confidence and Review state, plus the exact-snapshot audio-integrity result. It is a projection,
not the historical audit source.

- Migration `0025_audio_integrity_audits` adds the bounded integrity projection. A later size or
  modification-time discovery invalidates it together with the rest of current identification
  authority.
- When file size or nanosecond modification time changes, the current fingerprint, provider,
  identification and Review projection is reset while normalized historical rows remain intact.

### Normalized history

| Table | What it keeps |
|---|---|
| `fingerprints` | Chromaprint payloads, deduplicated by algorithm, version, duration and digest. |
| `identification_runs` | Immutable source-file and fingerprint snapshots. |
| `provider_lookup_jobs` | Deduplicated provider-local work identity and the current queue state. |
| `provider_lookup_attempts` | The immutable terminal outcome of each provider request in each run. |
| `provider_results` | Canonical, sanitized, normalized provider facts linked to a run and job. |
| Candidate and evidence tables | Rankings, recording and release context, supporting and conflicting facts, retrieval provenance and decisions. |

- Database delete guards reject hard deletion of normalized anchors and leaf facts, so cascade,
  detach or direct-delete semantics cannot erase audit records.
- Scan roots and durable scan jobs keep scope snapshots, progress and error counters, timestamps,
  and terminal or recovery state. Stale running jobs become interrupted on startup.
- Provider cache rows are unique by provider and key, carry expiry timestamps, and reject
  secret-like payload keys recursively.

### Guards and migration facts

Each guarantee below is enforced in SQLite (triggers and constraints) as well as in the
repositories, so it also holds against hostile direct SQL that bypasses repositories and
executors.

<details>
<summary><strong>Migrations that define the history, authority and recovery guarantees</strong></summary>

| Revision | Guarantee |
|---|---|
| `0010_legacy_fingerprint_integrity` | Normalizes trustworthy legacy ready fingerprints as Chromaprint algorithm 1 records, resets unsupported downstream legacy projections, and enforces foreign keys for current fingerprint and run links and for candidate-to-run linkage. |
| `0011_leaf_history_guards` | Extends hard-delete protection to provider attempts and results and to run-scoped candidate and evidence facts, while keeping the legacy unscoped dossier-replacement behavior. |
| `0014_chromaprint_algorithm_2` | Preserves the historical rows but clears incompatible current projections, so AcoustID-compatible algorithm 2 fingerprints are regenerated before lookup. |
| `0015_normalized_provider_caches` | Removes legacy raw-envelope MusicBrainz cache rows while keeping normalized provider cache entries and all durable identification history. |
| `0016_mutation_journal` | Preserves the earlier immutable planning history. |
| `0017_review_decision_history` | Detached, immutable snapshots for explicit approvals and keep-unresolved decisions. Snapshot rows survive candidate-dossier replacement, and direct SQL guards reject updates and deletion. |
| `0018_artwork_transaction_events`, `0019_file_transaction_events` | Append-only execution event streams for artwork and for managed tags and paths. |
| `0020_file_projection_and_event_guards` | Separates durable filesystem completion from inventory and Review projection, and adds raw-SQL payload, ordering, parent and Undo-claim guards. |
| `0021_artwork_event_guards` | The equivalent JSON-shape, immutable-provenance, committed-parent and exclusive-Undo authority at the artwork event table. |
| `0022_review_execution_snapshots` | Binds each metadata Apply decision one-to-one to the exact canonical executable manifest and authorization, with immutable raw-SQL guards and event-boundary revalidation. |
| `0023_single_use_review_authority` | Consumes each approved Review decision at most once across both the metadata and the artwork Apply streams, binds file Undo payloads field for field to committed Apply parents, and validates artwork provider and final-URL pairs through the canonical parser at the SQLite boundary. |
| `0024_artwork_execution_snapshots` | Binds each confirmed artwork Apply to an immutable canonical snapshot of its source path, Review decision and candidate, provider identity, expected and final URLs, and exact image digest before any filesystem intent. SQLite and repository guards require the first Apply event to match that snapshot byte for byte. |
| `0025_audio_integrity_audits` | The bounded audio-integrity projection. |
| `0029_workflow_activity_events` | Immutable visible outcomes for operations that stop before filesystem intent. |
| `0030_workflow_activity_transitions` | Keeps that append-only boundary while allowing one `STARTED` event and one terminal event to share an operation identity; the repository rejects mismatched scope, repeated starts and second terminal outcomes. |
| `0031_artwork_event_schema_compatibility` | Repairs the schema-version-1 artwork-event constraint kept by databases migrated before the version-2 artwork authority payload, preserving immutable version-1 history while accepting current version-2 artwork transactions. |
| `0037_recheck_file_recovery` | Lets a terminal `RECOVERY_REQUIRED` file operation record one new recovery intent for explicit re-evaluation (see [recovery](#startup-recovery-and-roll-forward)). |
| `0038_repeatable_review_approval` | Removes the one-decision-per-candidate constraint while preserving immutable history (see [Review](#review)). |
| `0039_plex_workflow_history` | Adds `plex_sync` to the append-only workflow activity vocabulary: one STARTED and one terminal result for every targeted Plex request. |
| `0040_inventory_researched_credits` | Persists the Composer, Producer and Publisher tags read during inspection. |
| `0048_backfill_provider_artist_aliases` | A bounded, idempotent derivation from retained sanitized MusicBrainz provider results into the normalized alias graph. It contacts no provider and overwrites no existing alias key. |
| `0053_writer_lease` | The single-row record of which process may write the database. |
| `0057_artwork_recovery_roll_forward` | One transition out of the artwork `RECOVERY_REQUIRED` state, for a provable roll-forward. |
| `0066_reviewer_decisions` | Durable reviewer decisions and the inventory path history. |
| `0067_operation_runs` | The kept [operation runs](#operation-runs); a finished run never changes. |
| `0068_compact_bulk_file_events` | Compact bulk journal events: later events name their intent's identity lists. |
| `0069_research_retention_log` | A sanctioned, logged way to remove or thin superseded research. |
| `0070_foreign_key_child_indexes` | An index for each foreign key that had none. |
| `0071_tranche_jobs` | Resumable tranche jobs. |

</details>

### Library statistics snapshots

`library_statistics_snapshots` (migration `0082_library_statistics_snapshots`) is the history the
Home charts and the Analytics workspace read: one row per snapshot of the Library's aggregate
statistics, with a few scalar columns (tracks, albums, artists, bytes, playing time) beside the
UTC time and a versioned JSON payload of breakdowns, the changes applied since the previous
snapshot and their cumulative totals. It is derived data, not history a write relies on:
retention deletes rows and no write, recovery or Undo reads them.

### Cover facts

`cover_facts` (migration `0083_cover_facts`) holds, per inventory record, what its file's
embedded picture is: width and height from the image header, bytes, type, the SHA-256 of the
picture's bytes and its 64-bit difference hash, with the file's size and modification time it was
read from (a row exists only while they match the record's: the insert checks them and a
trigger deletes the row when they change). The *Read cover facts* job
(`automation/cover_facts_runs.py`, `library.cover_facts.read`) reads each Library file's tag
picture (never the audio) and a scan records the facts of the MP3s it inspects
(`cover_facts_at_scan`). `application/cover_facts.py` is the contract the Albums view reads:
`cover_facts_coverage` and `summarize_album_covers` (every album in one pass over the facts
alone, without the inventory's wide rows). Derived data: no write, recovery or Undo reads it, and
the downgrade drops it and its trigger.

- **Who writes.** Only the process that holds the [writer lease](#writer-lease) and accepts writes
  (the automation servers and the desktop each run a `LibraryStatisticsMonitor` daemon thread;
  `application/library_statistics.py`). It takes a snapshot the first time each local day, after a
  completed scan, after a burst of applied changes once the journals have been quiet for five
  minutes and no write runs, and on request. Nothing is taken in Safe Mode.
- **How.** One read transaction computes the figures with SQL aggregates (the Library's rows are
  copied once into a temporary table of the connection, then grouped), reads each journal's last
  sequence and the previous snapshot; a separate short write transaction inserts the row and
  applies the retention. The changes are counted between the previous snapshot's journal marks
  and the current ones, so the cost is bounded by what changed.
- **Scale.** About 0.4 s and 5 KB per snapshot for an 18,000-track library
  (`tests/performance/test_library_statistics_scale.py`).

### Analytics

The Analytics workspace and Home's library health read the Library, the snapshots and the
journals; they never write.

- **Figures.** `application/library_analytics.py` holds the catalogue: 46 metrics on 11 tabs, each
  a chart form, a unit and a source. Library figures are SQL aggregates over the Library's rows
  (the snapshots' scope) narrowed by the filter row; over-time figures read the last snapshot of
  each local day; change, Plex and provider figures read their journals and tables. A tab's
  figures are read in one read transaction, off the GUI thread. One statement reads the
  Library's tracks per tab (a shared grouping of the small-domain keys, shared album and artist
  groupings). Only disposable read workers map the database on known local volumes. The
  journals are counted
  by sequence spans from their indexes and the provider figures from theirs. A production-shaped
  library of 190,660 tracks reads any tab in about 1 to 2 s
  (`tests/performance/test_v088_analytics_production_scale.py`, `scripts/measure_analytics.py`).
- **Drill-downs agree with the bars.** `db/analytics_expressions.py` holds one SQL expression per
  dimension. A chart groups by it; the Library lists a bar's tracks by comparing it with the
  bar's key (`InventoryFilter.analytics`, `domain/analytics.py`). Whole-album and whole-artist
  facets (an album's main genre, an artist's first decade, album completeness) rank an aliased
  inventory scoped and filtered like the chart (`db/inventory_scope.py`). A junk genre (the
  `junk_genres` setting) is no genre in both (`genre_of`), and a group compared without regard to
  case is labelled with its most common spelling.
  Charts and drill-downs share `basis_year` for the range in `AnalyticsFilters`.
  It selects the release year, the year first scanned, or the earliest valid original year
  among applied matches with the release year as fallback. Both bounds use one inclusive
  SQL `BETWEEN`. A played year belongs to a play and never enters the Library query.
- **Interfaces.** `analytics.metrics`, `analytics.catalog` and `analytics.tracks` return the same
  figures and tracks to automation clients (`automation/analytics_operations.py`).
- **Desktop.** `ui/charts.py` draws a figure (QPainter from the `chart_*` tokens, with a table
  view, tooltips, keyboard access and CSV/PNG export); `ui/analytics_workspace.py` is the
  workspace; `ui/home_health.py` is Home's panel.

### Writer lease

`db/writer_lease.py` keeps one row in `writer_leases`. A process that holds it may write. In a
guarded process (an automation server or the desktop) that does not hold it, every INSERT,
UPDATE, DELETE or REPLACE raises `WriterLeaseUnavailableError` until the holder stops or its lease
goes stale.

| Aspect | Value |
|---|---|
| Heartbeat | Every 20 seconds (`HEARTBEAT_SECONDS`). |
| Stale after | 90 seconds without a heartbeat (`LEASE_TTL`). A holder on the same computer whose process no longer exists is replaced at once; a holder on another computer, or one whose liveness cannot be checked, must go stale first. |
| Retry of a write | At most every 10 seconds (`_RETRY_SECONDS`). |
| Refusals | `writer_lease_unavailable` (retry after 20 s), `writer_recovering` (10 s), `writer_draining` (30 s). The HTTP API answers 503 with `Retry-After`; MCP and the terminal name the code. |

- The servers take the lease at start and also from their heartbeat. The desktop
  (`ui/desktop_writer.py`) only renews a lease it holds, so an idle window never takes the lease in
  the seconds a server restarts; a write it attempts still retries the lease.
- Startup recovery runs on every transition to held, not only at start. While it runs, every
  write statement outside the recovery's own thread and every new write operation is refused
  (`WriterRecoveringError`).
- A desktop that starts read-only can [take over writing](#ui-and-threading) from a local
  automation API server.
- **The end of a program** (0.9.11) has a fixed order: refuse new changes, ask the running ones to
  stop after a whole song, wait for them, close the service, give the lease back.
  - It waits up to 20 seconds, or 8 after a stop signal, because Docker kills after 10
    (`automation/end_writing.py`, `ui/desktop_end.py`).
  - If a change still runs then, the lease is kept and the process ends with it. The next program
    takes it as from one that died, and repairs the change.
  - A write that comes later is refused, also before it touches a file (`writing_authority.py`).

### Bundled SQLite library

`db/sqlite_library.py` chooses the SQLite library once per process, before the first connection,
and freezes the choice; a changed setting applies at the next start (`pending_restart`).

| Choice (`sqlite_library`) | What runs |
|---|---|
| `bundled` (default) | The `pysqlite3` package, the standard library's `sqlite3` module packaged on its own and statically linked with a current SQLite. A newer staged release in `sqlite-library/pysqlite3-<version>` beside the database is preferred when it is newer than the environment's copy. |
| `python` | CPython's own `sqlite3`. It is also the safe fallback when the bundled module cannot be imported or fails its self-test; the process then says why (`fallback_reason`). |

- Two copies of SQLite in one process must never open the same database file (POSIX `fcntl` locks
  belong to the process), so every raw connection goes through `connect` and every engine through
  `dbapi`.
- The settings live in the database, which cannot be opened before the library is chosen, so a
  settings save also writes the choice into the machine-local `sqlite-library.json` beside the
  database. `BEATNEAT_SQLITE_LIBRARY` (`bundled` or `python`) overrides both.
- SQLite's file and WAL formats are stable across versions: a database written by one library
  opens in the other without migration, in either direction.
- The self-test, at every activation and before a staged update is accepted, requires SQLite
  3.37.2 or newer (`MINIMUM_SQLITE_VERSION`), JSON1, a working WAL database, deterministic user
  functions, the backup API and read-only `file:` URIs. FTS5 is reported, not required.
- `sqlite_auto_update` paces SQLite release checks by `update_check_schedule`. With `automatic`
  (default), a newer bundled package is downloaded from PyPI, checked for size and SHA-256,
  self-tested and installed beside the database while no write runs, and is used from the next
  start; `notify` only announces; `off` never checks. An installer build only announces.

## Identification, Deep Research and Review

### Identification

- **Provider work is persisted first.** Provider lookup jobs, per-run attempts and results are
  persisted before candidate evaluation. Successful, no-match, blocked, partial, retryable-failure
  and terminal-failure outcomes remain distinct. A run cannot become terminal until every child
  provider attempt is terminal, and provider attempts cannot change after their parent run
  becomes terminal.
- **`IdentificationService`** creates an immutable run snapshot, persists provider work and
  results, constructs explainable evidence, ranks candidates conservatively, writes Review
  dossiers, and updates the current projection. It never mutates audio files. Missing
  prerequisites and provider errors cannot be converted into empty successful matches.
  Re-identification preserves prior candidates and evidence while the Review queue exposes only
  the current run.
- **Filename evidence.** An unambiguous `Artist - Title` filename is independent identity evidence
  rather than a last-stage display hint. A fingerprint candidate that conflicts with its title or
  performer cannot become Ready through confidence alone.
- **Duration evidence.** A reference duration that differs from the local duration by more than
  the larger of 12 seconds or 8 % rejects ordinary identification unless the filename or provider
  declares a known edit, mix, live, extended or similar variant. Agreement contributes to the
  score; an absent duration stays neutral instead of being fabricated.
- **The measured local length** is `domain/duration.py`'s `effective_local_duration`: the counted
  MPEG length when the header gave only an estimate, else the decoded fingerprint length when the
  header duration disagrees with it by more than 15 % and 10 seconds, else the header duration.
- **Adaptive enrichment** stops early only when both recording confidence and a non-compilation
  artist-album context are strong.
  - Compilation-only recording entities are not persisted as album proposals and cannot stop the
    bounded recording fan-out.
  - A sourced primary-album context receives a small ranking bonus across otherwise similar
    recording entities; the displayed recording-confidence score is unchanged.
- **Release alternatives** are ranked by the configured `original_album_policy`:
  - `earliest_album` favors official primary albums without compilation, live or remix secondary
    types;
  - `earliest_release` favors edition chronology;
  - `prefer_user_edition` compares the existing album title.

  At most three release contexts per recording proceed to candidate persistence. Policy
  confidence and a human-readable rationale are stored as release evidence, separately from
  recording-identity confidence. The result is still a Review proposal and is never applied
  automatically.
- **Original-album classification** treats strong catalogue-only titles such as `Icon`, `The
  Collection` and `The Singles`, branded chart packages, numbered hits or classics sets, explicit
  year ranges, and decade-plus-genre series as compilations when provider secondary-type metadata
  is missing. Short ambiguous titles such as `Gold` stay blocked until an exact online
  release-group lookup proves a primary artist Album without a disfavored secondary type.
- **Featured artists.** `featured_artist_policy` and `featured_artist_join_style` are validated
  user settings that identification and Deep Research consume when they materialize proposed
  Artist values. The Review repository applies the same current policy when it projects
  persisted candidates and when it materializes default single or bulk approval values. This
  covers legacy, filename-fallback, desktop, MCP, API and CLI paths without mutating immutable
  provider runs or requiring another lookup. Primary-only removes a featured credit; included
  credits standardize provider variants to `feat.`, `featuring` or `ft.`, while raw provider
  credits remain part of the evidence.

### Deep Research

`DeepResearchService` is a separate worker-owned resolver behind the same `IdentificationRunner`
boundary. Unlike normal AcoustID identification, it requires online lookup and MusicBrainz but no
credential.

- **Cues.** It searches unambiguous filename cues before current tags and omits stale tag cues that
  contradict the filename identity. It continues from artist-constrained cues through title-only
  cues even after a strong recording match, because recording confidence alone does not prove the
  original album.
- **Bounded search and enrichment.** It records bounded MusicBrainz indexed-search and
  recording-enrichment attempts against the current fingerprint and run, examines up to 25
  deduplicated recording candidates, enriches at most eight ranked recordings per track, and stops
  enrichment only once both identity and non-compilation album context are strong.
- **Scoring.** It scores text plus local and reference duration and known recording variants.
  Title conflicts are rejected. A materially different duration receives a strong rank penalty,
  and a same-title, same-duration search hit cannot substitute another performer named by an
  explicit filename.
- **Original-album catalogs.** It performs structured Wikidata and Apple track-catalog
  original-album lookups. Only matching performer and source-album relationships are accepted. A
  matching MusicBrainz release-group id provides independent cross-catalogue corroboration and
  promotes the original-album candidate over sparse or compilation-only recording links.
  Independent catalogs start concurrently and merge in deterministic configured order; once an
  exact dated non-compilation catalog match agrees with the current artist and title cue, later
  relaxed cues are skipped.
- **Cross-artist hits.** If structured research independently resolves the filename artist and
  title to an original album, a conservative filename-backed candidate wins; otherwise the
  cross-artist hit is discarded and the track stays unresolved. A generic project or self-titled
  exception requires the resolved performer to contain the title plus independent structured
  original-album, strong provider and strong duration evidence; normalized aliases still classify
  as agreement.
- **Compilations.** Deep Research never promotes a compilation fallback as an original album. When
  every enriched recording lacks a primary artist album and structured web research completes
  without a match, the track stays unresolved, so Review cannot accidentally approve a collection
  title as album truth.
- **Filename fallback.** Only after bounded recording search, enrichment and structured album
  research are exhausted, and no retryable provider failure remains, can an explicit artist-title
  filename produce one conservative fallback dossier. Agreement with an indexed reference duration
  can raise its confidence only into the manual-review band. The candidate provider, the Inventory
  identification label, the query summary and the Evidence all preserve whether the identity is
  filename-only or filename-plus-duration; provider-sourced album credits remain distinct.
- **Artist identity.** Each opened recording dossier is stored exactly as MusicBrainz returned it,
  but release-policy decisions treat a release credited under another name of the recording's
  single MusicBrainz artist (the dossier identity plus that artist's entries in the normalized
  alias graph) as the artist's own release. Identity comparison folds Latin accents, filename cues
  drop a trailing duplicate-copy marker, and credit parsing treats look-alike punctuation (U+2024
  after `Feat`, U+2044 and U+2215 between joint credits) like its ASCII form.
- **Watchdogs.** Each track has a 180-second active-research budget and a 45-second no-progress
  watchdog; time queued for a shared provider slot or an outage wait is excluded from both, and a
  wall-clock ceiling of three budgets (540 seconds by default) still ends every track. Expiration
  persists a retryable terminal state and keeps earlier evidence.
- **Reuse.** Every query and result remains persisted evidence. The service then reuses the
  candidate dossier, release-policy, Review, History, cancellation and ETA paths.
- **Resolver id.** Every run records the resolver id it was produced under, so later rule changes
  re-research only the tracks they could change. The ids and their rules are in the developer
  guide's [Research and resolver versions](developer-guide.md#research-and-resolver-versions)
  table.

### Review

- **Desktop selection.** The newest selection supplies the proposal and its explanation. The
  collapsed Why pane updates the confidence in the heading and keeps the current explanation
  ready to copy. It fills the meters and verdict and builds the detail widgets when you
  expand it. Comparison labels update
  their styles when their changed, kept or approved state changes.
  The select-all checkbox keeps native focus and selection and lets Qt combine the queued paints.
  At native scale, selected text cells reuse Qt's column geometry within a viewport paint.
  Matching selected badges and confidence meters share their rendering within that paint.
- **Queues and dossiers.** Review repositories expose bounded queues, rank-ordered current-run
  alternatives, separate recording and release confidence, and detailed dossiers. Approved queue
  rows are projected through their latest immutable effective values, including an explicit
  `no_changes` state when every changed field was kept current.
- **One rule for every interface.** The desktop records that decision when the final changed field
  is kept; MCP, API and CLI clients record the same effective values through `review.approve`, so
  no interface reinterprets transient widget state. Single-row approval may select an explicit
  current alternative; multi-row approval stays top-ranked per file. Approve and reject persist
  user decisions while the current source tags stay unchanged.
- **Reviewer-supplied values.** When research never offers the right release,
  `review.approve_values` (desktop **Approve Values…**) records reviewer-supplied values with a
  required evidence note as a `manual-values` candidate of the current identification run, plus an
  ordinary manual approval of it. The note is that candidate's evidence (approved decision rows
  carry no reason), and History projects it back as the decision's reason. It needs no table of
  its own.
- **Approval is not execution authority.** Separately confirmed single-row Apply can execute the
  exact managed-tag and path preview or the selected artwork through the transaction layer.
  Bulk Apply binds the ordered selection and each transaction to one confirmation. For larger
  selections, `automation/review_runs.py` groups albums, checks shared destinations and retains
  one parent cursor in `app_settings` with a checked document for each part. Each part still
  requires fresh execution snapshots. Its journal ID is saved before it starts. Only verified
  writes enter `bulk_write_runs` for Activity and reverse-order Undo. Compensation restores
  the Review checkpoint bound to that part's intent. Continue renews consumed decisions and
  checks the planned effects again before writing.
- **Repeatable approval.** Migration `0038_repeatable_review_approval` lets desktop **Approve**,
  **Apply** and **Approve & Apply**, or remote `review.approve`, bind a fresh decision to the
  current selected candidate when new research or artwork arrives or an older transaction remains
  ambiguous. Desktop Apply creates this execution-time decision before its preview unless the
  current approval is the track's newest decision, no execution snapshot was ever bound to it and
  its values are exactly the ones a renewal would record (`renew_approved_candidates(...,
  reuse_unused=True)`), so Approve then Apply records one decision; remote interfaces keep their
  explicit approve, preview and confirmed-execute boundary.
- **Execution-time renewal** upgrades legacy approvals by materializing preserved current Album,
  Date and Genre values before manifest construction. Single and bulk desktop Apply use the same
  repository rule; MCP, API and CLI callers obtain it through the repeatable `review.approve`
  before their preview. Snapshot and file-event validators still require exact canonical
  equality.
- **Keep current.** Durable per-field Keep current choices reduce the exact manifest and naming
  preview while preserving approval and transaction authority. They produce a No Changes decision
  only when the naming preview is also unchanged; a remaining target-path change stays actionable
  and needs its own approval.
- **Duration integrity.** The MusicBrainz reference duration is compared with the measured local
  duration during candidate construction. Material short or long differences persist as
  conflicting `duration_integrity` evidence and are projected into the Review queue without
  authorizing removal. The queue derives `duration_local_seconds`, `duration_expected_seconds`,
  `duration_delta_percent`, `duration_kind` and `duration_header_seconds` from that evidence and
  the inventory when a row is read (`review_duration_comparison`); no column stores them.
- **Damaged sources.** `domain/source_damage.py` classifies the stored audio-integrity audit when
  an inventory or queue row is read (`integrity_class`, `damaged_source`, `damage_summary`,
  `damage_findings`). A failed audit with a fail finding other than a repairable truncated final
  frame or an audit-incomplete code is a damaged source. Review lists it in its own Damaged
  Sources section with or without a candidate, the Library filter selects it in SQL with the same
  constants (`damaged_source_expression`), and Approve All, multi-row approvals and Full Auto never
  approve or write it.
- **Artwork cohort.** The shared artwork cohort resolver uses a narrow, bounded database lookup by
  album plus album artist (or artist) instead of materializing the complete inventory, then unions
  normalized matches from current Review proposals, which keeps Approve & Apply responsive on a
  six-figure inventory history.
  - Desktop, API, MCP and CLI artwork plans bind that scope to the exact current Review candidate
    before asynchronous discovery or file work begins.
  - Collection-like candidates, substituted effective album or artist values, and candidates
    without release-level evidence collapse to the primary source only.
  - Album-title-only matching is prohibited, and the cohort stays bounded before transactional
    authorization. A Unicode-normalized fallback keeps identity matching for unusual stored tag
    text that SQLite's fast case-insensitive prefilter cannot represent.
- **Session artwork proposals.** The desktop holds a session-scoped artwork proposal projection:
  approving one validated cover offers the same discovery and payload to exact cohort siblings
  with a candidate-specific provenance context. This avoids another provider search without
  creating artwork authority for a sibling until that sibling is approved. The embed transaction
  resolves and revalidates the candidate-bound durable cohort again, so a queue refresh cannot
  replace its album identity with another row's current selection.
- **Paging.** The Library model is a SQL-sorted table model that fetches bounded 500-row pages
  on demand; an explicit Select All materializes the remaining filtered pages before it selects.
  Review reads its complete ordered queue in one query (`list_full_queue`), so neither workspace
  truncates at a page size. Review decision writes keep bounded transactions by committing
  selected decisions in 500-record chunks.

## Transaction execution and recovery

### Write protocol

Every media write goes through a transaction service. Each needs current Review context or a bound
preview, exact source identity, explicit confirmation, durable intent, a verified backup and
staging copy, no-replacement promotion, append-only events, projection, and an independently
validated Undo.

1. `MutationManifest` binds the source identity, managed values, the exact source, target, backup
   and staging paths, and the selected durable approved decision.
2. `MutationAuthorization` binds Apply, and any separate source-removal decision, to that manifest
   id.
3. The executor records intent first, revalidates identity, verifies backup and staging, and
   publishes without replacement.
4. Filesystem completion is followed by an atomic inventory and Review projection checkpoint
   before the final commit.

- **Retries.** A fully compensated retry may meet the deterministic backup slot of its prior
  attempt. The executor reuses it only when it is the sole entry and its size and SHA-256 exactly
  match the reviewed source; ambiguous or mismatched recovery contents stay blocked.
- **Idempotent replay.** Replaying an approval whose filesystem write already committed returns the
  verified durable receipt, so desktop, CLI, API or MCP callers can finish projection without
  writing the file again.
- **Fresh approval.** A changed target, backup, candidate, destination or managed-value set needs
  a fresh approval.
- **Serial promotion.** Desktop immediate single-file Apply can queue more exact Review targets
  while a write is active. The UI snapshots path and candidate authority, returns control at once,
  and drains one writer at a time through `AutomationService`; the visible Review selection is not
  repurposed by the worker. Provider, preview and read-only preflight lanes stay bounded and
  parallel, but file promotion stays serial to keep rollback ordering deterministic and avoid SMB
  contention.

### Container and format guards

Before managed tags or artwork can be staged, the format dispatcher applies an independent
container guard. Extensions and earlier fingerprints are not mutation authority.

- **MP3** requires an actual MPEG Layer III frame after the raw ID3 boundary, before and after
  staging. This prevents a playable AAC/ADTS stream mislabeled with an `.mp3` extension from being
  damaged by an ID3 write.
- **M4A/audio-MP4** requires AAC or ALAC plus a bounded ISO-BMFF `mdat`. Every `mdat` payload is
  SHA-256 hashed before and after the tag or artwork write and must stay byte for byte exact, so
  a metadata edit can never silently transcode audio.
- **The format registry** (`audio/formats.py`) gives FLAC, Ogg Vorbis, APE, MP2 and WMA backends
  the same contract: a container check before staging, managed values read back, and an audio
  digest that must be equal before and after the write (FLAC frames and STREAMINFO, Ogg packets
  and granules with page CRCs, APE frame data, WMA Data Object and stream properties, MPEG
  frames).

### File Apply event graph

A file Apply or Undo is a sequence of append-only events. The legal transitions come from
`db/file_transaction_repository._ALLOWED`; the triggers of the file-transaction migrations enforce
the same graph against raw SQL.

```mermaid
stateDiagram-v2
  [*] --> INTENT_RECORDED
  INTENT_RECORDED --> PREPARED: backup and staged copy verified
  INTENT_RECORDED --> ABORTED
  INTENT_RECORDED --> ROLLED_BACK
  PREPARED --> PROMOTION_INTENT
  PREPARED --> ABORTED
  PROMOTION_INTENT --> FILESYSTEM_COMMITTED: promoted in place
  PROMOTION_INTENT --> TARGET_PROMOTED: published at a new path
  PROMOTION_INTENT --> ROLLED_BACK
  TARGET_PROMOTED --> SOURCE_REMOVAL_INTENT
  TARGET_PROMOTED --> ROLLED_BACK
  SOURCE_REMOVAL_INTENT --> FILESYSTEM_COMMITTED
  SOURCE_REMOVAL_INTENT --> ROLLED_BACK
  FILESYSTEM_COMMITTED --> PROJECTION_INTENT
  PROJECTION_INTENT --> PROJECTION_UPDATED
  PROJECTION_UPDATED --> COMMITTED
  RECOVERY_INTENT --> FILESYSTEM_COMMITTED: roll forward
  RECOVERY_INTENT --> RECOVERED_NOT_PROMOTED
  RECOVERY_INTENT --> RECOVERY_REQUIRED
  RECOVERY_REQUIRED --> RECOVERY_INTENT: explicit re-evaluation
  COMMITTED --> [*]
  ABORTED --> [*]
  ROLLED_BACK --> [*]
  RECOVERED_NOT_PROMOTED --> [*]
```

- Every state from `INTENT_RECORDED` to `SOURCE_REMOVAL_INTENT` may also move to `RECOVERY_INTENT`
  or `RECOVERY_REQUIRED`. `FILESYSTEM_COMMITTED`, `PROJECTION_INTENT` and `PROJECTION_UPDATED` may
  move only to `RECOVERY_REQUIRED`: once bytes are durable, nothing may restore them silently.
- An Apply has no parent operation. An Undo requires a parent Apply whose latest event is
  `COMMITTED` or `RECOVERED_COMMITTED`, and its target, staging and after identity derive from that
  parent. An Undo whose latest event is `ABORTED`, `ROLLED_BACK` or `RECOVERED_NOT_PROMOTED` never
  consumed its Apply.
- The transaction kind and parent cannot change between events of one operation.

<details>
<summary><strong>Every legal file transition (<code>_ALLOWED</code>)</strong></summary>

| From | To |
|---|---|
| (start) | `INTENT_RECORDED` |
| `INTENT_RECORDED` | `PREPARED`, `ABORTED`, `ROLLED_BACK`, `RECOVERY_INTENT`, `RECOVERY_REQUIRED` |
| `PREPARED` | `PROMOTION_INTENT`, `ABORTED`, `RECOVERY_INTENT`, `RECOVERY_REQUIRED` |
| `PROMOTION_INTENT` | `FILESYSTEM_COMMITTED`, `TARGET_PROMOTED`, `ROLLED_BACK`, `RECOVERY_INTENT`, `RECOVERY_REQUIRED` |
| `TARGET_PROMOTED` | `SOURCE_REMOVAL_INTENT`, `ROLLED_BACK`, `RECOVERY_INTENT`, `RECOVERY_REQUIRED` |
| `SOURCE_REMOVAL_INTENT` | `FILESYSTEM_COMMITTED`, `ROLLED_BACK`, `RECOVERY_INTENT`, `RECOVERY_REQUIRED` |
| `FILESYSTEM_COMMITTED` | `PROJECTION_INTENT`, `RECOVERY_REQUIRED` |
| `PROJECTION_INTENT` | `PROJECTION_UPDATED`, `RECOVERY_REQUIRED` |
| `PROJECTION_UPDATED` | `COMMITTED`, `RECOVERY_REQUIRED` |
| `RECOVERY_INTENT` | `FILESYSTEM_COMMITTED`, `RECOVERED_NOT_PROMOTED`, `RECOVERY_REQUIRED` |
| `RECOVERY_REQUIRED` | `RECOVERY_INTENT` |

The artwork stream (`db/artwork_transaction_repository._LEGAL_NEXT`) follows the same pattern with
its own states: `CLEANUP_INTENT`, `ROLLBACK_INTENT` and `RECOVERY_CLEANUP_INTENT`, and a single
re-check transition from `RECOVERY_REQUIRED` to `RECOVERY_CLEANUP_INTENT`.

</details>

### Backup strategies

`backup_strategy` decides what happens to the verified pre-write copy. Desktop, CLI, HTTP API and
MCP call the same policy boundary.

| Strategy | Behavior | Undo |
|---|---|---|
| `full_file` (default) | Keeps the verified pre-write file. | Supported. |
| `database_history` | Uses the same backup-first and staged-promotion protocol, then releases only the exact transaction backup after both the filesystem commit and the inventory projection succeed. The event journal keeps immutable identities and before/after metadata. | Intentionally not file-undoable. |

- `release_committed_backup` refuses paths outside the configured root and indirect paths, and
  removes only an exact regular file plus empty transaction-owned directories.
- A write that changes only frames (a tranche `frames_only` row, or Full Auto on a frames-only
  approval) keeps its verified backup whatever `backup_strategy` says while `frames_only_backup` is
  `retain` (default), so `review.undo` can restore it.

### Startup recovery and roll-forward

- **One sequence for every writer.** At startup and after taking over writing, the desktop
  runs the same `application.transaction_recovery.recover_media_transactions` function as the
  API and MCP servers. Add media recovery steps there, in execution order, with a progress
  checkpoint before each one. The desktop checks for Cancel at each checkpoint and reports
  any file changes it could not close. A read-only desktop leaves recovery to the writer.
- **Classification.** Startup recovery classifies incomplete intent, promotion and source-removal
  states from durable facts. Only byte identities the transaction owns may be restored or removed;
  ambiguous state becomes `RECOVERY_REQUIRED`.
- **Undo** reconstructs committed receipts, verifies the current promoted identity, and uses an
  operation-specific safety copy to compensate for errors after restoration begins.
- **File roll-forward.** An Apply is rolled forward from bytes alone: after an access failure that
  follows an in-place promotion (in the executor), and for a recovery-required head at startup or
  through History reconciliation (`file_recovery.roll_forward_file_apply`). A destination that
  holds exactly the recorded after bytes, with the backup holding exactly the before bytes, is
  recorded `RECOVERY_INTENT` then `FILESYSTEM_COMMITTED` and projected, through the transition
  migration `0037_recheck_file_recovery` permits. The operation's hidden rollback copy is removed
  through the verified handle only while it holds exactly the backed-up bytes.
- **Re-evaluation.** That re-check starts from the last operative checkpoint and tolerates
  timestamp-only normalization only when path, size and SHA-256 still match; ambiguous content
  never becomes retryable.
- **Cover roll-forward.** A recovery-required cover Apply whose last checkpoint is
  `PROMOTION_INTENT` rolls forward the same way at startup or through History reconciliation
  (`artwork_recovery.roll_forward_artwork_apply`): the file holding exactly the after bytes and the
  backup exactly the before bytes, it is recorded `RECOVERY_CLEANUP_INTENT` then
  `FILESYSTEM_COMMITTED` and projected. Migration `0057_artwork_recovery_roll_forward` adds that one
  transition, never after a superseded resolution and never for an Undo.
- **Byte identity.** Cover writes, artwork recovery and artwork projection compare files by size
  and SHA-256, as file writes and Undo do, because an SMB rename can change the file id and time of
  exactly the staged bytes.
- **Interrupted before promotion.** An Apply records `PREPARED` only after its staged copy is
  complete and verified, and `PROMOTION_INTENT` before it renames anything. When recovery proves
  that an Apply stopped at its intent never published anything (the source holds exactly the
  recorded bytes, the backup the source's bytes or nothing, the target does not exist) and the
  staged copy is provably the operation's own, the copy is moved to
  `<backup root>/interrupted-stage/<operation id>/`, verified by SHA-256 and described by a
  `receipt.json`, instead of blocking the record. Cover, Undo and partial-backup copies use the
  same folder, and so does the unfinished new file of a format conversion that was interrupted
  (0.9.10). Recovery never deletes them, and Clear all backups and backup retention never
  select it; `maintenance.interrupted_stage.preview` / `.clear` (0.8.37) clear them on request
  after a preview, keeping a copy whose operation still needs recovery.

> [!WARNING]
> `RECOVERY_REQUIRED` means the bytes could not be proven. Preserve the database, source, target,
> staging and backup bytes, and read `history.recovery_attention` before you retry, rename or
> delete anything.

### Recovery attention

After recovery attempts finish, `RecoveryAttentionService` queries the latest head of every file,
artwork and batch transaction, rather than summing recovery-service counters or truncating to a
recent event page. Desktop History, startup messaging, CLI, HTTP API and MCP all consume this same
read-only report (`history.recovery_attention`). Nonterminal projection checkpoints stay distinct
from explicit `RECOVERY_REQUIRED` failures, so the operator can see whether bytes may already be
durable without History retrying the transaction.

### Artwork, bulk and filename-rename paths

- **Artwork** uses a separate event stream and an APIC-specific executor whose provenance includes
  the provider, the expected and authorized final URLs, and the digest of the exact embedded
  bytes. One source descriptor supplies both the artwork backup and the staging copy, with handle
  and path identity rechecked before promotion. Artwork projection explicitly invalidates the
  current fingerprint, provider, identification and Review state even when a replacement preserves
  size and modification time.
- **Bulk Apply.** The batch coordinator preassigns every member operation identity before the
  first write. After per-file recovery and projection, startup reconciliation either commits a
  fully completed batch, restores the committed prefix in reverse order, or resumes an explicitly
  authorized partial Bulk Undo. Ambiguity is recorded as `RECOVERY_REQUIRED`; batch and member
  histories stay append-only.
- **Filename-only rename.** `FilenameRenameService` is deliberately separate from metadata Apply.
  It renders current inventory tags through the saved naming template, binds exact source
  identities and destinations to a preview id, creates verified backups, moves paths without
  rewriting bytes, preserves the fingerprint, integrity and identification projections, and
  appends immutable Apply and Undo filename events. Occupied destinations and stale previews are
  refused.
- **Placement rule.** The shared naming domain places a one-component rendered filename under the
  source's current relative parent; a multi-component rendered path stays rooted at the selected
  library root. Metadata Apply and filename-only Rename consume the same rule before they build
  their exact manifests.
- **Rename scope.** The desktop adapter resolves Rename scope from checked Apply proposal rows
  first and from checked Library rows only as a fallback. The shared automation service and the
  MCP, HTTP and CLI adapters always receive explicit path arrays, so no remote or terminal request
  depends on hidden UI-selection state.
- **Conversions and repairs** (lossless conversions, MP2-in-MP3 conversions, truncated-frame and
  RIFF-wrapped repairs and others) follow the same preview, journal, verified-copy and Undo
  pattern with their own journals; the developer guide explains [how to add
  one](developer-guide.md#add-a-journaled-repair-or-conversion).

### Recoverable removal

- `DuplicateRecycleService` independently revalidates one current group member before an OS
  Recycle Bin request, and invalidates its current projection only after the source path
  disappears.
- `DuplicateRecoveryEventStore` records append-only Started, Completed, Failed, Cancelled and
  Blocked activity for local removal, managed network recovery and managed restore. The global
  activity drawer reduces each operation to its latest durable state while the complete event
  stream stays in SQLite.
- `DuplicateAnalysisService` derives an explainable 100-point advisory keep assessment from
  bounded persisted technical and metadata facts. It identifies ties rather than choosing by path,
  and its immutable result type fixes removal authority to false.

## Automation service

### One contract for every transport

`AutomationService` (`automation/service.py`) is the one service behind the desktop, the CLI, the
HTTP API and the MCP server.

- **Catalog.** `_CAPABILITIES` lists every operation (289) with its group, summary, effect flags
  (`mutates_media`, `mutates_database`, `uses_network`, `controls_server`, `changes_system`) and
  confirmation kind.
  `system.capabilities` returns the catalog, the desktop-only interactions and the operations that
  are reachable only through the generic interfaces, with the reason for each.
- **Dispatch.** `AutomationService.invoke(operation, arguments)` maps each operation name to its
  handler; an unknown name is refused. Operation runs pass their controls so handlers that report
  progress or stop between items can use them.
- **Transports.** The HTTP API (`beatneat automation api`) is bound to loopback with bearer
  authentication; a playback-scope token may call only playback, Plex track links, status and
  readiness. The MCP server (`beatneat automation mcp`) exposes typed tools plus a generic
  `operation_call`. `beatneat automation call` reaches every operation from a terminal.

Writes come in pairs: a read-only preview binds the exact sources, settings and effects into a
confirmation id, and the execute requires that id and revalidates everything before its first
write.

| Confirmation kind | Bound by |
|---|---|
| `manifest_id` | The exact single-file metadata manifest (`review.apply.execute`). |
| `bulk_plan_id` | The bounded Bulk Apply plan (`review.apply.bulk_execute`). |
| `artwork_plan_id` | The artwork plan bound to the current Review candidate and cohort (`artwork.embed.execute`, `artwork.cover_only.execute`). |
| `preview_id` | A preview of the operation's sources and effects (most write families). |
| `operation_id` | A committed operation, for its Undo or restore. |
| `none` | Operations that need no confirmation. |

### Admission: write gate and lanes

Every operation a transport runs (an HTTP request, an MCP tool call, a terminal `automation call`)
is registered in the activity registry (`automation/activity.py`) when it starts and removed when
it ends. The registry has its own lock, held only for a dictionary update or copy, and never
touches the database or a file, so `system.activity` answers at once even while a Full Auto batch
holds the writer.

```mermaid
flowchart TD
  call["Transport call<br/>HTTP, MCP or CLI"] --> auth{"Token scope<br/>allows it?"}
  auth -- "no" --> r401["Refused: 401 or 403"]
  auth -- "yes" --> gate{"Write operation and<br/>process read-only,<br/>recovering or draining?"}
  gate -- "yes" --> r503["Refused: 503 with<br/>Retry-After and code"]
  gate -- "no" --> lane{"Lane conflict on<br/>a named file?"}
  lane -- "synchronous call" --> r409
  r409["Refused: 409 lane_conflict<br/>or lane_busy, or the held<br/>files are skipped"]
  lane -- "operation run" --> queued["Run waits queued"]
  lane -- "no conflict" --> run["Handler runs"]
  queued --> run
```

| Lane | Members | Rule |
|---|---|---|
| `research` | `library.process`, `library.deep_research`, `library.identify`, `library.fingerprint`, `library.provider_retries.run_due`, `library.audio_quality.analyze` | They read files and write evidence, never media. |
| `write` | Every catalog operation whose effect writes media. | Two writes are kept apart by exact source identity. |
| none | Reads, reviews, settings, and the calls that start a run. | Never held back. |

- With `research_lane_concurrent` on (default), a research operation and a write run at the same
  time when their scopes are disjoint: the exact paths each names, or the folders it covers. An
  operation whose files cannot be told from its arguments (an Undo by operation id, an album-cohort
  cover, `duplicates.auto_deduplicate`) overlaps everything. With the setting off, the two lanes
  take turns.
- `library.audio_quality.analyze` only reads files into its own cache, keyed by size and
  modification time, so with the setting on it runs beside every write whatever files the write
  names.
- With `research_lane_conflict` at `skip_conflicting` (default), a `library.process`,
  `library.deep_research`, `library.identify` or `library.fingerprint` call from a transport that
  names files a running write holds researches the others and reports the held ones
  (`skipped_lane_conflict`); with `refuse`, it is refused with HTTP 409 `lane_conflict`.
- The admission runs under the registry's lock together with the write gate, so a research call
  and a write cannot both be admitted on one path, and a drain that counts no write in flight
  cannot miss one that was just admitted.

### Operation runs

A run (`automation/runs.py`) is the durable asynchronous form of any catalog operation.
Synchronous calls are unchanged.

- `operations.runs.submit` admits the operation as the synchronous call would be admitted (the
  write gate refuses it with 503 and stores nothing), stores the run (migration
  `0067_operation_runs`), and returns its `run_id` at once. A run whose lane is busy waits
  `queued` instead of being refused.
- `operations.runs.get` returns the status, progress, every item with its state, stage and outcome
  (for Full Auto the per-track receipt), and the operation's own result or error. The run, its
  items and its result are in the database, so they survive the client and the server.
- `operations.runs.cancel` and `operations.runs.pause` stop a run at its next safe boundary
  (between tracks for Full Auto, `library.process`, `library.deep_research`, `library.identify`
  and `plex.sync.execute`; between groups for `duplicates.auto_deduplicate.execute`). Other
  operations can only be stopped before they start. `operations.runs.resume` continues a paused
  run with the items it has not finished, or an interrupted one as a new run; operations that bind
  their preview (Full Auto, Plex sync) need the new `confirmation_id` of the remaining paths.
- A server that takes the writer lease marks every run another process left `queued` or `running`
  as `interrupted`. A finished run never changes, so an interrupted run is never reported as a
  success later.
- An operation can pause its own run when its storage stops answering (`source_unreachable`), when
  a tranche gate fails, for a pilot review or when Plex is unreachable. A background server resumes
  storage-paused runs once every volume answers again and the server accepts writes, when
  `operation_runs_resume_after_outage` is `automatic` (default).
- Progress and items are written by one flusher thread in short transactions (at most twice a
  second), never from the operation's own threads. In an `automation call` without a server, a submitted
  run runs to its end before the call returns.

| Limit | Value |
|---|---|
| Items per `operations.runs.get` page | 100 by default, at most 1,000 |
| `wait_seconds` of a get | At most 300 |
| Storage-outage check of paused runs | Every 30 seconds |
| Kept results | `operation_run_retention_days` (default 30) after they finished |

The CLI follows runs with `beatneat automation runs`.

### Drain and restart

`system.drain` (`WriterReadiness.request_drain`) stops accepting new write operations at once, waits
until no write operation is in flight (each finishes at its own boundary and returns its results to
its client) and then, with `exit_when_drained`, ends the process gracefully and releases the lease.
`system.drain.cancel` accepts writes again if the process has not exited. Reads, status and
playback are never refused.

- A run's operation counts like a synchronous write. With `stop_runs`, each run stops at its next
  safe boundary as `paused` (`stop_reason` `drain`), and a paused run never holds a drain up.
- With `operation_runs_resume_after_restart` at `automatic` (default), the restarted server resumes
  the runs a drain paused, once its startup recovery has finished and it accepts writes. Only a run
  whose resume needs no new preview is resumed; an operator's pause, an interrupted run and a run
  that binds its preview stay for the operator. A resume claims the run in the database, so a run
  is resumed once even when an operator's resume races the automatic one.

The developer reference covers the catalog, the transports, tokens and connection files in
[Automation service and transports](developer-reference/automation-service.md) and
[Full Auto, tranches, batches and operation
runs](developer-reference/full-auto-and-runs.md).

## Plex synchronization

`AutomationService` owns one transport-neutral Plex contract used by the desktop, CLI, HTTP API and
MCP.

1. **Preview.** Track and saved-folder previews bind exact inventory identities, path mappings,
   comparisons, shallow scan roots and proposed field effects to one confirmation digest. Folder
   enumeration reads every 1,000-row SQLite page independently of the visible list.
2. **Scan.** Execution submits at most one scan for each shallow saved root, then runs up to eight
   independent path-stable item updates while Plex scans asynchronously.
3. **Wait.** The client polls the official library `refreshing` field with cooperative
   cancellation and a five-minute safety timeout. A wait that follows Plex's activities ends once
   Plex reports no scan of the library (`plex_scan_end_on_activity`), and a batch writer's wait for
   renamed files continues past the five-minute bound while Plex is visibly indexing them
   (`plex_scan_progress_wait_seconds`, up to `plex_scan_wait_max_seconds`).
4. **Re-compare.** Once settled, the service resolves renamed and newly indexed paths and
   re-compares the complete selection.
5. **Update.** Exact Title, track Artist (Plex's item-level `originalTitle`), Album Artist, Album
   and Date changes use Plex's item-scoped management endpoint and lock the changed scalar fields;
   Album Artist and Album are sent together, as Plex requires for reparenting a track. This direct
   path neither reads nor changes **Prefer local metadata**.
6. **Verify.** After publication polling, a bounded parallel lane retries only the still-different
   metadata rows once, then merges their exact verification into the full ordered scope. Artwork
   uploads stay separately deduplicated by the current album parent.

| Limit | Value |
|---|---|
| Saved roots per folder job | 1-100 |
| Folder enumeration page | 1,000 rows |
| Tracks per folder job | All current tracks under the selected roots |
| Parallel item updates | 8 |
| One accepted scan's wait | 5 minutes, extended only while Plex visibly indexes |
| Headless progress trace | 10,000 events, plus the complete event count |

- **Progress.** The tracker emits ordered stage, message, completed and total, elapsed time,
  rolling recent-request rate and ETA events. The desktop streams every event through the global
  Activity strip; synchronous headless adapters return the bounded trace.
- **History.** Each confirmed run records one Started and one terminal workflow event
  (`plex_sync`, migration `0039_plex_workflow_history`).
- **Ordering.** In automatic mode, multi-file Apply results are coalesced and Plex work runs only
  after the media transaction commits, so a Plex failure can never invalidate or roll back a
  successful file write.
- **Artist cohorts.** Runtime Plex comparison keeps a service-lifetime, normalized artist-cohort
  cache built from the provider alias graph and reports privacy-safe hit and miss counts in the
  comparison result.

The Plex checks, regrouping and repair journals are described in the developer reference's
[Plex](developer-reference/plex.md) section.

## Configuration and secret handling

- **Bootstrap settings.** `AppSettings` is frozen and strict. It loads the documented
  `BEATNEAT_` bootstrap variables and a local `.env`, and models raw secret fields with
  `SecretStr`. `.env` is ignored by Git but is still plaintext local storage.
- **User settings.** Operational `UserSettings` are stored in SQLite and use opaque credential
  references (`keyring:`); the secrets themselves live in the OS credential store.
- **No secrets at rest elsewhere.** Credential values must never enter source, tests, logs, docs,
  cache payloads, provider-result payloads or SQLite operational settings. Structlog recursively
  redacts sensitive keys, and normalized provider-result persistence rejects credential-like keys
  recursively.
- **Provider outage state** uses the same non-secret cache boundary for only a normalized provider
  key, an open or closed marker and its expiry. It survives process restarts but cannot keep
  provider queries, responses, media paths or credentials; a cache failure degrades to the
  process-local breaker. The shared breaker opens after `breaker_failure_threshold` (default 2)
  consecutive retryable failures, for a 45-second cooldown that doubles on each reopening up to
  `breaker_max_cooldown_seconds` (default 300).
- **Settings profiles.** `SettingsProfileService` exports a closed, versioned allowlist atomically
  and validates imports before the UI presents a change preview. Machine paths and credential
  references are structurally excluded, and they are merged from the current local settings only
  after confirmation.

### Recovery capacity and retention settings

| Setting | Default | Effect |
|---|---|---|
| `recovery_limit_mode` | `both` | Which guard applies: `file_count`, `disk_space`, `both` or `disabled`. |
| `recovery_max_file_count` | 3,000 files | The file-count guard. |
| `recovery_max_bytes` | 5 GiB | The disk-space guard. |
| `recovery_min_free_percent` | 5 % | A separate low-free-space warning. |
| `backup_retention_days` | 30 days | Drives only an explicit retention dry run. |

- Desktop, API, CLI and MCP previews report projected usage and the disk-free percentage, and
  execution rechecks the current recovery tree before it creates a backup.
- Backup pruning is never automatic. The retention service protects recovery and Undo evidence
  and requires a second confirmation. Retention and full-clear previews query only the latest
  append-only event per operation, and apply their safety bound to unique operations rather than
  to the total number of historical event rows.

## Providers and network policy

### HTTP transport

`JsonHttpClient` separates request policy from provider parsing. It owns deterministic rate
limiting, retry delays and retryable or terminal error classification. Gateways receive their
cache and clock by injection, so tests run offline.

The urllib transport (`providers/http.py`, `UrllibTransport`) enforces the network policy for
every request:

- **DNS classification and address pinning.** It resolves the host (at most eight addresses),
  classifies each DNS answer, rejects any non-public result, and dials only the validated numeric
  addresses.
- **TLS.** It keeps the original hostname for TLS/SNI and certificate verification.
- **No ambient proxies.** It ignores proxy settings, so nothing re-resolves the host.
- **Redirects.** URL policy is validated for the initial, every redirect and the final
  destination; redirects follow a narrow per-provider host and path rule (at most two by default,
  never more than five), and a transport without a redirect policy refuses them.
- **Bounds.** URLs are at most 2,048 characters, request bodies at most 1,000,000 bytes, request
  headers at most 64 and 32,768 bytes, and responses are read through per-request streaming byte
  ceilings with strict JSON and image decoding. Every connection needs a finite timeout.
- **Cancellation.** Cancellation keeps ownership of the bounded DNS, connection-open and
  response-read helpers until they complete; late responses are closed and discarded rather than
  abandoned.
- **Self-hosted mirror.** Requests to exactly the configured MusicBrainz mirror origin
  (`musicbrainz_mirror_url`) may resolve to private or loopback addresses, and use plain HTTP only
  for a loopback host. Their addresses are still resolved, bounded and pinned per request, HTTPS
  still verifies the certificate, proxies are still ignored, redirects are refused, and the final
  URL must equal the request's.

> [!NOTE]
> The provider transport is HTTPS-only and fail-closed. A provider may propose evidence; it never
> writes media or bypasses Review. Terms, quotas and consent are described in
> [`providers.md`](providers.md) and [`privacy.md`](privacy.md).

### Metadata gateways

- **AcoustID** posts the fingerprint, duration, application API key and user API key for a new lookup,
  explicitly requests recording links, and caches only normalized allowlisted match fields. Responses with
  more than 256 results, or more than 256 recording links in any result, are rejected before
  normalization or caching.
- **MusicBrainz** read requests use a responsible `User-Agent`, validate MBIDs, cache only
  reconstructed normalized recording and release fields, and return chronology without conflating
  recording identity, release group, exact edition, reissue, compilation or preferred edition.
  Responses with more than 256 release contexts are rejected before caching.
- **Recording dossiers.** A dossier holds the recording's complete release chronology.
  - One lookup (`inc=artists+artist-credits+releases+release-groups+genres`) usually supplies it:
    MusicBrainz embeds at most 25 linked releases, so fewer than 25, each carrying its own artist
    credit and release group, is the whole list (`_complete_embedded_releases`).
  - Only a recording on 25 or more releases, or a lookup whose releases lack their credit or group,
    is followed by the paged `release?recording=…` browse.
  - An HTTP 400 for that include switches the gateway to a lookup without release credits plus the
    browse.
  - Both paths produce the same normalized `recording:normalized-v7` cache payload. That contract
    holds the complete chronology, the validated release-group primary type for release policy,
    the release-level artist credit (so incomplete Various Artists release groups are still
    rejected), and stable artist ids with provider-backed display aliases. Older normalized
    generations are not read.

### Artwork gateways

- **Discovery** merges source-fair, bounded Cover Art Archive, Apple, and credential-free, strictly
  matched Deezer catalog candidates. An exact MusicBrainz-linked Discogs release adapter is asked
  as a fallback when fewer than three of the act's covers were found, and always with
  `artwork_include_linked_discogs`. The linked adapter never performs a keyword search and pairs
  Discogs metadata with a dedicated `i.discogs.com` image policy. Local folders, Plex and
  reviewer-supplied covers have their own rules (see [Artwork](developer-reference/artwork.md)).
- **Stale callbacks.** Candidate identity and Review context flow through the thumbnail and
  full-image workers, so stale callbacks cannot alter a later selection.
- **Deadlines.** Parallel provider and preview pools poll the shared deadline and cancellation
  token; pending futures are cancelled, and an uncooperative in-flight request is detached rather
  than holding the Review selection worker open. Network transports keep their own finite timeout,
  and detached late results have no route back into Review state.
- **Apple catalog matching** treats a primary artist followed by explicit featured or
  collaborating credits as the same release act, normalizes `+`, `&` and `and`, and ignores an
  optional leading `The` in exact album identity. Its album-only widening rejects unrelated
  artists for generic one-word album titles.
- **Negative cache.** Empty provider results have a short negative-cache lifetime, so later catalog
  additions appear without discarding the longer cache benefit for validated artwork.

## Update checks

The update checker (`application/update_check.py`) uses the same bounded, public-address-pinned
HTTP transport. It is read-only: nothing is ever downloaded or installed, and no library data is
sent.

- **What it accepts.** The checker and guided installer share the BeatNeat repository ID
  (`1498719732`) and URL checks in `github_release.py`. Only ASCII capitalization of the
  [GitHub owner and repository](https://docs.github.com/en/rest/releases/releases) can vary.
  The scheme, host, remaining path, tag and file name must match exactly. For an installer
  or source archive, both require a final immutable release, a stable version and a build
  attestation from that repository for the file's SHA-256 digest. Scheduled results use
  consistent link spelling so the reader can check them again before opening a release page.
- **Guided setup.** Release metadata and attestation requests refuse redirects. For the
  verified source archive alone, setup allows one absolute HTTPS redirect from the exact
  GitHub download path to `release-assets.githubusercontent.com`. It checks the raw
  destination before joining URLs, pins public addresses at each hop and sends no
  credentials to either download host. It keeps the original URL in the install record.
  The response must be a complete download within 200 MiB and 15 minutes. Setup compares
  its SHA-256 with the attested digest before writing or opening the archive.
- **Channels** (`update_check_releases`). `prerelease` (default) reads GitHub's release list and
  announces a newer pre-release with its verified release page only; `final` reads the latest
  final release. The installer rule is the same for both.
- **Schedule** (`application/update_schedule.py`). The desktop (a `QTimer` and a `TaskRunner`
  thread in `ui/update_checks.py`) and the automation API server (a daemon thread that never needs
  the writer lease) schedule checks per `update_check_schedule`:

  | `update_check_schedule` | When BeatNeat checks on its own |
  |---|---|
  | `on_request` | Never; only an explicit check, `beatneat update-check` or `system.update_check`. |
  | `startup` | Once at each start of the desktop or the API server. |
  | `daily` (default) | At start when the last completed check is older than 24 hours, then every 24 hours. |
  | `weekly` | The same with seven days. |

  A failed check is retried after a bounded backoff (15 minutes, doubling per consecutive failure,
  at most 6 hours), never before the regular due time. Safe Mode and a draining server start no
  check; the desktop also waits while a job or maintenance action runs.
- **Shared state.** The last attempt, the last completed check and its result, and the consecutive
  failures are kept per channel in `update-check-state.json` in the data folder, written
  atomically. Every process of the user shares it, so a check one process completed is not
  repeated by another, and no database write is needed. Links are re-validated on load; a result
  whose links are not the project's exact release-page and installer forms is dropped.
- **Optional GitHub token.** A token is optional, for example for a higher GitHub API rate limit
  or a private release repository. With `github_credential_ref` (a keyring reference) set, every
  check resolves it through `update_check.resolve_github_token`, the one resolver path of the
  desktop, the server's scheduler, `system.update_check` and `beatneat update-check`, and
  sends it as `Authorization: Bearer` only to `https://api.github.com` URLs. The
  redirect-refusing transport and the client's exact final-URL check keep it from following a
  redirect.
  - A refused token, a rate limit or an unreadable token is an `UpdateCheckError` that names its
    cause. The token never appears in a result, a failure text, the shared state or a log.
  - A recorded result says whether a token was sent (`authenticated`); when a token is added or
    removed, the next scheduled decision checks at once.

## UI and threading

### The main window and its controllers

`ui/main_window.py`'s `MainWindow` builds the workspaces, holds the state several of them share and
runs the window's jobs. Cohesive groups of its slots live in controllers: one `WindowController`
(`ui/window_controller.py`) per group, created by `MainWindow.__init__` before the window builds its
pages, with the window as its parent and held as a window attribute named after its module
(`window.settings_controls`, `window.history_controller`, …). A controller owns the group's slots,
the widgets its builders create and the private state only it writes; it reaches the rest of the
window through `self._window`, typed as `MainWindow` for mypy only, so no controller imports
`main_window` at run time.

Review and Library are pages of their own (`ui/review_page.py`, `ui/library_page.py`) with
controllers for the queue, the selection, the fields, the actions and scanning; what Review has
selected is one shared object (`window.review_selection`, `ui/review_selection_state.py`). Jobs run
on a shared job base (`ui/window_jobs.py`): a `JobController` owns its `WindowJob`s (thread, worker,
cancellation, progress and ETA bookkeeping), and the window asks the controllers instead of scanning
its own attributes: deletion cancels and parks their jobs, `closeEvent` refuses to close while one
runs and `job_thread(key)` answers the shell's activity strip. Only the writer take-over keeps
`*_worker` and `*_cancellation` attributes on the window, which `_release_background_threads` still
finds by name.

Qt deletes the controllers with the window, on the GUI thread; `_shut_down_components` calls each
one's `shutdown` when the window closes or is deleted without a close, and
`_adopt_parentless_objects` parents the parentless widgets they hold. The workers
(`ui/background_workers.py`), Library's table model (`ui/inventory_table_model.py`), small widgets
(`ui/window_widgets.py`), Review's row predicates and records (`ui/review_items.py`,
`ui/review_records.py`) and the shared text helpers (`ui/window_text.py`) are plain modules.
[docs/developer/main-window-map.md](developer/main-window-map.md) lists every group, what it shares
and where it lives.

### Workers and refreshes

- **Workers.** Scan, fingerprint and other long services run in `QThread` workers, with short-lived
  database sessions created in the thread that uses them. Cooperative cancellation protects
  shutdown from destroying active threads. Workers never touch widgets directly, and stale
  callbacks are ignored.
- **Per-file boundaries.** Fingerprint, identification, integrity-audit, automated processing and
  multi-file write workers emit per-file boundaries after persistence. A 100 ms GUI-thread
  coalescer refreshes changed inventory rows in place and refreshes only the currently visible
  dependent projection (Review, Duplicates, Research or History).
- **Exact terminal reloads.** Active-stage labels use a transient model overlay, while terminal
  handlers perform one full reload so database filtering and sorting stay exact. This keeps
  provider-speed jobs from blanking tables or resetting selection and scroll, and fast local
  batches from producing one full model reset per file. Filter-driven Inventory model resets
  immediately reapply active-path projections, so clearing a search cannot hide ongoing state
  until the next durable refresh.
- **Background reads.** The reads that follow an action (the Review refresh, an Apply's
  continuation, a History visit, retention dry runs) run off the GUI thread; the reviewer's
  current selection wins over a refresh that predates it.
- **Review on a large library.** The queue's read also computes, on its worker, everything the
  rows show (`ui/review_queue_index.py`: flags and path change kinds, cell texts and tones, folded
  filter texts, path keys, the state segment's counts, each row's facet mask (0.8.58,
  `ui/review_facets.py`: the filters rail's bit sets), the rows waiting for the reviewer or their
  write, the operation scope's membership as set lookups); the table is a model over the loaded
  rows (`ui/review_queue_model.py`: the visible rows' queue indices and their cells, Qt's stable
  string sort). A selection's reads (`ui/review_selection_reads.py`: candidates, dossier, why,
  approval, roots, the file's tags and embedded cover, the reviewer decisions) run on a worker;
  a generation drops a superseded read and at most one waits behind the running one; the
  decisions and Apply that act on the shown candidate wait for it, and an action asked meanwhile
  runs after it is shown (`ReviewSelectionController.after_selection_shown`), never on another
  row. The Library summary feeds the current Home fingerprint and identification figures and
  its next action. A late trend read cannot overwrite either count. The desktop estimates the
  current processing stage with a separate `ScopeProgress` clock and omits a mixed-stage estimate.
  The Library summary's counts are read on a worker and remembered under the inventory and
  identification change generations (`InventoryRepository.pipeline_counts(remember=True)`).
- **Garbage collection.** Full collections held the GIL for up to 1.9 s on a production-size
  library, on whatever thread allocated last. In the desktop application
  (`ui/gui_thread_priority.py`) the launcher freezes start-up objects (`gc.freeze`). Desktop
  windows opened directly share a temporary collector until the last one closes. During large
  reads such as Review, duplicate comparison, Artist names and Identify's inventory count,
  the timer defers full collections and collects the middle generation more often to keep each
  pause short. Results remain eligible for collection.
  Long loops on workers yield the GIL (`time.sleep(0)`) every few hundred rows: the queue
  projection, its index and the recovery walk.

### Concurrent work in the desktop

- The desktop treats standalone identification and automated Library processing as read-only
  background work for Review scheduling. Decisions, artwork research and verified file
  transactions may use a second worker while that processing continues.
- An exact active-path-set guard prevents a media write from overlapping provider or file reads
  for any concurrently active track; immutable source revalidation remains the final fail-closed
  boundary. SQLite transactions serialize durable projections, and coalesced per-path refreshes
  keep Library, Review and History current without resetting operator context.
- **Library processing stages.** Fingerprint and identification stages work on up to three tracks
  at once, Deep Research on `processing_lanes_deep_research` tracks (default 6, more than 6 only
  with a MusicBrainz mirror), and retained-artwork work on up to six. Every track owns a
  short-lived service and session boundary; SQLite uses WAL plus a bounded busy timeout, and the
  provider limiters are process-wide and thread-safe. The restart checkpoint advances only over
  completed contiguous work, so a crash may repeat bounded idempotent read or research work but
  cannot skip an unfinished member.
- **Progress and ETA.** Desktop automated Library processing derives elapsed time and a
  time-remaining countdown from the service's immutable five-stage per-path progress contract. It
  delays a numeric estimate until Audit and Fingerprint local setup completes, then recalibrates
  once per second from observed Identify and Research throughput while deducting elapsed active
  work. Deep Research switches to its own historical per-researched-track samples, completed batch
  throughput and active elapsed time rather than being diluted by cheaper stages. This is
  presentation state only: the same callbacks expose active and persisted per-file boundaries to
  the desktop list coalescer. Synchronous MCP, HTTP and CLI `library.process` calls use the same
  exact-path service and return its terminal result without claiming a live progress stream.

### Workspaces

The rail's rows and the workspace stack's pages share one index, `ui/navigation_map.Workspace`
(Home first); code names a workspace, never a row number. `Ctrl+1` onwards open the visible rows in
rail order.

| Workspace | Shortcut | Module and role |
|---|---|---|
| Home | `Ctrl+1` | `ui/home_workspace.py`: the read-only overview the window opens on (status line, recent changes from the undoable journals with Undo, running jobs, the library health charts of `ui/home_health.py`). Its facts come from `application/home_overview.py` over `db/home_overview_repository.py` and, for the health panel, `application/library_analytics.read_home_health` (the latest statistics snapshot and the journals' changes per week), read off the GUI thread in the desktop application; the read-only operation `history.recent_changes` returns the same recent-change rows to automation clients. 0.8.59: Your decisions is `ui/home_decisions.py` (the To review → Approved → Written path, the other queues, the pace footer); Recent activity lists `application/activity_feed.read_home_activity`'s rows (Activity's, without decisions and scans) through `ui/home_activity.py`, and `ui/home_cards_wiring.py` routes Apply… to Review's Apply confirmation, Undo… to Activity's Undo and reads an opened row's changes off the GUI thread; the icons are `ui/home_glyphs.py`, the styles `ui/home_cards_styles.py`. 0.9.11: no next step card above the figures; `first_step_for` names a new library's first step (add a folder, scan, set up lookup, identify), which Running and next shows, first on the page until the first lookup. |
| Library | `Ctrl+2` | `ui/library_workspace.py`: the header line (the folder chooser `LibraryFolderButton`, the pipeline counts `PipelineCountsLine`, Scan now), the filter row, the selection bar (`SelectionActionBar`: a few buttons and More, whose groups list every other action as real buttons kept in a hidden holder), the track table's own columns (logical 11-18 after the hidden detail columns 0-10; `arrange_track_columns`, `column_menu`) and the track details (`TrackDetailsPanel`). `PipelineRibbon` stays for Review. Styles in `ui/library_theme.py`. The header's Tracks | Albums switch (`libraryViewSwitch`) shows the Albums view (`ui/albums_view.py`, `ui/albums_controller.py`; data `application/album_index.py`). |
| Review | `Ctrl+3` | Review queue, Damaged sources, evidence, artwork and decisions. |
| Duplicates | `Ctrl+4` | `ui/duplicates_workspace.py` builds the group list and side-by-side `DuplicateComparison`. More opens Fingerprint look-alikes (`ui/look_alikes_page.py`) in Tools. `ui/duplicates_controller.py` runs the copy audit, preview, byte verification, confirmed removal and restore off the GUI thread. `ui/look_alikes_controller.py` runs the look-alikes page's check, removal, byte check and Undo. |
| Tools | `Ctrl+5` | `ui/tools_workspace.py`: the maintenance tools in groups (`ui/tool_catalog.py`, every existing tool mapped to Plex, Tags and names or Audio files; `ui/tools_open_*.py`, what each group's tools open) with a state badge each (`application/tool_states.py`, read off the GUI thread; a tool's last audit from Tools is interface state, `ui-tool-audits-v1`). Converted tools fill the one reusable five-step page (`ui/tool_run.py`: Audit, Review results, Preview, Apply through the structured confirmation, Undo) through a `ToolAdapter` that calls the shared automation service; the others open their existing window or Library action. |
| Activity | `Ctrl+6` | `ui/activity_workspace.py` and `ui/activity_wiring.py`: one row per thing done, grouped by `application/activity_feed.py` over `db/activity_repository.py` and the journals (by transaction, batch, run and decision group), read off the GUI thread; Undo through the window's existing Undo paths (or a tool's Undo operation) and the structured confirmation, Revoke (`review.unapprove`), Resume scan, the interrupted-changes banner on the recovery report, and the former History workspace (`ui/history_workspace.py`) as its **All journal entries** page with the former drawer's table as **Recent jobs**. `history.activity` and `history.activity.detail` return the same rows. |
| Analytics | `Ctrl+7` | `ui/analytics_workspace.py`: the filter row, five tabs with thirteen views and their figures as stat tiles and chart cards (`ui/charts.py`: QPainter charts from the `chart_*` tokens with table views, tooltips, keyboard focus and CSV/PNG export). The figures come from `application/library_analytics.py`, read off the GUI thread per tab; a bar's drill-down opens Library with `InventoryFilter.analytics` (`domain/analytics.py`), whose SQL is the chart's own (`db/analytics_expressions.py`). Automation clients read them with `analytics.metrics`, `analytics.catalog` and `analytics.tracks`. |
| Settings | `Ctrl+8` | `ui/settings_workspace.py`: the profile card and category rail of 15 categories (Library and scanning, Inbox, Identification and research, Albums and releases, Tags and names, Covers and art, Duplicates, Audio and formats, Plex and media servers, AI providers, Automation, Plugins, Backups and recovery, Appearance, and Updates and diagnostics), each group's essentials first and the rest under Advanced, search, and the save bar of unsaved changes (old → new, Discard, Save). `ui/settings_layout.py` is the one table that places every setting; `ui/settings_rehome.py` moves the rows the former tab forms build into their groups; `ui/settings_tracking.py` keeps the save bar and the "Changed from profile" marks current; `ui/settings_columns.py` gives each group's forms one names column (half of the width until the user drags its `ColumnDivider`, remembered as `ui-settings-columns-v1`) and caps every control's width; `application/settings_presets.py` holds the starting profiles. Environment readiness and the setup guide (`ui/first_run.py`) head Library and scanning. |
| Research | (contextual) | Bounded Research, launched from Library or Review; a hidden rail row. |
| Documentation | `Ctrl+9` | The integrated, declarative in-app reference (the full guide): the rail's last row, below Settings (0.8.61), and Help's **Open the full guide**, the documentation links and `MainWindow.show_documentation` (all through `NavigationController.go_to_workspace`). `F1` and `?` open the Help side panel (`ui/guidance.py`). |

- **Library ribbon.** Its counts come from typed repository queries, while the workflow callbacks
  stay in `MainWindow`; the ribbon filters or navigates and never grants write authority. The
  sixth, Applied count is a typed Review-repository projection over current durable applied rows;
  selecting it routes to Review, requests State-first ordering, and scrolls the first Applied row
  into view without a separate workspace.
- **Shared widgets.** Accessible selection widgets live in `ui/table_widgets.py`, so workspace
  extraction reuses the same tested behavior. `PersistentTableBehavior` keeps each table's widths
  and sort (`ui-table-layouts-v1`); with `fit` (`ui/table_fit.py`; Library, Review's queue,
  Activity's journal, Duplicates' tables) the columns fit the table's width, the widths the fit
  gives are never saved as the user's, and the columns the user resized are saved as `user_columns`.
  `stretch_last` still stretches the last visible column of a table without a fit.
- **Duplicates and Activity's journal.** `MainWindow` keeps worker orchestration and
  repository-backed reloads. The Duplicates controller expands the selected bounded group into per-file technical
  facts and maps ephemeral exact-byte results back to each member; playback is an explicit
  local-file URL handoff.
- **Settings.** `MainWindow` supplies the behavior-owning tab factories and persistence callbacks.
  This keeps safety-sensitive behavior centralized without concentrating workspace construction
  in the main window.
- **Artwork search.** `ui/artwork_search_panel.py` renders the desktop-only graphical discovery
  timeline. `ArtworkDiscoveryService` may publish sanitized source outcomes and a continuously
  best-first tuple after each bounded preview fetch; the final immutable discovery result and all
  MCP, API and CLI authorization contracts stay unchanged.
- **Activity.** A persistent Activity strip and recent-job drawer sit outside the workspace stack,
  so scan state stays visible everywhere.
- **Navigation.** One Back and Forward history per window, like a browser's (0.8.61):
  - `ui/navigation_history.py` holds the places (a workspace, the place in it and what a return
    restores), at most 50, never saved. A visit after Back drops the forward entries; the same
    place with another state updates its entry.
  - `ui/navigation_places.py` reads the place shown (Library's view and filters, Review's list
    and state, the Tools page, Activity's and Analytics' tabs, the Settings group, the guide's
    part) and shows a place again without starting a job, a write or a dialog.
  - `NavigationController` records a change on the next event-loop turn (one entry per action)
    and drives the top bar's Back and Forward (`ui/history_buttons.py`), `Alt+Left` /
    `Alt+Right` (`Cmd+[` / `Cmd+]` on macOS) and the mouse's buttons (`ui/shell_wiring.py`).
    The `navigation_history_scope` setting decides whether places inside a workspace are entries.
  - The rail's count chips (Review's waiting proposals, Duplicates' groups) show only when
    nonzero. Navigation changes presentation only and never changes operation scope or authority.
- **Completion messages and notifications.** `ui/toast.py` (`ToastHost`, object name `toastHost`)
  reserves space above the Activity strip for one message at a time. Hover or keyboard focus
  pauses the eight-second timer. A failed Full Auto write stays until dismissed, with later failures
  waiting in order. The Full Auto results page already shows the counts, so only failures also get
  a message there. Assistive technology announces messages. Undo uses the existing confirmation.
  `ui/desktop_notifications.py` also sends a Windows notification
  (`QSystemTrayIcon.showMessage`) when a job of at least 30 s finishes while the window is not
  active and `windows_notifications` allows it. A job's run time comes from the mark
  `thread_lifetime.start_worker` records on its thread. A new failure in the Needs you list
  also shows a short message that opens the list at it (`ui/needs_you_messages.py`).
- **Banners**. `ui/shell_banners.py` (`BannerArea`, object name
  `shellBannerArea`) sits below the top bar across the window; `ui/window_banners.py`
  (`WindowBanners`) fills it from the window's states (read-only, the cache volume, problems from
  background work), so nothing pops up without a click. Dismissal holds until the state changes;
  the window's shutdown removes the banners and stops their free-space check.
- **Tables that fit.** `ui/table_fit.py` fits a table's columns to its width (elastic columns share
  it with minimums, compact ones keep their content width, the user's widths win and are
  remembered by `PersistentTableBehavior`), so Library, Review, the Albums list, Activity's journal
  and Duplicates' tables need no horizontal scroll bar at 1366 or 1024 px.
- **Documentation workspace.** `ui/documentation_model.py` defines sections made of plain
  paragraphs plus structured blocks (headings with contents anchors, bulleted and numbered lists,
  tables, callouts, code blocks with a Copy action, SVG diagrams, Settings links and Show/Hide
  groups, plain or as cards); `ui/documentation_rendering.py` renders them
  with object names styled by the theme stylesheet. `ui/documentation_contents.py` groups the
  section links into chapters and filters the tree using titles and anchored headings. It keeps
  expansion in the workspace for the session. `ui/documentation_related.py` supplies the shared
  Help and guide link groups. Guide cards use the destination's opening sentence, and Previous and
  Next use the chapter order. `ui/documentation_business_logic.py` holds the
  technical section and the complete settings reference; `ui/documentation_ai_examples.py` the
  AI and command-line examples, as data the same examples on GitHub
  (`docs/ai-and-cli-examples.md`) are checked against. Diagrams under `assets/docs/` use
  Midnight design tokens only and are re-colored to Daylight at paint time from the active
  palette. `settings:<tab>/<control>` links emit `DocumentationWorkspace.settings_requested`,
  which the main window routes to `SettingsWorkspace.open_setting`.
- **Help, the tour and the first run**. `ui/guidance.py` (`GuidanceController`) owns them
  for the main window, which only places the panel beside the workspace stack and passes a few
  callbacks.
  - `ui/help_panel.py` renders `ui/help_topics.py`: every documentation section is a topic (short
    intros where a summary is not one), chosen from the focused widget's nearest ancestor in
    `CONTROL_TOPICS`, else the workspace page in `WORKSPACE_TOPICS`; a Settings control or info
    button opens its setting's informational. 0.8.59: each page answers first
    (`ui/help_cards.py`), from parts in `ui/help_widgets.py`; the grouped search runs off the GUI
    thread and the panel's width is interface state (`HelpPanelStateRepository`).
  - `ui/tour.py` runs the stops of `ui/tour_steps.py`: it reveals each target (workspace stack
    page, tab, scroll area) through `NavigationController.open_workspace_page`, which opens a
    stack page by its `Workspace` (Documentation included), rings it with a mouse-transparent frame
    and anchors a popover, both plain children of the window; progress lives in `app_settings`
    (`db/ui_state_repository.TourProgressRepository`).
  - A stop may be staged first: the completion-messages stop (`sample_message`) shows
    `ToastHost.show_sample`, an example message whose View and Undo are disabled and connected to
    nothing, and the tour removes it when the stop ends or the tour closes.
  - Help's everywhere keys come from the rail (`navigation_map.workspace_shortcuts`). The shell,
    Help, tour and setup styles (`ui/shell_styles.py`, `ui/guidance_theme.py`) are appended by
    `theme.stylesheet_for_theme` from the same token dictionary and type scale.
  - `db/migrations/env.py` starts an explicit SQLite transaction for a new library, before
    creating tables. The transaction includes the `ui-first-start-v1` waiting mark when creation
    reaches the current schema. Existing libraries and direct upgrades to historical revisions
    gain no mark. `ui/app.py` reads it through `FirstStartRepository` when the window holds
    write access outside Safe Mode. Finishing or closing the guide ends the wait.
  - `ui/first_run.py` collects a `FirstRunPlan`. `apply_first_run_plan` validates the settings
    and adds folders through `add_scope_root`. The guide never touches media.
  - `ui/first_run_assistant.py` is the guide's Assistant step (0.8.67). `providers/local_ai.py`
    finds Ollama and LM Studio by asking their loopback addresses; `application/assistant_trial.py`
    sends the one fixed test question. Both run on a worker. Ollama models require a readable
    detail reply and no remote indication in either reply. Finish saves settings, then the key,
    then consent. On key failure the guide attempts to restore the earlier Assistant settings.
    It reports any retained settings, key or session-only consent. Closing either the guide
    or its owner cancels the test, drops late results and clears typed keys.
- **The AI apps on this computer** (0.8.67). Setup and Settings share one list
  (`ui/ai_apps_panel.py`) and one way to connect.
  - `installer/ai_apps.py` checks the program and arguments. Setup launchers require the
    installation marker and the expected path under `bin`. An uncertain match is left alone.
  - `installer/ai_app_files.py` changes only the entry's text. An existing file requires an
    atomic exchange. The displaced copy stays until comparison and any restoration succeed.
    If either fails, the message names the recovery copy beside the original file.
  - Setup checkpoints each file's affected names before a change, including on retries. Undo
    keeps later aliases and reports reassigned names. The journal records known arguments and
    plain options. For private fields and other arguments it records only that they existed.
  - `application/ai_app_access.py` stores what connected apps may do;
    `automation/ai_app_limits.py` is the closed list
    ([safety model](automation/safety-model.md#connected-ai-apps)).
- **Review** (0.8.58: option D, the workbench). `ui/review_workspace.py` owns the frames (the
  title row with the state segment, the progress line and Identify more…; the filters rail; the
  list; the right column with the Proposal and Why cards, the decision row and the selection
  summary; the evidence drawer) and the Apply changes panel (`reviewApplyPanel`: the one amber
  bar `ReviewApplyBar`); the main window fills them and keeps the Review logic.
  - `ui/review_rail.py` holds the state segment (the window opens it on `review_start_state`),
    the progress line, the filters rail (its folded groups, its entries and its tick
    Show all filters are remembered with `ReviewRailStateRepository`, `ui-review-rail-v1`) and the chip row; the Columns menu's hidden
    columns are remembered with `ReviewColumnsStateRepository` (`ui-review-columns-v1`); `ui/review_bulk.py` the floating bulk bar and the selection summary
    (`summarise_selection`, a pure function over the loaded rows); `ui/review_kept_view.py` the
    Kept list (`application/review_lists.py` reads the kept tracks, the Kept count and the held
    records once per queue read). 0.8.64: in the desktop application the Kept count, the held
    records and the approval paces are read on their own background read, beside the queue's
    (`ReviewQueueController.request_list_facts`), so the queue's rows never wait for them.
  - `ui/review_facets.py`: each row's facet mask (`row_facet_mask`, made with its cells by the
    queue index) and, per index, one Python-integer bit set per facet (`facets_of`, warmed on the
    workers that make an index); a filter or a count is a few `&`, `|` and `int.bit_count`. The
    controller combines them with the state, the search terms, the skipped rows and the holds
    (`review_queue_controller._filter_review_rows`, `counts_for`).
  - Review's progress line (`ui/review_progress.py`) shows the running Approve's or Apply's step;
    those jobs run on the job base (`review_approvals_controller.approval_job`,
    `review_apply_controller.preflight_job` and `mutation_job`).
  - It also owns the split: `apply_split` sizes the queue and the proposal by `queue_share` (the
    user's dragged share, else `DEFAULT_QUEUE_SHARE` 0.75, with the proposal at least
    `PROPOSAL_COMFORT_WIDTH` 420 and the queue at least `QUEUE_WIDTH` 380) on every resize of the
    splitter, beside the open drawer's width; a drag (`splitterMoved`) records the share and sends
    `split_changed` once the divider rests (`SPLIT_SAVE_DELAY_MS`), which the window saves through
    `ReviewSplitStateRepository` (`ui-review-split-v1`); `closeEvent` calls `flush_split_save`.
  - The same document kept the folded pipeline ribbon (`ribbon_folded`) until 0.8.58 removed the
    band; the field stays readable. The decision row is a `WrappingRowLayout`
    (`ui/wrapping_row.py`).
  - The apply bar applies the approved changes not written yet through
    `ReviewApplyController.start_bulk_apply` (one all-or-restored batch of up to 256, or the
    one-track Apply for a single change).
  - `ui/review_keys.py` (`ReviewKeyboard`) holds the J, P, A, K, U, S, E, C, / and Ctrl+Enter
    shortcuts (K keeps as is, or moves to the previous proposal with `review_k_key`),
    enabled only while Review is the current workspace, ignored while a text field has the focus,
    and turned off by `closeEvent`; Help's Review keys come from its `REVIEW_KEYS`. U (Undo the
    decision) calls `IdentificationReviewRepository.withdraw_approval`, the same rule as
    `review.unapprove`.
  - `ui/write_confirmation.py` is the one write confirmation (`WriteConfirmationSpec`,
    `WriteConfirmationPanel`, `confirm_write`): problems first, one table of every change (tags
    and paths together), the steps folded, one button; every Review write asks through it once,
    and `spec_from_legacy` converts an older `WriteDialogSpec`. Its styles and Review's
    (`ui/review_theme.py`) are appended by `theme.stylesheet_for_theme`.
  - The tour's Review stops show an example apply bar and an example confirmation through
    `GuidanceController.register_sample` (`TourStep.sample`).
- **The Assistant** (side panel). `ui/assistant_controller.py` (`AssistantController`) drives
  `ui/assistant_panel.py` beside the workspace stack, sharing the right side with Help through an
  event filter. A question runs on a `TaskRunner` through `application/assistant_chat.py`, which
  calls one of the clients of `providers/assistant_clients.py` (Claude, OpenAI-compatible,
  Ollama) and runs the model's tools through `application/assistant_tools.AssistantToolbox`: only
  the read-only operations of `ASSISTANT_READ_OPERATIONS`, through the window's
  `AutomationService.invoke`, and the propose path, which only offers: a queued signal asks the
  GUI thread whether the window's Deep Research of exact tracks could start, and the panel's offer
  card starts it only on the user's click (checked again then). Keys come from the OS keyring
  (`application/assistant_setup.py`); the privacy confirmation lives in `app_settings`
  (`AssistantPrivacyRepository`); the chat stays in memory.
- The contributor design specification stays outside the runtime application (see
  [`ui/README.md`](ui/README.md)).

### The desktop and the writer lease

- The desktop holds a writer lease like the automation servers (`ui/desktop_writer.py`), so its
  startup recovery never runs while a server has the same work in flight, and a server started
  beside an open desktop never recovers the desktop's work.
- A window that starts while another process holds the lease is read-only: it cannot save
  settings or start a write, and a refused write becomes a message rather than a crash report.
- **Take over writing…** applies only to an automation API server on the same computer. By default
  it waits until the server is idle (`desktop_takeover_idle_seconds`, default 120), drains it, and
  waits for its exit (`desktop_takeover_wait_minutes`, default 60); the desktop never cancels the
  server's drain on its own, and **Let the server continue** cancels it.

The thread-lifetime rules, worker release and every desktop mechanism are in the developer
reference's [Desktop UI](developer-reference/desktop-ui.md) section.

## Maintenance boundaries

- **Backup retention.** `BackupRetentionService` is a manual maintenance boundary over
  transaction-owned directories.
  - It derives eligibility from append-only file and artwork events and protects nonterminal,
    recovery-required, recent and Undo-eligible operations.
  - It rejects links and reparse points, captures exact file identities in a dry run, and
    revalidates the complete plan before deletion.
  - It accepts only transaction-referenced `<backup_root>/<32-hex operation id>/` or legacy
    `<backup_root>/<64-hex manifest digest>/` ownership, groups shared legacy directories once,
    never reaches outside the configured root, and has no scheduler.
- **Library export.** `LibraryExportService` streams globally sorted inventory pages to CSV, JSON
  or M3U8 through a same-directory temporary file. Filename-only privacy is the default; relative
  and absolute paths are explicit choices. Non-replacement promotion uses an exact destination
  claim, replacement requires the save dialog's overwrite authorization, and export has no
  media-write authority.
- **Provider-cache maintenance** measures designated cache files plus normalized provider rows
  without exposing payloads. A reduced finite retention prunes only data older than the new UTC
  cutoff; unlimited creates future cache entries without expiry. Media, transaction backups,
  journals, recovery state and Undo evidence are outside this service's reachable paths and
  tables.
- **Database maintenance.** `DatabaseMaintenanceService` uses SQLite backup connections instead of
  copying a live database and WAL pair. A restore candidate is copied into the versioned data
  directory and checked for integrity, schema and digest. Startup revalidates the plan before it
  opens SQLAlchemy, creates a committed rescue snapshot, moves obsolete WAL sidecars aside, and
  atomically promotes the staged database. Invalid or changed plans fail closed and keep the
  current state.
- **Crash reports and Safe Mode.** `CrashReportStore` uses per-process markers, so concurrent
  launches do not overwrite each other's markers; stale markers produce a recovery notice.
  Reports omit exception messages, locals, credentials and full paths. Safe Mode is session-only
  and cannot save its disabled preferences over normal settings.
- **Interrupted work.** Interrupted fingerprints return to `queued`; interrupted provider runs
  become retryable terminal evidence, while completed work is unchanged.
- **Packaging.** The Windows distribution path uses a pinned PyInstaller one-directory bundle and
  a non-elevating per-user Inno Setup installer. Runtime assets, migrations, notices and the exact
  installed-distribution license files are included; `fpcalc` stays externally discovered. The
  generated installer is not a release asset until code signing and clean-VM install, upgrade and
  uninstall qualification are complete.

> [!CAUTION]
> Arbitrary or unreviewed bulk media mutation, permanent deletion of media (duplicates included),
> plugin execution and automatic transaction-backup pruning are unavailable; retention is
> manual-only. Writable release qualification is restricted to backed-up synthetic or sandbox
> files, and controlled disposable-copy tests cover live filesystem integration.

## Related documents

| Need | Document |
|---|---|
| Documentation index | [`README.md`](README.md) |
| Setup, conventions, how-tos and reference tables | [`developer-guide.md`](developer-guide.md) |
| Every mechanism in detail | [`developer-reference.md`](developer-reference.md) |
| Where each part of the desktop window lives | [`developer/main-window-map.md`](developer/main-window-map.md) |
| Decision rules and every setting | [`business-logic.md`](business-logic.md) |
| Automation operations (CLI, HTTP, MCP) | [`automation.md`](automation.md) |
| Mutation, recovery and Undo contract | [`data-safety.md`](data-safety.md) |
| Every table, column and relationship | [`data-model.md`](data-model.md) |
| Provider and network policy | [`providers.md`](providers.md) |
| Privacy and credentials | [`privacy.md`](privacy.md) |
| Tests, CI, packaging and release | [`testing-ci-release.md`](testing-ci-release.md) |
| Version history | [`../CHANGELOG.md`](../CHANGELOG.md) |
