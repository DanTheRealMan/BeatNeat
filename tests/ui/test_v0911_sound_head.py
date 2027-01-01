"""0.9.11: the top of the Sound workshop: goals, the sentence, the steps and their settings."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import (
    MARK_NAMES,
    STEP_NAMES,
    STEP_ORDER,
    TONES,
    CutStep,
    LimiterStep,
    LoudnessStep,
    SaveStep,
    SoundChain,
    SoundMark,
    SoundPlace,
    StepKind,
    ToneBand,
    ToneStep,
    sound_mark,
)
from beatneat.ui.sound_editors import PlaceSettings, StepSettings
from beatneat.ui.sound_head import SoundHead
from beatneat.ui.sound_words import (
    FIRST,
    MARK_WORDS,
    STEP_WORDS,
    chain_mark,
    goals,
    sentence,
    step_fact,
)
from beatneat.ui.tone_curve import ToneCurve, tone_gain_db
from beatneat.ui.window_text import BREAK_MARK

_LIBRARY = {"library": True}
_CUT, _LIMIT, _FLAC = CutStep(), LimiterStep(), SaveStep()


def _chain(*steps: Any, place: SoundPlace = SoundPlace.BESIDE, folder: str = "") -> SoundChain:
    return SoundChain(steps=steps, place=place).placed(place, folder or None)


@pytest.fixture
def head(qtbot: Any) -> SoundHead:
    made = SoundHead()
    qtbot.addWidget(made)
    made.resize(1100, 400)
    made.show()
    made.show_goals(goals())
    return made


def _with_keyboard(qtbot: Any, head: SoundHead) -> None:
    head.activateWindow()
    qtbot.waitUntil(head.isActiveWindow)


def _told(head: SoundHead) -> list[SoundChain]:
    chains: list[SoundChain] = []
    head.changed.connect(chains.append)
    return chains


# The words --------------------------------------------------------------------------------------


def test_the_page_calls_steps_and_marks_what_the_rest_of_beatneat_calls_them() -> None:
    assert {kind: words() for kind, words in STEP_WORDS.items()} == STEP_NAMES
    assert {mark: name() for mark, (name, _tip) in MARK_WORDS.items()} == MARK_NAMES
    assert set(FIRST) == set(STEP_ORDER)


@pytest.mark.parametrize(
    ("chain", "said"),
    [
        (_chain(), "Add the first step."),
        (
            _chain(_FLAC),
            "Take all songs in the Library and save FLAC copies beside the originals.",
        ),
        (
            _chain(_CUT, place=SoundPlace.REPLACE),
            "Take all songs in the Library and cut silence at the start and the end.",
        ),
        (
            _chain(LoudnessStep(), place=SoundPlace.REPLACE),
            "Take all songs in the Library and write tags that make players play them equally "
            "loud.",
        ),
        (
            _chain(
                LoudnessStep(method=LevelingMethod.REENCODE, mode=LevelingMode.ALBUM),
                place=SoundPlace.REPLACE,
            ),
            "Take all songs in the Library and make all albums equally loud.",
        ),
        (
            _chain(_CUT, _LIMIT, place=SoundPlace.REPLACE),
            "Take all songs in the Library, cut silence at the start and the end, keep the peaks "
            "below -1 dB and put the results in place of the originals.",
        ),
        (
            _chain(_CUT, _FLAC, place=SoundPlace.EXPORT_ONLY, folder=r"E:\Out"),
            "Take all songs in the Library, cut silence at the start and the end and export FLAC "
            r"copies to E:\Out.",
        ),
        (
            _chain(_FLAC, place=SoundPlace.REPLACE),
            "Take all songs in the Library and put FLAC files in place of the originals.",
        ),
    ],
)
def test_one_sentence_says_what_happens_and_where_it_goes(chain: SoundChain, said: str) -> None:
    assert sentence(chain, _LIBRARY).plain == said


@pytest.mark.parametrize(
    ("scope", "selected", "said"),
    [
        (None, 0, "the songs you choose"),
        ({"paths": ["a", "b"]}, 5, "the 5 songs selected in Library"),
        ({"paths": ["a"]}, 1, "the 1 song selected in Library"),
        ({"album": "Paper Moons"}, 0, "the album Paper Moons"),
        ({"folder": r"D:\Music\Mara Quill"}, 0, r"the songs in D:\Music\Mara Quill"),
    ],
)
def test_the_sentence_names_the_songs(scope: Any, selected: int, said: str) -> None:
    assert sentence(_chain(_FLAC), scope, selected=selected).plain.startswith(f"Take {said} and")


def test_a_name_with_markup_is_shown_as_it_is() -> None:
    said = sentence(_chain(_FLAC), {"album": "<b>Loud & Clear</b>"})
    # A path or a long name may wrap, so the text holds marks where it can.
    assert "&lt;b&gt;Loud &amp; Clear&lt;/b&gt;" in said.rich.replace(BREAK_MARK, "")
    assert "<b>Loud & Clear</b>" in said.plain


def test_a_missing_folder_is_said_as_missing() -> None:
    chain = _chain(_FLAC, place=SoundPlace.MIRROR_TREE)
    assert "a folder you choose" in sentence(chain, _LIBRARY).plain


# The goals --------------------------------------------------------------------------------------


def test_every_goal_says_what_it_does_to_the_sound(head: SoundHead) -> None:
    for goal in goals():
        card = head.goal_cards[goal.key]
        mark = chain_mark(goal.chain)
        assert card.mark.mark is mark
        assert card.mark.isHidden() is (mark is None)
        if mark is not None:
            assert mark is sound_mark(goal.chain)
            assert MARK_NAMES[mark] in card.accessibleDescription()
    assert not head.goal_cards["own"].goal.chain.steps


def test_the_goals_never_replace_a_song_by_one_that_sounds_different() -> None:
    for goal in goals(LoudnessStep(method=LevelingMethod.REENCODE)):
        if goal.chain.place is SoundPlace.REPLACE:
            assert chain_mark(goal.chain) is SoundMark.KEEPS, goal.key


def test_a_goal_is_chosen_by_mouse_or_enter(qtbot: Any, head: SoundHead) -> None:
    chosen: list[str] = []
    head.goal_chosen.connect(lambda goal: chosen.append(goal.key))
    _with_keyboard(qtbot, head)
    head.goal_cards["car"].click()
    head.goal_cards["phone"].setFocus()
    qtbot.keyClick(head.goal_cards["phone"], Qt.Key.Key_Return)
    assert chosen == ["car", "phone"]


# The steps --------------------------------------------------------------------------------------


def test_steps_stand_in_the_order_of_the_work_with_their_marks(head: SoundHead) -> None:
    told = _told(head)
    head.show_chain(_chain(_FLAC, _CUT))
    assert list(head.cards) == [StepKind.CUT, StepKind.SAVE]
    assert [card.mark.mark for card in head.cards.values()] == [SoundMark.KEEPS, SoundMark.KEEPS]
    assert head.mark.mark is SoundMark.KEEPS
    assert not told, "showing a chain is no choice of the person"
    head.add_step(StepKind.TONE)
    assert list(head.cards) == [StepKind.CUT, StepKind.TONE, StepKind.SAVE]
    assert head.mark.mark is SoundMark.CHANGES and head.open_step is StepKind.TONE
    assert told[-1].kinds == (StepKind.CUT, StepKind.TONE, StepKind.SAVE)
    card = head.cards[StepKind.TONE]
    assert card.isChecked() and "Changes the sound" in card.accessibleName()


def test_loudness_tags_keep_the_sound_and_a_gain_does_not(head: SoundHead) -> None:
    head.show_chain(_chain(LoudnessStep(), place=SoundPlace.REPLACE))
    assert head.cards[StepKind.LOUDNESS].mark.mark is SoundMark.KEEPS
    head.show_chain(_chain(LoudnessStep(), _FLAC))
    assert head.cards[StepKind.LOUDNESS].mark.mark is SoundMark.CHANGES


def test_a_step_is_taken_out_by_button_or_delete_and_the_next_one_opens(
    qtbot: Any, head: SoundHead
) -> None:
    _with_keyboard(qtbot, head)
    told = _told(head)
    head.show_chain(_chain(_CUT, _LIMIT, _FLAC))
    assert head.open_step is StepKind.CUT
    head.take_out_button.click()
    assert told[-1].kinds == (StepKind.LIMITER, StepKind.SAVE)
    assert head.open_step is StepKind.LIMITER
    head.cards[StepKind.LIMITER].setFocus()
    qtbot.keyClick(head.cards[StepKind.LIMITER], Qt.Key.Key_Delete)
    assert told[-1].kinds == (StepKind.SAVE,)
    assert head.cards[StepKind.SAVE].hasFocus(), "the keyboard goes on where it was"
    head.take_out_button.click()
    assert told[-1].kinds == () and not head.take_out_button.isVisible()
    assert head.sentence_label.accessibleName() == "Add the first step."
    assert head.mark.isHidden()


def test_the_arrow_keys_go_from_step_to_step(qtbot: Any, head: SoundHead) -> None:
    _with_keyboard(qtbot, head)
    opened: list[StepKind] = []
    head.opened.connect(opened.append)
    head.show_chain(_chain(_CUT, _LIMIT, _FLAC))
    head.cards[StepKind.CUT].setFocus()
    qtbot.keyClick(head.cards[StepKind.CUT], Qt.Key.Key_Right)
    assert head.open_step is StepKind.LIMITER and opened == [StepKind.LIMITER]
    # The cards are one stop of the Tab key.
    policies = [card.focusPolicy() for card in head.cards.values()]
    assert policies.count(Qt.FocusPolicy.ClickFocus) == 2


def test_the_menu_offers_the_steps_that_are_not_there_and_names_the_missing(
    head: SoundHead,
) -> None:
    head.set_missing(frozenset({StepKind.LOUDNESS}))
    head.show_chain(_chain(_CUT, _FLAC))
    head._fill_add_menu()
    entries = {action.text(): action.isEnabled() for action in head.add_menu.actions()}
    assert next(iter(entries)) == "Mono or stereo" and len(entries) == 6
    assert entries["Same loudness (not with this FFmpeg)"] is False
    assert sum(entries.values()) == 5
    head.show_chain(SoundChain(steps=tuple(FIRST[kind] for kind in STEP_ORDER)))
    assert not head.add_button.isVisible(), "there is nothing left to add"


def test_same_loudness_starts_with_the_saved_choices(head: SoundHead) -> None:
    head.set_loudness(LoudnessStep(target_lufs=-23, mode=LevelingMode.ALBUM))
    head.show_chain(_chain(_FLAC))
    head.add_step(StepKind.LOUDNESS)
    step = head.chain.find(LoudnessStep)
    assert step is not None and step.target_lufs == -23 and step.mode is LevelingMode.ALBUM


def test_nothing_changes_while_the_page_works(qtbot: Any, head: SoundHead) -> None:
    head.show_chain(_chain(_CUT, _FLAC))
    told = _told(head)
    head.set_locked(True)
    assert not any(
        part.isEnabled() for part in (*head.cards.values(), head.add_button, head.take_out_button)
    )
    head.remove_step(StepKind.CUT)
    head.set_step(CutStep(least_seconds=9))
    assert not told and head.chain == _chain(_CUT, _FLAC)
    head.set_locked(False)
    assert head.cards[StepKind.CUT].isEnabled()


def test_a_recipe_is_offered_only_for_steps_that_there_are(head: SoundHead) -> None:
    head.set_saving(True)
    head.show_chain(_chain())
    assert not head.recipe_button.isVisible()
    head.show_chain(_chain(_FLAC))
    assert head.recipe_button.isVisible()
    head._fill_recipe_menu()
    assert [action.text() for action in head.recipe_menu.actions()] == [
        "Save these steps as a recipe…"
    ]


# The settings of a step -------------------------------------------------------------------------


@pytest.fixture
def settings(qtbot: Any) -> StepSettings:
    made = StepSettings()
    qtbot.addWidget(made)
    made.resize(360, 500)
    made.show()
    return made


def _field(widget: QWidget, name: str) -> Any:
    found = widget.findChild(QWidget, name)
    assert found is not None, name
    return found


def test_each_step_shows_its_settings_and_tells_what_a_person_changes(
    settings: StepSettings,
) -> None:
    told: list[Any] = []
    settings.changed.connect(told.append)
    for kind, step in FIRST.items():
        settings.show_step(step)
        assert settings.title.text() == STEP_NAMES[kind]
        assert [one for one, editor in settings.editors.items() if not editor.isHidden()] == [kind]
    assert not told, "showing a step is no choice of the person"

    settings.show_step(_CUT)
    _field(settings, "soundCutLeast").setValue(8)
    assert told[-1] == CutStep(least_seconds=8)
    settings.show_step(FIRST[StepKind.LIMITER])
    settings.editors[StepKind.LIMITER].ceiling.set_value("-2")  # type: ignore[attr-defined]
    assert told[-1] != FIRST[StepKind.LIMITER] and step_fact(told[-1])
    settings.show_step(FIRST[StepKind.LOUDNESS])
    _field(settings, "soundLoudnessOff").setValue(2)
    assert told[-1].off_by_lu == 2
    settings.show_step(None)
    assert settings.isHidden()


def test_another_format_brings_only_the_qualities_it_has(settings: StepSettings) -> None:
    told: list[SaveStep] = []
    settings.changed.connect(told.append)
    settings.show_step(_FLAC)
    formats, quality = _field(settings, "soundSaveFormat"), _field(settings, "soundSaveQuality")
    seen = set()
    for at in range(formats.count()):
        formats.setCurrentIndex(at)
        step = told[-1] if told else _FLAC
        seen.add(step.target)
        # Every choice of the list is one that the format can be saved with.
        for choice in range(quality.count()):
            quality.setCurrentIndex(choice)
            now = told[-1] if told else _FLAC
            assert SaveStep.model_validate(now.model_dump()).target is step.target
    assert seen == set(ConversionTarget)


def test_a_tone_of_ones_own_bends_bass_middle_and_treble(settings: StepSettings) -> None:
    told: list[ToneStep] = []
    settings.changed.connect(told.append)
    settings.show_step(FIRST[StepKind.TONE])
    settings.editors[StepKind.TONE].tone.set_value("own")  # type: ignore[attr-defined]
    _field(settings, "soundToneLow").setValue(4)
    bands = told[-1].bands
    assert bands not in TONES.values()
    assert tone_gain_db(bands, 30) == pytest.approx(4, abs=0.6)
    assert tone_gain_db(bands, 5_000) == pytest.approx(0, abs=0.6)


@pytest.mark.parametrize(
    ("band", "hz", "gain"),
    # Measured with ffmpeg itself: a tone of ``hz`` through the filter that the engine uses.
    [
        (ToneBand(shape="low_shelf", hz=90, gain_db=-3), 50, -2.7),
        (ToneBand(shape="low_shelf", hz=90, gain_db=-3), 100, -1.2),
        (ToneBand(hz=3_000, gain_db=-6), 3_000, -6.0),
        (ToneBand(hz=3_000, gain_db=-6), 8_000, -1.5),
        (ToneBand(shape="high_shelf", hz=8_000, gain_db=6), 8_000, 3.0),
        (ToneBand(shape="high_shelf", hz=8_000, gain_db=6), 14_000, 5.7),
    ],
)
def test_the_tone_curve_shows_what_a_song_gets(band: ToneBand, hz: float, gain: float) -> None:
    assert tone_gain_db([band], hz) == pytest.approx(gain, abs=0.08)


def test_the_tone_curve_speaks(qtbot: Any) -> None:
    curve = ToneCurve()
    qtbot.addWidget(curve)
    curve.show_bands(TONES["less_bass"])
    assert "dB" in curve.accessibleName()
    assert not curve.grab().isNull()


# Where the result goes --------------------------------------------------------------------------


def test_the_place_asks_for_a_folder_only_where_it_needs_one(qtbot: Any) -> None:
    place = PlaceSettings()
    qtbot.addWidget(place)
    place.show()
    told: list[tuple[Any, ...]] = []
    place.changed.connect(lambda *value: told.append(value))
    place.show_place(_chain(_FLAC))
    assert not place.folder_row.isVisible() and not place.albums.isVisible() and not told
    place.place.setCurrentIndex(place.place.findData(SoundPlace.EXPORT_ONLY.value))
    assert place.folder_row.isVisible() and place.albums.isVisible()
    assert told == [(SoundPlace.EXPORT_ONLY, None, True)] or told == [
        (SoundPlace.EXPORT_ONLY, None, False)
    ]
    qtbot.keyClicks(place.folder, r"E:\Car")
    qtbot.waitUntil(lambda: told[-1][1] == r"E:\Car")
    assert len(told) == 2, "a path counts once, not at each letter"
    # The folder stays in its field, so that it needs no typing again.
    place.place.setCurrentIndex(place.place.findData(SoundPlace.REPLACE.value))
    assert told[-1][:2] == (SoundPlace.REPLACE, None)
    place.place.setCurrentIndex(place.place.findData(SoundPlace.MIRROR_TREE.value))
    assert told[-1][:2] == (SoundPlace.MIRROR_TREE, r"E:\Car")
