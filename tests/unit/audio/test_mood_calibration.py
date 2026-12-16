from __future__ import annotations

import math

import pytest

from beatneat.audio.mood_calibration import Calibration, MoodCalibration, RawMoodScores
from beatneat.audio.mood_profile import CALIBRATION


def _calibration() -> MoodCalibration:
    return MoodCalibration(
        energy=Calibration((0.0, 0.0), (0.0, 0.0), (1.0, 1.0), (-2.0, 2.0, 0.0, 0.0, 0.0)),
        valence=Calibration((0.0, 0.0), (0.0, 0.0), (1.0, 1.0), (-2.0, 2.0, 0.0, 0.0, 0.0)),
        jamendo=Calibration(
            (0.0, 0.0), (0.0, 0.0), (1.0, 1.0), (-2.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        ),
        binary=Calibration(
            (0.0, 0.0), (0.0, 0.0), (1.0, 1.0), (-2.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        ),
    )


def test_abstention_and_raw_value_are_independent_per_axis() -> None:
    result = _calibration().estimate(
        RawMoodScores(
            clap=(2.5, 0.1), emomusic=(2.0, -0.1), jamendo=(0.1, -2.0), binary=(0.1, -2.0)
        )
    )

    assert result.energy.band == "High"
    assert result.energy.confidence == pytest.approx(0.952574)
    assert result.energy.raw == 2.5
    assert result.valence.band is None
    assert result.valence.confidence == pytest.approx(0.141851)
    assert result.valence.raw == -0.1
    assert result.mood is None


def test_four_label_mood_uses_essentia_and_does_not_imply_axis_confirmation() -> None:
    result = _calibration().estimate(
        RawMoodScores(
            clap=(-0.2, 0.0), emomusic=(0.1, -0.2), jamendo=(2.0, -2.0), binary=(2.1, -2.1)
        )
    )

    assert result.mood == "Tense"
    assert result.mood_confidence == pytest.approx(0.880797)
    assert result.energy.band is None
    assert result.valence.band is None


def test_binary_head_can_suggest_mood_when_jamendo_abstains() -> None:
    result = _calibration().estimate(
        RawMoodScores(clap=(0.0, 0.0), emomusic=(0.0, 0.0), jamendo=(0.0, 0.0), binary=(2.1, 2.1))
    )

    assert result.mood == "Upbeat"
    assert result.mood_confidence == pytest.approx(0.90025)


def test_missing_or_nonfinite_sources_do_not_fabricate_measurements() -> None:
    result = _calibration().estimate(
        RawMoodScores(clap=(1.0, math.inf), emomusic=None, jamendo=(math.nan, -0.1), binary=None)
    )

    assert result.energy.raw is None
    assert result.energy.confidence is None
    assert result.energy.band is None
    assert result.valence.raw is None
    assert result.mood is None
    assert result.mood_confidence is None


def test_confident_essentia_disagreement_leaves_mood_unknown() -> None:
    result = _calibration().estimate(
        RawMoodScores(clap=None, emomusic=None, jamendo=(2.1, -2.1), binary=(2.1, 2.1))
    )

    assert result.mood is None
    assert result.mood_confidence is None


def test_public_axis_sign_splits_are_the_cutoffs_used_by_the_model() -> None:
    energy = CALIBRATION.energy_sign_split
    valence = CALIBRATION.valence_sign_split
    assert energy == 0.051439642906188965
    assert valence == -0.1979539394378662
    exact = CALIBRATION.estimate(RawMoodScores((energy, 0.0), (0.0, valence), None, None))
    assert exact.energy.band is None
    assert exact.valence.band is None
    sides = CALIBRATION.estimate(RawMoodScores((-0.5, 0.0), (0.0, 0.7), None, None))
    assert sides.energy.band == "Low"
    assert sides.valence.band == "Positive"
