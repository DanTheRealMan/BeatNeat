"""Settings > Tags and names: the ready-made patterns, the parts and the live example (0.9.2)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFormLayout, QLabel, QWidget

from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.naming import NAMING_PRESETS, NamingError, validate_naming_template
from beatneat.domain.naming_parts import NAMING_PARTS, PARTS_BY_NAME, insert_part
from beatneat.ui.documentation_business_logic import SETTINGS_BY_FIELD
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.path_naming_settings import PathNamingSettingsGroup
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.settings_subgroups import NoteBox
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme

YEAR_PATTERN = "{album_artist}/{album}< ({year})>/{disc_track} - {title}.mp3"


@pytest.fixture
def group(qtbot: Any) -> Iterator[PathNamingSettingsGroup]:
    page = QWidget()
    qtbot.addWidget(page)
    found = PathNamingSettingsGroup(UserSettings(), parent=page)
    found.add_rows(QFormLayout(page))
    page.resize(640, 900)
    page.show()
    yield found


def _choose(group: PathNamingSettingsGroup, preset: str) -> None:
    combo = group.naming_preset_setting
    combo.setCurrentIndex(combo.findData(preset))


def test_every_part_has_a_button_a_name_and_one_line(group: PathNamingSettingsGroup) -> None:
    picker = group.parts_picker
    assert set(picker.buttons) == {part.name for part in NAMING_PARTS}
    for part in NAMING_PARTS:
        button = picker.buttons[part.name]
        text = picker.findChild(QLabel, f"namingPartText_{part.name}")
        assert button.accessibleName() == f"Add {part.label} to the path template"
        assert button.accessibleDescription() == text.text() == part.explanation
        assert len(part.explanation) < 100 and "{" not in part.explanation
        assert button.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_the_example_shows_the_year_and_the_song_without_one(
    group: PathNamingSettingsGroup,
) -> None:
    _choose(group, "album-year-disc-track-title")
    assert group.naming_pattern_preview.text().split("\n") == [
        r"Reorganize from library root → Example Album Artist\Example Album (1969)"
        r"\01-01 - Example Song.mp3",
        r"Without a year → Example Album Artist\Example Album\01-01 - Example Song.mp3",
    ]
    _choose(group, "artist-title")
    assert group.naming_pattern_preview.text() == (
        "Keep current folder → Example Artist - Example Song.mp3"
    )


def test_a_wrong_pattern_has_no_example_and_a_plain_message(
    group: PathNamingSettingsGroup,
) -> None:
    _choose(group, "custom")
    for pattern, words in (
        ("{album}/{year}/{title}.mp3", "{year} can be missing."),
        ("{album}/{composer}.mp3", "BeatNeat has no part named {composer}."),
        ("{album/{title}.mp3", "A { or } is missing its other half."),
        ("{album!r}/{title}.mp3", "Write the part as {album}"),
        ("{album} ({year})/{title}.mp3", "Put it between < and >"),
        ("C:/{title}.mp3", "Leave out the drive"),
        ("{album}/<{track}/>{title}.mp3", "belongs in the file name"),
        ("", "Type a pattern"),
    ):
        group.naming_template_setting.setText(pattern)
        assert group.naming_pattern_preview.text().startswith("No example")
        with pytest.raises(NamingError) as refused:
            validate_naming_template(pattern)
        assert words in str(refused.value)


def test_a_button_starts_an_own_pattern_from_a_ready_made_one(
    group: PathNamingSettingsGroup,
) -> None:
    assert group.naming_preset_setting.currentData() == "album-disc-track-title"
    group.parts_picker.buttons["year"].click()
    assert group.naming_preset_setting.currentData() == "custom"
    assert group.naming_template_setting.isEnabled()
    assert group.values()["naming_template"] == YEAR_PATTERN
    group.parts_picker.buttons["first_letter"].click()
    assert "(1969)" in group.naming_pattern_preview.text()


def test_a_button_adds_at_the_cursor(group: PathNamingSettingsGroup) -> None:
    _choose(group, "custom")
    editor = group.naming_template_setting
    editor.setText("{album_artist}/{album}/{title}.mp3")
    editor.setCursorPosition(len("{album_artist}/{album}/{title}"))
    group.parts_picker.buttons["artist"].click()
    assert editor.text() == "{album_artist}/{album}/{title} - {artist}.mp3"
    assert editor.text()[: editor.cursorPosition()].endswith("{artist}")


def test_keep_current_path_still_says_so(group: PathNamingSettingsGroup) -> None:
    _choose(group, "keep_current")
    assert "will be kept" in group.naming_pattern_preview.text()


@pytest.mark.parametrize("part", NAMING_PARTS, ids=lambda part: part.name)
@pytest.mark.parametrize(
    "template",
    (
        *(preset.template for preset in NAMING_PRESETS),
        "{album}/{title}",
        "{title}.mp3",
        "Music/{title}.mp3",
    ),
)
def test_a_part_added_anywhere_leaves_a_pattern_that_works(template: str, part: Any) -> None:
    for cursor in range(len(template) + 1):
        changed, position = insert_part(template, cursor, part)
        assert part.field in changed[:position]
        if not template.endswith(".mp3"):
            continue
        try:
            validate_naming_template(changed)
        except NamingError as error:  # pragma: no cover - the message names the pattern
            pytest.fail(f"{cursor}: {changed}: {error}")


def test_the_year_goes_behind_the_album_without_a_cursor() -> None:
    year = PARTS_BY_NAME["year"]
    template = "{album_artist}/{album}/{disc_track} - {title}.mp3"
    assert insert_part(template, 0, year)[0] == YEAR_PATTERN
    assert insert_part(template, len(template), year)[0] == YEAR_PATTERN
    assert insert_part("<{genre} >{title}.mp3", 8, year)[0] == "<{genre} ({year}) >{title}.mp3"


def test_setup_says_in_one_sentence_that_songs_are_renamed_and_moved(qtbot: Any) -> None:
    from beatneat.ui.first_run import FirstRunCallbacks, FirstRunDialog, FirstRunEnvironment

    def note(**settings: Any) -> str:
        environment = FirstRunEnvironment.from_settings(
            UserSettings(**settings), roots=(), fpcalc=(True, "")
        )
        dialog = FirstRunDialog(
            environment,
            cast(
                FirstRunCallbacks, SimpleNamespace(assistant=SimpleNamespace(look=None, test=None))
            ),
        )
        qtbot.addWidget(dialog)
        label = dialog.findChild(QLabel, "firstRunNamesNote")
        return "" if label is None else label.text()

    assert note() == (
        "Songs you approve and apply are also renamed and moved into artist and album folders: "
        "every preview shows it, and you can change it in Settings > Tags and names."
    )
    assert "your own pattern" in note(naming_template="{first_letter}/{title}.mp3")
    assert "renamed: every preview" in note(naming_template="{artist} - {title}.mp3")
    assert note(path_update_mode="keep_current") == ""
    assert note(naming_template="{broken") == ""


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    monkeypatch.setattr(TaskRunner, "start", lambda *_args, **_kwargs: False)
    found = MainWindow(
        create_session_factory(create_database(tmp_path / "names.sqlite3")),
        defer_startup_work=True,
    )
    qtbot.addWidget(found)
    return found


def test_an_opened_setting_is_named_as_its_row_is(window: MainWindow) -> None:
    workspace = window.settings_workspace
    for field, name in (
        ("naming_template", "Path template"),
        ("path_update_mode", "Advanced mode"),
        ("include_disc_when_single", "Single-disc numbering"),
        ("library_container_folders", SETTINGS_BY_FIELD["library_container_folders"].topic),
    ):
        workspace.open_field(field)
        assert workspace.search_status.text().endswith(f"→ {name}")


def _contrast(first: str, second: str) -> float:
    def light(colour: str) -> float:
        parts = (int(colour[at : at + 2], 16) / 255 for at in (1, 3, 5))
        red, green, blue = (
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in parts
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    lighter, darker = sorted((light(first), light(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_the_write_policy_is_easy_to_read_in_every_theme(window: MainWindow, qtbot: Any) -> None:
    """It says that an album keeps its folder and how to give it its year."""

    application = QApplication.instance()
    assert isinstance(application, QApplication)
    before = application.styleSheet()
    workspace = window.settings_workspace
    window.show()
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    workspace.open_field("naming_template")
    note = workspace.findChild(QLabel, "namingWritePolicyNote")
    assert note is not None and "keeps it" in note.text() and "choose Rename" in note.text()
    box = note.parentWidget()
    assert isinstance(box, NoteBox)
    try:
        for theme in ("midnight", "light", "midnight"):
            application.setStyleSheet(stylesheet_for_theme(theme))
            qtbot.wait(20)
            tokens = THEME_TOKENS[theme]
            assert f"color:{tokens['text']};" in box.bullets.text(), theme
            assert _contrast(tokens["text"], tokens["surface"]) >= 7
            image = box.grab().toImage()
            shown = {
                image.pixelColor(x, y).name()
                for x in range(image.width())
                for y in range(image.height())
            }
            assert max(_contrast(ink, tokens["surface"]) for ink in shown) >= 7, theme
    finally:
        application.setStyleSheet(before)
