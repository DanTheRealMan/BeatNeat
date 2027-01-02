"""The exact old credit of each song matters even when a selection is mixed."""

from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import Mock

import pytest
from tests.unit.application.test_why_split import library, write_song

from beatneat.application.why_split import explain
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.ui.library_page import LibraryPage
from beatneat.ui.why_split import WhySplitDialog


def test_mixed_credits_are_checked_song_by_song(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    files = library(factory, tmp_path, [{}, {}, {}, {"owner": "Other"}, {"owner": "Second"}])
    result = explain(factory, "Glass Park")
    dialog = WhySplitDialog("Glass Park", lambda *args, **kwargs: result, True)
    qtbot.addWidget(dialog)
    qtbot.waitUntil(dialog.preview.isEnabled, timeout=8000)
    dialog.preview.click()
    assert dialog.selection
    page = Mock()
    page._window._session_factory = factory
    page._window.inventory_model.reloading = False
    page._filter_typing.isActive.return_value = False
    page._window._user_settings = UserSettings(tag_editor_enabled=True)
    page._window.track_menu_controller.server_change_blocker.return_value = None
    page._window.writer_lease_controller.server_click.return_value = False
    editor = Mock()
    monkeypatch.setattr("beatneat.ui.tag_editor_dialog.TagEditorDialog", editor)
    LibraryPage._edit_tags(page, *dialog.selection)
    editor.assert_called_once()
    read = editor.call_args.kwargs["read_form"]

    def rescan() -> None:
        with factory() as session:
            for key, path in enumerate(files, 1):
                row = session.get(InventoryRecordModel, key)
                assert row
                row.size_bytes = path.stat().st_size
                row.modified_time_ns = path.stat().st_mtime_ns
            session.commit()

    rescan()
    assert read(Mock(), Event())["album_artist"] is None
    # A second scan picked up another edit. The field is still mixed.
    write_song(files[-1], 5, owner="New credit")
    rescan()
    with pytest.raises(ValueError):
        read(Mock(), Event())
