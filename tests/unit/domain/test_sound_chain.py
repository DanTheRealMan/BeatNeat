"""The steps of the Sound workshop: one order, one mark and one way for each set of steps."""

from __future__ import annotations

import json
from itertools import combinations, permutations
from typing import Any

import pytest

from beatneat.application.audio_trim_find import TRIM_SUFFIXES as OFFERED_FOR_TRIM
from beatneat.application.format_conversion_preview import ConversionLocation
from beatneat.domain.audio_leveling import (
    AacGainChoice,
    LevelingMethod,
    LevelingMode,
    LevelingOptions,
)
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget, Mp3Preset
from beatneat.domain.sound_chain import (
    MARK_NAMES,
    STEP_NAMES,
    STEP_ORDER,
    TONES,
    TRIM_SUFFIXES,
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundChainError,
    SoundMark,
    SoundPage,
    SoundPlace,
    SoundWriter,
    StepKind,
    ToneBand,
    ToneStep,
    from_document,
    in_order,
    may_replace,
    route,
    sound_mark,
    to_document,
)

ONE_OF_EACH = (
    CutStep(),
    ChannelsStep(),
    RumbleStep(),
    ToneStep(),
    RangeStep(),
    LoudnessStep(),
    LimiterStep(),
    SaveStep(),
)
EVERY_SET = [steps for size in range(1, 9) for steps in combinations(ONE_OF_EACH, size)]


def test_every_set_of_steps_has_one_order_one_mark_and_one_way() -> None:
    assert len(EVERY_SET) == 255
    for steps in EVERY_SET:
        for place in SoundPlace:
            chain = SoundChain(steps=steps, place=place)
            backwards = SoundChain(steps=tuple(reversed(steps)), place=place)
            assert chain == backwards
            assert chain.steps == steps
            kinds, way = set(chain.kinds), route(chain)
            in_place = place is SoundPlace.REPLACE
            if kinds == {StepKind.LOUDNESS} and in_place:
                expected = (SoundPage.LEVELING, SoundWriter.LEVELING, SoundMark.KEEPS)
            elif kinds == {StepKind.CUT} and in_place:
                expected = (SoundPage.TRIM, SoundWriter.TRIM, SoundMark.KEEPS)
            elif kinds == {StepKind.SAVE}:
                expected = (SoundPage.STEPS, SoundWriter.CONVERSION, SoundMark.KEEPS)
            else:
                keeps = kinds <= {StepKind.CUT, StepKind.SAVE}
                mark = SoundMark.KEEPS if keeps else SoundMark.CHANGES
                expected = (SoundPage.STEPS, SoundWriter.SOUND, mark)
            assert (way.page, way.writer, sound_mark(chain)) == expected, (kinds, place)


def test_any_order_of_choosing_ends_in_the_same_order() -> None:
    four = (CutStep(), ToneStep(), LoudnessStep(), SaveStep())
    assert {in_order(chosen) for chosen in permutations(four)} == {four}
    assert [step.step for step in ONE_OF_EACH] == list(STEP_ORDER) == list(StepKind)


def test_each_step_and_mark_has_a_name() -> None:
    assert set(STEP_NAMES) == set(StepKind)
    assert set(MARK_NAMES) == set(SoundMark)


@pytest.mark.parametrize(
    ("save", "mark"),
    [
        (SaveStep(), SoundMark.KEEPS),
        (SaveStep(target=ConversionTarget.ALAC), SoundMark.KEEPS),
        (SaveStep(lossy_source_bits=24), SoundMark.KEEPS),
        (SaveStep(sample_bits_cap=16), SoundMark.CHANGES),
        (SaveStep(sample_rate_cap_hz=44_100), SoundMark.CHANGES),
        (SaveStep(raise_rate_to_hz=96_000), SoundMark.CHANGES),
        (SaveStep(target=ConversionTarget.MP3, mp3_preset=Mp3Preset.V0), SoundMark.CHANGES),
        (SaveStep(target=ConversionTarget.OPUS, bitrate_kbps=160), SoundMark.CHANGES),
    ],
)
def test_the_format_decides_its_own_mark(save: SaveStep, mark: SoundMark) -> None:
    assert sound_mark(SoundChain(steps=(save,))) is mark


def test_a_higher_sample_rate_is_never_a_plain_conversion() -> None:
    assert route(SoundChain(steps=(SaveStep(),))).writer is SoundWriter.CONVERSION
    raised = SoundChain(steps=(SaveStep(raise_rate_to_hz=96_000),))
    assert route(raised).writer is SoundWriter.SOUND


def test_leveling_keeps_the_sound_only_by_tags() -> None:
    for method in LevelingMethod:
        chain = SoundChain(steps=(LoudnessStep(method=method),), place=SoundPlace.REPLACE)
        tags = method is LevelingMethod.TAGS
        assert sound_mark(chain) is (SoundMark.KEEPS if tags else SoundMark.CHANGES)
        assert route(chain).writer is SoundWriter.LEVELING
        # In a new file the gain is in the sound, whatever method waits in the step.
        assert sound_mark(chain.adding(SaveStep())) is SoundMark.CHANGES


def test_a_cut_in_place_goes_through_a_new_file_where_the_format_needs_it() -> None:
    chain = SoundChain(steps=(CutStep(),), place=SoundPlace.REPLACE)
    assert set(OFFERED_FOR_TRIM) == TRIM_SUFFIXES
    for suffix in (*TRIM_SUFFIXES, ".MP3"):
        assert route(chain, suffix).writer is SoundWriter.TRIM
    for suffix in (".m4a", ".opus", ".ogg"):
        way = route(chain, suffix)
        assert (way.page, way.writer) == (SoundPage.TRIM, SoundWriter.SOUND)


def test_a_chain_without_steps_goes_nowhere() -> None:
    with pytest.raises(SoundChainError, match="at least one step"):
        route(SoundChain())


def test_adding_and_taking_away_steps_keeps_everything_else() -> None:
    options = LevelingOptions(
        LevelingMethod.MP3, LevelingMode.ALBUM, -14, False, aac_gain=AacGainChoice.TAGS_ONLY
    )
    leveling = SoundChain(steps=(LoudnessStep.of(options),), place=SoundPlace.REPLACE)
    longer = leveling.adding(SaveStep()).placed(SoundPlace.EXPORT_ONLY, "D:\\Car", by_album=True)
    longer = longer.adding(SaveStep(target=ConversionTarget.MP3))
    assert longer.kinds == (StepKind.LOUDNESS, StepKind.SAVE)
    assert (longer.folder, longer.by_album) == ("D:\\Car", True)
    save, loudness = longer.find(SaveStep), longer.find(LoudnessStep)
    assert save is not None and save.target is ConversionTarget.MP3
    assert loudness is not None and loudness.options() == options
    assert longer.without(StepKind.SAVE).placed(SoundPlace.REPLACE) == leveling
    assert longer.find(ToneStep) is None


def test_the_choices_of_the_old_tools_come_through_whole() -> None:
    options = ConversionOptions(ConversionTarget.AAC, None, 256, None, 48_000, None)
    assert SaveStep.of(options).options() == options
    assert {place.value for place in SoundPlace} == {place.value for place in ConversionLocation}
    choices = CutStep(least_seconds=2, keep_seconds=0.25, level_db=-50).choices()
    assert (choices.least_seconds, choices.keep_seconds, choices.level_db) == (2, 0.25, -50)


def test_a_chain_is_read_back_from_json() -> None:
    chains = [SoundChain(steps=steps, place=place) for steps in EVERY_SET for place in SoundPlace]
    bands = (*TONES["less_bass"], ToneBand(shape="high_shelf", hz=9_000, gain_db=2, width=1))
    chains.append(
        SoundChain(
            steps=(ToneStep(bands=bands), SaveStep(target=ConversionTarget.OPUS)),
            place=SoundPlace.MIRROR_TREE,
            folder="D:\\Phone",
        )
    )
    for chain in chains:
        assert from_document(json.loads(json.dumps(to_document(chain)))) == chain
    assert from_document(chains[-1]) is chains[-1]


def test_a_recipe_that_is_passed_on_names_no_folder() -> None:
    chain = SoundChain(steps=(SaveStep(),), place=SoundPlace.EXPORT_ONLY, folder="D:\\Car")
    document = to_document(chain, with_folder=False)
    assert "folder" not in document
    assert from_document(document) == chain.placed(SoundPlace.EXPORT_ONLY)


@pytest.mark.parametrize(
    ("document", "words"),
    [
        ("cut", "an object with its steps"),
        ({"version": 2, "steps": []}, "newer BeatNeat"),
        ({"steps": [{"step": "karaoke"}]}, 'doesn\'t know the step "karaoke"'),
        ({"steps": [{"step": "save"}, {"amount": 3}]}, 'the step "None"'),
        ({"steps": [{"step": "cut"}, {"step": "cut"}]}, '"Cut silence" can be .* only once'),
        ({"steps": [{"step": "cut", "fade": 1}]}, "cut, fade: "),
        ({"steps": [{"step": "tone", "bands": [{"hz": 5, "gain_db": 1}]}]}, "tone, bands, hz: "),
        ({"steps": [{"step": "tone", "bands": []}]}, "tone, bands: "),
        ({"steps": [{"step": "limiter", "ceiling_dbtp": 0}]}, "limiter, ceiling_dbtp: "),
        ({"steps": [{"step": "loudness", "target_lufs": -20}]}, "loudness, target_lufs: "),
        (
            {
                "steps": [
                    {
                        "step": "loudness",
                        "method": "mp3",
                        "mode": "both",
                        "physical_both": "tags_only",
                    }
                ]
            },
            "Choose Track or Album",
        ),
        ({"steps": [{"step": "save", "quality": 11}]}, "FLAC compression level from 0 to 8"),
        ({"steps": [{"step": "save", "target": "mp3", "raise_rate_to_hz": 96000}]}, "lossless"),
        (
            {"steps": [{"step": "save", "sample_rate_cap_hz": 48000, "raise_rate_to_hz": 96000}]},
            "not both",
        ),
        ({"steps": [{"step": "save"}], "folder": "D:\\Car"}, "Only copies in another folder"),
        ({"steps": [{"step": "save"}], "by_album": True}, "Only exported copies"),
        ({"steps": [{"step": "save"}], "place": "cloud"}, "place: "),
        ({"steps": "cut"}, "steps: "),
        ({"steps": [{"step": "save"}], "wish": 1}, "wish: "),
    ],
)
def test_what_is_not_known_is_refused_in_plain_words(document: Any, words: str) -> None:
    with pytest.raises(SoundChainError, match=words):
        from_document(document)


def test_only_an_enhanced_song_needs_the_setting_to_replace() -> None:
    for mark in SoundMark:
        assert may_replace(mark, enhanced_may_replace=True)
        assert may_replace(mark, enhanced_may_replace=False) is (mark is not SoundMark.ADDS)
