"""The Library's tag actions open the same dialogs for the same songs from either menu."""

import pytest
from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from tests.ui.test_t1090_library import library as library
from tests.ui.test_v08xr_track_menus import _open

from beatneat.ui import review_messages as words
from beatneat.ui.local_lyrics_dialog import LocalLyricsDialog
from beatneat.ui.release_fill_dialog import ReleaseFillDialog
from beatneat.ui.track_context_menu import menu_action


def _click(menu, action):
    menu.popup(QPoint(10, 10))
    try:
        point = menu.actionGeometry(action).center()
        assert menu.actionAt(point) is action
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=point)
    finally:
        menu.close()


@pytest.mark.parametrize(
    ("local", "disc", "sorts", "artists"),
    [
        (False, False, False, False),
        (True, True, True, False),
        (False, True, False, False),
        (True, False, True, False),
        (False, False, False, True),
        (True, True, True, True),
    ],
)
def test_library_tag_menus_open_the_same_dialog_with_the_same_songs(
    library, monkeypatch, local, disc, sorts, artists
):
    view = library.library_workspace
    table = view.inventory_table
    monkeypatch.setattr(library.writer_lease_controller, "probe_tool_server", lambda: None)
    library._user_settings = library._user_settings.model_copy(
        update={
            "local_lyrics_enabled": local,
            "fill_missing_disc_titles": disc,
            "fill_missing_sort_names": sorts,
            "fill_missing_song_artists": artists,
        }
    )
    opened = []

    def lyrics(dialog):
        opened.append(
            (
                "local_lyrics",
                (dialog._track["inventory_id"], dialog._song),
                dialog.from_song.isEnabled(),
                dialog._intro == words.LOCAL_LYRICS_OFF(),
            )
        )

    def fill(dialog):
        intro = dialog.intro.text()
        opened.append(
            (
                "release_fill",
                dialog._track_source(),
                dialog.scope.currentData(),
                dialog.preview.isEnabled(),
                intro == words.FILL_OFF(),
                words.FIELD_WRITTEN_DISC_TITLE() in intro.splitlines()[-1],
                words.FIELD_ARTIST_SORT() in intro.splitlines()[-1],
                words.FIELD_SONG_ARTISTS() in intro.splitlines()[-1],
            )
        )

    # Construct the actual dialogs but skip the lyrics history read and modal wait.
    monkeypatch.setattr(LocalLyricsDialog, "_start", lambda dialog, *_: dialog._buttons())
    monkeypatch.setattr(LocalLyricsDialog, "exec", lyrics)
    monkeypatch.setattr(ReleaseFillDialog, "exec", fill)
    enabled = disc or sorts or artists
    fill_state = (enabled, not enabled, disc, sorts, artists)
    flags = QItemSelectionModel.SelectionFlag
    for rows in ((1,), (0, 2), ()):
        table.clearSelection()
        for row in rows:
            table.selectionModel().select(table.model().index(row, 0), flags.Select | flags.Rows)
        records = [library.inventory_model.record_at(row) for row in rows]
        selected = tuple((record.id, record.path) for record in records)
        menu, spec = _open(library, "library")
        assert spec.count == len(rows)
        view.selection_actions._fill_menu()
        for key, button in (
            ("local_lyrics", view.local_lyrics_button),
            ("release_fill", view.release_fill_button),
        ):
            action = menu_action(menu, key)
            assert action is not None and action.isVisible(), key
            assert [item.source for item in spec.shown_items() if item.key == key] == [button]
            more = view.selection_actions.more_menu.findChild(
                QAction, button.objectName() + "MenuAction"
            )
            assert more is not None and more.isVisible()
            assert action.text() == more.text() == button.text()
            assert action.property("changes") == "files"
            assert more.isEnabled() and button.isEnabled()
            opened.clear()
            if not rows or (key == "local_lyrics" and len(rows) != 1):
                reason = words.LIBRARY_MENU_SOME() if not rows else words.LIBRARY_MENU_ONE()
                assert not action.isEnabled()
                assert action.toolTip() == action.statusTip() == reason
                action.trigger()
                assert opened == []
                more.trigger()
                if key == "release_fill":
                    assert opened == [(key, (), "whole_library", *fill_state)]
                else:
                    assert opened == []
                    assert library.status_label.text() == words.LOCAL_LYRICS_PICK()
                continue
            assert action.isEnabled()
            assert action.toolTip() == more.toolTip() == button.toolTip()
            _click(menu, action)
            more.trigger()
            button.click()
            expected = (
                (key, selected[0], local, not local)
                if key == "local_lyrics"
                else (key, selected, "tracks", *fill_state)
            )
            assert opened == [expected] * 3


def test_library_tag_menu_follows_hidden_buttons_and_write_blockers(library, monkeypatch):
    monkeypatch.setattr(library.writer_lease_controller, "probe_tool_server", lambda: None)
    view = library.library_workspace
    buttons = {"local_lyrics": view.local_lyrics_button, "release_fill": view.release_fill_button}
    for button in buttons.values():
        button.setDisabled(True)
        button.setToolTip("Wait for the current scan.")
    menu, _ = _open(library, "library")
    view.selection_actions._fill_menu()
    for key, button in buttons.items():
        action = menu_action(menu, key)
        more = view.selection_actions.more_menu.findChild(
            QAction, button.objectName() + "MenuAction"
        )
        assert not action.isEnabled() and not more.isEnabled()
        assert action.toolTip() == more.toolTip() == button.toolTip()
        button.setEnabled(True)
    reason = "Another write is still running."
    monkeypatch.setattr(library.track_menu_controller, "server_change_blocker", lambda _: reason)
    menu, _ = _open(library, "library")
    for key, button in buttons.items():
        action = menu_action(menu, key)
        assert action is not None and not action.isEnabled()
        assert action.toolTip() == action.statusTip() == reason
        button.hide()
    menu, _ = _open(library, "library")
    view.selection_actions._fill_menu()
    for key, button in buttons.items():
        assert menu_action(menu, key) is None
        more = view.selection_actions.more_menu
        assert more.findChild(QAction, button.objectName() + "MenuAction") is None
