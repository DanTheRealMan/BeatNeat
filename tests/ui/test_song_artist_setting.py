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
