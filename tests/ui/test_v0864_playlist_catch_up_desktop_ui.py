"""0.8.64 review fixes on the desktop: catch-up's write guard and thread, and Apply after repairs.

* Preview… of Playlists to catch up follows the desktop's regular write guard (Safe Mode, a
  window that may not write), when it is clicked and again right before the confirmed write.
* It reads the playlists and writes them on a worker; only the confirmation is on the window's
  thread.
* A confirmed playlist whose folder can't be searched once Apply has repaired the file is left
  out with a note in History, and the rest is written (single and bulk Apply).
"""

from __future__ import annotations

import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.ui.test_v0864_playlist_checks_ui import _checked, _Library

from beatneat.application import playlist_catch_up
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.ui import playlist_check_controller as check_module
from beatneat.ui.main_window import MainWindow
from beatneat.ui.playlist_check_controller import CATCH_UP_KEY
from beatneat.ui.track_menu_controller import SAFE_MODE_REASON

OLD = "#EXTM3U\n../Artist/Album/Old Song.mp3\n"
NEW = "#EXTM3U\n../Artist/Album/New Song.mp3\n"


@pytest.fixture(autouse=True)
def _fresh_indexes() -> Any:
    forget_playlist_indexes()
    yield
    forget_playlist_indexes()


def _listed(qtbot: Any, tmp_path: Path) -> tuple[_Library, MainWindow, Path]:
    library = _Library(tmp_path)
    window = library.window(qtbot)
    _checked(qtbot, window)
    library.move()
    late = library.lists / "Late.m3u8"
    late.write_text(OLD, encoding="utf-8")
    _checked(qtbot, window)
    assert window.banners.area.banner(CATCH_UP_KEY) is not None
    return library, window, late


def _settled(qtbot: Any, window: MainWindow) -> None:
    controller = window.playlist_check_controller
    qtbot.waitUntil(lambda: not controller.catch_up_busy(), timeout=30_000)


def test_safe_mode_refuses_the_catch_up_before_it_reads_anything(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library, window, late = _listed(qtbot, tmp_path)
    read: list[object] = []
    monkeypatch.setattr(
        playlist_catch_up, "preview_catch_up", lambda *args, **kwargs: read.append(args)
    )
    window.set_safe_mode(True)

    assert not window.playlist_check_controller.preview_catch_up()

    assert read == []
    assert SAFE_MODE_REASON in window.status_label.text()
    assert late.read_text(encoding="utf-8") == OLD
    assert window.banners.area.banner(CATCH_UP_KEY) is not None


def test_the_write_guard_is_asked_again_right_before_the_confirmed_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library, window, late = _listed(qtbot, tmp_path)
    written: list[object] = []
    real_apply = playlist_catch_up.apply_catch_up

    def apply(*args: Any, **kwargs: Any) -> Any:
        written.append(args)
        return real_apply(*args, **kwargs)

    monkeypatch.setattr(playlist_catch_up, "apply_catch_up", apply)

    def confirm_then_safe_mode(_parent: Any, _spec: Any, **_options: object) -> bool:
        # Safe Mode came on while the confirmation was open.
        window.set_safe_mode(True)
        return True

    monkeypatch.setattr(check_module, "confirm_write", confirm_then_safe_mode)
    assert window.playlist_check_controller.preview_catch_up()
    _settled(qtbot, window)

    assert written == []
    assert late.read_text(encoding="utf-8") == OLD
    assert SAFE_MODE_REASON in window.status_label.text()


def test_a_window_that_may_not_write_refuses_the_catch_up(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library, window, late = _listed(qtbot, tmp_path)
    monkeypatch.setattr(type(window), "database_writer_state", property(lambda _w: "read_only"))
    assert not window.playlist_check_controller.preview_catch_up()
    assert late.read_text(encoding="utf-8") == OLD


def test_the_catch_up_reads_and_writes_on_a_worker(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _library, window, late = _listed(qtbot, tmp_path)
    threads: dict[str, bool] = {}
    real_preview = playlist_catch_up.preview_catch_up
    real_apply = playlist_catch_up.apply_catch_up

    def preview(*args: Any, **kwargs: Any) -> Any:
        threads["preview"] = threading.current_thread() is threading.main_thread()
        return real_preview(*args, **kwargs)

    def apply(*args: Any, **kwargs: Any) -> Any:
        threads["apply"] = threading.current_thread() is threading.main_thread()
        return real_apply(*args, **kwargs)

    def confirm(_parent: Any, _spec: Any, **_options: object) -> bool:
        threads["confirm"] = threading.current_thread() is threading.main_thread()
        return True

    monkeypatch.setattr(playlist_catch_up, "preview_catch_up", preview)
    monkeypatch.setattr(playlist_catch_up, "apply_catch_up", apply)
    monkeypatch.setattr(check_module, "confirm_write", confirm)
    controller = window.playlist_check_controller

    assert controller.preview_catch_up()
    # A second click while it runs starts nothing.
    assert not controller.preview_catch_up()
    _settled(qtbot, window)

    assert threads == {"preview": False, "confirm": True, "apply": False}
    assert late.read_text(encoding="utf-8") == NEW
    # The list is read again off the window's thread, then the notice goes.
    qtbot.waitUntil(lambda: window.banners.area.banner(CATCH_UP_KEY) is None, timeout=30_000)


# -- Apply after repairs ---------------------------------------------------------------------------


@pytest.mark.parametrize("bulk", [False, True], ids=["single", "bulk"])
def test_apply_goes_on_when_a_confirmed_playlists_folder_goes_away_after_the_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, qtbot: Any, bulk: bool
) -> None:
    from tests.ui.test_uat_workflow import _select_and_approve
    from tests.ui.test_v0863_bulk_apply_hardening_ui import _idle, _window
    from tests.unit.automation.test_v0861_repair_on_apply import (
        _second_track,
        _seeded,
        _truncate_seeded,
    )
    from tests.unit.automation.test_v0864_playlist_folder_problems import _save_root

    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService
    from beatneat.ui import review_apply_controller

    settings = {
        "path_update_mode": "standardized",
        "naming_template": "{artist} - {title}.mp3",
        "playlist_files_follow_changes": True,
    }
    if bulk:
        seed, service = _seeded(tmp_path, "desktop-repair-folder", **settings)
    else:
        seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-desktop-repair-folder")
        service = AutomationService.open(seed.app_paths)
        service.update_settings({"backup_directory": str(seed.backup_directory), **settings})
    folder = tmp_path / "Playlist root"
    folder.mkdir()
    playlist = folder / "Road Trip.m3u8"
    playlist.write_text(seed.source_path.as_posix() + "\n", encoding="utf-8")
    local = seed.source_path.with_name("Ready.m3u8")
    local.write_text(seed.source_path.name + "\n", encoding="utf-8")
    with closing(service):
        _save_root(service, folder)
        second = _second_track(service, seed, "Second.mp3", "Second Title")[0] if bulk else None
        _truncate_seeded(service, seed)

    bind_name = "bind_bulk_playlist_updates" if bulk else "bind_review_playlist_updates"
    real = getattr(review_apply_controller, bind_name)
    calls: list[Any] = []
    moved = tmp_path / "Moved playlist root"

    def bind(*args: Any, **kwargs: Any) -> Any:
        if len(calls) == 1:
            folder.rename(moved)  # after the confirmation, while the file is repaired
        result = real(*args, **kwargs)
        calls.append(result)
        return result

    monkeypatch.setattr(review_apply_controller, bind_name, bind)
    monkeypatch.setattr(
        review_apply_controller, "confirm_write", lambda _parent, _spec, **_options: True
    )
    window = _window(qtbot, seed, **settings)
    controller = window.review_apply_controller
    if bulk:
        assert second is not None
        controller.start_bulk_apply((seed.source_path, second), scope="selected")
    else:
        _select_and_approve(window)
        controller.apply_selected_file_changes()
    _idle(qtbot, window)

    assert len(calls) == 2
    assert "Road Trip.m3u8" in str(calls[0][0])
    assert any(problem.kind == "folder" and problem.path == folder for problem in calls[1][-1])
    assert not seed.source_path.exists()
    assert local.read_text(encoding="utf-8") != seed.source_path.name + "\n"
    assert (moved / playlist.name).read_text(encoding="utf-8") == (
        seed.source_path.as_posix() + "\n"
    )
    events = WorkflowActivityEventStore(window._session_factory).list_recent(limit=40)
    assert any(
        event.event_type == "COMPLETED" and "Road Trip.m3u8 wasn't changed" in event.message
        for event in events
    )
