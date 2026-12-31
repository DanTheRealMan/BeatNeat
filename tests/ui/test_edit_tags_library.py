"""Library routes form setup and the exact receipt back to the existing controls."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tests.ui.test_t1090_library import library as library

from beatneat.ui import tag_editor_dialog


def test_ctrl_a_selects_every_song_before_edit(qtbot, tmp_path):
    from PySide6.QtCore import Qt
    from tests.ui.test_v0834a_library_selection import _paged_window

    window = _paged_window(qtbot, tmp_path, count=30, page=10)
    qtbot.keyClick(
        window.library_page.inventory_table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier
    )
    qtbot.waitUntil(lambda: not window._inventory_select_all_pending)
    assert window.library_actions_controller.inventory_selection_count() == 30
    assert window.inventory_model.rowCount() == 10


def test_no_recovery_folder_offers_the_exact_setting(library, monkeypatch):
    library._user_settings = library._user_settings.model_copy(
        update={"tag_editor_enabled": True, "backup_directory": None}
    )
    editor = Mock()
    opened = []
    monkeypatch.setattr(tag_editor_dialog, "TagEditorDialog", editor)
    monkeypatch.setattr(library, "_open_documented_setting", lambda *args: opened.append(args))
    library.library_page.open_tag_editor()
    problem, caption, cure = editor.call_args.kwargs["setup"]
    assert "recovery folder" in problem and "recovery folder" in caption
    cure()
    assert opened == [("safety", "backupDirectoryEdit")]


def test_completion_undo_only_targets_this_tag_edit(qtbot, library, monkeypatch):
    from beatneat.application import activity_feed

    messages = []
    undone = []
    monkeypatch.setattr(
        library.shell, "announce", lambda title, **kwargs: messages.append((title, kwargs))
    )
    monkeypatch.setattr(library.activity_controller, "undo", undone.append)
    monkeypatch.setattr(library.activity_controller, "can_undo", lambda entry: True)

    def row(key):
        return SimpleNamespace(
            operation_ids=(key,), undo_operation_id=key, undo_operation="library.tags.undo"
        )

    later, original = row("newer"), row("original")
    monkeypatch.setattr(
        activity_feed, "read_activity", lambda *a, **kw: SimpleNamespace(entries=[later, original])
    )
    library.library_page.tag_edit_finished({"operation_id": "original", "written": 3})
    title, options = messages[0]
    assert title == "Changed 3 songs"
    options["undo"]()
    qtbot.waitUntil(lambda: bool(undone))
    assert undone == [original]
    assert "Checking this edit" not in library.status_label.text()


def test_names_recognize_a_space_after_the_number(qtbot):
    dialog = tag_editor_dialog.TagEditorDialog(((1, Path("01 Über.flac")),), Mock)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.more.click()
    dialog.names_button.click()
    assert dialog.name_patterns.arguments() == {
        "file_pattern": "{tracknumber} {title}",
        "folder_pattern": None,
    }


def test_read_once_and_compare_native_values(qtbot, tmp_path):
    from threading import Event

    from mutagen.id3 import COMM, ID3, TIT2, TPE1

    from beatneat.ui.tag_form import read_selection

    tracks = []
    records = {}
    for key in (1, 2):
        path = tmp_path / f"{key}.mp3"
        tags = ID3()
        tags.add(TIT2(encoding=3, text=[str(key)]))
        tags.add(TPE1(encoding=3, text=["Alte Häuser"]))
        tags.add(COMM(encoding=3, lang="eng", desc="", text=["Schön"]))
        tags.save(path)
        tracks.append((key, path))
        stat = path.stat()
        records[key] = SimpleNamespace(
            path=path, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns
        )
    values = read_selection(tracks, lambda ids: records, lambda *a: None, Event())
    assert values["artist"] == ("Alte Häuser",) and values["title"] is None
    assert values["comment"] == ("Schön",) and values["genre"] == ()
