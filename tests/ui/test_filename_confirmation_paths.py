"""Filename confirmations compare paths under the music folder, including on Undo."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QPlainTextEdit, QPushButton

from beatneat.application.filename_rename import (
    FilenameRenameMember,
    FilenameRenamePlan,
    FilenameRenamePreview,
    FilenameRenameReceipt,
)
from beatneat.application.folder_rest_plan import FolderRest
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import filename_rename_controller as rename
from beatneat.ui.write_confirmation import StructuredWriteDialog, spec_from_legacy
from beatneat.ui.write_dialog import WriteDialogSpec


def _preview(monkeypatch, *, undo=False, count=3, conflicts=False, year=False, ask=False):
    root = Path("Library")
    folder = root / "The Alders" / "North Pier"
    album = folder.with_name("North Pier (2012 remaster)")
    names = ("First Light", "Quiet Hours", "Sailing Home from the Outer Islands at Dawn")
    if count != 3:
        names = tuple(f"Recording {i}" for i in range(count))
    members = tuple(
        FilenameRenameMember(
            Mock(path=folder / f"{i:02} {name}.mp3"),
            album / f"{i:02} {name}.mp3",
            root,
        )
        for i, name in enumerate(names, 1)
    )
    plan = FilenameRenamePlan("one", "{title}.mp3", False, Path("backup"), members)
    skipped = tuple(
        Mock(
            source_path=folder / ("Left out.mp3" if not i else f"Left out {i}.mp3"),
            reason="Name taken",
        )
        for i in range(int(conflicts))
    )
    unchanged = 2 if conflicts else 0
    preview = FilenameRenamePreview(
        plan,
        count + unchanged + len(skipped),
        unchanged,
        skipped,
        moving_along=(FolderRest(folder, album, ()),),
        album_years=(Mock(),) if year else (),
        numbered_names=((members[-1].source.path, album / "Taken.mp3", members[-1].target_path),)
        if ask
        else (),
    )
    controller = Mock(_asked_again=False, _moves_folder_rest="own")
    window = controller._window
    window.database_writer_state = "ready"
    window._safe_mode = False
    window._blocking_job_key.return_value = None
    window._user_settings.apply_changes_immediately = ask
    window._user_settings.tranche_filename_collisions = "ask" if ask else "report_duplicates"
    window.track_menu_controller.server_change_blocker.return_value = None
    window.writer_lease_controller.server_click.return_value = False
    monkeypatch.setattr(rename, "preview_moves", lambda *_: {})
    monkeypatch.setattr(rename, "year_note", lambda _: "Album year")
    monkeypatch.setattr(rename, "navidrome_reads_first", lambda *_: False)
    confirm = Mock(return_value=False)
    monkeypatch.setattr(rename, "confirm_write", confirm)
    if undo:
        service = Mock()
        service.return_value.preview_undo.return_value = FilenameRenameReceipt("one", plan, ())
        monkeypatch.setattr(rename, "FilenameRenameService", service)
        rename.FilenameRenameController._undo_filename_change(controller, "one")
    else:
        rename.FilenameRenameController._present_filename_preview(
            controller, rename.FilenameRenamePreflight(preview, Mock(allowed=True))
        )
    spec = confirm.call_args.args[1]
    return spec_from_legacy(spec) if isinstance(spec, WriteDialogSpec) else spec


@pytest.mark.parametrize("undo", [False, True])
def test_filename_columns_compare_relative_paths_and_separate_folder_notes(
    qtbot, monkeypatch, undo
):
    spec = _preview(monkeypatch, undo=undo)
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.resize(1040, 710)
    dialog.show()
    qtbot.wait(50)
    table = dialog.panel.table
    assert table.columnCount() == 2
    assert [table.horizontalHeaderItem(c).text() for c in range(2)] == ["Now", "After"]
    assert table.rowCount() == 3
    old = Path("The Alders/North Pier/01 First Light.mp3")
    new = Path("The Alders/North Pier (2012 remaster)/01 First Light.mp3")
    assert [table.item(0, c).text() for c in range(2)] == [
        str(p) for p in ((new, old) if undo else (old, new))
    ]
    if not undo:
        note = dialog.findChild(QLabel, "filenameChangeNotes")
        assert "removed once it is empty" in note.text()
        assert (
            note.mapTo(dialog, note.rect().topLeft()).y()
            > table.mapTo(dialog, table.rect().bottomLeft()).y()
        )
    title = dialog.panel.title_label
    assert title.width() >= title.fontMetrics().horizontalAdvance(title.text())
    dialog.resize(680, 710)
    qtbot.wait(50)
    assert table.horizontalScrollBar().maximum() == 0
    assert table.rowHeight(2) >= table.fontMetrics().height() * 2


def test_ask_shows_every_target_before_confirmation_even_when_immediate(monkeypatch):
    spec = _preview(monkeypatch, count=26, ask=True)
    assert len(spec.rows) == 26
    assert "Recording 25.mp3" in spec.plain_text()
    assert "Use the new names shown here?" in spec.plain_text()
    assert "first 24" not in spec.scope


def test_filename_summary_keeps_conflicts_even_when_the_sample_is_full(monkeypatch):
    spec = _preview(monkeypatch, count=256, conflicts=True)
    assert spec.scope.startswith(
        "256 files get a new name or folder. 2 already fit. 1 is left out because of a conflict."
    )
    assert "24" in spec.scope
    assert len(spec.rows) == 24
    assert "Left out.mp3" in spec.plain_text()
    assert "Name taken" in spec.plain_text()
    assert spec.summary == "Only names and folders change. Tags, sound and covers stay as they are."
    assert (
        _preview(monkeypatch, undo=True).summary
        == "The files get their earlier names and folders back."
    )


@pytest.mark.parametrize("language", ["en", "de", "es", "fr"])
def test_undo_confirmation_names_the_song_losing_its_copy(tmp_path, monkeypatch, language):
    from tests.naming_fixtures import named_library

    with named_library(tmp_path, naming_template="{album}/{title}.mp3") as library:
        first, last = library.album("Incoming/x", 2)
        for name in ("cover.jpg", "disc1.jpg", "disc2.jpg", "back.jpg"):
            first.with_name(name).write_bytes(name.encode())
        operation = library.rename([first])["operation_id"]
        later = library.rename([last])["operation_id"]
        controller = Mock()
        window = controller._window
        window.database_writer_state = "ready"
        window._safe_mode = False
        window._blocking_job_key.return_value = None
        window._session_factory = library.service.session_factory
        window.track_menu_controller.server_change_blocker.return_value = None
        window.writer_lease_controller.server_click.return_value = False
        confirm = Mock(return_value=False)
        monkeypatch.setattr(rename, "confirm_write", confirm)
        with using_catalog(load_catalog(language)):
            rename.FilenameRenameController._undo_filename_change(controller, operation)
        spec = spec_from_legacy(confirm.call_args.args[1])
        # The dialog shows the first four notes before the user asks for the full list.
        note = next(note for note in spec.filename_notes[:4] if "Song 2" in note)
        assert "Coastlines" in note and "cover.jpg" in note
        assert {"en": "without", "de": "ohne", "fr": "sans", "es": "sin"}[language] in note
        assert ("The picture is still in x." in note) == (language == "en")
        if language == "en":
            writer = Mock()
            result = library.service.undo_filename_rename(operation)
            writer.run_operation.return_value = result
            receipt = rename.FilenameRenameController._server_rename_receipt(
                controller, writer, "library.rename.undo", {"operation_id": operation}
            )
            assert receipt.operation_id == result["operation_id"] != operation
            assert receipt.folder_image_notes == (note,)
            for response, requested in (
                ({**result, "operation_id": operation}, operation),
                ({**result, "parent_operation_id": later}, operation),
                ({**result, "parent_operation_id": later}, later),
            ):
                writer.run_operation.return_value = response
                with pytest.raises(rename.FilenameRenameError):
                    rename.FilenameRenameController._server_rename_receipt(
                        controller, writer, "library.rename.undo", {"operation_id": requested}
                    )


@pytest.mark.parametrize(
    ("language", "back"),
    [
        ("en", "The picture goes back to x."),
        ("de", "Das Bild kommt zurück in x."),
        ("es", "La imagen vuelve a x."),
        ("fr", "L\u2019image retourne dans x."),
    ],
)
def test_undo_confirmation_names_the_song_losing_a_moved_cover(
    tmp_path, monkeypatch, language, back
):
    from tests.naming_fixtures import named_library

    with named_library(tmp_path, naming_template="{album}/{title}.mp3") as library:
        songs = library.album("Incoming/x", 2)
        songs[0].with_name("cover.jpg").write_bytes(b"cover")
        operation = library.rename(songs)["operation_id"]
        library.rename([library.song("Incoming/y/03 old.mp3", title="Song 3", track=3)])
        controller = Mock()
        window = controller._window
        window.database_writer_state = "ready"
        window._safe_mode = False
        window._blocking_job_key.return_value = None
        window._session_factory = library.service.session_factory
        window.track_menu_controller.server_change_blocker.return_value = None
        window.writer_lease_controller.server_click.return_value = False
        confirm = Mock(return_value=False)
        monkeypatch.setattr(rename, "confirm_write", confirm)
        with using_catalog(load_catalog(language)):
            rename.FilenameRenameController._undo_filename_change(controller, operation)
        spec = spec_from_legacy(confirm.call_args.args[1])
        note = next(note for note in spec.filename_notes[:4] if "Song 3" in note)
        assert "Coastlines" in note and "cover.jpg" in note and note.endswith(back)


def test_filename_changed_case_announced_and_large_preview_uses_window(qtbot, monkeypatch):
    from dataclasses import replace

    spec = _preview(monkeypatch, count=256)
    row = replace(spec.rows[0], before="the → Album.mp3", after="The → Album.mp3")
    dialog = StructuredWriteDialog(replace(spec, rows=(row, *spec.rows[1:])))
    qtbot.addWidget(dialog)
    dialog.resize(1040, 710)
    dialog.show()
    qtbot.wait(60)
    table = dialog.panel.table
    for col, letter in enumerate(["t", "T"]):
        item = table.item(0, col)
        assert item.data(Qt.ItemDataRole.UserRole)[1] == letter
        assert f"Changed part: {letter}" in item.data(Qt.ItemDataRole.AccessibleTextRole)
    initial = table.height()
    dialog.resize(1040, 850)
    qtbot.wait(60)
    assert table.height() > initial
    assert table.verticalScrollBar().maximum() > 0


def test_conflicts_and_folder_notes_come_before_other_explanations(monkeypatch):
    notes = _preview(monkeypatch, conflicts=True, year=True).filename_notes
    assert "Left out.mp3" in notes[0]
    assert "removed once it is empty" in notes[1]
    assert notes[2] == "Album year"


@pytest.mark.parametrize(
    ("language", "label", "caption", "close"),
    [
        ("de", "Alle 41 Hinweise anzeigen", "Hinweise zu Dateinamen", "Schließen"),
        ("fr", "Afficher les 41 notes", "Notes sur les noms de fichiers", "Fermer"),
        ("es", "Mostrar las 41 notas", "Notas sobre los nombres de archivo", "Cerrar"),
    ],
)
def test_full_note_list_controls_follow_the_draft(
    qtbot, monkeypatch, language, label, caption, close
):
    with using_catalog(load_catalog(language)):
        dialog = StructuredWriteDialog(_preview(monkeypatch, count=18, conflicts=40))
        qtbot.addWidget(dialog)
        button = dialog.findChild(QPushButton, "showFilenameNotes")
        assert button.text() == label
        button.click()
        view = dialog.findChild(QDialog, "allFilenameNotes")
        assert view.windowTitle() == caption
        assert view.findChild(QPushButton).text() == close
        view.reject()


def test_many_conflicts_keep_three_rows_and_open_in_a_separate_view(qtbot, monkeypatch):
    spec = _preview(monkeypatch, count=18, conflicts=40)
    dialog = StructuredWriteDialog(spec)
    qtbot.addWidget(dialog)
    dialog.resize(680, 710)
    dialog.show()
    qtbot.wait(60)
    assert "40 are left out" in spec.scope
    notes = dialog.findChild(QLabel, "filenameChangeNotes")
    assert len(notes.text().splitlines()) == 4
    assert "Left out 3.mp3" in notes.text() and "Left out 4.mp3" not in notes.text()
    table = dialog.panel.table
    assert table.viewport().height() >= sum(table.rowHeight(i) for i in range(3))
    assert table.viewport().visibleRegion().boundingRect().height() >= sum(
        table.rowHeight(i) for i in range(3)
    )
    button = dialog.findChild(QPushButton, "showFilenameNotes")
    assert button.text() == "Show all 41 notes"
    button.click()
    qtbot.wait(40)
    view = dialog.findChild(QDialog, "allFilenameNotes")
    body = view.findChild(QPlainTextEdit)
    assert body.isVisible() and body.isReadOnly() and body.verticalScrollBar().maximum() > 0
    assert "Left out 39.mp3" in body.toPlainText()
    assert "removed once it is empty" in body.toPlainText()
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert dialog.isVisible() and not view.isVisible()
