# Contributing to BeatNeat

BeatNeat is a safety-sensitive Windows desktop application that changes user media only through
reviewed, transactional workflows. Contributions are welcome when they preserve that contract. This
page explains how to set up a development environment, the test-driven workflow, the boundaries
every change must keep, and what a pull request needs.

## Contents

- [Before you start](#before-you-start)
- [Development environment](#development-environment)
- [Test-driven changes](#test-driven-changes)
- [Functional interface parity](#functional-interface-parity)
- [Security and data safety](#security-and-data-safety)
- [Database and migrations](#database-and-migrations)
- [UI and accessibility](#ui-and-accessibility)
- [Documentation and the generated graph](#documentation-and-the-generated-graph)
- [Pull request workflow](#pull-request-workflow)

## Before you start

Read, in order:

1. [`AGENTS.md`](AGENTS.md): the repository-wide operating and security rules.
2. [`docs/developer-guide.md`](docs/developer-guide.md): the architecture and the repository map.
3. [`docs/project-status.md`](docs/project-status.md): the implemented scope, known limitations and
   roadmap.
4. [`docs/testing-ci-release.md`](docs/testing-ci-release.md): the local, CI, Graphify and release
   gates.
5. The relevant specialized guide in the [documentation index](docs/README.md).

> [!IMPORTANT]
> Open a GitHub issue before you start a large feature or a schema or security redesign, so the
> approach can be agreed first.

BeatNeat is licensed under the GNU General Public License, version 3 or later
(GPL-3.0-or-later; see [`LICENSE.md`](LICENSE.md)). Contributions are accepted under the same
license (inbound = outbound): by submitting a contribution you license it under
GPL-3.0-or-later.

## Development environment

| Requirement | Notes |
|---|---|
| Windows | For release-equivalent UI and file-system behavior. |
| Python 3.12 or newer | CI uses Python 3.12.10. |
| [`uv`](https://docs.astral.sh/uv/) | CI uses 0.12.1. |
| Git | |
| Chromaprint `fpcalc` 1.6.0 (optional) | The official build, for local fingerprint integration work. |
| ffmpeg (optional) | For the tests and features that decode audio (audio-quality analysis, conversions). |

Bootstrap from the repository root:

```bash
uv sync --frozen
uv run beatneat --version
uv run beatneat --help
uv run pytest -q -p no:cacheprovider tests/test_bootstrap.py
```

Launch the application with `uv run beatneat`. On headless test systems set
`QT_QPA_PLATFORM=offscreen`.

- **Writable acceptance testing.** Use the guarded `seed-uat` and `launch-uat` commands documented
  in [`docs/testing-ci-release.md`](docs/testing-ci-release.md). They create a new, service-driven
  synthetic sandbox and grant no write authority. Never unlock Apply by inserting Review decisions
  or execution snapshots through raw SQL.
- **Dependencies.** Never install from an unreviewed dependency file or change `uv.lock`
  unintentionally. If dependencies change, explain why and include the lockfile diff.

## Test-driven changes

Use test-driven development for behavior changes:

1. Reproduce the issue or requirement in the smallest appropriate test.
2. Run the focused test and keep the expected failure.
3. Implement the minimum coherent fix.
4. Run the neighboring and sibling-path tests.
5. Run the complete applicable quality gates.

| Folder | What it tests |
|---|---|
| `tests/unit` | Pure policies, validation, adapters, repositories and small services. |
| `tests/integration` | SQLite, migrations, recovery, providers and end-to-end service composition. |
| `tests/ui` | pytest-qt workflows, accessibility, worker lifecycle and Qt state. |
| `tests/performance` | Bounded discovery, duplicate paging and scale behavior; every module sets `pytestmark = pytest.mark.performance`. |

> [!WARNING]
> Use synthetic media fixtures and temporary directories. Never point writable tests at a personal
> or production music library.

The full suite takes 45-80 minutes in one process. While iterating, run the affected files, then
`uv run pytest -m "not performance"` or `uv run python scripts/run_test_matrix.py --tier fast`, and
run the time-bound scale proofs (`-m performance`) on an otherwise idle machine.
[`docs/development.md`](docs/development.md) lists every option.

## Functional interface parity

A feature or behavior change is complete only when the same application capability is represented
in the shared automation catalog, the MCP server, the HTTP/OpenAPI API, the CLI and the relevant
documentation.

- Update those five surfaces together, including compatibility notes and examples when their public
  contract changes.
- Keep business and safety rules in the shared application layer; transport adapters must not
  implement weaker or divergent behavior.
- Add parity coverage for the shared operation and each applicable transport. When an interface is
  not applicable, explain why in the pull request and document the explicit exception instead of
  silently leaving it out.

## Security and data safety

Treat these as security boundaries, not implementation details:

- Review decisions do not by themselves authorize writes.
- Apply and Undo authority is exact, parent-bound, single-use and identity-bound.
- Durable intent precedes fallible file-system effects.
- Backups and staging are operation-unique and verified.
- Promotion never replaces an occupied path.
- Cleanup never removes a path whose identity was not authorized.
- Recovery and projection are restart-safe and fail ambiguous states closed.
- Network requests are bounded, validated at every redirect and final URL, and cannot target
  private or local addresses.
- Credentials stay in the OS keyring; settings persist only opaque references.

> [!CAUTION]
> Do not inspect `.env` files or credentials. Do not include real paths, provider payloads,
> copyrighted audio or user database contents in tests, issues, logs, screenshots or pull requests.

Report a vulnerability privately as described in [`SECURITY.md`](SECURITY.md) (a GitHub private
security advisory, or the maintainer privately) rather than opening a public exploit issue. Include
the affected version, the boundary, a minimal synthetic reproduction and a suggested containment,
and do not test destructive cases against real media. Bugs and feature requests use the issue
templates under `.github/ISSUE_TEMPLATE`.

## Database and migrations

The Alembic revisions live in `src/beatneat/db/migrations/versions`; the newest one there is the
schema head. Every schema change must:

- add a new Alembic revision, and never alter a published one;
- support the intended upgrade path and a safe downgrade;
- keep historical and audit data unless an explicitly reviewed migration says otherwise;
- update the SQLAlchemy models, repositories, triggers, tests and documentation together;
- pass a downgrade and re-upgrade round trip from the previous supported revision.

SQLite triggers are defense in depth against direct SQL; do not rely on repository validation alone.

## UI and accessibility

- Preserve keyboard navigation, accessible names and descriptions, stable focus, color-independent
  state, reduced motion, high-DPI behavior and pointer targets of at least 24 x 24 pixels.
- Long-running scan, fingerprint, provider, duplicate, hashing and artwork work stays off the UI
  thread.
- Add pytest-qt coverage for visible behavior and for cancellation and shutdown paths.

## Documentation and the generated graph

Update the relevant Markdown when features, limitations, schema, provider behavior, dependencies,
quality gates or release policy change:

- describe current behavior by topic; version-by-version history belongs only in `CHANGELOG.md`,
  which gets a short entry for every version;
- [`docs/project-status.md`](docs/project-status.md) is the maintained status and roadmap
  snapshot, and GitHub Issues is the live work tracker;
- the [documentation index](docs/README.md) lists every page.

The architecture graph is optional and local. Graphify builds it from the code, the tests and the
documentation into `graphify-out/`, which Git ignores, so a graph you build stays on your machine.
To build or refresh it:

```bash
env -u PYTHONPATH -u PYTHONHOME -u VIRTUAL_ENV \
  uv run --isolated --no-project \
  --with 'graphifyy==0.9.26' --with 'tree-sitter==0.25.2' \
  python -m graphify update .
```

Review `graphify-out/GRAPH_REPORT.md` and make sure the manifest has no missing or unmanifested
sources. [`docs/testing-ci-release.md`](docs/testing-ci-release.md#graphify-workflow) describes the
complete workflow and its validator.

## Pull request workflow

Create a focused branch and pull request, and do not combine unrelated refactors. A pull request
should include:

- the problem and its user impact;
- the design and an analysis of the safety boundaries it touches;
- the tests added and the commands actually run;
- screenshots or accessibility evidence for UI changes, made with synthetic data;
- migration and rollback notes when they apply;
- documentation updates;
- MCP, HTTP API, CLI, capability-catalog and documentation parity for functional changes, or an
  explicit reason why a surface does not apply;
- known limitations and follow-up work.

Before you request a review, run the full gate set in
[`docs/testing-ci-release.md`](docs/testing-ci-release.md), then inspect:

```bash
git diff --check
git diff --stat
git status --short
```

Commit and push focused work to your own branch or fork. Do not push to the upstream repository,
merge protected branches, rewrite shared history, create tags or publish release assets without the
maintainer's explicit authorization. Published fixes use follow-up commits; never amend or
force-push public history.
