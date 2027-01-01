"""Deliver queued work during the pause after the window has accepted Close."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QDialog, QWidget

from beatneat.config import UserSettings
from beatneat.ui.artwork_apply_controller import ArtworkApplyController
from beatneat.ui.playlist_copy_dialog import PlaylistCopyDialog
from beatneat.ui.playlists_page import PlaylistsPage
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.plex_sync_controller import PlexSyncController
from beatneat.ui.settings_form import SettingsForm
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_workshop import SoundWorkshop


@pytest.mark.parametrize("closing", [True, False])
@pytest.mark.parametrize(
    "route",
    ["sound", "recipe", "arrange", "undo", "copy", "build"],
)
def test_delayed_worker_submission(qtbot: Any, route: str, closing: bool) -> None:
    window = QWidget()
    qtbot.addWidget(window)
    window._close_committed = closing
    # An export is a separate top-level window, still owned by the page.
    parent = QWidget(window)
    page = QDialog(parent) if route == "copy" else parent
    page._runner = Mock(busy=False)
    page._closed = False
    page._factory = page._service_factory = Mock()
    page._with_service = page._update = page._show = page.refresh = Mock()
    page._clock = page._cancel = page._can_cancel = page._closing = Mock()
    page._recipe_id = ""
    page._refresh_page = Mock()
    if route == "sound":
        SoundSteps._start(page, "write", Mock())
    elif route == "recipe":
        SoundWorkshop._start(page, "save", Mock())
    elif route == "copy":
        PlaylistCopyDialog._start(page, "write", Mock())
    elif route == "build":
        PlexPlaylistsDialog._start_apply(page, None, {})
    else:
        phase = "execute" if route == "arrange" else "settle"
        PlaylistsPage._start(page, phase, Mock(), writer=True)
    assert page._runner.start.call_count == int(not closing)


def test_safety_preferences_cannot_save_while_closing() -> None:
    settings = UserSettings()
    window = Mock(_close_committed=True, _safe_mode=False, _user_settings=settings)
    form = Mock(_window=window)
    assert not SettingsForm.persist_and_activate_settings(
        form, settings, previous_cache_ttl=None, status=""
    )
    assert SettingsForm.save_setting_changes(form, {"rehearse_tag_writes": True}) is None
    window._session_factory.assert_not_called()


def test_a_delayed_cover_question_stops_at_close() -> None:
    controller = Mock(_window=Mock(_close_committed=True, _safe_mode=False))
    ArtworkApplyController.begin_artwork_embed(controller)
    controller._window._has_active_job.assert_not_called()
    result = Mock(companion_images=(), cohort_inspections=())
    ArtworkApplyController._present_artwork_apply_confirmation(controller, result)
    controller._confirm_artwork_embedding.assert_not_called()
    assert not ArtworkApplyController._start_artwork_mutation(controller, Mock(), "")
    controller._artwork_mutation_busy.assert_not_called()


def test_a_pending_plex_sync_waits_when_closing() -> None:
    window = SimpleNamespace(
        _close_committed=True,
        _user_settings=UserSettings(),
        database_writer_state="ready",
        _safe_mode=False,
    )
    controller = Mock(
        _window=window, _checkpoint_closed=False, _stopped_sync=None, sync_job=Mock(thread=None)
    )
    controller._pending_automatic_plex_paths = ("song.mp3",)
    PlexSyncController.start_pending_automatic_plex_sync(controller)
    controller.automatic_sync_waits.assert_not_called()
    controller._automatic_timer.start.assert_not_called()
    assert controller._pending_automatic_plex_paths == ("song.mp3",)
