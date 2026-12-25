"""Exercise real desktop questions with synthetic previews and no server connections."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QLabel, QWidget
from pytestqt.qtbot import QtBot

from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import jriver_settings, library_delete_controller, plex_sync_controller
from beatneat.ui.plex_sync_confirm import sync_confirmation
from beatneat.ui.plex_sync_rows import sync_review


def test_jriver_waiting_preview_cannot_include_kodi() -> None:
    row = Mock()
    row._runner.start.side_effect = lambda phase, work: work(None)
    service = row._ready.return_value
    jriver_settings.JRiverControls._start_preview(row)
    service.preview_media_servers_waiting.assert_called_once_with(server="jriver")


def test_remove_discloses_plex_folder_rescan(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = Mock()
    controller.job.preview_abandoned = controller.job.cancel_requested = False
    controller._using_server = False
    controller._library_delete_phase = "preview"
    controller._library_delete_result = {"file_count": 1}
    controller._library_delete_error = None
    controller._library_delete_paths = (Path("Example/song.mp3"),)
    ask = Mock(return_value=False)
    monkeypatch.setattr(library_delete_controller, "confirm_write", ask)
    library_delete_controller.LibraryDeleteController._on_library_delete_thread_finished(controller)
    spec = ask.call_args.args[1]
    assert spec.kind == "remove"
    assert "Plex" in spec.summary and "rescan" in spec.summary and "enabled" in spec.summary
    assert "full" in spec.summary


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_check_now_warns_about_plex_updates(language: str) -> None:
    controller = Mock()
    controller._nightly_retries = ()
    controller._window._user_settings.plex_nightly_followup = False
    with using_catalog(load_catalog(language)):
        plex_sync_controller.PlexSyncController._show_automatic_problem(
            controller, "still looking", 2, catalog_pending=2
        )
    (action,) = controller._window.banners.problem.call_args.kwargs["actions"]
    assert action.name == "plexCheckNowButton"
    assert "Plex" in action.tooltip
    assert {"en": "update", "de": "aktualis", "fr": "met à jour", "es": "actualiz"}[
        language
    ] in action.tooltip.lower()


@pytest.mark.parametrize("mode", [None, True, False])
@pytest.mark.parametrize("scan", [False, True])
@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_sync_discloses_album_merges_only_when_enabled(
    mode: bool | None, scan: bool, language: str
) -> None:
    scope: dict[str, object] = {"target_directories": ["Album"] if scan else []}
    if mode is not None:
        scope["merge_album_splits"] = mode
    with using_catalog(load_catalog(language)):
        text = sync_confirmation(sync_review({"preview": scope})).reversibility
    assert ("Various Artists" in text) == (mode is not False)
    if language == "en" and mode is not False:
        assert "merge" in text and "split" in text and "empty" in text


def test_paused_jriver_send_explains_an_existing_shared_confirmation(qtbot: QtBot) -> None:
    parent = QWidget()
    qtbot.addWidget(parent)
    for status in ("paused", "ready"):
        dialog = jriver_settings._LinesDialog(parent, {"status": status})
        text = " ".join(label.text() for label in dialog.findChildren(QLabel))
        assert ("Kodi" in text) == (status == "paused")
