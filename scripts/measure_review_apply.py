"""Measure how long Review's Approve & Apply keeps the window from answering (0.8.20).

Example: Approve & Apply took 2.5-3 minutes for a 1.8 s write, and the window
stopped responding. Two costs did it, and this script injects both into a synthetic writable
sandbox (the supported UAT seed) so a run takes seconds, not minutes:

* ``--walk-seconds``: a walk of the recovery folder. A large one (80,144 files in 81,367
  folders on a NAS share, 539.7 GB) took 323 s to walk. Every desktop Apply
  walked it before 0.8.20 (on the preflight's thread).
* ``--cohort-seconds``: the album cohort a bundled cover needs. It read the whole Review queue
  (24,107 rows) on the GUI thread before every confirmation, cover or not: about 7 s warm on a
  copy of a large library's database (54 s cold).
* ``--backup-seconds``: the recovery backup copy itself (on the write's thread).

It clicks Approve & Apply on the seeded proposal (a rename: standardized paths) and prints, as
JSON: the longest time the event loop did not run (a 20 ms timer stops ticking while the GUI
thread is blocked), the time from the click until the event loop answered again after its
longest stall, and the time until the write was committed. Run it with this tree's code, or
point ``--source`` at another tree (an older release's ``src``) for a before/after.

    .venv/Scripts/python scripts/measure_review_apply.py <sandbox folder> [--source <src>]

Pass ``--plex-step`` to compare lookup costs after one rename in a fake 150,000-track library.
The default clock is simulated. ``--plex-step-real-time`` runs against the same fake transport
with real request delays, including each catalog page. ``--plex-step-quick`` uses 2,200 tracks.

Nothing outside the sandbox is read or written; no provider is contacted (online lookups are
off in the seed); the windows are offscreen.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path


def measure_plex_step(sandbox: Path, *, quick: bool = False, real_time: bool = False) -> int:
    """Run the two desktop lookup scopes against the same modeled Plex workload."""

    from benchmark_unify_plex_sync import (
        COSTS,
        FakeClock,
        benchmark_service,
        build_scenario,
        plex_for,
    )

    class RealClock(FakeClock):
        def monotonic(self) -> float:
            return time.monotonic()

        def advance(self, seconds: float) -> None:
            time.sleep(max(0.0, seconds))

    track_count = 2_200 if quick else 150_000
    budget = 15.0
    # The recorded median to read a roughly 150,000-track catalog in the rename diagnosis.
    catalog_seconds = 53.0
    work = sandbox / f"plex-rename-{time.time_ns()}"
    result: dict[str, object] = {
        "catalog_tracks": track_count,
        "clock": "real time with a fake Plex transport" if real_time else "simulated",
        "catalog_page_delay_seconds": 0.05 if real_time else None,
        "modeled_catalog_read_seconds": None if real_time else catalog_seconds,
        "budget_seconds": budget,
        "evidence": (
            "Catalog request counts show whether the catalog read was skipped. "
            "The fake Plex benchmark measures only its own workload."
        ),
    }
    previous_catalog_cost = COSTS["catalog_pass"]
    previous_page_cost = COSTS.get("catalog_page")
    correct_scope = False
    budget_met = False
    try:
        COSTS["catalog_pass"] = 0.05 if real_time else catalog_seconds
        if real_time:
            COSTS["catalog_page"] = 0.05
        for label in ("before", "after"):
            scenario = build_scenario(work / "library", (1,))
            clock = RealClock() if real_time else FakeClock()
            plex = plex_for(scenario, clock)
            tags = next(iter(scenario.disk.values()))
            for index in range(track_count - len(plex.tracks)):
                plex.index(f"/music/Synthetic catalog/{index:06d}.mp3", tags, keep_date=True)
            watermark = str(max(int(key) for key in plex.tracks))
            paths = list(scenario.targets)
            with benchmark_service(work / label, scenario, plex, clock) as (service, _):
                started = clock.monotonic()
                if label == "before":
                    options = {"scan_required": True, "new_items_after": watermark}
                else:
                    options = {
                        "scan_required": True,
                        "new_items_after": watermark,
                        "scan_roots": [paths[0].parent],
                        "pending_discovery": paths,
                        "automatic_followup": True,
                    }
                preview = service.preview_plex_sync(paths, **options)
                exact = service.execute_plex_sync(
                    paths, confirmation_id=preview["confirmation_id"], **options
                )
                elapsed = round(clock.monotonic() - started, 3)
            synchronized = exact["verification"]["counts"]["synchronized"]
            catalog_passes = plex.requests["catalog_pass"]
            result[label] = {
                "plex_step_seconds_after_a_rename": elapsed,
                "catalog_passes": catalog_passes,
                "catalog_pages": catalog_passes + plex.requests["catalog_page"],
                "synchronized_tracks": synchronized,
                "lookup_telemetry": exact["lookup_telemetry"],
            }
            if label == "after":
                correct_scope = not catalog_passes and synchronized == 1
                budget_met = elapsed <= budget
    finally:
        COSTS["catalog_pass"] = previous_catalog_cost
        if previous_page_cost is None:
            COSTS.pop("catalog_page", None)
        else:
            COSTS["catalog_page"] = previous_page_cost
    result["correct_scope"] = correct_scope
    result["budget_met"] = budget_met
    print(json.dumps(result, indent=2), flush=True)
    return 0 if correct_scope and (budget_met or quick or not real_time) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sandbox", type=Path)
    parser.add_argument("--source", type=Path, default=None, help="the src folder to measure")
    parser.add_argument("--walk-seconds", type=float, default=30.0)
    parser.add_argument("--cohort-seconds", type=float, default=7.0)
    parser.add_argument("--backup-seconds", type=float, default=3.0)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument(
        "--plex-step",
        action="store_true",
        help="measure the Plex follow-up after a rename against a 150,000-track synthetic library",
    )
    parser.add_argument("--plex-step-quick", action="store_true", help="use a 2,200-track catalog")
    parser.add_argument(
        "--plex-step-real-time",
        action="store_true",
        help="apply actual request delays to fake Plex",
    )
    parser.add_argument(
        "--stack-dump-seconds",
        type=float,
        default=0.0,
        help="print every thread's stack once the run has taken this long (0: never)",
    )
    options = parser.parse_args(argv)
    if options.stack_dump_seconds > 0:
        import faulthandler

        # 0.8.64: a run that overruns says where it is (the seeding alone took up to 196 s under
        # a full test matrix's disk load), before whoever started it gives up.
        faulthandler.dump_traceback_later(options.stack_dump_seconds, exit=False)
    if options.source is not None:
        sys.path.insert(0, str(options.source.resolve()))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sandbox = options.sandbox.resolve()
    sandbox.mkdir(parents=True, exist_ok=True)
    os.environ["LOCALAPPDATA"] = str(sandbox / "localappdata")
    os.environ["APPDATA"] = str(sandbox / "appdata")
    # 0.8.64: on Windows platformdirs asks the shell, not LOCALAPPDATA or APPDATA; its own
    # overrides keep the application's folders (cache, logs) in the sandbox too.
    for name, folder in (
        ("LOCAL_APPDATA", "localappdata"),
        ("APPDATA", "appdata"),
        ("COMMON_APPDATA", "programdata"),
        ("PERSONAL", "documents"),
    ):
        os.environ[f"WIN_PD_OVERRIDE_{name}"] = str(sandbox / folder)
    # On Linux platformdirs reads the XDG folders instead (Linux CI 47642103788: the test
    # session's own XDG folders, outside this sandbox, were refused below).
    for name, folder in (
        ("XDG_DATA_HOME", "xdg-data"),
        ("XDG_CONFIG_HOME", "xdg-config"),
        ("XDG_CACHE_HOME", "xdg-cache"),
        ("XDG_STATE_HOME", "xdg-state"),
    ):
        os.environ[name] = str(sandbox / folder)
    from beatneat.platform_paths import platform_cache_dir, platform_data_dir

    for resolved in (platform_data_dir(), platform_cache_dir()):
        if not resolved.is_relative_to(sandbox):
            print(f"refused: the application folders resolve outside the sandbox ({resolved})")
            return 2

    if options.plex_step or options.plex_step_quick or options.plex_step_real_time:
        return measure_plex_step(
            sandbox, quick=options.plex_step_quick, real_time=options.plex_step_real_time
        )

    from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

    import beatneat.application.album_artwork_cohort as cohort_module
    import beatneat.application.metadata_mutation as mutation_module
    import beatneat.application.recovery_capacity as capacity_module
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.config import UserSettings
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.db.file_transaction_repository import FileTransactionEventStore
    from beatneat.db.settings_repository import UserSettingsRepository
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    # Kept for the whole run: the window needs the application object alive.
    application = QApplication.instance() or QApplication([])
    application.setApplicationName("measure_review_apply")
    root = sandbox / f"mp3-cleaner-uat-measure-{time.strftime('%Y%m%d-%H%M%S')}"
    seeded = seed_synthetic_uat(root)
    factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with factory() as session:
        saved = UserSettingsRepository(session).load()
    settings = UserSettings(**{**saved.model_dump(), "path_update_mode": "standardized"})
    with factory.begin() as session:
        UserSettingsRepository(session).save(settings)

    walks = 0
    cohorts = 0
    backups = 0
    slow_calls_on_gui_thread: list[str] = []
    gui_thread = threading.get_ident()
    real_walk = capacity_module._walk
    real_backup = mutation_module._create_or_reuse_verified_backup
    real_resolve = cohort_module.AlbumArtworkCohortService.resolve
    armed = threading.Event()
    # Set when the measurement ends: a slowed walk still waiting returns at once.
    finished = threading.Event()

    def note_gui_call(name: str) -> None:
        if threading.get_ident() == gui_thread:
            slow_calls_on_gui_thread.append(name)

    def slow_walk(folder, cancelled):  # type: ignore[no-untyped-def]
        nonlocal walks
        if armed.is_set():
            walks += 1
            note_gui_call("recovery walk")
            finished.wait(options.walk_seconds)
        return real_walk(folder, cancelled)

    def slow_backup(**kwargs):  # type: ignore[no-untyped-def]
        nonlocal backups
        if armed.is_set():
            backups += 1
            note_gui_call("verified backup")
        time.sleep(options.backup_seconds)
        return real_backup(**kwargs)

    def slow_resolve(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal cohorts
        if armed.is_set():
            cohorts += 1
            note_gui_call("album cohort")
        time.sleep(options.cohort_seconds)
        return real_resolve(self, *args, **kwargs)

    capacity_module._walk = slow_walk
    mutation_module._create_or_reuse_verified_backup = slow_backup
    cohort_module.AlbumArtworkCohortService.resolve = slow_resolve  # type: ignore[method-assign]
    QMessageBox.question = staticmethod(  # type: ignore[method-assign]
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes
    )

    def wait_until_ready(condition: Callable[[], bool], timeout: float) -> bool:
        if condition():
            return True
        loop = QEventLoop()
        check = QTimer()
        watchdog = QTimer()
        watchdog.setSingleShot(True)
        ready = False

        def observe() -> None:
            nonlocal ready
            if condition():
                ready = True
                loop.quit()

        check.timeout.connect(observe)
        watchdog.timeout.connect(loop.quit)
        check.start(20)
        watchdog.start(max(1, int(timeout * 1000)))
        loop.exec()
        check.stop()
        watchdog.stop()
        return ready

    window = MainWindow(factory, user_settings=settings, defer_startup_work=True)
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)

    def idle() -> bool:
        return not window._has_active_job(ignore_identification=True)

    backup_root = Path(settings.backup_directory or "").expanduser().absolute()
    cached_age = getattr(capacity_module, "recovery_figures_age", lambda _root: None)

    def startup_ready() -> bool:
        return (
            window.review_page.review_model.rowCount() > 0
            and idle()
            and (
                window.backup_controls._backup_usage_measurement is not None
                or cached_age(backup_root) is not None
            )
        )

    ticks: list[float] = []
    timer = QTimer()
    timer.setInterval(20)
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    committed: float | None = None
    store = FileTransactionEventStore(factory)

    def apply_settled() -> bool:
        nonlocal committed
        if committed is None and any(
            event.event_type == "COMMITTED" for event in store.list_recent(limit=5)
        ):
            committed = time.monotonic()
        return committed is not None and idle()

    try:
        if not wait_until_ready(startup_ready, 60):
            print(json.dumps({"error": "The seeded Review queue and backup usage are not ready"}))
            return 1
        window.review_page.review_table.selectRow(0)
        button = window.findChild(QPushButton, "approveAndApplyChangesButton")
        if button is None or not wait_until_ready(button.isEnabled, 60):
            print(json.dumps({"error": "Approve & Apply is not available on the seeded proposal"}))
            return 1

        armed.set()
        timer.start()
        clicked = time.monotonic()
        button.click()
        wait_until_ready(apply_settled, options.timeout)
    finally:
        timer.stop()
        armed.clear()
        finished.set()
        # Let any queued worker completion reach the window before deleting it.
        wait_until_ready(idle, 60)
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)

    points = [clicked, *ticks]
    gaps = [(later - earlier, later) for earlier, later in itertools.pairwise(points)]
    longest, answered = max(gaps) if gaps else (0.0, clicked)
    result = {
        "source": str(options.source) if options.source else "this tree",
        "injected": {
            "walk_seconds": options.walk_seconds,
            "cohort_seconds": options.cohort_seconds,
            "backup_seconds": options.backup_seconds,
        },
        "walks_after_click": walks,
        "cohort_reads_after_click": cohorts,
        "verified_backups_after_click": backups,
        "slow_calls_on_gui_thread": slow_calls_on_gui_thread,
        "longest_event_loop_stall_seconds": round(longest, 3),
        "click_to_answering_again_seconds": round(answered - clicked, 3),
        "click_to_committed_seconds": None if committed is None else round(committed - clicked, 3),
    }
    print(json.dumps(result, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
