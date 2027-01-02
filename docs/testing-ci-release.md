# Testing, CI, Graphify, packaging and release

This page is the operational reference for verifying and delivering BeatNeat: the test and
quality stack, the local command ladder, the gates CI enforces, the self-hosted Linux runners, the
Graphify corpus, building and verifying release artifacts, the release process, the measurement
scripts and user acceptance testing (UAT). It is written for contributors, reviewers and release
maintainers. Commands run from the repository root in Git Bash or another POSIX-compatible shell
unless a block is marked `powershell`.

> [!IMPORTANT]
> `pyproject.toml`, `.github/workflows/ci.yml` and the scripts under `scripts/` are the source of
> truth for every command, threshold and timeout on this page. When they disagree with this page,
> they win; fix the page in the same change.

Back to the [documentation index](README.md).

## Contents

- [Quick start](#quick-start)
- [Test and quality stack](#test-and-quality-stack)
- [Environment isolation](#environment-isolation)
- [Local command ladder](#local-command-ladder)
- [Suite layout and lanes](#suite-layout-and-lanes)
- [Migration verification and SQLite portability](#migration-verification-and-sqlite-portability)
- [Linux CI runners](#linux-ci-runners)
- [GitHub Actions pipeline](#github-actions-pipeline)
- [Graphify workflow](#graphify-workflow)
- [The guided installer](#the-guided-installer)
- [Build and artifact verification](#build-and-artifact-verification)
- [Release process](#release-process)
- [Measurement and benchmark scripts](#measurement-and-benchmark-scripts)
- [Current release artifacts](#current-release-artifacts)
- [UAT matrix](#uat-matrix)
- [Evidence rules and common pitfalls](#evidence-rules-and-common-pitfalls)

## Quick start

```bash
uv sync --frozen
uv run pytest -q -p no:cacheprovider tests/test_bootstrap.py
uv run --extra plugins python scripts/run_test_matrix.py --tier fast
```

Then climb the ladder as far as the change needs. Only the last two rungs are release evidence.

| Rung | Command | What it proves |
|---|---|---|
| 1. Focused | `uv run pytest -q -p no:cacheprovider path/to/test_file.py::test_name` | The changed behavior; feedback, not evidence |
| 2. Fast matrix | `uv run --extra plugins python scripts/run_test_matrix.py --tier fast` | The parallel-safe unit and integration lanes |
| 3. Static gates | See [Static and dependency gates](#static-and-dependency-gates) | Format, lint, types, lock, compile, security |
| 4. Full matrix | `uv run --extra plugins python scripts/run_test_matrix.py --tier full --jobs 2` | Every test once, branch coverage gates, next timing baseline |
| 5. CI | Push, then a green run whose `headSha` is the candidate | The same plan on the Linux runners, plus artifact proof |

## Test and quality stack

| Concern | Tool and policy |
|---|---|
| Test runner | pytest 9.x (security floor 9.0.3), pytest-xdist parallel lanes, deterministic duration-balanced case sharding |
| pytest options | `--strict-config --strict-markers -ra`, `testpaths = ["tests", "examples/plugins"]`, `pythonpath = ["."]`, `qt_api = "pyside6"` |
| Coverage | pytest-cov 7 and Coverage.py in branch mode with the [subprocess patch](https://pytest-cov.readthedocs.io/en/latest/subprocess-support.html) over `beatneat` (migrations omitted); minimum 85.0 % statements, 67.0 % branches and 81.5 % combined |
| Qt/UI | pytest-qt with `QT_QPA_PLATFORM=offscreen` in automation; stateful cases stay single-process. A drawing error caught by widget_painter fails the pytest phase that triggered it. |
| Per-test timeouts | pytest-timeout: 180 s, passed as `--timeout=180` by CI and the matrix runner; 480 s for the million-entry discovery memory proof and for every test marked `migration_round_trip` |
| Hang evidence | With `faulthandler_timeout = 600`, a C-level watchdog dumps every thread's stack after 600 s. Shards have a 90-minute ceiling locally and a 120-minute job limit in CI, except for 240 minutes for serial Qt. |
| Timing evidence | JUnit per-test durations, `--durations=50 --durations-min=0.10` slowest-test summaries |
| Unit and integration | Temporary SQLite databases, synthetic media, provider doubles |
| Performance | Bounded discovery, duplicate, inventory and cache-prune scale proofs (marker `performance`) |
| Formatting and lint | Ruff format and Ruff check (line length 100, target Python 3.12, rule sets `E F I B UP SIM RUF`) |
| Types | mypy strict on `src` (`strict = true`, `platform = "win32"`, `warn_unreachable`) |
| Security | Bandit on `src`; pip-audit against the exported locked runtime requirements |
| Packaging | uv with Hatchling 1.33.0, Core Metadata 2.4 for the wheel and sdist, strict Twine 6.2.0 metadata checks |
| Artifact identity | `scripts/verify_release_artifacts.py` compares the archives to an exact Git tree |
| Release evidence | `scripts/generate_release_evidence.py`: SHA-256 checksums, CycloneDX 1.6 SBOM, SLSA v1 provenance |
| Windows bundle | PyInstaller 6.22.3 and Inno Setup 6 (`scripts/build_windows.py`) |
| Architecture corpus | Graphify (`graphifyy==0.9.26`, `tree-sitter==0.25.2`): optional, built locally (manifest, JSON, Markdown and HTML), never tracked |

The markers are registered in `pyproject.toml`; `--strict-markers` rejects any other.

| Marker | Meaning |
|---|---|
| `allow_loopback` | Allows in-process loopback clients without external network calls |
| `allow_unix_ipc` | Allows private status tests to connect and send on Unix stream sockets. IP connections and sends stay blocked. |
| `performance` | Slow scale proofs under `tests/performance`; deselect with `-m "not performance"` |
| `real_migrations` | Runs the packaged Alembic upgrade and downgrade chain instead of the schema template |
| `migration_round_trip` | A full Alembic upgrade/downgrade round trip; 480 s timeout (`tests/conftest.py`) |

Test counts grow with every release. The coverage percentages and the behavioral requirements are
the policy, never a test count: read counts from discovery output (`scripts/ci_test_plan.py
--summary`, pytest's collection) instead of preserving them as assertions.

Desktop workflow tests can deliver a Qt timer tick directly and hold worker results until the
test reaches the operation under review. Assert the resulting row order, callbacks and thread
ownership. Use timeouts to diagnose missing results. The measurement scripts still record
elapsed time for performance checks.

### Check directory order once per release

Run the unit tests once with the [reverse scan plugin](../scripts/reversed_scan.py) from
the repository root. It makes `os.scandir` and `os.listdir` return entries in descending
filename order for this pytest session. This also exercises `Path.iterdir()` and
`Path.glob()`. Ordinary runs keep the filesystem's own order.

```bash
uv run --frozen --extra plugins python -m pytest -p scripts.reversed_scan -p no:cacheprovider -q tests/unit
```

For a failure, repeat the affected test with and without `-p scripts.reversed_scan`.
If the operation returns songs in library order, sort the fixture by `inventory_id`
before checking positions. A filename or the order in which a test creates files cannot
predict that number.

## Environment isolation

Agent hosts and IDEs may inject `PYTHONPATH`, `PYTHONHOME`, an unrelated `VIRTUAL_ENV` or
`PYTEST_DISABLE_PLUGIN_AUTOLOAD`. A fresh virtual environment is not isolated while those variables
remain. For canonical evidence in Git Bash:

```bash
env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV -u PYTEST_DISABLE_PLUGIN_AUTOLOAD \
  uv run pytest -q -p no:cacheprovider
```

- Use a temporary `UV_CACHE_DIR` for immutable or exact-tree audits when the normal cache could
  introduce untracked files.
- Never place test caches, databases, logs, backups, artifacts or virtual environments inside an
  exact-tree export unless the workflow explicitly excludes and inventories them.
- `tests/conftest.py` defaults `QT_QPA_PLATFORM` to `offscreen` and the Plex poster re-check delay
  (`BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS`) to `0`; a test that needs the delay opts in.
- On Windows, pytest defaults `OPENBLAS_NUM_THREADS` to `1` before importing NumPy to limit
  memory reserved per worker. An explicit thread count takes precedence.
- Each test using a fresh database clone releases its idle SQLite connections at teardown.
  Tests using `tests.trim_songs.song` mark their module with
  `pytest.mark.usefixtures("trim_song_cache")`. The generator keeps three recent songs
  and releases them when the module finishes. Regenerating a song gives identical samples.
- A test that saves a nondefault `worker_processes` setting uses the `temporary_worker_limit`
  fixture or restores the automatic setting itself. Teardown fails a test that leaves an
  override behind and clears it before the next test, even when the worker cap hides the change.
- Replacement-copy tests probe recycle folders inside pytest's temporary data. Tests of recycle-bin
  discovery create synthetic bins there and can supply their own directory probes.
- Give each scratch directory an owner. Use pytest's temporary paths for test files and comparison
  screenshots. Helpers that finish inside one call can use a temporary directory context.
  The synthetic inventory helper closes its SQLite engine before removing its folder.
- Pytest gives the process, its local workers and their subprocesses a private system temp root.
  The session fails if a directory survives teardown there, names the creating test when known,
  and attempts to remove the root. Pytest's `tmp_path` retention and `--basetemp` still apply.

> [!CAUTION]
> Tests enforce network isolation by default. Never weaken that fixture to make a provider test
> pass. Provider contract tests use normalized synthetic responses; live endpoint checks are opt-in
> UAT and never release-CI dependencies.

Writable tests use temporary synthetic MP3 files; production media is read-only. Never copy user
media, application databases, absolute private paths, provider credentials or raw provider payloads
into the repository or CI artifacts.

## Local command ladder

### Focused feedback

```bash
uv sync --frozen
uv run pytest -q -p no:cacheprovider tests/test_bootstrap.py
uv run pytest -q -p no:cacheprovider path/to/test_file.py::test_name
QT_QPA_PLATFORM=offscreen uv run pytest -q -p no:cacheprovider tests/ui
```

Run the smallest affected test first, then its file or subsystem. Before submitting a candidate,
run `uv run pytest tests/unit -n 6`, the affected UI test files, and the standing checks in
[the agent guide](../AGENTS.md#quality-gates). The release team runs the full matrix. Add
`-m "not performance"` to a quick local run.

### Matrix runner

`scripts/run_test_matrix.py` keeps the lane boundaries and duration balancing of GitHub Actions:

```powershell
# Parallel-safe unit and integration feedback only:
uv run --extra plugins python scripts/run_test_matrix.py --tier fast

# Run every test once, combine branch coverage and prepare the next timing baseline.
uv run --extra plugins python scripts/run_test_matrix.py --tier full --jobs 2
```

| Flag | Values | Default | Effect |
|---|---|---|---|
| `--tier` | `fast`, `full` | `fast` | `fast` runs the four unit shards and integration for feedback without coverage. `full` runs all twelve shards, the performance proofs, coverage and timings. |
| `--jobs` | 1 to 8 | the CPU count, at most 2 | Limit concurrent shards. The separate performance process can run alongside them. |
| `--output-dir` | a path | `dist/test-evidence` | Where the disposable evidence goes |

With one or two slots, the runner starts at most one shard from each of two groups.
The first group runs unit parts followed by stateful shards. The second runs integration
followed by Qt shards.

With `--jobs 3` through `--jobs 8`, any eligible shards can run together. The fast tier has
five shards. A full run with `--jobs 8` starts eight of the ten shards that may begin: the four
unit shards, integration and three Qt shards. The fourth and fifth Qt shards take the first
slots that free. Each Qt or stateful shard still uses one process.

When you specify `--jobs`, the runner prints a memory reminder. Allow several GiB for each
concurrent shard including its pytest workers. Reduce `--jobs` if memory runs low. The
[CI runners](#the-test-shards-matrix) keep their own limits.

How a run works:

1. The runner validates the lane plan (`scripts/ci_test_plan.py`), clears `PYTHONPATH`,
   `PYTHONHOME`, `VIRTUAL_ENV` and `PYTEST_DISABLE_PLUGIN_AUTOLOAD`, and sets
   `QT_QPA_PLATFORM=offscreen` and one `COVERAGE_FILE` per shard.
2. Each shard runs `-m "not performance"` with `--timeout=180`, the duration summaries, its own
   JUnit file, the shard plugin (`-p scripts.ci_shard_plugin`) and `-q -p no:cacheprovider`.
   Stateful shards always wait for every unit part to finish, even after a unit failure.
   Only unit and integration use xdist, with the same
   [file lists and worker counts as CI](#the-test-shards-matrix).
3. In the full tier, the `performance` proofs (`-m performance`, their own JUnit and coverage files)
   start once every parallel shard has passed, beside the serial stateful and Qt tail, on one
   worker beyond `--jobs`. This process collects only `tests/performance/` so unrelated test
   imports cannot consume its peak-memory budget. The ordinary shards reject performance
   markers outside that directory before deselecting them. Every test still runs exactly once.
4. The full tier checks for a fresh, nonempty JUnit and coverage pair from each of the twelve
   shards and the performance process. It passes those paths explicitly to the reporting tools
   so files left by other runs cannot add cases. It combines coverage (`coverage combine --keep`),
   prints the report and writes `coverage.json`. It then enforces the gates with
   `scripts/verify_coverage.py` and writes `ci-test-durations-next.json`.

The evidence folder holds, per shard, `test-files-<shard>.txt`, `junit-<shard>.xml`,
`pytest-<shard>.log` and `.coverage.<shard>`, plus the combined `coverage.json` and
`ci-test-durations-next.json`. See [`development.md`](development.md#fast-and-full-test-runs) for
typical run times and the xdist notes.

**A shard that hangs.** CI and the local matrix use `--timeout-method=thread` for the serial Qt
shards. An alarm on the GUI thread can interrupt a Qt callback while coverage holds its data
lock. The next callback then waits for that same lock. A separate timer thread prints the thread
stacks and ends the shard with a failure at the test's deadline. The remaining tests in that
shard do not run, and the interrupted process may leave no JUnit or coverage file. The runner
prints the interrupted test and the selected files that had yet to start in that process.
For Qt in CI, the log also lists the planned file ranges before the first batch starts.
The timer needs the GIL, so a test blocked in C++ with the GIL held still needs the watchdog.

- `faulthandler_timeout = 600` in `pyproject.toml` makes pytest's C-level watchdog dump every
  thread's stack into the shard log after 600 s. The dump does not end the process because
  faulthandler's exit hangs a Windows process whose GIL is held.
- Each pytest process of a matrix shard records the test it runs in
  `current-test-<shard>-<worker>.txt` beside the JUnit file (`--ci-current-test-file`).
- If a worker crashes, the summary counts files with no results and files with partial
  results. It names the worker and says whether pytest replaced it. The shard still fails
  when a replacement finishes all remaining tests. Before collection the count is unknown.
- After a dump, the runner stops a shard once a current test has exceeded both its own timeout
  and the 600 s watchdog budget, with an extra 120 s grace period. The 90-minute shard limit
  still applies. The runner kills the process tree and records the active tests in the log.

### Static and dependency gates

| Gate | Command | In CI |
|---|---|---|
| Format | `uv run ruff format --check .` | yes |
| Lint | `uv run ruff check .` | yes |
| Types | `uv run mypy --strict src` | yes (`uv run mypy src`; `strict = true` in `pyproject.toml`) |
| Lock freshness | `uv lock --check` | local and release gate |
| Byte-compile | `uv run python -m compileall -q src tests` | local and release gate |
| Source security | `uv run bandit -q -r src` | yes |
| Dependency audit | the export and `pip-audit` below | yes |
| Bundled SQLite package | `uv run python scripts/check_sqlite_package.py --check` | yes, with `--warn-only` |

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy --strict src
uv lock --check
uv run python -m compileall -q src tests
uv run bandit -q -r src
```

Export the locked runtime environment before the dependency audit, as CI does:

```bash
uv export --frozen --no-dev --no-emit-project --format requirements-txt \
  --output-file audit-requirements.txt
uv run pip-audit -r audit-requirements.txt
rm audit-requirements.txt
```

> [!WARNING]
> Never audit the unconstrained host environment as release evidence.

### Full behavior and coverage

Canonical behavior run:

```bash
env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV -u PYTEST_DISABLE_PLUGIN_AUTOLOAD \
  uv run pytest -q -p no:cacheprovider
```

Branch-enabled coverage run (`coverage.xml` and `coverage.json` are Git-ignored):

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q -p no:cacheprovider \
  --cov=beatneat --cov-branch \
  --cov-report=term-missing:skip-covered --cov-report=xml:coverage.xml \
  --cov-report=json:coverage.json
uv run python scripts/verify_coverage.py coverage.json
```

`scripts/verify_coverage.py` reads Coverage.py's statement, branch and combined percentages
independently and fails closed on a malformed report. Its defaults are the gates; override them
only for an experiment with `--minimum-statements`, `--minimum-branches` and `--minimum-combined`.
Never substitute pytest's pass count or report only one percentage.

CI executes every collected test exactly once across an exhaustive, disjoint shard plan. Every
shard supplies its own pass/fail evidence, JUnit per-test durations and branch-coverage data; the
quality job combines every coverage data file before it enforces the three thresholds. That is
equivalent evidence without a separate full-suite behavior run and coverage run.

**Timing baselines.** Private and local runs use `.github/ci-test-durations.json`.
Public runs use `.github/ci-public-durations.json`. The initial public weights come from
the 0.9.12 desktop and automation JUnit reports, including the elapsed time of failed tests.
The stateful reports were unavailable, so those groups retain the private weights.

- The shard plugin assigns cases by longest processing time first, with stable tie-breakers.
  In CI each Qt shard reads the same ordered file batches and balances cases within each batch.
  The local matrix balances the whole Qt lane, so individual cases can land in different shards.
  The public workflow uses eleven Qt groups. Private and local runs keep five.
  Qt balances tests with recorded times first. It then spreads new tests in file order,
  using a stable hash within each file. Each gets the mean measured time for the selected Qt
  tests, so quick parameter checks and slower window tests both contribute to the estimate.
  Other lanes use the median for untimed cases and sort them alongside timed cases.
- The plugin runs after `-m` and `-k` deselection, so a test another lane runs never counts toward
  this shard's balance.
- Without a baseline (`--ci-shard-durations` empty) cases are assigned by a stable SHA-256 hash of
  the node ID. A named baseline that cannot be read or fails validation (schema version 1, every
  entry between 0 and 3,600 s) stops the run with a usage error instead of dropping tests.
- `scripts/ci_test_timings.py` smooths each new duration into the previous one (weight 0.35 for
  the new run). The combined evidence artifact includes `ci-test-durations-next.json`; after you
  review a successful representative run, copy it over the checked-in baseline in a normal
  development commit.
- To fill gaps in Linux desktop timings from Windows, use finished reports and match the
  full test names, including parameters. Divide the total Linux time for the shared tests
  by their total Windows time. Multiply the other Windows times by that ratio. Keep the
  Linux measurement wherever both exist. Leave new cases without a measurement for the
  planner to distribute. Timings help divide the work. They never count as a test pass.
- **Single-pool evidence stays on the runners' PC.** The eight self-hosted runners of a pool share that PC's
  Docker volume `ci-evidence`, mounted at `/ci-evidence` (`CI_EVIDENCE_ROOT` in the workflow); a
  run stays in one pool ([Runner pools](#runner-pools)). Each lane keeps its
  JUnit and `.coverage.SHARD` files in `/ci-evidence/<repository id>/<run id>/shards/<shard>`
  (a rerun of the lane replaces them). The quality job reads them from there and keeps the
  combined evidence in `.../<run id>/combined`. It also deletes runs older than 7 days.
  GitHub's artifact storage is used only as a fallback, by a lane whose runner has no volume
  (artifact `test-evidence-SHARD`, 3 days; `combined-test-evidence`, 7 days).
  - The reason: artifacts count against the account's Actions storage, 0.5 GB a month on the
    current plan. In November 2026, 90 days of shard evidence (2.2 GB) used it up. Uploads then
    failed until the month's allowance reset, even after every artifact was deleted.
  - To read a run's evidence, list the volume from a runner container, for example:
    `docker exec gha-runner-1 ls /ci-evidence/<repository id>/<run id>/combined`.

The same result can be rebuilt from downloaded JUnit files:

```powershell
$junit = Get-ChildItem .\test-evidence\junit-*.xml | ForEach-Object FullName
uv run python scripts/ci_test_timings.py @junit `
  --previous .github/ci-test-durations.json `
  --output .github/ci-test-durations.json `
  --source "reviewed CI run <run-id>"
```

Timing data contains test node IDs and seconds only. It never includes production media,
application state, credentials or provider payloads.

### Generated references and release hygiene

| Check | Command | Guarded by |
|---|---|---|
| Operation reference in `docs/automation.md` | `uv run python scripts/operation_reference.py --write` (`--check` fails when stale) | `tests/unit/automation/test_v0769_interface_parity.py` |
| "Settings in detail" in `docs/business-logic.md` | `uv run python scripts/settings_details.py --write` (`--check` fails when stale) | `tests/unit/test_setting_details.py` |
| The data dictionary in `docs/data-model/` | `uv run python scripts/data_dictionary.py --write` (`--check` fails when stale or when a table or column has no description) | `tests/unit/test_data_dictionary.py` |
| Release labels | `uv run python scripts/release_labels.py --check` checks version labels and the README notice. Run `--write` after a version or stage change. | `tests/unit/automation/test_v0769_interface_parity.py` |

- Regenerate the operation reference after changing an operation, a typed tool, a route or a
  catalog flag.
- `tests/unit/test_setting_details.py` requires a `SettingDetails`
  (`src/beatneat/ui/setting_details`) for every `UserSettings` field, names each missing field,
  and keeps the generated block current.
- The interface parity test derives every check from code: the catalog, the dispatch read by
  `scripts/operation_reference.py`, the MCP tool schemas, the OpenAPI document and the documents.
  Its release-hygiene checks require:
  - no "(unreleased)" label at or below the `pyproject.toml` version, in the documents or in the
    Python sources (`src`, `scripts`: capability, setting and documentation strings, docstrings and
    comments, including a label split across string literals);
  - the top `CHANGELOG.md` heading, the README's current development version,
    `docs/project-status.md` and `uv.lock` agree with `pyproject.toml` (unreleased versions newer
    than it may stack above it in the changelog);
  - the interface change log in `docs/automation.md` is newest first and has an entry for every
    release of the series it tracks.
- The public stage comes from `RELEASE_STAGE` in `src/beatneat/__init__.py`. To retire the
  notice, clear that string and run `uv run python scripts/release_labels.py --write`.
  About reads it directly. Use `scripts.release_labels.release_notice` with the full URL of
  SUPPORT.md for the GitHub release body. An empty result omits the notice. Keep the
  package version numeric and leave earlier release notes unchanged.
- `scripts/release_labels.py --write` drops every such label of a released version in one step in
  `src`, `scripts`, `docs`, `README.md` and `CHANGELOG.md` (the tests keep stale examples on
  purpose). The version stays: "X.Y.Z (unreleased) part B" becomes "X.Y.Z part B". Without an
  option it only lists the labels; `--version` checks against another version than
  `pyproject.toml`'s.
- `tests/unit/test_documentation_contract.py` fails when a `UserSettings` field is missing from the
  in-app settings reference or `docs/business-logic.md`, when an automation operation is missing
  from `docs/automation.md`, when a documentation link, anchor, icon or diagram does not resolve,
  or when a diagram uses a colour outside the themeable design tokens.
  `tests/ui/test_documentation_workspace.py` renders the rich documentation in both themes and
  checks that every documented Settings control exists on its tab and opens from a link.

### Final diff checks

```bash
git diff --check
git diff --stat
git status --short
```

Review the full diff. A passing suite does not excuse stale documentation, generated graph drift,
unintended lockfile changes, secrets or unrelated formatting.

## Suite layout and lanes

| Folder | Covers |
|---|---|
| `tests/unit` | Validation boundaries, naming, provider parsers and transport, audio adapters, transaction planning and execution, UI-independent policies, CLI and configuration, artifact verification |
| `tests/integration` | SQLite migrations, repositories and triggers; scan, fingerprint and identification composition; Review snapshots; file and artwork transaction events; projection; crash recovery; settings; cohort and duplicate services |
| `tests/ui` | Main-window workflows, accessibility and pointer targets, provider and artwork workers, cancellation, stale callbacks, dialogs, Apply/Undo and thread lifetime at shutdown |
| `tests/performance` | Bounded discovery, duplicate paging and verification, inventory paging and cache-prune scale; every module carries the `performance` marker (`tests/unit/test_run_test_matrix.py` enforces it) |

`scripts/ci_test_plan.py` assigns every `tests/**/test_*.py` and
`examples/plugins/*/tests/test_*.py` file to exactly one lane. The `--check` option rejects
duplicate, missing or unexpected files and empty lanes or unit parts.

| Lane | Files | Runs as |
|---|---|---|
| `serial-qt` | everything under `tests/ui/` | 5 shards, one pytest process at a time per shard |
| `serial-stateful` | `tests/performance/` and every file whose name contains a stateful marker (`STATEFUL_MARKERS`: `migration`, `recovery_`, `database`, `file_transaction`, `release_artifact`, `uat_seed` and others) | 2 single-process shards |
| `parallel-integration` | the rest of `tests/integration/` | 1 shard, 2 xdist workers |
| `parallel-unit` | everything else | 3 disjoint parts with 2, 2 and 3 xdist workers; the automation part runs as 2 case shards |

```bash
uv run python scripts/ci_test_plan.py --check --summary
uv run python scripts/ci_test_plan.py --lane parallel-unit --shard unit
uv run python scripts/ci_test_plan.py --lane parallel-unit --shard unit-automation-1
uv run python scripts/ci_test_plan.py --lane parallel-unit --shard unit-automation-2
uv run python scripts/ci_test_plan.py --lane parallel-unit --shard unit-rest
```

`--summary` counts files per lane and unit shard. `--check` also requires that the shards
of each file list (a unit part or a serial lane) carry case indices 0 to count - 1 exactly once,
so every collected case runs in exactly one shard. Use `--lane` for a file list, one path per
line. For `parallel-unit`, select exactly one `--shard`. The split happens after the serial
rules and before pytest imports tests. Each worker collects only its part, in lane order.

- `unit` contains the application and audio folders under `tests/unit/` and the example plugins.
- `unit-automation` contains `tests/unit/automation/`, including its subfolders. It runs as
  `unit-automation-1` and `unit-automation-2`. Both collect the whole list, and
  `--ci-shard-index`/`--ci-shard-count` keep cases 1 and 2 of 2, balanced by the recorded times
  as in the serial lanes. As one shard, its two Linux workers held 3.4 GiB of a 5 GiB slot,
  and it took 64 of the local matrix's 82 minutes.
- `unit-rest` contains every remaining unit file, including bootstrap and new folders.

When changing the split, install the plugin extra and compare the file and pytest
`--collect-only` node ID lists with the original `plan(root)["parallel-unit"]` list. Check
both counts and identities, including parameter sets, and require empty intersections.

## Migration verification and SQLite portability

### A new schema revision

1. Test fresh bootstrap to the new head.
2. Create or upgrade a database at the previous head.
3. Upgrade to the new head and assert the data, backfill and trigger behavior.
4. Downgrade to the previous head.
5. Re-upgrade and assert the same head and the required triggers: the migration's own, and
   `db/required_triggers.REQUIRED_TRIGGERS` for the whole head
   (`tests/unit/db/test_v08xaf_required_triggers.py` fails on a missing, unnamed or misplaced
   trigger of a fully migrated database). A migration that rebuilds a table recreates every
   trigger the list names for it; rebuilding `inventory_records` recreates
   `trg_cover_facts_stale_identity`.
6. Exercise repositories and direct malformed SQL for every safety invariant.
7. Update the bookkeeping:
   - the schema head and revision count in the guides and `AGENTS.md` (177 revisions to
     `0213_duplicate_entries`), plus `packaged_revision()` in `installer/native_backup.py`;
   - `_SUPPORTED_SCHEMA_REVISIONS` in `src/beatneat/application/diagnostics.py`;
   - `_REAL_MIGRATION_MODULES` in `tests/conftest.py` for the new migration test module;
   - `REQUIRED_TRIGGERS` in `src/beatneat/db/required_triggers.py` for a trigger added,
     renamed or removed.

> [!CAUTION]
> Never alter a migration included in a published wheel or sdist. A migration test that only
> exercises a fresh database is insufficient. The one exception is a shipped migration that no
> supported SQLite could run at all (see the `RAISE` rule below).

### Test databases

- **Template clone.** Ordinary tests clone one empty, fully migrated SQLite template per pytest
  worker instead of replaying the whole chain for every temporary database. The autouse policy
  lives in `tests/conftest.py`. A clone is test data only, keeps no rows from another test, and is
  never used by the application runtime.
- **Real migrations.** Every module that verifies fresh bootstrap, upgrade, downgrade, data
  backfill or schema compatibility is listed in `_REAL_MIGRATION_MODULES`, automatically marked
  `real_migrations`, and runs the packaged Alembic chain. Strict marker tests and
  `tests/unit/test_database_template_policy.py` protect the boundary.
- **No fsync.** Test databases run `PRAGMA synchronous=OFF`; production keeps SQLite's default.
  Alembic commits each DDL statement, so the flushes made one packaged upgrade take about ten
  times longer, and round trips approach the per-test timeout on the Linux runners. Durability
  across an operating-system crash is never under test.
- **Round trips.** A `migration_round_trip` test's first upgrade of an empty database copies a
  per-process template that the real chain built once for that revision; every later upgrade and
  downgrade runs the real migrations. The 480 s round-trip timeout stays as a margin.

### SQLite portability

**Minimum SQLite: 3.37.2** (`db/sqlite_library.MINIMUM_SQLITE_VERSION`, re-exported as
`db/engine.MINIMUM_SQLITE_VERSION`).

| Where | Python's own SQLite | Bundled SQLite (pysqlite3 0.6.2) |
|---|---|---|
| Linux CI runners (Python 3.12.10 from `actions/setup-python`, linking Ubuntu 22.04's libsqlite3) | 3.37.2 | 3.54.1 |
| Windows Python 3.12.10 and the packaged application | 3.49.1 | 3.54.1 |

A local Windows run therefore never proves the schema on the oldest library.

Rules for SQL in migrations, triggers, raw `text()` statements and tests:

- A `RAISE(ABORT|FAIL|ROLLBACK, ...)` message is one string literal. Put the details in the literal
  per branch, in a CHECK, or in a separate SELECT. An expression as RAISE's message needs SQLite
  3.47.0, so on 3.37.2 every database set-up fails with `sqlite3.OperationalError: near "||":
  syntax error`.
- No syntax or built-in function newer than the minimum: `->`/`->>` and `unixepoch()`/`format()`
  (3.38), RIGHT/FULL JOIN and `IS DISTINCT FROM` (3.39), `unhex()` (3.41), `octet_length()`/
  `timediff()` (3.43), `concat()`/`concat_ws()`/`string_agg()` and `ORDER BY` inside an aggregate
  (3.44), JSONB functions (3.45), `json_pretty()` (3.46), `if()` (3.48), `unistr()` (3.50). Math
  functions (`ln`, `pow`, `floor` ...) are optional at compile time.
- A newer built-in the code cannot do without gets a Python fallback under the same name in
  `db/engine.SQLITE_FUNCTION_FALLBACKS`. Today that is `octet_length`, used by the
  database-retention measurements and installed only on a library older than 3.43.

Migration `0067_operation_runs` writes `operation_runs_update_guard` as one branch with a literal
message per illegal transition, and `0075_portable_guards_indexes` drops and recreates the trigger
with that SQL, so databases that ran the earlier expression form converge on it. The guard decides
exactly as before.

`tests/unit/db/test_v0794_sqlite_portability.py` enforces these rules statically: every string
constant of `src`, `tests` and `scripts`; the triggers of a fully migrated database; the fallbacks;
and that the shards of `.github/workflows/ci.yml` equal `scripts/run_test_matrix.TEST_SHARDS`.

<details>
<summary>Run the tests against an older SQLite on Windows</summary>

Without installing anything:

1. Put a copy of the interpreter's `DLLs\_sqlite3.pyd` and an older x64 `sqlite3.dll` (another
   local Python's) in one folder.
2. Point `PYTHONPATH` at that folder. The extension module is found there first and loads the
   `sqlite3.dll` beside it.
3. Check which library is in use, then run the migration tests or a whole lane with
   `BEATNEAT_SQLITE_LIBRARY=python`:

   ```powershell
   uv run python -c "import sqlite3; print(sqlite3.sqlite_version)"
   ```

Example: an expression-form `RAISE` message fails on SQLite 3.46.0 with the same `near "||"` error
as on the runners.

</details>

### The bundled SQLite in tests

The process's SQLite library is chosen once (`db/sqlite_library.py`): the bundled pysqlite3 unless
`BEATNEAT_SQLITE_LIBRARY=python` or the database folder's `sqlite-library.json` says otherwise.

- CI's test jobs set `BEATNEAT_SQLITE_LIBRARY: bundled`, and the step *Report the SQLite library*
  prints both the bundled version and Python's own.
- The unit shard adds the step *Python's own SQLite (fallback floor)*. It runs the portability
  scan, the 0075 migration test and the SQLite library tests with
  `BEATNEAT_SQLITE_LIBRARY=python` on the runner's libsqlite3 (3.37.2), so the fallback stays
  proven on the oldest supported library. The static scan keeps every SQL text within 3.37.2.
- The quality job runs `scripts/check_sqlite_package.py --check --warn-only`: a newer pysqlite3 on
  PyPI is a warning, not a failure. Without `--warn-only`, `--check` exits 1 when `uv.lock` is
  behind and 2 when PyPI cannot be reached.
- Tests never reach the network. The release monitor's tests use a fake transport and a locally
  built wheel (`tests/unit/application/test_v0795_sqlite_updates.py`); file-format compatibility
  is proven both ways in subprocesses (`tests/unit/db/test_v0795_sqlite_library.py`).
- Tests open raw connections with `sqlite_library.connect` and catch `integrity_error_types()`.

**Release step.** `uv run python scripts/check_sqlite_package.py --upgrade --sync` runs
`uv lock --upgrade-package pysqlite3` and `uv sync --frozen --all-groups` to pick the newest
pysqlite3 wheel set before a Windows build; `scripts/build_windows.py` runs it unless
`--keep-sqlite-package`. Verify the new package (maintainer, licence, Windows and Linux wheels for
Python 3.12) before you commit the lock.

## Linux CI runners

CI uses GitHub-hosted runners by default. The project can use its own runners only when
the repository is private, is not a fork, has a recognised `CI_RUNNER_POOL` and, for a
pull request, contains the source branch itself. The private desktop and Docker smoke
jobs skip any run that does not meet all four conditions.

| Repository | Runners | Evidence handoff | Fork pull requests |
|---|---|---|---|
| Public | GitHub-hosted `ubuntu-22.04` (free for public repositories) | Artifacts | Run the tests |
| Private with an eligible pool | Repository-scoped self-hosted Linux Docker runners in one or two pools of eight (see [Runner pools](#runner-pools)) | Shared volume; private artifacts for remote lanes in [split mode](#split-qt-across-two-hosts) | Skipped |
| Other private copies | GitHub-hosted `ubuntu-22.04` | Artifacts | Skipped |

Pull requests get read-only permissions. No workflow reads repository secrets and checkout
does not retain credentials. Each action is pinned to a full commit. Dependabot checks uv and
Actions monthly and groups the updates for each ecosystem.

On a GitHub-hosted runner the
test lanes first install the system packages the self-hosted image carries (step "Install the
system libraries (GitHub-hosted runner)": `ffmpeg`, `eatmydata` and the Qt runtime libraries), so
both kinds of runner execute the same tests on the same Ubuntu release. The rest of this section
describes the self-hosted runners.

- Each runner is a container of one image: the public `myoung34/github-runner` image on Ubuntu
  22.04 (jammy), plus the Qt runtime libraries and `ffmpeg`. Generated MP3 and M4A integration
  fixtures therefore execute in CI instead of being skipped.
- Each runner keeps its work directory (`/tmp/runner/work`) on its own volume. All eight share one
  host and one disk image.
- Jobs may run as root; the libeatmydata step uses `sudo -n` otherwise.

### Runner pools

A pool is eight runner containers on one PC, sharing that PC's `ci-evidence` volume. The primary
PC's pool carries the label `docker`; a second PC's pool carries `docker-laptop`. By default every
self-hosted job of a run (`already-tested`, the test lanes, the Linux desktop smoke and `quality`)
computes the same pool in its `runs-on`. The volumes are local, not a shared network drive.

The repository variable `CI_RUNNER_POOL` chooses the pool:

| `CI_RUNNER_POOL` | Runs go to |
|---|---|
| unset or unrecognised | GitHub-hosted runners |
| `docker` | the primary PC's pool |
| `docker-laptop` | the second PC's pool |
| `both` | alternating whole runs: even run numbers on `docker`, odd on `docker-laptop` |

- A rerun keeps its run number, and so its pool and its evidence volume.
- Change the variable only between runs, for example with
  `gh variable set CI_RUNNER_POOL --body both`. A rerun started after a change may land in the
  other pool and miss the evidence of the lanes it does not repeat.
- A pool with no online runner leaves its runs queued, so point the variable at the other pool
  while a PC is down.
- One run per pool at a time (0.8.62). The workflow's concurrency group is `tests-<pool>`, from
  the same expression, with `cancel-in-progress` off. Two runs on one pool at once exhausted
  that PC's WSL VM and abandoned every job of both. A run waits for the one before it.
  GitHub keeps one waiting run per group, so a newer run replaces a run still waiting on that
  pool, from any branch: start it again once the pool is free.
- The second PC's runners register with the label `docker-laptop` only. Until the variable sends
  runs there, they take no jobs.

Each self-hosted test job creates a private directory under `RUNNER_TEMP`. The SQLite fallback
and the main lane use separate pytest `--basetemp` directories there. After saving evidence,
the job runs cleanup even if a test failed. It removes its private directory and new
runner-owned `/tmp/qa-*` and `/tmp/mp3-cleaner-*` directories in that runner's container.
It leaves existing names and symbolic links alone. GitHub-hosted jobs use pytest's defaults.

The test job's userland:

| Tool | On the runners | Floor the code supports | Windows development matrix |
|---|---|---|---|
| Python | 3.12.10 (`actions/setup-python`, the actions/python-versions 22.04 build) | 3.12 | 3.12.10 |
| SQLite | tests run on the bundled pysqlite3 (3.54.1); Python's own is **3.37.2** (Ubuntu 22.04's libsqlite3, linked by setup-python's Python), used by the step *Python's own SQLite (fallback floor)* | 3.37.2 (`db/engine.MINIMUM_SQLITE_VERSION`) | the bundled pysqlite3 (3.54.1); Python's own 3.49.1 |
| ffmpeg | **4.4.2** (Ubuntu 22.04 package) | 4.4 | a current release (for example 8.x from winget) |
| fpcalc (Chromaprint) | absent: fingerprint tests that need it skip | optional | installed |
| Qt platform | `QT_QPA_PLATFORM=offscreen`; DejaVu fonts only (`fonts-dejavu-core`, a dependency of `libfontconfig1`) | | Windows |
| libeatmydata | installed by the workflow when the image lacks it, preloaded into the test processes | | not used |

**fsync on the runners (libeatmydata).** The shards share one disk image, so their flushes
queue behind each other: under full load a single `fsync` in a test can wait minutes, and tests
then reach the 180 s timeout inside `os.fsync`.

- The step *Install libeatmydata* installs the `eatmydata` package with apt when the image lacks
  it, and falls back to real fsync with a warning when it cannot.
- The test steps preload it (`LD_PRELOAD`), so `fsync` and `fdatasync` return at once in the test
  processes. As with `PRAGMA synchronous=OFF` for test databases, durability across an
  operating-system crash is never under test; the code still calls `os.fsync`, and an invalid
  descriptor still fails.
- The local Windows matrix keeps real flushes, so a Windows-only flush failure (a handle opened
  read-only) is still caught there.
- Adding `eatmydata` to the image's apt list saves the install on a fresh container.

### Split Qt across two hosts

For an isolated, non-default branch of a private non-fork repository, check both pools are
online, idle, using matching checkout paths and sharing a volume within each host. Confirm
artifact space and that `CI_RUNNER_POOL` is already `docker-laptop`. Coordinate exclusive
use of both PCs. Include `[dual-qt]` in the pushed head commit message to opt in. This
is not the `both` setting, which alternates whole runs. Other pushes, PRs, manual runs and
public CI retain normal routing. Never change the pool or slot settings during a run.

- The laptop runs Qt 2 and 4, integration, unit, stateful and quality. The primary PC runs
  Qt 1, 3 and 5. The integration/Qt matrix can offer all six jobs; named per-host queues
  retain waiting jobs and admit one test group per PC by default. The existing dependencies,
  worker counts, watchdogs, coverage floors and desktop smoke still apply.
- **Leave `CI_QT_TWO_SLOTS` unset** unless **both** pools meet the memory and serial
  proof requirements below. Only then may a maintainer set it to `verified`. An extra
  queue lets Qt share a host with another group. Each Qt process holds a volume lock
  across its batches. Admission requires 7 GiB available for one slot or 12 GiB for two,
  including a non-Qt peer. For overlap it also checks the visible 5 GiB no-swap runner
  limit. It cannot certify hidden parent limits. A limited slot needs 3 GiB headroom,
  discounting only inactive file cache. Admission times out after 30 minutes inside
  the existing job limit.
- Local evidence and combined results use `<repository id>/<run id>/attempt-N/` on the
  laptop volume. The primary PC transfers JUnit, hidden branch coverage and an identity
  manifest as private `dual-N-SHARD` artifacts (three days), retaining local failure
  diagnostics. The quality job checks all twelve reports, checkout paths, checksums,
  commit and attempt. Each Qt batch must report exactly its collected case assignment
  across the five groups. Combined fallback artifacts last seven days.
- Rerun **all jobs**, not just failed jobs, after a failed distributed attempt. Preserve
  failure evidence. Mixed attempts, different collections, partial reports, duplicates
  or a failed transfer must not be treated as a passing run.

### Private runner memory limits

Configure and verify limits on each Linux runner host before enabling two simultaneous jobs.
The workflow restricts concurrent jobs. The host must enforce the memory ceiling across each
job's descendants and file cache.

1. On a 16 GiB host, put the pool under one cgroup v2 parent with `memory.max` set to
   12 GiB (12,884,901,888 bytes) and `memory.swap.max` set to 0. Include the runner helpers,
   quality job and desktop smoke job in this budget.
2. Leave two runner slots active and park the other six. Set each active slot's
   `memory.max` to 5 GiB (5,368,709,120 bytes) and `memory.swap.max` to 0.
   That leaves 2 GiB for shared overhead within the parent. Check the cgroup membership
   of a job and its children and read back both levels of limits. Keep heavy jobs serial
   if the host cannot enforce the limits.
3. Test each shard separately on each pool first. Use a fresh job cgroup. Record memory in
   use separately from `memory.peak`, which includes file cache the kernel can reclaim under
   pressure. Sample `memory.current` and `memory.stat` together during the job. Record the
   host's working-set measure and how it treats cache. Check changes in `memory.events`,
   including `oom` and `oom_kill`, wall time, collected cases, JUnit and coverage.
4. Use 5 GiB per slot where memory in use stays below 3 GiB. A peak with cache near the
   limit alone does not mean the job ran out of memory. Require zero out-of-memory events,
   zero worker restarts and no lost or repeated cases. Try two slots only after each shard
   passes alone. Check both slot and pool measurements under overlap.
5. If memory in use is too high, lower the worker count or split the shard into further
   disjoint file lists and measure again. If automation exceeds the 120-minute CI or
   90-minute local limit, measure the repair tests as a separate sequential part.

The laptop's single-lane trials used the base17 runner image. The reported peak includes
file cache. In both runs that reached the 6 GiB limit, reported memory in use was 2.4 GiB.
No job was killed. These measurements precede the two-slot trial.

| Lane | Result | Minutes | Peak with cache |
| --- | --- | ---: | --- |
| Integration | 690 passed | 1.3 | 5.2 GB |
| Qt 1 / 2 / 3 / 4 | Passed | 48.5 / 47.7 / 44.3 / 39.4 | 4.9 / 4.3 / 4.6 / 4.5 GiB |
| Stateful 1 / 2 | Passed | 7.0 / 8.0 | 3.6 / 6.0 GiB |
| Unit part 1, two workers | 8,817 passed | 12.9 | 6.0 GiB |

### Portability rules

These differences between the runners and a Windows development machine have broken tests before.
Follow them in code and tests.

- **Application folders in tests.** The shared pytest configuration redirects platform application
  data, cache, configuration and logs before collection. Each process, including a pytest worker
  or child session, gets a private temporary root. A test that attempts to resolve or open files
  in the real application folders fails by name. Use `tmp_path` for explicit path fixtures.
- **ffmpeg 4.4.** Use only filter options and values that exist in ffmpeg 4.4, and keep a filter
  that negotiates its own format (ebur128, a resampler) off the measured output. Rationale: 4.4's
  ebur128 has no `framelog=quiet` (only `info` and `verbose`) and accepts only 48 kHz, so in the PCM
  output's chain ffmpeg would resample the measured samples. `audio/quality_analysis.py` therefore
  runs ebur128 on a null output of its own with `framelog=verbose`.
- **Windows path syntax.** `os.path` on Linux reads `D:\Music\a\01.mp3` as one relative file name.
  Build test paths with `Path` (`Path("D:/Music/a") / name`). A pure label function that must read
  Windows syntax on every host uses `ntpath` explicitly (`recovery_volume_label`).
- **Directory order.** `os.scandir` lists NTFS alphabetically and ext4 by name hash, with a seed per
  file system, so two Linux file systems can order the same two names differently. Assert what the
  code orders by (the inventory id), never the listing order.
- **Load.** A wait for a background write (a Qt worker, a scheduler's first record) needs 30 s, not
  5 s. A test that fails while its job still runs must not take the shard down:
  `tests/ui/conftest.py` releases earlier tests' running threads before deleting their widgets.
- **GIL and Qt locks (every platform).** Start a job with `ui.thread_lifetime.start_worker(thread,
  worker)`. For jobs that identify the worker, `ui.worker_delivery.WorkerLifetime` schedules
  deletion on the finishing thread through a separate receiver. Other workers schedule it on
  their own `finished` or `failed`. Never connect a `QThread`'s signals to its worker, and never
  `connect` from a worker thread (a test hook included). `tests/ui/test_v0795_worker_start.py`
  guards both.

<details>
<summary>Why the GIL and Qt-lock rule exists</summary>

A job's thread destroying its worker in `QThreadPrivate::finish`, inside `~QObject`, calls
`disconnectNotify` on each sender still connected to the worker while holding a lock from Qt's
address-hashed signal-slot pool. When that sender is the job's `QThread`, a Shiboken wrapper, its
`disconnectNotify` waits for the GIL. Meanwhile the GUI thread holds the GIL and waits for the same
pool lock in `QObject::connect` (for example inside `QLabel.setText`).

Neither pytest-timeout's signal method nor its thread method can act on a GUI thread blocked inside
Qt with the GIL held, so the shard hangs until faulthandler's 600 s dump and the 90-minute limit.
Either forbidden connection brings back a lock taken with the GIL on one side and wanted under it on
the other. `test_v0775_background_reloads.py` is the Qt module that exposed it.

</details>

### Reproduce a runner locally

Use an Ubuntu or Debian Linux environment you control (a WSL distribution or a VM that hosts no
other services), without touching the runners' Docker host:

1. Create a jammy chroot: `debootstrap --variant=minbase jammy /srv/jammy`. dpkg is slow on these
   disks; put `force-unsafe-io` in the chroot's `/etc/dpkg/dpkg.cfg.d/`.
2. In the chroot, install the image's apt packages: `ffmpeg`, the Qt libraries, `eatmydata`, `git`,
   `curl` and `locales`.
3. Unpack the actions/python-versions build `python-3.12.10-linux-22.04-x64.tar.gz` to
   `/opt/hostedtoolcache/Python/3.12.10/x64` and set `LD_LIBRARY_PATH` to its `lib`.
4. `pip install uv==0.12.1`, clone the branch (a `git bundle` of it works), then
   `uv sync --frozen --all-groups --extra plugins`.
5. Run each shard with the workflow's own command (`scripts/ci_test_plan.py --lane LANE --shard SHARD`,
   `-p scripts.ci_shard_plugin`, `--timeout=180`). Set `BEATNEAT_SQLITE_LIBRARY=bundled` as the
   test jobs do (the pysqlite3 wheel `uv sync` installed), or `python` for the fallback floor
   (3.37.2).

That reproduces the runners' Python, SQLite and ffmpeg 4.4.2 exactly.

## GitHub Actions pipeline

`.github/workflows/ci.yml` runs on branch pushes, pull requests and manual `workflow_dispatch`. A
tag push runs nothing, because a release tag points at a commit that already passed on its branch. A
push to the default branch (`master`) first runs the small `already-tested` job. It checks for a
successful push or manual run of the same commit on another branch. It skips testing only if
the earlier run passed the same set of groups and the combined quality checks. For example,
a private run with five desktop groups cannot stand in for a public run with eleven.

A commit pushed straight to `master`, or a failed check, runs everything as usual. On the
self-hosted runners a run waits for the run before it on its pool (`tests-<pool>`, see the
runner pools above) and never cancels it. On GitHub-hosted runners (a public repository) a newer
run on the same branch or pull request cancels the superseded one (`cancel-in-progress`) before
it consumes more runner time. Branches under `dependabot/` run CI on the pull request
only. Monthly updates are grouped into one open version update per ecosystem. Their
public runs share one concurrency group and use at most two test runners at once.
This leaves room for a release. GitHub can replace an older pending run with a newer one.

```mermaid
flowchart LR
  T["branch push, pull request,<br/>workflow_dispatch"] --> S
  subgraph S["19 public or 12 private groups, 120 min each (serial Qt: 240 min)"]
    U["unit, automation (3 public or 2 private), unit-rest"]
    I["integration with 2 workers<br/>and qt-1 to qt-11 (private through qt-5)"]
    ST["stateful-1, -2<br/>serial-stateful"]
    U -->|private only| ST
  end
  S --> E["Artifacts or shared volume<br/>JUnit and .coverage per group"]
  S --> M["Private Linux offscreen<br/>desktop and installer smoke"]
  E --> Q1
  subgraph Q["quality job, 45 min"]
    Q1["Combine coverage<br/>85.0 / 67.0 / 81.5"] --> Q2["Next timing baseline"]
    Q2 --> Q3["Ruff, mypy,<br/>pip-audit, Bandit"]
    Q3 --> Q4["Build wheel and sdist"]
    Q4 --> Q5["Verify artifacts<br/>against the commit"]
    Q5 --> Q6["Checksums, SBOM,<br/>provenance"]
    Q6 --> Q7["Isolated wheel smoke"]
  end
  Q7 -->|Public BeatNeat push| AT["Separate attestation job"]
  Q2 --> A["ci-evidence volume, combined<br/>coverage.json, timings, JUnit"]
```

### The test-shards matrix

| Shard | Lane | xdist workers | Case shard |
|---|---|---|---|
| `unit` | `parallel-unit` | 2 | 1 of 1 |
| `unit-automation-1` to `unit-automation-3` on public runs | `parallel-unit` | 2 | 1 to 3 of 3 |
| `unit-automation-1`, `unit-automation-2` on private runs | `parallel-unit` | 2 | 1, 2 of 2 |
| `unit-rest` | `parallel-unit` | 3 | 1 of 1 |
| `integration` | `parallel-integration` | 2 | 1 of 1 |
| `stateful-1`, `stateful-2` | `serial-stateful` | none | 1, 2 of 2 |
| `qt-1` to `qt-11` on public runs | `serial-qt` | none | 1 to 11 of 11 |
| `qt-1` to `qt-5` on private runs | `serial-qt` | none | 1 to 5 of 5 |

- Every test job runs on the [Linux CI runners](#linux-ci-runners) with
  `fail-fast: false`. Each desktop group has 240 minutes. The other jobs have 120 minutes.
  The default limit for one test stays at 180 seconds and the Qt thread watchdog stays on.
  The public matrix uses at most 17 machines, leaving three for CodeQL, setup and macOS.
  The first stateful job shares a queue with integration, the second with `unit-rest`.
  Each job still gets a fresh machine. Neither pair depends on execution order.
  Private pools normally run one job per matrix at a time (see
  [split mode](#split-qt-across-two-hosts)). To protect timing tests on a shared machine,
  `test-stateful` waits for all four private unit jobs, even on failure. Integration and
  Qt can run alongside either group. The tested-commit check skips the groups together.
  Quality requires the public matrix or all three private matrices to pass, according to
  repository visibility. The private desktop smoke test also needs all three private matrices.
- Each job sets `COVERAGE_FILE=.coverage.<shard>`, `QT_QPA_PLATFORM=offscreen` and
  `BEATNEAT_SQLITE_LIBRARY=bundled`.
- The serial lanes distribute their cases by retained per-test timings into process-isolated
  jobs. Two groups run the stateful tests. Five or eleven groups run the desktop tests.
  Transaction, recovery, migration, mutation and Qt tests stay serial within a job.
- `scripts/ci_qt_batches.py` divides the Qt files into consecutive batches of at most 96
  files, spreading any remainder evenly. Each batch starts a fresh pytest process after
  the previous one exits. This limits the cost of collecting old windows on the GUI
  thread without changing cleanup, the worker count or the timeout. Each file belongs to
  one batch. Each desktop group reads the same list. The planner gives each case to one
  group and records that choice in the results. The final job compares all the groups'
  lists and assignments. A missing group, a repeated test or a different assignment fails
  the run before coverage is combined.
  The runner writes cumulative JUnit results and combines branch data after each batch.
  A test failure still fails the job even if later batches pass. A collection error,
  stopped process or missing evidence stops the job. CI keeps any JUnit report from
  the interrupted batch and marks the job failed even if all earlier batches passed.

Steps of each test job:

1. Check out the repository, install uv `0.12.1` and Python `3.12.10`.
2. `uv sync --frozen --all-groups --extra plugins`.
3. *Install libeatmydata (the test processes skip fsync)*: see
   [Linux CI runners](#linux-ci-runners). The `unit` shard also installs MKVToolNix
   for the independent Matroska checks.
4. *Report the SQLite library*: Python's SQLite version and the active library, its version,
   module, package version and any fallback reason (the schema supports SQLite 3.37.2 and newer;
   see [SQLite portability](#sqlite-portability)).
5. *Python's own SQLite (fallback floor)*, in the `unit` shard only: the three SQLite test files
   with `BEATNEAT_SQLITE_LIBRARY=python` and `--timeout=480`.
6. *Verify exhaustive test plan* runs `scripts/ci_test_plan.py --layout LAYOUT --check --summary`.
7. *Run test lane with timings, timeout, and branch coverage*: the lane's files from
   `scripts/ci_test_plan.py --lane LANE --shard SHARD --layout LAYOUT --selection`.
   Use `public` or `private` for `LAYOUT`. The planner supplies the files and the case split.
   The job passes `--timeout=180`,
   `--durations=50 --durations-min=0.10`, a JUnit file,
   `--cov=beatneat --cov-branch --cov-report=`, the shard plugin with
   `--ci-shard-index`, `--ci-shard-count` and `--ci-shard-durations` for the chosen layout,
   and `-n <workers> --dist worksteal --max-worker-restart=0` for the parallel lanes. A worker
   that ends is not replaced, so the run stops and its queue never starts. The shard plugin
   then ends the output with `Never ran: N files, and M more in part (...)` and names each file
   not started; `scripts/run_test_matrix.py` repeats that line and fails the shard.
8. *Keep per-test timings and shard coverage on the runners' shared volume* (always,
   `continue-on-error`): the JUnit file and `.coverage.<shard>` go to
   `/ci-evidence/<repository id>/<run id>/shards/<shard>`.
9. *Upload per-test timings and shard coverage*, only when step 8 did not keep them (no volume, or
   it failed): the artifact `test-evidence-<shard>`.

### Linux desktop and installer smoke

The `linux-desktop-smoke` job runs after the test shards on the selected private pool,
with an 18-minute timeout. It uses the same pinned Python 3.12.10 and uv 0.12.1 as the shards.

The job syncs the lock with a temporary environment, uv cache and credential paths. The smoke
script then installs the checkout offline through the guided installer's sandbox. It uses the
sandbox's synthetic library, database and credential backend. The installed desktop starts in Safe
Mode, paints its main window with Qt offscreen, and closes with a zero exit code. The temporary
workspace is removed when the job ends. The job uses the runner's log for its result and keeps its
own files outside the shared test evidence.

The guided installer's temporary API validator drains its own child process before checking that
it stopped. The installer retires that child's exact restart reservation under the database writer
lease. The automatic smoke also checks this handoff before launching the desktop.

### macOS native smoke

The [Native macOS smoke workflow](../.github/workflows/macos-smoke.yml) runs on the standard
arm64 `macos-15` runner. The coordinator starts it manually once per release candidate.
The job can run for up to 30 minutes. [GitHub-hosted runner architectures](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)

The job stages locked dependencies into a temporary cache. It then runs the same offline guided
installer and offscreen desktop smoke as the Linux job, followed by native path, lease, recovery,
launcher and Qt tests. The macOS sandbox uses its own native Library folders. The installed
interpreter checks that the database it resolves already exists before launching the desktop. The job
result records the selected commit and native outcome. This check has passed on GitHub's
Mac runners for several releases. Manual desktop testing on a Mac is still pending.

### Windows native smoke design

A private native x64 Windows lane can use Python 3.12.10 and uv 0.12.1 with the frozen lock.
Allow 30 minutes for a separate smoke that runs the guided installer end to end in a synthetic
sandbox, opens and closes the installed desktop with Qt offscreen, and checks the writer lease,
long paths and a verified metadata write and Undo. Keep the Windows result separate from
the Jammy coverage aggregate. Native runner assignment is pending. The sandbox install and
offscreen launch already run in local Windows verification.

### The quality job

The job `Combined coverage, quality, security, and artifacts` needs every shard. Its condition
starts with `!cancelled() && needs.test-shards.result == 'success'`. Without a status check,
GitHub would skip it on every branch push, because `already-tested` is skipped there and a skipped
job skips everything downstream of it. It runs on the same labels with `timeout-minutes: 45`
and only `contents: read` permission.

| Step | What it runs |
|---|---|
| Set-up | checkout, uv `0.12.1`, Python `3.12.10`, `uv sync --frozen --all-groups` |
| The bundled SQLite package is current | `uv run python scripts/check_sqlite_package.py --check --warn-only` |
| Collect shard evidence from the runners' shared volume | each lane's files from `/ci-evidence/<repository id>/<run id>/shards`, into the runner's temporary folder outside the checkout so Hatchling cannot mistake JUnit files for release payload. The planner lists the groups for this layout independently of the workflow's job list. |
| Download shard evidence | only when a lane is missing from the volume: every `test-evidence-*` artifact, into the same folder |
| Every lane's evidence is here | `ci_shard_evidence check` requires one nonempty `junit-<shard>.xml` and `.coverage.<shard>` pair per planned group. It checks all 19 public or 12 private pairs and the desktop test assignments. |
| Combine and enforce coverage | `coverage combine --keep`, `coverage report --show-missing`, `coverage json -o coverage.json`, `scripts/verify_coverage.py coverage.json` |
| Produce the next timing-balanced shard baseline | `scripts/ci_test_timings.py` over every JUnit file, using the selected layout's baseline as `--previous` |
| Keep combined coverage and timing evidence on the runners' shared volume | `coverage.json`, `ci-test-durations-next.json` and the JUnit files into `.../<run id>/combined`; runs older than 7 days are deleted |
| Upload combined coverage and timing evidence | only when the previous step did not keep them: the artifact `combined-test-evidence` |
| Ruff check, Ruff format check, Mypy | `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src` |
| Audit production dependencies | the frozen runtime export (`--no-dev --no-emit-project --format requirements-txt`) and `pip-audit` |
| Bandit source scan | `uv run bandit -q -r src` |
| Build release artifacts | `uv build --no-build-isolation --wheel --sdist` into a clean `dist` |
| Verify release artifacts are byte-bound to the commit | `scripts/verify_release_artifacts.py` against the checked-out commit (`HEAD`) with the built wheel and sdist |
| Generate checksums, CycloneDX SBOM, and local provenance | `scripts/generate_release_evidence.py --artifact <wheel> --artifact <sdist> --output-dir dist/release-evidence` |
| Isolated wheel install smoke test | `uv venv wheel-smoke`, the wheel installed with its dependencies into `wheel-smoke/bin/python` (the Linux venv layout), then `python -m beatneat --version` |
| Pass the verified distribution to the attestation job | On a push to the public BeatNeat repository, upload `dist/` for one day |

Only the separate `attest` job has `id-token: write` and `attestations: write`. It runs after
`quality` passes on a push to the public BeatNeat repository. It downloads this run's wheel,
sdist and evidence and uses `actions/attest` with the SBOM. It never checks out or runs
the project's source.

The quality job combines coverage from every group and enforces the 85.0 % statement, 67.0 % branch
and 81.5 % combined minimums. It checks Ruff format and lint, strict mypy, the frozen runtime
export with pip-audit and Bandit. It builds the wheel and sdist on Linux, verifies release
artifacts against the exact commit and installs the wheel with dependencies on Python 3.12.10.
The isolated wheel version/entry-point smoke runs `python -m beatneat --version`.

| Action | Version | Pinning |
|---|---|---|
| `actions/checkout` | v7.0.1 | immutable Node.js 24-native commit revision |
| `astral-sh/setup-uv` | v10.4.2 | immutable commit revision |
| `actions/setup-python` | v7.1.0 | immutable commit revision |
| `actions/upload-artifact` | v7.0.2 | immutable commit revision |
| `actions/download-artifact` | v8.0.2 | immutable commit revision |
| `actions/attest` | v4.2.2 | immutable commit revision |

### What CI proves

- Linux CI proves the library, the CLI and the packaging metadata. It does not prove the Windows
  packaged application or installer: verify those separately, on Windows, with
  `scripts/build_windows.py`.
- The source-tree suite exercises Qt offscreen through `tests/conftest.py`. The installed-wheel step
  does **not** bootstrap Qt, `doctor` or `integrity-check`; a release operator runs those
  installed-package checks separately when required.
- CI is continuous integration and artifact proof. Publishing is a manual, explicitly authorized
  continuous-delivery step: the workflow never creates tags or GitHub Releases.

> [!IMPORTANT]
> When you review a run, verify its `headSha`, status and conclusion, not only its run number. A
> successful run for an obsolete commit is not evidence for the current candidate.

## Graphify workflow

Graphify builds an optional architecture graph of the Python code, tests, Markdown, project
metadata, migrations and CI into `graphify-out/`. Git ignores that folder: the graph is a local aid
for reading the code, not a tracked or released artifact. To build or refresh it:

```bash
env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
  uv run --isolated --no-project \
  --with 'graphifyy==0.9.26' --with 'tree-sitter==0.25.2' \
  python -m graphify update .
```

Graphify is an isolated pinned tool, not a project runtime or development dependency. This command
gives Graphify and its worker the same parser environment without modifying `uv.lock`. A warning
about an agent-local Graphify skill version is not a repository failure and is not authorization to
install or modify profile skills. The repository-contained validator and canonicalizer give
maintainers and external contributors the same exact-tree corpus checks.

Then:

1. Inspect the command output and `graphify-out/GRAPH_REPORT.md` for extraction failures,
   `unmanifested_source_path`, missing manifest nodes or partial worker output. Exit code zero alone
   is not sufficient.
2. Confirm every expected tracked source is in `graphify-out/manifest.json` and represented in the
   graph.
3. Ensure `graph.json`, `GRAPH_REPORT.md` and `graph.html` describe the same corpus. Graphify
   writes no `graph.html` for a graph above its HTML node limit (5,000 nodes); the validator then
   reports the HTML as unavailable.
4. Do not deserialize and re-serialize through NetworkX's node-link API merely to remove one field:
   that can change edge endpoint serialization and desynchronize the HTML. Make a targeted atomic
   JSON change instead.

Validate and canonicalize the generated set with the repository-contained command:

```bash
uv run python scripts/verify_graphify.py --include-working-tree
uv run python scripts/verify_graphify.py --include-working-tree --canonicalize --require-canonical
```

The validator compares the exact Git source corpus with the manifest, verifies graph source
references, compares the JSON node, edge and hyperedge identities with the data embedded in the
HTML, and checks report counts and failure markers. Canonicalization removes only volatile commit,
date and mtime metadata and never uses a NetworkX node-link round trip. `--root` selects another
checkout.

## The guided installer

`install.ps1`, `install.sh` and `src/beatneat/installer` (0.8.36 part IN) are tested without
touching the computer they run on:

- **Python bytecode.** After `uv sync --frozen --no-install-project`, setup runs the staged
  version's interpreter with `-I -m compileall -q` on its `src/beatneat` package. The desktop
  shortcut follows the active-version pointer and imports that same source tree through the
  virtual environment's `.pth` file. Install and update validate the staged copy before switching
  the pointer. A compile failure rolls back the staged version. Python can read the prepared
  bytecode even when the desktop session sets `PYTHONDONTWRITEBYTECODE=1`.
- **The sandbox.** `--sandbox ROOT` points every folder at `ROOT` (home, `LOCALAPPDATA`,
  `APPDATA`, the XDG folders, the Start Menu, the desktop, the Startup folder, temp, the Hugging
  Face cache) and gives every program the installer starts a `sitecustomize` (`ROOT/hooks`, on
  `PYTHONPATH`) that points platformdirs at the sandbox (on Windows it asks the shell, not
  `LOCALAPPDATA`) and refuses every network connection that is not to the loopback address, plus a
  fake keyring (`PYTHON_KEYRING_BACKEND`). System actions (Windows shortcuts, the user PATH, `claude
  mcp`, winget/apt/dnf/pacman/brew, the Recycle Bin) are recorded under `ROOT/system` by
  `SandboxSystemActions`; a package "installs" only from `ROOT/fake-packages/<package>`. A
  sandboxed installer refuses any path outside `ROOT` (`InstallerEnvironment.guard`).
- **Windows commands.** The two CLI names and the setup command use the copy of
  `bin/launcher.py` in the program folder. It reads the first line of `current.txt`
  with either LF or CRLF endings and validates the version name before starting Python.
  Windows setup writes CRLF so older commands still read only the active version.
  Undo restores the original line endings. When Python and the program folder share
  a non-ASCII profile name, setup uses a path from the command's folder if the rest
  of the path is ASCII. Otherwise the full Python path is written in UTF-8. A Windows
  command prompt using a different code page can fail to find Python when that full
  path contains non-ASCII characters. As the final check, setup starts the installed
  `beatneat.cmd --version` in a fresh system command prompt and requires a successful
  exit and the expected version. A first desktop installation can finish with a warning
  if the command cannot start. Setup shows how to repair it in both the window and the
  terminal. An update, repair or change of command names rolls back on failure.
  `test_guided_cmd.py` runs the actual commands with two synthetic versions, exercises
  rollback and checks that a changed alias and a redirected version folder are refused.
- **Program cleanup.** On Windows, guided setup uses extended paths for checks and removal
  so the temporary uninstall name can carry deeply nested packages past the usual path limit.
  The folder set aside must still have the original directory identity before and after the
  database check. Cleanup also refuses redirected version folders. The tests in
  `test_guided_long_paths.py` exercise uninstall, two updates and substituted folders with
  synthetic files.
- **Fault injection.** In a sandbox, `BEATNEAT_SETUP_FAULTS` names failures:
  `step:<kind>` (before a step), `step-after:<kind>` (after it), `undo:<kind>` and
  `validate:<check>`.
- **Saved Mood download.** Transfer checkpoints are outside the version transaction and on
  the same volume. Model pins identify the plan. The range response is checked before any
  suffix bytes are written. On restart, setup verifies the committed prefix before sending a
  new request, then verifies the full model set before publishing it as one directory. A
  synthetic download test covers invalid range headers, an uncommitted tail and corrupt bytes.
  The controls tests also exercise Pause, Continue and Stop through the bridge handoff.
- **Unit tests** (`tests/unit/installer`, fast lanes): the terminal and its plain-text fallback,
  all three app-data path layouts for a first-install rollback, including the SQLite file snapshot,
  answers files (secrets refused), the redacted log, the pointer and manifest, the launcher, the
  console's prompts, the transaction (journal, reverse undo, Ctrl+C, resumed rollback), tools
  (present, missing then installed, a failed install, a link resolved to its real path), system
  actions, the sources (archive safety, the GitHub rules against a fake on `127.0.0.1`, git refs)
  and the bootstraps with a stand-in `uv`. `test_installer_flows.py` drives install, update,
  repair, rollback and uninstall over `FakeMachine` (`tests/installer_fixtures.py`: uv, an
  installed version's CLI and bridge, the tools and the server, simulated over the sandbox's files)
  and injects a failure before and after every step of install, update and uninstall: each must
  leave the sandbox as it was. A test credential must appear in no file, log, command line or
  screen. `test_guided_busy_update.py` holds each guided program open in the simulated process
  list and checks that a refused update preserves the previous version. Repair checks again
  after validation, before changing the active environment. A failed process query always
  stops setup. A second query only determines whether to suggest signing out and back in.
- **End to end** (`tests/integration/test_installer_end_to_end.py`, marker `installer_e2e`, the
  `serial-stateful` lane through `STATEFUL_MARKERS`' `installer_end_to_end`): installs this checkout
  into a sandbox with `uv sync --frozen --offline` (uv's existing cache; nothing is downloaded),
  validates, updates to a second local version, updates to a third whose extra migration upgrades
  the database while `validate:server` forces the rollback (the second version and the database's
  schema must come back), rolls back, and uninstalls. About 3 minutes on Windows. A bridge call
  that does not answer is reported with its last `MP3C-PHASE` line (timestamps from inside the
  child), with Qt's last plugin or `qt.qpa` message and, when it timed out, the folders its
  process tree loaded DLLs from; the setup log records every bridge call's duration. The
  installed version runs with a cleaned environment (`environment.app_environment`), so the
  test passes from Git Bash (`/mingw64/bin` early on PATH) and from PowerShell. Deselect it
  locally with `-m "not installer_e2e"`. The test uses a short sandbox path for the installed Qt
  plugins on Windows. To retain the sandbox at an explicit location, set
  `MP3_CLEANER_INSTALLER_E2E_ROOT` to a short scratch path. Without it, the add-ons test makes its
  own folder under the system drive's `Temp` and removes it afterwards: Windows loads a DLL only
  when its path fits 250 characters, and pytest's folder put SQLAlchemy's compiled parts at 256.
  A separate 180-second bridge test creates a fresh schema using SQLite's normal durability
  settings. It verifies that the writer-lease check, migration and revision validation share one
  database connection.

```powershell
uv run pytest -q -p no:cacheprovider tests/unit/installer -n 6
uv run pytest -q -p no:cacheprovider tests/integration/test_installer_end_to_end.py
.\install.ps1 --sandbox C:\Temp\mp3-cleaner-test-temp\inst\try --yes --plain install
```

What still needs a real computer: the uv and Python downloads, winget/apt/brew installs, real
`.lnk` files (PowerShell's `WScript.Shell`), the user PATH in `HKCU\Environment`, `claude mcp add`,
the Recycle Bin and the GitHub release download are recorded or stood in for in the sandbox.

## Build and artifact verification

The supported build command is:

```bash
uv build --no-build-isolation --wheel --sdist
```

`uv build --frozen ...` is not supported by the pinned uv command surface. Dependency freezing comes
from `uv sync --frozen`, `uv lock --check`, the committed lockfile and the pinned Hatchling 1.33.0
(in the development group, which `--no-build-isolation` uses).

### Build from an exact tree

Stage every intended release input first, reject unstaged and untracked inputs, record the staged
tree, and build from an export of that tree, never from the mutable worktree:

```bash
git diff --check
git diff --quiet
test -z "$(git ls-files --others --exclude-standard)"
candidate_tree="$(git write-tree)"
release_root="$(mktemp -d)"
mkdir -p "$release_root/exact" "$release_root/dist"
git archive "$candidate_tree" | tar -x -C "$release_root/exact"
(cd "$release_root/exact" && uv sync --all-groups --frozen && \
  uv build --no-build-isolation --wheel --sdist --out-dir "$release_root/dist")

uv run python scripts/verify_release_artifacts.py \
  --tree "$candidate_tree" \
  --wheel "$release_root"/dist/beatneat-*-py3-none-any.whl \
  --sdist "$release_root"/dist/beatneat-*.tar.gz
uvx --from 'twine==6.2.0' twine check --strict "$release_root/dist"/*
```

For a public build, add `--public` to the exact-tree verifier invocation. It reads the approval
flags from the candidate tree. Keep `_ATTRIBUTION_APPROVED` off until Last.fm provides the badge and
approves its placement. Keep `_PUBLIC_USE_APPROVED` off until the owner approves public use and
Last.fm gives written approval. The public check fails if the candidate enables Last.fm genre
evidence with the separate public approval still off. The app has no runtime public-build marker.

1. Repeat the export and build into a second clean directory and compare the SHA-256 values.
2. After the normal commit, require `git rev-parse 'HEAD^{tree}'` to equal `$candidate_tree`.
   Otherwise the CI and verifier proof belongs to different bytes, and the release must stop.
3. Install the wheel into a new Python 3.12.10 environment with every inherited Python-path
   variable cleared. Exercise package provenance, the version and the Qt offscreen bootstrap.
4. Run `doctor` or `integrity-check` only after redirecting `APPDATA` and `LOCALAPPDATA` to owned
   temporary application state. Never use the normal per-user database as a release smoke fixture.

The verifier is fail-closed:

- It inventories every archive member and rejects unsafe, duplicate and forbidden members.
- It checks package sources byte for byte against Git (one long-lived `git cat-file --batch`
  reader).
- It validates metadata, entry points, licenses, dependencies and the wheel's `RECORD`.
- It requires every migration in the source tree, the application icon and
  `beatneat/assets/acoustid-application.txt` in both packages. Keep this file empty for
  builds without a registered application. A distributor can register their own application
  at [AcoustID](https://acoustid.org/new-application) and put its ten ASCII letters and
  digits in the file, with at most one LF or CRLF at the end. Never put a personal key
  there. The identifier is readable by anyone who receives a copy.
- It excludes a local `.env`, Graphify output, caches, databases (`inventory.sqlite3`), coverage
  data and `/dist/` paths.

### Windows executable and per-user installer

PyInstaller 6.22.3 is pinned in the development lock. Build the application bundle and, when Inno
Setup 6 is installed, its per-user installer:

```powershell
uv run python scripts/build_windows.py --skip-installer
uv run python scripts/build_windows.py --iscc "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
```

| Flag | Effect |
|---|---|
| `--skip-installer` | Build only the one-directory application bundle |
| `--iscc <path>` | The absolute path of Inno Setup's `ISCC.exe`; without it the script looks for `ISCC.exe` on `PATH` and fails with a pointer to Inno Setup or `--skip-installer` |
| `--keep-sqlite-package` | Build with `uv.lock`'s pysqlite3 as it is; by default the script first runs `scripts/check_sqlite_package.py --upgrade --sync` |

- The script runs only on Windows. It rebuilds `dist/windows-app` and `build/pyinstaller` (never
  outside the repository root) and sets `SOURCE_DATE_EPOCH=0` unless it is already set.
- Outputs: `dist/windows-app/BeatNeat/BeatNeat Desktop.exe` and
  `dist/windows-installer/beatneat-<version>-setup.exe`. The installer version comes from
  `pyproject.toml` (`/DAppVersion=<version>`).
- The Windows build checks for `_internal/beatneat/assets/acoustid-application.txt` in
  the bundle before starting Inno Setup. This check works even for a zero-byte file.
- PyInstaller builds the windowed desktop and the `beatneat.exe` console command. The solid
  archive uses a 64 MiB dictionary and stores both launchers together. Before copying, setup
  checks that the older console copy belongs to the registered or verified installation,
  has a version that shipped the copy and matches its original console byte for byte.
  After copying, it verifies the registration and removes only the unchanged, unshared
  old command through the same file handle used to check it. Repair a test installation
  twice and check that personal replacements survive.
- Both paths generate `dist/release-evidence/checksums.sha256`, `bom.cdx.json` (CycloneDX 1.6) and
  `provenance.intoto.json` (SLSA v1 predicate). CI generates the same evidence for the wheel and
  sdist and, on public-repository pushes, uses the commit-pinned GitHub attestation action.
- User-owned private repositories keep the checksums, SBOM and local provenance, because GitHub
  does not persist their attestations. Verify published artifacts with
  `gh attestation verify <artifact> --repo DanTheRealMan/beatneat`. Local provenance from a
  dirty tree is development evidence only.
- The one-directory bundle keeps Qt and upstream license files inspectable. The installer targets
  the current user's Local AppData without elevation and supplies normal uninstall metadata.
  `fpcalc` is not bundled.
- The Inno Setup installer supplies a frozen Windows program. The [guided
  installer](#the-guided-installer) installs from source with `uv` and supports side-by-side
  versions and rollback. Under `%LOCALAPPDATA%\Programs`, new native installations use
  `BeatNeat` and guided installations use `beatneat-app`. Existing guided
  installations retain the selected location. `update-check` offers only
  the Inno Setup installer of an attested release; the guided installer's GitHub source takes the
  attested source archive of the same kind of release.
- If the native installer cannot switch programs after copying, it attempts recovery from
  the setup receipt, skips the success page and launch, and returns exit code `20`. Test this by
  starting the old program during copying on the disposable VM. Verify the old registration,
  shortcuts and sign-in entry, and that setup kept the new copy in an interrupted folder.
- For a [missing Installed apps entry](beatneat-upgrade.md#missing-from-installed-apps),
  run `tests/unit/installer/test_windows_brand_upgrade.py` on Windows. These tests use
  real shell links, synthetic version resources and a disposable registration file.
  In an offline disposable guest, upgrade a native installation and run the saved
  uninstaller to reproduce the missing entry. With an altered shortcut or busy command,
  setup must refuse before copying. Restore the shortcut and close the command. Run
  setup again in the original folder. Check the entry, shortcuts, sign-in choice,
  retained setup record and normal uninstall. Compare the sample data before and after.
- On an elevated test account, remove a per-user installation with no sign-in choice. The
  helper returns 3 only for confirmed absence. Check that there is no kept-entry message.
  Repeat with a foreign entry. The warning must appear and the entry must survive unchanged.
  After an upgrade, start the icon before the desktop and check the full backup notice fits.

> [!IMPORTANT]
> Before release, prove install, first launch, the `fpcalc` blocked and available states, repair,
> upgrade, uninstall, the retained-user-data policy and signature verification on a disposable
> clean Windows VM with no Python. A guarded synthetic-UAT proof on a development host is useful,
> but it is not a clean-VM claim.

### Building and publishing the guide

The [guide workflow](../.github/workflows/pages.yml) builds the user guide, settings and
related pages from the same Markdown as the repository. To reproduce it, use a fresh checkout
and an output directory outside it. The first command installs only the documentation group
in the project environment. The build and the second check work offline.

```bash
uv sync --frozen --only-group docs --python 3.12.10
uv run --offline --no-sync python scripts/docs_site.py --output ../beatneat-guide
uv run --offline --no-sync python scripts/docs_site.py --output ../beatneat-guide --check
```

Open `index.html` from the output directory. The check compares the articles, follows local
links and anchors, and checks the local search index, fonts, scripts and images. Examples of
local services stay plain text. Review new external destinations in
[`PUBLIC_HOSTS`](../scripts/guide_site/render.py) before linking to them. The check never
contacts those sites.

The guide and Windows setup attestation jobs require the public, non-fork repository
`DanTheRealMan/BeatNeat` with the same repository ID (`1498719732`) as the updater.
Open the repository's **Settings** tab on GitHub and select **Pages**. Under **Build and
deployment**, set **Source** to **GitHub Actions**.
Allow the default branch and release tags in the **github-pages** environment. A new
`vX.Y.Z` tag runs the workflow. For a manual build choose **Actions > Publish the BeatNeat
guide > Run workflow** on the default branch. Only the deployment job can publish. It receives
the checked directory and runs no project code. Use the project's exact spelling in the
published address, `https://DanTheRealMan.github.io/BeatNeat/`, and check the deployment URL.

### Building setup files on GitHub

The [manual workflow](../.github/workflows/windows-setup.yml) produces an **unsigned test
candidate**. Its first hosted run is pending. It neither signs the Windows program nor
publishes a release.

1. Once the workflow is on the default branch, a maintainer can open **Actions > Build
   unsigned Windows setup > Run workflow**. Select the reviewed branch. Check the run's
   full commit against the intended commit. See [GitHub's manual workflow guide](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
2. The job uses a fresh [GitHub Windows runner](https://github.com/actions/runner-images/blob/main/images/windows/Windows2025-Readme.md)
   with Inno Setup 6, Python 3.12.10 and uv 0.12.1. It requests read access to the repository,
   uses no project secrets and keeps the SQLite package in the lock. A missing compiler,
   changed checkout or mismatched product name or version stops the build.
3. Open the run's **Artifacts** and download `beatneat-unsigned-<commit>-<attempt>` within
   three days. Extract it and compare both SHA-256 values with the job output. Check the
   commit and tree in `provenance.intoto.json`.

| File | Purpose |
|---|---|
| `beatneat-<version>-setup.exe` | Native Windows installer |
| `beatneat-<version>.tar.gz` | Source archive for guided setup |
| `checksums.sha256` | SHA-256 for the two files above |
| `bom.cdx.json` | CycloneDX inventory of the locked packages |
| `provenance.intoto.json` | Unsigned build record for the same two files |

`scripts/windows_setup_candidate.py` checks the staged archive and verification wheel
against the selected Git tree with `--public`. It also compares the native builder's record
with the staged installer and desktop program before generating the evidence above. Only the
five files in that table go to the Actions artifact.

On the public BeatNeat repository's default branch, a separate job downloads the exact
artifact by ID. It records GitHub build provenance for the installer, source archive and
`checksums.sha256`. The two JSON files stay with the reviewer. The job has no checkout and
runs no project code. Private repositories skip this job because attestations there require
a paid plan. Other branches and forks cannot attest these release files.

Before tagging, verify **each of the three files** with the
[GitHub CLI](https://cli.github.com/manual/gh_attestation_verify). Substitute the exact file
and commit. Stop on any missing or mismatched attestation.

```bash
gh attestation verify FILE --repo DanTheRealMan/BeatNeat --source-digest COMMIT \
  --signer-workflow DanTheRealMan/BeatNeat/.github/workflows/windows-setup.yml
```

Keep the [release checks](#release-process) separate. See the draft
[Code signing policy](code-signing-policy.md) for download checks and proposed signing roles.

## Release process

Release gates are intentionally separate. Never collapse them into "tests passed".

```mermaid
flowchart TD
  G1["Gate 1<br/>Scope and version"] --> G2["Gate 2<br/>Local quality"]
  G2 --> G3["Gate 3<br/>Graphify (optional)"]
  G3 --> G4["Gate 4<br/>Freeze the candidate tree"]
  G4 --> G5["Gate 5<br/>Build twice and verify artifacts"]
  G5 --> G6["Gate 6<br/>Installed package smoke"]
  G6 --> G7["Gate 7<br/>UAT"]
  G7 --> G8["Gate 8<br/>Commit and push"]
  G8 --> G9["Gate 9<br/>CI green on the pushed head"]
  G9 --> G10["Gate 10<br/>Attest"]
  G10 --> G11["Gate 11<br/>Publish with authorization"]
  G11 --> G12["Gate 12<br/>Post-publish checks"]
```

1. **Scope and version.** Increment every new release in `pyproject.toml`,
   `src/beatneat/__init__.py` and all numeric and string fields of
   `packaging/windows/version_info.txt`. Refresh `uv.lock`, the README, `docs/project-status.md`
   and `CHANGELOG.md`, and run `uv run python scripts/release_labels.py --write`.
   Update the roadmap in project-status for the released version.
   Run `uv run python scripts/interface_changes.py vX.Y.Z HEAD` with the last released version, put
   its table on [Changes for scripts, the API and MCP](changelog/interface-changes.md) and add a
   sentence for each change that a caller must know.
   Verify that the desktop `QApplication.applicationVersion()`, the sidebar, the CLI, the package
   metadata and the Windows executable all report the same value. Then identify the intended commit
   and tree.
2. **Local quality.** Focused and full tests, branch coverage, static, lock, compile and security
   gates.
3. **Graphify (optional).** When you keep a local graph, regenerate and validate it against the
   candidate tree. The graph is not part of the release.
4. **Freeze.** Stage the intended bytes, verify there are no unstaged or untracked release inputs,
   and record `candidate_tree="$(git write-tree)"`.
5. **Artifacts.** Export `$candidate_tree`, build twice, verify byte equality, run the verifier with
   `--tree "$candidate_tree"`, and run strict Twine.
6. **Installed package.** A fresh Python environment and the packaged CLI and Qt smoke.
7. **UAT.** The production library read-only; writable operations only on synthetic sandbox media.
8. **Commit and push.** A normal commit; no amend or force-push. Verify that the local and remote
   commit and tree are equal.
9. **CI.** Require a successful run whose `headSha` equals the pushed candidate.
10. **Attest.** Require checksum, SBOM and provenance output and repository build attestations for
    every release asset.
11. **Publish.** Only with explicit maintainer authorization: create an annotated tag, push the tag
    normally, create a final immutable GitHub Release and attach the exact verified artifacts.
12. **Post-publish.** Download the assets back, verify the tag target, SHA-256 and attestation, then
    launch the published wheel for UAT if requested.

> [!CAUTION]
> Never delete or replace an existing published tag or release as a routine retry. Stop, report the
> partial state, and obtain explicit direction.

### Check a tree before making it public

Run the privacy check from a trusted checkout before pushing. Supply the exact commit or frozen
tree. Leaving it out selects `HEAD`. The optional terms file belongs outside the repository.
Use UTF-8 and put one literal per line. Matching ignores case, blank lines and surrounding spaces.

```bash
uv run --frozen python scripts/public_scan.py HEAD --terms-file ../private-terms.txt
```

The check reads names and blobs from local Git objects. It looks for email addresses, local
hosts and addresses, Windows user folders, network shares, drive paths outside the generic
music examples, common credential formats, high-entropy strings and your terms. Each rule
counts a matching line or path once. The report gives locations without excerpts. A sensitive
or unusual filename appears as `[entry N]`, counting from one in the order of
`git --no-replace-objects ls-tree -r --full-tree --name-only HEAD` for the same tree.
Keep that listing private.

The scanner reports one expected AcoustID application key by path alone when the regular
file `src/beatneat/assets/acoustid-application.txt` contains exactly ten ASCII letters or
digits and at most one final LF or CRLF. An empty file is fine for a build without the
identifier. A malformed resource, a symlink there or the same identifier anywhere else
in the tree needs review.

- **Exit 0** means no unexpected matches. Also review images, compressed content, commit metadata and
  any history you plan to share. The scan looks for text in raw blobs, including UTF-8 and
  likely UTF-16, and cannot prove a tree is safe.
- **Exit 1** means review the locations privately. Examples and checksums can trigger matches.
  Remove disclosures, freeze the corrected tree and scan it again before sharing.
- **Exit 2** means the scan was incomplete. Stop and check the arguments, terms file and Git
  objects. Submodules, missing objects and blobs larger than 64 MiB also stop the check.

## Measurement and benchmark scripts

These scripts measure behavior at scale on synthetic data or on a read-only copy of real state.
None of them writes to a library, an application database or Plex.

| Script | Measures | Safety | Kept working by |
|---|---|---|---|
| `scripts/benchmark_bulk_writes.py` | File-system calls per phase of one confirmed bulk metadata write, and the modeled time on a network share | Synthetic MP3s in new temporary folders, removed afterwards unless `--keep` | `tests/unit/test_benchmark_bulk_writes.py` (a three-file run) |
| `scripts/benchmark_user_data_restore.py` | `library.duplicates.user_data.audit`, `library.duplicates.user_data.restore.preview` and `library.duplicates.user_data.restore.execute` with their phase `timings` | Synthetic library, simulated latencies and an in-process Plex; nothing outside `--output-dir` | `tests/unit/automation/test_v0799_user_data_performance.py` |
| `scripts/benchmark_research_lane.py` | The research lane beside writes: sequential, pipelined and pipelined with `research_lane_concurrent` off | Synthetic provider and a real temporary database; no media, provider or network | `tests/unit/test_benchmark_research_lane.py` |
| `scripts/benchmark_unify_plex_sync.py` | The Plex work of one artist-name unification batch (`library.artist_names.unify.execute`) | In-process Plex on a fake clock; synthetic paths only | `tests/unit/test_benchmark_unify_plex_sync.py` |
| `scripts/measure_duplicate_copies.py` | The `library.duplicates.audit` engine over a whole library, and re-ranking of an earlier report | Database opened read-only (`mode=ro`, `PRAGMA query_only`); media only read | `tests/unit/test_measure_duplicate_copies.py`, `test_v0763_measurements.py`, `test_v0766_measure_album_pilot.py` |
| `scripts/measure_plex_artists.py` | The `plex.artists.audit` engine against the configured Plex server | Read-only database; Plex GET requests only, one at a time | `tests/unit/test_measure_plex_artists.py`, `test_v0763_measurements.py`, `test_v0768_measure_plex_spelling.py` |
| `scripts/audit_path_limits.py` | Which files' write paths would create a name over 255 UTF-8 bytes, and which ones write readiness refuses | Read-only database; no media file touched | `tests/unit/test_audit_path_limits.py` |
| `scripts/measure_review_apply.py` | How long Review's Approve & Apply keeps the window's event loop still, and when its write commits, with a recovery-folder walk, the album cohort and the backup slowed by injected delays (`--walk-seconds`, `--cohort-seconds`, `--backup-seconds`; `--source` measures another tree's `src`, for a before/after) | The supported UAT seed in the given sandbox folder; offscreen windows; no provider, library or application database outside the sandbox | `tests/ui/test_v08xn_measure_review_apply.py` |
| `scripts/measure_review_apply.py --plex-step` | Catalog requests after one rename through the real sync service and an in-process Plex with 150,000 synthetic tracks. The 63.62 s and 5.82 s results use a simulated clock. Catalog counts measure whether the read was skipped. | `--plex-step-real-time` uses actual delays for fake requests, including each catalog page. `--plex-step-quick` uses 2,200 synthetic tracks in either mode. | `tests/ui/test_v08xn_measure_review_apply.py` |
| `scripts/measure_activity.py` | How long Activity's reads take (`history.activity`: the default page and the desktop's, each filter and one search at 200 and 1,000 rows; `history.activity.detail` for the newest rows and a batch, a single write and a decision group), their phases and what they read | Database opened `mode=ro&immutable=1` with `PRAGMA query_only`: no migration, no `-wal` or `-shm` file, no write | `tests/unit/test_v08x_measure_activity.py` |

> [!CAUTION]
> Never run a measurement against a database another process is migrating, and never point a
> benchmark at a library. Every script here changes nothing, but a migration in progress makes its
> reading meaningless.

The `run_*`, `build_*` and `analyze_batch_events.py` scripts are operational batch tools, not
measurements; read each script's docstring before use.

<details>
<summary><code>benchmark_bulk_writes.py</code>: bulk-write I/O</summary>

Writes synthetic MP3s through the real bulk metadata transaction (`IsolatedMetadataWriter`: Review
decisions, execution snapshots, source identities, the bulk Apply with backup, staged copy,
verification, promotion, projection and the database-history backup release). It counts every
file-system call per phase (opens, attribute queries, flushes, renames, server-side copies, cold
and warm bytes read, bytes written), then models a network share's time from per-operation costs
measured read-only on a network share (`SHARE_COSTS`). Compare a change's per-file counts and
modeled time with and without it.

| Flag | Default | Meaning |
|---|---|---|
| `--files` | 16 | Synthetic files to write |
| `--size-mb` | 5.5 | Size of each file |
| `--media-root` | a local temporary folder | Puts the media and recovery folders elsewhere; a loopback SMB path such as `\\127.0.0.1\C$\<scratch>` exercises the SMB client's semantics. The database stays local, as in production |
| `--journal-events` | 0 | First fills the journal with that many committed file transactions; the per-file lookups' cost grows with the journal |
| `--output` | none | Write the result JSON there |
| `--keep` | off | Keep the folders |

```powershell
uv run python scripts/benchmark_bulk_writes.py --files 16 --journal-events 100000 --output bench.json
```

</details>

<details>
<summary><code>benchmark_user_data_restore.py</code>: the user-data restore</summary>

Builds a synthetic library of journaled duplicate removals, a Plex-like database backup and an
in-process Plex. It injects the latencies a real installation pays per removal and per target: a
file-existence check of each retained copy and a frame read of each removed copy in managed
recovery (both on a network share), a Plex path lookup, and a Plex metadata request. It prints one
JSON document: per operation its wall time and the phase timings it reports, the call counts of
each simulated latency, and the settings used. The "Library" paths are never created; their
existence and frame reads are simulated.

| Flag | Default | Meaning |
|---|---|---|
| `--removals` | 3,000 | Journaled removals |
| `--backup-tracks` | 40,000 | Tracks in the Plex backup |
| `--stat-ms`, `--frames-ms` | 2.0, 12.0 | File-existence check and frame read latency |
| `--plex-path-ms`, `--plex-batch-ms` | 60.0, 150.0 | Plex path lookup and metadata request latency |
| `--repeat` | 1 | Runs audit, preview and execute again on the same server object, so the backup and frame caches apply |
| `--seed` | 7 | Random seed |
| `--output-dir` | required | The only folder the script writes |

```powershell
uv run python scripts/benchmark_user_data_restore.py --removals 3000 --output-dir out
```

</details>

<details>
<summary><code>benchmark_research_lane.py</code>: research beside writes</summary>

Runs a real `AutomationService` with a real database, the writer lease and its guard as a server
holds them, the real run manager and the real process-wide provider rate limiter. Research runs
`library.deep_research` through the real lane dispatch, each track making `--requests` provider
requests through the shared limiter with `--latency` seconds of network time and one short cache
write each. Writes run `library.full_auto.execute` with a Full Auto stand-in shaped like a measured
track (preparation with provider requests, an apply with `--apply-transaction` seconds inside a
write transaction, and Plex waiting). Three schedules over the same `--groups` x `--tracks`:

- `sequential`: research a group, then write it, then the next;
- `pipelined`: research group N+1 as a run beside the write run of group N;
- `pipelined_setting_off`: the same driver with `research_lane_concurrent` off, so the lanes take
  turns.

Times are real seconds divided by `--scale` (default 25: one real minute is 2.4 s).
Overlap is the intersection of the paired operation runs' recorded start and finish times.
Other flags: `--groups` (6), `--tracks` (24 per group and lane), `--write-requests`,
`--work-root` (default: the system temporary folder), `--keep`, `--output`.

```powershell
uv run python scripts/benchmark_research_lane.py --output research-lane.json
```

</details>

<details>
<summary><code>benchmark_unify_plex_sync.py</code>: Plex work of a unification batch</summary>

Runs the real service code (the unification's Plex synchronization and exact-credit check,
`preview_plex_sync`, `execute_plex_sync`, the real `PlexClient`) against an in-process Plex that
indexes a renamed file as a new item only after a targeted scan of its folder, drops the album date
of a re-added file, and answers every request after a modeled cost (`COSTS`) on a fake clock. It
compares the earlier per-file lookup design (reported as `v0758`) with the current one (`v0759`),
reports per phase the requests by kind, the scan waits and the modeled seconds, and checks that
both runs leave every file's Plex item in the same state.

| Flag | Meaning |
|---|---|
| `--scan-request`, `--scan-file` | Seconds per targeted scan and per scanned file |
| `--contention` | Seconds added to Plex's running scans for every `file=` query answered while scanning (0: they do not slow each other) |
| `--refreshing-tail` | Seconds the refreshing flag stays set after the last scan |
| `--folders` | Files per renamed folder, `SIZE` or `SIZExCOUNT` items, comma-separated (e.g. `1x71,2x12,3`) |
| `--flag-only` | `plex_scan_end_on_activity` off: waits follow only the refreshing flag |
| `--output` | Write the result JSON there |

```powershell
uv run python scripts/benchmark_unify_plex_sync.py --contention 0.5 --output result.json
```

</details>

<details>
<summary><code>measure_duplicate_copies.py</code>: duplicate copies and re-ranking</summary>

Runs the `library.duplicates.audit` engine (`application/duplicate_copies`) on an inventory database
opened read-only and writes every group to a JSON Lines report in `--output-dir`. Media files are
only read: to compare audio (bounded by `--max-hashed-gb`) and for the bounded structural integrity
check of a kept copy never audited. From the report it measures groups and copies by proof kind and
folder relation, the groups that would carry reviewed metadata, and the disk space removal frees.

- The report applies the whole-album rules (setting Retain full albums,
  `duplicate_copies_keep_whole_albums`). A pilot holds each album decision's removable groups
  together, so a preview of the pilot never splits a losing album.
- `--collisions` cross-references a JSON object of path to refusal reason (for example the
  artist-name unification's `target_collision` files) with removable same-folder groups.
- `--plex-albums` cross-references a `plex.album_duplicates.audit` JSON Lines report.
- `--pilot` writes a recommended pilot of `--pilot-size` (50) removable groups, mixing same-folder
  and cross-folder groups and every proof kind: the group ids and member paths for
  `library.duplicates.remove.preview`.
- Other flags: `--summary`, `--workers` (4), `--limit-clusters`, `--dry-run`.

Re-ranking: `--rerank-report <report.jsonl[.gz]>` runs no audit. It ranks the removable groups of
an earlier report again, from the report's facts of each copy (audio, integrity, tags, name) and
the inventory's current tags and folders, without and with the folder fit
(`duplicate_copies_prefer_fitting_folders`). It writes the groups whose kept copy changes to
`rerank-changed.jsonl`. `--rerank-check-integrity N` checks the new kept copy of N changed groups
(a stable sample) with the structural audit in memory; `--rerank-pilot` names groups (a JSON list
of group ids) in the result.

```powershell
uv run python scripts/measure_duplicate_copies.py --database inventory.sqlite3 --output-dir out `
  --pilot pilot.json --summary summary.json --workers 6
uv run python scripts/measure_duplicate_copies.py --database inventory.sqlite3 --output-dir out `
  --rerank-report measurement-report.jsonl.gz --rerank-check-integrity 150
```

The tests check it on a synthetic library and that the database bytes are unchanged.

</details>

<details>
<summary><code>measure_plex_artists.py</code>: Plex artist items and merges</summary>

Runs the `plex.artists.audit` engine (`application/plex_artist_audit`) on an inventory database
opened read-only and the configured Plex server: GET requests only, one at a time (the artist
catalog and the track catalog; named cases add a few exact reads). The token comes from the saved
credential reference and is never printed. It writes to `--output-dir`:

- `plex-artists.jsonl`: a header, one line per artist item (class, identities, plan) and a summary
  line;
- `summary.json`: counts per class, repairable items and their steps, remedies, blockers,
  relations, timings, the merge counts (`merge`, `merge_settings`), and the cases named with
  `--case-title` and `--case-path` (both repeatable);
- `merges.jsonl`: the duplicate-artist merges;
- `pilot.json`: at most `--pilot-size` (20) repairable items (rating keys for
  `plex.artists.repair.preview`), mixing the classes and remedies, smallest items first;
  `--pilot-include <rating-key>` (repeatable) puts a repairable item first.

`summary.json` (and the printed summary) also holds `merge_spelling_choices`: for each choice of
`plex_artist_merge_multi_match_spelling` (`musicbrainz`, `most_tracks`, `review`) the merge counts
over the duplicate-artist groups, `merged_by_rule` and `duplicates_merged_by_rule` (the groups of
two or more agent matches the choice would merge, with their `identity_ids`) and
`spelling_review_reasons`. `multi_match_groups` counts the groups of two or more agent matches
without a decided spelling.

`--catalog-cache <file>` saves the Plex catalog there when the file is missing, or analyses the
saved catalog again without reading Plex.

```powershell
uv run python scripts/measure_plex_artists.py --database inventory.sqlite3 --output-dir out `
  --case-title "Artist Name" --pilot-include <rating-key> --pilot-size 20
```

The tests check it on a synthetic library and a saved catalog, and that the database bytes are
unchanged.

</details>

<details>
<summary><code>audit_path_limits.py</code>: names over 255 bytes</summary>

On an inventory database opened read-only, without touching any media file, it reports:

- `inventory`: every inventoried file whose write would create a name over 255 UTF-8 bytes under
  the earlier, unbounded naming (the in-place staged, Undo and rollback copies, a cover write's
  copies of its current name, the staged copy of the target the saved template renders, and that
  rendered name under the old character-only cap); how many still would under the current bounded
  names (none is expected); and which files write readiness refuses (`not_writable_path`, by role,
  with no full-path limit and with the 259-character one);
- `journal`: the file Applies whose recorded staged name is over 255 bytes, by their latest event,
  and the bulk Applies the journal records as compensated after an `OSError`, with the members they
  rolled back.

```powershell
uv run python scripts/audit_path_limits.py --database inventory.sqlite3 --output report.json
```

</details>

<details>
<summary><code>measure_activity.py</code>: Activity's reads</summary>

Opens an inventory database (a backup snapshot, for example) strictly read-only: SQLite
`mode=ro&immutable=1` and `PRAGMA query_only`, without migrations or `AutomationService`, so no
`-wal` or `-shm` file appears and nothing is written. `immutable` reads the main file only, so a
`-wal` file beside it is ignored (the report says so); measure a closed or snapshotted database.

It times `read_activity` (`application/activity_feed`) for the default first page (200 rows,
`history.activity`'s default) and the desktop's page (1,000), each filter (Everything, File
changes, Decisions, Duplicates, Plex, Tools, Scans) and one search (`--query`, default `the`) at
200 and at 1,000 rows, then `history.activity.detail` (`find_entry` and `read_activity_detail`)
for the newest `--details` rows (3) and the newest batch, single-file write and decision group.
It prints the timings and row counts, what the default read read (journal heads, decisions and
the Applies looked up for them, batch intents, batch sources, members' facts) and the seconds of
each phase. Every read is cold by default (the process's facts cache, `clear_fact_cache`, is
emptied first); `--warm` keeps it, as the desktop and the automation server do. `--repeat N`
reads each N times and shows the median; `--json` prints everything as JSON. The operating
system's file cache is not emptied: the first run on a database nothing read recently is slower
on a spinning disk.

```powershell
uv run python scripts/measure_activity.py --database inventory.sqlite3 --repeat 3
```

The test runs it on a synthetic sandbox database after a real Apply and checks that the database
bytes are unchanged and that no other file appeared beside it.

</details>

## Current release artifacts

For `v0.2.0`:

```text
f8f0fa1c2ad0330cb14a862b775a184dcea3b9781d56fb10358cec61f45f1620  beatneat-0.2.0-py3-none-any.whl
078c4c9596bd976912e1f86ec42895c9b1aa646a4dd49b69558bc69ce9fe4a4e  beatneat-0.2.0.tar.gz
```

The release page is <https://github.com/DanTheRealMan/beatneat/releases/tag/v0.2.0>. Its
baseline was 660 passing tests and 85.57 % statement coverage, from a tree of 92 production Python
files, 57 test Python files and 25 migrations. Future releases publish and document their own
identities; never edit these historical checksums.

## UAT matrix

### Read-only production-library UAT

Allowed: launch, scan, filter, page, inspect tags, fingerprint, opt-in identify, view Review and
History, cohort analysis, artwork discovery and preview, duplicate grouping, exact-byte
verification, cancel, restart and diagnostics. Capture before and after file inventory facts and
confirm the source media is unchanged.

### SMB reliability check

Run the bounded read-only command before a pilot on a network share:

```powershell
uv run beatneat smb-check --root "\\nas\music" --timeout 30
```

Record results for normal access, a transient disconnect and reconnect, an unavailable share,
read-only access, long UNC paths, names differing only by case, and a file identity that changes
between stat, read and stat. The command never creates a share entry and returns only counts,
state, latency and a sanitized error class. Deterministic fault injection lives in
`tests/unit/application/test_smb_validation.py`; it does not replace a controlled real SMB pilot.
Never use a production library to simulate write failures.

### Isolated application state for manual UAT

> [!WARNING]
> Never launch writable UAT against the normal per-user database.

Create a new guarded sandbox whose absolute name starts with `beatneat-uat-`:

```powershell
$UatRoot = Join-Path $env:TEMP ("beatneat-uat-" + [guid]::NewGuid())
uv run beatneat seed-uat --root $UatRoot
uv run beatneat launch-uat --root $UatRoot
```

- `seed-uat` refuses existing, relative, broadly named or incomplete roots.
- It derives the application paths under that root, creates one owned synthetic fixture and an
  external backup directory, and saves conservative offline settings, including
  `update_check_schedule: on_request`, so a launched sandbox never checks GitHub on its own.
- It runs the real scan, fingerprint, identification and Review services. The completed
  `uat-sandbox.json` marker records the exact original identities. It does not approve the Review
  proposal, bind execution snapshots or create transaction events.
- `--format mp3|flac|ogg|opus|ape|mp2|wma` (default `mp3`) seeds the fixture in that container
  (`audio/synthetic_media.py`). The FLAC and MP2 fixtures decode. The Ogg Vorbis, Ogg Opus,
  APE and WMA containers carry placeholder audio for exercising the writable workflow.
- `launch-uat` validates the completed marker before it passes those isolated paths to the desktop
  bootstrap. Repeat it for restart and Undo testing; it never changes `APPDATA` or `LOCALAPPDATA`.

If `ffmpeg` is installed, an additional acoustically valid generated fixture can go into the
sandbox, but it does not inherit the seeded Review proposal:

```powershell
$Media = Join-Path $UatRoot "media"
$env:MP3_UAT_MEDIA = $Media
ffmpeg -hide_banner -loglevel error -f lavfi -i "sine=frequency=440:duration=3" `
  -codec:a libmp3lame -q:a 9 (Join-Path $Media "synthetic-tone.mp3")
uv run python -c "import os; from pathlib import Path; from mutagen.id3 import ID3,TIT2,TPE1,TALB; p=Path(os.environ['MP3_UAT_MEDIA'])/'synthetic-tone.mp3'; t=ID3(); t.add(TIT2(encoding=3,text=['Synthetic Tone'])); t.add(TPE1(encoding=3,text=['MP3 Cleaner UAT'])); t.add(TALB(encoding=3,text=['Synthetic Fixtures'])); t.save(p)"
Get-FileHash -Algorithm SHA256 (Join-Path $Media "synthetic-tone.mp3")
```

Never download copyrighted media or copy production files into a writable sandbox. `ffmpeg` is an
optional external fixture prerequisite for developer workstations and is not installed by the
Python project. The self-hosted CI runner image includes it, so native MP4/M4A regression tests
always generate their synthetic fixtures.

The regression suite exercises the seeded keep-current Apply/Undo, standardized move/Undo, artwork
preview/embed/Undo, restart-safe Undo and occupied-destination refusal through desktop controls.
Checkpoint injection, concurrent pathname replacement and ambiguous recovery stay lower-level
temporary-directory tests, because reproducing them manually would need unsafe timing or process
interruption. Never improvise raw SQL inserts to create Review or execution authority.

The supported seed-to-UI workflows are recorded in `tests/ui/test_uat_workflow.py`; seeder
isolation and the no-authority guarantees are in `tests/integration/test_uat_seed.py`.

### Automated UI sweep

`scripts/ui_sweep.py` (0.8.34; writes and CPU use since 0.8.35) is a developer tool that drives
the desktop's functions inside the desktop process and records what goes wrong. The application
never imports it. Run it before a release that changes pages, and after responsiveness work: the
read-only functions on a copy of a production database, the writes on the large synthetic
sandbox (`scripts/seed_scale_sandbox.py`, below).

- **What it does:** it starts the desktop in its own process (Qt's offscreen platform unless
  `--visible`), finds the main window and posts one step at a time to the GUI thread. The steps
  come from a whitelist of safe actions per page: every workspace with its tabs and subviews,
  search and filter boxes (a matching query, a no-match query, clear), column sorting, row
  selection and rapid re-selection, scrolling long tables end to end, the arrow keys, hover
  cards, the Why this proposal panel, context and More menus (opened and closed without choosing
  anything), read-only dialogs (opened, checked and cancelled), keyboard navigation and read-only
  tools (Audit, Preview, Compare copies, Analytics export to the run folder).
- **What it records per step:** the synchronous time on the GUI thread and every GUI stall over
  `--stall-ms` (default 100 ms) with the sampled GUI-thread stack (a 10 ms heartbeat and a
  watchdog thread); whether the expected result appeared within the step's limit; and every
  error: `sys.excepthook`, `threading.excepthook`, Qt warnings and criticals, dialogs that open
  unexpectedly (their text is captured, then they are closed without choosing a button), the
  error-level events of the sandbox's diagnostic log, and the safety guards' refusals. Since
  0.8.35 also the process's CPU time over the step (every thread, not child processes): `cores`
  is CPU time divided by wall time, about the cores the step kept busy. A step writes its line
  only once the watchdog is quiet, and the summary takes each step's stalls from
  `stalls.jsonl`, so a stall that ends while the step settles is the step's.
- **Safety:** without `--writes` it never chooses Apply, Approve and Apply, Rename, Remove, Recycle,
  Undo, Repair, cover writes, Full Auto, tranche or batch runs, Plex writes, Take over writing, Free
  recovery space, Make the database smaller or restores. Behind the whitelist, guards refuse and
  record file writes, moves and deletions outside the sandbox and the run folder, the recycle bin,
  Plex commands and refresh URLs, HTTP methods other than GET and HEAD, connections to the
  production API server (127.0.0.1:8765), every non-loopback connection in the synthetic sandbox,
  keyring writes, opening URLs and folders, playback and external programs that would write files.
- **Writes (`--writes`, the synthetic sandbox only, 0.8.35):** the file writes run too, each the way
  a user runs it (its confirmation is pressed by the sweep) and each checked:
  1. the files are chosen and hashed (SHA-256) and the journals' high-water marks taken,
  2. the write runs,
  3. the result is checked on disk and in the database (a committed journal event, the files' bytes
     changed, the tags and the inventory rows hold the proposed values; for a rename the old path
     gone and the bytes kept; for a removal the same bytes in the sandbox's own recovery folder),
  4. then Undo runs the way a user reaches it (Home, an Activity row, the journals, Review) and
     every file's bytes must be back (SHA-256).
- A removal into the recovery folder has no Undo in the desktop in 0.8.34, so that scenario's
    Undo step fails until one exists (finding U-14 of part QC).
  - Covered: Approve and apply now, Apply the selected changes, Approve then the Apply bar (bulk),
    Rename only (with a naming template chosen in Settings first and put back after), Move to the
    Recycle Bin (a copy), Scan now over the whole library, Add folder then Scan now, Process to
    approval (runs recorded, bytes unchanged), and the Settings values (starting profile, Text size,
    Row height: chosen, saved, checked in the database, put back).
  - Each write's status line is recorded, and a job that fails (a FAILED Activity event in the log)
    is an error of its step.
  - Before a write run the sweep refuses unless the sandbox is inside
    `C:\Temp\mp3-cleaner-test-temp`, its recovery folder is inside it, and `scan_sandbox_paths`
    finds no stored path outside it.
  - In a write run the sandbox's files count as network files, so a removal takes the
    managed-recovery branch into the sandbox's recovery folder (the Windows Recycle Bin stays
    refused).
  - In the synthetic sandbox every HTTP request is answered offline with a valid empty result
    (Research and Deep research run their real code and end with no match) and Identify and
    fingerprints use offline doubles that answer from the sandbox's own tracks; a write run switches
    the sandbox's online providers on for them (the AcoustID credential reference is a name nothing
    looks up).
- **Environments:** never the live database, the running API server or the open desktop.
  - `--env prod-copy --sandbox DIR`: a copy of a production database at
    `DIR\localappdata\DanTheRealMan\MP3 Cleaner\v0\inventory.sqlite3`. The sweep starts a helper
    process that holds the copy's writer lease (kind `automation API server`), so the desktop is
    read-only as it is beside the API server, and points the application folders, TEMP and TMP
    into the sandbox. Database-writing steps never run here. `--heavy` adds what reads the whole
    library (Compare copies, the file-reading audits); without it those audits are listed as not
    started.
  - `--env uat --root DIR`: a `seed-uat` sandbox (`beatneat seed-uat`, or the large one made by
    `scripts/seed_scale_sandbox.py`). `--db-writes` adds the database-only steps (a Settings save
    and Discard, Approve without Apply, U, Keep as is, a field lock, Always show advanced, the
    theme switch); `--writes` adds the file writes above (and the database-only steps). Keep as
    is cannot be undone from the window, so seed a new root for each write run.

```powershell
.venv\Scripts\python.exe -I scripts\ui_sweep.py --env uat --root $UatRoot `
  --out C:\Temp\sweep\uat-1 --db-writes
.venv\Scripts\python.exe -I scripts\ui_sweep.py --env uat --root $ScaleRoot `
  --out C:\Temp\sweep\uat-writes --writes [--pages writes] --settle 120
.venv\Scripts\python.exe -I scripts\ui_sweep.py --env prod-copy --sandbox C:\Temp\sweep-sandbox `
  --out C:\Temp\sweep\prod-1 [--quick] [--pages review,library] [--only "queue:|key "] [--captures]
.venv\Scripts\python.exe -I scripts\ui_sweep.py --summarize C:\Temp\sweep\prod-1
```

- **Options:** `--quick` takes fewer rows, columns, choices and repeats; `--pages` limits the
  pages; `--only REGEX` runs only the steps whose function matches (the page openings always
  run); `--stall-ms` sets the stall threshold; `--settle` the seconds after the window appears
  before the first step (default 20 in the synthetic sandbox, 90 on a production copy);
  `--inventory-only` opens each page and lists its controls.
- **Output** (`--out`): `steps.jsonl` (one line per step: page, function, passed or failed and why,
  synchronous ms, stalls, CPU ms and cores, errors, the menu, dialog or confirmation it opened),
  `stalls.jsonl`, `errors.jsonl`, `inventory.json` (every control seen per page), `touched.json`,
  `functions.csv` (every function: result, synchronous ms, longest stall, GUI ms, total ms, CPU ms,
  cores, whether it writes) and `summary.md` (per page passed and failed, the failed functions, the
  slowest steps, the serial bottlenecks (steps of 2 s or more that kept about one core busy), the
  longest stalls with their stacks, the grouped errors and the controls seen but never used, marked
  "writes or starts work" or "not in the whitelist"). `--captures` saves a PNG of each page (the
  window's own content only).
- **Adding a step:** add it to the page's `*_steps` function: an action run on the GUI thread
  and a check that returns true (or a short detail) once the result shows, or a `Fail("why")`.
  A step that writes the database sets `db_write=True`. A file write is a `WriteScenario`
  (choose, act, verify, an `UndoPath`), whose steps set `file_write=True` and run only with
  `--writes`; its confirmations are `Accept` rules and its disk and database checks run off the
  GUI thread (`off_gui=True`). Anything that could write Plex or a real library stays out; list
  it as not tested instead.

### Large synthetic sandbox (scale)

`scripts/seed_scale_sandbox.py` (0.8.35) builds a fully synthetic `seed-uat` sandbox at
production's scale, for the writes, scans, imports and file-reading audits that must not run on a
copy of production. The application never imports it.

- **What it makes:** `--tracks` (default 300,000, about twice production) real, small, invented
  audio files under `media\library` (tagged MP3s of 3 to 5 s and FLACs of 2 s, most with an
  embedded cover, in artist and album folders, with Various Artists compilations, multi-disc
  albums, about 400 genres, untidy folders and tags, copies elsewhere, unreadable and empty
  files), and the rows of a long-used library in production's proportions: inventory filled by
  the application's own inspector, gone tracks, fingerprints, identification runs, candidates
  and evidence, proposals waiting in Review (about 57 % of the tracks have candidates, about
  42 % wait), open decisions, reviewer decisions, cover facts, unsupported files, Activity
  events, provider history, and the journals (file Applies and cover writes, well over a million
  events; the newest 150 Applies and 50 cover writes keep their backups, so they can be undone).
- **Fully synthetic:** nothing is read from a production database (only the counts in
  `PRODUCTION`). Every stored path is inside the sandbox: `scan_sandbox_paths` checks every
  path-bearing column and every journal payload (compressed or not) and the build fails
  otherwise. `--check-paths ROOT` runs that check alone; the UI sweep runs it before each write
  run.
- **Valid history:** the journals are built with the application's own builders. The first
  `--guarded` transactions of each journal go in with every guard trigger active; the rest with
  the journal's triggers suspended and then restored. The schema must stay exactly what
  `create_database` made (compared at the end; a fresh database is compared with a table's items
  in any order, because two processes' fresh databases can order one table's CHECK constraints
  differently).
- **Parallel and deterministic:** a process pool writes and inspects the files, a thousand
  tracks a task; rows go in with batched transactions. The same `--seed` gives the same files
  and rows whatever `--workers`; only file times and file ids differ.
- **Output:** `scale-sandbox.json` in the root: counts, shape, sizes and each phase's time.

```powershell
.venv\Scripts\python.exe -I scripts\seed_scale_sandbox.py `
  C:\Temp\mp3-cleaner-test-temp\<you>\mp3-cleaner-uat-scale --tracks 300000 --workers 6
```

The root must be new, named `mp3-cleaner-uat-*`, and inside `C:\Temp\mp3-cleaner-test-temp`.

### Executable writable and recovery verification

The safe way to reproduce mutation checkpoints, concurrent pathname replacement, corrupt backups
and `RECOVERY_REQUIRED` is the automated temporary-directory suite:

```bash
uv run pytest -q -p no:cacheprovider \
  tests/unit/application/test_metadata_mutation.py \
  tests/unit/application/test_artwork_mutation.py \
  tests/integration/test_file_transaction_recovery.py \
  tests/integration/test_artwork_recovery.py \
  tests/integration/test_file_projection.py \
  tests/integration/test_artwork_projection.py
```

These tests create owned temporary data and inject the internal checkpoints needed to verify
occupied targets, changed source bytes, cancellation boundaries, recovery, Undo and replacement
races. If a listed path changes, locate the successor tests before running; never substitute
production media.

### UAT evidence record

Record one row per scenario:

| Field | Required evidence |
|---|---|
| Identity | UTC timestamp, branch, commit, tree, package version, wheel SHA-256 if packaged |
| Isolation | Guarded UAT root, completed marker, isolated application, media and backup roots |
| Fixture | Generation command, pre-action path/size/mtime/SHA-256; no private source path |
| Scenario | Exact controls or command, expected result, cancellation or injected checkpoint |
| Result | Exit status, relevant sanitized event IDs and states, post-action paths and SHA-256 |
| Undo/restart | Restart point, recovery classification, Undo result and restored SHA-256 |
| Accessibility | Keyboard path, focus and announcement evidence, confirmation wording |
| Verdict | Pass, fail or blocker with a linked issue; never silently waive a failed safety check |

> [!CAUTION]
> Never perform destructive UAT against production media. A successful read-only production scan
> does not authorize a later write.

## Evidence rules and common pitfalls

- Retain the complete command output, exit status, exact commit and tree, and artifact hashes.
- Timed-out, killed, obsolete, failed or output-less processes are not evidence.
- A test run started before the tree changed does not validate the changed tree.
- Clear inherited Python state for a fresh-wheel smoke; otherwise an agent package can shadow wheel
  dependencies.
- Use Twine through the pinned invocation (`uvx --from 'twine==6.2.0'`) when it is not installed in
  the project environment.
- Graphify exit zero does not prove a complete or synchronized corpus.
- Do not call a safety-filtered audit an approval or rejection when it produced no substantive
  verdict.
- Do not inspect `.env` while scanning or packaging.
- A plain local `pytest` run has no per-test timeout; pass `--timeout=180` when you want CI's
  limit.
- Desktop tests share a process within a Qt batch (a whole shard locally), so a
  test must not leave global Qt state behind. A simulated key event with a modifier leaves
  `QGuiApplication.keyboardModifiers()` set on the offscreen platform (a later `selectRow()` then
  extends from a stale anchor); `tests/ui/conftest.py` releases it after each test.

## See also

- [Contributing](../CONTRIBUTING.md): the workflow and the gates a pull request passes.
- [Development](development.md): local setup and the lower-level details.
- [Developer guide](developer-guide.md): the repository map and a first session.
- [Documentation style guide](developer/documentation-style.md): the documentation checks.
