# BeatNeat agent guide

This file is the entry point for AI coding agents working in this repository, and it applies to
the whole tree. It states the baseline, the rules that protect users' music libraries, and the
gates a change must pass. Human contributors should also read [`CONTRIBUTING.md`](CONTRIBUTING.md).
The full orientation is the [developer guide](docs/developer-guide.md).

## Source of truth

Use these sources, in this order:

1. The current code, tests, `pyproject.toml`, `uv.lock`, the Alembic migrations under
   `src/beatneat/db/migrations/versions/` and `.github/workflows/ci.yml`.
2. [`docs/developer-guide.md`](docs/developer-guide.md): architecture, module map, data flow,
   conventions and how-tos (adding an operation, a setting, a migration), with the per-mechanism
   detail in [`docs/developer-reference.md`](docs/developer-reference.md).
3. [`docs/project-status.md`](docs/project-status.md): implemented capabilities, known limitations
   and the backlog.
4. [`docs/testing-ci-release.md`](docs/testing-ci-release.md): quality gates, CI, Graphify,
   packaging and release.
5. The specialized documents listed in the [documentation index](docs/README.md).

Never assume a package, symbol, schema column, setting key, UI object name or provider behavior
without finding it in this tree.

## Baseline

| Item | Value | Check it in |
|---|---|---|
| Version | `0.9.13` | `pyproject.toml` |
| Platform | Windows desktop; Python 3.12 or newer (CI uses 3.12.10) | `pyproject.toml`, `ci.yml` |
| Tooling | `uv` 0.12.1 with the committed `uv.lock` | `ci.yml` |
| Schema head | `0213_duplicate_entries` (177 revisions) | `src/beatneat/db/migrations/versions/` |
| Interfaces | PySide6 desktop, CLI, HTTP API and MCP server over one `AutomationService` | `src/beatneat/automation/` |
| External tools | Chromaprint `fpcalc` (fingerprints), `ffmpeg` (conversions and audio checks) | Settings > Identification and research > Fingerprints; Settings > Audio and formats > Formats and conversion |

Media is written only by separately confirmed, journaled transaction services (metadata and path
Apply, artwork embedding, renames, conversions, repairs and recoverable removals), each with a
verified backup and Undo. Query Git when an exact commit or tree matters; never hard-code one in
logic or tests.

## First session

1. Read `README.md`, `docs/developer-guide.md`, `docs/project-status.md` and this file.
2. Run `git status --short`, `git branch --show-current` and `git log -5 --oneline`.
3. Run `uv sync --frozen`, then `uv run pytest -q -p no:cacheprovider tests/test_bootstrap.py`.
4. Inspect the relevant definitions, call sites, tests, migrations and nearby conventions.
5. Start every behavior change with a failing regression test.
6. Run the applicable quality gates below before handing work back.
7. Review `git diff --check`, `git diff` and `git status --short`.

## Non-negotiable safety rules

> [!IMPORTANT]
> These rules protect people's music libraries, their credentials and their data. They apply to
> every change, every test and every session in this repository.

- Do not inspect, print, copy, stage or commit `.env`, keyring values, tokens, credentials, user
  media, application databases, logs, backups or generated local runtime data.
- Production music libraries are read-only for development and UAT. Writable tests and
  demonstrations use temporary synthetic fixtures only. The single exception is a bounded recovery
  operation the user explicitly requests: preserve the current bytes first, bind every source,
  target and backup by exact size and SHA-256, prefer an existing transaction Undo, stage and fully
  decode any alternate candidate, keep an external recovery report, and never treat it as standing
  permission for later writes.
- Do not weaken Review, exact source identity, destination nonexistence, durable intent, backup,
  staging, verification, no-replacement promotion, projection, recovery or Undo checks.
- Do not add a media write outside the transaction services. History is evidence, not authority;
  Review decisions and execution snapshots are separate, single-use authority.
- Never auto-delete duplicates, silently prune transaction backups, auto-apply provider results or
  upload full audio. One exception (owner, 31 December 2026): new songs that arrive in an Inbox
  folder with a standing permission go through "a full auto processing". For these songs BeatNeat
  may apply provider results and decide about copies by itself, as far as the person allowed it in
  the window. A copy that it takes out goes to the managed recovery folder and Undo brings it back.
  Nothing is ever deleted for good. The backup, the checks, the record and Undo stay as for every
  write, and pruning backups or uploading full audio stays forbidden here too.
- Provider networking stays HTTPS-only, fail-closed, bounded, redirect-validated, public-address
  classified and address-pinned with hostname/TLS verification, independent of ambient proxies.
- Never use shell interpolation for file paths or provider data.
- Do not amend published history, force-push, tag, publish or upload release assets unless a
  maintainer explicitly asks for that operation.

Treat any change to filesystem transactions, SQLite authority, migrations, URL or network policy,
credentials, packaging or release identity as security-sensitive and add adversarial tests.

## Engineering conventions

- Python is typed and formatted with Ruff (line length 100); strict mypy covers `src`.
- Rules live in `domain`, orchestration in `application`, the shared operations in `automation`,
  persistence in `db`, external I/O in `providers`, `audio` and `filesystem`, presentation in `ui`.
- UI work stays keyboard-operable, screen-reader named, color-independent, reduced-motion aware,
  high-DPI safe and responsive, with pointer targets of at least 24 x 24 pixels. Background workers
  never touch widgets; stale callbacks are ignored.
- A schema change is a new additive Alembic revision with upgrade, downgrade and round-trip tests;
  never rewrite a shipped migration. SQL stays within SQLite 3.37.2.
- Append-only journals and their triggers are part of the safety boundary: repository validation
  and the database guard must agree.
- Curation rules are selectable settings with an informational; name them by what they do and by
  their setting key.
- Keep changes scoped; do not mix feature work with unrelated cleanup.

## Functional interface parity

A change that adds, removes, renames or changes functionality updates, in the same change:

1. the shared automation service and its capability catalog;
2. the MCP interface;
3. the HTTP API;
4. the command-line interface; and
5. the user and developer documentation, including the generated operation reference.

Transports validate, serialize, authenticate and delegate; they never hold business or safety
logic. Declare an intentional exception in the capability contract (`automation/interface_map.py`)
with its reason. `tests/unit/automation/test_v0769_interface_parity.py` names whatever drifted.
Safety, preview, confirmation, audit, recovery and Undo requirements apply equally to every
surface. The step-by-step recipe is in the developer guide.

## Quality gates

Use the exact commands in [`docs/testing-ci-release.md`](docs/testing-ci-release.md). At minimum,
for a code change:

```bash
uv sync --frozen
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run pytest -q -p no:cacheprovider <the tests you touched and their neighbors>
uv lock --check
```

Before submitting a candidate, run `uv run pytest tests/unit -n 6`, the affected `tests/ui`
files, and the standing checks below. Report any platform skip with its reason.

- `tests/ui/test_v0837rd2_design.py`
- `tests/ui/test_v08xr_menus_and_toolbars.py`
- `tests/ui/test_v0827u_settings_width.py`
- `tests/ui/test_v08xu_shell_banners.py`
- `tests/ui/test_v0767_retain_full_albums_setting.py`
- `tests/unit/test_theme.py`
- `tests/unit/db/test_v08xaf_required_triggers.py`
- `tests/unit/db/test_v0769_startup_foreign_keys.py`
- `tests/unit/automation/test_v0769_interface_parity.py`
- `tests/integration/test_installer_end_to_end.py`
- `tests/ui/test_v08xl_library_refresh.py`

CI runs every test once across twelve shards (four unit shards and integration use xdist, while
stateful and Qt stay serial), then combines coverage and enforces 85.0 % statements, 67.0 % branches
and 81.5 % combined (`scripts/verify_coverage.py`), followed by Ruff, mypy, pip-audit, Bandit, the
wheel and sdist build, exact-tree artifact verification and an isolated wheel smoke test. Run the
full sharded matrix (`uv run --extra plugins python scripts/run_test_matrix.py --tier full`) only
when a change warrants it. Qt tests use `QT_QPA_PLATFORM=offscreen`. Clear inherited
`PYTHONPATH`, `PYTHONHOME`, `VIRTUAL_ENV` and `PYTEST_DISABLE_PLUGIN_AUTOLOAD` when proving
an isolated run.

Regenerate generated content after changing its source, and never hand-edit it:

| Changed | Run |
|---|---|
| An operation, typed tool, route or catalog flag | `uv run python scripts/operation_reference.py --write` |
| A setting or its informational | `uv run python scripts/settings_details.py --write` |
| A table or column (a migration), or its description in `docs/data-model/descriptions/` | `uv run python scripts/data_dictionary.py --write` |
| A release version bump | `uv run python scripts/release_labels.py --write` |
| Markdown, Python, workflow or project metadata | Graphify, optional and local (see `docs/testing-ci-release.md`) |

## Documentation

Update documentation in the same change when behavior, schema, workflow, dependencies, safety
policy, known limitations or the backlog change. Keep `docs/project-status.md` truthful: nothing is
implemented until code and tests exist. Documents describe current behavior; the version history
belongs in `CHANGELOG.md`. Do not add hand-off or merge notes to the repository root.

## Handing work back

State:

- the files changed and why;
- the tests and gates actually run, with results, and any gate not run with the reason;
- migration, compatibility, security and data-safety impact;
- remaining limitations or follow-up work;
- the current `git status`.

Do not claim success from a timed-out, killed, output-less, obsolete-tree or failed process.

## See also

- [Contributing](CONTRIBUTING.md): the workflow every contributor follows.
- [Developer guide](docs/developer-guide.md): the full orientation.
- [Documentation style guide](docs/developer/documentation-style.md): how the documentation is
  written and checked.
