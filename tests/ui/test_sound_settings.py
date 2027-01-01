"""Settings > Audio and formats > Sound workshop, and the workshop's copies in Duplicates."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QFormLayout, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.duplicate_copies_settings import DuplicateCopiesSettingsGroup
from beatneat.ui.main_window import MainWindow
from beatneat.ui.settings_layout import LEGACY_FIELDS, setting_location
from beatneat.ui.sound_settings import ROWS, SoundSettingsGroup


def test_the_rows_show_and_give_back_the_settings(qtbot) -> None:
    group = SoundSettingsGroup(UserSettings())
    page = QWidget()
    qtbot.addWidget(page)
    group.add_rows(QFormLayout(page))
    assert group.values() == {
        "sound_lossy_source_bits": 16,
        "sound_new_songs": "no",
        "sound_new_songs_recipe": "",
        "sound_new_songs_folder": "",
    }
    chosen = {
        "sound_lossy_source_bits": 24,
        "sound_new_songs": "copies",
        "sound_new_songs_recipe": "a1",
        "sound_new_songs_folder": "D:\\Phone",
    }
    group.set_values(UserSettings.model_validate(chosen))
    assert group.values() == chosen
    assert set(group.field_widgets()) == set(ROWS)
    assert all(widget.accessibleName() for widget in group.field_widgets().values())


def test_recipe_and_folder_can_be_chosen_only_where_they_count(qtbot) -> None:
    group = SoundSettingsGroup(UserSettings())
    for widget in group.field_widgets().values():
        qtbot.addWidget(widget)
    counts = {}
    for choice in ("no", "copies", "library"):
        group.new_songs.setCurrentIndex(group.new_songs.findData(choice))
        counts[choice] = (group.recipe.isEnabled(), group.folder.isEnabled())
    assert counts == {"no": (False, False), "copies": (True, True), "library": (True, False)}
    assert not group.browse.isEnabled()


def test_the_saved_recipes_are_read_each_time_the_list_opens(qtbot) -> None:
    saved, told = [("a1", "For the car")], []
    group = SoundSettingsGroup(
        UserSettings(sound_new_songs="library", sound_new_songs_recipe="a1"), lambda: saved
    )
    for widget in group.field_widgets().values():
        qtbot.addWidget(widget)
    assert group.recipe.currentText() == "For the car"
    group.recipe.currentIndexChanged.connect(told.append)
    saved.insert(0, ("b2", "Records"))
    group.recipe.showPopup()
    group.recipe.hidePopup()
    names = [group.recipe.itemText(index) for index in range(group.recipe.count())]
    assert names == ["No recipe chosen", "Records", "For the car"]
    assert group.recipe.currentText() == "For the car" and told == []


def test_a_recipe_keeps_its_choice_when_the_list_changes(qtbot) -> None:
    group = SoundSettingsGroup(UserSettings(sound_new_songs="library", sound_new_songs_recipe="a1"))
    for widget in group.field_widgets().values():
        qtbot.addWidget(widget)
    assert group.recipe.currentText() == "The recipe chosen before"
    group.set_recipes([("b2", "Records"), ("a1", "For the car")])
    assert (group.recipe.currentText(), group.recipe.count()) == ("For the car", 3)
    group.set_recipes([("b2", "Records")])
    assert group.values()["sound_new_songs_recipe"] == "a1"


def test_duplicates_leaves_the_workshops_copies_alone_by_default(qtbot) -> None:
    group = DuplicateCopiesSettingsGroup(UserSettings())
    qtbot.addWidget(group.sound_workshop)
    assert group.values()["duplicate_copies_sound_workshop"] == "leave_alone"
    group.set_values(UserSettings(duplicate_copies_sound_workshop="like_any_other"))
    assert group.values()["duplicate_copies_sound_workshop"] == "like_any_other"


def test_the_choice_about_enhanced_songs_is_not_offered_yet() -> None:
    assert "sound_enhanced_may_replace" not in ROWS
    words = setting_location("sound_enhanced_may_replace", "Enhanced songs may replace")
    assert words == "Enhanced songs may replace (not in Settings yet)"


def test_saving_keeps_the_choices_that_have_no_row(qtbot, tmp_path: Path) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    hidden = {"mood_analysis_enabled": True, "sound_enhanced_may_replace": True}
    assert set(hidden) == LEGACY_FIELDS
    window._user_settings = window._user_settings.model_copy(update=hidden)
    bits = window.findChild(QComboBox, "soundLossySourceBitsComboBox")
    bits.setCurrentIndex(bits.findData(24))
    saved = window.settings_form.settings_from_controls()
    assert saved.sound_lossy_source_bits == 24
    assert {field: getattr(saved, field) for field in hidden} == hidden
