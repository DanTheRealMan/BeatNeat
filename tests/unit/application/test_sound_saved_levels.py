"""Estimates yield to a confirmed file's own decoded readings."""

from dataclasses import replace

import pytest
from tests.sound_fixtures import FakeSoundEngine, loudness, song_plan
from tests.unit.application.test_sound_check import Shelf
from tests.unit.application.test_sound_new_file import _maker, _song

from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import LimiterStep, SaveStep


def test_lossy_review_is_an_estimate(tmp_path):
    shelf = Shelf(tmp_path)
    shelf.song("one.wav")
    row = shelf.check(SaveStep(target=ConversionTarget.OPUS))["one.wav"]
    assert row["after"]["estimated"]


def test_successful_retry_keeps_the_reduction_and_final_meter(tmp_path):
    engine, song = FakeSoundEngine(overshoot_db=1.6), _song(tmp_path)
    steps = LimiterStep(ceiling_dbtp=-2), SaveStep(target=ConversionTarget.OPUS)
    plan = replace(song_plan(engine, song, loudness(), *steps, gain_db=30), ceiling_dbtp=-2)
    proof = _maker(engine).make_alone(song, tmp_path / "one.opus", plan)
    assert proof.attenuation_db == pytest.approx(1.7, abs=0.02)
    assert proof.measure.true_peak_dbtp == pytest.approx(-2.1, abs=0.02)
