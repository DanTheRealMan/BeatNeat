"""The first scan must never invent a file count or claim to be almost finished."""

from pathlib import Path
from typing import Any

from beatneat.application.scan_service import ScanProgress
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow


def test_count_the_actual_folder_without_mistaking_other_tracks_for_the_scope(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from threading import Event

    from beatneat.application.scan_service import ScanResult, ScanService

    folder = tmp_path / "Songs"
    folder.mkdir()
    for i in range(7):
        (folder / f"Rain {i}.wav").touch()
    (folder / "Notes.txt").touch()
    (folder / "Subfolder").mkdir()
    (folder / "Subfolder" / "Other.wav").touch()
    engine = create_database(tmp_path / "inventory.sqlite3")
    window = MainWindow(create_session_factory(engine))
    qtbot.addWidget(window)
    scan = window.scan_controller
    release = Event()

    def hold(*args: Any, **kwargs: Any) -> ScanResult:
        release.wait(10)
        return ScanResult(files_seen=7, errors=0, job_id="example")

    monkeypatch.setattr(ScanService, "scan", hold)
    try:
        scan.start_scan_scope((ScanRoot(folder, recursive=False),), (), scope_label="Songs")
        assert scan.job.progress.total is None
        assert window.progress_bar.maximum() == 0
        qtbot.waitUntil(lambda: scan.job.progress.total == 7, timeout=4000)
        scan._on_scan_progress(ScanProgress(3, folder / "Rain 2.wav", "Scanned"))
        assert scan.job.progress.done == 3
        assert "Rain 2.wav" in window.status_label.text()
        assert window.progress_bar.maximum() == 7
        scan._on_scan_progress(ScanProgress(8, folder / "New.wav", "Scanned"))
        assert scan.job.progress.total is None
        assert window.progress_bar.maximum() == 0
    finally:
        release.set()
        qtbot.waitUntil(lambda: scan.job.thread is None, timeout=10000)
        window.close()
        engine.dispose()


def test_scan_asks_for_writing_before_starting(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    window = MainWindow(create_session_factory(engine))
    qtbot.addWidget(window)
    window.scan_controller.add_scope_root(tmp_path, recursive=True)
    requests = []
    starts = []

    def refuse(show: Any, **options: Any) -> bool:
        requests.append(options)
        show("This window is read-only")
        return True

    monkeypatch.setattr(window.writer_lease_controller, "change_refused", refuse)
    monkeypatch.setattr(
        window.scan_controller, "start_scan_scope", lambda *a, **kw: starts.append(a)
    )
    window.scan_controller.start_scan()
    assert not starts and requests
    assert requests[0].get("ask") or requests[0].get("retry")
    assert "read-only" in window.status_label.text()
    window.close()
    engine.dispose()


def test_no_files_found_is_not_a_complete_scan(
    qtbot: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    from beatneat.application.scan_service import ScanResult

    engine = create_database(tmp_path / "inventory.sqlite3")
    window = MainWindow(create_session_factory(engine))
    qtbot.addWidget(window)
    messages = []
    monkeypatch.setattr(window.shell, "announce", lambda *args, **_: messages.append(args))
    window.scan_controller._on_scan_finished(ScanResult(0, 0, "empty"))
    assert messages[-1][1] == "0 files read"
    assert "folder" in window.status_label.text().lower()
    assert "complete" not in window.status_label.text().lower()
    for count in (0, 3):
        window.scan_controller._on_scan_finished(
            ScanResult(count, 0, "offline", unavailable_roots=1)
        )
        assert "unavailable" in window.status_label.text().lower()
        assert messages[-1][1] == f"{count} files read"
        assert "drive" in window.status_label.text().lower()
    window.close()
    engine.dispose()
