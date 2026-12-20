"""Red probe of the 0.8.67 review: a close that is refused after a waiting preview was let go."""

from __future__ import annotations

import threading
from typing import Any

import pytest
from tests.ui import test_track_menu_server as _menu
from tests.ui.lazy_pages import build_page

from beatneat.ui.navigation_map import Workspace
from beatneat.ui.server_full_auto import ServerFullAuto

full_auto_signals = _menu.full_auto_signals
media_refreshes = _menu.media_refreshes
playlist_models = _menu.playlist_models
selected_fingerprints = _menu.selected_fingerprints
verified_menu_window = _menu.verified_menu_window
pytestmark = pytest.mark.allow_loopback


def test_a_refused_close_keeps_no_song_locked_by_full_auto(
    qtbot: Any, verified_menu_window: Any, playlist_models: Any, monkeypatch: Any
) -> None:
    """Full Auto waits for the server's preview; a duplicate removal runs; the owner closes the
    window, which stays open. The preview is gone, so its songs must be free again."""

    window = verified_menu_window
    build_page(window, Workspace.DUPLICATES)
    _plex, path = playlist_models[0]
    entered, release, done = threading.Event(), threading.Event(), threading.Event()

    def preview(_server: Any, _paths: Any) -> dict[str, Any]:
        entered.set()
        assert release.wait(30)
        return {"preview": {}, "confirmation_id": "late-synthetic-confirmation"}

    monkeypatch.setattr(ServerFullAuto, "preview_full_auto", preview)
    monkeypatch.setattr(window, "_show_notice_box", lambda *_a, **_k: None)
    controller = window.full_auto_controller
    monkeypatch.setattr(controller, "_server_scope_selected", lambda _paths: True)
    monkeypatch.setattr(controller, "full_auto_setup_blocker", lambda: None)
    monkeypatch.setattr(
        "beatneat.ui.full_auto_controller.confirm_write", lambda *_args, **_options: True
    )
    controller._start_full_auto((path,))
    thread = controller.job.thread
    assert thread is not None, window.status_label.text()
    thread.finished.connect(done.set)
    try:
        qtbot.waitUntil(entered.is_set, timeout=15_000)
        monkeypatch.setattr(window.duplicates_controller, "write_running", lambda: True)
        assert not window.close()
    finally:
        release.set()
    qtbot.waitUntil(done.is_set, timeout=10_000)
    qtbot.wait(500)
    monkeypatch.setattr(window.duplicates_controller, "write_running", lambda: False)
    window.library_processing_controller.update_background_queue_status()
    shown = window.library_page.background_queue_status.text()
    print("Library says:", shown, "| job:", controller.job.state)
    assert controller._full_auto_paths == frozenset(), shown
