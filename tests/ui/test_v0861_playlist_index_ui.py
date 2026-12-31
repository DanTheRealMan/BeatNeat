"""0.8.61 (part playlist-index): the desktop's playlist search shows its folders, the time left,
and Pause, Continue and Cancel; its two settings sit beside the playlist update setting."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from beatneat.application import playlist_file_updates as updates
from beatneat.application.playlist_index import playlist_index_for
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.folder_listing import list_folder, stat_entry
from beatneat.ui.job_choices import answer_with
from beatneat.ui.main_window import MainWindow
from beatneat.ui.path_naming_settings import PathNamingSettingsGroup
from beatneat.ui.review_progress import STEP_PLAYLIST_SEARCH, STEP_READING_TAGS, search_detail


def _window(qtbot: object, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)  # type: ignore[attr-defined]
    return window


def _shown(widget: object) -> bool:
    # The window is not shown in tests: a control the line shows is one it has not hidden.
    return not widget.isHidden()  # type: ignore[attr-defined]


def _library(tmp_path: Path) -> Path:
    library = tmp_path / "Library"
    for artist in range(6):
        for album in range(4):
            (library / f"Artist {artist}" / f"Album {album}").mkdir(parents=True)
    return library


def test_the_search_line_offers_pause_and_cancel_then_continue_goes_on(
    qtbot: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    controller = window.review_apply_controller
    line = window.review_page.review_progress
    library = _library(tmp_path)
    source = library / "Artist 1" / "Album 2" / "Song.mp3"
    index = playlist_index_for(window._session_factory)
    listed: list[str] = []
    line_seen = threading.Event()

    def slow_listing(path: str):  # type: ignore[no-untyped-def]
        listed.append(path)
        time.sleep(0.05)
        if len(listed) > 12:  # a busy computer shows the line later than the search is done
            line_seen.wait(30)
        return list_folder(path)

    monkeypatch.setattr(index, "_lister", slow_listing)
    monkeypatch.setattr(index, "_stat", stat_entry)
    # A library at rest: every folder's stamp is older than five minutes.
    monkeypatch.setattr(index, "_clock_ns", lambda: time.time_ns() + 86_400 * 10**9)
    runs: list[int] = []
    searching = threading.Event()

    def check() -> object:
        runs.append(len(listed))
        controller._preflight_step(STEP_PLAYLIST_SEARCH)
        searching.set()
        updates.plan_playlist_review(
            (ScanRoot(library),),
            {source: None},
            cancelled=controller._preflight_stopped,
            search=controller.playlist_search(),
        )
        controller._preflight_step(STEP_READING_TAGS)
        return object()

    controller._file_workflow_operation_id = "a" * 32
    controller._start_file_preflight(check, action="apply", status="Preparing")
    qtbot.waitUntil(searching.is_set, timeout=5_000)  # type: ignore[attr-defined]
    qtbot.waitUntil(  # type: ignore[attr-defined]
        lambda: _shown(line.pause_button) and "folder" in line.text(), timeout=25_000
    )
    line_seen.set()
    # 0.8.61 integration: the shared controls, no Stop.
    assert _shown(line.cancel_button) and not _shown(line.continue_button)
    qtbot.waitUntil(lambda: len(listed) >= 3, timeout=5_000)  # type: ignore[attr-defined]
    controller.pause_preflight()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=10_000)  # type: ignore[attr-defined]
    status = window.review_page.review_action_status
    assert "paused" in status.text()
    assert line.is_paused
    assert _shown(line.continue_button) and _shown(line.cancel_button)
    assert not _shown(line.pause_button)
    checked = index.folder_count
    assert 0 < checked < 31

    # Continue runs the checks again; the search goes on from what it kept.
    listed_before = len(listed)
    controller.continue_preflight()
    qtbot.waitUntil(lambda: not controller.busy(), timeout=20_000)  # type: ignore[attr-defined]
    assert len(runs) == 2
    assert index.folder_count == 31
    assert len(listed) - listed_before < 31
    assert not line.is_paused


def test_cancel_asks_first_and_then_ends_the_apply(qtbot: object, tmp_path: Path) -> None:
    window = _window(qtbot, tmp_path)
    controller = window.review_apply_controller
    line = window.review_page.review_progress
    release = threading.Event()

    def check() -> object:
        controller._preflight_step(STEP_PLAYLIST_SEARCH)
        while not release.is_set() and not controller._preflight_stopped():
            time.sleep(0.02)
        controller._preflight_step(STEP_READING_TAGS)
        return object()

    controller._file_workflow_operation_id = "b" * 32
    controller._start_file_preflight(check, action="apply", status="Preparing")
    qtbot.waitUntil(lambda: _shown(line.cancel_button), timeout=5_000)  # type: ignore[attr-defined]
    # 0.8.61 integration: the line's Cancel asks the shared question first.
    with answer_with(cancel=False) as asked:
        line.cancel_button.click()
    assert len(asked) == 1 and controller.busy()
    with answer_with(cancel=True) as asked:
        line.cancel_button.click()
    assert len(asked) == 1
    qtbot.waitUntil(lambda: not controller.busy(), timeout=5_000)  # type: ignore[attr-defined]
    release.set()
    assert "cancelled before writing" in window.review_page.review_action_status.text()
    assert not line.is_paused


def test_the_search_detail_words() -> None:
    assert search_detail(5, None) == "Counting… 5 folders so far"
    # 0.8.61 integration: the shared words of a long job.
    assert (
        search_detail(1_234, 25_263) == "1,234 of 25,263 folders done · 5% · Working out the time"
    )
    assert (
        search_detail(12_000, 25_263, 20.0)
        == "12,000 of 25,263 folders done · 48% · less than a minute left"
    )


def test_the_two_settings_sit_beside_the_playlist_update_setting(qtbot: object) -> None:
    group = PathNamingSettingsGroup(
        UserSettings(playlist_index_enabled=False, playlist_index_full_listing_days=30)
    )
    values = group.values()
    assert values["playlist_index_enabled"] is False
    assert values["playlist_index_full_listing_days"] == 30
    assert not group.playlist_index_full_listing_days_setting.isEnabled()
    group.playlist_index_enabled_setting.setChecked(True)
    assert group.playlist_index_full_listing_days_setting.isEnabled()
    widgets = group.field_widgets()
    assert widgets["playlist_index_enabled"].objectName() == "playlistIndexEnabledCheckBox"
    assert (
        widgets["playlist_index_full_listing_days"].objectName()
        == "playlistIndexFullListingDaysSpinBox"
    )
