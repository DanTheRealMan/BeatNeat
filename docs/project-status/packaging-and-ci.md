# Packaging and CI

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Providers](providers.md)

| Capability | Current behavior |
|---|---|
| Builds | Wheel and sdist; a pinned PyInstaller 6.22.3 one-directory build and a non-elevating Inno Setup per-user installer with icon, migrations, assets, third-party notices and upstream license files |
| Guided installer | `install.ps1`, `install.cmd`, `install.sh` and `src/beatneat/installer`: side-by-side versions behind a pointer file, a journaled transaction with undo per step, a validation checklist, verified GitHub, folder, archive or git sources ([Testing, CI and release](../testing-ci-release.md#the-guided-installer)) |
| Supply chain | SHA-256 checksums, a CycloneDX 1.6 SBOM and in-toto/SLSA provenance; public-repository CI uses a commit-pinned attestation action |
| CI | Twelve shards across four lanes on GitHub-hosted Ubuntu 22.04 or an explicitly configured private pool, with branch coverage gates and checked-in duration balancing |
| Release tooling | `scripts/release_labels.py`, `scripts/operation_reference.py`, `scripts/settings_details.py`, `scripts/check_sqlite_package.py`, the release-artifact verifier and Graphify verification |

<details>
<summary>Packaging and CI: finer rules</summary>

- **Installer.** Development-host install, launch and uninstall pass; `fpcalc` is intentionally
  external. Update discovery offers only final, immutable, digest-bound Windows releases with a
  matching repository build attestation.
- **Setup candidates.** The [manual GitHub workflow](../testing-ci-release.md#building-setup-files-on-github)
  builds an unsigned installer and source archive for review. Its first hosted run is pending.
  See the draft [code signing policy](../code-signing-policy.md).
- **CI lanes.** Three unit parts collect disjoint files, followed by the stateful shards.
  The automation part runs as two case shards.
  Integration and Qt share a second group. Private pools run one job per matrix at a time.
  GitHub-hosted runners can run up to eight jobs per matrix. Unit and
  integration use xdist. Checked-in JUnit durations (`.github/ci-test-durations.json`) balance
  serial stateful, Qt and automation cases. Every test has a timeout and a timing record. All twelve branch
  coverage files combine before the three coverage gates. A private pool runs one workflow at
  a time. Hosted runs cancel superseded same-branch runs. The Qt image includes `ffmpeg` for
  synthetic native fixtures.
- **Linux specifics.** ffmpeg 4.4.2: the audio-quality decode runs ebur128 on its own output; tests
  skip fsync (libeatmydata, and `PRAGMA synchronous=OFF` for test databases only); a failing Qt test
  does not abort its shard; the recovery volume label reads Windows paths on every host; CI runs on
  the bundled SQLite plus a fallback-floor step.
- **Linux desktop smoke.** The private Jammy lane stages an offline installer sandbox and checks
  that the installed app paints and closes with Qt's offscreen platform. The job is configured and
  awaits its first native run. [Linux desktop and installer smoke](../testing-ci-release.md#linux-desktop-and-installer-smoke)
- **macOS desktop smoke.** The arm64 job checks the installed desktop and native path, lease
  and recovery behavior. It has passed on GitHub's Mac runners for several releases.
  A person has yet to try the app on a Mac.
  [macOS native smoke](../testing-ci-release.md#macos-native-smoke)
- **Headless Docker.** The Linux x86-64 image passed a local smoke for the CLI, loopback HTTP and
  stdio MCP. The offline build uses a pinned local OCI base and a locked wheelhouse. A manual
  CI smoke runs on a dedicated private runner with pre-staged inputs.
  [Headless Docker](../user-guide/docker-headless.md)
- **Test infrastructure.** Migration round trips start from a per-process template; the two full
  migration-chain round trips have their own 600 s bound; performance proofs run beside the serial
  shards. The C watchdog dumps stacks at 600 s. The matrix runner records each process's running
  test and its watchdog deadline (`current-test-<shard>-<worker>.txt`). After a dump, it kills the
  shard if a current test exceeds its recorded deadline plus 120 s. `tests/ui/conftest.py` flushes
  deferred deletes before each desktop test. Tests do not depend on listing or thread order. A unit
  test requires every settings field to have details (each part non-trivial, every Literal value and
  both switch states named) and the generated document to be current.
- **Tools.** `scripts/release_labels.py --write` rewrites version labels (no released version is
  labeled "(unreleased)"; a hygiene test covers `src`; a label's line break is kept). The release
  artifact verifier reads every Git blob through one long-lived `git cat-file --batch`. Graphify
  verification compares the Git corpus, manifest, JSON graph, embedded HTML identities and report
  counts, removing only volatile commit, date and mtime fields. `scripts/audit_path_limits.py`
  audits (read-only, `mode=ro`, `PRAGMA query_only`) files whose writes would create over-long
  names, refused files and the journal's over-long staged names; `scripts/benchmark_bulk_writes.py`
  counts every file-system call of a bulk write per phase and thread and models a share's time;
  `scripts/benchmark_unify_plex_sync.py` runs the real sync code against an in-process Plex on a
  fake clock.
- **Details.** [testing-ci-release.md](../testing-ci-release.md) describes the gates, runners and
  release steps; [developer-guide.md](../developer-guide.md) and
  [developer-reference.md](../developer-reference.md) describe the code.

</details>

**[Project status](../project-status.md) > [Current capabilities](../project-status.md#current-capabilities)** · Previous: [Providers](providers.md)
