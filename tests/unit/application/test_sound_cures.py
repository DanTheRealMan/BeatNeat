"""The channel check must precede gain, dither and the proof of a new file."""

import struct

import pytest
from tests.sound_fixtures import FakeSoundEngine, song_plan, tone, write_sound
from tests.unit.application import test_sound_check as checks

from beatneat.audio.planned_level import refuse_another_level
from beatneat.audio.sound_likeness import SoundPicks, SoundUnlikeError
from beatneat.domain.sound_chain import ChannelsStep, SaveStep


@pytest.mark.parametrize("right", [-1, -0.99])
def test_review_holds_a_mix_that_loses_the_song(tmp_path, monkeypatch, right):
    shelf = checks.Shelf(tmp_path)
    left = tone()[0]
    monkeypatch.setattr(
        checks,
        "write_tone",
        lambda path, *a, **k: write_sound(path, [left, [x * right for x in left]]),
    )
    shelf.song("mix.wav")
    row = shelf.check(ChannelsStep(channels=1), SaveStep())["mix.wav"]
    assert not row["tick"] and not row["change"]
    assert "silent" in row["reason"]


@pytest.mark.parametrize("channels", [2, 6])
@pytest.mark.parametrize("silent", [False, True])
def test_proof_of_a_downmix_compares_the_channels_before_they_cancel(tmp_path, channels, silent):
    rate = 8000
    top = 0 if silent else 1 << 28
    frame = (top, -top) if channels == 2 else (0, 0, 0, top, 0, 0)
    path = write_sound(tmp_path / "mix.wav", [[x / 2**31] * rate for x in frame], rate=rate)
    down = 1 if channels == 2 else 2
    engine = FakeSoundEngine()
    if channels == 6:
        engine.speakers[path.name] = ("FL", "FR", "FC", "LFE", "BL", "BR")
    plan = song_plan(engine, path, ChannelsStep(channels=down))
    song, new = SoundPicks(channels, rate, 1), SoundPicks(down, rate, 1)
    song.feed(struct.pack(f"<{channels}i", *frame) * rate)
    new.feed(bytes(4 * down * rate))
    if silent:
        refuse_another_level(plan, song, new)
    else:
        with pytest.raises(SoundUnlikeError, match="silent"):
            refuse_another_level(plan, song, new)
