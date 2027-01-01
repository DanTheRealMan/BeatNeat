"""Synthetic readings, including the incomplete windows reported at either edge."""

import pytest

from beatneat.audio.sound_engine import _Meter


def read(levels: list[float], whole: int) -> _Meter:
    meter = _Meter(whole)
    for n, level in enumerate(levels):
        meter.feed(
            (
                f"frame:{n} pts:{n}\nlavfi.r128.M=-17\nlavfi.r128.S={level}\n"
                "lavfi.r128.LRA=20\nlavfi.astats.Overall.Peak_level=-1\n"
            ).encode()
        )
    meter.finish()
    return meter


@pytest.mark.parametrize("whole", [5, 29, 30])
def test_one_complete_short_term_window_is_not_a_range(whole: int) -> None:
    assert read([-17] * (whole + 2), whole).range_lu is None


def test_the_range_uses_only_complete_gated_three_second_windows() -> None:
    assert read([-40] * 29 + [-17] * 3 + [0], 32).range_lu == 0
    assert read([-10] * 29 + [-80, -50, -20, -10] + [0], 33).range_lu == pytest.approx(8.5)


@pytest.mark.parametrize("rate", [44_100, 88_200, 96_000, 176_400, 192_000])
@pytest.mark.parametrize(("native", "fine"), [(-0.13, -2.98), (-0.88, 1.03)])
def test_peak_includes_samples_and_the_whole_factor_resampling(rate, native, fine, tmp_path):
    from unittest.mock import Mock

    from beatneat.audio.lossless_codec import CompletedRun
    from beatneat.audio.sound_engine import FfmpegSoundEngine
    from beatneat.audio.sound_filters import held_below, whole_file
    from beatneat.domain.sound_plan import SoundAbilities

    graphs = []

    def runner(command, *, on_stdout, **kwargs):
        graphs.append(command[command.index("-filter_complex") + 1])
        on_stdout(
            (
                f"frame:0 pts:0\nlavfi.r128.M=-17\nlavfi.astats.Overall.Peak_level={native}\n"
                f"frame:0 pts:0\nlavfi.astats.Overall.Peak_level={fine}\n"
            ).encode()
        )
        return CompletedRun(0, "")

    engine = FfmpegSoundEngine(codec=Mock(), fingerprints=Mock(), runner=runner)
    engine._ffmpeg = lambda: "meter"
    engine.abilities = lambda: SoundAbilities()
    found = engine._measured(whole_file(tmp_path / "tone.wav", rate // 10, rate), 1, None)
    assert found.true_peak_dbtp == pytest.approx(max(native, fine), abs=0.00001)
    assert f"aresample={rate * 4}:" in graphs[0]
    assert f"aresample={rate * 4}:" in ",".join(held_below(-1, rate, rate, "soxr"))
