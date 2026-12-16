"""0.7.88 part B: the decoded-audio measurements of the audio-quality profile, on synthetic PCM.

Every detector is pure arithmetic on 16-bit samples (``audio/quality_metrics``), so these tests
build the signals in Python: tones below 16 kHz (an encoder's lowpass) or up to 21 kHz (a full
band), a clipped sine, a brick-walled and a dynamic passage, dropouts, a silent gap, a cut-off
end, mono in two channels. No decoder is needed.
"""

from __future__ import annotations

import math
import random

from beatneat.audio import quality_metrics as metrics

RATE = 44_100


def _tones(seconds: float, frequencies: list[float], *, amplitude: float = 0.5) -> list[float]:
    count = int(seconds * RATE)
    generator = random.Random(7)
    phases = [generator.random() * 2 * math.pi for _ in frequencies]
    scale = amplitude / len(frequencies)
    return [
        scale
        * sum(
            math.sin(2 * math.pi * frequency * index / RATE + phase)
            for frequency, phase in zip(frequencies, phases, strict=True)
        )
        for index in range(count)
    ]


def _stereo(left: list[float], right: list[float] | None = None) -> bytes:
    other = left if right is None else right
    return metrics.pcm16([value for pair in zip(left, other, strict=True) for value in pair])


def _band(top: float, step: float = 600.0) -> list[float]:
    frequencies: list[float] = []
    value = 200.0
    while value < top:
        frequencies.append(value)
        value += step
    return frequencies


STEREO = metrics.PcmFormat(RATE, 2)


def test_an_encoders_lowpass_is_a_sharp_cutoff_and_a_full_band_is_not() -> None:
    lowpassed = _tones(1.5, _band(15_900.0))
    measured = metrics.measure(_stereo(lowpassed), STEREO)
    assert measured.cutoff_hz is not None and 15_500 <= measured.cutoff_hz <= 16_300
    assert (measured.cutoff_sharpness_db or 0) >= 25
    # 1 kHz bands from 10 kHz to the Nyquist frequency (10-22.05 kHz: 13 bands).
    assert measured.spectrum_db and len(measured.spectrum_db) == 13
    full = _tones(1.5, _band(21_000.0))
    measured = metrics.measure(_stereo(full), STEREO)
    assert measured.cutoff_hz is not None and measured.cutoff_hz >= 20_500
    assert measured.spectrum_frames > 0


def test_clipping_counts_flat_runs_at_the_extreme() -> None:
    sine = [1.6 * math.sin(2 * math.pi * 441 * index / RATE) for index in range(RATE)]
    clipped = metrics.measure(_stereo(sine), STEREO)
    # Every positive and negative half-wave is flat at full scale: 441 cycles in each channel.
    assert clipped.clipped_runs >= 2 * 2 * 400
    assert clipped.peak_dbfs is not None and clipped.peak_dbfs > -0.01
    clean = [0.5 * math.sin(2 * math.pi * 441 * index / RATE) for index in range(RATE)]
    assert metrics.measure(_stereo(clean), STEREO).clipped_runs == 0
    # Two equal samples at the peak are no run; a run below -1 dBFS never counts.
    channel = metrics.samples_of(
        metrics.pcm16([0.0, 0.99, 0.99, 0.0, 0.5, 0.5, 0.5]), metrics.PcmFormat(RATE, 1)
    )
    assert metrics.flat_runs(channel) == (0, 0)


def test_the_dr_meter_tells_a_brick_walled_master_from_a_dynamic_one() -> None:
    tones = _tones(12.0, [440.0, 880.0, 1320.0], amplitude=1.0)
    # Brick-walled: saturated to an almost square wave, the peaks barely above the RMS.
    walled = [math.tanh(6.0 * value) * 0.9 for value in tones]
    # Dynamic: a quiet passage with short loud transients, the peaks far above the RMS.
    dynamic = [0.15 * value for value in tones]
    for start in range(0, len(dynamic), RATE // 2):
        for index in range(start, min(len(dynamic), start + 200)):
            dynamic[index] = 0.9 * math.sin(2 * math.pi * 3000 * index / RATE)
    flat = metrics.measure(_stereo(walled), STEREO)
    varied = metrics.measure(_stereo(dynamic), STEREO)
    assert flat.dynamic_range_db is not None and varied.dynamic_range_db is not None
    assert flat.dynamic_range_db < 6.0 and varied.dynamic_range_db > flat.dynamic_range_db + 6.0
    assert metrics.dynamic_range([]) is None


def test_dropouts_silent_gaps_and_abrupt_ends() -> None:
    signal = _tones(12.0, [500.0, 1500.0], amplitude=0.6)
    for start in (int(3.0 * RATE), int(7.0 * RATE)):
        for index in range(start, start + int(0.03 * RATE)):
            signal[index] = 0.0
    measured = metrics.measure(_stereo(signal), STEREO)
    assert measured.dropouts == 2 and measured.silent_gaps == 0
    assert measured.abrupt_start and measured.abrupt_end
    gap = _tones(14.0, [500.0], amplitude=0.6)
    for index in range(int(6.0 * RATE), int(8.5 * RATE)):
        gap[index] = 0.0
    fade = [
        value * max(0.0, 1.0 - index / (2 * RATE)) for index, value in enumerate(gap[-2 * RATE :])
    ]
    gap[-2 * RATE :] = fade
    measured = metrics.measure(_stereo(gap), STEREO)
    assert measured.silent_gaps == 1 and measured.longest_gap_seconds >= 2.4
    assert not measured.abrupt_end
    # A middle window judges neither its edges nor gaps near them.
    shape = metrics.completeness([-20.0] * 100, at_start=False, at_end=False)
    assert not shape.abrupt_start and not shape.abrupt_end


def test_mono_in_two_channels_and_the_dc_offset() -> None:
    tone = _tones(2.0, [700.0])
    mono = metrics.measure(_stereo(tone), STEREO)
    assert mono.effectively_mono and mono.stereo_side_db == -150.0
    other = _tones(2.0, [1100.0])
    stereo = metrics.measure(_stereo(tone, other), STEREO)
    assert not stereo.effectively_mono
    offset = metrics.measure(_stereo([value + 0.05 for value in tone]), STEREO)
    assert offset.dc_offset is not None and 0.04 < offset.dc_offset < 0.06


def test_windows_combine_into_one_profile() -> None:
    head = metrics.measure(_stereo(_tones(1.5, _band(15_900.0))), STEREO, at_end=False)
    tail = metrics.measure(_stereo(_tones(1.5, _band(15_900.0))), STEREO, at_start=False)
    combined = metrics.combine([head, tail])
    assert combined.seconds == head.seconds + tail.seconds
    assert combined.cutoff_hz is not None and 15_500 <= combined.cutoff_hz <= 16_300
    assert combined.spectrum_frames == head.spectrum_frames + tail.spectrum_frames
    assert combined.abrupt_start == head.abrupt_start and combined.abrupt_end == tail.abrupt_end
    assert metrics.combine([head]) is head
    assert metrics.combine([]).seconds == 0.0


def test_empty_and_partial_input() -> None:
    assert metrics.measure(b"", STEREO).peak_dbfs is None
    # A partial last frame is dropped.
    assert len(metrics.samples_of(b"\x00\x01\x02", STEREO)) == 0
    assert metrics.pcm16([2.0, -2.0]) == b"\xff\x7f\x00\x80"
