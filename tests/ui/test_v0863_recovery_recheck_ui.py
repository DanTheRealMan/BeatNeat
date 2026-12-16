"""0.8.63 (recovery-count, follow-up): the recovery check just before a confirmed write.

The desktop checked the recovery folder once per Apply, before its confirmation; the write after
it checked nothing, so a confirmation left open while other writes filled the folder wrote on
figures that no longer held. Now the write's worker checks once more before it changes anything
(``ui/recovery_recheck.py``). These tests count walks (never time them):

* a confirmation kept open past ten minutes while the journals' mark grows (the Apply's own
  start, other writes) and the folder fills: near the limit the write counts the folder again and
  stops before writing, with the reason;
* a confirmation answered at once: the write needs no new count and its preflight's reservation
  is not counted twice (an Apply that fits exactly still writes);
* the free space: backups that no longer fit, and a low-disk warning the confirmation did not
  show, stop the write.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from PySide6.QtWidgets import QLabel, QListWidget, QMessageBox, QTableView
from tests.ui.test_main_window import _approve_current_review_for_apply, _seed_review_candidate

import beatneat.application.recovery_capacity as recovery_capacity
from beatneat.application.recovery_capacity import recovery_root_key
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.recovery_recheck import (
    ApplyReservation,
    RecoveryRecheckRefused,
    recheck_before_write,
)

_WAIT_MS = 30_000


@pytest.fixture(autouse=True)
def _fresh_cache() -> object:
    recovery_capacity.clear_recovery_usage_cache()
    yield
    recovery_capacity.clear_recovery_usage_cache()


class _Walks:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0
        real = recovery_capacity._walk

        def walk(root: Path, cancelled):  # type: ignore[no-untyped-def]
            self.count += 1
            return real(root, cancelled)

        monkeypatch.setattr(recovery_capacity, "_walk", walk)


def _backups(root: Path, files: int, *, start: int = 0) -> Path:
    for index in range(start, start + files):
        folder = root / f"{index:032x}"
        folder.mkdir(parents=True)
        (folder / "backup.mp3").write_bytes(b"b" * 10)
    return root


def _library_window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, maximum_files: int
) -> tuple[MainWindow, Path, Path]:
    library = tmp_path / "library"
    song = library / "incoming" / "song.mp3"
    song.parent.mkdir(parents=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old title"]))
    tags.add(TPE1(encoding=3, text=["Old artist"]))
    tags.save(song, v2_version=3)
    song.write_bytes(song.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    _seed_review_candidate(factory, song, title="Reviewed title", artist="Reviewed artist")
    backups = _backups(tmp_path / "backups", 3)
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            path_update_mode="keep_current",
            backup_directory=str(backups),
            recovery_limit_mode="file_count",
            recovery_max_file_count=maximum_files,
            recovery_usage_check="background_refresh",
        ),
    )
    qtbot.addWidget(window)
    status = window.settings_controls.backup_usage_status
    qtbot.waitUntil(lambda: status.text().startswith("3 files ·"), timeout=_WAIT_MS)
    return window, song, backups


def _apply(qtbot: Any, window: MainWindow) -> None:
    window.findChild(QListWidget, "navigationRail").setCurrentRow(Workspace.REVIEW)
    window.findChild(QTableView, "reviewQueueTable").selectRow(0)
    _approve_current_review_for_apply(window).click()
    qtbot.waitUntil(
        lambda: window._file_preflight_thread is None and window._file_mutation_thread is None,
        timeout=_WAIT_MS,
    )


def _title(song: Path) -> list[str]:
    return list(ID3(song).getall("TIT2")[0].text)


def _reservations(root: Path) -> list[tuple[int, int, int]]:
    with recovery_capacity._USAGE_CACHE_LOCK:
        cached = recovery_capacity._USAGE_CACHE.get(recovery_root_key(root))
        return [] if cached is None else list(cached.reservations)


def test_a_confirmation_left_open_past_ten_minutes_is_counted_again_and_stops_the_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch)
    # 3 backups counted + this Apply's 1 = 4: within a limit of 4, but not 10% below it.
    window, song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=4)
    counted = walks.count
    marks: list[tuple[int, ...]] = []

    def confirmation_left_open(*_args: object) -> QMessageBox.StandardButton:
        # Eleven minutes pass with the confirmation open; another writer adds two backups, and
        # the journals' mark grows (the Apply's own start was recorded too).
        with recovery_capacity._USAGE_CACHE_LOCK:
            cached = recovery_capacity._USAGE_CACHE[recovery_root_key(backups)]
            cached.walk_started -= 660.0
            cached.walk_finished -= 660.0
            assert cached.journal_mark is not None
            marks.append(cached.journal_mark)
        _backups(backups, 2, start=100)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirmation_left_open)
    _apply(qtbot, window)

    # Before 0.8.63 the write went ahead on the figures counted before the confirmation.
    assert _title(song) == ["Old title"]
    assert walks.count == counted + 1  # counted again, then refused
    assert marks and window.backup_controls.journal_mark() != marks[0]
    status = window.findChild(QLabel, "reviewActionStatus")
    assert status.text() == "Apply stopped · the reason is in Activity"
    assert status.toolTip().startswith(
        "Nothing was written: the recovery folder was checked again just before the write."
    )
    assert "file-count limit would be exceeded" in status.toolTip()
    assert _reservations(backups) == []  # nothing stays reserved for a write that never ran
    assert not tuple(backups.glob("*/song.mp3"))


def test_a_confirmation_answered_at_once_writes_without_a_new_count_or_a_double_count(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch)
    window, song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=4)
    counted = walks.count
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    _apply(qtbot, window)
    # 3 + 1 = 4 fits exactly: the preflight's reservation is given back before the re-check, so
    # this Apply is counted once (twice would be 5, over the limit).
    assert _title(song) == ["Reviewed title"]
    assert walks.count == counted
    assert [files for _order, files, _bytes in _reservations(backups)] == [1]


def _assessment(window: MainWindow, root: Path, **options: Any) -> Any:
    return window.backup_controls.assess_recovery_capacity(
        root, planned_file_count=1, planned_bytes=10, **options
    )


def test_backups_that_no_longer_fit_the_free_space_stop_the_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=1_000)
    # 0.8.63 (T1005 finding 8): the Apply's reservation, as its preflight holds it.
    reserved = ApplyReservation()
    confirmed = _assessment(window, backups, on_reserved=reserved.holder(backups))
    assert confirmed.allowed and reserved.held()
    total = 1_000_000_000
    monkeypatch.setattr(
        recovery_capacity,
        "_disk_usage",
        lambda _root: recovery_capacity._DiskSpace(total=total, free=4),
    )
    with pytest.raises(
        RecoveryRecheckRefused,
        match="The backups need 10 bytes and the recovery disk has 4 bytes free",
    ):
        recheck_before_write(
            window.backup_controls,
            backups,
            planned_file_count=1,
            planned_bytes=10,
            confirmed=confirmed,
            reservation=reserved,
        )
    assert _reservations(backups) == []


def test_a_low_disk_warning_the_confirmation_did_not_show_stops_the_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window, _song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=1_000)
    # 0.8.63 (T1005 finding 8): the Apply's reservation, as its preflight holds it.
    reserved = ApplyReservation()
    confirmed = _assessment(window, backups, on_reserved=reserved.holder(backups))
    assert confirmed.allowed and not confirmed.low_disk_warning
    # The disk filled while the confirmation was open: 1% free, below the 5% minimum.
    monkeypatch.setattr(
        recovery_capacity,
        "_disk_usage",
        lambda _root: recovery_capacity._DiskSpace(total=100_000, free=1_000),
    )
    with pytest.raises(RecoveryRecheckRefused, match="the confirmation did not say"):
        recheck_before_write(
            window.backup_controls,
            backups,
            planned_file_count=1,
            planned_bytes=10,
            confirmed=confirmed,
            reservation=reserved,
        )
    # Shown at the confirmation, the same warning lets the write go ahead.
    shown = recheck_before_write(
        window.backup_controls,
        backups,
        planned_file_count=1,
        planned_bytes=10,
        confirmed=_assessment(window, backups),
        reservation=None,
    )
    assert shown.allowed and shown.low_disk_warning


def test_a_recheck_within_the_headroom_answers_at_once_from_older_figures(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    walks = _Walks(monkeypatch)
    window, _song, backups = _library_window(qtbot, tmp_path, monkeypatch, maximum_files=1_000)
    # 0.8.63 (T1005 finding 8): the Apply's reservation, as its preflight holds it.
    reserved = ApplyReservation()
    confirmed = _assessment(window, backups, on_reserved=reserved.holder(backups))
    counted = walks.count
    with recovery_capacity._USAGE_CACHE_LOCK:
        cached = recovery_capacity._USAGE_CACHE[recovery_root_key(backups)]
        cached.walk_started -= 660.0
        cached.walk_finished -= 660.0
    monkeypatch.setattr(window.backup_controls, "journal_mark", lambda: (10**9,))
    done = threading.Event()
    result: list[Any] = []

    def recheck() -> None:
        result.append(
            recheck_before_write(
                window.backup_controls,
                backups,
                planned_file_count=1,
                planned_bytes=10,
                confirmed=confirmed,
                reservation=reserved,
            )
        )
        done.set()

    threading.Thread(target=recheck, daemon=True).start()
    # Far below the limit: the old figures answer without waiting for a count (one may start in
    # the background to refresh them, as for any check).
    assert done.wait(5.0)
    assert result[0].allowed and result[0].current_file_count == 3
    assert walks.count <= counted + 1
