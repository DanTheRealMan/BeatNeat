"""Offscreen draft language review on a synthetic UAT seed only.

Run once per language in a fresh process. Omitting --pictures measures only startup.
No preference is saved and the pictured confirmations always decline.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any


@contextmanager
def preview_language(application: Any, language: str) -> Iterator[None]:
    """Keep Qt's translator alive exactly as long as the trial's widgets."""

    from PySide6.QtCore import QLibraryInfo, QTranslator

    from beatneat.messages import LANGUAGES, load_catalog, using_catalog

    catalog = load_catalog(language)
    if catalog.language != language:
        raise ValueError("The draft catalog is missing or could not be loaded.")
    translator = QTranslator()
    if language in LANGUAGES:
        folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if not translator.load(f"qtbase_{language}", folder):
            raise ValueError("The Qt catalog is unavailable.")
        application.installTranslator(translator)
    try:
        with using_catalog(catalog):
            yield
    finally:
        if language in LANGUAGES:
            application.removeTranslator(translator)


def _confirmations(window: Any) -> list[Any]:
    """Collect the actual two presentation specs without asking for or allowing a write."""

    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    from beatneat.application.mutation_plan import MutationManifest
    from beatneat.audio.id3_reader import ID3Metadata
    from beatneat.audio.id3_writer import ManagedID3Values
    from beatneat.ui import review_apply_controller as review
    from beatneat.ui.review_records import FileApplyPreflight
    from beatneat.ui.write_confirmation import spec_from_legacy
    from beatneat.ui.write_dialog import WriteDialogSpec

    path = Path(r"M:\Music\Sea Glass\01 Low Tide.mp3")
    backup = Path(r"M:\Backups\Sea Glass\01 Low Tide.mp3")
    values = ManagedID3Values(
        "Low Tide",
        "Sea Glass",
        "Sea Glass",
        "Salt Air",
        None,
        None,
        None,
        None,
        "2004",
        "Folk",
    )
    manifest = Mock(
        spec=MutationManifest,
        source=SimpleNamespace(path=path),
        target_path=path,
        backup_path=backup,
        managed_values=values,
        companions=(),
        playlist_edits=(),
        requires_source_removal=False,
    )
    preview = FileApplyPreflight(
        manifest=manifest,
        target=Mock(),
        current=ID3Metadata(
            "Low tide",
            ("Sea Glass",),
            "Sea Glass",
            "Salt Air",
            None,
            None,
            None,
            None,
            date="2004",
            genre="Folk",
        ),
        recovery_capacity=SimpleNamespace(low_disk_warning=False),
    )
    receipt = SimpleNamespace(
        target_path=path,
        source_path=path,
        backup_path=backup,
        operation_id="synthetic",
        manifest=manifest,
    )
    specs = []

    def decline(_parent: Any, spec: Any, **options: Any) -> bool:
        specs.append(spec_from_legacy(spec) if isinstance(spec, WriteDialogSpec) else spec)
        return False

    controller = window.review_apply_controller
    with patch.object(review, "confirm_write", decline):
        controller._confirm_file_apply(preview, retain_backup=True)
        controller._undo_file_receipt(receipt)
    if len(specs) != 2:
        raise ValueError("Both confirmations must be displayed in the trial.")
    return specs


def _pictures(application: Any, window: Any, folder: Path) -> dict[str, Any]:
    from unittest.mock import Mock, patch

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea

    from beatneat.ui.first_run import FirstRunCallbacks, FirstRunDialog, FirstRunEnvironment
    from beatneat.ui.first_run_assistant import AssistantFound, AssistantStepCallbacks
    from beatneat.ui.navigation_map import Workspace
    from beatneat.ui.review_workspace import ReviewApplyBar
    from beatneat.ui.write_confirmation import DIALOG_MIN_WIDTH, StructuredWriteDialog

    folder.mkdir(parents=True, exist_ok=False)
    forms = _confirmations(window)
    checks: dict[str, Any] = {}

    def grab(widget: Any, name: str, width: int) -> None:
        for _ in range(5):
            application.processEvents()
        image = widget.grab().toImage()
        if image.width() != width:
            raise ValueError(f"{name}: requested {width}, got {image.width()}")
        filename = f"{width}-{name}.png"
        if not image.save(str(folder / filename)):
            raise OSError("Unable to save trial image.")
        issues = []
        for control in widget.findChildren(QPushButton) + widget.findChildren(QLabel):
            if not control.isVisible() or not control.text():
                continue
            if isinstance(control, QLabel) and control.wordWrap():
                required = control.heightForWidth(control.width())
                if required > control.height() + 2:
                    issues.append((control.objectName(), "height", required, control.height()))
            elif control.sizeHint().width() > control.width() + 2:
                issues.append(
                    (control.objectName(), "width", control.sizeHint().width(), control.width())
                )
        checks[filename] = issues

    def wait_for(ready: Callable[[], bool], name: str) -> None:
        deadline = time.perf_counter() + 45
        QTest.qWait(150)
        while not ready():
            if time.perf_counter() >= deadline:
                raise RuntimeError(f"The synthetic {name} view did not finish loading.")
            QTest.qWait(20)
        QTest.qWait(150)

    def workspaces(width: int) -> None:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        library = window.library_workspace
        library.show_library_view("tracks")
        table = library.inventory_table
        wait_for(lambda: bool(table.model().rowCount()), "Library")
        table.selectRow(0)
        QTest.qWait(350)
        grab(window, "library", width)
        library.show_library_view("albums")
        wait_for(lambda: not window.albums_controller.reading, "Albums")
        grab(window, "albums", width)
        library.show_library_view("tracks")

        window.navigation.setCurrentRow(Workspace.ACTIVITY)
        activity = window.activity_workspace
        activity.show_feed()
        readers = window.activity_controller
        wait_for(lambda: activity.loaded and not readers._feed_runner.busy, "Activity")
        rows = activity.rows()
        if rows:
            rows[0].set_expanded(True)
            wait_for(lambda: not readers._detail_runner.busy, "Activity details")
        grab(window, "activity", width)
        activity.show_journal()
        QTest.qWait(500)
        grab(window, "journal", width)
        activity.show_feed()

    def review_details(width: int) -> None:
        workspace = window.review_workspace
        why = workspace.why_panel
        expanded = why.is_expanded
        workspace.set_why_expanded(True)
        wait_for(lambda: why.shown is not None, "proposal explanation")
        workspace.proposal_scroll.verticalScrollBar().setValue(0)
        grab(window, "why", width)
        workspace.set_evidence_visible(True)
        QTest.qWait(350)
        drawer = workspace.findChild(QScrollArea, "reviewEvidenceScroll")
        scroll = drawer.verticalScrollBar()
        scroll.setValue(0)
        grab(window, "evidence", width)
        scroll.setValue(scroll.maximum())
        grab(window, "decision", width)
        scroll.setValue(0)
        workspace.set_evidence_visible(False)
        workspace.set_why_expanded(expanded)
        workspace.proposal_scroll.verticalScrollBar().setValue(0)

    environment = FirstRunEnvironment(
        roots=(),
        default_recursive=True,
        default_location="",
        fingerprint_executable="",
        fpcalc_available=False,
        fpcalc_detail="",
        online_lookup_enabled=False,
        acoustid_enabled=False,
        musicbrainz_enabled=False,
        acoustid_key_stored=False,
        plex_enabled=False,
        plex_server_url="",
        plex_token_stored=False,
        fresh=True,
    )
    # Never discover real programs or services while visiting the Assistant page.
    unused = Mock(side_effect=AssertionError("Unexpected setup action"))
    callbacks = FirstRunCallbacks(
        apply=unused,
        check_fpcalc=unused,
        choose_folder=unused,
        choose_fpcalc=unused,
        open_url=unused,
        assistant=AssistantStepCallbacks(AssistantFound, unused),
    )
    for width in (1500, window.minimumWidth()):
        welcome = FirstRunDialog(environment, callbacks)
        welcome.resize(1500 if width == 1500 else 1, 630)
        welcome.show()
        steps = ("welcome", "folders", "identification", "plex", "assistant", "summary")
        for index, name in enumerate(steps):
            if index:
                welcome.go_next()
            if welcome.page_index != index:
                raise RuntimeError(f"Setup did not reach {name}.")
            if name == "assistant":
                deadline = time.perf_counter() + 10
                while welcome.assistant_step._look_runner.busy and time.perf_counter() < deadline:
                    QTest.qWait(20)
                if welcome.assistant_step._look_runner.busy:
                    raise RuntimeError("Synthetic Assistant inspection did not finish.")
            QTest.qWait(100)
            grab(welcome, name, welcome.width())
        welcome.reject()

        for name, spec in zip(("apply", "undo"), forms, strict=True):
            frame = StructuredWriteDialog(spec)
            frame.panel.steps_toggle.setChecked(True)
            dialog_width = 1500 if width == 1500 else DIALOG_MIN_WIDTH
            frame.resize(dialog_width, 760)
            frame.show()
            grab(frame, name, dialog_width)
            frame.reject()

        bar = ReviewApplyBar()
        bar.set_pending(1)
        height = bar.heightForWidth(width) if bar.hasHeightForWidth() else bar.sizeHint().height()
        bar.resize(width, height)
        bar.show()
        grab(bar, "approved", width)
        bar.close()

        window.resize(width, 900)
        window.navigation.setCurrentRow(Workspace.HOME)
        QTest.qWait(750)
        # A busy machine can still be reading the synthetic checks at this point.
        # Capture the completed card at both widths, including its translated counts.
        shell = window.shell
        deadline = time.perf_counter() + 30
        while (
            shell._home_runner.busy
            or shell._home_reads
            or shell._status_runner.busy
            or shell._status_pending_render is not None
        ):
            if time.perf_counter() >= deadline:
                raise RuntimeError("The synthetic Home checks did not finish.")
            QTest.qWait(20)
        grab(window, "home", width)
        if width != 1500:
            # A small window has the narrow menu by itself (0.9.13).
            window.main_menu.set_choice("narrow")
            QTest.qWait(250)
            grab(window, "collapsed", width)
        workspaces(width)
        window.navigation.setCurrentRow(Workspace.REVIEW)
        page = window.review_page
        deadline = time.perf_counter() + 30
        while not page.review_table.model().rowCount() and time.perf_counter() < deadline:
            QTest.qWait(20)
        page.review_table.selectRow(0)
        while not page.approve_button.isEnabled() and time.perf_counter() < deadline:
            QTest.qWait(20)
        if not page.approve_button.isEnabled():
            raise RuntimeError("The synthetic proposal did not finish loading.")
        workspace = window.review_workspace
        if not workspace.queue_panel.isHidden():
            workspace.queue_toggle_button.click()
        window.activateWindow()
        page.approve_button.setFocus()
        QTest.qWait(500)
        grab(window, "review", width)
        review_details(width)
        page.approve_button.setFocus()
        QTest.keyClick(page.approve_button, Qt.Key.Key_F1)
        window.help_panel.ensure_built()
        if not window.help_panel.isVisible() or window.help_panel.topic_id != "review":
            raise RuntimeError("Review F1 did not open its card.")
        grab(window, "help", width)
        window.help_panel.close_panel()
        with patch.object(window, "_safe_mode", True):
            window.review_apply_controller.apply_selected_file_changes()
        grab(window, "refusal", width)
        page.review_action_status.clear()
    return checks


def _peak_memory_mb() -> float:
    if sys.platform != "win32":
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss / (1024**2 if sys.platform == "darwin" else 1024)

    import ctypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("page_faults", ctypes.c_ulong),
            ("peak_working_set", ctypes.c_size_t),
            ("remaining_sizes", ctypes.c_size_t * 7),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    # The current-process pseudo-handle has to be pointer-sized on 64-bit Windows.
    measure = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    if not measure(ctypes.c_void_p(-1), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.peak_working_set / 1024**2


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--language", choices=("en", "de", "fr", "es", "pseudo"), default="en")
    parser.add_argument("--pictures", type=Path)
    parser.add_argument("--theme", choices=("light", "midnight"), default="light")
    args = parser.parse_args()
    root = args.root.resolve()
    if Path(tempfile.gettempdir()).resolve() not in root.parents:
        raise SystemExit("Use a synthetic UAT root under the temporary directory.")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

    from measure_startup import _PaintWatcher, _redirect_platform_folders

    _redirect_platform_folders(root.parent / "language-trial-profile")
    if args.seed:
        from beatneat.application.uat_seed import seed_synthetic_uat

        seed_synthetic_uat(root)
        print("Created the isolated UAT seed.")
        return

    started = time.perf_counter()
    cpu = time.process_time()
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtWidgets import QApplication

    from beatneat.application.uat_seed import load_synthetic_uat
    from beatneat.db.engine import create_database, create_session_factory
    from beatneat.ui import app as desktop
    from beatneat.ui.appearance import appearance_stylesheet
    from beatneat.ui.main_window import MainWindow

    paths = load_synthetic_uat(root)
    engine = create_database(paths.database_path)
    factory = create_session_factory(engine)
    settings = desktop.load_user_settings(factory).model_copy(update={"theme": args.theme})
    application = QApplication(sys.argv[:1])
    application.setCursorFlashTime(0)
    desktop.register_bundled_fonts()
    before = _peak_memory_mb()
    beginning = time.perf_counter()

    context = (
        nullcontext() if args.language == "en" else preview_language(application, args.language)
    )
    with context:
        install_ms = (time.perf_counter() - beginning) * 1_000
        window = MainWindow(
            factory,
            user_settings=settings,
            cache_dir=paths.cache_dir,
            show_disk_alerts=False,
            update_state_path=None,
            sqlite_folder=None,
            defer_startup_work=True,
        )
        application.setStyleSheet(appearance_stylesheet(args.theme, settings.font_size))
        watcher = _PaintWatcher(window, QEvent, QObject)
        window.resize(1500, 900)
        window.show()
        watcher.wait(application, timeout=120)
        if not watcher._painted:
            raise RuntimeError("No first paint.")
        result = {
            "language": args.language,
            "theme": args.theme,
            "to_paint_s": time.perf_counter() - started,
            "cpu_s": time.process_time() - cpu,
            "load_ms": install_ms,
            "before_peak_MiB": before,
            "paint_peak_MiB": _peak_memory_mb(),
        }
        try:
            if args.pictures:
                result["fit"] = _pictures(application, window, args.pictures / args.language)
        finally:
            from PySide6.QtTest import QTest

            QTest.qWait(500)
            if not window.close():
                raise RuntimeError("The trial window refused to close.")
            window.deleteLater()
            application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            application.processEvents()
            engine.dispose()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
