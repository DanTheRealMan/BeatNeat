"""0.9.11: the Sound workshop as a whole: one head, several pages, recipes and the older names."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication
from tests.ui.measuring_pages import settle, walk
from tests.ui.sound_pages import (  # noqa: F401
    CHECK,
    FOLDER,
    WRITE,
    FakeSound,
    RealSound,
    check_songs,
    journal,
    open_shop,
    real_sound,
    rest,
    workshop,
)

from beatneat.config import UserSettings
from beatneat.db.models import AppSettingModel
from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode
from beatneat.domain.sound_chain import (
    CutStep,
    LoudnessStep,
    SaveStep,
    SoundChain,
    SoundPage,
    SoundPlace,
    StepKind,
    to_document,
)
from beatneat.ui import measuring_page as pages
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.sound_workshop import SoundLeveling, SoundWorkshop
from beatneat.ui.theme import stylesheet_for_theme

pytestmark = pytest.mark.usefixtures("journal")


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("_POLL_MS", 10), ("_RETRY_MS", 10)):
        monkeypatch.setattr(pages, name, value)


def _start(qtbot: Any, shop: SoundWorkshop, goal: str) -> None:
    shop.head.goal_cards[goal].click()
    rest(qtbot, shop)


def _choose_library(qtbot: Any, shop: SoundWorkshop) -> None:
    shop.page.tracks.choose("library")
    rest(qtbot, shop)


def _to_folder(qtbot: Any, shop: SoundWorkshop, folder: str) -> None:
    shop.steps.place_settings.folder.setText(folder)
    shop.steps.place_settings._chosen()
    rest(qtbot, shop)


# Opening and the pages --------------------------------------------------------------------------


def test_it_opens_with_the_goals_and_nothing_else(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    page = shop.page
    assert isinstance(page, SoundSteps) and shop.head.shows_goals
    assert not page.splitter.isVisible() and not page.steps.isVisible()
    assert not page.bar.isVisible()
    assert not service.runs, "a check starts at a click only"
    _start(qtbot, shop, "car")
    assert page.splitter.isVisible() and page.steps.isVisible() and page.bar.isVisible()


def test_the_page_follows_the_steps_and_the_songs_go_along(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop, [Path(rf"{FOLDER}\01 Lantern Song.flac")], selection_count=1)
    _start(qtbot, shop, "even")
    assert isinstance(shop.page, SoundLeveling) and shop.at is SoundPage.LEVELING
    assert shop.page.scope.isAncestorOf(shop.head)
    assert shop.page.tracks.value == "paths"
    shop.page.tracks.album.setText("Paper Moons")
    shop.page.tracks.choose("album")
    rest(qtbot, shop)
    assert "the album Paper Moons" in shop.head.sentence_label.accessibleName()

    shop.head.add_step(StepKind.TONE)
    rest(qtbot, shop)
    page = shop.page
    assert isinstance(page, SoundSteps) and page.scope.isAncestorOf(shop.head)
    assert page.tracks.value == "album" and page.tracks.album.text() == "Paper Moons"
    assert page.header.title_label.text() == "Sound workshop"
    # The tags were for the songs themselves, and that stays the place.
    assert shop.chain.place is SoundPlace.REPLACE
    assert "in place of the originals" in shop.head.sentence_label.accessibleName()

    shop.head.remove_step(StepKind.TONE)
    rest(qtbot, shop)
    assert isinstance(shop.page, SoundLeveling)
    assert shop.page.header.title_label.text() == "Sound workshop"
    assert shop.shown[-1] is shop.page  # type: ignore[attr-defined]


def test_a_choice_of_the_leveling_page_is_one_of_the_step(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "even")
    page = shop.page
    assert isinstance(page, SoundLeveling)
    page.choices.method_buttons["reencode"].click()
    page.choices.mode.set_value("album")
    page.choices.target.setCurrentIndex(page.choices.target.findData(-23))
    page.missing_box.setChecked(False)
    rest(qtbot, shop)
    step = shop.chain.find(LoudnessStep)
    assert step is not None and step.method is LevelingMethod.REENCODE
    assert step.mode is LevelingMode.ALBUM and step.target_lufs == -23 and not step.missing_only
    assert "make all albums equally loud" in shop.head.sentence_label.accessibleName()

    # Another step beside it, and back again: nothing of the choices is lost.
    shop.head.add_step(StepKind.SAVE)
    rest(qtbot, shop)
    assert isinstance(shop.page, SoundSteps) and shop.chain.find(LoudnessStep) == step
    shop.head.remove_step(StepKind.SAVE)
    rest(qtbot, shop)
    assert page.choices.method == "reencode" and page.choices.mode.value() == "album"
    assert page.choices.target_lufs == -23 and not page.missing_box.isChecked()


def test_another_place_on_the_leveling_page_makes_new_files(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "even")
    place = shop._places[SoundPage.LEVELING]
    assert place.isVisibleTo(shop.page)
    place.place.setCurrentIndex(place.place.findData(SoundPlace.MIRROR_TREE.value))
    rest(qtbot, shop)
    assert isinstance(shop.page, SoundSteps) and shop.chain.place is SoundPlace.MIRROR_TREE
    assert shop.steps.place_settings.value()[0] is SoundPlace.MIRROR_TREE


def test_a_page_that_is_not_there_yet_is_said_and_never_guessed(qtbot: Any) -> None:
    """Without the page of a single step, the songs page takes the chain. The service says that
    another tool does it, and Check stays off."""

    service = FakeSound()
    service.page = "trim"
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "silence")
    _choose_library(qtbot, shop)
    assert isinstance(shop.page, SoundSteps) and shop.chain.kinds == (StepKind.CUT,)
    assert not shop.page.summary.check_button.isEnabled()
    assert "Audio leveling or Trim does this." in shop.page.summary.note_label.text()


@pytest.mark.parametrize(
    ("step", "place", "page"),
    [
        (StepKind.SAVE, SoundPlace.BESIDE, SoundPage.STEPS),
        (StepKind.LOUDNESS, SoundPlace.REPLACE, SoundPage.LEVELING),
        (StepKind.CUT, SoundPlace.REPLACE, SoundPage.STEPS),
    ],
    ids=["format conversion", "audio leveling", "trim"],
)
def test_the_three_older_names_open_with_their_step(
    qtbot: Any, step: StepKind, place: SoundPlace, page: SoundPage
) -> None:
    shop = workshop(qtbot, FakeSound())
    open_shop(qtbot, shop, step=step)
    assert not shop.head.shows_goals and shop.chain.kinds == (step,)
    assert shop.head.cards[step].isChecked() and shop.chain.place is place and shop.at is page
    # A second visit under the same name keeps what the person changed.
    if step is StepKind.SAVE:
        shop.steps.step_settings.editors[step].format.setCurrentIndex(4)  # type: ignore[attr-defined]
        changed = shop.chain
        open_shop(qtbot, shop, step=step)
        assert shop.chain == changed


def test_audio_leveling_opens_with_the_saved_method(qtbot: Any) -> None:
    settings = UserSettings(
        audio_leveling_method="mp3",
        audio_leveling_mode="both",
        audio_leveling_physical_both="tags_only",
        audio_leveling_target_lufs=-14,
    )
    shop = workshop(qtbot, FakeSound())
    shop.open_selection((), settings, step=StepKind.LOUDNESS)
    rest(qtbot, shop)
    step = shop.chain.find(LoudnessStep)
    assert step is not None and step.method is LevelingMethod.MP3 and step.target_lufs == -14
    # A gain can't be both here while only tags hold both.
    assert step.mode is LevelingMode.ALBUM
    assert isinstance(shop.page, SoundLeveling) and shop.page.choices.method == "mp3"


# While it works ---------------------------------------------------------------------------------


def test_the_steps_keep_still_while_the_page_works(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "format")
    _choose_library(qtbot, shop)
    page = shop.steps
    page.summary.check_button.click()
    settle(qtbot, page, lambda: page.stage == "measuring")
    assert not shop.head.cards[StepKind.SAVE].isEnabled()
    before = shop.chain
    shop.show_goals()
    shop.start(shop.head.goal_cards["car"].goal)
    other = [Path(rf"{FOLDER}\02 Tidewater.flac")]
    shop.open_selection(other, UserSettings(), step=StepKind.CUT)
    assert shop.chain == before and not shop.head.shows_goals
    assert page.tracks.value == "library"
    service.finish()
    settle(qtbot, page, lambda: page.stage == "review")
    qtbot.waitUntil(lambda: shop.head.cards[StepKind.SAVE].isEnabled())


def test_a_step_that_is_opened_in_the_review_shows_its_settings(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "dj")
    _choose_library(qtbot, shop)
    _to_folder(qtbot, shop, r"E:\Sets")
    check_songs(qtbot, shop.steps, service)
    assert not shop.steps.settings_card.isVisible()
    shop.head.cards[StepKind.LOUDNESS].click()
    rest(qtbot, shop)
    assert shop.steps.settings_card.isVisible()
    assert shop.steps.step_settings.title.text() == "Same loudness"
    assert shop.steps.bar.apply_button.isEnabled(), "looking changes nothing"


def test_another_goal_starts_over_but_keeps_an_undo(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "format")
    _choose_library(qtbot, shop)
    check_songs(qtbot, shop.steps, service)
    shop.show_goals()
    rest(qtbot, shop)
    assert not shop.steps.splitter.isVisible()
    _start(qtbot, shop, "phone")
    assert not shop.steps.has_readings
    _to_folder(qtbot, shop, r"E:\Phone")
    check_songs(qtbot, shop.steps, service)
    shop.steps.bar.apply_button.click()
    settle(qtbot, shop.steps, lambda: bool(service.called(WRITE)) and shop.steps.stage == "review")
    shop.show_goals()
    _start(qtbot, shop, "format")
    assert shop.steps.bar.undo_button.isVisible(), "what can be undone here stays in reach"
    assert not shop.steps.bar.apply_button.isEnabled()


# Recipes ------------------------------------------------------------------------------------------


def test_a_recipe_is_saved_used_changed_and_deleted(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
    tmp_path: Path,
) -> None:
    real_sound.song("01 Lantern.wav")
    shop = workshop(qtbot, real_sound, names=["Road trip", "road TRIP"])
    open_shop(qtbot, shop)

    def saved() -> list[dict[str, Any]]:
        return real_sound.service.invoke("library.sound.recipes", {})["recipes"]

    def check() -> dict[str, Any]:
        before = len(real_sound.called(CHECK))
        shop.steps.summary.check_button.click()
        settle(
            qtbot,
            shop.steps,
            lambda: len(real_sound.called(CHECK)) > before and shop.steps.has_readings,
        )
        return real_sound.called(CHECK)[-1]["request"]

    assert not shop.head.recipes_title.isVisible()
    _start(qtbot, shop, "car")
    shop.page.tracks.folder.setText(str(real_sound.folder))
    shop.page.tracks.choose("folder")
    car = str(tmp_path / "Car")
    _to_folder(qtbot, shop, car)
    shop.head.recipe_wanted.emit("save")
    rest(qtbot, shop)
    assert "Saved as “Road trip”." in shop.page.outcome.message_label.text()
    recipe = saved()[0]
    from beatneat.ui.sound_workshop import portable_recipe

    assert "folder" not in recipe["chain"]
    assert recipe["chain"] == to_document(portable_recipe(shop.chain))

    # The same name again is said, never written over by surprise.
    shop.head.recipe_wanted.emit("save")
    rest(qtbot, shop)
    assert "There is a recipe “road TRIP” already." in shop.page.outcome.message_label.text()
    assert len(saved()) == 1

    assert check()["recipe_id"] == recipe["id"]
    shop.head.remove_step(StepKind.CUT)
    rest(qtbot, shop)
    shop.steps.change_button.setChecked(True)
    assert "recipe_id" not in check(), "these are other steps than the recipe's"

    shop.head.recipe_wanted.emit("update")
    rest(qtbot, shop)
    assert (saved()[0]["chain"], saved()[0]["version"]) == (
        to_document(portable_recipe(shop.chain)),
        2,
    )
    shop.show_goals()
    card = shop.head.recipe_cards[f"recipe:{recipe['id']}"]
    assert card.goal.name == "Road trip" and "Cut silence" not in card.goal.note
    card.click()
    rest(qtbot, shop)
    assert shop.chain.folder == car and shop.head.goal is not None
    shop.head.recipe_wanted.emit("delete")
    rest(qtbot, shop)
    assert shop.questions[-1].title == "Delete the recipe “Road trip”? Songs made with it stay."  # type: ignore[attr-defined]
    assert not saved() and not shop.head.recipe_cards
    assert shop.chain.steps, "the steps stay on the page"


def test_a_recipe_that_can_not_be_read_can_only_be_deleted(
    qtbot: Any,
    real_sound: RealSound,  # noqa: F811
) -> None:
    saved = real_sound.service.invoke(
        "library.sound.recipes.save",
        {"recipe": {"name": "From tomorrow", "chain": to_document(SoundChain(steps=(CutStep(),)))}},
    )["recipe"]
    with real_sound.service.session_factory.begin() as session:
        key = next(
            row.key for row in session.query(AppSettingModel) if row.key.endswith(saved["id"])
        )
        session.get(AppSettingModel, key).value = '{"name": "From tomorrow", "chain": {"steps": 7}}'
    shop = workshop(qtbot, real_sound)
    open_shop(qtbot, shop)
    card = shop.head.recipe_cards[f"recipe:{saved['id']}"]
    assert "can't be read" in card.goal.note and card.mark.isHidden()
    card.click()
    rest(qtbot, shop)
    assert real_sound.service.invoke("library.sound.recipes", {})["recipes"] == []
    assert shop.head.shows_goals


def test_recipes_that_can_not_be_read_are_said(qtbot: Any) -> None:
    service = FakeSound()

    def broken(_asked: Any) -> Any:
        raise ValueError("The database is busy.")

    service.answers["library.sound.recipes"] = broken
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    assert shop.head.recipes_problem.isVisible()
    said = shop.head.recipes_problem.text()
    assert "Your recipes could not be read: The database is busy." in said
    assert shop.head.goal_cards["car"].isEnabled()


def test_a_window_that_only_reads_asks_before_it_saves_a_recipe(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service, names=["Road trip"])
    open_shop(qtbot, shop)
    _start(qtbot, shop, "format")
    shop.page.write_blocker = lambda action, _again: f"Can't {action}."
    shop.head.recipe_wanted.emit("save")
    rest(qtbot, shop)
    assert not service.recipes
    assert "Can't change the recipes." in shop.page.outcome.message_label.text()


# The frame ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [800, 1240])
@pytest.mark.parametrize("size", ["medium", "large"])
def test_nothing_makes_the_page_wider_than_its_window(qtbot: Any, width: int, size: str) -> None:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    before = app.styleSheet()
    app.setStyleSheet(stylesheet_for_theme("light", size))
    try:
        service = FakeSound()
        shop = workshop(qtbot, service)
        open_shop(qtbot, shop)
        window = shop.window  # type: ignore[attr-defined]
        window.resize(width, 800)
        qtbot.wait(20)

        def fits() -> bool:
            bar = shop.page.page_scroll.horizontalScrollBar()
            return bar.maximum() == 0 and window.width() == width

        assert fits(), "goals"
        shop.start(shop.head.goal_cards["car"].goal)
        _to_folder(
            qtbot, shop, r"E:\Music for the car" + r"\A folder with a long name of its own" * 5
        )
        _choose_library(qtbot, shop)
        qtbot.wait(20)
        assert fits(), "steps"
        check_songs(qtbot, shop.steps, service)
        qtbot.wait(20)
        assert fits(), "review"
    finally:
        app.setStyleSheet(before)


def test_everything_is_reached_by_keyboard(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    names = walk(qtbot, shop.page, "goals")
    assert names.count("soundGoal") == 8
    _start(qtbot, shop, "car")
    names = walk(qtbot, shop.page, "steps")
    assert names.count("soundStep") == 1, "the arrow keys go from step to step"
    shop.start(shop.head.goal_cards["even"].goal)
    rest(qtbot, shop)
    names = walk(qtbot, shop.page, "leveling")
    assert "soundPlaceKind" in names


def test_an_earlier_check_opens_from_the_goals(qtbot: Any) -> None:
    service = FakeSound()
    shop = workshop(qtbot, service)
    open_shop(qtbot, shop)
    _start(qtbot, shop, "format")
    _choose_library(qtbot, shop)
    shop.head.add_step(StepKind.CUT)
    rest(qtbot, shop)
    check_songs(qtbot, shop.steps, service)
    chain = shop.chain
    assert chain == SoundChain(steps=(CutStep(), SaveStep()))
    other = workshop(qtbot, service)
    open_shop(qtbot, other)
    other.head.latest_button.click()
    rest(qtbot, other, lambda: other.steps.has_readings)
    assert other.chain == chain and not other.head.shows_goals
    assert other.steps.splitter.isVisible() and other.steps.bar.apply_button.isEnabled()
    third = workshop(qtbot, service)
    open_shop(qtbot, third)
    third.open_run(service.last)
    rest(qtbot, third, lambda: third.steps.has_readings)
    assert third.chain == chain
