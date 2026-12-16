"""Peak protection and quantization for all audio leveling targets."""

import math

import pytest

from beatneat.domain.audio_leveling import (
    AacGainChoice,
    LevelingMethod,
    LevelingMode,
    LevelingOptions,
    PhysicalBothMode,
    frame_gain_peak_dbtp,
    plan_leveling_gain,
)


@pytest.mark.parametrize(("target", "expected_gain"), [(-18, 2), (-14, 6), (-16, 4), (-23, -3)])
def test_all_targets_share_the_uniform_gain_rule(target, expected_gain):
    result = plan_leveling_gain(LevelingOptions(target_lufs=target), -20.0, 0.10)
    assert result.gain_db == expected_gain
    assert result.predicted_peak_dbtp == -20.0 + expected_gain
    assert not result.peak_limited


def test_peak_protection_rounds_toward_attenuation():
    result = plan_leveling_gain(LevelingOptions(), -28.0, 0.95)
    assert result.gain_db == -0.56
    assert result.predicted_peak_dbtp <= -1
    assert result.peak_limited


def test_physical_steps_round_down_and_keep_the_peak_ceiling():
    step = 20 * math.log10(2) / 4
    result = plan_leveling_gain(
        LevelingOptions(method=LevelingMethod.MP3),
        -34.0,
        0.6,
        step_db=step,
    )
    assert result.gain_db == 2 * step
    assert result.predicted_peak_dbtp <= -1
    assert result.peak_limited


@pytest.mark.parametrize("loudness, peak", [(math.nan, 0.1), (-20, 0), (-20, math.inf)])
def test_unusable_measurements_are_held(loudness, peak):
    with pytest.raises(ValueError, match="measurement"):
        plan_leveling_gain(LevelingOptions(), loudness, peak)


def test_tag_only_is_the_default_and_physical_writes_use_one_gain():
    assert LevelingOptions().method is LevelingMethod.TAGS
    assert LevelingOptions().mode is LevelingMode.TRACK
    assert LevelingOptions().target_lufs == -18
    both = LevelingOptions(method=LevelingMethod.REENCODE, mode=LevelingMode.BOTH)
    assert both.physical_both is PhysicalBothMode.ALBUM_AND_TAGS
    with pytest.raises(ValueError, match="Track or Album"):
        LevelingOptions(
            method=LevelingMethod.REENCODE,
            mode=LevelingMode.BOTH,
            physical_both=PhysicalBothMode.TAGS_ONLY,
        )


@pytest.mark.parametrize(
    ("loudness", "peak", "steps", "limited"),
    [
        (-15.2, 0.3, -2, False),  # -2.8 dB wanted: the step at or below it is two down
        (-17.0, 0.3, -1, False),  # -1.0 dB wanted: one step down
        (-18.7, 0.3, 0, False),  # +0.7 dB wanted: less than one step up
        (-19.6, 0.3, 1, False),  # +1.6 dB wanted: one step up
        (-34.0, 0.6, 2, True),  # +16 dB wanted: the peak ceiling allows two steps
    ],
)
def test_mp3_and_aac_frame_gain_take_the_step_at_or_below_the_target(
    loudness, peak, steps, limited
):
    step = 20 * math.log10(2) / 4
    options = LevelingOptions(method=LevelingMethod.MP3)

    result = plan_leveling_gain(options, loudness, peak, step_db=step)

    assert result.gain_db == pytest.approx(steps * step)
    assert result.gain_db <= options.target_lufs - loudness
    assert frame_gain_peak_dbtp(peak, result.gain_db) <= -1
    assert result.peak_limited is limited


def test_the_frame_gain_peak_bound_is_the_rounded_up_peak_times_the_gain():
    step = 20 * math.log10(2) / 4
    bound = frame_gain_peak_dbtp(0.5, 4 * step)

    assert bound == pytest.approx(20 * math.log10(0.5005 * 2 + 1e-5))
    assert bound > 20 * math.log10(0.5 * 2)
    with pytest.raises(ValueError, match="peak"):
        frame_gain_peak_dbtp(0.0, step)


def test_a_step_whose_peak_bound_passes_the_ceiling_is_not_taken():
    step = 20 * math.log10(2) / 4
    options = LevelingOptions(method=LevelingMethod.MP3)
    for peak in (0.1, 0.2, 0.25, 0.3, 0.447, 0.5):
        # A quiet track wants far more gain than the peak ceiling allows.
        result = plan_leveling_gain(options, -40.0, peak, step_db=step)
        steps = round(result.gain_db / step)
        assert result.gain_db == pytest.approx(steps * step), peak
        assert frame_gain_peak_dbtp(peak, result.gain_db) <= -1, peak
        assert result.peak_limited, peak


def test_the_aac_choice_defaults_to_lossless_gain():
    assert LevelingOptions().aac_gain is AacGainChoice.LOSSLESS_GAIN
    assert {choice.value for choice in AacGainChoice} == {"lossless_gain", "tags_only"}
