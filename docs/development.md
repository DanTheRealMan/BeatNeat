# Development

This page covers day-to-day development of BeatNeat: setting up an environment, the synthetic
UAT sandbox, local configuration, the test-driven workflow and the interface parity gate, choosing
a fast or a full test run, the database and its migration chain, Graphify provenance, and the
architectural boundaries every change must respect. It is for contributors and AI coding agents.
For how-tos (adding an operation, a setting, a migration, a provider) see the
[developer guide](developer-guide.md); for the exact quality, CI and release gates see
[`testing-ci-release.md`](testing-ci-release.md).

Back to the [documentation index](README.md).

## Contents

- [Setup](#setup)
- [Synthetic UAT sandbox](#synthetic-uat-sandbox)
- [Local `.env` and `AppSettings`](#local-env-and-appsettings)
- [Test-driven workflow](#test-driven-workflow)
- [Functional interface parity gate](#functional-interface-parity-gate)
- [Fast and full test runs](#fast-and-full-test-runs)
- [Database and migrations](#database-and-migrations)
- [Graphify provenance](#graphify-provenance)
- [Provider architecture](#provider-architecture)
- [Identification and Review boundaries](#identification-and-review-boundaries)
- [UI and threading](#ui-and-threading)
- [Repository and secret boundaries](#repository-and-secret-boundaries)

## Setup

```bash
uv sync --frozen
uv run beatneat
```

- Python 3.12 or newer is required; CI and releases use Python 3.12.10 and uv 0.12.1.
- `uv sync --frozen --all-groups` matches CI exactly.
- Local speech recognition of untitled speech clips is an optional add-on. Install it with
  `uv sync --frozen --extra speech`, then set the machine-local setting
  `content_speech_recognition = local_whisper` on that computer. Without the extra everything
  works, and the content audit reports the transcriber unavailable.

Start with [`AGENTS.md`](../AGENTS.md), the [developer guide](developer-guide.md),
[`project-status.md`](project-status.md) and [`testing-ci-release.md`](testing-ci-release.md).
This page keeps the lower-level development detail.

## Synthetic UAT sandbox

Writable acceptance testing uses a new guarded synthetic root instead of the normal platform state:

```powershell
$UatRoot = Join-Path $env:TEMP ("beatneat-uat-" + [guid]::NewGuid())
uv run beatneat seed-uat --root $UatRoot
uv run beatneat launch-uat --root $UatRoot
```

The seeder composes the real scan, fingerprint, identification and Review services with
deterministic offline adapters. It records exact evidence but never records approval or execution
authority. See [Isolated application state for manual
UAT](testing-ci-release.md#isolated-application-state-for-manual-uat) for the guards, the
`--format` option and the evidence to record.

## Local `.env` and `AppSettings`

A local `.env` is supported by `AppSettings`, is excluded by `.gitignore`, and may contain raw
local credentials for this installation. Tests use synthetic values and offline provider doubles.

> [!WARNING]
> Never commit or print `.env`. `SecretStr` protects settings representations, but `.env` stays
> plaintext on disk; protect it with normal Windows account and file permissions.

`AppSettings` is frozen and strict, rejects unknown fields, hides input in validation errors, uses
the `BEATNEAT_` prefix, and reads the Git-ignored `.env` only when a caller explicitly invokes
`AppSettings.from_environment()`. Standard desktop launch does not call this compatibility and
development API. It uses `AppPaths` and the SQLite-backed `UserSettings`. Process values
take priority over file values for current settings. The earlier `MP3_CLEANER_` prefix
never supplies a value. When either source supplies the current spelling, the old
spelling is ignored. An old library or credential setting alone stops the caller.
The launch check also covers server tokens and connection settings before any library
opens. Other recognized old names give one reminder. Diagnostics omit all values.
The model accepts these variables.

| Variable | Purpose |
|---|---|
| `BEATNEAT_SCHEMA_VERSION` | Declarative bootstrap schema label for controlled callers and tests |
| `BEATNEAT_DATABASE_URL` | Declarative database URL for controlled caller composition |
| `BEATNEAT_ACOUSTID_CREDENTIAL_REF` | Opaque `keyring:service/name` reference |
| `BEATNEAT_ACOUSTID_CLIENT_KEY` | Development-only raw `SecretStr`; prefer the keyring reference |
| `BEATNEAT_ACOUSTID_USER_API_KEY` | Legacy compatibility field. The provider runtime reads the AcoustID user API key from the OS credential store. |
| `BEATNEAT_MUSICBRAINZ_USERNAME` | Legacy development-only account field; read lookup is anonymous |
| `BEATNEAT_MUSICBRAINZ_PASSWORD` | Legacy development-only `SecretStr`; read lookup is anonymous |
| `BEATNEAT_FANARTTV_CREDENTIAL_REF` | Opaque `keyring:service/name` reference for fanart.tv |
| `BEATNEAT_THEAUDIODB_CREDENTIAL_REF` | Opaque `keyring:service/name` reference for TheAudioDB |
| `BEATNEAT_LASTFM_CREDENTIAL_REF` | Opaque `keyring:service/name` reference for Last.fm |
| `BEATNEAT_BRAVE_SEARCH_CREDENTIAL_REF` | Opaque `keyring:service/name` reference for Brave Search |
| `BEATNEAT_DISCOGS_CREDENTIAL_REF` | Opaque `keyring:service/name` reference for Discogs |

Every `*_CREDENTIAL_REF` must be a `keyring:` reference; any other value is refused. These values
have no effect unless a caller explicitly consumes the returned model. Never place raw credentials
in SQLite-backed `UserSettings`, logs, tests, docs, caches or release artifacts.

Other environment variables the code reads are documented where they apply, for example
`BEATNEAT_SQLITE_LIBRARY` in
[The bundled SQLite in tests](testing-ci-release.md#the-bundled-sqlite-in-tests).

## Test-driven workflow

For every behavior change:

1. Add one focused failing test.
2. Run it and confirm the expected RED failure.
3. Implement the smallest production change.
4. Run the focused test to GREEN.
5. Refactor only while green.
6. Run the affected suites, then the complete quality gates.

- Provider calls, subprocess execution, rate limiting, retries and acceptance policy do not belong
  in Qt widget classes.
- Tests never require live credentials or network access.
- Plex tests use injected JSON transports or fake clients only. They never contact a developer's
  Plex server, enumerate a real library, print authentication tokens or inspect production MP3
  data.

## Functional interface parity gate

Any addition, removal, rename or behavior change to application functionality updates the shared
automation service and capability catalog, MCP, the HTTP/OpenAPI API, the CLI and the
documentation in the same change. The shared application service is the source of behavior and
safety policy; interface adapters only validate, serialize, authenticate and delegate.

Before the change is complete:

- add or update the catalog entry and the shared operation;
- update the typed MCP and API conveniences when the capability warrants them, while keeping
  generic operation access;
- update CLI discovery, help, commands or examples as applicable;
- update the user and developer documentation and the compatibility notes; and
- add parity tests for catalog discovery, shared dispatch and every affected interface.

For each operation added to `RUN_SPECS` in `automation/runs.py`, register its ID in
`RUN_KINDS` in `application/run_names.py` so Home and `system.status` show its name and unit.
Check both lists with `tests/unit/application/test_v0859_home_runs.py`.

If an interface genuinely does not apply, record the exception and its rationale in the pull
request and the documentation, and represent it explicitly in the capability contract or the tests.
Silent omissions are interface drift and fail this gate. The checks themselves are listed under
[Generated references and release
hygiene](testing-ci-release.md#generated-references-and-release-hygiene).

## Fast and full test runs

The suite has tens of thousands of cases. Pick the smallest run that proves the change,
then use the full matrix for coverage and timing evidence.

| Goal | Command | Time or scope |
|---|---|---|
| One test or file while editing | `uv run pytest -q -p no:cacheprovider tests/unit/domain/test_naming.py` | seconds |
| Everything except the scale proofs, one process | `uv run pytest -q -p no:cacheprovider -m "not performance"` | most of the full run |
| Parallel-safe unit and integration lanes | `uv run --extra plugins python scripts/run_test_matrix.py --tier fast --jobs 2` | includes the four unit shards in sequence |
| Every test once, branch coverage, timing baseline | `uv run --extra plugins python scripts/run_test_matrix.py --tier full --jobs 2` | includes both groups and the scale proofs |
| Only the scale proofs, on an idle machine | `uv run pytest -q -p no:cacheprovider -m performance` | about a minute |

### Scale proofs

The proofs in `tests/performance` carry the `performance` marker registered in `pyproject.toml`:

- the million-entry discovery memory bound (12 MB traced peak, 480 s timeout);
- 10,000-member duplicate paging;
- 300,000-row inventory paging;
- the database-retention cache prune at scale (50,000 lookup jobs, 20,000 expired entries).

They are slow and time-bound; deselect them with `-m "not performance"` for quick local runs. The
full matrix tier deselects them in its twelve shards and runs them on their own beside
the serial tail, so every test still runs exactly once. CI keeps them in the serial stateful lane,
where each shard has its own runner.

<details>
<summary>Why the million-entry proof runs in a fresh interpreter</summary>

The proof used to fail inside large runs and pass alone. The cause was not machine load: pathlib
interns every path part, and each resize of CPython's interned-string table allocates one table
sized for every string the process has interned. With all test modules collected, that single
allocation raised the traced peak to about 15 MB (limit 12 MB), although discovery retained nothing.

The proof therefore measures in a fresh interpreter (about 40 seconds). A same-sized dedupe set of
the million paths would peak near 100 MB and still fail it.

</details>

### Parallel workers (pytest-xdist)

`pytest-xdist` is a development dependency. The private pool and the default local matrix
run the four `parallel-unit` shards one at a time. Hosted runners and local runs with
`--jobs 3` or more can run them together.
The `unit` part and the two halves of `unit-automation` (`unit-automation-1` and `-2`, cases 1
and 2 of 2) use 2 workers each, and `unit-rest` uses 3. The `parallel-integration` lane uses 2. Transaction, recovery,
migration, persistence, release-artifact and Qt tests stay single-process.

> [!WARNING]
> A bare `pytest tests/unit -n auto` is not reliable. It finishes in minutes on a clean checkout,
> but with uncommitted changes the release-artifact verifier tests, which build a temporary Git
> index and write objects into the shared repository, fail with `failed to insert into database`
> when two workers write the same new object at once.

To run the application, audio and example plugin part on its own, select its files before
pytest starts. All workers in this part collect the same list.

```powershell
$files = @(uv run python scripts/ci_test_plan.py --lane parallel-unit --shard unit)
if ($LASTEXITCODE -ne 0 -or !$files.Count) { throw "Invalid or empty test file list" }
[IO.File]::WriteAllLines((Join-Path $PWD "unit-files.txt"), [string[]]$files)
uv run --extra plugins pytest "@unit-files.txt" -n 2 --dist worksteal --max-worker-restart=0 -m "not performance" -q -p no:cacheprovider
```

### Matrix runner

The fast matrix runs the parallel-safe unit and integration lanes while you iterate. It is
intentionally not release evidence:

```bash
uv run --extra plugins python scripts/run_test_matrix.py --tier fast --jobs 2
```

Before release, run the exhaustive matrix. It keeps stateful transaction, recovery and Qt tests
serial, runs the parallel lanes with pytest workers, runs the `performance` proofs beside the
serial tail, combines branch coverage once, and refreshes the timing evidence that balances future
shards:

```bash
uv run --extra plugins python scripts/run_test_matrix.py --tier full --jobs 2 \
  --output-dir dist/test-evidence
```

`--jobs` accepts 1 to 8 and defaults to the CPU count capped at 2. A larger value lets
more shards run together. Allow several GiB of memory for each concurrent shard and its
workers. The full tier also runs the performance proofs in a separate process.
See [Matrix runner](testing-ci-release.md#matrix-runner) for scheduling, evidence files and
hang handling.

### Static gates and coverage

The canonical static gates:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
uv lock --check
```

Coverage.py measures branches. `scripts/verify_coverage.py` requires at least 85.0 % statements,
67.0 % branch arcs and 81.5 % combined; the exhaustive matrix enforces these thresholds on the
combined shard evidence.

### Subsystem checks

| Subsystem | Command |
|---|---|
| Database | `uv run pytest tests/integration/test_database.py tests/integration/test_pipeline_persistence.py tests/integration/test_identification_storage.py tests/integration/test_identification_service.py` |
| Providers | `uv run pytest tests/unit/providers` |
| UI shell | `uv run pytest tests/ui` |

## Database and migrations

The schema has 177 Alembic revisions in one linear chain under
`src/beatneat/db/migrations/versions/`. The head is `0213_duplicate_entries`.

- Add each migration test filename to `_REAL_MIGRATION_MODULES` in `tests/conftest.py` so
  pytest runs the packaged Alembic chain. Run `tests/unit/test_database_template_policy.py`.
- Test both fresh-head creation and the real downgrade and upgrade paths. Never simulate an old
  database by rewriting `alembic_version` while future tables stay in place.
- SQL stays within SQLite 3.37.2. The rules, the migration checklist and the test-database policy
  are in [Migration verification and SQLite
  portability](testing-ci-release.md#migration-verification-and-sqlite-portability).

<details>
<summary>The first 83 revisions</summary>

| # | Revision | Purpose |
|---|---|---|
| 1 | `0001_phase_1_foundation` | Foundation tables |
| 2 | `0002_identification_pipeline` | Explicit metadata, fingerprint, identification and review stages |
| 3 | `0003_user_settings` | Durable non-secret user settings storage |
| 4 | `0004_review_dossiers` | Explainable identification candidates and evidence |
| 5 | `0005_backfill_metadata_state` | Backfill explicit metadata state from historical inspection facts |
| 6 | `0006_normalized_identification` | Normalized fingerprint, provider lookup and identification run storage |
| 7 | `0007_provider_results` | Immutable normalized provider result records |
| 8 | `0008_provider_lookup_attempts` | Immutable per-run provider lookup attempts |
| 9 | `0009_history_delete_guards` | Protect normalized identification history from hard deletion |
| 10 | `0010_legacy_fingerprint_integrity` | Normalize legacy fingerprints and enforce current projection references |
| 11 | `0011_leaf_history_guards` | Protect normalized leaf audit rows from direct hard deletion |
| 12 | `0012_no_id3_metadata_backfill` | Correct historical no-ID3 rows to an inspected metadata state |
| 13 | `0013_history_anchor_guards` | Protect fingerprint and identification-run history anchors |
| 14 | `0014_chromaprint_algorithm_2` | Invalidate current projections built from unsupported Chromaprint algorithms |
| 15 | `0015_normalized_provider_caches` | Remove legacy MusicBrainz caches that stored raw response envelopes |
| 16 | `0016_mutation_journal` | Immutable, non-executable mutation planning journal |
| 17 | `0017_review_decision_history` | Immutable Review decision history snapshots |
| 18 | `0018_artwork_transaction_events` | Append-only artwork transaction events |
| 19 | `0019_file_transaction_events` | Append-only managed-tag and standardized-path transaction events |
| 20 | `0020_file_projection_and_event_guards` | File projection lifecycle and database-enforced event invariants |
| 21 | `0021_artwork_event_guards` | Artwork event payload, parent and Undo invariants in SQLite |
| 22 | `0022_review_execution_snapshots` | Bind approved Review decisions to exact executable manifests |
| 23 | `0023_single_use_review_authority` | Consume Review authority once and harden parent-derived Undo |
| 24 | `0024_artwork_execution_snapshots` | Bind artwork Apply to immutable exact Review snapshots |
| 25 | `0025_audio_integrity_audits` | Current read-only audio-integrity audit evidence |
| 26 | `0026_bulk_file_transactions` | Durable bounded multi-file Apply and Undo coordination events |
| 27 | `0027_artwork_only_authority` | Separate artwork consent from metadata proposal approval |
| 28 | `0028_duplicate_recovery_events` | Every recoverable duplicate-file operation in the activity drawer |
| 29 | `0029_workflow_activity_events` | Workflow outcomes that occur before a media transaction begins |
| 30 | `0030_workflow_activity_transitions` | One append-only lifecycle keeps start and terminal workflow events |
| 31 | `0031_artwork_event_schema_compatibility` | Repair artwork-event schema drift in previously migrated databases |
| 32 | `0032_original_album_date_authority` | Original-album dates as exact Review and Apply authority |
| 33 | `0033_researched_credit_metadata` | Sourced genre and credit metadata through Review and Apply |
| 34 | `0034_filename_rename_transactions` | Append-only filename-only Apply and Undo transactions |
| 35 | `0035_retryable_review_execution_snapshots` | Retryable immutable execution snapshots for one Review decision |
| 36 | `0036_retryable_file_apply` | Retry of a safely compensated file Apply |
| 37 | `0037_recheck_file_recovery` | Explicit re-evaluation of a blocked file recovery |
| 38 | `0038_repeatable_review_approval` | A fresh immutable approval for a current candidate |
| 39 | `0039_plex_workflow_history` | Selective Plex synchronization in immutable workflow History |
| 40 | `0040_inventory_researched_credits` | Researched-credit tags in the current inventory snapshot |
| 41 | `0041_full_auto_workflow_history` | Full Auto batches in immutable workflow History |
| 42 | `0042_library_delete_history` | Recoverable Library deletion in immutable transaction History |
| 43 | `0043_settled_recovery_resolution` | Auditable settled-partial resolution for historical bulk recovery |
| 44 | `0044_review_filename_choice` | The per-proposal Keep current filename choice |
| 45 | `0045_backup_clear_workflow_history` | Backup clearing in immutable workflow History |
| 46 | `0046_provider_retry_fingerprint_queue` | Index provider retry work by current fingerprint |
| 47 | `0047_provider_artist_alias_graph` | Provider-backed artist display aliases |
| 48 | `0048_backfill_provider_artist_aliases` | Backfill provider artist aliases from retained historical evidence |
| 49 | `0049_review_decision_origin` | Whether a Review approval was manual or created by Full Auto |
| 50 | `0050_identification_fingerprint_reuse_index` | Index completed identification evidence by reusable audio fingerprint |
| 51 | `0051_provider_retry_inventory_join_index` | Index current inventory fingerprints for bounded provider-retry joins |
| 52 | `0052_candidate_release_positions` | Each proposal's disc and track position on its release |
| 53 | `0053_writer_lease` | Which process may write the database (writer lease) |
| 54 | `0054_audio_repair_receipts` | Truncated-final-frame repair receipts |
| 55 | `0055_transaction_event_time_indexes` | Time indexes on artwork and file transaction events for History and recovery |
| 56 | `0056_written_twin_lookup_indexes` | Index committed media writes by the exact bytes they started from (written twins) |
| 57 | `0057_artwork_recovery_roll_forward` | Recheck and roll forward a provable recovery-required artwork Apply |
| 58 | `0058_lossless_conversion_events` | Journal of lossless WAV/SHN to FLAC conversions |
| 59 | `0059_duplicate_recovery_event_shape` | A message and a source path in every recoverable-removal event |
| 60 | `0060_duplicate_recovery_lookup_indexes` | Index recoverable-removal events by source path and folder-art batch |
| 61 | `0061_plex_album_merge_events` | Journal of Plex duplicate-album merges |
| 62 | `0062_plex_playlist_carry_events` | Journal of the Plex playlist entries carried from a moved file to its successor |
| 63 | `0063_artist_name_authority` | Artist-name authority and its journal |
| 64 | `0064_file_apply_decision_index` | Index file Apply events by the Review decision they consume |
| 65 | `0065_plex_artist_repair_events` | Journal of Plex artist-item repairs |
| 66 | `0066_reviewer_decisions` | Durable reviewer decisions and the inventory path history |
| 67 | `0067_operation_runs` | Durable asynchronous operation runs |
| 68 | `0068_compact_bulk_file_events` | Compact bulk journal events: later events name their intent's identity lists |
| 69 | `0069_research_retention_log` | A sanctioned, logged way to remove or thin superseded research |
| 70 | `0070_foreign_key_child_indexes` | Index the child columns of the two foreign keys that had no index |
| 71 | `0071_tranche_jobs` | Resumable tranche jobs |
| 72 | `0072_inventory_header_duration` | The header length of a file whose length was counted from its frames |
| 73 | `0073_audio_quality_profiles` | The cache of audio-quality profiles |
| 74 | `0074_plex_repair_journals` | Journals of the Various Artists split repairs and the duplicate-removal playlist repairs |
| 75 | `0075_portable_guards_indexes` | Portable trigger SQL, the per-track scan indexes and the refusal memory table |
| 76 | `0076_tranche_item_verification` | A tranche pilot item may pass as `already_as_decided` |
| 77 | `0077_cleared_fields_regroup` | Cleared fields, the Plex regroup journal and clips too short to fingerprint |
| 78 | `0078_mp2_conversions_agent_matches` | The MP2-under-.mp3 conversion journal and the Plex agent-match fix journal |
| 79 | `0079_duplicate_user_data_carries` | The duplicate user-data carry journal |
| 80 | `0080_unsupported_media_files` | The audio files a library scan finds but BeatNeat does not read |
| 81 | `0081_poster_riff_repairs` | The Plex poster repair journal and the RIFF-wrapped MP3 repair journal |
| 82 | `0082_library_statistics_snapshots` | The library statistics snapshots |
| 83 | `0083_cover_facts` | The cover facts (each track's embedded picture: size, hashes) |

</details>

### Inventory projection and history

`inventory_records` is the fast current projection used by paged UI queries. Normalized tables
retain fingerprints, immutable run snapshots, provider lookup definitions, per-run attempts and
results, candidates, evidence and user decisions.

- A changed source size or mtime clears stale current projection fields but preserves history.
- Re-identification adds a new dossier; it never deletes prior runs.
- Keep the legacy scanner `status` until scan behavior is deliberately migrated.

### Read-only diagnostics and WAL

The support CLI commands `doctor` and `integrity-check` use an immutable read-only URI when no live
WAL exists. With committed live-WAL state, they copy stable database and WAL identities into a
temporary snapshot and open that snapshot read-only. They explicitly close connections, validate
sanitized revisions and use frozen-schema queries. They never call `create_database`, run Alembic,
modify the source database or its sidecars, expose application paths or inspect media files.

## Graphify provenance

The architecture graph is optional: build it locally when it helps. Git ignores `graphify-out/`,
so the graph is never committed. It is generated with `graphifyy==0.9.26` and
`tree-sitter==0.25.2`.
Graphify is isolated from the project lock on purpose: use one pinned `uv run --no-project`
interpreter and clear host-injected Python state for every step.

```bash
env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
  uv run --isolated --no-project \
  --with 'graphifyy==0.9.26' --with 'tree-sitter==0.25.2' \
  python -m graphify update .
env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
  uv run --isolated --no-project \
  --with 'graphifyy==0.9.26' --with 'tree-sitter==0.25.2' \
  python -m graphify benchmark graphify-out/graph.json
```

- The `graphify-out/manifest.json` that Graphify writes is hash-aware (`ast_hash` and `semantic_hash`). Never
  replace it with an mtime-only manifest.
- Never reconstruct graph JSON through a lossy serializer, alter the HTML semantics independently,
  or keep the transient `.graphify_*` files.
- Verify that the report, JSON, HTML and manifest all describe the same corpus before you rely on
  the graph for an exact-tree audit. The full procedure is the [Graphify workflow](testing-ci-release.md#graphify-workflow).

## Provider architecture

| Module | Responsibility |
|---|---|
| `providers/http.py` | Request transport policy, deterministic throttling, retries and provider HTTP error classification |
| `providers/credentials.py` | Resolves opaque environment and keyring references without logging values |
| `providers/acoustid.py` | Validates fingerprint lookup, requires both keys for a new request, requests recordings explicitly, and caches reconstructed allowlisted matches under a versioned namespace |
| `providers/musicbrainz.py` | Validates MBIDs, preserves recording- and release-level artist-credit join phrases, caches reconstructed normalized recording and release fields under a versioned namespace, and never selects an edition automatically |
| `application/provider_runtime.py` | Builds worker-owned clients and uses one short committed transaction per provider-cache operation, to avoid cross-session SQLite locks |
| `application/identification_service.py` | Persists lookup facts before evaluating candidates, checks the best-scoring deduplicated AcoustID recording IDs adaptively, stops at the strong-confidence threshold, and otherwise exhausts the bounded candidate set |

- Desktop startup terminalizes abandoned identification runs, attempts and provider jobs as
  retryable failures, refreshing only the still-current inventory projection.
- MusicBrainz read lookups are unauthenticated. AcoustID lookups use the configured application
  API key and the user API key stored at `keyring:beatneat/acoustid-user`. The two are compared
  only as hashes in memory (`providers/acoustid_keys.py`), to name a swap without showing either.
- Missing credentials are blocked prerequisites; a valid empty response is no-match; mixed provider
  outcomes are partial. Retryable failures never fabricate candidates.
- Provider cache and normalized result payload validators reject credential-like keys recursively.
  Request summaries and logs never contain secret query or body values. Keep AcoustID fingerprint
  payloads out of general logs.

## Identification and Review boundaries

Discovery, ID3 inspection, fingerprinting, provider lookup, candidate evaluation, identification,
confidence, Review and mutation are separate stages. Never describe an earlier stage as a later
one.

- Candidate ranking stays conservative and explainable.
- Recording confidence and release (edition) confidence are separate concepts.
- Unresolved is preferable to unjustified confidence.
- Review reads persisted dossiers and records decisions; it never writes source files.

## UI and threading

**Workers and concurrency.**

- The Library table is bounded and SQL-sorted. Scans, fingerprint jobs and identification jobs run
  through Qt workers with short-lived sessions in the owning thread.
- Scope controls freeze while a Library lifecycle job is active. Public command handlers enforce
  explicit conflict sets; disabled controls are not the concurrency boundary.
- Identification is media-read-only and snapshot-checked, so one independent Review, artwork,
  duplicate, Activity or maintenance operation may run beside it, while scan, fingerprint and
  integrity work stay mutually exclusive.
- Launch-time settings are captured immutably.
- Shutdown and user cancel requests propagate into provider fan-out before `QThread` destruction is
  allowed, and terminal controls stay disabled until the `QThread.finished` cleanup releases the
  job's thread.
- Start every job with `ui.thread_lifetime.start_worker(thread, worker)`; never connect a
  `QThread`'s signals to its worker. The reason is in
  [Portability rules](testing-ci-release.md#portability-rules).

**Workspaces.**

- The global activity strip lives outside the workspace stack; its Activity button opens the
  Activity workspace (the former recent-job drawer is a tab of Activity's journal).
- Navigation is Home, Library, Review, Duplicates, Tools, Activity, Analytics, Settings and
  Documentation, on `Ctrl+1` through `Ctrl+9`, from `ui/navigation_map.NAV_ENTRIES`; name
  workspaces with `Workspace`, never a row number. Research opens contextually from Library and
  Review and is hidden from the navigation rail; Documentation's row (0.8.61) and
  `MainWindow.show_documentation` both open it through `NavigationController.go_to_workspace`.
- Home and the Review badge use `ReviewQueueController.to_decide_count()`. The Apply count
  stays separate. The activity strip follows worker identity through shutdown. Full Auto
  binds its Activity and Undo actions to the operation ID returned by that run.
- A job's completion point calls `self.shell.announce(...)` (`ui/shell_wiring.py`) with the
  past-tense title, the detail, View and, after a write, the existing Undo slot. Errors keep their
  banners and dialogs.
- Scan operations stay Library actions; do not reintroduce a standalone Scan Queue page.
- Duplicates and Activity are bounded, paged evidence workspaces. Their write controls (recoverable
  duplicate removal and its Undo in Duplicates; the Undo of file, filename, bulk file and artwork
  transactions and the recovery actions in Activity > All journal entries) go through the same confirmed, journaled
  services as automation.
- Exact-byte duplicate verification runs in a cancellable worker, revalidates live source identity,
  reads at most 256 current candidates, and persists no derived hash.

**Documentation, identity and subprocesses.**

- Documentation is a separate runtime workspace with `F1` context routing and no contributor
  design-spec surface. Navigation icons are packaged SVG assets.
- `ui/documentation_workspace.py` is the single source for user-facing function reference copy and
  deep links. Control hover help stays concise and never claims unavailable behavior.
- The Windows bootstrap assigns `DanTheRealMan.MP3Cleaner` as the explicit shell application
  identity; the QApplication, the main window and the taskbar resolve the packaged
  `assets/beatneat-icon.svg` brand icon.
- Local `fpcalc` and other tool subprocesses keep `CREATE_NO_WINDOW` on Windows.

## Repository and secret boundaries

- Do not commit `.env`, databases, logs, caches, virtual environments, screenshots, coverage
  reports or generated runtime data.
- Keep synthetic fixtures legal and minimal.
- Never place raw credentials in source, tests, snapshots, docs, logs, cache payloads, normalized
  provider results, commits or review output.
- Do not run live provider tests in CI.
- Never add a source-file mutation path without preview, backup, verification, a journal and Undo.
