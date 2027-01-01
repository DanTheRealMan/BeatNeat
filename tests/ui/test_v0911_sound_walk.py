"""0.9.11: what a walk through the Sound workshop found."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel
from tests.ui.measuring_pages import settle
from tests.ui.sound_pages import (  # noqa: F401
    FakeRoom,
    FakeSound,
    RealSound,
    check_songs,
    journal,
    open_shop,
    real_sound,
    rest,
    show_steps,
    steps_page,
    workshop,
)
from tests.ui.test_sound_listening import FakePlayer

from beatneat.application.format_conversion_transactions import INTERRUPTED
from beatneat.application.sound_check import SONG_GONE, cannot_read
from beatneat.automation import sound_operations
from beatneat.config import UserSettings
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    plan_saved_audio,
)
from beatneat.domain.sound_chain import (
    NO_RECOVERY,
    SaveStep,
    SoundChain,
    SoundPlace,
    StepKind,
)
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import measuring_page as pages
from beatneat.ui import sound_calls as calls
from beatneat.ui.sound_editors import SaveEditor
from beatneat.ui.sound_samples_panel import SoundSamplesPanel
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_words import goals, said_by_service, sentence
from beatneat.ui.tool_steps import PAGE_REVIEW

pytestmark = pytest.mark.usefixtures("journal")
_SONG = Path(r"M:\Music\Paper Moons\01 Lantern Song.flac")


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10)):
        monkeypatch.setattr(pages, name, value)


def test_from_tools_the_one_song_that_library_marks_is_no_choice(qtbot: Any) -> None:
    shop = workshop(qtbot, FakeSound())
    open_shop(qtbot, shop, (_SONG,), marked=True)
    for key in ("phone", "even"):
        shop.head.goal_cards[key].click()
        rest(qtbot, shop)
        assert shop.page.tracks.value == "library"
        shop.show_goals()
    # The older names in the list of tools do the same.
    open_shop(qtbot, shop, (_SONG,), marked=True, step=StepKind.SAVE)
    assert shop.page.tracks.value == "library"
    # Several songs are a choice, and so is one song whose menu opened the workshop.
    open_shop(qtbot, shop, (_SONG, _SONG.with_suffix(".mp3")), marked=True, step=StepKind.SAVE)
    assert shop.page.tracks.value == "paths"
    open_shop(qtbot, shop, (_SONG,), step=StepKind.SAVE)
    assert shop.page.tracks.value == "paths"


def test_the_songs_stay_chosen_from_goal_to_goal(qtbot: Any) -> None:
    shop = workshop(qtbot, FakeSound())
    open_shop(qtbot, shop, step=StepKind.LOUDNESS)
    shop.page.tracks.folder.setText(r"M:\Music\Paper Moons")
    shop.page.tracks.choose("folder")
    rest(qtbot, shop)
    shop.show_goals()
    shop.head.goal_cards["phone"].click()
    rest(qtbot, shop)
    assert shop.page.tracks.scope() == {"folder": r"M:\Music\Paper Moons"}


def test_the_quality_field_shows_the_quality_that_is_written(qtbot: Any) -> None:
    editor = SaveEditor()
    qtbot.addWidget(editor)
    for goal in goals():
        save = goal.chain.find(SaveStep)
        if save is None:
            continue
        editor.show_step(save)
        made = save.options().mp3_preset
        assert editor.step == save
        if save.target.value == "mp3":
            shown = (editor.quality.currentData() or {}).get("mp3_preset")
            assert shown == (made or Mp3Preset.V2)
            assert editor.quality.currentText() in sentence(goal.chain, None).plain


def _checked(qtbot: Any, service: FakeSound, panel: Any = None) -> SoundSteps:
    page = steps_page(qtbot, service, confirm=lambda _parent, _spec: True)
    if panel is not None:
        page.set_listening(panel)
    page.resize(1240, 900)
    page.show()
    page.open_selection((_SONG,), UserSettings())
    page.show_chain(goals()[1].chain.placed(SoundPlace.MIRROR_TREE, r"E:\Car"), None, "")
    check_songs(qtbot, page, service)
    return page


def test_a_song_that_stays_as_it_is_says_why_at_once(qtbot: Any, tmp_path: Path) -> None:
    panel = SoundSamplesPanel(FakePlayer(), FakeRoom(tmp_path))  # type: ignore[arg-type]
    page = _checked(qtbot, FakeSound(), panel)
    page.table.selectRow(0)
    assert panel.isVisible() and panel.make_button.isVisible()
    # Until there is a sample, the button that makes it is the only one of the player.
    assert not panel.listening.play_button.isVisible() and not panel.listening.choice.isVisible()
    page.group_chips.set_value("held")
    settle(qtbot, page)
    page.table.selectRow(0)
    assert not panel.isVisible() and page.why_pane.isVisible()
    page.group_chips.set_value("write")
    settle(qtbot, page)
    page.table.selectRow(0)
    assert panel.isVisible()


def test_the_keyboard_goes_from_making_a_sample_to_playing_it(qtbot: Any, tmp_path: Path) -> None:
    panel = SoundSamplesPanel(FakePlayer(), FakeRoom(tmp_path))  # type: ignore[arg-type]
    page = _checked(qtbot, FakeSound(), panel)
    page.table.selectRow(0)
    panel.make_button.setFocus()
    panel.make_button.click()
    qtbot.waitUntil(lambda: panel.listening.play_button.isVisible(), timeout=10_000)
    assert page.window().focusWidget() is panel.listening.play_button
    assert panel.listening.choice.isVisible() and not panel.make_button.isVisible()


def test_the_review_step_uses_the_words_of_the_list(qtbot: Any) -> None:
    service = FakeSound()
    page = _checked(qtbot, service)
    said = page.steps.fact(PAGE_REVIEW)
    assert said == "3 found · 1 held back · 1 could not be read"
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page._applied)
    # Saved songs were found too.
    assert page.steps.fact(PAGE_REVIEW) == said


def test_one_recipe_is_as_wide_as_a_goal(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service, names=["For the kitchen"])
    open_shop(qtbot, shop)
    shop.head.goal_cards["car"].click()
    rest(qtbot, shop)
    shop._recipe_wanted("save")
    rest(qtbot, shop, lambda: bool(shop.head.recipe_cards))
    shop.show_goals()
    qtbot.waitUntil(lambda: all(card.isVisible() for card in shop.head.recipe_cards.values()))
    (recipe,), goal = shop.head.recipe_cards.values(), shop.head.goal_cards["car"]
    assert goal.width() * 0.8 <= recipe.width() < shop.head.width() / 2


def test_songs_of_a_stopped_write_stay_chosen(qtbot: Any) -> None:
    page = _checked(qtbot, FakeSound())
    first, second, third = sorted(page.model.ticked)
    page.write_run = {
        "status": "cancelled",
        "result": {
            "items": [
                {"scope": first, "path": first, "state": "FAILED", "message": INTERRUPTED},
                {"scope": second, "path": second, "state": "FAILED", "message": "It changed."},
            ]
        },
    }
    page._write_ended()
    settle(qtbot, page)
    assert page.model.ticked == {first, third}
    said = page.outcome.message_label.text()
    assert "It changed." in said and INTERRUPTED not in said


def test_a_check_leads_to_the_setting_it_waits_for(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_sound.song("01 Lantern.wav")
    kept = real_sound.service._settings()
    settings = [kept.model_copy(update={"backup_directory": None})]
    monkeypatch.setattr(real_sound.service, "_settings", lambda: settings[0])
    page, _asked = show_steps(qtbot, real_sound, SoundChain(steps=(SaveStep(),)))
    line, wanted = page.summary, []
    page.settings_requested.connect(wanted.append)
    assert NO_RECOVERY in line.note_label.text() and not line.check_button.isEnabled()
    line.settings_button.click()
    assert wanted == ["backup_directory"]
    # Back from Settings the page looks again by itself.
    settings[0] = kept
    page.hide()
    page.show()
    settle(qtbot, page, line.check_button.isEnabled)
    assert not line.settings_button.isVisible()


@pytest.mark.skipif(os.name != "nt", reason="Drive letters")
def test_a_drive_that_is_not_there_is_said_before_the_check(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sound_operations, "free_bytes", lambda _folder: None)
    drive = next(f"{letter}:\\" for letter in "QRSTUVWX" if not Path(f"{letter}:\\").exists())
    real_sound.song("01 Lantern.wav")
    chain = SoundChain(steps=(SaveStep(),)).placed(SoundPlace.MIRROR_TREE, f"{drive}Phone")
    page, _asked = show_steps(qtbot, real_sound, chain)
    assert f"BeatNeat can't reach {drive}" in page.summary.note_label.text()
    assert not page.summary.check_button.isEnabled()


def test_a_song_left_out_at_apply_says_why(qtbot: Any, tmp_path: Path) -> None:
    service = FakeSound()
    service.left_out = {item["path"]: "The drive is off." for item in service.songs}
    panel = SoundSamplesPanel(FakePlayer(), FakeRoom(tmp_path))  # type: ignore[arg-type]
    page = _checked(qtbot, service, panel)
    page.table.selectRow(0)
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.outcome.isVisible())
    said = page.outcome.message_label.text()
    assert "No file changed. " in said and "left out. The first one: The drive is off." in said
    assert "The drive is off." in [label.text() for label in page.why_pane.findChildren(QLabel)]
    assert not panel.isVisible()


def test_the_service_and_the_page_have_the_same_words(monkeypatch: pytest.MonkeyPatch) -> None:
    """The page finds a sentence of the service by its English words. When one of the two changes
    alone, the sentence would be English in every language."""

    monkeypatch.setattr(Path, "exists", lambda _path: False)
    drive = sound_operations._out_of_reach(Path("Q:/Phone").absolute())
    with pytest.raises(ConversionPlanningError) as many:
        plan_saved_audio(
            ConversionSourceAudio(48_000, 6, 16, True), ConversionOptions(ConversionTarget.MP3)
        )
    for said in (drive, str(many.value), cannot_read(FileNotFoundError()), SONG_GONE):
        assert said and said_by_service(said) == said
        with using_catalog(load_catalog("pseudo")):
            assert said_by_service(said) != said
            assert calls.read_review({"left_out": {"a": said}}).left_out["a"] != said
    assert said_by_service("Anything else.") == "Anything else."
