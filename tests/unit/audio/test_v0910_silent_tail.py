"""A silent tail can produce non-finite momentary readings on FFmpeg 8.1."""

import pytest

from beatneat.audio.loudness import R128Meter
from beatneat.audio.quality_analysis import _Run


def _read_tail(rms: list[str], missing_last: bool = False) -> float:
    meter = R128Meter(False)
    levels = ["-18"] * 4 + rms
    for i, level in enumerate(levels):
        moment = "nan" if i == len(levels) - 1 else "-18"
        meter.feed(f"frame:{i} pts:0\nlavfi.r128.M={moment}\n".encode())
        if not (missing_last and i == len(levels) - 1):
            meter.feed(f"lavfi.astats.Overall.RMS_level={level}\n".encode())
    run = _Run(returncode=0, tail=["Peak level dB: -10.0"])
    return meter.result(run).integrated_lufs


def test_only_four_consecutive_silent_intervals_explain_a_nan() -> None:
    assert _read_tail(["-inf"] * 4) == pytest.approx(-18)
    assert "reset=1" in " ".join(R128Meter(True).output(1))


@pytest.mark.parametrize("position", range(4))
def test_non_silent_or_unproven_window_still_fails(position: int) -> None:
    rms = ["-inf"] * 4
    rms[position] = "-90"
    with pytest.raises(ValueError, match="invalid loudness"):
        _read_tail(rms)
    with pytest.raises(ValueError, match="invalid loudness"):
        _read_tail(["-inf"] * 4, missing_last=True)


@pytest.mark.parametrize("samples", [440, 4410])
def test_final_fraction_of_a_window_has_no_ebu_reading(samples: int) -> None:
    meter = R128Meter(True)
    for index in range(5):
        meter.feed(f"frame:{index} pts:0\n".encode())
        if index < 4:
            meter.feed(b"lavfi.r128.M=-18\n")
        count = 4410 if index < 4 else samples
        meter.feed(f"lavfi.astats.Overall.Number_of_samples={count}.000000\n".encode())
    run = _Run(returncode=0, tail=["Peak level dB: -1.0", "Peak level dB: -0.5"])
    if samples == 4410:
        with pytest.raises(ValueError, match="invalid loudness"):
            meter.result(run)
    else:
        assert meter.result(run).integrated_lufs == pytest.approx(-18)
        assert meter.result(run).peak == pytest.approx(10 ** (-0.5 / 20))
