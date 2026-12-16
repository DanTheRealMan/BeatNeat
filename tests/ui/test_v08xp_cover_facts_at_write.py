"""0.8.15: the desktop reads the cover facts its writes left stale, and says so.

``ui/cover_facts_at_write.CoverFactsAtWrite`` asks its refresher to read once no write of the
window runs and the window may write, emits ``stored`` on the GUI thread, and stops with the
window (closed or deleted); ``MainWindow._refresh_summary`` (every data change) drives it; the
Albums view's count line counts the stale tracks apart. Synthetic files and databases only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QObject
from sqlalchemy import text
from tests.albums_fixtures import seed_tracks
from tests.unit.automation.cover_facts_support import picture, set_cover, track

from beatneat.application.album_index import album_tracks, clear_album_caches
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.cover_facts import CoverFacts
from beatneat.ui.cover_facts_at_write import CoverFactsAtWrite
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def _stale_library(tmp_path: Path) -> tuple[AutomationService, Path]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    written = track(music / "A" / "01.mp3", title="One", cover=picture(200, seed=1))
    service.add_root(music)
    service.scan(roots=[music])
    set_cover(written, picture(900, seed=1))
    info = os.stat(written)
    with service.session_factory.begin() as session:
        InventoryRepository(session).project_committed_file(
            source_path=written,
            target_path=written,
            size_bytes=info.st_size,
            modified_time_ns=info.st_mtime_ns,
            status="ok",
        )
    return service, written


def _widths(service: AutomationService) -> list[tuple[int | None, bool]]:
    with service.session_factory() as session:
        return [
            (row[0], bool(row[1]))
            for row in session.execute(text("SELECT width, stale_at IS NOT NULL FROM cover_facts"))
        ]


def test_it_reads_once_no_write_runs_and_reports_on_the_gui_thread(
    qtbot: Any, tmp_path: Path
) -> None:
    service, _written = _stale_library(tmp_path)
    parent = QObject()
    busy = [True]
    allowed = [True]
    wiring = CoverFactsAtWrite(
        factory=lambda: service.session_factory,
        settings=lambda: UserSettings(),
        writes_running=lambda: busy[0],
        may_write=lambda: allowed[0],
        parent=parent,
    )
    try:
        assert _widths(service) == [(200, True)]
        wiring.data_changed()  # a write still runs: nothing yet
        assert not wiring.refresher.running
        allowed[0], busy[0] = False, False
        wiring.data_changed()  # read-only (or Safe Mode): nothing
        assert not wiring.refresher.running
        allowed[0] = True
        with qtbot.waitSignal(wiring.stored, timeout=20_000) as blocker:
            wiring.data_changed()
        assert blocker.args == [1]
        assert _widths(service) == [(900, False)]
    finally:
        wiring.shutdown()
        service.close()
    assert not wiring.refresher.running
    wiring.data_changed()  # after its window closed: nothing
    assert not wiring.refresher.running


@pytest.fixture
def session_factory(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    seed_tracks(factory, tmp_path / "Music")
    clear_album_caches()
    return factory


def test_the_window_drives_it_and_stops_it_when_it_closes(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.library_page.refresh_summary()
    wiring = window._cover_facts_at_write
    assert wiring is not None and wiring.parent() is window
    window.close()
    assert wiring._closed
    assert not wiring.refresher.running


def test_the_albums_count_line_counts_stale_tracks_apart(
    qtbot: Any, session_factory: SessionFactory
) -> None:
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    try:
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        window.library_workspace.albums_view_button.click()
        controller = window.albums_controller
        qtbot.waitUntil(
            lambda: controller.index is not None and controller.facts.loaded,
            timeout=20_000,
        )
        records = [entry.record_ids[0] for entry in controller.index.albums[:2]]
        tracks = {item.record_id: item for item in album_tracks(session_factory, records)}
        CoverFactsStore(session_factory).put_many(
            [
                FactEntry(
                    record,
                    tracks[record].size_bytes,
                    tracks[record].modified_time_ns,
                    CoverFacts("no_picture"),
                )
                for record in records
            ]
        )
        # One of them is written (its size changes): its facts stay, stale.
        with session_factory.begin() as session:
            session.execute(
                text("UPDATE inventory_records SET size_bytes = size_bytes + 1 WHERE id = :id"),
                {"id": records[0]},
            )
        window.cover_facts_changed.emit()
        qtbot.waitUntil(
            lambda: controller.facts.coverage.tracks_stale == 1 and not controller.reading,
            timeout=20_000,
        )
        line = window.albums_view.count_line.text()
        assert "covers read for 1 of" in line
        assert "1 track changed since its cover facts were read" in line
    finally:
        window.close()


def test_the_setting_row_sits_in_covers_and_saves(qtbot: Any, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QComboBox
    from tests.ui.settings_layout_check import assert_placed

    from beatneat.db.settings_repository import UserSettingsRepository
    from beatneat.ui.cover_facts_settings import AT_WRITE_ROW, ROW_LABELS

    factory = create_session_factory(create_database(tmp_path / "settings.sqlite3"))
    window = MainWindow(factory)
    qtbot.addWidget(window)
    try:
        assert ROW_LABELS["cover_facts_at_write"] == AT_WRITE_ROW
        combo = window.findChild(QComboBox, "coverFactsAtWriteComboBox")
        assert combo is not None and combo.currentData() == "record"
        assert [combo.itemData(index) for index in range(combo.count())] == ["record", "skip"]
        assert_placed(window, "albums_live_show_detection", "cover_facts_at_write")
        combo.setCurrentIndex(combo.findData("skip"))
        window.save_settings()
        with factory() as session:
            assert UserSettingsRepository(session).load().cover_facts_at_write == "skip"
    finally:
        window.close()
