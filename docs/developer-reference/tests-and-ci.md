# Tests and CI

**[Developer reference](../developer-reference.md)** · Previous: [Providers and network](providers-and-network.md)

Test seams, fakes and structural checks. Commands and gates are in
[`testing-ci-release.md`](../testing-ci-release.md).

For a Programs pin update in `installer/programs.py`, verify the versioned HTTPS URL, exact
size, SHA-256 and signed asset path, then update the platform pin tests.

<details>
<summary><strong>Try a conductor search in Kodi, Navidrome and MPD</strong></summary>

Use the same synthetic files for each trial. Only report what you could find after a fresh
import, with the player version and settings you used.

Use a test laptop with ffmpeg on PATH. Its encoders need to include libmp3lame, FLAC,
libvorbis, libopus and AAC. From the checkout, run this once in PowerShell.

```powershell
$samples = Join-Path $env:TEMP "BeatNeat-Conductors"
uv run --frozen python scripts/conductor_samples.py $samples
```

Choose a new folder each time. The script refuses an existing one. Import only a complete set
with `README.txt` and `SHA256SUMS.txt` beside the two libraries. Keep the originals read-only
for the trials. If you copy the files, compare their SHA-256 hashes with the list.

1. Start with a disposable, empty local library. Turn off online lookups and tag changes.
   Import only `without`. Repeat with `with` in a second empty library. Keep the settings
   identical. Importing the parent folder can merge the two copies.
2. Each library has 18 five-second tones, three per album. Check MP3 with ID3v2.3 and ID3v2.4
   separately, then FLAC, Ogg Vorbis, Opus and M4A. The album name includes the format.
3. Check the song details, then try to find the songs by conductor. Record a general text
   search separately from a conductor filter. A name displayed on a song does not establish
   that you can search by role.

| Player | What to try in an isolated test setup |
|---|---|
| Kodi | In a profile with its own music library and sources, add just the test folder and scan it. Inspect the song credits and try browsing by role. |
| Navidrome | Use a separate data folder and point the test instance at just the chosen music folder. Scan it, then try the conductor role in a song filter or smart playlist. |
| MPD | Give the test instance its own music directory and database. Update the database and try listing and finding conductors through a local client. |

The control library should have no conductor. In `with`, check these results for **each**
format. The conductor name occurs only in the conductor tag.

| Conductor | Tracks to look for |
|---|---|
| Mira Dahl | 01 River Suite (Take 1) and 03 Summer Rain |
| Éva Sol | 02 River Suite (Take 2) |

The first two tracks share a work. Summer Rain has no work tag. Willow House Ensemble should
remain the song and album artist, with Nora Field as composer. Record the player and client
versions, settings, format, imported count, names displayed and exact tracks found in each
library. Note merged or missing tracks and unavailable filters separately.

**Test orchestras and soloists as well**

For Plex, Jellyfin, Emby, Navidrome and Kodi, use the expanded trial in a **new** folder:

```powershell
$credits = Join-Path $env:TEMP "BeatNeat-Classical"
uv run --frozen python scripts/conductor_samples.py --classical $credits
```

Use the same two empty libraries and offline procedure above. Keep the player and client
versions, options and number of imported songs with the results. Work on a copy of
`trials.csv` outside the libraries. For each name and format, first record where the player
**displays** it, then record the tracks a **search** returns. A missing filter is different
from an empty result. Check both soloists on the first track. MP3 with ID3v2.3 has no separate
soloist field in this trial, so a missing soloist there is intentional.

The expected column lists track numbers from the synthetic credits. It does not describe
what a player supports. Blank result cells mean that nobody has recorded a trial yet.

</details>

<details>
<summary><strong>Check single-file cue boundaries</strong></summary>

`application/cue_segments.py` calculates sample ranges, not output files. It accepts one
matching WAV or FLAC basename and 2 to 99 consecutive audio tracks with one `INDEX 01`
each, starting at zero. The supplied sample rate and exact frame count determine the
boundaries. Pregaps, extra indexes, multiple files and fractional samples get no plan.
Titles and performers are optional labels, never filenames.

Run `tests/unit/application/test_cue_sample_continuity.py` with ffmpeg to include FLAC.
The test puts different pulses on each side of a cut, in both channels, at 44.1 and 48 kHz.
It compares the decoded slices and the full reassembled stream, including the last 17 frames.
This tests the planner only. The writer, its proof, an interruption at each step and Undo are in
`tests/unit/application/test_v0913_split_writer.py` and
`tests/unit/automation/test_v0913_split_album_operations.py` (0.9.13).

</details>

<details>
<summary><strong>Documentation contract</strong></summary>

`docs/business-logic.md` ("How BeatNeat works: business logic and settings") holds the
decision rules, their governing settings, hard-coded limits (with source locations) and known
caveats. When a behavior or setting changes, update that document and
`ui/documentation_business_logic.py`; `tests/unit/test_documentation_contract.py` enforces setting,
link, operation, icon and diagram coverage.

</details>

<details>
<summary><strong>Test files by mechanism</strong></summary>

- `tests/integration/test_v0738_roll_forward_recovery.py`: file Apply roll-forward.
- `tests/unit/automation/test_v0738_roll_forward_full_auto.py`: a failed in-place promotion through
  Full Auto, then recovery on restart or through History.
- `tests/unit/automation/test_v0738_stale_inventory.py`: stale inventory rows.
- `tests/unit/application/test_v0738_artwork_roll_forward.py`: artwork promotion roll-forward.
- `tests/unit/automation/test_v0739_written_twin_versions.py`: written-twin version changes.
- `tests/integration/test_v0739_artwork_roll_forward.py`: artwork recovery roll-forward.
- `tests/unit/domain/test_source_damage.py`: source damage classification.
- `tests/unit/db/test_v0740_damaged_source_filter.py`: the damaged-source SQL filter.
- `tests/unit/application/test_v0740_mp4_integrity.py`: the MP4 structure audit.
- `tests/unit/automation/test_v0740_damaged_sources.py`: damaged sources, with HTTP, MCP and CLI
  parity.
- `tests/ui/test_v0740_damaged_sources.py`: the desktop damaged-sources tab.

</details>

<details>
<summary><strong>Test-run watchdog</strong></summary>

`faulthandler_timeout = 600` in pyproject, without exit (exiting hangs a Windows process whose GIL
is held). `scripts/ci_shard_plugin.py --ci-current-test-file` and `scripts/run_test_matrix.py`
(`current_test_base`, `running_tests`, `timeout_report`, `watchdog_dumped`,
`WATCHDOG_GRACE_SECONDS` 120, `_stop_process_tree`) report the current test and stop the shard
after a dump, once a running test has exceeded its own timeout and the watchdog budget plus grace.
See `tests/unit/test_run_test_matrix.py`.

</details>

<details>
<summary><strong>Qt test rules</strong></summary>

Never use `QTest.qWait` / `qSleep` in tests: they keep the GIL. Every job must release its worker
before dropping it (the AST guard in `tests/ui/test_v0756_worker_release.py`).

</details>

<details>
<summary><strong>SQLite portability</strong></summary>

`tests/unit/db/test_v0794_sqlite_portability.py` statically scans every SQL text for syntax newer
than `MINIMUM_SQLITE_VERSION`, checks the migrated triggers, and checks that the CI shards equal
`scripts/run_test_matrix.TEST_SHARDS`.

</details>

<details>
<summary><strong>Token store in tests</strong></summary>

`tests/conftest.py` replaces `automation/access.token_store_factory` with a memory store for every
test, together with `default_token_directory`.

</details>

<details>
<summary><strong>Benchmarks</strong></summary>

- `scripts/benchmark_bulk_writes.py`: `IoMeter` counts opens, attribute queries, `fstat`, flushes,
  renames, server-side copies (`_winapi.CopyFile2`, which `shutil.copy2` uses on Python 3.12),
  cold and warm bytes per phase and thread; `SHARE_COSTS` holds a reference network share's
  measured and calibrated costs; `--journal-events` fills the benchmark's own journal (triggers and
  CHECKs suspended there only). Tests: `tests/unit/test_benchmark_bulk_writes.py`.
- `scripts/benchmark_unify_plex_sync.py`: `BusyPlex` (serial folder scans on a `FakeClock`,
  substring `file=`, `sort=id:desc`, catalog passes, edits), `COSTS`, `--folders 1x71,2x12,...`,
  `--contention`, `--scan-request`, `--scan-file`; the tests reuse `benchmark_service`,
  `plex_for` and `build_scenario` (`tests/unit/test_benchmark_unify_plex_sync.py`).

</details>

<details>
<summary><strong>Plex fakes</strong></summary>

- Playlist-carry `FakePlex` (purges and relinks; reused by the duplicate-copies tests).
- `FakeArtistPlex` (artist-name tests; `album(subformat=)`, `.catalog_lag`, `.unfiltered`,
  `.artist_children_requests()`, a scanning mode for the unify sync).
- `SplittingPlex` (one container per reparenting edit; `album(subformat=)`,
  `.new_album_subformat`, `.artist_children_reads`).
- `MergingPlex` (Plex's artist merge and its sort-title behaviour).
- The synthetic Plex of the artist-repair tests (field locks, unmatch and match, reparenting, a
  Plex that files a track back).



- `tests/unit/automation/plex_fakes.py` `FakePlex` (read-only).
- `SplittingPlex` (`tests/unit/automation/test_v0749_plex_album_splits.py`).
- The playlist-carry `FakePlex` (`tests/unit/automation/test_v0745_plex_playlist_carry.py`) and
  `ScanningPlex` built on it (`tests/unit/automation/test_v0786_removed_folder_rescan.py`: Plex's
  folder scan and its empty-trash setting).
- A Plex fake with added times (`tests/unit/automation/test_v0785_various_artists.py`).

</details>

<details>
<summary><strong>Settings tests</strong></summary>

`tests/unit/automation/test_v0794a_settings_interfaces.py`, `tests/ui/test_v0794a_settings.py`;
`tests/unit/application/test_settings_profile.py` follows the current profile schema.

</details>

<details>
<summary><strong>Test module basenames</strong></summary>

- Test modules need unique basenames: the test folders are not packages (for example the desktop
  update-check tests are `tests/ui/test_v0772a_desktop_update_checks.py`, not a second
  `test_v0772a_update_schedule.py`).

</details>

<details>
<summary><strong>Credential fakes</strong></summary>

- No test can reach the user's credential store. `tests/conftest.py` gives each test an empty
  store in memory (`isolate_credential_store`, `tests/memory_keyring.py`), and
  `PYTHON_KEYRING_BACKEND` gives an empty one to every program a test starts.
- A test can put its own in-memory `keyring` module in `sys.modules`. `MemoryKeyring.refuse` makes
  the store fail at a chosen call.

</details>

<details>
<summary><strong>UAT sandbox research</strong></summary>

- The UAT sandbox fixture's offline research can run again (`_research_again`: the UAT seed's
  synthetic fingerprint, AcoustID and MusicBrainz answers).

</details>

<details>
<summary><strong>Fake Plex transports</strong></summary>

- A fake Plex transport that raises on unknown paths must answer `/activities` (the scan watch
  polls it); see `tests/unit/automation/test_v0759_unify_plex_sync.py`.

</details>

<details>
<summary><strong>Migration tests and the template database</strong></summary>

- `tests/conftest.py`'s template-clone wrapper passes `foreign_key_check` through to
  `upgrade_database_to_head`. Long migration round trips carry `pytest.mark.timeout(600)` (for
  example `tests/unit/db/test_v0795_sqlite_library.py`).
- Settings-profile schemas are pinned in `tests/unit/application/test_settings_profile.py`.

</details>

<details>
<summary><strong>Generated-document checks</strong></summary>

- `scripts/settings_details.py --check` (the "Settings in detail" section of
  `docs/business-logic.md`) and `scripts/operation_reference.py --check` (the argument reference
  and catalog columns of `docs/automation.md`) fail when the generated text is stale.
- `scripts/data_dictionary.py --check` (the pages of `docs/data-model/` and the index block of
  `docs/data-model.md`) builds a database at the migration head, reads its schema and fails when a
  table or column has no description in `docs/data-model/descriptions/`, a description names a
  table, column or feature that does not exist, or a page is stale. `--coverage` lists what is
  missing. `tests/unit/test_data_dictionary.py` runs the same checks on the session's
  current-schema template, so every test run (and the release matrix) gates on them.
- `scripts/release_labels.py` drops the "(unreleased)" labels of released versions from `src`,
  `scripts`, `docs`, `README.md` and `CHANGELOG.md` (`TARGETS`; `--write` with the version bump,
  `--check` exits 1 and lists stale labels; the release hygiene test in
  `tests/unit/automation/test_v0769_interface_parity.py` runs the same check). A label that a
  line break in a docstring or comment (a text break) or a string-literal boundary separates
  from its version is removed with the break and its indentation kept
  (`_across_text_break`); punctuation moves up to the version's line only while the line stays
  within `_LINE_LENGTH` (100, ruff's line length) or the longest line the text had there. Tests:
  `tests/unit/test_v0801_release_labels.py`.

</details>

<details>
<summary><strong>Test infrastructure</strong></summary>

- `tests/conftest.py` turns fsync off and provides `migration_round_trip_template`.
- `scripts/run_test_matrix.py` (`performance_may_start`; tests
  `tests/unit/test_run_test_matrix.py`) and `.github/ci-test-durations.json`.
- `scripts/benchmark_research_lane.py` (tests `tests/unit/test_benchmark_research_lane.py`).

</details>

<details>
<summary><strong>Structural tests</strong></summary>

- `tests/integration/test_v0781_foreign_key_indexes.py`: a new foreign key needs its index.
- `tests/unit/test_v0784_ruling_settings_table.py`: the `docs/album-choice-rules.md` settings
  table matches the code.
- Tests that assert the research resolver id, the schema head or the metadata inspection version
  follow those values when they change.

</details>

<details>
<summary><strong>Conventions</strong></summary>

- Reviewed-cover tests use images of at least 300 pixels a side (the `reviewed_cover_min_pixels`
  default); the reviewed-cover size tests pin `reviewed_cover_below_minimum=refuse`.
- ffmpeg-made fixtures skip without ffmpeg; `QualityProfiles` tests call `clear_memo`; the fake
  analyser patches `_analyse` (one worker).
- Duration helpers read `header_duration_seconds` through `getattr`, since tests pass namespaces.
- `DrainClient` gets a fake `opener`, never the live local API server.

</details>

<details>
<summary><strong>Linux CI portability rules</strong></summary>

- See docs/testing-ci-release.md "Linux CI runners". ffmpeg filters must exist in ffmpeg 4.4, and
  a filter that negotiates its own format (ebur128) stays off the measured output
  (`audio/quality_analysis.py`).
- Build test paths with `Path`, read Windows syntax with `ntpath` where a label must work on every
  host, never assume directory order, and give waits for background workers 30 s (Apply 60 s).
- `tests/ui/conftest.py` releases earlier tests' running threads before deleting their widgets.
- Desktop threads start through `start_worker` (see [Desktop UI](desktop-ui.md)).

</details>

<details>
<summary><strong>Test seams and harnesses</strong></summary>

- `tests/unit/automation/plex_simulation.py`: a simulated Plex on a virtual clock
  (`test_v0796c_plex_post_apply.py`).
- `SCAN_WAIT_SECONDS` is set to 0 and `time.sleep` patched in regroup tests; tests set
  `_plex_recheck_delay_seconds()` to 0 through the environment.
- `test_v0798a_duplicate_user_data.py` provides `UserDataPlex` and `make_library`;
  `test_v0798a_user_data_restore.py` builds synthetic Plex-like backups with a `collating`
  tokenizer.
- `LocalWhisperTranscriber(loader=...)` takes a fake engine factory;
  `AutomationService._musicbrainz_artist_profiles` and `_discogs_years` are replaceable.
- Tranche fixtures set `tranche_source_checks` = `refuse` through
  `test_v0782_full_auto_plan.enable()`.
- `0076_tranche_item_verification`'s test checks every value `tranche_jobs` writes to a CHECK
  column statically, besides a round trip and a pilot item verified through the real chain.

</details>

<details>
<summary><strong>Release scripts and hygiene</strong></summary>

- `scripts/release_labels.py` (`stale_labels`, `rewrite`, `files`) rewrites labels that call a
  released version unreleased; the hygiene test
  `test_no_released_version_is_labelled_unreleased_in_the_code` enforces it.
- `scripts/check_sqlite_package.py` (release step), `scripts/benchmark_user_data_restore.py`.

</details>

<details>
<summary><strong>Docs contract tests</strong></summary>

- `tests/unit/test_v0790a_ruling_settings_table.py`,
  `tests/unit/test_v0791_ruling_settings_table.py`,
  `tests/unit/test_v0792_ruling_settings_table.py` and
  `tests/unit/test_v0796a_ruling_settings_table.py` check docs/album-choice-rules.md's table
  against the settings (the setting exists, its default and alternatives match, the
  informational has an example); `test_v0795_rule_conflicts.py` checks the "Rule precedence"
  table against `PRECEDENCE`.

</details>

<details>
<summary><strong>Older tests pin the earlier choice</strong></summary>

- Tests written for an earlier default pin it: `test_v0789_va_splits.py` (scope `all`),
  `test_v0719_research_guards.py` (`LEGACY_DATE_SOURCE_ORDER`), `test_v0710_research.py`
  (`album_choice_unordered_single_compilation` = `compilation`); the release-title test in
  `test_deep_research_service.py` runs both `album_title_source` choices.

</details>

<details>
<summary><strong>Test files by area</strong></summary>

- User data and frames: `tests/unit/audio/test_v0798a_user_frames.py`,
  `tests/unit/automation/test_v0798a_duplicate_user_data.py`,
  `tests/unit/automation/test_v0798a_user_data_restore.py`,
  `tests/unit/automation/test_v0798a_interfaces.py`,
  `tests/unit/db/test_v0798a_user_data_carry_migration.py`, `tests/ui/test_v0798a_settings.py`;
  interplay: `tests/unit/automation/test_v0798_merge_interplay.py`.
- Rule sets: `tests/unit/application/test_v0796a_curation_rules.py`,
  `tests/unit/domain/test_v0796a_remaster_quality.py`,
  `tests/unit/automation/test_v0796a_followup_f.py`,
  `tests/unit/test_v0796a_ruling_settings_table.py`, `tests/ui/test_v0796a_settings.py`,
  `tests/unit/application/test_v0792_curation_rules.py`,
  `tests/unit/test_v0792_ruling_settings_table.py`,
  `tests/unit/application/test_v0791_curation_rules.py`,
  `tests/unit/application/test_v0791_group37.py`, `tests/unit/application/test_v0791_third_set.py`,
  `tests/unit/test_v0791_ruling_settings_table.py`,
  `tests/unit/application/test_v0790a_curation_rules.py` (every rule, every choice),
  `test_v0790a_preferred_spellings.py`, `test_v0790a_cover_country.py`,
  `tests/unit/application/test_v0790a_curation_rules_ao_aw.py`,
  `test_v0790a_curation_rules_interfaces.py`.
- Audits: `tests/unit/automation/test_v0796a_approved_contradictions.py`,
  `tests/unit/automation/test_v0791_approved_contradictions.py`,
  `tests/unit/automation/test_v0793_approved_copies.py`.
- Write path: `tests/unit/automation/test_v0796a_track_only_values.py`,
  `tests/unit/automation/test_v0790b_reviewer_positions.py`,
  `tests/unit/audio/test_v0790b_empty_text_frames.py`,
  `tests/unit/automation/test_v0790b_credit_spelling.py`.
- Artwork: `tests/unit/automation/test_v0796a_self_titled_cover.py`,
  `tests/unit/automation/test_v0792_reviewed_cover_reencoded.py`,
  `tests/unit/automation/test_v0792_generated_cover_render.py`,
  `tests/unit/providers/test_v0790b_generated_cover_text.py`,
  `tests/unit/automation/test_v0790a_kept_row_covers.py`.
- Plex and duplicates: `tests/unit/automation/test_v0796c_plex_post_apply.py`,
  `tests/unit/automation/test_v0793_plex_resync_scopes.py`,
  `tests/unit/automation/test_v0793_spelling_splits.py`,
  `tests/unit/automation/test_v0790a_va_split_scope.py`,
  `tests/unit/automation/test_v0790a_duplicate_reaudit_defaults.py`,
  `tests/unit/automation/test_v0790b_va_compilation_misfile.py`.
- Runs and storage: `tests/unit/automation/test_v0793_storage_outages.py`,
  `tests/unit/application/test_v0793_recovery_usage.py`,
  `tests/unit/automation/test_v0792_runs_after_restart.py`,
  `tests/unit/automation/test_v0792_restart_resume.py`,
  `tests/unit/automation/test_v0790b_analysis_lane.py`.
- Database: `tests/unit/db/test_v0795_tranche_item_verification.py`.
- Research and providers: `tests/unit/application/test_v0790b_engine_compilations.py`,
  `tests/unit/application/test_v0790b_embedded_identity.py`,
  `tests/unit/providers/test_v0790b_fair_limiter.py`,
  `tests/unit/automation/test_v0790b_content_mismatch.py`.
- Settings and interfaces: `tests/unit/automation/test_v0793_settings_interfaces.py`,
  `tests/ui/test_v0793_settings.py`, `tests/unit/automation/test_v0792_settings_interfaces.py`,
  `tests/ui/test_v0792_settings.py`, `tests/unit/automation/test_v0791_settings_interfaces.py`,
  `tests/ui/test_v0791_settings.py`, `tests/ui/test_v0790a_settings.py`,
  `tests/ui/test_v0790b_settings.py`; regression suites
  `tests/unit/automation/test_v0792_production_fixes.py`,
  `tests/unit/automation/test_v0791_production_fixes.py`; content classes, cleared fields,
  frames, regrouping and representative covers: `tests/**/test_v0796b_*.py`.

</details>

**[Developer reference](../developer-reference.md)** · Previous: [Providers and network](providers-and-network.md)
