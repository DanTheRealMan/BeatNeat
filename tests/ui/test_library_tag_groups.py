"""Release dates stay exact in the editor."""

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QLineEdit

from beatneat.ui.tag_editor_dialog import TagEditorDialog
from beatneat.ui.tag_form import TagForm
from beatneat.ui.theme import stylesheet_for_theme


@pytest.fixture
def editor(qtbot):
    dialog = TagEditorDialog([(1, Path("song.mp3"))], lambda: None)
    qtbot.addWidget(dialog, before_close_func=lambda d: d.form.load({}))
    dialog.setStyleSheet(stylesheet_for_theme("light", "medium"))
    dialog.resize(650, 650)
    dialog.form.load({"title": ("Rain",), "date": ("2009",), "comment": ("<b>First</b>",)})
    dialog.show()
    return dialog


def test_editor_has_one_surface_and_an_explicit_read_only_comment(editor):
    assert editor.windowTitle() == "Edit tags"
    assert not editor.form.findChild(QLineEdit, "editTag_comment")
    comment = editor.form.comment
    assert comment.text() == "<b>First</b>"
    assert comment.textFormat() == Qt.TextFormat.PlainText
    labels = {label.text(): label for label in editor.findChildren(QLabel)}
    readonly = labels["Read only"]
    assert (
        readonly.x() > comment.x()
        and readonly.geometry().center().y() == comment.geometry().center().y()
    )
    hint = labels["Separate artists, genres or composers with a semicolon."]
    assert hint.geometry().center().y() == editor.more.geometry().center().y()
    image = editor.grab().toImage()
    corner = editor.form_scroll.mapTo(editor, editor.form_scroll.rect().topLeft())
    assert image.pixelColor(1, 1) == image.pixelColor(corner)
    assert any(
        label.text() == editor.windowTitle() and label.isVisible() for label in labels.values()
    )
    editor.form.load({"comment": None})
    assert comment.text() == "Different values"


def test_reset_only_uses_space_on_its_own_line(editor, qtbot):
    form = editor.form
    form.inputs["title"].setText("Mist")
    form.inputs["date"].setText("2009-03")
    qtbot.waitUntil(form.resets["title"].isVisible)
    form.layout().activate()
    right = form.resets["title"].geometry().right()
    for key in ("artist", "genre", "album", "album_artist", "composer"):
        assert form.inputs[key].geometry().right() == right
    assert form.date_hint.x() - form.resets["date"].geometry().right() >= 8
    assert form.resets["date"].x() - form.inputs["date"].geometry().right() >= 8


def test_tag_count_follows_resets_and_removals(editor):
    form = editor.form
    form.inputs["title"].clear()
    assert editor.change_count.text() == "1 tag changed"
    form.inputs["date"].setText("2009-03")
    assert editor.change_count.text() == "2 tags changed"
    form.resets["title"].click()
    assert editor.change_count.text() == "1 tag changed"
    form.resets["date"].click()
    assert not editor.change_count.isVisible()


def test_count_deduplicates_queued_actions_and_ignores_filename_mode(editor):
    editor.form.inputs["title"].setText("Mist")
    editor.more.click()
    editor.argument.setPlainText("Clouds")
    editor.add_action.click()
    assert editor.change_count.text() == "1 tag changed"
    editor.field.setCurrentIndex(editor.field.findData("artist"))
    editor.argument.setPlainText("West Wind")
    editor.add_action.click()
    assert editor.change_count.text() == "2 tags changed"
    editor.names_button.click()
    assert not editor.change_count.isVisible()


@pytest.mark.parametrize("date", ["2009", "2009-03", "2009-03-21"])
def test_release_date_passes_exact_input_and_only_changed_fields(qtbot, date):
    form = TagForm(2, None)
    qtbot.addWidget(form)
    form.load({"title": ("Pier",), "artist": None, "date": ("2007",)})
    form.show()
    edit = form.inputs["date"]
    assert edit.accessibleName() == "Release date"
    labels = [label.text() for label in form.findChildren(QLabel)]
    assert all(label in labels for label in ("Song", "Release", "Credits"))
    assert form.inputs["genre"].y() < form.inputs["album"].y()
    assert "2009, 2009-03 or 2009-03-21" in form.date_hint.text()
    assert "year" in form.date_hint.toolTip().lower()
    edit.setText("2009-02-29")
    assert not form.valid()
    edit.setText(date)
    assert form.valid()
    assert form.tag_actions() == [{"action": "set", "field": "date", "value": date}]
    form.resets["date"].click()
    assert not form.tag_actions()


def test_single_song_positions_share_one_line_without_overlapping_resets(qtbot):
    form = TagForm(1, None)
    qtbot.addWidget(form)
    form.resize(620, 580)
    form.show()
    track, disc = form.inputs["track_number"], form.inputs["disc_number"]
    assert track.y() == disc.y()
    for key in ("track_number", "track_total", "disc_number", "disc_total"):
        form.inputs[key].setText("2")
    qtbot.waitUntil(
        lambda: all(form.resets[k].isVisible() for k in ("track_number", "disc_number"))
    )
    for key in ("track_number", "track_total", "disc_number", "disc_total"):
        assert not form.inputs[key].geometry().intersects(form.resets[key].geometry())
