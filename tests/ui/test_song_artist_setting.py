"""Store song artists independently of other release fields, with a translated switch."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.artist_naming_settings import ArtistNamingSettingsGroup


@pytest.mark.parametrize("language", ["en", "de", "fr", "es"])
def test_song_artist_setting_is_separate_and_keyboard_operable(qtbot, language):
    with using_catalog(load_catalog(language)):
        parent = QWidget()
        qtbot.addWidget(parent)
        form = QFormLayout(parent)
        editors = ArtistNamingSettingsGroup(UserSettings(fill_missing_sort_names=True))
        editors.add_rows(form)
        box = editors.controls["fill_missing_song_artists"]
        assert isinstance(box, QCheckBox)
        assert not box.isChecked()
        caption = form.labelForField(box).text()
        assert caption and (caption == "Save each song artist separately") == (language == "en")
        note = (
            "Navidrome, Kodi, Music Assistant and Emby read this list. Jellyfin reads it "
            "when its library option Prefer non-standard artists tag is on."
        )
        for server in ("Navidrome", "Kodi", "Music Assistant", "Emby", "Jellyfin"):
            assert server in box.text()
        assert box.text() and (box.text() == note) == (language == "en")
        assert caption in box.accessibleName()
        qtbot.keyClick(box, Qt.Key.Key_Space)
        assert editors.values()["fill_missing_song_artists"] is True
        assert editors.values()["fill_missing_sort_names"] is True
        editors.set_values(UserSettings())
        assert not box.isChecked()


def test_the_older_tag_choice_follows_the_list_and_warns_about_old_players(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    form = QFormLayout(parent)
    editors = ArtistNamingSettingsGroup(UserSettings(fill_missing_song_artists=True))
    editors.add_rows(form)
    box = editors.controls["song_artists_id3v24"]
    assert isinstance(box, QCheckBox) and not box.isChecked()
    rows = [
        form.itemAt(row, QFormLayout.ItemRole.FieldRole).widget() for row in range(form.rowCount())
    ]
    assert rows.index(box) == rows.index(editors.controls["fill_missing_song_artists"]) + 1
    assert form.labelForField(box).text() == "Change older MP3 tags for the list"
    assert "Change older MP3 tags for the list" in box.accessibleName()
    assert "old car stereos and older Windows versions" in box.text()
    qtbot.keyClick(box, Qt.Key.Key_Space)
    assert editors.values()["song_artists_id3v24"] is True
    editors.set_values(UserSettings())
    assert not box.isChecked()
