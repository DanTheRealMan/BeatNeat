"""Read the real PCM splice without opening an audio device."""

import struct
from itertools import pairwise

from tests.sound_fixtures import write_sound


def test_change_of_stretch_blends_the_same_frames(tmp_path):
    from beatneat.audio.sound_switch import ComparisonStream

    rate = 48000
    left = [0.25] * rate + [-0.25] * rate
    path = write_sound(tmp_path / "passage.wav", [left, [-x for x in left]], rate=rate, bits=24)
    stream = ComparisonStream(path)
    stream.read(100)
    stream.switch(1.0)
    samples = [frame[0] for frame in struct.iter_unpack("<hh", stream.read(480))]
    assert samples[0] > 8000 and samples[-1] < -8000
    assert max(abs(a - b) for a, b in pairwise(samples)) < 120
    assert stream.position == rate + 580
