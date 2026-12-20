"""The audio-quality decode works with ffmpeg 4.4, Ubuntu 22.04's (0.7.95).

On the Linux CI runners (ffmpeg 4.4.2) every decode failed: ``ebur128=...:framelog=quiet`` is a
value newer releases added ("Error setting option framelog to value quiet", "Conversion
failed!"). With ``framelog=verbose`` it decoded, but 4.4's ebur128 accepts only 48 kHz, so in
the PCM output's filter chain ffmpeg resampled the measured PCM itself (an 8 s 44.1 kHz file
decoded to 8.707 s). ebur128 now has a null output of its own. The decoded tests of
``test_v0788b_quality_analysis.py`` prove it on the runners' ffmpeg; this one checks the command
on every host (the local Windows matrix has a current ffmpeg).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from beatneat.audio import quality_analysis as analysis
from beatneat.domain import audio_quality as aq


def _command(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, lossless: bool, md5: bool
) -> list[str]:
    captured: list[list[str]] = []

    def run(command: list[str], **_kwargs: Any) -> Any:
        captured.append(list(command))
        return analysis._Run(returncode=0)

    monkeypatch.setattr(analysis, "_run", run)
    header = aq.HeaderFacts(
        codec="flac" if lossless else "mp3",
        lossless=lossless,
        sample_rate=44_100,
        channels=6,
        bits_per_sample=24 if lossless else None,
    )
    analysis._decode_window(
        tmp_path / "a.flac",
        header,
        analysis.DecodeOptions(ffmpeg="ffmpeg"),
        start=None,
        length=None,
        md5_target=tmp_path / "a.md5" if md5 else None,
        is_cancelled=None,
    )
    (command,) = captured
    return command


def _outputs(command: list[str]) -> list[list[str]]:
    """The options of each output, up to and including its target."""

    targets = [index for index, item in enumerate(command) if item in {"pipe:1", "-"}]
    targets += [index for index, item in enumerate(command) if item.startswith("file:")]
    outputs, start = [], command.index("-i") + 2
    for end in sorted(targets):
        outputs.append(command[start : end + 1])
        start = end + 1
    assert start == len(command)
    return outputs


@pytest.mark.parametrize(("lossless", "md5"), [(True, True), (True, False), (False, False)])
def test_the_measured_pcm_never_passes_through_ebur128(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, lossless: bool, md5: bool
) -> None:
    command = _command(monkeypatch, tmp_path, lossless=lossless, md5=md5)
    pcm, loudness, *rest = _outputs(command)

    assert pcm[-1] == "pipe:1" and pcm[pcm.index("-f") + 1] == "s16le"
    assert not any("ebur128" in item for item in pcm)
    # astats (the bits a lossless file uses) stays on the PCM itself; a downmix as before.
    assert ("-af" in pcm) is lossless
    if lossless:
        assert pcm[pcm.index("-af") + 1].startswith("astats=")
    assert pcm[pcm.index("-ac") + 1] == "2"
    assert loudness == ["-map", "0:a:0", "-af", analysis._EBUR128_FILTER, "-f", "null", "-"]
    assert [output[-1].startswith("file:") for output in rest] == ([True] if md5 else [])


def test_every_filter_value_exists_in_ffmpeg_4_4() -> None:
    # ffmpeg 4.4's ebur128 framelog constants are ``info`` and ``verbose`` only.
    assert "framelog=verbose" in analysis._EBUR128_FILTER
    assert "framelog=quiet" not in analysis._EBUR128_FILTER
    assert analysis._ASTATS_FILTER == "astats=measure_perchannel=none:measure_overall=Bit_depth"
