"""The offline switch never needs the online lookup or an open Tag editor."""

from beatneat.config import UserSettings
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.hard_track_settings import HardTrackSettingsGroup
from beatneat.ui.setting_details import SETTING_DETAILS


def test_local_switch_is_keyboard_operable_and_independent(qtbot):
    group = HardTrackSettingsGroup(UserSettings())
    key = "local_lyrics_enabled"
    box = group.field_widgets()[key]
    qtbot.addWidget(box)
    assert box.objectName() == SETTINGS_BY_FIELD[key].control
    assert box.accessibleName() and "lyrics" in box.text()
    assert box.isEnabled() and not box.isChecked()
    box.click()
    assert group.values()[key] is True
    assert group.values()["lyrics_lookup"] == "off"
    assert not group.values()["lyrics_write_lrc"]
    assert "offline" in SETTING_DETAILS[key].interactions
    group.set_values(UserSettings())
    assert not box.isChecked()


def test_local_lyrics_explanation_in_the_language_trial():
    from beatneat.messages import load_catalog, using_catalog
    from beatneat.ui.setting_details.render import details_html, details_markdown, details_plain

    key = "local_lyrics_enabled"
    reference = SETTINGS_BY_FIELD[key]
    details = SETTING_DETAILS[key]
    assert details.decides == (
        "Turn this on to save the lyrics in a song as an .lrc or .txt file, or to fill "
        "an empty lyrics tag from such a file."
    )
    for language, start in (("de", "Aktivieren Sie"), ("fr", "Activez"), ("es", "Activa")):
        with using_catalog(load_catalog(language)):
            for render in (details_html, details_plain):
                text = render(reference, details)
                assert start in text and ".lrc" in text and ".txt" in text
                assert details.decides not in text
            assert details.decides in details_markdown(reference, details)
