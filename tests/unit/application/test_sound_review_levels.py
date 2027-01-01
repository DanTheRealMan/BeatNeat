"""Review numbers for short synthetic songs."""

import pytest
from tests.unit.application.test_sound_check import Shelf, loudness

from beatneat.audio.sound_comparison import louder_by
from beatneat.domain.sound_chain import LimiterStep, SaveStep, ToneStep
from beatneat.domain.sound_plan import SoundMeasure


def test_tone_has_before_and_after_readings(tmp_path):
    shelf = Shelf(tmp_path)
    shelf.song("tone.wav")
    row = shelf.check(ToneStep(), SaveStep())["tone.wav"]
    assert row["before"]["loudness_lufs"] and row["after"]["loudness_lufs"]


def test_equal_listening_checks_the_gate_after_attenuation():
    quiet = SoundMeasure(((-67000, 1),), 0.01)
    changing = SoundMeasure(((-60000, 90), (-49000, 10)), 0.1)
    # The quieter section drops out below -70 and the louder section now sets the level.
    assert louder_by(quiet, changing) == pytest.approx(18, abs=0.05)
    assert louder_by(changing, quiet) == pytest.approx(-18, abs=0.05)


def test_review_remeasures_limited_sound(tmp_path, monkeypatch):
    from tests.sound_fixtures import write_sound

    shelf = Shelf(tmp_path)
    from tests.unit.application import test_sound_check as checks

    monkeypatch.setattr(
        checks, "write_tone", lambda path, *a, **k: write_sound(path, [([0.9] + [0.002] * 99) * 80])
    )
    source = shelf.song("bursts.wav")
    row = shelf.check(loudness(-14), LimiterStep(), SaveStep())[source.name]
    assert row["status"] == "ready", row["reason"]
    assert row["after"]["loudness_lufs"] < -18
    assert row["peak_limited"]
    assert any("LUFS" in note for note in row["notes"])


def test_gain_brings_a_quiet_tail_through_the_absolute_gate():
    from beatneat.application.sound_choice import lufs_of
    from beatneat.audio.sound_engine import _Meter

    meter = _Meter(203)
    for n in range(203):
        value = -57 if n < 13 else -71
        meter.feed(f"frame:{n} pts:{n}\nlavfi.r128.M={value}\n".encode())
    meter.finish()
    assert meter.quiet[-71000] == 190
    measure = SoundMeasure(tuple(meter.blocks.items()), 0.002, quiet=tuple(meter.quiet.items()))
    assert lufs_of(measure) == pytest.approx(-57)
    assert lufs_of(measure, gain_db=39) == pytest.approx(-28.56, abs=0.1)
