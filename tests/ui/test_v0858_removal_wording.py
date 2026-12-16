"""0.8.58: the Duplicates and Albums removal texts follow Where removed local files go.

Local removals go to the BeatNeat recovery folder by default (``local_removal_destination``);
the texts named the Windows Recycle Bin for every local file.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QWidget

from beatneat.ui.albums_controller import AlbumsController, AlbumsHost
from beatneat.ui.albums_view import AlbumsView
from beatneat.ui.duplicates_workspace import DuplicatesCallbacks, LookAlikesView
from beatneat.ui.removal_wording import (
    albums_removal_tooltip,
    duplicate_safety_text,
    local_removal_place,
    removal_places,
)


def _nothing(*_arguments: object) -> None:
    return None


def test_the_words_follow_the_setting() -> None:
    assert local_removal_place("managed_recovery") == "the BeatNeat recovery folder"
    assert local_removal_place("windows_recycle_bin") == "the Windows Recycle Bin"
    assert "Recycle Bin" not in removal_places("managed_recovery")
    assert removal_places("windows_recycle_bin") == (
        "to the Windows Recycle Bin, or to the BeatNeat recovery folder for network files"
    )
    assert "Recycle Bin" not in duplicate_safety_text("managed_recovery")
    assert "Recycle Bin" in duplicate_safety_text("windows_recycle_bin")
    assert "Recycle Bin" not in albums_removal_tooltip("managed_recovery")


def test_the_look_alikes_defaults_name_the_recovery_folder(qtbot: Any) -> None:
    callbacks = DuplicatesCallbacks(
        verify_exact=_nothing,
        auto_deduplicate=_nothing,
        auto_deduplicate_all=_nothing,
        refresh=_nothing,
        sort_groups=_nothing,
        play_selected=_nothing,
        recycle_selected=_nothing,
        undo_recycle=_nothing,
    )
    view = LookAlikesView(lambda: None, callbacks)  # type: ignore[arg-type,return-value]
    qtbot.addWidget(view)

    assert "Recycle Bin" not in view.duplicate_safety_label.text()
    assert "recovery folder" in view.duplicate_safety_label.text()
    assert view.recycle_duplicate_member_button.text() == "Move to the recovery folder…"
    assert "Recycle Bin" not in view.recycle_duplicate_member_button.toolTip()


def test_the_albums_remove_tooltip_follows_the_saved_setting(qtbot: Any) -> None:
    class Settings:
        local_removal_destination = "managed_recovery"

    settings = Settings()
    host_widget = QWidget()
    qtbot.addWidget(host_widget)
    view = AlbumsView(host_widget)
    controller = AlbumsController(
        view,
        AlbumsHost(session_factory=lambda: None, settings=lambda: settings),  # type: ignore[arg-type,return-value]
        host_widget,
    )
    try:
        assert "Recycle Bin" not in view.recycle_button.toolTip()
        assert "recovery folder" in view.recycle_button.toolTip()
        settings.local_removal_destination = "windows_recycle_bin"
        controller.settings_changed(settings)
        assert view.recycle_button.toolTip().startswith(
            "Move the selected albums' files to the Windows Recycle Bin"
        )
        # A disabled button keeps the current words below its reason.
        view.set_action_state("recycle", False, "Select an album first.")
        assert "Windows Recycle Bin" in view.recycle_button.toolTip()
    finally:
        controller.shutdown()
