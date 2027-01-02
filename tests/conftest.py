"""Shared pytest configuration."""

import os
import socket
import sqlite3
from collections.abc import Generator, Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NoReturn
from weakref import ref

import keyring
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Engine, event, text
from sqlalchemy.engine import make_url
from tests.memory_keyring import MemoryKeyring
from tests.platform_path_isolation import isolate_app_data
from tests.wall_clock_watch import WallClockWatch

isolation = isolate_app_data()

# No test may open this computer's own credential store (Windows Credential Manager). keyring
# reads the variable when a process first needs a store, so a program a test starts finds an
# empty one; this process gets a store in memory, replaced before each test.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
keyring.set_keyring(MemoryKeyring())

# Production waits 45 s for Plex to settle before re-checking posters; tests opt in explicitly.
os.environ.setdefault("BEATNEAT_PLEX_ARTWORK_RECHECK_DELAY_SECONDS", "0")
# 0.8.35 (part QD): at most two worker processes per test process (xdist runs six or eight test
# processes on one host; the automatic count is the physical cores minus two).
os.environ.setdefault("BEATNEAT_WORKER_PROCESSES_CAP", "2")
# On Windows OpenBLAS reserves a large buffer for each thread on import. Workers
# already run in parallel. Respect an explicit count for multi-threaded tests.
if os.name == "nt":
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

# Application imports follow the path and worker configuration above.
import beatneat.db.engine as engine_module  # noqa: E402
from beatneat.application import ai_app_access, parallel_work  # noqa: E402
from beatneat.db import compressed_text, sqlite_library  # noqa: E402
from beatneat.db.engine import create_database  # noqa: E402

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def pytest_configure(config: pytest.Config) -> None:
    isolation.configure(config)
    # 0.8.64: a failed test's report says when the wall clock was set back while it ran.
    if not config.pluginmanager.has_plugin("wall-clock-watch"):
        config.pluginmanager.register(WallClockWatch(), "wall-clock-watch")


_PAINT_ERRORS = pytest.StashKey[set[str]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, bool, bool]:
    """Watch the whole test, including events Qt delivers during setup and teardown."""
    from beatneat.ui import widget_paint

    errors = item.stash[_PAINT_ERRORS] = set[str]()
    previous = widget_paint._on_paint_error
    widget_paint._on_paint_error = errors.add
    try:
        return (yield)
    finally:
        widget_paint._on_paint_error = previous
        del item.stash[_PAINT_ERRORS]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Fail the phase that painted, without ever raising inside a Qt callback."""
    report = yield
    errors = item.stash.get(_PAINT_ERRORS, None)
    if errors:
        detail = "\n".join(sorted(errors))
        errors.clear()
        if report.failed:
            report.sections.append(("Widget paint failures", detail))
        else:
            report.outcome = "failed"
            report.longrepr = detail
    return report


@pytest.fixture(scope="session", autouse=True)
def isolated_app_data() -> Path:
    """A private platform root set before collection and kept through Qt teardown."""
    return isolation.root


# 0.7.78 (part B): test databases skip fsync. SQLite's default synchronous=FULL flushes every
# commit to disk, and until 0.9.10 each DDL statement was its own commit: one packaged upgrade
# took 12 s on Windows (1.1 s without the flushes) and the migration round trips 95-180 s on the
# Linux CI runners. Durability across an operating-system crash is never under test, and what
# one connection commits is visible to every other at once either way. Production keeps
# SQLite's default.
@event.listens_for(Engine, "connect")
def _test_databases_skip_fsync(dbapi_connection: Any, _connection_record: object) -> None:
    # 0.7.95: the connection may come from the bundled SQLite (pysqlite3).
    if isinstance(dbapi_connection, (sqlite3.Connection, sqlite_library.dbapi().Connection)):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA synchronous=OFF")
        finally:
            cursor.close()


_REAL_MIGRATION_MODULES = frozenset(
    {
        "test_accuracy_report_migration.py",
        "test_research_summary_kind_migration.py",
        "test_genre_history_index_migration.py",
        "test_folder_rest_migration.py",
        "test_approval_restore_migration.py",
        "test_custom_tag_value_migration.py",
        "test_saved_view_indexes_migration.py",
        "test_filename_rename_history_migration.py",
        "test_acoustid_contribution_migration.py",
        "test_album_cover_file_migration.py",
        "test_album_cover_group_migration.py",
        "test_artist_image_migration.py",
        "test_artwork_schema_compatibility.py",
        "test_audio_leveling_migration.py",
        "test_audio_trim_migration.py",
        "test_checkup_file_change_migration.py",
        "test_tempo_key_batch_migration.py",
        "test_usual_tempo_migration.py",
        # 0.8.64 (the overnight measurement): migrations 0170 and 0172.
        "test_track_measurements_migration.py",
        "test_measurement_vote_migration.py",
        "test_measurement_decoder_evidence_migration.py",
        "test_operation_run_pause_origin_migration.py",
        "test_review_choice_snapshots_migration.py",
        "test_review_spelling_index_migration.py",
        "test_companion_creation_migration.py",
        "test_database.py",
        "test_duplicate_exclusions_migration.py",
        "test_full_auto_album_undo_migration.py",
        "test_format_conversion_migration.py",
        "test_identification_storage.py",
        "test_intake_inbox_migration.py",
        "test_legacy_fingerprint_migration.py",
        "test_lossy_origin_migration.py",
        "test_metadata_state_backfill.py",
        "test_library_outside_changes.py",
        "test_mood_observations.py",
        "test_mutation_journal.py",
        "test_original_album_date_migration.py",
        "test_pipeline_persistence.py",
        "test_plex_music_nfo_migration.py",
        "test_plex_field_locks_migration.py",
        "test_moved_music_folder_migration.py",
        "test_inbox_migration.py",
        "test_plex_playlist_recipes_migration.py",
        "test_playlist_versions_kept_migration.py",
        "test_playlist_file_events_migration.py",
        "test_provider_read_indexes_migration.py",
        "test_playlist_file_checkpoint_migration.py",
        "test_plex_playlist_repeats_migration.py",
        # 0.8.62 (plugins that propose): migration 0140.
        "test_plugins_migration.py",
        # 0.8.62 (Apply from browser Review): migration 0136 and its downgrade.
        "test_browser_apply_consent_migration.py",
        "test_media_server_follow_up_migration.py",
        "test_media_server_playlist_snapshots_migration.py",
        # 0.8.63 (T1002): the review probes downgrade the media server and Genre migrations.
        "test_t1002_source_review.py",
        # 0.8.64: migration 0165 (the frame trim's pending receipt, the kept-original reason).
        "test_repair_receipt_pending_migration.py",
        "test_review_decision_history.py",
        "test_v0739_artwork_roll_forward.py",
        "test_v0742_lossless_conversion_events.py",
        "test_v0743_duplicate_recovery_event_shape.py",
        "test_v0744_plex_album_merge_events.py",
        "test_v0745_plex_playlist_carry_events.py",
        "test_v0746_artist_name_authority_schema.py",
        "test_v0757_apply_decision_index.py",
        "test_v0762_plex_artist_repair_events.py",
        "test_v0769_startup_foreign_keys.py",
        "test_v0770_reviewer_decision_schema.py",
        "test_v0778_operation_run_migration.py",
        # 0.7.78 (part B): migrations 0068 and 0069.
        "test_v0778_bulk_journal_compaction.py",
        "test_v0778_database_retention.py",
        # 0.7.81: migration 0070.
        "test_v0781_foreign_key_indexes.py",
        # 0.7.82 (part A): migration 0071.
        "test_v0782_tranche_job_migration.py",
        # 0.7.85: migration 0072.
        "test_v0785_header_duration_migration.py",
        # 0.7.88 (part B): migration 0073.
        "test_v0788b_audio_quality_migration.py",
        # 0.7.89: migration 0074.
        "test_v0789_plex_repair_journals.py",
        # 0.7.94 (part A): migration 0075.
        "test_v0794_portable_guards_indexes.py",
        # 0.7.95: migration 0076.
        "test_v0795_tranche_item_verification.py",
        # 0.7.96 (part B): migration 0077 (0078 on the part B branch).
        "test_v0796b_cleared_fields_regroup_migration.py",
        # 0.7.97 (part B): migration 0078 (built as 0079 on the part B branch).
        "test_v0797b_mp2_agent_match_migration.py",
        # 0.7.98 (part A): migration 0079.
        "test_v0798a_user_data_carry_migration.py",
        # 0.7.98 (part B): migration 0080 (built on 0078; re-chained onto part A's 0079).
        "test_v0798b_unsupported_media_migration.py",
        # 0.8.1: migration 0081.
        "test_v0801_poster_riff_migration.py",
        # 0.8.4 (part C): migration 0082.
        "test_v0804c_library_statistics_migration.py",
        # 0.8.14 (0.8.14): migration 0083.
        "test_v08xaf_cover_facts_migration.py",
        # 0.8.15: migration 0084.
        "test_v08xp_change_generations_migration.py",
        "test_v08xs2_bulk_write_runs_migration.py",
        # 0.8.x (unreleased, part T): migration 0086.
        "test_v08xt_tool_run_workflow_migration.py",
        # 0.8.25 (part W): migration 0087.
        "test_v08xw_candidate_why_migration.py",
        # 0.8.25 (rename user-data carry): migration 0088.
        "test_v08xrc_rename_user_data_migration.py",
        # 0.8.x (unreleased, part D): migration 0089.
        "test_v08xd_audio_repair_migration.py",
        # 0.8.x (unreleased, part Y): migration 0090.
        "test_v08xy_fingerprint_failures_migration.py",
        # 0.8.x (unreleased, part Z): migration 0091.
        "test_v08xz_compressed_documents_migration.py",
        # 0.8.35 (part QB): migration 0092.
        "test_v0835b_schema_converge_migration.py",
        # 0.8.36 (part LM): migrations 0093 and 0094 and the 0091 downgrade's journal rebuild.
        "test_v0836lm_inventory_genres_migration.py",
        "test_v0836lm_plain_sql_checks_migration.py",
        "test_v0836lm_compressed_downgrade.py",
        # 0.8.36 (part DQ): migration 0095.
        "test_v0836dq_swap_proposals_migration.py",
        # 0.8.36 (part JX): migration 0096 and the statistics refresh after it.
        "test_v0836jx_journal_lookup_columns_migration.py",
        # 0.8.37 (part SC): migration 0097.
        "test_v0837sc_evidence_reopen_index_migration.py",
        # 0.8.37 (part AC2): migration 0098.
        "test_v0837ac2_evidence_confidence_migration.py",
        # 0.8.37 (part AI): migration 0099.
        "test_v0837ai_ai_evidence_migration.py",
        # 0.8.37 (part LA): migration 0100 (the frame repair's trimmed bytes).
        "test_v0837la_frame_repair_bytes_migration.py",
        # 0.8.37 (part RP): migration 0101 (the decode verifications).
        "test_v0837rp_decode_verifications_migration.py",
        "test_v0844_review_release_keeps_migration.py",
        "test_v0846_cover_copy_migration.py",
        "test_ai_provider_migration.py",
        "test_recognition_attempts_migration.py",
        # 0.8.61: provisional migration 0135 (the remembered video-track checks).
        "test_video_track_checks_migration.py",
        "test_review_queue_indexes_migration.py",
        "test_reviewed_lyrics_migration.py",
        "test_tag_editor_authority_migration.py",
        "test_workflow_activity_events.py",
        # 0.8.67: upgrade reviews and the new recovery and AI app migrations.
        "test_ai_app_access_migration.py",
        "test_filename_recovery_migration.py",
        "test_review_0867t_upgrade.py",
        "test_review_0867w_rename.py",
        "test_sidecar_settlement_migration.py",
        "test_t1060_upgrade_review.py",
        "test_t1070_first_start.py",
        "test_v0867_upgrade_stops.py",
        "test_interrupted_upgrade.py",
        "test_file_comparisons_migration.py",
        "test_m3u_previews_migration.py",
        "test_lyric_export_migration.py",
        "test_rename_batches_migration.py",
        "test_move_journal_migration.py",
        "test_rename_move_receipts_migration.py",
        "test_navidrome_album_moves_migration.py",
        "test_decode_generation_migration.py",
        "test_cover_facts_matroska_reread_migration.py",
        "test_conversion_settled_later_migration.py",
        "test_comparison_decisions_migration.py",
        "test_proven_flac_decodes_migration.py",
        "test_v0911_proof_upgrades.py",
        "test_v0913_duplicate_entries.py",
        "test_playlist_additions_migration.py",
    }
)


# A full upgrade/downgrade round trip applies the packaged chain several times. On the Linux CI
# runners (eight shards at once, in Docker) the slowest took 95-180 s on 0.7.70, reaching the
# 180 s per-test timeout, and they grow with every migration (Windows: at most 46 s).
MIGRATION_ROUND_TRIP_TIMEOUT_SECONDS = 480


def keep_folders_together(args: Sequence[str], base: Path) -> list[str]:
    """``args`` with each folder's files next to each other, in the order the folders and files
    were first named. A list that is already so (the lanes' sorted one, a single folder) is
    unchanged."""

    first: dict[str, int] = {}
    keys: list[tuple[int, ...]] = []
    for index, arg in enumerate(args):
        path = Path(os.path.normcase(os.path.abspath(base / arg.split("::", 1)[0])))
        prefixes = [*reversed(path.parents), path]
        keys.append((*(first.setdefault(str(prefix), index) for prefix in prefixes), index))
    return [args[index] for index in sorted(range(len(args)), key=keys.__getitem__)]


@pytest.hookimpl(tryfirst=True)
def pytest_collection(session: pytest.Session) -> None:
    """0.8.65: a folder's own fixtures stay with it, whatever order the files are named in.

    pytest 9.1 reads a ``conftest.py`` once, for the folder object it collects first. A file named
    directly (``tests/unit/automation/test_a.py``) collects its folder again, with new objects for
    the folders inside it, and a file named after that in one of them (``browser_review``) no
    longer finds the folder's fixtures: "fixture 'review' not found", and the automatic ones of
    ``tests/ui`` would be left out without a word."""

    session.config.args[:] = keep_folders_together(
        session.config.args, session.config.invocation_params.dir
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Keep every migration contract on the real packaged Alembic chain."""

    for item in items:
        if Path(str(item.path)).name in _REAL_MIGRATION_MODULES:
            item.add_marker(pytest.mark.real_migrations)
        if (
            item.get_closest_marker("migration_round_trip") is not None
            and item.get_closest_marker("timeout") is None
        ):
            item.add_marker(pytest.mark.timeout(MIGRATION_ROUND_TRIP_TIMEOUT_SECONDS))


def _sqlite_file_of(config: AlembicConfig) -> Path | None:
    """The SQLite file an Alembic configuration migrates, or None (a connection, memory)."""

    if config.attributes.get("connection") is not None:
        return None
    raw_url = config.get_main_option("sqlalchemy.url")
    if not raw_url:
        return None
    url = make_url(raw_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        return None
    return Path(url.database)


def _has_tables(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    connection = sqlite_library.connect(path)
    try:
        row = connection.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'")
        return bool(row.fetchone()[0])
    finally:
        connection.close()


def _copy_sqlite(source: Path, target: Path) -> None:
    source_connection = sqlite_library.connect(source)
    target_connection = sqlite_library.connect(target)
    try:
        source_connection.backup(target_connection)
    finally:
        target_connection.close()
        source_connection.close()


@pytest.fixture(autouse=True)
def connected_ai_apps_may_apply(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """0.8.67: in a new library, connected AI apps may only look and prepare. Tests that compare
    the interfaces write through the MCP server too, so here they may, unless the test is about
    that choice (``ai_apps_default``) or stores one itself."""

    if request.node.get_closest_marker("ai_apps_default") is None:
        monkeypatch.setattr(ai_app_access, "OFF", ai_app_access.AiAppAccess(True, "chosen"))


def _restore_worker_limit() -> None:
    # Inspect the raw setting. CPU, free memory and the test cap can hide an override.
    previous = parallel_work._configured
    parallel_work.configure_worker_processes(parallel_work.AUTOMATIC)
    assert previous == parallel_work.AUTOMATIC, (
        f"Test left worker_processes={previous}. Use the temporary_worker_limit fixture "
        "when changing this process-wide setting."
    )


@pytest.fixture(autouse=True)
def worker_limit_guard() -> Iterator[None]:
    """Reset even after failure and attribute any leaked setting to the test that left it."""
    parallel_work.configure_worker_processes(parallel_work.AUTOMATIC)
    yield
    _restore_worker_limit()


@pytest.fixture(autouse=True)
def the_server_makes_changes(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """0.9.13: a click whose change the background server would make asks first who shall make
    it. The tests of what the server then does start with that answer given; the tests of the
    question itself are marked ``server_question``."""

    if request.node.get_closest_marker("server_question") is None:
        from beatneat.ui.writer_lease_controller import WriterLeaseController

        monkeypatch.setattr(WriterLeaseController, "SERVER_MAKES_CHANGES", True)


@pytest.fixture
def temporary_worker_limit(worker_limit_guard: None) -> Iterator[None]:
    """A test that saves a deliberate worker override restores it before the guard runs."""
    yield
    parallel_work.configure_worker_processes(parallel_work.AUTOMATIC)


@pytest.fixture(autouse=True)
def database_compression_default(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[None]:
    """0.8.x (part Z): every test starts with ``database_compression`` on (its default); the
    setting is process-wide, so a test that saved ``off`` never leaks into the next one."""

    compressed_text.set_compression_enabled(True)
    if (
        os.environ.get("MP3_CLEANER_TEST_COMPRESS_ALL") == "1"
        and request.node.get_closest_marker("default_compression_threshold") is None
    ):
        # A whole-suite check of the access audit: every value that shrinks is stored
        # compressed, however short, so every reader meets compressed rows.
        monkeypatch.setattr(compressed_text, "THRESHOLD_BYTES", 0)
    yield
    compressed_text.set_compression_enabled(True)


@pytest.fixture(scope="module")
def trim_song_cache() -> Iterator[None]:
    """Keep generated audio only while its test module is running."""
    from tests.trim_songs import song

    yield
    song.cache_clear()


@pytest.fixture(scope="session")
def migration_templates() -> dict[str, Path]:
    """Databases the packaged chain migrated from empty, by target revision (0.7.78 part B).

    Built lazily, once per pytest process and revision, by the real ``alembic upgrade``.
    """

    return {}


@pytest.fixture(autouse=True)
def migration_round_trip_template(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    migration_templates: dict[str, Path],
) -> None:
    """A round trip's first upgrade of an empty database copies a template (0.7.78 part B).

    Every ``migration_round_trip`` test starts by migrating an empty file to some revision, then
    downgrades and upgrades it again. That first step is the same packaged chain for every test,
    so it runs once per process and revision (into a template, by the real ``alembic upgrade``)
    and each test starts from a copy; the round trip itself (every later upgrade and downgrade,
    and any upgrade of a database that already has tables) runs the real migrations.
    """

    if request.node.get_closest_marker("migration_round_trip") is None:
        return
    real_upgrade = alembic_command.upgrade

    def upgrade(
        config: AlembicConfig, revision: str, sql: bool = False, tag: str | None = None
    ) -> None:
        target = _sqlite_file_of(config)
        if sql or tag is not None or target is None or _has_tables(target):
            real_upgrade(config, revision, sql=sql, tag=tag)
            return
        template = migration_templates.get(revision)
        if template is None:
            template = tmp_path_factory.mktemp("migration-template") / "template.sqlite3"
            template_config = AlembicConfig()
            script_location = config.get_main_option("script_location")
            if script_location is not None:
                template_config.set_main_option("script_location", script_location)
            template_config.set_main_option("sqlalchemy.url", f"sqlite:///{template}")
            real_upgrade(template_config, revision)
            migration_templates[revision] = template
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy_sqlite(template, target)

    monkeypatch.setattr(alembic_command, "upgrade", upgrade)


@pytest.fixture(scope="session")
def current_schema_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create one validated, empty current-schema database per pytest worker."""

    path = tmp_path_factory.mktemp("current-schema-template") / "inventory.sqlite3"
    engine = create_database(path)
    try:
        with engine.begin() as connection:
            connection.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    finally:
        engine.dispose()
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)
    return path


@pytest.fixture(autouse=True)
def reuse_current_schema_database(
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    current_schema_template: Path,
) -> None:
    """Clone current schema for ordinary tests without bypassing migration tests."""

    if request.node.get_closest_marker("real_migrations") is not None:
        return
    migrate = engine_module.upgrade_database_to_head

    def clone_or_migrate(engine: Engine, url: str, **options: Any) -> bool:
        if not url.startswith("sqlite:///") or url.endswith(":memory:"):
            return migrate(engine, url, **options)
        with engine.connect() as connection:
            table_count = connection.exec_driver_sql(
                "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
            ).scalar_one()
        if table_count:
            return migrate(engine, url, **options)
        # Each new clone belongs to this test. A session factory can leave SQLite's
        # page cache in its idle pool until the next full collection. Do not keep a
        # discarded pool alive, or touch a replacement after an explicit dispose.
        original_pool = ref(engine.pool)

        def release_clone() -> None:
            pool = original_pool()
            if pool is not None:
                pool.dispose()

        request.addfinalizer(release_clone)
        source = sqlite_library.connect(current_schema_template)
        target = engine.raw_connection()
        try:
            source.backup(target.driver_connection)
            target.commit()
        finally:
            target.close()
            source.close()
        return True

    monkeypatch.setattr(engine_module, "upgrade_database_to_head", clone_or_migrate)


@pytest.fixture(autouse=True)
def isolate_launch_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """A simulated launch chooses its own library, just as a separate process would."""
    from beatneat import platform_paths

    monkeypatch.setattr(platform_paths, "_ADMITTED_PATHS", None)
    monkeypatch.setattr(platform_paths, "_HAS_RETAINED_ROOT", False)
    monkeypatch.setattr(platform_paths, "_BLOCKED_OLD_NAME", False)
    monkeypatch.setattr(platform_paths, "_EMPTY_LEGACY", False)
    monkeypatch.setattr(platform_paths, "_MOVED_ROOTS", None)


@pytest.fixture(autouse=True)
def each_test_starts_without_a_writing_role() -> Iterator[None]:
    """0.9.11: a program that stopped writing for good changes no file any more, and the thread
    that wrote last remembers it. Only the next test is another program on the same thread."""

    from beatneat.writing_authority import writes_with

    writes_with(None)
    yield
    writes_with(None)


@pytest.fixture(autouse=True)
def forget_remembered_reads() -> Iterator[None]:
    """0.8.15: each test starts and ends without the process's remembered album reads
    and Duplicates comparisons (they are keyed by the database, its change generations and the
    files read, not by a test's monkeypatched code)."""

    from beatneat.application.album_index import clear_album_caches
    from beatneat.automation.duplicate_audit_memory import clear_audit_memory

    clear_album_caches()
    clear_audit_memory()
    yield
    clear_album_caches()
    clear_audit_memory()


@pytest.fixture(autouse=True)
def forget_recovery_ledger() -> Iterator[None]:
    """0.9.7: a simulated launch that kept the recovery folder's figures in its database
    (``application/recovery_ledger``) keeps them no more once its test ends."""

    yield
    from beatneat.application.recovery_ledger import forget_recovery_ledger as forget

    forget()


@pytest.fixture(autouse=True)
def frame_trim_holds_files(monkeypatch: pytest.MonkeyPatch) -> None:
    """0.8.64: a final frame repair releases a full copy of the original only where the file it
    relies on can be held (``filesystem_safety.files_can_be_held``: Windows). Its release logic
    runs with a hold on every system (``held_proof`` is then a plain open); the tests of the rule
    itself patch it back (``test_v0864_repair_receipt_judged``). Set where the check is defined,
    which the receipts read at each call, so it holds whatever loads first (a small module with
    standard-library imports only)."""

    from beatneat.application import filesystem_safety

    monkeypatch.setattr(filesystem_safety, "files_can_be_held", lambda: True)


@pytest.fixture(autouse=True)
def forget_rejected_provider_keys() -> Iterator[None]:
    """0.8.x (unreleased): each test starts and ends without the process's rejected provider
    keys (``providers.credential_health.CREDENTIALS``), so one test's refused fake key never
    pauses another's."""

    from beatneat.providers.credential_health import CREDENTIALS

    CREDENTIALS.reset()
    yield
    CREDENTIALS.reset()


@pytest.fixture(autouse=True)
def forget_drives_that_were_away() -> Iterator[None]:
    """0.8.67: a write remembers a drive that did not answer for half a minute. One test's
    drive that was away never refuses another test's write."""

    from beatneat.application.volume_reachability import forget_volume_answers

    yield
    forget_volume_answers()


@pytest.fixture(autouse=True)
def isolate_ai_apps(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: Any) -> None:
    """Settings finds no AI app and changes none on the computer that runs the tests (0.8.67)."""

    def nothing_here() -> Any:
        from beatneat.installer.ai_apps import AiApps

        home = tmp_path_factory.getbasetemp() / "no-ai-apps"
        return AiApps(
            home=home,
            roaming=home / "roaming",
            environ={},
            which=lambda _name: None,
            run=lambda _argv: pytest.fail("a test started an AI app's own command"),
        )

    monkeypatch.setattr("beatneat.installer.system.apps_on_this_computer", nothing_here)


@pytest.fixture(autouse=True)
def isolate_local_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first start's guide finds no AI program on the computer that runs the tests (0.8.67)."""

    monkeypatch.setattr("beatneat.providers.local_ai.find_local_ai", lambda: ())


@pytest.fixture(autouse=True)
def isolate_local_provider_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default status calls may inspect only test credentials and executables."""
    from beatneat.audio.fingerprint import FPCALC_VERSION
    from beatneat.providers import acoustid

    class NoPersonalKey:
        def resolve(self, _reference: str) -> None:
            return None

    monkeypatch.setattr(acoustid, "SecureCredentialResolver", NoPersonalKey)
    monkeypatch.setattr(FPCALC_VERSION, "_which", lambda _executable: None)


@pytest.fixture(autouse=True)
def deny_live_network(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Make deterministic tests fail closed before opening any network connection."""

    if request.node.get_closest_marker("allow_loopback") is not None:
        return

    def blocked(*_args: object, **_kwargs: object) -> NoReturn:
        raise RuntimeError("Live network access is disabled during deterministic tests.")

    # The private status channel uses a named pipe on Windows and a pair of
    # Unix stream sockets elsewhere. Keep all IP traffic blocked in its tests.
    unix_ipc = request.node.get_closest_marker("allow_unix_ipc") is not None
    connect = socket.socket.connect
    sendall = socket.socket.sendall

    def check_ipc(sock: socket.socket) -> None:
        if sock.family != getattr(socket, "AF_UNIX", None) or sock.type != socket.SOCK_STREAM:
            blocked()

    def guarded_connect(sock: socket.socket, address: Any) -> None:
        check_ipc(sock)
        connect(sock, address)

    def guarded_sendall(sock: socket.socket, data: bytes, flags: int = 0) -> None:
        check_ipc(sock)
        sendall(sock, data, flags)

    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect if unix_ipc else blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket.socket, "send", blocked)
    monkeypatch.setattr(socket.socket, "sendall", guarded_sendall if unix_ipc else blocked)
    monkeypatch.setattr(socket.socket, "sendto", blocked)


@pytest.fixture(autouse=True)
def isolate_replacement_recycle_search(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    isolated_app_data: Path,
) -> None:
    """The recovery receipt can search ancestors of even a synthetic library root."""
    from beatneat.application import recovery_copy_search

    sandbox_roots = (tmp_path_factory.getbasetemp(), isolated_app_data)
    is_dir = recovery_copy_search._is_dir

    def sandbox_is_dir(candidate: Path) -> bool:
        # Normalize lexically so rejecting a host directory does no filesystem work.
        path = Path(os.path.normpath(candidate))
        return any(path.is_relative_to(root) for root in sandbox_roots) and is_dir(path)

    monkeypatch.setattr(recovery_copy_search, "_is_dir", sandbox_is_dir)


@pytest.fixture(autouse=True)
def use_deterministic_recovery_disk_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep mutation confirmations independent of the test host's current free space."""

    monkeypatch.setattr(
        "beatneat.application.recovery_capacity.shutil.disk_usage",
        lambda _path: SimpleNamespace(
            total=1024**4,
            used=512 * 1024**3,
            free=512 * 1024**3,
        ),
    )


@pytest.fixture(autouse=True)
def isolate_credential_store() -> Iterator[MemoryKeyring]:
    """An empty credential store in memory for each test, whatever the last one left behind."""

    from beatneat.providers import credential_entries

    store = MemoryKeyring()
    keyring.set_keyring(store)
    credential_entries.copy_earlier_entries(True)
    credential_entries._NOT_COPIED.clear()
    yield store
    keyring.set_keyring(MemoryKeyring())


class _MemoryTokenStore:
    """0.7.54: generated API tokens live here during tests, never in the OS credential store."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value


@pytest.fixture(autouse=True)
def isolate_automation_access(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> _MemoryTokenStore:
    """Keep token publication and the credential store inside the test's own folders."""

    import beatneat.automation.access as access

    store = _MemoryTokenStore()
    directory = tmp_path_factory.mktemp("automation-access")
    monkeypatch.setattr(access, "token_store_factory", lambda: store)
    monkeypatch.setattr(access, "default_token_directory", lambda: directory)
    monkeypatch.delenv("MP3_CLEANER_API_TOKEN", raising=False)
    monkeypatch.delenv("MP3_CLEANER_API_PLAYBACK_TOKEN", raising=False)
    monkeypatch.delenv("BEATNEAT_API_TOKEN", raising=False)
    monkeypatch.delenv("BEATNEAT_API_PLAYBACK_TOKEN", raising=False)
    return store


@pytest.fixture(autouse=True)
def isolate_assistant_keys(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The Assistant's keys live in memory during tests, never in the OS credential store."""

    import beatneat.application.assistant_setup as assistant_setup

    store = assistant_setup.MemoryAssistantKeys()
    monkeypatch.setattr(assistant_setup, "key_store_factory", lambda: store)
    return store


@pytest.fixture
def jriver_verified_fake_build(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Let the synthetic MCWS server demonstrate the field-write and recovery paths."""

    from beatneat.application import jriver_library
    from beatneat.providers import media_server_jriver

    monkeypatch.setattr(
        media_server_jriver, "VERIFIED_FIELD_WRITE_BUILDS", frozenset({(34, 0, 31)})
    )
    # 0.8.64 (bus 0120): and the put-back of JRiver's own tag values after a single-file import.
    monkeypatch.setattr(media_server_jriver, "VERIFIED_TAG_FIELD_BUILDS", frozenset({(34, 0, 31)}))
    read_backup = jriver_library.newest_backup
    monkeypatch.setattr(
        jriver_library,
        "newest_backup",
        lambda major, folder=None: read_backup(major, folder or tmp_path / "test-backups"),
    )


# A namespace no test creates profiles in (the tests' own are MP3Cleaner.Test.PluginHost.<hex>).
GUARDED_PLUGIN_PROFILE_PREFIX = "MP3Cleaner.Test.PluginHost.guard"


@pytest.fixture(autouse=True)
def isolate_plugin_sandbox_profiles(monkeypatch: pytest.MonkeyPatch) -> None:
    """0.8.62: Remove plugin sandbox lists only a test namespace's AppContainer profiles, so no
    test removes a profile the app made on the computer running the tests."""

    import beatneat.application.plugin_sandbox_cleanup as cleanup

    monkeypatch.setattr(cleanup, "PROFILE_PREFIX", GUARDED_PLUGIN_PROFILE_PREFIX)


@pytest.fixture(scope="session", autouse=True)
def empty_acoustid_application(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Exercise the unconfigured build by default, even when the owner ships an identifier."""
    from beatneat.providers import acoustid_keys

    path = tmp_path_factory.mktemp("packaged") / "acoustid-application.txt"
    path.touch()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(acoustid_keys, "_application_key_file", lambda: path)
        yield


@pytest.fixture
def packaged_acoustid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A writable stand-in for the packaged application file, never the actual resource."""
    from beatneat.providers import acoustid_keys

    path = tmp_path / "synthetic-acoustid-application.txt"
    path.touch()
    monkeypatch.setattr(acoustid_keys, "_application_key_file", lambda: path)
    return path
