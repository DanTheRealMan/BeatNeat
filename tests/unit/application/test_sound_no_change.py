"""A filter must have something to change."""

from tests.sound_fixtures import FakeSoundEngine, song_plan, write_tone
from tests.unit.application.test_sound_check import Shelf

from beatneat.application.sound_choice import bends
from beatneat.audio.sound_filters import filter_graph, shaped
from beatneat.domain.sound_chain import ChannelsStep, RumbleStep, ToneBand, ToneStep


def test_combine_bends_at_the_effective_frequency():
    bands = tuple(
        ToneBand(shape="low_shelf", hz=f, gain_db=g) for f, g in [(6000, 4), (10000, -6), (7000, 2)]
    )
    assert not bends(ToneStep(bands=bands), 8000)
    assert shaped(bands[:2], 8000) == ["lowshelf=f=3840:t=q:w=0.7:g=-2"]


def test_an_empty_track_needs_no_rumble_filter(tmp_path):
    shelf = Shelf(tmp_path)
    shelf.song("silence.wav", -200)
    assert shelf.check(RumbleStep())["silence.wav"]["status"] == "unneeded"


def test_rounding_the_average_leaves_whole_samples_alone(tmp_path):
    path = write_tone(tmp_path / "equal.wav", channels=2)
    plan = song_plan(FakeSoundEngine(), path, ChannelsStep(channels=1))
    graph = filter_graph(path, plan, resampler="soxr")
    assert "if(eq(" in graph.text and "trunc(" in graph.text
